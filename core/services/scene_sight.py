"""Scene sub-helper: RAM vision snapshots, spatial JPEG renders, look-around & check-world sight skills.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from .. import diagnostics
from ..coord_transform import haversine_km
from ..fog_of_war import is_place_discovered, resolve_discovered_place_ids, visible_by_distance
from ..indoor_3d_schema import (
    normalize_lighting,
    normalize_palette,
    normalize_render_mode,
    normalize_surface_materials,
)
from ..spatial_renderer import (
    render_map_snapshot_jpeg,
    render_room_snapshot_jpeg,
)
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped


class SceneSightMixin(MapServiceBase):
    """Scene sub-helper: RAM vision snapshots, spatial JPEG renders, look-around & check-world sight skills."""

    def put_vision_snapshot(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Store a live WebGL2 / MapLibre / First-Person / Town canvas JPEG frame in RAM-only TTL cache (never disk)."""
        if self._normalize_scope(payload) != "private":
            raise ValueError("实时画面仅限本人的私人窗口。")
        rid, world, presence, place = self.resolve_active_context(
            payload.get("role_id"), payload.get("world_id"), auto_advance_commute=False,
        )
        if payload.get("place_id") and payload["place_id"] != place.place_id:
            raise ValueError("画面地点已变更，请重新截取。")
        room = str(payload.get("room_id") or presence.room_id or "")
        space = self._resolve_indoor_for_place(world.world_id, place)
        if payload.get("room_id") and (not space or not space.find_room(room)):
            raise ValueError("画面房间已变更。")
        revision = space.layout_rev if space else 0
        if payload.get("layout_rev") is not None and int(payload["layout_rev"]) != revision:
            raise ValueError("布局已变更，请重新截取。")
        return self.vision_cache.put(
            role_id=rid,
            world_id=world.world_id,
            target=str(payload.get("target") or "room"),
            kind=str(payload.get("kind") or ""),
            raw_bytes=payload.get("raw_bytes") if isinstance(payload.get("raw_bytes"), (bytes, bytearray)) else None,
            base64_str=str(payload.get("base64") or payload.get("image_base64") or ""),
            data_url=str(payload.get("data_url") or ""),
            room_id=room, place_id=place.place_id,
            owner_id=current_scope()[0], layout_rev=revision, world_revision=self.storage.write_revision,
            source=str(payload.get("source") or "live_webgl"),
            ttl_seconds=float(payload["ttl_seconds"]) if payload.get("ttl_seconds") else None,
        )

    def get_spatial_snapshot_jpeg(
        self,
        *,
        target: str = "auto",
        pov: str = "overview",
        role_id: str | None = None,
        place_id: str | None = None,
        room_id: str | None = None,
        scope: str = "private",
    ) -> tuple[bytes, str]:
        """Return (jpeg_bytes, source_tag): Tier-A live RAM canvas frame if fresh, else Tier-B <25ms PIL."""
        if scope != "private":
            raise ValueError("公开范围仅提供文字概览。")
        rid, world, presence, current = self.resolve_active_context(role_id=role_id, auto_advance_commute=False)
        place = self._resolve_place_by_id_or_name(world.world_id, place_id=place_id, fallback=current)
        space = self._resolve_indoor_for_place(world.world_id, place)
        snap = self._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind=scope)
        return self._render_sight(target, world, presence, place, space, room_id, snap)

    def _render_sight(self, target, world, presence, place, space, room_id, snap):
        resolved = target if target in ("map", "room") else (
            "room" if space and presence.state != "commuting" else "map"
        )
        current = place.place_id == presence.current_place_id
        selected_room = room_id or (presence.room_id if current else None)
        if resolved == "room" and (not space or (selected_room and not space.find_room(selected_room))):
            raise ValueError("未找到可确认的室内画面。")
        cached = self.vision_cache.get(role_id=world.role_id, world_id=world.world_id, target=resolved)
        if (cached and cached.owner_id == current_scope()[0] and cached.place_id == place.place_id
                and cached.room_id == (selected_room or "") and cached.layout_rev == (space.layout_rev if space else 0)
                and cached.world_revision == self.storage.write_revision):
            return cached.jpeg_bytes, f"tier_a:{cached.source}"
        if resolved == "map":
            places, edges, _ = self._visible_topology(world, is_group=False)
            return render_map_snapshot_jpeg(world, places, edges, presence, scope_kind="private",
                                            distance_arc=snap.distance_arc), "tier_b:pil_map"
        return render_room_snapshot_jpeg(
            space, room_id=selected_room, presence=presence if current else None,
            solar_phase=snap.solar_phase, scope_kind="private",
        ), "tier_b:pil_room"

    @role_scoped
    async def look_around(
        self,
        *,
        target: str = "auto",
        include_image: bool = True,
        pov: str = "overview",
        place_id: str = "",
        room_id: str = "",
        role_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Give the Bot complete human-like dual-channel spatial sight (structured JSON + JPEG)."""
        eff_scope = "group" if str(scope or "").strip().lower() == "group" else "private"
        is_group = eff_scope == "group"
        tgt_norm = str(target or "auto").strip().lower()
        if tgt_norm not in ("auto", "room", "map", "both"):
            tgt_norm = "map"
        pov_norm = "overview"
        def resolve():
            with self.storage._lock:
                rid, world, presence, current = self.resolve_active_context(role_id=role_id, auto_advance_commute=False)
                place = self._resolve_place_by_id_or_name(world.world_id, place_id=place_id, fallback=current)
                if is_group and place.kind == "wishlist":
                    raise ValueError("该地点不在公开范围。")
                places, edges, _ = self._visible_topology(world, is_group=is_group)
                if (world.world_familiarity=="fog_explore" and place.place_id != current.place_id
                        and not is_place_discovered(place, world_familiarity="fog_explore",
                                                    discovered_place_ids=world.discovered_place_ids)):
                    raise ValueError("该地点尚未探索。")
                space = self._resolve_indoor_for_place(world.world_id, place)
                if room_id and (space is None or not space.find_room(room_id)):
                    raise ValueError("所选房间与地点不匹配。")
                pending_proposals_count = (
                    len(self.storage.list_indoor_proposals(space_id=space.space_id, status="pending"))
                    if (space is not None and not is_group)
                    else 0
                )
                pins = self.storage.list_photo_pins(world.world_id, role_id=rid, include_private=not is_group, limit=6)
                memories = self.storage.list_place_memories(
                    world.world_id,
                    place_id=place.place_id,
                    include_private=not is_group,
                    limit=6,
                    role_id=rid,
                )
                return rid, world, presence, place, places, edges, space, pending_proposals_count, pins, memories

        (
            rid,
            world,
            presence,
            target_place,
            all_places,
            edges,
            space,
            pending_proposals_count,
            pins,
            memories,
        ) = await asyncio.to_thread(resolve)
        snap = await self._build_snapshot_async(
            world=world, presence=presence, place=target_place, scope_kind=eff_scope, observe_only=True,
        )
        discovered_ids = resolve_discovered_place_ids(
            all_places, existing_ids=world.discovered_place_ids, current_place_id=target_place.place_id,
        )
        selected_room = room_id or (presence.room_id if target_place.place_id == presence.current_place_id else None)
        active_room = None
        if space and not is_group:
            active_room = space.find_room(selected_room) if selected_room else (space.rooms[0] if space.rooms else None)

        room_payload: dict[str, Any] | None = None
        if space is not None and active_room is not None:
            room_payload = {
                "space_id": space.space_id,
                "space_name": space.name,
                "render_mode": normalize_render_mode(space.render_mode),
                "layout_rev": max(1, int(space.layout_rev or 1)),
                "house_style": space.house_style,
                "palette": normalize_palette(space.palette, house_style=space.house_style),
                "lighting": normalize_lighting(active_room.lighting or space.lighting),
                "wall_materials": normalize_surface_materials(getattr(space, "wall_materials", None)),
                "floor_materials": normalize_surface_materials(getattr(space, "floor_materials", None)),
                "room_id": active_room.room_id,
                "room_name": active_room.name,
                "floor_id": active_room.floor_id,
                "flooring": active_room.flooring,
                "room_bounds": [active_room.x, active_room.y, active_room.w, active_room.h],
                "furniture": [
                    {
                        "item_id": str(it.get("item_id") or ""),
                        "type": str(it.get("type") or ""),
                        "label": str(it.get("label") or ""),
                        "x": it.get("x"),
                        "y": it.get("y"),
                        "rotation": it.get("rotation", 0),
                        "placed_by": str(it.get("placed_by") or "user"),
                    }
                    for it in active_room.furniture
                    if isinstance(it, Mapping)
                ],
                "all_rooms": [{"room_id": r.room_id, "name": r.name, "floor_id": r.floor_id} for r in space.rooms],
                "pending_proposals": pending_proposals_count,
            }

        nearby_list = []
        for p in visible_by_distance(
            all_places, target_place, world_mode=world.mode, familiarity=world.world_familiarity,
            discovered_place_ids=discovered_ids, public=is_group,
        ):
            if p.place_id == target_place.place_id:
                continue
            dist_km = round(haversine_km(target_place.lat, target_place.lng, p.lat, p.lng), 2) if world.mode == "real" else None
            nearby_list.append(
                {
                    "place_id": p.place_id,
                    "name": p.name,
                    "kind": p.kind,
                    "city": p.city,
                    **({"distance_km": dist_km} if dist_km is not None else {}),
                }
            )
            if len(nearby_list) >= 8:
                break

        sight: dict[str, Any] = {
            "scope": eff_scope,
            "world_name": world.name,
            "world_mode": world.mode,
            "place": {
                "place_id": target_place.place_id,
                "name": target_place.name,
                "city": target_place.city,
                "kind": target_place.kind,
                "indoor_or_outdoor": target_place.indoor_or_outdoor,
                "summary": "" if is_group else target_place.summary or target_place.subtitle,
            },
            "time_and_weather": {
                "local_time": snap.local_time_label,
                "solar_phase": snap.solar_phase,
                "weather": snap.weather,
            },
            "status": snap.status,
            "activity": snap.activity,
            "transit": None if is_group else snap.transit,
            "room": room_payload,
            "recent_room_change": "" if is_group else self.get_recent_room_change(rid, world.world_id),
            "nearby_landmarks": nearby_list,
            "connected_routes_count": len(edges),
            "recent_photo_pins": [
                {"pin_id": pn.pin_id, "place_id": pn.place_id, "caption": pn.caption, "taken_at": pn.taken_at}
                for pn in pins
            ],
            "place_memories": [
                {"memory_id": m.memory_id, "title": m.title, "content": m.content[:120], "created_at": m.created_at}
                for m in memories
            ],
        }
        if not is_group:
            sight["co_present"] = bool(snap.co_present)
            if isinstance(snap.distance_arc, Mapping):
                sight["user_distance"] = {
                    "user_city": snap.distance_arc.get("user_city", ""),
                    "distance_km": snap.distance_arc.get("distance_km"),
                    "timezone_diff_hours": snap.distance_arc.get("timezone_diff_hours"),
                    "label": snap.distance_arc.get("label", ""),
                }
            if isinstance(snap.user_live_context, Mapping):
                sight["user_context"] = {
                    k: snap.user_live_context[k]
                    for k in ("city", "weather_summary", "activity_label", "motion_label")
                    if snap.user_live_context.get(k)
                }

        jpeg_bytes: bytes | None = None
        image_source = "none"
        if include_image is True and not is_group:
            try:
                jpeg_bytes, image_source = await asyncio.to_thread(
                    self._render_sight, tgt_norm, world, presence, target_place, space, selected_room, snap,
                )
            except Exception as exc:
                diagnostics.logger.debug("look_around snapshot fallback to text-only: %s", type(exc).__name__)

        sight["pov"] = pov_norm
        sight["visual_source"] = image_source
        return {"sight": sight, "jpeg_bytes": jpeg_bytes, "visual_source": image_source}

    @role_scoped
    async def check_world(
        self,
        *,
        query: str = "",
        mode: str = "nearby",
        role_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Zero-bloat read query for nearby POIs, routes/distance, weather, memories, or album."""
        eff_scope = "group" if str(scope or "").strip().lower() == "group" else "private"
        is_group = eff_scope == "group"
        eff_mode = str(mode or "nearby").strip().lower()
        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context, role_id=role_id
        )
        snap = await self._build_snapshot_async(
            world=world, presence=presence, place=current_place, scope_kind=eff_scope
        )

        if eff_mode == "weather":
            out: dict[str, Any] = {
                "mode": "weather",
                "place": current_place.name,
                "city": current_place.city,
                "local_time": snap.local_time_label,
                "solar_phase": snap.solar_phase,
                "weather": snap.weather,
            }
            if not is_group and isinstance(snap.distance_arc, Mapping):
                out["user_city"] = snap.distance_arc.get("user_city", "")
                out["timezone_diff_hours"] = snap.distance_arc.get("timezone_diff_hours")
            if not is_group and isinstance(snap.user_live_context, Mapping):
                out["user_weather"] = snap.user_live_context.get("weather_summary") or snap.user_live_context.get("weather") or ""
            return out

        if eff_mode == "route":
            def _load_route_snapshot_sync():
                with self.storage._lock:
                    return (
                        self._visible_places(world.world_id, is_group=is_group),
                        self.storage.list_edges(world.world_id),
                    )

            places, edges = await asyncio.to_thread(_load_route_snapshot_sync)
            q_low = str(query or "").strip().lower()
            dest = None
            if q_low:
                dest = next((p for p in places if p.name.lower() == q_low or p.place_id.lower() == q_low), None) or next(
                    (p for p in places if q_low in p.name.lower() or q_low in p.city.lower()), None
                )
            if dest is not None and dest.place_id != current_place.place_id:
                dist = round(haversine_km(current_place.lat, current_place.lng, dest.lat, dest.lng), 2)
                direct = next(
                    (
                        e
                        for e in edges
                        if (e.from_place_id == current_place.place_id and e.to_place_id == dest.place_id)
                        or (e.bidirectional and e.to_place_id == current_place.place_id and e.from_place_id == dest.place_id)
                    ),
                    None,
                )
                return {
                    "mode": "route",
                    "from": current_place.name,
                    "to": dest.name,
                    "distance_km": dist,
                    "transit_mode": direct.mode if direct else ("walk" if dist < 2.5 else ("transit" if dist < 45 else "flight")),
                    "eta_minutes": direct.duration_min if direct else max(5, int(round(dist * 12 if dist < 3 else (dist * 2.5 if dist < 50 else dist / 11.0 + 45)))),
                }
            if not is_group and isinstance(snap.distance_arc, Mapping):
                return {
                    "mode": "route",
                    "from": f"{current_place.city}·{current_place.name}",
                    "to": snap.distance_arc.get("user_city", "用户所在城市"),
                    "distance_km": snap.distance_arc.get("distance_km"),
                    "timezone_diff_hours": snap.distance_arc.get("timezone_diff_hours"),
                    "label": snap.distance_arc.get("label", ""),
                }
            return {
                "mode": "route",
                "from": current_place.name,
                "routes": [
                    {
                        "from_place_id": e.from_place_id,
                        "to_place_id": e.to_place_id,
                        "mode": e.mode,
                        "duration_min": e.duration_min,
                        "label": e.label,
                    }
                    for e in edges[:10]
                ],
            }

        if eff_mode == "memories":
            mems = await self.get_scene_memories(
                role_id=rid,
                world_id=world.world_id,
                place_id=current_place.place_id,
                limit=8,
                scope=eff_scope,
            )
            return {"mode": "memories", "place": current_place.name, "memories": mems.get("memories") or []}

        if eff_mode == "album":
            def _load_album_snapshot_sync():
                with self.storage._lock:
                    alb = {} if is_group else self.list_album(world_id=world.world_id, role_id=rid, limit=8)
                    pin_rows = self.storage.list_photo_pins(world.world_id, role_id=rid, include_private=not is_group, limit=8)
                    return alb, pin_rows

            album, pins = await asyncio.to_thread(_load_album_snapshot_sync)
            return {
                "mode": "album",
                "album_entries": [
                    {
                        "entry_id": e.get("entry_id"),
                        "place_name": e.get("place_name"),
                        "caption": e.get("caption"),
                        "created_at": e.get("created_at"),
                    }
                    for e in (album.get("entries") or [])
                ],
                "photo_pins": [
                    {"pin_id": pn.pin_id, "place_id": pn.place_id, "caption": pn.caption, "taken_at": pn.taken_at}
                    for pn in pins
                ],
            }

        # Default: nearby landmarks + optional query search
        places = await asyncio.to_thread(self._visible_places, world.world_id, is_group=is_group)
        discovered_ids = resolve_discovered_place_ids(
            places, existing_ids=world.discovered_place_ids, current_place_id=current_place.place_id
        )
        items = []
        q_low = str(query or "").strip().lower()
        for p in visible_by_distance(
            places, current_place, world_mode=world.mode, familiarity=world.world_familiarity,
            discovered_place_ids=discovered_ids, public=is_group,
        ):
            if q_low and q_low not in p.name.lower() and q_low not in p.city.lower() and q_low not in p.kind.lower():
                continue
            items.append(
                {
                    "place_id": p.place_id,
                    "name": p.name,
                    "city": p.city,
                    "kind": p.kind,
                    "distance_km": round(haversine_km(current_place.lat, current_place.lng, p.lat, p.lng), 2),
                    "summary": (p.summary or p.subtitle)[:60],
                }
            )
        return {"mode": "nearby", "current_place": current_place.name, "landmarks": items[:10]}
