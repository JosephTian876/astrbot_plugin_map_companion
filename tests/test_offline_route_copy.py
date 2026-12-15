"""Temporary map archives with multiple worlds sharing a region."""

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import offline_packs as packs
from core.storage import MapStorage
from core.world_models import PlaceNode, PresenceState, TransitEdge, World
from transport import handlers_indoor
from transport.http_core import NeutralRequest, RouterContext


@pytest.fixture
def manager(tmp_path, monkeypatch):
    async def tiles(*args, **kwargs):
        return 200, b"test tile", ""

    monkeypatch.setattr(packs, "http_get_bytes", tiles)
    with closing(MapStorage(tmp_path / "data.db")) as store:
        for role, world, lat in (("a", "one", 10.12543), ("b", "two", 10.82345)):
            store.upsert_world(World(world_id=world, role_id=role))
            start, end = world + "_origin", world + "_dest"
            for pid in (start, end):
                store.upsert_place(PlaceNode(pid, world, pid, lat=lat, lng=10.4))
            store.upsert_presence(PresenceState(role, world, start))
            for label, lng in (("local", 10.55), ("outside", 11.8)):
                points = [[lat, 10.4], [lat, lng]]
                store.upsert_edge(
                    TransitEdge(f"{world}-{label}", world, start, end, waypoints=points)
                )
                store.put_cached_route(
                    cache_key=f"route-key-{world}-{label}",
                    mode="walk",
                    waypoints=points,
                    distance_km=1,
                    duration_min=15,
                    source="sample",
                )
        yield packs.OfflinePackManager(
            plugin_root=Path(__file__).resolve().parents[1],
            data_dir=tmp_path,
            storage=store,
            config={},
            allow_localhost_download=True,
        )


async def region(manager, **opts):
    job = manager.start_download(
        {
            "bbox": [10, 10, 11, 11],
            "min_zoom": 0,
            "max_zoom": 0,
            "role_id": "a",
            "world_id": "one",
            "source_url": "http://127.0.0.1:10101/sample/{z}/{x}/{y}",
            **opts,
        }
    )
    await manager._tasks[job["job_id"]]
    assert manager._jobs[job["job_id"]]["status"] == "completed", manager._jobs[
        job["job_id"]
    ]
    return manager._find_pack(job["pack_id"])


def check_no_routes(pack):
    assert pack["cached_route_count"] == 0
    assert not pack["can_copy_without_routes"]
    path = Path(pack["file_path"])
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name='cached_routes'"
        ).fetchall()
        assert db.execute("SELECT COUNT(*) FROM tiles").fetchone()[0] == 1
    for token in (b"route-key-", b"10.12543", b"10.82345"):
        assert token not in path.read_bytes()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options",
    [
        {},
        {"include_cached_routes": False},
        {"tier": "global_base", "include_cached_routes": True},
    ],
)
async def test_no_implicit_route_data(manager, options):
    check_no_routes(await region(manager, **options))


@pytest.mark.asyncio
@pytest.mark.parametrize("role,world", [("a", "one"), ("b", "two")])
async def test_selected_route_is_local_and_world_specific(manager, role, world):
    pack = await region(
        manager, role_id=role, world_id=world, include_cached_routes=True
    )
    assert pack["cached_route_count"] == 1
    with closing(sqlite3.connect(pack["file_path"])) as db:
        assert db.execute("SELECT cache_key FROM cached_routes").fetchall() == [
            (f"route-key-{world}-local",)
        ]
    assert pack["can_copy_without_routes"]


async def copy_request(manager, pack, transport="standalone"):
    async def load():
        return {"pack_id": pack["pack_id"], "content_version": pack["content_version"]}

    ctx = RouterContext(SimpleNamespace(service=SimpleNamespace(offline_packs=manager)))
    req = NeutralRequest(transport=transport, method="POST", json_loader=load)
    return await handlers_indoor.h_offline_packs_copy_without_routes(ctx, req)


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["standalone", "dashboard"])
async def test_copy_only_includes_tiles_dem_and_map_metadata(manager, transport):
    original = await region(manager, include_cached_routes=True)
    src = Path(original["file_path"])
    with closing(sqlite3.connect(src)) as db, db:
        db.execute("INSERT INTO metadata VALUES ('custom_route', 'route-key-extra')")
        db.execute("CREATE TABLE dem_tiles AS SELECT * FROM tiles")
    original = manager._find_pack(original["pack_id"])
    before = src.read_bytes()
    result = await copy_request(manager, original, transport)
    assert result.status == 200
    response = result.body["data"]
    assert response["source_pack_id"] == original["pack_id"]
    assert response["pack_id"] != original["pack_id"]
    copied = manager._find_pack(response["pack_id"])
    check_no_routes(copied)
    assert copied["managed"] and copied["dem_tile_count"] == 1
    assert copied["attribution"] == original["attribution"]
    assert src.read_bytes() == before
    assert len(manager.list_installed_packs()) == 2


@pytest.mark.asyncio
async def test_stale_copy_preserves_original_and_has_no_output(manager):
    original = await region(manager, include_cached_routes=True)
    src = Path(original["file_path"])
    with closing(sqlite3.connect(src)) as db, db:
        db.execute("INSERT INTO metadata VALUES ('revision', 'changed')")
    before = src.read_bytes()
    assert (await copy_request(manager, original)).status == 409
    assert src.read_bytes() == before
    assert list(src.parent.iterdir()) == [src]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["directory", "write", "wal"])
async def test_copy_rechecks_before_publication(manager, monkeypatch, tmp_path, change):
    original = await region(manager, include_cached_routes=True)
    src = Path(original["file_path"])
    copy = manager._copy_map_layers
    before = src.read_bytes()
    with closing(sqlite3.connect(src, check_same_thread=False)) as db:
        if change == "wal":
            db.execute("PRAGMA journal_mode=WAL")
            original = manager._find_pack(original["pack_id"])

        def changed(*args):
            copy(*args)
            if change == "directory":
                manager.update_settings({"offline_packs_dir": str(tmp_path / "moved")})
            elif change == "wal":
                with db:
                    db.execute("UPDATE metadata SET value='changed' WHERE name='name'")
            else:
                raise OSError("no space")

        monkeypatch.setattr(manager, "_copy_map_layers", changed)
        result = await copy_request(manager, original)
        assert result.status == (500 if change == "write" else 409)
    if change != "wal":
        assert src.read_bytes() == before
    assert list(src.parent.iterdir()) == [src]
    assert not list(manager.storage_dir.glob("map_only_*"))


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["group", " GROUP ", "shared"])
async def test_route_requests_require_private_scope(manager, scope):
    async def load():
        return {
            "scope": scope,
            "role_id": "a",
            "world_id": "one",
            "include_cached_routes": True,
            "bbox": [10, 10, 11, 11],
            "min_zoom": 0,
            "max_zoom": 0,
            "source_url": "http://127.0.0.1:10101/sample/{z}/{x}/{y}",
        }

    ctx = RouterContext(SimpleNamespace(service=SimpleNamespace(offline_packs=manager)))
    req = NeutralRequest(transport="dashboard", method="POST", json_loader=load)
    try:
        result = await handlers_indoor.h_offline_packs_download(ctx, req)
        assert result.status == 400
        assert not manager._jobs
    finally:
        await manager.close()
