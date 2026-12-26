"""Unified Expansion Pack Hub for astrbot_plugin_map_companion.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.

Stores all installed optional expansion packs cleanly in
``<data_dir>/packs/<pack_id>/`` — physically isolated from ``world.sqlite3``
so 1-click install/uninstall NEVER touches user worlds or saved state.

Security & Reliability Guarantees:
* Strict ``pack_id`` allowlist & path-traversal / symlink-escape rejection.
* Mandatory SHA-256 verification before atomic staging swap
  (``__staging_<nonce>`` -> ``os.replace``).
* Strict Zip-Slip & Zip-Bomb rejection (absolute paths, ``..``, NUL, Unix
  symlinks, uncompressed byte & file-count ceilings).
* RFC 7233 HTTP ``Range`` pause/resume on ``.zip.part`` with 3-tier China-friendly
  source resolution: configured proxy -> China-friendly mirror -> 100% air-gapped
  manual ``.zip`` drag-and-drop import.
* Bridges ``pack_offline_geo_hd_v1`` cleanly to :class:`core.offline_packs.OfflinePackManager`.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import diagnostics
from .offline_geocoder import GEOCODER_PACK_ID, OfflineGeocoderPack
from .proxy_config import DEFAULT_USER_AGENT, get_configured_proxy, validate_public_http_url

PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
MAX_IMPORT_ZIP_BYTES = 512 * 1024 * 1024  # 512 MiB
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024  # 1 GiB anti-zip-bomb ceiling
MAX_ARCHIVE_FILES = 12000
CHUNK_SIZE = 128 * 1024

PACK_META_FILENAME = ".pack_meta.json"
DOWNLOADS_DIRNAME = ".downloads"

_ALLOWED_DOWNLOAD_SCHEMES: frozenset[str] = frozenset({"https", "http"})
DEFAULT_CHINA_MIRROR_PREFIXES: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
)


def build_china_mirror_urls(
    origin_url: str,
    *,
    prefixes: tuple[str, ...] = DEFAULT_CHINA_MIRROR_PREFIXES,
) -> tuple[str, ...]:
    """Generate ordered China-friendly multi-mirror failover URLs for a GitHub release asset."""
    clean_origin = str(origin_url or "").strip()
    if not clean_origin:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for pref in prefixes:
        p = str(pref or "").strip()
        if not p:
            continue
        if not p.endswith("/"):
            p += "/"
        candidate = f"{p}{clean_origin}"
        if candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class ExpansionPackSpec:
    pack_id: str
    name: str
    tagline: str
    description: str
    version: str
    category: str
    size_mb: int
    capabilities: tuple[str, ...]
    license: str
    spdx: str
    notices: tuple[dict[str, str], ...]
    proxy_url_template: str
    mirror_url_template: str
    mirror_url_templates: tuple[str, ...] = ()
    expected_sha256: str = ""
    bridges_offline_packs: bool = False

    def resolved_mirror_urls(self) -> tuple[str, ...]:
        urls: list[str] = []
        seen: set[str] = set()
        for raw in (*self.mirror_url_templates, self.mirror_url_template, *build_china_mirror_urls(self.proxy_url_template)):
            u = str(raw or "").strip()
            if u and u not in seen:
                seen.add(u)
                urls.append(u)
        return tuple(urls)

    def to_catalog_dict(self) -> dict[str, Any]:
        mirrors = self.resolved_mirror_urls()
        return {
            "pack_id": self.pack_id,
            "name": self.name,
            "tagline": self.tagline,
            "description": self.description,
            "version": self.version,
            "category": self.category,
            "size_mb": self.size_mb,
            "size_label": f"约 {self.size_mb} MB",
            "capabilities": list(self.capabilities),
            "license": self.license,
            "spdx": self.spdx,
            "notices": [dict(n) for n in self.notices],
            "expected_sha256": self.expected_sha256,
            "bridges_offline_packs": self.bridges_offline_packs,
            "mirror_urls": list(mirrors),
            "sources": [
                {
                    "tier": "proxy",
                    "label": "官方源 / 系统代理加速",
                    "url": self.proxy_url_template,
                },
                *[
                    {
                        "tier": "mirror" if idx == 0 else f"mirror_{idx + 1}",
                        "label": "国内镜像加速源" if idx == 0 else f"国内备用镜像源 #{idx + 1}",
                        "url": m_url,
                    }
                    for idx, m_url in enumerate(mirrors)
                ],
                {
                    "tier": "manual_zip",
                    "label": "100% 离线手动拖入 .zip 导入",
                    "url": "",
                },
            ],
        }


EXPANSION_PACK_CATALOG: tuple[ExpansionPackSpec, ...] = (
    ExpansionPackSpec(
        pack_id="pack_offline_geo_hd_v1",
        name="离线高清地球地形与城市 3D 建筑包",
        tagline="与现有离线地图包引擎直连 · PMTiles / MBTiles / DEM 地形",
        description=(
            "无缝桥接内置四层离线地球引擎（offline_packs）：支持高程山脉 Terrarium DEM、"
            "Natural Earth 1:10m 全球岸线河流与城市矢量，断网环境下依然可流畅俯仰漫游全球城市。"
        ),
        version="1.0.0",
        category="geo",
        size_mb=13,
        capabilities=(
            "offline_geo_hd_terrain",
            "offline_city_3d_buildings",
            "pmtiles_v3_streaming",
        ),
        license="BSD-3-Clause / ODbL-1.0 / CC0-1.0",
        spdx="BSD-3-Clause AND ODbL-1.0 AND CC0-1.0",
        notices=(
            {
                "name": "Natural Earth 1:10m Vector Data (nvkelso/natural-earth-vector)",
                "license": "CC0-1.0",
                "url": "https://www.naturalearthdata.com/about/terms-of-use/",
                "copyright": "Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com (CC0-1.0).",
            },
            {
                "name": "Protomaps PMTiles v3",
                "license": "BSD-3-Clause",
                "url": "https://github.com/protomaps/PMTiles",
                "copyright": "Copyright (c) Protomaps contributors",
            },
            {
                "name": "OpenFreeMap & OpenStreetMap Data",
                "license": "MIT / ODbL-1.0",
                "url": "https://openfreemap.org",
                "copyright": "© OpenFreeMap © OpenStreetMap contributors",
            },
        ),
        proxy_url_template="https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geo_hd_v1.zip",
        mirror_url_template="https://ghfast.top/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geo_hd_v1.zip",
        mirror_url_templates=(
            "https://ghfast.top/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geo_hd_v1.zip",
            "https://gh-proxy.com/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geo_hd_v1.zip",
            "https://ghproxy.net/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geo_hd_v1.zip",
        ),
        expected_sha256="dd0fb3d2bae8f401ef2bd3e5e5ab722d1a5ddc8a4cd12e51a564ff92c983f80a",
        bridges_offline_packs=True,
    ),
    ExpansionPackSpec(
        pack_id="pack_offline_geocoder_routing_v1",
        name="离线全球路网与双语地名搜索包",
        tagline="断网中英日地名检索 + 城际铁路/机场与主干道路网索引",
        description=(
            "内置轻量离线双语地名索引（基于 GeoNames CC-BY-4.0）与主要都市圈路网骨架数据，与在线 FOSSGIS OSRM / Valhalla / "
            "BRouter 路线引擎平滑互补，断网或无代理环境也能秒查地标并规划拟真通勤。"
        ),
        version="1.0.0",
        category="routing",
        size_mb=29,
        capabilities=(
            "offline_bilingual_geocoder",
            "offline_regional_routing",
        ),
        license="CC-BY-4.0 / ODbL-1.0 / MIT / CC0-1.0",
        spdx="CC-BY-4.0 AND ODbL-1.0 AND MIT AND CC0-1.0",
        notices=(
            {
                "name": "GeoNames Geographical Database (cities1000 + countryInfo)",
                "license": "CC-BY-4.0",
                "url": "https://www.geonames.org/",
                "copyright": "GeoNames (https://www.geonames.org/) — licensed under Creative Commons Attribution 4.0 International (CC BY 4.0).",
            },
            {
                "name": "FOSSGIS OSRM / Valhalla / BRouter Routing Schema",
                "license": "BSD-2-Clause / MIT",
                "url": "https://routing.openstreetmap.de",
                "copyright": "FOSSGIS e.V. & OpenStreetMap contributors",
            },
        ),
        proxy_url_template="https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geocoder_routing_v1.zip",
        mirror_url_template="https://ghfast.top/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geocoder_routing_v1.zip",
        mirror_url_templates=(
            "https://ghfast.top/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geocoder_routing_v1.zip",
            "https://gh-proxy.com/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geocoder_routing_v1.zip",
            "https://ghproxy.net/https://github.com/JosephTian876/astrbot_plugin_map_companion/releases/download/packs-v1.0.0/pack_offline_geocoder_routing_v1.zip",
        ),
        expected_sha256="0ceeca3fff816d0602da92782d18750cc7771a8dc11f2c67fd133b55364bbf44",
    ),
)

PACK_CATALOG_BY_ID: dict[str, ExpansionPackSpec] = {p.pack_id: p for p in EXPANSION_PACK_CATALOG}


def validate_pack_id(pack_id: str) -> str:
    clean = str(pack_id or "").strip()
    if not PACK_ID_RE.match(clean):
        raise ValueError(f"非法的拓展包 ID：{pack_id!r}")
    if clean not in PACK_CATALOG_BY_ID:
        raise ValueError(f"未知的拓展包：{clean!r}")
    return clean


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def _validate_zip_member_relpath(raw_name: str) -> str:
    """Strictly validate a zip member path against Zip-Slip, absolute paths, and drive escapes."""
    if "\x00" in raw_name:
        raise ValueError("压缩包内包含非法空字节路径")
    norm = raw_name.replace("\\", "/")
    if norm.startswith("/") or norm.startswith("~") or re.match(r"^[A-Za-z]:", norm):
        raise ValueError(f"安全拦截：压缩包包含绝对路径或盘符逃逸 ({raw_name!r})")
    parts = [p for p in norm.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError(f"安全拦截：检测到 Zip-Slip 路径穿越 ({raw_name!r})")
    return "/".join(parts)


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _dir_size_and_files(root: Path) -> tuple[int, int]:
    total = 0
    count = 0
    if not root.exists():
        return 0, 0
    for p in root.rglob("*"):
        if p.is_file() and p.name != PACK_META_FILENAME:
            try:
                total += p.stat().st_size
                count += 1
            except OSError:
                continue
    return total, count


def _single_writer(operation):
    """Serialize mutations of one pack while allowing independent packs to proceed."""
    @wraps(operation)
    def guarded(self, pack_id, *args, **kwargs):
        clean = validate_pack_id(pack_id)
        with self._lock:
            ctrl = self._job_controls.get(clean)
            if self._closing and not ctrl:
                raise ValueError("拓展包服务已停止，请稍后重试。")
            if clean in self._writers or (ctrl and ctrl["cancel"] is not kwargs.get("cancel_event")):
                raise ValueError("拓展包正在处理，请待当前任务结束后重试。")
            self._writers.add(clean)
            self._idle.clear()
        try:
            return operation(self, clean, *args, **kwargs)
        finally:
            with self._lock:
                self._writers.discard(clean)
                if not self._writers:
                    self._idle.set()
    return guarded


def _open_range(opener, request, partial, digest):
    """Accept an unsatisfied range only for a complete, verified local copy."""
    try:
        return opener.open(request, timeout=20.0)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code != 416 or not request.has_header("Range"):
            raise
    if partial.stat().st_size <= MAX_IMPORT_ZIP_BYTES and compute_sha256_file(partial) == digest:
        return nullcontext(None)
    request.remove_header("Range")
    return opener.open(request, timeout=20.0)


def _response_extent(resp, existing):
    """Validate response offsets before opening or modifying a partial archive."""
    status = int(getattr(resp, "status", 200) or 200)
    size = int(resp.headers.get("Content-Length") or 0)
    if status == 206:
        interval = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("Content-Range") or "")
        if not interval:
            raise ValueError("续传响应缺少分段范围，已保留暂存包。")
        start, end, total = map(int, interval.groups())
        if start != existing or end < start or end + 1 != total or (size and size != total - start):
            raise ValueError("续传范围不一致，已保留暂存包。")
    elif status == 200:
        existing, total = 0, size
    else:
        raise ValueError("下载响应异常，已保留暂存包。")
    if not 0 <= total <= MAX_IMPORT_ZIP_BYTES:
        raise ValueError("拓展包体积超过允许范围。")
    return existing, total


class _StopDownload(Exception):
    pass


class ExpansionPackHub:
    """Pure-core expansion pack catalog, resumable Range downloader, offline importer & file server."""

    def __init__(
        self,
        *,
        data_dir: str | Path,
        config: Mapping[str, Any] | None = None,
        offline_packs: Any = None,
        geocoder: OfflineGeocoderPack | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.packs_dir = (self.data_dir / "packs").resolve()
        self.downloads_dir = (self.packs_dir / DOWNLOADS_DIRNAME).resolve()
        self.packs_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.config = config if isinstance(config, Mapping) else {}
        self.offline_packs = offline_packs
        self._geocoder = geocoder

        self._lock = threading.RLock()
        self._publish_lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._job_controls: dict[str, dict[str, Any]] = {}
        self._writers: set[str] = set()
        self._idle = threading.Event()
        self._idle.set()
        self._closing = False

    def _pack_dir(self, pack_id: str) -> Path:
        clean = validate_pack_id(pack_id)
        expected = self.packs_dir / clean
        target = expected.resolve()
        if target.parent != self.packs_dir or target != expected:
            raise ValueError("拓展包路径越界")
        return target

    def _part_path(self, pack_id: str, sha: str = "") -> Path:
        clean = validate_pack_id(pack_id)
        digest = sha or PACK_CATALOG_BY_ID[clean].expected_sha256
        if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
            raise ValueError("缺少暂存包版本信息。")
        # A digest identifies the same archive across approved mirrors. Legacy
        # files without a digest stay untouched, including on a manual import.
        path = self.downloads_dir / f"{clean}.{digest}.zip.part"
        if path.resolve() != path or path.is_symlink():
            raise ValueError("拓展包暂存路径异常，已保留原文件。")
        return path

    def _partial_size(self, pack_id: str, sha: str = "") -> int:
        try:
            return self._part_path(pack_id, sha).stat().st_size
        except (FileNotFoundError, ValueError):
            return 0

    def _read_pack_meta(self, pack_id: str) -> dict[str, Any] | None:
        pdir = self._pack_dir(pack_id)
        if not pdir.is_dir():
            return None
        meta_path = pdir / PACK_META_FILENAME
        if meta_path.is_file():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        size_bytes, file_count = _dir_size_and_files(pdir)
        return {
            "pack_id": pack_id,
            "version": PACK_CATALOG_BY_ID[pack_id].version,
            "installed_at": "",
            "sha256": "",
            "source_tier": "manual_zip",
            "size_bytes": size_bytes,
            "file_count": file_count,
        }

    def _offline_packs_bridge_summary(self) -> dict[str, Any]:
        if self.offline_packs is None:
            return {"connected": False, "installed_packs": 0, "total_bytes": 0}
        try:
            st = self.offline_packs.list_status()
            packs = st.get("packs") or []
            installed = [p for p in packs if isinstance(p, dict) and p.get("status") == "ready"]
            total = sum(int(p.get("size_bytes") or 0) for p in installed)
            return {
                "connected": True,
                "installed_packs": len(installed),
                "terrain": any(p.get("has_dem") and p.get("dem_tile_count") for p in installed),
                "pmtiles": any(p.get("kind") == "pmtiles" and p.get("tile_count") != 0 for p in installed),
                "buildings": any(p.get("has_3d_buildings") and p.get("tile_count") != 0 for p in installed),
                "cached_routes": any(p.get("cached_route_count", 0) for p in installed),
                "total_bytes": total,
                "storage_dir": str(st.get("storage_dir") or ""),
            }
        except Exception as exc:
            diagnostics.logger.debug("Offline packs bridge summary skipped: %s", type(exc).__name__)
            return {"connected": False, "installed_packs": 0, "total_bytes": 0}

    def resolve_source_tiers(self, pack_id: str, custom_url: str = "") -> list[dict[str, str]]:
        """Return ordered multi-mirror China-friendly download failover chain (no single mirror SPOF)."""
        spec = PACK_CATALOG_BY_ID[validate_pack_id(pack_id)]
        proxy_url = get_configured_proxy(self.config)
        custom_prefixes = self.config.get("expansion_mirror_prefixes")
        mirror_urls: list[str] = []
        if isinstance(custom_prefixes, (list, tuple)) and custom_prefixes:
            mirror_urls.extend(
                build_china_mirror_urls(
                    spec.proxy_url_template,
                    prefixes=tuple(str(p) for p in custom_prefixes if str(p or "").strip()),
                )
            )
        for m_url in spec.resolved_mirror_urls():
            if m_url not in mirror_urls:
                mirror_urls.append(m_url)

        def _mirror_tiers() -> list[dict[str, str]]:
            return [
                {
                    "tier": "mirror" if idx == 0 else f"mirror_{idx + 1}",
                    "label": "国内镜像直连源" if idx == 0 else f"国内备用镜像源 #{idx + 1}",
                    "url": m_url,
                    "proxy": "",
                }
                for idx, m_url in enumerate(mirror_urls)
            ]

        tiers: list[dict[str, str]] = []
        if custom_url:
            tiers.append({"tier": "custom", "label": "指定下载源", "url": custom_url, "proxy": proxy_url})
        if proxy_url:
            tiers.append({"tier": "proxy", "label": "系统代理加速官方源", "url": spec.proxy_url_template, "proxy": proxy_url})
            tiers.extend(_mirror_tiers())
        else:
            tiers.extend(_mirror_tiers())
            tiers.append({"tier": "proxy", "label": "官方源直连", "url": spec.proxy_url_template, "proxy": ""})
        tiers.append({"tier": "manual_zip", "label": "100% 离线手动拖入 .zip 导入", "url": "", "proxy": ""})
        return tiers

    def _readiness(self, pack_id: str, installed: bool) -> dict[str, Any]:
        """Report only data that can be consumed by an installed reader."""
        ready = False
        reason = "not_installed"
        if installed and pack_id == GEOCODER_PACK_ID:
            reader = self._geocoder or OfflineGeocoderPack(self.packs_dir)
            try:
                ready = reader.is_available()
            finally:
                if self._geocoder is None:
                    reader.close()
            reason = "" if ready else "missing_or_invalid_geocoder"
        elif installed:
            info = self.offline_packs.get_hd_geo_pack_info() if self.offline_packs else {}
            ready = bool(info.get("layers"))
            reason = "" if ready else "missing_or_invalid_hd_layers"
        return {"usable": ready, "unavailable_reason": reason}

    def list_catalog(self) -> dict[str, Any]:
        """List all 5 AAA packs with live install state, resumable .part progress, and disk stats."""
        offline_summary = self._offline_packs_bridge_summary()
        proxy_configured = bool(get_configured_proxy(self.config))
        packs_out: list[dict[str, Any]] = []
        total_installed_bytes = 0
        installed_count = 0

        with self._lock:
            jobs_snapshot = {k: dict(v) for k, v in self._jobs.items()}

        for spec in EXPANSION_PACK_CATALOG:
            item = spec.to_catalog_dict()
            meta = self._read_pack_meta(spec.pack_id)
            job = jobs_snapshot.get(spec.pack_id)
            part_bytes = self._partial_size(spec.pack_id, (job or {}).get("sha256", ""))

            installed = meta is not None
            if installed:
                installed_count += 1
                sz = int(meta.get("size_bytes") or 0)
                total_installed_bytes += sz
            else:
                sz = 0

            item.update(
                {
                    "installed": installed,
                    **self._readiness(spec.pack_id, installed),
                    "installed_version": str((meta or {}).get("version") or ""),
                    "installed_at": str((meta or {}).get("installed_at") or ""),
                    "installed_sha256": str((meta or {}).get("sha256") or ""),
                    "installed_source_tier": str((meta or {}).get("source_tier") or ""),
                    "installed_size_bytes": sz,
                    "installed_file_count": int((meta or {}).get("file_count") or 0),
                    "partial_bytes": part_bytes,
                    "can_resume": part_bytes > 0 and (not job or job["state"] in ("paused", "error")),
                    "job": job,
                    "resolved_tiers": [
                        {"tier": source["tier"], "label": source["label"], "uses_proxy": bool(source["proxy"])}
                        for source in self.resolve_source_tiers(spec.pack_id)
                    ],
                }
            )
            if spec.bridges_offline_packs:
                item["offline_packs_bridge"] = offline_summary
            packs_out.append(item)

        return {
            "packs_dir": str(self.packs_dir),
            "proxy_configured": proxy_configured,
            "installed_count": installed_count,
            "total_count": len(packs_out),
            "total_installed_bytes": total_installed_bytes,
            "offline_packs_bridge": offline_summary,
            "packs": packs_out,
        }

    def get_capabilities(self) -> dict[str, Any]:
        """Return unlocked runtime capability flags across installed packs (and offline_packs bridge)."""
        installed_ids = []
        readiness = {}
        for spec in EXPANSION_PACK_CATALOG:
            installed = self._pack_dir(spec.pack_id).is_dir()
            if installed:
                installed_ids.append(spec.pack_id)
            readiness[spec.pack_id] = self._readiness(spec.pack_id, installed)
        offline_summary = self._offline_packs_bridge_summary()
        flags = {
            "offline_bilingual_geocoder": readiness[GEOCODER_PACK_ID]["usable"],
            "offline_hd_vectors": readiness["pack_offline_geo_hd_v1"]["usable"],
            "offline_geo_hd_terrain": bool(offline_summary.get("terrain")),
            "offline_city_3d_buildings": bool(offline_summary.get("buildings")),
            "pmtiles_v3_streaming": bool(offline_summary.get("pmtiles")),
            "offline_cached_routes": bool(offline_summary.get("cached_routes")),
            "offline_route_estimates": True,
            "offline_regional_routing": False,
        }
        return {
            "pack_status": readiness,
            "installed_pack_ids": installed_ids,
            "capabilities": flags,
            "offline_packs_bridge": offline_summary,
            "packs_dir": str(self.packs_dir),
        }

    # ------------------------------------------------------------------ Atomic Verified Extract
    def _extract_zip_atomic(
        self,
        pack_id: str,
        zip_source: Path | bytes,
        *,
        expected_sha256: str = "",
        source_tier: str = "manual_zip",
        filename: str = "",
    ) -> dict[str, Any]:
        clean_id = validate_pack_id(pack_id)
        spec = PACK_CATALOG_BY_ID[clean_id]

        # 1. Compute & verify SHA-256 BEFORE touching any destination directory
        if isinstance(zip_source, Path):
            actual_sha = compute_sha256_file(zip_source)
            archive_size = zip_source.stat().st_size
            archive = zip_source
        else:
            if len(zip_source) > MAX_IMPORT_ZIP_BYTES:
                raise ValueError(f"压缩包体积超过上限 ({MAX_IMPORT_ZIP_BYTES // (1024 * 1024)} MB)")
            actual_sha = compute_sha256_bytes(zip_source)
            archive_size = len(zip_source)
            archive = io.BytesIO(zip_source)

        require_sha = source_tier != "manual_zip"
        want_sha = str(expected_sha256 or (spec.expected_sha256 if require_sha else "") or "").strip().lower()
        if require_sha and not want_sha:
            raise ValueError("安全拦截：拓展包缺少 SHA-256 校验值，已拒绝在线安装")
        if want_sha and actual_sha.lower() != want_sha:
            raise ValueError(
                f"SHA-256 校验失败，已拒绝安装被篡改或损坏的拓展包（期望 {want_sha[:12]}…，实际 {actual_sha[:12]}…）"
            )

        staging_dir = (self.packs_dir / f"{clean_id}.__staging_{secrets.token_hex(6)}").resolve()
        target_dir = self._pack_dir(clean_id)
        backup_dir = (self.packs_dir / f"{clean_id}.__backup_{secrets.token_hex(4)}").resolve()

        staging_dir.mkdir(parents=True, exist_ok=False)
        extracted_files = 0
        total_header_uncompressed = 0
        total_actual_written = 0

        try:
            with zipfile.ZipFile(archive, 'r') as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ARCHIVE_FILES:
                    raise ValueError(f"压缩包内文件数超出安全上限 ({MAX_ARCHIVE_FILES})")
                if not infos:
                    raise ValueError("压缩包为空，未包含任何拓展包内容")

                for info in infos:
                    if _is_zip_symlink(info):
                        raise ValueError(f"安全拦截：拓展包内禁止包含符号链接 ({info.filename!r})")
                    rel = _validate_zip_member_relpath(info.filename)
                    if not rel or info.is_dir():
                        if rel:
                            dest_d = (staging_dir / rel).resolve()
                            if staging_dir != dest_d and staging_dir not in dest_d.parents:
                                raise ValueError("安全拦截：目录路径逃逸暂存区")
                            dest_d.mkdir(parents=True, exist_ok=True)
                        continue
                    total_header_uncompressed += max(0, int(info.file_size or 0))
                    if total_header_uncompressed > MAX_UNCOMPRESSED_BYTES:
                        raise ValueError("安全拦截：解压体积超出安全上限（疑似 Zip-Bomb）")

                    dest_file = (staging_dir / rel).resolve()
                    if staging_dir not in dest_file.parents:
                        raise ValueError(f"安全拦截：解压目标越界 ({info.filename!r})")
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, dest_file.open("wb") as dst:
                        written = 0
                        while True:
                            buf = src.read(CHUNK_SIZE)
                            if not buf:
                                break
                            written += len(buf)
                            total_actual_written += len(buf)
                            if written > MAX_UNCOMPRESSED_BYTES or total_actual_written > MAX_UNCOMPRESSED_BYTES:
                                raise ValueError("安全拦截：实际解压字节数超出安全上限（疑似 Zip-Bomb）")
                            dst.write(buf)
                    extracted_files += 1

            size_bytes, file_count = _dir_size_and_files(staging_dir)
            meta = {
                "pack_id": clean_id,
                "name": spec.name,
                "version": spec.version,
                "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "sha256": actual_sha,
                "archive_bytes": archive_size,
                "size_bytes": size_bytes,
                "file_count": file_count,
                "source_tier": source_tier,
                "source_filename": Path(filename).name if filename else "",
                "license": spec.license,
                "spdx": spec.spdx,
            }
            (staging_dir / PACK_META_FILENAME).write_text(
                json.dumps(meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            # Keep the last working copy even if the rollback rename itself fails.
            with self._publish_lock:
                with self._lock:
                    ctrl = self._job_controls.get(clean_id)
                    if ctrl:
                        if ctrl["cancel"].is_set() or ctrl["pause"].is_set():
                            raise _StopDownload()
                        ctrl["publishing"] = True
                if clean_id == GEOCODER_PACK_ID and self._geocoder is not None:
                    self._geocoder.close()
                swapped_old = target_dir.exists()
                if swapped_old:
                    os.replace(target_dir, backup_dir)
                try:
                    os.replace(staging_dir, target_dir)
                except OSError:
                    if swapped_old and not target_dir.exists():
                        os.replace(backup_dir, target_dir)
                    raise
            if swapped_old:
                shutil.rmtree(backup_dir, ignore_errors=True)

            return meta
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise

    @_single_writer
    def import_pack_zip(
        self,
        pack_id: str,
        zip_bytes: bytes,
        *,
        filename: str = "",
        expected_sha256: str = "",
        source_tier: str = "manual_zip",
    ) -> dict[str, Any]:
        """100% air-gapped manual ``.zip`` drag-and-drop import with SHA-256 & Zip-Slip guards."""
        if not zip_bytes:
            raise ValueError("上传的拓展包压缩文件为空")
        meta = self._extract_zip_atomic(
            pack_id,
            zip_bytes,
            expected_sha256=expected_sha256,
            source_tier=source_tier,
            filename=filename,
        )
        with self._lock:
            self._jobs.pop(pack_id, None)
        return {
            "ok": True,
            "pack": meta,
            "capabilities": self.get_capabilities(),
        }

    @_single_writer
    def import_pack_file(
        self,
        pack_id: str,
        zip_path: Path,
        *,
        filename: str = "",
        expected_sha256: str = "",
        source_tier: str = "manual_zip",
    ) -> dict[str, Any]:
        """Stream-friendly offline ``.zip`` import directly from a spooled file on disk (low RAM)."""
        p = Path(zip_path)
        if not p.is_file() or p.stat().st_size <= 0:
            raise ValueError("上传的拓展包压缩文件为空")
        if p.stat().st_size > MAX_IMPORT_ZIP_BYTES:
            raise ValueError(f"压缩包体积超过上限 ({MAX_IMPORT_ZIP_BYTES // (1024 * 1024)} MB)")
        meta = self._extract_zip_atomic(
            pack_id,
            p,
            expected_sha256=expected_sha256,
            source_tier=source_tier,
            filename=filename or p.name,
        )
        with self._lock:
            self._jobs.pop(pack_id, None)
        return {
            "ok": True,
            "pack": meta,
            "capabilities": self.get_capabilities(),
        }

    # ------------------------------------------------------------------ Resumable HTTP Range Download
    def _validate_download_url(self, url: str, *, allow_private: bool = False) -> str:
        clean = str(url or "").strip()
        parsed = urlparse(clean)
        if parsed.scheme.lower() not in _ALLOWED_DOWNLOAD_SCHEMES or not parsed.netloc:
            raise ValueError(f"非法的拓展包下载地址：{url!r}")
        return validate_public_http_url(clean, label="拓展包下载地址", allow_private=allow_private)

    @staticmethod
    def _download_digest(pack_id: str, source_url: str, sha: str) -> str:
        digest = str(sha or "").strip().lower()
        if not digest and not source_url:
            digest = PACK_CATALOG_BY_ID[pack_id].expected_sha256
        if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
            raise ValueError("在线下载扩展包必须提供有效的 SHA-256 校验值（sha256_required_for_online_download）。")
        return digest

    @staticmethod
    def _remove_published_partial(part_path: Path) -> None:
        try:
            part_path.unlink(missing_ok=True)
        except OSError as exc:
            diagnostics.logger.warning("Verified expansion copy retained: %s", type(exc).__name__)

    @_single_writer
    def download_pack_sync(
        self,
        pack_id: str,
        *,
        source_url: str = "",
        expected_sha256: str = "",
        pause_event: threading.Event | None = None,
        cancel_event: threading.Event | None = None,
        allow_private_urls: bool = False,
    ) -> dict[str, Any]:
        """Download a pack with HTTP ``Range`` resume onto ``.zip.part``, verify SHA-256, then atomic-swap."""
        clean_id = validate_pack_id(pack_id)
        custom_src = str(source_url or "").strip()
        if custom_src:
            # Validate custom source_url eagerly BEFORE mutating state or contacting network
            self._validate_download_url(custom_src, allow_private=allow_private_urls)
        expected_sha256 = self._download_digest(clean_id, custom_src, expected_sha256)
        tiers = self.resolve_source_tiers(clean_id, custom_url=custom_src)
        candidates = [t for t in tiers if t.get("url")]
        if not candidates:
            raise RuntimeError("当前无可用的在线下载源，请直接拖入离线 .zip 文件完成安装。")

        part_path = self._part_path(clean_id, expected_sha256)
        part_path.parent.mkdir(parents=True, exist_ok=True)
        last_error = ""

        hub_self = self

        class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
                hub_self._validate_download_url(str(newurl or ""), allow_private=allow_private_urls)
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        def stopped():
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            if pause_event is not None and pause_event.is_set():
                return "paused"
            return ""

        def finish_stop(state):
            if state == "cancelled":
                part_path.unlink(missing_ok=True)
            remaining = self._partial_size(clean_id, expected_sha256)
            with self._lock:
                job = self._jobs.setdefault(clean_id, {"pack_id": clean_id, "sha256": expected_sha256})
                job.update(state=state, downloaded_bytes=remaining, updated_at=time.time())
                return {"ok": state == "paused", **job}

        for tier in candidates:
            if state := stopped():
                return finish_stop(state)
            url = self._validate_download_url(tier["url"], allow_private=allow_private_urls)
            proxy = str(tier.get("proxy") or "").strip()
            existing = part_path.stat().st_size if part_path.is_file() else 0

            with self._lock:
                self._jobs[clean_id] = {
                    "pack_id": clean_id,
                    "state": "downloading",
                    "sha256": expected_sha256,
                    "source_tier": tier["tier"],
                    "source_label": tier["label"],
                    "downloaded_bytes": existing,
                    "total_bytes": 0,
                    "percent": 0.0,
                    "resumed_from_bytes": existing,
                    "error": "",
                    "updated_at": time.time(),
                }

            headers = {"User-Agent": DEFAULT_USER_AGENT}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"

            handlers: list[Any] = [_SafeRedirectHandler()]
            if proxy and proxy.lower().startswith(("http://", "https://")):
                handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            else:
                handlers.append(urllib.request.ProxyHandler({}))
            opener = urllib.request.build_opener(*handlers)
            req = urllib.request.Request(url, headers=headers, method="GET")

            spare = None
            try:
                source = part_path
                with _open_range(opener, req, part_path, expected_sha256) as resp:
                    if resp is None:
                        downloaded = total_bytes = existing
                    else:
                        offset = existing if req.has_header("Range") else 0
                        offset, total_bytes = _response_extent(resp, offset)
                        if existing and not offset:
                            # Some servers ignore Range. Never truncate the previous
                            # partial until the fresh response has passed verification.
                            with tempfile.NamedTemporaryFile(dir=self.downloads_dir, delete=False) as tmp:
                                spare = source = Path(tmp.name)
                        existing = downloaded = offset
                        with source.open("ab" if offset else "wb") as fh:
                            while not stopped():
                                chunk = resp.read(CHUNK_SIZE)
                                if not chunk or stopped():
                                    break
                                if downloaded + len(chunk) > (total_bytes or MAX_IMPORT_ZIP_BYTES):
                                    raise ValueError("下载体积超出预期上限")
                                fh.write(chunk)
                                downloaded += len(chunk)
                                with self._lock:
                                    self._jobs[clean_id].update(
                                        downloaded_bytes=downloaded,
                                        total_bytes=total_bytes,
                                        percent=round(downloaded / total_bytes * 100, 1) if total_bytes else 0,
                                        updated_at=time.time(),
                                    )
                if state := stopped():
                    return finish_stop(state)
                if total_bytes and downloaded != total_bytes:
                    raise ValueError("拓展包未完整下载，已保留可续传部分。")
                with self._lock:
                    self._jobs[clean_id]["state"] = "verifying"
                meta = self._extract_zip_atomic(
                    clean_id, source, expected_sha256=expected_sha256,
                    source_tier=tier["tier"], filename=f"{clean_id}.zip",
                )
                self._remove_published_partial(part_path)
                with self._lock:
                    self._jobs[clean_id].update(
                        state="installed", percent=100.0, downloaded_bytes=downloaded,
                        resumed_from_bytes=existing, total_bytes=downloaded, updated_at=time.time(),
                    )
                return {
                    "ok": True,
                    "state": "installed",
                    "pack": meta,
                    "resumed_from_bytes": existing,
                    "capabilities": self.get_capabilities(),
                }
            except urllib.error.HTTPError as exc:
                exc.close()
                last_error = f"{tier['label']} 返回 HTTP {exc.code}"
            except _StopDownload:
                return finish_stop(stopped() or "paused")
            except ValueError:
                with self._lock:
                    self._jobs[clean_id].update(state="error", updated_at=time.time())
                raise
            except Exception as exc:
                last_error = f"{tier['label']} 下载失败（{type(exc).__name__}）"
            finally:
                if spare is not None:
                    self._remove_published_partial(spare)

        with self._lock:
            self._jobs[clean_id] = {
                "pack_id": clean_id,
                "state": "error",
                "sha256": expected_sha256,
                "error": last_error or "所有在线下载源均不可达，可切换手动拖入 .zip 离线安装。",
                "updated_at": time.time(),
            }
        raise RuntimeError(self._jobs[clean_id]["error"])

    async def start_download(
        self,
        pack_id: str,
        *,
        source_url: str = "",
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        """Start or resume a background download job for ``pack_id``."""
        clean_id = validate_pack_id(pack_id)
        if str(source_url or "").strip():
            # Reject invalid custom URLs before publication, without resolving DNS on the loop.
            await asyncio.to_thread(self._validate_download_url, source_url, allow_private=False)
        digest = self._download_digest(clean_id, str(source_url or "").strip(), expected_sha256)
        partial_bytes = await asyncio.to_thread(self._partial_size, clean_id, digest)
        pause_ev = threading.Event()
        cancel_ev = threading.Event()
        with self._lock:
            if self._closing:
                raise ValueError("拓展包服务正在停止，请稍后重试。")
            existing_ctrl = self._job_controls.get(clean_id)
            if existing_ctrl and existing_ctrl.get("task") and not existing_ctrl["task"].done():
                return {"ok": True, "already_running": True, "job": dict(self._jobs.get(clean_id) or {})}
            if clean_id in self._writers:
                raise ValueError("拓展包正在处理，请稍后重试。")
            self._jobs[clean_id] = {
                "pack_id": clean_id,
                "state": "queued",
                "sha256": digest,
                "downloaded_bytes": partial_bytes,
                "total_bytes": 0,
                "percent": 0.0,
                "error": "",
                "updated_at": time.time(),
            }
            task = asyncio.create_task(self._run_download(
                clean_id, source_url=source_url, expected_sha256=digest,
                pause_event=pause_ev, cancel_event=cancel_ev,
            ))
            self._job_controls[clean_id] = {"pause": pause_ev, "cancel": cancel_ev, "task": task}
        return {"ok": True, "job": dict(self._jobs[clean_id])}

    async def _run_download(self, pack_id, **options):
        """Keep the worker registered until the blocking thread has actually returned."""
        worker = asyncio.create_task(asyncio.to_thread(self.download_pack_sync, pack_id, **options))
        state = "error"
        try:
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    options["pause_event"].set()
            state = worker.result()["state"]
        except _StopDownload:
            state = "cancelled" if options["cancel_event"].is_set() else "paused"
        except Exception as exc:
            diagnostics.logger.warning("Expansion job failed: %s", type(exc).__name__)
        finally:
            if state != "installed" and options["cancel_event"].is_set():
                try:
                    part = self._part_path(pack_id, options["expected_sha256"])
                    await asyncio.to_thread(part.unlink, missing_ok=True)
                    state = "cancelled"
                except (ValueError, OSError):
                    state = "error"
            with self._lock:
                self._jobs[pack_id].update(
                    state=state, updated_at=time.time(),
                    error="拓展包下载或校验失败，请检查来源、文件和磁盘空间。" if state == "error" else "",
                )
                self._job_controls.pop(pack_id, None)

    def _request_stop(self, pack_id: str, action: str) -> dict[str, Any]:
        clean = validate_pack_id(pack_id)
        with self._lock:
            ctrl = self._job_controls.get(clean)
            job = self._jobs.get(clean, {})
            if not ctrl and action == "cancel" and job.get("state") in ("paused", "error"):
                if clean in self._writers:
                    raise ValueError("拓展包还在处理，请稍后重试。")
                if job.get("sha256"):
                    self._part_path(clean, job["sha256"]).unlink(missing_ok=True)
                job.update(state="cancelled", updated_at=time.time())
            if ctrl and not ctrl.get("publishing"):
                ctrl[action].set()
                job["state"] = "cancelling" if ctrl["cancel"].is_set() else "pausing"
            return {
                "ok": True, "pack_id": clean, "job": dict(job),
                "pending": bool(ctrl), "cancelled": job.get("state") == "cancelled",
            }

    def pause_download(self, pack_id: str) -> dict[str, Any]:
        return self._request_stop(pack_id, "pause")

    def cancel_download(self, pack_id: str) -> dict[str, Any]:
        return self._request_stop(pack_id, "cancel")

    async def close(self) -> None:
        with self._lock:
            self._closing = True
            tasks = []
            for ctrl in self._job_controls.values():
                ctrl["pause"].set()
                tasks.append(ctrl["task"])
        if tasks:
            await asyncio.shield(asyncio.gather(*tasks, return_exceptions=True))
        if not self._idle.is_set():
            await asyncio.to_thread(self._idle.wait)

    def resume(self) -> None:
        with self._lock:
            if self._closing and (self._writers or self._job_controls):
                raise ValueError("拓展包服务还在停止中，请稍后重试。")
            self._closing = False

    @_single_writer
    def uninstall_pack(self, pack_id: str) -> dict[str, Any]:
        """1-click safe uninstall reclaiming 100% of pack disk space without touching world.sqlite3 or custom_avatars/."""
        clean_id = validate_pack_id(pack_id)
        with self._lock:
            self._jobs.pop(clean_id, None)
        if clean_id == GEOCODER_PACK_ID and self._geocoder is not None:
            self._geocoder.close()
        target_dir = self._pack_dir(clean_id)
        reclaimed = 0
        existed = target_dir.is_dir()
        if existed:
            for p in target_dir.rglob("*"):
                if p.is_file():
                    try:
                        reclaimed += p.stat().st_size
                    except OSError:
                        pass
            shutil.rmtree(target_dir)
        return {
            "ok": True,
            "pack_id": clean_id,
            "uninstalled": existed,
            "reclaimed_bytes": reclaimed,
            "capabilities": self.get_capabilities(),
        }

    def resolve_pack_file(self, pack_id: str, relpath: str) -> tuple[Path, str, str]:
        """Safely resolve a file inside an installed pack for HTTP serving with ETag + traversal guard."""
        clean_id = validate_pack_id(pack_id)
        pdir = self._pack_dir(clean_id)
        if not pdir.is_dir():
            raise FileNotFoundError(f"拓展包 {clean_id} 尚未安装")
        norm = _validate_zip_member_relpath(str(relpath or "").lstrip("/"))
        if not norm or norm == PACK_META_FILENAME:
            raise FileNotFoundError("文件不存在")
        candidate = (pdir / norm).resolve()
        if pdir not in candidate.parents or not candidate.is_file():
            raise PermissionError("路径越界或文件不存在")
        ext = candidate.suffix.lower()
        mime_map = {
            ".glb": "model/gltf-binary",
            ".vrm": "model/gltf-binary",
            ".vrma": "model/gltf-binary",
            ".gltf": "model/gltf+json",
            ".hdr": "image/vnd.radiance",
            ".wasm": "application/wasm",
            ".pmx": "application/octet-stream",
            ".pmd": "application/octet-stream",
            ".vmd": "application/octet-stream",
            ".ogg": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".webp": "image/webp",
        }
        ctype = mime_map.get(ext) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        st = candidate.stat()
        etag = f'"pack-{clean_id}-{st.st_size:x}-{int(st.st_mtime_ns):x}"'
        return candidate, ctype, etag
