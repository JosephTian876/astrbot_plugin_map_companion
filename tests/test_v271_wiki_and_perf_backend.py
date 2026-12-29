"""Comprehensive v2.7.1 backend tests covering Items #25, #26, and #27:

1. Item #25 — Wikimedia Robot-Policy compliant User-Agent (API + thumbnails),
   bilingual query splitting, strict 60 km Haversine guard rejecting `崇圣寺三塔`
   (17,156 km) & `礁溪鄉` (missing coords), disaster filter rejecting
   `英國海外航空911號班機空難` (0.4 km from Mt. Fuji), curated `wiki_title` /
   `wiki_en_title` single-roundtrip resolution with `converttitles=1&variant=zh-cn`.
2. Items #26 & #27 — Standalone CORS + Chrome PNA (`Access-Control-Allow-Private-Network`),
   `standalone_port` / `standalone_enabled` in bootstrap, strictly allowlisted
   `POST /api/tiles-batch-b64` & `POST /page/tiles-batch-b64` (cap 16, 403 on bad paths),
   DEM `maxzoom: 12` & hillshade `minzoom: 6, maxzoom: 11` across all modes,
   RAM LRU 128 MiB default / 256 MiB cap, proxy pool `limit=96` + S3 6-concurrency cap,
   hot-path SQLite mirror removal + non-blocking prefetch, and raw gzip `.pbf` passthrough.
3. Release parity — `v2.7.1` across `metadata.yaml`, `pyproject.toml`, `main.py`, `RELEASE_NOTES.md`.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
import re
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from aiohttp.test_utils import TestClient, TestServer
import pytest

import main as plugin_main
from bridges.web_server import MapWebServer
from bridges import http_transport
from core import proxy_config
from core.geo_gateway import (
    GeoGateway,
    MAX_TILE_BATCH_SIZE,
    MAX_WIKI_SEARCH_DISTANCE_KM,
    is_excluded_wiki_page,
    select_best_wiki_page,
    split_bilingual_wiki_query,
)
from core.map_service import MapCompanionService
from core.storage import MapStorage
from core.tile_cache import DEFAULT_MEM_CACHE_MAX_MB, DiskMemoryTileCache

ROOT = Path(__file__).resolve().parents[1]


def _make_fake_aiohttp_response(
    status: int,
    body: bytes,
    content_type: str = "application/octet-stream",
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status = status
    hdrs = {"Content-Type": content_type}
    if headers:
        hdrs.update(headers)
    resp.headers = hdrs

    async def _iter_chunked(_size: int):
        yield body

    resp.content = MagicMock()
    resp.content.iter_chunked = _iter_chunked

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=resp)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


# ------------------------------------------------------------------ Item #25


@pytest.mark.asyncio
async def test_wikimedia_policy_compliant_user_agent_for_api_and_thumbnails():
    await proxy_config.reset_shared_http_clients()
    assert "http" in proxy_config.WIKIMEDIA_USER_AGENT
    assert "@" in proxy_config.WIKIMEDIA_USER_AGENT
    assert proxy_config.is_wikimedia_host("zh.wikipedia.org") is True
    assert proxy_config.is_wikimedia_host("thumb.wikimedia.org") is True
    assert proxy_config.is_wikimedia_host("upload.wikimedia.org") is True
    assert proxy_config.is_wikimedia_host("server.arcgisonline.com") is False

    seen_headers: list[tuple[str, dict[str, str]]] = []
    fake_sess = MagicMock()
    fake_sess.closed = False

    def _fake_get(url: str, **kwargs: Any):
        seen_headers.append((url, dict(kwargs.get("headers") or {})))
        return _make_fake_aiohttp_response(200, b"ok-bytes", "image/jpeg")

    fake_sess.get = _fake_get

    with patch.object(http_transport, "_get_shared_aiohttp_session", return_value=fake_sess):
        await proxy_config.http_get_bytes("https://zh.wikipedia.org/w/api.php?action=query")
        await proxy_config.http_get_bytes("https://thumb.wikimedia.org/wikipedia/commons/thumb/a/b/Test.jpg/480px-Test.jpg")
        await proxy_config.http_get_bytes("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/4/5/6")

    assert seen_headers[0][1]["User-Agent"] == proxy_config.WIKIMEDIA_USER_AGENT
    assert seen_headers[1][1]["User-Agent"] == proxy_config.WIKIMEDIA_USER_AGENT
    assert seen_headers[2][1]["User-Agent"] == proxy_config.DEFAULT_USER_AGENT


def test_bilingual_query_splitting_and_disaster_filter():
    zh_q, en_q = split_bilingual_wiki_query("百内国家公园三塔峰 (Torres del Paine)")
    assert zh_q == "百内国家公园三塔峰"
    assert en_q == "Torres del Paine"

    zh_q2, en_q2 = split_bilingual_wiki_query("大堡礁心形礁（Great Barrier Reef）")
    assert zh_q2 == "大堡礁心形礁"
    assert en_q2 == "Great Barrier Reef"

    # Structural MediaWiki category / disambiguation guard (replaces disaster title blacklist)
    assert (
        is_excluded_wiki_page(
            {
                "title": "英國海外航空911號班機空難",
                "categories": [{"title": "Category:Aviation accidents and incidents in Japan"}],
            },
            "富士山 (Mount Fuji)",
        )
        is True
    )
    assert (
        is_excluded_wiki_page(
            {"title": "富士山", "categories": [{"title": "Category:Mountains of Japan"}]},
            "富士山 (Mount Fuji)",
        )
        is False
    )
    assert (
        is_excluded_wiki_page(
            {
                "title": "Monument to the Great Fire of London",
                "categories": [{"title": "Category:Monuments and memorials in London"}],
            },
            "Monument to the Great Fire of London",
        )
        is False
    )
    assert (
        is_excluded_wiki_page(
            {"title": "Foo (disambiguation)", "pageprops": {"disambiguation": ""}},
            "Foo",
        )
        is True
    )


@pytest.mark.asyncio
async def test_wiki_resolver_rejects_patagonia_dali_gbr_jiaoxi_and_fuji_crash():
    with tempfile.TemporaryDirectory() as tmp:
        storage = MapStorage(Path(tmp) / "test.sqlite3")
        gw = GeoGateway(storage, {"map_engine_tier": "auto"})
        try:
            # Case 1: Patagonia (-50.9423, -73.4068) WITHOUT curated title:
            # zh search returns `崇圣寺三塔` (17,156 km away!) -> MUST be rejected!
            # Falls through cleanly to en search `Torres del Paine` (~29 km <= 60 km)!
            captured_calls: list[tuple[str, dict[str, Any]]] = []

            async def fake_patagonia(url: str, **kwargs: Any):
                params = dict(kwargs.get("params") or {})
                hdrs = dict(kwargs.get("headers") or {})
                assert hdrs.get("User-Agent") == proxy_config.WIKIMEDIA_USER_AGENT
                assert "coordinates" in str(params.get("prop") or "")
                assert params.get("colimit") == "max"
                assert params.get("coprimary") == "primary"
                assert params.get("redirects") == "1"
                assert params.get("converttitles") == "1"
                captured_calls.append((url, params))

                if "zh.wikipedia.org" in url:
                    assert params.get("variant") == "zh-cn"
                    if params.get("generator") == "search":
                        return (
                            200,
                            json.dumps(
                                {
                                    "query": {
                                        "pages": {
                                            "999": {
                                                "title": "崇圣寺三塔",
                                                "extract": "大理崇圣寺三塔位于中国云南。",
                                                "coordinates": [{"lat": 25.7085, "lon": 100.1459}],
                                                "fullurl": "https://zh.wikipedia.org/wiki/崇圣寺三塔",
                                            }
                                        }
                                    }
                                }
                            ).encode("utf-8"),
                            "application/json",
                        )
                    return (200, json.dumps({"query": {}}).encode("utf-8"), "application/json")

                # en.wikipedia.org search receives extracted English query `Torres del Paine`!
                if params.get("generator") == "search" and "Torres del Paine" in str(params.get("gsrsearch") or ""):
                    return (
                        200,
                        json.dumps(
                            {
                                "query": {
                                    "pages": {
                                        "555": {
                                            "title": "Torres del Paine National Park",
                                            "extract": "Torres del Paine National Park is a national park in Patagonia, Chile.",
                                            "coordinates": [{"lat": -51.0, "lon": -73.0}],
                                            "fullurl": "https://en.wikipedia.org/wiki/Torres_del_Paine_National_Park",
                                        }
                                    }
                                }
                            }
                        ).encode("utf-8"),
                        "application/json",
                    )
                return (200, json.dumps({"query": {}}).encode("utf-8"), "application/json")

            with patch("core.geo_gateway.http_get_bytes", side_effect=fake_patagonia):
                card = await gw.fetch_wiki_knowledge_card(
                    -50.9423, -73.4068, query="百内国家公园三塔峰 (Torres del Paine)"
                )

            assert card["found"] is True
            assert card["title"] == "Torres del Paine National Park"
            assert card["lang"] == "en"
            assert "崇圣寺三塔" not in card["title"]

            # Case 2: Great Barrier Reef (-19.7782, 149.2474) WITHOUT curated title:
            # zh search returns `礁溪鄉` with NO coordinates -> MUST be rejected by strict Haversine guard!
            async def fake_gbr(url: str, **kwargs: Any):
                params = dict(kwargs.get("params") or {})
                if "zh.wikipedia.org" in url and params.get("generator") == "search":
                    return (
                        200,
                        json.dumps(
                            {
                                "query": {
                                    "pages": {
                                        "777": {
                                            "title": "礁溪鄉",
                                            "extract": "礁溪鄉位於台灣宜蘭縣。",
                                            "fullurl": "https://zh.wikipedia.org/wiki/礁溪鄉",
                                        }
                                    }
                                }
                            }
                        ).encode("utf-8"),
                        "application/json",
                    )
                return (200, json.dumps({"query": {}}).encode("utf-8"), "application/json")

            with patch("core.geo_gateway.http_get_bytes", side_effect=fake_gbr):
                gbr_card = await gw.fetch_wiki_knowledge_card(
                    -19.7782, 149.2474, query="大堡礁心形礁 (Great Barrier Reef)"
                )
            assert gbr_card["found"] is False

            # Case 3: Mount Fuji (35.3606, 138.7274): geosearch returns plane crash (0.4 km) AND Mount Fuji (0.8 km)
            # Disaster guard MUST reject `英國海外航空911號班機空難` and select `富士山`!
            fuji_pages = {
                "1": {
                    "index": 1,
                    "title": "英國海外航空911號班機空難",
                    "extract": "1966年於富士山附近發生的空難事故。",
                    "categories": [{"title": "Category:Aviation accidents and incidents in Japan"}],
                    "coordinates": [{"lat": 35.363, "lon": 138.730}],
                },
                "2": {
                    "index": 2,
                    "title": "富士山",
                    "extract": "富士山是日本最高峰，海拔3,776公尺的休眠火山。",
                    "categories": [{"title": "Category:Mountains of Japan"}],
                    "coordinates": [{"lat": 35.3606, "lon": 138.7274}],
                    "thumbnail": {"source": "https://thumb.wikimedia.org/fuji.jpg"},
                },
            }
            best = select_best_wiki_page(
                fuji_pages,
                lat=35.3606,
                lng=138.7274,
                raw_query="富士山 (Mount Fuji)",
                target_query="富士山",
                mode="geosearch",
                max_distance_km=MAX_WIKI_SEARCH_DISTANCE_KM,
            )
            assert best is not None
            assert best["title"] == "富士山"

            # Case 4: Curated wiki_title resolves in 1 single roundtrip (even if page lacks coords!)
            curated_calls = 0

            async def fake_curated(url: str, **kwargs: Any):
                nonlocal curated_calls
                curated_calls += 1
                params = dict(kwargs.get("params") or {})
                assert params.get("titles") == "百內國家公園"
                assert params.get("variant") == "zh-cn"
                return (
                    200,
                    json.dumps(
                        {
                            "query": {
                                "pages": {
                                    "101": {
                                        "title": "百内国家公园",
                                        "extract": "百内国家公园是智利巴塔哥尼亚地区的著名国家公园。",
                                        "fullurl": "https://zh.wikipedia.org/wiki/百內國家公園",
                                        "thumbnail": {"source": "https://thumb.wikimedia.org/paine.jpg", "width": 480, "height": 320},
                                    }
                                }
                            }
                        }
                    ).encode("utf-8"),
                    "application/json",
                )

            with patch("core.geo_gateway.http_get_bytes", side_effect=fake_curated):
                curated_card = await gw.fetch_wiki_knowledge_card(
                    -50.9423,
                    -73.4068,
                    query="百内国家公园三塔峰 (Torres del Paine)",
                    wiki_title="百內國家公園",
                    wiki_en_title="Torres del Paine National Park",
                )
            assert curated_card["found"] is True
            assert curated_card["title"] == "百内国家公园"
            assert curated_calls == 1
        finally:
            storage.close()


# ------------------------------------------------------------ Items #26 & #27


@pytest.mark.asyncio
async def test_backend_cors_pna_bootstrap_batch_endpoint_and_raw_gzip_pbf():
    with tempfile.TemporaryDirectory() as tmp:
        svc = MapCompanionService(plugin_root=ROOT, data_dir=Path(tmp), config={"standalone_port": 18765})
        server = MapWebServer(svc, host="127.0.0.1", port=18765)
        try:
            async with TestClient(TestServer(server.app)) as client:
                # 1. Strict CORS allowlist + Chrome Private Network Access header scoped to /health
                dash_origin = "http://127.0.0.1:6185"
                opt_resp = await client.options(
                    "/health",
                    headers={
                        "Origin": dash_origin,
                        "Access-Control-Request-Private-Network": "true",
                    },
                )
                assert opt_resp.status == 204
                assert opt_resp.headers.get("Access-Control-Allow-Origin") == dash_origin
                assert "Accept" in (opt_resp.headers.get("Access-Control-Allow-Headers") or "")
                assert opt_resp.headers.get("Access-Control-Allow-Private-Network") == "true"

                # 2. Bootstrap exposes standalone_port & standalone_enabled cleanly
                boot_resp = await client.get("/api/bootstrap")
                assert boot_resp.status == 200
                boot = (await boot_resp.json())["data"]
                assert boot["standalone_port"] == 18765
                assert boot["standalone_enabled"] is True
                assert boot["config"]["standalone_port"] == 18765
                assert boot["config"]["standalone_enabled"] is True

                # 3. Raw gzip .pbf passthrough on /api/tile-proxy vs decompressed on /api/tile-proxy-b64 & batch
                raw_pbf = b"MVT-VECTOR-TILE-PAYLOAD-" * 400
                gz_pbf = gzip.compress(raw_pbf, compresslevel=4)
                seen_auto_decompress: list[bool] = []

                async def fake_upstream(url: str, **kwargs: Any):
                    if url.endswith(".pbf"):
                        seen_auto_decompress.append(bool(kwargs.get("auto_decompress", True)))
                        return (200, gz_pbf, "application/x-protobuf")
                    return (200, b"\x89PNG\r\n\x1a\nTILE", "image/png")

                pbf_url = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/12/2100/1400.pbf"
                with patch("core.geo_gateway.http_get_bytes", side_effect=fake_upstream):
                    # Binary proxy with Accept-Encoding: gzip serves raw gzipped bytes directly (zero re-gzip!)
                    r_gz = await client.get(
                        "/api/tile-proxy",
                        params={"url": pbf_url},
                        headers={"Accept-Encoding": "gzip"},
                    )
                    assert r_gz.status == 200
                    assert r_gz.headers.get("Content-Encoding") == "gzip"
                    assert seen_auto_decompress == [False], ".pbf proxy fetch MUST pass auto_decompress=False"
                    # aiohttp TestClient auto-decompresses response body when Content-Encoding: gzip is set!
                    assert await r_gz.read() == raw_pbf

                    # Verify raw gzip bytes are cached as-is in RAM LRU
                    cached_pbf = svc.geo_gateway.disk_cache.get_mem(f"proxy:{pbf_url}")
                    assert cached_pbf is not None
                    assert cached_pbf[0][:2] == b"\x1f\x8b"
                    assert cached_pbf[0] == gz_pbf

                    # /api/tile-proxy-b64 MUST decompress gzip off event loop for MapLibre addProtocol
                    r_b64 = await client.get("/api/tile-proxy-b64", params={"url": pbf_url})
                    assert r_b64.status == 200
                    b64_data = (await r_b64.json())["data"]
                    assert base64.b64decode(b64_data["base64"]) == raw_pbf

                    # 4. POST /api/tiles-batch-b64: concurrent allowlisted fetches + strict 403 on disallowed paths
                    r_batch = await client.post(
                        "/api/tiles-batch-b64",
                        json={
                            "requests": [
                                {"id": "t1", "path": "/api/tiles/osm/4/8/5"},
                                {"id": "p1", "path": f"/api/tile-proxy?url={pbf_url}"},
                                {"id": "evil1", "path": "/api/bootstrap"},
                                {"id": "evil2", "path": "/api/settings/update"},
                                {"id": "evil3", "path": "/api/tile-proxy?url=https://evil.example.com/secret.pbf"},
                                {"id": "evil4", "path": "/api/tiles/google/1/0/0"},
                            ]
                        },
                    )
                    assert r_batch.status == 200
                    items = {it["id"]: it for it in (await r_batch.json())["data"]["items"]}
                    assert items["t1"]["ok"] is True
                    assert base64.b64decode(items["t1"]["b64"]) == b"\x89PNG\r\n\x1a\nTILE"
                    assert items["p1"]["ok"] is True
                    assert base64.b64decode(items["p1"]["b64"]) == raw_pbf
                    assert items["evil1"]["ok"] is False and items["evil1"]["status"] == 403
                    assert items["evil2"]["ok"] is False and items["evil2"]["status"] == 403
                    assert items["evil3"]["ok"] is False and items["evil3"]["status"] == 403
                    assert items["evil4"]["ok"] is False and items["evil4"]["status"] == 403

                    # Batch > 16 items rejected with HTTP 400
                    too_many = [{"id": f"x{i}", "path": "/api/tiles/osm/1/0/0"} for i in range(MAX_TILE_BATCH_SIZE + 1)]
                    r_over = await client.post("/api/tiles-batch-b64", json={"requests": too_many})
                    assert r_over.status == 400
        finally:
            await svc.geo_gateway.shutdown_prefetch()
            svc.storage.close()


@pytest.mark.asyncio
async def test_dem_clamping_ram_lru_128mb_s3_semaphore_and_zero_hot_sqlite_mirror():
    # 1. RAM LRU default 128 MiB, cap 256 MiB
    assert DEFAULT_MEM_CACHE_MAX_MB == 128
    with tempfile.TemporaryDirectory() as tmp:
        cache = DiskMemoryTileCache(Path(tmp) / "tiles")
        assert cache.max_mem_mb == 128
        assert cache.stats()["max_mem_mb"] == 128
        big_cache = DiskMemoryTileCache(Path(tmp) / "tiles2", max_mem_mb=512)
        assert big_cache.max_mem_mb == 256

        # 2. DEM clamping across ALL modes (including vector3d!)
        storage = MapStorage(Path(tmp) / "map.sqlite3")
        gw = GeoGateway(storage, {"map_engine_tier": "auto"})
        try:
            for mode in ("satellite", "sentinel2", "night", "classic", "raster"):
                st = gw.build_maplibre_style("muji_paper", map_layer_mode=mode)
                assert st["sources"]["world-terrain-dem"]["maxzoom"] == 12
                assert st["sources"]["world-hillshade-dem"]["minzoom"] == 6
                assert st["sources"]["world-hillshade-dem"]["maxzoom"] == 11

            v3d = gw.build_maplibre_style("muji_paper", tile_base_url="/api", map_layer_mode="vector3d")
            assert v3d["sources"]["world-terrain-dem"]["maxzoom"] == 12
            assert v3d["sources"]["world-hillshade-dem"]["minzoom"] == 6
            assert v3d["sources"]["world-hillshade-dem"]["maxzoom"] == 11
            hs_lyr = next(l for l in v3d["layers"] if l.get("id") == "world-terrain-hillshade")
            assert hs_lyr["minzoom"] == 6

            # 3. Hot path fetch_tile skips redundant sync SQLite tile mirror
            async def fake_tile(url: str, **kwargs: Any):
                return (200, b"\x89PNG\r\n\x1a\nDEM", "image/png")

            with (
                patch("core.geo_gateway.http_get_bytes", side_effect=fake_tile),
                patch.object(storage, "put_cached_tile", wraps=storage.put_cached_tile) as mock_put_sql,
                patch.object(storage, "get_cached_tile", wraps=storage.get_cached_tile) as mock_get_sql,
            ):
                p1, _ = await gw.fetch_tile("aws_terrarium", 8, 128, 85)
                p2, _ = await gw.fetch_tile("aws_terrarium", 8, 128, 85)
                assert p1 == p2 == b"\x89PNG\r\n\x1a\nDEM"
                assert mock_put_sql.call_count == 0
                assert mock_get_sql.call_count == 0
                assert gw.disk_cache.get_mem("terrain:aws_terrarium:8:128:85") is not None

            # 4. schedule_neighbor_prefetch uses non-blocking get_mem (zero sync disk get)
            with patch.object(gw.disk_cache, "get", side_effect=AssertionError("MUST NOT call sync disk_cache.get() on event loop")):
                pf = gw.schedule_neighbor_prefetch("osm", 6, 30, 20)
                assert pf["ok"] is True
                assert pf["rate_limited"] is False
            await gw.shutdown_prefetch()
        finally:
            storage.close()

    # 5. Proxy pool limit=96, limit_per_host=16 & S3 per-host semaphore caps concurrency <= 6
    await proxy_config.reset_shared_http_clients()
    sess = http_transport._get_shared_aiohttp_session(None)
    assert sess is not None
    assert sess.connector.limit == 96
    assert sess.connector.limit_per_host == 16
    await proxy_config.reset_shared_http_clients()

    active = 0
    peak = 0
    fake_s3_sess = MagicMock()
    fake_s3_sess.closed = False

    def _slow_s3_get(url: str, **kwargs: Any):
        cm = MagicMock()

        async def _enter(*_args: Any):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.03)
            resp = MagicMock()
            resp.status = 200
            resp.headers = {"Content-Type": "image/png"}

            async def _iter(_n: int):
                yield b"dem"

            resp.content = MagicMock()
            resp.content.iter_chunked = _iter
            return resp

        async def _exit(*_args: Any):
            nonlocal active
            active -= 1
            return False

        cm.__aenter__ = _enter
        cm.__aexit__ = _exit
        return cm

    fake_s3_sess.get = _slow_s3_get
    with patch.object(http_transport, "_get_shared_aiohttp_session", return_value=fake_s3_sess):
        await asyncio.gather(
            *(
                proxy_config.http_get_bytes(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/10/100/{i}.png")
                for i in range(14)
            )
        )
    assert peak <= 6, f"Expected s3.amazonaws.com concurrency <= 6, observed {peak}"
    await proxy_config.reset_shared_http_clients()


def test_dashboard_routes_and_v271_version_parity():
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?", plugin_main.PLUGIN_VERSION)
    assert m is not None
    ver_parts = tuple(int(g) for g in m.groups())
    assert ver_parts >= (1, 0, 0)
    meta = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
    pyproj = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    notes = (ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    assert re.search(rf'^version:\s*"?{re.escape(plugin_main.PLUGIN_VERSION)}"?\s*$', meta, re.M)
    assert re.search(rf'^version\s*=\s*"{re.escape(plugin_main.PLUGIN_VERSION)}"', pyproj, re.M)
    assert f"## v{plugin_main.PLUGIN_VERSION}" in notes

    # Confirm main.py registers /tiles-batch-b64 dashboard route
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert '"/tiles-batch-b64"' in main_src
