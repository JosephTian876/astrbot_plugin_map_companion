/**
 * 陪伴地图 · 底图偏好单一真相源、401/403 刷新重试与非永久离线地球自愈内核
 * (map-resilience.js)
 * ----------------------------------------------------------------------------
 * - 零裸本地存储、零外部 CDN、100% 沙盒 iframe 安全、纯函数可单测。
 * - 负责：
 *   1. 初始化底图优先级：`URL ?layer=` > 服务端 `ui_prefs.map_layer_mode` > 本地缓存 > `config.default_map_style` > `config.map_layer_mode`。
 *   2. 401/403 瓦片鉴权错误识别：优先触发 `CompanionAndroidBridge.requestSessionRefresh()` + 退避重试，绝不计入离线降级计数。
 *   3. 断网降级非永久锁死：左下角比例尺旁温润重连胶囊「离线地球 · 点此重连」+ `online` 事件 / 30s 指数退避自动探活恢复。
 */

import {
  VALID_MAP_LAYER_MODES,
  normalizeClientMapLayerMode,
  readLayerModeFromSearch,
  resolveInitialMapLayerMode,
} from "./map-layer-prefs.js";

export {
  VALID_MAP_LAYER_MODES,
  normalizeClientMapLayerMode,
  readLayerModeFromSearch,
  resolveInitialMapLayerMode,
};

export const MAP_LAYER_SWITCH_TOASTS = Object.freeze({
  satellite: "已切换至真实卫星地球 + 3D 山体地形",
  sentinel2: "已切换至开源无云卫星 (EOX Sentinel-2 · CC-BY-4.0)",
  vector3d: "已切换至 3D 矢量立体建筑地图",
  classic: "已切换至经典政区地球",
  night: "已切换至 NASA VIIRS 黑大理石实景夜景地球",
});

const OFFLINE_PILL_ID = "mc-offline-reconnect-pill";

export function extractMapErrorStatus(ev) {
  const err = ev?.error || ev;
  const direct = Number(err?.status ?? err?.statusCode);
  if (Number.isFinite(direct) && direct >= 100 && direct <= 599) return Math.floor(direct);
  const msg = String(err?.message || "");
  const m = msg.match(/\b(401|403|404|408|429|500|502|503|504)\b/);
  return m ? Number(m[1]) : 0;
}

export function isAuthTileError(ev) {
  const code = extractMapErrorStatus(ev);
  return code === 401 || code === 403;
}

export function createDebouncedServerLayerSync(apiClient, { delayMs = 280, schedule = (fn, ms) => setTimeout(fn, ms), cancel = (id) => clearTimeout(id) } = {}) {
  let timer = null;
  let lastQueued = "";
  return {
    push(layerMode) {
      const clean = normalizeClientMapLayerMode(layerMode, null);
      if (!clean || typeof apiClient?.updateUiPrefs !== "function") return false;
      lastQueued = clean;
      if (timer !== null) { try { cancel(timer); } catch (_) {} timer = null; }
      timer = schedule(() => {
        timer = null;
        const mode = lastQueued;
        if (!mode) return;
        Promise.resolve(apiClient.updateUiPrefs({ map_layer_mode: mode })).catch(() => {});
      }, delayMs);
      return true;
    },
    cancel() {
      if (timer !== null) { try { cancel(timer); } catch (_) {} timer = null; }
    },
  };
}

export function createOfflineRecoveryController(
  engine,
  {
    apiClient = null,
    win = typeof window !== "undefined" ? window : null,
    doc = typeof document !== "undefined" ? document : null,
    schedule = (fn, ms) => setTimeout(fn, ms),
    cancel = (id) => clearTimeout(id),
    probeIntervalMs = 30000,
    maxAutoProbes = 3,
    authRefreshThrottleMs = 12000,
    maxConsecutiveAuthRefreshes = 3,
    probeUpstream = null,
    now = () => Date.now(),
  } = {}
) {
  let active = false;
  let inFlight = false;
  let preferredMode = "vector3d";
  let probeTimer = null;
  let probeAttempt = 0;
  let consecutiveFallbacks = 0;
  let awaitingTileConfirm = false;
  let autoProbeExhausted = false;
  let lastAuthRefreshAt = 0;
  let consecutiveAuthRefreshes = 0;
  let authCircuitOpen = false;
  let authNoticeShown = false;
  let onlineListener = null;
  let pillEl = null;
  let unsubAuth = null;
  let attemptId = 0;

  const clearProbeTimer = () => {
    if (probeTimer !== null) {
      try { cancel(probeTimer); } catch (_) {}
      probeTimer = null;
    }
  };

  const removeOnlineListener = () => {
    if (onlineListener && win && typeof win.removeEventListener === "function") {
      try { win.removeEventListener("online", onlineListener); } catch (_) {}
    }
    onlineListener = null;
  };

  const setPillBusy = (busy, labelOverride = "") => {
    if (!pillEl) return;
    pillEl.disabled = Boolean(busy);
    pillEl.classList?.toggle?.("is-retrying", Boolean(busy));
    const lbl = pillEl.querySelector?.(".mc-offline-pill-label");
    if (lbl) lbl.textContent = labelOverride || (busy ? "正在重连在线地球…" : "离线地球 · 点此重连");
  };

  const mountPill = () => {
    if (!doc || typeof doc.createElement !== "function") return null;
    const existing = doc.getElementById?.(OFFLINE_PILL_ID);
    const mobileHost = doc.getElementById?.("mc-mobile-bottom-left") || doc.getElementById?.("mc-mobile-bottom-chrome");
    const worldHost = doc.getElementById?.("map-layer-world");
    const mobile = doc.documentElement?.classList?.contains("mc-mobile-ui") ?? Boolean(mobileHost);
    const host = (mobile && mobileHost) || worldHost || doc.body;
    if (!host) return null;

    if (existing) {
      pillEl = existing;
      if (existing.parentElement !== host && typeof host.appendChild === "function") {
        host.appendChild(existing);
      }
      if (existing.hidden) setPillBusy(false);
      existing.hidden = false;
      return existing;
    }

    const btn = doc.createElement("button");
    btn.type = "button";
    btn.id = OFFLINE_PILL_ID;
    btn.className = "mc-offline-reconnect-pill";
    btn.type = "button";
    btn.setAttribute("aria-live", "polite");
    btn.title = "点击重新连接在线 3D / 卫星地球";
    const dot = doc.createElement("span");
    dot.className = "mc-offline-pill-dot";
    dot.setAttribute("aria-hidden", "true");
    const lbl = doc.createElement("span");
    lbl.className = "mc-offline-pill-label";
    lbl.textContent = "离线地球 · 点此重连";
    btn.append(dot, lbl);
    btn.addEventListener("click", (ev) => {
      ev?.stopPropagation?.();
      void attemptOnlineRecovery({ trigger: "manual" });
    });
    if (typeof host.appendChild === "function") host.appendChild(btn);
    pillEl = btn;
    return btn;
  };

  const hidePill = () => {
    const el = pillEl || doc?.getElementById?.(OFFLINE_PILL_ID);
    if (el) {
      el.hidden = true;
      el.disabled = false;
      el.classList?.remove?.("is-retrying");
    }
  };

  const scheduleNextProbe = () => {
    clearProbeTimer();
    if (!active) return;
    if (autoProbeExhausted || probeAttempt >= maxAutoProbes) {
      autoProbeExhausted = true;
      return;
    }
    const delay = Math.min(probeIntervalMs * 4, probeIntervalMs * Math.pow(2, Math.min(probeAttempt, 2)));
    probeTimer = schedule(() => {
      probeTimer = null;
      if (!active) return;
      if (doc?.hidden || engine?._viewHidden) {
        scheduleNextProbe();
        return;
      }
      probeAttempt += 1;
      void attemptOnlineRecovery({ trigger: "probe" });
    }, delay);
  };

  const defaultUpstreamProbe = async (targetMode) => {
    if (!apiClient || typeof fetch !== "function" || apiClient.isDashboardHost) return true;
    const mode = normalizeClientMapLayerMode(targetMode, "vector3d");
    let probeUrl = "";
    // The active viewport provides its own connectivity signal for street maps.
    if (mode === "vector3d" || mode === "classic") return true;
    {
      const providerMap = {
        satellite: "esri_satellite",
        sentinel2: "eox_sentinel2",
        night: "nasa_black_marble",
      };
      const prov = providerMap[mode] || "esri_satellite";
      const tpl = typeof apiClient.getTileUrlTemplate === "function" ? apiClient.getTileUrlTemplate(prov) : "";
      probeUrl = tpl ? tpl.replace("{z}", "0").replace("{x}", "0").replace("{y}", "0") : "";
    }
    if (!probeUrl) return true;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const tid = ctrl ? setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, 5000) : null;
    try {
      const resp = await fetch(probeUrl, {
        method: "GET",
        credentials: "same-origin",
        ...(ctrl ? { signal: ctrl.signal } : {}),
      });
      return Boolean(resp && resp.ok);
    } catch (_) {
      return false;
    } finally {
      if (tid !== null) clearTimeout(tid);
    }
  };

  const probeConnectivity = async ({ trigger = "manual", targetMode = preferredMode } = {}) => {
    if (typeof apiClient?.get === "function") {
      try {
        await apiClient.get("health", {}, { timeoutMs: 5000 });
      } catch (_) {
        return false;
      }
    }
    if (trigger === "probe") {
      const upstreamFn = typeof probeUpstream === "function" ? probeUpstream : defaultUpstreamProbe;
      try {
        const upOk = await upstreamFn(targetMode);
        if (!upOk) return false;
      } catch (_) {
        return false;
      }
    }
    return true;
  };

  const exitOfflineFallback = ({ resetBackoff = true } = {}) => {
    attemptId++;
    active = false;
    inFlight = false;
    clearProbeTimer();
    removeOnlineListener();
    hidePill();
    if (resetBackoff) {
      probeAttempt = 0;
      consecutiveFallbacks = 0;
      awaitingTileConfirm = false;
      autoProbeExhausted = false;
    }
  };

  const notifyOnlineTileLoaded = () => {
    awaitingTileConfirm = false;
    probeAttempt = 0;
    consecutiveFallbacks = 0;
    autoProbeExhausted = false;
    consecutiveAuthRefreshes = 0;
    authCircuitOpen = false;
    authNoticeShown = false;
  };

  const attemptOnlineRecovery = async ({ trigger = "manual" } = {}) => {
    if (inFlight || engine?.renderTier === "text" || engine?._viewHidden) return false;
    const current = ++attemptId;
    const isOfflineTier = Boolean(engine?._offlineGlobeActive || engine?.activeTier === "tier0_offline");
    if (trigger !== "manual" && (!active || !isOfflineTier || engine?.state?.config?.offline_auto_fallback === false)) return false;
    if (trigger === "manual") {
      autoProbeExhausted = false;
      authCircuitOpen = false;
      consecutiveAuthRefreshes = 0;
      authNoticeShown = false;
    }
    inFlight = true;
    setPillBusy(true);
    try {
      const targetMode = normalizeClientMapLayerMode(active ? preferredMode : engine?.currentLayerMode, "vector3d");
      const healthy = await probeConnectivity({ trigger, targetMode });
      if (current !== attemptId || engine?.renderTier === "text") return false;
      if (!healthy) {
        setPillBusy(false, trigger === "manual" ? "暂未连上 · 点此重试" : "");
        if (active) scheduleNextProbe();
        return false;
      }
      engine._tileErrorCount = 0;
      engine._tileRetry?.resetAttempts?.();
      const restored = await engine.setMapLayerMode?.(targetMode, {
        silent: true,
        persistServer: false,
        recovering: true,
      });
      if (current !== attemptId || engine?.renderTier === "text") return false;
      const stillOffline = Boolean(
        restored === false ||
        engine?._offlineGlobeActive ||
        engine?.activeTier === "tier0_offline"
      );
      if (stillOffline) {
        mountPill();
        setPillBusy(false, trigger === "manual" ? "暂未连上 · 点此重试" : "");
        if (active) scheduleNextProbe();
        return false;
      }
      const confirmed = Boolean(engine._basemap?.ready);
      awaitingTileConfirm = !confirmed && trigger !== "manual";
      exitOfflineFallback({ resetBackoff: confirmed || trigger === "manual" });
      if (confirmed && !engine._viewHidden) {
        engine.callbacks?.onToast?.("已重新载入在线地图", "info", 3200);
      }
      return true;
    } catch (_) {
      if (current !== attemptId || engine?.renderTier === "text") return false;
      mountPill();
      setPillBusy(false, trigger === "manual" ? "暂未连上 · 点此重试" : "");
      if (active) scheduleNextProbe();
      return false;
    } finally {
      if (current === attemptId) inFlight = false;
    }
  };

  const enterAutoOfflineFallback = (layerMode = null) => {
    preferredMode = normalizeClientMapLayerMode(layerMode || engine?.currentLayerMode, "vector3d");
    if (engine?.renderTier === "text" || engine?.state?.config?.offline_auto_fallback === false) return;
    active = true;
    if (awaitingTileConfirm) {
      consecutiveFallbacks += 1;
      probeAttempt = Math.max(probeAttempt, consecutiveFallbacks);
      awaitingTileConfirm = false;
    } else if (consecutiveFallbacks === 0) {
      probeAttempt = 0;
      autoProbeExhausted = false;
    }
    if (probeAttempt >= maxAutoProbes) {
      autoProbeExhausted = true;
    }
    mountPill();
    if (!onlineListener && win && typeof win.addEventListener === "function") {
      onlineListener = () => {
        if (!active) return;
        probeAttempt = 0;
        consecutiveFallbacks = 0;
        autoProbeExhausted = false;
        void attemptOnlineRecovery({ trigger: "online" });
      };
      win.addEventListener("online", onlineListener);
    }
    scheduleNextProbe();
  };

  const handleAuthError = (ev) => {
    if (authCircuitOpen) {
      return { handled: true, refreshed: false, retried: false, circuitOpen: true };
    }
    if ((typeof navigator !== "undefined" && navigator.onLine === false) || doc?.hidden) {
      return { handled: true, refreshed: false, retried: false, circuitOpen: false, deferred: true };
    }
    const ts = now();
    const sharedLast = Math.max(lastAuthRefreshAt, Number(apiClient?._lastAuthRefreshAt) || 0);
    let refreshed = false;
    if (ts - sharedLast >= authRefreshThrottleMs) {
      if (consecutiveAuthRefreshes >= maxConsecutiveAuthRefreshes) {
        authCircuitOpen = true;
        apiClient?.tripStandaloneAuthCircuit?.("tile_401", { doc });
        if (!authNoticeShown) {
          authNoticeShown = true;
          engine?.callbacks?.onToast?.("登录凭证已过期，请返回重进地图或重新登录后重试", "warn", 5000);
        }
        return { handled: true, refreshed: false, retried: false, circuitOpen: true };
      }
      lastAuthRefreshAt = ts;
      const fn = win?.CompanionAndroidBridge?.requestSessionRefresh;
      const ch = win?.CompanionAndroidChannel?.postMessage;
      if (typeof ch === "function") {
        try {
          ch.call(win.CompanionAndroidChannel, JSON.stringify({ action: "auth_expired", reason: "tile_401" }));
          if (apiClient && typeof apiClient === "object") apiClient._lastAuthRefreshAt = ts;
          refreshed = true;
        } catch (_) {}
      }
      if (!refreshed && typeof fn === "function") {
        try {
          fn.call(win.CompanionAndroidBridge);
          if (apiClient && typeof apiClient === "object") apiClient._lastAuthRefreshAt = ts;
          refreshed = true;
        } catch (_) {}
      }
      if (!refreshed && typeof apiClient?._notifyAndroidSessionRefresh === "function") {
        try { refreshed = Boolean(apiClient._notifyAndroidSessionRefresh()); } catch (_) {}
      }
      consecutiveAuthRefreshes += 1;
      const isAndroidEnv = Boolean(ch || fn || doc?.documentElement?.dataset?.embed === "android");
      if (!refreshed && (!isAndroidEnv || consecutiveAuthRefreshes >= maxConsecutiveAuthRefreshes)) {
        authCircuitOpen = true;
        apiClient?.tripStandaloneAuthCircuit?.("tile_401", { doc });
        if (!authNoticeShown) {
          authNoticeShown = true;
          engine?.callbacks?.onToast?.("登录凭证已过期，请返回重进地图或重新登录后重试", "warn", 5000);
        }
        return { handled: true, refreshed: false, retried: false, circuitOpen: true };
      }
    }
    const retried = !authCircuitOpen && Boolean(engine?._tileRetry?.scheduleAuthRetry?.(ev));
    return { handled: true, refreshed, retried, circuitOpen: authCircuitOpen };
  };

  if (typeof apiClient?.onAuthRefreshed === "function") {
    unsubAuth = apiClient.onAuthRefreshed(() => {
      consecutiveAuthRefreshes = 0;
      authCircuitOpen = false;
      authNoticeShown = false;
      if (engine) engine._tileErrorCount = 0;
      engine?._tileRetry?.healVisibleErroredTiles?.({ authRefreshed: true });
      if (active) void attemptOnlineRecovery({ trigger: "auth_refresh" });
    });
  }

  return {
    get isOfflineFallbackActive() { return active; },
    get preferredLayerMode() { return preferredMode; },
    get probeAttemptCount() { return probeAttempt; },
    get autoProbeExhausted() { return autoProbeExhausted; },
    get authCircuitOpen() { return authCircuitOpen; },
    get consecutiveAuthRefreshes() { return consecutiveAuthRefreshes; },
    handleAuthError,
    notifyOnlineTileLoaded,
    enterAutoOfflineFallback,
    exitOfflineFallback,
    attemptOnlineRecovery,
    syncPillHost() { if (active) mountPill(); },
    destroy() {
      exitOfflineFallback({ resetBackoff: true });
      if (typeof unsubAuth === "function") { try { unsubAuth(); } catch (_) {} unsubAuth = null; }
      const el = pillEl || doc?.getElementById?.(OFFLINE_PILL_ID);
      if (el) { try { el.remove(); } catch (_) {} }
      pillEl = null;
    },
  };
}
