"""4-Tier progressive geo gateway, open-tile LRU proxy with HARD TOS Guard,
MapLibre GL v5 globe style generator, Google Photorealistic 3D Tiles 3-hour
session & 800/month hard-fuse manager, and local + online POI search.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse, urlunparse
from uuid import uuid4

from . import diagnostics
from .city_seeds import CURATED_CITIES as _CANONICAL_CURATED_CITIES
from .weather_service import is_valid_timezone
from .coord_transform import checked_lat_lng, gcj02_to_wgs84, haversine_km, is_in_china_mainland, wgs84_to_gcj02
from .world_models import resolve_tile_theme_id
from .proxy_config import (
    ALLOWED_TILE_STYLE_PROXY_HOSTS,
    DEFAULT_PROXY_BYPASS_DOMAINS,
    GzipSizeLimitError,
    MAX_PROXY_DECOMPRESSED_BYTES,
    MAX_TILEJSON_DECOMPRESSED_BYTES,
    WIKIMEDIA_USER_AGENT,
    decompress_gzip_bounded,
    get_configured_proxy,
    http_get_bytes,
    is_ssrf_safe_proxy_target,
    normalize_bypass_domains,
    probe_proxy_tcp_sync,
    resolve_effective_proxy,
    validate_photorealistic_3d_config,
)
from .storage import MapStorage
from .style_optimizer import consolidate_transportation_layers
from .tile_cache import (
    DEFAULT_DISK_CACHE_MAX_MB,
    MAX_DISK_CACHE_CAP_MB,
    DiskMemoryTileCache,
    FORBIDDEN_CACHE_SUBSTRINGS,
    assert_tos_cacheable,
)
from .world_models import PlaceNode

OPENFREEMAP_LIBERTY_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty"
OPENFREEMAP_DARK_STYLE_URL = "https://tiles.openfreemap.org/styles/dark"
OPENFREEMAP_BRIGHT_STYLE_URL = "https://tiles.openfreemap.org/styles/bright"

PHOTOREALISTIC_3D_SETUP_STEPS: tuple[dict[str, str], ...] = (
    {
        "step": "1",
        "title": "申请免费额度密钥",
        "detail": "Google Cloud 地图服务每月赠送 $200 免费额度（约 1,000 次 3D 根会话），或注册 Cesium Ion 免费账号获取访问密钥。",
    },
    {
        "step": "2",
        "title": "填入插件配置并启用熔断",
        "detail": "在 AstrBot 插件配置填入 Google 3D 密钥或 Cesium Ion 访问密钥；系统内置 3 小时会话复用与 800 次/月硬熔断，绝不产生意外账单。",
    },
    {
        "step": "3",
        "title": "开启照片级 3D 实景地球",
        "detail": "商业 3D 瓦片严格遵循条款不落盘缓存，直接流式渲染照片级建筑与地貌；未配置密钥时默认零门槛使用免费卫星 + 3D 山体地形。",
    },
)


def compute_subsolar_point(now_utc: datetime | None = None) -> dict[str, Any]:
    """Compute real-time subsolar point ``(subsolar_lat, subsolar_lng)`` from UTC time.

    Uses pure J2000 solar declination & Greenwich Mean Sidereal Time math (zero deps,
    accurate to ~0.02 deg for 1950–2050).
    """
    dt = now_utc or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    jd = dt.timestamp() / 86400.0 + 2440587.5
    n = jd - 2451545.0
    mean_lon = (280.460 + 0.9856474 * n) % 360.0
    mean_anom = math.radians((357.528 + 0.9856003 * n) % 360.0)
    ecliptic_lon = math.radians(
        mean_lon + 1.915 * math.sin(mean_anom) + 0.020 * math.sin(2.0 * mean_anom)
    )
    obliquity = math.radians(23.439 - 0.0000004 * n)
    sin_dec = max(-1.0, min(1.0, math.sin(obliquity) * math.sin(ecliptic_lon)))
    dec_deg = math.degrees(math.asin(sin_dec))
    ra_deg = math.degrees(
        math.atan2(math.cos(obliquity) * math.sin(ecliptic_lon), math.cos(ecliptic_lon))
    ) % 360.0
    gmst_deg = (280.46061837 + 360.98564736629 * n) % 360.0
    subsolar_lng = ((ra_deg - gmst_deg + 180.0) % 360.0) - 180.0
    eot_deg = ((mean_lon - ra_deg + 180.0) % 360.0) - 180.0

    return {
        "subsolar_lat": round(dec_deg, 4),
        "subsolar_lng": round(subsolar_lng, 4),
        "declination_deg": round(dec_deg, 4),
        "equation_of_time_min": round(eot_deg * 4.0, 2),
        "utc_iso": dt.isoformat(timespec="seconds"),
    }


def compute_solar_elevation(
    lat: float,
    lng: float,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute solar elevation & azimuth angles at observer ``(lat, lng)``."""
    sub = compute_subsolar_point(now_utc)
    phi = math.radians(float(lat))
    delta = math.radians(sub["subsolar_lat"])
    hour_angle = math.radians(float(lng) - sub["subsolar_lng"])

    sin_alt = math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.cos(hour_angle)
    sin_alt = max(-1.0, min(1.0, sin_alt))
    alt_rad = math.asin(sin_alt)
    cos_alt = max(1e-6, math.cos(alt_rad))
    sin_az = -math.cos(delta) * math.sin(hour_angle) / cos_alt
    cos_az = (math.sin(delta) - math.sin(phi) * sin_alt) / (max(1e-6, math.cos(phi)) * cos_alt)
    az_deg = math.degrees(math.atan2(sin_az, cos_az)) % 360.0

    alt_deg = math.degrees(alt_rad)
    phase = "day" if alt_deg > 6.0 else ("twilight" if alt_deg >= -10.0 else "night")
    return {
        **sub,
        "elevation_deg": round(alt_deg, 2),
        "azimuth_deg": round(az_deg, 2),
        "phase": phase,
    }


ALLOWED_OPEN_TILE_SOURCES: dict[str, dict[str, Any]] = {
    "osm": {
        "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 18,
        "kind": "tile",
        "attribution": "© OpenStreetMap contributors",
    },
    "esri_satellite": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/jpeg",
        "use_proxy": True,
        "maxzoom": 18,
        "kind": "tile",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics",
    },
    "esri_ref_labels": {
        "url": "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 18,
        "kind": "labels",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Labels © Esri — World Boundaries and Places",
    },
    "esri_ref_transport": {
        "url": "https://services.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 18,
        "kind": "labels",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Roads © Esri — World Transportation",
    },
    "eox_sentinel2": {
        "url": "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg",
        "content_type": "image/jpeg",
        "use_proxy": True,
        "maxzoom": 14,
        "kind": "tile",
        "persist_disk": True,
        "ttl_seconds": 14 * 86400,
        "attribution": "Sentinel-2 cloudless by EOX IT Services GmbH (CC-BY-4.0)",
    },
    "nasa_black_marble": {
        "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 8,
        "kind": "tile",
        "persist_disk": True,
        "ttl_seconds": 14 * 86400,
        "attribution": "Imagery © NASA Earth Observatory / GIBS (Public Domain)",
    },
    "nasa_imerg_precip": {
        "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/IMERG_Precipitation_Rate_30min/default/default/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 6,
        "kind": "weather",
        "persist_disk": False,
        "ttl_seconds": 1200,
        "attribution": "Precipitation © NASA GPM IMERG / GIBS (Public Domain)",
    },
    "nasa_modis_clouds": {
        "url": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_Cloud_Fraction_Day/default/default/GoogleMapsCompatible_Level6/{z}/{y}/{x}.png",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 6,
        "kind": "weather",
        "persist_disk": False,
        "ttl_seconds": 6 * 3600,
        "attribution": "Clouds © NASA EOSDIS MODIS / GIBS (Public Domain)",
    },
    "aws_terrarium": {
        "url": "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 14,
        "kind": "terrain",
        "encoding": "terrarium",
        "attribution": "Elevation © Mapzen / AWS Open Data (Terrarium)",
    },
    "esri_dark_gray": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/jpeg",
        "use_proxy": True,
        "maxzoom": 16,
        "kind": "tile",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Tiles © Esri — Dark Gray Canvas",
    },
    "esri_dark_gray_ref": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/png",
        "use_proxy": True,
        "maxzoom": 16,
        "kind": "labels",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Labels © Esri — Dark Gray Reference",
    },
    "esri_street_map": {
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
        "content_type": "image/jpeg",
        "use_proxy": True,
        "maxzoom": 18,
        "kind": "tile",
        "persist_disk": False,
        "ttl_seconds": 1800,
        "attribution": "Tiles © Esri — World Street Map",
    },
    "tianditu": {
        "url": (
            "https://t0.tianditu.gov.cn/vec_w/wmts?SERVICE=WMTS&REQUEST=GetTile"
            "&VERSION=1.0.0&LAYER=vec&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles"
            "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk={tk}"
        ),
        "content_type": "image/png",
        "use_proxy": False,
        "maxzoom": 18,
        "kind": "tile",
        "attribution": "© 天地图 GS(2024)0568",
    },
}

_DEC_COORD_RE = re.compile(
    r"^\s*([+-]?\d{1,2}(?:\.\d+)?)\s*°?\s*([NnSs])?\s*[,，;\s]+\s*([+-]?\d{1,3}(?:\.\d+)?)\s*°?\s*([EeWw])?\s*$"
)
_DMS_COORD_RE = re.compile(
    r"^\s*(\d{1,2})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″\"秒]?\s*([NnSs])\s*[,，;\s]+\s*"
    r"(\d{1,3})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″\"秒]?\s*([EeWw])\s*$"
)

MAX_WIKI_SEARCH_DISTANCE_KM = 60.0
MAX_TILE_BATCH_SIZE = 16
_BATCH_TILE_PATH_RE = re.compile(r"^/api/tiles/([A-Za-z0-9_-]+)/(\d+)/(\d+)/(\d+)$")
_BATCH_PROXY_PATH_RE = re.compile(r"^/api/tile-proxy((?:@2x)?\.(?:json|png))?\?(.+)$")
_PAREN_SEGMENT_RE = re.compile(r"[（(]([^()（）]+)[)）]")
def _load_wiki_guard_config() -> tuple[frozenset[str], tuple[str, ...]]:
    """Load shared MediaWiki structural category/pageprops guard from the frontend/backend SSOT JSON."""
    ssot = Path(__file__).resolve().parent.parent / "pages" / "陪伴地图" / "js" / "wiki-guard-patterns.json"
    default_props = frozenset({"disambiguation"})
    default_cats = (
        "aviation accidents and incidents",
        "airliner accidents and incidents",
        "aviation disasters",
        "railway accidents",
        "maritime incidents",
        "航空事故",
        "空難",
        "空难",
        "消歧義",
        "消歧义",
    )
    try:
        if ssot.is_file():
            doc = json.loads(ssot.read_text(encoding="utf-8"))
            if isinstance(doc, Mapping):
                props = frozenset(
                    str(p).strip().lower()
                    for p in (doc.get("excluded_pageprops") or ())
                    if str(p).strip()
                )
                cats = tuple(
                    str(c).strip().lower()
                    for c in (doc.get("excluded_categories") or ())
                    if str(c).strip()
                )
                return props or default_props, cats or default_cats
    except Exception:
        pass
    return default_props, default_cats


_WIKI_EXCLUDED_PAGEPROPS, _WIKI_EXCLUDED_CATEGORIES = _load_wiki_guard_config()


def split_bilingual_wiki_query(raw_query: str) -> tuple[str, str]:
    """Extract both ``(zh_query, en_query)`` without destroying parenthetical English names."""
    text = str(raw_query or "").strip()
    if not text:
        return "", ""
    paren_parts = [m.group(1).strip() for m in _PAREN_SEGMENT_RE.finditer(text) if m.group(1).strip()]
    base = _PAREN_SEGMENT_RE.sub(" ", text)
    base = re.sub(r"\s+", " ", base).strip()
    en_candidates = [p for p in paren_parts if re.search(r"[A-Za-z]{2,}", p)]
    en_query = en_candidates[0] if en_candidates else ""
    has_cjk_base = bool(re.search(r"[\u3400-\u9fff]", base))
    zh_query = base if has_cjk_base else ""
    if not en_query and re.search(r"[A-Za-z]{2,}", base):
        en_query = base
    if not zh_query and base:
        zh_query = base
    return zh_query, en_query


def is_excluded_wiki_page(page: Mapping[str, Any], raw_query: str = "") -> bool:
    """Return True if MediaWiki structural metadata (pageprops / categories) marks a non-landmark page.

    Relies on MediaWiki ``pageprops`` (disambiguation) and ``categories`` rather than title keyword
    blacklists, so historic landmarks (e.g. Great Fire Monument, Battle Memorial) are never falsely dropped.
    """
    if not isinstance(page, Mapping):
        return False
    pprops = page.get("pageprops")
    if isinstance(pprops, Mapping):
        for prop_key in _WIKI_EXCLUDED_PAGEPROPS:
            if prop_key in pprops:
                return True
    cats = page.get("categories")
    if isinstance(cats, list) and cats:
        q_low = str(raw_query or "").strip().lower()
        for entry in cats:
            c_title = str(entry.get("title") if isinstance(entry, Mapping) else entry or "").strip().lower()
            if not c_title:
                continue
            for excl in _WIKI_EXCLUDED_CATEGORIES:
                if excl in c_title and (not q_low or excl not in q_low):
                    return True
    return False


def _extract_wiki_page_coords(page: Mapping[str, Any]) -> tuple[float, float] | None:
    coords = page.get("coordinates")
    if not isinstance(coords, list) or not coords:
        return None
    first = coords[0]
    if not isinstance(first, Mapping):
        return None
    try:
        return checked_lat_lng(first["lat"], first["lon"])
    except (KeyError, ValueError):
        return None


def _wiki_title_overlap_score(title: str, query: str) -> float:
    t = re.sub(r"\s*\([^)]*\)\s*", "", str(title or "")).strip().lower()
    q = re.sub(r"\s*\([^)]*\)\s*", "", str(query or "")).strip().lower()
    if not t or not q:
        return 0.0
    if t == q:
        return 100.0
    if q in t or t in q:
        shorter = min(len(t), len(q))
        longer = max(len(t), len(q), 1)
        return 45.0 + 35.0 * (shorter / longer)
    q_words = [w for w in re.split(r"[\s,·\-_/]+", q) if len(w) >= 2]
    if q_words and all(re.match(r"^[a-z0-9]+$", w) for w in q_words):
        t_words = set(w for w in re.split(r"[\s,·\-_/]+", t) if len(w) >= 2)
        overlap = sum(1 for w in q_words if w in t_words)
        return (overlap / max(1, len(q_words))) * 50.0
    q_chars = {ch for ch in q if not ch.isspace()}
    t_chars = {ch for ch in t if not ch.isspace()}
    if not q_chars:
        return 0.0
    return (len(q_chars & t_chars) / len(q_chars)) * 40.0


def select_best_wiki_page(
    pages: Mapping[str, Any],
    *,
    lat: float | None,
    lng: float | None,
    raw_query: str = "",
    target_query: str = "",
    mode: str = "search",
    max_distance_km: float = MAX_WIKI_SEARCH_DISTANCE_KM,
) -> dict[str, Any] | None:
    """Select the highest-scoring coordinate-verified Wikipedia page from a MediaWiki ``pages`` map."""
    if not isinstance(pages, Mapping) or not pages:
        return None
    has_coords = (
        lat is not None
        and lng is not None
        and math.isfinite(float(lat))
        and math.isfinite(float(lng))
    )
    best_page: dict[str, Any] | None = None
    best_score = -1e12

    for page in pages.values():
        if not isinstance(page, Mapping):
            continue
        if "missing" in page:
            continue
        title = str(page.get("title") or "").strip()
        if not title:
            continue

        if mode != "curated" and is_excluded_wiki_page(page, raw_query):
            continue

        p_coords = _extract_wiki_page_coords(page)
        dist_km: float | None = None
        if has_coords:
            if p_coords is not None:
                dist_km = haversine_km(float(lat), float(lng), p_coords[0], p_coords[1])
                if mode in ("search", "geosearch") and dist_km > float(max_distance_km):
                    continue
            elif mode == "search" or (mode == "geosearch" and "coordinates" in page):
                # Strict Haversine guard: reject missing-coord search hits when lat/lng are provided
                continue

        score = _wiki_title_overlap_score(title, target_query or raw_query)
        if dist_km is not None:
            score += max(0.0, 28.0 - dist_km * 0.45)
        elif mode == "geosearch":
            score += 10.0
        if isinstance(page.get("thumbnail"), Mapping) and page["thumbnail"].get("source"):
            score += 8.0
        extract = str(page.get("extract") or "").strip()
        if len(extract) >= 24:
            score += 4.0
        # Slight tie-breaker for MediaWiki search/geosearch rank index
        idx_val = page.get("index")
        if isinstance(idx_val, (int, float)):
            score -= float(idx_val) * 0.25

        if score > best_score:
            best_score = score
            best_page = dict(page)

    return best_page


def parse_coordinate_query(query: str) -> dict[str, Any] | None:
    """Parse direct decimal or DMS coordinate strings into a canonical WGS-84 search hit."""
    raw = str(query or "").strip()
    if not raw:
        return None
    m_dms = _DMS_COORD_RE.match(raw)
    if m_dms:
        d1, m1, s1, h1, d2, m2, s2, h2 = m_dms.groups()
        lat = float(d1) + float(m1) / 60.0 + float(s1) / 3600.0
        lng = float(d2) + float(m2) / 60.0 + float(s2) / 3600.0
        if h1.upper() == "S":
            lat = -lat
        if h2.upper() == "W":
            lng = -lng
    else:
        m_dec = _DEC_COORD_RE.match(raw)
        if not m_dec:
            return None
        lat_s, h1, lng_s, h2 = m_dec.groups()
        lat = float(lat_s)
        lng = float(lng_s)
        if h1 and h1.upper() == "S":
            lat = -abs(lat)
        elif h1 and h1.upper() == "N":
            lat = abs(lat)
        if h2 and h2.upper() == "W":
            lng = -abs(lng)
        elif h2 and h2.upper() == "E":
            lng = abs(lng)

    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    ns = "N" if lat >= 0 else "S"
    ew = "E" if lng >= 0 else "W"
    return {
        "source": "coordinates",
        "name": f"坐标 {abs(lat):.4f}°{ns}, {abs(lng):.4f}°{ew}",
        "city": "经纬度直达",
        "region": "全球坐标",
        "kind": "coordinate",
        "lat": round(lat, 6),
        "lng": round(lng, 6),
        "timezone": "UTC",
        "indoor_or_outdoor": "outdoor",
    }


# Built-in neutral curated placebook for instant offline Chinese/global POI search
CURATED_PLACEBOOK: tuple[dict[str, Any], ...] = (
    {"name": "苏黎世湖畔长廊 (Zürichsee)", "city": "苏黎世", "region": "瑞士", "kind": "park", "lat": 47.3667, "lng": 8.5450, "timezone": "Europe/Zurich", "indoor_or_outdoor": "outdoor"},
    {"name": "苏黎世老城书屋", "city": "苏黎世", "region": "瑞士", "kind": "bookstore", "lat": 47.3724, "lng": 8.5423, "timezone": "Europe/Zurich", "indoor_or_outdoor": "indoor"},
    {"name": "少女峰观景台 (Jungfraujoch)", "city": "因特拉肯", "region": "瑞士", "kind": "mountain", "lat": 46.5475, "lng": 7.9851, "timezone": "Europe/Zurich", "indoor_or_outdoor": "outdoor"},
    {"name": "富士山五合目 (Mount Fuji)", "city": "静冈", "region": "日本", "kind": "mountain", "lat": 35.3606, "lng": 138.7274, "timezone": "Asia/Tokyo", "indoor_or_outdoor": "outdoor"},
    {"name": "珠穆朗玛峰大本营 (Everest)", "city": "日喀则", "region": "中国", "kind": "mountain", "lat": 27.9881, "lng": 86.9250, "timezone": "Asia/Shanghai", "indoor_or_outdoor": "outdoor"},
    {"name": "新加坡滨海湾花园 (Marina Bay)", "city": "新加坡", "region": "新加坡", "kind": "park", "lat": 1.2816, "lng": 103.8636, "timezone": "Asia/Singapore", "indoor_or_outdoor": "outdoor"},
    {"name": "旧金山金门大桥 (Golden Gate)", "city": "旧金山", "region": "美国", "kind": "landmark", "lat": 37.8199, "lng": -122.4783, "timezone": "America/Los_Angeles", "indoor_or_outdoor": "outdoor"},
    {"name": "东京湾晴海公园 (Tokyo Bay)", "city": "东京", "region": "日本", "kind": "park", "lat": 35.6508, "lng": 139.7720, "timezone": "Asia/Tokyo", "indoor_or_outdoor": "outdoor"},
    {"name": "东京塔 (Tokyo Tower)", "city": "东京", "region": "日本", "kind": "landmark", "lat": 35.6586, "lng": 139.7454, "timezone": "Asia/Tokyo", "indoor_or_outdoor": "outdoor"},
    {"name": "京都清水寺 (Kiyomizu-dera)", "city": "京都", "region": "日本", "kind": "landmark", "lat": 34.9949, "lng": 135.7850, "timezone": "Asia/Tokyo", "indoor_or_outdoor": "outdoor"},
    {"name": "京都鸭川河畔", "city": "京都", "region": "日本", "kind": "park", "lat": 35.0085, "lng": 135.7712, "timezone": "Asia/Tokyo", "indoor_or_outdoor": "outdoor"},
    {"name": "北京国家大剧院 (Beijing)", "city": "北京", "region": "中国", "kind": "concert_hall", "lat": 39.9055, "lng": 116.3896, "timezone": "Asia/Shanghai", "indoor_or_outdoor": "indoor"},
    {"name": "上海外滩 (Shanghai Bund)", "city": "上海", "region": "中国", "kind": "landmark", "lat": 31.2400, "lng": 121.4900, "timezone": "Asia/Shanghai", "indoor_or_outdoor": "outdoor"},
    {"name": "巴黎埃菲尔铁塔 (Paris)", "city": "巴黎", "region": "法国", "kind": "landmark", "lat": 48.8584, "lng": 2.2945, "timezone": "Europe/Paris", "indoor_or_outdoor": "outdoor"},
    {"name": "布拉格查理大桥 (Prague)", "city": "布拉格", "region": "捷克", "kind": "landmark", "lat": 50.0865, "lng": 14.4114, "timezone": "Europe/Prague", "indoor_or_outdoor": "outdoor"},
    {"name": "雷克雅未克极光海岸 (Reykjavik)", "city": "雷克雅未克", "region": "冰岛", "kind": "landmark", "lat": 64.1466, "lng": -21.9426, "timezone": "Atlantic/Reykjavik", "indoor_or_outdoor": "outdoor"},
    {"name": "特罗姆瑟峡湾观景台 (Tromsø)", "city": "特罗姆瑟", "region": "挪威", "kind": "landmark", "lat": 69.6492, "lng": 18.9553, "timezone": "Europe/Oslo", "indoor_or_outdoor": "outdoor"},
    {"name": "大理洱海生态廊道", "city": "大理", "region": "中国", "kind": "park", "lat": 25.6980, "lng": 100.1670, "timezone": "Asia/Shanghai", "indoor_or_outdoor": "outdoor"},
    {"name": "悉尼歌剧院海港 (Sydney)", "city": "悉尼", "region": "澳大利亚", "kind": "concert_hall", "lat": -33.8568, "lng": 151.2153, "timezone": "Australia/Sydney", "indoor_or_outdoor": "outdoor"},
    {"name": "北冰洋 (Arctic Ocean)", "city": "北极圈", "region": "北冰洋", "kind": "ocean", "lat": 82.0, "lng": 0.0, "timezone": "UTC", "indoor_or_outdoor": "outdoor"},
    {"name": "北大西洋 (North Atlantic)", "city": "大西洋", "region": "北大西洋", "kind": "ocean", "lat": 38.0, "lng": -40.0, "timezone": "UTC", "indoor_or_outdoor": "outdoor"},
)

THEME_STYLE_TOKENS: dict[str, dict[str, str]] = {
    "muji_paper": {
        "tile_source": "osm",
        "bg": "#0b1326",
        "sky": "#b9d4ea",
        "horizon": "#f2ece0",
        "fog": "#ece5d8",
        "space": "#050a18",
        "building_base": "#e4d9c7",
        "building_mid": "#efe6d6",
        "building_tall": "#f7f0e2",
        "building_landmark": "#e6cfb3",
        "building_accent": "#9a6f45",
    },
    "courtyard_sage": {
        "tile_source": "osm",
        "bg": "#0a1718",
        "sky": "#b8d6da",
        "horizon": "#edf2ea",
        "fog": "#e4ece1",
        "space": "#061112",
        "building_base": "#dce5d9",
        "building_mid": "#e8efe5",
        "building_tall": "#f3f7f0",
        "building_landmark": "#d4dfc7",
        "building_accent": "#4a7c50",
    },
    "dusk_amber": {
        "tile_source": "osm",
        "bg": "#151020",
        "sky": "#8ea4c4",
        "horizon": "#f3c89c",
        "fog": "#ebd7c2",
        "space": "#090714",
        "building_base": "#e2cfc0",
        "building_mid": "#efd9c4",
        "building_tall": "#f8e6d0",
        "building_landmark": "#e2a87c",
        "building_accent": "#b56738",
    },
    "classical_copper": {
        "tile_source": "osm",
        "bg": "#0c1222",
        "sky": "#b9d4ea",
        "horizon": "#f2ece0",
        "fog": "#ece5d8",
        "space": "#070b16",
        "building_base": "#e4d9c7",
        "building_mid": "#efe6d6",
        "building_tall": "#f7f0e2",
        "building_landmark": "#e6cfb3",
        "building_accent": "#8d6334",
    },
    "starlight_blueprint": {
        "tile_source": "osm",
        "bg": "#060b16",
        "sky": "#071020",
        "horizon": "#182b4a",
        "fog": "#101d34",
        "space": "#030710",
        "building_base": "#1c2940",
        "building_mid": "#263957",
        "building_tall": "#38527a",
        "building_landmark": "#c99d62",
        "building_accent": "#d9aa63",
    },
}


class TileUpstreamError(RuntimeError):
    """Structured upstream tile/proxy failure carrying sanitized source & HTTP status."""

    def __init__(
        self,
        source: str,
        *,
        status_code: int = 502,
        category: str = "upstream_error",
        detail: str = "",
    ) -> None:
        self.source = str(source or "tile").strip()[:64]
        self.status_code = int(status_code or 502)
        self.category = str(category or "upstream_error").strip()[:32]
        self.detail = str(detail or "").strip()[:120]
        msg = f"Tile upstream {self.source} HTTP {self.status_code} ({self.category})"
        if self.detail:
            msg = f"{msg}: {self.detail}"
        super().__init__(msg)


def _classify_upstream_status(status: int) -> str:
    code = int(status or 0)
    if code in (204, 404):
        return "not_found"
    if code == 429:
        return "rate_limited"
    if code in (401, 403):
        return "auth_rejected"
    if 500 <= code <= 599:
        return "upstream_5xx"
    if code == 0:
        return "proxy_unreachable"
    return "upstream_error"


def _classify_network_exception(exc: BaseException) -> tuple[int, str]:
    name = type(exc).__name__.lower()
    msg = str(exc or "").lower()
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in name or "timed out" in msg:
        return 504, "timeout"
    if "proxy" in msg or "127.0.0.1" in msg or "localhost" in msg or "connect" in name or "refused" in msg:
        return 502, "proxy_unreachable"
    return 502, "upstream_network_error"


async def _empty_tile_upstream_error(source: str, status: int) -> TileUpstreamError:
    return TileUpstreamError(source, status_code=status, category=_classify_upstream_status(status))


class GeoGateway:
    """Progressive 4-Tier geo gateway, tile proxy, Google 3D quota fuse, and POI lookup."""

    GOOGLE_3D_PROVIDER = "google_3d_tiles"
    GOOGLE_3D_SESSION_HOURS = 3

    def __init__(self, storage: MapStorage, config: dict[str, Any]) -> None:
        self.storage = storage
        self.config = dict(config)
        self._search_revision = 0
        self._probes_stopped = False
        self._nominatim_gate = threading.Lock()
        self._next_nominatim = 0.0
        self._proxy_probe_cache: tuple[object, str, float, bool] | None = None
        self._probe_lock = threading.Lock()
        self._probe_tasks: dict[tuple[asyncio.AbstractEventLoop, int, str], asyncio.Task[bool]] = {}
        # Optional server-side AMap proxy callback injected by CompanionBridge (zero raw secrets!)
        self._amap_proxy: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self._amap_proxy_available_fn: Callable[[], bool] = lambda: False
        # Two-tier persistent Disk (data/tile_cache/, <=200 MiB) + Memory LRU cache + in-flight dedup
        # Disposable disk tiles live beside the cache DB (`<data_dir>/cache/tile_cache` in split mode,
        # `<db dir>/tile_cache` for legacy single-file storage).
        cache_root = getattr(storage, "cache_dir", None)
        if not isinstance(cache_root, (str, Path)) or not str(cache_root):
            cache_root = Path(storage.db_path).parent
        cache_dir = Path(cache_root).resolve() / "tile_cache"
        max_disk_mb = min(
            MAX_DISK_CACHE_CAP_MB,
            max(8, int(self.config.get("tile_cache_max_mb", DEFAULT_DISK_CACHE_MAX_MB))),
        )
        self.disk_cache = DiskMemoryTileCache(cache_dir, max_disk_mb=max_disk_mb)
        self._inflight: dict[str, asyncio.Future[tuple[bytes, str]]] = {}
        self._search_cache: OrderedDict[str, tuple[float, list[dict[str, Any]]]] = OrderedDict()
        self._wiki_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._streetview_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        # Smart neighborhood tile prefetch state (rate-limited, <=8 neighbors, strictly TOS-safe)
        self._prefetch_tasks: set[asyncio.Task[Any]] = set()
        self._prefetch_last_by_source: dict[str, float] = {}
        self._prefetch_window_hits: list[float] = []
        self._prefetch_min_interval_sec: float = 1.5
        self._prefetch_max_per_10s: int = 16
        self._prefetch_max_neighbors: int = 8
        self._openfreemap_direct_fail_until: float = 0.0
        self._direct_geocode_fail_until: float = 0.0
        # Optional installed offline bilingual geocoder pack reader (packs/pack_offline_geocoder_routing_v1)
        from .offline_geocoder import OfflineGeocoderPack

        default_packs_root = Path(storage.db_path).resolve().parent / "packs" if hasattr(storage, "db_path") else None
        self.offline_geocoder = OfflineGeocoderPack(default_packs_root)

    def set_packs_dir(self, packs_dir: str | Path | None) -> None:
        """Attach the ExpansionPackHub packs directory so offline geocoder queries activate seamlessly."""
        self.offline_geocoder.set_packs_root(packs_dir)

    def attach_amap_proxy(
        self,
        *,
        amap_proxy: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None,
        amap_proxy_available_fn: Callable[[], bool] | None = None,
    ) -> None:
        """Attach or detach host server-side AMap Web Service proxy (never exposes API keys)."""
        self._invalidate_search()
        self._amap_proxy = amap_proxy
        if amap_proxy_available_fn is not None:
            self._amap_proxy_available_fn = amap_proxy_available_fn
        elif amap_proxy is None:
            self._amap_proxy_available_fn = lambda: False

    def is_amap_proxy_available(self) -> bool:
        if self._amap_proxy is None:
            return False
        try:
            return bool(self._amap_proxy_available_fn())
        except Exception:
            return False

    def _effective_proxy_url(self) -> str:
        return get_configured_proxy(self.config)

    def _bypass_domains(self) -> list[str]:
        raw = self.config.get("proxy_bypass_domains")
        if raw is None:
            return list(DEFAULT_PROXY_BYPASS_DOMAINS)
        return normalize_bypass_domains(raw, fallback_default=False)

    def _invalidate_search(self) -> None:
        self._search_revision += 1
        self._search_cache.clear()

    def update_config(self, partial: dict[str, Any]) -> None:
        self.config.update(partial)
        if any(k in partial for k in ("proxy_url", "http_proxy", "proxy_bypass_domains")):
            # New settings must not wait for DNS or TCP on an obsolete endpoint.
            self._probe_lock = threading.Lock()
            self._proxy_probe_cache = None
            self._openfreemap_direct_fail_until = 0.0
            self._direct_geocode_fail_until = 0.0
            self._invalidate_search()
        elif any(k in partial for k in ("amap_js_key", "amap_security_code", "china_provider")):
            self._invalidate_search()
        if "tile_cache_max_mb" in partial:
            cap_mb = max(8, min(MAX_DISK_CACHE_CAP_MB, int(partial["tile_cache_max_mb"])))
            self.storage.tile_cache_max_mb = cap_mb
            self.disk_cache.set_max_disk_mb(cap_mb)

    @staticmethod
    def current_month_key(now_utc: datetime | None = None) -> str:
        now = now_utc or datetime.now(timezone.utc)
        return now.strftime("%Y-%m")

    # ------------------------------------------------------------ Proxy Probe
    def _probe_target(self) -> str:
        if self._probes_stopped:
            return ""
        proxy_url = self._effective_proxy_url()
        if not proxy_url:
            env_proxy, mode = resolve_effective_proxy(
                "https://tile.openstreetmap.org/0/0/0.png",
                proxy_url="",
                bypass_domains=self._bypass_domains(),
            )
            proxy_url = env_proxy or "" if mode == "env" else ""
        return proxy_url

    def _cached_probe(self, proxy_url: str, ttl_seconds: float = 30.0) -> bool | None:
        cached = self._proxy_probe_cache
        if (cached and cached[0] is self._probe_lock and cached[1] == proxy_url
                and time.monotonic() - cached[2] < ttl_seconds):
            return cached[3]
        return None

    def probe_proxy_sync(self, *, ttl_seconds: float = 30.0) -> bool:
        """Blocking probe for worker threads only. Share with concurrent status snapshots."""
        lock = self._probe_lock
        proxy_url = self._probe_target()
        if not proxy_url:
            return False
        with lock:
            if lock is not self._probe_lock:
                return False
            cached = self._cached_probe(proxy_url, ttl_seconds)
            if cached is not None:
                return cached
            ok = probe_proxy_tcp_sync(proxy_url, timeout=0.35)
            if lock is not self._probe_lock or proxy_url != self._probe_target():
                return False
            self._proxy_probe_cache = (lock, proxy_url, time.monotonic(), ok)
            return ok

    async def probe_proxy(self) -> bool:
        """Share one worker per loop and settings revision, even if a caller cancels."""
        proxy_url = self._probe_target()
        if not proxy_url:
            return False
        cached = self._cached_probe(proxy_url)
        if cached is not None:
            return cached
        key = (asyncio.get_running_loop(), self._search_revision, proxy_url)
        task = self._probe_tasks.get(key)
        if task is None:
            task = asyncio.create_task(asyncio.to_thread(self.probe_proxy_sync))
            self._probe_tasks[key] = task

            def finished(done: asyncio.Task[bool]) -> None:
                self._probe_tasks.pop(key, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finished)
        try:
            reachable = await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled() and not asyncio.current_task().cancelling():
                return False
            raise
        return reachable and key[1] == self._search_revision and key[2] == self._probe_target()

    def resume_probes(self) -> None:
        self._probes_stopped = False

    async def shutdown_probes(self) -> None:
        """Invalidate pending results before draining workers on their owning loop."""
        self._probes_stopped = True
        self._invalidate_search()
        self._probe_lock = threading.Lock()
        self._proxy_probe_cache = None
        current = asyncio.get_running_loop()
        local = []
        for (loop, _, _), task in self._probe_tasks.copy().items():
            if loop is current:
                local.append(task)
            elif not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    if not loop.is_closed():
                        raise
        if local:
            # System DNS can outlive its caller. A detached worker cannot publish
            # results across the lock generation or touch plugin storage.
            _, pending = await asyncio.wait(local, timeout=2.0)
            for task in pending:
                task.cancel()
            await asyncio.gather(*local, return_exceptions=True)

    # ------------------------------------------------------- 4-Tier Status
    def get_quota_status(self) -> dict[str, Any]:
        month_key = self.current_month_key()
        cap = int(self.config.get("google_3d_monthly_cap", 800))
        rec = self.storage.get_quota_record(self.GOOGLE_3D_PROVIDER, month_key, default_hard_cap=cap)
        rec["fuse_tripped"] = rec["used_count"] >= rec["hard_cap"]
        return rec

    def get_photorealistic_3d_status(self) -> dict[str, Any]:
        """Return TOS-safe status & 3-step setup guide for Google Photorealistic 3D / Cesium Ion."""
        validation = validate_photorealistic_3d_config(
            google_3d_api_key=self.config.get("google_3d_api_key"),
            cesium_ion_token=self.config.get("cesium_ion_token"),
        )
        quota = self.get_quota_status()
        google_ready = validation["google_key_valid"] and not quota["fuse_tripped"]
        cesium_ready = validation["cesium_ion_valid"]
        return {
            **validation,
            "google_ready": google_ready,
            "cesium_ion_ready": cesium_ready,
            "available": google_ready or cesium_ready,
            "quota": quota,
            "setup_guide_steps": [dict(step) for step in PHOTOREALISTIC_3D_SETUP_STEPS],
        }

    def get_solar_lighting_state(self, now_utc: datetime | None = None) -> dict[str, Any]:
        """Return real-time subsolar point & UTC timestamp for 3D globe illumination."""
        return compute_subsolar_point(now_utc)

    def _schedule_background_proxy_probe(self) -> None:
        """Schedule a deduplicated off-loop proxy probe when an event loop is running."""
        proxy_url = self._probe_target()
        if not proxy_url or self._cached_probe(proxy_url) is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        key = (loop, self._search_revision, proxy_url)
        if key in self._probe_tasks:
            return
        task = loop.create_task(asyncio.to_thread(self.probe_proxy_sync))
        self._probe_tasks[key] = task

        def _finished(done: asyncio.Task[bool]) -> None:
            self._probe_tasks.pop(key, None)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(_finished)

    def _build_engine_status_sync(
        self,
        *,
        role_lat: float = 47.3769,
        role_lng: float = 8.5417,
        world_mode: str = "real",
        proxy_ok_override: bool | None = None,
    ) -> dict[str, Any]:
        """Assemble 4-tier progressive engine availability without performing blocking TCP probes."""
        requested = str(self.config.get("map_engine_tier") or "auto")
        proxy_url = self._effective_proxy_url()
        if proxy_ok_override is not None:
            proxy_ok = bool(proxy_ok_override)
        else:
            proxy_ok = bool(self._cached_probe(self._probe_target()))
        in_china = is_in_china_mainland(role_lat, role_lng)
        own_amap_ready = bool(str(self.config.get("amap_js_key") or "").strip())
        amap_proxy_ready = self.is_amap_proxy_available()
        amap_ready = own_amap_ready or amap_proxy_ready
        amap_source = "own_key" if own_amap_ready else ("companion_server_proxy" if amap_proxy_ready else "none")
        tianditu_ready = bool(str(self.config.get("tianditu_token") or "").strip())
        china_ready = amap_ready or tianditu_ready
        photo3d = self.get_photorealistic_3d_status()
        quota = photo3d["quota"]
        google_key_present = bool(photo3d["google_key_configured"])
        google_allowed = bool(photo3d["google_ready"])
        cesium_ion_ready = bool(photo3d["cesium_ion_ready"])
        tier3_available = google_allowed or cesium_ion_ready

        disk_stats = self.disk_cache.stats()
        storage_tile_stats = self.storage.get_tile_cache_stats()
        has_warm_tile_cache = bool(
            disk_stats.get("mem_entries", 0) > 0
            or disk_stats.get("disk_entries", 0) > 0
            or storage_tile_stats.get("entries", 0) > 0
        )

        if world_mode == "custom":
            resolved = "custom_vector"
        elif requested == "tier0_offline":
            resolved = "tier0_offline"
        elif requested == "tier3_cesium_google":
            resolved = "tier3_cesium_google" if tier3_available else "tier1_maplibre"
        elif requested == "tier2_china_direct":
            resolved = "tier2_china_direct" if china_ready else "tier1_maplibre"
        elif requested == "tier1_maplibre":
            resolved = "tier1_maplibre"
        else:
            # auto progression:
            # - Honor configured AMap / Tianditu keys in China when no overseas proxy/warm cache exists.
            # - Never prematurely condemn fresh China users (no proxy, no AMap key) to tier0_offline before
            #   letting MapLibre 3D Globe boot & probe directly (its built-in _offlineRecovery handles real offline).
            if in_china and not proxy_ok and not proxy_url and not has_warm_tile_cache and china_ready:
                resolved = "tier2_china_direct"
            else:
                resolved = "tier1_maplibre"

        china_no_key_hint = bool(in_china and not proxy_ok and not proxy_url and not china_ready)
        offline_geocoder_installed = bool(self.offline_geocoder.is_available())

        return {
            "requested_tier": requested,
            "resolved_tier": resolved,
            "world_mode": world_mode,
            "proxy_configured": bool(proxy_url),
            "proxy_url": "",
            "proxy_reachable": proxy_ok,
            "in_china_mainland": in_china,
            "china_no_key_hint": china_no_key_hint,
            "offline_geocoder_installed": offline_geocoder_installed,
            "china_provider": str(self.config.get("china_provider") or "amap"),
            "terrain_dem": {
                "source": "aws_terrarium",
                "encoding": "terrarium",
                "maxzoom": 14,
                "free_zero_key": True,
                "cache_kind": "terrain",
            },
            "solar_lighting": self.get_solar_lighting_state(),
            "tiers": {
                "tier0_offline": {"available": True, "label": "离线轻量手绘地球（断网可用）"},
                "tier1_maplibre": {"available": True, "label": "免费 3D 卫星地形地球（免密钥·推荐）"},
                "tier2_china_direct": {
                    "available": china_ready,
                    "label": "国内直连地图（高德 / 天地图，免代理）",
                    "amap_configured": amap_ready,
                    "amap_own_key": own_amap_ready,
                    "amap_proxy_available": amap_proxy_ready,
                    "amap_source": amap_source,
                    "tianditu_configured": tianditu_ready,
                },
                "tier3_cesium_google": {
                    "available": tier3_available,
                    "key_configured": google_key_present,
                    "google_key_valid": bool(photo3d["google_key_valid"]),
                    "cesium_ion_configured": bool(photo3d["cesium_ion_configured"]),
                    "cesium_ion_ready": cesium_ion_ready,
                    "provider_mode": photo3d["provider_mode"],
                    "tos_cache_disabled": True,
                    "fuse_tripped": quota["fuse_tripped"],
                    "warnings": list(photo3d["warnings"]),
                    "setup_guide_steps": photo3d["setup_guide_steps"],
                    "label": "照片级实景 3D 地球（Google 3D / Cesium Ion）",
                },
            },
            "tile_cache": {
                **storage_tile_stats,
                **disk_stats,
            },
        }

    def get_engine_status(
        self,
        *,
        role_lat: float = 47.3769,
        role_lng: float = 8.5417,
        world_mode: str = "real",
        allow_probe: bool = False,
    ) -> dict[str, Any]:
        """Evaluate 4-tier progressive engine availability & resolved active tier (cache-only, never blocks).

        Never invokes synchronous TCP probing; when ``allow_probe=True`` is requested while an
        event loop is running, schedules a deduplicated background refresh and returns immediately
        with the cached reachability state. From async contexts, prefer :meth:`aget_engine_status`.
        """
        if allow_probe:
            self._schedule_background_proxy_probe()
        return self._build_engine_status_sync(
            role_lat=role_lat,
            role_lng=role_lng,
            world_mode=world_mode,
            proxy_ok_override=None,
        )

    async def aget_engine_status(
        self,
        *,
        role_lat: float = 47.3769,
        role_lng: float = 8.5417,
        world_mode: str = "real",
        allow_probe: bool = False,
    ) -> dict[str, Any]:
        """Non-blocking async 4-tier engine status evaluation (offloads probe and storage I/O off-loop)."""
        if getattr(self.get_engine_status, "__func__", None) is not GeoGateway.get_engine_status:
            return await asyncio.to_thread(
                self.get_engine_status,
                role_lat=role_lat,
                role_lng=role_lng,
                world_mode=world_mode,
                allow_probe=False,
            )
        proxy_ok: bool | None = None
        if allow_probe:
            proxy_ok = await self.probe_proxy()
        return await asyncio.to_thread(
            self._build_engine_status_sync,
            role_lat=role_lat,
            role_lng=role_lng,
            world_mode=world_mode,
            proxy_ok_override=proxy_ok,
        )

    # ---------------------------------------------------- HARD TOS Tile Guard
    def set_offline_dem_provider(
        self,
        provider: Callable[[int, int, int], tuple[bytes, str] | None] | None,
    ) -> None:
        """Attach an optional local offline DEM tile provider (z0..z10 bundled Terrarium PNGs)."""
        self._offline_dem_provider = provider

    def assert_cacheable_source(self, source_key: str) -> str:
        """Raise ``PermissionError`` if ``source_key`` belongs to commercial/forbidden tiles."""
        normalized = (source_key or "").strip().lower()
        for forbidden in FORBIDDEN_CACHE_SUBSTRINGS:
            if forbidden in normalized:
                raise PermissionError(
                    f"TOS compliance guard: caching '{source_key}' is strictly prohibited "
                    "(commercial Google / Photorealistic 3D / StreetView / Cesium mesh tiles)."
                )
        if normalized not in ALLOWED_OPEN_TILE_SOURCES:
            raise PermissionError(
                f"Tile source '{source_key}' is not in the open-source tile allowlist: "
                f"{sorted(ALLOWED_OPEN_TILE_SOURCES)}"
            )
        return normalized

    @staticmethod
    def _disk_cache_key(source_key: str, z: int, x: int, y: int, *, kind: str = "tile") -> str:
        base_key = f"{source_key}:{int(z)}:{int(x)}:{int(y)}"
        clean_kind = (kind or "tile").strip().lower()
        if clean_kind and clean_kind != "tile":
            return f"{clean_kind}:{base_key}"
        return base_key

    @staticmethod
    def _should_persist_source_to_disk(source_key: str) -> bool:
        """Enforce Esri Master Agreement, AMap, & short-TTL weather policy: ZERO disk archiving."""
        norm = (source_key or "").strip().lower()
        if norm.startswith("esri_") or norm.startswith("amap") or "autonavi" in norm:
            return False
        spec = ALLOWED_OPEN_TILE_SOURCES.get(norm) or {}
        return bool(spec.get("persist_disk", True))

    def cache_tile(
        self,
        source_key: str,
        z: int,
        x: int,
        y: int,
        payload: bytes,
        content_type: str = "image/png",
        *,
        kind: str | None = None,
    ) -> None:
        """Store an open-source tile in LRU cache (HARD TOS GUARD + Esri memory-only compliance)."""
        if str(source_key or "").strip().lower() == "terrain":
            source_key = "aws_terrarium"
        normalized = self.assert_cacheable_source(source_key)
        spec = ALLOWED_OPEN_TILE_SOURCES[normalized]
        resolved_kind = kind or str(spec.get("kind") or "tile")
        cache_key = f"{normalized}:{int(z)}:{int(x)}:{int(y)}"
        disk_key = self._disk_cache_key(normalized, z, x, y, kind=resolved_kind)
        persist_disk = self._should_persist_source_to_disk(normalized)
        default_ttl = (14 if resolved_kind == "terrain" else 7) * 86400
        ttl_seconds = float(spec.get("ttl_seconds", default_ttl))
        if not persist_disk:
            ttl_seconds = min(ttl_seconds, 1800.0) if normalized.startswith("esri_") else ttl_seconds
        self.disk_cache.put(
            disk_key,
            payload,
            content_type,
            ttl_seconds=ttl_seconds,
            persist_disk=persist_disk,
        )
        if persist_disk:
            self.storage.put_cached_tile(
                cache_key=cache_key,
                source_key=normalized,
                z=int(z),
                x=int(x),
                y=int(y),
                content_type=content_type,
                payload=payload,
            )

    async def _coalesced_fetch(
        self,
        inflight_key: str,
        fetcher: Callable[[], Awaitable[tuple[bytes, str]]],
        *,
        wait_timeout: float = 12.0,
    ) -> tuple[bytes, str]:
        """Deduplicate concurrent upstream requests in an independent cancellation-safe Task.

        Caller #1 cancellation NEVER orphans ``fut`` or blocks secondary waiters: the upstream
        coroutine runs inside a detached ``asyncio.Task``, ALWAYS settles ``fut`` on ANY
        ``BaseException`` before popping ``self._inflight``, and every waiter enforces a hard
        ``asyncio.wait_for(..., timeout=wait_timeout)`` ceiling (default 12.0s).
        """
        timeout_sec = max(0.1, float(wait_timeout))
        existing = self._inflight.get(inflight_key)
        if existing is not None and not existing.done():
            return await asyncio.wait_for(asyncio.shield(existing), timeout=timeout_sec)

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[tuple[bytes, str]] = loop.create_future()
        self._inflight[inflight_key] = fut

        async def _run_detached() -> None:
            try:
                res = await asyncio.wait_for(fetcher(), timeout=timeout_sec)
                if not fut.done():
                    fut.set_result(res)
            except asyncio.CancelledError:
                if not fut.done():
                    fut.cancel()
            except BaseException as exc:
                if not fut.done():
                    fut.set_exception(exc)
                    # Retrieve exception immediately so asyncio never logs unhandled Future warnings
                    try:
                        fut.exception()
                    except BaseException:
                        pass
            finally:
                if self._inflight.get(inflight_key) is fut:
                    self._inflight.pop(inflight_key, None)

        task = loop.create_task(_run_detached(), name=f"mc_coalesce_{inflight_key[:40]}")
        # Keep task reference weakly/cleanly until done so GC never cancels an active fetch
        self._prefetch_tasks.add(task)
        task.add_done_callback(self._prefetch_tasks.discard)

        return await asyncio.wait_for(asyncio.shield(fut), timeout=timeout_sec)

    async def fetch_tile(
        self,
        source_key: str,
        z: int,
        x: int,
        y: int,
    ) -> tuple[bytes, str]:
        """Serve open map/terrain/label tile from <5ms Memory+Disk LRU cache or pooled upstream proxy."""
        if str(source_key or "").strip().lower() == "terrain":
            source_key = "aws_terrarium"
        normalized = self.assert_cacheable_source(source_key)
        spec = ALLOWED_OPEN_TILE_SOURCES[normalized]
        max_z = int(spec.get("maxzoom", 18))
        kind = str(spec.get("kind") or "tile")
        zi, xi, yi = int(z), int(x), int(y)
        if zi < 0 or zi > max_z or xi < 0 or yi < 0 or xi >= (1 << zi) or yi >= (1 << zi):
            raise FileNotFoundError(f"Tile out of range for {normalized}: z={zi} (maxzoom={max_z})")

        disk_key = self._disk_cache_key(normalized, zi, xi, yi, kind=kind)
        fast_cached = await self.disk_cache.get_async(disk_key)
        if fast_cached is not None:
            return fast_cached

        # v3.2.0: serve bundled offline regional low-res DEM tiles (z0..z10) seamlessly before upstream
        if normalized == "aws_terrarium" and callable(getattr(self, "_offline_dem_provider", None)):
            try:
                off_dem = await asyncio.to_thread(self._offline_dem_provider, zi, xi, yi)
                if off_dem is not None and off_dem[0]:
                    return off_dem
            except Exception:
                pass

        persist_disk = self._should_persist_source_to_disk(normalized)

        tk = str(self.config.get("tianditu_token") or "").strip()
        if normalized == "tianditu" and not tk:
            raise FileNotFoundError("Tianditu token not configured")

        url = spec["url"].format(z=zi, x=xi, y=yi, tk=tk)
        proxy_cfg = self._effective_proxy_url() if spec["use_proxy"] else ""
        bypass = self._bypass_domains() if spec["use_proxy"] else ["*"]

        async def _fetch_upstream() -> tuple[bytes, str]:
            try:
                status, payload, ctype = await http_get_bytes(
                    url,
                    proxy_url=proxy_cfg,
                    bypass_domains=bypass,
                    timeout_seconds=8.0,
                    max_bytes=4 * 1024 * 1024,
                    allow_allowlisted_redirects=True,
                )
            except Exception as exc:
                st, cat = _classify_network_exception(exc)
                raise TileUpstreamError(normalized, status_code=st, category=cat) from exc
            if status != 200:
                raise TileUpstreamError(
                    normalized,
                    status_code=status,
                    category=_classify_upstream_status(status),
                )
            eff_ctype = ctype or spec["content_type"]
            self.disk_cache.put_mem_and_schedule_disk(
                disk_key,
                payload,
                eff_ctype,
                ttl_seconds=float(spec.get("ttl_seconds", (14 if kind == "terrain" else 7) * 86400)),
                persist_disk=persist_disk,
            )
            return payload, eff_ctype

        return await self._coalesced_fetch(f"tile:{disk_key}", _fetch_upstream)

    def get_cached_etag_for_tile(self, source_key: str, z: int, x: int, y: int) -> str | None:
        """O(1) precomputed ETag lookup for warm RAM tile hits (zero blake2b recomputation)."""
        try:
            if str(source_key or "").strip().lower() == "terrain":
                source_key = "aws_terrarium"
            normalized = self.assert_cacheable_source(source_key)
            kind = str(ALLOWED_OPEN_TILE_SOURCES[normalized].get("kind") or "tile")
            disk_key = self._disk_cache_key(normalized, int(z), int(x), int(y), kind=kind)
            return self.disk_cache.get_mem_etag(disk_key)
        except Exception:
            return None

    def get_cached_etag_for_proxy_url(self, target_url: str) -> str | None:
        """O(1) precomputed ETag lookup for warm RAM proxy hits (zero blake2b recomputation)."""
        clean_url = (target_url or "").strip()
        if not clean_url:
            return None
        if " " in clean_url and not any(ord(ch) < 32 or ord(ch) == 127 or ch in ("\t", "\r", "\n") for ch in clean_url):
            _parsed = urlparse(clean_url)
            if _parsed.scheme and _parsed.netloc and " " not in _parsed.netloc and " " in (_parsed.path or ""):
                clean_url = urlunparse(_parsed._replace(path=_parsed.path.replace(" ", "%20")))
        is_terrain = "/elevation-tiles-prod/terrarium/" in clean_url.lower()
        cache_key = f"terrain:proxy:{clean_url}" if is_terrain else f"proxy:{clean_url}"
        return self.disk_cache.get_mem_etag(cache_key)

    @staticmethod
    def compute_neighbor_tiles(
        z: int,
        x: int,
        y: int,
        *,
        max_z: int = 18,
        max_neighbors: int = 8,
    ) -> list[tuple[int, int, int]]:
        """Return up to ``max_neighbors`` (<= 8) valid 1-ring adjacent tile coords around ``(z, x, y)``."""
        zi, xi, yi = int(z), int(x), int(y)
        cap = max(1, min(8, int(max_neighbors)))
        if zi < 0 or zi > int(max_z):
            raise ValueError(f"Tile zoom out of range: z={zi} (maxzoom={max_z})")
        dim = 1 << zi
        if xi < 0 or yi < 0 or xi >= dim or yi >= dim:
            raise ValueError(f"Tile coordinates out of range: z={zi}, x={xi}, y={yi}")
        # Cardinal neighbors first (most likely pan direction), then diagonals; wrap x horizontally.
        offsets = (
            (1, 0), (-1, 0), (0, 1), (0, -1),
            (1, 1), (-1, 1), (1, -1), (-1, -1),
        )
        out: list[tuple[int, int, int]] = []
        seen: set[tuple[int, int]] = {(xi, yi)}
        for dx, dy in offsets:
            nx = (xi + dx) % dim
            ny = yi + dy
            if ny < 0 or ny >= dim:
                continue
            if (nx, ny) in seen:
                continue
            seen.add((nx, ny))
            out.append((zi, nx, ny))
            if len(out) >= cap:
                break
        return out

    def schedule_neighbor_prefetch(
        self,
        provider: str,
        z: int,
        x: int,
        y: int,
        *,
        wait_for_completion: bool = False,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> dict[str, Any] | Awaitable[dict[str, Any]]:
        """Rate-limited background neighborhood tile prefetch (<= 8 neighbors, memory-only for Esri/AMap).

        STRICT TOS COMPLIANCE:
        - Rejects forbidden commercial sources (Google/Photorealistic/StreetView/Cesium) with PermissionError.
        - Calls ``fetch_tile`` which enforces ``persist_disk=False`` memory-only LRU for Esri/AMap/weather tiles.
        - Enforces per-provider cooldown & 10s sliding window rate limit.
        """
        raw_provider = str(provider or "").strip()
        if raw_provider.lower() == "vector3d":
            raw_provider = "osm"
        if raw_provider == "terrain":
            raw_provider = "aws_terrarium"
        elif raw_provider == "esri_imagery":
            raw_provider = "esri_satellite"
        normalized = self.assert_cacheable_source(raw_provider)
        spec = ALLOWED_OPEN_TILE_SOURCES[normalized]
        max_z = int(spec.get("maxzoom", 18))
        kind = str(spec.get("kind") or "tile")
        persist_disk = self._should_persist_source_to_disk(normalized)

        zi = int(z)
        if normalized == "osm" or zi > max_z:
            skipped = {
                "ok": True,
                "provider": normalized,
                "z": zi,
                "x": int(x),
                "y": int(y),
                "scheduled": 0,
                "prefetched": 0,
                "already_cached": 0,
                "neighbors_checked": 0,
                "skipped": True,
                "reason": "viewport_only" if normalized == "osm" else "zoom_out_of_range",
                "maxzoom": max_z,
                "rate_limited": False,
                "persist_disk": persist_disk,
            }
            if wait_for_completion:
                return asyncio.sleep(0, result=skipped)
            return skipped

        neighbors = self.compute_neighbor_tiles(
            z, x, y, max_z=max_z, max_neighbors=self._prefetch_max_neighbors
        )

        # Rate-limit check (per-provider cooldown + 10s sliding window)
        now = time.monotonic()
        self._prefetch_window_hits = [ts for ts in self._prefetch_window_hits if (now - ts) < 10.0]
        last_src = self._prefetch_last_by_source.get(normalized, -1e9)
        if (
            (now - last_src) < self._prefetch_min_interval_sec
            or len(self._prefetch_window_hits) >= self._prefetch_max_per_10s
        ):
            result = {
                "ok": True,
                "provider": normalized,
                "z": int(z),
                "x": int(x),
                "y": int(y),
                "scheduled": 0,
                "prefetched": 0,
                "already_cached": 0,
                "neighbors_checked": len(neighbors),
                "rate_limited": True,
                "persist_disk": persist_disk,
            }
            if wait_for_completion:
                async def _noop() -> dict[str, Any]:
                    return result
                return _noop()
            return result

        # Filter out tiles already warm in RAM LRU (zero synchronous disk I/O on event loop)
        to_fetch: list[tuple[int, int, int]] = []
        already_cached = 0
        for nz, nx, ny in neighbors:
            disk_key = self._disk_cache_key(normalized, nz, nx, ny, kind=kind)
            if self.disk_cache.get_mem(disk_key) is not None:
                already_cached += 1
                continue
            to_fetch.append((nz, nx, ny))

        self._prefetch_last_by_source[normalized] = now
        self._prefetch_window_hits.append(now)

        summary: dict[str, Any] = {
            "ok": True,
            "provider": normalized,
            "z": int(z),
            "x": int(x),
            "y": int(y),
            "scheduled": len(to_fetch),
            "prefetched": len(to_fetch),
            "already_cached": already_cached,
            "neighbors_checked": len(neighbors),
            "rate_limited": False,
            "persist_disk": persist_disk,
        }

        async def _warm_batch() -> dict[str, Any]:
            if not to_fetch:
                return summary
            sem = asyncio.Semaphore(4)
            warmed = 0

            async def _warm_one(nz: int, nx: int, ny: int) -> None:
                nonlocal warmed
                async with sem:
                    try:
                        await self.fetch_tile(normalized, nz, nx, ny)
                        warmed += 1
                    except Exception:
                        pass

            await asyncio.gather(*(_warm_one(nz, nx, ny) for nz, nx, ny in to_fetch))
            return {**summary, "prefetched": warmed}

        if wait_for_completion:
            return _warm_batch()

        if to_fetch:
            target_loop = loop
            if target_loop is None:
                try:
                    target_loop = asyncio.get_running_loop()
                except RuntimeError:
                    target_loop = None
            if target_loop is not None and not target_loop.is_closed():
                def _spawn() -> None:
                    task: asyncio.Task[Any] = target_loop.create_task(
                        _warm_batch(),
                        name=f"map_prefetch_{normalized}_{int(z)}_{int(x)}_{int(y)}",
                    )
                    self._prefetch_tasks.add(task)
                    task.add_done_callback(self._prefetch_tasks.discard)

                try:
                    if asyncio.get_running_loop() is target_loop:
                        _spawn()
                    else:
                        target_loop.call_soon_threadsafe(_spawn)
                except RuntimeError:
                    try:
                        target_loop.call_soon_threadsafe(_spawn)
                    except RuntimeError:
                        pass
        return summary

    async def shutdown_prefetch(self) -> None:
        """Cancel any in-flight background tile prefetch tasks and flush pending disk writes cleanly."""
        tasks = list(self._prefetch_tasks)
        self._prefetch_tasks.clear()
        for t in tasks:
            if not t.done():
                t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.disk_cache.flush_pending_writes()

    async def fetch_allowlisted_proxy_url(self, target_url: str) -> tuple[bytes, str]:
        """SSRF-safe allowlisted tile/style URL proxy backed by persistent Disk+Memory LRU cache."""
        clean_url = (target_url or "").strip()
        if " " in clean_url and not any(ord(ch) < 32 or ord(ch) == 127 or ch in ("\t", "\r", "\n") for ch in clean_url):
            # HTTP query-string parsers (aiohttp/Quart) decode `%20` in font paths (e.g. `Noto%20Sans%20Regular`).
            # Re-encode spaces strictly inside the URL path while preserving all SSRF host/control-char guards.
            _parsed = urlparse(clean_url)
            if _parsed.scheme and _parsed.netloc and " " not in _parsed.netloc and " " in (_parsed.path or ""):
                clean_url = urlunparse(_parsed._replace(path=_parsed.path.replace(" ", "%20")))
        allowed, reason = is_ssrf_safe_proxy_target(
            clean_url,
            allowed_hosts=ALLOWED_TILE_STYLE_PROXY_HOSTS,
        )
        if not allowed:
            raise PermissionError(reason)
        assert_tos_cacheable(clean_url)

        is_terrain = "/elevation-tiles-prod/terrarium/" in clean_url.lower()
        cache_key = f"terrain:proxy:{clean_url}" if is_terrain else f"proxy:{clean_url}"
        cached = await self.disk_cache.get_async(cache_key)
        if cached is not None:
            return cached

        parsed_initial = urlparse(clean_url)
        clean_host_initial = (parsed_initial.hostname or "").lower()
        clean_path_initial = (parsed_initial.path or "").rstrip("/").lower()
        preserve_raw_gzip = clean_path_initial.endswith(".pbf")
        is_vector_tile = preserve_raw_gzip
        is_sprite_asset = "/sprites/" in clean_path_initial and clean_path_initial.endswith((".json", ".png"))
        is_ofm_direct_style = (
            clean_host_initial == "tiles.openfreemap.org"
            and "/styles/" in clean_path_initial
            and not self._probe_target()
        )
        if is_ofm_direct_style and time.monotonic() < self._openfreemap_direct_fail_until:
            raise TileUpstreamError(clean_host_initial or "openfreemap", status_code=503, category="cooldown")

        async def _fetch_upstream() -> tuple[bytes, str]:
            if is_ofm_direct_style:
                max_attempts = 1
            elif is_vector_tile:
                max_attempts = 3
            elif is_sprite_asset or clean_path_initial.endswith(".json") or "/styles/" in clean_path_initial:
                max_attempts = 2
            else:
                max_attempts = 1
            last_exc: Exception | None = None
            status, payload, ctype = 0, b"", ""
            for attempt in range(max_attempts):
                if is_ofm_direct_style:
                    req_timeout = 3.5
                else:
                    req_timeout = (10.0 + attempt * 2.5) if is_vector_tile else (8.0 if attempt == 0 else 10.0)
                fetch_kwargs: dict[str, Any] = {
                    "proxy_url": self._effective_proxy_url(),
                    "bypass_domains": self._bypass_domains(),
                    "timeout_seconds": req_timeout,
                    "max_bytes": 4 * 1024 * 1024,
                    "allow_allowlisted_redirects": True,
                }
                if preserve_raw_gzip:
                    fetch_kwargs["auto_decompress"] = False
                    fetch_kwargs["headers"] = {"Accept-Encoding": "gzip"}
                try:
                    status, payload, ctype = await http_get_bytes(
                        clean_url,
                        **fetch_kwargs,
                    )
                    if status == 200:
                        if is_ofm_direct_style:
                            self._openfreemap_direct_fail_until = 0.0
                        last_exc = None
                        break
                    last_exc = TileUpstreamError(
                        clean_host_initial or "tile_proxy",
                        status_code=status,
                        category=_classify_upstream_status(status),
                    )
                    if status < 500 and status != 429:
                        break
                except Exception as exc:
                    if isinstance(exc, TileUpstreamError):
                        last_exc = exc
                    else:
                        st, cat = _classify_network_exception(exc)
                        last_exc = TileUpstreamError(clean_host_initial or "tile_proxy", status_code=st, category=cat)
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.25 * (attempt + 1) if is_vector_tile else 0.35)
            if last_exc is not None:
                if is_ofm_direct_style:
                    self._openfreemap_direct_fail_until = time.monotonic() + 120.0
                raise last_exc
            if status != 200:
                if is_ofm_direct_style:
                    self._openfreemap_direct_fail_until = time.monotonic() + 120.0
                raise TileUpstreamError(
                    clean_host_initial or "tile_proxy",
                    status_code=status,
                    category=_classify_upstream_status(status),
                )
            eff_ctype = ctype or ("application/json" if clean_path_initial.endswith(".json") else "application/octet-stream")
            parsed_clean = urlparse(clean_url)
            low_u = clean_url.lower()
            host = (parsed_clean.hostname or "").lower()
            clean_path = (parsed_clean.path or "").rstrip("/").lower()
            is_esri = host.endswith("arcgisonline.com")
            is_ephemeral = (
                is_esri
                or "panoramax" in host
                or "kartaview" in host
                or ("gibs.earthdata.nasa.gov" in host and ("imerg_" in low_u or "modis_" in low_u))
            )
            is_wiki = host.endswith("wikipedia.org") or host.endswith("wikimedia.org")
            is_planet_tilejson = host == "tiles.openfreemap.org" and clean_path in ("/planet", "/backup_planet")
            # Immutable versioned sprite JSON/PNGs (e.g. /sprites/ofm_f384/ofm.json) stay cached 7 days,
            # while mutable TileJSON & style JSON stay capped at 1800s.
            is_meta = (
                not is_sprite_asset
                and (
                    is_planet_tilejson
                    or clean_url.endswith("/liberty")
                    or clean_url.endswith("/dark")
                    or clean_url.endswith("/bright")
                    or clean_url.endswith(".json")
                    or "/styles/" in clean_url
                )
            )
            if is_esri:
                ttl = 1800
            elif is_ephemeral:
                ttl = 1200
            elif is_wiki:
                ttl = 24 * 3600
            elif is_meta:
                ttl = 1800
            elif is_terrain:
                ttl = 14 * 86400
            else:
                ttl = 7 * 86400
            self.disk_cache.put_mem_and_schedule_disk(
                cache_key,
                payload,
                eff_ctype,
                ttl_seconds=ttl,
                persist_disk=not is_ephemeral,
            )
            return payload, eff_ctype

        return await self._coalesced_fetch(cache_key, _fetch_upstream)

    async def fetch_tiles_batch_b64(self, requests_list: Any) -> dict[str, Any]:
        """Concurrently fetch up to 16 strictly allowlisted tile/proxy requests as Base64 items.

        Strict allowlist: ONLY ``/api/tiles/{source}/{z}/{x}/{y}`` and ``/api/tile-proxy?...``
        paths are permitted; any other path is rejected with HTTP 403 per item.
        Raw gzipped ``.pbf`` entries from RAM/disk cache are decompressed off the event loop
        via ``asyncio.to_thread`` before Base64 encoding so MapLibre ``addProtocol`` receives
        ready-to-parse protobuf bytes.
        """
        if not isinstance(requests_list, list):
            raise ValueError("批量瓦片请求参数 requests 必须为数组")
        if len(requests_list) > MAX_TILE_BATCH_SIZE:
            raise ValueError(f"单次批量瓦片请求最多支持 {MAX_TILE_BATCH_SIZE} 项")

        async def _fetch_one(raw_item: Any, idx: int) -> dict[str, Any]:
            if not isinstance(raw_item, Mapping):
                return {"id": str(idx), "ok": False, "status": 400, "content_type": "", "b64": "", "error": "Invalid item"}
            item_id = str(raw_item.get("id") if raw_item.get("id") is not None else idx)
            raw_path = str(raw_item.get("path") or "").strip()
            if (
                not raw_path
                or ".." in raw_path
                or "\\" in raw_path
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path)
            ):
                return {"id": item_id, "ok": False, "status": 403, "content_type": "", "b64": "", "error": "Forbidden batch path"}

            m_tile = _BATCH_TILE_PATH_RE.match(raw_path)
            m_proxy = None if m_tile else _BATCH_PROXY_PATH_RE.match(raw_path)
            if not m_tile and not m_proxy:
                return {"id": item_id, "ok": False, "status": 403, "content_type": "", "b64": "", "error": "Forbidden batch path"}

            try:
                if m_tile:
                    raw_src, z_s, x_s, y_s = m_tile.groups()
                    source = "aws_terrarium" if raw_src == "terrain" else raw_src
                    payload, content_type = await self.fetch_tile(source, int(z_s), int(x_s), int(y_s))
                else:
                    assert m_proxy is not None
                    suffix = m_proxy.group(1) or ""
                    qs = parse_qs(m_proxy.group(2), keep_blank_values=False)
                    target_url = (qs.get("url") or [""])[0].strip()
                    if not target_url:
                        return {"id": item_id, "ok": False, "status": 400, "content_type": "", "b64": "", "error": "Missing url"}
                    if suffix and not target_url.lower().endswith(suffix.lower()):
                        target_url = f"{target_url}{suffix}"
                    try:
                        payload, content_type = await self.fetch_allowlisted_proxy_url(target_url)
                    except PermissionError:
                        raise
                    except Exception:
                        low_t = target_url.lower()
                        if "/sprites/" in low_t and low_t.endswith(".json"):
                            payload, content_type = b"{}", "application/json"
                        elif "/sprites/" in low_t and low_t.endswith(".png"):
                            payload, content_type = (
                                base64.b64decode(
                                    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
                                ),
                                "image/png",
                            )
                        else:
                            raise

                if len(payload) >= 2 and payload[:2] == b"\x1f\x8b":
                    payload = await asyncio.to_thread(
                        decompress_gzip_bounded, payload, MAX_PROXY_DECOMPRESSED_BYTES
                    )
                clean_ctype = (content_type or "application/octet-stream").split(";")[0].strip()
                if m_proxy and self.is_tilejson_rewrite_candidate(clean_ctype, target_url):
                    payload, _rewritten = self.rewrite_tilejson_payload_urls(
                        payload, clean_ctype, "mcbridge://", source_url=target_url
                    )
                return {
                    "id": item_id,
                    "ok": True,
                    "status": 200,
                    "content_type": clean_ctype,
                    "b64": base64.b64encode(payload).decode("ascii"),
                }
            except PermissionError as exc:
                return {"id": item_id, "ok": False, "status": 403, "content_type": "", "b64": "", "error": str(exc)}
            except FileNotFoundError:
                return {"id": item_id, "ok": False, "status": 404, "content_type": "", "b64": "", "error": "未找到目标瓦片资源"}
            except TileUpstreamError as exc:
                if exc.status_code in (204, 404):
                    return {"id": item_id, "ok": True, "status": 204, "empty": True, "content_type": "image/png", "b64": ""}
                diagnostics.logger.warning(
                    "Batch tile upstream unavailable (source=%s status=%d category=%s)",
                    exc.source,
                    exc.status_code,
                    exc.category,
                )
                return {
                    "id": item_id,
                    "ok": False,
                    "status": 429 if exc.status_code == 429 else (503 if exc.status_code == 503 else 502),
                    "content_type": "",
                    "b64": "",
                    "error": f"上游瓦片暂不可用 ({exc.source}:{exc.status_code})",
                }
            except Exception as exc:
                diagnostics.logger.warning("Batch tile fetch failed (%s)", type(exc).__name__)
                return {"id": item_id, "ok": False, "status": 502, "content_type": "", "b64": "", "error": "上游瓦片服务暂不可用"}

        items = await asyncio.gather(*(_fetch_one(it, idx) for idx, it in enumerate(requests_list)))
        return {"items": list(items)}

    # -------------------------------------------------- MapLibre Style Builder
    _NON_TILEJSON_EXTS: tuple[str, ...] = (
        ".pbf",
        ".mvt",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".avif",
        ".gif",
        ".ico",
        ".svg",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".wasm",
        ".bin",
    )
    _BINARY_CTYPE_PREFIXES: tuple[str, ...] = (
        "image/",
        "font/",
        "audio/",
        "video/",
    )
    _BINARY_CTYPE_TOKENS: tuple[str, ...] = (
        "protobuf",
        "mapbox-vector-tile",
        "x-protobuf",
        "wasm",
        "font-",
    )

    @classmethod
    def is_tilejson_rewrite_candidate(cls, content_type: str, source_url: str = "") -> bool:
        """Fast O(1) gate skipping binary tiles (`.pbf`/images/fonts/wasm) before any decompression."""
        url_path = ""
        if source_url:
            try:
                url_path = (urlparse(str(source_url).strip()).path or "").rstrip("/").lower()
            except Exception:
                url_path = str(source_url).split("?", 1)[0].split("#", 1)[0].rstrip("/").lower()
            if url_path.endswith(cls._NON_TILEJSON_EXTS):
                return False

        ctype_low = str(content_type or "").split(";")[0].strip().lower()
        if ctype_low.startswith(cls._BINARY_CTYPE_PREFIXES):
            return False
        if any(tok in ctype_low for tok in cls._BINARY_CTYPE_TOKENS):
            return False
        if "json" in ctype_low or ctype_low == "text/plain":
            return True
        if ctype_low in ("", "application/octet-stream"):
            # Only probe octet-stream/missing content-type when URL explicitly looks like a TileJSON/style doc
            if not url_path:
                return ctype_low == ""
            return url_path.endswith(".json") or url_path.endswith("/planet") or "/styles/" in url_path
        return False

    @staticmethod
    def _proxy_url_for(upstream_url: str, tile_base_url: str) -> str:
        """Rewrite an allowlisted HTTPS upstream URL through our local proxy or mcbridge://."""
        raw = str(upstream_url or "").strip()
        if not raw.startswith("https://"):
            return raw
        safe_raw = raw.replace("&", "%26").replace("#", "%23")
        if tile_base_url.startswith("mcbridge://"):
            return f"mcbridge://proxy?url={safe_raw}"
        base = tile_base_url.rstrip("/")
        return f"{base}/tile-proxy?url={safe_raw}"

    @classmethod
    def rewrite_tilejson_payload_urls(
        cls,
        payload: bytes,
        content_type: str,
        tile_base_url: str,
        source_url: str = "",
    ) -> tuple[bytes, bool]:
        """Rewrite allowlisted external ``https://`` URLs inside proxied TileJSON/style JSON.

        Strictly enforces ``is_ssrf_safe_proxy_target(..., allowed_hosts=ALLOWED_TILE_STYLE_PROXY_HOSTS)``
        for every embedded URL before rewriting; skips binary/PBF tiles prior to any decompression and
        uses streaming bounded gzip decompression to eliminate gzip-bomb OOM attacks.
        """
        if not payload or not tile_base_url:
            return payload, False
        if not cls.is_tilejson_rewrite_candidate(content_type, source_url):
            return payload, False
        raw = payload
        if len(raw) >= 2 and raw[:2] == b"\x1f\x8b":
            try:
                raw = decompress_gzip_bounded(raw, MAX_TILEJSON_DECOMPRESSED_BYTES)
            except GzipSizeLimitError:
                raise
            except Exception:
                return payload, False
        if len(raw) > MAX_TILEJSON_DECOMPRESSED_BYTES:
            return payload, False
        ctype_low = str(content_type or "").split(";")[0].strip().lower()
        stripped = raw.lstrip()
        if not stripped.startswith(b"{") and "json" not in ctype_low:
            return payload, False
        if not stripped.startswith(b"{"):
            return payload, False
        try:
            doc = json.loads(raw.decode("utf-8"))
        except Exception:
            return payload, False
        if not isinstance(doc, dict):
            return payload, False

        changed = False

        def _maybe_rewrite(val: Any) -> Any:
            nonlocal changed
            if not isinstance(val, str):
                return val
            cand = val.strip()
            if not cand.startswith("https://") or "/tile-proxy?" in cand or "mcbridge://" in cand:
                return val
            allowed, _reason = is_ssrf_safe_proxy_target(
                cand,
                allowed_hosts=ALLOWED_TILE_STYLE_PROXY_HOSTS,
            )
            if not allowed:
                return val
            rewritten = cls._proxy_url_for(cand, tile_base_url)
            if rewritten != val:
                changed = True
            return rewritten

        if isinstance(doc.get("tiles"), list):
            doc["tiles"] = [_maybe_rewrite(item) for item in doc["tiles"]]
        if isinstance(doc.get("glyphs"), str):
            doc["glyphs"] = _maybe_rewrite(doc["glyphs"])
        sprite_val = doc.get("sprite")
        if isinstance(sprite_val, str):
            doc["sprite"] = _maybe_rewrite(sprite_val)
        elif isinstance(sprite_val, list):
            for entry in sprite_val:
                if isinstance(entry, dict) and isinstance(entry.get("url"), str):
                    entry["url"] = _maybe_rewrite(entry["url"])
        sources_val = doc.get("sources")
        if isinstance(sources_val, dict):
            for src_def in sources_val.values():
                if not isinstance(src_def, dict):
                    continue
                if isinstance(src_def.get("url"), str):
                    src_def["url"] = _maybe_rewrite(src_def["url"])
                if isinstance(src_def.get("tiles"), list):
                    src_def["tiles"] = [_maybe_rewrite(item) for item in src_def["tiles"]]

        if not changed:
            return payload, False
        return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), True

    @staticmethod
    def _tile_template_for(source_name: str, tile_base_url: str) -> str:
        if tile_base_url.startswith("mcbridge://"):
            return f"mcbridge://tiles/{source_name}/{{z}}/{{x}}/{{y}}"
        base = tile_base_url.rstrip("/")
        return f"{base}/tiles/{source_name}/{{z}}/{{x}}/{{y}}"

    def _build_terrain_dem_sources(self, tile_base_url: str) -> dict[str, dict[str, Any]]:
        """Build clamped raster-dem sources: terrain z5-z12 (SRTM ~30m native) & hillshade z6-z11.

        Uses the ``terrain`` alias template for ``world-hillshade-dem`` (sharing the exact same
        backend ``aws_terrarium`` cache with zero duplicate upstream fetches); ``minzoom=5`` on
        ``world-terrain-dem`` avoids wasted outer-space DEM fetches at global orbit zooms.
        """
        terrarium_tpl = self._tile_template_for("aws_terrarium", tile_base_url)
        hillshade_tpl = self._tile_template_for("terrain", tile_base_url)
        spec = ALLOWED_OPEN_TILE_SOURCES["aws_terrarium"]
        return {
            "world-terrain-dem": {
                "type": "raster-dem",
                "tiles": [terrarium_tpl],
                "tileSize": 256,
                "encoding": "terrarium",
                "minzoom": 5,
                "maxzoom": 12,
                "attribution": spec["attribution"],
            },
            "world-hillshade-dem": {
                "type": "raster-dem",
                "tiles": [hillshade_tpl],
                "tileSize": 256,
                "encoding": "terrarium",
                "minzoom": 6,
                "maxzoom": 11,
                "attribution": spec["attribution"],
            },
        }

    @staticmethod
    def _build_hillshade_layer(*, exaggeration: float = 0.20, night: bool = False) -> dict[str, Any]:
        return {
            "id": "world-terrain-hillshade",
            "type": "hillshade",
            "source": "world-hillshade-dem",
            "minzoom": 6,
            "maxzoom": 16,
            "paint": {
                "hillshade-method": "combined",
                "hillshade-exaggeration": exaggeration,
                "hillshade-illumination-direction": 315,
                "hillshade-illumination-altitude": 45,
                "hillshade-illumination-anchor": "map",
                "hillshade-shadow-color": "#050b18" if night else "#16243b",
                "hillshade-highlight-color": "#3d557d" if night else "#e6decb",
                "hillshade-accent-color": "#111e38" if night else "#2d4363",
            },
        }

    def _build_sky_config(
        self,
        theme_id: str,
        *,
        satellite: bool = False,
        night: bool = False,
    ) -> dict[str, Any]:
        eff_theme = resolve_tile_theme_id(theme_id)
        tokens = THEME_STYLE_TOKENS.get(eff_theme, THEME_STYLE_TOKENS["muji_paper"])
        if night:
            return {
                "sky-color": "#030712",
                "horizon-color": "#14294f",
                "fog-color": "#081224",
                "sky-horizon-blend": 0.56,
                "horizon-fog-blend": 0.22,
                "fog-ground-blend": 0.06,
                "atmosphere-blend": 0,
            }
        if satellite:
            return {
                "sky-color": "#06152e",
                "horizon-color": "#3b82d6",
                "fog-color": "#122c52",
                "sky-horizon-blend": 0.52,
                "horizon-fog-blend": 0.20,
                "fog-ground-blend": 0.05,
                "atmosphere-blend": 0,
            }
        return {
            "sky-color": tokens["sky"],
            "horizon-color": tokens["horizon"],
            "fog-color": tokens["fog"],
            "sky-horizon-blend": 0.44,
            "horizon-fog-blend": 0.16,
            "fog-ground-blend": 0.03,
            "atmosphere-blend": 0,
        }

    def build_maplibre_style(
        self,
        theme_id: str = "muji_paper",
        tile_base_url: str = "/api",
        *,
        map_layer_mode: str = "raster",
    ) -> dict[str, Any]:
        """Build a valid MapLibre GL v5 Style JSON with 3D Globe, Terrarium DEM, NASA Black Marble, EOX Sentinel-2 & labels."""
        eff_theme = resolve_tile_theme_id(theme_id)
        tokens = THEME_STYLE_TOKENS.get(eff_theme, THEME_STYLE_TOKENS["muji_paper"])
        mode = (map_layer_mode or "raster").strip().lower()
        is_sat = mode == "satellite"
        is_s2 = mode == "sentinel2"
        is_night = mode == "night"
        is_classic = mode == "classic"
        if is_sat:
            source_name = "esri_satellite"
        elif is_s2:
            source_name = "eox_sentinel2"
        elif is_night:
            source_name = "esri_dark_gray"
        elif is_classic:
            source_name = "esri_street_map"
        else:
            source_name = tokens["tile_source"]
        max_z = int(ALLOWED_OPEN_TILE_SOURCES[source_name].get("maxzoom", 18))
        tile_template = self._tile_template_for(source_name, tile_base_url)

        raster_paint: dict[str, Any] = {
            "raster-fade-duration": 80,
            "raster-resampling": "linear",
            "raster-opacity": 1.0 if (is_sat or is_s2 or is_night or is_classic) else 0.96,
        }
        if is_sat or is_s2:
            raster_paint.update({
                "raster-contrast": 0.04,
                "raster-saturation": 0.06,
                "raster-brightness-max": 0.94,
            })
        elif is_night:
            raster_paint.update({
                "raster-contrast": 0.14,
                "raster-saturation": -0.08,
                "raster-brightness-max": 0.86,
            })
        elif is_classic:
            raster_paint.update({
                "raster-contrast": 0.03,
                "raster-saturation": 0.03,
                "raster-brightness-max": 0.96,
            })
        else:
            if eff_theme == "muji_paper":
                raster_paint.update({"raster-saturation": -0.22, "raster-brightness-min": 0.04, "raster-brightness-max": 0.95, "raster-contrast": -0.04})
            elif eff_theme == "dusk_amber":
                raster_paint.update({"raster-saturation": -0.16, "raster-hue-rotate": -8, "raster-brightness-max": 0.93})
            elif eff_theme == "classical_copper":
                raster_paint.update({"raster-saturation": -0.30, "raster-contrast": 0.04, "raster-brightness-min": 0.02, "raster-brightness-max": 0.95})
            elif eff_theme == "courtyard_sage":
                raster_paint.update({"raster-saturation": -0.12, "raster-hue-rotate": 8, "raster-brightness-min": 0.03, "raster-brightness-max": 0.95})
            elif eff_theme == "starlight_blueprint":
                raster_paint.update({"raster-saturation": -0.45, "raster-brightness-max": 0.44, "raster-contrast": 0.14, "raster-hue-rotate": 180})

        sources: dict[str, Any] = {
            "companion-basemap": {
                "type": "raster",
                "tiles": [tile_template],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": max_z,
                "attribution": ALLOWED_OPEN_TILE_SOURCES[source_name]["attribution"],
            },
            **self._build_terrain_dem_sources(tile_base_url),
        }

        layers: list[dict[str, Any]] = [
            {
                "id": "background",
                "type": "background",
                "paint": {"background-color": "#030712" if (is_sat or is_s2 or is_night) else tokens["bg"]},
            },
            {
                "id": "companion-basemap-layer",
                "type": "raster",
                "source": "companion-basemap",
                "minzoom": 0,
                "maxzoom": 22,
                "paint": raster_paint,
            },
        ]

        # Real NASA VIIRS Black Marble city lights on Night Globe (blends seamlessly into street dark basemap at z>=8)
        if is_night:
            sources["nasa-black-marble"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("nasa_black_marble", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 8,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["nasa_black_marble"]["attribution"],
            }
            layers.append(
                {
                    "id": "nasa-black-marble-layer",
                    "type": "raster",
                    "source": "nasa-black-marble",
                    "minzoom": 0,
                    "maxzoom": 13,
                    "paint": {
                        "raster-fade-duration": 80,
                        "raster-opacity": ["interpolate", ["linear"], ["zoom"], 0, 1.0, 7.0, 0.94, 9.2, 0.16, 11.5, 0.0],
                        "raster-contrast": 0.12,
                        "raster-brightness-max": 0.96,
                    },
                }
            )

        layers.append(
            self._build_hillshade_layer(
                exaggeration=0.20 if (is_sat or is_s2) else (0.18 if is_night else 0.16),
                night=is_night,
            )
        )

        label_layers: list[str] = []
        if is_sat:
            sources["esri-ref-transport"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("esri_ref_transport", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 18,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["esri_ref_transport"]["attribution"],
            }
            sources["esri-ref-labels"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("esri_ref_labels", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 18,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["esri_ref_labels"]["attribution"],
            }
            layers.append(
                {
                    "id": "world-ref-transport",
                    "type": "raster",
                    "source": "esri-ref-transport",
                    "minzoom": 6,
                    "maxzoom": 22,
                    "paint": {"raster-opacity": 0.64, "raster-fade-duration": 80},
                }
            )
            layers.append(
                {
                    "id": "world-ref-labels",
                    "type": "raster",
                    "source": "esri-ref-labels",
                    "minzoom": 4,
                    "maxzoom": 22,
                    "paint": {"raster-opacity": 0.88, "raster-fade-duration": 80},
                }
            )
            label_layers = ["world-ref-transport", "world-ref-labels"]
        elif is_s2:
            sources["esri-ref-labels"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("esri_ref_labels", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 18,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["esri_ref_labels"]["attribution"],
            }
            layers.append(
                {
                    "id": "world-ref-labels",
                    "type": "raster",
                    "source": "esri-ref-labels",
                    "minzoom": 4,
                    "maxzoom": 22,
                    "paint": {"raster-opacity": 0.88, "raster-fade-duration": 80},
                }
            )
            label_layers = ["world-ref-labels"]
        elif is_night:
            sources["world-night-labels"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("esri_dark_gray_ref", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 16,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["esri_dark_gray_ref"]["attribution"],
            }
            layers.append(
                {
                    "id": "world-ref-labels",
                    "type": "raster",
                    "source": "world-night-labels",
                    "minzoom": 4,
                    "maxzoom": 22,
                    "paint": {"raster-opacity": 0.90, "raster-fade-duration": 80},
                }
            )
            label_layers = ["world-ref-labels"]

        style_mode = (
            "satellite"
            if is_sat
            else ("sentinel2" if is_s2 else ("night" if is_night else ("classic" if is_classic else "raster")))
        )
        return {
            "version": 8,
            "name": f"MapCompanion · {theme_id} · {style_mode}",
            "metadata": {
                "mc_style_mode": style_mode,
                "mc_max_zoom": 19.0 if (is_sat or is_night or is_classic) else 18.5,
                "mc_source_maxzoom": max_z,
                "mc_has_3d_buildings": False,
                "mc_has_terrain": True,
                "mc_terrain_source": "world-terrain-dem",
                "mc_terrain_exaggeration": 1.35,
                "mc_has_labels_overlay": bool(label_layers),
                "mc_labels_layers": label_layers,
                "mc_has_nasa_black_marble": bool(is_night),
            },
            "projection": {"type": "globe"},
            "sky": self._build_sky_config(theme_id, satellite=(is_sat or is_s2), night=is_night),
            "light": {
                "anchor": "viewport",
                "color": "#9bbcf0" if is_night else "#f5efe4",
                "intensity": 0.24 if is_night else 0.30,
                "position": [1.2, 210, 42],
            },
            "sources": sources,
            "layers": layers,
        }

    def _enhance_openfreemap_style(
        self,
        raw_style: dict[str, Any],
        *,
        theme_id: str,
        tile_base_url: str,
        resolved_sources: dict[str, dict[str, Any]] | None = None,
        style_mode: str = "vector3d",
    ) -> dict[str, Any]:
        """Rewrite OpenFreeMap style (Liberty/Dark/Bright) for local cached proxy, 3D Globe, Terrarium DEM, NASA Night & 3D buildings."""
        eff_theme = resolve_tile_theme_id(theme_id)
        tokens = THEME_STYLE_TOKENS.get(eff_theme, THEME_STYLE_TOKENS["muji_paper"])
        is_night = style_mode == "night"
        is_classic = style_mode == "classic"
        style = copy.deepcopy(raw_style)
        style["projection"] = {"type": "globe"}
        style["sky"] = self._build_sky_config(theme_id, satellite=False, night=is_night)
        style["light"] = {
            "anchor": "viewport",
            "color": "#a8c7fa" if (is_night or eff_theme == "starlight_blueprint") else "#f7f1e6",
            "intensity": 0.28 if is_night else 0.34,
            "position": [1.2, 210, 42],
        }

        # Rewrite top-level sprite & glyphs through our SSRF-safe cached proxy
        if isinstance(style.get("sprite"), str) and style["sprite"].startswith("https://"):
            style["sprite"] = self._proxy_url_for(style["sprite"], tile_base_url)
        elif isinstance(style.get("sprite"), list):
            for entry in style["sprite"]:
                if isinstance(entry, dict) and isinstance(entry.get("url"), str) and entry["url"].startswith("https://"):
                    entry["url"] = self._proxy_url_for(entry["url"], tile_base_url)
        if isinstance(style.get("glyphs"), str) and style["glyphs"].startswith("https://"):
            style["glyphs"] = self._proxy_url_for(style["glyphs"], tile_base_url)

        # Rewrite vector sources + inline TileJSON tiles + clamp maxzoom=14 for razor-sharp overzoom
        sources = style.get("sources")
        if not isinstance(sources, dict):
            sources = {}
            style["sources"] = sources
        vector_source_id = "openmaptiles"
        for src_id, src_def in list(sources.items()):
            if not isinstance(src_def, dict):
                continue
            if src_def.get("type") == "vector":
                vector_source_id = src_id
            if resolved_sources and src_id in resolved_sources:
                tilejson = resolved_sources[src_id]
                merged = {k: v for k, v in src_def.items() if k != "url"}
                if isinstance(tilejson.get("tiles"), list):
                    merged["tiles"] = [
                        self._proxy_url_for(u, tile_base_url) for u in tilejson["tiles"] if isinstance(u, str)
                    ]
                if tilejson.get("attribution"):
                    merged["attribution"] = tilejson["attribution"]
                if isinstance(tilejson.get("bounds"), list):
                    merged["bounds"] = tilejson["bounds"]
                merged["minzoom"] = int(tilejson.get("minzoom", merged.get("minzoom", 0)))
                merged["maxzoom"] = min(14, int(tilejson.get("maxzoom", merged.get("maxzoom", 14))))
                sources[src_id] = merged
            else:
                if isinstance(src_def.get("url"), str) and src_def["url"].startswith("https://"):
                    src_def["url"] = self._proxy_url_for(src_def["url"], tile_base_url)
                if isinstance(src_def.get("tiles"), list):
                    src_def["tiles"] = [
                        self._proxy_url_for(u, tile_base_url) for u in src_def["tiles"] if isinstance(u, str)
                    ]
                if src_def.get("type") == "vector":
                    src_def["maxzoom"] = min(14, int(src_def.get("maxzoom", 14)))

        # Attach FREE AWS Terrarium 3D terrain & hillshade DEM sources
        sources.update(self._build_terrain_dem_sources(tile_base_url))

        layers = style.get("layers")
        if not isinstance(layers, list):
            layers = []
            style["layers"] = layers

        # For Night mode: layer real NASA VIIRS Black Marble city lights (z0-z8) over OpenFreeMap Dark
        if is_night:
            sources["nasa-black-marble"] = {
                "type": "raster",
                "tiles": [self._tile_template_for("nasa_black_marble", tile_base_url)],
                "tileSize": 256,
                "minzoom": 0,
                "maxzoom": 8,
                "attribution": ALLOWED_OPEN_TILE_SOURCES["nasa_black_marble"]["attribution"],
            }
            bm_insert_idx = next(
                (i for i, lyr in enumerate(layers) if isinstance(lyr, dict) and lyr.get("type") == "symbol"),
                len(layers),
            )
            layers.insert(
                bm_insert_idx,
                {
                    "id": "nasa-black-marble-layer",
                    "type": "raster",
                    "source": "nasa-black-marble",
                    "minzoom": 0,
                    "maxzoom": 13,
                    "paint": {
                        "raster-fade-duration": 80,
                        "raster-opacity": ["interpolate", ["linear"], ["zoom"], 0, 1.0, 7.0, 0.94, 9.2, 0.14, 11.5, 0.0],
                        "raster-contrast": 0.12,
                        "raster-brightness-max": 0.96,
                    },
                },
            )

        # Remove pale-white Natural Earth shaded raster overlay on vector3d so global view stays rich & crisp
        if style_mode == "vector3d":
            layers[:] = [
                lyr for lyr in layers
                if not (isinstance(lyr, dict) and str(lyr.get("id") or "").lower() in ("natural_earth", "ne2_shaded"))
            ]
            sources.pop("ne2_shaded", None)

        # Insert subtle terrain hillshade above background/landcover and below roads/buildings
        if not any(isinstance(lyr, dict) and lyr.get("id") == "world-terrain-hillshade" for lyr in layers):
            insert_idx = min(2, len(layers))
            for idx, lyr in enumerate(layers):
                if isinstance(lyr, dict) and lyr.get("type") in ("line", "fill-extrusion", "symbol"):
                    insert_idx = idx
                    break
            hs_layer = self._build_hillshade_layer(
                exaggeration=0.15 if style_mode == "vector3d" else 0.18,
                night=(is_night or eff_theme == "starlight_blueprint"),
            )
            hs_layer["minzoom"] = 6
            if style_mode == "vector3d":
                hs_layer["maxzoom"] = 12
            layers.insert(insert_idx, hs_layer)

        is_dark_style = is_night or eff_theme == "starlight_blueprint"
        if style_mode == "vector3d" and not is_dark_style:
            style["sky"] = {
                "sky-color": tokens.get("sky", "#b9d4ea"),
                "horizon-color": tokens.get("horizon", "#f2ece0"),
                "fog-color": tokens.get("fog", "#ece5d8"),
                "sky-horizon-blend": 0.44,
                "horizon-fog-blend": 0.24,
                "fog-ground-blend": 0.32,
                "atmosphere-blend": 0,
            }
        elif is_dark_style:
            style["sky"] = {
                "sky-color": "#071020",
                "horizon-color": "#182b4a",
                "fog-color": "#101d34",
                "sky-horizon-blend": 0.50,
                "horizon-fog-blend": 0.24,
                "fog-ground-blend": 0.42,
                "atmosphere-blend": 0,
            }

        bldg_height = ["to-number", ["get", "render_height"], ["get", "height"], 12]
        bldg_base = ["to-number", ["get", "render_min_height"], ["get", "min_height"], 0]
        height_ramp: list[Any] = [
            "interpolate",
            ["linear"],
            bldg_height,
            0,
            "#1c2940" if is_dark_style else tokens["building_base"],
            16,
            "#263957" if is_dark_style else tokens["building_mid"],
            38,
            "#38527a" if is_dark_style else tokens["building_tall"],
            65,
            "#c99d62" if is_dark_style else tokens.get("building_landmark", "#e6cfb3"),
        ]
        # Soft calibrated OSM architectural colour pass-through on light vector3d
        # (preserves real cream/ochre/terracotta/patina landmarks while blocking neon/clashing hues)
        bldg_color: Any = (
            height_ramp
            if is_dark_style
            else [
                "match",
                ["downcase", ["coalesce", ["get", "colour"], ""]],
                ["white", "whitesmoke", "floralwhite", "ivory", "seashell", "oldlace"],
                "#f6f1e7",
                ["cream", "beige", "linen", "cornsilk", "antiquewhite", "bisque", "blanchedalmond", "papayawhip"],
                "#efe4cf",
                ["yellow", "lightyellow", "lemonchiffon", "khaki", "wheat", "moccasin", "navajowhite", "ochre", "gold"],
                "#eedeb8",
                ["sand", "tan", "burlywood", "peachpuff", "sandybrown"],
                "#e6d1b5",
                ["terracotta", "sienna", "peru", "salmon", "orange", "coral", "red", "darkred", "brown", "rosybrown"],
                "#dfb99b",
                ["grey", "gray", "lightgray", "lightgrey", "silver", "gainsboro", "stone"],
                "#e2dcd1",
                ["green", "lightgreen", "sage", "olive", "copper", "turquoise"],
                "#cfd9ce",
                height_ramp,
            ]
        )
        bldg_paint = {
            "fill-extrusion-color": bldg_color,
            "fill-extrusion-height": [
                "interpolate",
                ["linear"],
                ["zoom"],
                13.8,
                0,
                15.0,
                bldg_height,
            ],
            "fill-extrusion-base": [
                "interpolate",
                ["linear"],
                ["zoom"],
                13.8,
                0,
                15.0,
                bldg_base,
            ],
            "fill-extrusion-opacity": 1.0,
            "fill-extrusion-vertical-gradient": True,
        }

        has_extrusion = False
        has_ao_shadow = any(isinstance(lyr, dict) and lyr.get("id") == "building-ao-shadow" for lyr in layers)
        first_2d_bldg_idx: int | None = None
        zh_text_field = [
            "let",
            "raw",
            [
                "coalesce",
                ["get", "name:zh-Hans"],
                ["get", "name:zh"],
                ["get", "name_zh"],
                ["get", "name:latin"],
                ["get", "name"],
                "",
            ],
            [
                "let",
                "s1",
                [
                    "case",
                    [">=", ["index-of", "/", ["var", "raw"]], 0],
                    ["slice", ["var", "raw"], 0, ["index-of", "/", ["var", "raw"]]],
                    ["var", "raw"],
                ],
                [
                    "let",
                    "s2",
                    [
                        "case",
                        [">=", ["index-of", ";", ["var", "s1"]], 0],
                        ["slice", ["var", "s1"], 0, ["index-of", ";", ["var", "s1"]]],
                        ["var", "s1"],
                    ],
                    [
                        "case",
                        [">=", ["index-of", "；", ["var", "s2"]], 0],
                        ["slice", ["var", "s2"], 0, ["index-of", "；", ["var", "s2"]]],
                        [
                            "case",
                            [">=", ["index-of", "／", ["var", "s2"]], 0],
                            ["slice", ["var", "s2"], 0, ["index-of", "／", ["var", "s2"]]],
                            ["var", "s2"],
                        ],
                    ],
                ],
            ],
        ]
        def _guard_nullable_numeric_filter(expr: Any) -> Any:
            if not isinstance(expr, list) or not expr:
                return expr
            op = expr[0]
            if (
                op in ("<", "<=", ">", ">=")
                and len(expr) == 3
                and isinstance(expr[1], list)
                and len(expr[1]) == 2
                and expr[1][0] == "get"
                and isinstance(expr[1][1], str)
                and isinstance(expr[2], (int, float))
                and not isinstance(expr[2], bool)
            ):
                return ["all", ["==", ["typeof", expr[1]], "number"], expr]
            if op in ("all", "any", "!", "case"):
                return [op] + [_guard_nullable_numeric_filter(arg) for arg in expr[1:]]
            return expr

        for idx, layer in enumerate(layers):
            if not isinstance(layer, dict):
                continue
            if isinstance(layer.get("filter"), list):
                layer["filter"] = _guard_nullable_numeric_filter(layer["filter"])
            lid = str(layer.get("id") or "").lower()
            ltype = layer.get("type")
            if is_dark_style and ltype == "fill":
                raw_paint = layer.get("paint")
                if isinstance(raw_paint, dict) and "fill-pattern" in raw_paint:
                    fill_pat = raw_paint.get("fill-pattern")
                    if fill_pat == "wood-pattern" or (
                        isinstance(fill_pat, list)
                        and "wood-pattern" in json.dumps(fill_pat, ensure_ascii=False)
                    ):
                        cleaned_paint = dict(raw_paint)
                        cleaned_paint.pop("fill-pattern", None)
                        cleaned_paint.setdefault("fill-color", "#0f1e22")
                        layer["paint"] = cleaned_paint
            if ltype == "fill-extrusion":
                has_extrusion = True
                layer["minzoom"] = 13.5
                layer["filter"] = ["!=", ["get", "hide_3d"], True]
                layer["paint"] = {**(layer.get("paint") or {}), **bldg_paint}
            elif ltype == "fill" and (
                layer.get("source-layer") == "building" or lid in ("building", "building-top", "building-2d")
            ):
                if first_2d_bldg_idx is None:
                    first_2d_bldg_idx = idx
                layer["paint"] = {
                    **(layer.get("paint") or {}),
                    "fill-color": "#172236" if is_dark_style else "#ddd3c2",
                    "fill-outline-color": "rgba(120, 152, 200, 0.18)" if is_dark_style else "rgba(110, 92, 68, 0.26)",
                }
            elif ltype == "symbol":
                layout = layer.get("layout")
                if isinstance(layout, dict) and "text-field" in layout:
                    tf_text = json.dumps(layout["text-field"], ensure_ascii=False)
                    if "name" in tf_text:
                        layout["text-field"] = zh_text_field
                    paint = dict(layer.get("paint") or {})
                    if not is_dark_style and style_mode == "vector3d":
                        paint["text-halo-color"] = "rgba(252, 248, 240, 0.92)"
                        paint["text-halo-width"] = max(float(paint.get("text-halo-width") or 0), 1.8) if isinstance(paint.get("text-halo-width"), (int, float)) else 1.8
                        paint["text-halo-blur"] = 0.6
                    elif is_dark_style:
                        if "shield" not in lid:
                            paint["text-color"] = "#edf3ff"
                        paint["text-halo-color"] = "#0a1222"
                        paint["text-halo-width"] = 1.35
                        paint["text-halo-blur"] = 0.35
                        is_road_label = (
                            layer.get("source-layer") == "transportation_name"
                            or "road" in lid
                            or "highway" in lid
                        )
                        if is_road_label:
                            ts = layout.get("text-size")
                            if ts is None:
                                layout["text-size"] = 13
                            elif isinstance(ts, (int, float)):
                                layout["text-size"] = max(13, ts)
                            elif isinstance(ts, list) and len(ts) >= 5 and ts[0] == "interpolate":
                                lifted = list(ts)
                                for k in range(4, len(lifted), 2):
                                    if isinstance(lifted[k], (int, float)) and lifted[k] < 13:
                                        lifted[k] = 13
                                layout["text-size"] = lifted
                            layout.setdefault("symbol-spacing", 340)
                            layout.setdefault("text-padding", 4)
                    layer["paint"] = paint
            elif is_dark_style and ltype == "line":
                flt_text = json.dumps(layer.get("filter") or "", ensure_ascii=False).lower()
                if "rail" in lid or "railway" in flt_text or '"rail"' in flt_text:
                    paint = dict(layer.get("paint") or {})
                    paint["line-color"] = "#4e668a"
                    paint["line-opacity"] = 0.55
                    layer["paint"] = paint
            elif ltype == "background":
                if is_night:
                    layer["paint"] = {**(layer.get("paint") or {}), "background-color": "#060b16"}
                elif eff_theme == "starlight_blueprint":
                    layer["paint"] = {**(layer.get("paint") or {}), "background-color": "#0d1626"}
                elif style_mode == "vector3d":
                    layer["paint"] = {**(layer.get("paint") or {}), "background-color": "#ebe6da"}
            elif style_mode == "vector3d" and ltype == "fill" and "water" in lid and eff_theme != "starlight_blueprint":
                paint = dict(layer.get("paint") or {})
                if "fill-color" in paint:
                    paint["fill-color"] = [
                        "interpolate",
                        ["linear"],
                        ["zoom"],
                        0,
                        "#2b6cb0",
                        4,
                        "#3b82c4",
                        10,
                        "#6ca6d6",
                    ]
                    layer["paint"] = paint

        # Low-cost 2D contact AO shadow directly beneath building footprints (smooth z14.0->14.8 ramp)
        if not has_ao_shadow and not is_classic and vector_source_id in sources:
            ao_layer = {
                "id": "building-ao-shadow",
                "type": "fill",
                "source": vector_source_id,
                "source-layer": "building",
                "minzoom": 14.0,
                "paint": {
                    "fill-color": "rgba(4, 8, 18, 0.28)" if is_dark_style else "rgba(92, 74, 52, 0.14)",
                    "fill-opacity": ["interpolate", ["linear"], ["zoom"], 14.0, 0, 14.8, 1],
                    "fill-translate": [3, 3],
                    "fill-antialias": False,
                },
            }
            if first_2d_bldg_idx is not None:
                layers.insert(first_2d_bldg_idx, ao_layer)
            else:
                layers.append(ao_layer)

        if not has_extrusion and not is_classic:
            layers.append(
                {
                    "id": "building-3d",
                    "type": "fill-extrusion",
                    "source": vector_source_id,
                    "source-layer": "building",
                    "minzoom": 13.5,
                    "filter": ["!=", ["get", "hide_3d"], True],
                    "paint": bldg_paint,
                }
            )

        # Clean 3-way partition for BOTH light (Liberty) & dark (Dark/Blueprint) styles:
        # 1) Ground fills, roads, bridges, road_one_way* arrows, building-ao-shadow & 2D building fills BELOW building-3d
        # 2) ALL 3D fill-extrusion layers right above 2D buildings/bridges
        # 3) ALL text/POI/water/highway/place symbol labels strictly ABOVE building-3d
        extrusions = [lyr for lyr in layers if isinstance(lyr, dict) and lyr.get("type") == "fill-extrusion"]
        if extrusions:
            below_extrusions: list[Any] = []
            above_extrusions: list[Any] = []
            for lyr in layers:
                if not isinstance(lyr, dict):
                    below_extrusions.append(lyr)
                    continue
                ltype = lyr.get("type")
                if ltype == "fill-extrusion":
                    continue
                if ltype == "symbol":
                    lid = str(lyr.get("id") or "").lower()
                    layout = lyr.get("layout") if isinstance(lyr.get("layout"), dict) else {}
                    has_text_field = "text-field" in layout
                    is_road_surface_icon = (
                        "one_way" in lid
                        or "oneway" in lid
                        or (not has_text_field and "arrow" in lid)
                    )
                    if is_road_surface_icon:
                        below_extrusions.append(lyr)
                    else:
                        above_extrusions.append(lyr)
                else:
                    below_extrusions.append(lyr)
            layers[:] = below_extrusions + extrusions + above_extrusions

        layers[:] = consolidate_transportation_layers(layers)

        meta = dict(style.get("metadata") or {})
        meta.update(
            {
                "mc_style_mode": style_mode,
                "mc_max_zoom": 18.2 if style_mode == "vector3d" else 19.0,
                "mc_source_maxzoom": 14,
                "mc_has_3d_buildings": not is_classic,
                "mc_has_terrain": True,
                "mc_terrain_source": "world-terrain-dem",
                "mc_terrain_exaggeration": 1.35,
                "mc_has_labels_overlay": False,
                "mc_labels_layers": [],
                "mc_has_nasa_black_marble": is_night,
            }
        )
        style["metadata"] = meta
        return style

    async def _resolve_openfreemap_variant(
        self,
        style_url: str,
        *,
        theme_id: str,
        tile_base_url: str,
        style_mode: str,
    ) -> dict[str, Any]:
        raw_bytes, _ctype = await self.fetch_allowlisted_proxy_url(style_url)
        raw_style = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(raw_style, dict) or not raw_style.get("version"):
            raise ValueError("Invalid OpenFreeMap style document")

        resolved_sources: dict[str, dict[str, Any]] = {}
        for src_id, src_def in (raw_style.get("sources") or {}).items():
            if not isinstance(src_def, dict):
                continue
            src_url = src_def.get("url")
            if isinstance(src_url, str) and src_url.startswith("https://"):
                try:
                    tj_bytes, _ = await self.fetch_allowlisted_proxy_url(src_url)
                    tj_doc = json.loads(tj_bytes.decode("utf-8"))
                    if isinstance(tj_doc, dict) and isinstance(tj_doc.get("tiles"), list):
                        resolved_sources[src_id] = tj_doc
                except Exception as tj_exc:
                    diagnostics.logger.debug("OpenFreeMap TileJSON inline skipped for %s: %s", src_id, tj_exc)

        return self._enhance_openfreemap_style(
            raw_style,
            theme_id=theme_id,
            tile_base_url=tile_base_url,
            resolved_sources=resolved_sources,
            style_mode=style_mode,
        )

    @staticmethod
    def add_local_buildings(style, sources, theme_id):
        """Add building geometry from mounted city archives to the street globe."""
        if not sources:
            return
        tokens = THEME_STYLE_TOKENS.get(resolve_tile_theme_id(theme_id), THEME_STYLE_TOKENS["muji_paper"])
        height = ["to-number", ["get", "render_height"], ["get", "height"], 12]
        floor = ["to-number", ["get", "render_min_height"], ["get", "min_height"], 0]
        layers = style["layers"]
        insert_idx = next(
            (i for i, lyr in enumerate(layers) if isinstance(lyr, dict) and lyr.get("type") == "symbol"),
            len(layers),
        )
        for index, source in enumerate(sources):
            key = f"local-city-{index}"
            style["sources"][key] = source
            layers.insert(insert_idx + index, {
                "id": f"{key}-building-3d",
                "type": "fill-extrusion",
                "source": key,
                "source-layer": "building",
                "minzoom": 13.5,
                "filter": ["!=", ["get", "hide_3d"], True],
                "paint": {
                    "fill-extrusion-opacity": 1.0,
                    "fill-extrusion-vertical-gradient": True,
                    "fill-extrusion-height": ["interpolate", ["linear"], ["zoom"], 13.8, 0, 15.0, height],
                    "fill-extrusion-base": ["interpolate", ["linear"], ["zoom"], 13.8, 0, 15.0, floor],
                    "fill-extrusion-color": [
                        "interpolate", ["linear"], height,
                        0, tokens["building_base"],
                        16, tokens["building_mid"],
                        38, tokens["building_tall"],
                        65, tokens.get("building_landmark", "#e6cfb3"),
                    ],
                },
            })
        style["metadata"].update(mc_has_3d_buildings=True, mc_style_mode="vector3d")

    async def build_maplibre_style_resolved(
        self,
        theme_id: str = "muji_paper",
        tile_base_url: str = "/api",
        *,
        map_layer_mode: str = "vector3d",
    ) -> dict[str, Any]:
        """Resolve flagship 3D Vector (OpenFreeMap Liberty live viewport tiles), Zero-Key Night Globe (NASA VIIRS + OpenFreeMap Dark), Esri Satellite+Terrain, EOX Sentinel-2, or Classic."""
        mode = (map_layer_mode or "vector3d").strip().lower()
        if mode == "3d_buildings":
            mode = "vector3d"
        if mode in ("satellite", "sentinel2", "raster"):
            return self.build_maplibre_style(theme_id=theme_id, tile_base_url=tile_base_url, map_layer_mode=mode)

        if mode == "night":
            try:
                return await self._resolve_openfreemap_variant(
                    OPENFREEMAP_DARK_STYLE_URL,
                    theme_id=theme_id,
                    tile_base_url=tile_base_url,
                    style_mode="night",
                )
            except Exception as exc:
                diagnostics.logger.debug(
                    "OpenFreeMap Dark unavailable (%s); falling back to NASA Black Marble + Esri Dark Gray",
                    type(exc).__name__,
                )
                return self.build_maplibre_style(theme_id=theme_id, tile_base_url=tile_base_url, map_layer_mode="night")

        if mode == "classic":
            try:
                return await self._resolve_openfreemap_variant(
                    OPENFREEMAP_BRIGHT_STYLE_URL,
                    theme_id=theme_id,
                    tile_base_url=tile_base_url,
                    style_mode="classic",
                )
            except Exception as exc:
                diagnostics.logger.debug(
                    "OpenFreeMap Bright unavailable (%s); falling back to Esri Street Map",
                    type(exc).__name__,
                )
                return self.build_maplibre_style(theme_id=theme_id, tile_base_url=tile_base_url, map_layer_mode="classic")

        # Flagship vector3d: load & cache OpenFreeMap Dark (night/starlight theme) or Liberty (light themes)
        # + inline its TileJSON (live viewport only, zero bulk scraping)
        ofm_vector3d_url = (
            OPENFREEMAP_DARK_STYLE_URL
            if resolve_tile_theme_id(theme_id) == "starlight_blueprint"
            else OPENFREEMAP_LIBERTY_STYLE_URL
        )
        try:
            return await self._resolve_openfreemap_variant(
                ofm_vector3d_url,
                theme_id=theme_id,
                tile_base_url=tile_base_url,
                style_mode="vector3d",
            )
        except Exception as exc:
            diagnostics.logger.debug(
                "OpenFreeMap 3D vector style unavailable (%s); falling back to cached OSM raster",
                type(exc).__name__,
            )
            fallback = self.build_maplibre_style(
                theme_id=theme_id,
                tile_base_url=tile_base_url,
                map_layer_mode="raster",
            )
            fb_meta = fallback.setdefault("metadata", {})
            fb_meta["mc_style_mode"] = "raster_fallback"
            if (
                not self._probe_target()
                and not str(self.config.get("amap_js_key") or "").strip()
                and not self.is_amap_proxy_available()
            ):
                fb_meta["mc_fast_offline_recommended"] = True
            return fallback

    # --------------------------------------- Google 3D Session + 800 Hard Fuse
    def request_google_3d_session(
        self,
        *,
        force_new: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Issue or reuse a 3-hour Google Photorealistic 3D Tiles root session.

        STRICTLY ENFORCES:
        - 3-hour session reuse (zero extra billable session calls during active window)
        - Hard monthly budget fuse (default ``hard_cap = 800``): when
          ``used_count >= hard_cap``, returns ``allowed=False, fallback_tier="tier1_maplibre"``.
        """
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        month_key = self.current_month_key(now)
        hard_cap = max(0, int(self.config.get("google_3d_monthly_cap", 800)))
        api_key = str(self.config.get("google_3d_api_key") or "").strip()

        existing = self.storage.get_quota_record(
            self.GOOGLE_3D_PROVIDER,
            month_key,
            default_hard_cap=hard_cap,
        )

        if not api_key:
            return {
                "allowed": False,
                "reused": False,
                "session_token": "",
                "expires_at": "",
                "used_count": existing["used_count"],
                "hard_cap": hard_cap,
                "remaining": existing["remaining"],
                "fallback_tier": "tier1_maplibre",
                "message": "尚未配置 Google Photorealistic 3D API Key，已自动使用免费 MapLibre 3D 地球。",
            }

        # Reuse active 3-hour root session if valid
        if not force_new and existing["session_token"] and existing["session_expires_at"]:
            try:
                exp = datetime.fromisoformat(existing["session_expires_at"].replace("Z", "+00:00"))
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp > now + timedelta(minutes=2):
                    return {
                        "allowed": True,
                        "reused": True,
                        "session_token": existing["session_token"],
                        "expires_at": existing["session_expires_at"],
                        "used_count": existing["used_count"],
                        "hard_cap": hard_cap,
                        "remaining": existing["remaining"],
                        "fallback_tier": None,
                        "message": "复用当前 3 小时 Google 3D 根会话（未消耗新配额）。",
                    }
            except ValueError:
                pass

        # Hard monthly fuse check BEFORE issuing new session
        if existing["used_count"] >= hard_cap:
            return {
                "allowed": False,
                "reused": False,
                "session_token": "",
                "expires_at": "",
                "used_count": existing["used_count"],
                "hard_cap": hard_cap,
                "remaining": 0,
                "fallback_tier": "tier1_maplibre",
                "message": f"本月 Google 3D 会话已触及 {hard_cap} 次硬熔断上限，已安全切回免费 MapLibre 3D。",
            }

        new_token = f"g3d_sess_{uuid4().hex[:20]}"
        expires_at = (now + timedelta(hours=self.GOOGLE_3D_SESSION_HOURS)).isoformat(timespec="seconds")

        allowed, record = self.storage.increment_quota_atomic(
            provider=self.GOOGLE_3D_PROVIDER,
            month_key=month_key,
            hard_cap=hard_cap,
            session_token=new_token,
            session_expires_at=expires_at,
        )
        if not allowed:
            return {
                "allowed": False,
                "reused": False,
                "session_token": "",
                "expires_at": "",
                "used_count": record["used_count"],
                "hard_cap": hard_cap,
                "remaining": 0,
                "fallback_tier": "tier1_maplibre",
                "message": f"本月 Google 3D 会话已达 {hard_cap} 次硬熔断上限，已自动降级为 Tier 1 MapLibre 3D。",
            }

        return {
            "allowed": True,
            "reused": False,
            "session_token": record["session_token"],
            "expires_at": record["session_expires_at"],
            "used_count": record["used_count"],
            "hard_cap": hard_cap,
            "remaining": record["remaining"],
            "fallback_tier": None,
            "message": f"已签发 3 小时 Google 3D 根会话（本月已用 {record['used_count']}/{hard_cap}）。",
        }

    # ------------------------------------------------------------ POI / Geo Search
    def _get_cached_search(self, cache_key: str) -> list[dict[str, Any]] | None:
        hit = self._search_cache.get(cache_key)
        if hit is None:
            return None
        expires_at, rows = hit
        if time.monotonic() >= expires_at:
            self._search_cache.pop(cache_key, None)
            return None
        self._search_cache.move_to_end(cache_key)
        return copy.deepcopy(rows)

    def _put_cached_search(self, cache_key: str, rows: list[dict[str, Any]], *, ttl_seconds: float = 300.0) -> None:
        self._search_cache[cache_key] = (time.monotonic() + ttl_seconds, copy.deepcopy(rows))
        self._search_cache.move_to_end(cache_key)
        while len(self._search_cache) > 256:
            self._search_cache.popitem(last=False)

    _CITY_ALLOWED_OSM_TYPES: frozenset[str] = frozenset({
        "city",
        "town",
        "municipality",
        "administrative",
        "county",
        "prefecture",
        "province",
        "state",
        "district",
        "borough",
        "suburb",
        "locality",
        "village",
    })
    _CITY_REJECTED_KINDS: frozenset[str] = frozenset({
        "restaurant",
        "fast_food",
        "cafe",
        "bar",
        "pub",
        "shop",
        "supermarket",
        "mall",
        "hotel",
        "amenity",
        "street",
        "road",
        "residential",
        "highway",
        "building",
        "house",
        "railway",
        "station",
        "bus_stop",
        "parking",
        "tourism",
        "attraction",
        "leisure",
    })
    _CURATED_CITIES: tuple[dict[str, Any], ...] = _CANONICAL_CURATED_CITIES

    @classmethod
    def _normalize_city_token(cls, text: str) -> str:
        s = str(text or "").strip().lower()
        if len(s) > 2 and s.endswith("市"):
            return s[:-1]
        return s

    @classmethod
    def _rank_city_results(cls, query: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Filter non-city POIs and rank exact Chinese/local city name matches first."""
        q_raw = str(query or "").strip().lower()
        q_norm = cls._normalize_city_token(q_raw)
        has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in q_raw)

        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, item in enumerate(items):
            kind = str(item.get("kind") or "").strip().lower()
            if kind in cls._CITY_REJECTED_KINDS:
                continue
            name = str(item.get("name") or "").strip()
            city = str(item.get("city") or name).strip()
            region = str(item.get("region") or "").strip()
            n_low = name.lower()
            c_low = city.lower()
            n_norm = cls._normalize_city_token(n_low)
            c_norm = cls._normalize_city_token(c_low)
            r_low = region.lower()

            aliases = [
                cls._normalize_city_token(str(item.get(key) or "").lower())
                for key in ("en_name", "en", "zh_name", "ja_name", "asciiname", "matched_alias")
            ]
            score = 0
            if not q_norm:
                score = 10
            elif q_norm in aliases or n_norm == q_norm or c_norm == q_norm or n_low == q_raw or c_low == q_raw:
                score = 100
            elif n_norm.startswith(q_norm) or c_norm.startswith(q_norm):
                score = 75
            elif q_norm in n_norm or q_norm in c_norm or any(q_norm in alias for alias in aliases):
                score = 50
            elif q_norm in r_low:
                score = 20
            else:
                # Reject unrelated cities surfaced only because a restaurant/street matched the query!
                continue

            if item.get("source") == "city_atlas":
                score += 18
            if kind in ("city", "municipality", "administrative"):
                score += 12
            if has_cjk and ("中国" in region or "china" in r_low):
                score += 10
            scored.append((score, -idx, item))

        scored.sort(key=lambda t: (-t[0], -t[1]))
        return [item for _, _, item in scored]

    async def geo_search(
        self,
        query: str,
        *,
        local_places: list[PlaceNode] | None = None,
        lat: float | None = None,
        lng: float | None = None,
        city: str = "",
        limit: int = 12,
        mode: str = "all",
        purpose: str = "search",
    ) -> list[dict[str, Any]]:
        """Google-Earth style global search alias delegating to ``search_poi``."""
        return await self.search_poi(
            query,
            local_places=local_places,
            lat=lat,
            lng=lng,
            city=city,
            limit=limit,
            mode=mode, purpose=purpose,
        )

    async def search_poi(
        self,
        query: str,
        *,
        local_places: list[PlaceNode] | None = None,
        lat: float | None = None,
        lng: float | None = None,
        city: str = "",
        limit: int = 12,
        mode: str = "all",
        purpose: str = "search",
    ) -> list[dict[str, Any]]:
        """Search direct coords + active world places + curated placebook + AMap proxy / Nominatim / Photon.

        When ``mode == "city"``, switches to strict city-only geocoding: passes ``featureType=city``
        to Nominatim and ``osm_tag=place:city`` to Photon, filters out restaurants/streets/POIs,
        and ranks exact local/Chinese city name matches first.
        """
        if purpose not in ("search", "suggest", "calibrate"):
            raise ValueError("地名检索用途无效。")
        search_mode = "city" if str(mode or "").strip().lower() == "city" else "all"
        city_only = search_mode == "city"
        raw_q = (query or "").strip()
        q = raw_q.lower()
        q_norm = self._normalize_city_token(q)
        results: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        seen_city_buckets: dict[tuple[str, int, int], dict[str, Any]] = {}

        def _append(item: dict[str, Any]) -> None:
            norm_name = self._normalize_city_token(str(item.get("name") or "")) if city_only else str(item.get("name") or "").lower()
            lat_f = float(item.get("lat", 0.0))
            lng_f = float(item.get("lng", 0.0))
            stable_id = item.get("geonameid") or item.get("place_id")
            if stable_id:
                key = f"{item.get('source')}::{stable_id}"
            else:
                key = f"{norm_name}::{round(lat_f, 4)}::{round(lng_f, 4)}"
            if key in seen_names:
                return
            if city_only and norm_name:
                bucket = (norm_name, round(lat_f * 5), round(lng_f * 5))
                existing = seen_city_buckets.get(bucket)
                if existing is not None:
                    # Enrich existing cross-source city match without duplicating the same city.
                    if existing.get("source") == "city_atlas" and item.get("source") == "offline_geocoder_pack":
                        existing["source"] = "offline_geocoder_pack"
                    for field in ("en_name", "ja_name", "zh_name", "asciiname", "matched_alias", "geonameid", "country_code", "population"):
                        if not existing.get(field) and item.get(field):
                            existing[field] = item[field]
                    if not existing.get("timezone_known") and item.get("timezone_known") and item.get("timezone"):
                        existing["timezone"] = item["timezone"]
                        existing["timezone_known"] = True
                        existing["timezone_source"] = item.get("timezone_source") or "geocoder"
                    seen_names.add(key)
                    return
                seen_city_buckets[bucket] = item
            seen_names.add(key)
            if lat is not None and lng is not None and not city_only:
                item["distance_km"] = round(
                    haversine_km(lat, lng, lat_f, lng_f), 2
                )
            results.append(item)

        # 0. Direct coordinate query (e.g. "47.3769, 8.5417" or "54°50'31.79\"N 34°47'13.72\"E")
        coord_hit = parse_coordinate_query(raw_q)
        if coord_hit is not None:
            _append(coord_hit)

        if city_only:
            # City-only offline atlas matches (exact/substring on city or region, zero POI noise)
            for item in self._CURATED_CITIES:
                hay = " ".join(str(item.get(k) or "") for k in ("name", "city", "region", "en", "en_name", "ja_name")).lower()
                if not q_norm or q_norm in hay or q in hay:
                    tz_ok = is_valid_timezone(item.get("timezone"))
                    _append({
                        "source": "city_atlas",
                        "kind": "city",
                        "indoor_or_outdoor": "outdoor",
                        "timezone_known": tz_ok,
                        "timezone_source": "preset" if tz_ok else "unknown",
                        **item,
                    })
        else:
            # 1. Active world places
            for p in local_places or []:
                hay = f"{p.name} {p.city} {p.region_name} {p.subtitle} {p.summary} {p.kind}".lower()
                if not q or q in hay:
                    tz_ok = is_valid_timezone(p.timezone)
                    _append(
                        {
                            "source": "world",
                            "place_id": p.place_id,
                            "name": p.name,
                            "city": p.city,
                            "region": p.region_name,
                            "kind": p.kind,
                            "lat": p.lat,
                            "lng": p.lng,
                            "timezone": p.timezone,
                            "timezone_known": tz_ok,
                            "timezone_source": "world" if tz_ok else "unknown",
                            "indoor_or_outdoor": p.indoor_or_outdoor,
                        }
                    )

            # 2. Curated offline Chinese/global placebook
            for item in CURATED_PLACEBOOK:
                hay = f"{item['name']} {item['city']} {item['region']} {item['kind']}".lower()
                if not q or q in hay:
                    tz_ok = is_valid_timezone(item.get("timezone"))
                    _append({
                        "source": "placebook",
                        "timezone_known": tz_ok,
                        "timezone_source": "preset" if tz_ok else "unknown",
                        **item,
                    })

        # 2b. Installed offline bilingual geocoder expansion pack (pack_offline_geocoder_routing_v1, <1ms SQLite FTS5)
        pack_hits_count = 0
        if raw_q and coord_hit is None:
            try:
                # The search itself checks availability under its read lock.
                pack_hits = await asyncio.to_thread(
                    self.offline_geocoder.search,
                    raw_q,
                    limit=max(limit, 8),
                    city_only=city_only,
                )
                if city_only:
                    pack_hits = self._rank_city_results(raw_q, pack_hits)
                for item in pack_hits:
                    _append(item)
                pack_hits_count = sum(1 for row in results if row.get("source") == "offline_geocoder_pack")
            except Exception as exc:
                diagnostics.logger.debug("Offline geocoder pack search skipped: %s", type(exc).__name__)

        # 3. Online search enrichment with 5-min LRU cache for instant repeat queries
        own_amap_key_fast = str(self.config.get("amap_js_key") or "").strip()
        skip_online_for_pack = bool(
            city_only and pack_hits_count > 0 and not own_amap_key_fast and not self.is_amap_proxy_available()
        )
        if raw_q and coord_hit is None and len(results) < limit and not skip_online_for_pack and purpose != "suggest":
            revision = self._search_revision
            cache_key = json.dumps((
                revision, purpose, self.is_amap_proxy_available(), search_mode, q,
                city.strip().lower() if not city_only else "",
                round(lat, 1) if lat is not None and not city_only else None,
                round(lng, 1) if lng is not None and not city_only else None, limit,
            ))
            cached_online = self._get_cached_search(cache_key)
            if cached_online is not None:
                for item in cached_online:
                    _append(item)
            else:
                online_hits: list[dict[str, Any]] = []
                # 3a. Own AMap key direct REST query (JS Key + jscode or Web Service Key), with proxy fallback
                own_amap_key = str(self.config.get("amap_js_key") or "").strip()
                if own_amap_key:
                    if city_only:
                        geo_hit = await self._geocode_amap_direct(raw_q)
                        if geo_hit and geo_hit.get("lat") is not None and geo_hit.get("lng") is not None:
                            cname = str(geo_hit.get("city") or raw_q).strip()
                            online_hits.append(
                                {
                                    "source": "amap_direct",
                                    "name": cname,
                                    "city": cname,
                                    "region": str(geo_hit.get("formatted_address") or "中国"),
                                    "kind": "city",
                                    "lat": geo_hit["lat"],
                                    "lng": geo_hit["lng"],
                                    "timezone": "Asia/Shanghai",
                                    "timezone_known": True,
                                    "timezone_source": "amap",
                                    "indoor_or_outdoor": "outdoor",
                                }
                            )
                    else:
                        amap_items = await self._search_amap_direct(
                            raw_q, city=city, limit=limit - len(results)
                        )
                        online_hits.extend(amap_items)

                if revision == self._search_revision and not online_hits and self.is_amap_proxy_available():
                    if city_only:
                        geo_hit = await self.geocode_via_proxy(raw_q)
                        if geo_hit and geo_hit.get("lat") is not None and geo_hit.get("lng") is not None:
                            cname = str(geo_hit.get("city") or raw_q).strip()
                            online_hits.append(
                                {
                                    "source": "amap_server_proxy",
                                    "name": cname,
                                    "city": cname,
                                    "region": str(geo_hit.get("formatted_address") or "中国"),
                                    "kind": "city",
                                    "lat": geo_hit["lat"],
                                    "lng": geo_hit["lng"],
                                    "timezone": "Asia/Shanghai",
                                    "timezone_known": True,
                                    "timezone_source": "amap",
                                    "indoor_or_outdoor": "outdoor",
                                }
                            )
                    else:
                        amap_items = await self._search_amap_via_proxy(
                            raw_q, city=city, limit=limit - len(results)
                        )
                        online_hits.extend(amap_items)

                # 3b. Nominatim (zh-CN bilingual) + Photon online enrichment:
                # Try when proxy is reachable, OR directly (short timeout + circuit breaker) when no proxy_url is configured
                # and no domestic AMap hit already satisfied the query (supports overseas direct & TUN/virtual-NIC proxy users).
                if purpose == "search" and revision == self._search_revision and len(results) + len(online_hits) < limit:
                    has_proxy_cfg = bool(self._probe_target())
                    proxy_ok = await self.probe_proxy()
                    direct_allowed = (
                        not has_proxy_cfg
                        and not online_hits
                        and not own_amap_key
                        and not self.is_amap_proxy_available()
                        and time.monotonic() >= self._direct_geocode_fail_until
                    )
                    if proxy_ok or direct_allowed:
                        direct_only = direct_allowed and not proxy_ok
                        req_timeout = 3.5 if direct_only else 4.0
                        nom_ok, nom_items = await self._search_nominatim_status(
                            raw_q,
                            limit=limit - len(results) - len(online_hits),
                            city_only=city_only,
                            timeout_seconds=req_timeout,
                        )
                        online_hits.extend(nom_items)
                        photon_ok = True
                        if revision == self._search_revision and len(results) + len(online_hits) < limit:
                            photon_ok, photon_items = await self._search_photon_status(
                                raw_q,
                                lat=None if city_only else lat,
                                lng=None if city_only else lng,
                                limit=limit - len(results) - len(online_hits),
                                city_only=city_only,
                                timeout_seconds=req_timeout,
                            )
                            online_hits.extend(photon_items)
                        if direct_only:
                            if not nom_ok and not photon_ok:
                                self._direct_geocode_fail_until = time.monotonic() + 180.0
                            else:
                                self._direct_geocode_fail_until = 0.0

                if city_only:
                    online_hits = self._rank_city_results(raw_q, online_hits)

                if online_hits and revision == self._search_revision:
                    self._put_cached_search(cache_key, online_hits)
                    for item in online_hits:
                        _append(item)

        if city_only and coord_hit is None:
            results = self._rank_city_results(raw_q, results)
        return results[:limit]

    # Official AMap v3 6-digit POI typecode 4-digit prefix taxonomy (zero ad-hoc name wordlists).
    _AMAP_TYPECODE_PREFIX_TO_KIND: tuple[tuple[str, str], ...] = (
        ("1501", "airport"),
        ("1502", "station"),
        ("1503", "station"),
        ("1504", "station"),
        ("1505", "station"),
        ("1506", "station"),
        ("1507", "station"),
        ("0505", "cafe"),
        ("0506", "teahouse"),
        ("0608", "bookstore"),
        ("1405", "bookstore"),
        ("1001", "hotel"),
        ("1002", "hotel"),
        ("1101", "park"),
        ("1102", "park"),
        ("1401", "studio"),
        ("1402", "studio"),
        ("1403", "studio"),
        ("1406", "studio"),
        ("1412", "studio"),
    )
    # Fallback mapping strictly for AMap's structured semicolon-delimited category labels when typecode is absent.
    _AMAP_TAXONOMY_LABEL_TO_KIND: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("airport", ("机场相关", "飞机场", "航站楼")),
        ("station", ("地铁站", "火车站", "高铁站", "长途汽车站", "公交车站", "港口码头")),
        ("cafe", ("咖啡厅",)),
        ("teahouse", ("茶艺馆", "冷饮店")),
        ("bookstore", ("图书音像店", "书店", "图书馆")),
        ("hotel", ("宾馆酒店", "旅馆招待所", "住宿服务")),
        ("park", ("公园广场", "风景名胜")),
        ("studio", ("科教文化服务", "美术馆", "博物馆", "学校", "高等院校")),
    )

    @classmethod
    def _map_amap_poi_kind(cls, raw_type: str, name: str = "", typecode: str = "") -> str:
        # 1. Primary: official AMap 6-digit structured typecode (may be pipe-separated for multi-category POIs)
        raw_tc = str(typecode or "").strip()
        if raw_tc:
            for code in raw_tc.split("|"):
                digits = code.strip()
                if len(digits) >= 4:
                    prefix4 = digits[:4]
                    for tc_prefix, kind in cls._AMAP_TYPECODE_PREFIX_TO_KIND:
                        if prefix4 == tc_prefix:
                            return kind
        # 2. Fallback: AMap's structured `major;mid;sub` category segments (never duplicated)
        segments = {seg.strip() for seg in str(raw_type or "").replace("|", ";").split(";") if seg.strip()}
        if segments:
            for kind, labels in cls._AMAP_TAXONOMY_LABEL_TO_KIND:
                if any(lbl in segments for lbl in labels):
                    return kind
        return "landmark"

    def _amap_direct_auth_params(self) -> dict[str, str]:
        key = str(self.config.get("amap_js_key") or "").strip()
        if not key:
            return {}
        params: dict[str, str] = {"key": key}
        sc = str(self.config.get("amap_security_code") or "").strip()
        if sc:
            params["s"] = "rsv3"
            params["jscode"] = sc
        return params

    async def _search_amap_direct(
        self,
        query: str,
        *,
        city: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Query AMap v3 place/text directly with user's AMap key (GCJ-02 -> WGS-84)."""
        auth = self._amap_direct_auth_params()
        if not auth or not query:
            return []
        params: dict[str, Any] = {
            **auth,
            "keywords": query,
            "offset": str(max(1, min(12, int(limit)))),
            "page": "1",
            "extensions": "base",
        }
        clean_city = (city or "").strip()
        if clean_city and clean_city not in ("你的城市", "未知"):
            params["city"] = clean_city

        async def _fetch_pois(kw: str) -> list[dict[str, Any]]:
            q_params = {**params, "keywords": kw}
            try:
                status, raw_body, _ = await http_get_bytes(
                    "https://restapi.amap.com/v3/place/text",
                    proxy_url=self._effective_proxy_url(),
                    bypass_domains=self._bypass_domains(),
                    params=q_params,
                    timeout_seconds=5.0,
                    max_bytes=512 * 1024,
                )
                if status != 200:
                    return []
                data = json.loads(raw_body.decode("utf-8"))
            except Exception as exc:
                diagnostics.logger.debug("Direct AMap place/text search skipped: %s", type(exc).__name__)
                return []
            if not isinstance(data, dict) or str(data.get("status") or "") != "1":
                diagnostics.logger.debug(
                    "Direct AMap place/text non-OK: info=%s infocode=%s",
                    data.get("info") if isinstance(data, dict) else "",
                    data.get("infocode") if isinstance(data, dict) else "",
                )
                return []
            return [x for x in (data.get("pois") or []) if isinstance(x, dict)]

        raw_pois = await _fetch_pois(query)
        if not raw_pois and " " in query.strip():
            collapsed = " ".join(query.split())
            no_space = collapsed.replace(" ", "")
            raw_pois = await _fetch_pois(no_space)
            if not raw_pois and len(collapsed.split()) > 1:
                raw_pois = await _fetch_pois(collapsed.split()[0])

        found: list[dict[str, Any]] = []
        for item in raw_pois:
            name = str(item.get("name") or "").strip()
            loc = str(item.get("location") or "").strip()
            if not name or "," not in loc:
                continue
            try:
                lng_s, lat_s = loc.split(",", 1)
                gcj_lat = float(lat_s)
                gcj_lng = float(lng_s)
            except (TypeError, ValueError):
                continue
            wgs_lat, wgs_lng = gcj02_to_wgs84(gcj_lat, gcj_lng)
            city_val = item.get("cityname")
            if isinstance(city_val, list):
                city_val = city_val[0] if city_val else ""
            district_val = item.get("adname")
            if isinstance(district_val, list):
                district_val = district_val[0] if district_val else ""
            prov_val = item.get("pname")
            if isinstance(prov_val, list):
                prov_val = prov_val[0] if prov_val else ""
            addr_val = item.get("address")
            if isinstance(addr_val, list):
                addr_val = addr_val[0] if addr_val else ""
            region_str = " · ".join(
                p for p in (str(prov_val or "").strip(), str(district_val or "").strip()) if p
            ) or "中国"
            addr_str = str(addr_val or "").strip()
            found.append(
                {
                    "source": "amap_direct",
                    "name": name,
                    "city": str(city_val or "").strip(),
                    "region": region_str,
                    "address": addr_str,
                    "summary": f"{region_str} {addr_str}".strip(),
                    "kind": self._map_amap_poi_kind(
                        str(item.get("type") or ""),
                        name,
                        typecode=str(item.get("typecode") or ""),
                    ),
                    "lat": round(wgs_lat, 6),
                    "lng": round(wgs_lng, 6),
                    "gcj02_lat": round(gcj_lat, 6),
                    "gcj02_lng": round(gcj_lng, 6),
                    "timezone": "Asia/Shanghai",
                    "indoor_or_outdoor": "outdoor",
                }
            )
        return found

    async def _geocode_amap_direct(self, address: str, *, city: str = "") -> dict[str, Any] | None:
        """Geocode a China city/address directly via AMap v3 geocode/geo (GCJ-02 -> WGS-84)."""
        auth = self._amap_direct_auth_params()
        clean_addr = (address or "").strip()
        if not auth or not clean_addr:
            return None
        params: dict[str, Any] = {**auth, "address": clean_addr}
        if (city or "").strip():
            params["city"] = city.strip()
        try:
            status, raw_body, _ = await http_get_bytes(
                "https://restapi.amap.com/v3/geocode/geo",
                proxy_url=self._effective_proxy_url(),
                bypass_domains=self._bypass_domains(),
                params=params,
                timeout_seconds=5.0,
                max_bytes=256 * 1024,
            )
            if status != 200:
                return None
            data = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            diagnostics.logger.debug("Direct AMap geocode/geo skipped: %s", type(exc).__name__)
            return None

        if not isinstance(data, dict) or str(data.get("status") or "") != "1":
            return None
        geocodes = data.get("geocodes") or []
        if not geocodes or not isinstance(geocodes[0], dict):
            return None
        g0 = geocodes[0]
        loc = str(g0.get("location") or "").strip()
        if "," not in loc:
            return None
        try:
            lng_s, lat_s = loc.split(",", 1)
            gcj_lat = float(lat_s)
            gcj_lng = float(lng_s)
        except (TypeError, ValueError):
            return None
        w_lat, w_lng = gcj02_to_wgs84(gcj_lat, gcj_lng)
        city_val = g0.get("city")
        if isinstance(city_val, list):
            city_val = city_val[0] if city_val else ""
        prov_val = g0.get("province")
        if isinstance(prov_val, list):
            prov_val = prov_val[0] if prov_val else ""
        dist_val = g0.get("district")
        if isinstance(dist_val, list):
            dist_val = dist_val[0] if dist_val else ""
        resolved_city = str(city_val or "").strip()
        if not resolved_city:
            if dist_val:
                resolved_city = str(dist_val).strip()
            else:
                fa = str(g0.get("formatted_address") or "").strip()
                pv = str(prov_val or "").strip()
                if fa and pv and fa.startswith(pv) and len(fa) > len(pv):
                    resolved_city = fa[len(pv):].strip()
                else:
                    resolved_city = pv or clean_addr
        return {
            "lat": round(w_lat, 6),
            "lng": round(w_lng, 6),
            "gcj02_lat": round(gcj_lat, 6),
            "gcj02_lng": round(gcj_lng, 6),
            "formatted_address": str(g0.get("formatted_address") or ""),
            "city": resolved_city,
            "district": str(dist_val or "").strip(),
            "source": "amap_direct",
        }

    async def _search_amap_via_proxy(
        self,
        query: str,
        *,
        city: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Invoke private_companion's server-side AMap POI proxy (GCJ-02 -> WGS-84)."""
        if self._amap_proxy is None or not query:
            return []
        try:
            resp = await self._amap_proxy(
                "poi_search",
                {"query": query, "city": city, "limit": max(1, min(12, int(limit)))},
            )
        except Exception as exc:
            diagnostics.logger.debug("Server-side AMap POI proxy fallback: %s", type(exc).__name__)
            return []
        if not isinstance(resp, dict) or not resp.get("ok"):
            return []
        raw_items = resp.get("items") or []
        found: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name or item.get("lat") is None or item.get("lng") is None:
                continue
            raw_lat = float(item["lat"])
            raw_lng = float(item["lng"])
            coord_sys = str(item.get("coord_system") or "gcj02").strip().lower()
            if coord_sys == "gcj02":
                wgs_lat, wgs_lng = gcj02_to_wgs84(raw_lat, raw_lng)
                gcj_lat, gcj_lng = raw_lat, raw_lng
            else:
                wgs_lat, wgs_lng = raw_lat, raw_lng
                gcj_lat, gcj_lng = wgs84_to_gcj02(raw_lat, raw_lng)
            found.append(
                {
                    "source": "amap_server_proxy",
                    "name": name,
                    "city": str(item.get("city") or ""),
                    "region": str(item.get("district") or "中国"),
                    "address": str(item.get("address") or ""),
                    "kind": str(item.get("type") or "landmark").split(";")[0] or "landmark",
                    "lat": round(wgs_lat, 6),
                    "lng": round(wgs_lng, 6),
                    "gcj02_lat": round(gcj_lat, 6),
                    "gcj02_lng": round(gcj_lng, 6),
                    "timezone": "Asia/Shanghai",
                    "indoor_or_outdoor": "outdoor",
                }
            )
        return found

    async def geocode_via_proxy(self, address: str, *, city: str = "") -> dict[str, Any] | None:
        """Geocode a China address via private_companion's server-side AMap proxy (returns WGS-84 & GCJ-02)."""
        if self._amap_proxy is None or not self.is_amap_proxy_available() or not (address or "").strip():
            return None
        try:
            resp = await self._amap_proxy("geo", {"address": address.strip(), "city": city.strip()})
        except Exception:
            return None
        if not isinstance(resp, dict) or not resp.get("ok") or not isinstance(resp.get("result"), dict):
            return None
        res = resp["result"]
        if res.get("lat") is None or res.get("lng") is None:
            return None
        g_lat, g_lng = float(res["lat"]), float(res["lng"])
        w_lat, w_lng = gcj02_to_wgs84(g_lat, g_lng)
        return {
            "lat": round(w_lat, 6),
            "lng": round(w_lng, 6),
            "gcj02_lat": round(g_lat, 6),
            "gcj02_lng": round(g_lng, 6),
            "formatted_address": str(res.get("formatted_address") or ""),
            "city": str(res.get("city") or res.get("province") or ""),
            "district": str(res.get("district") or ""),
            "source": "amap_server_proxy",
        }

    async def regeo_via_proxy(
        self,
        lat: float,
        lng: float,
        *,
        extensions: str = "base",
        coord_system: str = "wgs84",
    ) -> dict[str, Any] | None:
        """Reverse-geocode coordinates via private_companion's server-side AMap proxy."""
        if self._amap_proxy is None or not self.is_amap_proxy_available():
            return None
        try:
            resp = await self._amap_proxy(
                "regeo",
                {
                    "lat": float(lat),
                    "lng": float(lng),
                    "coord_system": coord_system,
                    "extensions": "all" if extensions == "all" else "base",
                },
            )
        except Exception:
            return None
        if not isinstance(resp, dict) or not resp.get("ok") or not isinstance(resp.get("result"), dict):
            return None
        return dict(resp["result"])

    async def _search_photon(
        self,
        query: str,
        *,
        lat: float | None = None,
        lng: float | None = None,
        limit: int = 5,
        city_only: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": query, "limit": max(1, min(10, limit))}
        if city_only:
            params["osm_tag"] = "place:city"
            params["layer"] = "city"
        elif lat is not None and lng is not None:
            params["lat"] = f"{lat:.4f}"
            params["lon"] = f"{lng:.4f}"
        try:
            status, raw_body, _ = await http_get_bytes(
                "https://photon.komoot.io/api/",
                proxy_url=self._effective_proxy_url(),
                bypass_domains=self._bypass_domains(),
                headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"},
                params=params,
                timeout_seconds=3.5,
                max_bytes=512 * 1024,
            )
            if status != 200:
                if status in (0, 429, 500, 502, 503, 504):
                    self._last_photon_transport_ok = False
                return []
            data = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._last_photon_transport_ok = False
            return []

        found: list[dict[str, Any]] = []
        for feat in data.get("features") or []:
            props = feat.get("properties") or {}
            coords = (feat.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                continue
            osm_key = str(props.get("osm_key") or "").strip().lower()
            osm_val = str(props.get("osm_value") or "").strip().lower()
            feat_type = str(props.get("type") or "").strip().lower()
            if city_only:
                if osm_key in ("amenity", "shop", "tourism", "highway", "building", "leisure", "railway"):
                    continue
                if osm_val in self._CITY_REJECTED_KINDS or feat_type in ("house", "street"):
                    continue
                if (
                    osm_key not in ("place", "boundary", "")
                    or (osm_val and osm_val not in self._CITY_ALLOWED_OSM_TYPES)
                ) and feat_type not in ("city", "county", "state", "district", "locality"):
                    continue
            name = str(props.get("name") or props.get("city") or ("" if city_only else props.get("street") or "")).strip()
            if not name:
                continue
            city_val = str(props.get("city") or (name if city_only else "") or props.get("state") or "").strip()
            region_parts = [str(props.get("country") or "").strip(), str(props.get("state") or "").strip()]
            region_val = " · ".join(p for p in region_parts if p and p != name)
            found.append(
                {
                    "source": "photon",
                    "name": name,
                    "city": city_val or name,
                    "region": region_val or str(props.get("country") or ""),
                    "kind": osm_val or feat_type or ("city" if city_only else "landmark"),
                    "lat": round(float(coords[1]), 6),
                    "lng": round(float(coords[0]), 6),
                    "timezone": "",
                    "timezone_known": False,
                    "timezone_source": "unknown",
                    "indoor_or_outdoor": "outdoor",
                }
            )
        return found

    async def _search_photon_status(
        self,
        query: str,
        *,
        lat: float | None = None,
        lng: float | None = None,
        limit: int = 5,
        city_only: bool = False,
        timeout_seconds: float = 4.0,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Wrapper preserving monkeypatchable ``_search_photon`` while reporting transport failure."""
        self._last_photon_transport_ok = True
        items = await self._search_photon(
            query, lat=lat, lng=lng, limit=limit, city_only=city_only
        )
        return bool(getattr(self, "_last_photon_transport_ok", True)), items

    async def _search_nominatim_status(
        self,
        query: str,
        *,
        limit: int = 5,
        city_only: bool = False,
        timeout_seconds: float = 4.0,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Wrapper preserving monkeypatchable ``_search_nominatim`` while reporting transport failure."""
        self._last_nominatim_transport_ok = True
        items = await self._search_nominatim(query, limit=limit, city_only=city_only)
        return bool(getattr(self, "_last_nominatim_transport_ok", True)), items

    async def _search_nominatim(
        self,
        query: str,
        *,
        limit: int = 5,
        city_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Rate-limited explicit searches only. Never used for autocomplete or bulk calibration."""
        while True:
            with self._nominatim_gate:
                now = time.monotonic()
                wait = self._next_nominatim - now
                if wait <= 0:
                    self._next_nominatim = now + 1.0
                    break
            await asyncio.sleep(wait)
        params = {
            "q": query,
            "format": "jsonv2",
            "limit": str(max(1, min(8, limit))),
            "addressdetails": "1",
            "accept-language": "zh-CN,zh,en",
        }
        if city_only:
            params["featureType"] = "city"
        try:
            status, raw_body, _ = await http_get_bytes(
                "https://nominatim.openstreetmap.org/search",
                proxy_url=self._effective_proxy_url(),
                bypass_domains=self._bypass_domains(),
                headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"},
                params=params,
                timeout_seconds=4.0,
                max_bytes=512 * 1024,
            )
            if status != 200:
                if status in (0, 429, 500, 502, 503, 504):
                    self._last_nominatim_transport_ok = False
                return []
            rows = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._last_nominatim_transport_ok = False
            return []
        if not isinstance(rows, list):
            return []

        found: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                lat_val = float(row["lat"])
                lng_val = float(row["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            cls_name = str(row.get("class") or row.get("category") or "").strip().lower()
            row_type = str(row.get("type") or row.get("addresstype") or "").strip().lower()
            if city_only:
                if cls_name in ("amenity", "shop", "tourism", "highway", "building", "leisure", "railway"):
                    continue
                if row_type in self._CITY_REJECTED_KINDS:
                    continue
                if cls_name not in ("place", "boundary", "") and row_type not in self._CITY_ALLOWED_OSM_TYPES:
                    continue
            addr = row.get("address") if isinstance(row.get("address"), dict) else {}
            name = str(row.get("name") or row.get("display_name") or "").split(",")[0].strip()
            if not name:
                continue
            city_val = str(addr.get("city") or addr.get("town") or (name if city_only else "") or addr.get("state") or "").strip()
            region_parts = [str(addr.get("country") or "").strip(), str(addr.get("state") or "").strip()]
            region_val = " · ".join(p for p in region_parts if p and p != name)
            found.append(
                {
                    "source": "nominatim",
                    "name": name,
                    "city": city_val or name,
                    "region": region_val or str(addr.get("country") or ""),
                    "kind": row_type or ("city" if city_only else "landmark"),
                    "lat": round(lat_val, 6),
                    "lng": round(lng_val, 6),
                    "timezone": "",
                    "timezone_known": False,
                    "timezone_source": "unknown",
                    "indoor_or_outdoor": "outdoor",
                }
            )
        return found

    # ------------------------------------ Wikipedia Knowledge Card & Open 360° Street View
    async def fetch_wiki_knowledge_card(
        self,
        lat: float,
        lng: float,
        query: str = "",
        *,
        radius_m: int = 10000,
        wiki_title: str = "",
        wiki_en_title: str = "",
    ) -> dict[str, Any]:
        """Fetch CC-BY-SA-4.0 Wikipedia landmark intro + thumbnail with coordinate verification (24h cached).

        Multi-stage priority:
          1) Curated ``wiki_title`` (zh)
          2) Coordinate-verified ``zh`` search (``gsrlimit=5``, Haversine ``<= 60 km``)
          3) Ranked ``zh`` geosearch (``ggsradius=10000``, ``ggslimit=5``, disaster-filtered)
          4) Curated ``wiki_en_title`` (en)
          5) Coordinate-verified ``en`` search (extracted English query, ``<= 60 km``)
          6) Ranked ``en`` geosearch (``ggsradius=10000``, ``ggslimit=5``, disaster-filtered)
        """
        lat_f, lng_f = checked_lat_lng(lat, lng)
        rad = max(200, min(10000, int(radius_m)))
        clean_q = str(query or "").strip()
        clean_wt = str(wiki_title or "").strip()
        clean_wet = str(wiki_en_title or "").strip()
        cache_key = json.dumps([lat_f, lng_f, rad, clean_q, clean_wt, clean_wet], ensure_ascii=False)
        now = time.monotonic()
        hit = self._wiki_cache.get(cache_key)
        if hit is not None and now < hit[0]:
            self._wiki_cache.move_to_end(cache_key)
            return copy.deepcopy(hit[1])

        wiki_ua = WIKIMEDIA_USER_AGENT
        failed = False
        zh_query, en_query = split_bilingual_wiki_query(clean_q)

        async def _query_wiki(
            lang: str,
            *,
            mode: str,
            search_text: str = "",
            exact_title: str = "",
        ) -> dict[str, Any] | None:
            nonlocal failed
            endpoint = f"https://{lang}.wikipedia.org/w/api.php"
            params: dict[str, Any] = {
                "action": "query",
                "prop": "extracts|pageimages|info|coordinates|categories|pageprops",
                "colimit": "max",
                "coprimary": "primary",
                "cllimit": "max",
                "clshow": "!hidden",
                "ppprop": "disambiguation",
                "exintro": "1",
                "explaintext": "1",
                "exsentences": "3",
                "piprop": "thumbnail",
                "pithumbsize": "480",
                "inprop": "url",
                "redirects": "1",
                "converttitles": "1",
                "format": "json",
            }
            if lang == "zh":
                params["variant"] = "zh-cn"
            if mode == "curated":
                if not exact_title:
                    return None
                params["titles"] = exact_title
            elif mode == "search":
                if not search_text:
                    return None
                params.update({"generator": "search", "gsrsearch": search_text, "gsrlimit": "5"})
            else:
                params.update({
                    "generator": "geosearch",
                    "ggscoord": f"{lat_f:.5f}|{lng_f:.5f}",
                    "ggsradius": str(rad),
                    "ggslimit": "5",
                })
            try:
                status, raw, _ = await http_get_bytes(
                    endpoint,
                    proxy_url=self._effective_proxy_url(),
                    bypass_domains=self._bypass_domains(),
                    headers={"User-Agent": wiki_ua, "Accept": "application/json"},
                    params=params,
                    timeout_seconds=5.0,
                    max_bytes=512 * 1024,
                )
                if status != 200:
                    raise OSError("Wikipedia unavailable")
                doc = json.loads(raw.decode("utf-8"))
                if "error" in doc or not isinstance(doc.get("query"), Mapping):
                    raise ValueError("Invalid Wikipedia response")
                pages = doc["query"].get("pages", {})
                if not isinstance(pages, Mapping):
                    raise ValueError("Invalid Wikipedia pages")
            except Exception as exc:
                failed = True
                diagnostics.logger.debug("Wikipedia lookup failed: %s", type(exc).__name__)
                return None
            page = select_best_wiki_page(
                pages if isinstance(pages, Mapping) else {},
                lat=lat_f,
                lng=lng_f,
                raw_query=clean_q,
                target_query=exact_title or search_text or clean_q,
                mode=mode,
                max_distance_km=rad / 1000.0 if mode == "geosearch" else MAX_WIKI_SEARCH_DISTANCE_KM,
            )
            if not page or not page.get("title"):
                return None
            thumb = page.get("thumbnail") if isinstance(page.get("thumbnail"), dict) else {}
            title_str = str(page.get("title") or "").strip()
            return {
                "found": True,
                "mode": mode,
                "lang": lang,
                "title": title_str,
                "extract": str(page.get("extract") or "").strip(),
                "thumbnail_url": str(thumb.get("source") or "").strip(),
                "thumbnail_width": int(thumb.get("width") or 0),
                "thumbnail_height": int(thumb.get("height") or 0),
                "page_url": str(page.get("fullurl") or f"https://{lang}.wikipedia.org/wiki/{quote(title_str)}"),
                "license": "CC-BY-SA-4.0",
                "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
                "attribution": "Wikipedia / Wikimedia Commons (CC-BY-SA-4.0)",
            }

        card: dict[str, Any] | None = None
        if clean_wt:
            card = await _query_wiki("zh", mode="curated", exact_title=clean_wt)
        if card is None and zh_query:
            card = await _query_wiki("zh", mode="search", search_text=zh_query)
        if card is None:
            card = await _query_wiki("zh", mode="geosearch", search_text=zh_query)
        if card is None and clean_wet:
            card = await _query_wiki("en", mode="curated", exact_title=clean_wet)
        if card is None and en_query:
            card = await _query_wiki("en", mode="search", search_text=en_query)
        if card is None:
            card = await _query_wiki("en", mode="geosearch", search_text=en_query)

        if card is None and failed:
            raise OSError("Wikipedia unavailable")
        result = card or {
            "found": False,
            "mode": "none",
            "lang": "zh",
            "title": clean_q or "",
            "extract": "",
            "thumbnail_url": "",
            "page_url": "",
            "license": "CC-BY-SA-4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "attribution": "Wikipedia / Wikimedia Commons (CC-BY-SA-4.0)",
        }
        result["radius_m"] = rad
        self._wiki_cache[cache_key] = (now + (24 * 3600 if result["found"] else 600), copy.deepcopy(result))
        self._wiki_cache.move_to_end(cache_key)
        while len(self._wiki_cache) > 256:
            self._wiki_cache.popitem(last=False)
        return result

    async def fetch_streetview_nearby(
        self,
        lat: float,
        lng: float,
        *,
        radius_m: int = 400,
    ) -> dict[str, Any]:
        """Fetch zero-key open 360° street-level imagery from Panoramax (preferring fov=360) with KartaView fallback."""
        lat_f, lng_f = checked_lat_lng(lat, lng)
        rad = max(50, min(5000, int(radius_m)))
        cache_key = f"{lat_f},{lng_f}|{rad}"
        failed = False
        now = time.monotonic()
        hit = self._streetview_cache.get(cache_key)
        if hit is not None and now < hit[0]:
            self._streetview_cache.move_to_end(cache_key)
            return copy.deepcopy(hit[1])

        items: list[dict[str, Any]] = []

        # 1. Primary: Panoramax federated STAC API (open CC-BY-SA / Etalab, zero key)
        try:
            status, raw, _ = await http_get_bytes(
                "https://api.panoramax.xyz/api/search",
                proxy_url=self._effective_proxy_url(),
                bypass_domains=self._bypass_domains(),
                params={
                    "place_position": f"{lng_f:.6f},{lat_f:.6f}",
                    "place_distance": f"0-{rad}",
                    "limit": "12",
                },
                timeout_seconds=6.0,
                max_bytes=1024 * 1024,
            )
            if status != 200:
                raise OSError("Panoramax unavailable")
            doc = json.loads(raw.decode("utf-8"))
            if "error" in doc or not isinstance(doc.get("features"), list):
                raise ValueError("Invalid Panoramax response")
            for feat in doc["features"]:
                if not isinstance(feat, dict):
                    continue
                props = feat.get("properties") or {}
                assets = feat.get("assets") or {}
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                try:
                    p_lat, p_lng = checked_lat_lng(coords[1], coords[0])
                except ValueError:
                    continue
                distance = haversine_km(lat_f, lng_f, p_lat, p_lng) * 1000.0
                if distance > rad:
                    continue
                orient = props.get("pers:interior_orientation") or {}
                fov = int(orient.get("field_of_view") or 0)
                sd_url = str((assets.get("sd") or {}).get("href") or "")
                hd_url = str((assets.get("hd") or {}).get("href") or "")
                thumb_url = str((assets.get("thumb") or {}).get("href") or "")
                img_url = sd_url or hd_url or thumb_url
                if not img_url:
                    continue
                providers = feat.get("providers") or []
                author = next(
                    (str(p.get("name") or "") for p in providers if isinstance(p, dict) and p.get("name")),
                    "Panoramax Contributor",
                )
                lic = str(props.get("license") or "CC-BY-SA-4.0")
                items.append(
                    {
                        "id": str(feat.get("id") or ""),
                        "provider": "panoramax",
                        "is_360": fov >= 350,
                        "field_of_view": fov or 90,
                        "image_url": img_url,
                        "hd_url": hd_url or img_url,
                        "thumb_url": thumb_url or img_url,
                        "azimuth_deg": float(props.get("view:azimuth") or 0.0),
                        "captured_at": str(props.get("datetime") or ""),
                        "author": author,
                        "license": lic,
                        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
                        "lat": round(p_lat, 6),
                        "lng": round(p_lng, 6),
                        "distance_m": round(distance, 1),
                    }
                )
        except Exception as exc:
            failed = True
            diagnostics.logger.debug("Panoramax nearby lookup failed: %s", type(exc).__name__)

        # 2. Fallback: KartaView v2 API (explicitly api.kartaview.org, never deprecated openstreetcam.org)
        if not items:
            d_lat = rad / 111320.0
            d_lng = d_lat / max(0.15, math.cos(math.radians(lat_f)))
            try:
                status, raw, _ = await http_get_bytes(
                    "https://api.kartaview.org/2.0/photo/",
                    proxy_url=self._effective_proxy_url(),
                    bypass_domains=self._bypass_domains(),
                    params={
                        "bbTopLeft": f"{lat_f + d_lat:.6f},{lng_f - d_lng:.6f}",
                        "bbBottomRight": f"{lat_f - d_lat:.6f},{lng_f + d_lng:.6f}",
                        "ipp": "8",
                    },
                    timeout_seconds=6.0,
                    max_bytes=1024 * 1024,
                )
                if status != 200:
                    raise OSError("KartaView unavailable")
                doc = json.loads(raw.decode("utf-8"))
                rows = (doc.get("result") or {}).get("data")
                if "error" in doc or not isinstance(rows, list):
                    raise ValueError("Invalid KartaView response")
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    try:
                        p_lat, p_lng = checked_lat_lng(row["lat"], row["lng"])
                    except (KeyError, ValueError):
                        continue
                    distance = haversine_km(lat_f, lng_f, p_lat, p_lng) * 1000.0
                    if distance > rad:
                        continue
                    img_url = str(row.get("fileurlProc") or row.get("fileurlLTh") or "").strip()
                    if not img_url:
                        continue
                    proj = str(row.get("projection") or "").upper()
                    fov = int(row.get("fieldOfView") or (360 if "SPHERE" in proj or "EQUI" in proj else 90))
                    items.append(
                        {
                            "id": str(row.get("id") or ""),
                            "provider": "kartaview",
                            "is_360": fov >= 350 or "SPHERE" in proj or "EQUI" in proj,
                            "field_of_view": fov,
                            "image_url": img_url,
                            "hd_url": img_url,
                            "thumb_url": str(row.get("fileurlLTh") or img_url),
                            "azimuth_deg": float(row.get("heading") or 0.0),
                            "captured_at": str(row.get("shotDate") or ""),
                            "author": str(row.get("username") or "KartaView Contributor"),
                            "license": "CC-BY-SA-4.0",
                            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
                            "lat": round(p_lat, 6),
                            "lng": round(p_lng, 6),
                            "distance_m": round(distance, 1),
                        }
                    )
            except Exception as exc:
                failed = True
                diagnostics.logger.debug("KartaView nearby lookup failed: %s", type(exc).__name__)

        # Rank 360° equirectangular panoramas first, then nearest distance
        items.sort(key=lambda x: (0 if x.get("is_360") else 1, x["distance_m"]))
        if not items and failed:
            raise OSError("Street view unavailable")
        best = items[0] if items else None
        result: dict[str, Any] = {
            "found": best is not None,
            "provider": best["provider"] if best else "none",
            "is_360": bool(best["is_360"]) if best else False,
            "best": best,
            "items": items[:6],
            "radius_m": rad,
        }
        self._streetview_cache[cache_key] = (now + 900.0, copy.deepcopy(result))
        self._streetview_cache.move_to_end(cache_key)
        while len(self._streetview_cache) > 128:
            self._streetview_cache.popitem(last=False)
        return result
