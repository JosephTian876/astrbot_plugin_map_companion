"""Domain repository mixin for worlds, places, transit edges, town layouts, and world snapshots."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from ..world_models import PlaceNode, TransitEdge, World, utc_now_iso
from .common import _loads


class WorldsStorageMixin:
    """World topology, places, transit edges, town layouts, and world snapshots persistence."""

    # ------------------------------------------------------------------ Worlds
    def upsert_world(self, world: World) -> World:
        now = utc_now_iso()
        world.updated_at = now
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO worlds (
                    world_id, role_id, role_name, name, tagline, aesthetic_hint, description, mode,
                    active_renderer, realism_level, theme_id,
                    default_center_json, default_city_json, vector_map_json,
                    world_familiarity, discovered_place_ids_json,
                    schema_version, template_id, tags_json, canon_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id) DO UPDATE SET
                    role_id=excluded.role_id,
                    role_name=excluded.role_name,
                    name=excluded.name,
                    tagline=excluded.tagline,
                    aesthetic_hint=excluded.aesthetic_hint,
                    description=excluded.description,
                    mode=excluded.mode,
                    active_renderer=excluded.active_renderer,
                    realism_level=excluded.realism_level,
                    theme_id=excluded.theme_id,
                    default_center_json=excluded.default_center_json,
                    default_city_json=excluded.default_city_json,
                    vector_map_json=excluded.vector_map_json,
                    world_familiarity=excluded.world_familiarity,
                    discovered_place_ids_json=excluded.discovered_place_ids_json,
                    schema_version=excluded.schema_version,
                    template_id=excluded.template_id,
                    tags_json=excluded.tags_json,
                    canon_json=excluded.canon_json,
                    updated_at=excluded.updated_at
                WHERE worlds.role_id=excluded.role_id
                """,
                (
                    world.world_id,
                    world.role_id,
                    world.role_name,
                    world.name,
                    world.tagline,
                    world.aesthetic_hint,
                    world.description,
                    world.mode,
                    world.active_renderer,
                    int(world.realism_level),
                    world.theme_id,
                    json.dumps(world.default_center, ensure_ascii=False),
                    json.dumps(world.default_city, ensure_ascii=False),
                    json.dumps(world.vector_map, ensure_ascii=False),
                    str(world.world_familiarity or "mostly_known"),
                    json.dumps(list(world.discovered_place_ids), ensure_ascii=False),
                    int(world.schema_version or 2),
                    world.template_id,
                    json.dumps(world.tags, ensure_ascii=False),
                    json.dumps(world.to_dict().get("world_canon") or {}, ensure_ascii=False),
                    world.created_at,
                    world.updated_at,
                ),
            )
            if not cursor.rowcount:
                raise ValueError("世界编号已属于其他角色。")
            with self._wishlist_index_lock:
                self._known_worlds_wishlist_index.add(world.world_id)
        return world

    def get_world(self, world_id: str) -> World | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM worlds WHERE world_id=?", (world_id,)).fetchone()
        return self._row_to_world(row) if row else None

    def list_worlds(self, role_id: str | None = None) -> list[World]:
        with self._lock:
            if role_id:
                rows = self._conn.execute(
                    "SELECT * FROM worlds WHERE role_id=? ORDER BY updated_at DESC",
                    (role_id,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM worlds ORDER BY updated_at DESC").fetchall()
        return [self._row_to_world(r) for r in rows]

    @staticmethod
    def _row_to_world(row: sqlite3.Row) -> World:
        keys = set(row.keys())
        return World.from_dict(
            {
                "world_id": row["world_id"],
                "role_id": row["role_id"],
                "role_name": row["role_name"],
                "name": row["name"],
                "tagline": row["tagline"] if "tagline" in keys else "",
                "aesthetic_hint": row["aesthetic_hint"] if "aesthetic_hint" in keys else "",
                "description": row["description"],
                "mode": row["mode"],
                "active_renderer": row["active_renderer"],
                "realism_level": int(row["realism_level"]),
                "theme_id": row["theme_id"],
                "default_center": _loads(row["default_center_json"], {"lat": 36.0671, "lng": 120.3826, "zoom": 13.0}),
                "default_city": _loads(row["default_city_json"], {}) if "default_city_json" in keys else {},
                "vector_map": _loads(row["vector_map_json"], {}) if "vector_map_json" in keys else {},
                "world_familiarity": row["world_familiarity"] if "world_familiarity" in keys else "mostly_known",
                "discovered_place_ids": (
                    _loads(row["discovered_place_ids_json"], [])
                    if "discovered_place_ids_json" in keys
                    else []
                ),
                "schema_version": int(row["schema_version"]) if "schema_version" in keys else 2,
                "template_id": row["template_id"] if "template_id" in keys else "",
                "tags": _loads(row["tags_json"], []),
                "world_canon": _loads(row["canon_json"], {}) if "canon_json" in keys else {},
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    # ------------------------------------------------------------------ Places
    def upsert_place(self, place: PlaceNode) -> PlaceNode:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO places (
                    place_id, world_id, region_name, city, name, subtitle, kind,
                    indoor_or_outdoor, lat, lng, canvas_x, canvas_y, timezone,
                    familiarity_score, visit_count, fog_state, indoor_space_id,
                    backdrop_key, backdrop_url, visual_brief, summary, tags_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id, place_id) DO UPDATE SET
                    region_name=excluded.region_name,
                    city=excluded.city,
                    name=excluded.name,
                    subtitle=excluded.subtitle,
                    kind=excluded.kind,
                    indoor_or_outdoor=excluded.indoor_or_outdoor,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    canvas_x=excluded.canvas_x,
                    canvas_y=excluded.canvas_y,
                    timezone=excluded.timezone,
                    familiarity_score=excluded.familiarity_score,
                    visit_count=excluded.visit_count,
                    fog_state=excluded.fog_state,
                    indoor_space_id=excluded.indoor_space_id,
                    backdrop_key=excluded.backdrop_key,
                    backdrop_url=excluded.backdrop_url,
                    visual_brief=excluded.visual_brief,
                    summary=excluded.summary,
                    tags_json=excluded.tags_json
                """,
                (
                    place.place_id,
                    place.world_id,
                    place.region_name,
                    place.city,
                    place.name,
                    place.subtitle,
                    place.kind,
                    place.indoor_or_outdoor,
                    float(place.lat),
                    float(place.lng),
                    float(place.canvas_x),
                    float(place.canvas_y),
                    place.timezone,
                    float(place.familiarity_score),
                    int(place.visit_count),
                    place.fog_state,
                    place.indoor_space_id,
                    place.backdrop_key,
                    place.backdrop_url,
                    place.visual_brief,
                    place.summary,
                    json.dumps(place.tags, ensure_ascii=False),
                ),
            )
            is_wish = str(place.kind or "").strip().lower() == "wishlist"
            with self._wishlist_index_lock:
                self._known_worlds_wishlist_index.add(place.world_id)
                bucket = self._wishlist_place_ids_by_world.get(place.world_id)
                if is_wish:
                    if bucket is None:
                        self._wishlist_place_ids_by_world[place.world_id] = {place.place_id}
                    else:
                        bucket.add(place.place_id)
                elif bucket is not None:
                    bucket.discard(place.place_id)
        return place

    def get_place(self, world_id: str, place_id: str) -> PlaceNode | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM places WHERE world_id=? AND place_id=?",
                (world_id, place_id),
            ).fetchone()
        if not row:
            return None
        pl = self._row_to_place(row)
        is_wish = str(pl.kind or "").strip().lower() == "wishlist"
        with self._wishlist_index_lock:
            self._known_worlds_wishlist_index.add(pl.world_id)
            bucket = self._wishlist_place_ids_by_world.get(pl.world_id)
            if is_wish:
                if bucket is None:
                    self._wishlist_place_ids_by_world[pl.world_id] = {pl.place_id}
                else:
                    bucket.add(pl.place_id)
            elif bucket is not None:
                bucket.discard(pl.place_id)
        return pl

    def list_places(self, world_id: str) -> list[PlaceNode]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM places WHERE world_id=? ORDER BY visit_count DESC, name ASC",
                (world_id,),
            ).fetchall()
        places = [self._row_to_place(r) for r in rows]
        wish_ids = {p.place_id for p in places if str(p.kind or "").strip().lower() == "wishlist"}
        with self._wishlist_index_lock:
            self._known_worlds_wishlist_index.add(world_id)
            if wish_ids:
                self._wishlist_place_ids_by_world[world_id] = wish_ids
            else:
                self._wishlist_place_ids_by_world.pop(world_id, None)
        return places

    def delete_place(self, world_id: str, place_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM places WHERE world_id=? AND place_id=?",
                (world_id, place_id),
            )
            self._conn.execute(
                "DELETE FROM transit_edges WHERE world_id=? AND (from_place_id=? OR to_place_id=?)",
                (world_id, place_id, place_id),
            )
            with self._wishlist_index_lock:
                bucket = self._wishlist_place_ids_by_world.get(world_id)
                if bucket is not None:
                    bucket.discard(place_id)
        return cur.rowcount > 0

    @staticmethod
    def _row_to_place(row: sqlite3.Row) -> PlaceNode:
        return PlaceNode(
            place_id=row["place_id"],
            world_id=row["world_id"],
            region_name=row["region_name"],
            city=row["city"],
            name=row["name"],
            subtitle=row["subtitle"],
            kind=row["kind"],
            indoor_or_outdoor=row["indoor_or_outdoor"],
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            canvas_x=float(row["canvas_x"]),
            canvas_y=float(row["canvas_y"]),
            timezone=row["timezone"],
            familiarity_score=float(row["familiarity_score"]),
            visit_count=int(row["visit_count"]),
            fog_state=row["fog_state"],
            indoor_space_id=row["indoor_space_id"],
            backdrop_key=row["backdrop_key"],
            backdrop_url=row["backdrop_url"],
            visual_brief=row["visual_brief"],
            summary=row["summary"],
            tags=_loads(row["tags_json"], []),
        )

    # ----------------------------------------------------------- Transit Edges
    def upsert_edge(self, edge: TransitEdge) -> TransitEdge:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO transit_edges (
                    edge_id, world_id, from_place_id, to_place_id, mode,
                    label, duration_min, distance_km, waypoints_json, bidirectional, origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id, edge_id) DO UPDATE SET
                    from_place_id=excluded.from_place_id,
                    to_place_id=excluded.to_place_id,
                    mode=excluded.mode,
                    label=excluded.label,
                    duration_min=excluded.duration_min,
                    distance_km=excluded.distance_km,
                    waypoints_json=excluded.waypoints_json,
                    bidirectional=excluded.bidirectional,
                    origin=excluded.origin
                """,
                (
                    edge.edge_id,
                    edge.world_id,
                    edge.from_place_id,
                    edge.to_place_id,
                    edge.mode,
                    edge.label,
                    float(edge.duration_min),
                    float(edge.distance_km),
                    json.dumps(edge.waypoints, ensure_ascii=False),
                    1 if edge.bidirectional else 0,
                    edge.origin,
                ),
            )
        return edge

    def delete_edge(self, world_id: str, edge_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM transit_edges WHERE world_id=? AND edge_id=?",
                (world_id, edge_id),
            )

    def list_edges(self, world_id: str) -> list[TransitEdge]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM transit_edges WHERE world_id=?",
                (world_id,),
            ).fetchall()
        return [
            TransitEdge(
                edge_id=r["edge_id"],
                world_id=r["world_id"],
                from_place_id=r["from_place_id"],
                to_place_id=r["to_place_id"],
                mode=r["mode"],
                label=r["label"],
                duration_min=float(r["duration_min"]),
                distance_km=float(r["distance_km"]),
                waypoints=_loads(r["waypoints_json"], []),
                bidirectional=bool(r["bidirectional"]),
                origin=r["origin"],
            )
            for r in rows
        ]

    def find_edge(self, world_id: str, from_id: str, to_id: str, mode: str | None = None) -> TransitEdge | None:
        edges = self.list_edges(world_id)
        exact_match = None
        fallback_match = None
        for edge in edges:
            forward = edge.from_place_id == from_id and edge.to_place_id == to_id
            reverse = edge.bidirectional and edge.from_place_id == to_id and edge.to_place_id == from_id
            if not (forward or reverse):
                continue
            if mode and edge.mode == mode:
                exact_match = edge
                break
            if fallback_match is None:
                fallback_match = edge
        return exact_match or fallback_match

    # ------------------------------------------ Legacy Town Table Compatibility
    def upsert_town_layout(self, layout: Any) -> Any:
        """Persist a legacy town layout mapping or object (preserves SQLite schema compatibility)."""
        now = utc_now_iso()
        is_map = isinstance(layout, dict)
        world_id = str(layout.get("world_id") if is_map else getattr(layout, "world_id", ""))
        town_rev = max(1, int((layout.get("town_rev") if is_map else getattr(layout, "town_rev", 1)) or 1))
        grid_size = int((layout.get("grid_size") if is_map else getattr(layout, "grid_size", 16)) or 16)
        style_theme = str((layout.get("style_theme") if is_map else getattr(layout, "style_theme", "classic")) or "classic")
        render_mode = str((layout.get("render_mode") if is_map else getattr(layout, "render_mode", "2d")) or "2d")
        tiles = (layout.get("tiles") if is_map else getattr(layout, "tiles", {})) or {}
        created_at = str((layout.get("created_at") if is_map else getattr(layout, "created_at", "")) or now)
        if is_map:
            layout["updated_at"] = now
        else:
            setattr(layout, "updated_at", now)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO town_layouts (
                    world_id, town_rev, grid_size, style_theme, render_mode,
                    tiles_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id) DO UPDATE SET
                    town_rev=excluded.town_rev,
                    grid_size=excluded.grid_size,
                    style_theme=excluded.style_theme,
                    render_mode=excluded.render_mode,
                    tiles_json=excluded.tiles_json,
                    updated_at=excluded.updated_at
                """,
                (
                    world_id,
                    town_rev,
                    grid_size,
                    style_theme,
                    render_mode,
                    json.dumps(tiles, ensure_ascii=False, separators=(",", ":")),
                    created_at,
                    now,
                ),
            )
        return layout

    def get_town_layout(self, world_id: str) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        if not wid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM town_layouts WHERE world_id=?", (wid,)).fetchone()
        if row is None:
            return None
        return {
            "world_id": row["world_id"],
            "town_rev": int(row["town_rev"]),
            "grid_size": int(row["grid_size"]),
            "style_theme": row["style_theme"],
            "render_mode": row["render_mode"],
            "tiles": _loads(row["tiles_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_town_revision(
        self,
        *,
        world_id: str,
        town_rev: int,
        snapshot: dict[str, Any],
        actor: str = "user",
        summary: str = "",
        narration: str = "",
        max_keep: int = 20,
    ) -> dict[str, Any]:
        """Persist a bounded town undo snapshot (auto-pruned to last ``max_keep``)."""
        wid = str(world_id or "").strip()
        now = utc_now_iso()
        snap_json = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO town_revisions (
                    world_id, town_rev, actor, summary, narration, snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    int(town_rev),
                    str(actor or "user")[:16],
                    str(summary or "")[:180],
                    str(narration or "")[:240],
                    snap_json,
                    now,
                ),
            )
            rev_id = int(cur.lastrowid or 0)
            keep = max(2, min(50, int(max_keep)))
            self._conn.execute(
                """
                DELETE FROM town_revisions
                WHERE world_id=? AND rev_id NOT IN (
                    SELECT rev_id FROM town_revisions
                    WHERE world_id=?
                    ORDER BY town_rev DESC, rev_id DESC
                    LIMIT ?
                )
                """,
                (wid, wid, keep),
            )
        return {
            "rev_id": rev_id,
            "world_id": wid,
            "town_rev": int(town_rev),
            "actor": str(actor or "user")[:16],
            "summary": str(summary or "")[:180],
            "narration": str(narration or "")[:240],
            "created_at": now,
        }

    def list_town_revisions(
        self,
        world_id: str,
        *,
        limit: int = 20,
        include_snapshot: bool = False,
    ) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        lim = max(1, min(50, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM town_revisions
                WHERE world_id=?
                ORDER BY town_rev DESC, rev_id DESC
                LIMIT ?
                """,
                (wid, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item: dict[str, Any] = {
                "rev_id": int(r["rev_id"]),
                "world_id": r["world_id"],
                "town_rev": int(r["town_rev"]),
                "actor": r["actor"],
                "summary": r["summary"],
                "narration": r["narration"],
                "created_at": r["created_at"],
            }
            if include_snapshot:
                item["snapshot"] = _loads(r["snapshot_json"], {})
            out.append(item)
        return out

    def get_town_revision(self, world_id: str, town_rev: int) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM town_revisions
                WHERE world_id=? AND town_rev=?
                ORDER BY rev_id DESC
                LIMIT 1
                """,
                (wid, int(town_rev)),
            ).fetchone()
        if row is None:
            return None
        return {
            "rev_id": int(row["rev_id"]),
            "world_id": row["world_id"],
            "town_rev": int(row["town_rev"]),
            "actor": row["actor"],
            "summary": row["summary"],
            "narration": row["narration"],
            "snapshot": _loads(row["snapshot_json"], {}),
            "created_at": row["created_at"],
        }

    # ---------------------------------------------- v3.3.0 World Snapshots
    @staticmethod
    def _snapshot_summary(bundle_json: str, presence_json: str) -> dict[str, Any]:
        bundle, position = _loads(bundle_json, {}), _loads(presence_json, {})
        if not isinstance(bundle, dict) or not isinstance(position, dict):
            return {"damaged": True}
        world, places, spaces = (bundle.get(key) for key in ("world", "places", "indoor_spaces"))
        if (
            not isinstance(world, dict)
            or not isinstance(places, list)
            or not isinstance(spaces, list)
            or any(not isinstance(p, dict) for p in places)
            or any(not isinstance(s, dict) or not isinstance(s.get("rooms"), list) for s in spaces)
        ):
            return {"damaged": True}
        current = position.get("current_place_id", "")
        return {
            "world_name": world.get("name", ""),
            "world_mode": world.get("mode", "real"),
            "place_count": len(places),
            "indoor_space_count": len(spaces),
            "room_count": sum(len(s["rooms"]) for s in spaces),
            "current_place_id": current,
            "current_place_name": next((p.get("name", "") for p in places if p.get("place_id") == current), ""),
            "damaged": False,
        }

    def insert_world_snapshot(
        self,
        *,
        snapshot_id: str,
        role_id: str,
        world_id: str,
        slot_kind: str,
        name: str,
        note: str,
        bundle_json: str,
        presence_json: str,
        ui_theme: str,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        ts = float(created_at if created_at is not None else time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO world_snapshots (
                    snapshot_id, role_id, world_id, slot_kind, name, note,
                    bundle_json, presence_json, ui_theme, created_at, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(snapshot_id),
                    str(role_id),
                    str(world_id),
                    str(slot_kind or "manual")[:40],
                    str(name or "")[:120],
                    str(note or "")[:400],
                    str(bundle_json),
                    str(presence_json or "{}"),
                    str(ui_theme or "muji_paper")[:48],
                    ts,
                    json.dumps(self._snapshot_summary(bundle_json, presence_json), ensure_ascii=False),
                ),
            )
        return {
            "snapshot_id": str(snapshot_id),
            "role_id": str(role_id),
            "world_id": str(world_id),
            "slot_kind": str(slot_kind or "manual")[:40],
            "name": str(name or "")[:120],
            "note": str(note or "")[:400],
            "ui_theme": str(ui_theme or "muji_paper")[:48],
            "created_at": ts,
        }

    def snapshot_page(
        self,
        role_id: str | None = None,
        *,
        slot_kind: str | None = None,
        limit: int = 60,
        cursor: str = "",
        include_payload: bool = False,
    ) -> tuple[list[dict[str, Any]], int, str]:
        limit = max(1, min(120, int(limit)))
        clauses, params = [], []
        if role_id:
            clauses.append("role_id=?")
            params.append(str(role_id))
        if slot_kind == "auto":
            clauses.append("slot_kind LIKE 'auto_pre_%'")
        elif slot_kind:
            clauses.append("slot_kind=?")
            params.append(slot_kind)
        where = " AND ".join(clauses) or "1"
        fields = "snapshot_id,role_id,world_id,slot_kind,name,note,ui_theme,created_at,summary_json"
        if include_payload:
            fields += ",bundle_json,presence_json"
        else:
            fields += ",CASE WHEN summary_json IS NULL THEN bundle_json END AS bundle_json"
            fields += ",CASE WHEN summary_json IS NULL THEN presence_json END AS presence_json"
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM world_snapshots WHERE {where}", params).fetchone()[0]
            if cursor:
                anchor = self._conn.execute(
                    f"SELECT created_at FROM world_snapshots WHERE {where} AND snapshot_id=?",
                    (*params, cursor),
                ).fetchone()
                if not anchor:
                    raise ValueError("存档列表已变更，请重新加载。")
                where += " AND (created_at,snapshot_id)<(?,?)"
                params.extend((anchor[0], cursor))
            rows = self._conn.execute(
                f"SELECT {fields} FROM world_snapshots WHERE {where} ORDER BY created_at DESC,snapshot_id DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        out = []
        for row in rows[:limit]:
            item = dict(row)
            summary = item.pop("summary_json")
            info = (
                self._snapshot_summary(item["bundle_json"], item["presence_json"])
                if summary is None
                else _loads(summary, None)
            )
            if not include_payload:
                item.pop("bundle_json")
                item.pop("presence_json")
            item.update(info if isinstance(info, dict) else {"damaged": True})
            out.append(item)
        return out, int(total), out[-1]["snapshot_id"] if len(rows) > limit else ""

    def list_world_snapshots(
        self,
        role_id: str | None = None,
        *,
        slot_kind: str | None = None,
        limit: int = 60,
        include_payload: bool = False,
    ) -> list[dict[str, Any]]:
        return self.snapshot_page(role_id, slot_kind=slot_kind, limit=limit, include_payload=include_payload)[0]

    def get_world_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        sid = str(snapshot_id or "").strip()
        if not sid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM world_snapshots WHERE snapshot_id=?",
                (sid,),
            ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "role_id": row["role_id"],
            "world_id": row["world_id"],
            "slot_kind": row["slot_kind"],
            "name": row["name"],
            "note": row["note"],
            "bundle_json": row["bundle_json"],
            "presence_json": row["presence_json"],
            "ui_theme": row["ui_theme"],
            "created_at": float(row["created_at"]),
        }

    def delete_world_snapshot(self, snapshot_id: str) -> bool:
        sid = str(snapshot_id or "").strip()
        if not sid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM world_snapshots WHERE snapshot_id=?",
                (sid,),
            )
            return cur.rowcount > 0

    def prune_auto_world_snapshots(self, role_id: str, *, keep: int = 20) -> int:
        rid = str(role_id or "").strip()
        cap = max(1, min(100, int(keep)))
        with self._lock:
            cur = self._conn.execute(
                """
                DELETE FROM world_snapshots
                WHERE role_id=? AND slot_kind LIKE 'auto_pre_%'
                  AND snapshot_id NOT IN (
                      SELECT snapshot_id FROM world_snapshots
                      WHERE role_id=? AND slot_kind LIKE 'auto_pre_%'
                      ORDER BY created_at DESC
                      LIMIT ?
                  )
                """,
                (rid, rid, cap),
            )
            return int(cur.rowcount or 0)

    def clear_world_topology(self, world_id: str) -> None:
        """Remove places, indoor_spaces, and transit_edges for ``world_id`` prior to exact snapshot restore."""
        wid = str(world_id or "").strip()
        if not wid:
            return
        with self.transaction():
            self._conn.execute("DELETE FROM places WHERE world_id=?", (wid,))
            self._conn.execute("DELETE FROM indoor_spaces WHERE world_id=?", (wid,))
            self._conn.execute("DELETE FROM transit_edges WHERE world_id=?", (wid,))
            with self._wishlist_index_lock:
                self._known_worlds_wishlist_index.add(wid)
                self._wishlist_place_ids_by_world.pop(wid, None)
