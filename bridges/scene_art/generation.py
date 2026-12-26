"""Scene art generation, illustrated floorplan/vector map studio and masked backdrop editing mixin."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import inspect
import io
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import diagnostics
from ..extension_window import ExtensionWindow
from .common import *  # noqa: F401,F403
from .common import (
    ArtVisionReviewGate,
    DEFAULT_ROLE_ID,
    Image,
    ImageFilter,
    ImageOps,
    IndoorSpace,
    MapCompanionService,
    MediaTarget,
    PLUGIN_ID,
    PlaceNode,
    SceneSnapshot,
    SUPPORTED_REFERENCE_MIME_TYPES,
    World,
    _ASCII_LETTER_RE,
    _CJK_RE,
    _FURNITURE_EN,
    _INLINE_PREVIEW_CACHE,
    _IMAGE_EXTS,
    _IMAGE_TASK_RECEIPT,
    _MARKER_NAME_RE,
    _SAFE_KEY_RE,
    _TERRAIN_PROMPT_HINTS,
    _UNSAFE_MARKUP_RE,
    _derive_transit_phase,
    _extract_concise_en_appearance,
    _extract_scene_signature_parts,
    _make_inline_preview,
    _make_inline_preview_async,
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
    photo_capture,
    normalize_bypass_domains,
    normalize_scene_auto_cooldown,
    normalize_scene_auto_daily_limit,
    resolve_effective_proxy,
    resolve_photo_pin_coords,
    sanitize_role_slug,
    utc_now_iso,
    validate_avatar_filename,
)


class SceneArtGenerationMixin:
    async def generate_scene_art(
        self,
        *,
        role_id: str | None = None,
        place_id: str | None = None,
        force: bool = False,
        pin_to_place: bool = True,
        custom_note: str = "",
        caption: str = "",
        aspect_ratio: str = "",
        scope_kind: str = "private",
        trigger_source: str = "manual",
        selected_place: bool | None = None,
        arrival_log_id: str = "",
        mode: str = "generate",
        prompt_mode: str = "blend_scene",
        negative_prompt: str = "",
        llm_provider_id: str = "",
        refine_prompt_with_llm: bool | None = None,
        save_to_companion_album: bool = True,
        prompt_override: str = "",
        base_cache_key: str = "",
        companion_image_route: str = "",
        preferred_route: str = "",
    ) -> dict[str, Any]:
        """Generate (or edit / return cached) real AI scene art for the active or target place."""
        eff_scope = "group" if str(scope_kind or "private").strip().lower() == "group" else "private"
        raw_ratio = str(aspect_ratio or "").strip()
        if not raw_ratio:
            try:
                raw_ratio = str(((await asyncio.to_thread(self.service.get_ui_prefs)) or {}).get("scene_art_aspect_ratio") or "").strip()
            except Exception:
                raw_ratio = ""
        eff_ratio, _target_w, _target_h = resolve_aspect_ratio_dimensions(raw_ratio or "16:9")
        eff_mode = str(mode or "generate").strip().lower()
        if eff_mode not in ("generate", "edit"):
            return {
                "ok": False,
                "code": "invalid_mode",
                "mode": eff_mode,
                "message": "生图模式仅支持 generate（按需求重绘）或 edit（基于当前图微调）。",
            }

        eff_prompt_mode = _normalize_prompt_mode(prompt_mode)
        clean_custom_note = _normalize_custom_note(
            custom_note,
            max_chars=MAX_CUSTOM_NOTE_CHARS,
        )
        clean_prompt_override = str(prompt_override or "").strip()[:MAX_PROMPT_OVERRIDE_CHARS]
        clean_negative = _normalize_negative_prompt(negative_prompt)
        clean_caption = str(caption or "").strip()[:160]

        raw_trigger = str(trigger_source or "manual").strip()
        if raw_trigger == "auto" or raw_trigger.startswith("auto:"):
            eff_trigger = raw_trigger
        elif raw_trigger in ("manual_custom", "manual_edit"):
            eff_trigger = raw_trigger
        elif eff_mode == "edit":
            eff_trigger = "manual_edit"
        elif clean_custom_note or clean_prompt_override:
            eff_trigger = "manual_custom"
        else:
            eff_trigger = "manual"

        rid, world, presence, current_place = await asyncio.to_thread(
            self.service.resolve_active_context, role_id=role_id
        )
        target_place = (
            await asyncio.to_thread(self.service.storage.get_place, world.world_id, place_id)
            if place_id
            else current_place
        )
        if target_place is None:
            return {"ok": False, "code": "place_unavailable", "message": "目标地点已变更。"}
        snap = await self.service._build_snapshot_async(
            world=world, presence=presence, place=target_place, scope_kind=eff_scope
        )
        sig_parts = _extract_scene_signature_parts(snap)
        cache_key = self._scene_file_key(sig_parts)
        media_target = await asyncio.to_thread(MediaTarget.resolve, self.service, rid, world.world_id)
        pin_only = eff_trigger == "auto:autonomous_photo_pin_only" or (
            eff_trigger in ("auto:arrival_auto_photo", "auto:location_transition")
            and self.service.config.get("autonomous_photo_share_mode") == "pin_only"
        )
        if pin_only:
            save_to_companion_album = False
        if arrival_log_id and not await asyncio.to_thread(
            self.service.journey_receipts.resolve, arrival_log_id, rid, world.world_id, target_place.place_id,
        ):
            return {"ok": False, "code": "authorization_changed", "message": "抵达事件的授权已经变化。"}
        override = bool(place_id and place_id != current_place.place_id) if selected_place is None else bool(selected_place)
        capture = photo_capture(presence, target_place, taken_at=snap.captured_at, selected=override)
        if arrival_log_id:
            capture["arrival_log_id"] = arrival_log_id

        if not force and not clean_custom_note and not clean_prompt_override and eff_mode != "edit" and eff_prompt_mode == "blend_scene":
            existing = await self.get_scene_art_info_async(snap, include_data_url=True, allow_fallback=False)
            cached_ratio = str(existing.get("aspect_ratio") or "").strip()
            ratio_matches = (
                eff_trigger.startswith("auto")
                or not raw_ratio
                or not cached_ratio
                or cached_ratio == eff_ratio
            )
            if existing.get("has_art") and ratio_matches:
                existing["framing"] = await asyncio.to_thread(
                    self.service.get_scene_art_framing,
                    cache_key=cache_key,
                    place_id=target_place.place_id,
                )
                pin_out = None
                removed = eff_trigger.startswith("auto") and await asyncio.to_thread(
                    self.service.storage.removed_photo_art, rid, world.world_id, str(existing.get("art_key") or cache_key),
                )
                if pin_to_place and not removed:
                    loaded = await asyncio.to_thread(self._read_image_by_key, self.scene_art_dir, cache_key)
                    if loaded is not None:
                        cached_bytes = loaded[0]
                        cached_sha = hashlib.sha256(cached_bytes).hexdigest()
                        cached_art_key = str(existing.get("art_key") or cache_key)
                        original = existing.get("capture") or {}
                        pin_lat, pin_lng = original.get("lat"), original.get("lng")
                        is_en_route = bool(original.get("en_route"))
                        hhmm = str(snap.local_time_label or "").split(" ", 1)[0].strip()
                        factual_cap = clean_caption or format_photo_pin_caption(
                            place_name=target_place.name,
                            room_name=snap.room_name or "",
                            local_time_hhmm=hhmm,
                            weather_condition=str((snap.weather or {}).get("condition") or ""),
                            presence_state=presence.state,
                            transit=presence.transit if isinstance(presence.transit, Mapping) else None,
                            explicit_place_override=override,
                        )
                        transit_info = presence.transit if (is_en_route and isinstance(presence.transit, Mapping)) else {}
                        pin_out = await asyncio.to_thread(
                            self._create_photo_pin_from_bytes,
                            raw=cached_bytes,
                            media_target=media_target, capture=original,
                            taken_at=original.get("taken_at") or existing.get("generated_at"),
                            role_id=rid,
                            place_id=target_place.place_id,
                            caption=factual_cap,
                            source_tag="scene_art",
                            art_key=cached_art_key,
                            sha256=cached_sha,
                            lat=pin_lat,
                            lng=pin_lng,
                            en_route=is_en_route,
                            to_place_name=str(transit_info.get("to_place_name") or ""),
                            transit_mode=str(transit_info.get("mode") or ""),
                        )
                return {
                    "ok": True,
                    "cached": True,
                    "submitted": False, "pinned": bool(pin_out), "pin_removed": bool(removed),
                    "mode": eff_mode,
                    "prompt_mode": eff_prompt_mode,
                    "scene_art": existing,
                    **({"pin": pin_out} if pin_out else {}),
                    "message": "已载入该地点的缓存场景画作。",
                }

        base_bytes: bytes | None = None
        if eff_mode == "edit":
            caps = await asyncio.to_thread(self.get_scene_art_capabilities, snap)
            base_found = await asyncio.to_thread(
                self._load_scene_edit_base_bytes,
                cache_key,
                base_cache_key=base_cache_key,
                sig_parts=sig_parts,
            )
            if base_found is None:
                return {
                    "ok": False,
                    "code": "edit_base_image_missing",
                    "mode": "edit",
                    "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                    "capabilities": caps,
                    "message": "当前地点尚未生成场景底图，暂无法使用「基于当前图微调」。请先使用「按需求重绘」生成一幅场景图。",
                }
            if not clean_custom_note and not clean_prompt_override:
                return {
                    "ok": False,
                    "code": "edit_instruction_required",
                    "mode": "edit",
                    "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                    "capabilities": caps,
                    "message": "请填写希望基于当前场景图微调的画面需求，或在高级提示词中说明修改方向。",
                }
            if not caps.get("scene_art_edit_supported") and not self._is_image_backend_patched():
                return {
                    "ok": False,
                    "code": "edit_mode_unsupported",
                    "mode": "edit",
                    "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                    "capabilities": caps,
                    "message": str(
                        caps.get("scene_art_edit_reason")
                        or "当前生图后端不支持基于当前图微调，请切换为「按需求重绘（文生图）」。"
                    ),
                }
            base_bytes = base_found[0]

        api = self._host_api_fn()
        controller = None if isinstance(api, ExtensionWindow) else (getattr(api, "controller", None) if api is not None else None)
        def _read_gen_visual_hints_sync() -> tuple[str, str, str]:
            return (
                self._read_role_appearance_hints(controller),
                self._read_today_outfit(controller),
                self._read_current_room_visual_details(snap),
            )

        appearance, today_outfit, room_visual_details = await asyncio.to_thread(_read_gen_visual_hints_sync)

        eff_comp_route = str(companion_image_route or preferred_route or "").strip()
        refined_note = ""
        used_llm_refine = False
        refine_status = "not_needed"
        refine_warning = ""
        used_provider_id = ""
        direct_cjk_fallback = False
        if clean_prompt_override:
            prompt = clean_prompt_override
            refine_status = "skipped"
        else:
            has_explicit_llm = bool(str(llm_provider_id or "").strip())
            should_refine = (
                bool(clean_custom_note)
                if refine_prompt_with_llm is True
                else (
                    False
                    if refine_prompt_with_llm is False
                    else bool(clean_custom_note and _CJK_RE.search(clean_custom_note) and (self._is_llm_refine_available() or has_explicit_llm))
                )
            )
            if refine_prompt_with_llm is False:
                refine_status = "skipped"
            override_weather = False
            override_lighting = False
            override_framing = False
            if should_refine:
                rinfo = await self._refine_custom_note_detailed(
                    snap,
                    clean_custom_note,
                    mode=eff_mode,
                    prompt_mode=eff_prompt_mode,
                    provider_id=llm_provider_id,
                )
                refined_note = str(rinfo.get("refined") or "")
                used_llm_refine = bool(rinfo.get("used_llm"))
                refine_status = str(rinfo.get("status") or "failed")
                refine_warning = str(rinfo.get("warning") or "")
                used_provider_id = str(rinfo.get("provider_id") or "")
                override_weather = bool(rinfo.get("overrides_weather"))
                override_lighting = bool(rinfo.get("overrides_lighting"))
                override_framing = bool(rinfo.get("overrides_framing"))

                # Only block raw CJK on English-tag-only models (NAI / SD WebUI / ComfyUI).
                # Chinese-capable online multimodal endpoints gracefully fall back to direct prompt + reference images.
                if _CJK_RE.search(clean_custom_note) and refine_status in ("refused", "failed", "unavailable"):
                    chinese_capable = await asyncio.to_thread(
                        self._is_chinese_capable_image_target,
                        role_id=rid,
                        preferred_route=eff_comp_route,
                    )
                    if chinese_capable:
                        direct_cjk_fallback = True
                        refined_note = ""
                        refine_status = f"{refine_status}_direct_fallback"
                        refine_warning = "提示词润色模型未返回英文转译，已直接按你的中文描述结合形象参考图继续绘景。"
                    else:
                        return {
                            "ok": False,
                            "code": f"llm_refine_{refine_status}",
                            "mode": eff_mode,
                            "prompt_mode": eff_prompt_mode,
                            "custom_note": clean_custom_note,
                            "llm_refined": False,
                            "llm_refine_status": refine_status,
                            "llm_refine_warning": refine_warning,
                            "llm_provider_used": used_provider_id,
                            "suggested_actions": ["switch_prompt_llm"],
                            "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                            "message": refine_warning,
                        }
            prompt = self._compose_scene_prompt(
                snap,
                appearance_hint=appearance,
                today_outfit=today_outfit,
                room_visual_details=room_visual_details,
                custom_note=clean_custom_note,
                refined_note=refined_note,
                mode=eff_mode,
                prompt_mode=eff_prompt_mode,
                override_weather=override_weather,
                override_lighting=override_lighting,
                override_framing=override_framing,
                world_canon=getattr(world, "world_canon", None),
            )

        backend_extra: dict[str, Any] = {}
        if clean_negative:
            backend_extra["negative_prompt"] = clean_negative
        if eff_comp_route:
            backend_extra["preferred_route"] = eff_comp_route

        task_receipt: dict[str, Any] = {}
        receipt_token = _IMAGE_TASK_RECEIPT.set(task_receipt)
        try:
            if eff_mode == "edit":
                generated = await self._invoke_image_backend(
                    prompt,
                    role_id=rid,
                    cache_key=cache_key,
                    operation="edit",
                    include_character=True,
                    reference_image_bytes=base_bytes,
                    aspect_ratio=eff_ratio,
                    **backend_extra,
                )
            else:
                generated = await self._invoke_image_backend(
                    prompt,
                    role_id=rid,
                    cache_key=cache_key,
                    operation="generate",
                    include_character=True,
                    aspect_ratio=eff_ratio,
                    **backend_extra,
                )
            if generated is None:
                err_reason = str(task_receipt.get("last_error_reason") or "").strip()
                err_extra = {
                    k: task_receipt[k]
                    for k in ("submitted", "may_be_billed", "http_status")
                    if k in task_receipt
                }
                if eff_mode == "edit":
                    msg = (
                        format_image_generation_error("基于当前图微调", err_reason)
                        if err_reason
                        else "当前生图后端未能完成「基于当前图微调」，请检查编图后端配置，或切换为「按需求重绘（文生图）」。"
                    )
                    return {
                        "ok": False,
                        "code": "edit_mode_failed",
                        "reason": err_reason or "edit_mode_failed",
                        **err_extra,
                        "mode": "edit",
                        "prompt_mode": eff_prompt_mode,
                        "llm_refine_status": refine_status,
                        "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                        "capabilities": await asyncio.to_thread(self.get_scene_art_capabilities, snap),
                        "message": msg,
                    }
                if err_reason and err_reason not in ("image_provider_unavailable", "image_backend_unavailable"):
                    return {
                        "ok": False,
                        "code": "image_generation_failed",
                        "reason": err_reason,
                        **err_extra,
                        "mode": eff_mode,
                        "prompt_mode": eff_prompt_mode,
                        "llm_refine_status": refine_status,
                        "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                        "message": format_image_generation_error("场景画作绘制", err_reason),
                    }
                return {
                    "ok": False,
                    "code": "image_backend_unavailable",
                    "reason": err_reason or "image_backend_unavailable",
                    **err_extra,
                    "mode": eff_mode,
                    "prompt_mode": eff_prompt_mode,
                    "llm_refine_status": refine_status,
                    "scene_art": await self.get_scene_art_info_async(snap, include_data_url=False),
                    "message": (
                        format_image_generation_error("场景画作绘制", err_reason)
                        if err_reason == "image_backend_unavailable"
                        else "当前未检测到已启用的生图后端（陪伴插件原生生图 / 自定义生图服务）。可先配置生图服务，或直接上传本地图片。"
                    ),
                }

            raw_bytes, backend_name = generated
            initial_op_key = str(task_receipt.get("operation_key") or "")
            vision_review_telemetry: dict[str, Any] | None = None
            if eff_mode == "generate" and self.art_review_gate is not None:
                tr_info = snap.transit if (snap.status == "commuting" and isinstance(snap.transit, Mapping)) else {}
                review_ctx = {
                    "is_commuting": bool(snap.status == "commuting" and tr_info),
                    "transit_mode": str(tr_info.get("mode") or ""),
                    "transit_phase": sig_parts.get("transit_phase") or "",
                    "to_place_name": str(tr_info.get("to_place_name") or ""),
                    "place_name": snap.place_name,
                    "city": snap.city,
                    "indoor_or_outdoor": snap.indoor_or_outdoor,
                    "weather": str((snap.weather or {}).get("condition") or ""),
                    "solar_phase": snap.solar_phase,
                    "world_canon": getattr(world, "world_canon", None) or {},
                }

                async def _regen_scene(refined_prompt: str) -> tuple[bytes, str] | None:
                    if initial_op_key:
                        task_receipt["parent_operation_key"] = initial_op_key
                    return await self._invoke_image_backend(
                        refined_prompt,
                        role_id=rid,
                        cache_key=cache_key,
                        operation="generate",
                        include_character=True,
                        aspect_ratio=eff_ratio,
                        **backend_extra,
                    )

                raw_bytes, backend_name, vision_review_telemetry = await self.art_review_gate.review_and_refine(
                    initial_bytes=raw_bytes,
                    initial_backend=backend_name,
                    base_prompt=prompt,
                    target="scene",
                    context_meta=review_ctx,
                    regenerate_fn=_regen_scene,
                )
        finally:
            _IMAGE_TASK_RECEIPT.reset(receipt_token)

        art_key = f"art_{uuid4().hex[:12]}"
        attribution = self._build_task_attribution(
            task_receipt=task_receipt,
            backend_name=backend_name,
            fallback_op_key=art_key,
            vision_review_telemetry=vision_review_telemetry,
        )

        if arrival_log_id and not await asyncio.to_thread(
            self.service.journey_receipts.resolve, arrival_log_id, rid, world.world_id, target_place.place_id,
        ):
            return {"ok": False, "code": "authorization_changed", "message": "抵达事件的授权已经变化。"}
        created_iso = snap.captured_at or utc_now_iso()
        source_label = self._resolve_scene_art_source_label(
            eff_trigger,
            eff_mode,
            bool(clean_custom_note or clean_prompt_override),
        )
        # Immutable per-generation art file (`scene_art/art_{uuid12}.{ext}`), NEVER overwritten!
        common_meta = {
            "capture": capture,
            "role_id": rid,
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "room_id": sig_parts["room_id"],
            "mood_label": sig_parts["mood_label"],
            "time_period": sig_parts["time_period"],
            "transit_bucket": sig_parts.get("transit_bucket", ""),
            "signature": sig_parts["signature"],
            "solar_phase": snap.solar_phase,
            "weather_code": sig_parts["weather_code"],
            "aspect_ratio": eff_ratio,
            "backend": backend_name,
            "attribution": attribution,
            "mode": eff_mode,
            "prompt_mode": eff_prompt_mode,
            "trigger_source": eff_trigger,
            "source_label": source_label,
            "custom_note": clean_custom_note,
            "negative_prompt": clean_negative,
            "llm_refined": used_llm_refine,
            "llm_refine_status": refine_status,
            "llm_provider_used": used_provider_id,
            "save_to_companion_album": bool(save_to_companion_album),
            "prompt_preview": prompt[:260],
            "art_key": art_key,
            "cache_key": cache_key,
            **({"vision_review": vision_review_telemetry} if vision_review_telemetry is not None else {}),
        }
        _mime, saved_ext, saved_etag = await asyncio.to_thread(
            self._write_image_by_key, self.scene_art_dir,
            art_key,
            raw_bytes,
            meta=common_meta, media_target=media_target,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
        )
        # Keep {cache_key} purely as the current-stage pointer!
        await asyncio.to_thread(
            self._write_image_by_key, self.scene_art_dir,
            cache_key,
            raw_bytes,
            meta=common_meta, media_target=media_target,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
        )
        # Re-compute live cache_key at save time: if weather/mood/time drifted during
        # the 25-110s generation while still in the same (role_id, world_id, place_id, room_id),
        # alias/write the live current_cache_key pointer too so the fresh artwork never vanishes!
        live_cache_key = ""
        live_sig_parts: dict[str, str] | None = None
        live_snap_for_info: SceneSnapshot = snap
        try:
            live_rid, live_world, live_presence, live_current_place = await asyncio.to_thread(
                self.service.resolve_active_context, role_id=rid
            )
            if live_rid == rid and live_world.world_id == world.world_id:
                live_place = (
                    await asyncio.to_thread(self.service.storage.get_place, live_world.world_id, target_place.place_id)
                    if place_id
                    else live_current_place
                )
                if live_place is not None and live_place.place_id == target_place.place_id:
                    cand_snap = await self.service._build_snapshot_async(
                        world=live_world, presence=live_presence, place=live_place, scope_kind=eff_scope
                    )
                    cand_parts = _extract_scene_signature_parts(cand_snap)
                    if (
                        cand_parts["place_id"] == sig_parts["place_id"]
                        and cand_parts["room_id"] == sig_parts["room_id"]
                        and cand_parts["transit_bucket"] == sig_parts["transit_bucket"]
                    ):
                        cand_key = self._scene_file_key(cand_parts)
                        if cand_key and cand_key != cache_key:
                            live_cache_key = cand_key
                            live_sig_parts = cand_parts
                            live_snap_for_info = cand_snap
        except Exception:
            live_cache_key = ""
            live_sig_parts = None

        if live_cache_key and live_sig_parts is not None:
            live_meta = {
                **common_meta,
                "cache_key": live_cache_key,
                "origin_cache_key": cache_key,
                "mood_label": live_sig_parts["mood_label"],
                "time_period": live_sig_parts["time_period"],
                "signature": live_sig_parts["signature"],
                "solar_phase": live_sig_parts["solar_phase"],
                "weather_code": live_sig_parts["weather_code"],
            }
            await asyncio.to_thread(
                self._write_image_by_key, self.scene_art_dir,
                live_cache_key,
                raw_bytes,
                meta=live_meta, media_target=media_target,
                max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
            )

        effective_cache_key = live_cache_key or cache_key
        saved_image_path = self._safe_file(self.scene_art_dir, f"{art_key}.{saved_ext}")
        immutable_art_url = media_target.link(f"./api/scene/art/{art_key}", saved_etag)
        art_info = await self.get_scene_art_info_async(live_snap_for_info, include_data_url=True)
        art_info["art_key"] = art_key
        art_info["cache_key"] = effective_cache_key
        art_info["immutable_image_url"] = immutable_art_url
        art_info["framing"] = await asyncio.to_thread(
            self.service.get_scene_art_framing,
            cache_key=effective_cache_key,
            place_id=target_place.place_id,
        )

        # Auto-persist into SQLite Travel Journal Album pointing at immutable art_{uuid12}!
        w_dict = snap.weather if isinstance(snap.weather, dict) else {}
        w_cond = str(w_dict.get("condition") or "晴朗")
        w_temp = w_dict.get("temperature_c")
        weather_label = f"{w_cond} {int(round(float(w_temp)))}°C" if w_temp is not None else w_cond
        live_mood = snap.live_mood if isinstance(snap.live_mood, dict) else {}
        mood_label = str(live_mood.get("mood_label") or snap.mood_label or "")
        mood_summary = str(live_mood.get("mood_summary") or snap.status_line or "")
        tr_dict = (
            snap.transit
            if (capture.get("en_route") and isinstance(snap.transit, Mapping))
            else None
        )
        if tr_dict is not None:
            tr_label = str(tr_dict.get("mode_label") or "旅途").strip() or "旅途"
            tr_from = str(tr_dict.get("from_place_name") or target_place.name or "").strip()
            tr_to = str(tr_dict.get("to_place_name") or tr_dict.get("to_city") or target_place.name or "").strip()
            tr_to_id = str(tr_dict.get("to_place_id") or "").strip()
            tr_phase_lbl = str(tr_dict.get("phase_label") or "").strip()
            dest_place = (
                await asyncio.to_thread(self.service.storage.get_place, world.world_id, tr_to_id)
                if tr_to_id
                else None
            )
            album_place_id = tr_to_id or target_place.place_id
            album_place_name = f"在途 · 前往 {tr_to}" if tr_to else f"在途 · 前往 {target_place.name}"
            album_room_name = ""
            if tr_from and tr_to and tr_from != tr_to:
                default_album_cap = (
                    f"{tr_from} → {tr_to} · {tr_label}"
                    + (f" · {tr_phase_lbl}" if tr_phase_lbl else "")
                )
            else:
                default_album_cap = (
                    f"{tr_label}前往{tr_to}" + (f" · {tr_phase_lbl}" if tr_phase_lbl else "")
                )
            album_city = str(
                tr_dict.get("to_city")
                or (dest_place.city if dest_place is not None else "")
                or target_place.city
                or (world.default_city.get("name") if isinstance(world.default_city, dict) else "")
                or ""
            )
        else:
            album_place_id = target_place.place_id
            album_place_name = target_place.name
            album_room_name = snap.room_name or ""
            default_album_cap = f"{target_place.name} · {weather_label}"
            album_city = str(
                target_place.city
                or (world.default_city.get("name") if isinstance(world.default_city, dict) else "")
                or ""
            )
        album_caption = (
            clean_caption
            or clean_custom_note
            or default_album_cap
        )
        album_entry = await asyncio.to_thread(
            self.service.record_album_entry,
            {
                "world_id": world.world_id,
                "place_id": album_place_id,
                "capture": capture,
                "place_name": album_place_name,
                "city": album_city,
                "room_name": album_room_name,
                "image_url": immutable_art_url,
                "cache_key": cache_key,
                "art_key": art_key,
                "caption": album_caption,
                "weather_label": weather_label,
                "mood_label": mood_label,
                "mood_summary": mood_summary,
                "created_at": created_iso,
            },
        )

        # Best-effort zero-import registration into private_companion 「产出图库」 (private scope only!)
        want_companion_album = bool(save_to_companion_album)
        if want_companion_album:
            raw_sha = hashlib.sha256(raw_bytes).hexdigest()
            is_manual_revision = bool(force or clean_custom_note or clean_prompt_override or eff_mode == "edit")
            external_cache_key = f"{cache_key}:rev:{raw_sha[:10]}" if is_manual_revision else cache_key
            meta_parts = [f"[{source_label}]", target_place.name]
            if snap.room_name:
                meta_parts.append(snap.room_name)
            if clean_custom_note:
                meta_parts.append(f"需求：{clean_custom_note}")
            if clean_caption and clean_caption != clean_custom_note:
                meta_parts.append(f"备注：{clean_caption}")
            searchable_prompt = f"{' · '.join(meta_parts)} | {prompt}"[:1800]
            model_label = (
                str(self.service.config.get("custom_image_model") or "").strip()
                if "自定义" in str(backend_name)
                else str(backend_name or "")
            )
            companion_album = await self._register_scene_art_in_companion_album(
                image_path=saved_image_path,
                raw_bytes=raw_bytes,
                cache_key=external_cache_key,
                role_id=rid,
                prompt=searchable_prompt,
                caption=album_caption,
                source_label=source_label,
                model=model_label or str(backend_name or ""),
                scope_kind=eff_scope,
                created_at=created_iso,
                allow_replace_cache_key=is_manual_revision,
            )
        else:
            companion_album = {
                "recorded": False,
                "skipped": True,
                "reason": "user_opted_out",
                "saved_to_companion_album": False,
            }

        attachment = "not_requested"
        if arrival_log_id and not pin_only:
            attachment = await self.service.attach_arrival_photo(
                log_id=arrival_log_id, role_id=rid, world_id=world.world_id, place=target_place,
                art_key=art_key, cache_key=cache_key, photo_url=immutable_art_url,
                album_entry_id=album_entry["entry_id"],
            )
        elif eff_trigger not in ("auto:autonomous_photo_pin_only", "auto:arrival_auto_photo", "auto:location_transition"):
            self.service.emit_memory_capsule(
                role_id=rid,
                world_id=world.world_id,
                place=target_place,
                event_kind="scene_artwork",
                title=f"{target_place.name} · 此刻场景留影",
                content=f"{album_caption}（{weather_label}" + (f"，心境：{mood_label}" if mood_label else "") + "）",
                co_present=bool(presence.co_present),
                scope=eff_scope,
                visibility="public" if eff_scope == "group" else "private_pair",
                extra_meta={
                    "album_entry_id": album_entry["entry_id"],
                    "art_key": art_key,
                    "cache_key": cache_key,
                    "image_url": immutable_art_url,
                    "weather_label": weather_label,
                    "mood_label": mood_label,
                    "source_label": source_label,
                    "mode": eff_mode,
                },
            )

        pin_out = None
        if pin_to_place:
            pin_lat, pin_lng = capture.get("lat"), capture.get("lng")
            is_en_route = bool(capture.get("en_route"))
            hhmm = str(snap.local_time_label or "").split(" ", 1)[0].strip()
            factual_cap = clean_caption or format_photo_pin_caption(
                place_name=target_place.name,
                room_name=snap.room_name or "",
                local_time_hhmm=hhmm,
                weather_condition=str((snap.weather or {}).get("condition") or ""),
                presence_state=presence.state,
                transit=presence.transit if isinstance(presence.transit, Mapping) else None,
                explicit_place_override=override,
            )
            transit_info = presence.transit if (is_en_route and isinstance(presence.transit, Mapping)) else {}
            pin_out = await asyncio.to_thread(
                self._create_photo_pin_from_bytes,
                raw=raw_bytes, media_target=media_target, capture=capture,
                taken_at=created_iso,
                role_id=rid,
                place_id=target_place.place_id,
                caption=factual_cap,
                source_tag="scene_art",
                art_key=art_key,
                sha256=hashlib.sha256(raw_bytes).hexdigest(),
                lat=pin_lat,
                lng=pin_lng,
                en_route=is_en_route,
                to_place_name=str(transit_info.get("to_place_name") or ""),
                transit_mode=str(transit_info.get("mode") or ""),
                max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
            )

        action_word = "微调重绘" if eff_mode == "edit" else ("定制重绘" if (clean_custom_note or clean_prompt_override) else "绘制")
        if companion_album.get("recorded"):
            done_msg = f"已通过「{backend_name}」完成{action_word}，并已收录进陪伴「产出图库」！"
        elif not want_companion_album:
            done_msg = f"已通过「{backend_name}」完成{action_word}（本次未收录进陪伴「产出图库」）。"
        else:
            done_msg = f"已通过「{backend_name}」完成此刻场景{action_word}！"

        if direct_cjk_fallback:
            done_msg = f"{done_msg}（已直接按你的中文描述结合参考图绘景）"

        return {
            "ok": True,
            "cached": False,
            "arrival_memory_status": attachment,
            "submitted": True, "pinned": bool(pin_out),
            "history_recorded": bool(album_entry), "companion_album_recorded": bool(companion_album.get("recorded")),
            "private_chat_requested": False,
            "mode": eff_mode,
            "prompt_mode": eff_prompt_mode,
            "art_key": art_key,
            "attribution": attribution,
            "source_label": source_label,
            "custom_note": clean_custom_note,
            "negative_prompt": clean_negative,
            "llm_refined": used_llm_refine,
            "llm_refine_status": refine_status,
            **({"llm_refine_warning": refine_warning} if refine_warning else {}),
            "direct_cjk_fallback": direct_cjk_fallback,
            "llm_provider_used": used_provider_id,
            "prompt_used": prompt,
            "save_to_companion_album": want_companion_album,
            **({"vision_review": vision_review_telemetry} if vision_review_telemetry is not None else {}),
            "scene_art": art_info,
            "album_entry": album_entry,
            "companion_album": companion_album,
            "trigger_source": eff_trigger,
            **({"pin": pin_out} if pin_out else {}),
            "message": done_msg,
        }

    # ========================= Hybrid AI Illustrated Map & Floorplan Studio
    def _history_index_path(self, target: str, target_id: str) -> Path:
        slug = sanitize_role_slug(f"{target}_{target_id}")[:48]
        return self._safe_file(self.map_art_history_dir, f"{slug}.index.json")

    def _load_history_index(self, target: str, target_id: str) -> list[dict[str, Any]]:
        path = self._history_index_path(target, target_id)
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return [dict(item) for item in data if isinstance(item, Mapping)] if isinstance(data, list) else []
        except Exception:
            return []

    def _save_history_index(self, target: str, target_id: str, entries: list[dict[str, Any]]) -> None:
        path = self._history_index_path(target, target_id)
        path.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")

    def _record_backdrop_version(
        self,
        *,
        target: str,
        target_id: str,
        raw_bytes: bytes,
        mode: str,
        label: str,
        backend: str,
        prompt_preview: str = "",
        media_target: MediaTarget | None = None,
        max_bytes: int = MAX_PHOTO_UPLOAD_BYTES,
    ) -> dict[str, Any]:
        """Append a versioned snapshot to ``data/map_art/history/`` (pruning > 8)."""
        version_id = f"ver_{uuid4().hex[:14]}"
        mime, _ext, etag = self._write_image_by_key(
            self.map_art_history_dir,
            version_id,
            raw_bytes,
            media_target=media_target,
            max_bytes=max_bytes,
            meta={
                "target": target,
                "target_id": target_id,
                "mode": mode,
                "label": label[:80],
                "backend": backend[:80],
                "prompt_preview": prompt_preview[:240],
            },
        )
        entry = {
            "version_id": version_id,
            "target": target,
            "target_id": target_id,
            "mode": mode,
            "label": label[:80],
            "backend": backend[:80],
            "prompt_preview": prompt_preview[:240],
            "etag": etag,
            "mime_type": mime,
            "image_url": f"./api/world/art/{version_id}?v={etag}",
            "created_at": utc_now_iso(),
        }
        entries = self._load_history_index(target, target_id)
        entries.insert(0, entry)
        overflow = entries[MAX_BACKDROP_HISTORY:]
        entries = entries[:MAX_BACKDROP_HISTORY]
        for old in overflow:
            old_vid = str(old.get("version_id") or "")
            if _SAFE_KEY_RE.fullmatch(old_vid):
                for ext, _ in _IMAGE_EXTS:
                    p = self._safe_file(self.map_art_history_dir, f"{old_vid}.{ext}")
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
                mp = self._safe_file(self.map_art_history_dir, f"{old_vid}.meta.json")
                if mp.exists():
                    try:
                        mp.unlink()
                    except OSError:
                        pass
        self._save_history_index(target, target_id, entries)
        return entry

    def _resolve_target_context(
        self,
        *,
        target: str,
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
    ) -> tuple[str, World, IndoorSpace | None, str]:
        tgt = (target or "indoor").strip().lower()
        if tgt not in ("indoor", "vector"):
            raise ValueError("目标画布类型仅支持 indoor（室内平面图）或 vector（手绘矢量地图）。")
        rid, world, _presence, current_place = self.service.resolve_active_context(
            role_id=role_id, world_id=world_id
        )
        if tgt == "indoor":
            sid = (space_id or current_place.indoor_space_id or "").strip()
            space = self.service.storage.require_indoor_space(sid, world.world_id) if sid else None
            if space is None:
                spaces = self.service.storage.list_indoor_spaces(world.world_id)
                space = spaces[0] if spaces else None
            if space is None:
                raise ValueError("当前世界尚未配置室内平面图。")
            return rid, world, space, space.space_id
        return rid, world, None, world.world_id

    @staticmethod
    def _build_task_attribution(
        *,
        task_receipt: Mapping[str, Any],
        backend_name: str,
        fallback_op_key: str,
        vision_review_telemetry: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if vision_review_telemetry is None or not vision_review_telemetry.get("enabled", True):
            review_status = "unreviewed"
        else:
            final_rev = vision_review_telemetry.get("final_review") or {}
            if final_rev.get("tier") == "skipped":
                review_status = "unreviewed" if final_rev.get("skipped_reason") == "disabled" else "skipped"
            elif final_rev.get("passed"):
                review_status = "passed"
            else:
                review_status = "failed"
        out: dict[str, Any] = {
            "provider_id": str(task_receipt.get("provider_id") or ""),
            "model_id": str(task_receipt.get("model_id") or backend_name),
            "backend_label": str(backend_name or ""),
            "operation_key": str(task_receipt.get("operation_key") or fallback_op_key),
            "review_status": review_status,
            "reference_count_sent": int(task_receipt.get("reference_count_sent") or 0),
            "reference_mime_types": list(task_receipt.get("reference_mime_types") or []),
        }
        if task_receipt.get("parent_operation_key"):
            out["parent_operation_key"] = str(task_receipt["parent_operation_key"])
        return out

    def _validate_reference_capabilities(
        self,
        *,
        provider_preference: str,
        has_base_or_structure: bool,
        reference_images: Sequence[bytes],
    ) -> None:
        ref_count = len(reference_images)
        if ref_count <= 0:
            return
        if ref_count > MAX_REFERENCE_IMAGES:
            raise ValueError(f"单次最多支持 {MAX_REFERENCE_IMAGES} 张参考图，请删减后重试。")
        caps = self.get_studio_capabilities()
        providers = list(caps.get("providers") or [])
        if not providers:
            return
        cfg_pref = str(self.service.config.get("image_backend_preference") or "auto").strip().lower()
        eff_pref = (provider_preference or ("" if cfg_pref == "auto" else cfg_pref)).strip().lower()
        candidates = [p for p in providers if p.get("id") == eff_pref] if (eff_pref and eff_pref != "auto") else providers
        if not candidates:
            return
        if has_base_or_structure:
            max_allowed = max(int(p.get("max_style_references_with_base") or 0) for p in candidates)
            if ref_count > max_allowed:
                raise ValueError(
                    f"当前所选生图服务在附带底图或结构参考时最多支持 {max_allowed} 张额外参考图（当前传入 {ref_count} 张）。"
                )
        else:
            max_allowed = max(int(p.get("max_reference_images") or 0) for p in candidates)
            if ref_count > max_allowed:
                raise ValueError(
                    f"当前所选生图服务最多支持 {max_allowed} 张参考图（当前传入 {ref_count} 张），请删减后重试。"
                )

    def _parse_reference_list(self, reference_images: Sequence[Any] | None) -> list[bytes]:
        out: list[bytes] = []
        if not reference_images:
            return out
        non_empty = [
            item
            for item in reference_images
            if item is not None and not (isinstance(item, str) and not item.strip())
        ]
        if len(non_empty) > MAX_REFERENCE_IMAGES:
            raise ValueError(f"单次最多支持 {MAX_REFERENCE_IMAGES} 张参考图，请删减后重试。")
        for item in non_empty:
            if isinstance(item, (bytes, bytearray, memoryview)):
                clean, mime, _ = sanitize_and_strip_exif(bytes(item))
                if mime not in SUPPORTED_REFERENCE_MIME_TYPES:
                    raise ValueError(f"参考图格式不受支持：{mime}（仅支持 PNG / JPEG / WebP）。")
                out.append(clean)
            elif isinstance(item, str) and item.strip():
                raw = decode_image_input(
                    data_url=item if item.strip().startswith("data:") else None,
                    base64_str=None if item.strip().startswith("data:") else item,
                )
                clean, mime, _ = sanitize_and_strip_exif(raw)
                if mime not in SUPPORTED_REFERENCE_MIME_TYPES:
                    raise ValueError(f"参考图格式不受支持：{mime}（仅支持 PNG / JPEG / WebP）。")
                out.append(clean)
            elif isinstance(item, Mapping):
                raw = decode_image_input(
                    data_url=item.get("data_url"),
                    base64_str=item.get("base64"),
                    filename=item.get("filename"),
                )
                clean, mime, _ = sanitize_and_strip_exif(raw, filename=item.get("filename"))
                if mime not in SUPPORTED_REFERENCE_MIME_TYPES:
                    raise ValueError(f"参考图格式不受支持：{mime}（仅支持 PNG / JPEG / WebP）。")
                out.append(clean)
        return out

    def _make_art_response(
        self,
        *,
        art_key: str,
        raw_bytes: bytes,
        mime: str,
        etag: str,
        target: str,
        mode: str,
        backend: str,
        cached: bool,
        prompt_preview: str,
        state_update: dict[str, Any],
        version: dict[str, Any] | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        p_bytes, p_mime = _make_inline_preview(
            raw_bytes,
            mime,
            max_dim=1440,
            cache_key=f"map_art:{art_key}",
            etag=f"{etag}:{len(raw_bytes)}",
        )
        return {
            "ok": True,
            "cached": cached,
            "target": target,
            "backdrop_mode": mode,
            "art_key": art_key,
            "etag": etag,
            "mime_type": mime,
            "image_url": f"./api/world/art/{art_key}?v={etag}",
            "data_url": f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}",
            "backend": backend,
            "prompt_preview": prompt_preview[:260],
            **({"version": version} if version else {}),
            **state_update,
            "message": message,
        }

    async def _make_art_response_async(self, **kwargs: Any) -> dict[str, Any]:
        return await asyncio.to_thread(self._make_art_response, **kwargs)

    async def generate_illustrated_floorplan(
        self,
        *,
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
        style_hint: str = "",
        reference_images: Sequence[Any] | None = None,
        structure_ref_data_url: str = "",
        strength: float = 0.65,
        reference_mode: str = "img2img",
        force: bool = False,
        provider: str = "",
    ) -> dict[str, Any]:
        """Generate (or reuse disk-cached) AI-illustrated top-down floorplan for an IndoorSpace."""
        rid, world, space, target_id = await asyncio.to_thread(
            self._resolve_target_context,
            target="indoor",
            space_id=space_id,
            world_id=world_id,
            role_id=role_id,
        )
        audience = await asyncio.to_thread(MediaTarget.resolve, self.service, rid, world.world_id)
        assert space is not None
        prompt = compose_floorplan_prompt(
            space,
            style_hint=style_hint,
            aesthetic_hint=world.aesthetic_hint,
            world_canon=getattr(world, "world_canon", None),
        )

        parsed_refs = self._parse_reference_list(reference_images)
        struct_bytes: bytes | None = None
        if structure_ref_data_url and str(structure_ref_data_url).strip():
            raw_struct = decode_image_input(data_url=str(structure_ref_data_url).strip())
            struct_bytes, _, _ = await asyncio.to_thread(sanitize_and_strip_exif, raw_struct)

        # Deterministic cache key for zero-cost repeat hits (when no forced regeneration & no custom refs)
        fp_sig = hashlib.sha256(
            f"floorplan|{space.space_id}|{len(space.rooms)}|{style_hint.strip()}|{prompt}".encode("utf-8")
        ).hexdigest()[:20]
        art_key = f"fp_{sanitize_role_slug(space.space_id)[:18]}_{fp_sig}"

        if not force and not parsed_refs and struct_bytes is None:
            cached_img = await asyncio.to_thread(
                self._read_image_by_key,
                self.map_art_dir,
                art_key,
                role_id=rid,
                world_id=world.world_id,
            )
            if cached_img is not None:
                raw, mime, etag = cached_img
                state_upd = await asyncio.to_thread(
                    self.service.update_backdrop_state,
                    target="indoor",
                    backdrop_mode="ai_art",
                    ai_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
                    ai_backdrop_key=art_key,
                    space_id=space.space_id,
                    world_id=world.world_id,
                    role_id=rid,
                )
                return await self._make_art_response_async(
                    art_key=art_key,
                    raw_bytes=raw,
                    mime=mime,
                    etag=etag,
                    target="indoor",
                    mode="ai_art",
                    backend="本地磁盘永久缓存",
                    cached=True,
                    prompt_preview=prompt,
                    state_update=state_upd,
                    message="已秒开本地永久缓存的 AI 精绘室内底图（不消耗任何额度）。",
                )

        if struct_bytes is not None:
            prompt = (
                f"{prompt}, strictly preserve the exact room layout proportions, wall positions and doorway openings "
                "from the provided structural floorplan reference"
            )

        op_kind = "edit" if (struct_bytes is not None or parsed_refs) else "generate"
        self._validate_reference_capabilities(
            provider_preference=provider,
            has_base_or_structure=struct_bytes is not None,
            reference_images=parsed_refs,
        )
        task_receipt: dict[str, Any] = {}
        receipt_token = _IMAGE_TASK_RECEIPT.set(task_receipt)
        try:
            generated = await self._invoke_image_backend(
                prompt,
                role_id=rid,
                cache_key=art_key,
                operation=op_kind,
                include_character=False,
                structure_ref=struct_bytes,
                reference_images=parsed_refs,
                strength=strength,
                reference_mode=reference_mode,
                aspect_ratio="3:2",
                provider_preference=provider,
            )
            if generated is None:
                err_reason = str(task_receipt.get("last_error_reason") or "").strip()
                err_extra = {
                    k: task_receipt[k]
                    for k in ("submitted", "may_be_billed", "http_status")
                    if k in task_receipt
                }
                if err_reason and err_reason not in ("image_provider_unavailable", "image_backend_unavailable"):
                    return {
                        "ok": False,
                        "code": "image_generation_failed",
                        "reason": err_reason,
                        **err_extra,
                        "target": "indoor",
                        "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                        "message": format_image_generation_error("室内精绘底图", err_reason),
                    }
                return {
                    "ok": False,
                    "code": "image_backend_unavailable",
                    "reason": err_reason or "image_backend_unavailable",
                    **err_extra,
                    "target": "indoor",
                    "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                    "message": (
                        format_image_generation_error("室内精绘底图", err_reason)
                        if err_reason == "image_backend_unavailable"
                        else "当前未检测到已启用的生图后端。你可以在陪伴插件或插件设置中启用生图服务，或点击「自传底图」上传本地精绘平面图。"
                    ),
                }

            raw_bytes, backend_name = generated
            vision_review_telemetry: dict[str, Any] | None = None
            if self.art_review_gate is not None:
                fp_review_ctx = {
                    "space_id": space.space_id,
                    "space_name": space.name,
                    "room_count": len(space.rooms),
                    "room_names": [rm.name for rm in space.rooms[:10]],
                    "world_canon": getattr(world, "world_canon", None) or {},
                }

                async def _regen_floorplan(refined_prompt: str) -> tuple[bytes, str] | None:
                    return await self._invoke_image_backend(
                        refined_prompt,
                        role_id=rid,
                        cache_key=art_key,
                        operation=op_kind,
                        include_character=False,
                        structure_ref=struct_bytes,
                        reference_images=parsed_refs,
                        strength=strength,
                        reference_mode=reference_mode,
                        aspect_ratio="3:2",
                        provider_preference=provider,
                    )

                raw_bytes, backend_name, vision_review_telemetry = await self.art_review_gate.review_and_refine(
                    initial_bytes=raw_bytes,
                    initial_backend=backend_name,
                    base_prompt=prompt,
                    target="floorplan",
                    context_meta=fp_review_ctx,
                    regenerate_fn=_regen_floorplan,
                )
        finally:
            _IMAGE_TASK_RECEIPT.reset(receipt_token)

        attribution = self._build_task_attribution(
            task_receipt=task_receipt,
            backend_name=backend_name,
            fallback_op_key=art_key,
            vision_review_telemetry=vision_review_telemetry,
        )

        clean_bytes, _, _ = await asyncio.to_thread(
            sanitize_and_strip_exif, raw_bytes, max_bytes=MAX_GENERATED_ARTIFACT_BYTES
        )
        mime, _ext, etag = await asyncio.to_thread(
            self._write_image_by_key,
            self.map_art_dir,
            art_key,
            clean_bytes,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
            meta={
                "target": "indoor",
                "space_id": space.space_id,
                "world_id": world.world_id,
                "backend": backend_name,
                "style_hint": style_hint[:120],
                "used_structure_ref": bool(struct_bytes),
                "reference_count": len(parsed_refs),
                "prompt_preview": prompt[:260],
                **({"vision_review": vision_review_telemetry} if vision_review_telemetry is not None else {}),
            },
        )
        if vision_review_telemetry is not None and callable(
            getattr(self.service.storage, "update_indoor_space_meta", None)
        ):
            try:
                await asyncio.to_thread(
                    self.service.storage.update_indoor_space_meta,
                    space.space_id,
                    vision_review_json=vision_review_telemetry,
                )
            except Exception:
                pass
        ver = await asyncio.to_thread(
            self._record_backdrop_version,
            target="indoor",
            target_id=target_id,
            raw_bytes=clean_bytes,
            mode="ai_art",
            label="AI 精绘 · 结构参考" if struct_bytes else ("AI 精绘 · 参考图" if parsed_refs else "AI 精绘户型"),
            backend=backend_name,
            prompt_preview=prompt,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
        )
        state_upd = await asyncio.to_thread(
            self.service.update_backdrop_state,
            target="indoor",
            backdrop_mode="ai_art",
            ai_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
            ai_backdrop_key=art_key,
            space_id=space.space_id,
            world_id=world.world_id,
            role_id=rid,
        )
        return {
            **(await self._make_art_response_async(
                art_key=art_key,
                raw_bytes=clean_bytes,
                mime=mime,
                etag=etag,
                target="indoor",
                mode="ai_art",
                backend=backend_name,
                cached=False,
                prompt_preview=prompt,
                state_update=state_upd,
                version=ver,
                message=f"已通过「{backend_name}」绘制并永久缓存室内精绘底图！如位置有偏差可点「微调房间位置」直接拖拽校准。",
            )),
            "attribution": attribution,
        }

    async def generate_illustrated_vector_map(
        self,
        *,
        world_id: str | None = None,
        role_id: str | None = None,
        style_hint: str = "",
        reference_images: Sequence[Any] | None = None,
        structure_ref_data_url: str = "",
        strength: float = 0.65,
        reference_mode: str = "img2img",
        force: bool = False,
        provider: str = "",
    ) -> dict[str, Any]:
        """Generate (or reuse disk-cached) AI-illustrated pictorial atlas for the Vector Map."""
        rid, world, _space, target_id = await asyncio.to_thread(
            self._resolve_target_context, target="vector", world_id=world_id, role_id=role_id
        )
        audience = await asyncio.to_thread(MediaTarget.resolve, self.service, rid, world.world_id)
        places = await asyncio.to_thread(self.service.storage.list_places, world.world_id)
        prompt = compose_vector_map_prompt(world, places, style_hint=style_hint)

        parsed_refs = self._parse_reference_list(reference_images)
        struct_bytes: bytes | None = None
        if structure_ref_data_url and str(structure_ref_data_url).strip():
            raw_struct = decode_image_input(data_url=str(structure_ref_data_url).strip())
            struct_bytes, _, _ = await asyncio.to_thread(sanitize_and_strip_exif, raw_struct)

        vm_sig = hashlib.sha256(
            f"vectormap|{world.world_id}|{len(places)}|{style_hint.strip()}|{prompt}".encode("utf-8")
        ).hexdigest()[:20]
        art_key = f"vm_{sanitize_role_slug(world.world_id)[:18]}_{vm_sig}"

        if not force and not parsed_refs and struct_bytes is None:
            cached_img = await asyncio.to_thread(
                self._read_image_by_key,
                self.map_art_dir,
                art_key,
                role_id=rid,
                world_id=world.world_id,
            )
            if cached_img is not None:
                raw, mime, etag = cached_img
                state_upd = await asyncio.to_thread(
                    self.service.update_backdrop_state,
                    target="vector",
                    backdrop_mode="ai_art",
                    ai_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
                    ai_backdrop_key=art_key,
                    world_id=world.world_id,
                    role_id=rid,
                )
                return await self._make_art_response_async(
                    art_key=art_key,
                    raw_bytes=raw,
                    mime=mime,
                    etag=etag,
                    target="vector",
                    mode="ai_art",
                    backend="本地磁盘永久缓存",
                    cached=True,
                    prompt_preview=prompt,
                    state_update=state_upd,
                    message="已秒开本地永久缓存的 AI 精绘手绘地图底图（不消耗任何额度）。",
                )

        if struct_bytes is not None:
            prompt = (
                f"{prompt}, strictly preserve the exact landmark spatial distribution, coastlines and road topology "
                "from the provided structural map reference"
            )

        op_kind = "edit" if (struct_bytes is not None or parsed_refs) else "generate"
        self._validate_reference_capabilities(
            provider_preference=provider,
            has_base_or_structure=struct_bytes is not None,
            reference_images=parsed_refs,
        )
        task_receipt_vm: dict[str, Any] = {}
        receipt_token_vm = _IMAGE_TASK_RECEIPT.set(task_receipt_vm)
        try:
            generated = await self._invoke_image_backend(
                prompt,
                role_id=rid,
                cache_key=art_key,
                operation=op_kind,
                include_character=False,
                structure_ref=struct_bytes,
                reference_images=parsed_refs,
                strength=strength,
                reference_mode=reference_mode,
                aspect_ratio="3:2",
                provider_preference=provider,
            )
        finally:
            _IMAGE_TASK_RECEIPT.reset(receipt_token_vm)
        if generated is None:
            err_reason = str(task_receipt_vm.get("last_error_reason") or "").strip()
            err_extra_vm = {
                k: task_receipt_vm[k]
                for k in ("submitted", "may_be_billed", "http_status")
                if k in task_receipt_vm
            }
            if err_reason and err_reason not in ("image_provider_unavailable", "image_backend_unavailable"):
                return {
                    "ok": False,
                    "code": "image_generation_failed",
                    "reason": err_reason,
                    **err_extra_vm,
                    "target": "vector",
                    "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                    "message": format_image_generation_error("手绘地图底图", err_reason),
                }
            return {
                "ok": False,
                "code": "image_backend_unavailable",
                "reason": err_reason or "image_backend_unavailable",
                **err_extra_vm,
                "target": "vector",
                "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                "message": (
                    format_image_generation_error("手绘地图底图", err_reason)
                    if err_reason == "image_backend_unavailable"
                    else "当前未检测到已启用的生图后端。你可以在陪伴插件或插件设置中启用生图服务，或点击「自传底图」上传本地精绘地图。"
                ),
            }

        raw_bytes, backend_name = generated
        vm_attribution = self._build_task_attribution(
            task_receipt=task_receipt_vm,
            backend_name=backend_name,
            fallback_op_key=art_key,
        )
        clean_bytes, _, _ = await asyncio.to_thread(
            sanitize_and_strip_exif, raw_bytes, max_bytes=MAX_GENERATED_ARTIFACT_BYTES
        )
        mime, _ext, etag = await asyncio.to_thread(
            self._write_image_by_key,
            self.map_art_dir,
            art_key,
            clean_bytes,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
            meta={
                "target": "vector",
                "world_id": world.world_id,
                "backend": backend_name,
                "style_hint": style_hint[:120],
                "used_structure_ref": bool(struct_bytes),
                "reference_count": len(parsed_refs),
                "prompt_preview": prompt[:260],
            },
        )
        ver = await asyncio.to_thread(
            self._record_backdrop_version,
            target="vector",
            target_id=target_id,
            raw_bytes=clean_bytes,
            mode="ai_art",
            label="AI 精绘地图 · 结构参考" if struct_bytes else ("AI 精绘地图 · 参考图" if parsed_refs else "AI 精绘手绘地图"),
            backend=backend_name,
            prompt_preview=prompt,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
        )
        state_upd = await asyncio.to_thread(
            self.service.update_backdrop_state,
            target="vector",
            backdrop_mode="ai_art",
            ai_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
            ai_backdrop_key=art_key,
            world_id=world.world_id,
            role_id=rid,
        )
        return {
            **(await self._make_art_response_async(
                art_key=art_key,
                raw_bytes=clean_bytes,
                mime=mime,
                etag=etag,
                target="vector",
                mode="ai_art",
                backend=backend_name,
                cached=False,
                prompt_preview=prompt,
                state_update=state_upd,
                version=ver,
                message=f"已通过「{backend_name}」绘制并永久缓存手绘地图底图！如地标略有偏移可点「微调地标位置」拖拽校准。",
            )),
            "attribution": vm_attribution,
        }

    async def edit_backdrop_with_mask(
        self,
        *,
        target: str = "indoor",
        edit_prompt: str = "",
        base_image_data_url: str = "",
        mask_data_url: str = "",
        reference_images: Sequence[Any] | None = None,
        strength: float = 0.72,
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
        provider: str = "",
    ) -> dict[str, Any]:
        """Interactive localized mask inpainting / repaint for Indoor Floorplan or Vector Atlas.

        Accepts ``mask_data_url`` (white = repaint, black = keep) + ``edit_prompt`` +
        optional ``base_image_data_url`` (falls back to currently active backdrop on disk).
        Validate the selection before dispatch and always composite locally on the original pixels.
        """
        clean_edit = (edit_prompt or "").strip()
        if not clean_edit:
            raise ValueError("请填写希望在涂抹区域内修改或重绘的内容描述。")
        if not mask_data_url or not str(mask_data_url).strip():
            raise ValueError("请先在画布上涂抹需要局部修改的区域。")

        rid, world, space, target_id = await asyncio.to_thread(
            self._resolve_target_context,
            target=target,
            space_id=space_id,
            world_id=world_id,
            role_id=role_id,
        )
        tgt = (target or "indoor").strip().lower()

        audience = await asyncio.to_thread(MediaTarget.resolve, self.service, rid, world.world_id)

        def verify_target():
            if MediaTarget.resolve(self.service, rid) != audience:
                raise ValueError("当前角色或世界已变化，请重新选择底图。")
            if space:
                current = self.service.storage.require_indoor_space(space.space_id, world.world_id, space.place_id)
                if current.to_dict() != space.to_dict():
                    raise ValueError("当前户型或底图已变化，请重新涂抹选区。")
            else:
                latest = self.service.storage.get_world(world.world_id)
                if not latest or latest.vector_map != world.vector_map:
                    raise ValueError("当前地图已变化，请重新涂抹选区。")

        # Resolve base image bytes: explicit data URL OR currently active cached/custom backdrop on disk
        base_bytes: bytes | None = None
        if base_image_data_url and str(base_image_data_url).strip():
            base_bytes = decode_image_input(data_url=str(base_image_data_url).strip())
        else:
            existing_key = (
                (space.backdrop_cache_key or space.ai_backdrop_key or space.custom_backdrop_key)
                if space is not None
                else str(
                    (world.vector_map or {}).get("backdrop_cache_key")
                    or (world.vector_map or {}).get("ai_backdrop_key")
                    or (world.vector_map or {}).get("custom_backdrop_key")
                    or ""
                )
            )
            if existing_key:
                loaded = await asyncio.to_thread(
                    self.get_map_art_bytes, existing_key, role_id=rid, world_id=world.world_id
                )
                if loaded is not None:
                    base_bytes = loaded[0]
        if base_bytes is None:
            raise ValueError("当前没有可供局部改图的底图，请先生成 AI 底图、上传底图，或提供底图快照。")

        raw_mask = decode_image_input(data_url=str(mask_data_url).strip())
        base_bytes, mask_bytes, _ = await asyncio.to_thread(normalize_mask_pair, base_bytes, raw_mask)
        parsed_refs = self._parse_reference_list(reference_images)
        self._validate_reference_capabilities(
            provider_preference=provider,
            has_base_or_structure=True,
            reference_images=parsed_refs,
        )

        region_hint = await asyncio.to_thread(describe_mask_region, mask_bytes)
        await asyncio.to_thread(verify_target)
        kind_desc = "top-down 2D architectural floorplan" if tgt == "indoor" else "top-down 2D illustrated pictorial map"
        full_prompt = (
            f"Localized inpainting edit on this {kind_desc}: ONLY modify {region_hint} according to this instruction: "
            f"{clean_edit}. Keep all other rooms, walls, style, lighting, colors, perspective and unmasked areas "
            "completely unchanged. NO text labels, NO watermarks."
        )[:1500]

        art_key = f"ed_{tgt[:2]}_{sanitize_role_slug(target_id)[:14]}_{uuid4().hex[:10]}"
        task_receipt_ed: dict[str, Any] = {}
        receipt_token_ed = _IMAGE_TASK_RECEIPT.set(task_receipt_ed)
        try:
            generated = await self._invoke_image_backend(
                full_prompt,
                role_id=rid,
                cache_key=art_key,
                operation="mask_edit",
                include_character=False,
                base_image=base_bytes,
                mask_bytes=mask_bytes,
                reference_images=parsed_refs,
                strength=strength,
                reference_mode="img2img",
                aspect_ratio="3:2",
                provider_preference=provider,
            )
        finally:
            _IMAGE_TASK_RECEIPT.reset(receipt_token_ed)
        if generated is None:
            err_reason = str(task_receipt_ed.get("last_error_reason") or "").strip()
            err_extra_ed = {
                k: task_receipt_ed[k]
                for k in ("submitted", "may_be_billed", "http_status")
                if k in task_receipt_ed
            }
            if err_reason and err_reason not in ("image_provider_unavailable", "image_backend_unavailable"):
                return {
                    "ok": False,
                    "code": "image_generation_failed",
                    "reason": err_reason,
                    **err_extra_ed,
                    "target": tgt,
                    "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                    "message": format_image_generation_error("局部蒙版改图", err_reason),
                }
            return {
                "ok": False,
                "code": "image_backend_unavailable",
                "reason": err_reason or "image_backend_unavailable",
                **err_extra_ed,
                "target": tgt,
                "capabilities": await asyncio.to_thread(self.get_studio_capabilities, role_id=rid),
                "message": (
                    format_image_generation_error("局部蒙版改图", err_reason)
                    if err_reason == "image_backend_unavailable"
                    else "当前未检测到已启用的生图后端，无法执行局部蒙版改图。"
                ),
            }

        final_bytes, backend_name = generated
        ed_attribution = self._build_task_attribution(
            task_receipt=task_receipt_ed,
            backend_name=backend_name,
            fallback_op_key=art_key,
        )
        clean_final = await asyncio.to_thread(composite_masked_edit, base_bytes, final_bytes, mask_bytes)
        await asyncio.to_thread(verify_target)
        mime, _ext, etag = await asyncio.to_thread(
            self._write_image_by_key,
            self.map_art_dir,
            art_key,
            clean_final,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
            meta={
                "target": tgt,
                "target_id": target_id,
                "backend": backend_name,
                "edit_prompt": clean_edit[:200],
                "region_hint": region_hint,
                "prompt_preview": full_prompt[:260],
            },
        )
        ver = await asyncio.to_thread(
            self._record_backdrop_version,
            target=tgt,
            target_id=target_id,
            raw_bytes=clean_final,
            mode="ai_art",
            label=f"局部改图 · {clean_edit[:18]}",
            backend=backend_name,
            prompt_preview=clean_edit,
            media_target=audience,
            max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
        )
        state_upd = await asyncio.to_thread(
            self.service.update_backdrop_state,
            target=tgt,
            backdrop_mode="ai_art",
            ai_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
            ai_backdrop_key=art_key,
            space_id=space.space_id if space is not None else None,
            world_id=world.world_id,
            role_id=rid,
        )
        response = await self._make_art_response_async(
            art_key=art_key,
            raw_bytes=clean_final,
            mime=mime,
            etag=etag,
            target=tgt,
            mode="ai_art",
            backend=backend_name,
            cached=False,
            prompt_preview=clean_edit,
            state_update=state_upd,
            version=ver,
            message=f"已完成局部蒙版改图（{backend_name}），选区外像素已保留。",
        )
        return {**response, "composited": True, "attribution": ed_attribution}

    def save_uploaded_backdrop(
        self,
        *,
        target: str = "indoor",
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str = "",
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate (magic bytes, <= 8 MiB, no SVG/XSS, EXIF stripped) & save custom DIY backdrop."""
        rid, world, space, target_id = self._resolve_target_context(
            target=target, space_id=space_id, world_id=world_id, role_id=role_id
        )
        audience = MediaTarget.resolve(self.service, rid, world.world_id)
        tgt = (target or "indoor").strip().lower()
        decoded = decode_image_input(
            raw_bytes=raw_bytes,
            base64_str=base64_str,
            data_url=data_url,
            filename=filename or None,
        )
        clean_bytes, _mime_clean, _ext_clean = sanitize_and_strip_exif(decoded, filename=filename or None)
        art_key = f"up_{tgt[:2]}_{sanitize_role_slug(target_id)[:14]}_{uuid4().hex[:10]}"
        mime, _ext, etag = self._write_image_by_key(
            self.map_art_dir,
            art_key,
            clean_bytes,
            media_target=audience,
            meta={
                "target": tgt,
                "target_id": target_id,
                "source": "custom_upload",
                "filename": (filename or "backdrop")[:80],
            },
        )
        ver = self._record_backdrop_version(
            target=tgt,
            target_id=target_id,
            raw_bytes=clean_bytes,
            mode="custom_image",
            label="自传底图",
            backend="本地自传图片",
            prompt_preview=filename or "自定义上传底图",
            media_target=audience,
        )
        state_upd = self.service.update_backdrop_state(
            target=tgt,
            backdrop_mode="custom_image",
            custom_backdrop_url=f"./api/world/art/{art_key}?v={etag}",
            custom_backdrop_key=art_key,
            space_id=space.space_id if space is not None else None,
            world_id=world.world_id,
            role_id=rid,
        )
        return self._make_art_response(
            art_key=art_key,
            raw_bytes=clean_bytes,
            mime=mime,
            etag=etag,
            target=tgt,
            mode="custom_image",
            backend="本地自传图片",
            cached=False,
            prompt_preview=filename or "自传底图",
            state_update=state_upd,
            version=ver,
            message="自定义底图已安全上传并自动清除隐私元数据！可点击微调按钮拖拽对齐锚点。",
        )

    def list_backdrop_history(
        self,
        *,
        target: str = "indoor",
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
        include_thumbs: bool = True,
    ) -> dict[str, Any]:
        """List up to 8 recent backdrop versions for the active indoor floorplan or vector map."""
        rid, world, _space, target_id = self._resolve_target_context(
            target=target, space_id=space_id, world_id=world_id, role_id=role_id
        )
        tgt = (target or "indoor").strip().lower()
        entries = self._load_history_index(tgt, target_id)
        out: list[dict[str, Any]] = []
        for entry in entries[:MAX_BACKDROP_HISTORY]:
            vid = str(entry.get("version_id") or "")
            item = dict(entry)
            if include_thumbs and vid:
                loaded = self._read_image_by_key(
                    self.map_art_history_dir, vid, role_id=rid, world_id=world.world_id
                )
                if loaded is not None:
                    p_bytes, p_mime = _make_inline_preview(
                        loaded[0],
                        loaded[1],
                        max_dim=320,
                        cache_key=f"map_art_hist:{vid}",
                        etag=f"{loaded[2]}:{len(loaded[0])}",
                    )
                    item["thumb_data_url"] = f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}"
            out.append(item)
        return {
            "target": tgt,
            "target_id": target_id,
            "versions": out,
            "capabilities": self.get_studio_capabilities(),
        }

    def revert_backdrop_version(
        self,
        *,
        version_id: str,
        target: str = "indoor",
        space_id: str | None = None,
        world_id: str | None = None,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Revert active indoor or vector backdrop to a stored history version."""
        vid = str(version_id or "").strip()
        if not _SAFE_KEY_RE.fullmatch(vid):
            raise ValueError("无效的历史版本标识。")
        rid, world, space, target_id = self._resolve_target_context(
            target=target, space_id=space_id, world_id=world_id, role_id=role_id
        )
        tgt = (target or "indoor").strip().lower()
        entries = self._load_history_index(tgt, target_id)
        matched = next((e for e in entries if e.get("version_id") == vid), None)
        if matched is None:
            raise ValueError("未找到对应的历史版本记录。")
        loaded = self._read_image_by_key(
            self.map_art_history_dir, vid, role_id=rid, world_id=world.world_id
        )
        if loaded is None:
            raise ValueError("该历史版本的图片文件已不存在。")
        raw, mime, etag = loaded
        restored_mode = str(matched.get("mode") or "ai_art")
        if restored_mode not in ("ai_art", "custom_image"):
            restored_mode = "ai_art"
        url = f"./api/world/art/{vid}?v={etag}"
        kwargs: dict[str, Any] = {
            "target": tgt,
            "backdrop_mode": restored_mode,
            "backdrop_image_url": url,
            "backdrop_cache_key": vid,
            "space_id": space.space_id if space is not None else None,
            "world_id": world.world_id,
            "role_id": rid,
        }
        if restored_mode == "custom_image":
            kwargs["custom_backdrop_url"] = url
            kwargs["custom_backdrop_key"] = vid
        else:
            kwargs["ai_backdrop_url"] = url
            kwargs["ai_backdrop_key"] = vid
        state_upd = self.service.update_backdrop_state(**kwargs)
        return self._make_art_response(
            art_key=vid,
            raw_bytes=raw,
            mime=mime,
            etag=etag,
            target=tgt,
            mode=restored_mode,
            backend=str(matched.get("backend") or "历史版本回退"),
            cached=True,
            prompt_preview=str(matched.get("prompt_preview") or ""),
            state_update=state_upd,
            version=matched,
            message=f"已回退至历史版本「{matched.get('label') or vid}」。",
        )

    def get_map_art_bytes(
        self,
        art_key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> tuple[bytes, str, str] | None:
        loaded = self._read_image_by_key(
            self.map_art_dir, art_key, role_id=role_id, world_id=world_id, public=public
        )
        if loaded is not None:
            return loaded
        return self._read_image_by_key(
            self.map_art_history_dir, art_key, role_id=role_id, world_id=world_id, public=public
        )

    def get_map_art_data_url(
        self,
        art_key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> dict[str, Any] | None:
        loaded = self.get_map_art_bytes(art_key, role_id=role_id, world_id=world_id, public=public)
        if loaded is None:
            return None
        raw, mime, etag = loaded
        p_bytes, p_mime = _make_inline_preview(
            raw,
            mime,
            max_dim=1440,
            cache_key=f"map_art:{art_key}",
            etag=f"{etag}:{len(raw)}",
        )
        return {
            "art_key": art_key,
            "etag": etag,
            "mime_type": p_mime,
            "data_url": f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}",
        }

    async def get_map_art_data_url_async(
        self,
        art_key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> dict[str, Any] | None:
        """Non-blocking map art inline data-URL loader."""
        return await asyncio.to_thread(
            self.get_map_art_data_url, art_key, role_id=role_id, world_id=world_id, public=public
        )
