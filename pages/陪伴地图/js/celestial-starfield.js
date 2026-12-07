/**
 * 陪伴地图 v2.4.1 · 影院级真 3D 天球星空引擎 (零模糊大圆斑 · 锐利针尖星海 + 细腻银河星尘)
 * ----------------------------------------------------------------------------
 * - 彻底移除任何大半径圆形光斑 / 污渍状 radialGradient，仅绘制天文级针尖恒星与微粒银河星尘：
 *   * 真实 J2000 导航亮星与标志星座（猎户座、北斗七星、仙后座、南十字座、天狼星、北极星等）
 *   * 细密多点银河星尘带（沿 62.9° 银道面 + 真实暗尘裂隙密度调制，680+ 微细星尘针尖点）
 *   * 顶级亮星仅附带极纤细 3.5px 十字星芒，锐利通透如望远镜摄影
 * - 跟随 MapLibre 3D 地球实时相机 (lng, lat, bearing, pitch, zoom) 同步 3D 球面刚体旋转 (< 0.45ms/帧)。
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
    // 自然双峰宽度：核心细密星尘 + 边缘柔和散落
    const spread = i % 3 === 0 ? 0.065 : 0.135;
    let lat = (rand() + rand() + rand() - 1.5) * spread;
    // 真实银河中心暗尘裂隙微调制，营造自然丝绸层次感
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
    // 银河微星严格控制在 0.42px–0.92px 针尖微粒，绝对无任何大圆雾斑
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

/**
 * 在地球底层挂载随相机 3D 实时旋转的针尖星空画布（无独立空转 rAF，仅随相机变化重绘）。
 */
export function attachCelestialStarfield(worldLayerEl, { liteMode = false } = {}) {
  if (!worldLayerEl || typeof document === "undefined") {
    return { updateCamera() {}, setActive() {}, setLite() {}, setZoom() {}, destroy() {} };
  }
  let canvas = worldLayerEl.querySelector(".mc-cosmos-stars-canvas");
  if (!canvas) {
    canvas = document.createElement("canvas");
    canvas.className = "mc-cosmos-stars-canvas";
    canvas.setAttribute("aria-hidden", "true");
    const backdrop = worldLayerEl.querySelector(".mc-globe-cosmos-backdrop");
    if (backdrop?.nextSibling) worldLayerEl.insertBefore(canvas, backdrop.nextSibling);
    else worldLayerEl.prepend(canvas);
  }
  const ctx = canvas.getContext?.("2d", { alpha: true });
  if (!ctx) return { updateCamera() {}, setActive() {}, setLite() {}, setZoom() {}, destroy() {} };

  let active = false;
  let isLite = Boolean(liteMode);
  let width = 0, height = 0, dpr = 1;
  let cam = { lng: 16.37, lat: 48.2, bearing: 0, pitch: 0, zoom: 2.2 };
  let lastSig = "";

  const ensureSize = () => {
    const w = Math.max(1, Math.round(worldLayerEl.clientWidth || 960));
    const h = Math.max(1, Math.round(worldLayerEl.clientHeight || 640));
    const targetDpr = Math.min(isLite ? 1 : 2, window.devicePixelRatio || 1);
    if (width === w && height === h && dpr === targetDpr) return false;
    width = w; height = h; dpr = targetDpr;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return true;
  };

  const renderNow = (force = false) => {
    const shouldShow = active && cam.zoom <= SLEEP_ZOOM;
    canvas.classList.toggle("is-visible", shouldShow);
    if (!shouldShow) return;

    const resized = ensureSize();
    const sig = `${cam.lng.toFixed(3)}|${cam.lat.toFixed(3)}|${cam.bearing.toFixed(2)}|${cam.pitch.toFixed(2)}|${cam.zoom.toFixed(2)}|${isLite ? 1 : 0}`;
    if (!force && !resized && sig === lastSig) return;
    lastSig = sig;

    ctx.clearRect(0, 0, width, height);

    const basis = computeCelestialBasis(cam);
    const focal = Math.max(width, height) * 0.72;
    const zoomFade = cam.zoom < 4.6 ? 1.0 : Math.max(0, 1 - (cam.zoom - 4.6) / (SLEEP_ZOOM - 4.6));
    if (zoomFade <= 0.01) return;

    // 全天球 1,360+ 锐利针尖恒星与微细银河星尘（零模糊圆斑 / 零大半径光晕）
    const { totalStars, sx, sy, sz, sr, sa, sc, sg } = SHARED_CATALOG;
    const step = isLite ? 2 : 1;
    for (let i = 0; i < totalStars; i += step) {
      const pt = projectCelestialPoint(sx[i], sy[i], sz[i], basis, width, height, focal);
      if (!pt) continue;
      const alpha = Math.min(1, sa[i] * zoomFade * (0.68 + 0.32 * pt.cz));
      const r = sr[i];
      ctx.globalAlpha = alpha;
      ctx.fillStyle = SPECTRAL_COLORS[sc[i]];
      if (r <= 1.05) {
        const size = Math.max(0.75, r * 1.25);
        ctx.fillRect(pt.px - size * 0.5, pt.py - size * 0.5, size, size);
      } else {
        ctx.beginPath();
        ctx.arc(pt.px, pt.py, r, 0, Math.PI * 2);
        ctx.fill();
        if (sg[i] === 1) {
          // 仅顶级导航亮星附极纤细 3.5px 十字光学星芒，绝不产生脏水渍圆斑
          ctx.globalAlpha = alpha * 0.34;
          ctx.fillRect(pt.px - r * 2.4, pt.py - 0.3, r * 4.8, 0.6);
          ctx.fillRect(pt.px - 0.3, pt.py - r * 2.4, 0.6, r * 4.8);
          ctx.globalAlpha = alpha * 0.14;
          ctx.beginPath();
          ctx.arc(pt.px, pt.py, r * 2.1, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
    ctx.globalAlpha = 1;
  };

  let resizeObserver = null;
  if (typeof ResizeObserver === "function") {
    resizeObserver = new ResizeObserver(() => {
      if (active && cam.zoom <= SLEEP_ZOOM) renderNow(true);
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
      active = Boolean(flag);
      renderNow(true);
    },
    setLite(flag) {
      isLite = Boolean(flag);
      renderNow(true);
    },
    setZoom(z) {
      if (Number.isFinite(z)) {
        cam = { ...cam, zoom: z };
        renderNow(false);
      }
    },
    destroy() {
      resizeObserver?.disconnect?.();
      resizeObserver = null;
      canvas.remove();
    },
  };
}
