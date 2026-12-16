/**
 * 陪伴地图 v3.4.0 · 影院级真 3D 天球星空引擎 (WebGL2 Point-Sprite + 零缩放重绘 + 零同步回流)
 * ----------------------------------------------------------------------------
 * - 彻底移除任何大半径圆形光斑 / 污渍状径向圆，仅绘制天文级锐利针尖恒星与微细银河星尘：
 *   * 真实 J2000 导航亮星与标志星座（猎户座、北斗七星、仙后座、南十字座、天狼星、北极星等）
 *   * 细密多点银河星尘带（沿 62.9° 银道面 + 真实暗尘裂隙密度调制，680+ 微细星尘针尖点）
 *   * 顶级亮星仅附带极纤细 3.5px 十字光学星芒，锐利通透如望远镜摄影
 * - 零画质妥协性能升维：
 *   * 优先启用 WebGL2 Point-Sprite 单次静态 VBO 渲染（1,365 颗星 1 DrawCall，0 CPU 投影循环）
 *   * 优雅回退至零重绘 2D 缓存画布（支持无 WebGL2 环境与单测）
 *   * 缓存签名 `sig` 彻底移出 `cam.zoom`：`z < 4.6` 纯滚轮缩放 0 重绘；`4.6..5.8` 纯 GPU `opacity` 淡出
 *   * 尺寸严格由 `ResizeObserver` 缓存，热路径 0 次 `clientWidth/clientHeight` 同步布局回流
 * - 城市缩放 (zoom > 5.8) 自动 0.0 ms/帧 休眠。
 */

const DEG2RAD = Math.PI / 180;
const SLEEP_ZOOM = 5.8;

// 真实导航亮星 [赤经 RA(deg), 赤纬 Dec(deg), 视星等 mag, 光谱色索引 0..4]
// 光谱色索引: 0=O/B蓝白, 1=A纯白, 2=F/G暖白, 3=K淡金, 4=M橙红
const NAMED_NAV_STARS = [
  // 天狼星 / 老人星 / 大角 / 织女 / 五车二 / 南河三 / 水委一
  [101.29, -16.72, -1.46, 0], [95.99, -52.70, -0.74, 1], [213.92, 19.18, -0.05, 3],
  [279.23, 38.78, 0.03, 0], [79.17, 46.00, 0.08, 2], [114.83, 5.22, 0.34, 2],
  [24.43, -57.24, 0.46, 0], [297.70, 8.87, 0.76, 1], [68.98, 16.51, 0.86, 4],
  [201.30, -11.16, 0.97, 0], [247.35, -26.43, 1.06, 4], [116.33, 28.03, 1.14, 3],
  [344.41, -29.62, 1.16, 1], [310.36, 45.28, 1.25, 1], [152.09, 11.97, 1.35, 0],
  [37.95, 89.26, 1.98, 2], // 北极星 Polaris
  // 猎户座 Orion
  [88.79, 7.41, 0.42, 4], [78.63, -8.20, 0.13, 0], [81.28, 6.35, 1.64, 0],
  [83.00, -0.30, 2.23, 0], [84.05, -1.20, 1.69, 0], [85.19, -1.94, 1.77, 0], [86.94, -9.67, 2.09, 0],
  // 北斗七星 Ursa Major
  [165.93, 61.75, 1.79, 3], [165.46, 56.38, 2.37, 1], [178.46, 53.69, 2.44, 1],
  [183.86, 57.03, 3.31, 1], [193.51, 55.96, 1.77, 1], [200.98, 54.93, 2.23, 1], [206.89, 49.31, 1.86, 0],
  // 仙后座 Cassiopeia
  [10.13, 56.54, 2.23, 3], [2.29, 59.15, 2.27, 2], [14.18, 60.72, 2.47, 0],
  [21.45, 60.24, 2.68, 1], [28.60, 63.67, 3.38, 0],
  // 南十字座 Crux
  [186.65, -63.10, 0.76, 0], [191.93, -59.69, 1.25, 0], [187.79, -57.11, 1.63, 4], [183.79, -58.75, 2.79, 0],
  // 天鹅座 Cygnus & 天蝎座 Scorpius 核心亮星
  [305.56, 40.26, 2.23, 2], [292.68, 27.96, 3.08, 3], [311.55, 33.97, 2.48, 3],
  [263.40, -37.10, 1.62, 0], [264.33, -43.00, 1.86, 2], [240.08, -22.62, 2.32, 0],
];

const SPECTRAL_COLORS = [
  "#cfe6ff", // O/B 蓝白
  "#f6f9ff", // A 纯白
  "#fff8ec", // F/G 暖白
  "#ffe4b8", // K 淡金
  "#ffd0a8", // M 橙红
];

// 银河系北银极 (J2000: RA 192.8595°, Dec +27.1283°)
const NGP_RA = 192.8595 * DEG2RAD;
const NGP_DEC = 27.1283 * DEG2RAD;
const GAL_N = [
  Math.cos(NGP_DEC) * Math.cos(NGP_RA),
  Math.cos(NGP_DEC) * Math.sin(NGP_RA),
  Math.sin(NGP_DEC),
];

function buildBasisFromNormal(n) {
  const ref = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  let ux = ref[1] * n[2] - ref[2] * n[1];
  let uy = ref[2] * n[0] - ref[0] * n[2];
  let uz = ref[0] * n[1] - ref[1] * n[0];
  const uLen = Math.hypot(ux, uy, uz) || 1;
  ux /= uLen; uy /= uLen; uz /= uLen;
  const vx = n[1] * uz - n[2] * uy;
  const vy = n[2] * ux - n[0] * uz;
  const vz = n[0] * uy - n[1] * ux;
  return { u: [ux, uy, uz], v: [vx, vy, vz] };
}

export function buildCelestialCatalog() {
  const fieldCount = 640;
  const milkyCount = 680;
  const totalStars = NAMED_NAV_STARS.length + fieldCount + milkyCount;

  const sx = new Float32Array(totalStars);
  const sy = new Float32Array(totalStars);
  const sz = new Float32Array(totalStars);
  const sr = new Float32Array(totalStars);
  const sa = new Float32Array(totalStars);
  const sc = new Uint8Array(totalStars);
  const sg = new Uint8Array(totalStars);

  let idx = 0;
  // 1. 真实导航亮星（锐利针尖核 + 仅前 10 颗超亮星附极细星芒）
  for (const [raDeg, decDeg, mag, cIdx] of NAMED_NAV_STARS) {
    const ra = raDeg * DEG2RAD;
    const dec = decDeg * DEG2RAD;
    sx[idx] = Math.cos(dec) * Math.cos(ra);
    sy[idx] = Math.cos(dec) * Math.sin(ra);
    sz[idx] = Math.sin(dec);
    sr[idx] = mag < 0.2 ? 1.75 : mag < 1.1 ? 1.42 : mag < 2.0 ? 1.15 : 0.95;
    sa[idx] = mag < 0.2 ? 0.96 : mag < 1.1 ? 0.88 : 0.74;
    sc[idx] = cIdx;
    sg[idx] = mag < 0.9 ? 1 : 0;
    idx += 1;
  }

  let seed = 20261202;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  // 2. 天球背景恒星（真实幂律星等分布，全部 <= 1.25px 锐利针尖）
  for (let i = 0; i < fieldCount; i += 1) {
    const z = rand() * 2 - 1;
    const theta = rand() * Math.PI * 2;
    const rxy = Math.sqrt(Math.max(0, 1 - z * z));
    sx[idx] = rxy * Math.cos(theta);
    sy[idx] = rxy * Math.sin(theta);
    sz[idx] = z;
    const b = Math.pow(rand(), 2.2);
    sr[idx] = 0.48 + b * 0.76;
    sa[idx] = 0.16 + b * 0.64;
    sc[idx] = b > 0.78 ? 3 : b > 0.52 ? 0 : b > 0.26 ? 1 : 2;
    sg[idx] = 0;
    idx += 1;
  }

  // 3. 细腻多点银河星尘带（沿 62.9° 银道面 + 有机星云簇密度与暗尘裂隙，零大圆水渍斑！）
  const { u, v } = buildBasisFromNormal(GAL_N);
  for (let i = 0; i < milkyCount; i += 1) {
    const lon = rand() * Math.PI * 2;
    const spread = i % 3 === 0 ? 0.065 : 0.135;
    let lat = (rand() + rand() + rand() - 1.5) * spread;
    const rift = Math.sin(lon * 2.0 + 0.7) * 0.018;
    if (Math.abs(lat - rift) < 0.012 && rand() < 0.45) {
      lat += (lat >= rift ? 1 : -1) * (0.014 + rand() * 0.025);
    }
    const cLat = Math.cos(lat);
    const sLat = Math.sin(lat);
    const cLon = Math.cos(lon);
    const sLon = Math.sin(lon);
    sx[idx] = cLat * (cLon * u[0] + sLon * v[0]) + sLat * GAL_N[0];
    sy[idx] = cLat * (cLon * u[1] + sLon * v[1]) + sLat * GAL_N[1];
    sz[idx] = cLat * (cLon * u[2] + sLon * v[2]) + sLat * GAL_N[2];
    const b = Math.pow(rand(), 1.8);
    sr[idx] = 0.42 + b * 0.50;
    const densityBoost = 0.8 + 0.25 * Math.cos(lon - 1.4);
    sa[idx] = Math.min(0.62, (0.11 + b * 0.36) * densityBoost);
    sc[idx] = i % 5 === 0 ? 3 : i % 3 === 0 ? 0 : i % 2 === 0 ? 1 : 2;
    sg[idx] = 0;
    idx += 1;
  }

  return { totalStars, sx, sy, sz, sr, sa, sc, sg, maxStarRadiusPx: 1.8 };
}

const SHARED_CATALOG = buildCelestialCatalog();

/**
 * 打包全天球 1,365 颗恒星为 WebGL2 单静态 VBO（每星 7 floats = 28B，总计仅 38 KB 显存）。
 * 布局：[dirX, dirY, dirZ, radiusPx, baseAlpha, colorIndex, glowFlag]
 */
export function buildStarfieldVertexBuffer(catalog = SHARED_CATALOG) {
  const { totalStars, sx, sy, sz, sr, sa, sc, sg } = catalog;
  const buf = new Float32Array(totalStars * 7);
  for (let i = 0; i < totalStars; i += 1) {
    const o = i * 7;
    buf[o] = sx[i];
    buf[o + 1] = sy[i];
    buf[o + 2] = sz[i];
    buf[o + 3] = sr[i];
    buf[o + 4] = sa[i];
    buf[o + 5] = sc[i];
    buf[o + 6] = sg[i];
  }
  return buf;
}

export const STARFIELD_VS = `#version 300 es
precision highp float;

in vec3 a_dir;
in vec4 a_meta;

uniform vec3 u_basisR;
uniform vec3 u_basisU;
uniform vec3 u_basisZ;
uniform vec2 u_viewport;
uniform float u_focal;
uniform float u_dpr;

out vec3 v_color;
out float v_alpha;
out float v_glow;
out float v_radiusPx;

vec3 spectralColor(float idx) {
  if (idx < 0.5) return vec3(0.812, 0.902, 1.000);
  if (idx < 1.5) return vec3(0.965, 0.976, 1.000);
  if (idx < 2.5) return vec3(1.000, 0.973, 0.925);
  if (idx < 3.5) return vec3(1.000, 0.894, 0.722);
  return vec3(1.000, 0.816, 0.659);
}

void main() {
  float cz = dot(a_dir, u_basisZ);
  if (cz <= 0.04) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    gl_PointSize = 0.0;
    v_alpha = 0.0;
    v_glow = 0.0;
    v_radiusPx = 0.0;
    v_color = vec3(1.0);
    return;
  }
  float cx = dot(a_dir, u_basisR);
  float cy = dot(a_dir, u_basisU);
  float inv = u_focal / (0.68 + cz);
  float px = u_viewport.x * 0.5 + cx * inv;
  float py = u_viewport.y * 0.5 - cy * inv;
  vec2 ndc = vec2((px / max(1.0, u_viewport.x)) * 2.0 - 1.0, 1.0 - (py / max(1.0, u_viewport.y)) * 2.0);
  gl_Position = vec4(ndc, 0.0, 1.0);

  float r = a_meta.x;
  float glow = a_meta.w;
  float spriteCssPx = glow > 0.5 ? max(7.0, r * 5.2) : max(1.5, r * 2.6);
  gl_PointSize = clamp(spriteCssPx * u_dpr, 1.25, 24.0);

  v_color = spectralColor(a_meta.z);
  v_alpha = clamp(a_meta.y * (0.68 + 0.32 * cz), 0.0, 1.0);
  v_glow = glow;
  v_radiusPx = r;
}
`;

export const STARFIELD_CUSTOM_VS = `#version 300 es
precision highp float;

in vec3 a_dir;
in vec4 a_meta;

uniform vec3 u_basisR;
uniform vec3 u_basisU;
uniform vec3 u_basisZ;
uniform vec2 u_viewport;
uniform float u_focal;
uniform float u_dpr;
uniform float u_zoomFade;

out vec3 v_color;
out float v_alpha;
out float v_glow;
out float v_radiusPx;

vec3 spectralColor(float idx) {
  if (idx < 0.5) return vec3(0.812, 0.902, 1.000);
  if (idx < 1.5) return vec3(0.965, 0.976, 1.000);
  if (idx < 2.5) return vec3(1.000, 0.973, 0.925);
  if (idx < 3.5) return vec3(1.000, 0.894, 0.722);
  return vec3(1.000, 0.816, 0.659);
}

void main() {
  float cz = dot(a_dir, u_basisZ);
  if (cz <= 0.04 || u_zoomFade <= 0.004) {
    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    gl_PointSize = 0.0;
    v_alpha = 0.0;
    v_glow = 0.0;
    v_radiusPx = 0.0;
    v_color = vec3(1.0);
    return;
  }
  float cx = dot(a_dir, u_basisR);
  float cy = dot(a_dir, u_basisU);
  float inv = u_focal / (0.68 + cz);
  float px = u_viewport.x * 0.5 + cx * inv;
  float py = u_viewport.y * 0.5 - cy * inv;
  vec2 ndc = vec2((px / max(1.0, u_viewport.x)) * 2.0 - 1.0, 1.0 - (py / max(1.0, u_viewport.y)) * 2.0);
  // Placed at NDC z=0.9999 (window Z=0.99995 under depthRange[0,1]): strictly behind MapLibre 3D globe depth
  // and strictly in front of cleared empty-space depth (1.0), giving pixel-accurate Earth occlusion with alpha:false!
  gl_Position = vec4(ndc, 0.9999, 1.0);

  float r = a_meta.x;
  float glow = a_meta.w;
  float spriteCssPx = glow > 0.5 ? max(7.0, r * 5.2) : max(1.5, r * 2.6);
  gl_PointSize = clamp(spriteCssPx * u_dpr, 1.25, 24.0);

  v_color = spectralColor(a_meta.z);
  v_alpha = clamp(a_meta.y * (0.68 + 0.32 * cz) * u_zoomFade, 0.0, 1.0);
  v_glow = glow;
  v_radiusPx = r;
}
`;

export const STARFIELD_FS = `#version 300 es
precision highp float;

in vec3 v_color;
in float v_alpha;
in float v_glow;
in float v_radiusPx;

out vec4 fragColor;

void main() {
  if (v_alpha <= 0.004) discard;
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  float d = length(p);

  float shape = 0.0;
  if (v_glow > 0.5) {
    float core = 1.0 - smoothstep(0.18, 0.36, d);
    float spikeH = (1.0 - smoothstep(0.03, 0.095, abs(p.y))) * (1.0 - smoothstep(0.18, 0.96, abs(p.x)));
    float spikeV = (1.0 - smoothstep(0.03, 0.095, abs(p.x))) * (1.0 - smoothstep(0.18, 0.96, abs(p.y)));
    float halo = (1.0 - smoothstep(0.24, 0.82, d)) * 0.14;
    shape = clamp(core + max(spikeH, spikeV) * 0.36 + halo, 0.0, 1.0);
  } else {
    float edge = v_radiusPx <= 1.05 ? 0.55 : 0.72;
    shape = 1.0 - smoothstep(edge * 0.42, edge, d);
  }

  float a = shape * v_alpha;
  if (a <= 0.004) discard;
  fragColor = vec4(v_color * a, a);
}
`;

/**
 * 构建由地球相机状态 (lng, lat, bearing, pitch) 决定的 3x3 天球观测基底矩阵。
 */
export function computeCelestialBasis({ lng = 0, lat = 0, bearing = 0, pitch = 0 } = {}) {
  const lam = (Number.isFinite(lng) ? lng : 0) * DEG2RAD;
  const phi = (Number.isFinite(lat) ? lat : 0) * DEG2RAD;
  const bear = (Number.isFinite(bearing) ? bearing : 0) * DEG2RAD;
  const pit = Math.max(0, Math.min(80, Number.isFinite(pitch) ? pitch : 0)) * DEG2RAD;

  const cPhi = Math.cos(phi), sPhi = Math.sin(phi);
  const cLam = Math.cos(lam), sLam = Math.sin(lam);

  const fx = cPhi * cLam, fy = cPhi * sLam, fz = sPhi;
  const ex = -sLam, ey = cLam, ez = 0;
  const nx = -sPhi * cLam, ny = -sPhi * sLam, nz = cPhi;

  const cB = Math.cos(bear), sB = Math.sin(bear);
  const rx = ex * cB - nx * sB;
  const ry = ey * cB - ny * sB;
  const rz = ez * cB - nz * sB;

  const ux0 = ex * sB + nx * cB;
  const uy0 = ey * sB + ny * cB;
  const uz0 = ez * sB + nz * cB;

  const cP = Math.cos(pit * 0.72), sP = Math.sin(pit * 0.72);
  const zx = fx * cP + ux0 * sP;
  const zy = fy * cP + uy0 * sP;
  const zz = fz * cP + uz0 * sP;

  const ux = -fx * sP + ux0 * cP;
  const uy = -fy * sP + uy0 * cP;
  const uz = -fz * sP + uz0 * cP;

  return { rx, ry, rz, ux, uy, uz, zx, zy, zz };
}

export function projectCelestialPoint(x, y, z, basis, width, height, focal) {
  const cz = x * basis.zx + y * basis.zy + z * basis.zz;
  if (cz <= 0.04) return null;
  const cx = x * basis.rx + y * basis.ry + z * basis.rz;
  const cy = x * basis.ux + y * basis.uy + z * basis.uz;
  const inv = focal / (0.68 + cz);
  const px = width * 0.5 + cx * inv;
  const py = height * 0.5 - cy * inv;
  if (px < -10 || px > width + 10 || py < -10 || py > height + 10) return null;
  return { px, py, cz };
}

function initWebGl2Starfield(canvas) {
  let gl = null;
  try {
    gl = canvas.getContext?.("webgl2", {
      alpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      preserveDrawingBuffer: false,
      powerPreference: "low-power",
    });
  } catch (_) {
    gl = null;
  }
  if (!gl || typeof gl.createShader !== "function" || typeof gl.drawArrays !== "function") return null;

  try {
    const compile = (type, src) => {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        gl.deleteShader(sh);
        return null;
      }
      return sh;
    };
    const vs = compile(gl.VERTEX_SHADER, STARFIELD_VS);
    const fs = compile(gl.FRAGMENT_SHADER, STARFIELD_FS);
    if (!vs || !fs) {
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      return null;
    }
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      gl.deleteProgram(prog);
      return null;
    }

    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, buildStarfieldVertexBuffer(SHARED_CATALOG), gl.STATIC_DRAW);

    const locs = {
      a_dir: gl.getAttribLocation(prog, "a_dir"),
      a_meta: gl.getAttribLocation(prog, "a_meta"),
      u_basisR: gl.getUniformLocation(prog, "u_basisR"),
      u_basisU: gl.getUniformLocation(prog, "u_basisU"),
      u_basisZ: gl.getUniformLocation(prog, "u_basisZ"),
      u_viewport: gl.getUniformLocation(prog, "u_viewport"),
      u_focal: gl.getUniformLocation(prog, "u_focal"),
      u_dpr: gl.getUniformLocation(prog, "u_dpr"),
    };

    const draw = (basis, width, height, dpr, isLite) => {
      const physW = Math.max(1, Math.round(width * dpr));
      const physH = Math.max(1, Math.round(height * dpr));
      gl.viewport(0, 0, physW, physH);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);

      gl.useProgram(prog);
      if (locs.u_basisR) gl.uniform3f(locs.u_basisR, basis.rx, basis.ry, basis.rz);
      if (locs.u_basisU) gl.uniform3f(locs.u_basisU, basis.ux, basis.uy, basis.uz);
      if (locs.u_basisZ) gl.uniform3f(locs.u_basisZ, basis.zx, basis.zy, basis.zz);
      if (locs.u_viewport) gl.uniform2f(locs.u_viewport, width, height);
      if (locs.u_focal) gl.uniform1f(locs.u_focal, Math.max(width, height) * 0.72);
      if (locs.u_dpr) gl.uniform1f(locs.u_dpr, dpr);

      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      const stride = 7 * 4;
      if (locs.a_dir >= 0) {
        gl.enableVertexAttribArray(locs.a_dir);
        gl.vertexAttribPointer(locs.a_dir, 3, gl.FLOAT, false, stride, 0);
      }
      if (locs.a_meta >= 0) {
        gl.enableVertexAttribArray(locs.a_meta);
        gl.vertexAttribPointer(locs.a_meta, 4, gl.FLOAT, false, stride, 12);
      }

      gl.enable(gl.BLEND);
      gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      const count = isLite ? Math.ceil(SHARED_CATALOG.totalStars * 0.52) : SHARED_CATALOG.totalStars;
      gl.drawArrays(gl.POINTS, 0, count);
    };

    const dispose = () => {
      try { gl.deleteBuffer(vbo); } catch (_) {}
      try { gl.deleteProgram(prog); } catch (_) {}
    };

    return { gl, draw, dispose };
  } catch (_) {
    return null;
  }
}

/**
 * 在地球底层挂载随相机 3D 实时旋转的针尖星空画布（优先 WebGL2 Point-Sprite，零缩放重绘、零同步回流）。
 */
export function attachCelestialStarfield(worldLayerEl, { liteMode = false } = {}) {
  const noop = {
    updateCamera() {},
    setActive() {},
    setLite() {},
    setZoom() {},
    destroy() {},
    getRenderBackend: () => "none",
    getStats: () => ({ backend: "none", drawCalls: 0, skippedZoomRedraws: 0, width: 0, height: 0, totalStars: SHARED_CATALOG.totalStars }),
  };
  if (!worldLayerEl || typeof document === "undefined") return noop;

  let canvas = worldLayerEl.querySelector?.(".mc-cosmos-stars-canvas");
  if (!canvas) {
    canvas = document.createElement("canvas");
    canvas.className = "mc-cosmos-stars-canvas";
    canvas.setAttribute?.("aria-hidden", "true");
    const backdrop = worldLayerEl.querySelector?.(".mc-globe-cosmos-backdrop");
    if (backdrop?.nextSibling) worldLayerEl.insertBefore(canvas, backdrop.nextSibling);
    else worldLayerEl.prepend?.(canvas);
  }

  let glRenderer = initWebGl2Starfield(canvas);
  let ctx2d = glRenderer ? null : canvas.getContext?.("2d", { alpha: true });
  if (!glRenderer && !ctx2d) return noop;

  let backend = glRenderer ? "webgl2" : "2d";

  let active = false;
  let isLite = Boolean(liteMode);
  // 尺寸仅在挂载时读取一次，后续完全由 ResizeObserver contentRect 驱动，热路径 0 次 clientWidth/Height 回流！
  let cachedW = Math.max(1, Math.round(worldLayerEl.clientWidth || 960));
  let cachedH = Math.max(1, Math.round(worldLayerEl.clientHeight || 640));
  let width = 0, height = 0, dpr = 1;
  let cam = { lng: 16.37, lat: 48.2, bearing: 0, pitch: 0, zoom: 2.2 };
  let lastSig = "";
  let lastVisible = null;
  let lastOpacityStr = "";
  let drawCalls = 0;
  let skippedZoomRedraws = 0;

  const syncBufferSize = () => {
    const devDpr = typeof window !== "undefined" ? (window.devicePixelRatio || 1) : 1;
    const targetDpr = Math.min(isLite ? 1 : 2, devDpr);
    if (width === cachedW && height === cachedH && dpr === targetDpr) return false;
    width = cachedW;
    height = cachedH;
    dpr = targetDpr;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    if (ctx2d) ctx2d.setTransform?.(dpr, 0, 0, dpr, 0, 0);
    return true;
  };

  const draw2dFallback = (basis) => {
    if (!ctx2d) return;
    ctx2d.clearRect(0, 0, width, height);
    const focal = Math.max(width, height) * 0.72;
    const { totalStars, sx, sy, sz, sr, sa, sc, sg } = SHARED_CATALOG;
    const step = isLite ? 2 : 1;
    for (let i = 0; i < totalStars; i += step) {
      const pt = projectCelestialPoint(sx[i], sy[i], sz[i], basis, width, height, focal);
      if (!pt) continue;
      const alpha = Math.min(1, sa[i] * (0.68 + 0.32 * pt.cz));
      const r = sr[i];
      ctx2d.globalAlpha = alpha;
      ctx2d.fillStyle = SPECTRAL_COLORS[sc[i]];
      if (r <= 1.05) {
        const size = Math.max(0.75, r * 1.25);
        ctx2d.fillRect(pt.px - size * 0.5, pt.py - size * 0.5, size, size);
      } else {
        ctx2d.beginPath();
        ctx2d.arc(pt.px, pt.py, r, 0, Math.PI * 2);
        ctx2d.fill();
        if (sg[i] === 1) {
          ctx2d.globalAlpha = alpha * 0.34;
          ctx2d.fillRect(pt.px - r * 2.4, pt.py - 0.3, r * 4.8, 0.6);
          ctx2d.fillRect(pt.px - 0.3, pt.py - r * 2.4, 0.6, r * 4.8);
          ctx2d.globalAlpha = alpha * 0.14;
          ctx2d.beginPath();
          ctx2d.arc(pt.px, pt.py, r * 2.1, 0, Math.PI * 2);
          ctx2d.fill();
        }
      }
    }
    ctx2d.globalAlpha = 1;
  };

  const renderNow = (force = false) => {
    const zoomFade = cam.zoom < 4.6 ? 1.0 : Math.max(0, 1 - (cam.zoom - 4.6) / (SLEEP_ZOOM - 4.6));
    const shouldShow = active && cam.zoom <= SLEEP_ZOOM && zoomFade > 0.01;
    if (shouldShow !== lastVisible) {
      lastVisible = shouldShow;
      canvas.classList?.toggle?.("is-visible", shouldShow);
    }
    if (!shouldShow) {
      if (lastOpacityStr !== "0" && canvas.style) {
        lastOpacityStr = "0";
        canvas.style.opacity = "0";
      }
      return;
    }

    // 4.6..5.8 缩放淡出完全走 GPU 合成层 opacity，绝不触发像素重绘！
    const opStr = zoomFade >= 0.995 ? "1" : zoomFade.toFixed(3);
    if (opStr !== lastOpacityStr && canvas.style) {
      lastOpacityStr = opStr;
      canvas.style.opacity = opStr;
    }

    const resized = syncBufferSize();
    // 签名严格剔除 cam.zoom：纯滚轮缩放时天球方向未变，0 重绘直接早退！
    const qLng = (Math.round(cam.lng * 50) / 50).toFixed(2);
    const qLat = (Math.round(cam.lat * 50) / 50).toFixed(2);
    const qBear = (Math.round(cam.bearing * 20) / 20).toFixed(2);
    const qPit = (Math.round(cam.pitch * 20) / 20).toFixed(2);
    const sig = `${qLng}|${qLat}|${qBear}|${qPit}|${isLite ? 1 : 0}`;
    if (!force && !resized && sig === lastSig) {
      skippedZoomRedraws += 1;
      return;
    }
    lastSig = sig;

    const basis = computeCelestialBasis(cam);
    if (glRenderer) {
      glRenderer.draw(basis, width, height, dpr, isLite);
    } else if (ctx2d) {
      draw2dFallback(basis);
    } else {
      return;
    }
    drawCalls += 1;
  };

  const onContextLost = (ev) => {
    ev?.preventDefault?.();
  };
  const onContextRestored = () => {
    if (glRenderer || backend === "webgl2") {
      try { glRenderer?.dispose?.(); } catch (_) {}
      glRenderer = initWebGl2Starfield(canvas);
      if (glRenderer) {
        backend = "webgl2";
      } else {
        try { ctx2d = canvas.getContext?.("2d", { alpha: true }) || null; } catch (_) { ctx2d = null; }
        // Per HTML Canvas spec, a canvas bound to WebGL cannot also yield a 2D context;
        // swap in a fresh 2D fallback canvas and release the dead WebGL canvas cleanly.
        if (!ctx2d && typeof document !== "undefined" && typeof document.createElement === "function") {
          const fresh = document.createElement("canvas");
          fresh.className = "mc-cosmos-stars-canvas";
          fresh.setAttribute?.("aria-hidden", "true");
          const freshCtx = (() => { try { return fresh.getContext?.("2d", { alpha: true }) || null; } catch (_) { return null; } })();
          if (freshCtx) {
            try {
              canvas.removeEventListener?.("webglcontextlost", onContextLost);
              canvas.removeEventListener?.("webglcontextrestored", onContextRestored);
            } catch (_) {}
            if (canvas.parentNode?.replaceChild) canvas.parentNode.replaceChild(fresh, canvas);
            else {
              canvas.remove?.();
              worldLayerEl.prepend?.(fresh);
            }
            canvas.width = 0;
            canvas.height = 0;
            canvas = fresh;
            ctx2d = freshCtx;
            width = 0;
            height = 0;
            lastVisible = null;
            lastOpacityStr = "";
          }
        }
        backend = ctx2d ? "2d" : "none";
      }
      lastSig = "";
      if ((glRenderer || ctx2d) && active && cam.zoom <= SLEEP_ZOOM) renderNow(true);
    }
  };
  if (glRenderer && typeof canvas.addEventListener === "function") {
    canvas.addEventListener("webglcontextlost", onContextLost);
    canvas.addEventListener("webglcontextrestored", onContextRestored);
  }

  let resizeObserver = null;
  if (typeof ResizeObserver === "function") {
    resizeObserver = new ResizeObserver((entries) => {
      const rect = entries?.[0]?.contentRect;
      const nextW = Math.max(1, Math.round(rect?.width || worldLayerEl.clientWidth || cachedW));
      const nextH = Math.max(1, Math.round(rect?.height || worldLayerEl.clientHeight || cachedH));
      if (nextW !== cachedW || nextH !== cachedH) {
        cachedW = nextW;
        cachedH = nextH;
        if (active && cam.zoom <= SLEEP_ZOOM) renderNow(true);
      }
    });
    resizeObserver.observe(worldLayerEl);
  }

  return {
    updateCamera(nextCam) {
      if (!nextCam) return;
      cam = {
        lng: Number.isFinite(nextCam.lng) ? nextCam.lng : cam.lng,
        lat: Number.isFinite(nextCam.lat) ? nextCam.lat : cam.lat,
        bearing: Number.isFinite(nextCam.bearing) ? nextCam.bearing : cam.bearing,
        pitch: Number.isFinite(nextCam.pitch) ? nextCam.pitch : cam.pitch,
        zoom: Number.isFinite(nextCam.zoom) ? nextCam.zoom : cam.zoom,
      };
      renderNow(false);
    },
    setActive(flag) {
      const next = Boolean(flag);
      if (next === active && lastVisible !== null) return;
      active = next;
      renderNow(true);
    },
    setLite(flag) {
      const next = Boolean(flag);
      if (next === isLite) return;
      isLite = next;
      renderNow(true);
    },
    setZoom(z) {
      if (Number.isFinite(z)) {
        cam = { ...cam, zoom: z };
        renderNow(false);
      }
    },
    getRenderBackend() {
      return backend;
    },
    getStats() {
      return { backend, drawCalls, skippedZoomRedraws, width, height, totalStars: SHARED_CATALOG.totalStars };
    },
    destroy() {
      resizeObserver?.disconnect?.();
      resizeObserver = null;
      if (typeof canvas.removeEventListener === "function") {
        canvas.removeEventListener("webglcontextlost", onContextLost);
        canvas.removeEventListener("webglcontextrestored", onContextRestored);
      }
      const loseExt = glRenderer?.gl?.getExtension?.("WEBGL_lose_context");
      glRenderer?.dispose?.();
      try { loseExt?.loseContext?.(); } catch (_) {}
      glRenderer = null;
      ctx2d = null;
      canvas.width = 0;
      canvas.height = 0;
      canvas.remove?.();
    },
  };
}

/**
 * 单 WebGL2 上下文内联星空 CustomLayer（零副画布、解禁主画布 `alpha: false` DirectComposition 硬件零拷贝叠加）：
 * - 直接复用 MapLibre 主 WebGL2 上下文在 `layers[0]` 之前绘制 1,365 颗 J2000 针尖恒星与银河星尘；
 * - 借助 MapLibre 球面深度预写 + `depthRange(0,1)` + `z_ndc=0.9999` 自动实现像素级地球遮挡；
 * - 城市缩放 (`z > 5.8`) 或平面投影瞬间 0 DrawCall 早退。
 */
export function createCelestialStarfieldCustomLayer(id = "mc-cosmos-starfield-gl", { liteMode = false } = {}) {
  let mapRef = null;
  let program = null;
  let vbo = null;
  let vao = null;
  let locs = null;
  let isLite = Boolean(liteMode);
  let active = true;
  let drawCalls = 0;

  return {
    id,
    type: "custom",
    renderingMode: "2d",
    isReady() {
      return Boolean(program && vbo);
    },
    setLite(flag) {
      const next = Boolean(flag);
      if (next === isLite) return;
      isLite = next;
      try { mapRef?.triggerRepaint?.(); } catch (_) {}
    },
    setActive(flag) {
      const next = Boolean(flag);
      if (next === active) return;
      active = next;
      try { mapRef?.triggerRepaint?.(); } catch (_) {}
    },
    getStats() {
      return { backend: program ? "maplibre-custom-webgl2" : "none", drawCalls, totalStars: SHARED_CATALOG.totalStars };
    },
    onAdd(map, gl) {
      mapRef = map;
      if (!gl || typeof gl.createShader !== "function" || typeof gl.drawArrays !== "function") return;
      try {
        const compile = (type, src) => {
          const sh = gl.createShader(type);
          gl.shaderSource(sh, src);
          gl.compileShader(sh);
          if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
            gl.deleteShader(sh);
            return null;
          }
          return sh;
        };
        const vs = compile(gl.VERTEX_SHADER, STARFIELD_CUSTOM_VS);
        const fs = compile(gl.FRAGMENT_SHADER, STARFIELD_FS);
        if (!vs || !fs) {
          if (vs) gl.deleteShader(vs);
          if (fs) gl.deleteShader(fs);
          return;
        }
        const prog = gl.createProgram();
        gl.attachShader(prog, vs);
        gl.attachShader(prog, fs);
        gl.linkProgram(prog);
        gl.deleteShader(vs);
        gl.deleteShader(fs);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
          gl.deleteProgram(prog);
          return;
        }
        const buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, buildStarfieldVertexBuffer(SHARED_CATALOG), gl.STATIC_DRAW);

        const aDir = gl.getAttribLocation(prog, "a_dir");
        const aMeta = gl.getAttribLocation(prog, "a_meta");
        if (typeof gl.createVertexArray === "function") {
          vao = gl.createVertexArray();
          gl.bindVertexArray(vao);
          gl.bindBuffer(gl.ARRAY_BUFFER, buf);
          const stride = 7 * 4;
          if (aDir >= 0) { gl.enableVertexAttribArray(aDir); gl.vertexAttribPointer(aDir, 3, gl.FLOAT, false, stride, 0); }
          if (aMeta >= 0) { gl.enableVertexAttribArray(aMeta); gl.vertexAttribPointer(aMeta, 4, gl.FLOAT, false, stride, 12); }
          gl.bindVertexArray(null);
        }

        program = prog;
        vbo = buf;
        locs = {
          a_dir: aDir,
          a_meta: aMeta,
          u_basisR: gl.getUniformLocation(prog, "u_basisR"),
          u_basisU: gl.getUniformLocation(prog, "u_basisU"),
          u_basisZ: gl.getUniformLocation(prog, "u_basisZ"),
          u_viewport: gl.getUniformLocation(prog, "u_viewport"),
          u_focal: gl.getUniformLocation(prog, "u_focal"),
          u_dpr: gl.getUniformLocation(prog, "u_dpr"),
          u_zoomFade: gl.getUniformLocation(prog, "u_zoomFade"),
        };
      } catch (_) {
        program = null;
        vbo = null;
      }
    },
    render(gl, options) {
      if (!program || !vbo || !mapRef || !active) return;
      const z = Number(mapRef.getZoom?.() ?? 12);
      if (!Number.isFinite(z) || z > SLEEP_ZOOM) return;
      const pTrans = Number(options?.defaultProjectionData?.projectionTransition);
      if (Number.isFinite(pTrans) && pTrans < 0.05) return;
      const zoomFade = z < 4.6 ? 1.0 : Math.max(0, 1 - (z - 4.6) / (SLEEP_ZOOM - 4.6));
      if (zoomFade <= 0.005) return;

      const center = mapRef.getCenter?.() || { lng: 16.37, lat: 48.2 };
      const bearing = Number(mapRef.getBearing?.() || 0);
      const pitch = Number(mapRef.getPitch?.() || 0);
      const basis = computeCelestialBasis({ lng: center.lng, lat: center.lat, bearing, pitch });

      const dpr = Math.max(1, Number(mapRef.getPixelRatio?.()) || (typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1));
      const physW = Math.max(1, Number(gl.canvas?.width) || 1280);
      const physH = Math.max(1, Number(gl.canvas?.height) || 800);
      const width = physW / dpr;
      const height = physH / dpr;

      gl.useProgram(program);
      if (locs.u_basisR) gl.uniform3f(locs.u_basisR, basis.rx, basis.ry, basis.rz);
      if (locs.u_basisU) gl.uniform3f(locs.u_basisU, basis.ux, basis.uy, basis.uz);
      if (locs.u_basisZ) gl.uniform3f(locs.u_basisZ, basis.zx, basis.zy, basis.zz);
      if (locs.u_viewport) gl.uniform2f(locs.u_viewport, width, height);
      if (locs.u_focal) gl.uniform1f(locs.u_focal, Math.max(width, height) * 0.72);
      if (locs.u_dpr) gl.uniform1f(locs.u_dpr, dpr);
      if (locs.u_zoomFade) gl.uniform1f(locs.u_zoomFade, zoomFade);

      if (vao && typeof gl.bindVertexArray === "function") {
        gl.bindVertexArray(vao);
      } else {
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        const stride = 7 * 4;
        if (locs.a_dir >= 0) { gl.enableVertexAttribArray(locs.a_dir); gl.vertexAttribPointer(locs.a_dir, 3, gl.FLOAT, false, stride, 0); }
        if (locs.a_meta >= 0) { gl.enableVertexAttribArray(locs.a_meta); gl.vertexAttribPointer(locs.a_meta, 4, gl.FLOAT, false, stride, 12); }
      }

      gl.enable?.(gl.DEPTH_TEST);
      gl.depthMask?.(false);
      gl.depthFunc?.(gl.LEQUAL);
      gl.depthRange?.(0.0, 1.0);
      gl.enable?.(gl.BLEND);
      gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

      const count = isLite ? Math.ceil(SHARED_CATALOG.totalStars * 0.52) : SHARED_CATALOG.totalStars;
      gl.drawArrays(gl.POINTS, 0, count);
      drawCalls += 1;

      gl.depthMask?.(true);
      if (vao && typeof gl.bindVertexArray === "function") {
        gl.bindVertexArray(null);
      } else {
        if (locs.a_dir >= 0) gl.disableVertexAttribArray?.(locs.a_dir);
        if (locs.a_meta >= 0) gl.disableVertexAttribArray?.(locs.a_meta);
      }
    },
    destroy() {
      active = false;
      mapRef = null;
    },
    onRemove(_map, gl) {
      try { if (vao) gl?.deleteVertexArray?.(vao); } catch (_) {}
      try { if (vbo) gl?.deleteBuffer?.(vbo); } catch (_) {}
      try { if (program) gl?.deleteProgram?.(program); } catch (_) {}
      vao = null;
      vbo = null;
      program = null;
      locs = null;
      mapRef = null;
    },
  };
}
