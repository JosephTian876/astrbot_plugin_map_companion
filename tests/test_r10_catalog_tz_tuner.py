"""Focused regression tests for R10-06, R10-07, R10-10 and R10-13 backend boundaries."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfoNotFoundError

import pytest

from core import offline_packs as packs_mod
from core import weather_service
from core.expansion_hub import ExpansionPackHub, GEOCODER_PACK_ID
from core.geo_gateway import GeoGateway
from core.map_service import MapCompanionService
from core.offline_geocoder import OfflineGeocoderPack
from core.performance_tuner import PROFILE_META_BY_ID, _CONCRETE_BASELINES
from core.storage import MapStorage
from transport.handlers_core import performance_tuning_reset, performance_tuning_update
from transport.handlers_indoor import h_offline_pmtiles
from transport.http_core import NeutralRequest, RouterContext


def _req(
    *,
    method: str = "GET",
    path_params: dict | None = None,
    query: dict | None = None,
    json_body: dict | None = None,
) -> NeutralRequest:
    async def _load_json():
        return dict(json_body or {})

    return NeutralRequest(
        transport="standalone",
        method=method,
        path_params=path_params,
        query=query,
        json_loader=_load_json if json_body is not None else None,
    )


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_mbtiles(
    path: Path,
    *,
    tiles: dict[tuple[int, int, int], bytes] | None = None,
    dem_tiles: dict[tuple[int, int, int], bytes] | None = None,
    fmt: str = "pbf",
    min_zoom: int | None = None,
    max_zoom: int | None = None,
    attribution: str | None = None,
    name: str = "Sample Archive",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
        db.execute(
            "CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)"
        )
        meta: list[tuple[str, str]] = [("name", name), ("format", fmt)]
        if min_zoom is not None:
            meta.append(("minzoom", str(min_zoom)))
        if max_zoom is not None:
            meta.append(("maxzoom", str(max_zoom)))
        if attribution is not None:
            meta.append(("attribution", attribution))
        db.executemany("INSERT INTO metadata VALUES (?, ?)", meta)
        for (z, x, y), data in (tiles or {}).items():
            tms_y = (1 << z) - 1 - y
            db.execute("INSERT INTO tiles VALUES (?, ?, ?, ?)", (z, x, tms_y, data))
        if dem_tiles is not None:
            db.execute(
                "CREATE TABLE dem_tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)"
            )
            for (z, x, y), data in dem_tiles.items():
                tms_y = (1 << z) - 1 - y
                db.execute("INSERT INTO dem_tiles VALUES (?, ?, ?, ?)", (z, x, tms_y, data))
    return path


def _make_pmtiles(path: Path, *, payload: bytes = b"pmtile-v3-bytes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    packs_mod.write_pmtiles_v3(
        path,
        tiles={(0, 0, 0): payload},
        tile_type=1,
        tile_compression=1,
        metadata={"name": "Sample PMTiles", "attribution": "© Local Test PMTiles"},
    )
    return path


# ---------------------------------------------------------------------------
# R10-06: Cross-format switching, PMTiles versioning & directory outage safety
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_r10_06_cross_format_directory_switch_and_pmtiles_version(tmp_path: Path):
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    _make_pmtiles(dir_a / "same.pmtiles", payload=b"pmtiles-dir-a")
    _make_mbtiles(dir_b / "same.mbtiles", tiles={(0, 0, 0): b"mbtiles-dir-b"}, min_zoom=0, max_zoom=4)

    mgr = packs_mod.OfflinePackManager(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        storage=None,
        config={"offline_packs_dir": str(dir_a)},
    )
    listed_a = mgr.list_installed_packs()
    assert len(listed_a) == 1
    pack_a = listed_a[0]
    assert pack_a["pack_id"] == "same"
    assert pack_a["kind"] == "pmtiles"
    assert pack_a["cached_route_count"] == 0
    assert pack_a["has_dem"] is False
    ver_a = pack_a["content_version"]
    assert ver_a
    assert mgr.get_tile("same", 0, 0, 0, version=ver_a)[0] == b"pmtiles-dir-a"
    assert "same" in mgr._pmtiles_readers and "same" not in mgr._mbtiles_readers

    # HTTP route checks: unversioned uses no-cache, versioned uses immutable-window, stale rejected
    ctx = RouterContext(SimpleNamespace(service=SimpleNamespace(offline_packs=mgr)))
    req_unversioned = _req(method="HEAD", path_params={"pack_id": "same"})
    res_unversioned = await h_offline_pmtiles(ctx, req_unversioned)
    assert res_unversioned.status == 200
    assert "no-cache" in res_unversioned.headers.get("Cache-Control", "")

    req_versioned = _req(method="HEAD", path_params={"pack_id": "same"}, query={"v": ver_a})
    res_versioned = await h_offline_pmtiles(ctx, req_versioned)
    assert res_versioned.status == 200
    assert "max-age=604800" in res_versioned.headers.get("Cache-Control", "")

    req_stale = _req(method="HEAD", path_params={"pack_id": "same"}, query={"v": "00000000000000000000"})
    res_stale = await h_offline_pmtiles(ctx, req_stale)
    assert res_stale.status == 404
    assert "no-store" in res_stale.headers.get("Cache-Control", "")

    # Switch directory to dir_b where same pack_id is now MBTiles
    mgr.update_settings({"offline_packs_dir": str(dir_b)})
    listed_b = mgr.list_installed_packs()
    assert len(listed_b) == 1
    assert listed_b[0]["kind"] == "mbtiles"
    ver_b = listed_b[0]["content_version"]
    assert ver_b != ver_a
    assert "same" in mgr._mbtiles_readers and "same" not in mgr._pmtiles_readers
    assert mgr.get_tile("same", 0, 0, 0, version=ver_b)[0] == b"mbtiles-dir-b"
    with pytest.raises(FileNotFoundError):
        mgr.get_tile("same", 0, 0, 0, version=ver_a)
    with pytest.raises(ValueError):
        mgr.get_pmtiles_file("same")

    # Switch back to dir_a (MBTiles -> PMTiles)
    mgr.update_settings({"offline_packs_dir": str(dir_a)})
    assert mgr.get_tile("same", 0, 0, 0)[0] == b"pmtiles-dir-a"
    assert "same" in mgr._pmtiles_readers and "same" not in mgr._mbtiles_readers
    assert mgr.get_pmtiles_file("same", version=ver_a).resolve() == (dir_a / "same.pmtiles").resolve()


def test_r10_06_directory_outage_and_corrupt_replace_keep_confirmed_snapshot(tmp_path: Path, monkeypatch):
    mgr = packs_mod.OfflinePackManager(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        storage=None,
        config={},
    )
    good = _make_mbtiles(mgr.storage_dir / "same.mbtiles", tiles={(0, 0, 0): b"confirmed-v1"}, min_zoom=0, max_zoom=3)
    initial = mgr.list_installed_packs()
    assert len(initial) == 1
    assert mgr.get_tile("same", 0, 0, 0)[0] == b"confirmed-v1"

    # Simulate directory listing outage (e.g. disconnected volume / transient OSError)
    def broken_scan():
        raise OSError("transient disk outage")

    monkeypatch.setattr(mgr, "_scan_catalog", broken_scan)
    monkeypatch.setattr(mgr, "_directory_stamp", ("force-rescan",))
    fallback = mgr.list_installed_packs()
    assert len(fallback) == 1 and fallback[0]["pack_id"] == "same"
    assert "same" in mgr._mbtiles_readers

    # Restore directory and verify failed settings save keeps old directory & snapshot
    monkeypatch.undo()
    other_dir = tmp_path / "other_dir"
    _make_mbtiles(other_dir / "other.mbtiles", tiles={(0, 0, 0): b"other"}, min_zoom=0, max_zoom=2)
    monkeypatch.setattr(mgr, "_save_setting", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("db locked")))
    with pytest.raises(RuntimeError):
        mgr.update_settings({"offline_packs_dir": str(other_dir)})
    assert mgr.storage_dir == good.parent
    assert mgr.get_tile("same", 0, 0, 0)[0] == b"confirmed-v1"

    # Failed inspection of a corrupt replacement must not destroy existing cached reader before commit
    monkeypatch.undo()
    corrupt_target = tmp_path / "broken.mbtiles"
    corrupt_target.write_bytes(b"not-a-sqlite-file" * 10)
    with pytest.raises(ValueError):
        mgr._inspect_pack_file(corrupt_target, pack_id="same", managed=False)
    assert "same" in mgr._mbtiles_readers
    assert mgr.get_tile("same", 0, 0, 0)[0] == b"confirmed-v1"


# ---------------------------------------------------------------------------
# R10-07: Installed vs usable separation, neutral attribution, zero-zoom & DEM
# ---------------------------------------------------------------------------


def test_r10_07_installed_vs_usable_neutral_attribution_and_zoom_bounds(tmp_path: Path):
    mgr = packs_mod.OfflinePackManager(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        storage=None,
        config={},
    )
    # 1. Empty MBTiles (valid schema, 0 tiles, 0 DEM) -> installed but usable=False
    empty_path = _make_mbtiles(mgr.storage_dir / "empty_pack.mbtiles", tiles={}, min_zoom=0, max_zoom=0)
    # 2. Neutral default attribution when archive omits attribution metadata
    zero_path = _make_mbtiles(
        mgr.storage_dir / "z0_only.mbtiles",
        tiles={(0, 0, 0): b"z0-tile"},
        min_zoom=0,
        max_zoom=0,
        attribution=None,
    )
    # 3. High-res raster-only archive -> raises mc_max_zoom above 10.0
    _make_mbtiles(
        mgr.storage_dir / "raster_hi.mbtiles",
        tiles={(15, 0, 0): b"\x89PNG\r\n\x1a\n" + b"\x00" * 16},
        fmt="png",
        min_zoom=0,
        max_zoom=15,
        attribution="© Custom Raster Provider",
    )
    # 4. DEM-only archive at z0
    _make_mbtiles(
        mgr.storage_dir / "dem_z0.mbtiles",
        tiles={},
        dem_tiles={(0, 0, 0): b"\x89PNG\r\n\x1a\n" + b"\x00" * 16},
        min_zoom=0,
        max_zoom=0,
    )

    # Mount then remove external file to verify missing external pack reports usable=False
    ext_file = _make_mbtiles(tmp_path / "ext_temp.mbtiles", tiles={(0, 0, 0): b"ext"}, min_zoom=0, max_zoom=1)
    mounted = mgr.mount_local_pack(str(ext_file))
    ext_file.unlink()

    packs = {p["pack_id"]: p for p in mgr.list_installed_packs()}
    assert empty_path.is_file() and zero_path.is_file()
    assert packs["empty_pack"]["usable"] is False
    assert packs["empty_pack"]["unavailable_reason"] == "empty_archive"
    assert packs["z0_only"]["usable"] is True
    assert packs["z0_only"]["min_zoom"] == 0 and packs["z0_only"]["max_zoom"] == 0
    assert "OpenFreeMap" not in packs["z0_only"]["attribution"]
    assert packs["raster_hi"]["usable"] is True
    assert packs["raster_hi"]["attribution"] == "© Custom Raster Provider"
    assert packs["dem_z0"]["usable"] is True
    assert packs["dem_z0"]["has_dem"] is True
    assert packs[mounted["pack_id"]]["status"] == "missing"
    assert packs[mounted["pack_id"]]["usable"] is False
    assert packs[mounted["pack_id"]]["unavailable_reason"] == "file_missing"

    style = mgr.build_offline_maplibre_style(tile_base_url="/api")
    assert style["metadata"]["mc_max_zoom"] > 10.0
    assert style["metadata"]["mc_has_terrain"] is True
    assert style["sources"]["world-terrain-dem"]["minzoom"] == 0
    assert style["sources"]["world-terrain-dem"]["maxzoom"] == 0
    # Empty pack is never added as a tile source
    assert all("empty_pack" not in str(src.get("tiles", "")) for src in style["sources"].values())

    # ExpansionPackHub with README-only folder -> installed=True, usable=False, capability False
    hub = ExpansionPackHub(data_dir=tmp_path / "data", offline_packs=mgr)
    readme_only = hub.packs_dir / GEOCODER_PACK_ID
    readme_only.mkdir(parents=True, exist_ok=True)
    (readme_only / "README.txt").write_text("placeholder", encoding="utf-8")
    cat = {p["pack_id"]: p for p in hub.list_catalog()["packs"]}
    assert cat[GEOCODER_PACK_ID]["installed"] is True
    assert cat[GEOCODER_PACK_ID]["usable"] is False
    assert cat[GEOCODER_PACK_ID]["unavailable_reason"] == "missing_or_invalid_geocoder"
    caps = hub.get_capabilities()["capabilities"]
    assert caps["offline_bilingual_geocoder"] is False
    assert caps["offline_geo_hd_terrain"] is True
    assert caps["offline_regional_routing"] is False


# ---------------------------------------------------------------------------
# R10-10: Timezone validation, mobile fallback, cross-source dedup & aliases
# ---------------------------------------------------------------------------


def test_r10_10_timezone_validation_and_phone_fallback(monkeypatch):
    assert weather_service.is_valid_timezone("Asia/Tokyo") is True
    assert weather_service.is_valid_timezone("Europe/Zurich") is True
    assert weather_service.is_valid_timezone("Invalid/Mars") is False
    assert weather_service.is_valid_timezone("UTC+99") is False
    assert weather_service.is_valid_timezone("") is False

    # Even without system tzdata, fallback IANA zones remain valid while bogus strings stay invalid
    def no_tzdata(_name: str):
        raise ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(weather_service, "ZoneInfo", no_tzdata)
    assert weather_service.is_valid_timezone("Europe/Zurich") is True
    assert weather_service.is_valid_timezone("Invalid/Mars") is False
    monkeypatch.undo()

    # Invalid device timezone must NOT block a valid location timezone
    live_mixed = {
        "device": {"timezone": "Invalid/Mars"},
        "location": {"timezone": "Europe/Zurich"},
    }
    assert MapCompanionService._resolve_live_user_timezone(live_mixed, "Asia/Shanghai") == "Europe/Zurich"

    # Both invalid -> falls back cleanly to static fallback timezone
    live_both_bad = {
        "device": {"timezone": "Invalid/Mars"},
        "location": {"timezone": "Not/A_Zone"},
    }
    assert MapCompanionService._resolve_live_user_timezone(live_both_bad, "Asia/Tokyo") == "Asia/Tokyo"


@pytest.mark.asyncio
async def test_r10_10_cross_source_dedup_same_name_diff_lng_and_timezone_metadata(tmp_path: Path, monkeypatch):
    # Build miniature offline geocoder SQLite WITHOUT FTS5 table to verify LIKE fallback + 3 languages
    pack_dir = tmp_path / "packs" / GEOCODER_PACK_ID / "geocoder"
    pack_dir.mkdir(parents=True, exist_ok=True)
    db_path = pack_dir / "geocoder.sqlite3"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            """CREATE TABLE places (
                geonameid INTEGER PRIMARY KEY, name TEXT, zh_name TEXT, ja_name TEXT,
                asciiname TEXT, lat REAL, lon REAL, feature_code TEXT, country_code TEXT,
                population INTEGER, timezone TEXT
            )"""
        )
        db.execute("CREATE TABLE countries (iso TEXT PRIMARY KEY, country TEXT)")
        db.executemany("INSERT INTO countries VALUES (?, ?)", [("CH", "瑞士"), ("JP", "日本"), ("US", "美国"), ("CN", "中国")])
        db.executemany(
            "INSERT INTO places VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (2657896, "Zürich", "苏黎世", "チューリッヒ", "Zurich", 47.3769, 8.5417, "PPLA", "CH", 400000, "Europe/Zurich"),
                (1850147, "Tokyo", "东京", "東京", "Tokyo", 35.6762, 139.6503, "PPLC", "JP", 9700000, "Asia/Tokyo"),
                (1000001, "Springfield", "斯普林菲尔德", "", "Springfield", 39.7817, -89.6501, "PPLA", "US", 115000, "America/Chicago"),
                (1000002, "Springfield", "斯普林菲尔德", "", "Springfield", 39.7817, -72.5898, "PPL", "US", 155000, "America/New_York"),
                (1000003, "Jinshi", "津市", "", "Jinshi", 29.6220, 111.8770, "PPL", "CN", 250000, "Asia/Shanghai"),
            ],
        )

    geocoder = OfflineGeocoderPack(tmp_path / "packs")
    storage = MapStorage(tmp_path / "map.sqlite3")
    gw = GeoGateway(storage=storage, config={})
    gw.offline_geocoder = geocoder
    try:
        # 1. Two-character city ending in '市' (津市) must NOT be stripped to '津'
        jinshi_hits = await gw.search_poi("津市", mode="city", purpose="suggest")
        assert any(h["name"] == "津市" for h in jinshi_hits)

        # 2. Foreign alias (Japanese katakana) works even without FTS5 table
        ja_hits = await gw.search_poi("チューリッヒ", mode="city", purpose="suggest")
        assert ja_hits and ja_hits[0]["name"] == "苏黎世"
        assert ja_hits[0]["timezone"] == "Europe/Zurich"
        assert ja_hits[0]["timezone_known"] is True
        assert ja_hits[0]["timezone_source"] == "geocoder"

        # 3. Same name & latitude but different longitude -> BOTH kept
        spring_hits = await gw.search_poi("Springfield", mode="city", purpose="suggest")
        assert len([h for h in spring_hits if h["name"] == "斯普林菲尔德"]) == 2

        # 4. Cross-source Tokyo (city_atlas + offline_geocoder_pack) deduplicates cleanly into 1 entry
        tokyo_hits = await gw.search_poi("东京", mode="city", purpose="suggest")
        tokyo_exact = [h for h in tokyo_hits if h["name"] == "东京"]
        assert len(tokyo_exact) == 1
        assert tokyo_exact[0]["timezone"] == "Asia/Tokyo"
        assert tokyo_exact[0]["timezone_known"] is True
        assert tokyo_exact[0]["timezone_source"] in ("preset", "geocoder")

        # 5. Global online candidates (Nominatim / Photon) report timezone_known=False & timezone_source='unknown'
        async def fake_probe_proxy(*_a, **_kw):
            return True

        async def fake_nominatim(*_a, **_kw):
            return [{
                "source": "nominatim", "name": "Reykjavik", "city": "Reykjavik", "region": "Iceland",
                "kind": "city", "lat": 64.1466, "lng": -21.9426,
                "timezone": "", "timezone_known": False, "timezone_source": "unknown",
                "indoor_or_outdoor": "outdoor",
            }]

        monkeypatch.setattr(gw, "probe_proxy", fake_probe_proxy)
        monkeypatch.setattr(gw, "_search_nominatim", fake_nominatim)
        monkeypatch.setattr(gw, "_search_photon", lambda *_a, **_kw: asyncio.sleep(0, result=[]))
        reyk_hits = await gw.search_poi("Reykjavik", mode="city", purpose="search")
        assert reyk_hits and reyk_hits[0]["timezone"] == ""
        assert reyk_hits[0]["timezone_known"] is False
        assert reyk_hits[0]["timezone_source"] == "unknown"
    finally:
        geocoder.close()
        storage.close()


# ---------------------------------------------------------------------------
# R10-13: Balanced preview parity, reset to auto & pending host warnings
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_r10_13_balanced_preview_parity_reset_and_host_pending_warnings(tmp_path: Path):
    # 1. Balanced preset preview must match actual baseline max_dpr (2.0x)
    assert _CONCRETE_BASELINES["balanced"]["max_dpr"] == 2.0
    assert "2.0x DPR" in PROFILE_META_BY_ID["balanced"].preview_render

    # 2. Host persistence returning False (pending) must surface sync_warnings through HTTP routes too
    svc = MapCompanionService(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path / "svc",
        config={"enable_online_routing": False},
        offline_weather_only=True,
    )
    svc.attach_hooks(config_persist_fn=lambda _changed: False)
    try:
        ctx = RouterContext(SimpleNamespace(service=svc))
        # First save a turbo draft on high-end browser A
        req_save = _req(
            method="POST",
            json_body={
                "profile": "turbo",
                "render_tier": "text",
                "overrides": {"max_dpr": 2.0},
                "client_hardware": {"cores": 16, "device_memory_gb": 32, "gpu_tier": "discrete", "render_tier_probe": "full"},
            },
        )
        res_save = await performance_tuning_update(ctx, req_save)
        assert res_save.status == 200
        save_data = res_save.body["data"]
        assert save_data["host_status"] == "pending"
        assert save_data["reload_required"] is True
        assert any("宿主" in w or "render_tier" in w for w in save_data["sync_warnings"])

        # Now browser B (low-spec) clicks reset while mistakenly passing profile='turbo'
        req_reset = _req(
            method="POST",
            json_body={
                "field": "",
                "profile": "turbo",
                "client_hardware": {"cores": 2, "device_memory_gb": 2, "gpu_tier": "software", "render_tier_probe": "flat"},
            },
        )
        res_reset = await performance_tuning_reset(ctx, req_reset)
        assert res_reset.status == 200
        reset_data = res_reset.body["data"]
        assert reset_data["profile"] == "auto"
        assert reset_data["overrides"] == {}
        assert reset_data["render_tier"] == "auto"
        assert reset_data["reload_required"] is True
        assert reset_data["host_status"] == "pending"
        assert any("宿主" in w or "render_tier" in w for w in reset_data["sync_warnings"])
        # Low-spec device clamp applies only to browser B response, not persisted as override
        assert reset_data["values"]["max_dpr"] <= 1.0

        # Browser A reads back without being polluted by browser B's hardware
        plan_a = svc.get_performance_tuning(
            client_hardware={"cores": 16, "device_memory_gb": 32, "gpu_tier": "discrete", "render_tier_probe": "full"}
        )
        assert plan_a["profile"] == "auto"
        assert plan_a["values"]["max_dpr"] == 2.0
    finally:
        svc.close()
