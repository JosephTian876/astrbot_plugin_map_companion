"""Comprehensive tests for:
1. AstrBot v4.29.4 Plugin-View Bridge route matching & PluginRequest.query handling
2. Configurable ``proxy_url`` validation, domestic bypass, env fallback, and persistence
3. SSRF-safe allowlisted tile/style proxy (blocking internal IPs, non-allowlisted hosts, Google 3D TOS)
4. Character avatar auto-sync from ``private_companion``, precedence chain, magic-byte/size/traversal guards
5. Alphabetical plugin load-order late-registration retry loop
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
import io
from PIL import Image

from avatar_host_fixture import AvatarHost

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main as plugin_main
from bridges.avatar_bridge import (
    CharacterAvatarBridge,
    MAX_AVATAR_UPLOAD_BYTES,
    detect_avatar_image_format,
    validate_avatar_filename,
    validate_custom_avatar_url,
)
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.proxy_config import (
    DEFAULT_PROXY_BYPASS_DOMAINS,
    is_ssrf_safe_proxy_target,
    normalize_bypass_domains,
    resolve_effective_proxy,
    should_bypass_proxy,
    validate_proxy_url,
)

def _picture(fmt):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format=fmt, quality=90)
    return buf.getvalue()


VALID_PNG = _picture("PNG")
VALID_JPEG = _picture("JPEG")
VALID_WEBP = _picture("WEBP")


def _astrbot_normalize_plugin_endpoint(endpoint: str) -> str:
    """Exact Python mirror of AstrBot ``PluginViewFrame.vue#normalizePluginEndpoint``."""
    if not isinstance(endpoint, str):
        raise ValueError("Plugin bridge endpoint must be a string.")
    trimmed = endpoint.strip().lstrip("/")
    if not trimmed:
        raise ValueError("Plugin bridge endpoint cannot be empty.")
    if any(ch in trimmed for ch in ("\\", "://", "?", "#")):
        raise ValueError("Plugin bridge endpoint is invalid.")
    segments = trimmed.split("/")
    if any((not seg or seg in (".", "..")) for seg in segments):
        raise ValueError("Plugin bridge endpoint is invalid.")
    return "/".join(segments)


def _astrbot_route_pattern(route: str) -> str:
    """Exact mirror of AstrBot ``dashboard/api/plugins.py#_plugin_api_route_pattern``."""
    normalized = route.strip()
    if not normalized.startswith("/"):
        normalized = f"/{normalized}"
    chunks: list[str] = []
    pos = 0
    for m in re.finditer(r"<(?:(path):)?([A-Za-z_][A-Za-z0-9_]*)>", normalized):
        chunks.append(re.escape(normalized[pos : m.start()]))
        name = m.group(2)
        chunks.append(f"(?P<{name}>.*)" if m.group(1) else f"(?P<{name}>[^/]+)")
        pos = m.end()
    chunks.append(re.escape(normalized[pos:]))
    return "".join(chunks)


class _FakeAstrBotMultiDict:
    """Mirrors ``astrbot.api.web.PluginMultiDict`` (only exposes .query, NO .args / .query_params)."""

    def __init__(self, pairs: dict[str, str]) -> None:
        self._data = dict(pairs)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __getitem__(self, key: str) -> str:
        return self._data[key]

    def __contains__(self, key: str) -> bool:
        return key in self._data


class _FakeAstrBotPluginRequest:
    """Mirrors ``astrbot.api.web.PluginRequestProxy``."""

    def __init__(self, method: str = "GET", query: dict[str, str] | None = None, body: dict[str, Any] | None = None):
        self.method = method
        self.query = _FakeAstrBotMultiDict(query or {})
        self.content_type = "application/json"
        self._body = body or {}

    async def json(self, default: Any = None) -> Any:
        return self._body if self._body is not None else default


class _FakeAstrBotContext:
    def __init__(self) -> None:
        self.registered_web_apis: list[tuple[str, Any, list[str], str]] = []

    def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))

    def match(self, endpoint: str, method: str) -> tuple[Any, dict[str, str]]:
        norm = _astrbot_normalize_plugin_endpoint(endpoint)
        req_path = f"/{plugin_main.PLUGIN_NAME}/{norm}"
        for route, handler, methods, _ in self.registered_web_apis:
            if method.upper() not in [m.upper() for m in methods]:
                continue
            matched = re.fullmatch(_astrbot_route_pattern(route), req_path)
            if matched:
                return handler, matched.groupdict()
        raise LookupError(f"Unmatched AstrBot plugin route: {method} {req_path}")


class _MockV2Runtime:
    """In-memory SQLite mirroring private_companion's reference_assets + reference_asset_payloads."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """
            CREATE TABLE reference_assets (
                owner_key TEXT, asset_id TEXT, kind TEXT, role TEXT, label TEXT,
                content_hash TEXT, size_bytes INTEGER, mime_type TEXT, media_ref TEXT,
                source TEXT, state TEXT, revision INTEGER, created_at TEXT, updated_at TEXT, position INTEGER
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE reference_asset_payloads (
                owner_key TEXT, asset_id TEXT, content_hash TEXT, size_bytes INTEGER,
                mime_type TEXT, content BLOB, created_at TEXT
            )
            """
        )

    def add_reference(
        self,
        *,
        asset_id: str,
        role: str,
        payload: bytes,
        position: int = 0,
        state: str = "active",
    ) -> None:
        self.conn.execute(
            "INSERT INTO reference_assets VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("role:companion", asset_id, "reference_image", role, role, "0" * 64, len(payload),
             "image/png", "", "operator", state, 1, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", position),
        )
        self.conn.execute(
            "INSERT INTO reference_asset_payloads VALUES (?,?,?,?,?,?,?)",
            ("role:companion", asset_id, "0" * 64, len(payload), "image/png", payload, "2026-12-01T00:00:00Z"),
        )
        self.conn.commit()

    def read_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def close(self) -> None:
        self.conn.close()


class _MockTogetherService:
    def __init__(self, cache_dir: Path, resolved_path: Path | None = None) -> None:
        self._avatar_cache_dir = cache_dir
        self._resolved_path = resolved_path

    async def resolve_avatar_path(self, bot_id: str = "") -> Path | None:
        return self._resolved_path


class _MockCompanionHostWithAvatar:
    def __init__(self, runtime: _MockV2Runtime | None = None, together: _MockTogetherService | None = None) -> None:
        self.registered: dict[str, dict[str, Any]] = {}

        class _NativeReg:
            def __init__(self, svc: _MockTogetherService | None) -> None:
                self._svc = svc

            def service(self, name: str) -> Any:
                return self._svc if name == "together" else None

        class _Controller:
            def __init__(self, rt: _MockV2Runtime | None, tog: _MockTogetherService | None) -> None:
                self.runtime = rt
                self.native_extensions = _NativeReg(tog)

        self.controller = _Controller(runtime, together)

    def register_world_provider(self, provider_id: str, **kwargs: Any) -> str:
        reg_id = f"reg_{provider_id}"
        self.registered[reg_id] = kwargs
        return reg_id

    def unregister_world_provider(self, reg_id: str) -> bool:
        return self.registered.pop(reg_id, None) is not None


class TestProxyConfigAndSSRF(unittest.TestCase):
    def test_proxy_url_validation_accepts_valid_and_rejects_malformed(self) -> None:
        self.assertEqual(validate_proxy_url(""), "")
        self.assertEqual(validate_proxy_url(None), "")
        self.assertEqual(validate_proxy_url("  http://127.0.0.1:7890/ "), "http://127.0.0.1:7890")
        self.assertEqual(validate_proxy_url("https://proxy.example.com:8443"), "https://proxy.example.com:8443")
        self.assertEqual(validate_proxy_url("socks5://127.0.0.1:10808"), "socks5://127.0.0.1:10808")
        self.assertEqual(validate_proxy_url("socks5h://127.0.0.1:10808"), "socks5h://127.0.0.1:10808")

        bad_inputs = [
            "127.0.0.1:7890",
            "ftp://127.0.0.1:21",
            "socks4://127.0.0.1:1080",
            "javascript:alert(1)",
            "http://:7890",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:7890/extra?a=1",
            "http://127.0.0.1:7890\r\nX-Injected: 1",
        ]
        for bad in bad_inputs:
            with self.assertRaises(ValueError, msg=f"Should reject malformed proxy_url: {bad!r}") as ctx:
                validate_proxy_url(bad)
            # Feedback must be clear Chinese
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in str(ctx.exception)))

    def test_domestic_bypass_and_env_fallback(self) -> None:
        proxy = "http://127.0.0.1:7890"
        # Domestic AMap & local loopback MUST bypass overseas proxy
        for bypassed in (
            "https://restapi.amap.com/v3/direction/walking",
            "https://webapi.amap.com/maps",
            "https://amap.com/foo",
            "http://localhost:6185/health",
            "http://127.0.0.1:18765/api/bootstrap",
            "http://[::1]:6185/",
            "http://192.168.1.20:8080/internal",
        ):
            self.assertTrue(should_bypass_proxy(bypassed, DEFAULT_PROXY_BYPASS_DOMAINS), bypassed)
            eff, mode = resolve_effective_proxy(bypassed, proxy_url=proxy, bypass_domains=DEFAULT_PROXY_BYPASS_DOMAINS)
            self.assertIsNone(eff)
            self.assertEqual(mode, "bypass")

        # Overseas endpoints MUST route through configured proxy
        for overseas in (
            "https://api.open-meteo.com/v1/forecast",
            "https://tile.openstreetmap.org/1/0/0.png",
            "https://tiles.openfreemap.org/planet/1/0/0.pbf",
            "https://nominatim.openstreetmap.org/search",
            "https://router.project-osrm.org/route/v1/foot/16.37,48.20;16.36,48.21",
            "https://evil-amap.com/track",  # suffix boundary check!
        ):
            self.assertFalse(should_bypass_proxy(overseas, DEFAULT_PROXY_BYPASS_DOMAINS), overseas)
            eff, mode = resolve_effective_proxy(overseas, proxy_url=proxy, bypass_domains=DEFAULT_PROXY_BYPASS_DOMAINS)
            self.assertEqual(eff, proxy)
            self.assertEqual(mode, "proxy")

        # Empty proxy_url falls back to env HTTPS_PROXY and respects NO_PROXY
        with patch.dict(os.environ, {"HTTPS_PROXY": "socks5://127.0.0.1:10808", "NO_PROXY": ".example.cn"}, clear=False):
            eff, mode = resolve_effective_proxy("https://api.open-meteo.com/v1/forecast", proxy_url="")
            self.assertEqual(eff, "socks5://127.0.0.1:10808")
            self.assertEqual(mode, "env")
            eff2, mode2 = resolve_effective_proxy("https://sub.example.cn/api", proxy_url="")
            self.assertIsNone(eff2)
            self.assertEqual(mode2, "direct")

        self.assertEqual(
            normalize_bypass_domains(" localhost, .amap.com ; *.tianditu.gov.cn \n RESTAPI.AMAP.COM "),
            ["localhost", ".amap.com", ".tianditu.gov.cn", "restapi.amap.com"],
        )

    def test_ssrf_safe_tile_proxy_allowlist_blocks_internal_and_commercial_urls(self) -> None:
        # Allowed open-source tile/style endpoints (OpenFreeMap live viewport vector 3D allowed; ZERO CARTO / commercial)
        for good in (
            "https://tiles.openfreemap.org/styles/liberty",
            "https://tiles.openfreemap.org/planet/20260101/14/8936/5681.pbf",
            "https://tile.openstreetmap.org/12/2234/1420.png",
            "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/4/5/8.jpg",
            "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/4/5/8.png",
            "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/4/5/8",
        ):
            ok, reason = is_ssrf_safe_proxy_target(good)
            self.assertTrue(ok, f"Expected allowlisted URL to pass: {good} ({reason})")

        # Blocked SSRF / internal / metadata / non-HTTPS / CARTO / invalid OpenFreeMap path / Google commercial TOS
        for bad in (
            "https://tiles.openfreemap.org/admin/secret",
            "https://a.basemaps.cartocdn.com/rastertiles/voyager/4/8/5.png",
            "http://127.0.0.1:6185/api/config",
            "https://127.0.0.1/secret",
            "https://169.254.169.254/latest/meta-data/",
            "https://10.0.0.1/admin",
            "https://[::1]/internal",
            "http://tile.openstreetmap.org/0/0/0.png",
            "file:///etc/passwd",
            "https://evil.example.com/0/0/0.png",
            "https://tile.openstreetmap.org.evil.com/0/0/0.png",
            "https://user:pass@tile.openstreetmap.org/0/0/0.png",
            "https://tile.openstreetmap.org:8443/0/0/0.png",
            "https://tile.googleapis.com/v1/3dtiles/root.json",
        ):
            ok, _reason = is_ssrf_safe_proxy_target(bad)
            self.assertFalse(ok, f"SSRF guard MUST block: {bad}")


class TestAstrBotBridgeAvatarAndRetry(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def test_astrbot_bridge_routes_query_extraction_and_mcbridge_style(self) -> None:
        ctx = _FakeAstrBotContext()
        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=self.tmp_path):
            plugin = plugin_main.MapCompanionPlugin(
                context=ctx,
                config={"enabled": True, "enable_standalone_server": False, "enable_companion_bridge": False},
            )
        try:
            # Verify all core frontend endpoints pass AstrBot's exact normalizePluginEndpoint & route matcher
            for ep, method in (
                ("page/bootstrap", "GET"),
                ("page/state", "GET"),
                ("page/scene", "GET"),
                ("page/tile-style/muji_paper", "GET"),
                ("page/tiles-b64/osm/1/2/3", "GET"),
                ("page/tile-proxy-b64", "GET"),
                ("page/proxy/test", "POST"),
                ("page/settings/update", "POST"),
                ("page/avatar/info", "GET"),
                ("page/avatar/data", "GET"),
                ("page/avatar/character", "GET"),
                ("page/avatar/upload", "POST"),
                ("page/avatar/sync", "POST"),
                ("page/travel/queue-next", "POST"),
                ("page/travel/continue-next", "POST"),
                ("page/world/familiarity", "POST"),
                ("page/indoor/update", "POST"),
            ):
                handler, params = ctx.match(ep, method)
                self.assertTrue(callable(handler), f"Route {method} {ep} must resolve")

            # Confirm _dashboard_query reads AstrBot's PluginRequest.query (e.g. scope=group privacy strip!)
            fake_req = _FakeAstrBotPluginRequest("GET", query={"scope": "group"})
            with patch.object(plugin_main, "astrbot_web_request", fake_req):
                res = await plugin._api_bootstrap()
            self.assertEqual(res["status"], "ok")
            self.assertIsNone(res["data"]["user_home"])
            self.assertIsNone(res["data"]["scene_snapshot"]["distance_arc"])
            self.assertFalse(res["data"]["scene_snapshot"]["co_present"])

            # Confirm tile-style with bridge=1 emits mcbridge:// tile template
            fake_style_req = _FakeAstrBotPluginRequest("GET", query={"bridge": "1"})
            with patch.object(plugin_main, "astrbot_web_request", fake_style_req):
                style = await plugin._api_tile_style("muji_paper")
            self.assertEqual(
                style["sources"]["companion-basemap"]["tiles"][0],
                "mcbridge://tiles/osm/{z}/{x}/{y}",
            )

            # Confirm settings/update rejects malformed proxy_url cleanly through Dashboard bridge
            bad_proxy_req = _FakeAstrBotPluginRequest("POST", body={"proxy_url": "ftp://bad-proxy:21"})
            with patch.object(plugin_main, "astrbot_web_request", bad_proxy_req):
                bad_res = await plugin._api_settings_update()
            self.assertEqual(bad_res["status"], "error")
            self.assertIn("不支持的代理协议", bad_res["message"])
        finally:
            plugin.service.close()

    async def test_avatar_auto_sync_precedence_and_upload_security_http(self) -> None:
        service = MapCompanionService(
            data_dir=self.tmp_path / "data",
            plugin_root=ROOT,
            offline_weather_only=True,
            config={"enabled": True, "default_preset": "modern_apartment"},
        )
        rt = _MockV2Runtime()
        # Add non-identity first, then identity second -> identity MUST win!
        rt.add_reference(asset_id="ref_outfit", role="outfit", payload=VALID_JPEG, position=0)
        rt.add_reference(asset_id="ref_identity", role="identity", payload=VALID_PNG, position=1)
        granted = AvatarHost(VALID_PNG)
        granted.controller = _MockCompanionHostWithAvatar(runtime=rt).controller
        host_v2 = granted.window

        avatar_bridge = CharacterAvatarBridge(
            service,
            host_api_fn=lambda: host_v2,
            companion_connected_fn=lambda: True,
        )
        service.attach_hooks(avatar_info_fn=avatar_bridge.get_avatar_info)
        server = MapWebServer(service, host="127.0.0.1", port=18940, avatar_bridge=avatar_bridge)
        port = await server.start()
        base = f"http://127.0.0.1:{port}"

        try:
            # 1. Before sync: graceful fallback to monogram
            info0 = avatar_bridge.get_avatar_info()
            self.assertEqual(info0["source"], "monogram")
            self.assertFalse(info0["has_image"])

            # 2. Only the authorized role profile can provide an image.
            sync_res = await avatar_bridge.sync_from_companion()
            self.assertTrue(sync_res["ok"])
            self.assertTrue(sync_res["synced"])
            self.assertEqual(sync_res["avatar"]["source"], "companion_sync")
            self.assertEqual(sync_res["avatar"]["mime_type"], "image/png")
            self.assertTrue(sync_res["avatar"]["data_url"].startswith("data:image/png;base64,"))

            # 3. The unrelated cache cannot replace the authorized image.
            tog_dir = self.tmp_path / "together_cache"
            tog_dir.mkdir(parents=True, exist_ok=True)
            (tog_dir / "qq-123456.jpg").write_bytes(VALID_JPEG)
            host_tog = _MockCompanionHostWithAvatar(runtime=None, together=_MockTogetherService(tog_dir))
            tog_res = await avatar_bridge.sync_from_companion(host_api=host_tog)
            self.assertFalse(tog_res["ok"])
            self.assertEqual(tog_res["avatar"]["mime_type"], "image/png")
            granted.image = VALID_JPEG
            self.assertTrue((await avatar_bridge.sync_from_companion())["ok"])

            # 4. HTTP endpoints: avatar serving, ETag 304, SSRF tile-proxy 403, invalid upload 400
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base}/api/avatar/character") as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(r.content_type, "image/jpeg")
                    etag = r.headers.get("ETag")
                    self.assertTrue(bool(etag))
                    self.assertEqual(await r.read(), VALID_JPEG)

                async with client.get(f"{base}/api/avatar/character", headers={"If-None-Match": etag}) as r:
                    self.assertEqual(r.status, 304)

                # Reject non-image (fake PNG containing HTML/script) with 400
                fake_b64 = base64.b64encode(b"<html><script>alert(1)</script></html>").decode("ascii")
                async with client.post(f"{base}/api/avatar/upload", json={"base64": fake_b64, "filename": "x.png"}) as r:
                    self.assertEqual(r.status, 400)

                # Reject path-traversal filename with 400
                valid_b64 = base64.b64encode(VALID_WEBP).decode("ascii")
                async with client.post(
                    f"{base}/api/avatar/upload",
                    json={"base64": valid_b64, "filename": "../../evil.webp"},
                ) as r:
                    self.assertEqual(r.status, 400)

                # Reject oversized upload (> 5 MB) with 400
                oversized_b64 = base64.b64encode(VALID_PNG + b"\x00" * (MAX_AVATAR_UPLOAD_BYTES + 100)).decode("ascii")
                async with client.post(
                    f"{base}/api/avatar/upload",
                    json={"base64": oversized_b64, "filename": "huge.png"},
                ) as r:
                    self.assertEqual(r.status, 400)

                # Valid WebP upload succeeds & switches to custom_upload
                async with client.post(
                    f"{base}/api/avatar/upload",
                    json={"base64": valid_b64, "filename": "companion.webp"},
                ) as r:
                    self.assertEqual(r.status, 200)
                    up_json = await r.json()
                    self.assertEqual(up_json["data"]["avatar"]["source"], "custom_upload")
                    self.assertEqual(up_json["data"]["avatar"]["mime_type"], "image/webp")

                # Mode switching: auto_sync restores companion_sync, custom restores custom_upload!
                async with client.post(f"{base}/api/settings/update", json={"character_avatar_mode": "auto_sync"}) as r:
                    self.assertEqual(r.status, 200)
                    j = await r.json()
                    self.assertEqual(j["data"]["avatar"]["source"], "companion_sync")

                async with client.post(f"{base}/api/settings/update", json={"character_avatar_mode": "custom"}) as r:
                    self.assertEqual(r.status, 200)
                    j = await r.json()
                    self.assertEqual(j["data"]["avatar"]["source"], "custom_upload")

                # SSRF tile proxy rejects internal IP & non-allowlisted domain with 403
                async with client.get(f"{base}/api/tile-proxy", params={"url": "http://127.0.0.1:6185/api/config"}) as r:
                    self.assertEqual(r.status, 403)
                async with client.get(f"{base}/api/tile-proxy", params={"url": "https://evil.example.com/a.png"}) as r:
                    self.assertEqual(r.status, 403)

                # Settings update rejects malformed proxy_url & javascript: avatar URL with 400
                async with client.post(f"{base}/api/settings/update", json={"proxy_url": "bad://host"}) as r:
                    self.assertEqual(r.status, 400)
                async with client.post(f"{base}/api/settings/update", json={"character_avatar_url": "javascript:alert(1)"}) as r:
                    self.assertEqual(r.status, 400)
                # Valid proxy_url + bypass_domains persists cleanly!
                async with client.post(
                    f"{base}/api/settings/update",
                    json={"proxy_url": "http://127.0.0.1:7890", "proxy_bypass_domains": ["localhost", ".amap.com"]},
                ) as r:
                    self.assertEqual(r.status, 200)
                    saved_cfg = (await r.json())["data"]["config"]
                    self.assertEqual(saved_cfg["proxy_url"], "http://127.0.0.1:7890")
                    self.assertEqual(saved_cfg["proxy_bypass_domains"], ["localhost", ".amap.com"])
        finally:
            await server.stop()
            rt.close()
            service.close()

    async def test_late_companion_registration_retry_loop_and_clean_terminate(self) -> None:
        """Simulate alphabetical load order: private_companion appears AFTER map_companion boots."""
        rt = _MockV2Runtime()
        rt.add_reference(asset_id="ref_late", role="identity", payload=VALID_PNG, position=0)
        late_host = _MockCompanionHostWithAvatar(runtime=rt)
        available_holder: dict[str, Any] = {"api": None}

        with (
            patch.object(plugin_main.StarTools, "get_data_dir", return_value=self.tmp_path / "late"),
            patch("bridges.companion_bridge.discover_private_companion_api", side_effect=lambda: available_holder["api"]),
            patch.object(plugin_main, "discover_private_companion_api", side_effect=lambda: available_holder["api"]),
        ):
            plugin = plugin_main.MapCompanionPlugin(
                context=None,
                config={"enabled": True, "enable_standalone_server": False, "enable_companion_bridge": True},
            )
            plugin._companion_retry_interval = 0.02
            plugin._companion_retry_max_attempts = 20
            await plugin.initialize()
            try:
                self.assertFalse(plugin.companion_bridge.is_connected)
                self.assertIsNotNone(plugin._companion_retry_task)

                # Simulate private_companion finishing boot 50ms later!
                await asyncio.sleep(0.05)
                available_holder["api"] = late_host
                await asyncio.sleep(0.12)

                self.assertTrue(plugin.companion_bridge.is_connected)
                self.assertEqual(len(late_host.registered), 1)
                # Registration without a role identity grant must never expose private assets.
                av = plugin.avatar_bridge.get_avatar_info()
                self.assertEqual(av["source"], "monogram")
                self.assertFalse(av["has_image"])
            finally:
                await plugin.terminate()
                rt.close()
                self.assertIsNone(plugin._companion_retry_task)
                self.assertFalse(plugin.companion_bridge.is_connected)


if __name__ == "__main__":
    unittest.main()
