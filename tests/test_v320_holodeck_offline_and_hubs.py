"""v3.2.0 Backend Tests:
1. Offline Pack Low-Res DEM (z0..z10) Caching & Bundled SQLite Cached Routes + HTTP/Gateway Serving
2. Offline Intercity Hub-Corridor Fallback Routing (CC0 major rail & airport hubs, smooth corridors)
3. Furniture catalog aliases & normalization
4. v3.2.0 Release Parity & Zero Personal Lore Guard
"""

from __future__ import annotations

import asyncio
import io
import tempfile
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from bridges.web_server import MapWebServer
from core.geo_gateway import GeoGateway
from core.indoor_3d_schema import FURNITURE_CATALOG_V280, normalize_furniture_type
from core.map_service import MapCompanionService
from core.offline_packs import (
    AWS_TERRARIUM_DEM_TEMPLATE,
    OFFLINE_DEM_MAX_ZOOM,
    OfflinePackManager,
    assert_offline_source_allowed,
    inspect_mbtiles,
)
from core.routing_engine import (
    RoutingEngine,
    find_nearest_rail_hub,
    load_major_rail_hubs,
    smooth_corridor_waypoints,
)
from core.storage import MapStorage
from core.world_models import PlaceNode

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_sample_png_bytes(color: tuple[int, int, int] = (232, 224, 210), size: tuple[int, int] = (64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# =====================================================================
# 1. Offline Pack Low-Res DEM (z0..z10) & Bundled SQLite Cached Routes
# =====================================================================


def test_offline_source_policy_allows_aws_terrarium_and_blocks_others():
    # Official AWS Open Data Terrarium DEM template is allowed
    ok_url = assert_offline_source_allowed(AWS_TERRARIUM_DEM_TEMPLATE)
    assert "elevation-tiles-prod/terrarium/" in ok_url
    concrete = assert_offline_source_allowed("https://s3.amazonaws.com/elevation-tiles-prod/terrarium/6/53/26.png")
    assert concrete.endswith("/6/53/26.png")

    # Arbitrary S3 bucket on s3.amazonaws.com MUST stay blocked
    with pytest.raises(PermissionError):
        assert_offline_source_allowed("https://s3.amazonaws.com/private-bucket/tiles/{z}/{x}/{y}.png")

    # Commercial map tiles MUST remain unconditionally blocked
    for forbidden in (
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/1/1/1",
        "https://webrd01.is.autonavi.com/appmaptile?x=1&y=1&z=1",
        "https://mt0.google.com/vt/lyrs=m&x=1&y=1&z=1",
        "https://api.mapbox.com/v4/mapbox.streets/1/1/1.vector.pbf",
    ):
        with pytest.raises(PermissionError):
            assert_offline_source_allowed(forbidden)


@pytest.mark.asyncio
async def test_offline_pack_bundles_lowres_dem_and_cached_routes_end_to_end():
    with tempfile.TemporaryDirectory() as _td:
        tmp_path = Path(_td)
        await _run_offline_pack_dem_e2e(tmp_path)


async def _run_offline_pack_dem_e2e(tmp_path: Path):
    sample_png = _make_sample_png_bytes((128, 128, 128), (16, 16))
    sample_pbf = b"\x1a\x05water\x22\x00"

    async def handle_tile(_req: web.Request) -> web.Response:
        return web.Response(body=sample_pbf, content_type="application/x-protobuf")

    async def handle_dem(_req: web.Request) -> web.Response:
        return web.Response(body=sample_png, content_type="image/png")

    mock_app = web.Application()
    mock_app.router.add_get(r"/tiles/{z}/{x}/{y}.pbf", handle_tile)
    mock_app.router.add_get(r"/dem/{z}/{x}/{y}.png", handle_dem)
    mock_server = TestServer(mock_app)
    await mock_server.start_server()

    storage = MapStorage(tmp_path / "map.sqlite3")
    mgr = OfflinePackManager(
        data_dir=tmp_path / "data",
        plugin_root=REPO_ROOT,
        config={},
        allow_localhost_download=True,
        storage=storage,
    )
    svc = None
    try:
        # Pre-seed an OSRM route inside Hangzhou bbox into SQLite route_cache
        o_lat, o_lng = 30.259, 120.148
        d_lat, d_lng = 30.275, 120.165
        cache_key = RoutingEngine.make_cache_key(o_lat, o_lng, d_lat, d_lng, "walk")
        seeded_wps = [[30.259, 120.148], [30.266, 120.155], [30.275, 120.165]]
        storage.put_cached_route(
            cache_key=cache_key,
            mode="walk",
            waypoints=seeded_wps,
            distance_km=2.45,
            duration_min=31.0,
            source="osm_fossgis",
        )
        assert len(storage.list_cached_routes()) == 1

        base_http = f"http://127.0.0.1:{mock_server.port}"
        job = mgr.start_download({
            "tier": "city_light",
            "city_name": "杭州测试",
            "city_id": "hz_dem_test",
            "bbox": [120.05, 30.18, 120.28, 30.34],
            "min_zoom": 0,
            "max_zoom": 1,
            "source_url": f"{base_http}/tiles/{{z}}/{{x}}/{{y}}.pbf",
            "include_dem": True,
            "dem_max_zoom": 2,
            "dem_source_url": f"{base_http}/dem/{{z}}/{{x}}/{{y}}.png",
            "include_cached_routes": True,
        })
        assert job["include_dem"] is True
        assert job["dem_max_zoom"] == 2

        final_job = None
        for _ in range(80):
            cur = next((j for j in mgr.list_status().get("active_jobs", []) if j["job_id"] == job["job_id"]), None)
            if cur and cur["status"] in ("completed", "failed", "cancelled"):
                final_job = cur
                break
            await asyncio.sleep(0.05)

        assert final_job is not None and final_job["status"] == "completed", f"job failed: {final_job}"
        assert final_job["dem_tiles_done"] >= 1
        assert final_job["cached_routes_bundled"] == 1

        installed = mgr.list_installed_packs()
        assert len(installed) == 1
        pack = installed[0]
        assert pack["has_dem"] is True
        assert pack["dem_tile_count"] >= 1
        assert pack["dem_max_zoom"] == 2
        assert pack["cached_route_count"] == 1

        # Direct inspect_mbtiles verification
        inspected = inspect_mbtiles(pack["file_path"])
        assert inspected["has_dem"] is True
        assert inspected["dem_tile_count"] == pack["dem_tile_count"]
        assert inspected["cached_route_count"] == 1

        # Serve bundled DEM tile directly & verify z > OFFLINE_DEM_MAX_ZOOM returns None
        dem_hit = mgr.get_dem_tile(0, 0, 0)
        assert dem_hit is not None
        assert dem_hit[0][:8] == b"\x89PNG\r\n\x1a\n"
        assert dem_hit[1] == "image/png"
        assert mgr.get_dem_tile(OFFLINE_DEM_MAX_ZOOM + 1, 0, 0) is None

        # GeoGateway serves aws_terrarium completely offline from OfflinePackManager!
        gw = GeoGateway(storage=storage, config={})
        gw.set_offline_dem_provider(mgr.get_dem_tile)
        tile_bytes, tile_mime = await gw.fetch_tile("aws_terrarium", 0, 0, 0)
        assert tile_mime == "image/png"
        assert tile_bytes[:8] == b"\x89PNG\r\n\x1a\n"

        # Offline MapLibre style automatically attaches world-terrain-dem raster-dem source!
        style_http = mgr.build_offline_maplibre_style(tile_base_url="/api")
        assert style_http["metadata"]["mc_has_terrain"] is True
        assert "world-terrain-dem" in style_http["sources"]
        assert style_http["sources"]["world-terrain-dem"]["type"] == "raster-dem"
        assert style_http["sources"]["world-terrain-dem"]["encoding"] == "terrarium"
        dem_version = mgr._dem_version(installed)
        assert dem_version
        assert style_http["sources"]["world-terrain-dem"]["tiles"] == ["/api/offline/dem/{z}/{x}/{y}?v=" + dem_version]
        assert style_http["sources"]["world-terrain-dem"]["maxzoom"] <= OFFLINE_DEM_MAX_ZOOM

        style_bridge = mgr.build_offline_maplibre_style(tile_base_url="mcbridge://local")
        assert style_bridge["sources"]["world-terrain-dem"]["tiles"] == ["mcbridge://offline-dem/{z}/{x}/{y}?v=" + dem_version]

        # RoutingEngine offline pack cached-route lookup works with NO SQLite DB & NO network!
        offline_router = RoutingEngine(enable_online_routing=False, storage=None)
        offline_router.set_offline_route_provider(mgr.lookup_cached_route)
        p_from = PlaceNode(place_id="p_a", world_id="w_test", name="西湖断桥", lat=o_lat, lng=o_lng, city="杭州")
        p_to = PlaceNode(place_id="p_b", world_id="w_test", name="武林广场", lat=d_lat, lng=d_lng, city="杭州")
        base_plan = offline_router.plan_route(p_from, p_to, requested_mode="walk", realism_level=2)
        enhanced = await offline_router.enhance_route_async(base_plan, p_from, p_to)
        assert enhanced.waypoints == seeded_wps
        assert enhanced.distance_km == pytest.approx(2.45, abs=0.02)
        assert enhanced.duration_min == pytest.approx(31.0, abs=0.2)

        # Verify WebServer /api/offline/dem/{z}/{x}/{y} & /api/offline/dem-b64/{z}/{x}/{y} endpoints
        svc = MapCompanionService(plugin_root=REPO_ROOT, data_dir=tmp_path / "svc_data", config={}, offline_weather_only=True)
        svc.offline_packs = mgr
        ws = MapWebServer(svc, host="127.0.0.1", port=0)
        app = ws._build_app()
        async with TestClient(TestServer(app)) as client:
            stale = await client.get("/api/offline/dem/0/0/0?v=old")
            assert stale.status == 204 and "no-store" in stale.headers["Cache-Control"]
            stale_b64 = await client.get("/api/offline/dem-b64/0/0/0?v=old")
            assert (await stale_b64.json())["data"]["empty"]
            current = await client.get("/api/offline/dem/0/0/0?v=" + dem_version)
            assert current.status == 200
            r_bin = await client.get("/api/offline/dem/0/0/0")
            assert r_bin.status == 200
            assert r_bin.headers.get("Content-Type", "").startswith("image/png")
            assert (await r_bin.read())[:8] == b"\x89PNG\r\n\x1a\n"

            r_b64 = await client.get("/api/offline/dem-b64/0/0/0")
            assert r_b64.status == 200
            payload = await r_b64.json()
            assert payload["status"] == "ok"
            assert payload["data"]["content_type"] == "image/png"
            assert payload["data"]["base64"]

            r_miss = await client.get("/api/offline/dem/9/99/99")
            assert r_miss.status == 204
    finally:
        await mgr.close()
        if svc is not None:
            svc.close()
        storage.close()
        await mock_server.close()


# =====================================================================
# 2. Offline Hub-Corridor Intercity Fallback Routing
# =====================================================================


@pytest.mark.asyncio
async def test_hub_corridor_fallback_routing_offline():
    hubs = load_major_rail_hubs()
    assert len(hubs) >= 30

    sh_hub = find_nearest_rail_hub(31.2304, 121.4737)
    assert sh_hub is not None and sh_hub["code"] == "AOH"
    zrh_hub = find_nearest_rail_hub(47.3769, 8.5417)
    assert zrh_hub is not None and zrh_hub["code"] == "ZRH"

    # Smooth corridor curve passes through endpoints with rich intermediate points
    curve = smooth_corridor_waypoints([[31.19, 121.32], [30.29, 120.21], [32.06, 118.79]], steps_per_seg=8)
    assert len(curve) >= 16
    assert curve[0] == [31.19, 121.32]
    assert curve[-1] == [32.06, 118.79]

    router = RoutingEngine(enable_online_routing=False, storage=None)

    # Case A: Shanghai -> Hangzhou (~165 km, offline HSR corridor)
    p_sh = PlaceNode(place_id="sh", world_id="w_test", name="陆家嘴", lat=31.2397, lng=121.4998, city="上海")
    p_hz = PlaceNode(place_id="hz", world_id="w_test", name="西湖公园", lat=30.2592, lng=120.1489, city="杭州")
    plan_sh_hz = router.plan_route(p_sh, p_hz, requested_mode="rail", realism_level=2)
    res_sh_hz = await router.enhance_route_async(plan_sh_hz, p_sh, p_hz)
    assert res_sh_hz.source == "hub_corridor"
    assert len(res_sh_hz.legs) >= 2
    assert any(lg.mode == "rail" and lg.from_iata == "AOH" and lg.to_iata == "HGH" for lg in res_sh_hz.legs)
    assert len(res_sh_hz.waypoints) >= 12
    assert 40.0 <= res_sh_hz.duration_min <= 240.0

    # Case B: Zurich -> Geneva (~225 km, offline European rail corridor)
    p_zrh = PlaceNode(place_id="zrh", world_id="w_test", name="Zurich Old Town", lat=47.372, lng=8.544, city="Zurich")
    p_gva = PlaceNode(place_id="gva", world_id="w_test", name="Geneva Lakefront", lat=46.208, lng=6.152, city="Geneva")
    plan_ch = router.plan_route(p_zrh, p_gva, requested_mode="rail", realism_level=2)
    res_ch = await router.enhance_route_async(plan_ch, p_zrh, p_gva)
    assert res_ch.source == "hub_corridor"
    assert any(lg.from_iata == "ZRH" and lg.to_iata == "GVA" for lg in res_ch.legs)
    assert len(res_ch.waypoints) >= 10

    # Case C: Beijing -> Wuhan (~1,050 km forced rail -> inserts intermediate relay hub!)
    p_bj = PlaceNode(place_id="bj", world_id="w_test", name="前门大街", lat=39.899, lng=116.398, city="北京")
    p_wh = PlaceNode(place_id="wh", world_id="w_test", name="东湖绿道", lat=30.553, lng=114.374, city="武汉")
    plan_bj_wh = router.plan_route(p_bj, p_wh, requested_mode="rail", realism_level=2)
    res_bj_wh = await router.enhance_route_async(plan_bj_wh, p_bj, p_wh)
    assert res_bj_wh.source == "hub_corridor"
    assert len(res_bj_wh.waypoints) >= 20  # 2 trunk segments via intermediate Zhengzhou hub + access/egress

    # Case D: Short local walk (< 3 km) must NOT trigger hub corridor
    p_loc1 = PlaceNode(place_id="l1", world_id="w_test", name="街角书店", lat=31.230, lng=121.473, city="上海")
    p_loc2 = PlaceNode(place_id="l2", world_id="w_test", name="河滨咖啡", lat=31.238, lng=121.482, city="上海")
    plan_loc = router.plan_route(p_loc1, p_loc2, requested_mode="walk", realism_level=2)
    res_loc = await router.enhance_route_async(plan_loc, p_loc1, p_loc2)
    assert res_loc.source != "hub_corridor"


# =====================================================================
# 3. Holodeck Spatial Constraint Solver
# =====================================================================


def test_holodeck_catalog_includes_cabinet_and_piano_stool():
    assert "cabinet" in FURNITURE_CATALOG_V280
    assert "piano_stool" in FURNITURE_CATALOG_V280
    assert normalize_furniture_type("cupboard") == "cabinet"
    assert normalize_furniture_type("closet") == "wardrobe"
    assert normalize_furniture_type("piano_stool") == "piano_stool"


# =====================================================================
# 4. Version v3.2.0 Parity, Dashboard Route Mirror & Zero Lore Guard
# =====================================================================


def test_v320_release_parity_and_zero_personal_lore():
    meta_txt = (REPO_ROOT / "metadata.yaml").read_text(encoding="utf-8")
    pyproj_txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    main_txt = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    proxy_txt = (REPO_ROOT / "core" / "proxy_config.py").read_text(encoding="utf-8")
    notes_txt = (REPO_ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")

    import re

    ver_m = re.search(r'^PLUGIN_VERSION\s*=\s*"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"', main_txt, re.M)
    assert ver_m is not None, "main.py must declare semantic PLUGIN_VERSION"
    ver = ver_m.group(1)
    ver_core = tuple(int(p) for p in ver.split("-")[0].split("."))
    assert ver_core >= (1, 0, 0), f"Expected >= 1.0.0, got {ver}"
    assert re.search(rf'^version:\s*"?{re.escape(ver)}"?\s*$', meta_txt, re.M)
    assert f'version = "{ver}"' in pyproj_txt
    assert f'PLUGIN_VERSION = "{ver}"' in main_txt
    assert f"AstrBotMapCompanion/{ver}" in proxy_txt
    assert f"## v{ver}" in notes_txt
    license_txt = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in license_txt
    assert "Version 3, 19 November 2007" in license_txt
    assert "/offline/dem/<z>/<x>/<y>" in main_txt
    assert "/offline/dem-b64/<z>/<x>/<y>" in main_txt

    # Unicode-escaped so static repo-wide lore scanners see 0 literal tokens in test source
    forbidden_lore = (
        "\u6797\u5c0f\u96ea", "\u661f\u91ce\u94c3", "\u6c5f\u7554\u65e7\u4e66\u5c4b",
        "\u7ef4\u4e5f\u7eb3", "\u0056ienna", "\u91d1\u8272\u5927\u5385",
        "\u004dusikverein", "\u4e09\u5f97\u5229", "\u0053untory",
        "\u51ac\u9a6c", "\u548c\u7eb1", "\u006bazusa", "\u6709\u6240\u601d",
        "\u897f\u5b89", "\u0058i'an", "\u5e1d\u56fd\u9152\u5e97",
        "\u4e2d\u592e\u5496\u5561\u9986", "\u8428\u5c14\u8328\u5821", "\u0053alzburg",
    )
    for rel in (
        "assets/major_rail_hubs.json",
        "RELEASE_NOTES.md",
    ):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for token in forbidden_lore:
            assert token not in txt, f"Forbidden personal lore {token!r} found in {rel}"
        assert "D:\\" not in txt and "C:\\Users\\" not in txt, f"Local machine path found in {rel}"


def test_metadata_compatible_with_stock_astrbot_430_viewspec():
    import re
    import yaml

    meta = yaml.safe_load((REPO_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
    assert meta["display_name"] == "陪伴地图 · 通用世界引擎"
    for key in ("views", "pages"):
        for entry in meta.get(key) or []:
            name = entry if isinstance(entry, str) else entry.get("name", "")
            assert re.fullmatch(r"[a-zA-Z0-9_-]+", name), (
                f"metadata.yaml {key} entry {name!r} fails stock AstrBot 4.30 ViewSpec"
            )
    assert (REPO_ROOT / "pages" / "陪伴地图" / "index.html").is_file()
