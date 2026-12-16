/**
 * 陪伴地图 v3.4.0 · Google-Earth 级 WebGL2 解析 Ray-Sphere 瑞利大气晕层 + 球面居中构图工具
 * (MapLibre CustomLayerInterface · 纯 WebGL2 · 0 外部依赖)
 * ----------------------------------------------------------------------------
 * - 主渲染路径：单全屏三角形 (3 顶点，-99.997% 顶点与 0% 背面过绘) 逐像素解析射线-球体瑞利散射，
 *   大气外廓达到数学级绝对光滑无锯齿，彻底替代 36,864 三角双面球壳；
 * - 100% 保留物理单次散射光学厚度 (`INNER_RADIUS = 0.993`, `HALO_RADIUS = 1.028`, `SCALE_HEIGHT = 0.0068`)
 *   及太阳方位调制（白昼澄澈天青蓝 / 晨昏柔金暮紫 / 午夜钴蓝保底）；
 * - 0.05° 太阳直射点 + 强度脏检查，彻底消除无变化时的空 `triggerRepaint()`；
 * - 同步提供 `computeGlobeFramingOptions()`，计算真球面中点、视口自适应缩放与 HUD 留白。
 */

import {
  FULLSCREEN_TRI_NDC,
  buildSphereMeshBuffers,
  computeSubsolarUnitVec,
  extractCameraPosFromInvMat4,
  invertMat4,
} from "./map-globe-terminator-gl.js";

const DEG2RAD = Math.PI / 180;
const RAD2DEG = 180 / Math.PI;

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

/**
 * 计算两点间的真球面大圆中点与角距（度），防止跨洲中点因经纬度线性平均而偏移。
 */
export function computeSphericalMidpoint(lat1, lng1, lat2, lng2) {
  const p1 = lat1 * DEG2RAD;
  const l1 = lng1 * DEG2RAD;
  const p2 = lat2 * DEG2RAD;
  const l2 = lng2 * DEG2RAD;
  const ax = Math.cos(p1) * Math.cos(l1), ay = Math.cos(p1) * Math.sin(l1), az = Math.sin(p1);
  const bx = Math.cos(p2) * Math.cos(l2), by = Math.cos(p2) * Math.sin(l2), bz = Math.sin(p2);
  const dot = clamp(ax * bx + ay * by + az * bz, -1, 1);
  const angularDeg = Math.acos(dot) * RAD2DEG;
  const mx = ax + bx, my = ay + by, mz = az + bz;
  const len = Math.hypot(mx, my, mz);
  if (len < 1e-6) {
    return { lat: (lat1 + lat2) * 0.5, lng: (lng1 + lng2) * 0.5, angularDeg };
  }
  return {
    lat: Math.asin(clamp(mz / len, -1, 1)) * RAD2DEG,
    lng: Math.atan2(my, mx) * RAD2DEG,
    angularDeg,
  };
}

/**
 * Google-Earth 级全局视口居中构图参数：
 * - 自适应桌面/嵌入/移动视口尺寸，预留上下左右 HUD 留白 (`padding: { top: 88, bottom: 96, left: 64, right: 64 }`)；
 * - 若存在跨城距离弧，按球面中点与跨度自动收敛缩放，保证双端均稳稳落在地球正面可见半球内。
 */
export function computeGlobeFramingOptions({
  snap = null,
  arc = null,
  defaultCenter = { lat: 47.3769, lng: 8.5417 },
  viewportWidth = 1280,
  viewportHeight = 800,
  liteMode = false,
} = {}) {
  const vw = Math.max(320, Number(viewportWidth) || 1280);
  const vh = Math.max(320, Number(viewportHeight) || 800);
  const minDim = Math.min(vw, vh);

  let centerLng = Number.isFinite(snap?.longitude) ? snap.longitude : defaultCenter.lng;
  let centerLat = Number.isFinite(snap?.latitude) ? snap.latitude : defaultCenter.lat;
  let spanDeg = 0;

  if (
    arc &&
    Number.isFinite(Number(arc.user_lat)) &&
    Number.isFinite(Number(arc.user_lng)) &&
    Number.isFinite(Number(arc.target_lat)) &&
    Number.isFinite(Number(arc.target_lng))
  ) {
    const mid = computeSphericalMidpoint(
      Number(arc.user_lat),
      Number(arc.user_lng),
      Number(arc.target_lat),
      Number(arc.target_lng)
    );
    centerLat = mid.lat;
    centerLng = mid.lng;
    spanDeg = mid.angularDeg;
  }

  let zoom = clamp(1.65 + Math.log2(minDim / 620), 1.45, 2.35);
  if (spanDeg > 60) {
    const spanCap = clamp(2.15 - (spanDeg - 60) * 0.011, 1.45, 2.15);
    zoom = Math.min(zoom, spanCap);
  }
  const isCompact = vw < 768;
  const padding = isCompact
    ? { top: 64, bottom: 108, left: 24, right: 24 }
    : { top: 88, bottom: 96, left: 64, right: 64 };

  return {
    center: [Number(centerLng.toFixed(4)), Number(centerLat.toFixed(4))],
    zoom: Number(zoom.toFixed(2)),
    pitch: 6,
    bearing: 0,
    padding,
    curve: 1.55,
    speed: 0.72,
    duration: liteMode ? 540 : 2100,
    essential: true,
  };
}

export const ATMOSPHERE_RAY_VS = `#version 300 es
precision highp float;

in vec2 a_ndc;
out vec2 v_ndc;

void main() {
  v_ndc = a_ndc;
  gl_Position = vec4(a_ndc, 0.0, 1.0);
}
`;

export const ATMOSPHERE_RAY_FS = `#version 300 es
precision highp float;

in vec2 v_ndc;

uniform mat4 u_inv_projection_matrix;
uniform vec3 u_camPos;
uniform vec3 u_sunDir;
uniform float u_zoomFade;
uniform float u_transition;
uniform float u_intensity;

out vec4 fragColor;

const float INNER_RADIUS = 0.993;
const float LIMB_PEAK_R = 0.9992;
const float HALO_RADIUS = 1.028;
const float SCALE_HEIGHT = 0.0068;

void main() {
  float camDist = length(u_camPos);
  float distFade = smoothstep(1.06, 1.20, camDist);
  float master = u_zoomFade * u_transition * distFade * u_intensity;
  if (master <= 0.004) discard;

  vec4 midW = u_inv_projection_matrix * vec4(v_ndc, 0.0, 1.0);
  if (abs(midW.w) < 1e-6) discard;
  vec3 rayDir = normalize(midW.xyz / midW.w - u_camPos);

  float tClosest = -dot(u_camPos, rayDir);
  if (tClosest <= 0.0) discard;
  vec3 closestPt = u_camPos + rayDir * tClosest;
  float b = length(closestPt);
  if (b >= HALO_RADIUS) discard;

  vec3 surfPt = b < 1.0
    ? normalize(u_camPos + rayDir * (tClosest - sqrt(max(0.0, 1.0 - b * b))))
    : normalize(closestPt);
  vec3 sunDirN = normalize(u_sunDir + vec3(0.0, 0.0, 1e-6));
  float sunElev = dot(surfPt, sunDirN);

  vec3 dayInner = vec3(0.620, 0.855, 1.000);
  vec3 dayOuter = vec3(0.310, 0.615, 0.985);
  vec3 nightFloor = vec3(0.135, 0.365, 0.785);
  vec3 twilightTint = vec3(0.720, 0.560, 0.880);

  float dayMask = smoothstep(-0.22, 0.28, sunElev);
  float twiMask = exp(-pow((sunElev + 0.02) / 0.16, 2.0));

  float ndotv = sqrt(max(0.0, 1.0 - min(1.0, b * b)));
  float fresnel = pow(1.0 - ndotv, 5.2);
  float innerWeight = fresnel * smoothstep(0.84, 0.996, b) * (1.0 - smoothstep(0.999, 1.005, b));
  float innerAlpha = innerWeight * mix(0.11, 0.22, dayMask);

  float chordBridge = smoothstep(INNER_RADIUS, LIMB_PEAK_R, b);
  float hAbove = max(0.0, b - INNER_RADIUS);
  float peakNorm = exp(-(LIMB_PEAK_R - INNER_RADIUS) / SCALE_HEIGHT);
  float outerDecay = exp(-hAbove / SCALE_HEIGHT) * (1.0 - smoothstep(1.016, HALO_RADIUS, b));
  float limbDensity = chordBridge * clamp(outerDecay / max(peakNorm, 0.001), 0.0, 1.0);
  float outerAlpha = limbDensity * mix(0.38, 0.82, dayMask);

  float alpha = (innerAlpha + outerAlpha * (1.0 - innerAlpha * 0.45)) * master;
  if (alpha <= 0.004) discard;

  float radialT = clamp((b - INNER_RADIUS) / (HALO_RADIUS - INNER_RADIUS), 0.0, 1.0);
  vec3 dayCol = mix(dayInner, dayOuter, smoothstep(0.12, 0.78, radialT));
  vec3 col = mix(nightFloor, dayCol, dayMask);
  col = mix(col, twilightTint, twiMask * 0.16 * (1.0 - radialT * 0.75));

  float finalAlpha = clamp(alpha, 0.0, 0.88);
  fragColor = vec4(col * finalAlpha, finalAlpha);
}
`;

export const ATMOSPHERE_VS = `#version 300 es
precision highp float;

in vec3 a_spherePos;

uniform mat4 u_projection_matrix;
uniform vec4 u_projection_clipping_plane;

out vec3 v_worldPos;

const float HALO_RADIUS = 1.028;

void main() {
  vec3 pos = a_spherePos * HALO_RADIUS;
  vec4 clip = u_projection_matrix * vec4(pos, 1.0);
  float clipVal = dot(pos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w;
  clip.z = clamp(1.0 - clipVal, -0.95, 0.95) * clip.w;
  gl_Position = clip;
  v_worldPos = pos;
}
`;

export const ATMOSPHERE_FS = `#version 300 es
precision highp float;

in vec3 v_worldPos;

uniform vec4 u_projection_clipping_plane;
uniform vec3 u_sunDir;
uniform float u_zoomFade;
uniform float u_transition;
uniform float u_intensity;

out vec4 fragColor;

const float INNER_RADIUS = 0.993;
const float LIMB_PEAK_R = 0.9992;
const float HALO_RADIUS = 1.028;
const float SCALE_HEIGHT = 0.0068;

void main() {
  float cpLen = length(u_projection_clipping_plane.xyz);
  vec3 camDir = cpLen > 1e-4 ? (u_projection_clipping_plane.xyz / cpLen) : vec3(0.0, 0.0, 1.0);
  float invDist = clamp(-u_projection_clipping_plane.w, 0.015, 0.995);
  float camDist = 1.0 / invDist;
  vec3 camPos = camDir * camDist;

  vec3 shellN = normalize(v_worldPos);
  vec3 toCam = normalize(camPos - v_worldPos);
  if (dot(shellN, toCam) <= 0.0) discard;

  float distFade = smoothstep(1.06, 1.20, camDist);
  float master = u_zoomFade * u_transition * distFade * u_intensity;
  if (master <= 0.004) discard;

  vec3 rayDir = normalize(v_worldPos - camPos);
  float tClosest = -dot(camPos, rayDir);
  vec3 closestPt = camPos + rayDir * tClosest;
  float b = length(closestPt);
  if (b >= HALO_RADIUS) discard;

  vec3 surfPt = b < 1.0
    ? normalize(camPos + rayDir * (tClosest - sqrt(max(0.0, 1.0 - b * b))))
    : normalize(closestPt);
  vec3 sunDirN = normalize(u_sunDir + vec3(0.0, 0.0, 1e-6));
  float sunElev = dot(surfPt, sunDirN);

  vec3 dayInner = vec3(0.620, 0.855, 1.000);
  vec3 dayOuter = vec3(0.310, 0.615, 0.985);
  vec3 nightFloor = vec3(0.135, 0.365, 0.785);
  vec3 twilightTint = vec3(0.720, 0.560, 0.880);

  float dayMask = smoothstep(-0.22, 0.28, sunElev);
  float twiMask = exp(-pow((sunElev + 0.02) / 0.16, 2.0));

  float ndotv = sqrt(max(0.0, 1.0 - min(1.0, b * b)));
  float fresnel = pow(1.0 - ndotv, 5.2);
  float innerWeight = fresnel * smoothstep(0.84, 0.996, b) * (1.0 - smoothstep(0.999, 1.005, b));
  float innerAlpha = innerWeight * mix(0.11, 0.22, dayMask);

  float chordBridge = smoothstep(INNER_RADIUS, LIMB_PEAK_R, b);
  float hAbove = max(0.0, b - INNER_RADIUS);
  float peakNorm = exp(-(LIMB_PEAK_R - INNER_RADIUS) / SCALE_HEIGHT);
  float outerDecay = exp(-hAbove / SCALE_HEIGHT) * (1.0 - smoothstep(1.016, HALO_RADIUS, b));
  float limbDensity = chordBridge * clamp(outerDecay / max(peakNorm, 0.001), 0.0, 1.0);
  float outerAlpha = limbDensity * mix(0.38, 0.82, dayMask);

  float alpha = (innerAlpha + outerAlpha * (1.0 - innerAlpha * 0.45)) * master;
  if (alpha <= 0.004) discard;

  float radialT = clamp((b - INNER_RADIUS) / (HALO_RADIUS - INNER_RADIUS), 0.0, 1.0);
  vec3 dayCol = mix(dayInner, dayOuter, smoothstep(0.12, 0.78, radialT));
  vec3 col = mix(nightFloor, dayCol, dayMask);
  col = mix(col, twilightTint, twiMask * 0.16 * (1.0 - radialT * 0.75));

  float finalAlpha = clamp(alpha, 0.0, 0.88);
  fragColor = vec4(col * finalAlpha, finalAlpha);
}
`;

function compileAtmosphereProgram(gl, vsSrc, fsSrc) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const msg = gl.getShaderInfoLog(sh) || "atmosphere shader compile error";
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
    const msg = gl.getProgramInfoLog(prog) || "atmosphere program link error";
    gl.deleteProgram(prog);
    throw new Error(msg);
  }
  return prog;
}

export function createGlobeAtmosphereLayer(id = "mc-globe-atmosphere-gl", { latBands = 96, lonBands = 192 } = {}) {
  const meshLat = Math.max(16, Math.round(Number(latBands) || 96));
  const meshLon = Math.max(32, Math.round(Number(lonBands) || 192));
  let mapRef = null;
  let rayProg = null;
  let meshProg = null;
  let triVbo = null;
  let vbo = null;
  let ibo = null;
  let indexCount = 0;
  let rayLocs = null;
  let meshLocs = null;
  let ready = false;
  let visible = true;
  let sunDir = computeSubsolarUnitVec(0, 0);
  let intensity = 1.0;
  let lastLat = NaN;
  let lastLng = NaN;
  let hasAtmoState = false;
  let analyticalDraws = 0;
  let fallbackDraws = 0;
  let skippedUpdates = 0;
  let lastMode = "none";
  const invMatBuf = new Float32Array(16);
  const camPosBuf = new Float32Array(3);

  return {
    id,
    type: "custom",
    renderingMode: "2d",

    isReady() {
      return ready;
    },

    getStats() {
      return { ready, visible, intensity, analyticalDraws, fallbackDraws, skippedUpdates, lastMode };
    },

    updateAtmosphere({ subsolarLat = undefined, subsolarLng = undefined, visible: vis = true, intensity: inten = 1.0 } = {}) {
      const nextLat = Number.isFinite(subsolarLat) ? subsolarLat : (hasAtmoState ? lastLat : 0);
      const nextLng = Number.isFinite(subsolarLng) ? subsolarLng : (hasAtmoState ? lastLng : 0);
      const nextVis = Boolean(vis);
      const nextInten = clamp(Number(inten) || 1.0, 0.2, 1.5);
      if (
        hasAtmoState &&
        nextVis === visible &&
        Math.abs(nextInten - intensity) < 0.002 &&
        Math.abs(nextLat - lastLat) < 0.05 &&
        Math.abs(nextLng - lastLng) < 0.05
      ) {
        skippedUpdates += 1;
        return false;
      }
      hasAtmoState = true;
      lastLat = nextLat;
      lastLng = nextLng;
      sunDir = computeSubsolarUnitVec(nextLat, nextLng);
      visible = nextVis;
      intensity = nextInten;
      mapRef?.triggerRepaint?.();
      return true;
    },

    _ensureFallbackMesh(gl) {
      if (meshProg && vbo && ibo) return true;
      let nextProg = null, nextVbo = null, nextIbo = null;
      try {
        nextProg = compileAtmosphereProgram(gl, ATMOSPHERE_VS, ATMOSPHERE_FS);
        const mesh = buildSphereMeshBuffers(meshLat, meshLon);
        nextVbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, nextVbo);
        gl.bufferData(gl.ARRAY_BUFFER, mesh.positions, gl.STATIC_DRAW);
        nextIbo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, nextIbo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, mesh.indices, gl.STATIC_DRAW);
        meshProg = nextProg;
        vbo = nextVbo;
        ibo = nextIbo;
        indexCount = mesh.indexCount;
        meshLocs = {
          a_spherePos: gl.getAttribLocation(meshProg, "a_spherePos"),
          u_projection_matrix: gl.getUniformLocation(meshProg, "u_projection_matrix"),
          u_projection_clipping_plane: gl.getUniformLocation(meshProg, "u_projection_clipping_plane"),
          u_sunDir: gl.getUniformLocation(meshProg, "u_sunDir"),
          u_zoomFade: gl.getUniformLocation(meshProg, "u_zoomFade"),
          u_transition: gl.getUniformLocation(meshProg, "u_transition"),
          u_intensity: gl.getUniformLocation(meshProg, "u_intensity"),
        };
        return true;
      } catch (_) {
        for (const b of [nextVbo, nextIbo]) { if (b) { try { gl.deleteBuffer(b); } catch (_) {} } }
        if (nextProg) { try { gl.deleteProgram(nextProg); } catch (_) {} }
        return false;
      }
    },

    onAdd(map, gl) {
      mapRef = map;
      ready = false;
      let nextRay = null, nextTri = null;
      try {
        nextRay = compileAtmosphereProgram(gl, ATMOSPHERE_RAY_VS, ATMOSPHERE_RAY_FS);
        nextTri = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, nextTri);
        gl.bufferData(gl.ARRAY_BUFFER, FULLSCREEN_TRI_NDC, gl.STATIC_DRAW);
        rayProg = nextRay;
        triVbo = nextTri;
        rayLocs = {
          a_ndc: gl.getAttribLocation(rayProg, "a_ndc"),
          u_inv_projection_matrix: gl.getUniformLocation(rayProg, "u_inv_projection_matrix"),
          u_camPos: gl.getUniformLocation(rayProg, "u_camPos"),
          u_sunDir: gl.getUniformLocation(rayProg, "u_sunDir"),
          u_zoomFade: gl.getUniformLocation(rayProg, "u_zoomFade"),
          u_transition: gl.getUniformLocation(rayProg, "u_transition"),
          u_intensity: gl.getUniformLocation(rayProg, "u_intensity"),
        };
        ready = true;
      } catch (_) {
        if (nextTri) { try { gl.deleteBuffer(nextTri); } catch (_) {} }
        if (nextRay) { try { gl.deleteProgram(nextRay); } catch (_) {} }
        rayProg = null;
        triVbo = null;
        ready = this._ensureFallbackMesh(gl);
      }
    },

    onRemove(_map, gl) {
      ready = false;
      for (const b of [triVbo, vbo, ibo]) {
        if (b) { try { gl.deleteBuffer(b); } catch (_) {} }
      }
      for (const p of [rayProg, meshProg]) {
        if (p) { try { gl.deleteProgram(p); } catch (_) {} }
      }
      triVbo = vbo = ibo = null;
      rayProg = meshProg = null;
      mapRef = null;
    },

    render(gl, args) {
      if (!ready || !visible) return;
      const proj = args?.defaultProjectionData;
      const transition = Number(proj?.projectionTransition ?? 0);
      if (!proj?.mainMatrix || transition <= 0.02) return;

      const z = mapRef?.getZoom?.() ?? 2;
      if (z >= 6.4) return;
      const zoomFade = z <= 4.2 ? 1.0 : Math.max(0, 1 - (z - 4.2) / 2.2);
      if (zoomFade <= 0.005) return;

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);
      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);

      const invMat = rayProg && triVbo && typeof gl.drawArrays === "function"
        ? invertMat4(proj.mainMatrix, invMatBuf)
        : null;

      if (invMat) {
        const camPos = extractCameraPosFromInvMat4(invMat, proj.clippingPlane, camPosBuf);
        gl.disable(gl.CULL_FACE);
        gl.useProgram(rayProg);
        if (rayLocs.u_inv_projection_matrix) gl.uniformMatrix4fv(rayLocs.u_inv_projection_matrix, false, invMat);
        if (rayLocs.u_camPos) gl.uniform3f(rayLocs.u_camPos, camPos[0], camPos[1], camPos[2]);
        if (rayLocs.u_sunDir) gl.uniform3f(rayLocs.u_sunDir, sunDir[0], sunDir[1], sunDir[2]);
        if (rayLocs.u_zoomFade) gl.uniform1f(rayLocs.u_zoomFade, zoomFade);
        if (rayLocs.u_transition) gl.uniform1f(rayLocs.u_transition, transition);
        if (rayLocs.u_intensity) gl.uniform1f(rayLocs.u_intensity, intensity);

        gl.bindBuffer(gl.ARRAY_BUFFER, triVbo);
        if (rayLocs.a_ndc >= 0) {
          gl.enableVertexAttribArray(rayLocs.a_ndc);
          gl.vertexAttribPointer(rayLocs.a_ndc, 2, gl.FLOAT, false, 0, 0);
        }
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        if (rayLocs.a_ndc >= 0) gl.disableVertexAttribArray(rayLocs.a_ndc);
        analyticalDraws += 1;
        lastMode = "analytical_ray";
        return;
      }

      if (!this._ensureFallbackMesh(gl)) return;
      gl.useProgram(meshProg);
      if (meshLocs.u_projection_matrix) gl.uniformMatrix4fv(meshLocs.u_projection_matrix, false, proj.mainMatrix);
      if (meshLocs.u_projection_clipping_plane && proj.clippingPlane) {
        gl.uniform4fv(meshLocs.u_projection_clipping_plane, proj.clippingPlane);
      }
      if (meshLocs.u_sunDir) gl.uniform3f(meshLocs.u_sunDir, sunDir[0], sunDir[1], sunDir[2]);
      if (meshLocs.u_zoomFade) gl.uniform1f(meshLocs.u_zoomFade, zoomFade);
      if (meshLocs.u_transition) gl.uniform1f(meshLocs.u_transition, transition);
      if (meshLocs.u_intensity) gl.uniform1f(meshLocs.u_intensity, intensity);

      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
      if (meshLocs.a_spherePos >= 0) {
        gl.enableVertexAttribArray(meshLocs.a_spherePos);
        gl.vertexAttribPointer(meshLocs.a_spherePos, 3, gl.FLOAT, false, 0, 0);
      }
      if (typeof gl.cullFace === "function" && gl.FRONT !== undefined && gl.BACK !== undefined) {
        gl.enable(gl.CULL_FACE);
        gl.cullFace(gl.FRONT);
        gl.drawElements(gl.TRIANGLES, indexCount, gl.UNSIGNED_SHORT, 0);
        gl.cullFace(gl.BACK);
        gl.disable(gl.CULL_FACE);
      } else {
        gl.disable(gl.CULL_FACE);
        gl.drawElements(gl.TRIANGLES, indexCount, gl.UNSIGNED_SHORT, 0);
      }
      if (meshLocs.a_spherePos >= 0) gl.disableVertexAttribArray(meshLocs.a_spherePos);
      fallbackDraws += 1;
      lastMode = "fallback_mesh";
    },
  };
}
