/**
 * 陪伴地图 v3.2.0 (Zenith Edition) · 3D 凌空光弧定向动态交通载具层
 * (MapLibre CustomLayerInterface · 纯 WebGL2 · 0 外部依赖 · 静息 0 重绘)
 * ----------------------------------------------------------------------------
 * 复用 map-3d-arcs-layer.js 的 C¹ 解析拱高 `computeArcLiftC1` 与导数 `computeArcLiftDerivC1`，
 * 沿 3D 光弧切线定向渲染 4 类剪影 (aircraft / hsr / ship / sedan) + 暖金尾流 + 地面投影；
 * 无活跃移动载具时零定时、零 rAF、零 triggerRepaint 空转！
 */

import {
  computeArcLiftC1, computeArcLiftDerivC1, computeArcPeakMeters, computeCameraAltitudeForZoom,
  computeZoomAdaptivePeakCap, haversineKmFast, lngLatToMercator01, normalizeRouteLineMode, shiftMercatorMatrixRTE,
} from "./map-3d-arcs-layer.js";
import {
  computeGroundPolylineVehiclePose, isGroundTransitMode, normalizeWaypointsLngLat, syncGroundTransitSplitSources,
} from "./route-geometry.js";

const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export const VEHICLE_KINDS = Object.freeze(["aircraft", "hsr", "ship", "sedan"]);
export const VEHICLE_KIND_CODE = Object.freeze({ aircraft: 0, hsr: 1, ship: 2, sedan: 3 });
export const VEHICLE_VERTEX_STRIDE_FLOATS = 18;

function hexToRgb01(hex, fb = [0.98, 0.84, 0.56]) {
  const c = String(hex || "").trim().replace(/^#/, "");
  if (c.length === 3) return [parseInt(c[0] + c[0], 16) / 255, parseInt(c[1] + c[1], 16) / 255, parseInt(c[2] + c[2], 16) / 255];
  if (c.length === 6) return [parseInt(c.slice(0, 2), 16) / 255, parseInt(c.slice(2, 4), 16) / 255, parseInt(c.slice(4, 6), 16) / 255];
  return fb;
}

export function normalizeVehicleKind(mode) {
  const clean = String(mode || "").trim().toLowerCase();
  if (clean === "flight" || clean === "aircraft" || clean === "plane" || clean === "air") return "aircraft";
  if (clean === "train" || clean === "hsr" || clean === "rail" || clean === "subway" || clean === "tram") return "hsr";
  if (clean === "ferry" || clean === "ship" || clean === "boat" || clean === "cruise") return "ship";
  return "sedan";
}

function parseTsMs(raw) {
  if (raw === null || raw === undefined || raw === "") return NaN;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : NaN;
  const p = Date.parse(String(raw));
  return Number.isFinite(p) ? p : NaN;
}

/** 球面大圆插值点与 Mercator 切向导数（t ∈ [0, 1]）。 */
export function sampleGreatCirclePointAndTangent(fromLat, fromLng, toLat, toLng, t = 0.5) {
  const ct = clamp(Number(t) || 0, 0, 1);
  const p1 = fromLat * DEG2RAD, l1 = fromLng * DEG2RAD, p2 = toLat * DEG2RAD, l2 = toLng * DEG2RAD;
  const ax = Math.cos(p1) * Math.cos(l1), ay = Math.cos(p1) * Math.sin(l1), az = Math.sin(p1);
  const bx = Math.cos(p2) * Math.cos(l2), by = Math.cos(p2) * Math.sin(l2), bz = Math.sin(p2);
  const omega = Math.acos(clamp(ax * bx + ay * by + az * bz, -1, 1)), sinO = Math.sin(omega);
  const sampleAt = (u) => {
    const s0 = omega < 1e-4 ? 1 - u : Math.sin((1 - u) * omega) / sinO;
    const s1 = omega < 1e-4 ? u : Math.sin(u * omega) / sinO;
    const x = s0 * ax + s1 * bx, y = s0 * ay + s1 * by, z = s0 * az + s1 * bz;
    const len = Math.hypot(x, y, z) || 1;
    const lat = Math.asin(clamp(z / len, -1, 1)) * RAD2DEG;
    const lng = Math.atan2(y / len, x / len) * RAD2DEG;
    const [mx, my] = lngLatToMercator01(lng, lat);
    return { lat, lng, mx, my };
  };
  const eps = 1e-3, u0 = Math.max(0, ct - eps), u1 = Math.min(1, ct + eps), span = Math.max(1e-5, u1 - u0);
  const cur = sampleAt(ct), prev = sampleAt(u0), next = sampleAt(u1);
  let dx = (next.mx - prev.mx) / span;
  if (dx > 0.5 / span) dx -= 1 / span;
  if (dx < -0.5 / span) dx += 1 / span;
  const dy = (next.my - prev.my) / span;
  return {
    lat: cur.lat, lng: cur.lng, mercX: cur.mx, mercY: cur.my,
    tanMercX: dx, tanMercY: dy,
    bearingDeg: ((Math.atan2(dx, -dy) * RAD2DEG) % 360 + 360) % 360,
  };
}

/** 计算实时平滑进度 t ∈ [0, 1]（带起止时间戳时平滑推进，暂停或静态时锁定 progress）。 */
export function computeLiveTransitProgress(vehicle, nowMs = Date.now()) {
  if (!vehicle || typeof vehicle !== "object") return 0;
  const baseProg = Number(vehicle.progress);
  if (vehicle.paused || vehicle.staticProgress) return clamp(Number.isFinite(baseProg) ? baseProg : 0, 0, 1);
  const startMs = parseTsMs(vehicle.startedAt ?? vehicle.started_at);
  const etaMs = parseTsMs(vehicle.etaAt ?? vehicle.eta_at);
  if (Number.isFinite(startMs) && Number.isFinite(etaMs) && etaMs > startMs) {
    const timed = clamp((nowMs - startMs) / (etaMs - startMs), 0, 1);
    return Number.isFinite(baseProg) ? Math.max(clamp(baseProg, 0, 1), timed) : timed;
  }
  return clamp(Number.isFinite(baseProg) ? baseProg : 0, 0, 1);
}

/** 复用 computeArcLiftC1 & computeArcLiftDerivC1 计算载具在 3D 光弧上的精确位置、爬升角与暖光尾流。 */
export function computeVehicleArcPose(
  vehicle,
  { nowMs = Date.now(), camAltM = 200000, maxArchM = 620000, sampleElevation = null, contrailSteps = 10 } = {}
) {
  const fromLat = Number(vehicle?.fromLat), fromLng = Number(vehicle?.fromLng);
  const toLat = Number(vehicle?.toLat), toLng = Number(vehicle?.toLng);
  if (![fromLat, fromLng, toLat, toLng].every(Number.isFinite)) return null;

  const kind = normalizeVehicleKind(vehicle.kind || vehicle.mode);
  const t = computeLiveTransitProgress(vehicle, nowMs);
  const wps = Array.isArray(vehicle.waypointsLngLat) && vehicle.waypointsLngLat.length >= 2
    ? vehicle.waypointsLngLat : normalizeWaypointsLngLat(vehicle.waypoints);
  const distKm = Number.isFinite(Number(vehicle.distanceKm))
    ? Math.max(0.05, Number(vehicle.distanceKm)) : Math.max(0.05, haversineKmFast(fromLat, fromLng, toLat, toLng));
  const isFlight = kind === "aircraft";
  if ((vehicle.groundFollowing || isGroundTransitMode(vehicle.mode)) && wps.length >= 2) {
    const moving = Boolean(vehicle.active !== false && !vehicle.paused && t < 0.999 && (t > 0 || Number.isFinite(parseTsMs(vehicle.etaAt ?? vehicle.eta_at))));
    const gPose = computeGroundPolylineVehiclePose(vehicle, wps, { kind, kindCode: VEHICLE_KIND_CODE[kind] ?? 3, progress: t, distKm, sampleElevation, contrailSteps, moving });
    if (gPose) return gPose;
  }

  const peakM = Number.isFinite(Number(vehicle.peakMeters))
    ? Number(vehicle.peakMeters)
    : computeArcPeakMeters(distKm, { isDistanceArc: Boolean(vehicle.isDistanceArc), isFlight });
  const effPeakM = Math.min(peakM, computeZoomAdaptivePeakCap(camAltM, maxArchM));

  const pt = sampleGreatCirclePointAndTangent(fromLat, fromLng, toLat, toLng, t);
  let baseElevM = 0;
  if (typeof sampleElevation === "function") {
    try { const e = Number(sampleElevation(pt.lng, pt.lat)); if (Number.isFinite(e)) baseElevM = clamp(e, -450, 9000); } catch (_) {}
  }

  const lift = computeArcLiftC1(t);
  const liftDeriv = computeArcLiftDerivC1(clamp(t, 0.005, 0.995));
  const elevM = baseElevM + 2.0 + effPeakM * lift;
  const dElevDt = effPeakM * liftDeriv;
  const pitchDeg = Math.atan2(dElevDt, Math.max(50, distKm * 1000)) * RAD2DEG;

  const trailSpan = isFlight ? 0.16 : kind === "hsr" ? 0.12 : 0.09;
  const tStart = Math.max(0, t - trailSpan);
  const steps = Math.max(2, Math.min(16, Number(contrailSteps) || 10));
  const contrail = [];
  for (let i = 0; i <= steps; i += 1) {
    const frac = i / steps, tu = tStart + (t - tStart) * frac;
    const sp = sampleGreatCirclePointAndTangent(fromLat, fromLng, toLat, toLng, tu);
    contrail.push({
      t: tu, frac, lat: sp.lat, lng: sp.lng, mercX: sp.mercX, mercY: sp.mercY,
      tanMercX: sp.tanMercX, tanMercY: sp.tanMercY,
      lift: computeArcLiftC1(tu), liftDeriv: computeArcLiftDerivC1(clamp(tu, 0.005, 0.995)), baseElevM,
    });
  }

  const hasTimerWindow = Number.isFinite(parseTsMs(vehicle.etaAt ?? vehicle.eta_at));
  const moving = Boolean(vehicle.active !== false && !vehicle.paused && t < 0.999 && (t > 0 || hasTimerWindow));
  return {
    id: String(vehicle.id || "transit_vehicle"), kind, kindCode: VEHICLE_KIND_CODE[kind] ?? 3,
    mode: String(vehicle.mode || kind), progress: t,
    lat: pt.lat, lng: pt.lng, mercX: pt.mercX, mercY: pt.mercY,
    tanMercX: pt.tanMercX, tanMercY: pt.tanMercY, bearingDeg: pt.bearingDeg, pitchDeg,
    distKm, peakM, effPeakM, baseElevM, lift, liftDeriv, elevM, dElevDt,
    isUser: Boolean(vehicle.isUser), moving, contrail,
  };
}

/** 从全局状态提取活跃移动载具（无活跃通勤时严格返回空数组，保障静息 0 GPU 重绘）。 */
export function extractActiveTransitVehicles(state, arcs = []) {
  if (!state || state.showTrails === false) return [];
  const vehicles = [];
  const placeMap = new Map((Array.isArray(state.places) ? state.places : []).map((p) => [p.place_id, p]));
  const tr = state.scene_snapshot?.transit;

  if (tr && typeof tr === "object") {
    const rawProg = Number(tr.progress);
    const active = tr.active !== false && (!Number.isFinite(rawProg) || rawProg < 0.999);
    let waypointsLngLat = normalizeWaypointsLngLat(tr.waypoints);
    if (waypointsLngLat.length < 2) {
      const mEdge = (Array.isArray(state.edges) ? state.edges : []).find((e) => (tr.edge_id && e.edge_id === tr.edge_id) || (e.from_place_id === tr.from_place_id && e.to_place_id === tr.to_place_id));
      waypointsLngLat = normalizeWaypointsLngLat(mEdge?.waypoints);
    }
    let fromLat = NaN, fromLng = NaN, toLat = NaN, toLng = NaN;
    if (waypointsLngLat.length >= 2) { [fromLng, fromLat] = waypointsLngLat[0]; [toLng, toLat] = waypointsLngLat[waypointsLngLat.length - 1]; }
    else { const a = placeMap.get(tr.from_place_id), b = placeMap.get(tr.to_place_id); if (a && b) [fromLat, fromLng, toLat, toLng] = [Number(a.lat), Number(a.lng), Number(b.lat), Number(b.lng)]; }
    if (active && [fromLat, fromLng, toLat, toLng].every(Number.isFinite)) {
      const modeStr = String(tr.mode || "walk"), kind = normalizeVehicleKind(modeStr), groundFollowing = isGroundTransitMode(modeStr) && waypointsLngLat.length >= 2;
      vehicles.push({
        id: `companion:${tr.edge_id || tr.to_place_id || "transit"}`, kind, mode: modeStr, fromLat, fromLng, toLat, toLng,
        waypointsLngLat: groundFollowing ? waypointsLngLat : [], groundFollowing,
        distanceKm: Number.isFinite(Number(tr.distance_km)) ? Number(tr.distance_km) : haversineKmFast(fromLat, fromLng, toLat, toLng),
        progress: Number.isFinite(rawProg) ? clamp(rawProg, 0, 1) : 0.05, startedAt: tr.started_at || null, etaAt: tr.eta_at || null, active: true, isUser: false,
        colorStart: kind === "aircraft" ? "#ffe39a" : kind === "hsr" ? "#ffd27d" : kind === "ship" ? "#8ce8ff" : "#f7c47a",
      });
    }
  }
  if (state.scope !== "group" && state.scope_kind !== "group") {
    const devT = state.user_device_context?.travel || state.user_live_context?.travel || null;
    const uArc = devT?.flight_arc || state.user_device_context?.flight_arc || state.user_live_context?.flight_arc || null;
    const ph = String(devT?.current_phase || devT?.phase || "").trim().toLowerCase();
    if (uArc && ["in_flight", "in_transit", "commuting", "departed", "boarding"].includes(ph)) {
      const fLa = Number(uArc.from_lat ?? uArc.origin_lat), fLn = Number(uArc.from_lng ?? uArc.origin_lng);
      const tLa = Number(uArc.to_lat ?? uArc.dest_lat), tLn = Number(uArc.to_lng ?? uArc.dest_lng);
      const uProg = Number(uArc.progress ?? devT?.progress ?? 0.35);
      if ([fLa, fLn, tLa, tLn].every(Number.isFinite) && uProg < 0.999) {
        const mode = String(uArc.mode || devT?.mode || "flight");
        vehicles.push({ id: "owner:active_transit", kind: normalizeVehicleKind(mode), mode, fromLat: fLa, fromLng: fLn, toLat: tLa, toLng: tLn, distanceKm: haversineKmFast(fLa, fLn, tLa, tLn), progress: clamp(uProg, 0, 1), startedAt: uArc.started_at || devT?.started_at || null, etaAt: uArc.eta_at || devT?.eta_at || null, active: true, isUser: true, colorStart: "#7ce8ff" });
      }
    }
  }
  for (const arc of Array.isArray(arcs) ? arcs : []) {
    if (!arc?.activeTransit) continue;
    const prog = Number(arc.progress);
    if ((Number.isFinite(prog) && prog >= 0.999) || ![arc.fromLat, arc.fromLng, arc.toLat, arc.toLng].every(Number.isFinite)) continue;
    vehicles.push({ id: String(arc.id || `arc_${vehicles.length}`), kind: normalizeVehicleKind(arc.mode), mode: String(arc.mode || "flight"), fromLat: Number(arc.fromLat), fromLng: Number(arc.fromLng), toLat: Number(arc.toLat), toLng: Number(arc.toLng), progress: Number.isFinite(prog) ? clamp(prog, 0, 1) : 0.5, startedAt: arc.startedAt || null, etaAt: arc.etaAt || null, active: true, isUser: Boolean(arc.isUserArc), colorStart: arc.colorStart || "#ffe39a" });
  }
  return vehicles;
}

export function buildTransitVehiclesMesh(
  vehicles = [],
  { nowMs = Date.now(), camAltM = 200000, maxArchM = 620000, isDarkMap = false, sampleElevation = null } = {}
) {
  const poses = [];
  for (const v of Array.isArray(vehicles) ? vehicles : []) {
    const pose = computeVehicleArcPose(v, { nowMs, camAltM, maxArchM, sampleElevation, contrailSteps: 10 });
    if (pose) poses.push({ pose, raw: v });
  }
  if (!poses.length) {
    return { vertices: new Float32Array(0), vertexCount: 0, vehicleCount: 0, movingCount: 0, mercOrigin: [0, 0], maxPeakMeters: 620000, poses: [] };
  }
  const ox = poses.reduce((s, p) => s + p.pose.mercX, 0) / poses.length;
  const oy = poses.reduce((s, p) => s + p.pose.mercY, 0) / poses.length;
  let maxPeakMeters = 120, movingCount = 0, ptr = 0;
  const data = new Float32Array(poses.length * 72 * VEHICLE_VERTEX_STRIDE_FLOATS);
  const pushV = (rx, ry, bz, tx, ty, pk, lf, ld, lx, ly, sz, passK, vCode, frac, col, dKm) => {
    data[ptr++] = rx; data[ptr++] = ry; data[ptr++] = bz; data[ptr++] = tx; data[ptr++] = ty;
    data[ptr++] = pk; data[ptr++] = lf; data[ptr++] = ld;
    data[ptr++] = lx; data[ptr++] = ly; data[ptr++] = sz; data[ptr++] = passK;
    data[ptr++] = vCode; data[ptr++] = frac;
    data[ptr++] = col[0]; data[ptr++] = col[1]; data[ptr++] = col[2]; data[ptr++] = dKm;
  };
  const quad = [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]];

  for (const { pose, raw } of poses) {
    if (pose.peakM > maxPeakMeters) maxPeakMeters = pose.peakM;
    if (pose.moving) movingCount += 1;
    const col = hexToRgb01(raw.colorStart || (pose.isUser ? "#7ce8ff" : isDarkMap ? "#ffe6a6" : "#d9882a"));
    const sz = pose.kind === "aircraft" ? 22 : pose.kind === "hsr" ? 20 : pose.kind === "ship" ? 19 : 17;
    const ct = pose.contrail, tw = pose.kind === "aircraft" ? 4.4 : 3.4;
    for (let i = 0; i < ct.length - 1; i += 1) {
      const a = ct[i], b = ct[i + 1];
      const pushSeg = (pt, lx) => pushV(pt.mercX - ox, pt.mercY - oy, pt.baseElevM + 2, pt.tanMercX, pt.tanMercY, pose.peakM, pt.lift, pt.liftDeriv, lx, 0, tw, 0, pose.kindCode, pt.frac, col, pose.distKm);
      pushSeg(a, -1); pushSeg(a, 1); pushSeg(b, 1); pushSeg(a, -1); pushSeg(b, 1); pushSeg(b, -1);
    }
    const rx = pose.mercX - ox, ry = pose.mercY - oy;
    for (const [lx, ly] of quad) pushV(rx, ry, pose.baseElevM + 1.5, pose.tanMercX, pose.tanMercY, 0, 0, 0, lx, ly, sz * 0.78, 1, pose.kindCode, 1, col, pose.distKm);
    for (const [lx, ly] of quad) pushV(rx, ry, pose.baseElevM + 2.0, pose.tanMercX, pose.tanMercY, pose.peakM, pose.lift, pose.liftDeriv, lx, ly, sz, 2, pose.kindCode, 1, col, pose.distKm);
  }
  return { vertices: data, vertexCount: ptr / VEHICLE_VERTEX_STRIDE_FLOATS, vehicleCount: poses.length, movingCount, mercOrigin: [ox, oy], maxPeakMeters, poses: poses.map((p) => p.pose) };
}

export function buildVehicleVertexShader(shaderData) {
  return `#version 300 es
precision highp float;
${shaderData?.define || ""}
${shaderData?.vertexShaderPrelude || ""}
in vec3 a_relPos; in vec2 a_tanXY; in vec3 a_archLift; in vec4 a_quadMeta; in vec2 a_vcodeFrac; in vec4 a_colorDist;
uniform mat4 u_shifted_flat_matrix; uniform vec2 u_mercOrigin; uniform vec2 u_viewport;
uniform float u_dpr; uniform float u_camAltM; uniform float u_maxArchM;
out vec2 v_local; out float v_pass; out float v_vcode; out float v_frac; out vec3 v_color; out float v_clipVis;
const float MC_EARTH_R = 6371008.8;
float m2z(float my, float e) { return e / (2.0 * PI * MC_EARTH_R * max(0.08, cos(2.0 * atan(exp(PI - my * PI * 2.0)) - PI * 0.5))); }
void main() {
  float pk = a_quadMeta.w;
  bool isShad = pk > 0.5 && pk < 1.5;
  float maxP = min(max(u_maxArchM, 120.0), max(72.0, u_camAltM * 0.32));
  float effP = isShad ? 0.0 : min(a_archLift.x, maxP);
  float elev = a_relPos.z + effP * a_archLift.y, dElev = effP * a_archLift.z;
  vec2 absM = u_mercOrigin + a_relPos.xy;
  vec4 clip = u_shifted_flat_matrix * vec4(a_relPos.xy, m2z(absM.y, elev), 1.0);
  vec4 dClip = u_shifted_flat_matrix * vec4(a_tanXY, m2z(absM.y, dElev), 0.0);
  #ifdef GLOBE
    if (u_projection_transition > 0.001) {
      vec3 spU = projectToSphere(absM); float rS = 1.0 + elev / GLOBE_RADIUS; vec3 sp = spU * rS;
      vec4 gC = u_projection_matrix * vec4(sp, 1.0); gC.z = clamp(globeComputeClippingZ(sp), -0.95, 0.95) * gC.w;
      vec2 mP = u_projection_tile_mercator_coords.xy + u_projection_tile_mercator_coords.zw * absM;
      vec2 dm = u_projection_tile_mercator_coords.zw * a_tanXY;
      float lam = mP.x * PI * 2.0 + PI, phi = 2.0 * atan(exp(PI - mP.y * PI * 2.0)) - PI * 0.5;
      float cP = cos(phi), sP = sin(phi), sL = sin(lam), cL = cos(lam);
      vec3 du = vec3(cL * cP, 0.0, -sL * cP) * (dm.x * PI * 2.0) + vec3(-sL * sP, cP, -cL * sP) * (-cP * dm.y * PI * 2.0);
      vec4 gD = u_projection_matrix * vec4(du * rS + spU * (dElev / GLOBE_RADIUS), 0.0);
      clip = u_projection_transition > 0.999 ? gC : mix(clip, gC, u_projection_transition);
      dClip = u_projection_transition > 0.999 ? gD : mix(dClip, gD, u_projection_transition);
    }
  #endif
  v_local = a_quadMeta.xy; v_pass = pk; v_vcode = a_vcodeFrac.x; v_frac = a_vcodeFrac.y; v_color = a_colorDist.rgb;
  if (clip.w <= 0.001) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); v_clipVis = -1.0; return; }
  vec2 dNdc = (dClip.xy * clip.w - clip.xy * dClip.w) / max(clip.w * clip.w, 1e-8);
  vec2 fPx = dNdc * u_viewport * 0.5; float fLen = length(fPx);
  vec2 fwd = fLen > 1e-5 ? (fPx / fLen) : vec2(0.0, 1.0); vec2 rgt = vec2(fwd.y, -fwd.x);
  float szPx = a_quadMeta.z * u_dpr;
  vec2 pxOff = pk < 0.5 ? rgt * (a_quadMeta.x * szPx) : (rgt * a_quadMeta.x + fwd * a_quadMeta.y) * szPx;
  gl_Position = clip; gl_Position.xy += ((pxOff * 2.0) / max(u_viewport, vec2(1.0))) * clip.w;
  if (pk > 1.5) gl_Position.z -= 0.00038 * gl_Position.w;
  #ifdef GLOBE
    if (u_projection_transition > 0.001) {
      vec3 spV = projectToSphere(absM) * (1.0 + elev / GLOBE_RADIUS);
      vec3 cD = normalize(u_projection_clipping_plane.xyz); float invD = clamp(-u_projection_clipping_plane.w, 0.01, 0.999);
      vec3 cP0 = cD / invD, sD = spV - cP0; float tN = clamp(-dot(cP0, sD) / max(dot(sD, sD), 1e-8), 0.0, 1.0);
      float mR = length(cP0 + sD * tN), fV = dot(normalize(spV), cD) - invD;
      v_clipVis = mix(1.0, tN >= 0.999 ? max(fV, mR - 1.0) : (mR - 1.0), u_projection_transition);
    } else v_clipVis = 1.0;
  #else
    v_clipVis = 1.0;
  #endif
}`;
}

export const VEHICLE_FRAGMENT_SHADER = `#version 300 es
precision highp float;
in vec2 v_local; in float v_pass; in float v_vcode; in float v_frac; in vec3 v_color; in float v_clipVis;
uniform float u_isDark; out vec4 fragColor;
float sdSeg(vec2 p, vec2 a, vec2 b) { vec2 pa = p - a, ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0)); }
float vehicleSdf(vec2 p, float code) {
  if (code < 0.5) {
    float body = sdSeg(p, vec2(0.0, -0.74), vec2(0.0, 0.78)) - mix(0.11, 0.07, clamp(p.y * 0.5 + 0.5, 0.0, 1.0));
    float wing = sdSeg(vec2(abs(p.x), p.y), vec2(0.05, 0.22), vec2(0.84, -0.20)) - 0.085;
    float tail = sdSeg(vec2(abs(p.x), p.y), vec2(0.03, -0.52), vec2(0.36, -0.72)) - 0.055;
    return min(body, min(wing, tail));
  }
  if (code < 1.5) return sdSeg(p, vec2(0.0, -0.76), vec2(0.0, 0.62)) - mix(0.24, 0.10, smoothstep(0.15, 0.78, p.y));
  if (code < 2.5) {
    float hull = sdSeg(p, vec2(0.0, -0.68), vec2(0.0, 0.68)) - mix(0.26, 0.06, smoothstep(0.10, 0.76, p.y));
    return min(hull, sdSeg(vec2(abs(p.x), p.y), vec2(0.18, -0.58), vec2(0.55, -0.84)) - 0.03);
  }
  return sdSeg(p, vec2(0.0, -0.44), vec2(0.0, 0.44)) - 0.28;
}
void main() {
  float hA = smoothstep(-0.04, 0.08, v_clipVis); if (hA <= 0.005) discard;
  if (v_pass < 0.5) {
    float s = abs(v_local.x), core = exp(-s * s * 6.5) * smoothstep(1.0, 0.65, s), tail = pow(clamp(v_frac, 0.0, 1.0), 1.65);
    float a = core * tail * 0.64 * hA; if (a <= 0.004) discard;
    fragColor = vec4(mix(v_color, vec3(1.0, 0.96, 0.86), 0.55 * tail), a); return;
  }
  if (v_pass < 1.5) {
    float r = length(v_local * vec2(1.15, 0.95)), a = exp(-r * r * 4.5) * (u_isDark > 0.5 ? 0.26 : 0.22) * hA;
    if (a <= 0.004) discard; fragColor = vec4(0.06, 0.08, 0.14, a); return;
  }
  float d = vehicleSdf(v_local, v_vcode), fill = 1.0 - smoothstep(-0.03, 0.035, d);
  float rim = smoothstep(0.18, 0.0, abs(d)) * (1.0 - fill * 0.45), halo = exp(-max(0.0, d) * 6.0) * 0.36;
  float alpha = clamp((fill * 0.98 + rim * 0.65 + halo) * hA, 0.0, 1.0); if (alpha <= 0.006) discard;
  vec3 coreCol = mix(v_color, vec3(1.0, 0.99, 0.94), clamp(0.68 - abs(v_local.x) * 0.55, 0.0, 0.85));
  fragColor = vec4(mix(v_color, coreCol, fill), alpha);
}`;

function compileShader(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src); gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { const l = gl.getShaderInfoLog(s) || "shader err"; gl.deleteShader(s); throw new Error(l); }
  return s;
}

export function create3dTransitVehiclesLayer(id = "mc-3d-transit-vehicles", { isMobile = false } = {}) {
  const stepIntervalMs = isMobile ? 120 : 66;
  let mapRef = null, vbo = null, vehicles = [], pendingVertices = new Float32Array(0);
  let vertexCount = 0, vehicleCount = 0, movingCount = 0, mercOrigin = [0, 0], maxPeakMeters = 620000;
  let mode = "arc_3d", isDarkMap = false, liteMode = false, enabled = true, paused = false, dirtyBuffer = false, repaintTimer = null;
  const programs = new Map();

  const clearTimer = () => { if (repaintTimer !== null) { clearTimeout(repaintTimer); repaintTimer = null; } };
  const prefersReduced = () => { try { return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches; } catch (_) { return false; } };

  const rebuildMesh = (nowMs = Date.now()) => {
    const sampleElevation = mapRef?.getTerrain?.() && typeof mapRef?.queryTerrainElevation === "function"
      ? (lng, lat) => mapRef.queryTerrainElevation([lng, lat], { exaggerated: true }) : null;
    const camAltM = computeCameraAltitudeForZoom(Number(mapRef?.getZoom?.() ?? 3), mapRef?.getCenter?.()?.lat || 0, 720);
    const built = buildTransitVehiclesMesh(vehicles, { nowMs, camAltM, maxArchM: 620000, isDarkMap, sampleElevation });
    pendingVertices = built.vertices; vertexCount = built.vertexCount; vehicleCount = built.vehicleCount;
    movingCount = built.movingCount; mercOrigin = built.mercOrigin; maxPeakMeters = built.maxPeakMeters;
    dirtyBuffer = true;
    syncGroundTransitSplitSources(mapRef, vehicles, built.poses);
    return built;
  };

  const scheduleIfMoving = (delayOverride = null) => {
    // ZERO 60fps idle repaint burn when no active transit is moving!
    if (repaintTimer !== null || paused || !mapRef || !enabled || movingCount <= 0 || liteMode || prefersReduced()) return;
    if (typeof document !== "undefined" && document.hidden) return;
    const waitMs = Number.isFinite(Number(delayOverride)) && Number(delayOverride) > 0 ? Number(delayOverride) : stepIntervalMs;
    repaintTimer = setTimeout(() => {
      repaintTimer = null;
      if (paused || !mapRef || !enabled || movingCount <= 0 || liteMode || (typeof document !== "undefined" && document.hidden)) return;
      // 缩放/拖拽/飞越期间延后重调度，杜绝交互结束瞬间永久停帧
      if (mapRef.isMoving?.()) { scheduleIfMoving(120); return; }
      rebuildMesh(Date.now());
      if (movingCount > 0) mapRef.triggerRepaint?.();
    }, waitMs);
    repaintTimer?.unref?.();
  };
  const onMoveEndWake = () => {
    if (!paused && enabled && movingCount > 0 && !liteMode) scheduleIfMoving();
  };

  const getProgram = (gl, shaderData) => {
    const key = shaderData?.variantName || "default";
    if (programs.has(key)) return programs.get(key);
    try {
      const vs = compileShader(gl, gl.VERTEX_SHADER, buildVehicleVertexShader(shaderData));
      const fs = compileShader(gl, gl.FRAGMENT_SHADER, VEHICLE_FRAGMENT_SHADER);
      const prog = gl.createProgram(); gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
      gl.deleteShader(vs); gl.deleteShader(fs);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { gl.deleteProgram(prog); programs.set(key, null); return null; }
      const aLoc = (n) => gl.getAttribLocation(prog, n), uLoc = (n) => gl.getUniformLocation(prog, n);
      const entry = {
        prog,
        a: { relPos: aLoc("a_relPos"), tanXY: aLoc("a_tanXY"), archLift: aLoc("a_archLift"), quadMeta: aLoc("a_quadMeta"), vcodeFrac: aLoc("a_vcodeFrac"), colorDist: aLoc("a_colorDist") },
        u: { proj: uLoc("u_projection_matrix"), fb: uLoc("u_projection_fallback_matrix"), tmc: uLoc("u_projection_tile_mercator_coords"), clip: uLoc("u_projection_clipping_plane"), trans: uLoc("u_projection_transition"), shifted: uLoc("u_shifted_flat_matrix"), origin: uLoc("u_mercOrigin"), vp: uLoc("u_viewport"), dpr: uLoc("u_dpr"), camAlt: uLoc("u_camAltM"), maxArch: uLoc("u_maxArchM"), isDark: uLoc("u_isDark") },
      };
      programs.set(key, entry);
      return entry;
    } catch (_) { programs.set(key, null); return null; }
  };

  return {
    id, type: "custom", renderingMode: "3d",
    pause() { paused = true; clearTimer(); },
    resume() { paused = false; if (enabled && movingCount > 0 && !liteMode) { rebuildMesh(Date.now()); mapRef?.triggerRepaint?.(); } },
    onAdd(map, gl) { mapRef = map; vbo = gl.createBuffer(); dirtyBuffer = pendingVertices.length > 0; map?.on?.("moveend", onMoveEndWake); },
    onRemove(_map, gl) {
      clearTimer(); mapRef?.off?.("moveend", onMoveEndWake);
      if (vbo) { try { gl.deleteBuffer(vbo); } catch (_) {} vbo = null; }
      for (const e of programs.values()) if (e?.prog) { try { gl.deleteProgram(e.prog); } catch (_) {} }
      programs.clear(); mapRef = null;
    },
    setVehicles(nextVehicles = [], opts = {}) {
      if ("mode" in opts) mode = normalizeRouteLineMode(opts.mode);
      if ("isDarkMap" in opts) isDarkMap = Boolean(opts.isDarkMap);
      if ("liteMode" in opts) liteMode = Boolean(opts.liteMode);
      if ("enabled" in opts) enabled = Boolean(opts.enabled);
      vehicles = Array.isArray(nextVehicles) ? nextVehicles : [];
      clearTimer(); rebuildMesh(opts.nowMs ?? Date.now());
      if (enabled && vehicleCount > 0) mapRef?.triggerRepaint?.();
    },
    getStats() { return { vehicleCount, movingCount, vertexCount, enabled, mode, repaintTimerActive: repaintTimer !== null }; },
    render(gl, args) {
      if (!enabled || vertexCount === 0 || !vbo) return;
      const proj = args?.defaultProjectionData, shaderData = args?.shaderData;
      if (!proj?.mainMatrix || !shaderData?.vertexShaderPrelude) return;
      const entry = getProgram(gl, shaderData); if (!entry) return;
      if (dirtyBuffer) { gl.bindBuffer(gl.ARRAY_BUFFER, vbo); gl.bufferData(gl.ARRAY_BUFFER, pendingVertices, gl.DYNAMIC_DRAW); dirtyBuffer = false; }
      const canvas = gl.canvas, vpW = Math.max(1, canvas?.width || 1024), vpH = Math.max(1, canvas?.height || 768);
      const dpr = Math.max(1, Number(mapRef?.getPixelRatio?.()) || (typeof window !== "undefined" ? Math.min(2, window.devicePixelRatio || 1) : 1));
      const camAltM = computeCameraAltitudeForZoom(Number(mapRef?.getZoom?.() ?? 3), mapRef?.getCenter?.()?.lat || 0, vpH / Math.max(1, dpr));
      const isGlobe = String(shaderData?.define || "").includes("GLOBE");
      const shifted = shiftMercatorMatrixRTE(isGlobe && proj.fallbackMatrix ? proj.fallbackMatrix : proj.mainMatrix, mercOrigin[0], mercOrigin[1]);

      gl.useProgram(entry.prog);
      const u = entry.u;
      if (u.proj) gl.uniformMatrix4fv(u.proj, false, proj.mainMatrix);
      if (u.fb && proj.fallbackMatrix) gl.uniformMatrix4fv(u.fb, false, proj.fallbackMatrix);
      if (u.shifted) gl.uniformMatrix4fv(u.shifted, false, shifted);
      if (u.origin) gl.uniform2f(u.origin, mercOrigin[0], mercOrigin[1]);
      if (u.tmc && proj.tileMercatorCoords) gl.uniform4fv(u.tmc, proj.tileMercatorCoords);
      if (u.clip && proj.clippingPlane) gl.uniform4fv(u.clip, proj.clippingPlane);
      if (u.trans) gl.uniform1f(u.trans, Number(proj.projectionTransition ?? 0));
      if (u.vp) gl.uniform2f(u.vp, vpW, vpH); if (u.dpr) gl.uniform1f(u.dpr, dpr);
      if (u.camAlt) gl.uniform1f(u.camAlt, camAltM); if (u.maxArch) gl.uniform1f(u.maxArch, maxPeakMeters);
      if (u.isDark) gl.uniform1f(u.isDark, isDarkMap ? 1.0 : 0.0);

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      const stride = VEHICLE_VERTEX_STRIDE_FLOATS * 4;
      const bind = (l, s, o) => { if (l >= 0) { gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, s, gl.FLOAT, false, stride, o * 4); } };
      bind(entry.a.relPos, 3, 0); bind(entry.a.tanXY, 2, 3); bind(entry.a.archLift, 3, 5);
      bind(entry.a.quadMeta, 4, 8); bind(entry.a.vcodeFrac, 2, 12); bind(entry.a.colorDist, 4, 14);

      gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.depthMask(false); gl.disable(gl.CULL_FACE);
      if (Number(proj.projectionTransition ?? 0) >= 0.35) gl.disable(gl.DEPTH_TEST);
      else { gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); }
      gl.drawArrays(gl.TRIANGLES, 0, vertexCount);
      gl.depthMask(true);
      for (const l of Object.values(entry.a)) if (l >= 0) gl.disableVertexAttribArray(l);
      if (movingCount > 0) scheduleIfMoving();
    },
  };
}
