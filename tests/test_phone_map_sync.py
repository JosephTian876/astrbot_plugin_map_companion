"""Tests for Reality Touch phone GPS, 3-tier address precision, strict group privacy,
activity/health HUD sync, and server-side AMap key reuse in astrbot_plugin_map_companion.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.web_server import MapWebServer
from core.coord_transform import gcj02_to_wgs84, is_in_china_mainland, wgs84_to_gcj02
from core.map_service import MapCompanionService
from core.world_models import PlaceNode


def _make_phone_snapshot(
    *,
    lat: float = 31.224156,
    lng: float = 121.445189,
    coord_system: str = "gcj02",
    provider: str = "",
    precision: str = "precise",
    display_label: str = "星巴克臻选(越洋广场店)",
    steps: int = 6420,
    heart_rate: float = 74.0,
    activity_state: str = "walking",
    music_playing: bool = True,
    available: bool = True,
    location_available: bool = True,
) -> dict[str, Any]:
    if not available:
        return {
            "schema": "companion.user-device-context.v1",
            "available": False,
            "reason": "revoked",
            "privacy": {"scope": "owner_private_only", "strip_in_group": True, "address_precision": precision},
        }
    address_by_tier = {
        "district": {
            "precision": "district",
            "province": "上海市",
            "city": "上海市",
            "district": "静安区",
            "area_label": "上海市·静安区",
            "display_label": "上海市·静安区",
        },
        "street": {
            "precision": "street",
            "province": "上海市",
            "city": "上海市",
            "district": "静安区",
            "township": "静安寺街道",
            "street": "南京西路",
            "business_area": "静安寺商圈",
            "aoi": "越洋国际广场",
            "area_label": "上海市·静安区",
            "street_label": "上海市·静安区 · 静安寺商圈 · 越洋国际广场",
            "display_label": "静安寺商圈 · 越洋国际广场",
        },
        "precise": {
            "precision": "precise",
            "province": "上海市",
            "city": "上海市",
            "district": "静安区",
            "township": "静安寺街道",
            "street": "南京西路",
            "number": "1601号",
            "business_area": "静安寺商圈",
            "aoi": "越洋国际广场",
            "building": "越洋广场写字楼",
            "poi": "星巴克臻选(越洋广场店)",
            "formatted_address": "上海市静安区静安寺街道南京西路1601号越洋国际广场",
            "area_label": "上海市·静安区",
            "street_label": "上海市·静安区 · 静安寺商圈 · 越洋国际广场",
            "precise_label": "星巴克臻选(越洋广场店)",
            "display_label": display_label,
        },
    }
    loc: dict[str, Any] = (
        {
            "available": True,
            "lat": lat,
            "lng": lng,
            "coord_system": coord_system,
            "location_provider": provider,
            "accuracy_m": 8.5,
            "speed_mps": 1.4,
            "address_precision": precision,
            "address": address_by_tier[precision],
            "display_label": display_label if precision == "precise" else address_by_tier[precision]["display_label"],
            "ttl_seconds": 1800,
        }
        if location_available
        else {"available": False, "reason": "no_recent_location"}
    )
    return {
        "schema": "companion.user-device-context.v1",
        "available": True,
        "location": loc,
        "device": {"available": True, "battery_pct": 82, "charging": False, "network": "wifi"},
        "activity": {
            "available": True,
            "category": "music",
            "app_label": "音乐",
            "app_id": "com.tencent.qqmusic",  # Must be stripped defensively!
            "display_title": "音乐",
            "music": {"playing": music_playing, "source": "QQ音乐"},
        },
        "health": {
            "available": True,
            "steps": steps,
            "heart_rate": heart_rate,
            "activity_state": activity_state,
            "activity_label": "散步中",
        },
        "amap_proxy_available": True,
        "privacy": {
            "scope": "owner_private_only",
            "strip_in_group": True,
            "address_precision": precision,
        },
    }


class PhoneMapSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="map-phone-sync-")
        self.addCleanup(self._tmp.cleanup)
        self.service = MapCompanionService(
            plugin_root=PLUGIN_ROOT,
            data_dir=Path(self._tmp.name),
            config={"enabled": True, "amap_js_key": "", "http_proxy": ""},
            offline_weather_only=True,
        )
        self.addCleanup(self.service.close)
        self.bridge = CompanionBridge(self.service)

    async def test_three_precision_tiers_and_gcj02_wgs84_and_dynamic_arc(self) -> None:
        # 1. Precise tier with GCJ-02 6-decimal coordinates
        gcj_lat, gcj_lng = 31.224156, 121.445189
        exp_wgs_lat, exp_wgs_lng = gcj02_to_wgs84(gcj_lat, gcj_lng)

        ws_events: list[tuple[str, dict[str, Any]]] = []

        async def on_ws(ev_type: str, data: dict[str, Any]) -> None:
            ws_events.append((ev_type, data))

        self.service.subscribe_ws(on_ws)

        ack = self.bridge.on_user_device_context(
            _make_phone_snapshot(
                lat=gcj_lat,
                lng=gcj_lng,
                coord_system="gcj02",
                precision="precise",
                display_label="星巴克臻选(越洋广场店)",
            )
        )
        self.assertTrue(ack["accepted"])
        self.assertTrue(ack["location_available"])
        self.assertEqual(ack["address_precision"], "precise")

        boot = await self.service.get_bootstrap(scope="private")
        live = boot["user_live_context"]
        self.assertIsNotNone(live)
        self.assertTrue(live["available"])
        loc = live["location"]
        # Canonical coordinates converted cleanly to WGS-84 while retaining GCJ-02 for AMap Tier-2!
        self.assertAlmostEqual(loc["lat"], round(exp_wgs_lat, 6), places=5)
        self.assertAlmostEqual(loc["lng"], round(exp_wgs_lng, 6), places=5)
        self.assertAlmostEqual(loc["gcj02_lat"], gcj_lat, places=5)
        self.assertAlmostEqual(loc["gcj02_lng"], gcj_lng, places=5)
        self.assertEqual(loc["display_label"], "星巴克臻选(越洋广场店)")
        self.assertEqual(loc["precision_label"], "精确位置")
        # Defensive stripping of raw app_id
        self.assertNotIn("app_id", live["activity"])
        self.assertNotIn("com.tencent.qqmusic", json.dumps(boot, ensure_ascii=False))

        # Dynamic distance arc replaces static user_home with live Shanghai POI & embeds side-by-side weather!
        arc = boot["scene_snapshot"]["distance_arc"]
        self.assertEqual(arc["source"], "reality_phone")
        self.assertIn("星巴克臻选(越洋广场店)", arc["label"])
        self.assertIn("晨光海滨城", arc["label"])
        self.assertNotIn("你的城市", arc["label"])
        self.assertIn("user_weather", arc)
        self.assertIn("condition", arc["user_weather"])
        self.assertIn("weather", live)

        # HUD badges include motion, steps, heart_rate, music
        badge_kinds = [b["kind"] for b in live["hud_badges"]]
        self.assertIn("motion", badge_kinds)
        self.assertIn("steps", badge_kinds)
        self.assertIn("heart_rate", badge_kinds)
        self.assertIn("music", badge_kinds)

        # 2. Street tier with WGS-84 coordinates (auto-computes GCJ-02)
        wgs_lat, wgs_lng = 31.226104, 121.441022
        exp_gcj_lat, exp_gcj_lng = wgs84_to_gcj02(wgs_lat, wgs_lng)
        self.bridge.on_user_device_context(
            _make_phone_snapshot(lat=wgs_lat, lng=wgs_lng, coord_system="wgs84", precision="street")
        )
        state = await self.service.get_state(scope="private")
        s_loc = state["user_live_context"]["location"]
        self.assertEqual(s_loc["address_precision"], "street")
        self.assertAlmostEqual(s_loc["lat"], wgs_lat, places=5)
        self.assertAlmostEqual(s_loc["gcj02_lat"], round(exp_gcj_lat, 6), places=5)
        self.assertAlmostEqual(s_loc["gcj02_lng"], round(exp_gcj_lng, 6), places=5)
        self.assertIn("静安寺商圈", state["scene_snapshot"]["distance_arc"]["label"])
        self.assertNotIn("poi", s_loc["address"])

        # 3. District tier & legacy v0.4.1 3-decimal payload with coord_system="auto"
        self.bridge.on_user_device_context(
            _make_phone_snapshot(lat=31.224, lng=121.445, coord_system="auto", precision="district")
        )
        state_d = await self.service.get_state(scope="private")
        d_loc = state_d["user_live_context"]["location"]
        self.assertEqual(d_loc["address_precision"], "district")
        self.assertEqual(d_loc["source_coord_system"], "wgs84")
        self.assertNotIn("street", d_loc["address"])
        self.assertNotIn("poi", d_loc["address"])

        # coord_system="auto" + provider="amap" resolves cleanly to gcj02
        self.bridge.on_user_device_context(
            _make_phone_snapshot(lat=31.224156, lng=121.445189, coord_system="auto", provider="amap", precision="district")
        )
        state_auto_amap = await self.service.get_state(scope="private")
        self.assertEqual(state_auto_amap["user_live_context"]["location"]["source_coord_system"], "gcj02")

        # 4. Revocation falls back smoothly to static user_home ("你的城市")
        self.bridge.on_user_device_context(_make_phone_snapshot(available=False))
        boot_after = await self.service.get_bootstrap(scope="private")
        self.assertIsNone(boot_after["user_live_context"])
        self.assertEqual(boot_after["user_home"]["source"], "static")
        self.assertEqual(boot_after["user_home"]["city"], "你的城市")
        self.assertIn("你的城市", boot_after["scene_snapshot"]["distance_arc"]["label"])

    async def test_group_scope_unconditionally_strips_phone_location_and_precise_address(self) -> None:
        self.bridge.on_user_device_context(
            _make_phone_snapshot(
                lat=31.224156,
                lng=121.445189,
                coord_system="gcj02",
                precision="precise",
                display_label="星巴克臻选(越洋广场店)",
                steps=8888,
            )
        )

        # Group bootstrap, state, scene, AND CompanionBridge.get_live_location must strip 100% of phone data!
        group_boot = await self.service.get_bootstrap(scope="group")
        group_state = await self.service.get_state(scope="group")
        group_scene = await self.service.get_scene(scope="group")
        group_bridge_loc = self.bridge.get_live_location({"scope_kind": "group"})

        self.assertIsNone(group_boot["user_live_context"])
        self.assertIsNone(group_boot["user_home"])
        self.assertIsNone(group_boot["scene_snapshot"]["user_live_context"])
        self.assertIsNone(group_boot["scene_snapshot"]["distance_arc"])
        self.assertIsNone(group_state["user_live_context"])
        self.assertIsNone(group_state["user_home"])
        self.assertIsNone(group_scene["scene_snapshot"]["user_live_context"])
        self.assertIsNone(group_scene["scene_snapshot"]["distance_arc"])

        self.assertIsNotNone(group_bridge_loc)
        self.assertNotIn("co_present", group_bridge_loc)
        self.assertNotIn("distance_to_user_km", group_bridge_loc)
        self.assertNotIn("timezone_diff_hours", group_bridge_loc)

        for blob in (group_boot, group_state, group_scene, group_bridge_loc):
            serialized = json.dumps(blob, ensure_ascii=False)
            self.assertNotIn("星巴克臻选", serialized)
            self.assertNotIn("南京西路", serialized)
            self.assertNotIn("1601号", serialized)
            self.assertNotIn("8888", serialized)

    async def test_contextual_reply_reacts_to_live_phone_weather_and_steps(self) -> None:
        self.bridge.on_user_device_context(
            _make_phone_snapshot(precision="street", steps=7200, activity_state="walking")
        )
        # Disconnected chat channel must return honest unavailable (zero fabricated keyword canned replies)
        res_unavail = await self.service.scene_chat({"text": "那边今天冷不冷？天气怎么样"})
        self.assertFalse(res_unavail["ok"])
        self.assertEqual(res_unavail["status"], "unavailable")
        self.assertIsNone(res_unavail["reply_message"])

        # Connected scene_chat_handler receives real live phone weather & steps inside scene_snapshot
        seen_snaps: list[dict[str, Any]] = []

        async def _bridge_handler(payload: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
            seen_snaps.append(snapshot)
            loc = (snapshot.get("user_live_context") or {}).get("location") or {}
            steps = ((snapshot.get("user_live_context") or {}).get("health") or {}).get("steps")
            return {"reply": f"看到你在{loc.get('display_label')}，步数 {steps}", "mood": "warm"}

        self.service.register_scene_chat_handler(_bridge_handler)
        res_weather = await self.service.scene_chat({"text": "那边今天冷不冷？天气怎么样"})
        self.assertTrue(res_weather["ok"])
        self.assertIn("静安寺商圈", res_weather["reply_message"]["text"])
        self.assertEqual(seen_snaps[0]["user_live_context"]["health"]["steps"], 7200)

    async def test_server_side_amap_proxy_reuse_zero_key_exposure_and_backward_compat(self) -> None:
        raw_secret = "AMAP-PRIVATE-SECRET-DO-NOT-EXPOSE-999"
        proxy_calls: list[tuple[str, dict[str, Any]]] = []

        class _MockPrivateCompanionAPI:
            def __init__(self) -> None:
                self.registered_kwargs: dict[str, Any] = {}
                self.unregistered: list[str] = []
                self.proxy_enabled = True

            def register_world_provider(self, provider_id: str, **kwargs: Any) -> str:
                self.registered_kwargs = dict(kwargs)
                return f"reg:{provider_id}"

            def unregister_world_provider(self, reg_id: str) -> bool:
                self.unregistered.append(reg_id)
                return True

            def world_map_amap_proxy_available(self) -> bool:
                return self.proxy_enabled

            def get_world_map_user_device_context(self) -> dict[str, Any]:
                return _make_phone_snapshot(precision="street")

            async def world_map_amap_request(self, operation: str, params: dict[str, Any]) -> dict[str, Any] | None:
                proxy_calls.append((operation, dict(params)))
                if not self.proxy_enabled:
                    return None
                if operation == "poi_search":
                    return {
                        "ok": True,
                        "operation": "poi_search",
                        "items": [
                            {
                                "id": "B001",
                                "name": "静安寺",
                                "type": "风景名胜;寺庙",
                                "address": "南京西路1686号",
                                "city": "上海市",
                                "district": "静安区",
                                "lng": 121.446012,
                                "lat": 31.223245,
                                "coord_system": "gcj02",
                                "source": "amap_server_proxy",
                            }
                        ],
                    }
                if operation == "direction":
                    return {
                        "ok": True,
                        "operation": "direction",
                        "result": {
                            "mode": params.get("mode", "walking"),
                            "coord_system": "gcj02",
                            "distance_m": 1850.0,
                            "duration_s": 1320.0,
                            "polyline_gcj02": [
                                [121.4451, 31.2241],
                                [121.4520, 31.2280],
                                [121.4600, 31.2320],
                            ],
                            "source": "amap_server_proxy",
                        },
                    }
                if operation == "geo":
                    return {
                        "ok": True,
                        "operation": "geo",
                        "result": {
                            "lng": 121.446012,
                            "lat": 31.223245,
                            "coord_system": "gcj02",
                            "formatted_address": "上海市静安区静安寺",
                            "city": "上海市",
                            "district": "静安区",
                        },
                    }
                return None

        host_api = _MockPrivateCompanionAPI()
        self.assertTrue(self.bridge.try_register(host_api=host_api))
        self.assertIn("on_user_device_context", host_api.registered_kwargs)

        # Initial phone device context was pulled automatically upon registration!
        boot = await self.service.get_bootstrap(scope="private")
        self.assertIsNotNone(boot["user_live_context"])
        self.assertTrue(boot["config"]["amap_proxy_available"])
        tier2 = boot["engine_status"]["tiers"]["tier2_china_direct"]
        self.assertTrue(tier2["available"])
        self.assertTrue(tier2["amap_proxy_available"])
        self.assertEqual(tier2["amap_source"], "companion_server_proxy")
        self.assertEqual(boot["config"]["amap_js_key"], "")
        self.assertNotIn(raw_secret, json.dumps(boot, ensure_ascii=False))

        # Server-side AMap POI search reuse converts GCJ-02 -> canonical WGS-84!
        poi_res = await self.service.search_poi(q="静安寺", city="上海")
        proxy_hits = [r for r in poi_res["results"] if r["source"] == "amap_server_proxy"]
        self.assertEqual(len(proxy_hits), 1)
        exp_w_lat, exp_w_lng = gcj02_to_wgs84(31.223245, 121.446012)
        self.assertAlmostEqual(proxy_hits[0]["lat"], round(exp_w_lat, 6), places=5)
        self.assertAlmostEqual(proxy_hits[0]["lng"], round(exp_w_lng, 6), places=5)
        self.assertAlmostEqual(proxy_hits[0]["gcj02_lat"], 31.223245, places=5)

        # Server-side AMap China direction routing converts polyline_gcj02 -> WGS-84!
        origin = PlaceNode(place_id="sh:a", world_id="w1", name="静安寺", city="上海", lat=31.224, lng=121.445)
        dest = PlaceNode(place_id="sh:b", world_id="w1", name="人民广场", city="上海", lat=31.232, lng=121.460)
        base_plan = self.service.routing_engine.plan_route(origin, dest, requested_mode="tram")
        enhanced = await self.service.routing_engine.enhance_route_async(base_plan, origin, dest)
        self.assertEqual(enhanced.source, "amap_server_proxy")
        self.assertEqual(enhanced.distance_km, 1.85)
        self.assertEqual(enhanced.duration_min, 22.0)
        self.assertEqual(len(enhanced.waypoints), 3)
        w0_lat, w0_lng = gcj02_to_wgs84(31.2241, 121.4451)
        self.assertAlmostEqual(enhanced.waypoints[0][0], round(w0_lat, 6), places=5)
        self.assertAlmostEqual(enhanced.waypoints[0][1], round(w0_lng, 6), places=5)

        # Geocode via proxy also works cleanly
        geo = await self.service.geo_gateway.geocode_via_proxy("静安寺", city="上海")
        self.assertIsNotNone(geo)
        self.assertAlmostEqual(geo["lat"], round(exp_w_lat, 6), places=5)

        # Unregister cleanly detaches AMap proxy and clears live phone overlay
        self.assertTrue(self.bridge.unregister())
        self.assertFalse(self.service.geo_gateway.is_amap_proxy_available())
        boot_unreg = await self.service.get_bootstrap(scope="private")
        self.assertIsNone(boot_unreg["user_live_context"])
        self.assertFalse(boot_unreg["config"]["amap_proxy_available"])

        # Backward compatibility with older companion hosts (only accepts 7 callbacks, raises TypeError on 8th)
        class _LegacySevenCallbackHostAPI:
            def __init__(self) -> None:
                self.called = False

            def register_world_provider(
                self,
                provider_id: str,
                *,
                plugin: Any = None,
                get_live_location: Any = None,
                get_planning_places: Any = None,
                on_schedule_committed: Any = None,
                get_scene_visual_brief: Any = None,
                on_photo_generated: Any = None,
                poll_proactive_candidates: Any = None,
                on_presence_interaction: Any = None,
                display_name: str = "",
                priority: int = 100,
                is_active: Any = None,
                timeout_seconds: float = 3.0,
            ) -> str:
                self.called = True
                return f"legacy:{provider_id}"

        legacy_host = _LegacySevenCallbackHostAPI()
        self.assertTrue(self.bridge.try_register(host_api=legacy_host))
        self.assertTrue(legacy_host.called)

    async def test_china_polygon_excludes_kyoto_seoul_bangkok_singapore_and_hk_tw_macau(self) -> None:
        # Mainland China + Hainan must be inside GCJ-02 domain
        for lat, lng in (
            (39.9042, 116.4074),  # Beijing
            (31.2242, 121.4452),  # Shanghai
            (22.5431, 114.0579),  # Shenzhen
            (22.2707, 113.5767),  # Zhuhai
            (18.2528, 109.5120),  # Sanya
        ):
            self.assertTrue(is_in_china_mainland(lat, lng), f"Expected inside mainland China: {(lat, lng)}")
            g_lat, g_lng = wgs84_to_gcj02(lat, lng)
            self.assertGreater(abs(g_lng - lng) + abs(g_lat - lat), 0.001)

        # Neighboring overseas cities MUST NOT be shifted!
        for lat, lng in (
            (34.9949, 135.7850),  # Kyoto
            (34.6937, 135.5023),  # Osaka
            (35.1815, 136.9066),  # Nagoya
            (37.5665, 126.9780),  # Seoul
            (25.0330, 121.5654),  # Taipei
            (22.2819, 114.1589),  # Hong Kong
            (22.1987, 113.5439),  # Macau
            (13.7563, 100.5018),  # Bangkok
            (1.3521, 103.8198),   # Singapore
            (47.3769, 8.5417),    # Zurich
        ):
            self.assertFalse(is_in_china_mainland(lat, lng), f"Should be outside mainland China: {(lat, lng)}")
            self.assertEqual(wgs84_to_gcj02(lat, lng), (lat, lng))
            self.assertEqual(gcj02_to_wgs84(lat, lng), (lat, lng))

    async def test_group_scope_blocks_ws_leaks_and_rest_mutation_leaks(self) -> None:
        import asyncio
        import aiohttp

        # Prime owner phone telemetry (precise POI + steps + music) AND private co_present
        self.bridge.on_user_device_context(
            _make_phone_snapshot(
                lat=31.224156,
                lng=121.445189,
                coord_system="gcj02",
                precision="precise",
                display_label="星巴克臻选(越洋广场店)",
                steps=8888,
            )
        )
        await self.service.presence_action({"action": "join", "scope": "private"})

        # 1. REST mutations under scope="group" MUST strip all owner phone/co_present fields
        chat_res = await self.service.scene_chat(
            {"text": "外面天气冷吗，我今天走了好多步", "scope": "group"}
        )
        chat_blob = json.dumps(chat_res, ensure_ascii=False)
        self.assertNotIn("星巴克臻选", chat_blob)
        self.assertNotIn("8,888", chat_blob)
        self.assertNotIn("8888", chat_blob)
        self.assertIsNone(chat_res["scene_snapshot"]["user_live_context"])
        self.assertIsNone(chat_res["scene_snapshot"]["distance_arc"])
        self.assertFalse(chat_res["scene_snapshot"]["co_present"])

        join_res = await self.service.presence_action({"action": "join", "scope": "group"})
        self.assertTrue(join_res.get("refused"))
        self.assertFalse(join_res["presence"]["co_present"])
        self.assertIsNone(join_res["scene_snapshot"]["user_live_context"])
        self.assertIsNone(join_res["scene_snapshot"]["distance_arc"])

        settings_res = await self.service.update_settings({"commute_realism_level": 1, "scope": "group"})
        self.assertIsNone(settings_res["scene_snapshot"]["user_live_context"])
        self.assertIsNone(settings_res["scene_snapshot"]["distance_arc"])

        # 2. Pure WS sanitizer drops user_device_update and strips private fields from scene_update
        self.assertIsNone(
            self.service.sanitize_event_for_scope(
                "user_device_update",
                {"user_live_context": {"available": True}},
                scope_kind="group",
            )
        )
        san_scene = self.service.sanitize_event_for_scope(
            "scene_update",
            {
                "presence": {"co_present": True, "presence_mode": "co_present", "state": "co_present"},
                "scene_snapshot": {
                    "user_live_context": {"available": True},
                    "distance_arc": {"label": "星巴克 ↔ 晨光海滨城"},
                    "co_present": True,
                    "recent_messages": [{"text": "私聊悄悄话"}],
                },
                "reply_message": {"visibility": "private_pair", "text": "私聊回复"},
            },
            scope_kind="group",
        )
        assert san_scene is not None
        self.assertFalse(san_scene["presence"]["co_present"])
        self.assertIsNone(san_scene["scene_snapshot"]["user_live_context"])
        self.assertIsNone(san_scene["scene_snapshot"]["distance_arc"])
        self.assertEqual(san_scene["scene_snapshot"]["recent_messages"], [])
        self.assertNotIn("reply_message", san_scene)

        # 3. Live WebSocket /ws?scope=group receives ZERO user_device_update frames!
        server = MapWebServer(self.service, host="127.0.0.1", port=19841)
        await server.start()
        self.addAsyncCleanup(server.stop)
        ws_url = f"ws://127.0.0.1:{server.bound_port}/ws?scope=group"
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(ws_url) as ws:
                hello = await ws.receive_json(timeout=2.0)
                self.assertEqual(hello["type"], "connected")
                self.assertEqual(hello["data"]["scope"], "group")

                # Trigger live phone GPS broadcast
                self.service.update_user_device_context(
                    _make_phone_snapshot(precision="precise", display_label="私密咖啡馆秘密POI", steps=9999)
                )
                # Also trigger a ping/pong round-trip so any queued broadcast would have arrived first
                await ws.send_str("ping")
                reply = await ws.receive_json(timeout=2.0)
                self.assertEqual(reply["type"], "pong")


if __name__ == "__main__":
    unittest.main()
