"""v2.2 Creative Sandbox Features Verification Suite.

Covers all 4 flagship v2.2 deliverables end-to-end (Core + Storage + Bridge + HTTP + Dashboard Bridge):
1. Multi-Floor Residences (`floors[]` + single-floor backward-compat + cross-floor room move) & Optional Mobile Base.
2. Indoor Flooring Material Customizer (6 materials) + Furniture Rotation/Layout persistence.
3. World Exploration Familiarity (`all_known` / `mostly_known` / `fog_explore`) + Auto-Unlock + Anti-Spoiler Bridge payload.
4. Multi-Day Journey Progress (`行进中 · 第 1/5 天`) + Next-Stop Queue (`queued_next_place_id`) + Auto Arrival Continuation Prompt.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from aiohttp.test_utils import AioHTTPTestCase

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.web_server import MapWebServer
from core.fog_of_war import build_anti_spoiler_hint, is_place_discovered
from core.map_service import MapCompanionService
from core.presence_fsm import PresenceFSM
from core.routing_engine import RoutingEngine
from core.world_generator import _rooms_have_overlap_or_out_of_bounds
from core.world_models import (
    VALID_FLOORING_MATERIALS,
    VALID_WORLD_FAMILIARITIES,
    IndoorSpace,
    RoomSpec,
)
from core.worldpack import WorldPackManager


class TestV22CoreModelsAndPresets(unittest.TestCase):
    def test_single_floor_backward_compat_and_multi_floor_presets(self) -> None:
        # Legacy single-floor payload (no `floors` key, only `rooms[]`) auto-normalizes cleanly to 1 floor
        legacy = IndoorSpace.from_dict(
            {
                "space_id": "indoor:legacy_home",
                "place_id": "p:home",
                "name": "单层小屋",
                "rooms": [
                    {"room_id": "r1", "name": "客厅", "kind": "living", "x": 36, "y": 46, "w": 280, "h": 200},
                    {"room_id": "r2", "name": "书房", "kind": "study", "x": 316, "y": 46, "w": 288, "h": 200},
                ],
            }
        )
        self.assertEqual(len(legacy.floors), 1)
        self.assertEqual(legacy.floors[0].floor_id, "F1")
        self.assertEqual(len(legacy.rooms), 2)
        self.assertEqual(legacy.rooms[0].floor_id, "F1")
        self.assertIn(legacy.rooms[0].flooring, VALID_FLOORING_MATERIALS)

        # Add basement B1 & F2, then move r2 across floors
        b1 = legacy.add_floor("B1", label="地下1层 · 影音室", level=-1)
        self.assertEqual(b1.floor_id, "B1")
        self.assertEqual(legacy.floors[0].floor_id, "B1")  # Sorted by level
        moved = legacy.move_room_to_floor("r2", "B1")
        self.assertTrue(moved)
        self.assertEqual(legacy.find_floor_of_room("r2").floor_id, "B1")
        self.assertEqual(legacy.find_room("r2").floor_id, "B1")

        # Showcase multi-floor presets out of the box
        mgr = WorldPackManager(ROOT / "assets" / "presets")
        loft = mgr.load_preset("urban_loft")
        loft_space = loft.indoor_spaces[0]
        self.assertEqual(len(loft_space.floors), 2)
        self.assertEqual(loft_space.floors[0].label, "1层 · 挑高客厅与吧台")
        self.assertEqual(loft_space.floors[1].label, "2层 · 阁楼书房与卧房")
        self.assertFalse(_rooms_have_overlap_or_out_of_bounds(loft_space.rooms))

        tower = mgr.load_preset("fantasy_tower")
        tower_space = tower.indoor_spaces[0]
        self.assertEqual(len(tower_space.floors), 3)
        self.assertEqual(tower_space.floors[0].label, "1层 · 炼金工坊与起居")
        self.assertEqual(tower_space.floors[1].label, "2层 · 古籍书库")
        self.assertEqual(tower_space.floors[2].label, "3层 · 穹顶星象观测台")
        self.assertFalse(_rooms_have_overlap_or_out_of_bounds(tower_space.rooms))

    def test_multi_day_journey_progression_and_short_eta_distinction(self) -> None:
        mgr = WorldPackManager(ROOT / "assets" / "presets")
        bundle = mgr.load_preset("coastal_cottage")
        p0, p1 = bundle.places[0], bundle.places[1]

        # Short journey -> ETA minutes, NOT multi-day
        router = RoutingEngine()
        t0 = datetime.now(timezone.utc)
        short_plan = router.plan_route(p0, p1, requested_mode="walk")
        short_transit = short_plan.to_transit_dict(t0, journey_days=1)
        self.assertFalse(short_transit["is_multi_day"])
        self.assertEqual(short_transit["total_days"], 1)
        self.assertIn("预计", short_transit["journey_progress_label"])
        self.assertIn("抵达", short_transit["journey_progress_label"])

        # Multi-day 5-day journey -> Day 1/5 advancing cleanly across elapsed time
        long_transit = short_plan.to_transit_dict(t0, journey_days=5)
        self.assertTrue(long_transit["is_multi_day"])
        self.assertEqual(long_transit["total_days"], 5)
        self.assertEqual(long_transit["current_day"], 1)
        self.assertEqual(long_transit["journey_progress_label"], "行进中 · 第 1/5 天")
        self.assertIn("全程约 5 天", long_transit["route_estimate_label"])

        # Simulate elapsed time at 50% progress -> Day 3/5
        from core.world_models import PresenceState

        t_end = t0 + timedelta(seconds=100)
        long_transit["started_at"] = t0.isoformat()
        long_transit["eta_at"] = t_end.isoformat()
        pres = PresenceState(
            role_id="default",
            world_id=bundle.world.world_id,
            state="commuting",
            current_place_id=p0.place_id,
            transit=long_transit,
        )
        mid_pres, arrived = PresenceFSM.advance_commute(pres, now_utc=t0 + timedelta(seconds=50))
        self.assertFalse(arrived)
        self.assertEqual(mid_pres.transit["current_day"], 3)
        self.assertEqual(mid_pres.transit["journey_progress_label"], "行进中 · 第 3/5 天")


class TestV22HttpAndBridgeEndToEnd(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_path / "data",
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        self.bridge = CompanionBridge(self.svc)
        self.web = MapWebServer(self.svc)
        return self.web.app

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    async def test_multifloor_flooring_furniture_and_mobile_base_persistence(self) -> None:
        # Apply urban_loft (2 floors out of the box)
        r = await self.client.post("/api/world/apply-template", json={"template_id": "urban_loft"})
        self.assertEqual(r.status, 200)
        boot = (await r.json())["data"]["bootstrap"]
        space = boot["indoor_spaces"][0]
        self.assertEqual(len(space["floors"]), 2)
        space_id = space["space_id"]
        room0_id = space["floors"][0]["rooms"][0]["room_id"]

        # 1. Add 3rd floor (F3)
        r_fl = await self.client.post(
            "/api/indoor/update",
            json={"space_id": space_id, "action": "add_floor", "floor_id": "F3", "label": "3层 · 屋顶花园"},
        )
        self.assertEqual(r_fl.status, 200)
        sp_after = (await r_fl.json())["data"]["indoor_space"]
        self.assertEqual(len(sp_after["floors"]), 3)
        self.assertEqual(sp_after["floors"][2]["floor_id"], "F3")

        # 2. Cross-floor move room0 -> F3
        r_mv = await self.client.post(
            "/api/indoor/update",
            json={"space_id": space_id, "action": "move_room_floor", "room_id": room0_id, "target_floor_id": "F3"},
        )
        self.assertEqual(r_mv.status, 200)
        reloaded = self.svc.storage.get_indoor_space(space_id)
        assert reloaded is not None
        self.assertEqual(reloaded.find_floor_of_room(room0_id).floor_id, "F3")

        # 3. Test all 6 flooring materials persist & invalid material returns 400
        for mat in sorted(VALID_FLOORING_MATERIALS):
            r_mat = await self.client.post(
                "/api/indoor/update",
                json={"space_id": space_id, "action": "set_room_flooring", "room_id": room0_id, "flooring": mat},
            )
            self.assertEqual(r_mat.status, 200)
            persisted = self.svc.storage.get_indoor_space(space_id)
            assert persisted is not None
            self.assertEqual(persisted.find_room(room0_id).flooring, mat)

        r_bad_mat = await self.client.post(
            "/api/indoor/update",
            json={"space_id": space_id, "action": "set_room_flooring", "room_id": room0_id, "flooring": "lava_floor"},
        )
        self.assertEqual(r_bad_mat.status, 400)

        # 4. Persist furniture edits with 90° / 180° rotation
        furn_payload = [
            {"type": "sofa", "label": "旋转沙发", "x": 60, "y": 90, "w": 42, "h": 120, "rotation": 90},
            {"type": "lamp", "label": "落地灯", "x": 120, "y": 90, "w": 24, "h": 24, "rotation": 180},
        ]
        r_furn = await self.client.post(
            "/api/indoor/update",
            json={"space_id": space_id, "action": "update_room_furniture", "room_id": room0_id, "furniture": furn_payload},
        )
        self.assertEqual(r_furn.status, 200)
        reloaded_furn = self.svc.storage.get_indoor_space(space_id).find_room(room0_id).furniture
        self.assertEqual(len(reloaded_furn), 2)
        self.assertEqual(reloaded_furn[0]["rotation"], 90)
        self.assertEqual(reloaded_furn[1]["rotation"], 180)

        # 5. Enable Mobile Base (campervan) -> traveling to an outdoor place with no fixed indoor space still opens mobile base!
        r_mob = await self.client.post(
            "/api/indoor/update",
            json={
                "space_id": space_id,
                "action": "set_mobile_base",
                "is_mobile_base": True,
                "mobile_base_kind": "campervan",
                "mobile_base_label": "海风旅居房车",
            },
        )
        self.assertEqual(r_mob.status, 200)
        outdoor_place = next(p for p in boot["places"] if not p.get("indoor_space_id"))
        await self.client.post("/api/travel/start", json={"to_place_id": outdoor_place["place_id"]})
        r_arr = await self.client.post("/api/travel/arrive", json={})
        self.assertEqual(r_arr.status, 200)
        snap = (await r_arr.json())["data"]["scene_snapshot"]
        self.assertTrue(snap["has_indoor_floorplan"])
        self.assertEqual(snap["indoor_space_id"], space_id)

    async def test_familiarity_anti_spoiler_fog_auto_unlock_and_companion_bridge(self) -> None:
        r_boot = await self.client.get("/api/bootstrap")
        boot = (await r_boot.json())["data"]
        places = boot["places"]
        non_home = [p for p in places if p["fog_state"] != "home"]
        self.assertGreaterEqual(len(non_home), 2)
        target_p = non_home[-1]

        # 1. Switch to fog_explore with reset_fog=True -> target_p is cloaked & anti_spoiler_hint is active
        r_fam = await self.client.post(
            "/api/world/familiarity",
            json={"world_familiarity": "fog_explore", "reset_fog": True},
        )
        self.assertEqual(r_fam.status, 200)
        fam_data = (await r_fam.json())["data"]
        self.assertEqual(fam_data["world"]["world_familiarity"], "fog_explore")
        self.assertNotIn(target_p["place_id"], fam_data["world"]["discovered_place_ids"])
        self.assertIn("剧透", fam_data["scene_snapshot"]["anti_spoiler_hint"])

        # CompanionBridge exposes familiarity + discovered_place_ids + anti_spoiler_hint with compact prompt_context
        live = self.bridge.get_live_location()
        self.assertEqual(live["world_familiarity"], "fog_explore")
        self.assertIn("剧透", live["anti_spoiler_hint"])
        self.assertIsInstance(live["discovered_place_ids"], list)
        self.assertLessEqual(len(live["prompt_context"]), 320)

        # 2. Travel & arrive at target_p -> auto-unlocks target_p in discovered_place_ids!
        await self.client.post("/api/travel/start", json={"to_place_id": target_p["place_id"]})
        r_arr = await self.client.post("/api/travel/arrive", json={})
        self.assertEqual(r_arr.status, 200)
        arr_data = (await r_arr.json())["data"]
        self.assertTrue(arr_data["newly_discovered"])
        self.assertIn(target_p["place_id"], arr_data["world"]["discovered_place_ids"])

        # 3. Switch to all_known -> every place discovered, anti_spoiler_hint empty
        r_all = await self.client.post("/api/world/familiarity", json={"world_familiarity": "all_known"})
        self.assertEqual(r_all.status, 200)
        all_data = (await r_all.json())["data"]
        self.assertEqual(all_data["world"]["world_familiarity"], "all_known")
        self.assertEqual(all_data["scene_snapshot"]["anti_spoiler_hint"], "")
        self.assertEqual(len(all_data["world"]["discovered_place_ids"]), len(places))

    async def test_temporary_discovery_mode_cannot_permanently_reveal_a_place(self) -> None:
        from dataclasses import replace
        svc = self.svc
        rid, world, _, here = svc.resolve_active_context()
        nearby = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != here.place_id)
        hidden = replace(nearby, visit_count=0, fog_state="heard", name="hidden-name",
                         lat=here.lat, lng=here.lng, canvas_x=here.canvas_x, canvas_y=here.canvas_y)
        svc.storage.upsert_place(hidden)
        modes = ("fog_explore", "all_known", "mostly_known", "fog_explore")
        for index, mode in enumerate(modes):
            result = await svc.update_world_familiarity({"mode": mode, "reset_fog": index == 0})
            self.assertNotIn(hidden.place_id, result["explored_place_ids"])
            self.assertNotIn(hidden.place_id, svc.storage.get_world(world.world_id).discovered_place_ids)
            nearby = await svc.check_world(mode="nearby")
            if mode == "all_known":
                self.assertIn("hidden-name", str(nearby))
            else:
                self.assertNotIn("hidden-name", str(nearby))
                self.assertNotIn("hidden-name", str((await svc.look_around(include_image=False))["sight"]["nearby_landmarks"]))
                self.assertNotIn("hidden-name", str(svc.build_standalone_ambient_context()))
                self.assertNotIn("hidden-name", str(self.bridge.get_live_location()["prompt_context"]))
        backup = self.tmp_path / "fog"
        svc.storage.backup_to(backup / "world.sqlite3")
        reopened = MapCompanionService(data_dir=backup, offline_weather_only=True)
        try:
            self.assertNotIn("hidden-name", str(await reopened.check_world(mode="nearby")))
            self.assertEqual(reopened.storage.get_place(world.world_id, hidden.place_id).visit_count, 0)
        finally:
            reopened.close()

    async def test_next_stop_stale_actions_failed_route_and_competing_confirmations(self) -> None:
        import asyncio
        from unittest.mock import patch

        svc = self.svc
        rid, world, _, origin = svc.resolve_active_context()
        a, b, c = [p for p in svc.storage.list_places(world.world_id) if p.place_id != origin.place_id][:3]
        await svc.start_travel({"to_place_id": a.place_id, "journey_days": 2})
        await svc.queue_next_stop({"place_id": b.place_id})
        restart = self.tmp_path / "reopened"
        svc.storage.backup_to(restart / "world.sqlite3")
        reopened = MapCompanionService(data_dir=restart, offline_weather_only=True, config={"enable_online_routing": False})
        try:
            persisted = (await reopened.arrive_travel({}))["pending_arrival_prompt"]
            assert persisted["next_place_id"] == b.place_id
            reopened.storage.delete_place(world.world_id, b.place_id)
            with self.assertRaises(ValueError):
                await reopened.respond_arrival_prompt({
                    "action": "continue", "next_place_id": b.place_id, "prompt_revision": persisted["prompt_revision"],
                })
            assert reopened.storage.get_presence(rid).pending_arrival_prompt == persisted
        finally:
            reopened.close()
        original = (await svc.arrive_travel({}))["pending_arrival_prompt"]
        changed = (await svc.queue_next_stop({"place_id": c.place_id}))["presence"]["pending_arrival_prompt"]
        assert changed["journey_id"] == original["journey_id"]
        assert changed["prompt_revision"] != original["prompt_revision"] and changed["next_place_id"] == c.place_id
        before = svc.storage.write_revision
        for action in ("continue", "dismiss"):
            bad = {"action": action, "next_place_id": b.place_id, "prompt_revision": original["prompt_revision"]}
            assert (await self.client.post("/api/travel/continue-next", json=bad)).status == 400
            assert (await self.client.post("/api/travel/continue-next", json={"action": action})).status == 400
        assert (await self.client.post("/api/travel/queue-next", json={"clear": "false"})).status == 400
        assert svc.storage.write_revision == before
        confirm = {"action": "continue", "next_place_id": c.place_id, "prompt_revision": changed["prompt_revision"]}
        with patch.object(svc.routing_engine, "plan_route", side_effect=RuntimeError("route unavailable")):
            with self.assertRaises(RuntimeError):
                await svc.respond_arrival_prompt(confirm)
        assert svc.storage.get_presence(rid).pending_arrival_prompt == changed
        results = await asyncio.gather(
            svc.respond_arrival_prompt(confirm), svc.respond_arrival_prompt(confirm), return_exceptions=True,
        )
        assert sum(isinstance(item, dict) for item in results) == 1
        stored = svc.storage.get_presence(rid)
        assert stored.transit["to_place_id"] == c.place_id and not stored.queued_next_place_id
        assert not stored.pending_arrival_prompt

    async def test_same_journey_rebooking_changes_revision_even_for_the_same_stop(self) -> None:
        rid, world, _, origin = self.svc.resolve_active_context()
        a, b, c = [p for p in self.svc.storage.list_places(world.world_id) if p.place_id != origin.place_id][:3]
        moving = (await self.svc.start_travel({"to_place_id": a.place_id, "journey_days": 2}))["presence"]
        claim = {"world_id": world.world_id, "role_id": rid, "journey_id": moving["transit"]["journey_id"],
                 "queue_revision": moving["queue_revision"], "expected_next_place_id": ""}
        previous = None
        for stop in (b, c, c, b):
            result = await self.svc.queue_next_stop({**claim, "place_id": stop.place_id})
            version = result["presence"]["queue_revision"]
            self.assertEqual(result["scene_snapshot"]["queue_revision"], version)
            self.assertNotEqual(version, claim["queue_revision"])
            if previous:
                with self.assertRaises(ValueError):
                    await self.svc.queue_next_stop({**previous, "clear": True})
                with self.assertRaises(ValueError):
                    await self.svc.start_travel({**previous, "to_place_id": previous["expected_next_place_id"]})
            previous = claim
            claim = {**claim, "expected_next_place_id": stop.place_id, "queue_revision": version}
        saved = self.svc.storage.get_presence(rid)
        self.assertEqual(saved.queue_revision, claim["queue_revision"])
        self.assertEqual(saved.queued_next_place_id, b.place_id)
        cleared = await self.svc.queue_next_stop({**claim, "clear": True})
        self.assertFalse(cleared["presence"]["queued_next_place_id"])
        self.assertNotEqual(cleared["presence"]["queue_revision"], claim["queue_revision"])

    async def test_multi_day_journey_next_stop_queue_and_auto_arrival_prompt(self) -> None:
        r_boot = await self.client.get("/api/bootstrap")
        places = (await r_boot.json())["data"]["places"]
        cur_id = places[0]["place_id"]
        stop_a = next(p for p in places if p["place_id"] != cur_id)
        stop_b = next(p for p in places if p["place_id"] not in (cur_id, stop_a["place_id"]))

        # 1. Start a 5-day journey to stop_a
        r_go = await self.client.post(
            "/api/travel/start",
            json={"to_place_id": stop_a["place_id"], "journey_days": 5},
        )
        self.assertEqual(r_go.status, 200)
        go_snap = (await r_go.json())["data"]["scene_snapshot"]
        self.assertTrue(go_snap["transit"]["is_multi_day"])
        self.assertEqual(go_snap["transit"]["total_days"], 5)
        self.assertEqual(go_snap["transit"]["journey_progress_label"], "行进中 · 第 1/5 天")

        # 2. While en route, queue stop_b as next stop (`预约下一站`)
        r_q = await self.client.post(
            "/api/travel/queue-next",
            json={"place_id": stop_b["place_id"]},
        )
        self.assertEqual(r_q.status, 200)
        q_snap = (await r_q.json())["data"]["scene_snapshot"]
        self.assertEqual(q_snap["queued_next_place_id"], stop_b["place_id"])
        self.assertEqual(q_snap["queued_next_place_name"], stop_b["name"])

        # 3. Arrive at stop_a -> pending_arrival_prompt automatically surfaces!
        r_arr = await self.client.post("/api/travel/arrive", json={})
        self.assertEqual(r_arr.status, 200)
        arr_data = (await r_arr.json())["data"]
        prompt = arr_data["pending_arrival_prompt"]
        self.assertIsNotNone(prompt)
        self.assertEqual(prompt["next_place_id"], stop_b["place_id"])
        self.assertIn(stop_a["name"], prompt["message"])
        self.assertIn(stop_b["name"], prompt["message"])

        # 4. Continue directly to stop_b via /api/travel/continue-next
        r_cont = await self.client.post(
            "/api/travel/continue-next",
            json={"action": "continue", "next_place_id": prompt["next_place_id"], "prompt_revision": prompt["prompt_revision"]},
        )
        self.assertEqual(r_cont.status, 200)
        cont_snap = (await r_cont.json())["data"]["scene_snapshot"]
        self.assertEqual(cont_snap["status"], "commuting")
        self.assertEqual(cont_snap["transit"]["to_place_id"], stop_b["place_id"])
        self.assertIsNone(cont_snap["pending_arrival_prompt"])


if __name__ == "__main__":
    unittest.main()
