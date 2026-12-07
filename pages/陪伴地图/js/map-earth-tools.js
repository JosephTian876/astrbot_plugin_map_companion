/**
 * 陪伴地图 · Google-Earth 级纯工具库（高程解码 / 多边形面积 / 海拔剖面 SVG / 金色经纬网格 / 快捷键 / 6-DOF 哈希同步）
 * ----------------------------------------------------------------------------
 * - 零外部依赖、100% 沙盒 iframe 安全。
 * - 严格中立全球地标目录，零任何硬编码私人设定。
 */

import { isPlaceUndiscovered } from "./journey-planner.js";
import { apiClient } from "./api-client.js";
import { attachPhotoPinErrorFallback, resolvePhotoSrc } from "./photo-pin-hydrator.js";
import { registerLocalPlacesProvider, registerNaturalEarthCities, searchLocalGlobalPlaces } from "./map-local-search-index.js";
import { buildTetherGreatCircleCoords, isCompanionTravelling, isDistanceArcVisible, isEdgeOnDemandVisible, isGroundTransitMode, normalizeWaypointsLngLat, splitPolylineByProgress } from "./route-geometry.js";
export { registerLocalPlacesProvider, registerNaturalEarthCities };
export { buildInteractiveElevationProfile, computeElevationProfileData, interpolateElevationSampleAtRatio, mountInteractiveElevationProfile } from "./map-elevation-replay.js";
export {
  buildDynamicGraticuleData, buildGraticuleGeoJson, computeHorizonFadeOpacity,
  detachGraticuleOverlay, formatGraticuleDegreeLabel, GOLD_REFERENCE_PARALLELS,
  GRATICULE_STEP_LADDER, resolveGraticuleStepDeg, syncGraticuleOverlayLayers,
} from "./map-graticule-ge.js";

const DEG2RAD = Math.PI / 180;
const EARTH_RADIUS_KM = 6371.0088;
const KM_TO_MI = 0.621371192;
const M_TO_FT = 3.280839895;
const KM2_TO_MI2 = 0.386102159;

// ==================== 1. Terrarium RGB 高程解码与单位制格式化 ====================

/** 解码 AWS / Mapzen Terrarium PNG RGB 像素值 → 真实海拔（米） */
export function decodeTerrariumRgbMeters(r, g, b) {
  const rr = Number.isFinite(r) ? r : 0;
  const gg = Number.isFinite(g) ? g : 0;
  const bb = Number.isFinite(b) ? b : 0;
  return rr * 256 + gg + bb / 256 - 32768;
}

function toDmsPart(val, pos, neg) {
  const num = Number.isFinite(val) ? val : 0;
  const hemi = num >= 0 ? pos : neg;
  const abs = Math.abs(num);
  const d = Math.floor(abs);
  const mFloat = (abs - d) * 60;
  const m = Math.floor(mFloat);
  const s = ((mFloat - m) * 60).toFixed(2).padStart(5, "0");
  return `${d}°${String(m).padStart(2, "0")}'${s}"${hemi}`;
}

export function formatCoordByMode(lat, lng, coordFormat = "dms") {
  const la = Number.isFinite(lat) ? lat : 0;
  const ln = Number.isFinite(lng) ? lng : 0;
  if (coordFormat === "decimal") {
    return `${Math.abs(la).toFixed(4)}°${la >= 0 ? "N" : "S"}, ${Math.abs(ln).toFixed(4)}°${ln >= 0 ? "E" : "W"}`;
  }
  return `${toDmsPart(la, "N", "S")} ${toDmsPart(ln, "E", "W")}`;
}

export function formatDistanceByUnit(km, unitSystem = "metric") {
  const val = Math.max(0, Number(km) || 0);
  if (unitSystem === "imperial") {
    const mi = val * KM_TO_MI;
    if (mi < 0.2) return `${Math.round(val * 1000 * M_TO_FT).toLocaleString("en-US")} 英尺`;
    if (mi < 100) return `${mi.toFixed(2)} 英里`;
    return `${Math.round(mi).toLocaleString("en-US")} 英里`;
  }
  if (val < 1) return `${Math.round(val * 1000)} 米`;
  if (val < 100) return `${val.toFixed(2)} 公里`;
  return `${Math.round(val).toLocaleString("en-US")} 公里`;
}

export function formatAltitudeByUnit(meters, unitSystem = "metric") {
  const m = Math.max(0, Math.round(Number(meters) || 0));
  if (unitSystem === "imperial") {
    const ft = Math.round(m * M_TO_FT);
    if (ft >= 5280) return `相机: ${Math.round(ft / 5280).toLocaleString("en-US")} 英里`;
    return `相机: ${ft.toLocaleString("en-US")} 英尺`;
  }
  if (m >= 1000) return `相机: ${Math.round(m / 1000).toLocaleString("en-US")} 公里`;
  return `相机: ${m.toLocaleString("en-US")} 米`;
}

export function formatElevationByUnit(meters, unitSystem = "metric") {
  if (!Number.isFinite(meters)) return "海拔: --";
  if (Math.abs(meters) <= 1) return "海平面";
  if (meters < -1) {
    const depthM = Math.abs(meters);
    if (unitSystem === "imperial") {
      return `海深 ${Math.round(depthM * M_TO_FT).toLocaleString("en-US")} 英尺`;
    }
    return `海深 ${Math.round(depthM).toLocaleString("en-US")} 米`;
  }
  if (unitSystem === "imperial") {
    return `海拔 ${Math.round(meters * M_TO_FT).toLocaleString("en-US")} 英尺`;
  }
  return `海拔 ${Math.round(meters).toLocaleString("en-US")} 米`;
}

export function formatAreaByUnit(km2, unitSystem = "metric") {
  const area = Math.max(0, Number(km2) || 0);
  if (unitSystem === "imperial") {
    const mi2 = area * KM2_TO_MI2;
    if (mi2 < 0.05) return `${Math.round(area * 1e6 * M_TO_FT * M_TO_FT).toLocaleString("en-US")} 平方英尺`;
    if (mi2 < 100) return `${mi2.toFixed(2)} 平方英里`;
    return `${Math.round(mi2).toLocaleString("en-US")} 平方英里`;
  }
  if (area < 0.1) return `${Math.round(area * 1e6).toLocaleString("en-US")} 平方米`;
  if (area < 100) return `${area.toFixed(2)} 平方公里`;
  return `${Math.round(area).toLocaleString("en-US")} 平方公里`;
}

export function computeScaleBarByUnit(zoom, lat = 0, maxWidthPx = 108, unitSystem = "metric") {
  const z = Number.isFinite(zoom) ? zoom : 2;
  const clampedLat = Math.max(-85, Math.min(85, Number.isFinite(lat) ? lat : 0));
  const cosLat = Math.max(0.08, Math.cos(clampedLat * DEG2RAD));
  const metersPerPx = (78271.51696 * cosLat) / Math.pow(2, z);
  const maxMeters = metersPerPx * maxWidthPx;

  if (unitSystem === "imperial") {
    const maxFeet = maxMeters * M_TO_FT;
    const useMiles = maxFeet >= 5280;
    const maxUnits = useMiles ? maxFeet / 5280 : maxFeet;
    const pow10 = Math.pow(10, Math.floor(Math.log10(Math.max(1, maxUnits))));
    let nice = pow10;
    for (const mul of [5, 2, 1]) {
      if (mul * pow10 <= maxUnits) { nice = mul * pow10; break; }
    }
    const niceMeters = useMiles ? (nice * 5280) / M_TO_FT : nice / M_TO_FT;
    const widthPx = Math.max(28, Math.min(maxWidthPx, Math.round(niceMeters / Math.max(1e-6, metersPerPx))));
    return { meters: niceMeters, widthPx, label: `${Math.round(nice).toLocaleString("en-US")} ${useMiles ? "英里" : "英尺"}` };
  }

  const pow10 = Math.pow(10, Math.floor(Math.log10(Math.max(1, maxMeters))));
  let nice = pow10;
  for (const mul of [5, 2, 1]) {
    if (mul * pow10 <= maxMeters) { nice = mul * pow10; break; }
  }
  const widthPx = Math.max(28, Math.min(maxWidthPx, Math.round(nice / Math.max(1e-6, metersPerPx))));
  const label = nice >= 1000 ? `${Math.round(nice / 1000).toLocaleString("en-US")} 公里` : `${Math.round(nice)} 米`;
  return { meters: nice, widthPx, label };
}

// ==================== 2. 球面多边形面积、周长与 SVG 海拔剖面图 ====================

/** 球面多边形精确面积（平方公里，基于 Chamberlin-Duquette 球面梯形积分公式） */
export function computeSphericalPolygonAreaKm2(points = []) {
  if (!Array.isArray(points) || points.length < 3) return 0;
  let sum = 0;
  const n = points.length;
  for (let i = 0; i < n; i += 1) {
    const p1 = points[i];
    const p2 = points[(i + 1) % n];
    if (!p1 || !p2 || !Number.isFinite(p1.lat) || !Number.isFinite(p1.lng) || !Number.isFinite(p2.lat) || !Number.isFinite(p2.lng)) {
      continue;
    }
    let dLng = (p2.lng - p1.lng) * DEG2RAD;
    if (dLng > Math.PI) dLng -= 2 * Math.PI;
    if (dLng < -Math.PI) dLng += 2 * Math.PI;
    sum += dLng * (2 + Math.sin(p1.lat * DEG2RAD) + Math.sin(p2.lat * DEG2RAD));
  }
  return Math.abs((sum * EARTH_RADIUS_KM * EARTH_RADIUS_KM) / 2);
}

export function computeClosedPerimeterKm(points = [], haversineFn = null) {
  if (!Array.isArray(points) || points.length < 2) return 0;
  const dist = typeof haversineFn === "function"
    ? haversineFn
    : (a1, o1, a2, o2) => {
        const dLat = (a2 - a1) * DEG2RAD, dLng = (o2 - o1) * DEG2RAD;
        const h = Math.sin(dLat / 2) ** 2 + Math.cos(a1 * DEG2RAD) * Math.cos(a2 * DEG2RAD) * Math.sin(dLng / 2) ** 2;
        return EARTH_RADIUS_KM * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(Math.max(0, 1 - h)));
      };
  let total = 0;
  for (let i = 1; i < points.length; i += 1) {
    total += dist(points[i - 1].lat, points[i - 1].lng, points[i].lat, points[i].lng);
  }
  if (points.length >= 3) {
    const last = points[points.length - 1];
    total += dist(last.lat, last.lng, points[0].lat, points[0].lng);
  }
  return total;
}

export function computeElevationStats(samples = []) {
  const vals = (Array.isArray(samples) ? samples : [])
    .map((s) => (typeof s === "number" ? s : Number(s?.elevM)))
    .filter((v) => Number.isFinite(v));
  if (!vals.length) return null;
  const sorted = [...vals].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) * 0.5;
  let gain = 0, loss = 0;
  for (let i = 1; i < vals.length; i += 1) {
    const diff = vals[i] - vals[i - 1];
    if (diff > 0) gain += diff;
    else loss += -diff;
  }
  return {
    min: Math.round(sorted[0]),
    median: Math.round(median),
    max: Math.round(sorted[sorted.length - 1]),
    gain: Math.round(gain),
    loss: Math.round(loss),
    count: vals.length,
  };
}

/** 生成测距路径迷你 SVG 海拔剖面图（含最低 / 中位 / 最高海拔汇总） */
export function buildElevationProfileSvg(samples = [], { unitSystem = "metric", width = 264, height = 54 } = {}) {
  const vals = (Array.isArray(samples) ? samples : [])
    .map((s) => (typeof s === "number" ? s : Number(s?.elevM)))
    .filter((v) => Number.isFinite(v));
  const stats = computeElevationStats(vals);
  if (!stats || vals.length < 2) return null;

  const padX = 4, padY = 6;
  const innerW = Math.max(40, width - padX * 2);
  const innerH = Math.max(20, height - padY * 2);
  const span = Math.max(10, stats.max - stats.min);

  const pts = vals.map((v, idx) => {
    const x = padX + (innerW * idx) / Math.max(1, vals.length - 1);
    const y = padY + innerH - ((v - stats.min) / span) * innerH;
    return [Number(x.toFixed(1)), Number(y.toFixed(1))];
  });
  const linePath = pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x},${y}`).join(" ");
  const areaPath = `${linePath} L${pts[pts.length - 1][0]},${height - padY} L${pts[0][0]},${height - padY} Z`;
  const medY = Number((padY + innerH - ((stats.median - stats.min) / span) * innerH).toFixed(1));
  const fmt = (m) => (unitSystem === "imperial" ? `${Math.round(m * M_TO_FT).toLocaleString("en-US")}ft` : `${Math.round(m).toLocaleString("en-US")}m`);

  return {
    stats,
    summaryText: `最低 ${fmt(stats.min)} · 中位 ${fmt(stats.median)} · 最高 ${fmt(stats.max)}`,
    svg: `<svg class="mc-ge-elev-svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" aria-label="测距海拔剖面图">
      <defs>
        <linearGradient id="mcElevGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#64e3ff" stop-opacity="0.46"/>
          <stop offset="100%" stop-color="#64e3ff" stop-opacity="0.04"/>
        </linearGradient>
      </defs>
      <line x1="${padX}" y1="${medY}" x2="${width - padX}" y2="${medY}" stroke="#ffd479" stroke-opacity="0.42" stroke-dasharray="3 3" stroke-width="1"/>
      <path d="${areaPath}" fill="url(#mcElevGrad)"/>
      <path d="${linePath}" fill="none" stroke="#64e3ff" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
    </svg>`,
  };
}

// ==================== 3. 经纬网格已迁移至 ./map-graticule-ge.js ====================

// ==================== 4. 随心漫游 / 手气不错（100% 中立世界奇观库） ====================

export const WORLD_WONDERS_CATALOG = [
  { id: "matterhorn", name: "马特洪峰 (Matterhorn)", wikiTitle: "马特峰", wikiEnTitle: "Matterhorn", city: "采尔马特", region: "瑞士", kind: "mountain", lat: 45.9763, lng: 7.6586, zoom: 13.4, pitch: 68, bearing: -35, blurb: "阿尔卑斯山最具辨识度的金字塔形冰川雪峰，海拔 4,478 米。" },
  { id: "fuji", name: "富士山 (Mount Fuji)", wikiTitle: "富士山", wikiEnTitle: "Mount Fuji", city: "静冈", region: "日本", kind: "mountain", lat: 35.3606, lng: 138.7274, zoom: 12.6, pitch: 66, bearing: 22, blurb: "日本最高活火山与经典对称圆锥形火山地貌，海拔 3,776 米。" },
  { id: "grand_canyon", name: "科罗拉多大峡谷 (Grand Canyon)", wikiTitle: "大峽谷", wikiEnTitle: "Grand Canyon", city: "亚利桑那", region: "美国", kind: "mountain", lat: 36.1069, lng: -112.1129, zoom: 12.8, pitch: 64, bearing: -42, blurb: "科罗拉多河历经数百万年深切而成的壮丽彩色岩层峡谷。" },
  { id: "santorini", name: "圣托里尼火山口 (Santorini)", wikiTitle: "圣托里尼", wikiEnTitle: "Santorini", city: "伊亚", region: "希腊", kind: "landmark", lat: 36.4618, lng: 25.3753, zoom: 14.5, pitch: 60, bearing: 48, blurb: "爱琴海蔚蓝火山口崖壁上的纯白阶梯聚落。" },
  { id: "machu_picchu", name: "马丘比丘 (Machu Picchu)", wikiTitle: "马丘比丘", wikiEnTitle: "Machu Picchu", city: "库斯科", region: "秘鲁", kind: "landmark", lat: -13.1631, lng: -72.5450, zoom: 14.2, pitch: 66, bearing: -18, blurb: "安第斯山脉云雾脊线上的十五世纪印加帝国石筑圣城。" },
  { id: "great_barrier_reef", name: "大堡礁心形礁 (Great Barrier Reef)", wikiTitle: "大堡礁", wikiEnTitle: "Great Barrier Reef", city: "昆士兰", region: "澳大利亚", kind: "ocean", lat: -19.7782, lng: 149.2474, zoom: 13.8, pitch: 46, bearing: 15, blurb: "太空肉眼可见的地球最大珊瑚礁群落，呈现清透碧蓝浅海。" },
  { id: "zhangjiajie", name: "张家界武陵源石英砂岩峰林", wikiTitle: "武陵源風景名勝區", wikiEnTitle: "Wulingyuan", city: "张家界", region: "中国", kind: "mountain", lat: 29.3256, lng: 110.4342, zoom: 13.6, pitch: 66, bearing: 28, blurb: "三千奇峰拔地而起的石英砂岩地貌奇观，被列入世界自然遗产。" },
  { id: "reykjavik_kirkjufell", name: "冰岛教会山峡湾 (Kirkjufell)", wikiTitle: "基尔丘山", wikiEnTitle: "Kirkjufell", city: "斯奈山半岛", region: "冰岛", kind: "mountain", lat: 64.9417, lng: -23.3069, zoom: 13.5, pitch: 62, bearing: -52, blurb: "北大西洋极光带上的冰川峡湾与尖顶孤峰。" },
  { id: "patagonia", name: "百内国家公园三塔峰 (Torres del Paine)", wikiTitle: "百內國家公園", wikiEnTitle: "Torres del Paine National Park", city: "巴塔哥尼亚", region: "智利", kind: "mountain", lat: -50.9423, lng: -73.4068, zoom: 12.6, pitch: 68, bearing: 35, blurb: "南美洲极南端的花岗岩尖峰、冰湖与原野风暴带。" },
  { id: "moraine_lake", name: "班夫梦莲湖 (Moraine Lake)", wikiTitle: "梦莲湖", wikiEnTitle: "Moraine Lake", city: "艾伯塔", region: "加拿大", kind: "park", lat: 51.3217, lng: -116.1860, zoom: 13.8, pitch: 65, bearing: -25, blurb: "落基山脉十峰谷环抱中的冰川融水绿松石高山湖泊。" },
  { id: "marina_bay", name: "新加坡滨海湾 (Marina Bay)", wikiTitle: "濱海灣 (新加坡)", wikiEnTitle: "Marina Bay, Singapore", city: "新加坡", region: "新加坡", kind: "park", lat: 1.2834, lng: 103.8607, zoom: 15.2, pitch: 60, bearing: -28, blurb: "赤道热带海港与超级树生态花园交织的未来海滨天际线。" },
  { id: "serengeti", name: "塞伦盖蒂大草原 (Serengeti)", wikiTitle: "塞倫蓋蒂", wikiEnTitle: "Serengeti", city: "马拉", region: "坦桑尼亚", kind: "park", lat: -2.3333, lng: 34.8333, zoom: 11.4, pitch: 48, bearing: 10, blurb: "东非高原广袤无垠的稀树草原与生命迁徙走廊。" },
];

export const VOYAGER_WONDERS = WORLD_WONDERS_CATALOG;

export function searchWorldWonders(query = "", options = {}) {
  return searchLocalGlobalPlaces(query, { wonders: WORLD_WONDERS_CATALOG, ...options });
}

export function pickRandomWorldWonder(lastId = "") {
  const pool = WORLD_WONDERS_CATALOG.filter((w) => w.id !== lastId);
  const src = pool.length ? pool : WORLD_WONDERS_CATALOG;
  return src[Math.floor(Math.random() * src.length)];
}

export const DETAIL_PRESET_CONFIGS = {
  clean: { id: "clean", label: "简洁", desc: "隐藏文字与边界，纯净欣赏卫星与地貌", labelsEnabled: false, satBuildingsEnabled: false, graticuleEnabled: false },
  explore: { id: "explore", label: "探索", desc: "平衡显示地名、边界与核心地标（默认）", labelsEnabled: true, satBuildingsEnabled: false, graticuleEnabled: false },
  everything: { id: "everything", label: "全部", desc: "开启全部路网、地名、街道 3D 立体建筑", labelsEnabled: true, satBuildingsEnabled: true, graticuleEnabled: false },
  custom: { id: "custom", label: "自定义", desc: "按需自由组合各个图层开关", labelsEnabled: null, satBuildingsEnabled: null, graticuleEnabled: null },
};

export function resolveModeConflictGuardrails({ nextMode = "satellite", cloudsEnabled = false } = {}) {
  return (nextMode === "vector3d" || nextMode === "classic") && cloudsEnabled
    ? { cloudsEnabled: false, notice: "已切换至矢量/政区底图，为保持街道清晰度已自动暂停实时云层叠加" }
    : { cloudsEnabled, notice: "" };
}

export function parseEarthViewHash(rawHash = null) {
  try {
    const hash = typeof rawHash === "string" ? rawHash : typeof window !== "undefined" ? window.location.hash : "";
    const m = String(hash || "").match(/#earth=([+-]?\d+(?:\.\d+)?),([+-]?\d+(?:\.\d+)?),(\d+(?:\.\d+)?),([+-]?\d+(?:\.\d+)?),(\d+(?:\.\d+)?)/);
    if (!m) return null;
    const lat = Number(m[1]), lng = Number(m[2]), zoom = Number(m[3]), bearing = Number(m[4]), pitch = Number(m[5]);
    if (![lat, lng, zoom, bearing, pitch].every(Number.isFinite) || lat < -85 || lat > 85 || lng < -180 || lng > 180) return null;
    return { lat, lng, zoom: Math.max(1.3, Math.min(19.5, zoom)), bearing, pitch: Math.max(0, Math.min(80, pitch)) };
  } catch (_) { return null; }
}

export function writeEarthViewHash({ lat, lng, zoom, bearing, pitch } = {}) {
  try {
    if (typeof window === "undefined" || window.top !== window.self || ![lat, lng, zoom, bearing, pitch].every(Number.isFinite)) return false;
    const encoded = `#earth=${lat.toFixed(4)},${lng.toFixed(4)},${zoom.toFixed(2)},${bearing.toFixed(1)},${pitch.toFixed(1)}`;
    if (window.location.hash !== encoded && typeof window.history?.replaceState === "function") { window.history.replaceState(null, "", encoded); return true; }
  } catch (_) { /* sandboxed iframe safe */ }
  return false;
}

// ==================== 7. Google Earth 级键盘快捷键与 ? 速查弹窗 ====================

export const EARTH_SHORTCUTS_LIST = [
  { keys: "N", desc: "一键回正北方（保留当前倾斜角）" },
  { keys: "U", desc: "切换为 2D 垂直俯视（Pitch 0°）" },
  { keys: "O", desc: "切换 3D 立体倾斜 / 2D 俯视" },
  { keys: "R", desc: "重置正北方向 + 垂直俯视" },
  { keys: "X", desc: "飞向深空 · 俯瞰完整 3D 蓝星地球" },
  { keys: "Ctrl + G", desc: "开关金色参考纬线与 10° 经纬网格" },
  { keys: "Ctrl + B", desc: "打开 / 收起左下角底图与图层面板" },
  { keys: "Ctrl + Shift + M", desc: "开启 / 关闭地理测距与面积测量" },
  { keys: "Ctrl + Shift + V", desc: "查看当前视野中心附近 360° 开源街景" },
  { keys: "?", desc: "显示 / 关闭此快捷键速查表" },
];

export function openShortcutsModal(worldLayer, { onReplayTour = null } = {}) {
  if (!worldLayer || typeof document === "undefined") return null;
  const existing = document.getElementById("ge-shortcuts-modal");
  if (existing) { existing.remove(); return null; }

  const overlay = document.createElement("div");
  overlay.className = "mc-ge-modal-backdrop";
  overlay.id = "ge-shortcuts-modal";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-label", "3D 地球键盘快捷键速查表");

  const card = document.createElement("div");
  card.className = "mc-ge-shortcuts-card";
  const head = document.createElement("div");
  head.className = "mc-ge-modal-head";
  const title = document.createElement("h3");
  title.textContent = "⌨️ 3D 地球专业快捷键与新手引导";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button"; closeBtn.className = "mc-ge-modal-close"; closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "关闭快捷键面板");
  const close = () => overlay.remove();
  closeBtn.addEventListener("click", close);
  head.append(title, closeBtn);

  const list = document.createElement("div");
  list.className = "mc-ge-shortcuts-grid";
  for (const item of EARTH_SHORTCUTS_LIST) {
    const row = document.createElement("div");
    row.className = "mc-ge-shortcut-row";
    const kbd = document.createElement("kbd");
    kbd.className = "mc-ge-kbd";
    kbd.textContent = item.keys;
    const desc = document.createElement("span");
    desc.textContent = item.desc;
    row.append(kbd, desc);
    list.appendChild(row);
  }
  const foot = document.createElement("div");
  foot.className = "mc-ge-shortcuts-foot";
  const tipSpan = document.createElement("span");
  tipSpan.textContent = "鼠标技巧：左键拖拽平移 · 右键或 Shift+左键拖拽 360° 自由旋转与倾斜 · 双击指南针回正北方";
  foot.appendChild(tipSpan);

  if (typeof onReplayTour === "function") {
    const tourBtn = document.createElement("button");
    tourBtn.type = "button";
    tourBtn.className = "mc-ge-shortcuts-tour-btn";
    tourBtn.id = "btn-shortcuts-replay-tour";
    tourBtn.textContent = "✨ 重新播放 6 步新手引导";
    tourBtn.addEventListener("click", () => {
      close();
      onReplayTour();
    });
    foot.appendChild(tourBtn);
  }

  card.append(head, list, foot);
  overlay.appendChild(card);
  overlay.addEventListener("click", (ev) => { if (ev.target === overlay) close(); });
  worldLayer.appendChild(overlay);
  return overlay;
}

export function isTypingTarget(target) {
  if (!target || typeof target !== "object") return false;
  const tag = String(target.tagName || "").toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return false;
}

export function attachEarthKeyboardShortcuts(worldLayer, handlers = {}) {
  if (typeof window === "undefined") return () => {};
  const onKeyDown = (ev) => {
    if (isTypingTarget(ev.target)) return;
    if (worldLayer && !worldLayer.classList.contains("is-active")) return;
    const key = String(ev.key || "");
    const low = key.toLowerCase();
    const ctrl = ev.ctrlKey || ev.metaKey;

    if (ctrl && ev.shiftKey && low === "m") { ev.preventDefault(); handlers.onToggleMeasure?.(); return; }
    if (ctrl && ev.shiftKey && low === "v") { ev.preventDefault(); handlers.onOpenStreetView?.(); return; }
    if (ctrl && !ev.shiftKey && !ev.altKey && low === "g") { ev.preventDefault(); handlers.onToggleGraticule?.(); return; }
    if (ctrl && !ev.shiftKey && !ev.altKey && low === "b") { ev.preventDefault(); handlers.onToggleBaseMapPopover?.(); return; }
    if (ctrl || ev.altKey) return;

    if (key === "?" || (ev.shiftKey && key === "/")) {
      ev.preventDefault();
      openShortcutsModal(worldLayer, { onReplayTour: handlers.onReplayTour });
      return;
    }
    if (key === "Escape") {
      const m = document.getElementById("ge-shortcuts-modal");
      if (m) { m.remove(); return; }
      handlers.onEscape?.();
      return;
    }
    if (ev.shiftKey) return;
    if (low === "n") { ev.preventDefault(); handlers.onResetNorth?.(); }
    else if (low === "u") { ev.preventDefault(); handlers.onTopDown?.(); }
    else if (low === "o") { ev.preventDefault(); handlers.onToggleTilt?.(); }
    else if (low === "r") { ev.preventDefault(); handlers.onResetView?.(); }
    else if (low === "x") { ev.preventDefault(); handlers.onFlyToSpace?.(); }
  };
  window.addEventListener("keydown", onKeyDown);
  return () => window.removeEventListener("keydown", onKeyDown);
}

// ==================== 8. MapLibre 叠加层挂载助手（云层降水 / 金色经纬网格 / 路径海拔采样） ====================

export function syncWeatherOverlayLayers(map, visible, tpl) {
  if (!map) return;
  const vis = visible ? "visible" : "none";
  const defs = [
    ["nasa-modis-clouds", "nasa_modis_clouds", "mc-weather-clouds", 0.56, "Clouds © NASA MODIS / GIBS"],
    ["nasa-imerg-precip", "nasa_imerg_precip", "mc-weather-precip", 0.68, "Precipitation © NASA IMERG / GIBS"],
  ];
  for (const [srcId, tileKey, layerId, opacity, attribution] of defs) {
    if (visible && !map.getSource(srcId)) {
      try {
        map.addSource(srcId, { type: "raster", tiles: [tpl(tileKey)], tileSize: 256, minzoom: 0, maxzoom: 6, attribution });
      } catch (_) { continue; }
    }
    if (visible && map.getSource(srcId) && !map.getLayer(layerId)) {
      try {
        const before = map.getLayer("world-ref-labels") ? "world-ref-labels" : undefined;
        map.addLayer(
          { id: layerId, type: "raster", source: srcId, minzoom: 0, maxzoom: 12, layout: { visibility: vis }, paint: { "raster-opacity": opacity, "raster-fade-duration": 0 } },
          before,
        );
      } catch (_) {}
    } else if (map.getLayer(layerId)) {
      try { map.setLayoutProperty(layerId, "visibility", vis); } catch (_) {}
    }
  }
}

export function sampleTerrainElevationPath(map, points = [], greatCircleFn = null, maxSamples = 24) {
  if (!map || typeof map.queryTerrainElevation !== "function" || !Array.isArray(points) || points.length < 2) return [];
  const allCoords = [];
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1], b = points[i];
    const seg = typeof greatCircleFn === "function" ? greatCircleFn(a.lat, a.lng, b.lat, b.lng, 12) : [[a.lng, a.lat], [b.lng, b.lat]];
    for (let j = i === 1 ? 0 : 1; j < seg.length; j += 1) allCoords.push(seg[j]);
  }
  if (allCoords.length < 2) return [];
  const stride = Math.max(1, Math.floor(allCoords.length / maxSamples));
  const samples = [];
  for (let i = 0; i < allCoords.length; i += stride) {
    const [lng, lat] = allCoords[i];
    try {
      const elev = map.queryTerrainElevation([lng, lat], { exaggerated: false });
      if (Number.isFinite(elev)) samples.push({ lat, lng, elevM: elev });
    } catch (_) {}
  }
  const last = allCoords[allCoords.length - 1];
  try {
    const elev = map.queryTerrainElevation(last, { exaggerated: false });
    if (Number.isFinite(elev)) samples.push({ lat: last[1], lng: last[0], elevM: elev });
  } catch (_) {}
  return samples;
}

export function ensureBaseVectorOverlayLayers(map, { currentLayerMode = "satellite", satBuildingsEnabled = true, flatMode = false } = {}) {
  if (!map) return;
  const emptyFC = { type: "FeatureCollection", features: [] };
  const addSrc = (id, opts) => { if (!map.getSource(id)) map.addSource(id, opts); };
  addSrc("mc-solar-terminator", { type: "geojson", data: emptyFC });
  addSrc("mc-edges", { type: "geojson", lineMetrics: true, data: emptyFC });
  addSrc("mc-transit-traversed", { type: "geojson", lineMetrics: true, data: emptyFC });
  addSrc("mc-transit-remaining", { type: "geojson", data: emptyFC });
  addSrc("mc-nav-direction-chevrons", { type: "geojson", data: emptyFC });
  addSrc("mc-user-trail", { type: "geojson", data: emptyFC });
  addSrc("mc-distance-arc", { type: "geojson", lineMetrics: true, data: emptyFC });
  addSrc("mc-measure-fill", { type: "geojson", data: emptyFC });
  addSrc("mc-measure-line", { type: "geojson", data: emptyFC });
  addSrc("mc-measure-cursor", { type: "geojson", data: emptyFC });
  addSrc("mc-measure-points", { type: "geojson", data: emptyFC });
  addSrc("mc-fog-zones", { type: "geojson", data: emptyFC });
  addSrc("mc-fog-veil", { type: "geojson", data: emptyFC });
  addSrc("mc-fog-halos", { type: "geojson", data: emptyFC });
  addSrc("mc-buildings-3d", { type: "geojson", data: emptyFC });

  const cs = typeof getComputedStyle === "function" ? getComputedStyle(document.documentElement) : null;
  const flightColor = cs?.getPropertyValue("--mc-map-flight").trim() || "#e0a24a";
  const bldgColor = cs?.getPropertyValue("--mc-surface").trim() || "#f7f2e8";
  const bldgAccent = cs?.getPropertyValue("--mc-accent").trim() || "#9a6f45";

  const isDarkMap = currentLayerMode === "satellite" || currentLayerMode === "sentinel2" || currentLayerMode === "night";
  const edgeCasingColor = isDarkMap ? "rgba(10, 18, 34, 0.88)" : "#fffaf0";
  const edgeCoreColor = isDarkMap ? "#f4c26b" : "#c4802f";
  const edgeFlightColor = isDarkMap ? "#ffda85" : flightColor;

  if (!flatMode) {
    if (!map.getLayer("mc-solar-twilight-outer")) map.addLayer({ id: "mc-solar-twilight-outer", type: "fill", source: "mc-solar-terminator", maxzoom: 7, filter: ["==", ["get", "band"], "twilight_outer"], paint: { "fill-color": "#0b1733", "fill-opacity": ["interpolate", ["linear"], ["zoom"], 1.2, 0.11, 5.0, 0.06, 6.5, 0] } });
    if (!map.getLayer("mc-solar-twilight-fill")) map.addLayer({ id: "mc-solar-twilight-fill", type: "fill", source: "mc-solar-terminator", maxzoom: 7, filter: ["==", ["get", "band"], "twilight"], paint: { "fill-color": "#08122b", "fill-opacity": ["interpolate", ["linear"], ["zoom"], 1.2, 0.16, 5.0, 0.09, 6.5, 0] } });
    if (!map.getLayer("mc-solar-night-fill")) map.addLayer({ id: "mc-solar-night-fill", type: "fill", source: "mc-solar-terminator", maxzoom: 7, filter: ["==", ["get", "band"], "night"], paint: { "fill-color": "#040a1a", "fill-opacity": ["interpolate", ["linear"], ["zoom"], 1.2, 0.32, 5.0, 0.18, 6.5, 0] } });
    if (!map.getLayer("mc-solar-sunset-rim")) map.addLayer({ id: "mc-solar-sunset-rim", type: "line", source: "mc-solar-terminator", maxzoom: 7, filter: ["==", ["get", "band"], "terminator_line"], paint: { "line-color": "#e89a64", "line-width": 3.0, "line-blur": 5, "line-opacity": ["interpolate", ["linear"], ["zoom"], 1.2, 0.22, 5.0, 0.10, 6.5, 0] } });
    if (!map.getLayer("building-3d") && !map.getLayer("mc-buildings-extrusion")) {
      const isSat = isDarkMap;
      map.addLayer({ id: "mc-buildings-extrusion", type: "fill-extrusion", source: "mc-buildings-3d", minzoom: isSat ? 14.5 : 12.0, layout: { visibility: !isSat || satBuildingsEnabled ? "visible" : "none" }, paint: { "fill-extrusion-color": ["case", ["==", ["get", "is_current"], true], bldgAccent, bldgColor], "fill-extrusion-height": ["get", "height"], "fill-extrusion-base": 0, "fill-extrusion-opacity": isSat ? 0.56 : 0.82, "fill-extrusion-vertical-gradient": true } });
    }
  }
  if (!map.getLayer("mc-fog-veil-fill")) {
    map.addLayer({
      id: "mc-fog-veil-fill",
      type: "fill",
      source: "mc-fog-veil",
      paint: {
        "fill-color": isDarkMap ? "#0e1a32" : "#e8e0d2",
        "fill-opacity": isDarkMap ? 0.50 : 0.48,
      },
    });
  }
  if (!map.getLayer("mc-fog-unlocked-halo")) {
    map.addLayer({
      id: "mc-fog-unlocked-halo",
      type: "line",
      source: "mc-fog-halos",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": isDarkMap ? "#ffd884" : "#b87a34",
        "line-width": 4.2,
        "line-blur": 4.5,
        "line-opacity": 0.56,
      },
    });
  }
  if (!map.getLayer("mc-fog-unlocked-ring")) {
    map.addLayer({
      id: "mc-fog-unlocked-ring",
      type: "line",
      source: "mc-fog-halos",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": isDarkMap ? "#fff0c2" : "#d99a45",
        "line-width": 1.7,
        "line-dasharray": [3, 2.2],
        "line-opacity": 0.88,
      },
    });
  }
  if (!map.getLayer("mc-fog-circle")) {
    map.addLayer({ id: "mc-fog-circle", type: "circle", source: "mc-fog-zones", paint: { "circle-radius": 44, "circle-color": isDarkMap ? "#1d2e4d" : "#e9e2d4", "circle-opacity": 0.62, "circle-blur": 0.78 } });
  }
  // 原生贴地矢量伴游路线（贴地透视模式时严格插入 3D 建筑之下，零 Z-fighting、零 DEM 闪烁）+ 轻盈建筑穿墙虚线层（位于 3D 建筑之上）
  const firstBldgLayer = ["building-3d", "mc-buildings-extrusion", "mc-sat-ofm-3d-buildings"].find((lid) => map.getLayer(lid));
  if (!map.getLayer("mc-edges-casing")) {
    map.addLayer(
      {
        id: "mc-edges-casing",
        type: "line",
        source: "mc-edges",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": edgeCasingColor,
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 4.0, 14, 5.2, 17, 6.2],
          "line-opacity": 0.92,
        },
      },
      firstBldgLayer
    );
  }
  if (!map.getLayer("mc-edges-line")) {
    map.addLayer(
      {
        id: "mc-edges-line",
        type: "line",
        source: "mc-edges",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["case", ["==", ["get", "mode"], "flight"], edgeFlightColor, edgeCoreColor],
          "line-width": ["interpolate", ["linear"], ["zoom"], 10, 2.5, 14, 3.2, 17, 4.0],
          "line-opacity": 0.96,
        },
      },
      firstBldgLayer
    );
  }
  if (!map.getLayer("mc-edges-xray-ghost")) {
    map.addLayer({
      id: "mc-edges-xray-ghost",
      type: "line",
      source: "mc-edges",
      layout: { "line-cap": "round", "line-join": "round", visibility: "none" },
      paint: {
        "line-color": isDarkMap ? "#9ec4ec" : "#7b9ec4",
        "line-width": 2.0,
        "line-opacity": 0.42,
        "line-dasharray": [2.2, 2.2],
      },
    });
  }
  if (!map.getLayer("mc-transit-traversed-glow")) {
    map.addLayer({ id: "mc-transit-traversed-glow", type: "line", source: "mc-transit-traversed", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-color": isDarkMap ? "#ffd885" : "#d98b32", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 8.2, 14, 11.4, 17, 14.0], "line-blur": 4.8, "line-opacity": isDarkMap ? 0.48 : 0.34 } });
  }
  if (!map.getLayer("mc-transit-traversed-casing")) {
    map.addLayer({ id: "mc-transit-traversed-casing", type: "line", source: "mc-transit-traversed", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-color": edgeCasingColor, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 5.4, 14, 6.8, 17, 8.2], "line-opacity": 0.94 } });
  }
  const navGrad = isDarkMap ? ["interpolate", ["linear"], ["line-progress"], 0, "#f5c26b", 0.55, "#ffe49e", 1, "#fff6d6"] : ["interpolate", ["linear"], ["line-progress"], 0, "#b86b1f", 0.55, "#d88a2e", 1, "#f0a943"];
  if (!map.getLayer("mc-transit-traversed-line")) {
    map.addLayer({ id: "mc-transit-traversed-line", type: "line", source: "mc-transit-traversed", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-gradient": navGrad, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 3.4, 14, 4.6, 17, 5.8], "line-opacity": 0.98 } });
  }
  if (!map.getLayer("mc-transit-remaining-line")) {
    map.addLayer({ id: "mc-transit-remaining-line", type: "line", source: "mc-transit-remaining", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-color": isDarkMap ? "#9ed9ff" : "#567fa8", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 2.5, 14, 3.4, 17, 4.2], "line-dasharray": [2.2, 1.8], "line-opacity": isDarkMap ? 0.88 : 0.80 } });
  }
  if (!map.getLayer("mc-nav-direction-chevrons")) {
    map.addLayer({ id: "mc-nav-direction-chevrons", type: "line", source: "mc-nav-direction-chevrons", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-color": isDarkMap ? "#fff7df" : "#fffaf0", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 1.8, 14, 2.3, 17, 2.8], "line-opacity": 0.95 } });
  }
  const arcGradient = isDarkMap
    ? ["interpolate", ["linear"], ["line-progress"], 0, "#ffe4a0", 0.48, "#f7a948", 1, "#4be3a4"]
    : ["interpolate", ["linear"], ["line-progress"], 0, "#b8742a", 0.48, "#d17e2c", 1, "#2f8f66"];
  if (!map.getLayer("mc-distance-glow")) {
    map.addLayer({ id: "mc-distance-glow", type: "line", source: "mc-distance-arc", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-gradient": arcGradient, "line-width": isDarkMap ? 9.5 : 8.5, "line-blur": 5, "line-opacity": ["interpolate", ["linear"], ["zoom"], 8.5, 0, 9.0, isDarkMap ? 0.24 : 0.2, 9.6, isDarkMap ? 0.44 : 0.34] } });
  }
  if (!map.getLayer("mc-distance-casing")) {
    map.addLayer({ id: "mc-distance-casing", type: "line", source: "mc-distance-arc", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": edgeCasingColor, "line-width": 5.4, "line-opacity": ["interpolate", ["linear"], ["zoom"], 8.5, 0, 9.0, 0.42, 9.6, 0.78] } });
  }
  if (!map.getLayer("mc-distance-line")) {
    map.addLayer({ id: "mc-distance-line", type: "line", source: "mc-distance-arc", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-gradient": arcGradient, "line-width": 3.1, "line-opacity": ["interpolate", ["linear"], ["zoom"], 8.5, 0, 9.0, 0.38, 9.6, 0.72] } });
  }
  if (!map.getLayer("mc-distance-dash")) {
    map.addLayer({
      id: "mc-distance-dash",
      type: "line",
      source: "mc-distance-arc",
      layout: { "line-cap": "round", "line-join": "round" },
      paint: {
        "line-color": isDarkMap ? "#ffe6a3" : "#d17e2c",
        "line-width": 2.6,
        "line-dasharray": [2.4, 1.8],
        "line-opacity": ["interpolate", ["linear"], ["zoom"], 8.5, 0, 9.0, 0.56, 9.6, 0.96],
      },
    });
  }
  if (!map.getLayer("mc-user-trail-line")) {
    map.addLayer({
      id: "mc-user-trail-line",
      type: "line",
      source: "mc-user-trail",
      layout: { "line-cap": "round", "line-join": "round", visibility: "none" },
      paint: {
        "line-color": isDarkMap ? "#6ad4f2" : "#3a89a8",
        "line-width": ["interpolate", ["linear"], ["zoom"], 6, 2.2, 13, 3.0, 17, 3.8],
        "line-opacity": isDarkMap ? 0.78 : 0.72,
        "line-dasharray": [2.4, 1.4],
      },
    });
  }
  if (!map.getLayer("mc-measure-area")) {
    map.addLayer({ id: "mc-measure-area", type: "fill", source: "mc-measure-fill", layout: { visibility: "none" }, paint: { "fill-color": "#64e3ff", "fill-opacity": 0.16 } });
  }
  if (!map.getLayer("mc-measure-stroke")) {
    map.addLayer({ id: "mc-measure-stroke", type: "line", source: "mc-measure-line", layout: { "line-cap": "round", "line-join": "round", visibility: "none" }, paint: { "line-color": "#64e3ff", "line-width": 3, "line-dasharray": [2, 1.5], "line-opacity": 0.95 } });
  }
  if (!map.getLayer("mc-measure-cursor-stroke")) {
    map.addLayer({ id: "mc-measure-cursor-stroke", type: "line", source: "mc-measure-cursor", layout: { visibility: "none" }, paint: { "line-color": "#ffd479", "line-width": 2.2, "line-dasharray": [1.5, 1.5], "line-opacity": 0.85 } });
  }
  if (!map.getLayer("mc-measure-dots")) {
    map.addLayer({ id: "mc-measure-dots", type: "circle", source: "mc-measure-points", layout: { visibility: "none" }, paint: { "circle-radius": 5.5, "circle-color": "#ffffff", "circle-stroke-width": 2.5, "circle-stroke-color": "#28a8ff" } });
  }
  elevateCompanionOverlayLayers(map);
}

export const BUILDING_3D_LAYER_IDS = [
  "building-3d",
  "mc-buildings-extrusion",
  "mc-sat-ofm-3d-buildings",
];

export const TOP_COMPANION_OVERLAY_LAYER_IDS = [
  "mc-fog-veil-fill",
  "mc-fog-unlocked-halo",
  "mc-fog-unlocked-ring",
  "mc-fog-circle",
  "mc-fog-of-war-gl",
  "mc-edges-casing",
  "mc-edges-line",
  "mc-edges-xray-ghost",
  "mc-transit-remaining-line",
  "mc-transit-traversed-glow",
  "mc-transit-traversed-casing",
  "mc-transit-traversed-line",
  "mc-nav-direction-chevrons",
  "mc-user-trail-line",
  "mc-distance-glow",
  "mc-distance-casing",
  "mc-distance-line",
  "mc-distance-dash",
  "mc-measure-area",
  "mc-measure-stroke",
  "mc-measure-cursor-stroke",
  "mc-measure-dots",
  "mc-3d-parabolic-arcs",
  "mc-3d-transit-vehicles",
];

function circleRingCoords(lat, lng, radiusKm, steps = 28, ccw = false) {
  const dLat = radiusKm / 111.32;
  const dLng = radiusKm / Math.max(18, 111.32 * Math.cos(lat * DEG2RAD));
  const ring = [];
  for (let i = 0; i <= steps; i += 1) {
    const a = ((ccw ? -1 : 1) * i * 2 * Math.PI) / steps;
    ring.push([
      Number((lng + Math.cos(a) * dLng).toFixed(5)),
      Number(Math.max(-84.5, Math.min(84.5, lat + Math.sin(a) * dLat)).toFixed(5)),
    ]);
  }
  ring[ring.length - 1] = ring[0];
  return ring;
}

export function computeFogExplorationStats(state) {
  const places = (state?.places || []).filter((p) => p && Number.isFinite(Number(p.lat)) && Number.isFinite(Number(p.lng)));
  const currentId = state?.scene_snapshot?.place_id || "";
  let litCount = 0;
  for (const p of places) {
    const isLit = p.place_id === currentId || !isPlaceUndiscovered(p, state?.world, true);
    if (isLit) litCount += 1;
  }
  return {
    litCount,
    totalCount: places.length,
    fogActive: Boolean(state?.showFog),
  };
}

/**
 * 构建真实可见的探索迷雾层（云雾覆盖未探索区域 + 合并防自交圆孔露出已点亮地标 + 暖金点亮光环）。
 */
export function buildFogOfWarGeoJson(state) {
  const veilFeatures = [];
  const haloFeatures = [];
  if (!state?.showFog) return { veilFeatures, haloFeatures };

  const places = (state?.places || []).filter((p) => p && Number.isFinite(Number(p.lat)) && Number.isFinite(Number(p.lng)));
  if (!places.length) return { veilFeatures, haloFeatures };

  const currentId = state?.scene_snapshot?.place_id || "";
  const litCircles = [];
  let minLat = 90, maxLat = -90, minLng = 180, maxLng = -180;

  for (const p of places) {
    const la = Number(p.lat), ln = Number(p.lng);
    if (la < minLat) minLat = la;
    if (la > maxLat) maxLat = la;
    if (ln < minLng) minLng = ln;
    if (ln > maxLng) maxLng = ln;
    const isLit = p.place_id === currentId || !isPlaceUndiscovered(p, state?.world, true);
    if (isLit) {
      litCircles.push({ lat: la, lng: ln, radiusKm: p.place_id === currentId ? 0.95 : 0.72 });
    }
  }

  // 合并相交的已点亮圆环，确保所有孔洞严格不相交（零三角剖分伪影）
  const distKm = (a, b) => {
    const dLat = (b.lat - a.lat) * DEG2RAD;
    const dLng = (b.lng - a.lng) * DEG2RAD;
    const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * DEG2RAD) * Math.cos(b.lat * DEG2RAD) * Math.sin(dLng / 2) ** 2;
    return EARTH_RADIUS_KM * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(Math.max(0, 1 - h)));
  };
  let merged = litCircles.map((c) => ({ ...c }));
  let changed = true;
  let guard = 0;
  while (changed && guard < 40) {
    changed = false;
    guard += 1;
    outer: for (let i = 0; i < merged.length; i += 1) {
      for (let j = i + 1; j < merged.length; j += 1) {
        const d = distKm(merged[i], merged[j]);
        if (d < merged[i].radiusKm + merged[j].radiusKm + 0.14) {
          const rNew = Math.min(18, Math.max(merged[i].radiusKm, merged[j].radiusKm, (d + merged[i].radiusKm + merged[j].radiusKm) * 0.52));
          merged[i] = {
            lat: (merged[i].lat + merged[j].lat) * 0.5,
            lng: (merged[i].lng + merged[j].lng) * 0.5,
            radiusKm: rNew,
          };
          merged.splice(j, 1);
          changed = true;
          break outer;
        }
      }
    }
  }

  const padLat = Math.max(1.2, (maxLat - minLat) * 0.45);
  const padLng = Math.max(1.6, (maxLng - minLng) * 0.45);
  const w = Math.max(-179.2, minLng - padLng);
  const e = Math.min(179.2, maxLng + padLng);
  const s = Math.max(-83.5, minLat - padLat);
  const n = Math.min(83.5, maxLat + padLat);
  const outerRing = [[w, s], [e, s], [e, n], [w, n], [w, s]];

  const holes = [];
  for (const c of merged) {
    const hole = circleRingCoords(c.lat, c.lng, c.radiusKm, 28, true);
    holes.push(hole);
    haloFeatures.push({
      type: "Feature",
      properties: { kind: "unlocked_halo" },
      geometry: { type: "LineString", coordinates: hole },
    });
  }

  veilFeatures.push({
    type: "Feature",
    properties: { kind: "fog_veil" },
    geometry: { type: "Polygon", coordinates: [outerRing, ...holes] },
  });

  return { veilFeatures, haloFeatures };
}

export function elevateCompanionOverlayLayers(map, { routeLineMode = "arc_3d" } = {}) {
  if (!map || typeof map.moveLayer !== "function") return;
  const drapeBelowBuildings = routeLineMode === "ground_xray";
  const firstBldg = drapeBelowBuildings ? BUILDING_3D_LAYER_IDS.find((id) => map.getLayer?.(id)) : null;
  for (const lid of TOP_COMPANION_OVERLAY_LAYER_IDS) {
    if (!map.getLayer?.(lid)) continue;
    try {
      if (firstBldg && (lid === "mc-edges-casing" || lid === "mc-edges-line")) {
        map.moveLayer(lid, firstBldg);
      } else {
        map.moveLayer(lid);
      }
    } catch (_) {}
  }
}

export function buildStateOverlayGeoJson(state, greatCircleFn, { hoveredRouteKey = null } = {}) {
  const places = state?.places || [];
  const placeMap = new Map(places.map((p) => [p.place_id, p]));
  const snap = state?.scene_snapshot;
  const currentId = snap?.place_id;
  const travelling = isCompanionTravelling(snap);
  const selectedPlaceId = state?.selectedPlaceId || null;
  const edgeFeatures = [];
  if (state?.showTrails !== false) {
    for (const edge of state?.edges || []) {
      const vis = isEdgeOnDemandVisible(edge, { hoveredRouteKey, selectedPlaceId, snap, travelling });
      if (!vis.visible) continue;
      const a = placeMap.get(edge.from_place_id), b = placeMap.get(edge.to_place_id);
      if (!a || !b || !Number.isFinite(a.lat) || !Number.isFinite(b.lat)) continue;
      const realCoords = normalizeWaypointsLngLat(edge.waypoints);
      const hasRealWaypoints = realCoords.length >= 3;
      const coords = realCoords.length >= 2 ? realCoords : greatCircleFn(a.lat, a.lng, b.lat, b.lng, 36);
      edgeFeatures.push({
        type: "Feature",
        properties: { mode: edge.mode || "walk", label: edge.label || "", edge_id: edge.edge_id || "", has_real_waypoints: hasRealWaypoints, highlighted: vis.highlighted },
        geometry: { type: "LineString", coordinates: coords },
      });
    }
  }
  const dArc = state?.scope === "group" ? null : snap?.distance_arc;
  const distFeatures = [];
  if (state?.showTrails !== false && dArc && isDistanceArcVisible({ hoveredRouteKey, snap, travelling }) && Number.isFinite(dArc.user_lat) && Number.isFinite(dArc.target_lat)) {
    distFeatures.push({
      type: "Feature",
      properties: { label: dArc.compact_label || dArc.label || "" },
      geometry: { type: "LineString", coordinates: buildTetherGreatCircleCoords(dArc.user_lat, dArc.user_lng, dArc.target_lat, dArc.target_lng, greatCircleFn) },
    });
  }
  const transitTraversedFeatures = [];
  const transitRemainingFeatures = [];
  const tr = state?.showTrails !== false ? snap?.transit : null;
  if (tr && isGroundTransitMode(tr.mode)) {
    let trCoords = normalizeWaypointsLngLat(tr.waypoints);
    if (trCoords.length < 2) {
      const matchEdge = (state?.edges || []).find(
        (e) => (tr.edge_id && e.edge_id === tr.edge_id) || (e.from_place_id === tr.from_place_id && e.to_place_id === tr.to_place_id)
      );
      trCoords = normalizeWaypointsLngLat(matchEdge?.waypoints);
    }
    if (trCoords.length >= 2) {
      const split = splitPolylineByProgress(trCoords, Number(tr.progress) || 0);
      if (split.traversed.length >= 2) {
        transitTraversedFeatures.push({ type: "Feature", properties: { mode: tr.mode || "walk", kind: "traversed" }, geometry: { type: "LineString", coordinates: split.traversed } });
      }
      if (split.remaining.length >= 2) {
        transitRemainingFeatures.push({ type: "Feature", properties: { mode: tr.mode || "walk", kind: "remaining" }, geometry: { type: "LineString", coordinates: split.remaining } });
      }
    }
  }
  const fogFeatures = [], bldgFeatures = [];
  const heightsByKind = { concert_hall: 34, hotel: 46, landmark: 38, airport: 26, home: 22, cafe: 15, bookstore: 16, station: 18, park: 8 };
  for (const p of places) {
    if (!Number.isFinite(p.lat) || !Number.isFinite(p.lng)) continue;
    if (isPlaceUndiscovered(p, state?.world, state?.showFog !== false)) fogFeatures.push({ type: "Feature", properties: { place_id: p.place_id }, geometry: { type: "Point", coordinates: [p.lng, p.lat] } });
    if (p.fog_state !== "hidden") {
      const dLat = p.kind === "concert_hall" || p.kind === "airport" ? 0.00045 : 0.00028;
      const dLng = dLat / Math.max(0.3, Math.cos(p.lat * DEG2RAD));
      bldgFeatures.push({
        type: "Feature", properties: { place_id: p.place_id, name: p.name, height: heightsByKind[p.kind] || 20, is_current: p.place_id === currentId },
        geometry: { type: "Polygon", coordinates: [[[p.lng - dLng, p.lat - dLat], [p.lng + dLng, p.lat - dLat], [p.lng + dLng, p.lat + dLat], [p.lng - dLng, p.lat + dLat], [p.lng - dLng, p.lat - dLat]]] },
      });
    }
  }
  return { placeMap, edgeFeatures, distFeatures, fogFeatures, bldgFeatures, transitTraversedFeatures, transitRemainingFeatures };
}

export function syncMeasureVectorSources(map, points, active, greatCircleFn) {
  if (!map) return;
  const lineFeatures = [], polyFeatures = [];
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1], b = points[i];
    lineFeatures.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: greatCircleFn(a.lat, a.lng, b.lat, b.lng, 48) } });
  }
  if (points.length >= 3) {
    const ring = points.map((p) => [p.lng, p.lat]);
    ring.push(ring[0]);
    polyFeatures.push({ type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [ring] } });
    const first = points[0], last = points[points.length - 1];
    lineFeatures.push({ type: "Feature", properties: { closing: true }, geometry: { type: "LineString", coordinates: greatCircleFn(last.lat, last.lng, first.lat, first.lng, 32) } });
  }
  const ptFeatures = points.map((p, idx) => ({ type: "Feature", properties: { idx }, geometry: { type: "Point", coordinates: [p.lng, p.lat] } }));
  map.getSource("mc-measure-fill")?.setData({ type: "FeatureCollection", features: polyFeatures });
  map.getSource("mc-measure-line")?.setData({ type: "FeatureCollection", features: lineFeatures });
  map.getSource("mc-measure-points")?.setData({ type: "FeatureCollection", features: ptFeatures });
  if (!active || !points.length) map.getSource("mc-measure-cursor")?.setData({ type: "FeatureCollection", features: [] });
  const mVis = active || points.length > 0 ? "visible" : "none";
  for (const lid of ["mc-measure-area", "mc-measure-stroke", "mc-measure-cursor-stroke", "mc-measure-dots"]) {
    if (map.getLayer?.(lid)) { try { map.setLayoutProperty(lid, "visibility", mVis); } catch (_) {} }
  }
}

export function mountPlaceCityAndPhotoMarkers(map, state, placeMap, { onEnterIndoor, onSelectPlace, onFlyTo, onOpenPhoto } = {}) {
  const landmarkEntries = [], cityEntries = [], photoMarkers = [];
  if (!map || typeof window === "undefined" || !window.maplibregl) return { landmarkEntries, cityEntries, photoMarkers };
  const places = state?.places || [];
  const snap = state?.scene_snapshot;
  const currentId = snap?.place_id;
  const cityBuckets = new Map();

  for (const place of places) {
    if (!Number.isFinite(place.lat) || !Number.isFinite(place.lng)) continue;
    const cityKey = String(place.city || place.region_name || place.name).trim();
    if (!cityBuckets.has(cityKey)) cityBuckets.set(cityKey, { city: cityKey, latSum: 0, lngSum: 0, count: 0, hasRole: false });
    const b = cityBuckets.get(cityKey);
    b.latSum += place.lat; b.lngSum += place.lng; b.count += 1;
    if (place.place_id === currentId) b.hasRole = true;
    if (place.place_id === currentId && !snap?.transit) continue;

    const el = document.createElement("div"); el.className = "mc-ml-marker";
    const pin = document.createElement("button"); pin.type = "button";
    const isFog = isPlaceUndiscovered(place, state?.world, state?.showFog !== false), isHome = Boolean(place.indoor_space_id);
    pin.className = `mc-ml-pin${isFog ? " is-fog" : ""}${isHome ? " is-home" : ""}`;
    const shortName = place.name.replace(/\s*\([^)]*\)/g, "");
    pin.textContent = isHome ? `居所 · ${shortName}` : isFog ? `未访 · ${shortName}` : shortName;
    pin.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (isHome && state?.selectedPlaceId === place.place_id) onEnterIndoor?.(place);
      else onSelectPlace?.(place);
    });
    el.appendChild(pin);
    landmarkEntries.push({ marker: new window.maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([place.lng, place.lat]).addTo(map), el, place });
  }

  for (const b of cityBuckets.values()) {
    if (b.hasRole) continue;
    const avgLat = b.latSum / b.count, avgLng = b.lngSum / b.count;
    const el = document.createElement("div"); el.className = "mc-ml-city-marker";
    const btn = document.createElement("button"); btn.type = "button"; btn.className = "mc-ml-city-pill"; btn.textContent = b.city;
    btn.dataset.baseCity = b.city;
    btn.title = `抛物线飞往 ${b.city}（${b.count} 处地标）`;
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const targetZoom = Number(btn.dataset.clusterCount) > 0 ? 7.6 : 14.2;
      onFlyTo?.(avgLat, avgLng, targetZoom);
    });
    el.appendChild(btn);
    cityEntries.push({
      marker: new window.maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([avgLng, avgLat]).addTo(map),
      el,
      pillEl: btn,
      city: b.city,
      count: b.count,
      lat: avgLat,
      lng: avgLng,
    });
  }

  if (state?.showPhotos !== false) {
    const seenIds = new Set();
    const allPins = [];
    for (const pin of state?.photo_pins || []) {
      if (!pin) continue;
      const id = String(pin.pin_id || pin.photo_id || "");
      if (id && seenIds.has(id)) continue;
      if (id) seenIds.add(id);
      if (pin.data_url || pin.thumb_ref || pin.image_url) allPins.push(pin);
    }
    for (const up of state?.unified_photos || []) {
      if (!up) continue;
      const id = String(up.photo_id || up.pin_id || "");
      if (id && seenIds.has(id)) continue;
      if (id) seenIds.add(id);
      if (up.data_url || up.image_url) allPins.push(up);
    }
    for (const pin of allPins) {
      const place = pin.place_id ? placeMap.get(pin.place_id) : null;
      const pLat = Number.isFinite(Number(pin.lat)) ? Number(pin.lat) : Number(place?.lat);
      const pLng = Number.isFinite(Number(pin.lng)) ? Number(pin.lng) : Number(place?.lng);
      if (!Number.isFinite(pLat) || !Number.isFinite(pLng)) continue;
      const src = resolvePhotoSrc(pin, apiClient);
      if (!src) continue;
      const wrap = document.createElement("button"); wrap.type = "button"; wrap.className = "mc-ml-photo-pin"; wrap.title = pin.caption || "查看地点照片";
      const img = document.createElement("img"); img.className = "mc-ml-photo-img"; img.alt = pin.caption || "地点照片"; img.src = src;
      attachPhotoPinErrorFallback(img, wrap, pin, { apiClient });
      wrap.appendChild(img);
      wrap.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenPhoto?.(pin); });
      photoMarkers.push(new window.maplibregl.Marker({ element: wrap, offset: [28, -14] }).setLngLat([pLng, pLat]).addTo(map));
    }
  }
  return { landmarkEntries, cityEntries, photoMarkers };
}

export function attachFallbackLabelsLayer(map, { layerMode = "satellite", labelsEnabled = true, tpl } = {}) {
  if (!map) return;
  for (const lid of ["world-ref-transport", "world-ref-labels"]) {
    if (map.getLayer(lid)) { try { map.setLayoutProperty(lid, "visibility", "none"); } catch (_) {} }
  }
  const srcName = layerMode === "night" ? "esri_dark_gray_ref" : "esri_ref_labels";
  if (!map.getSource("world-fallback-labels-src")) {
    try { map.addSource("world-fallback-labels-src", { type: "raster", tiles: [tpl(srcName)], tileSize: 256, minzoom: 0, maxzoom: layerMode === "night" ? 16 : 18 }); }
    catch (_) { return; }
  }
  if (!map.getLayer("world-fallback-labels-fb")) {
    try {
      map.addLayer({ id: "world-fallback-labels-fb", type: "raster", source: "world-fallback-labels-src", minzoom: 4, maxzoom: 22, layout: { visibility: labelsEnabled ? "visible" : "none" }, paint: { "raster-opacity": 0.88, "raster-fade-duration": 80 } });
    } catch (_) {}
  }
  elevateCompanionOverlayLayers(map);
}

export async function saveSearchedLandmarkAction(apiClient, state, item, onToast) {
  try {
    await apiClient.upsertPlace({
      world_id: state?.world?.world_id,
      place: {
        name: item.name || "探索地标", city: item.city || "", region_name: item.region || "",
        kind: ["mountain", "ocean", "coordinate"].includes(item.kind) ? "landmark" : item.kind || "landmark",
        lat: Number(item.lat), lng: Number(item.lng), timezone: item.timezone || "UTC",
        summary: `${item.region || ""} ${item.city || ""} 探索收藏地标`.trim(),
      },
    });
    onToast?.(`已将「${item.name}」收藏为当前世界地标`);
  } catch (err) {
    onToast?.(err?.message || "收藏地标失败", "warn");
  }
}

export async function inviteToSearchedPlaceAction(apiClient, state, item, onToast) {
  try {
    let targetPlaceId = item.place_id || "";
    if (!targetPlaceId) {
      const saved = await apiClient.upsertPlace({
        world_id: state?.world?.world_id,
        place: {
          name: item.name || "探索目的地", city: item.city || "", region_name: item.region || "",
          kind: "landmark", lat: Number(item.lat), lng: Number(item.lng), timezone: item.timezone || "UTC",
          summary: `通过全球搜索前往「${item.name || "目的地"}」`,
        },
      });
      targetPlaceId = saved?.place?.place_id || "";
    }
    if (targetPlaceId) {
      await apiClient.startTravel({ role_id: state?.world?.role_id, world_id: state?.world?.world_id, to_place_id: targetPlaceId, mode: "flight" });
      onToast?.(`已邀伙伴启程飞往「${item.name}」`);
    } else {
      onToast?.(`已飞往「${item.name}」`);
    }
  } catch (err) {
    onToast?.(err?.message || "发起行程失败，已飞往该坐标", "warn");
  }
}

export function computeCompassPopoverPosition({
  anchorRect,
  fabRect = null,
  viewportWidth = 1280,
  viewportHeight = 800,
  popWidth = 248,
  popHeight = 148,
  gap = 10,
} = {}) {
  const vw = Math.max(320, Number(viewportWidth) || 1280);
  const vh = Math.max(320, Number(viewportHeight) || 800);
  const pw = Math.min(Number(popWidth) || 248, vw - 24);
  const ph = Number(popHeight) || 148;
  const a = anchorRect || { left: vw - 140, right: vw - 98, top: vh - 96, bottom: vh - 54 };

  let top = a.top - ph - gap;
  if (top < 12) top = Math.min(vh - ph - 12, a.bottom + gap);
  let left = a.right - pw;

  if (fabRect && fabRect.width > 0 && fabRect.height > 0) {
    const vOverlap = top < fabRect.bottom + 8 && top + ph > fabRect.top - 8;
    const hOverlap = left + pw > fabRect.left - 12 && left < fabRect.right + 12;
    if (vOverlap && hOverlap) {
      left = fabRect.left - pw - 12;
    }
  }
  return {
    left: Math.round(Math.max(12, Math.min(vw - pw - 12, left))),
    top: Math.round(Math.max(12, Math.min(vh - ph - 12, top))),
  };
}
