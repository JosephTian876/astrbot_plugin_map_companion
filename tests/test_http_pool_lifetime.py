"""Simulated in-flight and queued requests during HTTP pool replacement."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bridges import http_transport


@pytest.mark.asyncio
async def test_transport_reset_drains_retired_and_active_clients_without_touching_new_pool(monkeypatch):
    t = http_transport
    await t.reset_pools()
    monkeypatch.setattr(t, "_GRACE_CLOSE_TIMEOUT_SECONDS", 0.15)
    monkeypatch.setattr(t, "_GRACE_CLOSE_POLL_SECONDS", 0.005)
    key = (id(asyncio.get_running_loop()), "http://proxy.invalid")
    retired = MagicMock(closed=False, close=AsyncMock())
    active = MagicMock(closed=False, close=AsyncMock())
    replacement = MagicMock(closed=False, close=AsyncMock())
    t._AIOHTTP_POOL[key] = retired
    old_id = t._inc_inflight(retired)
    await t._evict_pooled_client("aiohttp", key)
    t._AIOHTTP_POOL[key] = active
    active_id = t._inc_inflight(active)
    resetting = asyncio.create_task(t.reset_pools())
    try:
        await asyncio.sleep(0.01)
        assert key not in t._AIOHTTP_POOL
        t._AIOHTTP_POOL[key] = replacement
        retired.close.assert_not_awaited()
        active.close.assert_not_awaited()
        t._dec_inflight(old_id)
        t._dec_inflight(active_id)
        await asyncio.wait_for(resetting, 0.5)
        retired.close.assert_awaited_once()
        active.close.assert_awaited_once()
        replacement.close.assert_not_awaited()
        assert not t._PENDING_GRACE_TASKS
    finally:
        t._dec_inflight(old_id)
        t._dec_inflight(active_id)
        await resetting
        await t.reset_pools()


@pytest.mark.asyncio
async def test_cancelled_reset_still_closes_stuck_client_after_grace(monkeypatch):
    t = http_transport
    await t.reset_pools()
    monkeypatch.setattr(t, "_GRACE_CLOSE_TIMEOUT_SECONDS", 0.03)
    monkeypatch.setattr(t, "_GRACE_CLOSE_POLL_SECONDS", 0.005)
    key = (id(asyncio.get_running_loop()), "socks5://proxy.invalid")
    active = MagicMock(is_closed=False, aclose=AsyncMock())
    t._HTTPX_POOL[key] = active
    cid = t._inc_inflight(active)
    try:
        reset = asyncio.create_task(t.reset_pools())
        await asyncio.sleep(0)
        reset.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reset
        await asyncio.wait_for(t.reset_pools(), 0.5)
        active.aclose.assert_awaited_once()
    finally:
        t._dec_inflight(cid)
        await t.reset_pools()


@pytest.mark.asyncio
async def test_transport_reset_rejects_waiter_and_hides_proxy():
    t = http_transport
    await t.reset_pools()
    key = (id(asyncio.get_running_loop()), "http://demo:test@proxy.invalid")
    old = MagicMock(closed=False, close=AsyncMock())
    t._AIOHTTP_POOL[key] = old
    gate = t._PROXY_SEMAPHORES[key] = asyncio.Semaphore(0)
    request = asyncio.create_task(t.AiohttpHttpTransport().fetch(
        "https://tile.invalid", params=None, headers={}, proxy=key[1],
        timeout_seconds=1, max_bytes=100, auto_decompress=True,
    ))
    await asyncio.sleep(0)
    await t.reset_pools()
    gate.release()
    try:
        with pytest.raises(RuntimeError, match="reset"):
            await request
        old.get.assert_not_called()
        for _ in range(t._PROXY_CIRCUIT_FAILURE_THRESHOLD):
            t._record_proxy_circuit_failure(key, ConnectionRefusedError())
        with pytest.raises(RuntimeError, match="circuit open") as error:
            t._check_proxy_circuit(key)
        assert "proxy.invalid" not in str(error.value) and "demo" not in str(error.value)
    finally:
        await t.reset_pools()


@pytest.mark.asyncio
@pytest.mark.parametrize("proxy_kind", ["http", "socks5"])
async def test_transport_failed_setup_preserves_route_without_leaking_proxy(monkeypatch, proxy_kind):
    t = http_transport
    proxy = f"{proxy_kind}://demo:test@proxy.invalid"

    def unavailable(_proxy):
        raise RuntimeError(proxy)

    attr = "_get_shared_aiohttp_session" if proxy_kind == "http" else "_get_shared_httpx_client"
    monkeypatch.setattr(t, attr, unavailable)
    with pytest.raises(RuntimeError, match="不可用") as err:
        await t.AiohttpHttpTransport().fetch(
            "https://tile.invalid", params=None, headers={}, proxy=proxy,
            timeout_seconds=1, max_bytes=100, auto_decompress=True,
        )
    assert "demo" not in str(err.value)
    assert not t._AIOHTTP_POOL and not t._HTTPX_POOL
