"""Map validated companion occurrences to executable, owner-scoped itinerary entries."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any

from .routine_constants import (
    CANONICAL_INDOOR_CATEGORIES,
    normalize_room_category,
    resolve_room_in_space,
)
from .sleep_sync import (
    HOME_ACTIVITY_KINDS,
    SLEEP_ACTIVITY_KINDS,
    map_schedule_item_to_place,
    resolve_authoritative_home_bedroom,
)
from .weather_service import resolve_tzinfo
from .world_models import utc_now_iso


def _digest(value: Any) -> str:
    data = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class CalendarBatch:
    day: date
    zone_name: str
    zone: tzinfo
    revision: int
    complete: bool

    @classmethod
    def parse(
        cls, metadata: Mapping[str, Any], *, now: datetime, default_timezone: str
    ) -> CalendarBatch:
        if not metadata:
            zone, zone_name = resolve_tzinfo(default_timezone)
            return cls(now.astimezone(zone).date(), zone_name, zone, 0, False)
        zone_name = str(metadata.get("calendar_timezone") or "")
        zone, actual = resolve_tzinfo(zone_name)
        revision = metadata.get("calendar_revision")
        if (
            metadata.get("calendar_source") != "companion"
            or zone_name != actual
            or type(revision) is not int
            or not 0 < revision < 2**63
            or type(metadata.get("calendar_complete")) is not bool
        ):
            raise ValueError("日程缺少可信来源、时区、版本或完整性标记。")
        day = date.fromisoformat(str(metadata.get("calendar_date") or ""))
        return cls(day, zone_name, zone, revision, metadata["calendar_complete"])

    def parse_time(self, value: Any) -> datetime | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        if len(raw) in (5, 8) and ":" in raw:
            stamp = datetime.combine(self.day, time.fromisoformat(raw))
        else:
            stamp = datetime.fromisoformat(raw)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=self.zone)
        return stamp.astimezone(timezone.utc)

    def occurrence(self, item: Mapping[str, Any]) -> tuple[datetime, datetime]:
        start = self.parse_time(
            item.get("start_at")
            or item.get("start")
            or item.get("planned_depart_at")
            or item.get("start_time")
        )
        end = self.parse_time(
            item.get("end_at")
            or item.get("end")
            or item.get("planned_arrive_at")
            or item.get("end_time")
        )
        if not start:
            raise ValueError("日程缺少开始时间。")
        if end is None:
            minutes = (
                item.get("duration_minutes")
                or item.get("minutes")
                or item.get("dwell_minutes")
            )
            if type(minutes) is bool or not minutes:
                raise ValueError("日程缺少结束时间。")
            end = start + timedelta(minutes=int(minutes))
        if end <= start:
            raise ValueError("日程时段无效。")
        if self.revision:
            lower = datetime.combine(self.day, time.min, self.zone)
            if end <= lower or start >= lower + timedelta(days=1):
                raise ValueError("日程日期与来源不一致。")
        return start, end


@dataclass
class CalendarChanges:
    entries: list[dict[str, Any]]
    removed: int
    skipped: int
    cancellations: set[str]

    @property
    def signature(self) -> str:
        return _digest([self.entries, sorted(self.cancellations), self.skipped])


_HOME_PLACE_ID_ALIASES: frozenset[str] = frozenset({
    "home",
    "apartment",
    "cottage",
    "residence",
    "indoor",
    "at_home",
})
_HOME_OUTING_KINDS: frozenset[str] = frozenset({
    "stay_in",
    "stay_home",
    "home",
    "indoor",
})


def _resolve_home_schedule_fallback(
    item: Mapping[str, Any],
    *,
    world: Any,
    places: Any,
    spaces: Any,
    by_space: Mapping[str, Any],
) -> tuple[Any, str]:
    """Gracefully assign indoor/home schedule items to ``home_place`` + matching room instead of skipping."""
    if not places:
        return None, ""
    planning = item.get("planning") if isinstance(item.get("planning"), Mapping) else {}
    pid = str(item.get("place_id") or planning.get("place_id") or "").strip()
    activity_kind = str(
        item.get("activity_kind")
        or item.get("kind")
        or item.get("category")
        or planning.get("activity_kind")
        or ""
    ).strip().lower()
    outing_kind = str(item.get("outing_kind") or planning.get("outing_kind") or "").strip().lower()
    raw_room_cat = str(
        item.get("room_category")
        or planning.get("room_category")
        or item.get("room_hint")
        or planning.get("room_hint")
        or ""
    ).strip().lower()
    room_cat = normalize_room_category(raw_room_cat)
    explicit_room = str(item.get("room_id") or planning.get("room_id") or "").strip()

    is_home_signal = (
        activity_kind in HOME_ACTIVITY_KINDS
        or activity_kind in SLEEP_ACTIVITY_KINDS
        or outing_kind in _HOME_OUTING_KINDS
        or room_cat in CANONICAL_INDOOR_CATEGORIES
        or bool(explicit_room)
        or pid.lower() in _HOME_PLACE_ID_ALIASES
        or (not pid and not outing_kind)
    )
    if not is_home_signal:
        return None, ""

    home_place, bedroom = resolve_authoritative_home_bedroom(world, spaces, places)
    if home_place is None:
        home_place = next((p for p in places if (getattr(p, "kind", "") or "").lower() == "home"), None)
    if home_place is None:
        return None, ""

    home_space = by_space.get(getattr(home_place, "indoor_space_id", "") or "")
    resolved_room = ""
    if explicit_room and home_space is not None and home_space.find_room(explicit_room):
        resolved_room = explicit_room
    if not resolved_room and home_space is not None:
        loc_text = str(item.get("location") or item.get("place_hint") or planning.get("location") or "").strip()
        title_text = str(item.get("title") or "").strip()
        presence_text = str(item.get("presence") or "").strip()
        detail_text = str(item.get("detail") or "").strip()
        matched = resolve_room_in_space(
            home_space,
            location_text=loc_text,
            title_text=f"{title_text} {presence_text}".strip(),
            detail_text=detail_text,
            category=room_cat,
        )
        if matched is not None:
            resolved_room = str(matched.room_id or "")
    if not resolved_room and (activity_kind in SLEEP_ACTIVITY_KINDS or room_cat == "bedroom") and bedroom is not None:
        resolved_room = str(bedroom.room_id or "")
    if not resolved_room and home_space is not None and home_space.rooms:
        resolved_room = str(home_space.rooms[0].room_id or "")
    return home_place, resolved_room


def resolve_entries(
    items,
    batch: CalendarBatch,
    *,
    world,
    places,
    spaces,
    owner: str,
    now: datetime,
    router=None,
) -> CalendarChanges:
    """Deduplicate only after resolving time and destination. Preserve distinct occurrences."""
    changes = CalendarChanges([], 0, 0, set())
    scope = [
        world.role_id,
        world.world_id,
        owner,
        batch.day.isoformat(),
        batch.zone_name,
    ]
    by_space = {s.space_id: s for s in spaces}
    seen: set[str] = set()
    known: dict[str, str] = {}
    for item in items:
        if not isinstance(item, Mapping):
            changes.skipped += 1
            continue
        raw_id = str(item.get("id") or item.get("event_id") or "").strip()
        status = str(item.get("status") or "").strip().lower()
        if status in ("cancelled", "canceled", "deleted"):
            if raw_id:
                changes.cancellations.add(_digest(raw_id))
            else:
                changes.skipped += 1
            continue
        try:
            start, end = batch.occurrence(item)
        except (ValueError, TypeError, OverflowError):
            # Old hosts sometimes supply only a title. Never invent a departure time.
            key = _digest(["incomplete", item])
            if key in seen:
                changes.removed += 1
            else:
                seen.add(key)
                changes.skipped += 1
            continue
        target, room_id = map_schedule_item_to_place(
            item, world, places, spaces, prototype_router=router
        )
        if target is None:
            target, room_id = _resolve_home_schedule_fallback(
                item,
                world=world,
                places=places,
                spaces=spaces,
                by_space=by_space,
            )
        if target is None:
            changes.skipped += 1
            continue
        space = by_space.get(target.indoor_space_id)
        missing = bool(
            room_id
            and (
                not space
                or space.place_id != target.place_id
                or not space.find_room(room_id)
            )
        )
        if missing:
            room_id = ""
        title = str(item.get("title") or target.name).strip()[:120]
        start_iso, end_iso = (
            start.isoformat(timespec="seconds"),
            end.isoformat(timespec="seconds"),
        )
        event_key = _digest(
            raw_id or [start_iso, end_iso, target.place_id, room_id, title]
        )
        # Calendar services may project several occurrences of the same recurring event on one date.
        key = _digest([event_key, start_iso, end_iso, target.place_id, room_id])
        if key in seen:
            changes.removed += 1
            continue
        seen.add(key)
        legacy = (
            not batch.revision
            and owner == "standalone"
            and raw_id
            and raw_id not in known
        )
        leg_id = raw_id if legacy else "cal_" + _digest([scope, key])[:28]
        known[raw_id] = leg_id
        if status in {"completed", "done", "finished"}:
            state = "completed"
        elif end <= now or status == "skipped":
            state = "skipped"
        else:
            state = "planned"
        detail = str(item.get("detail") or item.get("presence") or "").strip()
        if missing:
            detail = (detail[:200] + "（原房间已变化，按地点安排）").strip()
        changes.entries.append(
            {
                "id": leg_id,
                "world_id": world.world_id,
                "role_id": world.role_id,
                "seq": len(changes.entries) + 1,
                "place_id": target.place_id,
                "room_id": room_id or "",
                "title": title,
                "detail": detail[:240],
                "transit_mode": str(item.get("transit_mode") or "walk").strip().lower(),
                "planned_depart_at": start_iso,
                "planned_arrive_at": end_iso,
                "activity_ends_at": end_iso,
                "dwell_minutes": max(1, round((end - start).total_seconds() / 60)),
                "status": state,
                "source": "companion_schedule",
                "source_event": event_key,
                "calendar_date": batch.day.isoformat(),
                "calendar_timezone": batch.zone_name,
            }
        )
    return changes


def commit_calendar(storage, world, batch, changes, *, owner, still_current=None):
    """Recheck ownership and replace only a confirmed calendar for this exact day."""
    role, wid = world.role_id, world.world_id
    key = (owner, role, wid, batch.day.isoformat(), batch.zone_name)
    saved: list[dict[str, Any]] = []
    changed = 0
    cancelled = set()
    lower = datetime.combine(batch.day, time.min, batch.zone)

    def ensure_current():
        active = storage.get_presence(role)
        if (
            not active
            or active.world_id != wid
            or storage.private_owner(role) != owner
            or (still_current and not still_current())
        ):
            raise ValueError("日程所属窗口或世界已变更。")
        return active

    with storage.transaction() as conn:
        active = ensure_current()
        match = "owner_key=? AND role_id=? AND world_id=?"
        receipt = conn.execute(
            f"SELECT revision,fingerprint FROM calendar_receipts WHERE {match} AND local_day=? AND zone=?",
            key,
        ).fetchone()
        if receipt and batch.revision <= receipt["revision"]:
            same = (
                batch.revision == receipt["revision"]
                and changes.signature == receipt["fingerprint"]
            )
            return {
                "accepted": same,
                "reason": "duplicate" if same else "stale_calendar",
                "planned_legs": 0,
                "cancelled": 0,
                "legs": [],
                "deduplicated": len(changes.entries) if same else 0,
            }
        rows = conn.execute(
            f"""SELECT * FROM itinerary_legs WHERE {match} AND calendar_date=? AND calendar_timezone=?
            AND source='companion_schedule'""",
            key,
        ).fetchall()
        known = {row["id"]: row for row in rows}
        incoming = {entry["id"] for entry in changes.entries}
        replace_day = batch.complete and not changes.skipped
        for row in rows:
            if row["status"] not in {"planned", "departed", "arrived"}:
                continue
            if row["source_event"] in changes.cancellations or (
                replace_day and row["id"] not in incoming
            ):
                storage.update_itinerary_leg_status(row["id"], "cancelled")
                cancelled.add(row["id"])
        for entry in changes.entries:
            if entry["source_event"] in changes.cancellations:
                continue
            current = known.get(entry["id"])
            if current and current["status"] in {"cancelled", "skipped", "completed"}:
                # Terminal local state cannot be reverted by a repeated projection.
                continue
            if current and current["status"] in {"departed", "arrived"}:
                # Allow monotonic forward transition when host marks the item completed/skipped (e.g. interrupted sleep).
                if entry["status"] in {"completed", "skipped"}:
                    upd = storage.update_itinerary_leg_status(current["id"], entry["status"])
                    if upd:
                        saved.append(upd)
                        if current["status"] == "departed":
                            cancelled.add(current["id"])
                continue
            if current and all(current[k] == v for k, v in entry.items()):
                continue
            place = storage.get_place(wid, entry["place_id"])
            if not place:
                raise ValueError("日程目标地点已改变。")
            if entry["room_id"]:
                space = storage.require_indoor_space(
                    place.indoor_space_id, wid, place.place_id
                )
                if not space.find_room(entry["room_id"]):
                    raise ValueError("日程目标房间已改变。")
            saved.append(storage.upsert_itinerary_leg(entry))
        if changes.entries:
            changed += storage.cancel_unfinished_autonomous_legs(
                wid,
                role,
                since_iso=lower.astimezone(timezone.utc).isoformat(timespec="seconds"),
                until_iso=(lower + timedelta(days=1))
                .astimezone(timezone.utc)
                .isoformat(timespec="seconds"),
            )
        if (active.transit or {}).get("itinerary_leg_id") in cancelled:
            origin = storage.get_place(wid, active.current_place_id)
            storage.upsert_presence(
                replace(
                    active,
                    state="co_present" if active.co_present else "staying",
                    transit=None,
                    current_lat=origin.lat if origin else active.current_lat,
                    current_lng=origin.lng if origin else active.current_lng,
                    status_line="原日程已取消。",
                    activity="日程已更新",
                    updated_at=utc_now_iso(),
                )
            )
        if batch.revision:
            conn.execute(
                """INSERT INTO calendar_receipts(owner_key,role_id,world_id,local_day,zone,revision,fingerprint)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner_key,role_id,world_id,local_day,zone)
                DO UPDATE SET revision=excluded.revision,fingerprint=excluded.fingerprint""",
                (*key, batch.revision, changes.signature),
            )
        ensure_current()
    return {
        "accepted": True,
        "changed": bool(saved or cancelled or changed),
        "planned_legs": len(saved),
        "cancelled": len(cancelled),
        "deduplicated": changes.removed,
        "skipped": changes.skipped,
        "legs": saved,
    }


def active_occurrence(storage, world, snapshot, now):
    """Match an active host event by its stable identifier and occurrence interval."""
    item = snapshot.get("active_calendar_item")
    if not isinstance(item, Mapping) or not item:
        return None
    if str(item.get("status") or "") in {"completed", "cancelled", "canceled", "skipped", "deleted"}:
        raise ValueError("日程已结束。")
    source_id = str(item.get("id") or item.get("event_id") or "").strip()
    timed = item.get("start_at") or item.get("start") or item.get("start_time")
    revision = snapshot.get("calendar_revision")
    start_iso = ""
    if timed or revision is not None:
        batch = CalendarBatch.parse(
            snapshot if revision is not None else {}, now=now, default_timezone="UTC",
        )
        start, end = batch.occurrence(item)
        if not start <= now < end:
            raise ValueError("当前不在日程时段内。")
        start_iso = start.isoformat(timespec="seconds")
    if not source_id:
        if revision is not None:
            raise ValueError("日程缺少来源编号。")
        return None
    with storage.transaction() as conn:
        owner = storage.private_owner(world.role_id)
        if revision is not None:
            seen = conn.execute(
                """SELECT revision FROM calendar_receipts WHERE owner_key=? AND world_id=?
                AND role_id=? AND local_day=? AND zone=?""",
                (owner, world.world_id, world.role_id, batch.day.isoformat(), batch.zone_name),
            ).fetchone()
            if not seen or seen["revision"] != revision:
                raise ValueError("日程版本已变更。")
        rows = conn.execute(
            """SELECT id, status, planned_depart_at, activity_ends_at FROM itinerary_legs
            WHERE owner_key=? AND world_id=? AND role_id=? AND source='companion_schedule' AND source_event=?""",
            (owner, world.world_id, world.role_id, _digest(source_id)),
        ).fetchall()
        if not rows and revision is None:
            return None
        iso = now.isoformat(timespec="seconds")
        valid = [row for row in rows if row["status"] in {"planned", "departed", "arrived"}
                 and (not start_iso or row["planned_depart_at"] == start_iso)
                 and row["planned_depart_at"] <= iso < row["activity_ends_at"]]
        if len(valid) != 1:
            raise ValueError("无法核对日程编号与时段。")
        return storage.get_itinerary_leg(valid[0]["id"])
