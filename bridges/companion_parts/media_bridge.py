"""Photo generation auto-pin, foreign artifact backfill, media delivery, and external album registration mixin."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import diagnostics
from ..approved_artifacts import _IMAGE_LIMIT as _APPROVED_ARTIFACT_MAX_BYTES
from .helpers import (
    EXTERNAL_PROACTIVE_SCHEMA,
    PLUGIN_ID,
    _ALBUM_DEDUP_MAX_ENTRIES,
    _ALBUM_DEDUP_SETTING_KEY,
    ApprovedArtifacts,
    ArtifactError,
    ExtensionWindow,
    MapCompanionService,
    MediaTarget,
    _resolve_companion_api_dynamic,
    _truncate_chars,
    format_photo_pin_caption,
    get_local_time_info,
    probe_callable,
    resolve_photo_pin_coords,
    settle_awaitable,
    utc_now_iso,
)


class MediaBridgeMixin:
    """Photo auto-pinning, artifact backfill, active/proactive photo delivery, and external album sync."""

    # ------------------------------------------ Callback (E): Photo Generated
    @staticmethod
    def _extract_imgart_id(thumb_ref: str, artifact_id: str) -> str:
        aid = str(artifact_id or "").strip()
        if aid and not aid.startswith(("local:", "scene_art:", "companion_sha256:", "unresolvable:")):
            return aid
        m = re.search(r"/artifacts/([A-Za-z0-9_.-]+?)(?:\.(?:webp|png|jpe?g))?(?:\?|$)", str(thumb_ref or ""))
        if m:
            return m.group(1)
        return ""

    @staticmethod
    def _looks_like_image_bytes(raw: bytes) -> bool:
        if not raw or len(raw) < 12:
            return False
        return (
            raw.startswith(b"\x89PNG\r\n\x1a\n")
            or raw.startswith(b"\xff\xd8\xff")
            or (raw.startswith(b"RIFF") and b"WEBP" in raw[:16])
            or raw.startswith((b"GIF87a", b"GIF89a"))
        )

    def _resolve_foreign_artifact_bytes(
        self,
        *,
        artifact_id: str = "",
        thumb_ref: str = "",
        event: Mapping[str, Any] | None = None,
        confirmed_moment: bool = False,
    ) -> bytes | None:
        """An artifact identifier or file path cannot independently grant media access."""
        ev = event if isinstance(event, Mapping) else {}
        api = self._available_api()
        if isinstance(api, ExtensionWindow) and not confirmed_moment:
            aid = self._extract_imgart_id(thumb_ref, artifact_id)
            if not aid:
                return None
            try:
                return ApprovedArtifacts(api, ev.get("role_id") or "", ev.get("user_id") or "").read(aid)
            except ArtifactError:
                return None
        if isinstance(self._host_api, ExtensionWindow) and not api:
            return None
        raw_direct = ev.get("image_bytes") or ev.get("bytes") or ev.get("content")
        if (
            isinstance(raw_direct, (bytes, bytearray, memoryview))
            and len(raw_direct) <= 8 * 1024 * 1024
            and self._looks_like_image_bytes(bytes(raw_direct))
        ):
            return bytes(raw_direct)

        b64_val = str(
            ev.get("media_base64")
            or ev.get("image_base64")
            or ev.get("base64")
            or ev.get("data_url")
            or ""
        ).strip()
        if b64_val and len(b64_val) <= 12 * 1024 * 1024:
            try:
                if b64_val.startswith("data:") and "," in b64_val:
                    b64_val = b64_val.split(",", 1)[1]
                decoded = base64.b64decode(b64_val, validate=True)
                if self._looks_like_image_bytes(decoded):
                    return decoded
            except Exception:
                pass

        return None

    def _backfill_foreign_photo_pins(self) -> dict[str, int]:
        """Upgrade proven legacy references for the selected window, never scan another plugin's storage."""
        stats = {"repaired": 0, "marked_unresolvable": 0}
        bridge = self._scene_art_bridge
        if bridge is None:
            return stats
        try:
            session = ApprovedArtifacts(self._available_api())
            rid = session.grant["map_role_id"]
            target = MediaTarget.resolve(self.service, rid)
            pins = self.service.storage.list_photo_pins(target.world_id, role_id=rid, owned=True, limit=200)
            for pin in pins:
                if pin.thumb_ref.startswith("./api/photos/image/"):
                    continue
                aid = self._extract_imgart_id(pin.thumb_ref, pin.artifact_id.removeprefix("unresolvable:"))
                if not aid:
                    continue
                try:
                    data = session.read(aid)
                except ArtifactError as exc:
                    if exc.reason != "artifact_not_found":
                        raise
                    if not pin.artifact_id.startswith("unresolvable:"):
                        session.check()
                        self.service.storage.add_photo_pin(replace(pin, thumb_ref="", artifact_id=f"unresolvable:{aid}"))
                        stats["marked_unresolvable"] += 1
                    continue
                key = f"ph_{uuid4().hex[:14]}"
                session.check()
                _, _, etag = bridge._write_image_by_key(
                    bridge.photo_pins_dir,
                    key,
                    data,
                    media_target=target,
                    pin_id=pin.pin_id,
                    meta={"source": "companion_backfill", "place_id": pin.place_id},
                    max_bytes=_APPROVED_ARTIFACT_MAX_BYTES,
                )
                with self.service.storage.transaction():
                    latest = self.service.storage.list_photo_pins(
                        target.world_id,
                        role_id=rid,
                        owned=True,
                        pin_id=pin.pin_id,
                        limit=1,
                    )
                    if latest != [pin]:
                        continue
                    self.service.storage.add_photo_pin(
                        replace(
                            pin,
                            thumb_ref=target.link(f"./api/photos/image/{key}", etag),
                            artifact_id=f"local:{key}",
                        )
                    )
                    stats["repaired"] += 1
        except (ArtifactError, OSError, ValueError) as exc:
            diagnostics.logger.debug("Photo migration skipped: %s", type(exc).__name__)
        return stats

    def on_photo_generated(
        self,
        event: Mapping[str, Any] | None = None,
        *,
        _confirmed_moment: bool = False,
    ) -> dict[str, Any] | None:
        """Auto-pin generated photos onto the real place or en-route coordinates with accurate factual captions."""
        if not self._is_enabled_fn() or not event:
            return None
        ev = dict(event)
        scope_kind, role_id = self._extract_scope_and_role(ev)
        user_id = str(ev.get("user_id") or "").strip()
        current = self._available_api()
        grant = None
        if isinstance(self._host_api, ExtensionWindow):
            grant = current.callback_target(ev, "artifacts.read") if current else None
            if not grant or scope_kind != "private":
                return {"pinned": False, "reason": "capability_denied"}
            primary = current.target()
            role_id = primary["map_role_id"] if primary.get("window_id") == grant["window_id"] else grant["map_role_id"]
        rid, world, presence, place = self.service.resolve_active_context(role_id=role_id)
        if ev.get("world_id") and ev["world_id"] != world.world_id:
            return {"pinned": False, "reason": "target_changed"}
        if ev.get("origin") in ("received", "attachment") or ev.get("status") in ("failed", "deleted", "pending"):
            return {"pinned": False, "reason": "not_generated"}
        visibility = "private_pair" if scope_kind == "private" else "public"

        explicit_place_id = str(ev.get("place_id") or "").strip()
        target_place = (
            self.service.storage.get_place(world.world_id, explicit_place_id)
            if explicit_place_id
            else place
        )
        if target_place is None:
            return {"pinned": False, "reason": "target_changed"}
        target_place_id = target_place.place_id

        pin_lat, pin_lng, is_en_route = resolve_photo_pin_coords(
            presence=presence,
            target_place=target_place,
            explicit_place_id=explicit_place_id,
            explicit_lat=ev.get("lat"),
            explicit_lng=ev.get("lng"),
        )

        raw_caption = str(ev.get("caption") or "").strip()
        if raw_caption:
            caption = raw_caption[:160]
        else:
            eff_tz = self.service._resolve_role_display_timezone(target_place)
            time_info = get_local_time_info(eff_tz)
            hhmm = time_info["local_dt"].strftime("%H:%M")
            weather_cond = ""
            try:
                if is_en_route and pin_lat is not None and pin_lng is not None:
                    w = self.service.weather_service.get_weather_sync(
                        lat=pin_lat,
                        lng=pin_lng,
                        tz_name=eff_tz,
                        city=target_place.city,
                        world_mode=world.mode,
                        cache_key=self.service._weather_cache_key(world, target_place, eff_tz),
                    )
                else:
                    w = self.service._resolve_place_weather_sync(
                        world=world,
                        place=target_place,
                        eff_tz=eff_tz,
                    )
                weather_cond = str(getattr(w, "condition", "") or "").strip()
            except Exception:
                weather_cond = ""
            room_name = ""
            if not is_en_route and presence.room_id and target_place.place_id == presence.current_place_id:
                indoor = self.service._resolve_indoor_for_place(world.world_id, target_place)
                rm = indoor.find_room(presence.room_id) if indoor is not None else None
                room_name = rm.name if rm is not None else ""
            caption = format_photo_pin_caption(
                place_name=target_place.name,
                room_name=room_name,
                local_time_hhmm=hhmm,
                weather_condition=weather_cond,
                presence_state=presence.state,
                transit=presence.transit if isinstance(presence.transit, Mapping) else None,
                explicit_place_override=bool(explicit_place_id),
            )

        taken_at = str(ev.get("taken_at") or utc_now_iso())
        raw_thumb = str(ev.get("thumb_ref") or "").strip()
        raw_aid = str(ev.get("artifact_id") or "").strip()
        transit_info = presence.transit if (is_en_route and isinstance(presence.transit, Mapping)) else {}
        extra_pin_meta = {
            "lat": pin_lat,
            "lng": pin_lng,
            "en_route": is_en_route,
            "to_place_name": str(transit_info.get("to_place_name") or ""),
            "transit_mode": str(transit_info.get("mode") or ""),
        }

        # Resolve & persist local image bytes whenever thumb_ref is a foreign /artifacts/* path,
        # raw bytes/base64/path exist, or thumb_ref is missing while an artifact_id is present.
        has_inline_media = any(
            ev.get(k)
            for k in (
                "image_bytes",
                "bytes",
                "content",
                "media_base64",
                "image_base64",
                "base64",
                "data_url",
                "file_path",
                "image_path",
            )
        )
        needs_local_copy = (
            raw_thumb.startswith("/artifacts/")
            or (raw_aid.startswith("imgart_") and not raw_thumb.startswith("./api/photos/image/"))
            or (not raw_thumb and bool(raw_aid))
            or has_inline_media
        )
        if needs_local_copy:
            resolved_bytes = self._resolve_foreign_artifact_bytes(
                artifact_id=raw_aid,
                thumb_ref=raw_thumb,
                event=ev,
                confirmed_moment=_confirmed_moment,
            )
            if grant and not current.current(grant):
                return {"pinned": False, "reason": "authorization_changed"}
            if resolved_bytes:
                sha256_hex = hashlib.sha256(resolved_bytes).hexdigest()
                bridge = self._scene_art_bridge
                if bridge is not None and callable(getattr(bridge, "_create_photo_pin_from_bytes", None)):
                    create_kwargs: dict[str, Any] = {
                        "raw": resolved_bytes,
                        "role_id": rid,
                        "media_target": MediaTarget.resolve(self.service, rid, world.world_id),
                        "artifact_id": raw_aid,
                        "place_id": target_place_id,
                        "caption": caption,
                        "source_tag": "companion_photo_generated",
                        "taken_at": taken_at,
                        "visibility": visibility,
                        "lat": pin_lat,
                        "lng": pin_lng,
                        "en_route": is_en_route,
                        "sha256": sha256_hex,
                        "to_place_name": extra_pin_meta["to_place_name"],
                        "transit_mode": extra_pin_meta["transit_mode"],
                    }
                    create_pc = probe_callable(bridge, "_create_photo_pin_from_bytes")
                    if user_id and create_pc is not None and create_pc.accepts("user_id"):
                        create_kwargs["user_id"] = user_id
                    if create_pc is not None and create_pc.accepts("max_bytes"):
                        create_kwargs["max_bytes"] = _APPROVED_ARTIFACT_MAX_BYTES
                    pin_dict = bridge._create_photo_pin_from_bytes(**create_kwargs)
                    return {
                        "pinned": True,
                        "pin_id": pin_dict["pin_id"],
                        "place_id": pin_dict["place_id"],
                        "caption": pin_dict.get("caption", caption),
                        "lat": pin_dict.get("lat", pin_lat),
                        "lng": pin_dict.get("lng", pin_lng),
                        "en_route": bool(pin_dict.get("en_route", is_en_route)),
                        "thumb_ref": pin_dict.get("thumb_ref", ""),
                        "copied_local": True,
                    }
                return {"pinned": False, "reason": "local_storage_unavailable"}
            # Unresolvable foreign /artifacts/* path -> never persist a guaranteed-404 thumb_ref!
            if raw_thumb.startswith("/artifacts/"):
                return {
                    "pinned": False,
                    "reason": "foreign_artifact_unresolvable",
                    "place_id": target_place_id,
                }
            if not raw_thumb:
                return {
                    "pinned": False,
                    "reason": "no_resolvable_media",
                    "place_id": target_place_id,
                }

        if not raw_thumb.startswith("./api/photos/image/") or grant:
            return {
                "pinned": False,
                "reason": "no_resolvable_media",
                "place_id": target_place_id,
            }

        fallback_pin_payload: dict[str, Any] = {
            "role_id": role_id,
            "place_id": target_place_id,
            "caption": caption,
            "thumb_ref": raw_thumb,
            "artifact_id": raw_aid,
            "taken_at": taken_at,
            "visibility": visibility,
            **extra_pin_meta,
        }
        if user_id:
            fallback_pin_payload["user_id"] = user_id
        res = self.service.pin_photo(fallback_pin_payload)
        pin = res["pin"]
        return {
            "pinned": True,
            "pin_id": pin["pin_id"],
            "place_id": pin["place_id"],
            "caption": pin.get("caption", caption),
            "lat": pin.get("lat", pin_lat),
            "lng": pin.get("lng", pin_lng),
            "en_route": bool(pin.get("en_route", is_en_route)),
            "thumb_ref": pin.get("thumb_ref", ""),
        }

    # ---------------- Active-Chat & Proactive Autonomous Photo Delivery Bridges (CEP v1 Primitive #2)
    async def deliver_world_photo_to_user(
        self,
        payload: Mapping[str, Any],
        *,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Route active-chat ``map_room_studio(action="generate_scene_art", send_to_user=True)`` through ``private_companion``'s delivery & review gate.

        Prefers CEP v1 minimal primitive ``submit_extension_media_moment(payload, mode="active_chat")``
        and falls back cleanly to legacy ``deliver_world_photo_to_user``.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"delivered": False, "blocked": False, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        if api is None:
            return {"delivered": False, "blocked": False, "reason": "companion_absent"}

        eff_uid, eff_rid = self._resolve_bound_identity(
            api,
            user_id=str(payload.get("user_id") or ""),
            role_id=str(payload.get("role_id") or ""),
        )
        req = dict(payload)
        if eff_uid and not req.get("user_id"):
            req["user_id"] = eff_uid
        if eff_rid and not req.get("role_id"):
            req["role_id"] = eff_rid
        req.setdefault("source_plugin", PLUGIN_ID)

        # Priority 1: CEP v1 minimal primitive #2 — submit_extension_media_moment(payload, mode="active_chat")
        prim = probe_callable(api, "submit_extension_media_moment")
        if prim is not None and prim.can_call_with_payload(req, mode="active_chat", user_id=eff_uid, role_id=eff_rid):
            try:
                res = await settle_awaitable(
                    prim.call_with_payload(req, mode="active_chat", user_id=eff_uid, role_id=eff_rid),
                    timeout=20.0,
                )
                if isinstance(res, Mapping):
                    out = dict(res)
                    is_blocked = bool(out.get("blocked") or out.get("review_blocked"))
                    if "delivered" in out:
                        is_delivered = bool(out.get("delivered"))
                    elif "sent" in out:
                        is_delivered = bool(out.get("sent"))
                    elif is_blocked:
                        is_delivered = False
                    elif str(out.get("mode") or "").strip().lower() == "active_chat" and bool(out.get("ok")):
                        is_delivered = True
                    elif "queued" in out:
                        is_delivered = bool(out.get("queued"))
                    else:
                        is_delivered = bool(out.get("ok"))
                    out["delivered"] = is_delivered
                    out.setdefault("blocked", is_blocked)
                    return out
                return {"delivered": bool(res), "blocked": False, "reason": "ok" if res else "not_delivered"}
            except Exception as exc:
                diagnostics.logger.debug("submit_extension_media_moment(active_chat) bridge call failed: %s", type(exc).__name__)
                return {"delivered": False, "blocked": False, "reason": f"error:{exc}"}

        # Legacy fallback: deliver_world_photo_to_user
        deliver = probe_callable(api, "deliver_world_photo_to_user")
        if deliver is None:
            return {"delivered": False, "blocked": False, "reason": "api_method_absent"}
        if not deliver.can_call_with_payload(req):
            return {"delivered": False, "blocked": False, "reason": "api_signature_incompatible"}

        try:
            res = await settle_awaitable(deliver.call_with_payload(req), timeout=20.0)
            if isinstance(res, Mapping):
                out = dict(res)
                if "delivered" in out:
                    is_delivered = bool(out.get("delivered"))
                elif "sent" in out:
                    is_delivered = bool(out.get("sent"))
                elif "queued" in out:
                    is_delivered = bool(out.get("queued"))
                else:
                    is_delivered = bool(out.get("ok"))
                out["delivered"] = is_delivered
                out.setdefault("blocked", bool(out.get("blocked") or out.get("review_blocked")))
                return out
            return {"delivered": bool(res), "blocked": False, "reason": "ok" if res else "not_delivered"}
        except Exception as exc:
            diagnostics.logger.debug("deliver_world_photo_to_user bridge call failed: %s", type(exc).__name__)
            return {"delivered": False, "blocked": False, "reason": f"error:{exc}"}

    async def submit_autonomous_photo_moment(
        self,
        payload: Mapping[str, Any],
        *,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Submit structured factual arrival context to ``private_companion``'s proactive pipeline.

        Priority 0: CEP v2 ``submit_proactive_signal`` (``companion.external-proactive.v1``).
        Priority 1: CEP v1 ``submit_extension_media_moment(payload, mode="proactive")``.
        Legacy fallback: ``submit_autonomous_photo_moment``.
        Never falsely claims ``submitted=True`` when the host returns ``queued=False`` / ``delivered=False``.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"submitted": False, "fallback_pin_only": True, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        if api is None:
            return {"submitted": False, "fallback_pin_only": True, "reason": "companion_absent"}

        eff_uid, eff_rid = self._resolve_bound_identity(
            api,
            user_id=str(payload.get("user_id") or ""),
            role_id=str(payload.get("role_id") or ""),
        )
        req = dict(payload)
        if eff_uid and not req.get("user_id"):
            req["user_id"] = eff_uid
        if eff_rid and not req.get("role_id"):
            req["role_id"] = eff_rid
        req.setdefault("source_plugin", PLUGIN_ID)

        def _normalize_proactive_response(raw_res: Any) -> dict[str, Any]:
            if isinstance(raw_res, Mapping):
                out = dict(raw_res)
                explicit_keys = [k for k in ("submitted", "accepted", "queued", "delivered") if k in out]
                if explicit_keys:
                    accepted = any(bool(out.get(k)) for k in explicit_keys)
                else:
                    accepted = bool(out.get("ok"))
                out["submitted"] = accepted
                out["fallback_pin_only"] = (not accepted) or bool(out.get("fallback_pin_only", False))
                return out
            return {"submitted": bool(raw_res), "fallback_pin_only": not bool(raw_res), "reason": "ok" if raw_res else "rejected"}

        # Priority 0: CEP v2 companion.external-proactive.v1 — submit_proactive_signal
        pro_sig = probe_callable(api, "submit_proactive_signal")
        if pro_sig is not None:
            grant = None
            if isinstance(api, ExtensionWindow):
                grant = await asyncio.to_thread(self._window_target, user_id=eff_uid, role_id=eff_rid)
                if not grant or "proactive.signal" not in grant.get("capabilities", ()):
                    return {"submitted": False, "fallback_pin_only": True, "reason": "capability_denied"}
                eff_uid, eff_rid = grant["user_id"], grant["role_id"]
            place_name = str(req.get("place_name") or req.get("place_id") or "新地点").strip()
            summary = _truncate_chars(
                str(req.get("caption") or req.get("summary") or f"刚抵达{place_name}并拍下留影"),
                240,
            )
            sig_id = str(req.get("signal_id") or req.get("candidate_id") or req.get("pin_id") or f"map_photo_{uuid4().hex[:10]}")
            idem_key = str(req.get("idempotency_key") or f"map_proactive:{sig_id}")
            facts_payload = {
                "schema": EXTERNAL_PROACTIVE_SCHEMA,
                "place_id": str(req.get("place_id") or ""),
                "place_name": place_name,
                "city": str(req.get("city") or ""),
                "weather": str(req.get("weather_label") or req.get("weather") or ""),
                "pin_id": str(req.get("pin_id") or ""),
                "event_type": str(req.get("event_type") or ""),
            }
            if isinstance(req.get("facts"), Mapping):
                facts_payload.update({str(k): v for k, v in req["facts"].items()})
            offered_sig: dict[str, Any] = {
                "user_id": eff_uid,
                "role_id": eff_rid,
                "source_plugin": PLUGIN_ID,
                "purpose": str(req.get("purpose") or "map_arrival_photo"),
                "summary": summary,
                "facts": facts_payload,
                "urgency": str(req.get("urgency") or "ambient"),
                "media_ref": str(req.get("image_path") or req.get("thumb_ref") or req.get("art_key") or ""),
                "ttl_seconds": max(300, min(14400, int(req.get("ttl_seconds") or 1800))),
                "idempotency_key": idem_key,
                **({"authorization_version": grant["authorization_version"]} if grant else {}),
            }
            sig_kwargs = pro_sig.filter_kwargs(offered_sig)
            if not pro_sig.missing_required(1, sig_kwargs):
                try:
                    res = await settle_awaitable(pro_sig.call(sig_id, **sig_kwargs), timeout=15.0)
                    normalized = _normalize_proactive_response(res)
                    normalized["idempotency_key"] = idem_key
                    normalized["signal_id"] = sig_id
                    return normalized
                except Exception as exc:
                    diagnostics.logger.debug("CEP v2 submit_proactive_signal failed: %s", type(exc).__name__)
                    return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

        # Priority 1: CEP v1 minimal primitive #2 — submit_extension_media_moment(payload, mode="proactive")
        prim = probe_callable(api, "submit_extension_media_moment")
        if prim is not None and prim.can_call_with_payload(req, mode="proactive", user_id=eff_uid, role_id=eff_rid):
            try:
                res = await settle_awaitable(
                    prim.call_with_payload(req, mode="proactive", user_id=eff_uid, role_id=eff_rid),
                    timeout=15.0,
                )
                return _normalize_proactive_response(res)
            except Exception as exc:
                diagnostics.logger.debug("submit_extension_media_moment(proactive) bridge call failed: %s", type(exc).__name__)
                return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

        # Legacy fallback: submit_autonomous_photo_moment
        submit = probe_callable(api, "submit_autonomous_photo_moment")
        if submit is None:
            return {"submitted": False, "fallback_pin_only": True, "reason": "api_method_absent"}
        if not submit.can_call_with_payload(req):
            return {"submitted": False, "fallback_pin_only": True, "reason": "api_signature_incompatible"}

        try:
            res = await settle_awaitable(submit.call_with_payload(req), timeout=15.0)
            return _normalize_proactive_response(res)
        except Exception as exc:
            diagnostics.logger.debug("submit_autonomous_photo_moment bridge call failed: %s", type(exc).__name__)
            return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

    async def dispatch_proactive_candidate_async(
        self,
        cand: Any,
        *,
        world_id: str = "",
        role_id: str = "",
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Submit a stored ``ProactiveCandidate`` via CEP v2 ``submit_proactive_signal`` with ``idempotency_key``.

        Marks ``consumed=1`` in SQLite STRICTLY AFTER confirmed host acceptance!
        """
        cid = str(getattr(cand, "candidate_id", "") or (cand.get("candidate_id") if isinstance(cand, Mapping) else "")).strip()
        if not cid:
            return {"submitted": False, "consumed": False, "reason": "missing_candidate_id"}
        eff_rid = str(
            role_id
            or getattr(cand, "role_id", "")
            or (cand.get("role_id") if isinstance(cand, Mapping) else "")
            or self.service._primary_role_id()
        ).strip()
        title = str(getattr(cand, "title", "") or (cand.get("title") if isinstance(cand, Mapping) else "")).strip()
        detail = str(getattr(cand, "detail", "") or (cand.get("detail") if isinstance(cand, Mapping) else "")).strip()
        ev_type = str(getattr(cand, "event_type", "") or (cand.get("event_type") if isinstance(cand, Mapping) else "journey")).strip()
        place_id = str(getattr(cand, "place_id", "") or (cand.get("place_id") if isinstance(cand, Mapping) else "")).strip()
        summary = " · ".join(part for part in (title, detail) if part)[:240]
        idem_key = f"map_proactive:{cid}"

        res = await self.submit_autonomous_photo_moment(
            {
                "role_id": eff_rid,
                "signal_id": cid,
                "candidate_id": cid,
                "idempotency_key": idem_key,
                "purpose": f"map_{ev_type}",
                "event_type": ev_type,
                "place_id": place_id,
                "place_name": title or place_id or "旅途节点",
                "summary": summary,
                "urgency": "ambient",
                "facts": {
                    "candidate_id": cid,
                    "world_id": str(world_id or ""),
                    "event_type": ev_type,
                    "place_id": place_id,
                },
            },
            host_api=host_api,
        )
        submitted = bool(isinstance(res, Mapping) and res.get("submitted") is True)
        consumed_count = 0
        if submitted:
            consumed_count = await asyncio.to_thread(
                self.service.storage.mark_proactive_candidates_consumed,
                [cid],
                role_id=eff_rid,
            )
        return {
            **dict(res if isinstance(res, Mapping) else {}),
            "candidate_id": cid,
            "idempotency_key": idem_key,
            "submitted": submitted,
            "consumed": bool(consumed_count > 0),
        }

    async def drain_pending_proactive_candidates_async(
        self,
        role_id: str = "",
        *,
        limit: int = 5,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Best-effort drain of unconsumed proactive candidates via CEP v2 ``submit_proactive_signal``."""
        eff_rid = self.service.resolve_canonical_role_id(role_id or None)
        pending = await asyncio.to_thread(
            self.service.storage.poll_proactive_candidates,
            eff_rid,
            limit=limit,
            mark_consumed=False,
        )
        submitted = 0
        consumed = 0
        for item in pending:
            r = await self.dispatch_proactive_candidate_async(item, role_id=eff_rid, host_api=host_api)
            if r.get("submitted"):
                submitted += 1
            if r.get("consumed"):
                consumed += 1
        return {"checked": len(pending), "submitted": submitted, "consumed": consumed}

    # ---------------------- Best-Effort External Album Registration (v2.4.2+)
    async def record_external_album_image(
        self,
        *,
        image_path: str | Path,
        content: bytes | None = None,
        cache_key: str = "",
        user_id: str = "",
        role_id: str = "",
        prompt: str = "",
        caption: str = "",
        source_label: str = "",
        model: str = "",
        size: str = "",
        created_at: str | None = None,
        scope_kind: str = "private",
        tool_name: str = "map_companion.scene_artwork",
        source_plugin: str = PLUGIN_ID,
        allow_replace_cache_key: bool = False,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Register a generated scene artwork into ``private_companion``'s 「产出图库」.

        - Zero hard import (discovers ``UnifiedCompanionExtensionAPI`` dynamically)
        - Strictly private scope only (refuses ``scope_kind != "private"``)
        - Deduplicated by ``cache_key`` and content SHA-256 (persisted in SQLite)
        - 100% crash-free fallback when ``private_companion`` is absent or older
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"recorded": False, "skipped": True, "reason": "bridge_disabled"}
        if str(scope_kind or "private").strip().lower() != "private":
            return {"recorded": False, "skipped": True, "reason": "non_private_scope"}

        resolved_user_id = str(user_id or "").strip()
        if not resolved_user_id:
            try:
                snap = await asyncio.to_thread(self.get_companion_snapshot)
                resolved_user_id = str(snap.get("user_id") or "").strip()
            except Exception:
                resolved_user_id = ""

        api = self._available_api(host_api)
        return await invoke_external_album_image_registration(
            service=self.service,
            host_api=api,
            plugin=self._plugin or self,
            image_path=image_path,
            content=content,
            cache_key=cache_key,
            user_id=resolved_user_id,
            role_id=role_id,
            prompt=prompt,
            caption=caption,
            source_label=source_label,
            model=model,
            size=size,
            created_at=created_at,
            scope_kind=scope_kind,
            tool_name=tool_name,
            source_plugin=source_plugin,
            allow_replace_cache_key=allow_replace_cache_key,
        )


async def invoke_external_album_image_registration(
    *,
    service: MapCompanionService,
    host_api: Any | None,
    plugin: object,
    image_path: str | Path,
    content: bytes | None = None,
    cache_key: str = "",
    user_id: str = "",
    role_id: str = "",
    prompt: str = "",
    caption: str = "",
    source_label: str = "",
    model: str = "",
    size: str = "",
    created_at: str | None = None,
    scope_kind: str = "private",
    tool_name: str = "map_companion.scene_artwork",
    source_plugin: str = PLUGIN_ID,
    allow_replace_cache_key: bool = False,
) -> dict[str, Any]:
    """Zero-import, private-only, SHA-256/cache_key-deduped album registration helper."""
    if not bool(service.config.get("enable_companion_bridge", True)):
        return {"recorded": False, "skipped": True, "reason": "bridge_disabled"}
    if str(scope_kind or "private").strip().lower() != "private":
        return {"recorded": False, "skipped": True, "reason": "non_private_scope"}

    api = host_api if host_api is not None else _resolve_companion_api_dynamic()
    if api is None:
        return {"recorded": False, "skipped": True, "reason": "companion_absent"}

    record_pc = probe_callable(api, "record_external_album_image")
    if record_pc is None:
        return {"recorded": False, "skipped": True, "reason": "api_method_absent"}

    path_obj = Path(image_path) if image_path else None
    path_str = str(path_obj) if path_obj is not None else ""
    raw_bytes: bytes | None = bytes(content) if isinstance(content, (bytes, bytearray, memoryview)) else None
    if raw_bytes is None and path_obj is not None:
        def _read_existing_file(target: Path) -> bytes | None:
            try:
                return target.read_bytes() if target.is_file() else None
            except OSError:
                return None

        raw_bytes = await asyncio.to_thread(_read_existing_file, path_obj)

    sha256_hex = hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else ""
    clean_cache_key = str(cache_key or "").strip()[:120]

    # Deduplicate by SHA-256 and/or cache_key persisted in SQLite runtime_settings
    stored = await asyncio.to_thread(service.storage.get_setting, _ALBUM_DEDUP_SETTING_KEY, {})
    dedup_doc = dict(stored) if isinstance(stored, Mapping) else {}
    seen_hashes = [str(h) for h in (dedup_doc.get("hashes") or []) if isinstance(h, str)]
    seen_keys = [str(k) for k in (dedup_doc.get("cache_keys") or []) if isinstance(k, str)]
    if sha256_hex and sha256_hex in seen_hashes:
        return {
            "recorded": False,
            "deduplicated": True,
            "reason": "duplicate_sha256",
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }
    if clean_cache_key and not allow_replace_cache_key and clean_cache_key in seen_keys:
        return {
            "recorded": False,
            "deduplicated": True,
            "reason": "duplicate_cache_key",
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }

    call_kwargs: dict[str, Any] = {
        "plugin": plugin,
        "image_path": path_str,
        "user_id": str(user_id or "").strip(),
        "role_id": str(role_id or "").strip(),
        "prompt": str(prompt or "")[:1800],
        "model": str(model or "")[:120],
        "tool_name": str(tool_name or "map_companion.scene_artwork")[:80],
        "source_plugin": str(source_plugin or PLUGIN_ID)[:80],
    }
    if raw_bytes is not None:
        call_kwargs["content"] = raw_bytes
    if clean_cache_key:
        call_kwargs["cache_key"] = clean_cache_key
    if caption and str(caption).strip():
        call_kwargs["caption"] = str(caption).strip()[:240]
    if source_label and str(source_label).strip():
        call_kwargs["source_label"] = str(source_label).strip()[:80]
    if size:
        call_kwargs["size"] = str(size)[:32]
    if created_at:
        call_kwargs["created_at"] = str(created_at)

    # Priority 1: CEP v1 minimal primitive #1 signature: record_external_album_image(payload, *, user_id="", role_id="")
    album_payload = {k: v for k, v in call_kwargs.items() if k != "plugin"}
    id_kwargs = {
        k: v
        for k, v in (("user_id", call_kwargs["user_id"]), ("role_id", call_kwargs["role_id"]))
        if v
    }
    use_payload_primitive = record_pc.accepts_positional(1) and record_pc.can_call(album_payload, **id_kwargs)
    if not use_payload_primitive:
        filtered_kwargs = record_pc.filter_kwargs(call_kwargs)
        if record_pc.missing_required(0, filtered_kwargs):
            return {"recorded": False, "skipped": True, "reason": "api_signature_incompatible"}
    try:
        raw_res = (
            record_pc.call(album_payload, **id_kwargs)
            if use_payload_primitive
            else record_pc.call(**filtered_kwargs)
        )
        res = await settle_awaitable(raw_res, timeout=15.0)
    except Exception as exc:
        diagnostics.logger.debug("private_companion record_external_album_image best-effort call skipped: %s", type(exc).__name__)
        return {
            "recorded": False,
            "skipped": True,
            "reason": "error",
            "error": str(exc),
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }

    recorded_ok = True
    if isinstance(res, Mapping) and "ok" in res and not bool(res.get("ok")):
        recorded_ok = False
    if isinstance(res, Mapping) and "recorded" in res and not bool(res.get("recorded")) and not bool(res.get("deduplicated")):
        recorded_ok = False

    if recorded_ok:
        if sha256_hex and sha256_hex not in seen_hashes:
            seen_hashes.append(sha256_hex)
        if clean_cache_key:
            if clean_cache_key in seen_keys:
                seen_keys.remove(clean_cache_key)
            seen_keys.append(clean_cache_key)
        await asyncio.to_thread(
            service.storage.save_setting,
            _ALBUM_DEDUP_SETTING_KEY,
            {
                "hashes": seen_hashes[-_ALBUM_DEDUP_MAX_ENTRIES:],
                "cache_keys": seen_keys[-_ALBUM_DEDUP_MAX_ENTRIES:],
            },
        )

    out: dict[str, Any] = {
        "recorded": recorded_ok,
        "deduplicated": bool(isinstance(res, Mapping) and res.get("deduplicated")),
        "sha256": sha256_hex,
        "cache_key": clean_cache_key,
    }
    if isinstance(res, Mapping):
        out["host_result"] = dict(res)
    return out
