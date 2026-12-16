/**
 * 陪伴地图 v3.4.0 · 无极点空洞 · 解析 Ray-Sphere 球面晨昏线 WebGL2 渲染器
 * ----------------------------------------------------------------------------
 * - 主渲染路径：单全屏三角形 (3 顶点，-99.99% 顶点与 0% 背面过绘) 逐像素解析射线-球体求交，
 *   边缘与 ±90° 极点达到数学级绝对光滑，彻底替代双面 16,384 三角球壳；
 * - 退化矩阵兜底：若 `mainMatrix` 不可逆，无缝回退至背面剔除球面网格；
 * - 0.05° 太阳直射点脏检查，杜绝 `moveend` 无变化空刷 `triggerRepaint()`；
 * - 城市缩放 (zoom >= 6.4) 或常亮模式自动 0.0 ms/帧 休眠。
 */

const DEG2RAD = Math.PI / 180;

/** 单全屏裁剪三角形 NDC 顶点（覆盖 [-1,1]^2，零对角线 helper-pixel 浪费，仅 24 字节 VBO） */
export const FULLSCREEN_TRI_NDC = new Float32Array([-1, -1, 3, -1, -1, 3]);

/**
 * 与 MapLibre GL JS v5 `projectToSphere` 完全一致的单位球太阳直射方向向量：
 * x = sin(lng)*cos(lat), y = sin(lat), z = cos(lng)*cos(lat)
 */
export function computeSubsolarUnitVec(subsolarLat = 0, subsolarLng = 0) {
  const latR = (Number.isFinite(subsolarLat) ? subsolarLat : 0) * DEG2RAD;
  const lngR = (Number.isFinite(subsolarLng) ? subsolarLng : 0) * DEG2RAD;
  const cLat = Math.cos(latR);
  return [
    Math.sin(lngR) * cLat,
    Math.sin(latR),
    Math.cos(lngR) * cLat,
  ];
}

/**
 * 零堆分配 4x4 列主序矩阵求逆（用于将 MapLibre `mainMatrix` 转为精确世界空间反投影射线）。
 * 奇异矩阵（如全零占位矩阵）返回 `null`，调用方无缝走兜底路径。
 */
export function invertMat4(m, out = new Float32Array(16)) {
  if (!m || m.length < 16) return null;
  const a00 = m[0], a01 = m[1], a02 = m[2], a03 = m[3];
  const a10 = m[4], a11 = m[5], a12 = m[6], a13 = m[7];
  const a20 = m[8], a21 = m[9], a22 = m[10], a23 = m[11];
  const a30 = m[12], a31 = m[13], a32 = m[14], a33 = m[15];

  const b00 = a00 * a11 - a01 * a10;
  const b01 = a00 * a12 - a02 * a10;
  const b02 = a00 * a13 - a03 * a10;
  const b03 = a01 * a12 - a02 * a11;
  const b04 = a01 * a13 - a03 * a11;
  const b05 = a02 * a13 - a03 * a12;
  const b06 = a20 * a31 - a21 * a30;
  const b07 = a20 * a32 - a22 * a30;
  const b08 = a20 * a33 - a23 * a30;
  const b09 = a21 * a32 - a22 * a31;
  const b10 = a21 * a33 - a23 * a31;
  const b11 = a22 * a33 - a23 * a32;

  const det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06;
  if (!Number.isFinite(det) || Math.abs(det) < 1e-18) return null;

  const invD = 1.0 / det;
  out[0] = (a11 * b11 - a12 * b10 + a13 * b09) * invD;
  out[1] = (a02 * b10 - a01 * b11 - a03 * b09) * invD;
  out[2] = (a31 * b05 - a32 * b04 + a33 * b03) * invD;
  out[3] = (a22 * b04 - a21 * b05 - a23 * b03) * invD;
  out[4] = (a12 * b08 - a10 * b11 - a13 * b07) * invD;
  out[5] = (a00 * b11 - a02 * b08 + a03 * b07) * invD;
  out[6] = (a32 * b02 - a30 * b05 - a33 * b01) * invD;
  out[7] = (a20 * b05 - a22 * b02 + a23 * b01) * invD;
  out[8] = (a10 * b10 - a11 * b08 + a13 * b06) * invD;
  out[9] = (a01 * b08 - a00 * b10 - a03 * b06) * invD;
  out[10] = (a30 * b04 - a31 * b02 + a33 * b00) * invD;
  out[11] = (a21 * b02 - a20 * b04 - a23 * b00) * invD;
  out[12] = (a11 * b07 - a10 * b09 - a12 * b06) * invD;
  out[13] = (a00 * b09 - a01 * b07 + a02 * b06) * invD;
  out[14] = (a31 * b01 - a30 * b03 - a32 * b00) * invD;
  out[15] = (a20 * b03 - a21 * b01 + a22 * b00) * invD;
  return out;
}

/**
 * 从逆视图投影矩阵第 2 列精确提取单位球空间下的相机光心位置（完整兼容非对称 HUD padding 与俯仰倾斜）。
 */
export function extractCameraPosFromInvMat4(inv, clippingPlane = null, out = new Float32Array(3)) {
  if (inv && Math.abs(inv[11]) > 1e-12) {
    const cx = inv[8] / inv[11];
    const cy = inv[9] / inv[11];
    const cz = inv[10] / inv[11];
    const d2 = cx * cx + cy * cy + cz * cz;
    if (Number.isFinite(d2) && d2 > 0.25 && d2 < 1e8) {
      out[0] = cx;
      out[1] = cy;
      out[2] = cz;
      return out;
    }
  }
  if (clippingPlane && clippingPlane.length >= 4) {
    const len = Math.hypot(clippingPlane[0], clippingPlane[1], clippingPlane[2]);
    if (len > 1e-4) {
      const invDist = Math.max(0.015, Math.min(0.995, -clippingPlane[3]));
      const scale = 1.0 / (len * invDist);
      out[0] = clippingPlane[0] * scale;
      out[1] = clippingPlane[1] * scale;
      out[2] = clippingPlane[2] * scale;
      return out;
    }
  }
  out[0] = 0; out[1] = 0; out[2] = 3.0;
  return out;
}

/**
 * 生成严格闭合南北两极 (lat = -90° .. +90°, y ∈ [-1.0, +1.0]) 的平滑单位球面网格（兜底与工具复用）。
 */
export function buildSphereMeshBuffers(latBands = 36, lonBands = 72) {
  const nLat = Math.max(12, Math.round(latBands));
  const nLon = Math.max(24, Math.round(lonBands));
  const vertCount = (nLat + 1) * (nLon + 1);
  const positions = new Float32Array(vertCount * 3);

  let p = 0;
  for (let i = 0; i <= nLat; i += 1) {
    const lat = (-90 + (180 * i) / nLat) * DEG2RAD;
    const sLat = Math.sin(lat);
    const cLat = i === 0 || i === nLat ? 0 : Math.cos(lat);
    for (let j = 0; j <= nLon; j += 1) {
      const lng = (-180 + (360 * j) / nLon) * DEG2RAD;
      positions[p++] = Math.sin(lng) * cLat;
      positions[p++] = sLat;
      positions[p++] = Math.cos(lng) * cLat;
    }
  }

  const indices = new Uint16Array(nLat * nLon * 6);
  let k = 0;
  for (let i = 0; i < nLat; i += 1) {
    for (let j = 0; j < nLon; j += 1) {
      const a = i * (nLon + 1) + j;
      const b = a + nLon + 1;
      indices[k++] = a;
      indices[k++] = b;
      indices[k++] = a + 1;
      indices[k++] = b;
      indices[k++] = b + 1;
      indices[k++] = a + 1;
    }
  }

  return { positions, indices, vertexCount: vertCount, indexCount: indices.length };
}

export const TERMINATOR_RAY_VS = `#version 300 es
precision highp float;

in vec2 a_ndc;
out vec2 v_ndc;

void main() {
  v_ndc = a_ndc;
  gl_Position = vec4(a_ndc, 0.0, 1.0);
}
`;

export const TERMINATOR_RAY_FS = `#version 300 es
precision highp float;

in vec2 v_ndc;

uniform mat4 u_inv_projection_matrix;
uniform vec3 u_camPos;
uniform vec4 u_projection_clipping_plane;
uniform vec3 u_sunDir;
uniform float u_zoomFade;
uniform float u_transition;
uniform float u_isVectorMode;

out vec4 fragColor;

const float SHELL_RADIUS = 1.0001;

void main() {
  vec4 midW = u_inv_projection_matrix * vec4(v_ndc, 0.0, 1.0);
  if (abs(midW.w) < 1e-6) discard;
  vec3 rayDir = normalize(midW.xyz / midW.w - u_camPos);

  float tClosest = -dot(u_camPos, rayDir);
  if (tClosest <= 0.0) discard;
  vec3 closestPt = u_camPos + rayDir * tClosest;
  float b2 = dot(closestPt, closestPt);
  float r2 = SHELL_RADIUS * SHELL_RADIUS;
  if (b2 >= r2) discard;

  float tHit = tClosest - sqrt(max(0.0, r2 - b2));
  if (tHit <= 0.0) discard;
  vec3 hitPos = u_camPos + rayDir * tHit;
  vec3 n = normalize(hitPos);

  float hasClip = step(1e-6, dot(u_projection_clipping_plane.xyz, u_projection_clipping_plane.xyz));
  float v_clipVis = hasClip > 0.5
    ? (dot(hitPos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w)
    : dot(n, -rayDir);
  if (v_clipVis < -0.002) discard;

  float ndotv = dot(n, -rayDir);
  float limbFeather = smoothstep(0.02, 0.16, ndotv);
  if (limbFeather <= 0.004) discard;

  float sinElev = dot(n, normalize(u_sunDir + vec3(0.0, 0.0, 1e-6)));
  float twilight = 1.0 - smoothstep(-0.18, 0.07, sinElev);
  float deepNight = 1.0 - smoothstep(-0.30, -0.04, sinElev);
  float duskRim = exp(-pow((sinElev + 0.015) / 0.052, 2.0));
  float limbSoft = smoothstep(-0.002, 0.006, v_clipVis) * limbFeather;

  vec3 satNightTint = mix(vec3(0.05, 0.11, 0.24), vec3(0.018, 0.042, 0.11), deepNight);
  vec3 vecNightTint = vec3(0.045, 0.115, 0.28);
  vec3 nightTint = mix(satNightTint, vecNightTint, u_isVectorMode);

  vec3 duskCol = mix(vec3(0.84, 0.48, 0.22), vec3(0.62, 0.50, 0.72), u_isVectorMode);
  vec3 finalCol = mix(nightTint, duskCol, duskRim * mix(0.32, 0.16, u_isVectorMode));

  float rawAlpha = u_isVectorMode > 0.5
    ? (twilight * 0.17 + deepNight * 0.12 + duskRim * 0.04)
    : (twilight * 0.24 + deepNight * 0.20 + duskRim * 0.065);
  float maxCap = u_isVectorMode > 0.5 ? 0.30 : 0.46;
  float alpha = rawAlpha * u_zoomFade * u_transition * limbSoft;
  if (alpha <= 0.004) discard;

  float clampedAlpha = clamp(alpha, 0.0, maxCap);
  fragColor = vec4(finalCol * clampedAlpha, clampedAlpha);
}
`;

export const TERMINATOR_VS = `#version 300 es
precision highp float;

in vec3 a_spherePos;

uniform mat4 u_projection_matrix;
uniform vec4 u_projection_clipping_plane;

out vec3 v_spherePos;
out float v_clipVis;

const float SHELL_RADIUS = 1.0001;

void main() {
  vec3 pos = a_spherePos * SHELL_RADIUS;
  vec4 clip = u_projection_matrix * vec4(pos, 1.0);
  float clipVal = dot(pos, u_projection_clipping_plane.xyz) + u_projection_clipping_plane.w;
  clip.z = (1.0 - clipVal) * clip.w;
  gl_Position = clip;
  v_spherePos = a_spherePos;
  v_clipVis = clipVal;
}
`;

export const TERMINATOR_FS = `#version 300 es
precision highp float;

in vec3 v_spherePos;
in float v_clipVis;

uniform vec4 u_projection_clipping_plane;
uniform vec3 u_sunDir;
uniform float u_zoomFade;
uniform float u_transition;
uniform float u_isVectorMode;

out vec4 fragColor;

void main() {
  if (v_clipVis < -0.002) discard;

  float cpLen = length(u_projection_clipping_plane.xyz);
  vec3 camDir = cpLen > 1e-4 ? (u_projection_clipping_plane.xyz / cpLen) : vec3(0.0, 0.0, 1.0);
  float invDist = clamp(-u_projection_clipping_plane.w, 0.015, 0.995);
  vec3 camPos = camDir * (1.0 / invDist);

  vec3 n = normalize(v_spherePos);
  vec3 v = normalize(camPos - v_spherePos * 1.0001);
  float ndotv = dot(n, v);
  float limbFeather = smoothstep(0.02, 0.16, ndotv);
  if (limbFeather <= 0.004) discard;

  float sinElev = dot(n, normalize(u_sunDir + vec3(0.0, 0.0, 1e-6)));

  float twilight = 1.0 - smoothstep(-0.18, 0.07, sinElev);
  float deepNight = 1.0 - smoothstep(-0.30, -0.04, sinElev);
  float duskRim = exp(-pow((sinElev + 0.015) / 0.052, 2.0));
  float limbSoft = smoothstep(-0.002, 0.006, v_clipVis) * limbFeather;

  vec3 satNightTint = mix(vec3(0.05, 0.11, 0.24), vec3(0.018, 0.042, 0.11), deepNight);
  vec3 vecNightTint = vec3(0.045, 0.115, 0.28);
  vec3 nightTint = mix(satNightTint, vecNightTint, u_isVectorMode);

  vec3 duskCol = mix(vec3(0.84, 0.48, 0.22), vec3(0.62, 0.50, 0.72), u_isVectorMode);
  vec3 finalCol = mix(nightTint, duskCol, duskRim * mix(0.32, 0.16, u_isVectorMode));

  float rawAlpha = u_isVectorMode > 0.5
    ? (twilight * 0.17 + deepNight * 0.12 + duskRim * 0.04)
    : (twilight * 0.24 + deepNight * 0.20 + duskRim * 0.065);
  float maxCap = u_isVectorMode > 0.5 ? 0.30 : 0.46;
  float alpha = rawAlpha * u_zoomFade * u_transition * limbSoft;
  if (alpha <= 0.004) discard;

  float clampedAlpha = clamp(alpha, 0.0, maxCap);
  fragColor = vec4(finalCol * clampedAlpha, clampedAlpha);
}
`;

function compileProgram(gl, vsSrc, fsSrc) {
  const compile = (type, src) => {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      const msg = gl.getShaderInfoLog(sh) || "terminator shader error";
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
    const msg = gl.getProgramInfoLog(prog) || "terminator link error";
    gl.deleteProgram(prog);
    throw new Error(msg);
  }
  return prog;
}

export function createSphericalTerminatorLayer(id = "mc-solar-terminator-gl", { latBands = 64, lonBands = 128 } = {}) {
  const meshLat = Math.max(16, Math.round(Number(latBands) || 64));
  const meshLon = Math.max(32, Math.round(Number(lonBands) || 128));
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
  let isVectorMode = true;
  let sunDir = computeSubsolarUnitVec(0, 0);
  let lastLat = NaN;
  let lastLng = NaN;
  let hasSolarState = false;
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
      return { ready, visible, isVectorMode, analyticalDraws, fallbackDraws, skippedUpdates, lastMode };
    },

    updateSolar({ subsolarLat = undefined, subsolarLng = undefined, visible: vis = true, isVectorMode: vecMode = undefined } = {}) {
      const nextLat = Number.isFinite(subsolarLat) ? subsolarLat : (hasSolarState ? lastLat : 0);
      const nextLng = Number.isFinite(subsolarLng) ? subsolarLng : (hasSolarState ? lastLng : 0);
      const nextVis = Boolean(vis);
      const nextVec = vecMode !== undefined ? Boolean(vecMode) : isVectorMode;
      if (
        hasSolarState &&
        nextVis === visible &&
        nextVec === isVectorMode &&
        Math.abs(nextLat - lastLat) < 0.05 &&
        Math.abs(nextLng - lastLng) < 0.05
      ) {
        skippedUpdates += 1;
        return false;
      }
      hasSolarState = true;
      lastLat = nextLat;
      lastLng = nextLng;
      sunDir = computeSubsolarUnitVec(nextLat, nextLng);
      visible = nextVis;
      isVectorMode = nextVec;
      mapRef?.triggerRepaint?.();
      return true;
    },

    _ensureFallbackMesh(gl) {
      if (meshProg && vbo && ibo) return true;
      let nextProg = null, nextVbo = null, nextIbo = null;
      try {
        nextProg = compileProgram(gl, TERMINATOR_VS, TERMINATOR_FS);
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
          u_isVectorMode: gl.getUniformLocation(meshProg, "u_isVectorMode"),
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
      // 主路径独立准备：单全屏三角形解析 Ray-Sphere 程序（24B VBO，无 IBO）；兜底网格仅在需要时懒建
      let nextRay = null, nextTri = null;
      try {
        nextRay = compileProgram(gl, TERMINATOR_RAY_VS, TERMINATOR_RAY_FS);
        nextTri = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, nextTri);
        gl.bufferData(gl.ARRAY_BUFFER, FULLSCREEN_TRI_NDC, gl.STATIC_DRAW);
        rayProg = nextRay;
        triVbo = nextTri;
        rayLocs = {
          a_ndc: gl.getAttribLocation(rayProg, "a_ndc"),
          u_inv_projection_matrix: gl.getUniformLocation(rayProg, "u_inv_projection_matrix"),
          u_camPos: gl.getUniformLocation(rayProg, "u_camPos"),
          u_projection_clipping_plane: gl.getUniformLocation(rayProg, "u_projection_clipping_plane"),
          u_sunDir: gl.getUniformLocation(rayProg, "u_sunDir"),
          u_zoomFade: gl.getUniformLocation(rayProg, "u_zoomFade"),
          u_transition: gl.getUniformLocation(rayProg, "u_transition"),
          u_isVectorMode: gl.getUniformLocation(rayProg, "u_isVectorMode"),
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
      const zoomFade = z <= 4.4 ? 1.0 : Math.max(0, 1 - (z - 4.4) / 2.0);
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
        if (rayLocs.u_projection_clipping_plane && proj.clippingPlane) {
          gl.uniform4fv(rayLocs.u_projection_clipping_plane, proj.clippingPlane);
        }
        if (rayLocs.u_sunDir) gl.uniform3f(rayLocs.u_sunDir, sunDir[0], sunDir[1], sunDir[2]);
        if (rayLocs.u_zoomFade) gl.uniform1f(rayLocs.u_zoomFade, zoomFade);
        if (rayLocs.u_transition) gl.uniform1f(rayLocs.u_transition, transition);
        if (rayLocs.u_isVectorMode) gl.uniform1f(rayLocs.u_isVectorMode, isVectorMode ? 1.0 : 0.0);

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
      if (meshLocs.u_isVectorMode) gl.uniform1f(meshLocs.u_isVectorMode, isVectorMode ? 1.0 : 0.0);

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
