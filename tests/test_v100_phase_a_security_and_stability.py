"""Phase A P0 Security, Supply Chain, and Backend Stability regression suite."""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import tempfile
import threading
import time
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

import main as map_main
from bridges import gateway_mount, http_transport, scene_whisper
from bridges.companion_bridge import CompanionBridge
from bridges.memory_bridge import MemoryBridge
from bridges.scene_art import common as scene_art_common
from bridges.tunnel import QuickTunnelManager
from bridges.web_server import AUTH_COOKIE_NAME, MapWebServer
from core.expansion_hub import EXPANSION_PACK_CATALOG, ExpansionPackHub
from core.map_service import MapCompanionService
from core.proxy_config import validate_public_http_url


def _make_plugin(tmp_path: Path, config: dict[str, Any] | None = None) -> map_main.MapCompanionPlugin:
    svc = MapCompanionService(data_dir=tmp_path / "map_data", offline_weather_only=True, config=config or {})
    plugin = map_main.MapCompanionPlugin.__new__(map_main.MapCompanionPlugin)
    plugin.enabled = True
    plugin.config = dict(svc.config)
    plugin.service = svc
    plugin.web_server = MapWebServer(service=svc, host="127.0.0.1", port=18765)
    plugin.web_server.bound_port = 18765
    plugin.tunnel_manager = SimpleNamespace(status=lambda: {"running": True, "public_url": "https://pub.example.com"})
    plugin.companion_bridge = CompanionBridge(svc)
    plugin.memory_bridge = MemoryBridge(svc)
    plugin.scene_art_bridge = SimpleNamespace(shutdown_art_jobs=lambda: None)
    return plugin


# ---------------------------------------------------------------------------
# 1. Stranger private DM blocked; owner gets single-use 5-min ?code= URL
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_plugin_disable_and_bridge_disable_keep_distinct_boundaries(tmp_path: Path) -> None:
    with patch.object(map_main.StarTools, "get_data_dir", side_effect=AssertionError):
        disabled = map_main.MapCompanionPlugin(None, {"enabled": False})
        await disabled.initialize()
        assert not disabled.runtime_ready and disabled.extension_api is None
        req = SimpleNamespace(tools=[{"name": "map_observe"}, {"name": "other"}])
        await disabled.on_llm_request_ambient_world(None, req)
        assert req.tools == [{"name": "other"}]
        await disabled.terminate()
    with (
        patch.object(map_main.StarTools, "get_data_dir", return_value=tmp_path),
        patch("bridges.companion_bridge.discover_private_companion_api") as companion,
        patch("bridges.memory_bridge.discover_memory_companion_bridge") as memory,
    ):
        plugin = map_main.MapCompanionPlugin(None, {
            "enabled": True, "enable_standalone_server": False, "enable_companion_bridge": False,
            "enable_online_routing": False,
        })
        try:
            await plugin.initialize()
            assert plugin.runtime_ready
            boot = await plugin.service.get_bootstrap()
            assert boot["world"] and not boot["companion_connected"]
            assert not plugin.companion_bridge.try_register()
        finally:
            await plugin.terminate()
        companion.assert_not_called()
        memory.assert_not_called()


@pytest.mark.asyncio
async def test_private_dm_owner_gate_and_single_use_code_exchange(tmp_path: Path) -> None:
    plugin = _make_plugin(tmp_path, config={"owner_user_ids": ["owner_42"]})
    try:
        # Non-owner stranger in private DM gets public_dm summary ONLY (zero links/codes/tokens!)
        stranger_ev = SimpleNamespace(
            message_str="/地图",
            is_private_chat=lambda: True,
            is_admin=lambda: False,
            get_sender_id=lambda: "stranger_999",
        )
        stranger_text = await plugin._handle_map_command(stranger_ev)
        assert "http://" not in stranger_text
        assert "https://" not in stranger_text
        assert "token=" not in stranger_text
        assert "code=" not in stranger_text
        assert "pub.example.com" not in stranger_text
        plugin.service.config.update(
            allow_group_world_mutations=True, group_mutation_ids=["chosen"], group_mutation_actions=["map_move_to_place"],
        )
        for event in (stranger_ev, SimpleNamespace(is_private_chat=lambda: True), None):
            assert plugin._group_scope_blocked_message(event, "map_move_to_place")
            with patch.object(plugin.service, "check_world", return_value={}) as query:
                await plugin.map_check_world(event, mode="album")
                assert query.call_args.kwargs["scope"] == "group"
        group = SimpleNamespace(is_private_chat=lambda: False, get_group_id=lambda: "chosen")
        assert not plugin._group_scope_blocked_message(group, "map_move_to_place")
        assert plugin._group_scope_blocked_message(group, "map_generate_scene_art")
        stranger_ev.unified_msg_origin = "fake:friend:other"
        with patch.object(plugin.companion_bridge, "get_private_chat_binding", return_value={
            "bound": True, "user_id": "stranger_999", "umo": "fake:friend:bound",
        }):
            assert plugin._resolve_access_scope(stranger_ev) == "public_dm"
            stranger_ev.unified_msg_origin = "fake:friend:bound"
            assert plugin._resolve_access_scope(stranger_ev) == "private"
        stranger_ev.unified_msg_origin = ""

        # Stranger cannot run mutating subcommands in private DM
        stranger_mut = SimpleNamespace(
            message_str="/地图 同行",
            is_private_chat=lambda: True,
            is_admin=lambda: False,
            get_sender_id=lambda: "stranger_999",
        )
        mut_out = await plugin._handle_map_command(stranger_mut)
        assert "管理员" in mut_out or "私聊" in mut_out or "主人" in mut_out

        # Owner matched via owner_user_ids receives single-use ?code= URL (never ?token=)
        owner_ev = SimpleNamespace(
            message_str="/地图",
            is_private_chat=lambda: True,
            is_admin=lambda: False,
            get_sender_id=lambda: "owner_42",
        )
        owner_text = await plugin._handle_map_command(owner_ev)
        assert "?token=" not in owner_text
        assert "?code=" in owner_text

        # Verify ?code= exchanges ONCE via 302 + HttpOnly SameSite=Strict cookie, then replays 401
        entry_url = plugin.web_server.issue_one_time_entry_url("http://127.0.0.1:18765/")
        code = entry_url.split("?code=")[1]
        async with TestClient(TestServer(plugin.web_server.app)) as client:
            r1 = await client.get(f"/?code={code}", allow_redirects=False)
            assert r1.status == 302
            assert r1.headers.get("Location") == "/"
            cookie = r1.cookies.get(AUTH_COOKIE_NAME)
            assert cookie is not None
            assert cookie["httponly"]
            assert cookie["samesite"] == "Strict"
            assert str(cookie["max-age"]) == "86400"

            # Replaying the exact same single-use code on a fresh session (no cookie) must fail!
            client.session.cookie_jar.clear()
            r2 = await client.get(
                f"/?code={code}",
                allow_redirects=False,
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            assert r2.status == 401
    finally:
        plugin.service.close()


# ---------------------------------------------------------------------------
# 2. Group-scope strict redaction (home coords, proxy, amap, tunnel, custom API)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_group_scope_redacts_home_proxy_amap_and_tunnel(tmp_path: Path) -> None:
    svc = MapCompanionService(
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={
            "user_home_lat": 31.2304,
            "user_home_lon": 121.4737,
            "user_home_city": "SecretHomeCity",
            "user_home_label": "SecretApt404",
            "proxy_url": "http://fixture:proxy-marker@test.invalid:7890",
            "http_proxy": "http://fixture:proxy-marker@test.invalid:7890",
            "proxy_bypass_domains": "internal.corp",
            "custom_image_api_url": "https://img.example.com/v1",
            "amap_js_key": "amap-key-secret",
            "amap_security_code": "amap-jscode-secret",
            "companion_dashboard_url": "https://dash.example.com/cottage",
        },
    )
    svc.attach_hooks(
        tunnel_status_fn=lambda: {"running": True, "public_url": "https://secret-tunnel.trycloudflare.com"}
    )
    try:
        priv = await svc.get_bootstrap(scope="private")
        assert priv["config"]["amap_security_code_configured"] is True
        assert "amap_security_code" not in priv["config"]
        assert priv["tunnel"]["public_url"] == "https://secret-tunnel.trycloudflare.com"

        grp = await svc.get_bootstrap(scope="group")
        cfg = grp["config"]
        assert cfg["user_home_lat"] is None
        assert cfg["user_home_lng"] is None
        assert cfg["user_home_city"] == ""
        assert cfg["proxy_url"] == ""
        assert cfg["http_proxy"] == ""
        assert cfg["proxy_bypass_domains"] == []
        assert cfg["custom_image_api_url"] == ""
        assert cfg["amap_js_key"] == ""
        assert "amap_security_code" not in cfg
        assert cfg["companion_dashboard_url"] == ""
        assert grp["tunnel"]["public_url"] == ""
        assert grp["tunnel"]["running"] is False
        assert grp["server_boot_id"]
        for response in (grp, priv, svc.list_expansion_packs(), await svc.get_state(scope="group")):
            assert "proxy-marker" not in str(response)
        assert "proxy-marker" not in str(await svc.test_proxy({"proxy_url": "invalid-proxy-marker"}))
        with patch("core.proxy_config.probe_proxy_tcp_sync", return_value=False):
            assert "proxy-marker" not in str(await svc.test_proxy())
        with patch("core.proxy_config.probe_proxy_tcp_sync", return_value=True):
            with patch("core.proxy_config.http_get_bytes", side_effect=OSError("proxy-marker")):
                assert "proxy-marker" not in str(await svc.test_proxy())
            with patch("core.proxy_config.http_get_bytes", return_value=(200, b"", "text/plain")):
                result = await svc.test_proxy()
                assert result["reachable"] and "proxy-marker" not in str(result)
        saved = await svc.update_settings({"proxy_url": "", "ui_theme": "dawn", "scope": "group"})
        assert "proxy-marker" not in str(saved) and not saved["config"]["amap_js_key"]
        assert "proxy-marker" in svc.config["proxy_url"]
        await svc.update_settings({"clear_proxy": True})
        assert not svc.config["proxy_url"] and not svc.config["http_proxy"]
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 3. Supply chain: packs-v1.0.0, SHA-256 enforcement, SSRF, Zip-Bomb, >29.2MB streaming
# ---------------------------------------------------------------------------
def test_expansion_hub_urls_sha256_ssrf_and_zip_bomb(tmp_path: Path) -> None:
    for pack in EXPANSION_PACK_CATALOG:
        assert "packs-v3.4.0" not in pack.proxy_url_template
        assert "packs-v1.0.0" in pack.proxy_url_template
        assert "packs-v1.0.0" in pack.mirror_url_template
        assert len(pack.expected_sha256) == 64
        int(pack.expected_sha256, 16)
    geocoder_pack = next(p for p in EXPANSION_PACK_CATALOG if p.pack_id == "pack_offline_geocoder_routing_v1")
    notices_text = " ".join(
        f"{n.get('name', '')} {n.get('license', '')} {n.get('copyright', '')}" for n in geocoder_pack.notices
    )
    assert "CC-BY-4.0" in notices_text and "GeoNames" in notices_text

    # SSRF validator blocks private/loopback/metadata/hex/int/non-http URLs
    for bad_url in (
        "http://127.0.0.1:6185/api/config",
        "http://localhost:8080/pack.zip",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/pack.zip",
        "http://0x7f000001/pack.zip",
        "file:///etc/passwd",
        "ftp://example.com/pack.zip",
    ):
        with pytest.raises(ValueError):
            validate_public_http_url(bad_url)

    hub = ExpansionPackHub(data_dir=tmp_path)
    # Online download without SHA-256 must be rejected
    with pytest.raises(ValueError, match="sha256"):
        hub.download_pack_sync(
            "pack_offline_geo_hd_v1",
            source_url="https://example.com/custom.zip",
            expected_sha256="",
            allow_private_urls=True,
        )

    # SSRF blocked on custom source_url by default
    with pytest.raises(ValueError):
        hub.download_pack_sync(
            "pack_offline_geo_hd_v1",
            source_url="http://127.0.0.1:6185/secret.zip",
            expected_sha256="a" * 64,
        )

    # Redirect-to-loopback blocked by _SafeRedirectHandler
    class _RedirectHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:6185/secret")
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with pytest.raises(ValueError):
            hub.download_pack_sync(
                "pack_offline_geo_hd_v1",
                source_url=f"http://127.0.0.1:{srv.server_address[1]}/redirect",
                expected_sha256="a" * 64,
                allow_private_urls=False,
            )
    finally:
        srv.shutdown()
        srv.server_close()

    # Zip-Bomb actual-written-bytes cap catches oversized extraction even under tight cap
    bomb_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("geo/big.bin", b"A" * (2 * 1024 * 1024))
    with patch("core.expansion_hub.MAX_UNCOMPRESSED_BYTES", 512 * 1024):
        with pytest.raises(ValueError):
            hub.import_pack_file("pack_offline_geo_hd_v1", bomb_zip)

    # Gateway mount body limit for /api/packs/import is >= 512 MiB (no 413 on 29.2MB+ packs)
    assert gateway_mount.MAP_PROXY_PACK_IMPORT_MAX_BODY_BYTES >= 512 * 1024 * 1024


@pytest.mark.asyncio
async def test_streaming_multipart_pack_import_no_413(tmp_path: Path) -> None:
    svc = MapCompanionService(data_dir=tmp_path / "map_data", offline_weather_only=True)
    server = MapWebServer(svc, host="127.0.0.1", port=18769)
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("geocoder/index.bin", b"GEOX" + b"B" * 4096)
    raw_zip = zip_buf.getvalue()
    try:
        async with TestClient(TestServer(server.app)) as client:
            form = aiohttp.FormData()
            form.add_field("pack_id", "pack_offline_geocoder_routing_v1")
            form.add_field("file", raw_zip, filename="pack_offline_geocoder_routing_v1.zip", content_type="application/zip")
            r = await client.post("/api/packs/import", data=form)
            assert r.status == 200
            body = await r.json()
            assert body["status"] == "ok"
            assert body["data"]["ok"] is True
            assert body["data"]["pack"]["pack_id"] == "pack_offline_geocoder_routing_v1"
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 4. QuickTunnelManager enable_quick_tunnel=False + pure-Python EXIF strip
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_quick_tunnel_disabled_guard_and_pure_python_exif_strip() -> None:
    tm = QuickTunnelManager(enabled=False)
    with patch("asyncio.create_subprocess_exec") as mock_exec:
        out = await tm.start("http://127.0.0.1:18765")
        assert out["running"] is False
        assert "enable_quick_tunnel=false" in out["last_error"]
        mock_exec.assert_not_called()

    # Build a synthetic JPEG containing APP1 (EXIF GPS) and COM secret comment
    exif_payload = b"Exif\x00\x00SECRET_GPS_LAT_31_2304"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif_payload) + 2) + exif_payload
    com_payload = b"SECRET_CAMERA_COMMENT"
    com = b"\xff\xfe" + struct.pack(">H", len(com_payload) + 2) + com_payload
    sof_body = b"\x08\x00\x01\x00\x01\x01\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof_body) + 2) + sof_body
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x00"
    fake_jpg = b"\xff\xd8" + app1 + com + sof0 + sos + b"\xff\xd9"

    # Build a synthetic PNG containing tEXt + eXIf chunks
    def _png_chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    ihdr = _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = _png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    text_chunk = _png_chunk(b"tEXt", b"Comment\x00SECRET_PNG_META")
    exif_chunk = _png_chunk(b"eXIf", b"MM\x00\x2aSECRET_PNG_EXIF")
    iend = _png_chunk(b"IEND", b"")
    fake_png = b"\x89PNG\r\n\x1a\n" + ihdr + text_chunk + exif_chunk + idat + iend

    with patch.object(scene_art_common, "Image", None):
        clean_jpg, jpg_mime, jpg_ext = scene_art_common.sanitize_and_strip_exif(fake_jpg)
        assert jpg_mime == "image/jpeg" and jpg_ext == "jpg"
        assert b"SECRET_GPS_LAT" not in clean_jpg
        assert b"SECRET_CAMERA_COMMENT" not in clean_jpg
        assert clean_jpg.startswith(b"\xff\xd8") and clean_jpg.endswith(b"\xff\xd9")

        clean_png, png_mime, png_ext = scene_art_common.sanitize_and_strip_exif(fake_png)
        assert png_mime == "image/png" and png_ext == "png"
        assert b"SECRET_PNG_META" not in clean_png
        assert b"SECRET_PNG_EXIF" not in clean_png
        assert clean_png.startswith(b"\x89PNG\r\n\x1a\n")


# ---------------------------------------------------------------------------
# 5. custom_image_api_url SSRF + key clear + offline_packs loopback guard
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_custom_image_api_ssrf_and_offline_packs_loopback_guard(tmp_path: Path) -> None:
    svc = MapCompanionService(data_dir=tmp_path / "map_data", offline_weather_only=True)
    try:
        main = threading.current_thread()

        def invalid_dns(*args, **kwargs):
            assert threading.current_thread() is not main
            raise OSError("unavailable")

        before = svc.storage.load_all_settings()
        with patch("core.proxy_config.socket.getaddrinfo", side_effect=invalid_dns):
            with pytest.raises(ValueError, match="解析失败"):
                await svc.update_settings({"custom_image_api_url": "https://img.example/v1"})
            with pytest.raises(ValueError, match="解析失败"):
                await svc.expansion_hub.start_download(
                    "pack_offline_geo_hd_v1", source_url="https://download.example/map.zip"
                )
        assert not svc.expansion_hub._jobs
        assert svc.storage.load_all_settings() == before

        with pytest.raises(ValueError):
            await svc.update_settings({"custom_image_api_url": "http://127.0.0.1:6185/v1"})
        with pytest.raises(ValueError):
            await svc.update_settings({"custom_image_api_url": "http://169.254.169.254/v1"})

        # Set valid URL + key, then change URL without passing key -> key MUST auto-clear!
        with patch("core.proxy_config.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            await svc.update_settings(
                {
                    "custom_image_api_url": "https://img-a.example.com/v1",
                    "custom_image_api_key": "sk-secret-key-123",
                }
            )
            assert svc.config.get("custom_image_api_key") == "sk-secret-key-123"
            await svc.update_settings({"custom_image_api_url": "https://img-b.example.com/v1"})
            assert svc.config.get("custom_image_api_key") == ""

        # Non-loopback client calling /api/offline-packs/mount or /api/offline-settings gets 403
        server = MapWebServer(svc, host="127.0.0.1", port=18771)
        async with TestClient(TestServer(server.app)) as client:
            hdrs = {
                "X-Map-Companion-Token": server.auth_token,
                "X-Forwarded-For": "203.0.113.50",
            }
            r_mount = await client.post("/api/offline/packs/mount", json={"path": str(tmp_path)}, headers=hdrs)
            assert r_mount.status == 403
            r_off = await client.post("/api/offline/settings", json={"offline_packs_dir": str(tmp_path)}, headers=hdrs)
            assert r_off.status == 403
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 6. Stability: embed_fn wired, terminate() shutdown_art_jobs, whisper 90s,
#    proxy circuit breaker, O(1) CEP globe telemetry, device sync RuntimeError
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_phase_a_stability_hooks_circuit_breaker_and_telemetry(tmp_path: Path) -> None:
    # 1. scene_whisper timeout lifted to >= 60s
    assert scene_whisper.WHISPER_LLM_TIMEOUT_SECONDS >= 60.0

    # 2. embed_fn wired into prototype_router via attach_hooks
    svc = MapCompanionService(data_dir=tmp_path / "map_data", offline_weather_only=True)
    try:
        def _fake_embed(texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        svc.attach_hooks(embed_fn=_fake_embed)
        router = svc._resolve_routine_prototype_router()
        assert router is not None
        assert router._embed_fn is _fake_embed

        # 3. user_device_sync RuntimeError recovery resets flag cleanly when loop closes mid-call
        loop_hits = {"called": 0}

        class _ClosedLoop:
            def is_closed(self) -> bool:
                return False

            def is_running(self) -> bool:
                return True

            def call_soon_threadsafe(self, *_args: Any, **_kwargs: Any) -> None:
                loop_hits["called"] += 1
                raise RuntimeError("Event loop is closed")

        svc._main_event_loop = _ClosedLoop()  # type: ignore[assignment]
        svc._device_io_flush_scheduled = False
        await asyncio.to_thread(
            svc._schedule_deferred_device_io,
            persist_loc=None,
            needs_persist=False,
            immediate=True,
        )
        await asyncio.sleep(0.08)
        assert loop_hits["called"] == 1
        assert svc._device_io_flush_scheduled is False

        # 4. CEP globe telemetry cache is O(1) and skips host re-entry during get_state
        bridge = CompanionBridge(svc)
        reentry_hits = 0

        def _slow_host_snapshot() -> dict[str, Any]:
            nonlocal reentry_hits
            reentry_hits += 1
            return {}

        svc.attach_hooks(companion_snapshot_fn=_slow_host_snapshot)
        out = bridge._get_cep_globe_telemetry()
        assert isinstance(out, dict)
        assert out.get("provider_id") == "astrbot_plugin_map_companion"
        assert isinstance(out.get("primary"), dict)
        assert reentry_hits == 0
    finally:
        svc.close()

    # 5. Proxy circuit breaker trips after threshold consecutive connect failures
    pool_key = (999999, "http://127.0.0.1:19999")
    http_transport._record_proxy_circuit_success(pool_key)
    for _ in range(http_transport._PROXY_CIRCUIT_FAILURE_THRESHOLD):
        http_transport._record_proxy_circuit_failure(pool_key, ConnectionRefusedError("refused"))
    with pytest.raises(RuntimeError, match="Proxy circuit open"):
        http_transport._check_proxy_circuit(pool_key)
    http_transport._record_proxy_circuit_success(pool_key)

    # 6. terminate() invokes scene_art_bridge.shutdown_art_jobs()
    plugin = _make_plugin(tmp_path / "term")
    called = {"shutdown": False}

    async def _shutdown_art() -> None:
        called["shutdown"] = True

    plugin.extension_api = None
    plugin._companion_retry_task = None
    plugin._companion_backfill_task = None
    plugin.scene_art_bridge = SimpleNamespace(shutdown_art_jobs=_shutdown_art)
    plugin.companion_bridge = SimpleNamespace(aclose=lambda: asyncio.sleep(0))
    plugin.memory_bridge = SimpleNamespace(drain_pending_tasks=lambda: asyncio.sleep(0))
    plugin.tunnel_manager = SimpleNamespace(stop=lambda: asyncio.sleep(0))
    plugin.web_server = SimpleNamespace(stop=lambda: asyncio.sleep(0))
    plugin.context = None
    await plugin.terminate()
    assert called["shutdown"] is True
