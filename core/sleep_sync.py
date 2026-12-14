"""Single-Source-of-Truth Sleep Lock, Timezone Alignment & Structured Schedule Mapping.

Pure ``core/`` module (ZERO AstrBot/host imports, ZERO keyword/regex word-lists!).

Authority contract with ``astrbot_plugin_private_companion``:
- Biological & temporal truth (``active_sleep_execution``, ``is_sleeping``,
  structured calendar ``activity_kind``, ``effective_timezone`` / 同频陪伴)
  is owned by ``private_companion``.
- Spatial & kinematic truth (coordinates, routes, rooms, weather, photos)
  is owned by ``map_companion``.
- ZERO hardcoded 06:00 wake cutoffs and ZERO free-text Chinese/English word-lists!
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from .routine_constants import (
    ACTIVITY_KIND_TO_ROUTINE,
    CANONICAL_INDOOR_CATEGORIES,
    CANONICAL_OUTDOOR_CATEGORIES,
    OUTING_KIND_TO_PLACE_KINDS,
    infer_indoor_category_from_text,
    infer_outdoor_kind_from_text,
    normalize_room_category,
    resolve_room_in_space,
)
from .weather_service import get_local_time_info, resolve_tzinfo
from .world_models import IndoorSpace, PlaceNode, RoomSpec, World

# Canonical structured enum sets ONLY (no free-text prose keyword lists!)
SLEEP_STATUS_ENUMS: frozenset[str] = frozenset({
    "sleeping",
    "asleep",
    "resting",
    "napping",
})

SLEEP_ACTIVITY_KINDS: frozenset[str] = frozenset({
    "sleep",
    "nap",
    "rest_sleep",
})

HOME_ACTIVITY_KINDS: frozenset[str] = frozenset({
    "sleep",
    "nap",
    "rest_sleep",
    "rest",
    "home",
    "stay_home",
    "stay_in",
})

STRUCTURED_INDOOR_ROOM_KINDS: frozenset[str] = frozenset({
    "bedroom",
    "study",
    "living",
    "kitchen",
    "balcony",
    "studio",
    "music",
    "bathroom",
})

_OUTING_KIND_PLACE_KINDS: dict[str, tuple[str, ...]] = OUTING_KIND_TO_PLACE_KINDS


def parse_iso_timestamp(value: Any) -> float | None:
    """Parse an epoch float/int, ``datetime``, or ISO-8601 string into UTC POSIX seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
        return fval if fval == fval and fval > 0.0 else None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).timestamp()
    raw = str(value).strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def _item_activity_kind(item: Mapping[str, Any]) -> str:
    return str(
        item.get("activity_kind")
        or item.get("kind")
        or item.get("category")
        or ""
    ).strip().lower()


def _is_item_active_at(item: Mapping[str, Any], now_ts: float, *, assume_active_if_unbounded: bool = False) -> bool:
    status = str(item.get("status") or "").strip().lower()
    if status in ("completed", "finished", "cancelled", "canceled", "skipped", "ended"):
        return False
    start_ts = parse_iso_timestamp(
        item.get("start_at") or item.get("started_at") or item.get("start")
    )
    end_ts = parse_iso_timestamp(
        item.get("end_at") or item.get("planned_wake_at") or item.get("wake_at") or item.get("end")
    )
    if start_ts is not None and end_ts is not None:
        return start_ts <= now_ts < end_ts
    if start_ts is not None and end_ts is None:
        return now_ts >= start_ts and status in ("active", "in_progress", "ongoing", "")
    if end_ts is not None and start_ts is None:
        return now_ts < end_ts and status in ("active", "in_progress", "ongoing", "")
    return assume_active_if_unbounded or status in ("active", "in_progress", "ongoing")


def extract_active_episode_lock(
    snapshot: Mapping[str, Any] | None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Return structured active-episode soft-lock status from a companion snapshot.

    Mirrors :func:`extract_sleep_state` using ONLY structured fields on ``active_episode``
    (e.g. ``{domain, phase, label, entered_at, min_dwell_m, soft_lock_until, source}``).
    ZERO free-text keyword lists.
    """
    eff_now = float(now_ts) if now_ts is not None else time.time()
    empty = {
        "locked": False,
        "domain": "",
        "phase": "",
        "label": "",
        "soft_lock_until": "",
        "source": "",
        "reason": "",
    }
    if not isinstance(snapshot, Mapping):
        return empty
    raw = snapshot.get("active_episode") or snapshot.get("life_episode")
    if not isinstance(raw, Mapping) or not raw:
        return empty
    if raw.get("active") is False:
        return empty

    domain = str(raw.get("domain") or raw.get("kind") or "").strip().lower()[:32]
    phase = str(raw.get("phase") or "").strip().lower()[:32]
    label = str(raw.get("label") or "").strip()[:80]
    source = str(raw.get("source") or "active_episode").strip()[:48]
    soft_lock_raw = str(raw.get("soft_lock_until") or raw.get("locked_until") or raw.get("expires_at") or "").strip()

    if phase in ("completed", "finished", "ended", "cancelled", "canceled", "idle"):
        return empty

    locked = False
    soft_until_ts = parse_iso_timestamp(soft_lock_raw)
    if soft_until_ts is not None:
        locked = soft_until_ts > eff_now
    else:
        entered_ts = parse_iso_timestamp(raw.get("entered_at") or raw.get("started_at"))
        try:
            min_dwell_m = float(raw.get("min_dwell_m") or 0.0)
        except (TypeError, ValueError):
            min_dwell_m = 0.0
        if entered_ts is not None and min_dwell_m > 0.0:
            locked = (entered_ts + min_dwell_m * 60.0) > eff_now
        elif raw.get("locked") is True and phase in (
            "anticipating",
            "preparing",
            "active",
            "winding_down",
            "in_progress",
            "ongoing",
        ):
            locked = True

    if not locked:
        return empty
    return {
        "locked": True,
        "domain": domain,
        "phase": phase,
        "label": label,
        "soft_lock_until": soft_lock_raw,
        "source": source,
        "reason": f"active_episode_lock:{domain or 'episode'}:{phase or 'active'}",
    }


def extract_sleep_state(
    snapshot: Mapping[str, Any] | None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Return authoritative structured sleep state from a companion snapshot.

    Reads ONLY structured fields:
    1. ``active_sleep_execution.resting`` (+ ``started_at``, ``planned_wake_at``/``wake_at``)
    2. ``is_sleeping`` / ``sleep.is_sleeping``
    3. ``sleep.status`` / ``sleep_status`` in ``SLEEP_STATUS_ENUMS``
    4. Active structured calendar item (``active_calendar_item`` / ``today_calendar_items``)
       where ``activity_kind == "sleep"`` and ``start_at <= now < end_at``

    ZERO hardcoded 06:00 cutoff and ZERO free-text keyword lists!
    """
    eff_now = float(now_ts) if now_ts is not None else time.time()
    empty = {
        "is_sleeping": False,
        "source": "",
        "kind": "",
        "started_at": "",
        "planned_wake_at": "",
        "reason": "",
    }
    if not isinstance(snapshot, Mapping):
        return empty

    # 1. Authoritative rest_gate / body_clock active_sleep_execution
    ase = snapshot.get("active_sleep_execution")
    if isinstance(ase, Mapping):
        resting_val = ase.get("resting")
        started_str = str(ase.get("started_at") or ase.get("start_at") or "").strip()
        wake_str = str(ase.get("planned_wake_at") or ase.get("wake_at") or ase.get("end_at") or "").strip()
        kind_str = str(ase.get("kind") or "sleep").strip().lower() or "sleep"
        reason_str = str(ase.get("reason") or "active_sleep_execution").strip()

        if resting_val is True:
            end_ts = parse_iso_timestamp(wake_str)
            # Honor explicit resting=True unless wake_ts already passed AND active is explicitly False
            if end_ts is not None and eff_now >= end_ts and ase.get("active") is False:
                return {**empty, "source": "active_sleep_execution_expired"}
            return {
                "is_sleeping": True,
                "source": "active_sleep_execution",
                "kind": kind_str,
                "started_at": started_str,
                "planned_wake_at": wake_str,
                "reason": reason_str,
            }
        if resting_val is False:
            # Explicit authoritative wake/not-resting receipt unless a separate active sleep block overrides
            pass

    # 1b. CEP v1 body_clock sleep projection (authoritative biological clock)
    bc = snapshot.get("body_clock")
    bc_explicitly_awake = False
    if isinstance(bc, Mapping) and bc:
        bc_state = str(bc.get("state") or "").strip().lower()
        if bc.get("is_sleeping") is True or bc_state in SLEEP_STATUS_ENUMS:
            bc_wake = str(bc.get("planned_wake_at") or bc.get("wake_at") or "").strip()
            bc_start = str(bc.get("started_at") or "").strip()
            bc_kind = str(bc.get("kind") or "sleep").strip().lower() or "sleep"
            return {
                "is_sleeping": True,
                "source": "body_clock",
                "kind": bc_kind,
                "started_at": bc_start,
                "planned_wake_at": bc_wake,
                "reason": "body_clock_sleeping",
            }
        if bc.get("is_sleeping") is False and bc_state in ("awake", "waking", "up", "active"):
            bc_explicitly_awake = True

    # 2. Structured boolean flags & sleep.status enum
    sleep_obj = snapshot.get("sleep") if isinstance(snapshot.get("sleep"), Mapping) else {}
    sleep_status = str(
        sleep_obj.get("status")
        or snapshot.get("sleep_status")
        or snapshot.get("sleep_state")
        or ""
    ).strip().lower()
    flag_sleeping = (
        snapshot.get("is_sleeping") is True
        or snapshot.get("sleeping") is True
        or sleep_obj.get("is_sleeping") is True
        or (sleep_status in SLEEP_STATUS_ENUMS)
    )
    if flag_sleeping:
        wake_str = str(
            sleep_obj.get("planned_wake_at")
            or sleep_obj.get("wake_at")
            or snapshot.get("planned_wake_at")
            or ""
        ).strip()
        started_str = str(
            sleep_obj.get("started_at")
            or snapshot.get("sleep_started_at")
            or ""
        ).strip()
        return {
            "is_sleeping": True,
            "source": "sleep_status" if sleep_status in SLEEP_STATUS_ENUMS else "is_sleeping_flag",
            "kind": sleep_status or "sleep",
            "started_at": started_str,
            "planned_wake_at": wake_str,
            "reason": "companion_sleep_state",
        }

    # Authoritative biological wake signal: when body_clock or role_state explicitly confirms
    # the companion is awake, never let a stale or timezone-shifted planned calendar sleep block
    # force the map back into "sleeping" state.
    rs_obj = snapshot.get("role_state") if isinstance(snapshot.get("role_state"), Mapping) else {}
    rs_sleep_level = str(rs_obj.get("sleep_level") or "").strip().lower()
    if bc_explicitly_awake or rs_sleep_level in ("awake", "alert", "rested"):
        return {**empty, "source": "body_clock_awake" if bc_explicitly_awake else "role_state_awake"}

    # 3. Structured active calendar item (activity_kind == "sleep" with start_at <= now < end_at)
    active_item = snapshot.get("active_calendar_item")
    if isinstance(active_item, Mapping):
        if _item_activity_kind(active_item) in SLEEP_ACTIVITY_KINDS and _is_item_active_at(
            active_item, eff_now, assume_active_if_unbounded=True
        ):
            return {
                "is_sleeping": True,
                "source": "active_calendar_item",
                "kind": _item_activity_kind(active_item),
                "started_at": str(active_item.get("start_at") or active_item.get("start") or "").strip(),
                "planned_wake_at": str(
                    active_item.get("end_at")
                    or active_item.get("planned_wake_at")
                    or active_item.get("end")
                    or ""
                ).strip(),
                "reason": "active_sleep_calendar_item",
            }

    today_items = snapshot.get("today_calendar_items")
    if isinstance(today_items, Sequence) and not isinstance(today_items, (str, bytes)):
        for item in today_items:
            if not isinstance(item, Mapping):
                continue
            if _item_activity_kind(item) not in SLEEP_ACTIVITY_KINDS:
                continue
            if _is_item_active_at(item, eff_now, assume_active_if_unbounded=False):
                return {
                    "is_sleeping": True,
                    "source": "today_calendar_items",
                    "kind": _item_activity_kind(item),
                    "started_at": str(item.get("start_at") or item.get("start") or "").strip(),
                    "planned_wake_at": str(
                        item.get("end_at")
                        or item.get("planned_wake_at")
                        or item.get("end")
                        or ""
                    ).strip(),
                    "reason": "scheduled_sleep_block_active",
                }

    return empty


def is_companion_sleeping(
    snapshot: Mapping[str, Any] | None,
    now_ts: float | None = None,
) -> bool:
    """Authoritative check: is the companion currently sleeping according to SSOT?"""
    return bool(extract_sleep_state(snapshot, now_ts=now_ts)["is_sleeping"])


def resolve_authoritative_timezone(
    snapshot: Mapping[str, Any] | None,
    fallback_tz: str = "Asia/Shanghai",
    *,
    role_timezone_mode: str = "follow_user",
    user_home_timezone: str = "",
    place_timezone: str = "",
) -> str:
    """Resolve the single authoritative display & lighting timezone.

    Strictly honors ``private_companion``'s ``effective_timezone`` /
    ``effective_role_timezone`` (e.g. ``Asia/Shanghai`` in 同频陪伴 mode) so
    time-of-day labels, lighting phases, wake-time formatting, scene-art
    prompts, and LLM world context NEVER slip back to a conflicting timezone.
    """
    if isinstance(snapshot, Mapping):
        tz_policy = snapshot.get("timezone_policy")
        policy_tz = (
            str(
                tz_policy.get("effective_role_timezone")
                or tz_policy.get("effective_timezone")
                or tz_policy.get("role_timezone")
                or ""
            ).strip()
            if isinstance(tz_policy, Mapping)
            else ""
        )
        for cand in (
            snapshot.get("effective_timezone"),
            snapshot.get("effective_role_timezone"),
            policy_tz,
        ):
            clean = str(cand or "").strip()
            if clean:
                _, canonical = resolve_tzinfo(clean)
                if canonical == clean:
                    return canonical

        snap_mode = str(
            snapshot.get("timezone_mode")
            or snapshot.get("role_timezone_mode")
            or (
                (tz_policy.get("timezone_mode") or tz_policy.get("mode"))
                if isinstance(tz_policy, Mapping)
                else ""
            )
            or ""
        ).strip().lower()
        if snap_mode in ("follow_user", "role_city"):
            role_timezone_mode = snap_mode

    mode = "role_city" if str(role_timezone_mode or "").strip().lower() == "role_city" else "follow_user"
    if mode == "follow_user":
        chosen = str(user_home_timezone or fallback_tz or place_timezone or "Asia/Shanghai").strip()
    else:
        chosen = str(place_timezone or fallback_tz or user_home_timezone or "Asia/Shanghai").strip()
    _, canonical = resolve_tzinfo(chosen or "Asia/Shanghai")
    return canonical


def format_wake_time_local(planned_wake_at: Any, tz_name: str = "Asia/Shanghai") -> str:
    """Convert an ISO-8601 ``planned_wake_at`` timestamp into ``HH:MM`` in the role's local timezone.

    Replaces raw ``planned_wake_at[11:16]`` UTC string slicing that displayed
    ``00:34`` instead of ``08:34`` for Asia/Shanghai roles.
    """
    raw = str(planned_wake_at or "").strip()
    if not raw:
        return ""
    # Pass through an already-formatted bare HH:MM string (e.g. "08:30")
    if len(raw) == 5 and raw[2] == ":" and raw[:2].isdigit() and raw[3:].isdigit():
        return raw
    iso_str = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(iso_str)
    except ValueError:
        return raw[11:16] if len(raw) >= 16 and raw[13] == ":" else ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    tzinfo, _ = resolve_tzinfo(tz_name)
    return dt.astimezone(tzinfo).strftime("%H:%M")


def resolve_authoritative_home_bedroom(
    world: World | None,
    spaces: Sequence[IndoorSpace],
    places: Sequence[PlaceNode] = (),
) -> tuple[PlaceNode | None, RoomSpec | None]:
    """Deterministically resolve ``(home_place, bedroom_room)`` from structured world metadata.

    Checks ONLY structured attributes (``place.kind == "home"``, ``place.fog_state == "home"``,
    ``room.kind == "bedroom"``, ``room.room_id == "bedroom"``, furniture ``type == "bed"``).
    """
    home_id = (world.vector_map.get("home_place_id") or "") if world else ""
    home_place = next((p for p in places if p.place_id == home_id), None)
    for p in places:
        if home_place:
            break
        if (p.kind or "").strip().lower() == "home" or (p.fog_state or "").strip().lower() == "home":
            home_place = p
            break
    if home_place is None:
        for p in places:
            if p.indoor_space_id:
                home_place = p
                break
    if home_place is None and places:
        home_place = places[0]

    space_by_id = {sp.space_id: sp for sp in spaces}
    target_space: IndoorSpace | None = None
    if home_place is not None and home_place.indoor_space_id:
        target_space = space_by_id.get(home_place.indoor_space_id)
    if target_space is None and spaces:
        if home_place is not None:
            target_space = next(
                (sp for sp in spaces if sp.place_id == home_place.place_id),
                None,
            )
        if target_space is None and not places:
            target_space = spaces[0]

    bedroom: RoomSpec | None = None
    if target_space is not None and target_space.rooms:
        # 1. Structured room.kind == "bedroom"
        bedroom = next(
            (rm for rm in target_space.rooms if (rm.kind or "").strip().lower() == "bedroom"),
            None,
        )
        # 2. Structured room_id == "bedroom"
        if bedroom is None:
            bedroom = next(
                (rm for rm in target_space.rooms if (rm.room_id or "").strip().lower() == "bedroom"),
                None,
            )
        # 3. Room containing a structured furniture item with type == "bed"
        if bedroom is None:
            for rm in target_space.rooms:
                if any(
                    isinstance(item, Mapping) and str(item.get("type") or "").strip().lower() == "bed"
                    for item in (rm.furniture or ())
                ):
                    bedroom = rm
                    break
        # 4. Graceful fallback to first room in home space
        if bedroom is None:
            bedroom = target_space.rooms[0]

    return home_place, bedroom


def _find_room_by_kind(space: IndoorSpace | None, room_kind: str) -> RoomSpec | None:
    if space is None or not space.rooms or not room_kind:
        return None
    rk = room_kind.strip().lower()
    for rm in space.rooms:
        if (rm.kind or "").strip().lower() == rk or (rm.room_id or "").strip().lower() == rk:
            return rm
    return None


def _resolve_room_id_for_place(
    place: PlaceNode | None,
    item: Mapping[str, Any],
    spaces: Sequence[IndoorSpace],
    *,
    fallback_room_category: str = "",
) -> str:
    """Resolve a sensible indoor ``room_id`` inside ``place`` from item fields and room metadata."""
    if place is None or not place.indoor_space_id:
        return ""
    space_by_id = {sp.space_id: sp for sp in spaces}
    sp = space_by_id.get(place.indoor_space_id)
    if sp is None or not sp.rooms:
        return ""
    loc_text = str(item.get("location") or item.get("place_hint") or "").strip()
    title_text = str(item.get("title") or "").strip()
    presence_text = str(item.get("presence") or "").strip()
    detail_text = str(item.get("detail") or "").strip()
    cat = str(item.get("room_category") or fallback_room_category or "").strip().lower()
    matched = resolve_room_in_space(
        sp,
        location_text=loc_text,
        title_text=f"{title_text} {presence_text}".strip(),
        detail_text=detail_text,
        category=cat,
    )
    if matched is not None:
        return str(matched.room_id or "")
    return ""


def map_schedule_item_to_place(
    item: Mapping[str, Any],
    world: World | None,
    places: Sequence[PlaceNode],
    spaces: Sequence[IndoorSpace] = (),
    *,
    prototype_router: Any | None = None,
) -> tuple[PlaceNode | None, str]:
    """Map a companion schedule item onto ``(PlaceNode, room_id)``.

    Ensures sleep / rest / home blocks are ALWAYS mapped cleanly onto
    ``home_place + bedroom`` (or matching home room), and neutral CEP v1
    calendar items (without map-specific ``place_id``/``outing_kind``) resolve
    to matching landmarks or home indoor rooms rather than being silently dropped.
    """
    if not isinstance(item, Mapping) or not places:
        return None, ""

    by_id = {p.place_id: p for p in places}
    planning_meta = item.get("planning") if isinstance(item.get("planning"), Mapping) else {}
    explicit_room_id = str(item.get("room_id") or planning_meta.get("room_id") or "").strip()

    # 1. Explicit canonical place_id
    pid = str(item.get("place_id") or planning_meta.get("place_id") or "").strip()
    if pid and pid not in by_id:
        return None, ""
    if pid:
        target = by_id[pid]
        resolved_rm = explicit_room_id or _resolve_room_id_for_place(target, item, spaces)
        return target, resolved_rm

    activity_kind = _item_activity_kind(item)
    if not activity_kind and planning_meta:
        activity_kind = _item_activity_kind(planning_meta)
    raw_room_cat = str(item.get("room_category") or planning_meta.get("room_category") or "").strip().lower()
    room_category = normalize_room_category(raw_room_cat)
    outing_kind = str(item.get("outing_kind") or planning_meta.get("outing_kind") or "").strip().lower()

    # 2. Structured sleep -> authoritative home_place + bedroom
    if activity_kind in SLEEP_ACTIVITY_KINDS or room_category == "bedroom":
        home_place, bedroom = resolve_authoritative_home_bedroom(world, spaces, places)
        if home_place is not None:
            return home_place, explicit_room_id or (bedroom.room_id if bedroom is not None else "")

    # 2b. Authoritative private_companion activity_kind enum (when room_category/outing_kind absent)
    if not room_category and activity_kind in ACTIVITY_KIND_TO_ROUTINE:
        mapped_cat, mapped_outdoor, mapped_ok = ACTIVITY_KIND_TO_ROUTINE[activity_kind]
        if mapped_outdoor:
            if not outing_kind:
                outing_kind = mapped_ok or "walk"
        else:
            room_category = mapped_cat

    # 3. Structured rest / home / indoor room_category -> home_place + matching room
    if (
        activity_kind in HOME_ACTIVITY_KINDS
        or outing_kind == "stay_in"
        or room_category in CANONICAL_INDOOR_CATEGORIES
    ):
        home_place, bedroom = resolve_authoritative_home_bedroom(world, spaces, places)
        if home_place is not None:
            space_by_id = {sp.space_id: sp for sp in spaces}
            home_space = space_by_id.get(home_place.indoor_space_id or "")
            matched_room = _find_room_by_kind(home_space, room_category)
            if matched_room is None:
                sem_rid = _resolve_room_id_for_place(home_place, item, spaces, fallback_room_category=room_category)
                if sem_rid and home_space is not None:
                    matched_room = next((r for r in home_space.rooms if r.room_id == sem_rid), None)
            if matched_room is None and activity_kind == "rest":
                matched_room = bedroom
            if matched_room is None and home_space is not None and home_space.rooms:
                matched_room = home_space.rooms[0]
            return home_place, explicit_room_id or (matched_room.room_id if matched_room is not None else "")

    # 3b. Structured outdoor room_category (cafe / outdoor / outing / transit / commute)
    if room_category in CANONICAL_OUTDOOR_CATEGORIES and not outing_kind:
        outing_kind = "walk" if room_category == "outdoor" else room_category

    # 4. place_hint / location exact or substring place match (e.g. "公寓琴房" -> apartment + piano_room)
    place_hint = str(
        item.get("place_hint")
        or item.get("location")
        or planning_meta.get("place_hint")
        or planning_meta.get("location")
        or ""
    ).strip()
    if place_hint:
        if place_hint in by_id:
            target = by_id[place_hint]
            return target, explicit_room_id or _resolve_room_id_for_place(target, item, spaces)
        hint_low = place_hint.lower()
        for p in places:
            if p.name and p.name.strip().lower() == hint_low:
                return p, explicit_room_id or _resolve_room_id_for_place(p, item, spaces)
        # Longest place-name prefix/substring match inside compound location strings
        best_sub: tuple[int, PlaceNode] | None = None
        for p in places:
            pname = (p.name or "").strip().lower()
            if len(pname) >= 2 and pname in hint_low:
                cand = (len(pname), p)
                if best_sub is None or cand[0] > best_sub[0]:
                    best_sub = cand
        if best_sub is not None:
            target = best_sub[1]
            return target, explicit_room_id or _resolve_room_id_for_place(target, item, spaces)

    # 5. Structured outing_kind or activity_kind matching a place's canonical place.kind
    for kind_cand in (outing_kind, activity_kind):
        if not kind_cand:
            continue
        desired_kinds = _OUTING_KIND_PLACE_KINDS.get(kind_cand, (kind_cand,))
        for dk in desired_kinds:
            for p in places:
                if (p.kind or "").strip().lower() == dk:
                    return p, explicit_room_id or _resolve_room_id_for_place(p, item, spaces)

    # 6. Neutral CEP v1 calendar item semantic resolution (title / presence / detail, zero map hardcoding in host)
    title_str = str(item.get("title") or "").strip()
    presence_str = str(item.get("presence") or "").strip()
    detail_str = str(item.get("detail") or "").strip()
    if title_str or presence_str or detail_str:
        combined_low = f"{place_hint} {title_str} {presence_str} {detail_str}".lower()
        # 6a. Direct mention of an existing landmark name in the world
        best_place_hit: tuple[int, PlaceNode] | None = None
        for p in places:
            pname = (p.name or "").strip().lower()
            base_name = pname.split("(", 1)[0].split("（", 1)[0].strip()
            for cand_name in (pname, base_name):
                if len(cand_name) >= 2 and cand_name in combined_low:
                    if best_place_hit is None or len(cand_name) > best_place_hit[0]:
                        best_place_hit = (len(cand_name), p)
        if best_place_hit is not None:
            target = best_place_hit[1]
            return target, explicit_room_id or _resolve_room_id_for_place(target, item, spaces)

        home_place, bedroom = resolve_authoritative_home_bedroom(world, spaces, places)
        # 6b. Check indoor room semantic match FIRST when title/location signals indoor routine
        indoor_cat = infer_indoor_category_from_text(
            place_hint,
            title_str,
            presence_str,
            detail_str,
            prototype_router=prototype_router,
        )
        outdoor_kind = infer_outdoor_kind_from_text(
            place_hint,
            title_str,
            presence_str,
            detail_str,
            prototype_router=prototype_router,
        )
        if outdoor_kind and not indoor_cat:
            desired_kinds = _OUTING_KIND_PLACE_KINDS.get(outdoor_kind, (outdoor_kind,))
            home_city = str(home_place.city or "").strip().lower() if home_place is not None else ""
            same_city_pool = [
                p for p in places
                if (not home_city) or (str(p.city or "").strip().lower() == home_city)
            ] or list(places)
            for dk in desired_kinds:
                for p in same_city_pool:
                    if (p.kind or "").strip().lower() == dk and (home_place is None or p.place_id != home_place.place_id):
                        return p, explicit_room_id or _resolve_room_id_for_place(p, item, spaces)

        # 6c. Map indoor / neutral daily item onto home_place + matched indoor room (never silently drop!)
        if home_place is not None:
            space_by_id = {sp.space_id: sp for sp in spaces}
            home_space = space_by_id.get(home_place.indoor_space_id or "")
            resolved_rm = explicit_room_id or _resolve_room_id_for_place(
                home_place, item, spaces, fallback_room_category=indoor_cat
            )
            if not resolved_rm and indoor_cat == "bedroom" and bedroom is not None:
                resolved_rm = bedroom.room_id
            if not resolved_rm and home_space is not None and home_space.rooms:
                resolved_rm = home_space.rooms[0].room_id
            return home_place, resolved_rm

    return None, ""


def has_authoritative_host_living_state(snapshot: Mapping[str, Any] | None) -> bool:
    """Return True when connected host owns live agenda OR non-empty ``role_state.location``/``busy``."""
    if not isinstance(snapshot, Mapping):
        return False
    if snapshot.get("connected") is False:
        return False
    if has_authoritative_companion_agenda(snapshot):
        return True
    rs = snapshot.get("role_state")
    if isinstance(rs, Mapping):
        if (
            str(rs.get("location") or "").strip()
            or str(rs.get("busy") or "").strip()
            or str(rs.get("room_category") or "").strip()
            or str(rs.get("outing_kind") or "").strip()
            or str(rs.get("activity_kind") or "").strip()
        ):
            return True
    if str(snapshot.get("role_state_location") or "").strip():
        return True
    if str(snapshot.get("role_state_busy") or "").strip():
        return True
    return False


def has_authoritative_companion_agenda(snapshot: Mapping[str, Any] | None) -> bool:
    """Return True when connected ``private_companion`` owns today's structured agenda."""
    if not isinstance(snapshot, Mapping):
        return False
    if snapshot.get("connected") is False:
        return False
    today_items = snapshot.get("today_calendar_items")
    if isinstance(today_items, Sequence) and not isinstance(today_items, (str, bytes)):
        if any(isinstance(it, Mapping) for it in today_items):
            return True
    active_item = snapshot.get("active_calendar_item")
    if isinstance(active_item, Mapping) and active_item:
        return True
    return False


def is_within_unscheduled_daytime_gap(
    snapshot: Mapping[str, Any] | None,
    now_ts: float | None = None,
    *,
    min_gap_minutes: int = 90,
) -> bool:
    """Return True ONLY when companion is awake AND no agenda item overlaps ``[now, now + min_gap]``."""
    eff_now = float(now_ts) if now_ts is not None else time.time()
    if not isinstance(snapshot, Mapping):
        return True
    if is_companion_sleeping(snapshot, now_ts=eff_now):
        return False
    today_items = snapshot.get("today_calendar_items")
    if not isinstance(today_items, Sequence) or isinstance(today_items, (str, bytes)):
        return not isinstance(snapshot.get("active_calendar_item"), Mapping)

    window_end = eff_now + max(15, int(min_gap_minutes)) * 60.0
    for item in today_items:
        if not isinstance(item, Mapping):
            continue
        status = str(item.get("status") or "").strip().lower()
        if status in ("completed", "finished", "cancelled", "canceled", "skipped", "ended"):
            continue
        start_ts = parse_iso_timestamp(item.get("start_at") or item.get("started_at") or item.get("start"))
        end_ts = parse_iso_timestamp(item.get("end_at") or item.get("planned_wake_at") or item.get("end"))
        if start_ts is not None and end_ts is not None:
            if start_ts <= eff_now < end_ts:
                return False
            if eff_now <= start_ts < window_end:
                return False
        elif status in ("active", "in_progress", "ongoing"):
            return False
    return True


def _solar_light_bucket(solar_phase: str) -> str:
    """Group solar_phase into coarse day/dusk/night lighting buckets (zero text heuristics)."""
    sp = str(solar_phase or "").strip().lower()
    if sp in ("night", "blue_hour"):
        return "night"
    if sp == "dusk":
        return "dusk"
    if sp in ("dawn", "morning", "afternoon"):
        return "day"
    return ""


def is_ambient_slice_fresh(
    last_slice_at: str | None,
    *,
    now_utc: datetime | None = None,
    effective_tz: str = "Asia/Shanghai",
    current_solar_phase: str = "",
    max_age_hours: float = 4.0,
) -> bool:
    """Gate stale ``presence_state.last_slice_text`` by age (>4h) OR mismatched solar phase.

    Prevents last night's ambient slice (e.g. 22:30 night lighting) from leaking into morning
    chat context — 100% timestamp + solar_phase math, ZERO keyword word-lists!
    """
    raw_ts = str(last_slice_at or "").strip()
    if not raw_ts:
        # Preserve legacy unit fixtures that populate last_slice_text without a timestamp
        return True
    slice_ts = parse_iso_timestamp(raw_ts)
    if slice_ts is None:
        return False

    now_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_ts = now_dt.timestamp()
    age_sec = now_ts - slice_ts
    if age_sec < -300.0:
        return False
    if age_sec > max(0.25, float(max_age_hours)) * 3600.0:
        return False

    cur_phase = str(current_solar_phase or "").strip().lower()
    if not cur_phase:
        cur_phase = str(get_local_time_info(effective_tz, now_dt).get("solar_phase") or "")
    slice_dt = datetime.fromtimestamp(slice_ts, tz=timezone.utc)
    slice_phase = str(get_local_time_info(effective_tz, slice_dt).get("solar_phase") or "")
    cur_bucket = _solar_light_bucket(cur_phase)
    slice_bucket = _solar_light_bucket(slice_phase)
    if cur_bucket and slice_bucket and cur_bucket != slice_bucket:
        return False
    return True
