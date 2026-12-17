"""Unit tests for pure-math coordinate transforms and deterministic 0-token routing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.coord_transform import (
    bd09_to_gcj02,
    compute_cumulative_ratios,
    gcj02_to_bd09,
    gcj02_to_wgs84,
    great_circle_points,
    haversine_km,
    initial_bearing_deg,
    interpolate_polyline,
    is_in_china_mainland,
    wgs84_to_gcj02,
)
from core.routing_engine import RoutingEngine
from core.world_models import PlaceNode, WeatherInfo


class TestCoordTransform(unittest.TestCase):
    def test_dateline_short_arc_repeated_points_and_constant_route_index(self) -> None:
        from unittest.mock import patch
        from datetime import datetime, timezone
        from core.presence_fsm import PresenceFSM
        from core.photo_autonomy import resolve_photo_pin_coords
        from core.world_models import PresenceState

        for lat in (0.0, 89.9, -89.9):
            for sign in (1, -1):
                points = [(lat, sign * 179.0), (lat, sign * 179.0), (lat, sign * -179.0)]
                index = compute_cumulative_ratios(points)
                with patch("core.coord_transform.haversine_km", side_effect=AssertionError("recomputed")):
                    samples = [interpolate_polyline(points, i / 10, cumulative_ratios=index) for i in range(11)]
                assert samples[0] == points[0] and samples[-1] == points[-1]
                assert abs(samples[5][1]) == 180
                for (_, a), (_, b) in zip(samples, samples[1:]):
                    assert abs((b - a + 180) % 360 - 180) <= 0.201
                assert interpolate_polyline(points, 0.5, geographic=False) == (lat, 0.0)
        presence = PresenceState(
            role_id="r", world_id="w", current_place_id="origin", state="commuting",
            transit={"waypoints": [[10, 179], [10, -179]], "mode": "flight",
                     "started_at": "2026-01-01T00:00:00+00:00", "eta_at": "2026-01-01T02:00:00+00:00"},
        )
        half, done = PresenceFSM.advance_commute(presence, now_utc=datetime(2026, 1, 1, 1, tzinfo=timezone.utc))
        assert not done and abs(half.current_lng) == 180
        assert resolve_photo_pin_coords(presence=half, target_place=None) == (10.0, half.current_lng, True)
        assert half.transit["cumulative_ratios"] == [0.0, 1.0]

    def test_leg_mode_position_and_progress_follow_durations(self) -> None:
        from datetime import datetime, timedelta, timezone
        from core.presence_fsm import PresenceFSM
        from core.routing_engine import RouteLeg, RoutePlan
        from core.world_models import PresenceState

        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        plan = RoutePlan(
            "edge", "a", "b", "B", "flight", "飞机", 101, 60, 60, 1, False,
            waypoints=[[0, 0], [0, 1], [0, 101]],
            legs=[
                RouteLeg("walk", "步行", "A", "X", 1, 30, [[0, 0], [0, 1]]),
                RouteLeg("flight", "飞行", "X", "B", 100, 30, [[0, 1], [0, 101]]),
            ],
        )
        transit = plan.to_transit_dict(start)
        assert transit["active_leg_mode"] == "walk"
        assert transit["active_leg_position"] == {"x": 0, "y": 0}
        presence = PresenceState(role_id="r", world_id="w", current_place_id="a",
                                 state="commuting", transit=transit)
        for minute, idx, fraction, lng in ((15, 0, .5, .5), (30, 1, 0, 1),
                                           (45, 1, .5, 51), (60, 1, 1, 101)):
            now = start + timedelta(minutes=minute)
            updated, done = PresenceFSM.advance_commute(presence, now_utc=now)
            projected = updated.transit
            assert projected["active_leg_mode"] == plan.legs[idx].mode
            assert projected["active_leg_label"] == plan.legs[idx].label
            assert projected["active_leg_index"] == idx
            assert projected["active_leg_progress"] == fraction
            assert projected["active_leg_position"] == {"x": lng, "y": 0}
            assert updated.current_lng == lng and done == (minute == 60)
        transit["legs"][1]["waypoints"] = []
        updated, _ = PresenceFSM.advance_commute(presence, now_utc=start + timedelta(minutes=45))
        assert updated.transit["active_leg_position"] is None

    def test_china_mainland_detection(self) -> None:
        self.assertTrue(is_in_china_mainland(39.9042, 116.4074))   # Beijing
        self.assertTrue(is_in_china_mainland(31.2304, 121.4737))   # Shanghai
        self.assertFalse(is_in_china_mainland(47.3769, 8.5417))    # Zurich
        self.assertFalse(is_in_china_mainland(37.5665, 126.9780))  # Seoul

    def test_wgs84_gcj02_roundtrip_and_overseas_identity(self) -> None:
        # Beijing: noticeable shift in GCJ-02, accurate roundtrip back to WGS-84
        lat, lng = 39.9042, 116.4074
        glat, glng = wgs84_to_gcj02(lat, lng)
        self.assertGreater(abs(glat - lat) + abs(glng - lng), 0.002)
        wlat, wlng = gcj02_to_wgs84(glat, glng)
        self.assertAlmostEqual(wlat, lat, places=4)
        self.assertAlmostEqual(wlng, lng, places=4)

        # Zurich & Seoul: ZERO offset outside China Mainland
        for olat, olng in ((47.3769, 8.5417), (37.5665, 126.9780)):
            self.assertEqual(wgs84_to_gcj02(olat, olng), (olat, olng))
            self.assertEqual(gcj02_to_wgs84(olat, olng), (olat, olng))

    def test_gcj02_bd09_roundtrip(self) -> None:
        glat, glng = 31.2304, 121.4737
        blat, blng = gcj02_to_bd09(glat, glng)
        r_lat, r_lng = bd09_to_gcj02(blat, blng)
        self.assertAlmostEqual(r_lat, glat, places=4)
        self.assertAlmostEqual(r_lng, glng, places=4)

    def test_haversine_great_circle_and_interpolation(self) -> None:
        bj_zurich = haversine_km(39.9042, 116.4074, 47.3769, 8.5417)
        self.assertGreater(bj_zurich, 7800)
        self.assertLess(bj_zurich, 8200)

        zurich_seoul = haversine_km(47.4647, 8.5492, 37.4602, 126.4407)
        self.assertGreater(zurich_seoul, 8500)
        self.assertLess(zurich_seoul, 9000)

        arc = great_circle_points(47.4647, 8.5492, 37.4602, 126.4407, steps=24)
        self.assertEqual(len(arc), 25)
        self.assertAlmostEqual(arc[0][0], 47.4647, places=3)
        self.assertAlmostEqual(arc[-1][0], 37.4602, places=3)

        # Midpoint of ZRH -> ICN arcs north across Eurasia (>55 deg N)
        mid_lat, _ = interpolate_polyline(arc, 0.5)
        self.assertGreater(mid_lat, 55.0)
        self.assertGreaterEqual(initial_bearing_deg(47.46, 8.55, 37.46, 126.44), 0.0)


class TestRoutingEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.router = RoutingEngine()
        self.zurich_apt = PlaceNode(
            place_id="zurich:apartment",
            world_id="modern_apartment",
            name="湖畔暖光公寓",
            city="苏黎世",
            kind="home",
            lat=47.3769,
            lng=8.5417,
            timezone="Europe/Zurich",
        )
        self.lake_gallery = PlaceNode(
            place_id="zurich:gallery",
            world_id="modern_apartment",
            name="湖畔现代艺术馆",
            city="苏黎世",
            kind="studio",
            lat=47.3702,
            lng=8.5484,
            timezone="Europe/Zurich",
        )
        self.zrh = PlaceNode(
            place_id="zurich:airport",
            world_id="modern_apartment",
            name="苏黎世国际机场 (ZRH)",
            city="苏黎世",
            kind="airport",
            lat=47.4647,
            lng=8.5492,
            timezone="Europe/Zurich",
        )
        self.icn = PlaceNode(
            place_id="seoul:incheon",
            world_id="modern_apartment",
            name="首尔仁川国际机场 (ICN)",
            city="首尔",
            kind="airport",
            lat=37.4602,
            lng=126.4407,
            timezone="Asia/Seoul",
        )

    def test_urban_tram_and_intercontinental_flight_eta(self) -> None:
        tram_plan = self.router.plan_route(
            self.zurich_apt, self.lake_gallery, requested_mode="tram", realism_level=1
        )
        self.assertEqual(tram_plan.mode, "tram")
        self.assertGreater(tram_plan.duration_min, 5.0)
        self.assertLess(tram_plan.duration_min, 30.0)
        self.assertFalse(tram_plan.chat_locked)
        self.assertGreaterEqual(len(tram_plan.waypoints), 2)

        flight_plan = self.router.plan_route(
            self.zrh, self.icn, requested_mode="flight", realism_level=3, timezone_diff_hours=8.0
        )
        self.assertEqual(flight_plan.mode, "flight")
        # ~8750 km / 850 km/h * 60 + 90m ~= 708 min (~11h48m)
        self.assertGreater(flight_plan.duration_min, 630.0)
        self.assertLess(flight_plan.duration_min, 780.0)
        self.assertIsNotNone(flight_plan.flight_window)
        self.assertTrue(bool(flight_plan.jetlag_note))

    def test_three_tier_commute_realism_behaviors(self) -> None:
        storm = WeatherInfo(code="storm", condition="雷雨", temperature_c=12.0, solar_phase="afternoon")
        outdoor_park = PlaceNode(
            place_id="zurich:lake_park",
            world_id="modern_apartment",
            name="湖畔林荫公园",
            city="苏黎世",
            kind="park",
            indoor_or_outdoor="outdoor",
            lat=47.3667,
            lng=8.5500,
            timezone="Europe/Zurich",
        )

        # Tier 1: 意境轻享档 NEVER hard-locks chat even on flights
        t1 = self.router.plan_route(self.zrh, self.icn, requested_mode="flight", realism_level=1)
        self.assertFalse(t1.chat_locked)

        # Tier 2: 标准生活档 gives indoor suggestion on severe outdoor weather
        t2 = self.router.plan_route(
            self.zurich_apt, outdoor_park, requested_mode="walk", realism_level=2, weather=storm
        )
        self.assertTrue(bool(t2.indoor_suggestion))
        self.assertFalse(t2.chat_locked)

        # Tier 3: 硬核拟真档 populates flight window metadata for flights
        t3 = self.router.plan_route(
            self.zrh, self.icn, requested_mode="flight", realism_level=3, timezone_diff_hours=8.0
        )
        self.assertIsNotNone(t3.flight_window)


if __name__ == "__main__":
    unittest.main()
