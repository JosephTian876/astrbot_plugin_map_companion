"""World lifecycle domain: bootstrap, worlds, templates, snapshots/rollback, persona generation & WorldPacks.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import base64
import asyncio
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .. import diagnostics
from ..public_scope import public_world
from ..config_defaults import DEFAULT_UI_THEME
from ..coord_transform import haversine_km
from ..fog_of_war import normalize_world_familiarity, resolve_discovered_place_ids
from ..indoor_archetypes import VENUE_FURNITURE_TYPES
from ..world_snapshots import (
    apply_world_template_safe,
    capture_world_snapshot,
    delete_world_snapshot as delete_saved_world_snapshot,
    list_world_snapshots as list_saved_world_snapshots,
    preview_world_template as build_world_template_preview,
    restore_world_snapshot as restore_saved_world_snapshot,
)
from ..world_models import (
    DEFAULT_ROLE_ID,
    DEFAULT_ROLE_NAME,
    PlaceNode,
    PresenceState,
    TransitEdge,
    World,
    new_id,
)
from ..world_generator import (
    CANONICAL_FURNITURE_TYPES,
    generate_world_from_persona as run_persona_world_generator,
)
from ..worldpack import WORLDPACK_SCHEMA_VERSION, WorldBundle
from ..world_sharing import ImageCleaner, public_template, review_digest
from ..world_import import parse_import, prepare_copy, stage_files
from ..world_transfer import reviewed_transfer
from .role_scope import namespace_bundle_for_role
from .world_editing import WorldEditingMixin


class WorldLifecycleService(WorldEditingMixin):
    """World lifecycle domain: bootstrap, worlds, templates, snapshots/rollback, persona generation & WorldPacks."""

    @staticmethod
    def _place_geocode_queries(name: str) -> list[str]:
        raw = str(name or "").strip()
        if not raw:
            return []
        candidates: list[str] = []
        cleaned = re.sub(r"[（(][^）)]*[）)]", "", raw).strip()
        for tok in (raw, cleaned):
            if tok and tok not in candidates:
                candidates.append(tok)
            stripped = re.sub(r"(?:的家|的小窝|·小窝|小窝|的公寓|公寓)$", "", tok).strip(" ·-")
            if stripped and stripped not in candidates:
                candidates.append(stripped)
            if "·" in tok:
                head = tok.split("·", 1)[0].strip()
                if len(head) >= 2 and head not in candidates:
                    candidates.append(head)
        return candidates

    async def _geocode_real_place_candidate(
        self,
        place: PlaceNode,
        *,
        city_hint: str,
        anchor_lat: float,
        anchor_lng: float,
        max_radius_km: float = 90.0,
    ) -> dict[str, Any] | None:
        queries = self._place_geocode_queries(place.name)
        eff_city = (place.city or city_hint or "").strip()
        if eff_city in ("你的城市", "未知", "晨光海滨城"):
            eff_city = ""
        trusted_sources = {"amap_direct", "amap_server_proxy", "offline_geocoder_pack"}
        failures = 0
        for q in queries:
            try:
                hits = await self.geo_gateway.search_poi(
                    q,
                    city=eff_city,
                    lat=anchor_lat,
                    lng=anchor_lng,
                    limit=4,
                    mode="all",
                    purpose="calibrate",
                )
            except Exception:
                failures += 1
                hits = []
            for h in hits:
                src = str(h.get("source") or "").strip().lower()
                if src not in trusted_sources:
                    continue
                try:
                    h_lat = float(h["lat"])
                    h_lng = float(h["lng"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not (-85.0 <= h_lat <= 85.0 and -180.0 <= h_lng <= 180.0):
                    continue
                if eff_city and haversine_km(anchor_lat, anchor_lng, h_lat, h_lng) > max_radius_km:
                    h_city = str(h.get("city") or "").strip()
                    if h_city and eff_city.rstrip("市") not in h_city:
                        continue
                return {**h, "lat": round(h_lat, 6), "lng": round(h_lng, 6)}
        if failures and failures == len(queries):
            raise RuntimeError("地名服务暂不可用。")
        return None

    async def _ground_real_bundle_with_geocoder(
        self, bundle: WorldBundle, *, counts: dict[str, Any] | None = None,
    ) -> WorldBundle:
        """Ground LLM-synthesized real-world landmarks using AMap/online geocoders (WGS-84)."""
        if bundle.world.mode != "real" or not bundle.places:
            return bundle
        def_city = dict(bundle.world.default_city or {})
        def_center = dict(bundle.world.default_center or {})
        city_hint = str(def_city.get("name") or "").strip()
        anchor_lat = float(def_center.get("lat") or def_city.get("lat") or bundle.places[0].lat or 31.2304)
        anchor_lng = float(def_center.get("lng") or def_city.get("lng") or bundle.places[0].lng or 121.4737)
        if city_hint and city_hint not in ("你的城市", "未知", "晨光海滨城"):
            try:
                c_hits = await self.geo_gateway.search_poi(city_hint, mode="city", limit=1, purpose="calibrate")
                if c_hits and str(c_hits[0].get("source") or "") in ("amap_direct", "amap_server_proxy", "city_atlas", "offline_geocoder_pack"):
                    anchor_lat = float(c_hits[0]["lat"])
                    anchor_lng = float(c_hits[0]["lng"])
                    def_city["lat"] = round(anchor_lat, 6)
                    def_city["lng"] = round(anchor_lng, 6)
            except Exception:
                pass

        semaphore = asyncio.Semaphore(4)

        async def resolve(place: PlaceNode):
            async with semaphore:
                return await self._geocode_real_place_candidate(
                    place, city_hint=city_hint, anchor_lat=anchor_lat, anchor_lng=anchor_lng,
                )

        hits = await asyncio.gather(*(resolve(p) for p in bundle.places), return_exceptions=True)
        if counts is not None:
            counts["failed_count"] = sum(isinstance(hit, BaseException) for hit in hits)
            counts["unmatched_count"] = sum(hit is None for hit in hits)
            counts["verified_count"] = sum(isinstance(hit, dict) for hit in hits)
        new_places: list[PlaceNode] = []
        moved = set()
        for p, hit in zip(bundle.places, hits):
            if isinstance(hit, dict) and hit.get("lat") is not None and hit.get("lng") is not None:
                new_city = p.city or str(hit.get("city") or city_hint or "").strip()
                clean_tags = [t for t in p.tags if t != "approx_coord"]
                new_places.append(
                    replace(
                        p,
                        lat=float(hit["lat"]),
                        lng=float(hit["lng"]),
                        city=new_city,
                        tags=clean_tags,
                    )
                )
                if (p.lat, p.lng) != (new_places[-1].lat, new_places[-1].lng):
                    moved.add(p.place_id)
            else:
                new_places.append(p)
        if not moved:
            return bundle

        home_p = next((p for p in new_places if p.kind == "home" or p.indoor_space_id), new_places[0])
        def_center["lat"] = round(float(home_p.lat), 6)
        def_center["lng"] = round(float(home_p.lng), 6)
        world_out = replace(bundle.world, default_center=def_center, default_city=def_city)

        p_map = {p.place_id: p for p in new_places}
        new_edges: list[TransitEdge] = []
        for edge in bundle.edges:
            a = p_map.get(edge.from_place_id)
            b = p_map.get(edge.to_place_id)
            if (a and b and edge.origin in ("planned", "preset")
                    and (a.place_id in moved or b.place_id in moved)):
                dist_km = round(haversine_km(a.lat, a.lng, b.lat, b.lng), 2)
                dur_min = round(self.routing_engine.estimate_duration_min(dist_km, edge.mode), 1)
                new_edges.append(replace(edge, distance_km=dist_km, duration_min=dur_min, waypoints=[]))
            else:
                new_edges.append(edge)
        return replace(bundle, world=world_out, places=new_places, edges=new_edges)

    async def calibrate_world_places(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Re-geocode real-world places in the target world via AMap/online geocoders."""
        req = dict(payload or {})
        def read_target():
            with self.storage._lock:
                rid, world, presence, _ = self.resolve_active_context(
                    req.get("role_id"), req.get("world_id"), auto_advance_commute=False,
                )
                if world.mode != "real":
                    raise ValueError("手绘架空世界无需校准真实地理坐标。")
                return rid, WorldBundle(
                    world, self.storage.list_places(world.world_id), [], self.storage.list_edges(world.world_id),
                    presence.to_dict(), [], [], [],
                )

        rid, original = await asyncio.to_thread(read_target)
        wid = original.world.world_id
        result = {"world_id": wid, "calibrated_count": 0, "conflict_count": 0, "calibrated_names": []}
        grounded = await self._ground_real_bundle_with_geocoder(original, counts=result)
        moved = [
            (old, new) for old, new in zip(original.places, grounded.places)
            if (old.lat, old.lng) != (new.lat, new.lng)
        ]
        if not moved:
            result["message"] = "已核实，坐标未变化。" if result.get("verified_count") else "未查到可核实的位置。"
            return result

        def commit():
            with self.storage.transaction():
                active = self.storage.get_presence(rid)
                world = self.storage.get_world(wid)
                if not active or active.world_id != wid or world is None or world.role_id != rid:
                    return None
                applied = {}
                for old, candidate in moved:
                    current = self.storage.get_place(wid, old.place_id)
                    if current != old:
                        continue
                    self.storage.upsert_place(candidate)
                    applied[old.place_id] = candidate
                if not applied:
                    return None
                current_edges = {edge.edge_id: edge for edge in self.storage.list_edges(wid)}
                for old, updated in zip(original.edges, grounded.edges):
                    if old == updated or not {old.from_place_id, old.to_place_id}.intersection(applied):
                        continue
                    if current_edges.get(old.edge_id) != old:
                        continue
                    endpoints = [self.storage.get_place(wid, pid) for pid in (old.from_place_id, old.to_place_id)]
                    if all(endpoints):
                        a, b = endpoints
                        distance = round(haversine_km(a.lat, a.lng, b.lat, b.lng), 2)
                        self.storage.upsert_edge(replace(
                            old, distance_km=distance, waypoints=[],
                            duration_min=round(self.routing_engine.estimate_duration_min(distance, old.mode), 1),
                        ))
                current = self.storage.get_place(wid, active.current_place_id)
                if active.current_place_id in applied and active.state != "commuting" and not active.transit:
                    active = self.storage.upsert_presence(replace(
                        active, current_lat=current.lat, current_lng=current.lng,
                    ))
                home = next((p for p in original.places if p.kind == "home" or p.indoor_space_id), None)
                if home and home.place_id in applied and world.default_center == original.world.default_center:
                    position = applied[home.place_id]
                    world = self.storage.upsert_world(replace(
                        world, default_center={**world.default_center, "lat": position.lat, "lng": position.lng},
                    ))
                return world, active, current, list(applied.values()), self.storage.list_places(wid), self.storage.list_edges(wid)

        committed = await asyncio.to_thread(commit)
        if committed is None:
            return {**result, "conflict_count": len(moved), "message": "世界或地标已变更，请刷新后重新校准。"}
        world, active, current, changed, places, edges = committed
        snapshot = await self._build_snapshot_async(
            world=world, presence=active, place=current, scope_kind=self._normalize_scope(req),
        )
        result.update(
            calibrated_count=len(changed), calibrated_names=[p.name for p in changed],
            conflict_count=len(moved) - len(changed),
            world=world.to_dict(), places=[p.to_dict() for p in places], edges=[e.to_dict() for e in edges],
            presence=active.to_dict(), scene_snapshot=snapshot.to_dict(),
        )
        self._schedule_broadcast("scene_update", result)
        return result

    @staticmethod
    def _is_bogus_synthesized_flight_edge(
        edge: TransitEdge,
        places_by_id: Mapping[str, PlaceNode],
    ) -> bool:
        """Identify bogus auto-synthesized cross-city flight edges between non-airport urban spots."""
        if str(edge.mode or "").strip().lower() != "flight":
            return False
        eid = str(edge.edge_id or "").strip()
        if not (eid.startswith("edge:") and eid.endswith(":flight")):
            return False
        p_from = places_by_id.get(edge.from_place_id)
        p_to = places_by_id.get(edge.to_place_id)
        if p_from is None or p_to is None:
            return False
        hub_kinds = {"airport", "port", "harbor", "spaceport", "airship_dock"}
        if (p_from.kind or "").strip().lower() in hub_kinds or (p_to.kind or "").strip().lower() in hub_kinds:
            return False
        return True

    def _sanitize_bogus_flight_edges(self) -> int:
        """Prune legacy bogus auto-synthesized café-to-café cross-city flight edges on boot."""
        removed = 0
        try:
            for world in self.storage.list_worlds():
                places_by_id = {p.place_id: p for p in self.storage.list_places(world.world_id)}
                for edge in self.storage.list_edges(world.world_id):
                    if edge.origin == "planned" and self._is_bogus_synthesized_flight_edge(edge, places_by_id):
                        self.storage.delete_edge(world.world_id, edge.edge_id)
                        removed += 1
        except Exception as exc:
            diagnostics.logger.debug("Sanitizing bogus flight edges skipped: %s", type(exc).__name__)
        return removed

    def _ensure_bootstrapped_default(self) -> None:
        role_id = str(self.config.get("default_role_id") or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        if self.storage.list_worlds():
            if self.storage.get_presence(role_id) is None:
                worlds = self.storage.list_worlds(role_id)
                if worlds:
                    self._ensure_presence_for_world(role_id, worlds[0])
            return

        preset_id = str(self.config.get("default_preset") or "modern_apartment").strip() or "modern_apartment"
        try:
            bundle = self.worldpack_mgr.load_preset(preset_id)
            self._install_bundle(bundle, activate_role_id=role_id)
        except Exception as exc:
            diagnostics.logger.warning("Failed to load preset '%s': %s; loading default modern_apartment", preset_id, type(exc).__name__)
            try:
                bundle = self.worldpack_mgr.load_preset("modern_apartment")
            except Exception:
                bundle, _ = self.worldpack_mgr.build_world_from_prompt(
                    "现代暖光海滨公寓",
                    mode="real",
                    role_id=role_id,
                    role_name=str(self.config.get("default_role_name") or DEFAULT_ROLE_NAME),
                )
            self._install_bundle(bundle, activate_role_id=role_id)

    def _bootstrap_world_for_role(self, role_id: str) -> World:
        """Install an isolated copy of the default preset owned by a newly seen distinct role.

        World / indoor-space ids are namespaced per role so the new role never shares (or
        steals) rows with the primary role's world — Plan-A multi-role isolation.
        """
        preset_id = str(self.config.get("default_preset") or "modern_apartment").strip() or "modern_apartment"
        try:
            bundle = self.worldpack_mgr.load_preset(preset_id)
        except Exception as exc:
            diagnostics.logger.warning("Failed to load preset '%s' for role %s: %s; using modern_apartment", preset_id, role_id, type(exc).__name__)
            bundle = self.worldpack_mgr.load_preset("modern_apartment")
        scoped = namespace_bundle_for_role(bundle, role_id, role_name=DEFAULT_ROLE_NAME)
        existing = self.storage.get_world(scoped.world.world_id)
        if existing is not None:
            return existing
        return self._install_bundle(scoped, activate_role_id=role_id, override_role_name=DEFAULT_ROLE_NAME)

    def _install_bundle(
        self,
        bundle: WorldBundle,
        *,
        activate_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> World:
        profile = self._connected_role_profile()
        role_id = (
            activate_role_id
            or bundle.world.role_id
            or profile["role_id"]
            or DEFAULT_ROLE_ID
        )
        effective_name = (
            (override_role_name or "").strip()
            or (
                profile["role_name"]
                if profile["connected"]
                and (not bundle.world.role_name or bundle.world.role_name == DEFAULT_ROLE_NAME)
                else ""
            )
            or bundle.world.role_name
            or profile["role_name"]
            or DEFAULT_ROLE_NAME
        )
        init_place_id = str((bundle.initial_presence or {}).get("current_place_id") or "")
        if not init_place_id and bundle.places:
            init_place_id = bundle.places[0].place_id
        discovered = resolve_discovered_place_ids(
            bundle.places,
            existing_ids=bundle.world.discovered_place_ids,
            current_place_id=init_place_id,
        )
        world_fam = normalize_world_familiarity(
            bundle.world.world_familiarity or self.config.get("world_familiarity", "mostly_known")
        )
        world = replace(
            bundle.world,
            role_id=role_id,
            role_name=effective_name,
            world_familiarity=world_fam,
            discovered_place_ids=discovered,
        )
        with self.storage.transaction():
            self.storage.upsert_world(world)

            for space in bundle.indoor_spaces:
                self.storage.upsert_indoor_space(replace(space, world_id=world.world_id))
            for place in bundle.places:
                self.storage.upsert_place(replace(place, world_id=world.world_id))
            for edge in bundle.edges:
                self.storage.upsert_edge(replace(edge, world_id=world.world_id))
            for log in bundle.sample_logs:
                self.storage.add_journey_log(replace(log, role_id=role_id, world_id=world.world_id))
            for pin in bundle.sample_photos:
                self.storage.add_photo_pin(replace(pin, role_id=role_id, world_id=world.world_id))
            for mem in bundle.sample_memories:
                self.storage.add_place_memory(replace(mem, role_id=role_id, world_id=world.world_id))

            # Initialize presence for this role in the installed world
            init = dict(bundle.initial_presence or {})
            places_by_id = {p.place_id: p for p in bundle.places}
            start_place_id = str(init.get("current_place_id") or "")
            start_place = places_by_id.get(start_place_id) or (bundle.places[0] if bundle.places else None)
            if start_place is not None:
                presence = PresenceState.from_dict(
                    {
                        **init,
                        "role_id": role_id,
                        "world_id": world.world_id,
                        "current_place_id": start_place.place_id,
                        "current_lat": start_place.lat,
                        "current_lng": start_place.lng,
                    }
                )
                self.storage.activate_presence(presence)
        return world

    def _ensure_presence_for_world(self, role_id: str, world: World, *, preview: bool = False) -> PresenceState:
        if role_id != world.role_id:
            raise ValueError("目标世界不属于当前角色。")
        presence = self.storage.get_presence(role_id)
        if presence and presence.world_id == world.world_id:
            if self.storage.get_place(world.world_id, presence.current_place_id):
                return presence
        else:
            previous = self.storage.archived_presence(role_id, world.world_id)
            if previous and self.storage.get_place(world.world_id, previous.current_place_id):
                return previous if preview else self.storage.activate_presence(previous)
        places = self.storage.list_places(world.world_id)
        first = places[0] if places else PlaceNode(
            place_id=f"{world.world_id}:origin",
            world_id=world.world_id,
            name="起点",
            lat=world.default_center.get("lat", 31.2304),
            lng=world.default_center.get("lng", 121.4737),
        )
        if not places and not preview:
            self.storage.upsert_place(first)
        presence = PresenceState(
            role_id=role_id,
            world_id=world.world_id,
            current_place_id=first.place_id,
            room_id=None,
            state="staying",
            presence_mode="observing",
            co_present=False,
            mood="calm",
            mood_label="平静",
            activity=f"停留在{first.name}",
            status_line=first.summary or f"此刻正待在{first.name}。",
            current_lat=first.lat,
            current_lng=first.lng,
        )
        return presence if preview else self.storage.activate_presence(presence)

    def list_worlds(self, *, role_id: str | None = None, scope: str = "private") -> dict[str, Any]:
        if str(scope or "private").strip().lower() == "group":
            _, active_world, _, _ = self.resolve_active_context(role_id=role_id, auto_advance_commute=False)
            return {
                "worlds": [public_world(active_world.to_dict())],
                "presets": self.worldpack_mgr.list_presets(),
            }
        return {
            "worlds": [w.to_dict() for w in self.storage.list_worlds(role_id or self._scoped_role_id() or self._primary_role_id())],
            "presets": self.worldpack_mgr.list_presets(),
        }

    async def switch_world(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止切换世界。")
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or DEFAULT_ROLE_ID)
        world_id = str(payload.get("world_id") or "").strip()
        preset_id = str(payload.get("preset_id") or payload.get("template_id") or "").strip()

        def switch() -> tuple[World, str]:
            with self.storage.transaction():
                prior = self.storage.get_presence(role_id)
                if "expected_world_id" in payload and (not prior or prior.world_id != payload["expected_world_id"]):
                    raise ValueError("当前世界已经变化，请重新确认切换。")
                world = self.storage.get_world(world_id) if world_id else None
                if world_id and (world is None or world.role_id != role_id):
                    raise ValueError("目标世界已变更，请刷新后重新选择。")
                bundle = None
                if world is None and preset_id:
                    existing = self.storage.get_world(preset_id)
                    if existing and existing.role_id == role_id:
                        world = existing
                    else:
                        bundle = self.worldpack_mgr.load_preset(preset_id)
                        if existing:
                            bundle = namespace_bundle_for_role(bundle, role_id)
                            world = self.storage.get_world(bundle.world.world_id)
                if world is None and bundle is None:
                    raise ValueError("请选择已有世界或有效模板。")
                rollback_id = ""
                if self.storage.get_presence(role_id):
                    rollback_id = capture_world_snapshot(
                        self, role_id=role_id, slot_kind="auto_pre_switch", name="切换世界前自动回档点",
                    )["snapshot_id"]
                if world is None:
                    world = self._install_bundle(bundle, activate_role_id=role_id)
                else:
                    self._ensure_presence_for_world(role_id, world)
                self.storage.save_setting("world_customized", True)
                return world, rollback_id

        world, rollback_id = await asyncio.to_thread(switch)
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {"world": world.to_dict(), "rollback_snapshot_id": rollback_id, "bootstrap": boot}

    def create_world(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止创建新世界。")
        profile = self._connected_role_profile()
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or profile["role_id"] or DEFAULT_ROLE_ID)
        role_name = str(payload.get("role_name") or profile["role_name"] or self.config.get("default_role_name") or DEFAULT_ROLE_NAME)
        mode = str(payload.get("mode") or "custom")
        world = World.from_dict(
            {
                "world_id": payload.get("world_id") or new_id("world"),
                "role_id": role_id,
                "role_name": role_name,
                "name": payload.get("name") or "新建世界",
                "tagline": payload.get("tagline") or "",
                "description": payload.get("description") or "",
                "aesthetic_hint": payload.get("aesthetic_hint") or "",
                "mode": mode if mode in ("real", "custom") else "custom",
                "theme_id": payload.get("theme_id") or str(self.config.get("ui_theme", DEFAULT_UI_THEME)),
                "default_center": payload.get("default_center") or {"lat": 31.2304, "lng": 121.4737, "zoom": 13.0},
                "default_city": payload.get("default_city") or {},
                "vector_map": payload.get("vector_map") or {},
                "schema_version": WORLDPACK_SCHEMA_VERSION,
                "tags": payload.get("tags") or [],
            }
        )
        with self.storage.transaction():
            if self.storage.get_world(world.world_id):
                raise ValueError("已存在同名世界编号，请新建副本。")
            self.storage.upsert_world(world)
            raw_places = payload.get("places") or []
            if isinstance(raw_places, list) and raw_places:
                for item in raw_places:
                    if isinstance(item, Mapping):
                        if item.get("world_id") and item["world_id"] != world.world_id:
                            raise ValueError("新建地标与目标世界不匹配。")
                        self.storage.upsert_place(PlaceNode.from_dict(item, default_world_id=world.world_id))
            else:
                default_place = PlaceNode(
                    place_id=f"{world.world_id}:home",
                    world_id=world.world_id,
                    name=f"{world.name} · 起点小屋",
                    city=world.name,
                    kind="home",
                    indoor_or_outdoor="indoor",
                    lat=world.default_center["lat"],
                    lng=world.default_center["lng"],
                    canvas_x=0.5,
                    canvas_y=0.5,
                    familiarity_score=1.0,
                    visit_count=1,
                    fog_state="home",
                    backdrop_key="manor_house" if world.mode == "custom" else "warm_apartment",
                    summary=f"{world.name}的初始据点。",
                )
                self.storage.upsert_place(default_place)
            self.storage.save_setting("world_customized", True)
            if payload.get("theme_id"):
                self.storage.save_setting(f"world_settings:{world.world_id}", {"ui_theme": True})
        return {"world": world.to_dict()}

    async def build_world_from_prompt(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止生成新世界。")
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("prompt is required")
        profile = self._connected_role_profile()
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or profile["role_id"] or DEFAULT_ROLE_ID)
        role_name = str(payload.get("role_name") or profile["role_name"] or self.config.get("default_role_name") or DEFAULT_ROLE_NAME)
        mode = payload.get("mode")
        theme_id = payload.get("theme_id")
        bundle, summary = self.worldpack_mgr.build_world_from_prompt(
            prompt,
            mode=str(mode) if mode in ("real", "custom") else None,
            theme_id=str(theme_id) if theme_id else None,
            role_id=role_id,
            role_name=role_name,
        )
        def _install_prompt_world_sync() -> World:
            with self.storage.transaction():
                installed = self._install_bundle(bundle, activate_role_id=role_id, override_role_name=role_name)
                self.storage.save_setting("world_customized", True)
                return installed

        world = await asyncio.to_thread(_install_prompt_world_sync)
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {
            "world": world.to_dict(),
            "places_created": len(bundle.places),
            "summary": summary,
            "bootstrap": boot,
        }

    # ---------------------------------------- Universal World Engine v2 APIs
    def list_world_templates(self) -> dict[str, Any]:
        _, active_world, _, _ = self.resolve_active_context()
        return {
            "templates": self.worldpack_mgr.list_presets(),
            "active_world_id": active_world.world_id,
            "active_template_id": active_world.template_id or active_world.world_id,
            "furniture_library": sorted(set(CANONICAL_FURNITURE_TYPES) | set(VENUE_FURNITURE_TYPES)),
        }

    def preview_world_template(self, template_id: str) -> dict[str, Any]:
        """100% read-only template preview (ZERO SQLite writes)."""
        return build_world_template_preview(self, template_id)

    def create_world_snapshot(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Capture a named multi-slot save profile or rollback snapshot."""
        return capture_world_snapshot(
            self,
            role_id=payload.get("role_id") or None,
            world_id=payload.get("world_id") or None,
            slot_kind=str(payload.get("slot_kind") or "manual"),
            name=str(payload.get("name") or ""),
            note=str(payload.get("note") or ""),
        )

    def list_world_snapshots(
        self,
        *,
        role_id: str | None = None,
        slot_kind: str | None = None,
        limit: int = 60,
        cursor: str = "",
    ) -> dict[str, Any]:
        return list_saved_world_snapshots(self, role_id=role_id, slot_kind=slot_kind, limit=limit, cursor=cursor)

    async def restore_world_snapshot(
        self,
        snapshot_id: str,
        *,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        request = payload or {}
        scope = self._normalize_scope(request)
        if request.get("mode") == "copy" and scope == "private":
            return await asyncio.to_thread(reviewed_transfer, self, request, snapshot_id=snapshot_id)
        if request.get("mode") not in (None, "restore") or "preview" in request or "preview_hash" in request:
            raise ValueError("请选择有效的存档恢复方式。")
        return await restore_saved_world_snapshot(
            self, snapshot_id, scope=scope, role_id=(payload or {}).get("role_id"), take_safety_snapshot=True,
            expected_world_id=request.get("expected_world_id"),
        )

    def delete_world_snapshot(self, snapshot_id: str, *, role_id: str | None = None) -> dict[str, Any]:
        return delete_saved_world_snapshot(self, snapshot_id, role_id=role_id)

    async def apply_world_template(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Safe WorldPack v2 template apply with automatic pre-apply rollback snapshot & 3 modes."""
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止套用世界模板。")
        return await apply_world_template_safe(self, payload)

    async def generate_world_from_persona(
        self,
        payload: Mapping[str, Any],
        *,
        llm_callable: Any = None,
    ) -> dict[str, Any]:
        """Auto-generate & persist a WorldPack v2 from connected persona or user text."""
        if self._normalize_scope(payload) != "private":
            raise ValueError("请在当前角色的私人窗口生成世界。")
        role_id = str(payload.get("role_id") or self._scoped_role_id() or self._primary_role_id())
        profile = self._connected_role_profile()
        if role_id != self._primary_role_id() and role_id != profile.get("role_id"):
            profile = {}
        role_name = str(payload.get("role_name") or profile.get("role_name") or DEFAULT_ROLE_NAME)
        persona_text = str(payload.get("persona_text") or payload.get("persona") or "").strip()
        if not persona_text:
            pieces = [p for p in (profile.get("persona"), profile.get("city"), profile.get("world_hint")) if p]
            persona_text = "\n".join(pieces).strip()
        if not persona_text:
            raise ValueError("请输入一段伙伴设定或居住环境描述（或先连接陪伴插件以自动读取人设）。")

        previous = await asyncio.to_thread(self.storage.get_presence, role_id)
        preferred_mode = str(payload.get("mode") or "").strip().lower() or None
        preferred_theme = str(payload.get("theme_id") or "").strip() or None
        effective_llm = llm_callable if llm_callable is not None else self._llm_callable

        gen_result = await run_persona_world_generator(
            persona_text,
            role_name=role_name,
            role_id=role_id,
            llm_callable=effective_llm,
            presets_dir=self.presets_dir,
            preferred_mode=preferred_mode if preferred_mode in ("real", "custom") else None,
            preferred_theme=preferred_theme,
            embed_fn=getattr(self, "_routine_embed_fn", None),
        )
        bundle = gen_result["bundle"]
        if bundle.world.mode == "real":
            bundle = await self._ground_real_bundle_with_geocoder(bundle)

        def install() -> tuple[World, str]:
            rollback_id = ""
            with stage_files(self.data_dir, bundle) as publish:
                with self.storage.transaction():
                    active = self.storage.get_presence(role_id)
                    if (active.world_id if active else "") != (previous.world_id if previous else ""):
                        raise ValueError("生成期间当前世界已变更，请重新确认。")
                    if active:
                        rollback_id = capture_world_snapshot(
                            self, role_id=role_id, slot_kind="auto_pre_persona", name="生成新世界前自动回档点",
                        )["snapshot_id"]
                    publish()
                    world = self._install_bundle(bundle, activate_role_id=role_id, override_role_name=role_name)
                    self.storage.save_setting("world_customized", True)
                    if preferred_theme and world.theme_id:
                        self.storage.save_setting(f"world_settings:{world.world_id}", {"ui_theme": True})
            return world, rollback_id

        world, rollback_id = await asyncio.to_thread(install)
        saved_path = str(self.data_dir / "worlds" / f"{world.world_id}.json")
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {
            "world": world.to_dict(),
            "worldpack": self.worldpack_mgr.bundle_to_worldpack_v2_dict(replace(bundle, world=world)),
            "source": gen_result["source"],
            "persisted_path": saved_path,
            "saved_path": saved_path,
            "summary": gen_result["summary"],
            "warnings": list(gen_result.get("warnings") or []),
            "places_created": len(bundle.places),
            "rooms_created": sum(len(s.rooms) for s in bundle.indoor_spaces),
            "rollback_snapshot_id": rollback_id,
            "bootstrap": boot,
        }

    def _share_template(
        self, *, world_id: str | None = None, role_id: str | None = None,
        names: bool = False, place_ids: frozenset[str] | None = None,
        selected_art: frozenset[str] = frozenset(), cleaner: ImageCleaner | None = None,
    ) -> tuple[dict[str, Any], dict[str, bytes]]:
        # Export is a pure read. In particular, it must never move a role or advance a trip.
        with self.storage._lock:
            owner = role_id or self._scoped_role_id()
            if not world_id:
                owner = owner or self._primary_role_id()
                presence = self.storage.get_presence(owner)
                world_id = presence.world_id if presence else ""
            world = self.storage.get_world(world_id)
            if not world or (owner and world.role_id != owner):
                raise ValueError("目标世界已变更，请刷新后重新选择。")
            bundle = WorldBundle(
                world=world,
                places=self.storage.list_places(world_id),
                indoor_spaces=self.storage.list_indoor_spaces(world_id),
                edges=self.storage.list_edges(world_id),
                initial_presence={}, sample_logs=[], sample_photos=[], sample_memories=[],
            )
        return public_template(
            bundle, art_dir=self.data_dir / "map_art", names=names is True,
            place_ids=place_ids, selected_art=selected_art, cleaner=cleaner,
        )

    def export_world_json(
        self, *, world_id: str | None = None, role_id: str | None = None,
        names: bool = False, place_ids: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        doc, _ = self._share_template(world_id=world_id, role_id=role_id, names=names, place_ids=place_ids)
        return {"filename": "shared.worldpack.json", "schema_version": WORLDPACK_SCHEMA_VERSION, "worldpack": doc}

    async def import_world_json(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        result = await asyncio.to_thread(self._import_world, payload, zipped=False)
        if result.get("preview") or result.get("deduplicated"):
            return result
        world = result["world"]
        boot = await self.get_bootstrap(
            role_id=world["role_id"], world_id=world["world_id"], scope="private",
        )
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world["world_id"]})
        return {**result, "bootstrap": boot}

    def export_worldpack(
        self, *, world_id: str | None = None, role_id: str | None = None,
        fmt: str = "base64", names: bool = False, place_ids: frozenset[str] | None = None,
        selected_art: frozenset[str] = frozenset(), cleaner: ImageCleaner | None = None,
    ) -> dict[str, Any]:
        doc, assets = self._share_template(
            world_id=world_id, role_id=role_id, names=names, place_ids=place_ids,
            selected_art=selected_art, cleaner=cleaner,
        )
        filename = "shared.worldpack.zip"
        public = {"filename": filename, "preview_hash": review_digest(doc, assets)}
        if fmt == "preview":
            return {**public, "worldpack": doc, "assets": list(assets)}
        raw_bytes = self.worldpack_mgr.archive_payload(doc, assets)
        if fmt == "bytes":
            return {**public, "bytes": raw_bytes}
        return {**public, "base64": base64.b64encode(raw_bytes).decode("ascii"), "size_bytes": len(raw_bytes)}

    def import_worldpack(
        self, payload: Mapping[str, Any], *, cleaner: ImageCleaner | None = None,
    ) -> dict[str, Any]:
        return self._import_world(payload, zipped=True, cleaner=cleaner)

    def _import_world(
        self, payload: Mapping[str, Any], *, zipped: bool, cleaner: ImageCleaner | None = None,
    ) -> dict[str, Any]:
        if self._normalize_scope(payload) != "private":
            raise ValueError("仅私人窗口可以导入世界。")
        role_id = str(payload.get("role_id") or self._scoped_role_id() or self._primary_role_id()).strip()
        request_id = str(payload.get("request_id") or "").strip()
        if not role_id or len(request_id) > 128:
            raise ValueError("角色或请求编号无效。")
        if "preview" in payload and type(payload["preview"]) is not bool:
            raise ValueError("请明确选择预览或确认导入。")
        expected = payload.get("expected_world_id")
        owner = self.private_owner(role_id)
        if not owner:
            raise ValueError("窗口授权已变化，请重新预览。")
        if expected:
            current = self.storage.get_presence(role_id)
            if payload.get("preview") and (not current or current.world_id != expected):
                raise ValueError("当前世界已切换，请刷新。")
        raw, digest = parse_import(payload, role_id, zipped=zipped)
        if expected:
            digest = review_digest({"package": digest, "world_id": expected, "role_id": role_id, "owner": owner})
        if payload.get("preview_hash") and payload["preview_hash"] != digest:
            raise ValueError("待导入内容已更改，请重新预览。")
        bundle = prepare_copy(raw, cleaner)
        counts = {
            "imported_places": len(bundle.places),
            "imported_indoor": len(bundle.indoor_spaces),
            "imported_assets": len(bundle.embedded_assets),
            "imported_routes": len(bundle.edges),
            "imported_samples": len(bundle.sample_logs) + len(bundle.sample_memories) + len(bundle.sample_photos),
        }
        if payload.get("preview") is True:
            return {**counts, "preview": True, "preview_hash": digest, "mode": "copy", "name": bundle.world.name}

        with stage_files(self.data_dir, bundle) as publish:
            with self.storage.transaction() as conn:
                if request_id:
                    receipt = conn.execute(
                        "SELECT * FROM world_imports WHERE role_id=? AND request_id=?", (role_id, request_id)
                    ).fetchone()
                    if receipt:
                        existing = self.storage.get_world(receipt["world_id"])
                        if receipt["digest"] != digest or not existing or existing.role_id != role_id:
                            raise ValueError("该请求编号已被使用，请核对已有的导入结果。")
                        return {**counts, "deduplicated": True, "world": existing.to_dict(),
                                "rollback_snapshot_id": receipt["rollback_snapshot_id"]}
                rollback_id = ""
                current = self.storage.get_presence(role_id)
                if owner != self.private_owner(role_id) or expected and (not current or current.world_id != expected):
                    raise ValueError("窗口或世界已切换，请重新预览。")
                if current:
                    snap = capture_world_snapshot(
                        self, role_id=role_id, slot_kind="auto_pre_import", name="导入世界前自动回档点"
                    )
                    rollback_id = snap["snapshot_id"]
                publish()
                world = self._install_bundle(bundle, activate_role_id=role_id, override_role_name=DEFAULT_ROLE_NAME)
                self.storage.save_setting("world_customized", True)
                if request_id:
                    conn.execute(
                        "INSERT INTO world_imports (role_id,request_id,digest,world_id,rollback_snapshot_id) "
                        "VALUES (?,?,?,?,?)", (role_id, request_id, digest, world.world_id, rollback_id),
                    )
        return {**counts, "world": world.to_dict(), "rollback_snapshot_id": rollback_id}
