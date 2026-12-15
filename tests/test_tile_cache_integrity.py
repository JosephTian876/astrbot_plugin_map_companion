"""Cold-cache validation, bounded persistence and eviction under slow I/O."""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.tile_cache import DiskMemoryTileCache


def test_torn_records_and_legacy_files_are_not_hits(tmp_path):
    cache = DiskMemoryTileCache(tmp_path)
    digest = cache._digest("old")
    shard = tmp_path / digest[:2]
    shard.mkdir(exist_ok=True)
    legacy = shard / f"{digest}.bin"
    orphan = shard / f"{digest}.meta.tmp"
    legacy.write_bytes(b"old")
    orphan.write_bytes(b"{{")
    unknown = shard / "owner.bin"
    unknown.write_bytes(b"owner")
    cache = DiskMemoryTileCache(tmp_path)
    assert cache.get("old") is None
    assert not legacy.exists() and not orphan.exists()
    assert unknown.read_bytes() == b"owner"

    cache.put("tile", b"before", "image/png", ttl_seconds=30)
    path, _ = cache._paths_for_digest(cache._digest("tile"))
    initial = path.read_bytes()
    with patch.object(os, "replace", side_effect=OSError("interrupted")):
        cache.put("tile", b"after", "image/webp", ttl_seconds=10)
    assert path.read_bytes() == initial
    assert not list(tmp_path.rglob("*.tmp"))
    assert DiskMemoryTileCache(tmp_path).get("tile") == (b"before", "image/png")
    for broken in (initial[:-1], initial + b"x", initial.replace(b"before", b"during"),
                   initial.replace(b"image/png", b"image/jpg"), b"raw"):
        path.write_bytes(broken)
        assert DiskMemoryTileCache(tmp_path).get("tile") is None
    other, _ = cache._paths_for_digest(cache._digest("other"))
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(initial)
    assert DiskMemoryTileCache(tmp_path).get("other") is None


def test_pending_budget_covers_replacements_and_sync_drain(tmp_path, monkeypatch):
    cache = DiskMemoryTileCache(tmp_path, max_mem_mb=4)
    monkeypatch.setattr(cache, "_ensure_background_writer", lambda: None)
    payload = b"x" * (1024 * 1024)
    for i in range(10):
        cache.put_mem_and_schedule_disk(str(i), payload)
    for _ in range(100):
        cache.put_mem_and_schedule_disk("9", b"new")
    stats = cache.stats()
    assert stats["pending_disk_writes"] == 4
    assert stats["pending_disk_bytes"] == 3 * len(payload) + 3
    assert stats["pending_disk_peak_bytes"] == stats["max_pending_disk_bytes"] == 4 * len(payload)
    assert stats["dropped_disk_writes"] == 6
    cache._drain_pending_sync()
    assert cache.stats()["pending_disk_bytes"] == 0
    assert DiskMemoryTileCache(tmp_path).get("9")[0] == b"new"
    for i in range(300):
        cache.put_mem_and_schedule_disk(str(i), b"z")
    assert cache.stats()["pending_disk_bytes"] == 256
    assert cache.stats()["dropped_disk_writes"] == 50


def test_failed_deletion_stays_accounted_until_retry(tmp_path, monkeypatch):
    cache = DiskMemoryTileCache(tmp_path, max_disk_mb=16)
    for i in range(3):
        cache.put(str(i), bytes([i]) * (3 << 20))
    path, _ = cache._paths_for_digest(cache._digest("0"))
    original = Path.unlink

    def locked(item, **kwargs):
        if item == path:
            raise PermissionError("in use")
        original(item, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", locked)
        cache.set_max_disk_mb(8)
        assert path.is_file()
        assert cache._disk_bytes == sum(f.stat().st_size for f in tmp_path.rglob("*.bin"))
        assert cache.stats()["disk_delete_failures"] == 1
        cache.put("more", b"y" * (2 << 20))
        assert path.is_file()
        assert cache.stats()["disk_bytes"] <= (8 << 20)
    cache.set_max_disk_mb(8)
    assert not path.exists()
    assert cache.stats()["disk_bytes"] <= (8 << 20)
    assert DiskMemoryTileCache(tmp_path).stats()["disk_bytes"] == cache.stats()["disk_bytes"]


@pytest.mark.asyncio
async def test_blocked_writer_preserves_latest_tile_and_ram_latency(tmp_path, monkeypatch):
    cache = DiskMemoryTileCache(tmp_path, max_mem_mb=4)
    started = threading.Event()
    release = threading.Event()
    write = cache._write_disk_entry

    def delayed(*args):
        started.set()
        release.wait(timeout=2)
        write(*args)

    monkeypatch.setattr(cache, "_write_disk_entry", delayed)
    cache.put_mem_and_schedule_disk("key", b"first")
    try:
        assert await asyncio.to_thread(started.wait, 1)
        for i in range(20):
            cache.put_mem_and_schedule_disk(str(i), b"x" * (512 << 10))
        cache.put_mem_and_schedule_disk("key", b"last")
        t0 = time.perf_counter()
        for _ in range(50):
            assert cache.get_mem("key")[0] == b"last"
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < 10.0
        print("RAM hot reads (50), ms", round(elapsed_ms, 3), cache.stats())
    finally:
        release.set()
        await cache.flush_pending_writes()
    assert cache.stats()["pending_disk_bytes"] == 0
    assert DiskMemoryTileCache(tmp_path).get("key")[0] == b"last"
    print("Flushed", cache.stats())


def test_queued_write_cannot_replace_a_newer_sync_write(tmp_path, monkeypatch):
    cache = DiskMemoryTileCache(tmp_path)
    monkeypatch.setattr(cache, "_ensure_background_writer", lambda: None)
    cache.put_mem_and_schedule_disk("key", b"pending")
    cache.put("key", b"current")
    cache._drain_pending_sync()
    assert DiskMemoryTileCache(tmp_path).get("key")[0] == b"current"


def test_expired_tile_is_removed_on_cold_lookup(tmp_path):
    with patch("time.time", return_value=1_000):
        cache = DiskMemoryTileCache(tmp_path)
        cache.put("key", b"stale", ttl_seconds=10)
    cache = DiskMemoryTileCache(tmp_path)
    with patch("time.time", return_value=1_010):
        assert cache.get("key") is None
        assert cache.stats()["disk_bytes"] == 0
