"""Local archive read isolation, hot catalog use and simultaneous calls."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from core import offline_packs as packs


@pytest.fixture
def manager(tmp_path):
    store = packs.OfflinePackManager(
        plugin_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path,
        storage=None,
        config={},
    )
    sample(store.storage_dir / "same.mbtiles", b"original")
    return store


def sample(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE tiles (zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB)"
        )
        db.execute("INSERT INTO tiles VALUES (0,0,0,?)", (data,))
        db.execute("CREATE TABLE dem_tiles AS SELECT * FROM tiles")


def test_hot_tiles_and_dem_share_a_catalog(manager, monkeypatch):
    scans = inspections = 0
    scan = manager._scan_catalog
    inspect = packs.inspect_mbtiles

    def scan_count(*args):
        nonlocal scans
        scans += 1
        return scan(*args)

    def inspect_count(*args):
        nonlocal inspections
        inspections += 1
        return inspect(*args)

    monkeypatch.setattr(manager, "_scan_catalog", scan_count)
    monkeypatch.setattr(packs, "inspect_mbtiles", inspect_count)
    for _ in range(20):
        assert manager.get_tile("same", 0, 0, 0)[0] == b"original"
        assert manager.get_dem_tile(0, 0, 0)[0] == b"original"
    assert (scans, inspections) == (1, 1)


@pytest.mark.parametrize("dem", [False, True])
def test_old_bytes_never_reach_the_view_after_replacement(manager, monkeypatch, dem):
    manager.list_installed_packs()
    reader = manager._mbtiles_readers["same"]
    original = reader.get_dem_tile if dem else reader.get_tile

    def replace_during_read(*args):
        data = original(*args)
        stage = manager.storage_dir / "staged"
        sample(stage, b"replacement")
        stage.replace(manager.storage_dir / "same.mbtiles")
        return data

    monkeypatch.setattr(
        reader, "get_dem_tile" if dem else "get_tile", replace_during_read
    )
    if dem:
        assert manager.get_dem_tile(0, 0, 0) is None
    else:
        with pytest.raises(FileNotFoundError):
            manager.get_tile("same", 0, 0, 0)
    assert manager.get_tile("same", 0, 0, 0)[0] == b"replacement"


def test_versioned_terrain_changes_when_the_source_directory_changes(manager, tmp_path):
    def style_version():
        style = manager.build_offline_maplibre_style(tile_base_url="/api")
        url = style["sources"]["world-terrain-dem"]["tiles"][0]
        assert "?v=" in url
        return url.split("?v=")[1]

    old = style_version()
    assert manager.get_dem_tile(0, 0, 0, version=old)[0] == b"original"
    new_root = tmp_path / "updated"
    sample(new_root / "same.mbtiles", b"updated")
    manager.update_settings({"offline_packs_dir": str(new_root)})
    current = style_version()
    assert current and current != old
    assert manager.get_dem_tile(0, 0, 0, version=old) is None
    assert manager.get_dem_tile(0, 0, 0, version=current)[0] == b"updated"


def test_duplicate_inflight_tiles_share_a_read(manager, monkeypatch):
    manager.list_installed_packs()
    reader = manager._mbtiles_readers["same"]
    original = reader.get_tile
    reads, workers = [], 5
    ready = threading.Barrier(workers + 1)
    started, release = threading.Event(), threading.Event()

    def slow(*args):
        reads.append(args)
        started.set()
        assert release.wait(5)
        return original(*args)

    def request():
        ready.wait(timeout=5)
        return manager.get_tile("same", 0, 0, 0)[0]

    monkeypatch.setattr(reader, "get_tile", slow)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        calls = [pool.submit(request) for _ in range(workers)]
        ready.wait(timeout=5)
        try:
            assert started.wait(5)
            release.wait(0.1)
        finally:
            release.set()
        assert [f.result() for f in calls] == [b"original"] * workers
    assert len(reads) == 1


def test_failed_mount_does_not_publish_a_reader(manager, tmp_path, monkeypatch):
    manager.list_installed_packs()
    external = tmp_path / "external.mbtiles"
    sample(external, b"personal")
    identity = manager._pack_id_for_path(external, "mount")

    def fail(*args):
        raise RuntimeError("full")

    monkeypatch.setattr(manager, "_save_setting", fail)
    with pytest.raises(RuntimeError):
        manager.mount_local_pack(str(external))
    assert not manager._mounted
    with pytest.raises(FileNotFoundError):
        manager.get_tile(identity, 0, 0, 0)


def test_missing_file_then_install_and_unmount_inflight(manager, monkeypatch):
    with pytest.raises(FileNotFoundError):
        manager.get_tile("other", 0, 0, 0)
    path = manager.storage_dir / "other.mbtiles"
    sample(path, b"just installed")
    assert manager.get_tile("other", 0, 0, 0)[0] == b"just installed"
    reader = manager._mbtiles_readers["other"]
    original = reader.get_tile

    def unmount(*args):
        data = original(*args)
        assert manager.delete_or_unmount_pack("other")["file_preserved"]
        return data

    monkeypatch.setattr(reader, "get_tile", unmount)
    with pytest.raises(FileNotFoundError):
        manager.get_tile("other", 0, 0, 0)
    assert path.exists()
