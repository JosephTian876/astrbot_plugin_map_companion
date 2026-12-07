"""Zero-Destructive World Template Sandbox Preview, Multi-Slot Profiles & Atomic Rollback.

Pure ``core/`` module (ZERO AstrBot imports):
- ``preview_world_template``: 100% read-only template inspection (ZERO SQLite writes!)
- ``capture_world_snapshot``: atomic snapshot capture (manual multi-slot profiles &
  20-slot ``auto_pre_*`` ring buffer before any destructive world/indoor mutation)
- ``restore_world_snapshot``: 1-click full rollback (captures ``auto_pre_restore`` safety
  snapshot first, then restores exact world, places, indoor spaces, routes, presence & theme)
- ``apply_world_template_safe``: explicit 3-mode template application
  (``new_profile`` [safe default] | ``indoor_only`` | ``switch_world``)
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from uuid import uuid4

from .world_models import (
    DEFAULT_ROLE_ID,
    DEFAULT_ROLE_NAME,
    IndoorSpace,
    PlaceNode,
    PresenceState,
    TransitEdge,
    World,
    new_id,
)
from .worldpack import WorldBundle

AUTO_SNAPSHOT_RING_BUFFER: int = 20


def preview_world_template(service: Any, template_id: str) -> dict[str, Any]:
    """100% read-only preview of a built-in WorldPack template (ZERO SQLite writes)."""
    tid = str(template_id or "").strip()
    if not tid:
        raise ValueError("请指定要预览的世界模板 ID。")
    bundle = service.worldpack_mgr.load_preset(tid)
    places_d = [p.to_dict() for p in bundle.places]
    edges_d = [e.to_dict() for e in bundle.edges]
    spaces_d = [s.to_dict() for s in bundle.indoor_spaces]
    rooms_flat: list[dict[str, Any]] = []
    for sp in bundle.indoor_spaces:
        for rm in sp.rooms:
            rooms_flat.append(
                {
                    "space_id": sp.space_id,
                    "space_name": sp.name,
                    "room_id": rm.room_id,
                    "name": rm.name,
                    "kind": rm.kind,
                    "floor_id": rm.floor_id,
                    "flooring": rm.flooring,
                    "furniture_count": len(rm.furniture or []),
                }
            )
    return {
        "template_id": tid,
        "read_only": True,
        "world": bundle.world.to_dict(),
        "places": places_d,
        "edges": edges_d,
        "indoor_spaces": spaces_d,
        "initial_presence": dict(bundle.initial_presence or {}),
        "summary": {
            "world_name": bundle.world.name,
            "tagline": bundle.world.tagline,
            "description": bundle.world.description,
            "mode": bundle.world.mode,
            "theme_id": bundle.world.theme_id,
            "terrain_style": (bundle.world.vector_map or {}).get("terrain_style", "coastal"),
            "place_count": len(places_d),
            "edge_count": len(edges_d),
            "indoor_space_count": len(spaces_d),
            "room_count": len(rooms_flat),
            "floor_count": max([len(s.floors) or 1 for s in bundle.indoor_spaces] or [1]),
            "landmarks": [
                {
                    "place_id": p.place_id,
                    "name": p.name,
                    "kind": p.kind,
                    "city": p.city,
                    "lat": p.lat,
                    "lng": p.lng,
                    "canvas_x": p.canvas_x,
                    "canvas_y": p.canvas_y,
                    "indoor_space_id": p.indoor_space_id or "",
                }
                for p in bundle.places
            ],
            "rooms": rooms_flat,
        },
    }


def _serialize_active_world_bundle(service: Any, world: World) -> dict[str, Any]:
    places = service.storage.list_places(world.world_id)
    spaces = service.storage.list_indoor_spaces(world.world_id)
    edges = service.storage.list_edges(world.world_id)
    return {
        "schema_version": 2,
        "world": world.to_dict(),
        "places": [p.to_dict() for p in places],
        "indoor_spaces": [s.to_dict() for s in spaces],
        "edges": [e.to_dict() for e in edges],
    }


def capture_world_snapshot(
    service: Any,
    *,
    role_id: str | None = None,
    world_id: str | None = None,
    slot_kind: str = "manual",
    name: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Atomically capture a full world + indoor + presence + theme snapshot."""
    rid, world, presence, cur_place = service.resolve_active_context(
        role_id=role_id,
        world_id=world_id,
    )
    clean_kind = str(slot_kind or "manual").strip().lower()[:40] or "manual"
    bundle_dict = _serialize_active_world_bundle(service, world)
    presence_dict = presence.to_dict() if presence is not None else {}
    ui_theme = str(
        service.storage.get_setting("ui_theme", None)
        or service.config.get("ui_theme")
        or world.theme_id
        or "muji_paper"
    )
    display_name = str(name or "").strip()
    if not display_name:
        if clean_kind.startswith("auto_pre_"):
            tag = clean_kind.replace("auto_pre_", "")
            display_name = f"自动回档点 · {world.name} ({tag})"
        else:
            display_name = f"{world.name} · 存档"
    sid = new_id("wsnap")
    rec = service.storage.insert_world_snapshot(
        snapshot_id=sid,
        role_id=rid,
        world_id=world.world_id,
        slot_kind=clean_kind,
        name=display_name[:120],
        note=str(note or "").strip()[:400],
        bundle_json=json.dumps(bundle_dict, ensure_ascii=False),
        presence_json=json.dumps(presence_dict, ensure_ascii=False),
        ui_theme=ui_theme,
        created_at=time.time(),
    )
    if clean_kind.startswith("auto_pre_"):
        service.storage.prune_auto_world_snapshots(rid, keep=AUTO_SNAPSHOT_RING_BUFFER)
    rec["world_name"] = world.name
    rec["place_count"] = len(bundle_dict["places"])
    rec["indoor_space_count"] = len(bundle_dict["indoor_spaces"])
    rec["room_count"] = sum(len(s.get("rooms") or []) for s in bundle_dict["indoor_spaces"])
    rec["current_place_id"] = presence.current_place_id if presence else ""
    rec["current_place_name"] = cur_place.name if cur_place else ""
    return rec


def list_world_snapshots(
    service: Any,
    *,
    role_id: str | None = None,
    slot_kind: str | None = None,
    limit: int = 60,
) -> dict[str, Any]:
    """List saved multi-slot profiles and auto rollback snapshots."""
    rid = str(role_id or "").strip() or None
    all_rows = service.storage.list_world_snapshots(rid, slot_kind=slot_kind, limit=limit)
    manual = [r for r in all_rows if r.get("slot_kind") == "manual"]
    auto = [r for r in all_rows if str(r.get("slot_kind") or "").startswith("auto_pre_")]
    return {
        "snapshots": all_rows,
        "manual_slots": manual,
        "auto_snapshots": auto,
        "total": len(all_rows),
    }


def delete_world_snapshot(service: Any, snapshot_id: str) -> dict[str, Any]:
    sid = str(snapshot_id or "").strip()
    if not sid:
        raise ValueError("snapshot_id 不能为空。")
    deleted = service.storage.delete_world_snapshot(sid)
    if not deleted:
        raise ValueError(f"未找到存档快照：{sid}")
    return {"ok": True, "deleted": True, "snapshot_id": sid}


async def restore_world_snapshot(
    service: Any,
    snapshot_id: str,
    *,
    scope: str = "private",
    take_safety_snapshot: bool = True,
) -> dict[str, Any]:
    """1-click full rollback: atomically captures a safety snapshot first, then restores world + rooms + presence + theme."""
    sid = str(snapshot_id or "").strip()
    if not sid:
        raise ValueError("snapshot_id 不能为空。")
    def _restore_db_sync() -> tuple[dict[str, Any], World, PresenceState | None, str, str]:
        snap = service.storage.get_world_snapshot(sid)
        if snap is None:
            raise ValueError(f"未找到可恢复的世界存档快照：{sid}")

        safety_id = ""
        if take_safety_snapshot:
            try:
                safety = capture_world_snapshot(
                    service,
                    role_id=snap["role_id"],
                    slot_kind="auto_pre_restore",
                    name=f"回档前安全备份 ({snap['name'][:32]})",
                    note=f"回档至快照 {sid} 前自动保存",
                )
                safety_id = safety["snapshot_id"]
            except Exception:
                safety_id = ""

        bundle_dict = json.loads(snap["bundle_json"] or "{}")
        presence_dict = json.loads(snap["presence_json"] or "{}")
        raw_world = bundle_dict.get("world") if isinstance(bundle_dict, dict) else None
        if not isinstance(raw_world, Mapping):
            raise ValueError("快照数据损坏：缺少世界主记录。")

        world = World.from_dict(raw_world)
        places = [
            PlaceNode.from_dict(p, default_world_id=world.world_id)
            for p in (bundle_dict.get("places") or [])
            if isinstance(p, Mapping)
        ]
        spaces = [
            IndoorSpace.from_dict(s, default_world_id=world.world_id)
            for s in (bundle_dict.get("indoor_spaces") or [])
            if isinstance(s, Mapping)
        ]
        edges = [
            TransitEdge.from_dict(e, default_world_id=world.world_id)
            for e in (bundle_dict.get("edges") or [])
            if isinstance(e, Mapping)
        ]

        # Exact atomic restore of world topology (removes post-snapshot extra places/spaces/edges)
        with service.storage.transaction():
            service.storage.clear_world_topology(world.world_id)
            service.storage.upsert_world(world)
            for sp in spaces:
                service.storage.upsert_indoor_space(replace(sp, world_id=world.world_id))
            for pl in places:
                service.storage.upsert_place(replace(pl, world_id=world.world_id))
            for ed in edges:
                service.storage.upsert_edge(replace(ed, world_id=world.world_id))

            restored_presence: PresenceState | None = None
            if isinstance(presence_dict, Mapping) and presence_dict.get("current_place_id"):
                restored_presence = PresenceState.from_dict(
                    {
                        **presence_dict,
                        "role_id": snap["role_id"],
                        "world_id": world.world_id,
                    }
                )
                service.storage.upsert_presence(restored_presence)
            else:
                restored_presence = service._ensure_presence_for_world(snap["role_id"], world)

            ui_theme = str(snap.get("ui_theme") or world.theme_id or "muji_paper")
            service.config["ui_theme"] = ui_theme
            service.storage.save_setting("ui_theme", ui_theme)
            service.storage.save_setting("world_customized", True)
        return snap, world, restored_presence, ui_theme, safety_id

    snap, world, restored_presence, ui_theme, safety_id = await asyncio.to_thread(_restore_db_sync)

    boot = await service.get_bootstrap(role_id=snap["role_id"], world_id=world.world_id, scope=scope)
    service._schedule_broadcast(
        "scene_update",
        {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id, "restored_snapshot_id": sid},
    )
    return {
        "ok": True,
        "restored_snapshot_id": sid,
        "safety_snapshot_id": safety_id,
        "rollback_snapshot_id": safety_id,
        "world": world.to_dict(),
        "presence": restored_presence.to_dict() if restored_presence else {},
        "ui_theme": ui_theme,
        "bootstrap": boot,
    }


def _clone_bundle_for_new_profile(
    bundle: WorldBundle,
    *,
    template_id: str,
    role_id: str,
    role_name: str,
    profile_name: str = "",
) -> WorldBundle:
    suffix = uuid4().hex[:6]
    new_wid = f"{template_id}_p{suffix}"
    space_id_map: dict[str, str] = {}
    new_spaces: list[IndoorSpace] = []
    for sp in bundle.indoor_spaces:
        new_sid = f"{sp.space_id}_{suffix}"
        space_id_map[sp.space_id] = new_sid
        new_spaces.append(replace(sp, space_id=new_sid, world_id=new_wid))
    new_places: list[PlaceNode] = []
    for pl in bundle.places:
        mapped_sid = space_id_map.get(pl.indoor_space_id or "", pl.indoor_space_id)
        new_places.append(replace(pl, world_id=new_wid, indoor_space_id=mapped_sid))
    new_edges = [replace(ed, world_id=new_wid) for ed in bundle.edges]
    new_world = replace(
        bundle.world,
        world_id=new_wid,
        template_id=template_id,
        role_id=role_id,
        role_name=role_name,
        name=str(profile_name or "").strip() or f"{bundle.world.name} · 方案",
    )
    return WorldBundle(
        world=new_world,
        places=new_places,
        indoor_spaces=new_spaces,
        edges=new_edges,
        initial_presence=dict(bundle.initial_presence or {}),
        sample_logs=list(bundle.sample_logs),
        sample_photos=list(bundle.sample_photos),
        sample_memories=list(bundle.sample_memories),
    )


async def apply_world_template_safe(service: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Safe template application with automatic pre-apply rollback snapshot and 3 explicit modes."""
    template_id = str(
        payload.get("template_id") or payload.get("preset_id") or payload.get("world_id") or ""
    ).strip()
    if not template_id:
        raise ValueError("请指定要切换的世界模板标识。")

    profile = service._connected_role_profile()
    role_id = str(
        payload.get("role_id")
        or service.config.get("default_role_id")
        or profile["role_id"]
        or DEFAULT_ROLE_ID
    )
    role_name = str(
        payload.get("role_name")
        or profile["role_name"]
        or service.config.get("default_role_name")
        or DEFAULT_ROLE_NAME
    )
    scope = service._normalize_scope(payload)
    raw_mode = str(payload.get("mode") or "").strip().lower()
    if raw_mode and raw_mode not in ("new_profile", "indoor_only", "switch_world"):
        raise ValueError(f"不支持的模板应用模式：{raw_mode}（仅支持 new_profile / indoor_only / switch_world）")

    # 1. Atomically auto-capture rollback snapshot BEFORE ANY mutation (off event loop)
    def _prepare_apply_sync():
        auto_snap = capture_world_snapshot(
            service,
            role_id=role_id,
            slot_kind="auto_pre_apply",
            name=f"套用「{template_id}」前自动回档点",
            note=f"mode={raw_mode or 'legacy'}",
        )
        r_id, p_world, p_presence, p_place = service.resolve_active_context(role_id=role_id)
        bndl = service.worldpack_mgr.load_preset(template_id)
        return auto_snap["snapshot_id"], r_id, p_world, p_presence, p_place, bndl

    rollback_id, rid, prev_world, prev_presence, prev_place, bundle = await asyncio.to_thread(_prepare_apply_sync)

    # Mode B: indoor_only — keep current world map, places & character city 100% untouched!
    if raw_mode == "indoor_only":
        if not bundle.indoor_spaces:
            raise ValueError(f"模板「{template_id}」不包含可套用的室内户型。")
        tpl_space = bundle.indoor_spaces[0]
        target_space_id = str(payload.get("target_space_id") or payload.get("space_id") or "").strip()
        target_place_id = str(payload.get("target_place_id") or payload.get("place_id") or "").strip()

        def _apply_indoor_only_sync() -> IndoorSpace:
            target_place = (
                service.storage.get_place(prev_world.world_id, target_place_id)
                if target_place_id
                else prev_place
            ) or prev_place
            existing_space = (
                service.storage.get_indoor_space(target_space_id)
                if target_space_id
                else service._resolve_indoor_for_place(prev_world.world_id, target_place)
            )
            new_space_id = existing_space.space_id if existing_space else f"indoor:{target_place.place_id}"
            app_space = IndoorSpace.from_dict(
                {
                    **tpl_space.to_dict(),
                    "space_id": new_space_id,
                    "place_id": target_place.place_id,
                    "world_id": prev_world.world_id,
                    "name": existing_space.name if existing_space else target_place.name,
                    "layout_rev": (int(existing_space.layout_rev) + 1) if existing_space else 1,
                },
                default_world_id=prev_world.world_id,
            )
            with service.storage.transaction():
                service.storage.upsert_indoor_space(app_space)
                if target_place.indoor_space_id != app_space.space_id:
                    service.storage.upsert_place(replace(target_place, indoor_space_id=app_space.space_id))
            return app_space

        applied_space = await asyncio.to_thread(_apply_indoor_only_sync)
        boot = await service.get_bootstrap(role_id=rid, world_id=prev_world.world_id, scope=scope)
        service._schedule_broadcast(
            "indoor_layout_updated",
            {"world_id": prev_world.world_id, "space_id": applied_space.space_id, "template_id": template_id},
        )
        return {
            "ok": True,
            "mode": "indoor_only",
            "template_id": template_id,
            "rollback_snapshot_id": rollback_id,
            "world": prev_world.to_dict(),
            "indoor_space": applied_space.to_dict(),
            "rooms_created": len(applied_space.rooms),
            "places_created": 0,
            "bootstrap": boot,
        }

    # Mode A: new_profile (SAFE DEFAULT in v3.3.0 UI) — creates independent profile, zero overwrite!
    if raw_mode == "new_profile":
        move_character = bool(payload.get("move_character", False) or payload.get("activate_profile", False))

        def _apply_new_profile_sync():
            cloned = _clone_bundle_for_new_profile(
                bundle,
                template_id=template_id,
                role_id=rid,
                role_name=role_name,
                profile_name=str(payload.get("profile_name") or ""),
            )
            profile_bundle_dict = {
                "schema_version": 2,
                "world": cloned.world.to_dict(),
                "places": [p.to_dict() for p in cloned.places],
                "indoor_spaces": [s.to_dict() for s in cloned.indoor_spaces],
                "edges": [e.to_dict() for e in cloned.edges],
            }
            first_pl = cloned.places[0] if cloned.places else None
            init_pres = {
                **dict(cloned.initial_presence or {}),
                "role_id": rid,
                "world_id": cloned.world.world_id,
                "current_place_id": first_pl.place_id if first_pl else "",
                "current_lat": first_pl.lat if first_pl else 0.0,
                "current_lng": first_pl.lng if first_pl else 0.0,
            }
            with service.storage.transaction():
                service.storage.upsert_world(cloned.world)
                for sp in cloned.indoor_spaces:
                    service.storage.upsert_indoor_space(sp)
                for pl in cloned.places:
                    service.storage.upsert_place(pl)
                for ed in cloned.edges:
                    service.storage.upsert_edge(ed)
                profile_slot = service.storage.insert_world_snapshot(
                    snapshot_id=new_id("wsnap"),
                    role_id=rid,
                    world_id=cloned.world.world_id,
                    slot_kind="manual",
                    name=cloned.world.name,
                    note=f"基于模板「{template_id}」创建的独立方案",
                    bundle_json=json.dumps(profile_bundle_dict, ensure_ascii=False),
                    presence_json=json.dumps(init_pres, ensure_ascii=False),
                    ui_theme=cloned.world.theme_id or "muji_paper",
                    created_at=time.time(),
                )
                active_wid = prev_world.world_id
                if move_character and first_pl is not None:
                    service.storage.upsert_presence(PresenceState.from_dict(init_pres))
                    active_wid = cloned.world.world_id
                    if payload.get("sync_theme", False) and cloned.world.theme_id:
                        service.config["ui_theme"] = cloned.world.theme_id
                        service.storage.save_setting("ui_theme", cloned.world.theme_id)
                service.storage.save_setting("world_customized", True)
            return cloned, profile_slot, active_wid

        cloned, profile_slot, active_world_id = await asyncio.to_thread(_apply_new_profile_sync)
        boot = await service.get_bootstrap(role_id=rid, world_id=active_world_id, scope=scope)
        return {
            "ok": True,
            "mode": "new_profile",
            "template_id": template_id,
            "rollback_snapshot_id": rollback_id,
            "profile_snapshot_id": profile_slot["snapshot_id"],
            "profile_world": cloned.world.to_dict(),
            "world": cloned.world.to_dict() if move_character else prev_world.to_dict(),
            "character_moved": move_character,
            "places_created": len(cloned.places),
            "rooms_created": sum(len(s.rooms) for s in cloned.indoor_spaces),
            "bootstrap": boot,
        }

    # Mode C: switch_world (or legacy call omitting mode)
    keep_loc = bool(payload.get("keep_character_location", False)) if raw_mode == "switch_world" else False

    def _apply_switch_world_sync() -> World:
        with service.storage.transaction():
            w = service._install_bundle(bundle, activate_role_id=rid, override_role_name=role_name)
            if keep_loc and prev_presence is not None:
                cur_pres = service.storage.get_presence(rid)
                if cur_pres is not None:
                    preserved = replace(
                        cur_pres,
                        current_lat=prev_presence.current_lat,
                        current_lng=prev_presence.current_lng,
                        mood=prev_presence.mood,
                        mood_label=prev_presence.mood_label,
                        activity=prev_presence.activity,
                        status_line=prev_presence.status_line,
                    )
                    service.storage.upsert_presence(preserved)
            service.storage.save_setting("world_customized", True)
            if payload.get("sync_theme", True) and w.theme_id:
                service.config["ui_theme"] = w.theme_id
                service.storage.save_setting("ui_theme", w.theme_id)
        return w

    world = await asyncio.to_thread(_apply_switch_world_sync)
    boot = await service.get_bootstrap(role_id=rid, world_id=world.world_id, scope=scope)
    service._schedule_broadcast(
        "scene_update",
        {"scene_snapshot": boot["scene_snapshot"], "world_id": world.world_id, "template_id": template_id},
    )
    return {
        "ok": True,
        "mode": raw_mode or "switch_world",
        "template_id": template_id,
        "rollback_snapshot_id": rollback_id,
        "keep_character_location": keep_loc,
        "world": world.to_dict(),
        "places_created": len(bundle.places),
        "rooms_created": sum(len(s.rooms) for s in bundle.indoor_spaces),
        "bootstrap": boot,
    }
