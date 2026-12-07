/**
 * 陪伴地图 v2.6.0 · WebGL2 体积感羽化探索迷雾渲染器 (map-fog-of-war-gl.js)
 * (MapLibre CustomLayerInterface · 纯 WebGL2 · 0 外部依赖)
 * ----------------------------------------------------------------------------
 * 彻底替代旧版 4 顶点外框 GeoJSON (outerRing) 与模糊白斑圆点 (mc-fog-circle)：
 * - 严格使用 `gl.blendFuncSeparate(SRC_ALPHA, ONE_MINUS_SRC_ALPHA, ONE, ONE_MINUS_SRC_ALPHA)`，
 *   确保 3D 地球像素 Alpha 恒为 1.0，绝不导致星海穿透实体大陆/海洋；
 * - 逐像素对最多 48 个已解锁地点单位球向量计算高精度半角弦长大圆距离 + 多项式平滑最小 (`smin`)，
 *   叠加双倍频世界锁定的 2-Octave 球面 FBM 轻雾纹理：
 *     - 全球视角 (z < 6.5)：未探索半球覆盖清透宣纸灰蓝大气轻纱，已访城市处如云层自然散开，
 *       零巨型重叠白椭圆伪影；
 *     - 城市视角 (z >= 9)：已探索街区 100% 清透通明绝不冲淡 3D 立体建筑，未探索边缘羽化轻雾
 *       并泛起一缕克制的暖金边界微光。
 * - 关闭迷雾时 0.0 ms/帧 休眠；非 WebGL 环境可无缝降级。
 */

import { buildSphereMeshBuffers, computeSubsolarUnitVec } from "./map-globe-terminator-gl.js";
import { isPlaceUndiscovered } from "./journey-planner.js";

const DEG2RAD = Math.PI / 180;
export const MAX_FOG_LIT_PLACES = 48;

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function lngLatToMercator01(lng, lat) {
  const x = clamp((Number(lng) + 180) / 360, 0, 1);
  const clampedLat = clamp(Number(lat), -85.051129, 85.051129);
  const sinLat = Math.sin(clampedLat * DEG2RAD);
  const y = 0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI);
  return [x, clamp(y, 0, 1)];
}

/**
 * 构建 16x16 规则 UV 网格用于城市/区域平面视图的视口全覆盖投影。
 */
export function buildFlatQuadGridBuffers(steps = 16) {
  const n = Math.max(4, Math.round(steps));
  const vertCount = (n + 1) * (n + 1);
  const uvs = new Float32Array(vertCount * 2);
  let p = 0;
  for (let i = 0; i <= n; i += 1) {
    const v = i / n;
    for (let j = 0; j <= n; j += 1) {
      uvs[p++] = j / n;
      uvs[p++] = v;
    }
  }
  const indices = new Uint16Array(n * n * 6);
  let k = 0;
  for (let i = 0; i < n; i += 1) {
    for (let j = 0; j < n; j += 1) {
      const a = i * (n + 1) + j;
      const b = a + n + 1;
      indices[k++] = a;
      indices[k++] = b;
      indices[k++] = a + 1;
      indices[k++] = b;
      indices[k++] = b + 1;
      indices[k++] = a + 1;
    }
  }
  return { uvs, indices, vertexCount: vertCount, indexCount: indices.length };
}

/**
 * 从当前状态提取最多 48 个已解锁/当前地点的单位球面中心向量与清晰半径（公里），供片元着色器 `smin` 评估。
 */
export function buildFogUniformPayload(state) {
  const centers = new Float32Array(MAX_FOG_LIT_PLACES * 3);
  const radiiKm = new Float32Array(MAX_FOG_LIT_PLACES);
  const visible = Boolean(state?.showFog);
  const places = (state?.places || []).filter(
    (p) => p && Number.isFinite(Number(p.lat)) && Number.isFinite(Number(p.lng))
  );
  const currentId = state?.scene_snapshot?.place_id || "";

  const litList = [];
  for (const p of places) {
    const isCurrent = Boolean(currentId && p.place_id === currentId);
    const isLit = isCurrent || !isPlaceUndiscovered(p, state?.world, true);
    if (!isLit) continue;
    litList.push({
      lat: Number(p.lat),
      lng: Number(p.lng),
      radiusKm: isCurrent ? 1.08 : p.indoor_space_id ? 0.92 : 0.78,
      priority: isCurrent ? 3 : p.indoor_space_id ? 2 : 1,
    });
  }

  // 若当前快照坐标有效但尚未在 places 列表中命中，兜底纳入点亮核心
  const snap = state?.scene_snapshot;
  if (
    litList.length === 0 &&
    snap &&
    Number.isFinite(Number(snap.latitude)) &&
    Number.isFinite(Number(snap.longitude))
  ) {
    litList.push({ lat: Number(snap.latitude), lng: Number(snap.longitude), radiusKm: 1.08, priority: 3 });
  }

  litList.sort((a, b) => b.priority - a.priority);
  const count = Math.min(MAX_FOG_LIT_PLACES, litList.length);
  for (let i = 0; i < count; i += 1) {
    const item = litList[i];
    const vec = computeSubsolarUnitVec(item.lat, item.lng);
    centers[i * 3] = vec[0];
    centers[i * 3 + 1] = vec[1];
    centers[i * 3 + 2] = vec[2];
    radiiKm[i] = item.radiusKm;
  }

  return {
    visible,
    litCount: count,
    totalCount: places.length,
    centers,
    radiiKm,
  };
}

export const FOG_GLOBE_VS = `#version 300 es
precision highp float;

in vec3 a_spherePos;

uniform mat4 u_projection_matrix;
uniform vec4 u_projection_clipping_plane;

out vec3 v_spherePos;
out float v_clipVis;

void main() {
  vec3 pos = a_spherePos * 1.0009;
  vec4 clip = u_projection_matrix * vec4(pos, 1.0);
  float clipVal = dot(pos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w;
  clip.z = clamp(1.0 - clipVal, -0.95, 0.95) * clip.w;
  gl_Position = clip;
  v_spherePos = a_spherePos;
  v_clipVis = clipVal;
}
`;

export const FOG_FLAT_VS = `#version 300 es
precision highp float;

in vec2 a_uv;

uniform mat4 u_flat_matrix;
uniform vec4 u_mercBounds;

out vec3 v_spherePos;
out float v_clipVis;

const float PI = 3.141592653589793;

void main() {
  vec2 merc = mix(u_mercBounds.xy, u_mercBounds.zw, a_uv);
  gl_Position = u_flat_matrix * vec4(merc, 0.0, 1.0);
  float lng = (merc.x * 2.0 - 1.0) * PI;
  float lat = 2.0 * atan(exp(PI - merc.y * 2.0 * PI)) - PI * 0.5;
  float cLat = cos(lat);
  v_spherePos = vec3(sin(lng) * cLat, sin(lat), cos(lng) * cLat);
  v_clipVis = 1.0;
}
`;

export const FOG_FRAGMENT_SHADER = `#version 300 es
precision highp float;

in vec3 v_spherePos;
in float v_clipVis;

uniform int u_litCount;
uniform vec3 u_litCenters[${MAX_FOG_LIT_PLACES}];
uniform float u_litRadiiKm[${MAX_FOG_LIT_PLACES}];
uniform float u_zoom;
uniform float u_time;
uniform float u_isDark;
uniform float u_limbMask;

out vec4 fragColor;

float hash31(vec3 p) {
  p = fract(p * vec3(0.1031, 0.1030, 0.0973));
  p += dot(p, p.yxz + 33.33);
  return fract((p.x + p.y) * p.z);
}

float noise3(vec3 p) {
  vec3 i = floor(p);
  vec3 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float n000 = hash31(i + vec3(0.0, 0.0, 0.0));
  float n100 = hash31(i + vec3(1.0, 0.0, 0.0));
  float n010 = hash31(i + vec3(0.0, 1.0, 0.0));
  float n110 = hash31(i + vec3(1.0, 1.0, 0.0));
  float n001 = hash31(i + vec3(0.0, 0.0, 1.0));
  float n101 = hash31(i + vec3(1.0, 0.0, 1.0));
  float n011 = hash31(i + vec3(0.0, 1.0, 1.0));
  float n111 = hash31(i + vec3(1.0, 1.0, 1.0));
  float nx00 = mix(n000, n100, f.x);
  float nx10 = mix(n010, n110, f.x);
  float nx01 = mix(n001, n101, f.x);
  float nx11 = mix(n011, n111, f.x);
  return mix(mix(nx00, nx10, f.y), mix(nx01, nx11, f.y), f.z);
}

float fbm2(vec3 p) {
  return noise3(p) * 0.65 + noise3(p * 2.07 + vec3(13.4, -7.2, 5.1)) * 0.35;
}

float smin(float a, float b, float k) {
  float h = max(k - abs(a - b), 0.0) / max(k, 1e-4);
  return min(a, b) - h * h * k * 0.25;
}

void main() {
  if (v_clipVis < -0.002) discard;

  vec3 n = normalize(v_spherePos);
  float limbSoft = u_limbMask > 0.5 ? smoothstep(-0.002, 0.008, v_clipVis) : 1.0;

  // Dual-octave zoom-continuous 3D spherical FBM mist (zero dateline/pole seams, slow gentle drift)
  float zLvl = clamp(u_zoom * 0.52, 0.8, 7.6);
  float zBase = floor(zLvl);
  float zFrac = fract(zLvl);
  float freqA = 3.6 * pow(2.0, zBase);
  vec3 drift = vec3(u_time * 0.014, u_time * 0.009, -u_time * 0.011);
  float mist = mix(fbm2(n * freqA + drift), fbm2(n * (freqA * 2.0) + drift * 1.3), zFrac);

  float cityBlend = smoothstep(5.5, 9.5, u_zoom);
  // Globe zoom: organic ~280-360km cloud clearings; City zoom: exact landmark pockets (~0.78-1.08km)
  float globeFloorKm = 310.0 * pow(2.0, clamp(1.8 - u_zoom, -10.5, 0.7));
  float smoothK = mix(115.0, 0.42, smoothstep(2.0, 9.8, u_zoom));
  float featherKm = mix(240.0, 0.46, smoothstep(2.0, 10.2, u_zoom));

  float minSd = 20000.0;
  for (int i = 0; i < ${MAX_FOG_LIT_PLACES}; i++) {
    if (i >= u_litCount) break;
    float chord = length(n - u_litCenters[i]);
    float distKm = 12742.0176 * asin(min(1.0, 0.5 * chord));
    float rEff = max(u_litRadiiKm[i], globeFloorKm);
    float sd = distKm - rEff;
    minSd = (i == 0) ? sd : smin(minSd, sd, smoothK);
  }

  float sdWarped = minSd + (mist - 0.5) * featherKm * mix(0.55, 0.34, cityBlend);
  float fogMask = u_litCount > 0 ? smoothstep(-featherKm * 0.15, featherKm, sdWarped) : 1.0;

  // Whisper-thin warm gold frontier sheen right at the explored perimeter
  float frontier = u_litCount > 0
    ? exp(-pow((sdWarped - featherKm * 0.12) / max(featherKm * 0.32, 0.06), 2.0)) * mix(0.55, 1.0, cityBlend)
    : 0.0;

  // Palette: translucent atmospheric parchment-slate veil (never washes out explored 3D buildings!)
  vec3 lightMistA = vec3(0.84, 0.85, 0.88);
  vec3 lightMistB = vec3(0.92, 0.90, 0.86);
  vec3 darkMistA = vec3(0.08, 0.14, 0.26);
  vec3 darkMistB = vec3(0.16, 0.24, 0.38);
  vec3 veilCol = u_isDark > 0.5
    ? mix(darkMistA, darkMistB, mist)
    : mix(lightMistA, lightMistB, mist);

  vec3 frontierCol = u_isDark > 0.5 ? vec3(1.0, 0.85, 0.52) : vec3(0.84, 0.62, 0.30);

  float baseAlpha = u_isDark > 0.5
    ? mix(0.42, 0.34, cityBlend)
    : mix(0.38, 0.30, cityBlend);
  float veilAlpha = fogMask * baseAlpha * (0.78 + 0.34 * mist);
  float edgeAlpha = frontier * (u_isDark > 0.5 ? 0.22 : 0.18);

  float totalAlpha = clamp((veilAlpha + edgeAlpha) * limbSoft, 0.0, u_isDark > 0.5 ? 0.48 : 0.44);
  if (totalAlpha <= 0.004) discard;

  vec3 finalCol = mix(veilCol, frontierCol, clamp(edgeAlpha / max(totalAlpha, 1e-4), 0.0, 0.72));
  fragColor = vec4(finalCol, totalAlpha);
}
`;

function buildProgram(gl, vsSrc, fsSrc) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const msg = gl.getShaderInfoLog(sh) || "fog shader compile error";
      gl.deleteShader(sh);
      throw new Error(msg);
    }
    return sh;
  };
  const vs = compile(gl.VERTEX_SHADER, vsSrc);
  const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
  const prog = gl.createProgram();
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    const msg = gl.getProgramInfoLog(prog) || "fog program link error";
    gl.deleteProgram(prog);
    throw new Error(msg);
  }
  return prog;
}

function collectSharedUniforms(gl, prog) {
  return {
    u_litCount: gl.getUniformLocation(prog, "u_litCount"),
    u_litCenters: gl.getUniformLocation(prog, "u_litCenters"),
    u_litRadiiKm: gl.getUniformLocation(prog, "u_litRadiiKm"),
    u_zoom: gl.getUniformLocation(prog, "u_zoom"),
    u_time: gl.getUniformLocation(prog, "u_time"),
    u_isDark: gl.getUniformLocation(prog, "u_isDark"),
    u_limbMask: gl.getUniformLocation(prog, "u_limbMask"),
  };
}

export function createFogOfWarCustomLayer(
  id = "mc-fog-of-war-gl",
  { latBands = 40, lonBands = 80, isMobile = false } = {}
) {
  const meshLat = Math.max(16, Math.round(Number(latBands) || 40));
  const meshLon = Math.max(32, Math.round(Number(lonBands) || 80));
  const pulseIntervalMs = isMobile ? 220 : 90;
  let mapRef = null;
  let globeProg = null;
  let flatProg = null;
  let sphereVbo = null;
  let sphereIbo = null;
  let sphereIndexCount = 0;
  let flatVbo = null;
  let flatIbo = null;
  let flatIndexCount = 0;
  let globeLocs = null;
  let flatLocs = null;
  let ready = false;

  let visible = false;
  let isDarkMap = false;
  let liteMode = false;
  let litCount = 0;
  let litCenters = new Float32Array(MAX_FOG_LIT_PLACES * 3);
  let litRadiiKm = new Float32Array(MAX_FOG_LIT_PLACES);
  const startEpoch = typeof performance !== "undefined" ? performance.now() : Date.now();

  const prefersReducedMotion = () => {
    try {
      return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    } catch (_) {
      return false;
    }
  };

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
    if (idlePulseTimer !== null || paused || !mapRef || !ready || !visible || liteMode || isMoving || prefersReducedMotion()) return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
    idlePulseTimer = setTimeout(() => {
      idlePulseTimer = null;
      if (paused || !mapRef || !ready || !visible || liteMode || isMoving || prefersReducedMotion()) return;
      if (typeof document !== "undefined" && document.hidden) return;
      if (typeof mapRef.areTilesLoaded === "function" && !mapRef.areTilesLoaded()) return;
      mapRef.triggerRepaint?.();
    }, pulseIntervalMs);
    idlePulseTimer?.unref?.();
  };

  return {
    id,
    type: "custom",
    renderingMode: "2d",

    isReady() {
      return ready;
    },

    pause() {
      paused = true;
      clearIdlePulse();
    },

    resume() {
      paused = false;
      if (ready && visible && !liteMode) mapRef?.triggerRepaint?.();
    },

    updateFog(state, { isDarkMap: dark = undefined, liteMode: lite = undefined } = {}) {
      const payload = buildFogUniformPayload(state);
      visible = payload.visible;
      litCount = payload.litCount;
      litCenters = payload.centers;
      litRadiiKm = payload.radiiKm;
      if (dark !== undefined) isDarkMap = Boolean(dark);
      if (lite !== undefined) liteMode = Boolean(lite);
      if (!visible || liteMode) clearIdlePulse();
      mapRef?.triggerRepaint?.();
      return payload;
    },

    onAdd(map, gl) {
      mapRef = map;
      map?.on?.("movestart", onMoveStart);
      map?.on?.("moveend", onMoveEnd);
      try {
        globeProg = buildProgram(gl, FOG_GLOBE_VS, FOG_FRAGMENT_SHADER);
        flatProg = buildProgram(gl, FOG_FLAT_VS, FOG_FRAGMENT_SHADER);

        const sphere = buildSphereMeshBuffers(meshLat, meshLon);
        sphereIndexCount = sphere.indexCount;
        sphereVbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, sphereVbo);
        gl.bufferData(gl.ARRAY_BUFFER, sphere.positions, gl.STATIC_DRAW);
        sphereIbo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, sphereIbo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, sphere.indices, gl.STATIC_DRAW);

        const quad = buildFlatQuadGridBuffers(16);
        flatIndexCount = quad.indexCount;
        flatVbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, flatVbo);
        gl.bufferData(gl.ARRAY_BUFFER, quad.uvs, gl.STATIC_DRAW);
        flatIbo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, flatIbo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, quad.indices, gl.STATIC_DRAW);

        globeLocs = {
          a_spherePos: gl.getAttribLocation(globeProg, "a_spherePos"),
          u_projection_matrix: gl.getUniformLocation(globeProg, "u_projection_matrix"),
          u_projection_clipping_plane: gl.getUniformLocation(globeProg, "u_projection_clipping_plane"),
          ...collectSharedUniforms(gl, globeProg),
        };
        flatLocs = {
          a_uv: gl.getAttribLocation(flatProg, "a_uv"),
          u_flat_matrix: gl.getUniformLocation(flatProg, "u_flat_matrix"),
          u_mercBounds: gl.getUniformLocation(flatProg, "u_mercBounds"),
          ...collectSharedUniforms(gl, flatProg),
        };
        ready = true;
      } catch (_) {
        ready = false;
      }
    },

    onRemove(_map, gl) {
      clearIdlePulse();
      mapRef?.off?.("movestart", onMoveStart);
      mapRef?.off?.("moveend", onMoveEnd);
      ready = false;
      for (const b of [sphereVbo, sphereIbo, flatVbo, flatIbo]) {
        if (b) { try { gl.deleteBuffer(b); } catch (_) {} }
      }
      for (const p of [globeProg, flatProg]) {
        if (p) { try { gl.deleteProgram(p); } catch (_) {} }
      }
      sphereVbo = sphereIbo = flatVbo = flatIbo = null;
      globeProg = flatProg = null;
      mapRef = null;
    },

    render(gl, args) {
      if (!ready || !visible || !globeProg || !flatProg) return;
      const proj = args?.defaultProjectionData;
      if (!proj?.mainMatrix) return;

      const z = Number(mapRef?.getZoom?.() ?? 2);
      const transition = Number(proj.projectionTransition ?? 0);
      const useGlobe = transition > 0.35;

      const now = typeof performance !== "undefined" ? performance.now() : Date.now();
      const shouldAnimate = !liteMode && !prefersReducedMotion() && (typeof document === "undefined" || !document.hidden);
      const elapsedSec = shouldAnimate ? (now - startEpoch) * 0.001 : 0;

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);
      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.CULL_FACE);

      const uploadShared = (locs, limbMask) => {
        if (locs.u_litCount) gl.uniform1i(locs.u_litCount, litCount);
        if (locs.u_litCenters) gl.uniform3fv(locs.u_litCenters, litCenters);
        if (locs.u_litRadiiKm) gl.uniform1fv(locs.u_litRadiiKm, litRadiiKm);
        if (locs.u_zoom) gl.uniform1f(locs.u_zoom, z);
        if (locs.u_time) gl.uniform1f(locs.u_time, elapsedSec);
        if (locs.u_isDark) gl.uniform1f(locs.u_isDark, isDarkMap ? 1.0 : 0.0);
        if (locs.u_limbMask) gl.uniform1f(locs.u_limbMask, limbMask);
      };

      if (useGlobe) {
        gl.useProgram(globeProg);
        if (globeLocs.u_projection_matrix) gl.uniformMatrix4fv(globeLocs.u_projection_matrix, false, proj.mainMatrix);
        if (globeLocs.u_projection_clipping_plane && proj.clippingPlane) {
          gl.uniform4fv(globeLocs.u_projection_clipping_plane, proj.clippingPlane);
        }
        uploadShared(globeLocs, 1.0);
        gl.bindBuffer(gl.ARRAY_BUFFER, sphereVbo);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, sphereIbo);
        if (globeLocs.a_spherePos >= 0) {
          gl.enableVertexAttribArray(globeLocs.a_spherePos);
          gl.vertexAttribPointer(globeLocs.a_spherePos, 3, gl.FLOAT, false, 0, 0);
        }
        gl.drawElements(gl.TRIANGLES, sphereIndexCount, gl.UNSIGNED_SHORT, 0);
        if (globeLocs.a_spherePos >= 0) gl.disableVertexAttribArray(globeLocs.a_spherePos);
      } else {
        const flatMat = transition > 0.001 && proj.fallbackMatrix ? proj.fallbackMatrix : proj.mainMatrix;
        let x0 = 0, y0 = 0, x1 = 1, y1 = 1;
        const b = mapRef?.getBounds?.();
        if (b && typeof b.getWest === "function") {
          const nw = lngLatToMercator01(b.getWest(), b.getNorth());
          const se = lngLatToMercator01(b.getEast(), b.getSouth());
          const padX = Math.max(0.002, (se[0] - nw[0]) * 0.75);
          const padY = Math.max(0.002, (se[1] - nw[1]) * 0.75);
          if (se[0] >= nw[0]) {
            x0 = clamp(nw[0] - padX, 0, 1);
            x1 = clamp(se[0] + padX, 0, 1);
          }
          y0 = clamp(nw[1] - padY, 0, 1);
          y1 = clamp(se[1] + padY, 0, 1);
        }
        gl.useProgram(flatProg);
        if (flatLocs.u_flat_matrix) gl.uniformMatrix4fv(flatLocs.u_flat_matrix, false, flatMat);
        if (flatLocs.u_mercBounds) gl.uniform4f(flatLocs.u_mercBounds, x0, y0, x1, y1);
        uploadShared(flatLocs, 0.0);
        gl.bindBuffer(gl.ARRAY_BUFFER, flatVbo);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, flatIbo);
        if (flatLocs.a_uv >= 0) {
          gl.enableVertexAttribArray(flatLocs.a_uv);
          gl.vertexAttribPointer(flatLocs.a_uv, 2, gl.FLOAT, false, 0, 0);
        }
        gl.drawElements(gl.TRIANGLES, flatIndexCount, gl.UNSIGNED_SHORT, 0);
        if (flatLocs.a_uv >= 0) gl.disableVertexAttribArray(flatLocs.a_uv);
      }

      if (shouldAnimate && !isMoving) {
        scheduleIdlePulse();
      }
    },
  };
}
