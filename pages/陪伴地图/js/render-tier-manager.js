/**
 * 陪伴地图 · 三档渐进式渲染调度器
 * ----------------------------------------------------------------------------
 * - 优先级：URL `?tier=` > safeStorage(`mc_render_tier_v1`) > 服务端性能调优 > 插件配置 > 客户端能力探针。
 * - `auto`：凡设备支持 WebGL（无论内存/核数）一律解析为完整 3D 地球 (`full`)，绝不因低帧率或
 *   `webglcontextlost` 自动降级；仅当设备完全不支持 WebGL 时平滑回退至纯文字陪伴卡片 (`text`)。
 * - `flat`：用户显式选择的轻量 2D 平面 MapLibre 地图，关闭 3D 地形/建筑与厚重光效。
 * - `text`：纯文字陪伴面板，完全跳过地图引擎初始化，零 WebGL/瓦片负载。
 * - 严禁直接读写裸浏览器存储，统一经 `state-store.js` 安全包装读写。
 */

import { safeStorageGet, safeStorageRemove, safeStorageSet } from "./state-store.js";
import { probeWebGLSupportCached } from "./webgl-probe.js";

function classifyClientGpuTierFast(renderer = "") {
  const s = String(renderer || "").trim();
  if (!s) return "unknown";
  if (/(swiftshader|llvmpipe|softpipe|lavapipe|microsoft basic render|software rasterizer)/i.test(s)) return "software";
  if (/(nvidia|geforce|rtx|gtx|quadro|radeon\s*rx|radeon\s*pro|rx\s*\d{3,4}|arc(?:\s*\(tm\))?\s*[ab]\d{3}|arc(?:\s*\(tm\))?\s*pro|apple\s*m\d+\s*(pro|max|ultra))/i.test(s)) return "discrete";
  return "integrated";
}

export const RENDER_TIER_STORAGE_KEY = "mc_render_tier_v1";
export const VALID_RENDER_TIERS = Object.freeze(["auto", "full", "flat", "text"]);
export const CONCRETE_RENDER_TIERS = Object.freeze(["full", "flat", "text"]);

const MAPLIBRE_VENDOR_DEFAULT_SRC = "./vendor/maplibre-gl.js";
let _mapLibreVendorPromise = null;

export function _resetMapLibreVendorLoaderForTest() {
  _mapLibreVendorPromise = null;
}

export function resolveMapLibreVendorSrc(doc = typeof document !== "undefined" ? document : null) {
  try {
    const meta = doc?.querySelector?.('meta[name="mc-maplibre-vendor-src"]');
    const content = meta?.getAttribute?.("content") || meta?.content || "";
    const trimmed = String(content).trim();
    if (trimmed && !/^https?:\/\//i.test(trimmed)) return trimmed;
  } catch (_) {}
  return MAPLIBRE_VENDOR_DEFAULT_SRC;
}

export function ensureMapLibreVendorLoaded({
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null,
  src = null,
} = {}) {
  if (!win || !doc || typeof doc.createElement !== "function") return Promise.resolve(false);
  if (win.maplibregl) return Promise.resolve(true);
  // Avoid hanging in headless Node mocks that lack real browser HTMLScriptElement loading.
  if (typeof win.HTMLScriptElement !== "function" && !win.__MC_TEST_SCRIPT_LOADER__) {
    return Promise.resolve(false);
  }
  if (_mapLibreVendorPromise) return _mapLibreVendorPromise;

  const vendorSrc = String(src || resolveMapLibreVendorSrc(doc) || MAPLIBRE_VENDOR_DEFAULT_SRC);
  _mapLibreVendorPromise = new Promise((resolve) => {
    const existing = doc.querySelector?.("script[data-mc-maplibre-vendor]");
    if (existing) {
      if (win.maplibregl) {
        resolve(true);
        return;
      }
      existing.addEventListener?.("load", () => resolve(Boolean(win.maplibregl)), { once: true });
      existing.addEventListener?.(
        "error",
        () => {
          _mapLibreVendorPromise = null;
          resolve(false);
        },
        { once: true }
      );
      return;
    }

    const script = doc.createElement("script");
    script.src = vendorSrc;
    script.async = false;
    script.setAttribute?.("data-mc-maplibre-vendor", "1");
    script.addEventListener?.("load", () => resolve(Boolean(win.maplibregl)), { once: true });
    script.addEventListener?.(
      "error",
      () => {
        _mapLibreVendorPromise = null;
        resolve(false);
      },
      { once: true }
    );
    const parent = doc.head || doc.body || doc.documentElement;
    if (parent && typeof parent.appendChild === "function") {
      parent.appendChild(script);
    } else {
      _mapLibreVendorPromise = null;
      resolve(false);
    }
  });
  return _mapLibreVendorPromise;
}

export const RENDER_TIER_META = Object.freeze({
  auto: Object.freeze({ id: "auto", label: "自动匹配", shortLabel: "自动", desc: "按设备 GPU 与内存自动选择最佳档位" }),
  full: Object.freeze({ id: "full", label: "完整 3D 地球", shortLabel: "3D 地球", desc: "立体地球、建筑与光影氛围" }),
  flat: Object.freeze({ id: "flat", label: "轻量平面地图", shortLabel: "轻量平面", desc: "流畅 2D 平面地图，省电低显存" }),
  text: Object.freeze({ id: "text", label: "纯文字陪伴", shortLabel: "纯文字", desc: "零地图引擎依赖，极速低耗查看陪伴动态" }),
});

export function normalizeRenderTier(raw, fallback = "auto") {
  const clean = String(raw ?? "").trim().toLowerCase();
  if (VALID_RENDER_TIERS.includes(clean)) return clean;
  if (clean === "lite" || clean === "2d" || clean === "canvas") return "flat";
  if (clean === "3d" || clean === "globe" || clean === "high") return "full";
  if (clean === "plain" || clean === "chat" || clean === "minimal") return "text";
  return VALID_RENDER_TIERS.includes(fallback) ? fallback : "auto";
}

export function getLocalRenderTierOverride() {
  const raw = safeStorageGet(RENDER_TIER_STORAGE_KEY, "");
  const norm = normalizeRenderTier(raw, "");
  return CONCRETE_RENDER_TIERS.includes(norm) ? norm : "";
}

export function setLocalRenderTierOverride(tier) {
  const norm = normalizeRenderTier(tier, "auto");
  if (CONCRETE_RENDER_TIERS.includes(norm)) {
    safeStorageSet(RENDER_TIER_STORAGE_KEY, norm);
    return norm;
  }
  safeStorageRemove(RENDER_TIER_STORAGE_KEY);
  return "auto";
}

export function probeClientRenderCapabilities(win = typeof window !== "undefined" ? window : null) {
  const caps = {
    webgl2: false,
    webgl1: false,
    gpuRenderer: "",
    gpuTier: "unknown",
    deviceMemoryGb: null,
    hardwareConcurrency: null,
    saveData: false,
    reducedMotion: false,
  };
  if (!win) return caps;

  try {
    const nav = win.navigator || {};
    if (Number.isFinite(Number(nav.deviceMemory)) && Number(nav.deviceMemory) > 0) {
      caps.deviceMemoryGb = Number(nav.deviceMemory);
    }
    if (Number.isFinite(Number(nav.hardwareConcurrency)) && Number(nav.hardwareConcurrency) > 0) {
      caps.hardwareConcurrency = Math.floor(Number(nav.hardwareConcurrency));
    }
    caps.saveData = Boolean(nav.connection?.saveData);
    caps.reducedMotion = Boolean(win.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  } catch (_) {}

  try {
    const probed = probeWebGLSupportCached({ win });
    caps.webgl2 = Boolean(probed.webgl2);
    caps.webgl1 = Boolean(probed.webgl);
    if (probed.webgl) {
      caps.gpuRenderer = probed.renderer || "";
      caps.gpuTier = classifyClientGpuTierFast(caps.gpuRenderer);
    }
  } catch (_) {}

  return caps;
}

export function resolveClientRenderTier({
  search = null,
  configRenderTier = "auto",
  tuningRenderTier = "",
  litePerformanceMode = false,
  capabilities = null,
  win = typeof window !== "undefined" ? window : null,
} = {}) {
  const rawSearch = search !== null ? String(search || "") : String(win?.location?.search || "");

  let queryTier = "";
  let embedMode = "";
  try {
    const sp = new URLSearchParams(rawSearch);
    const t = sp.get("tier") || sp.get("render_tier") || "";
    if (t) queryTier = normalizeRenderTier(t, "");
    embedMode = String(sp.get("embed") || "").trim().toLowerCase();
  } catch (_) {}

  // Explicit concrete tiers skip WebGL canvas probing completely
  if (CONCRETE_RENDER_TIERS.includes(queryTier)) {
    return { requestedTier: queryTier, resolvedTier: queryTier, source: "query", reason: "url_param", capabilities: capabilities || null };
  }
  if (embedMode === "text") {
    return { requestedTier: "text", resolvedTier: "text", source: "query_embed", reason: "embed_text", capabilities: capabilities || null };
  }

  const sessionNorm = normalizeRenderTier(arguments[0]?.sessionOverride, "");
  if (CONCRETE_RENDER_TIERS.includes(sessionNorm)) {
    return { requestedTier: sessionNorm, resolvedTier: sessionNorm, source: "session_override", reason: "session_override", capabilities: capabilities || null };
  }

  const storedTier = getLocalRenderTierOverride();
  if (CONCRETE_RENDER_TIERS.includes(storedTier)) {
    return { requestedTier: storedTier, resolvedTier: storedTier, source: "storage", reason: "user_override", capabilities: capabilities || null };
  }

  const tuningNorm = normalizeRenderTier(tuningRenderTier, "");
  if (CONCRETE_RENDER_TIERS.includes(tuningNorm)) {
    return { requestedTier: tuningNorm, resolvedTier: tuningNorm, source: "tuning", reason: "server_tuning", capabilities: capabilities || null };
  }

  const cfgNorm = normalizeRenderTier(configRenderTier, "auto");
  if (CONCRETE_RENDER_TIERS.includes(cfgNorm)) {
    return { requestedTier: cfgNorm, resolvedTier: cfgNorm, source: "config", reason: "server_config", capabilities: capabilities || null };
  }

  // Automatic capability resolution: Real 3D Earth whenever WebGL is available;
  // graceful Pure-Text Companion Card ONLY when device genuinely has ZERO WebGL.
  const caps = capabilities || probeClientRenderCapabilities(win);
  if (!caps.webgl2 && !caps.webgl1) {
    return { requestedTier: "auto", resolvedTier: "text", source: "hardware_probe", reason: "no_webgl", capabilities: caps };
  }
  void litePerformanceMode;
  return {
    requestedTier: "auto",
    resolvedTier: "full",
    source: "hardware_probe",
    reason: caps.webgl2 ? "webgl2_capable" : "webgl1_capable",
    capabilities: caps,
  };
}

/**
 * 帧率遥测采样器（零自动降级）：保留接口兼容，永不因 <30fps 或 webglcontextlost 强制切换档位。
 */
export function createRenderTierWatchdog({
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null,
  getActiveTier = () => "full",
} = {}) {
  let active = false;
  let recentFps = [];
  let lastMedianFps = null;

  const recordSample = (fps, elapsedMs = 1000) => {
    const val = Number(fps);
    const dt = Math.max(0, Number(elapsedMs) || 0);
    if (!Number.isFinite(val) || dt <= 0) return false;
    recentFps.push(val);
    if (recentFps.length > 8) recentFps.shift();
    const sorted = [...recentFps].sort((a, b) => a - b);
    lastMedianFps = Math.round(sorted[Math.floor(sorted.length / 2)] || val);
    return false;
  };

  void win;
  void doc;
  void getActiveTier;

  return {
    start() { active = true; },
    stop() { active = false; },
    recordSample,
    get isActive() { return active; },
    get lastMedianFps() { return lastMedianFps; },
    get hasSteppedDown() { return false; },
  };
}

function applyTierDomAttrs(resolvedTier, requestedTier) {
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.dataset.renderTier = resolvedTier;
    document.documentElement.dataset.requestedRenderTier = requestedTier;
  }
}

export function attachRenderTierLifecycle(app, store, apiClient) {
  app._activeRenderTier = "full";
  app._requestedRenderTier = "auto";
  app._sessionTierOverride = "";
  app._mapEngineBooted = false;
  app._renderTierWatchdog = null;
  app.textCompanionPanel = null;
  let _textPanelPromise = null;
  let _switchSeq = 0;
  let _switchChain = Promise.resolve();

  const ensureTextPanel = async () => {
    if (app.textCompanionPanel) return app.textCompanionPanel;
    if (!_textPanelPromise) {
      _textPanelPromise = import("./text-companion-panel.js?v=1.1.0")
        .then(({ TextCompanionPanel }) => {
          app.textCompanionPanel = new TextCompanionPanel(app, {
            store,
            apiClient,
            onSwitchTier: (tier) => app.switchRenderTier(tier),
          });
          return app.textCompanionPanel;
        })
        .catch((err) => {
          _textPanelPromise = null;
          throw err;
        });
    }
    return _textPanelPromise;
  };

  app.isTextRenderTier = () => app._activeRenderTier === "text";

  app.resolveAndInitRenderTier = async (bootstrapData = null) => {
    const cfg = store.state.config || bootstrapData?.config || {};
    const resolution = resolveClientRenderTier({
      configRenderTier: cfg.render_tier || "auto",
      tuningRenderTier: bootstrapData?.performance_tuning?.render_tier || "",
      litePerformanceMode: Boolean(cfg.lite_performance_mode),
    });
    app._explicitTier = ["query", "query_embed", "session_override", "storage"].includes(resolution.source);
    app._requestedRenderTier = resolution.requestedTier;
    app._activeRenderTier = resolution.resolvedTier;
    applyTierDomAttrs(resolution.resolvedTier, resolution.requestedTier);
    if (store.state.renderTier !== resolution.resolvedTier || store.state.requestedRenderTier !== resolution.requestedTier) {
      store.set({ renderTier: resolution.resolvedTier, requestedRenderTier: resolution.requestedTier }, "render_tier_boot");
    }

    if (resolution.resolvedTier === "text") {
      app._renderTierWatchdog?.stop?.();
      const panel = await ensureTextPanel();
      panel.mount(document.getElementById("map-layer-world"));
      panel.syncState(store.state);
      panel.refreshSummary().catch(() => {});
      return resolution;
    }

    app.textCompanionPanel?.unmount?.();
    await Promise.all([
      ensureMapLibreVendorLoaded(),
      !app.mapEngine && typeof app.ensureMapEngine === "function" ? app.ensureMapEngine() : Promise.resolve(),
    ]);
    await app.mapEngine?.init?.(store.state, { renderTier: resolution.resolvedTier });
    app._mapEngineBooted = true;
    return resolution;
  };

  app.switchRenderTier = (nextTier, { persistLocal = true, toastMessage = "", fromPlan = false } = {}) => {
    if (!fromPlan) app._explicitTier = normalizeRenderTier(nextTier, "auto") !== "auto";
    const seq = ++_switchSeq;
    const runSwitch = async () => {
      if (seq !== _switchSeq) {
        return { requestedTier: app._requestedRenderTier, resolvedTier: app._activeRenderTier, superseded: true };
      }
      const requested = normalizeRenderTier(nextTier, "auto");
      if (persistLocal) {
        app._sessionTierOverride = "";
        setLocalRenderTierOverride(requested);
      } else {
        app._sessionTierOverride = requested === "auto" ? "" : requested;
      }
      const cfg = store.state.config || {};
      const resolution = resolveClientRenderTier({
        search: "",
        sessionOverride: app._sessionTierOverride,
        configRenderTier: requested === "auto" ? cfg.render_tier || "auto" : requested,
        litePerformanceMode: Boolean(cfg.lite_performance_mode),
      });
      if (seq !== _switchSeq) return { ...resolution, superseded: true };
      const prevTier = app._activeRenderTier;
      app._requestedRenderTier = requested;
      app._activeRenderTier = resolution.resolvedTier;
      applyTierDomAttrs(resolution.resolvedTier, requested);
      store.set({ renderTier: resolution.resolvedTier, requestedRenderTier: requested }, "render_tier_switch");

      if (resolution.resolvedTier === "text") {
        app._renderTierWatchdog?.stop?.();
        if (app.mapEngine) {
          app.mapEngine.setRenderTier?.("text");
          app.mapEngine._offlineRecovery?.exitOfflineFallback?.();
          app.mapEngine._webglRecovery?.suspend?.();
          try { app.mapEngine.tier0?.stop?.(); } catch (_) {}
          try { app.mapEngine._stopArcPulseLoop?.(); } catch (_) {}
          try { app.mapEngine._destroyCesiumViewer?.(); } catch (_) {}
          if (app.mapEngine._solarTimer) {
            clearInterval(app.mapEngine._solarTimer);
            app.mapEngine._solarTimer = null;
          }
          app.mapEngine._webglPaused = true;
          try {
            const w = await import("./webgl-recovery.js?v=1.1.0");
            if (seq !== _switchSeq) return { ...resolution, superseded: true };
            const pose = w.snapshotCameraPose?.(app.mapEngine.mlMap);
            if (pose) app.mapEngine._pendingRebuildCameraPose = pose;
            w.pauseEngineGlActivity?.(app.mapEngine);
            w.trimEngineGpuCache?.(app.mapEngine);
            if (app.mapEngine._teardownMapLibreForRebuild) app.mapEngine._teardownMapLibreForRebuild();
            else w.teardownMapLibreInstance?.(app.mapEngine);
          } catch (_) {}
          app._mapEngineBooted = false;
        }
        if (seq !== _switchSeq) return { ...resolution, superseded: true };
        const panel = await ensureTextPanel();
        if (seq !== _switchSeq) return { ...resolution, superseded: true };
        panel.mount(document.getElementById("map-layer-world"));
        panel.syncState(store.state);
        panel.refreshSummary().catch(() => {});
      } else {
        app.textCompanionPanel?.unmount?.();
        if (app.mapEngine?._webglPaused) {
          app.mapEngine._webglPaused = false;
          try {
            const w = await import("./webgl-recovery.js?v=1.1.0");
            if (seq !== _switchSeq) return { ...resolution, superseded: true };
            w.resumeEngineGlActivity?.(app.mapEngine);
          } catch (_) {}
        }
        if (prevTier === "text" || (!app._mapEngineBooted && !app.mapEngine?.mlMap && !app.mapEngine?.initialized)) {
          await Promise.all([
            ensureMapLibreVendorLoaded(),
            !app.mapEngine && typeof app.ensureMapEngine === "function" ? app.ensureMapEngine() : Promise.resolve(),
          ]);
          if (seq !== _switchSeq) return { ...resolution, superseded: true };
          await app.mapEngine?.init?.(store.state, { renderTier: resolution.resolvedTier });
          if (seq !== _switchSeq) return { ...resolution, superseded: true };
          app._mapEngineBooted = true;
        } else {
          app.mapEngine?.setRenderTier?.(resolution.resolvedTier);
          app.mapEngine?.updateState?.(store.state, "render_tier_switch");
          app.mapEngine?.resize?.();
        }
        if (resolution.resolvedTier === "full") app._renderTierWatchdog?.start?.();
        else app._renderTierWatchdog?.stop?.();
      }

      const msg = toastMessage || `已切换至「${RENDER_TIER_META[resolution.resolvedTier]?.label || resolution.resolvedTier}」模式`;
      app.ui?.toast?.(msg, "info", 3800);
      return resolution;
    };
    const nextRun = _switchChain.then(runSwitch, runSwitch);
    _switchChain = nextRun.catch(() => {});
    return nextRun;
  };

  app.applyRenderTierFromPlan = (plan) => {
    if (!plan || !plan.render_tier) return;
    if (app._explicitTier || getLocalRenderTierOverride()) return;
    const explicit = normalizeRenderTier(plan.render_tier, "auto");
    if (CONCRETE_RENDER_TIERS.includes(explicit) && explicit !== app._activeRenderTier) {
      app.switchRenderTier(explicit, { persistLocal: false, fromPlan: true });
    }
  };
}
