"""Comprehensive v2.7.0 Branch 1 backend tests:
- aiohttp proxy pooling (direct/http/https), httpx(http2=False) SOCKS5-only,
  reset_shared_http_clients(), auto-eviction on PoolTimeout & >=5 consecutive errors,
  and outer asyncio.wait_for hard timeout wall.
- GeoGateway._coalesced_fetch() independent-task cancellation safety, BaseException
  settlement, wait_timeout ceiling, /planet & /backup_planet <=1800s TTL, and
  removal of dead 0-byte openfreemap tile source.
- DiskMemoryTileCache.get_async() / put_async() offloading via asyncio.to_thread.
- OfflinePackManager expanded city catalog (Zurich/Prague/Barcelona/Chongqing/etc.), active
  world_cities merge, search_cities_async() geo_gateway fallback, dead 0-byte URL
  rejection, /planet -> /backup_planet TileJSON fallback + fail-fast, live proxy
  read per batch, and consecutive-failure / 0-tile circuit breaker.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridges import http_transport
from core import proxy_config
from core.geo_gateway import ALLOWED_OPEN_TILE_SOURCES, GeoGateway
from core.offline_packs import CURATED_OFFLINE_CITIES, OfflinePackManager
from core.storage import MapStorage
from core.tile_cache import DiskMemoryTileCache


# ---------------------------------------------------------------------------
# 1. proxy_config: aiohttp pooling, SOCKS5-only httpx(http2=False), reset & auto-evict
# ---------------------------------------------------------------------------


def _make_fake_aiohttp_response(status: int = 200, body: bytes = b"ok", ctype: str = "text/plain"):
    resp = MagicMock()
    resp.status = status
    resp.headers = {"Content-Type": ctype}

    async def _iter_chunked(_size: int = 65536):
        if body:
            yield body

    resp.content = MagicMock()
    resp.content.iter_chunked = _iter_chunked

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=resp)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


@pytest.mark.asyncio
async def test_http_proxy_routes_through_aiohttp_never_httpx():
    await proxy_config.reset_shared_http_clients()
    fake_sess = MagicMock()
    fake_sess.closed = False
    fake_sess.close = AsyncMock()
    captured: dict[str, Any] = {}

    def _fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return _make_fake_aiohttp_response(200, b"tile-bytes", "application/x-protobuf")

    fake_sess.get = _fake_get

    with (
        patch.object(http_transport, "_get_shared_aiohttp_session", return_value=fake_sess) as mock_aio,
        patch.object(http_transport, "_get_shared_httpx_client", side_effect=AssertionError("httpx MUST NOT run for http:// proxy")),
    ):
        status, body, ctype = await proxy_config.http_get_bytes(
            "https://tiles.openfreemap.org/planet",
            proxy_url="http://127.0.0.1:12450",
            timeout_seconds=7.0,
        )

    assert status == 200
    assert body == b"tile-bytes"
    assert ctype == "application/x-protobuf"
    mock_aio.assert_called_once_with("http://127.0.0.1:12450")
    assert captured["proxy"] == "http://127.0.0.1:12450"
    assert isinstance(captured["timeout"], aiohttp.ClientTimeout)
    assert captured["timeout"].total == 7.0
    assert captured["timeout"].sock_connect == 5.0
    assert captured["timeout"].sock_read == 7.0


@pytest.mark.asyncio
async def test_socks5_uses_httpx_with_http2_disabled_and_evicts_on_pool_timeout():
    await proxy_config.reset_shared_http_clients()

    created_kwargs: list[dict[str, Any]] = []
    fake_client = MagicMock()
    fake_client.is_closed = False
    fake_client.aclose = AsyncMock()

    def _raise_pool_timeout(*_args, **_kwargs):
        raise httpx.PoolTimeout("pool exhausted")

    fake_client.stream = _raise_pool_timeout

    def _fake_async_client(**kwargs):
        created_kwargs.append(kwargs)
        return fake_client

    with patch.object(http_transport.httpx, "AsyncClient", side_effect=_fake_async_client):
        with pytest.raises(httpx.PoolTimeout):
            await proxy_config.http_get_bytes(
                "https://tiles.openfreemap.org/planet",
                proxy_url="socks5://127.0.0.1:1080",
                timeout_seconds=4.0,
            )

    assert len(created_kwargs) == 1
    assert created_kwargs[0]["http2"] is False
    assert created_kwargs[0]["proxy"] == "socks5://127.0.0.1:1080"
    # PoolTimeout MUST immediately evict and close the poisoned client
    assert len(http_transport._HTTPX_POOL) == 0
    fake_client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_aiohttp_pool_auto_evicts_after_five_consecutive_errors_and_reset_clears_pools():
    await proxy_config.reset_shared_http_clients()

    created_sessions: list[MagicMock] = []

    def _make_failing_session(*_args, **_kwargs):
        sess = MagicMock()
        sess.closed = False
        sess.close = AsyncMock(side_effect=lambda: setattr(sess, "closed", True))

        def _fail_get(*_a, **_kw):
            raise aiohttp.ClientConnectionError("tunnel connect reset")

        sess.get = _fail_get
        created_sessions.append(sess)
        return sess

    with patch.object(http_transport.aiohttp, "ClientSession", side_effect=_make_failing_session):
        for _ in range(5):
            with pytest.raises(aiohttp.ClientConnectionError):
                await proxy_config.http_get_bytes(
                    "https://tiles.openfreemap.org/planet",
                    proxy_url="http://127.0.0.1:12450",
                    timeout_seconds=3.0,
                )

        # After 5 consecutive errors, pooled session #1 MUST be evicted & closed
        assert len(created_sessions) == 1
        created_sessions[0].close.assert_awaited_once()
        assert len(http_transport._AIOHTTP_POOL) == 0

        # 6th call creates a brand-new clean session #2
        with pytest.raises(aiohttp.ClientConnectionError):
            await proxy_config.http_get_bytes(
                "https://tiles.openfreemap.org/planet",
                proxy_url="http://127.0.0.1:12450",
                timeout_seconds=3.0,
            )
        assert len(created_sessions) == 2
        assert len(http_transport._AIOHTTP_POOL) == 1

        # reset_shared_http_clients() closes & clears everything
        await proxy_config.reset_shared_http_clients()
        created_sessions[1].close.assert_awaited_once()
        assert len(http_transport._AIOHTTP_POOL) == 0
        assert len(http_transport._CLIENT_ERROR_STREAKS) == 0


@pytest.mark.asyncio
async def test_http_get_bytes_outer_wait_for_hard_ceiling():
    await proxy_config.reset_shared_http_clients()
    fake_sess = MagicMock()
    fake_sess.closed = False
    fake_sess.close = AsyncMock()

    async def _hang_enter(*_args, **_kwargs):
        await asyncio.sleep(10.0)

    cm = MagicMock()
    cm.__aenter__ = _hang_enter
    cm.__aexit__ = AsyncMock(return_value=False)
    fake_sess.get = MagicMock(return_value=cm)

    with patch.object(http_transport, "_get_shared_aiohttp_session", return_value=fake_sess):
        # timeout_seconds=0.25 -> outer wall = 2.25s (must not hang 10s!)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(
                proxy_config.http_get_bytes(
                    "https://tiles.openfreemap.org/planet",
                    timeout_seconds=0.25,
                ),
                timeout=4.0,
            )


# ---------------------------------------------------------------------------
# 2. GeoGateway._coalesced_fetch cancellation safety, /planet TTL <=1800s, dead URL removed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_coalesced_fetch_survives_caller1_cancellation_and_never_deadlocks_waiters():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        storage = MapStorage(tmp / "test.sqlite3")
        gw = GeoGateway(storage=storage, config={})
        try:
            started = asyncio.Event()
            release = asyncio.Event()
            fetch_calls = 0

            async def _slow_fetch():
                nonlocal fetch_calls
                fetch_calls += 1
                started.set()
                await release.wait()
                return b"payload-ok", "application/json"

            t1 = asyncio.create_task(gw._coalesced_fetch("key:shared", _slow_fetch, wait_timeout=5.0))
            await started.wait()
            t2 = asyncio.create_task(gw._coalesced_fetch("key:shared", _slow_fetch, wait_timeout=5.0))
            await asyncio.sleep(0.02)

            # Caller #1 disconnects / cancels (e.g. WinError 10054 on zoom/pan)
            t1.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t1

            # Release upstream fetch -> Caller #2 MUST still succeed without hanging!
            release.set()
            res2 = await asyncio.wait_for(t2, timeout=2.0)
            assert res2 == (b"payload-ok", "application/json")
            assert fetch_calls == 1
            assert "key:shared" not in gw._inflight

            # Also verify hung upstream respects wait_timeout ceiling
            async def _hang_forever():
                await asyncio.sleep(30.0)
                return b"", "text/plain"

            with pytest.raises(asyncio.TimeoutError):
                await gw._coalesced_fetch("key:hung", _hang_forever, wait_timeout=0.15)
            await asyncio.sleep(0.05)
            assert "key:hung" not in gw._inflight
        finally:
            await gw.shutdown_prefetch()
            storage.close()


@pytest.mark.asyncio
async def test_openfreemap_planet_tilejson_ttl_capped_at_1800s_and_dead_source_removed():
    assert "openfreemap" not in ALLOWED_OPEN_TILE_SOURCES

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        storage = MapStorage(tmp / "test.sqlite3")
        gw = GeoGateway(storage=storage, config={})
        try:
            fake_tj = json.dumps({"tiles": ["https://tiles.openfreemap.org/planet/20261201/{z}/{x}/{y}.pbf"]}).encode()

            async def _fake_get(url, **_kwargs):
                return 200, fake_tj, "application/json"

            with patch("core.geo_gateway.http_get_bytes", side_effect=_fake_get):
                for url in (
                    "https://tiles.openfreemap.org/planet",
                    "https://tiles.openfreemap.org/backup_planet",
                ):
                    data, ctype = await gw.fetch_allowlisted_proxy_url(url)
                    assert data == fake_tj
                    assert "json" in ctype
                    digest = gw.disk_cache._digest(f"proxy:{url}")
                    _, meta_path = gw.disk_cache._paths_for_digest(digest)
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    ttl = meta["expires_at"] - meta["stored_at"]
                    assert 1700 <= ttl <= 1805, f"Expected <=1800s TTL for {url}, got {ttl}"
        finally:
            await gw.shutdown_prefetch()
            storage.close()


# ---------------------------------------------------------------------------
# 3. DiskMemoryTileCache async offloading + sync compatibility
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tile_cache_async_read_write_and_tos_guard():
    with tempfile.TemporaryDirectory() as td:
        cache = DiskMemoryTileCache(Path(td) / "tiles")
        await cache.put_async("tile:osm:1:0:0", b"png-bytes", "image/png", ttl_seconds=60, persist_disk=True)
        # RAM fast-path hit
        hit = await cache.get_async("tile:osm:1:0:0")
        assert hit == (b"png-bytes", "image/png")

        # Evict RAM only -> verify disk async read via asyncio.to_thread
        cache._mem.clear()
        cache._mem_bytes = 0
        disk_hit = await cache.get_async("tile:osm:1:0:0")
        assert disk_hit == (b"png-bytes", "image/png")
        # Sync caller still works identically
        assert cache.get("tile:osm:1:0:0") == (b"png-bytes", "image/png")

        with pytest.raises(PermissionError):
            await cache.put_async("https://tile.googleapis.com/v1/3dtiles/root.json", b"x")


# ---------------------------------------------------------------------------
# 4. OfflinePackManager: expanded city search, world_cities merge, async fallback,
#    no 0-byte URL fallback, live proxy, circuit breaker & 0-tile rejection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_offline_city_search_includes_expanded_catalog_world_cities_and_geo_fallback():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        mgr = OfflinePackManager(plugin_root=REPO_ROOT, data_dir=tmp, storage=None, config={})

        # Expanded neutral curated catalog includes major European & Asian hubs
        curated_names = {c["name"] for c in CURATED_OFFLINE_CITIES}
        for must_have in ("苏黎世", "布拉格", "慕尼黑", "罗马", "巴塞罗那", "阿姆斯特丹", "首尔", "台北", "成都", "杭州", "重庆"):
            assert must_have in curated_names

        assert any(c["name"] == "巴塞罗那" for c in mgr.search_cities("巴塞罗那"))
        assert any(c["name"] == "巴塞罗那" for c in mgr.search_cities("Barcelona"))

        # Active world_cities merged into sync search_cities() (any active world city!)
        wc = [{"id": "graz", "name": "格拉茨", "en": "Graz", "country": "奥地利", "lat": 47.0707, "lng": 15.4395}]
        assert any(c["name"] == "格拉茨" for c in mgr.search_cities("格拉茨", world_cities=wc))

        # Async fallback delegates to geo_gateway.geo_search(mode="city")
        fake_gw = MagicMock()
        fake_gw.geo_search = AsyncMock(
            return_value=[{"name": "因斯布鲁克", "city": "因斯布鲁克", "region": "奥地利", "lat": 47.2692, "lng": 11.4041}]
        )
        remote_hits = await mgr.search_cities_async("因斯布鲁克", geo_gateway=fake_gw)
        assert len(remote_hits) == 1
        assert remote_hits[0]["name"] == "因斯布鲁克"
        fake_gw.geo_search.assert_awaited_once_with("因斯布鲁克", mode="city", limit=8)


@pytest.mark.asyncio
async def test_offline_tilejson_tries_backup_planet_rejects_dead_template_and_fails_fast():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        mgr = OfflinePackManager(
            plugin_root=REPO_ROOT,
            data_dir=tmp,
            storage=None,
            config={"http_proxy": "http://127.0.0.1:12450"},
        )

        # 1. /planet fails -> falls back to /backup_planet using live get_configured_proxy (legacy http_proxy too!)
        seen_calls: list[tuple[str, str]] = []

        async def _backup_works(url, **kwargs):
            seen_calls.append((url, kwargs.get("proxy_url", "")))
            if url.endswith("/planet"):
                return 503, b"", "text/plain"
            doc = {"tiles": ["https://tiles.openfreemap.org/planet/20261201/{z}/{x}/{y}.pbf"], "maxzoom": 14}
            return 200, json.dumps(doc).encode(), "application/json"

        with patch("core.offline_packs.http_get_bytes", side_effect=_backup_works):
            tpl, max_z = await mgr._resolve_tile_template()
        assert tpl == "https://tiles.openfreemap.org/planet/20261201/{z}/{x}/{y}.pbf"
        assert max_z == 14
        assert seen_calls == [
            ("https://tiles.openfreemap.org/planet", "http://127.0.0.1:12450"),
            ("https://tiles.openfreemap.org/backup_planet", "http://127.0.0.1:12450"),
        ]

        # 2. Both unreachable -> MUST fail fast (NEVER return dead 0-byte /planet/{z}/{x}/{y}.pbf!)
        mgr._resolved_ofm_template = None

        async def _all_dead(_url, **_kwargs):
            raise RuntimeError("proxy down")

        with patch("core.offline_packs.http_get_bytes", side_effect=_all_dead):
            with pytest.raises(RuntimeError, match="backup_planet"):
                await mgr._resolve_tile_template()

        # 3. Direct dead 0-byte template explicitly rejected
        with pytest.raises(RuntimeError, match="已失效"):
            await mgr._resolve_tile_template("https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf")


@pytest.mark.asyncio
async def test_offline_download_circuit_breaker_aborts_on_consecutive_failures_and_rejects_zero_tiles():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cfg = {"proxy_url": "http://127.0.0.1:12450"}
        mgr = OfflinePackManager(plugin_root=REPO_ROOT, data_dir=tmp, storage=None, config=cfg)

        # Simulate TileJSON succeeding, then EVERY tile returning 0-byte HTTP 200 (dead endpoint)
        tile_attempts = 0
        proxies_used: list[str] = []

        async def _zero_byte_tiles(url, **kwargs):
            nonlocal tile_attempts
            proxies_used.append(kwargs.get("proxy_url", ""))
            if url.endswith("/planet"):
                doc = {"tiles": ["https://tiles.openfreemap.org/planet/20261201/{z}/{x}/{y}.pbf"], "maxzoom": 14}
                return 200, json.dumps(doc).encode(), "application/json"
            tile_attempts += 1
            return 200, b"", "application/x-protobuf"

        with patch("core.offline_packs.http_get_bytes", side_effect=_zero_byte_tiles):
            job = mgr.start_download({"tier": "global_base", "min_zoom": 0, "max_zoom": 3, "concurrency": 2})
            task = mgr._tasks.get(job["job_id"])
            assert task is not None
            await asyncio.wait_for(task, timeout=10.0)

        final_job = mgr._jobs[job["job_id"]]
        assert final_job["status"] == "failed"
        assert "熔断" in final_job["error"] or "失败" in final_job["error"]
        # Must NOT have ground through all 85 tiles (z0..z3 = 85 tiles)
        assert final_job["tiles_done"] < 35
        # Must NOT have produced a corrupt empty .mbtiles or leftover 0-byte .part
        assert not (mgr.storage_dir / "global_base_z0_3.mbtiles").exists()
        assert not (mgr.storage_dir / "global_base_z0_3.mbtiles.part").exists()
        assert "http://127.0.0.1:12450" in proxies_used
        await mgr.close()


# ---------------------------------------------------------------------------
# 5. NASA Black Marble Prefetch Zoom Guard (200 OK skipped instead of HTTP 400)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_nasa_black_marble_prefetch_zoom_out_of_range_returns_200_skipped():
    from bridges.web_server import MapWebServer
    from core.map_service import MapCompanionService

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            plugin_root=REPO_ROOT,
            offline_weather_only=True,
            config={"enabled": True, "default_preset": "modern_apartment"},
        )
        try:
            # Direct gateway call at z=14 (> maxzoom 8) returns clean skipped envelope
            direct = svc.geo_gateway.schedule_neighbor_prefetch("nasa_black_marble", 14, 8941, 5672)
            assert direct["ok"] is True
            assert direct["skipped"] is True
            assert direct["reason"] == "zoom_out_of_range"
            assert direct["maxzoom"] == 8
            assert direct["scheduled"] == 0

            # HTTP endpoint returns 200 OK (never HTTP 400)
            web_srv = MapWebServer(svc, host="127.0.0.1", port=0)
            app = web_srv._build_app()
            async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(app)) as client:
                resp = await client.post(
                    "/api/tiles/prefetch",
                    json={"provider": "nasa_black_marble", "z": 14, "x": 8941, "y": 5672},
                )
                assert resp.status == 200
                payload = await resp.json()
                assert payload["data"]["ok"] is True
                assert payload["data"]["skipped"] is True
                assert payload["data"]["reason"] == "zoom_out_of_range"
        finally:
            await svc.geo_gateway.shutdown_prefetch()
            svc.storage.close()


# ---------------------------------------------------------------------------
# 6. Scene Art Aspect Ratio End-to-End Parity (All 5 Ratios x All 3 Backends)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_scene_art_all_five_aspect_ratios_exact_64px_dimensions_across_all_backends():
    import base64
    import io
    import types
    from PIL import Image
    from bridges.scene_art_bridge import (
        SCENE_ASPECT_RATIO_DIMENSIONS,
        SceneArtBridge,
        resolve_aspect_ratio_dimensions,
    )
    from core.map_service import MapCompanionService

    expected_dims = {
        "16:9": (1344, 768),
        "3:2": (1216, 832),
        "4:3": (1152, 896),
        "1:1": (1024, 1024),
        "3:4": (896, 1152),
    }
    for ratio, (ew, eh) in expected_dims.items():
        assert ew % 64 == 0 and eh % 64 == 0
        norm, w, h = resolve_aspect_ratio_dimensions(ratio)
        assert (norm, w, h) == (ratio, ew, eh)
        assert SCENE_ASPECT_RATIO_DIMENSIONS[ratio] == (ew, eh)

    def _make_png(w: int, h: int) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (w, h), (120, 160, 200)).save(buf, format="PNG")
        return buf.getvalue()

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        svc = MapCompanionService(
            data_dir=tmp,
            plugin_root=REPO_ROOT,
            offline_weather_only=True,
            config={
                "enabled": True,
                "default_preset": "modern_apartment",
                "custom_image_api_url": "https://example.invalid/v1",
                "custom_image_api_key": "sk-test-dummy",
                "custom_image_model": "flux-pro",
            },
        )
        try:
            # 1) ui_prefs SQLite persistence for scene_art_aspect_ratio
            prefs = svc.update_ui_prefs({"scene_art_aspect_ratio": "4:3"})
            assert prefs["scene_art_aspect_ratio"] == "4:3"
            assert svc.get_ui_prefs()["scene_art_aspect_ratio"] == "4:3"

            # 2) private_companion explicit host hook receives exact aspect_ratio, width, height, size
            pc_hook_calls: list[dict] = []

            class _FakePCHost:
                async def generate_world_scene_image(self, *, prompt, role_id="", aspect_ratio="16:9", width=0, height=0, size=""):
                    pc_hook_calls.append({"aspect_ratio": aspect_ratio, "width": width, "height": height, "size": size})
                    return _make_png(width or 64, height or 64)

            bridge_pc = SceneArtBridge(svc, host_api_fn=lambda: _FakePCHost())
            for ratio, (ew, eh) in expected_dims.items():
                res = await bridge_pc.generate_scene_art(force=True, aspect_ratio=ratio, save_to_companion_album=False)
                assert res["ok"] is True
                assert res["scene_art"]["aspect_ratio"] == ratio
                assert res["scene_art"]["width"] == ew
                assert res["scene_art"]["height"] == eh
            assert [
                (c["aspect_ratio"], c["width"], c["height"], c["size"]) for c in pc_hook_calls
            ] == [(r, w, h, f"{w}x{h}") for r, (w, h) in expected_dims.items()]

            # 3) Omitted aspect_ratio inherits persisted ui_prefs ("4:3")
            pc_hook_calls.clear()
            res_default = await bridge_pc.generate_scene_art(force=True, aspect_ratio="", save_to_companion_album=False)
            assert res_default["ok"] is True
            assert pc_hook_calls[0] == {"aspect_ratio": "4:3", "width": 1152, "height": 896, "size": "1152x896"}

            # 4) nai_image bridge receives exact ratio + 64px width/height (and size on edit) for all 5 ratios
            nai_reqs: list[dict] = []

            class _FakeNaiApi:
                async def generate_for_companion(self, _caller, req):
                    nai_reqs.append(dict(req))
                    img_path = tmp / f"nai_{len(nai_reqs)}.png"
                    img_path.write_bytes(_make_png(req["width"], req["height"]))
                    return {"handled": True, "image_path": str(img_path)}

            bridge_nai = SceneArtBridge(svc, host_api_fn=lambda: None)
            bridge_nai._discover_nai_api = lambda: _FakeNaiApi()
            for ratio, (ew, eh) in expected_dims.items():
                got = await bridge_nai._run_nai_bridge(
                    nai_api=_FakeNaiApi(),
                    prompt="cozy balcony",
                    role_id="r1",
                    operation="generate",
                    include_character=True,
                    base_image=None,
                    structure_ref=None,
                    reference_images=(),
                    strength=0.6,
                    reference_mode="vibe",
                    aspect_ratio=ratio,
                )
                assert got is not None
            assert [(r["ratio"], r["width"], r["height"]) for r in nai_reqs] == [
                (r, w, h) for r, (w, h) in expected_dims.items()
            ]
            # Edit flow also passes explicit 64px size
            nai_reqs.clear()
            got_edit = await bridge_nai._run_nai_bridge(
                nai_api=_FakeNaiApi(),
                prompt="add sunset",
                role_id="r1",
                operation="edit",
                include_character=True,
                base_image=_make_png(1152, 896),
                structure_ref=None,
                reference_images=(),
                strength=0.6,
                reference_mode="img2img",
                aspect_ratio="4:3",
            )
            assert got_edit is not None
            assert nai_reqs[0]["ratio"] == "4:3"
            assert nai_reqs[0]["size"] == "1152x896"

            # 5) openai_compatible direct backend sends exact 64px size for all 5 ratios
            oai_sizes: list[str] = []

            class _FakeResp:
                status = 200
                def __init__(self, w: int, h: int):
                    self._b64 = base64.b64encode(_make_png(w, h)).decode("ascii")
                async def json(self, content_type=None):
                    return {"data": [{"b64_json": self._b64}]}
                async def __aenter__(self): return self
                async def __aexit__(self, *args): return False

            class _FakeSession:
                def __init__(self, *args, **kwargs): pass
                async def __aenter__(self): return self
                async def __aexit__(self, *args): return False
                def post(self, _url, **kwargs):
                    sz = kwargs["json"]["size"]
                    oai_sizes.append(sz)
                    w, h = (int(p) for p in sz.split("x"))
                    return _FakeResp(w, h)

            bridge_oai = SceneArtBridge(svc, host_api_fn=lambda: None)
            with patch("aiohttp.ClientSession", _FakeSession):
                for ratio in expected_dims:
                    out = await bridge_oai._invoke_openai_compatible_image("balcony dusk", aspect_ratio=ratio)
                    assert out is not None
            assert oai_sizes == ["1344x768", "1216x832", "1152x896", "1024x1024", "896x1152"]
        finally:
            await svc.geo_gateway.shutdown_prefetch()
            svc.storage.close()
