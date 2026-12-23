"""Presence sub-helper: sleep lock SSOT, role timezone resolution & zero-token living routine sync.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import math

import inspect
import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import diagnostics
from ..coord_transform import haversine_km
from ..host_calendar import active_occurrence
from ..living_routine import (
    classify_routine_intent,
    extract_structured_life_signals,
    pick_organic_indoor_room,
    resolve_routine_target,
)
from ..presence_fsm import DEFAULT_CO_PRESENT_TTL_MINUTES, is_co_present_expired
from ..spatial_sessions import release_expired
from ..sleep_sync import (
    extract_active_episode_lock,
    extract_sleep_state,
    parse_iso_timestamp,
    format_wake_time_local,
    has_authoritative_host_living_state,
    resolve_authoritative_home_bedroom,
    resolve_authoritative_timezone,
)
from ..weather_service import compute_timezone_diff_hours, get_local_time_info
from ..world_models import DEFAULT_ROLE_ID, PlaceNode, PresenceState, World, new_id, utc_now_iso
from .base import MapServiceBase
from .role_scope import role_scoped


class PresenceRoutineMixin(MapServiceBase):
    """Presence sub-helper: sleep lock SSOT, role timezone resolution & zero-token living routine sync."""

    def _co_present_ttl_minutes(self) -> float:
        """Configured idle TTL (minutes) before stale ``co_present`` auto-releases (default 90m)."""
        raw = self.config.get("co_present_ttl_minutes", DEFAULT_CO_PRESENT_TTL_MINUTES)
        try:
            val = float(raw)
        except (TypeError, ValueError):
            val = DEFAULT_CO_PRESENT_TTL_MINUTES
        return max(5.0, min(720.0, val))

    def _maybe_expire_stale_co_present(
        self,
        presence: PresenceState,
        *,
        world: World | None = None,
        current_place: PlaceNode | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[PresenceState, bool]:
        """Auto-release stale ``co_present`` once its heartbeat/idle TTL has elapsed."""
        if not presence.co_present:
            return presence, False
        eff_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not is_co_present_expired(
            presence,
            now_utc=eff_now,
            default_ttl_minutes=self._co_present_ttl_minutes(),
        ):
            return presence, False

        # A newer heartbeat, world switch or user action wins over an old tick.
        with self._spatial_lock:
            with self.storage.transaction() as conn:
                latest = self.storage.get_presence(presence.role_id)
                if latest != presence:
                    return latest or presence, False
                key = release_expired(conn, presence, now_iso=eff_now.isoformat())
                legacy = not key and not presence.co_present_expires_at and presence.activity.startswith("正在shared_watch")
                released = replace(
                    presence, state="staying" if presence.state == "co_present" else presence.state,
                    presence_mode="observing", co_present=False, co_present_expires_at="",
                    activity="安静待在原地" if legacy else presence.activity,
                    updated_at=eff_now.isoformat(),
                )
                self.storage.upsert_presence(released)
            if key:
                self._spatial_activities.pop(key, None)
            self._schedule_broadcast("presence_updated", {
                "role_id": released.role_id, "world_id": released.world_id,
                "co_present": False, "reason": "co_present_ttl_expired",
                "presence": released.to_dict(), "spatial_activity": None, "reality_care": None,
            })
        return released, True

    def _effective_timezone_mode(self) -> str:
        profile = self._connected_role_profile()
        host_mode = str(profile.get("timezone_mode") or "").strip().lower()
        if host_mode in ("follow_user", "role_city"):
            return host_mode
        cfg_mode = str(self.config.get("role_timezone_mode") or "follow_user").strip().lower()
        return cfg_mode if cfg_mode in ("follow_user", "role_city") else "follow_user"

    def _get_companion_snapshot_safe(self, role_id: str | None = None) -> dict[str, Any]:
        """Best-effort pull of companion snapshot passing resolved ``role_id`` when accepted."""
        fn = self._companion_snapshot_fn
        if not callable(fn):
            return {}
        try:
            rid = str(role_id or "").strip()
            if rid:
                try:
                    sig = inspect.signature(fn)
                    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                    if accepts_var_kw or "role_id" in sig.parameters:
                        res = fn(role_id=rid)
                    else:
                        res = fn()
                except (TypeError, ValueError):
                    res = fn()
            else:
                res = fn()
            return dict(res) if isinstance(res, Mapping) else {}
        except Exception as exc:
            diagnostics.logger.debug("Companion snapshot hook skipped: %s", type(exc).__name__)
            return {}

    def _resolve_sleep_state(
        self,
        role_id: str,
        *,
        snapshot: Mapping[str, Any] | None = None,
        now_ts: float | None = None,
        observe_only: bool = False,
    ) -> dict[str, Any]:
        """A projection must never turn its own display into a new host confirmation."""
        rid = str(role_id or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        now = time.time() if now_ts is None else now_ts
        raw = snapshot or {}
        state = extract_sleep_state(raw, now_ts=now)
        cached = self._active_sleep_by_role.get(rid, {})
        execution = raw.get("active_sleep_execution")
        clock = raw.get("body_clock")
        awake = (
            isinstance(execution, Mapping) and execution.get("resting") is False
            or isinstance(clock, Mapping) and clock.get("state") == "awake"
            or raw.get("is_sleeping") is False and raw.get("sleep_confirmed", True) is True
            or str(raw.get("sleep_status") or "").lower() in ("awake", "finished", "ended", "interrupted")
        )
        if state["is_sleeping"] or awake:
            if not observe_only:
                if state["is_sleeping"]:
                    if cached.get("source") != "push_on_sleep_state_changed":
                        self._active_sleep_by_role[rid] = {**state, "confirmed_at": now}
                else:
                    self._active_sleep_by_role.pop(rid, None)
            return state
        if not cached:
            return state
        wake = parse_iso_timestamp(cached.get("planned_wake_at"))
        confirmed = cached.get("confirmed_at") or now
        if now >= (wake or confirmed + 12 * 3600):
            return {**cached, "is_sleeping": False, "pending": True, "reason": "sleep_sync_pending",
                    "check_after": now + 60}
        return dict(cached)

    def _resolve_role_display_timezone(
        self,
        place: PlaceNode,
        *,
        snapshot: Mapping[str, Any] | None = None,
    ) -> str:
        comp_snap = snapshot if isinstance(snapshot, Mapping) else self._get_companion_snapshot_safe()
        profile = self._connected_role_profile()
        merged_snap: dict[str, Any] = dict(comp_snap) if isinstance(comp_snap, Mapping) else {}
        if not merged_snap.get("effective_timezone") and profile.get("effective_role_timezone"):
            merged_snap["effective_timezone"] = profile["effective_role_timezone"]
        static_user_tz = str(self.config.get("user_home_timezone") or "Asia/Shanghai")
        live_user_tz = static_user_tz
        try:
            live_ctx = self._active_user_live_context()
            resolver = getattr(self, "_resolve_live_user_timezone", None)
            if callable(resolver) and isinstance(live_ctx, Mapping):
                live_user_tz = resolver(live_ctx, static_user_tz)
        except Exception:
            live_user_tz = static_user_tz
        return resolve_authoritative_timezone(
            merged_snap,
            fallback_tz=str(live_user_tz or place.timezone or "Asia/Shanghai"),
            role_timezone_mode=self._effective_timezone_mode(),
            user_home_timezone=live_user_tz,
            place_timezone=str(place.timezone or ""),
        )

    def _close_cleared_transit_leg(self, presence: PresenceState, *, status: str = "cancelled") -> None:
        """Close the active ``itinerary_leg_id`` whenever ``presence.transit`` is cleared on sleep/host override."""
        transit = presence.transit if isinstance(presence.transit, Mapping) else None
        if not transit:
            return
        leg_id = str(transit.get("itinerary_leg_id") or "").strip()
        if not leg_id:
            return
        updated = self.storage.update_itinerary_leg_status(leg_id, status, expected="departed")
        if updated is None:
            self.storage.update_itinerary_leg_status(leg_id, status, expected="planned")

    def apply_sleep_state_change(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Real-time push receiver for ``private_companion`` sleep start/finish/interrupt events."""
        ev = dict(payload or {})
        rid, world, presence, current_place = self.resolve_active_context(
            role_id=str(ev.get("role_id") or "") or None,
            auto_advance_commute=False,
        )
        event_name = str(ev.get("event") or ev.get("action") or "").strip().lower()
        ase = ev.get("active_sleep_execution") if isinstance(ev.get("active_sleep_execution"), Mapping) else None
        if ase is not None and "resting" in ase:
            is_sleeping = bool(ase["resting"])
        elif ase is not None and "asleep" in ase:
            is_sleeping = bool(ase["asleep"])
        elif "resting" in ev:
            is_sleeping = bool(ev["resting"])
        elif "is_sleeping" in ev:
            is_sleeping = bool(ev["is_sleeping"])
        elif "asleep" in ev:
            is_sleeping = bool(ev["asleep"])
        else:
            is_sleeping = event_name in ("started", "start", "sleep_started", "sleeping")

        planned_wake_at = str(
            (ase.get("planned_wake_at") if ase else "")
            or (ase.get("wake_at") if ase else "")
            or ev.get("planned_wake_at")
            or ev.get("wake_at")
            or ""
        ).strip()
        started_at = str(
            (ase.get("started_at") if ase else "")
            or ev.get("started_at")
            or ""
        ).strip()
        kind_str = str((ase.get("kind") if ase else "") or ev.get("kind") or "sleep").strip().lower() or "sleep"

        places = self.storage.list_places(world.world_id)
        indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
        if is_sleeping:
            sleep_info = {
                "is_sleeping": True,
                "source": "push_on_sleep_state_changed",
                "confirmed_at": time.time(),
                "kind": kind_str,
                "started_at": started_at,
                "planned_wake_at": planned_wake_at,
                "reason": str(ev.get("reason") or event_name or "sleep_started"),
            }
            self._active_sleep_by_role[rid] = sleep_info
            home_place, bedroom = resolve_authoritative_home_bedroom(world, indoor_spaces, places)
            target_place = home_place or current_place
            target_room_id = bedroom.room_id if bedroom is not None else None
            room_name = bedroom.name if bedroom is not None else ""
            cached_snap = self._get_companion_snapshot_safe(role_id=rid)
            tz_snap = {
                **cached_snap,
                **{
                    k: v
                    for k, v in ev.items()
                    if k in ("timezone_policy", "effective_timezone", "effective_role_timezone", "timezone_mode", "role_timezone_mode")
                    and v
                },
            }
            eff_tz = self._resolve_role_display_timezone(target_place, snapshot=tz_snap)
            local_wake = format_wake_time_local(planned_wake_at, eff_tz)
            wake_note = f"（预计 {local_wake} 醒来）" if local_wake else ""
            status_line = f"正在{target_place.name}{f' · {room_name}' if room_name else ''}安静睡眠中{wake_note}。"
            updated = replace(
                presence,
                current_place_id=target_place.place_id,
                room_id=target_room_id,
                state="staying",
                transit=None,
                activity="安静睡眠中",
                status_line=status_line[:160],
                current_lat=target_place.lat,
                current_lng=target_place.lng,
                updated_at=utc_now_iso(),
            )
            with self.storage.transaction():
                self._close_cleared_transit_leg(presence, status="cancelled")
                self.storage.upsert_presence(updated)
            snap = self._build_snapshot_sync(
                world=world,
                presence=updated,
                place=target_place,
                scope_kind="private",
                companion_snapshot={"active_sleep_execution": {"resting": True, "planned_wake_at": planned_wake_at, "kind": kind_str}},
            )
            sse_payload = {
                "role_id": rid,
                "world_id": world.world_id,
                "status": "sleeping",
                "is_sleeping": True,
                "planned_wake_at": planned_wake_at,
                "place_id": target_place.place_id,
                "place_name": target_place.name,
                "room_id": target_room_id,
                "room_name": room_name,
                "presence": updated.to_dict(),
                "scene_snapshot": snap.to_dict(),
            }
            self._schedule_broadcast("sleep_state_changed", sse_payload)
            self._schedule_broadcast("scene_update", {"presence": updated.to_dict(), "scene_snapshot": snap.to_dict()})
            return {"accepted": True, **sse_payload}

        # Sleep finished or interrupted -> release hard sleep lock immediately!
        self._active_sleep_by_role.pop(rid, None)
        updated = presence
        if presence.activity == "安静睡眠中":
            updated = replace(
                presence,
                activity="刚醒来整理精神",
                status_line=f"刚在{current_place.name}醒来，准备开始新时段。",
                updated_at=utc_now_iso(),
            )
            self.storage.upsert_presence(updated)
        snap = self._build_snapshot_sync(
            world=world,
            presence=updated,
            place=current_place,
            scope_kind="private",
            companion_snapshot={"active_sleep_execution": {"resting": False}, "is_sleeping": False},
        )
        sse_payload = {
            "role_id": rid,
            "world_id": world.world_id,
            "status": snap.status,
            "is_sleeping": False,
            "planned_wake_at": "",
            "place_id": current_place.place_id,
            "place_name": current_place.name,
            "room_id": updated.room_id,
            "presence": updated.to_dict(),
            "scene_snapshot": snap.to_dict(),
        }
        self._schedule_broadcast("sleep_state_changed", sse_payload)
        self._schedule_broadcast("scene_update", {"presence": updated.to_dict(), "scene_snapshot": snap.to_dict()})
        return {"accepted": True, **sse_payload}

    def reconcile_authoritative_host_presence(
        self,
        *,
        role_id: str | None = None,
        snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        allow_commute: bool = True,
    ) -> dict[str, Any]:
        """Synchronously align presence place, room, activity & status_line with authoritative CEP v1 host state.

        Used on CEP v1 startup connect, real-time ``role.state_changed`` events, and periodic reconciliation.
        Respects manual overrides, co-presence, manual user commutes, hard sleep invariant, and episode locks.
        """
        eff_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_ts = eff_now.timestamp()
        rid, world, presence, current_place = self.resolve_active_context(role_id=role_id)
        presence, _ = self._maybe_expire_stale_co_present(
            presence, world=world, current_place=current_place, now_utc=eff_now
        )
        comp_snap = (
            dict(snapshot)
            if isinstance(snapshot, Mapping)
            else self._get_companion_snapshot_safe(role_id=rid)
        )
        if not comp_snap:
            return {"updated": False, "reason": "no_snapshot"}

        # Hard sleep invariant first (never overwritten by daytime routine)
        sleep_info = self._resolve_sleep_state(rid, snapshot=comp_snap, now_ts=now_ts)
        if sleep_info.get("pending"):
            return {"updated": False, "reason": "sleep_sync_pending"}
        if sleep_info["is_sleeping"]:
            places = self.storage.list_places(world.world_id)
            indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
            home_place, bedroom = resolve_authoritative_home_bedroom(world, indoor_spaces, places)
            target_place = home_place or current_place
            target_room_id = bedroom.room_id if bedroom is not None else None
            if (
                presence.current_place_id == target_place.place_id
                and presence.room_id == target_room_id
                and presence.activity == "安静睡眠中"
                and presence.state == "staying"
            ):
                return {"updated": False, "reason": "already_sleeping", "place_id": target_place.place_id, "room_id": target_room_id or ""}
            planned_wake_at = str(sleep_info.get("planned_wake_at") or "").strip()
            eff_tz = self._resolve_role_display_timezone(target_place, snapshot=comp_snap)
            local_wake = format_wake_time_local(planned_wake_at, eff_tz)
            wake_note = f"（预计 {local_wake} 醒来）" if local_wake else ""
            room_name = bedroom.name if bedroom is not None else ""
            status_line = f"正在{target_place.name}{f' · {room_name}' if room_name else ''}安静睡眠中{wake_note}。"
            updated_sleep = replace(
                presence,
                current_place_id=target_place.place_id,
                room_id=target_room_id,
                state="staying",
                transit=None,
                activity="安静睡眠中",
                status_line=status_line[:160],
                current_lat=target_place.lat,
                current_lng=target_place.lng,
                updated_at=utc_now_iso(),
            )
            with self.storage.transaction():
                self._close_cleared_transit_leg(presence, status="cancelled")
                self.storage.upsert_presence(updated_sleep)
            snap = self._build_snapshot_sync(
                world=world, presence=updated_sleep, place=target_place, scope_kind="private", companion_snapshot=comp_snap, now_utc=eff_now
            )
            self._schedule_broadcast("scene_update", {"presence": updated_sleep.to_dict(), "scene_snapshot": snap.to_dict()})
            return {"updated": True, "reason": "sleep_lock", "place_id": target_place.place_id, "room_id": target_room_id or ""}

        # Release stale persisted "安静睡眠中" label immediately when biological SSOT confirms awake
        if presence.activity == "安静睡眠中":
            presence = replace(
                presence,
                activity="刚醒来整理精神",
                status_line=f"刚在{current_place.name}醒来，准备开始新时段。",
                updated_at=utc_now_iso(),
            )
            self.storage.upsert_presence(presence)

        if presence.co_present or self.living_routine.is_manual_override_active(rid):
            return {"updated": False, "reason": "guarded"}

        # Never interrupt a manual user-requested commute; only cancel bogus autonomous commutes
        if presence.state == "commuting":
            transit_doc = presence.transit if isinstance(presence.transit, Mapping) else {}
            if not bool(transit_doc.get("is_autonomous")):
                return {"updated": False, "reason": "manual_commute_active"}

        episode_lock = extract_active_episode_lock(comp_snap, now_ts=now_ts)
        if episode_lock["locked"]:
            return {"updated": False, "reason": "active_episode_guard"}

        if not has_authoritative_host_living_state(comp_snap):
            return {"updated": False, "reason": "no_authoritative_host_state"}

        try:
            leg = active_occurrence(self.storage, world, comp_snap, eff_now)
        except (ValueError, TypeError, OverflowError):
            return {"updated": False, "reason": "invalid_or_expired_schedule"}
        authority = self.journey_receipts.authority(rid)
        places = self.storage.list_places(world.world_id)
        indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
        structured_signals = extract_structured_life_signals(comp_snap)
        proto_router = self._resolve_routine_prototype_router(rid)
        intent = classify_routine_intent(
            comp_snap,
            structured=structured_signals,
            prototype_router=proto_router,
        )
        if getattr(proto_router, "queried", False) and (
            not proto_router.allowed() or self.storage.get_presence(rid) != presence
            or self.living_routine.is_manual_override_active(rid)
        ):
            return {"updated": False, "reason": "routine_context_changed"}
        if intent is None or not intent.from_host_live:
            return {"updated": False, "reason": "no_host_live_intent"}

        target = resolve_routine_target(
            intent,
            places=places,
            indoor_spaces=indoor_spaces,
            current_place=current_place,
            current_room_id=presence.room_id,
            structured=structured_signals,
        )
        if target is None:
            return {"updated": False, "reason": "no_target"}

        target_place = target.place
        target_room = target.room
        if leg:
            target_place = next((p for p in places if p.place_id == leg["place_id"]), None)
            if not target_place:
                return {"updated": False, "reason": "place_missing"}
            space = next((s for s in indoor_spaces if s.space_id == target_place.indoor_space_id
                          and s.place_id == target_place.place_id), None)
            target_room = space.find_room(leg["room_id"]) if space else None
            if leg["status"] == "departed" or presence.transit:
                return {"updated": False, "reason": "already_commuting"}
            if leg["status"] == "arrived" and presence.current_place_id != target_place.place_id:
                return {"updated": False, "reason": "already_synced"}
            if target_place.place_id != current_place.place_id and not allow_commute:
                # On startup only an independently confirmed live position can establish
                # an arrival. An appointment alone never teleports the role.
                state = comp_snap.get("role_state")
                if (not isinstance(state, Mapping) or not state.get("location")
                        or target.place.place_id != target_place.place_id):
                    return {"updated": False, "reason": "awaiting_schedule_departure"}
        target_room_id = target_room.room_id if target_room is not None else None
        room_name = target_room.name if target_room is not None else ""

        activity_label = (
            intent.label
            or (f"在{room_name}安静活动" if room_name else f"在{target_place.name}漫步")
        )[:80]
        status_line = (
            intent.status_line
            or (f"正在{target_place.name} · {room_name} · {activity_label}" if room_name else f"正在{target_place.name} · {activity_label}")
        )[:160]

        # Cross-landmark transition -> smooth real commute animation instead of instant teleport!
        if allow_commute and target_place.place_id != current_place.place_id:
            if presence.state == "commuting":
                cur_transit = presence.transit if isinstance(presence.transit, Mapping) else {}
                if str(cur_transit.get("to_place_id") or "").strip() == target_place.place_id:
                    return {
                        "updated": False,
                        "commuting": True,
                        "reason": "already_commuting",
                        "place_id": target_place.place_id,
                        "room_id": target_room_id or "",
                    }
            if world.mode == "real" and (
                current_place.lat != 0.0
                or current_place.lng != 0.0
                or target_place.lat != 0.0
                or target_place.lng != 0.0
            ):
                needs_commute = haversine_km(current_place.lat, current_place.lng, target_place.lat, target_place.lng) > 0.05
            else:
                needs_commute = math.hypot(
                    float(target_place.canvas_x) - float(current_place.canvas_x),
                    float(target_place.canvas_y) - float(current_place.canvas_y),
                ) > 0.01

            if needs_commute:
                existing_edge = self.storage.find_edge(world.world_id, current_place.place_id, target_place.place_id)
                eff_tz = self._resolve_role_display_timezone(current_place, snapshot=comp_snap)
                dest_weather = self._resolve_host_weather_if_fresh(
                    world=world,
                    place=target_place,
                    eff_tz=eff_tz,
                    companion_snapshot=comp_snap,
                    now_utc=eff_now,
                ) or self.weather_service.get_weather_sync(
                    lat=target_place.lat,
                    lng=target_place.lng,
                    tz_name=eff_tz,
                    city=target_place.city,
                    world_mode=world.mode,
                    cache_key=f"{world.world_id}:{target_place.city or target_place.place_id}:{eff_tz}",
                    now_utc=eff_now,
                )
                tz_diff = compute_timezone_diff_hours(target_place.timezone, current_place.timezone, eff_now)
                realism = int(self.config.get("commute_realism_level", world.realism_level or 1))
                origin_local = get_local_time_info(eff_tz, eff_now)
                origin_hour_float = float(origin_local["local_dt"].hour) + float(origin_local["local_dt"].minute) / 60.0
                plan = self.routing_engine.plan_route(
                    current_place,
                    target_place,
                    edge=existing_edge,
                    world_mode=world.mode,
                    realism_level=realism,
                    weather=dest_weather,
                    timezone_diff_hours=tz_diff,
                    world_places=places,
                    local_hour=origin_hour_float,
                    persona_tags=world.tags,
                )
                transit = plan.to_transit_dict(eff_now)
                transit["journey_id"] = new_id("trip")
                transit["is_autonomous"] = True
                if target_room_id:
                    transit["target_room_id"] = target_room_id
                commute_activity = f"前往{target_place.name} · {activity_label}"[:80]
                commute_status = (
                    f"出发去{target_place.name}了（{plan.mode_label}，预计 "
                    f"{self.routing_engine.format_duration_zh(plan.duration_min)}）。"
                )[:160]
                updated_commute = replace(
                    presence,
                    current_place_id=current_place.place_id,
                    room_id=None,
                    state="commuting",
                    transit=transit,
                    activity=commute_activity,
                    status_line=commute_status,
                    current_lat=current_place.lat,
                    current_lng=current_place.lng,
                    updated_at=eff_now.isoformat(timespec="seconds"),
                )
                with self.storage.transaction():
                    if self.storage.get_presence(rid) != presence or self.journey_receipts.authority(rid) != authority:
                        return {"updated": False, "reason": "target_changed"}
                    self._persist_departure(
                        world, updated_commute, target_place, leg, scope="private", authority=authority, now_utc=now_utc,
                    )
                snap = self._build_snapshot_sync(
                    world=world,
                    presence=updated_commute,
                    place=current_place,
                    scope_kind="private",
                    companion_snapshot=comp_snap,
                    now_utc=eff_now,
                )
                ev_payload = {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "from_place_id": current_place.place_id,
                    "to_place_id": target_place.place_id,
                    "from_room_id": presence.room_id,
                    "to_room_id": target_room_id,
                    "place_name": target_place.name,
                    "room_name": room_name,
                    "schedule_label": intent.schedule_text,
                    "activity": updated_commute.activity,
                    "reason": target.reason,
                    "commuting": True,
                    "transit_mode": plan.mode,
                    "presence": updated_commute.to_dict(),
                    "scene_snapshot": snap.to_dict(),
                }
                self.publish_sse_event("routine_moved", ev_payload)
                self._schedule_broadcast(
                    "presence_tick",
                    {"presence": updated_commute.to_dict(), "scene_snapshot": snap.to_dict()},
                )
                self._schedule_broadcast(
                    "scene_update",
                    {"presence": updated_commute.to_dict(), "scene_snapshot": snap.to_dict()},
                )
                return {
                    "updated": True,
                    "commuting": True,
                    "reason": target.reason,
                    "place_id": target_place.place_id,
                    "room_id": target_room_id or "",
                    "activity": updated_commute.activity,
                    "transit_mode": plan.mode,
                }

        changed = (
            presence.current_place_id != target_place.place_id
            or (presence.room_id or "") != (target_room_id or "")
            or presence.state == "commuting"
            or (presence.activity or "") != activity_label
            or (presence.status_line or "") != status_line
        )
        if not changed and not (leg and leg["status"] == "planned"):
            return {
                "updated": False,
                "reason": "already_synced",
                "place_id": target_place.place_id,
                "room_id": target_room_id or "",
            }

        updated = replace(
            presence,
            current_place_id=target_place.place_id,
            room_id=target_room_id,
            state="staying",
            transit=None,
            activity=activity_label,
            status_line=status_line,
            current_lat=target_place.lat,
            current_lng=target_place.lng,
            updated_at=utc_now_iso(),
        )
        with self.storage.transaction():
            if self.storage.get_presence(rid) != presence or self.journey_receipts.authority(rid) != authority:
                return {"updated": False, "reason": "target_changed"}
            self._close_cleared_transit_leg(presence, status="cancelled")
            if leg and leg["status"] == "planned":
                self._check_departure_leg(leg, world, eff_now)
                self.storage.update_itinerary_leg_status(
                    leg["id"], "arrived", expected="planned",
                    extra_fields={"room_id": target_room_id or "", "arrived_at": eff_now.isoformat(timespec="seconds")},
                )
            self.storage.upsert_presence(updated)

        snap = self._build_snapshot_sync(
            world=world,
            presence=updated,
            place=target_place,
            scope_kind="private",
            companion_snapshot=comp_snap,
            now_utc=eff_now,
        )
        ev_payload = {
            "role_id": rid,
            "world_id": world.world_id,
            "from_place_id": presence.current_place_id,
            "to_place_id": target_place.place_id,
            "from_room_id": presence.room_id,
            "to_room_id": target_room_id,
            "place_name": target_place.name,
            "room_name": room_name,
            "schedule_label": intent.schedule_text,
            "activity": updated.activity,
            "reason": target.reason,
            "presence": updated.to_dict(),
            "scene_snapshot": snap.to_dict(),
        }
        self.publish_sse_event("routine_moved", ev_payload)
        self._schedule_broadcast(
            "scene_update",
            {"presence": updated.to_dict(), "scene_snapshot": snap.to_dict()},
        )
        return {
            "updated": True,
            "reason": target.reason,
            "place_id": target_place.place_id,
            "room_id": target_room_id or "",
            "activity": updated.activity,
        }

    def _load_world_topology_sync(self, world_id: str) -> tuple[list[PlaceNode], list[IndoorSpace]]:
        return (
            self.storage.list_places(world_id),
            self.storage.list_indoor_spaces(world_id),
        )

    # --------------------------------------- Zero-Token Living Routine Engine
    @role_scoped
    async def sync_living_routine(
        self,
        *,
        role_id: str | None = None,
        force: bool = False,
        snapshot_override: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Inspect companion schedule/sleep/mood snapshot and smoothly move rooms/landmarks (0 LLM calls).

        Enforces the Hard Sleep Invariant FIRST, and respects manual overrides, active commutes,
        and co-presence cooldowns while awake.
        """
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context, role_id=role_id
        )
        if not self.living_routine.should_check(rid, force=force):
            return {"checked": False, "moved": False, "reason": "throttled"}

        eff_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_ts = eff_now.timestamp()

        # 0. Auto-release stale co_present locks once heartbeat TTL has elapsed
        presence, _co_released = await asyncio.to_thread(
            self._maybe_expire_stale_co_present,
            presence,
            world=world,
            current_place=current_place,
            now_utc=eff_now,
        )

        # 1. Fetch schedule/activity/sleep snapshot FIRST so Hard Sleep Invariant supersedes everything!
        comp_snap: Mapping[str, Any] | None = snapshot_override
        if comp_snap is None:
            comp_snap = await asyncio.to_thread(self._get_companion_snapshot_safe, role_id=rid)
        if not isinstance(comp_snap, Mapping):
            comp_snap = {}
        else:
            comp_snap = dict(comp_snap)

        # 2. HARD SLEEP INVARIANT: while sleeping, ALWAYS settle cleanly at home_place + bedroom
        # (matching push apply_sleep_state_change — supersedes co_present/manual_override!)
        # with status="sleeping" + planned_wake_at, and disable organic_indoor_stroll!
        sleep_info = self._resolve_sleep_state(rid, snapshot=comp_snap, now_ts=now_ts)
        if sleep_info.get("pending"):
            return {"checked": True, "moved": False, "reason": "sleep_sync_pending"}
        if sleep_info["is_sleeping"]:
            places, indoor_spaces = await asyncio.to_thread(
                self._load_world_topology_sync, world.world_id
            )
            home_place, bedroom = resolve_authoritative_home_bedroom(world, indoor_spaces, places)
            target_place = home_place or current_place
            target_room_id = bedroom.room_id if bedroom is not None else None
            room_name = bedroom.name if bedroom is not None else ""
            planned_wake_at = str(sleep_info.get("planned_wake_at") or "").strip()

            already_settled = (
                presence.current_place_id == target_place.place_id
                and presence.room_id == target_room_id
                and presence.state == "staying"
                and presence.transit is None
                and presence.activity == "安静睡眠中"
            )
            if already_settled:
                return {
                    "checked": True,
                    "moved": False,
                    "reason": "already_sleeping_at_home_bedroom",
                    "status": "sleeping",
                    "planned_wake_at": planned_wake_at,
                    "place_id": target_place.place_id,
                    "place_name": target_place.name,
                    "room_id": target_room_id,
                    "room_name": room_name,
                }

            eff_tz = self._resolve_role_display_timezone(target_place, snapshot=comp_snap)
            local_wake = format_wake_time_local(planned_wake_at, eff_tz)
            wake_note = f"（预计 {local_wake} 醒来）" if local_wake else ""
            status_line = f"正在{target_place.name}{f' · {room_name}' if room_name else ''}安静睡眠中{wake_note}。"
            updated_sleep = replace(
                presence,
                current_place_id=target_place.place_id,
                room_id=target_room_id,
                state="staying",
                transit=None,
                activity="安静睡眠中",
                status_line=status_line[:160],
                current_lat=target_place.lat,
                current_lng=target_place.lng,
                updated_at=utc_now_iso(),
            )
            def _commit_sleep_sync():
                with self.storage.transaction():
                    self._close_cleared_transit_leg(presence, status="cancelled")
                    self.storage.upsert_presence(updated_sleep)

            await asyncio.to_thread(_commit_sleep_sync)
            sleep_snap = await self._build_snapshot_async(
                world=world,
                presence=updated_sleep,
                place=target_place,
                scope_kind="private",
                companion_snapshot=comp_snap,
                now_utc=eff_now,
            )
            sleep_payload = {
                "role_id": rid,
                "world_id": world.world_id,
                "from_place_id": presence.current_place_id,
                "to_place_id": target_place.place_id,
                "from_room_id": presence.room_id,
                "to_room_id": target_room_id,
                "place_id": target_place.place_id,
                "place_name": target_place.name,
                "room_id": target_room_id,
                "room_name": room_name,
                "status": "sleeping",
                "is_sleeping": True,
                "planned_wake_at": planned_wake_at,
                "activity": updated_sleep.activity,
                "reason": sleep_info.get("reason") or "hard_sleep_lock",
                "presence": updated_sleep.to_dict(),
                "scene_snapshot": sleep_snap.to_dict(),
            }
            self.publish_sse_event("routine_moved", sleep_payload)
            self._schedule_broadcast(
                "scene_update",
                {"presence": updated_sleep.to_dict(), "scene_snapshot": sleep_snap.to_dict()},
            )
            return {"checked": True, "moved": True, **sleep_payload}

        # 3. Detect live mood shifts (0 LLM calls) and emit mood_updated SSE
        live_mood = await asyncio.to_thread(self._resolve_live_mood, rid)
        if live_mood and not self._manual_mood_override:
            sig = (str(live_mood.get("mood") or ""), str(live_mood.get("mood_label") or ""))
            prev_sig = self._last_mood_signature.get(rid)
            self._last_mood_signature[rid] = sig
            if prev_sig is not None and prev_sig != sig:
                self.publish_sse_event(
                    "mood_updated",
                    {
                        "role_id": rid,
                        "mood": live_mood.get("mood") or "calm",
                        "mood_label": live_mood.get("mood_label") or "平静",
                        "mood_summary": live_mood.get("mood_summary") or "",
                        "mood_axes": live_mood.get("mood_axes") or {},
                        "source": live_mood.get("source") or "companion_live",
                        "synced": True,
                        "manual_override": False,
                    },
                )
                mood_snap = await self._build_snapshot_async(
                    world=world, presence=presence, place=current_place, scope_kind="private"
                )
                await self._maybe_trigger_auto_scene_art(
                    role_id=rid,
                    place_id=current_place.place_id,
                    snapshot=mood_snap,
                    reason="mood_transition",
                    scope="private",
                )

        # 3b. ACTIVE EPISODE GUARD (mirrors Hard Sleep Invariant):
        # When an active locked dialogue/life episode (e.g. meal:anticipating / meal:active with
        # soft_lock_until > now) is present, NEVER stroll to another room or push a conflicting
        # mode="override" busy update to private_companion!
        episode_lock = extract_active_episode_lock(comp_snap, now_ts=now_ts)
        if episode_lock["locked"]:
            return {
                "checked": True,
                "moved": False,
                "reason": "active_episode_guard",
                "episode_domain": episode_lock["domain"],
                "episode_phase": episode_lock["phase"],
                "episode_label": episode_lock["label"],
                "soft_lock_until": episode_lock["soft_lock_until"],
            }

        # 4. Gate living routine when connected via CEP v2 without ``role_context.read`` authorization
        #    (NEVER fabricate organic_indoor_stroll while awaiting cottage sync authorization!)
        companion_auth_pending = (
            not (isinstance(snapshot_override, Mapping) and snapshot_override.get("connected"))
            and not bool(comp_snap.get("connected"))
            and self._companion_context_pending_authorization()
        )
        if companion_auth_pending:
            return {"checked": True, "moved": False, "reason": "companion_authorization_pending"}

        # 4b. Gate living routine when an active arrived companion_schedule leg already owns this time slot
        #    (unless host role_state explicitly places the character in a different room/activity!)
        host_owns_live = has_authoritative_host_living_state(comp_snap)
        try:
            arrived_legs = await asyncio.to_thread(
                self.storage.list_itinerary_legs, world.world_id, rid, statuses=("arrived",)
            )
            for aleg in arrived_legs:
                if str(aleg.get("source") or "").strip().lower() != "companion_schedule":
                    continue
                if str(aleg.get("place_id") or "").strip() != current_place.place_id:
                    continue
                aleg_room = str(aleg.get("room_id") or "").strip()
                if aleg_room and aleg_room != (presence.room_id or ""):
                    continue
                if host_owns_live:
                    # Allow host live role_state.location / active_calendar_item room resolution to run!
                    continue
                end = self._parse_iso_utc(aleg.get("activity_ends_at"))
                ref_dt = self._parse_iso_utc(aleg.get("arrived_at") or aleg.get("planned_arrive_at"))
                dwell_min = max(5, int(aleg.get("dwell_minutes") or 45))
                if (end and eff_now < end) or (not end and (not ref_dt or eff_now < ref_dt + timedelta(minutes=dwell_min))):
                    return {
                        "checked": True,
                        "moved": False,
                        "reason": "active_schedule_leg_owns_slot",
                        "leg_id": aleg.get("id"),
                        "place_id": current_place.place_id,
                    }
        except Exception as exc:
            diagnostics.logger.debug("Active schedule leg ownership check skipped: %s", type(exc).__name__)

        # Merge fresh <pc_meta> room_hint pushed from private_companion if snapshot lacks one
        pushed_entry = self._pushed_room_hints.get(rid)
        if pushed_entry is not None:
            p_hint, p_ts = pushed_entry
            if (time.monotonic() - p_ts) <= 1800.0:
                if not comp_snap.get("room_hint") and p_hint.get("room"):
                    comp_snap["room_hint"] = dict(p_hint)
            else:
                self._pushed_room_hints.pop(rid, None)
        if not comp_snap:
            return {"checked": True, "moved": False, "reason": "no_snapshot"}

        places, indoor_spaces = await asyncio.to_thread(
            self._load_world_topology_sync, world.world_id
        )
        structured_signals = extract_structured_life_signals(comp_snap)
        proto_router = self._resolve_routine_prototype_router(rid)
        live_intent = None
        if (presence.state != "commuting" and not presence.co_present
                and not self.living_routine.is_manual_override_active(rid)):
            if proto_router is None:
                live_intent = classify_routine_intent(comp_snap, structured=structured_signals)
            else:
                live_intent = await asyncio.to_thread(
                    classify_routine_intent, comp_snap, structured=structured_signals,
                    prototype_router=proto_router,
                )
                if getattr(proto_router, "queried", False) and (
                    not proto_router.allowed()
                    or await asyncio.to_thread(self.storage.get_presence, rid) != presence
                ):
                    return {"checked": True, "moved": False, "reason": "routine_context_changed"}
        decision = self.living_routine.evaluate(
            role_id=rid,
            snapshot=comp_snap,
            presence_state=presence.state,
            co_present=bool(presence.co_present),
            places=places,
            indoor_spaces=indoor_spaces,
            current_place=current_place,
            current_room_id=presence.room_id,
            structured=structured_signals,
            prepared_intent=live_intent,
        ) if live_intent else None
        if decision is None:
            # If already in the exact target place & room, still refresh stale generic activity/status_line
            # from authoritative host active_calendar_item / role_state.busy!
            if (
                host_owns_live
                and presence.state != "commuting"
                and not presence.co_present
                and not self.living_routine.is_manual_override_active(rid)
            ):
                if live_intent is not None and live_intent.from_host_live:
                    next_act = (live_intent.label or presence.activity)[:80]
                    next_line = (live_intent.status_line or presence.status_line)[:160]
                    if (next_act and next_act != presence.activity) or (next_line and next_line != presence.status_line):
                        updated_copy = replace(
                            presence,
                            activity=next_act,
                            status_line=next_line,
                            updated_at=utc_now_iso(),
                        )
                        await asyncio.to_thread(self.storage.upsert_presence, updated_copy)
                        copy_snap = await self._build_snapshot_async(
                            world=world,
                            presence=updated_copy,
                            place=current_place,
                            scope_kind="private",
                            companion_snapshot=comp_snap,
                            now_utc=eff_now,
                        )
                        self._schedule_broadcast(
                            "scene_update",
                            {"presence": updated_copy.to_dict(), "scene_snapshot": copy_snap.to_dict()},
                        )
                        return {
                            "checked": True,
                            "moved": False,
                            "reason": "host_activity_refreshed",
                            "activity": updated_copy.activity,
                            "presence": updated_copy.to_dict(),
                        }
                # NEVER randomly stroll rooms while host authoritatively owns location/calendar/busy!
                return {"checked": True, "moved": False, "reason": "host_authoritative_settled"}

            # Between agenda items at a multi-room indoor space, allow gentle organic room-to-room strolling
            # (STRICTLY disabled whenever sleeping, under active_episode_guard, or host-authoritative!)
            if (
                not force
                and not host_owns_live
                and not companion_auth_pending
                and not sleep_info["is_sleeping"]
                and not episode_lock["locked"]
                and bool(self.config.get("autonomous_itinerary_enabled", True))
                and presence.state != "commuting"
                and not presence.co_present
                and not self.living_routine.is_manual_override_active(rid)
                and self.living_routine.should_stroll_indoor(rid)
            ):
                indoor = await asyncio.to_thread(self._resolve_indoor_for_place, world.world_id, current_place)
                tz_info = get_local_time_info(self._resolve_role_display_timezone(current_place, snapshot=comp_snap), eff_now)
                next_rm = pick_organic_indoor_room(
                    space=indoor,
                    current_room_id=presence.room_id,
                    local_hour=int(tz_info["local_dt"].hour),
                    mood=live_mood,
                    is_sleeping=False,
                    structured=structured_signals,
                )
                if next_rm is not None:
                    updated_stroll = replace(
                        presence,
                        room_id=next_rm.room_id,
                        activity=f"在{next_rm.name}小憩"[:80],
                        status_line=f"顺手踱步来到{next_rm.name}，换个角落放松一下。"[:160],
                        updated_at=utc_now_iso(),
                    )
                    await asyncio.to_thread(self.storage.upsert_presence, updated_stroll)
                    stroll_snap = await self._build_snapshot_async(
                        world=world, presence=updated_stroll, place=current_place, scope_kind="private"
                    )
                    stroll_payload = {
                        "role_id": rid,
                        "world_id": world.world_id,
                        "from_place_id": current_place.place_id,
                        "to_place_id": current_place.place_id,
                        "from_room_id": presence.room_id,
                        "to_room_id": next_rm.room_id,
                        "place_name": current_place.name,
                        "room_name": next_rm.name,
                        "activity": updated_stroll.activity,
                        "reason": "organic_indoor_stroll",
                        "presence": updated_stroll.to_dict(),
                        "scene_snapshot": stroll_snap.to_dict(),
                    }
                    self.publish_sse_event("routine_moved", stroll_payload)
                    self._schedule_broadcast(
                        "scene_update",
                        {"presence": updated_stroll.to_dict(), "scene_snapshot": stroll_snap.to_dict()},
                    )
                    self._schedule_host_presence_notify(
                        action="indoor_stroll",
                        role_id=rid,
                        world_id=world.world_id,
                        place_id=current_place.place_id,
                        place_name=current_place.name,
                        room_id=next_rm.room_id,
                        room_name=next_rm.name,
                        activity=updated_stroll.activity,
                        co_present=False,
                    )
                    return {"checked": True, "moved": True, **stroll_payload}
            return {"checked": True, "moved": False, "reason": "no_change_or_guarded"}

        from_place_id = presence.current_place_id
        from_room_id = presence.room_id
        target_place = decision.place
        target_room = decision.room
        target_room_id = target_room.room_id if target_room is not None else None
        room_name = target_room.name if target_room is not None else ""

        activity_label = decision.intent.label or (
            f"在{room_name}安静活动" if room_name else f"在{target_place.name}漫步"
        )

        # Cross-place routine move -> initiate REAL commute via start_travel(is_autonomous=True), NEVER teleport!
        if target_place.place_id != current_place.place_id:
            travel_res = await self.start_travel(
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "to_place_id": target_place.place_id,
                    "activity": f"按作息前往{target_place.name} · {activity_label}"[:80],
                    "is_autonomous": True,
                    "target_room_id": target_room_id or "",
                }
            )
            commute_payload = {
                "role_id": rid,
                "world_id": world.world_id,
                "from_place_id": from_place_id,
                "to_place_id": target_place.place_id,
                "from_room_id": from_room_id,
                "to_room_id": target_room_id,
                "place_name": target_place.name,
                "room_name": room_name,
                "schedule_label": decision.intent.schedule_text,
                "activity": activity_label[:80],
                "reason": decision.reason,
                "commuting": True,
                "presence": travel_res.get("presence"),
                "scene_snapshot": travel_res.get("scene_snapshot"),
            }
            self.publish_sse_event("routine_moved", commute_payload)
            tr_info = ((travel_res.get("presence") or {}).get("transit") or {}) if isinstance(travel_res, Mapping) else {}
            self._schedule_host_presence_notify(
                action="routine_departed",
                role_id=rid,
                world_id=world.world_id,
                place_id=target_place.place_id,
                place_name=target_place.name,
                to_place_id=target_place.place_id,
                to_place_name=target_place.name,
                transit_mode=str(tr_info.get("mode") or ""),
                transit_mode_label=str(tr_info.get("mode_label") or ""),
                eta_minutes=tr_info.get("eta_minutes"),
                room_id=target_room_id or "",
                room_name=room_name,
                activity=activity_label[:80],
                co_present=False,
            )
            return {
                "checked": True,
                "moved": True,
                **commute_payload,
            }

        # Same-place indoor room transition -> smooth room stroll
        status_line = (
            decision.intent.status_line
            or (
                f"正在{room_name} · {activity_label}"
                if room_name
                else f"正在{target_place.name} · {activity_label}"
            )
        )
        updated = replace(
            presence,
            current_place_id=target_place.place_id,
            room_id=target_room_id,
            state="staying",
            activity=activity_label[:80],
            status_line=status_line[:160],
            current_lat=target_place.lat,
            current_lng=target_place.lng,
            transit=None,
            updated_at=utc_now_iso(),
        )
        def commit_indoor():
            with self.storage.transaction():
                if self.storage.get_presence(rid) != presence or self.living_routine.is_manual_override_active(rid):
                    return False
                self._close_cleared_transit_leg(presence, status="cancelled")
                self.storage.upsert_presence(updated)
                return True

        if not await asyncio.to_thread(commit_indoor):
            return {"checked": True, "moved": False, "reason": "presence_changed"}
        snapshot = await self._build_snapshot_async(
            world=world,
            presence=updated,
            place=target_place,
            scope_kind="private",
            companion_snapshot=comp_snap,
            now_utc=eff_now,
        )
        event_payload = {
            "role_id": rid,
            "world_id": world.world_id,
            "from_place_id": from_place_id,
            "to_place_id": target_place.place_id,
            "from_room_id": from_room_id,
            "to_room_id": target_room_id,
            "place_name": target_place.name,
            "room_name": room_name,
            "schedule_label": decision.intent.schedule_text,
            "activity": updated.activity,
            "reason": decision.reason,
            "presence": updated.to_dict(),
            "scene_snapshot": snapshot.to_dict(),
        }
        self.publish_sse_event("routine_moved", event_payload)
        self._schedule_broadcast(
            "scene_update",
            {"presence": updated.to_dict(), "scene_snapshot": snapshot.to_dict()},
        )
        self._schedule_host_presence_notify(
            action="routine_room_moved",
            role_id=rid,
            world_id=world.world_id,
            place_id=target_place.place_id,
            place_name=target_place.name,
            room_id=target_room_id or "",
            room_name=room_name,
            activity=updated.activity,
            co_present=False,
        )
        auto_scene_art = await self._maybe_trigger_auto_scene_art(
            role_id=rid,
            place_id=target_place.place_id,
            snapshot=snapshot,
            reason="routine_transition",
            scope="private",
        )
        return {
            "checked": True,
            "moved": True,
            **event_payload,
            **({"auto_scene_art": auto_scene_art} if auto_scene_art is not None else {}),
        }
