"""Validate editor changes against the selected layout before persisting anything."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .indoor_3d_schema import normalize_furniture_item
from .world_models import (
    VALID_FLOORING_MATERIALS,
    VALID_MOBILE_BASE_KINDS,
    FloorSpec,
    IndoorCanvas,
    IndoorSpace,
    RoomSpec,
)


def check_layout_revision(payload: Mapping[str, Any], current: int) -> None:
    if "base_rev" in payload and str(payload["base_rev"]) != str(current):
        raise ValueError("户型版本已更新，请重新读取后再确认。")


def _number(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("户型坐标必须为有效数字。") from None
    if not math.isfinite(num) or isinstance(value, bool):
        raise ValueError("户型坐标必须为有效数字。")
    return num


def _records(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, list) or not all(
        isinstance(item, Mapping) for item in value
    ):
        raise ValueError("户型列表中存在无效项目。")
    return value


def _feature(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("房间的门窗或定位点格式无效。")
    return {
        k: _number(v) if k in {"x", "y", "w", "h", "radius"} else v
        for k, v in raw.items()
    }


def clean_furniture(room: RoomSpec, values: Any) -> list[dict[str, Any]]:
    items = _records(values)
    if room.furniture == items:
        return room.furniture
    if len(items) > 40:
        raise ValueError(f"「{room.name}」最多保存 40 件家具，请减少家具后重试。")
    previous = {f["item_id"]: f for f in room.furniture if f.get("item_id")}
    cleaned = []
    seen = set()
    for index, raw in enumerate(items):
        item_id = str(raw.get("item_id") or raw.get("id") or "").strip()
        if len(item_id) > 48 or (item_id and item_id in seen):
            raise ValueError("同一房间内的家具编号不可重复或过长。")
        seen.add(item_id)
        if index < len(room.furniture) and room.furniture[index] == raw and item_id:
            cleaned.append(dict(raw))
            continue
        old = previous.get(item_id, {})
        item = {**old, **raw}
        for key in ("x", "y", "w", "h", "rotation", "z", "elevation"):
            if key in item:
                item[key] = _number(item[key])
        # Ownership and private media references come only from an existing object.
        for key in ("placed_by", "photo_ref", "glb_url", "updated_at"):
            if key not in old:
                item.pop(key, None)
            else:
                item[key] = old[key]
        valid = normalize_furniture_item(item, room=room)
        if item.get("type"):
            valid["type"] = str(item["type"]).strip().lower()[:48]
        cleaned.append({**old, **valid})
    return cleaned


def fit_starter_room(room: RoomSpec, viewbox: str) -> None:
    """Scale only freshly generated starter geometry, never an existing floor plan."""
    canvas = IndoorCanvas.parse(viewbox, strict=True)
    if canvas == IndoorCanvas():
        return
    sx, sy = canvas.width / 640, canvas.height / 440
    room.x, room.y = canvas.x + room.x * sx, canvas.y + room.y * sy
    room.w, room.h = room.w * sx, room.h * sy
    if room.w < 48 or room.h < 48:
        raise ValueError("当前画布不足以放下新房间。")
    for feature in (
        room.role_anchor,
        room.user_anchor,
        room.door,
        *room.windows,
        *room.furniture,
    ):
        feature["x"] = round(canvas.x + feature["x"] * sx, 2)
        feature["y"] = round(canvas.y + feature["y"] * sy, 2)
        for key, scale in (("w", sx), ("h", sy), ("radius", min(sx, sy))):
            if key in feature:
                feature[key] = round(feature[key] * scale, 2)
    room.doorways = [dict(room.door)]


def apply_room_patch(
    room: RoomSpec, patch: Mapping[str, Any], canvas: IndoorCanvas
) -> None:
    # Legacy clients include both complete rooms and a second flat projection.
    # Unchanged projected fields must never overwrite richer saved data.
    saved = room.to_dict(canvas=canvas)
    patch = {
        k: v for k, v in patch.items()
        if k not in saved or saved[k] != v or k in ("x", "y", "w", "h", "anchor")
    }
    for key in ("name", "kind", "icon", "ambient_text", "wall_material"):
        if key in patch:
            value = str(patch[key] or "").strip()
            if not value and key in ("name", "kind"):
                raise ValueError("房间名称与类型不能为空。")
            setattr(room, key, value)
    if "flooring" in patch:
        material = str(patch["flooring"]).lower().strip()
        if material not in VALID_FLOORING_MATERIALS:
            raise ValueError("无效的地板材质。")
        room.flooring = material
    for key in ("palette", "lighting"):
        if key in patch:
            if not isinstance(patch[key], Mapping):
                raise ValueError("房间配色或光照设置无效。")
            setattr(room, key, dict(patch[key]))

    old = (room.x, room.y, room.w, room.h)
    bounds = patch.get("bounds", old)
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        raise ValueError("房间范围无效。")
    x, y, w, h = (_number(patch.get(key, bounds[i])) for i, key in enumerate("xywh"))
    if (x, y, w, h) != old:
        if (
            w < 48
            or h < 48
            or x < canvas.x
            or y < canvas.y
            or x + w > canvas.x + canvas.width
            or y + h > canvas.y + canvas.height
        ):
            raise ValueError("房间过小或超出当前画布范围。")
        room.x, room.y, room.w, room.h = x, y, w, h
    if "doorways" in patch:
        openings = [_feature(d) for d in _records(patch["doorways"])]
        if openings and room.doorways and openings[0].get("door_id") == room.doorways[0].get("door_id"):
            openings[0] = {**room.doorways[0], **openings[0]}
        room.doorways = openings
        if "door" not in patch:
            room.door = dict(openings[0]) if openings else {}
    if "door" in patch:
        room.door = _feature(patch["door"])
        if room.door:
            primary = room.doorways[0] if room.doorways else {}
            room.doorways[:1] = [{**primary, **room.door}]
    if "windows" in patch:
        room.windows = [_feature(window) for window in _records(patch["windows"])]
    if "furniture" in patch:
        room.furniture = clean_furniture(room, patch["furniture"])
    for key in ("role_anchor", "user_anchor"):
        if key in patch:
            point = _feature(patch[key])
            if not {"x", "y"} <= point.keys():
                raise ValueError("房间定位点缺少坐标。")
            setattr(room, key, point)
    if "anchor" in patch:
        anchor = patch["anchor"]
        if not isinstance(anchor, (list, tuple)) or len(anchor) != 2:
            raise ValueError("房间定位点格式无效。")
        ax, ay = map(_number, anchor)
        if not (0 <= ax <= 1 and 0 <= ay <= 1):
            raise ValueError("房间定位点超出当前画布范围。")
        room.role_anchor = canvas.point(ax, ay)
    room.anchor = canvas.normalized(room.role_anchor["x"], room.role_anchor["y"])


def apply_draft(space: IndoorSpace, payload: Mapping[str, Any]) -> None:
    """A floors array replaces topology. A rooms array only patches named rooms."""
    canvas = IndoorCanvas.parse(space.viewbox, strict=True)
    if "floors" in payload:
        previous = {room.room_id: room for room in space.rooms}
        floors: list[FloorSpec] = []
        floor_ids: set[str] = set()
        room_ids: set[str] = set()
        for index, raw in enumerate(_records(payload["floors"]), 1):
            floor = FloorSpec.from_dict({**raw, "rooms": []}, default_index=index)
            if floor.floor_id in floor_ids:
                raise ValueError("楼层编号重复，请检查后重试。")
            floor_ids.add(floor.floor_id)
            for rp in _records(raw.get("rooms")):
                rid = str(rp.get("room_id") or rp.get("id") or "").strip()
                room = previous.get(rid) or RoomSpec.from_dict(
                    {"room_id": rid, "kind": rp.get("kind")}
                )
                if room.room_id in room_ids:
                    raise ValueError("同一户型内不能出现重复的房间编号。")
                room_ids.add(room.room_id)
                room.floor_id = floor.floor_id
                apply_room_patch(room, rp, canvas)
                floor.rooms.append(room)
            floors.append(floor)
        if not room_ids:
            raise ValueError("每个室内空间至少需要保留 1 间房间。")
        space.floors = floors
        space._sync_floors_and_rooms(prefer_floors=True)
    patched = set()
    for rp in _records(payload.get("rooms", [])):
        rid = str(rp.get("room_id") or rp.get("id") or "").strip()
        room = space.find_room(rid)
        if (
            room is None
            or rid in patched
            or (rp.get("floor_id") and rp["floor_id"] != room.floor_id)
        ):
            raise ValueError("房间不存在、重复或所属楼层已变化，请重新确认。")
        patched.add(rid)
        apply_room_patch(room, rp, canvas)
    if "is_mobile_base" in payload:
        if not isinstance(payload["is_mobile_base"], bool):
            raise ValueError("移动据点开关无效。")
        space.is_mobile_base = payload["is_mobile_base"]
    if "mobile_base_kind" in payload:
        kind = str(payload["mobile_base_kind"] or "").strip().lower()
        if kind == "fixed" and not space.is_mobile_base:
            kind = ""
        if kind not in VALID_MOBILE_BASE_KINDS:
            raise ValueError("移动据点类型无效。")
        space.mobile_base_kind = kind
    if "mobile_base_label" in payload:
        space.mobile_base_label = str(payload["mobile_base_label"] or "").strip()[:48]
