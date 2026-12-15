"""Local archive limits, public tile policy and recovery."""

import asyncio
from pathlib import Path

import pytest

from core import offline_packs as packs
from core.geo_gateway import GeoGateway
from core.storage import MapStorage


@pytest.fixture
def manager(tmp_path):
    store = MapStorage(tmp_path / "map.db")
    try:
        yield packs.OfflinePackManager(
            plugin_root=Path(__file__).resolve().parents[1], data_dir=tmp_path,
            storage=store, config={}, allow_localhost_download=True,
        )
    finally:
        store.close()


SOURCE = "http://127.0.0.1:12344/tiles/{z}/{x}/{y}"
REGION = dict(tier="city_light", bbox=[10, 10, 11, 11], min_zoom=0, max_zoom=1, source_url=SOURCE)


@pytest.mark.parametrize("prefix", ["", "a.", "b.", "c."])
def test_public_osm_is_never_an_offline_source(prefix):
    with pytest.raises(PermissionError):
        packs.assert_offline_source_allowed(f"https://{prefix}tile.openstreetmap.org/1/0/0.png")


@pytest.mark.asyncio
async def test_public_osm_is_viewport_only(manager, monkeypatch):
    gateway = GeoGateway(manager.storage, {})
    called = []

    async def tile(url, **kwargs):
        called.append(url)
        return 200, b"viewport", "image/png"

    monkeypatch.setattr("core.geo_gateway.http_get_bytes", tile)
    try:
        result = await gateway.schedule_neighbor_prefetch(" OSM ", 5, 6, 7, wait_for_completion=True)
        assert not called and not gateway._prefetch_tasks
        assert result["skipped"] and result["scheduled"] == 0
        assert gateway.schedule_neighbor_prefetch("osm", 5, 6, 7) == result
        assert (await gateway.fetch_tile("osm", 5, 6, 7))[0] == b"viewport"
        assert len(called) == 1
    finally:
        await gateway.shutdown_prefetch()


def test_tile_range_limit_is_exact():
    world = [-180, -85, 180, 85]
    assert len(packs.enumerate_bbox_tiles(world, 0, 5)) == 1365
    with pytest.raises(ValueError, match="3000"):
        packs.enumerate_bbox_tiles(world, 0, 6)
    with pytest.raises(ValueError):
        packs.enumerate_bbox_tiles(world, 6, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [dict(concurrency="no"), dict(min_zoom=16),
    dict(tier="global_base", max_zoom=6), dict(bbox=[12, 10, 11, 11])])
async def test_invalid_plan_has_no_side_effects(manager, bad):
    try:
        with pytest.raises(ValueError):
            manager.start_download({**REGION, **bad})
        assert not manager._jobs and not manager._tasks
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_never_cancel_a_published_archive(manager, monkeypatch):
    async def fetch(*args, **kwargs):
        return 200, b"data", ""

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    jid = manager.start_download(REGION)["job_id"]
    await manager._tasks[jid]
    assert (await manager.cancel_download(jid))["status"] == "completed"
    assert len(manager.list_installed_packs()) == 1


@pytest.mark.asyncio
async def test_cancel_before_first_turn_has_no_leaked_task(manager):
    jid = manager.start_download(REGION)["job_id"]
    assert (await manager.cancel_download(jid))["status"] == "cancelled"
    assert not manager._tasks


@pytest.mark.asyncio
async def test_local_transfer_slots_are_shared(manager, monkeypatch):
    active = peak = 0

    async def fetch(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        try:
            await asyncio.sleep(0.002)
            return 200, b"data", ""
        finally:
            active -= 1

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    for z in (1, 2):
        manager.start_download({**REGION, "tier": "global_base", "max_zoom": z})
    await asyncio.gather(*manager._tasks.values())
    assert all(job["status"] == "completed" for job in manager._jobs.values())
    assert 1 < peak <= 4
