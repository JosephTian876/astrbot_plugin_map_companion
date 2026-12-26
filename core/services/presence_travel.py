"""Presence & travel domain: presence FSM actions, commutes, arrivals, queued stops & periodic ticks.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from ..story_arc_engine import render_story_arc_line
from ..transit_leg import LEG_FIELDS
from .. import diagnostics
from ..fog_of_war import record_visit, resolve_discovered_place_ids
from ..presence_fsm import PresenceFSM
from ..spatial_sessions import activity_scope, release_active_sessions
from ..weather_service import compute_timezone_diff_hours, get_local_time_info
from ..world_editor import WorldEdit
from ..world_models import (
    DEFAULT_ROLE_ID,
    MOOD_LABELS,
    JourneyLog,
    PlaceNode,
    PresenceState,
    ProactiveCandidate,
    TransitEdge,
    WeatherInfo,
    World,
    new_id,
    utc_now_iso,
)
from .presence_routine import PresenceRoutineMixin
from .presence_itinerary import PresenceItineraryMixin
from .role_scope import current_scope, role_scoped


class PresenceTravelService(PresenceRoutineMixin, PresenceItineraryMixin):
    """Presence & travel domain: presence FSM actions, commutes, arrivals, queued stops & periodic ticks."""

    def _get_arrival_lock(self, role_id: str) -> asyncio.Lock:
        rid = str(role_id or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        lock = self._arrival_locks.get(rid)
        if lock is None:
            lock = asyncio.Lock()
            self._arrival_locks[rid] = lock
        return lock

    def _persist_departure(
        self, world, updated, destination, leg, *, scope, authority, expected_revision="", now_utc=None,
    ) -> None:
        """Commit one journey and its source transition inside the caller's transaction."""
        transit = updated.transit
        if leg:
            target, room_id = self._check_departure_leg(
                leg, world, now_utc or datetime.now(timezone.utc), expected_revision=expected_revision,
            )
            if target.place_id != destination.place_id or room_id != (transit.get("target_room_id") or ""):
                raise ValueError("行程目标或房间已变化，请重新确认。")
            if not self.storage.update_itinerary_leg_status(
                leg["id"], "departed", extra_fields={"room_id": room_id}, expected="planned",
            ):
                raise ValueError("行程已处理，请刷新。")
            transit["itinerary_leg_id"] = leg["id"]
        self.journey_receipts.start(
            transit["journey_id"], world.role_id, world.world_id, destination.place_id, scope, authority,
        )
        self.storage.upsert_presence(updated)

    @role_scoped
    async def start_travel(
        self, payload: Mapping[str, Any], *, _leg=None, _plan_revision="", _now_utc=None,
    ) -> dict[str, Any]:
        if "leg_id" in payload or "itinerary_leg_id" in payload or payload.get("action") == "start_leg":
            return await self.depart_itinerary_leg(payload)
        scope = self._normalize_scope(payload)
        is_group = scope == "group"
        to_place_id = str(payload.get("to_place_id") or "").strip()
        if not to_place_id:
            raise ValueError("to_place_id is required")
        requested_mode = str(payload.get("mode") or "").strip() or None

        def _load_travel_start_sync():
            if payload.get("base_world_revision"):
                WorldEdit.open(self, payload)
            r_id, w, pres, orig = self.resolve_active_context(
                payload.get("role_id"), payload.get("world_id")
            )
            self._check_queue_revision(pres, payload)
            if payload.get("prompt_revision"):
                self._check_arrival_prompt(pres, to_place_id, payload["prompt_revision"])
            dest = self.storage.get_place(w.world_id, to_place_id)
            if dest is None:
                raise ValueError(f"Destination place '{to_place_id}' not found")
            edge = self.storage.find_edge(w.world_id, orig.place_id, dest.place_id, mode=requested_mode)
            pls = self.storage.list_places(w.world_id)
            return r_id, w, pres, orig, dest, edge, pls

        rid, world, presence, origin, destination, existing_edge, all_places = await asyncio.to_thread(
            _load_travel_start_sync
        )

        authority = "" if is_group else self.journey_receipts.authority(rid)
        if destination.place_id == origin.place_id:
            snapshot = await self._build_snapshot_async(
                world=world, presence=presence, place=origin, scope_kind=scope
            )
            p_dict = self._sanitize_presence_for_group(presence.to_dict()) if is_group else presence.to_dict()
            return {"presence": p_dict, "scene_snapshot": snapshot.to_dict(), "edge": None}

        # User explicitly initiated travel — respect manual override in LivingRoutineEngine!
        # Autonomous itinerary/routine commutes set is_autonomous=True so they don't lock themselves out.
        is_autonomous = bool(payload.get("is_autonomous", False))
        dest_weather = await self.weather_service.get_weather(
            lat=destination.lat,
            lng=destination.lng,
            tz_name=self._resolve_role_display_timezone(destination),
            city=destination.city,
            world_mode=world.mode,
            cache_key=f"{world.world_id}:{destination.city or destination.place_id}",
        )
        tz_diff = compute_timezone_diff_hours(destination.timezone, origin.timezone)
        realism = int(self.config.get("commute_realism_level", world.realism_level or 1))
        origin_local = get_local_time_info(self._resolve_role_display_timezone(origin))
        origin_hour_float = float(origin_local["local_dt"].hour) + float(origin_local["local_dt"].minute) / 60.0
        plan = self.routing_engine.plan_route(
            origin,
            destination,
            edge=existing_edge,
            requested_mode=requested_mode,
            world_mode=world.mode,
            realism_level=realism,
            weather=dest_weather,
            timezone_diff_hours=tz_diff,
            world_places=all_places,
            local_hour=origin_hour_float,
            persona_tags=world.tags,
        )
        if existing_edge is None or not existing_edge.waypoints or len(existing_edge.waypoints) <= 2:
            plan = await self.routing_engine.enhance_route_async(
                plan,
                origin,
                destination,
                world_places=all_places,
            )
        now = _now_utc or datetime.now(timezone.utc)
        speed_mult = float(payload.get("speed_multiplier") or 1.0)
        raw_days = payload.get("journey_days") or payload.get("total_days")
        journey_days = max(1, min(30, int(raw_days))) if raw_days not in (None, "") else None
        if journey_days is not None and journey_days >= 2 and plan.duration_min < journey_days * 1440.0:
            plan = replace(plan, duration_min=float(journey_days * 1440.0), total_days=journey_days)
        transit = plan.to_transit_dict(now, speed_multiplier=speed_mult, journey_days=journey_days)
        transit["journey_id"] = new_id("trip")
        target_room_id = str(payload.get("target_room_id") or "").strip()
        if target_room_id:
            transit["target_room_id"] = target_room_id
        if _leg:
            transit["itinerary_leg_id"] = _leg["id"]
        if is_autonomous:
            transit["is_autonomous"] = True
        activity = str(payload.get("activity") or f"正乘{plan.mode_label}前往{destination.name}")
        if transit.get("is_multi_day"):
            status_line = (
                f"踏上前往{destination.name}的旅程（{plan.mode_label}，"
                f"{transit.get('journey_progress_label')}，{transit.get('route_estimate_label')}）。"
            )
        else:
            status_line = f"出发去{destination.name}了（{plan.mode_label}，预计 {self.routing_engine.format_duration_zh(plan.duration_min)}）。"
        if plan.indoor_suggestion:
            status_line += f" {plan.indoor_suggestion}"

        next_queued = (
            None
            if presence.queued_next_place_id == destination.place_id
            else presence.queued_next_place_id
        )
        updated_presence = replace(
            presence,
            state="commuting",
            room_id=None,
            activity=activity,
            status_line=status_line,
            current_lat=origin.lat,
            current_lng=origin.lng,
            transit=transit,
            queue_revision=new_id("queue") if next_queued != presence.queued_next_place_id else presence.queue_revision,
            queued_next_place_id=next_queued,
            pending_arrival_prompt=None,
            updated_at=now.isoformat(timespec="seconds"),
        )
        # Persist legitimate/existing edges, but NEVER permanently pollute transit_edges with
        # bogus ad-hoc cross-city café-to-café flight edges!
        edge_obj = existing_edge or TransitEdge(
            edge_id=plan.edge_id,
            world_id=world.world_id,
            from_place_id=origin.place_id,
            to_place_id=destination.place_id,
            mode=plan.mode,
            label=plan.mode_label,
            duration_min=plan.duration_min,
            distance_km=plan.distance_km,
            waypoints=plan.waypoints,
            origin="planned",
        )
        places_by_id = {origin.place_id: origin, destination.place_id: destination}
        should_save_edge = existing_edge is None and not self._is_bogus_synthesized_flight_edge(edge_obj, places_by_id)

        def _commit_travel_start_sync() -> None:
            with self.storage.transaction():
                if payload.get("base_world_revision"):
                    WorldEdit.open(self, payload)
                current = self.storage.get_presence(rid)
                if (not current or current.world_id != world.world_id or current.current_place_id != origin.place_id
                        or current.transit != presence.transit
                        or current.queue_revision != presence.queue_revision
                        or current.pending_arrival_prompt != presence.pending_arrival_prompt
                        or current.queued_next_place_id != presence.queued_next_place_id
                        or not self.storage.get_place(world.world_id, destination.place_id)
                        or (authority and self.journey_receipts.authority(rid) != authority)):
                    raise ValueError("出发地点、账号或行程已经变化，请刷新后重新规划。")
                if is_autonomous and (
                    current != presence or self.living_routine.is_manual_override_active(rid)
                ):
                    raise ValueError("位置或手动操作已变更，已取消本次自动出发。")
                if _leg and current != presence:
                    raise ValueError("当前位置已变化，请重新确认行程。")
                self._persist_departure(
                    world, updated_presence, destination, _leg, scope=scope, authority=authority,
                    expected_revision=_plan_revision, now_utc=_now_utc,
                )
                if should_save_edge and not self.storage.find_edge(
                    world.world_id, origin.place_id, destination.place_id, edge_obj.mode,
                ):
                    self.storage.upsert_edge(edge_obj)

        await asyncio.to_thread(_commit_travel_start_sync)
        if not is_autonomous:
            self.living_routine.mark_manual_override(world.role_id)

        # Lazily pre-warm remaining active-city ground edges in background so future commutes have real street routes ready
        if world.mode == "real":
            self.schedule_prewarm_active_city_edges(
                world.world_id,
                city=destination.city or origin.city or "",
            )

        snapshot = await self._build_snapshot_async(
            world=world, presence=updated_presence, place=origin, scope_kind=scope
        )
        self._schedule_broadcast(
            "presence_tick",
            {"presence": updated_presence.to_dict(), "scene_snapshot": snapshot.to_dict()},
        )
        if authority:
            self._schedule_host_presence_notify(
                action="travel_started",
                role_id=rid,
                world_id=world.world_id,
                place_id=origin.place_id,
                place_name=origin.name,
                from_place_id=origin.place_id,
                from_place_name=origin.name,
                to_place_id=destination.place_id,
                to_place_name=destination.name,
                transit_mode=plan.mode,
                transit_mode_label=plan.mode_label,
                eta_minutes=transit.get("eta_minutes"),
                distance_km=plan.distance_km,
                activity=activity,
                co_present=updated_presence.co_present,
            )
        is_scenic_or_long = bool(
            plan.duration_min >= 15.0
            or plan.mode == "flight"
            or (origin.city and destination.city and origin.city != destination.city)
        )
        if authority and is_scenic_or_long:
            await self._maybe_trigger_auto_scene_art(
                role_id=rid,
                place_id=origin.place_id,
                snapshot=snapshot,
                reason="transit_departed",
                scope=scope,
            )
        p_out = self._sanitize_presence_for_group(updated_presence.to_dict()) if is_group else updated_presence.to_dict()
        return {
            "presence": p_out,
            "scene_snapshot": snapshot.to_dict(),
            "edge": edge_obj.to_dict(),
        }

    def _emit_arrival_capsule_payload(self, cap_payload: Mapping[str, Any]) -> str:
        """Emit an arrival memory capsule (preferring the main asyncio event loop)."""
        log_id = str(cap_payload["extra_meta"]["arrival_log_id"])
        if not self.journey_receipts.resolve(
            log_id, cap_payload["role_id"], cap_payload["world_id"], cap_payload["place"].place_id,
        ):
            return ""
        if self._memory_capsule_emitter is not None:
            receipt = self.emit_memory_capsule(
                role_id=str(cap_payload["role_id"]),
                world_id=str(cap_payload["world_id"]),
                place=cap_payload["place"],
                event_kind=str(cap_payload["event_kind"]),
                title=str(cap_payload["title"]),
                content=str(cap_payload["content"]),
                co_present=bool(cap_payload.get("co_present", False)),
                user_id=str(cap_payload.get("user_id") or ""),
                scope=str(cap_payload.get("scope") or "private"),
                visibility=str(cap_payload.get("visibility") or "private_pair"),
                durability=str(cap_payload.get("durability") or ""),
                extra_meta=dict(cap_payload.get("extra_meta") or {}),
            )
            self.journey_receipts.record_memory(log_id, receipt)
            task = getattr(receipt, "completion", None)
            worker = getattr(receipt, "worker_completion", None)
            if worker is not None:
                worker.add_done_callback(lambda _: self.journey_receipts.record_memory(log_id, receipt))
            if task is not None and not task.done():
                async def save_receipt() -> None:
                    try:
                        await asyncio.shield(task)
                        await asyncio.to_thread(self.journey_receipts.record_memory, log_id, receipt)
                    except Exception as exc:
                        diagnostics.logger.warning("Arrival receipt unavailable: %s", type(exc).__name__)

                self._track_bg_task(asyncio.create_task(save_receipt()))
        elif self._memory_recorder:
            try:
                self._call_memory_hook(
                    self._memory_recorder,
                    {
                        "role_id": str(cap_payload["role_id"]),
                        "world_id": str(cap_payload["world_id"]),
                        "place": cap_payload["place"],
                        "title": str(cap_payload["title"]),
                        "content": str(cap_payload["content"]),
                        "co_present": bool(cap_payload.get("co_present", False)),
                        "user_id": str(cap_payload.get("user_id") or ""),
                        "scope": str(cap_payload.get("scope") or "private"),
                        "visibility": str(cap_payload.get("visibility") or "private_pair"),
                    },
                )
            except Exception as exc:
                diagnostics.logger.debug("Optional memory bridge record skipped: %s", type(exc).__name__)
        return log_id

    def _complete_arrival_sync(
        self,
        world: World,
        presence: PresenceState,
        *,
        weather_override: WeatherInfo | None = None,
        defer_capsule: bool = False,
        arrival_capsule_out: list[dict[str, Any]] | None = None,
        arrival_scope: str = "private",
        user_id: str = "",
    ) -> tuple[PresenceState, str | None, ProactiveCandidate | None]:
        lock = getattr(self, "_arrival_sync_lock", None)
        if lock is None:
            return self._complete_arrival_sync_unlocked(
                world,
                presence,
                weather_override=weather_override,
                defer_capsule=defer_capsule,
                arrival_capsule_out=arrival_capsule_out, arrival_scope=arrival_scope,
                user_id=user_id,
            )
        with lock, self.storage.transaction():
            latest = self.storage.get_presence(presence.role_id)
            if latest is not None and (
                latest.state != "commuting" or not latest.transit or latest.world_id != world.world_id
                or latest.transit.get("journey_id") != (presence.transit or {}).get("journey_id")
                or latest.transit.get("to_place_id") != (presence.transit or {}).get("to_place_id")
            ):
                return latest, None, None
            return self._complete_arrival_sync_unlocked(
                world,
                presence,
                weather_override=weather_override,
                defer_capsule=defer_capsule,
                arrival_capsule_out=arrival_capsule_out, arrival_scope=arrival_scope,
                user_id=user_id,
            )

    def _complete_arrival_sync_unlocked(
        self,
        world: World,
        presence: PresenceState,
        *,
        weather_override: WeatherInfo | None = None,
        defer_capsule: bool = False,
        arrival_capsule_out: list[dict[str, Any]] | None = None,
        arrival_scope: str = "private",
        user_id: str = "",
    ) -> tuple[PresenceState, str | None, ProactiveCandidate | None]:
        transit = dict(presence.transit or {})
        dest_id = str(transit.get("to_place_id") or presence.current_place_id)
        origin_id = str(transit.get("from_place_id") or presence.current_place_id)
        mode = str(transit.get("mode") or "walk")
        mode_label = str(transit.get("mode_label") or "步行")
        duration_min = float(transit.get("duration_min") or 10.0)

        dest = self.storage.get_place(world.world_id, dest_id)
        origin = self.storage.get_place(world.world_id, origin_id)
        if dest is None:
            stopped = replace(presence, state="staying", transit=None, updated_at=utc_now_iso())
            return self.storage.upsert_presence(stopped), None, None

        itinerary_leg_id = str(transit.get("itinerary_leg_id") or "").strip()
        if itinerary_leg_id:
            leg = self.storage.get_itinerary_leg(itinerary_leg_id)
            if (not leg or leg["status"] != "departed" or leg["place_id"] != dest_id
                    or leg["role_id"] != presence.role_id or leg["world_id"] != world.world_id):
                stopped = replace(
                    presence, state="staying", transit=None, activity="行程待核对",
                    status_line="原行程已变化，请重新确认。", updated_at=utc_now_iso(),
                )
                return self.storage.upsert_presence(stopped), None, None

        log_id = new_id("log")
        authorized = arrival_scope == "private" and self.journey_receipts.arrive(
            str(transit.get("journey_id") or ""), presence.role_id, world.world_id, dest_id, log_id,
        )
        updated_dest, is_first_visit = record_visit(dest, increment=1)
        self.storage.upsert_place(updated_dest)

        # Auto-unlock destination in world.discovered_place_ids for Anti-Spoiler Fog Explore mode!
        if updated_dest.place_id not in world.discovered_place_ids:
            all_places = self.storage.list_places(world.world_id)
            next_disc = resolve_discovered_place_ids(
                all_places,
                existing_ids=[*world.discovered_place_ids, updated_dest.place_id],
                current_place_id=updated_dest.place_id,
            )
            world = replace(world, discovered_place_ids=next_disc)
            self.storage.upsert_world(world)

        eff_dest_tz = self._resolve_role_display_timezone(updated_dest)
        weather = weather_override or self.weather_service.get_weather_sync(
            lat=updated_dest.lat,
            lng=updated_dest.lng,
            tz_name=eff_dest_tz,
            city=updated_dest.city,
            world_mode=world.mode,
            cache_key=f"{world.world_id}:{updated_dest.city or updated_dest.place_id}",
        )
        time_info = get_local_time_info(eff_dest_tz)

        # Generate contextual non-repetitive arrival slice anchored to active 3-5 day story arc
        story_line = ""
        recent_slices: list[str] = []
        if authorized:
            try:
                recent_logs = self.storage.list_journey_logs(world.world_id, limit=6, include_private=True)
                recent_slices = [lg.slice_text for lg in recent_logs if lg.slice_text]
                arc_state, _ = self._ensure_story_arc_sync(world)
                story_line = render_story_arc_line(
                    arc_state,
                    place=updated_dest,
                    weather=weather,
                    recent_slices=recent_slices,
                )
            except Exception:
                story_line = ""
        slice_text = self.encounter_engine.generate_slice(
            place=updated_dest,
            weather=weather,
            personality_tags=world.tags,
            last_slice_at=presence.last_slice_at,
            force=True,
            world_canon=getattr(world, "world_canon", None),
            status=presence.state,
            story_arc_line=story_line,
            recent_slices=recent_slices,
        ) if authorized else None

        # Determine initial room if destination has an indoor floorplan (or active mobile base)
        indoor = self._resolve_indoor_for_place(world.world_id, updated_dest)
        if itinerary_leg_id and indoor and indoor.place_id != dest_id:
            indoor = None
        desired_room_id = str(transit.get("target_room_id") or "").strip()
        default_room_id: str | None = None
        if indoor and indoor.rooms:
            if desired_room_id and any(rm.room_id == desired_room_id for rm in indoor.rooms):
                default_room_id = desired_room_id
            elif not desired_room_id:
                default_room_id = indoor.rooms[0].room_id

        if itinerary_leg_id:
            self.storage.update_itinerary_leg_status(
                itinerary_leg_id, "arrived", expected="departed",
                extra_fields={"room_id": default_room_id or ""},
            )

        next_state = "co_present" if presence.co_present else "staying"
        activity = f"抵达{updated_dest.name}"
        status_line = slice_text or f"顺利抵达{updated_dest.name}，当地此刻{weather.short_summary()}。"

        # Surface arrival continuation prompt if user queued a next stop!
        queued_next_id = presence.queued_next_place_id
        pending_prompt: dict[str, Any] | None = None
        if queued_next_id:
            if queued_next_id == updated_dest.place_id:
                queued_next_id = None
            else:
                next_place = self.storage.get_place(world.world_id, queued_next_id)
                if next_place is not None:
                    pending_prompt = self._arrival_prompt(
                        updated_dest, next_place, str(transit.get("journey_id") or ""), log_id,
                    )
                else:
                    queued_next_id = None

        now_iso = utc_now_iso()
        arrived_presence = replace(
            presence,
            current_place_id=updated_dest.place_id,
            room_id=default_room_id,
            state=next_state,
            activity=activity,
            status_line=status_line,
            current_lat=updated_dest.lat,
            current_lng=updated_dest.lng,
            transit=None,
            queue_revision=new_id("queue") if queued_next_id != presence.queued_next_place_id else presence.queue_revision,
            queued_next_place_id=queued_next_id,
            pending_arrival_prompt=pending_prompt,
            last_slice_text=slice_text or presence.last_slice_text,
            last_slice_at=now_iso if slice_text else presence.last_slice_at,
            updated_at=now_iso,
        )
        self.storage.upsert_presence(arrived_presence)

        # Persist arrival journey log strictly scoped to updated_dest.place_id
        log = JourneyLog(
            log_id=log_id,
            role_id=presence.role_id,
            world_id=world.world_id,
            place_id=updated_dest.place_id,
            place_name=updated_dest.name,
            arrived_at=str(time_info["local_iso"]),
            day_offset=0,
            time_label=time_info["local_dt"].strftime("%H:%M"),
            summary=f"经{mode_label}抵达{updated_dest.name}",
            weather_summary=weather.short_summary(),
            slice_text=slice_text or "",
            mode=mode,
            visibility="public",
        )
        self.storage.add_journey_log(log)
        if not authorized:
            return arrived_presence, None, None

        # Rare high-resonance proactive candidate
        cand: ProactiveCandidate | None = None
        if mode == "flight":
            cand = self.encounter_engine.build_proactive_candidate(
                role_id=presence.role_id,
                event_type="flight_landed",
                place=updated_dest,
                weather=weather,
                local_time_label=str(time_info["local_time_label"]),
                origin_place=origin,
                duration_label=self.routing_engine.format_duration_zh(duration_min),
            )
        elif is_first_visit:
            cand = self.encounter_engine.build_proactive_candidate(
                role_id=presence.role_id,
                event_type="first_visit",
                place=updated_dest,
                weather=weather,
                local_time_label=str(time_info["local_time_label"]),
            )
        elif transit.get("is_autonomous") or itinerary_leg_id:
            cand = self.encounter_engine.build_proactive_candidate(
                role_id=presence.role_id,
                event_type="itinerary_arrived",
                place=updated_dest,
                weather=weather,
                local_time_label=str(time_info["local_time_label"]),
                origin_place=origin,
                duration_label=self.routing_engine.format_duration_zh(duration_min),
            )
        if cand is not None:
            self.storage.add_proactive_candidate(cand, world_id=world.world_id)
            dispatch_fn = getattr(self, "_proactive_dispatch_fn", None)
            if callable(dispatch_fn):
                try:
                    main_loop = getattr(self, "_main_event_loop", None)
                    coro = dispatch_fn(cand, world_id=world.world_id, role_id=presence.role_id)
                    if inspect.isawaitable(coro):
                        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
                            asyncio.run_coroutine_threadsafe(coro, main_loop)
                        else:
                            try:
                                asyncio.get_running_loop().create_task(coro)
                            except RuntimeError:
                                coro.close()
                except Exception as exc:
                    diagnostics.logger.debug("Proactive candidate dispatch schedule skipped: %s", type(exc).__name__)

        self._schedule_host_presence_notify(
            action="itinerary_arrived" if (transit.get("is_autonomous") or itinerary_leg_id) else "travel_arrived",
            role_id=presence.role_id,
            world_id=world.world_id,
            place_id=updated_dest.place_id,
            place_name=updated_dest.name,
            to_place_id=updated_dest.place_id,
            to_place_name=updated_dest.name,
            transit_mode=mode,
            transit_mode_label=mode_label,
            eta_minutes=0,
            room_id=default_room_id or "",
            activity=activity,
            co_present=arrived_presence.co_present,
            journey_id=str(transit.get("journey_id") or ""),
            log_id=str(log.log_id or ""),
            summary=str(log.summary or ""),
            slice_text=str(slice_text or ""),
            mood=str(arrived_presence.mood or ""),
            user_id=str(user_id or current_scope()[0] or "").strip()[:64],
            scope="private",
        )

        # Record arrival diary / milestone into optional memory_companion bridge (Hook 6: metadata.geo_*, never tags!)
        if mode == "flight" or is_first_visit or arrived_presence.co_present or slice_text:
            event_kind = "landmark_visit" if is_first_visit else "journey_milestone"
            diary_content = log.summary + (f"：{slice_text}" if slice_text else "")
            eff_uid = str(user_id or current_scope()[0] or "").strip()[:64]
            cap_payload: dict[str, Any] = {
                "role_id": presence.role_id,
                "world_id": world.world_id,
                "place": updated_dest,
                "event_kind": event_kind,
                "title": f"抵达{updated_dest.name}",
                "content": diary_content,
                "co_present": arrived_presence.co_present,
                "user_id": eff_uid,
                "scope": "private",
                "visibility": "private_pair",
                "durability": "durable" if event_kind == "journey_milestone" else "",
                "extra_meta": {
                    "log_id": log.log_id,
                    "arrival_log_id": log.log_id,
                    "idempotency_key": f"cap_arr_{log.log_id}",
                    "geo_event_kind": "footprint",
                    "mood": arrived_presence.mood_label or arrived_presence.mood,
                },
            }
            if defer_capsule and arrival_capsule_out is not None:
                arrival_capsule_out.append(cap_payload)
            else:
                self._emit_arrival_capsule_payload(cap_payload)

        # Hook-6-safe private-only past-visit recall cache (refreshed once on arrival, never per turn!)
        default_room_name = ""
        if default_room_id:
            try:
                sp = self._resolve_indoor_for_place(world.world_id, updated_dest)
                rm = sp.find_room(default_room_id) if sp is not None else None
                if rm is not None:
                    default_room_name = rm.name
            except Exception:
                default_room_name = ""
        self._schedule_past_visit_hint_refresh(
            role_id=presence.role_id,
            world_id=world.world_id,
            place=updated_dest,
            room_name=default_room_name,
            exclude_log_id=log.log_id,
        )

        return arrived_presence, slice_text, cand

    async def refresh_past_visit_hint_async(
        self,
        *,
        role_id: str,
        world_id: str,
        place: PlaceNode,
        room_name: str = "",
        exclude_log_id: str = "",
    ) -> str:
        """Async-query strict exact-place private past memories on arrival and cache a <=28-char hint.

        Defense-in-depth invariants:
        - Passes ``exact_place_only=True`` when accepted by ``querier``.
        - Consumer-side filter strictly rejects ``match_scope in ("city", "search")``, mismatched
          ``place_id`` / ``place_name``, and the just-created ``exclude_log_id`` arrival log.
        - Ranks candidates: room-specific memory > substantive place memory > historical footprint
          (stripping redundant ``抵达{place.name}：`` prefix). Returns ``""`` if none match.
        """
        querier = getattr(self, "_location_memory_querier", None)
        owner = self.private_owner(role_id)
        if not owner or not callable(querier):
            return ""
        clean_room = str(room_name or "").strip()
        clean_excl = str(exclude_log_id or "").strip()
        call_kwargs: dict[str, Any] = {
            "place_name": place.name,
            "city": place.city,
            "place_id": place.place_id,
            "world_id": world_id,
            "role_id": role_id,
            "room_name": clean_room,
            "limit": 6,
            "scope_kind": "private",
            "exact_place_only": True,
        }
        try:
            sig = inspect.signature(querier)
            params = sig.parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            filtered_kw = call_kwargs if accepts_var_kw else {k: v for k, v in call_kwargs.items() if k in params}
        except (TypeError, ValueError):
            filtered_kw = call_kwargs
        try:
            res = querier(**filtered_kw)
            items = await res if inspect.isawaitable(res) else res
        except Exception as exc:
            diagnostics.logger.debug("Past visit hint refresh skipped: %s", type(exc).__name__)
            return ""

        expected_pid = str(place.place_id or "").strip()
        expected_pname_low = str(place.name or "").strip().lower()
        clean_room_low = clean_room.lower()
        arrival_prefix = f"抵达{place.name}："
        arrival_prefix_alt = f"抵达{place.name}:"

        best_tier = -1
        best_text = ""
        for item in items or []:
            if not isinstance(item, Mapping):
                continue
            m_scope = str(item.get("match_scope") or "").strip().lower()
            if m_scope in ("city", "search"):
                continue
            meta = item.get("metadata") if isinstance(item.get("metadata"), Mapping) else {}
            item_pid = str(item.get("place_id") or meta.get("geo_place_id") or "").strip()
            if item_pid and expected_pid and item_pid != expected_pid:
                continue
            if not item_pid:
                item_pname = str(meta.get("geo_place_name") or item.get("place_name") or "").strip().lower()
                if item_pname and expected_pname_low and item_pname != expected_pname_low:
                    continue
            if clean_excl:
                item_log_id = str(meta.get("arrival_log_id") or meta.get("log_id") or "").strip()
                if item_log_id and item_log_id == clean_excl:
                    continue

            cand = str(item.get("summary") or item.get("title") or item.get("content") or "").strip()
            cand = " ".join(cand.split())
            if not cand:
                continue

            ev_kind = str(meta.get("geo_event_kind") or item.get("geo_event_kind") or "").strip().lower()
            is_footprint = ev_kind == "footprint" and str(item.get("source") or "") != "local"
            if is_footprint:
                if cand.startswith(arrival_prefix):
                    cand = cand[len(arrival_prefix):].strip() or cand
                elif cand.startswith(arrival_prefix_alt):
                    cand = cand[len(arrival_prefix_alt):].strip() or cand

            item_room = str(item.get("room_name") or meta.get("geo_room_name") or meta.get("room_name") or "").strip().lower()
            hay_room = f"{item_room} {cand.lower()}"
            room_hit = bool(clean_room_low and clean_room_low in hay_room)

            if room_hit and not is_footprint:
                tier = 3
            elif not is_footprint:
                tier = 2
            else:
                tier = 1

            if tier > best_tier:
                best_tier = tier
                best_text = cand[:27].rstrip() + "…" if len(cand) > 28 else cand
                if tier == 3:
                    break

        cache = getattr(self, "_past_visit_hints", None)
        if not isinstance(cache, dict):
            cache = {}
            self._past_visit_hints = cache
        if self.private_owner(role_id) != owner:
            return ""
        cache[(owner, str(role_id or ""), str(world_id or ""), expected_pid)] = (best_text, time.monotonic())
        return best_text

    def _schedule_past_visit_hint_refresh(
        self,
        *,
        role_id: str,
        world_id: str,
        place: PlaceNode,
        room_name: str = "",
        exclude_log_id: str = "",
    ) -> None:
        if not callable(getattr(self, "_location_memory_querier", None)):
            return
        coro = self.refresh_past_visit_hint_async(
            role_id=role_id,
            world_id=world_id,
            place=place,
            room_name=room_name,
            exclude_log_id=exclude_log_id,
        )
        try:
            running = asyncio.get_running_loop()
            running.create_task(coro)
            return
        except RuntimeError:
            pass
        main_loop = getattr(self, "_main_event_loop", None)
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(coro, main_loop)
                return
            except Exception:
                pass
        coro.close()

    @role_scoped
    async def arrive_travel(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._main_event_loop is None or self._main_event_loop.is_closed():
            self._main_event_loop = asyncio.get_running_loop()
        scope = self._normalize_scope(payload)
        is_group = scope == "group"
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context,
            payload.get("role_id"),
            payload.get("world_id"),
            auto_advance_commute=False,
        )
        async with self._get_arrival_lock(rid):
            fresh_presence = (await asyncio.to_thread(self.storage.get_presence, rid)) or presence
            if fresh_presence.state != "commuting" or not fresh_presence.transit:
                cur_p = (
                    await asyncio.to_thread(self.storage.get_place, world.world_id, fresh_presence.current_place_id)
                ) or current_place
                snapshot = await self._build_snapshot_async(
                    world=world, presence=fresh_presence, place=cur_p, scope_kind=scope
                )
                p_out = (
                    self._sanitize_presence_for_group(fresh_presence.to_dict())
                    if is_group
                    else fresh_presence.to_dict()
                )
                return {
                    "presence": p_out,
                    "scene_snapshot": snapshot.to_dict(),
                    "encounter": None,
                    "proactive_candidate": None,
                }

            dest_id = str(fresh_presence.transit.get("to_place_id") or current_place.place_id)
            dest_place = (await asyncio.to_thread(self.storage.get_place, world.world_id, dest_id)) or current_place
            dest_weather = await self.weather_service.get_weather(
                lat=dest_place.lat,
                lng=dest_place.lng,
                tz_name=self._resolve_role_display_timezone(dest_place),
                city=dest_place.city,
                world_mode=world.mode,
                cache_key=f"{world.world_id}:{dest_place.city or dest_place.place_id}",
            )
            # Re-check after awaiting network weather so concurrent tick/arrive never double-logs!
            pending_caps: list[dict[str, Any]] = []
            req_uid = str(payload.get("user_id") or current_scope()[0] or "").strip()[:64]

            def _finalize_arrival_sync():
                recheck = self.storage.get_presence(rid) or fresh_presence
                if recheck.world_id != world.world_id or (recheck.transit and (
                    recheck.transit.get("journey_id") != fresh_presence.transit.get("journey_id")
                    or recheck.transit.get("to_place_id") != dest_id
                )):
                    raise ValueError("当前行程已经变化，请刷新后确认。")
                if recheck.state != "commuting" or not recheck.transit:
                    cur_p = self.storage.get_place(world.world_id, recheck.current_place_id) or dest_place
                    snap = self._build_snapshot_sync(
                        world=world, presence=recheck, place=cur_p, weather=dest_weather, scope_kind=scope
                    )
                    return ("already_arrived", recheck, snap, None, None, None, None, None)
                orig_pid = str((recheck.transit or {}).get("from_place_id") or recheck.current_place_id)
                arr_pres, sl_text, cnd = self._complete_arrival_sync(
                    world,
                    recheck,
                    weather_override=dest_weather,
                    defer_capsule=True,
                    arrival_capsule_out=pending_caps, arrival_scope=scope,
                    user_id=req_uid,
                )
                self.living_routine.mark_manual_override(world.role_id)
                f_world = self.storage.get_world(world.world_id) or world
                f_place = self.storage.get_place(world.world_id, arr_pres.current_place_id) or dest_place
                a_places = self.storage.list_places(world.world_id)
                snap = self._build_snapshot_sync(
                    world=f_world,
                    presence=arr_pres,
                    place=f_place,
                    weather=dest_weather,
                    scope_kind=scope,
                )
                return ("arrived", arr_pres, snap, sl_text, cnd, f_world, f_place, (orig_pid, a_places))

            was_discovered = dest_id in world.discovered_place_ids
            tag, res_pres, snapshot, slice_text, cand, fresh_world, final_place, extra = await asyncio.to_thread(
                _finalize_arrival_sync
            )
            arrival_log_id = ""
            for cap_item in pending_caps:
                arrival_log_id = self._emit_arrival_capsule_payload(cap_item)
            if tag == "already_arrived":
                p_out = (
                    self._sanitize_presence_for_group(res_pres.to_dict())
                    if is_group
                    else res_pres.to_dict()
                )
                return {
                    "presence": p_out,
                    "scene_snapshot": snapshot.to_dict(),
                    "encounter": None,
                    "proactive_candidate": None,
                }
            arrived_presence = res_pres
            origin_pid, all_places = extra
            if not is_group and not arrival_log_id:
                arrival_log_id = await asyncio.to_thread(
                    self.journey_receipts.arrival_log,
                    str(fresh_presence.transit.get("journey_id") or ""),
                    rid,
                    world.world_id,
                    final_place.place_id,
                )
            self._schedule_broadcast(
                "scene_update",
                {
                    "world": fresh_world.to_dict(),
                    "places": [p.to_dict() for p in all_places],
                    "presence": arrived_presence.to_dict(),
                    "scene_snapshot": snapshot.to_dict(),
                    "encounter": slice_text,
                },
            )
            auto_scene_art: dict[str, Any] | None = None
            arrival_autonomy: dict[str, Any] | None = None
            if not is_group and arrival_log_id:
                auto_scene_art = await self._maybe_trigger_auto_scene_art(
                    arrival_log_id=arrival_log_id, role_id=fresh_world.role_id,
                    place_id=final_place.place_id,
                    snapshot=snapshot,
                    reason="location_transition",
                    scope=scope,
                )
                arrival_autonomy = await self._on_cross_place_arrival_autonomy(
                    arrival_log_id=arrival_log_id, world=fresh_world,
                    origin_place_id=origin_pid,
                    dest_place=final_place,
                    snapshot=snapshot,
                    scope=scope,
                )
            p_out = (
                self._sanitize_presence_for_group(arrived_presence.to_dict())
                if is_group
                else arrived_presence.to_dict()
            )
            return {
                "world": fresh_world.to_dict(),
                "places": [p.to_dict() for p in all_places],
                "presence": p_out,
                "scene_snapshot": snapshot.to_dict(),
                "encounter": slice_text,
                "newly_discovered": (not was_discovered) and (final_place.place_id in fresh_world.discovered_place_ids),
                "pending_arrival_prompt": arrived_presence.pending_arrival_prompt,
                "proactive_candidate": cand.to_dict() if cand else None,
                **({"auto_scene_art": auto_scene_art} if auto_scene_art is not None else {}),
                **({"arrival_autonomy": arrival_autonomy} if arrival_autonomy is not None else {}),
            }

    @staticmethod
    def _arrival_prompt(place: PlaceNode, next_place: PlaceNode, journey_id: str, log_id: str) -> dict[str, str]:
        return {
            "journey_id": journey_id, "arrival_log_id": log_id, "prompt_revision": new_id("next"),
            "arrived_place_id": place.place_id, "arrived_place_name": place.name,
            "next_place_id": next_place.place_id, "next_place_name": next_place.name,
            "message": f"已抵达 {place.name}，是否继续前往预约的下一站 {next_place.name}？",
        }

    @staticmethod
    def _check_queue_revision(presence: PresenceState, payload: Mapping[str, Any]) -> None:
        if "journey_id" in payload:
            journey = presence.transit or presence.pending_arrival_prompt or {}
            if payload["journey_id"] != journey.get("journey_id", ""):
                raise ValueError("当前旅程已变化，请刷新。")
        if "queue_revision" in payload or "expected_next_place_id" in payload:
            if (payload.get("queue_revision") != presence.queue_revision
                    or payload.get("expected_next_place_id") != (presence.queued_next_place_id or "")):
                raise ValueError("下一站预约已变化，请刷新后重新确认。")

    def _check_arrival_prompt(self, presence: PresenceState, next_id: str, revision: str) -> None:
        prompt = presence.pending_arrival_prompt or {}
        if (
            not revision or prompt.get("prompt_revision") != revision
            or not next_id or prompt.get("next_place_id") != next_id or presence.queued_next_place_id != next_id
            or presence.transit or prompt.get("arrived_place_id") != presence.current_place_id
            or not self.journey_receipts.resolve(
                str(prompt.get("arrival_log_id") or ""), presence.role_id, presence.world_id, presence.current_place_id,
            )
        ):
            raise ValueError("预约已变化，请刷新并核对当前提醒。")

    @role_scoped
    async def queue_next_stop(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Commit the reservation and any visible arrival card as one change."""
        scope = self._normalize_scope(payload)
        is_group = scope == "group"
        clear = payload.get("clear", False)
        ids = {str(payload[k]).strip() for k in ("place_id", "queued_next_place_id") if payload.get(k)}
        if type(clear) is not bool or len(ids) > 1 or clear == bool(ids):
            raise ValueError("请选择下一站，或明确取消预约。")
        raw_pid = next(iter(ids), "")

        def _queue_sync():
            with self.storage.transaction():
                _, w, pres, cur_pl = self.resolve_active_context(
                    payload.get("role_id"), payload.get("world_id"), auto_advance_commute=False,
                )
                active = self.storage.get_presence(w.role_id)
                if not active or active.world_id != w.world_id:
                    raise ValueError("当前世界已变化，请刷新。")
                self._check_queue_revision(pres, payload)
                if clear and not pres.pending_arrival_prompt and "queue_revision" not in payload:
                    raise ValueError("请刷新后确认要取消的下一站预约。")
                prompt = pres.pending_arrival_prompt
                if prompt and (clear or payload.get("prompt_revision")):
                    self._check_arrival_prompt(pres, pres.queued_next_place_id or "", payload.get("prompt_revision"))
                q_place = self.storage.get_place(w.world_id, raw_pid) if not clear else None
                if not clear and (not q_place or (is_group and q_place.kind == "wishlist")):
                    raise ValueError("目标地点不可用，请重新选择。")
                if q_place and not pres.transit and q_place.place_id == cur_pl.place_id:
                    raise ValueError("当前已在该地点，请选择其他地点预约为下一站。")
                next_prompt = None
                if prompt and q_place:
                    next_prompt = self._arrival_prompt(
                        cur_pl, q_place, str(prompt.get("journey_id") or ""),
                        str(prompt.get("arrival_log_id") or ""),
                    )
                upd = replace(
                    pres, queue_revision=new_id("queue"), queued_next_place_id=q_place.place_id if q_place else None,
                    pending_arrival_prompt=next_prompt, updated_at=utc_now_iso(),
                )
                self.storage.upsert_presence(upd)
                return w, cur_pl, upd, q_place

        world, current_place, updated_presence, queued_place = await asyncio.to_thread(_queue_sync)
        snapshot = await self._build_snapshot_async(
            world=world, presence=updated_presence, place=current_place, scope_kind=scope
        )
        self._schedule_broadcast(
            "presence_tick",
            {"presence": updated_presence.to_dict(), "scene_snapshot": snapshot.to_dict()},
        )
        p_out = self._sanitize_presence_for_group(updated_presence.to_dict()) if is_group else updated_presence.to_dict()
        return {
            "presence": p_out,
            "scene_snapshot": snapshot.to_dict(),
            "queued_place": queued_place.to_dict() if queued_place else None,
        }

    @role_scoped
    async def respond_arrival_prompt(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Consume a confirmed stop only when its route is committed."""
        scope = self._normalize_scope(payload)
        action = payload.get("action")
        if action not in ("continue", "dismiss"):
            raise ValueError("请明确选择继续出发或暂留。")
        next_id = str(payload.get("next_place_id") or "").strip()
        revision = str(payload.get("prompt_revision") or "").strip()

        def _check_sync():
            with self.storage.transaction():
                rid, world, presence, place = self.resolve_active_context(
                    payload.get("role_id"), payload.get("world_id"), auto_advance_commute=False,
                )
                self._check_queue_revision(presence, payload)
                self._check_arrival_prompt(presence, next_id, revision)
                if not self.storage.get_place(world.world_id, next_id):
                    raise ValueError("预约地点已失效，请重新选择。")
                if action == "dismiss":
                    presence = self.storage.upsert_presence(replace(
                        presence, queue_revision=new_id("queue"), queued_next_place_id=None,
                        pending_arrival_prompt=None, updated_at=utc_now_iso(),
                    ))
                return world, place, presence

        world, current_place, presence = await asyncio.to_thread(_check_sync)
        if action == "continue":
            return await self.start_travel({
                "role_id": world.role_id, "world_id": world.world_id, "to_place_id": next_id,
                "mode": payload.get("mode"), "journey_days": payload.get("journey_days"),
                "scope": scope, "prompt_revision": revision,
                "expected_next_place_id": next_id, "queue_revision": presence.queue_revision,
            })
        snapshot = await self._build_snapshot_async(
            world=world, presence=presence, place=current_place, scope_kind=scope,
        )
        p_out = self._sanitize_presence_for_group(presence.to_dict()) if scope == "group" else presence.to_dict()
        self._schedule_broadcast("presence_tick", {"presence": p_out, "scene_snapshot": snapshot.to_dict()})
        return {"presence": p_out, "scene_snapshot": snapshot.to_dict(), "dismissed": True}

    @role_scoped
    async def presence_action(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        scope = self._normalize_scope(payload)
        is_group = scope == "group"
        action = str(payload.get("action") or "observe").strip().lower()
        target_room = action == "enter_room" or (action == "join" and bool(payload.get("room_id")))
        if not target_room or is_group:
            _, world, presence, current_place = await asyncio.to_thread(
                self.resolve_active_context, payload.get("role_id"), auto_advance_commute=not is_group,
            )
            if payload.get("world_id") and payload["world_id"] != world.world_id:
                raise ValueError("当前世界已切换，请刷新后重试。")
        if is_group and action in {"join", "enter_room"}:
            snapshot = await self._build_snapshot_async(
                world=world, presence=presence, place=current_place, scope_kind="group"
            )
            return {
                "presence": self._sanitize_presence_for_group(presence.to_dict()),
                "scene_snapshot": snapshot.to_dict(),
                "refused": True,
                "reason": "group_scope_disallows_co_present",
            }

        def _apply_action(world, presence, t_place, in_sp):
            cur_p = presence
            if target_room and t_place.place_id != presence.current_place_id:
                cur_p = replace(
                    presence, current_place_id=t_place.place_id,
                    current_lat=t_place.lat, current_lng=t_place.lng,
                )
            r_id = payload.get("room_id")
            m_val = payload.get("mood")
            m_lbl: str | None = None
            m_note: str | None = None
            if action == "set_mood":
                mood_clean = str(m_val or "").strip().lower()
                raw_label = str(payload.get("mood_label") or "").strip()[:12]
                raw_note = str(payload.get("mood_note") or "").strip()[:80]
                if mood_clean in ("auto", "sync", "live", "") and not (raw_label or raw_note):
                    self._manual_mood_override = None
                    live_m = self._resolve_live_mood(world.role_id)
                    if live_m:
                        m_val = live_m.get("mood") or "calm"
                        m_lbl = str(live_m.get("mood_label") or MOOD_LABELS.get(str(m_val), "平静"))[:12]
                    else:
                        m_val = cur_p.mood or "calm"
                        m_lbl = MOOD_LABELS.get(str(m_val), "平静")
                    m_note = ""
                else:
                    if mood_clean not in MOOD_LABELS:
                        mood_clean = "custom" if (raw_label or raw_note or mood_clean == "custom") else (mood_clean or "calm")
                    resolved_label = raw_label or MOOD_LABELS.get(mood_clean, "平静")
                    m_val = mood_clean
                    m_lbl = resolved_label
                    m_note = raw_note
                    self._manual_mood_override = {
                        "mood": mood_clean,
                        "mood_label": resolved_label,
                        "mood_note": raw_note,
                    }
            upd = PresenceFSM.apply_action(
                cur_p,
                action=action,
                place=t_place,
                indoor_space=in_sp,
                room_id=str(r_id) if r_id not in (None, "") else (None if "room_id" in payload else cur_p.room_id),
                mood=str(m_val) if m_val else None,
                mood_label=m_lbl,
                mood_note=m_note,
                co_present_ttl_minutes=self._co_present_ttl_minutes(),
            )
            self.storage.upsert_presence(upd)
            if action in ("observe", "leave"):
                released_keys = release_active_sessions(self.storage._conn, world.role_id, world.world_id)
                cur_key = activity_scope(self, world.role_id, world.world_id)
                if cur_key and cur_key not in released_keys:
                    released_keys.append(cur_key)
                if released_keys:
                    def _clear_spatial(keys=tuple(released_keys)) -> None:
                        with self._spatial_lock:
                            for k in keys:
                                self._spatial_activities.pop(k, None)
                    self.storage.after_commit(_clear_spatial)
            if action in ("enter_room", "join", "observe", "leave"):
                self.storage.after_commit(lambda: self.living_routine.mark_manual_override(world.role_id))
            if action == "join" and not is_group:
                rm_obj = in_sp.find_room(upd.room_id) if (in_sp and upd.room_id) else None
                rm_suffix = f"（{rm_obj.name}）" if rm_obj else ""
                w_sync = self.weather_service.get_weather_sync(
                    lat=t_place.lat,
                    lng=t_place.lng,
                    tz_name=self._resolve_role_display_timezone(t_place),
                    city=t_place.city,
                    world_mode=world.mode,
                    cache_key=f"{world.world_id}:{t_place.city or t_place.place_id}",
                )
                join_log = JourneyLog(
                    log_id=new_id("log"),
                    world_id=world.world_id,
                    role_id=upd.role_id,
                    place_id=t_place.place_id,
                    arrived_at=utc_now_iso(),
                    summary=f"你来到{t_place.name}{rm_suffix}身旁陪伴",
                    slice_text="co_present_joined",
                    weather_summary=f"{w_sync.condition} {int(round(w_sync.temperature_c))}°C",
                    visibility="private_pair",
                )
                self.storage.add_journey_log(join_log)
            return upd

        def _commit_action():
            with self.storage.transaction():
                if not target_room:
                    latest = self.storage.get_presence(world.role_id)
                    if not latest or latest.world_id != world.world_id:
                        raise ValueError("当前世界已切换，请刷新后重试。")
                    place = self.storage.get_place(world.world_id, latest.current_place_id)
                    if not place or (payload.get("place_id") and payload["place_id"] != place.place_id):
                        raise ValueError("当前地点已变更，请刷新后重试。")
                    indoor = self._resolve_indoor_for_place(world.world_id, place)
                    return world, latest, place, _apply_action(world, latest, place, indoor), False

                selected, original, _, place, indoor, revision = self._room_target(payload, navigation=True)
                room_id = str(payload.get("room_id") or "")
                if not indoor.find_room(room_id):
                    raise ValueError("目标房间尚未保存或已删除，请重新选择。")
                if original.transit or original.state == "commuting":
                    raise ValueError("行程尚未结束，请抵达后再邀请。")
                request_id = str(payload.get("request_id") or "").strip()
                intent = hashlib.sha256(json.dumps([
                    action, selected.role_id, selected.world_id, place.place_id, indoor.space_id,
                    room_id, revision,
                ], separators=(",", ":")).encode()).hexdigest()
                previous = self.storage.indoor_request(selected.role_id, request_id, intent)
                if previous:
                    if original.current_place_id != place.place_id or original.room_id != room_id:
                        raise ValueError("先前的邀请已处理，当前位置已变化。")
                    return selected, original, place, original, True
                changed = _apply_action(selected, original, place, indoor)
                self.storage.indoor_request(selected.role_id, request_id, intent, committed=indoor)
                return selected, original, place, changed, False

        world, previous, target_place, updated, repeated = await asyncio.to_thread(_commit_action)
        if repeated:
            snapshot = await self._build_snapshot_async(
                world=world, presence=updated, place=target_place, scope_kind=scope
            )
            return {"presence": updated.to_dict(), "scene_snapshot": snapshot.to_dict(), "deduplicated": True}

        if not is_group and action in ("join", "observe", "leave") and callable(self._presence_notify_fn):
            try:
                notify_res = self._presence_notify_fn(
                    action=action,
                    role_id=updated.role_id,
                    world_id=world.world_id,
                    place_id=target_place.place_id,
                    place_name=target_place.name,
                    room_id=updated.room_id,
                    co_present=bool(updated.co_present),
                    presence_mode=updated.presence_mode,
                    status_line=updated.status_line,
                )
                if inspect.isawaitable(notify_res):
                    await notify_res
            except Exception as exc:
                diagnostics.logger.debug("Companion presence notify callback skipped: %s", type(exc).__name__)

        snapshot = await self._build_snapshot_async(
            world=world, presence=updated, place=target_place, scope_kind=scope
        )
        scene_event_payload: dict[str, Any] = {
            "presence": updated.to_dict(),
            "scene_snapshot": snapshot.to_dict(),
        }
        if not is_group and action in ("observe", "leave"):
            scene_event_payload["spatial_activity"] = None
            scene_event_payload["reality_care"] = None
        self._schedule_broadcast("scene_update", scene_event_payload)
        if action == "set_mood":
            live_m = snapshot.live_mood if isinstance(snapshot.live_mood, dict) else {}
            live_connected = bool(live_m.get("synced"))
            self.publish_sse_event(
                "mood_updated",
                {
                    "role_id": world.role_id,
                    "mood": snapshot.mood,
                    "mood_label": snapshot.mood_label,
                    "custom_mood_note": snapshot.custom_mood_note,
                    "mood_summary": str(live_m.get("mood_summary") or snapshot.status_line or ""),
                    "mood_axes": dict(live_m.get("mood_axes") or {}),
                    "source": "manual" if self._manual_mood_override else str(live_m.get("source") or "companion_live"),
                    "synced": live_connected,
                    "manual_override": bool(self._manual_mood_override),
                    "live_mood": dict(live_m) if live_m else None,
                },
            )
        auto_scene_art: dict[str, Any] | None = None
        if not is_group:
            place_changed = updated.current_place_id != previous.current_place_id
            room_changed = (updated.room_id or "") != (previous.room_id or "")
            mood_changed = (
                (updated.mood_label or "") != (previous.mood_label or "")
                or (updated.mood or "") != (previous.mood or "")
                or (getattr(updated, "custom_mood_note", "") or "") != (previous.custom_mood_note or "")
            )
            if place_changed or room_changed or mood_changed:
                tx_reason = (
                    "location_transition"
                    if place_changed
                    else ("room_transition" if room_changed else "mood_transition")
                )
                auto_scene_art = await self._maybe_trigger_auto_scene_art(
                    role_id=world.role_id,
                    place_id=target_place.place_id,
                    snapshot=snapshot,
                    reason=tx_reason,
                    scope=scope,
                )
        p_out = self._sanitize_presence_for_group(updated.to_dict()) if is_group else updated.to_dict()
        return {
            "presence": p_out,
            "scene_snapshot": snapshot.to_dict(),
            **({"deduplicated": False} if target_room else {}),
            **({"auto_scene_art": auto_scene_art} if auto_scene_art is not None else {}),
        }

    async def tick(self) -> int:
        """Advance all active commuting presences, autonomous itinerary legs & living routine."""
        progressed = 0
        presences = await asyncio.to_thread(self.storage.list_presences)
        for presence in presences:
            world = await asyncio.to_thread(self.storage.get_world, presence.world_id)
            if world is None:
                continue
            if presence.co_present:
                cur_pl = await asyncio.to_thread(
                    self.storage.get_place, world.world_id, presence.current_place_id
                )
                presence, released = await asyncio.to_thread(
                    self._maybe_expire_stale_co_present,
                    presence,
                    world=world,
                    current_place=cur_pl,
                )
                if released:
                    progressed += 1
            if presence.state != "commuting":
                continue
            async with self._get_arrival_lock(presence.role_id):
                fresh_presence = await asyncio.to_thread(self.storage.get_presence, presence.role_id)
                if fresh_presence is None or fresh_presence.state != "commuting":
                    continue
                updated, arrived = PresenceFSM.advance_commute(fresh_presence)
                progressed += 1
                if arrived:
                    dest_id = str((updated.transit or {}).get("to_place_id") or updated.current_place_id)
                    dest_place = await asyncio.to_thread(self.storage.get_place, world.world_id, dest_id)
                    weather = None
                    if dest_place is not None:
                        weather = await self.weather_service.get_weather(
                            lat=dest_place.lat,
                            lng=dest_place.lng,
                            tz_name=self._resolve_role_display_timezone(dest_place),
                            city=dest_place.city,
                            world_mode=world.mode,
                        )
                    # Double-check state inside lock after awaiting weather
                    tick_pending_caps: list[dict[str, Any]] = []

                    def _complete_tick_arrival_sync():
                        still = self.storage.get_presence(presence.role_id)
                        if (still is None or still.state != "commuting" or still.world_id != world.world_id
                                or (still.transit or {}).get("journey_id") != (updated.transit or {}).get("journey_id")):
                            return None
                        o_pid = str((updated.transit or {}).get("from_place_id") or updated.current_place_id)
                        arr_p, sl_txt, _ = self._complete_arrival_sync(
                            world,
                            updated,
                            weather_override=weather,
                            defer_capsule=True,
                            arrival_capsule_out=tick_pending_caps,
                        )
                        f_place = self.storage.get_place(world.world_id, arr_p.current_place_id) or dest_place
                        if f_place is None:
                            return None
                        s = self._build_snapshot_sync(world=world, presence=arr_p, place=f_place, weather=weather)
                        itin = self.get_itinerary(role_id=world.role_id, world_id=world.world_id)
                        return o_pid, arr_p, sl_txt, f_place, s, itin

                    done_tuple = await asyncio.to_thread(_complete_tick_arrival_sync)
                    arrival_log_id = ""
                    for cap_item in tick_pending_caps:
                        arrival_log_id = self._emit_arrival_capsule_payload(cap_item)
                    if done_tuple is not None:
                        origin_pid, arrived_p, slice_text, final_place, snap, itin_doc = done_tuple
                        await self.broadcast_event(
                            "scene_update",
                            {
                                "presence": arrived_p.to_dict(),
                                "scene_snapshot": snap.to_dict(),
                                "encounter": slice_text,
                            },
                        )
                        self.publish_sse_event("itinerary_updated", itin_doc)
                        if not arrival_log_id:
                            arrival_log_id = await asyncio.to_thread(
                                self.journey_receipts.arrival_log,
                                str((updated.transit or {}).get("journey_id") or ""),
                                world.role_id,
                                world.world_id,
                                final_place.place_id,
                            )
                        if not arrival_log_id:
                            continue
                        await self._maybe_trigger_auto_scene_art(
                            arrival_log_id=arrival_log_id, role_id=world.role_id,
                            place_id=final_place.place_id,
                            snapshot=snap,
                            reason="location_transition",
                            scope="private",
                        )
                        await self._on_cross_place_arrival_autonomy(
                            arrival_log_id=arrival_log_id, world=world,
                            origin_place_id=origin_pid,
                            dest_place=final_place,
                            snapshot=snap,
                            scope="private",
                        )
                else:
                    await asyncio.to_thread(self.storage.upsert_presence, updated)
                    tr = dict(updated.transit) if isinstance(updated.transit, Mapping) else {}
                    p_compact = {
                        "role_id": updated.role_id,
                        "world_id": world.world_id,
                        "current_place_id": updated.current_place_id,
                        "room_id": updated.room_id,
                        "state": updated.state,
                        "presence_mode": updated.presence_mode,
                        "co_present": updated.co_present,
                        "co_present_expires_at": updated.co_present_expires_at,
                        "current_lat": updated.current_lat,
                        "current_lng": updated.current_lng,
                        "activity": updated.activity,
                        "status_line": updated.status_line,
                        "updated_at": updated.updated_at,
                    }
                    compact_delta = {
                        "role_id": updated.role_id,
                        "world_id": world.world_id,
                        "presence": p_compact,
                        "transit_progress": {
                            **{key: tr.get(key) for key in LEG_FIELDS},
                            "journey_id": str(tr.get("journey_id") or ""),
                            "itinerary_leg_id": str(tr.get("itinerary_leg_id") or ""),
                            "queue_revision": updated.queue_revision,
                            "progress": float(tr.get("progress", 0.0) or 0.0),
                            "eta_minutes": tr.get("eta_minutes"),
                            "lat": round(float(updated.current_lat), 6),
                            "lng": round(float(updated.current_lng), 6),
                            "mode": str(tr.get("mode") or ""),
                            "mode_label": str(tr.get("mode_label") or ""),
                            "phase_label": str(tr.get("phase_label") or ""),
                            "journey_progress_label": str(tr.get("journey_progress_label") or ""),
                            "from_place_id": str(tr.get("from_place_id") or ""),
                            "to_place_id": str(tr.get("to_place_id") or ""),
                            "from_place_name": str(tr.get("from_place_name") or ""),
                            "to_place_name": str(tr.get("to_place_name") or ""),
                            "status": "commuting",
                        },
                    }
                    await self.broadcast_event("presence_tick", compact_delta)

        # CRITICAL ORDER (Item #14): ALWAYS sync biological/sleep routine BEFORE advancing itinerary
        # so an active sleep lock immediately settles home/bedroom & blocks non-home departures!
        try:
            routine_res = await self.sync_living_routine(force=False)
            if routine_res and routine_res.get("moved"):
                progressed += 1
        except Exception as exc:
            diagnostics.logger.debug("Periodic living routine sync skipped: %s", type(exc).__name__)

        # Clock-driven autonomous itinerary execution (real commutes, respects sleep lock, manual_override & co_present!)
        try:
            itin_res = await self.advance_itinerary(auto_plan_if_empty=True)
            if itin_res and itin_res.get("advanced"):
                progressed += 1
        except Exception as exc:
            diagnostics.logger.debug("Periodic autonomous itinerary tick skipped: %s", type(exc).__name__)

        # Lazy non-blocking pre-warming for active city ground edges (strictly cooldown-gated)
        try:
            _, active_world, _, active_place = await asyncio.to_thread(self.resolve_active_context)
            if active_world.mode == "real":
                self.schedule_prewarm_active_city_edges(
                    active_world.world_id,
                    city=active_place.city or "",
                )
        except Exception as exc:
            diagnostics.logger.debug("Lazy city edge pre-warm scheduling skipped: %s", type(exc).__name__)

        # Periodic idle SQLite WAL checkpoint(TRUNCATE) + PRAGMA optimize (every 15 min)
        try:
            await asyncio.to_thread(self.storage.maybe_run_idle_maintenance, interval_seconds=900.0)
        except Exception as exc:
            diagnostics.logger.debug("Periodic SQLite maintenance skipped: %s", type(exc).__name__)
        return progressed

    def schedule_prewarm_active_city_edges(
        self,
        world_id: str,
        *,
        city: str = "",
        cooldown_seconds: float = 300.0,
        max_edges: int = 8,
    ) -> bool:
        """Schedule a non-blocking background pre-warm of unpopulated city ground edges."""
        wid = str(world_id or "").strip()
        if not wid:
            return False
        if self._stopped or not self.routing_engine.enable_online_routing:
            return False
        cache_key = f"{wid}|{str(city or '').strip().lower()}"
        history: dict[str, float] = getattr(self, "_edge_prewarm_ts", None)
        if not isinstance(history, dict):
            history = {}
            self._edge_prewarm_ts = history
        now_m = time.monotonic()
        last_ts = history.get(cache_key, 0.0)
        if last_ts > 0.0 and (now_m - last_ts) < max(5.0, float(cooldown_seconds)):
            return False
        edges = self.storage.list_edges(wid)
        has_cold = any(
            e.origin in ("planned", "preset") and str(e.mode or "walk").lower() not in ("flight", "custom", "ferry")
            and (not e.waypoints or len(e.waypoints) <= 2)
            for e in edges
        )
        if not has_cold:
            history[cache_key] = now_m
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        history[cache_key] = now_m

        async def _run_prewarm() -> None:
            try:
                places, cur_edges = await asyncio.to_thread(self._load_places_and_edges_sync, wid)
                old = {edge.edge_id: edge for edge in cur_edges}
                coordinates = {place.place_id: (place.lat, place.lng) for place in places}

                def fill_if_current(updated: TransitEdge) -> None:
                    self._persist_prewarmed_edge_sync(wid, old, coordinates, updated)

                async with asyncio.timeout(30):
                    await self.routing_engine.prewarm_edges_async(
                        places, cur_edges, city=city, max_edges=max_edges, on_edge_updated=fill_if_current,
                    )
            except Exception as exc:
                diagnostics.logger.debug("Background edge pre-warm finished with warning: %s", type(exc).__name__)

        task = loop.create_task(_run_prewarm())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return True

    def _load_places_and_edges_sync(self, world_id: str) -> tuple[list[PlaceNode], list[TransitEdge]]:
        return self.storage.list_places(world_id), self.storage.list_edges(world_id)

    def _persist_prewarmed_edge_sync(
        self,
        wid: str,
        old: Mapping[str, TransitEdge],
        coordinates: Mapping[str, tuple[float, float]],
        updated: TransitEdge,
    ) -> None:
        if self._stopped or not self.routing_engine.enable_online_routing:
            return
        with self.storage.transaction():
            current = next((edge for edge in self.storage.list_edges(wid) if edge.edge_id == updated.edge_id), None)
            if not current or current != old.get(updated.edge_id):
                return
            for pid in (current.from_place_id, current.to_place_id):
                place = self.storage.get_place(wid, pid)
                if not place or coordinates.get(pid) != (place.lat, place.lng):
                    return
            if not self._stopped and self.routing_engine.enable_online_routing:
                self.storage.upsert_edge(updated)

    def _schedule_host_presence_notify(self, **event: Any) -> None:
        cb = self._presence_notify_fn
        if not callable(cb):
            return
        res: Any = None
        try:
            res = cb(**event)
            if inspect.isawaitable(res):
                try:
                    running = asyncio.get_running_loop()
                except RuntimeError:
                    running = None
                if running is not None and not running.is_closed():
                    running.create_task(res)
                    return
                main_loop = getattr(self, "_main_event_loop", None)
                if (
                    main_loop is not None
                    and not main_loop.is_closed()
                    and main_loop.is_running()
                    and inspect.iscoroutine(res)
                ):
                    asyncio.run_coroutine_threadsafe(res, main_loop)
                    return
                if inspect.iscoroutine(res):
                    res.close()
        except Exception as exc:
            if inspect.iscoroutine(res):
                try:
                    res.close()
                except Exception:
                    pass
            diagnostics.logger.debug("Host presence notify skipped: %s", type(exc).__name__)

    @staticmethod
    def _parse_iso_utc(raw: str | None) -> datetime | None:
        text = str(raw or "").strip()
        if not text:
            return None
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            return None
