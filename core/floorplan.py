"""Geometry and before/after checks shared by character floorplan proposals."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from itertools import combinations
from math import isclose
from typing import Any

from .world_models import IndoorCanvas, IndoorSpace, PlaceNode, RoomSpec


def layout_signature(space: IndoorSpace, place: PlaceNode) -> str:
    """Catch edits such as a backdrop replacement that do not change layout_rev."""
    payload = json.dumps(
        [space.to_dict(), place.place_id, place.indoor_space_id, place.name],
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def describe_changes(before: IndoorSpace, after: IndoorSpace) -> list[str]:
    old = {r.room_id: r for r in before.rooms}
    new = {r.room_id: r for r in after.rooms}
    changes = []
    if (before.name, before.subtitle) != (after.name, after.subtitle):
        changes.append(f"空间名称或说明改为「{after.name}」{after.subtitle}")
    for rid, room in old.items():
        if rid not in new:
            changes.append(
                f"移除 {room.floor_id}「{room.name}」及 {len(room.furniture)} 件家具"
            )
    for rid, room in new.items():
        previous = old.get(rid)
        if not previous:
            changes.append(f"新增 {room.floor_id}「{room.name}」")
        elif room != previous:
            moved = (room.floor_id, room.x, room.y, room.w, room.h) != (
                previous.floor_id,
                previous.x,
                previous.y,
                previous.w,
                previous.h,
            )
            label = "重排" if moved else "修改"
            changes.append(
                f"{label} {room.floor_id}「{room.name}」，家具 {len(previous.furniture)} → {len(room.furniture)} 件"
            )
    return changes


def relocate_items(
    room: RoomSpec, x: float, y: float, w: float, h: float
) -> list[dict[str, Any]]:
    """Transform existing geometry without reinterpreting item type, ownership or extension fields."""
    result = []
    for item in room.furniture:
        moved = dict(item)
        for key, offset, origin, factor in (
            ("x", x, room.x, w / room.w),
            ("y", y, room.y, h / room.h),
            ("w", 0, 0, w / room.w),
            ("h", 0, 0, h / room.h),
        ):
            if key in item:
                moved[key] = round(offset + (float(item[key]) - origin) * factor, 2)
        result.append(moved)
    return result


def connect_floor(rooms: list[RoomSpec], canvas: IndoorCanvas) -> None:
    """Create reciprocal doors only on overlapping wall segments of one floor."""
    if not rooms:
        return
    if len(rooms) > 8:
        raise ValueError("自动排版每层最多 8 间，原户型已保留。请减少房间或另选楼层。")
    for room in rooms:
        if (
            room.w < 48
            or room.h < 48
            or room.x < canvas.x
            or room.y < canvas.y
            or room.x + room.w > canvas.x + canvas.width
            or room.y + room.h > canvas.y + canvas.height
        ):
            raise ValueError("画布不足或房间超出画布，请调整房间尺寸。")
        room.doorways = []
    for a, b in combinations(rooms, 2):
        x0, x1 = max(a.x, b.x), min(a.x + a.w, b.x + b.w)
        y0, y1 = max(a.y, b.y), min(a.y + a.h, b.y + b.h)
        if isclose(x0, x1, abs_tol=1e-6) and y1 - y0 >= 24:
            side_a, side_b = ("right", "left") if a.x < b.x else ("left", "right")
            length = y1 - y0
        elif isclose(y0, y1, abs_tol=1e-6) and x1 - x0 >= 24:
            side_a, side_b = ("bottom", "top") if a.y < b.y else ("top", "bottom")
            length = x1 - x0
        elif x1 - x0 > 1e-6 and y1 - y0 > 1e-6:
            raise ValueError("同层房间发生重叠，请调整范围或使用自动排版。")
        else:
            continue
        door = {
            "x": (x0 + x1) / 2,
            "y": (y0 + y1) / 2,
            "radius": min(26, length / 2 - 2),
        }
        a.doorways.append({**door, "orientation": side_a, "to_room_id": b.room_id})
        b.doorways.append({**door, "orientation": side_b, "to_room_id": a.room_id})

    by_id = {r.room_id: r for r in rooms}
    queue = [rooms[0].room_id]
    seen = set()
    while queue:
        rid = queue.pop()
        if rid not in seen:
            seen.add(rid)
            queue.extend(d["to_room_id"] for d in by_id[rid].doorways)
    if len(seen) != len(rooms):
        raise ValueError("同层房间无法通过共用墙面连通，请调整范围或使用自动排版。")
    exit_room = max(rooms, key=lambda r: (r.y + r.h, r.x))
    exit_room.doorways.append(
        {
            "x": exit_room.x + exit_room.w / 2,
            "y": exit_room.y + exit_room.h,
            "orientation": "bottom",
            "radius": min(26, exit_room.w / 2 - 2),
            "to_room_id": "exterior",
        }
    )
    for room in rooms:
        room.door = dict(room.doorways[0])


def patch_items(room: RoomSpec, edits: list[Any]) -> list[dict[str, Any]]:
    """A partial design updates selected ids or adds new items, never removes siblings."""
    indices = {
        item["item_id"]: i
        for i, item in enumerate(room.furniture)
        if item.get("item_id")
    }
    items = list(room.furniture)
    changed = set()
    if not all(isinstance(edit, Mapping) for edit in edits):
        raise ValueError("家具必须为对象。")
    for edit in edits:
        key = str(edit.get("item_id") or edit.get("id") or "").strip()
        if not key:
            items.append(dict(edit))
        elif key in changed or key not in indices:
            raise ValueError("家具编号已失效或重复，请重新选择。")
        else:
            changed.add(key)
            items[indices[key]] = dict(edit)
    return items
