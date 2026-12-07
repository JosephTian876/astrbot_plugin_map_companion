"""Indoor sub-helper: indoor space synthesis, floorplans, layout updates & AI remodel.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import logging

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..indoor_3d_schema import MAX_HISTORY_REVISIONS_PER_SPACE, compact_space_snapshot
from ..indoor_archetypes import maybe_upgrade_legacy_archetype_space, synthesize_archetype_indoor_space
from ..world_snapshots import capture_world_snapshot
from ..storage import normalize_revision_thumbnail_b64
from ..world_models import (
    VALID_FLOORING_MATERIALS,
    VALID_MOBILE_BASE_KINDS,
    FloorSpec,
    IndoorSpace,
    PlaceNode,
    PresenceState,
    RoomSpec,
    SceneSnapshot,
    new_id,
    utc_now_iso,
)
from ..world_generator import design_floorplan_rooms, extract_json_object
from .common import AI_INDOOR_REMODEL_LLM_TIMEOUT_S
from .base import MapServiceBase

logger = logging.getLogger(__name__)


class IndoorEditingMixin(MapServiceBase):
    """Indoor sub-helper: indoor space synthesis, floorplans, layout updates & AI remodel."""

    def _maybe_upgrade_legacy_archetype_space(
        self,
        space: IndoorSpace | None,
        *,
        place: PlaceNode | None = None,
    ) -> IndoorSpace | None:
        """Auto-upgrade an untouched pre-v3.3.0 archetype IndoorSpace in-place and persist it."""
        if space is None:
            return None
        target_place = place
        if target_place is None and space.world_id and space.place_id:
            target_place = self.storage.get_place(space.world_id, space.place_id)
        upgraded = maybe_upgrade_legacy_archetype_space(space, target_place)
        if upgraded is None:
            return space
        self.storage.upsert_indoor_space(
            upgraded,
            origin_kind="archetype",
            archetype=str(getattr(upgraded, "archetype", "") or ""),
            designed_by="system",
        )
        return upgraded

    def _upgrade_legacy_archetype_spaces(
        self,
        spaces: list[IndoorSpace],
        *,
        places: list[PlaceNode] | None = None,
    ) -> list[IndoorSpace]:
        places_by_id = {p.place_id: p for p in (places or [])}
        return [
            self._maybe_upgrade_legacy_archetype_space(sp, place=places_by_id.get(sp.place_id)) or sp
            for sp in spaces
        ]

    def _resolve_indoor_for_place(self, world_id: str, place: PlaceNode) -> IndoorSpace | None:
        indoor = self.storage.get_indoor_space(place.indoor_space_id) if place.indoor_space_id else None
        if indoor is not None:
            return self._maybe_upgrade_legacy_archetype_space(indoor, place=place)
        # Optional mobile base (campervan / yacht / airship / touring RV) stays accessible everywhere
        for sp in self.storage.list_indoor_spaces(world_id):
            if sp.is_mobile_base:
                return sp
        return None

    def _serialize_indoor_spaces_with_presence(
        self,
        indoor_spaces: list[IndoorSpace],
        *,
        places: list[PlaceNode],
        presence: PresenceState,
        snapshot: SceneSnapshot,
    ) -> list[dict[str, Any]]:
        """Serialize every IndoorSpace with strict per-space/floor/room ``companion_present`` booleans."""
        is_commuting = presence.state == "commuting" or bool(presence.transit)
        active_space_id = None if is_commuting else snapshot.indoor_space_id
        active_room_id = None if is_commuting else (snapshot.room_id or presence.room_id)
        places_by_id = {p.place_id: p for p in places}
        out: list[dict[str, Any]] = []
        for sp in indoor_spaces:
            d = sp.to_dict()
            sp_present = bool(
                not is_commuting
                and (
                    (active_space_id and sp.space_id == active_space_id)
                    or (sp.place_id and sp.place_id == presence.current_place_id)
                )
            )
            eff_room_id = (
                active_room_id
                if (sp_present and active_room_id and sp.find_room(active_room_id) is not None)
                else (sp.rooms[0].room_id if (sp_present and sp.rooms) else None)
            )
            sp_place = places_by_id.get(sp.place_id)
            d["companion_present"] = sp_present
            d["place_city"] = sp_place.city if sp_place else ""
            d["place_name"] = sp_place.name if sp_place else ""
            d["origin_kind"] = str(getattr(sp, "origin_kind", "") or "seeded")
            d["archetype"] = str(getattr(sp, "archetype", "") or "")
            d["designed_by"] = str(getattr(sp, "designed_by", "") or "system")
            for rm in d.get("rooms") or []:
                if isinstance(rm, dict):
                    rm["companion_present"] = bool(sp_present and rm.get("room_id") == eff_room_id)
            for fl in d.get("floors") or []:
                if not isinstance(fl, dict):
                    continue
                fl_rooms = fl.get("rooms") or []
                fl_present = False
                for rm in fl_rooms:
                    if isinstance(rm, dict):
                        rm_p = bool(sp_present and rm.get("room_id") == eff_room_id)
                        rm["companion_present"] = rm_p
                        if rm_p:
                            fl_present = True
                fl["companion_present"] = fl_present
            out.append(d)
        return out

    def ensure_place_indoor_space(
        self,
        place_id: str | None = None,
        *,
        world_id: str | None = None,
        role_id: str | None = None,
        place_name: str | None = None,
        use_llm: bool = False,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Return existing IndoorSpace for ``place_id`` or deterministically synthesize & persist one (<5ms, 0 tokens)."""
        _, world, presence, current_place = self.resolve_active_context(role_id=role_id, world_id=world_id)
        target_place = self._resolve_place_by_id_or_name(
            world.world_id,
            place_id=place_id,
            place_name=place_name,
            fallback=current_place,
        )
        if target_place is None:
            raise ValueError("未找到目标地标，无法展开室内平面图。")

        existing: IndoorSpace | None = None
        if target_place.indoor_space_id:
            existing = self.storage.get_indoor_space(target_place.indoor_space_id)
        if existing is None:
            for sp in self.storage.list_indoor_spaces(world.world_id):
                if sp.place_id == target_place.place_id:
                    existing = sp
                    break

        created = False
        if existing is not None:
            space = self._maybe_upgrade_legacy_archetype_space(existing, place=target_place) or existing
            if target_place.indoor_space_id != space.space_id:
                target_place = replace(target_place, indoor_space_id=space.space_id, indoor_or_outdoor="indoor")
                self.storage.upsert_place(target_place)
        else:
            space = synthesize_archetype_indoor_space(
                target_place,
                world_id=world.world_id,
                theme_id=world.theme_id,
            )
            self.storage.upsert_indoor_space(
                space,
                origin_kind=str(getattr(space, "origin_kind", "archetype") or "archetype"),
                archetype=str(getattr(space, "archetype", "") or ""),
                designed_by="system",
            )
            target_place = replace(target_place, indoor_space_id=space.space_id, indoor_or_outdoor="indoor")
            self.storage.upsert_place(target_place)
            created = True

        if presence.current_place_id == target_place.place_id and not presence.room_id and space.rooms:
            presence = self.storage.upsert_presence(
                replace(
                    presence,
                    room_id=space.rooms[0].room_id,
                    updated_at=utc_now_iso(),
                )
            )

        places = self.storage.list_places(world.world_id)
        all_spaces = self.storage.list_indoor_spaces(world.world_id)
        snap = self._build_snapshot_sync(
            world=world,
            presence=presence,
            place=self.storage.get_place(world.world_id, presence.current_place_id) or target_place,
            scope_kind=scope,
        )
        enriched_spaces = self._serialize_indoor_spaces_with_presence(
            all_spaces, places=places, presence=presence, snapshot=snap
        )
        enriched_target = next((s for s in enriched_spaces if s["space_id"] == space.space_id), space.to_dict())
        if created:
            self._schedule_broadcast(
                "scene_update",
                {
                    "indoor_space": enriched_target,
                    "indoor_spaces": enriched_spaces,
                    "places": [p.to_dict() for p in places],
                    "scene_snapshot": snap.to_dict(),
                },
            )
        return {
            "ok": True,
            "created": created,
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "archetype": str(getattr(space, "archetype", "") or ""),
            "indoor_space": enriched_target,
            "indoor_spaces": enriched_spaces,
            "place": target_place.to_dict(),
            "places": [p.to_dict() for p in places],
            "scene_snapshot": snap.to_dict(),
        }

    async def design_indoor_floorplan(
        self,
        *,
        space_name: str,
        rooms_spec: list[dict[str, Any]] | str,
        description: str = "",
        role_id: str | None = None,
        world_id: str | None = None,
        place_id: str | None = None,
        place_name: str | None = None,
        designed_by: str = "character",
    ) -> dict[str, Any]:
        """Build or update an indoor floorplan dynamically (used by AI LLM tool & Studio)."""
        parsed_rooms: Any = rooms_spec
        if isinstance(rooms_spec, str):
            parsed_rooms = json.loads(rooms_spec)
        if not isinstance(parsed_rooms, list) or not parsed_rooms:
            raise ValueError("房间布局不能为空，请提供至少 1 个房间。")

        def _design_sync():
            _, w, pres, cur_pl = self.resolve_active_context(role_id=role_id, world_id=world_id)
            t_place = self._resolve_place_by_id_or_name(
                w.world_id,
                place_id=place_id,
                place_name=place_name,
                fallback=cur_pl,
            ) or cur_pl
            existing_space = (
                self.storage.get_indoor_space(t_place.indoor_space_id) if t_place.indoor_space_id else None
            )
            sp = design_floorplan_rooms(
                space_name=space_name or (existing_space.name if existing_space else t_place.name),
                rooms_input=parsed_rooms,
                description=description or (existing_space.subtitle if existing_space else ""),
                existing_space=existing_space,
                world_id=w.world_id,
                place_id=t_place.place_id,
                theme=w.theme_id,
            )
            with self.storage.transaction():
                self.storage.upsert_indoor_space(
                    sp,
                    origin_kind="llm_designed",
                    designed_by=str(designed_by or "character"),
                )
                if t_place.indoor_space_id != sp.space_id:
                    t_place = replace(t_place, indoor_space_id=sp.space_id, indoor_or_outdoor="indoor")
                    self.storage.upsert_place(t_place)
                if pres.current_place_id == t_place.place_id and sp.rooms:
                    pres = self.storage.upsert_presence(
                        replace(
                            pres,
                            room_id=sp.rooms[0].room_id,
                            status_line=sp.rooms[0].ambient_text or f"来到了全新布置的{sp.name}。",
                            updated_at=utc_now_iso(),
                        )
                    )
            return w, pres, t_place, sp

        world, presence, target_place, space = await asyncio.to_thread(_design_sync)
        snap = await self._build_snapshot_async(world=world, presence=presence, place=target_place)
        places, all_spaces = await asyncio.to_thread(
            lambda: (self.storage.list_places(world.world_id), self.storage.list_indoor_spaces(world.world_id))
        )
        enriched_spaces = self._serialize_indoor_spaces_with_presence(
            all_spaces, places=places, presence=presence, snapshot=snap
        )
        enriched_target = next(
            (s for s in enriched_spaces if s["space_id"] == space.space_id),
            {
                **space.to_dict(),
                "origin_kind": "llm_designed",
                "archetype": str(getattr(space, "archetype", "") or ""),
                "designed_by": str(designed_by or "character"),
            },
        )
        self._schedule_broadcast(
            "scene_update",
            {
                "scene_snapshot": snap.to_dict(),
                "indoor_space": enriched_target,
                "indoor_spaces": enriched_spaces,
                "places": [p.to_dict() for p in places],
            },
        )
        return {
            "indoor_space": enriched_target,
            "indoor_spaces": enriched_spaces,
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "room_count": len(space.rooms),
        }

    async def update_indoor_space(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Mutate an IndoorSpace: floors, cross-floor room move, mobile base, room flooring, or room furniture."""
        scope = self._normalize_scope(payload)
        space_id = str(payload.get("space_id") or "").strip()
        place_id_req = str(payload.get("place_id") or "").strip()
        place_name_req = str(payload.get("place_name") or "").strip()

        def _load_target_space_sync():
            _, w, pres, cur_pl = self.resolve_active_context(
                payload.get("role_id"), payload.get("world_id")
            )
            sp = self.storage.get_indoor_space(space_id) if space_id else None
            if sp is None and (place_id_req or place_name_req):
                t_place = self._resolve_place_by_id_or_name(
                    w.world_id,
                    place_id=place_id_req or None,
                    place_name=place_name_req or None,
                    fallback=cur_pl,
                )
                if t_place is not None:
                    ensured = self.ensure_place_indoor_space(
                        t_place.place_id, world_id=w.world_id, role_id=w.role_id
                    )
                    sp = self.storage.get_indoor_space(ensured["indoor_space"]["space_id"])
            if sp is None:
                sp = self._resolve_indoor_for_place(w.world_id, cur_pl)
            if sp is None:
                ensured = self.ensure_place_indoor_space(
                    cur_pl.place_id, world_id=w.world_id, role_id=w.role_id
                )
                sp = self.storage.get_indoor_space(ensured["indoor_space"]["space_id"])
            return w, pres, cur_pl, sp

        world, presence, current_place, space = await asyncio.to_thread(_load_target_space_sync)
        if space is None:
            raise ValueError("当前世界尚未配置室内平面图。")

        action = str(payload.get("action") or "").strip().lower()

        if action == "add_floor":
            fid = str(payload.get("floor_id") or "").strip() or f"F{len(space.floors) + 1}"
            label = str(payload.get("label") or "").strip()
            raw_level = payload.get("level")
            level = int(raw_level) if raw_level not in (None, "") else None
            fl = space.add_floor(fid, label=label, level=level)
            # Optionally seed a starter room on the brand-new floor so it's immediately usable!
            if not fl.rooms and bool(payload.get("seed_room", True)):
                starter = RoomSpec.from_dict(
                    {
                        "room_id": new_id("room"),
                        "name": str(payload.get("room_name") or f"{fl.label}起居区"),
                        "kind": str(payload.get("room_kind") or "living"),
                        "floor_id": fl.floor_id,
                        "flooring": str(payload.get("flooring") or "oak_plank"),
                        "x": 48, "y": 54, "w": 544, "h": 340,
                        "door": {"x": 300, "y": 394, "orientation": "bottom", "radius": 28},
                        "windows": [{"x": 160, "y": 54, "w": 220, "side": "top"}],
                        "furniture": [
                            {"type": "rug", "label": "亚麻编织毯", "x": 196, "y": 152, "w": 180, "h": 110},
                            {"type": "sofa", "label": "暖调布艺沙发", "x": 212, "y": 106, "w": 148, "h": 40},
                        ],
                        "ambient_text": f"全新扩建的{fl.label}空间，随时可以自由搭配地板材质与软装家具。",
                        "role_anchor": {"x": 284, "y": 216},
                        "user_anchor": {"x": 360, "y": 230},
                    }
                )
                fl.rooms.append(starter)
                space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "move_room_floor":
            room_id = str(payload.get("room_id") or "").strip()
            target_floor_id = str(payload.get("target_floor_id") or "").strip()
            if not room_id or not target_floor_id:
                raise ValueError("缺少 room_id 或 target_floor_id。")
            if not space.move_room_to_floor(room_id, target_floor_id):
                raise ValueError(f"未找到房间：{room_id}")

        elif action == "set_mobile_base":
            space.is_mobile_base = bool(payload.get("is_mobile_base", False))
            raw_kind = str(payload.get("mobile_base_kind") or "").strip().lower()
            if raw_kind in VALID_MOBILE_BASE_KINDS:
                space.mobile_base_kind = raw_kind
            if "mobile_base_label" in payload:
                space.mobile_base_label = str(payload.get("mobile_base_label") or "").strip()[:48]

        elif action == "set_room_flooring":
            room_id = str(payload.get("room_id") or "").strip()
            flooring = str(payload.get("flooring") or "").strip().lower()
            if flooring not in VALID_FLOORING_MATERIALS:
                raise ValueError(f"不支持的地板材质：{flooring}")
            rm = space.find_room(room_id)
            if rm is None:
                raise ValueError(f"未找到房间：{room_id}")
            rm.flooring = flooring
            space._sync_floors_and_rooms()

        elif action == "update_room_furniture":
            room_id = str(payload.get("room_id") or "").strip()
            raw_furn = payload.get("furniture")
            if not isinstance(raw_furn, list):
                raise ValueError("furniture 必须为列表。")
            rm = space.find_room(room_id)
            if rm is None:
                raise ValueError(f"未找到房间：{room_id}")
            cleaned: list[dict[str, Any]] = []
            for item in raw_furn[:40]:
                if not isinstance(item, Mapping):
                    continue
                f_type = str(item.get("type") or "desk").strip().lower()
                fx = max(rm.x + 4.0, min(rm.x + rm.w - 16.0, float(item.get("x", rm.x + 12.0))))
                fy = max(rm.y + 4.0, min(rm.y + rm.h - 16.0, float(item.get("y", rm.y + 12.0))))
                fw = max(14.0, min(rm.w - 8.0, float(item.get("w", 48.0))))
                fh = max(14.0, min(rm.h - 8.0, float(item.get("h", 36.0))))
                fx = min(fx, rm.x + rm.w - fw - 4.0)
                fy = min(fy, rm.y + rm.h - fh - 4.0)
                rot = (int(item.get("rotation", 0) or 0) // 90 * 90) % 360
                cleaned.append({
                    "type": f_type,
                    "label": str(item.get("label") or f_type)[:32],
                    "x": round(max(rm.x + 4.0, fx), 1),
                    "y": round(max(rm.y + 4.0, fy), 1),
                    "w": round(fw, 1),
                    "h": round(fh, 1),
                    "rotation": rot,
                })
            rm.furniture = cleaned
            space._sync_floors_and_rooms()

        elif action == "add_room":
            fid = str(payload.get("floor_id") or (space.floors[0].floor_id if space.floors else "F1")).strip()
            fl = space.find_floor(fid) or space.add_floor(fid)
            rm_name = str(payload.get("name") or "新房间").strip()[:24]
            rm_kind = str(payload.get("kind") or "living").strip().lower()
            rm_flooring = str(payload.get("flooring") or "oak_plank").strip().lower()
            idx = len(fl.rooms)
            col = idx % 2
            row = (idx // 2) % 2
            rx = 36.0 + col * 284.0
            ry = 46.0 + row * 178.0
            new_room = RoomSpec.from_dict(
                {
                    "room_id": new_id("room"),
                    "name": rm_name,
                    "kind": rm_kind,
                    "floor_id": fl.floor_id,
                    "flooring": rm_flooring,
                    "x": rx, "y": ry, "w": 284.0, "h": 178.0,
                    "door": {"x": rx + 142.0, "y": ry + 178.0, "orientation": "bottom", "radius": 26},
                    "windows": [{"x": rx + 64.0, "y": ry, "w": 116.0, "side": "top"}],
                    "furniture": [],
                    "ambient_text": f"新布置好的{rm_name}，可以按喜好挑选地板与家具。",
                    "role_anchor": {"x": rx + 142.0, "y": ry + 96.0},
                    "user_anchor": {"x": rx + 196.0, "y": ry + 110.0},
                }
            )
            fl.rooms.append(new_room)
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "rename_floor":
            fid = str(payload.get("floor_id") or "").strip()
            new_label = str(payload.get("label") or "").strip()[:32]
            fl = space.find_floor(fid)
            if fl is None or not new_label:
                raise ValueError("未找到楼层或楼层名称为空。")
            fl.label = new_label
            if payload.get("level") not in (None, ""):
                fl.level = int(payload["level"])
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "delete_floor":
            fid = str(payload.get("floor_id") or "").strip()
            if len(space.floors) <= 1:
                raise ValueError("至少需要保留一个楼层。")
            target_fl = space.find_floor(fid)
            if target_fl is None:
                raise ValueError(f"未找到楼层：{fid}")
            remaining = [f for f in space.floors if f.floor_id != fid]
            dest_fl = remaining[0]
            for rm in target_fl.rooms:
                rm.floor_id = dest_fl.floor_id
                dest_fl.rooms.append(rm)
            space.floors = remaining
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "reorder_floors":
            order = payload.get("floor_order")
            if not isinstance(order, list) or not order:
                raise ValueError("floor_order 必须为非空楼层 ID 列表。")
            by_id = {f.floor_id: f for f in space.floors}
            reordered = [by_id[fid] for fid in order if fid in by_id]
            for f in space.floors:
                if f not in reordered:
                    reordered.append(f)
            space.floors = reordered
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "update_room":
            room_id = str(payload.get("room_id") or "").strip()
            rm = space.find_room(room_id)
            if rm is None:
                raise ValueError(f"未找到房间：{room_id}")
            if "name" in payload and str(payload["name"]).strip():
                rm.name = str(payload["name"]).strip()[:28]
            if "kind" in payload and str(payload["kind"]).strip():
                rm.kind = str(payload["kind"]).strip().lower()[:24]
            if "ambient_text" in payload:
                rm.ambient_text = str(payload["ambient_text"] or "").strip()[:140]
            if "flooring" in payload:
                fl_val = str(payload["flooring"] or "").strip().lower()
                if fl_val in VALID_FLOORING_MATERIALS:
                    rm.flooring = fl_val
            if any(k in payload for k in ("x", "y", "w", "h")):
                nx = max(24.0, min(520.0, float(payload.get("x", rm.x))))
                ny = max(38.0, min(330.0, float(payload.get("y", rm.y))))
                nw = max(80.0, min(616.0 - nx, float(payload.get("w", rm.w))))
                nh = max(72.0, min(412.0 - ny, float(payload.get("h", rm.h))))
                rm.x, rm.y, rm.w, rm.h = round(nx, 1), round(ny, 1), round(nw, 1), round(nh, 1)
                rm.role_anchor = {"x": round(rm.x + rm.w * 0.5, 1), "y": round(rm.y + rm.h * 0.54, 1)}
            if isinstance(payload.get("door"), Mapping):
                rm.door = dict(payload["door"])
            if isinstance(payload.get("windows"), list):
                rm.windows = [dict(w) for w in payload["windows"][:6] if isinstance(w, Mapping)]
            if "floor_id" in payload and str(payload["floor_id"]).strip():
                tgt_fid = str(payload["floor_id"]).strip()
                if tgt_fid != rm.floor_id:
                    space.move_room_to_floor(rm.room_id, tgt_fid)
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "delete_room":
            room_id = str(payload.get("room_id") or "").strip()
            total_rooms = sum(len(f.rooms) for f in space.floors)
            if total_rooms <= 1:
                raise ValueError("每个室内空间至少需要保留 1 间房间。")
            removed = False
            for fl in space.floors:
                before = len(fl.rooms)
                fl.rooms = [r for r in fl.rooms if r.room_id != room_id]
                if len(fl.rooms) < before:
                    removed = True
            if not removed:
                raise ValueError(f"未找到房间：{room_id}")
            space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "save_draft":
            # Atomic batch draft save: floors, room geometry/name/kind/door/windows, anchors, flooring, furniture & mobile base
            vb_parts = str(space.viewbox or "0 0 640 440").strip().split()
            vb_w = float(vb_parts[2]) if len(vb_parts) >= 4 else 640.0
            vb_h = float(vb_parts[3]) if len(vb_parts) >= 4 else 440.0
            if isinstance(payload.get("floors"), list) and payload["floors"]:
                space.floors = [
                    FloorSpec.from_dict(fl, default_index=idx)
                    for idx, fl in enumerate(payload["floors"], 1)
                    if isinstance(fl, Mapping)
                ]
                space._sync_floors_and_rooms(prefer_floors=True)
            room_patches = payload.get("rooms")
            if isinstance(room_patches, list):
                for rp in room_patches:
                    if not isinstance(rp, Mapping):
                        continue
                    rid_p = str(rp.get("room_id") or "").strip()
                    rm = space.find_room(rid_p)
                    if rm is None:
                        continue
                    if "name" in rp and str(rp["name"]).strip():
                        rm.name = str(rp["name"]).strip()[:28]
                    if "kind" in rp and str(rp["kind"]).strip():
                        rm.kind = str(rp["kind"]).strip().lower()[:24]
                    if "ambient_text" in rp:
                        rm.ambient_text = str(rp["ambient_text"] or "").strip()[:140]
                    if any(k in rp for k in ("x", "y", "w", "h")):
                        nx = max(24.0, min(520.0, float(rp.get("x", rm.x))))
                        ny = max(38.0, min(330.0, float(rp.get("y", rm.y))))
                        nw = max(80.0, min(616.0 - nx, float(rp.get("w", rm.w))))
                        nh = max(72.0, min(412.0 - ny, float(rp.get("h", rm.h))))
                        rm.x, rm.y, rm.w, rm.h = round(nx, 1), round(ny, 1), round(nw, 1), round(nh, 1)
                    if isinstance(rp.get("door"), Mapping):
                        rm.door = dict(rp["door"])
                    if isinstance(rp.get("windows"), list):
                        rm.windows = [dict(w) for w in rp["windows"][:6] if isinstance(w, Mapping)]
                    if "flooring" in rp:
                        fl_val = str(rp.get("flooring") or "").strip().lower()
                        if fl_val in VALID_FLOORING_MATERIALS:
                            rm.flooring = fl_val
                    if isinstance(rp.get("anchor"), (list, tuple)) and len(rp["anchor"]) >= 2:
                        ax = round(max(0.03, min(0.97, float(rp["anchor"][0]))), 4)
                        ay = round(max(0.03, min(0.97, float(rp["anchor"][1]))), 4)
                        rm.anchor = [ax, ay]
                        rm.role_anchor = {"x": round(ax * vb_w, 2), "y": round(ay * vb_h, 2)}
                    if isinstance(rp.get("furniture"), list):
                        cleaned_f: list[dict[str, Any]] = []
                        for item in rp["furniture"][:40]:
                            if not isinstance(item, Mapping):
                                continue
                            f_type = str(item.get("type") or "desk").strip().lower()
                            fx = max(rm.x + 4.0, min(rm.x + rm.w - 16.0, float(item.get("x", rm.x + 12.0))))
                            fy = max(rm.y + 4.0, min(rm.y + rm.h - 16.0, float(item.get("y", rm.y + 12.0))))
                            fw = max(14.0, min(rm.w - 8.0, float(item.get("w", 48.0))))
                            fh = max(14.0, min(rm.h - 8.0, float(item.get("h", 36.0))))
                            fx = min(fx, rm.x + rm.w - fw - 4.0)
                            fy = min(fy, rm.y + rm.h - fh - 4.0)
                            rot = (int(item.get("rotation", 0) or 0) // 90 * 90) % 360
                            cleaned_f.append({
                                "type": f_type,
                                "label": str(item.get("label") or f_type)[:32],
                                "x": round(max(rm.x + 4.0, fx), 1),
                                "y": round(max(rm.y + 4.0, fy), 1),
                                "w": round(fw, 1),
                                "h": round(fh, 1),
                                "rotation": rot,
                            })
                        rm.furniture = cleaned_f
            if "is_mobile_base" in payload:
                space.is_mobile_base = bool(payload.get("is_mobile_base"))
            if "mobile_base_kind" in payload:
                mk = str(payload.get("mobile_base_kind") or "").strip().lower()
                if mk in VALID_MOBILE_BASE_KINDS:
                    space.mobile_base_kind = mk
            if "mobile_base_label" in payload:
                space.mobile_base_label = str(payload.get("mobile_base_label") or "").strip()[:48]
            space._sync_floors_and_rooms(prefer_floors=True)

        elif isinstance(payload.get("floors"), list):
            space.floors = [
                FloorSpec.from_dict(fl, default_index=idx)
                for idx, fl in enumerate(payload["floors"], 1)
                if isinstance(fl, Mapping)
            ]
            space._sync_floors_and_rooms(prefer_floors=True)
        else:
            raise ValueError(f"不支持的室内工坊操作：{action or 'empty'}")

        space.layout_rev = max(1, int(getattr(space, "layout_rev", 1) or 1)) + 1

        def _save_and_list_sync():
            self.storage.upsert_indoor_space(space)
            return self.storage.list_indoor_spaces(world.world_id), self.storage.list_places(world.world_id)

        all_spaces, places = await asyncio.to_thread(_save_and_list_sync)
        snapshot = await self._build_snapshot_async(
            world=world, presence=presence, place=current_place, scope_kind=scope
        )
        enriched_spaces = self._serialize_indoor_spaces_with_presence(
            all_spaces, places=places, presence=presence, snapshot=snapshot
        )
        enriched_cur = next((s for s in enriched_spaces if s["space_id"] == space.space_id), space.to_dict())
        self._schedule_broadcast(
            "indoor_layout_updated",
            {
                "space_id": space.space_id,
                "layout_rev": space.layout_rev,
                "action": action,
                "indoor_space": enriched_cur,
            },
        )
        self._schedule_broadcast(
            "scene_update",
            {
                "indoor_space": enriched_cur,
                "indoor_spaces": enriched_spaces,
                "scene_snapshot": snapshot.to_dict(),
            },
        )
        return {
            "indoor_space": enriched_cur,
            "indoor_spaces": enriched_spaces,
            "scene_snapshot": snapshot.to_dict(),
        }

    async def ai_remodel_indoor_space(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Generate a non-destructive Draft Preview remodel for an IndoorSpace from natural language.

        Requires a connected LLM callable; when unavailable or when the model fails to
        produce a valid floorplan JSON, returns an honest ``ok=False, reason="llm_unavailable"``
        response without mutating any state in storage.
        """
        instruction = str(payload.get("instruction") or payload.get("prompt") or "").strip()
        if not instruction:
            raise ValueError("请输入想改造的户型或软装想法，例如「把书房改成带落地窗的琴房，并在二楼加一间和风茶室」。")
        if not callable(self._llm_callable):
            return {
                "ok": False,
                "reason": "llm_unavailable",
                "preview_only": True,
                "used_llm": False,
                "message": "当前未连接可用的大语言模型，暂无法执行 AI 智能户型改造；请在设置中配置对话模型或使用手动户型编辑工具。",
                "summary": "当前未连接可用的大语言模型，暂无法生成 AI 改造方案。",
                "changes": [],
            }

        space_id = str(payload.get("space_id") or "").strip()
        place_id_req = str(payload.get("place_id") or "").strip()
        place_name_req = str(payload.get("place_name") or "").strip()

        def _load_remodel_base_readonly_sync():
            _, w, pres, cur_pl = self.resolve_active_context(
                payload.get("role_id"), payload.get("world_id")
            )
            b_space = self.storage.get_indoor_space(space_id) if space_id else None
            target_pl = cur_pl
            if b_space is None and (place_id_req or place_name_req):
                found_pl = self._resolve_place_by_id_or_name(
                    w.world_id,
                    place_id=place_id_req or None,
                    place_name=place_name_req or None,
                    fallback=cur_pl,
                )
                if found_pl is not None:
                    target_pl = found_pl
                    if found_pl.indoor_space_id:
                        b_space = self.storage.get_indoor_space(found_pl.indoor_space_id)
                    if b_space is None:
                        for sp in self.storage.list_indoor_spaces(w.world_id):
                            if sp.place_id == found_pl.place_id:
                                b_space = sp
                                break
            if b_space is None:
                b_space = self._resolve_indoor_for_place(w.world_id, target_pl)
            if b_space is None:
                b_space = synthesize_archetype_indoor_space(
                    target_pl,
                    world_id=w.world_id,
                    theme_id=w.theme_id,
                )
            return w, pres, target_pl, b_space

        world, _presence, _target_place, base_space = await asyncio.to_thread(_load_remodel_base_readonly_sync)
        draft = IndoorSpace.from_dict(base_space.to_dict())

        sys_p = (
            "你是室内建筑平面图设计师。根据用户的一句话改造要求，修改给定 IndoorSpace 的 JSON 方案。"
            "严格保持 viewBox='0 0 640 440'，所有房间 x∈[24,616], y∈[38,412] 且尽量不重叠。"
            "地板材质仅限 oak_plank/herringbone/tatami/slate_tile/terrazzo/woven_rug。"
            "家具 type 仅限 sofa/bed/desk/bookshelf/dining_table/kitchen_counter/armchair/plant/rug/piano/easel/tea_table/alchemy_desk/telescope/lamp/window，rotation 仅限 0/90/180/270。"
            "只输出 JSON 对象：{\"summary\": \"一句改造摘要\", \"changes\": [\"改动1\", ...], \"floors\": [...], \"is_mobile_base\": bool, \"mobile_base_kind\": str, \"mobile_base_label\": str}。"
        )
        usr_p = f"当前户型：{json.dumps(draft.to_dict(), ensure_ascii=False)}\n\n用户改造要求：{instruction}"
        remodel_timeout = float(AI_INDOOR_REMODEL_LLM_TIMEOUT_S)
        raw_cfg_timeout = (
            self.config.get("indoor_remodel_llm_timeout_seconds")
            if isinstance(self.config, Mapping)
            else None
        )
        if raw_cfg_timeout is not None and str(raw_cfg_timeout).strip() != "":
            try:
                val = float(raw_cfg_timeout)
                if val > 0:
                    remodel_timeout = max(5.0, min(300.0, val))
            except (TypeError, ValueError):
                pass

        try:
            raw_reply = await asyncio.wait_for(self._llm_callable(sys_p, usr_p), timeout=remodel_timeout)
            parsed = extract_json_object(str(raw_reply or ""))
        except Exception as exc:
            logger.debug("AI indoor remodel LLM call failed: %s", exc)
            return {
                "ok": False,
                "reason": "llm_unavailable",
                "preview_only": True,
                "used_llm": False,
                "message": "调用大语言模型生成户型方案失败，未对当前空间做任何改动，请稍后重试或使用手动编辑工具。",
                "summary": "大语言模型调用失败，未改动任何户型数据。",
                "changes": [],
            }

        if not (isinstance(parsed, Mapping) and isinstance(parsed.get("floors"), list) and parsed["floors"]):
            return {
                "ok": False,
                "reason": "llm_unavailable",
                "preview_only": True,
                "used_llm": False,
                "message": "大语言模型未返回有效的户型改造 JSON，未对当前空间做任何改动，请重试或改用手动编辑。",
                "summary": "未获得有效的 AI 改造方案，未改动任何户型数据。",
                "changes": [],
            }

        draft.floors = [
            FloorSpec.from_dict(fl, default_index=idx)
            for idx, fl in enumerate(parsed["floors"], 1)
            if isinstance(fl, Mapping)
        ]
        if "is_mobile_base" in parsed:
            draft.is_mobile_base = bool(parsed["is_mobile_base"])
        if "mobile_base_kind" in parsed:
            mb_kind = str(parsed.get("mobile_base_kind") or "").lower()
            if mb_kind in VALID_MOBILE_BASE_KINDS:
                draft.mobile_base_kind = mb_kind
        if parsed.get("mobile_base_label"):
            draft.mobile_base_label = str(parsed["mobile_base_label"])[:48]
        draft._sync_floors_and_rooms(prefer_floors=True)
        changes = [str(c)[:80] for c in (parsed.get("changes") or [])[:6] if str(c).strip()]
        summary = str(parsed.get("summary") or "已生成 AI 户型改造预览方案").strip()[:120]

        def _capture_pre_remodel_snapshot_sync() -> str:
            try:
                snap = capture_world_snapshot(
                    self,
                    role_id=world.role_id,
                    world_id=world.world_id,
                    slot_kind="auto_pre_remodel",
                    name=f"AI 改造「{base_space.name}」前自动回档点",
                )
                return str(snap.get("snapshot_id") or "")
            except Exception:
                return ""

        rollback_id = await asyncio.to_thread(_capture_pre_remodel_snapshot_sync)
        return {
            "ok": True,
            "preview_only": True,
            "used_llm": True,
            "summary": summary,
            "changes": changes or [summary],
            "rollback_snapshot_id": rollback_id,
            "draft_space": draft.to_dict(),
        }
