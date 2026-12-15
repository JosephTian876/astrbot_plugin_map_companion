"""Google-Earth-grade 3D Globe backend test suite for astrbot_plugin_map_companion.

Covers:
1. FREE zero-key AWS Terrarium DEM allowlist, strict S3 path-prefix SSRF guard,
   and `kind="terrain"` Disk+Memory LRU caching with zero TOS conflict.
2. Esri Reference Labels & Transport + Carto Labels allowlist & proxying.
3. Strict HARD TOS Compliance Guard preserving unconditional block on commercial
   Google / Photorealistic 3D / StreetView / Cesium mesh disk caching.
4. Pure J2000 astronomical solar declination & subsolar longitude math accuracy
   at March/Sept equinoxes, June/Dec solstices, and observer elevation checks.
5. MapLibre GL v5 style generation (`satellite`, `classic`, `night`, `vector3d`
   with `name:zh` bilingual label priority & separate terrain/hillshade DEM sources).
6. Global search coordinate parsing (decimal + DMS), Chinese `accept-language`
   Nominatim enrichment, 5-min LRU cache, and Photorealistic 3D config validation.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.geo_gateway import (
    ALLOWED_OPEN_TILE_SOURCES,
    CURATED_PLACEBOOK,
    GeoGateway,
    THEME_STYLE_TOKENS,
    compute_solar_elevation,
    compute_subsolar_point,
    parse_coordinate_query,
)
from core.proxy_config import (
    ALLOWED_TILE_STYLE_PROXY_HOSTS,
    is_ssrf_safe_proxy_target,
    validate_photorealistic_3d_config,
)
from core.storage import MapStorage
from core.tile_cache import assert_tos_cacheable

FAKE_TERRARIUM_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x80\x00\x00" * 16
FAKE_LABEL_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\xff\xff\xff" * 12


class TestGoogleEarthAllowlistAndTosGuard(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = MapStorage(Path(self._tmp.name) / "ge_test.sqlite3")
        self.gw = GeoGateway(self.storage, {"tile_cache_max_mb": 32})

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    def test_aws_terrarium_and_esri_reference_allowlist_and_ssrf_path_guards(self) -> None:
        self.assertIn("s3.amazonaws.com", ALLOWED_TILE_STYLE_PROXY_HOSTS)
        self.assertIn("services.arcgisonline.com", ALLOWED_TILE_STYLE_PROXY_HOSTS)
        self.assertIn("aws_terrarium", ALLOWED_OPEN_TILE_SOURCES)
        self.assertEqual(ALLOWED_OPEN_TILE_SOURCES["aws_terrarium"]["maxzoom"], 14)
        self.assertEqual(ALLOWED_OPEN_TILE_SOURCES["aws_terrarium"]["kind"], "terrain")
        self.assertEqual(ALLOWED_OPEN_TILE_SOURCES["aws_terrarium"]["encoding"], "terrarium")
        self.assertIn("esri_ref_labels", ALLOWED_OPEN_TILE_SOURCES)
        self.assertIn("esri_ref_transport", ALLOWED_OPEN_TILE_SOURCES)

        # Allowed open terrain & Esri reference / dark gray URLs (ZERO CARTO!)
        for ok_url in (
            "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/6/33/22.png",
            "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/4/5/8",
            "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/6/21/33",
            "https://services.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/5/11/16",
        ):
            ok, reason = is_ssrf_safe_proxy_target(ok_url)
            self.assertTrue(ok, f"Expected allowlisted URL to pass: {ok_url} ({reason})")

        # Strict path-prefix, CARTO & TOS SSRF rejection
        for bad_url in (
            "https://a.basemaps.cartocdn.com/rastertiles/voyager_only_labels/5/16/11.png",
            "https://s3.amazonaws.com/private-corp-bucket/secret.png",
            "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/../../etc/passwd",
            "https://services.arcgisonline.com/admin/internal",
            "https://tile.googleapis.com/v1/3dtiles/root.json",
            "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/google_photorealistic.png",
            "http://s3.amazonaws.com/elevation-tiles-prod/terrarium/1/0/0.png",
            "https://169.254.169.254/latest/meta-data/",
        ):
            ok, _reason = is_ssrf_safe_proxy_target(bad_url)
            self.assertFalse(ok, f"SSRF/TOS guard MUST block: {bad_url}")

    def test_hard_tos_guard_blocks_google_and_commercial_mesh_caching(self) -> None:
        for forbidden in (
            "google",
            "google_3d",
            "google_photorealistic",
            "photorealistic_tiles",
            "streetview",
            "cesium_mesh",
            "tile.googleapis.com",
        ):
            with self.assertRaises(PermissionError):
                assert_tos_cacheable(forbidden)
            with self.assertRaises(PermissionError):
                self.gw.cache_tile(forbidden, 5, 10, 10, b"mesh", "application/octet-stream")

    async def test_aws_terrarium_and_esri_labels_fetch_and_terrain_cache_namespace(self) -> None:
        fetched_urls: list[str] = []

        async def fake_http_get(url: str, **kwargs):
            fetched_urls.append(url)
            if "terrarium" in url:
                return (200, FAKE_TERRARIUM_PNG, "image/png")
            return (200, FAKE_LABEL_PNG, "image/png")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_http_get):
            d1 = await self.gw.fetch_tile("aws_terrarium", 6, 33, 22)
            d2 = await self.gw.fetch_tile("aws_terrarium", 6, 33, 22)
            l1 = await self.gw.fetch_tile("esri_ref_labels", 5, 16, 11)
            l2 = await self.gw.fetch_tile("esri_ref_labels", 5, 16, 11)

        self.assertEqual(d1, (FAKE_TERRARIUM_PNG, "image/png"))
        self.assertEqual(d2, (FAKE_TERRARIUM_PNG, "image/png"))
        self.assertEqual(l1, (FAKE_LABEL_PNG, "image/png"))
        self.assertEqual(l2, (FAKE_LABEL_PNG, "image/png"))
        self.assertEqual(len(fetched_urls), 2, "Repeat requests MUST hit Disk+Memory LRU cache")
        self.assertIn("elevation-tiles-prod/terrarium/6/33/22.png", fetched_urls[0])
        self.assertIn("World_Boundaries_and_Places/MapServer/tile/5/11/16", fetched_urls[1])

        # Verify terrain namespace hit directly in DiskMemoryTileCache
        direct_hit = self.gw.disk_cache.get("terrain:aws_terrarium:6:33:22")
        self.assertIsNotNone(direct_hit)
        self.assertEqual(direct_hit[0], FAKE_TERRARIUM_PNG)

        # Esri Master Agreement compliance: esri_ref_labels stays memory-only (ZERO SQLite/disk archiving!)
        self.assertIsNone(self.storage.get_cached_tile("esri_ref_labels:5:16:11"))

        # Maxzoom guard (terrarium maxzoom == 14)
        with self.assertRaises(FileNotFoundError):
            await self.gw.fetch_tile("aws_terrarium", 15, 0, 0)

    async def test_esri_strictly_memory_only_zero_disk_and_sqlite_archiving(self) -> None:
        async def fake_esri(url: str, **kwargs):
            return (200, FAKE_LABEL_PNG, "image/jpeg")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_esri):
            t1 = await self.gw.fetch_tile("esri_satellite", 4, 8, 5)
            t2 = await self.gw.fetch_tile("esri_satellite", 4, 8, 5)

        self.assertEqual(t1, t2)
        self.assertEqual(self.gw.disk_cache.stats()["disk_entries"], 0, "Esri tiles MUST NOT persist to disk!")
        self.assertGreaterEqual(self.gw.disk_cache.stats()["mem_entries"], 1)
        self.assertIsNone(self.storage.get_cached_tile("esri_satellite:4:8:5"))

    async def test_nasa_gibs_and_eox_sentinel2_allowlist_wmts_order_and_caching(self) -> None:
        for host in (
            "gibs.earthdata.nasa.gov",
            "tiles.maps.eox.at",
            "zh.wikipedia.org",
            "en.wikipedia.org",
            "upload.wikimedia.org",
            "thumb.wikimedia.org",
            "api.panoramax.xyz",
            "api.kartaview.org",
        ):
            self.assertIn(host, ALLOWED_TILE_STYLE_PROXY_HOSTS)

        for ok_url in (
            "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/2/1/2.png",
            "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/IMERG_Precipitation_Rate_30min/default/default/GoogleMapsCompatible_Level6/2/1/2.png",
            "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/GoogleMapsCompatible/2/1/2.jpg",
            "https://zh.wikipedia.org/w/api.php?action=query&format=json",
            "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Test.jpg/480px-Test.jpg",
            "https://api.panoramax.xyz/api/search?place_position=8.54,47.37&limit=5",
            "https://api.kartaview.org/2.0/photo/?bbTopLeft=47.38,8.53&bbBottomRight=47.37,8.55",
        ):
            ok, reason = is_ssrf_safe_proxy_target(ok_url)
            self.assertTrue(ok, f"Expected allowlisted OSS/public URL to pass: {ok_url} ({reason})")
            assert_tos_cacheable(ok_url)

        for bad_url in (
            "https://gibs.earthdata.nasa.gov/admin/secret",
            "https://tiles.maps.eox.at/private/key.jpg",
            "https://zh.wikipedia.org/wiki/Special:Export",
            "https://api.panoramax.xyz/internal/db",
            "https://api.kartaview.org/1.0/private/",
            "https://api.openstreetcam.org/2.0/photo/",
        ):
            ok, _reason = is_ssrf_safe_proxy_target(bad_url)
            self.assertFalse(ok, f"SSRF guard MUST block: {bad_url}")

        fetched: list[str] = []

        async def fake_wmts(url: str, **kwargs):
            fetched.append(url)
            return (200, FAKE_LABEL_PNG, "image/png" if url.endswith(".png") else "image/jpeg")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_wmts):
            await self.gw.fetch_tile("nasa_black_marble", 2, 2, 1)
            await self.gw.fetch_tile("eox_sentinel2", 2, 2, 1)
            await self.gw.fetch_tile("nasa_imerg_precip", 2, 2, 1)
        await self.gw.disk_cache.flush_pending_writes()

        # WMTS {z}/{y}/{x}: x=2, y=1 -> /2/1/2!
        self.assertIn("/GoogleMapsCompatible_Level8/2/1/2.png", fetched[0])
        self.assertIn("/GoogleMapsCompatible/2/1/2.jpg", fetched[1])
        self.assertIn("/GoogleMapsCompatible_Level6/2/1/2.png", fetched[2])
        # Black Marble & EOX Sentinel-2 persist to DiskMemoryTileCache disk LRU; IMERG stays ephemeral memory-only;
        # hot-path fetch_tile no longer duplicates writes to synchronous SQLite tile mirror.
        bm_bin, _ = self.gw.disk_cache._paths_for_digest(self.gw.disk_cache._digest("nasa_black_marble:2:2:1"))
        s2_bin, _ = self.gw.disk_cache._paths_for_digest(self.gw.disk_cache._digest("eox_sentinel2:2:2:1"))
        im_bin, _ = self.gw.disk_cache._paths_for_digest(self.gw.disk_cache._digest("weather:nasa_imerg_precip:2:2:1"))
        self.assertTrue(bm_bin.is_file())
        self.assertTrue(s2_bin.is_file())
        self.assertFalse(im_bin.is_file())
        self.assertIsNotNone(self.gw.disk_cache.get_mem("weather:nasa_imerg_precip:2:2:1"))
        self.assertIsNone(self.storage.get_cached_tile("nasa_imerg_precip:2:2:1"))

    async def test_wikipedia_knowledge_card_single_roundtrip_fallback_and_cache(self) -> None:
        calls: list[str] = []

        async def fake_wiki(url: str, **kwargs):
            calls.append(url)
            if "zh.wikipedia.org" in url:
                return (200, json.dumps({"query": {}}).encode("utf-8"), "application/json")
            payload = {
                "query": {
                    "pages": {
                        "101": {
                            "title": "Lake Zurich",
                            "extract": "Lake Zurich is a scenic alpine lake in Switzerland.",
                            "fullurl": "https://en.wikipedia.org/wiki/Lake_Zurich",
                            "thumbnail": {
                                "source": "https://thumb.wikimedia.org/wikipedia/commons/thumb/lake.jpg/480px-lake.jpg",
                                "width": 480,
                                "height": 320,
                            },
                        }
                    }
                }
            }
            return (200, json.dumps(payload).encode("utf-8"), "application/json")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_wiki):
            c1 = await self.gw.fetch_wiki_knowledge_card(47.3667, 8.5450)
            c2 = await self.gw.fetch_wiki_knowledge_card(47.3667, 8.5450)

        self.assertTrue(c1["found"])
        self.assertEqual(c1["lang"], "en")
        self.assertEqual(c1["title"], "Lake Zurich")
        self.assertEqual(c1["license"], "CC-BY-SA-4.0")
        self.assertIn("thumb.wikimedia.org", c1["thumbnail_url"])
        self.assertEqual(c1, c2)
        self.assertEqual(len(calls), 2, "Second identical Wiki lookup MUST hit 24h LRU cache")

    async def test_streetview_nearby_prefers_panoramax_360_and_falls_back_to_kartaview(self) -> None:
        pano_payload = {
            "features": [
                {
                    "id": "flat-1",
                    "geometry": {"coordinates": [8.5417, 47.3769]},
                    "properties": {"pers:interior_orientation": {"field_of_view": 90}, "view:azimuth": 45, "license": "CC-BY-SA-4.0"},
                    "assets": {"sd": {"href": "https://images.panoramax.basi.re/derivates/flat/sd.jpg"}},
                    "providers": [{"name": "MapperA"}],
                },
                {
                    "id": "sphere-360",
                    "geometry": {"coordinates": [8.5422, 47.3772]},
                    "properties": {"pers:interior_orientation": {"field_of_view": 360}, "view:azimuth": 180, "license": "CC-BY-SA-4.0", "datetime": "2026-08-30T15:00:00Z"},
                    "assets": {"sd": {"href": "https://images.panoramax.basi.re/derivates/sphere/sd.jpg"}},
                    "providers": [{"name": "Mapper360"}],
                },
            ]
        }

        async def fake_pano(url: str, **kwargs):
            return (200, json.dumps(pano_payload).encode("utf-8"), "application/json")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_pano):
            res = await self.gw.fetch_streetview_nearby(47.3769, 8.5417, radius_m=500)

        self.assertTrue(res["found"])
        self.assertEqual(res["provider"], "panoramax")
        self.assertTrue(res["is_360"])
        self.assertEqual(res["best"]["id"], "sphere-360")

        # Fallback to api.kartaview.org when Panoramax has no hits
        kv_urls: list[str] = []

        async def fake_kv(url: str, **kwargs):
            kv_urls.append(url)
            if "panoramax" in url:
                return (200, b'{"features":[]}', "application/json")
            kv_doc = {
                "result": {
                    "data": [
                        {
                            "id": "kv-99",
                            "lat": 1.2816,
                            "lng": 103.8636,
                            "heading": 90,
                            "projection": "EQUIRECTANGULAR",
                            "fileurlProc": "https://api.kartaview.org/2.0/photo/kv99.jpg",
                            "username": "KVUser",
                        }
                    ]
                }
            }
            return (200, json.dumps(kv_doc).encode("utf-8"), "application/json")

        with patch("core.geo_gateway.http_get_bytes", side_effect=fake_kv):
            res_kv = await self.gw.fetch_streetview_nearby(1.2816, 103.8636, radius_m=400)

        self.assertTrue(res_kv["found"])
        self.assertEqual(res_kv["provider"], "kartaview")
        self.assertTrue(res_kv["is_360"])
        self.assertTrue(any("api.kartaview.org/2.0/photo/" in u for u in kv_urls))
        self.assertFalse(any("openstreetcam" in u for u in kv_urls))

    async def test_coalesced_fetch_transient_error_leaves_no_unretrieved_future_exception(self) -> None:
        async def fail_once():
            raise RuntimeError("transient upstream 503")

        with self.assertRaises(RuntimeError):
            await self.gw._coalesced_fetch("tile:transient_err", fail_once)
        self.assertNotIn("tile:transient_err", self.gw._inflight)


class TestSolarLightingAndPhotorealisticConfig(unittest.TestCase):
    def test_solar_subsolar_point_accuracy_at_equinoxes_and_solstices(self) -> None:
        mar_eq = compute_subsolar_point(datetime(2026, 3, 20, 14, 46, tzinfo=timezone.utc))
        jun_sol = compute_subsolar_point(datetime(2026, 6, 21, 8, 24, tzinfo=timezone.utc))
        sep_eq = compute_subsolar_point(datetime(2026, 9, 23, 0, 5, tzinfo=timezone.utc))
        dec_sol = compute_subsolar_point(datetime(2026, 12, 21, 20, 50, tzinfo=timezone.utc))

        self.assertLess(abs(mar_eq["subsolar_lat"]), 0.25)
        self.assertAlmostEqual(jun_sol["subsolar_lat"], 23.44, delta=0.25)
        self.assertLess(abs(sep_eq["subsolar_lat"]), 0.25)
        self.assertAlmostEqual(dec_sol["subsolar_lat"], -23.44, delta=0.25)

        # Subsolar longitude rotation with UTC time (6h = 90° East, 12h ≈ 0°, 18h = -90° West)
        t06 = compute_subsolar_point(datetime(2026, 6, 21, 6, 0, tzinfo=timezone.utc))
        t12 = compute_subsolar_point(datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc))
        t18 = compute_subsolar_point(datetime(2026, 6, 21, 18, 0, tzinfo=timezone.utc))
        self.assertAlmostEqual(t06["subsolar_lng"], 90.0, delta=3.0)
        self.assertAlmostEqual(t12["subsolar_lng"], 0.0, delta=3.0)
        self.assertAlmostEqual(t18["subsolar_lng"], -90.0, delta=3.0)

        # Zurich June solar noon vs solar midnight
        zurich_noon = compute_solar_elevation(47.3769, 8.5417, datetime(2026, 6, 21, 11, 30, tzinfo=timezone.utc))
        zurich_night = compute_solar_elevation(47.3769, 8.5417, datetime(2026, 6, 21, 23, 30, tzinfo=timezone.utc))
        self.assertGreater(zurich_noon["elevation_deg"], 60.0)
        self.assertEqual(zurich_noon["phase"], "day")
        self.assertLess(zurich_night["elevation_deg"], -12.0)
        self.assertEqual(zurich_night["phase"], "night")

    def test_photorealistic_3d_config_validation_and_zero_secret_leak(self) -> None:
        empty = validate_photorealistic_3d_config()
        self.assertEqual(empty["provider_mode"], "unconfigured")
        self.assertTrue(empty["tos_cache_disabled"])

        bad = validate_photorealistic_3d_config(google_3d_api_key="short key", cesium_ion_token="bad token")
        self.assertFalse(bad["google_key_valid"])
        self.assertFalse(bad["cesium_ion_valid"])
        self.assertEqual(len(bad["warnings"]), 2)

        with tempfile.TemporaryDirectory() as tmp:
            storage = MapStorage(Path(tmp) / "p3d.sqlite3")
            try:
                fake_ion = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_TEST_ION_TOKEN"
                gw = GeoGateway(storage, {"cesium_ion_token": fake_ion})
                st = gw.get_photorealistic_3d_status()
                self.assertTrue(st["cesium_ion_ready"])
                self.assertTrue(st["available"])
                self.assertTrue(st["tos_cache_disabled"])
                self.assertEqual(len(st["setup_guide_steps"]), 3)
                self.assertNotIn(fake_ion, json.dumps(st, ensure_ascii=False))
            finally:
                storage.close()


class TestGoogleEarthStylesAndChineseSearch(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.storage = MapStorage(Path(self._tmp.name) / "styles.sqlite3")
        self.gw = GeoGateway(self.storage, {"tile_cache_max_mb": 32})

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    async def test_satellite_classic_night_and_bilingual_vector3d_styles(self) -> None:
        # 1. Satellite flagship style with Terrarium DEM + separate hillshade DEM + Esri labels
        sat = await self.gw.build_maplibre_style_resolved("muji_paper", "mcbridge://", map_layer_mode="satellite")
        self.assertEqual(sat["metadata"]["mc_style_mode"], "satellite")
        self.assertEqual(sat["metadata"]["mc_max_zoom"], 19.0)
        self.assertTrue(sat["metadata"]["mc_has_terrain"])
        self.assertEqual(sat["sources"]["world-terrain-dem"]["encoding"], "terrarium")
        self.assertEqual(sat["sources"]["world-terrain-dem"]["maxzoom"], 12)
        self.assertIn("world-hillshade-dem", sat["sources"])
        self.assertEqual(sat["sources"]["world-hillshade-dem"]["minzoom"], 6)
        self.assertEqual(sat["sources"]["world-hillshade-dem"]["maxzoom"], 11)
        self.assertTrue(any(l["id"] == "world-terrain-hillshade" and l["source"] == "world-hillshade-dem" for l in sat["layers"]))
        self.assertTrue(any(l["id"] == "world-ref-labels" for l in sat["layers"]))
        self.assertTrue(any(l["id"] == "world-ref-transport" for l in sat["layers"]))

        # 2. Classic & Night modes (ZERO CARTO anywhere — OpenFreeMap vector or Esri fallback + NASA Black Marble)
        cls = await self.gw.build_maplibre_style_resolved("classical_copper", "/api", map_layer_mode="classic")
        self.assertEqual(cls["metadata"]["mc_style_mode"], "classic")
        self.assertNotIn("carto", json.dumps(cls, ensure_ascii=False).lower())
        self.assertTrue("openmaptiles" in cls["sources"] or "companion-basemap" in cls["sources"])

        ngt = await self.gw.build_maplibre_style_resolved("starlight_blueprint", "/api", map_layer_mode="night")
        self.assertEqual(ngt["metadata"]["mc_style_mode"], "night")
        self.assertNotIn("carto", json.dumps(ngt, ensure_ascii=False).lower())
        self.assertIn("nasa-black-marble", ngt["sources"])
        self.assertTrue(any(l["id"] == "nasa-black-marble-layer" for l in ngt["layers"]))
        hs = next(l for l in ngt["layers"] if l["id"] == "world-terrain-hillshade")
        self.assertEqual(hs["paint"]["hillshade-method"], "combined")
        self.assertIn("hillshade-illumination-altitude", hs["paint"])
        self.assertGreaterEqual(hs.get("minzoom", 0), 6)

        s2 = await self.gw.build_maplibre_style_resolved("muji_paper", "/api", map_layer_mode="sentinel2")
        self.assertEqual(s2["metadata"]["mc_style_mode"], "sentinel2")
        self.assertIn("eox_sentinel2", s2["sources"]["companion-basemap"]["tiles"][0])

    def test_vendored_maplibre_v524_pannellum_v257_and_third_party_notices(self) -> None:
        vendor_dir = ROOT / "pages" / "陪伴地图" / "vendor"
        ml_js = (vendor_dir / "maplibre-gl.js").read_text(encoding="utf-8", errors="ignore")
        pn_js = (vendor_dir / "pannellum.js").read_text(encoding="utf-8", errors="ignore")
        pn_css = (vendor_dir / "pannellum.css").read_text(encoding="utf-8", errors="ignore")
        self.assertIn("5.24.1", ml_js)
        self.assertIn("hillshade-method", ml_js)
        self.assertIn("Pannellum 2.5.7", pn_js)
        self.assertNotRegex(pn_css, r"url\(['\"]?https?://")
        self.assertNotIn("cdn.jsdelivr.net", pn_css)
        self.assertNotIn("unpkg.com", pn_css)

        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        for needle in ("5.24.1", "BSD-3-Clause", "Pannellum", "MIT", "NASA GIBS", "EOX", "CC-BY-4.0", "CC-BY-SA-4.0", "Panoramax", "KartaView", "Esri"):
            self.assertIn(needle, notices)

        # 3. Vector3D rewrites symbol text-field to Chinese name:zh priority + attaches Terrarium DEM
        fake_liberty = {
            "version": 8,
            "name": "Liberty",
            "sources": {"openmaptiles": {"type": "vector", "tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"]}},
            "layers": [
                {"id": "background", "type": "background", "paint": {"background-color": "#fff"}},
                {"id": "label_country", "type": "symbol", "source": "openmaptiles", "layout": {"text-field": "{name:latin}"}},
            ],
        }
        enhanced = self.gw._enhance_openfreemap_style(fake_liberty, theme_id="classical_copper", tile_base_url="/api")
        self.assertIn("world-terrain-dem", enhanced["sources"])
        sym = next(l for l in enhanced["layers"] if l["id"] == "label_country")
        self.assertIn("name:zh", json.dumps(sym["layout"]["text-field"]))

    async def test_search_shares_worker_probe_and_ignores_obsolete_success(self) -> None:
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        calls = []

        def probe(url, **kwargs):
            self.assertIsNot(threading.current_thread(), main)
            calls.append(url)
            if "old" in url:
                loop.call_soon_threadsafe(started.set)
                self.assertTrue(release.wait(3))
                return True
            return False

        main = threading.current_thread()
        self.gw.update_config({"proxy_url": "http://old.example:8080"})
        with patch("core.geo_gateway.probe_proxy_tcp_sync", side_effect=probe):
            first = asyncio.create_task(self.gw.search_poi("missing-place"))
            try:
                await asyncio.wait_for(started.wait(), 2)
                other = asyncio.create_task(self.gw.probe_proxy())
                await asyncio.sleep(0)
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                self.assertFalse(other.done())
                self.gw.update_config({"proxy_url": "http://new.example:8080"})
                self.assertFalse(await asyncio.wait_for(self.gw.probe_proxy(), 2))
            finally:
                release.set()
            self.assertFalse(await other)
            self.assertFalse(await self.gw.probe_proxy())
            self.assertEqual(len(calls), 2)

    async def test_shutdown_drains_proxy_and_rejects_late_success(self) -> None:
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def probe(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            return release.wait(3)

        self.gw.update_config({"proxy_url": "http://slow.example:8080"})
        with patch("core.geo_gateway.probe_proxy_tcp_sync", side_effect=probe) as worker:
            waiter = asyncio.create_task(self.gw.probe_proxy())
            try:
                await asyncio.wait_for(started.wait(), 2)
                draining = asyncio.create_task(self.gw.shutdown_probes())
                await asyncio.sleep(0)
                self.assertFalse(await self.gw.probe_proxy())
            finally:
                release.set()
            await draining
            self.assertFalse(await waiter)
            self.assertFalse(self.gw._probe_tasks)
            self.assertIsNone(self.gw._proxy_probe_cache)
            self.gw.resume_probes()
            self.assertTrue(await self.gw.probe_proxy())
            self.assertEqual(worker.call_count, 2)

    async def test_coordinate_parsing_chinese_nominatim_and_search_cache(self) -> None:
        # Decimal & DMS coordinate parsing
        c_dec = parse_coordinate_query("47.3769, 8.5417")
        self.assertIsNotNone(c_dec)
        self.assertAlmostEqual(c_dec["lat"], 47.3769, places=4)
        self.assertAlmostEqual(c_dec["lng"], 8.5417, places=4)

        c_dms = parse_coordinate_query("54°50'31.79\"N 34°47'13.72\"E")
        self.assertIsNotNone(c_dms)
        self.assertAlmostEqual(c_dms["lat"], 54.842164, places=4)
        self.assertAlmostEqual(c_dms["lng"], 34.787144, places=4)

        self.assertIsNone(parse_coordinate_query("99.5, 200.0"))

        # Direct coordinate search returns immediate hit
        coord_hits = await self.gw.geo_search("1.3521, 103.8198")
        self.assertEqual(coord_hits[0]["source"], "coordinates")

        # Online Nominatim passes accept-language=zh-CN,zh,en and caches repeat queries
        calls: list[dict] = []

        async def fake_http_get(url: str, **kwargs):
            calls.append({"url": url, "params": kwargs.get("params"), "headers": kwargs.get("headers")})
            if "nominatim" in url:
                payload = [
                    {
                        "name": "日内瓦湖",
                        "lat": "46.4333",
                        "lon": "6.5167",
                        "type": "water",
                        "address": {"city": "日内瓦", "country": "瑞士"},
                    }
                ]
                return (200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")
            return (200, b'{"features":[]}', "application/json")

        with (
            patch.object(self.gw, "probe_proxy", return_value=True),
            patch("core.geo_gateway.http_get_bytes", side_effect=fake_http_get),
        ):
            for purpose in ("suggest", "calibrate"):
                await self.gw.geo_search("日内瓦湖", purpose=purpose)
            self.assertEqual(calls, [])
            r1 = await self.gw.geo_search("日内瓦湖", lat=47.3769, lng=8.5417, limit=5)
            r2 = await self.gw.geo_search("日内瓦湖", lat=47.3769, lng=8.5417, limit=5)

        self.assertTrue(any(item["name"] == "日内瓦湖" for item in r1))
        self.assertEqual(len(r1), len(r2))
        nom_calls = [c for c in calls if "nominatim" in c["url"]]
        self.assertEqual(len(nom_calls), 1, "Second identical search MUST hit LRU cache")
        self.assertEqual(nom_calls[0]["params"]["accept-language"], "zh-CN,zh,en")
        self.assertIn("zh-CN", nom_calls[0]["headers"]["Accept-Language"])

    def test_zero_personal_lore_in_gateway_placebook_and_themes(self) -> None:
        self.assertIn("classical_copper", THEME_STYLE_TOKENS)
        blob = json.dumps(list(CURATED_PLACEBOOK), ensure_ascii=False) + json.dumps(list(THEME_STYLE_TOKENS.keys()))
        forbidden_tokens = (
            "\u7ef4\u4e5f\u7eb3",
            "Vie" + "nna",
            "vie" + "nna",
            "\u51ac\u9a6c",
            "\u548c\u7eb1",
            "\u897f\u5b89",
        )
        for forbidden in forbidden_tokens:
            self.assertNotIn(forbidden, blob)


if __name__ == "__main__":
    unittest.main()
