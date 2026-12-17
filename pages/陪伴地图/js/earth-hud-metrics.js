import { computeScaleBarByUnit, formatAltitudeByUnit, formatCoordByMode, formatDistanceByUnit } from "./map-earth-tools.js";

// ==================== 1. 兼容旧导出：纯数学遥测、DMS 坐标、比例尺与测距计算 ====================

export function formatDmsCoord(lat, lng) {
  return formatCoordByMode(lat, lng, "dms");
}

function clampLat(lat) {
  return Math.max(-85, Math.min(85, Number.isFinite(lat) ? lat : 0));
}

export function computeCameraAltitudeMeters(zoom, lat = 0, viewportHeightPx = 720, fovDeg = 36.87) {
  const z = Number.isFinite(zoom) ? zoom : 2;
  const cosLat = Math.max(0.08, Math.cos((clampLat(lat) * Math.PI) / 180));
  const metersPerPx = (78271.51696 * cosLat) / Math.pow(2, z);
  const halfHeightM = metersPerPx * Math.max(200, viewportHeightPx) * 0.5;
  const tanHalfFov = Math.tan(((fovDeg * 0.5) * Math.PI) / 180);
  return Math.max(15, Math.round(halfHeightM / Math.max(0.1, tanHalfFov)));
}

export function formatCameraAltitudeZh(meters) {
  return formatAltitudeByUnit(meters, "metric");
}

export function formatDistanceZh(km) {
  return formatDistanceByUnit(km, "metric");
}

export function computeScaleBarSpec(zoom, lat = 0, maxWidthPx = 108) {
  return computeScaleBarByUnit(zoom, lat, maxWidthPx, "metric");
}

export function parseClientCoordinateQuery(raw) {
  const text = String(raw || "").trim();
  if (!text) return null;
  const dmsRe = /^\s*(\d{1,2})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″"秒]?\s*([NnSs])\s*[,，;\s]+\s*(\d{1,3})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″"秒]?\s*([EeWw])\s*$/;
  const decRe = /^\s*([+-]?\d{1,2}(?:\.\d+)?)\s*°?\s*([NnSs])?\s*[,，;\s]+\s*([+-]?\d{1,3}(?:\.\d+)?)\s*°?\s*([EeWw])?\s*$/;
  let lat, lng;
  const md = text.match(dmsRe);
  if (md) {
    lat = Number(md[1]) + Number(md[2]) / 60 + Number(md[3]) / 3600;
    lng = Number(md[5]) + Number(md[6]) / 60 + Number(md[7]) / 3600;
    if (md[4].toUpperCase() === "S") lat = -lat;
    if (md[8].toUpperCase() === "W") lng = -lng;
  } else {
    const m = text.match(decRe);
    if (!m) return null;
    lat = Number(m[1]); lng = Number(m[3]);
    if (m[2]?.toUpperCase() === "S") lat = -Math.abs(lat);
    if (m[2]?.toUpperCase() === "N") lat = Math.abs(lat);
    if (m[4]?.toUpperCase() === "W") lng = -Math.abs(lng);
    if (m[4]?.toUpperCase() === "E") lng = Math.abs(lng);
  }
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return {
    source: "coordinates",
    name: `坐标 ${formatDmsCoord(lat, lng)}`,
    city: "经纬度直达",
    region: "全球坐标",
    kind: "coordinate",
    lat: Number(lat.toFixed(6)),
    lng: Number(lng.toFixed(6)),
  };
}

export function computeGeodesicPathDistanceKm(points = [], haversineFn = null) {
  if (!Array.isArray(points) || points.length < 2) return 0;
  const dist = typeof haversineFn === "function"
    ? haversineFn
    : (lat1, lng1, lat2, lng2) => {
        const r = Math.PI / 180;
        const dLat = (lat2 - lat1) * r, dLng = (lng2 - lng1) * r;
        const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dLng / 2) ** 2;
        return 6371.0 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
      };
  let total = 0;
  for (let i = 1; i < points.length; i += 1) total += dist(points[i - 1].lat, points[i - 1].lng, points[i].lat, points[i].lng);
  return total;
}
