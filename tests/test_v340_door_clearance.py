"""
v3.4.0 Track A — Unified Door Clearance & Zero Door-Blocking Archetypes Tests.

Covers:
1. collect_all_room_doors(room, all_rooms): own door, doorways, shared_doors, AND neighbor shared-wall doors.
2. door_clearance_boxes_for_room(room, all_rooms): full JS-parity swing envelopes.
3. clamp_and_resolve_item_placement & apply_cobuild_operations (place_item / move_item) refusing door blocks.
4. ALL 11 venue archetypes in core/indoor_archetypes.py verified to have ZERO door-blocking furniture!
5. Legacy voxel normalization backward compatibility.
"""

from __future__ import annotations

import pytest

from core.indoor_3d_schema import (
    COURTYARD_VOXEL_MARGIN,
    IndoorSpace,
    RoomSpec,
    apply_cobuild_operations,
    clamp_and_resolve_item_placement,
    collect_all_room_doors,
    door_clearance_boxes_for_room,
    normalize_voxels,
)
from core.indoor_archetypes import ARCHETYPE_NAMES, synthesize_archetype_indoor_space
from core.world_models import PlaceNode


def _box_of(obj: dict) -> tuple[float, float, float, float]:
    return (float(obj["x"]), float(obj["y"]), float(obj["w"]), float(obj["h"]))


def _boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], margin: float = 0.0) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return (
        ax < bx + bw + margin
        and ax + aw + margin > bx
        and ay < by + bh + margin
        and ay + ah + margin > by
    )


def test_collect_all_room_doors_includes_own_doorways_and_neighbor_shared_wall_doors() -> None:
    room_a = RoomSpec(
        room_id="living",
        name="客厅",
        x=40,
        y=50,
        w=260,
        h=280,
        door={"x": 140, "y": 330, "radius": 28, "orientation": "bottom"},
        doorways=[{"x": 300, "y": 150, "radius": 26, "orientation": "right", "to_room_id": "study"}],
    )
    # Neighbor room_b has NO door field of its own, yet shares the x=300 wall with room_a's doorway!
    room_b = RoomSpec(
        room_id="study",
        name="书房",
        x=300,
        y=50,
        w=260,
        h=280,
        door={},
        doorways=[],
    )
    all_rooms = [room_a, room_b]

    doors_a = collect_all_room_doors(room_a, all_rooms)
    assert len(doors_a) == 2
    assert {d["orientation"] for d in doors_a} == {"bottom", "right"}

    doors_b = collect_all_room_doors(room_b, all_rooms)
    assert len(doors_b) == 1, f"Neighbor shared-wall door must project into study, got {doors_b}"
    assert doors_b[0]["orientation"] == "left"
    assert abs(float(doors_b[0]["x"]) - 300.0) <= 1.0

    boxes_b = door_clearance_boxes_for_room(room_b, all_rooms)
    assert len(boxes_b) == 1
    bx, by, bw, bh = _box_of(boxes_b[0])
    assert bx >= 299.0 and bw >= 45.0 and bh >= 45.0


def test_clamp_and_cobuild_prevent_blocking_own_and_shared_wall_doors() -> None:
    room_a = RoomSpec(
        room_id="living",
        name="客厅",
        x=40,
        y=50,
        w=260,
        h=280,
        door={"x": 140, "y": 330, "radius": 28, "orientation": "bottom"},
        doorways=[{"x": 300, "y": 150, "radius": 26, "orientation": "right", "to_room_id": "study"}],
    )
    room_b = RoomSpec(
        room_id="study",
        name="书房",
        x=300,
        y=50,
        w=260,
        h=280,
        door={},
        doorways=[],
    )
    all_rooms = [room_a, room_b]

    # Try placing a cabinet right over the projected shared door on study's left wall!
    resolved = clamp_and_resolve_item_placement(
        {"item_id": "cab_1", "type": "bookshelf", "surface": "floor", "x": 304.0, "y": 150.0, "w": 48.0, "h": 44.0},
        room_b,
        [],
        all_rooms=all_rooms,
        respect_doors=True,
    )
    study_door_boxes = door_clearance_boxes_for_room(room_b, all_rooms)
    for db in study_door_boxes:
        assert not _boxes_overlap(_box_of(resolved), _box_of(db)), (
            f"Placed item {resolved} must NOT overlap shared door clearance {db}"
        )

    # Same protection via apply_cobuild_operations (place_item + move_item)
    space = IndoorSpace(space_id="sp_door_test", place_id="p_door_test", name="测试小屋", rooms=[room_a, room_b])
    res_place = apply_cobuild_operations(
        space,
        [{"op": "place_item", "room_id": "study", "type": "bookshelf", "label": "书架", "x": 304, "y": 150, "w": 46, "h": 44}],
        actor="user",
    )
    assert res_place["ok"] is True
    placed = res_place["space"].find_room("study").furniture[0]
    for db in study_door_boxes:
        assert not _boxes_overlap(_box_of(placed), _box_of(db))

    # Attempting to move_item back into the doorway must also nudge clear!
    res_move = apply_cobuild_operations(
        res_place["space"],
        [{"op": "move_item", "room_id": "study", "item_id": placed["item_id"], "x": 304, "y": 152}],
        actor="user",
    )
    assert res_move["ok"] is True
    moved = res_move["space"].find_room("study").furniture[0]
    for db in study_door_boxes:
        assert not _boxes_overlap(_box_of(moved), _box_of(db))


@pytest.mark.parametrize("venue_type", sorted(ARCHETYPE_NAMES))
def test_every_venue_archetype_has_zero_door_blocking_furniture(venue_type: str) -> None:
    place = PlaceNode(place_id=f"test_{venue_type}", world_id="w_test", name=f"测试-{venue_type}", kind=venue_type, city="苏州")
    space = synthesize_archetype_indoor_space(place, archetype_override=venue_type)
    assert len(space.rooms) >= 1
    non_blocking_types = {"rug", "carpet", "curtains", "fairy_lights", "wall_clock", "photo_frame", "poster", "hanging_plant", "mirror"}
    offenders: list[str] = []
    for room in space.rooms:
        door_boxes = door_clearance_boxes_for_room(room, space.rooms)
        for item in room.furniture:
            itype = str(item.get("type") or "").lower()
            surf = str(item.get("surface") or "").lower()
            if itype in non_blocking_types or surf in {"wall", "ceiling", "rug"}:
                continue
            ib = _box_of(item)
            for db in door_boxes:
                if _boxes_overlap(ib, _box_of(db)):
                    offenders.append(f"{venue_type}.{room.room_id}.{item.get('item_id')}({itype}) overlaps {db}")
    assert not offenders, f"Found door-blocking furniture: {offenders}"


def test_courtyard_voxel_normalization_compat() -> None:
    assert COURTYARD_VOXEL_MARGIN >= 16
    raw = {
        "grid_unit_m": 0.25,
        "bounds": [48, 18, 34],
        "blocks": [
            [-6, 0, -4, "foliage_leaf"],
            [52, 1, 36, "oak_wood"],
            [10, 0, 10, "warm_lamp"],
            [-99, 0, 0, "oak_wood"],  # far out-of-bounds still rejected
        ],
    }
    norm = normalize_voxels(raw)
    coords = {(b[0], b[1], b[2]) for b in norm["blocks"]}
    assert (-6, 0, -4) in coords
    assert (52, 1, 36) in coords
    assert (10, 0, 10) in coords
    assert (-99, 0, 0) not in coords
