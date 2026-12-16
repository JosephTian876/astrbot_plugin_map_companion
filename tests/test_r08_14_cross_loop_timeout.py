"""Cross-event-loop hot reload and outer timeout attribution tests (R08-14)."""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock

import pytest

from bridges import http_transport
from core import proxy_config


@pytest.mark.asyncio
async def test_r08_14_cross_loop_hot_reload_cleans_closed_loop_without_breaking_active_loop():
    t = http_transport
    await t.reset_pools()

    # 1. Create a retired/closed event loop in a helper thread with stale pool + semaphore entries
    stale_aio = MagicMock(closed=False, close=AsyncMock(side_effect=RuntimeError("Event loop is closed")))
    stale_httpx = MagicMock(is_closed=False, aclose=AsyncMock(side_effect=RuntimeError("Event loop is closed")))
    closed_holder: dict[str, object] = {}

    def _run_closed_loop():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        cid = id(loop)
        skey = (cid, "http://stale.invalid:7890")

        async def _seed_closed():
            t._AIOHTTP_POOL[skey] = stale_aio
            t._HTTPX_POOL[(cid, "socks5://stale.invalid:7891")] = stale_httpx
            t._get_proxy_semaphores(cid, "http://stale.invalid:7890", "example.invalid")
            t._get_evict_lock("aiohttp", skey)
            t._record_proxy_circuit_failure(skey, ConnectionRefusedError())

        try:
            loop.run_until_complete(_seed_closed())
            closed_holder["id"] = cid
            closed_holder["key"] = skey
            closed_holder["loop"] = loop
        finally:
            loop.close()

    seeder = threading.Thread(target=_run_closed_loop, daemon=True)
    seeder.start()
    seeder.join(timeout=5)
    closed_id = closed_holder["id"]
    stale_key = closed_holder["key"]

    # 2. Spin up a separate ACTIVE background event loop with its own live pool
    bg_ready = threading.Event()
    bg_stop = threading.Event()
    bg_info: dict[str, object] = {}

    def _bg_thread():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        bg_key = (id(loop), "http://other-loop.invalid:7890")
        bg_client = MagicMock(closed=False, close=AsyncMock())

        async def _run_bg():
            t._AIOHTTP_POOL[bg_key] = bg_client
            t._get_proxy_semaphores(id(loop), "http://other-loop.invalid:7890", "bg.invalid")
            t._get_evict_lock("aiohttp", bg_key)
            bg_info["loop"] = loop
            bg_info["key"] = bg_key
            bg_info["client"] = bg_client
            bg_ready.set()
            while not bg_stop.is_set():
                await asyncio.sleep(0.01)
            await t.reset_pools()

        try:
            loop.run_until_complete(_run_bg())
        finally:
            loop.close()

    worker = threading.Thread(target=_bg_thread, daemon=True)
    worker.start()
    assert bg_ready.wait(5)

    try:
        # 3. Current loop B owns its own client and triggers hot-reload reset_pools()
        cur_key = (id(asyncio.get_running_loop()), "http://current.invalid:7890")
        cur_client = MagicMock(closed=False, close=AsyncMock())
        t._AIOHTTP_POOL[cur_key] = cur_client

        await t.reset_pools()

        # Current loop client closed cleanly once
        cur_client.close.assert_awaited_once()
        assert cur_key not in t._AIOHTTP_POOL

        # Closed loop's orphan entries are purged without calling close() across dead loop
        assert stale_key not in t._AIOHTTP_POOL
        assert (closed_id, "socks5://stale.invalid:7891") not in t._HTTPX_POOL
        assert all(k[0] != closed_id for k in t._PROXY_SEMAPHORES)
        assert all(k[0] != closed_id for k in t._PROXY_CONN_FAIL_STREAKS)
        stale_aio.close.assert_not_awaited()
        stale_httpx.aclose.assert_not_awaited()

        # Other ACTIVE loop's pool & semaphores remain untouched!
        bg_key = bg_info["key"]
        bg_client = bg_info["client"]
        assert t._AIOHTTP_POOL.get(bg_key) is bg_client
        bg_client.close.assert_not_awaited()
        assert any(k[0] == bg_key[0] for k in t._PROXY_SEMAPHORES)
    finally:
        bg_stop.set()
        worker.join(timeout=5)
        await t.reset_pools()


@pytest.mark.asyncio
async def test_r08_14_outer_timeout_attributes_to_original_client_not_replacement_or_queue(monkeypatch):
    t = http_transport
    await t.reset_pools()
    proxy = "http://user:secret@proxy.invalid:7890"
    key = (id(asyncio.get_running_loop()), proxy)

    real_wait_for = asyncio.wait_for

    def _fast_wait_for(coro, timeout=None):
        eff = min(timeout, 0.08) if timeout is not None else 0.08
        return real_wait_for(coro, timeout=eff)

    monkeypatch.setattr(proxy_config.asyncio, "wait_for", _fast_wait_for)

    # Case A: request starts on old_client, pool rotates to new_client before outer wait_for expires
    started = asyncio.Event()
    old_client = MagicMock(closed=False, close=AsyncMock())
    new_client = MagicMock(closed=False, close=AsyncMock())

    class _HangingCtx:
        async def __aenter__(self):
            started.set()
            await asyncio.sleep(5.0)
            return None

        async def __aexit__(self, *args):
            return False

    old_client.get.return_value = _HangingCtx()
    t._AIOHTTP_POOL[key] = old_client

    async def _rotate_after_start():
        await started.wait()
        t._AIOHTTP_POOL[key] = new_client

    rotator = asyncio.create_task(_rotate_after_start())
    try:
        with pytest.raises(asyncio.TimeoutError):
            await proxy_config.http_get_bytes(
                "https://tile.example.invalid/slow",
                proxy_url=proxy,
                bypass_domains=(),
                timeout_seconds=0.25,
            )
    finally:
        if not rotator.done():
            rotator.cancel()
        try:
            await rotator
        except asyncio.CancelledError:
            pass

    # New healthy client MUST NOT be blamed for old_client's timeout
    assert t._AIOHTTP_POOL.get(key) is new_client
    assert t._CLIENT_ERROR_STREAKS.get(("aiohttp", key), 0) == 0

    # Case B: request times out while queued on proxy semaphore (never entered network)
    gate = t._PROXY_SEMAPHORES[key] = asyncio.Semaphore(0)
    try:
        with pytest.raises(asyncio.TimeoutError):
            await proxy_config.http_get_bytes(
                "https://tile.example.invalid/queued",
                proxy_url=proxy,
                bypass_domains=(),
                timeout_seconds=0.25,
            )
    finally:
        gate.release()
    assert t._AIOHTTP_POOL.get(key) is new_client
    assert t._CLIENT_ERROR_STREAKS.get(("aiohttp", key), 0) == 0

    # Case C: request actually enters network on new_client and hits outer timeout -> attributed to new_client
    new_client.get.return_value = _HangingCtx()
    started.clear()
    with pytest.raises(asyncio.TimeoutError):
        await proxy_config.http_get_bytes(
            "https://tile.example.invalid/actual-slow",
            proxy_url=proxy,
            bypass_domains=(),
            timeout_seconds=0.25,
        )
    assert t._CLIENT_ERROR_STREAKS.get(("aiohttp", key), 0) == 1
    await t.reset_pools()
