"""Photo pins, companion photo sync, private chat scene sync and background art job runner mixin."""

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
from ..approved_artifacts import ApprovedArtifacts, ArtifactError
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
    PlaceRequest,
    PLUGIN_ID,
    PlaceNode,
    SceneSnapshot,
    World,
    _ASCII_LETTER_RE,
    _CJK_RE,
    _FURNITURE_EN,
    _INLINE_PREVIEW_CACHE,
    _IMAGE_EXTS,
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


class SceneArtMediaJobsMixin:
    # --------------------------------- Local Photo Pin Upload & Companion Sync
    def _create_photo_pin_from_bytes(
        self,
        *,
        raw: bytes,
        role_id: str | None,
        place_id: str,
        caption: str,
        source_tag: str = "upload",
        media_target: MediaTarget | None = None,
        capture: Mapping[str, Any] | None = None,
        artifact_id: str = "",
        taken_at: str | None = None,
        visibility: str = "private_pair",
        art_key: str = "",
        sha256: str = "",
        lat: float | None = None,
        lng: float | None = None,
        en_route: bool = False,
        to_place_name: str = "",
        transit_mode: str = "",
        user_id: str = "",
        request_id: str = "",
        max_bytes: int = MAX_PHOTO_UPLOAD_BYTES,
    ) -> dict[str, Any]:
        digest = hashlib.sha256(raw).hexdigest()
        eff_sha = str(sha256 or "").strip().lower() or digest
        eff_art = str(art_key or "").strip()
        audience = media_target or MediaTarget.resolve(self.service, role_id or "")
        pin_key = f"ph_{uuid4().hex[:14]}"
        pin_id = f"pin_{uuid4().hex[:12]}"
        etag = digest[:16]
        detected = detect_avatar_image_format(raw)
        if not detected:
            raise ValueError("照片格式无效。")
        mime, ext = detected
        started = False

        def _install() -> None:
            nonlocal started
            started = True
            self._write_image_by_key(
                self.photo_pins_dir, pin_key, raw, media_target=audience, pin_id=pin_id,
                meta={"source": source_tag, "place_id": place_id, "art_key": eff_art, "sha256": eff_sha},
                max_bytes=max_bytes,
            )

        try:
            result = self.service.pin_photo(
                {
                    "role_id": audience.role_id, "world_id": audience.world_id,
                    "request_id": request_id, "place_id": place_id,
                    **({"user_id": user_id} if user_id else {}),
                    "caption": caption,
                    "thumb_ref": audience.link(f"./api/photos/image/{pin_key}", etag),
                    "artifact_id": artifact_id or (f"scene_art:{eff_art}" if eff_art else f"local:{pin_key}"),
                    "taken_at": taken_at or utc_now_iso(), "visibility": visibility,
                    "art_key": eff_art, "sha256": eff_sha,
                    "lat": lat, "lng": lng, "en_route": en_route,
                    "to_place_name": to_place_name, "transit_mode": transit_mode,
                },
                local_pin_id=pin_id, capture=capture, install=_install, source_owner=audience.owner,
            )
        except Exception:
            if started and not self.service.storage.media_file("photo", pin_key):
                for suffix in (ext, "meta.json"):
                    self._safe_file(self.photo_pins_dir, f"{pin_key}.{suffix}").unlink(missing_ok=True)
            raise
        pin = dict(result["pin"])
        if result["deduplicated"]:
            pin["deduplicated"] = True
        p_bytes, p_mime = _make_inline_preview(
            raw, mime, max_dim=720, cache_key=f"photo_pin:{audience.owner}:{etag}", etag=f"{etag}:{len(raw)}",
        )
        if self.service.private_owner(audience.role_id) != audience.owner:
            raise ValueError("授权窗口已变化，请重新查看照片墙。")
        pin["data_url"] = f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}"
        return pin

    def save_uploaded_photo_pin(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
        role_id: str | None = None,
        world_id: str | None = None,
        place_id: str | None = None,
        request_id: str = "",
        caption: str = "",
    ) -> dict[str, Any]:
        target = MediaTarget.resolve(self.service, role_id or "")
        if world_id and world_id != target.world_id:
            raise ValueError("目标世界已变更，请重新确认。")
        presence = self.service.storage.get_presence(target.role_id)
        if not presence or presence.world_id != target.world_id:
            raise ValueError("当前角色尚未选择世界。")
        place = self.service.storage.get_place(target.world_id, place_id or presence.current_place_id)
        if not place:
            raise ValueError("目标地点不可用。")
        decoded = decode_image_input(
            raw_bytes=raw_bytes, base64_str=base64_str, data_url=data_url, filename=filename,
        )
        clean_bytes, _, _ = sanitize_and_strip_exif(decoded, filename=filename)
        pin = self._create_photo_pin_from_bytes(
            raw=clean_bytes, media_target=target, request_id=request_id, role_id=target.role_id,
            place_id=place.place_id, caption=(caption or "").strip() or f"在{place.name}留下的照片",
            source_tag="user_upload", lat=place.lat, lng=place.lng, en_route=False,
        )
        return {"ok": True, "pin": pin, "request_id": request_id,
                "deduplicated": bool(pin.get("deduplicated")), "message": "照片已钉在地图上。"}

    def get_photo_pin_bytes(self, photo_key: str, **scope: Any) -> tuple[bytes, str, str] | None:
        return self._read_image_by_key(self.photo_pins_dir, photo_key, **scope)

    def get_photo_pin_data_url(self, photo_key: str, **scope: Any) -> dict[str, Any] | None:
        loaded = self._read_image_by_key(self.photo_pins_dir, photo_key, **scope)
        if loaded is None:
            return None
        raw, mime, etag = loaded
        p_bytes, p_mime = _make_inline_preview(
            raw,
            mime,
            max_dim=900,
            cache_key=f"photo_pin:{photo_key}",
            etag=f"{etag}:{len(raw)}",
        )
        return {
            "photo_key": photo_key,
            "etag": etag,
            "mime_type": p_mime,
            "data_url": f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}",
        }

    async def get_photo_pin_data_url_async(self, photo_key: str) -> dict[str, Any] | None:
        """Non-blocking photo pin inline data-URL loader."""
        return await asyncio.to_thread(self.get_photo_pin_data_url, photo_key)

    async def sync_companion_photos(
        self, *, role_id: str | None = None, world_id: str | None = None,
        place_id: str | None = None, limit: int = 6,
    ) -> dict[str, Any]:
        """Import only completed generated artifacts bound to this approved window."""
        return await asyncio.to_thread(
            self._import_approved_photos, role_id, world_id, place_id, max(1, min(12, limit)),
        )

    def _import_approved_photos(self, role_id, world_id, place_id, limit) -> dict[str, Any]:
        imported: list[dict[str, Any]] = []
        skipped = 0

        def receipt(ok: bool, reason: str, message: str) -> dict[str, Any]:
            count = len(imported)
            return {
                "ok": ok, "reason": reason, "imported_count": count, "synced_count": count,
                "skipped_count": skipped, "pins": imported, "message": message,
            }

        try:
            if not self.service.config.get("enable_companion_bridge", True):
                raise ArtifactError("bridge_disabled")
            session = ApprovedArtifacts(self._host_api_fn(), role_id or "")
            rid = session.grant["map_role_id"]
            target = MediaTarget.resolve(self.service, rid, world_id or "")
            presence = self.service.storage.get_presence(rid)
            if not presence or presence.world_id != target.world_id:
                raise ArtifactError("target_changed")
            pid = str(place_id or presence.current_place_id).strip()
            place = self.service.storage.get_place(target.world_id, pid)
            if not place:
                raise ArtifactError("target_changed")
            items = session.list(limit)
            for item in items:
                if not session.eligible(item):
                    skipped += 1
                    continue
                aid = item["artifact_id"]
                digest = item["sha256"]
                if self.service.storage.list_photo_pins(
                    target.world_id, place_id=pid, role_id=rid, owned=True, limit=1, source=("", digest, aid),
                ):
                    continue
                raw = session.read(aid, sha256=digest)
                clean, _, _ = sanitize_and_strip_exif(raw, max_bytes=MAX_GENERATED_ARTIFACT_BYTES)
                session.check()
                current = self.service.storage.get_presence(rid)
                if (not current or current.world_id != target.world_id
                        or not place_id and current.current_place_id != pid
                        or self.service.storage.get_place(target.world_id, pid) != place
                        or self.service.private_owner(rid) != target.owner):
                    raise ArtifactError("target_changed")
                pin = self._create_photo_pin_from_bytes(
                    raw=clean, media_target=target, role_id=rid, place_id=pid,
                    caption=f"{place.name} · 生活照", source_tag="companion_sync", artifact_id=aid,
                    taken_at=item.get("created_at"), sha256=digest,
                    max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
                )
                if not pin.get("deduplicated"):
                    imported.append(pin)
            session.check()
        except ArtifactError as exc:
            messages = {
                "capability_denied": "请先为当前私聊窗口授权读取陪伴图库。",
                "account_not_authorized": "请先在陪伴插件中授权当前私聊窗口。",
                "unsupported_host": "当前陪伴版本尚未提供授权图库接口。",
                "not_connected": "陪伴插件尚未连接。",
                "bridge_disabled": "已关闭陪伴联动。",
                "ambiguous_target": "有多个可用窗口，请先确认同步目标。",
                "target_changed": "地点或世界已变化，请重新选择。",
                "authorization_changed": "授权已变化，请刷新后重新确认。",
            }
            if exc.reason in ("authorization_changed", "target_changed", "account_not_authorized"):
                imported.clear()
            return receipt(False, exc.reason, messages.get(exc.reason, "部分作品暂时无法核实，请稍后重试。"))
        except (ValueError, OSError):
            return receipt(False, "invalid_artifact", "作品或地点暂时无法核实，请刷新后重试。")
        if skipped:
            return receipt(False, "unverified_artifacts", f"已同步 {len(imported)} 张，另有 {skipped} 项未能确认归属。")
        if not imported:
            return receipt(True, "no_new_photos", "已检查陪伴相册，暂无新生活照。")
        return receipt(True, "imported", f"已同步 {len(imported)} 张生活照。")

    # ------------------------------------ Platform-Agnostic Private Chat Sync
    async def sync_scene_to_chat(
        self, *, role_id: str | None = None, note: str = "", world_id: str = "",
        place_id: str = "", room_id: str | None = None, request_id: str = "",
    ) -> dict[str, Any]:
        """Confirm context registration separately from message history and delivery."""
        def _sync():
            service, bridge = self.service, self._companion_bridge
            target = MediaTarget.resolve(service, role_id or "")
            if world_id and world_id != target.world_id:
                raise ValueError("当前世界已切换，请重新确认。")
            rid = target.role_id
            connected = bool(bridge and getattr(bridge, "is_connected", False))
            register = getattr(bridge, "sync_cep_v2_external_state", None)
            with service.storage.transaction() as conn:
                presence = service.storage.get_presence(rid)
                if not presence or presence.world_id != target.world_id:
                    raise ValueError("场景已变化，请重新读取。")
                place = service.storage.get_place(target.world_id, presence.current_place_id)
                if not place or (place_id and place_id != place.place_id):
                    raise ValueError("当前地点已变更。")
                if room_id is not None and room_id != (presence.room_id or ""):
                    raise ValueError("当前房间已变化。")
                scene = (rid, target.world_id, place.place_id, presence.room_id or "", target.owner)
                op = PlaceRequest.prepare(service.storage, rid, "scene_context", {
                    "request_id": request_id, "scene": scene, "note": note,
                })
                prior = op.previous(conn)
                if not prior:
                    op.commit(conn, service.storage, "pending")
            state = prior or "unavailable"
            if not prior:
                if connected and callable(register):
                    try:
                        result = register(role_id=rid, scope="private", expected_scene=scene, note=note)
                        state = "synced" if result.get("ok") is True else (
                            "unknown" if result.get("scheduled") else "rejected"
                        )
                    except Exception as exc:
                        diagnostics.logger.debug("Scene context not confirmed: %s", type(exc).__name__)
                        state = "unknown"
                op.finish_pending(service.storage, state)
            if service.private_owner(rid) != target.owner:
                raise ValueError("授权窗口已变化，请重新读取。")
            success = state == "synced"
            return {
                "ok": success,
                "request_id": request_id, "deduplicated": bool(prior),
                "connected": connected, "context_synced": success,
                "context_status": "unknown" if state == "pending" else state,
                "delivered": False, "history_recorded": False, "delivery_status": "not_requested",
                "world_id": target.world_id, "role_id": rid, "room_id": scene[3],
                "place_id": place.place_id, "place_name": place.name, "city": place.city,
                "co_present": bool(presence.co_present),
                "message": (f"已更新私聊场景上下文「{place.name}」。" if success
                            else "私聊场景上下文尚未确认同步。"),
            }

        return await asyncio.to_thread(_sync)

    # Backward-compatible alias for existing callers/tests
    async def sync_scene_to_qq(
        self,
        *,
        role_id: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        return await self.sync_scene_to_chat(role_id=role_id, note=note)

    # ------------------------------ Detached Background Art Generation Jobs
    @staticmethod
    def _compact_job_result(res: Mapping[str, Any]) -> dict[str, Any]:
        """Strip large inline data URLs before persisting job summary in SQLite."""
        compact: dict[str, Any] = {}
        for k, v in res.items():
            if k == "data_url":
                continue
            if k == "scene_art" and isinstance(v, Mapping):
                compact[k] = {sk: sv for sk, sv in v.items() if sk != "data_url"}
            elif k == "pin" and isinstance(v, Mapping):
                compact[k] = {sk: sv for sk, sv in v.items() if sk != "data_url"}
            elif k in ("indoor_spaces", "indoor_space", "world"):
                # Avoid duplicating giant full-world blobs inside art_jobs; clients re-fetch/patch cleanly
                if k == "indoor_space" and isinstance(v, Mapping):
                    compact["space_id"] = str(v.get("space_id") or "")
                elif k == "world" and isinstance(v, Mapping):
                    compact["world_id"] = str(v.get("world_id") or "")
            else:
                compact[k] = v
        return compact

    def _hydrate_job_result(self, job: dict[str, Any], *, include_data_url: bool = False) -> dict[str, Any]:
        out = dict(job)
        res = dict(out.get("result") or {}) if isinstance(out.get("result"), Mapping) else {}
        if include_data_url and out.get("status") == "completed":
            job_scope = {
                "role_id": str(out.get("role_id") or ""),
                "world_id": str(out.get("world_id") or ""),
            }
            if out.get("kind") == "scene_art":
                sa = res.get("scene_art") if isinstance(res.get("scene_art"), Mapping) else {}
                ck = str(sa.get("art_key") or sa.get("cache_key") or "")
                if ck and not sa.get("data_url"):
                    loaded = self.get_scene_art_data_url(ck, **job_scope)
                    if loaded:
                        sa_copy = dict(sa)
                        sa_copy["data_url"] = loaded["data_url"]
                        res["scene_art"] = sa_copy
            else:
                ak = str(res.get("art_key") or res.get("cache_key") or "")
                if ak and not res.get("data_url"):
                    loaded = self.get_map_art_data_url(ak, **job_scope)
                    if loaded:
                        res["data_url"] = loaded["data_url"]
        out["result"] = res
        return out

    def get_art_job(
        self, job_id: str, *, include_data_url: bool = False,
        role_id: str | None = None, world_id: str | None = None,
    ) -> dict[str, Any] | None:
        rid = self.service.resolve_canonical_role_id(role_id)
        job = self.service.storage.get_art_job(job_id, role_id=rid)
        if not job or (world_id and job["world_id"] != world_id):
            return None
        return self._hydrate_job_result(job, include_data_url=include_data_url)

    async def get_art_job_async(
        self,
        job_id: str,
        *,
        include_data_url: bool = False,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Non-blocking art job lookup (offloads preview hydration when requested)."""
        return await asyncio.to_thread(
            self.get_art_job,
            job_id,
            include_data_url=include_data_url,
            role_id=role_id,
            world_id=world_id,
        )

    def list_art_jobs(
        self,
        *,
        world_id: str | None = None,
        role_id: str | None = None,
        limit: int = 12,
        include_data_url: bool = False,
    ) -> list[dict[str, Any]]:
        rid = self.service.resolve_canonical_role_id(role_id)
        rows = self.service.storage.list_art_jobs(role_id=rid, world_id=world_id, limit=limit)
        return [self._hydrate_job_result(r, include_data_url=include_data_url) for r in rows]

    async def list_art_jobs_async(
        self,
        *,
        world_id: str | None = None,
        limit: int = 12,
        include_data_url: bool = False,
    ) -> list[dict[str, Any]]:
        """Non-blocking art job list (offloads preview hydration when requested)."""
        return await asyncio.to_thread(
            self.list_art_jobs,
            world_id=world_id,
            limit=limit,
            include_data_url=include_data_url,
        )

    def has_inflight_scene_art_job(self, role_id: str | None = None) -> tuple[bool, str | None]:
        """Return ``(is_inflight, job_id)`` for any active ``scene_art`` job for ``role_id``."""
        role_key = self._job_role_key(role_id)
        job_id = self._inflight_scene_art_by_role.get(role_key)
        if job_id and job_id in self._art_job_tasks:
            task = self._art_job_tasks[job_id]
            if not task.done():
                return True, job_id
        self._inflight_scene_art_by_role.pop(role_key, None)
        return False, None

    def _is_image_backend_patched(self) -> bool:
        fn = getattr(self, "_invoke_image_backend", None)
        return getattr(fn, "__func__", None) is not type(self)._invoke_image_backend

    async def _evaluate_visual_shift_worthy(
        self,
        snap: SceneSnapshot,
        *,
        role_id: str,
        signature: str,
        reason: str = "scene_opened",
    ) -> tuple[bool, str]:
        """Optional fast Laya/GD2 pre-gate via AstrBot ``context.decision.ask`` or ``LayaDecisionPort``.

        Tries AstrBot native ``context.decision`` first (e.g. ``hajimi_gemini_decision_2``),
        and seamlessly falls back to ``companion_bridge`` / ``private_companion`` ``LayaDecisionPort``
        when AstrBot ``context.decision`` is unavailable or unconfigured.
        Always fails open (allows generation) when disabled, unavailable, or on error.
        """
        gate_mode = str(self.service.config.get("scene_auto_decision_gate", "auto_jev") or "auto_jev").strip().lower()
        if gate_mode in ("off", "false", "0", "disabled"):
            return True, "gate_disabled"

        ctx = self._effective_astrbot_context()
        decision_svc = getattr(ctx, "decision", None) if ctx is not None else None
        ask_fn = getattr(decision_svc, "ask", None) if decision_svc is not None else None

        port = None
        if not callable(ask_fn):
            resolver = getattr(self, "_resolve_laya_decision_port", None)
            port = await asyncio.to_thread(resolver) if callable(resolver) else None
            if port is None:
                return True, "decision_unavailable"

        prev_sig = ""
        try:
            st_fn = getattr(self.service.storage, "get_scene_auto_art_status", None)
            if callable(st_fn):
                st = st_fn(role_id)
                if isinstance(st, Mapping):
                    prev_sig = str(st.get("last_signature") or "")
        except Exception:
            prev_sig = ""

        instructions = (
            "Does this scene transition represent a genuinely meaningful visual shift "
            "(new location/room, noticeable weather or time-of-day shift, or strong emotional shift) "
            "worth generating a fresh companion scene illustration rather than skipping a minor tick?"
        )
        true_criteria = (
            "Meaningful visual change in place, room, lighting, weather, or clear mood scene worth new artwork."
        )
        false_criteria = (
            "Minor incremental mood/tick fluctuation with minimal visual difference; skip spending image credits."
        )

        state = {
            "trigger_reason": str(reason or "scene_opened"),
            "place_name": snap.place_name,
            "city": snap.city,
            "room_name": snap.room_name or "",
            "indoor_or_outdoor": snap.indoor_or_outdoor,
            "solar_phase": snap.solar_phase,
            "weather": str((snap.weather or {}).get("condition") or ""),
            "mood_label": snap.mood_label,
            "status_line": (snap.status_line or "")[:120],
            "current_signature": signature,
            "previous_signature": prev_sig,
        }

        if callable(ask_fn):
            question_obj: Any
            try:
                from astrbot.core.provider.entities import DecisionBooleanQuestion

                question_obj = DecisionBooleanQuestion(
                    instructions=instructions,
                    criteria={
                        "true": true_criteria,
                        "false": false_criteria,
                    },
                )
            except Exception:
                question_obj = {
                    "type": "boolean",
                    "instructions": instructions,
                }
            try:
                answers = await asyncio.wait_for(
                    ask_fn({"visual_shift_worthy": question_obj}, state=state),
                    timeout=5.0,
                )
                ans = answers.get("visual_shift_worthy") if isinstance(answers, Mapping) else None
                if ans is None:
                    return True, "decision_empty_allow"
                if isinstance(ans, bool):
                    return ans, ("jev_allow" if ans else "jev_skip")
                if isinstance(ans, Mapping):
                    if "value" in ans:
                        val = bool(ans["value"])
                        return val, ("jev_allow" if val else "jev_skip")
                    if "probability" in ans:
                        val = float(ans["probability"]) >= 0.5
                        return val, ("jev_allow" if val else "jev_skip")
                    return True, "decision_allow"
                if hasattr(ans, "value"):
                    val = bool(getattr(ans, "value"))
                    return val, ("jev_allow" if val else "jev_skip")
                if hasattr(ans, "probability"):
                    val = float(getattr(ans, "probability")) >= 0.5
                    return val, ("jev_allow" if val else "jev_skip")
                return True, "decision_allow"
            except Exception as exc:
                diagnostics.logger.debug(
                    "AstrBot visual_shift_worthy decision gate unavailable, checking LayaDecisionPort: %s",
                    type(exc).__name__,
                )

        # Fallback: companion_bridge / private_companion LayaDecisionPort bus
        if port is None:
            resolver = getattr(self, "_resolve_laya_decision_port", None)
            port = await asyncio.to_thread(resolver) if callable(resolver) else None
        if port is None:
            return True, "decision_fallback_allow"

        is_ready_fn = getattr(port, "is_ready", None)
        if callable(is_ready_fn):
            try:
                if await asyncio.to_thread(is_ready_fn) is False:
                    return True, "laya_port_not_ready"
            except Exception:
                return True, "decision_fallback_allow"

        state_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"), default=str)
        ask_bool_fn = getattr(port, "ask_boolean", None)
        classify_fn = getattr(port, "classify_questions", None)
        try:
            if callable(ask_bool_fn):
                offered = {
                    "logical_source": "map_companion.scene_auto_art",
                    "timeout_seconds": 5.0,
                    "true_criteria": true_criteria,
                    "false_criteria": false_criteria,
                }
                try:
                    params = inspect.signature(ask_bool_fn).parameters
                    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                        kwargs = offered
                    else:
                        kwargs = {k: v for k, v in offered.items() if k in params}
                except (TypeError, ValueError):
                    kwargs = {}
                res = await asyncio.wait_for(
                    ask_bool_fn("visual_shift_worthy", instructions, state_json, **kwargs),
                    timeout=5.5,
                )
                if isinstance(res, Mapping) and res.get("status") == "ok" and isinstance(res.get("answer"), bool):
                    val = bool(res["answer"])
                    return val, ("laya_allow" if val else "laya_skip")
                return True, "decision_fallback_allow"

            if callable(classify_fn):
                q_spec = {
                    "visual_shift_worthy": {
                        "type": "noul",
                        "instructions": instructions,
                        "criteria": {
                            "true": true_criteria,
                            "false": false_criteria,
                        },
                    }
                }
                offered_cls = {
                    "logical_source": "map_companion.scene_auto_art",
                    "timeout_seconds": 5.0,
                }
                try:
                    params = inspect.signature(classify_fn).parameters
                    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                        cls_kwargs = offered_cls
                    else:
                        cls_kwargs = {k: v for k, v in offered_cls.items() if k in params}
                except (TypeError, ValueError):
                    cls_kwargs = {}
                raw = await asyncio.wait_for(
                    classify_fn(state_json, q_spec, **cls_kwargs),
                    timeout=5.5,
                )
                if isinstance(raw, Mapping):
                    inner = raw.get("answers")
                    container = inner if isinstance(inner, Mapping) else raw
                    ans = container.get("visual_shift_worthy")
                    if isinstance(ans, bool):
                        return ans, ("laya_allow" if ans else "laya_skip")
                    if isinstance(ans, Mapping):
                        if isinstance(ans.get("value"), bool):
                            val = bool(ans["value"])
                            return val, ("laya_allow" if val else "laya_skip")
                        for prob_key in ("noul", "probability"):
                            if ans.get(prob_key) is not None:
                                val = float(ans[prob_key]) >= 0.5
                                return val, ("laya_allow" if val else "laya_skip")
                        raw_choice = str(ans.get("choice") or "").strip().lower()
                        if raw_choice in {"yes", "true", "1"}:
                            return True, "laya_allow"
                        if raw_choice in {"no", "false", "0"}:
                            return False, "laya_skip"
                return True, "decision_fallback_allow"
        except Exception as exc:
            diagnostics.logger.debug("Optional LayaDecisionPort visual_shift_worthy gate fell back to allow: %s", type(exc).__name__)
        return True, "decision_fallback_allow"

    async def maybe_auto_generate_scene_art(
        self,
        *,
        role_id: str | None = None,
        place_id: str | None = None,
        snapshot: SceneSnapshot | None = None,
        reason: str = "scene_opened",
        scope: str = "private",
        aspect_ratio: str = "",
        now_ts: float | None = None,
        bypass_toggle: bool = False,
        arrival_log_id: str = "",
    ) -> dict[str, Any]:
        """Opt-in, non-blocking background auto-generator for 「此刻场景」 artwork.

        Strictly enforces:
        1. ``scene_auto_generate`` enabled (or explicit ``bypass_toggle=True`` for opt-in ``auto_photo_on_arrival``)
        2. Private scope ONLY (refuses ``scope == "group"``)
        3. Single in-flight deduplication per role (never fires 2 jobs concurrently!)
        4. Skips when a cached image already exists for ``(place_id, room_id, mood_label, time_period)``
        5. Cooldown (``scene_auto_generate_cooldown_minutes``, 5..720, default 30) &
           daily limit (``scene_auto_generate_daily_limit``, 1..50, default 8) atomically persisted in SQLite
        6. Detached non-blocking submission via ``submit_art_job(..., wait_for_completion=False)``
        """
        if str(scope or "private").strip().lower() != "private":
            return {"ok": True, "triggered": False, "reason": "group_scope_disallowed"}

        auto_enabled = self.service.config.get("scene_auto_generate")
        if auto_enabled is None:
            auto_enabled = self.service.config.get("auto_generate_scene_art", False)
        if not bypass_toggle and not bool(auto_enabled):
            try:
                eff_rid = self.service.resolve_canonical_role_id(role_id)
                await asyncio.to_thread(
                    self.service.storage.record_scene_auto_art_outcome,
                    eff_rid,
                    triggered=False,
                    reason="disabled",
                    trigger_source=reason,
                    now_ts=now_ts,
                )
            except Exception:
                pass
            return {"ok": True, "triggered": False, "reason": "disabled"}

        rid, world, presence, current_place = await asyncio.to_thread(
            self.service.resolve_active_context, role_id=role_id
        )

        async def _note_outcome(triggered: bool, out_reason: str, gate: str = "") -> None:
            try:
                await asyncio.to_thread(
                    self.service.storage.record_scene_auto_art_outcome,
                    rid,
                    triggered=triggered,
                    reason=out_reason,
                    trigger_source=reason,
                    decision_gate=gate,
                    now_ts=now_ts,
                )
            except Exception:
                pass

        if reason in ("arrival_auto_photo", "autonomous_photo_pin_only", "weather_shift", "mood_shift", "story_arc_transition"):
            comp_snap = await asyncio.to_thread(self.service._get_companion_snapshot_safe, role_id=rid)
            if is_companion_sleeping(comp_snap, now_ts=now_ts):
                await _note_outcome(False, "sleeping")
                return {"ok": True, "triggered": False, "reason": "sleeping"}
        target_place = (
            await asyncio.to_thread(self.service.storage.get_place, world.world_id, place_id)
            if place_id
            else None
        )
        if not place_id:
            target_place = current_place
        if target_place is None or (arrival_log_id and not await asyncio.to_thread(
            self.service.journey_receipts.resolve, arrival_log_id, rid, world.world_id, target_place.place_id,
        )):
            return {"ok": False, "triggered": False, "reason": "target_changed"}

        # Synchronous pre-await single in-flight guard (prevents concurrent bursts firing 2 jobs!)
        inflight, existing_job_id = self.has_inflight_scene_art_job(rid)
        pending_role = self._job_role_key(rid)
        if inflight or pending_role in self._auto_scene_art_pending_roles:
            existing_rec = (
                await asyncio.to_thread(self.get_art_job, existing_job_id, role_id=rid)
                if existing_job_id
                else {"job_id": "", "status": "running"}
            )
            return {
                "ok": True,
                "triggered": False,
                "deduplicated": True,
                "reason": "in_flight",
                "job_id": existing_job_id or "",
                "job": existing_rec,
            }

        self._auto_scene_art_pending_roles.add(pending_role)
        try:
            snap = snapshot
            if snap is None:
                snap = await self.service._build_snapshot_async(
                    world=world, presence=presence, place=target_place, scope_kind="private"
                )
            art_info = await self.get_scene_art_info_async(snap, include_data_url=False, allow_fallback=False)
            sig = str(art_info.get("signature") or build_scene_signature(snap))
            if art_info.get("has_art"):
                art_key = str(art_info.get("art_key") or "")
                pins = await asyncio.to_thread(
                    self.service.storage.list_photo_pins, world.world_id, role_id=rid, place_id=target_place.place_id,
                    owned=True, source=(art_key, "", ""), limit=1,
                )
                removed = await asyncio.to_thread(self.service.storage.removed_photo_art, rid, world.world_id, art_key)
                pin_id = pins[0].pin_id if pins else ""
                if not pin_id and not removed and reason in ("arrival_auto_photo", "autonomous_photo_pin_only"):
                    original = art_info.get("capture") or {}
                    if not original.get("en_route"):
                        loaded = await asyncio.to_thread(
                            self.get_scene_art_bytes, art_key, role_id=rid, world_id=world.world_id,
                        )
                        if loaded:
                            pin = await asyncio.to_thread(
                                self._create_photo_pin_from_bytes,
                                raw=loaded[0], role_id=rid, place_id=target_place.place_id,
                                media_target=await asyncio.to_thread(MediaTarget.resolve, self.service, rid, world.world_id),
                                art_key=art_key, caption=target_place.name, source_tag="scene_art",
                                taken_at=original.get("taken_at") or art_info.get("generated_at"),
                                capture=original, lat=original.get("lat"), lng=original.get("lng"),
                                max_bytes=MAX_GENERATED_ARTIFACT_BYTES,
                            )
                            pin_id = str(pin.get("pin_id") or "")
                await _note_outcome(False, "already_cached")
                return {
                    "ok": True,
                    "triggered": False,
                    "cached": True,
                    "pinned": bool(pin_id),
                    "pin_id": pin_id,
                    "pin_removed": bool(removed and not pins),
                    "reason": "already_cached",
                    "cache_key": art_info.get("cache_key", ""),
                    "signature": sig,
                }

            backend_avail, _ = self.get_backend_availability()
            if not backend_avail and not self._is_image_backend_patched():
                await _note_outcome(False, "image_backend_unavailable")
                return {
                    "ok": True,
                    "triggered": False,
                    "reason": "image_backend_unavailable",
                    "signature": sig,
                }

            worthy, gate_status = await self._evaluate_visual_shift_worthy(
                snap,
                role_id=rid,
                signature=sig,
                reason=reason,
            )
            if not worthy:
                await _note_outcome(False, "visual_shift_not_worthy", gate=gate_status)
                return {
                    "ok": True,
                    "triggered": False,
                    "reason": "visual_shift_not_worthy",
                    "decision_gate": gate_status,
                    "signature": sig,
                }

            cooldown_min = normalize_scene_auto_cooldown(
                self.service.config.get("scene_auto_generate_cooldown_minutes", 30)
            )
            daily_limit = normalize_scene_auto_daily_limit(
                self.service.config.get("scene_auto_generate_daily_limit", 8)
            )
            eff_now = float(now_ts if now_ts is not None else self._clock_fn())
            allowed, reserve_reason, auto_status, reservation = await asyncio.to_thread(
                self.service.storage.try_reserve_scene_auto_art,
                rid,
                signature=sig,
                cooldown_minutes=cooldown_min,
                daily_limit=daily_limit,
                now_ts=eff_now,
            )
            if not allowed:
                await _note_outcome(False, reserve_reason, gate=gate_status)
                return {
                    "ok": True,
                    "triggered": False,
                    "reason": reserve_reason,
                    "signature": sig,
                    "status": auto_status,
                }

            async def _auto_generate_coro() -> dict[str, Any]:
                res = await self.generate_scene_art(
                    role_id=rid,
                    place_id=target_place.place_id,
                    selected_place=False,
                    arrival_log_id=arrival_log_id,
                    save_to_companion_album=reason != "autonomous_photo_pin_only",
                    force=False,
                    pin_to_place=True,
                    aspect_ratio=aspect_ratio,
                    scope_kind="private",
                    trigger_source=f"auto:{reason}",
                )
                if isinstance(res, Mapping):
                    skipped = res.get("cached") or res.get("code") == "image_backend_unavailable" or (
                        res.get("submitted") is False and res.get("may_be_billed") is False
                    )
                    await asyncio.to_thread(
                        self.service.storage.settle_photo, "scene", rid, reservation, submitted=not skipped,
                    )
                return res

            submit_res = await self.submit_art_job(
                kind="scene_art",
                role_id=rid,
                world_id=world.world_id,
                place_id=target_place.place_id,
                target="scene",
                message="后台自动绘制此刻场景插画中…",
                wait_for_completion=False,
                coro_factory=_auto_generate_coro,
            )
            if submit_res.get("deduplicated"):
                await asyncio.to_thread(
                    self.service.storage.rollback_scene_auto_art_reservation, rid, reservation
                )
                return {
                    "ok": True,
                    "triggered": False,
                    "deduplicated": True,
                    "reason": "in_flight",
                    "job_id": submit_res.get("job_id", ""),
                    "job": submit_res.get("job"),
                    "signature": sig,
                }
            await _note_outcome(True, str(reason or "scene_opened"), gate=gate_status)
            return {
                "ok": True,
                "triggered": True,
                "accepted": True,
                "async": True,
                "reason": str(reason or "scene_opened"),
                "signature": sig,
                "job_id": submit_res.get("job_id", ""),
                "job": submit_res.get("job"),
                "status": auto_status,
            }
        finally:
            self._auto_scene_art_pending_roles.discard(pending_role)

    async def maybe_trigger_smart_scene_art(
        self,
        *,
        role_id: str | None = None,
        reason: str = "weather_shift",
        snapshot: SceneSnapshot | None = None,
        scope: str = "private",
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Smart low-frequency wake-up for ``scene_auto_art`` on weather/mood/arc transitions."""
        allowed_reasons = ("weather_shift", "mood_shift", "story_arc_transition", "scene_opened")
        eff_reason = reason if reason in allowed_reasons else "weather_shift"
        return await self.maybe_auto_generate_scene_art(
            role_id=role_id,
            snapshot=snapshot,
            reason=eff_reason,
            scope=scope,
            now_ts=now_ts,
        )

    def _job_role_key(self, role_id: str | None) -> str:
        role = self.service.resolve_canonical_role_id(role_id)
        owner = self.service.private_owner(role)
        if not owner:
            raise ValueError("当前窗口身份不可用。")
        return f"{owner}:{role}"

    async def submit_art_job(
        self,
        *,
        kind: str,
        coro_factory: Callable[[], Any],
        role_id: str = "",
        world_id: str = "",
        place_id: str = "",
        space_id: str = "",
        target: str = "",
        message: str = "后台绘制中…",
        wait_for_completion: bool = False,
    ) -> dict[str, Any]:
        """Run AI art generation in a detached background task that survives client disconnects."""
        role_id = self.service.resolve_canonical_role_id(role_id)
        role_key = self._job_role_key(role_id)
        dedup_key = f"{role_key}|{kind}|{world_id}|{place_id}|{space_id}|{target}"
        existing_job_id = self._art_job_keys.get(dedup_key)
        if not existing_job_id and kind == "scene_art":
            # Enforce strict single in-flight scene_art job per role (never 2 at once!)
            existing_job_id = self._inflight_scene_art_by_role.get(role_key)
        if existing_job_id and existing_job_id in self._art_job_tasks:
            existing_task = self._art_job_tasks[existing_job_id]
            if not existing_task.done():
                if wait_for_completion:
                    res = await asyncio.shield(existing_task)
                    return {**res, "job_id": existing_job_id}
                existing_rec = (
                    await asyncio.to_thread(self.get_art_job, existing_job_id, role_id=role_id)
                ) or {"job_id": existing_job_id, "status": "running"}
                return {
                    "ok": True,
                    "accepted": True,
                    "async": True,
                    "deduplicated": True,
                    "job_id": existing_job_id,
                    "job": existing_rec,
                    "message": "已有同场景绘制任务正在后台运行，完成后将自动展示。",
                }

        job_id = f"artjob_{uuid4().hex[:14]}"
        now = utc_now_iso()
        initial = await asyncio.to_thread(
            self.service.storage.upsert_art_job,
            {
                "job_id": job_id,
                "kind": kind,
                "status": "running",
                "role_id": role_id,
                "world_id": world_id,
                "place_id": place_id,
                "space_id": space_id,
                "target": target,
                "message": message,
                "result": {},
                "error": "",
                "created_at": now,
                "updated_at": now,
                "completed_at": "",
            },
        )
        self.service._schedule_broadcast("art_job_update", {"job": initial})

        async def _runner() -> dict[str, Any]:
            try:
                res = await coro_factory()
                ok = bool(isinstance(res, Mapping) and res.get("ok", True))
                done_at = utc_now_iso()
                compact_res = self._compact_job_result(res) if isinstance(res, Mapping) else {}
                rec = await asyncio.to_thread(
                    self.service.storage.upsert_art_job,
                    {
                        **initial,
                        "status": "completed" if ok else "failed",
                        "message": str((res or {}).get("message") or ("绘制完成" if ok else "绘制失败")),
                        "result": compact_res,
                        "error": "" if ok else str((res or {}).get("message") or "生图服务暂不可用"),
                        "updated_at": done_at,
                        "completed_at": done_at,
                    },
                )
                self.service._schedule_broadcast("art_job_update", {"job": rec})
                if isinstance(res, Mapping):
                    return {**dict(res), "job_id": job_id, "job_status": rec["status"]}
                return {"ok": ok, "job_id": job_id, "job_status": rec["status"]}
            except Exception as exc:
                fail_at = utc_now_iso()
                diagnostics.logger.warning("Map art job failed: %s", type(exc).__name__)
                rec = await asyncio.to_thread(
                    self.service.storage.upsert_art_job,
                    {
                        **initial,
                        "status": "failed",
                        "message": "绘制暂时未完成，请查看任务状态。",
                        "result": {},
                        "error": type(exc).__name__,
                        "updated_at": fail_at,
                        "completed_at": fail_at,
                    },
                )
                self.service._schedule_broadcast("art_job_update", {"job": rec})
                raise
            finally:
                self._art_job_tasks.pop(job_id, None)
                if self._art_job_keys.get(dedup_key) == job_id:
                    self._art_job_keys.pop(dedup_key, None)
                if kind == "scene_art" and self._inflight_scene_art_by_role.get(role_key) == job_id:
                    self._inflight_scene_art_by_role.pop(role_key, None)

        task: asyncio.Task[Any] = asyncio.create_task(_runner(), name=f"map_art_{job_id}")
        self._art_job_tasks[job_id] = task
        self._art_job_keys[dedup_key] = job_id
        if kind == "scene_art":
            self._inflight_scene_art_by_role[role_key] = job_id

        if wait_for_completion:
            return await asyncio.shield(task)

        def _consume_detached_exc(done_task: asyncio.Task[Any]) -> None:
            if done_task.cancelled():
                return
            try:
                exc = done_task.exception()
                if exc is not None:
                    diagnostics.logger.debug("Detached art job %s ended with recorded error: %s", job_id, type(exc).__name__)
            except Exception:
                pass

        task.add_done_callback(_consume_detached_exc)

        return {
            "ok": True,
            "accepted": True,
            "async": True,
            "job_id": job_id,
            "job": initial,
            "message": "已转入后台绘制，切换插件或刷新页面也不会丢失结果。",
        }

    async def shutdown_art_jobs(self) -> None:
        tasks = list(self._art_job_tasks.values())
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._art_job_tasks.clear()
        self._art_job_keys.clear()
        self._inflight_scene_art_by_role.clear()
        self._auto_scene_art_pending_roles.clear()
