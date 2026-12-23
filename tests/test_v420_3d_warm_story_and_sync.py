"""Regression suite for Item #3 (warm 3D buildings), Item #4 (zero-zombie game sync & 107 labels),
and Item #5 (zero-zombie live schedule mirror & 1-shot LLM story arc engine).

Strictly neutral test fixtures (zero personal lore).
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_parts.helpers import normalize_spatial_interaction
from core.geo_gateway import GeoGateway, THEME_STYLE_TOKENS
from core.map_service import MapCompanionService
from core.spatial_interaction import ACTIVITY_LABELS, build_spatial_activity, normalize_presence_interaction
from core.sse_hub import CANONICAL_SSE_EVENTS
from core.story_arc_engine import (
    build_story_arc_llm_prompts,
    create_story_arc_state,
    generate_llm_story_arc,
    parse_llm_story_arc_response,
    serialize_story_arc_summary,
)
from core.world_models import PlaceNode, WeatherInfo, World


class TestWarm3dArchitectureStyle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(self._tmp.name),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        self.gw: GeoGateway = self.svc.geo_gateway

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def test_vector3d_warm_bright_rising_buildings_ao_shadow_and_symbol_zorder(self) -> None:
        raw_liberty = {
            "version": 8,
            "sources": {"openmaptiles": {"type": "vector", "tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"]}},
            "layers": [
                {"id": "background", "type": "background", "paint": {"background-color": "#f8f4f0"}},
                {"id": "building", "type": "fill", "source": "openmaptiles", "source-layer": "building", "paint": {"fill-color": "#ccc"}},
                {"id": "road_label", "type": "symbol", "source": "openmaptiles", "source-layer": "transportation_name", "layout": {"text-field": "{name}"}, "paint": {}},
                # Intentionally place building-3d AFTER symbol to prove z-order correction!
                {"id": "building-3d", "type": "fill-extrusion", "source": "openmaptiles", "source-layer": "building", "minzoom": 13, "paint": {}},
            ],
        }
        styled = self.gw._enhance_openfreemap_style(
            raw_liberty,
            theme_id="muji_paper",
            tile_base_url="/api",
            style_mode="vector3d",
        )
        layers = styled["layers"]
        ids = [l["id"] for l in layers]

        # 1. Warm daylight horizon fog sky & zero atmosphere-blend
        self.assertEqual(styled["sky"]["atmosphere-blend"], 0)
        self.assertGreaterEqual(styled["sky"]["fog-ground-blend"], 0.30)
        self.assertEqual(styled["sky"]["horizon-color"], "#f2ece0")

        # 2. Low-cost 2D contact AO shadow exists below building footprint with smooth z14.0->14.8 opacity ramp
        self.assertIn("building-ao-shadow", ids)
        ao = next(l for l in layers if l["id"] == "building-ao-shadow")
        self.assertEqual(ao["paint"]["fill-translate"], [3, 3])
        self.assertEqual(ao["minzoom"], 14.0)
        self.assertEqual(ao["paint"]["fill-opacity"], ["interpolate", ["linear"], ["zoom"], 14.0, 0, 14.8, 1])

        # 3. ALL fill-extrusion layers strictly BELOW the first text label symbol layer & unconditionally minzoom 13.5
        first_sym_idx = next(i for i, l in enumerate(layers) if l.get("type") == "symbol")
        for idx, lyr in enumerate(layers):
            if lyr.get("type") == "fill-extrusion":
                self.assertLess(idx, first_sym_idx, f"fill-extrusion {lyr['id']} must sit below road/POI symbol layers")
                self.assertEqual(lyr["minzoom"], 13.5)

        # 4. Single-pass opaque 1.0, smooth z13.8->15.0 extrusion, bright-rising sandstone ramp + soft OSM colour pass-through
        b3d = next(l for l in layers if l["id"] == "building-3d")
        self.assertEqual(b3d["paint"]["fill-extrusion-opacity"], 1.0)
        self.assertTrue(b3d["paint"]["fill-extrusion-vertical-gradient"])
        self.assertEqual(b3d["paint"]["fill-extrusion-height"][3], 13.8)
        self.assertEqual(b3d["paint"]["fill-extrusion-height"][5], 15.0)
        color_expr = b3d["paint"]["fill-extrusion-color"]
        self.assertEqual(color_expr[0], "match")
        ramp = color_expr[-1]
        self.assertEqual(ramp[0], "interpolate")
        self.assertIn("#e4d9c7", ramp)
        self.assertIn("#efe6d6", ramp)
        self.assertIn("#f7f0e2", ramp)
        self.assertIn("#e6cfb3", ramp)

        # 5. Warm parchment halo on symbol labels
        road_lbl = next(l for l in layers if l["id"] == "road_label")
        self.assertEqual(road_lbl["paint"]["text-halo-color"], "rgba(252, 248, 240, 0.92)")
        self.assertGreaterEqual(road_lbl["paint"]["text-halo-width"], 1.8)

        # 6. Night mode uses midnight blueprint ramp + warm gold landmark crown + moonlight road labels
        dark = self.gw._enhance_openfreemap_style(
            raw_liberty,
            theme_id="starlight_blueprint",
            tile_base_url="/api",
            style_mode="night",
        )
        dark_b3d = next(l for l in dark["layers"] if l["id"] == "building-3d")
        self.assertIn("#1c2940", dark_b3d["paint"]["fill-extrusion-color"])
        self.assertIn("#c99d62", dark_b3d["paint"]["fill-extrusion-color"])
        self.assertEqual(THEME_STYLE_TOKENS["starlight_blueprint"]["building_landmark"], "#c99d62")
        dark_lbl = next(l for l in dark["layers"] if l["id"] == "road_label")
        self.assertEqual(dark_lbl["paint"]["text-color"], "#d8e4f5")
        self.assertEqual(dark_lbl["paint"]["text-halo-color"], "#0a1222")

    def test_openfreemap_liberty_and_dark_3d_layer_partition_order(self) -> None:
        # Regression for #236-1 & #236-3:
        # Liberty places road_one_way_arrow (symbol) BEFORE bridge_* & 2D building;
        # Dark places water_name (symbol) BEFORE 2D building & roads.
        # Clean 3-way partition must place ground/roads/bridges/one_way/AO/2D-building < building-3d < text labels.
        liberty_like = {
            "version": 8,
            "sources": {"openmaptiles": {"type": "vector", "tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"]}},
            "layers": [
                {"id": "background", "type": "background", "paint": {"background-color": "#f8f4f0"}},
                {"id": "water", "type": "fill", "source": "openmaptiles", "source-layer": "water", "paint": {"fill-color": "#9bc"}},
                {"id": "road_primary", "type": "line", "source": "openmaptiles", "source-layer": "transportation", "paint": {}},
                {"id": "road_one_way_arrow", "type": "symbol", "source": "openmaptiles", "source-layer": "transportation", "layout": {"icon-image": "oneway"}, "paint": {}},
                {"id": "bridge_primary", "type": "line", "source": "openmaptiles", "source-layer": "transportation", "paint": {}},
                {"id": "building", "type": "fill", "source": "openmaptiles", "source-layer": "building", "paint": {"fill-color": "#ccc"}},
                {"id": "building-3d", "type": "fill-extrusion", "source": "openmaptiles", "source-layer": "building", "minzoom": 14, "paint": {}},
                {"id": "waterway_line_label", "type": "symbol", "source": "openmaptiles", "source-layer": "waterway", "layout": {"text-field": "{name}"}, "paint": {}},
                {"id": "highway_name_major", "type": "symbol", "source": "openmaptiles", "source-layer": "transportation_name", "layout": {"text-field": "{name}"}, "paint": {}},
                {"id": "poi_r1", "type": "symbol", "source": "openmaptiles", "source-layer": "poi", "layout": {"text-field": "{name}"}, "paint": {}},
                {"id": "place_city", "type": "symbol", "source": "openmaptiles", "source-layer": "place", "layout": {"text-field": "{name}"}, "paint": {}},
            ],
        }
        styled_light = self.gw._enhance_openfreemap_style(
            liberty_like, theme_id="muji_paper", tile_base_url="/api", style_mode="vector3d"
        )
        light_ids = [l["id"] for l in styled_light["layers"]]
        b3d_idx = light_ids.index("building-3d")
        self.assertEqual(styled_light["layers"][b3d_idx]["minzoom"], 13.5)
        for below_id in ("background", "water", "road_one_way_arrow", "building-ao-shadow", "building"):
            self.assertLess(light_ids.index(below_id), b3d_idx, f"{below_id} must sit below building-3d in Liberty")
        self.assertLess(light_ids.index("building-ao-shadow"), light_ids.index("building"))
        for above_id in ("waterway_line_label", "highway_name_major", "poi_r1", "place_city"):
            self.assertGreater(light_ids.index(above_id), b3d_idx, f"{above_id} must sit above building-3d in Liberty")

        dark_like = {
            "version": 8,
            "sources": {"openmaptiles": {"type": "vector", "tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"]}},
            "layers": [
                {"id": "background", "type": "background", "paint": {"background-color": "#090f1c"}},
                {"id": "water", "type": "fill", "source": "openmaptiles", "source-layer": "water", "paint": {"fill-color": "#0e1d36"}},
                {"id": "water_name", "type": "symbol", "source": "openmaptiles", "source-layer": "water_name", "layout": {"text-field": "{name}"}, "paint": {}},
                {"id": "building", "type": "fill", "source": "openmaptiles", "source-layer": "building", "paint": {"fill-color": "#1a2234"}},
                {"id": "road_primary", "type": "line", "source": "openmaptiles", "source-layer": "transportation", "paint": {}},
                {"id": "bridge_primary", "type": "line", "source": "openmaptiles", "source-layer": "transportation", "paint": {}},
                {"id": "label_road", "type": "symbol", "source": "openmaptiles", "source-layer": "transportation_name", "layout": {"text-field": "{name}"}, "paint": {"text-color": "#334466"}},
                {"id": "place_city", "type": "symbol", "source": "openmaptiles", "source-layer": "place", "layout": {"text-field": "{name}"}, "paint": {}},
            ],
        }
        styled_dark = self.gw._enhance_openfreemap_style(
            dark_like, theme_id="starlight_blueprint", tile_base_url="/api", style_mode="night"
        )
        dark_ids = [l["id"] for l in styled_dark["layers"]]
        dark_b3d_idx = dark_ids.index("building-3d")
        self.assertEqual(styled_dark["layers"][dark_b3d_idx]["minzoom"], 13.5)
        for below_id in ("background", "water", "building-ao-shadow", "building"):
            self.assertLess(dark_ids.index(below_id), dark_b3d_idx, f"{below_id} must sit below building-3d in Dark")
        for idx, lyr in enumerate(styled_dark["layers"]):
            if lyr.get("type") == "line":
                self.assertLess(idx, dark_b3d_idx, f"road/bridge line {lyr['id']} must sit below building-3d in Dark")
        for above_id in ("water_name", "label_road", "place_city"):
            self.assertGreater(dark_ids.index(above_id), dark_b3d_idx, f"{above_id} must sit above building-3d in Dark")
            lbl = next(l for l in styled_dark["layers"] if l["id"] == above_id)
            self.assertEqual(lbl["paint"]["text-color"], "#d8e4f5")
            self.assertEqual(lbl["paint"]["text-halo-color"], "#0a1222")


class TestZeroZombieGameSyncAndChineseLabels(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(self._tmp.name),
            config={"enable_online_routing": False, "co_present_ttl_minutes": 90},
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    async def test_107_chinese_game_labels_preserved_and_slug_upgraded(self) -> None:
        # Fallback table covers 94 WebUI + 13 chat games + native extension enums
        self.assertGreaterEqual(len(ACTIVITY_LABELS), 115)
        for slug, expected_zh in (
            ("neon_snake", "光轮贪吃蛇"),
            ("air_hockey", "霓虹空气曲棍球"),
            ("tetris_vs", "星穹俄罗斯方块对战"),
            ("hanamikoji", "花见小路"),
            ("number_bomb", "数字炸弹"),
            ("coupon_pouch", "心动扭蛋券包"),
            ("telepathy_sync", "心灵感应盲答"),
            ("gomoku", "五子棋"),
        ):
            self.assertEqual(ACTIVITY_LABELS.get(slug), expected_zh)

        # helpers.py preserves incoming activity_label / game_label / ttl_seconds
        norm_helper = normalize_spatial_interaction(
            {
                "schema": "cep.activity.v1",
                "source": "game",
                "phase": "start",
                "game_type": "neon_snake",
                "game_label": "光轮贪吃蛇",
                "session_id": "s_001",
                "ttl_seconds": 900,
                "role_id": "r1",
            }
        )
        self.assertIsNotNone(norm_helper)
        self.assertEqual(norm_helper["activity_label"], "光轮贪吃蛇")
        self.assertEqual(norm_helper["ttl_seconds"], 900.0)

        # Even if older peer echoes raw slug as activity_label, upgrade via ACTIVITY_LABELS!
        inter = normalize_presence_interaction(
            {"source": "game", "phase": "start", "game_type": "neon_snake", "activity_label": "neon_snake", "session_id": "s_002"}
        )
        self.assertIsNotNone(inter)
        self.assertEqual(inter.activity_label, "光轮贪吃蛇")
        act_doc = build_spatial_activity(inter, anchor="dining_table")
        self.assertEqual(act_doc["chip_label"], "对弈中 · 光轮贪吃蛇 · 餐桌")
        self.assertEqual(act_doc["game_name"], "光轮贪吃蛇")

        # Custom upstream Chinese label takes precedence when distinct from raw slug
        inter_custom = normalize_presence_interaction(
            {"source": "game", "phase": "start", "game_type": "future_game_x", "game_label": "星际飞行棋", "session_id": "s_003"}
        )
        self.assertEqual(inter_custom.activity_label, "星际飞行棋")

    async def test_game_ttl_capped_at_20m_and_observe_leave_clears_split_brain(self) -> None:
        rid, world, _, _ = self.svc.resolve_active_context()
        before = datetime.now(timezone.utc)
        res = await self.svc.on_presence_interaction(
            {
                "source": "game",
                "phase": "start",
                "game_type": "neon_snake",
                "session_id": "room_snake_1",
                "revision": 0,
                "role_id": rid,
            }
        )
        self.assertTrue(res["accepted"])
        self.assertIn("光轮贪吃蛇", res["spatial_activity"]["chip_label"])

        # TTL must be capped <= 20 minutes even though co_present_ttl_minutes is 90
        exp = datetime.fromisoformat(res["spatial_activity"]["expires_at"])
        delta_min = (exp - before).total_seconds() / 60.0
        self.assertLessEqual(delta_min, 20.5)
        self.assertGreaterEqual(delta_min, 19.0)

        # Switching to observe MUST release spatial_sessions AND pop _spatial_activities (ZERO split-brain!)
        await self.svc.presence_action({"action": "observe", "role_id": rid})
        st = await self.svc.get_state(role_id=rid)
        self.assertFalse(st["presence"]["co_present"])
        self.assertIsNone(st["spatial_activity"])
        self.assertIsNone(st["scene_snapshot"].get("spatial_activity"))
        with self.svc.storage._lock:
            ctrl_rows = self.svc.storage._conn.execute(
                "SELECT controlling, ended FROM spatial_sessions WHERE role_id=? AND world_id=?",
                (rid, world.world_id),
            ).fetchall()
        self.assertTrue(ctrl_rows)
        self.assertTrue(all(r["controlling"] == 0 and r["ended"] == 1 for r in ctrl_rows))

        # Even if presence.co_present is flipped externally while controlling=1, _active_spatial_activity evicts it!
        res2 = await self.svc.on_presence_interaction(
            {
                "source": "game",
                "phase": "start",
                "game_type": "neon_snake",
                "session_id": "room_snake_2",
                "revision": 0,
                "role_id": rid,
            }
        )
        self.assertTrue(res2["accepted"])
        p_now = self.svc.storage.get_presence(rid)
        self.svc.storage.upsert_presence(replace(p_now, co_present=False, co_present_expires_at=""))
        self.assertIsNone(self.svc._active_spatial_activity(rid, world.world_id))

    async def test_primary_view_sse_filter_accepts_bound_owner_spatial_activity_and_rejects_foreign(self) -> None:
        # Regression for #255 Finding #1:
        # Standalone `:18768/` SSE (primary_view=True, uid="") must accept spatial_activity start & end
        # stamped with scope_user_id == bound_uid while still rejecting foreign non-bound user IDs.
        for ev in ("spatial_activity", "story_arc_updated", "room_sync_updated", "ui_prefs_updated"):
            self.assertIn(ev, CANONICAL_SSE_EVENTS)

        rid, world, _, _ = self.svc.resolve_active_context()
        bound_uid = "owner_uid_1001"
        foreign_uid = "foreign_uid_9999"
        self.svc._memory_target_fn = (
            lambda *, role_id=None: {
                "platform": "aiocqhttp",
                "owner_bot_id": "bot_1",
                "session_id": f"qq_main:FriendMessage:{bound_uid}",
                "user_id": bound_uid,
                "persona_id": "persona_alpha",
                "scope": "private",
            }
        )

        accepts = self.svc.event_filter(role_id=rid, world_id=world.world_id)
        seq_before = self.svc.sse_hub.latest_seq

        start_res = await self.svc.on_presence_interaction(
            {
                "source": "game",
                "phase": "start",
                "game_type": "neon_snake",
                "session_id": "room_sse_1",
                "revision": 0,
                "role_id": rid,
                "user_id": bound_uid,
            }
        )
        self.assertTrue(start_res["accepted"])

        end_res = await self.svc.on_presence_interaction(
            {
                "source": "game",
                "phase": "end",
                "game_type": "neon_snake",
                "session_id": "room_sse_1",
                "revision": 1,
                "role_id": rid,
                "user_id": bound_uid,
            }
        )
        self.assertTrue(end_res["accepted"])

        polled = self.svc.sse_hub.poll_events(
            seq_before,
            scope_kind="private",
            sanitizer=lambda ev, payload, sc: self.svc.sanitize_event_for_scope(ev, payload, scope_kind=sc),
            accepts=accepts,
        )
        spatial_events = [item for item in polled["events"] if item["type"] == "spatial_activity"]
        self.assertEqual(len(spatial_events), 2, f"Expected start & end spatial_activity SSE events, got: {polled}")
        self.assertIsNotNone(spatial_events[0]["data"].get("spatial_activity"))
        self.assertIn("光轮贪吃蛇", spatial_events[0]["data"]["spatial_activity"].get("chip_label", ""))
        self.assertIsNone(spatial_events[1]["data"].get("spatial_activity"))

        # Foreign user event with scope_user_id != bound_uid MUST still be rejected!
        self.assertFalse(
            accepts(
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "scope_user_id": foreign_uid,
                    "spatial_activity": {"active": True, "source": "game"},
                }
            )
        )
        # Bound owner direct payload accepted
        self.assertTrue(
            accepts(
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "scope_user_id": bound_uid,
                    "spatial_activity": None,
                }
            )
        )


class TestZombieItineraryFixesAndLlmStoryArc(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(self._tmp.name),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    async def test_all_four_zombie_itinerary_bugs_and_host_calendar_mirror(self) -> None:
        rid, world, presence, home = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        other = next(p for p in places if p.place_id != home.place_id)
        now = datetime(2026, 12, 24, 2, 19, tzinfo=timezone.utc)
        yesterday_dep = (now - timedelta(hours=18)).isoformat(timespec="seconds")
        yesterday_arr = (now - timedelta(hours=17)).isoformat(timespec="seconds")

        # Seed a yesterday zombie departed autonomous leg
        self.svc.storage.upsert_itinerary_leg(
            {
                "id": "zombie_dep_1",
                "world_id": world.world_id,
                "role_id": rid,
                "seq": 1,
                "place_id": other.place_id,
                "title": "去街角咖啡馆逛逛",
                "planned_depart_at": yesterday_dep,
                "planned_arrive_at": yesterday_arr,
                "activity_ends_at": yesterday_arr,
                "dwell_minutes": 45,
                "status": "departed",
                "source": "autonomous_daily",
            }
        )

        # Bug 3: list_itinerary_legs with today since_iso MUST NOT resurrect yesterday's zombie departed leg!
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        today_legs = self.svc.storage.list_itinerary_legs(world.world_id, rid, since_iso=today_start)
        self.assertFalse(any(l["id"] == "zombie_dep_1" for l in today_legs))

        # Bug 2: cancel_unfinished_autonomous_legs cancels BOTH planned AND stale departed!
        self.svc.storage.upsert_itinerary_leg(
            {
                "id": "planned_auto_1",
                "world_id": world.world_id,
                "role_id": rid,
                "seq": 2,
                "place_id": other.place_id,
                "title": "自主计划",
                "planned_depart_at": (now + timedelta(hours=2)).isoformat(timespec="seconds"),
                "planned_arrive_at": (now + timedelta(hours=3)).isoformat(timespec="seconds"),
                "status": "planned",
                "source": "autonomous_daily",
            }
        )
        cancelled_n = self.svc.storage.cancel_unfinished_autonomous_legs(
            world.world_id,
            rid,
            since_iso=today_start,
            until_iso=(now + timedelta(hours=22)).isoformat(timespec="seconds"),
        )
        self.assertEqual(cancelled_n, 2)
        self.assertEqual(self.svc.storage.get_itinerary_leg("zombie_dep_1")["status"], "cancelled")
        self.assertEqual(self.svc.storage.get_itinerary_leg("planned_auto_1")["status"], "cancelled")

        # Bug 1: apply_sleep_state_change closes active itinerary_leg_id when clearing transit!
        self.svc.storage.upsert_itinerary_leg(
            {
                "id": "active_commute_leg",
                "world_id": world.world_id,
                "role_id": rid,
                "seq": 3,
                "place_id": other.place_id,
                "title": "晚间散步",
                "planned_depart_at": now.isoformat(timespec="seconds"),
                "planned_arrive_at": (now + timedelta(minutes=30)).isoformat(timespec="seconds"),
                "status": "departed",
                "source": "autonomous_daily",
            }
        )
        self.svc.storage.upsert_presence(
            replace(
                presence,
                state="commuting",
                transit={
                    "from_place_id": home.place_id,
                    "to_place_id": other.place_id,
                    "itinerary_leg_id": "active_commute_leg",
                    "depart_at": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
                    "arrive_at": (datetime.now(timezone.utc) + timedelta(minutes=28)).isoformat(),
                },
            )
        )
        self.svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": True})
        self.assertEqual(self.svc.storage.get_itinerary_leg("active_commute_leg")["status"], "cancelled")
        self.svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": False})

        # Bug 4: commit_calendar reflects host completed transition on an arrived leg!
        cal_meta = {
            "calendar_date": "2026-12-24",
            "calendar_timezone": "UTC",
            "calendar_source": "companion",
            "calendar_complete": True,
            "calendar_revision": 1,
        }
        items_v1 = [
            {"id": "ev_sleep", "title": "夜间睡眠", "start_at": "00:30", "end_at": "03:06", "status": "active", "activity_kind": "sleep"},
            {"id": "ev_piano", "title": "晨间指关节活动与练琴", "start_at": "10:31", "end_at": "11:30", "status": "planned", "place_id": home.place_id},
        ]
        r1 = self.svc.commit_schedule_items(rid, items_v1, calendar=cal_meta, now_utc=now)
        self.assertTrue(r1["accepted"])
        sleep_leg = next(l for l in r1["legs"] if l["title"] == "夜间睡眠")
        self.svc.storage.update_itinerary_leg_status(sleep_leg["id"], "arrived")
        # Host interrupts sleep -> status="completed" at revision 2
        items_v2 = [
            {**items_v1[0], "status": "completed"},
            items_v1[1],
        ]
        r2 = self.svc.commit_schedule_items(rid, items_v2, calendar={**cal_meta, "calendar_revision": 2}, now_utc=now)
        self.assertTrue(r2["accepted"])
        self.assertEqual(self.svc.storage.get_itinerary_leg(sleep_leg["id"])["status"], "completed")

        # Live host today_calendar_items mirrored into private state_snapshot, stripped in group!
        self.svc.attach_hooks(
            companion_snapshot_fn=lambda role_id="": {
                "active_calendar_item": None,
                "today_calendar_items": items_v2,
            }
        )
        priv_state = await self.svc.get_state(role_id=rid, scope="private")
        self.assertEqual(len(priv_state["scene_snapshot"]["today_calendar_items"]), 2)
        self.assertEqual(priv_state["scene_snapshot"]["today_calendar_items"][0]["status"], "completed")
        grp_state = await self.svc.get_state(role_id=rid, scope="group")
        self.assertIsNone(grp_state["scene_snapshot"].get("today_calendar_items"))

    async def test_offline_bilingual_dedup_and_one_shot_llm_story_arc_cached(self) -> None:
        rid, world, _, home = self.svc.resolve_active_context()
        # Construct a music-oriented world with 4 distinct places (landmark opera house + cafe + park + home)
        places = [
            PlaceNode(place_id="p_home", world_id=world.world_id, name="河畔公寓", kind="home", city="布拉格", lat=50.08, lng=14.42),
            PlaceNode(place_id="p_cafe", world_id=world.world_id, name="老城咖啡屋 (Old Town Cafe)", kind="cafe", city="布拉格", lat=50.09, lng=14.43),
            PlaceNode(place_id="p_hall", world_id=world.world_id, name="国家歌剧院", kind="landmark", city="布拉格", lat=50.08, lng=14.41),
            PlaceNode(place_id="p_park", world_id=world.world_id, name="查理河岸公园", kind="park", city="布拉格", lat=50.07, lng=14.40),
        ]
        # Offline bilingual match picks chamber_concert_prep & strictly deduplicates POIs across chapters!
        offline_arc = create_story_arc_state(
            world,
            places,
            persona_text="古典钢琴演奏家，常在排练与演出间隙独自喝热茶。",
            schedule_titles=["晨间指关节活动与肖邦练习"],
        )
        self.assertEqual(offline_arc["template_id"], "chamber_concert_prep")
        ch_pids = [c["place_id"] for c in offline_arc["chapters"]]
        self.assertEqual(len(ch_pids), len(set(ch_pids)), f"Offline chapters must deduplicate POIs: {ch_pids}")
        self.assertTrue(all(c.get("night_whisper") for c in offline_arc["chapters"]))

        # 1-Shot LLM call: compact prompt, enforces real deduplicated POIs even if LLM repeats place_id!
        llm_calls: list[tuple[str, str]] = []

        async def fake_llm(sys_p: str, usr_p: str) -> str:
            llm_calls.append((sys_p, usr_p))
            return json.dumps(
                {
                    "title": "夜曲排练与雨季手记",
                    "theme_tag": "练琴间隙",
                    "chapters": [
                        {"day_index": 1, "title": "琴房慢板重校", "beat_summary": "趁阵雨落窗，把夜曲左手伴奏拆开慢练两遍。", "place_id": "p_cafe", "night_whisper": "凌晨雨还没停，谱架铅笔批注留到天亮再顺。", "scene_art_cue": "grand piano by rainy window warm brass lamp"},
                        # Intentionally repeat p_cafe on Day 2 to verify server-side POI dedup!
                        {"day_index": 2, "title": "咖啡角翻旧谱", "beat_summary": "在靠窗木桌翻看老版本指法注记，喝一杯热可可。", "place_id": "p_cafe", "night_whisper": "把借来的指法注记收进书包，安心歇息。", "scene_art_cue": "sheet music beside cocoa mug in warm cafe"},
                        {"day_index": 3, "title": "穹顶声场试音", "beat_summary": "趁傍晚空档去歌剧院感受厅堂混响和踏板余韵。", "place_id": "p_hall", "night_whisper": "剧场回声还停在耳畔，睡前写下两行踏板笔记。", "scene_art_cue": "empty concert hall warm stage lights"},
                    ],
                },
                ensure_ascii=False,
            )

        sys_p, usr_p = build_story_arc_llm_prompts(
            world=world,
            places=places,
            role_name="林初",
            persona_text="古典钢琴演奏家",
            bot_profile="偏好安静的雨天练琴",
            memory_snippets=["上周在老城咖啡屋聊过夜曲节拍"],
            today_schedule=[{"start_local": "10:31", "title": "晨间指关节活动"}],
            last_dream={"title": "雨中礼堂", "summary": "梦见空荡荡的金色舞台"},
            weather=WeatherInfo(code="rain", condition="阵雨", temperature_c=7.0, solar_phase="night"),
        )
        self.assertLessEqual(len(usr_p), 1200)
        self.assertIn("晨间指关节活动", usr_p)
        self.assertIn("雨中礼堂", usr_p)
        self.assertIn("上周在老城咖啡屋聊过夜曲节拍", usr_p)

        llm_arc = await generate_llm_story_arc(fake_llm, world=world, places=places, role_name="林初")
        self.assertIsNotNone(llm_arc)
        self.assertEqual(llm_arc["grounding_source"], "llm_persona_memory")
        self.assertEqual(len(llm_calls), 1)
        llm_pids = [c["place_id"] for c in llm_arc["chapters"]]
        self.assertEqual(len(llm_pids), len(set(llm_pids)), f"LLM chapters must strictly deduplicate POIs: {llm_pids}")
        self.assertNotEqual(llm_pids[0], llm_pids[1])

        # Night whisper serialization
        night_sum = serialize_story_arc_summary(llm_arc, is_night_or_sleep=True)
        day_sum = serialize_story_arc_summary(llm_arc, is_night_or_sleep=False)
        self.assertTrue(night_sum["is_night_whisper"])
        self.assertIn("凌晨雨还没停", night_sum["display_beat"])
        self.assertFalse(day_sum["is_night_whisper"])
        self.assertIn("左手伴奏", day_sum["display_beat"])

        # End-to-end service caching: start_new=True calls LLM once, repeat get_story_arc() calls LLM 0 times!
        for p in places:
            self.svc.storage.upsert_place(p)
        llm_calls.clear()
        self.svc.attach_hooks(
            llm_callable=fake_llm,
            story_grounding_fn=lambda **kw: {"memories": ["共同听过一场室内乐"], "bot_profile": "安静练琴"},
        )
        fresh = await self.svc.advance_story_arc(role_id=rid, world_id=world.world_id, start_new=True)
        self.assertEqual(fresh["grounding_source"], "llm_persona_memory")
        self.assertEqual(len(llm_calls), 1)

        # Cached in SQLite -> 0 extra LLM calls on subsequent reads!
        cached = self.svc.get_story_arc(role_id=rid, world_id=world.world_id)
        self.assertEqual(cached["arc_id"], fresh["arc_id"])
        self.assertEqual(len(llm_calls), 1)


if __name__ == "__main__":
    unittest.main()
