"""Domain repository mixin for presence state, journey logs, place memories, scene messages, and proactive candidates."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..world_models import (
    JourneyLog,
    PlaceMemory,
    PresenceState,
    ProactiveCandidate,
    SceneMessage,
    utc_now_iso,
)
from .common import _clean_role, _loads


class PresenceStorageMixin:
    """Presence state, journey logs, place memories, scene chat messages, and proactive candidates."""

    # ---------------------------------------------------------- Presence State
    def archived_presence(self, role_id: str, world_id: str) -> PresenceState | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT presence_json FROM world_presence_history WHERE role_id=? AND world_id=?",
                (role_id, world_id),
            ).fetchone()
        return PresenceState.from_dict(json.loads(row[0])) if row else None

    def activate_presence(self, presence: PresenceState) -> PresenceState:
        """Explicitly switch worlds, preserving the previous world's position and journey."""
        with self.transaction() as conn:
            current = self.get_presence(presence.role_id)
            if current and current.world_id != presence.world_id:
                conn.execute(
                    "INSERT OR REPLACE INTO world_presence_history VALUES (?,?,?)",
                    (current.role_id, current.world_id, json.dumps(current.to_dict(), ensure_ascii=False)),
                )
                notify = self.on_world_switched
                if notify:
                    self.after_commit(lambda: notify(current.role_id, current.world_id))
            return self.upsert_presence(presence, activate=True)

    def upsert_presence(self, presence: PresenceState, *, activate: bool = False) -> PresenceState:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO presence_state (
                    role_id, world_id, current_place_id, room_id, state,
                    presence_mode, co_present, co_present_expires_at, mood, mood_label, custom_mood_note, activity,
                    status_line, current_lat, current_lng, transit_json,
                    queue_revision, queued_next_place_id, pending_arrival_prompt_json,
                    last_slice_text, last_slice_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(role_id) DO UPDATE SET
                    world_id=excluded.world_id,
                    current_place_id=excluded.current_place_id,
                    room_id=excluded.room_id,
                    state=excluded.state,
                    presence_mode=excluded.presence_mode,
                    co_present=excluded.co_present,
                    co_present_expires_at=excluded.co_present_expires_at,
                    mood=excluded.mood,
                    mood_label=excluded.mood_label,
                    custom_mood_note=excluded.custom_mood_note,
                    activity=excluded.activity,
                    status_line=excluded.status_line,
                    current_lat=excluded.current_lat,
                    current_lng=excluded.current_lng,
                    transit_json=excluded.transit_json,
                    queue_revision=excluded.queue_revision,
                    queued_next_place_id=excluded.queued_next_place_id,
                    pending_arrival_prompt_json=excluded.pending_arrival_prompt_json,
                    last_slice_text=excluded.last_slice_text,
                    last_slice_at=excluded.last_slice_at,
                    updated_at=excluded.updated_at
                WHERE presence_state.world_id=excluded.world_id OR ?
                """,
                (
                    presence.role_id,
                    presence.world_id,
                    presence.current_place_id,
                    presence.room_id,
                    presence.state,
                    presence.presence_mode,
                    1 if presence.co_present else 0,
                    str(getattr(presence, "co_present_expires_at", "") or ""),
                    presence.mood,
                    presence.mood_label,
                    str(getattr(presence, "custom_mood_note", "") or "")[:80],
                    presence.activity,
                    presence.status_line,
                    float(presence.current_lat),
                    float(presence.current_lng),
                    json.dumps(presence.transit, ensure_ascii=False) if presence.transit is not None else None,
                    presence.queue_revision,
                    presence.queued_next_place_id,
                    (
                        json.dumps(presence.pending_arrival_prompt, ensure_ascii=False)
                        if presence.pending_arrival_prompt is not None
                        else None
                    ),
                    presence.last_slice_text,
                    presence.last_slice_at,
                    presence.updated_at,
                    activate,
                ),
            )
            if not cursor.rowcount:
                raise ValueError("当前世界已切换，请刷新后重试。")
        return presence

    @staticmethod
    def _row_to_presence(r: sqlite3.Row) -> PresenceState:
        keys = set(r.keys())
        return PresenceState(
            role_id=r["role_id"],
            world_id=r["world_id"],
            current_place_id=r["current_place_id"],
            room_id=r["room_id"],
            state=r["state"],
            presence_mode=r["presence_mode"],
            co_present=bool(r["co_present"]),
            co_present_expires_at=(
                str(r["co_present_expires_at"] or "") if "co_present_expires_at" in keys else ""
            ),
            mood=r["mood"],
            mood_label=r["mood_label"],
            custom_mood_note=r["custom_mood_note"] if "custom_mood_note" in keys and r["custom_mood_note"] else "",
            activity=r["activity"],
            status_line=r["status_line"],
            current_lat=float(r["current_lat"]),
            current_lng=float(r["current_lng"]),
            transit=_loads(r["transit_json"], None),
            queue_revision=str(r["queue_revision"] or ""),
            queued_next_place_id=r["queued_next_place_id"] if "queued_next_place_id" in keys else None,
            pending_arrival_prompt=(
                _loads(r["pending_arrival_prompt_json"], None)
                if "pending_arrival_prompt_json" in keys
                else None
            ),
            last_slice_text=r["last_slice_text"],
            last_slice_at=r["last_slice_at"],
            updated_at=r["updated_at"],
        )

    def get_presence(self, role_id: str) -> PresenceState | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM presence_state WHERE role_id=?", (role_id,)).fetchone()
        if not r:
            return None
        return self._row_to_presence(r)

    def list_presences(self) -> list[PresenceState]:
        """List active positions only. Keep unowned legacy rows available for review."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT p.* FROM presence_state p JOIN worlds w "
                "ON w.world_id=p.world_id AND w.role_id=p.role_id"
            ).fetchall()
        return [self._row_to_presence(r) for r in rows]

    def delete_presence(self, role_id: str) -> bool:
        """Delete a single ``presence_state`` row (used to retire stale orphan alias rows)."""
        rid = str(role_id or "").strip()
        if not rid:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM presence_state WHERE role_id=?", (rid,))
            return int(cur.rowcount or 0) > 0

    def cleanup_orphan_presence_rows(self) -> list[str]:
        """Safely retire orphaned ``presence_state`` rows whose ``role_id`` owns no world.

        Only deletes an orphan row (e.g. legacy ``role_id='companion'`` left after migrating to
        a canonical ``role-*`` ID) when at least one valid world-owning ``presence_state`` row
        already exists, guaranteeing single-role fresh DBs are never touched.
        """
        removed: list[str] = []
        with self.transaction() as conn:
            valid_rows = conn.execute(
                "SELECT p.role_id FROM presence_state p "
                "INNER JOIN worlds w ON w.world_id = p.world_id AND w.role_id = p.role_id"
            ).fetchall()
            if not valid_rows:
                return removed
            world_owners = {
                str(r["role_id"])
                for r in conn.execute("SELECT DISTINCT role_id FROM worlds").fetchall()
                if r["role_id"]
            }
            all_presences = [
                str(r["role_id"])
                for r in conn.execute("SELECT role_id FROM presence_state").fetchall()
                if r["role_id"]
            ]
            orphans = [rid for rid in all_presences if rid not in world_owners]
            for rid in orphans:
                cur = conn.execute("DELETE FROM presence_state WHERE role_id=?", (rid,))
                if int(cur.rowcount or 0) > 0:
                    removed.append(rid)
        return removed

    # ------------------------------------------------------------ Journey Logs
    def add_journey_log(self, log: JourneyLog) -> JourneyLog:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO journey_logs (
                    log_id, role_id, world_id, place_id, place_name, arrived_at,
                    day_offset, time_label, summary, weather_summary, slice_text,
                    mode, visibility
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log.log_id,
                    log.role_id,
                    log.world_id,
                    log.place_id,
                    log.place_name,
                    log.arrived_at,
                    int(log.day_offset),
                    log.time_label,
                    log.summary,
                    log.weather_summary,
                    log.slice_text,
                    log.mode,
                    log.visibility,
                ),
            )
        return log

    def list_journey_logs(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        limit: int = 40,
        include_private: bool = True,
        role_id: str | None = None,
    ) -> list[JourneyLog]:
        clauses = ["world_id=?"]
        params: list[Any] = [world_id]
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        if not include_private:
            clauses.append("visibility = 'public'")
        if role_id is not None:
            clauses.append("role_id IN ('', ?)")
            params.append(_clean_role(role_id))
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM journey_logs WHERE {' AND '.join(clauses)} ORDER BY day_offset DESC, arrived_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            JourneyLog(
                log_id=r["log_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                place_name=r["place_name"],
                arrived_at=r["arrived_at"],
                day_offset=int(r["day_offset"]),
                time_label=r["time_label"],
                summary=r["summary"],
                weather_summary=r["weather_summary"],
                slice_text=r["slice_text"],
                mode=r["mode"],
                visibility=r["visibility"],
            )
            for r in rows
        ]

    # ---------------------------------------------------------- Place Memories
    def add_place_memory(self, mem: PlaceMemory) -> PlaceMemory:
        owner = self._require_owner(mem.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO place_memories (
                    owner_key,
                    memory_id, role_id, world_id, place_id, title, content,
                    created_at, visibility, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    title=excluded.title,
                    content=excluded.content,
                    created_at=excluded.created_at,
                    visibility=excluded.visibility,
                    metadata_json=excluded.metadata_json
                WHERE place_memories.owner_key=excluded.owner_key AND place_memories.role_id=excluded.role_id
                  AND place_memories.world_id=excluded.world_id AND place_memories.place_id=excluded.place_id
                """,
                (
                    owner,
                    mem.memory_id,
                    mem.role_id,
                    mem.world_id,
                    mem.place_id,
                    mem.title,
                    mem.content,
                    mem.created_at,
                    mem.visibility,
                    json.dumps(mem.metadata, ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return mem

    def list_place_memories(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        include_private: bool = True,
        limit: int = 50,
        role_id: str | None = None,
        room_id: str = "",
        room_name: str = "",
        furniture_id: str = "",
        furniture: str = "",
    ) -> list[PlaceMemory]:
        clauses, params = self._private_rows(role_id, include_private=include_private, allow_public=True)
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        order = "created_at DESC, memory_id"
        if room_id or room_name:
            # Prioritize verified room/item metadata before limiting a busy place's history.
            order = (
                """CASE WHEN json_valid(metadata_json) THEN
                CASE WHEN
                    CASE WHEN ? <> '' AND COALESCE(json_extract(metadata_json, '$.geo_room_id'), '') <> ''
                    THEN json_extract(metadata_json, '$.geo_room_id') = ?
                    ELSE ? <> '' AND coalesce(json_extract(metadata_json, '$.geo_room_name'),
                                              json_extract(metadata_json, '$.room_name')) = ? END
                THEN CASE WHEN ? <> '' AND COALESCE(json_extract(metadata_json, '$.furniture_id'), '') <> ''
                    THEN CASE WHEN json_extract(metadata_json, '$.furniture_id') = ? THEN 2 ELSE 1 END
                    WHEN ? <> '' AND coalesce(json_extract(metadata_json, '$.furniture'),
                                              json_extract(metadata_json, '$.geo_anchor_item')) = ? THEN 2
                    ELSE 1 END
                ELSE 0 END ELSE 0 END DESC, """
                + order
            )
            params.extend((room_id, room_id, room_name, room_name, furniture_id, furniture_id, furniture, furniture))
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM place_memories WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            PlaceMemory(
                memory_id=r["memory_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                title=r["title"],
                content=r["content"],
                created_at=r["created_at"],
                visibility=r["visibility"],
                metadata=_loads(r["metadata_json"], {}),
            )
            for r in rows
        ]

    def delete_place_memory(
        self, memory_id: str, *, role_id: str | None = None, world_id: str | None = None
    ) -> bool:
        mid = str(memory_id or "").strip()
        if not mid:
            return False
        clauses, params = self._private_rows(role_id)
        clauses.append("memory_id=?")
        params.append(mid)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        with self._lock:
            cur = self._conn.execute(f"DELETE FROM place_memories WHERE {' AND '.join(clauses)}", params)
        return cur.rowcount > 0

    def get_place_memory(
        self, memory_id: str, *, role_id: str | None = None, world_id: str | None = None
    ) -> PlaceMemory | None:
        mid = str(memory_id or "").strip()
        if not mid:
            return None
        clauses, params = self._private_rows(role_id)
        clauses.append("memory_id=?")
        params.append(mid)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        with self._lock:
            r = self._conn.execute(f"SELECT * FROM place_memories WHERE {' AND '.join(clauses)}", params).fetchone()
        if r is None:
            return None
        return PlaceMemory(
            memory_id=r["memory_id"],
            role_id=r["role_id"],
            world_id=r["world_id"],
            place_id=r["place_id"],
            title=r["title"],
            content=r["content"],
            created_at=r["created_at"],
            visibility=r["visibility"],
            metadata=_loads(r["metadata_json"], {}),
        )

    # ---------------------------------------------------------- Scene Messages
    def add_scene_message(self, msg: SceneMessage) -> SceneMessage:
        owner = self._require_owner(msg.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO scene_messages (
                    owner_key,
                    id, role_id, world_id, place_id, sender, name,
                    text, timestamp, created_at, mode, visibility
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    sender=excluded.sender,
                    name=excluded.name,
                    text=excluded.text,
                    timestamp=excluded.timestamp,
                    created_at=excluded.created_at,
                    mode=excluded.mode,
                    visibility=excluded.visibility
                WHERE scene_messages.owner_key=excluded.owner_key AND scene_messages.role_id=excluded.role_id
                  AND scene_messages.world_id=excluded.world_id AND scene_messages.place_id=excluded.place_id
                """,
                (
                    owner,
                    msg.id,
                    msg.role_id,
                    msg.world_id,
                    msg.place_id,
                    msg.sender,
                    msg.name,
                    msg.text,
                    msg.timestamp,
                    msg.created_at,
                    msg.mode,
                    msg.visibility,
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return msg

    def list_scene_messages(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        limit: int = 50,
        role_id: str | None = None,
    ) -> list[SceneMessage]:
        clauses, params = self._private_rows(role_id)
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        params.append(max(1, int(limit)))
        sql = (
            f"SELECT * FROM (SELECT *, rowid AS _rid FROM scene_messages WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?) ORDER BY created_at ASC, _rid ASC"
        )
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            SceneMessage(
                id=r["id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                sender=r["sender"],
                name=r["name"],
                text=r["text"],
                timestamp=r["timestamp"],
                created_at=r["created_at"],
                mode=r["mode"],
                visibility=r["visibility"],
            )
            for r in rows
        ]

    # ---------------------------------------------------- Proactive Candidates
    def add_proactive_candidate(self, cand: ProactiveCandidate, *, world_id: str = "") -> ProactiveCandidate:
        with self._lock:
            owner = self.private_owner(cand.role_id)
            presence = self.get_presence(cand.role_id)
            if not owner or not presence:
                return cand
            self._conn.execute(
                """
                INSERT OR IGNORE INTO proactive_candidates (
                    candidate_id, role_id, source_owner, thought_origin, event_type,
                    title, detail, note, place_id, occurred_at, expires_at,
                    resonance_score, consumed, owner_key, world_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cand.candidate_id,
                    cand.role_id,
                    cand.source_owner,
                    cand.thought_origin,
                    cand.event_type,
                    cand.title,
                    cand.detail,
                    cand.note,
                    cand.place_id,
                    cand.occurred_at,
                    cand.expires_at,
                    float(cand.resonance_score),
                    1 if cand.consumed else 0,
                    owner,
                    world_id or presence.world_id,
                ),
            )
        return cand

    def poll_proactive_candidates(
        self,
        role_id: str,
        *,
        since: str | None = None,
        limit: int = 5,
        mark_consumed: bool = False,
    ) -> list[ProactiveCandidate]:
        now_iso = utc_now_iso()
        presence = self.get_presence(role_id)
        if not presence:
            return []
        clauses = ["role_id=?", "owner_key=?", "world_id=?", "consumed=0", "(expires_at='' OR expires_at > ?)"]
        params: list[Any] = [role_id, self.private_owner(role_id), presence.world_id, now_iso]
        if since:
            clauses.append("occurred_at >= ?")
            params.append(since)
        params.append(max(1, min(20, int(limit))))
        sql = f"SELECT * FROM proactive_candidates WHERE {' AND '.join(clauses)} ORDER BY resonance_score DESC, occurred_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            items = [
                ProactiveCandidate(
                    candidate_id=r["candidate_id"],
                    role_id=r["role_id"],
                    source_owner=r["source_owner"],
                    thought_origin=r["thought_origin"],
                    event_type=r["event_type"],
                    title=r["title"],
                    detail=r["detail"],
                    note=r["note"],
                    place_id=r["place_id"],
                    occurred_at=r["occurred_at"],
                    expires_at=r["expires_at"],
                    resonance_score=float(r["resonance_score"]),
                    consumed=bool(r["consumed"]),
                )
                for r in rows
            ]
            if mark_consumed and items:
                ids = [c.candidate_id for c in items]
                placeholders = ",".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE proactive_candidates SET consumed=1 WHERE candidate_id IN ({placeholders})",
                    ids,
                )
        return items

    def mark_proactive_candidates_consumed(
        self,
        candidate_ids: list[str] | tuple[str, ...],
        *,
        role_id: str | None = None,
    ) -> int:
        """Mark exact confirmed proactive candidate IDs as consumed (never pre-consume on failure)."""
        clean_ids = [str(cid or "").strip() for cid in (candidate_ids or ()) if str(cid or "").strip()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        clauses = [f"candidate_id IN ({placeholders})", "consumed=0"]
        params: list[Any] = list(clean_ids)
        if role_id is not None:
            clauses.append("role_id=?")
            params.append(_clean_role(role_id))
        with self._lock:
            cur = self._conn.execute(
                f"UPDATE proactive_candidates SET consumed=1 WHERE {' AND '.join(clauses)}",
                params,
            )
            return int(cur.rowcount or 0)
