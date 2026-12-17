"""Character floorplans must stay on the chosen site and wait for approval."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from bridges.mcp_http import _dispatch_tool_call
from core.map_service import MapCompanionService
from core.world_generator import auto_pack_floorplan_rooms, design_floorplan_rooms
from core.world_models import IndoorSpace, RoomSpec


def room(index, floor="F1"):
    return RoomSpec.from_dict(
        {
            "room_id": f"room{index}",
            "name": f"书房{index}",
            "floor_id": floor,
        }
    )


def house(count=2):
    rooms = auto_pack_floorplan_rooms([room(i) for i in range(count)])
    rooms[0].furniture = [
        {
            "item_id": f"lamp{i}",
            "type": "lamp",
            "x": 50 + i,
            "y": 88,
            "w": 20,
            "h": 20,
            "placed_by": "user",
            "custom": {"n": i},
        }
        for i in range(9)
    ]
    rooms[0].wall_material = "brick"
    rooms[0].lighting = {"level": 0.2}
    return IndoorSpace(
        space_id="indoor",
        place_id="home",
        world_id="world",
        rooms=rooms,
        layout_rev=9,
        backdrop_mode="custom_image",
        custom_backdrop_key="sky",
    )


@pytest.fixture
def site(tmp_path):
    service = MapCompanionService(
        plugin_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path,
        config={"enable_online_routing": False},
        offline_weather_only=True,
    )
    try:
        rid, world, presence, target = service.resolve_active_context()
        space = replace(
            house(),
            space_id=target.indoor_space_id or "site",
            world_id=world.world_id,
            place_id=target.place_id,
        )
        service.storage.upsert_indoor_space(space)
        service.storage.upsert_place(replace(target, indoor_space_id=space.space_id))
        service.storage.upsert_presence(replace(presence, room_id="room1"))
        yield service, rid, space
    finally:
        service.storage.close()


def read(site):
    service, rid, space = site
    return (
        service.storage.get_indoor_space(space.space_id).to_dict(),
        service.storage.get_presence(rid).to_dict(),
    )


def test_overflow_or_name_collision_never_replace_house():
    space = house(8)
    original = space.to_dict()
    with pytest.raises(ValueError, match="8"):
        design_floorplan_rooms("", [{"name": "音乐室"}], existing_space=space)
    with pytest.raises(ValueError, match="room0"):
        design_floorplan_rooms("", [{"name": "书房0"}], existing_space=space)
    assert space.to_dict() == original


def test_append_preserves_unrelated_floor_and_decorations():
    space = house()
    space.add_floor("F2", label="阁楼").rooms.append(room(5, "F2"))
    space._sync_floors_and_rooms(prefer_floors=True)
    before = space.to_dict()
    preview = design_floorplan_rooms("", [{"name": "书房3"}], existing_space=space)
    assert preview.find_floor("F2").to_dict() == before["floors"][1]
    assert space.to_dict() == before
    assert preview.rooms[0].wall_material == "brick"
    assert preview.rooms[0].lighting == {"level": 0.2}
    assert preview.custom_backdrop_key == "sky"
    assert [f["item_id"] for f in preview.rooms[0].furniture] == [
        f"lamp{i}" for i in range(9)
    ]
    assert preview.rooms[0].furniture[-1]["custom"] == {"n": 8}
    assert preview.rooms[0].furniture[-1]["placed_by"] == "user"


@pytest.mark.parametrize("size", range(2, 9))
def test_each_floor_has_connected_paired_doors_on_shared_walls(size):
    inputs = [
        room(i, floor)
        for floor, start in [("F1", 0), ("F2", 10)]
        for i in range(start, start + size)
    ]
    packed = auto_pack_floorplan_rooms(inputs)
    for floor in ("F1", "F2"):
        rooms = {r.room_id: r for r in packed if r.floor_id == floor}
        seen = set()
        queue = [next(iter(rooms))]
        while queue:
            rid = queue.pop()
            if rid in seen:
                continue
            seen.add(rid)
            r = rooms[rid]
            for d in r.doorways:
                if d["to_room_id"] == "exterior":
                    continue
                target = rooms[d["to_room_id"]]
                x, y = d["x"], d["y"]
                assert any(
                    (other["x"], other["y"], other["to_room_id"]) == (x, y, rid)
                    for other in target.doorways
                )
                for side in (r, target):
                    assert (
                        x in (side.x, side.x + side.w)
                        and side.y < y < side.y + side.h
                        or y in (side.y, side.y + side.h)
                        and side.x < x < side.x + side.w
                    )
                queue.append(target.room_id)
        assert seen == set(rooms)


async def test_preview_reject_and_approve_once(site):
    service, rid, space = site
    before = read(site)
    args = {"space_name": "书屋", "rooms_spec": [{"name": "茶室"}], "role_id": rid}
    draft = await service.design_indoor_floorplan(**args)
    assert read(site) == before
    assert draft["preview_only"] and not draft["applied"] and draft["room_count"] == 3
    pid = draft["pending_proposal"]["proposal_id"]
    assert (await service.decide_room_proposal(pid, "reject", role_id=rid))[
        "decision"
    ] == "rejected"
    assert read(site) == before
    draft = await service.design_indoor_floorplan(**args)
    proposal = draft["pending_proposal"]
    pid = proposal["proposal_id"]
    assert (await service.decide_room_proposal(pid, "approve", role_id=rid))[
        "decision"
    ] == "approved"
    after, presence = read(site)
    assert after == proposal["preview_space"] and after["layout_rev"] == 10
    assert presence == before[1]
    assert (
        service.storage.get_indoor_revision(space.space_id, 9)["snapshot"] == before[0]
    )
    assert service.storage.get_indoor_revision(space.space_id, 10)["snapshot"] == after
    assert (await service.decide_room_proposal(pid, "approve", role_id=rid))[
        "already_decided"
    ]
    assert read(site) == (after, presence)


async def test_same_name_requires_id_and_changed_version_cannot_apply(site):
    service, rid, space = site
    space.rooms[1].name = space.rooms[0].name
    service.storage.upsert_indoor_space(space)
    before = read(site)
    with pytest.raises(ValueError, match="room0.*room1"):
        await service.design_indoor_floorplan(
            space_name="", rooms_spec=[{"name": "书房0"}]
        )
    assert read(site) == before
    draft = await service.design_indoor_floorplan(
        space_name="",
        mode="update",
        rooms_spec=[{"room_id": "room1", "name": "琴房"}],
        base_rev=9,
    )
    preview = draft["pending_proposal"]["preview_space"]
    assert preview["rooms"][0] == before[0]["rooms"][0]
    assert preview["rooms"][1]["name"] == "琴房"
    service.storage.upsert_indoor_space(replace(space, layout_rev=10))
    changed = read(site)
    decided = await service.decide_room_proposal(
        draft["pending_proposal"]["proposal_id"], "approve", role_id=rid
    )
    assert decided["decision"] == "pending" and decided["conflict"]
    assert read(site) == changed


async def test_rebuild_stale_backdrop_failure_rollback_and_commit(site, monkeypatch):
    service, rid, space = site
    before = read(site)
    args = {
        "space_name": "",
        "mode": "rebuild",
        "rooms_spec": [{"name": "大厅", "room_id": "new"}],
    }
    draft = await service.design_indoor_floorplan(**args)
    assert read(site) == before
    proposal = draft["pending_proposal"]
    assert any("移除" in change for change in proposal["diff_summary"])
    assert proposal["preview_space"]["custom_backdrop_key"] == "sky"
    service.storage.upsert_indoor_space(replace(space, custom_backdrop_key="cloud"))
    changed = read(site)
    decision = await service.decide_room_proposal(
        proposal["proposal_id"], "approve", role_id=rid
    )
    assert decision["conflict"] and read(site) == changed

    draft = await service.design_indoor_floorplan(**args)
    pid = draft["pending_proposal"]["proposal_id"]
    with monkeypatch.context() as patch:
        patch.setattr(
            service.storage, "update_indoor_proposal_status", lambda *args: None
        )
        with pytest.raises(ValueError, match="提案状态"):
            await service.decide_room_proposal(pid, "approve")
    assert read(site) == changed
    assert not service.storage.get_indoor_revision(space.space_id, 10)
    assert service.storage.get_indoor_proposal(pid)["status"] == "pending"
    approved = await service.decide_room_proposal(pid, "approve")
    assert approved["result"]["rollback_snapshot_id"]
    after, presence = read(site)
    assert after == draft["pending_proposal"]["preview_space"]
    assert presence["room_id"] == "new"


async def test_invalid_target_refuses_without_changes(site):
    service, _, space = site
    before = read(site)
    for args in [
        {"place_id": "missing"},
        {"world_id": "elsewhere"},
        {"space_id": "old"},
        {"base_rev": 8},
        {"mode": "guess"},
        {"mode": "update", "rooms_spec": [{"room_id": "gone"}]},
    ]:
        with pytest.raises(ValueError):
            await service.design_indoor_floorplan(
                **{"space_name": "", "rooms_spec": [{"name": "音乐室"}], **args}
            )
    assert read(site) == before
    assert service.list_room_proposals(space_id=space.space_id)["count"] == 0


async def test_tool_paths_do_not_auto_approve_existing_rooms(site):
    service, _, space = site
    before = read(site)
    operations = [
        (
            "design_floorplan",
            "design_floorplan",
            {"mode": "rebuild", "rooms": [{"name": "新客厅"}]},
        ),
        ("edit_indoor", "indoor_layout", {"action": "delete_room", "room_id": "room1"}),
    ]
    for action, domain, params in operations:
        params.update(space_id=space.space_id, base_rev=9, user_approved=True)
        out = await _dispatch_tool_call(
            service, "map_room_studio", {"action": action, "params_json": params}
        )
        assert not out["isError"]
        preview = json.loads(out["content"][0]["text"])
        result = await service.execute_cocreate_action(
            {"action": "world_studio", "domain": domain, "patch": params}
        )
        for item in (preview, result):
            assert (
                item["preview_only"]
                and not item["applied"]
                and "尚未应用" in item["message"]
            )
        assert read(site) == before


async def test_new_house_writes_once_and_stays_at_home(site):
    service, _, space = site
    before = read(site)
    home = service.storage.get_place(space.world_id, space.place_id)
    service.storage.upsert_place(
        replace(home, place_id="library", name="图书馆", indoor_space_id="")
    )
    result = await service.design_indoor_floorplan(
        space_name="",
        place_id="library",
        base_rev=0,
        rooms_spec=[{"name": "阅览室", "furniture": ["lamp"]}],
    )
    assert result["applied"] and result["room_count"] == 1
    assert result["indoor_space"]["rooms"][0]["furniture"][0]["type"] == "lamp"
    assert read(site) == before
    assert service.storage.get_indoor_revision(result["space_id"], 1)
    with pytest.raises(ValueError, match="版本"):
        await service.design_indoor_floorplan(
            space_name="",
            place_id="library",
            base_rev=0,
            rooms_spec=[{"name": "阅览室"}],
        )


def test_explicit_layout_disconnected_floor_and_custom_canvas():
    with pytest.raises(ValueError, match="连通"):
        design_floorplan_rooms(
            "",
            [
                {"name": "A", "bounds": [0, 0, 100, 100]},
                {"name": "B", "bounds": [200, 100, 100, 100]},
            ],
        )
    space = house()
    space.viewbox = "-200 30 1000 550"
    draft = design_floorplan_rooms("", [{"name": "C"}], existing_space=space)
    assert all(
        -200 <= r.x < r.x + r.w <= 800 and 30 <= r.y < r.y + r.h <= 580
        for r in draft.rooms
    )


def test_update_one_item_preserves_siblings_and_extension_fields():
    space = house()
    before = space.to_dict()
    patch = {"room_id": "room0", "furniture": [{"item_id": "lamp3", "label": "新灯名"}]}
    draft = design_floorplan_rooms("", [patch], mode="update", existing_space=space)
    furniture = draft.rooms[0].furniture
    original = before["rooms"][0]["furniture"]
    assert len(furniture) == 9
    assert furniture[:3] == original[:3] and furniture[4:] == original[4:]
    assert furniture[3]["custom"] == {"n": 3} and furniture[3]["placed_by"] == "user"
    assert furniture[3]["label"] == "新灯名"
    assert space.to_dict() == before
    with pytest.raises(ValueError, match="家具"):
        design_floorplan_rooms(
            "",
            [{"room_id": "room0", "furniture": [{"item_id": "old"}]}],
            mode="update",
            existing_space=space,
        )


def test_append_new_floor_never_reflows_a_full_floor():
    space = house(8)
    before = space.to_dict()
    draft = design_floorplan_rooms(
        "", [{"name": "音乐室", "floor_id": "F2"}], existing_space=space
    )
    assert draft.find_floor("F1").to_dict() == before["floors"][0]
    assert len(draft.rooms) == 9 and len(draft.find_floor("F2").rooms) == 1


def test_design_rejects_mixed_manual_and_automatic_geometry():
    with pytest.raises(ValueError, match="范围"):
        design_floorplan_rooms(
            "", [{"name": "音乐室", "bounds": [20, 30, 100, 100]}, {"name": "厨房"}]
        )
