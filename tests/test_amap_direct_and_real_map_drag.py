"""Regression tests for direct AMap key geocoding/routing, real-map drag sync, and world calibration."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.coord_transform import gcj02_to_wgs84  # noqa: E402
from core.geo_gateway import GeoGateway  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.routing_engine import RoutingEngine  # noqa: E402
from core.world_models import PlaceNode, PresenceState, TransitEdge, World  # noqa: E402


class _FakeStorage:
    def __init__(self, tmp_path: Path) -> None:
        self.db_path = str(tmp_path / "world.sqlite3")
        self.cache_dir = str(tmp_path / "cache")
        self.tile_cache_max_mb = 32

    def get_quota_record(self, provider: str, month_key: str, default_hard_cap: int = 800):
        return {"used_count": 0, "hard_cap": default_hard_cap, "remaining": default_hard_cap, "session_expires_at": ""}

    def get_tile_cache_stats(self):
        return {"entries": 0}


def test_search_poi_uses_own_amap_js_key_with_jscode(tmp_path: Path) -> None:
    async def _run() -> None:
        gw = GeoGateway(_FakeStorage(tmp_path), {"amap_js_key": "jskey123", "amap_security_code": "sec456"})
        calls = []

        async def fake_http_get(url, **kwargs):
            calls.append((url, kwargs.get("params") or {}))
            body = {
                "status": "1",
                "info": "OK",
                "pois": [
                    {
                        "id": "BV001",
                        "name": "陆家嘴(地铁站)",
                        "type": "交通设施服务;地铁站;地铁站",
                        "address": "2号线;14号线",
                        "location": "121.501654,31.238068",
                        "pname": "上海市",
                        "cityname": "上海市",
                        "adname": "浦东新区",
                    }
                ],
            }
            return 200, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"

        with (
            patch("core.geo_gateway.http_get_bytes", side_effect=fake_http_get),
            patch.object(gw, "probe_proxy_sync", return_value=False),
        ):
            hits = await gw.search_poi("陆家嘴", city="上海", mode="all", limit=5)

        assert len(calls) == 1
        assert "restapi.amap.com/v3/place/text" in calls[0][0]
        assert calls[0][1]["key"] == "jskey123"
        assert calls[0][1]["jscode"] == "sec456"
        assert calls[0][1]["s"] == "rsv3"
        assert "citylimit" not in calls[0][1]

        amap_hits = [h for h in hits if h.get("source") == "amap_direct"]
        assert len(amap_hits) == 1
        item = amap_hits[0]
        exp_lat, exp_lng = gcj02_to_wgs84(31.238068, 121.501654)
        assert abs(item["lat"] - round(exp_lat, 6)) < 1e-6
        assert abs(item["lng"] - round(exp_lng, 6)) < 1e-6
        assert item["kind"] == "station"

    asyncio.run(_run())


def test_search_poi_city_mode_uses_amap_geocode_and_county_fallback(tmp_path: Path) -> None:
    async def _run() -> None:
        gw = GeoGateway(_FakeStorage(tmp_path), {"amap_js_key": "jskey123", "amap_security_code": "sec456"})

        async def fake_http_get(url, **kwargs):
            body = {
                "status": "1",
                "info": "OK",
                "geocodes": [
                    {
                        "formatted_address": "江苏省昆山市",
                        "province": "江苏省",
                        "city": [],
                        "district": [],
                        "location": "120.980737,31.385598",
                        "level": "市",
                    }
                ],
            }
            return 200, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json"

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_http_get):
            hits = await gw.search_poi("昆山", mode="city", limit=5)

        assert any(h.get("source") == "amap_direct" and "昆山" in h["name"] and h["kind"] == "city" for h in hits)

    asyncio.run(_run())


def test_routing_engine_amap_includes_jscode() -> None:
    async def _run() -> None:
        re_eng = RoutingEngine(amap_key="jskey123", amap_security_code="sec456", enable_online_routing=True)
        captured = []

        async def fake_http_get(url, **kwargs):
            captured.append(url)
            body = {
                "status": "1",
                "route": {
                    "paths": [{"distance": "1200", "duration": "900", "steps": [{"polyline": "121.47,31.23;121.48,31.24"}]}]
                },
            }
            return 200, json.dumps(body).encode("utf-8"), "application/json"

        with patch("core.routing_engine.http_get_bytes", side_effect=fake_http_get):
            res = await re_eng._fetch_amap_route(31.23, 121.47, 31.24, 121.48, "walk")

        assert res is not None
        assert len(captured) == 1
        assert "s=rsv3" in captured[0]
        assert "jscode=sec456" in captured[0]

    asyncio.run(_run())


def test_upsert_place_syncs_staying_presence_edges_and_calibrate(tmp_path: Path) -> None:
    async def _run() -> None:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=tmp_path,
            config={"default_role_id": "companion", "amap_js_key": "k", "amap_security_code": "sc"},
        )
        events = []
        svc._schedule_broadcast = lambda ev, data: events.append((ev, data))
        svc.storage.upsert_world(
            World(
                world_id="w_test",
                role_id="companion",
                role_name="测试伙伴",
                name="海滨城",
                mode="real",
                default_center={"lat": 31.2304, "lng": 121.4737, "zoom": 13.5},
                default_city={"name": "上海", "lat": 31.2304, "lng": 121.4737, "zoom": 13.5},
            )
        )
        svc.storage.upsert_place(
            PlaceNode(
                place_id="p_home",
                world_id="w_test",
                name="暖木公寓",
                kind="home",
                indoor_or_outdoor="indoor",
                lat=31.2304,
                lng=121.4737,
                fog_state="home",
                indoor_space_id="indoor_home",
            )
        )
        svc.storage.upsert_place(
            PlaceNode(
                place_id="p_cafe",
                world_id="w_test",
                name="外滩咖啡馆",
                kind="cafe",
                lat=31.2400,
                lng=121.4900,
                fog_state="visited",
            )
        )
        svc.storage.upsert_edge(
            TransitEdge(
                edge_id="edge:p_home->p_cafe:walk",
                origin="planned",
                world_id="w_test",
                from_place_id="p_home",
                to_place_id="p_cafe",
                mode="walk",
                duration_min=20.0,
                distance_km=1.8,
                waypoints=[[31.2304, 121.4737], [31.24, 121.49]],
            )
        )
        svc.storage.activate_presence(
            PresenceState(
                role_id="companion",
                world_id="w_test",
                current_place_id="p_home",
                state="staying",
                current_lat=31.2304,
                current_lng=121.4737,
            )
        )

        res = svc.upsert_place({"world_id": "w_test", "place": {"place_id": "p_home", "lat": 31.215, "lng": 121.445}})
        assert abs(res["place"]["lat"] - 31.215) < 1e-6
        pres_now = svc.storage.get_presence("companion")
        assert abs(pres_now.current_lat - 31.215) < 1e-6
        edges = svc.storage.list_edges("w_test")
        assert edges[0].distance_km > 4.0
        assert edges[0].waypoints == []
        assert any(ev == "scene_update" for ev, _ in events)

        async def fake_search(query, **kwargs):
            if kwargs.get("mode") == "city":
                return [{"source": "amap_direct", "name": "上海市", "city": "上海市", "lat": 31.2304, "lng": 121.4737}]
            if "暖木公寓" in str(query):
                return [{"source": "amap_direct", "name": "暖木公寓", "city": "上海市", "lat": 31.221, "lng": 121.462}]
            return []

        with patch.object(svc.geo_gateway, "search_poi", side_effect=fake_search):
            cal = await svc.calibrate_world_places({"world_id": "w_test"})
        assert cal["calibrated_count"] == 1
        assert abs(cal["presence"]["current_lat"] - 31.221) < 1e-6

        # Security polish: amap_security_code must NEVER appear in plaintext in _public_config()
        pub = svc._public_config()
        assert "amap_security_code" not in pub
        assert pub["amap_security_code_configured"] is True

        # Optional sync_user_home cascade on home edit & delete_place presence relocation
        svc.upsert_place({
            "world_id": "w_test",
            "sync_user_home": True,
            "place": {"place_id": "p_home", "lat": 31.219, "lng": 121.455},
        })
        assert abs(float(svc.config["user_home_lat"]) - 31.219) < 1e-6

        del_res = svc.delete_place({"world_id": "w_test", "place_id": "p_home"})
        assert del_res["deleted"] is True
        pres_after = svc.storage.get_presence("companion")
        assert pres_after.current_place_id == "p_cafe"
        assert abs(pres_after.current_lat - 31.2400) < 1e-6

    asyncio.run(_run())


async def test_calibration_preserves_late_edits_and_does_not_announce_empty_results(tmp_path: Path) -> None:
    svc = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
    try:
        rid, world, _, place = svc.resolve_active_context()
        storage = svc.storage
        storage.upsert_world(replace(world, mode="real"))
        old_revision = storage.write_revision
        with patch.object(svc, "_schedule_broadcast") as notify:
            with patch.object(svc.geo_gateway, "search_poi", return_value=[]):
                empty = await svc.calibrate_world_places()
            assert not empty["verified_count"] and empty["unmatched_count"] > 0
            with patch.object(svc.geo_gateway, "search_poi", side_effect=TimeoutError):
                failed = await svc.calibrate_world_places()
            assert failed["failed_count"] > 0
            notify.assert_not_called()
            assert storage.write_revision == old_revision

        started, release = asyncio.Event(), asyncio.Event()

        async def late(candidate, **kwargs):
            if candidate.place_id == place.place_id:
                started.set()
                await release.wait()
                return {"lat": 1.0, "lng": 2.0}
            return None

        with patch.object(svc, "_geocode_real_place_candidate", side_effect=late):
            work = asyncio.create_task(svc.calibrate_world_places())
            await asyncio.wait_for(started.wait(), 2)
            renamed = replace(place, name="edited while waiting")
            storage.upsert_place(renamed)
            release.set()
            result = await work
        assert result["conflict_count"] == 1 and result["calibrated_count"] == 0
        assert storage.get_place(world.world_id, place.place_id) == renamed
        assert storage.get_presence(rid).world_id == world.world_id
    finally:
        svc.close()


def test_amap_poi_kind_prefers_structured_typecode() -> None:
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="050500") == "cafe"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="100101") == "hotel"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="150104") == "airport"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="150500") == "station"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="110101") == "park"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="140500") == "bookstore"
    assert GeoGateway._map_amap_poi_kind("", "Random Name", typecode="140100") == "studio"
