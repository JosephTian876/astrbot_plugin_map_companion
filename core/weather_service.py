"""Proxy-aware Open-Meteo real-time weather service with 30-min TTL cache,
>15 km spatial invalidation, deterministic seasonal/city offline fallback,
IANA ZoneInfo local time, timezone diff calculation, and solar phase engine.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import math
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import diagnostics
from .coord_transform import haversine_km
from .proxy_config import DEFAULT_PROXY_BYPASS_DOMAINS, http_get_bytes, normalize_bypass_domains
from .world_models import WeatherInfo, utc_now_iso

DEFAULT_CACHE_TTL_SECONDS = 30 * 60  # 30 minutes
HOST_WEATHER_MAX_AGE_SECONDS = 90 * 60  # 90 minutes (respect host valid_until up to 90m)
HOST_WEATHER_MATCH_RADIUS_KM = 25.0
OPEN_METEO_TIMEOUT_SECONDS = 6.0
STALE_REAL_WEATHER_MAX_AGE_SECONDS = 3 * 3600  # keep recent real weather up to 3h on transient failure
LOCATION_INVALIDATION_KM = 15.0

# Static UTC offset fallback if host OS lacks tzdata for an uncommon zone.
_FALLBACK_TZ_OFFSETS: dict[str, tuple[float, str]] = {
    "Europe/\u0056ienna": (1.0, "CET"),
    "Europe/Zurich": (1.0, "CET"),
    "Europe/Paris": (1.0, "CET"),
    "Europe/Berlin": (1.0, "CET"),
    "Europe/Rome": (1.0, "CET"),
    "Europe/Amsterdam": (1.0, "CET"),
    "Europe/Madrid": (1.0, "CET"),
    "Europe/Brussels": (1.0, "CET"),
    "Europe/Prague": (1.0, "CET"),
    "Europe/Warsaw": (1.0, "CET"),
    "Europe/Budapest": (1.0, "CET"),
    "Europe/Stockholm": (1.0, "CET"),
    "Europe/Oslo": (1.0, "CET"),
    "Europe/Copenhagen": (1.0, "CET"),
    "Europe/Athens": (2.0, "EET"),
    "Europe/Helsinki": (2.0, "EET"),
    "Europe/Moscow": (3.0, "MSK"),
    "Europe/London": (0.0, "GMT"),
    "Europe/Dublin": (0.0, "GMT"),
    "Europe/Lisbon": (0.0, "WET"),
    "Asia/Shanghai": (8.0, "CST"),
    "Asia/Taipei": (8.0, "CST"),
    "Asia/Hong_Kong": (8.0, "HKT"),
    "Asia/Macau": (8.0, "CST"),
    "Asia/Singapore": (8.0, "SGT"),
    "Asia/Tokyo": (9.0, "JST"),
    "Asia/Seoul": (9.0, "KST"),
    "Asia/Bangkok": (7.0, "ICT"),
    "Asia/Ho_Chi_Minh": (7.0, "ICT"),
    "Asia/Jakarta": (7.0, "WIB"),
    "Asia/Kolkata": (5.5, "IST"),
    "Asia/Dubai": (4.0, "GST"),
    "America/New_York": (-5.0, "EST"),
    "America/Toronto": (-5.0, "EST"),
    "America/Chicago": (-6.0, "CST"),
    "America/Denver": (-7.0, "MST"),
    "America/Los_Angeles": (-8.0, "PST"),
    "America/Vancouver": (-8.0, "PST"),
    "America/Sao_Paulo": (-3.0, "BRT"),
    "Australia/Sydney": (10.0, "AEST"),
    "Australia/Melbourne": (10.0, "AEST"),
    "Pacific/Auckland": (12.0, "NZST"),
    "UTC": (0.0, "UTC"),
}

# WMO weather code -> (internal_code, Chinese condition, icon)
_WMO_MAP: dict[int, tuple[str, str, str]] = {
    0: ("clear", "晴朗", "sun"),
    1: ("mostly_clear", "晴间少云", "sun"),
    2: ("partly_cloudy", "多云", "cloud"),
    3: ("overcast", "阴", "cloud"),
    45: ("fog", "薄雾", "fog"),
    48: ("fog", "冻雾", "fog"),
    51: ("rain_light", "毛毛雨", "rain"),
    53: ("rain_light", "微雨", "rain"),
    55: ("rain", "细雨", "rain"),
    61: ("rain_light", "小雨", "rain"),
    63: ("rain", "中雨", "rain"),
    65: ("rain_heavy", "大雨", "rain"),
    66: ("sleet", "冻雨", "rain"),
    67: ("sleet", "强冻雨", "rain"),
    71: ("snow_light", "小雪", "snow"),
    73: ("snow", "中雪", "snow"),
    75: ("snow_heavy", "大雪", "snow"),
    77: ("snow_light", "雪粒", "snow"),
    80: ("rain_light", "阵雨", "rain"),
    81: ("rain", "中阵雨", "rain"),
    82: ("rain_heavy", "强阵雨", "rain"),
    85: ("snow_light", "阵雪", "snow"),
    86: ("snow_heavy", "强阵雪", "snow"),
    95: ("thunderstorm", "雷阵雨", "storm"),
    96: ("storm", "雷暴冰雹", "storm"),
    99: ("storm", "强雷暴", "storm"),
}

# Universal bilingual city aliases (coordinate <= 25 km matching is primary; aliases & IANA timezone are fallbacks)
_CITY_CANONICAL_GROUPS: tuple[tuple[str, ...], ...] = (
    ("\u0076ienna", "wien", "\u7ef4\u4e5f\u7eb3"),
    ("\u0073alzburg", "\u8428\u5c14\u8328\u5821"),
    ("graz", "格拉茨"),
    ("innsbruck", "因斯布鲁克"),
    ("zurich", "zürich", "苏黎世"),
    ("lisbon", "lisboa", "里斯本"),
    ("geneva", "genève", "日内瓦"),
    ("tokyo", "东京"),
    ("kyoto", "京都"),
    ("osaka", "大阪"),
    ("yokohama", "横滨"),
    ("sapporo", "札幌"),
    ("fukuoka", "福冈"),
    ("nagoya", "名古屋"),
    ("kobe", "神户"),
    ("nara", "奈良"),
    ("paris", "巴黎"),
    ("lyon", "里昂"),
    ("marseille", "马赛"),
    ("nice", "尼斯"),
    ("london", "伦敦"),
    ("edinburgh", "爱丁堡"),
    ("dublin", "都柏林"),
    ("berlin", "柏林"),
    ("munich", "münchen", "慕尼黑"),
    ("frankfurt", "法兰克福"),
    ("hamburg", "汉堡"),
    ("cologne", "köln", "科隆"),
    ("rome", "roma", "罗马"),
    ("milan", "milano", "米兰"),
    ("venice", "venezia", "威尼斯"),
    ("florence", "firenze", "佛罗伦萨"),
    ("madrid", "马德里"),
    ("barcelona", "巴塞罗那"),
    ("prague", "praha", "布拉格"),
    ("budapest", "布达佩斯"),
    ("warsaw", "warszawa", "华沙"),
    ("amsterdam", "阿姆斯特丹"),
    ("brussels", "bruxelles", "布鲁塞尔"),
    ("stockholm", "斯德哥尔摩"),
    ("oslo", "奥斯陆"),
    ("copenhagen", "københavn", "哥本哈根"),
    ("helsinki", "赫尔辛基"),
    ("athens", "雅典"),
    ("moscow", "莫斯科"),
    ("istanbul", "伊斯坦布尔"),
    ("seoul", "首尔"),
    ("busan", "釜山"),
    ("new york", "nyc", "纽约"),
    ("san francisco", "sf", "旧金山", "三藩市"),
    ("los angeles", "la", "洛杉矶"),
    ("chicago", "芝加哥"),
    ("seattle", "西雅图"),
    ("boston", "波士顿"),
    ("washington", "washington dc", "华盛顿"),
    ("toronto", "多伦多"),
    ("vancouver", "温哥华"),
    ("montreal", "montréal", "蒙特利尔"),
    ("sydney", "悉尼"),
    ("melbourne", "墨尔本"),
    ("auckland", "奥克兰"),
    ("bangkok", "曼谷"),
    ("kuala lumpur", "吉隆坡"),
    ("dubai", "迪拜"),
    ("cairo", "开罗"),
    ("shanghai", "上海"),
    ("beijing", "北京"),
    ("\u0078ian", "\u0078i'an", "\u0078i an", "\u897f\u5b89"),
    ("hangzhou", "杭州"),
    ("chengdu", "成都"),
    ("shenzhen", "深圳"),
    ("guangzhou", "广州"),
    ("nanjing", "南京"),
    ("suzhou", "苏州"),
    ("wuhan", "武汉"),
    ("chongqing", "重庆"),
    ("tianjin", "天津"),
    ("changsha", "长沙"),
    ("zhengzhou", "郑州"),
    ("jinan", "济南"),
    ("qingdao", "青岛"),
    ("xiamen", "厦门"),
    ("fuzhou", "福州"),
    ("hefei", "合肥"),
    ("kunming", "昆明"),
    ("harbin", "哈尔滨"),
    ("dalian", "大连"),
    ("shenyang", "沈阳"),
    ("changchun", "长春"),
    ("ningbo", "宁波"),
    ("wuxi", "无锡"),
    ("foshan", "佛山"),
    ("dongguan", "东莞"),
    ("zhuhai", "珠海"),
    ("sanya", "三亚"),
    ("lhasa", "拉萨"),
    ("urumqi", "ürümqi", "乌鲁木齐"),
    ("hong kong", "hongkong", "香港"),
    ("macau", "macao", "澳门"),
    ("taipei", "台北"),
    ("singapore", "新加坡"),
)

_CITY_TO_CANON: dict[str, str] = {
    alias: group[0] for group in _CITY_CANONICAL_GROUPS for alias in group
}

# Canonical city -> physical IANA timezone (strictly physical geography, independent of display role_timezone_mode)
_CANON_CITY_PHYSICAL_TZ: dict[str, str] = {
    "\u0076ienna": "Europe/\u0056ienna",
    "\u0073alzburg": "Europe/\u0056ienna",
    "graz": "Europe/\u0056ienna",
    "innsbruck": "Europe/\u0056ienna",
    "zurich": "Europe/Zurich",
    "geneva": "Europe/Zurich",
    "lisbon": "Europe/Lisbon",
    "tokyo": "Asia/Tokyo",
    "kyoto": "Asia/Tokyo",
    "osaka": "Asia/Tokyo",
    "yokohama": "Asia/Tokyo",
    "sapporo": "Asia/Tokyo",
    "fukuoka": "Asia/Tokyo",
    "nagoya": "Asia/Tokyo",
    "kobe": "Asia/Tokyo",
    "nara": "Asia/Tokyo",
    "paris": "Europe/Paris",
    "lyon": "Europe/Paris",
    "marseille": "Europe/Paris",
    "nice": "Europe/Paris",
    "london": "Europe/London",
    "edinburgh": "Europe/London",
    "dublin": "Europe/Dublin",
    "berlin": "Europe/Berlin",
    "munich": "Europe/Berlin",
    "frankfurt": "Europe/Berlin",
    "hamburg": "Europe/Berlin",
    "cologne": "Europe/Berlin",
    "rome": "Europe/Rome",
    "milan": "Europe/Rome",
    "venice": "Europe/Rome",
    "florence": "Europe/Rome",
    "madrid": "Europe/Madrid",
    "barcelona": "Europe/Madrid",
    "prague": "Europe/Prague",
    "budapest": "Europe/Budapest",
    "warsaw": "Europe/Warsaw",
    "amsterdam": "Europe/Amsterdam",
    "brussels": "Europe/Brussels",
    "stockholm": "Europe/Stockholm",
    "oslo": "Europe/Oslo",
    "copenhagen": "Europe/Copenhagen",
    "helsinki": "Europe/Helsinki",
    "athens": "Europe/Athens",
    "moscow": "Europe/Moscow",
    "istanbul": "Europe/Istanbul",
    "seoul": "Asia/Seoul",
    "busan": "Asia/Seoul",
    "new york": "America/New_York",
    "boston": "America/New_York",
    "washington": "America/New_York",
    "toronto": "America/Toronto",
    "montreal": "America/Toronto",
    "chicago": "America/Chicago",
    "san francisco": "America/Los_Angeles",
    "los angeles": "America/Los_Angeles",
    "seattle": "America/Los_Angeles",
    "vancouver": "America/Vancouver",
    "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne",
    "auckland": "Pacific/Auckland",
    "bangkok": "Asia/Bangkok",
    "kuala lumpur": "Asia/Kuala_Lumpur",
    "singapore": "Asia/Singapore",
    "dubai": "Asia/Dubai",
    "cairo": "Africa/Cairo",
    "hong kong": "Asia/Hong_Kong",
    "macau": "Asia/Macau",
    "taipei": "Asia/Taipei",
    "shanghai": "Asia/Shanghai",
    "beijing": "Asia/Shanghai",
    "\u0078ian": "Asia/Shanghai",
    "hangzhou": "Asia/Shanghai",
    "chengdu": "Asia/Shanghai",
    "shenzhen": "Asia/Shanghai",
    "guangzhou": "Asia/Shanghai",
    "nanjing": "Asia/Shanghai",
    "suzhou": "Asia/Shanghai",
    "wuhan": "Asia/Shanghai",
    "chongqing": "Asia/Shanghai",
    "tianjin": "Asia/Shanghai",
    "changsha": "Asia/Shanghai",
    "zhengzhou": "Asia/Shanghai",
    "jinan": "Asia/Shanghai",
    "qingdao": "Asia/Shanghai",
    "xiamen": "Asia/Shanghai",
    "fuzhou": "Asia/Shanghai",
    "hefei": "Asia/Shanghai",
    "kunming": "Asia/Shanghai",
    "harbin": "Asia/Shanghai",
    "dalian": "Asia/Shanghai",
    "shenyang": "Asia/Shanghai",
    "changchun": "Asia/Shanghai",
    "ningbo": "Asia/Shanghai",
    "wuxi": "Asia/Shanghai",
    "foshan": "Asia/Shanghai",
    "dongguan": "Asia/Shanghai",
    "zhuhai": "Asia/Shanghai",
    "sanya": "Asia/Shanghai",
    "lhasa": "Asia/Shanghai",
    "urumqi": "Asia/Shanghai",
}


def infer_physical_timezone(
    *,
    city: str = "",
    lat: float | None = None,
    lng: float | None = None,
    fallback: str = "Asia/Shanghai",
) -> str:
    """Resolve the physical IANA timezone of a city/coordinate (never affected by ``role_timezone_mode``)."""
    raw_city = str(city or "").strip().lower()
    if raw_city:
        canon = _CITY_TO_CANON.get(raw_city) or _CITY_TO_CANON.get(raw_city.rstrip("市"))
        if canon and canon in _CANON_CITY_PHYSICAL_TZ:
            return _CANON_CITY_PHYSICAL_TZ[canon]
        for alias, target_canon in _CITY_TO_CANON.items():
            if len(alias) >= 2 and alias in raw_city and target_canon in _CANON_CITY_PHYSICAL_TZ:
                return _CANON_CITY_PHYSICAL_TZ[target_canon]
    if lat is not None and lng is not None:
        try:
            la = float(lat)
            lo = float(lng)
        except (TypeError, ValueError):
            la = lo = float("nan")
        if math.isfinite(la) and math.isfinite(lo):
            # Clean coarse regional bands for major world regions before pure longitude fallback
            if 35.0 <= la <= 71.0 and -11.0 <= lo <= 32.0:
                if lo < -0.5:
                    return "Europe/London" if la >= 49.0 else "Europe/Lisbon"
                if lo <= 5.0:
                    return "Europe/Paris" if la < 51.0 else "Europe/London"
                if lo <= 19.5:
                    if 46.3 <= la <= 49.0 and 9.5 <= lo <= 17.2:
                        return "Europe/\u0056ienna"
                    return "Europe/Berlin"
                return "Europe/Athens"
            if 18.0 <= la <= 54.0 and 73.0 <= lo <= 135.5:
                return "Asia/Shanghai"
            if 24.0 <= la <= 46.0 and 129.0 <= lo <= 146.0:
                return "Asia/Tokyo"
            if 33.0 <= la <= 39.0 and 124.5 <= lo <= 130.5:
                return "Asia/Seoul"
            if 24.0 <= la <= 50.0 and -125.0 <= lo <= -66.0:
                if lo <= -114.0:
                    return "America/Los_Angeles"
                if lo <= -102.0:
                    return "America/Denver"
                if lo <= -87.0:
                    return "America/Chicago"
                return "America/New_York"
            if -45.0 <= la <= -10.0 and 112.0 <= lo <= 155.0:
                return "Australia/Sydney"
            offset_h = max(-12, min(14, int(round(lo / 15.0))))
            return f"Etc/GMT{-offset_h:+d}" if offset_h != 0 else "UTC"
    return str(fallback or "Asia/Shanghai")


def is_timezone_physically_consistent(
    tz_name: str,
    *,
    lat: float | None = None,
    lng: float | None = None,
) -> bool:
    """Return False when a stored IANA timezone clearly contradicts physical longitude (e.g. >=4h drift)."""
    clean_tz = str(tz_name or "").strip()
    if not clean_tz or lat is None or lng is None:
        return True
    try:
        lo = float(lng)
        la = float(lat)
    except (TypeError, ValueError):
        return True
    if not (math.isfinite(lo) and math.isfinite(la)) or (abs(la) < 1e-6 and abs(lo) < 1e-6):
        return True
    # China intentionally spans UTC+8 from 73E to 135E — always physically consistent!
    if clean_tz == "Asia/Shanghai" and 18.0 <= la <= 54.0 and 73.0 <= lo <= 135.5:
        return True
    try:
        now = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
        tz_offset_h = _resolve_tz_offset_hours(clean_tz, now)
    except Exception:
        return False
    expected_h = lo / 15.0
    diff = abs(tz_offset_h - expected_h)
    if diff > 12.0:
        diff = 24.0 - diff
    return diff <= 3.5


def _resolve_tz_offset_hours(tz_name: str, ref_utc: datetime) -> float:
    try:
        zi = ZoneInfo(tz_name)
        off = ref_utc.astimezone(zi).utcoffset()
        if off is not None:
            return off.total_seconds() / 3600.0
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        pass
    if tz_name in _FALLBACK_TZ_OFFSETS:
        return float(_FALLBACK_TZ_OFFSETS[tz_name][0])
    if tz_name.startswith("Etc/GMT"):
        tail = tz_name[len("Etc/GMT"):]
        if tail and (tail[0] in ("+", "-")) and tail[1:].isdigit():
            return float(-int(tail))
    raise ValueError(f"Unknown timezone: {tz_name}")

# Canonical ASCII weather code table ONLY (zero Chinese condition text guessing).
_CANONICAL_WEATHER_CODE_META: dict[str, tuple[str, str, int, int]] = {
    # canonical_code -> (normalized_code, icon, representative_wmo, adverse_level)
    "clear": ("clear", "sun", 0, 0),
    "sunny": ("clear", "sun", 0, 0),
    "mainly_clear": ("mostly_clear", "sun", 1, 0),
    "mostly_clear": ("mostly_clear", "sun", 1, 0),
    "partly_cloudy": ("partly_cloudy", "cloud", 2, 0),
    "cloudy": ("partly_cloudy", "cloud", 2, 0),
    "overcast": ("overcast", "cloud", 3, 0),
    "fog": ("fog", "fog", 45, 1),
    "mist": ("fog", "fog", 45, 1),
    "haze": ("fog", "fog", 45, 1),
    "drizzle": ("rain_light", "rain", 51, 1),
    "freezing_drizzle": ("sleet", "rain", 56, 2),
    "light_rain": ("rain_light", "rain", 61, 1),
    "rain_light": ("rain_light", "rain", 61, 1),
    "showers": ("rain", "rain", 80, 2),
    "rain_shower": ("rain", "rain", 80, 2),
    "rain": ("rain", "rain", 63, 2),
    "heavy_rain": ("rain_heavy", "rain", 65, 3),
    "rain_heavy": ("rain_heavy", "rain", 65, 3),
    "sleet": ("sleet", "rain", 66, 2),
    "freezing_rain": ("sleet", "rain", 66, 2),
    "light_snow": ("snow_light", "snow", 71, 2),
    "snow_light": ("snow_light", "snow", 71, 2),
    "snow": ("snow", "snow", 73, 2),
    "snow_shower": ("snow", "snow", 85, 2),
    "heavy_snow": ("snow_heavy", "snow", 75, 3),
    "snow_heavy": ("snow_heavy", "snow", 75, 3),
    "blizzard": ("snow_heavy", "snow", 75, 3),
    "thunderstorm": ("thunderstorm", "storm", 95, 3),
    "thunder": ("thunderstorm", "storm", 95, 3),
    "storm": ("thunderstorm", "storm", 95, 3),
    "hail": ("thunderstorm", "storm", 96, 3),
    "typhoon": ("thunderstorm", "storm", 99, 3),
    "squall": ("thunderstorm", "storm", 95, 3),
}


def normalize_wmo_weather_code(raw: Any) -> int | None:
    """Parse an authoritative WMO weather code integer (0..99), else ``None``."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw <= 99 else None
    if isinstance(raw, float):
        if raw != raw:
            return None
        iv = int(raw)
        return iv if 0 <= iv <= 99 and float(iv) == raw else None
    txt = str(raw).strip()
    if not txt or not txt.isdigit():
        return None
    iv = int(txt)
    return iv if 0 <= iv <= 99 else None


def wmo_adverse_level(weather_code: int | None) -> int:
    """Map standard WMO weather_code (0..99) to normalized severity ``0..3``."""
    wc = normalize_wmo_weather_code(weather_code)
    if wc is None:
        return 0
    if wc in (0, 1, 2, 3):
        return 0
    if wc in (45, 48, 51, 53, 55, 56, 57, 61, 80):
        return 1
    if wc in (63, 66, 71, 73, 77, 81, 85):
        return 2
    if wc in (65, 67, 75, 82, 86, 95, 96, 99):
        return 3
    if wc >= 95:
        return 3
    if wc >= 70:
        return 2
    if wc >= 50:
        return 1
    return 0


def wmo_code_to_meta(weather_code: int) -> tuple[str, str, str]:
    """Return ``(canonical_code, condition_zh, icon)`` for any standard WMO code (0..99)."""
    if weather_code in _WMO_MAP:
        return _WMO_MAP[weather_code]
    if weather_code >= 95:
        return ("thunderstorm", "雷阵雨", "storm")
    if weather_code >= 85:
        return ("snow", "阵雪", "snow")
    if weather_code >= 80:
        return ("rain", "阵雨", "rain")
    if weather_code >= 70:
        return ("snow", "降雪", "snow")
    if weather_code >= 60:
        return ("rain", "降雨", "rain")
    if weather_code >= 50:
        return ("rain_light", "毛毛雨", "rain")
    if weather_code >= 40:
        return ("fog", "雾", "fog")
    if weather_code >= 2:
        return ("partly_cloudy", "多云", "cloud")
    return ("clear", "晴朗", "sun")


def _normalize_weather_city(raw: str | None) -> str:
    txt = str(raw or "").strip().lower()
    if not txt:
        return ""
    # Strip trailing country/region qualifiers like "Zurich, Switzerland" or "苏黎世 · 瑞士"
    for sep in (",", "，", "·", "/"):
        if sep in txt:
            head = txt.split(sep, 1)[0].strip()
            if head:
                txt = head
    for suffix in ("市中心", "市区", "市", "特别行政区", "自治区", "自治州"):
        if txt.endswith(suffix) and len(txt) > len(suffix) + 1:
            txt = txt[: -len(suffix)].strip()
    compact = txt.replace("’", "'").replace("`", "'").replace("-", " ").strip()
    if compact in _CITY_TO_CANON:
        return _CITY_TO_CANON[compact]
    alnum_compact = compact.replace("'", "").replace(" ", "")
    if alnum_compact in _CITY_TO_CANON:
        return _CITY_TO_CANON[alnum_compact]
    return _CITY_TO_CANON.get(txt, compact)


def _iana_timezone_city(tz_name: str | None) -> str:
    raw = str(tz_name or "").strip()
    if "/" not in raw:
        return ""
    leaf = raw.rsplit("/", 1)[-1].replace("_", " ").strip()
    return _normalize_weather_city(leaf)


def _extract_finite_coords(
    lat_val: Any,
    lng_val: Any,
) -> tuple[float, float] | None:
    if lat_val is None or lng_val is None or isinstance(lat_val, bool) or isinstance(lng_val, bool):
        return None
    try:
        lat = float(lat_val)
        lng = float(lng_val)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    if abs(lat) <= 1e-6 and abs(lng) <= 1e-6:
        return None
    return lat, lng


def _extract_host_weather_coords(host_weather: Mapping[str, Any]) -> tuple[float, float] | None:
    lat = host_weather.get("lat") if host_weather.get("lat") is not None else host_weather.get("latitude")
    lng = (
        host_weather.get("lng")
        if host_weather.get("lng") is not None
        else (host_weather.get("lon") if host_weather.get("lon") is not None else host_weather.get("longitude"))
    )
    direct = _extract_finite_coords(lat, lng)
    if direct is not None:
        return direct
    for nested_key in ("coords", "coordinates", "location"):
        nested = host_weather.get(nested_key)
        if isinstance(nested, Mapping):
            n_lat = nested.get("lat") if nested.get("lat") is not None else nested.get("latitude")
            n_lng = (
                nested.get("lng")
                if nested.get("lng") is not None
                else (nested.get("lon") if nested.get("lon") is not None else nested.get("longitude"))
            )
            found = _extract_finite_coords(n_lat, n_lng)
            if found is not None:
                return found
    return None


def _weather_location_matches(
    host_loc: str,
    *,
    place_city: str,
    place_name: str = "",
    place_id: str = "",
    place_timezone: str = "",
    host_timezone: str = "",
    home_city: str = "",
    is_home_city: bool = False,
    host_coords: tuple[float, float] | None = None,
    place_coords: tuple[float, float] | None = None,
    max_distance_km: float = HOST_WEATHER_MATCH_RADIUS_KM,
) -> bool:
    # Priority 1: coordinate proximity <= 25 km (definitive when both coordinates are available)
    if host_coords is not None and place_coords is not None:
        return haversine_km(host_coords[0], host_coords[1], place_coords[0], place_coords[1]) <= max_distance_km

    # Priority 2: normalized multilingual city alias match
    city = place_city or (home_city if is_home_city else "") or place_name
    norm_host = _normalize_weather_city(host_loc)
    norm_city = _normalize_weather_city(city)
    if norm_host and norm_city:
        if norm_host == norm_city:
            return True
        # Two explicit non-matching cities (e.g. Zurich vs Geneva sharing Europe/Zurich) must NOT match via timezone.
        return False

    # Priority 3: IANA timezone city fallback when one or both city labels are missing
    tz_place_city = _iana_timezone_city(place_timezone)
    tz_host_city = _iana_timezone_city(host_timezone)
    if norm_host and tz_place_city and norm_host == tz_place_city:
        return True
    if norm_city and tz_host_city and norm_city == tz_host_city:
        return True
    if not norm_host and not norm_city and host_timezone and place_timezone:
        return host_timezone.strip() == place_timezone.strip() and host_timezone.strip().upper() != "UTC"
    return False


def _parse_observed_utc(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    txt = str(raw).strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _classify_host_weather_condition(
    condition: str,
    raw_code: Any = "",
    *,
    weather_code: Any = None,
) -> tuple[str, str, int | None, int]:
    """Resolve ``(code, icon, wmo_code, adverse_level)`` strictly via WMO code or canonical ASCII code.

    ZERO free-text Chinese condition guessing: unknown/unstructured labels Fail Open to
    ``("partly_cloudy", "cloud", None, 0)``.
    """
    wmo = normalize_wmo_weather_code(weather_code)
    if wmo is None:
        wmo = normalize_wmo_weather_code(raw_code)
    if wmo is not None:
        canon_code, _cond_zh, icon = wmo_code_to_meta(wmo)
        return canon_code, icon, wmo, wmo_adverse_level(wmo)

    raw_ascii = str(raw_code or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw_ascii in _CANONICAL_WEATHER_CODE_META:
        canon_code, icon, rep_wmo, adv = _CANONICAL_WEATHER_CODE_META[raw_ascii]
        return canon_code, icon, rep_wmo, adv

    cond_ascii = str(condition or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cond_ascii in _CANONICAL_WEATHER_CODE_META:
        canon_code, icon, rep_wmo, adv = _CANONICAL_WEATHER_CODE_META[cond_ascii]
        return canon_code, icon, rep_wmo, adv

    return "partly_cloudy", "cloud", None, 0


def weather_info_from_host_snapshot(
    host_weather: Mapping[str, Any] | None,
    *,
    place_city: str = "",
    place_name: str = "",
    place_id: str = "",
    place_timezone: str = "",
    place_lat: float | None = None,
    place_lng: float | None = None,
    home_city: str = "",
    is_home_city: bool = False,
    tz_name: str = "Asia/Shanghai",
    now_utc: datetime | None = None,
    max_age_seconds: float = HOST_WEATHER_MAX_AGE_SECONDS,
) -> WeatherInfo | None:
    """Convert a fresh, location-matched host weather snapshot into ``WeatherInfo``.

    Matches primarily by ``<= 25 km`` coordinate proximity, falling back to normalized
    multilingual city aliases and IANA timezone city names. Honors host ``valid_until``
    capped at 90 minutes (``5400 s``) so live cottage weather is never discarded prematurely.
    """
    if not isinstance(host_weather, Mapping) or not host_weather:
        return None
    raw_temp = host_weather.get("temperature_c")
    if raw_temp is None:
        raw_temp = host_weather.get("temp_c")
    if raw_temp is None:
        return None
    try:
        temp_c = round(float(raw_temp), 1)
    except (TypeError, ValueError):
        return None
    if temp_c != temp_c or temp_c < -90.0 or temp_c > 65.0:
        return None

    condition = str(
        host_weather.get("condition")
        or host_weather.get("weather_label")
        or host_weather.get("text")
        or ""
    ).strip()
    raw_wmo = normalize_wmo_weather_code(
        host_weather.get("weather_code")
        if host_weather.get("weather_code") is not None
        else host_weather.get("wmo_code")
    )
    raw_code = str(
        host_weather.get("code")
        or host_weather.get("condition_code")
        or host_weather.get("condition_group")
        or ""
    ).strip()
    if raw_wmo is None and not raw_code and not condition:
        return None

    eff_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    obs_raw = (
        host_weather.get("observed_at")
        or host_weather.get("fetched_at")
        or host_weather.get("updated_at")
    )
    obs_dt = _parse_observed_utc(obs_raw)
    if obs_dt is None:
        return None
    age_s = (eff_now - obs_dt).total_seconds()
    eff_max_age = min(HOST_WEATHER_MAX_AGE_SECONDS, max(60.0, float(max_age_seconds)))
    cap_deadline = obs_dt + timedelta(seconds=eff_max_age)
    host_valid_dt = _parse_observed_utc(
        host_weather.get("valid_until") or host_weather.get("expires_at")
    )
    eff_valid_until = min(host_valid_dt, cap_deadline) if host_valid_dt is not None else cap_deadline
    if age_s < -120.0 or eff_now >= eff_valid_until:
        return None

    host_loc = str(host_weather.get("location_name") or host_weather.get("city") or "").strip()
    host_tz = str(
        host_weather.get("timezone")
        or host_weather.get("tz_name")
        or host_weather.get("iana_timezone")
        or ""
    ).strip()
    host_coords = _extract_host_weather_coords(host_weather)
    place_coords = _extract_finite_coords(place_lat, place_lng)
    station = str(host_weather.get("geo_place_id") or "").strip()
    if station and place_id and station != place_id:
        return None
    if not (station and station == place_id) and not _weather_location_matches(
        host_loc,
        place_city=place_city,
        place_name=place_name,
        place_id=place_id,
        place_timezone=place_timezone,
        host_timezone=host_tz,
        home_city=home_city,
        is_home_city=is_home_city,
        host_coords=host_coords,
        place_coords=place_coords,
    ):
        return None

    code, icon, resolved_wmo, resolved_adv = _classify_host_weather_condition(
        condition,
        raw_code,
        weather_code=raw_wmo,
    )
    explicit_adv = host_weather.get("adverse_level")
    if explicit_adv is not None and not isinstance(explicit_adv, bool):
        try:
            resolved_adv = max(0, min(3, int(explicit_adv)))
        except (TypeError, ValueError):
            pass
    if not condition and resolved_wmo is not None:
        condition = wmo_code_to_meta(resolved_wmo)[1]
    time_info = get_local_time_info(tz_name, eff_now)
    solar_phase = str(time_info["solar_phase"])
    if icon == "sun" and solar_phase in ("night", "blue_hour"):
        icon = "moon"

    try:
        hum = int(round(float(host_weather.get("humidity_pct"))))
    except (TypeError, ValueError, OverflowError):
        hum = 60
    try:
        wind = round(float(host_weather.get("wind_kph")), 1)
    except (TypeError, ValueError):
        wind = 8.0
    if not math.isfinite(wind):
        wind = 8.0

    provider = str(host_weather.get("provider") or "").strip().lower()
    source = f"host:{provider}" if provider else "host_snapshot"
    return WeatherInfo(
        code=code,
        condition=condition or raw_code or "多云",
        temperature_c=temp_c,
        humidity_pct=max(0, min(100, hum)),
        wind_kph=max(0.0, wind),
        icon=icon,
        solar_phase=solar_phase,
        source=source,
        fetched_at=obs_dt.isoformat(timespec="seconds"),
        valid_until=eff_valid_until.isoformat(timespec="seconds"),
        weather_code=resolved_wmo,
        adverse_level=resolved_adv,
    )


def is_valid_timezone(tz_name: str | None) -> bool:
    """Return True iff *tz_name* is a known valid IANA timezone (without silently falling back)."""
    name = str(tz_name or "").strip()
    if not name or len(name) > 64 or any(ch.isspace() for ch in name):
        return False
    try:
        ZoneInfo(name)
        return True
    except ZoneInfoNotFoundError:
        return name in _FALLBACK_TZ_OFFSETS
    except (KeyError, ValueError):
        return False


def resolve_tzinfo(tz_name: str | None) -> tuple[timezone | ZoneInfo, str]:
    """Resolve an IANA timezone cleanly with Windows-safe fallback."""
    name = (tz_name or "Asia/Shanghai").strip() or "Asia/Shanghai"
    try:
        return ZoneInfo(name), name
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        if name not in _FALLBACK_TZ_OFFSETS:
            name = "Asia/Shanghai"
        offset_h, abbr = _FALLBACK_TZ_OFFSETS.get(name, (8.0, "CST"))
        return timezone(timedelta(hours=offset_h), name=abbr), name


def get_local_time_info(
    tz_name: str,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute local datetime, formatted label (``14:42 CET``), hour, and solar phase."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tzinfo, canonical_tz = resolve_tzinfo(tz_name)
    local_dt = now.astimezone(tzinfo)
    tz_abbr = local_dt.tzname() or canonical_tz.split("/")[-1]
    hour_float = local_dt.hour + local_dt.minute / 60.0
    phase = compute_solar_phase(hour_float, month=local_dt.month)
    return {
        "timezone": canonical_tz,
        "local_dt": local_dt,
        "local_iso": local_dt.isoformat(timespec="seconds"),
        "local_time_label": f"{local_dt.strftime('%H:%M')} {tz_abbr}",
        "local_time_paren": f"{local_dt.strftime('%H:%M')} ({tz_abbr})",
        "local_hour": local_dt.hour,
        "solar_phase": phase,
        "utc_offset_hours": (local_dt.utcoffset() or timedelta(0)).total_seconds() / 3600.0,
    }


def compute_solar_phase(local_hour: float, month: int = 12, lat: float = 45.0) -> str:
    """Compute solar phase: dawn | morning | afternoon | dusk | blue_hour | night."""
    h = float(local_hour) % 24.0
    # Slight seasonal shift for high-latitude winters.
    winter_shift = 0.7 if (abs(lat) >= 42.0 and month in (11, 12, 1, 2)) else 0.0
    dawn_start = 5.2 + winter_shift
    morning_start = 7.0 + winter_shift
    dusk_start = 17.2 - winter_shift * 1.1
    blue_start = 18.6 - winter_shift * 1.0
    night_start = 19.8 - winter_shift * 0.8

    if dawn_start <= h < morning_start:
        return "dawn"
    if morning_start <= h < 12.0:
        return "morning"
    if 12.0 <= h < dusk_start:
        return "afternoon"
    if dusk_start <= h < blue_start:
        return "dusk"
    if blue_start <= h < night_start:
        return "blue_hour"
    return "night"


def compute_timezone_diff_hours(
    target_tz: str,
    user_tz: str,
    now_utc: datetime | None = None,
) -> float:
    """Return ``target_utc_offset - user_utc_offset`` (e.g., Zurich - Shanghai = -7)."""
    target_info = get_local_time_info(target_tz, now_utc)
    user_info = get_local_time_info(user_tz, now_utc)
    diff = float(target_info["utc_offset_hours"]) - float(user_info["utc_offset_hours"])
    return round(diff, 2)


def weather_for_phase(weather: WeatherInfo, phase: str) -> WeatherInfo:
    """Changing local time only changes the display phase and its sun/moon icon."""
    icon = weather.icon
    if icon in ("sun", "moon"):
        icon = "moon" if phase in ("night", "blue_hour") else "sun"
    return replace(weather, solar_phase=phase, icon=icon)


@dataclass
class _WeatherCacheEntry:
    lat: float
    lng: float
    weather: WeatherInfo
    expires_monotonic: float


class WeatherService:
    """Proxy-aware Open-Meteo client with 30-min TTL & >15 km invalidation."""

    def __init__(
        self,
        *,
        http_proxy: str = "",
        proxy_url: str = "",
        proxy_bypass_domains: Sequence[str] | None = None,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        invalidation_km: float = LOCATION_INVALIDATION_KM,
        offline_only: bool = False,
    ) -> None:
        self.proxy_url = (proxy_url or http_proxy or "").strip()
        self.http_proxy = self.proxy_url
        self.proxy_bypass_domains: list[str] = (
            normalize_bypass_domains(proxy_bypass_domains)
            if proxy_bypass_domains is not None
            else list(DEFAULT_PROXY_BYPASS_DOMAINS)
        )
        self.ttl_seconds = float(ttl_seconds)
        self.invalidation_km = float(invalidation_km)
        self.offline_only = bool(offline_only)
        self._cache: dict[str, _WeatherCacheEntry] = {}
        self._last_real_cache: dict[str, tuple[float, float, WeatherInfo]] = {}
        self._weather_lock = threading.RLock()
        self._inflight: dict[tuple[int, int, int, int], asyncio.Task[tuple[WeatherInfo | None, float]]] = {}
        self._rate_limit_streak: int = 0
        self._backoff_until_utc: datetime | None = None
        self._revision = 0
        self._generation = 0

    def set_proxy_config(
        self,
        *,
        proxy_url: str | None = None,
        bypass_domains: Sequence[str] | None = None,
    ) -> None:
        if proxy_url is not None:
            self.proxy_url = (proxy_url or "").strip()
            self.http_proxy = self.proxy_url
        if bypass_domains is not None:
            self.proxy_bypass_domains = normalize_bypass_domains(bypass_domains, fallback_default=False)

    @property
    def revision(self) -> int:
        with self._weather_lock:
            return self._revision

    def note_change(self) -> None:
        with self._weather_lock:
            self._revision += 1

    def invalidate_all(self) -> None:
        with self._weather_lock:
            self._cache.clear()
            self._last_real_cache.clear()
            self._rate_limit_streak = 0
            self._backoff_until_utc = None
            self._revision += 1
            self._generation += 1

    def _get_recent_real_cached(
        self, key: str, lat: float, lng: float, now: datetime
    ) -> WeatherInfo | None:
        with self._weather_lock:
            entry = self._last_real_cache.get(key)
            if entry is None:
                return None
            r_lat, r_lng, weather = entry
            if haversine_km(r_lat, r_lng, lat, lng) > HOST_WEATHER_MATCH_RADIUS_KM:
                return None
            obs = _parse_observed_utc(weather.fetched_at)
            if obs is None:
                return None
            age_s = (now - obs).total_seconds()
            if age_s < -120.0 or age_s > STALE_REAL_WEATHER_MAX_AGE_SECONDS:
                self._last_real_cache.pop(key, None)
                return None
            return weather

    def _get_cached(self, key: str, lat: float, lng: float, now_utc: datetime | None = None) -> WeatherInfo | None:
        with self._weather_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expiry = _parse_observed_utc(entry.weather.valid_until)
            now = now_utc or datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            if (time.monotonic() >= entry.expires_monotonic or (expiry and now >= expiry)
                    or haversine_km(entry.lat, entry.lng, lat, lng) > self.invalidation_km):
                self._cache.pop(key, None)
                self._revision += 1
                return None
            return entry.weather

    def _store(
        self, key: str, lat: float, lng: float, weather: WeatherInfo,
        now: datetime, generation: int, *, retry_soon: bool = False, retry_after_seconds: float = 0.0,
    ) -> WeatherInfo:
        if retry_after_seconds > 0:
            lifetime = min(self.ttl_seconds, max(60.0, float(retry_after_seconds)))
        else:
            lifetime = min(self.ttl_seconds, 60) if retry_soon else self.ttl_seconds
        observed = _parse_observed_utc(weather.fetched_at) if weather.source != "fallback" else now
        deadline = min(now, observed or now) + timedelta(seconds=lifetime)
        stored = replace(
            weather, fetched_at=(observed or now).isoformat(timespec="seconds"),
            valid_until=deadline.isoformat(timespec="seconds"),
        )
        with self._weather_lock:
            if self._generation == generation and deadline > now:
                prior = self._cache.get(key)
                if prior and prior.weather.fetched_at > stored.fetched_at:
                    return weather_for_phase(prior.weather, stored.solar_phase)
                if len(self._cache) >= 256 and key not in self._cache:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[key] = _WeatherCacheEntry(
                    lat, lng, stored, time.monotonic() + (deadline - now).total_seconds(),
                )
                if stored.source == "open-meteo":
                    if len(self._last_real_cache) >= 256 and key not in self._last_real_cache:
                        self._last_real_cache.pop(next(iter(self._last_real_cache)))
                    self._last_real_cache[key] = (lat, lng, stored)
                self._revision += 1
        return stored

    def get_weather_sync(
        self,
        *,
        lat: float,
        lng: float,
        tz_name: str,
        city: str = "",
        world_mode: str = "real",
        cache_key: str = "default",
        now_utc: datetime | None = None,
    ) -> WeatherInfo:
        """Return cached real-time weather if warm (or recent real cache), else deterministic offline weather."""
        time_info = get_local_time_info(tz_name, now_utc)
        solar_phase = str(time_info["solar_phase"])
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        cached = self._get_cached(cache_key, lat, lng, now)
        if cached is not None:
            return weather_for_phase(cached, solar_phase)
        if world_mode != "custom" and not self.offline_only:
            stale_real = self._get_recent_real_cached(cache_key, lat, lng, now)
            if stale_real is not None:
                return replace(weather_for_phase(stale_real, solar_phase), source="open-meteo:stale_cache")
        return self.build_offline_fallback(
            lat=lat,
            lng=lng,
            city=city,
            world_mode=world_mode,
            local_dt=time_info["local_dt"],
            solar_phase=solar_phase,
        )

    async def get_weather(
        self,
        *,
        lat: float,
        lng: float,
        tz_name: str,
        city: str = "",
        world_mode: str = "real",
        cache_key: str = "default",
        now_utc: datetime | None = None,
        force_refresh: bool = False,
    ) -> WeatherInfo:
        """Fetch weather via Open-Meteo (with proxy + TTL cache) or deterministic fallback."""
        time_info = get_local_time_info(tz_name, now_utc)
        solar_phase = str(time_info["solar_phase"])

        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        generation = self._generation
        if not force_refresh:
            cached = self._get_cached(cache_key, lat, lng, now)
            if cached is not None:
                return weather_for_phase(cached, solar_phase)

        online = world_mode != "custom" and not self.offline_only
        fetched: WeatherInfo | None = None
        retry_after_s = 0.0
        if online:
            with self._weather_lock:
                remaining_backoff = (
                    (self._backoff_until_utc - now).total_seconds()
                    if self._backoff_until_utc is not None
                    else 0.0
                )
            if not force_refresh and remaining_backoff > 0:
                retry_after_s = remaining_backoff
            else:
                fetched, retry_after_s = await self._fetch_open_meteo_coalesced(
                    lat, lng, solar_phase, generation=generation, now=now
                )
        observed = _parse_observed_utc(fetched.fetched_at) if fetched else None
        is_fresh_real = bool(
            fetched is not None
            and observed is not None
            and -120 <= (now - observed).total_seconds() < self.ttl_seconds
        )
        retry_soon = False
        if not is_fresh_real:
            stale_real = (
                self._get_recent_real_cached(cache_key, lat, lng, now)
                if (online and not force_refresh)
                else None
            )
            if stale_real is not None:
                fetched = replace(
                    weather_for_phase(stale_real, solar_phase),
                    source="open-meteo:stale_cache",
                    fetched_at=now.isoformat(timespec="seconds"),
                )
                retry_soon = True
            else:
                fetched = self.build_offline_fallback(
                    lat=lat, lng=lng, city=city, world_mode=world_mode,
                    local_dt=time_info["local_dt"], solar_phase=solar_phase,
                )
                retry_soon = online
        return self._store(
            cache_key, lat, lng, fetched, now, generation,
            retry_soon=retry_soon, retry_after_seconds=retry_after_s,
        )

    async def _fetch_open_meteo_coalesced(
        self,
        lat: float,
        lng: float,
        solar_phase: str,
        *,
        generation: int,
        now: datetime | None = None,
    ) -> tuple[WeatherInfo | None, float]:
        """Single-flight coalesce concurrent Open-Meteo requests for the same location bucket."""
        loop = asyncio.get_running_loop()
        bucket_key = (id(loop), generation, int(round(lat * 100.0)), int(round(lng * 100.0)))
        with self._weather_lock:
            task = self._inflight.get(bucket_key)
            if task is None or task.done():
                task = loop.create_task(self._fetch_open_meteo_with_backoff(lat, lng, solar_phase, now=now))
                self._inflight[bucket_key] = task

                def _cleanup(done: asyncio.Task[Any]) -> None:
                    with self._weather_lock:
                        if self._inflight.get(bucket_key) is done:
                            self._inflight.pop(bucket_key, None)
                    if not done.cancelled():
                        try:
                            done.exception()
                        except Exception:
                            pass

                task.add_done_callback(_cleanup)
        try:
            weather, retry_after_s = await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled() and not asyncio.current_task().cancelling():
                return None, 0.0
            raise
        if weather is not None:
            return weather_for_phase(weather, solar_phase), retry_after_s
        return None, retry_after_s

    async def _fetch_open_meteo_with_backoff(
        self,
        lat: float,
        lng: float,
        solar_phase: str,
        *,
        now: datetime | None = None,
    ) -> tuple[WeatherInfo | None, float]:
        self._last_http_retry_after = 0.0
        self._active_fetch_now = now
        try:
            weather = await self._fetch_open_meteo(lat, lng, solar_phase)
        finally:
            self._active_fetch_now = None
        return weather, float(getattr(self, "_last_http_retry_after", 0.0) or 0.0)

    def _record_rate_limit_backoff(self, retry_after_hint: float = 0.0, *, now: datetime | None = None) -> float:
        schedule = (120.0, 300.0, 900.0)
        ref_now = now or datetime.now(timezone.utc)
        with self._weather_lock:
            self._rate_limit_streak += 1
            base = schedule[min(self._rate_limit_streak - 1, len(schedule) - 1)]
            cooldown = min(3600.0, max(base, float(retry_after_hint or 0.0)))
            self._backoff_until_utc = ref_now + timedelta(seconds=cooldown)
            return cooldown

    async def _fetch_open_meteo(
        self,
        lat: float,
        lng: float,
        solar_phase: str,
    ) -> WeatherInfo | None:
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat:.4f}&longitude={lng:.4f}"
            "&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
        )
        try:
            status, raw_body, _ = await http_get_bytes(
                url,
                proxy_url=self.proxy_url,
                legacy_http_proxy=self.http_proxy,
                bypass_domains=self.proxy_bypass_domains,
                timeout_seconds=OPEN_METEO_TIMEOUT_SECONDS,
                max_bytes=256 * 1024,
            )
            if status in (429, 503):
                hint_s = 0.0
                try:
                    maybe_doc = json.loads(raw_body.decode("utf-8", errors="ignore")) if raw_body else None
                    if isinstance(maybe_doc, dict) and maybe_doc.get("retry_after") is not None:
                        hint_s = float(maybe_doc["retry_after"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    hint_s = 0.0
                if status == 429 or hint_s > 0:
                    self._last_http_retry_after = self._record_rate_limit_backoff(
                        hint_s, now=getattr(self, "_active_fetch_now", None)
                    )
                    diagnostics.logger.debug(
                        "Open-Meteo throttled (HTTP %s); backing off %.0fs", status, self._last_http_retry_after
                    )
                return None
            if status != 200:
                return None
            with self._weather_lock:
                self._rate_limit_streak = 0
                self._backoff_until_utc = None
            data = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            diagnostics.logger.debug("Open-Meteo unavailable (%s), using deterministic fallback", type(exc).__name__)
            return None

        current = data.get("current")
        if not isinstance(current, dict):
            return None
        wmo = normalize_wmo_weather_code(current.get("weather_code"))
        if wmo is None:
            return None
        try:
            temp = round(float(current.get("temperature_2m")), 1)
            humidity = int(round(float(current.get("relative_humidity_2m"))))
            wind = round(float(current.get("wind_speed_10m")), 1)
        except (TypeError, ValueError, OverflowError):
            return None
        if not (-90 <= temp <= 65 and 0 <= humidity <= 100 and math.isfinite(wind) and wind >= 0):
            return None
        eff_wmo = wmo
        code, condition, icon = wmo_code_to_meta(eff_wmo)
        if icon == "sun" and solar_phase in ("night", "blue_hour"):
            icon = "moon"
        return WeatherInfo(
            code=code,
            condition=condition,
            temperature_c=temp,
            humidity_pct=humidity,
            wind_kph=wind,
            icon=icon,
            solar_phase=solar_phase,
            source="open-meteo",
            fetched_at=(_parse_observed_utc(current.get("time")) or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            weather_code=eff_wmo,
            adverse_level=wmo_adverse_level(eff_wmo),
        )

    @staticmethod
    def build_offline_fallback(
        *,
        lat: float,
        lng: float,
        city: str,
        world_mode: str,
        local_dt: datetime,
        solar_phase: str,
    ) -> WeatherInfo:
        """Deterministic seasonal/city weather profile (100% offline reproducible)."""
        month = local_dt.month
        city_lower = (city or "").lower()
        seed_raw = f"{round(lat, 1)}:{round(lng, 1)}:{local_dt.strftime('%Y-%m-%d')}:{local_dt.hour // 3}"
        digest = int(hashlib.md5(seed_raw.encode("utf-8")).hexdigest()[:8], 16)

        if world_mode == "custom":
            profiles = [
                ("rain_light", "微雨", 16.0, 76, 9.0, "rain", 61),
                ("partly_cloudy", "清风多云", 18.0, 62, 10.0, "cloud", 2),
                ("clear", "朗晴微风", 19.5, 54, 7.5, "sun", 0),
            ]
            code, cond, temp, hum, wind, icon, wmo = profiles[digest % len(profiles)]
            if icon == "sun" and solar_phase in ("night", "blue_hour"):
                icon = "moon"
            return WeatherInfo(
                code=code,
                condition=cond,
                temperature_c=temp,
                humidity_pct=hum,
                wind_kph=wind,
                icon=icon,
                solar_phase=solar_phase,
                source="fallback",
                weather_code=wmo,
                adverse_level=wmo_adverse_level(wmo),
            )

        # Generic latitude + climate-zone + season estimate (100% city-agnostic)
        abs_lat = abs(lat)
        is_winter = (month in (12, 1, 2)) if lat >= 0 else (month in (6, 7, 8))
        is_summer = (month in (6, 7, 8)) if lat >= 0 else (month in (12, 1, 2))
        if abs_lat <= 18.0:
            base_temp = 27.5 + (1.5 if is_summer else -0.5)
        elif abs_lat <= 35.0:
            base_temp = 22.0 + (-8.5 if is_winter else (6.0 if is_summer else 0.5))
        else:
            base_temp = 17.0 - (abs_lat - 35.0) * 0.45 + (-13.5 if is_winter else (6.5 if is_summer else 0.0))

        temp = round(base_temp + ((digest % 7) - 3) * 0.7, 1)
        if temp <= 0.5:
            code, cond, hum, wind, icon, wmo = ("snow_light", "小雪", 76, 11.0, "snow", 71)
        elif digest % 5 == 0:
            code, cond, hum, wind, icon, wmo = ("rain_light", "小雨", 79, 12.0, "rain", 61)
        elif digest % 2 == 0:
            code, cond, hum, wind, icon, wmo = ("partly_cloudy", "多云", 62, 10.0, "cloud", 2)
        else:
            code, cond, hum, wind, icon, wmo = ("clear", "晴朗", 54, 8.0, "sun", 0)

        if icon == "sun" and solar_phase in ("night", "blue_hour"):
            icon = "moon"

        return WeatherInfo(
            code=code,
            condition=cond,
            temperature_c=temp,
            humidity_pct=hum,
            wind_kph=wind,
            icon=icon,
            solar_phase=solar_phase,
            source="fallback",
            fetched_at=utc_now_iso(),
            weather_code=wmo,
            adverse_level=wmo_adverse_level(wmo),
        )
