"""Domain repository mixin for autonomous itinerary legs, daily plans, and wishlist pins."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from ..world_models import new_id, utc_now_iso
from .common import _clean_role


class ItineraryStorageMixin:
    """Autonomous itinerary legs, daily plan state, and wishlist pins persistence."""

    # ---------------------------------------------------- Autonomous Itinerary Legs
    @staticmethod
    def _row_to_itinerary_leg(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "world_id": str(row["world_id"]),
            "role_id": str(row["role_id"]),
            "seq": int(row["seq"] or 0),
            "place_id": str(row["place_id"]),
            "room_id": str(row["room_id"] or ""),
            "title": str(row["title"] or ""),
            "detail": str(row["detail"] or ""),
            "transit_mode": str(row["transit_mode"] or "walk"),
            "planned_depart_at": str(row["planned_depart_at"] or ""),
            "planned_arrive_at": str(row["planned_arrive_at"] or ""),
            "dwell_minutes": int(row["dwell_minutes"] or 45),
            "status": str(row["status"] or "planned"),
            "source": str(row["source"] or "autonomous_daily"),
            "activity_ends_at": row["activity_ends_at"],
            "arrived_at": row["arrived_at"],
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_itinerary_leg(self, leg: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        leg_id = str(leg.get("id") or new_id("leg")).strip()
        valid_statuses = ("planned", "departed", "arrived", "completed", "skipped", "cancelled")
        raw_status = str(leg.get("status") or "planned").strip().lower()
        status = raw_status if raw_status in valid_statuses else "planned"
        valid_sources = ("companion_schedule", "autonomous_daily", "llm_tool", "user_queue")
        raw_source = str(leg.get("source") or "autonomous_daily").strip().lower()
        source = raw_source if raw_source in valid_sources else "autonomous_daily"
        rec = {
            "id": leg_id,
            "world_id": str(leg.get("world_id") or "").strip(),
            "role_id": str(leg.get("role_id") or "companion").strip() or "companion",
            "seq": int(leg.get("seq") or 0),
            "place_id": str(leg.get("place_id") or "").strip(),
            "room_id": str(leg.get("room_id") or "").strip(),
            "title": str(leg.get("title") or "").strip()[:160],
            "detail": str(leg.get("detail") or "").strip()[:400],
            "transit_mode": str(leg.get("transit_mode") or "walk").strip().lower() or "walk",
            "planned_depart_at": str(leg.get("planned_depart_at") or now).strip(),
            "planned_arrive_at": str(leg.get("planned_arrive_at") or "").strip(),
            "dwell_minutes": max(1, min(1440, int(leg.get("dwell_minutes") or 45))),
            "status": status,
            "source": source,
            "activity_ends_at": str(leg.get("activity_ends_at") or ""),
            "arrived_at": str(leg.get("arrived_at") or ""),
            "created_at": str(leg.get("created_at") or now).strip(),
            "updated_at": now,
        }
        with self._lock:
            owner = self._require_owner(rec["role_id"])
            cursor = self._conn.execute(
                """
                INSERT INTO itinerary_legs (
                    id, world_id, role_id, seq, place_id, room_id, title, detail,
                    transit_mode, planned_depart_at, planned_arrive_at, dwell_minutes,
                    status, source, created_at, updated_at, owner_key, calendar_date,
                    calendar_timezone, source_event, activity_ends_at, arrived_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    seq=excluded.seq,
                    place_id=excluded.place_id,
                    room_id=excluded.room_id,
                    title=excluded.title,
                    detail=excluded.detail,
                    transit_mode=excluded.transit_mode,
                    planned_depart_at=excluded.planned_depart_at,
                    planned_arrive_at=excluded.planned_arrive_at,
                    dwell_minutes=excluded.dwell_minutes,
                    status=excluded.status,
                    source=excluded.source,
                    updated_at=excluded.updated_at,
                    calendar_date=excluded.calendar_date,
                    calendar_timezone=excluded.calendar_timezone,
                    source_event=excluded.source_event,
                    activity_ends_at=excluded.activity_ends_at,
                    arrived_at=excluded.arrived_at
                WHERE itinerary_legs.world_id=excluded.world_id AND itinerary_legs.role_id=excluded.role_id
                  AND itinerary_legs.owner_key=excluded.owner_key AND itinerary_legs.source=excluded.source
                """,
                (
                    rec["id"],
                    rec["world_id"],
                    rec["role_id"],
                    rec["seq"],
                    rec["place_id"],
                    rec["room_id"],
                    rec["title"],
                    rec["detail"],
                    rec["transit_mode"],
                    rec["planned_depart_at"],
                    rec["planned_arrive_at"],
                    rec["dwell_minutes"],
                    rec["status"],
                    rec["source"],
                    rec["created_at"],
                    rec["updated_at"],
                    owner,
                    str(leg.get("calendar_date") or ""),
                    str(leg.get("calendar_timezone") or ""),
                    str(leg.get("source_event") or ""),
                    rec["activity_ends_at"],
                    rec["arrived_at"],
                ),
            )
            if not cursor.rowcount:
                raise ValueError("行程编号已被其他目标占用。")
        return rec

    def replace_planned_itinerary_legs(
        self,
        world_id: str,
        role_id: str,
        legs: list[dict[str, Any]],
        *,
        source: str | None = None,
        since_iso: str = "",
        until_iso: str = "",
    ) -> list[dict[str, Any]]:
        """Replace only the submitted sources and date range in the current window."""
        sources = {source} if source else {item.get("source") or "autonomous_daily" for item in legs}
        with self.transaction() as conn:
            owner = self._require_owner(role_id)
            for origin in sources:
                conn.execute(
                    """UPDATE itinerary_legs SET status='cancelled', updated_at=?
                    WHERE world_id=? AND role_id=? AND owner_key=? AND status='planned' AND source=?
                      AND (?='' OR planned_depart_at>=?) AND (?='' OR planned_depart_at<?)""",
                    (utc_now_iso(), world_id, role_id, owner, origin, since_iso, since_iso, until_iso, until_iso),
                )
            return [
                self.upsert_itinerary_leg(
                    {
                        **item,
                        "world_id": world_id,
                        "role_id": role_id,
                        "seq": item.get("seq", idx),
                        "source": source or item.get("source") or "autonomous_daily",
                    }
                )
                for idx, item in enumerate(legs, 1)
            ]

    def list_itinerary_legs(
        self,
        world_id: str,
        role_id: str,
        *,
        statuses: list[str] | tuple[str, ...] | None = None,
        limit: int = 30,
        since_iso: str | None = None,
        until_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        where = ["world_id=?", "role_id=?", "owner_key=?"]
        params: list[Any] = [world_id, role_id, self.private_owner(role_id)]
        if statuses:
            where.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        else:
            where.append("status<>'cancelled'")
        if since_iso:
            where.append(
                "(planned_depart_at>=? OR (status IN ('departed','arrived') AND "
                "MAX(activity_ends_at,planned_arrive_at)>?))"
            )
            params.extend((since_iso, since_iso))
        if until_iso:
            where.append("planned_depart_at<?")
            params.append(until_iso)
        order = "planned_depart_at,seq,id"
        if not statuses:
            order = (
                "CASE WHEN status IN ('departed','arrived','planned') THEN 0 ELSE 1 END,"
                "CASE WHEN status IN ('departed','arrived','planned') THEN planned_depart_at END,"
                "planned_depart_at DESC,seq,id"
            )
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM (SELECT * FROM itinerary_legs WHERE {' AND '.join(where)} "
                f"ORDER BY {order} LIMIT ?) ORDER BY planned_depart_at,seq,id",
                [*params, max(1, min(200, int(limit)))],
            ).fetchall()
        return [self._row_to_itinerary_leg(row) for row in rows]

    def get_itinerary_leg(self, leg_id: str) -> dict[str, Any] | None:
        lid = str(leg_id or "").strip()
        if not lid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM itinerary_legs WHERE id=?", (lid,)).fetchone()
        if row is None or row["owner_key"] != self.private_owner(row["role_id"]):
            return None
        return self._row_to_itinerary_leg(row)

    def update_itinerary_leg_status(
        self,
        leg_id: str,
        status: str,
        *,
        extra_fields: dict[str, Any] | None = None,
        expected: str = "",
    ) -> dict[str, Any] | None:
        lid = str(leg_id or "").strip()
        if not lid:
            return None
        valid_statuses = ("planned", "departed", "arrived", "completed", "skipped", "cancelled")
        st = str(status or "").strip().lower()
        if st not in valid_statuses:
            return None
        now = utc_now_iso()
        extra = dict(extra_fields or {})
        allowed_extra = {"arrived_at", "planned_arrive_at", "room_id", "title", "detail", "transit_mode", "dwell_minutes"}
        if st == "arrived":
            extra.setdefault("arrived_at", now)
        sets = ["status=?", "updated_at=?"]
        vals: list[Any] = [st, now]
        for k, v in extra.items():
            if k in allowed_extra and v is not None:
                sets.append(f"{k}=?")
                vals.append(v)
        with self.transaction() as conn:
            current = self.get_itinerary_leg(lid)
            if not current or (expected and current["status"] != expected):
                return None
            if current["status"] in ("cancelled", "skipped", "completed") and current["status"] != st:
                return None
            conn.execute(f"UPDATE itinerary_legs SET {', '.join(sets)} WHERE id=?", [*vals, lid])
            return self.get_itinerary_leg(lid)

    def daily_plan_state(self, key: tuple[str, ...]) -> tuple[str, float]:
        with self._lock:
            row = self._conn.execute(
                "SELECT plan_revision,retry_after FROM daily_plans "
                "WHERE owner_key=? AND role_id=? AND world_id=? AND local_day=? AND zone=?",
                key,
            ).fetchone()
        return (row["plan_revision"], row["retry_after"]) if row else ("", 0.0)

    def save_daily_plan_state(self, key: tuple[str, ...], *, revision: str = "", retry_after: float = 0.0) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO daily_plans(owner_key,role_id,world_id,local_day,zone,plan_revision,retry_after)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner_key,role_id,world_id,local_day,zone) DO UPDATE SET
                plan_revision=CASE WHEN excluded.plan_revision<>'' THEN excluded.plan_revision ELSE plan_revision END,
                retry_after=excluded.retry_after""",
                (*key, revision, retry_after),
            )

    def itinerary_revision(self, world_id: str, role_id: str) -> tuple[str, int]:
        """A cancellation claim describes the entire active plan, including rows outside the first page."""
        digest = hashlib.sha256()
        owner = self.private_owner(role_id)
        digest.update(json.dumps((world_id, role_id, owner)).encode())
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM itinerary_legs WHERE world_id=? AND role_id=?
                AND owner_key=? AND status IN ('planned','departed') ORDER BY id""",
                (world_id, role_id, owner),
            )
            count = 0
            for row in rows:
                digest.update(json.dumps(dict(row), sort_keys=True, separators=(",", ":")).encode())
                count += 1
        return digest.hexdigest()[:24], count

    def cancel_itinerary_legs(
        self,
        world_id: str,
        role_id: str,
        *,
        leg_id: str | None = None,
    ) -> int:
        now = utc_now_iso()
        wid = str(world_id or "").strip()
        rid = str(role_id or "companion").strip() or "companion"
        lid = str(leg_id or "").strip()
        with self._lock:
            if lid:
                cur = self._conn.execute(
                    """
                    UPDATE itinerary_legs
                    SET status='cancelled', updated_at=?
                    WHERE id=? AND world_id=? AND role_id=? AND owner_key=? AND status IN ('planned', 'departed')
                    """,
                    (now, lid, wid, rid, self.private_owner(rid)),
                )
            else:
                cur = self._conn.execute(
                    """
                    UPDATE itinerary_legs
                    SET status='cancelled', updated_at=?
                    WHERE world_id=? AND role_id=? AND owner_key=? AND status IN ('planned', 'departed')
                    """,
                    (now, wid, rid, self.private_owner(rid)),
                )
            return int(cur.rowcount or 0)

    def cancel_unfinished_autonomous_legs(
        self,
        world_id: str,
        role_id: str,
        *,
        since_iso: str = "",
        until_iso: str = "",
    ) -> int:
        """Cancel unfinished (both ``planned`` and stale ``departed``) ``autonomous_daily`` legs."""
        now = utc_now_iso()
        wid = str(world_id or "").strip()
        rid = str(role_id or "companion").strip() or "companion"
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE itinerary_legs
                SET status='cancelled', updated_at=?
                WHERE world_id=? AND role_id=?
                  AND source='autonomous_daily' AND owner_key=?
                  AND (
                    (status='planned' AND (?='' OR planned_depart_at>=?) AND (?='' OR planned_depart_at<?))
                    OR (status='departed' AND (?='' OR planned_depart_at<?))
                  )
                """,
                (
                    now,
                    wid,
                    rid,
                    self.private_owner(rid),
                    since_iso,
                    since_iso,
                    until_iso,
                    until_iso,
                    until_iso,
                    until_iso,
                ),
            )
            return int(cur.rowcount or 0)

    # --------------------------------------------------------- Wishlist Pins
    @staticmethod
    def _row_to_wishlist_pin(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "wishlist_id": str(row["wishlist_id"]),
            "role_id": str(row["role_id"]),
            "world_id": str(row["world_id"]),
            "place_id": str(row["place_id"] or ""),
            "name": str(row["name"] or ""),
            "city": str(row["city"] or ""),
            "region_name": str(row["region_name"] or ""),
            "location_pending": not bool(row["place_id"]),
            "lat": float(row["lat"]) if row["place_id"] else None,
            "lng": float(row["lng"]) if row["place_id"] else None,
            "status": "visited" if str(row["status"] or "") == "visited" else "want",
            "note": str(row["note"] or ""),
            "added_by": str(row["added_by"] or "user"),
            "created_at": str(row["created_at"] or ""),
            "visited_at": str(row["visited_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_wishlist_pin(self, pin: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        wid = str(pin.get("wishlist_id") or "").strip()
        if not wid:
            raise ValueError("wishlist_id is required")
        status = "visited" if str(pin.get("status") or "").strip().lower() == "visited" else "want"
        row_data = {
            "wishlist_id": wid,
            "role_id": _clean_role(pin.get("role_id")),
            "world_id": str(pin.get("world_id") or "").strip(),
            "place_id": str(pin.get("place_id") or "").strip(),
            "name": str(pin.get("name") or "").strip()[:80],
            "city": str(pin.get("city") or "").strip()[:60],
            "region_name": str(pin.get("region_name") or "").strip()[:80],
            "lat": float(pin.get("lat") or 0.0),
            "lng": float(pin.get("lng") or 0.0),
            "status": status,
            "note": str(pin.get("note") or "").strip()[:240],
            "added_by": str(pin.get("added_by") or "user").strip()[:32] or "user",
            "created_at": str(pin.get("created_at") or now),
            "visited_at": str(pin.get("visited_at") or (now if status == "visited" else "")),
            "updated_at": str(pin.get("updated_at") or now),
        }
        with self.transaction():
            saved = self._conn.execute(
                """
                INSERT INTO wishlist_pins (
                    wishlist_id, role_id, world_id, place_id, name, city, region_name,
                    lat, lng, status, note, added_by, created_at, visited_at, updated_at
                ) VALUES (
                    :wishlist_id, :role_id, :world_id, :place_id, :name, :city, :region_name,
                    :lat, :lng, :status, :note, :added_by, :created_at, :visited_at, :updated_at
                )
                ON CONFLICT(wishlist_id) DO UPDATE SET
                    place_id=excluded.place_id,
                    name=excluded.name,
                    city=excluded.city,
                    region_name=excluded.region_name,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    status=excluded.status,
                    note=excluded.note,
                    visited_at=excluded.visited_at,
                    updated_at=excluded.updated_at
                WHERE wishlist_pins.role_id=excluded.role_id AND wishlist_pins.world_id=excluded.world_id
                """,
                row_data,
            )
            if not saved.rowcount:
                raise ValueError("愿望已属于其他世界或角色。")
        return row_data

    def list_wishlist_pins(
        self,
        world_id: str,
        role_id: str = "",
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        rid = _clean_role(role_id)
        clauses = ["world_id=?"]
        params: list[Any] = [wid]
        if rid:
            clauses.append("role_id=?")
            params.append(rid)
        if status in ("want", "visited"):
            clauses.append("status=?")
            params.append(status)
        sql = f"SELECT * FROM wishlist_pins WHERE {' AND '.join(clauses)} ORDER BY CASE status WHEN 'want' THEN 0 ELSE 1 END, updated_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_wishlist_pin(r) for r in rows]

    def get_wishlist_pin(self, wishlist_id: str) -> dict[str, Any] | None:
        wid = str(wishlist_id or "").strip()
        if not wid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM wishlist_pins WHERE wishlist_id=?",
                (wid,),
            ).fetchone()
        return self._row_to_wishlist_pin(row) if row is not None else None

    def find_wishlist_pin(
        self,
        world_id: str,
        role_id: str = "",
        *,
        place_id: str = "",
        name: str = "",
    ) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        rid = _clean_role(role_id)
        pid = str(place_id or "").strip()
        pname = str(name or "").strip().lower()
        with self._lock:
            if pid:
                row = self._conn.execute(
                    "SELECT * FROM wishlist_pins WHERE world_id=? AND role_id=? AND place_id=? LIMIT 1",
                    (wid, rid, pid),
                ).fetchone()
                if row is not None:
                    return self._row_to_wishlist_pin(row)
            if pname:
                rows = self._conn.execute(
                    "SELECT * FROM wishlist_pins WHERE world_id=? AND role_id=?",
                    (wid, rid),
                ).fetchall()
                for r in rows:
                    if str(r["name"] or "").strip().lower() == pname:
                        return self._row_to_wishlist_pin(r)
        return None

    def delete_wishlist_pin(self, wishlist_id: str) -> bool:
        wid = str(wishlist_id or "").strip()
        if not wid:
            return False
        with self.transaction():
            cur = self._conn.execute(
                "DELETE FROM wishlist_pins WHERE wishlist_id=?",
                (wid,),
            )
            return bool(cur.rowcount and cur.rowcount > 0)
