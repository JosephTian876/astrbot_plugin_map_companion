"""World lifecycle domain: bootstrap, worlds, templates, snapshots/rollback, persona generation & WorldPacks.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import logging

import base64
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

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
from .role_scope import namespace_bundle_for_role
from .world_editing import WorldEditingMixin

logger = logging.getLogger(__name__)


class WorldLifecycleService(WorldEditingMixin):
    """World lifecycle domain: bootstrap, worlds, templates, snapshots/rollback, persona generation & WorldPacks."""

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
                    if self._is_bogus_synthesized_flight_edge(edge, places_by_id):
                        self.storage.delete_edge(world.world_id, edge.edge_id)
                        removed += 1
        except Exception as exc:
            logger.debug("Sanitizing bogus flight edges skipped: %s", exc)
        return removed

    def _ensure_bootstrapped_default(self) -> None:
        role_id = str(self.config.get("default_role_id") or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        if self.storage.list_worlds():
            if self.storage.get_presence(role_id) is None:
                worlds = self.storage.list_worlds(role_id) or self.storage.list_worlds()
                if worlds:
                    self._ensure_presence_for_world(role_id, worlds[0])
            return

        preset_id = str(self.config.get("default_preset") or "modern_apartment").strip() or "modern_apartment"
        try:
            bundle = self.worldpack_mgr.load_preset(preset_id)
            self._install_bundle(bundle, activate_role_id=role_id)
        except Exception as exc:
            logger.warning("Failed to load preset '%s': %s; loading default modern_apartment", preset_id, exc)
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
            logger.warning("Failed to load preset '%s' for role %s: %s; using modern_apartment", preset_id, role_id, exc)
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
            self.storage.upsert_presence(presence)
        return world

    def _ensure_presence_for_world(self, role_id: str, world: World) -> PresenceState:
        presence = self.storage.get_presence(role_id)
        places = self.storage.list_places(world.world_id)
        if presence is not None and presence.world_id == world.world_id:
            if any(p.place_id == presence.current_place_id for p in places):
                return presence
        first = places[0] if places else PlaceNode(
            place_id=f"{world.world_id}:origin",
            world_id=world.world_id,
            name="起点",
            lat=world.default_center.get("lat", 31.2304),
            lng=world.default_center.get("lng", 121.4737),
        )
        if not places:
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
        return self.storage.upsert_presence(presence)

    def list_worlds(self, *, role_id: str | None = None) -> dict[str, Any]:
        return {
            "worlds": [w.to_dict() for w in self.storage.list_worlds(role_id)],
            "presets": self.worldpack_mgr.list_presets(),
        }

    async def switch_world(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or DEFAULT_ROLE_ID)
        world_id = str(payload.get("world_id") or "").strip()
        preset_id = str(payload.get("preset_id") or payload.get("template_id") or "").strip()

        rollback_id = ""
        try:
            snap = capture_world_snapshot(
                self,
                role_id=role_id,
                slot_kind="auto_pre_switch",
                name=f"切换世界前自动回档点 ({world_id or preset_id})",
            )
            rollback_id = snap["snapshot_id"]
        except Exception:
            rollback_id = ""

        world: World | None = self.storage.get_world(world_id) if world_id else None
        if world is None and preset_id:
            world = self.storage.get_world(preset_id)
            if world is None:
                bundle = self.worldpack_mgr.load_preset(preset_id)
                world = self._install_bundle(bundle, activate_role_id=role_id)
        elif world is None and world_id:
            # Try loading as preset if not yet imported
            bundle = self.worldpack_mgr.load_preset(world_id)
            world = self._install_bundle(bundle, activate_role_id=role_id)

        if world is None:
            raise ValueError("Specify a valid world_id or preset_id")

        self._ensure_presence_for_world(role_id, world)
        self.storage.save_setting("world_customized", True)
        # Align presence to this world
        presence = self.storage.get_presence(role_id)
        if presence is None or presence.world_id != world.world_id:
            places = self.storage.list_places(world.world_id)
            first = places[0]
            indoor = self.storage.get_indoor_space(first.indoor_space_id) if first.indoor_space_id else None
            default_room = indoor.rooms[0].room_id if (indoor and indoor.rooms) else None
            presence = self.storage.upsert_presence(
                PresenceState(
                    role_id=role_id,
                    world_id=world.world_id,
                    current_place_id=first.place_id,
                    room_id=default_room,
                    state="staying",
                    presence_mode="observing",
                    co_present=False,
                    mood="calm",
                    mood_label="平静",
                    activity=f"抵达{first.name}",
                    status_line=first.summary or f"现在来到了{world.name}的{first.name}。",
                    current_lat=first.lat,
                    current_lng=first.lng,
                )
            )
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {"world": world.to_dict(), "rollback_snapshot_id": rollback_id, "bootstrap": boot}

    def create_world(self, payload: Mapping[str, Any]) -> dict[str, Any]:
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
                "theme_id": payload.get("theme_id") or str(self.config.get("ui_theme", "muji_paper")),
                "default_center": payload.get("default_center") or {"lat": 31.2304, "lng": 121.4737, "zoom": 13.0},
                "default_city": payload.get("default_city") or {},
                "vector_map": payload.get("vector_map") or {},
                "schema_version": WORLDPACK_SCHEMA_VERSION,
                "tags": payload.get("tags") or [],
            }
        )
        with self.storage.transaction():
            self.storage.upsert_world(world)
            raw_places = payload.get("places") or []
            if isinstance(raw_places, list) and raw_places:
                for item in raw_places:
                    if isinstance(item, Mapping):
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
        return {"world": world.to_dict()}

    async def build_world_from_prompt(self, payload: Mapping[str, Any]) -> dict[str, Any]:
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
        world = self._install_bundle(bundle, activate_role_id=role_id, override_role_name=role_name)
        self.storage.save_setting("world_customized", True)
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
    ) -> dict[str, Any]:
        return list_saved_world_snapshots(self, role_id=role_id, slot_kind=slot_kind, limit=limit)

    async def restore_world_snapshot(
        self,
        snapshot_id: str,
        *,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        scope = self._normalize_scope(payload or {})
        return await restore_saved_world_snapshot(self, snapshot_id, scope=scope, take_safety_snapshot=True)

    def delete_world_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        return delete_saved_world_snapshot(self, snapshot_id)

    async def apply_world_template(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Safe WorldPack v2 template apply with automatic pre-apply rollback snapshot & 3 modes."""
        return await apply_world_template_safe(self, payload)

    async def generate_world_from_persona(
        self,
        payload: Mapping[str, Any],
        *,
        llm_callable: Any = None,
    ) -> dict[str, Any]:
        """Auto-generate & persist a WorldPack v2 from connected persona or user text."""
        profile = self._connected_role_profile()
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or profile["role_id"] or DEFAULT_ROLE_ID)
        role_name = str(payload.get("role_name") or profile["role_name"] or self.config.get("default_role_name") or DEFAULT_ROLE_NAME)
        persona_text = str(payload.get("persona_text") or payload.get("persona") or "").strip()
        if not persona_text:
            pieces = [p for p in (profile.get("persona"), profile.get("city"), profile.get("world_hint")) if p]
            persona_text = "\n".join(pieces).strip()
        if not persona_text:
            raise ValueError("请输入一段伙伴设定或居住环境描述（或先连接陪伴插件以自动读取人设）。")

        rollback_id = ""
        try:
            snap = capture_world_snapshot(
                self,
                role_id=role_id,
                slot_kind="auto_pre_persona",
                name="人设生成新世界前自动回档点",
            )
            rollback_id = snap["snapshot_id"]
        except Exception:
            rollback_id = ""

        preferred_mode = str(payload.get("mode") or "").strip().lower() or None
        preferred_theme = str(payload.get("theme_id") or "").strip() or None
        effective_llm = llm_callable if llm_callable is not None else self._llm_callable
        worlds_dir = (self.data_dir / "worlds").resolve()

        gen_result = await run_persona_world_generator(
            persona_text,
            role_name=role_name,
            role_id=role_id,
            llm_callable=effective_llm,
            persist_dir=worlds_dir,
            presets_dir=self.presets_dir,
            preferred_mode=preferred_mode if preferred_mode in ("real", "custom") else None,
            preferred_theme=preferred_theme,
        )
        bundle = gen_result["bundle"]
        world = self._install_bundle(bundle, activate_role_id=role_id, override_role_name=role_name)
        self.storage.save_setting("world_customized", True)
        if world.theme_id:
            self.config["ui_theme"] = world.theme_id
            self.storage.save_setting("ui_theme", world.theme_id)
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {
            "world": world.to_dict(),
            "worldpack": gen_result["worldpack"],
            "source": gen_result["source"],
            "persisted_path": str(gen_result.get("persisted_path") or ""),
            "saved_path": str(gen_result.get("saved_path") or ""),
            "summary": gen_result["summary"],
            "warnings": list(gen_result.get("warnings") or []),
            "places_created": len(bundle.places),
            "rooms_created": sum(len(s.rooms) for s in bundle.indoor_spaces),
            "rollback_snapshot_id": rollback_id,
            "bootstrap": boot,
        }

    def export_world_json(self, *, world_id: str | None = None) -> dict[str, Any]:
        """Export active (or specified) world as a clean WorldPack v2 JSON object."""
        _, world, presence, _ = self.resolve_active_context(world_id=world_id)
        bundle = WorldBundle(
            world=world,
            places=self.storage.list_places(world.world_id),
            indoor_spaces=self.storage.list_indoor_spaces(world.world_id),
            edges=self.storage.list_edges(world.world_id),
            initial_presence=presence.to_dict(),
            sample_logs=self.storage.list_journey_logs(world.world_id, limit=30),
            sample_photos=[],
            sample_memories=self.storage.list_place_memories(world.world_id, limit=30, role_id=world.role_id),
        )
        filename, worldpack = self.worldpack_mgr.export_world_json_dict(bundle)
        return {
            "filename": filename,
            "schema_version": WORLDPACK_SCHEMA_VERSION,
            "worldpack": worldpack,
        }

    async def import_world_json(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and import a WorldPack v2 JSON payload (dict or JSON text)."""
        profile = self._connected_role_profile()
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or profile["role_id"] or DEFAULT_ROLE_ID)
        raw_obj: Any = payload.get("worldpack") if "worldpack" in payload else payload.get("json_text")
        if raw_obj is None:
            raw_obj = payload.get("data")
        if raw_obj is None and ("places" in payload or "world" in payload or "world_id" in payload):
            raw_obj = dict(payload)
        if raw_obj is None:
            raise ValueError("请提供有效的世界配置文件内容。")
        rollback_id = ""
        try:
            snap = capture_world_snapshot(
                self,
                role_id=role_id,
                slot_kind="auto_pre_import",
                name="导入世界配置前自动回档点",
            )
            rollback_id = snap["snapshot_id"]
        except Exception:
            rollback_id = ""
        bundle = self.worldpack_mgr.import_world_json(raw_obj, override_role_id=role_id)
        world = self._install_bundle(bundle, activate_role_id=role_id)
        self.storage.save_setting("world_customized", True)
        # Persist a JSON copy under data/worlds/ for long-term reuse
        worlds_dir = (self.data_dir / "worlds").resolve()
        worlds_dir.mkdir(parents=True, exist_ok=True)
        _, clean_pack = self.worldpack_mgr.export_world_json_dict(bundle)
        safe_id = "".join(ch for ch in world.world_id if ch.isalnum() or ch in ("_", "-"))[:48] or "imported_world"
        (worlds_dir / f"{safe_id}.json").write_text(
            json.dumps(clean_pack, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        scope = self._normalize_scope(payload)
        boot = await self.get_bootstrap(role_id=role_id, world_id=world.world_id, scope=scope)
        self._schedule_broadcast("scene_update", {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id})
        return {
            "world": world.to_dict(),
            "imported_places": len(bundle.places),
            "imported_indoor": len(bundle.indoor_spaces),
            "rollback_snapshot_id": rollback_id,
            "bootstrap": boot,
        }

    def export_worldpack(self, *, world_id: str | None = None, fmt: str = "base64") -> dict[str, Any]:
        _, world, presence, _ = self.resolve_active_context(world_id=world_id)
        indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
        embedded_assets: dict[str, bytes] = {}
        art_dir = self.data_dir / "map_art"
        if art_dir.exists():
            vec_key = str((world.vector_map or {}).get("backdrop_cache_key") or (world.vector_map or {}).get("custom_backdrop_key") or "").strip()
            if vec_key:
                for ext in (".png", ".jpg", ".jpeg", ".webp"):
                    fp = art_dir / f"{vec_key}{ext}"
                    if fp.is_file():
                        embedded_assets[f"world_map_{vec_key}{ext}"] = fp.read_bytes()
                        break
            for sp in indoor_spaces:
                ikey = str(sp.backdrop_cache_key or sp.custom_backdrop_key or "").strip()
                if ikey:
                    for ext in (".png", ".jpg", ".jpeg", ".webp"):
                        fp = art_dir / f"{ikey}{ext}"
                        if fp.is_file():
                            embedded_assets[f"indoor_{ikey}{ext}"] = fp.read_bytes()
                            break
        bundle = WorldBundle(
            world=world,
            places=self.storage.list_places(world.world_id),
            indoor_spaces=indoor_spaces,
            edges=self.storage.list_edges(world.world_id),
            initial_presence=presence.to_dict(),
            sample_logs=self.storage.list_journey_logs(world.world_id, limit=50),
            sample_photos=self.storage.list_photo_pins(world.world_id, limit=50),
            sample_memories=self.storage.list_place_memories(world.world_id, limit=50, role_id=world.role_id),
            embedded_assets=embedded_assets,
        )
        filename, raw_bytes = self.worldpack_mgr.export_worldpack_bytes(bundle)
        if fmt == "bytes":
            return {"filename": filename, "bytes": raw_bytes}
        return {
            "filename": filename,
            "base64": base64.b64encode(raw_bytes).decode("ascii"),
            "size_bytes": len(raw_bytes),
        }

    def import_worldpack(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        role_id = str(payload.get("role_id") or self.config.get("default_role_id") or DEFAULT_ROLE_ID)
        raw_bytes = payload.get("raw_bytes")
        if isinstance(raw_bytes, (bytes, bytearray)):
            bundle = self.worldpack_mgr.import_worldpack_bytes(bytes(raw_bytes), override_role_id=role_id)
        else:
            b64 = str(payload.get("base64") or "")
            bundle = self.worldpack_mgr.import_worldpack_base64(b64, override_role_id=role_id)
        if bundle.embedded_assets:
            art_dir = self.data_dir / "map_art"
            art_dir.mkdir(parents=True, exist_ok=True)
            for fname, data in bundle.embedded_assets.items():
                stem = Path(fname).stem
                ext = Path(fname).suffix.lower() or ".png"
                clean_key = stem.removeprefix("world_map_").removeprefix("indoor_")
                if clean_key and ext in (".png", ".jpg", ".jpeg", ".webp"):
                    (art_dir / f"{clean_key}{ext}").write_bytes(data)
        world = self._install_bundle(bundle, activate_role_id=role_id)
        self.storage.save_setting("world_customized", True)
        return {
            "world": world.to_dict(),
            "imported_places": len(bundle.places),
            "imported_indoor": len(bundle.indoor_spaces),
            "imported_assets": len(bundle.embedded_assets or {}),
        }
