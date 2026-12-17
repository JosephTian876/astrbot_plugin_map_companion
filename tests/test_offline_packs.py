"""Comprehensive test suite for 4-Tier Offline Map Engine (v2.4.0).

Covers:
- Tier 0 Natural Earth 110m bundle integrity, size <= 450 KB, Simplified Chinese names, 0 personal lore
- Offline 3D Museum Globe MapLibre style across all 5 themes + 3D extruded buildings for installed packs
- Pure-Python MBTiles serving, TMS Y-flip, gzip Content-Encoding & Cache-Control headers
- Pure-Python PMTiles v3 magic validation, Hilbert tile lookup & RFC 7233 HTTP 206 Range streaming
- City bbox background download, real-time progress, cancel & atomic .part -> .mbtiles rename
- External .pmtiles / .mbtiles mount validation + safe unmount (NEVER deletes host file!)
- Settings persistence (custom offline_packs_dir & offline_auto_fallback) & recommended cities
- Strict OSS license / TOS guard unconditionally rejecting Esri / AMap / Google disk persistence
- Dashboard plugin route parity
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import sqlite3
import tempfile
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.offline_packs import (
    OfflinePackManager,
    PMTilesReader,
    assert_offline_source_allowed,
    parse_byte_range,
    write_pmtiles_v3,
    zxy_to_tile_id,
)
from main import MapCompanionPlugin

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_LORE_RE = re.compile(
    "|".join([
        "\u7ef4\u4e5f\u7eb3",
        "Vi" + "enna",
        "\u91d1\u8272\u5927\u5385",
        "Musik" + "verein",
        "\u4e09\u5f97\u5229",
        "Sun" + "tory",
        "\u51ac\u9a6c",
        "\u548c\u7eb1",
        "ka" + "zusa",
        "\u6709\u6240\u601d",
        "\u897f\u5b89",
        "Xi'" + "an",
        "\u5e1d\u56fd\u9152\u5e97",
        "\u4e2d\u592e\u5496\u5561\u9986",
        "\u8428\u5c14\u8328\u5821",
        "Salz" + "burg",
    ]),
    re.IGNORECASE,
)

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00"
    b"\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _create_sample_mbtiles(
    path: Path,
    *,
    fmt: str = "pbf",
    tiles: dict[tuple[int, int, int], bytes] | None = None,
    name: str = "Test City Pack",
    min_zoom: int = 0,
    max_zoom: int = 14,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
    conn.execute("CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
    meta = [
        ("name", name),
        ("format", fmt),
        ("bounds", "121.2,31.0,121.7,31.5"),
        ("center", "121.47,31.23,12"),
        ("minzoom", str(min_zoom)),
        ("maxzoom", str(max_zoom)),
        ("attribution", "© OpenFreeMap © OpenStreetMap contributors"),
        ("mc_tier", "city_3d" if max_zoom >= 13 else "city_light"),
    ]
    conn.executemany("INSERT INTO metadata VALUES (?, ?)", meta)
    for (z, x, y), data in (tiles or {}).items():
        tms_y = (1 << z) - 1 - y
        conn.execute("INSERT INTO tiles VALUES (?, ?, ?, ?)", (z, x, tms_y, data))
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------------------
# 1. Tier 0 Natural Earth 110m Integrity, Size <= 450 KB & Lore Hygiene
# ---------------------------------------------------------------------------

def test_natural_earth_110m_bundle_integrity_and_size():
    ne_path = REPO_ROOT / "data" / "natural_earth_110m.json"
    assert ne_path.is_file(), "data/natural_earth_110m.json must exist"
    raw_bytes = ne_path.read_bytes()
    assert 50_000 <= len(raw_bytes) <= 450 * 1024, f"Natural Earth bundle size out of range: {len(raw_bytes)} bytes"

    text = raw_bytes.decode("utf-8")
    assert not FORBIDDEN_LORE_RE.search(text), "data/natural_earth_110m.json must contain 0 personal lore"

    data = json.loads(text)
    assert data["type"] == "FeatureCollection"
    assert "Public Domain" in data["metadata"]["license"] or "CC0" in data["metadata"]["license"]
    assert len(data["features"]) >= 170
    # Every country must carry Simplified Chinese name_zh
    assert all(f["properties"].get("name_zh") for f in data["features"])
    assert len(data["land"]["features"]) >= 100
    assert len(data["oceans"]["features"]) >= 12
    assert len(data["cities"]) >= 80
    city_ids = {c["id"] for c in data["cities"]}
    for must_have in ("shanghai", "beijing", "tokyo", "zurich", "singapore", "paris", "london"):
        assert must_have in city_ids, f"Missing expected global city: {must_have}"


# ---------------------------------------------------------------------------
# 2. Pure-Python PMTiles v3 Reader/Writer & Byte Range Math
# ---------------------------------------------------------------------------

def test_pmtiles_v3_roundtrip_hilbert_and_byte_range():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        sample_mvt_0 = gzip.compress(b"\x1a\x08building\x22\x02hi")
        sample_mvt_1 = gzip.compress(b"\x1a\x05water\x22\x03sea")
        pm_path = tmp_path / "sample_city.pmtiles"
        write_pmtiles_v3(
            pm_path,
            {
                (0, 0, 0): sample_mvt_0,
                (1, 1, 0): sample_mvt_1,
                (14, 13720, 6684): sample_mvt_0,
            },
            metadata={"name": "Sample PMTiles City", "attribution": "© Protomaps © OpenStreetMap"},
            tile_type=1,
            tile_compression=2,
            bounds=(121.2, 31.0, 121.7, 31.5),
            center=(121.47, 31.23, 12),
        )

        raw_head = pm_path.read_bytes()[:8]
        assert raw_head == b"PMTiles\x03"

        reader = PMTilesReader(pm_path)
        assert reader.header["spec_version"] == 3
        assert reader.header["is_vector"] is True
        assert reader.header["min_zoom"] == 0
        assert reader.header["max_zoom"] == 14
        meta = reader.read_metadata()
        assert meta["name"] == "Sample PMTiles City"

        t0 = reader.get_tile(0, 0, 0)
        assert t0 is not None
        assert t0[0] == sample_mvt_0
        assert t0[1] == "application/x-protobuf"
        assert t0[2] is True

        t14 = reader.get_tile(14, 13720, 6684)
        assert t14 is not None and t14[0] == sample_mvt_0
        assert reader.get_tile(14, 1, 1) is None

        # Hilbert ID sanity
        assert zxy_to_tile_id(0, 0, 0) == 0
        assert zxy_to_tile_id(1, 0, 0) == 1

        # RFC 7233 Byte-Range parsing
        assert parse_byte_range("bytes=0-126", 1000) == (0, 126)
        assert parse_byte_range("bytes=500-", 1000) == (500, 999)
        assert parse_byte_range("bytes=-64", 1000) == (936, 999)
        with pytest.raises(ValueError):
            parse_byte_range("bytes=2000-3000", 1000)
        with pytest.raises(ValueError):
            parse_byte_range("items=0-10", 1000)


# ---------------------------------------------------------------------------
# 3. Strict OSS License & TOS Guard (Zero Esri / AMap / Google Disk Persistence)
# ---------------------------------------------------------------------------

def test_strict_oss_tos_guard_blocks_commercial_sources():
    # Allowed open sources (licensed Protomaps archives + AWS Terrarium DEM; public OSM & OpenFreeMap blocked)
    with pytest.raises(PermissionError):
        assert_offline_source_allowed("https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf")
    with pytest.raises(PermissionError):
        assert_offline_source_allowed("https://tile.openstreetmap.org/{z}/{x}/{y}.png")
    assert assert_offline_source_allowed("https://build.protomaps.com/20261122.pmtiles")

    # Unconditionally blocked commercial sources (Esri, AMap, Google, Tianditu, Mapbox, random HTTP)
    forbidden_urls = [
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/1/0/0",
        "https://services.arcgisonline.com/arcgis/rest/services/Reference/tile/1/0/0",
        "https://webrd01.is.autonavi.com/appmaptile?x=1&y=1&z=1",
        "https://restapi.amap.com/v3/staticmap",
        "https://tile.googleapis.com/v1/3dtiles/root.json",
        "https://mt0.google.com/vt/lyrs=s&x=0&y=0&z=0",
        "https://t0.tianditu.gov.cn/vec_w/wmts",
        "https://api.mapbox.com/v4/mapbox.streets/0/0/0.mvt",
        "http://tiles.openfreemap.org/planet/0/0/0.pbf",
        "https://evil.example.com/tiles/0/0/0.pbf",
    ]
    for bad in forbidden_urls:
        with pytest.raises(PermissionError):
            assert_offline_source_allowed(bad)


# ---------------------------------------------------------------------------
# 4. Offline 3D Museum Globe MapLibre Style across all 5 Themes + 3D Buildings
# ---------------------------------------------------------------------------

def test_offline_maplibre_style_all_5_themes_and_3d_buildings():
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        svc = MapCompanionService(plugin_root=REPO_ROOT, data_dir=tmp_path, offline_weather_only=True)
        try:
            # Without installed packs: Tier 0 Natural Earth Museum Globe on all 5 themes
            for theme in ("muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"):
                style = svc.offline_packs.build_offline_maplibre_style(theme_id=theme, tile_base_url="/api")
                assert style["version"] == 8
                assert style["projection"] == {"type": "globe"}
                assert style["metadata"]["mc_offline"] is True
                assert style["metadata"]["mc_installed_packs"] == 0
                serialized = json.dumps(style, ensure_ascii=False)
                assert "https://" not in serialized, f"Offline style for {theme} must have 0 external https URLs"
                layer_ids = {l["id"] for l in style["layers"]}
                assert {
                    "offline-ocean-bg",
                    "offline-bathymetry-shelf",
                    "offline-graticule-minor",
                    "offline-graticule-major",
                    "offline-countries-fill",
                    "offline-countries-border",
                    "offline-coastline-stroke",
                    "offline-ocean-labels",
                    "offline-country-labels",
                    "offline-city-labels",
                }.issubset(layer_ids)

            # Install a city_3d MBTiles pack -> style auto-layers vector tiles + 3D fill-extrusion buildings!
            gz_pbf = gzip.compress(b"\x1a\x08building")
            pack_file = svc.offline_packs.storage_dir / "shanghai_city_3d.mbtiles"
            _create_sample_mbtiles(pack_file, fmt="pbf", tiles={(14, 13720, 6684): gz_pbf}, max_zoom=14)

            style_with_pack = svc.offline_packs.build_offline_maplibre_style(theme_id="muji_paper", tile_base_url="/api")
            assert style_with_pack["metadata"]["mc_installed_packs"] == 1
            assert style_with_pack["metadata"]["mc_has_3d_buildings"] is True
            extrusion_layers = [l for l in style_with_pack["layers"] if l.get("type") == "fill-extrusion"]
            assert len(extrusion_layers) >= 1
            assert extrusion_layers[0]["source-layer"] == "building"
            assert "offline/tiles/shanghai_city_3d/{z}/{x}/{y}" in json.dumps(style_with_pack["sources"])
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 5. End-to-End HTTP Server Tests: MBTiles, PMTiles Range 206, Download, Cancel, Mount/Unmount, Settings
# ---------------------------------------------------------------------------

def test_custom_directory_never_takes_ownership_of_existing_archives(tmp_path: Path):

    manager = OfflinePackManager(plugin_root=REPO_ROOT, data_dir=tmp_path, storage=None, config={})
    folder = tmp_path / "existing"
    source = _create_sample_mbtiles(folder / "personal.mbtiles", tiles={(0, 0, 0): b"one"})
    probe = folder / ".mc_write_probe"
    probe.write_bytes(b"reserved")
    original = source.read_bytes()
    manager.update_settings({"offline_packs_dir": str(folder)})
    assert probe.read_bytes() == b"reserved"
    detected, = manager.list_installed_packs()
    assert not detected["managed"]
    mounted = manager.mount_local_pack(str(source))
    assert len(manager.list_installed_packs()) == 1
    assert manager.delete_or_unmount_pack(mounted["pack_id"])["file_preserved"]
    assert not manager.list_installed_packs()
    assert source.read_bytes() == original


def test_directory_switch_and_external_replacement_bypass_no_ownership_checks(tmp_path: Path):
    from unittest.mock import patch
    from core.storage import MapStorage

    storage = MapStorage(tmp_path / "world.sqlite3")
    options = dict(plugin_root=REPO_ROOT, data_dir=tmp_path, storage=storage, config={})
    manager = OfflinePackManager(**options)
    try:
        first, second = tmp_path / "first", tmp_path / "second"
        target = first / "same.mbtiles"
        stage = _create_sample_mbtiles(first / "stage.part", tiles={(0, 0, 0): b"one"})
        _create_sample_mbtiles(second / "same.mbtiles", tiles={(0, 0, 0): b"two"})
        manager.update_settings({"offline_packs_dir": str(first)})
        manager._publish_pack(stage, target)
        manager = OfflinePackManager(**options)
        row, = manager.list_installed_packs()
        assert row["managed"]
        with patch.object(manager, "_inspect_uncached", side_effect=AssertionError):
            for _ in range(12):
                assert manager.get_tile("same", 0, 0, 0)[0] == b"one"
                assert manager.list_installed_packs() == [row]
        manager.update_settings({"offline_packs_dir": str(second)})
        assert manager.get_tile("same", 0, 0, 0)[0] == b"two"
        assert manager.list_installed_packs()[0]["content_version"] != row["content_version"]
        manager.update_settings({"offline_packs_dir": str(first)})
        copy = _create_sample_mbtiles(first / "copy.part", tiles={(0, 0, 0): b"three"})
        with pytest.raises(FileExistsError):
            manager._publish_pack(copy, target)
        copy.replace(target)
        original = target.read_bytes()
        assert manager.delete_or_unmount_pack("same")["file_preserved"]
        assert target.read_bytes() == original
    finally:
        storage.close()


@pytest.mark.asyncio
async def test_region_download_resumes_only_matching_source_and_never_implies_routes(tmp_path: Path, monkeypatch):
    from core.storage import MapStorage

    storage = MapStorage(tmp_path / "world.sqlite3")
    options = dict(plugin_root=REPO_ROOT, data_dir=tmp_path, storage=storage, config={}, allow_localhost_download=True)
    manager = OfflinePackManager(**options)
    request = dict(tier="city_light", city_id="same", bbox=[10, 10, 11, 11], min_zoom=0, max_zoom=1,
                   source_url="http://127.0.0.1:12344/mock/{z}/{x}/{y}")
    calls = []

    async def fetch(url, **kwargs):
        calls.append(url)
        return (500, b"", "") if 2 <= len(calls) <= 4 else (200, b"data", "application/x-protobuf")

    monkeypatch.setattr("core.offline_packs.http_get_bytes", fetch)
    try:
        with pytest.raises(ValueError):
            manager.start_download({**request, "include_cached_routes": "false"})
        task = manager.start_download(request)
        await manager._tasks[task["job_id"]]
        assert manager._jobs[task["job_id"]]["status"] == "failed"
        assert not manager.list_installed_packs()
        manager = OfflinePackManager(**options)
        initial = len(calls)
        next_job = manager.start_download(request)
        await manager._tasks[next_job["job_id"]]
        assert len(calls) - initial == 1
        assert manager._jobs[next_job["job_id"]]["status"] == "completed"
        changed = manager.start_download({**request, "bbox": [30, 30, 31, 31]})
        assert changed["fingerprint"] != task["fingerprint"]
        await manager._tasks[changed["job_id"]]
        for pack in manager.list_installed_packs():
            db = sqlite3.connect(pack["file_path"])
            try:
                assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='cached_routes'").fetchone()
            finally:
                db.close()
    finally:
        storage.close()


def test_offline_packs_http_api_end_to_end():
    asyncio.run(_run_offline_packs_http_api_end_to_end())


async def _run_offline_packs_http_api_end_to_end():
    td_ctx = tempfile.TemporaryDirectory()
    tmp_path = Path(td_ctx.name)
    data_dir = tmp_path / "plugin_data"
    external_dir = tmp_path / "user_external_maps"
    custom_store_dir = tmp_path / "d_drive_offline_maps"
    external_dir.mkdir(parents=True, exist_ok=True)

    # Create external PMTiles v3 & MBTiles archives outside storage_dir
    gz_mvt = gzip.compress(b"\x1a\x08building\x22\x04test")
    ext_pmtiles = write_pmtiles_v3(
        external_dir / "planet_sample.pmtiles",
        {(0, 0, 0): gz_mvt, (12, 3430, 1671): gz_mvt},
        metadata={"name": "External Planet PMTiles", "attribution": "© Protomaps"},
        tile_type=1,
        tile_compression=2,
        bounds=(-180.0, -85.0, 180.0, 85.0),
    )
    ext_mbtiles = _create_sample_mbtiles(
        external_dir / "raster_sample.mbtiles",
        fmt="png",
        tiles={(2, 3, 1): TINY_PNG},
        name="External Raster MBTiles",
        min_zoom=0,
        max_zoom=2,
    )
    bad_txt = external_dir / "not_a_map.txt"
    bad_txt.write_text("hello world", encoding="utf-8")
    bad_pm = external_dir / "corrupt.pmtiles"
    bad_pm.write_bytes(b"NOT_PMTILES_HEADER" * 20)
    bad_db = external_dir / "random_app.mbtiles"
    c = sqlite3.connect(str(bad_db))
    c.execute("CREATE TABLE users (id INTEGER)")
    c.commit()
    c.close()

    # Start mocked open tile server for deterministic download & cancel tests
    slow_mode = {"delay": 0.0}

    async def mock_tile_handler(request: web.Request) -> web.Response:
        if slow_mode["delay"] > 0:
            await asyncio.sleep(slow_mode["delay"])
        z = request.match_info["z"]
        x = request.match_info["x"]
        y = request.match_info["y"]
        payload = gzip.compress(f"mvt-{z}-{x}-{y}".encode("utf-8"))
        return web.Response(body=payload, content_type="application/x-protobuf")

    mock_app = web.Application()
    mock_app.router.add_get("/open-tiles/{z}/{x}/{y}.pbf", mock_tile_handler)
    mock_runner = web.AppRunner(mock_app)
    await mock_runner.setup()
    mock_site = web.TCPSite(mock_runner, "127.0.0.1", 0)
    await mock_site.start()
    mock_port = mock_site._server.sockets[0].getsockname()[1]
    mock_tpl = f"http://127.0.0.1:{mock_port}/open-tiles/{{z}}/{{x}}/{{y}}.pbf"

    service = MapCompanionService(
        plugin_root=REPO_ROOT,
        data_dir=data_dir,
        config={"user_home_city": "上海", "user_home_lat": 31.2304, "user_home_lng": 121.4737},
        offline_weather_only=True,
    )
    service.offline_packs.allow_localhost_download = True
    server = MapWebServer(service, host="127.0.0.1", port=0)
    runner = web.AppRunner(server.app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"

    try:
        async with aiohttp.ClientSession() as cli:
            # 1. GET /api/offline/packs initial state & auto-recommended cities
            async with cli.get(f"{base}/api/offline/packs") as r:
                assert r.status == 200
                body = (await r.json())["data"]
                assert body["offline_auto_fallback"] is True
                assert body["natural_earth"]["available"] is True
                assert body["natural_earth"]["size_bytes"] <= 450 * 1024
                rec_names = [c["name"] for c in body["recommended_cities"]]
                assert "上海" in rec_names
                assert len(body["tiers"]) >= 4

            # 2. POST /api/offline/settings (custom D-drive-like storage_dir + toggle fallback)
            async with cli.post(
                f"{base}/api/offline/settings",
                json={"offline_packs_dir": str(custom_store_dir), "offline_auto_fallback": False},
            ) as r:
                assert r.status == 200
                sdata = (await r.json())["data"]
                assert Path(sdata["storage_dir"]).resolve() == custom_store_dir.resolve()
                assert sdata["offline_auto_fallback"] is False

            # Restore auto_fallback=True
            async with cli.post(f"{base}/api/offline/settings", json={"offline_auto_fallback": True}) as r:
                assert r.status == 200

            # 3. Reject arbitrary / corrupt files on mount
            for bad_path in (bad_txt, bad_pm, bad_db):
                async with cli.post(f"{base}/api/offline/packs/mount", json={"path": str(bad_path)}) as r:
                    assert r.status == 400, f"Should reject invalid file {bad_path.name}"

            # 4. Mount valid external PMTiles v3 & MBTiles
            async with cli.post(f"{base}/api/offline/packs/mount", json={"path": str(ext_pmtiles)}) as r:
                assert r.status == 200
                pm_info = (await r.json())["data"]
                assert pm_info["kind"] == "pmtiles"
                assert pm_info["external"] is True
                assert pm_info["managed"] is False
                pm_pack_id = pm_info["pack_id"]

            async with cli.post(f"{base}/api/offline/packs/mount", json={"path": str(ext_mbtiles)}) as r:
                assert r.status == 200
                mb_info = (await r.json())["data"]
                assert mb_info["kind"] == "mbtiles"
                assert mb_info["external"] is True
                mb_pack_id = mb_info["pack_id"]

            # 5. Serve tiles from mounted PMTiles (gzip MVT) & MBTiles (PNG raster)
            tile_url = f"{base}/api/offline/tiles/{pm_pack_id}/0/0/0"
            async with cli.get(tile_url, auto_decompress=False) as r:
                assert r.status == 200
                assert "no-cache" in r.headers["Cache-Control"]
                assert await r.read() == gz_mvt
            async with cli.get(tile_url + "?v=old", auto_decompress=False) as r:
                assert r.status == 204
                assert "no-store" in r.headers["Cache-Control"]
            async with cli.get(tile_url + "?v=" + pm_info["content_version"], auto_decompress=False) as r:
                assert r.status == 200
                assert r.headers.get("Content-Encoding") == "gzip"
                assert "max-age=604800" in (r.headers.get("Cache-Control") or "")
                assert await r.read() == gz_mvt

            async with cli.get(f"{base}/api/offline/tiles/{mb_pack_id}/2/3/1") as r:
                assert r.status == 200
                assert r.headers.get("Content-Encoding") is None
                assert r.content_type == "image/png"
                assert await r.read() == TINY_PNG

            # Missing tile returns 204 cleanly
            async with cli.get(f"{base}/api/offline/tiles/{mb_pack_id}/2/0/0") as r:
                assert r.status == 204

            # Bridge base64 tile endpoint
            async with cli.get(f"{base}/api/offline/tiles-b64/{pm_pack_id}/0/0/0") as r:
                assert r.status == 200
                b64_data = (await r.json())["data"]
                assert b64_data["is_gzip"] is True
                assert len(b64_data["base64"]) > 8

            # 6. PMTiles v3 HEAD + RFC 7233 HTTP 206 Range Streaming
            expected_size = ext_pmtiles.stat().st_size
            async with cli.head(f"{base}/api/offline/pmtiles/{pm_pack_id}") as r:
                assert r.status == 200
                assert r.headers.get("Accept-Ranges") == "bytes"
                assert int(r.headers.get("Content-Length") or 0) == expected_size

            async with cli.get(f"{base}/api/offline/pmtiles/{pm_pack_id}", headers={"Range": "bytes=0-126"}) as r:
                assert r.status == 206
                assert r.headers.get("Content-Range") == f"bytes 0-126/{expected_size}"
                assert r.headers.get("Accept-Ranges") == "bytes"
                chunk = await r.read()
                assert len(chunk) == 127
                assert chunk[:8] == b"PMTiles\x03"

            async with cli.get(f"{base}/api/offline/pmtiles/{pm_pack_id}", headers={"Range": "bytes=999999-1000000"}) as r:
                assert r.status == 416

            # 7. Safe Unmount of external files (NEVER delete host files on disk!)
            async with cli.delete(f"{base}/api/offline/packs/{pm_pack_id}") as r:
                assert r.status == 200
                del_res = (await r.json())["data"]
                assert del_res["unmounted"] is True
                assert del_res["deleted"] is False
                assert del_res["file_preserved"] is True
            assert ext_pmtiles.is_file(), "External PMTiles host file MUST NOT be deleted on unmount!"

            async with cli.post(f"{base}/api/offline/packs/delete", json={"pack_id": mb_pack_id}) as r:
                assert r.status == 200
                del_res2 = (await r.json())["data"]
                assert del_res2["unmounted"] is True
                assert del_res2["file_preserved"] is True
            assert ext_mbtiles.is_file(), "External MBTiles host file MUST NOT be deleted on unmount!"

            # 8. Strict TOS rejection on commercial download attempt
            async with cli.post(
                f"{base}/api/offline/packs/download",
                json={
                    "tier": "city_light",
                    "city_name": "上海",
                    "source_url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                },
            ) as r:
                assert r.status == 403

            # 9. City bbox background download -> progress -> atomic .part -> .mbtiles -> tile serve -> delete
            async with cli.post(
                f"{base}/api/offline/packs/download",
                json={
                    "tier": "city_3d",
                    "city_id": "shanghai_test",
                    "city_name": "上海",
                    "bbox": [121.45, 31.22, 121.49, 31.25],
                    "min_zoom": 0,
                    "max_zoom": 3,
                    "source_url": mock_tpl,
                },
            ) as r:
                assert r.status == 200
                job = (await r.json())["data"]
                dl_pack_id = job["pack_id"]

            # Wait for completion
            completed_job = None
            for _ in range(80):
                async with cli.get(f"{base}/api/offline/packs") as r:
                    st = (await r.json())["data"]
                    found = next((j for j in st["active_jobs"] if j["job_id"] == job["job_id"]), None)
                    if found and found["status"] == "completed":
                        completed_job = found
                        break
                await asyncio.sleep(0.05)

            assert completed_job is not None, "Download job did not complete in time"
            assert completed_job["tiles_done"] == completed_job["tiles_total"]
            assert completed_job["tiles_total"] >= 4
            assert completed_job["percent"] == 100.0
            final_mbtiles = custom_store_dir / f"{dl_pack_id}.mbtiles"
            assert final_mbtiles.is_file()
            assert not (custom_store_dir / f"{dl_pack_id}.mbtiles.part").exists()

            # Serve tile directly from freshly downloaded pack
            async with cli.get(f"{base}/api/offline/tiles/{dl_pack_id}/0/0/0", auto_decompress=False) as r:
                assert r.status == 200
                assert r.headers.get("Content-Encoding") == "gzip"
                assert gzip.decompress(await r.read()) == b"mvt-0-0-0"

            # Offline style now includes this managed pack
            async with cli.get(f"{base}/api/offline/style/muji_paper") as r:
                assert r.status == 200
                st_doc = await r.json()
                assert st_doc["metadata"]["mc_installed_packs"] == 1

            # Delete managed pack removes file cleanly
            async with cli.delete(f"{base}/api/offline/packs/{dl_pack_id}") as r:
                assert r.status == 200
                dres = (await r.json())["data"]
                assert dres["deleted"] is True
            assert not final_mbtiles.exists()

            # 10. Download cancel test (slow mock server)
            slow_mode["delay"] = 0.25
            async with cli.post(
                f"{base}/api/offline/packs/download",
                json={
                    "tier": "global_base",
                    "min_zoom": 0,
                    "max_zoom": 3,
                    "source_url": mock_tpl,
                },
            ) as r:
                assert r.status == 200
                cjob = (await r.json())["data"]

            await asyncio.sleep(0.08)
            async with cli.post(f"{base}/api/offline/packs/cancel", json={"job_id": cjob["job_id"]}) as r:
                assert r.status == 200
                cres = (await r.json())["data"]
                assert cres["status"] == "cancelled"
            assert not (custom_store_dir / f"{cjob['pack_id']}.mbtiles").exists()
            assert not (custom_store_dir / f"{cjob['pack_id']}.mbtiles.part").exists()

            # 11. Offline glyphs & natural-earth endpoints
            async with cli.get(f"{base}/api/offline/glyphs/Noto/0-255.pbf") as r:
                assert r.status == 200
            async with cli.get(f"{base}/api/offline/natural-earth") as r:
                assert r.status == 200
                ne_doc = await r.json()
                assert len(ne_doc["features"]) >= 170
    finally:
        await service.stop_background_loop()
        await runner.cleanup()
        await mock_runner.cleanup()
        service.close()
        td_ctx.cleanup()


# ---------------------------------------------------------------------------
# 6. Dashboard Route Parity Check
# ---------------------------------------------------------------------------

def test_dashboard_registers_all_offline_routes():
    registered: list[tuple[str, list[str]]] = []

    class DummyContext:
        def register_web_api(self, path, handler, methods, desc):
            registered.append((path, list(methods)))

    plugin = MapCompanionPlugin(context=DummyContext(), config={"enable_standalone_server": False})
    try:
        paths = {p for p, _m in registered}
        for expected in (
            "/astrbot_plugin_map_companion/page/offline/packs",
            "/astrbot_plugin_map_companion/page/offline/cities",
            "/astrbot_plugin_map_companion/page/offline/packs/download",
            "/astrbot_plugin_map_companion/page/offline/packs/cancel",
            "/astrbot_plugin_map_companion/page/offline/packs/mount",
            "/astrbot_plugin_map_companion/page/offline/packs/delete",
            "/astrbot_plugin_map_companion/page/offline/packs/<pack_id>",
            "/astrbot_plugin_map_companion/page/offline/settings",
            "/astrbot_plugin_map_companion/page/offline/natural-earth",
            "/astrbot_plugin_map_companion/page/offline/style/<theme>",
            "/astrbot_plugin_map_companion/page/offline/tiles/<pack_id>/<z>/<x>/<y>",
            "/astrbot_plugin_map_companion/page/offline/tiles-b64/<pack_id>/<z>/<x>/<y>",
            "/astrbot_plugin_map_companion/page/offline/pmtiles/<pack_id>",
            "/astrbot_plugin_map_companion/page/offline/glyphs/<fontstack>/<glyph_range>",
        ):
            assert expected in paths, f"Missing Dashboard offline route: {expected}"
    finally:
        plugin.service.close()
