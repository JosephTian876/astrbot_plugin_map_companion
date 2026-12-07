"""Deterministic 0-LLM-token routing, intermodal airport composition, ETA calculation,
and 3-tier commute realism engine with SQLite-cached online OSM/AMap enhancement.

Supports:
- Transit modes: ``walk``, ``bike``, ``tram``, ``subway``, ``bus``, ``taxi``,
  ``rail``, ``car``, ``ferry``, ``flight``, ``custom``
- Multi-leg intermodal composition for long-haul real-world trips (``>= 450 km``):
  ``Origin -> [ground/rail] -> Airport A -> [great-circle flight] -> Airport B -> [ground/rail] -> Destination``
  using world ``kind == "airport"`` nodes (within 120 km) or ``assets/major_airports.json``
  (~130 global IATA hubs, zero API calls).
- Context-aware 0-token transport choice (weather, temperature, late night, persona/budget).
- Proxy-safe online routing cached in SQLite ``route_cache`` (30-day TTL):
  - Outside China: FOSSGIS OSM separated graphs (``routing.openstreetmap.de/routed-{foot,bike,car}``)
    -> FOSSGIS Valhalla (``valhalla1.openstreetmap.de/route``, ``pedestrian``/``bicycle``/``auto``/``multimodal``)
    -> BRouter (``brouter.de/brouter`` ``trekking``/``rail`` fallback)
    -> deterministic hub-corridor / great-circle fallback (never uses ``router.project-osrm.org/foot/``).
  - Inside China: host AMap proxy or direct AMap v3 (``walking`` / ``driving`` / ``transit/integrated``).
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .coord_transform import (
    gcj02_to_wgs84,
    great_circle_points,
    haversine_km,
    is_in_china_mainland,
    wgs84_to_gcj02,
)
from .proxy_config import DEFAULT_PROXY_BYPASS_DOMAINS, http_get_bytes, normalize_bypass_domains
from .world_models import PlaceNode, TransitEdge, WeatherInfo

logger = logging.getLogger(__name__)

# Mode parameters: (detour_multiplier, speed_kmh, fixed_buffer_min, label_zh)
TRANSIT_MODE_SPECS: dict[str, tuple[float, float, float, str]] = {
    "walk": (1.25, 4.8, 1.0, "步行"),
    "bike": (1.22, 15.0, 2.0, "骑行"),
    "tram": (1.28, 18.0, 4.0, "有轨电车"),
    "bus": (1.30, 22.0, 6.0, "公交"),
    "subway": (1.20, 32.0, 5.0, "地铁"),
    "taxi": (1.28, 36.0, 4.0, "打车"),
    "car": (1.30, 42.0, 3.0, "乘车"),
    "rail": (1.22, 140.0, 12.0, "城际铁路"),
    "ferry": (1.08, 28.0, 12.0, "轮渡"),
    "flight": (1.00, 850.0, 90.0, "直飞航班"),
    "custom": (1.15, 14.0, 2.0, "林间小径"),
}

REALISM_LEVEL_LABELS: dict[int, str] = {
    1: "意境轻享档",
    2: "标准生活档",
    3: "硬核拟真档",
}

BAD_WEATHER_CODES: frozenset[str] = frozenset({
    "rain_heavy",
    "storm",
    "thunderstorm",
    "snow_heavy",
    "blizzard",
    "sleet",
})

ADVERSE_TRANSIT_WEATHER_CODES: frozenset[str] = BAD_WEATHER_CODES | frozenset({
    "rain",
    "rain_light",
    "rain_moderate",
    "drizzle",
    "snow",
    "snow_light",
    "snow_moderate",
    "hail",
})

ROUTE_CACHE_TTL_SECONDS = 30.0 * 86400.0
_BROUTER_TRANSIT_RECOMPUTE_MODES: frozenset[str] = frozenset({
    "rail",
    "tram",
    "subway",
    "bus",
    "transit",
    "flight",
})
_TRANSIT_FALLBACK_SPEC: tuple[float, float, float, str] = (1.25, 24.0, 5.0, "公共交通")
_MAJOR_AIRPORTS_CACHE: list[dict[str, Any]] | None = None
_MAJOR_RAIL_HUBS_CACHE: list[dict[str, Any]] | None = None


def estimate_routed_duration_min(distance_km: float, mode: str) -> float:
    """Recompute realistic transit duration from an ALREADY-ROUTED track/road ``distance_km``.

    Unlike straight-line estimation, this does NOT apply the detour multiplier twice because
    the geometry provider (e.g. BRouter ``rail`` profile) already supplied real track distance.
    """
    m = str(mode or "walk").strip().lower()
    _detour, speed_kmh, buffer_min, _label = TRANSIT_MODE_SPECS.get(
        m,
        _TRANSIT_FALLBACK_SPEC if m == "transit" else TRANSIT_MODE_SPECS["car"],
    )
    dist = max(0.0, float(distance_km or 0.0))
    return round(max(2.0, (dist / max(1.0, float(speed_kmh))) * 60.0 + float(buffer_min)), 1)


def is_brouter_fake_45kmh_duration(distance_km: float, duration_min: float, mode: str) -> bool:
    """Detect the unmistakable BRouter fixed 45 km/h bogus transit speed signature."""
    m = str(mode or "").strip().lower()
    if m not in _BROUTER_TRANSIT_RECOMPUTE_MODES:
        return False
    dist = float(distance_km or 0.0)
    dur = float(duration_min or 0.0)
    if dist < 0.5 or dur <= 0.0:
        return False
    implied_kmh = dist / (dur / 60.0)
    return 43.0 <= implied_kmh <= 47.0


def load_major_rail_hubs(assets_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load and cache the built-in CC0 global major rail / HSR hub table (0 API calls)."""
    global _MAJOR_RAIL_HUBS_CACHE
    if _MAJOR_RAIL_HUBS_CACHE is not None and assets_dir is None:
        return _MAJOR_RAIL_HUBS_CACHE
    base = Path(assets_dir) if assets_dir else (Path(__file__).resolve().parent.parent / "assets")
    path = base / "major_rail_hubs.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = [dict(item) for item in raw if isinstance(item, Mapping) and item.get("code")]
    except Exception as exc:
        logger.debug("Failed to load major_rail_hubs.json from %s: %s", path, exc)
        items = []
    if assets_dir is None:
        _MAJOR_RAIL_HUBS_CACHE = items
    return items


def find_nearest_rail_hub(
    lat: float,
    lng: float,
    *,
    world_places: Sequence[PlaceNode] | None = None,
    max_world_km: float = 60.0,
    max_global_km: float = 180.0,
    assets_dir: str | Path | None = None,
) -> dict[str, Any] | None:
    """Resolve nearest rail/HSR hub: world station <=60km first, else built-in ``major_rail_hubs.json``."""
    best_world: tuple[float, PlaceNode] | None = None
    for p in world_places or ():
        if (p.kind or "").strip().lower() not in ("station", "rail_hub", "train_station"):
            continue
        if p.lat == 0.0 and p.lng == 0.0:
            continue
        d = haversine_km(lat, lng, p.lat, p.lng)
        if d <= max_world_km and (best_world is None or d < best_world[0]):
            best_world = (d, p)
    if best_world is not None:
        d, p = best_world
        return {
            "code": str(p.place_id or "STN")[:8].upper(),
            "name_zh": p.name,
            "city": p.city or p.name,
            "lat": float(p.lat),
            "lng": float(p.lng),
            "kind": "rail",
            "distance_km": round(d, 2),
            "source": "world_place",
        }

    hubs = load_major_rail_hubs(assets_dir=assets_dir)
    best_global: tuple[float, dict[str, Any]] | None = None
    for hb in hubs:
        try:
            hlat, hlng = float(hb["lat"]), float(hb["lng"])
        except Exception:
            continue
        d = haversine_km(lat, lng, hlat, hlng)
        if d <= max_global_km and (best_global is None or d < best_global[0]):
            best_global = (d, hb)
    if best_global is None:
        return None
    d, hb = best_global
    return {
        "code": str(hb.get("code") or ""),
        "name_zh": str(hb.get("name_zh") or hb.get("code") or "枢纽火车站"),
        "city": str(hb.get("city") or ""),
        "country": str(hb.get("country") or ""),
        "lat": float(hb["lat"]),
        "lng": float(hb["lng"]),
        "kind": str(hb.get("kind") or "rail"),
        "distance_km": round(d, 2),
        "source": "major_rail_hubs",
    }


def smooth_corridor_waypoints(
    control_pts: Sequence[Sequence[float]],
    *,
    steps_per_seg: int = 8,
) -> list[list[float]]:
    """Generate smooth Catmull-Rom corridor waypoints passing cleanly through hub control points."""
    pts = [[float(p[0]), float(p[1])] for p in control_pts if len(p) >= 2]
    if len(pts) < 2:
        return pts
    if len(pts) == 2:
        gc = great_circle_points(pts[0][0], pts[0][1], pts[1][0], pts[1][1], steps=max(6, steps_per_seg))
        return [[round(p[0], 6), round(p[1], 6)] for p in gc]

    out: list[list[float]] = []
    n = len(pts)
    steps = max(4, int(steps_per_seg))
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for s in range(steps):
            t = s / float(steps)
            t2, t3 = t * t, t * t * t
            lat = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            lng = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            cand = [round(max(-85.0, min(85.0, lat)), 6), round(max(-180.0, min(180.0, lng)), 6)]
            if not out or abs(out[-1][0] - cand[0]) > 1e-6 or abs(out[-1][1] - cand[1]) > 1e-6:
                out.append(cand)
    end_pt = [round(pts[-1][0], 6), round(pts[-1][1], 6)]
    if not out or abs(out[-1][0] - end_pt[0]) > 1e-6 or abs(out[-1][1] - end_pt[1]) > 1e-6:
        out.append(end_pt)
    return out


def load_major_airports(assets_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load and cache the built-in ~130 global IATA major airport hub table (0 API calls)."""
    global _MAJOR_AIRPORTS_CACHE
    if _MAJOR_AIRPORTS_CACHE is not None and assets_dir is None:
        return _MAJOR_AIRPORTS_CACHE
    base = Path(assets_dir) if assets_dir else (Path(__file__).resolve().parent.parent / "assets")
    path = base / "major_airports.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = [dict(item) for item in raw if isinstance(item, Mapping) and item.get("iata")]
    except Exception as exc:
        logger.debug("Failed to load major_airports.json from %s: %s", path, exc)
        items = []
    if assets_dir is None:
        _MAJOR_AIRPORTS_CACHE = items
    return items


def find_nearest_airport(
    lat: float,
    lng: float,
    *,
    world_places: Sequence[PlaceNode] | None = None,
    max_world_km: float = 120.0,
    max_global_km: float = 450.0,
    assets_dir: str | Path | None = None,
) -> dict[str, Any] | None:
    """Resolve nearest airport: 1st priority world ``kind == 'airport'`` <=120km, else ``major_airports.json``."""
    best_world: tuple[float, PlaceNode] | None = None
    for p in world_places or ():
        if (p.kind or "").strip().lower() != "airport":
            continue
        if p.lat == 0.0 and p.lng == 0.0:
            continue
        d = haversine_km(lat, lng, p.lat, p.lng)
        if d <= max_world_km and (best_world is None or d < best_world[0]):
            best_world = (d, p)
    if best_world is not None:
        d, p = best_world
        iata = ""
        for token in (p.name, p.subtitle, p.place_id):
            txt = str(token or "")
            if "(" in txt and ")" in txt:
                inside = txt.split("(", 1)[1].split(")", 1)[0].strip()
                if len(inside) == 3 and inside.isalpha() and inside.isupper():
                    iata = inside
                    break
        return {
            "iata": iata,
            "name_zh": p.name,
            "city": p.city or p.name,
            "lat": float(p.lat),
            "lng": float(p.lng),
            "tz": p.timezone,
            "distance_km": round(d, 2),
            "source": "world_place",
        }

    airports = load_major_airports(assets_dir=assets_dir)
    best_global: tuple[float, dict[str, Any]] | None = None
    for ap in airports:
        try:
            alat = float(ap["lat"])
            alng = float(ap["lng"])
        except Exception:
            continue
        d = haversine_km(lat, lng, alat, alng)
        if d <= max_global_km and (best_global is None or d < best_global[0]):
            best_global = (d, ap)
    if best_global is None:
        return None
    d, ap = best_global
    return {
        "iata": str(ap.get("iata") or ""),
        "name_zh": str(ap.get("name_zh") or ap.get("iata") or "国际机场"),
        "city": str(ap.get("city") or ""),
        "country": str(ap.get("country") or ""),
        "lat": float(ap["lat"]),
        "lng": float(ap["lng"]),
        "tz": str(ap.get("tz") or "UTC"),
        "distance_km": round(d, 2),
        "source": "major_airports",
    }


def downsample_polyline(pts: Sequence[Sequence[float]], max_points: int = 96) -> list[list[float]]:
    """Uniformly downsample a polyline to ``<= max_points`` while always keeping endpoints."""
    clean = [[round(float(p[0]), 6), round(float(p[1]), 6)] for p in pts if len(p) >= 2]
    if len(clean) <= max_points:
        return clean
    cap = max(2, int(max_points))
    step = (len(clean) - 1) / float(cap - 1)
    out = [clean[int(round(i * step))] for i in range(cap - 1)]
    out.append(clean[-1])
    return out


def decode_encoded_polyline(encoded: str, precision: int = 6) -> list[list[float]]:
    """Decode a Google/Valhalla encoded polyline string into ``[[lat, lng], ...]`` (pure stdlib)."""
    if not isinstance(encoded, str) or not encoded:
        return []
    factor = float(10 ** max(1, int(precision)))
    pts: list[list[float]] = []
    idx = 0
    length = len(encoded)
    lat = 0
    lng = 0
    while idx < length:
        for is_lng in (False, True):
            shift = 0
            result = 0
            while idx < length:
                b = ord(encoded[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lng:
                lng += delta
            else:
                lat += delta
        lat_f = lat / factor
        lng_f = lng / factor
        if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0:
            pts.append([round(lat_f, 6), round(lng_f, 6)])
    return pts


def compute_cumulative_ratios(waypoints: Sequence[Sequence[float]]) -> list[float]:
    """Compute cumulative normalized [0.0..1.0] geodesic distances along ``waypoints``."""
    n = len(waypoints)
    if n <= 0:
        return []
    if n == 1:
        return [0.0]
    cum = [0.0]
    total = 0.0
    for i in range(1, n):
        d = haversine_km(
            float(waypoints[i - 1][0]),
            float(waypoints[i - 1][1]),
            float(waypoints[i][0]),
            float(waypoints[i][1]),
        )
        total += max(0.0, d)
        cum.append(total)
    if total <= 1e-9:
        return [round(i / float(n - 1), 6) for i in range(n)]
    return [round(v / total, 6) for v in cum]


def _flatten_leg_waypoints(legs: Sequence[RouteLeg]) -> list[list[float]]:
    merged: list[list[float]] = []
    for leg in legs:
        for pt in leg.waypoints:
            if len(pt) < 2:
                continue
            cand = [round(float(pt[0]), 6), round(float(pt[1]), 6)]
            if merged and abs(merged[-1][0] - cand[0]) < 1e-6 and abs(merged[-1][1] - cand[1]) < 1e-6:
                continue
            merged.append(cand)
    return merged


@dataclass
class RouteLeg:
    """One segment of a single-mode or multi-leg intermodal RoutePlan."""

    mode: str
    label: str
    from_name: str
    to_name: str
    distance_km: float
    duration_min: float
    waypoints: list[list[float]] = field(default_factory=list)
    phase_kind: str = "ground"  # "ground" | "rail" | "flight" | "ferry"
    from_iata: str = ""
    to_iata: str = ""
    source: str = "deterministic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "label": self.label,
            "from_name": self.from_name,
            "to_name": self.to_name,
            "distance_km": round(float(self.distance_km), 2),
            "duration_min": round(float(self.duration_min), 1),
            "waypoints": [list(p) for p in self.waypoints],
            "phase_kind": self.phase_kind,
            "from_iata": self.from_iata,
            "to_iata": self.to_iata,
            "source": self.source,
        }


@dataclass
class RoutePlan:
    """Deterministic or online-enhanced (optionally multi-leg intermodal) route computation output."""

    edge_id: str
    from_place_id: str
    to_place_id: str
    to_place_name: str
    mode: str
    mode_label: str
    distance_km: float
    duration_min: float
    effective_duration_min: float
    realism_level: int
    chat_locked: bool
    waypoints: list[list[float]] = field(default_factory=list)
    legs: list[RouteLeg] = field(default_factory=list)
    cumulative_ratios: list[float] = field(default_factory=list)
    indoor_suggestion: str = ""
    realism_note: str = ""
    flight_window: dict[str, Any] | None = None
    jetlag_note: str = ""
    source: str = "deterministic"
    total_days: int = 1
    from_place_name: str = ""
    from_city: str = ""
    to_city: str = ""

    def __post_init__(self) -> None:
        if not self.cumulative_ratios and self.waypoints:
            self.cumulative_ratios = compute_cumulative_ratios(self.waypoints)

    def to_transit_dict(
        self,
        started_at: datetime,
        speed_multiplier: float = 1.0,
        *,
        journey_days: int | None = None,
    ) -> dict[str, Any]:
        mult = max(0.1, float(speed_multiplier))
        sim_minutes = max(0.25, self.effective_duration_min / mult)
        eta_dt = started_at + timedelta(minutes=sim_minutes)
        inferred_days = max(1, int(math.ceil(self.duration_min / 1440.0))) if self.duration_min >= 1440.0 else 1
        resolved_days = (
            max(1, int(journey_days))
            if (journey_days is not None and int(journey_days) >= 1)
            else max(int(self.total_days or 1), inferred_days)
        )
        is_multi_day = resolved_days >= 2
        eta_minutes = max(1, int(math.ceil(self.duration_min)))
        if is_multi_day:
            journey_progress_label = f"行进中 · 第 1/{resolved_days} 天"
            route_estimate_label = f"全程约 {resolved_days} 天"
        else:
            if eta_minutes < 60:
                journey_progress_label = f"预计 {eta_minutes} 分钟抵达"
            else:
                journey_progress_label = f"预计 {RoutingEngine.format_duration_zh(eta_minutes)}抵达"
            route_estimate_label = f"路线预估 {RoutingEngine.format_duration_zh(self.duration_min)}"
        initial_phase = "boarding" if self.mode == "flight" else "en_route"
        initial_phase_label = "登机起飞" if self.mode == "flight" else "出发中"
        return {
            "edge_id": self.edge_id,
            "mode": self.mode,
            "mode_label": self.mode_label,
            "from_place_id": self.from_place_id,
            "from_place_name": self.from_place_name,
            "from_city": self.from_city,
            "to_place_id": self.to_place_id,
            "to_place_name": self.to_place_name,
            "to_city": self.to_city,
            "started_at": started_at.isoformat(timespec="seconds"),
            "eta_at": eta_dt.isoformat(timespec="seconds"),
            "duration_min": round(self.duration_min, 1),
            "effective_duration_min": round(sim_minutes, 2),
            "distance_km": round(self.distance_km, 2),
            "progress": 0.0,
            "eta_minutes": eta_minutes,
            "transit_phase": initial_phase,
            "phase_label": initial_phase_label,
            "is_multi_day": is_multi_day,
            "total_days": resolved_days,
            "current_day": 1,
            "journey_progress_label": journey_progress_label,
            "route_estimate_label": route_estimate_label,
            "realism_level": self.realism_level,
            "realism_label": REALISM_LEVEL_LABELS.get(self.realism_level, "意境轻享档"),
            "chat_locked": self.chat_locked,
            "indoor_suggestion": self.indoor_suggestion,
            "realism_note": self.realism_note,
            "flight_window": self.flight_window,
            "jetlag_note": self.jetlag_note,
            "waypoints": [list(p) for p in self.waypoints],
            "cumulative_ratios": list(self.cumulative_ratios or compute_cumulative_ratios(self.waypoints)),
            "legs": [leg.to_dict() for leg in self.legs],
            "speed_multiplier": mult,
            "source": self.source,
        }


def _extract_weather_code_temp(weather: WeatherInfo | Mapping[str, Any] | None) -> tuple[str, float | None]:
    if weather is None:
        return "", None
    if isinstance(weather, WeatherInfo):
        return str(weather.code or "").strip().lower(), float(weather.temperature_c)
    if isinstance(weather, Mapping):
        code = str(weather.get("code") or weather.get("condition_code") or "").strip().lower()
        cond = str(weather.get("condition") or "").strip().lower()
        if not code:
            if any(k in cond for k in ("暴雪", "大雪", "blizzard", "snow")):
                code = "snow_heavy" if ("暴" in cond or "大" in cond) else "snow"
            elif any(k in cond for k in ("暴雨", "大雨", "雷", "storm")):
                code = "rain_heavy"
            elif any(k in cond for k in ("雨", "rain")):
                code = "rain"
        temp_val = weather.get("temperature_c")
        try:
            temp = float(temp_val) if temp_val is not None else None
        except Exception:
            temp = None
        return code, temp
    return "", None


def _phase_kind_for_mode(mode: str) -> str:
    m = str(mode or "walk").strip().lower()
    if m == "flight":
        return "flight"
    if m in ("rail", "subway", "tram"):
        return "rail"
    if m == "ferry":
        return "ferry"
    return "ground"


class RoutingEngine:
    """Zero-token routing calculator with intermodal flight composition & SQLite-cached OSRM/AMap enhancement."""

    def __init__(
        self,
        *,
        http_proxy: str = "",
        proxy_url: str = "",
        proxy_bypass_domains: Sequence[str] | None = None,
        amap_key: str = "",
        enable_online_routing: bool = True,
        storage: Any | None = None,
        assets_dir: str | Path | None = None,
    ) -> None:
        self.proxy_url = (proxy_url or http_proxy or "").strip()
        self.http_proxy = self.proxy_url
        self.proxy_bypass_domains: list[str] = (
            normalize_bypass_domains(proxy_bypass_domains)
            if proxy_bypass_domains is not None
            else list(DEFAULT_PROXY_BYPASS_DOMAINS)
        )
        self.amap_key = amap_key.strip()
        self.enable_online_routing = bool(enable_online_routing)
        self.storage = storage
        self.assets_dir = Path(assets_dir) if assets_dir else None
        self._route_cache: dict[str, dict[str, Any]] = {}
        self._prewarming_keys: set[str] = set()
        self._amap_proxy: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self._amap_proxy_available_fn: Callable[[], bool] = lambda: False
        self._offline_route_provider: Callable[[str], dict[str, Any] | None] | None = None

    def set_offline_route_provider(
        self,
        provider: Callable[[str], dict[str, Any] | None] | None,
    ) -> None:
        """Attach an optional offline regional pack route-cache lookup provider."""
        self._offline_route_provider = provider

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

    def set_online_routing_enabled(self, enabled: bool) -> None:
        self.enable_online_routing = bool(enabled)

    def attach_amap_proxy(
        self,
        *,
        amap_proxy: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None,
        amap_proxy_available_fn: Callable[[], bool] | None = None,
    ) -> None:
        """Attach or detach private_companion server-side AMap direction proxy."""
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

    @staticmethod
    def infer_mode(
        distance_km: float,
        world_mode: str = "real",
        *,
        weather: WeatherInfo | Mapping[str, Any] | None = None,
        local_hour: int | float | None = None,
        persona_tags: Sequence[str] | None = None,
        budget_tier: str | None = None,
    ) -> str:
        """Context-aware 0-token transport selection from distance, weather, hour, persona & budget."""
        if world_mode == "custom":
            return "walk" if distance_km < 8.0 else "custom"

        if distance_km >= 450.0:
            return "flight"
        if distance_km >= 55.0:
            return "rail"

        w_code, w_temp = _extract_weather_code_temp(weather)
        is_adverse = (w_code in ADVERSE_TRANSIT_WEATHER_CODES) or (w_temp is not None and w_temp <= -4.0)

        is_late_night = False
        if local_hour is not None:
            try:
                hf = float(local_hour) % 24.0
                is_late_night = (hf >= 23.5) or (hf < 5.5)
            except Exception:
                is_late_night = False

        tags_low = " ".join(str(t or "").strip().lower() for t in (persona_tags or ()))
        budget = str(budget_tier or "").strip().lower()
        is_frugal = budget in ("frugal", "student", "budget", "low") or any(
            k in tags_low for k in ("student", "frugal", "学生", "节俭", "骑行", "慢行")
        )
        is_luxury = budget in ("luxury", "touring", "comfort", "high") or any(
            k in tags_low for k in ("luxury", "vip", "touring", "专车", "优雅", "巡演")
        )

        # Base mode by distance + persona/budget
        if distance_km >= 6.5:
            mode = "car" if is_luxury else "subway"
        elif distance_km >= 1.6:
            if is_luxury:
                mode = "taxi"
            elif is_frugal and not is_adverse and distance_km <= 4.5:
                mode = "bike"
            else:
                mode = "tram"
        else:
            if is_adverse and distance_km > 0.6:
                mode = "taxi" if (is_luxury or is_late_night) else "tram"
            elif is_frugal and not is_adverse and distance_km >= 1.2:
                mode = "walk"
            else:
                mode = "walk"

        # Adverse weather protects against long exposure on foot/bike
        if is_adverse and mode in ("walk", "bike") and distance_km > 0.6:
            if is_luxury or is_late_night:
                mode = "taxi"
            elif distance_km >= 4.0:
                mode = "subway"
            else:
                mode = "tram"

        # Late night (23:30-05:30): replace public transit (tram/subway/bus) with taxi/car
        if is_late_night and mode in ("tram", "subway", "bus"):
            mode = "car" if is_luxury else "taxi"

        return mode

    @staticmethod
    def estimate_duration_min(
        distance_km: float,
        mode: str,
        *,
        canvas_distance: float | None = None,
    ) -> float:
        """Estimate travel duration in minutes with road detour or flight buffer."""
        spec = TRANSIT_MODE_SPECS.get(mode, TRANSIT_MODE_SPECS["walk"])
        detour, speed_kmh, buffer_min, _ = spec

        if mode == "flight":
            flight_min = (max(distance_km, 50.0) / 850.0) * 60.0 + 90.0
            return round(flight_min, 1)

        if distance_km <= 0.05 and canvas_distance is not None:
            return round(max(2.0, canvas_distance * 28.0), 1)

        effective_km = max(0.1, distance_km) * detour
        travel_min = (effective_km / max(1.0, speed_kmh)) * 60.0 + buffer_min
        return round(max(2.0, travel_min), 1)

    def _compose_intermodal_flight_legs(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        *,
        world_places: Sequence[PlaceNode] | None = None,
        weather: WeatherInfo | Mapping[str, Any] | None = None,
        local_hour: int | float | None = None,
        persona_tags: Sequence[str] | None = None,
        budget_tier: str | None = None,
    ) -> list[RouteLeg] | None:
        """Compose ``Origin -> Airport A -> Airport B -> Destination`` for long-haul flights."""
        orig_ap = find_nearest_airport(
            origin.lat,
            origin.lng,
            world_places=world_places,
            assets_dir=self.assets_dir,
        )
        dest_ap = find_nearest_airport(
            destination.lat,
            destination.lng,
            world_places=world_places,
            assets_dir=self.assets_dir,
        )
        if orig_ap is None or dest_ap is None:
            return None
        if orig_ap.get("iata") and dest_ap.get("iata") and orig_ap["iata"] == dest_ap["iata"]:
            return None

        ap_dist = haversine_km(orig_ap["lat"], orig_ap["lng"], dest_ap["lat"], dest_ap["lng"])
        if ap_dist < 120.0:
            return None

        legs: list[RouteLeg] = []
        o_ap_km = haversine_km(origin.lat, origin.lng, orig_ap["lat"], orig_ap["lng"])
        if o_ap_km >= 0.8:
            t_mode = self.infer_mode(
                o_ap_km,
                world_mode="real",
                weather=weather,
                local_hour=local_hour,
                persona_tags=persona_tags,
                budget_tier=budget_tier,
            )
            if t_mode == "flight":
                t_mode = "rail" if o_ap_km >= 40.0 else "car"
            t_detour, _, _, t_label = TRANSIT_MODE_SPECS.get(t_mode, TRANSIT_MODE_SPECS["car"])
            t_pts = great_circle_points(origin.lat, origin.lng, orig_ap["lat"], orig_ap["lng"], steps=12)
            legs.append(
                RouteLeg(
                    mode=t_mode,
                    label=f"{t_label}接驳至{orig_ap['name_zh']}",
                    from_name=origin.name,
                    to_name=orig_ap["name_zh"],
                    distance_km=round(o_ap_km * t_detour, 2),
                    duration_min=self.estimate_duration_min(o_ap_km, t_mode),
                    waypoints=[[p[0], p[1]] for p in t_pts],
                    phase_kind=_phase_kind_for_mode(t_mode),
                    to_iata=str(orig_ap.get("iata") or ""),
                )
            )

        flight_pts = great_circle_points(orig_ap["lat"], orig_ap["lng"], dest_ap["lat"], dest_ap["lng"], steps=40)
        o_code = str(orig_ap.get("iata") or "")
        d_code = str(dest_ap.get("iata") or "")
        fl_label = f"直飞航班 {o_code} → {d_code}" if (o_code and d_code) else "直飞航班"
        legs.append(
            RouteLeg(
                mode="flight",
                label=fl_label,
                from_name=orig_ap["name_zh"],
                to_name=dest_ap["name_zh"],
                distance_km=round(ap_dist, 2),
                duration_min=self.estimate_duration_min(ap_dist, "flight"),
                waypoints=[[p[0], p[1]] for p in flight_pts],
                phase_kind="flight",
                from_iata=o_code,
                to_iata=d_code,
            )
        )

        d_ap_km = haversine_km(dest_ap["lat"], dest_ap["lng"], destination.lat, destination.lng)
        if d_ap_km >= 0.8:
            t_mode2 = self.infer_mode(
                d_ap_km,
                world_mode="real",
                weather=weather,
                local_hour=local_hour,
                persona_tags=persona_tags,
                budget_tier=budget_tier,
            )
            if t_mode2 == "flight":
                t_mode2 = "rail" if d_ap_km >= 40.0 else "car"
            t_detour2, _, _, t_label2 = TRANSIT_MODE_SPECS.get(t_mode2, TRANSIT_MODE_SPECS["car"])
            t_pts2 = great_circle_points(dest_ap["lat"], dest_ap["lng"], destination.lat, destination.lng, steps=12)
            legs.append(
                RouteLeg(
                    mode=t_mode2,
                    label=f"由{dest_ap['name_zh']}{t_label2}前往{destination.name}",
                    from_name=dest_ap["name_zh"],
                    to_name=destination.name,
                    distance_km=round(d_ap_km * t_detour2, 2),
                    duration_min=self.estimate_duration_min(d_ap_km, t_mode2),
                    waypoints=[[p[0], p[1]] for p in t_pts2],
                    phase_kind=_phase_kind_for_mode(t_mode2),
                    from_iata=d_code,
                )
            )
        return legs

    def plan_route(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        *,
        edge: TransitEdge | None = None,
        requested_mode: str | None = None,
        world_mode: str = "real",
        realism_level: int = 1,
        weather: WeatherInfo | None = None,
        timezone_diff_hours: float = 0.0,
        world_places: Sequence[PlaceNode] | None = None,
        local_hour: int | float | None = None,
        persona_tags: Sequence[str] | None = None,
        budget_tier: str | None = None,
    ) -> RoutePlan:
        """Compute a complete deterministic (and intermodal for long-haul) RoutePlan."""
        level = max(1, min(3, int(realism_level)))
        raw_km = haversine_km(origin.lat, origin.lng, destination.lat, destination.lng)
        canvas_dist = math.hypot(
            destination.canvas_x - origin.canvas_x,
            destination.canvas_y - origin.canvas_y,
        )

        if requested_mode and requested_mode.lower() in TRANSIT_MODE_SPECS:
            mode = requested_mode.lower()
        elif edge and edge.mode in TRANSIT_MODE_SPECS:
            mode = edge.mode
        else:
            mode = self.infer_mode(
                raw_km,
                world_mode=world_mode,
                weather=weather,
                local_hour=local_hour,
                persona_tags=persona_tags,
                budget_tier=budget_tier,
            )

        detour, _, _, default_label = TRANSIT_MODE_SPECS[mode]
        distance_km = round(raw_km if mode == "flight" else raw_km * detour, 2)
        legs: list[RouteLeg] = []

        # Long-haul real-world flights (>= 450 km): compose Origin -> Airport A -> Airport B -> Destination
        composed_intermodal = False
        if world_mode == "real" and mode == "flight" and raw_km >= 450.0:
            intermodal_legs = self._compose_intermodal_flight_legs(
                origin,
                destination,
                world_places=world_places,
                weather=weather,
                local_hour=local_hour,
                persona_tags=persona_tags,
                budget_tier=budget_tier,
            )
            if intermodal_legs:
                legs = intermodal_legs
                composed_intermodal = True

        if composed_intermodal:
            waypoints = _flatten_leg_waypoints(legs)
            distance_km = round(sum(lg.distance_km for lg in legs), 2)
            duration_min = round(sum(lg.duration_min for lg in legs), 1)
            flight_leg = next((lg for lg in legs if lg.mode == "flight"), legs[0])
            mode_label = flight_leg.label or default_label
            edge_id = edge.edge_id if edge is not None else f"edge:{origin.place_id}->{destination.place_id}:{mode}"
        else:
            if edge is not None and edge.duration_min > 0 and (not requested_mode or requested_mode == edge.mode):
                duration_min = float(edge.duration_min)
                mode_label = edge.label or default_label
                edge_id = edge.edge_id
            else:
                duration_min = self.estimate_duration_min(raw_km, mode, canvas_distance=canvas_dist)
                mode_label = default_label
                edge_id = f"edge:{origin.place_id}->{destination.place_id}:{mode}"

            if edge is not None and edge.waypoints:
                if edge.from_place_id == origin.place_id:
                    waypoints = [list(pt) for pt in edge.waypoints]
                else:
                    waypoints = [list(pt) for pt in reversed(edge.waypoints)]
            else:
                steps = 40 if mode == "flight" else (24 if raw_km > 20 else 12)
                pts = great_circle_points(origin.lat, origin.lng, destination.lat, destination.lng, steps=steps)
                waypoints = [[p[0], p[1]] for p in pts]

            legs = [
                RouteLeg(
                    mode=mode,
                    label=mode_label,
                    from_name=origin.name,
                    to_name=destination.name,
                    distance_km=distance_km,
                    duration_min=duration_min,
                    waypoints=[list(p) for p in waypoints],
                    phase_kind=_phase_kind_for_mode(mode),
                )
            ]

        cum_ratios = compute_cumulative_ratios(waypoints)

        # Commute Realism Level policies
        chat_locked = False
        indoor_suggestion = ""
        realism_note = ""
        flight_window: dict[str, Any] | None = None
        jetlag_note = ""
        effective_duration_min = duration_min

        if level == 1:
            effective_duration_min = min(duration_min, 6.0 if mode != "flight" else 12.0)
            realism_note = f"意境轻享档 · 预计 {int(round(duration_min))} 分钟路程，途中随时可自由聊天。"
        elif level == 2:
            realism_note = f"标准生活档 · 真实耗时约 {self.format_duration_zh(duration_min)}。"
            if weather and weather.code in BAD_WEATHER_CODES and destination.indoor_or_outdoor == "outdoor":
                indoor_suggestion = f"当前{weather.condition}较明显，建议稍作停留或转入室内避雨雪。"
        else:
            realism_note = f"硬核拟真档 · 按真实交通窗口推进（约 {self.format_duration_zh(duration_min)}）。"
            if mode == "flight":
                boarding = 45
                landing = 45
                cruise = max(30, int(round(duration_min)) - boarding - landing)
                flight_window = {
                    "boarding_min": boarding,
                    "cruise_min": cruise,
                    "landing_min": landing,
                    "total_min": int(round(duration_min)),
                    "status_hint": "巡航段弱网模拟（仍支持留言，落地自动报平安）",
                }
            if abs(timezone_diff_hours) >= 4:
                jetlag_note = (
                    f"跨时区行程（时差 {abs(timezone_diff_hours):.0f} 小时），"
                    "抵达后精力略有起伏，建议先在住所休整。"
                )
            if weather and weather.code in BAD_WEATHER_CODES and destination.indoor_or_outdoor == "outdoor":
                indoor_suggestion = f"实时气象为{weather.condition}，已标记恶劣天气室内替代建议。"

        return RoutePlan(
            edge_id=edge_id,
            from_place_id=origin.place_id,
            to_place_id=destination.place_id,
            to_place_name=destination.name,
            from_place_name=origin.name,
            from_city=origin.city,
            to_city=destination.city,
            mode=mode,
            mode_label=mode_label,
            distance_km=distance_km,
            duration_min=duration_min,
            effective_duration_min=effective_duration_min,
            realism_level=level,
            chat_locked=chat_locked,
            waypoints=waypoints,
            legs=legs,
            cumulative_ratios=cum_ratios,
            indoor_suggestion=indoor_suggestion,
            realism_note=realism_note,
            flight_window=flight_window,
            jetlag_note=jetlag_note,
            source="intermodal_airport" if composed_intermodal else "deterministic",
        )

    @staticmethod
    def format_duration_zh(minutes: float) -> str:
        total = max(1, int(round(minutes)))
        hours, mins = divmod(total, 60)
        if hours <= 0:
            return f"{mins} 分钟"
        if mins == 0:
            return f"{hours} 小时"
        return f"{hours} 小时 {mins} 分"

    @staticmethod
    def build_three_day_schedule(
        places: list[PlaceNode],
        current_place_id: str,
        role_name: str = "你的伙伴",
    ) -> list[dict[str, Any]]:
        """Generate a deterministic 3-day tour schedule (Level 3 realism helper)."""
        if not places:
            return []
        by_id = {p.place_id: p for p in places}
        current = by_id.get(current_place_id, places[0])
        others = [p for p in places if p.place_id != current.place_id]
        city_peers = [p for p in others if p.city == current.city] or others
        remote_peers = [p for p in others if p.city != current.city]

        schedule: list[dict[str, Any]] = [
            {
                "day_offset": -1,
                "day_label": "昨日",
                "time_label": "19:30",
                "place_id": current.place_id,
                "place_name": current.name,
                "activity": f"{role_name}在{current.name}整理行程与休息",
            },
            {
                "day_offset": 0,
                "day_label": "今日",
                "time_label": "14:30",
                "place_id": current.place_id,
                "place_name": current.name,
                "activity": f"当前停留于{current.name}",
            },
        ]
        if city_peers:
            nxt = city_peers[0]
            schedule.append(
                {
                    "day_offset": 0,
                    "day_label": "今日傍晚",
                    "time_label": "18:00",
                    "place_id": nxt.place_id,
                    "place_name": nxt.name,
                    "activity": f"计划前往{nxt.name}小坐或散步",
                }
            )
        tomorrow_target = remote_peers[0] if remote_peers else (city_peers[-1] if city_peers else current)
        schedule.append(
            {
                "day_offset": 1,
                "day_label": "明日计划",
                "time_label": "10:00",
                "place_id": tomorrow_target.place_id,
                "place_name": tomorrow_target.name,
                "activity": f"预约前往{tomorrow_target.name}（可随时出发）",
            }
        )
        return schedule

    def _sanitize_route_record(
        self,
        rec: Mapping[str, Any],
        mode: str,
        *,
        cache_key: str = "",
        persist_if_healed: bool = False,
    ) -> dict[str, Any]:
        """Guard against BRouter fixed 45 km/h transit durations on read/write and self-heal cache."""
        out = {
            "waypoints": [list(pt) for pt in (rec.get("waypoints") or [])],
            "distance_km": round(float(rec.get("distance_km") or 0.0), 2),
            "duration_min": round(float(rec.get("duration_min") or 0.0), 1),
            "source": str(rec.get("source") or "cached_online"),
        }
        m = str(mode or rec.get("mode") or "").strip().lower()
        if not m and ":" in cache_key:
            m = cache_key.rsplit(":", 1)[-1].strip().lower()
        if (
            out["source"].strip().lower() == "brouter"
            and m in _BROUTER_TRANSIT_RECOMPUTE_MODES
            and out["distance_km"] > 0.0
        ):
            expected_min = estimate_routed_duration_min(out["distance_km"], m)
            if abs(out["duration_min"] - expected_min) > 0.5:
                out["duration_min"] = expected_min
                if persist_if_healed and cache_key and len(out["waypoints"]) >= 2:
                    self._put_cached_route(
                        cache_key,
                        mode=m,
                        waypoints=out["waypoints"],
                        distance_km=out["distance_km"],
                        duration_min=out["duration_min"],
                        source=out["source"],
                    )
        return out

    def _get_cached_route(self, cache_key: str, *, mode: str = "") -> dict[str, Any] | None:
        mem = self._route_cache.get(cache_key)
        if mem:
            healed = self._sanitize_route_record(mem, mode, cache_key=cache_key, persist_if_healed=True)
            self._route_cache[cache_key] = healed
            return healed
        if self.storage is not None and callable(getattr(self.storage, "get_cached_route", None)):
            try:
                db_hit = self.storage.get_cached_route(cache_key)
                if db_hit:
                    healed = self._sanitize_route_record(db_hit, mode, cache_key=cache_key, persist_if_healed=True)
                    self._route_cache[cache_key] = healed
                    return healed
            except Exception as exc:
                logger.debug("SQLite route_cache lookup skipped: %s", exc)
        if callable(self._offline_route_provider):
            try:
                pack_hit = self._offline_route_provider(cache_key)
                if pack_hit and pack_hit.get("waypoints"):
                    healed = self._sanitize_route_record(pack_hit, mode, cache_key=cache_key, persist_if_healed=False)
                    self._route_cache[cache_key] = healed
                    return healed
            except Exception as exc:
                logger.debug("Offline pack cached_routes lookup skipped: %s", exc)
        return None

    def heal_brouter_dirty_caches(self, storage: Any | None = None) -> dict[str, int]:
        """Self-heal persisted ``route_cache`` and ``transit_edges`` rows polluted by BRouter 45 km/h durations."""
        st = storage or self.storage
        if st is None:
            return {"route_cache_healed": 0, "edges_healed": 0}
        rc_healed = 0
        edges_healed = 0
        brouter_keys: set[str] = set()

        # 1. Heal route_cache rows in tiles.sqlite3
        list_rc = getattr(st, "list_cached_routes", None)
        put_rc = getattr(st, "put_cached_route", None)
        if callable(list_rc):
            try:
                rows = list_rc(limit=1000)
            except Exception:
                rows = []
            for row in rows:
                src = str(row.get("source") or "").strip().lower()
                if src != "brouter":
                    continue
                ckey = str(row.get("cache_key") or "").strip()
                m = str(row.get("mode") or "").strip().lower()
                if not m and ":" in ckey:
                    m = ckey.rsplit(":", 1)[-1].strip().lower()
                if ckey:
                    brouter_keys.add(ckey)
                dist_km = float(row.get("distance_km") or 0.0)
                dur_min = float(row.get("duration_min") or 0.0)
                if m in _BROUTER_TRANSIT_RECOMPUTE_MODES and dist_km > 0.0:
                    expected = estimate_routed_duration_min(dist_km, m)
                    if abs(dur_min - expected) > 0.5:
                        wps = row.get("waypoints") or []
                        if callable(put_rc) and len(wps) >= 2:
                            put_rc(
                                cache_key=ckey,
                                mode=m,
                                waypoints=wps,
                                distance_km=dist_km,
                                duration_min=expected,
                                source="brouter",
                                ttl_seconds=ROUTE_CACHE_TTL_SECONDS,
                            )
                        self._route_cache.pop(ckey, None)
                        rc_healed += 1

        # 2. Heal transit_edges rows in world.sqlite3
        list_worlds = getattr(st, "list_worlds", None)
        list_places = getattr(st, "list_places", None)
        list_edges = getattr(st, "list_edges", None)
        upsert_edge = getattr(st, "upsert_edge", None)
        if callable(list_worlds) and callable(list_places) and callable(list_edges) and callable(upsert_edge):
            try:
                worlds = list_worlds()
            except Exception:
                worlds = []
            for w in worlds:
                try:
                    place_map = {p.place_id: p for p in list_places(w.world_id)}
                    edges = list_edges(w.world_id)
                except Exception:
                    continue
                for edge in edges:
                    m = str(edge.mode or "").strip().lower()
                    if m not in _BROUTER_TRANSIT_RECOMPUTE_MODES:
                        continue
                    dist_km = float(edge.distance_km or 0.0)
                    dur_min = float(edge.duration_min or 0.0)
                    if dist_km <= 0.0 or dur_min <= 0.0:
                        continue
                    a = place_map.get(edge.from_place_id)
                    b = place_map.get(edge.to_place_id)
                    from_brouter_cache = False
                    if a is not None and b is not None:
                        fwd_key = self.make_cache_key(a.lat, a.lng, b.lat, b.lng, m)
                        rev_key = self.make_cache_key(b.lat, b.lng, a.lat, a.lng, m)
                        from_brouter_cache = (fwd_key in brouter_keys) or (rev_key in brouter_keys)
                    if from_brouter_cache or is_brouter_fake_45kmh_duration(dist_km, dur_min, m):
                        expected = estimate_routed_duration_min(dist_km, m)
                        if abs(dur_min - expected) > 0.5:
                            healed_edge = TransitEdge(
                                edge_id=edge.edge_id,
                                world_id=edge.world_id,
                                from_place_id=edge.from_place_id,
                                to_place_id=edge.to_place_id,
                                mode=edge.mode,
                                label=edge.label,
                                duration_min=expected,
                                distance_km=edge.distance_km,
                                waypoints=list(edge.waypoints or []),
                                bidirectional=edge.bidirectional,
                            )
                            upsert_edge(healed_edge)
                            edges_healed += 1

        return {"route_cache_healed": rc_healed, "edges_healed": edges_healed}

    def _put_cached_route(
        self,
        cache_key: str,
        *,
        mode: str,
        waypoints: list[list[float]],
        distance_km: float,
        duration_min: float,
        source: str,
    ) -> None:
        rec = {
            "waypoints": [list(pt) for pt in waypoints],
            "distance_km": round(float(distance_km or 0.0), 2),
            "duration_min": round(float(duration_min or 0.0), 1),
            "source": source,
        }
        self._route_cache[cache_key] = rec
        if self.storage is not None and callable(getattr(self.storage, "put_cached_route", None)):
            try:
                self.storage.put_cached_route(
                    cache_key=cache_key,
                    mode=mode,
                    waypoints=rec["waypoints"],
                    distance_km=rec["distance_km"],
                    duration_min=rec["duration_min"],
                    source=source,
                    ttl_seconds=ROUTE_CACHE_TTL_SECONDS,
                )
            except Exception as exc:
                logger.debug("SQLite route_cache write skipped: %s", exc)

    @staticmethod
    def make_cache_key(o_lat: float, o_lng: float, d_lat: float, d_lng: float, mode: str) -> str:
        return f"{o_lat:.4f},{o_lng:.4f}->{d_lat:.4f},{d_lng:.4f}:{mode}"

    async def _fetch_ground_segment_online(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
        *,
        city: str = "",
    ) -> dict[str, Any] | None:
        """Fetch & SQLite-cache a real ground/transit segment (FOSSGIS OSM / OSRM / AMap + offline pack cache)."""
        if mode in ("flight", "custom", "ferry"):
            return None

        # Always check memory / SQLite / offline regional pack cached_routes BEFORE online gate!
        cache_key = self.make_cache_key(o_lat, o_lng, d_lat, d_lng, mode)
        cached = self._get_cached_route(cache_key, mode=mode)
        if cached and cached.get("waypoints"):
            return {
                "waypoints": [list(pt) for pt in cached["waypoints"]],
                "distance_km": float(cached.get("distance_km") or 0.0),
                "duration_min": float(cached.get("duration_min") or 0.0),
                "source": str(cached.get("source") or "cached_online"),
            }

        in_china = is_in_china_mainland(o_lat, o_lng) and is_in_china_mainland(d_lat, d_lng)
        can_use_amap_proxy = in_china and not self.amap_key and self.is_amap_proxy_available()
        if not self.enable_online_routing and not can_use_amap_proxy:
            return None

        try:
            res: dict[str, Any] | None = None
            if in_china and self.amap_key and self.enable_online_routing:
                res = await self._fetch_amap_route(o_lat, o_lng, d_lat, d_lng, mode, city=city)
            elif can_use_amap_proxy:
                res = await self._fetch_amap_proxy_route_coords(o_lat, o_lng, d_lat, d_lng, mode, city=city)
            elif self.enable_online_routing:
                res = await self._fetch_non_china_route(o_lat, o_lng, d_lat, d_lng, mode)
            if res and res.get("waypoints") and len(res["waypoints"]) >= 2:
                self._put_cached_route(
                    cache_key,
                    mode=mode,
                    waypoints=res["waypoints"],
                    distance_km=float(res.get("distance_km") or 0.0),
                    duration_min=float(res.get("duration_min") or 0.0),
                    source=str(res.get("source") or "online"),
                )
                return res
        except Exception as exc:
            logger.debug("Online route segment fetch skipped (%s): %s", mode, exc)
        return None

    def _compose_hub_corridor_legs(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        mode: str,
        *,
        world_places: Sequence[PlaceNode] | None = None,
    ) -> list[RouteLeg] | None:
        """Offline intercity fallback: snap to CC0 major rail/airport hubs with smooth corridor waypoints."""
        raw_km = haversine_km(origin.lat, origin.lng, destination.lat, destination.lng)
        if raw_km < 35.0:
            return None

        prefer_air = mode == "flight" or raw_km >= 1600.0
        if prefer_air:
            orig_hub = find_nearest_airport(origin.lat, origin.lng, world_places=world_places, assets_dir=self.assets_dir)
            dest_hub = find_nearest_airport(destination.lat, destination.lng, world_places=world_places, assets_dir=self.assets_dir)
            hub_kind = "flight"
        else:
            orig_hub = find_nearest_rail_hub(origin.lat, origin.lng, world_places=world_places, assets_dir=self.assets_dir)
            dest_hub = find_nearest_rail_hub(destination.lat, destination.lng, world_places=world_places, assets_dir=self.assets_dir)
            hub_kind = "rail"
            if orig_hub is None or dest_hub is None:
                orig_hub = find_nearest_airport(origin.lat, origin.lng, world_places=world_places, max_global_km=240.0, assets_dir=self.assets_dir)
                dest_hub = find_nearest_airport(destination.lat, destination.lng, world_places=world_places, max_global_km=240.0, assets_dir=self.assets_dir)
                hub_kind = "flight" if raw_km >= 350.0 else "rail"

        if orig_hub is None or dest_hub is None:
            return None
        o_code = str(orig_hub.get("code") or orig_hub.get("iata") or "")
        d_code = str(dest_hub.get("code") or dest_hub.get("iata") or "")
        if o_code and d_code and o_code == d_code:
            return None

        trunk_km = haversine_km(orig_hub["lat"], orig_hub["lng"], dest_hub["lat"], dest_hub["lng"])
        if trunk_km < 25.0:
            return None
        o_acc_km = haversine_km(origin.lat, origin.lng, orig_hub["lat"], orig_hub["lng"])
        d_egr_km = haversine_km(dest_hub["lat"], dest_hub["lng"], destination.lat, destination.lng)
        if (o_acc_km + trunk_km + d_egr_km) > (raw_km * 1.65 + 45.0):
            return None

        # Optional intermediate trunk relay hub for long rail/highway corridors (>= 360 km)
        corridor_nodes: list[dict[str, Any]] = [orig_hub]
        if hub_kind != "flight" and trunk_km >= 360.0:
            best_mid: tuple[float, dict[str, Any]] | None = None
            for cand in load_major_rail_hubs(assets_dir=self.assets_dir):
                c_code = str(cand.get("code") or "")
                if c_code in (o_code, d_code):
                    continue
                d1 = haversine_km(orig_hub["lat"], orig_hub["lng"], float(cand["lat"]), float(cand["lng"]))
                d2 = haversine_km(float(cand["lat"]), float(cand["lng"]), dest_hub["lat"], dest_hub["lng"])
                if d1 < 90.0 or d2 < 90.0:
                    continue
                detour_ratio = (d1 + d2) / max(1.0, trunk_km)
                if detour_ratio <= 1.12 and (best_mid is None or detour_ratio < best_mid[0]):
                    best_mid = (detour_ratio, cand)
            if best_mid is not None:
                corridor_nodes.append(best_mid[1])
        corridor_nodes.append(dest_hub)

        legs: list[RouteLeg] = []
        if o_acc_km >= 0.8:
            acc_mode = "walk" if o_acc_km < 1.5 else ("car" if o_acc_km < 25.0 else "rail")
            acc_detour, _, _, acc_label = TRANSIT_MODE_SPECS.get(acc_mode, TRANSIT_MODE_SPECS["car"])
            acc_pts = great_circle_points(origin.lat, origin.lng, orig_hub["lat"], orig_hub["lng"], steps=8)
            legs.append(
                RouteLeg(
                    mode=acc_mode,
                    label=f"{acc_label}接驳至{orig_hub['name_zh']}",
                    from_name=origin.name,
                    to_name=str(orig_hub["name_zh"]),
                    distance_km=round(o_acc_km * acc_detour, 2),
                    duration_min=self.estimate_duration_min(o_acc_km, acc_mode),
                    waypoints=[[p[0], p[1]] for p in acc_pts],
                    phase_kind=_phase_kind_for_mode(acc_mode),
                    to_iata=o_code,
                    source="hub_corridor",
                )
            )

        control_pts = [[float(n["lat"]), float(n["lng"])] for n in corridor_nodes]
        smooth_trunk_pts = smooth_corridor_waypoints(control_pts, steps_per_seg=10)
        trunk_leg_dist = sum(
            haversine_km(control_pts[i][0], control_pts[i][1], control_pts[i + 1][0], control_pts[i + 1][1])
            for i in range(len(control_pts) - 1)
        )
        trunk_mode = "flight" if hub_kind == "flight" else ("car" if mode in ("car", "taxi", "bus") else "rail")
        if trunk_mode == "rail":
            is_hsr = orig_hub.get("kind") == "hsr" and dest_hub.get("kind") == "hsr"
            cruise_kmh = 220.0 if is_hsr else 140.0
            trunk_eff_km = round(trunk_leg_dist * 1.15, 2)
            trunk_dur = round((trunk_eff_km / cruise_kmh) * 60.0 + 14.0, 1)
            trunk_label = f"{'高铁走廊' if is_hsr else '城际铁路走廊'} {orig_hub['name_zh']} → {dest_hub['name_zh']}"
        elif trunk_mode == "car":
            trunk_eff_km = round(trunk_leg_dist * 1.22, 2)
            trunk_dur = round((trunk_eff_km / 85.0) * 60.0 + 10.0, 1)
            trunk_label = f"城际干线走廊 {orig_hub['name_zh']} → {dest_hub['name_zh']}"
        else:
            trunk_eff_km = round(trunk_leg_dist, 2)
            trunk_dur = self.estimate_duration_min(trunk_leg_dist, "flight")
            trunk_label = f"航空走廊 {o_code} → {d_code}" if (o_code and d_code) else "城际航空走廊"

        legs.append(
            RouteLeg(
                mode=trunk_mode,
                label=trunk_label,
                from_name=str(orig_hub["name_zh"]),
                to_name=str(dest_hub["name_zh"]),
                distance_km=trunk_eff_km,
                duration_min=trunk_dur,
                waypoints=smooth_trunk_pts,
                phase_kind=_phase_kind_for_mode(trunk_mode),
                from_iata=o_code,
                to_iata=d_code,
                source="hub_corridor",
            )
        )

        if d_egr_km >= 0.8:
            egr_mode = "walk" if d_egr_km < 1.5 else ("car" if d_egr_km < 25.0 else "rail")
            egr_detour, _, _, egr_label = TRANSIT_MODE_SPECS.get(egr_mode, TRANSIT_MODE_SPECS["car"])
            egr_pts = great_circle_points(dest_hub["lat"], dest_hub["lng"], destination.lat, destination.lng, steps=8)
            legs.append(
                RouteLeg(
                    mode=egr_mode,
                    label=f"由{dest_hub['name_zh']}{egr_label}前往{destination.name}",
                    from_name=str(dest_hub["name_zh"]),
                    to_name=destination.name,
                    distance_km=round(d_egr_km * egr_detour, 2),
                    duration_min=self.estimate_duration_min(d_egr_km, egr_mode),
                    waypoints=[[p[0], p[1]] for p in egr_pts],
                    phase_kind=_phase_kind_for_mode(egr_mode),
                    from_iata=d_code,
                    source="hub_corridor",
                )
            )
        return legs

    def apply_hub_corridor_fallback(
        self,
        plan: RoutePlan,
        origin: PlaceNode,
        destination: PlaceNode,
        *,
        world_places: Sequence[PlaceNode] | None = None,
    ) -> RoutePlan:
        """Upgrade a raw deterministic intercity straight line into a multi-leg ``hub_corridor`` route."""
        corridor_legs = self._compose_hub_corridor_legs(
            origin,
            destination,
            plan.mode,
            world_places=world_places,
        )
        if not corridor_legs:
            return plan
        plan.legs = corridor_legs
        plan.waypoints = _flatten_leg_waypoints(corridor_legs)
        plan.cumulative_ratios = compute_cumulative_ratios(plan.waypoints)
        plan.distance_km = round(sum(lg.distance_km for lg in corridor_legs), 2)
        plan.duration_min = round(sum(lg.duration_min for lg in corridor_legs), 1)
        if plan.realism_level == 1:
            plan.effective_duration_min = min(plan.duration_min, 12.0 if plan.mode == "flight" else 6.0)
        else:
            plan.effective_duration_min = plan.duration_min
        trunk = next((lg for lg in corridor_legs if lg.mode in ("rail", "flight")), corridor_legs[0])
        plan.mode_label = trunk.label or plan.mode_label
        plan.source = "hub_corridor"
        return plan

    async def enhance_route_async(
        self,
        plan: RoutePlan,
        origin: PlaceNode,
        destination: PlaceNode,
        *,
        world_places: Sequence[PlaceNode] | None = None,
    ) -> RoutePlan:
        """Enhance single-mode or multi-leg ground segments via FOSSGIS OSM / OSRM / AMap + SQLite/offline cache,
        falling back to CC0 ``hub_corridor`` multi-leg routing for offline intercity trips."""
        if plan.mode == "custom":
            return plan

        # Multi-leg intermodal plan (e.g., Origin -> Airport A -> Airport B -> Destination):
        # enhance ground transfer legs while preserving great-circle flight leg!
        if len(plan.legs) > 1:
            enhanced_any = False
            for leg in plan.legs:
                if leg.mode in ("flight", "custom", "ferry") or len(leg.waypoints) < 2:
                    continue
                s_pt, e_pt = leg.waypoints[0], leg.waypoints[-1]
                seg = await self._fetch_ground_segment_online(
                    float(s_pt[0]),
                    float(s_pt[1]),
                    float(e_pt[0]),
                    float(e_pt[1]),
                    leg.mode,
                    city=origin.city or destination.city or "",
                )
                if seg and seg.get("waypoints"):
                    leg.waypoints = seg["waypoints"]
                    if seg["distance_km"] > 0:
                        leg.distance_km = round(float(seg["distance_km"]), 2)
                    if seg["duration_min"] > 0:
                        leg.duration_min = round(float(seg["duration_min"]), 1)
                    leg.source = str(seg.get("source") or "online")
                    enhanced_any = True
            if enhanced_any:
                plan.waypoints = _flatten_leg_waypoints(plan.legs)
                plan.cumulative_ratios = compute_cumulative_ratios(plan.waypoints)
                plan.distance_km = round(sum(lg.distance_km for lg in plan.legs), 2)
                plan.duration_min = round(sum(lg.duration_min for lg in plan.legs), 1)
                if plan.realism_level == 1:
                    plan.effective_duration_min = min(plan.duration_min, 12.0 if plan.mode == "flight" else 6.0)
                else:
                    plan.effective_duration_min = plan.duration_min
                plan.source = "intermodal_online"
            return plan

        if plan.mode == "flight":
            return plan

        seg = await self._fetch_ground_segment_online(
            origin.lat,
            origin.lng,
            destination.lat,
            destination.lng,
            plan.mode,
            city=origin.city or destination.city or "",
        )
        if seg and seg.get("waypoints"):
            plan.waypoints = seg["waypoints"]
            plan.cumulative_ratios = compute_cumulative_ratios(plan.waypoints)
            if seg["distance_km"] > 0:
                plan.distance_km = round(float(seg["distance_km"]), 2)
            if seg["duration_min"] > 0:
                plan.duration_min = round(float(seg["duration_min"]), 1)
                if plan.realism_level == 1:
                    plan.effective_duration_min = min(plan.duration_min, 6.0)
                else:
                    plan.effective_duration_min = plan.duration_min
            if plan.legs:
                plan.legs[0].waypoints = [list(p) for p in plan.waypoints]
                plan.legs[0].distance_km = plan.distance_km
                plan.legs[0].duration_min = plan.duration_min
                plan.legs[0].source = str(seg.get("source") or "online")
            plan.source = str(seg.get("source") or "online")
            return plan

        # v3.2.0: Offline intercity fallback -> snap to CC0 major rail/airport hubs instead of raw straight line!
        if plan.mode != "ferry" and (origin.lat != 0.0 or origin.lng != 0.0) and (destination.lat != 0.0 or destination.lng != 0.0):
            return self.apply_hub_corridor_fallback(plan, origin, destination, world_places=world_places)
        return plan

    async def _fetch_amap_proxy_route_coords(
        self,
        o_lat_wgs: float,
        o_lng_wgs: float,
        d_lat_wgs: float,
        d_lng_wgs: float,
        mode: str,
        *,
        city: str = "",
    ) -> dict[str, Any] | None:
        """Invoke private_companion's server-side AMap direction proxy (GCJ-02 <-> WGS-84)."""
        if self._amap_proxy is None:
            return None
        o_lat, o_lng = wgs84_to_gcj02(o_lat_wgs, o_lng_wgs)
        d_lat, d_lng = wgs84_to_gcj02(d_lat_wgs, d_lng_wgs)
        amap_mode = {
            "walk": "walking",
            "bike": "walking",
            "tram": "transit",
            "bus": "transit",
            "subway": "transit",
            "rail": "transit",
            "car": "driving",
            "taxi": "driving",
        }.get(mode, "walking")
        resp = await self._amap_proxy(
            "direction",
            {
                "origin_lng": round(o_lng, 6),
                "origin_lat": round(o_lat, 6),
                "dest_lng": round(d_lng, 6),
                "dest_lat": round(d_lat, 6),
                "mode": amap_mode,
                "city": city,
            },
        )
        if not isinstance(resp, dict) or not resp.get("ok") or not isinstance(resp.get("result"), dict):
            return None
        result = resp["result"]
        raw_poly = result.get("polyline_gcj02") or []
        pts: list[list[float]] = []
        for pair in raw_poly:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            g_lng, g_lat = float(pair[0]), float(pair[1])
            w_lat, w_lng = gcj02_to_wgs84(g_lat, g_lng)
            pts.append([round(w_lat, 6), round(w_lng, 6)])
        if len(pts) < 2:
            return None
        dist_m = float(result.get("distance_m") or 0.0)
        dur_s = float(result.get("duration_s") or 0.0)
        return {
            "waypoints": downsample_polyline(pts, max_points=96),
            "distance_km": round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0,
            "duration_min": round(dur_s / 60.0, 1) if dur_s > 0 else 0.0,
            "source": "amap_server_proxy",
        }

    async def _fetch_amap_proxy_route(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        mode: str,
    ) -> dict[str, Any] | None:
        return await self._fetch_amap_proxy_route_coords(
            origin.lat,
            origin.lng,
            destination.lat,
            destination.lng,
            mode,
            city=origin.city or destination.city or "",
        )

    async def _fetch_fossgis_osrm_route(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
    ) -> dict[str, Any] | None:
        """Query FOSSGIS OSM separated graphs (``routing.openstreetmap.de/routed-{foot,bike,car}``)."""
        if mode == "walk":
            fossgis_graph = "routed-foot"
        elif mode == "bike":
            fossgis_graph = "routed-bike"
        else:
            fossgis_graph = "routed-car"
        coord_str = f"{o_lng:.6f},{o_lat:.6f};{d_lng:.6f},{d_lat:.6f}"
        url = (
            f"https://routing.openstreetmap.de/{fossgis_graph}/route/v1/driving/"
            f"{coord_str}?overview=simplified&geometries=geojson"
        )
        try:
            status, raw_body, _ = await http_get_bytes(
                url,
                proxy_url=self.proxy_url,
                legacy_http_proxy=self.http_proxy,
                bypass_domains=self.proxy_bypass_domains,
                timeout_seconds=4.5,
                max_bytes=512 * 1024,
            )
            if status != 200:
                return None
            payload = json.loads(raw_body.decode("utf-8"))
            routes = payload.get("routes") or []
            if not routes:
                return None
            r0 = routes[0]
            coords = (r0.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                return None
            pts = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords]
            dist_m = float(r0.get("distance") or 0.0)
            dur_s = float(r0.get("duration") or 0.0)
            return {
                "waypoints": downsample_polyline(pts, max_points=96),
                "distance_km": round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0,
                "duration_min": round(dur_s / 60.0, 1) if dur_s > 0 else 0.0,
                "source": "osm_fossgis",
            }
        except Exception as exc:
            logger.debug("FOSSGIS OSRM failed (%s): %s", mode, exc)
            return None

    async def _fetch_valhalla_route(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
    ) -> dict[str, Any] | None:
        """Query FOSSGIS Valhalla (``valhalla1.openstreetmap.de/route``) with precision-6 polyline decoding."""
        costing = {
            "walk": "pedestrian",
            "bike": "bicycle",
            "bus": "multimodal",
            "tram": "multimodal",
            "subway": "multimodal",
            "rail": "multimodal",
            "car": "auto",
            "taxi": "auto",
        }.get(mode, "pedestrian")
        req_payload = {
            "locations": [
                {"lat": round(float(o_lat), 6), "lon": round(float(o_lng), 6)},
                {"lat": round(float(d_lat), 6), "lon": round(float(d_lng), 6)},
            ],
            "costing": costing,
            "units": "kilometers",
        }
        encoded_json = quote(json.dumps(req_payload, separators=(",", ":")), safe="")
        url = f"https://valhalla1.openstreetmap.de/route?json={encoded_json}"
        try:
            status, raw_body, _ = await http_get_bytes(
                url,
                proxy_url=self.proxy_url,
                legacy_http_proxy=self.http_proxy,
                bypass_domains=self.proxy_bypass_domains,
                timeout_seconds=5.0,
                max_bytes=512 * 1024,
            )
            if status != 200:
                return None
            payload = json.loads(raw_body.decode("utf-8"))
            trip = payload.get("trip") if isinstance(payload, Mapping) else None
            if not isinstance(trip, Mapping):
                return None
            legs = trip.get("legs") or []
            pts: list[list[float]] = []
            for leg in legs:
                if not isinstance(leg, Mapping):
                    continue
                shape = leg.get("shape")
                decoded = decode_encoded_polyline(str(shape or ""), precision=6)
                for pt in decoded:
                    if not pts or abs(pts[-1][0] - pt[0]) > 1e-6 or abs(pts[-1][1] - pt[1]) > 1e-6:
                        pts.append(pt)
            if len(pts) < 2:
                return None
            summary = trip.get("summary") if isinstance(trip.get("summary"), Mapping) else {}
            dist_km = float(summary.get("length") or 0.0)
            dur_s = float(summary.get("time") or 0.0)
            return {
                "waypoints": downsample_polyline(pts, max_points=96),
                "distance_km": round(dist_km, 2) if dist_km > 0 else 0.0,
                "duration_min": round(dur_s / 60.0, 1) if dur_s > 0 else 0.0,
                "source": "valhalla_fossgis",
            }
        except Exception as exc:
            logger.debug("FOSSGIS Valhalla failed (%s): %s", mode, exc)
            return None

    async def _fetch_brouter_route(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
    ) -> dict[str, Any] | None:
        """Query BRouter (``brouter.de/brouter``) GeoJSON fallback (``trekking``/``rail``/``car-fast``)."""
        if mode in ("rail", "subway", "tram"):
            profiles: tuple[str, ...] = ("rail", "trekking")
        elif mode in ("car", "taxi", "bus"):
            profiles = ("car-fast",)
        else:
            profiles = ("trekking",)
        lonlats = f"{o_lng:.6f},{o_lat:.6f}|{d_lng:.6f},{d_lat:.6f}"
        for profile in profiles:
            url = (
                f"https://brouter.de/brouter?lonlats={lonlats}"
                f"&profile={profile}&alternativeidx=0&format=geojson"
            )
            try:
                status, raw_body, _ = await http_get_bytes(
                    url,
                    proxy_url=self.proxy_url,
                    legacy_http_proxy=self.http_proxy,
                    bypass_domains=self.proxy_bypass_domains,
                    timeout_seconds=5.0,
                    max_bytes=512 * 1024,
                )
                if status != 200:
                    continue
                payload = json.loads(raw_body.decode("utf-8"))
                features = payload.get("features") if isinstance(payload, Mapping) else None
                if not isinstance(features, list) or not features:
                    continue
                feat = features[0] if isinstance(features[0], Mapping) else {}
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                pts = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords if len(c) >= 2]
                if len(pts) < 2:
                    continue
                props = feat.get("properties") if isinstance(feat.get("properties"), Mapping) else {}
                dist_m = float(props.get("track-length") or 0.0)
                dur_s = float(props.get("total-time") or 0.0)
                dist_km = round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0
                # BRouter rail/transit profiles only approximate geometry using a fixed 45 km/h speed!
                # Preserve real track geometry & distance_km, but recompute duration_min via TRANSIT_MODE_SPECS.
                if mode in _BROUTER_TRANSIT_RECOMPUTE_MODES and dist_km > 0.0:
                    dur_min = estimate_routed_duration_min(dist_km, mode)
                else:
                    dur_min = round(dur_s / 60.0, 1) if dur_s > 0 else 0.0
                return {
                    "waypoints": downsample_polyline(pts, max_points=96),
                    "distance_km": dist_km,
                    "duration_min": dur_min,
                    "source": "brouter",
                }
            except Exception as exc:
                logger.debug("BRouter profile %s failed (%s): %s", profile, mode, exc)
        return None

    async def _fetch_osrm_car_fallback(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
    ) -> dict[str, Any] | None:
        """Car-only fallback to ``router.project-osrm.org/route/v1/driving`` (NEVER ``/foot/`` or ``/bike/``)."""
        coord_str = f"{o_lng:.6f},{o_lat:.6f};{d_lng:.6f},{d_lat:.6f}"
        url = (
            f"https://router.project-osrm.org/route/v1/driving/{coord_str}"
            "?overview=simplified&geometries=geojson"
        )
        try:
            status, raw_body, _ = await http_get_bytes(
                url,
                proxy_url=self.proxy_url,
                legacy_http_proxy=self.http_proxy,
                bypass_domains=self.proxy_bypass_domains,
                timeout_seconds=4.5,
                max_bytes=512 * 1024,
            )
            if status != 200:
                return None
            payload = json.loads(raw_body.decode("utf-8"))
            routes = payload.get("routes") or []
            if not routes:
                return None
            r0 = routes[0]
            coords = (r0.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                return None
            pts = [[round(float(c[1]), 6), round(float(c[0]), 6)] for c in coords]
            dist_m = float(r0.get("distance") or 0.0)
            dur_s = float(r0.get("duration") or 0.0)
            return {
                "waypoints": downsample_polyline(pts, max_points=96),
                "distance_km": round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0,
                "duration_min": round(dur_s / 60.0, 1) if dur_s > 0 else 0.0,
                "source": "osrm",
            }
        except Exception as exc:
            logger.debug("OSRM driving fallback failed: %s", exc)
            return None

    async def _fetch_non_china_route(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
    ) -> dict[str, Any] | None:
        """v3.4.0 Non-China waterfall: FOSSGIS OSRM -> FOSSGIS Valhalla -> BRouter -> car-only OSRM."""
        # For intercity rail, prefer Valhalla multimodal / BRouter rail before car-graph OSRM
        if mode == "rail":
            order = (
                self._fetch_valhalla_route,
                self._fetch_brouter_route,
                self._fetch_fossgis_osrm_route,
            )
        else:
            order = (
                self._fetch_fossgis_osrm_route,
                self._fetch_valhalla_route,
                self._fetch_brouter_route,
            )
        for fetcher in order:
            res = await fetcher(o_lat, o_lng, d_lat, d_lng, mode)
            if res and res.get("waypoints") and len(res["waypoints"]) >= 2:
                return res
        # NEVER call router.project-osrm.org/foot/ or /bike/ (car-graph trap)!
        if mode in ("car", "taxi", "bus"):
            return await self._fetch_osrm_car_fallback(o_lat, o_lng, d_lat, d_lng)
        return None

    async def _fetch_osrm_route(
        self,
        o_lat: float,
        o_lng: float,
        d_lat: float,
        d_lng: float,
        mode: str,
    ) -> dict[str, Any] | None:
        """Backward-compatible alias delegating to the v3.4.0 non-China routing waterfall."""
        return await self._fetch_non_china_route(o_lat, o_lng, d_lat, d_lng, mode)

    async def prewarm_edges_async(
        self,
        places: Sequence[PlaceNode],
        edges: Sequence[TransitEdge],
        *,
        city: str = "",
        max_edges: int = 8,
        on_edge_updated: Callable[[TransitEdge], Any] | None = None,
    ) -> int:
        """Lazily pre-warm real street/rail waypoints for unpopulated ground edges in the active city."""
        if not self.enable_online_routing and not self.is_amap_proxy_available():
            return 0
        place_map = {p.place_id: p for p in places if p and p.place_id}
        city_clean = str(city or "").strip().lower()
        warmed = 0
        cap = max(1, min(24, int(max_edges)))

        for edge in edges:
            if warmed >= cap:
                break
            mode = str(edge.mode or "walk").strip().lower()
            if mode in ("flight", "custom", "ferry"):
                continue
            if edge.waypoints and len(edge.waypoints) >= 3:
                continue
            a = place_map.get(edge.from_place_id)
            b = place_map.get(edge.to_place_id)
            if a is None or b is None:
                continue
            if (a.lat == 0.0 and a.lng == 0.0) or (b.lat == 0.0 and b.lng == 0.0):
                continue
            if city_clean:
                a_city = str(a.city or "").strip().lower()
                b_city = str(b.city or "").strip().lower()
                if city_clean not in (a_city, b_city):
                    continue
            ckey = self.make_cache_key(a.lat, a.lng, b.lat, b.lng, mode)
            if ckey in self._prewarming_keys:
                continue
            self._prewarming_keys.add(ckey)
            try:
                seg = await self._fetch_ground_segment_online(
                    a.lat,
                    a.lng,
                    b.lat,
                    b.lng,
                    mode,
                    city=a.city or b.city or city,
                )
                if seg and seg.get("waypoints") and len(seg["waypoints"]) >= 2:
                    updated = TransitEdge(
                        edge_id=edge.edge_id,
                        world_id=edge.world_id,
                        from_place_id=edge.from_place_id,
                        to_place_id=edge.to_place_id,
                        mode=edge.mode,
                        label=edge.label,
                        duration_min=float(seg.get("duration_min") or edge.duration_min or 10.0),
                        distance_km=float(seg.get("distance_km") or edge.distance_km or 0.0),
                        waypoints=[list(pt) for pt in seg["waypoints"]],
                        bidirectional=edge.bidirectional,
                    )
                    if callable(on_edge_updated):
                        on_edge_updated(updated)
                    warmed += 1
            except Exception as exc:
                logger.debug("Edge pre-warm skipped (%s): %s", edge.edge_id, exc)
            finally:
                self._prewarming_keys.discard(ckey)
        return warmed

    async def _fetch_osrm_polyline(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        mode: str,
    ) -> list[list[float]] | None:
        res = await self._fetch_osrm_route(origin.lat, origin.lng, destination.lat, destination.lng, mode)
        return res["waypoints"] if res else None

    @staticmethod
    def _parse_amap_polyline_str(poly_str: str) -> list[list[float]]:
        pts: list[list[float]] = []
        for pair in str(poly_str or "").split(";"):
            if "," not in pair:
                continue
            lng_s, lat_s = pair.split(",", 1)
            try:
                w_lat, w_lng = gcj02_to_wgs84(float(lat_s), float(lng_s))
                pts.append([round(w_lat, 6), round(w_lng, 6)])
            except Exception:
                continue
        return pts

    async def _fetch_amap_route(
        self,
        o_lat_wgs: float,
        o_lng_wgs: float,
        d_lat_wgs: float,
        d_lng_wgs: float,
        mode: str,
        *,
        city: str = "",
    ) -> dict[str, Any] | None:
        """Query AMap v3 walking / driving / transit/integrated directly (domestic bypass)."""
        o_lat, o_lng = wgs84_to_gcj02(o_lat_wgs, o_lng_wgs)
        d_lat, d_lng = wgs84_to_gcj02(d_lat_wgs, d_lng_wgs)
        is_transit = mode in ("tram", "subway", "bus", "rail")
        if is_transit:
            city_param = f"&city={city}" if city else "&city=010"
            url = (
                "https://restapi.amap.com/v3/direction/transit/integrated"
                f"?origin={o_lng:.6f},{o_lat:.6f}&destination={d_lng:.6f},{d_lat:.6f}{city_param}&key={self.amap_key}"
            )
        else:
            endpoint = "walking" if mode in ("walk", "bike") else "driving"
            url = (
                f"https://restapi.amap.com/v3/direction/{endpoint}"
                f"?origin={o_lng:.6f},{o_lat:.6f}&destination={d_lng:.6f},{d_lat:.6f}&key={self.amap_key}"
            )
        status, raw_body, _ = await http_get_bytes(
            url,
            proxy_url=self.proxy_url,
            legacy_http_proxy=self.http_proxy,
            bypass_domains=self.proxy_bypass_domains,
            timeout_seconds=4.0,
            max_bytes=512 * 1024,
        )
        if status != 200:
            return None
        payload = json.loads(raw_body.decode("utf-8"))
        route = payload.get("route") or {}
        pts: list[list[float]] = []
        dist_m = 0.0
        dur_s = 0.0

        if is_transit:
            transits = route.get("transits") or []
            if not transits:
                return None
            t0 = transits[0]
            dist_m = float(t0.get("distance") or route.get("distance") or 0.0)
            dur_s = float(t0.get("duration") or 0.0)
            for seg in t0.get("segments") or []:
                walk_obj = seg.get("walking")
                if isinstance(walk_obj, Mapping):
                    for step in walk_obj.get("steps") or []:
                        pts.extend(self._parse_amap_polyline_str(str(step.get("polyline") or "")))
                bus_obj = seg.get("bus")
                if isinstance(bus_obj, Mapping):
                    for line in bus_obj.get("buslines") or []:
                        pts.extend(self._parse_amap_polyline_str(str(line.get("polyline") or "")))
        else:
            paths = route.get("paths") or []
            if not paths:
                return None
            p0 = paths[0]
            dist_m = float(p0.get("distance") or 0.0)
            dur_s = float(p0.get("duration") or 0.0)
            for step in p0.get("steps") or []:
                pts.extend(self._parse_amap_polyline_str(str(step.get("polyline") or "")))

        if len(pts) < 2:
            return None
        return {
            "waypoints": downsample_polyline(pts, max_points=96),
            "distance_km": round(dist_m / 1000.0, 2) if dist_m > 0 else 0.0,
            "duration_min": round(dur_s / 60.0, 1) if dur_s > 0 else 0.0,
            "source": "amap_transit" if is_transit else "amap",
        }

    async def _fetch_amap_polyline(
        self,
        origin: PlaceNode,
        destination: PlaceNode,
        mode: str,
    ) -> list[list[float]] | None:
        res = await self._fetch_amap_route(
            origin.lat,
            origin.lng,
            destination.lat,
            destination.lng,
            mode,
            city=origin.city or destination.city or "",
        )
        return res["waypoints"] if res else None
