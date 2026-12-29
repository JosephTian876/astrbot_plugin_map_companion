"""Scene & media domain: scene art, arrival photo autonomy, photo pins, unified photo wall & travel album.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from .. import diagnostics
from ..config_defaults import (
    normalize_autonomous_photo_cooldown_minutes,
    normalize_autonomous_photo_daily_limit,
)
from ..place_requests import PlaceRequest
from ..photo_autonomy import (
    AutonomousPhotoBudgetLedger,
    build_autonomous_photo_moment_payload,
    enrich_photo_pin_dict,
    evaluate_arrival_photo_policy,
    evaluate_autonomous_photo_moment,
    format_photo_pin_caption,
    load_photo_pin_meta_map,
    resolve_photo_pin_coords,
    clean_photo_metadata,
)
from ..weather_service import get_local_time_info
from ..world_models import PhotoPin, PlaceNode, SceneSnapshot, World, new_id, utc_now_iso
from .common import LEGACY_FAKE_SEED_PHOTO_IDS, _extract_photo_key, _extract_scene_art_cache_key
from .scene_sight import SceneSightMixin
from .role_scope import current_scope, role_scoped


class SceneMediaService(SceneSightMixin):
    """Scene & media domain: scene art, arrival photo autonomy, photo pins, unified photo wall & travel album."""

    def _scene_art_meta(self, snap: SceneSnapshot) -> dict[str, Any] | None:
        if callable(self._scene_art_info_fn):
            try:
                info = self._scene_art_info_fn(snap)
                if isinstance(info, dict):
                    out = dict(info)
                    out["framing"] = self.get_scene_art_framing(
                        cache_key=str(out.get("cache_key") or ""),
                        place_id=snap.place_id,
                    )
                    return out
            except Exception as exc:
                diagnostics.logger.debug("Scene art metadata hook failed: %s", type(exc).__name__)
        return None

    def _scene_art_capabilities(self, snap: SceneSnapshot | None = None) -> dict[str, Any]:
        default_caps: dict[str, Any] = {
            "scene_art_available": False,
            "scene_art_backend_label": "未检测到已启用的生图服务",
            "scene_art_edit_supported": False,
            "scene_art_edit_has_base_art": False,
            "scene_art_edit_ready": False,
            "scene_art_edit_reason": "当前未检测到已启用的生图后端，请先配置陪伴生图或自定义生图接口。",
            "scene_art_edit_providers": [],
            "scene_art_llm_refine_available": False,
            "custom_note_max_length": 500,
            "supported_aspect_ratios": ["16:9", "3:2", "4:3", "1:1", "3:4"],
        }
        if callable(self._scene_art_capabilities_fn):
            try:
                res = self._scene_art_capabilities_fn(snap)
                if isinstance(res, Mapping):
                    return {**default_caps, **dict(res)}
            except Exception as exc:
                diagnostics.logger.debug("Scene art capabilities hook failed: %s", type(exc).__name__)
        return default_caps

    async def _maybe_trigger_auto_scene_art(
        self,
        *,
        role_id: str,
        place_id: str | None = None,
        snapshot: SceneSnapshot | None = None,
        reason: str = "scene_opened",
        scope: str = "private",
        bypass_scene_auto_toggle: bool = False,
        arrival_log_id: str = "",
    ) -> dict[str, Any] | None:
        """Best-effort non-blocking opt-in auto scene art trigger (strictly private scope)."""
        if str(scope or "private").strip().lower() != "private":
            return {"ok": True, "triggered": False, "reason": "group_scope_disallowed"}
        if not bypass_scene_auto_toggle and not bool(
            self.config.get("scene_auto_generate") or self.config.get("auto_generate_scene_art")
        ):
            return {"ok": True, "triggered": False, "reason": "disabled"}
        trigger_fn = self._scene_auto_art_trigger_fn
        if not callable(trigger_fn):
            return None
        try:
            call_kwargs: dict[str, Any] = {
                "role_id": role_id,
                "place_id": place_id,
                "snapshot": snapshot,
                "reason": reason,
                "scope": scope,
            }
            if bypass_scene_auto_toggle:
                call_kwargs["bypass_toggle"] = True
            if arrival_log_id:
                call_kwargs["arrival_log_id"] = arrival_log_id
            res = self._call_memory_hook(trigger_fn, call_kwargs)
            if inspect.isawaitable(res):
                res = await res
            return dict(res) if isinstance(res, Mapping) else None
        except Exception as exc:
            diagnostics.logger.debug("Opt-in auto scene art trigger skipped (%s): %s", reason, type(exc).__name__)
            return None

    async def _on_cross_place_arrival_autonomy(
        self,
        *,
        world: World,
        origin_place_id: str,
        dest_place: PlaceNode,
        snapshot: SceneSnapshot,
        scope: str = "private",
        companion_snapshot: Mapping[str, Any] | None = None,
        now_ts: float | None = None,
        arrival_log_id: str = "",
    ) -> dict[str, Any]:
        """Handle ``auto_photo_on_arrival`` and proactive autonomous photo sharing (``autonomous_photo_share_mode``).

        Strictly gated by objective state ONLY (private scope, real cross-place arrival,
        not sleeping, daily limit, cooldown) — ZERO keyword/regex word-lists!
        """
        eff_scope = str(scope or "private").strip().lower()
        if eff_scope != "private":
            return {"arrival_photo": {"triggered": False, "reason": "group_scope_disallowed"}}
        if arrival_log_id and not await asyncio.to_thread(
            self.journey_receipts.resolve,
            arrival_log_id,
            world.role_id,
            world.world_id,
            dest_place.place_id,
        ):
            return {"arrival_photo": {"triggered": False, "reason": "authorization_changed"}}
        comp_snap = (
            dict(companion_snapshot)
            if isinstance(companion_snapshot, Mapping)
            else await asyncio.to_thread(self._get_companion_snapshot_safe, role_id=world.role_id)
        )
        out: dict[str, Any] = {}

        # 1. Item #4: Clean opt-in auto_photo_on_arrival (default False)
        arrival_ok, arrival_reason = evaluate_arrival_photo_policy(
            config=self.config,
            scope_kind=eff_scope,
            origin_place_id=origin_place_id,
            dest_place_id=dest_place.place_id,
            companion_snapshot=comp_snap,
            now_ts=now_ts,
        )
        arrival_art_res: dict[str, Any] | None = None
        if arrival_ok:
            arrival_art_res = await self._maybe_trigger_auto_scene_art(
                role_id=world.role_id,
                place_id=dest_place.place_id,
                snapshot=snapshot,
                reason="arrival_auto_photo",
                arrival_log_id=arrival_log_id,
                scope="private",
                bypass_scene_auto_toggle=True,
            )
            out["arrival_photo"] = arrival_art_res or {"triggered": False, "reason": "no_trigger_hook"}
        else:
            out["arrival_photo"] = {"triggered": False, "reason": arrival_reason}

        # 2. Autonomous Character Photo & Share (default proactive_budget)
        binding = self._private_chat_binding_info()
        private_bound = bool(
            self._companion_connected_fn()
            or binding.get("bound")
            or callable(self._autonomous_photo_moment_fn)
        )
        sleep = self._resolve_sleep_state(world.role_id, snapshot=comp_snap, now_ts=now_ts, observe_only=True)
        if sleep.get("pending") or sleep["is_sleeping"]:
            out["autonomous_photo"] = {"allowed": False, "reason": "sleep_sync_pending" if sleep.get("pending") else "sleeping"}
            return out
        gate = evaluate_autonomous_photo_moment(
            config=self.config,
            storage=self.storage,
            role_id=world.role_id,
            scope_kind=eff_scope,
            origin_place_id=origin_place_id,
            dest_place_id=dest_place.place_id,
            companion_snapshot=comp_snap,
            private_scope_bound=private_bound,
            now_ts=now_ts,
        )
        if not gate.get("allowed"):
            out["autonomous_photo"] = gate
            return out

        daily_limit = normalize_autonomous_photo_daily_limit(self.config.get("autonomous_photo_daily_limit", 2))
        cooldown_min = normalize_autonomous_photo_cooldown_minutes(
            self.config.get("autonomous_photo_cooldown_minutes", 120)
        )
        ledger = AutonomousPhotoBudgetLedger(self.storage)
        reserved, reserve_reason, status, reservation = ledger.try_reserve(
            world.role_id,
            daily_limit=daily_limit,
            cooldown_minutes=cooldown_min,
            now_ts=now_ts,
        )
        if not reserved:
            out["autonomous_photo"] = {
                "allowed": False,
                "reason": reserve_reason,
                "share_mode": gate.get("share_mode"),
                "status": status,
            }
            return out

        w_cond = str((snapshot.weather or {}).get("condition") or "").strip()
        w_temp = (snapshot.weather or {}).get("temperature_c")
        weather_summary = f"{w_cond} {int(round(float(w_temp)))}°C".strip() if (w_cond and w_temp is not None) else w_cond
        hhmm = str(snapshot.local_time_label or "").split(" ", 1)[0].strip()
        factual_caption = format_photo_pin_caption(
            place_name=dest_place.name,
            room_name=snapshot.room_name or "",
            local_time_hhmm=hhmm,
            weather_condition=w_cond,
            presence_state="staying",
        )
        payload = build_autonomous_photo_moment_payload(
            role_id=world.role_id,
            world_id=world.world_id,
            place=dest_place,
            weather_summary=weather_summary,
            local_time=str(snapshot.local_time_label or ""),
            solar_phase=str(snapshot.solar_phase or ""),
            mood=str(snapshot.mood_label or snapshot.mood or ""),
            energy=comp_snap.get("energy"),
            outfit=str(comp_snap.get("today_outfit") or ""),
            recent_photos_today=int(status.get("daily_count") or 1),
            share_mode=str(gate.get("share_mode") or "proactive_budget"),
            user_id=str(comp_snap.get("user_id") or ""),
            caption=factual_caption,
            lat=snapshot.latitude,
            lng=snapshot.longitude,
        )

        eff_mode = str(gate.get("effective_mode") or "pin_only")
        if eff_mode == "proactive_budget" and callable(self._autonomous_photo_moment_fn):
            try:
                res = self._autonomous_photo_moment_fn(payload)
                if inspect.isawaitable(res):
                    res = await res
                res_dict = dict(res) if isinstance(res, Mapping) else {"submitted": bool(res)}
                if res_dict.get("submitted") is True:
                    ledger.settle(world.role_id, reservation, submitted=True)
                    out["autonomous_photo"] = {
                        "allowed": True,
                        "dispatched": True,
                        "mode": "proactive_budget",
                        "payload": payload,
                        "host_result": res_dict,
                        "status": status,
                    }
                    return out
                if res_dict.get("submitted") is not False or not res_dict.get("fallback_pin_only"):
                    if res_dict.get("submitted") is False:
                        ledger.rollback(world.role_id, reservation)
                    out["autonomous_photo"] = {
                        "allowed": False,
                        "dispatched": False,
                        "mode": "proactive_budget",
                        "reason": str(res_dict.get("reason") or "host_declined"),
                        "host_result": res_dict,
                    }
                    return out
            except Exception as exc:
                diagnostics.logger.debug("Autonomous photo moment unconfirmed: %s", type(exc).__name__)
                out["autonomous_photo"] = {
                    "allowed": True, "dispatched": False, "mode": "proactive_budget", "reason": "unknown",
                }
                return out

        # Graceful fallback to pin_only (if private_companion absent or mode == pin_only)
        pin_res = arrival_art_res
        if not (isinstance(pin_res, Mapping) and (pin_res.get("triggered") or pin_res.get("cached"))):
            pin_res = await self._maybe_trigger_auto_scene_art(
                role_id=world.role_id,
                place_id=dest_place.place_id,
                snapshot=snapshot,
                reason="autonomous_photo_pin_only",
                arrival_log_id=arrival_log_id,
                scope="private",
                bypass_scene_auto_toggle=True,
            )
        dispatched = bool(isinstance(pin_res, Mapping) and pin_res.get("triggered") and not pin_res.get("cached"))
        ledger.settle(world.role_id, reservation, submitted=dispatched)
        if not dispatched:
            status = ledger.get_status(
                world.role_id, daily_limit=daily_limit, cooldown_minutes=cooldown_min, now_ts=now_ts,
            )
        out["autonomous_photo"] = {
            "allowed": True,
            "dispatched": dispatched,
            "pinned": bool(isinstance(pin_res, Mapping) and pin_res.get("pinned")),
            "private_chat_requested": False,
            "mode": "pin_only",
            "payload": payload,
            "art_result": pin_res,
            "status": status,
        }
        return out

    def get_scene_art_framing(
        self,
        *,
        cache_key: str = "",
        place_id: str = "",
    ) -> dict[str, Any]:
        """Return persisted scene artwork framing (default: zero-crop `contain`, cover focal 50% 22%)."""
        default_framing = {
            "fit_mode": "contain",
            "focal_x": 50.0,
            "focal_y": 22.0,
            "zoom": 1.0,
        }
        all_map = self.storage.get_setting("scene_art_framing_map", {})
        if not isinstance(all_map, Mapping):
            all_map = {}
        entry = None
        if cache_key and isinstance(all_map.get(f"key:{cache_key}"), Mapping):
            entry = all_map[f"key:{cache_key}"]
        elif place_id and isinstance(all_map.get(f"place:{place_id}"), Mapping):
            entry = all_map[f"place:{place_id}"]
        elif isinstance(all_map.get("default"), Mapping):
            entry = all_map["default"]
        if not isinstance(entry, Mapping):
            return dict(default_framing)
        fit = str(entry.get("fit_mode") or "contain").strip().lower()
        if fit not in ("contain", "cover"):
            fit = "contain"
        try:
            fx = max(0.0, min(100.0, float(entry.get("focal_x", 50.0))))
        except (TypeError, ValueError):
            fx = 50.0
        try:
            fy = max(0.0, min(100.0, float(entry.get("focal_y", 22.0))))
        except (TypeError, ValueError):
            fy = 22.0
        try:
            zm = max(1.0, min(1.6, float(entry.get("zoom", 1.0))))
        except (TypeError, ValueError):
            zm = 1.0
        return {
            "fit_mode": fit,
            "focal_x": round(fx, 2),
            "focal_y": round(fy, 2),
            "zoom": round(zm, 3),
        }

    def save_scene_art_framing(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist scene artwork framing (`contain` vs `cover` + focal_x/focal_y/zoom)."""
        cache_key = str(payload.get("cache_key") or "").strip()[:96]
        place_id = str(payload.get("place_id") or "").strip()[:96]
        fit = str(payload.get("fit_mode") or "contain").strip().lower()
        if fit not in ("contain", "cover"):
            fit = "contain"
        try:
            fx = max(0.0, min(100.0, float(payload.get("focal_x", 50.0))))
        except (TypeError, ValueError):
            fx = 50.0
        try:
            fy = max(0.0, min(100.0, float(payload.get("focal_y", 22.0))))
        except (TypeError, ValueError):
            fy = 22.0
        try:
            zm = max(1.0, min(1.6, float(payload.get("zoom", 1.0))))
        except (TypeError, ValueError):
            zm = 1.0
        framing = {
            "fit_mode": fit,
            "focal_x": round(fx, 2),
            "focal_y": round(fy, 2),
            "zoom": round(zm, 3),
            "updated_at": utc_now_iso(),
        }
        raw_map = self.storage.get_setting("scene_art_framing_map", {})
        framing_map = dict(raw_map) if isinstance(raw_map, Mapping) else {}
        if cache_key:
            framing_map[f"key:{cache_key}"] = framing
        if place_id:
            framing_map[f"place:{place_id}"] = framing
        framing_map["default"] = {
            "fit_mode": fit,
            "focal_x": framing["focal_x"],
            "focal_y": framing["focal_y"],
            "zoom": framing["zoom"],
        }
        # Keep stored framing map tidy (<= 64 entries)
        if len(framing_map) > 64:
            keys = [k for k in framing_map.keys() if k != "default"]
            for k in keys[:-60]:
                framing_map.pop(k, None)
        self.storage.save_setting("scene_art_framing_map", framing_map)
        return {
            "ok": True,
            "cache_key": cache_key,
            "place_id": place_id,
            "framing": {
                "fit_mode": framing["fit_mode"],
                "focal_x": framing["focal_x"],
                "focal_y": framing["focal_y"],
                "zoom": framing["zoom"],
            },
        }

    def _art_jobs_list(self, *, world_id: str | None = None, role_id: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        if callable(self._art_jobs_fn):
            try:
                res = self._art_jobs_fn(world_id=world_id, role_id=role_id, limit=limit)
                if isinstance(res, list):
                    return [job for job in res if not role_id or job.get("role_id") == role_id]
            except Exception as exc:
                diagnostics.logger.debug("Art jobs hook failed: %s", type(exc).__name__)
        return self.storage.list_art_jobs(world_id=world_id, role_id=role_id, limit=limit)

    @staticmethod
    def _filter_real_photo_pins(pins: list[PhotoPin]) -> list[PhotoPin]:
        """Filter out legacy empty-gradient seed placeholders and unservable foreign /artifacts/* rows."""
        out: list[PhotoPin] = []
        for p in pins:
            thumb = (p.thumb_ref or "").strip()
            aid = (p.artifact_id or "").strip()
            if aid.startswith("unresolvable:"):
                continue
            if thumb.startswith("/artifacts/"):
                continue
            if not (thumb or aid):
                continue
            if p.pin_id in LEGACY_FAKE_SEED_PHOTO_IDS and not thumb:
                continue
            out.append(p)
        return out

    @role_scoped
    async def get_scene(
        self,
        *,
        role_id: str | None = None,
        place_id: str | None = None,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        is_group = (scope or "private").strip().lower() == "group"

        def _load_scene_base_sync():
            _, w, pres, cur_pl = self.resolve_active_context(role_id)
            if is_group:
                pres, cur_pl, _ = self._sanitize_group_context(w, pres, cur_pl)
            t_pl = cur_pl
            if place_id:
                found = self.storage.get_place(w.world_id, place_id)
                if found is None or (is_group and (found.kind or "").strip().lower() == "wishlist"):
                    raise ValueError("目标地点不可用，请重新选择。")
                t_pl = found
            if is_group and (not t_pl.place_id or (t_pl.kind or "").strip().lower() == "wishlist"):
                p_photos = []
                p_mems = []
            else:
                p_photos = self._filter_real_photo_pins(
                    self.storage.list_photo_pins(
                        w.world_id,
                        place_id=t_pl.place_id,
                        include_private=not is_group,
                        role_id=w.role_id,
                    )
                )
                p_mems = self.storage.list_place_memories(
                    w.world_id,
                    place_id=t_pl.place_id,
                    include_private=not is_group,
                    role_id=w.role_id,
                )
            return w, pres, t_pl, p_photos, p_mems

        world, presence, target_place, place_photos, place_memories = await asyncio.to_thread(_load_scene_base_sync)
        snapshot = await self._build_snapshot_async(world=world, presence=presence, place=target_place, scope_kind=scope)
        mem_dicts = [m.to_dict() for m in place_memories]

        scene_art, soundscape, capabilities, art_jobs = await asyncio.to_thread(
            lambda: (
                None if is_group else self._scene_art_meta(snapshot),
                (
                    {"playing": False, "track": "mute", "track_label": "静音", "updated_at": ""}
                    if is_group
                    else self.get_ambient_soundscape(role_id=world.role_id, world_id=world.world_id)
                ),
                {} if is_group else self._scene_art_capabilities(snapshot),
                [] if is_group else self._art_jobs_list(world_id=world.world_id, role_id=world.role_id),
            )
        )
        snap_dict = self._sanitize_snapshot_for_group(snapshot.to_dict()) if is_group else snapshot.to_dict()
        if scene_art and scene_art.get("has_art"):
            snap_dict["scene_art"] = scene_art
        auto_scene_art: dict[str, Any] | None = None
        if not is_group and not (scene_art and scene_art.get("has_art")):
            auto_scene_art = await self._maybe_trigger_auto_scene_art(
                role_id=world.role_id,
                place_id=target_place.place_id,
                snapshot=snapshot,
                reason="scene_opened",
                scope=scope,
            )

        # Single unified async MC recall (eliminates redundant sync _memory_querier double-query!)
        memory_capsules: list[dict[str, Any]] = []
        if not is_group:
            eff_uid = str(user_id or current_scope()[0] or "").strip()[:64] or None
            if callable(self._location_memory_querier):
                try:
                    mem_res = await self.get_scene_memories(
                        role_id=world.role_id,
                        world_id=world.world_id,
                        place_id=target_place.place_id,
                        room_id=snapshot.room_id,
                        limit=8,
                        scope=scope,
                        user_id=eff_uid,
                    )
                    memory_capsules = list(mem_res.get("memories") or [])
                    seen_ids = {str(m.get("memory_id") or m.get("id") or "") for m in mem_dicts}
                    for em in memory_capsules:
                        if em.get("source") != "memory_companion":
                            continue
                        eid = str(em.get("memory_id") or em.get("id") or "")
                        if eid and eid not in seen_ids:
                            mem_dicts.append(em)
                            seen_ids.add(eid)
                except Exception as exc:
                    diagnostics.logger.debug("Scene memory_capsules load skipped: %s", type(exc).__name__)
            else:
                try:
                    mem_res = await self.get_scene_memories(
                        role_id=world.role_id,
                        world_id=world.world_id,
                        place_id=target_place.place_id,
                        room_id=snapshot.room_id,
                        limit=8,
                        scope=scope,
                        user_id=eff_uid,
                    )
                    memory_capsules = list(mem_res.get("memories") or [])
                except Exception as exc:
                    diagnostics.logger.debug("Scene local memory_capsules load skipped: %s", type(exc).__name__)
                if self._memory_querier is not None:
                    try:
                        q_kw: dict[str, Any] = {
                            "role_id": world.role_id,
                            "place_id": target_place.place_id,
                            "limit": 5,
                        }
                        if eff_uid:
                            q_kw["user_id"] = eff_uid
                        external_mems = await asyncio.to_thread(self._call_memory_hook, self._memory_querier, q_kw)
                        seen_ids = {str(m.get("memory_id") or m.get("id") or "") for m in mem_dicts}
                        for em in external_mems or []:
                            if not isinstance(em, Mapping):
                                continue
                            eid = str(em.get("memory_id") or em.get("id") or "")
                            if eid and eid not in seen_ids:
                                mem_dicts.append(dict(em))
                                seen_ids.add(eid)
                    except Exception as exc:
                        diagnostics.logger.debug("External memory query fallback: %s", type(exc).__name__)
        return {
            "scene_snapshot": snap_dict,
            "live_mood": self._serialize_live_mood_for_response(snap_dict),
            "ambient_soundscape": soundscape,
            "place_logs": list(snapshot.place_logs),
            "place_photos": [p.to_dict() for p in place_photos],
            "place_memories": mem_dicts,
            "memory_capsules": memory_capsules,
            "scene_art": scene_art,
            "capabilities": capabilities,
            **({"auto_scene_art": auto_scene_art} if auto_scene_art is not None else {}),
            "art_jobs": art_jobs,
        }

    # --------------------------------------- Unified Landmark Photo Wall (v2.4.1)
    @role_scoped
    def list_unified_photos(
        self,
        *,
        world_id: str | None = None,
        place_id: str | None = None,
        role_id: str | None = None,
        scope: str = "private",
        limit: int = 80,
    ) -> dict[str, Any]:
        """Return unified landmark photos combining uploaded ``photo_pins`` and ``travel_album``."""
        bounded_limit = max(1, min(200, int(limit or 80)))
        clean_wid = str(world_id or "").strip()
        clean_pid = str(place_id or "").strip()
        is_group = (scope or "private").strip().lower() == "group"

        if clean_wid:
            world = self.storage.get_world(clean_wid)
            if not world or world.role_id != (self._scoped_role_id() or self._primary_role_id()):
                return {"photos": [], "total": 0, "world_id": clean_wid, "reason": "world_unavailable"}
            resolved_wid = clean_wid
        else:
            _, world, _, _ = self.resolve_active_context(role_id=role_id)
            resolved_wid = world.world_id

        places = self.storage.list_places(resolved_wid)
        visible_places = (
            [p for p in places if (p.kind or "").strip().lower() != "wishlist"]
            if is_group
            else places
        )
        allowed_place_ids = {p.place_id for p in visible_places} if is_group else None
        if is_group and clean_pid and clean_pid not in allowed_place_ids:
            return {"photos": [], "total": 0, "world_id": resolved_wid}
        places_by_id = {p.place_id: p for p in visible_places}
        places_by_name = {p.name: p for p in visible_places if p.name}
        default_city_name = (
            str(world.default_city.get("name") or "").strip()
            if world is not None and isinstance(world.default_city, dict)
            else ""
        )

        unified: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()

        # 1. Travel Journal Album entries (generated scene illustrations)
        album_entries, _ = ([], 0) if is_group else self.storage.list_travel_album(
            world_id=resolved_wid,
            place_id=clean_pid or None,
            limit=max(bounded_limit, 100),
            offset=0,
            role_id=self._album_role_id(resolved_wid),
        )
        for entry in album_entries:
            ak = str(entry.get("art_key") or "").strip()
            ck = ak or str(entry.get("cache_key") or "").strip() or _extract_scene_art_cache_key(
                str(entry.get("image_url") or "")
            )
            img_url = str(entry.get("image_url") or "").strip() or (
                f"./api/scene/art/{ck}" if ck else ""
            )
            if not img_url and not ck:
                continue
            eid = str(entry.get("entry_id") or "").strip()
            pid = str(entry.get("place_id") or "").strip()
            pname = str(entry.get("place_name") or "").strip()
            place = places_by_id.get(pid) or places_by_name.get(pname)
            if eid and eid in seen_ids:
                continue
            if eid:
                seen_ids.add(eid)
            if img_url:
                seen_urls.add(img_url)
            capture = entry.get("capture") or {}
            unified.append(
                {
                    "photo_id": eid or f"alb_{ck}",
                    "place_id": pid or (place.place_id if place else ""),
                    "place_name": pname or (place.name if place else ""),
                    "city": str(entry.get("city") or (place.city if place else "") or default_city_name),
                    "lat": capture.get("lat") if capture else (float(place.lat) if place else None),
                    "lng": capture.get("lng") if capture else (float(place.lng) if place else None),
                    "en_route": bool(capture.get("en_route")),
                    "position_source": capture.get("position_source", "nearby"),
                    "journey_id": capture.get("journey_id", ""),
                    "from_place_id": capture.get("from_place_id", ""),
                    "to_place_id": capture.get("to_place_id", ""),
                    "image_url": img_url,
                    "photo_key": "",
                    "cache_key": str(entry.get("cache_key") or ck),
                    "art_key": ak or ck,
                    "caption": str(entry.get("caption") or entry.get("mood_summary") or ""),
                    "source": "album",
                    "created_at": str(entry.get("created_at") or ""),
                }
            )

        # 2. Uploaded / companion-synced Photo Pins (respecting group privacy isolation!)
        pins = self._filter_real_photo_pins(
            self.storage.list_photo_pins(
                resolved_wid,
                place_id=clean_pid or None,
                role_id=world.role_id,
                include_private=not is_group,
                limit=max(bounded_limit, 100),
            )
        )
        photo_meta_map = load_photo_pin_meta_map(self.storage, pins)
        by_art = {str(item.get("art_key") or ""): item for item in unified if item.get("art_key")}
        for pin in pins:
            if is_group and (
                pin.visibility == "private_pair"
                or (allowed_place_ids is not None and pin.place_id not in allowed_place_ids)
            ):
                continue
            photo_key = _extract_photo_key(pin.thumb_ref, pin.artifact_id)
            cache_key = _extract_scene_art_cache_key(pin.thumb_ref, pin.artifact_id)
            img_url = str(pin.thumb_ref or "").strip()
            if not img_url and photo_key:
                img_url = f"./api/photos/image/{photo_key}"
            if not img_url and cache_key:
                img_url = f"./api/scene/art/{cache_key}"
            if not img_url:
                continue
            if pin.pin_id in seen_ids:
                continue
            place = places_by_id.get(pin.place_id)
            enriched = enrich_photo_pin_dict(
                pin.to_dict(), meta_map=photo_meta_map, places_by_id=places_by_id,
            )
            art = str(enriched.get("art_key") or cache_key)
            if art in by_art:
                row = by_art[art]
                row["pin_id"] = pin.pin_id
                row["caption"] = pin.caption
                row["created_at"] = pin.taken_at
                if enriched.get("position_source") != "nearby":
                    row.update({k: enriched[k] for k in (
                        "lat", "lng", "en_route", "position_source", "journey_id", "from_place_id", "to_place_id",
                    ) if k in enriched})
                continue
            if img_url in seen_urls:
                continue
            seen_ids.add(pin.pin_id)
            seen_urls.add(img_url)
            from_pid = str(enriched.get("from_place_id") or "")
            to_pid = str(enriched.get("to_place_id") or "")
            if is_group and allowed_place_ids is not None:
                if from_pid and from_pid not in allowed_place_ids:
                    from_pid = ""
                if to_pid and to_pid not in allowed_place_ids:
                    to_pid = ""
            unified.append(
                {
                    "photo_id": pin.pin_id,
                    "pin_id": pin.pin_id,
                    "place_id": pin.place_id,
                    "place_name": place.name if place else "",
                    "city": (place.city if place else "") or default_city_name,
                    "lat": enriched.get("lat"),
                    "lng": enriched.get("lng"),
                    "en_route": bool(enriched.get("en_route", False)),
                    "position_source": enriched.get("position_source", "nearby"),
                    "journey_id": enriched.get("journey_id", ""),
                    "from_place_id": from_pid,
                    "to_place_id": to_pid,
                    "image_url": img_url,
                    "photo_key": photo_key,
                    "cache_key": cache_key,
                    "art_key": str(enriched.get("art_key") or cache_key),
                    "caption": pin.caption,
                    "source": "upload",
                    "created_at": pin.taken_at,
                }
            )

        unified.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        photos = unified[:bounded_limit]
        return {
            "photos": photos,
            "total": len(photos),
            "world_id": resolved_wid,
        }

    @role_scoped
    def pin_photo(
        self, payload: Mapping[str, Any], *, local_pin_id: str = "", capture: Mapping[str, Any] | None = None,
        install: Callable[[], None] | None = None, source_owner: str = "",
    ) -> dict[str, Any]:
        """Claim the target and source before publishing a pin or saving its private image."""
        rid = self.resolve_canonical_role_id(payload.get("role_id") or self._scoped_role_id())
        intent = dict(payload)
        if local_pin_id:
            # Upload paths and timestamps are created locally and change on retries.
            for key in ("thumb_ref", "taken_at", "artifact_id"):
                intent.pop(key, None)
        operation = PlaceRequest.prepare(self.storage, rid, "photo", intent)
        if source_owner and source_owner != operation.owner:
            raise ValueError("授权窗口已变更，请重新选择照片。")
        if payload.get("visibility", "private_pair") not in ("private_pair", "public"):
            raise ValueError("照片的可见范围无效。")
        with self.storage.transaction() as conn:
            active = self.storage.get_presence(rid)
            if not active or (payload.get("world_id") and active.world_id != payload["world_id"]):
                raise ValueError("当前世界已切换，请重新确认。")
            world = self.storage.get_world(active.world_id)
            if not world or world.role_id != rid:
                raise ValueError("当前角色的世界不可用。")
            prior = operation.previous(conn)
            if prior:
                pins = self.storage.list_photo_pins(
                    world.world_id, role_id=rid, pin_id=prior, place_id=payload.get("place_id"), owned=True, limit=1,
                )
                if not pins:
                    raise ValueError("本次钉图已处理，原照片钉已移除。")
                pin = pins[0]
                dedup = True
            else:
                pin, dedup = self._store_photo_pin(
                    payload, world, active, local_pin_id=local_pin_id, capture=capture, install=install,
                )
                operation.commit(conn, self.storage, pin.pin_id)
            target = self.storage.get_place(world.world_id, pin.place_id)
            pin_dict = enrich_photo_pin_dict(
                pin.to_dict(), meta_map=load_photo_pin_meta_map(self.storage, [pin]),
                places_by_id={pin.place_id: target} if target else {},
            )
            if not dedup:
                self.storage.after_commit(lambda: self._publish_photo_pin(
                    payload, target, pin, pin_dict, operation.owner,
                ))
        return {"pin": pin_dict, "deduplicated": dedup, "request_id": operation.request_id}

    def _store_photo_pin(self, payload, world, presence, *, local_pin_id, capture, install):
        rid = world.role_id
        explicit_place_id = str(payload.get("place_id") or "").strip()
        target_place = self.storage.get_place(world.world_id, explicit_place_id or presence.current_place_id)
        if target_place is None:
            raise ValueError("目标地点已变更，请刷新后重新选择。")
        place_id = target_place.place_id

        pin_lat, pin_lng, resolved_en_route = resolve_photo_pin_coords(
            presence=presence,
            target_place=target_place,
            explicit_place_id=explicit_place_id,
            explicit_lat=payload.get("lat"),
            explicit_lng=payload.get("lng"),
        )
        en_route = bool(payload["en_route"]) if "en_route" in payload else resolved_en_route

        raw_caption = str(payload.get("caption") or "").strip()
        if raw_caption:
            caption = raw_caption[:160]
        else:
            eff_tz = self._resolve_role_display_timezone(target_place)
            hhmm = get_local_time_info(eff_tz)["local_dt"].strftime("%H:%M")
            caption = format_photo_pin_caption(
                place_name=target_place.name,
                local_time_hhmm=hhmm,
                presence_state="commuting" if en_route else "staying",
                transit=presence.transit if (en_route and isinstance(presence.transit, Mapping)) else None,
                explicit_place_override=bool(explicit_place_id) and not en_route,
            )

        visibility = (
            "private_pair"
            if (target_place.kind or "").strip().lower() == "wishlist"
            else str(payload.get("visibility") or "private_pair")
        )
        art_key = str(payload.get("art_key") or "").strip()
        sha256 = str(payload.get("sha256") or "").strip().lower()
        artifact_id = str(payload.get("artifact_id") or "")
        if not art_key and artifact_id.startswith("scene_art:"):
            art_key = artifact_id.split(":", 1)[1].strip()

        # Deduplicate cleanly by art_key / sha256 so repeated scene art generations NEVER create duplicate pins!
        existing_pins = self.storage.list_photo_pins(
            world.world_id, place_id=place_id, role_id=rid, owned=True, limit=1,
            source=(art_key, sha256, artifact_id),
        )
        if existing_pins:
            dup_pin = existing_pins[0]
            updated_dup = (
                replace(dup_pin, caption=caption)
                if (raw_caption and raw_caption != dup_pin.caption)
                else dup_pin
            )
            if updated_dup is not dup_pin:
                self.storage.add_photo_pin(updated_dup)
            return updated_dup, True

        detail = clean_photo_metadata({
            "art_key": art_key, "sha256": sha256,
            "lat": pin_lat, "lng": pin_lng, "en_route": en_route,
            "to_place_name": payload.get("to_place_name"), "transit_mode": payload.get("transit_mode"),
            "position_source": "journey" if en_route else "selected" if explicit_place_id else "place",
            **(capture or {}),
        })
        pin = PhotoPin(
            capture=detail,
            pin_id=local_pin_id or new_id("pin"),
            role_id=rid,
            world_id=world.world_id,
            place_id=place_id,
            caption=caption,
            taken_at=str(payload.get("taken_at") or utc_now_iso()),
            thumb_ref=str(payload.get("thumb_ref") or ""),
            artifact_id=artifact_id or (f"scene_art:{art_key}" if art_key else ""),
            palette=list(payload.get("palette")) if isinstance(payload.get("palette"), list) else ["#2d3b55", "#d9a96a", "#f4efe6"],
            visibility=visibility,
        )
        if install:
            install()
        self.storage.add_photo_pin(pin)
        return pin, False

    def _publish_photo_pin(self, payload, target_place, pin: PhotoPin, pin_dict, owner: str) -> None:
        if self.private_owner(pin.role_id) != owner:
            return
        visibility, caption, artifact_id = pin.visibility, pin.caption, pin.artifact_id
        if (
            target_place is not None
            and not bool(payload.get("skip_memory_capsule", False))
            and not str(artifact_id or "").startswith("scene_art:")
        ):
            pin_uid = str(payload.get("user_id") or current_scope()[0] or "").strip()[:64]
            pin_scope = str(payload.get("scope") or ("group" if visibility == "public" else "private")).strip().lower()
            pin_gid = str(payload.get("group_id") or "").strip()[:120]
            self.emit_memory_capsule(
                role_id=pin.role_id,
                world_id=pin.world_id,
                place=target_place,
                event_kind="photo_pin",
                title=f"{target_place.name} · 旅途留影",
                content=caption,
                co_present=(visibility == "private_pair"),
                user_id=pin_uid,
                scope=pin_scope,
                visibility=visibility,
                group_id=pin_gid,
                extra_meta={
                    "pin_id": pin.pin_id,
                    "photo_url": str(pin.thumb_ref or "")[:512],
                    "sha256": pin.capture.get("sha256", ""),
                    "geo_event_kind": "photo_pin",
                },
            )
        # Emit both nested "pin" and flat pin fields so SSE AND WS listeners update <1s seamlessly!
        self._schedule_broadcast("photo_pinned", {**pin_dict, "pin": pin_dict})

    @role_scoped
    def update_photo_pin(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Update an existing photo pin's caption inline and broadcast ``photo_pin_updated`` SSE."""
        pin_id = str(payload.get("pin_id") or payload.get("photo_id") or "").strip()
        caption = str(payload.get("caption") or "").strip()[:160]
        if not pin_id:
            raise ValueError("pin_id is required")
        if not caption:
            raise ValueError("caption is required")
        rid, world, _, _ = self.resolve_active_context(
            role_id=payload.get("role_id"),
            world_id=payload.get("world_id"),
            auto_advance_commute=False,
        )
        with self.storage.transaction():
            pins = self.storage.list_photo_pins(
                world.world_id, role_id=rid, place_id=payload.get("place_id"),
                pin_id=pin_id, owned=True, limit=1,
            )
            if not pins:
                raise ValueError("未找到本地照片钉。")
            updated = replace(pins[0], caption=caption)
            self.storage.add_photo_pin(updated)
        places_by_id = {p.place_id: p for p in self.storage.list_places(updated.world_id)}
        meta_map = load_photo_pin_meta_map(self.storage, [updated])
        pin_dict = enrich_photo_pin_dict(updated.to_dict(), meta_map=meta_map, places_by_id=places_by_id)
        updater = getattr(self, "_memory_updater", None)
        if callable(updater):
            try:
                self._call_memory_hook(
                    updater,
                    {
                        "pin_id": updated.pin_id,
                        "role_id": updated.role_id,
                        "world_id": updated.world_id,
                        "place": places_by_id.get(updated.place_id),
                        "title": f"{(places_by_id.get(updated.place_id).name if places_by_id.get(updated.place_id) else '旅途')} · 旅途留影",
                        "content": caption,
                        "user_id": str(payload.get("user_id") or current_scope()[0] or "").strip()[:64],
                        "extra_meta": {"photo_url": str(updated.thumb_ref or "")[:512]},
                    },
                )
            except Exception as exc:
                diagnostics.logger.debug("External photo pin update sync skipped: %s", type(exc).__name__)
        self._schedule_broadcast("photo_pin_updated", {**pin_dict, "pin": pin_dict})
        return {"ok": True, "pin": pin_dict}

    @role_scoped
    def delete_photo_pin(
        self,
        pin_id: str,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Delete a photo pin cleanly, propagate deletion to memory bridge, and broadcast SSE."""
        pid = str(pin_id or "").strip()
        if not pid:
            return {"ok": False, "deleted": False, "pin_id": ""}
        rid, world, _, _ = self.resolve_active_context(role_id, world_id, auto_advance_commute=False)
        with self.storage.transaction():
            deleted = self.storage.delete_photo_pin(pid, role_id=rid, world_id=world.world_id)
        if deleted:
            deleter = getattr(self, "_memory_deleter", None)
            if callable(deleter):
                try:
                    self._call_memory_hook(
                        deleter,
                        {
                            "pin_id": pid,
                            "role_id": rid,
                            "world_id": world.world_id,
                            "user_id": current_scope()[0],
                        },
                    )
                except Exception as exc:
                    diagnostics.logger.debug("External photo pin delete sync skipped: %s", type(exc).__name__)
            self._schedule_broadcast(
                "photo_pin_deleted", {"pin_id": pid, "photo_id": pid, "role_id": rid, "world_id": world.world_id},
            )
        return {"ok": deleted, "deleted": deleted, "pin_id": pid}

    def _album_role_id(
        self,
        world_id: str | None = None,
        *,
        explicit_role_id: str | None = None,
    ) -> str:
        """Owning role of album rows: explicit role_id -> world owner -> bound scope -> primary role."""
        clean_explicit = str(explicit_role_id or "").strip()
        if clean_explicit:
            return self.resolve_canonical_role_id(clean_explicit)
        wid = str(world_id or "").strip()
        world = self.storage.get_world(wid) if wid else None
        if world is not None and world.role_id:
            return world.role_id
        scoped = self._scoped_role_id()
        if scoped:
            return scoped
        return self._primary_role_id()

    @role_scoped
    def record_album_entry(
        self,
        entry: Mapping[str, Any],
        *,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist a generated scene illustration to ``travel_album`` and broadcast ``album_updated``."""
        data = dict(entry)
        eff_rid = self._album_role_id(
            data.get("world_id"),
            explicit_role_id=role_id or str(data.get("role_id") or "") or None,
        )
        saved = self.storage.add_travel_album_entry(data, role_id=eff_rid)
        self.publish_sse_event("album_updated", {
            "action": "added", "entry_id": saved["entry_id"],
            "world_id": saved["world_id"], "role_id": eff_rid,
        })
        return saved

    @role_scoped
    def list_album(
        self,
        *,
        world_id: str | None = None,
        all_worlds: bool = False,
        limit: int = 60,
        offset: int = 0,
        role_id: str | None = None,
        entry_id: str | None = None,
        cursor: str = "",
    ) -> dict[str, Any]:
        """Return the bound role's Travel Journal Album entries newest-first plus grouped city/date view."""
        rid = self._album_role_id(explicit_role_id=role_id)
        resolved_wid = None
        if not all_worlds:
            _, world, _, _ = self.resolve_active_context(rid, world_id, auto_advance_commute=False)
            resolved_wid = world.world_id
        entries, total, next_cursor = self.storage.album_page(
            cursor=cursor, entry_id=entry_id,
            world_id=resolved_wid,
            limit=limit,
            offset=offset,
            role_id=rid,
        )
        groups_map: dict[tuple[str, str], list[dict[str, Any]]] = {}
        group_order: list[tuple[str, str]] = []
        for item in entries:
            date_key = str(item.get("created_at") or "")[:10] or "unknown"
            city_key = str(item.get("city") or item.get("place_name") or "旅途")
            gk = (date_key, city_key)
            if gk not in groups_map:
                groups_map[gk] = []
                group_order.append(gk)
            groups_map[gk].append(item)
        groups = [
            {"date": d, "city": c, "entries": groups_map[(d, c)]}
            for d, c in group_order
        ]
        return {
            "world_id": resolved_wid or "",
            "entries": entries,
            "items": entries,
            "total": total,
            "next_cursor": next_cursor,
            "groups": groups,
        }

    @role_scoped
    def delete_album_entry(
        self, entry_id: str, *, role_id: str | None = None, world_id: str | None = None,
    ) -> dict[str, Any]:
        """Delete a Travel Journal Album entry and emit ``album_updated``."""
        eid = str(entry_id or "").strip()
        if not eid:
            return {"ok": False, "deleted": False, "entry_id": ""}
        rid = self._album_role_id(explicit_role_id=role_id)
        with self.storage.transaction():
            entry = self.storage.get_travel_album_entry(eid, role_id=rid)
            if not entry or (world_id and entry["world_id"] != world_id) or entry["role_id"] != rid:
                return {"ok": False, "deleted": False, "entry_id": eid}
            deleted = self.storage.delete_travel_album_entry(eid, role_id=rid)
        if deleted:
            self.publish_sse_event("album_updated", {
                "action": "deleted", "entry_id": eid, "world_id": entry["world_id"], "role_id": rid,
            })
        return {"ok": deleted, "deleted": deleted, "entry_id": eid}
