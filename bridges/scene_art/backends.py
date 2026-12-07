"""Scene prompt composition, appearance/outfit readers and image generation backends mixin."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import inspect
import io
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from .common import *  # noqa: F401,F403
from .common import (
    ArtVisionReviewGate,
    DEFAULT_ROLE_ID,
    Image,
    ImageFilter,
    ImageOps,
    IndoorSpace,
    MapCompanionService,
    PLUGIN_ID,
    PlaceNode,
    SceneSnapshot,
    World,
    _ASCII_LETTER_RE,
    _CJK_RE,
    _FRAMING_OVERRIDE_RE,
    _FURNITURE_EN,
    _IMAGE_EXTS,
    _LIGHTING_OVERRIDE_RE,
    _LLM_PREFIX_RE,
    _LLM_REFUSAL_RE,
    _MARKER_NAME_RE,
    _NSFW_TAG_RE,
    _SAFE_KEY_RE,
    _TERRAIN_PROMPT_HINTS,
    _UNSAFE_MARKUP_RE,
    _WEATHER_OVERRIDE_RE,
    _derive_transit_phase,
    _extract_concise_en_appearance,
    _extract_scene_signature_parts,
    _make_inline_preview,
    _normalize_custom_note,
    _normalize_negative_prompt,
    _normalize_prompt_mode,
    _parse_viewbox_dims,
    _quadrant_label,
    _safe_marker_name,
    _sanitize_llm_visual_cues,
    _scene_cache_key,
    _time_bucket,
    _weather_bucket,
    detect_avatar_image_format,
    discover_private_companion_api,
    find_duplicate_photo_pin,
    format_photo_pin_caption,
    get_configured_proxy,
    http_get_bytes,
    invoke_external_album_image_registration,
    is_companion_sleeping,
    load_photo_pin_meta_map,
    normalize_bypass_domains,
    normalize_scene_auto_cooldown,
    normalize_scene_auto_daily_limit,
    resolve_effective_proxy,
    resolve_photo_pin_coords,
    sanitize_role_slug,
    utc_now_iso,
    validate_avatar_filename,
)

logger = logging.getLogger("bridges.scene_art_bridge")


class SceneArtBackendsMixin:
    # ---------------------------------------- Real AI Scene Art Generation
    def _read_role_appearance_hints(self, controller: Any) -> str:
        """Safely pull character appearance tags from private_companion role.profile config or profile hook."""
        def _from_connected_profile() -> str:
            try:
                prof = self.service._connected_role_profile()
            except Exception:
                prof = {}
            if not isinstance(prof, Mapping):
                return ""
            for key in ("appearance_hint", "image_identity_hint", "appearance"):
                val = str(prof.get(key) or "").strip()
                if val:
                    return val[:220]
            return ""

        if controller is None:
            return _from_connected_profile()
        runtime = getattr(controller, "runtime", None)
        if runtime is None:
            session = getattr(controller, "session", None) or getattr(controller, "last_session", None)
            runtime = getattr(getattr(session, "application", None), "runtime", None)
        if runtime is None:
            return _from_connected_profile()
        store = getattr(runtime, "configuration_store", None) or runtime
        read_all = getattr(store, "read_all", None)
        if not callable(read_all):
            return _from_connected_profile()
        want = (
            "role.profile.image_identity_hint",
            "role.profile.appearance_points",
            "role.profile.hair",
            "role.profile.eyes",
            "role.profile.clothing",
        )
        try:
            rows = read_all(
                "SELECT field_id, value_json FROM configuration_values "
                "WHERE field_id IN (?,?,?,?,?) ORDER BY revision DESC LIMIT 20",
                want,
            )
        except Exception:
            return ""
        picked: dict[str, str] = {}
        for row in rows or ():
            fid = str(row["field_id"])
            if fid in picked:
                continue
            try:
                val = json.loads(row["value_json"])
            except Exception:
                val = str(row["value_json"] or "")
            text = str(val or "").strip()
            if text:
                picked[fid] = text[:160]
        parts = [picked[k] for k in want if k in picked]
        return ", ".join(parts)[:360]

    def _read_today_outfit(self, controller: Any = None) -> str:
        """Duck-typed read of daily outfit from ``private_companion`` (zero hard imports)."""
        if self._companion_bridge is not None and callable(getattr(self._companion_bridge, "get_companion_snapshot", None)):
            try:
                snap = self._companion_bridge.get_companion_snapshot()
                if isinstance(snap, Mapping):
                    outfit = str(snap.get("today_outfit") or "").strip()
                    if outfit:
                        return outfit[:200]
            except Exception:
                pass
        api = self._host_api_fn()
        if api is not None:
            getter = getattr(api, "get_today_outfit", None)
            if callable(getter):
                try:
                    res = getter()
                    if isinstance(res, Mapping):
                        joined = ", ".join(
                            str(res.get(k) or "").strip()
                            for k in ("summary", "description", "outfit", "top", "bottom", "outerwear", "accessories")
                            if str(res.get(k) or "").strip()
                        )
                        if joined:
                            return joined[:200]
                    elif isinstance(res, str) and res.strip():
                        return res.strip()[:200]
                except Exception:
                    pass
        if controller is not None:
            session = getattr(controller, "session", None) or getattr(controller, "last_session", None)
            app = getattr(session, "application", None) if session is not None else None
            if app is not None:
                for owner in (getattr(app, "daily_outfit", None), getattr(app, "outfit_planner", None), app):
                    fn = getattr(owner, "today_outfit", None) if owner is not None else None
                    if callable(fn):
                        try:
                            res = fn()
                            if isinstance(res, Mapping):
                                txt = str(res.get("summary") or res.get("description") or res.get("outfit") or "").strip()
                            elif isinstance(res, str):
                                txt = res.strip()
                            else:
                                txt = str(getattr(res, "summary", "") or getattr(res, "description", "") or "").strip()
                            if txt:
                                return txt[:200]
                        except Exception:
                            pass
        return ""

    def _read_current_room_visual_details(self, snap: SceneSnapshot) -> str:
        """Extract current 3D room furniture, palette & window lighting for visual continuity."""
        if snap.indoor_or_outdoor != "indoor" or snap.status == "commuting":
            return ""
        sid = str(snap.indoor_space_id or "").strip()
        if not sid:
            return ""
        try:
            space = self.service.storage.get_indoor_space(sid)
        except Exception:
            space = None
        if space is None:
            return ""
        room = space.find_room(snap.room_id) if snap.room_id else (space.rooms[0] if space.rooms else None)
        bits: list[str] = []
        hs = str(getattr(space, "house_style", "") or "").strip()
        if hs:
            bits.append(f"{hs} interior style")
        pal = getattr(space, "palette", None)
        if isinstance(pal, Mapping) and pal:
            wall_c = str(pal.get("wall") or "").strip()
            floor_c = str(pal.get("floor") or "").strip()
            accent_c = str(pal.get("accent") or "").strip()
            pal_desc = "/".join(c for c in (wall_c, floor_c, accent_c) if c)
            if pal_desc:
                bits.append(f"room color palette {pal_desc}")
        lighting = (
            (room.lighting if room is not None and isinstance(room.lighting, Mapping) and room.lighting else None)
            or (space.lighting if isinstance(space.lighting, Mapping) else {})
        )
        if isinstance(lighting, Mapping) and lighting:
            if lighting.get("lamps_on") is True:
                bits.append("warm indoor lamps glowing")
            elif lighting.get("lamps_on") is False:
                bits.append("unlit indoor lamps")
            if lighting.get("curtain_open") is False:
                bits.append("curtains drawn")
            elif lighting.get("curtain_open") is True:
                bits.append("sunlight through open curtains")
            wview = str(lighting.get("window_view") or "").strip()
            if wview and wview != "auto":
                bits.append(f"window view: {wview[:32]}")
        if room is not None and room.furniture:
            furn_names: list[str] = []
            for item in room.furniture[:10]:
                if not isinstance(item, Mapping):
                    continue
                lbl = str(item.get("label") or item.get("type") or "").strip()
                if lbl and lbl not in furn_names:
                    furn_names.append(lbl[:20])
                if len(furn_names) >= 5:
                    break
            if furn_names:
                bits.append(f"visible room furnishings: {', '.join(furn_names)}")
        return ", ".join(bits)[:260]

    def _compose_scene_prompt(
        self,
        snap: SceneSnapshot,
        *,
        appearance_hint: str = "",
        today_outfit: str = "",
        room_visual_details: str = "",
        custom_note: str = "",
        refined_note: str = "",
        mode: str = "generate",
        prompt_mode: str = "blend_scene",
    ) -> str:
        eff_prompt_mode = _normalize_prompt_mode(prompt_mode)
        clean_note = _normalize_custom_note(
            custom_note,
            max_chars=MAX_PROMPT_OVERRIDE_CHARS if eff_prompt_mode == "raw_nai_tags" else MAX_CUSTOM_NOTE_CHARS,
        )
        clean_refined = str(refined_note or "").strip()[:480]
        effective_custom = clean_refined or clean_note

        # Mode 3: Native NAI / Danbooru tag passthrough — ZERO boilerplate wrapping!
        if eff_prompt_mode == "raw_nai_tags":
            return clean_note[:MAX_PROMPT_OVERRIDE_CHARS]

        concise_en_appearance = _extract_concise_en_appearance(appearance_hint)
        # Mode 2: Custom priority — strip conflicting default SFW/boilerplate & keep ONLY concise EN appearance cues!
        if eff_prompt_mode == "custom_priority":
            pieces: list[str] = []
            if effective_custom:
                pieces.append(effective_custom)
            if concise_en_appearance:
                pieces.append(concise_en_appearance)
            if not pieces:
                pieces.append(f"{snap.role_name}, {snap.place_name}")
            return ", ".join(p for p in pieces if p)[:MAX_PROMPT_OVERRIDE_CHARS]

        # Mode 1: Smart scene blend (default) — avoid dumping huge raw Chinese bios into T2I prompt
        blend_appearance = (
            concise_en_appearance
            if (appearance_hint and len(str(appearance_hint)) > 160 and _CJK_RE.search(str(appearance_hint)))
            else str(appearance_hint or "").strip()
        )

        w = snap.weather or {}
        cond = str(w.get("condition") or "晴朗")
        temp = w.get("temperature_c")
        temp_str = f"{temp}°C" if isinstance(temp, (int, float)) else ""
        solar_map = {
            "dawn": "soft dawn golden-rose light",
            "morning": "crisp natural morning sunlight",
            "afternoon": "warm gentle afternoon light",
            "dusk": "cinematic golden-hour sunset glow",
            "blue_hour": "blue hour twilight with warm streetlamps",
            "night": "serene night atmosphere with warm ambient lighting",
        }
        lighting = solar_map.get(snap.solar_phase, "soft cinematic natural light")
        env = "cozy atmospheric interior" if snap.indoor_or_outdoor == "indoor" else "scenic outdoor architectural view"
        room_part = f", inside {snap.room_name}" if snap.room_name else ""

        intent_probe = f"{clean_note} {clean_refined}".strip()
        override_weather = bool(intent_probe and _WEATHER_OVERRIDE_RE.search(intent_probe))
        override_lighting = bool(intent_probe and _LIGHTING_OVERRIDE_RE.search(intent_probe))
        override_framing = bool(intent_probe and _FRAMING_OVERRIDE_RE.search(intent_probe))

        # Sync live companion mood organically into character expression unless manually overridden
        live_mood = snap.live_mood if isinstance(snap.live_mood, Mapping) else None
        mood_fragments: list[str] = [f"expression & emotional state: {snap.mood_label or snap.mood}"]
        custom_mood_note = str(getattr(snap, "custom_mood_note", "") or "").strip()[:80]
        if custom_mood_note:
            mood_fragments.append(f"custom expression nuance: {custom_mood_note}")
        if live_mood and live_mood.get("synced") and not live_mood.get("manual_override"):
            summary = str(live_mood.get("mood_summary") or "").strip()
            if summary:
                mood_fragments.append(f"inner mood nuance: {summary[:120]}")
            intensity = str(live_mood.get("intensity") or "").strip().lower()
            if intensity:
                mood_fragments.append(f"emotional intensity: {intensity}")
            axes = live_mood.get("mood_axes")
            if isinstance(axes, Mapping) and axes:
                top_axes = sorted(
                    ((k, float(v)) for k, v in axes.items() if isinstance(v, (int, float))),
                    key=lambda kv: kv[1],
                    reverse=True,
                )
                if top_axes and top_axes[0][1] >= 6.0:
                    axis_hints = {
                        "joy": "gentle genuine warmth and bright relaxed eyes",
                        "sadness": "soft wistful gaze and quiet reflective posture",
                        "fear": "delicate cautious posture and tender vulnerability",
                        "anger": "subtly knitted brows and candid pouting composure",
                    }
                    hint = axis_hints.get(top_axes[0][0])
                    if hint:
                        mood_fragments.append(hint)
        mood_part = ", ".join(mood_fragments)

        is_commuting = snap.status == "commuting" and isinstance(snap.transit, Mapping)
        transit_setting = ""
        if is_commuting:
            tr = snap.transit or {}
            t_mode = str(tr.get("mode") or "walk").strip().lower()
            t_phase = _derive_transit_phase(tr)
            to_name = str(tr.get("to_place_name") or tr.get("to_city") or "destination").strip()
            if t_mode == "flight":
                if t_phase == "boarding":
                    cabin_desc = (
                        "inside cozy airplane passenger cabin seated by oval window during boarding and takeoff, "
                        "airport tarmac and jet wing outside, warm soft cabin lights"
                    )
                elif t_phase == "landing":
                    cabin_desc = (
                        "inside cozy airplane passenger cabin window seat descending toward destination skyline and coastline below the clouds, "
                        "wing tip catching soft light"
                    )
                else:
                    cabin_desc = (
                        "inside cozy airplane passenger cabin window seat at cruising altitude high above a sea of luminous clouds, "
                        "airplane wing visible through the oval window, gentle cabin reading glow"
                    )
                transit_setting = (
                    f"IN-TRANSIT AIRPLANE CABIN SCENE heading toward {to_name}: {cabin_desc}, "
                    "STRICT SETTING: inside aircraft cabin window seat, NO cafe table, NO coffee shop, NO restaurant, NO departure apartment interior"
                )
            elif t_mode in ("tram", "subway", "rail", "bus"):
                transit_setting = (
                    f"IN-TRANSIT RAIL/TRAM CARRIAGE SCENE heading toward {to_name}: "
                    "seated beside a wide carriage window inside a European tram or rail train, passing city streets, snow or seasonal scenery outside, "
                    "warm interior rails and seats, STRICT SETTING: inside transit carriage, NO departure cafe or bedroom interior"
                )
            elif t_mode in ("car", "taxi"):
                transit_setting = (
                    f"IN-TRANSIT CAR WINDOW SCENE heading toward {to_name}: "
                    "inside comfortable car passenger seat beside window with passing avenue lights and cinematic bokeh outside, "
                    "STRICT SETTING: inside moving vehicle, NO departure cafe or apartment interior"
                )
            elif t_mode == "ferry":
                transit_setting = (
                    f"IN-TRANSIT FERRY DECK SCENE heading toward {to_name}: "
                    "standing by railing on open ferry deck or sunlit cabin window overlooking sparkling waves and horizon breeze, "
                    "STRICT SETTING: on ferry vessel, NO indoor cafe or apartment room"
                )
            else:
                transit_setting = (
                    f"IN-TRANSIT STREET STROLL SCENE walking toward {to_name}: "
                    f"strolling outdoors along scenic {snap.city or ''} avenue or cobblestone street with passing streetscape, "
                    "STRICT SETTING: outdoor street in motion, NO indoor cafe table or departure room interior"
                )

        eff_mode = "edit" if str(mode or "generate").strip().lower() == "edit" else "generate"
        clean_outfit = str(today_outfit or "").strip()[:180]
        clean_room_visuals = str(room_visual_details or "").strip()[:240]
        if eff_mode == "edit":
            pieces = [
                "high quality anime slice-of-life illustration edit, preserve character identity and core spatial continuity from the provided reference artwork",
            ]
            if effective_custom:
                pieces.append(f"PRIMARY VISUAL ADJUSTMENTS: {effective_custom}")
            pieces.append(f"character: {snap.role_name}" + (f" ({blend_appearance})" if blend_appearance else ""))
            if clean_outfit:
                pieces.append(f"today's outfit: {clean_outfit}")
            if transit_setting:
                pieces.append(transit_setting)
            else:
                pieces.append(f"location context: {snap.city} {snap.place_name}{room_part}, {env}")
                if clean_room_visuals:
                    pieces.append(f"room interior details: {clean_room_visuals}")
            wl_parts: list[str] = []
            if not override_weather:
                wl_parts.append(f"{cond} {temp_str}".strip())
            if not override_lighting:
                wl_parts.append(lighting)
            if wl_parts:
                pieces.append(f"ambient context: {', '.join(wl_parts)}")
            pieces.append(mood_part)
            return ", ".join(p for p in pieces if p)[:2000]

        pieces = [
            "masterpiece, high quality anime slice-of-life illustration, cinematic composition, delicate lighting",
        ]
        if effective_custom:
            pieces.append(f"PRIMARY SCENE DIRECTIVE: {effective_custom}")
        if not override_framing:
            pieces.append(
                "balanced wide framing, generous headroom above character, natural breathing room at margins so character head and key props stay completely uncropped"
            )
        else:
            pieces.append("clean uncropped subject framing matching the requested shot composition")
        if transit_setting:
            pieces.extend(
                [
                    f"character: {snap.role_name}" + (f" ({blend_appearance})" if blend_appearance else ""),
                    *( [f"today's outfit: {clean_outfit}"] if clean_outfit else [] ),
                    transit_setting,
                    f"journey atmosphere: {snap.status_line or snap.activity}",
                ]
            )
        else:
            pieces.extend(
                [
                    f"character: {snap.role_name}" + (f" ({blend_appearance})" if blend_appearance else ""),
                    *( [f"today's outfit: {clean_outfit}"] if clean_outfit else [] ),
                    f"location: {snap.city} {snap.place_name}{room_part}, {env}",
                    *( [f"room interior details: {clean_room_visuals}"] if clean_room_visuals else [] ),
                    f"scene atmosphere: {snap.status_line or snap.activity}",
                ]
            )
        wl_parts = []
        if not override_weather:
            wl_parts.append(f"{cond} {temp_str}".strip())
        if not override_lighting:
            wl_parts.append(lighting)
        if wl_parts:
            pieces.append(f"weather & lighting: {', '.join(wl_parts)}")
        pieces.append(mood_part)
        return ", ".join(p for p in pieces if p)[:2000]

    def _discover_nai_api(self) -> Any | None:
        ctx = self._astrbot_context
        if ctx is None:
            api = self._host_api_fn()
            ctx = getattr(getattr(api, "controller", None), "context", None)
        getter = getattr(ctx, "get_registered_star", None) if ctx is not None else None
        if callable(getter):
            try:
                meta = getter("astrbot_plugin_nai_image")
                if meta is not None and getattr(meta, "activated", True) is True:
                    ext_api = getattr(getattr(meta, "star_cls", None), "extension_api", None)
                    if callable(getattr(ext_api, "generate_for_companion", None)):
                        return ext_api
            except Exception:
                pass
        return None

    async def _invoke_openai_compatible_image(
        self,
        prompt: str,
        *,
        operation: str = "generate",
        base_image: bytes | None = None,
        mask_bytes: bytes | None = None,
        reference_images: Sequence[bytes] = (),
        aspect_ratio: str = "3:2",
        negative_prompt: str = "",
    ) -> tuple[bytes, str, bool] | None:
        """Bridge 3: Direct OpenAI-compatible ``/images/generations`` & ``/images/edits``."""
        base_url = str(self.service.config.get("custom_image_api_url") or "").strip().rstrip("/")
        api_key = str(self.service.config.get("custom_image_api_key") or "").strip()
        model = str(self.service.config.get("custom_image_model") or "").strip()
        if not base_url or not api_key:
            return None

        try:
            import aiohttp
        except Exception:
            return None

        eff_ratio, target_w, target_h = resolve_aspect_ratio_dimensions(aspect_ratio)
        size = f"{target_w}x{target_h}"
        proxy_url = get_configured_proxy(self.service.config)
        bypass = normalize_bypass_domains(self.service.config.get("proxy_bypass_domains"))
        headers = {"Authorization": f"Bearer {api_key}"}

        is_edit = operation in ("edit", "mask_edit") and (base_image is not None or bool(reference_images))
        endpoint = f"{base_url}/images/edits" if is_edit else f"{base_url}/images/generations"
        eff_proxy, _ = resolve_effective_proxy(endpoint, proxy_url=proxy_url, bypass_domains=bypass)

        timeout = aiohttp.ClientTimeout(total=120.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                if is_edit:
                    form = aiohttp.FormData()
                    form.add_field("prompt", prompt)
                    if model:
                        form.add_field("model", model)
                    form.add_field("size", size)
                    form.add_field("response_format", "b64_json")
                    src = base_image or reference_images[0]
                    form.add_field("image", src, filename="source.png", content_type="image/png")
                    native_mask = False
                    if operation == "mask_edit" and mask_bytes is not None:
                        form.add_field("mask", mask_bytes, filename="mask.png", content_type="image/png")
                        native_mask = True
                    async with session.post(endpoint, headers=headers, data=form, proxy=eff_proxy) as resp:
                        if resp.status >= 400:
                            logger.debug("OpenAI-compatible /images/edits status=%s", resp.status)
                            return None
                        payload = await resp.json(content_type=None)
                else:
                    body: dict[str, Any] = {
                        "prompt": prompt,
                        "size": size,
                        "n": 1,
                        "response_format": "b64_json",
                    }
                    if model:
                        body["model"] = model
                    clean_neg = _normalize_negative_prompt(negative_prompt)
                    if clean_neg:
                        body["negative_prompt"] = clean_neg
                    native_mask = False
                    async with session.post(endpoint, headers=headers, json=body, proxy=eff_proxy) as resp:
                        if resp.status == 400 and "negative_prompt" in body:
                            body.pop("negative_prompt", None)
                            async with session.post(endpoint, headers=headers, json=body, proxy=eff_proxy) as retry_resp:
                                if retry_resp.status >= 400:
                                    logger.debug("OpenAI-compatible /images/generations status=%s", retry_resp.status)
                                    return None
                                payload = await retry_resp.json(content_type=None)
                        elif resp.status >= 400:
                            logger.debug("OpenAI-compatible /images/generations status=%s", resp.status)
                            return None
                        else:
                            payload = await resp.json(content_type=None)
        except Exception as exc:
            logger.debug("OpenAI-compatible image request skipped: %s", exc)
            return None

        items = payload.get("data") if isinstance(payload, Mapping) else None
        if not isinstance(items, list) or not items:
            return None
        first = items[0] if isinstance(items[0], Mapping) else {}
        if first.get("b64_json"):
            try:
                raw = base64.b64decode(str(first["b64_json"]))
                if detect_avatar_image_format(raw):
                    return raw, f"自定义生图服务 ({model or 'default'})", native_mask
            except Exception:
                return None
        if first.get("url"):
            try:
                status, raw, _ = await http_get_bytes(
                    str(first["url"]),
                    proxy_url=proxy_url,
                    bypass_domains=bypass,
                    timeout_seconds=30.0,
                    max_bytes=MAX_PHOTO_UPLOAD_BYTES,
                )
                if status == 200 and detect_avatar_image_format(raw):
                    return raw, f"自定义生图服务 ({model or 'default'})", native_mask
            except Exception:
                return None
        return None

    async def _invoke_image_backend(
        self,
        prompt: str,
        *,
        role_id: str,
        cache_key: str,
        operation: str = "generate",
        include_character: bool = True,
        base_image: bytes | None = None,
        reference_image_bytes: bytes | None = None,
        mask_bytes: bytes | None = None,
        structure_ref: bytes | None = None,
        reference_images: Sequence[bytes] = (),
        strength: float = 0.65,
        reference_mode: str = "img2img",
        aspect_ratio: str = "16:9",
        provider_preference: str = "",
        negative_prompt: str = "",
        prompt_format: str = "",
        nai_model_override: str = "",
        preserve_source_style: bool = True,
    ) -> tuple[bytes, str] | None:
        """Unified 3-bridge image generation/editing dispatcher.

        Returns ``(image_bytes, backend_label)`` (already mask-composited if
        ``operation == "mask_edit"`` and the chosen provider did not natively
        execute binary mask inpainting).
        """
        eff_base = base_image if base_image is not None else reference_image_bytes
        res = await self._invoke_image_backend_detailed(
            prompt,
            role_id=role_id,
            cache_key=cache_key,
            operation=operation,
            include_character=include_character,
            base_image=eff_base,
            reference_image_bytes=reference_image_bytes,
            mask_bytes=mask_bytes,
            structure_ref=structure_ref,
            reference_images=reference_images,
            strength=strength,
            reference_mode=reference_mode,
            aspect_ratio=aspect_ratio,
            provider_preference=provider_preference,
            negative_prompt=negative_prompt,
            prompt_format=prompt_format,
            nai_model_override=nai_model_override,
            preserve_source_style=preserve_source_style,
        )
        if res is None:
            return None
        img_bytes, backend_label, native_mask_applied = res
        if operation == "mask_edit" and eff_base is not None and mask_bytes is not None and not native_mask_applied:
            img_bytes = composite_masked_edit(eff_base, img_bytes, mask_bytes, feather_px=10)
        return img_bytes, backend_label

    async def _invoke_image_backend_detailed(
        self,
        prompt: str,
        *,
        role_id: str,
        cache_key: str,
        operation: str = "generate",
        include_character: bool = True,
        base_image: bytes | None = None,
        reference_image_bytes: bytes | None = None,
        mask_bytes: bytes | None = None,
        structure_ref: bytes | None = None,
        reference_images: Sequence[bytes] = (),
        strength: float = 0.65,
        reference_mode: str = "img2img",
        aspect_ratio: str = "16:9",
        provider_preference: str = "",
        negative_prompt: str = "",
        prompt_format: str = "",
        nai_model_override: str = "",
        preserve_source_style: bool = True,
    ) -> tuple[bytes, str, bool] | None:
        self._last_backend_meta = {}
        eff_base = base_image if base_image is not None else reference_image_bytes
        cfg_pref = str(self.service.config.get("image_backend_preference") or "auto").strip().lower()
        pref = (provider_preference or ("" if cfg_pref == "auto" else cfg_pref)).strip().lower()
        clean_neg = _normalize_negative_prompt(negative_prompt)
        eff_nai_model = str(nai_model_override or self.service.config.get("nai_model_override") or "").strip()
        api = self._host_api_fn()
        controller = getattr(api, "controller", None) if api is not None else None
        clamped_strength = max(0.25, min(0.90, float(strength)))

        # Build ordered bridge execution list respecting optional user preference
        order = ["private_companion", "nai_image", "openai_compatible"]
        if str(prompt_format or "").strip().lower() == "nai" and not pref:
            # Native NAI tag mode naturally prioritizes NAI plugin when no explicit backend override is set
            order = ["nai_image", "private_companion", "openai_compatible"]
        elif pref in order:
            order = [pref] + [p for p in order if p != pref]

        for bridge_id in order:
            # --- Bridge 1: private_companion (explicit hooks -> native image extension -> qzone_life_images) ---
            if bridge_id == "private_companion":
                # 1a. Explicit host methods (supports custom adapters & unit tests)
                if api is not None:
                    hook_names = (
                        ("edit_world_image", "generate_world_scene_image", "generate_scene_image")
                        if operation in ("edit", "mask_edit")
                        else ("generate_world_scene_image", "generate_scene_image")
                    )
                    for method_name in hook_names:
                        fn = getattr(api, method_name, None)
                        if not callable(fn):
                            continue
                        if operation in ("edit", "mask_edit") and method_name != "edit_world_image":
                            if not self._callable_supports_edit_kwargs(fn):
                                continue
                        try:
                            eff_ratio, target_w, target_h = resolve_aspect_ratio_dimensions(aspect_ratio)
                            target_size = f"{target_w}x{target_h}"
                            sig = inspect.signature(fn)
                            kwargs: dict[str, Any] = {"prompt": prompt, "role_id": role_id, "aspect_ratio": eff_ratio}
                            if "width" in sig.parameters:
                                kwargs["width"] = target_w
                            if "height" in sig.parameters:
                                kwargs["height"] = target_h
                            if "size" in sig.parameters:
                                kwargs["size"] = target_size
                            if "operation" in sig.parameters:
                                kwargs["operation"] = operation
                            if "base_image" in sig.parameters:
                                kwargs["base_image"] = eff_base
                            if "reference_image_bytes" in sig.parameters:
                                kwargs["reference_image_bytes"] = eff_base
                            if "mask_bytes" in sig.parameters:
                                kwargs["mask_bytes"] = mask_bytes
                            if "reference_images" in sig.parameters:
                                kwargs["reference_images"] = list(reference_images)
                            if "structure_ref" in sig.parameters:
                                kwargs["structure_ref"] = structure_ref
                            if "strength" in sig.parameters:
                                kwargs["strength"] = clamped_strength
                            if clean_neg:
                                if "negative_prompt" in sig.parameters:
                                    kwargs["negative_prompt"] = clean_neg
                                elif "negative" in sig.parameters:
                                    kwargs["negative"] = clean_neg
                            if prompt_format and "prompt_format" in sig.parameters:
                                kwargs["prompt_format"] = prompt_format
                            if eff_nai_model and "nai_model_override" in sig.parameters:
                                kwargs["nai_model_override"] = eff_nai_model
                            # Filter kwargs to accepted parameters unless **kwargs present
                            accepts_var_kw = any(
                                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                            )
                            if accepts_var_kw:
                                kwargs.setdefault("operation", operation)
                                kwargs.setdefault("width", target_w)
                                kwargs.setdefault("height", target_h)
                                kwargs.setdefault("size", target_size)
                                if eff_base is not None:
                                    kwargs.setdefault("base_image", eff_base)
                                    kwargs.setdefault("reference_image_bytes", eff_base)
                                if clean_neg:
                                    kwargs.setdefault("negative_prompt", clean_neg)
                                if prompt_format:
                                    kwargs.setdefault("prompt_format", prompt_format)
                                if eff_nai_model:
                                    kwargs.setdefault("nai_model_override", eff_nai_model)
                            else:
                                kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
                            res = fn(**kwargs)
                            if inspect.isawaitable(res):
                                res = await res
                            img_bytes = self._coerce_image_bytes(res)
                            if img_bytes is not None:
                                native_mask = bool(
                                    isinstance(res, Mapping) and res.get("native_mask_applied", False)
                                )
                                return img_bytes, "陪伴插件场景生图接口", native_mask
                        except Exception as exc:
                            logger.debug("Host %s skipped: %s", method_name, exc)

                # 1b. Private Companion native image extension (ImageInvocation + ReferenceImage!)
                if controller is not None:
                    native_ext = getattr(controller, "native_extensions", None)
                    svc_getter = getattr(native_ext, "service", None) if native_ext is not None else None
                    if callable(svc_getter):
                        try:
                            img_ext = svc_getter("image")
                            provider = (
                                img_ext.companion_v2_native()
                                if img_ext is not None and callable(getattr(img_ext, "companion_v2_native", None))
                                else None
                            )
                            owner = getattr(provider, "owner", None) if provider is not None else None
                            if owner is not None and callable(getattr(owner, "execute", None)):
                                from importlib import import_module

                                types_mod = import_module(type(owner).__module__.rsplit(".", 1)[0] + ".types")
                                inv_cls = getattr(types_mod, "ImageInvocation", None)
                                ref_cls = getattr(types_mod, "ReferenceImage", None)
                                if inv_cls is not None:
                                    got = await self._run_companion_native_owner(
                                        owner=owner,
                                        inv_cls=inv_cls,
                                        ref_cls=ref_cls,
                                        prompt=prompt,
                                        role_id=role_id,
                                        cache_key=cache_key,
                                        operation=operation,
                                        include_character=include_character,
                                        base_image=eff_base,
                                        mask_bytes=mask_bytes,
                                        structure_ref=structure_ref,
                                        reference_images=reference_images,
                                        aspect_ratio=aspect_ratio,
                                    )
                                    if got is not None:
                                        return got
                        except Exception as exc:
                            logger.debug("native image extension fallback: %s", exc)

                # 1c. Private Companion supervised qzone_life_images (generate only when no mask/refs)
                if controller is not None and operation == "generate" and not structure_ref and not reference_images:
                    session = getattr(controller, "session", None) or getattr(controller, "last_session", None)
                    app = getattr(session, "application", None) if session is not None else None
                    life_images = getattr(app, "qzone_life_images", None) if app is not None else None
                    context = getattr(getattr(session, "profile", None), "target", None) if session is not None else None
                    if life_images is not None and context is not None and callable(getattr(life_images, "generate", None)):
                        try:
                            op_key = f"map-art-{cache_key}-{uuid4().hex[:8]}"
                            eff_ratio, target_w, target_h = resolve_aspect_ratio_dimensions(aspect_ratio)
                            life_kwargs: dict[str, Any] = {
                                "operation_key": op_key,
                                "include_character": include_character,
                            }
                            try:
                                life_sig = inspect.signature(life_images.generate)
                                life_var_kw = any(
                                    p.kind == inspect.Parameter.VAR_KEYWORD for p in life_sig.parameters.values()
                                )
                                if life_var_kw or "aspect_ratio" in life_sig.parameters:
                                    life_kwargs["aspect_ratio"] = eff_ratio
                                if "width" in life_sig.parameters:
                                    life_kwargs["width"] = target_w
                                if "height" in life_sig.parameters:
                                    life_kwargs["height"] = target_h
                            except Exception:
                                pass
                            generated = await asyncio.wait_for(
                                life_images.generate(context, prompt, **life_kwargs),
                                timeout=120.0,
                            )
                            img_bytes = self._coerce_image_bytes(generated)
                            if img_bytes is not None:
                                return img_bytes, "陪伴插件原生生图", False
                        except Exception as exc:
                            logger.debug("qzone_life_images.generate fallback: %s", exc)

            # --- Bridge 2: astrbot_plugin_nai_image ---
            if bridge_id == "nai_image":
                nai_api = self._discover_nai_api()
                if nai_api is not None:
                    got = await self._run_nai_bridge(
                        nai_api=nai_api,
                        prompt=prompt,
                        role_id=role_id,
                        operation=operation,
                        include_character=include_character,
                        base_image=eff_base,
                        structure_ref=structure_ref,
                        reference_images=reference_images,
                        strength=clamped_strength,
                        reference_mode=reference_mode,
                        aspect_ratio=aspect_ratio,
                        negative_prompt=clean_neg,
                        prompt_format=prompt_format,
                        nai_model_override=eff_nai_model,
                        preserve_source_style=preserve_source_style,
                    )
                    if got is not None:
                        return got

            # --- Bridge 3: Direct OpenAI-compatible API ---
            if bridge_id == "openai_compatible" and self._has_custom_openai_image_api():
                got = await self._invoke_openai_compatible_image(
                    prompt,
                    operation=operation,
                    base_image=eff_base or structure_ref,
                    mask_bytes=mask_bytes,
                    reference_images=reference_images,
                    aspect_ratio=aspect_ratio,
                    negative_prompt=clean_neg,
                )
                if got is not None:
                    return got

        return None

    async def _run_companion_native_owner(
        self,
        *,
        owner: Any,
        inv_cls: Any,
        ref_cls: Any,
        prompt: str,
        role_id: str,
        cache_key: str,
        operation: str,
        include_character: bool,
        base_image: bytes | None,
        mask_bytes: bytes | None,
        structure_ref: bytes | None,
        reference_images: Sequence[bytes],
        aspect_ratio: str,
    ) -> tuple[bytes, str, bool] | None:
        subject_mode = "character" if include_character else "scene_only"
        eff_ratio, target_w, target_h = resolve_aspect_ratio_dimensions(aspect_ratio)
        backend_obj = getattr(owner, "backend", None)
        backend_cls = type(backend_obj).__name__ if backend_obj is not None else ""
        backend_kind = str(getattr(backend_obj, "backend", "") or "").strip().lower()
        # NAIImageBackend translates width/height into request["size"], dropping request["ratio"],
        # which hits astrbot_plugin_nai_image's _coerce_size() bucketizer ("横图"=1216x832).
        # Keeping {"aspect_ratio": eff_ratio} for NAI/OutputRoutingBackend preserves exact 64px
        # dimensions across NAI (_COMPANION_OPENAI_RATIO_SIZES), OpenAI, SD & ComfyUI alike;
        # non-NAI owners additionally receive explicit width/height.
        uses_nai_router = backend_cls in ("NAIImageBackend", "OutputRoutingBackend") or backend_kind in ("nai", "auto")
        ratio_params: dict[str, Any] = (
            {"aspect_ratio": eff_ratio}
            if uses_nai_router
            else {"aspect_ratio": eff_ratio, "width": target_w, "height": target_h}
        )

        def _make_ref(raw: bytes, role: str, idx: int) -> Any:
            if ref_cls is None:
                return None
            mime = (detect_avatar_image_format(raw) or ("image/png", "png"))[0]
            ref_id = f"ref_{idx}_{role}"
            try:
                ref_params = inspect.signature(ref_cls).parameters
            except Exception:
                ref_params = {}
            if "data" in ref_params and "sha256" in ref_params:
                digest = hashlib.sha256(raw).hexdigest()
                try:
                    return ref_cls(
                        reference_id=ref_id,
                        data=raw,
                        source_key=f"map-companion:{cache_key}:{ref_id}",
                        sha256=digest,
                        role=role,
                    )
                except TypeError:
                    return ref_cls(ref_id, raw, f"map-companion:{cache_key}:{ref_id}", digest, role)
            try:
                return ref_cls(
                    reference_id=ref_id,
                    role=role,
                    mime_type=mime,
                    content=raw,
                )
            except TypeError:
                return ref_cls(ref_id, role, mime, raw)

        async def _execute_once(op_name: str, refs: tuple[Any, ...], params: dict[str, Any]) -> bytes | None:
            op_key = f"map-{op_name}-{cache_key}-{uuid4().hex[:8]}"
            inv = inv_cls(
                f"map-companion-{role_id}",
                op_key,
                op_key,
                op_key,
                op_name,
                prompt,
                parameters=params,
                envelope={"image_intent": {"subject_mode": subject_mode}},
            )
            kwargs: dict[str, Any] = {"before_dispatch": lambda: True}
            if refs:
                kwargs["references"] = refs
            op_res = await asyncio.wait_for(owner.execute(inv, **kwargs), timeout=120.0)
            if isinstance(op_res, dict) and op_res.get("state") == "succeeded":
                artifacts = (op_res.get("receipt") or {}).get("artifacts") or []
                if artifacts:
                    art_id = artifacts[0].get("artifact_id")
                    if art_id and hasattr(owner, "store"):
                        _meta, raw = owner.store.artifact(op_res["scope"], art_id)
                        return self._coerce_image_bytes(raw)
            return None

        # Mask-edit path: first try native binary mask_edit (exact 2 refs, NO aspect_ratio), then fallback to edit!
        if operation == "mask_edit" and base_image is not None and mask_bytes is not None and ref_cls is not None:
            norm_base, norm_mask, _ = normalize_mask_pair(base_image, mask_bytes)
            r_src = _make_ref(norm_base, "edit_source", 0)
            r_msk = _make_ref(norm_mask, "edit_mask", 1)
            if r_src is not None and r_msk is not None:
                try:
                    raw = await _execute_once("mask_edit", (r_src, r_msk), {})
                    if raw is not None:
                        return raw, "陪伴插件原生蒙版改图", True
                except Exception as exc:
                    logger.debug("native mask_edit unsupported/failed (%s); falling back to edit + feathered composite", exc)
                # Fallback to reference-edit (unmasked preservation handled by composite_masked_edit)
                refs_edit = [r_src]
                for i, extra in enumerate(list(reference_images)[:MAX_REFERENCE_IMAGES], start=1):
                    rr = _make_ref(extra, "style", i)
                    if rr is not None:
                        refs_edit.append(rr)
                raw = await _execute_once("edit", tuple(refs_edit), {})
                if raw is not None:
                    return raw, "陪伴插件参考改图", False
            return None

        # Reference-guided edit / structure-ref generation
        has_refs = bool(base_image or structure_ref or reference_images)
        if has_refs and ref_cls is not None:
            refs_list: list[Any] = []
            primary = base_image or structure_ref
            if primary is not None:
                r0 = _make_ref(primary, "edit_source", 0)
                if r0 is not None:
                    refs_list.append(r0)
            for idx, extra in enumerate(list(reference_images)[:MAX_REFERENCE_IMAGES], start=1):
                r_ex = _make_ref(extra, "style" if primary is not None else "scene", idx)
                if r_ex is not None:
                    refs_list.append(r_ex)
            if refs_list:
                raw = await _execute_once("edit", tuple(refs_list), dict(ratio_params))
                if raw is not None:
                    return raw, "陪伴插件参考生图", False
            if operation == "edit":
                return None

        if operation in ("edit", "mask_edit"):
            return None

        raw = await _execute_once("generate", (), dict(ratio_params))
        if raw is not None:
            return raw, "陪伴插件图像服务", False
        return None

    async def _run_nai_bridge(
        self,
        *,
        nai_api: Any,
        prompt: str,
        role_id: str,
        operation: str,
        include_character: bool,
        base_image: bytes | None,
        structure_ref: bytes | None,
        reference_images: Sequence[bytes],
        strength: float,
        reference_mode: str,
        aspect_ratio: str,
        negative_prompt: str = "",
        prompt_format: str = "",
        nai_model_override: str = "",
        preserve_source_style: bool = True,
    ) -> tuple[bytes, str, bool] | None:
        primary_ref = base_image or structure_ref
        all_refs: list[tuple[bytes, str]] = []
        if primary_ref is not None:
            all_refs.append((primary_ref, "edit_source"))
        for extra in list(reference_images)[:MAX_REFERENCE_IMAGES]:
            all_refs.append((extra, "style" if primary_ref is not None else "scene"))

        tmp_ctx = tempfile.TemporaryDirectory(prefix="mc_nai_refs_") if all_refs else None
        try:
            ref_paths: list[str] = []
            ref_roles: list[str] = []
            if tmp_ctx is not None:
                tmp_dir = Path(tmp_ctx.name)
                for idx, (raw, role) in enumerate(all_refs):
                    ext = (detect_avatar_image_format(raw) or ("image/png", "png"))[1]
                    p = tmp_dir / f"ref_{idx}.{ext}"
                    p.write_bytes(raw)
                    ref_paths.append(str(p))
                    ref_roles.append(role)

            is_edit_flow = bool(ref_paths) or operation in ("edit", "mask_edit")
            eff_mode = "img2img" if primary_ref is not None else (
                reference_mode if reference_mode in ("img2img", "vibe", "director") else "vibe"
            )
            eff_prompt_format = str(prompt_format or "").strip().lower()
            is_raw_nai = eff_prompt_format == "nai"
            eff_model = str(nai_model_override or "").strip()
            plugin_model = self._get_nai_plugin_configured_model()
            active_model = eff_model or plugin_model

            eff_ratio, target_w, target_h = resolve_aspect_ratio_dimensions(aspect_ratio)
            req: dict[str, Any] = {
                "prompt_text": prompt,
                "workflow_kind": "edit" if is_edit_flow else ("generate" if include_character else "text2img"),
                "session_key": f"map-companion-{role_id}",
                "character_source": "none" if is_raw_nai else ("companion" if include_character else "none"),
                "subject_mode": (
                    "edit_preserve"
                    if is_edit_flow
                    else ("scene_only" if (is_raw_nai or not include_character) else "character")
                ),
                "ratio": eff_ratio,
                "width": target_w,
                "height": target_h,
                "allow_fallback_references": False,
                "preserve_source_style": False if is_raw_nai else bool(preserve_source_style),
            }
            if is_edit_flow:
                req["size"] = f"{target_w}x{target_h}"
            if eff_prompt_format:
                req["prompt_format"] = eff_prompt_format
            clean_neg = _normalize_negative_prompt(negative_prompt)
            if clean_neg:
                req["negative"] = clean_neg
                req["uc"] = clean_neg
                req["negative_prompt"] = clean_neg
                req["negative_mode"] = "replace" if is_raw_nai else "merge"
            if eff_model:
                req["model_override"] = eff_model
                req["model"] = eff_model
                req["nai_model_override"] = eff_model
            if ref_paths:
                req["reference_image_paths"] = ref_paths
                req["reference_roles"] = ref_roles
                req["reference_mode"] = eff_mode
                req["strength"] = strength

            # Detect *-curated model + NSFW tag mismatch proactively
            curated_warning: dict[str, Any] | None = None
            if active_model and "curated" in active_model.lower() and _NSFW_TAG_RE.search(prompt):
                curated_warning = {
                    "active": True,
                    "code": "curated_nsfw_warning",
                    "active_model": active_model,
                    "recommended_model": "nai-diffusion-5-full",
                    "message": (
                        f"当前 NAI 模型为「{active_model}」（Curated 审查版），可能屏蔽或弱化 NSFW / explicit 标签。"
                        "可点击下方按钮一键切换至「nai-diffusion-5-full」重绘。"
                    ),
                }

            res = await asyncio.wait_for(nai_api.generate_for_companion(self, req), timeout=120.0)
            if isinstance(res, Mapping):
                res_meta = res.get("metadata") if isinstance(res.get("metadata"), Mapping) else {}
                reported_model = str(
                    res.get("actual_model") or res_meta.get("actual_model") or active_model
                ).strip()
                if reported_model:
                    active_model = reported_model
                raw_warn = res.get("curated_nsfw_warning") or res_meta.get("curated_nsfw_warning")
                if raw_warn:
                    if isinstance(raw_warn, Mapping):
                        curated_warning = {
                            "active": True,
                            "code": "curated_nsfw_warning",
                            "active_model": str(raw_warn.get("active_model") or active_model),
                            "recommended_model": str(raw_warn.get("recommended_model") or "nai-diffusion-5-full"),
                            "message": str(
                                raw_warn.get("message")
                                or "检测到 NAI Curated 模型与 NSFW 标签冲突，建议一键切换至 nai-diffusion-5-full。"
                            ),
                        }
                    else:
                        curated_warning = {
                            "active": True,
                            "code": "curated_nsfw_warning",
                            "active_model": active_model,
                            "recommended_model": "nai-diffusion-5-full",
                            "message": str(raw_warn) if isinstance(raw_warn, str) and len(raw_warn) > 4 else (
                                f"当前 NAI 模型为「{active_model or 'curated'}」（Curated 审查版），检测到 NSFW 标签冲突，建议一键切换至 nai-diffusion-5-full。"
                            ),
                        }
            if curated_warning:
                self._last_backend_meta["curated_nsfw_warning"] = curated_warning
            if active_model:
                self._last_backend_meta["nai_model_used"] = active_model

            img_bytes = self._coerce_image_bytes(res)
            if img_bytes is not None:
                return img_bytes, "NAI 生图插件", False
            return None
        except Exception as exc:
            logger.debug("NAI plugin generation fallback: %s", exc)
            return None
        finally:
            if tmp_ctx is not None:
                try:
                    tmp_ctx.cleanup()
                except Exception:
                    pass

    @staticmethod
    def _coerce_image_bytes(obj: Any) -> bytes | None:
        if obj is None:
            return None
        if isinstance(obj, (bytes, bytearray, memoryview)):
            raw = bytes(obj)
            return raw if (12 <= len(raw) <= MAX_PHOTO_UPLOAD_BYTES and detect_avatar_image_format(raw)) else None
        if isinstance(obj, Path):
            if obj.is_file() and obj.stat().st_size <= MAX_PHOTO_UPLOAD_BYTES:
                raw = obj.read_bytes()
                return raw if detect_avatar_image_format(raw) else None
            return None
        if isinstance(obj, str):
            text = obj.strip()
            if text.startswith("data:") and ";base64," in text.lower():
                try:
                    raw = base64.b64decode(text.split(",", 1)[1], validate=True)
                    return raw if detect_avatar_image_format(raw) else None
                except Exception:
                    return None
            p = Path(text)
            if p.is_file() and p.stat().st_size <= MAX_PHOTO_UPLOAD_BYTES:
                raw = p.read_bytes()
                return raw if detect_avatar_image_format(raw) else None
            return None
        if isinstance(obj, Mapping):
            for key in ("content", "bytes", "image_bytes", "data"):
                if key in obj:
                    got = SceneArtBackendsMixin._coerce_image_bytes(obj[key])
                    if got is not None:
                        return got
            for key in ("path", "file_path", "image_path", "data_url"):
                if key in obj:
                    got = SceneArtBackendsMixin._coerce_image_bytes(obj[key])
                    if got is not None:
                        return got
            for key in ("images", "image_paths", "paths"):
                seq = obj.get(key)
                if isinstance(seq, (list, tuple)) and seq:
                    got = SceneArtBackendsMixin._coerce_image_bytes(seq[0])
                    if got is not None:
                        return got
            return None
        for attr in ("content", "bytes", "image_bytes", "data", "path", "file_path", "image_path", "data_url"):
            val = getattr(obj, attr, None)
            if val is not None:
                got = SceneArtBackendsMixin._coerce_image_bytes(val)
                if got is not None:
                    return got
        return None

    @staticmethod
    def _detect_image_size_str(raw_bytes: bytes) -> str:
        if Image is None or not raw_bytes:
            return ""
        try:
            with Image.open(io.BytesIO(raw_bytes)) as im:
                w, h = im.size
                if w > 0 and h > 0:
                    return f"{w}x{h}"
        except Exception:
            pass
        return ""

    async def _register_scene_art_in_companion_album(
        self,
        *,
        image_path: Path,
        raw_bytes: bytes,
        cache_key: str,
        role_id: str,
        prompt: str,
        model: str,
        caption: str = "",
        source_label: str = "",
        scope_kind: str = "private",
        created_at: str | None = None,
        allow_replace_cache_key: bool = False,
    ) -> dict[str, Any]:
        """Best-effort registration of any generated scene artwork into private_companion 「产出图库」."""
        if str(scope_kind or "private").strip().lower() != "private":
            return {"recorded": False, "skipped": True, "reason": "non_private_scope"}
        size_str = self._detect_image_size_str(raw_bytes)
        if self._companion_bridge is not None and callable(
            getattr(self._companion_bridge, "record_external_album_image", None)
        ):
            try:
                return await self._companion_bridge.record_external_album_image(
                    image_path=image_path,
                    content=raw_bytes,
                    cache_key=cache_key,
                    role_id=role_id,
                    prompt=prompt,
                    caption=caption,
                    source_label=source_label,
                    model=model,
                    size=size_str,
                    created_at=created_at,
                    scope_kind=scope_kind,
                    tool_name="map_companion.scene_artwork",
                    source_plugin=PLUGIN_ID,
                    allow_replace_cache_key=allow_replace_cache_key,
                )
            except Exception as exc:
                logger.debug("CompanionBridge.record_external_album_image skipped: %s", exc)
                return {"recorded": False, "skipped": True, "reason": "error", "error": str(exc)}

        plugin_ref = (
            self._plugin
            or (getattr(self._companion_bridge, "_plugin", None) if self._companion_bridge is not None else None)
            or self
        )
        return await invoke_external_album_image_registration(
            service=self.service,
            host_api=self._host_api_fn(),
            plugin=plugin_ref,
            image_path=image_path,
            content=raw_bytes,
            cache_key=cache_key,
            role_id=role_id,
            prompt=prompt,
            caption=caption,
            source_label=source_label,
            model=model,
            size=size_str,
            created_at=created_at,
            scope_kind=scope_kind,
            tool_name="map_companion.scene_artwork",
            source_plugin=PLUGIN_ID,
            allow_replace_cache_key=allow_replace_cache_key,
        )

    @staticmethod
    def _resolve_scene_art_source_label(trigger_source: str, mode: str, has_custom: bool) -> str:
        ts = str(trigger_source or "").strip().lower()
        if ts == "auto" or ts.startswith("auto:"):
            return "地图场景 · 自动绘景"
        if mode == "edit" or ts == "manual_edit":
            return "地图场景 · 微调重绘"
        if has_custom or ts == "manual_custom":
            return "地图场景 · 定制重绘"
        return "地图场景 · 手动绘景"

    def _load_scene_edit_base_bytes(self, cache_key: str, base_cache_key: str = "") -> tuple[bytes, str] | None:
        clean_base_key = str(base_cache_key or "").strip()
        if clean_base_key and _SAFE_KEY_RE.fullmatch(clean_base_key):
            loaded = self._read_image_by_key(self.scene_art_dir, clean_base_key)
            if loaded is not None:
                return loaded[0], clean_base_key
        loaded = self._read_image_by_key(self.scene_art_dir, cache_key)
        if loaded is not None:
            return loaded[0], cache_key
        return None

    async def validate_scene_art_request(
        self,
        *,
        role_id: str | None = None,
        place_id: str | None = None,
        mode: str = "generate",
        custom_note: str = "",
        prompt_override: str = "",
        base_cache_key: str = "",
        scope_kind: str = "private",
    ) -> dict[str, Any] | None:
        """Fast pre-flight validation before enqueuing detached background art jobs.

        Returns an error response dict if invalid/unsupported, or ``None`` when valid.
        """
        eff_mode = str(mode or "generate").strip().lower()
        if eff_mode not in ("generate", "edit"):
            return {
                "ok": False,
                "code": "invalid_mode",
                "mode": eff_mode,
                "message": "生图模式仅支持 generate（按需求重绘）或 edit（基于当前图微调）。",
            }
        if eff_mode != "edit":
            return None

        eff_scope = "group" if str(scope_kind or "private").strip().lower() == "group" else "private"
        rid, world, presence, current_place = await asyncio.to_thread(
            self.service.resolve_active_context, role_id=role_id
        )
        target_place = (
            await asyncio.to_thread(self.service.storage.get_place, world.world_id, place_id)
            if place_id
            else None
        ) or current_place
        snap = await self.service._build_snapshot_async(
            world=world, presence=presence, place=target_place, scope_kind=eff_scope
        )
        sig_parts = _extract_scene_signature_parts(snap)
        cache_key = _scene_cache_key(
            rid,
            target_place.place_id,
            snap.solar_phase,
            sig_parts["weather_code"],
            room_id=sig_parts["room_id"],
            mood_label=sig_parts["mood_label"],
            transit_bucket=sig_parts["transit_bucket"],
        )
        caps = self.get_scene_art_capabilities(snap)
        base_found = self._load_scene_edit_base_bytes(cache_key, base_cache_key=base_cache_key)
        if base_found is None:
            return {
                "ok": False,
                "code": "edit_base_image_missing",
                "mode": "edit",
                "scene_art": self.get_scene_art_info(snap, include_data_url=False),
                "capabilities": caps,
                "message": "当前地点尚未生成场景底图，暂无法使用「基于当前图微调」。请先使用「按需求重绘」生成一幅场景图。",
            }
        if not _normalize_custom_note(custom_note) and not str(prompt_override or "").strip():
            return {
                "ok": False,
                "code": "edit_instruction_required",
                "mode": "edit",
                "scene_art": self.get_scene_art_info(snap, include_data_url=False),
                "capabilities": caps,
                "message": "请填写希望基于当前场景图微调的画面需求，或在高级提示词中说明修改方向。",
            }
        if not caps.get("scene_art_edit_supported") and not self._is_image_backend_patched():
            return {
                "ok": False,
                "code": "edit_mode_unsupported",
                "mode": "edit",
                "scene_art": self.get_scene_art_info(snap, include_data_url=False),
                "capabilities": caps,
                "message": str(
                    caps.get("scene_art_edit_reason")
                    or "当前生图后端不支持基于当前图微调，请切换为「按需求重绘（文生图）」。"
                ),
            }
        return None

    async def preview_scene_prompt(
        self,
        *,
        role_id: str | None = None,
        place_id: str | None = None,
        custom_note: str = "",
        mode: str = "generate",
        prompt_mode: str = "blend_scene",
        negative_prompt: str = "",
        nai_model_override: str = "",
        llm_provider_id: str = "",
        refine_prompt_with_llm: bool | None = None,
        scope_kind: str = "private",
    ) -> dict[str, Any]:
        """Return the composed scene artwork prompt preview for the advanced UI panel."""
        eff_scope = "group" if str(scope_kind or "private").strip().lower() == "group" else "private"
        eff_mode = "edit" if str(mode or "generate").strip().lower() == "edit" else "generate"
        eff_prompt_mode = _normalize_prompt_mode(prompt_mode)
        clean_negative = _normalize_negative_prompt(negative_prompt)
        rid, world, presence, current_place = await asyncio.to_thread(
            self.service.resolve_active_context, role_id=role_id
        )
        target_place = (
            await asyncio.to_thread(self.service.storage.get_place, world.world_id, place_id)
            if place_id
            else None
        ) or current_place
        snap = await self.service._build_snapshot_async(
            world=world, presence=presence, place=target_place, scope_kind=eff_scope
        )
        api = self._host_api_fn()
        controller = getattr(api, "controller", None) if api is not None else None
        appearance = self._read_role_appearance_hints(controller)
        today_outfit = self._read_today_outfit(controller)
        room_visual_details = self._read_current_room_visual_details(snap)
        clean_note = _normalize_custom_note(
            custom_note,
            max_chars=MAX_PROMPT_OVERRIDE_CHARS if eff_prompt_mode == "raw_nai_tags" else MAX_CUSTOM_NOTE_CHARS,
        )

        refined_note = ""
        used_llm = False
        refine_status = "not_needed"
        refine_warning = ""
        used_provider_id = ""
        should_refine = False
        if eff_prompt_mode != "raw_nai_tags":
            should_refine = (
                bool(clean_note)
                if refine_prompt_with_llm is True
                else (
                    False
                    if refine_prompt_with_llm is False
                    else bool(clean_note and _CJK_RE.search(clean_note) and (self._is_llm_refine_available() or bool(str(llm_provider_id or "").strip())))
                )
            )
            if refine_prompt_with_llm is False:
                refine_status = "skipped"
        else:
            refine_status = "skipped"

        if should_refine:
            rinfo = await self._refine_custom_note_detailed(
                snap,
                clean_note,
                mode=eff_mode,
                prompt_mode=eff_prompt_mode,
                provider_id=llm_provider_id,
            )
            refined_note = str(rinfo.get("refined") or "")
            used_llm = bool(rinfo.get("used_llm"))
            refine_status = str(rinfo.get("status") or "failed")
            refine_warning = str(rinfo.get("warning") or "")
            used_provider_id = str(rinfo.get("provider_id") or "")

        prompt = self._compose_scene_prompt(
            snap,
            appearance_hint=appearance,
            today_outfit=today_outfit,
            room_visual_details=room_visual_details,
            custom_note=clean_note,
            refined_note=refined_note,
            mode=eff_mode,
            prompt_mode=eff_prompt_mode,
        )
        caps = self.get_scene_art_capabilities(snap)
        art_info = self.get_scene_art_info(snap, include_data_url=False)
        eff_nai_model = str(nai_model_override or self.service.config.get("nai_model_override") or self._get_nai_plugin_configured_model() or "").strip()
        curated_warn = None
        if eff_nai_model and "curated" in eff_nai_model.lower() and _NSFW_TAG_RE.search(f"{clean_note} {prompt}"):
            curated_warn = {
                "active": True,
                "code": "curated_nsfw_warning",
                "active_model": eff_nai_model,
                "recommended_model": "nai-diffusion-5-full",
                "message": (
                    f"当前 NAI 模型为「{eff_nai_model}」（Curated 审查版），可能屏蔽 NSFW / explicit 标签。"
                    "建议一键切换至「nai-diffusion-5-full」。"
                ),
            }
        return {
            "ok": True,
            "prompt": prompt,
            "negative_prompt": clean_negative,
            "mode": eff_mode,
            "prompt_mode": eff_prompt_mode,
            "custom_note": clean_note,
            "refined_note": refined_note,
            "llm_refined": used_llm,
            "llm_refine_status": refine_status,
            "llm_refine_warning": refine_warning,
            "llm_provider_used": used_provider_id,
            "curated_nsfw_warning": curated_warn,
            "suggested_actions": ["switch_prompt_llm", "use_raw_nai_tags"] if refine_status in ("refused", "failed", "unavailable") else [],
            "llm_refine_available": bool(caps.get("scene_art_llm_refine_available")),
            "edit_supported": bool(caps.get("scene_art_edit_supported")),
            "edit_ready": bool(caps.get("scene_art_edit_ready")),
            "edit_reason": str(caps.get("scene_art_edit_reason") or ""),
            "has_base_art": bool(art_info.get("has_art")),
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "cache_key": str(art_info.get("cache_key") or ""),
        }
