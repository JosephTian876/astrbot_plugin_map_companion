/**
 * 陪伴地图 · Google-Earth 级 3D 地球交互、银河系星空、瑞利大气、中文全球注记与 CesiumJS 模块
 * ----------------------------------------------------------------------------
 * - 纯天文 UTC 太阳直射点、晨昏线夜半球 GeoJSON、瑞利大气辉光与太阳方向光。
 * - 程序化银河系尘埃带 + 多星等闪烁星海 + 地球蓝色瑞利边缘光晕画布（z < 6 自动点亮）。
 * - 中文大洋/洲际/国家双语地标 GeoJSON + 夜景/经典政区客户端样式生成器。
 * - 全向 360° 旋转/俯仰物理交互、可拖拽 360° 红色指北罗盘、统一非重叠角色图钉与照片级 3D 引导。
 */

import { roleMonogram } from "./avatar-state.js";
import { safeStorageGet, safeStorageSet } from "./state-store.js";
import { attachCelestialStarfield } from "./celestial-starfield.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import {
  applyPhotoStackZoomVisibility,
  getRegisteredMapPhotoEntries,
  mobileMarkerObstacles,
  registerMapPhotoEntries,
  syncMarkerAttachment,
} from "./map-marker-visibility.js";
export { normalizeStyleTileUrls, rewriteSingleUrl } from "./map-tile-transport.js";
export { getRegisteredMapPhotoEntries, registerMapPhotoEntries };

const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;
const PI = Math.PI;
const A_AXIS = 6378245.0;
const EE = 0.00669342162296594323;
const ORBIT_HINT_STORAGE_KEY = "mc_ge_orbit_hint_dismissed_v1";

const CHINA_MAINLAND_POLY = [
  [53.55,121.5],[53.2,125.0],[50.25,127.5],[49.4,129.6],[48.4,134.8],[45.0,133.5],[42.45,130.65],[41.4,128.2],
  [40.0,124.4],[39.65,123.5],[38.7,121.2],[39.9,121.6],[40.8,121.1],[39.9,119.6],[38.9,117.8],[37.5,118.9],
  [37.45,122.7],[36.85,122.55],[35.95,120.5],[34.6,119.5],[32.0,121.95],[31.3,122.05],[30.7,122.4],[28.0,121.6],
  [26.5,120.2],[25.3,119.8],[24.35,118.4],[23.4,117.3],[22.65,115.2],[22.48,114.6],[22.52,114.22],[22.48,113.9],
  [22.15,113.52],[21.6,112.6],[21.1,110.6],[20.2,109.9],[21.45,109.2],[21.55,108.05],[22.05,106.7],[22.9,105.0],
  [22.4,103.5],[21.15,101.4],[21.7,99.6],[24.0,97.8],[27.8,98.2],[28.3,96.6],[27.8,92.2],[27.3,88.8],
  [28.0,85.8],[30.2,81.2],[32.5,78.8],[35.5,76.2],[37.1,74.9],[39.5,73.6],[41.3,78.2],[45.2,80.1],
  [47.2,82.8],[49.15,87.3],[46.5,90.8],[44.3,95.3],[42.5,101.0],[41.6,106.0],[43.5,111.8],[44.8,116.0],
  [47.5,119.5],[49.8,116.8],[50.1,119.3],
];
const HAINAN_POLY = [[20.15,110.05],[20.05,111.05],[19.0,110.75],[18.1,109.6],[18.4,108.65],[19.45,108.6],[19.95,109.3]];
const HK_EXCL = [[22.51,113.83],[22.51,114.44],[22.15,114.44],[22.15,113.83]];
const MACAU_EXCL = [[22.22,113.52],[22.22,113.6],[22.1,113.6],[22.1,113.52]];

function pointInPolygon(lat, lng, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [yi, xi] = poly[i], [yj, xj] = poly[j];
    if ((yi > lat) !== (yj > lat) && lng < ((xj - xi) * (lat - yi)) / (yj - yi || 1e-12) + xi) inside = !inside;
  }
  return inside;
}
function outOfChina(lat, lng) {
  if (lat < 18.0 || lat > 53.6 || lng < 73.5 || lng > 135.1) return true;
  if (pointInPolygon(lat, lng, HK_EXCL) || pointInPolygon(lat, lng, MACAU_EXCL)) return true;
  return !(pointInPolygon(lat, lng, CHINA_MAINLAND_POLY) || pointInPolygon(lat, lng, HAINAN_POLY));
}
function transformLat(x, y) {
  let r = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
  r += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  r += ((20.0 * Math.sin(y * PI) + 40.0 * Math.sin((y / 3.0) * PI)) * 2.0) / 3.0;
  return r + ((160.0 * Math.sin((y / 12.0) * PI) + 320 * Math.sin((y * PI) / 30.0)) * 2.0) / 3.0;
}
function transformLng(x, y) {
  let r = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
  r += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0;
  r += ((20.0 * Math.sin(x * PI) + 40.0 * Math.sin((x / 3.0) * PI)) * 2.0) / 3.0;
  return r + ((150.0 * Math.sin((x / 12.0) * PI) + 300.0 * Math.sin((x / 30.0) * PI)) * 2.0) / 3.0;
}

/** 纯前端零依赖 WGS-84 → GCJ-02 展示纠偏（仅用于国内直连高德地图展示层） */
export function wgs84ToGcj02(lat, lng) {
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || outOfChina(lat, lng)) return { lat, lng };
  let dLat = transformLat(lng - 105.0, lat - 35.0), dLng = transformLng(lng - 105.0, lat - 35.0);
  const radLat = (lat / 180.0) * PI;
  let magic = Math.sin(radLat);
  magic = 1 - EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / (((A_AXIS * (1 - EE)) / (magic * sqrtMagic)) * PI);
  dLng = (dLng * 180.0) / ((A_AXIS / sqrtMagic) * Math.cos(radLat) * PI);
  return { lat: lat + dLat, lng: lng + dLng };
}

export function haversineDistanceKm(lat1, lng1, lat2, lng2) {
  const dLat = (lat2 - lat1) * DEG2RAD, dLng = (lng2 - lng1) * DEG2RAD;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * DEG2RAD) * Math.cos(lat2 * DEG2RAD) * Math.sin(dLng / 2) ** 2;
  return 6371.0 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

export function greatCircleGeoCoords(lat1, lng1, lat2, lng2, steps = 56) {
  const p1 = lat1 * DEG2RAD, l1 = lng1 * DEG2RAD, p2 = lat2 * DEG2RAD, l2 = lng2 * DEG2RAD;
  const a = [Math.cos(p1) * Math.cos(l1), Math.cos(p1) * Math.sin(l1), Math.sin(p1)];
  const b = [Math.cos(p2) * Math.cos(l2), Math.cos(p2) * Math.sin(l2), Math.sin(p2)];
  const omega = Math.acos(clamp(a[0] * b[0] + a[1] * b[1] + a[2] * b[2], -1, 1));
  const coords = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    let x, y, z;
    if (omega < 1e-4) {
      x = a[0] + (b[0] - a[0]) * t; y = a[1] + (b[1] - a[1]) * t; z = a[2] + (b[2] - a[2]) * t;
    } else {
      const s0 = Math.sin((1 - t) * omega) / Math.sin(omega), s1 = Math.sin(t * omega) / Math.sin(omega);
      x = s0 * a[0] + s1 * b[0]; y = s0 * a[1] + s1 * b[1]; z = s0 * a[2] + s1 * b[2];
    }
    const len = Math.hypot(x, y, z) || 1;
    coords.push([Math.atan2(y / len, x / len) * RAD2DEG, Math.asin(clamp(z / len, -1, 1)) * RAD2DEG]);
  }
  return coords;
}

export function computeParabolicFlightOptions(
  fromCenter, target, targetZoom = 14.5, { liteMode = false, maxZoom = 19.0, minZoom = 1.3 } = {}
) {
  const clampedZoom = Math.min(maxZoom, Math.max(minZoom, targetZoom));
  const distKm =
    fromCenter && Number.isFinite(fromCenter.lat) && Number.isFinite(fromCenter.lng)
      ? haversineDistanceKm(fromCenter.lat, fromCenter.lng, target.lat, target.lng)
      : 0;
  const isLong = distKm > 80;
  const duration = liteMode ? 520 : distKm > 800 ? 2600 : isLong ? 1850 : 1150;
  return {
    center: [target.lng, target.lat], zoom: clampedZoom,
    pitch: clampedZoom < 6 ? 8 : isLong ? 62 : 56,
    bearing: clampedZoom < 6 ? 0 : isLong ? -24 : -16,
    curve: isLong ? 1.65 : 1.35, speed: liteMode ? 1.8 : isLong ? 0.85 : 1.05,
    duration, essential: true,
    distanceKm: Math.round(distKm), isParabolic: isLong,
  };
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const lerp = (a, b, t) => a + (b - a) * clamp(t, 0, 1);

function mixHex(hexA, hexB, t) {
  const k = clamp(t, 0, 1);
  const p = (h) => {
    const c = String(h || "#000000").replace(/^#/, "");
    return [parseInt(c.slice(0, 2), 16) || 0, parseInt(c.slice(2, 4), 16) || 0, parseInt(c.slice(4, 6), 16) || 0];
  };
  const [r1, g1, b1] = p(hexA);
  const [r2, g2, b2] = p(hexB);
  return `#${((1 << 24) + (Math.round(lerp(r1, r2, k)) << 16) + (Math.round(lerp(g1, g2, k)) << 8) + Math.round(lerp(b1, b2, k))).toString(16).slice(1)}`;
}

// ==================== 1. 实时天文太阳直射点、晨昏线与瑞利大气光影 ====================

export function computeSubsolarPoint(date = new Date()) {
  const dt = date instanceof Date && Number.isFinite(date.getTime()) ? date : new Date();
  const jd = dt.getTime() / 86400000 + 2440587.5;
  const n = jd - 2451545.0;
  const meanLon = (((280.460 + 0.9856474 * n) % 360) + 360) % 360;
  const meanAnom = ((((357.528 + 0.9856003 * n) % 360) + 360) % 360) * DEG2RAD;
  const eclipticLon = (meanLon + 1.915 * Math.sin(meanAnom) + 0.020 * Math.sin(2 * meanAnom)) * DEG2RAD;
  const obliquity = (23.439 - 0.0000004 * n) * DEG2RAD;
  const decDeg = Math.asin(clamp(Math.sin(obliquity) * Math.sin(eclipticLon), -1, 1)) * RAD2DEG;
  const raDeg =
    (((Math.atan2(Math.cos(obliquity) * Math.sin(eclipticLon), Math.cos(eclipticLon)) * RAD2DEG) % 360) + 360) % 360;
  const gmstDeg = (((280.46061837 + 360.98564736629 * n) % 360) + 360) % 360;
  const subsolarLng = ((((raDeg - gmstDeg + 180) % 360) + 360) % 360) - 180;
  const eotDeg = ((((meanLon - raDeg + 180) % 360) + 360) % 360) - 180;
  return {
    lat: Number(decDeg.toFixed(4)),
    lng: Number(subsolarLng.toFixed(4)),
    declinationDeg: Number(decDeg.toFixed(4)),
    equationOfTimeMin: Number((eotDeg * 4).toFixed(2)),
    utcIso: dt.toISOString(),
  };
}

let _terminatorCache = { lat: NaN, lng: NaN, steps: 0, ts: 0, fc: null };

export function clearSolarTerminatorCache() {
  _terminatorCache = { lat: NaN, lng: NaN, steps: 0, ts: 0, fc: null };
}

export function buildSolarTerminatorGeoJson(subsolarLat, subsolarLng, steps = 240) {
  const safeLat = Number.isFinite(subsolarLat) ? subsolarLat : 0;
  const safeLng = Number.isFinite(subsolarLng) ? subsolarLng : 0;
  const nSteps = Math.max(180, Number(steps) || 240);
  const nowMs = Date.now();
  if (
    _terminatorCache.fc &&
    _terminatorCache.steps === nSteps &&
    Math.abs(safeLat - _terminatorCache.lat) < 0.25 &&
    Math.abs(safeLng - _terminatorCache.lng) < 0.25 &&
    nowMs - _terminatorCache.ts < 60000
  ) {
    return _terminatorCache.fc;
  }
  const effDec = (safeLat >= 0 ? Math.max(safeLat, 0.08) : Math.min(safeLat, -0.08)) * DEG2RAD;
  const sinD = Math.sin(effDec);
  const cosD = Math.cos(effDec);
  // 严格钳位在 Web Mercator 安全纬度 [-85.0°, +85.0°] 内，杜绝 MapLibre GL v5 球面三角化撕裂与极点空心缝！
  const MAX_MERC_LAT = 85.0;
  const nightPoleLat = safeLat >= 0 ? -MAX_MERC_LAT : MAX_MERC_LAT;

  // 精确球面太阳高度角反解：sin(phi)*sin(dec) + cos(phi)*cos(dec)*cos(ha) = sin(elevDeg)
  const solveLatDeg = (lonDeg, elevDeg) => {
    const ha = (lonDeg - safeLng) * DEG2RAD;
    const A = sinD;
    const B = cosD * Math.cos(ha);
    const C = Math.sin(elevDeg * DEG2RAD);
    const R = Math.hypot(A, B);
    if (R < 1e-8) return nightPoleLat;
    const ratio = C / R;
    if (ratio >= 1) return safeLat >= 0 ? MAX_MERC_LAT : -MAX_MERC_LAT;
    if (ratio <= -1) return nightPoleLat;
    const psi = Math.atan2(B, A);
    const asinVal = Math.asin(ratio);
    const cands = [asinVal - psi, Math.PI - asinVal - psi].map((rad) => {
      let a = rad;
      while (a > Math.PI) a -= Math.PI * 2;
      while (a < -Math.PI) a += Math.PI * 2;
      return a * RAD2DEG;
    });
    const inRange = cands.filter((d) => d >= -90.001 && d <= 90.001);
    if (inRange.length === 1) return clamp(inRange[0], -MAX_MERC_LAT, MAX_MERC_LAT);
    if (inRange.length === 2) {
      const ref = Math.atan(-Math.cos(ha) / Math.tan(effDec)) * RAD2DEG;
      const pick = Math.abs(inRange[0] - ref) <= Math.abs(inRange[1] - ref) ? inRange[0] : inRange[1];
      return clamp(pick, -MAX_MERC_LAT, MAX_MERC_LAT);
    }
    return clamp(Math.atan(-Math.cos(ha) / Math.tan(effDec)) * RAD2DEG, -MAX_MERC_LAT, MAX_MERC_LAT);
  };

  const buildCurve = (elevDeg, lonStart = -180, lonEnd = 180, segSteps = nSteps) => {
    const pts = [];
    for (let i = 0; i <= segSteps; i += 1) {
      const lon = lonStart + ((lonEnd - lonStart) * i) / segSteps;
      const lat = solveLatDeg(lon, elevDeg);
      pts.push([Number(lon.toFixed(3)), Number(lat.toFixed(3))]);
    }
    return pts;
  };

  // 将夜半球切分为 18 条 20° 宽的严格凸纵向带状多边形（MultiPolygon），零跨日界线、零极点奇点、零三角锯齿！
  const makeMultiBand = (elevDeg) => {
    const strips = 18;
    const width = 360 / strips;
    const subSteps = 12;
    const polys = [];
    for (let s = 0; s < strips; s += 1) {
      const lon0 = -180 + s * width;
      const lon1 = lon0 + width;
      const curve = buildCurve(elevDeg, lon0, lon1, subSteps);
      const ring = [...curve, [Number(lon1.toFixed(3)), nightPoleLat], [Number(lon0.toFixed(3)), nightPoleLat], curve[0]];
      polys.push([ring]);
    }
    return { type: "MultiPolygon", coordinates: polys };
  };

  const fc = {
    type: "FeatureCollection",
    features: [
      { type: "Feature", properties: { band: "twilight_outer" }, geometry: makeMultiBand(2.0) },
      { type: "Feature", properties: { band: "twilight" }, geometry: makeMultiBand(-2.5) },
      { type: "Feature", properties: { band: "night" }, geometry: makeMultiBand(-9.0) },
      { type: "Feature", properties: { band: "terminator_line" }, geometry: { type: "LineString", coordinates: buildCurve(0, -180, 180, nSteps) } },
    ],
  };
  _terminatorCache = { lat: safeLat, lng: safeLng, steps: nSteps, ts: nowMs, fc };
  return fc;
}

export function computeSolarSkyAndLight(
  viewLat = 35,
  viewLng = 105,
  { date = new Date(), realDayNight = true, layerMode = "vector3d", theme = "muji_paper", zoom = 12, includeTerminatorGeoJson = true, skipTerminatorGeoJson = false } = {}
) {
  const sub = computeSubsolarPoint(date);
  const lat = Number.isFinite(viewLat) ? viewLat : 35;
  const lng = Number.isFinite(viewLng) ? viewLng : 105;
  const phi = lat * DEG2RAD;
  const delta = sub.lat * DEG2RAD;
  const ha = (lng - sub.lng) * DEG2RAD;
  const sinAlt = clamp(Math.sin(phi) * Math.sin(delta) + Math.cos(phi) * Math.cos(delta) * Math.cos(ha), -1, 1);
  const altRad = Math.asin(sinAlt);
  const altDeg = altRad * RAD2DEG;
  const cosAlt = Math.max(1e-5, Math.cos(altRad));
  const sinAz = (-Math.cos(delta) * Math.sin(ha)) / cosAlt;
  const cosAz = (Math.sin(delta) - Math.sin(phi) * sinAlt) / (Math.max(1e-5, Math.cos(phi)) * cosAlt);
  const azDeg = (((Math.atan2(sinAz, cosAz) * RAD2DEG) % 360) + 360) % 360;

  const isNightLayer = layerMode === "night" || theme === "starlight_blueprint";
  const effAlt = !realDayNight ? (isNightLayer ? -18 : 42) : isNightLayer ? Math.min(altDeg, -8) : altDeg;

  let phase = "day", phaseLabel = "白昼日光";
  let skyColor = "#06152e", horizonColor = "#3d85d6", fogColor = "#122a4e";
  let lightColor = "#f5efe4", lightIntensity = 0.30, polarDeg = clamp(90 - Math.max(16, effAlt), 24, 68);

  if (effAlt < -12) {
    phase = "night"; phaseLabel = "深邃夜幕";
    skyColor = "#030712"; horizonColor = "#2d7ce0"; fogColor = "#0a1a36";
    lightColor = "#8fb3e8"; lightIntensity = 0.24; polarDeg = 58;
  } else if (effAlt <= 8) {
    phase = "twilight"; phaseLabel = "晨昏暮光";
    const t = clamp((effAlt + 12) / 20, 0, 1);
    skyColor = mixHex("#050c1e", "#0a2048", t);
    horizonColor = t < 0.5 ? mixHex("#2d7ce0", "#c97a52", t * 2) : mixHex("#c97a52", "#4c94de", (t - 0.5) * 2);
    fogColor = mixHex("#0c1830", "#3a4566", t);
    lightColor = mixHex("#a8bce2", "#f0c898", t);
    lightIntensity = Number(lerp(0.24, 0.30, t).toFixed(2));
    polarDeg = Math.round(lerp(72, 52, t));
  } else {
    const t = clamp((effAlt - 8) / 48, 0, 1);
    skyColor = mixHex("#091e46", "#061532", t);
    horizonColor = mixHex("#4284c9", "#3472bd", t);
    fogColor = mixHex("#163057", "#102442", t);
    lightColor = "#f2ebe0";
    lightIntensity = Number(lerp(0.18, 0.24, t).toFixed(2));
  }

  const isGlobeZoom = Number.isFinite(Number(zoom)) && Number(zoom) < 6.5;
  const useCityTopocentric = !Number.isFinite(Number(zoom)) || Number(zoom) >= 7.0;
  const fixedSpaceSky = { "sky-color": "#030816", "horizon-color": "#1a3c6e", "fog-color": "#081428", "sky-horizon-blend": 0.42, "horizon-fog-blend": 0.12, "fog-ground-blend": 0.02, "atmosphere-blend": 0 };
  const fixedSpaceLight = { anchor: "viewport", color: "#ffffff", intensity: 0.12, position: [1.15, 210, 42] };
  return {
    subsolar: sub,
    solarAltDeg: Number(altDeg.toFixed(2)),
    solarAzDeg: Number(azDeg.toFixed(1)),
    phase,
    phaseLabel: realDayNight ? phaseLabel : "常亮清晰",
    realDayNight: Boolean(realDayNight),
    isGlobeZoom,
    sky: isGlobeZoom ? fixedSpaceSky : {
      "sky-color": skyColor, "horizon-color": horizonColor, "fog-color": fogColor,
      "sky-horizon-blend": phase === "night" ? 0.50 : 0.42, "horizon-fog-blend": 0.16, "fog-ground-blend": 0.03,
      "atmosphere-blend": 0,
    },
    light: useCityTopocentric
      ? { anchor: "map", color: lightColor, intensity: lightIntensity, position: [1.25, Math.round(realDayNight ? azDeg : 210), Math.round(polarDeg)] }
      : fixedSpaceLight,
    hillshadeDirection: Math.round(realDayNight ? azDeg : 315) % 360,
    hillshadeAltitude: clamp(Math.round(realDayNight ? Math.max(22, effAlt) : 45), 22, 74),
    terminatorGeoJson: (skipTerminatorGeoJson || includeTerminatorGeoJson === false) ? null : buildSolarTerminatorGeoJson(sub.lat, sub.lng, 240),
  };
}

// ==================== 2. 中文全球海洋/国家注记 + 夜景/经典政区客户端样式 ====================

export const CHINESE_GLOBAL_LABELS = [
  { name: "北冰洋", kind: "ocean", lat: 81.5, lng: 12.0 },
  { name: "北大西洋", kind: "ocean", lat: 36.0, lng: -38.0 },
  { name: "南大西洋", kind: "ocean", lat: -26.0, lng: -18.0 },
  { name: "太平洋", kind: "ocean", lat: 18.0, lng: -158.0 },
  { name: "印度洋", kind: "ocean", lat: -18.0, lng: 76.0 },
  { name: "中国", kind: "country", lat: 35.8, lng: 104.2 },
  { name: "日本", kind: "country", lat: 36.4, lng: 138.3 },
  { name: "瑞士", kind: "country", lat: 46.8, lng: 8.2 },
  { name: "法国", kind: "country", lat: 46.6, lng: 2.3 },
  { name: "德国", kind: "country", lat: 51.2, lng: 10.4 },
  { name: "英国", kind: "country", lat: 54.4, lng: -2.4 },
  { name: "意大利", kind: "country", lat: 42.8, lng: 12.6 },
  { name: "西班牙", kind: "country", lat: 40.3, lng: -3.7 },
  { name: "挪威", kind: "country", lat: 64.5, lng: 11.5 },
  { name: "冰岛", kind: "country", lat: 64.9, lng: -18.8 },
  { name: "俄罗斯", kind: "country", lat: 61.5, lng: 92.0 },
  { name: "美国", kind: "country", lat: 39.8, lng: -98.5 },
  { name: "加拿大", kind: "country", lat: 58.0, lng: -106.0 },
  { name: "巴西", kind: "country", lat: -12.0, lng: -53.0 },
  { name: "澳大利亚", kind: "country", lat: -25.3, lng: 133.8 },
  { name: "新加坡", kind: "city", lat: 1.35, lng: 103.82 },
  { name: "印度", kind: "country", lat: 21.8, lng: 79.0 },
  { name: "埃及", kind: "country", lat: 26.8, lng: 30.8 },
  { name: "南非", kind: "country", lat: -29.0, lng: 24.5 },
];

export function buildClientNightStyle(tpl) {
  return {
    version: 8,
    name: "MapCompanion · night",
    metadata: {
      mc_style_mode: "night", mc_max_zoom: 19.0, mc_source_maxzoom: 16,
      mc_has_3d_buildings: false, mc_has_terrain: true, mc_terrain_source: "world-terrain-dem",
      mc_terrain_exaggeration: 1.35, mc_has_labels_overlay: true, mc_labels_layers: ["world-ref-labels"],
      mc_has_nasa_black_marble: true,
    },
    projection: { type: "globe" },
    sky: {
      "sky-color": "#030712", "horizon-color": "#14294f", "fog-color": "#081224",
      "sky-horizon-blend": 0.56, "horizon-fog-blend": 0.22, "fog-ground-blend": 0.06,
      "atmosphere-blend": 0,
    },
    sources: {
      "companion-basemap": { type: "raster", tiles: [tpl("esri_dark_gray")], tileSize: 256, minzoom: 0, maxzoom: 16, attribution: "Tiles © Esri — Dark Gray Canvas" },
      "nasa-black-marble": { type: "raster", tiles: [tpl("nasa_black_marble")], tileSize: 256, minzoom: 0, maxzoom: 8, attribution: "Imagery © NASA Earth Observatory / GIBS (Public Domain)" },
      "world-terrain-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 0, maxzoom: 12, attribution: "Elevation © Mapzen / AWS Open Data" },
      "world-hillshade-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 6, maxzoom: 11, attribution: "Elevation © Mapzen / AWS Open Data" },
      "world-night-labels": { type: "raster", tiles: [tpl("esri_dark_gray_ref")], tileSize: 256, minzoom: 0, maxzoom: 16, attribution: "Labels © Esri — Dark Gray Reference" },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#030712" } },
      { id: "companion-basemap-layer", type: "raster", source: "companion-basemap", minzoom: 0, maxzoom: 22, paint: { "raster-fade-duration": 80, "raster-contrast": 0.14, "raster-brightness-max": 0.86 } },
      { id: "nasa-black-marble-layer", type: "raster", source: "nasa-black-marble", minzoom: 0, maxzoom: 13, paint: { "raster-fade-duration": 80, "raster-contrast": 0.12, "raster-brightness-max": 0.96, "raster-opacity": ["interpolate", ["linear"], ["zoom"], 0, 1.0, 7.0, 0.94, 9.2, 0.16, 11.5, 0.0] } },
      { id: "world-terrain-hillshade", type: "hillshade", source: "world-hillshade-dem", minzoom: 6, maxzoom: 16, paint: { "hillshade-method": "combined", "hillshade-exaggeration": 0.18, "hillshade-illumination-direction": 315, "hillshade-illumination-altitude": 45, "hillshade-illumination-anchor": "map", "hillshade-shadow-color": "#050b18", "hillshade-highlight-color": "#3d557d", "hillshade-accent-color": "#111e38" } },
      { id: "world-ref-labels", type: "raster", source: "world-night-labels", minzoom: 4, maxzoom: 22, paint: { "raster-opacity": 0.90, "raster-fade-duration": 80 } },
    ],
  };
}

export function buildClientSentinel2Style(tpl) {
  return {
    version: 8,
    name: "MapCompanion · sentinel2",
    metadata: {
      mc_style_mode: "sentinel2", mc_max_zoom: 18.5, mc_source_maxzoom: 14,
      mc_has_3d_buildings: false, mc_has_terrain: true, mc_terrain_source: "world-terrain-dem",
      mc_terrain_exaggeration: 1.35, mc_has_labels_overlay: true, mc_labels_layers: ["world-ref-labels"],
    },
    projection: { type: "globe" },
    sky: {
      "sky-color": "#06152e", "horizon-color": "#3b82d6", "fog-color": "#122c52",
      "sky-horizon-blend": 0.52, "horizon-fog-blend": 0.20, "fog-ground-blend": 0.05,
      "atmosphere-blend": 0,
    },
    sources: {
      "companion-basemap": { type: "raster", tiles: [tpl("eox_sentinel2")], tileSize: 256, minzoom: 0, maxzoom: 14, attribution: "Sentinel-2 cloudless by EOX IT Services GmbH (CC-BY-4.0)" },
      "world-terrain-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 0, maxzoom: 12, attribution: "Elevation © Mapzen / AWS Open Data" },
      "world-hillshade-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 6, maxzoom: 11, attribution: "Elevation © Mapzen / AWS Open Data" },
      "esri-ref-labels": { type: "raster", tiles: [tpl("esri_ref_labels")], tileSize: 256, minzoom: 0, maxzoom: 18, attribution: "Labels © Esri — World Boundaries and Places" },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#030712" } },
      { id: "companion-basemap-layer", type: "raster", source: "companion-basemap", minzoom: 0, maxzoom: 22, paint: { "raster-fade-duration": 80, "raster-contrast": 0.04, "raster-saturation": 0.06, "raster-brightness-max": 0.94 } },
      { id: "world-terrain-hillshade", type: "hillshade", source: "world-hillshade-dem", minzoom: 6, maxzoom: 16, paint: { "hillshade-method": "combined", "hillshade-exaggeration": 0.20, "hillshade-illumination-direction": 315, "hillshade-illumination-altitude": 45, "hillshade-illumination-anchor": "map", "hillshade-shadow-color": "#16243b", "hillshade-highlight-color": "#e6decb", "hillshade-accent-color": "#2d4363" } },
      { id: "world-ref-labels", type: "raster", source: "esri-ref-labels", minzoom: 4, maxzoom: 22, paint: { "raster-opacity": 0.88, "raster-fade-duration": 80 } },
    ],
  };
}

export function buildClientClassicStyle(tpl) {
  return {
    version: 8,
    name: "MapCompanion · classic",
    metadata: {
      mc_style_mode: "classic", mc_max_zoom: 19.0, mc_source_maxzoom: 18,
      mc_has_3d_buildings: false, mc_has_terrain: true, mc_terrain_source: "world-terrain-dem",
      mc_terrain_exaggeration: 1.35, mc_has_labels_overlay: false, mc_labels_layers: [],
    },
    projection: { type: "globe" },
    sky: {
      "sky-color": "#091f44", "horizon-color": "#4f9be0", "fog-color": "#1a3860",
      "sky-horizon-blend": 0.48, "horizon-fog-blend": 0.20, "fog-ground-blend": 0.05,
      "atmosphere-blend": 0,
    },
    sources: {
      "companion-basemap": { type: "raster", tiles: [tpl("esri_street_map")], tileSize: 256, minzoom: 0, maxzoom: 18, attribution: "Tiles © Esri — World Street Map" },
      "world-terrain-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 0, maxzoom: 12, attribution: "Elevation © Mapzen / AWS Open Data" },
      "world-hillshade-dem": { type: "raster-dem", tiles: [tpl("aws_terrarium")], tileSize: 256, encoding: "terrarium", minzoom: 6, maxzoom: 11, attribution: "Elevation © Mapzen / AWS Open Data" },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#060e1f" } },
      { id: "companion-basemap-layer", type: "raster", source: "companion-basemap", minzoom: 0, maxzoom: 22, paint: { "raster-fade-duration": 80, "raster-contrast": 0.03, "raster-brightness-max": 0.96 } },
      { id: "world-terrain-hillshade", type: "hillshade", source: "world-hillshade-dem", minzoom: 6, maxzoom: 16, paint: { "hillshade-method": "combined", "hillshade-exaggeration": 0.18, "hillshade-illumination-direction": 315, "hillshade-illumination-altitude": 45, "hillshade-illumination-anchor": "map", "hillshade-shadow-color": "#263c5e", "hillshade-highlight-color": "#e8e0cf", "hillshade-accent-color": "#4b698f" } },
    ],
  };
}

// ==================== 3. 真 3D 相机联动天球星空（委托 celestial-starfield.js） ====================

export function attachCosmosStarfield(worldLayerEl, opts = {}) {
  return attachCelestialStarfield(worldLayerEl, opts);
}

// ==================== 4. 统一垂直堆叠非重叠角色定位图钉 ====================

export function buildUnifiedCharacterPinElement({
  roleName = "你的伙伴",
  placeName = "",
  avatarSrc = "",
  coPresent = false,
  isTransit = false,
  transitMode = "",
  onClick = null,
}) {
  const shortPlace = String(placeName || "").replace(/\s*\([^)]*\)/g, "").trim();
  const mono = roleMonogram(roleName);

  const root = document.createElement("div");
  root.className = `mc-role-pin-stack${coPresent ? " is-copresent" : ""}${isTransit ? " is-transit" : ""}`;
  root.setAttribute("role", "button");
  root.setAttribute("tabindex", "0");
  root.title = `${roleName}${shortPlace ? ` · ${shortPlace}` : ""}`;

  if (shortPlace) {
    const pill = document.createElement("div");
    pill.className = "mc-role-pin-pill";
    pill.textContent = isTransit ? `${resolveTransitModeMeta(transitMode).icon} ${shortPlace}` : shortPlace;
    root.appendChild(pill);
  }

  const avatarWrap = document.createElement("div");
  avatarWrap.className = "mc-role-pin-avatar";
  const cleanSrc = String(avatarSrc || "").trim();
  if (avatarWrap.dataset) avatarWrap.dataset.avatarSig = cleanSrc ? `img|${cleanSrc}` : `mono|${mono}`;
  if (cleanSrc) {
    const img = document.createElement("img");
    img.className = "mc-avatar-img";
    img.alt = roleName;
    img.addEventListener("load", () => img.classList.add("is-loaded"));
    img.addEventListener("error", () => {
      if (img.parentNode !== avatarWrap) return;
      img.remove();
      const span = document.createElement("span");
      span.className = "mc-role-pin-mono";
      span.textContent = roleMonogram(img.alt);
      avatarWrap.appendChild(span);
    });
    img.src = cleanSrc;
    if (img.complete && img.naturalWidth > 0) img.classList.add("is-loaded");
    avatarWrap.appendChild(img);
  } else {
    const span = document.createElement("span");
    span.className = "mc-role-pin-mono";
    span.textContent = mono;
    avatarWrap.appendChild(span);
  }

  const dot = document.createElement("span");
  dot.className = "mc-role-pin-dot";
  dot.setAttribute("aria-hidden", "true");
  avatarWrap.appendChild(dot);
  root.appendChild(avatarWrap);

  const tail = document.createElement("div");
  tail.className = "mc-role-pin-tail";
  tail.setAttribute("aria-hidden", "true");
  root.appendChild(tail);

  root._mcOnClick = typeof onClick === "function" ? onClick : null;
  root.addEventListener("click", (ev) => { if (typeof root._mcOnClick === "function") { ev.stopPropagation(); root._mcOnClick(); } });
  root.addEventListener("keydown", (ev) => {
    if ((ev.key === "Enter" || ev.key === " ") && typeof root._mcOnClick === "function") { ev.preventDefault(); root._mcOnClick(); }
  });
  return root;
}

// ==================== 5. 照片级 3D 实景地球引导面板与 CesiumJS 挂载器 ====================

export function buildPhotorealistic3dSheet({ status = {}, onClose = null, onReturnFree3d = null, onApplyKeys = null } = {}) {
  const sheet = document.createElement("div");
  sheet.className = "mc-photo3d-sheet";
  sheet.id = "ge-photo3d-sheet";
  sheet.setAttribute("role", "dialog");
  sheet.setAttribute("aria-label", "解锁照片级 3D 实景地球指南");

  const steps = Array.isArray(status?.setup_guide_steps) && status.setup_guide_steps.length
    ? status.setup_guide_steps
    : [
        { step: "1", title: "申请免费额度密钥", detail: "Google Maps 平台每月赠送 $200 免费额度（约 1,000 次 3D 会话），或注册 Cesium Ion 免费账号。" },
        { step: "2", title: "填写密钥并启用安全熔断", detail: "在下方临时体验或于 AstrBot 插件配置填入密钥；系统内置 3 小时会话复用与 800 次/月硬熔断。" },
        { step: "3", title: "严守合规 · 零本地磁盘缓存", detail: "商业 3D 瓦片绝不落盘缓存；无密钥时默认畅享免费卫星 + 3D 山体地形地球。" },
      ];
  const quota = status?.quota || {};
  const head = document.createElement("div");
  head.className = "mc-photo3d-head";
  const titleWrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.className = "mc-photo3d-title";
  h3.textContent = "🌍 解锁照片级 3D 实景地球（3 步免费额度指南）";
  const sub = document.createElement("div");
  sub.className = "mc-photo3d-sub";
  sub.textContent = `支持 Google Photorealistic 3D Tiles 与 Cesium Ion · 本月配额 ${Number(quota.used_count ?? 0)}/${Number(quota.hard_cap ?? 800)} · 商业瓦片零本地缓存`;
  titleWrap.append(h3, sub);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button"; closeBtn.className = "mc-photo3d-close"; closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "关闭照片级 3D 指南");
  closeBtn.addEventListener("click", () => onClose?.());
  head.append(titleWrap, closeBtn);
  sheet.appendChild(head);

  const ol = document.createElement("ol");
  ol.className = "mc-photo3d-steps";
  for (const item of steps) {
    const li = document.createElement("li"); li.className = "mc-photo3d-step";
    const num = document.createElement("span"); num.className = "mc-photo3d-step-num"; num.textContent = String(item.step || "•");
    const body = document.createElement("div");
    const strong = document.createElement("strong"); strong.textContent = item.title || "";
    const p = document.createElement("p"); p.textContent = item.detail || "";
    body.append(strong, p); li.append(num, body); ol.appendChild(li);
  }
  sheet.appendChild(ol);

  const form = document.createElement("form"); form.className = "mc-photo3d-form";
  const gInput = document.createElement("input");
  gInput.type = "password"; gInput.className = "mc-photo3d-input"; gInput.autocomplete = "off";
  gInput.placeholder = "可选：Google 3D 地图密钥（会话级流式使用，不写入本地缓存）";
  const cInput = document.createElement("input");
  cInput.type = "password"; cInput.className = "mc-photo3d-input"; cInput.autocomplete = "off";
  cInput.placeholder = "可选：Cesium Ion 访问密钥（免费全球 3D 地形 + 立体建筑）";

  const actions = document.createElement("div"); actions.className = "mc-photo3d-actions";
  const applyBtn = document.createElement("button");
  applyBtn.type = "submit"; applyBtn.className = "mc-photo3d-btn is-primary"; applyBtn.textContent = "✨ 尝试载入照片级 3D";
  const freeBtn = document.createElement("button");
  freeBtn.type = "button"; freeBtn.className = "mc-photo3d-btn"; freeBtn.textContent = "🛰️ 返回免费卫星 + 3D 地形";
  freeBtn.addEventListener("click", () => onReturnFree3d?.());
  actions.append(applyBtn, freeBtn);
  form.append(gInput, cInput, actions);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    onApplyKeys?.({ googleApiKey: gInput.value.trim(), cesiumIonToken: cInput.value.trim() });
  });
  sheet.appendChild(form);
  return sheet;
}

export async function mountCesiumPhotorealisticGlobe({
  containerEl, googleApiKey = "", cesiumIonToken = "",
  center = { lat: 47.3769, lng: 8.5417 }, roleName = "你的伙伴", realDayNight = true,
} = {}) {
  const Cesium = typeof window !== "undefined" ? window.Cesium : null;
  if (!Cesium || !containerEl) return null;
  if (cesiumIonToken && Cesium.Ion) Cesium.Ion.defaultAccessToken = cesiumIonToken;

  const viewer = new Cesium.Viewer(containerEl, {
    animation: false, timeline: false, baseLayerPicker: false, geocoder: false,
    homeButton: false, sceneModePicker: false, navigationHelpButton: false,
    fullscreenButton: false, infoBox: false, selectionIndicator: false,
    skyAtmosphere: Cesium.SkyAtmosphere ? new Cesium.SkyAtmosphere() : undefined,
    terrain: !googleApiKey && cesiumIonToken && typeof Cesium.Terrain?.fromWorldTerrain === "function"
      ? Cesium.Terrain.fromWorldTerrain()
      : undefined,
  });

  if (viewer.scene?.globe) viewer.scene.globe.enableLighting = Boolean(realDayNight);
  if (googleApiKey && typeof Cesium.createGooglePhotorealistic3DTileset === "function") {
    const tileset = await Cesium.createGooglePhotorealistic3DTileset({ key: googleApiKey });
    viewer.scene.primitives.add(tileset);
  } else if (cesiumIonToken && typeof Cesium.createOsmBuildingsAsync === "function") {
    const osmBuildings = await Cesium.createOsmBuildingsAsync();
    viewer.scene.primitives.add(osmBuildings);
  }

  const lat = Number.isFinite(center?.lat) ? center.lat : 47.3769;
  const lng = Number.isFinite(center?.lng) ? center.lng : 8.5417;
  if (Cesium.Cartesian3?.fromDegrees && viewer.camera?.flyTo) {
    viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(lng, lat, 1600),
      orientation: { heading: 0, pitch: Cesium.Math?.toRadians?.(-32) || -0.55, roll: 0 },
      duration: 1.6,
    });
  }
  if (viewer.entities?.add && Cesium.Cartesian3?.fromDegrees) {
    viewer.entities.add({ name: roleName || "你的伙伴", position: Cesium.Cartesian3.fromDegrees(lng, lat, 60), point: { pixelSize: 12, outlineWidth: 3 } });
  }
  return viewer;
}

// ==================== 6. Google-Earth 360° 轨道交互、可拖拽罗盘与首次提示 ====================

export function bindCompassDialInteraction(compassBtn, map, { onSingleClick = null, onDoubleClick = null, onManualStart = null } = {}) {
  if (!compassBtn || typeof window === "undefined") return () => {};
  compassBtn.classList.add("is-draggable-dial");
  compassBtn.title = "拖动罗盘环旋转 360° · 单击展开俯仰/方向滑块 · 双击回正北方（保留倾斜）";
  let dialDrag = false, dialMoved = false, dialPid = null, startAngle = 0, startBearing = 0, sx = 0, sy = 0, dialCx = 0, dialCy = 0;
  let clickTimer = null, dialRaf = null, pendingDialBearing = null;
  const dialAngle = (ev) => Math.atan2(ev.clientY - dialCy, ev.clientX - dialCx) * RAD2DEG;
  const flushDial = () => {
    dialRaf = null;
    if (pendingDialBearing === null) return;
    const nextB = pendingDialBearing; pendingDialBearing = null;
    map.jumpTo({ bearing: nextB });
  };
  const onDown = (ev) => {
    if (ev.button !== 0) return;
    const r = compassBtn.getBoundingClientRect?.() || { left: 0, top: 0, width: 0, height: 0 };
    dialCx = r.left + r.width * 0.5; dialCy = r.top + r.height * 0.5;
    dialDrag = true; dialMoved = false; dialPid = ev.pointerId ?? null; sx = ev.clientX; sy = ev.clientY;
    startAngle = dialAngle(ev); startBearing = map.getBearing();
    compassBtn.classList.add("is-spinning");
    try { compassBtn.setPointerCapture?.(ev.pointerId); } catch (_) {}
  };
  const onMove = (ev) => {
    if (!dialDrag || (dialPid !== null && ev.pointerId !== undefined && ev.pointerId !== dialPid)) return;
    if (!dialMoved && Math.hypot(ev.clientX - sx, ev.clientY - sy) > 4) { dialMoved = true; onManualStart?.(); }
    if (!dialMoved) return;
    pendingDialBearing = startBearing - (dialAngle(ev) - startAngle);
    if (typeof requestAnimationFrame === "function") { if (!dialRaf) dialRaf = requestAnimationFrame(flushDial); }
    else flushDial();
  };
  const endDial = (ev, cancelled = false) => {
    if (!dialDrag || (ev && dialPid !== null && ev.pointerId !== undefined && ev.pointerId !== dialPid)) return;
    if (dialRaf && typeof cancelAnimationFrame === "function") { cancelAnimationFrame(dialRaf); dialRaf = null; }
    if (!cancelled) flushDial(); else pendingDialBearing = null;
    try { if (dialPid !== null) compassBtn.releasePointerCapture?.(dialPid); } catch (_) {}
    dialDrag = false; dialPid = null; compassBtn.classList.remove("is-spinning");
    if (dialMoved && !cancelled) { compassBtn.dataset.suppressClick = "1"; setTimeout(() => { delete compassBtn.dataset.suppressClick; }, 80); }
  };
  const onUp = (ev) => endDial(ev, false);
  const onCancel = (ev) => endDial(ev, true);
  const onBlur = () => endDial(null, true);
  const onClickCap = (ev) => {
    if (compassBtn.dataset.suppressClick === "1") {
      ev.preventDefault(); ev.stopImmediatePropagation();
      return;
    }
    if (typeof onSingleClick === "function" || typeof onDoubleClick === "function") {
      ev.preventDefault(); ev.stopImmediatePropagation();
      if (clickTimer) {
        clearTimeout(clickTimer);
        clickTimer = null;
        if (typeof onDoubleClick === "function") onDoubleClick();
        else map.easeTo({ bearing: 0, pitch: map.getPitch?.() ?? 0, duration: 420 });
      } else {
        clickTimer = setTimeout(() => {
          clickTimer = null;
          onSingleClick?.();
        }, 210);
      }
    }
  };
  compassBtn.addEventListener("pointerdown", onDown);
  compassBtn.addEventListener("click", onClickCap, true);
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  window.addEventListener("pointercancel", onCancel);
  window.addEventListener("blur", onBlur);
  return () => {
    clearTimeout(clickTimer);
    if (dialRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(dialRaf);
    compassBtn.removeEventListener("pointerdown", onDown);
    compassBtn.removeEventListener("click", onClickCap, true);
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    window.removeEventListener("pointercancel", onCancel);
    window.removeEventListener("blur", onBlur);
  };
}

const NATIVE_ROTATE_DEG_PER_PX = 0.8;
const NATIVE_PITCH_DEG_PER_PX = -0.5;
const NATIVE_AROUND_CENTER_THRESHOLD_PX = 100;

/**
 * 与 MapLibre GL v5 原生右键拖动 (MouseRotateHandler + MousePitchHandler)
 * 100% 一致的方位角与俯仰角增量算法（确保 Shift+左键 / 中键与右键操作方向与灵敏度完全一致）。
 */
export function computeNativeOrbitDragDeltas(lastPt, curPt, centerPt = null, opts = {}) {
  const rotateRate = Number.isFinite(Number(opts.rotateDegreesPerPixelMoved))
    ? Number(opts.rotateDegreesPerPixelMoved)
    : NATIVE_ROTATE_DEG_PER_PX;
  const pitchRate = Number.isFinite(Number(opts.pitchDegreesPerPixelMoved))
    ? Number(opts.pitchDegreesPerPixelMoved)
    : NATIVE_PITCH_DEG_PER_PX;
  const aroundCenter = opts.aroundCenter !== false;
  const minThreshold = Number.isFinite(Number(opts.minPixelCenterThreshold))
    ? Number(opts.minPixelCenterThreshold)
    : NATIVE_AROUND_CENTER_THRESHOLD_PX;

  const lx = Number(lastPt?.x) || 0;
  const ly = Number(lastPt?.y) || 0;
  const cx = Number(curPt?.x) || 0;
  const cy = Number(curPt?.y) || 0;
  const dx = cx - lx;
  const dy = cy - ly;

  let bearingDelta;
  if (aroundCenter && centerPt && Number.isFinite(Number(centerPt.x)) && Number.isFinite(Number(centerPt.y))) {
    const centerX = Number(centerPt.x);
    const centerY = Number(centerPt.y);
    if (Math.abs(centerY - ly) > minThreshold) {
      const rx = cx - centerX;
      const ry = cy - centerY;
      const ix = lx - centerX;
      const iy = cy - centerY;
      bearingDelta = (Math.atan2(rx * iy - ry * ix, rx * ix + ry * iy) * 180) / Math.PI;
    } else {
      let delta = dx * rotateRate;
      if (cy < centerY) delta = -delta;
      bearingDelta = delta;
    }
  } else {
    bearingDelta = dx * rotateRate;
  }

  const pitchDelta = dy * pitchRate;
  return { bearingDelta, pitchDelta };
}

export function attachGoogleEarthControls(map, containerEl, callbacks = {}) {
  const cleanups = [];
  const canvasContainer = map.getCanvasContainer?.() || containerEl;
  const worldLayer = typeof document !== "undefined" ? document.getElementById("map-layer-world") : null;

  // 0. 禁用 MapLibre 默认 Shift+左键框选缩放，避免与 Shift+左键 3D 视角旋转俯仰冲突
  try { map.boxZoom?.disable?.(); } catch (_) {}

  // 1. 禁止右键默认菜单，确保右键 360° 轨道旋转与 0°–80° 俯仰丝滑无打断
  const onContextMenu = (ev) => ev.preventDefault();
  canvasContainer?.addEventListener?.("contextmenu", onContextMenu);
  cleanups.push(() => canvasContainer?.removeEventListener?.("contextmenu", onContextMenu));

  // 2. Shift+左键 / 中键拖动 360° 旋转与 0°–80° 俯仰（rAF 合批 + 零 pointermove 回流 + Google Earth 级指数惯性）
  const isCustomOrbitEvent = (ev) => ev.button === 1 || (ev.button === 0 && Boolean(ev.shiftKey) && !ev.ctrlKey);
  let cachedRect = null, cachedCenterPt = null, orbitActive = false, activePointerId = null;
  let lastPt = { x: 0, y: 0 }, inertiaSamples = [], pendingB = 0, pendingP = 0, orbitRaf = null;
  const toCanvasPt = (ev) => (cachedRect ? { x: ev.clientX - cachedRect.left, y: ev.clientY - cachedRect.top } : { x: ev.clientX, y: ev.clientY });
  const refreshOrbitGeom = () => {
    cachedRect = canvasContainer?.getBoundingClientRect?.() || null;
    try {
      const p = typeof map.project === "function" && typeof map.getCenter === "function" ? map.project(map.getCenter()) : null;
      if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) { cachedCenterPt = { x: p.x, y: p.y }; return; }
    } catch (_) {}
    cachedCenterPt = cachedRect ? { x: cachedRect.width * 0.5, y: cachedRect.height * 0.5 } : { x: 0, y: 0 };
  };
  const flushOrbitFrame = () => {
    orbitRaf = null;
    if (!pendingB && !pendingP) return;
    const db = pendingB, dp = pendingP; pendingB = 0; pendingP = 0;
    const maxPitch = typeof map.getMaxPitch === "function" ? Number(map.getMaxPitch()) || 80 : 80;
    map.jumpTo({ bearing: map.getBearing() + db, pitch: clamp(map.getPitch() + dp, 0, maxPitch) });
  };
  const onMouseDownCap = (ev) => { if (isCustomOrbitEvent(ev)) { ev.preventDefault(); ev.stopPropagation(); ev.stopImmediatePropagation?.(); } };
  const onPointerDown = (ev) => {
    if (!isCustomOrbitEvent(ev)) return;
    ev.preventDefault(); ev.stopPropagation(); ev.stopImmediatePropagation?.();
    callbacks.onManualCameraStart?.();
    try { map.stop?.(); } catch (_) {}
    refreshOrbitGeom();
    orbitActive = true; activePointerId = ev.pointerId ?? null;
    lastPt = toCanvasPt(ev); inertiaSamples = []; pendingB = 0; pendingP = 0;
    canvasContainer?.classList?.add("is-orbiting");
    try { if (ev.pointerId !== undefined) canvasContainer?.setPointerCapture?.(ev.pointerId); } catch (_) {}
  };
  const onPointerMove = (ev) => {
    if (!orbitActive || (activePointerId !== null && ev.pointerId !== undefined && ev.pointerId !== activePointerId)) return;
    ev.preventDefault();
    const curPt = toCanvasPt(ev);
    const { bearingDelta, pitchDelta } = computeNativeOrbitDragDeltas(lastPt, curPt, cachedCenterPt);
    lastPt = curPt;
    if (!bearingDelta && !pitchDelta) return;
    const now = typeof performance !== "undefined" ? performance.now() : Date.now();
    inertiaSamples.push({ t: now, db: bearingDelta, dp: pitchDelta });
    while (inertiaSamples.length > 1 && now - inertiaSamples[0].t > 110) inertiaSamples.shift();
    pendingB += bearingDelta; pendingP += pitchDelta;
    if (typeof requestAnimationFrame === "function") { if (!orbitRaf) orbitRaf = requestAnimationFrame(flushOrbitFrame); }
    else flushOrbitFrame();
  };
  const endOrbit = (ev, allowInertia = true) => {
    if (!orbitActive || (ev && activePointerId !== null && ev.pointerId !== undefined && ev.pointerId !== activePointerId)) return;
    if (orbitRaf && typeof cancelAnimationFrame === "function") { cancelAnimationFrame(orbitRaf); orbitRaf = null; }
    if (allowInertia) flushOrbitFrame(); else { pendingB = 0; pendingP = 0; }
    orbitActive = false; canvasContainer?.classList?.remove("is-orbiting");
    try { if (activePointerId !== null) canvasContainer?.releasePointerCapture?.(activePointerId); } catch (_) {}
    activePointerId = null;
    if (allowInertia && inertiaSamples.length >= 2 && typeof map.easeTo === "function") {
      const now = typeof performance !== "undefined" ? performance.now() : Date.now();
      const recent = inertiaSamples.filter((s) => now - s.t <= 90);
      const last = recent[recent.length - 1], first = recent[0];
      const dt = last && first ? Math.max(16, last.t - first.t) : 0;
      if (last && now - last.t < 55 && dt >= 16) {
        let sumB = 0, sumP = 0;
        for (const s of recent) { sumB += s.db; sumP += s.dp; }
        const vB = sumB / dt, vP = sumP / dt;
        if (Math.abs(vB) > 0.06 || Math.abs(vP) > 0.04) {
          const maxPitch = typeof map.getMaxPitch === "function" ? Number(map.getMaxPitch()) || 80 : 80;
          const extraB = clamp(vB * 220, -42, 42), extraP = clamp(vP * 140, -14, 14);
          const dur = Math.round(clamp(260 + Math.abs(vB) * 180, 260, 560));
          map.easeTo({ bearing: map.getBearing() + extraB, pitch: clamp(map.getPitch() + extraP, 0, maxPitch), duration: dur, easing: (t) => (t >= 1 ? 1 : 1 - Math.pow(2, -7 * t)) });
        }
      }
    }
    inertiaSamples = [];
  };
  const onPointerUp = (ev) => endOrbit(ev, true);
  const onPointerCancel = (ev) => endOrbit(ev, false);
  const onWindowBlur = () => endOrbit(null, false);

  if (typeof window !== "undefined") {
    canvasContainer?.addEventListener?.("mousedown", onMouseDownCap, true);
    canvasContainer?.addEventListener?.("pointerdown", onPointerDown, true);
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerCancel);
    window.addEventListener("blur", onWindowBlur);
    cleanups.push(() => {
      if (orbitRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(orbitRaf);
      canvasContainer?.removeEventListener?.("mousedown", onMouseDownCap, true);
      canvasContainer?.removeEventListener?.("pointerdown", onPointerDown, true);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerCancel);
      window.removeEventListener("blur", onWindowBlur);
    });
  }

  const compassBtn = typeof document !== "undefined" ? document.getElementById("btn-ge-compass") : null;
  cleanups.push(bindCompassDialInteraction(compassBtn, map, { onManualStart: callbacks.onManualCameraStart }));
  const starfield = callbacks.disableStarfield
    ? { updateCamera() {}, setActive() {}, setLite() {}, destroy() {} }
    : callbacks.useInlineStarfieldGl
    ? { updateCamera() {}, setActive: (flag) => callbacks.getStarfieldLayer?.()?.setActive?.(flag), setLite: (flag) => callbacks.getStarfieldLayer?.()?.setLite?.(flag), destroy() {} }
    : attachCosmosStarfield(worldLayer, { liteMode: Boolean(callbacks.liteMode) });
  if (callbacks.useInlineStarfieldGl || callbacks.disableStarfield) worldLayer?.querySelector?.(".mc-cosmos-stars-canvas")?.remove?.();
  cleanups.push(() => starfield.destroy());

  // 4. 首次访问可关闭的操作提示（双向同步后端 ui_prefs.dismissed_hints + safeStorage 镜像，沙盒 iframe 永不复现！）
  let toastNode = null;
  const isDragHintDismissed = () =>
    Boolean(callbacks.isHintDismissed?.("drag_tilt_hint")) || safeStorageGet(ORBIT_HINT_STORAGE_KEY) === "1";

  if (worldLayer && !isDragHintDismissed() && !document.getElementById("ge-first-visit-hint")) {
    toastNode = document.createElement("div");
    toastNode.className = "mc-ge-orbit-toast"; toastNode.id = "ge-first-visit-hint"; toastNode.setAttribute("role", "status");
    const msg = document.createElement("span");
    msg.textContent = "右键或 Shift+拖动可 360° 旋转倾斜视角";
    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button"; dismissBtn.className = "mc-ge-orbit-toast-close"; dismissBtn.textContent = "知道了";
    dismissBtn.setAttribute("aria-label", "关闭视角操作提示");
    const closeX = document.createElement("button");
    closeX.type = "button"; closeX.className = "mc-ge-orbit-toast-x"; closeX.textContent = "×";
    closeX.setAttribute("aria-label", "关闭提示");
    const dismiss = () => {
      safeStorageSet(ORBIT_HINT_STORAGE_KEY, "1");
      toastNode?.remove();
      toastNode = null;
      callbacks.onDismissHint?.("drag_tilt_hint");
    };
    dismissBtn.addEventListener("click", dismiss);
    closeX.addEventListener("click", dismiss);
    cleanups.push(() => { dismissBtn.removeEventListener("click", dismiss); closeX.removeEventListener("click", dismiss); });
    toastNode.append(msg, dismissBtn, closeX);
    worldLayer.appendChild(toastNode);
  }

  const compassNeedle = typeof document !== "undefined" ? document.getElementById("ge-compass-needle") : null;
  const btnTilt = typeof document !== "undefined" ? document.getElementById("btn-toggle-3d-tilt") : null;
  const tiltLabel = typeof document !== "undefined" ? document.getElementById("btn-toggle-3d-tilt-label") : null;

  let lastShowCosmos = null;
  let lastTilted = null;
  let lastRoundedPitch = null;
  let lastRoundedBearing = null;
  let camRafId = null;

  const flushCameraUi = () => {
    camRafId = null;
    const z = map.getZoom(), bearing = map.getBearing(), pitch = map.getPitch();
    const center = map.getCenter?.() || { lng: 0, lat: 0 };
    const showCosmos = z <= 5.8;
    if (showCosmos !== lastShowCosmos) {
      lastShowCosmos = showCosmos;
      worldLayer?.classList?.toggle("is-globe-space", showCosmos);
      starfield.setActive(showCosmos);
    }
    if (showCosmos) {
      starfield.updateCamera({ lng: center.lng, lat: center.lat, bearing, pitch, zoom: z });
    }
    const rBearing = Math.round(bearing * 2) / 2;
    if (rBearing !== lastRoundedBearing) {
      lastRoundedBearing = rBearing;
      if (compassNeedle) compassNeedle.style.transform = `rotate(${(-bearing).toFixed(1)}deg)`;
      if (compassBtn) {
        const deg = ((Math.round(bearing) % 360) + 360) % 360;
        compassBtn.setAttribute("aria-label", `指南针（当前航向 ${deg}°），点击回正北方或拖动旋转`);
      }
    }
    const tilted = pitch > 8;
    const rPitch = Math.round(pitch);
    if (tilted !== lastTilted || rPitch !== lastRoundedPitch) {
      lastTilted = tilted; lastRoundedPitch = rPitch;
      btnTilt?.classList?.toggle("is-active", tilted);
      if (tiltLabel) tiltLabel.textContent = tilted ? `3D ${rPitch}°` : "2D 俯视";
    }
    callbacks.onCameraChange?.({ zoom: z, bearing, pitch });
  };

  const syncCameraUi = () => {
    // 合并同帧多次 move 事件至单次 rAF，彻底消除同步+rAF 双次调用 starfield.updateCamera
    if (camRafId === null && typeof requestAnimationFrame === "function") {
      camRafId = requestAnimationFrame(flushCameraUi);
    } else if (typeof requestAnimationFrame !== "function") {
      flushCameraUi();
    }
  };

  // MapLibre 任何 zoom/rotate/pitch 均触发 move 事件；单事件监听消除 4 倍重复开销！
  map.on("move", syncCameraUi);
  flushCameraUi();
  cleanups.push(() => {
    map.off("move", syncCameraUi);
    if (camRafId !== null && typeof cancelAnimationFrame === "function") cancelAnimationFrame(camRafId);
  });

  return {
    syncCameraUi: flushCameraUi,
    setLiteMode: (flag) => starfield.setLite(flag),
    setStarfieldActive: (flag) => { lastShowCosmos = null; starfield.setActive(flag); },
    syncHintVisibility: (dismissed) => {
      if (dismissed && toastNode) {
        toastNode.remove();
        toastNode = null;
      }
    },
    destroy() {
      for (const fn of cleanups) { try { fn(); } catch (_) {} }
      toastNode?.remove();
    },
  };
}

function rectsOverlapPadded(a, b, pad = 8) {
  return !(
    a.right + pad <= b.left ||
    b.right + pad <= a.left ||
    a.bottom + pad <= b.top ||
    b.bottom + pad <= a.top
  );
}

/**
 * 纯屏幕空间标记防碰撞 + `+N` 邻近城市聚合算法（可单测 · 零 DOM 依赖）：
 * - 按优先级（角色/用户钉 > 选中地标 > 地标数多者）依次占位；
 * - 碰撞的邻近城市自动折叠进最近的已显示城市并累计 `+N` 徽章，彻底消除欧洲/同区城市胶囊堆叠！
 */
export function resolveScreenSpaceMarkerCollisions(items = [], { occupiedRects = [], pad = 8, allowCluster = true } = {}) {
  const CELL = 160, MAX_CELLS = 64, grid = new Map(), globalObs = [];
  const finiteBox = (b) => Number.isFinite(b.left) && Number.isFinite(b.right) && Number.isFinite(b.top) && Number.isFinite(b.bottom);
  const addBox = (box) => {
    if (!box || Number.isNaN(box.left) || Number.isNaN(box.right) || Number.isNaN(box.top) || Number.isNaN(box.bottom)) return;
    if (!finiteBox(box)) { globalObs.push(box); return; }
    const x0 = Math.floor((box.left - pad) / CELL), x1 = Math.floor((box.right + pad) / CELL);
    const y0 = Math.floor((box.top - pad) / CELL), y1 = Math.floor((box.bottom + pad) / CELL);
    if ((x1 - x0 + 1) * (y1 - y0 + 1) > MAX_CELLS) { globalObs.push(box); return; }
    for (let cx = x0; cx <= x1; cx++) for (let cy = y0; cy <= y1; cy++) {
      const k = `${cx},${cy}`; let list = grid.get(k);
      if (!list) { list = []; grid.set(k, list); }
      list.push(box);
    }
  };
  for (const r of occupiedRects) addBox({ ...r, anchorIdx: -1 });
  const sorted = items.map((item, idx) => ({ ...item, _idx: idx })).sort((a, b) => (b.priority || 0) - (a.priority || 0));
  const visible = new Set(), clusters = new Map();
  for (const item of sorted) {
    if (!Number.isFinite(item?.x) || !Number.isFinite(item?.y)) continue;
    const w = Math.max(44, Number.isFinite(Number(item.width)) ? Number(item.width) : 74);
    const h = Math.max(22, Number.isFinite(Number(item.height)) ? Number(item.height) : 26);
    const rect = { left: item.x - w * 0.5, right: item.x + w * 0.5, top: item.y - h, bottom: item.y };
    let hitAnchor = -1, collided = false;
    const testList = (list) => {
      for (const p of list) if (rectsOverlapPadded(rect, p, pad)) { collided = true; if (p.anchorIdx >= 0 && hitAnchor < 0) hitAnchor = p.anchorIdx; return true; }
      return false;
    };
    if (!testList(globalObs)) {
      const x0 = Math.floor((rect.left - pad) / CELL), x1 = Math.floor((rect.right + pad) / CELL);
      const y0 = Math.floor((rect.top - pad) / CELL), y1 = Math.floor((rect.bottom + pad) / CELL);
      if ((x1 - x0 + 1) * (y1 - y0 + 1) > MAX_CELLS) { for (const b of grid.values()) if (testList(b)) break; }
      else { outer: for (let cx = x0; cx <= x1; cx++) for (let cy = y0; cy <= y1; cy++) { const b = grid.get(`${cx},${cy}`); if (b && testList(b)) break outer; } }
    }
    if (!collided) { visible.add(item._idx); addBox({ ...rect, anchorIdx: item._idx }); }
    else if (allowCluster && hitAnchor >= 0) { if (!clusters.has(hitAnchor)) clusters.set(hitAnchor, []); clusters.get(hitAnchor).push(item); }
  }
  return { visible, clusters };
}

export function applyZoomMarkerVisibility(map, landmarkEntries = [], cityEntries = [], opts = {}) {
  if (!map) return;
  const zoom = map.getZoom?.() ?? 12;
  const editMode = Boolean(opts.editMode);
  const showLandmarks = editMode ? zoom >= 3.5 : zoom >= 10.5;
  const canProject = typeof map.project === "function";
  const isMobile = opts.isMobile !== undefined
    ? Boolean(opts.isMobile)
    : Boolean(
        typeof window !== "undefined" &&
        ((Number(window.innerWidth) > 0 && Number(window.innerWidth) <= 768) ||
          typeof document !== "undefined" &&
          (document.documentElement?.classList?.contains?.("mc-mobile-ui") || document.documentElement?.dataset?.embed === "android"))
      );

  const occupied = canProject && isMobile ? mobileMarkerObstacles(map, opts.roleMarker) : [];
  if (canProject) {
    const pushPinnedBox = (marker, w, h, anchorCenter = false) => {
      const ll = marker?.getLngLat?.();
      if (!ll || !Number.isFinite(ll.lng) || !Number.isFinite(ll.lat)) return;
      const pt = map.project([ll.lng, ll.lat]);
      if (!pt || !Number.isFinite(pt.x)) return;
      occupied.push(
        anchorCenter
          ? { left: pt.x - w * 0.5, right: pt.x + w * 0.5, top: pt.y - h * 0.5, bottom: pt.y + h * 0.5 }
          : { left: pt.x - w * 0.5, right: pt.x + w * 0.5, top: pt.y - h, bottom: pt.y }
      );
    };
    pushPinnedBox(opts.roleMarker, isMobile ? 156 : 144, isMobile ? 104 : 88, false);
    pushPinnedBox(opts.userMarker, isMobile ? 72 : 60, isMobile ? 72 : 60, true);
  }

  // 1. 地标图钉（街道级显示 + 屏幕空间去重 + 隐藏真退队释放投影队列）
  if (!showLandmarks) {
    for (const item of landmarkEntries) {
      item?.el?.classList?.add("is-zoom-hidden");
      item?.el?.classList?.remove("is-collision-hidden");
      syncMarkerAttachment(map, item, false);
    }
  } else if (editMode) {
    for (const item of landmarkEntries) {
      item?.el?.classList?.remove("is-zoom-hidden", "is-collision-hidden");
      syncMarkerAttachment(map, item, true);
    }
  } else if (canProject && landmarkEntries.length > 0) {
    const projected = landmarkEntries.map((item) => {
      const ll = item?.marker?.getLngLat?.();
      const pt = ll ? map.project([ll.lng, ll.lat]) : { x: -9999, y: -9999 };
      const shownText = String(item?.pinEl?.textContent || item?.place?.name || "");
      const isSelected = Boolean(opts.selectedPlaceId && item?.place?.place_id === opts.selectedPlaceId);
      const isHome = Boolean(item?.place?.indoor_space_id);
      return {
        x: pt.x, y: pt.y,
        width: clamp(shownText.length * (isMobile ? 22 : 12) + (isMobile ? 28 : 30), isMobile ? 76 : 64, isMobile ? 156 : 164),
        height: isMobile ? 44 : 28,
        priority: (isSelected ? 1000 : 0) + (isHome ? 200 : 0) + (item?.place?.fog_state === "visited" ? 50 : 0),
      };
    });
    const { visible } = resolveScreenSpaceMarkerCollisions(projected, {
      occupiedRects: occupied, pad: isMobile ? 14 : 8, allowCluster: false,
    });
    landmarkEntries.forEach((item, idx) => {
      const isVis = visible.has(idx);
      item?.el?.classList?.remove("is-zoom-hidden");
      item?.el?.classList?.toggle("is-collision-hidden", !isVis);
      syncMarkerAttachment(map, item, isVis);
    });
  } else {
    for (const item of landmarkEntries) {
      item?.el?.classList?.remove("is-zoom-hidden", "is-collision-hidden");
      syncMarkerAttachment(map, item, true);
    }
  }

  // 2. 城市胶囊（球面/区域级显示 + 屏幕空间防碰撞与 +N 邻近城市聚合 + 隐藏真退队）
  if (showLandmarks) {
    for (const item of cityEntries) {
      item?.el?.classList?.add("is-zoom-hidden");
      item?.el?.classList?.remove("is-collision-hidden");
      syncMarkerAttachment(map, item, false);
    }
  } else if (canProject && cityEntries.length > 0) {
    const projected = cityEntries.map((item) => {
      const ll = item?.marker?.getLngLat?.();
      const pt = ll ? map.project([ll.lng, ll.lat]) : { x: -9999, y: -9999 };
      const name = String(item?.city || item?.pillEl?.dataset?.baseCity || item?.pillEl?.textContent || "");
      return {
        x: pt.x, y: pt.y,
        width: clamp(name.length * 12 + 44, 66, 164), height: isMobile ? 32 : 28,
        priority: (Number(item?.count) || 1) * 10,
        city: name,
      };
    });
    const { visible, clusters } = resolveScreenSpaceMarkerCollisions(projected, {
      occupiedRects: occupied, pad: isMobile ? 16 : 10, allowCluster: true,
    });
    cityEntries.forEach((item, idx) => {
      item?.el?.classList?.remove("is-zoom-hidden");
      const isVis = visible.has(idx);
      item?.el?.classList?.toggle("is-collision-hidden", !isVis);
      syncMarkerAttachment(map, item, isVis);
      const pill = item?.pillEl || item?.el?.querySelector?.(".mc-ml-city-pill");
      if (pill) {
        const baseCity = item?.city || pill.dataset.baseCity || pill.textContent || "";
        if (!pill.dataset.baseCity) pill.dataset.baseCity = baseCity;
        const folded = clusters.get(idx) || [];
        if (isVis && folded.length > 0) {
          const allNames = [baseCity, ...folded.map((f) => f.city).filter(Boolean)].join("、");
          pill.textContent = `${baseCity} +${folded.length}`;
          pill.dataset.clusterCount = String(folded.length);
          pill.classList.add("is-clustered");
          pill.title = `聚合区域（${allNames}）· 点击拉近展开`;
        } else {
          pill.textContent = baseCity;
          delete pill.dataset.clusterCount;
          pill.classList.remove("is-clustered");
          pill.title = `抛物线飞往 ${baseCity}${item?.count ? `（${item.count} 处地标）` : ""}`;
        }
      }
    });
  } else {
    for (const item of cityEntries) {
      item?.el?.classList?.remove("is-zoom-hidden", "is-collision-hidden");
      syncMarkerAttachment(map, item, true);
    }
  }

  // 3. 照片栈缩放分级与退队管理（z < 6.5 退队 / 6.5..15.0 微圆点 / z >= 15.0 实体相片栈）
  applyPhotoStackZoomVisibility(map, zoom, opts.photoEntries);
}
