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

export const TERRAIN_MESH_ENABLE_ZOOM = 6.2;
export const TERRAIN_MESH_DISABLE_ZOOM = 4.6;
export const INTERACTION_SETTLE_MS = 160;
export const VIEW_HASH_DEBOUNCE_MS = 250;
export const INTERACTION_PIXEL_RATIO = 1.0;
export const WHEEL_NOTCH_ZOOM_SLOW = 0.34;
export const WHEEL_NOTCH_ZOOM_FAST = 0.72;
export const WHEEL_SPRING_STIFFNESS = 6.5;
/** MapLibre ScrollZoomHandler 的鼠标滚轮魔数：deltaY 能被其整除时立即判定为 wheel（无 40ms 等待）。 */
export const MAPLIBRE_WHEEL_QUANTUM = 4.000244140625;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const nowMs = () => (typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now());

// ==================== 1. 多核 WebWorker 池 ====================

export function resolveWorkerCount({ hardwareConcurrency = 4, isMobile = false, lowMemory = false } = {}) {
  const cores = Math.max(1, Math.floor(Number(hardwareConcurrency) || 4));
  if (isMobile) return lowMemory || cores <= 4 ? 1 : 2;
  return clamp(Math.floor(cores / 2), 2, 6);
}

const _configuredLibs = new WeakSet();
export function configureMapLibreWorkerPool(lib, { budget = null, nav = typeof navigator !== "undefined" ? navigator : null } = {}) {
  if (!lib || typeof lib.setWorkerCount !== "function") return 0;
  const count = resolveWorkerCount({
    hardwareConcurrency: nav?.hardwareConcurrency,
    isMobile: Boolean(budget?.isMobile),
    lowMemory: Boolean(budget?.lowMemory),
  });
  if (_configuredLibs.has(lib)) return count;
  _configuredLibs.add(lib);
  // 必须在首个 Map / prewarm 创建 Worker 池之前设置；之后重建实例沿用同一预热池。
  try { lib.setWorkerCount(count); } catch (_) {}
  try { lib.prewarm?.(); } catch (_) {}
  return count;
}

// ==================== 2. 地形迟滞回差 & 幂等 setTerrain ====================

export function resolveTerrainMeshWanted(zoom, wasActive = false, { enableAt = TERRAIN_MESH_ENABLE_ZOOM, disableAt = TERRAIN_MESH_DISABLE_ZOOM } = {}) {
  const z = Number(zoom);
  if (!Number.isFinite(z)) return Boolean(wasActive);
  return wasActive ? z > disableAt : z >= enableAt;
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

/** 按迟滞回差幂等同步 3D 地形网格与山体阴影可见性，同态绝不重复触发 MapLibre Terrain 重建。 */
export function applyTerrainStateForEngine(engine, map, { isMapStyleAlive }) {
  if (!map || !engine.mlReady || engine._webglContextLost || !isMapStyleAlive(map)) return;
  const z = map.getZoom?.() ?? 2;
  const terrainAllowed = Boolean(engine.terrainEnabled && !engine.terrainDegraded && map.getSource("world-terrain-dem"));
  const meshActive = terrainAllowed && engine.renderTier !== "flat" && resolveTerrainMeshWanted(z, engine._terrainMeshActive);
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

/** 相机静止 160ms 后统一结算：延迟浮层、地形迟滞切换、太阳光照、地标可见性与邻域预取。 */
export function runMapSettledTasks(engine, map, { isMapStyleAlive, applyZoomMarkerVisibility }) {
  if (!map || map !== engine.mlMap || engine._webglContextLost || !engine.mlReady || !isMapStyleAlive(map)) return;
  if (engine._deferredOverlaySync) {
    engine._deferredOverlaySync = false;
    engine._syncMapLibreOverlays();
  }
  if (resolveTerrainMeshWanted(map.getZoom?.(), engine._terrainMeshActive) !== engine._terrainMeshActive) {
    engine._applyTerrainState();
    engine._syncRouteOverlays();
  }
  engine._applySolarLighting();
  applyZoomMarkerVisibility(map, engine.mlLandmarkEntries, engine.mlCityEntries, {
    roleMarker: engine.mlRoleMarker, userMarker: engine.mlUserMarker, selectedPlaceId: engine.state?.selectedPlaceId,
  });
  const c = map.getCenter?.();
  if (c) engine._tilePrefetcher?.trigger(c.lat, c.lng, map.getZoom());
}
