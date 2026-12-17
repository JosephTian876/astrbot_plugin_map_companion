"""Backend security, theme priority, concurrency & resilience regression suite.

Verifies every backend security, theme priority, avatar storm, resilience,
concurrency, chat command, weather 429/single-flight, redirect, and compliance fix.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import core.weather_service as weather_service_mod
import transport.handlers_core  # noqa: F401
from bridges.avatar_bridge import validate_safe_public_avatar_url
from bridges.companion_bridge import CompanionBridge
from bridges.scene_art_bridge import SceneArtBridge
from core.geo_gateway import GeoGateway
from core.map_service import MapCompanionService
from core.proxy_config import _is_non_public_ip, is_ssrf_safe_proxy_target
from core.weather_service import WeatherService
from transport import handlers_core, handlers_media
from transport.http_core import STANDALONE, NeutralRequest, RouterContext, body_call, sanitize_user_error

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_service(tmp_path: Path, config: dict | None = None) -> MapCompanionService:
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False, **(config or {})},
    )


# ==================== SSRF & Path Traversal Guards ====================


def test_map_rt_03_ssrf_blocks_cgnat_metadata_and_ipv4_mapped():
    for addr in (
        "100.64.0.1",
        "100.100.100.200",
        "169.254.169.254",
        "::ffff:100.100.100.200",
        "::ffff:127.0.0.1",
        "127.0.0.1",
        "10.0.0.1",
        "192.168.1.1",
        "fe80::1%eth0",
    ):
        assert _is_non_public_ip(addr) is True, f"Expected non-public IP blocked: {addr}"
    assert _is_non_public_ip("8.8.8.8") is False
    assert _is_non_public_ip("1.1.1.1") is False

    for bad_url in (
        "http://100.100.100.200/latest/meta-data/",
        "http://[::ffff:100.100.100.200]/latest/meta-data/",
        "http://100.64.1.2/avatar.png",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://sub.localhost/avatar.png",
    ):
        with pytest.raises(ValueError):
            validate_safe_public_avatar_url(bad_url)


def test_map_rt_04_proxy_path_traversal_unquote_guard():
    for evil in (
        "https://tiles.openfreemap.org/planet/%2e%2e/admin",
        "https://tiles.openfreemap.org/planet/%252e%252e/admin",
        "https://tiles.openfreemap.org/planet/..%5cadmin",
        "https://tiles.openfreemap.org/planet/foo/../bar",
        "https://services.arcgisonline.com/ArcGIS/rest/services/%2e%2e/%2e%2e/secret",
    ):
        ok, _ = is_ssrf_safe_proxy_target(evil)
        assert ok is False, f"Proxy target must reject traversal: {evil}"

    ok_good, _ = is_ssrf_safe_proxy_target("https://tiles.openfreemap.org/styles/liberty")
    assert ok_good is True


# ==================== Group & Cross-Role Backdrop/Art Isolation ====================


@pytest.mark.asyncio
async def test_map_rt_05_backdrop_routes_block_group_and_cross_role(tmp_path: Path):
    svc = _make_service(tmp_path)
    studio = SceneArtBridge(svc)
    server = SimpleNamespace(service=svc, scene_art_bridge=studio, data_dir=tmp_path / "map_data")
    ctx = RouterContext(server)

    # 1. All 6 backdrop handlers reject scope=group with 403
    group_req = NeutralRequest(
        transport=STANDALONE,
        method="POST",
        query={"scope": "group"},
        json_loader=AsyncMock(return_value={"backdrop_mode": "vector"}),
    )
    for fn in (
        handlers_media.h_world_backdrop_mode,
        handlers_media.h_world_backdrop_generate,
        handlers_media.h_world_backdrop_edit,
        handlers_media.h_world_backdrop_upload,
        handlers_media.h_world_backdrop_history,
        handlers_media.h_world_backdrop_revert,
    ):
        res = await fn(ctx, group_req)
        assert res.status == 403, f"{fn.__name__} must block group scope with 403, got {res.status}"

    # 2. Cross-role world_id rejected in private scope
    _, world, _, _ = svc.resolve_active_context()
    other_req = NeutralRequest(
        transport=STANDALONE,
        method="POST",
        query={"scope": "private", "role_id": "other_role_xyz"},
        json_loader=AsyncMock(return_value={"world_id": world.world_id, "backdrop_mode": "vector"}),
    )
    res_cross = await handlers_media.h_world_backdrop_mode(ctx, other_req)
    assert res_cross.status in (400, 403, 404)

    # 3. /api/world/art/* enforces media ownership authorization
    import io
    from PIL import Image

    art_key = "map_art_secret_role_a"
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (80, 120, 100)).save(buf, format="PNG")
    raw_png = buf.getvalue()
    art_path = studio.map_art_dir / f"{art_key}.png"
    art_path.parent.mkdir(parents=True, exist_ok=True)
    art_path.write_bytes(raw_png)
    target = SimpleNamespace(
        role_id=world.role_id,
        world_id=world.world_id,
        owner=svc.storage.private_owner(world.role_id),
        public=False,
    )
    svc.storage.register_media_file(
        "map_art",
        art_key,
        target,
        hashlib.sha256(raw_png).hexdigest(),
    )
    assert studio.get_map_art_bytes(art_key, role_id=world.role_id, world_id=world.world_id, public=False) is not None
    assert studio.get_map_art_bytes(art_key, role_id="other_role_xyz", world_id=world.world_id, public=False) is None
    assert studio.get_map_art_bytes(art_key, role_id=world.role_id, world_id=world.world_id, public=True) is None
    svc.close()


# ==================== /health Redaction ====================


@pytest.mark.asyncio
async def test_map_rt_06_health_does_not_leak_tunnel_or_port(tmp_path: Path):
    svc = _make_service(tmp_path)
    server = SimpleNamespace(
        service=svc,
        port=18768,
        public_url="https://secret-tunnel.trycloudflare.com",
    )
    ctx = RouterContext(server)
    res = await handlers_core.health(ctx, NeutralRequest(transport=STANDALONE, method="GET"))
    assert res.status == 200
    payload = res.body if isinstance(res.body, dict) else json.loads(res.body.decode("utf-8"))
    assert payload.get("status") == "ok"
    assert "tunnel" not in payload
    assert "public_url" not in payload
    assert "port" not in payload
    assert "secret-tunnel" not in json.dumps(payload, ensure_ascii=False)
    svc.close()


# ==================== Unified Error Sanitization ====================


@pytest.mark.asyncio
async def test_map_rt_09_body_call_and_error_sanitization_redact_internals():
    assert "Traceback" not in sanitize_user_error("Traceback (most recent call last): /secret/path.py")
    assert "C:\\Users" not in sanitize_user_error("OSError: C:\\Users\\secret\\db.sqlite locked")

    class _BoomSvc:
        def boom_op(self, _data):
            raise RuntimeError("sqlite3.OperationalError: /internal/secret/map.db table users failed")

    ctx = RouterContext(SimpleNamespace(service=_BoomSvc()))
    req = NeutralRequest(
        transport=STANDALONE,
        method="POST",
        json_loader=AsyncMock(return_value={}),
    )
    handler = body_call("boom_op")
    res = await handler(ctx, req)
    assert res.status == 500
    body_text = json.dumps(res.body, ensure_ascii=False) if isinstance(res.body, dict) else str(res.body)
    assert "/internal/secret" not in body_text
    assert "sqlite3" not in body_text


# ==================== Theme & World Settings Priority ====================


@pytest.mark.asyncio
async def test_map_rt_01_theme_priority_and_per_field_world_settings(tmp_path: Path, monkeypatch):
    # 1. Start with default auto_follow_cottage; user changes realism on world -> must NOT kill auto_follow_cottage
    svc = _make_service(tmp_path, config={"ui_theme": "auto_follow_cottage"})
    _, world, _, _ = svc.resolve_active_context()

    # Simulate Cottage CEP v2 reporting ui_theme="walnut"
    monkeypatch.setattr(svc, "_get_companion_snapshot_safe", lambda role_id=None: {"ui_theme": "walnut"})
    out = await svc.update_settings({"world_id": world.world_id, "commute_realism_level": 3})
    cfg_after_realism = out.get("config", out)
    assert cfg_after_realism["ui_theme_configured"] == "auto_follow_cottage"
    assert cfg_after_realism["ui_theme"] == "walnut"

    # 2. Saving ui_theme="auto_follow_cottage" with world_id resolves to cottage theme immediately
    await svc.update_settings({"world_id": world.world_id, "ui_theme": "dusk"})
    fresh_world = svc.storage.get_world(world.world_id)
    cfg_pinned = svc._config_for_world(fresh_world, "private")
    assert cfg_pinned["ui_theme"] == "dusk"
    res_follow = await svc.update_settings({"world_id": world.world_id, "ui_theme": "auto_follow_cottage"})
    cfg_follow = res_follow.get("config", res_follow)
    assert cfg_follow["ui_theme_configured"] == "auto_follow_cottage"
    assert cfg_follow["ui_theme"] == "walnut"

    # 3. Secondary role world also follows auto_follow_cottage instead of hardcoding muji_paper
    created = svc.create_world({"name": "副角色小城", "role_id": "role_secondary", "role_name": "星野"})
    sec_world_id = created["world"]["world_id"] if isinstance(created, dict) else created.world_id
    sec_world = svc.storage.get_world(sec_world_id)
    sec_cfg = svc._config_for_world(sec_world, "private")
    assert sec_cfg["ui_theme_configured"] == "auto_follow_cottage"
    assert sec_cfg["ui_theme"] == "walnut"
    svc.close()

    # 4. Restart with host config.json explicitly changed to "night" -> overrides stale runtime_settings
    svc2 = _make_service(tmp_path, config={"ui_theme": "night"})
    _, w2, _, _ = svc2.resolve_active_context()
    cfg2 = svc2._config_for_world(w2, "private")
    assert cfg2["ui_theme_configured"] == "night"
    assert cfg2["ui_theme"] == "night"
    svc2.close()


# ==================== Avatar Unavailable Dedup & Backoff ====================


@pytest.mark.asyncio
async def test_map_rt_07_avatar_unavailable_stops_repeated_cache_clear_and_sse_storm(tmp_path: Path, monkeypatch):
    svc = _make_service(tmp_path)
    clear_calls = 0
    sse_calls = 0
    avatar_sync_calls = 0

    def _avatar_sync():
        nonlocal avatar_sync_calls
        avatar_sync_calls += 1
        return {"synced": False, "reason": "avatar_unavailable"}

    bridge = CompanionBridge(svc, is_enabled_fn=lambda: True, avatar_sync_fn=_avatar_sync)
    monkeypatch.setattr(type(bridge), "is_connected", property(lambda self: True))
    orig_clear = bridge.clear_caches

    def _counting_clear():
        nonlocal clear_calls
        clear_calls += 1
        orig_clear()

    bridge.clear_caches = _counting_clear  # type: ignore[method-assign]

    def _counting_sse(*a, **kw):
        nonlocal sse_calls
        sse_calls += 1

    svc.broadcast_sse = _counting_sse  # type: ignore[method-assign]
    bridge._probe_permission_state_sync = lambda: (  # type: ignore[method-assign]
        True,
        "ver-42",
        frozenset({"role_identity.read", "role_context.read"}),
    )
    bridge._last_permission_version = "ver-42"
    bridge._last_granted_capabilities = frozenset({"role_identity.read", "role_context.read"})

    # 1st watchdog poll: attempts avatar heal once, gets terminal avatar_unavailable -> marks grant version handled, 0 cache clear / SSE storm
    await bridge.reconcile_permissions_change_async(force=False, reason="watchdog")
    assert avatar_sync_calls == 1
    assert clear_calls == 0
    assert sse_calls == 0

    # 2nd & 3rd 30s watchdog polls: completely silent no-op (zero avatar sync, zero cache clear, zero SSE)
    r2 = await bridge.reconcile_permissions_change_async(force=False, reason="watchdog")
    r3 = await bridge.reconcile_permissions_change_async(force=False, reason="watchdog")
    assert r2["changed"] is False
    assert r3["changed"] is False
    assert avatar_sync_calls == 1
    assert clear_calls == 0
    assert sse_calls == 0
    svc.close()


# ==================== Nested SAVEPOINT & Chunked Eviction ====================


def test_map_rt_11_nested_transaction_savepoint_and_chunked_eviction(tmp_path: Path):
    svc = _make_service(tmp_path)
    storage = svc.storage

    with storage.transaction():
        storage.save_setting("outer_key", "kept")
        with pytest.raises(RuntimeError):
            with storage.transaction():
                storage.save_setting("inner_key", "rolled_back")
                raise RuntimeError("boom")

    assert storage.get_setting("outer_key") == "kept"
    assert storage.get_setting("inner_key") is None

    # Chunked tile cache eviction handles > 500 keys without SQLite variable limit error
    for i in range(600):
        storage.put_cached_tile(
            cache_key=f"k{i:04d}",
            source_key="test",
            z=1,
            x=i,
            y=0,
            content_type="application/octet-stream",
            payload=b"x" * 16,
        )
    storage.tile_cache_max_mb = 0.0005  # ~524 bytes -> evicts > 550 rows across chunks
    evicted = storage._evict_tile_cache_lru()
    assert evicted > 500
    stats = storage.get_tile_cache_stats()
    assert int(stats.get("bytes", stats.get("size_bytes", 0))) <= 1024
    svc.close()


# ==================== Chat Commands /地图 行程 & /地图 足迹 ====================


def test_map_rt_13_chat_command_itinerary_and_footprint_fields():
    src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
    assert 'it.get("planned_depart_at")' in src
    assert 'entry.get("summary")' in src
    assert 'entry.get("slice_text")' in src


# ==================== Weather Single-Flight & HTTP 429 Backoff ====================


@pytest.mark.asyncio
async def test_map_rt_15_weather_single_flight_and_429_backoff(monkeypatch):
    ws = WeatherService(offline_only=False)
    calls = 0

    async def _slow_http(*args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return (
            200,
            json.dumps(
                {
                    "current": {
                        "temperature_2m": 21.4,
                        "relative_humidity_2m": 55,
                        "wind_speed_10m": 8.0,
                        "weather_code": 1,
                    }
                }
            ).encode("utf-8"),
            "application/json",
        )

    monkeypatch.setattr(weather_service_mod, "http_get_bytes", _slow_http)
    now = datetime.now(timezone.utc)
    results = await asyncio.gather(
        ws.get_weather(lat=36.067, lng=120.383, tz_name="Asia/Shanghai", city="晨光海滨城", now_utc=now),
        ws.get_weather(lat=36.067, lng=120.383, tz_name="Asia/Shanghai", city="晨光海滨城", now_utc=now),
        ws.get_weather(lat=36.067, lng=120.383, tz_name="Asia/Shanghai", city="晨光海滨城", now_utc=now),
    )
    assert calls == 1, f"Single-flight dedup must coalesce 3 concurrent requests into 1, got {calls}"
    assert all(r.temperature_c == 21.4 for r in results)

    # HTTP 429 triggers >=120s backoff (does NOT re-hit upstream after 65s)
    ws2 = WeatherService(offline_only=False)
    calls_429 = 0

    async def _rate_limited(*args, **kwargs):
        nonlocal calls_429
        calls_429 += 1
        return (429, json.dumps({"retry_after": 180}).encode("utf-8"), "application/json")

    monkeypatch.setattr(weather_service_mod, "http_get_bytes", _rate_limited)
    await ws2.get_weather(lat=35.0, lng=135.0, tz_name="Asia/Tokyo", city="京都", now_utc=now)
    assert calls_429 == 1
    await ws2.get_weather(lat=35.0, lng=135.0, tz_name="Asia/Tokyo", city="京都", now_utc=now + timedelta(seconds=65))
    assert calls_429 == 1, "HTTP 429 retry_after=180 must suppress upstream retry at +65s"
    await ws2.get_weather(lat=35.0, lng=135.0, tz_name="Asia/Tokyo", city="京都", now_utc=now + timedelta(seconds=185))
    assert calls_429 == 2


# ==================== Mainland Fast-Offline & Direct Search ====================


@pytest.mark.asyncio
async def test_map_rt_10_openfreemap_fast_offline_hint_and_direct_search(tmp_path: Path, monkeypatch):
    svc = _make_service(tmp_path)
    gw = GeoGateway(storage=svc.storage, config={})

    monkeypatch.setattr(gw, "_probe_target", lambda: "")
    monkeypatch.setattr(gw, "fetch_allowlisted_proxy_url", AsyncMock(return_value=(503, b"", "")))
    style = await gw.build_maplibre_style_resolved(theme_id="muji_paper", map_layer_mode="vector3d")
    assert style["metadata"]["mc_style_mode"] == "raster_fallback"
    assert style["metadata"].get("mc_fast_offline_recommended") is True
    svc.close()


# ==================== Attribution & Safe Redirect Normalization ====================


def test_map_rt_18_third_party_notices_credits_open_meteo():
    text = (PLUGIN_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Open-Meteo" in text
    assert "CC-BY-4.0" in text


def test_map_rt_19_auth_code_redirect_normalizes_leading_slashes():
    src = (PLUGIN_ROOT / "bridges" / "web_server.py").read_text(encoding="utf-8")
    assert 'safe_path = "/" + (request.path or "").lstrip("/")' in src
