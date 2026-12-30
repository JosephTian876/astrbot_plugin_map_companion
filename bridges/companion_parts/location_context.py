"""Spatial context, privacy filtering, CEP v1 context/globe telemetry, visual brief, and planning places mixin."""

from __future__ import annotations

import asyncio
import copy
import re
import time
from collections.abc import Mapping
from contextlib import nullcontext
from typing import Any

from .. import diagnostics
from ..extension_window import inspect_cep_request_scope
from .helpers import (
    LOCATION_SCHEMA,
    PLUGIN_ID,
    VISUAL_BRIEF_SCHEMA,
    WORLD_FAMILIARITY_LABELS,
    _GROUP_ALLOWED_PROMPT_KEYS,
    _GROUP_FORBIDDEN_CONTEXT_KEYS,
    _VISUAL_BRIEF_EXCLUDED_INTENTS,
    _truncate_chars,
    build_anti_spoiler_hint,
    build_scene_visual_brief_text,
    build_world_live_context,
    compact_prompt_context,
    estimate_compact_tokens,
    get_local_time_info,
    is_ambient_slice_fresh,
    is_place_discovered,
    resolve_discovered_place_ids,
    utc_now_iso,
)


class LocationContextMixin:
    """Spatial location computation, group privacy guards, CEP context/globe telemetry, and visual briefs."""

    # ------------------------------------------------- Callback (A): Location
    @staticmethod
    def _extract_scope_and_role(
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
    ) -> tuple[str, str | None]:
        """Extract ``(scope_kind, role_id)`` via the unified CEP scope inspector."""
        extra: dict[str, Any] = {}
        if scope is not None:
            extra["scope"] = scope
        if role_id is not None:
            extra["role_id"] = role_id
        info = inspect_cep_request_scope(request, extra=extra or None)
        return info["scope_kind"], (info["role_id"] or None)

    @staticmethod
    def _filter_prompt_context_for_scope(prompt_ctx: Mapping[str, Any], *, is_group: bool) -> dict[str, Any]:
        if not is_group:
            return dict(prompt_ctx)
        return {
            k: v
            for k, v in prompt_ctx.items()
            if k in _GROUP_ALLOWED_PROMPT_KEYS and k not in _GROUP_FORBIDDEN_CONTEXT_KEYS
        }

    @staticmethod
    def _build_compact_location_summary(
        *,
        snap: Any,
        local_time_paren: str,
        w_cond: str,
        w_temp: float,
        transit_out: Mapping[str, Any] | None,
        is_group: bool,
    ) -> str:
        """Build a concise one-line Chinese spatial summary (strictly group-safe)."""
        temp_s = f"{int(round(w_temp))}°C"
        loc_parts = [p for p in (snap.city, snap.place_name) if p]
        loc_str = "·".join(dict.fromkeys(loc_parts)) if loc_parts else (snap.place_name or "当前世界")
        if transit_out is not None:
            from_n = str(transit_out.get("from_place_name") or snap.place_name or "").strip()
            to_n = str(transit_out.get("to_place_name") or "").strip()
            m_lbl = str(transit_out.get("mode_label") or "出行").strip()
            eta = transit_out.get("eta_minutes")
            prog = transit_out.get("progress_pct")
            eta_s = f"约{eta}分钟" if eta is not None else ""
            prog_s = f"{prog}%" if prog is not None else ""
            detail = " ".join(x for x in (eta_s, prog_s) if x)
            base = f"正从{from_n}{m_lbl}前往{to_n}" + (f"（{detail}）" if detail else "")
            line = f"{base}，{w_cond} {temp_s}"
        else:
            room_part = f"（{snap.room_name}）" if snap.room_name else ""
            act_part = f"，{_truncate_chars(snap.activity, 18)}" if snap.activity else ""
            time_part = f"，{local_time_paren}" if local_time_paren else ""
            line = f"在{loc_str}{room_part}{time_part}，{w_cond} {temp_s}{act_part}"
        if not is_group:
            priv_bits: list[str] = []
            if bool(snap.co_present):
                priv_bits.append("与你同在")
            if isinstance(snap.distance_arc, Mapping):
                dk = snap.distance_arc.get("distance_km")
                if isinstance(dk, (int, float)):
                    priv_bits.append(f"相距{round(float(dk), 1)}km")
            if priv_bits:
                line = f"{line}（{'，'.join(priv_bits)}）"
        return _truncate_chars(line, 110)

    def _readonly_scope_role_key(self, eff_role_id: str) -> str:
        primary = self.service._primary_role_id()
        return "" if eff_role_id == primary else eff_role_id

    def _location_scope_context(
        self,
        *,
        is_group: bool,
        eff_role_id: str,
        user_id: str | None = None,
    ) -> Any:
        try:
            from ...core.services.role_scope import bind_scope
        except ImportError:
            from core.services.role_scope import bind_scope  # type: ignore[no-redef]
        if is_group:
            return bind_scope(user_id="", role_key="")
        clean_uid = str(user_id or "").strip()
        if clean_uid:
            return bind_scope(
                user_id=clean_uid,
                role_key=self._readonly_scope_role_key(eff_role_id),
            )
        return nullcontext()

    def _resolve_read_role_id(
        self,
        role_id: str | None,
        *,
        is_group: bool = False,
    ) -> str:
        """Pure read-only role resolution for location/CEP callbacks.

        Never writes ``role_aliases``, never calls host snapshots (preserving 0-host-reentry),
        never follows orphan ``presence_state`` rows, and never inherits ContextVar scopes in group chat.
        """
        primary = self.service._primary_role_id()
        storage = getattr(self.service, "storage", None)
        list_worlds = getattr(storage, "list_worlds", None)

        def _has_world(cand: str) -> bool:
            return bool(cand and callable(list_worlds) and list_worlds(cand))

        req = str(role_id or "").strip()
        if not req:
            if not is_group:
                scoped_fn = getattr(self.service, "_scoped_role_id", None)
                scoped = str(scoped_fn() or "").strip() if callable(scoped_fn) else ""
                if scoped and (scoped == primary or _has_world(scoped)):
                    return scoped
            return primary

        if req == primary or _has_world(req):
            return req

        pc_map = getattr(self, "_pc_to_map_role_id", None)
        mapped = str(pc_map.get(req) or "").strip() if isinstance(pc_map, Mapping) else ""
        if not mapped:
            aliases_fn = getattr(self.service, "_role_aliases", None)
            aliases = aliases_fn() if callable(aliases_fn) else {}
            if isinstance(aliases, Mapping):
                mapped = str(aliases.get(req) or "").strip()
        if mapped and (mapped == primary or _has_world(mapped)):
            return mapped

        return primary

    def _compute_location_state(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
        prompt_max_tokens: int = 120,
    ) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if scope is not None:
            extra["scope"] = scope
        if role_id is not None:
            extra["role_id"] = role_id
        if user_id is not None:
            extra["user_id"] = user_id
        scope_info = inspect_cep_request_scope(request, extra=extra or None)
        scope_kind = scope_info["scope_kind"]
        is_group = scope_kind == "group"
        eff_role_id = self._resolve_read_role_id(scope_info["role_id"] or None, is_group=is_group)
        eff_user_id = "" if is_group else str(scope_info["user_id"] or "").strip()

        with self._location_scope_context(
            is_group=is_group,
            eff_role_id=eff_role_id,
            user_id=eff_user_id or None,
        ):
            return self._compute_location_state_bound(
                scope_kind=scope_kind,
                is_group=is_group,
                eff_role_id=eff_role_id,
                eff_user_id=eff_user_id,
                prompt_max_tokens=prompt_max_tokens,
            )

    def _compute_location_state_bound(
        self,
        *,
        scope_kind: str,
        is_group: bool,
        eff_role_id: str,
        eff_user_id: str,
        prompt_max_tokens: int,
    ) -> dict[str, Any]:
        _, world, presence, place = self.service.resolve_active_context(
            role_id=eff_role_id,
            skip_host_reentry=is_group,
        )
        if is_group:
            presence, place, _ = self.service._sanitize_group_context(world, presence, place)
        snap = self.service._build_snapshot_sync(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope_kind,
        )
        time_info = get_local_time_info(snap.timezone)
        local_time_paren = str(time_info["local_time_paren"])

        w_cond = str(snap.weather.get("condition") or "晴朗")
        w_temp = round(float(snap.weather.get("temperature_c", 15.0)), 1)
        fresh_presence_slice = (
            presence.last_slice_text
            if (
                presence.last_slice_text
                and is_ambient_slice_fresh(
                    presence.last_slice_at,
                    effective_tz=snap.timezone,
                    current_solar_phase=snap.solar_phase,
                )
            )
            else ""
        )
        fresh_log_slice = ""
        if not fresh_presence_slice and snap.place_logs:
            top_log = snap.place_logs[0]
            if top_log.get("slice_text") and is_ambient_slice_fresh(
                top_log.get("arrived_at"),
                effective_tz=snap.timezone,
                current_solar_phase=snap.solar_phase,
            ):
                fresh_log_slice = str(top_log.get("slice_text") or "")
        recent_slice = fresh_presence_slice or fresh_log_slice

        transit_out: dict[str, Any] | None = None
        if snap.status == "commuting" and isinstance(snap.transit, dict):
            raw_prog = float(snap.transit.get("progress", 0.0) or 0.0)
            prog_pct = max(0, min(100, int(round(raw_prog * 100.0))))
            from_name = str(snap.transit.get("from_place_name") or snap.place_name or "")
            phase_label = str(snap.transit.get("phase_label") or "")
            if not phase_label:
                t_m = str(snap.transit.get("mode") or "walk").lower()
                if t_m == "flight":
                    phase_label = "登机起飞" if raw_prog < 0.12 else ("准备降落" if raw_prog > 0.88 else "巡航中")
                else:
                    phase_label = "行进中"
            transit_out = {
                "mode": snap.transit.get("mode", "walk"),
                "mode_label": snap.transit.get("mode_label", "步行"),
                "from_place_id": snap.transit.get("from_place_id", ""),
                "from_place_name": from_name,
                "to_place_id": snap.transit.get("to_place_id", ""),
                "to_place_name": snap.transit.get("to_place_name", ""),
                "progress": raw_prog,
                "progress_pct": prog_pct,
                "eta_minutes": snap.transit.get("eta_minutes", 1),
                "eta_at": snap.transit.get("eta_at", ""),
                "transit_phase": str(
                    snap.transit.get("transit_phase") or ("cruise" if snap.transit.get("mode") == "flight" else "en_route")
                ),
                "phase_label": phase_label,
                "realism_level": snap.transit.get("realism_level", 1),
                "is_multi_day": bool(snap.transit.get("is_multi_day", False)),
                "current_day": int(snap.transit.get("current_day", 1) or 1),
                "total_days": int(snap.transit.get("total_days", 1) or 1),
                "journey_progress_label": str(snap.transit.get("journey_progress_label") or ""),
            }

        vis_fn = getattr(self.service, "_visible_places", None)
        all_places = (
            vis_fn(world.world_id, is_group=is_group)
            if callable(vis_fn)
            else self.service.storage.list_places(world.world_id)
        )
        discovered_ids = resolve_discovered_place_ids(
            all_places,
            existing_ids=world.discovered_place_ids,
            current_place_id=place.place_id,
        )
        undiscovered_count = sum(
            1
            for p in all_places
            if not is_place_discovered(
                p,
                world_familiarity=world.world_familiarity,
                discovered_place_ids=discovered_ids,
            )
        )
        anti_spoiler_hint = build_anti_spoiler_hint(
            world.world_familiarity,
            undiscovered_count=undiscovered_count,
        )

        indoor_space = (
            None
            if is_group
            else (
                self.service.storage.get_indoor_space(place.indoor_space_id)
                if place.indoor_space_id
                else None
            )
        )
        active_room = (
            None
            if is_group
            else (
                indoor_space.find_room(snap.room_id)
                if indoor_space is not None and snap.room_id
                else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
            )
        )
        recent_change_getter = getattr(self.service, "get_recent_room_change", None)
        recent_room_change = (
            ""
            if is_group
            else (
                str(recent_change_getter(world.role_id, world.world_id) or "")
                if callable(recent_change_getter)
                else ""
            )
        )

        tz_mode = self.service._effective_timezone_mode(skip_host_reentry=is_group)
        past_visit_getter = getattr(self.service, "get_cached_past_visit_hint", None)
        past_visit_hint = (
            ""
            if is_group
            else (
                str(
                    past_visit_getter(
                        role_id=world.role_id,
                        world_id=world.world_id,
                        place_id=place.place_id,
                        scope_kind=scope_kind,
                    )
                    or ""
                )
                if callable(past_visit_getter)
                else ""
            )
        )
        prompt_raw = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label=local_time_paren,
            indoor_space=indoor_space if transit_out is None else None,
            active_room=active_room if transit_out is None else None,
            nearby_places=all_places,
            recent_room_change=recent_room_change,
            recent_slice=recent_slice,
            transit_out=transit_out,
            world_familiarity=world.world_familiarity,
            scope_kind=scope_kind,
            timezone_mode=tz_mode,
            past_visit=past_visit_hint,
            world_canon=getattr(world, "world_canon", None),
            user_home=None if is_group else self.service._user_home_dict(),
            max_tokens=prompt_max_tokens,
        )
        prompt_ctx = self._filter_prompt_context_for_scope(
            compact_prompt_context(prompt_raw, max_tokens=prompt_max_tokens),
            is_group=is_group,
        )
        compact_summary = self._build_compact_location_summary(
            snap=snap,
            local_time_paren=local_time_paren,
            w_cond=w_cond,
            w_temp=w_temp,
            transit_out=transit_out,
            is_group=is_group,
        )
        visual_brief = build_scene_visual_brief_text(
            snap=snap,
            place=place,
            indoor_space=indoor_space,
            active_room=active_room,
            max_chars=80,
        ) or _truncate_chars(f"{snap.city}{snap.place_name}，{w_cond}", 80)

        return {
            "scope_kind": scope_kind,
            "is_group": is_group,
            "user_id": eff_user_id,
            "world": world,
            "snap": snap,
            "place": place,
            "local_time_paren": local_time_paren,
            "w_cond": w_cond,
            "w_temp": w_temp,
            "recent_slice": recent_slice,
            "transit_out": transit_out,
            "discovered_ids": discovered_ids,
            "anti_spoiler_hint": anti_spoiler_hint,
            "prompt_ctx": prompt_ctx,
            "summary": compact_summary,
            "visual_brief": visual_brief,
        }

    @staticmethod
    def _quantize_light_bucket(solar_phase: str, local_time_paren: str = "") -> str:
        """Quantize minute-level time into 6 stable light buckets (prevents per-minute KV-Cache churn)."""
        sp = str(solar_phase or "").strip().lower()
        if sp in ("dawn", "sunrise"):
            return "dawn"
        if sp in ("dusk", "sunset", "golden_hour", "twilight"):
            return "dusk"
        if sp in ("night", "midnight"):
            return "night"
        m = re.search(r"(\d{1,2}):\d{2}", str(local_time_paren or ""))
        if m:
            try:
                hr = int(m.group(1))
                if 5 <= hr < 8:
                    return "dawn"
                if 8 <= hr < 11:
                    return "morning"
                if 11 <= hr < 14:
                    return "noon"
                if 14 <= hr < 17:
                    return "afternoon"
                if 17 <= hr < 20:
                    return "dusk"
                return "night"
            except ValueError:
                pass
        return "day" if sp else "afternoon"

    def _collect_room_anchor_note(self, world_id: str, place_id: str, room_name: str, role_id: str) -> str:
        """TOP 1: Return a compact <=12-token passive room-object memory cue (0 LLM calls, private-only)."""
        if not world_id or not place_id:
            return ""
        try:
            mems = self.service.storage.list_place_memories(
                world_id,
                place_id=place_id,
                include_private=True,
                limit=8,
                role_id=role_id or None,
            )
        except Exception:
            return ""
        rlow = str(room_name or "").strip().lower()
        for mem in mems or []:
            md = mem.metadata if isinstance(mem.metadata, dict) else {}
            anchor = str(md.get("geo_anchor_item") or md.get("anchor_item") or md.get("furniture") or "").strip()
            if not anchor:
                continue
            m_room = str(md.get("geo_room_name") or md.get("room_name") or "").strip().lower()
            if rlow and m_room and m_room != rlow:
                continue
            label = str(mem.title or mem.content or "").strip()
            label = " ".join(label.split())
            if label:
                return _truncate_chars(f"{anchor}:{label}", 20)
        return ""

    def _get_cep_context(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """TOP 2: Compact CEP v1 Resonance ContextProvider (strictly <= 95 tokens, KV-Cache safe, strict group privacy)."""
        if not self._is_enabled_fn():
            return None
        state = self._compute_location_state(
            request, scope=scope, role_id=role_id, user_id=user_id, prompt_max_tokens=68
        )
        is_group = bool(state.get("is_group", False))
        snap = state["snap"]
        world = state["world"]
        place = state["place"]
        light_bucket = self._quantize_light_bucket(snap.solar_phase, state.get("local_time_paren", ""))

        # Quantize summary & prompt_ctx to remove minute-level HH:MM jitter while preserving rich spatial cues.
        raw_summary = str(state["summary"] or "")
        quantized_summary = re.sub(
            r"(?<!\d)\d{1,2}:\d{2}(?!\d)(?:\s*[（(][^）)]{1,16}[）)])?",
            light_bucket,
            raw_summary,
        )
        quantized_summary = re.sub(
            r"\s*[（(][^）)]*\d{1,2}:\d{2}[^）)]*[）)]",
            f"({light_bucket})",
            quantized_summary,
        )
        summary = _truncate_chars(quantized_summary, 54)
        prompt_ctx = dict(state["prompt_ctx"])
        prompt_ctx.pop("local_time", None)
        prompt_ctx["light"] = light_bucket

        # Event-driven TTL delta slot (omitted completely when idle -> 0 extra tokens)
        if not is_group:
            eff_uid = str(state.get("user_id") or user_id or "").strip() or None
            with self._location_scope_context(
                is_group=False,
                eff_role_id=world.role_id,
                user_id=eff_uid,
            ):
                delta_text = ""
                act_fn = getattr(self.service, "_active_spatial_activity", None)
                active_act = act_fn(world.role_id, world.world_id) if callable(act_fn) else None
                recent_rc = str(prompt_ctx.pop("recent_room_change", "") or "").strip()
                if recent_rc:
                    delta_text = _truncate_chars(recent_rc, 24)
                else:
                    if isinstance(active_act, Mapping) and active_act.get("active"):
                        src_tag = str(active_act.get("source") or "").strip()
                        act_lbl = str(active_act.get("label") or active_act.get("activity") or src_tag).strip()
                        if act_lbl:
                            delta_text = _truncate_chars(act_lbl, 24)
                if delta_text:
                    prompt_ctx["delta"] = delta_text

                # Dual-city weather contrast cue when |ΔT| >= 8°C (private-only)
                care = (active_act or {}).get("weather_care")
                if isinstance(care, Mapping):
                    t_delta = care.get("delta_temperature_c")
                    if isinstance(t_delta, (int, float)) and abs(float(t_delta)) >= 8.0:
                        u_cond = str(care.get("user_weather_label") or "").strip()
                        u_temp = care.get("user_temperature_c")
                        if u_cond and isinstance(u_temp, (int, float)):
                            prompt_ctx["wx_gap"] = _truncate_chars(f"{u_cond} {int(round(float(u_temp)))}°C", 14)

                # TOP 1 passive furniture-anchored episodic memory hint (private-only, <=12 tok)
                if state.get("transit_out") is None:
                    anchor_note = self._collect_room_anchor_note(
                        world.world_id, place.place_id, str(prompt_ctx.get("room") or snap.room_name or ""), world.role_id
                    )
                    if anchor_note:
                        prompt_ctx["anchor_note"] = anchor_note
        else:
            for priv_k in ("delta", "wx_gap", "anchor_note", "recent_room_change", "past_visit"):
                prompt_ctx.pop(priv_k, None)

        out = {"summary": summary, "prompt_context": prompt_ctx}
        budget = 95
        if estimate_compact_tokens(out) > budget:
            drop_order = (
                "nearby",
                "rooms",
                "furniture",
                "familiarity",
                "timezone_mode",
                "scenery",
                "room_atmosphere",
                "recent_slice",
                "anchor_note",
                "past_visit",
                "wx_gap",
                "user_weather",
                "user_city",
                "user_live_context",
                "user_home",
                "distance_km",
                "distance_to_user_km",
                "timezone_diff_hours",
                "tz_diff_h",
                "delta",
                "co_present",
                "activity",
                "status",
                "weather",
                "light",
                "room",
            )
            for drop_k in drop_order:
                if estimate_compact_tokens(out) <= budget:
                    break
                if drop_k in prompt_ctx:
                    prompt_ctx.pop(drop_k, None)
            if estimate_compact_tokens(out) > budget:
                for lim in (42, 32, 24, 18):
                    out["summary"] = _truncate_chars(summary, lim)
                    if estimate_compact_tokens(out) <= budget:
                        break
            if estimate_compact_tokens(out) > budget:
                for k in list(prompt_ctx.keys()):
                    if k not in ("place", "city"):
                        prompt_ctx.pop(k, None)
                    if estimate_compact_tokens(out) <= budget:
                        break
        return out

    def _build_cep_globe_telemetry_projection(
        self,
        *,
        scope_kind: str,
        role_id: str | None,
        user_id: str | None = None,
        skip_host_reentry: bool = True,
    ) -> dict[str, Any]:
        is_group = scope_kind == "group"
        eff_role_id = self._resolve_read_role_id(role_id, is_group=is_group)
        clean_uid = "" if is_group else str(user_id or "").strip()
        with self._location_scope_context(
            is_group=is_group,
            eff_role_id=eff_role_id,
            user_id=clean_uid or None,
        ):
            return self._build_cep_globe_telemetry_projection_bound(
                scope_kind=scope_kind,
                is_group=is_group,
                eff_role_id=eff_role_id,
                skip_host_reentry=skip_host_reentry,
            )

    def _build_cep_globe_telemetry_projection_bound(
        self,
        *,
        scope_kind: str,
        is_group: bool,
        eff_role_id: str,
        skip_host_reentry: bool,
    ) -> dict[str, Any]:
        rid, world, presence, place = self.service.resolve_active_context(
            role_id=eff_role_id,
            skip_host_reentry=skip_host_reentry or is_group,
        )
        snap = self.service._build_snapshot_sync(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope_kind,
            skip_host_reentry=skip_host_reentry,
        )
        time_info = get_local_time_info(snap.timezone)
        w = snap.weather if isinstance(snap.weather, Mapping) else {}
        w_code = str(w.get("code") or "clear")[:24]
        w_cond = str(w.get("condition") or "晴朗")[:24]
        w_temp = w.get("temperature_c")
        w_label = (
            f"{w_cond} {int(round(float(w_temp)))}°C"
            if isinstance(w_temp, (int, float))
            else w_cond
        )
        active_room = None
        if not is_group and snap.room_id and snap.status not in ("commuting", "in_transit"):
            try:
                in_sp = self.service._resolve_indoor_for_place(world.world_id, place)
                if in_sp is not None:
                    for rm in getattr(in_sp, "rooms", ()) or ():
                        if getattr(rm, "room_id", None) == snap.room_id:
                            active_room = rm
                            break
            except Exception:
                active_room = None

        sub_label = (
            ""
            if (is_group or snap.status in ("commuting", "in_transit"))
            else _truncate_chars(snap.room_name or "", 32)
        )
        space_category = "" if is_group else self._resolve_cep_space_category(snap, active_room, place)
        action_route = (
            "view=indoor"
            if (
                not is_group
                and snap.status not in ("commuting", "in_transit")
                and snap.indoor_or_outdoor == "indoor"
                and snap.has_indoor_floorplan
            )
            else "view=map"
        )
        raw_lat = getattr(snap, "latitude", None)
        raw_lon = getattr(snap, "longitude", None)
        if raw_lat is None or raw_lon is None:
            if is_group and (place.kind or "").strip().lower() == "wishlist":
                raw_def_city = getattr(world, "default_city", None)
                raw_def_center = getattr(world, "default_center", None)
                raw_lat = (
                    raw_def_city.get("lat")
                    if isinstance(raw_def_city, Mapping) and raw_def_city.get("lat") is not None
                    else (raw_def_center.get("lat") if isinstance(raw_def_center, Mapping) else 0.0)
                )
                raw_lon = (
                    raw_def_city.get("lng")
                    if isinstance(raw_def_city, Mapping) and raw_def_city.get("lng") is not None
                    else (raw_def_center.get("lng") if isinstance(raw_def_center, Mapping) else 0.0)
                )
            else:
                raw_lat = getattr(place, "lat", 0.0)
                raw_lon = getattr(place, "lng", 0.0)
        p_lat = round(float(raw_lat or 0.0), 4)
        p_lon = round(float(raw_lon or 0.0), 4)
        primary: dict[str, Any] = {
            "label": _truncate_chars(snap.place_name or snap.city or world.name, 48),
            "sub_label": sub_label,
            "space_category": space_category,
            "action_route": action_route,
            "city": _truncate_chars(snap.city or "", 48),
            "region": _truncate_chars(snap.region or snap.city or world.name, 48),
            "lat": p_lat,
            "lon": p_lon,
            "tz": str(snap.timezone or "UTC")[:48],
            "weather": w_label,
            "weather_code": w_code,
            "weather_label": w_label,
            "weather_condition": w_cond,
            "temperature_c": round(float(w_temp), 1) if isinstance(w_temp, (int, float)) else None,
            "weather_source": str(w.get("source") or "")[:32],
            "local_time": str(time_info.get("hhmm") or snap.local_time_label or "")[:16],
            "solar_phase": str(snap.solar_phase or "day")[:16],
            "status_label": _truncate_chars(snap.activity or snap.status_line or "", 48),
        }

        companion_peer: dict[str, Any] | None = None
        arc_doc: dict[str, Any] = {
            "distance_km": None,
            "same_city": False,
            "active": False,
            "progress": None,
            "mode_label": "",
        }
        if not is_group and isinstance(snap.distance_arc, Mapping):
            arc = snap.distance_arc
            dist_km = arc.get("distance_km")
            tz_diff = arc.get("timezone_diff_hours")
            u_lat = arc.get("user_lat")
            u_lng = arc.get("user_lng")
            u_city = str(arc.get("user_city") or "").strip()
            u_wx = arc.get("user_weather") if isinstance(arc.get("user_weather"), Mapping) else {}
            same_city = bool(
                snap.co_present
                or (isinstance(dist_km, (int, float)) and float(dist_km) <= 25.0)
                or (u_city and snap.city and u_city.lower() == snap.city.lower())
            )
            if isinstance(u_lat, (int, float)) and isinstance(u_lng, (int, float)):
                u_tz = str(
                    arc.get("user_timezone")
                    or (getattr(self.service, "config", None) or {}).get("user_home_timezone")
                    or ""
                ).strip()
                u_time = str(get_local_time_info(u_tz).get("hhmm") or "") if u_tz else ""
                companion_peer = {
                    "label": "你",
                    "region": _truncate_chars(u_city or "你的城市", 48),
                    "lat": round(float(u_lat), 4),
                    "lon": round(float(u_lng), 4),
                    "local_time": u_time[:16],
                    "weather_code": str(u_wx.get("code") or "")[:24],
                    "co_present": bool(snap.co_present),
                    "distance_km": round(float(dist_km), 1) if isinstance(dist_km, (int, float)) else None,
                    "tz_diff_hours": round(float(tz_diff), 1) if isinstance(tz_diff, (int, float)) else None,
                }
            arc_doc = {
                "distance_km": round(float(dist_km), 1) if isinstance(dist_km, (int, float)) else None,
                "same_city": same_city,
                "active": bool(companion_peer is not None or snap.status == "commuting"),
                "progress": (
                    round(float(snap.transit.get("progress", 0.0) or 0.0), 3)
                    if snap.status == "commuting" and isinstance(snap.transit, Mapping)
                    else None
                ),
                "mode_label": (
                    _truncate_chars(str(snap.transit.get("mode_label") or ""), 24)
                    if snap.status == "commuting" and isinstance(snap.transit, Mapping)
                    else ""
                ),
            }

        waypoints: list[dict[str, Any]] = []
        seen_wp: set[tuple[float, float]] = {(primary["lat"], primary["lon"])}
        try:
            vis_fn = getattr(self.service, "_visible_places", None)
            cand_places = (
                vis_fn(world.world_id, is_group=is_group)
                if callable(vis_fn)
                else self.service.storage.list_places(world.world_id)
            )
            for p in cand_places:
                if is_group and (p.kind or "").strip().lower() == "wishlist":
                    continue
                plat = round(float(p.lat or 0.0), 4)
                plon = round(float(p.lng or 0.0), 4)
                if (plat == 0.0 and plon == 0.0) or (plat, plon) in seen_wp:
                    continue
                seen_wp.add((plat, plon))
                waypoints.append({"lat": plat, "lon": plon, "label": _truncate_chars(p.name or p.city or "", 48)})
                if len(waypoints) >= 6:
                    break
        except Exception:
            pass

        return {
            "provider_id": PLUGIN_ID,
            "updated_at": utc_now_iso(),
            "primary": primary,
            "companion_peer": companion_peer,
            "arc": arc_doc,
            "waypoints": waypoints,
        }

    def _globe_cache_revision(self) -> tuple[int, int]:
        rev_fn = getattr(self.service, "current_state_revision", None)
        state_rev = int(rev_fn() if callable(rev_fn) else (getattr(self.service, "_state_revision", 0) or 0))
        wx_rev = int(getattr(getattr(self.service, "weather_service", None), "revision", 0) or 0)
        return (state_rev, wx_rev)

    def _put_globe_cache(
        self,
        key: tuple[str, str | None, str],
        ts: float,
        rev: tuple[int, int],
        proj: dict[str, Any],
    ) -> None:
        with self._cache_lock:
            if key in self._globe_telemetry_cache:
                self._globe_telemetry_cache.pop(key, None)
            elif len(self._globe_telemetry_cache) >= 32:
                oldest_key = next(iter(self._globe_telemetry_cache), None)
                if oldest_key is not None:
                    self._globe_telemetry_cache.pop(oldest_key, None)
            self._globe_telemetry_cache[key] = (ts, rev, proj)

    def _schedule_globe_telemetry_refresh(
        self,
        scope_kind: str,
        role_id: str | None,
        user_id: str = "",
    ) -> None:
        """Refresh cached globe telemetry asynchronously off the 1.5s CEP hot path."""
        key = (scope_kind, role_id, user_id)
        gen = self._host_generation
        with self._cache_lock:
            existing = self._globe_refresh_tasks.get(key)
            if existing is not None and not existing.done():
                return

        async def _refresh() -> None:
            try:
                proj = await asyncio.to_thread(
                    self._build_cep_globe_telemetry_projection,
                    scope_kind=scope_kind,
                    role_id=role_id,
                    user_id=user_id,
                    skip_host_reentry=True,
                )
                if self._host_generation != gen:
                    return
                cur_rev = self._globe_cache_revision()
                self._put_globe_cache(key, time.monotonic(), cur_rev, proj)
            except Exception as exc:
                diagnostics.logger.debug("Async globe telemetry cache refresh skipped: %s", type(exc).__name__)
            finally:
                cur_task = asyncio.current_task()
                with self._cache_lock:
                    if self._globe_refresh_tasks.get(key) is cur_task:
                        self._globe_refresh_tasks.pop(key, None)

        loop = getattr(self.service, "_main_event_loop", None)
        try:
            running = asyncio.get_running_loop()
            task = running.create_task(_refresh())
            with self._cache_lock:
                self._globe_refresh_tasks[key] = task
        except RuntimeError:
            if loop is not None and not loop.is_closed() and loop.is_running():

                def _spawn() -> None:
                    with self._cache_lock:
                        if key in self._globe_refresh_tasks:
                            return
                        self._globe_refresh_tasks[key] = loop.create_task(_refresh())

                try:
                    loop.call_soon_threadsafe(_spawn)
                except RuntimeError:
                    pass

    def _get_cep_globe_telemetry(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Contract B: O(1) non-blocking telemetry projection for 3D Voxel Globe (0 host SQLite re-entry)."""
        if not self._is_enabled_fn():
            return None
        scope_kind, role_id = self._extract_scope_and_role(request, scope=scope, role_id=role_id)
        if scope_kind == "private":
            eff_uid = str(user_id or "").strip()
            if not eff_uid and request is not None:
                eff_uid = str(inspect_cep_request_scope(request).get("user_id") or "").strip()
        else:
            eff_uid = ""
        key = (scope_kind, role_id, eff_uid)
        now = time.monotonic()
        main_loop = getattr(self.service, "_main_event_loop", None)
        has_live_loop = bool(main_loop is not None and not main_loop.is_closed() and main_loop.is_running())
        if not has_live_loop:
            try:
                asyncio.get_running_loop()
                has_live_loop = True
            except RuntimeError:
                has_live_loop = False
        cur_rev = self._globe_cache_revision()
        with self._cache_lock:
            cached = self._globe_telemetry_cache.get(key)
        if has_live_loop and cached is not None:
            cached_at, cached_rev, payload = cached
            if (now - cached_at) > self._globe_telemetry_ttl_s or cached_rev != cur_rev:
                self._schedule_globe_telemetry_refresh(scope_kind, role_id, eff_uid)
            return copy.deepcopy(payload)
        # Cold miss (or sync unit test without running loop): build fast projection with skip_host_reentry=True
        proj = self._build_cep_globe_telemetry_projection(
            scope_kind=scope_kind,
            role_id=role_id,
            user_id=eff_uid,
            skip_host_reentry=True,
        )
        if has_live_loop:
            self._put_globe_cache(key, now, cur_rev, proj)
        return copy.deepcopy(proj)

    @staticmethod
    def _resolve_cep_space_category(snap: Any, active_room: Any, place: Any) -> str:
        """Map live snapshot/room/place onto the 12-item neutral CEP v1 ``space_category`` enum."""
        status = str(getattr(snap, "status", "") or "").strip().lower()
        if status in ("commuting", "in_transit"):
            return "commute"

        room_kind_map = {
            "bedroom": "bedroom",
            "master_bedroom": "bedroom",
            "guest_bedroom": "bedroom",
            "sleep": "bedroom",
            "living": "living_room",
            "living_room": "living_room",
            "lounge": "living_room",
            "tea": "living_room",
            "hallway": "living_room",
            "parlor": "living_room",
            "kitchen": "kitchen",
            "dining": "kitchen",
            "dining_room": "kitchen",
            "pantry": "kitchen",
            "study": "study",
            "office": "study",
            "library": "study",
            "atelier": "study",
            "alchemy": "study",
            "observatory": "study",
            "studio": "study",
            "balcony": "balcony",
            "terrace": "balcony",
            "veranda": "balcony",
            "rooftop": "balcony",
            "bathroom": "bathroom",
            "bath": "bathroom",
            "washroom": "bathroom",
            "music": "music",
            "piano": "music",
            "piano_room": "music",
            "music_room": "music",
            "rehearsal": "music",
            "courtyard": "yard",
            "garden": "yard",
            "yard": "yard",
            "patio": "yard",
            "cafe": "cafe",
            "teahouse": "cafe",
            "coffee": "cafe",
        }
        if active_room is not None or getattr(snap, "room_id", None):
            rk = str(getattr(active_room, "kind", "") or "").strip().lower()
            if rk in room_kind_map:
                return room_kind_map[rk]
            rid_tok = str(getattr(snap, "room_id", "") or getattr(active_room, "room_id", "") or "").strip().lower()
            if rid_tok in room_kind_map:
                return room_kind_map[rid_tok]
            for key, cat in (
                ("piano", "music"),
                ("music", "music"),
                ("bed", "bedroom"),
                ("living", "living_room"),
                ("kitchen", "kitchen"),
                ("dining", "kitchen"),
                ("study", "study"),
                ("library", "study"),
                ("office", "study"),
                ("balcony", "balcony"),
                ("bath", "bathroom"),
                ("yard", "yard"),
                ("garden", "yard"),
                ("courtyard", "yard"),
                ("cafe", "cafe"),
            ):
                if key in rid_tok:
                    return cat
            if getattr(snap, "indoor_or_outdoor", "") == "indoor":
                return "other"

        place_kind = str(getattr(place, "kind", "") or getattr(snap, "place_kind", "") or "").strip().lower()
        place_kind_map = {
            "cafe": "cafe",
            "coffee": "cafe",
            "teahouse": "cafe",
            "bakery": "cafe",
            "restaurant": "cafe",
            "bistro": "cafe",
            "concert": "music",
            "music": "music",
            "opera": "music",
            "theater": "music",
            "conservatory": "music",
            "park": "yard",
            "garden": "yard",
            "yard": "yard",
            "courtyard": "yard",
            "plaza": "yard",
            "library": "study",
            "school": "study",
            "campus": "study",
            "university": "study",
            "museum": "study",
            "bookstore": "study",
            "office": "study",
            "studio": "study",
            "home": "living_room",
            "apartment": "living_room",
            "residence": "living_room",
            "cottage": "living_room",
            "house": "living_room",
        }
        if place_kind in place_kind_map:
            return place_kind_map[place_kind]
        return "outing"

    @staticmethod
    def _should_suppress_visual_brief(request: Any) -> bool:
        """Return True for image.edit / cosplay / reference-edit intents so indoor furniture never pollutes them."""
        if request is None:
            return False
        values: list[str] = []
        fields = ("action", "purpose", "intent", "task_kind", "mode", "operation", "kind", "tool_name", "scene_kind")
        if isinstance(request, Mapping):
            for key in fields:
                v = request.get(key)
                if v is not None:
                    values.append(str(v))
            tags = request.get("tags") or request.get("exclude_actions")
            if isinstance(tags, (list, tuple, set)):
                values.extend(str(t) for t in tags)
            if request.get("skip_location_background") or request.get("is_cosplay") or request.get("is_image_edit"):
                return True
        else:
            for key in fields:
                v = getattr(request, key, None)
                if v is not None:
                    values.append(str(v))
            if (
                getattr(request, "skip_location_background", False)
                or getattr(request, "is_cosplay", False)
                or getattr(request, "is_image_edit", False)
            ):
                return True
        for raw in values:
            tok = raw.strip().lower()
            if not tok:
                continue
            if tok in _VISUAL_BRIEF_EXCLUDED_INTENTS:
                return True
            if "cosplay" in tok or "image.edit" in tok or "image_edit" in tok or "outfit_swap" in tok:
                return True
        return False

    def _get_cep_visual_brief(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Compact CEP v1/v2 ``get_visual_brief`` callback (strictly skipped for image.edit & cosplay)."""
        if not self._is_enabled_fn():
            return None
        if self._should_suppress_visual_brief(request):
            return None
        res = self.get_scene_visual_brief(request, scope=scope, role_id=role_id, user_id=user_id)
        if not isinstance(res, Mapping):
            return None
        brief = _truncate_chars(str(res.get("brief") or res.get("summary") or "").strip(), 80)
        if not brief:
            brief = _truncate_chars(str(res.get("place_name") or "当前场景"), 80)
        return {
            "summary": brief,
            "usage_hints": ["daily_selfie", "chat_ambient"],
            "exclude_actions": ["image.edit", "cosplay"],
        }

    def get_live_location(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return ``companion.world-location.v1`` Single-Source-of-Truth location snapshot."""
        if not self._is_enabled_fn():
            return None
        state = self._compute_location_state(
            request, scope=scope, role_id=role_id, user_id=user_id, prompt_max_tokens=120
        )
        is_group = state["is_group"]
        world = state["world"]
        snap = state["snap"]
        w_cond = state["w_cond"]
        w_temp = state["w_temp"]

        payload: dict[str, Any] = {
            "schema": LOCATION_SCHEMA,
            "summary": state["summary"],
            "visual_brief": state["visual_brief"],
            "world_id": snap.world_id,
            "world_mode": snap.world_mode,
            "place_id": snap.place_id,
            "place_name": snap.place_name,
            "place_kind": snap.place_kind,
            "indoor_or_outdoor": snap.indoor_or_outdoor,
            "floor_id": snap.floor_id,
            "floor_label": snap.floor_label,
            "room_id": snap.room_id,
            "room_name": snap.room_name,
            "city": snap.city,
            "region": snap.region,
            "latitude": snap.latitude,
            "longitude": snap.longitude,
            "timezone": snap.timezone,
            "timezone_mode": self.service._effective_timezone_mode(skip_host_reentry=is_group),
            "local_time": state["local_time_paren"],
            "weather": {
                "condition": w_cond,
                "code": str(snap.weather.get("code") or "clear"),
                "temperature_c": w_temp,
                "humidity_pct": int(snap.weather.get("humidity_pct", 60)),
                "solar_phase": snap.solar_phase,
            },
            "status": snap.status,
            "activity": snap.activity,
            "transit": state["transit_out"],
            "queued_next_place_id": snap.queued_next_place_id,
            "queued_next_place_name": snap.queued_next_place_name,
            "familiarity_label": snap.familiarity_label,
            "world_familiarity": world.world_familiarity,
            "world_familiarity_label": WORLD_FAMILIARITY_LABELS.get(world.world_familiarity, "大致熟知"),
            "discovered_place_ids": state["discovered_ids"],
            "anti_spoiler_hint": state["anti_spoiler_hint"],
            "recent_slice": state["recent_slice"],
            "prompt_context": state["prompt_ctx"],
        }

        # PRIVACY RED LINE: strip private user-relative fields in group scope!
        if not is_group:
            payload["co_present"] = bool(snap.co_present)
            if isinstance(snap.distance_arc, dict):
                payload["distance_to_user_km"] = snap.distance_arc.get("distance_km")
                payload["timezone_diff_hours"] = snap.distance_arc.get("timezone_diff_hours")
        else:
            for forbidden_k in _GROUP_FORBIDDEN_CONTEXT_KEYS:
                payload.pop(forbidden_k, None)

        return payload

    # ------------------------------------------ Callback (B): Planning Places
    def get_planning_places(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return at most 15 places for ``companion_v2/agenda`` schedule planning."""
        if not self._is_enabled_fn():
            return []
        req = dict(request) if isinstance(request, Mapping) else {}
        scope_kind, extracted_role_id = self._extract_scope_and_role(
            request, scope=scope, role_id=role_id
        )
        is_group = scope_kind == "group"
        eff_role_id = self._resolve_read_role_id(extracted_role_id, is_group=is_group)
        raw_limit = req.get("limit") if req else getattr(request, "limit", None)
        try:
            parsed_limit = int(raw_limit) if raw_limit not in (None, "", False) else 15
        except (TypeError, ValueError):
            parsed_limit = 15
        if parsed_limit <= 0:
            parsed_limit = 15
        limit = max(1, min(15, parsed_limit))
        _, world, _, _ = self.service.resolve_active_context(
            role_id=eff_role_id,
            skip_host_reentry=is_group,
        )
        vis_fn = getattr(self.service, "_visible_places", None)
        places = (
            vis_fn(world.world_id, is_group=is_group)
            if callable(vis_fn)
            else self.service.storage.list_places(world.world_id)
        )
        if is_group:
            places = [
                p for p in places if str(getattr(p, "kind", "") or "").strip().lower() != "wishlist"
            ]
        return [
            {
                "place_id": p.place_id,
                "name": p.name,
                "city": p.city,
                "kind": p.kind,
                "summary": _truncate_chars(p.summary or p.subtitle, 60),
                "fog_state": p.fog_state,
            }
            for p in places[:limit]
        ]

    # --------------------------------------- Callback (D): Scene Visual Brief
    def get_scene_visual_brief(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return ``companion.world-visual-brief.v1`` with ``brief`` strictly <= 80 chars (suppressed for image.edit/cosplay)."""
        if not self._is_enabled_fn():
            return None
        if self._should_suppress_visual_brief(request):
            return None
        extra: dict[str, Any] = {}
        if scope is not None:
            extra["scope"] = scope
        if role_id is not None:
            extra["role_id"] = role_id
        if user_id is not None:
            extra["user_id"] = user_id
        scope_info = inspect_cep_request_scope(request, extra=extra or None)
        scope_kind = scope_info["scope_kind"]
        is_group = scope_kind == "group"
        eff_role_id = self._resolve_read_role_id(scope_info["role_id"] or None, is_group=is_group)
        eff_user_id = "" if is_group else str(scope_info["user_id"] or "").strip()
        with self._location_scope_context(
            is_group=is_group,
            eff_role_id=eff_role_id,
            user_id=eff_user_id or None,
        ):
            _, world, presence, place = self.service.resolve_active_context(
                role_id=eff_role_id,
                skip_host_reentry=is_group,
            )
            if is_group:
                presence, place, _ = self.service._sanitize_group_context(world, presence, place)
            snap = self.service._build_snapshot_sync(
                world=world, presence=presence, place=place, scope_kind=scope_kind
            )
            w_code = str(snap.weather.get("code") or "clear")
            w_cond = str(snap.weather.get("condition") or "晴朗")
            indoor_space = (
                None
                if is_group
                else (
                    self.service.storage.get_indoor_space(place.indoor_space_id)
                    if place.indoor_space_id
                    else None
                )
            )
            active_room = (
                None
                if is_group
                else (
                    indoor_space.find_room(snap.room_id)
                    if indoor_space is not None and snap.room_id
                    else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
                )
            )
            brief = build_scene_visual_brief_text(
                snap=snap,
                place=place,
                indoor_space=indoor_space,
                active_room=active_room,
                max_chars=80,
            ) or _truncate_chars(f"{snap.city}{snap.place_name}，{w_cond}", 80)

            lighting_tags = [snap.solar_phase, w_code, snap.indoor_or_outdoor]
            if snap.city:
                lighting_tags.append(snap.city)
            if indoor_space is not None and getattr(indoor_space, "house_style", ""):
                lighting_tags.append(str(indoor_space.house_style))

            return {
                "schema": VISUAL_BRIEF_SCHEMA,
                "place_id": snap.place_id,
                "place_name": snap.place_name,
                "indoor_or_outdoor": snap.indoor_or_outdoor,
                "solar_phase": snap.solar_phase,
                "weather_code": w_code,
                "brief": brief,
                "summary": brief,
                "lighting_tags": lighting_tags,
            }
