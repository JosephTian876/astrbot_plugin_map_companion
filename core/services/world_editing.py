"""World editing sub-helper: anchors, backdrops, landmarks, places/edges, editor drafts & familiarity.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..coord_transform import haversine_km
from ..fog_of_war import WORLD_FAMILIARITY_LABELS, resolve_discovered_place_ids
from ..world_models import PlaceNode, PresenceState, TransitEdge, World, new_id, utc_now_iso
from ..world_editor import WorldEdit, backdrop_revision, edge_from_patch, primary_home, world_revision
from ..world_snapshots import capture_world_snapshot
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
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止修改地标或房间锚点。")
        target = str(payload.get("target") or "indoor").strip().lower()
        if target not in ("indoor", "vector"):
            raise ValueError("target 仅支持 indoor 或 vector。")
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
            if not anchor_map:
                raise ValueError("请指定要保存定位点的房间。")
            result = await self.update_indoor_space({
                **{key: payload[key] for key in ("world_id", "role_id", "place_id", "space_id", "scope", "base_rev")
                   if key in payload},
                "action": "save_draft",
                "rooms": [{"room_id": key, "anchor": point} for key, point in anchor_map.items()],
            })
            return {**result, "target": "indoor", "updated_count": len(anchor_map)}

        def _save_vector_anchors_sync() -> tuple[World, PresenceState, PlaceNode, list[PlaceNode], int]:
            with self.storage.transaction():
                _, world, presence, current_place = self.resolve_active_context(
                    payload.get("role_id"), payload.get("world_id")
                )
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
                return updated_world, presence, current_place, updated_places, changed_count

        updated_world, presence, current_place, updated_places, changed_count = await asyncio.to_thread(
            _save_vector_anchors_sync
        )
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
        role_id: str | None = None,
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

        _, world, _, current_place = self.resolve_active_context(role_id=role_id, world_id=world_id)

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
        def _load_landmark_context_sync() -> tuple[World, PresenceState, PlaceNode, list[PlaceNode]]:
            _, w, pres, cur = self.resolve_active_context(world_id=world_id)
            return w, pres, cur, self.storage.list_places(w.world_id)

        world, presence, current_place, existing_places = await asyncio.to_thread(_load_landmark_context_sync)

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
        edge: TransitEdge | None = None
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

        def _persist_landmark_sync() -> None:
            with self.storage.transaction():
                self.storage.upsert_place(place)
                if edge is not None:
                    self.storage.upsert_edge(edge)

        await asyncio.to_thread(_persist_landmark_sync)
        edge_dict = edge.to_dict() if edge is not None else None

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

    def _persist_world_edit(self, editor: WorldEdit, payload):
        world, active, nodes, edges, links = editor.prepare(payload)
        wid = world.world_id
        removed = editor.places.keys() - nodes.keys()
        removed_routes = editor.edges.keys() - edges.keys()
        recovery = ""
        if removed or removed_routes or links:
            recovery = capture_world_snapshot(
                self, role_id=world.role_id, world_id=wid, slot_kind="auto_pre_world_edit",
                name=f"编辑「{world.name}」前自动回档点",
            )["snapshot_id"]
        moved = set()
        for pid, node in nodes.items():
            old = editor.places.get(pid)
            if old == node:
                continue
            if old and (old.lat, old.lng) != (node.lat, node.lng):
                moved.add(pid)
            self.storage.upsert_place(node)
        for sid, pid in links.items():
            old = editor.spaces[sid]
            if old.place_id != pid:
                self.storage.rebind_indoor_space(old, pid)
        for pid in removed:
            self.storage.delete_place(wid, pid)
        for eid in removed_routes:
            self.storage.delete_edge(wid, eid)
        for eid, edge in edges.items():
            if edge.origin in ("planned", "preset") and moved.intersection((edge.from_place_id, edge.to_place_id)):
                start, end = nodes[edge.from_place_id], nodes[edge.to_place_id]
                km = round(haversine_km(start.lat, start.lng, end.lat, end.lng), 2)
                duration = self.routing_engine.estimate_duration_min(km, edge.mode)
                edge = replace(edge, distance_km=km, duration_min=round(duration, 1), waypoints=[])
                edges[eid] = edge
            if editor.edges.get(eid) != edge:
                self.storage.upsert_edge(edge)
        self.storage.upsert_world(world)
        if active != editor.presence:
            self.storage.upsert_presence(active)
        return world, active, list(nodes.values()), list(edges.values()), recovery

    def _world_edit_result(self, world, active, places, edges, recovery="", **extra):
        current = next(p for p in places if p.place_id == active.current_place_id)
        snapshot = self._build_snapshot_sync(world=world, presence=active, place=current, scope_kind="private")
        revision = world_revision(world, places, edges)
        result = {
            "world": {**world.to_dict(), "home_place_id": primary_home(world, places)},
            "role_id": world.role_id, "world_id": world.world_id, "world_revision": revision,
            "backdrop_revision": backdrop_revision(world), "rollback_snapshot_id": recovery,
            "places": [p.to_dict() for p in places], "edges": [e.to_dict() for e in edges],
            "presence": active.to_dict(), "scene_snapshot": snapshot.to_dict(),
            **self._build_virtual_sync_fields(
                world=world, places=places, edges=edges,
                indoor_spaces=self.storage.list_indoor_spaces(world.world_id), presence=active,
            ),
            **extra,
        }
        self._schedule_broadcast("scene_update", result)
        self._schedule_broadcast("world_updated", {
            "role_id": world.role_id, "world_id": world.world_id, "world_revision": revision,
        })
        return result

    def upsert_place(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        raw = payload.get("place", payload)
        if not isinstance(raw, Mapping):
            raise ValueError("地标格式无效。")
        action = str(payload.get("action") or "upsert")
        if action not in ("create", "update", "upsert"):
            raise ValueError("请选择新增或修改地标。")
        pid = str(raw.get("place_id") or raw.get("id") or "").strip() or new_id("place")
        if "sync_user_home" in payload and type(payload["sync_user_home"]) is not bool:
            raise ValueError("请明确是否同步用户居所。")
        with self.storage.transaction():
            editor = WorldEdit.open(self, payload)
            old = editor.places.get(pid)
            if action == "create" and old:
                raise ValueError("地标编号已存在，不能覆盖。")
            if action == "update" and not old:
                raise ValueError("原地标已移除，请重新选择。")
            if not old and not str(raw.get("name") or "").strip():
                raise ValueError("请填写地标名称。")
            places = [{"place_id": key} if key != pid else {**raw, "place_id": pid} for key in editor.places]
            if not old:
                places.append({**raw, "place_id": pid})
            change = {**payload, "places": places}
            if "fog_state" in raw and old and raw["fog_state"] != old.fog_state:
                change["fog_changes"] = {pid: raw["fog_state"]}
            saved = self._persist_world_edit(editor, change)
            place = next(p for p in saved[2] if p.place_id == pid)
            if payload.get("sync_user_home") and (place.kind == "home" or pid == primary_home(saved[0], saved[2])):
                fields = {"user_home_lat": round(place.lat, 6), "user_home_lng": round(place.lng, 6)}
                if place.city:
                    fields["user_home_city"] = place.city
                for key, value in fields.items():
                    self.storage.save_setting(key, value)
                self.storage.after_commit(lambda: self.config.update(fields))
        return self._world_edit_result(*saved, place=place.to_dict())

    def delete_place(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        pid = str(payload.get("place_id") or "").strip()
        if not pid:
            raise ValueError("请指定要删除的地标。")
        with self.storage.transaction():
            editor = WorldEdit.open(self, payload)
            if pid not in editor.places:
                return {"deleted": False, "place_id": pid, "world_revision": editor.revision}
            places = [{"place_id": key} for key in editor.places if key != pid]
            options = {**payload, "places": places}
            if pid == editor.presence.current_place_id and not payload.get("current_place_id") and places:
                remaining = [editor.places[x["place_id"]] for x in places]
                options["current_place_id"] = primary_home(editor.world, remaining) or remaining[0].place_id
            saved = self._persist_world_edit(editor, options)
        return self._world_edit_result(*saved, deleted=True, place_id=pid)

    def upsert_edge(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        raw = payload.get("edge", payload)
        if not isinstance(raw, Mapping):
            raise ValueError("路线格式无效。")
        with self.storage.transaction():
            editor = WorldEdit.open(self, payload)
            prior = editor.edges.get(raw.get("edge_id"))
            if payload.get("action") == "create" and prior:
                raise ValueError("路线编号已存在。")
            if payload.get("action") == "update" and not prior:
                raise ValueError("原路线已移除。")
            edge = edge_from_patch(raw, editor.world, editor.places, prior, routing=self.routing_engine)
            if payload.get("action") == "create" and edge.edge_id in editor.edges:
                raise ValueError("路线编号已存在。")
            self.storage.upsert_edge(edge)
            editor.edges[edge.edge_id] = edge
        return self._world_edit_result(
            editor.world, editor.presence, list(editor.places.values()), list(editor.edges.values()), edge=edge.to_dict(),
        )

    async def update_world_familiarity(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Update 3-level world exploration familiarity (`all_known` / `mostly_known` / `fog_explore`)."""
        mode = str(payload.get("world_familiarity") or payload.get("mode") or "").strip().lower()
        if mode not in WORLD_FAMILIARITY_LABELS:
            raise ValueError("请选择有效的世界探索模式。")
        reset = payload.get("reset_fog", False)
        keep = payload.get("keep_visited", True)
        if type(reset) is not bool or type(keep) is not bool or (reset and mode != "fog_explore"):
            raise ValueError("请明确重置范围和是否保留已访地点。")

        def _commit():
            with self.storage.transaction():
                editor = WorldEdit.open(self, payload)
                world, presence = editor.world, editor.presence
                places = list(editor.places.values())
                discovered = world.discovered_place_ids
                legacy = (world.world_familiarity == "all_known" and not world.vector_map.get("fog_revision")
                          and set(discovered) == editor.places.keys())
                if reset or legacy:
                    discovered = [
                        p.place_id for p in places
                        if p.fog_state == "home" or ((legacy or keep) and p.visit_count > 0)
                    ]
                progress = resolve_discovered_place_ids(
                    places, existing_ids=discovered, current_place_id=presence.current_place_id,
                )
                vec = dict(world.vector_map)
                if reset or legacy or not vec.get("fog_revision"):
                    vec["fog_revision"] = new_id("fog")
                updated_world = replace(
                    world, world_familiarity=mode, discovered_place_ids=progress, vector_map=vec, updated_at=utc_now_iso(),
                )
                self.storage.upsert_world(updated_world)
                rows = list(editor.edges.values())
            result = self._world_edit_result(updated_world, presence, places, rows)
            result["config"] = {**self._public_config(), "world_familiarity": mode}
            result["explored_place_ids"] = progress
            result["keep_visited"] = keep if reset else None
            if mode == "all_known":
                # Preserve the old visible-list response without storing temporary visibility as visits.
                result["world"] = {**result["world"], "discovered_place_ids": list(editor.places)}
            return result

        return await asyncio.to_thread(_commit)

    def world_edit_target(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        with self.storage.transaction():
            editor = WorldEdit.open(self, payload)
            return {
                "role_id": editor.world.role_id, "world_id": editor.world.world_id,
                "world_name": editor.world.name, "base_world_revision": editor.revision,
                "backdrop_revision": backdrop_revision(editor.world),
                "expected_current_place_id": editor.presence.current_place_id,
                "affected_spaces": [
                    {"space_id": sp.space_id, "place_id": sp.place_id, "name": sp.name,
                     "is_mobile_base": sp.is_mobile_base} for sp in editor.spaces.values()
                ],
                "existing_place_ids": list(editor.places), "existing_edge_ids": list(editor.edges),
            }

    async def analyze_world_map_vision(
        self, payload: Mapping[str, Any], *, image_ref: str = "",
    ) -> dict[str, Any]:
        """Keep late results available only for comparison with the exact source."""
        selected = await asyncio.to_thread(self.world_edit_target, payload)
        owner = self.private_owner(selected["role_id"])
        result = await analyze_world_map_with_vision(
            image_ref=image_ref, world_id=selected["world_id"],
            world_name=str(payload.get("world_name") or selected["world_name"]),
            user_context=str(payload.get("context") or payload.get("prompt") or "").strip(),
            persona_hint=str(payload.get("persona_hint") or "").strip(),
            vision_llm_callable=self._vision_llm_callable,
        )
        if not result.get("ok"):
            return result
        if self.private_owner(selected["role_id"]) != owner:
            raise ValueError("授权窗口已变化，请重新预览。")
        draft = result["draft"]
        removed = set(selected.pop("existing_place_ids")) - {p["place_id"] for p in draft["places"]}
        removed_edges = set(selected.pop("existing_edge_ids")) - {e["edge_id"] for e in draft["routes"]}
        try:
            await asyncio.to_thread(self.world_edit_target, selected)
        except ValueError:
            result.update(ok=False, stale=True, message="目标世界或底图已变化，草稿仅供对照。")
        return {**result, **selected, "draft": {**draft, **selected},
                "removed_place_ids": sorted(removed), "removed_edge_ids": sorted(removed_edges)}

    async def save_world_editor_draft(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        def _commit():
            with self.storage.transaction():
                if not payload.get("world_id") or not payload.get("base_world_revision"):
                    raise ValueError("草稿缺少世界或版本信息，请先打开当前世界进行对照。")
                editor = WorldEdit.open(self, payload)
                saved = self._persist_world_edit(editor, payload)
            return self._world_edit_result(*saved)
        return await asyncio.to_thread(_commit)
