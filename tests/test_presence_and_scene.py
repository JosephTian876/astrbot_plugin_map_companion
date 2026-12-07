"""Unit tests for PresenceFSM, schedule dedup, and single-source SceneSnapshot invariants."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.presence_fsm import PresenceFSM, build_scene_snapshot, deduplicate_schedule_items
from core.routing_engine import RoutingEngine
from core.world_models import (
    JourneyLog,
    PlaceNode,
    PresenceState,
    SceneMessage,
    WeatherInfo,
    World,
)


class TestPresenceAndSceneSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World(
            world_id="modern_apartment",
            role_id="companion",
            role_name="你的伙伴",
            name="现代暖光公寓 · 晨光海滨城",
            mode="real",
        )
        self.garden = PlaceNode(
            place_id="apt:park",
            world_id="modern_apartment",
            name="夕阳观海公园",
            city="晨光海滨城",
            region_name="海滨湾区",
            kind="park",
            indoor_or_outdoor="outdoor",
            lat=36.0542,
            lng=120.3738,
            timezone="Asia/Shanghai",
            visit_count=6,
            familiarity_score=0.72,
            fog_state="visited",
        )
        self.house = PlaceNode(
            place_id="apt:home",
            world_id="modern_apartment",
            name="现代暖光公寓",
            city="晨光海滨城",
            region_name="海滨湾区",
            kind="home",
            indoor_or_outdoor="indoor",
            lat=36.0671,
            lng=120.3826,
            timezone="Asia/Shanghai",
            visit_count=50,
            familiarity_score=1.0,
            fog_state="home",
        )
        self.weather = WeatherInfo(
            code="rain_light",
            condition="小雨",
            temperature_c=9.0,
            humidity_pct=82,
            solar_phase="dusk",
            source="fallback",
        )

    def test_anti_repetition_schedule_dedup(self) -> None:
        items = [
            {"title": "海滨木栈道散步", "place_id": "apt:boardwalk", "detail": "吹吹海风看日落", "minutes": 34},
            {"title": "海滨木栈道散步", "place_id": "apt:boardwalk", "detail": "吹吹海风看日落", "minutes": 34},
            {"title": "海滨木栈道散步", "place_id": "apt:boardwalk", "detail": "吹吹海风看日落！", "minutes": 34},
            {"title": "拐角咖啡馆歇脚", "place_id": "apt:cafe", "detail": "点一杯手冲咖啡", "minutes": 40},
        ]
        deduped, removed = deduplicate_schedule_items(items)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(removed, 2)
        self.assertEqual(deduped[0]["place_id"], "apt:boardwalk")
        self.assertEqual(deduped[1]["place_id"], "apt:cafe")

    def test_scene_snapshot_strict_place_id_log_isolation(self) -> None:
        """Eliminate 3-way contradiction: indoor fireplace logs NEVER leak into outdoor park!"""
        presence = PresenceState(
            role_id="companion",
            world_id=self.world.world_id,
            current_place_id=self.garden.place_id,
            state="staying",
            presence_mode="observing",
            co_present=False,
            current_lat=self.garden.lat,
            current_lng=self.garden.lng,
            mood="calm",
            activity="在观海公园透气",
        )
        logs = [
            JourneyLog(
                log_id="log_indoor_home",
                world_id=self.world.world_id,
                role_id="companion",
                place_id=self.house.place_id,
                arrived_at="2026-12-02T14:00:00+08:00",
                summary="在暖光客厅记下今天的故事",
                weather_summary="小雨 9°C",
            ),
            JourneyLog(
                log_id="log_outdoor_park",
                world_id=self.world.world_id,
                role_id="companion",
                place_id=self.garden.place_id,
                arrived_at="2026-12-02T15:00:00+08:00",
                summary="打着透明伞在海边长椅透气",
                weather_summary="小雨 9°C",
            ),
        ]
        snap = build_scene_snapshot(
            world=self.world,
            place=self.garden,
            presence=presence,
            weather=self.weather,
            indoor_space=None,
            logs=logs,
            messages=[],
            user_home={"city": "你的城市", "lat": 31.2304, "lng": 121.4737, "timezone": "Asia/Shanghai"},
            scope_kind="private",
        )
        self.assertEqual(snap.place_id, "apt:park")
        self.assertEqual(snap.indoor_or_outdoor, "outdoor")
        self.assertEqual(snap.weather["code"], "rain_light")
        self.assertEqual(len(snap.place_logs), 1)
        self.assertEqual(snap.place_logs[0]["log_id"], "log_outdoor_park")
        self.assertNotIn("暖光客厅", snap.place_logs[0]["summary"])
        self.assertIsNotNone(snap.distance_arc)
        self.assertIn("你的城市", snap.distance_arc["label"])

    def test_group_scope_strips_private_presence_and_distance(self) -> None:
        presence = PresenceState(
            role_id="companion",
            world_id=self.world.world_id,
            current_place_id=self.garden.place_id,
            state="co_present",
            presence_mode="co_present",
            co_present=True,
            current_lat=self.garden.lat,
            current_lng=self.garden.lng,
        )
        private_log = JourneyLog(
            log_id="log_priv",
            world_id=self.world.world_id,
            role_id="companion",
            place_id=self.garden.place_id,
            arrived_at="2026-12-02T15:00:00+08:00",
            summary="只和你说的小秘密",
            visibility="private_pair",
        )
        public_log = JourneyLog(
            log_id="log_pub",
            world_id=self.world.world_id,
            role_id="companion",
            place_id=self.garden.place_id,
            arrived_at="2026-12-02T15:05:00+08:00",
            summary="在海滨公园看海风吹过草坪",
            visibility="public",
        )
        priv_msg = SceneMessage(
            id="m_priv",
            world_id=self.world.world_id,
            role_id="companion",
            place_id=self.garden.place_id,
            sender="role",
            name="你的伙伴",
            text="私聊专属消息",
            visibility="private_pair",
        )
        snap = build_scene_snapshot(
            world=self.world,
            place=self.garden,
            presence=presence,
            weather=self.weather,
            indoor_space=None,
            logs=[private_log, public_log],
            messages=[priv_msg],
            user_home={"city": "你的城市", "lat": 31.2304, "lng": 121.4737, "timezone": "Asia/Shanghai"},
            scope_kind="group",
        )
        self.assertFalse(snap.co_present)
        self.assertIsNone(snap.distance_arc)
        self.assertEqual([l["log_id"] for l in snap.place_logs], ["log_pub"])
        self.assertEqual(snap.recent_messages, [])

    def test_commute_fsm_interpolation_and_arrival(self) -> None:
        router = RoutingEngine()
        plan = router.plan_route(self.house, self.garden, requested_mode="walk", realism_level=1)
        t0 = datetime(2026, 12, 2, 14, 0, 0, tzinfo=timezone.utc)
        transit = plan.to_transit_dict(t0, speed_multiplier=1.0)
        presence = PresenceState(
            role_id="companion",
            world_id=self.world.world_id,
            current_place_id=self.house.place_id,
            state="commuting",
            presence_mode="observing",
            current_lat=self.house.lat,
            current_lng=self.house.lng,
            transit=transit,
        )
        # Halfway through commute
        half_dt = t0 + timedelta(minutes=transit["effective_duration_min"] / 2.0)
        mid, arrived = PresenceFSM.advance_commute(presence, now_utc=half_dt)
        self.assertFalse(arrived)
        self.assertGreater(mid.transit["progress"], 0.4)
        self.assertLess(mid.transit["progress"], 0.6)

        # Past ETA -> arrived!
        end_dt = t0 + timedelta(minutes=transit["effective_duration_min"] + 1.0)
        done, arrived_end = PresenceFSM.advance_commute(presence, now_utc=end_dt)
        self.assertTrue(arrived_end)
        self.assertEqual(done.transit["progress"], 1.0)


if __name__ == "__main__":
    unittest.main()
