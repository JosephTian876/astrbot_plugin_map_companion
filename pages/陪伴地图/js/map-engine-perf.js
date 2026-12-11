/**
 * 陪伴地图 · 3D 地球引擎性能优化内核（零画质妥协 · 缩放丝滑化）
 * ----------------------------------------------------------------------------
 * 1. `configureMapLibreWorkerPool`：MapLibre v5 在非 Safari 浏览器默认仅 1 个 WebWorker，
 *    桌面端按核数开到 2~6 个并 `prewarm()`，矢量 / DEM / 符号解析不再单线程排队。
 * 2. `resolveTerrainMeshWanted` + `applyTerrainIfChanged`：3D 地形网格迟滞回差（>=6.2 开 / <=4.6 关），
 *    只在相机静止后切换且同态不重复 `setTerrain()`，杜绝缩放半空重建 Terrain/FBO 的长帧冻结。
 * 3. `createMapInteractionController`：`#map-layer-world.is-interacting` 交互态、160ms 静止结算、
 *    250ms 视野哈希防抖，以及缩放/拖拽期无感动态 DPR（静止后恢复原生高清；不打断手势、不补发 move 事件）。
 * 4. `installSpringWheelZoom`：消除 Windows 鼠标滚轮首格 40ms 类型探测延迟，速度自适应步长 +
 *    临界阻尼弹簧缓动；仍走 MapLibre 原生手势管线，地球投影下光标锚点缩放保持精确。
 * 5. `setSourceDataIfChanged`：GeoJSON 内容指纹脏检，数据不变时零 `setData()` Worker 往返。
 */

import { probeWebGLSupportCached } from "./webgl-probe.js";
import { resolveDragPanInertia } from "./map-mobile-gestures.js";

export const TERRAIN_MESH_ENABLE_ZOOM = 6.2;
export const TERRAIN_MESH_DISABLE_ZOOM = 4.6;
export const TERRAIN_CITY_RELIEF_CHECK_ZOOM = 13.5;
export const TERRAIN_RELIEF_DISABLE_M = 35;
export const TERRAIN_RELIEF_ENABLE_M = 50;
export const TERRAIN_PROBE_ZOOM = 10;
export const INTERACTION_SETTLE_MS = 160;
export const VIEW_HASH_DEBOUNCE_MS = 250;
export const INTERACTION_PIXEL_RATIO = 1.0;
export const BUILDING_RETRY_SOURCE_IDS = new Set(["openmaptiles", "mc-sat-ofm-buildings", "companion-basemap"]);
export const DESKTOP_TILE_CACHE_ZOOM_LEVELS = 10;
export const WHEEL_NOTCH_ZOOM_SLOW = 0.34;
export const WHEEL_NOTCH_ZOOM_FAST = 0.72;
export const WHEEL_SPRING_STIFFNESS = 6.5;
/** MapLibre ScrollZoomHandler 的鼠标滚轮魔数：deltaY 能被其整除时立即判定为 wheel（无 40ms 等待）。 */
export const MAPLIBRE_WHEEL_QUANTUM = 4.000244140625;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const nowMs = () => (typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now());

// ==================== 1. 多核 WebWorker 池 ====================

export function resolveWorkerCount({ hardwareConcurrency = 4, isMobile = false, lowMemory = false, modernMobile = false } = {}) {
  const cores = Math.max(1, Math.floor(Number(hardwareConcurrency) || 4));
  if (isMobile) return lowMemory ? 1 : (modernMobile || cores > 4 ? 2 : 1);
  return clamp(Math.floor(cores / 2), 2, 6);
}

const _configuredLibs = new WeakSet();
export function configureMapLibreWorkerPool(lib, { budget = null, nav = typeof navigator !== "undefined" ? navigator : null } = {}) {
  if (!lib || typeof lib.setWorkerCount !== "function") return 0;
  const count = resolveWorkerCount({
    hardwareConcurrency: nav?.hardwareConcurrency,
    isMobile: Boolean(budget?.isMobile),
    lowMemory: Boolean(budget?.lowMemory),
    modernMobile: Boolean(budget?.modernMobile),
  });
  if (_configuredLibs.has(lib)) return count;
  _configuredLibs.add(lib);
  // 必须在首个 Map / prewarm 创建 Worker 池之前设置；之后重建实例沿用同一预热池。
  try { lib.setWorkerCount(count); } catch (_) {}
  try { lib.prewarm?.(); } catch (_) {}
  return count;
}

// ==================== 2. 地形迟滞回差、视口高程起伏感知 & 幂等 setTerrain ====================

/**
 * 智能 3D 地形网格开关决策（兼顾宏观山脉立体感与平原城区 100% 无损 RTT 旁路）：
 * - 宏观缩放迟滞：`>= 6.2` 开、`<= 4.6` 关；
 * - 城市街景缩放 (`z >= 13.5`) 若已知视口 5 点高程极差 `localReliefM`（且未强制开启地形）：
 *   * `localReliefM < 35m`（平原城区）→ 返回 `false` 旁路 MapLibre RTT 离屏重绘（0 视觉损失，消除 100ms 尖刺）；
 *   * `localReliefM >= 50m`（山地/丘陵/峡谷）→ 返回 `true` 完整保留 3D 山体与建筑贴地；
 *   * `[35m, 50m)` 迟滞死区维持 `wasActive`，杜绝边界闪烁重建 FBO。
 */
export function resolveTerrainMeshWanted(
  zoom,
  wasActive = false,
  {
    enableAt = TERRAIN_MESH_ENABLE_ZOOM,
    disableAt = TERRAIN_MESH_DISABLE_ZOOM,
    localReliefM = null,
    reliefDisableM = TERRAIN_RELIEF_DISABLE_M,
    reliefEnableM = TERRAIN_RELIEF_ENABLE_M,
    cityReliefCheckZoom = TERRAIN_CITY_RELIEF_CHECK_ZOOM,
    forceTerrainMesh = false,
  } = {}
) {
  const z = Number(zoom);
  if (!Number.isFinite(z)) return Boolean(wasActive);
  const zoomWanted = wasActive ? z > disableAt : z >= enableAt;
  if (!zoomWanted) return false;
  if (forceTerrainMesh || z < cityReliefCheckZoom) return true;
  if (localReliefM === null || localReliefM === undefined) return true;
  const relief = Number(localReliefM);
  if (!Number.isFinite(relief)) return true;
  if (relief < reliefDisableM) return false;
  if (relief >= reliefEnableM) return true;
  return Boolean(wasActive);
}

export function decodeTerrariumRgbMeters(r, g, b) {
  return r * 256 + g + b / 256 - 32768;
}

export function buildViewportReliefSamplePoints(map) {
  const c = map?.getCenter?.();
  if (!c || !Number.isFinite(Number(c.lat)) || !Number.isFinite(Number(c.lng))) return [];
  const lat = clamp(Number(c.lat), -85, 85);
  const lng = Number(c.lng);
  let dLat = 0.015;
  let dLng = 0.015;
  try {
    const b = map.getBounds?.();
    if (b && typeof b.getNorth === "function" && typeof b.getSouth === "function") {
      const spanLat = Math.abs(Number(b.getNorth()) - Number(b.getSouth()));
      const spanLng = Math.abs(Number(b.getEast()) - Number(b.getWest()));
      if (Number.isFinite(spanLat) && spanLat > 0) dLat = clamp(spanLat * 0.32, 0.004, 0.045);
      if (Number.isFinite(spanLng) && spanLng > 0) dLng = clamp(spanLng * 0.32, 0.004, 0.045);
    }
  } catch (_) {}
  const wrapLng = (x) => ((((x + 180) % 360) + 360) % 360) - 180;
  return [
    [wrapLng(lng), lat],
    [wrapLng(lng - dLng), clamp(lat - dLat, -85, 85)],
    [wrapLng(lng + dLng), clamp(lat - dLat, -85, 85)],
    [wrapLng(lng - dLng), clamp(lat + dLat, -85, 85)],
    [wrapLng(lng + dLng), clamp(lat + dLat, -85, 85)],
  ];
}

function lngLatToTilePixel(lng, lat, z, tileSize = 256) {
  const n = Math.pow(2, z);
  const clampedLat = clamp(lat, -85.05112878, 85.05112878);
  const rad = (clampedLat * Math.PI) / 180;
  const fx = (((lng + 180) / 360) * n) % n;
  const normFx = fx < 0 ? fx + n : fx;
  const fy = ((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * n;
  const tx = Math.floor(normFx);
  const ty = clamp(Math.floor(fy), 0, n - 1);
  const px = clamp(Math.floor((normFx - tx) * tileSize), 0, tileSize - 1);
  const py = clamp(Math.floor((fy - ty) * tileSize), 0, tileSize - 1);
  return { z, x: tx, y: ty, px, py };
}

export function sampleCachedDemElevationMeters(map, lng, lat, sourceId = "world-terrain-dem") {
  const tm = map?.style?.tileManagers?.[sourceId] || map?.style?.sourceCaches?.[sourceId];
  if (!tm) return null;
  const candidates = [];
  const inView = tm._inViewTiles;
  if (inView && typeof inView.getAllIds === "function") {
    for (const id of inView.getAllIds()) {
      const tile = inView.getTileById?.(id);
      if (tile?.dem && typeof tile.dem.get === "function" && tile.tileID?.canonical) candidates.push(tile);
    }
  }
  const cacheMap = tm._tileCache?.data;
  if (cacheMap && typeof cacheMap.values === "function") {
    for (const arr of cacheMap.values()) {
      const list = Array.isArray(arr) ? arr : [arr];
      for (const item of list) {
        const tile = item?.value || item;
        if (tile?.dem && typeof tile.dem.get === "function" && tile.tileID?.canonical) candidates.push(tile);
      }
    }
  }
  let bestZ = -1;
  let bestVal = null;
  for (const tile of candidates) {
    const can = tile.tileID.canonical;
    if (can.z < bestZ) continue;
    const dim = Number(tile.dem.dim) || 256;
    const pos = lngLatToTilePixel(lng, lat, can.z, dim);
    if (pos.x !== can.x || pos.y !== can.y) continue;
    try {
      const v = Number(tile.dem.get(pos.px, pos.py));
      if (Number.isFinite(v) && v > -12000 && v < 10000) {
        bestZ = can.z;
        bestVal = v;
      }
    } catch (_) {}
  }
  return bestVal;
}

/** 同步采样当前视口 5 点无夸张高程极差（m）；优先 `queryTerrainElevation`，地形关闭态直读已缓存 DEM 瓦片。 */
export function sampleViewportElevationRelief(map, { sourceId = "world-terrain-dem" } = {}) {
  const pts = buildViewportReliefSamplePoints(map);
  if (!pts.length) return null;
  const hasLiveTerrain = Boolean(map?.getTerrain?.());
  const vals = [];
  for (const pt of pts) {
    let v = null;
    if (hasLiveTerrain && typeof map.queryTerrainElevation === "function") {
      try {
        const q = map.queryTerrainElevation(pt, { exaggerated: false });
        if (Number.isFinite(Number(q))) v = Number(q);
      } catch (_) {}
    }
    if (v === null) v = sampleCachedDemElevationMeters(map, pt[0], pt[1], sourceId);
    if (v !== null && Number.isFinite(v)) vals.push(v);
  }
  if (vals.length < 3) return null;
  let minM = Infinity;
  let maxM = -Infinity;
  for (const v of vals) {
    if (v < minM) minM = v;
    if (v > maxM) maxM = v;
  }
  return { reliefM: Number((maxM - minM).toFixed(2)), minM, maxM, samples: vals.length };
}

const _terrariumProbeCache = new Map();
const _terrariumProbeInflight = new Map();

function viewportReliefCellKey(map) {
  const c = map?.getCenter?.();
  if (!c || !Number.isFinite(Number(c.lat)) || !Number.isFinite(Number(c.lng))) return "";
  const t = lngLatToTilePixel(Number(c.lng), Number(c.lat), TERRAIN_PROBE_ZOOM, 256);
  return `${t.z}/${t.x}/${t.y}`;
}

async function probeViewportReliefAsync(map, cellKey, { sourceId = "world-terrain-dem" } = {}) {
  if (!cellKey || typeof fetch !== "function") return null;
  if (_terrariumProbeCache.has(cellKey)) return _terrariumProbeCache.get(cellKey);
  if (_terrariumProbeInflight.has(cellKey)) return _terrariumProbeInflight.get(cellKey);
  const src = map?.getStyle?.()?.sources?.[sourceId];
  const tpl = Array.isArray(src?.tiles) ? src.tiles[0] : "";
  if (!tpl || !/^https?:\/\//i.test(tpl)) return null;
  const pts = buildViewportReliefSamplePoints(map);
  if (!pts.length) return null;
  const [zStr, xStr, yStr] = cellKey.split("/");
  const url = tpl.replace("{z}", zStr).replace("{x}", xStr).replace("{y}", yStr);
  const task = (async () => {
    try {
      const resp = await fetch(url, { credentials: "same-origin" });
      if (!resp || !resp.ok) return null;
      const blob = await resp.blob();
      if (typeof createImageBitmap !== "function") return null;
      const bmp = await createImageBitmap(blob);
      try {
        const w = bmp.width || 256;
        const h = bmp.height || 256;
        let ctx = null;
        if (typeof OffscreenCanvas === "function") {
          ctx = new OffscreenCanvas(w, h).getContext("2d", { willReadFrequently: true });
        } else if (typeof document !== "undefined") {
          const cv = document.createElement("canvas");
          cv.width = w; cv.height = h;
          ctx = cv.getContext("2d", { willReadFrequently: true });
        }
        if (!ctx) return null;
        ctx.drawImage(bmp, 0, 0, w, h);
        const data = ctx.getImageData(0, 0, w, h).data;
        const vals = [];
        for (const [lng, lat] of pts) {
          const tp = lngLatToTilePixel(lng, lat, TERRAIN_PROBE_ZOOM, w);
          const px = tp.x === Number(xStr) ? tp.px : clamp(tp.x < Number(xStr) ? 0 : w - 1, 0, w - 1);
          const py = tp.y === Number(yStr) ? tp.py : clamp(tp.y < Number(yStr) ? 0 : h - 1, 0, h - 1);
          const idx = (py * w + px) * 4;
          vals.push(decodeTerrariumRgbMeters(data[idx], data[idx + 1], data[idx + 2]));
        }
        const reliefM = Number((Math.max(...vals) - Math.min(...vals)).toFixed(2));
        if (_terrariumProbeCache.size >= 32) _terrariumProbeCache.delete(_terrariumProbeCache.keys().next().value);
        _terrariumProbeCache.set(cellKey, reliefM);
        return reliefM;
      } finally {
        bmp.close?.();
      }
    } catch (_) {
      return null;
    } finally {
      _terrariumProbeInflight.delete(cellKey);
    }
  })();
  _terrariumProbeInflight.set(cellKey, task);
  return task;
}

/** Google Earth 级单遍不透明 3D 建筑材质色阶（零半透双遍 Depth+Blend 开销，卫星/夜景依旧精致通透）。 */
export function buildSatellite3dBuildingPaint(layerMode = "satellite") {
  const isNight = layerMode === "night";
  return {
    "fill-extrusion-color": [
      "interpolate",
      ["linear"],
      ["coalesce", ["get", "render_height"], ["get", "height"], 14],
      0, isNight ? "#182338" : "#b8bec8",
      25, isNight ? "#2a3f63" : "#cfd6e0",
      80, isNight ? "#4d6b99" : "#e3e8f0",
    ],
    "fill-extrusion-height": ["coalesce", ["get", "render_height"], ["get", "height"], 14],
    "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], ["get", "min_height"], 0],
    "fill-extrusion-opacity": 1.0,
    "fill-extrusion-vertical-gradient": true,
  };
}

const terrainKey = (spec) => (spec && spec.source ? `${spec.source}|${Number(spec.exaggeration ?? 1)}` : "off");

/** 仅当目标地形与当前地形不同才调用 `setTerrain()`（MapLibre 每次调用都会销毁并重建 Terrain 网格与 FBO）。 */
export function applyTerrainIfChanged(map, spec, memo = {}) {
  if (!map || typeof map.setTerrain !== "function") return false;
  const want = terrainKey(spec);
  let current = memo.key;
  if (typeof map.getTerrain === "function") {
    try { current = terrainKey(map.getTerrain()); } catch (_) {}
  }
  if (current === want) { memo.key = want; return false; }
  map.setTerrain(spec && spec.source ? spec : null);
  memo.key = want;
  return true;
}

// ==================== 3. GeoJSON 指纹脏检 ====================

export function setSourceDataIfChanged(map, sourceId, data, memo = null) {
  const src = map?.getSource?.(sourceId);
  if (!src || typeof src.setData !== "function") return false;
  let sig = null;
  if (memo instanceof Map) {
    try { sig = JSON.stringify(data); } catch (_) { sig = null; }
    const prev = memo.get(sourceId);
    if (sig !== null && prev && prev.src === src && prev.sig === sig) return false;
  }
  src.setData(data);
  if (sig !== null) memo.set(sourceId, { src, sig });
  return true;
}

// ==================== 4. 交互态控制器 & 无感动态 DPR ====================

/**
 * 桌面硬件加速 GPU 默认禁用拖拽/缩放期降分辨率（彻底消除拖动发糊），保持原生高清 DPR；
 * 仅在显式开启、软渲染器、极简性能模式或低内存移动端（<=4GB）时启用交互降 DPR。
 */
export function shouldUseInteractionDynamicDpr({
  budget = null,
  isMobile = undefined,
  lowMemory = undefined,
  isLite = false,
  softwareGpu = undefined,
  renderTier = "full",
  configFlag = undefined,
  perfFlag = undefined,
} = {}) {
  if (renderTier === "flat") return false;
  if (configFlag === false || perfFlag === false) return false;
  if (configFlag === true || perfFlag === true) return true;
  const effMobile = isMobile !== undefined ? Boolean(isMobile) : Boolean(budget?.isMobile);
  const effLowMem = lowMemory !== undefined ? Boolean(lowMemory) : Boolean(budget?.lowMemory);
  let effSoftGpu = softwareGpu;
  if (effSoftGpu === undefined) {
    try { effSoftGpu = Boolean(probeWebGLSupportCached?.()?.softwareGpu); } catch (_) { effSoftGpu = false; }
  }
  return Boolean(effSoftGpu || isLite || (effMobile && effLowMem));
}

/**
 * 3D 矢量建筑瓦片偶发失败自动退避补齐控制器：
 * MapLibre v5 遇到单张 z14 .pbf 偶发 502/超时后会将瓦片永久置为 errored（导致画面出现矩形缺块）；
 * 本控制器对可重试错误执行有界指数退避原地 `_reloadTile` 并在相机静止时自动巡检补齐。
 */
export function createErroredTileRetryController(map, {
  maxRetries = 3,
  baseDelayMs = 450,
  sourceIds = BUILDING_RETRY_SOURCE_IDS,
  schedule = (fn, ms) => setTimeout(fn, ms),
  cancel = (id) => clearTimeout(id),
} = {}) {
  if (!map) return null;
  const attempts = new Map();
  const timers = new Map();
  let destroyed = false;

  const getTileManager = (srcId) => map.style?.tileManagers?.[srcId] || map.style?.sourceCaches?.[srcId] || null;
  const tileKeyOf = (tile) => {
    const k = tile?.tileID?.key ?? tile?.uid ?? "";
    return k !== "" ? String(k) : "";
  };
  const isTrackedSource = (srcId) => {
    if (!srcId) return false;
    if (sourceIds.has(srcId)) return true;
    const tm = getTileManager(srcId);
    return tm?.getSource?.()?.type === "vector";
  };
  const isPermanentStatus = (err) => {
    const s = Number(err?.status ?? err?.statusCode);
    if (s === 400 || s === 401 || s === 403 || s === 404) return true;
    const msg = String(err?.message || "");
    return /\b(400|401|403|404)\b/i.test(msg);
  };
  const reloadTileInPlace = (srcId, rawKey) => {
    if (destroyed) return false;
    const tm = getTileManager(srcId);
    if (!tm || typeof tm._reloadTile !== "function") return false;
    const inView = tm._inViewTiles;
    const lookupKey = inView?.getTileById?.(rawKey) ? rawKey : (inView?.getTileById?.(Number(rawKey)) ? Number(rawKey) : rawKey);
    const tile = inView?.getTileById?.(lookupKey);
    if (!tile || tile.state === "loaded" || tile.state === "loading") return false;
    try {
      tm._reloadTile(lookupKey, "reloading");
      map.triggerRepaint?.();
      return true;
    } catch (_) {
      return false;
    }
  };
  const scheduleRetry = (srcId, rawKey) => {
    if (destroyed || !srcId || !rawKey) return false;
    const mapKey = `${srcId}:${rawKey}`;
    if (timers.has(mapKey)) return true;
    const prev = attempts.get(mapKey) || 0;
    if (prev >= maxRetries) return false;
    const nextAttempt = prev + 1;
    attempts.set(mapKey, nextAttempt);
    const delay = Math.max(0, baseDelayMs * Math.pow(2, prev));
    const tid = schedule(() => {
      timers.delete(mapKey);
      reloadTileInPlace(srcId, rawKey);
    }, delay);
    timers.set(mapKey, tid);
    return true;
  };

  return {
    onTileError(ev) {
      if (destroyed || !ev?.tile) return false;
      const srcId = String(ev.sourceId || "");
      if (!isTrackedSource(srcId) || isPermanentStatus(ev.error)) return false;
      const key = tileKeyOf(ev.tile);
      return scheduleRetry(srcId, key);
    },
    scheduleAuthRetry(ev) {
      if (destroyed || !ev?.tile) return false;
      const srcId = String(ev.sourceId || "");
      const key = tileKeyOf(ev.tile);
      if (!srcId || !key) return false;
      return scheduleRetry(srcId, key);
    },
    resetAttempts() {
      attempts.clear();
    },
    onTileLoaded(ev) {
      const srcId = String(ev?.sourceId || "");
      const key = tileKeyOf(ev?.tile);
      if (!srcId || !key) return;
      const mapKey = `${srcId}:${key}`;
      if (ev?.tile?.state === "loaded") {
        attempts.delete(mapKey);
        if (timers.has(mapKey)) { try { cancel(timers.get(mapKey)); } catch (_) {} timers.delete(mapKey); }
      }
    },
    healVisibleErroredTiles() {
      if (destroyed) return 0;
      const managers = map.style?.tileManagers || map.style?.sourceCaches;
      if (!managers || typeof managers !== "object") return 0;
      let healed = 0;
      for (const [srcId, tm] of Object.entries(managers)) {
        if (!tm || !isTrackedSource(srcId) || typeof tm._reloadTile !== "function") continue;
        const ids = tm._inViewTiles?.getAllIds?.();
        if (!ids) continue;
        for (const id of ids) {
          const tile = tm._inViewTiles.getTileById?.(id);
          if (!tile) continue;
          if (tile.state === "errored" || tile.state === "unloaded") {
            const mapKey = `${srcId}:${String(id)}`;
            if (timers.has(mapKey)) continue;
            const prev = attempts.get(mapKey) || 0;
            if (prev >= maxRetries) continue;
            attempts.set(mapKey, prev + 1);
            if (reloadTileInPlace(srcId, id)) healed += 1;
          }
        }
      }
      return healed;
    },
    getAttemptCount: (srcId, key) => attempts.get(`${srcId}:${key}`) || 0,
    destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const tid of timers.values()) { try { cancel(tid); } catch (_) {} }
      timers.clear();
      attempts.clear();
    },
  };
}

/**
 * 静默切换像素比：MapLibre `resize()` 在非 `_moving` 态会 `stop()` 掉进行中的手势并补发
 * movestart/move/moveend；临时置位 `_moving` 只保留 `resize` 事件，并立即请求重绘（零空白帧）。
 */
export function applyPixelRatioSilently(map, ratio) {
  const r = Number(ratio);
  if (!map || typeof map.setPixelRatio !== "function" || !(r > 0)) return false;
  const guard = "_moving" in map;
  const prev = map._moving;
  if (guard) map._moving = true;
  try { map.setPixelRatio(r); } catch (_) { return false; } finally { if (guard) map._moving = prev; }
  try { map.triggerRepaint?.(); } catch (_) {}
  return true;
}

export function createMapInteractionController(map, {
  getWorldLayer = () => (typeof document !== "undefined" ? document.getElementById?.("map-layer-world") : null),
  getSkyRibbonBadges = () => (typeof document !== "undefined" ? document.querySelectorAll?.(".mc-sky-ribbon-badge") : null),
  onSettle = null,
  onViewHashSettle = null,
  isDynamicDprEnabled = () => true,
  settleMs = INTERACTION_SETTLE_MS,
  hashMs = VIEW_HASH_DEBOUNCE_MS,
  interactionPixelRatio = INTERACTION_PIXEL_RATIO,
  now = nowMs,
  schedule = (fn, ms) => setTimeout(fn, ms),
  cancel = (id) => clearTimeout(id),
} = {}) {
  if (!map || typeof map.on !== "function") return null;
  const st = { interacting: false, armed: false, z0: 0, t0: 0, lowered: false, base: null, settleTimer: null, hashTimer: null, destroyed: false };
  const toggleClass = (on) => {
    const active = Boolean(on);
    try { getWorldLayer?.()?.classList?.toggle?.("is-interacting", active); } catch (_) {}
    try {
      const badges = getSkyRibbonBadges?.();
      if (badges && typeof badges.forEach === "function") badges.forEach((b) => b?.classList?.toggle?.("is-map-interacting", active));
    } catch (_) {}
  };
  const clearTimer = (k) => { if (st[k] !== null) { try { cancel(st[k]); } catch (_) {} st[k] = null; } };
  const currentRatio = () => { const r = Number(map.getPixelRatio?.()); return Number.isFinite(r) && r > 0 ? r : null; };

  const lower = () => {
    if (st.lowered || st.destroyed) return;
    let enabled = false;
    try { enabled = Boolean(isDynamicDprEnabled()); } catch (_) {}
    const base = currentRatio();
    if (!enabled || !base || base <= interactionPixelRatio + 0.15) return;
    st.base = base;
    if (applyPixelRatioSilently(map, interactionPixelRatio)) st.lowered = true;
  };
  const restore = () => {
    if (!st.lowered) return;
    const base = st.base;
    st.lowered = false; st.base = null;
    if (base) applyPixelRatioSilently(map, base);
  };
  const settle = () => {
    st.settleTimer = null;
    if (st.destroyed) return;
    let moving = false;
    try { moving = Boolean(map.isMoving?.()); } catch (_) {}
    if (moving) { st.settleTimer = schedule(settle, settleMs); return; }
    st.interacting = false; st.armed = false;
    toggleClass(false);
    restore();
    try { onSettle?.(); } catch (_) {}
  };
  const onMoveStart = () => {
    clearTimer("settleTimer");
    if (!st.interacting) { st.interacting = true; toggleClass(true); }
  };
  const arm = () => { st.armed = true; st.z0 = Number(map.getZoom?.()) || 0; st.t0 = now(); };
  const onMove = () => {
    if (!st.armed || st.lowered) return;
    const dz = Math.abs((Number(map.getZoom?.()) || 0) - st.z0);
    if (dz >= 0.1 || now() - st.t0 >= 120) lower();
  };
  const onMoveEnd = () => {
    clearTimer("settleTimer"); clearTimer("hashTimer");
    st.settleTimer = schedule(settle, settleMs);
    st.hashTimer = schedule(() => {
      st.hashTimer = null;
      if (!st.destroyed) { try { onViewHashSettle?.(); } catch (_) {} }
    }, hashMs);
  };
  const bindings = [["movestart", onMoveStart], ["zoomstart", arm], ["dragstart", arm], ["move", onMove], ["moveend", onMoveEnd]];
  for (const [ev, fn] of bindings) map.on(ev, fn);

  return {
    isInteracting: () => st.interacting,
    isPixelRatioLowered: () => st.lowered,
    /** 外部（渲染档位 / 性能面板）设置的新基准 DPR：交互降档期间暂存，静止后恢复到新值。 */
    setBasePixelRatio(ratio) {
      const r = Number(ratio);
      if (!(r > 0)) return false;
      if (st.lowered) { st.base = r; return true; }
      try { map.setPixelRatio?.(r); return true; } catch (_) { return false; }
    },
    /** WebGL 上下文丢失等场景：清空计时器与交互态并恢复基准 DPR。 */
    reset() {
      clearTimer("settleTimer"); clearTimer("hashTimer");
      st.interacting = false; st.armed = false;
      toggleClass(false);
      restore();
    },
    destroy() {
      if (st.destroyed) return;
      this.reset();
      st.destroyed = true;
      for (const [ev, fn] of bindings) { try { map.off?.(ev, fn); } catch (_) {} }
    },
  };
}

// ==================== 5. 无延迟临界阻尼弹簧滚轮 ====================

/** 归一化临界阻尼弹簧缓动：e(0)=0、e(1)=1、初速度 s0（单位：整段位移/整段时长），s0∈[0,k] 时单调无过冲。 */
export function createCriticallyDampedEasing(initialSlope = 0, stiffness = WHEEL_SPRING_STIFFNESS) {
  const k = Math.max(2, Number(stiffness) || WHEEL_SPRING_STIFFNESS);
  const s0 = clamp(Number(initialSlope) || 0, 0, Math.min(4, k));
  const raw = (p) => 1 - (1 + (k - s0) * p) * Math.exp(-k * p);
  const norm = raw(1) || 1;
  return (p) => {
    const t = Number(p);
    if (!(t > 0)) return 0;
    if (t >= 1) return 1;
    return raw(t) / norm;
  };
}

/** 鼠标滚轮 vs 触控板分类（同一手势簇内粘滞）：ctrlKey 捏合 / 横向分量 / 小增量一律交回 MapLibre 原生处理。 */
export function classifyWheelEvent(e, prevType = null) {
  if (!e || e.ctrlKey) return "native";
  const dy = Number(e.deltaY) || 0;
  if (!dy) return "native";
  if (e.deltaMode === 1 || e.deltaMode === 2) return "wheel";
  if (prevType === "native") return "native";
  if (Math.abs(Number(e.deltaX) || 0) > 0.5) return "native";
  const a = Math.abs(dy);
  if (prevType === "wheel") return a < 4 ? "native" : "wheel";
  return a >= 30 ? "wheel" : "native";
}

export function wheelNotchUnits(e) {
  const a = Math.abs(Number(e?.deltaY) || 0);
  if (!a) return 0;
  const units = e.deltaMode === 1 ? a / 3 : e.deltaMode === 2 ? a : a / 100;
  return clamp(units, 0.5, 3);
}

/** 按滚轮节奏自适应单格缩放：孤立一格精细 0.34 级，连续快拨（<=70ms）加速至 0.72 级（全球→街道约 22 格）。 */
export function resolveWheelNotchZoom(notchIntervalMs) {
  const dt = Number(notchIntervalMs);
  if (!Number.isFinite(dt) || dt >= 260) return WHEEL_NOTCH_ZOOM_SLOW;
  if (dt <= 70) return WHEEL_NOTCH_ZOOM_FAST;
  const t = (260 - dt) / (260 - 70);
  return WHEEL_NOTCH_ZOOM_SLOW + (WHEEL_NOTCH_ZOOM_FAST - WHEEL_NOTCH_ZOOM_SLOW) * t;
}

/** 反解 MapLibre 缩放公式 `scale = 2 / (1 + exp(-|delta * rate|))`，使单次滚动精确缩放 `stepZoom` 级。 */
export function zoomRateForStep(stepZoom, absDelta) {
  const step = clamp(Number(stepZoom) || WHEEL_NOTCH_ZOOM_SLOW, 0.02, 0.95);
  const d = Math.max(MAPLIBRE_WHEEL_QUANTUM, Math.abs(Number(absDelta) || 0));
  return -Math.log(2 / Math.pow(2, step) - 1) / d;
}

export function buildProxyWheelEvent(e, deltaY) {
  return {
    type: "wheel", deltaMode: 0, deltaX: 0, deltaY, deltaZ: 0,
    shiftKey: Boolean(e?.shiftKey), ctrlKey: false, altKey: Boolean(e?.altKey), metaKey: Boolean(e?.metaKey),
    clientX: e?.clientX ?? 0, clientY: e?.clientY ?? 0, pageX: e?.pageX ?? 0, pageY: e?.pageY ?? 0,
    screenX: e?.screenX ?? 0, screenY: e?.screenY ?? 0, button: 0, buttons: 0,
    target: e?.target ?? null, currentTarget: e?.currentTarget ?? null, timeStamp: e?.timeStamp ?? nowMs(),
    nativeEvent: e,
    preventDefault() { try { e?.preventDefault?.(); } catch (_) {} },
    stopPropagation() { try { e?.stopPropagation?.(); } catch (_) {} },
  };
}

/**
 * 包装 `map.scrollZoom` 实例（不改 vendor）：鼠标滚轮事件量化为 MapLibre 魔数整倍数（首格 0ms 响应）、
 * 按节奏设置滚轮速率，并以速度连续的临界阻尼弹簧替换内置 200ms 贝塞尔缓动；触控板/捏合原样透传。
 */
export function installSpringWheelZoom(map, { now = nowMs, baseWheelZoomRate = 1 / 350, stiffness = WHEEL_SPRING_STIFFNESS } = {}) {
  const sz = map?.scrollZoom;
  if (!sz || typeof sz.wheel !== "function" || sz.__mcSpringWheel) return null;
  const hadOwnWheel = Object.prototype.hasOwnProperty.call(sz, "wheel");
  const hadOwnEasing = Object.prototype.hasOwnProperty.call(sz, "_smoothOutEasing");
  const origWheel = sz.wheel;
  const origEasing = sz._smoothOutEasing;
  let burstType = null, lastEventTs = -Infinity, lastNotchTs = -Infinity;

  sz.wheel = function mcSpringWheel(e) {
    const t = now();
    if (t - lastEventTs > 400) burstType = null;
    lastEventTs = t;
    burstType = classifyWheelEvent(e, burstType);
    const units = burstType === "wheel" ? wheelNotchUnits(e) : 0;
    if (!units) {
      try { this.setWheelZoomRate?.(baseWheelZoomRate); } catch (_) {}
      return origWheel.call(this, e);
    }
    const step = resolveWheelNotchZoom(t - lastNotchTs) * units;
    lastNotchTs = t;
    const q = Math.max(1, Math.round(25 * units));
    const proxyDelta = (Number(e.deltaY) > 0 ? 1 : -1) * q * MAPLIBRE_WHEEL_QUANTUM;
    try { this.setWheelZoomRate?.(zoomRateForStep(step, Math.abs(proxyDelta))); } catch (_) {}
    return origWheel.call(this, buildProxyWheelEvent(e, proxyDelta));
  };

  if (typeof origEasing === "function") {
    sz._smoothOutEasing = function mcSpringEasing(duration) {
      const t0 = now();
      const dur = Math.max(1, Number(duration) || 200);
      const from = Number(this._startZoom), to = Number(this._targetZoom);
      let slope = 0;
      const prev = this._prevEase;
      if (prev && typeof prev.easing === "function" && Number.isFinite(prev.from) && Number.isFinite(prev.to)) {
        const p = (t0 - prev.start) / prev.duration;
        if (p >= 0 && p < 1) {
          const dEase = (prev.easing(Math.min(1, p + 0.01)) - prev.easing(p)) / 0.01;
          const zoomPerMs = (dEase * (prev.to - prev.from)) / prev.duration;
          const span = to - from;
          if (Number.isFinite(span) && Math.abs(span) > 1e-6) slope = (zoomPerMs * dur) / span;
        }
      }
      const easing = createCriticallyDampedEasing(slope, stiffness);
      this._prevEase = { start: t0, duration: dur, easing, from, to };
      return easing;
    };
  }
  sz.__mcSpringWheel = true;

  return {
    uninstall() {
      if (hadOwnWheel) sz.wheel = origWheel; else delete sz.wheel;
      if (typeof origEasing === "function") { if (hadOwnEasing) sz._smoothOutEasing = origEasing; else delete sz._smoothOutEasing; }
      try { sz.setWheelZoomRate?.(baseWheelZoomRate); } catch (_) {}
      delete sz.__mcSpringWheel;
    },
  };
}

// ==================== 6. HUD 零 innerHTML 太阳徽章 & 节流流进度环 ====================

/** 构建 4 枚预挂载图标 + 纯文本标签的太阳徽章更新器，彻底告别每次 moveend 的 innerHTML 拆装。 */
export function createSolarBadgeUpdater({ solarBadge, solarTextEl, solarToggleBtn, mk, mkIco }) {
  const icons = {};
  for (const key of ["sun", "moon", "sunset", "bulb"]) {
    const el = mkIco("span", "mc-ge-solar-ico", key, "");
    el.hidden = key !== "sun";
    icons[key] = el;
  }
  const labelEl = mk("span", "mc-ge-solar-lbl", "实时太阳光照 · 同步世界时间");
  solarTextEl.append(...Object.values(icons), labelEl);
  let lastKey = "";
  let lastTitle = "";
  let lastBtnText = "";
  return (lighting) => {
    if (!lighting) return;
    const ico = !lighting.realDayNight ? "bulb" : lighting.phase === "night" ? "moon" : lighting.phase === "twilight" ? "sunset" : "sun";
    const key = `${ico}|${lighting.realDayNight ? 1 : 0}`;
    if (key !== lastKey) {
      lastKey = key;
      for (const [k, el] of Object.entries(icons)) el.hidden = k !== ico;
      const nextText = lighting.realDayNight ? "实时太阳光照 · 同步世界时间" : "常亮清晰视图 · 全天候高亮";
      if (labelEl.textContent !== nextText) labelEl.textContent = nextText;
    }
    const sub = lighting.subsolar || {};
    const title = `太阳直射点 ${sub.lat ?? 0}°, ${sub.lng ?? 0}° · 高度角 ${lighting.solarAltDeg ?? 0}°（${lighting.phaseLabel || ""}）`;
    if (title !== lastTitle) {
      lastTitle = title;
      solarBadge.title = title;
    }
    const btnText = lighting.realDayNight ? "真实昼夜" : "常亮清晰";
    if (btnText !== lastBtnText) {
      lastBtnText = btnText;
      solarToggleBtn.textContent = btnText;
    }
    solarToggleBtn.classList.toggle("is-bright", !lighting.realDayNight);
  };
}

/** 合并高频 sourcedata / dataloading 瓦片进度更新，仅百分比变化时写 SVG 属性并按需触发停滞提示。 */
export function createStreamProgressController({
  streamWrap, streamArc, streamPct, callbacks = {}, stallTimeoutMs = 12000,
  stallHintMsg = "海外底图加载较慢，可在「设置 → 真实地球地图模式」切国内直连或离线地球",
}) {
  const STALL_HINT_MSG = stallHintMsg;
  let timer = null, latestPct = 100, streamOverseas = true, stallHintShown = false, stallHintActive = false;
  let lastRenderedPct = -1;
  const clearTimer = () => { if (timer) { clearTimeout(timer); timer = null; } };
  const dismissStallToast = () => {
    if (!stallHintActive) return;
    stallHintActive = false;
    callbacks.onDismissToast?.(STALL_HINT_MSG);
    document.querySelectorAll?.("#toast-stack .mc-toast").forEach((el) => {
      if (el.dataset?.toastKey === STALL_HINT_MSG || el.textContent === STALL_HINT_MSG) el.remove();
    });
  };
  const update = (pct = 100, opts = {}) => {
    latestPct = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    if (typeof opts?.overseas === "boolean") streamOverseas = opts.overseas;
    if (latestPct !== lastRenderedPct) {
      lastRenderedPct = latestPct;
      if (streamArc) streamArc.setAttribute("stroke-dashoffset", String((47.12 * (1 - latestPct / 100)).toFixed(2)));
      if (streamPct) streamPct.textContent = `${latestPct}%`;
      streamWrap.classList.toggle("is-streaming", latestPct < 100);
    }
    if (latestPct >= 95 || !streamOverseas) dismissStallToast();
    if (latestPct >= 100 || !streamOverseas) { clearTimer(); return; }
    if (!timer) {
      timer = setTimeout(() => {
        timer = null;
        lastRenderedPct = 100;
        if (streamArc) streamArc.setAttribute("stroke-dashoffset", "0");
        if (streamPct) streamPct.textContent = "100%";
        streamWrap.classList.remove("is-streaming");
        const isOverseas = typeof callbacks.isOverseasBasemap === "function" ? callbacks.isOverseasBasemap() : streamOverseas;
        const loaded = typeof callbacks.isBasemapLoaded === "function" ? callbacks.isBasemapLoaded() : false;
        if (!stallHintShown && isOverseas && !loaded && latestPct < 95) {
          stallHintShown = true; stallHintActive = true;
          callbacks.onToast?.(STALL_HINT_MSG, "info", 7000);
        }
      }, stallTimeoutMs);
    }
  };
  return { update, cleanup: () => { clearTimer(); dismissStallToast(); } };
}

/** 按缩放迟滞 + 视口高程起伏感知幂等同步 3D 地形网格与山体阴影可见性，平原城区零 RTT 重绘，山区 100% 保留 3D 山脉。 */
export function applyTerrainStateForEngine(engine, map, { isMapStyleAlive }) {
  if (!map || !engine.mlReady || engine._webglContextLost || !isMapStyleAlive(map)) return;
  const z = map.getZoom?.() ?? 2;
  const terrainAllowed = Boolean(engine.terrainEnabled && !engine.terrainDegraded && map.getSource("world-terrain-dem"));
  let localReliefM = null;
  if (terrainAllowed && engine.renderTier !== "flat" && !engine.forceTerrainMesh && z >= TERRAIN_CITY_RELIEF_CHECK_ZOOM) {
    const cellKey = viewportReliefCellKey(map);
    const sampled = sampleViewportElevationRelief(map);
    if (sampled) {
      engine._lastViewportReliefM = sampled.reliefM;
      engine._lastReliefCellKey = cellKey;
      localReliefM = sampled.reliefM;
    } else if (cellKey && engine._lastReliefCellKey === cellKey && Number.isFinite(engine._lastViewportReliefM)) {
      localReliefM = engine._lastViewportReliefM;
    } else if (cellKey && _terrariumProbeCache.has(cellKey)) {
      localReliefM = _terrariumProbeCache.get(cellKey);
      engine._lastViewportReliefM = localReliefM;
      engine._lastReliefCellKey = cellKey;
    } else if (cellKey) {
      engine._lastViewportReliefM = null;
      engine._lastReliefCellKey = cellKey;
      probeViewportReliefAsync(map, cellKey).then((val) => {
        if (val === null || map !== engine.mlMap || engine._lastReliefCellKey !== cellKey) return;
        engine._lastViewportReliefM = val;
        engine._applyTerrainState?.();
      }).catch(() => {});
    }
  }
  const meshActive =
    terrainAllowed &&
    engine.renderTier !== "flat" &&
    resolveTerrainMeshWanted(z, engine._terrainMeshActive, {
      localReliefM,
      forceTerrainMesh: Boolean(engine.forceTerrainMesh),
    });
  engine._terrainMeshActive = meshActive;
  try {
    applyTerrainIfChanged(map, meshActive ? { source: "world-terrain-dem", exaggeration: 1.35 } : null, (engine._terrainMemo ||= {}));
  } catch (_) {
    engine.terrainDegraded = true;
    engine._terrainMeshActive = false;
    try { map.setTerrain?.(null); } catch (_) {}
  }
  if (map.getLayer("world-terrain-hillshade")) {
    try { map.setLayoutProperty("world-terrain-hillshade", "visibility", terrainAllowed && !engine.terrainDegraded ? "visible" : "none"); } catch (_) {}
  }
}

/** 相机静止 160ms 后统一结算：延迟浮层、地形起伏感知迟滞切换、太阳光照、地标可见性与邻域预取。 */
export function runMapSettledTasks(engine, map, { isMapStyleAlive, applyZoomMarkerVisibility }) {
  if (!map || map !== engine.mlMap || engine._webglContextLost || !engine.mlReady || !isMapStyleAlive(map)) return;
  if (engine._deferredOverlaySync) {
    engine._deferredOverlaySync = false;
    engine._syncMapLibreOverlays();
  }
  const z = map.getZoom?.();
  if (Number.isFinite(Number(z)) && typeof map.dragPan?.enable === "function") {
    const prevInertiaZ = engine._lastDragPanInertiaZoom;
    if (!Number.isFinite(prevInertiaZ) || Math.abs(Number(z) - prevInertiaZ) >= 0.75) {
      engine._lastDragPanInertiaZoom = Number(z);
      try { map.dragPan.enable(resolveDragPanInertia(Number(z))); } catch (_) {}
    }
  }
  const prevTerrainActive = Boolean(engine._terrainMeshActive);
  if (z >= TERRAIN_CITY_RELIEF_CHECK_ZOOM || resolveTerrainMeshWanted(z, prevTerrainActive) !== prevTerrainActive) {
    engine._applyTerrainState();
    if (Boolean(engine._terrainMeshActive) !== prevTerrainActive) engine._syncRouteOverlays();
  }
  engine._applySolarLighting();
  applyZoomMarkerVisibility(map, engine.mlLandmarkEntries, engine.mlCityEntries, {
    roleMarker: engine.mlRoleMarker, userMarker: engine.mlUserMarker, selectedPlaceId: engine.state?.selectedPlaceId, editMode: Boolean(engine.state?.workshopEditMode),
  });
  const c = map.getCenter?.();
  if (c) engine._tilePrefetcher?.trigger(c.lat, c.lng, z);
  engine._tileRetry?.healVisibleErroredTiles?.();
}
