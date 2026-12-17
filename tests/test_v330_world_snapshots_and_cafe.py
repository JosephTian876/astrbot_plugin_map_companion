"""v3.3.0 Track 2 Backend Verification:
- Zero-destructive read-only World Template Preview (ZERO SQLite writes)
- Multi-slot World Snapshots (manual profiles + 20-slot auto_pre_* ring buffer)
- Safe apply_world_template 3 modes (new_profile [safe default] | indoor_only | switch_world)
- Atomic 1-click full rollback (world + places + indoor spaces + presence + ui_theme)
- Auto-snapshot capture across switch_world / generate_world_from_persona / import_world_json / ai_remodel_indoor
- Static Cache-Control: no-cache + ETag/304 & main.py Dashboard bridge routes
- Authentic Classic European Cafe archetype (VENUE_STYLE_PRESETS + >=28 collision-free items + warm materials)
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.web_server import MapWebServer  # noqa: E402
from core.indoor_archetypes import (  # noqa: E402
    ARCHETYPE_STYLE_MAP,
    VENUE_STYLE_PRESETS,
    synthesize_archetype_indoor_space,
)
from core.map_service import MapCompanionService  # noqa: E402
from core.world_models import PlaceNode  # noqa: E402
from core.world_snapshots import (  # noqa: E402
    AUTO_SNAPSHOT_RING_BUFFER,
    capture_world_snapshot,
)


def _db_fingerprint(db_path: Path) -> dict[str, Any]:
    """Capture an exact snapshot of EVERY SQLite table for zero-write assertions."""
    conn = sqlite3.connect(db_path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        out: dict[str, Any] = {}
        for tbl in tables:
            out[tbl] = conn.execute(f'SELECT * FROM "{tbl}"').fetchall()
        return out
    finally:
        conn.close()


class TestV330WorldSnapshotsAndCafe(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mc_v330_")
        self.tmp_path = Path(self._tmp.name)
        data_dir = self.tmp_path / "map_data"
        data_dir.mkdir(parents=True, exist_ok=True)
        self.svc = MapCompanionService(
            data_dir=data_dir,
            config={"default_role_id": "role_v330", "default_role_name": "小伴", "ui_theme": "muji_paper"},
            plugin_root=ROOT,
        )

    def tearDown(self) -> None:
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    # 1. Read-Only World Template Preview (ZERO SQLite writes!)
    async def test_preview_world_template_is_strictly_read_only_service_and_http(self) -> None:
        await self.svc.get_bootstrap(role_id="role_v330")
        db_path = self.svc.storage.db_path
        before = _db_fingerprint(db_path)

        prev1 = self.svc.preview_world_template("coastal_cottage")
        self.assertTrue(prev1["read_only"])
        self.assertEqual(prev1["template_id"], "coastal_cottage")
        self.assertEqual(prev1["world"]["world_id"], "coastal_cottage")
        self.assertGreaterEqual(len(prev1["places"]), 3)
        self.assertGreaterEqual(len(prev1["indoor_spaces"]), 1)
        self.assertEqual(prev1["summary"]["place_count"], len(prev1["places"]))
        self.assertGreaterEqual(prev1["summary"]["room_count"], 2)
        self.assertEqual(len(prev1["summary"]["landmarks"]), len(prev1["places"]))

        web = MapWebServer(self.svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(web._build_app())) as client:
            r1 = await client.get("/api/world/templates/coastal_cottage/preview")
            self.assertEqual(r1.status, 200)
            env1 = await r1.json()
            self.assertEqual(env1["status"], "ok")
            d1 = env1["data"]
            self.assertTrue(d1["read_only"])
            self.assertEqual(d1["template_id"], "coastal_cottage")
            self.assertEqual(d1["summary"]["place_count"], len(prev1["places"]))

            r2 = await client.get("/api/world/templates/preview?template_id=jiangnan_courtyard")
            self.assertEqual(r2.status, 200)
            env2 = await r2.json()
            self.assertEqual(env2["status"], "ok")
            d2 = env2["data"]
            self.assertTrue(d2["read_only"])
            self.assertEqual(d2["template_id"], "jiangnan_courtyard")

            r3 = await client.get("/api/world/templates/nonexistent_tpl_xyz/preview")
            self.assertEqual(r3.status, 400)

        after = _db_fingerprint(db_path)
        self.assertEqual(after, before, "Read-only template preview MUST NOT write a single row to SQLite!")

    # 2. Multi-Slot Named Save Profiles & Delete
    async def test_multi_slot_manual_snapshots_crud_http(self) -> None:
        await self.svc.get_bootstrap(role_id="role_v330")
        web = MapWebServer(self.svc, host="127.0.0.1", port=0)

        async with TestClient(TestServer(web._build_app())) as client:
            c1 = await client.post(
                "/api/world/snapshots",
                json={"role_id": "role_v330", "name": "秋日书房方案", "note": "初始暖光布置"},
            )
            self.assertEqual(c1.status, 200)
            env_c1 = await c1.json()
            self.assertEqual(env_c1["status"], "ok")
            s1 = env_c1["data"]["snapshot"] if "snapshot" in env_c1["data"] else env_c1["data"]
            self.assertEqual(s1["slot_kind"], "manual")
            self.assertEqual(s1["name"], "秋日书房方案")
            self.assertEqual(s1["note"], "初始暖光布置")

            c2 = await client.post(
                "/api/world/snapshots",
                json={"role_id": "role_v330", "name": "海畔夏夜方案", "note": "备用布局"},
            )
            self.assertEqual(c2.status, 200)
            env_c2 = await c2.json()
            s2 = env_c2["data"]["snapshot"] if "snapshot" in env_c2["data"] else env_c2["data"]
            self.assertNotEqual(s2["snapshot_id"], s1["snapshot_id"])

            lst = await client.get("/api/world/snapshots?role_id=role_v330")
            self.assertEqual(lst.status, 200)
            env_l = await lst.json()
            self.assertEqual(env_l["status"], "ok")
            ldata = env_l["data"]
            manual_ids = [x["snapshot_id"] for x in ldata["manual_slots"]]
            self.assertIn(s1["snapshot_id"], manual_ids)
            self.assertIn(s2["snapshot_id"], manual_ids)

            d1 = await client.delete(f"/api/world/snapshots/{s1['snapshot_id']}")
            self.assertEqual(d1.status, 200)
            self.assertTrue((await d1.json())["data"]["deleted"])

            lst2 = await client.get("/api/world/snapshots?role_id=role_v330")
            manual_ids2 = [x["snapshot_id"] for x in (await lst2.json())["data"]["manual_slots"]]
            self.assertNotIn(s1["snapshot_id"], manual_ids2)
            self.assertIn(s2["snapshot_id"], manual_ids2)

            d_miss = await client.delete(f"/api/world/snapshots/{s1['snapshot_id']}")
            self.assertEqual(d_miss.status, 400)

    def test_snapshot_pagination_counts_older_manual_saves_and_isolates_corruption(self) -> None:
        rid, world, _, _ = self.svc.resolve_active_context()
        for n in range(66):
            self.svc.storage.insert_world_snapshot(
                snapshot_id=f"save-{n:02}", role_id=rid, world_id=world.world_id,
                slot_kind="manual" if n < 64 else "auto_pre_switch", name="saved", note="",
                bundle_json='{"world":{},"places":[],"indoor_spaces":[]}' if n != 42 else "{",
                presence_json="{}", ui_theme="dawn", created_at=123.0,
            )
        page = self.svc.list_world_snapshots(role_id=rid)
        assert page["total"] == 66 and page["has_more"]
        assert sum(bool(item["damaged"]) for item in page["snapshots"]) == 1
        assert all("bundle_json" not in item for item in page["snapshots"])
        following = self.svc.list_world_snapshots(role_id=rid, cursor=page["next_cursor"])
        assert len(following["manual_slots"]) == 6 and not following["has_more"]
        assert following["manual_slots"][-1]["snapshot_id"] == "save-00"
        assert self.svc.list_world_snapshots(role_id=rid, slot_kind="manual")["total"] == 64
        with self.assertRaises(ValueError):
            self.svc.list_world_snapshots(role_id="other", cursor=page["next_cursor"])

    # 3. Safe apply_world_template 3 Modes + Full 1-Click Rollback
    async def test_safe_apply_modes_and_full_one_click_rollback(self) -> None:
        init_boot = await self.svc.get_bootstrap(role_id="role_v330")
        orig_world_id = init_boot["world"]["world_id"]
        orig_presence = self.svc.storage.get_presence("role_v330")
        self.assertIsNotNone(orig_presence)
        assert orig_presence is not None
        orig_place_id = orig_presence.current_place_id
        orig_lat = orig_presence.current_lat
        orig_lng = orig_presence.current_lng
        orig_places = [p.place_id for p in self.svc.storage.list_places(orig_world_id)]
        orig_spaces = self.svc.storage.list_indoor_spaces(orig_world_id)
        self.assertGreaterEqual(len(orig_spaces), 1)
        orig_room_ids = [r.room_id for r in orig_spaces[0].rooms]

        # Mode 1: new_profile (SAFE DEFAULT) — zero overwrite of original world or character!
        r_np = await self.svc.apply_world_template(
            {
                "role_id": "role_v330",
                "template_id": "coastal_cottage",
                "mode": "new_profile",
                "profile_name": "独立海畔小屋档案",
                "move_character": False,
            }
        )
        self.assertTrue(r_np["ok"])
        self.assertEqual(r_np["mode"], "new_profile")
        self.assertFalse(r_np["character_moved"])
        self.assertTrue(r_np["rollback_snapshot_id"])
        self.assertTrue(r_np["profile_snapshot_id"])
        self.assertNotEqual(r_np["profile_world"]["world_id"], orig_world_id)
        pres_after_np = self.svc.storage.get_presence("role_v330")
        assert pres_after_np is not None
        self.assertEqual(pres_after_np.world_id, orig_world_id)
        self.assertEqual(pres_after_np.current_place_id, orig_place_id)
        self.assertAlmostEqual(pres_after_np.current_lat, orig_lat, places=5)
        self.assertAlmostEqual(pres_after_np.current_lng, orig_lng, places=5)
        self.assertEqual([p.place_id for p in self.svc.storage.list_places(orig_world_id)], orig_places)

        # Mode 2: indoor_only — replaces ONLY chosen building's indoor floorplan, world & city untouched!
        r_io = await self.svc.apply_world_template(
            {
                "role_id": "role_v330",
                "template_id": "jiangnan_courtyard",
                "mode": "indoor_only",
                "target_place_id": orig_place_id,
            }
        )
        self.assertTrue(r_io["ok"])
        self.assertEqual(r_io["mode"], "indoor_only")
        self.assertTrue(r_io["rollback_snapshot_id"])
        self.assertEqual(r_io["places_created"], 0)
        self.assertEqual(r_io["world"]["world_id"], orig_world_id)
        pres_after_io = self.svc.storage.get_presence("role_v330")
        assert pres_after_io is not None
        self.assertEqual(pres_after_io.world_id, orig_world_id)
        self.assertEqual([p.place_id for p in self.svc.storage.list_places(orig_world_id)], orig_places)
        new_space_after_io = self.svc.storage.get_indoor_space(r_io["indoor_space"]["space_id"])
        assert new_space_after_io is not None
        self.assertGreaterEqual(len(new_space_after_io.rooms), 2)

        # Rollback indoor_only change -> exact original rooms restored!
        rb_io = await self.svc.restore_world_snapshot(r_io["rollback_snapshot_id"])
        self.assertTrue(rb_io["ok"])
        self.assertTrue(rb_io["safety_snapshot_id"])
        restored_spaces = self.svc.storage.list_indoor_spaces(orig_world_id)
        self.assertEqual([r.room_id for r in restored_spaces[0].rooms], orig_room_ids)

        # Mode 3a: switch_world with keep_character_location=True
        r_sw_keep = await self.svc.apply_world_template(
            {
                "role_id": "role_v330",
                "template_id": "fantasy_tower",
                "mode": "switch_world",
                "keep_character_location": True,
            }
        )
        self.assertTrue(r_sw_keep["ok"])
        self.assertEqual(r_sw_keep["world"]["world_id"], "fantasy_tower")
        self.assertTrue(r_sw_keep["keep_character_location"])
        pres_keep = self.svc.storage.get_presence("role_v330")
        assert pres_keep is not None
        self.assertEqual(pres_keep.world_id, "fantasy_tower")
        self.assertAlmostEqual(pres_keep.current_lat, orig_lat, places=5)
        self.assertAlmostEqual(pres_keep.current_lng, orig_lng, places=5)

        # Mode 3b: switch_world with keep_character_location=False + theme change
        self.svc.config["ui_theme"] = "dusk_amber"
        self.svc.storage.save_setting("ui_theme", "dusk_amber")
        r_sw_move = await self.svc.apply_world_template(
            {
                "role_id": "role_v330",
                "template_id": "urban_loft",
                "mode": "switch_world",
                "keep_character_location": False,
            }
        )
        self.assertTrue(r_sw_move["ok"])
        self.assertEqual(r_sw_move["world"]["world_id"], "urban_loft")

        # 1-Click Full Rollback via HTTP back to before switch_world
        web = MapWebServer(self.svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(web._build_app())) as client:
            rb_res = await client.post(
                f"/api/world/snapshots/{r_sw_keep['rollback_snapshot_id']}/restore",
                json={"scope": "private"},
            )
            self.assertEqual(rb_res.status, 200)
            rb_env = await rb_res.json()
            self.assertEqual(rb_env["status"], "ok")
            rb_json = rb_env["data"]
            self.assertTrue(rb_json["ok"])
            self.assertEqual(rb_json["world"]["world_id"], orig_world_id)
            self.assertEqual(rb_json["ui_theme"], "muji_paper")
            self.assertTrue(rb_json["safety_snapshot_id"])

        final_pres = self.svc.storage.get_presence("role_v330")
        assert final_pres is not None
        self.assertEqual(final_pres.world_id, orig_world_id)
        self.assertEqual(final_pres.current_place_id, orig_place_id)
        self.assertEqual(self.svc.config["ui_theme"], "muji_paper")

    # 4. Auto-Snapshot 20-Slot Ring Buffer + Mutation Hooks
    async def test_restore_protects_target_and_never_reuses_a_layout_revision(self) -> None:
        svc = self.svc
        storage = svc.storage
        _, world, _, _ = svc.resolve_active_context()
        saved = svc.create_world_snapshot({"name": "original"})
        space = storage.list_indoor_spaces(world.world_id)[0]
        space.layout_rev += 7
        space.name = "another layout"
        storage.upsert_indoor_space(space)
        await svc.apply_world_template({"template_id": "campus_town", "mode": "switch_world"})
        storage.save_setting("ui_theme", "dawn")
        svc.config["ui_theme"] = "dawn"
        before = _db_fingerprint(storage.db_path)
        for method in ("insert_world_snapshot", "save_setting"):
            with patch.object(storage, method, side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    await svc.restore_world_snapshot(saved["snapshot_id"])
            self.assertEqual(_db_fingerprint(storage.db_path), before)
            self.assertEqual(svc.config["ui_theme"], "dawn")
        result = await svc.restore_world_snapshot(saved["snapshot_id"])
        safety = storage.get_world_snapshot(result["safety_snapshot_id"])
        self.assertEqual(safety["world_id"], world.world_id)
        self.assertIn("another layout", safety["bundle_json"])
        first = storage.get_indoor_space(space.space_id)
        self.assertGreater(first.layout_rev, space.layout_rev)
        await svc.restore_world_snapshot(saved["snapshot_id"])
        second = storage.get_indoor_space(space.space_id)
        self.assertGreater(second.layout_rev, first.layout_rev)
        self.assertIsNotNone(storage.get_indoor_revision(space.space_id, second.layout_rev))
        before = _db_fingerprint(storage.db_path)
        with self.assertRaises(FileNotFoundError):
            await svc.apply_world_template({"template_id": "missing"})
        with self.assertRaises(ValueError):
            await svc.apply_world_template({"template_id": "campus_town", "mode": "indoor_only", "target_place_id": "missing"})
        self.assertEqual(_db_fingerprint(storage.db_path), before)

    async def test_auto_snapshot_ring_buffer_and_mutation_hooks(self) -> None:
        await self.svc.get_bootstrap(role_id="role_v330")
        manual = self.svc.create_world_snapshot({"role_id": "role_v330", "name": "永久手动存档", "note": "keep"})

        for i in range(26):
            capture_world_snapshot(
                self.svc,
                role_id="role_v330",
                slot_kind="auto_pre_apply",
                name=f"自动备份 #{i}",
            )

        listing = self.svc.list_world_snapshots(role_id="role_v330", limit=100)
        self.assertEqual(len(listing["auto_snapshots"]), AUTO_SNAPSHOT_RING_BUFFER)
        self.assertTrue(any(m["snapshot_id"] == manual["snapshot_id"] for m in listing["manual_slots"]))

        gen = await self.svc.generate_world_from_persona(
            {"role_id": "role_v330", "persona_text": "京都河畔的安静手冲咖啡馆与木屋书房"}
        )
        self.assertTrue(gen.get("rollback_snapshot_id"))

        sw = await self.svc.switch_world(
            {"role_id": "role_v330", "world_id": gen["world"]["world_id"]}
        )
        self.assertTrue(sw.get("rollback_snapshot_id"))

        exported = self.svc.export_world_json(world_id=gen["world"]["world_id"])
        imp = await self.svc.import_world_json({"role_id": "role_v330", "data": exported["worldpack"]})
        self.assertTrue(imp.get("rollback_snapshot_id"))

        async def _fake_remodel_llm(_sys: str, _usr: str) -> str:
            return json.dumps({
                "summary": "暖木色书房改造预览",
                "changes": ["更新书房软装"],
                "floors": [
                    {
                        "floor_id": "F1",
                        "label": "1层",
                        "level": 1,
                        "rooms": [
                            {"room_id": "study_1", "name": "暖木色书房", "kind": "study", "flooring": "oak_plank", "x": 40, "y": 48, "w": 240, "h": 180, "furniture": []}
                        ],
                    }
                ],
            }, ensure_ascii=False)

        self.svc._llm_callable = _fake_remodel_llm
        before = _db_fingerprint(self.svc.storage.db_path)
        remodel = await self.svc.ai_remodel_indoor_space(
            {"role_id": "role_v330", "prompt": "暖木色书房配大落地窗与地毯"}
        )
        self.assertTrue(remodel.get("ok"))
        self.assertFalse(remodel.get("rollback_snapshot_id"))
        self.assertEqual(before, _db_fingerprint(self.svc.storage.db_path))
        target = {k: remodel[k] for k in ("role_id", "world_id", "place_id", "space_id", "base_rev")}
        saved = await self.svc.update_indoor_space({
            **target, "action": "save_draft", "floors": remodel["draft_space"]["floors"],
        })
        self.assertTrue(saved.get("rollback_snapshot_id"))
        self.assertEqual(saved["layout_rev"], target["base_rev"] + 1)

    async def test_confirmed_editor_layout_uses_its_canvas_and_rejects_partial_writes(self) -> None:
        rid, world, _, place = self.svc.resolve_active_context()
        storage = self.svc.storage
        space = storage.require_indoor_space(place.indoor_space_id, world.world_id, place.place_id)
        space.viewbox = "100 -20 1200 800"
        storage.upsert_indoor_space(space)
        target = dict(role_id=rid, world_id=world.world_id, place_id=place.place_id,
                      space_id=space.space_id, base_rev=space.layout_rev)
        room = space.rooms[0].to_dict()
        room.update(x=740, y=210, w=480, h=460, anchor=[0.8, 0.6],
                    windows=[{"x": 760 + 45 * i, "y": 210, "w": 25} for i in range(7)],
                    furniture=[{"item_id": f"lamp-{i}", "type": "lamp", "variant": i, "x": 760 + i % 8 * 40,
                                "y": 230 + i // 8 * 40, "w": 20, "h": 20} for i in range(40)])
        change = {**target, "action": "save_draft", "floors": [{"floor_id": "F1", "rooms": [room]}],
                  "rooms": [room]}
        before = _db_fingerprint(storage.db_path)
        for invalid in (
            {**change, "base_rev": 0}, {**change, "world_id": "gone"}, {**change, "role_id": "other"},
            {**change, "rooms": [{**room, "furniture": room["furniture"] + [{"type": "lamp"}]}]},
            {**change, "rooms": [{**room, "x": float("nan")}]}, {**change, "rooms": [{"room_id": "gone"}]},
            {**target, "action": "add_floor", "floor_id": "F1", "label": "overwrite"},
        ):
            with self.assertRaises(ValueError):
                await self.svc.update_indoor_space(invalid)
        for method in ("insert_world_snapshot", "save_indoor_revision", "upsert_indoor_space"):
            with patch.object(storage, method, side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    await self.svc.update_indoor_space(change)
        self.assertEqual(before, _db_fingerprint(storage.db_path))
        saved = await self.svc.update_indoor_space(change)
        loaded = storage.get_indoor_space(space.space_id).to_dict()
        for result in (loaded["rooms"][0], loaded["floors"][0]["rooms"][0], saved["indoor_space"]["rooms"][0]):
            self.assertEqual(result["bounds"], [740, 210, 480, 460])
            self.assertEqual(result["anchor"], [0.8, 0.6])
            self.assertEqual(result["role_anchor"], {"x": 1060, "y": 460})
            self.assertEqual(result["windows"], room["windows"])
            self.assertEqual([item["variant"] for item in result["furniture"]], list(range(40)))
        self.assertEqual(loaded["layout_rev"], space.layout_rev + 1)
        self.assertTrue(storage.get_indoor_revision(space.space_id, space.layout_rev))
        self.assertTrue(storage.get_indoor_revision(space.space_id, loaded["layout_rev"]))
        with self.assertRaises(ValueError):
            await self.svc.update_indoor_space(change)
        restored = await self.svc.update_world_anchors({
            **target, "base_rev": loaded["layout_rev"], "target": "indoor",
            "anchors": {room["room_id"]: [0.69, 0.5]},
        })
        self.assertEqual(restored["indoor_space"]["rooms"][0]["role_anchor"], {"x": 928, "y": 380})
        self.assertEqual(restored["layout_rev"], loaded["layout_rev"] + 1)

    async def test_room_invitation_requires_saved_room_and_replays_once(self) -> None:
        rid, world, position, place = self.svc.resolve_active_context()
        storage = self.svc.storage
        space = storage.require_indoor_space(place.indoor_space_id, world.world_id, place.place_id)
        room_id = next(room.room_id for room in space.rooms if room.room_id != position.room_id)
        request = dict(role_id=rid, world_id=world.world_id, place_id=place.place_id,
                       space_id=space.space_id, base_rev=space.layout_rev, action="enter_room",
                       room_id=room_id, request_id="invite-once")
        before = _db_fingerprint(storage.db_path)
        for stale in (dict(room_id="new-draft"), dict(base_rev=0), dict(space_id="missing"),
                      dict(place_id="missing"), dict(world_id="missing")):
            with self.assertRaises(ValueError):
                await self.svc.presence_action({**request, **stale})
        self.assertEqual(before, _db_fingerprint(storage.db_path))
        with patch.object(self.svc, "_maybe_trigger_auto_scene_art", return_value=None) as trigger:
            results = await asyncio.gather(*(self.svc.presence_action(request) for _ in range(8)))
            self.assertEqual(trigger.await_count, 1)
        self.assertEqual(sum(bool(x["deduplicated"]) for x in results), 7)
        for result in results:
            self.assertEqual(result["presence"]["room_id"], room_id)
            self.assertEqual(result["scene_snapshot"]["room_id"], room_id)
        other = next(room.room_id for room in space.rooms if room.room_id != room_id)
        with self.assertRaises(ValueError):
            await self.svc.presence_action({**request, "room_id": other})
        await self.svc.presence_action({**request, "room_id": other, "request_id": "next"})
        with self.assertRaises(ValueError):
            await self.svc.presence_action(request)
        self.assertEqual(storage.get_presence(rid).room_id, other)

    # 5. Static Cache-Control: no-cache + ETag/304 & AstrBot Bridge Routes
    async def test_static_cache_headers_and_snapshot_bridge_routes(self) -> None:
        web = MapWebServer(self.svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(web._build_app())) as client:
            # Static HTML/JS/CSS responses must emit Cache-Control: no-cache + ETag (prevent ES-module cache skew!)
            for static_path in ("/", "/js/app.js", "/styles/tokens.css"):
                sr = await client.get(static_path)
                self.assertEqual(sr.status, 200, f"Static {static_path} failed")
                self.assertEqual(sr.headers.get("Cache-Control"), "no-cache")
                etag = sr.headers.get("ETag")
                self.assertTrue(etag, f"Static {static_path} missing ETag")
                sr304 = await client.get(static_path, headers={"If-None-Match": etag})
                self.assertEqual(sr304.status, 304)

        main_src = (ROOT / "main.py").read_text(encoding="utf-8")
        for route in (
            "/world/templates/preview",
            "/world/snapshots",
            "/world/snapshots/restore",
            "/world/snapshots/delete",
        ):
            self.assertIn(route, main_src, f"Missing AstrBot Dashboard bridge route {route} in main.py")

    # 6. Authentic Historic European Cafe Archetype & Venue Style Presets
    def test_venue_style_presets_and_authentic_cafe_central_furnishing(self) -> None:
        expected_presets = (
            "viennese_cafe",
            "warm_apartment",
            "quiet_library",
            "boutique_hotel",
            "seaside_studio",
            "garden_tea_house",
        )
        for pid in expected_presets:
            self.assertIn(pid, VENUE_STYLE_PRESETS)
            preset = VENUE_STYLE_PRESETS[pid]
            self.assertTrue(preset["house_style"])
            self.assertTrue(preset["palette"]["wall"])
            self.assertTrue(preset["palette"]["floor"])
            self.assertTrue(preset["wall_materials"]["default"])
            self.assertGreaterEqual(preset["lighting"]["kelvin"], 2400)

        self.assertEqual(ARCHETYPE_STYLE_MAP["cafe"], "viennese_cafe")

        place = PlaceNode(
            place_id="place_historic_cafe",
            world_id="world_demo",
            name="老城百年咖啡馆",
            kind="cafe",
            city="布拉格",
            summary="胡桃木护墙与黄铜意式咖啡机",
        )
        space = synthesize_archetype_indoor_space(place, world_id="world_demo")
        self.assertEqual(space.archetype, "cafe")
        self.assertEqual(space.palette.get("style_preset"), "viennese_cafe")
        self.assertEqual(space.palette.get("wall"), "#e6d8be")
        self.assertEqual(space.palette.get("wallLower"), "#4b3121")
        self.assertEqual(space.wall_materials.get("default"), "walnut_wainscot")
        self.assertEqual(space.floor_materials.get("window_seats"), "herringbone")
        self.assertEqual(space.floor_materials.get("coffee_counter"), "checkered_marble")
        self.assertEqual(space.lighting.get("preset"), "viennese_cafe")
        self.assertEqual(space.lighting.get("kelvin"), 2700)

        self.assertEqual([r.room_id for r in space.rooms], ["window_seats", "coffee_counter", "quiet_corner"])

        all_items = [item for rm in space.rooms for item in rm.furniture]
        self.assertGreaterEqual(len(all_items), 28, f"Expected >= 28 richly curated cafe items, got {len(all_items)}")

        item_types = {str(it.get("type") or "") for it in all_items}
        required_types = {
            "bar_counter",
            "espresso_machine",
            "pastry_case",
            "bar_stool",
            "cafe_table",
            "round_table",
            "coffee_bar",
            "hot_drink",
            "flower_vase",
            "velvet_banquette",
            "pendant_lamp",
            "arched_window",
            "menu_chalkboard",
            "bookshelf",
            "wall_clock",
            "mirror",
            "rug",
        }
        missing = required_types - item_types
        self.assertEqual(missing, set(), f"Cafe archetype missing curated items: {sorted(missing)}")
        self.assertTrue("monstera" in item_types or "potted_plant" in item_types)

        # Every item inside room bounds & ZERO floor-level furniture overlaps
        non_floor_surfaces = {"rug", "tabletop", "ceiling", "wall"}
        for rm in space.rooms:
            rx, ry, rw, rh = float(rm.x), float(rm.y), float(rm.w), float(rm.h)
            floor_boxes: list[tuple[str, float, float, float, float]] = []
            for it in rm.furniture:
                x, y, w, h = float(it["x"]), float(it["y"]), float(it["w"]), float(it["h"])
                self.assertGreaterEqual(x, rx - 1, f"{it['label']} outside left of {rm.room_id}")
                self.assertGreaterEqual(y, ry - 1, f"{it['label']} outside top of {rm.room_id}")
                self.assertLessEqual(x + w, rx + rw + 1, f"{it['label']} outside right of {rm.room_id}")
                self.assertLessEqual(y + h, ry + rh + 1, f"{it['label']} outside bottom of {rm.room_id}")
                surf = str(it.get("surface") or "floor").lower()
                if surf not in non_floor_surfaces:
                    floor_boxes.append((str(it.get("label") or it.get("type")), x, y, x + w, y + h))
            for i in range(len(floor_boxes)):
                n1, x1a, y1a, x1b, y1b = floor_boxes[i]
                for j in range(i + 1, len(floor_boxes)):
                    n2, x2a, y2a, x2b, y2b = floor_boxes[j]
                    overlap_x = min(x1b, x2b) - max(x1a, x2a)
                    overlap_y = min(y1b, y2b) - max(y1a, y2a)
                    self.assertFalse(
                        overlap_x > 2.0 and overlap_y > 2.0,
                        f"Floor furniture collision in {rm.room_id}: {n1} overlaps {n2} ({overlap_x:.1f}x{overlap_y:.1f})",
                    )


if __name__ == "__main__":
    unittest.main()
