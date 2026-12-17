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
            plugin_root=Path(__file__).resolve().parents[1],
            data_dir=tmp_path,
            storage=store,
            config={},
            allow_localhost_download=True,
        )
    finally:
        store.close()


SOURCE = "http://127.0.0.1:12344/tiles/{z}/{x}/{y}"
REGION = {
    "tier": "city_light",
    "bbox": [10, 10, 11, 11],
    "min_zoom": 0,
    "max_zoom": 1,
    "source_url": SOURCE,
}


@pytest.mark.parametrize("prefix", ["", "a.", "b.", "c."])
def test_public_osm_is_never_an_offline_source(prefix):
    with pytest.raises(PermissionError):
        packs.assert_offline_source_allowed(
            f"https://{prefix}tile.openstreetmap.org/1/0/0.png"
        )


@pytest.mark.asyncio
async def test_public_osm_is_viewport_only(manager, monkeypatch):
    gateway = GeoGateway(manager.storage, {})
    called = []

    async def tile(url, **kwargs):
        called.append(url)
        return 200, b"viewport", "image/png"

    monkeypatch.setattr("core.geo_gateway.http_get_bytes", tile)
    try:
        result = await gateway.schedule_neighbor_prefetch(
            " OSM ", 5, 6, 7, wait_for_completion=True
        )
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
@pytest.mark.parametrize(
    "bad",
    [
        {"concurrency": "no"},
        {"min_zoom": 16},
        {"tier": "global_base", "max_zoom": 6},
        {"bbox": [12, 10, 11, 11]},
    ],
)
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
    assert manager.list_installed_packs()[0]["attribution"] == "Local map data"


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


@pytest.mark.asyncio
async def test_resume_respects_previous_bytes_and_keeps_prior_stage(
    manager, monkeypatch
):
    called = 0

    async def fetch(url, **kwargs):
        nonlocal called
        called += 1
        if 2 <= called <= 4:
            return 500, b"", ""
        return 200, b"\x89PNG" + b"x" * 26, "image/png"

    monkeypatch.setattr(packs, "MAX_BASE_BYTES", 50, raising=False)
    monkeypatch.setattr(packs, "http_get_bytes", fetch)

    async def run():
        jid = manager.start_download({**REGION, "concurrency": 1})["job_id"]
        await manager._tasks[jid]
        return manager._jobs[jid]

    first = await run()
    assert first["status"] == "failed" and first["bytes_downloaded"] == 30
    second = await run()
    assert second["status"] == "failed" and second["bytes_downloaded"] == 30
    assert not manager.list_installed_packs()
    monkeypatch.setattr(packs, "MAX_BASE_BYTES", 60)
    final = await run()
    assert final["status"] == "completed" and final["bytes_downloaded"] == 60
    assert called == 6


@pytest.mark.asyncio
async def test_changed_manifest_never_merges_previous_bytes(manager, monkeypatch):
    requested = []
    version = "one"

    async def fetch(url, **kwargs):
        if url.endswith("manifest"):
            return (
                200,
                packs.json.dumps(
                    {"tiles": [SOURCE.replace("tiles", version)]}
                ).encode(),
                "",
            )
        requested.append(url)
        if version == "one" and len(requested) > 1:
            return 500, b"", ""
        return 200, b"x", ""

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    spec = {**REGION, "source_url": "http://localhost/manifest", "concurrency": 1}
    jid = manager.start_download(spec)["job_id"]
    await manager._tasks[jid]
    assert manager._jobs[jid]["status"] == "failed"
    version = "two"
    requested.clear()
    jid = manager.start_download(spec)["job_id"]
    await manager._tasks[jid]
    assert len(requested) == 2 and all("/two/" in url for url in requested)
    assert manager._jobs[jid]["status"] == "completed"


@pytest.mark.asyncio
async def test_cancel_during_atomic_publish_waits_for_outcome(manager, monkeypatch):
    import threading

    started, release = threading.Event(), threading.Event()
    actual = manager._publish_pack

    def publish(*args):
        started.set()
        assert release.wait(5)
        actual(*args)

    async def fetch(url, **kwargs):
        return 200, b"test", ""

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    monkeypatch.setattr(manager, "_publish_pack", publish)
    jid = manager.start_download(REGION)["job_id"]
    assert await asyncio.to_thread(started.wait, 5)
    cancellation = asyncio.create_task(manager.cancel_download(jid))
    try:
        await asyncio.sleep(0.05)
        early = cancellation.done()
    finally:
        release.set()
    result = await cancellation
    await asyncio.sleep(0.1)
    assert not early and result["status"] == "completed"
    assert len(manager.list_installed_packs()) == 1


@pytest.mark.asyncio
async def test_close_before_first_turn_marks_cancelled(manager):
    jid = manager.start_download(REGION)["job_id"]
    await manager.close()
    assert not manager._tasks
    assert manager._jobs[jid]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_status_keeps_every_active_download_and_recent_results(manager):
    try:
        jobs = [
            manager.start_download({**REGION, "bbox": [i, 10, i + 1, 11]})
            for i in range(13)
        ]
        for i in range(16):
            manager._jobs[str(i)] = {
                "job_id": str(i),
                "updated_at": i,
                "status": "failed",
            }
        listed = manager.list_status()["active_jobs"]
        assert {j["job_id"] for j in listed if j["status"] == "queued"} == {
            j["job_id"] for j in jobs
        }
        assert [j["job_id"] for j in listed if j["status"] == "failed"] == [
            str(i) for i in range(15, 3, -1)
        ]
        listed[0]["status"] = "cancelled"
        assert manager._jobs[listed[0]["job_id"]]["status"] != "cancelled"
    finally:
        await manager.close()


def test_fallback_is_read_from_effective_manager_across_restart(tmp_path):
    from core.map_service import MapCompanionService

    for initial in (True, False):
        service = MapCompanionService(data_dir=tmp_path, offline_weather_only=True)
        try:
            assert service._public_config()["offline_auto_fallback"] is initial
            service.offline_packs.update_settings({"offline_auto_fallback": False})
            assert service._public_config()["offline_auto_fallback"] is False
            assert service.offline_packs.list_status()["offline_auto_fallback"] is False
        finally:
            service.close()


def test_invalid_or_failed_setting_keeps_effective_value(manager, monkeypatch):
    assert manager.offline_auto_fallback
    with pytest.raises(ValueError):
        manager.update_settings({"offline_auto_fallback": "false"})

    def fail(*args):
        raise RuntimeError("full")

    monkeypatch.setattr(manager, "_save_setting", fail)
    with pytest.raises(RuntimeError):
        manager.update_settings({"offline_auto_fallback": False})
    assert manager.offline_auto_fallback


@pytest.mark.asyncio
async def test_publication_registry_failure_retains_a_resumable_stage(
    manager, monkeypatch
):
    calls = []
    save = manager._save_setting

    async def fetch(url, **kwargs):
        calls.append(url)
        return 200, b"data", ""

    def broken(key, data):
        if key == "offline_owned_v1":
            raise RuntimeError("registration failed")
        return save(key, data)

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    monkeypatch.setattr(manager, "_save_setting", broken)
    jid = manager.start_download(REGION)["job_id"]
    await manager._tasks[jid]
    assert manager._jobs[jid]["status"] == "failed"
    assert not manager.list_installed_packs()
    assert len(manager._partials) == 1
    monkeypatch.setattr(manager, "_save_setting", save)
    calls.clear()
    retried = manager.start_download(REGION)["job_id"]
    await manager._tasks[retried]
    assert manager._jobs[retried]["status"] == "completed"
    assert not calls and not manager._partials
    (target,) = manager.list_installed_packs()
    assert target["managed"]
    assert manager.delete_or_unmount_pack(target["pack_id"])["deleted"]


@pytest.mark.asyncio
async def test_publication_does_not_claim_a_replaced_stage(manager, monkeypatch):
    publish = manager._publish_pack
    paths = []

    async def fetch(*args, **kwargs):
        return 200, b"data", ""

    def swapped(stage, target):
        paths.append(stage)
        stage.rename(stage.with_suffix(".retained"))
        stage.write_bytes(b"personal")
        publish(stage, target)

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    monkeypatch.setattr(manager, "_publish_pack", swapped)
    jid = manager.start_download(REGION)["job_id"]
    await manager._tasks[jid]
    assert manager._jobs[jid]["status"] == "failed"
    assert not manager.list_installed_packs()
    assert not manager._owned
    assert paths[0].read_bytes() == b"personal"
    monkeypatch.setattr(manager, "_publish_pack", publish)
    jid = manager.start_download(REGION)["job_id"]
    await manager._tasks[jid]
    assert manager._jobs[jid]["status"] == "completed"
    assert paths[0].read_bytes() == b"personal"


@pytest.mark.asyncio
async def test_same_template_new_manifest_revision_and_zero_zoom(manager, monkeypatch):
    requested = []
    version = 1

    async def fetch(url, **kwargs):
        if url.endswith("manifest"):
            if version == 0:
                return 503, b"", ""
            doc = {
                "tiles": [SOURCE],
                "version": version,
                "maxzoom": 0 if version == 3 else 1,
            }
            return 200, packs.json.dumps(doc).encode(), ""
        requested.append(url)
        if version == 1 and len(requested) > 1:
            return 502, b"", ""
        return 200, b"local", ""

    async def run():
        requested.clear()
        jid = manager.start_download(
            {**REGION, "source_url": "http://127.0.0.1/manifest", "concurrency": 1}
        )["job_id"]
        await manager._tasks[jid]
        return manager._jobs[jid]

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    assert (await run())["status"] == "failed"
    (checkpoint,) = manager._partials.values()
    before = Path(checkpoint["path"]).read_bytes()
    version = 0
    assert (await run())["status"] == "failed"
    assert Path(checkpoint["path"]).read_bytes() == before
    version = 2
    assert (await run())["status"] == "completed"
    assert len(requested) == 2
    assert Path(checkpoint["path"]).read_bytes() == before
    version = 3
    final = await run()
    assert final["status"] == "completed"
    assert len(requested) == 1 and final["max_zoom"] == 0


@pytest.mark.asyncio
async def test_same_city_id_distinct_regions_sources_options_and_ocean(
    manager, monkeypatch
):
    async def fetch(url, **kwargs):
        if "/1/" in url:
            return 204, b"", ""
        return 200, b"base", ""

    monkeypatch.setattr(packs, "http_get_bytes", fetch)
    plan = {**REGION, "city_id": "city_1"}
    jobs = [
        manager.start_download({**plan, **adjust})
        for adjust in (
            {},
            {"bbox": [15, 15, 16, 16]},
            {"source_url": SOURCE.replace("tiles", "diff")},
            {"include_cached_routes": True},
        )
    ]
    assert manager.start_download(plan)["job_id"] == jobs[0]["job_id"]
    assert len({x["pack_id"] for x in jobs}) == 4
    await asyncio.gather(*manager._tasks.values())
    assert len(manager.list_installed_packs()) == 4
    for job in manager._jobs.values():
        assert job["status"] == "completed"
        assert job["tiles_empty"] == 1 and job["tiles_failed"] == 0
    assert all(pack["tile_count"] == 1 for pack in manager.list_installed_packs())


@pytest.mark.asyncio
async def test_explicit_source_or_local_globe(manager, monkeypatch):
    plan = {k: v for k, v in REGION.items() if k != "source_url"}
    assert manager.list_status()["download_configured"] is False
    with pytest.raises(ValueError, match="授权离线图源"):
        manager.start_download(plan)
    assert not manager._tasks and not manager._jobs
    manager.config["offline_tile_source"] = SOURCE
    assert manager.list_status()["download_configured"] is True

    async def tile(url, **kwargs):
        assert url.startswith("http://127.0.0.1:12344/tiles/")
        return 200, b"local", ""

    monkeypatch.setattr(packs, "http_get_bytes", tile)
    jid = manager.start_download(plan)["job_id"]
    await manager._tasks[jid]
    assert manager._jobs[jid]["status"] == "completed"
    style = manager.build_offline_maplibre_style(tile_base_url="mcbridge://")
    assert style["glyphs"].startswith("mcbridge://offline-glyphs/")
    tiles = style["sources"]["offline-pack-0"]["tiles"]
    assert tiles[0].startswith("mcbridge://offline-tiles/") and "?v=" in tiles[0]


@pytest.mark.parametrize("base", ["/api/", "mcbridge://"])
@pytest.mark.asyncio
async def test_street_globe_buildings_use_local_versioned_tiles(manager, base, monkeypatch):
    gateway = GeoGateway(manager.storage, {})
    try:
        async def _offline_proxy(_url):
            raise RuntimeError("offline")

        monkeypatch.setattr(gateway, "fetch_allowlisted_proxy_url", _offline_proxy)
        for mode in ["satellite", "night", "classic", "sentinel2", "vector3d"]:
            style = await gateway.build_maplibre_style_resolved(tile_base_url=base, map_layer_mode=mode)
            assert style["projection"]["type"] == "globe"
            assert style["sources"]["companion-basemap"]["tiles"][0].startswith(base)
            assert not style["metadata"]["mc_has_3d_buildings"]
        assert gateway.schedule_neighbor_prefetch("vector3d", 12, 1, 1)["scheduled"] == 0
        sample = {
            "pack_id": "regional", "content_version": "d" * 20, "status": "ready",
            "is_vector": True, "has_3d_buildings": True, "tile_count": 3,
            "min_zoom": 7, "max_zoom": 15, "bounds": [2, 4, 6, 8], "attribution": "Local",
        }
        src = [sample, dict(sample, status="broken"), dict(sample, is_vector=False),
               dict(sample, tile_count=0), dict(sample, has_3d_buildings=False)]
        monkeypatch.setattr(manager, "list_installed_packs", lambda: src)
        gateway.add_local_buildings(style, manager.building_sources(base), "muji_paper")
        extrusions = [layer for layer in style["layers"] if layer["type"] == "fill-extrusion"]
        assert len(extrusions) == 1
        layer = extrusions[0]
        assert layer["minzoom"] == 13.5
        assert layer["paint"]["fill-extrusion-opacity"] == 1.0
        overlay = style["sources"][layer["source"]]
        assert overlay["bounds"] == sample["bounds"]
        assert overlay["attribution"] == "Local"
        assert overlay["tiles"][0].startswith(base)
        assert overlay["tiles"][0].endswith("?v=" + sample["content_version"])
        assert style["metadata"]["mc_has_3d_buildings"]
    finally:
        await gateway.shutdown_prefetch()
