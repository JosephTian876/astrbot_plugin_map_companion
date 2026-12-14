"""Presence sub-helper: autonomous & custom multi-stop itineraries and their advancement.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from ..living_routine import extract_structured_life_signals, synthesize_autonomous_daily_itinerary
from ..host_calendar import CalendarBatch, commit_calendar, resolve_entries
from ..sleep_sync import (
    extract_active_episode_lock,
    has_authoritative_companion_agenda,
    has_authoritative_host_living_state,
    is_within_unscheduled_daytime_gap,
    map_schedule_item_to_place,
)
from ..weather_service import get_local_time_info
from ..world_models import new_id, utc_now_iso
from .base import MapServiceBase


class PresenceItineraryMixin(MapServiceBase):
    """Presence sub-helper: autonomous & custom multi-stop itineraries and their advancement."""

    # ---------------------------------------- Schedule & Autonomous Itinerary Support
    def _enrich_itinerary_legs(self, world_id: str, legs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        places = {p.place_id: p for p in self.storage.list_places(world_id)}
        room_names: dict[tuple[str, str], str] = {}
        for sp in self.storage.list_indoor_spaces(world_id):
            for rm in sp.rooms:
                room_names[(sp.place_id, rm.room_id)] = rm.name
        enriched: list[dict[str, Any]] = []
        for leg in legs:
            p = places.get(leg["place_id"])
            enriched.append(
                {
                    **leg,
                    "place_name": p.name if p else leg["place_id"],
                    "place_city": p.city if p else "",
                    "place_kind": p.kind if p else "landmark",
                    "room_name": room_names.get((leg["place_id"], leg.get("room_id") or ""), ""),
                }
            )
        return enriched

    def get_itinerary(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        rid, world, presence, place = self.resolve_active_context(
            role_id=role_id, world_id=world_id, auto_advance_commute=False,
        )
        eff_tz = self._resolve_role_display_timezone(place)
        tz_info = get_local_time_info(eff_tz)
        today_start_utc = (
            tz_info["local_dt"]
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .astimezone(timezone.utc)
            .isoformat(timespec="seconds")
        )
        with self.storage.transaction():
            revision, count = self.storage.itinerary_revision(world.world_id, rid)
            legs = self.storage.list_itinerary_legs(
                world.world_id, rid, limit=48, since_iso=today_start_utc
            )
            if not legs:
                legs = self.storage.list_itinerary_legs(world.world_id, rid, limit=30)
        return {
            "ok": True,
            "role_id": rid,
            "world_id": world.world_id,
            "plan_revision": revision,
            "cancelable_count": count,
            "current_place_id": place.place_id,
            "current_place_name": place.name,
            "presence_state": presence.state,
            "co_present": bool(presence.co_present),
            "manual_override_active": self.living_routine.is_manual_override_active(rid),
            "autonomous_itinerary_enabled": bool(self.config.get("autonomous_itinerary_enabled", True)),
            "legs": self._enrich_itinerary_legs(world.world_id, legs),
        }

    def commit_schedule_items(
        self, role_id: str, items: list[dict[str, Any]], *, calendar=None, still_current=None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Reconcile one host calendar, without replacing manual or another date's plans."""
        rid = self.resolve_canonical_role_id(role_id)
        owner = self.private_owner(rid)
        active = self.storage.get_presence(rid)
        world = self.storage.get_world(active.world_id) if active else None
        if not world or not owner or world.role_id != rid or not isinstance(items, list):
            return {"accepted": False, "planned_legs": 0, "reason": "calendar_target_unavailable"}
        place = self.storage.get_place(world.world_id, active.current_place_id)
        if not place:
            return {"accepted": False, "planned_legs": 0, "reason": "calendar_place_unavailable"}
        now = now_utc or datetime.now(timezone.utc)
        try:
            batch = CalendarBatch.parse(
                calendar or {}, now=now, default_timezone=place.timezone or "Asia/Shanghai",
            )
            changes = resolve_entries(
                items, batch, world=world, places=self.storage.list_places(world.world_id),
                spaces=self.storage.list_indoor_spaces(world.world_id), owner=owner, now=now,
                router=self._resolve_routine_prototype_router() if items else None,
            )
            result = commit_calendar(
                self.storage, world, batch, changes, owner=owner, still_current=still_current,
            )
        except (ValueError, TypeError, OverflowError) as exc:
            return {"accepted": False, "planned_legs": 0, "reason": "invalid_calendar",
                    "error_type": type(exc).__name__}
        result["legs"] = self._enrich_itinerary_legs(world.world_id, result["legs"])
        if result.get("changed"):
            self.publish_sse_event("itinerary_updated", self.get_itinerary(role_id=rid, world_id=world.world_id))
        return result

    async def plan_autonomous_itinerary(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        force: bool = False,
        now_utc: datetime | None = None,
        local_hour: int | None = None,
        snapshot_override: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Organically synthesize a 2-4 stop daily itinerary from landmarks, time, weather, mood & sleep."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context, role_id=role_id, world_id=world_id
        )
        presence, _co_released = await asyncio.to_thread(
            self._maybe_expire_stale_co_present,
            presence,
            world=world,
            current_place=current_place,
            now_utc=now,
        )
        if not force and not bool(self.config.get("autonomous_itinerary_enabled", True)):
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {**cur, "planned": False, "reason": "disabled"}
        if not force and (presence.co_present or presence.state == "commuting" or self.living_routine.is_manual_override_active(rid)):
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {**cur, "planned": False, "reason": "guarded"}

        comp_snap: Mapping[str, Any] | None = snapshot_override
        if comp_snap is None:
            comp_snap = await asyncio.to_thread(self._get_companion_snapshot_safe, role_id=rid)

        # HARD SLEEP INVARIANT: while sleeping, plan_autonomous_itinerary NEVER plans outings!
        sleep_info = self._resolve_sleep_state(rid, snapshot=comp_snap, now_ts=now.timestamp())
        if sleep_info["is_sleeping"]:
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {
                **cur,
                "planned": False,
                "reason": "sleeping",
                "status": "sleeping",
                "planned_wake_at": sleep_info.get("planned_wake_at", ""),
                "legs": [],
            }

        # When connected host owns active today_calendar_items / active_calendar_item OR non-empty
        # role_state.location/busy, NEVER let autonomous_daily hijack current location with fake outings!
        host_today_items = (
            comp_snap.get("today_calendar_items")
            if isinstance(comp_snap, Mapping)
            else None
        )
        has_host_calendar_items = bool(
            isinstance(host_today_items, (list, tuple))
            and any(isinstance(it, Mapping) for it in host_today_items)
        )
        host_authoritative = (
            has_host_calendar_items
            or has_authoritative_host_living_state(comp_snap)
            or (
                has_authoritative_companion_agenda(comp_snap)
                and not is_within_unscheduled_daytime_gap(comp_snap, now_ts=now.timestamp())
            )
        )
        if not force and host_authoritative:
            await asyncio.to_thread(self.storage.cancel_unfinished_autonomous_legs, world.world_id, rid)
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {
                **cur,
                "planned": False,
                "reason": "companion_agenda_authoritative",
            }

        existing = await asyncio.to_thread(
            self.storage.list_itinerary_legs, world.world_id, rid, statuses=("planned", "departed")
        )
        if existing and not force:
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {**cur, "planned": False, "reason": "already_planned"}

        eff_tz = self._resolve_role_display_timezone(current_place, snapshot=comp_snap)
        tz_info = get_local_time_info(eff_tz, now)
        eff_local_hour = int(local_hour) if local_hour is not None else int(tz_info["local_dt"].hour)
        day_key = tz_info["local_dt"].strftime("%Y-%m-%d")

        def _load_plan_inputs_sync():
            l_mood = self._resolve_live_mood(rid) or (
                comp_snap.get("mood")
                if isinstance(comp_snap, Mapping) and isinstance(comp_snap.get("mood"), Mapping)
                else None
            )
            w = self.weather_service.get_weather_sync(
                lat=current_place.lat,
                lng=current_place.lng,
                tz_name=eff_tz,
                city=current_place.city,
                world_mode=world.mode,
                cache_key=f"{world.world_id}:{current_place.city or current_place.place_id}:{eff_tz}",
            )
            pls = self.storage.list_places(world.world_id)
            sps = self.storage.list_indoor_spaces(world.world_id)
            return l_mood, w, pls, sps

        live_mood, weather, places, indoor_spaces = await asyncio.to_thread(_load_plan_inputs_sync)

        synthesized = synthesize_autonomous_daily_itinerary(
            world_id=world.world_id,
            role_id=rid,
            places=places,
            indoor_spaces=indoor_spaces,
            current_place=current_place,
            now_utc=now,
            local_hour=eff_local_hour,
            weather=weather,
            mood=live_mood,
            companion_snapshot=comp_snap,
            structured=extract_structured_life_signals(comp_snap),
            max_stops=4,
            allow_upcoming_day_if_night=bool(force),
        )
        self.living_routine.mark_auto_plan_day(rid, day_key)
        if not synthesized:
            cur = await asyncio.to_thread(self.get_itinerary, role_id=rid, world_id=world.world_id)
            return {**cur, "planned": False, "reason": "no_stops"}

        def _save_and_get_sync() -> dict[str, Any]:
            self.storage.replace_planned_itinerary_legs(
                world.world_id,
                rid,
                synthesized,
                source="autonomous_daily" if not force else None,
            )
            return self.get_itinerary(role_id=rid, world_id=world.world_id)

        res = await asyncio.to_thread(_save_and_get_sync)
        self.publish_sse_event("itinerary_updated", res)
        return {**res, "planned": True}

    async def plan_itinerary(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Plan either explicit multi-stop legs (from LLM tool / API) or trigger autonomous daily planning."""
        req = dict(payload or {})
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context,
            role_id=req.get("role_id"),
            world_id=req.get("world_id"),
        )
        raw_legs = req.get("legs")
        if isinstance(raw_legs, str) and raw_legs.strip():
            try:
                raw_legs = json.loads(raw_legs)
            except Exception as exc:
                raise ValueError(f"legs_json 解析失败：{exc}") from exc

        if not isinstance(raw_legs, list) or not raw_legs:
            return await self.plan_autonomous_itinerary(
                role_id=rid,
                world_id=world.world_id,
                force=True,
            )

        places = await asyncio.to_thread(self.storage.list_places, world.world_id)
        by_id = {p.place_id: p for p in places}
        by_name = {p.name.strip().lower(): p for p in places}
        source = str(req.get("source") or "llm_tool").strip().lower()
        if source not in ("companion_schedule", "autonomous_daily", "llm_tool", "user_queue"):
            source = "llm_tool"

        now = datetime.now(timezone.utc)
        cursor = now + timedelta(minutes=2)
        built: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_legs, start=1):
            if not isinstance(item, Mapping):
                continue
            pid = str(item.get("place_id") or "").strip()
            pname = str(item.get("place_name") or item.get("name") or "").strip()
            target = by_id.get(pid)
            if target is None and pname:
                low = pname.lower()
                target = by_name.get(low) or next((p for p in places if low in p.name.lower()), None)
            if target is None:
                continue

            depart_dt = self._parse_iso_utc(str(item.get("planned_depart_at") or item.get("depart_at") or ""))
            if depart_dt is None:
                in_mins = item.get("depart_in_minutes")
                if in_mins is not None:
                    depart_dt = now + timedelta(minutes=max(0, int(in_mins)))
                else:
                    depart_dt = cursor
            dwell_min = max(10, min(480, int(item.get("dwell_minutes") or 45)))
            mode = str(item.get("transit_mode") or item.get("mode") or "walk").strip().lower() or "walk"
            arrive_dt = self._parse_iso_utc(str(item.get("planned_arrive_at") or "")) or (
                depart_dt + timedelta(minutes=12)
            )
            built.append(
                {
                    "id": str(item.get("id") or new_id("leg")),
                    "world_id": world.world_id,
                    "role_id": rid,
                    "seq": idx,
                    "place_id": target.place_id,
                    "room_id": str(item.get("room_id") or "").strip(),
                    "title": str(item.get("title") or f"前往{target.name}").strip()[:120],
                    "detail": str(item.get("detail") or item.get("note") or "").strip()[:240],
                    "transit_mode": mode,
                    "planned_depart_at": depart_dt.isoformat(timespec="seconds"),
                    "planned_arrive_at": arrive_dt.isoformat(timespec="seconds"),
                    "dwell_minutes": dwell_min,
                    "status": "planned",
                    "source": source,
                }
            )
            cursor = arrive_dt + timedelta(minutes=dwell_min)

        if not built:
            raise ValueError("未能匹配到当前世界的有效目的地，请检查地标名称或 place_id。")

        def _save_explicit_sync() -> dict[str, Any]:
            self.storage.replace_planned_itinerary_legs(world.world_id, rid, built)
            return self.get_itinerary(role_id=rid, world_id=world.world_id)

        res = await asyncio.to_thread(_save_explicit_sync)
        self.publish_sse_event("itinerary_updated", res)
        return {**res, "planned": True}

    def cancel_itinerary(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("请指定要取消的行程。")
        for key in ("role_id", "world_id", "leg_id", "id", "plan_revision", "action"):
            if key in payload and (not isinstance(payload[key], str) or not payload[key].strip()):
                raise ValueError("取消行程的目标字段无效。")
        for key in ("all", "clear_only"):
            if key in payload and type(payload[key]) is not bool:
                raise ValueError("请明确确认取消范围。")
        ids = {str(payload[k]).strip() for k in ("id", "leg_id") if k in payload}
        leg_id = next(iter(ids), None)
        action = str(payload.get("action") or ("single" if leg_id else "")).strip()
        flags = {payload[k] for k in ("all", "clear_only") if k in payload}
        if not action and flags == {True}:
            action = "all"
        if len(ids) > 1 or action not in ("single", "all") or (action == "single") != bool(leg_id):
            raise ValueError("请明确选择取消单站或清空全部行程。")
        if flags and flags != {action == "all"}:
            raise ValueError("取消范围不一致。")
        revision = str(payload.get("plan_revision") or "").strip()
        if not leg_id and not (revision and payload.get("world_id") and payload.get("role_id")):
            raise ValueError("请刷新行程，确认当前角色、世界和计划版本后再清空。")
        rid = str(payload.get("role_id") or self._scoped_role_id() or self._primary_role_id()).strip()
        rid = self._role_aliases().get(rid, rid)
        with self.storage.transaction():
            presence = self.storage.get_presence(rid)
            world_id = str(payload.get("world_id") or (presence.world_id if presence else "")).strip()
            world = self.storage.get_world(world_id)
            if not world or world.role_id != rid or not self.private_owner(rid):
                raise ValueError("当前角色或世界不可用。")
            current, _ = self.storage.itinerary_revision(world_id, rid)
            if revision and revision != current:
                raise ValueError("行程已有变化，请刷新后重新确认。")
            if leg_id:
                leg = self.storage.get_itinerary_leg(leg_id)
                if not leg or leg["role_id"] != rid or leg["world_id"] != world_id:
                    raise ValueError("当前行程中没有该站。")
            cancelled = self.storage.cancel_itinerary_legs(world_id, rid, leg_id=leg_id)
            transit = presence.transit if presence and presence.world_id == world_id else None
            active_id = str((transit or {}).get("itinerary_leg_id") or "")
            if cancelled and active_id and (not leg_id or active_id == leg_id):
                linked = self.storage.get_itinerary_leg(active_id)
                if linked and linked["status"] == "cancelled" and linked["world_id"] == world_id and linked["role_id"] == rid:
                    origin = self.storage.get_place(world_id, presence.current_place_id)
                    self.storage.upsert_presence(replace(
                        presence, state="co_present" if presence.co_present else "staying", transit=None,
                        activity="行程已取消", status_line="已取消本段行程。", updated_at=utc_now_iso(),
                        current_lat=origin.lat if origin else presence.current_lat,
                        current_lng=origin.lng if origin else presence.current_lng,
                    ))
            res = self.get_itinerary(role_id=rid, world_id=world_id)
        if cancelled:
            self.publish_sse_event("itinerary_updated", res)
        return {**res, "cancelled": cancelled}

    def _check_departure_leg(self, leg, world, when, *, expected_revision=""):
        current = self.storage.get_itinerary_leg(leg["id"])
        if (not current or current != leg or current["world_id"] != world.world_id or current["role_id"] != world.role_id
                or current["status"] != "planned"):
            raise ValueError("行程已变更，请重新确认。")
        if expected_revision and self.storage.itinerary_revision(world.world_id, world.role_id)[0] != expected_revision:
            raise ValueError("计划版本已更新，请重新确认。")
        ends = self._parse_iso_utc(current.get("activity_ends_at"))
        if current["source"] == "companion_schedule" and ends and when >= ends:
            raise ValueError("该日程已经结束，无法再次出发。")
        place = self.storage.get_place(world.world_id, current["place_id"])
        if not place:
            raise ValueError("目的地已变更，请重新确认。")
        rid = current["room_id"]
        if rid:
            space = self.storage.get_indoor_space(place.indoor_space_id)
            if not (space and space.place_id == place.place_id and space.world_id == world.world_id and space.find_room(rid)):
                rid = ""
        return place, rid

    async def depart_itinerary_leg(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """The selected server-side leg is authoritative for destination, mode and room."""
        revision = str(payload.get("plan_revision") or "").strip()
        lid = str(payload.get("leg_id") or "").strip()
        if (not lid or not revision or not payload.get("role_id") or not payload.get("world_id")
                or self._normalize_scope(payload) != "private" or payload.get("action") != "start_leg"):
            raise ValueError("请在当前行程中选择一站再出发。")

        def read_leg():
            with self.storage.transaction():
                rid = self.resolve_canonical_role_id(payload["role_id"])
                world = self.storage.get_world(payload["world_id"])
                presence = self.storage.get_presence(rid)
                leg = self.storage.get_itinerary_leg(lid)
                if (not world or world.role_id != rid or not presence or presence.world_id != world.world_id
                        or presence.transit or not leg):
                    raise ValueError("当前角色、世界或行程已变化。")
                target, _ = self._check_departure_leg(leg, world, datetime.now(timezone.utc), expected_revision=revision)
                if payload.get("to_place_id") and payload["to_place_id"] != target.place_id:
                    raise ValueError("目标站点与所选行程不一致。")
                current = self.storage.get_place(world.world_id, presence.current_place_id)
                if not current:
                    raise ValueError("当前位置不可用。")
                return world, presence, current, leg

        world, presence, current, leg = await asyncio.to_thread(read_leg)
        return await self._execute_leg(world, presence, current, leg, expected_revision=revision)

    async def advance_itinerary(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        now_utc: datetime | None = None,
        auto_plan_if_empty: bool = True,
        snapshot_override: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Clock-driven executor for planned itinerary legs using real ``start_travel()`` (never teleports!)."""
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context, role_id=role_id, world_id=world_id
        )
        # Auto-release stale co_present locks (e.g. forgotten shared_watch) so itinerary_legs resume cleanly!
        presence, _co_released = await asyncio.to_thread(
            self._maybe_expire_stale_co_present,
            presence,
            world=world,
            current_place=current_place,
            now_utc=now,
        )
        if presence.state == "commuting" or presence.co_present or self.living_routine.is_manual_override_active(rid):
            return {"advanced": False, "reason": "guarded"}

        comp_snap = (
            dict(snapshot_override)
            if isinstance(snapshot_override, Mapping)
            else await asyncio.to_thread(self._get_companion_snapshot_safe, role_id=rid)
        )
        # HARD SLEEP INVARIANT: freeze ALL non-home departures while sleeping!
        sleep_info = self._resolve_sleep_state(rid, snapshot=comp_snap, now_ts=now.timestamp())
        if sleep_info["is_sleeping"]:
            return {
                "advanced": False,
                "reason": "sleeping",
                "status": "sleeping",
                "planned_wake_at": sleep_info.get("planned_wake_at", ""),
            }

        # ACTIVE EPISODE GUARD: never depart mid-episode while soft-locked (e.g. waiting for / eating meal)
        episode_lock = extract_active_episode_lock(comp_snap, now_ts=now.timestamp())
        if episode_lock["locked"]:
            return {
                "advanced": False,
                "reason": "active_episode_guard",
                "episode_domain": episode_lock["domain"],
                "episode_phase": episode_lock["phase"],
                "soft_lock_until": episode_lock["soft_lock_until"],
            }

        host_owns_live = has_authoritative_host_living_state(comp_snap)

        # Complete arrived legs whose dwell window has elapsed and fetch planned legs off event loop
        def _advance_legs_sync() -> list[dict[str, Any]]:
            if host_owns_live:
                self.storage.cancel_unfinished_autonomous_legs(world.world_id, rid)
            arrived_legs = self.storage.list_itinerary_legs(world.world_id, rid, statuses=("arrived",))
            for aleg in arrived_legs:
                ends = self._parse_iso_utc(aleg.get("activity_ends_at"))
                ref_dt = self._parse_iso_utc(aleg.get("arrived_at") or aleg.get("planned_arrive_at"))
                if (ends and now >= ends) or (not ends and ref_dt and now >= ref_dt + timedelta(minutes=aleg["dwell_minutes"])):
                    self.storage.update_itinerary_leg_status(aleg["id"], "completed", expected="arrived")
            legs_out = []
            for leg in self.storage.list_itinerary_legs(world.world_id, rid, statuses=("planned",), limit=200):
                end = self._parse_iso_utc(leg.get("activity_ends_at"))
                if leg["source"] == "companion_schedule" and end and end <= now:
                    self.storage.update_itinerary_leg_status(leg["id"], "skipped", expected="planned")
                else:
                    legs_out.append(leg)
            if host_owns_live:
                legs_out = [lg for lg in legs_out if str(lg.get("source") or "").strip().lower() != "autonomous_daily"]
            return legs_out

        planned_legs = await asyncio.to_thread(_advance_legs_sync)
        if not planned_legs and not host_owns_live and auto_plan_if_empty and bool(self.config.get("autonomous_itinerary_enabled", True)):
            eff_tz = self._resolve_role_display_timezone(current_place, snapshot=comp_snap)
            tz_info = get_local_time_info(eff_tz, now)
            day_key = tz_info["local_dt"].strftime("%Y-%m-%d")
            if not self.living_routine.already_auto_planned_day(rid, day_key):
                await self.plan_autonomous_itinerary(
                    role_id=rid,
                    world_id=world.world_id,
                    force=False,
                    now_utc=now,
                    snapshot_override=comp_snap,
                )
                planned_legs = await asyncio.to_thread(
                    self.storage.list_itinerary_legs, world.world_id, rid, statuses=("planned",)
                )

        if not planned_legs:
            return {"advanced": False, "reason": "no_planned_legs"}

        next_leg = planned_legs[0]
        depart_dt = self._parse_iso_utc(next_leg.get("planned_depart_at"))
        if depart_dt is not None and depart_dt > now:
            return {"advanced": False, "reason": "waiting_depart_time", "next_leg_id": next_leg["id"]}

        try:
            return await self._execute_leg(world, presence, current_place, next_leg, now_utc=now_utc)
        except ValueError:
            return {"advanced": False, "reason": "schedule_changed"}

    async def _execute_leg(
        self, world, presence, current_place, next_leg, *, expected_revision="", now_utc=None,
    ) -> dict[str, Any]:
        rid = world.role_id
        target_place, room_id = await asyncio.to_thread(
            self._check_departure_leg, next_leg, world, now_utc or datetime.now(timezone.utc),
            expected_revision=expected_revision,
        )
        # Different landmark -> initiate REAL commute via start_travel(is_autonomous=True)!
        if target_place.place_id != current_place.place_id:
            travel_res = await self.start_travel(
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "to_place_id": target_place.place_id,
                    "mode": next_leg.get("transit_mode") or "",
                    "activity": next_leg.get("title") or f"前往{target_place.name}",
                    "is_autonomous": not expected_revision,
                    "target_room_id": room_id,
                },
                _leg=next_leg, _plan_revision=expected_revision, _now_utc=now_utc,
            )

            def _departure_candidate_sync() -> dict[str, Any]:
                try:
                    eff_target_tz = self._resolve_role_display_timezone(target_place)
                    weather = self.weather_service.get_weather_sync(
                        lat=target_place.lat,
                        lng=target_place.lng,
                        tz_name=eff_target_tz,
                        city=target_place.city,
                        world_mode=world.mode,
                        cache_key=f"{world.world_id}:{target_place.city or target_place.place_id}",
                    )
                    time_info = get_local_time_info(eff_target_tz)
                    cand = self.encounter_engine.build_proactive_candidate(
                        role_id=rid,
                        event_type="itinerary_departed",
                        place=target_place,
                        weather=weather,
                        local_time_label=str(time_info["local_time_label"]),
                        origin_place=current_place,
                    )
                    if cand is not None:
                        self.storage.add_proactive_candidate(cand, world_id=world.world_id)
                except Exception:
                    pass
                return self.get_itinerary(role_id=rid, world_id=world.world_id)

            itin_payload = await asyncio.to_thread(_departure_candidate_sync)
            self._schedule_host_presence_notify(
                action="itinerary_departed",
                role_id=rid,
                world_id=world.world_id,
                place_id=target_place.place_id,
                place_name=target_place.name,
                activity=next_leg.get("title") or f"出发前往{target_place.name}",
                co_present=False,
            )
            self.publish_sse_event("itinerary_updated", itin_payload)
            return {
                "advanced": True,
                "action": "commute_started",
                "leg_id": next_leg["id"],
                "to_place_id": target_place.place_id,
                "presence": travel_res.get("presence"), "scene_snapshot": travel_res.get("scene_snapshot"),
            }

        # Already at target place -> step into target indoor room if requested and mark arrived
        desired_room = room_id or (presence.room_id if not next_leg.get("room_id") else None)
        updated = replace(
            presence,
            room_id=desired_room,
            activity=(next_leg.get("title") or presence.activity)[:80],
            status_line=(next_leg.get("detail") or f"在{target_place.name}继续今日行程")[:160],
            updated_at=utc_now_iso(),
        )

        def _commit_indoor_step_sync() -> dict[str, Any]:
            with self.storage.transaction():
                when = now_utc or datetime.now(timezone.utc)
                _, actual_room = self._check_departure_leg(next_leg, world, when, expected_revision=expected_revision)
                if self.storage.get_presence(rid) != presence or actual_room != room_id:
                    raise ValueError("当前房间或位置已经变化。")
                self.storage.upsert_presence(updated)
                self.storage.update_itinerary_leg_status(
                    next_leg["id"], "arrived", expected="planned",
                    extra_fields={"room_id": room_id, "arrived_at": when.isoformat(timespec="seconds")},
                )
            return self.get_itinerary(role_id=rid, world_id=world.world_id)

        itin_payload = await asyncio.to_thread(_commit_indoor_step_sync)
        snap = await self._build_snapshot_async(world=world, presence=updated, place=target_place, scope_kind="private")
        self._schedule_broadcast("scene_update", {"presence": updated.to_dict(), "scene_snapshot": snap.to_dict()})
        self.publish_sse_event("itinerary_updated", itin_payload)
        return {
            "advanced": True,
            "action": "indoor_step",
            "leg_id": next_leg["id"],
            "to_place_id": target_place.place_id,
            "to_room_id": desired_room, "presence": updated.to_dict(), "scene_snapshot": snap.to_dict(),
        }
