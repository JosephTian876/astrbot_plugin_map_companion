"""Reviewed copy of a local save or co-creation layer without moving the character."""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Mapping
from typing import Any

from .world_models import PresenceState, new_id
from .world_sharing import review_digest
from .world_snapshots import (
    _clone_bundle_for_new_profile,
    _serialize_active_world_bundle,
    decode_saved_world,
)


def _install_profile(service, conn, source, name: str) -> tuple[str, str]:
    world = source.world
    cloned = _clone_bundle_for_new_profile(
        source,
        template_id=world.template_id or "world",
        role_id=world.role_id,
        role_name=world.role_name,
        profile_name=name,
    )
    store = service.storage
    store.upsert_world(cloned.world)
    for space in cloned.indoor_spaces:
        store.upsert_indoor_space(space)
    for place in cloned.places:
        store.upsert_place(place)
    for edge in cloned.edges:
        store.upsert_edge(edge)
    origin = next(
        (
            p
            for p in cloned.places
            if p.place_id == source.initial_presence.get("current_place_id")
        ),
        None,
    )
    if origin is None:
        origin = cloned.places[0]
    wid = cloned.world.world_id
    position = PresenceState(
        role_id=world.role_id,
        world_id=wid,
        current_place_id=origin.place_id,
        current_lat=origin.lat,
        current_lng=origin.lng,
        room_id=source.initial_presence.get("room_id"),
    )
    state = json.dumps(position.to_dict(), ensure_ascii=False)
    conn.execute(
        "INSERT INTO world_presence_history(role_id,world_id,presence_json) VALUES(?,?,?)",
        (world.role_id, wid, state),
    )
    sid = new_id("wsnap")
    store.insert_world_snapshot(
        snapshot_id=sid,
        role_id=world.role_id,
        world_id=wid,
        slot_kind="manual",
        name=cloned.world.name,
        note="已确认的独立副本",
        bundle_json=json.dumps(
            _serialize_active_world_bundle(service, cloned.world), ensure_ascii=False
        ),
        presence_json=state,
        ui_theme=cloned.world.theme_id,
        created_at=time.time(),
    )
    return wid, sid


def reviewed_transfer(
    service,
    payload: Mapping[str, Any],
    *,
    snapshot_id: str = "",
    blueprint: str = "",
) -> dict[str, Any]:
    """Accept one immutable source, preview it, then commit only the reviewed revision."""
    mode = payload.get("mode", "copy")
    preview = payload.get("preview", True)
    if (
        type(preview) is not bool
        or mode not in ("copy", "replace")
        or (snapshot_id and mode != "copy")
    ):
        raise ValueError("请选择有效的导入方式。")
    if (
        bool(snapshot_id) == bool(blueprint)
        or payload.get("scope", "private") != "private"
    ):
        raise ValueError("只能在私聊中确认一个存档或蓝图。")
    rid = str(payload.get("role_id") or "").strip()
    wid = str(payload.get("world_id") or "").strip()
    owner = service.private_owner(rid)
    if not rid or not wid or not owner:
        raise ValueError("请刷新角色和世界后重新预览。")
    name = str(payload.get("profile_name") or "").strip()[:120]
    request = str(payload.get("request_id") or "").strip()
    expected = str(payload.get("preview_hash") or "").strip()
    if not preview and (not expected or not request or len(request) > 128):
        raise ValueError("请先预览，再使用同一份内容确认。")
    intent = review_digest(
        {
            "mode": mode,
            "world_id": wid,
            "snapshot_id": snapshot_id,
            "expected_world_id": payload.get("expected_world_id"),
            "profile_name": name,
            "blueprint": blueprint,
            "base_rev": payload.get("base_rev"),
        }
    )
    store = service.storage
    with store.transaction() as conn:
        if not preview:
            prior = conn.execute(
                """SELECT * FROM transfer_receipts WHERE owner_key=? AND role_id=? AND request_id=?""",
                (owner, rid, request),
            ).fetchone()
            if prior:
                if prior["intent"] != intent or prior["preview_hash"] != expected:
                    raise ValueError("该请求编号已用于其他内容。")
                existing = store.get_world(prior["world_id"])
                if not existing or existing.role_id != rid:
                    raise ValueError("此前创建的副本已不可用。")
                return {
                    "ok": True,
                    "mode": mode,
                    "deduplicated": True,
                    "world_id": existing.world_id,
                    "rev": prior["revision"],
                    "profile_snapshot_id": prior["snapshot_id"],
                    "character_moved": False,
                    **({"profile_world": existing.to_dict()} if mode == "copy" else {}),
                }
        required = payload.get("expected_world_id")
        if required:
            active = store.get_presence(rid)
            if not active or active.world_id != required:
                raise ValueError("当前世界已切换，请重新预览。")
        if snapshot_id:
            saved = store.get_world_snapshot(snapshot_id)
            if not saved or saved["role_id"] != rid or saved["world_id"] != wid:
                raise ValueError("当前角色没有此存档。")
        else:
            active = store.get_presence(rid)
            world = store.get_world(wid)
            if (
                not active
                or not world
                or active.world_id != wid
                or world.role_id != rid
            ):
                raise ValueError("当前世界已切换，请重新预览。")
            saved = {
                "world_id": wid,
                "role_id": rid,
                "bundle_json": json.dumps(
                    _serialize_active_world_bundle(service, world), ensure_ascii=False
                ),
                "presence_json": json.dumps(
                    {
                        "current_place_id": active.current_place_id,
                        "room_id": active.room_id,
                    }
                ),
            }
        source = decode_saved_world(saved, rid)
        digest = review_digest(
            {
                "owner": owner,
                "role": rid,
                "intent": intent,
                "world": saved["bundle_json"],
                "position": saved["presence_json"],
            }
        )
        rev = 0
        state = None
        if blueprint:
            current = service.cocreate.get_state(wid)
            rev = current["rev"]
            if type(payload.get("base_rev")) is not int or payload["base_rev"] != rev:
                raise ValueError("共创内容已有更新，请重新预览。")
            if preview:
                state = service.cocreate.prepare_blueprint(blueprint)
                reviewed = review_digest({"source": digest, "state": state})
                cache = service._blueprint_reviews
                if len(cache) >= 32:
                    cache.pop(next(iter(cache)))
                cache[reviewed] = (digest, copy.deepcopy(state))
                digest = reviewed
            else:
                approved = service._blueprint_reviews.get(expected)
                if not approved or approved[0] != digest:
                    raise ValueError("蓝图预览已失效，请重新预览。")
                state = copy.deepcopy(approved[1])
                digest = expected
        title = name or f"{source.world.name} · 副本"
        if preview:
            return {
                "ok": True,
                "preview": True,
                "mode": mode,
                "preview_hash": digest,
                "base_rev": rev,
                "world_id": wid,
                "name": title if mode == "copy" else source.world.name,
                "place_count": len(source.places),
                "space_count": len(source.indoor_spaces),
                "room_count": sum(len(sp.rooms) for sp in source.indoor_spaces),
                "route_count": len(source.edges),
                "character_moved": False,
                **({"state": state} if state is not None else {}),
            }
        if expected != digest or owner != service.private_owner(rid):
            raise ValueError("操作内容或窗口已变化，请重新预览。")
        target, sid = (
            (wid, "")
            if mode == "replace"
            else _install_profile(service, conn, source, title)
        )
        if state is not None:
            rev = service.cocreate.commit_reviewed_blueprint(conn, target, state)
        conn.execute(
            """INSERT INTO transfer_receipts(owner_key,role_id,request_id,intent,preview_hash,world_id,snapshot_id,revision)
            VALUES(?,?,?,?,?,?,?,?)""",
            (owner, rid, request, intent, expected, target, sid, rev),
        )
        result = {
            "ok": True,
            "mode": mode,
            "preview": False,
            "rev": rev,
            "world_id": target,
            "character_moved": False,
            "profile_snapshot_id": sid,
            **({"profile_world": store.get_world(target).to_dict()} if sid else {}),
            **({"state": state} if state is not None else {}),
        }
    service._blueprint_reviews.pop(expected, None)
    service._schedule_broadcast(
        "world_updated" if sid else "cocreate_scene_delta",
        {
            "world_id": target,
            "role_id": rid,
            "rev": rev,
            "domain": "blueprint_import" if blueprint else "save_copy",
        },
    )
    return result
