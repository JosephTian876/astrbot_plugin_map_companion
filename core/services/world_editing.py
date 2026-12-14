"""World editing sub-helper: anchors, backdrops, landmarks, places/edges, editor drafts & familiarity.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..coord_transform import haversine_km
from ..fog_of_war import WORLD_FAMILIARITY_LABELS, resolve_discovered_place_ids
from ..world_models import PlaceNode, RoomSpec, TransitEdge, new_id, utc_now_iso
from ..world_vision import analyze_world_map_with_vision
from .base import MapServiceBase


class WorldEditingMixin(MapServiceBase):
    """World editing sub-helper: anchors, backdrops, landmarks, places/edges, editor drafts & familiarity."""

    def _resolve_place_by_id_or_name(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        place_name: str | None = None,
        fallback: PlaceNode | None = None,
    ) -> PlaceNode | None:
        pid = str(place_id or "").strip()
        if pid:
            found = self.storage.get_place(world_id, pid)
            if found is None:
                raise ValueError("目标地标已变更，请重新选择。")
            return found
        name = str(place_name or "").strip().casefold()
        if not name:
            return fallback
        places = self.storage.list_places(world_id)
        exact = [place for place in places if place.name.strip().casefold() == name]
        matches = exact or [place for place in places if name in place.name.casefold()]
        if not matches and fallback is None:
            return None
        if len(matches) != 1:
            raise ValueError("没有唯一匹配的地标，请按地点编号重新选择。")
        return matches[0]

    async def update_world_anchors(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist interactively dragged room anchors (indoor) or landmark pins (vector map)."""
        target = str(payload.get("target") or "indoor").strip().lower()
        if target not in ("indoor", "vector"):
            raise ValueError("target 仅支持 indoor 或 vector。")
        _, world, presence, current_place = self.resolve_active_context(
            payload.get("role_id"), payload.get("world_id")
        )
        raw_anchors = payload.get("anchors")
        if not isinstance(raw_anchors, (list, Mapping)) or not raw_anchors:
            raise ValueError("请提供要保存的锚点坐标列表。")

        # Normalize either list[{"id": ..., "x": ..., "y": ...}] or dict[id -> [x, y]]
        anchor_map: dict[str, tuple[float, float]] = {}
        if isinstance(raw_anchors, Mapping):
            for key, val in raw_anchors.items():
                if isinstance(val, (list, tuple)) and len(val) >= 2:
                    anchor_map[str(key)] = (
                        round(max(0.03, min(0.97, float(val[0]))), 4),
                        round(max(0.03, min(0.97, float(val[1]))), 4),
                    )
                elif isinstance(val, Mapping) and "x" in val and "y" in val:
                    anchor_map[str(key)] = (
                        round(max(0.03, min(0.97, float(val["x"]))), 4),
                        round(max(0.03, min(0.97, float(val["y"]))), 4),
                    )
        else:
            for item in raw_anchors:
                if not isinstance(item, Mapping):
                    continue
                aid = str(item.get("id") or item.get("room_id") or item.get("place_id") or "").strip()
                if not aid:
                    continue
                if isinstance(item.get("anchor"), (list, tuple)) and len(item["anchor"]) >= 2:
                    ax, ay = float(item["anchor"][0]), float(item["anchor"][1])
                else:
                    ax = float(item.get("x", item.get("canvas_x", 0.5)))
                    ay = float(item.get("y", item.get("canvas_y", 0.5)))
                anchor_map[aid] = (
                    round(max(0.03, min(0.97, ax)), 4),
                    round(max(0.03, min(0.97, ay)), 4),
                )

        if target == "indoor":
            space_id = str(payload.get("space_id") or current_place.indoor_space_id or "").strip()
            space = self.storage.require_indoor_space(space_id, world.world_id) if space_id else None
            if space is None:
                spaces = self.storage.list_indoor_spaces(world.world_id)
                space = spaces[0] if spaces else None
            if space is None:
                raise ValueError("当前世界尚未配置室内空间，无法校准房间锚点。")
            vb_parts = str(space.viewbox or "0 0 640 440").strip().split()
            vb_w = float(vb_parts[2]) if len(vb_parts) >= 4 else 640.0
            vb_h = float(vb_parts[3]) if len(vb_parts) >= 4 else 440.0
            updated_rooms: list[RoomSpec] = []
            changed_count = 0
            for room in space.rooms:
                if room.room_id in anchor_map:
                    ax, ay = anchor_map[room.room_id]
                    ra_x = round(ax * vb_w, 2)
                    ra_y = round(ay * vb_h, 2)
                    updated_rooms.append(
                        replace(
                            room,
                            anchor=[ax, ay],
                            role_anchor={"x": ra_x, "y": ra_y},
                        )
                    )
                    changed_count += 1
                else:
                    updated_rooms.append(room)
            updated_space = replace(space, rooms=updated_rooms)
            self.storage.upsert_indoor_space(updated_space)
            all_spaces = self.storage.list_indoor_spaces(world.world_id)
            snap = await self._build_snapshot_async(world=world, presence=presence, place=current_place)
            self._schedule_broadcast(
                "scene_update",
                {"scene_snapshot": snap.to_dict(), "indoor_space": updated_space.to_dict()},
            )
            return {
                "target": "indoor",
                "updated_count": changed_count,
                "indoor_space": updated_space.to_dict(),
                "indoor_spaces": [s.to_dict() for s in all_spaces],
            }

        # target == "vector"
        places = self.storage.list_places(world.world_id)
        updated_places: list[PlaceNode] = []
        changed_count = 0
        vector_anchors: dict[str, list[float]] = dict(
            world.vector_map.get("anchors") if isinstance(world.vector_map.get("anchors"), Mapping) else {}
        )
        for place in places:
            if place.place_id in anchor_map:
                cx, cy = anchor_map[place.place_id]
                p_new = replace(place, canvas_x=cx, canvas_y=cy)
                self.storage.upsert_place(p_new)
                updated_places.append(p_new)
                vector_anchors[place.place_id] = [cx, cy]
                changed_count += 1
            else:
                updated_places.append(place)
        vec_map = dict(world.vector_map or {})
        vec_map["anchors"] = vector_anchors
        updated_world = replace(world, vector_map=vec_map)
        self.storage.upsert_world(updated_world)
        snap = await self._build_snapshot_async(world=updated_world, presence=presence, place=current_place)
        self._schedule_broadcast(
            "scene_update",
            {"scene_snapshot": snap.to_dict(), "world": updated_world.to_dict()},
        )
        return {
            "target": "vector",
            "updated_count": changed_count,
            "world": updated_world.to_dict(),
            "places": [p.to_dict() for p in updated_places],
        }

    def update_backdrop_state(
        self,
        *,
        target: str,
        backdrop_mode: str | None = None,
        backdrop_image_url: str | None = None,
        backdrop_cache_key: str | None = None,
        ai_backdrop_url: str | None = None,
        ai_backdrop_key: str | None = None,
        custom_backdrop_url: str | None = None,
        custom_backdrop_key: str | None = None,
        space_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Update backdrop mode / URL / cache key on an IndoorSpace or World.vector_map."""
        tgt = (target or "indoor").strip().lower()
        if tgt not in ("indoor", "vector"):
            raise ValueError("target 仅支持 indoor 或 vector。")
        mode_val = None
        if backdrop_mode is not None:
            m = str(backdrop_mode).strip().lower()
            if m not in ("vector", "ai_art", "custom_image"):
                raise ValueError("底图模式仅支持 vector、ai_art 或 custom_image。")
            mode_val = m

        _, world, _, current_place = self.resolve_active_context(world_id=world_id)

        if tgt == "indoor":
            sid = (space_id or current_place.indoor_space_id or "").strip()
            space = self.storage.require_indoor_space(sid, world.world_id) if sid else None
            if space is None:
                spaces = self.storage.list_indoor_spaces(world.world_id)
                space = spaces[0] if spaces else None
            if space is None:
                raise ValueError("当前世界尚未配置室内空间。")

            next_ai_url = ai_backdrop_url if ai_backdrop_url is not None else space.ai_backdrop_url
            next_ai_key = ai_backdrop_key if ai_backdrop_key is not None else space.ai_backdrop_key
            next_custom_url = custom_backdrop_url if custom_backdrop_url is not None else space.custom_backdrop_url
            next_custom_key = custom_backdrop_key if custom_backdrop_key is not None else space.custom_backdrop_key
            next_mode = mode_val or space.backdrop_mode

            if backdrop_image_url is not None:
                next_img_url = backdrop_image_url
            elif next_mode == "ai_art":
                next_img_url = next_ai_url
            elif next_mode == "custom_image":
                next_img_url = next_custom_url
            else:
                next_img_url = ""

            if backdrop_cache_key is not None:
                next_key = backdrop_cache_key
            elif next_mode == "ai_art":
                next_key = next_ai_key
            elif next_mode == "custom_image":
                next_key = next_custom_key
            else:
                next_key = ""

            updated = replace(
                space,
                backdrop_mode=next_mode,
                backdrop_image_url=next_img_url,
                backdrop_cache_key=next_key,
                ai_backdrop_url=next_ai_url,
                ai_backdrop_key=next_ai_key,
                custom_backdrop_url=next_custom_url,
                custom_backdrop_key=next_custom_key,
            )
            self.storage.upsert_indoor_space(updated)
            all_spaces = self.storage.list_indoor_spaces(world.world_id)
            self._schedule_broadcast("backdrop_update", {"target": "indoor", "indoor_space": updated.to_dict()})
            return {
                "target": "indoor",
                "backdrop_mode": next_mode,
                "indoor_space": updated.to_dict(),
                "indoor_spaces": [s.to_dict() for s in all_spaces],
            }

        vec_map = dict(world.vector_map or {})
        next_ai_url = ai_backdrop_url if ai_backdrop_url is not None else str(vec_map.get("ai_backdrop_url") or "")
        next_ai_key = ai_backdrop_key if ai_backdrop_key is not None else str(vec_map.get("ai_backdrop_key") or "")
        next_custom_url = (
            custom_backdrop_url if custom_backdrop_url is not None else str(vec_map.get("custom_backdrop_url") or "")
        )
        next_custom_key = (
            custom_backdrop_key if custom_backdrop_key is not None else str(vec_map.get("custom_backdrop_key") or "")
        )
        next_mode = mode_val or str(vec_map.get("backdrop_mode") or "vector")

        if backdrop_image_url is not None:
            next_img_url = backdrop_image_url
        elif next_mode == "ai_art":
            next_img_url = next_ai_url
        elif next_mode == "custom_image":
            next_img_url = next_custom_url
        else:
            next_img_url = ""

        if backdrop_cache_key is not None:
            next_key = backdrop_cache_key
        elif next_mode == "ai_art":
            next_key = next_ai_key
        elif next_mode == "custom_image":
            next_key = next_custom_key
        else:
            next_key = ""

        vec_map.update(
            {
                "backdrop_mode": next_mode,
                "backdrop_image_url": next_img_url,
                "backdrop_cache_key": next_key,
                "ai_backdrop_url": next_ai_url,
                "ai_backdrop_key": next_ai_key,
                "custom_backdrop_url": next_custom_url,
                "custom_backdrop_key": next_custom_key,
            }
        )
        updated_world = replace(world, vector_map=vec_map)
        self.storage.upsert_world(updated_world)
        self._schedule_broadcast("backdrop_update", {"target": "vector", "world": updated_world.to_dict()})
        return {
            "target": "vector",
            "backdrop_mode": next_mode,
            "world": updated_world.to_dict(),
            "vector_map": vec_map,
        }

    async def add_landmark(
        self,
        *,
        name: str,
        city: str = "",
        lat: float = 0.0,
        lng: float = 0.0,
        category: str = "landmark",
        description: str = "",
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Add a new landmark to the active world with smart canvas placement & transit edge."""
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("地标名称不能为空。")
        _, world, presence, current_place = self.resolve_active_context(world_id=world_id)
        existing_places = self.storage.list_places(world.world_id)

        eff_city = (city or "").strip() or current_place.city or (
            (world.default_city or {}).get("name") if isinstance(world.default_city, Mapping) else ""
        ) or world.name
        if lat or lng:
            eff_lat = float(lat)
            eff_lng = float(lng)
        elif world.mode == "real":
            eff_lat = float(current_place.lat) + 0.012
            eff_lng = float(current_place.lng) + 0.015
            try:
                hits = await self.geo_gateway.search_poi(
                    clean_name,
                    city=eff_city if eff_city not in ("你的城市", "未知", "晨光海滨城") else "",
                    lat=float(current_place.lat),
                    lng=float(current_place.lng),
                    limit=2,
                    mode="all", purpose="calibrate",
                )
                for h in hits:
                    if str(h.get("source") or "") in ("amap_direct", "amap_server_proxy", "nominatim", "photon"):
                        eff_lat = float(h["lat"])
                        eff_lng = float(h["lng"])
                        if not (city or "").strip() and h.get("city"):
                            eff_city = str(h["city"]).strip()
                        break
            except Exception:
                pass
        else:
            eff_lat = float(current_place.lat) + 0.012
            eff_lng = float(current_place.lng) + 0.015

        # Find a clean, non-overlapping canvas coordinate
        idx = len(existing_places)
        angle = (idx * 2.39996)  # golden angle spread
        cx = round(max(0.10, min(0.90, 0.50 + 0.30 * math.cos(angle))), 3)
        cy = round(max(0.14, min(0.86, 0.50 + 0.26 * math.sin(angle))), 3)

        indoor_cats = {"home", "cafe", "bookstore", "hotel", "library", "studio", "teahouse", "concert_hall", "dorm"}
        cat_clean = (category or "landmark").strip().lower()
        place = PlaceNode(
            place_id=new_id("place"),
            world_id=world.world_id,
            name=clean_name,
            city=eff_city,
            region_name=current_place.region_name,
            kind=cat_clean,
            indoor_or_outdoor="indoor" if cat_clean in indoor_cats else "outdoor",
            lat=round(eff_lat, 6),
            lng=round(eff_lng, 6),
            canvas_x=cx,
            canvas_y=cy,
            timezone=current_place.timezone or "Asia/Shanghai",
            familiarity_score=0.0,
            visit_count=0,
            fog_state="fog",
            backdrop_key=cat_clean if cat_clean in ("cafe", "park", "bookstore", "airport") else "landmark",
            summary=(description or "").strip() or f"新增地标 · {clean_name}",
        )
        self.storage.upsert_place(place)

        # Auto-connect to nearest existing place
        edge_dict = None
        if existing_places:
            nearest = min(
                existing_places,
                key=lambda p: haversine_km(p.lat, p.lng, place.lat, place.lng),
            )
            dist_km = haversine_km(nearest.lat, nearest.lng, place.lat, place.lng)
            mode = self.routing_engine.infer_mode(dist_km, world_mode=world.mode)
            dur = self.routing_engine.estimate_duration_min(dist_km, mode)
            edge = TransitEdge(
                edge_id=f"edge:{nearest.place_id}->{place.place_id}",
                world_id=world.world_id,
                from_place_id=nearest.place_id,
                to_place_id=place.place_id,
                mode=mode,
                label="",
                duration_min=dur,
                distance_km=round(dist_km, 2),
            )
            self.storage.upsert_edge(edge)
            edge_dict = edge.to_dict()

        snap = await self._build_snapshot_async(world=world, presence=presence, place=current_place)
        self._schedule_broadcast(
            "scene_update",
            {"scene_snapshot": snap.to_dict(), "place_added": place.to_dict()},
        )
        return {
            "place": place.to_dict(),
            "edge": edge_dict,
            "world_id": world.world_id,
        }

    def upsert_place(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        world_id = str(payload.get("world_id") or "").strip()
        role_id_hint = payload.get("role_id")
        _, world, _, _ = self.resolve_active_context(role_id_hint, world_id or None, auto_advance_commute=False)
        world_id = world.world_id
        place_raw = payload.get("place") if isinstance(payload.get("place"), Mapping) else payload
        if place_raw.get("world_id") and place_raw["world_id"] != world_id:
            raise ValueError("地标与目标世界不匹配。")
        pid = str(place_raw.get("place_id") or place_raw.get("id") or "").strip()
        prev = self.storage.get_place(world_id, pid) if pid else None
        merged_raw = {**prev.to_dict(), **dict(place_raw)} if prev is not None else dict(place_raw)
        place = PlaceNode.from_dict(merged_raw, default_world_id=world_id)
        if place.indoor_space_id and (prev is None or place.indoor_space_id != prev.indoor_space_id):
            self.storage.require_indoor_space(place.indoor_space_id, world_id, place.place_id)
        coords_moved = prev is not None and (
            abs(float(prev.lat) - float(place.lat)) > 1e-7
            or abs(float(prev.lng) - float(place.lng)) > 1e-7
        )
        if coords_moved and "approx_coord" in place.tags:
            place = replace(place, tags=[t for t in place.tags if t != "approx_coord"])
        self.storage.upsert_place(place)

        canvas_moved = prev is not None and (
            abs(float(prev.canvas_x) - float(place.canvas_x)) > 1e-5
            or abs(float(prev.canvas_y) - float(place.canvas_y)) > 1e-5
        )
        # Optional user_home cascade when explicitly requested on a home place edit
        if (
            coords_moved
            and bool(payload.get("sync_user_home"))
            and (place.kind == "home" or bool(place.indoor_space_id))
        ):
            self.config["user_home_lat"] = round(float(place.lat), 6)
            self.config["user_home_lng"] = round(float(place.lng), 6)
            self.storage.save_setting("user_home_lat", self.config["user_home_lat"])
            self.storage.save_setting("user_home_lng", self.config["user_home_lng"])
            if place.city:
                self.config["user_home_city"] = place.city
                self.storage.save_setting("user_home_city", place.city)
        edges = self.storage.list_edges(world_id)
        if coords_moved and edges:
            places_by_id = {p.place_id: p for p in self.storage.list_places(world_id)}
            updated_edges: list[TransitEdge] = []
            for edge in edges:
                if edge.origin in ("planned", "preset") and place.place_id in (edge.from_place_id, edge.to_place_id):
                    p_from = places_by_id.get(edge.from_place_id)
                    p_to = places_by_id.get(edge.to_place_id)
                    if p_from is not None and p_to is not None:
                        dist_km = round(haversine_km(p_from.lat, p_from.lng, p_to.lat, p_to.lng), 2)
                        dur_min = round(
                            self.routing_engine.estimate_duration_min(dist_km, edge.mode),
                            1,
                        )
                        edge = replace(
                            edge,
                            distance_km=dist_km,
                            duration_min=dur_min,
                            waypoints=[],
                        )
                        self.storage.upsert_edge(edge)
                updated_edges.append(edge)
            edges = updated_edges

        out: dict[str, Any] = {
            "place": place.to_dict(),
            "edges": [e.to_dict() for e in edges],
        }
        if coords_moved or canvas_moved or prev is None:
            try:
                _rid, world, presence, cur_place = self.resolve_active_context(role_id_hint, world_id)
                if (
                    coords_moved
                    and presence.world_id == world_id
                    and presence.current_place_id == place.place_id
                    and presence.state != "commuting"
                ):
                    presence = self.storage.upsert_presence(
                        replace(
                            presence,
                            current_lat=place.lat,
                            current_lng=place.lng,
                            updated_at=utc_now_iso(),
                        )
                    )
                    cur_place = place
                snap = self._build_snapshot_sync(
                    world=world,
                    presence=presence,
                    place=cur_place,
                    scope_kind=self._normalize_scope(payload),
                )
                all_places = [p.to_dict() for p in self.storage.list_places(world_id)]
                snap_dict = snap.to_dict()
                pres_dict = presence.to_dict()
                out["presence"] = pres_dict
                out["scene_snapshot"] = snap_dict
                out["places"] = all_places
                self._schedule_broadcast(
                    "scene_update",
                    {
                        "scene_snapshot": snap_dict,
                        "presence": pres_dict,
                        "places": all_places,
                        "edges": out["edges"],
                    },
                )
            except Exception:
                pass
        return out

    def delete_place(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        world_id = str(payload.get("world_id") or "").strip()
        role_id_hint = payload.get("role_id")
        place_id = str(payload.get("place_id") or "").strip()
        if not world_id:
            _, world, _, _ = self.resolve_active_context(role_id_hint)
            world_id = world.world_id
        if not place_id:
            raise ValueError("place_id is required")
        deleted = self.storage.delete_place(world_id, place_id)
        out: dict[str, Any] = {"deleted": bool(deleted), "place_id": place_id}
        if deleted:
            try:
                _rid, world, presence, _ = self.resolve_active_context(role_id_hint, world_id)
                remaining = self.storage.list_places(world_id)
                if presence.world_id == world_id and presence.current_place_id == place_id:
                    fallback = next(
                        (p for p in remaining if p.kind == "home" or p.indoor_space_id),
                        remaining[0] if remaining else None,
                    )
                    if fallback is not None:
                        presence = self.storage.upsert_presence(
                            replace(
                                presence,
                                current_place_id=fallback.place_id,
                                current_lat=fallback.lat,
                                current_lng=fallback.lng,
                                current_room_id=None,
                                updated_at=utc_now_iso(),
                            )
                        )
                    else:
                        presence = self.storage.upsert_presence(
                            replace(
                                presence,
                                current_place_id="",
                                current_room_id=None,
                                updated_at=utc_now_iso(),
                            )
                        )
                    out["presence"] = presence.to_dict()
                out["places"] = [p.to_dict() for p in remaining]
                out["edges"] = [e.to_dict() for e in self.storage.list_edges(world_id)]
                self._schedule_broadcast(
                    "scene_update",
                    {"places": out["places"], "edges": out["edges"], **({"presence": out["presence"]} if "presence" in out else {})},
                )
            except Exception:
                pass
        return out

    def upsert_edge(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        world_id = str(payload.get("world_id") or "").strip()
        if not world_id:
            _, world, _, _ = self.resolve_active_context(payload.get("role_id"))
            world_id = world.world_id
        from_id = str(payload.get("from_place_id") or "").strip()
        to_id = str(payload.get("to_place_id") or "").strip()
        if not from_id or not to_id:
            raise ValueError("from_place_id and to_place_id are required")
        p_from = self.storage.get_place(world_id, from_id)
        p_to = self.storage.get_place(world_id, to_id)
        dist_km = haversine_km(p_from.lat, p_from.lng, p_to.lat, p_to.lng) if (p_from and p_to) else 0.0
        mode = str(payload.get("mode") or self.routing_engine.infer_mode(dist_km))
        dur = payload.get("duration_min")
        duration_min = float(dur) if dur is not None else self.routing_engine.estimate_duration_min(dist_km, mode)
        edge = TransitEdge.from_dict(
            {
                **dict(payload),
                "world_id": world_id,
                "mode": mode,
                "origin": "manual",
                "duration_min": duration_min,
                "distance_km": round(dist_km, 2),
            },
            default_world_id=world_id,
        )
        self.storage.upsert_edge(edge)
        return {"edge": edge.to_dict()}

    async def update_world_familiarity(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Update 3-level world exploration familiarity (`all_known` / `mostly_known` / `fog_explore`)."""
        scope = self._normalize_scope(payload)
        _, world, presence, current_place = self.resolve_active_context(
            payload.get("role_id"), payload.get("world_id")
        )
        raw_mode = str(payload.get("world_familiarity") or payload.get("mode") or "mostly_known").strip().lower()
        if raw_mode not in WORLD_FAMILIARITY_LABELS:
            raise ValueError("世界熟知度无效，请选择 all_known / mostly_known / fog_explore。")

        places = self.storage.list_places(world.world_id)
        if bool(payload.get("reset_fog", False)) and raw_mode == "fog_explore":
            # Keep home & current place discovered; cloak all other places until visited!
            keep = [current_place.place_id]
            for p in places:
                if p.fog_state == "home" and p.place_id not in keep:
                    keep.append(p.place_id)
            discovered = keep
        elif raw_mode == "all_known":
            discovered = [p.place_id for p in places]
        else:
            discovered = resolve_discovered_place_ids(
                places,
                existing_ids=world.discovered_place_ids,
                current_place_id=current_place.place_id,
            )

        updated_world = replace(
            world,
            world_familiarity=raw_mode,
            discovered_place_ids=discovered,
            updated_at=utc_now_iso(),
        )
        self.storage.upsert_world(updated_world)
        self.config["world_familiarity"] = raw_mode
        self.storage.save_setting("world_familiarity", raw_mode)

        snapshot = await self._build_snapshot_async(
            world=updated_world, presence=presence, place=current_place, scope_kind=scope
        )
        self._schedule_broadcast(
            "scene_update",
            {"world": updated_world.to_dict(), "scene_snapshot": snapshot.to_dict()},
        )
        return {
            "world": updated_world.to_dict(),
            "config": self._public_config(),
            "scene_snapshot": snapshot.to_dict(),
        }

    async def analyze_world_map_vision(
        self,
        payload: Mapping[str, Any],
        *,
        image_ref: str = "",
    ) -> dict[str, Any]:
        """Run optional Vision LLM enrichment on an uploaded custom world map (Draft Preview only)."""
        _, world, _, _ = self.resolve_active_context(payload.get("role_id"), payload.get("world_id"))
        role_prof = self._connected_role_profile()
        persona_hint = str(payload.get("persona_hint") or role_prof.get("persona") or "").strip()
        user_context = str(payload.get("context") or payload.get("prompt") or "").strip()
        return await analyze_world_map_with_vision(
            image_ref=image_ref,
            world_id=world.world_id,
            world_name=str(payload.get("world_name") or world.name),
            user_context=user_context,
            persona_hint=persona_hint,
            vision_llm_callable=self._vision_llm_callable,
        )

    async def save_world_editor_draft(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Atomically persist custom/virtual world map editor draft (places, coordinates, routes, home/current)."""
        scope = self._normalize_scope(payload)
        rid, world, presence, current_place = self.resolve_active_context(
            payload.get("role_id"), payload.get("world_id")
        )
        raw_places = payload.get("places")
        if not isinstance(raw_places, list) or not raw_places:
            raise ValueError("请至少保留一个世界地标。")

        existing_places = {p.place_id: p for p in self.storage.list_places(world.world_id)}
        indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
        default_indoor_id = indoor_spaces[0].space_id if indoor_spaces else ""

        kept_ids: set[str] = set()
        vector_anchors: dict[str, list[float]] = {}
        next_places: list[PlaceNode] = []
        home_place_id = str(payload.get("home_place_id") or "").strip()
        current_target_id = str(payload.get("current_place_id") or "").strip()

        with self.storage.transaction():
            for idx, rp in enumerate(raw_places[:60], 1):
                if not isinstance(rp, Mapping):
                    continue
                pid = str(rp.get("place_id") or rp.get("id") or f"{world.world_id}:spot_{idx}_{new_id('p')[-4:]}").strip()
                name = str(rp.get("name") or f"地标 {idx}").strip()[:40]
                prev = existing_places.get(pid)
                cx = round(max(0.03, min(0.97, float(rp.get("x_pct", rp.get("canvas_x", prev.canvas_x if prev else 0.5))))), 4)
                cy = round(max(0.03, min(0.97, float(rp.get("y_pct", rp.get("canvas_y", prev.canvas_y if prev else 0.5))))), 4)
                kind = str(rp.get("kind") or (prev.kind if prev else "landmark")).strip().lower()
                is_home = bool(rp.get("is_home")) or pid == home_place_id or kind == "home"
                fog_state = str(rp.get("fog_state") or ("home" if is_home else (prev.fog_state if prev else "visited"))).strip().lower()
                if fog_state not in ("home", "visited", "heard", "hidden"):
                    fog_state = "visited"
                indoor_id = str(rp.get("indoor_space_id") or (prev.indoor_space_id if prev else "") or (default_indoor_id if is_home else ""))
                city = str(rp.get("city") or (prev.city if prev else world.default_city.get("name", ""))).strip()[:32]
                summary = str(rp.get("summary") or (prev.summary if prev else "")).strip()[:160]
                subtitle = str(rp.get("subtitle") or rp.get("weather_vibe") or (prev.subtitle if prev else "")).strip()[:64]
                node = PlaceNode(
                    place_id=pid,
                    world_id=world.world_id,
                    region_name=str(rp.get("region_name") or city or (prev.region_name if prev else "")),
                    city=city,
                    name=name,
                    subtitle=subtitle,
                    kind="home" if is_home else kind,
                    indoor_or_outdoor=str(rp.get("indoor_or_outdoor") or (prev.indoor_or_outdoor if prev else ("indoor" if is_home else "outdoor"))),
                    lat=float(rp.get("lat", prev.lat if prev else world.default_center.get("lat", 31.2304))),
                    lng=float(rp.get("lng", prev.lng if prev else world.default_center.get("lng", 121.4737))),
                    canvas_x=cx,
                    canvas_y=cy,
                    timezone=str(rp.get("timezone") or (prev.timezone if prev else "Asia/Shanghai")),
                    familiarity_score=1.0 if fog_state == "home" else (0.7 if fog_state == "visited" else 0.15),
                    visit_count=prev.visit_count if prev else (3 if fog_state in ("home", "visited") else 0),
                    fog_state=fog_state,
                    indoor_space_id=indoor_id or None,
                    backdrop_key=str(rp.get("backdrop_key") or (prev.backdrop_key if prev else "urban_terrace")),
                    visual_brief=str(rp.get("visual_brief") or (prev.visual_brief if prev else summary)),
                    summary=summary or f"{name} · 世界探索地标",
                )
                self.storage.upsert_place(node)
                next_places.append(node)
                kept_ids.add(pid)
                vector_anchors[pid] = [cx, cy]

            # Delete removed places cleanly
            for old_pid in list(existing_places.keys()):
                if old_pid not in kept_ids:
                    self.storage.delete_place(world.world_id, old_pid)

            # Replace edges atomically when routes or edges are provided
            raw_routes = payload.get("routes") if isinstance(payload.get("routes"), list) else payload.get("edges")
            if isinstance(raw_routes, list):
                for old_edge in self.storage.list_edges(world.world_id):
                    self.storage.delete_edge(world.world_id, old_edge.edge_id)
                seen_e: set[tuple[str, str]] = set()
                for r in raw_routes[:80]:
                    if not isinstance(r, Mapping):
                        continue
                    src = str(r.get("from_place_id") or r.get("from") or "").strip()
                    dst = str(r.get("to_place_id") or r.get("to") or "").strip()
                    if not src or not dst or src == dst or src not in kept_ids or dst not in kept_ids:
                        continue
                    pair = (min(src, dst), max(src, dst))
                    if pair in seen_e:
                        continue
                    seen_e.add(pair)
                    eid = str(r.get("edge_id") or f"edge:{src}->{dst}").strip()
                    mode = str(r.get("mode") or "rail").strip().lower()
                    dur = max(1.0, min(600.0, float(r.get("duration_min", r.get("duration_minutes", 25.0)))))
                    label = str(r.get("label") or "").strip()[:36] or "城际航线"
                    self.storage.upsert_edge(
                        TransitEdge(
                            edge_id=eid,
                            world_id=world.world_id,
                            from_place_id=src,
                            to_place_id=dst,
                            mode=mode,
                            label=label,
                            duration_min=round(dur, 1),
                        )
                    )

            vec_map = dict(world.vector_map or {})
            vec_map["anchors"] = vector_anchors
            next_world_name = str(payload.get("world_name") or world.name).strip()[:48] or world.name
            next_tagline = str(payload.get("tagline") or world.tagline).strip()[:80]
            updated_world = replace(
                world,
                name=next_world_name,
                tagline=next_tagline,
                vector_map=vec_map,
                discovered_place_ids=resolve_discovered_place_ids(
                    next_places,
                    existing_ids=world.discovered_place_ids,
                    current_place_id=current_target_id or presence.current_place_id,
                ),
            )
            self.storage.upsert_world(updated_world)

            next_cur_id = current_target_id if current_target_id in kept_ids else (
                presence.current_place_id if presence.current_place_id in kept_ids else next_places[0].place_id
            )
            if next_cur_id != presence.current_place_id:
                presence = self.storage.upsert_presence(
                    replace(presence, current_place_id=next_cur_id, updated_at=utc_now_iso())
                )
        cur_place_obj = next((p for p in next_places if p.place_id == next_cur_id), next_places[0])
        edges_now = self.storage.list_edges(world.world_id)
        indoor_now = self.storage.list_indoor_spaces(world.world_id)
        snapshot = await self._build_snapshot_async(
            world=updated_world, presence=presence, place=cur_place_obj, scope_kind=scope
        )
        sync_fields = self._build_virtual_sync_fields(
            world=updated_world,
            places=next_places,
            edges=edges_now,
            indoor_spaces=indoor_now,
            presence=presence,
        )
        out = {
            "world": updated_world.to_dict(),
            "places": [p.to_dict() for p in next_places],
            "edges": [e.to_dict() for e in edges_now],
            "presence": presence.to_dict(),
            "scene_snapshot": snapshot.to_dict(),
            **sync_fields,
        }
        self._schedule_broadcast("scene_update", out)
        return out
