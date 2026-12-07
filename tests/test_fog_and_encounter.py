"""Unit tests for Epistemic Fog-of-War, 4-Gate EncounterEngine, and WeatherService."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.encounter_engine import EncounterEngine
from core.fog_of_war import discover_place, format_familiarity_label, promote_to_home, record_visit
from core.weather_service import (
    WeatherService,
    compute_solar_phase,
    compute_timezone_diff_hours,
    get_local_time_info,
)
from core.world_models import PlaceNode, WeatherInfo


class TestFogOfWar(unittest.TestCase):
    def test_epistemic_fog_progression(self) -> None:
        place = PlaceNode(
            place_id="paris:gallery",
            world_id="modern_apartment",
            name="塞纳河畔美术馆",
            city="巴黎",
            kind="studio",
            fog_state="hidden",
            visit_count=0,
            familiarity_score=0.0,
        )
        discovered = discover_place(place)
        self.assertEqual(discovered.fog_state, "heard")

        visited1, first_visit = record_visit(discovered)
        self.assertTrue(first_visit)
        self.assertEqual(visited1.fog_state, "visited")
        self.assertEqual(visited1.visit_count, 1)
        self.assertIn("初次踏足", format_familiarity_label(visited1.fog_state, visited1.familiarity_score, visited1.visit_count))

        visited2, second_first = record_visit(visited1, increment=13)
        self.assertFalse(second_first)
        self.assertEqual(visited2.visit_count, 14)
        self.assertGreater(visited2.familiarity_score, 0.85)
        self.assertIn("第 14 次到访", format_familiarity_label(visited2.fog_state, visited2.familiarity_score, visited2.visit_count))

        home = promote_to_home(visited2)
        self.assertEqual(home.fog_state, "home")
        self.assertEqual(home.familiarity_score, 1.0)


class TestEncounterEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = EncounterEngine(cooldown_hours=4.0)

    def test_never_emits_outdoor_sunshine_indoors_or_at_midnight(self) -> None:
        bedroom = PlaceNode(
            place_id="zurich:apartment",
            world_id="modern_apartment",
            name="苏黎世暖光公寓",
            city="苏黎世",
            kind="home",
            indoor_or_outdoor="indoor",
            lat=47.3769,
            lng=8.5417,
            timezone="Europe/Zurich",
        )
        midnight_clear = WeatherInfo(
            code="clear",
            condition="晴夜",
            temperature_c=-3.0,
            solar_phase="night",
        )
        for hour in (0, 1, 2, 3, 23):
            dt = datetime(2026, 12, 2, hour, 30, tzinfo=timezone.utc)
            slice_text = self.engine.generate_slice(
                place=bedroom,
                weather=midnight_clear,
                personality_tags=["quiet", "cozy"],
                now_utc=dt,
                force=True,
            )
            self.assertIsNotNone(slice_text)
            self.assertNotIn("阳光", slice_text)
            self.assertNotIn("烈日", slice_text)
            self.assertNotIn("蓝天白云", slice_text)

    def test_cooldown_gate_blocks_spam(self) -> None:
        park = PlaceNode(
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
        snow = WeatherInfo(code="snow_light", condition="小雪", temperature_c=-1.0, solar_phase="afternoon")
        now = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
        recent = (now - timedelta(hours=1.5)).isoformat()
        blocked = self.engine.generate_slice(
            place=park, weather=snow, last_slice_at=recent, now_utc=now, force=False
        )
        self.assertIsNone(blocked)

        expired = (now - timedelta(hours=5.0)).isoformat()
        allowed = self.engine.generate_slice(
            place=park, weather=snow, last_slice_at=expired, now_utc=now, force=False
        )
        self.assertIsNotNone(allowed)

    def test_proactive_candidate_for_flight_landing(self) -> None:
        icn = PlaceNode(
            place_id="seoul:incheon",
            world_id="modern_apartment",
            name="首尔仁川国际机场 (ICN)",
            city="首尔",
            kind="airport",
            lat=37.4602,
            lng=126.4407,
            timezone="Asia/Seoul",
        )
        zrh = PlaceNode(
            place_id="zurich:airport",
            world_id="modern_apartment",
            name="苏黎世国际机场 (ZRH)",
            city="苏黎世",
            kind="airport",
            lat=47.4647,
            lng=8.5492,
            timezone="Europe/Zurich",
        )
        weather = WeatherInfo(code="cloudy", condition="微风多云", temperature_c=9.0, solar_phase="night")
        cand = self.engine.build_proactive_candidate(
            role_id="companion",
            event_type="flight_landed",
            place=icn,
            weather=weather,
            origin_place=zrh,
            duration_label="11 小时 15 分",
        )
        self.assertIsNotNone(cand)
        self.assertEqual(cand.source_owner, "map.journey")
        self.assertEqual(cand.thought_origin, "map_journey_event")
        self.assertEqual(cand.event_type, "flight_landed")
        self.assertGreaterEqual(cand.resonance_score, 0.8)


class TestWeatherService(unittest.TestCase):
    def test_solar_phases_and_timezone_diff(self) -> None:
        self.assertEqual(compute_solar_phase(2.0), "night")
        self.assertEqual(compute_solar_phase(6.5), "dawn")
        self.assertEqual(compute_solar_phase(10.0), "morning")
        self.assertEqual(compute_solar_phase(14.0), "afternoon")
        self.assertEqual(compute_solar_phase(17.2), "dusk")
        self.assertEqual(compute_solar_phase(22.0), "night")

        winter = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        diff = compute_timezone_diff_hours("Europe/Zurich", "Asia/Shanghai", winter)
        self.assertEqual(diff, -7.0)
        info = get_local_time_info("Europe/Zurich", winter)
        self.assertEqual(info["local_hour"], 13)
        self.assertIn("13:00", info["local_time_label"])

    def test_offline_weather_fallback_is_deterministic(self) -> None:
        svc = WeatherService(offline_only=True)
        winter = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
        w1 = svc.get_weather_sync(lat=47.3769, lng=8.5417, tz_name="Europe/Zurich", city="苏黎世", now_utc=winter)
        w2 = svc.get_weather_sync(lat=47.3769, lng=8.5417, tz_name="Europe/Zurich", city="苏黎世", now_utc=winter)
        self.assertEqual(w1.code, w2.code)
        self.assertEqual(w1.temperature_c, w2.temperature_c)
        self.assertEqual(w1.source, "fallback")


if __name__ == "__main__":
    unittest.main()
