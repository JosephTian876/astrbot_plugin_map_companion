"""v1.0.0-beta.4 Mobile Map Backend Suite: PC <-> Mobile Basemap SSOT, TileJSON Proxy Rewrite + SSRF, Cold-Start Tier1.

Covers:
1. [P0-1] ``ui_prefs.map_layer_mode`` strict enum validation (``vector3d | satellite | night | sentinel2 | classic``),
   SQLite persistence across restart, bidirectional sync with ``/api/settings/update``, SSE ``ui_prefs_updated``
   broadcast, role-scoped isolation, and HTTP 400 rejection on invalid values.
2. [P0-3] ``/api/tile-proxy``, ``/api/tile-proxy-b64``, and ``fetch_tiles_batch_b64`` secondary rewriting of
   embedded allowlisted ``https://`` URLs (``tiles``, ``glyphs``, ``sprite``, ``sources``) preserving
   ``X-Forwarded-Prefix: /map`` and ``mcbridge://`` while strictly refusing to rewrite or proxy
   non-allowlisted / internal / private-IP / metadata URLs (0 SSRF relaxation).
3. [P0-4] ``GeoGateway.get_engine_status`` cold-start protection: warm RAM/disk tile cache or configured proxy
   resolves ``tier1_maplibre`` instead of misclassifying as ``tier0_offline``, while explicit ``tier0_offline``
   and genuinely offline + cacheless + keyless China environments remain intact.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import sys
import tempfile
import zlib
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.web_server import MapWebServer  # noqa: E402
from core.geo_gateway import GeoGateway  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.proxy_config import (  # noqa: E402
    GzipSizeLimitError,
    MAX_TILEJSON_DECOMPRESSED_BYTES,
    decompress_deflate_bounded,
    decompress_gzip_bounded,
)
from core.services.common import VALID_MAP_LAYER_MODES, normalize_map_layer_mode  # noqa: E402


class TestMobileMapServerHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18768},
            offline_weather_only=True,
        )
        self.web = MapWebServer(
            self.svc,
            host="127.0.0.1",
            port=0,
            pages_dir=ROOT / "pages" / "陪伴地图",
        )
        return self.web._build_app()

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    # ------------------------------------------------- P0-1: ui_prefs.map_layer_mode
    async def test_p0_1_map_layer_mode_ssot_validation_persistence_and_sse(self) -> None:
        self.assertEqual(
            VALID_MAP_LAYER_MODES,
            frozenset({"vector3d", "satellite", "night", "sentinel2", "classic"}),
        )
        self.assertEqual(normalize_map_layer_mode("satellite"), "satellite")
        self.assertEqual(normalize_map_layer_mode("3d_buildings", allow_aliases=True), "vector3d")
        self.assertIsNone(normalize_map_layer_mode("3d_buildings", default=None, allow_aliases=False))
        self.assertIsNone(normalize_map_layer_mode("javascript:alert(1)", default=None))

        # Fresh GET /api/ui/prefs omits map_layer_mode until persisted
        r0 = await self.client.get("/api/ui/prefs")
        self.assertEqual(r0.status, 200)
        d0 = (await r0.json())["data"]
        self.assertNotIn("map_layer_mode", d0)

        # Valid POST /api/ui/prefs persists map_layer_mode, mirrors config, and emits SSE
        sub = self.svc.sse_hub.subscribe(scope_kind="private")
        try:
            r1 = await self.client.post("/api/ui/prefs", json={"map_layer_mode": "satellite"})
            self.assertEqual(r1.status, 200)
            d1 = (await r1.json())["data"]
            self.assertEqual(d1["map_layer_mode"], "satellite")

            frame = sub.queue.get_nowait().decode("utf-8")
            self.assertIn("event: ui_prefs_updated", frame)
            self.assertIn("satellite", frame)
        finally:
            self.svc.sse_hub.unsubscribe(sub)

        # Invalid enum values MUST be rejected (HTTP 400) without clobbering stored value
        for bad in ("invalid_layer", "raster", "3d_buildings", "<script>", "../etc/passwd"):
            rb = await self.client.post("/api/ui/prefs", json={"map_layer_mode": bad})
            self.assertEqual(rb.status, 400, f"Expected 400 for invalid map_layer_mode={bad!r}")

        after_bad = (await (await self.client.get("/api/ui/prefs")).json())["data"]
        self.assertEqual(after_bad["map_layer_mode"], "satellite")

        # Reflected in /api/bootstrap & /api/state
        boot = (await (await self.client.get("/api/bootstrap")).json())["data"]
        self.assertEqual(boot["ui_prefs"]["map_layer_mode"], "satellite")
        self.assertEqual(boot["config"]["map_layer_mode"], "satellite")

        # Persists cleanly across full service restart
        reloaded = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18768},
            offline_weather_only=True,
        )
        try:
            self.assertEqual(reloaded.get_ui_prefs()["map_layer_mode"], "satellite")
            self.assertEqual(reloaded._public_config()["map_layer_mode"], "satellite")
            # Corrupted SQLite value safely falls back instead of leaking invalid mode
            reloaded.storage.save_ui_pref("map_layer_mode", "corrupt_mode_xyz")
            self.assertNotIn("map_layer_mode", reloaded.get_ui_prefs())
        finally:
            reloaded.close()

        # Bidirectional sync from /api/settings/update -> ui_prefs
        r_set = await self.client.post("/api/settings/update", json={"map_layer_mode": "night"})
        self.assertEqual(r_set.status, 200)
        d_set = (await r_set.json())["data"]
        self.assertEqual(d_set["config"]["map_layer_mode"], "night")
        self.assertEqual(d_set["ui_prefs"]["map_layer_mode"], "night")

        # Role-scoped isolation
        self.svc.update_ui_prefs({"map_layer_mode": "sentinel2"}, role_id="role_phone_b")
        self.assertEqual(self.svc.get_ui_prefs(role_id="role_phone_b")["map_layer_mode"], "sentinel2")
        self.assertEqual(self.svc.get_ui_prefs()["map_layer_mode"], "night")

    # ------------------------------------------------- P0-3: TileJSON proxy rewrite + SSRF guard
    async def test_p0_3_tilejson_proxy_rewrites_allowlisted_urls_with_prefix_and_blocks_ssrf(self) -> None:
        upstream_tilejson = {
            "tilejson": "3.0.0",
            "name": "EOX Open TileJSON",
            "tiles": [
                "https://tiles.maps.eox.at/wmts/1.0.0/planet/20260401_001001_pt/{z}/{x}/{y}.pbf",
                "https://evil.attacker.example/tiles/{z}/{x}/{y}.pbf",
                "http://127.0.0.1:8080/internal/{z}/{x}/{y}.pbf",
                "https://169.254.169.254/latest/meta-data/{z}/{x}/{y}",
            ],
            "glyphs": "https://tiles.maps.eox.at/wmts/1.0.0/fonts/{fontstack}/{range}.pbf",
            "sprite": "https://tiles.maps.eox.at/wmts/1.0.0/sprites/ofm_f384/ofm",
            "sources": {
                "extra": {
                    "type": "vector",
                    "url": "https://tiles.maps.eox.at/wmts/1.0.0/planet",
                    "tiles": ["https://tiles.maps.eox.at/wmts/1.0.0/planet/{z}/{x}/{y}.pbf"],
                },
                "untrusted": {
                    "type": "vector",
                    "url": "https://not-allowlisted.example/planet",
                },
            },
        }
        raw_json = json.dumps(upstream_tilejson).encode("utf-8")
        gz_json = gzip.compress(raw_json)

        with patch.object(
            self.svc.geo_gateway,
            "fetch_allowlisted_proxy_url",
            new=AsyncMock(return_value=(gz_json, "application/json; charset=utf-8")),
        ):
            # 1) Accessed via gateway reverse proxy (/map prefix)
            resp_map = await self.client.get(
                "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
                headers={
                    "X-Forwarded-Proto": "http",
                    "X-Forwarded-Host": "100.64.0.9:6322",
                    "X-Forwarded-Prefix": "/map",
                    "Accept-Encoding": "identity",
                },
            )
            self.assertEqual(resp_map.status, 200)
            body_map = await resp_map.json()
            self.assertEqual(
                body_map["tiles"][0],
                "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet/20260401_001001_pt/{z}/{x}/{y}.pbf",
            )
            # Strict SSRF guard: non-allowlisted / loopback / metadata URLs MUST NOT be rewritten to /tile-proxy!
            self.assertEqual(body_map["tiles"][1], "https://evil.attacker.example/tiles/{z}/{x}/{y}.pbf")
            self.assertEqual(body_map["tiles"][2], "http://127.0.0.1:8080/internal/{z}/{x}/{y}.pbf")
            self.assertEqual(body_map["tiles"][3], "https://169.254.169.254/latest/meta-data/{z}/{x}/{y}")
            self.assertEqual(
                body_map["glyphs"],
                "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/fonts/{fontstack}/{range}.pbf",
            )
            self.assertEqual(
                body_map["sprite"],
                "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/sprites/ofm_f384/ofm",
            )
            self.assertEqual(
                body_map["sources"]["extra"]["url"],
                "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
            )
            self.assertEqual(body_map["sources"]["untrusted"]["url"], "https://not-allowlisted.example/planet")

            # 2) Accessed directly at root (no /map prefix) gets distinct ETag and root URL
            resp_root = await self.client.get(
                "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
                headers={"Accept-Encoding": "identity"},
            )
            self.assertEqual(resp_root.status, 200)
            body_root = await resp_root.json()
            self.assertIn("/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet/20260401_001001_pt/{z}/{x}/{y}.pbf", body_root["tiles"][0])
            self.assertNotIn("/map/api/", body_root["tiles"][0])
            self.assertNotEqual(resp_map.headers.get("ETag"), resp_root.headers.get("ETag"))

            # 3) Batch bridge proxy rewrites to mcbridge://proxy?url=...
            batch_res = await self.svc.geo_gateway.fetch_tiles_batch_b64(
                [{"id": "tj1", "path": "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet"}]
            )
            self.assertTrue(batch_res["items"][0]["ok"])
            import base64

            decoded_batch = json.loads(base64.b64decode(batch_res["items"][0]["b64"]).decode("utf-8"))
            self.assertTrue(decoded_batch["tiles"][0].startswith("mcbridge://proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/"))
            self.assertEqual(decoded_batch["tiles"][1], "https://evil.attacker.example/tiles/{z}/{x}/{y}.pbf")

        # 4) Direct SSRF attempts to /api/tile-proxy still strictly return HTTP 403
        for evil_url in (
            "http://127.0.0.1:6322/api/health",
            "https://169.254.169.254/latest/meta-data/",
            "https://evil.attacker.example/tiles/0/0/0.pbf",
        ):
            r_evil = await self.client.get(f"/api/tile-proxy?url={evil_url}")
            self.assertEqual(r_evil.status, 403, f"SSRF attempt must return 403 for {evil_url}")

        # 5) Binary payloads (.pbf / .png) pass through untouched with 0 rewrite
        png_stub = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        out_bytes, rewritten = GeoGateway.rewrite_tilejson_payload_urls(png_stub, "image/png", "http://host/map/api")
        self.assertFalse(rewritten)
        self.assertEqual(out_bytes, png_stub)

    # ------------------------------------------------- P0-4: Cold-start tier1_maplibre priority
    async def test_p0_4_cold_start_prefers_tier1_when_cache_or_proxy_configured(self) -> None:
        gw = self.svc.geo_gateway
        shanghai = {"role_lat": 31.2304, "role_lng": 121.4737, "allow_probe": False}

        # 1) Fresh China user in auto mode (no proxy, no cache, no AMap/Tianditu):
        #    Day-1 3D Globe fix boots tier1_maplibre (MapLibre 3D Globe + bundled Natural Earth)
        #    with china_no_key_hint=True rather than condemning them to tier0_offline before probing.
        gw.update_config({"map_engine_tier": "auto", "proxy_url": "", "http_proxy": "", "amap_js_key": "", "tianditu_token": ""})
        gw._proxy_probe_cache = None
        with patch.object(gw, "is_amap_proxy_available", return_value=False), patch.object(
            gw, "_effective_proxy_url", return_value=""
        ):
            st_fresh = gw.get_engine_status(**shanghai)
            self.assertEqual(st_fresh["resolved_tier"], "tier1_maplibre")
            self.assertTrue(st_fresh.get("china_no_key_hint"))

        # 2) Configured proxy (even before first TCP probe completes) -> tier1_maplibre
        gw.update_config({"map_engine_tier": "auto", "proxy_url": "http://127.0.0.1:7890"})
        with patch.object(gw, "is_amap_proxy_available", return_value=False), patch.object(
            gw, "_effective_proxy_url", return_value="http://127.0.0.1:7890"
        ):
            st_proxy = gw.get_engine_status(**shanghai)
            self.assertEqual(st_proxy["resolved_tier"], "tier1_maplibre")

        # 3) Warm local tile cache (RAM/disk hot data) even without proxy -> tier1_maplibre
        gw.update_config({"map_engine_tier": "auto", "proxy_url": "", "http_proxy": ""})
        gw.disk_cache.put_mem("tile:esri_satellite:5:26:13", b"fake-jpeg-tile", "image/jpeg", ttl_seconds=600)
        with patch.object(gw, "is_amap_proxy_available", return_value=False), patch.object(
            gw, "_effective_proxy_url", return_value=""
        ):
            st_warm = gw.get_engine_status(**shanghai)
            self.assertEqual(st_warm["resolved_tier"], "tier1_maplibre")

        # 4) Explicit tier0_offline config is always honored even with warm cache
        gw.update_config({"map_engine_tier": "tier0_offline"})
        st_explicit = gw.get_engine_status(**shanghai)
        self.assertEqual(st_explicit["resolved_tier"], "tier0_offline")

    # ------------------------------------------------- Hardening P0-1 & P2-1: Gzip bomb + .pbf skip + &/# escape + 304 Vary
    async def test_hardening_p0_1_gzip_bomb_rejected_and_pbf_never_decompressed(self) -> None:
        # 1) Streaming bounded gzip & deflate reject bombs well before full allocation
        gzip_bomb = gzip.compress(b"\x00" * (12 * 1024 * 1024), compresslevel=9)
        self.assertLess(len(gzip_bomb), 128 * 1024, "Synthetic bomb must stay small on the wire")
        with self.assertRaises(GzipSizeLimitError):
            decompress_gzip_bounded(gzip_bomb, MAX_TILEJSON_DECOMPRESSED_BYTES)

        deflate_bomb = zlib.compress(b"\x00" * (12 * 1024 * 1024), level=9)
        with self.assertRaises(GzipSizeLimitError):
            decompress_deflate_bounded(deflate_bomb, MAX_TILEJSON_DECOMPRESSED_BYTES)

        with self.assertRaises(GzipSizeLimitError):
            GeoGateway.rewrite_tilejson_payload_urls(
                gzip_bomb,
                "application/json",
                "http://100.64.0.9:6322/map/api",
                source_url="https://tiles.openfreemap.org/planet",
            )

        # HTTP /api/tile-proxy and /api/tile-proxy-b64 hard-reject upstream gzip bomb (502, never forwarded)
        with patch.object(
            self.svc.geo_gateway,
            "fetch_allowlisted_proxy_url",
            new=AsyncMock(return_value=(gzip_bomb, "application/json")),
        ):
            r_bomb = await self.client.get(
                "/api/tile-proxy?url=https://tiles.openfreemap.org/planet",
                headers={"Accept-Encoding": "gzip"},
            )
            self.assertEqual(r_bomb.status, 502)

            r_bomb_b64 = await self.client.get(
                "/api/tile-proxy-b64?url=https://tiles.openfreemap.org/planet",
            )
            self.assertEqual(r_bomb_b64.status, 502)

        # 2) Gzip-compressed .pbf vector tiles are 100% skipped with ZERO decompression on hot path
        fake_pbf_gz = gzip.compress(b"\x1a\x02hi" * 32)
        self.assertFalse(
            GeoGateway.is_tilejson_rewrite_candidate(
                "application/x-protobuf", "https://tiles.openfreemap.org/planet/14/1/2.pbf"
            )
        )
        self.assertFalse(
            GeoGateway.is_tilejson_rewrite_candidate(
                "application/octet-stream", "https://tiles.openfreemap.org/planet/14/1/2.pbf"
            )
        )
        self.assertFalse(
            GeoGateway.is_tilejson_rewrite_candidate(
                "application/vnd.mapbox-vector-tile", ""
            )
        )
        with patch.object(
            self.svc.geo_gateway,
            "fetch_allowlisted_proxy_url",
            new=AsyncMock(return_value=(fake_pbf_gz, "application/x-protobuf")),
        ), patch("core.geo_gateway.decompress_gzip_bounded") as spy_gw_decomp, patch(
            "transport.handlers_core.decompress_gzip_bounded"
        ) as spy_hc_decomp:
            r_pbf = await self.client.get(
                "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet/14/1/2.pbf",
                headers={"Accept-Encoding": "gzip"},
            )
            self.assertEqual(r_pbf.status, 200)
            self.assertEqual(r_pbf.headers.get("Content-Encoding"), "gzip")
            spy_gw_decomp.assert_not_called()
            spy_hc_decomp.assert_not_called()

        # 3) Loop-proxy guard + P2-1 query &/# escaping (preserving {z}/{x}/{y}) + 304 Vary header
        qs_tilejson = {
            "tilejson": "3.0.0",
            "tiles": [
                "https://tiles.maps.eox.at/wmts/1.0.0/planet/{z}/{x}/{y}.pbf?fmt=mvt&ver=2#frag",
                "https://tiles.maps.eox.at/wmts/1.0.0/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
            ],
        }
        raw_qs = json.dumps(qs_tilejson).encode("utf-8")
        out_qs, changed = GeoGateway.rewrite_tilejson_payload_urls(
            raw_qs,
            "application/json",
            "http://100.64.0.9:6322/map/api",
            source_url="https://tiles.maps.eox.at/wmts/1.0.0/planet",
        )
        self.assertTrue(changed)
        parsed_qs = json.loads(out_qs.decode("utf-8"))
        self.assertEqual(
            parsed_qs["tiles"][0],
            "http://100.64.0.9:6322/map/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet/{z}/{x}/{y}.pbf?fmt=mvt%26ver=2%23frag",
        )
        # Already proxied URL MUST NOT be double-wrapped
        self.assertEqual(
            parsed_qs["tiles"][1],
            "https://tiles.maps.eox.at/wmts/1.0.0/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
        )

        # Conditional 304 on rewritten TileJSON preserves Vary header (RFC 9110)
        with patch.object(
            self.svc.geo_gateway,
            "fetch_allowlisted_proxy_url",
            new=AsyncMock(return_value=(raw_qs, "application/json")),
        ):
            r_first = await self.client.get(
                "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
                headers={
                    "X-Forwarded-Proto": "http",
                    "X-Forwarded-Host": "100.64.0.9:6322",
                    "X-Forwarded-Prefix": "/map",
                    "Accept-Encoding": "identity",
                },
            )
            self.assertEqual(r_first.status, 200)
            etag = r_first.headers.get("ETag")
            self.assertTrue(etag)
            self.assertIn("X-Forwarded-Prefix", r_first.headers.get("Vary", ""))

            r_304 = await self.client.get(
                "/api/tile-proxy?url=https://tiles.maps.eox.at/wmts/1.0.0/planet",
                headers={
                    "X-Forwarded-Proto": "http",
                    "X-Forwarded-Host": "100.64.0.9:6322",
                    "X-Forwarded-Prefix": "/map",
                    "If-None-Match": etag,
                },
            )
            self.assertEqual(r_304.status, 304)
            self.assertIn("X-Forwarded-Prefix", r_304.headers.get("Vary", ""))

    # ------------------------------------------------- Hardening P0-2: WS + SSE dual broadcast for ui_prefs_updated
    async def test_atomic_preferences_role_isolation_and_host_retry(self) -> None:
        from unittest.mock import patch

        svc = self.svc
        initial = svc.get_ui_prefs()
        with self.assertRaises(ValueError):
            svc.update_ui_prefs({"dismiss_hint": "first", "map_layer_mode": "invalid"})
        self.assertEqual(svc.get_ui_prefs(), initial)
        await asyncio.gather(*(asyncio.to_thread(svc.update_ui_prefs, {"dismiss_hint": key}) for key in ("a", "b")))
        self.assertTrue({"a", "b"}.issubset(svc.get_ui_prefs()["dismissed_hints"]))

        rid, current, _, _ = svc.resolve_active_context()
        other, target, _, _ = svc.resolve_active_context("other")
        settings = {"role_id": other, "world_id": target.world_id, "ui_theme": "walnut", "route_line_mode": "ground_xray"}
        saved = await svc.update_settings(settings)
        self.assertEqual(saved["world"]["world_id"], target.world_id)
        self.assertEqual(saved["ui_prefs"]["route_line_mode"], "ground_xray")
        self.assertEqual(svc.storage.get_world(current.world_id), current)
        self.assertNotEqual(svc.get_ui_prefs(role_id=rid)["route_line_mode"], "ground_xray")
        with self.assertRaises(ValueError):
            await svc.update_settings({**settings, "role_id": rid})
        previous = dict(svc.config)
        stored = svc.storage.load_all_settings()
        with patch.object(svc.storage, "save_setting", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                await svc.update_settings({"ui_theme": "night"})
        self.assertEqual(svc.config, previous)
        self.assertEqual(svc.storage.load_all_settings(), stored)

        svc.attach_hooks(config_persist_fn=lambda _: False)
        pending = await svc.update_settings({"ui_theme": "night"})
        self.assertEqual(pending["host_status"], "pending")
        self.assertIn("ui_theme", svc.storage.get_setting("host_config_pending"))
        with self.assertRaises(ValueError):
            await svc.update_settings({"base_settings_revision": saved["settings_revision"], "ui_theme": "dawn"})
        attempts = []
        svc.attach_hooks(config_persist_fn=attempts.append)
        done = await svc.update_settings({})
        self.assertEqual(done["host_status"], "confirmed")
        self.assertEqual(attempts, [{"ui_theme": "night"}])
        self.assertEqual(svc.storage.get_setting("host_config_pending"), [])

    async def test_hardening_p0_2_ui_prefs_updated_broadcasts_to_both_ws_and_sse(self) -> None:
        ws_events: list[tuple[str, dict]] = []

        async def _ws_cb(ev_type: str, data: dict) -> None:
            ws_events.append((ev_type, dict(data)))

        self.svc.subscribe_ws(_ws_cb)
        sse_sub = self.svc.sse_hub.subscribe(scope_kind="private")
        try:
            # 1) POST /api/ui/prefs reaches BOTH WS and SSE subscribers
            r1 = await self.client.post("/api/ui/prefs", json={"map_layer_mode": "satellite"})
            self.assertEqual(r1.status, 200)
            await asyncio.sleep(0.05)

            ws_ui = [d for t, d in ws_events if t == "ui_prefs_updated"]
            self.assertTrue(
                any(d.get("map_layer_mode") == "satellite" for d in ws_ui),
                f"Expected WS ui_prefs_updated=satellite, got {ws_events}",
            )
            sse_frame = sse_sub.queue.get_nowait().decode("utf-8")
            self.assertIn("event: ui_prefs_updated", sse_frame)
            self.assertIn("satellite", sse_frame)

            # 2) POST /api/settings/update also reaches BOTH WS and SSE subscribers
            ws_events.clear()
            r2 = await self.client.post("/api/settings/update", json={"map_layer_mode": "night"})
            self.assertEqual(r2.status, 200)
            await asyncio.sleep(0.05)

            ws_ui2 = [d for t, d in ws_events if t == "ui_prefs_updated"]
            self.assertTrue(
                any(d.get("map_layer_mode") == "night" for d in ws_ui2),
                f"Expected WS ui_prefs_updated=night from settings/update, got {ws_events}",
            )
            sse_frame2 = sse_sub.queue.get_nowait().decode("utf-8")
            self.assertIn("event: ui_prefs_updated", sse_frame2)
            self.assertIn("night", sse_frame2)
        finally:
            self.svc.unsubscribe_ws(_ws_cb)
            self.svc.sse_hub.unsubscribe(sse_sub)

    # ------------------------------------------------- Tuning Guard: absent save_data query must NOT coerce to True / text tier
    async def test_tuning_performance_tuning_absent_save_data_stays_full(self) -> None:
        r = await self.client.get(
            "/api/performance/tuning?gpu_renderer=ANGLE+(Intel+Arc+140T)&gpu_tier=integrated&webgl2_supported=true&device_memory_gb=8&hardware_concurrency=16"
        )
        self.assertEqual(r.status, 200)
        data = (await r.json()).get("data", {})
        cli = (data.get("hardware") or {}).get("client") or {}
        self.assertIs(cli.get("save_data"), False, f"Absent save_data query must stay False, got {cli}")
        self.assertEqual(data.get("render_tier"), "auto")
        self.assertEqual(
            data.get("resolved_render_tier"),
            "full",
            f"Hardware WebGL2 client with absent save_data must resolve to full (not text), got {data.get('resolved_render_tier')}",
        )
        # Bare GET with no query params must also keep save_data=False
        r_bare = await self.client.get("/api/performance/tuning")
        self.assertEqual(r_bare.status, 200)
        bare_data = (await r_bare.json()).get("data", {})
        self.assertIs(((bare_data.get("hardware") or {}).get("client") or {}).get("save_data"), False)
        self.assertNotEqual(bare_data.get("resolved_render_tier"), "text")
