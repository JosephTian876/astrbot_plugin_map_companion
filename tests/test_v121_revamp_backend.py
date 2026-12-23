"""Comprehensive tests for Map Companion M1-M7 bugfixes, Laya hook & 6 Creative Upgrades."""

from __future__ import annotations

import ast
import json
import pathlib
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.extension_window import ExtensionWindow
from bridges.scene_art_bridge import SceneArtBridge
from bridges.web_server import MapWebServer
from core.encounter_engine import EncounterEngine
from core.geo_gateway import TileUpstreamError
from core.living_moments import evaluate_dual_city_resonance
from core.map_service import MapCompanionService
from core.story_arc_engine import create_story_arc_state, render_story_arc_line, sync_story_arc_for_time
from core.weather_service import infer_physical_timezone, is_timezone_physically_consistent
from core.world_models import PhotoPin, PlaceMemory, PlaceNode, ProactiveCandidate, WeatherInfo, new_id, utc_now_iso


class TestM1ToM7AndCreativeUpgradesUnit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=_ROOT,
            data_dir=self.data_dir,
            config={"enabled": True, "role_timezone_mode": "follow_user", "user_home_timezone": "Asia/Shanghai"},
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def test_m1_all_8_handlers_offloaded_to_thread_and_hd_meta_cache_fast(self) -> None:
        """M1: Verify all 8 target handlers use asyncio.to_thread and HD metadata persists across restarts (<50ms)."""
        core_tree = ast.parse((_ROOT / "transport" / "handlers_core.py").read_text(encoding="utf-8"))
        indoor_tree = ast.parse((_ROOT / "transport" / "handlers_indoor.py").read_text(encoding="utf-8"))
        funcs = {
            n.name: ast.unparse(n)
            for tree in (core_tree, indoor_tree)
            for n in tree.body
            if isinstance(n, ast.AsyncFunctionDef)
        }
        for fname in (
            "offline_geo",
            "h_offline_natural_earth",
            "worlds",
            "skills_tools",
            "google3d_session",
            "memory_atlas_jump",
            "tiles_prefetch",
            "packs_pause",
            "packs_cancel",
        ):
            self.assertIn(fname, funcs)
            self.assertIn("to_thread", funcs[fname], f"{fname} must offload work via asyncio.to_thread")

        # Create a synthetic multi-thousand-feature HD GeoJSON pack to simulate 1:10m Natural Earth
        geo_dir = self.data_dir / "packs" / "pack_offline_geo_hd_v1" / "geo"
        geo_dir.mkdir(parents=True, exist_ok=True)
        features = [
            {
                "type": "Feature",
                "properties": {"name": f"Region-{i}"},
                "geometry": {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]},
            }
            for i in range(600)
        ]
        fc_path = geo_dir / "ne_10m_admin_0_countries.geojson"
        fc_path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")

        # First call populates persisted lightweight (mtime, size) metadata index
        info1 = self.svc.offline_packs.prewarm_hd_geo_cache()
        self.assertTrue(info1["installed"])
        self.assertEqual(info1["layers"]["countries"]["feature_count"], 600)

        # Simulate a fresh cold process restart loading from the same SQLite storage
        svc2 = MapCompanionService(
            plugin_root=_ROOT,
            data_dir=self.data_dir,
            config={"enabled": True},
            offline_weather_only=True,
        )
        try:
            with patch("json.load", side_effect=AssertionError("Cold restart must NOT json.load unchanged HD GeoJSON!")):
                t0 = time.perf_counter()
                res = svc2.get_offline_geo(prefer_hd=False)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(res["hd_pack"]["installed"])
            self.assertEqual(res["hd_pack"]["layers"]["countries"]["feature_count"], 600)
            self.assertLess(elapsed_ms, 50.0, f"offline_geo cold-restart hit took {elapsed_ms:.2f}ms (expected <50ms)")
        finally:
            svc2.close()

    def test_m3_legacy_footprint_claim_idempotent_and_private_guarded(self) -> None:
        """M3: Claim owner_key='' historical photo_pins, travel_album, place_memories & art_jobs safely."""
        rid, world, _, place = self.svc.resolve_active_context()
        now = utc_now_iso()
        # Insert ownerless legacy records directly into SQLite (simulating pre-migration DB)
        with self.svc.storage.transaction() as conn:
            conn.execute(
                """INSERT INTO photo_pins(owner_key, pin_id, role_id, world_id, place_id, caption, taken_at,
                thumb_ref, artifact_id, palette_json, visibility, capture_json)
                VALUES ('', 'pin_leg_1', ?, ?, ?, '旧日留影', ?, './api/photos/image/leg1', 'local:leg1', '[]', 'private', '{}')""",
                (rid, world.world_id, place.place_id, now),
            )
            conn.execute(
                """INSERT INTO travel_album(owner_key, entry_id, world_id, place_id, place_name, city, room_name,
                image_url, cache_key, art_key, caption, weather_label, mood_label, mood_summary, created_at, role_id, legacy_commute, capture_json)
                VALUES ('', 'alb_leg_1', ?, ?, ?, ?, '', './api/scene/art/art_leg1', 'art_leg1', 'art_leg1', '旧手账', '晴 18°C', '平静', '', ?, '', 0, '{}')""",
                (world.world_id, place.place_id, place.name, place.city, now),
            )
            conn.execute(
                """INSERT INTO place_memories(owner_key, memory_id, role_id, world_id, place_id, title, content, created_at, visibility, metadata_json)
                VALUES ('', 'mem_leg_1', ?, ?, ?, '旧回忆', '曾经路过这里', ?, 'private', '{}')""",
                (rid, world.world_id, place.place_id, now),
            )

        # Hidden before claim
        self.assertEqual(len(self.svc.storage.list_photo_pins(world.world_id, role_id=rid)), 0)
        st = self.svc.get_legacy_footprints_status(role_id=rid, world_id=world.world_id)
        self.assertEqual(st["total"], 3)
        self.assertEqual(st["photo_pins"], 1)
        self.assertEqual(st["travel_album"], 1)
        self.assertEqual(st["place_memories"], 1)
        self.assertTrue(st["can_claim"])

        # Group scope strictly blocked
        with self.assertRaises(PermissionError):
            self.svc.claim_legacy_footprints(role_id=rid, scope="group")

        # Claim once -> recovers all 3
        claimed1 = self.svc.claim_legacy_footprints(role_id=rid, world_id=world.world_id, scope="private")
        self.assertEqual(claimed1["claimed_total"], 3)
        self.assertFalse(claimed1["already_claimed"])
        self.assertEqual(len(self.svc.storage.list_photo_pins(world.world_id, role_id=rid)), 1)
        alb_rows, alb_total = self.svc.storage.list_travel_album(world_id=world.world_id, role_id=rid)
        self.assertEqual(alb_total, 1)
        self.assertEqual(len(self.svc.storage.list_place_memories(world.world_id, role_id=rid)), 1)

        # Claim twice -> 100% idempotent
        claimed2 = self.svc.claim_legacy_footprints(role_id=rid, world_id=world.world_id, scope="private")
        self.assertEqual(claimed2["claimed_total"], 0)
        self.assertTrue(claimed2["already_claimed"])

        # Claimed legacy travel_album scene art file self-heals private_media_files for verified owner only
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01"
            b"\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        scene_dir = self.data_dir / "scene_art"
        scene_dir.mkdir(parents=True, exist_ok=True)
        (scene_dir / "art_leg1.png").write_bytes(png_bytes)
        art_bridge = SceneArtBridge(self.svc)
        self.assertIsNone(art_bridge.get_scene_art_bytes("art_leg1", role_id=rid, world_id=world.world_id, public=True))
        loaded = art_bridge.get_scene_art_bytes("art_leg1", role_id=rid, world_id=world.world_id, public=False)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded[0], png_bytes)
        self.assertIsNotNone(self.svc.storage.media_file("scene", "art_leg1"))

    def test_m7_orphan_presence_cleanup_and_physical_timezone_separation(self) -> None:
        """M7: Retire orphan 'companion' presence row and separate city physical timezone from display mode."""
        rid, world, pres, place = self.svc.resolve_active_context()
        # Simulate a migrated world owned by role-abc12345 with a stale orphan 'companion' presence row
        new_rid = "role-abc12345"
        with self.svc.storage.transaction() as conn:
            conn.execute("UPDATE worlds SET role_id=? WHERE world_id=?", (new_rid, world.world_id))
            conn.execute(
                """INSERT INTO presence_state(role_id, world_id, current_place_id, state, presence_mode, updated_at)
                VALUES (?, ?, ?, 'staying', 'observing', ?)""",
                (new_rid, world.world_id, place.place_id, utc_now_iso()),
            )
        # Also simulate a Central European city mistakenly stamped with Asia/Shanghai timezone
        w_eu = self.svc.storage.get_world(world.world_id)
        assert w_eu is not None
        drifted_city = {"name": "Prague", "lat": 50.0755, "lng": 14.4378, "timezone": "Asia/Shanghai", "zoom": 13.0}
        self.svc.storage.upsert_world(replace(w_eu, default_city=drifted_city))
        self.svc.storage.upsert_place(replace(place, city="Prague", lat=50.0755, lng=14.4378, timezone="Asia/Shanghai"))

        self.assertFalse(is_timezone_physically_consistent("Asia/Shanghai", lat=50.0755, lng=14.4378))
        self.assertEqual(infer_physical_timezone(city="Prague", lat=50.0755, lng=14.4378), "Europe/Prague")

        hygiene = self.svc.run_data_hygiene_pass()
        self.assertIn(rid, hygiene["removed_orphan_presences"])
        self.assertIsNone(self.svc.storage.get_presence(rid))
        self.assertIsNotNone(self.svc.storage.get_presence(new_rid))
        fixed_world = self.svc.storage.get_world(world.world_id)
        self.assertEqual(fixed_world.default_city["timezone"], "Europe/Prague")
        fixed_place = self.svc.storage.get_place(world.world_id, place.place_id)
        self.assertEqual(fixed_place.timezone, "Europe/Prague")
        # Display mode stays follow_user without mutating physical city timezone!
        self.assertEqual(self.svc._effective_timezone_mode(), "follow_user")

    def test_feature2_steps_illuminate_tour_fog_and_mint_milestone_postcard(self) -> None:
        """#2: Real steps clear fog on undiscovered tour landmarks & mint milestone postcard."""
        rid, world, _, place = self.svc.resolve_active_context()
        # Add an undiscovered concert hall milestone stop
        hall = PlaceNode(
            place_id="place_hall_01",
            world_id=world.world_id,
            city="Prague",
            name="金色音乐厅",
            kind="concert_hall",
            indoor_or_outdoor="indoor",
            lat=50.08,
            lng=14.44,
            timezone="Europe/Prague",
            fog_state="heard",
            visit_count=0,
        )
        self.svc.storage.upsert_place(hall)

        res1 = self.svc.sync_health_steps(daily_steps=1500, date_key="2026-12-23", scope="private")
        self.assertEqual(res1["cumulative_steps"], 1500)
        self.assertEqual(len(res1["newly_unlocked"]), 0)
        self.assertEqual(res1["fog_progress"]["next_milestone"]["place_id"], "place_hall_01")
        self.assertEqual(res1["fog_progress"]["next_milestone"]["target_steps"], 3000)

        # Cross 3,000 steps -> clears fog + mints milestone postcard!
        res2 = self.svc.sync_health_steps(daily_steps=3500, date_key="2026-12-23", scope="private")
        self.assertEqual(res2["cumulative_steps"], 3500)
        unlocked_ids = [u["place_id"] for u in res2["newly_unlocked"]]
        self.assertIn("place_hall_01", unlocked_ids)
        updated_hall = self.svc.storage.get_place(world.world_id, "place_hall_01")
        self.assertEqual(updated_hall.fog_state, "visited")
        feed = self.svc.get_postcard_feed(role_id=rid, world_id=world.world_id, scope="private")
        self.assertTrue(any(it["kind"] == "step_milestone" and it["has_voice_note"] for it in feed["items"]))

    def test_feature3_dual_city_resonance_co_rain_snow_and_homecoming(self) -> None:
        """#3: Detect simultaneous co-rain, co-snow, late homecoming light, and group stripping."""
        r_rain = WeatherInfo(code="rain", condition="细雨", temperature_c=8.0, solar_phase="night")
        u_rain = WeatherInfo(code="rain_light", condition="小雨", temperature_c=10.0, solar_phase="night")
        res = evaluate_dual_city_resonance(
            role_name="阿初",
            role_city="布拉格",
            role_weather=r_rain,
            user_city="杭州",
            user_weather=u_rain,
            user_live_context={"wifi_anchor": {"anchored": True, "kind": "home"}},
            user_local_hour=22,
            scope="private",
        )
        self.assertTrue(res["active"])
        self.assertTrue(res["porch_light_on"])
        kinds = [e["kind"] for e in res["events"]]
        self.assertIn("co_rain", kinds)
        self.assertIn("homecoming_light", kinds)

        # Group scope strictly stripped
        grp = evaluate_dual_city_resonance(
            role_name="阿初",
            role_city="布拉格",
            role_weather=r_rain,
            user_city="杭州",
            user_weather=u_rain,
            user_local_hour=22,
            scope="group",
        )
        self.assertFalse(grp["active"])
        self.assertFalse(grp["porch_light_on"])

    def test_feature5_story_arc_and_non_repetitive_encounter_slices(self) -> None:
        """#5 + M8: 3-5 day story arcs produce varied contextual slices without repeating static copy."""
        rid, world, _, place = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        arc = create_story_arc_state(world, places, now_utc=datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc))
        self.assertGreaterEqual(len(arc["chapters"]), 3)
        self.assertLessEqual(len(arc["chapters"]), 5)

        weather_night = WeatherInfo(code="clear", condition="晴朗", temperature_c=4.0, solar_phase="night")
        line1 = render_story_arc_line(arc, place=place, weather=weather_night)
        self.assertTrue(line1)
        # Advance 1 day -> chapter advances automatically and line varies
        arc2, changed = sync_story_arc_for_time(arc, world=world, places=places, now_utc=datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
        self.assertTrue(changed)
        self.assertEqual(arc2["current_chapter_index"], 1)
        line2 = render_story_arc_line(arc2, place=place, weather=weather_night, recent_slices=[line1])
        self.assertNotEqual(line1, line2)

        # EncounterEngine strictly respects indoor/night physical consistency & avoids repeating recent slices
        eng = EncounterEngine()
        s1 = eng.generate_slice(place=place, weather=weather_night, force=True, story_arc_line=line1)
        self.assertNotIn("阳光", s1 or "")
        s2 = eng.generate_slice(place=place, weather=weather_night, force=True, recent_slices=[s1 or ""])
        self.assertNotEqual(s1, s2)


class TestRevampHttpAndCepContracts(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=_ROOT,
            data_dir=self.data_dir,
            config={"enabled": True, "scene_auto_generate": True, "scene_auto_decision_gate": "auto_jev"},
            offline_weather_only=True,
        )
        self.afterglow_calls: list[dict] = []

        def _fake_afterglow(**kwargs):
            self.afterglow_calls.append(dict(kwargs))
            return {"ok": True, "event_id": kwargs.get("event_id", ""), "ttl_seconds": kwargs.get("ttl_seconds", 7200)}

        self.svc.attach_hooks(cep_afterglow_fn=_fake_afterglow)
        self.art_bridge = SceneArtBridge(self.svc)
        self.server = MapWebServer(
            self.svc,
            host="127.0.0.1",
            port=0,
            pages_dir=_ROOT / "pages" / "陪伴地图",
            scene_art_bridge=self.art_bridge,
        )
        return self.server._build_app()

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    async def test_m6_tile_404_returns_204_empty_without_502(self) -> None:
        with patch.object(
            self.svc.geo_gateway,
            "fetch_tile",
            new=AsyncMock(side_effect=TileUpstreamError("osm", status_code=404, category="not_found")),
        ):
            resp = await self.client.get("/api/tiles/osm/5/10/10")
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers.get("X-MC-Tile-Status"), "empty-404")

            resp_b64 = await self.client.get("/api/tiles-b64/osm/5/10/10")
            self.assertEqual(resp_b64.status, 200)
            body = await resp_b64.json()
            self.assertTrue(body["data"]["empty"])
            self.assertEqual(body["data"]["status"], 204)

    async def test_feature1_window_and_micro_interactions_write_afterglow(self) -> None:
        r_now = await self.client.get("/api/window/now")
        self.assertEqual(r_now.status, 200)
        d_now = (await r_now.json())["data"]
        self.assertEqual(len(d_now["interactions"]), 3)
        self.assertTrue(d_now["story_arc"]["active"])

        for act in ("warm_drink", "gentle_nudge", "send_moment"):
            r = await self.client.post("/api/window/interact", json={"action": act, "note": "刚泡好的"})
            self.assertEqual(r.status, 200)
            data = (await r.json())["data"]
            self.assertTrue(data["ok"])
            self.assertTrue(data["afterglow"]["ok"])
        self.assertEqual(len(self.afterglow_calls), 3)

        # Group scope strictly refused
        r_grp = await self.client.post("/api/window/interact?scope=group", json={"action": "warm_drink"})
        self.assertEqual(r_grp.status, 403)

    async def test_feature4_postcards_widget_etag_and_voice_note(self) -> None:
        rid, world, _, place = self.svc.resolve_active_context()
        self.svc.storage.add_photo_pin(
            PhotoPin(
                pin_id="pin_pc_1",
                role_id=rid,
                world_id=world.world_id,
                place_id=place.place_id,
                caption="傍晚街角留影",
                taken_at=utc_now_iso(),
                thumb_ref="./api/photos/image/demo1",
            )
        )
        r_vn = await self.client.post(
            "/api/postcards/voice-note",
            json={"postcard_id": "pin:pin_pc_1", "voice_text": "风很轻，给你录了三秒钟。", "voice_duration_sec": 3.2},
        )
        self.assertEqual(r_vn.status, 200)

        r_w = await self.client.get("/api/postcards/widget")
        self.assertEqual(r_w.status, 200)
        etag = r_w.headers.get("ETag")
        self.assertTrue(etag)
        w_data = (await r_w.json())["data"]
        self.assertEqual(w_data["card"]["postcard_id"], "pin:pin_pc_1")
        self.assertTrue(w_data["card"]["has_voice_note"])

        # Conditional 304 check
        r_304 = await self.client.get("/api/postcards/widget", headers={"If-None-Match": etag})
        self.assertEqual(r_304.status, 304)

    async def test_laya_gate_http_and_m4_proactive_confirm_consume(self) -> None:
        r_get = await self.client.get("/api/laya/gate-status")
        self.assertEqual(r_get.status, 200)
        d0 = (await r_get.json())["data"]
        self.assertEqual(d0["scene_auto_decision_gate"], "auto_jev")
        self.assertEqual(d0["config_path"], "autonomy.scene_auto_decision_gate")

        r_upd = await self.client.post("/api/laya/gate-update", json={"scene_auto_decision_gate": "off"})
        self.assertEqual(r_upd.status, 200)
        self.assertEqual((await r_upd.json())["data"]["scene_auto_decision_gate"], "off")

        # M4: Proactive candidate only marked consumed after confirmed submit_proactive_signal acceptance
        rid, world, _, place = self.svc.resolve_active_context()
        cand = ProactiveCandidate(
            candidate_id="cand_m4_test",
            role_id=rid,
            source_owner="map.journey",
            thought_origin="map_journey_event",
            event_type="first_visit",
            title="初次抵达",
            detail="第一次来到这里",
            note="",
            place_id=place.place_id,
            occurred_at=utc_now_iso(),
            expires_at="",
            resonance_score=0.85,
        )
        self.svc.storage.add_proactive_candidate(cand, world_id=world.world_id)
        cb = CompanionBridge(self.svc, is_enabled_fn=lambda: True)

        class _RejectingHost:
            def submit_proactive_signal(self, signal_id, **kwargs):
                return {"accepted": False, "reason": "quiet_hours"}

        r_rej = await cb.dispatch_proactive_candidate_async(cand, world_id=world.world_id, role_id=rid, host_api=_RejectingHost())
        self.assertFalse(r_rej["submitted"])
        self.assertFalse(r_rej["consumed"])
        # Still unconsumed in DB!
        still_pending = self.svc.storage.poll_proactive_candidates(rid, limit=5, mark_consumed=False)
        self.assertEqual([c.candidate_id for c in still_pending], ["cand_m4_test"])

        seen_idem: list[str] = []

        class _AcceptingHost:
            def submit_proactive_signal(self, signal_id, **kwargs):
                seen_idem.append(str(kwargs.get("idempotency_key") or ""))
                return {"accepted": True, "queued": True}

        r_ok = await cb.dispatch_proactive_candidate_async(cand, world_id=world.world_id, role_id=rid, host_api=_AcceptingHost())
        self.assertTrue(r_ok["submitted"])
        self.assertTrue(r_ok["consumed"])
        self.assertEqual(seen_idem, ["map_proactive:cand_m4_test"])
        after_pending = self.svc.storage.poll_proactive_candidates(rid, limit=5, mark_consumed=False)
        self.assertEqual(after_pending, [])

    async def test_m5_scene_auto_art_records_clear_skip_reason(self) -> None:
        self.svc.config["scene_auto_generate"] = False
        res = await self.art_bridge.maybe_trigger_smart_scene_art(reason="weather_shift", scope="private")
        self.assertFalse(res["triggered"])
        self.assertEqual(res["reason"], "disabled")
        diag = self.svc.get_scene_auto_art_diagnostics()
        self.assertEqual(diag["last_skip_reason"], "disabled")
        self.assertTrue(diag["last_skip_reason_zh"])
