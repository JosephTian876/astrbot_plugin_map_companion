"""Comprehensive v2.7.0 Branch 2 backend tests:
- #6 Schedule Authority, Same-City Hard Guardrail, Duplicate Arrival Lock, Host Presence Notify & Chat Context
- #9 Real Street / Transit / Airport-to-Airport Intermodal Navigation + SQLite route_cache + Context-Aware Modes
- #11-BE Bulletproof Photo Pin Artifact Copy & Backfill
- #12 In-Transit Scene Photos + 2-Tier Multimodal Vision Self-Review Gate
- #13 Multi-Place Indoor Floorplans (11 Archetypes) + Character Self-Design
- #17-MapBE Owner-Private User Travel Trail, Flight Arc & Trip Plan Ingest
"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.scene_art_bridge import (
    SceneArtBridge,
    _extract_scene_signature_parts,
    _scene_cache_key,
)
from bridges.web_server import MapWebServer
from core.art_review_gate import ArtVisionReviewGate, downscale_image_for_review
from core.indoor_archetypes import (
    ARCHETYPE_NAMES,
    VENUE_FURNITURE_TYPES,
    infer_indoor_archetype,
    synthesize_archetype_indoor_space,
)
from core.living_routine import (
    LivingRoutineEngine,
    RoutineIntent,
    classify_routine_intent,
    resolve_routine_target,
    synthesize_autonomous_daily_itinerary,
)
from core.map_service import MapCompanionService
from core.presence_fsm import build_distance_arc, build_scene_snapshot
from core.routing_engine import RoutingEngine, find_nearest_airport, load_major_airports
from core.storage import MapStorage
from core.world_generator import _rooms_have_overlap_or_out_of_bounds
from core.world_models import PlaceNode, PresenceState, SceneSnapshot, TransitEdge, WeatherInfo, World


def _make_png(rgb: tuple[int, int, int] = (80, 140, 210), size: tuple[int, int] = (96, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


def _build_two_city_places() -> list[PlaceNode]:
    """Zurich + Osaka real-world places (100% neutral cities, 0 personal lore)."""
    return [
        PlaceNode(
            place_id="zrh:home",
            world_id="w_dual",
            name="苏黎世老城公寓 (Zurich Old Town Apt)",
            kind="home",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.3769,
            lng=8.5417,
            indoor_or_outdoor="indoor",
            tags=["home", "apartment"],
        ),
        PlaceNode(
            place_id="zrh:cafe",
            world_id="w_dual",
            name="利马特河畔咖啡馆 (Limmat Cafe)",
            kind="cafe",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.3718,
            lng=8.5432,
            indoor_or_outdoor="indoor",
            tags=["cafe", "coffee"],
        ),
        PlaceNode(
            place_id="zrh:hall",
            world_id="w_dual",
            name="苏黎世交响音乐厅 (Tonhalle)",
            kind="concert_hall",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.3663,
            lng=8.5378,
            indoor_or_outdoor="indoor",
            tags=["music", "concert"],
        ),
        PlaceNode(
            place_id="osa:cafe",
            world_id="w_dual",
            name="中之岛河畔咖啡馆 (Nakanoshima Cafe)",
            kind="cafe",
            city="大阪",
            timezone="Asia/Tokyo",
            lat=34.6937,
            lng=135.5023,
            indoor_or_outdoor="indoor",
            tags=["cafe", "coffee"],
        ),
        PlaceNode(
            place_id="osa:park",
            world_id="w_dual",
            name="大阪城梅林公园",
            kind="park",
            city="大阪",
            timezone="Asia/Tokyo",
            lat=34.6873,
            lng=135.5262,
            indoor_or_outdoor="outdoor",
            tags=["park", "walk"],
        ),
    ]


class TestV270ScheduleRoutineAndNavigation(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config={
                "enable_online_routing": False,
                "enable_art_vision_review": True,
                "art_vision_review_max_retries": 1,
            },
            offline_weather_only=True,
        )
        self.svc.living_routine.check_interval_seconds = 0.0

    def tearDown(self) -> None:
        try:
            self.svc.storage.close()
        except Exception:
            pass
        self._tmp.cleanup()

    # ------------------------------ #6 Living Routine & Same-City Guardrail
    def test_routine_place_id_bilingual_match_and_same_city_guardrail(self) -> None:
        places = _build_two_city_places()
        zrh_home = places[0]
        zrh_cafe = places[1]

        def _intent(text: str, category: str = "outing", prefer_outdoor: bool = False) -> RoutineIntent:
            return RoutineIntent(
                category=category,
                label=text[:12],
                schedule_text=text,
                fingerprint=f"{category}:{text}",
                prefer_outdoor=prefer_outdoor,
            )

        # 1) Exact place_id match overrides even cross-city
        t_id_hit = resolve_routine_target(
            _intent("前往 osa:cafe 喝咖啡"),
            places=places,
            indoor_spaces=[],
            current_place=zrh_home,
        )
        self.assertIsNotNone(t_id_hit)
        self.assertEqual(t_id_hit.place.place_id, "osa:cafe")

        # 2) Bilingual parenthetical strip match ("利马特河畔咖啡馆" matches "利马特河畔咖啡馆 (Limmat Cafe)")
        t_bilingual = resolve_routine_target(
            _intent("去利马特河畔咖啡馆喝杯拿铁"),
            places=places,
            indoor_spaces=[],
            current_place=zrh_home,
        )
        self.assertIsNotNone(t_bilingual)
        self.assertEqual(t_bilingual.place.place_id, "zrh:cafe")

        # 3) Strict same-city guardrail: when already at Zurich cafe and schedule says generic "咖啡馆",
        # MUST NOT cross-city fly to Osaka cafe and MUST NOT suffer +5 anti-stay penalty!
        # Returning None (stay put) or current Zurich cafe both prove zero bogus cross-city jump!
        t_stay = resolve_routine_target(
            _intent("在咖啡馆安静看书"),
            places=places,
            indoor_spaces=[],
            current_place=zrh_cafe,
        )
        self.assertTrue(t_stay is None or t_stay.place.place_id == "zrh:cafe")

        # 4) From Zurich home with generic "公园散步" (only Osaka has a park!), MUST NOT auto-fly to Osaka!
        t_no_fly = resolve_routine_target(
            _intent("出门散步逛公园", prefer_outdoor=True),
            places=places,
            indoor_spaces=[],
            current_place=zrh_home,
        )
        self.assertIsNotNone(t_no_fly)
        self.assertEqual(t_no_fly.place.city, "苏黎世")

        # 5) Explicit city name in schedule allows cross-city target
        t_explicit_city = resolve_routine_target(
            _intent("飞往大阪去大阪城梅林公园", prefer_outdoor=True),
            places=places,
            indoor_spaces=[],
            current_place=zrh_home,
        )
        self.assertIsNotNone(t_explicit_city)
        self.assertEqual(t_explicit_city.place.place_id, "osa:park")

        # 6) Autonomous daily itinerary stays strictly within same city / <=35km
        legs = synthesize_autonomous_daily_itinerary(
            world_id="w_dual",
            role_id="r_test",
            places=places,
            indoor_spaces=[],
            current_place=zrh_home,
            local_hour=9,
            max_stops=4,
        )
        self.assertTrue(legs)
        for leg in legs:
            self.assertNotIn(leg["place_id"], {"osa:cafe", "osa:park"})

    async def test_sync_living_routine_gated_by_active_arrived_companion_schedule(self) -> None:
        rid, world, presence, cur_place = self.svc.resolve_active_context()
        # Insert an active arrived companion_schedule leg owning current slot
        now_iso = datetime.now(timezone.utc).isoformat()
        self.svc.storage.upsert_itinerary_leg(
            {
                "leg_id": "leg_active_1",
                "world_id": world.world_id,
                "role_id": rid,
                "place_id": cur_place.place_id,
                "place_name": cur_place.name,
                "title": "排练中",
                "source": "companion_schedule",
                "status": "arrived",
                "dwell_minutes": 90,
                "planned_depart_at": now_iso,
                "planned_arrive_at": now_iso,
                "updated_at": now_iso,
            }
        )
        res = await self.svc.sync_living_routine(
            role_id=rid,
            force=True,
            snapshot_override={"is_sleeping": False, "active_schedule": "去公园散步"},
        )
        self.assertFalse(res.get("moved"))
        self.assertEqual(res.get("reason"), "active_schedule_leg_owns_slot")

    async def test_concurrent_arrival_lock_prevents_duplicate_logs_and_notifies_host(self) -> None:
        rid, world, _, cur_place = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        dest = next(p for p in places if p.place_id != cur_place.place_id)

        notified: list[dict[str, Any]] = []
        self.svc.attach_hooks(presence_notify_fn=lambda **payload: notified.append(dict(payload)))

        await self.svc.start_travel({"to_place_id": dest.place_id, "role_id": rid, "reason": "出发散步"})
        await asyncio.sleep(0.05)
        # Host notify fired on departure with transit metadata
        self.assertTrue(any(n.get("to_place_name") and n.get("transit_mode") for n in notified), f"notified={notified}")
        dep_note = next(n for n in notified if n.get("transit_mode"))
        self.assertIn("eta_minutes", dep_note)

        # Force transit past ETA and race arrive_travel() + tick() concurrently
        p_state = self.svc.storage.get_presence(rid)
        assert p_state is not None and p_state.transit
        p_state.transit["eta_at"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        self.svc.storage.upsert_presence(p_state)

        before_logs = len(self.svc.storage.list_journey_logs(world.world_id, place_id=dest.place_id, limit=50))
        before_visits = self.svc.storage.get_place(world.world_id, dest.place_id).visit_count

        await asyncio.gather(
            self.svc.arrive_travel({"role_id": rid}),
            self.svc.tick(),
            self.svc.arrive_travel({"role_id": rid}),
        )
        await asyncio.sleep(0.05)

        after_logs = len(self.svc.storage.list_journey_logs(world.world_id, place_id=dest.place_id, limit=50))
        after_visits = self.svc.storage.get_place(world.world_id, dest.place_id).visit_count
        self.assertEqual(after_logs - before_logs, 1, "Duplicate journey_logs created during concurrent arrival!")
        self.assertEqual(after_visits - before_visits, 1, "visit_count double-incremented during concurrent arrival!")
        self.assertTrue(
            any(n.get("action") in ("travel_arrived", "itinerary_arrived") and n.get("place_id") == dest.place_id for n in notified),
            f"Expected arrival host notify, got {notified}",
        )

    async def test_bogus_cross_city_cafe_flight_edge_not_persisted_and_sanitized(self) -> None:
        rid, world, _, _ = self.svc.resolve_active_context()
        # Switch world to real mode & seed Zurich cafe + Osaka cafe
        from dataclasses import replace as dc_replace

        world = dc_replace(world, mode="real")
        self.svc.storage.upsert_world(world)
        zrh_cafe = PlaceNode(
            place_id="zrh:cafe_test",
            world_id=world.world_id,
            name="苏黎世河畔咖啡馆",
            kind="cafe",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.3718,
            lng=8.5432,
            indoor_or_outdoor="indoor",
        )
        osa_cafe = PlaceNode(
            place_id="osa:cafe_test",
            world_id=world.world_id,
            name="大阪中之岛咖啡馆",
            kind="cafe",
            city="大阪",
            timezone="Asia/Tokyo",
            lat=34.6937,
            lng=135.5023,
            indoor_or_outdoor="indoor",
        )
        self.svc.storage.upsert_place(zrh_cafe)
        self.svc.storage.upsert_place(osa_cafe)

        # Seed a legacy bogus synthesized flight edge directly into DB and verify sanitizer deletes it
        bogus = TransitEdge(
            edge_id="edge:zrh:cafe_test->osa:cafe_test:flight",
            world_id=world.world_id,
            from_place_id=zrh_cafe.place_id,
            to_place_id=osa_cafe.place_id,
            mode="flight",
            label="直飞",
            duration_min=660,
            distance_km=9200.0,
        )
        self.svc.storage.upsert_edge(bogus)
        removed = self.svc._sanitize_bogus_flight_edges()
        self.assertGreaterEqual(removed, 1)
        self.assertIsNone(self.svc.storage.find_edge(world.world_id, zrh_cafe.place_id, osa_cafe.place_id))

        # Now start_travel between the two non-airport cafes: MUST NOT persist bogus edge!
        p = self.svc.storage.get_presence(rid)
        assert p is not None
        p.place_id = zrh_cafe.place_id
        p.state = "staying"
        p.transit = None
        self.svc.storage.upsert_presence(p)

        res = await self.svc.start_travel({"to_place_id": osa_cafe.place_id, "role_id": rid})
        self.assertTrue(res["presence"]["transit"])
        self.assertIsNone(self.svc.storage.find_edge(world.world_id, zrh_cafe.place_id, osa_cafe.place_id))

    def test_presence_fsm_mid_flight_city_and_companion_bridge_prompt_context(self) -> None:
        places = _build_two_city_places()
        zrh_cafe, osa_cafe = places[1], places[3]
        world = World(
            world_id="w_dual",
            role_id="r_test",
            role_name="星野",
            name="跨城测试世界",
            mode="real",
        )
        now_dt = datetime.now(timezone.utc)
        transit = {
            "mode": "flight",
            "mode_label": "航班",
            "from_place_id": zrh_cafe.place_id,
            "from_place_name": zrh_cafe.name,
            "to_place_id": osa_cafe.place_id,
            "to_place_name": osa_cafe.name,
            "from_city": "苏黎世",
            "to_city": "大阪",
            "started_at": (now_dt - timedelta(minutes=314)).isoformat(timespec="seconds"),
            "eta_at": (now_dt + timedelta(minutes=340)).isoformat(timespec="seconds"),
            "duration_min": 654.0,
            "progress": 0.48,
            "progress_pct": 48,
            "eta_minutes": 340,
            "transit_phase": "cruise",
            "phase_label": "巡航中",
            "current_lat": 56.0,
            "current_lng": 68.0,
        }
        presence = PresenceState(
            role_id="r_test",
            world_id="w_dual",
            current_place_id=zrh_cafe.place_id,
            state="commuting",
            transit=transit,
        )
        arc = build_distance_arc(
            user_city="上海",
            user_lat=31.23,
            user_lng=121.47,
            user_timezone="Asia/Shanghai",
            target_place=zrh_cafe,
            current_lat=56.0,
            current_lng=68.0,
            transit=transit,
        )
        self.assertIsNotNone(arc)
        self.assertIn("大阪", arc["target_city"])
        self.assertNotEqual(arc["target_city"], "苏黎世")

        snap = build_scene_snapshot(
            world=world,
            presence=presence,
            place=zrh_cafe,
            weather=WeatherInfo(code="clear", condition="晴朗", temperature_c=14.0),
            logs=[],
            messages=[],
            indoor_space=None,
        ).to_dict()
        self.assertIn("大阪", snap["city"])

        # CompanionBridge prompt_context carries transit, room, and concise scenery (<=36c) end-to-end
        rid, real_w, real_p, real_place = self.svc.resolve_active_context()
        real_p.state = "commuting"
        real_p.transit = dict(transit)
        real_p.status_line = "舷窗外翻涌着绵密云海与高空金色阳光，远处雪峰若隐若现一直延伸到地平线尽头"
        self.svc.storage.upsert_presence(real_p)
        cb = CompanionBridge(service=self.svc)
        live = cb.get_live_location({"role_id": rid})
        self.assertIsNotNone(live)
        pctx = live["prompt_context"]
        self.assertIn("transit", pctx)
        self.assertEqual(pctx["transit"]["mode"], "flight")
        self.assertEqual(pctx["transit"]["phase_label"], "巡航中")
        self.assertGreaterEqual(pctx["transit"]["eta_minutes"], 335)
        self.assertLessEqual(pctx["transit"]["eta_minutes"], 345)
        if pctx.get("scenery"):
            self.assertLessEqual(len(pctx["scenery"]), 36)

    async def test_update_settings_resets_shared_http_clients_and_non_blocking_weather(self) -> None:
        import core.proxy_config as pc_mod

        reset_mock = AsyncMock()
        weather_called = False

        async def _slow_weather(**kwargs: Any) -> dict[str, Any]:
            nonlocal weather_called
            weather_called = True
            await asyncio.sleep(0.5)
            return {"condition": "晴朗", "temperature_c": 20}

        with (
            patch.object(pc_mod, "reset_shared_http_clients", reset_mock, create=True),
            patch.object(self.svc.weather_service, "get_weather", side_effect=_slow_weather),
            patch.object(self.svc.geo_gateway, "get_engine_status", return_value={"resolved_tier": "tier1_maplibre"}),
        ):
            t0 = time.perf_counter()
            res = await self.svc.update_settings({"proxy_url": "http://127.0.0.1:7897"})
            elapsed = time.perf_counter() - t0
            self.assertEqual(res["config"].get("proxy_url"), "http://127.0.0.1:7897")
            reset_mock.assert_awaited_once()
            self.assertLess(elapsed, 0.35, "update_settings blocked on slow live weather HTTP!")

    # ------------------------------ #9 Real Routing, Intermodal Airports, Cache & Modes
    async def test_intermodal_airport_routing_context_modes_and_sqlite_cache(self) -> None:
        airports = load_major_airports(ROOT / "assets")
        self.assertGreaterEqual(len(airports), 120)

        places = _build_two_city_places()
        zrh_cafe, osa_cafe = places[1], places[3]

        # 1) Nearest airport resolution (global table fallback + world airport priority <=120km)
        zrh_ap = find_nearest_airport(zrh_cafe.lat, zrh_cafe.lng, world_places=places, assets_dir=ROOT / "assets")
        osa_ap = find_nearest_airport(osa_cafe.lat, osa_cafe.lng, world_places=places, assets_dir=ROOT / "assets")
        self.assertIsNotNone(zrh_ap)
        self.assertIsNotNone(osa_ap)
        self.assertEqual(zrh_ap["iata"], "ZRH")
        self.assertIn(osa_ap["iata"], {"ITM", "KIX"})

        # World airport inside 120km takes priority over static table
        custom_ap = PlaceNode(
            place_id="zrh:custom_ap",
            world_id="w_dual",
            name="阿尔卑斯通用航空港",
            kind="airport",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.45,
            lng=8.55,
            indoor_or_outdoor="indoor",
        )
        picked_world = find_nearest_airport(
            zrh_cafe.lat, zrh_cafe.lng, world_places=[*places, custom_ap], assets_dir=ROOT / "assets"
        )
        self.assertEqual(picked_world["name_zh"], "阿尔卑斯通用航空港")

        # 2) Multi-leg intermodal composition (Origin -> ground -> ZRH -> flight -> ITM/KIX -> ground -> Destination)
        storage = self.svc.storage
        router = RoutingEngine(
            enable_online_routing=True,
            storage=storage,
            assets_dir=ROOT / "assets",
        )
        fake_osrm = json.dumps(
            {
                "code": "Ok",
                "routes": [
                    {
                        "distance": 12400.0,
                        "duration": 1080.0,
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [
                                [8.5432, 47.3718],
                                [8.5460, 47.4100],
                                [8.5492, 47.4647],
                            ],
                        },
                    }
                ],
            }
        ).encode("utf-8")

        http_calls: list[str] = []

        async def _mock_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            http_calls.append(url)
            if "openstreetmap.de" in url or "project-osrm.org" in url:
                return 200, fake_osrm, "application/json"
            raise RuntimeError("unexpected url")

        with patch("core.routing_engine.http_get_bytes", side_effect=_mock_http_get):
            base_plan = router.plan_route(
                zrh_cafe,
                osa_cafe,
                world_mode="real",
                world_places=places,
            )
            plan = await router.enhance_route_async(base_plan, zrh_cafe, osa_cafe)
            self.assertEqual(plan.mode, "flight")
            self.assertEqual(len(plan.legs), 3)
            self.assertEqual(plan.legs[1].phase_kind, "flight")
            self.assertEqual(plan.legs[0].to_iata, "ZRH")
            self.assertIn(plan.legs[2].from_iata, {"ITM", "KIX"})
            self.assertIn(plan.legs[0].phase_kind, {"ground", "rail"})
            self.assertIn(plan.legs[2].phase_kind, {"ground", "rail"})
            self.assertGreaterEqual(len(plan.waypoints), 10)
            self.assertEqual(len(plan.cumulative_ratios), len(plan.waypoints))
            self.assertAlmostEqual(plan.cumulative_ratios[0], 0.0, places=4)
            self.assertAlmostEqual(plan.cumulative_ratios[-1], 1.0, places=4)
            self.assertTrue(any("routing.openstreetmap.de/routed-" in u for u in http_calls))

            # Repeat short route inside Zurich -> 1st call fetches FOSSGIS, 2nd call hits SQLite route_cache (0 HTTP!)
            http_calls.clear()
            zrh_home = places[0]
            b1 = router.plan_route(zrh_home, zrh_cafe, world_mode="real", requested_mode="walk")
            p1 = await router.enhance_route_async(b1, zrh_home, zrh_cafe)
            self.assertEqual(len(http_calls), 1)
            self.assertIn("routed-foot", http_calls[0])
            self.assertEqual(p1.source, "osm_fossgis")

            b2 = router.plan_route(zrh_home, zrh_cafe, world_mode="real", requested_mode="walk")
            p2 = await router.enhance_route_async(b2, zrh_home, zrh_cafe)
            self.assertEqual(len(http_calls), 1, "Second identical route must hit SQLite route_cache!")
            self.assertEqual(p2.waypoints, p1.waypoints)

        # 3) Fallback from FOSSGIS -> router.project-osrm.org + China AMap v3 transit/integrated
        fallback_calls: list[str] = []

        async def _mock_fallback(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            fallback_calls.append(url)
            if "openstreetmap.de" in url:
                raise RuntimeError("fossgis down")
            if "project-osrm.org" in url:
                return 200, fake_osrm, "application/json"
            if "restapi.amap.com/v3/direction/transit/integrated" in url:
                body = json.dumps(
                    {
                        "status": "1",
                        "route": {
                            "distance": "6200",
                            "transits": [
                                {
                                    "duration": "1500",
                                    "segments": [
                                        {
                                            "walking": {"steps": [{"polyline": "121.4737,31.2304;121.4780,31.2320"}]},
                                            "bus": {"buslines": [{"polyline": "121.4780,31.2320;121.4950,31.2400"}]},
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ).encode("utf-8")
                return 200, body, "application/json"
            raise RuntimeError(f"unexpected {url}")

        router_cn = RoutingEngine(
            enable_online_routing=True,
            amap_key="test_amap_key",
            storage=storage,
            assets_dir=ROOT / "assets",
        )
        sh_a = PlaceNode(
            place_id="sh:a", world_id="w_cn", name="外滩", kind="park",
            city="上海", timezone="Asia/Shanghai", lat=31.2304, lng=121.4737,
        )
        sh_b = PlaceNode(
            place_id="sh:b", world_id="w_cn", name="陆家嘴书店", kind="bookstore",
            city="上海", timezone="Asia/Shanghai", lat=31.2400, lng=121.4990,
        )
        with patch("core.routing_engine.http_get_bytes", side_effect=_mock_fallback):
            fb_base = router_cn.plan_route(zrh_home, places[2], world_mode="real", requested_mode="car")
            fb = await router_cn.enhance_route_async(fb_base, zrh_home, places[2])
            self.assertEqual(fb.source, "osrm")
            self.assertTrue(any("project-osrm.org" in u for u in fallback_calls))

            cn_base = router_cn.plan_route(sh_a, sh_b, world_mode="real", requested_mode="subway")
            cn_plan = await router_cn.enhance_route_async(cn_base, sh_a, sh_b)
            self.assertEqual(cn_plan.source, "amap_transit")
            self.assertGreaterEqual(len(cn_plan.waypoints), 3)

        # 4) Context-aware 0-token transport selection
        self.assertEqual(
            router.infer_mode(1.2, "real", weather={"code": "clear", "temperature_c": 18}, local_hour=14),
            "walk",
        )
        self.assertIn(
            router.infer_mode(1.2, "real", weather={"code": "heavy_snow", "temperature_c": -7}, local_hour=14),
            {"tram", "subway", "taxi"},
        )
        self.assertIn(
            router.infer_mode(6.0, "real", weather={"code": "clear", "temperature_c": 12}, local_hour=1),
            {"taxi", "car"},
        )
        self.assertEqual(
            router.infer_mode(10.0, "real", weather={"code": "clear", "temperature_c": 18}, local_hour=14, budget_tier="luxury"),
            "car",
        )

        # 5) Tile cache in-memory running byte tracker avoids full-table SUM scan
        storage.put_cached_tile(
            cache_key="k1", source_key="osm", z=1, x=0, y=0, content_type="image/png", payload=b"a" * 1024
        )
        storage.put_cached_tile(
            cache_key="k2", source_key="osm", z=1, x=0, y=1, content_type="image/png", payload=b"b" * 2048
        )
        self.assertEqual(storage._tile_cache_bytes, 3072)

    # ------------------------------ #11-BE Bulletproof Photo Pin Copy & Backfill
    async def test_photo_pin_artifact_copy_and_idempotent_backfill(self) -> None:
        from core.world_models import PhotoPin

        rid, world, _, cur_place = self.svc.resolve_active_context()
        art_bridge = SceneArtBridge(self.svc)
        cb = CompanionBridge(service=self.svc, scene_art_bridge=art_bridge)

        # Build a mock private_companion native_image.sqlite3 + artifact file
        pc_dir = self.data_dir / "mock_private_companion"
        art_dir = pc_dir / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        img_bytes = _make_png((210, 120, 90), (80, 60))
        img_file = art_dir / "imgart_live01.png"
        img_file.write_bytes(img_bytes)

        db_path = pc_dir / "native_image.sqlite3"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE artifacts (artifact_id TEXT PRIMARY KEY, file_path TEXT, mime_type TEXT)"
        )
        conn.execute(
            "INSERT INTO artifacts VALUES (?, ?, ?)",
            ("imgart_live01", str(img_file), "image/png"),
        )
        conn.commit()
        conn.close()

        cb._host_api = types.SimpleNamespace(controller=types.SimpleNamespace(data_root=pc_dir))

        # 1) Live on_photo_generated resolves /artifacts/imgart_live01 into local ./api/photos/image/ph_...
        pin = cb.on_photo_generated(
            {
                "role_id": rid,
                "place_id": cur_place.place_id,
                "caption": "午后晴空快照",
                "thumb_ref": "/artifacts/imgart_live01",
                "artifact_id": "imgart_live01",
            }
        )
        self.assertIsNotNone(pin)
        self.assertTrue(pin.get("pinned"))
        self.assertTrue(str(pin.get("thumb_ref") or "").startswith("./api/photos/image/ph_"))
        local_id = str(pin["thumb_ref"]).rsplit("/", 1)[-1].split("?", 1)[0]
        self.assertTrue(
            (self.svc.data_dir / "photo_pins" / f"{local_id}.png").is_file()
            or (self.svc.data_dir / "photo_pins" / f"{local_id}.jpg").is_file()
            or (self.svc.data_dir / "photo_pins" / f"{local_id}.webp").is_file()
        )

        # 2) Legacy DB rows with /artifacts/imgart_... (1 resolvable + 1 unresolvable)
        self.svc.storage.add_photo_pin(
            PhotoPin(
                pin_id="pin_legacy_ok",
                world_id=world.world_id,
                role_id=rid,
                place_id=cur_place.place_id,
                caption="旧同步照",
                thumb_ref="/artifacts/imgart_live01",
                artifact_id="imgart_live01",
            )
        )
        self.svc.storage.add_photo_pin(
            PhotoPin(
                pin_id="pin_legacy_broken",
                world_id=world.world_id,
                role_id=rid,
                place_id=cur_place.place_id,
                caption="丢失旧照",
                thumb_ref="/artifacts/imgart_missing999",
                artifact_id="imgart_missing999",
            )
        )

        stats = cb._backfill_foreign_photo_pins()
        self.assertEqual(stats["repaired"], 1)
        self.assertEqual(stats["marked_unresolvable"], 1)

        # Idempotent 2nd run does 0 work
        stats2 = cb._backfill_foreign_photo_pins()
        self.assertEqual(stats2["repaired"], 0)
        self.assertEqual(stats2["marked_unresolvable"], 0)

        # Public filtered pins contain ZERO /artifacts/* or unresolvable refs
        visible = self.svc._filter_real_photo_pins(
            self.svc.storage.list_photo_pins(world.world_id, include_private=True, limit=100)
        )
        for p in visible:
            self.assertFalse(str(p.thumb_ref or "").startswith("/artifacts/"))
            self.assertFalse(str(p.artifact_id or "").startswith("unresolvable:"))
        self.assertTrue(any(p.pin_id == "pin_legacy_ok" and p.thumb_ref.startswith("./api/photos/image/ph_") for p in visible))
        self.assertFalse(any(p.pin_id == "pin_legacy_broken" for p in visible))

    async def test_photo_pin_pcnimg1_file_marker_and_unresolvable_self_heal(self) -> None:
        import hashlib
        from core.world_models import PhotoPin

        rid, world, _, cur_place = self.svc.resolve_active_context()
        art_bridge = SceneArtBridge(self.svc)
        cb = CompanionBridge(service=self.svc, scene_art_bridge=art_bridge)

        # Build a mock native_image.sqlite3 using content-addressed PCNIMG1 file markers
        pc_dir = self.data_dir / "mock_pc_pcnimg1"
        img_bytes = _make_png((95, 165, 220), (64, 48))
        digest = hashlib.sha256(img_bytes).hexdigest()
        rel = f"{digest[:2]}/{digest}.png"
        blob_file = pc_dir / "media" / "images" / digest[:2] / f"{digest}.png"
        blob_file.parent.mkdir(parents=True, exist_ok=True)
        blob_file.write_bytes(img_bytes)

        db_path = pc_dir / "native_image.sqlite3"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE artifacts (id TEXT PRIMARY KEY, data BLOB NOT NULL)")
        conn.execute(
            "INSERT INTO artifacts VALUES (?, ?)",
            ("imgart_pcnimg01", b"\x00PCNIMG1/" + rel.encode("ascii")),
        )
        conn.execute(
            "INSERT INTO artifacts VALUES (?, ?)",
            ("imgart_badpath", b"\x00PCNIMG1/../../escape.png"),
        )
        conn.commit()
        conn.close()

        cb._host_api = types.SimpleNamespace(controller=types.SimpleNamespace(data_root=pc_dir))

        # 1) Path-traversal marker is strictly rejected
        self.assertIsNone(cb._resolve_foreign_artifact_bytes(artifact_id="imgart_badpath"))

        # 2) Previously marked unresolvable:imgart_* pin self-heals cleanly via PCNIMG1 marker
        self.svc.storage.add_photo_pin(
            PhotoPin(
                pin_id="pin_self_heal_01",
                world_id=world.world_id,
                role_id=rid,
                place_id=cur_place.place_id,
                caption="外置介质回填照",
                thumb_ref="",
                artifact_id="unresolvable:imgart_pcnimg01",
            )
        )
        stats = cb._backfill_foreign_photo_pins()
        self.assertEqual(stats["repaired"], 1)
        self.assertEqual(stats["marked_unresolvable"], 0)

        # Idempotent 2nd run does 0 work
        stats2 = cb._backfill_foreign_photo_pins()
        self.assertEqual(stats2["repaired"], 0)
        self.assertEqual(stats2["marked_unresolvable"], 0)

        pins_after = {
            p.pin_id: p
            for p in self.svc.storage.list_photo_pins(world.world_id, include_private=True, limit=100)
        }
        healed = pins_after["pin_self_heal_01"]
        self.assertTrue(healed.thumb_ref.startswith("./api/photos/image/ph_"))
        self.assertTrue(healed.artifact_id.startswith("local:ph_"))
        local_id = healed.thumb_ref.rsplit("/", 1)[-1].split("?", 1)[0]
        saved_file = self.svc.data_dir / "photo_pins" / f"{local_id}.png"
        self.assertTrue(saved_file.is_file())
        self.assertEqual(saved_file.read_bytes(), img_bytes)

    # ------------------------------ #12 In-Transit Scene Art + 2-Tier Vision Review Gate
    async def test_in_transit_scene_prompt_cache_and_vision_review_gate(self) -> None:
        art_bridge = SceneArtBridge(self.svc)
        stay_snap = {
            "world_id": "w_dual",
            "place_id": "zrh:cafe",
            "place_name": "利马特河畔咖啡馆",
            "city": "苏黎世",
            "status": "staying",
            "solar_phase": "afternoon",
            "weather": {"code": "clear", "condition": "晴朗", "temperature_c": 18},
            "indoor_or_outdoor": "indoor",
            "mood": "calm",
            "activity": "喝咖啡看书",
        }
        fly_snap = {
            **stay_snap,
            "status": "commuting",
            "transit": {
                "mode": "flight",
                "mode_label": "航班",
                "from_place_id": "zrh:cafe",
                "from_place_name": "利马特河畔咖啡馆",
                "to_place_id": "osa:cafe",
                "to_place_name": "中之岛河畔咖啡馆",
                "to_city": "大阪",
                "transit_phase": "cruise",
                "phase_label": "巡航中",
                "progress": 0.5,
                "eta_minutes": 290,
            },
        }

        # 1) Cache keys strictly separate staying vs commuting
        parts_stay = _extract_scene_signature_parts(stay_snap)
        parts_fly = _extract_scene_signature_parts(fly_snap)
        k_stay = _scene_cache_key(
            "r_test", "zrh:cafe", parts_stay["solar_phase"], parts_stay["weather_code"],
            transit_bucket=parts_stay["transit_bucket"],
        )
        k_fly = _scene_cache_key(
            "r_test", "zrh:cafe", parts_fly["solar_phase"], parts_fly["weather_code"],
            transit_bucket=parts_fly["transit_bucket"],
        )
        self.assertNotEqual(k_stay, k_fly)
        self.assertTrue(parts_fly["transit_bucket"].startswith("transit:flight:cruise:"))

        # 2) In-transit prompt explicitly depicts airplane cabin window & forbids departure cafe interior
        fly_snap_obj = SceneSnapshot.from_dict(fly_snap)
        prompt_fly = art_bridge._compose_scene_prompt(fly_snap_obj)
        neg_fly = "departure cafe, apartment interior"
        self.assertIn("airplane", prompt_fly.lower())
        self.assertIn("cloud", prompt_fly.lower())
        self.assertTrue("never" in prompt_fly.lower() or "no departure" in prompt_fly.lower() or "forbid" in prompt_fly.lower() or "do not" in prompt_fly.lower())

        # 3) Downscale utility caps max side at 768px
        big_png = _make_png((120, 160, 200), (1400, 900))
        small_bytes, small_mime = downscale_image_for_review(big_png, max_side=768)
        self.assertEqual(small_mime, "image/jpeg")
        with Image.open(io.BytesIO(small_bytes)) as im:
            self.assertLessEqual(max(im.size), 768)

        # 4) Tier-1 multimodal decision rejects attempt 1 with prompt_patch -> retries 1x -> passes!
        call_count = 0

        class _FakeDecision:
            async def classify_questions(
                self, state: dict[str, Any], questions: dict[str, Any], *, images: list[dict[str, Any]] | None = None
            ) -> dict[str, Any]:
                nonlocal call_count
                call_count += 1
                assert images and images[0].get("data")
                if call_count == 1:
                    return {
                        "art_review": {
                            "choice": "reject_mismatch",
                            "confidence": 0.92,
                            "issues": ["depicted cafe table instead of airplane cabin window"],
                            "prompt_patch": "clear airplane cabin interior beside oval window above white clouds",
                        }
                    }
                return {"art_review": {"choice": "pass", "confidence": 0.95, "issues": [], "prompt_patch": ""}}

        fake_ctx = types.SimpleNamespace(decision=_FakeDecision())
        gate = ArtVisionReviewGate(
            config_getter=lambda: {"enable_art_vision_review": True, "art_vision_review_max_retries": 1},
            astrbot_context_getter=lambda: fake_ctx,
        )

        regen_prompts: list[str] = []

        async def _fake_regen(refined_prompt: str) -> tuple[bytes, str]:
            regen_prompts.append(refined_prompt)
            return (_make_png((110, 150, 210)), "mock_gen_retry")

        init_bytes = _make_png((90, 130, 190))
        img_b, backend, telemetry = await gate.review_and_refine(
            initial_bytes=init_bytes,
            initial_backend="mock_gen",
            base_prompt=prompt_fly,
            target="scene",
            context_meta={
                "is_commuting": True,
                "transit_mode": "flight",
                "transit_phase": "cruise",
                "place_name": "中之岛河畔咖啡馆",
                "to_place_name": "中之岛河畔咖啡馆",
                "weather": "晴朗",
                "solar_phase": "afternoon",
            },
            regenerate_fn=_fake_regen,
        )
        self.assertEqual(len(regen_prompts), 1, "Gate must auto-refine and regenerate exactly 1x on mismatch!")
        self.assertIn("oval window above white clouds", regen_prompts[0])
        self.assertEqual(backend, "mock_gen_retry")
        self.assertTrue(telemetry["retried"])
        self.assertEqual(telemetry["attempts"], 2)
        self.assertTrue(telemetry["final_review"]["passed"])
        self.assertEqual(telemetry["final_review"]["tier"], "tier1_decision")

        # 5) Tier-2 VLM fallback enforces 2D orthographic top-down rubric for floorplan
        vlm_calls = 0

        class _FakeVLM:
            id = "mock_vlm"

            async def text_chat(self, prompt: str, image_urls: list[str] | None = None, **kwargs: Any) -> Any:
                nonlocal vlm_calls
                vlm_calls += 1
                assert image_urls and image_urls[0].startswith("data:image/")
                if vlm_calls == 1:
                    return types.SimpleNamespace(
                        completion_text=json.dumps(
                            {
                                "verdict": "reject_perspective",
                                "issues": ["angled 3D isometric walls instead of flat 90-degree top-down plan"],
                                "prompt_patch": "strict flat 90-degree orthographic overhead architectural blueprint",
                            }
                        )
                    )
                return types.SimpleNamespace(
                    completion_text=json.dumps({"verdict": "pass", "issues": [], "prompt_patch": ""})
                )

        vlm_ctx = types.SimpleNamespace(
            get_provider_by_id=lambda pid: _FakeVLM() if pid == "mock_vlm" else None,
            get_all_providers=lambda: [_FakeVLM()],
        )
        gate_t2 = ArtVisionReviewGate(
            config_getter=lambda: {
                "enable_art_vision_review": True,
                "art_vision_review_max_retries": 1,
                "vision_provider_map_analyze": "mock_vlm",
            },
            astrbot_context_getter=lambda: vlm_ctx,
        )
        fp_prompts: list[str] = []

        async def _fake_fp_regen(p: str) -> tuple[bytes, str]:
            fp_prompts.append(p)
            return (_make_png((235, 228, 214)), "mock_gen_fp")

        _, _, fp_tel = await gate_t2.review_and_refine(
            initial_bytes=_make_png((220, 210, 200)),
            initial_backend="mock_gen",
            base_prompt="2D architectural floorplan",
            target="floorplan",
            context_meta={"space_name": "测试公寓", "room_count": 3, "room_names": ["客厅", "书房", "厨房"]},
            regenerate_fn=_fake_fp_regen,
        )
        self.assertEqual(len(fp_prompts), 1)
        self.assertIn("orthographic overhead architectural blueprint", fp_prompts[0])
        self.assertEqual(fp_tel["final_review"]["tier"], "tier2_vlm")
        self.assertTrue(fp_tel["final_review"]["passed"])

        # 6) Fail-open when no vision model available
        gate_empty = ArtVisionReviewGate(
            config_getter=lambda: {"enable_art_vision_review": True},
            astrbot_context_getter=lambda: None,
        )
        _, _, open_tel = await gate_empty.review_and_refine(
            initial_bytes=_make_png((200, 200, 200)),
            initial_backend="mock_gen",
            base_prompt="quiet sunlit room",
            target="scene",
            context_meta={"place_name": "客厅"},
            regenerate_fn=_fake_fp_regen,
        )
        self.assertTrue(open_tel["final_review"]["passed"])
        self.assertEqual(open_tel["final_review"]["tier"], "skipped")
        self.assertFalse(open_tel["retried"])

    # ------------------------------ #13 Multi-Place Indoor Floorplans & Character Self-Design
    async def test_all_11_indoor_archetypes_and_character_floorplan_targeting(self) -> None:
        self.assertEqual(len(ARCHETYPE_NAMES), 11)
        for arch in ARCHETYPE_NAMES:
            place = PlaceNode(
                place_id=f"p:{arch}",
                world_id="w_arch",
                name=f"测试{arch}空间",
                kind=arch,
                city="苏黎世",
                timezone="Europe/Zurich",
                lat=47.37,
                lng=8.54,
                indoor_or_outdoor="indoor",
            )
            t0 = time.perf_counter()
            sp = synthesize_archetype_indoor_space(place, world_id="w_arch", archetype_override=arch)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(dt_ms, 50.0, f"Archetype {arch} synthesis too slow: {dt_ms:.2f}ms")
            self.assertGreaterEqual(len(sp.rooms), 2, f"Archetype {arch} needs >=2 rooms")
            self.assertFalse(
                _rooms_have_overlap_or_out_of_bounds(sp.rooms),
                f"Archetype {arch} has overlapping or out-of-bounds rooms!",
            )
            self.assertEqual(infer_indoor_archetype(place), arch)

        # Venue furniture types appear across synthesized public venues
        cafe_sp = synthesize_archetype_indoor_space(
            PlaceNode(place_id="p:cf", world_id="w_arch", name="街角咖啡馆", kind="cafe", city="苏黎世", timezone="Europe/Zurich", lat=47.37, lng=8.54),
            world_id="w_arch",
        )
        hall_sp = synthesize_archetype_indoor_space(
            PlaceNode(place_id="p:hl", world_id="w_arch", name="交响音乐厅", kind="concert_hall", city="苏黎世", timezone="Europe/Zurich", lat=47.37, lng=8.54),
            world_id="w_arch",
        )
        book_sp = synthesize_archetype_indoor_space(
            PlaceNode(place_id="p:bk", world_id="w_arch", name="旧书店", kind="bookstore", city="苏黎世", timezone="Europe/Zurich", lat=47.37, lng=8.54),
            world_id="w_arch",
        )
        seen_furn = {
            f.get("type")
            for sp in (cafe_sp, hall_sp, book_sp)
            for r in sp.rooms
            for f in (r.furniture or [])
        }
        self.assertTrue(VENUE_FURNITURE_TYPES.issubset(seen_furn), f"Missing venue furniture: {VENUE_FURNITURE_TYPES - seen_furn}")

        # Character self-design defaults to current_place (a cafe), NOT overwriting home apartment!
        rid, world, presence, home_place = self.svc.resolve_active_context(role_id="r_test")
        home_spaces_before = [s for s in self.svc.storage.list_indoor_spaces(world.world_id) if s.place_id == home_place.place_id]
        self.assertTrue(home_spaces_before)
        home_name_before = home_spaces_before[0].name

        cafe_place = PlaceNode(
            place_id="zrh:my_cafe",
            world_id=world.world_id,
            name="街角手冲咖啡馆",
            kind="cafe",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.372,
            lng=8.542,
            indoor_or_outdoor="indoor",
        )
        self.svc.storage.upsert_place(cafe_place)
        presence.current_place_id = cafe_place.place_id
        presence.state = "staying"
        self.svc.storage.upsert_presence(presence)

        # ensure_place_indoor_space creates bespoke cafe space idempotently
        ensured = self.svc.ensure_place_indoor_space(cafe_place.place_id, world_id=world.world_id, role_id=rid)
        self.assertTrue(ensured["ok"])
        self.assertTrue(ensured["created"])
        self.assertEqual(ensured["indoor_space"]["place_id"], cafe_place.place_id)
        self.assertEqual(ensured["indoor_space"]["archetype"], "cafe")

        ensured2 = self.svc.ensure_place_indoor_space(cafe_place.place_id, world_id=world.world_id, role_id=rid)
        self.assertFalse(ensured2["created"])

        # design_indoor_floorplan with no explicit place_id targets current_place (cafe), preserving home!
        designed = await self.svc.design_indoor_floorplan(
            space_name="星野的街角咖啡馆 · 靠窗雅座",
            rooms_spec=[
                {"room_id": "bar_1", "name": "手冲吧台", "kind": "dining", "furniture": ["coffee_bar", "lamp"]},
                {"room_id": "win_1", "name": "临窗卡座", "kind": "living", "furniture": ["round_table", "plant"]},
            ],
            role_id=rid,
            designed_by="character",
        )
        self.assertEqual(designed["place_id"], cafe_place.place_id)
        self.assertEqual(designed["indoor_space"]["designed_by"], "character")
        # Home apartment MUST remain untouched!
        home_spaces_after = [s for s in self.svc.storage.list_indoor_spaces(world.world_id) if s.place_id == home_place.place_id]
        self.assertTrue(home_spaces_after)
        self.assertEqual(home_spaces_after[0].name, home_name_before)

    # ------------------------------ #17-MapBE Owner-Private User Travel Trail & Flight Arc
    def test_user_device_context_travel_trail_flight_arc_privacy_and_revocation(self) -> None:
        rid, world, presence, cur_place = self.svc.resolve_active_context(role_id="r_test")
        # Push 140 trail points -> ring buffer strictly capped at <=120
        pts = [{"lat": 31.2 + i * 0.001, "lng": 121.4 + i * 0.001, "ts": 1700000000 + i * 10} for i in range(140)]
        self.svc.update_user_device_context(
            {
                "available": True,
                "observed_at": time.time(),
                "location": {
                    "available": True,
                    "lat": 31.34,
                    "lng": 121.54,
                    "city": "上海",
                    "altitude_m": 10200.0,
                    "bearing": 42.5,
                    "motion_state": "flight",
                    "geofence_event": "airport_depart",
                },
                "device": {"available": True, "battery_percent": 82, "charging": False},
                "travel": {
                    "current_phase": "in_flight",
                    "mode": "flight",
                    "mode_label": "航班",
                    "from_city": "上海",
                    "to_city": "大阪",
                    "duration_min": 145,
                    "flight_offline": True,
                },
                "user_trail": pts,
                "flight_arc": {
                    "from_lat": 31.1443,
                    "from_lng": 121.8083,
                    "to_lat": 34.4347,
                    "to_lng": 135.2441,
                    "from_city": "上海",
                    "to_city": "大阪",
                    "progress": 0.45,
                },
                "trip_plan": {
                    "title": "关西短途行",
                    "destination_city": "大阪",
                    "status": "active",
                },
            }
        )

        priv_snap = self.svc._build_snapshot_sync(world=world, presence=presence, place=cur_place, scope_kind="private").to_dict()
        ulc = priv_snap.get("user_live_context")
        self.assertIsNotNone(ulc)
        self.assertEqual(ulc["device"]["battery_pct"], 82)
        self.assertEqual(ulc["location"]["motion_state"], "flight")
        self.assertEqual(ulc["travel"]["mode"], "flight")
        self.assertEqual(len(ulc["user_trail"]), 120, "user_trail ring buffer must cap at 120 points")
        self.assertEqual(ulc["flight_arc"]["dest_city"], "大阪")
        self.assertEqual(ulc["flight_arc"]["origin_city"], "上海")
        self.assertEqual(ulc["trip_plan"]["dest_city"], "大阪")

        # Group scope MUST strictly strip ALL owner-private user context & travel data
        grp_snap = self.svc._build_snapshot_sync(world=world, presence=presence, place=cur_place, scope_kind="group").to_dict()
        self.assertIsNone(grp_snap.get("user_live_context"))

        # Revocation MUST wipe trail, flight_arc, trip_plan, and travel state immediately
        self.svc.update_user_device_context(
            {"location": {"available": False, "reason": "revoked"}}
        )
        priv_after = self.svc._build_snapshot_sync(world=world, presence=presence, place=cur_place, scope_kind="private").to_dict()
        ulc_after = priv_after.get("user_live_context")
        self.assertTrue(ulc_after is None or not ulc_after.get("user_trail"))
        self.assertTrue(ulc_after is None or ulc_after.get("flight_arc") is None)
        self.assertTrue(ulc_after is None or ulc_after.get("travel") is None)


class TestV270IndoorEnsureHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(self._tmp.name),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        self.art_bridge = SceneArtBridge(self.svc)
        self.server = MapWebServer(
            service=self.svc,
            pages_dir=ROOT / "pages" / "陪伴地图",
            scene_art_bridge=self.art_bridge,
        )
        return self.server._build_app()

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        try:
            self.svc.storage.close()
        except Exception:
            pass
        self._tmp.cleanup()

    async def test_post_api_indoor_ensure_synthesizes_and_persists_floorplan(self) -> None:
        rid, world, _, _ = self.svc.resolve_active_context(role_id="r_http")
        bookshop = PlaceNode(
            place_id="zrh:bookshop_http",
            world_id=world.world_id,
            name="河畔独立书店",
            kind="bookstore",
            city="苏黎世",
            timezone="Europe/Zurich",
            lat=47.371,
            lng=8.541,
            indoor_or_outdoor="indoor",
        )
        self.svc.storage.upsert_place(bookshop)

        resp = await self.client.post(
            "/api/indoor/ensure",
            json={"place_id": bookshop.place_id, "world_id": world.world_id, "role_id": rid},
        )
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        data = body.get("data", body)
        self.assertTrue(data.get("ok", True))
        self.assertTrue(data["created"])
        self.assertEqual(data["indoor_space"]["place_id"], bookshop.place_id)
        self.assertEqual(data["indoor_space"]["archetype"], "bookstore")
        self.assertTrue(any(s["place_id"] == bookshop.place_id for s in data["indoor_spaces"]))

    async def test_get_api_offline_cities_uses_async_world_cities_and_geo_fallback(self) -> None:
        rid, world, _, _ = self.svc.resolve_active_context(role_id="r_http")
        lucerne = PlaceNode(
            place_id="luz:chapel",
            world_id=world.world_id,
            name="卢塞恩湖畔廊桥",
            kind="park",
            city="卢塞恩",
            timezone="Europe/Zurich",
            lat=47.0502,
            lng=8.3093,
            indoor_or_outdoor="outdoor",
        )
        self.svc.storage.upsert_place(lucerne)

        # 1) Active world city resolved instantly via /api/offline/cities
        resp_local = await self.client.get(f"/api/offline/cities?q=卢塞恩&world_id={world.world_id}&role_id={rid}")
        self.assertEqual(resp_local.status, 200)
        body_local = await resp_local.json()
        cities_local = (body_local.get("data") or body_local).get("cities") or []
        self.assertTrue(any(c.get("name") == "卢塞恩" for c in cities_local))

        # 2) Unknown small city falls back to geo_gateway.geo_search(mode="city") asynchronously
        fake_geo = AsyncMock(
            return_value=[{"name": "采尔马特", "city": "采尔马特", "region": "瑞士", "lat": 46.0207, "lng": 7.7491}]
        )
        with patch.object(self.svc.geo_gateway, "geo_search", fake_geo):
            resp_remote = await self.client.get("/api/offline/cities?q=采尔马特")
        self.assertEqual(resp_remote.status, 200)
        body_remote = await resp_remote.json()
        cities_remote = (body_remote.get("data") or body_remote).get("cities") or []
        self.assertTrue(any(c.get("name") == "采尔马特" for c in cities_remote))
        fake_geo.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
