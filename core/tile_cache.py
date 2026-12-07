"""Persistent Disk + In-Memory LRU Tile & Style Cache with HARD TOS Guard.

Pure ``core/`` module: ZERO AstrBot imports.
Provides sub-5ms hits on zoom/pan while keeping disk usage strictly bounded
(default 200 MiB) and unconditionally blocking commercial 3D / Google tiles.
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

DEFAULT_DISK_CACHE_MAX_MB = 200
DEFAULT_MEM_CACHE_MAX_MB = 128
MAX_SINGLE_ENTRY_BYTES = 4 * 1024 * 1024


_BENIGN_WMTS_GRID_HOSTS: tuple[str, ...] = (
    "gibs.earthdata.nasa.gov/",
    "tiles.maps.eox.at/",
)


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
    """Two-tier LRU cache: fast in-memory OrderedDict + persistent sharded disk store."""

    def __init__(
        self,
        cache_dir: str | Path,
        *,
        max_disk_mb: int = DEFAULT_DISK_CACHE_MAX_MB,
        max_mem_mb: int = DEFAULT_MEM_CACHE_MAX_MB,
    ) -> None:
        self.cache_dir = Path(cache_dir).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._max_disk_bytes = max(8, min(200, int(max_disk_mb))) * 1024 * 1024
        self._max_mem_bytes = max(4, min(256, int(max_mem_mb))) * 1024 * 1024

        self._lock = threading.RLock()
        self._mem: OrderedDict[str, tuple[bytes, str, float]] = OrderedDict()
        self._mem_bytes = 0
        self._hits = 0
        self._misses = 0
        self._writes_since_prune = 0
        self._disk_index: OrderedDict[str, int] = OrderedDict()
        self._disk_bytes = 0
        self._scan_disk_index()

    @property
    def max_disk_mb(self) -> int:
        return self._max_disk_bytes // (1024 * 1024)

    @property
    def max_mem_mb(self) -> int:
        return self._max_mem_bytes // (1024 * 1024)

    def set_max_disk_mb(self, max_mb: int) -> None:
        with self._lock:
            self._max_disk_bytes = max(8, min(200, int(max_mb))) * 1024 * 1024
            self._evict_disk_locked()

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
        with self._lock:
            self._disk_index.clear()
            self._disk_bytes = 0
            for _mtime, digest, size in entries:
                self._disk_index[digest] = size
                self._disk_bytes += size
            self._evict_disk_locked()

    def get(self, cache_key: str) -> tuple[bytes, str] | None:
        """Fetch ``(payload, content_type)`` from memory or disk LRU (< 5ms on hit)."""
        assert_tos_cacheable(cache_key)
        digest = self._digest(cache_key)
        now = time.time()

        with self._lock:
            mem_entry = self._mem.get(digest)
            if mem_entry is not None:
                payload, ctype, expires_at = mem_entry
                if expires_at <= 0 or expires_at > now:
                    self._mem.move_to_end(digest)
                    self._hits += 1
                    return payload, ctype
                self._remove_mem_locked(digest)

        bin_path, meta_path = self._paths_for_digest(digest)
        if not bin_path.is_file():
            with self._lock:
                self._misses += 1
            return None

        try:
            meta: dict[str, Any] = {}
            if meta_path.is_file():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            expires_at = float(meta.get("expires_at") or 0.0)
            if expires_at > 0 and expires_at <= now:
                self._unlink_digest(digest)
                with self._lock:
                    self._misses += 1
                return None
            payload = bin_path.read_bytes()
            if not payload or len(payload) > MAX_SINGLE_ENTRY_BYTES:
                self._unlink_digest(digest)
                with self._lock:
                    self._misses += 1
                return None
            ctype = str(meta.get("content_type") or "application/octet-stream")
        except Exception:
            with self._lock:
                self._misses += 1
            return None

        with self._lock:
            self._hits += 1
            if digest in self._disk_index:
                self._disk_index.move_to_end(digest)
            else:
                self._disk_index[digest] = len(payload)
                self._disk_bytes += len(payload)
            self._put_mem_locked(digest, payload, ctype, expires_at)
        return payload, ctype

    def put(
        self,
        cache_key: str,
        payload: bytes,
        content_type: str = "application/octet-stream",
        *,
        ttl_seconds: float | None = None,
        persist_disk: bool = True,
    ) -> None:
        """Store ``payload`` into memory LRU (and optionally persistent disk LRU when ``persist_disk=True``)."""
        assert_tos_cacheable(cache_key)
        if not payload or len(payload) > MAX_SINGLE_ENTRY_BYTES:
            return
        digest = self._digest(cache_key)
        expires_at = (time.time() + float(ttl_seconds)) if ttl_seconds and ttl_seconds > 0 else 0.0
        ctype = (content_type or "application/octet-stream").split(";")[0].strip()

        if not persist_disk:
            with self._lock:
                self._put_mem_locked(digest, payload, ctype, expires_at)
            return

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

        with self._lock:
            old_size = self._disk_index.pop(digest, 0)
            self._disk_bytes = max(0, self._disk_bytes - old_size) + len(payload)
            self._disk_index[digest] = len(payload)
            self._put_mem_locked(digest, payload, ctype, expires_at)
            self._writes_since_prune += 1
            if self._disk_bytes > self._max_disk_bytes or self._writes_since_prune >= 64:
                self._writes_since_prune = 0
                self._evict_disk_locked()

    def get_mem(self, cache_key: str) -> tuple[bytes, str] | None:
        """Fast in-memory-only LRU lookup (zero disk I/O)."""
        assert_tos_cacheable(cache_key)
        digest = self._digest(cache_key)
        now = time.time()
        with self._lock:
            mem_entry = self._mem.get(digest)
            if mem_entry is not None:
                payload, ctype, expires_at = mem_entry
                if expires_at <= 0 or expires_at > now:
                    self._mem.move_to_end(digest)
                    self._hits += 1
                    return payload, ctype
                self._remove_mem_locked(digest)
        return None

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
        assert_tos_cacheable(cache_key)
        if not payload or len(payload) > MAX_SINGLE_ENTRY_BYTES:
            return
        if not persist_disk:
            self.put(
                cache_key,
                payload,
                content_type,
                ttl_seconds=ttl_seconds,
                persist_disk=False,
            )
            return
        await asyncio.to_thread(
            self.put,
            cache_key,
            payload,
            content_type,
            ttl_seconds=ttl_seconds,
            persist_disk=True,
        )

    def _put_mem_locked(self, digest: str, payload: bytes, ctype: str, expires_at: float) -> None:
        if len(payload) > self._max_mem_bytes // 2:
            return
        self._remove_mem_locked(digest)
        self._mem[digest] = (payload, ctype, expires_at)
        self._mem_bytes += len(payload)
        while self._mem_bytes > self._max_mem_bytes and self._mem:
            _old_k, (old_payload, _old_ct, _old_exp) = self._mem.popitem(last=False)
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
        with self._lock:
            old_size = self._disk_index.pop(digest, 0)
            self._disk_bytes = max(0, self._disk_bytes - old_size)
            self._remove_mem_locked(digest)

    def _evict_disk_locked(self) -> None:
        while self._disk_bytes > self._max_disk_bytes and self._disk_index:
            victim_digest, victim_size = self._disk_index.popitem(last=False)
            self._disk_bytes = max(0, self._disk_bytes - victim_size)
            self._remove_mem_locked(victim_digest)
            bin_path, meta_path = self._paths_for_digest(victim_digest)
            try:
                bin_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                meta_path.unlink(missing_ok=True)
            except OSError:
                pass

    def stats(self) -> dict[str, Any]:
        with self._lock:
            total_req = self._hits + self._misses
            return {
                "disk_entries": len(self._disk_index),
                "disk_mb": round(self._disk_bytes / (1024 * 1024), 2),
                "max_disk_mb": self.max_disk_mb,
                "mem_entries": len(self._mem),
                "mem_mb": round(self._mem_bytes / (1024 * 1024), 2),
                "max_mem_mb": self.max_mem_mb,
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / total_req, 3) if total_req else 0.0,
            }
