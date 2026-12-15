"""Pure-math geodesy, China datum transforms (WGS-84 / GCJ-02 / BD-09),
great-circle interpolation, and polyline progress helpers.

Standard library only.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence

EARTH_RADIUS_KM = 6371.0088
_KRASOVSKY_A = 6378245.0
_KRASOVSKY_EE = 0.00669342162296594323
_X_PI = math.pi * 3000.0 / 180.0

# Mainland China + Hainan boundary polygons (lat, lng) with HK/Macau exclusions.
# Ensures overseas neighbors (Kyoto, Osaka, Seoul, Taipei, HK, Macau,
# Bangkok, Singapore, etc.) are NEVER shifted by GCJ-02 conversion.
_CHINA_MAINLAND_POLYGON: tuple[tuple[float, float], ...] = (
    (53.55, 121.50), (53.20, 125.00), (50.25, 127.50), (49.40, 129.60),
    (48.40, 134.80), (45.00, 133.50), (42.45, 130.65), (41.40, 128.20),
    (40.00, 124.40), (39.65, 123.50), (38.70, 121.20), (39.90, 121.60),
    (40.80, 121.10), (39.90, 119.60), (38.90, 117.80), (37.50, 118.90),
    (37.45, 122.70), (36.85, 122.55), (35.95, 120.50), (34.60, 119.50),
    (32.00, 121.95), (31.30, 122.05), (30.70, 122.40), (28.00, 121.60),
    (26.50, 120.20), (25.30, 119.80), (24.35, 118.40), (23.40, 117.30),
    (22.65, 115.20), (22.48, 114.60), (22.52, 114.22), (22.48, 113.90),
    (22.15, 113.52), (21.60, 112.60), (21.10, 110.60), (20.20, 109.90),
    (21.45, 109.20), (21.55, 108.05), (22.05, 106.70), (22.90, 105.00),
    (22.40, 103.50), (21.15, 101.40), (21.70, 99.60), (24.00, 97.80),
    (27.80, 98.20), (28.30, 96.60), (27.80, 92.20), (27.30, 88.80),
    (28.00, 85.80), (30.20, 81.20), (32.50, 78.80), (35.50, 76.20),
    (37.10, 74.90), (39.50, 73.60), (41.30, 78.20), (45.20, 80.10),
    (47.20, 82.80), (49.15, 87.30), (46.50, 90.80), (44.30, 95.30),
    (42.50, 101.00), (41.60, 106.00), (43.50, 111.80), (44.80, 116.00),
    (47.50, 119.50), (49.80, 116.80), (50.10, 119.30),
)
_HAINAN_POLYGON: tuple[tuple[float, float], ...] = (
    (20.15, 110.05), (20.05, 111.05), (19.00, 110.75), (18.10, 109.60),
    (18.40, 108.65), (19.45, 108.60), (19.95, 109.30),
)
_HK_EXCLUSION: tuple[tuple[float, float], ...] = (
    (22.51, 113.83), (22.51, 114.44), (22.15, 114.44), (22.15, 113.83),
)
_MACAU_EXCLUSION: tuple[tuple[float, float], ...] = (
    (22.22, 113.52), (22.22, 113.60), (22.10, 113.60), (22.10, 113.52),
)


def _point_in_polygon(lat: float, lng: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        yi, xi = polygon[i]
        yj, xj = polygon[j]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def is_in_china_mainland(lat: float, lng: float) -> bool:
    """Return True if (lat, lng) lies inside the Mainland China GCJ-02 polygon.

    Excludes Taiwan, Hong Kong, Macau, Japan, Korea, and Southeast Asia so
    overseas coordinates are never shifted.
    """
    if not (18.0 <= lat <= 53.6 and 73.5 <= lng <= 135.1):
        return False
    if _point_in_polygon(lat, lng, _HK_EXCLUSION) or _point_in_polygon(lat, lng, _MACAU_EXCLUSION):
        return False
    return _point_in_polygon(lat, lng, _CHINA_MAINLAND_POLYGON) or _point_in_polygon(lat, lng, _HAINAN_POLYGON)


def _transform_lat(x: float, y: float) -> float:
    ret = (
        -100.0
        + 2.0 * x
        + 3.0 * y
        + 0.2 * y * y
        + 0.1 * x * y
        + 0.2 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = (
        300.0
        + x
        + 2.0 * y
        + 0.1 * x * x
        + 0.1 * x * y
        + 0.1 * math.sqrt(abs(x))
    )
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def _gcj02_delta(lat: float, lng: float) -> tuple[float, float]:
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1.0 - _KRASOVSKY_EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_KRASOVSKY_A * (1.0 - _KRASOVSKY_EE)) / (magic * sqrt_magic) * math.pi)
    dlng = (dlng * 180.0) / (_KRASOVSKY_A / sqrt_magic * math.cos(radlat) * math.pi)
    return dlat, dlng


def wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """Convert WGS-84 coordinates to GCJ-02 (identity outside China mainland)."""
    if not is_in_china_mainland(lat, lng):
        return (float(lat), float(lng))
    dlat, dlng = _gcj02_delta(lat, lng)
    return (lat + dlat, lng + dlng)


def gcj02_to_wgs84(lat: float, lng: float) -> tuple[float, float]:
    """Convert GCJ-02 coordinates back to WGS-84 via fixed-point refinement."""
    if not is_in_china_mainland(lat, lng):
        return (float(lat), float(lng))
    # Iterative inversion achieves sub-centimeter roundtrip precision.
    wgs_lat, wgs_lng = float(lat), float(lng)
    for _ in range(6):
        g_lat, g_lng = wgs84_to_gcj02(wgs_lat, wgs_lng)
        err_lat = g_lat - lat
        err_lng = g_lng - lng
        wgs_lat -= err_lat
        wgs_lng -= err_lng
        if abs(err_lat) < 1e-9 and abs(err_lng) < 1e-9:
            break
    return (wgs_lat, wgs_lng)


def gcj02_to_bd09(lat: float, lng: float) -> tuple[float, float]:
    """Convert GCJ-02 coordinates to Baidu BD-09."""
    z = math.sqrt(lng * lng + lat * lat) + 0.00002 * math.sin(lat * _X_PI)
    theta = math.atan2(lat, lng) + 0.000003 * math.cos(lng * _X_PI)
    bd_lng = z * math.cos(theta) + 0.0065
    bd_lat = z * math.sin(theta) + 0.006
    return (bd_lat, bd_lng)


def bd09_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """Convert Baidu BD-09 coordinates back to GCJ-02."""
    x = lng - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    gcj_lng = z * math.cos(theta)
    gcj_lat = z * math.sin(theta)
    return (gcj_lat, gcj_lng)


def checked_lat_lng(lat: object, lng: object) -> tuple[float, float]:
    """Reject missing, non-finite and out-of-range coordinates without losing zero."""
    try:
        point = float(lat), float(lng)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("经纬度参数格式无效") from None
    if (isinstance(lat, bool) or isinstance(lng, bool)
            or not (-90 <= point[0] <= 90 and -180 <= point[1] <= 180)):
        raise ValueError("经纬度参数格式无效")
    return point


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS-84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi * 0.5) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda * 0.5) ** 2)
    )
    a = max(0.0, min(1.0, a))
    return 2.0 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def initial_bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute initial forward azimuth in degrees [0, 360)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lng2 - lng1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    bearing = math.degrees(math.atan2(y, x))
    return (bearing + 360.0) % 360.0


def great_circle_points(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    steps: int = 32,
) -> list[tuple[float, float]]:
    """Sample ``steps + 1`` points along the spherical great-circle arc."""
    n = max(1, int(steps))
    if abs(lat1 - lat2) < 1e-9 and abs(lng1 - lng2) < 1e-9:
        return [(float(lat1), float(lng1)) for _ in range(n + 1)]

    phi1, lam1 = math.radians(lat1), math.radians(lng1)
    phi2, lam2 = math.radians(lat2), math.radians(lng2)

    x1 = math.cos(phi1) * math.cos(lam1)
    y1 = math.cos(phi1) * math.sin(lam1)
    z1 = math.sin(phi1)

    x2 = math.cos(phi2) * math.cos(lam2)
    y2 = math.cos(phi2) * math.sin(lam2)
    z2 = math.sin(phi2)

    dot = max(-1.0, min(1.0, x1 * x2 + y1 * y2 + z1 * z2))
    omega = math.acos(dot)
    sin_omega = math.sin(omega)

    points: list[tuple[float, float]] = []
    if sin_omega < 1e-7:
        for i in range(n + 1):
            f = i / n
            points.append((lat1 + (lat2 - lat1) * f, _short_longitude(lng1, lng2, f)))
        return points

    for i in range(n + 1):
        f = i / n
        w1 = math.sin((1.0 - f) * omega) / sin_omega
        w2 = math.sin(f * omega) / sin_omega
        x = w1 * x1 + w2 * x2
        y = w1 * y1 + w2 * y2
        z = w1 * z1 + w2 * z2
        lat = math.degrees(math.atan2(z, math.hypot(x, y)))
        lng = math.degrees(math.atan2(y, x))
        points.append((round(lat, 6), round(lng, 6)))
    return points


def _short_longitude(start: float, end: float, fraction: float) -> float:
    if fraction <= 0:
        return start
    if fraction >= 1:
        return end
    delta = (end - start + 180.0) % 360.0 - 180.0
    return (start + delta * fraction + 180.0) % 360.0 - 180.0


def compute_cumulative_ratios(
    waypoints: Sequence[Sequence[float]], *, geographic: bool = True,
) -> list[float]:
    """Build one normalized distance index per route. Custom worlds are planar."""
    if len(waypoints) < 2:
        return [0.0] if waypoints else []
    lengths = [0.0]
    for previous, point in zip(waypoints, waypoints[1:]):
        a, b = float(previous[0]), float(previous[1])
        c, d = float(point[0]), float(point[1])
        distance = haversine_km(a, b, c, d) if geographic else math.hypot(c - a, d - b)
        lengths.append(lengths[-1] + distance)
    total = lengths[-1]
    if total <= 1e-12:
        return [i / (len(lengths) - 1) for i in range(len(lengths))]
    return [value / total for value in lengths]


def interpolate_polyline(
    points: Sequence[Sequence[float]], progress: float, *,
    cumulative_ratios: Sequence[float] | None = None, geographic: bool = True,
) -> tuple[float, float]:
    """Locate a position in a route's immutable distance index, skipping zero-length spans."""
    if not points:
        return 0.0, 0.0
    t = max(0.0, min(1.0, float(progress)))
    if t <= 0 or len(points) == 1:
        return float(points[0][0]), float(points[0][1])
    if t >= 1:
        return float(points[-1][0]), float(points[-1][1])
    ratios = cumulative_ratios
    if not ratios or len(ratios) != len(points) or ratios[0] != 0 or ratios[-1] != 1:
        ratios = compute_cumulative_ratios(points, geographic=geographic)
    end = max(1, min(len(points) - 1, bisect_right(ratios, t)))
    start = end - 1
    span = ratios[end] - ratios[start]
    f = min(1.0, max(0.0, (t - ratios[start]) / span)) if span > 0 else 0.0
    a, b = float(points[start][0]), float(points[start][1])
    c, d = float(points[end][0]), float(points[end][1])
    lng = _short_longitude(b, d, f) if geographic else b + (d - b) * f
    return round(a + (c - a) * f, 6), round(lng, 6)
