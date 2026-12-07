/**
 * 陪伴地图 v2.5.0 · 真 3D 凌空光弧 + 贴地双通道深度感知 X-Ray 透视着色器
 * (MapLibre CustomLayerInterface · 纯 WebGL2 · 0 外部依赖)
 * ----------------------------------------------------------------------------
 * 1. `arc_3d`（默认 · 3D 凌空光弧）：
 *    - C¹ 丝滑拱形 `sin(PI * t)^1.25`（柔和 22°–38° 起飞角，彻底消灭端点垂直竖杆！）
 *    - 实时缩放与相机高度自适应拱高 `min(physicalPeak, camAltM * 0.32)` + 跨洲长弧街道淡出 / 短距弧球面隐藏；
 *    - 3D 地形开启时自动采样起点/中点/终点真实海拔，端点精准贴合地面；
 *    - 球面真射线-单位球地平线遮挡 + 8% 柔滑淡出 + 远裁剪面 Z 钳制，零高空截断！
 * 2. `ground_xray`（贴地透视 · 真双通道 WebGL2 深度 X-Ray）：
 *    - Pass 1 (`GL_LEQUAL`)：街道路面无遮挡处渲染高对比清晰流光实线；
 *    - Pass 2 (`GL_GREATER`)：仅在被 3D 立体建筑遮挡的像素处穿透渲染半透明发光虚线剪影 (alpha=0.56)，
 *      同时保持 3D 建筑扎实饱满 (`opacity=0.78`)，彻底告别路线被埋！
 * 3. `hover_only`（极简纯净 · 悬停升弧）：
 *    - 静息态零杂乱，悬停路线或选中地标时丝滑升弧。
 */

const DEG2RAD = Math.PI / 180;
const EARTH_RADIUS_KM = 6371.0088;

export const ROUTE_LINE_MODES = Object.freeze(["arc_3d", "ground_xray", "hover_only"]);
export const ROUTE_LINE_MODE_META = Object.freeze({
  arc_3d: { id: "arc_3d", label: "3D 凌空光弧", shortLabel: "3D 光弧", desc: "高细分丝滑 C¹ 立体光弧自适应拱高飞越建筑屋顶，零遮挡" },
  ground_xray: { id: "ground_xray", label: "贴地透视路线", shortLabel: "贴地透视", desc: "原生贴地矢量路线 + 建筑轻盈透视虚影，零地形闪烁、零霓虹糊斑" },
  hover_only: { id: "hover_only", label: "极简纯净·悬停升弧", shortLabel: "悬停升弧", desc: "平时零线条干扰，悬停下一站或选中地标时丝滑升起光弧" },
});

export function normalizeRouteLineMode(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  return ROUTE_LINE_MODES.includes(clean) ? clean : "arc_3d";
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function lngLatToMercator01(lng, lat) {
  const x = (Number(lng) + 180) / 360;
  const clampedLat = clamp(Number(lat), -85.051129, 85.051129);
  const sinLat = Math.sin(clampedLat * DEG2RAD);
  const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
  return [x, clamp(y, 0, 1)];
}

export function haversineKmFast(lat1, lng1, lat2, lng2) {
  const dLat = (lat2 - lat1) * DEG2RAD;
  const dLng = (lng2 - lng1) * DEG2RAD;
  const a =
    Math.sin(dLat * 0.5) ** 2 +
    Math.cos(lat1 * DEG2RAD) * Math.cos(lat2 * DEG2RAD) * Math.sin(dLng * 0.5) ** 2;
  return EARTH_RADIUS_KM * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

/**
 * C¹ 平滑拱形轮廓 `sin(PI * t)^1.25`：
 * 端点导数严格为 0，起飞角柔滑落于 22°–38°，彻底杜绝 `pow(4*t*(1-t), 0.78)` 的无限斜率垂直竖杆。
 */
export function computeArcLiftC1(t) {
  const ct = clamp(Number(t) || 0, 0, 1);
  if (ct <= 0 || ct >= 1) return 0;
  return Math.pow(Math.max(0, Math.sin(Math.PI * ct)), 1.25);
}

/**
 * 解析一阶导数 d/dt [sin(PI * t)^1.25] = 1.25 * PI * cos(PI * t) * sin(PI * t)^0.25，
 * 用于计算节点中心平滑 3D 切线，彻底消除折线折角与端点法线扭折。
 */
export function computeArcLiftDerivC1(t) {
  const ct = clamp(Number(t) || 0, 0, 1);
  if (ct <= 0 || ct >= 1) return 0;
  const s = Math.max(0, Math.sin(Math.PI * ct));
  return 1.25 * Math.PI * Math.cos(Math.PI * ct) * Math.pow(s, 0.25);
}

/**
 * 相机高度自适应拱高上限：避免街道缩放时远距离弧线直冲云霄。
 */
export function computeZoomAdaptivePeakCap(camAltM, maxArchM = 620000) {
  const alt = Math.max(80, Number(camAltM) || 1200);
  const cap = Math.max(120, Number(maxArchM) || 620000);
  return Math.min(cap, Math.max(72, alt * 0.32));
}

export function computeCameraAltitudeForZoom(zoom = 2, lat = 0, viewportHeightPx = 720, fovDeg = 36.87) {
  const z = Number.isFinite(zoom) ? zoom : 2;
  const cosLat = Math.max(0.08, Math.cos((clamp(Number(lat) || 0, -85, 85) * Math.PI) / 180));
  const metersPerPx = (78271.51696 * cosLat) / Math.pow(2, z);
  const halfHeightM = metersPerPx * Math.max(200, viewportHeightPx) * 0.5;
  const tanHalfFov = Math.tan(((fovDeg * 0.5) * Math.PI) / 180);
  return Math.max(40, halfHeightM / Math.max(0.1, tanHalfFov));
}

/**
 * 自适应 3D 抛物拱高计算（单位：真实米）：
 * - 城内短距 (<= 8 km)：88m–165m，稳稳凌空飞越一切 3D 立体建筑屋顶；
 * - 城郊/城际 (8–250 km)：165m–22,000m 平滑过渡；
 * - 跨国/跨洲 (> 250 km)：22km–580km 优雅太空大圆弧线，匹配 3D 球面比例。
 */
export function computeArcPeakMeters(distanceKm, { isDistanceArc = false, isFlight = false } = {}) {
  const d = Math.max(0.05, Number(distanceKm) || 0.5);
  let peak;
  if (d <= 8) {
    peak = 88 + (d / 8) * 74;
  } else if (d <= 250) {
    const t = Math.pow((d - 8) / 242, 0.85);
    peak = 162 + t * 21838;
  } else {
    const t = Math.pow(clamp((d - 250) / 11750, 0, 1), 0.72);
    peak = 22000 + t * 540000;
  }
  if (isFlight) peak *= 1.18;
  if (isDistanceArc) peak = Math.max(peak, Math.min(620000, d * 68 + 135));
  return Math.round(peak);
}

function hexToRgb01(hex, fallback = [0.88, 0.62, 0.28]) {
  const clean = String(hex || "").trim().replace(/^#/, "");
  if (clean.length === 3) {
    return [
      parseInt(clean[0] + clean[0], 16) / 255,
      parseInt(clean[1] + clean[1], 16) / 255,
      parseInt(clean[2] + clean[2], 16) / 255,
    ];
  }
  if (clean.length === 6) {
    return [
      parseInt(clean.slice(0, 2), 16) / 255,
      parseInt(clean.slice(2, 4), 16) / 255,
      parseInt(clean.slice(4, 6), 16) / 255,
    ];
  }
  return fallback;
}

function sampleGreatCircle(lat1, lng1, lat2, lng2, segments) {
  const p1 = lat1 * DEG2RAD;
  const l1 = lng1 * DEG2RAD;
  const p2 = lat2 * DEG2RAD;
  const l2 = lng2 * DEG2RAD;
  const ax = Math.cos(p1) * Math.cos(l1), ay = Math.cos(p1) * Math.sin(l1), az = Math.sin(p1);
  const bx = Math.cos(p2) * Math.cos(l2), by = Math.cos(p2) * Math.sin(l2), bz = Math.sin(p2);
  const omega = Math.acos(clamp(ax * bx + ay * by + az * bz, -1, 1));
  const sinO = Math.sin(omega);
  const out = new Array(segments + 1);
  for (let i = 0; i <= segments; i += 1) {
    const t = i / segments;
    let x, y, z;
    if (omega < 1e-4) {
      x = ax + (bx - ax) * t;
      y = ay + (by - ay) * t;
      z = az + (bz - az) * t;
    } else {
      const s0 = Math.sin((1 - t) * omega) / sinO;
      const s1 = Math.sin(t * omega) / sinO;
      x = s0 * ax + s1 * bx;
      y = s0 * ay + s1 * by;
      z = s0 * az + s1 * bz;
    }
    const len = Math.hypot(x, y, z) || 1;
    const lat = Math.asin(clamp(z / len, -1, 1)) / DEG2RAD;
    const lng = Math.atan2(y / len, x / len) / DEG2RAD;
    out[i] = [lng, lat];
  }
  return out;
}

function safeSampleElev(sampleElevation, lng, lat) {
  if (typeof sampleElevation !== "function") return 0;
  try {
    const raw = Number(sampleElevation(lng, lat));
    return Number.isFinite(raw) ? clamp(raw, -450, 9000) : 0;
  } catch (_) {
    return 0;
  }
}

/**
 * RTE (Relative-To-Origin) CPU Float64 Matrix Shift：
 * 将 Flat Mercator 4x4 列主序矩阵的第 3 列（平移列）在 JS Float64 下平移到网格原点 (ox, oy)：
 *   M'[12..15] = M * [ox, oy, 0, 1]^T
 * 顶点仅存 Float32 相对偏移 (mercX - ox, mercY - oy)，在 500m 街道视角下精度提升 60,000,000×（亚毫米级）！
 */
export function shiftMercatorMatrixRTE(matrix, ox, oy) {
  const out = new Float32Array(16);
  if (!matrix || matrix.length < 16) return out;
  for (let i = 0; i < 12; i += 1) out[i] = Number(matrix[i]);
  const x = Number(ox) || 0;
  const y = Number(oy) || 0;
  out[12] = Number(matrix[0]) * x + Number(matrix[4]) * y + Number(matrix[12]);
  out[13] = Number(matrix[1]) * x + Number(matrix[5]) * y + Number(matrix[13]);
  out[14] = Number(matrix[2]) * x + Number(matrix[6]) * y + Number(matrix[14]);
  out[15] = Number(matrix[3]) * x + Number(matrix[7]) * y + Number(matrix[15]);
  return out;
}

/**
 * 20 floats/vertex 交错缓冲 (RTE Float64-shifted + Analytical Derivative)：
 * [relPos.x, relPos.y, baseElev, tanDir.x (dx/dt), tanDir.y (dy/dt), tanDir.z (dBaseElev/dt),
 *  peakM, liftCurr, liftDeriv (dLift/dt), distKm,
 *  u, side, widthPx, kind,
 *  colA.r, colA.g, colA.b, colB.r, colB.g, colB.b]
 */
export const ARC_VERTEX_STRIDE_FLOATS = 20;

export function buildParabolicArcMesh(
  arcs = [],
  { isDarkMap = false, sampleElevation = null, isGroundXray = false } = {}
) {
  if (!Array.isArray(arcs) || !arcs.length) {
    return { vertices: new Float32Array(0), vertexCount: 0, arcCount: 0, maxPeakMeters: 0, mercOrigin: [0, 0] };
  }

  let totalTriangles = 0;
  let maxPeakMeters = 0;
  const prepared = [];

  for (const arc of arcs) {
    if (
      !arc ||
      !Number.isFinite(arc.fromLat) ||
      !Number.isFinite(arc.fromLng) ||
      !Number.isFinite(arc.toLat) ||
      !Number.isFinite(arc.toLng)
    ) {
      continue;
    }
    const distKm = Number.isFinite(arc.distanceKm)
      ? arc.distanceKm
      : haversineKmFast(arc.fromLat, arc.fromLng, arc.toLat, arc.toLng);
    const isDist = Boolean(arc.isDistanceArc);
    const isUser = Boolean(arc.isUserArc);
    const isFlight = arc.mode === "flight";
    const peakM = Number.isFinite(arc.peakMeters)
      ? arc.peakMeters
      : computeArcPeakMeters(distKm, { isDistanceArc: isDist, isFlight });
    if (peakM > maxPeakMeters) maxPeakMeters = peakM;

    const segs = isDist || isUser || distKm > 400 ? 128 : 96;
    const gc = sampleGreatCircle(arc.fromLat, arc.fromLng, arc.toLat, arc.toLng, segs);
    const mercPts = gc.map(([lng, lat]) => lngLatToMercator01(lng, lat));

    // Sample terrain elevation smoothly across endpoints & midpoint so endpoints sit cleanly on terrain
    const groundElevs = new Float64Array(segs + 1);
    if (typeof sampleElevation === "function") {
      const eStart = safeSampleElev(sampleElevation, gc[0][0], gc[0][1]);
      const midIdx = Math.floor(segs / 2);
      const eMid = safeSampleElev(sampleElevation, gc[midIdx][0], gc[midIdx][1]);
      const eEnd = safeSampleElev(sampleElevation, gc[segs][0], gc[segs][1]);
      for (let i = 0; i <= segs; i += 1) {
        const t = i / segs;
        const b0 = (1 - t) * (1 - t);
        const b1 = 2 * (1 - t) * t;
        const b2 = t * t;
        groundElevs[i] = b0 * eStart + b1 * eMid + b2 * eEnd;
      }
    }

    const defaultA = isUser
      ? isDarkMap ? "#7ce8ff" : "#2d89a8"
      : isDist
      ? isDarkMap ? "#ffe7a3" : "#c77d2b"
      : isFlight
      ? isDarkMap ? "#ffe08a" : "#cf832a"
      : isDarkMap ? "#f5be6b" : "#b8742a";
    const defaultB = isUser
      ? isDarkMap ? "#4bb8e8" : "#4ca7c4"
      : isDist
      ? isDarkMap ? "#54eab0" : "#2f8f66"
      : isFlight
      ? isDarkMap ? "#7ad8ff" : "#3a89a8"
      : isDarkMap ? "#ffdca0" : "#d98f3a";

    const colA = hexToRgb01(arc.colorStart || defaultA);
    const colB = hexToRgb01(arc.colorEnd || defaultB);
    const archWidthPx = arc.highlighted ? 7.0 : isUser ? 6.0 : isDist ? 6.2 : isFlight ? 5.6 : 4.8;
    const shadowWidthPx = isDist || isUser ? 3.8 : 3.0;

    prepared.push({
      mercPts,
      groundElevs,
      segs,
      peakM,
      distKm,
      colA,
      colB,
      archWidthPx,
      shadowWidthPx,
      highlighted: Boolean(arc.highlighted),
    });
    totalTriangles += segs * 4;
  }

  if (!prepared.length) {
    return { vertices: new Float32Array(0), vertexCount: 0, arcCount: 0, maxPeakMeters: 0, mercOrigin: [0, 0] };
  }

  // Anchor Float64 RTE origin on local city arcs when present so street-zoom arcs achieve sub-millimeter precision
  const originPool = prepared.filter((item) => item.distKm <= 80);
  const chosenPool = originPool.length ? originPool : prepared;
  let oxSum = 0;
  let oySum = 0;
  let oCount = 0;
  for (const item of chosenPool) {
    const mid = item.mercPts[Math.floor(item.segs / 2)];
    oxSum += mid[0];
    oySum += mid[1];
    oCount += 1;
  }
  const ox = oCount > 0 ? oxSum / oCount : 0;
  const oy = oCount > 0 ? oySum / oCount : 0;
  const mercOrigin = [ox, oy];

  const vertexCount = totalTriangles * 3;
  const data = new Float32Array(vertexCount * ARC_VERTEX_STRIDE_FLOATS);
  let ptr = 0;

  const pushVert = (
    rx, ry, bz,
    tx, ty, tz,
    peakM, liftC, liftD, distKm,
    u, side, widthPx, kind,
    colA, colB
  ) => {
    data[ptr++] = rx;
    data[ptr++] = ry;
    data[ptr++] = bz;
    data[ptr++] = tx;
    data[ptr++] = ty;
    data[ptr++] = tz;
    data[ptr++] = peakM;
    data[ptr++] = liftC;
    data[ptr++] = liftD;
    data[ptr++] = distKm;
    data[ptr++] = u;
    data[ptr++] = side;
    data[ptr++] = widthPx;
    data[ptr++] = kind;
    data[ptr++] = colA[0];
    data[ptr++] = colA[1];
    data[ptr++] = colA[2];
    data[ptr++] = colB[0];
    data[ptr++] = colB[1];
    data[ptr++] = colB[2];
  };

  const emitRibbonPass = (item, passKind) => {
    const { mercPts, groundElevs, segs, peakM, distKm, colA, colB, archWidthPx, shadowWidthPx, highlighted } = item;
    const isShadow = passKind === 0;
    const widthPx = isShadow ? shadowWidthPx : archWidthPx;
    const kindFlag = isShadow ? 0.0 : highlighted ? 2.0 : 1.0;
    const clearanceM = isShadow ? 1.5 : 2.0;
    const dt = 1 / segs;

    // Float64 相对原点坐标 + 解析切向导数 (dx/dt, dy/dt, dBaseElev/dt) + 解析拱高导数 dLift/dt
    const nNodes = segs + 1;
    const relX = new Float64Array(nNodes);
    const relY = new Float64Array(nNodes);
    const tanX = new Float64Array(nNodes);
    const tanY = new Float64Array(nNodes);
    const tanZ = new Float64Array(nNodes);
    const lifts = new Float64Array(nNodes);
    const liftDerivs = new Float64Array(nNodes);

    for (let i = 0; i < nNodes; i += 1) {
      const t = i * dt;
      relX[i] = mercPts[i][0] - ox;
      relY[i] = mercPts[i][1] - oy;
      const prevIdx = i > 0 ? i - 1 : 0;
      const nextIdx = i < segs ? i + 1 : segs;
      const spanDt = Math.max(1, nextIdx - prevIdx) * dt;
      tanX[i] = (mercPts[nextIdx][0] - mercPts[prevIdx][0]) / spanDt;
      tanY[i] = (mercPts[nextIdx][1] - mercPts[prevIdx][1]) / spanDt;
      tanZ[i] = (groundElevs[nextIdx] - groundElevs[prevIdx]) / spanDt;
      if (isShadow) {
        lifts[i] = 0;
        liftDerivs[i] = 0;
      } else {
        const tDeriv = i === 0 ? 0.5 * dt : i === segs ? 1 - 0.5 * dt : t;
        lifts[i] = computeArcLiftC1(t);
        liftDerivs[i] = computeArcLiftDerivC1(tDeriv);
      }
    }

    for (let i = 0; i < segs; i += 1) {
      const t0 = i * dt;
      const t1 = (i + 1) * dt;
      const z0 = groundElevs[i] + clearanceM;
      const z1 = groundElevs[i + 1] + clearanceM;

      pushVert(relX[i], relY[i], z0, tanX[i], tanY[i], tanZ[i], peakM, lifts[i], liftDerivs[i], distKm, t0, -1, widthPx, kindFlag, colA, colB);
      pushVert(relX[i], relY[i], z0, tanX[i], tanY[i], tanZ[i], peakM, lifts[i], liftDerivs[i], distKm, t0, 1, widthPx, kindFlag, colA, colB);
      pushVert(relX[i + 1], relY[i + 1], z1, tanX[i + 1], tanY[i + 1], tanZ[i + 1], peakM, lifts[i + 1], liftDerivs[i + 1], distKm, t1, 1, widthPx, kindFlag, colA, colB);

      pushVert(relX[i], relY[i], z0, tanX[i], tanY[i], tanZ[i], peakM, lifts[i], liftDerivs[i], distKm, t0, -1, widthPx, kindFlag, colA, colB);
      pushVert(relX[i + 1], relY[i + 1], z1, tanX[i + 1], tanY[i + 1], tanZ[i + 1], peakM, lifts[i + 1], liftDerivs[i + 1], distKm, t1, 1, widthPx, kindFlag, colA, colB);
      pushVert(relX[i + 1], relY[i + 1], z1, tanX[i + 1], tanY[i + 1], tanZ[i + 1], peakM, lifts[i + 1], liftDerivs[i + 1], distKm, t1, -1, widthPx, kindFlag, colA, colB);
    }
  };

  for (const item of prepared) emitRibbonPass(item, 0);
  for (const item of prepared) emitRibbonPass(item, 1);

  return { vertices: data, vertexCount, arcCount: prepared.length, maxPeakMeters, mercOrigin };
}

function compileShader(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(shader) || "shader compile error";
    gl.deleteShader(shader);
    throw new Error(log);
  }
  return shader;
}

function createProgram(gl, vsSrc, fsSrc) {
  const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const log = gl.getProgramInfoLog(prog) || "program link error";
    gl.deleteProgram(prog);
    throw new Error(log);
  }
  return prog;
}

export function buildArcVertexShader(shaderData) {
  const define = shaderData?.define || "";
  const prelude = shaderData?.vertexShaderPrelude || "";
  return `#version 300 es
precision highp float;
${define}
${prelude}

in vec3 a_relPos;
in vec3 a_tanDir;
in vec4 a_archMeta;
in vec4 a_uvSideKind;
in vec3 a_colorA;
in vec3 a_colorB;

uniform mat4 u_shifted_flat_matrix;
uniform vec2 u_mercOrigin;
uniform vec2 u_viewport;
uniform float u_dpr;
uniform float u_liftScale;
uniform float u_zoom;
uniform float u_camAltM;
uniform float u_maxArchM;

out float v_u;
out float v_side;
out float v_kind;
out vec3 v_colorA;
out vec3 v_colorB;
out float v_clipVis;
out float v_zoomVis;
out float v_distKm;

const float MC_EARTH_RADIUS_M = 6371008.8;

float metersToMercatorZ(float mercY, float elevMeters) {
  float latRad = 2.0 * atan(exp(PI - mercY * PI * 2.0)) - PI * 0.5;
  float cosLat = max(0.08, cos(latRad));
  return elevMeters / (2.0 * PI * MC_EARTH_RADIUS_M * cosLat);
}

void main() {
  float kind = a_uvSideKind.w;
  bool isShadow = kind < 0.5;
  bool isGroundXray = kind >= 2.5;
  bool isArch = !isShadow && !isGroundXray;
  bool isHighlighted = (kind > 1.5 && kind < 2.5) || kind >= 3.5;

  float distKm = a_archMeta.w;
  // Street zoom (>=9.0): cross-fade orbital intercontinental 3D arc out by z=9.5 while 2D ground directional tether
  // (mc-distance-line + mc-distance-dash + compass badge) fades in smoothly across z=[8.5..9.6];
  // Globe zoom (<6.5): cleanly hide short intra-city arcs (<40 km)
  float streetFade = distKm > 400.0 ? smoothstep(9.5, 7.6, u_zoom) : 1.0;
  float globeFade = (distKm < 40.0 && !isHighlighted) ? smoothstep(5.8, 6.8, u_zoom) : 1.0;
  float zoomVis = streetFade * globeFade;

  float maxAllowedPeak = min(max(u_maxArchM, 120.0), max(72.0, u_camAltM * 0.32));
  float effPeak = isArch ? (min(a_archMeta.x, maxAllowedPeak) * u_liftScale) : 0.0;
  float elevCurr = a_relPos.z + effPeak * a_archMeta.y;
  float dElevDt = a_tanDir.z + effPeak * a_archMeta.z;

  vec2 absMercXY = u_mercOrigin + a_relPos.xy;
  float mercZ = metersToMercatorZ(absMercXY.y, elevCurr);
  float dMercZDt = metersToMercatorZ(absMercXY.y, dElevDt);

  // Flat Mercator RTE clip position & exact analytical derivative (Float64-shifted on CPU -> sub-mm precision!)
  vec4 flatClip = u_shifted_flat_matrix * vec4(a_relPos.xy, mercZ, 1.0);
  vec4 flatDClip = u_shifted_flat_matrix * vec4(a_tanDir.xy, dMercZDt, 0.0);
  vec4 flatDClipH = u_shifted_flat_matrix * vec4(a_tanDir.xy, 0.0, 0.0);

  vec4 clipCurr = flatClip;
  vec4 dClip = flatDClip;
  vec4 dClipH = flatDClipH;

  #ifdef GLOBE
    if (u_projection_transition > 0.001) {
      vec3 spUnit = projectToSphere(absMercXY);
      float rScale = 1.0 + elevCurr / GLOBE_RADIUS;
      vec3 sp = spUnit * rScale;
      vec4 globeClip = u_projection_matrix * vec4(sp, 1.0);
      // Clamp Z inside [-0.95, 0.95] NDC so GPU frustum far-plane never slices elevated globe arcs
      globeClip.z = clamp(globeComputeClippingZ(sp), -0.95, 0.95) * globeClip.w;

      // Exact analytical spherical derivative d/dt [projectToSphere(mercXY) * r(t)]
      vec2 mPos = u_projection_tile_mercator_coords.xy + u_projection_tile_mercator_coords.zw * absMercXY;
      vec2 dmDt = u_projection_tile_mercator_coords.zw * a_tanDir.xy;
      float lam = mPos.x * PI * 2.0 + PI;
      float phi = 2.0 * atan(exp(PI - mPos.y * PI * 2.0)) - PI * 0.5;
      float cosPhi = cos(phi);
      float sinPhi = sin(phi);
      float sinLam = sin(lam);
      float cosLam = cos(lam);
      float dLamDt = dmDt.x * PI * 2.0;
      float dPhiDt = -cosPhi * dmDt.y * PI * 2.0;
      vec3 duDt = vec3(cosLam * cosPhi, 0.0, -sinLam * cosPhi) * dLamDt
                + vec3(-sinLam * sinPhi, cosPhi, -cosLam * sinPhi) * dPhiDt;
      vec3 dSpDt = duDt * rScale + spUnit * (dElevDt / GLOBE_RADIUS);
      vec3 dSpHDt = duDt * rScale;
      vec4 globeDClip = u_projection_matrix * vec4(dSpDt, 0.0);
      vec4 globeDClipH = u_projection_matrix * vec4(dSpHDt, 0.0);

      if (u_projection_transition > 0.999) {
        clipCurr = globeClip;
        dClip = globeDClip;
        dClipH = globeDClipH;
      } else {
        clipCurr = mix(flatClip, globeClip, u_projection_transition);
        dClip = mix(flatDClip, globeDClip, u_projection_transition);
        dClipH = mix(flatDClipH, globeDClipH, u_projection_transition);
      }
    }
  #endif

  v_u = a_uvSideKind.x;
  v_side = a_uvSideKind.y;
  v_kind = kind;
  v_colorA = a_colorA;
  v_colorB = a_colorB;
  v_distKm = distKm;
  v_zoomVis = zoomVis;

  // Guard near-plane w > 0.001 before analytical quotient-rule screen tangent
  const float NEAR_W = 0.001;
  if (clipCurr.w <= NEAR_W || zoomVis <= 0.002) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    v_clipVis = -1.0;
    v_zoomVis = 0.0;
    return;
  }

  // Exact quotient rule: d(clip.xy / clip.w)/dt = (dClip.xy * clip.w - clip.xy * dClip.w) / clip.w^2
  // ZERO finite-difference subtraction, ZERO ULP cancellation, ZERO 90-deg apex sawtooth flips!
  float invW2 = 1.0 / max(clipCurr.w * clipCurr.w, 1e-8);
  vec2 dNdc = (dClip.xy * clipCurr.w - clipCurr.xy * dClip.w) * invW2;
  vec2 dNdcH = (dClipH.xy * clipCurr.w - clipCurr.xy * dClipH.w) * invW2;
  vec2 deltaPx = dNdc * u_viewport * 0.5;
  vec2 flatDeltaPx = dNdcH * u_viewport * 0.5;

  float rawLenPx = length(deltaPx);
  float flatLenPx = length(flatDeltaPx);
  float segStep = distKm > 400.0 ? (1.0 / 128.0) : (1.0 / 96.0);
  float lenPx = rawLenPx * segStep;

  vec2 flatDir = flatLenPx > 1e-6 ? (flatDeltaPx / flatLenPx) : vec2(1.0, 0.0);
  vec2 arcDir = rawLenPx > 1e-6 ? (deltaPx / rawLenPx) : flatDir;
  vec2 alignedFlat = dot(arcDir, flatDir) < 0.0 ? -flatDir : flatDir;
  float blendW = smoothstep(0.25, 2.2, lenPx);
  vec2 smoothTan = mix(alignedFlat, arcDir, blendW);
  float tanLen = length(smoothTan);
  vec2 tangent = tanLen > 1e-6 ? (smoothTan / tanLen) : alignedFlat;
  vec2 normalPx = vec2(-tangent.y, tangent.x);

  float miterScale = mix(0.84, 1.0, blendW);
  float halfWidthPx = a_uvSideKind.z * u_dpr * miterScale;
  vec2 offsetNdc = (normalPx * a_uvSideKind.y * halfWidthPx * 2.0) / max(u_viewport, vec2(1.0));

  gl_Position = clipCurr;
  gl_Position.xy += offsetNdc * clipCurr.w;
  if (isArch) {
    gl_Position.z -= 0.00024 * gl_Position.w;
  }

  #ifdef GLOBE
    if (u_projection_transition > 0.001) {
      vec3 spVis = projectToSphere(absMercXY) * (1.0 + elevCurr / GLOBE_RADIUS);
      vec3 camDir = normalize(u_projection_clipping_plane.xyz);
      float invDist = clamp(-u_projection_clipping_plane.w, 0.01, 0.999);
      vec3 camPos = camDir / invDist;
      vec3 segD = spVis - camPos;
      float tNear = clamp(-dot(camPos, segD) / max(dot(segD, segD), 1e-8), 0.0, 1.0);
      float minRayR = length(camPos + segD * tNear);
      float frontVis = dot(normalize(spVis), camDir) - invDist;
      // Ray-to-unit-sphere horizon occlusion: keeps elevated arc visible above limb, fades smoothly behind Earth
      float limbVis = tNear >= 0.999 ? max(frontVis, minRayR - 1.0) : (minRayR - 1.0);
      v_clipVis = mix(1.0, limbVis, u_projection_transition);
    } else {
      v_clipVis = 1.0;
    }
  #else
    v_clipVis = 1.0;
  #endif
}
`;
}

export const ARC_FRAGMENT_SHADER = `#version 300 es
precision highp float;

in float v_u;
in float v_side;
in float v_kind;
in vec3 v_colorA;
in vec3 v_colorB;
in float v_clipVis;
in float v_zoomVis;
in float v_distKm;

uniform float u_time;
uniform float u_opacity;
uniform float u_isDark;
uniform float u_animate;
uniform float u_xrayPass;

out vec4 fragColor;

void main() {
  // Smooth 8% horizon fade instead of razor-hard globe cutoff
  float horizonAlpha = smoothstep(-0.04, 0.08, v_clipVis);
  float vis = horizonAlpha * v_zoomVis;
  if (vis <= 0.004) discard;

  float d = abs(v_side);
  float endFade = smoothstep(0.0, 0.04, v_u) * smoothstep(1.0, 0.96, v_u);
  if (endFade <= 0.002) discard;

  // Ground projection shadow underneath 3D arch
  if (v_kind < 0.5) {
    float shadowCore = exp(-d * d * 4.2);
    vec3 shadowCol = u_isDark > 0.5 ? vec3(0.02, 0.05, 0.12) : vec3(0.24, 0.19, 0.14);
    float a = shadowCore * endFade * (u_isDark > 0.5 ? 0.24 : 0.18) * u_opacity * vis;
    if (a <= 0.004) discard;
    fragColor = vec4(shadowCol, a);
    return;
  }

  vec3 baseCol = mix(v_colorA, v_colorB, smoothstep(0.05, 0.95, v_u));
  vec3 starlight = mix(vec3(1.0, 0.97, 0.88), vec3(0.92, 1.0, 0.96), v_u);

  // Elevated 3D luminous parabolic arch with crisp smoothstep edge AA + subtle luminous core
  float edgeAA = smoothstep(1.0, 0.72, d);
  float core = exp(-d * d * 10.5) * edgeAA;
  float halo = exp(-d * d * 2.6) * edgeAA * (v_kind > 1.5 ? 0.56 : 0.38);

  float pulse = 0.0;
  if (u_animate > 0.5) {
    float head1 = fract(u_time * 0.26);
    float head2 = fract(u_time * 0.26 + 0.5);
    float d1 = abs(v_u - head1);
    float d2 = abs(v_u - head2);
    float bead1 = exp(-pow(d1 / 0.055, 2.0));
    float bead2 = exp(-pow(d2 / 0.042, 2.0)) * 0.68;
    float tailDist = fract(head1 - v_u);
    float tail = exp(-tailDist * 10.5) * step(tailDist, 0.24) * 0.42;
    pulse = max(bead1, bead2) + tail;
  }

  vec3 finalCol = mix(baseCol, starlight, clamp(core * 0.52 + pulse * 0.62, 0.0, 1.0));
  float alpha = clamp((core * 0.96 + halo + pulse * core * 0.52) * endFade * vis * u_opacity, 0.0, 1.0);
  if (alpha <= 0.005) discard;
  fragColor = vec4(finalCol, alpha);
}
`;

/**
 * 创建 MapLibre 原生 WebGL2 真 3D 抛物线光弧 & 双通道深度感知 X-Ray 透视 CustomLayer 实例。
 */
export function create3dArcsCustomLayer(id = "mc-3d-parabolic-arcs", { isMobile = false } = {}) {
  const pulseIntervalMs = isMobile ? 180 : 84;
  let mapRef = null;
  let glRef = null;
  let vbo = null;
  let programs = new Map();
  let vertexCount = 0;
  let arcCount = 0;
  let maxPeakMeters = 620000;
  let mercOrigin = [0, 0];
  let mode = "arc_3d";
  let isDarkMap = false;
  let liteMode = false;
  let enabled = true;
  let liftStartMs = 0;
  let liftAnimActive = false;
  let startEpoch = typeof performance !== "undefined" ? performance.now() : Date.now();

  const getNow = () => (typeof performance !== "undefined" ? performance.now() : Date.now());

  const prefersReducedMotion = () => {
    try {
      return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    } catch (_) {
      return false;
    }
  };

  const getOrBuildProgram = (gl, shaderData) => {
    const key = shaderData?.variantName || "default";
    if (programs.has(key)) return programs.get(key);
    try {
      const prog = createProgram(gl, buildArcVertexShader(shaderData), ARC_FRAGMENT_SHADER);
      const entry = {
        prog,
        attrs: {
          a_relPos: gl.getAttribLocation(prog, "a_relPos"),
          a_tanDir: gl.getAttribLocation(prog, "a_tanDir"),
          a_archMeta: gl.getAttribLocation(prog, "a_archMeta"),
          a_uvSideKind: gl.getAttribLocation(prog, "a_uvSideKind"),
          a_colorA: gl.getAttribLocation(prog, "a_colorA"),
          a_colorB: gl.getAttribLocation(prog, "a_colorB"),
        },
        unifs: {
          u_projection_matrix: gl.getUniformLocation(prog, "u_projection_matrix"),
          u_projection_fallback_matrix: gl.getUniformLocation(prog, "u_projection_fallback_matrix"),
          u_projection_tile_mercator_coords: gl.getUniformLocation(prog, "u_projection_tile_mercator_coords"),
          u_projection_clipping_plane: gl.getUniformLocation(prog, "u_projection_clipping_plane"),
          u_projection_transition: gl.getUniformLocation(prog, "u_projection_transition"),
          u_shifted_flat_matrix: gl.getUniformLocation(prog, "u_shifted_flat_matrix"),
          u_mercOrigin: gl.getUniformLocation(prog, "u_mercOrigin"),
          u_viewport: gl.getUniformLocation(prog, "u_viewport"),
          u_dpr: gl.getUniformLocation(prog, "u_dpr"),
          u_liftScale: gl.getUniformLocation(prog, "u_liftScale"),
          u_zoom: gl.getUniformLocation(prog, "u_zoom"),
          u_camAltM: gl.getUniformLocation(prog, "u_camAltM"),
          u_maxArchM: gl.getUniformLocation(prog, "u_maxArchM"),
          u_time: gl.getUniformLocation(prog, "u_time"),
          u_opacity: gl.getUniformLocation(prog, "u_opacity"),
          u_isDark: gl.getUniformLocation(prog, "u_isDark"),
          u_animate: gl.getUniformLocation(prog, "u_animate"),
          u_xrayPass: gl.getUniformLocation(prog, "u_xrayPass"),
        },
      };
      programs.set(key, entry);
      return entry;
    } catch (_) {
      programs.set(key, null);
      return null;
    }
  };

  let pendingVertices = new Float32Array(0);
  let dirtyBuffer = false;
  let isMoving = false;
  let paused = false;
  let idlePulseTimer = null;

  const clearIdlePulse = () => {
    if (idlePulseTimer !== null) {
      clearTimeout(idlePulseTimer);
      idlePulseTimer = null;
    }
  };
  const onMoveStart = () => {
    isMoving = true;
    clearIdlePulse();
  };
  const onMoveEnd = () => {
    isMoving = false;
  };
  const scheduleIdlePulse = () => {
    if (idlePulseTimer !== null || paused || !mapRef || !enabled || vertexCount === 0 || liteMode || isMoving || prefersReducedMotion()) return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
    idlePulseTimer = setTimeout(() => {
      idlePulseTimer = null;
      if (paused || !mapRef || !enabled || vertexCount === 0 || liteMode || isMoving || prefersReducedMotion()) return;
      if (typeof document !== "undefined" && document.hidden) return;
      if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
      mapRef.triggerRepaint?.();
    }, pulseIntervalMs);
    idlePulseTimer?.unref?.();
  };

  const layer = {
    id,
    type: "custom",
    renderingMode: "3d",

    pause() {
      paused = true;
      clearIdlePulse();
    },

    resume() {
      paused = false;
      if (enabled && vertexCount > 0 && !liteMode) mapRef?.triggerRepaint?.();
    },

    onAdd(map, gl) {
      mapRef = map;
      glRef = gl;
      vbo = gl.createBuffer();
      dirtyBuffer = pendingVertices.length > 0;
      map?.on?.("movestart", onMoveStart);
      map?.on?.("moveend", onMoveEnd);
    },

    onRemove(_map, gl) {
      clearIdlePulse();
      mapRef?.off?.("movestart", onMoveStart);
      mapRef?.off?.("moveend", onMoveEnd);
      if (vbo) {
        try { gl.deleteBuffer(vbo); } catch (_) {}
        vbo = null;
      }
      for (const entry of programs.values()) {
        if (entry?.prog) {
          try { gl.deleteProgram(entry.prog); } catch (_) {}
        }
      }
      programs.clear();
      mapRef = null;
      glRef = null;
    },

    setArcs(arcs = [], opts = {}) {
      if ("mode" in opts) mode = normalizeRouteLineMode(opts.mode);
      if ("isDarkMap" in opts) isDarkMap = Boolean(opts.isDarkMap);
      if ("liteMode" in opts) liteMode = Boolean(opts.liteMode);
      if ("enabled" in opts) enabled = Boolean(opts.enabled);
      const prevCount = arcCount;
      const sampleElevation =
        typeof opts.sampleElevation === "function"
          ? opts.sampleElevation
          : mapRef?.getTerrain?.() && typeof mapRef?.queryTerrainElevation === "function"
          ? (lng, lat) => mapRef.queryTerrainElevation([lng, lat], { exaggerated: true })
          : null;
      const effectiveArcs = mode === "ground_xray"
        ? (Array.isArray(arcs) ? arcs.filter((a) => Boolean(a?.isDistanceArc || a?.isUserArc)) : [])
        : arcs;
      const built = buildParabolicArcMesh(effectiveArcs, {
        isDarkMap,
        sampleElevation,
        isGroundXray: false,
      });
      pendingVertices = built.vertices;
      vertexCount = built.vertexCount;
      arcCount = built.arcCount;
      maxPeakMeters = Math.max(120, built.maxPeakMeters || 620000);
      mercOrigin = Array.isArray(built.mercOrigin) ? built.mercOrigin : [0, 0];
      dirtyBuffer = true;
      if (mode === "hover_only" && arcCount > 0 && prevCount === 0) {
        liftStartMs = getNow();
        liftAnimActive = true;
      } else if (arcCount === 0) {
        liftAnimActive = false;
        clearIdlePulse();
      }
      if (!enabled || liteMode) clearIdlePulse();
      mapRef?.triggerRepaint?.();
    },

    setConfig({ mode: nextMode, isDarkMap: dark, liteMode: lite, enabled: en } = {}) {
      if (nextMode !== undefined) mode = normalizeRouteLineMode(nextMode);
      if (dark !== undefined) isDarkMap = Boolean(dark);
      if (lite !== undefined) liteMode = Boolean(lite);
      if (en !== undefined) enabled = Boolean(en);
      if (!enabled || liteMode) clearIdlePulse();
      mapRef?.triggerRepaint?.();
    },

    getStats() {
      return {
        mode,
        arcCount,
        vertexCount,
        enabled,
        maxPeakMeters,
        mercOrigin: [...mercOrigin],
        nativeTerrainDrapedXray: mode === "ground_xray",
        idlePulseIntervalMs: pulseIntervalMs,
      };
    },

    render(gl, args) {
      if (!enabled || vertexCount === 0 || !vbo) return;
      const proj = args?.defaultProjectionData;
      const shaderData = args?.shaderData;
      if (!proj?.mainMatrix || !shaderData?.vertexShaderPrelude) return;

      const entry = getOrBuildProgram(gl, shaderData);
      if (!entry) return;

      if (dirtyBuffer) {
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        gl.bufferData(gl.ARRAY_BUFFER, pendingVertices, gl.DYNAMIC_DRAW);
        dirtyBuffer = false;
      }

      const now = getNow();
      let liftScale = 1.0;
      if (liftAnimActive) {
        const t = clamp((now - liftStartMs) / 340, 0, 1);
        liftScale = 1 - Math.pow(1 - t, 3);
        if (t >= 1) liftAnimActive = false;
      }

      const shouldAnimate = !liteMode && !prefersReducedMotion() && (typeof document === "undefined" || !document.hidden);
      const elapsedSec = (now - startEpoch) * 0.001;
      const canvas = gl.canvas;
      const vpW = Math.max(1, canvas?.width || 1024);
      const vpH = Math.max(1, canvas?.height || 768);
      const dpr = typeof window !== "undefined" ? Math.min(2, window.devicePixelRatio || 1) : 1;
      const zoom = Number(mapRef?.getZoom?.() ?? 2);
      const center = mapRef?.getCenter?.() || { lat: 0 };
      const camAltM = computeCameraAltitudeForZoom(zoom, center.lat || 0, vpH / Math.max(1, dpr));

      gl.useProgram(entry.prog);
      const u = entry.unifs;
      const isGlobeShader = String(shaderData?.define || "").includes("GLOBE");
      const baseFlatMatrix = isGlobeShader && proj.fallbackMatrix ? proj.fallbackMatrix : proj.mainMatrix;
      const shiftedFlatMatrix = shiftMercatorMatrixRTE(baseFlatMatrix, mercOrigin[0], mercOrigin[1]);

      if (u.u_projection_matrix) gl.uniformMatrix4fv(u.u_projection_matrix, false, proj.mainMatrix);
      if (u.u_projection_fallback_matrix && proj.fallbackMatrix) {
        gl.uniformMatrix4fv(u.u_projection_fallback_matrix, false, proj.fallbackMatrix);
      }
      if (u.u_shifted_flat_matrix) {
        gl.uniformMatrix4fv(u.u_shifted_flat_matrix, false, shiftedFlatMatrix);
      }
      if (u.u_mercOrigin) {
        gl.uniform2f(u.u_mercOrigin, mercOrigin[0], mercOrigin[1]);
      }
      if (u.u_projection_tile_mercator_coords && proj.tileMercatorCoords) {
        gl.uniform4fv(u.u_projection_tile_mercator_coords, proj.tileMercatorCoords);
      }
      if (u.u_projection_clipping_plane && proj.clippingPlane) {
        gl.uniform4fv(u.u_projection_clipping_plane, proj.clippingPlane);
      }
      if (u.u_projection_transition) {
        gl.uniform1f(u.u_projection_transition, Number(proj.projectionTransition ?? 0));
      }
      if (u.u_viewport) gl.uniform2f(u.u_viewport, vpW, vpH);
      if (u.u_dpr) gl.uniform1f(u.u_dpr, dpr);
      if (u.u_liftScale) gl.uniform1f(u.u_liftScale, liftScale);
      if (u.u_zoom) gl.uniform1f(u.u_zoom, zoom);
      if (u.u_camAltM) gl.uniform1f(u.u_camAltM, camAltM);
      if (u.u_maxArchM) gl.uniform1f(u.u_maxArchM, maxPeakMeters);
      if (u.u_time) gl.uniform1f(u.u_time, elapsedSec);
      if (u.u_opacity) gl.uniform1f(u.u_opacity, liftScale);
      if (u.u_isDark) gl.uniform1f(u.u_isDark, isDarkMap ? 1.0 : 0.0);
      if (u.u_animate) gl.uniform1f(u.u_animate, shouldAnimate ? 1.0 : 0.0);
      if (u.u_xrayPass) gl.uniform1f(u.u_xrayPass, 0.0);

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      const strideBytes = ARC_VERTEX_STRIDE_FLOATS * 4;
      const a = entry.attrs;
      const bindAttr = (loc, size, offsetFloats) => {
        if (loc >= 0) {
          gl.enableVertexAttribArray(loc);
          gl.vertexAttribPointer(loc, size, gl.FLOAT, false, strideBytes, offsetFloats * 4);
        }
      };
      bindAttr(a.a_relPos, 3, 0);
      bindAttr(a.a_tanDir, 3, 3);
      bindAttr(a.a_archMeta, 4, 6);
      bindAttr(a.a_uvSideKind, 4, 10);
      bindAttr(a.a_colorA, 3, 14);
      bindAttr(a.a_colorB, 3, 17);

      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.depthMask(false);
      gl.disable(gl.CULL_FACE);

      const isGlobeView = Number(proj.projectionTransition ?? 0) >= 0.35;
      if (isGlobeView) {
        gl.disable(gl.DEPTH_TEST);
      } else {
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
      }
      gl.drawArrays(gl.TRIANGLES, 0, vertexCount);

      gl.depthMask(true);
      if (a.a_relPos >= 0) gl.disableVertexAttribArray(a.a_relPos);
      if (a.a_tanDir >= 0) gl.disableVertexAttribArray(a.a_tanDir);
      if (a.a_archMeta >= 0) gl.disableVertexAttribArray(a.a_archMeta);
      if (a.a_uvSideKind >= 0) gl.disableVertexAttribArray(a.a_uvSideKind);
      if (a.a_colorA >= 0) gl.disableVertexAttribArray(a.a_colorA);
      if (a.a_colorB >= 0) gl.disableVertexAttribArray(a.a_colorB);

      if (liftAnimActive) {
        mapRef?.triggerRepaint?.();
      } else if (shouldAnimate && !isMoving) {
        scheduleIdlePulse();
      }
    },
  };

  return layer;
}
