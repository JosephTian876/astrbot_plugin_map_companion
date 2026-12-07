"""Scene sub-helper: RAM vision snapshots, spatial JPEG renders, look-around & check-world sight skills.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import logging

from collections.abc import Mapping
from typing import Any

from ..coord_transform import haversine_km
from ..fog_of_war import is_place_discovered, resolve_discovered_place_ids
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
from ..world_models import IndoorSpace, RoomSpec
from .base import MapServiceBase
from .role_scope import role_scoped

logger = logging.getLogger(__name__)


class SceneSightMixin(MapServiceBase):
    """Scene sub-helper: RAM vision snapshots, spatial JPEG renders, look-around & check-world sight skills."""

    def put_vision_snapshot(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Store a live WebGL2 / MapLibre / First-Person / Town canvas JPEG frame in RAM-only TTL cache (never disk)."""
        rid, world, _, place = self.resolve_active_context(payload.get("role_id"), payload.get("world_id"))
        return self.vision_cache.put(
            role_id=rid,
            world_id=world.world_id,
            target=str(payload.get("target") or "room"),
            kind=str(payload.get("kind") or ""),
            raw_bytes=payload.get("raw_bytes") if isinstance(payload.get("raw_bytes"), (bytes, bytearray)) else None,
            base64_str=str(payload.get("base64") or payload.get("image_base64") or ""),
            data_url=str(payload.get("data_url") or ""),
            room_id=str(payload.get("room_id") or ""),
            place_id=str(payload.get("place_id") or place.place_id),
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
        rid, world, presence, current_place = self.resolve_active_context(role_id=role_id)
        tgt = str(target or "auto").strip().lower()
        resolved_tgt = tgt
        if tgt == "auto":
            resolved_tgt = (
                "map"
                if presence.state == "commuting" or current_place.indoor_or_outdoor != "indoor"
                else "room"
            )
        elif tgt == "both":
            resolved_tgt = "room" if current_place.indoor_or_outdoor == "indoor" else "map"
        elif tgt not in ("room", "map"):
            resolved_tgt = "map"

        # Tier A: fresh live MapLibre / canvas frame from RAM cache (when no custom place override)
        if not place_id:
            cached = self.vision_cache.get(role_id=rid, world_id=world.world_id, target=resolved_tgt)
            if cached is not None:
                return cached.jpeg_bytes, f"tier_a:{cached.source}"

        # Tier B: pure-Python Pillow renderer (<25ms)
        if resolved_tgt == "map":
            places = self.storage.list_places(world.world_id)
            edges = self.storage.list_edges(world.world_id)
            snap = self._build_snapshot_sync(world=world, presence=presence, place=current_place, scope_kind=scope)
            jpeg = render_map_snapshot_jpeg(
                world,
                places,
                edges,
                presence,
                scope_kind=scope,
                distance_arc=snap.distance_arc,
            )
            return jpeg, "tier_b:pil_map"

        space, target_place = self._resolve_target_indoor_space(
            world_id=world.world_id,
            role_id=rid,
            current_place=current_place,
            place_id=place_id,
        )
        snap = self._build_snapshot_sync(world=world, presence=presence, place=target_place, scope_kind=scope)
        jpeg = render_room_snapshot_jpeg(
            space,
            room_id=room_id or presence.room_id,
            presence=presence,
            solar_phase=snap.solar_phase,
            scope_kind=scope,
        )
        return jpeg, "tier_b:pil_room"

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
        rid, world, presence, current_place = self.resolve_active_context(role_id=role_id)
        target_place = (
            self.storage.get_place(world.world_id, place_id.strip())
            if place_id and place_id.strip()
            else None
        ) or current_place
        snap = await self._build_snapshot_async(
            world=world, presence=presence, place=target_place, scope_kind=eff_scope
        )
        all_places = self.storage.list_places(world.world_id)
        edges = self.storage.list_edges(world.world_id)
        discovered_ids = resolve_discovered_place_ids(
            all_places,
            existing_ids=world.discovered_place_ids,
            current_place_id=target_place.place_id,
        )

        space: IndoorSpace | None = None
        active_room: RoomSpec | None = None
        if target_place.indoor_space_id or target_place.indoor_or_outdoor == "indoor" or room_id:
            try:
                space, _ = self._resolve_target_indoor_space(
                    world_id=world.world_id,
                    role_id=rid,
                    current_place=target_place,
                    place_id=target_place.place_id,
                )
                active_room = (
                    space.find_room(room_id.strip()) if room_id and room_id.strip() else None
                ) or (
                    space.find_room(presence.room_id) if presence.room_id else None
                ) or (space.rooms[0] if space.rooms else None)
            except Exception:
                space = None
                active_room = None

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
                "pending_proposals": len(self.storage.list_indoor_proposals(space_id=space.space_id, status="pending")),
            }

        nearby_list = []
        for p in all_places:
            if p.place_id == target_place.place_id:
                continue
            if not is_place_discovered(p, world_familiarity=world.world_familiarity, discovered_place_ids=discovered_ids):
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

        pins = self.storage.list_photo_pins(world.world_id, include_private=not is_group, limit=6)
        memories = self.storage.list_place_memories(
            world.world_id,
            place_id=target_place.place_id,
            include_private=not is_group,
            limit=6,
            role_id=rid,
        )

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
                "summary": target_place.summary or target_place.subtitle,
            },
            "time_and_weather": {
                "local_time": snap.local_time_label,
                "solar_phase": snap.solar_phase,
                "weather": snap.weather,
            },
            "status": snap.status,
            "activity": snap.activity,
            "transit": snap.transit,
            "room": room_payload,
            "recent_room_change": self.get_recent_room_change(rid, world.world_id),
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
        if include_image:
            try:
                jpeg_bytes, image_source = self.get_spatial_snapshot_jpeg(
                    target=tgt_norm,
                    pov=pov_norm,
                    role_id=rid,
                    place_id=place_id or None,
                    room_id=room_id or None,
                    scope=eff_scope,
                )
            except Exception as exc:
                logger.debug("look_around snapshot fallback to text-only: %s", exc)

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
        rid, world, presence, current_place = self.resolve_active_context(role_id=role_id)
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
            places = self.storage.list_places(world.world_id)
            q_low = str(query or "").strip().lower()
            dest = None
            if q_low:
                dest = next((p for p in places if p.name.lower() == q_low or p.place_id.lower() == q_low), None) or next(
                    (p for p in places if q_low in p.name.lower() or q_low in p.city.lower()), None
                )
            if dest is not None and dest.place_id != current_place.place_id:
                dist = round(haversine_km(current_place.lat, current_place.lng, dest.lat, dest.lng), 2)
                edges = self.storage.list_edges(world.world_id)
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
                    for e in self.storage.list_edges(world.world_id)[:10]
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
            album = self.list_album(world_id=world.world_id, limit=8)
            pins = self.storage.list_photo_pins(world.world_id, include_private=not is_group, limit=8)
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
        places = self.storage.list_places(world.world_id)
        discovered_ids = resolve_discovered_place_ids(
            places, existing_ids=world.discovered_place_ids, current_place_id=current_place.place_id
        )
        items = []
        q_low = str(query or "").strip().lower()
        for p in places:
            if not is_place_discovered(p, world_familiarity=world.world_familiarity, discovered_place_ids=discovered_ids):
                continue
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
        items.sort(key=lambda x: x["distance_km"])
        return {"mode": "nearby", "current_place": current_place.name, "landmarks": items[:10]}
