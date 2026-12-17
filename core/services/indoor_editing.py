"""Indoor sub-helper: indoor space synthesis, floorplans, layout updates & AI remodel.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .. import diagnostics
from ..floorplan import describe_changes, layout_signature
from ..indoor_3d_schema import MAX_HISTORY_REVISIONS_PER_SPACE, compact_space_snapshot
from ..indoor_archetypes import maybe_upgrade_legacy_archetype_space, synthesize_archetype_indoor_space
from ..indoor_drafts import apply_draft, apply_room_patch, check_layout_revision, clean_furniture, fit_starter_room
from ..world_snapshots import capture_world_snapshot
from ..storage import normalize_revision_thumbnail_b64
from ..world_models import (
    VALID_FLOORING_MATERIALS,
    VALID_MOBILE_BASE_KINDS,
    IndoorCanvas,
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
from .role_scope import role_scoped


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
        if indoor and (indoor.world_id != world_id or indoor.place_id != place.place_id):
            return None
        if indoor is not None:
            return indoor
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
        activity: Mapping[str, Any] | None = None,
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
                    or (not active_space_id and sp.space_id == getattr(places_by_id.get(presence.current_place_id), 'indoor_space_id', ''))
                )
            )
            eff_room_id = (
                active_room_id
                if (sp_present and active_room_id and sp.find_room(active_room_id) is not None)
                else (sp.rooms[0].room_id if (sp_present and sp.rooms) else None)
            )
            sp_place = places_by_id.get(sp.place_id)
            d["companion_present"] = sp_present
            if (sp_present and activity and activity.get("lighting")
                    and activity["space_id"] == sp.space_id and activity["layout_rev"] == sp.layout_rev
                    and activity["room_id"] == eff_room_id):
                d["effective_lighting"] = {**sp.lighting, **activity["lighting"]}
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
            existing = self.storage.require_indoor_space(target_place.indoor_space_id, world.world_id, target_place.place_id)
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
        space_id: str | None = None,
        base_rev: int | None = None,
        mode: str = "append",
    ) -> dict[str, Any]:
        """Create a new layout or propose a versioned change to an existing one."""
        return await self.update_indoor_space({
            "action": "design_floorplan", "mode": mode, "space_name": space_name, "rooms": rooms_spec,
            "description": description, "place_id": place_id, "place_name": place_name,
            "role_id": role_id, "world_id": world_id, "space_id": space_id,
            **({"base_rev": base_rev} if base_rev is not None else {}),
        }, _tool=True)

    def _propose_layout(self, target, before, draft, mode):
        changes = describe_changes(before, draft)
        if not changes and before.to_dict() == draft.to_dict():
            raise ValueError("本次设计没有改变当前布局。")
        draft.layout_rev = before.layout_rev + 1
        label = {
            "append": f"新增 {len(draft.rooms) - len(before.rooms)} 间房",
            "update": "修改房间", "rebuild": "整屋重建",
        }.get(mode, "调整户型")
        summary = f"「{draft.name}」{label}，房间 {len(before.rooms)} → {len(draft.rooms)} 间"
        proposal = self.storage.create_indoor_proposal({
            "proposal_id": new_id("prop"), "space_id": before.space_id, "place_id": target.place_id,
            "world_id": before.world_id, "room_id": before.rooms[0].room_id if before.rooms else "",
            "base_rev": before.layout_rev, "actor": "bot", "summary": summary,
            "diff_summary": changes or [summary], "narration": "请核对户型预览，批准后才会修改。",
            "ops": [{"op": "design_floorplan", "mode": mode, "base_signature": layout_signature(before, target)}],
            "preview_space": draft.to_dict(),
        })
        return {
            "ok": True, "applied": False, "preview_only": True, "pending_proposal": proposal,
            "world_id": before.world_id, "place_id": target.place_id, "place_name": target.name,
            "space_id": before.space_id, "layout_rev": before.layout_rev, "room_count": len(draft.rooms),
            "indoor_space": {**proposal["preview_space"], "designed_by": "character"},
            "message": f"已生成预览，尚未应用。{summary}。请在室内装修提案中确认。",
        }

    def _approved_layout(self, proposal, current, target):
        latest = self.storage.get_indoor_proposal(proposal["proposal_id"])
        if (latest != proposal or latest["status"] != "pending" or latest["base_rev"] != current.layout_rev
                or latest["ops"][0].get("base_signature") != layout_signature(current, target)):
            return None
        draft = IndoorSpace.from_dict(latest["preview_space"])
        if ((draft.space_id, draft.world_id, draft.place_id, draft.layout_rev)
                != (current.space_id, current.world_id, current.place_id, current.layout_rev + 1)):
            raise ValueError("提案与目标不一致，请重新预览。")
        return draft

    def _room_target(
        self, payload: Mapping[str, Any], *, allow_empty: bool = False, navigation: bool = False,
    ):
        """Resolve only the selected active world. Never provision a space on read."""
        rid = self.resolve_canonical_role_id(payload.get("role_id") or self._scoped_role_id())
        active = self.storage.get_presence(rid)
        world = self.storage.get_world(active.world_id) if active else None
        if not world or world.role_id != rid or (payload.get("world_id") and payload["world_id"] != world.world_id):
            raise ValueError("当前世界已切换，请刷新后重试。")
        if self._normalize_scope(payload) != "private" or (not navigation and not self.private_owner(rid)):
            raise ValueError("请在本人的私人窗口编辑户型。")
        sid = str(payload.get("space_id") or "").strip()
        pid = str(payload.get("place_id") or "").strip()
        if sid and not pid:
            pid = self.storage.require_indoor_space(sid, world.world_id).place_id
        current = self.storage.get_place(world.world_id, active.current_place_id)
        target = self._resolve_place_by_id_or_name(
            world.world_id, place_id=pid, place_name=payload.get("place_name"), fallback=current
        )
        if not target or not current:
            raise ValueError("地点已变更，请重新选择。")
        if target.indoor_space_id:
            space = self.storage.require_indoor_space(target.indoor_space_id, world.world_id, target.place_id)
            revision = space.layout_rev
        elif allow_empty:
            if any(sp.place_id == target.place_id for sp in self.storage.list_indoor_spaces(world.world_id)):
                raise ValueError("地标与原户型的关联已变化，请重新选择。")
            space = synthesize_archetype_indoor_space(target, world_id=world.world_id, theme_id=world.theme_id)
            revision = 0
        else:
            raise ValueError("当前地点尚未保存户型。")
        if sid and sid != space.space_id:
            raise ValueError("室内空间与当前地标不匹配，请重新选择。")
        check_layout_revision(payload, revision)
        return world, active, current, target, space, revision

    @staticmethod
    def _edit_layout(space: IndoorSpace, action: str, payload: Mapping[str, Any]) -> None:
        if action == "add_floor":
            fid = str(payload.get("floor_id") or "").strip()
            if not fid:
                fid = next(f"F{i}" for i in range(1, len(space.floors) + 2) if not space.find_floor(f"F{i}"))
            if space.find_floor(fid):
                raise ValueError("楼层编号已存在，请使用新编号。")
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
                fit_starter_room(starter, space.viewbox)
                fl.rooms.append(starter)
                space._sync_floors_and_rooms(prefer_floors=True)

        elif action == "move_room_floor":
            room_id = str(payload.get("room_id") or "").strip()
            target_floor_id = str(payload.get("target_floor_id") or "").strip()
            if not room_id or not target_floor_id:
                raise ValueError("缺少 room_id 或 target_floor_id。")
            if not space.find_floor(target_floor_id):
                raise ValueError("目标楼层不存在，请先新增楼层。")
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
            rm.furniture = clean_furniture(rm, raw_furn)

        elif action == "add_room":
            fid = str(payload.get("floor_id") or (space.floors[0].floor_id if space.floors else "F1")).strip()
            fl = space.find_floor(fid)
            if fl is None:
                raise ValueError("目标楼层不存在，请先新增楼层。")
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
            fit_starter_room(new_room, space.viewbox)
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
            if any(not isinstance(fid, str) or fid not in by_id for fid in order) or len(set(order)) != len(order):
                raise ValueError("楼层排序含有重复或失效的编号。")
            reordered = [by_id[fid] for fid in order]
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
            apply_room_patch(rm, payload, IndoorCanvas.parse(space.viewbox, strict=True))
            tgt_fid = str(payload.get("floor_id") or rm.floor_id).strip()
            if not space.find_floor(tgt_fid):
                raise ValueError("目标楼层不存在，请先新增楼层。")
            if tgt_fid != rm.floor_id:
                space.move_room_to_floor(rm.room_id, tgt_fid)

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
            apply_draft(space, payload)
        else:
            raise ValueError(f"不支持的室内工坊操作：{action or 'empty'}")

    @role_scoped
    async def update_indoor_space(
        self, payload: Mapping[str, Any], *, _tool: bool = False, _proposal: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate and persist the selected layout, its history and current room together."""
        scope = self._normalize_scope(payload)
        action = str(payload.get("action") or ("save_draft" if "floors" in payload else "")).strip().lower()
        design = _tool and action == "design_floorplan"
        create = design or (action == "save_draft" and str(payload.get("base_rev")) == "0" and bool(payload.get("place_id")))

        def _save_and_list_sync():
            with self.storage.transaction():
                world, active, current, target, space, revision = self._room_target(payload, allow_empty=create)
                previous = compact_space_snapshot(space) if revision else None
                if _proposal:
                    space = self._approved_layout(_proposal, space, target)
                    if space is None:
                        return {"ok": False, "applied": False, "conflict": True, "current_rev": revision,
                                "message": "提案或户型已变化，请重新预览。"}
                elif design:
                    space = design_floorplan_rooms(
                        str(payload.get("space_name") or ("" if revision else target.name)), payload["rooms"],
                        description=str(payload.get("description") or ""), existing_space=space if revision else None,
                        world_id=world.world_id, place_id=target.place_id, theme=world.theme_id,
                        mode=str(payload.get("mode") or "append").strip().lower(),
                    )
                else:
                    self._edit_layout(space, action, payload)
                if _tool:
                    space.assign_legacy_item_ids()
                if _tool and previous:
                    mode = str(payload.get("mode") or "append").strip().lower() if design else action
                    return self._propose_layout(target, IndoorSpace.from_dict(previous), space, mode)
                rollback_id = ""
                if revision and (_proposal or (action == "save_draft" and "floors" in payload)):
                    snap = capture_world_snapshot(
                        self, role_id=world.role_id, world_id=world.world_id, slot_kind="auto_pre_remodel",
                        name=f"保存「{space.name}」前自动回档点",
                    )
                    rollback_id = snap["snapshot_id"]
                if previous and not self.storage.get_indoor_revision(space.space_id, revision):
                    self.storage.save_indoor_revision(
                        space_id=space.space_id, layout_rev=revision, snapshot=previous,
                        summary="编辑前布局", max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                    )
                space.layout_rev = revision + 1
                self.storage.upsert_indoor_space(
                    space, designed_by="character" if _proposal or _tool else "user",
                    origin_kind="llm_designed" if _tool and not revision else None,
                )
                if not revision:
                    target = replace(target, indoor_space_id=space.space_id, indoor_or_outdoor="indoor")
                    self.storage.upsert_place(target)
                self.storage.save_indoor_revision(
                    space_id=space.space_id, layout_rev=space.layout_rev, snapshot=compact_space_snapshot(space),
                    summary=_proposal["summary"] if _proposal else "保存户型编辑",
                    actor="bot" if _proposal or _tool else "user", max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                    thumbnail_b64=normalize_revision_thumbnail_b64(payload.get("thumbnail_b64")),
                )
                if _proposal:
                    decided = self.storage.update_indoor_proposal_status(_proposal["proposal_id"], "approved")
                    if not decided or decided["status"] != "approved":
                        raise ValueError("提案状态已变化，未更新布局。")
                if current.place_id == target.place_id:
                    current = target
                    if not active.transit and not space.find_room(active.room_id) and space.rooms:
                        active = self.storage.upsert_presence(
                            replace(active, room_id=space.rooms[0].room_id, updated_at=utc_now_iso())
                        )
                spaces = self.storage.list_indoor_spaces(world.world_id)
                places = self.storage.list_places(world.world_id)
                return world, active, current, target, space, rollback_id, spaces, places

        result = await asyncio.to_thread(_save_and_list_sync)
        if isinstance(result, dict):
            if proposal := result.get("pending_proposal"):
                self._schedule_broadcast("room_proposal_created", {
                    "space_id": proposal["space_id"], "room_id": proposal["room_id"],
                    "proposal": proposal, "actor": "bot", "narration": proposal["narration"],
                })
            return result
        world, presence, current_place, target, space, rollback_id, all_spaces, places = result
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
            "role_id": world.role_id,
            "world_id": world.world_id,
            "place_id": space.place_id,
            "space_id": space.space_id,
            "layout_rev": space.layout_rev,
            "ok": True, "applied": True, "preview_only": False,
            "room_count": len(space.rooms), "place_name": target.name,
            "rollback_snapshot_id": rollback_id,
            "indoor_space": enriched_cur,
            "indoor_spaces": enriched_spaces,
            "scene_snapshot": snapshot.to_dict(),
        }

    @role_scoped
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

        world, _, _, target, base_space, revision = await asyncio.to_thread(
            self._room_target, payload, allow_empty=True
        )
        draft = IndoorSpace.from_dict(base_space.to_dict())

        sys_p = (
            "你是室内建筑平面图设计师。根据用户的一句话改造要求，修改给定 IndoorSpace 的 JSON 方案。"
            f"严格保持 viewBox={draft.viewbox!r}，所有房间位于画布内，避免重叠。保留未变动房间和家具编号。"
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
            diagnostics.logger.debug("AI indoor remodel LLM call failed: %s", type(exc).__name__)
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

        try:
            apply_draft(draft, parsed)
        except ValueError as exc:
            return {"ok": False, "reason": "invalid_layout", "message": str(exc),
                    "preview_only": True, "used_llm": True, "changes": []}
        changes = [str(c)[:80] for c in (parsed.get("changes") or [])[:6] if str(c).strip()]
        summary = str(parsed.get("summary") or "已生成 AI 户型改造预览方案").strip()[:120]

        check = {"role_id": world.role_id, "world_id": world.world_id, "place_id": target.place_id,
                 "space_id": base_space.space_id, "base_rev": revision}
        await asyncio.to_thread(self._room_target, check, allow_empty=not revision)
        return {
            "ok": True,
            "preview_only": True,
            "used_llm": True,
            "summary": summary,
            "changes": changes or [summary],
            **check,
            "draft_space": draft.to_dict(),
        }
