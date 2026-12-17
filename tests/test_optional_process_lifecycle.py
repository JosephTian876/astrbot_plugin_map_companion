"""Synthetic manager lifecycle. No subprocess or socket is ever opened."""

import asyncio

import pytest

from bridges.tunnel import QuickTunnelManager
from bridges.web_server import MapWebServer
from transport.handlers_core import tunnel_start
from transport.http_core import RouterContext

URL = "http://127.0.0.1:10123"


class Child:
    def __init__(self):
        self.stdout = asyncio.StreamReader()
        self.returncode = None
        self.exited = asyncio.Event()
        self.signals = []
        self.stubborn = False

    def exit(self):
        self.returncode = 0
        self.exited.set()
        self.stdout.feed_eof()

    def terminate(self):
        self.signals.append("terminate")
        if not self.stubborn:
            self.exit()

    def kill(self):
        self.signals.append("kill")

    async def wait(self):
        await self.exited.wait()
        return self.returncode


@pytest.fixture
async def fixture(monkeypatch):
    manager = QuickTunnelManager(enabled=True)
    manager._stop_grace = 0.02
    launch = asyncio.Event()
    started = asyncio.Event()
    children = []

    async def spawn(*args, **kwargs):
        child = Child()
        children.append(child)
        started.set()
        await launch.wait()
        return child

    monkeypatch.setattr(manager, "find_binary", lambda: "fake")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    try:
        yield manager, children, started, launch
    finally:
        launch.set()
        for child in children:
            if child.returncode is None:
                child.exit()
        await manager.stop()


@pytest.mark.parametrize("port", [None, 0, 10123])
async def test_unbound_server_does_not_use_a_preferred_port(fixture, port):
    manager, children, _, launch = fixture
    launch.set()
    server = object.__new__(MapWebServer)
    server._site = None
    server.bound_port = port
    server.host = "127.0.0.1"
    server.preferred_port = 10123
    server.tunnel_manager = manager
    result = await tunnel_start(RouterContext(server), None)
    assert not children
    assert result.status == 503
    assert result.body["message"] == "独立地图服务尚未启动"


async def test_cancelled_waiter_cannot_duplicate_creation(fixture):
    manager, children, started, launch = fixture
    first = asyncio.create_task(manager.start(URL))
    await started.wait()
    second = asyncio.create_task(manager.start(URL))
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    launch.set()
    children[0].stdout.feed_data(b"https://sample.trycloudflare.com\n")
    result = await asyncio.wait_for(second, 0.25)
    assert result["public_url"] and len(children) == 1
    assert (await manager.stop())["running"] is False
    assert children[0].returncode == 0


async def test_stop_during_creation_reclaims_late_process(fixture):
    manager, children, started, launch = fixture
    first = asyncio.create_task(manager.start(URL, wait_seconds=0.01))
    await started.wait()
    stop = asyncio.create_task(manager.stop())
    await asyncio.sleep(0)
    assert not stop.done()
    assert manager.status()["stopping"]
    assert not (await manager.start(URL))["public_url"]
    launch.set()
    results = await asyncio.gather(first, stop)
    assert len(children) == 1 and children[0].returncode == 0
    assert not any(r["public_url"] for r in results)
    assert not manager.status()["running"]


async def test_late_address_clears_timeout_and_exit_hides_address(fixture):
    manager, children, _, launch = fixture
    launch.set()
    result = await manager.start(URL, wait_seconds=0.01)
    assert result["running"] and result["last_error"]
    child = children[0]
    child.stdout.feed_data(b"https://sample.trycloudflare.com\n")
    await asyncio.sleep(0)
    assert manager.status()["public_url"] and not manager.status()["last_error"]
    child.exit()
    await asyncio.sleep(0)
    assert not manager.status()["public_url"] and not manager.status()["running"]


async def test_unconfirmed_exit_remains_pending_until_observed(fixture):
    manager, children, started, launch = fixture
    launch.set()
    task = asyncio.create_task(manager.start(URL))
    await started.wait()
    child = children[0]
    child.stubborn = True
    child.stdout.feed_data(b"https://sample.trycloudflare.com\n")
    await task
    stopped = await asyncio.wait_for(manager.stop(), 0.4)
    assert stopped["running"] and stopped["stopping"] and stopped["last_error"]
    assert not stopped["public_url"]
    assert child.signals == ["terminate", "kill"]
    assert (await manager.start(URL))["stopping"] and len(children) == 1
    child.exit()
    await manager.stop()
    assert not manager.status()["running"] and not manager.status()["stopping"]
    assert manager.status()["local_url"] == ""


async def test_late_cleanup_after_synthetic_timeout(fixture):
    manager, children, started, launch = fixture
    first = asyncio.create_task(manager.start(URL))
    await started.wait()
    pending = await asyncio.wait_for(manager.stop(), 0.4)
    assert pending["stopping"] and pending["last_error"]
    assert not (await manager.start(URL))["public_url"]
    launch.set()
    await first
    await asyncio.wait_for(children[0].exited.wait(), 0.2)
    await manager.stop()
    assert not manager.status()["stopping"] and not manager.status()["running"]
    assert len(children) == 1
