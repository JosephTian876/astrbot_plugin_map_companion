"""Persistent Disk + In-Memory LRU Tile & Style Cache with HARD TOS Guard.

Pure ``core/`` module: ZERO AstrBot imports.
Provides sub-2ms lock-free RAM hits on zoom/pan while keeping disk usage strictly bounded
(default 512 MiB, cap 1024 MiB), performing disk unlinks strictly OUTSIDE all locks,
offloading cold-tile disk persistence to a bounded background queue, precomputing ETags
once per payload, and unconditionally blocking commercial 3D / Google tiles.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

# STRICT TOS COMPLIANCE GUARD: commercial 3D / Google tiles MUST NEVER be cached.
FORBIDDEN_CACHE_SUBSTRINGS: tuple[str, ...] = (
    "google",
    "photorealistic",
    "streetview",
    "cesium_mesh",
    "googleapis",
    "tile.googleapis",
)

DEFAULT_DISK_CACHE_MAX_MB = 512
MAX_DISK_CACHE_CAP_MB = 1024
DEFAULT_MEM_CACHE_MAX_MB = 128
MAX_SINGLE_ENTRY_BYTES = 4 * 1024 * 1024
MAX_PENDING_DISK_WRITES = 256
DISK_EVICT_LOW_WATER_RATIO = 0.90


_BENIGN_WMTS_GRID_HOSTS: tuple[str, ...] = (
    "gibs.earthdata.nasa.gov/",
    "tiles.maps.eox.at/",
)


def compute_tile_etag(payload: bytes) -> str:
    """Compute canonical strong ETag for a tile payload (computed once and cached in RAM LRU)."""
    return f'"{hashlib.blake2b(payload, digest_size=12).hexdigest()}"'


def assert_tos_cacheable(key_or_url: str) -> None:
    """Raise ``PermissionError`` if ``key_or_url`` matches forbidden commercial tile substrings."""
    low = str(key_or_url or "").strip().lower()
    # NASA GIBS & EOX Sentinel-2 use OGC WMTS TileMatrixSet 'GoogleMapsCompatible' (open EPSG:3857 grid)
    if any(host_prefix in low for host_prefix in _BENIGN_WMTS_GRID_HOSTS):
        low = low.replace("/googlemapscompatible", "/wmts_epsg3857")
    for forbidden in FORBIDDEN_CACHE_SUBSTRINGS:
        if forbidden in low:
            raise PermissionError(
                f"TOS compliance guard: caching '{key_or_url}' is strictly prohibited "
                "(commercial Google / Photorealistic 3D / StreetView / Cesium mesh tiles)."
            )


class DiskMemoryTileCache:
    """Two-tier LRU cache with split RAM/Disk locks, lock-free eviction & async background disk writer."""

    def __init__(
        self,
        cache_dir: str | Path,
        *,
        max_disk_mb: int = DEFAULT_DISK_CACHE_MAX_MB,
        max_mem_mb: int = DEFAULT_MEM_CACHE_MAX_MB,
    ) -> None:
        self.cache_dir = Path(cache_dir).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._max_disk_bytes = max(8, min(MAX_DISK_CACHE_CAP_MB, int(max_disk_mb))) * 1024 * 1024
        self._max_mem_bytes = max(4, min(256, int(max_mem_mb))) * 1024 * 1024

        # Strict lock separation: _mem_lock ONLY guards RAM dict ops (<0.05ms, ZERO disk I/O),
        # _disk_lock ONLY guards _disk_index metadata (NEVER held across unlink/file I/O),
        # and the two locks are NEVER nested inside each other (deadlock-free by construction).
        self._mem_lock = threading.RLock()
        self._disk_lock = threading.RLock()
        self._lock = self._disk_lock  # legacy alias
        self._mem: OrderedDict[str, tuple[bytes, str, float, str]] = OrderedDict()
        self._mem_bytes = 0
        self._hits = 0
        self._misses = 0
        self._writes_since_prune = 0
        self._disk_index: OrderedDict[str, int] = OrderedDict()
        self._disk_bytes = 0

        # Bounded background disk persistence queue (keeps NTFS writes off the HTTP response critical path)
        self._pending_lock = threading.Lock()
        self._pending_disk_writes: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
        self._bg_writer_tasks: dict[int, asyncio.Task[Any]] = {}

        self._scan_disk_index()

    @property
    def max_disk_mb(self) -> int:
        return self._max_disk_bytes // (1024 * 1024)

    @property
    def max_mem_mb(self) -> int:
        return self._max_mem_bytes // (1024 * 1024)

    def set_max_disk_mb(self, max_mb: int) -> None:
        with self._disk_lock:
            self._max_disk_bytes = max(8, min(MAX_DISK_CACHE_CAP_MB, int(max_mb))) * 1024 * 1024
            victims = self._collect_eviction_victims_locked()
        self._unlink_victims_unlocked(victims)

    @staticmethod
    def _digest(cache_key: str) -> str:
        return hashlib.sha256(cache_key.encode("utf-8", errors="ignore")).hexdigest()

    def _paths_for_digest(self, digest: str) -> tuple[Path, Path]:
        shard = self.cache_dir / digest[:2]
        return shard / f"{digest}.bin", shard / f"{digest}.meta"

    def _scan_disk_index(self) -> None:
        entries: list[tuple[float, str, int]] = []
        try:
            for shard in self.cache_dir.iterdir():
                if not shard.is_dir():
                    continue
                for item in shard.iterdir():
                    if item.suffix != ".bin" or not item.is_file():
                        continue
                    try:
                        st = item.stat()
                        entries.append((st.st_mtime, item.stem, st.st_size))
                    except OSError:
                        continue
        except OSError:
            return
        entries.sort(key=lambda t: t[0])
        with self._disk_lock:
            self._disk_index.clear()
            self._disk_bytes = 0
            for _mtime, digest, size in entries:
                self._disk_index[digest] = size
                self._disk_bytes += size
            victims = self._collect_eviction_victims_locked()
        self._unlink_victims_unlocked(victims)

    def _get_mem_entry(self, digest: str) -> tuple[bytes, str, str] | None:
        now = time.time()
        with self._mem_lock:
            mem_entry = self._mem.get(digest)
            if mem_entry is not None:
                payload, ctype, expires_at, etag = mem_entry
                if expires_at <= 0 or expires_at > now:
                    self._mem.move_to_end(digest)
                    self._hits += 1
                    return payload, ctype, etag
                self._remove_mem_locked(digest)
        return None

    def get(self, cache_key: str) -> tuple[bytes, str] | None:
        """Fetch ``(payload, content_type)`` from memory or disk LRU (< 2ms on RAM hit)."""
        assert_tos_cacheable(cache_key)
        digest = self._digest(cache_key)
        now = time.time()

        mem_hit = self._get_mem_entry(digest)
        if mem_hit is not None:
            return mem_hit[0], mem_hit[1]

        bin_path, meta_path = self._paths_for_digest(digest)
        if not bin_path.is_file():
            with self._mem_lock:
                self._misses += 1
            return None

        try:
            meta: dict[str, Any] = {}
            if meta_path.is_file():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expires_at = float(meta.get("expires_at") or 0.0)
            if expires_at > 0 and expires_at <= now:
                self._unlink_digest(digest)
                with self._mem_lock:
                    self._misses += 1
                return None
            payload = bin_path.read_bytes()
            if not payload or len(payload) > MAX_SINGLE_ENTRY_BYTES:
                self._unlink_digest(digest)
                with self._mem_lock:
                    self._misses += 1
                return None
            ctype = str(meta.get("content_type") or "application/octet-stream")
        except Exception:
            with self._mem_lock:
                self._misses += 1
            return None

        etag = compute_tile_etag(payload)
        with self._disk_lock:
            if digest in self._disk_index:
                self._disk_index.move_to_end(digest)
            else:
                self._disk_index[digest] = len(payload)
                self._disk_bytes += len(payload)
        with self._mem_lock:
            self._hits += 1
            self._put_mem_locked(digest, payload, ctype, expires_at, etag)
        return payload, ctype

    def _write_disk_entry(self, digest: str, payload: bytes, ctype: str, expires_at: float) -> None:
        """Atomically persist one entry to disk and evict victims strictly OUTSIDE locks."""
        bin_path, meta_path = self._paths_for_digest(digest)
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_bin = bin_path.with_suffix(".bin.tmp")
        tmp_meta = meta_path.with_suffix(".meta.tmp")
        meta_doc = {
            "content_type": ctype,
            "size_bytes": len(payload),
            "expires_at": expires_at,
            "stored_at": time.time(),
        }
        try:
            tmp_bin.write_bytes(payload)
            os.replace(tmp_bin, bin_path)
            tmp_meta.write_text(json.dumps(meta_doc, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp_meta, meta_path)
        except OSError:
            tmp_bin.unlink(missing_ok=True)
            tmp_meta.unlink(missing_ok=True)
            return

        victims: list[str] = []
        with self._disk_lock:
            old_size = self._disk_index.pop(digest, 0)
            self._disk_bytes = max(0, self._disk_bytes - old_size) + len(payload)
            self._disk_index[digest] = len(payload)
            self._writes_since_prune += 1
            if self._disk_bytes > self._max_disk_bytes or self._writes_since_prune >= 64:
                self._writes_since_prune = 0
                victims = self._collect_eviction_victims_locked()
        if victims:
            self._unlink_victims_unlocked(victims)

    def put_mem(
        self,
        cache_key: str,
        payload: bytes,
        content_type: str = "application/octet-stream",
        *,
        ttl_seconds: float | None = None,
    ) -> tuple[str, str, float, str] | None:
        """Insert directly into RAM LRU (< 0.05ms, zero disk I/O, precomputes ETag once)."""
        assert_tos_cacheable(cache_key)
        if not payload or len(payload) > MAX_SINGLE_ENTRY_BYTES:
            return None
        digest = self._digest(cache_key)
        expires_at = (time.time() + float(ttl_seconds)) if ttl_seconds and ttl_seconds > 0 else 0.0
        ctype = (content_type or "application/octet-stream").split(";")[0].strip()
        etag = compute_tile_etag(payload)
        with self._mem_lock:
            self._put_mem_locked(digest, payload, ctype, expires_at, etag)
        return digest, ctype, expires_at, etag

    def put(
        self,
        cache_key: str,
        payload: bytes,
        content_type: str = "application/octet-stream",
        *,
        ttl_seconds: float | None = None,
        persist_disk: bool = True,
    ) -> None:
        """Store ``payload`` into memory LRU (and synchronously persist to disk when ``persist_disk=True``)."""
        stored = self.put_mem(cache_key, payload, content_type, ttl_seconds=ttl_seconds)
        if stored is None or not persist_disk:
            return
        digest, ctype, expires_at, _etag = stored
        self._write_disk_entry(digest, payload, ctype, expires_at)

    def get_mem(self, cache_key: str) -> tuple[bytes, str] | None:
        """Fast in-memory-only LRU lookup (zero disk I/O, never blocked by disk eviction)."""
        assert_tos_cacheable(cache_key)
        digest = self._digest(cache_key)
        mem_hit = self._get_mem_entry(digest)
        if mem_hit is not None:
            return mem_hit[0], mem_hit[1]
        return None

    def get_mem_etag(self, cache_key: str) -> str | None:
        """O(1) precomputed ETag lookup from RAM LRU (zero blake2b hashing on hot hits)."""
        try:
            assert_tos_cacheable(cache_key)
        except PermissionError:
            return None
        digest = self._digest(cache_key)
        now = time.time()
        with self._mem_lock:
            entry = self._mem.get(digest)
            if entry is None:
                return None
            _payload, _ctype, expires_at, etag = entry
            if expires_at > 0 and expires_at <= now:
                return None
            return etag

    async def get_async(self, cache_key: str) -> tuple[bytes, str] | None:
        """Non-blocking async cache lookup: RAM fast-path on loop, disk I/O offloaded via ``asyncio.to_thread``."""
        mem_hit = self.get_mem(cache_key)
        if mem_hit is not None:
            return mem_hit
        return await asyncio.to_thread(self.get, cache_key)

    async def put_async(
        self,
        cache_key: str,
        payload: bytes,
        content_type: str = "application/octet-stream",
        *,
        ttl_seconds: float | None = None,
        persist_disk: bool = True,
    ) -> None:
        """Non-blocking async cache write: RAM-only writes stay inline, disk writes offload via ``asyncio.to_thread``."""
        stored = self.put_mem(cache_key, payload, content_type, ttl_seconds=ttl_seconds)
        if stored is None or not persist_disk:
            return
        digest, ctype, expires_at, _etag = stored
        await asyncio.to_thread(self._write_disk_entry, digest, payload, ctype, expires_at)

    def put_mem_and_schedule_disk(
        self,
        cache_key: str,
        payload: bytes,
        content_type: str = "application/octet-stream",
        *,
        ttl_seconds: float | None = None,
        persist_disk: bool = True,
    ) -> None:
        """Write to RAM immediately (<0.05ms) and enqueue disk persistence onto bounded background writer."""
        stored = self.put_mem(cache_key, payload, content_type, ttl_seconds=ttl_seconds)
        if stored is None or not persist_disk:
            return
        digest, ctype, expires_at, _etag = stored
        with self._pending_lock:
            self._pending_disk_writes.pop(digest, None)
            self._pending_disk_writes[digest] = (payload, ctype, expires_at)
            while len(self._pending_disk_writes) > MAX_PENDING_DISK_WRITES:
                self._pending_disk_writes.popitem(last=False)
        self._ensure_background_writer()

    def _ensure_background_writer(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No running event loop (sync caller): drain inline safely.
            self._drain_pending_sync()
            return
        loop_id = id(loop)
        existing = self._bg_writer_tasks.get(loop_id)
        if existing is not None and not existing.done():
            return

        async def _drain() -> None:
            try:
                while True:
                    with self._pending_lock:
                        if not self._pending_disk_writes:
                            return
                        digest, (payload, ctype, expires_at) = self._pending_disk_writes.popitem(last=False)
                    try:
                        await asyncio.to_thread(self._write_disk_entry, digest, payload, ctype, expires_at)
                    except Exception:
                        pass
            finally:
                self._bg_writer_tasks.pop(loop_id, None)
                with self._pending_lock:
                    has_more = bool(self._pending_disk_writes)
                if has_more and not loop.is_closed():
                    self._ensure_background_writer()

        task = loop.create_task(_drain(), name="map_tile_cache_disk_writer")
        self._bg_writer_tasks[loop_id] = task

    def _drain_pending_sync(self) -> None:
        while True:
            with self._pending_lock:
                if not self._pending_disk_writes:
                    return
                digest, (payload, ctype, expires_at) = self._pending_disk_writes.popitem(last=False)
            try:
                self._write_disk_entry(digest, payload, ctype, expires_at)
            except Exception:
                pass

    async def flush_pending_writes(self, timeout: float = 5.0) -> None:
        """Wait for all queued background disk writes on the current loop to finish cleanly."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._drain_pending_sync()
            return
        deadline = time.monotonic() + max(0.1, float(timeout))
        while True:
            task = self._bg_writer_tasks.get(id(loop))
            if task is not None and not task.done():
                rem = max(0.05, deadline - time.monotonic())
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=rem)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    break
            with self._pending_lock:
                if not self._pending_disk_writes:
                    break
            if time.monotonic() >= deadline:
                break
            self._ensure_background_writer()
            await asyncio.sleep(0.005)

    def _put_mem_locked(self, digest: str, payload: bytes, ctype: str, expires_at: float, etag: str) -> None:
        if len(payload) > self._max_mem_bytes // 2:
            return
        self._remove_mem_locked(digest)
        self._mem[digest] = (payload, ctype, expires_at, etag)
        self._mem_bytes += len(payload)
        while self._mem_bytes > self._max_mem_bytes and self._mem:
            _old_k, (old_payload, _old_ct, _old_exp, _old_etag) = self._mem.popitem(last=False)
            self._mem_bytes = max(0, self._mem_bytes - len(old_payload))

    def _remove_mem_locked(self, digest: str) -> None:
        prev = self._mem.pop(digest, None)
        if prev is not None:
            self._mem_bytes = max(0, self._mem_bytes - len(prev[0]))

    def _unlink_digest(self, digest: str) -> None:
        bin_path, meta_path = self._paths_for_digest(digest)
        try:
            bin_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            meta_path.unlink(missing_ok=True)
        except OSError:
            pass
        with self._disk_lock:
            old_size = self._disk_index.pop(digest, 0)
            self._disk_bytes = max(0, self._disk_bytes - old_size)
        with self._mem_lock:
            self._remove_mem_locked(digest)

    def _collect_eviction_victims_locked(self) -> list[str]:
        """Pop LRU victims from metadata inside ``_disk_lock`` ONLY; callers unlink OUTSIDE all locks."""
        if self._disk_bytes <= self._max_disk_bytes:
            return []
        target = (
            int(self._max_disk_bytes * DISK_EVICT_LOW_WATER_RATIO)
            if self._max_disk_bytes >= 1024 * 1024
            else self._max_disk_bytes
        )
        victims: list[str] = []
        while self._disk_bytes > target and self._disk_index:
            victim_digest, victim_size = self._disk_index.popitem(last=False)
            self._disk_bytes = max(0, self._disk_bytes - victim_size)
            victims.append(victim_digest)
        return victims

    def _unlink_victims_unlocked(self, victims: list[str]) -> None:
        if not victims:
            return
        with self._mem_lock:
            for digest in victims:
                self._remove_mem_locked(digest)
        for digest in victims:
            bin_path, meta_path = self._paths_for_digest(digest)
            try:
                bin_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                meta_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _evict_disk_locked(self) -> None:
        """Backward-compatible helper: collects victims under lock and unlinks outside."""
        victims = self._collect_eviction_victims_locked()
        if victims:
            # Note: callers holding _disk_lock should prefer _collect_eviction_victims_locked + _unlink_victims_unlocked.
            for digest in victims:
                bin_path, meta_path = self._paths_for_digest(digest)
                try:
                    bin_path.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    meta_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def stats(self) -> dict[str, Any]:
        with self._disk_lock:
            disk_entries = len(self._disk_index)
            disk_bytes = self._disk_bytes
            max_disk_mb = self.max_disk_mb
        with self._mem_lock:
            mem_entries = len(self._mem)
            mem_bytes = self._mem_bytes
            max_mem_mb = self.max_mem_mb
            hits = self._hits
            misses = self._misses
        total_req = hits + misses
        return {
            "disk_entries": disk_entries,
            "disk_mb": round(disk_bytes / (1024 * 1024), 2),
            "max_disk_mb": max_disk_mb,
            "mem_entries": mem_entries,
            "mem_mb": round(mem_bytes / (1024 * 1024), 2),
            "max_mem_mb": max_mem_mb,
            "hits": hits,
            "misses": misses,
            "hit_rate": round(hits / total_req, 3) if total_req else 0.0,
        }
