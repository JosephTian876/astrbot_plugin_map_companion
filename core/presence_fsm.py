"""Zero-token Presence FSM, anti-repetition schedule deduplicator, and
Single-Source-of-Truth ``build_scene_snapshot`` builder.

STRICT INVARIANTS:
1. ``place_logs`` in ``SceneSnapshot`` MUST ONLY contain records where
   ``log.place_id == current_place.place_id`` (zero cross-location leaks!).
2. ``weather``, ``solar_phase``, and ``indoor_or_outdoor`` are aligned in one
   canonical snapshot shared by Map, Header, Indoor SVG, and VN Scene Stage.
3. ``scope_kind == "group"`` strictly strips ``co_present``, ``distance_arc``,
   and all ``visibility == "private_pair"`` logs/messages.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from .coord_transform import compute_cumulative_ratios, haversine_km, interpolate_polyline
from .fog_of_war import build_anti_spoiler_hint, format_familiarity_label
from .weather_service import compute_timezone_diff_hours, get_local_time_info
from .world_models import (
    MOOD_LABELS,
    IndoorSpace,
    JourneyLog,
    PlaceNode,
    PresenceState,
    SceneMessage,
    SceneSnapshot,
    WeatherInfo,
    World,
    new_id,
    utc_now_iso,
)

_WHITESPACE_RE = re.compile(r"[\s·•\-—_,，。!！?？:：()（）]+")


def _normalize_block_text(text: str) -> str:
    return _WHITESPACE_RE.sub("", (text or "").strip().lower())


def _bigram_jaccard(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    set_a = {a[i : i + 2] for i in range(max(1, len(a) - 1))}
    set_b = {b[i : i + 2] for i in range(max(1, len(b) - 1))}
    union = len(set_a | set_b)
    return len(set_a & set_b) / union if union else 0.0


def deduplicate_schedule_items(
    items: Iterable[Mapping[str, Any]],
    *,
    similarity_threshold: float = 0.80,
) -> tuple[list[dict[str, Any]], int]:
    """Remove consecutive identical or near-identical schedule blocks.

    Returns ``(deduped_items, removed_count)``.
    """
    accepted: list[dict[str, Any]] = []
    removed = 0
    prev_place = ""
    prev_title = ""
    prev_detail = ""

    for raw in items:
        item = dict(raw)
        place_id = str(item.get("place_id") or "").strip().lower()
        title_norm = _normalize_block_text(str(item.get("title") or item.get("activity") or ""))
        detail_norm = _normalize_block_text(str(item.get("detail") or ""))

        if accepted:
            same_place = (not place_id and not prev_place) or (place_id == prev_place)
            title_sim = _bigram_jaccard(title_norm, prev_title)
            combined_prev = f"{prev_title}{prev_detail}"
            combined_curr = f"{title_norm}{detail_norm}"
            combined_sim = _bigram_jaccard(combined_curr, combined_prev)
            if same_place and (
                (title_norm and title_norm == prev_title)
                or title_sim >= similarity_threshold
                or combined_sim >= similarity_threshold
            ):
                removed += 1
                continue

        accepted.append(item)
        prev_place = place_id
        prev_title = title_norm
        prev_detail = detail_norm

    return accepted, removed


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


DEFAULT_CO_PRESENT_TTL_MINUTES: float = 90.0


def compute_co_present_expires_at(
    now_utc: datetime | None = None,
    *,
    ttl_minutes: float = DEFAULT_CO_PRESENT_TTL_MINUTES,
) -> str:
    """Return UTC ISO-8601 expiration timestamp for an active ``co_present`` session."""
    base = now_utc or datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    else:
        base = base.astimezone(timezone.utc)
    ttl = max(1.0, float(ttl_minutes or DEFAULT_CO_PRESENT_TTL_MINUTES))
    return (base + timedelta(minutes=ttl)).isoformat(timespec="seconds")


def is_co_present_expired(
    presence: PresenceState,
    *,
    now_utc: datetime | None = None,
    default_ttl_minutes: float = DEFAULT_CO_PRESENT_TTL_MINUTES,
) -> bool:
    """Return True when ``presence.co_present`` has exceeded its explicit or idle heartbeat TTL."""
    if not presence.co_present:
        return False
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    else:
        now = now.astimezone(timezone.utc)
    exp_dt = _parse_iso(getattr(presence, "co_present_expires_at", ""))
    if exp_dt is not None:
        return now >= exp_dt
    # Legacy / migrated rows without co_present_expires_at: fall back to updated_at + default TTL
    upd_dt = _parse_iso(presence.updated_at)
    if upd_dt is None:
        return False
    ttl = max(1.0, float(default_ttl_minutes or DEFAULT_CO_PRESENT_TTL_MINUTES))
    return now >= (upd_dt + timedelta(minutes=ttl))


class PresenceFSM:
    """Zero-token finite state machine for spatial presence and live transit."""

    VALID_STATES = frozenset({"staying", "commuting", "co_present", "observing"})

    @staticmethod
    def advance_commute(
        presence: PresenceState,
        *,
        now_utc: datetime | None = None,
    ) -> tuple[PresenceState, bool]:
        """Advance active commute progress and interpolate coordinates.

        Returns ``(updated_presence, arrived_now)``.
        """
        if presence.state != "commuting" or not isinstance(presence.transit, dict):
            return presence, False

        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        transit = dict(presence.transit)
        started = _parse_iso(transit.get("started_at"))
        eta = _parse_iso(transit.get("eta_at"))
        if started is None or eta is None or eta <= started:
            transit["progress"] = 1.0
            transit["eta_minutes"] = 0
            return replace(presence, transit=transit, updated_at=now.isoformat(timespec="seconds")), True

        total_sec = max(1.0, (eta - started).total_seconds())
        elapsed_sec = max(0.0, (now - started).total_seconds())
        progress = max(0.0, min(1.0, elapsed_sec / total_sec))
        remaining_real_min = max(
            0,
            int(math.ceil(float(transit.get("duration_min", 10.0)) * (1.0 - progress))),
        )
        transit["progress"] = round(progress, 4)
        transit["eta_minutes"] = remaining_real_min

        # Multi-day journey progress (e.g., "行进中 · 第 1/5 天" vs "预计 18 分钟抵达")
        total_days = max(1, int(transit.get("total_days") or 1))
        if total_days == 1 and float(transit.get("duration_min", 0.0)) >= 1440.0:
            total_days = max(2, int(math.ceil(float(transit.get("duration_min", 1440.0)) / 1440.0)))
        is_multi_day = bool(transit.get("is_multi_day", total_days >= 2)) and total_days >= 2
        if is_multi_day:
            current_day = total_days if progress >= 1.0 else min(total_days, max(1, int(math.floor(progress * total_days)) + 1))
            transit["is_multi_day"] = True
            transit["total_days"] = total_days
            transit["current_day"] = current_day
            transit["journey_progress_label"] = f"行进中 · 第 {current_day}/{total_days} 天"
            transit.setdefault("route_estimate_label", f"全程约 {total_days} 天")
        else:
            transit["is_multi_day"] = False
            transit["total_days"] = 1
            transit["current_day"] = 1
            if remaining_real_min <= 0:
                transit["journey_progress_label"] = "即将抵达"
            elif remaining_real_min < 60:
                transit["journey_progress_label"] = f"预计 {remaining_real_min} 分钟抵达"
            else:
                hrs, mins = divmod(remaining_real_min, 60)
                transit["journey_progress_label"] = (
                    f"预计 {hrs} 小时抵达" if mins == 0 else f"预计 {hrs} 小时 {mins} 分抵达"
                )

        waypoints = transit.get("waypoints") or []
        lat, lng = presence.current_lat, presence.current_lng
        if waypoints:
            geographic = transit.get("geographic", transit.get("mode") != "custom")
            ratios = transit.get("cumulative_ratios")
            if not isinstance(ratios, list) or len(ratios) != len(waypoints):
                ratios = compute_cumulative_ratios(waypoints, geographic=geographic)
                transit["cumulative_ratios"] = ratios
            lat, lng = interpolate_polyline(
                waypoints, progress, cumulative_ratios=ratios, geographic=geographic,
            )
            transit["current_lat"] = lat
            transit["current_lng"] = lng

        # Derive canonical transit_phase & phase_label for UI, scene art & chat context
        t_mode = str(transit.get("mode") or "walk").strip().lower()
        phase_key = "en_route"
        phase_label = "行进中"
        legs = transit.get("legs")
        if isinstance(legs, list) and legs:
            # Resolve active leg based on cumulative distance/duration share
            total_dur = sum(max(1.0, float(lg.get("duration_min") or 1.0)) for lg in legs if isinstance(lg, Mapping))
            cursor = 0.0
            active_leg: Mapping[str, Any] | None = None
            for lg in legs:
                if not isinstance(lg, Mapping):
                    continue
                span = max(1.0, float(lg.get("duration_min") or 1.0)) / max(1.0, total_dur)
                if progress <= cursor + span + 1e-6:
                    active_leg = lg
                    leg_t = (progress - cursor) / max(1e-6, span)
                    break
                cursor += span
            else:
                active_leg = legs[-1] if isinstance(legs[-1], Mapping) else None
                leg_t = 1.0
            if active_leg is not None:
                pk = str(active_leg.get("phase_kind") or "").strip().lower()
                lm = str(active_leg.get("mode") or t_mode).strip().lower()
                if pk == "flight" or lm == "flight":
                    if leg_t < 0.14:
                        phase_key, phase_label = "boarding", "登机起飞"
                    elif leg_t > 0.86:
                        phase_key, phase_label = "landing", "准备降落"
                    else:
                        phase_key, phase_label = "cruise", "巡航中"
                elif pk == "rail" or lm in ("rail", "subway", "tram"):
                    phase_key, phase_label = "en_route", f"{active_leg.get('label') or '轨道交通'}接驳中"
                else:
                    phase_key, phase_label = "en_route", f"{active_leg.get('label') or '地面接驳'}中"
                transit["active_leg_mode"] = lm
                transit["active_leg_label"] = str(active_leg.get("label") or "")
        elif t_mode == "flight":
            if progress < 0.12:
                phase_key, phase_label = "boarding", "登机起飞"
            elif progress > 0.88:
                phase_key, phase_label = "landing", "准备降落"
            else:
                phase_key, phase_label = "cruise", "巡航中"
        elif t_mode in ("rail", "subway", "tram", "bus"):
            phase_key, phase_label = "en_route", "乘车中"
        elif t_mode == "ferry":
            phase_key, phase_label = "en_route", "航行中"
        elif t_mode in ("car", "taxi"):
            phase_key, phase_label = "en_route", "行驶中"
        elif t_mode == "bike":
            phase_key, phase_label = "en_route", "骑行中"
        elif t_mode == "walk":
            phase_key, phase_label = "en_route", "步行中"
        transit["transit_phase"] = phase_key
        transit["phase_label"] = phase_label

        updated = replace(
            presence,
            current_lat=lat,
            current_lng=lng,
            transit=transit,
            updated_at=now.isoformat(timespec="seconds"),
        )
        return updated, progress >= 1.0

    @staticmethod
    def apply_action(
        presence: PresenceState,
        *,
        action: str,
        place: PlaceNode,
        indoor_space: IndoorSpace | None = None,
        room_id: str | None = None,
        mood: str | None = None,
        mood_label: str | None = None,
        mood_note: str | None = None,
        co_present_ttl_minutes: float = DEFAULT_CO_PRESENT_TTL_MINUTES,
    ) -> PresenceState:
        """Apply a user presence interaction (join / observe / leave / enter_room / set_mood)."""
        act = (action or "observe").strip().lower()
        now = utc_now_iso()
        new_mood = (mood or presence.mood or "calm").strip().lower()
        clean_label = str(mood_label or "").strip()[:12]
        new_mood_label = clean_label or MOOD_LABELS.get(new_mood, presence.mood_label or "平静")

        if act == "set_mood":
            clean_note = str(mood_note or "").strip()[:80]
            return replace(
                presence,
                mood=new_mood,
                mood_label=new_mood_label,
                custom_mood_note=clean_note,
                updated_at=now,
            )

        if act == "enter_room":
            resolved_room = room_id
            room_name = ""
            if indoor_space is not None:
                found = indoor_space.find_room(room_id)
                if found is None and indoor_space.rooms and room_id not in (None, ""):
                    found = indoor_space.rooms[0]
                if found is not None:
                    resolved_room = found.room_id
                    room_name = found.name
                    status_line = found.ambient_text or presence.status_line
                else:
                    resolved_room = None
                    status_line = presence.status_line
            else:
                resolved_room = None
                status_line = presence.status_line
            act_text = f"在{place.name} · {room_name}" if room_name else presence.activity
            return replace(
                presence,
                current_place_id=place.place_id,
                room_id=resolved_room,
                activity=act_text,
                status_line=status_line,
                updated_at=now,
            )

        if act == "join":
            next_state = "commuting" if presence.state == "commuting" else "co_present"
            room_text = ""
            if indoor_space and room_id:
                found = indoor_space.find_room(room_id)
                if found:
                    room_text = f"（{found.name}）"
            status_line = (
                f"你走到了她身旁，一起在{place.name}{room_text}度过此刻。"
                if next_state != "commuting"
                else f"你正陪着她一起在前往{place.name}的路上。"
            )
            return replace(
                presence,
                state=next_state,
                presence_mode="co_present",
                co_present=True,
                co_present_expires_at=compute_co_present_expires_at(ttl_minutes=co_present_ttl_minutes),
                room_id=room_id if room_id is not None else presence.room_id,
                mood="warm" if mood is None else new_mood,
                mood_label=MOOD_LABELS.get("warm" if mood is None else new_mood, "暖意"),
                status_line=status_line,
                updated_at=now,
            )

        if act == "leave":
            next_state = "commuting" if presence.state == "commuting" else "staying"
            return replace(
                presence,
                state=next_state,
                presence_mode="staying",
                co_present=False,
                co_present_expires_at="",
                mood="calm" if mood is None else new_mood,
                mood_label=MOOD_LABELS.get("calm" if mood is None else new_mood, "平静"),
                status_line=f"各自回归日常节奏，她仍在{place.name}。",
                updated_at=now,
            )

        # Default: observe — restore ambient observation status_line instead of leaving co_present copy behind
        next_state = "commuting" if presence.state == "commuting" else "observing"
        resolved_room_id = room_id if room_id is not None else presence.room_id
        room_obj = indoor_space.find_room(resolved_room_id) if (indoor_space and resolved_room_id) else None
        if next_state == "commuting":
            observe_status = f"正远远关注着她前往{place.name}的行程。"
        elif room_obj is not None and room_obj.ambient_text:
            observe_status = room_obj.ambient_text
        elif room_obj is not None:
            observe_status = f"正悄悄留意着她在{place.name}（{room_obj.name}）的此刻。"
        elif place.summary:
            observe_status = place.summary
        else:
            observe_status = f"正悄悄留意着她在{place.name}的此刻。"
        return replace(
            presence,
            state=next_state,
            presence_mode="observing",
            co_present=False,
            co_present_expires_at="",
            status_line=observe_status,
            updated_at=now,
        )


def _strip_bilingual_paren(text: str) -> str:
    return re.sub(r"\s*[\(（][^)）]*[\)）]\s*", "", str(text or "")).strip()


def build_distance_arc(
    *,
    user_city: str,
    user_lat: float,
    user_lng: float,
    user_timezone: str,
    target_place: PlaceNode,
    current_lat: float,
    current_lng: float,
    user_label: str | None = None,
    source: str = "static",
    address_precision: str = "district",
    user_accuracy_m: float | None = None,
    user_gcj02: Mapping[str, float] | None = None,
    user_weather: Mapping[str, Any] | None = None,
    role_timezone_mode: str = "follow_user",
    now_utc: datetime | None = None,
    transit: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute geodesic distance arc and timezone diff label (supports live phone GPS)."""
    dist_km = int(round(haversine_km(user_lat, user_lng, current_lat, current_lng)))
    tz_mode = "role_city" if str(role_timezone_mode or "").strip().lower() == "role_city" else "follow_user"
    is_commuting = isinstance(transit, Mapping) and bool(
        transit.get("to_place_id") or transit.get("to_place_name") or transit.get("mode")
    )
    target_city = target_place.city or target_place.name
    if is_commuting:
        t_mode = str(transit.get("mode") or "").strip().lower()
        to_city_raw = str(transit.get("to_city") or "").strip()
        to_place_raw = _strip_bilingual_paren(str(transit.get("to_place_name") or ""))
        dest_tag = to_city_raw or to_place_raw
        is_cross_city = bool(
            t_mode == "flight"
            or (to_city_raw and target_place.city and to_city_raw != target_place.city)
            or float(transit.get("distance_km") or 0.0) >= 50.0
        )
        if is_cross_city:
            if t_mode == "flight":
                target_city = f"飞往{dest_tag}途中" if dest_tag else "飞行途中"
            else:
                target_city = f"前往{dest_tag}途中" if dest_tag else "旅途中"
        elif dest_tag and not target_place.city:
            target_city = f"前往{dest_tag}途中"
    display_origin = (user_label or "").strip() or user_city
    if tz_mode == "follow_user":
        tz_diff = 0.0
        tz_part = "同频陪伴"
    else:
        tz_diff = compute_timezone_diff_hours(target_place.timezone, user_timezone, now_utc)
        abs_diff = abs(tz_diff)
        if abs_diff < 0.05:
            tz_part = "无时差"
        elif abs(abs_diff - round(abs_diff)) < 0.05:
            tz_part = f"时差 {int(round(abs_diff))}h"
        else:
            tz_part = f"时差 {abs_diff:.1f}h"

    same_city = (not is_commuting) and (
        user_city == target_city or (bool(target_city) and target_city in display_origin)
    )
    compact_origin = (user_city or "").strip() or display_origin
    if len(compact_origin) > 10:
        compact_origin = compact_origin[:10].rstrip()
    if dist_km <= 3 and same_city:
        label = f"{display_origin} · 同城相伴 · {tz_part}"
        compact_label = f"{compact_origin} · 同城相伴 · {tz_part}"
    else:
        label = f"{display_origin} ↔ {target_city} · {dist_km:,} km · {tz_part}"
        compact_label = f"{compact_origin} ↔ {target_city} · {dist_km:,} km · {tz_part}"

    arc: dict[str, Any] = {
        "user_city": user_city,
        "user_label": display_origin,
        "user_lat": round(float(user_lat), 6),
        "user_lng": round(float(user_lng), 6),
        "target_city": target_city,
        "target_lat": round(float(current_lat), 6),
        "target_lng": round(float(current_lng), 6),
        "distance_km": dist_km,
        "timezone_mode": tz_mode,
        "timezone_diff_hours": int(round(tz_diff)) if abs(tz_diff - round(tz_diff)) < 0.05 else tz_diff,
        "label": label,
        "compact_label": compact_label,
        "source": source or "static",
        "address_precision": address_precision or "district",
    }
    if user_accuracy_m is not None:
        arc["user_accuracy_m"] = round(max(0.0, float(user_accuracy_m)), 1)
    if isinstance(user_gcj02, Mapping) and "lat" in user_gcj02 and "lng" in user_gcj02:
        arc["user_gcj02"] = {
            "lat": round(float(user_gcj02["lat"]), 6),
            "lng": round(float(user_gcj02["lng"]), 6),
        }
    if isinstance(user_weather, Mapping) and user_weather.get("condition"):
        arc["user_weather"] = {
            "condition": str(user_weather.get("condition") or ""),
            "code": str(user_weather.get("code") or "clear"),
            "temperature_c": round(float(user_weather.get("temperature_c", 20.0)), 1),
        }
    return arc


def build_scene_snapshot(
    *,
    world: World,
    place: PlaceNode,
    presence: PresenceState,
    weather: WeatherInfo,
    logs: Iterable[JourneyLog],
    messages: Iterable[SceneMessage],
    indoor_space: IndoorSpace | None = None,
    user_home: Mapping[str, Any] | None = None,
    user_live_context: Mapping[str, Any] | None = None,
    user_weather: WeatherInfo | None = None,
    scope_kind: str = "private",
    role_timezone_mode: str = "follow_user",
    fallback_user_timezone: str | None = None,
    queued_next_place_name: str | None = None,
    undiscovered_place_count: int = 0,
    live_mood: Mapping[str, Any] | None = None,
    now_utc: datetime | None = None,
    effective_timezone_override: str | None = None,
    sleep_state: Mapping[str, Any] | None = None,
) -> SceneSnapshot:
    """Build the canonical Single-Source-of-Truth ``SceneSnapshot``.

    Enforces:
    - ``place_logs`` strictly filtered by ``log.place_id == place.place_id``.
    - Weather + solar_phase + indoor_or_outdoor aligned from one source.
    - Private fields stripped when ``scope_kind == "group"``.
    """
    is_group = (scope_kind or "private").strip().lower() == "group"
    tz_mode = "role_city" if str(role_timezone_mode or "").strip().lower() == "role_city" else "follow_user"
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    tz_override = str(effective_timezone_override or "").strip()
    effective_tz = (
        tz_override
        or (
            str((user_home or {}).get("timezone") or fallback_user_timezone or place.timezone or "Asia/Shanghai")
            if tz_mode == "follow_user"
            else place.timezone
        )
    )
    time_info = get_local_time_info(effective_tz, now)
    # In 同频陪伴 / authoritative effective_timezone mode, solar_phase MUST follow the
    # effective timezone clock rather than letting geographic place weather force night/day mismatch!
    if tz_mode == "follow_user" or tz_override:
        solar_phase = str(time_info["solar_phase"])
    else:
        solar_phase = weather.solar_phase or str(time_info["solar_phase"])

    # Determine effective indoor/outdoor and room info
    has_indoor = indoor_space is not None and bool(indoor_space.rooms)
    active_room = None
    if has_indoor and presence.current_place_id == place.place_id and presence.state != "commuting":
        active_room = indoor_space.find_room(presence.room_id)
        if active_room is None and presence.room_id is None and place.indoor_or_outdoor == "indoor":
            # Keep room_id as None until user/role enters a specific room, or expose room if set.
            active_room = None

    if presence.state == "commuting":
        effective_io = "outdoor" if (presence.transit or {}).get("mode") in ("walk", "custom") else "indoor"
    elif active_room is not None:
        effective_io = "outdoor" if active_room.kind == "balcony" else "indoor"
    else:
        effective_io = place.indoor_or_outdoor

    lat = presence.current_lat if (presence.current_lat or presence.current_lng) else place.lat
    lng = presence.current_lng if (presence.current_lat or presence.current_lng) else place.lng

    # Strictly filter logs to current place_id (and strip private logs in group scope!)
    scoped_logs: list[dict[str, Any]] = []
    for log in logs:
        if log.place_id != place.place_id:
            continue
        if is_group and log.visibility == "private_pair":
            continue
        scoped_logs.append(
            {
                "log_id": log.log_id,
                "place_id": log.place_id,
                "arrived_at": log.arrived_at,
                "time_label": log.time_label,
                "summary": log.summary,
                "weather_summary": log.weather_summary,
                "slice_text": log.slice_text,
            }
        )

    # Filter recent messages for this place (or global chat if place matches), stripping private in group
    scoped_messages: list[dict[str, Any]] = []
    if not is_group:
        for msg in messages:
            if msg.place_id and msg.place_id != place.place_id:
                continue
            scoped_messages.append(msg.to_dict())
        if not scoped_messages and presence.status_line:
            scoped_messages.append(
                {
                    "id": f"msg_seed_{place.place_id}",
                    "sender": "role",
                    "name": world.role_name,
                    "text": presence.status_line,
                    "place_id": place.place_id,
                    "timestamp": time_info["local_dt"].strftime("%H:%M"),
                }
            )

    transit_payload = dict(presence.transit) if (presence.state == "commuting" and isinstance(presence.transit, dict)) else None

    # Compute distance_arc & user_live_context ONLY in private scope (100% stripped in groups!)
    distance_arc: dict[str, Any] | None = None
    scoped_user_live: dict[str, Any] | None = None
    user_weather_dict: dict[str, Any] | None = (
        user_weather.to_dict() if (not is_group and user_weather is not None) else None
    )
    if not is_group and user_home:
        user_gcj02: dict[str, float] | None = None
        if user_home.get("gcj02_lat") is not None and user_home.get("gcj02_lng") is not None:
            user_gcj02 = {
                "lat": float(user_home["gcj02_lat"]),
                "lng": float(user_home["gcj02_lng"]),
            }
        distance_arc = build_distance_arc(
            user_city=str(user_home.get("city") or "你的城市"),
            user_lat=float(user_home.get("lat", 31.2304)),
            user_lng=float(user_home.get("lng", 121.4737)),
            user_timezone=str(user_home.get("timezone") or "Asia/Shanghai"),
            target_place=place,
            current_lat=lat,
            current_lng=lng,
            user_label=str(user_home.get("display_label") or user_home.get("city") or "你的城市"),
            source=str(user_home.get("source") or "static"),
            address_precision=str(user_home.get("address_precision") or "district"),
            user_accuracy_m=(
                float(user_home["accuracy_m"])
                if user_home.get("accuracy_m") is not None
                else None
            ),
            user_gcj02=user_gcj02,
            user_weather=user_weather_dict,
            role_timezone_mode=tz_mode,
            now_utc=now,
            transit=transit_payload,
        )
        if user_home.get("freshness"):
            distance_arc["freshness"] = str(user_home["freshness"])
        if user_home.get("stale"):
            distance_arc["stale"] = True
        if user_home.get("stale_hint"):
            distance_arc["stale_hint"] = str(user_home["stale_hint"])
        if user_home.get("age_minutes") is not None:
            distance_arc["age_minutes"] = user_home["age_minutes"]
    if not is_group and isinstance(user_live_context, Mapping) and user_live_context.get("available"):
        scoped_user_live = dict(user_live_context)
        if user_weather_dict is not None:
            scoped_user_live["weather"] = {
                "condition": str(user_weather_dict.get("condition") or ""),
                "code": str(user_weather_dict.get("code") or "clear"),
                "temperature_c": round(float(user_weather_dict.get("temperature_c", 20.0)), 1),
                "solar_phase": str(user_weather_dict.get("solar_phase") or ""),
            }

    co_present = False if is_group else bool(presence.co_present)
    presence_mode = "observing" if is_group else presence.presence_mode
    is_sleeping_now = bool(
        (isinstance(sleep_state, Mapping) and sleep_state.get("is_sleeping"))
        or str(presence.state or "").strip().lower() == "sleeping"
        or str(presence.activity or "").strip() == "安静睡眠中"
    )
    pending_sleep = bool(sleep_state and sleep_state.get("pending"))
    if pending_sleep:
        status_str = "sleep_sync_pending"
    elif presence.state == "commuting":
        status_str = "commuting"
    elif is_sleeping_now:
        status_str = "sleeping"
    elif co_present:
        status_str = "co_present"
    else:
        status_str = "staying"

    weather_payload = weather.to_dict()
    weather_payload["solar_phase"] = solar_phase

    fam_label = format_familiarity_label(
        place.fog_state,
        place.familiarity_score,
        place.visit_count,
    )

    # While commuting cross-city or mid-flight, never show the stale departure city as current city!
    snapshot_city = place.city
    if transit_payload is not None:
        t_mode = str(transit_payload.get("mode") or "").strip().lower()
        to_city = str(transit_payload.get("to_city") or "").strip()
        to_dest = _strip_bilingual_paren(str(transit_payload.get("to_place_name") or ""))
        is_cross_city = bool(
            t_mode == "flight"
            or (to_city and place.city and to_city != place.city)
            or float(transit_payload.get("distance_km") or 0.0) >= 50.0
        )
        if is_cross_city:
            dest_tag = to_city or to_dest
            if t_mode == "flight":
                snapshot_city = f"飞往{dest_tag}途中" if dest_tag else "飞行途中"
            else:
                snapshot_city = f"前往{dest_tag}途中" if dest_tag else "旅途中"

    active_floor = indoor_space.find_floor_of_room(active_room.room_id) if (indoor_space and active_room) else None
    anti_spoiler = build_anti_spoiler_hint(
        world.world_familiarity,
        undiscovered_count=max(0, int(undiscovered_place_count)),
    )

    effective_mood = presence.mood
    effective_mood_label = presence.mood_label or MOOD_LABELS.get(presence.mood, "平静")
    effective_custom_note = "" if is_group else str(getattr(presence, "custom_mood_note", "") or "").strip()[:80]
    scoped_live_mood: dict[str, Any] | None = None
    if isinstance(live_mood, Mapping) and live_mood.get("synced"):
        manual_ov = bool(live_mood.get("manual_override", False))
        if not manual_ov:
            lm_key = str(live_mood.get("mood") or "").strip().lower()
            lm_label = str(live_mood.get("mood_label") or "").strip()
            if lm_key:
                effective_mood = lm_key
            if lm_label:
                effective_mood_label = lm_label
            effective_custom_note = ""
        scoped_live_mood = {
            "synced": True,
            "source": str(live_mood.get("source") or "companion_live"),
            "mood": str(live_mood.get("mood") or effective_mood),
            "mood_label": str(live_mood.get("mood_label") or effective_mood_label),
            "mood_summary": "" if is_group else str(live_mood.get("mood_summary") or ""),
            "mood_axes": {} if is_group else dict(live_mood.get("mood_axes") or {}),
            "baseline": None if is_group else live_mood.get("baseline"),
            "intensity": None if is_group else live_mood.get("intensity"),
            "updated_at": live_mood.get("updated_at"),
            "manual_override": manual_ov,
            "custom_mood_note": effective_custom_note if manual_ov else "",
        }

    base_status_line = presence.status_line or (active_room.ambient_text if active_room else place.summary)
    if effective_custom_note and effective_custom_note not in base_status_line:
        effective_status_line = f"{base_status_line}（{effective_custom_note}）" if base_status_line else effective_custom_note
    else:
        effective_status_line = base_status_line

    return SceneSnapshot(
        snapshot_id=new_id("snap"),
        captured_at=str(time_info["local_iso"]),
        role_id=world.role_id,
        role_name=world.role_name,
        world_id=world.world_id,
        world_mode=world.mode,
        place_id=place.place_id,
        place_name=place.name,
        place_kind=place.kind,
        city=snapshot_city,
        region=place.region_name,
        indoor_or_outdoor=effective_io,
        has_indoor_floorplan=has_indoor,
        indoor_space_id=indoor_space.space_id if indoor_space else place.indoor_space_id,
        floor_id=active_floor.floor_id if active_floor else (active_room.floor_id if active_room else None),
        floor_label=active_floor.label if active_floor else None,
        room_id=active_room.room_id if active_room else None,
        room_name=active_room.name if active_room else None,
        latitude=lat,
        longitude=lng,
        timezone=str(time_info["timezone"]),
        local_time_label=str(time_info["local_time_label"]),
        local_hour=int(time_info["local_hour"]),
        solar_phase=solar_phase,
        weather=weather_payload,
        status=status_str,
        presence_mode=presence_mode,
        co_present=co_present,
        mood=effective_mood,
        mood_label=effective_mood_label,
        custom_mood_note=effective_custom_note,
        activity="作息待同步" if pending_sleep else presence.activity,
        status_line="作息待同步" if pending_sleep else effective_status_line,
        familiarity_score=place.familiarity_score,
        visit_count=place.visit_count,
        familiarity_label=fam_label,
        world_familiarity=world.world_familiarity,
        discovered_place_ids=list(world.discovered_place_ids),
        anti_spoiler_hint=anti_spoiler,
        backdrop_key=place.backdrop_key,
        backdrop_url=place.backdrop_url,
        character_layer={
            "level": 1,
            "avatar_url": "",
            "sprite_mood": effective_mood,
            "live2d_slot": None,
        },
        transit=transit_payload,
        queue_revision=presence.queue_revision,
        queued_next_place_id=presence.queued_next_place_id,
        queued_next_place_name=queued_next_place_name,
        pending_arrival_prompt=(
            dict(presence.pending_arrival_prompt)
            if isinstance(presence.pending_arrival_prompt, Mapping)
            else None
        ),
        live_mood=scoped_live_mood,
        distance_arc=distance_arc,
        user_live_context=scoped_user_live,
        place_logs=scoped_logs[:20],
        recent_messages=scoped_messages[-30:],
    )
