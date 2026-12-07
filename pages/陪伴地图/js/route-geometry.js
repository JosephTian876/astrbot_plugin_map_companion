/**
 * 陪伴地图 v3.4.0 · 路线几何与方向指南辅助引擎 (route-geometry.js)
 * ----------------------------------------------------------------------------
 * Clean-room MIT geodesic / polyline helper (~2 KB, 0 外部依赖):
 * 1. Turf `along` 风格的累积测地距离插值 `samplePolylineAlong` + 精确道路切线方位角；
 * 2. 地面/铁路通勤实时进度拆分 `splitPolylineByProgress` ->
 *    `traversed` (`[0..progress]` 已走过实线发光段) + `remaining` (`[progress..1]` 前方虚线预览段)；
 * 3. 街道缩放 (zoom >= 9.0) 用户↔伙伴连续指向射线与罗盘徽标计算 (`computeInitialBearingDeg` /
 *    `bearingToCompassArrow` / `buildTetherGreatCircleCoords` / `computeStreetTetherBadge`).
 */

const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;
const EARTH_RADIUS_KM = 6371.0088;

export const GROUND_TRANSIT_MODES = Object.freeze(
  new Set(["walk", "bike", "car", "taxi", "bus", "tram", "subway", "rail"])
);

const COMPASS_ARROWS = Object.freeze(["↑", "↗", "→", "↘", "↓", "↙", "←", "↖"]);

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function isGroundTransitMode(mode) {
  return GROUND_TRANSIT_MODES.has(String(mode || "").trim().toLowerCase());
}

export function haversineKmGeo(lat1, lng1, lat2, lng2) {
  const dLat = (lat2 - lat1) * DEG2RAD;
  const dLng = (lng2 - lng1) * DEG2RAD;
  const a =
    Math.sin(dLat * 0.5) ** 2 +
    Math.cos(lat1 * DEG2RAD) * Math.cos(lat2 * DEG2RAD) * Math.sin(dLng * 0.5) ** 2;
  return EARTH_RADIUS_KM * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

export function lngLatToMerc01(lng, lat) {
  const x = (Number(lng) + 180) / 360;
  const cLat = clamp(Number(lat), -85.051129, 85.051129);
  const sinLat = Math.sin(cLat * DEG2RAD);
  const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
  return [x, clamp(y, 0, 1)];
}

/**
 * 球面初始方位角 `initial_bearing_deg` ∈ [0, 360)（0°=正北，90°=正东，180°=正南，270°=正西）。
 */
export function computeInitialBearingDeg(fromLat, fromLng, toLat, toLng) {
  const p1 = Number(fromLat) * DEG2RAD;
  const p2 = Number(toLat) * DEG2RAD;
  const dL = (Number(toLng) - Number(fromLng)) * DEG2RAD;
  const y = Math.sin(dL) * Math.cos(p2);
  const x = Math.cos(p1) * Math.sin(p2) - Math.sin(p1) * Math.cos(p2) * Math.cos(dL);
  return ((Math.atan2(y, x) * RAD2DEG) % 360 + 360) % 360;
}

/**
 * 将方位角（减去地图当前旋转角 mapBearingDeg）映射为 8 方向简洁罗盘箭头。
 */
export function bearingToCompassArrow(bearingDeg, mapBearingDeg = 0) {
  const rel = (((Number(bearingDeg) - Number(mapBearingDeg || 0)) % 360) + 360) % 360;
  const idx = Math.round(rel / 45) % 8;
  return COMPASS_ARROWS[idx] || "↑";
}

/**
 * 沿球面初始方位角向前推算指定公里数的目标点 `[lng, lat]`。
 */
export function projectGeodesicDestination(lat, lng, bearingDeg, distanceKm) {
  const ang = Math.max(0, Number(distanceKm) || 0) / EARTH_RADIUS_KM;
  const brng = Number(bearingDeg) * DEG2RAD;
  const p1 = Number(lat) * DEG2RAD;
  const l1 = Number(lng) * DEG2RAD;
  const sinP2 = Math.sin(p1) * Math.cos(ang) + Math.cos(p1) * Math.sin(ang) * Math.cos(brng);
  const p2 = Math.asin(clamp(sinP2, -1, 1));
  const l2 =
    l1 +
    Math.atan2(
      Math.sin(brng) * Math.sin(ang) * Math.cos(p1),
      Math.cos(ang) - Math.sin(p1) * Math.sin(p2)
    );
  const outLng = (((l2 * RAD2DEG) + 540) % 360) - 180;
  return [Number(outLng.toFixed(6)), Number((p2 * RAD2DEG).toFixed(6))];
}

/**
 * 构建高精度用户↔伙伴大圆连线（在两端 150m / 500m / 2km / 8km / 30km 加密采样），
 * 确保在 200m 街道视角下射线精准沿 `initial_bearing_deg` 射出，零墨卡托弦偏！
 */
export function buildTetherGreatCircleCoords(fromLat, fromLng, toLat, toLng, greatCircleFn = null) {
  const totalKm = haversineKmGeo(fromLat, fromLng, toLat, toLng);
  if (!Number.isFinite(totalKm) || totalKm < 0.005) {
    return [[Number(fromLng), Number(fromLat)], [Number(toLng), Number(toLat)]];
  }
  const base =
    typeof greatCircleFn === "function"
      ? greatCircleFn(fromLat, fromLng, toLat, toLng, 64)
      : [[Number(fromLng), Number(fromLat)], [Number(toLng), Number(toLat)]];
  if (totalKm <= 25) return base;

  const startBrng = computeInitialBearingDeg(fromLat, fromLng, toLat, toLng);
  const endBackBrng = computeInitialBearingDeg(toLat, toLng, fromLat, fromLng);
  const localStops = [0.15, 0.5, 2.0, 8.0, 30.0].filter((d) => d < totalKm * 0.25);

  const head = [[Number(fromLng), Number(fromLat)]];
  for (const d of localStops) head.push(projectGeodesicDestination(fromLat, fromLng, startBrng, d));

  const tail = [];
  for (const d of [...localStops].reverse()) tail.push(projectGeodesicDestination(toLat, toLng, endBackBrng, d));
  tail.push([Number(toLng), Number(toLat)]);

  const mid = base.slice(1, -1).filter(([lng, lat]) => {
    const d0 = haversineKmGeo(fromLat, fromLng, lat, lng);
    const d1 = haversineKmGeo(toLat, toLng, lat, lng);
    const minCut = localStops.length ? localStops[localStops.length - 1] * 1.05 : 0;
    return d0 > minCut && d1 > minCut;
  });

  return [...head, ...mid, ...tail];
}

/**
 * 将后端 `[lat, lng]`（或 `{lat, lng}`）路径点数组规范化为 GeoJSON `[lng, lat]` 坐标列。
 */
export function normalizeWaypointsLngLat(waypoints) {
  if (!Array.isArray(waypoints) || waypoints.length < 2) return [];
  const out = [];
  for (const raw of waypoints) {
    let lat = NaN;
    let lng = NaN;
    if (Array.isArray(raw) && raw.length >= 2) {
      lat = Number(raw[0]);
      lng = Number(raw[1]);
    } else if (raw && typeof raw === "object") {
      lat = Number(raw.lat ?? raw.latitude);
      lng = Number(raw.lng ?? raw.longitude);
    }
    if (!Number.isFinite(lat) || !Number.isFinite(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) {
      continue;
    }
    const prev = out[out.length - 1];
    if (prev && Math.abs(prev[0] - lng) < 1e-7 && Math.abs(prev[1] - lat) < 1e-7) continue;
    out.push([Number(lng.toFixed(6)), Number(lat.toFixed(6))]);
  }
  return out.length >= 2 ? out : [];
}

/**
 * 计算折线各顶点的累积测地公里数。
 */
export function computeCumulativeDistancesKm(coordsLngLat) {
  const n = Array.isArray(coordsLngLat) ? coordsLngLat.length : 0;
  if (n === 0) return [];
  const cum = new Array(n);
  cum[0] = 0;
  for (let i = 1; i < n; i += 1) {
    const [lng0, lat0] = coordsLngLat[i - 1];
    const [lng1, lat1] = coordsLngLat[i];
    cum[i] = cum[i - 1] + haversineKmGeo(lat0, lng0, lat1, lng1);
  }
  return cum;
}

/**
 * Turf `along` 风格折线距离插值：返回 `progress ∈ [0, 1]` 处的精确坐标、道路切线方位角与墨卡托切向量。
 */
export function samplePolylineAlong(coordsLngLat, progress = 0) {
  if (!Array.isArray(coordsLngLat) || coordsLngLat.length < 2) return null;
  const t = clamp(Number(progress) || 0, 0, 1);
  const cum = computeCumulativeDistancesKm(coordsLngLat);
  const totalKm = cum[cum.length - 1] || 0;
  const targetKm = totalKm * t;

  let segIdx = 0;
  if (totalKm <= 1e-9) {
    segIdx = Math.min(coordsLngLat.length - 2, Math.floor(t * (coordsLngLat.length - 1)));
  } else {
    while (segIdx < coordsLngLat.length - 2 && cum[segIdx + 1] < targetKm) segIdx += 1;
  }

  const a = coordsLngLat[segIdx];
  const b = coordsLngLat[segIdx + 1];
  const segLen = Math.max(1e-9, cum[segIdx + 1] - cum[segIdx]);
  const localT = totalKm <= 1e-9 ? t : clamp((targetKm - cum[segIdx]) / segLen, 0, 1);

  const lng = a[0] + (b[0] - a[0]) * localT;
  const lat = a[1] + (b[1] - a[1]) * localT;
  const bearingDeg = computeInitialBearingDeg(a[1], a[0], b[1], b[0]);
  const [mx0, my0] = lngLatToMerc01(a[0], a[1]);
  const [mx1, my1] = lngLatToMerc01(b[0], b[1]);
  const [mx, my] = lngLatToMerc01(lng, lat);
  let dx = mx1 - mx0;
  if (dx > 0.5) dx -= 1;
  if (dx < -0.5) dx += 1;
  const dy = my1 - my0;
  const tanLen = Math.hypot(dx, dy) || 1;

  return {
    lng,
    lat,
    mercX: mx,
    mercY: my,
    tanMercX: dx / tanLen,
    tanMercY: dy / tanLen,
    bearingDeg,
    segmentIndex: segIdx,
    distanceKm: targetKm,
    totalKm,
  };
}

/**
 * 将真实街道/铁路折线按进度 `progress ∈ [0, 1]` 精准拆分为：
 * - `traversed`: `[0..progress]` 已走过实线发光段
 * - `remaining`: `[progress..1]` 前方虚线预览段
 */
export function splitPolylineByProgress(coordsLngLat, progress = 0) {
  if (!Array.isArray(coordsLngLat) || coordsLngLat.length < 2) {
    return { traversed: [], remaining: [], point: null };
  }
  const t = clamp(Number(progress) || 0, 0, 1);
  const sample = samplePolylineAlong(coordsLngLat, t);
  if (!sample) return { traversed: [], remaining: [], point: null };
  const splitCoord = [Number(sample.lng.toFixed(6)), Number(sample.lat.toFixed(6))];

  if (t <= 1e-6) {
    return { traversed: [], remaining: coordsLngLat.map((c) => [...c]), point: sample };
  }
  if (t >= 1 - 1e-6) {
    return { traversed: coordsLngLat.map((c) => [...c]), remaining: [], point: sample };
  }

  const traversed = coordsLngLat.slice(0, sample.segmentIndex + 1).map((c) => [...c]);
  const lastTr = traversed[traversed.length - 1];
  if (!lastTr || Math.abs(lastTr[0] - splitCoord[0]) > 1e-7 || Math.abs(lastTr[1] - splitCoord[1]) > 1e-7) {
    traversed.push(splitCoord);
  }

  const remaining = [splitCoord];
  for (let i = sample.segmentIndex + 1; i < coordsLngLat.length; i += 1) {
    const cur = coordsLngLat[i];
    const prev = remaining[remaining.length - 1];
    if (Math.abs(prev[0] - cur[0]) > 1e-7 || Math.abs(prev[1] - cur[1]) > 1e-7) {
      remaining.push([...cur]);
    }
  }
  return {
    traversed: traversed.length >= 2 ? traversed : [],
    remaining: remaining.length >= 2 ? remaining : [],
    point: sample,
  };
}

/**
 * 计算街道级 (zoom >= 9.0) 连续用户↔伙伴指向罗盘徽标数据（纯函数，便于测试与零重排渲染）。
 */
export function computeStreetTetherBadge({
  distanceArc,
  mapCenter = null,
  zoom = 2,
  mapBearing = 0,
  roleName = "伙伴",
  showTrails = true,
  isGroup = false,
} = {}) {
  if (isGroup || !showTrails || !distanceArc || Number(zoom) < 9.0) return null;
  const uLat = Number(distanceArc.user_lat ?? distanceArc.from_lat);
  const uLng = Number(distanceArc.user_lng ?? distanceArc.from_lng);
  const tLat = Number(distanceArc.target_lat ?? distanceArc.to_lat);
  const tLng = Number(distanceArc.target_lng ?? distanceArc.to_lng);
  if (![uLat, uLng, tLat, tLng].every(Number.isFinite)) return null;

  const distKm = Number.isFinite(Number(distanceArc.distance_km))
    ? Number(distanceArc.distance_km)
    : haversineKmGeo(uLat, uLng, tLat, tLng);
  if (distKm < 0.8) return null;

  const cLat = Number(mapCenter?.lat);
  const cLng = Number(mapCenter?.lng);
  const dToUser = Number.isFinite(cLat) && Number.isFinite(cLng) ? haversineKmGeo(cLat, cLng, uLat, uLng) : 0;
  const dToTarget = Number.isFinite(cLat) && Number.isFinite(cLng) ? haversineKmGeo(cLat, cLng, tLat, tLng) : Infinity;

  const pointingToRole = dToUser <= dToTarget;
  const originLat = pointingToRole ? uLat : tLat;
  const originLng = pointingToRole ? uLng : tLng;
  const destLat = pointingToRole ? tLat : uLat;
  const destLng = pointingToRole ? tLng : uLng;
  const initialBearingDeg = computeInitialBearingDeg(originLat, originLng, destLat, destLng);
  const arrow = bearingToCompassArrow(initialBearingDeg, mapBearing);
  const destLabel = pointingToRole
    ? String(distanceArc.target_city || roleName || "伙伴").trim()
    : String(distanceArc.user_city || distanceArc.user_label || "你的城市").trim();
  const distText =
    distKm >= 100
      ? `${Math.round(distKm).toLocaleString("en-US")} km`
      : distKm >= 1
      ? `${distKm.toFixed(1)} km`
      : `${Math.round(distKm * 1000)} m`;

  return {
    visible: true,
    pointingToRole,
    initialBearingDeg: Number(initialBearingDeg.toFixed(1)),
    relativeBearingDeg: Number((((initialBearingDeg - Number(mapBearing || 0)) % 360) + 360) % 360),
    arrow,
    destLabel,
    distanceKm: distKm,
    distText,
    label: `${arrow} ${destLabel} · ${distText}`,
    targetLat: destLat,
    targetLng: destLng,
  };
}

/**
 * 计算贴地街道/铁路载具在真实折线上的位姿、道路切线方位角与贴地尾迹（peakM=0, pitchDeg=0）。
 */
export function computeGroundPolylineVehiclePose(
  vehicle,
  waypointsLngLat,
  { kind = "sedan", kindCode = 3, progress = 0, distKm = 1, sampleElevation = null, contrailSteps = 10, moving = false } = {}
) {
  const pt = samplePolylineAlong(waypointsLngLat, progress);
  if (!pt) return null;
  let baseElevM = 0;
  if (typeof sampleElevation === "function") {
    try {
      const e = Number(sampleElevation(pt.lng, pt.lat));
      if (Number.isFinite(e)) baseElevM = clamp(e, -450, 9000);
    } catch (_) {}
  }
  const trailSpan = kind === "hsr" ? 0.12 : 0.08;
  const tStart = Math.max(0, progress - trailSpan);
  const steps = Math.max(2, Math.min(16, Number(contrailSteps) || 10));
  const contrail = [];
  for (let i = 0; i <= steps; i += 1) {
    const frac = i / steps;
    const tu = tStart + (progress - tStart) * frac;
    const sp = samplePolylineAlong(waypointsLngLat, tu) || pt;
    contrail.push({
      t: tu, frac, lat: sp.lat, lng: sp.lng, mercX: sp.mercX, mercY: sp.mercY,
      tanMercX: sp.tanMercX, tanMercY: sp.tanMercY, lift: 0, liftDeriv: 0, baseElevM,
    });
  }
  return {
    id: String(vehicle?.id || "transit_vehicle"), kind, kindCode,
    mode: String(vehicle?.mode || kind), progress,
    lat: pt.lat, lng: pt.lng, mercX: pt.mercX, mercY: pt.mercY,
    tanMercX: pt.tanMercX, tanMercY: pt.tanMercY, bearingDeg: pt.bearingDeg, pitchDeg: 0,
    distKm: pt.totalKm > 0.01 ? pt.totalKm : distKm,
    peakM: 0, effPeakM: 0, baseElevM, lift: 0, liftDeriv: 0, elevM: baseElevM + 2.0, dElevDt: 0,
    isUser: Boolean(vehicle?.isUser), groundFollowing: true, moving, contrail,
  };
}

/**
 * 同步地面/铁路通勤的「已走过实线发光段」与「前方虚线预览段」GeoJSON 数据源。
 */
export function syncGroundTransitSplitSources(mapRef, vehicles = [], poses = []) {
  if (!mapRef || !Array.isArray(vehicles) || !vehicles.length) return;
  const idx = vehicles.findIndex(
    (v) => v && !v.isUser && v.groundFollowing && Array.isArray(v.waypointsLngLat) && v.waypointsLngLat.length >= 2
  );
  if (idx < 0 || !poses[idx]) return;
  const gv = vehicles[idx];
  const split = splitPolylineByProgress(gv.waypointsLngLat, poses[idx].progress);
  mapRef.getSource?.("mc-transit-traversed")?.setData?.({
    type: "FeatureCollection",
    features: split.traversed.length >= 2 ? [{ type: "Feature", properties: { mode: gv.mode }, geometry: { type: "LineString", coordinates: split.traversed } }] : [],
  });
  mapRef.getSource?.("mc-transit-remaining")?.setData?.({
    type: "FeatureCollection",
    features: split.remaining.length >= 2 ? [{ type: "Feature", properties: { mode: gv.mode }, geometry: { type: "LineString", coordinates: split.remaining } }] : [],
  });
}

// ==================== 按需导航路线过滤、纯净轨迹门控与方向箭头 ====================

const OWNER_ACTIVE_TRAVEL_PHASES = Object.freeze(
  new Set([
    "commuting",
    "departed",
    "airport",
    "arrived_airport",
    "in_flight",
    "flight_offline",
    "in_transit",
    "boarding",
  ])
);

const OWNER_ACTIVE_MOTION_STATES = Object.freeze(
  new Set(["walking", "cycling", "driving", "transit", "commuting", "in_transit"])
);

const OWNER_IDLE_PHASES = Object.freeze(
  new Set(["idle", "stationary", "arrived", "arrived_home", "arrived_destination", "staying"])
);

const NAV_MODE_LABELS = Object.freeze({
  walk: "步行",
  bike: "骑行",
  car: "驾车",
  taxi: "打车",
  bus: "公交",
  tram: "电车",
  subway: "地铁",
  rail: "铁路",
  ferry: "渡轮",
  flight: "航班",
});

/**
 * 伙伴当前是否处于在途/通勤状态。
 */
export function isCompanionTravelling(snap) {
  if (!snap || typeof snap !== "object") return false;
  if (snap.transit && snap.transit.active !== false) return true;
  const status = String(snap.status || "").trim().toLowerCase();
  return status === "commuting" || status === "in_transit";
}

/**
 * 判断一条预设路线边是否应当按需渲染：
 * 默认全部隐藏，仅当悬停、选中关联地标、或正在执行该活跃通勤边时显示。
 */
export function isEdgeOnDemandVisible(
  edge,
  { hoveredRouteKey = null, selectedPlaceId = null, snap = null, travelling = null } = {}
) {
  if (!edge || typeof edge !== "object") {
    return { visible: false, highlighted: false, isActiveTransit: false, matchesHover: false, matchesSelect: false };
  }
  const hoverKey = String(hoveredRouteKey || "").trim();
  const selectedId = String(selectedPlaceId || "").trim();
  const isTrav = travelling === null ? isCompanionTravelling(snap) : Boolean(travelling);

  const fromId = String(edge.from_place_id || "");
  const toId = String(edge.to_place_id || "");
  const edgeId = String(edge.edge_id || "");

  const matchesHover =
    Boolean(hoverKey) &&
    ((edgeId && hoverKey === edgeId) ||
      hoverKey === toId ||
      hoverKey === fromId ||
      hoverKey === `${fromId}->${toId}` ||
      hoverKey === `${toId}->${fromId}`);

  const matchesSelect = Boolean(selectedId) && (selectedId === toId || selectedId === fromId);

  const tr = isTrav ? snap?.transit : null;
  const trEdgeId = String(tr?.edge_id || "");
  const trFrom = String(tr?.from_place_id || "");
  const trTo = String(tr?.to_place_id || "");
  const matchesActiveTransit = Boolean(
    isTrav &&
      tr &&
      ((trEdgeId && edgeId && trEdgeId === edgeId) ||
        (trFrom &&
          trTo &&
          ((fromId === trFrom && toId === trTo) || (fromId === trTo && toId === trFrom))))
  );

  const visible = matchesHover || matchesSelect || matchesActiveTransit;
  return {
    visible,
    highlighted: matchesHover || matchesSelect || matchesActiveTransit,
    isActiveTransit: matchesActiveTransit,
    matchesHover,
    matchesSelect,
  };
}

/**
 * 用户↔伙伴跨城距离弧按需门控：仅悬停 `__distance_arc__` 或在途通勤时显示。
 */
export function isDistanceArcVisible({ hoveredRouteKey = null, snap = null, travelling = null } = {}) {
  const hoverKey = String(hoveredRouteKey || "").trim();
  if (hoverKey === "__distance_arc__") return true;
  return travelling === null ? isCompanionTravelling(snap) : Boolean(travelling);
}

/**
 * 主人手机实时轨迹是否处于真实出行态（静息/居家漂移严格过滤）。
 */
export function isOwnerUserTravelling(travel) {
  if (!travel || typeof travel !== "object") return false;
  const phase = String(travel.current_phase || travel.phase || "").trim().toLowerCase();
  if (OWNER_ACTIVE_TRAVEL_PHASES.has(phase)) return true;
  const planStatus = String(travel.trip_plan?.status || "").trim().toLowerCase();
  if (planStatus === "boarding" || planStatus === "in_transit") return true;
  const motion = String(travel.motion_state || "").trim().toLowerCase();
  if (travel.active === true && motion !== "stationary" && motion !== "idle") return true;
  if (OWNER_ACTIVE_MOTION_STATES.has(motion) && !OWNER_IDLE_PHASES.has(phase)) return true;
  return false;
}

/**
 * 计算 GeoJSON `[lng, lat]` 折线的外接球面直径（单位：米），用于滤除室内静止漂移点云。
 */
export function computePolylineBoundingDiameterMeters(coordsLngLat) {
  if (!Array.isArray(coordsLngLat) || coordsLngLat.length < 2) return 0;
  let minLat = Infinity;
  let maxLat = -Infinity;
  let minLng = Infinity;
  let maxLng = -Infinity;
  let count = 0;
  for (const pt of coordsLngLat) {
    if (!Array.isArray(pt) || pt.length < 2) continue;
    const lng = Number(pt[0]);
    const lat = Number(pt[1]);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
    if (lat < minLat) minLat = lat;
    if (lat > maxLat) maxLat = lat;
    if (lng < minLng) minLng = lng;
    if (lng > maxLng) maxLng = lng;
    count += 1;
  }
  if (count < 2) return 0;
  return haversineKmGeo(minLat, minLng, maxLat, maxLng) * 1000;
}

/**
 * 为导航路线生成纯矢量方向 V 形箭头 GeoJSON（零字体/零雪碧图依赖，适配全部底图与离线样式）。
 */
export function buildRouteDirectionChevronsGeoJson(linesLngLat = [], { maxChevronsPerLine = 4 } = {}) {
  const features = [];
  for (const coords of Array.isArray(linesLngLat) ? linesLngLat : []) {
    if (!Array.isArray(coords) || coords.length < 2) continue;
    const cum = computeCumulativeDistancesKm(coords);
    const totalKm = cum[cum.length - 1] || 0;
    if (totalKm < 0.04) continue;
    const count = totalKm < 0.5 ? 1 : totalKm < 3 ? 2 : Math.min(maxChevronsPerLine, Math.max(2, Math.floor(totalKm / 2.5)));
    const wingKm = clamp(totalKm * 0.032, 0.012, 18);
    for (let i = 1; i <= count; i += 1) {
      const frac = i / (count + 1);
      const sample = samplePolylineAlong(coords, frac);
      if (!sample) continue;
      const leftWing = projectGeodesicDestination(sample.lat, sample.lng, (sample.bearingDeg + 148) % 360, wingKm);
      const rightWing = projectGeodesicDestination(sample.lat, sample.lng, (sample.bearingDeg + 212) % 360, wingKm);
      features.push({
        type: "Feature",
        properties: { kind: "nav_chevron", bearing: Number(sample.bearingDeg.toFixed(1)) },
        geometry: {
          type: "LineString",
          coordinates: [leftWing, [Number(sample.lng.toFixed(6)), Number(sample.lat.toFixed(6))], rightWing],
        },
      });
    }
  }
  return { type: "FeatureCollection", features };
}

/**
 * 计算活跃通勤或选中/悬停预渲染路线的轻玻璃 ETA 导航胶囊数据（静息无选中时返回 null）。
 */
export function buildActiveRouteNavPillData(state, { hoveredRouteKey = null, placeMap = null } = {}) {
  if (!state || state.showTrails === false) return null;
  const snap = state.scene_snapshot || null;
  const places = Array.isArray(state.places) ? state.places : [];
  const pMap = placeMap instanceof Map ? placeMap : new Map(places.map((p) => [p.place_id, p]));
  const edges = Array.isArray(state.edges) ? state.edges : [];
  const travelling = isCompanionTravelling(snap);

  if (travelling && snap?.transit) {
    const tr = snap.transit;
    const modeKey = String(tr.mode || "walk").trim().toLowerCase();
    const modeLabel = NAV_MODE_LABELS[modeKey] || "通行";
    const fromPlace = pMap.get(tr.from_place_id);
    const toPlace = pMap.get(tr.to_place_id);
    const destName = String(tr.to_place_name || toPlace?.name || snap.place_name || "目的地").replace(/\s*\([^)]*\)/g, "").trim();
    const progress = clamp(Number(tr.progress) || 0, 0, 1);
    const totalMin = Number(tr.duration_min ?? tr.total_minutes ?? 0);
    const remMinRaw = Number.isFinite(Number(tr.remaining_min))
      ? Number(tr.remaining_min)
      : totalMin > 0
        ? Math.max(1, Math.round(totalMin * (1 - progress)))
        : null;
    const etaText = String(tr.eta_label || "").trim() || (remMinRaw !== null ? `约 ${remMinRaw} 分钟` : `${Math.round(progress * 100)}%`);
    const curLat = Number(tr.current_lat ?? snap.latitude ?? fromPlace?.lat);
    const curLng = Number(tr.current_lng ?? snap.longitude ?? fromPlace?.lng);
    const toLat = Number(tr.to_lat ?? toPlace?.lat);
    const toLng = Number(tr.to_lng ?? toPlace?.lng);
    const arrow =
      [curLat, curLng, toLat, toLng].every(Number.isFinite)
        ? bearingToCompassArrow(computeInitialBearingDeg(curLat, curLng, toLat, toLng), 0)
        : "→";
    const distKm = Number.isFinite(Number(tr.distance_km))
      ? Number(tr.distance_km)
      : [curLat, curLng, toLat, toLng].every(Number.isFinite)
        ? haversineKmGeo(curLat, curLng, toLat, toLng)
        : null;
    const distText =
      distKm !== null && distKm >= 0.05
        ? distKm >= 100
          ? `${Math.round(distKm).toLocaleString("en-US")} km`
          : distKm >= 1
            ? `${distKm.toFixed(1)} km`
            : `${Math.round(distKm * 1000)} m`
        : "";
    return {
      kind: "transit",
      mode: modeKey,
      modeLabel,
      arrow,
      title: `${arrow} 前往 ${destName}`,
      meta: [modeLabel, etaText, distText].filter(Boolean).join(" · "),
      progressPct: Math.round(progress * 100),
      targetLat: Number.isFinite(toLat) ? toLat : null,
      targetLng: Number.isFinite(toLng) ? toLng : null,
    };
  }

  const hoverKey = String(hoveredRouteKey || "").trim();
  const selectedId = String(state.selectedPlaceId || "").trim();
  if (!hoverKey && !selectedId) return null;

  const curPlaceId = String(snap?.place_id || "");
  let chosen = null;
  for (const edge of edges) {
    const vis = isEdgeOnDemandVisible(edge, { hoveredRouteKey: hoverKey, selectedPlaceId: selectedId, snap, travelling: false });
    if (!vis.visible) continue;
    if (vis.matchesHover) {
      chosen = edge;
      break;
    }
    if (!chosen || edge.from_place_id === curPlaceId || edge.to_place_id === curPlaceId) {
      chosen = edge;
    }
  }
  if (!chosen) return null;

  const a = pMap.get(chosen.from_place_id);
  const b = pMap.get(chosen.to_place_id);
  if (!a || !b) return null;
  const reverse = curPlaceId && chosen.to_place_id === curPlaceId && chosen.from_place_id !== curPlaceId;
  const origin = reverse ? b : a;
  const dest = reverse ? a : b;
  const modeKey = String(chosen.mode || "walk").trim().toLowerCase();
  const modeLabel = NAV_MODE_LABELS[modeKey] || "通行";
  const destName = String(dest.name || "目的地").replace(/\s*\([^)]*\)/g, "").trim();
  const durMin = Number(chosen.duration_min);
  const distKm =
    [Number(origin.lat), Number(origin.lng), Number(dest.lat), Number(dest.lng)].every(Number.isFinite)
      ? haversineKmGeo(Number(origin.lat), Number(origin.lng), Number(dest.lat), Number(dest.lng))
      : null;
  const arrow =
    distKm !== null
      ? bearingToCompassArrow(computeInitialBearingDeg(origin.lat, origin.lng, dest.lat, dest.lng), 0)
      : "→";
  const durText = Number.isFinite(durMin) && durMin > 0 ? `约 ${Math.round(durMin)} 分钟` : "";
  const distText =
    distKm !== null && distKm >= 0.05
      ? distKm >= 100
        ? `${Math.round(distKm).toLocaleString("en-US")} km`
        : distKm >= 1
          ? `${distKm.toFixed(1)} km`
          : `${Math.round(distKm * 1000)} m`
      : "";
  return {
    kind: "preview",
    mode: modeKey,
    modeLabel,
    arrow,
    title: `${arrow} ${destName}`,
    meta: [modeLabel, durText, distText].filter(Boolean).join(" · "),
    progressPct: null,
    targetLat: Number.isFinite(Number(dest.lat)) ? Number(dest.lat) : null,
    targetLng: Number.isFinite(Number(dest.lng)) ? Number(dest.lng) : null,
  };
}
