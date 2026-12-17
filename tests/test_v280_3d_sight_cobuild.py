"""Backend Tests for Atomic Co-Building, Bot Dual-Channel Map Sight,
SSE Ring Buffer, and Deep Companion Ecosystem Fusion.
"""

from __future__ import annotations

import base64
import asyncio
import io
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main as plugin_main
from bridges.companion_bridge import CompanionBridge, ROOM_SYNC_SCHEMA, estimate_compact_tokens
from bridges.memory_bridge import MemoryBridge, build_geo_metadata
from bridges.scene_art_bridge import SceneArtBridge
from bridges.web_server import MapWebServer
from core.indoor_3d_schema import (
    FURNITURE_CATALOG_V280,
    MAX_HISTORY_REVISIONS_PER_SPACE,
    MAX_VOXEL_BLOCKS_PER_SPACE,
    apply_cobuild_operations,
    classify_cobuild_autonomy,
    export_room_blueprint,
    import_room_blueprint,
    summarize_cobuild_ops,
)
from core.map_service import MAP_SKILL_TOOL_NAMES, MapCompanionService
from core.spatial_renderer import (
    MAX_RENDERED_JPEG_BYTES,
    VisionSnapshotCache,
    render_map_snapshot_jpeg,
    render_room_snapshot_jpeg,
)
from core.sse_hub import CANONICAL_SSE_EVENTS, SSEEventHub
from core.world_context_writer import (
    MAX_WORLD_CONTEXT_TOKENS,
    build_world_live_context,
    estimate_context_tokens,
)
from core.world_models import IndoorSpace, PlaceNode, RoomSpec


def _make_sample_room_image(
    *,
    wall_rgb: tuple[int, int, int] = (242, 232, 218),
    floor_rgb: tuple[int, int, int] = (176, 130, 88),
    accent_rgb: tuple[int, int, int] = (198, 108, 76),
    size: tuple[int, int] = (320, 240),
    fmt: str = "JPEG",
) -> bytes:
    img = Image.new("RGB", size, wall_rgb)
    draw = ImageDraw.Draw(img)
    w, h = size
    # Top wall, bottom floor, accent furniture block in center
    draw.rectangle((0, int(h * 0.58), w, h), fill=floor_rgb)
    draw.rectangle((int(w * 0.25), int(h * 0.35), int(w * 0.72), int(h * 0.72)), fill=accent_rgb)
    draw.ellipse((int(w * 0.78), int(h * 0.12), int(w * 0.90), int(h * 0.28)), fill=(255, 232, 168))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_service(tmp_dir: Path, config: dict[str, Any] | None = None) -> MapCompanionService:
    return MapCompanionService(
        plugin_root=ROOT,
        data_dir=tmp_dir / "data",
        config=config or {},
        offline_weather_only=True,
    )


# ----------------------------------------- 1. Schema, Voxels & Co-Build Ops


def test_schema_v280_catalog_voxels_caps_and_non_destructive_cobuild():
    # Catalog must include >= 70 architectural 3D models + all legacy furniture types
    assert len(FURNITURE_CATALOG_V280) >= 70
    for expected in (
        "double_bed", "grand_piano", "upright_piano", "l_sofa", "fireplace",
        "fairy_lights", "photo_frame", "hot_drink", "flower_vase", "cake_stand",
        "monstera", "bonsai", "sakura_tree", "bathtub", "coffee_bar", "stage",
    ):
        assert expected in FURNITURE_CATALOG_V280

    space = IndoorSpace.from_dict(
        {
            "space_id": "sp_test_1",
            "place_id": "pl_home",
            "world_id": "w_test",
            "name": "暖光公寓",
            "rooms": [
                {
                    "room_id": "living_1",
                    "name": "客厅",
                    "kind": "living",
                    "x": 36, "y": 46, "w": 360, "h": 240,
                    "furniture": [
                        {"item_id": "usr_sofa", "type": "sofa", "label": "我的米白沙发", "x": 60, "y": 70, "w": 118, "h": 46, "placed_by": "user"},
                    ],
                }
            ],
        }
    )
    assert space.render_mode == "2d"
    assert space.layout_rev == 1

    # Optimistic base_rev conflict check
    conflict = apply_cobuild_operations(
        space,
        [{"op": "place_item", "type": "flower_vase", "label": "白玫瑰"}],
        room_id="living_1",
        actor="bot",
        base_rev=99,
    )
    assert conflict["ok"] is False
    assert conflict["conflict"] is True
    assert conflict["current_rev"] == 1

    # Place item at colliding coords -> MUST NOT touch user's sofa, MUST nudge new item away!
    res = apply_cobuild_operations(
        space,
        [
            {"op": "place_item", "type": "armchair", "label": "角落单椅", "x": 60, "y": 70},
            {"op": "set_lighting", "ambient_preset": "cozy_lamp", "lamps_on": True, "curtain_open": False},
        ],
        room_id="living_1",
        actor="bot",
        base_rev=1,
    )
    assert res["ok"] is True
    new_sp: IndoorSpace = res["space"]
    assert new_sp.layout_rev == 2
    rm = new_sp.find_room("living_1")
    assert rm is not None
    # User's sofa untouched at exact original coordinates
    usr_sofa = next(i for i in rm.furniture if i["item_id"] == "usr_sofa")
    assert usr_sofa["x"] == 60.0 and usr_sofa["y"] == 70.0 and usr_sofa["placed_by"] == "user"
    for invalid in (
        [{"op": "set_lighting"}] * 33,
        [{"op": "remove_item", "item_id": "stale", "type": "sofa"}],
        [{"op": "rotate_item", "item_id": "usr_sofa", "room_id": "stale"}],
    ):
        with pytest.raises(ValueError):
            apply_cobuild_operations(new_sp, invalid)
    assert new_sp.layout_rev == 2 and rm.furniture[0]["item_id"] == "usr_sofa"
    # New bot armchair placed without colliding
    bot_chair = next(i for i in rm.furniture if i["placed_by"] == "bot")
    assert not (bot_chair["x"] == 60.0 and bot_chair["y"] == 70.0)
    assert new_sp.lighting["ambient_preset"] == "cozy_lamp"
    assert new_sp.lighting["curtain_open"] is False

    # Move & rotate
    res2 = apply_cobuild_operations(
        new_sp,
        [
            {"op": "move_item", "item_id": bot_chair["item_id"], "x": 260, "y": 160},
            {"op": "rotate_item", "item_id": bot_chair["item_id"], "rotation": 90},
        ],
        room_id="living_1",
        actor="user",
        base_rev=2,
    )
    assert res2["ok"] is True
    sp2: IndoorSpace = res2["space"]
    assert sp2.layout_rev == 3
    moved_chair = next(i for i in sp2.find_room("living_1").furniture if i["item_id"] == bot_chair["item_id"])
    assert moved_chair["rotation"] == 90

    # Hard cap 4096 blocks/space enforced on normalization
    huge = IndoorSpace.from_dict(
        {
            **sp2.to_dict(),
            "voxels": {
                "grid_unit_m": 0.25,
                "bounds": [32, 16, 24],
                "blocks": [[x, y, z, 1] for x in range(32) for y in range(8) for z in range(20)],
            },
        }
    )
    from core.indoor_3d_schema import normalize_voxels
    nv = normalize_voxels(huge.voxels)
    assert len(nv["blocks"]) == MAX_VOXEL_BLOCKS_PER_SPACE


# ----------------------------------------- 2. Autonomy Gate, Proposals & Timeline


@pytest.mark.asyncio
async def test_autonomy_gate_micro_surprise_vs_major_proposal_and_timeline_restore():
    with tempfile.TemporaryDirectory() as td:
        svc = _make_service(Path(td))
        try:
            # Bot micro-surprise (lighting + flower_vase) applies immediately!
            r_micro = await svc.cobuild_indoor_room(
                {
                    "actor": "bot",
                    "operations": [
                        {"op": "set_lighting", "ambient_preset": "cozy_lamp", "lamps_on": True},
                        {"op": "place_item", "type": "flower_vase", "label": "窗台小雏菊"},
                    ],
                    "narration": "悄悄在窗边插了一支小雏菊，把灯调暖了些",
                }
            )
            assert r_micro["ok"] is True
            assert r_micro["applied"] is True
            assert r_micro["gate"] == "micro_surprise"
            rev_after_micro = r_micro["layout_rev"]
            assert rev_after_micro >= 2

            # Bot major edit (room style overhaul without user approval) -> pending_proposal!
            r_major = await svc.cobuild_indoor_room(
                {
                    "actor": "bot",
                    "operations": [
                        {"op": "set_room_style", "house_style": "washitsu", "flooring": "tatami"},
                        {"op": "place_item", "type": "kotatsu", "label": "和风暖桌"},
                    ],
                    "narration": "要不要把这里改成和风茶室？",
                }
            )
            assert r_major["ok"] is True
            assert r_major["applied"] is False
            assert r_major["gate"] == "proposal_required"
            prop = r_major["pending_proposal"]
            assert prop["status"] == "pending"
            assert prop["proposal_id"].startswith("prop_")

            # List proposals & approve in 1 click
            listed = svc.list_room_proposals(status="pending")
            assert listed["count"] == 1
            decided = await svc.decide_room_proposal(prop["proposal_id"], "approve")
            assert decided["ok"] is True
            assert decided["decision"] == "approved"
            assert decided["result"]["applied"] is True
            assert decided["result"]["indoor_space"]["house_style"] == "washitsu"

            # Check bounded history & 1-click restore back to initial rev=1
            hist = svc.list_room_history()
            assert hist["count"] >= 2
            restored = await svc.restore_room_history(1)
            assert restored["ok"] is True
            assert restored["restored_from_rev"] == 1
            assert restored["layout_rev"] > decided["result"]["layout_rev"]

            # Export/import compact blueprint (4-12 KB safe for QQ groups)
            bp = svc.export_room_blueprint()
            assert bp["compact_code"].startswith("MCBP1:")
            assert bp["json_bytes"] < 16 * 1024
            request = {"compact_code": bp["compact_code"], "mode": "replace"}
            preview = await svc.import_room_blueprint(request)
            assert preview["preview"] and preview["room_count"] == 1
            assert svc.list_room_history()["current_rev"] == restored["layout_rev"]
            imp = await svc.import_room_blueprint({**request, **preview, "confirm": True})
            assert imp["ok"] is True
            assert imp["layout_rev"] > restored["layout_rev"]
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_room_history_uses_exact_row_and_blueprint_copy_replays_once(tmp_path: Path):
    from core.indoor_3d_schema import compact_space_snapshot
    svc = _make_service(tmp_path)
    try:
        rid, world, _, place = svc.resolve_active_context()
        space = svc._existing_room_space(rid, place.indoor_space_id)
        target = dict(role_id=rid, world_id=world.world_id, space_id=space.space_id)
        snap = {**compact_space_snapshot(space), "name": "first"}
        svc.storage.save_indoor_revision(space_id=space.space_id, layout_rev=1, snapshot=snap,
                                         actor="user", summary="first")
        with pytest.raises(ValueError):
            svc.storage.save_indoor_revision(space_id=space.space_id, layout_rev=1,
                                              snapshot={**snap, "name": "second"}, actor="user", summary="second")
        # Simulate a legacy database that already contained duplicate revision numbers.
        with svc.storage.transaction() as conn:
            conn.execute(
                """INSERT INTO indoor_revisions(space_id, layout_rev, actor, summary, snapshot_json, created_at)
                VALUES(?, 1, 'user', 'second', ?, '2025-01-01T00:00:00Z')""",
                (space.space_id, json.dumps({**snap, "name": "second"})),
            )
        rows = svc.list_room_history(**target)["revisions"]
        first = next(r for r in rows if r["summary"] == "first")
        assert first["revision_id"] == first["rev_id"]
        with pytest.raises(ValueError):
            await svc.restore_room_history(1, **target)
        with pytest.raises(ValueError):
            await svc.restore_room_history(1, revision_id=first["rev_id"], base_rev=99, **target)
        with pytest.raises(ValueError):
            await svc.restore_room_history(1, revision_id=999999, base_rev=1, **target)
        assert svc.list_room_history(**target)["current_rev"] == 1
        restored = await svc.restore_room_history(1, revision_id=first["rev_id"], base_rev=1, **target)
        assert restored["indoor_space"]["name"] == "first"
        with pytest.raises(ValueError):
            svc.export_room_blueprint(**target, base_rev=1)
        exported = svc.export_room_blueprint(**target, base_rev=2, entire_space=True)
        assert exported["world_id"] == world.world_id and exported["base_rev"] == 2
        source = {**target, "compact_code": exported["compact_code"], "mode": "copy"}
        preview = await svc.import_room_blueprint(source)
        confirm = {**source, **preview, "confirm": True, "request_id": "copy-1"}
        first, second = await asyncio.gather(svc.import_room_blueprint(confirm), svc.import_room_blueprint(confirm))
        assert first["space_id"] == second["space_id"] and first["world_id"] == second["world_id"]
        assert bool(first.get("deduplicated")) != bool(second.get("deduplicated"))
        assert len(svc.storage.list_worlds(rid)) == 2
        with pytest.raises(ValueError):
            await svc.import_room_blueprint({**confirm, "mode": "replace"})
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_proposal_preserves_reviewed_ids_and_rechecks_scope_revision_and_commit(tmp_path: Path):
    svc = _make_service(tmp_path)
    try:
        request = {
            "actor": "bot", "user_approved": "false", "active_cobuild_session": True,
            "operations": [{"op": "set_room_style", "house_style": "cabin"},
                           {"op": "place_item", "type": "flower_vase"}],
        }
        proposal = (await svc.cobuild_indoor_room(request))["pending_proposal"]
        pid = proposal["proposal_id"]
        assert not svc.list_room_proposals(scope="group")["proposals"]
        with pytest.raises(ValueError):
            await svc.decide_room_proposal(pid, "approve", role_id="other")
        with patch.object(svc.storage, "update_indoor_proposal_status", side_effect=OSError("interrupted")):
            with pytest.raises(OSError):
                await svc.decide_room_proposal(pid, "approve")
        assert svc.storage.get_indoor_proposal(pid)["status"] == "pending"
        assert svc.list_room_history()["current_rev"] == proposal["base_rev"]
        accepted = await svc.decide_room_proposal(pid, "approve")
        selected = proposal["ops"][-1]["item"]["item_id"]
        assert selected in accepted["result"]["highlight_item_ids"]
        assert selected in json.dumps(accepted["result"]["indoor_space"])
        assert (await svc.decide_room_proposal(pid, "reject"))["decision"] == "approved"

        stale = (await svc.cobuild_indoor_room(request))["pending_proposal"]
        await svc.cobuild_indoor_room({"operations": [{"op": "set_lighting", "lamps_on": False}]})
        result = await svc.decide_room_proposal(stale["proposal_id"], "approve")
        assert result["conflict"] and not result["applied"]
        assert svc.storage.get_indoor_proposal(stale["proposal_id"])["status"] == "pending"
        race = (await svc.cobuild_indoor_room(request))["pending_proposal"]
        called = await asyncio.gather(*(svc.decide_room_proposal(race["proposal_id"], d) for d in ("reject", "approve")))
        final = svc.storage.get_indoor_proposal(race["proposal_id"])["status"]
        assert all(not item.get("ok") or item["decision"] == final for item in called)
    finally:
        svc.close()


# ----------------------------------------- 3. Fast PIL Spatial Renderer & RAM Cache

@pytest.mark.asyncio
async def test_blueprint_room_selection_bounds_and_copy_are_non_destructive(tmp_path: Path):
    svc = _make_service(tmp_path)
    try:
        rid, world, before, place = svc.resolve_active_context()
        space = svc.storage.get_indoor_space(place.indoor_space_id)
        selected = space.rooms[0]
        selected.name = "PRIVATE_LABEL"
        selected.furniture[0]["photo_ref"] = "PRIVATE_PHOTO"
        svc.storage.upsert_indoor_space(space)
        export = svc.export_room_blueprint(room_ids=frozenset({selected.room_id}))
        assert len(export["blueprint"]["rooms"]) == 1
        assert "PRIVATE_" not in json.dumps(export["blueprint"])
        request = {"compact_code": export["compact_code"]}
        preview = await svc.import_room_blueprint(request)
        assert preview["mode"] == "copy" and preview["replaced_rooms"] == 0
        with pytest.raises(ValueError):
            await svc.import_room_blueprint({**preview, **request, "mode": "replace", "confirm": True})
        copied = await svc.import_room_blueprint({**preview, **request, "confirm": True})
        assert copied["world_id"] != world.world_id and copied["space_id"] != space.space_id
        assert svc.storage.get_presence(rid) == before
        assert svc.storage.get_indoor_space(space.space_id).rooms[0].name == "PRIVATE_LABEL"
        rooms = [{"id": f"r{n}", "name": "长中文房间名" * 5, "floor_id": f"F{1 + n // 4}"} for n in range(12)]
        rooms[0]["doorways"] = [{"to_room_id": "r1"}, {"to_room_id": "r2"}]
        result = import_room_blueprint({"rooms": rooms}, target_space=space)
        assert len(result.rooms) == 12 and len(result.floors) == 3
        assert len(result.rooms[0].doorways) == 2 and result.rooms[0].name == rooms[0]["name"]
        with pytest.raises(ValueError):
            import_room_blueprint({"rooms": rooms + [{"id": "r12"}]}, target_space=space)
        import gzip
        bomb = "MCBP1:" + base64.b64encode(gzip.compress(b"x" * (512 * 1024 + 1))).decode()
        with pytest.raises(ValueError):
            import_room_blueprint(bomb, target_space=space)
    finally:
        svc.close()


def test_pil_spatial_renderer_performance_and_ram_snapshot_cache():
    with tempfile.TemporaryDirectory() as td:
        svc = _make_service(Path(td))
        try:
            rid, world, presence, place = svc.resolve_active_context()
            space = svc.storage.get_indoor_space(place.indoor_space_id)
            assert space is not None
            space.voxels = {"grid_unit_m": 0.25, "bounds": [32, 16, 24], "blocks": [[2, 0, 2, 1], [2, 1, 2, 14]]}

            # Warmup font & measure render latency
            _ = render_room_snapshot_jpeg(space, presence=presence)
            t0 = time.perf_counter()
            jpeg = render_room_snapshot_jpeg(space, presence=presence, solar_phase="night")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert jpeg.startswith(b"\xff\xd8\xff")
            assert len(jpeg) <= MAX_RENDERED_JPEG_BYTES
            with Image.open(io.BytesIO(jpeg)) as im:
                assert im.size == (768, 512)
            # Crisp fast pure-Python Pillow renderer (generous CI threshold while verifying real speed)
            assert elapsed_ms < 250.0

            # Map renderer
            places = svc.storage.list_places(world.world_id)
            edges = svc.storage.list_edges(world.world_id)
            map_jpg = render_map_snapshot_jpeg(world, places, edges, presence, scope_kind="group")
            assert map_jpg.startswith(b"\xff\xd8\xff")
            assert len(map_jpg) <= MAX_RENDERED_JPEG_BYTES

            # RAM-only snapshot cache TTL & zero disk persistence
            cache = VisionSnapshotCache(ttl_seconds=60.0)
            sample = _make_sample_room_image()
            meta = cache.put(role_id=rid, world_id=world.world_id, target="room", raw_bytes=sample)
            assert meta["storage"] == "ram_only"
            assert meta["bytes"] <= 256 * 1024
            got = cache.get(role_id=rid, world_id=world.world_id, target="room")
            assert got is not None and got.jpeg_bytes.startswith(b"\xff\xd8\xff")
            # Confirm zero snapshot files written under data_dir
            assert not list((Path(td) / "data").glob("*snapshot*"))
        finally:
            svc.close()


# ----------------------------------------- 5. Ambient Context, Group Privacy & LLM Tools


@pytest.mark.asyncio
async def test_world_context_writer_standalone_dedup_and_all_four_llm_tools():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        registered_routes: list[str] = []

        class _FakeCtx:
            def register_web_api(self, path: str, handler: Any, methods: list[str], desc: str) -> None:
                registered_routes.append(path)

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=str(tmp_path / "p_data")):
            plugin = plugin_main.MapCompanionPlugin(
                context=_FakeCtx(),
                config={
                    "user_home_city": "上海",
                    "user_home_lat": 31.2304,
                    "user_home_lng": 121.4737,
                },
            )
        try:
            # Verify core v2.8 Dashboard /page/* routes registered
            for suffix in (
                "/events/poll", "/vision/snapshot",
                "/indoor/cobuild", "/indoor/proposals", "/indoor/history",
                "/indoor/blueprint/export", "/indoor/blueprint/import",
            ):
                assert any(r.endswith(suffix) for r in registered_routes), f"Missing dashboard route {suffix}"

            # Verify 3 consolidated domain LLM tools exist
            for tname in ("map_observe", "map_room_studio", "map_world_edit"):
                assert tname in MAP_SKILL_TOOL_NAMES

            priv_ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True, get_group_id=lambda: "")
            grp_ev = SimpleNamespace(is_private_chat=lambda: False, get_group_id=lambda: "987654321")

            # Standalone @filter.on_llm_request injects when private_companion is NOT connected
            req_priv = SimpleNamespace(system_prompt="You are a companion.")
            await plugin.on_llm_request_ambient_world(priv_ev, req_priv)
            assert "<map_world_live_context>" in req_priv.system_prompt
            assert "上海" in req_priv.system_prompt

            # Strict group privacy filter on @filter.on_llm_request
            req_grp = SimpleNamespace(system_prompt="Group chat.")
            await plugin.on_llm_request_ambient_world(grp_ev, req_grp)
            assert "<map_world_live_context>" in req_grp.system_prompt
            assert "上海" not in req_grp.system_prompt
            assert "co_present" not in req_grp.system_prompt
            assert "distance_km" not in req_grp.system_prompt

            # Auto-skip (ZERO double-injection!) when private_companion bridge IS active!
            registered = SimpleNamespace(
                register_world_provider=lambda plugin_id, **kw: "reg_active_mock",
                unregister_world_provider=lambda reg_id: reg_id == "reg_active_mock",
            )
            assert plugin.companion_bridge.try_register(host_api=registered)
            req_dedup = SimpleNamespace(system_prompt="Base prompt.")
            await plugin.on_llm_request_ambient_world(priv_ev, req_dedup)
            assert req_dedup.system_prompt == "Base prompt."
            assert plugin.companion_bridge.unregister()

            # Tool 1: map_look_around -> returns CallToolResult(content=[TextContent, ImageContent])
            res_img = await plugin.map_look_around(priv_ev, target="room", include_image=True)
            assert hasattr(res_img, "content") and len(res_img.content) == 2
            assert res_img.content[0].type == "text"
            assert res_img.content[1].type == "image"
            assert getattr(res_img.content[1], "mimeType", getattr(res_img.content[1], "mime_type", None)) == "image/jpeg"
            assert base64.b64decode(res_img.content[1].data).startswith(b"\xff\xd8\xff")
            parsed_sight = json.loads(res_img.content[0].text)
            assert parsed_sight["visual_source"].startswith("tier_b:")
            assert parsed_sight["room"]["furniture"]
            assert "user_distance" in parsed_sight

            # Tier-A live WebGL2 snapshot takes priority when cached!
            plugin.service.put_vision_snapshot({"target": "room", "raw_bytes": _make_sample_room_image()})
            res_tier_a = await plugin.map_look_around(priv_ev, target="room", include_image=True)
            assert json.loads(res_tier_a.content[0].text)["visual_source"].startswith("tier_a:")

            svc = plugin.service
            _, world, pres, current = svc.resolve_active_context()
            space = svc.storage.get_indoor_space(current.indoor_space_id)
            other = next(room for room in space.rooms if room.room_id != pres.room_id)
            room = await svc.look_around(target="room", include_image=True, room_id=other.room_id)
            assert room["sight"]["room"]["room_id"] == other.room_id
            assert room["visual_source"].startswith("tier_b:")
            public = await svc.look_around(scope="group", target="room", include_image=True)
            assert public["jpeg_bytes"] is None and public["sight"]["room"] is None
            outside = next(p for p in svc.storage.list_places(world.world_id) if not p.indoor_space_id)
            before = svc.storage.write_revision
            await svc.look_around(place_id=outside.place_id, target="room", include_image=False)
            assert svc.storage.write_revision == before
            assert not svc.storage.get_place(world.world_id, outside.place_id).indoor_space_id
            with pytest.raises(ValueError):
                svc.put_vision_snapshot({"raw_bytes": _make_sample_room_image(), "layout_rev": space.layout_rev + 1})
            space.layout_rev += 1
            svc.storage.upsert_indoor_space(space)
            after = await svc.look_around(target="room", include_image=True)
            assert after["visual_source"].startswith("tier_b:")

            # Text-only fallback when include_image=False & group privacy stripping
            res_grp = await plugin.map_look_around(grp_ev, target="room", include_image=False)
            assert len(res_grp.content) == 1
            grp_sight = json.loads(res_grp.content[0].text)
            assert "user_distance" not in grp_sight
            assert "co_present" not in grp_sight

            # Tool 2: map_cobuild_room (micro-surprise immediate vs major proposal)
            out_micro = await plugin.map_cobuild_room(
                priv_ev,
                operations_json=json.dumps([{"op": "place_item", "type": "hot_drink", "label": "热洋甘菊茶"}]),
                narration="给你泡了一杯热茶",
            )
            assert "已完成房间共创" in out_micro

            out_prop = await plugin.map_cobuild_room(
                priv_ev,
                operations_json=json.dumps([{"op": "set_room_style", "house_style": "loft"}]),
                user_approved=False,
            )
            assert "待确认装修提案" in out_prop

            # Tool 3: map_pin_memory (memory capsule + photo_pin)
            out_mem = await plugin.map_pin_memory(
                priv_ev,
                kind="memory",
                title="一起布置窗台",
                content="今天在窗边放了热茶和小雏菊",
            )
            assert "已封存地点回忆胶囊" in out_mem
            out_pin = await plugin.map_pin_memory(
                priv_ev,
                kind="photo_pin",
                title="暖光午后留影",
            )
            assert "照片图钉" in out_pin

            # Tool 4: map_check_world (nearby / route / weather / memories / album)
            for m in ("nearby", "route", "weather", "memories", "album"):
                raw_check = await plugin.map_check_world(priv_ev, mode=m)
                parsed_check = json.loads(raw_check)
                assert parsed_check["mode"] == m
            # Group route check MUST NOT leak user city
            grp_route = json.loads(await plugin.map_check_world(grp_ev, mode="route"))
            assert "上海" not in json.dumps(grp_route, ensure_ascii=False)
        finally:
            plugin.service.close()


# ----------------------------------------- 6. SSE Ring Buffer, REST API & Ecosystem Fusion


@pytest.mark.asyncio
async def test_sse_ring_buffer_rest_routes_and_companion_ecosystem_fusion():
    # Confirm all canonical events exist
    for ev_name in (
        "room_cobuild_delta", "room_proposal_created", "room_proposal_decided",
        "indoor_layout_updated", "world_updated", "photo_pinned",
        "memory_added", "memory_deleted", "itinerary_updated", "user_device_update",
    ):
        assert ev_name in CANONICAL_SSE_EVENTS

    with tempfile.TemporaryDirectory() as td:
        svc = _make_service(Path(td), config={"user_home_city": "杭州"})
        server = MapWebServer(svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(server.app)) as client:
            try:
                # 1. Upload live WebGL snapshot via REST
                sample_b64 = base64.b64encode(_make_sample_room_image()).decode("ascii")
                r_snap = await client.post("/api/vision/snapshot", json={"target": "room", "base64": sample_b64})
                assert r_snap.status == 200
                assert (await r_snap.json())["data"]["cached"] is True

                # 2. User co-build placement via REST (advances layout_rev & records timeline)
                r_init = await client.post(
                    "/api/indoor/cobuild",
                    json={
                        "actor": "user",
                        "operations": [{"op": "place_item", "type": "flower_vase", "label": "暖光花瓶"}],
                    },
                )
                assert r_init.status == 200
                init_data = (await r_init.json())["data"]
                assert init_data["ok"] is True and init_data["applied"] is True
                cur_rev = init_data["layout_rev"]

                # 3. Atomic co-build via REST + base_rev conflict (409)
                r_conflict = await client.post(
                    "/api/indoor/cobuild",
                    json={"base_rev": 999, "operations": [{"op": "place_item", "type": "flower_vase"}]},
                )
                assert r_conflict.status == 409

                r_cb = await client.post(
                    "/api/indoor/cobuild",
                    json={
                        "actor": "bot",
                        "base_rev": cur_rev,
                        "operations": [{"op": "set_room_style", "house_style": "french"}],
                    },
                )
                assert r_cb.status == 200
                prop_id = (await r_cb.json())["data"]["pending_proposal"]["proposal_id"]

                # 4. Approve proposal via REST
                r_props = await client.get("/api/indoor/proposals")
                assert (await r_props.json())["data"]["count"] == 1
                r_dec = await client.post(f"/api/indoor/proposals/{prop_id}/decide", json={"decision": "approve"})
                assert r_dec.status == 200
                assert (await r_dec.json())["data"]["decision"] == "approved"

                # 5. History & restore + blueprint export/import via REST
                r_hist = await client.get("/api/indoor/history")
                assert r_hist.status == 200
                revs = (await r_hist.json())["data"]["revisions"]
                assert len(revs) >= 2
                r_rest = await client.post(f"/api/indoor/history/{revs[-1]['layout_rev']}/restore", json={})
                assert r_rest.status == 200

                r_exp = await client.get("/api/indoor/blueprint/export")
                bp_code = (await r_exp.json())["data"]["compact_code"]
                r_imp = await client.post("/api/indoor/blueprint/import", json={"compact_code": bp_code})
                assert r_imp.status == 200

                # 6. Poll SSE ring buffer (zero active SSE subscribers yet all events captured!)
                r_poll = await client.get("/api/events/poll?since_seq=0")
                assert r_poll.status == 200
                poll_data = (await r_poll.json())["data"]
                ev_types = {e["type"] for e in poll_data["events"]}
                assert "indoor_layout_updated" in ev_types
                assert "room_proposal_created" in ev_types
                assert "room_proposal_decided" in ev_types
                assert "room_cobuild_delta" in ev_types

                # 7. Deep Companion Ecosystem Fusion:
                # (a) Cottage houseStyle sync (preserves 10 functional stations!)
                patched_payloads: list[dict[str, Any]] = []
                fake_host = SimpleNamespace(
                    get_today_outfit=lambda: {"summary": "米白色针织开衫与百褶长裙"},
                    get_cottage_room_layout=lambda: {"version": 1, "houseStyle": "coastal", "items": {"station_1": {"x": 1}}},
                    patch_cottage_room_layout=lambda payload, **kw: (patched_payloads.append(dict(payload)) or {"ok": True}),
                )
                cbridge = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)
                cbridge._host_api = fake_host
                push_res = cbridge.sync_cottage_house_style("french", direction="push")
                assert push_res["schema"] == ROOM_SYNC_SCHEMA
                assert push_res["synced"] is True
                assert patched_payloads[0]["houseStyle"] == "french"
                assert patched_payloads[0]["preserve_stations"] is True
                assert "items" not in patched_payloads[0]  # NEVER overwrites Cottage capability stations!

                pull_res = cbridge.sync_cottage_house_style(direction="pull")
                assert pull_res["synced"] is True and pull_res["house_style"] == "coastal"

                # (b) Room interaction updates recent_room_change in get_live_location (<= 120 tokens!)
                cbridge.on_presence_interaction(
                    {"action": "lamp_toggle", "room_name": "客厅", "item_label": "暖黄落地灯"}
                )
                live_priv = cbridge.get_live_location({"scope_kind": "private"})
                assert live_priv is not None
                assert estimate_compact_tokens(live_priv["prompt_context"]) <= 120
                assert "暖黄落地灯" in live_priv["prompt_context"].get("recent_room_change", "")
                live_grp = cbridge.get_live_location({"scope_kind": "group"})
                assert "co_present" not in live_grp["prompt_context"]
                assert "user_city" not in live_grp["prompt_context"]

                # (c) SceneArtBridge reads today_outfit + 3D room furnishings/palette/lighting
                art_bridge = SceneArtBridge(svc, host_api_fn=lambda: fake_host, companion_bridge=cbridge)
                preview = await art_bridge.preview_scene_prompt(prompt_mode="blend_scene", refine_prompt_with_llm=False)
                assert "米白色针织开衫" in preview["prompt"]
                assert "room interior details:" in preview["prompt"]
                # custom_priority focuses tightly on user visual direction without boilerplate bloat
                pri_prev = await art_bridge.preview_scene_prompt(
                    custom_note="close-up portrait by warm lamp window", prompt_mode="custom_priority", refine_prompt_with_llm=False
                )
                assert "close-up portrait by warm lamp window" in pri_prev["prompt"]
                assert pri_prev["prompt_mode"] == "custom_priority"

                # (d) MemoryBridge writes geo_room_id / geo_room_name / geo_event_kind strictly in metadata (never tags!)
                place = svc.resolve_active_context()[3]
                meta = build_geo_metadata(
                    "w1", place, room_id="living_1", room_name="客厅", event_kind="co_build_milestone"
                )
                assert meta["geo_room_id"] == "living_1"
                assert meta["geo_room_name"] == "客厅"
                assert meta["geo_event_kind"] == "co_build_milestone"
                assert "tags" not in meta
                recorded_calls: list[dict[str, Any]] = []
                from memory_fixture import private_target

                svc.attach_hooks(memory_target_fn=private_target())
                fake_mem_bridge = SimpleNamespace(
                    record_capsule=lambda **kw: recorded_calls.append(kw) or "capsule_1",
                )
                mbridge = MemoryBridge(svc)
                mbridge.record_memory(
                    role_id="companion",
                    world_id=place.world_id,
                    place=place,
                    title="摆上钢琴",
                    content="一起布置好了角落",
                    room_id="living_1",
                    room_name="客厅",
                    geo_event_kind="room_build",
                    external_bridge=fake_mem_bridge,
                )
                assert recorded_calls and "tags" not in recorded_calls[0]
                assert recorded_calls[0]["metadata"]["geo_room_id"] == "living_1"
                assert recorded_calls[0]["metadata"]["geo_event_kind"] == "room_build"
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_proposal_reject_revision_cap_mcp_types_and_group_poll_privacy():
    import mcp.types as mcp_types

    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        svc = _make_service(tmp_path)
        try:
            # 1. Proposal rejection keeps space untouched & broadcasts room_proposal_decided
            r_prop = await svc.cobuild_indoor_room(
                {
                    "actor": "bot",
                    "operations": [{"op": "set_room_style", "house_style": "cabin"}],
                }
            )
            assert r_prop["applied"] is False
            pid = r_prop["pending_proposal"]["proposal_id"]
            rev_before = r_prop["layout_rev"]
            rej = await svc.decide_room_proposal(pid, "reject")
            assert rej["decision"] == "rejected"
            assert rej["proposal"]["status"] == "rejected"
            assert svc.list_room_proposals(status="pending")["count"] == 0
            # Verify layout_rev did NOT advance
            hist_now = svc.list_room_history()
            assert hist_now["current_rev"] == rev_before

            # 2. Explicit active_cobuild_session allows immediate major edit
            svc.mark_cobuild_session_active(active=True)
            r_active = await svc.cobuild_indoor_room(
                {
                    "actor": "bot",
                    "operations": [{"op": "set_room_style", "house_style": "cabin"}],
                }
            )
            assert r_active["applied"] is True
            assert r_active["gate"] == "approved"
            svc.mark_cobuild_session_active(active=False)

            # 3. Timeline snapshots strictly capped at MAX_HISTORY_REVISIONS_PER_SPACE (20)
            for idx in range(24):
                await svc.cobuild_indoor_room(
                    {
                        "actor": "user",
                        "operations": [{"op": "set_lighting", "lamps_on": (idx % 2 == 0)}],
                    }
                )
            hist_all = svc.list_room_history(limit=50)
            assert hist_all["count"] <= MAX_HISTORY_REVISIONS_PER_SPACE

            # 4. Group /api/events/poll strictly strips user_device_update & private_pair pins/memories
            svc._schedule_broadcast("user_device_update", {"city": "秘密城市", "lat": 31.2})
            svc.pin_photo({"caption": "私密留影", "visibility": "private_pair"})
            svc.pin_photo({"caption": "公开风景", "visibility": "public"})
            svc.add_memory({"title": "私密回忆", "content": "只有我们知道", "visibility": "private_pair"})
            svc.add_memory({"title": "公开见闻", "content": "街角音乐会很棒", "visibility": "public"})

            grp_poll = svc.poll_sse_events(since_seq=0, scope="group")
            grp_types = [e["type"] for e in grp_poll["events"]]
            assert "user_device_update" not in grp_types
            grp_dump = json.dumps(grp_poll["events"], ensure_ascii=False)
            assert "秘密城市" not in grp_dump
            assert "私密留影" not in grp_dump
            assert "私密回忆" not in grp_dump
            assert "公开风景" in grp_dump
            assert "公开见闻" in grp_dump
        finally:
            svc.close()

        # 5. Verify real mcp.types.CallToolResult + ImageContent & disabled tool guards on all 4 tools
        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=str(tmp_path / "p2_data")):
            plugin = plugin_main.MapCompanionPlugin(context=None, config={})
        try:
            ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True, get_group_id=lambda: "")
            res_real_mcp = await plugin.map_look_around(ev, target="room", include_image=True)
            assert isinstance(res_real_mcp, mcp_types.CallToolResult)
            assert isinstance(res_real_mcp.content[0], mcp_types.TextContent)
            assert isinstance(res_real_mcp.content[1], mcp_types.ImageContent)

            # Disable all 3 domain tools and confirm clean runtime guard across legacy + domain entry points
            await plugin.service.toggle_skill_tools(
                {
                    "disabled_llm_tools": [
                        "map_observe",
                        "map_room_studio",
                        "map_world_edit",
                    ]
                }
            )
            assert "关闭" in str(await plugin.map_look_around(ev))
            assert "关闭" in str(await plugin.map_cobuild_room(ev, "[]"))
            assert "关闭" in str(await plugin.map_pin_memory(ev, content="x"))
            assert "关闭" in str(await plugin.map_check_world(ev))
        finally:
            plugin.service.close()


def test_r2_summarize_cobuild_ops_uses_actual_nested_item_labels():
    """Regression test for Round 2 Fix #4: summarize_cobuild_ops must read op['item'] instead of defaulting to 书桌."""
    space = IndoorSpace.from_dict(
        {
            "space_id": "sp_r2_sum",
            "place_id": "pl_home",
            "world_id": "w_test",
            "name": "暖光公寓",
            "rooms": [
                {
                    "room_id": "bedroom",
                    "name": "卧室",
                    "kind": "bedroom",
                    "x": 36, "y": 254, "w": 244, "h": 148,
                    "furniture": [],
                }
            ],
        }
    )

    # Direct applied_ops nested item payload (flower_vase with & without custom label)
    room = space.find_room("bedroom")
    direct_lines = summarize_cobuild_ops(
        [
            {"op": "place_item", "room_id": "bedroom", "item": {"type": "flower_vase", "label": "鲜花陶瓷花瓶"}},
            {"op": "place_item", "room_id": "bedroom", "item": {"type": "flower_vase"}},
            {"op": "move_item", "room_id": "bedroom", "item": {"item_id": "it_1", "type": "floor_lamp", "label": "床头落地灯"}},
            {"op": "rotate_item", "room_id": "bedroom", "item_id": "it_2", "type": "armchair", "label": "单人扶手椅"},
            {"op": "remove_item", "room_id": "bedroom", "item_id": "it_3", "type": "tea_table", "label": "矮茶案"},
        ],
        target_room=room,
    )
    assert direct_lines[0] == "在卧室摆放「鲜花陶瓷花瓶」"
    assert direct_lines[1] == f"在卧室摆放「{FURNITURE_CATALOG_V280['flower_vase']['zh']}」"
    assert "书桌" not in " ".join(direct_lines)
    assert "床头落地灯" in direct_lines[2]
    assert "单人扶手椅" in direct_lines[3]
    assert "矮茶案" in direct_lines[4]

    # Full end-to-end apply_cobuild_operations -> summarize_cobuild_ops
    placed = apply_cobuild_operations(
        space,
        [{"op": "place_item", "type": "flower_vase", "label": "白玫瑰花瓶"}],
        room_id="bedroom",
        actor="bot",
        base_rev=1,
    )
    assert placed["ok"] is True
    assert any("白玫瑰花瓶" in s for s in placed["diff_summary"])
    assert not any("书桌" in s for s in placed["diff_summary"])

    vase_id = placed["applied_ops"][0]["item"]["item_id"]
    rotated = apply_cobuild_operations(
        placed["space"],
        [
            {"op": "rotate_item", "item_id": vase_id, "delta_deg": 90},
            {"op": "remove_item", "item_id": vase_id},
        ],
        room_id="bedroom",
        actor="user",
        base_rev=2,
    )
    assert rotated["ok"] is True
    assert any("白玫瑰花瓶" in s for s in rotated["diff_summary"])
