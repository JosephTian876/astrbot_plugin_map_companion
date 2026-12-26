"""World-Class 4-Tier Offline Map Engine: Natural Earth Tier 0 + Pure-Python PMTiles v3 & MBTiles.

Pure ``core/`` module: ZERO AstrBot imports.

Strictly open-data & TOS-compliant:
- Tier 0: Built-in Natural Earth 110m vector bundle (Public Domain / CC0, <= 450 KB)
- Tier 1: Explicitly licensed global vector base packs in local .mbtiles files.
- Tier 2: City-scoped vector packs (``city_light`` z0-z12, ``city_3d`` z0-z15 with 3D buildings)
- Tier 3: Zero-RAM-load local ``.pmtiles`` v3 (RFC 7233 HTTP 206 Range + Hilbert tile reader)
          and local ``.mbtiles`` external mounting (strictly unmount-only on delete!)

NEVER downloads or persists Esri, AMap, Google, or commercial tiles to disk.
"""

from __future__ import annotations

import asyncio
import copy
import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import threading
import tempfile
import uuid
import time
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import diagnostics
from .city_seeds import CURATED_OFFLINE_CITIES as _CANONICAL_OFFLINE_CITIES
from .proxy_config import get_configured_proxy, http_get_bytes
from .world_models import resolve_tile_theme_id

# ---------------------------------------------------------------------------
# Strict Open-Source / Open-Data Allowlist & Commercial TOS Guard
# ---------------------------------------------------------------------------

ALLOWED_OFFLINE_TILE_HOSTS: frozenset[str] = frozenset({
    "build.protomaps.com",
    "data.protomaps.com",
    "maps.protomaps.com",
})

AWS_TERRARIUM_DEM_HOST = "s3.amazonaws.com"
AWS_TERRARIUM_DEM_PATH_PREFIX = "/elevation-tiles-prod/terrarium/"
AWS_TERRARIUM_DEM_TEMPLATE = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
OFFLINE_DEM_MIN_ZOOM = 0
OFFLINE_DEM_MAX_ZOOM = 10
OFFLINE_DEM_MAX_TILES = 400
OFFLINE_DEM_MAX_BYTES = 16 * 1024 * 1024  # 16 MiB safe storage ceiling per regional pack

FORBIDDEN_OFFLINE_SOURCE_SUBSTRINGS: tuple[str, ...] = (
    "esri",
    "arcgisonline",
    "amap",
    "autonavi",
    "gaode",
    "google",
    "googleapis",
    "photorealistic",
    "streetview",
    "cesium",
    "tianditu",
    "mapbox",
    "bing.com",
    "virtualearth",
)

DEFAULT_DOWNLOAD_CONCURRENCY = 4
MAX_DOWNLOAD_CONCURRENCY = 4
MAX_BASE_TILES = 3000
MAX_BASE_BYTES = 50_000_000
MAX_RANGE_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MiB cap per HTTP 206 response chunk

_BUNDLED_GEO_CACHE_LOCK = threading.Lock()
_BUNDLED_GEO_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def _load_bundled_json_cached(path: Path) -> dict[str, Any]:
    """Load an immutable bundled GeoJSON asset once per process, keyed by (path, size, mtime_ns)."""
    resolved = path.resolve()
    st = resolved.stat()
    key = (str(resolved), int(st.st_size), int(st.st_mtime_ns))
    with _BUNDLED_GEO_CACHE_LOCK:
        hit = _BUNDLED_GEO_CACHE.get(key)
        if hit is not None:
            return hit
    parsed = json.loads(resolved.read_text(encoding="utf-8"))
    with _BUNDLED_GEO_CACHE_LOCK:
        if len(_BUNDLED_GEO_CACHE) >= 8:
            _BUNDLED_GEO_CACHE.clear()
        _BUNDLED_GEO_CACHE[key] = parsed
    return parsed

# Tier definitions presented to the UI
OFFLINE_TIERS: tuple[dict[str, Any], ...] = (
    {
        "id": "tier0_natural_earth",
        "tier": 0,
        "name": "内置博物馆级自然地球矢量底图",
        "license": "Public Domain (CC0)",
        "zoom_range": "z0–z6",
        "est_size_label": "已内置（0 下载）",
        "description": "Natural Earth 110m 全球大陆、国界、经纬网与中文大洋/国家/首都注记，断网零等待即开即用。",
    },
    {
        "id": "global_base",
        "tier": 1,
        "name": "全球矢量基础离线包",
        "license": "按授权图源许可",
        "min_zoom": 0,
        "max_zoom": 5,
        "zoom_range": "z0–z5",
        "est_size_label": "约 15–35 MB",
        "description": "使用授权的矢量图源，保存全球路网、水系与行政边界。",
    },
    {
        "id": "city_light",
        "tier": 2,
        "name": "轻享城际版",
        "license": "按授权图源许可",
        "min_zoom": 0,
        "max_zoom": 12,
        "zoom_range": "z0–z12",
        "est_size_label": "约 5–12 MB",
        "description": "覆盖目标城市及周边主干道、水系、绿地与中文地名，小巧省空间。",
    },
    {
        "id": "city_3d",
        "tier": 2,
        "name": "精细街景 + 3D 建筑版",
        "license": "按授权图源许可",
        "min_zoom": 0,
        "max_zoom": 15,
        "zoom_range": "z0–z15",
        "est_size_label": "约 20–50 MB",
        "description": "完整街道细节与 3D 立体建筑轮廓高度，支持离线 3D 俯仰漫游与中文路名。",
    },
    {
        "id": "local_mount",
        "tier": 3,
        "name": "挂载本地 .pmtiles / .mbtiles 文件",
        "license": "PMTiles v3 (BSD-3-Clause) / MBTiles",
        "zoom_range": "按文件元数据",
        "est_size_label": "零复制直读（支持 100GB+）",
        "description": "直接挂载任意本机离线地图档案，按需 Range 分片读取，绝不整文件载入内存。",
    },
)

# Neutral curated global city catalog for quick offline pack search (0 personal lore)
CURATED_OFFLINE_CITIES: tuple[dict[str, Any], ...] = _CANONICAL_OFFLINE_CITIES


def assert_offline_source_allowed(url: str, *, allow_localhost: bool = False) -> str:
    """Enforce strict open-source offline pack download compliance.

    Unconditionally blocks Esri, AMap, Google, Tianditu, and commercial endpoints.
    """
    clean = str(url or "").strip()
    if not clean:
        raise PermissionError("离线包下载源地址不能为空。")
    low = clean.lower()
    for bad in FORBIDDEN_OFFLINE_SOURCE_SUBSTRINGS:
        if bad in low:
            raise PermissionError(
                f"许可与合规拦截：严禁将商业闭源地图服务（命中 '{bad}'）下载或归档至本地离线包。"
                "请使用明确允许离线下载的来源或挂载本地档案。"
            )
    parsed = urlparse(clean)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    path_low = (parsed.path or "").lower()
    if allow_localhost and host in ("127.0.0.1", "localhost", "::1") and scheme in ("http", "https"):
        return clean
    if scheme == "https" and host == AWS_TERRARIUM_DEM_HOST and path_low.startswith(AWS_TERRARIUM_DEM_PATH_PREFIX):
        return clean
    if scheme != "https" or host not in ALLOWED_OFFLINE_TILE_HOSTS:
        raise PermissionError(
            "此来源不支持离线下载。公共 OSM 图块仅供在线浏览，可挂载已有的本地地图档案。"
        )
    return clean


# ---------------------------------------------------------------------------
# Pure-Python PMTiles v3 Reader, Writer & RFC 7233 Byte-Range Support
# ---------------------------------------------------------------------------

PMTILES_MAGIC = b"PMTiles"
PMTILES_V3_HEADER_SIZE = 127
PMTILES_V3_STRUCT = struct.Struct("<7sBQQQQQQQQQQQBBBBBBiiiiBii")

PMTILES_TILE_TYPES: dict[int, tuple[str, str]] = {
    0: ("unknown", "application/octet-stream"),
    1: ("pbf", "application/x-protobuf"),
    2: ("png", "image/png"),
    3: ("jpg", "image/jpeg"),
    4: ("webp", "image/webp"),
    5: ("avif", "image/avif"),
}

PMTILES_COMPRESSIONS: dict[int, str] = {
    0: "unknown",
    1: "none",
    2: "gzip",
    3: "brotli",
    4: "zstd",
}

_TZ_VALUES = tuple(
    (4**z - 1) // 3 for z in range(32)
)


def _hilbert_rot(n: int, x: int, y: int, rx: int, ry: int) -> tuple[int, int]:
    if ry == 0:
        if rx == 1:
            x = n - 1 - x
            y = n - 1 - y
        x, y = y, x
    return x, y


def zxy_to_tile_id(z: int, x: int, y: int) -> int:
    """Convert Web Mercator (z, x, y) into a PMTiles v3 Hilbert TileID."""
    if z < 0 or z > 26:
        raise ValueError(f"Unsupported zoom level: {z}")
    n = 1 << z
    if x < 0 or y < 0 or x >= n or y >= n:
        raise ValueError(f"Tile coordinates out of range for z={z}: ({x}, {y})")
    acc = _TZ_VALUES[z]
    tx, ty = x, y
    d = 0
    s = n >> 1
    while s > 0:
        rx = 1 if (tx & s) > 0 else 0
        ry = 1 if (ty & s) > 0 else 0
        d += s * s * ((3 * rx) ^ ry)
        tx, ty = _hilbert_rot(s, tx, ty, rx, ry)
        s >>= 1
    return acc + d


def _encode_varint(val: int) -> bytes:
    if val < 0:
        raise ValueError("Varint must be non-negative")
    out = bytearray()
    while val >= 0x80:
        out.append((val & 0x7F) | 0x80)
        val >>= 7
    out.append(val)
    return bytes(out)


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    length = len(buf)
    while pos < length:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("PMTiles varint overflow")
    raise ValueError("Unexpected EOF while decoding PMTiles varint")


def _decompress_internal(raw: bytes, compression: int) -> bytes:
    if compression in (0, 1):
        return raw
    if compression == 2:
        return gzip.decompress(raw)
    if compression == 3:
        try:
            import brotli  # type: ignore[import-not-found]
            return brotli.decompress(raw)
        except Exception as exc:
            raise RuntimeError("Brotli decompression unavailable for PMTiles internal block") from exc
    if compression == 4:
        try:
            import zstandard  # type: ignore[import-not-found]
            return zstandard.ZstdDecompressor().decompress(raw)
        except Exception as exc:
            raise RuntimeError("Zstd decompression unavailable for PMTiles internal block") from exc
    return raw


def deserialize_pmtiles_directory(raw: bytes, internal_compression: int = 2) -> list[tuple[int, int, int, int]]:
    """Decode a PMTiles v3 directory into a list of ``(tile_id, offset, length, run_length)``."""
    data = _decompress_internal(raw, internal_compression)
    if not data:
        return []
    pos = 0
    num_entries, pos = _read_varint(data, pos)
    tile_ids: list[int] = []
    last_id = 0
    for _ in range(num_entries):
        delta, pos = _read_varint(data, pos)
        last_id += delta
        tile_ids.append(last_id)
    run_lengths: list[int] = []
    for _ in range(num_entries):
        rl, pos = _read_varint(data, pos)
        run_lengths.append(rl)
    lengths: list[int] = []
    for _ in range(num_entries):
        ln, pos = _read_varint(data, pos)
        lengths.append(ln)
    offsets: list[int] = []
    for i in range(num_entries):
        tmp, pos = _read_varint(data, pos)
        if i > 0 and tmp == 0:
            offsets.append(offsets[i - 1] + lengths[i - 1])
        else:
            offsets.append(tmp - 1)
    return list(zip(tile_ids, offsets, lengths, run_lengths))


def serialize_pmtiles_directory(entries: list[tuple[int, int, int, int]], *, compress: bool = True) -> bytes:
    """Serialize sorted ``(tile_id, offset, length, run_length)`` entries into PMTiles v3 directory bytes."""
    buf = bytearray()
    buf.extend(_encode_varint(len(entries)))
    last_id = 0
    for tile_id, _off, _ln, _rl in entries:
        buf.extend(_encode_varint(tile_id - last_id))
        last_id = tile_id
    for _tid, _off, _ln, rl in entries:
        buf.extend(_encode_varint(rl))
    for _tid, _off, ln, _rl in entries:
        buf.extend(_encode_varint(ln))
    for i, (_tid, off, ln, _rl) in enumerate(entries):
        if i > 0 and off == entries[i - 1][1] + entries[i - 1][2]:
            buf.extend(_encode_varint(0))
        else:
            buf.extend(_encode_varint(off + 1))
    raw = bytes(buf)
    return gzip.compress(raw, compresslevel=6) if compress else raw


def _find_pmtiles_entry(
    entries: list[tuple[int, int, int, int]],
    tile_id: int,
) -> tuple[int, int, int, int] | None:
    lo = 0
    hi = len(entries) - 1
    while lo <= hi:
        mid = (lo + hi) >> 1
        entry_id = entries[mid][0]
        if tile_id == entry_id:
            return entries[mid]
        if tile_id < entry_id:
            hi = mid - 1
        else:
            lo = mid + 1
    if hi >= 0:
        cand = entries[hi]
        cand_id, _off, _ln, run_len = cand
        if run_len == 0:
            return cand
        if tile_id - cand_id < run_len:
            return cand
    return None


class PMTilesReader:
    """Zero-full-RAM PMTiles v3 reader using targeted file seeks (handles 100GB+ archives)."""

    def __init__(self, file_path: str | Path) -> None:
        self.path = Path(file_path)
        self.header = self._read_and_validate_header()
        self._root_entries: list[tuple[int, int, int, int]] | None = None
        self._metadata_cache: dict[str, Any] | None = None

    def _read_and_validate_header(self) -> dict[str, Any]:
        if not self.path.is_file():
            raise FileNotFoundError(f"PMTiles 文件不存在：{self.path}")
        file_size = self.path.stat().st_size
        if file_size < PMTILES_V3_HEADER_SIZE:
            raise ValueError("无效的 PMTiles 文件：文件长度小于 127 字节规范头。")
        with self.path.open("rb") as fh:
            raw = fh.read(PMTILES_V3_HEADER_SIZE)
        if len(raw) != PMTILES_V3_HEADER_SIZE:
            raise ValueError("无效的 PMTiles 文件：无法完整读取 127 字节规范头。")
        fields = PMTILES_V3_STRUCT.unpack(raw)
        magic, version = fields[0], fields[1]
        if magic != PMTILES_MAGIC or version != 3:
            raise ValueError(
                f"无效的 PMTiles v3 文件头：期望魔数 PMTiles\\x03，实际为 {magic!r} v{version}。"
            )
        (
            _magic,
            _ver,
            root_dir_offset,
            root_dir_length,
            metadata_offset,
            metadata_length,
            leaf_dirs_offset,
            leaf_dirs_length,
            tile_data_offset,
            tile_data_length,
            addressed_tiles_count,
            tile_entries_count,
            tile_contents_count,
            clustered,
            internal_compression,
            tile_compression,
            tile_type,
            min_zoom,
            max_zoom,
            min_lon_e7,
            min_lat_e7,
            max_lon_e7,
            max_lat_e7,
            center_zoom,
            center_lon_e7,
            center_lat_e7,
        ) = fields

        if root_dir_offset + root_dir_length > file_size:
            raise ValueError("PMTiles 根目录偏移超出文件大小，文件可能已损坏。")
        if metadata_offset + metadata_length > file_size:
            raise ValueError("PMTiles 元数据偏移超出文件大小，文件可能已损坏。")

        fmt_ext, content_type = PMTILES_TILE_TYPES.get(tile_type, ("bin", "application/octet-stream"))
        return {
            "spec_version": 3,
            "file_size": file_size,
            "root_dir_offset": root_dir_offset,
            "root_dir_length": root_dir_length,
            "metadata_offset": metadata_offset,
            "metadata_length": metadata_length,
            "leaf_dirs_offset": leaf_dirs_offset,
            "leaf_dirs_length": leaf_dirs_length,
            "tile_data_offset": tile_data_offset,
            "tile_data_length": tile_data_length,
            "addressed_tiles_count": addressed_tiles_count,
            "tile_entries_count": tile_entries_count,
            "tile_contents_count": tile_contents_count,
            "clustered": bool(clustered),
            "internal_compression": internal_compression,
            "internal_compression_name": PMTILES_COMPRESSIONS.get(internal_compression, "unknown"),
            "tile_compression": tile_compression,
            "tile_compression_name": PMTILES_COMPRESSIONS.get(tile_compression, "unknown"),
            "tile_type": tile_type,
            "format": fmt_ext,
            "content_type": content_type,
            "is_vector": tile_type == 1,
            "min_zoom": int(min_zoom),
            "max_zoom": int(max_zoom),
            "bounds": [
                round(min_lon_e7 / 1e7, 6),
                round(min_lat_e7 / 1e7, 6),
                round(max_lon_e7 / 1e7, 6),
                round(max_lat_e7 / 1e7, 6),
            ],
            "center": [
                round(center_lon_e7 / 1e7, 6),
                round(center_lat_e7 / 1e7, 6),
                int(center_zoom),
            ],
        }

    def read_metadata(self) -> dict[str, Any]:
        if self._metadata_cache is not None:
            return dict(self._metadata_cache)
        length = int(self.header["metadata_length"])
        if length <= 0 or length > 8 * 1024 * 1024:
            self._metadata_cache = {}
            return {}
        with self.path.open("rb") as fh:
            fh.seek(int(self.header["metadata_offset"]))
            raw = fh.read(length)
        try:
            decoded = _decompress_internal(raw, int(self.header["internal_compression"]))
            parsed = json.loads(decoded.decode("utf-8"))
            self._metadata_cache = parsed if isinstance(parsed, dict) else {}
        except Exception:
            self._metadata_cache = {}
        return dict(self._metadata_cache)

    def _get_root_entries(self) -> list[tuple[int, int, int, int]]:
        if self._root_entries is not None:
            return self._root_entries
        with self.path.open("rb") as fh:
            fh.seek(int(self.header["root_dir_offset"]))
            raw = fh.read(int(self.header["root_dir_length"]))
        self._root_entries = deserialize_pmtiles_directory(raw, int(self.header["internal_compression"]))
        return self._root_entries

    def get_tile(self, z: int, x: int, y: int) -> tuple[bytes, str, bool] | None:
        """Read a single tile ``(payload, content_type, is_gzip)`` using O(log N) seeks only."""
        if z < self.header["min_zoom"] or z > self.header["max_zoom"]:
            return None
        try:
            tile_id = zxy_to_tile_id(z, x, y)
        except ValueError:
            return None

        entries = self._get_root_entries()
        entry = _find_pmtiles_entry(entries, tile_id)
        if entry is None:
            return None

        depth = 0
        while entry is not None and entry[3] == 0 and depth < 4:
            depth += 1
            leaf_off = int(self.header["leaf_dirs_offset"]) + entry[1]
            leaf_len = entry[2]
            if leaf_len <= 0 or leaf_len > 8 * 1024 * 1024:
                return None
            with self.path.open("rb") as fh:
                fh.seek(leaf_off)
                leaf_raw = fh.read(leaf_len)
            leaf_entries = deserialize_pmtiles_directory(leaf_raw, int(self.header["internal_compression"]))
            entry = _find_pmtiles_entry(leaf_entries, tile_id)

        if entry is None or entry[3] == 0:
            return None

        tile_off = int(self.header["tile_data_offset"]) + entry[1]
        tile_len = entry[2]
        if tile_len <= 0 or tile_len > 16 * 1024 * 1024:
            return None
        with self.path.open("rb") as fh:
            fh.seek(tile_off)
            payload = fh.read(tile_len)
        if not payload:
            return None
        is_gzip = int(self.header["tile_compression"]) == 2 or (len(payload) >= 2 and payload[:2] == b"\x1f\x8b")
        return payload, str(self.header["content_type"]), is_gzip


def write_pmtiles_v3(
    out_path: str | Path,
    tiles: dict[tuple[int, int, int], bytes],
    *,
    metadata: dict[str, Any] | None = None,
    tile_type: int = 1,
    tile_compression: int = 2,
    bounds: tuple[float, float, float, float] = (-180.0, -85.0511, 180.0, 85.0511),
    center: tuple[float, float, int] | None = None,
) -> Path:
    """Write a spec-compliant PMTiles v3 archive atomically (ideal for export & tests)."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    meta_bytes = gzip.compress(json.dumps(metadata or {}, ensure_ascii=False).encode("utf-8"), compresslevel=6)

    indexed: list[tuple[int, int, bytes]] = []
    min_z = 26
    max_z = 0
    for (z, x, y), data in tiles.items():
        min_z = min(min_z, int(z))
        max_z = max(max_z, int(z))
        indexed.append((zxy_to_tile_id(int(z), int(x), int(y)), int(z), bytes(data)))
    if not indexed:
        min_z, max_z = 0, 0
    indexed.sort(key=lambda item: item[0])

    tile_blob = bytearray()
    entries: list[tuple[int, int, int, int]] = []
    for tid, _z, data in indexed:
        off = len(tile_blob)
        tile_blob.extend(data)
        entries.append((tid, off, len(data), 1))

    root_dir = serialize_pmtiles_directory(entries, compress=True)
    root_dir_offset = PMTILES_V3_HEADER_SIZE
    metadata_offset = root_dir_offset + len(root_dir)
    leaf_dirs_offset = metadata_offset + len(meta_bytes)
    tile_data_offset = leaf_dirs_offset

    min_lon, min_lat, max_lon, max_lat = bounds
    if center is None:
        c_lon = (min_lon + max_lon) * 0.5
        c_lat = (min_lat + max_lat) * 0.5
        c_z = min_z
    else:
        c_lon, c_lat, c_z = center

    header_bytes = PMTILES_V3_STRUCT.pack(
        PMTILES_MAGIC,
        3,
        root_dir_offset,
        len(root_dir),
        metadata_offset,
        len(meta_bytes),
        leaf_dirs_offset,
        0,
        tile_data_offset,
        len(tile_blob),
        len(entries),
        len(entries),
        len(entries),
        1,  # clustered
        2,  # internal_compression: gzip
        int(tile_compression),
        int(tile_type),
        int(min_z),
        int(max_z),
        int(round(min_lon * 1e7)),
        int(round(min_lat * 1e7)),
        int(round(max_lon * 1e7)),
        int(round(max_lat * 1e7)),
        int(c_z),
        int(round(c_lon * 1e7)),
        int(round(c_lat * 1e7)),
    )
    tmp = target.with_suffix(target.suffix + ".part")
    with tmp.open("wb") as fh:
        fh.write(header_bytes)
        fh.write(root_dir)
        fh.write(meta_bytes)
        fh.write(tile_blob)
    os.replace(tmp, target)
    return target


def parse_byte_range(range_header: str, file_size: int) -> tuple[int, int]:
    """Parse an RFC 7233 single byte range ``bytes=start-end`` into inclusive ``(start, end)``."""
    if file_size <= 0:
        raise ValueError("Empty file cannot satisfy Range request")
    raw = str(range_header or "").strip()
    if not raw.lower().startswith("bytes="):
        raise ValueError("Unsupported Range unit (only 'bytes=' is supported)")
    spec = raw[6:].split(",", 1)[0].strip()
    if "-" not in spec:
        raise ValueError("Malformed Range header")
    start_s, end_s = spec.split("-", 1)
    start_s = start_s.strip()
    end_s = end_s.strip()
    if not start_s and not end_s:
        raise ValueError("Empty byte range")
    if not start_s:
        # Suffix-byte-range-spec: bytes=-N
        suffix_len = int(end_s)
        if suffix_len <= 0:
            raise ValueError("Invalid suffix length")
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else (file_size - 1)
        if start < 0 or start >= file_size:
            raise ValueError("Range start out of bounds")
        if end < start:
            raise ValueError("Range end precedes start")
        end = min(end, file_size - 1)
    if end - start + 1 > MAX_RANGE_CHUNK_BYTES:
        end = start + MAX_RANGE_CHUNK_BYTES - 1
    return start, end


def read_file_byte_range(file_path: str | Path, start: int, end: int) -> bytes:
    """Read inclusive byte slice ``[start, end]`` without loading the file into RAM."""
    count = end - start + 1
    if count <= 0:
        return b""
    with Path(file_path).open("rb") as fh:
        fh.seek(start)
        return fh.read(count)


# ---------------------------------------------------------------------------
# Pure-Python MBTiles Reader & Validation
# ---------------------------------------------------------------------------

SQLITE_MAGIC = b"SQLite format 3\x00"


def _sniff_tile_mime(payload: bytes, declared_format: str = "") -> tuple[str, bool]:
    is_gzip = len(payload) >= 2 and payload[:2] == b"\x1f\x8b"
    if len(payload) >= 8 and payload[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", False
    if len(payload) >= 3 and payload[:3] == b"\xff\xd8\xff":
        return "image/jpeg", False
    if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "image/webp", False
    fmt = str(declared_format or "").strip().lower()
    if fmt == "png":
        return "image/png", False
    if fmt in ("jpg", "jpeg"):
        return "image/jpeg", False
    if fmt == "webp":
        return "image/webp", False
    return "application/x-protobuf", is_gzip


def inspect_mbtiles(file_path: str | Path) -> dict[str, Any]:
    """Validate SQLite MBTiles schema and extract metadata without loading tiles into RAM."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"MBTiles 文件不存在：{path}")
    file_size = path.stat().st_size
    if file_size < 100:
        raise ValueError("无效的 MBTiles 文件：文件过小。")
    with path.open("rb") as fh:
        magic = fh.read(16)
    if magic != SQLITE_MAGIC:
        raise ValueError("无效的 MBTiles 文件：不是合法的 SQLite 3 数据库。")

    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    try:
        tables = {
            row[0].lower()
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
        }
        if "tiles" not in tables:
            raise ValueError("无效的 MBTiles 文件：缺少标准 tiles 数据表（拒绝挂载非地图数据库）。")

        meta: dict[str, str] = {}
        if "metadata" in tables:
            for k, v in conn.execute("SELECT name, value FROM metadata").fetchall():
                if k is not None and v is not None:
                    meta[str(k)] = str(v)

        zoom_row = conn.execute("SELECT MIN(zoom_level), MAX(zoom_level), COUNT(*) FROM tiles").fetchone()
        db_min_z = int(zoom_row[0]) if zoom_row and zoom_row[0] is not None else 0
        db_max_z = int(zoom_row[1]) if zoom_row and zoom_row[1] is not None else 0
        tile_count = int(zoom_row[2]) if zoom_row and zoom_row[2] is not None else 0

        min_z = int(meta["minzoom"]) if meta.get("minzoom", "").isdigit() else db_min_z
        max_z = int(meta["maxzoom"]) if meta.get("maxzoom", "").isdigit() else db_max_z

        bounds = [-180.0, -85.0511, 180.0, 85.0511]
        if meta.get("bounds"):
            try:
                parts = [float(p.strip()) for p in meta["bounds"].split(",")]
                if len(parts) == 4:
                    bounds = [round(v, 6) for v in parts]
            except ValueError:
                pass

        center: list[float] | None = None
        if meta.get("center"):
            try:
                parts = [float(p.strip()) for p in meta["center"].split(",")]
                if len(parts) >= 2:
                    center = [round(parts[0], 6), round(parts[1], 6), int(parts[2]) if len(parts) >= 3 else min_z]
            except ValueError:
                pass
        if center is None:
            center = [round((bounds[0] + bounds[2]) * 0.5, 6), round((bounds[1] + bounds[3]) * 0.5, 6), min_z]

        fmt = str(meta.get("format") or "pbf").strip().lower()
        is_vector = fmt in ("pbf", "mvt", "application/x-protobuf", "")
        dem_tile_count = 0
        dem_min_zoom = dem_max_zoom = 0
        if "dem_tiles" in tables:
            drow = conn.execute("SELECT COUNT(*), MAX(zoom_level), MIN(zoom_level) FROM dem_tiles").fetchone()
            if drow:
                dem_tile_count = int(drow[0] or 0)
                dem_max_zoom = int(drow[1] or 0)
                dem_min_zoom = int(drow[2] or 0)
        cached_route_count = 0
        if "cached_routes" in tables:
            rrow = conn.execute("SELECT COUNT(*) FROM cached_routes").fetchone()
            if rrow:
                cached_route_count = int(rrow[0] or 0)
        return {
            "file_size": file_size,
            "name": meta.get("name") or path.stem,
            "description": meta.get("description") or "",
            "attribution": meta.get("attribution") or "Local Offline Map Archive",
            "format": fmt or "pbf",
            "is_vector": is_vector,
            "min_zoom": min_z,
            "max_zoom": max_z,
            "bounds": bounds,
            "center": center,
            "tile_count": tile_count,
            "tier": meta.get("mc_tier") or "",
            "city_name": meta.get("mc_city") or "",
            "has_3d_buildings": is_vector and (max_z >= 13 or meta.get("mc_tier") == "city_3d"),
            "has_dem": dem_tile_count > 0,
            "dem_tile_count": dem_tile_count,
            "dem_max_zoom": dem_max_zoom,
            "dem_min_zoom": dem_min_zoom,
            "cached_route_count": cached_route_count,
        }
    finally:
        conn.close()


class MBTilesReader:
    """Lightweight read-only MBTiles tile reader (TMS Y-flip + optional bundled DEM & cached OSRM routes)."""

    def __init__(self, file_path: str | Path) -> None:
        self.path = Path(file_path)
        self.info = inspect_mbtiles(self.path)

    def get_tile(self, z: int, x: int, y: int) -> tuple[bytes, str, bool] | None:
        if z < 0 or z > 24:
            return None
        tms_y = (1 << z) - 1 - y
        if tms_y < 0 or x < 0:
            return None
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=? LIMIT 1",
                (int(z), int(x), int(tms_y)),
            ).fetchone()
            if not row or not row[0]:
                return None
            payload = bytes(row[0])
            ctype, is_gzip = _sniff_tile_mime(payload, self.info.get("format", "pbf"))
            return payload, ctype, is_gzip
        finally:
            conn.close()

    def get_dem_tile(self, z: int, x: int, y: int) -> tuple[bytes, str] | None:
        """Read a bundled low-res Terrarium DEM PNG tile (z0..z10) from ``dem_tiles``."""
        if not self.info.get("has_dem") or z < 0 or z > OFFLINE_DEM_MAX_ZOOM:
            return None
        tms_y = (1 << z) - 1 - y
        if tms_y < 0 or x < 0:
            return None
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT tile_data FROM dem_tiles WHERE zoom_level=? AND tile_column=? AND tile_row=? LIMIT 1",
                (int(z), int(x), int(tms_y)),
            ).fetchone()
            if not row or not row[0]:
                return None
            return bytes(row[0]), "image/png"
        except sqlite3.OperationalError:
            return None
        finally:
            conn.close()

    def get_cached_route(self, cache_key: str) -> dict[str, Any] | None:
        """Lookup a bundled offline OSRM/OSM route by ``cache_key`` from ``cached_routes``."""
        if not self.info.get("cached_route_count"):
            return None
        key = str(cache_key or "").strip()
        if not key:
            return None
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT mode, waypoints_json, distance_km, duration_min, source FROM cached_routes WHERE cache_key=? LIMIT 1",
                (key,),
            ).fetchone()
            if not row:
                return None
            wps = json.loads(row[1]) if row[1] else []
            if not isinstance(wps, list) or len(wps) < 2:
                return None
            return {
                "cache_key": key,
                "mode": str(row[0] or "walk"),
                "waypoints": wps,
                "distance_km": float(row[2] or 0.0),
                "duration_min": float(row[3] or 0.0),
                "source": str(row[4] or "offline_pack_route"),
            }
        except Exception:
            return None
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Web Mercator Tile Math & City BBox Planning
# ---------------------------------------------------------------------------

def lonlat_to_tile(lng: float, lat: float, z: int) -> tuple[int, int]:
    """Convert WGS-84 (lng, lat) to slippy-map XYZ tile coordinates at zoom ``z``."""
    lat_c = max(-85.05112878, min(85.05112878, float(lat)))
    lng_c = max(-180.0, min(180.0, float(lng)))
    n = 1 << z
    x = int((lng_c + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat_c)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def city_bbox_from_center(lat: float, lng: float, radius_km: float = 22.0) -> list[float]:
    """Return ``[west, south, east, north]`` bounding box around ``(lat, lng)``."""
    d_lat = radius_km / 111.32
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    d_lng = radius_km / (111.32 * cos_lat)
    return [
        round(max(-179.9, lng - d_lng), 5),
        round(max(-84.5, lat - d_lat), 5),
        round(min(179.9, lng + d_lng), 5),
        round(min(84.5, lat + d_lat), 5),
    ]


def _archive_attribution(template: str) -> str:
    host = urlparse(template).hostname or ""
    if host.endswith(".protomaps.com"):
        return "© Protomaps © OpenStreetMap contributors"
    if host == AWS_TERRARIUM_DEM_HOST:
        return "Elevation © Mapzen / AWS Open Data"
    if host in ("127.0.0.1", "localhost", "::1"):
        return "Local map data"
    return "© OpenStreetMap contributors (ODbL)"


async def _stage_io(worker, *args, finish_on_cancel=False):
    """Drain the file operation before anyone closes SQLite or moves its files."""
    task = asyncio.create_task(asyncio.to_thread(worker, *args))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled and not finish_on_cancel:
        raise asyncio.CancelledError
    return result


def enumerate_bbox_tiles(
    bbox: list[float],
    min_zoom: int,
    max_zoom: int,
    *,
    core_bbox: list[float] | None = None,
    core_start_zoom: int = 13,
    max_tiles_cap: int = MAX_BASE_TILES,
    allow_partial: bool = False,
) -> list[tuple[int, int, int]]:
    """Plan a whole region, permitting partial coverage only for optional layers."""
    west, south, east, north = bbox
    if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
        raise ValueError("请检查离线区域的经纬度和范围顺序。")
    if not 0 <= min_zoom <= max_zoom <= 15:
        raise ValueError("离线包缩放范围须介于 0 到 15 之间，最小值不得大于最大值。")
    coords: list[tuple[int, int, int]] = []
    for z in range(max(0, int(min_zoom)), max(0, int(max_zoom)) + 1):
        w, s, e, n = (core_bbox if (core_bbox is not None and z >= core_start_zoom) else (west, south, east, north))
        x0, y0 = lonlat_to_tile(w, n, z)
        x1, y1 = lonlat_to_tile(e, s, z)
        count = (abs(x1 - x0) + 1) * (abs(y1 - y0) + 1)
        if not allow_partial and len(coords) + count > max_tiles_cap:
            raise ValueError(f"所选区域超过 {max_tiles_cap} 张图块，请缩小范围或降低最高缩放级别。")
        for x in range(min(x0, x1), max(x0, x1) + 1):
            for y in range(min(y0, y1), max(y0, y1) + 1):
                coords.append((z, x, y))
                if allow_partial and len(coords) >= max_tiles_cap:
                    return coords
    return coords


# ---------------------------------------------------------------------------
# Tier 0 Natural Earth Museum Globe & Offline Multi-Tier MapLibre Style
# ---------------------------------------------------------------------------

OFFLINE_THEME_PALETTES: dict[str, dict[str, Any]] = {
    "muji_paper": {
        "ocean": "#bdd3df",
        "ocean_shelf": "#d4e3eb",
        "sky": "#254976",
        "horizon": "#a6cae3",
        "fog": "#dce8ef",
        "space": "#0a1324",
        "land_tones": ["#ede6d6", "#e6decb", "#f1ebdd", "#e2dac6", "#ece4d3", "#e7e0ce", "#f3ede1"],
        "border": "#a9987d",
        "coast": "#8a785f",
        "graticule": "rgba(110, 96, 74, 0.22)",
        "graticule_major": "rgba(154, 111, 69, 0.42)",
        "label_country": "#4e4437",
        "label_ocean": "#496c82",
        "label_city": "#2f2a23",
        "label_halo": "rgba(247, 243, 234, 0.88)",
        "city_dot": "#9a6f45",
        "park": "#d8e4cf",
        "water": "#9fc0d4",
        "road_minor": "#f9f6ef",
        "road_major": "#e6d2b1",
        "road_motorway": "#d7a96c",
        "road_casing": "#cbbba0",
        "building_base": "#e7decb",
        "building_mid": "#d9cbb1",
        "building_tall": "#c7b08e",
        "is_dark": False,
    },
    "courtyard_sage": {
        "ocean": "#b9d3cf",
        "ocean_shelf": "#cfe3df",
        "sky": "#1c4a55",
        "horizon": "#8fc5bd",
        "fog": "#d8eae3",
        "space": "#081415",
        "land_tones": ["#e4ece1", "#dae5d6", "#ecf2e9", "#d4e0d0", "#e1eae0", "#dbe6d8", "#eef3ec"],
        "border": "#88a18e",
        "coast": "#62806b",
        "graticule": "rgba(74, 110, 88, 0.20)",
        "graticule_major": "rgba(74, 124, 80, 0.42)",
        "label_country": "#2d4534",
        "label_ocean": "#3a6864",
        "label_city": "#213628",
        "label_halo": "rgba(240, 247, 241, 0.88)",
        "city_dot": "#4a7c50",
        "park": "#c7ddc0",
        "water": "#9dc2be",
        "road_minor": "#f5faf3",
        "road_major": "#d5e2ce",
        "road_motorway": "#9cb995",
        "road_casing": "#b5cab0",
        "building_base": "#dfeae0",
        "building_mid": "#cadbc9",
        "building_tall": "#b0cab0",
        "is_dark": False,
    },
    "dusk_amber": {
        "ocean": "#9db0c4",
        "ocean_shelf": "#b7c6d4",
        "sky": "#2f264c",
        "horizon": "#df9e6b",
        "fog": "#eed2b9",
        "space": "#0d0918",
        "land_tones": ["#efe1cf", "#e7d5be", "#f4eadb", "#e1ccb2", "#ecddc9", "#e5d3bc", "#f6eee2"],
        "border": "#b58d6c",
        "coast": "#936846",
        "graticule": "rgba(148, 98, 60, 0.22)",
        "graticule_major": "rgba(181, 103, 56, 0.45)",
        "label_country": "#4f3422",
        "label_ocean": "#3f5369",
        "label_city": "#352116",
        "label_halo": "rgba(248, 239, 228, 0.88)",
        "city_dot": "#b56738",
        "park": "#d8dec0",
        "water": "#8ea7bf",
        "road_minor": "#faf3ea",
        "road_major": "#e8caa9",
        "road_motorway": "#d89564",
        "road_casing": "#cca98a",
        "building_base": "#eddcc9",
        "building_mid": "#dfc4a8",
        "building_tall": "#cda37e",
        "is_dark": False,
    },
    "classical_copper": {
        "ocean": "#aec2c9",
        "ocean_shelf": "#c7d6db",
        "sky": "#203860",
        "horizon": "#c9b38f",
        "fog": "#e9dfcc",
        "space": "#080d18",
        "land_tones": ["#efe5d2", "#e5d7be", "#f4ecdc", "#dfd0b4", "#ece0ca", "#e4d6bc", "#f5efe1"],
        "border": "#9b7a4e",
        "coast": "#7b582c",
        "graticule": "rgba(128, 94, 49, 0.24)",
        "graticule_major": "rgba(141, 99, 52, 0.48)",
        "label_country": "#44321c",
        "label_ocean": "#3c5966",
        "label_city": "#2d1f11",
        "label_halo": "rgba(246, 239, 224, 0.90)",
        "city_dot": "#8d6334",
        "park": "#d6dec2",
        "water": "#99b3bd",
        "road_minor": "#f8f2e5",
        "road_major": "#e0cda8",
        "road_motorway": "#c69658",
        "road_casing": "#bda57e",
        "building_base": "#ebe0cc",
        "building_mid": "#dac8aa",
        "building_tall": "#c2a87e",
        "is_dark": False,
    },
    "starlight_blueprint": {
        "ocean": "#0a162b",
        "ocean_shelf": "#132747",
        "sky": "#0e2242",
        "horizon": "#3b6ba3",
        "fog": "#172b47",
        "space": "#030710",
        "land_tones": ["#152642", "#1a2f50", "#13223b", "#1e3559", "#172b49", "#1c3254", "#14243e"],
        "border": "#3c608f",
        "coast": "#699cd1",
        "graticule": "rgba(122, 168, 222, 0.16)",
        "graticule_major": "rgba(217, 170, 99, 0.36)",
        "label_country": "#b8d0ee",
        "label_ocean": "#6c93bf",
        "label_city": "#f0d49b",
        "label_halo": "rgba(8, 17, 34, 0.88)",
        "city_dot": "#d9aa63",
        "park": "#183344",
        "water": "#0c1b33",
        "road_minor": "#21385c",
        "road_major": "#2f4e7d",
        "road_motorway": "#d9aa63",
        "road_casing": "#101e36",
        "building_base": "#1e3150",
        "building_mid": "#2b456e",
        "building_tall": "#3f6294",
        "is_dark": True,
    },
}

_GRATICULE_CACHE: dict[str, Any] | None = None


def build_graticule_geojson() -> dict[str, Any]:
    """Build delicate 15°/30° graticules plus Equator, Tropics & Polar Circles."""
    global _GRATICULE_CACHE
    if _GRATICULE_CACHE is not None:
        return _GRATICULE_CACHE
    features: list[dict[str, Any]] = []
    # Parallels every 15 deg
    for lat in range(-75, 90, 15):
        coords = [[lng, lat] for lng in range(-180, 181, 6)]
        features.append({
            "type": "Feature",
            "properties": {"kind": "major" if lat == 0 else "minor"},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    # Tropics & Polar Circles
    for lat in (-66.56, -23.44, 23.44, 66.56):
        coords = [[lng, lat] for lng in range(-180, 181, 6)]
        features.append({
            "type": "Feature",
            "properties": {"kind": "major"},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    # Meridians every 15 deg
    for lng in range(-180, 180, 15):
        coords = [[lng, lat] for lat in range(-84, 85, 6)]
        features.append({
            "type": "Feature",
            "properties": {"kind": "major" if lng in (0, 180, -180) else "minor"},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    _GRATICULE_CACHE = {"type": "FeatureCollection", "features": features}
    return _GRATICULE_CACHE


def _build_zh_label_expr() -> list[Any]:
    return [
        "coalesce",
        ["get", "name:zh-Hans"],
        ["get", "name:zh"],
        ["get", "name_zh"],
        ["get", "name:latin"],
        ["get", "name"],
        "",
    ]


# ---------------------------------------------------------------------------
# Offline Pack Manager (Downloads, Mounts, Settings, Tile Serving, Style)
# ---------------------------------------------------------------------------

class OfflinePackManager:
    """Manages Tier 0 Natural Earth globe + Tier 1/2/3 local MBTiles & PMTiles packs."""

    SETTINGS_DIR_KEY = "offline_packs_dir"
    SETTINGS_FALLBACK_KEY = "offline_auto_fallback"
    SETTINGS_MOUNTED_KEY = "offline_mounted_packs"
    SETTINGS_HD_META_KEY = "offline_hd_geo_meta_v1"

    def __init__(
        self,
        *,
        plugin_root: str | Path,
        data_dir: str | Path,
        storage: Any,
        config: dict[str, Any],
        allow_localhost_download: bool = False,
    ) -> None:
        self.plugin_root = Path(plugin_root).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.storage = storage
        self.config = config
        self.allow_localhost_download = bool(allow_localhost_download)

        self.default_storage_dir = (self.data_dir / "offline_packs").resolve()
        self._natural_earth_path = self.plugin_root / "data" / "natural_earth_110m.json"
        self._legacy_offline_geo_path = self.plugin_root / "assets" / "offline_world_geo.json"
        self._natural_earth_cache: dict[str, Any] | None = None
        self._natural_earth_response_cache: dict[tuple[bool, str], dict[str, Any]] = {}
        self._hd_layers: dict[str, tuple[list[Any], int]] = {}
        self._hd_lock = threading.RLock()
        self._load_hd_meta_cache()

        self._pmtiles_readers: dict[str, PMTilesReader] = {}
        self._mbtiles_readers: dict[str, MBTilesReader] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._transfer_slots = asyncio.Semaphore(MAX_DOWNLOAD_CONCURRENCY)
        self._last_world_cities: list[dict[str, Any]] = []

        # Load persisted settings
        saved_dir = self._load_setting(self.SETTINGS_DIR_KEY)
        cfg_dir = str(saved_dir or config.get("offline_packs_dir") or "").strip()
        self.storage_dir: Path = self._resolve_storage_dir(cfg_dir)

        saved_fb = self._load_setting(self.SETTINGS_FALLBACK_KEY)
        if saved_fb is None:
            saved_fb = config.get("offline_auto_fallback", True)
        self.offline_auto_fallback: bool = bool(saved_fb)

        self._catalog_lock = threading.RLock()
        self._inspections = {}
        self._snapshot: tuple[dict[str, Any], ...] | None = None
        self._directory_stamp = None
        self._inflight: dict[tuple[Any, ...], Future] = {}
        self._read_slots = threading.BoundedSemaphore(4)
        self._owned = self._load_setting("offline_owned_v1") or {}
        self._partials = self._load_setting("offline_partial_v1") or {}
        self._hidden = set(self._load_setting("offline_hidden_v1") or ())
        self._mounted: dict[str, dict[str, Any]] = {}
        self._load_mounted_registry()

    def _load_setting(self, key: str) -> Any:
        getter = getattr(self.storage, "get_setting", None) or getattr(self.storage, "load_setting", None)
        if getter:
            try:
                return getter(key)
            except Exception:
                return None
        return None

    def _save_setting(self, key: str, value: Any) -> None:
        if self.storage is not None and hasattr(self.storage, "save_setting"):
            try:
                self.storage.save_setting(key, value)
            except Exception as exc:
                raise RuntimeError("离线地图登记失败，原文件已保留。") from exc

    def _resolve_storage_dir(self, raw_dir: str) -> Path:
        if raw_dir:
            p = Path(os.path.expanduser(raw_dir)).resolve()
            try:
                p.mkdir(parents=True, exist_ok=True)
                return p
            except OSError as exc:
                diagnostics.logger.warning("Custom offline_packs_dir '%s' unavailable (%s); using default.", raw_dir, type(exc).__name__)
        self.default_storage_dir.mkdir(parents=True, exist_ok=True)
        return self.default_storage_dir

    def _load_mounted_registry(self) -> None:
        raw = self._load_setting(self.SETTINGS_MOUNTED_KEY)
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict) and entry.get("pack_id") and entry.get("file_path"):
                    self._mounted[str(entry["pack_id"])] = dict(entry)

    def _load_hd_meta_cache(self) -> None:
        """Restore persisted lightweight ``(mtime, size)`` HD GeoJSON metadata index so cold boot skips ``json.load``."""
        raw = self._load_setting(self.SETTINGS_HD_META_KEY)
        if not isinstance(raw, dict):
            return
        for key, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            marker = entry.get("marker")
            count = entry.get("feature_count")
            if isinstance(marker, list) and len(marker) >= 5 and isinstance(count, int) and count >= 0:
                self._hd_layers[str(key)] = (marker, count)

    def _persist_hd_meta_cache(self) -> None:
        """Persist lightweight HD GeoJSON ``(path, dev, ino, size, mtime_ns) -> feature_count`` index."""
        payload: dict[str, Any] = {}
        for key, (marker, count) in self._hd_layers.items():
            if isinstance(marker, list) and len(marker) >= 5:
                payload[str(key)] = {
                    "marker": marker,
                    "size": int(marker[3]),
                    "mtime_ns": int(marker[4]),
                    "feature_count": int(count),
                }
        try:
            self._save_setting(self.SETTINGS_HD_META_KEY, payload)
        except Exception as exc:
            diagnostics.logger.debug("Persisting HD GeoJSON metadata cache skipped: %s", type(exc).__name__)

    def prewarm_hd_geo_cache(self) -> dict[str, Any]:
        """Prewarm Natural Earth base & HD 1:10m lightweight metadata index off the event loop."""
        info = self.get_hd_geo_pack_info()
        self.get_natural_earth(prefer_hd=False)
        return info

    # ---------------------------------------------------- Tier 0 Natural Earth & HD 1:10m Pack
    def get_hd_geo_pack_info(self) -> dict[str, Any]:
        """Inspect installed ``pack_offline_geo_hd_v1`` (Natural Earth 1:10m vectors) cleanly."""
        pack_id = "pack_offline_geo_hd_v1"
        geo_dir = self.data_dir / "packs" / pack_id / "geo"
        if not geo_dir.is_dir():
            return {"installed": False, "pack_id": pack_id, "scale": "1:110m", "layers": {}}
        index_path = geo_dir / "layers_index.json"
        raw_layers: dict[str, Any] = {}
        if index_path.is_file():
            try:
                parsed = json.loads(index_path.read_text(encoding="utf-8"))
                if isinstance(parsed.get("layers"), dict):
                    raw_layers = parsed["layers"]
            except Exception:
                raw_layers = {}
        default_map = {
            "countries": "geo/ne_10m_admin_0_countries.geojson",
            "coastline": "geo/ne_10m_coastline.geojson",
            "boundaries": "geo/ne_10m_admin_0_boundary_lines_land.geojson",
            "rivers": "geo/ne_10m_rivers_lake_centerlines.geojson",
            "lakes": "geo/ne_10m_lakes.geojson",
        }
        layers: dict[str, dict[str, Any]] = {}
        dirty = False
        with self._hd_lock:
            for key, fallback_rel in default_map.items():
                meta = raw_layers.get(key) if isinstance(raw_layers.get(key), dict) else {}
                rel = str(meta.get("path") or fallback_rel).replace("\\", "/")
                try:
                    fpath = (geo_dir.parent / rel).resolve()
                    if not fpath.is_relative_to(geo_dir.resolve()) or not fpath.is_file():
                        continue
                    if fpath.suffix.lower() != ".geojson":
                        continue
                    identity = self._file_identity(fpath)
                    marker = [str(fpath), *identity]
                    cached = self._hd_layers.get(key)
                    # Match exact file identity OR portable (path, size, mtime_ns) across restarts/volumes
                    cache_hit = bool(
                        cached
                        and (
                            cached[0] == marker
                            or (
                                len(cached[0]) >= 5
                                and cached[0][0] == marker[0]
                                and cached[0][3] == marker[3]
                                and cached[0][4] == marker[4]
                            )
                        )
                    )
                    if cache_hit and cached is not None:
                        count = cached[1]
                    else:
                        with fpath.open(encoding="utf8") as stream:
                            data = json.load(stream)
                        features = data.get("features") if isinstance(data, dict) else None
                        count = len(features) if (isinstance(features, list)
                            and data.get("type") == "FeatureCollection" and all(
                                isinstance(feature, dict) and feature.get("type") == "Feature"
                                and isinstance(feature.get("geometry"), dict)
                                and feature["geometry"].get("coordinates") for feature in features
                            )) else 0
                        del data, features
                        self._hd_layers[key] = (marker, count)
                        dirty = True
                    if not count:
                        continue
                    version = hashlib.blake2s(repr(marker).encode(), digest_size=10).hexdigest()
                    rel = fpath.relative_to(geo_dir.parent.resolve()).as_posix()
                    layers[key] = {
                        "path": rel,
                        "url": f"./api/packs/{pack_id}/files/{rel}?v={version}",
                        "content_version": version,
                        "scale": str(meta.get("scale") or "1:10m"),
                        "bytes": identity[2],
                        "feature_count": count,
                    }
                except (OSError, ValueError, RecursionError):
                    continue
            if dirty:
                self._persist_hd_meta_cache()
        return {
            "installed": bool(layers),
            "pack_id": pack_id,
            "content_version": hashlib.blake2s(repr(layers).encode(), digest_size=10).hexdigest() if layers else "",
            "scale": "1:10m" if layers else "1:110m",
            "layers": layers,
        }

    def get_natural_earth(self, *, prefer_hd: bool = False) -> dict[str, Any]:
        """Return Tier 0 Natural Earth vector bundle, wired with installed 1:10m HD pack layers."""
        if self._natural_earth_cache is None:
            if self._natural_earth_path.is_file():
                self._natural_earth_cache = _load_bundled_json_cached(self._natural_earth_path)
            elif self._legacy_offline_geo_path.is_file():
                self._natural_earth_cache = _load_bundled_json_cached(self._legacy_offline_geo_path)
            else:
                self._natural_earth_cache = {"type": "FeatureCollection", "features": [], "cities": []}

        base = self._natural_earth_cache
        hd_info = self.get_hd_geo_pack_info()
        hd_ver = str(hd_info.get("content_version") or "")
        resp_key = (bool(prefer_hd), hd_ver)
        cached_resp = self._natural_earth_response_cache.get(resp_key)
        if cached_resp is not None:
            return cached_resp

        if not hd_info["installed"]:
            out = {**base, "hd_pack": hd_info}
            self._natural_earth_response_cache[resp_key] = out
            return out

        if prefer_hd:
            countries_meta = hd_info["layers"].get("countries") or hd_info["layers"].get("coastline")
            if countries_meta:
                hd_path = self.data_dir / "packs" / hd_info["pack_id"] / countries_meta["path"]
                try:
                    hd_fc = json.loads(hd_path.read_text(encoding="utf-8"))
                    if isinstance(hd_fc, dict) and isinstance(hd_fc.get("features"), list):
                        out = {
                            **base,
                            "type": "FeatureCollection",
                            "features": hd_fc["features"],
                            "metadata": {
                                **(base.get("metadata") if isinstance(base.get("metadata"), dict) else {}),
                                "source": "Natural Earth 1:10m HD Expansion Pack",
                                "scale": "1:10m",
                            },
                            "hd_pack": hd_info,
                        }
                        self._natural_earth_response_cache[resp_key] = out
                        return out
                except Exception as exc:
                    diagnostics.logger.warning("Failed to load HD Natural Earth layer %s: %s", hd_path, type(exc).__name__)

        out = {**base, "hd_pack": hd_info}
        self._natural_earth_response_cache[resp_key] = out
        return out

    def get_natural_earth_info(self) -> dict[str, Any]:
        exists = self._natural_earth_path.is_file()
        size_bytes = self._natural_earth_path.stat().st_size if exists else 0
        data = self.get_natural_earth()
        meta = data.get("metadata") if isinstance(data, dict) else {}
        hd_info = data.get("hd_pack") if isinstance(data.get("hd_pack"), dict) else self.get_hd_geo_pack_info()
        return {
            "available": exists or bool(hd_info.get("installed")),
            "path": "data/natural_earth_110m.json",
            "size_bytes": size_bytes,
            "license": "Public Domain (CC0)",
            "source": "Natural Earth 1:10m HD + 110m" if hd_info.get("installed") else (meta or {}).get("source", "Natural Earth 110m"),
            "country_count": len(data.get("features") or []),
            "city_count": len(data.get("cities") or []),
            "ocean_count": len((data.get("oceans") or {}).get("features") or []),
            "hd_pack_installed": bool(hd_info.get("installed")),
            "hd_pack": hd_info,
        }

    # ----------------------------------------------------- Pack Inspection
    @staticmethod
    def _pack_id_for_path(file_path: Path, prefix: str = "pack") -> str:
        stamp = (str(file_path.resolve()), OfflinePackManager._file_identity(file_path))
        digest = hashlib.blake2b(repr(stamp).encode(), digest_size=8).hexdigest()
        slug = re.sub(r"[^a-z0-9_-]+", "_", file_path.stem.lower()).strip("_")[:28] or "map"
        return f"{prefix}_{slug}_{digest}"

    @staticmethod
    def _file_identity(path: Path) -> list[int]:
        info = path.stat()
        stamp = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
        if path.suffix.lower() == ".mbtiles":
            # The main file may stay unchanged across committed WAL transactions.
            try:
                wal = path.with_name(path.name + "-wal").stat()
            except FileNotFoundError:
                pass
            else:
                if wal.st_size:
                    stamp.extend((wal.st_dev, wal.st_ino, wal.st_size, wal.st_mtime_ns))
        return stamp

    def _owns(self, path: Path) -> bool:
        return (path.parent == self.storage_dir and path.resolve() == path
                and not path.is_symlink() and self._owned.get(str(path)) == self._file_identity(path))

    def _invalidate_catalog(self) -> None:
        self._snapshot = None
        self._inspections.clear()
        self._mbtiles_readers.clear()
        self._pmtiles_readers.clear()

    def _inspect_pack_file(self, file_path, *, pack_id, managed, display_name=None):
        identity = self._file_identity(file_path)
        key = (str(file_path), identity, managed, display_name)
        cached = self._inspections.get(pack_id)
        if cached and cached[0] == key:
            return copy.deepcopy(cached[1])
        info, reader = self._inspect_uncached(file_path, pack_id=pack_id, managed=managed, display_name=display_name)
        info["content_version"] = hashlib.blake2s(repr(key[:2]).encode(), digest_size=10).hexdigest()
        info["can_copy_without_routes"] = info["kind"] == "mbtiles" and int(info.get("cached_route_count") or 0) > 0
        if info["kind"] == "pmtiles":
            self._pmtiles_readers[pack_id] = reader
            self._mbtiles_readers.pop(pack_id, None)
        else:
            self._mbtiles_readers[pack_id] = reader
            self._pmtiles_readers.pop(pack_id, None)
        self._inspections[pack_id] = (key, copy.deepcopy(info))
        return info

    def _inspect_uncached(
        self,
        file_path: Path,
        *,
        pack_id: str,
        managed: bool,
        display_name: str | None = None,
    ) -> tuple[dict[str, Any], PMTilesReader | MBTilesReader]:
        ext = file_path.suffix.lower()
        if ext == ".pmtiles":
            reader = PMTilesReader(file_path)
            meta = reader.read_metadata()
            hdr = reader.header
            usable = int(hdr["addressed_tiles_count"] or 0) > 0
            return (
                {
                    "pack_id": pack_id,
                    "name": display_name or str(meta.get("name") or file_path.stem),
                    "kind": "pmtiles",
                    "format": hdr["format"],
                    "is_vector": hdr["is_vector"],
                    "managed": managed,
                    "external": not managed,
                    "file_path": str(file_path.resolve()),
                    "file_name": file_path.name,
                    "size_bytes": hdr["file_size"],
                    "min_zoom": hdr["min_zoom"],
                    "max_zoom": hdr["max_zoom"],
                    "bounds": hdr["bounds"],
                    "center": hdr["center"],
                    "tile_count": hdr["addressed_tiles_count"],
                    "has_3d_buildings": hdr["is_vector"] and hdr["max_zoom"] >= 13,
                    "has_dem": False,
                    "dem_tile_count": 0,
                    "dem_max_zoom": 0,
                    "dem_min_zoom": 0,
                    "cached_route_count": 0,
                    "attribution": str(meta.get("attribution") or "© Protomaps © OpenStreetMap contributors"),
                    "tier": "local_mount" if not managed else "managed_pmtiles",
                    "status": "ready",
                    "usable": usable,
                    "unavailable_reason": "" if usable else "empty_archive",
                },
                reader,
            )
        if ext == ".mbtiles":
            reader_mb = MBTilesReader(file_path)
            info = reader_mb.info
            usable = int(info["tile_count"] or 0) > 0 or bool(info.get("has_dem"))
            return (
                {
                    "pack_id": pack_id,
                    "name": display_name or str(info["name"] or file_path.stem),
                    "kind": "mbtiles",
                    "format": info["format"],
                    "is_vector": info["is_vector"],
                    "managed": managed,
                    "external": not managed,
                    "file_path": str(file_path.resolve()),
                    "file_name": file_path.name,
                    "size_bytes": info["file_size"],
                    "min_zoom": info["min_zoom"],
                    "max_zoom": info["max_zoom"],
                    "bounds": info["bounds"],
                    "center": info["center"],
                    "tile_count": info["tile_count"],
                    "has_3d_buildings": bool(info.get("has_3d_buildings")),
                    "has_dem": bool(info.get("has_dem")),
                    "dem_tile_count": int(info.get("dem_tile_count") or 0),
                    "dem_max_zoom": int(info.get("dem_max_zoom") or 0),
                    "dem_min_zoom": int(info.get("dem_min_zoom") or 0),
                    "cached_route_count": int(info.get("cached_route_count") or 0),
                    "attribution": info["attribution"],
                    "tier": info.get("tier") or ("local_mount" if not managed else "city_light"),
                    "city_name": info.get("city_name") or "",
                    "status": "ready",
                    "usable": usable,
                    "unavailable_reason": "" if usable else "empty_archive",
                },
                reader_mb,
            )
        raise ValueError("仅支持挂载 .pmtiles（v3 规范）或 .mbtiles（SQLite 瓦片包）离线地图文件。")

    def _same_file(self, pack_id):
        cached = self._inspections.get(pack_id)
        if not cached:
            return False
        path, identity = cached[0][:2]
        try:
            return self._file_identity(Path(path)) == identity
        except OSError:
            return False

    def _catalog(self):
        """Retain a private snapshot while directory and archive identities match."""
        with self._catalog_lock:
            try:
                stamp = self._file_identity(self.storage_dir) if self.storage_dir.is_dir() else None
            except OSError as exc:
                if self._snapshot is not None:
                    diagnostics.logger.warning(
                        "Offline pack directory unreadable (%s); retaining last confirmed snapshot",
                        type(exc).__name__,
                    )
                    return self._snapshot
                raise
            if (self._snapshot is not None and self._directory_stamp == stamp
                    and all(self._same_file(p["pack_id"]) for p in self._snapshot)):
                return self._snapshot
            try:
                entries = tuple(self._scan_catalog())
            except OSError as exc:
                if self._snapshot is not None:
                    diagnostics.logger.warning(
                        "Offline pack catalog scan failed (%s); retaining last confirmed snapshot",
                        type(exc).__name__,
                    )
                    return self._snapshot
                raise
            present = {p["pack_id"] for p in entries if p["status"] == "ready"}
            for stale in self._inspections.keys() - present:
                self._inspections.pop(stale)
                self._pmtiles_readers.pop(stale, None)
                self._mbtiles_readers.pop(stale, None)
            self._snapshot = entries
            self._directory_stamp = stamp
            return entries

    def list_installed_packs(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(p) for p in self._catalog()]

    def _scan_catalog(self):
        packs: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        mounted = {str(Path(x["file_path"]).resolve()) for x in self._mounted.values()}

        # Discovery does not confer ownership.
        if self.storage_dir.is_dir():
            for item in sorted(self.storage_dir.iterdir()):
                if not item.is_file():
                    continue
                if item.suffix.lower() not in (".mbtiles", ".pmtiles"):
                    continue
                pid = re.sub(r"[^a-zA-Z0-9_-]+", "_", item.stem).strip("_") or self._pack_id_for_path(item, "managed")
                if pid in seen_ids:
                    pid = self._pack_id_for_path(item, "managed")
                try:
                    if str(item.resolve()) in mounted or str(item.resolve()) in self._hidden:
                        continue
                    info = self._inspect_pack_file(item, pack_id=pid, managed=self._owns(item))
                    packs.append(info)
                    seen_ids.add(pid)
                except Exception as exc:
                    diagnostics.logger.debug("Skipping invalid managed pack %s: %s", item.name, type(exc).__name__)

        # 2. External mounted packs
        for pid, entry in list(self._mounted.items()):
            if pid in seen_ids:
                continue
            fpath = Path(str(entry.get("file_path") or ""))
            if not fpath.is_file():
                packs.append({
                    "pack_id": pid,
                    "name": entry.get("name") or fpath.stem,
                    "kind": fpath.suffix.lower().lstrip(".") or "pmtiles",
                    "managed": False,
                    "external": True,
                    "file_path": str(fpath),
                    "file_name": fpath.name,
                    "size_bytes": 0,
                    "status": "missing",
                    "usable": False,
                    "unavailable_reason": "file_missing",
                    "has_dem": False,
                    "dem_tile_count": 0,
                    "dem_max_zoom": 0,
                    "dem_min_zoom": 0,
                    "cached_route_count": 0,
                    "tier": "local_mount",
                })
                seen_ids.add(pid)
                continue
            try:
                info = self._inspect_pack_file(
                    fpath,
                    pack_id=pid,
                    managed=False,
                    display_name=entry.get("name"),
                )
                packs.append(info)
                seen_ids.add(pid)
            except Exception as exc:
                diagnostics.logger.debug("External mounted pack %s unreadable: %s", fpath, type(exc).__name__)
        return packs

    def _find_pack(self, pack_id: str) -> dict[str, Any] | None:
        clean_id = str(pack_id or "").strip()
        if not clean_id:
            return None
        for p in self.list_installed_packs():
            if p["pack_id"] == clean_id:
                return p
        return None

    def get_recommended_cities(
        self,
        *,
        user_city: dict[str, Any] | None = None,
        world_cities: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Derive personalized recommended cities from user location + active world cities + global highlights."""
        recs: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        def _add(item: dict[str, Any], badge: str) -> None:
            name = str(item.get("name") or "").strip()
            lat = item.get("lat")
            lng = item.get("lng")
            if not name or lat is None or lng is None:
                return
            try:
                lat_f, lng_f = float(lat), float(lng)
            except (TypeError, ValueError):
                return
            key = name.lower()
            if key in seen_names:
                return
            seen_names.add(key)
            cid = str(item.get("id") or re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or f"city_{len(recs)+1}")
            recs.append({
                "id": cid,
                "name": name,
                "en": str(item.get("en") or ""),
                "country": str(item.get("country") or ""),
                "lat": round(lat_f, 4),
                "lng": round(lng_f, 4),
                "bbox": city_bbox_from_center(lat_f, lng_f, 22.0),
                "badge": badge,
            })

        if isinstance(user_city, dict) and user_city.get("name"):
            _add(user_city, "我的城市")
        if world_cities:
            self._last_world_cities = [dict(wc) for wc in world_cities if isinstance(wc, dict)]
        for wc in (world_cities or []):
            if isinstance(wc, dict):
                _add(wc, "伙伴世界")
        for c in CURATED_OFFLINE_CITIES:
            if len(recs) >= 12:
                break
            _add(c, "热门城市")
        return recs

    def search_cities(
        self,
        query: str,
        *,
        world_cities: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Instant offline city search combining active world cities + curated catalog + Natural Earth 110m."""
        q = str(query or "").strip().lower()
        results: list[dict[str, Any]] = []
        seen: set[str] = set()

        candidates: list[dict[str, Any]] = []
        active_wc = world_cities if world_cities is not None else self._last_world_cities
        for wc in (active_wc or []):
            if isinstance(wc, dict) and wc.get("lat") is not None and wc.get("lng") is not None:
                candidates.append({
                    "id": wc.get("id") or "",
                    "name": wc.get("name") or "",
                    "en": wc.get("en") or "",
                    "country": wc.get("country") or wc.get("region") or "",
                    "lat": wc.get("lat"),
                    "lng": wc.get("lng"),
                })
        candidates.extend(dict(c) for c in CURATED_OFFLINE_CITIES)
        airports_path = self.plugin_root / "assets" / "major_airports.json"
        if airports_path.is_file():
            try:
                raw_airports = json.loads(airports_path.read_text(encoding="utf-8"))
                airport_rows = raw_airports if isinstance(raw_airports, list) else raw_airports.get("airports") or []
                for ap in airport_rows:
                    if isinstance(ap, dict) and ap.get("lat") is not None and ap.get("lng") is not None:
                        c_name = str(ap.get("city_zh") or ap.get("city") or "").strip()
                        c_en = str(ap.get("city_en") or ap.get("city") or "").strip()
                        if c_name or c_en:
                            candidates.append({
                                "id": str(ap.get("iata") or "").lower(),
                                "name": c_name or c_en,
                                "en": c_en,
                                "country": str(ap.get("country") or ""),
                                "lat": ap.get("lat"),
                                "lng": ap.get("lng"),
                            })
            except Exception:
                pass
        ne = self.get_natural_earth()
        for c in (ne.get("cities") or []):
            if isinstance(c, dict):
                candidates.append({
                    "id": c.get("id") or "",
                    "name": c.get("name") or "",
                    "en": c.get("en") or "",
                    "country": c.get("country_zh") or "",
                    "lat": c.get("lat"),
                    "lng": c.get("lng"),
                })

        for c in candidates:
            name = str(c.get("name") or "").strip()
            en = str(c.get("en") or "").strip()
            country = str(c.get("country") or "").strip()
            hay = f"{name} {en} {country}".lower()
            if q and q not in hay:
                continue
            key = (name or en).lower()
            if not key or key in seen:
                continue
            try:
                lat_f, lng_f = float(c["lat"]), float(c["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            seen.add(key)
            results.append({
                "id": str(c.get("id") or re.sub(r"[^a-z0-9]+", "_", (en or name).lower()).strip("_") or f"city_{len(results)+1}"),
                "name": name or en,
                "en": en,
                "country": country,
                "lat": round(lat_f, 4),
                "lng": round(lng_f, 4),
                "bbox": city_bbox_from_center(lat_f, lng_f, 22.0),
            })
            if len(results) >= 20:
                break
        return results

    async def search_cities_async(
        self,
        query: str,
        *,
        geo_gateway: Any = None,
        world_cities: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Offline-first city search with live ``geo_gateway.geo_search(mode='city')`` fallback."""
        local = await asyncio.to_thread(self.search_cities, query, world_cities=world_cities)
        clean_q = str(query or "").strip()
        if local or not clean_q or geo_gateway is None or not hasattr(geo_gateway, "geo_search"):
            return local
        try:
            remote_hits = await geo_gateway.geo_search(clean_q, mode="city", limit=8, purpose="suggest")
        except Exception as exc:
            diagnostics.logger.debug("Offline city search geo_gateway fallback failed: %s", type(exc).__name__)
            return local
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for hit in (remote_hits or []):
            if not isinstance(hit, dict):
                continue
            name = str(hit.get("name") or hit.get("city") or "").strip()
            if not name:
                continue
            try:
                lat_f = float(hit["lat"])
                lng_f = float(hit["lng"])
            except (KeyError, TypeError, ValueError):
                continue
            key = f"{name.lower()}:{round(lat_f, 2)}:{round(lng_f, 2)}"
            if key in seen:
                continue
            seen.add(key)
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or hashlib.blake2b(name.encode("utf-8"), digest_size=4).hexdigest()
            results.append({
                "id": str(hit.get("id") or f"geo_{slug}"),
                "name": name,
                "en": str(hit.get("en") or ""),
                "country": str(hit.get("region") or hit.get("country") or ""),
                "lat": round(lat_f, 4),
                "lng": round(lng_f, 4),
                "bbox": city_bbox_from_center(lat_f, lng_f, 22.0),
            })
            if len(results) >= 12:
                break
        return results

    def list_status(
        self,
        *,
        user_city: dict[str, Any] | None = None,
        world_cities: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return full ``GET /api/offline/packs`` payload."""
        packs = self.list_installed_packs()
        total_bytes = sum(int(p.get("size_bytes") or 0) for p in packs if p.get("managed"))
        mounted_bytes = sum(int(p.get("size_bytes") or 0) for p in packs if p.get("external"))
        # Worker threads may read status while the event loop registers another job.
        jobs = [j.copy() for j in self._jobs.copy().values()]
        jobs.sort(key=lambda j: float(j.get("updated_at") or 0.0), reverse=True)
        ended = {"completed", "failed", "cancelled"}
        active_jobs = [j for j in jobs if j.get("status") not in ended]
        recent = [j for j in jobs if j.get("status") in ended][:12]
        return {
            "packs": packs,
            "active_jobs": copy.deepcopy(active_jobs + recent),
            "download_configured": bool(str(self.config.get("offline_tile_source") or "").strip()),
            "storage_dir": str(self.storage_dir),
            "default_storage_dir": str(self.default_storage_dir),
            "total_bytes": total_bytes,
            "mounted_bytes": mounted_bytes,
            "recommended_cities": self.get_recommended_cities(user_city=user_city, world_cities=world_cities),
            "tiers": list(OFFLINE_TIERS),
            "offline_auto_fallback": self.offline_auto_fallback,
            "natural_earth": self.get_natural_earth_info(),
        }

    # ------------------------------------------------------- Settings Update
    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "offline_auto_fallback" in payload and type(payload["offline_auto_fallback"]) is not bool:
            raise ValueError("请使用明确的离线回退开关值。")
        if "offline_packs_dir" in payload:
            raw_dir = str(payload.get("offline_packs_dir") or "").strip()
            target_dir = self.default_storage_dir if not raw_dir else Path(os.path.expanduser(raw_dir)).resolve()
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target_dir, prefix=".mc_probe_") as probe:
                    probe.write(b"ok")
            except OSError as exc:
                raise ValueError(f"无法创建或写入离线地图目录 '{target_dir}'：{exc}") from exc
            with self._catalog_lock:
                self._save_setting(self.SETTINGS_DIR_KEY, str(target_dir) if raw_dir else "")
                self.storage_dir = target_dir
                self.config["offline_packs_dir"] = str(target_dir) if raw_dir else ""
                self._invalidate_catalog()

        if "offline_auto_fallback" in payload:
            with self._catalog_lock:
                self._save_setting(self.SETTINGS_FALLBACK_KEY, payload["offline_auto_fallback"])
                self.offline_auto_fallback = payload["offline_auto_fallback"]
                self.config["offline_auto_fallback"] = self.offline_auto_fallback

        return {
            "storage_dir": str(self.storage_dir),
            "default_storage_dir": str(self.default_storage_dir),
            "offline_auto_fallback": self.offline_auto_fallback,
        }

    # ---------------------------------------------------- External Mount / Delete
    def mount_local_pack(self, file_path: str, *, name: str | None = None) -> dict[str, Any]:
        with self._catalog_lock:
            return self._mount_local_pack(file_path, name=name)

    def _mount_local_pack(self, file_path: str, *, name: str | None = None) -> dict[str, Any]:
        raw = str(file_path or "").strip().strip('"').strip("'")
        if not raw:
            raise ValueError("请输入本地 .pmtiles 或 .mbtiles 文件路径。")
        path = Path(os.path.expanduser(raw)).resolve()
        if not path.exists():
            raise FileNotFoundError(f"找不到指定文件：{path}")
        if not path.is_file():
            raise ValueError(f"路径不是有效文件：{path}")
        ext = path.suffix.lower()
        if ext not in (".pmtiles", ".mbtiles"):
            raise ValueError("不支持的文件格式：仅支持有效的 .pmtiles（v3）或 .mbtiles 离线地图文件。")

        if self._owns(path):
            return self._inspect_pack_file(path, pack_id=path.stem, managed=True)
        pack_id = self._pack_id_for_path(path, "mount")
        info = self._inspect_pack_file(path, pack_id=pack_id, managed=False, display_name=(name or "").strip() or None)
        updated = self._mounted.copy()
        updated[pack_id] = {
            "pack_id": pack_id,
            "file_path": str(path),
            "name": info["name"],
            "kind": info["kind"],
            "mounted_at": time.time(),
        }
        try:
            self._save_setting(self.SETTINGS_MOUNTED_KEY, list(updated.values()))
            self._mounted = updated
        finally:
            self._invalidate_catalog()
        return info

    @staticmethod
    def _copy_map_layers(source: Path, staged: Path, name: str) -> None:
        """Build a fresh SQLite file so no deleted route pages or auxiliary tables survive."""
        with (
            closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(staged)) as dest,
            dest,
        ):
            src.execute("BEGIN")
            tables = {row[0].lower() for row in src.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            )}
            metadata = {"name": f"{name} · 无路线副本", "mc_cached_route_count": "0"}
            if "metadata" in tables:
                metadata.update(src.execute(
                    "SELECT name, value FROM metadata WHERE name IN ("
                    "'attribution', 'format', 'bounds', 'center', 'minzoom', 'maxzoom', "
                    "'version', 'type', 'mc_tier', 'mc_city', 'mc_has_dem', 'mc_dem_maxzoom', "
                    "'mc_dem_tile_count', 'mc_base_bytes')"
                ))
            dest.execute("CREATE TABLE metadata (name TEXT PRIMARY KEY, value TEXT)")
            dest.executemany("INSERT INTO metadata VALUES (?, ?)", metadata.items())
            for layer in ("tiles", "dem_tiles"):
                if layer == "dem_tiles" and layer not in tables:
                    continue
                dest.execute(
                    f"CREATE TABLE {layer} (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, "
                    "tile_data BLOB, PRIMARY KEY (zoom_level, tile_column, tile_row))"
                )
                rows = src.execute(f"SELECT zoom_level, tile_column, tile_row, tile_data FROM {layer}")
                dest.executemany(f"INSERT INTO {layer} VALUES (?, ?, ?, ?)", rows)

    def copy_without_routes(self, pack_id: str, content_version: str) -> dict[str, Any]:
        """Publish a map-only copy without changing the selected local archive."""
        if not pack_id or not content_version:
            raise ValueError("请选择带路线的地图包并确认其版本。")
        with self._catalog_lock:
            pack = self._find_pack(pack_id)
            if not pack or pack.get("content_version") != content_version:
                raise FileNotFoundError("地图包已变更，请刷新后重试。")
            if not pack.get("can_copy_without_routes"):
                raise ValueError("所选地图包没有可移除的缓存路线。")
            source = Path(pack["file_path"])
            directory = self.storage_dir

        target = directory / f"map_only_{uuid.uuid4().hex}.mbtiles"
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".mc_copy_", suffix=".part", delete=False) as tmp:
            staged = Path(tmp.name)
        try:
            self._copy_map_layers(source, staged, pack["name"])
            with self._catalog_lock:
                current = self._find_pack(pack_id)
                if (not current or current.get("content_version") != content_version
                        or self.storage_dir != directory or current["file_path"] != str(source)):
                    raise FileNotFoundError("原地图包或目录已变更，请刷新后重试。")
                self._publish_pack(staged, target)
        finally:
            staged.unlink(missing_ok=True)
        return {"pack_id": target.stem, "source_pack_id": pack["pack_id"], "cached_route_count": 0}

    def delete_or_unmount_pack(self, pack_id: str) -> dict[str, Any]:
        with self._catalog_lock:
            return self._delete_or_unmount_pack(pack_id)

    def _delete_or_unmount_pack(self, pack_id: str) -> dict[str, Any]:
        clean_id = str(pack_id or "").strip()
        if not clean_id:
            raise ValueError("缺少 pack_id 参数。")

        # 1. Externally mounted pack -> UNMOUNT ONLY, NEVER delete host file on disk!
        if clean_id in self._mounted:
            entry = self._mounted[clean_id]
            hidden = self._hidden | {entry["file_path"]}
            self._save_setting("offline_hidden_v1", sorted(hidden))
            self._save_setting(self.SETTINGS_MOUNTED_KEY, [v for k, v in self._mounted.items() if k != clean_id])
            self._hidden = hidden
            self._mounted.pop(clean_id)
            self._invalidate_catalog()
            return {
                "pack_id": clean_id,
                "deleted": False,
                "unmounted": True,
                "file_preserved": True,
                "file_path": entry.get("file_path", ""),
                "message": "已安全卸载外部地图文件（本机源文件完好保留）。",
            }

        # 2. Managed downloaded pack inside storage_dir -> delete safely
        target = self._find_pack(clean_id)
        if target is None:
            raise FileNotFoundError(f"未找到离线地图包：{clean_id}")
        if not target.get("managed"):
            hidden = self._hidden | {str(Path(target["file_path"]).resolve())}
            self._save_setting("offline_hidden_v1", sorted(hidden))
            self._hidden = hidden
            self._invalidate_catalog()
            return {"pack_id": clean_id, "deleted": False, "unmounted": True, "file_preserved": True,
                    "message": "已移出列表，原地图文件已保留。"}

        fpath = Path(target["file_path"]).resolve()
        try:
            fpath.relative_to(self.storage_dir.resolve())
        except ValueError as exc:
            raise PermissionError("安全保护：目标文件不在托管离线包目录内。") from exc

        with self._catalog_lock:
            if not self._owns(fpath):
                raise PermissionError("地图文件已变更，请重新确认。")
            remaining = {k: v for k, v in self._owned.items() if k != str(fpath)}
            self._save_setting("offline_owned_v1", remaining)
            original = self._owned[str(fpath)]
            self._owned = remaining
            self._invalidate_catalog()
            if fpath.is_symlink() or original != self._file_identity(fpath):
                raise PermissionError("地图文件已变更，原文件已保留。")
            fpath.unlink()
        return {
            "pack_id": clean_id,
            "deleted": True,
            "unmounted": False,
            "file_preserved": False,
            "message": f"已删除离线地图包「{target.get('name') or clean_id}」。",
        }

    # ---------------------------------------------------- Tile & Range Serving
    def _read_tile(self, reader, layer, z, x, y):
        """Share one disk operation per reader generation, layer and coordinate."""
        key = (reader, layer, z, x, y)
        with self._catalog_lock:
            result = self._inflight.get(key)
            if result is None:
                self._inflight[key] = result = Future()
                owner = True
            else:
                owner = False
        if not owner:
            return result.result()
        try:
            with self._read_slots:
                data = reader.get_dem_tile(z, x, y) if layer == "dem" else reader.get_tile(z, x, y)
            result.set_result(data)
            return data
        except BaseException as exc:
            result.set_exception(exc)
            raise
        finally:
            with self._catalog_lock:
                self._inflight.pop(key, None)

    def get_tile(self, pack_id: str, z: int, x: int, y: int, version: str = "") -> tuple[bytes, str, bool]:
        clean_id = str(pack_id or "").strip()
        with self._catalog_lock:
            if not self._same_file(clean_id):
                self._catalog()
            cached = self._inspections.get(clean_id)
            reader = self._pmtiles_readers.get(clean_id) or self._mbtiles_readers.get(clean_id)
            if not cached or not reader or (version and cached[1].get("content_version") != version):
                raise FileNotFoundError("离线地图已变更，请刷新。")
        res = self._read_tile(reader, "base", z, x, y)
        with self._catalog_lock:
            if cached is not self._inspections.get(clean_id) or not self._same_file(clean_id):
                raise FileNotFoundError("离线地图已切换，请刷新。")
        if res is None:
            raise FileNotFoundError(f"离线包 {clean_id} 中不存在瓦片 ({z}/{x}/{y})")
        return res

    @staticmethod
    def _dem_version(packs):
        layers = [(p["pack_id"], p.get("content_version", "")) for p in packs if p.get("has_dem")]
        return hashlib.blake2s(repr(layers).encode(), digest_size=10).hexdigest()

    def get_dem_tile(
        self, z: int, x: int, y: int, *, pack_id: str | None = None, version: str = "",
    ) -> tuple[bytes, str] | None:
        """Read a DEM tile only if its contributing archives still match the style."""
        if z < OFFLINE_DEM_MIN_ZOOM or z > OFFLINE_DEM_MAX_ZOOM:
            return None
        snapshot = self._catalog()
        if version and self._dem_version(snapshot) != version:
            return None
        for pack in snapshot:
            if not pack.get("has_dem"):
                continue
            pid = pack["pack_id"]
            if pack_id and pid != str(pack_id).strip():
                continue
            with self._catalog_lock:
                reader = self._mbtiles_readers.get(pid)
                if self._snapshot is not snapshot or reader is None:
                    return None
            hit = self._read_tile(reader, "dem", z, x, y)
            if hit is not None:
                with self._catalog_lock:
                    if self._snapshot is snapshot and self._same_file(pid):
                        return hit
                return None
        return None

    def lookup_cached_route(self, cache_key: str) -> dict[str, Any] | None:
        """Lookup a bundled SQLite OSRM/OSM route across all installed offline regional packs."""
        key = str(cache_key or "").strip()
        if not key:
            return None
        snapshot = self._catalog()
        for pack in snapshot:
            if not pack.get("cached_route_count"):
                continue
            pid = pack["pack_id"]
            with self._catalog_lock:
                reader_mb = self._mbtiles_readers.get(pid)
                if self._snapshot is not snapshot or reader_mb is None:
                    return None
            hit = reader_mb.get_cached_route(key)
            if hit is not None:
                with self._catalog_lock:
                    if self._snapshot is snapshot and self._same_file(pid):
                        return hit
                return None
        return None

    def get_pmtiles_file(self, pack_id: str, version: str = "") -> Path:
        clean_id = str(pack_id or "").strip()
        pack = self._find_pack(clean_id)
        if pack is None:
            raise FileNotFoundError(f"未找到 PMTiles 地图包：{clean_id}")
        if pack.get("kind") != "pmtiles":
            raise ValueError("该离线包不是 PMTiles 格式。")
        if version and pack.get("content_version") != version:
            raise FileNotFoundError("离线地图已变更，请刷新。")
        fpath = Path(pack["file_path"])
        if not fpath.is_file():
            raise FileNotFoundError(f"PMTiles 文件已丢失：{fpath}")
        return fpath

    # ---------------------------------------------------- Background Downloader
    async def _resolve_tile_template(
        self, source_url: str | None = None, *, manifest_hash=None,
    ) -> tuple[str, int]:
        """Resolve the explicitly selected template or its TileJSON document."""
        proxy_url = get_configured_proxy(self.config)
        bypass_domains = self.config.get("proxy_bypass_domains")

        if source_url:
            clean = assert_offline_source_allowed(source_url, allow_localhost=self.allow_localhost_download)
            if "{z}" in clean and "{x}" in clean and "{y}" in clean:
                return clean, 15
            # Treat as TileJSON URL
            status, raw, _ctype = await http_get_bytes(
                clean,
                proxy_url=proxy_url,
                bypass_domains=bypass_domains,
                timeout_seconds=15.0,
            )
            if status != 200:
                raise RuntimeError(f"无法读取开源瓦片清单 HTTP {status}")
            doc = json.loads(raw.decode("utf-8"))
            tiles = doc.get("tiles") or []
            if not tiles or not isinstance(tiles[0], str):
                raise RuntimeError("开源瓦片清单缺少 tiles 模板")
            tpl = assert_offline_source_allowed(tiles[0], allow_localhost=self.allow_localhost_download)
            if manifest_hash is not None:
                manifest_hash.update(raw)
            return tpl, int(doc.get("maxzoom", 14))

        raise ValueError("未设置授权离线图源。仍可挂载本地地图包。")

    def start_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Launch a detached background ``asyncio.Task`` downloading an open offline pack."""
        tier = str(payload.get("tier") or "city_light").strip().lower()
        if tier not in ("global_base", "city_light", "city_3d"):
            raise ValueError("无效的离线包档位：仅支持 global_base / city_light / city_3d。")

        source_url = str(payload.get("source_url") or self.config.get("offline_tile_source") or "").strip()
        if not source_url:
            raise ValueError("未设置授权离线图源。仍可挂载本地地图包。")
        assert_offline_source_allowed(source_url, allow_localhost=self.allow_localhost_download)

        city_name = str(payload.get("city_name") or payload.get("name") or "").strip()
        city_id = str(payload.get("city_id") or "").strip()

        if tier == "global_base":
            min_zoom = int(payload.get("min_zoom", 0))
            max_zoom = max(0, min(6, int(payload.get("max_zoom", 5))))
            bbox = [-180.0, -85.0, 180.0, 85.0]
            core_bbox = None
            pack_slug = f"global_base_z{min_zoom}_{max_zoom}"
            display_name = city_name or f"全球矢量基础包 (z{min_zoom}–z{max_zoom})"
            center = [105.0, 32.0, 2]
        else:
            raw_bbox = payload.get("bbox")
            lat = payload.get("lat")
            lng = payload.get("lng")
            if raw_bbox and isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
                bbox = [float(v) for v in raw_bbox]
                c_lng = (bbox[0] + bbox[2]) * 0.5
                c_lat = (bbox[1] + bbox[3]) * 0.5
            elif lat is not None and lng is not None:
                c_lat, c_lng = float(lat), float(lng)
                bbox = city_bbox_from_center(c_lat, c_lng, 22.0)
            else:
                # Resolve by city_name / city_id from catalog
                matches = self.search_cities(city_name or city_id)
                if not matches:
                    raise ValueError("请指定目标城市或经纬度坐标。")
                hit = matches[0]
                city_name = city_name or hit["name"]
                city_id = city_id or hit["id"]
                c_lat, c_lng = float(hit["lat"]), float(hit["lng"])
                bbox = hit["bbox"]

            min_zoom = int(payload.get("min_zoom", 0))
            default_max_z = 12 if tier == "city_light" else 15
            max_zoom = int(payload.get("max_zoom", default_max_z))
            core_bbox = city_bbox_from_center(c_lat, c_lng, 9.5) if tier == "city_3d" else None
            if raw_bbox and tier == "city_3d":
                # Keep custom bbox tight if explicitly provided
                core_bbox = list(bbox)
            base_slug = re.sub(r"[^a-z0-9_-]+", "_", (city_id or city_name or "city").lower()).strip("_")
            if not base_slug:
                base_slug = hashlib.blake2b(city_name.encode("utf-8"), digest_size=4).hexdigest()
            pack_slug = f"{base_slug}_{tier}"
            tier_zh = "轻享城际版" if tier == "city_light" else "精细街景+3D版"
            display_name = f"{city_name or base_slug} · {tier_zh}"
            center = [round(c_lng, 5), round(c_lat, 5), min(13, max_zoom)]

        include_dem = payload.get("include_dem", payload.get("bundle_dem", False))
        include_cached_routes = payload.get("include_cached_routes", False)
        if type(include_dem) is not bool or type(include_cached_routes) is not bool:
            raise ValueError("地形和路线选项必须是布尔值。")
        if tier == "global_base":
            include_cached_routes = False
        dem_max_zoom = max(OFFLINE_DEM_MIN_ZOOM, min(OFFLINE_DEM_MAX_ZOOM, int(payload.get("dem_max_zoom", OFFLINE_DEM_MAX_ZOOM))))
        dem_source_url = str(payload.get("dem_source_url") or "").strip() or None
        if dem_source_url:
            assert_offline_source_allowed(dem_source_url, allow_localhost=self.allow_localhost_download)
        concurrency = min(MAX_DOWNLOAD_CONCURRENCY, max(1, int(payload.get("concurrency", DEFAULT_DOWNLOAD_CONCURRENCY))))
        # Reject excessive plans before registering a job, touching disk or resolving the source.
        coords = enumerate_bbox_tiles(bbox, min_zoom, max_zoom, core_bbox=core_bbox)
        identity = [str(self.storage_dir), tier, bbox, min_zoom, max_zoom, source_url, include_dem,
                    dem_max_zoom, dem_source_url, include_cached_routes, payload.get("world_id"), payload.get("role_id")]
        fingerprint = hashlib.sha256(json.dumps(identity, allow_nan=False).encode()).hexdigest()[:24]
        for existing in self._jobs.values():
            if existing.get("fingerprint") == fingerprint and existing["job_id"] in self._tasks:
                return copy.deepcopy(existing)
        pack_slug = f"{pack_slug[:42]}_{fingerprint[:12]}_{uuid.uuid4().hex[:10]}"
        job_id = f"dl_{pack_slug}"
        now = time.time()
        job: dict[str, Any] = {
            "job_id": job_id,
            "pack_id": pack_slug,
            "fingerprint": fingerprint,
            "include_cached_routes": include_cached_routes,
            "name": display_name,
            "city_name": city_name,
            "tier": tier,
            "bbox": bbox,
            "min_zoom": min_zoom,
            "max_zoom": max_zoom,
            "include_dem": include_dem,
            "dem_max_zoom": dem_max_zoom if include_dem else 0,
            "dem_tiles_done": 0,
            "dem_tiles_total": 0,
            "cached_routes_bundled": 0,
            "status": "queued",
            "tiles_done": 0,
            "tiles_total": 0,
            "tiles_failed": 0,
            "tiles_empty": 0,
            "bytes_downloaded": 0,
            "percent": 0.0,
            "started_at": now,
            "updated_at": now,
            "error": "",
        }
        loop = asyncio.get_running_loop()
        self._jobs[job_id] = job
        task = loop.create_task(
            self._run_download_job(
                job=job,
                tier=tier,
                bbox=bbox,
                coords=coords,
                min_zoom=min_zoom,
                max_zoom=max_zoom,
                center=center,
                source_url=source_url,
                concurrency=concurrency,
                include_dem=include_dem,
                dem_max_zoom=dem_max_zoom,
                dem_source_url=dem_source_url,
                include_cached_routes=include_cached_routes,
                directory=self.storage_dir,
                role_id=payload.get("role_id"), world_id=payload.get("world_id"),
            )
        )
        self._tasks[job_id] = task
        return copy.deepcopy(job)

    def _regional_routes(self, role_id, world_id, bbox):
        """Accept only complete in-region geometry confirmed by the selected world."""
        allowed = None
        if role_id or world_id:
            world = self.storage.get_world(world_id)
            presence = self.storage.get_presence(role_id)
            if not world or world.role_id != role_id or not presence or presence.world_id != world_id:
                raise ValueError("已切换地图，无法附带所选路线。")
            places = {p.place_id for p in self.storage.list_places(world_id)}
            allowed = {(edge.mode, tuple(map(tuple, edge.waypoints))) for edge in self.storage.list_edges(world_id)
                       if edge.from_place_id in places and edge.to_place_id in places}
        elif self.storage.list_worlds():
            return []
        west, south, east, north = bbox
        routes = []
        for rec in self.storage.list_cached_routes(limit=256):
            points = rec.get("waypoints") or []
            if len(points) < 2:
                continue
            if allowed is not None and (rec["mode"], tuple(map(tuple, points))) not in allowed:
                continue
            if all(south <= float(lat) <= north and west <= float(lng) <= east for lat, lng in points):
                routes.append((
                    str(rec["cache_key"]), str(rec["mode"]), json.dumps(points, ensure_ascii=False),
                    float(rec.get("distance_km") or 0), float(rec.get("duration_min") or 0),
                    str(rec.get("source") or "offline_pack_route"), float(rec.get("created_at") or time.time()),
                ))
        return routes

    def _begin_staging(self, directory: Path, fingerprint: str) -> Path:
        with self._catalog_lock:
            saved = self._partials.get(fingerprint)
            if saved:
                path = Path(saved["path"])
                if (path.parent == directory and path.is_file() and not path.is_symlink()
                        and self._file_identity(path) == saved["identity"]):
                    return path
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".mc_", suffix=".part", delete=False) as stage:
                return Path(stage.name)

    def _remember_staging(self, fingerprint, path):
        with self._catalog_lock:
            updates = dict(self._partials)
            if path is None:
                updates.pop(fingerprint, None)
            else:
                updates[fingerprint] = {"path": str(path), "identity": self._file_identity(path)}
            self._save_setting("offline_partial_v1", updates)
            self._partials = updates

    def _publish_pack(self, staged: Path, target: Path) -> None:
        with self._catalog_lock:
            if target.parent != self.storage_dir:
                raise RuntimeError("离线目录已切换，原目录中的暂存件已保留。")
            if target.exists() or target.is_symlink():
                raise FileExistsError("目标文件已存在，未覆盖。")
            # The staging file and the destination are on the same filesystem.
            # Persist its identity before publication so a failed registry write
            # cannot leave a visible but unregistered archive.
            key = next((k for k, entry in self._partials.items() if entry.get("path") == str(staged)), None)
            identity = self._file_identity(staged)
            if staged.is_symlink() or (key and self._partials[key]["identity"] != identity):
                raise PermissionError("离线暂存文件已变更，原件已保留。")
            owned = {**self._owned, str(target): identity}
            self._save_setting("offline_owned_v1", owned)
            try:
                if staged.is_symlink() or self._file_identity(staged) != identity:
                    raise PermissionError("离线暂存文件已变更，原件已保留。")
                if os.name == "nt":
                    staged.rename(target)
                else:
                    os.link(staged, target)
            except OSError:
                self._save_setting("offline_owned_v1", self._owned)
                raise
            self._owned = owned
            self._invalidate_catalog()
            if os.name != "nt":
                try:
                    staged.unlink()
                except OSError as exc:
                    diagnostics.logger.warning("Archive staging link retained: %s", type(exc).__name__)
            if key:
                try:
                    self._remember_staging(key, None)
                except RuntimeError:
                    diagnostics.logger.warning("Published archive retained a stale checkpoint")

    async def _run_download_job(
        self,
        *,
        job: dict[str, Any],
        tier: str,
        bbox: list[float],
        coords: list[tuple[int, int, int]],
        min_zoom: int,
        max_zoom: int,
        center: list[Any],
        source_url: str | None,
        concurrency: int,
        include_dem: bool = False,
        dem_max_zoom: int = OFFLINE_DEM_MAX_ZOOM,
        dem_source_url: str | None = None,
        include_cached_routes: bool = False,
        directory: Path | None = None,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> None:
        pack_id = job["pack_id"]
        directory = directory or self.storage_dir
        final_path = directory / f"{pack_id}.mbtiles"
        part_path: Path | None = None
        conn: sqlite3.Connection | None = None
        resume_key = ""
        resumed = False
        staged_file = None

        def same_stage():
            return (part_path is not None and part_path.is_file() and not part_path.is_symlink()
                    and self._file_identity(part_path)[:2] == staged_file)

        def checkpoint():
            if not same_stage():
                raise PermissionError("离线暂存文件已变更，原件已保留。")
            self._remember_staging(resume_key, part_path)

        def close_staging():
            if conn is not None:
                conn.close()
            if not same_stage() or conn is None:
                return
            if resumed or job["bytes_downloaded"]:
                checkpoint()
            else:
                part_path.unlink(missing_ok=True)

        try:
            job["status"] = "running"
            job["updated_at"] = time.time()
            plan_hash = hashlib.sha256()
            tile_tpl, upstream_max_z = await self._resolve_tile_template(source_url, manifest_hash=plan_hash)
            eff_max_z = min(max_zoom, upstream_max_z)
            if eff_max_z < min_zoom:
                raise ValueError("所选缩放范围没有可用图块。")
            if eff_max_z < max_zoom:
                coords = [tile for tile in coords if tile[0] <= eff_max_z]
            job["max_zoom"] = eff_max_z
            job["tiles_total"] = len(coords)
            job["updated_at"] = time.time()

            # Keep mutable manifests from attaching a new revision to earlier tile rows.
            plan_hash.update(json.dumps([job["fingerprint"], tile_tpl, eff_max_z]).encode())
            resume_key = plan_hash.hexdigest()

            def _open_and_scan_staging():
                nonlocal conn, part_path, resumed, staged_file
                part_path = self._begin_staging(directory, resume_key)
                staged_file = self._file_identity(part_path)[:2]
                resumed = part_path.stat().st_size > 0
                conn = sqlite3.connect(str(part_path), timeout=30.0, check_same_thread=False)
                c = conn
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
                c.execute("CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT)")
                c.execute(
                    "CREATE TABLE IF NOT EXISTS tiles ("
                    "zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, "
                    "PRIMARY KEY (zoom_level, tile_column, tile_row))"
                )
                # These optional tables are rebuilt from the current selection at finalization.
                c.execute("DROP TABLE IF EXISTS cached_routes")
                c.execute("DROP TABLE IF EXISTS dem_tiles")
                c.commit()
                existing = c.execute(
                    "SELECT zoom_level, tile_column, tile_row, length(tile_data) FROM tiles"
                ).fetchall()
                saved = c.execute("SELECT value FROM metadata WHERE name='mc_base_bytes'").fetchone()
                total = max(int(saved[0]) if saved else 0, sum(row[3] for row in existing))
                return {row[:3] for row in existing}, total

            existing_rows, job["bytes_downloaded"] = await _stage_io(_open_and_scan_staging)
            if job["bytes_downloaded"] > MAX_BASE_BYTES:
                raise ValueError("暂存底图超过 50 MB，请缩小下载范围。")

            pending: list[tuple[int, int, int]] = []
            already_done = 0
            for z, x, y in coords:
                tms_y = (1 << z) - 1 - y
                if (z, x, tms_y) in existing_rows:
                    already_done += 1
                else:
                    pending.append((z, x, y))

            job["tiles_done"] = already_done
            job["percent"] = round((already_done / max(1, len(coords))) * 100.0, 1)
            job["updated_at"] = time.time()

            sem = asyncio.Semaphore(concurrency)
            write_lock = asyncio.Lock()
            pending_batch: list[tuple[int, int, int, bytes]] = []
            consecutive_failures = 0
            attempted_tiles = 0
            tiles_written = 0
            abort_reason: str | None = None

            def _flush_batch_sync(c: sqlite3.Connection, rows: list[tuple[int, int, int, bytes]]) -> None:
                c.executemany(
                    "INSERT OR REPLACE INTO tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)",
                    rows,
                )
                c.execute(
                    "INSERT OR REPLACE INTO metadata VALUES ('mc_base_bytes', ?)",
                    (str(job["bytes_downloaded"]),),
                )
                c.commit()
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                checkpoint()

            async def _fetch_one(z: int, x: int, y: int, batch_proxy: str, batch_bypass: Any) -> None:
                nonlocal consecutive_failures, attempted_tiles, tiles_written, abort_reason
                if abort_reason is not None:
                    return
                url = tile_tpl.format(z=z, x=x, y=y)
                assert_offline_source_allowed(url, allow_localhost=self.allow_localhost_download)
                async with sem, self._transfer_slots:
                    if abort_reason is not None:
                        return
                    payload_bytes: bytes | None = None
                    charged = 0
                    for attempt in range(3):
                        if abort_reason is not None:
                            return
                        remaining = MAX_BASE_BYTES - job["bytes_downloaded"]
                        if remaining <= 0:
                            abort_reason = "底图已达到 50 MB 上限，请缩小下载范围。"
                            return
                        try:
                            status, raw, _ctype = await http_get_bytes(
                                url,
                                proxy_url=batch_proxy,
                                bypass_domains=batch_bypass,
                                timeout_seconds=20.0,
                                max_bytes=min(remaining, 10 * 1024 * 1024),
                            )
                            if status == 200 and raw:
                                charged = len(raw)
                                # MBTiles 1.3 requires gzip-compressed PBF vector tiles
                                if not (len(raw) >= 2 and raw[:2] == b"\x1f\x8b") and not raw.startswith(b"\x89PNG"):
                                    raw = gzip.compress(raw, compresslevel=6)
                                payload_bytes = raw
                                charged = max(charged, len(raw))
                                break
                            if status in (204, 404):
                                # Empty ocean/tile in vector tileset is normal
                                payload_bytes = b""
                                break
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            if attempt < 2 and abort_reason is None:
                                await asyncio.sleep(0.25 * (attempt + 1))

                    tms_y = (1 << z) - 1 - y
                    async with write_lock:
                        attempted_tiles += 1
                        if payload_bytes is None:
                            job["tiles_failed"] += 1
                            consecutive_failures += 1
                        else:
                            consecutive_failures = 0
                            if payload_bytes:
                                if job["bytes_downloaded"] + charged > MAX_BASE_BYTES:
                                    abort_reason = "底图超过 50 MB 上限，请缩小下载范围。"
                                    return
                                tiles_written += 1
                                pending_batch.append((z, x, tms_y, payload_bytes))
                                job["bytes_downloaded"] += charged
                            else:
                                job["tiles_empty"] += 1
                        job["tiles_done"] += 1
                        job["percent"] = round((job["tiles_done"] / max(1, job["tiles_total"])) * 100.0, 1)
                        job["updated_at"] = time.time()

                        if abort_reason is None:
                            if consecutive_failures >= 10:
                                abort_reason = (
                                    f"离线瓦片连续下载失败 {consecutive_failures} 次，已自动熔断中止。"
                                    "请检查网络或代理设置后重试。"
                                )
                            elif attempted_tiles >= 16 and (job["tiles_failed"] / attempted_tiles) > 0.5:
                                abort_reason = (
                                    f"前 {attempted_tiles} 个瓦片中失败 {job['tiles_failed']} 个（失败率超过 50%），"
                                    "已自动中止下载。请检查代理连通性或数据源状态。"
                                )

            # Process in bounded chunks, re-reading live proxy config per batch
            chunk_size = 32
            for i in range(0, len(pending), chunk_size):
                if abort_reason is not None:
                    break
                batch_proxy = get_configured_proxy(self.config)
                batch_bypass = self.config.get("proxy_bypass_domains")
                batch_coords = pending[i : i + chunk_size]
                results = await asyncio.gather(
                    *(_fetch_one(z, x, y, batch_proxy, batch_bypass) for z, x, y in batch_coords),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                if pending_batch:
                    await _stage_io(_flush_batch_sync, conn, pending_batch)
                    pending_batch.clear()

            if abort_reason is not None:
                raise RuntimeError(abort_reason)
            if job["tiles_failed"]:
                raise RuntimeError("部分图块下载失败，已保留可续传的进度。")

            total_valid_tiles = already_done + tiles_written
            if total_valid_tiles <= 0:
                raise RuntimeError(
                    "未下载到任何有效地图瓦片（0 字节 / 0 瓦片），已拒绝生成空离线包。"
                    "请检查网络或代理设置后重试。"
                )

            # Optional v3.2.0: bundle low-res AWS Terrarium DEM tiles (z0..z10, safely capped)
            dem_written = 0
            dem_bytes = 0
            eff_dem_max_z = max(OFFLINE_DEM_MIN_ZOOM, min(OFFLINE_DEM_MAX_ZOOM, int(dem_max_zoom)))
            if include_dem and conn is not None:
                dem_tpl = dem_source_url or AWS_TERRARIUM_DEM_TEMPLATE
                assert_offline_source_allowed(dem_tpl, allow_localhost=self.allow_localhost_download)
                dem_coords = enumerate_bbox_tiles(
                    bbox,
                    OFFLINE_DEM_MIN_ZOOM,
                    eff_dem_max_z,
                    max_tiles_cap=OFFLINE_DEM_MAX_TILES,
                    allow_partial=True,
                )
                job["dem_tiles_total"] = len(dem_coords)
                dem_rows: list[tuple[int, int, int, bytes]] = []
                dem_proxy = get_configured_proxy(self.config)
                dem_bypass = self.config.get("proxy_bypass_domains")

                async def _fetch_dem_one(dz: int, dx: int, dy: int) -> None:
                    nonlocal dem_written, dem_bytes
                    if dem_bytes >= OFFLINE_DEM_MAX_BYTES:
                        return
                    durl = dem_tpl.format(z=dz, x=dx, y=dy)
                    assert_offline_source_allowed(durl, allow_localhost=self.allow_localhost_download)
                    async with sem, self._transfer_slots:
                        if dem_bytes >= OFFLINE_DEM_MAX_BYTES:
                            return
                        try:
                            st, raw, _ct = await http_get_bytes(
                                durl,
                                proxy_url=dem_proxy,
                                bypass_domains=dem_bypass,
                                timeout_seconds=15.0,
                                max_bytes=512 * 1024,
                            )
                            if st == 200 and raw and (dem_bytes + len(raw)) <= OFFLINE_DEM_MAX_BYTES:
                                tms_dy = (1 << dz) - 1 - dy
                                async with write_lock:
                                    dem_rows.append((dz, dx, tms_dy, raw))
                                    dem_written += 1
                                    dem_bytes += len(raw)
                                    job["dem_tiles_done"] = dem_written
                                    job["bytes_downloaded"] += len(raw)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            pass

                for i in range(0, len(dem_coords), 24):
                    if dem_bytes >= OFFLINE_DEM_MAX_BYTES:
                        break
                    await asyncio.gather(*(_fetch_dem_one(dz, dx, dy) for dz, dx, dy in dem_coords[i : i + 24]))

                def _write_dem_sync(c: sqlite3.Connection, rows: list[tuple[int, int, int, bytes]]) -> None:
                    c.execute(
                        "CREATE TABLE IF NOT EXISTS dem_tiles ("
                        "zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, "
                        "PRIMARY KEY (zoom_level, tile_column, tile_row))"
                    )
                    if rows:
                        c.executemany(
                            "INSERT OR REPLACE INTO dem_tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)",
                            rows,
                        )
                    c.commit()

                await _stage_io(_write_dem_sync, conn, dem_rows)

            # Optional v3.2.0: snapshot cached SQLite OSRM/OSM routes inside this regional bbox
            bundled_routes = 0
            if include_cached_routes and conn is not None and self.storage is not None and callable(getattr(self.storage, "list_cached_routes", None)):
                matched_routes = await _stage_io(self._regional_routes, role_id, world_id, bbox)
                if matched_routes:
                    def _write_routes_sync(c: sqlite3.Connection, rows: list[tuple[Any, ...]]) -> None:
                        c.execute(
                            "CREATE TABLE IF NOT EXISTS cached_routes ("
                            "cache_key TEXT PRIMARY KEY, mode TEXT, waypoints_json TEXT, "
                            "distance_km REAL, duration_min REAL, source TEXT, updated_at REAL)"
                        )
                        c.executemany(
                            "INSERT OR REPLACE INTO cached_routes (cache_key, mode, waypoints_json, distance_km, duration_min, source, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            rows,
                        )
                        c.commit()

                    await _stage_io(_write_routes_sync, conn, matched_routes)
                    bundled_routes = len(matched_routes)
                    job["cached_routes_bundled"] = bundled_routes

            # Write MBTiles standard metadata + index and atomically swap into place off event loop
            meta_rows = [
                ("name", job["name"]),
                ("type", "baselayer"),
                ("version", "3.2.0"),
                ("description", f"AstrBot MapCompanion offline pack ({tier})"),
                ("format", "pbf"),
                ("bounds", ",".join(f"{v:.5f}" for v in bbox)),
                ("center", f"{center[0]},{center[1]},{center[2]}"),
                ("minzoom", str(min_zoom)),
                ("maxzoom", str(eff_max_z)),
                ("attribution", _archive_attribution(tile_tpl)),
                ("mc_tier", tier),
                ("mc_city", job.get("city_name") or ""),
                ("mc_has_dem", "1" if dem_written > 0 else "0"),
                ("mc_dem_maxzoom", str(eff_dem_max_z if dem_written > 0 else 0)),
                ("mc_dem_tile_count", str(dem_written)),
                ("mc_cached_route_count", str(bundled_routes)),
                ("mc_download_plan", resume_key),
                ("mc_empty_tile_count", str(job["tiles_empty"])),
            ]

            def _finalize_staging(c: sqlite3.Connection) -> None:
                c.executemany("INSERT OR REPLACE INTO metadata (name, value) VALUES (?, ?)", meta_rows)
                c.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS tile_index ON tiles (zoom_level, tile_column, tile_row)"
                )
                c.commit()
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                c.execute("PRAGMA journal_mode=DELETE")
                c.commit()
                c.close()
                checkpoint()

            await _stage_io(_finalize_staging, conn)
            conn = None
            # Once publication starts, its actual outcome determines the terminal state.
            await _stage_io(self._publish_pack, part_path, final_path, finish_on_cancel=True)
            job["status"] = "completed"
            job["percent"] = 100.0
            final_stat = await _stage_io(final_path.stat, finish_on_cancel=True)
            job["size_bytes"] = final_stat.st_size
            job["updated_at"] = time.time()
        except asyncio.CancelledError:
            job["status"] = "cancelled"
            job["updated_at"] = time.time()
            raise
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = str(exc)
            job["updated_at"] = time.time()
            diagnostics.logger.warning("Offline pack download job %s failed: %s", job["job_id"], type(exc).__name__)
        finally:
            try:
                if job["status"] != "completed":
                    await _stage_io(close_staging, finish_on_cancel=True)
            except (OSError, RuntimeError, sqlite3.Error) as failure:
                diagnostics.logger.warning("Offline staging cleanup failed: %s", type(failure).__name__)
            finally:
                self._tasks.pop(job["job_id"], None)

    async def cancel_download(self, job_id: str) -> dict[str, Any]:
        clean_id = str(job_id or "").strip()
        job = self._jobs.get(clean_id)
        if job is None:
            # Allow cancelling by pack_id too
            for j in self._jobs.values():
                if j.get("pack_id") == clean_id and j.get("status") in ("queued", "running"):
                    job = j
                    clean_id = j["job_id"]
                    break
        if job is None:
            raise FileNotFoundError(f"未找到下载任务：{job_id}")

        task = self._tasks.get(clean_id)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        if job["status"] in ("queued", "running"):
            job["status"] = "cancelled"
            job["updated_at"] = time.time()
        self._tasks.pop(clean_id, None)
        return copy.deepcopy(job)

    async def close(self) -> None:
        await asyncio.gather(*(self.cancel_download(jid) for jid in tuple(self._tasks)))
        with self._catalog_lock:
            self._invalidate_catalog()

    # ------------------------------------------------- Offline 3D Globe Style
    @staticmethod
    def _pack_source(pack, base):
        pid = pack["pack_id"]
        prefix = "mcbridge://offline-tiles" if base.startswith("mcbridge://") else f"{base.rstrip('/')}/offline/tiles"
        url = f"{prefix}/{pid}/{{z}}/{{x}}/{{y}}"
        if pack.get("content_version"):
            url += "?v=" + pack["content_version"]
        min_z = max(0, int(pack.get("min_zoom") or 0))
        max_z = max(min_z, int(pack["max_zoom"] if pack.get("max_zoom") is not None else 14))
        source = {
            "tiles": [url],
            "bounds": pack.get("bounds") or [-180.0, -85.0511, 180.0, 85.0511],
            "minzoom": min_z,
            "maxzoom": max_z,
        }
        if pack.get("is_vector"):
            source.update(type="vector", attribution=pack.get("attribution") or "© OpenStreetMap contributors")
        else:
            source.update(type="raster", tileSize=256, attribution=pack.get("attribution") or "Local Offline Raster Pack")
        return source

    def building_sources(self, base):
        """Expose only local versioned tile routes, never archive paths or saved routes."""
        return [
            self._pack_source(pack, base)
            for pack in self.list_installed_packs()
            if pack.get("status") == "ready" and pack.get("tile_count") != 0
            and pack.get("is_vector") and pack.get("has_3d_buildings")
        ]

    def build_offline_maplibre_style(
        self,
        *,
        theme_id: str = "muji_paper",
        tile_base_url: str = "/api",
        inline_natural_earth: bool = False,
    ) -> dict[str, Any]:
        """Build 100% offline MapLibre GL v5 3D Globe style:

        Tier 0 Natural Earth Museum Globe (always present, 0 network)
        + any installed/mounted MBTiles/PMTiles vector/raster packs
        + full 3D extruded buildings (``fill-extrusion``) + Simplified Chinese labels.
        """
        eff_theme = resolve_tile_theme_id(theme_id)
        pal = OFFLINE_THEME_PALETTES.get(eff_theme, OFFLINE_THEME_PALETTES["muji_paper"])
        ne = self.get_natural_earth()
        base = "mcbridge://" if tile_base_url.startswith("mcbridge://") else tile_base_url.rstrip("/")
        if base.startswith("mcbridge://"):
            glyphs_url = "mcbridge://offline-glyphs/{fontstack}/{range}.pbf"
        else:
            glyphs_url = f"{base}/offline/glyphs/{{fontstack}}/{{range}}.pbf"

        # Inline compact Natural Earth data directly when requested (guarantees 0 extra HTTP hops offline!)
        countries_fc = {"type": "FeatureCollection", "features": ne.get("features") or []}
        land_fc = ne.get("land") or countries_fc
        country_labels_fc = ne.get("country_labels") or {"type": "FeatureCollection", "features": []}
        oceans_fc = ne.get("oceans") or {"type": "FeatureCollection", "features": []}
        places_fc = ne.get("places") or {"type": "FeatureCollection", "features": []}

        sources: dict[str, Any] = {
            "ne-land": {"type": "geojson", "data": land_fc},
            "ne-countries": {"type": "geojson", "data": countries_fc},
            "ne-graticule": {"type": "geojson", "data": build_graticule_geojson()},
            "ne-oceans": {"type": "geojson", "data": oceans_fc},
            "ne-country-labels": {"type": "geojson", "data": country_labels_fc},
            "ne-places": {"type": "geojson", "data": places_fc},
        }

        tones = pal["land_tones"]
        country_color_expr = [
            "match",
            ["coalesce", ["get", "cidx"], 1],
            1, tones[0],
            2, tones[1],
            3, tones[2],
            4, tones[3],
            5, tones[4],
            6, tones[5],
            7, tones[6],
            tones[0],
        ]

        layers: list[dict[str, Any]] = [
            {
                "id": "offline-ocean-bg",
                "type": "background",
                "paint": {"background-color": pal["ocean"]},
            },
            {
                "id": "offline-bathymetry-shelf",
                "type": "line",
                "source": "ne-land",
                "paint": {
                    "line-color": pal["ocean_shelf"],
                    "line-width": ["interpolate", ["linear"], ["zoom"], 0, 4, 4, 10, 8, 16],
                    "line-blur": ["interpolate", ["linear"], ["zoom"], 0, 3, 4, 8, 8, 12],
                    "line-opacity": 0.72,
                },
            },
            {
                "id": "offline-graticule-minor",
                "type": "line",
                "source": "ne-graticule",
                "filter": ["==", ["get", "kind"], "minor"],
                "maxzoom": 9,
                "paint": {
                    "line-color": pal["graticule"],
                    "line-width": 0.75,
                    "line-opacity": ["interpolate", ["linear"], ["zoom"], 0, 0.85, 6, 0.45, 9, 0.0],
                },
            },
            {
                "id": "offline-graticule-major",
                "type": "line",
                "source": "ne-graticule",
                "filter": ["==", ["get", "kind"], "major"],
                "maxzoom": 9,
                "paint": {
                    "line-color": pal["graticule_major"],
                    "line-width": 1.0,
                    "line-dasharray": [4, 3],
                    "line-opacity": ["interpolate", ["linear"], ["zoom"], 0, 0.9, 6, 0.5, 9, 0.0],
                },
            },
            {
                "id": "offline-countries-fill",
                "type": "fill",
                "source": "ne-countries",
                "paint": {
                    "fill-color": country_color_expr,
                    "fill-opacity": 0.98,
                },
            },
            {
                "id": "offline-countries-border",
                "type": "line",
                "source": "ne-countries",
                "paint": {
                    "line-color": pal["border"],
                    "line-width": ["interpolate", ["linear"], ["zoom"], 0, 0.55, 4, 1.0, 8, 1.4],
                    "line-opacity": 0.78,
                },
            },
            {
                "id": "offline-coastline-stroke",
                "type": "line",
                "source": "ne-land",
                "paint": {
                    "line-color": pal["coast"],
                    "line-width": ["interpolate", ["linear"], ["zoom"], 0, 0.85, 4, 1.35, 8, 1.7],
                    "line-opacity": 0.92,
                },
            },
        ]

        # Layer installed & mounted offline MBTiles / PMTiles packs seamlessly on top!
        installed = [p for p in self.list_installed_packs() if p.get("status") == "ready"]
        # Sort so broader/global packs render first and higher-detail city packs layer cleanly on top
        installed.sort(key=lambda p: (int(p.get("max_zoom") or 0), -int(p.get("size_bytes") or 0)))

        has_3d_buildings = False
        pack_max_zoom = 10.0
        zh_expr = _build_zh_label_expr()

        for idx, pack in enumerate(installed):
            if pack.get("tile_count") == 0:
                continue
            src_id = f"offline-pack-{idx}"
            source = sources[src_id] = self._pack_source(pack, base)
            min_z, max_z = source["minzoom"], source["maxzoom"]
            pack_max_zoom = max(pack_max_zoom, float(min(19.5, max_z + 5.0)))

            if pack.get("is_vector"):
                layers.extend([
                    {
                        "id": f"{src_id}-landuse",
                        "type": "fill",
                        "source": src_id,
                        "source-layer": "landuse",
                        "minzoom": max(min_z, 5),
                        "paint": {"fill-color": pal["land_tones"][1], "fill-opacity": 0.72},
                    },
                    {
                        "id": f"{src_id}-park",
                        "type": "fill",
                        "source": src_id,
                        "source-layer": "park",
                        "minzoom": max(min_z, 6),
                        "paint": {"fill-color": pal["park"], "fill-opacity": 0.8},
                    },
                    {
                        "id": f"{src_id}-water",
                        "type": "fill",
                        "source": src_id,
                        "source-layer": "water",
                        "minzoom": min_z,
                        "paint": {"fill-color": pal["water"], "fill-opacity": 0.95},
                    },
                    {
                        "id": f"{src_id}-waterway",
                        "type": "line",
                        "source": src_id,
                        "source-layer": "waterway",
                        "minzoom": max(min_z, 8),
                        "paint": {
                            "line-color": pal["water"],
                            "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.8, 14, 3.0],
                        },
                    },
                    {
                        "id": f"{src_id}-boundary",
                        "type": "line",
                        "source": src_id,
                        "source-layer": "boundary",
                        "minzoom": min_z,
                        "paint": {
                            "line-color": pal["border"],
                            "line-width": ["interpolate", ["linear"], ["zoom"], 2, 0.7, 10, 1.5],
                            "line-opacity": 0.75,
                        },
                    },
                    {
                        "id": f"{src_id}-road-minor",
                        "type": "line",
                        "source": src_id,
                        "source-layer": "transportation",
                        "minzoom": max(min_z, 11),
                        "filter": ["in", ["get", "class"], ["literal", ["minor", "service", "track", "path"]]],
                        "layout": {"line-cap": "round", "line-join": "round"},
                        "paint": {
                            "line-color": pal["road_minor"],
                            "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 11, 0.7, 16, 4.5],
                        },
                    },
                    {
                        "id": f"{src_id}-road-major",
                        "type": "line",
                        "source": src_id,
                        "source-layer": "transportation",
                        "minzoom": max(min_z, 7),
                        "filter": ["in", ["get", "class"], ["literal", ["primary", "secondary", "tertiary", "trunk"]]],
                        "layout": {"line-cap": "round", "line-join": "round"},
                        "paint": {
                            "line-color": pal["road_major"],
                            "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 7, 0.7, 15, 6.0],
                        },
                    },
                    {
                        "id": f"{src_id}-road-motorway",
                        "type": "line",
                        "source": src_id,
                        "source-layer": "transportation",
                        "minzoom": max(min_z, 5),
                        "filter": ["==", ["get", "class"], "motorway"],
                        "layout": {"line-cap": "round", "line-join": "round"},
                        "paint": {
                            "line-color": pal["road_motorway"],
                            "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], 5, 0.9, 15, 7.5],
                        },
                    },
                    {
                        "id": f"{src_id}-building-2d",
                        "type": "fill",
                        "source": src_id,
                        "source-layer": "building",
                        "minzoom": 12.2,
                        "maxzoom": 13.4,
                        "paint": {
                            "fill-color": pal["building_base"],
                            "fill-outline-color": pal["border"],
                            "fill-opacity": 0.78,
                        },
                    },
                    {
                        "id": f"{src_id}-building-3d",
                        "type": "fill-extrusion",
                        "source": src_id,
                        "source-layer": "building",
                        "minzoom": 13.5,
                        "filter": ["!=", ["get", "hide_3d"], True],
                        "paint": {
                            "fill-extrusion-color": [
                                "interpolate",
                                ["linear"],
                                ["coalesce", ["get", "render_height"], ["get", "height"], 12],
                                0, pal["building_base"],
                                28, pal["building_mid"],
                                85, pal["building_tall"],
                            ],
                            "fill-extrusion-height": [
                                "interpolate",
                                ["linear"],
                                ["zoom"],
                                13.5, 0,
                                14.5, ["coalesce", ["get", "render_height"], ["get", "height"], 12],
                            ],
                            "fill-extrusion-base": [
                                "interpolate",
                                ["linear"],
                                ["zoom"],
                                13.5, 0,
                                14.5, ["coalesce", ["get", "render_min_height"], ["get", "min_height"], 0],
                            ],
                            "fill-extrusion-opacity": 1.0,
                            "fill-extrusion-vertical-gradient": True,
                        },
                    },
                    {
                        "id": f"{src_id}-road-labels",
                        "type": "symbol",
                        "source": src_id,
                        "source-layer": "transportation_name",
                        "minzoom": 12.5,
                        "layout": {
                            "symbol-placement": "line",
                            "text-field": zh_expr,
                            "text-size": ["interpolate", ["linear"], ["zoom"], 12.5, 10, 16, 13],
                            "text-max-angle": 30,
                        },
                        "paint": {
                            "text-color": pal["label_city"],
                            "text-halo-color": pal["label_halo"],
                            "text-halo-width": 1.3,
                        },
                    },
                    {
                        "id": f"{src_id}-place-labels",
                        "type": "symbol",
                        "source": src_id,
                        "source-layer": "place",
                        "minzoom": max(min_z, 4),
                        "layout": {
                            "text-field": zh_expr,
                            "text-size": ["interpolate", ["linear"], ["zoom"], 4, 11, 12, 14],
                        },
                        "paint": {
                            "text-color": pal["label_city"],
                            "text-halo-color": pal["label_halo"],
                            "text-halo-width": 1.4,
                        },
                    },
                ])
                if max_z >= 13 or pack.get("has_3d_buildings"):
                    has_3d_buildings = True
            else:
                layers.append({
                    "id": f"{src_id}-raster",
                    "type": "raster",
                    "source": src_id,
                    "minzoom": min_z,
                    "paint": {"raster-fade-duration": 80, "raster-opacity": 0.96},
                })

        # Tier 0 Natural Earth Refined Simplified Chinese Cartographic Labels
        layers.extend([
            {
                "id": "offline-ocean-labels",
                "type": "symbol",
                "source": "ne-oceans",
                "maxzoom": 6.5,
                "layout": {
                    "text-field": ["get", "name_zh"],
                    "text-size": ["interpolate", ["linear"], ["zoom"], 1, 11, 4, 14],
                    "text-letter-spacing": 0.18,
                    "text-allow-overlap": False,
                },
                "paint": {
                    "text-color": pal["label_ocean"],
                    "text-halo-color": pal["label_halo"],
                    "text-halo-width": 1.0,
                    "text-opacity": ["interpolate", ["linear"], ["zoom"], 1, 0.85, 5.5, 0.55, 6.5, 0.0],
                },
            },
            {
                "id": "offline-country-labels",
                "type": "symbol",
                "source": "ne-country-labels",
                "minzoom": 1.5,
                "maxzoom": 8.0,
                "filter": [
                    "step",
                    ["zoom"],
                    ["<=", ["get", "tier"], 1],
                    3.0, ["<=", ["get", "tier"], 2],
                    4.5, ["<=", ["get", "tier"], 3],
                ],
                "layout": {
                    "text-field": ["get", "name_zh"],
                    "text-size": ["interpolate", ["linear"], ["zoom"], 1.5, 10, 5, 13],
                    "text-padding": 6,
                },
                "paint": {
                    "text-color": pal["label_country"],
                    "text-halo-color": pal["label_halo"],
                    "text-halo-width": 1.3,
                    "text-opacity": ["interpolate", ["linear"], ["zoom"], 1.5, 0.85, 6.5, 0.72, 8.0, 0.0],
                },
            },
            {
                "id": "offline-city-dots",
                "type": "circle",
                "source": "ne-places",
                "minzoom": 2.2,
                "maxzoom": 9.5,
                "filter": [
                    "step",
                    ["zoom"],
                    ["<=", ["get", "rank"], 1],
                    3.8, ["<=", ["get", "rank"], 2],
                    5.2, ["<=", ["get", "rank"], 3],
                ],
                "paint": {
                    "circle-radius": ["interpolate", ["linear"], ["zoom"], 2, 2.2, 6, 3.6],
                    "circle-color": pal["city_dot"],
                    "circle-stroke-color": pal["label_halo"],
                    "circle-stroke-width": 1.1,
                },
            },
            {
                "id": "offline-city-labels",
                "type": "symbol",
                "source": "ne-places",
                "minzoom": 2.4,
                "maxzoom": 9.5,
                "filter": [
                    "step",
                    ["zoom"],
                    ["<=", ["get", "rank"], 1],
                    3.8, ["<=", ["get", "rank"], 2],
                    5.2, ["<=", ["get", "rank"], 3],
                ],
                "layout": {
                    "text-field": ["get", "name_zh"],
                    "text-size": ["interpolate", ["linear"], ["zoom"], 2.4, 10, 6, 12.5],
                    "text-offset": [0, 0.85],
                    "text-anchor": "top",
                },
                "paint": {
                    "text-color": pal["label_city"],
                    "text-halo-color": pal["label_halo"],
                    "text-halo-width": 1.25,
                },
            },
        ])

        # v3.2.0: if any installed regional pack includes low-res Terrarium DEM tiles (z0..z10), attach offline 3D terrain!
        dem_packs = [p for p in installed if p.get("has_dem")]
        has_offline_dem = len(dem_packs) > 0
        dem_max_z = max((int(p.get("dem_max_zoom") or 0) for p in dem_packs), default=0)
        dem_min_z = min((int(p.get("dem_min_zoom") or 0) for p in dem_packs), default=0)
        if has_offline_dem:
            dem_tile_url = (
                "mcbridge://offline-dem/{z}/{x}/{y}"
                if base.startswith("mcbridge://")
                else f"{base}/offline/dem/{{z}}/{{x}}/{{y}}"
            )
            dem_tile_url += "?v=" + self._dem_version(dem_packs)
            sources["world-terrain-dem"] = {
                "type": "raster-dem",
                "tiles": [dem_tile_url],
                "tileSize": 256,
                "encoding": "terrarium",
                "minzoom": max(0, min(dem_min_z, dem_max_z, OFFLINE_DEM_MAX_ZOOM)),
                "maxzoom": min(OFFLINE_DEM_MAX_ZOOM, max(0, dem_max_z)),
                "attribution": "Elevation © Mapzen / AWS Open Data (Offline Bundled Terrarium)",
            }

        return {
            "version": 8,
            "name": f"MapCompanion Offline Museum Globe · {theme_id}",
            "metadata": {
                "mc_style_mode": "offline_globe",
                "mc_offline": True,
                "mc_max_zoom": pack_max_zoom,
                "mc_has_3d_buildings": has_3d_buildings,
                "mc_has_terrain": has_offline_dem,
                "mc_dem_max_zoom": dem_max_z,
                "mc_installed_packs": len(installed),
                "mc_natural_earth_license": "Public Domain (CC0)",
            },
            "projection": {"type": "globe"},
            "glyphs": glyphs_url,
            "sky": {
                "sky-color": pal["sky"],
                "horizon-color": pal["horizon"],
                "fog-color": pal["fog"],
                "sky-horizon-blend": 0.45,
                "horizon-fog-blend": 0.55,
                "fog-ground-blend": 0.50,
                "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 0.85, 5, 0.65, 8, 0.0],
            },
            "light": {
                "anchor": "viewport",
                "color": "#a8c7f5" if pal["is_dark"] else "#faf4e8",
                "intensity": 0.28 if pal["is_dark"] else 0.34,
                "position": [1.2, 210, 44],
            },
            "sources": sources,
            "layers": layers,
        }


# Minimal valid empty Mapbox/MapLibre Fontstack Glyph PBF (1 empty Fontstack message; prevents
# network errors offline while MapLibre renders CJK seamlessly via localIdeographFontFamily!)
EMPTY_GLYPH_PBF = b"\x0a\x00"
