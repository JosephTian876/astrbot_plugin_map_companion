/**
 * 陪伴地图 v2.4.1 · 无极点空洞 · 连续天文球面晨昏线 WebGL2 渲染器
 * ----------------------------------------------------------------------------
 * 彻底消除 Web-Mercator ±85° 极点蓝色圆洞与阶梯状灰带伪影：
 * - 在 MapLibre GL JS v5 3D 球面坐标系中直接构建闭合至 ±90° 精确南北极点的 UV 球网格；
 * - 片元着色器逐像素计算真实太阳高度角 sin(elev) = dot(sphereNormal, sunDir)，
 *   渲染如丝般顺滑的连续暮光暖金霞带与静谧午夜蓝夜幕，零阶梯带、零极点空洞、零背面穿透；
 * - 城市缩放 (zoom >= 6.4) 或常亮模式自动 0.0 ms/帧 休眠。
 */

const DEG2RAD = Math.PI / 180;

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
 * 生成严格闭合南北两极 (lat = -90° .. +90°, y ∈ [-1.0, +1.0]) 的平滑单位球面网格。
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

export const TERMINATOR_VS = `#version 300 es
precision highp float;

in vec3 a_spherePos;

uniform mat4 u_projection_matrix;
uniform vec4 u_projection_clipping_plane;

out vec3 v_spherePos;
out float v_clipVis;

const float SHELL_RADIUS = 1.0001;

void main() {
  // 紧贴 3D 地球表层微抬 0.0001 半径，零边缘突出锯齿黑圈且完整覆盖 ±90° 极冠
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
  // 精准裁剪地球背面半球，彻底杜绝背面夜影透射
  if (v_clipVis < -0.002) discard;

  float cpLen = length(u_projection_clipping_plane.xyz);
  vec3 camDir = cpLen > 1e-4 ? (u_projection_clipping_plane.xyz / cpLen) : vec3(0.0, 0.0, 1.0);
  float invDist = clamp(-u_projection_clipping_plane.w, 0.015, 0.995);
  vec3 camPos = camDir * (1.0 / invDist);

  vec3 n = normalize(v_spherePos);
  vec3 v = normalize(camPos - v_spherePos * 1.0001);
  float ndotv = dot(n, v);
  // 地平线临边平滑羽化至 0，确保夜幕绝不探出地球外廓形成暗边锯齿
  float limbFeather = smoothstep(0.02, 0.16, ndotv);
  if (limbFeather <= 0.004) discard;

  float sinElev = dot(n, normalize(u_sunDir + vec3(0.0, 0.0, 1e-6)));

  // 严格锁定真实 UTC 太阳直射方向：旋转/倾斜地球时昼夜分界零漂移
  float twilight = 1.0 - smoothstep(-0.18, 0.07, sinElev);
  float deepNight = 1.0 - smoothstep(-0.30, -0.04, sinElev);
  float duskRim = exp(-pow((sinElev + 0.015) / 0.052, 2.0));
  float limbSoft = smoothstep(-0.002, 0.006, v_clipVis) * limbFeather;

  // 真实沉静午夜蓝夜影 + 细腻暮光暖金擦边（零伪造散点，夜面大陆清晰可读）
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

  // Premultiplied alpha output for MapLibre premultiplied WebGL canvas
  float clampedAlpha = clamp(alpha, 0.0, maxCap);
  fragColor = vec4(finalCol * clampedAlpha, clampedAlpha);
}
`;

function buildProgram(gl) {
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
  const vs = compile(gl.VERTEX_SHADER, TERMINATOR_VS);
  const fs = compile(gl.FRAGMENT_SHADER, TERMINATOR_FS);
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
  let prog = null;
  let vbo = null;
  let ibo = null;
  let indexCount = 0;
  let locs = null;
  let ready = false;
  let visible = true;
  let isVectorMode = true;
  let sunDir = computeSubsolarUnitVec(0, 0);

  return {
    id,
    type: "custom",
    renderingMode: "2d",

    isReady() {
      return ready;
    },

    updateSolar({ subsolarLat = 0, subsolarLng = 0, visible: vis = true, isVectorMode: vecMode = undefined } = {}) {
      sunDir = computeSubsolarUnitVec(subsolarLat, subsolarLng);
      visible = Boolean(vis);
      if (vecMode !== undefined) isVectorMode = Boolean(vecMode);
      mapRef?.triggerRepaint?.();
    },

    onAdd(map, gl) {
      mapRef = map;
      try {
        prog = buildProgram(gl);
        const mesh = buildSphereMeshBuffers(meshLat, meshLon);
        indexCount = mesh.indexCount;
        vbo = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        gl.bufferData(gl.ARRAY_BUFFER, mesh.positions, gl.STATIC_DRAW);

        ibo = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, mesh.indices, gl.STATIC_DRAW);

        locs = {
          a_spherePos: gl.getAttribLocation(prog, "a_spherePos"),
          u_projection_matrix: gl.getUniformLocation(prog, "u_projection_matrix"),
          u_projection_clipping_plane: gl.getUniformLocation(prog, "u_projection_clipping_plane"),
          u_sunDir: gl.getUniformLocation(prog, "u_sunDir"),
          u_zoomFade: gl.getUniformLocation(prog, "u_zoomFade"),
          u_transition: gl.getUniformLocation(prog, "u_transition"),
          u_isVectorMode: gl.getUniformLocation(prog, "u_isVectorMode"),
        };
        ready = true;
      } catch (_) {
        ready = false;
      }
    },

    onRemove(_map, gl) {
      ready = false;
      if (vbo) { try { gl.deleteBuffer(vbo); } catch (_) {} vbo = null; }
      if (ibo) { try { gl.deleteBuffer(ibo); } catch (_) {} ibo = null; }
      if (prog) { try { gl.deleteProgram(prog); } catch (_) {} prog = null; }
      mapRef = null;
    },

    render(gl, args) {
      if (!ready || !visible || !prog || !vbo || !ibo) return;
      const proj = args?.defaultProjectionData;
      const transition = Number(proj?.projectionTransition ?? 0);
      if (!proj?.mainMatrix || transition <= 0.02) return;

      const z = mapRef?.getZoom?.() ?? 2;
      if (z >= 6.4) return;
      const zoomFade = z <= 4.4 ? 1.0 : Math.max(0, 1 - (z - 4.4) / 2.0);
      if (zoomFade <= 0.005) return;

      gl.useProgram(prog);
      if (locs.u_projection_matrix) gl.uniformMatrix4fv(locs.u_projection_matrix, false, proj.mainMatrix);
      if (locs.u_projection_clipping_plane && proj.clippingPlane) {
        gl.uniform4fv(locs.u_projection_clipping_plane, proj.clippingPlane);
      }
      if (locs.u_sunDir) gl.uniform3f(locs.u_sunDir, sunDir[0], sunDir[1], sunDir[2]);
      if (locs.u_zoomFade) gl.uniform1f(locs.u_zoomFade, zoomFade);
      if (locs.u_transition) gl.uniform1f(locs.u_transition, transition);
      if (locs.u_isVectorMode) gl.uniform1f(locs.u_isVectorMode, isVectorMode ? 1.0 : 0.0);

      if (typeof gl.bindVertexArray === "function") gl.bindVertexArray(null);

      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
      if (locs.a_spherePos >= 0) {
        gl.enableVertexAttribArray(locs.a_spherePos);
        gl.vertexAttribPointer(locs.a_spherePos, 3, gl.FLOAT, false, 0, 0);
      }

      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.CULL_FACE);

      gl.drawElements(gl.TRIANGLES, indexCount, gl.UNSIGNED_SHORT, 0);

      if (locs.a_spherePos >= 0) gl.disableVertexAttribArray(locs.a_spherePos);
    },
  };
}
