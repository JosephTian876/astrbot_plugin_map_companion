/**
 * 陪伴地图 · 3D 地球 WebGL 上下文原地恢复状态机、移动端 GPU 预算与生命周期钩子
 * (webgl-recovery.js)
 * ----------------------------------------------------------------------------
 * 1. `detectMobileGpuBudget`: 统一识别移动端 / Android WebView 并给出防 OOM 显存预算
 *    （限幅 DPR、关闭 MSAA、降低瓦片缓存与并发、跳过重复 hillshade DEM、减半自定义球面网格）。
 * 2. `createWebglRecoveryStateMachine`: 可重入 `webglcontextlost -> webglcontextrestored`
 *    原地恢复 + 5 秒可见态重建看门狗（30s 内最多重建 3 次，超限仅显示非破坏性手动重试条，
 *    绝不自动降级为 2D 网格画布或 flat 档）。
 * 3. `installWindowWebglHooks`: 暴露 `window.__MC_PAUSE_WEBGL__` / `__MC_RESUME_WEBGL__` /
 *    `__MC_TRIM_GPU_CACHE__` 供 Android WebView 切后台与 `onTrimMemory` 安全调用。
 */

import { probeWebGLSupportCached } from "./webgl-probe.js";

const MANUAL_RELOAD_BANNER_ID = "mc-earth-reload-banner";

export function isMapStyleAlive(map) {
  if (!map) return false;
  if ("style" in map && !map.style) return false;
  if (typeof map.getStyle === "function") {
    try {
      if (map.getStyle() === null) return false;
    } catch (_) {
      return false;
    }
  }
  return true;
}

export function detectMobileGpuBudget({
  isFlat = false,
  isLite = false,
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null,
  webgl2 = null,
} = {}) {
  let isAndroidEmbed = false;
  let isMobileClass = false;
  let narrowViewport = false;
  let coarsePointer = false;
  let deviceMemoryGb = null;
  let hostDpr = 1;

  try {
    const search = String(win?.location?.search || "");
    isAndroidEmbed =
      doc?.documentElement?.dataset?.embed === "android" ||
      Boolean(doc?.documentElement?.classList?.contains?.("mc-embed-android")) ||
      /[?&]embed=android(?:&|$)/i.test(search);
    isMobileClass = Boolean(doc?.documentElement?.classList?.contains?.("mc-mobile-ui"));
    const w = Number(win?.innerWidth);
    narrowViewport = Number.isFinite(w) && w > 0 && w <= 768;
    coarsePointer = Boolean(win?.matchMedia?.("(pointer: coarse)")?.matches);
    const dm = Number(win?.navigator?.deviceMemory);
    if (Number.isFinite(dm) && dm > 0) deviceMemoryGb = dm;
    const rawDpr = Number(win?.devicePixelRatio);
    if (Number.isFinite(rawDpr) && rawDpr > 0) hostDpr = rawDpr;
  } catch (_) {}

  const isMobile = Boolean(isAndroidEmbed || isMobileClass || narrowViewport || coarsePointer);
  const lowMemory = deviceMemoryGb !== null && deviceMemoryGb <= 4;
  const highMemory = deviceMemoryGb !== null && deviceMemoryGb >= 6;
  const needsWebgl2Check = Boolean(isMobile && !lowMemory && deviceMemoryGb === null && hostDpr >= 2);
  const hasWebgl2 =
    typeof webgl2 === "boolean"
      ? webgl2
      : !needsWebgl2Check
        ? true
        : win?.__MC_SIMULATE_NO_WEBGL__
          ? false
          : doc
            ? Boolean(probeWebGLSupportCached().webgl2)
            : true;
  const modernMobile = Boolean(
    isMobile && !lowMemory && (highMemory || (deviceMemoryGb === null && hostDpr >= 2 && hasWebgl2))
  );

  let pixelRatio = Math.min(2, hostDpr);
  if (isFlat) pixelRatio = 1;
  else if (isMobile) pixelRatio = Math.min(modernMobile ? 2.0 : 1.5, hostDpr);
  else if (isLite) pixelRatio = Math.min(1.25, hostDpr);

  let maxTileCacheSize = isLite ? 256 : 512;
  if (isFlat) maxTileCacheSize = isMobile ? 96 : 192;
  else if (isMobile) maxTileCacheSize = modernMobile ? 192 : lowMemory ? 96 : 128;

  return {
    isMobile,
    isAndroidEmbed,
    deviceMemoryGb,
    lowMemory,
    modernMobile,
    pixelRatio,
    antialias: !isFlat && !isMobile,
    powerPreference: isFlat ? "low-power" : isMobile ? "default" : "high-performance",
    maxTileCacheSize,
    maxParallelImageRequests: isMobile ? 8 : isFlat ? 12 : 24,
    skipHillshadeDem: isMobile,
    atmosphereSegments: isMobile ? [48, 96] : [96, 192],
    terminatorSegments: isMobile ? [32, 64] : [64, 128],
    fogSphereSegments: isMobile ? [24, 48] : [40, 80],
  };
}

export function snapshotCameraPose(map) {
  if (!map) return null;
  try {
    const c = map.getCenter?.();
    const lng = Number(c?.lng);
    const lat = Number(c?.lat);
    const zoom = Number(map.getZoom?.());
    const pitch = Number(map.getPitch?.());
    const bearing = Number(map.getBearing?.());
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    return {
      center: [lng, lat],
      zoom: Number.isFinite(zoom) ? zoom : undefined,
      pitch: Number.isFinite(pitch) ? pitch : undefined,
      bearing: Number.isFinite(bearing) ? bearing : undefined,
    };
  } catch (_) {
    return null;
  }
}

export function restoreCameraPose(map, pose) {
  if (!map || !pose || !isMapStyleAlive(map)) return false;
  if (!Array.isArray(pose.center) || pose.center.length < 2) return false;
  const opts = { center: pose.center };
  if (Number.isFinite(pose.zoom)) opts.zoom = pose.zoom;
  if (Number.isFinite(pose.pitch)) opts.pitch = pose.pitch;
  if (Number.isFinite(pose.bearing)) opts.bearing = pose.bearing;
  try {
    if (typeof map.jumpTo === "function") {
      map.jumpTo(opts);
      return true;
    }
  } catch (_) {}
  return false;
}

export function pauseEngineGlActivity(engine) {
  if (!engine) return;
  try { engine.arcs3dLayer?.pause?.(); } catch (_) {}
  try { engine.transitVehiclesLayer?.pause?.(); } catch (_) {}
  try { engine.fogGlLayer?.pause?.(); } catch (_) {}
  if (engine._solarTimer) {
    clearInterval(engine._solarTimer);
    engine._solarTimer = null;
  }
  try { engine.cinematicCam?.stopOrbit?.(); } catch (_) {}
  try { engine.mlControls?.setStarfieldActive?.(false); } catch (_) {}
}

export function resumeEngineGlActivity(engine) {
  if (!engine || engine._webglContextLost || !engine.mlMap) return false;
  try { engine.arcs3dLayer?.resume?.(); } catch (_) {}
  try { engine.transitVehiclesLayer?.resume?.(); } catch (_) {}
  try { engine.fogGlLayer?.resume?.(); } catch (_) {}
  try { engine._startSolarRefreshTimer?.(); } catch (_) {}
  try { engine.mlControls?.syncCameraUi?.(); } catch (_) {}
  if (engine.mlReady && isMapStyleAlive(engine.mlMap)) {
    try { engine.mlMap.resize?.(); } catch (_) {}
    try { engine.mlMap.triggerRepaint?.(); } catch (_) {}
  }
  return true;
}

export function trimEngineGpuCache(engine) {
  const map = engine?.mlMap || null;
  if (!map || engine?._webglContextLost || !isMapStyleAlive(map)) {
    return { ok: true, trimmed: 0 };
  }
  let trimmed = 0;
  const buckets = [map.style?.tileManagers, map.style?.sourceCaches];
  for (const bucket of buckets) {
    if (!bucket || typeof bucket !== "object") continue;
    for (const tm of Object.values(bucket)) {
      if (!tm || typeof tm !== "object") continue;
      if (typeof tm._outOfViewCache?.reset === "function") {
        try { tm._outOfViewCache.reset(); trimmed += 1; } catch (_) {}
      } else if (typeof tm._cache?.reset === "function") {
        try { tm._cache.reset(); trimmed += 1; } catch (_) {}
      }
    }
  }
  return { ok: true, trimmed };
}

export function dismissManualEarthReloadBanner(doc = typeof document !== "undefined" ? document : null) {
  try {
    doc?.getElementById?.(MANUAL_RELOAD_BANNER_ID)?.remove?.();
  } catch (_) {}
}

export function showManualEarthReloadBanner(
  engine,
  { onRetry = null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  if (!doc || typeof doc.createElement !== "function") return null;
  dismissManualEarthReloadBanner(doc);
  const host = doc.getElementById?.("map-layer-world") || doc.body;
  if (!host || typeof host.appendChild !== "function") return null;

  const banner = doc.createElement("div");
  banner.id = MANUAL_RELOAD_BANNER_ID;
  banner.className = "mc-earth-reload-banner";
  banner.setAttribute("role", "alert");

  const msg = doc.createElement("span");
  msg.className = "mc-earth-reload-msg";
  msg.textContent = "3D 地球图形上下文多次重置，请点击重试恢复";

  const btn = doc.createElement("button");
  btn.type = "button";
  btn.id = "btn-mc-earth-reload";
  btn.className = "mc-btn mc-btn-primary mc-btn-sm mc-earth-reload-btn";
  btn.textContent = "重新加载 3D 地球";
  btn.addEventListener("click", (ev) => {
    ev?.stopPropagation?.();
    dismissManualEarthReloadBanner(doc);
    onRetry?.();
  });

  banner.appendChild(msg);
  banner.appendChild(btn);
  host.appendChild(banner);
  engine?.callbacks?.onToast?.("3D 地球图形上下文多次重置，请点击「重新加载 3D 地球」重试", "warn", 5000);
  return banner;
}

export function teardownMapLibreInstance(engine, detachGraticuleFn = null) {
  if (!engine) return;
  if (engine._solarTimer) { clearInterval(engine._solarTimer); engine._solarTimer = null; }
  engine._tilePrefetcher?.cancel?.();
  if (engine._shortcutsCleanup) { engine._shortcutsCleanup(); engine._shortcutsCleanup = null; }
  if (engine._touchGesturesCleanup) { engine._touchGesturesCleanup(); engine._touchGesturesCleanup = null; }
  if (engine._webglLostCleanup) { engine._webglLostCleanup(); engine._webglLostCleanup = null; }
  engine._clearAllMarkers?.();
  engine._clearSearchMarker?.();
  try { detachGraticuleFn?.(engine.mlMap); } catch (_) {}
  engine.mlGraticuleMarkers = [];
  engine.geHud?.destroy?.(); engine.geHud = null;
  engine.mlControls?.destroy?.(); engine.mlControls = null;
  try { engine.fogGlLayer?.dispose?.(); } catch (_) {}
  engine.arcs3dLayer = null; engine.transitVehiclesLayer = null;
  engine.terminatorGlLayer = null; engine.atmosphereGlLayer = null; engine.fogGlLayer = null;
  if (engine.starfieldGlLayer) { try { engine.starfieldGlLayer.destroy?.(); } catch (_) {} engine.starfieldGlLayer = null; }
  if (engine.mlMap) { try { engine.mlMap.remove(); } catch (_) {} engine.mlMap = null; }
  engine.mlReady = false;
}

export function createWebglRecoveryStateMachine(
  engine,
  {
    watchdogMs = 5000,
    rebuildYieldMs = 250,
    maxRebuildsPerWindow = 3,
    rebuildWindowMs = 30000,
    doc = typeof document !== "undefined" ? document : null,
  } = {}
) {
  let watchdogTimer = null;
  let visibilityHandler = null;
  let rebuildTimestamps = [];
  let epoch = 0;
  let destroyed = false;
  let recoveringWorld = null;
  const canRender = () => !destroyed && engine && engine.renderTier !== "text" &&
    !engine._viewHidden && !engine._webglPaused;
  const sameWorld = (world) => !world ||
    (world.role_id === engine.state?.world?.role_id && world.world_id === engine.state?.world?.world_id);
  const rememberWorld = () => {
    const { role_id, world_id } = engine.state?.world || {};
    recoveringWorld = { role_id, world_id };
  };
  const forgetCamera = () => {
    recoveringWorld = null;
    engine._recoveryCameraPose = null;
    engine._pendingRebuildCameraPose = null;
  };

  const getDoc = () => doc || (typeof document !== "undefined" ? document : null);

  const clearWatchdog = () => {
    if (watchdogTimer !== null) {
      clearTimeout(watchdogTimer);
      watchdogTimer = null;
    }
    if (visibilityHandler) {
      try { getDoc()?.removeEventListener?.("visibilitychange", visibilityHandler); } catch (_) {}
      visibilityHandler = null;
    }
  };

  const isVisible = () => {
    const d = getDoc();
    if (!d) return true;
    if (typeof d.visibilityState === "string") return d.visibilityState === "visible";
    return !d.hidden;
  };

  const triggerWatchdogCheck = () => {
    clearWatchdog();
    const stillNeedsRecovery = Boolean(engine?._webglContextLost || (engine?._pendingRecoveryRestore && !engine?.mlReady));
    if (!canRender() || !stillNeedsRecovery) return;
    if (!isVisible()) {
      const d = getDoc();
      if (d && typeof d.addEventListener === "function") {
        visibilityHandler = () => {
          if (isVisible()) {
            const h = visibilityHandler;
            visibilityHandler = null;
            try { d.removeEventListener?.("visibilitychange", h); } catch (_) {}
            const activeNeed = Boolean(engine?._webglContextLost || (engine?._pendingRecoveryRestore && !engine?.mlReady));
            if (!destroyed && activeNeed) {
              rebuildInstance();
            }
          }
        };
        d.addEventListener("visibilitychange", visibilityHandler);
      }
      return;
    }
    if (!engine._webglContextLost && engine._pendingRecoveryRestore && !engine.mlReady && !engine._triedRestoreStyleReapply) {
      engine._triedRestoreStyleReapply = true;
      if (typeof engine._reapplyStyleAfterRestore === "function") {
        try {
          if (engine._reapplyStyleAfterRestore()) {
            watchdogTimer = setTimeout(triggerWatchdogCheck, Math.max(0, Number(watchdogMs) || 5000));
            watchdogTimer?.unref?.();
            return;
          }
        } catch (_) {}
      }
    }
    rebuildInstance();
  };

  const rebuildInstance = async ({ manual = false } = {}) => {
    if (!canRender() || !isVisible() || engine._rebuildingMapLibre) return false;
    const generation = epoch;
    const request = engine._styleRequest;
    if (!sameWorld(recoveringWorld)) forgetCamera();
    rememberWorld();
    const world = recoveringWorld;
    const tier = engine.renderTier;
    const valid = () => generation === epoch && canRender() && isVisible() &&
      tier === engine.renderTier && sameWorld(world);
    const offline = Boolean(engine._offlineGlobeActive || engine.activeTier === "tier0_offline");
    const offlineStyle = offline && engine._offlineStyle === engine._lastStyleObj ? engine._offlineStyle : null;
    const { activeLabel, isFallback } = engine;
    const now = Date.now();
    if (manual) {
      rebuildTimestamps = [];
    } else {
      rebuildTimestamps = rebuildTimestamps.filter((ts) => now - ts < rebuildWindowMs);
      if (rebuildTimestamps.length >= maxRebuildsPerWindow) {
        showManualEarthReloadBanner(engine, {
          doc: getDoc(),
          onRetry: () => { rebuildInstance({ manual: true }); },
        });
        return false;
      }
    }

    rebuildTimestamps.push(now);
    engine._rebuildingMapLibre = true;
    clearWatchdog();
    dismissManualEarthReloadBanner(getDoc());

    const savedPose = engine._recoveryCameraPose || snapshotCameraPose(engine.mlMap);
    engine._recoveryCameraPose = savedPose;
    engine._pendingRecoveryRestore = true;

    try {
      engine._teardownMapLibreForRebuild?.();
      if (rebuildYieldMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, rebuildYieldMs));
      }
      if (!valid() || request !== engine._styleRequest || engine.mlMap) {
        if (!sameWorld(world)) forgetCamera();
        return false;
      }
      engine._webglContextLost = false;
      engine._pendingRecoveryRestore = true;
      engine._pendingRebuildCameraPose = savedPose;
      if (offline && !offlineStyle) {
        engine._pendingRecoveryRestore = false;
        engine._activateTier0Canvas?.("离线手绘地球", false);
        return false;
      }
      const activation = engine._activateTier1MapLibre?.({
        silent: true, presetStyleObj: offlineStyle, canActivate: valid,
      });
      const styleRequest = engine._styleRequest;
      await activation;
      if (!valid() || engine._styleRequest !== styleRequest || !engine.mlMap) {
        if (!sameWorld(world)) forgetCamera();
        return false;
      }
      if (offline) {
        engine.activeTier = "tier0_offline";
        engine._offlineGlobeActive = true;
        engine.resolvedStyleMode = "offline_globe";
        engine._updateBadge?.(activeLabel, isFallback);
      }
      if (engine._pendingRecoveryRestore && !engine.mlReady) {
        clearWatchdog();
        watchdogTimer = setTimeout(triggerWatchdogCheck, Math.max(0, Number(watchdogMs) || 5000));
        watchdogTimer?.unref?.();
      }
      return true;
    } catch (_) {
      return false;
    } finally {
      engine._rebuildingMapLibre = false;
      if (generation === epoch && canRender() && !isVisible() && !watchdogTimer) triggerWatchdogCheck();
    }
  };

  const onContextLost = () => {
    if (destroyed || !engine) return;
    rememberWorld();
    engine._webglContextLost = true;
    engine.mlReady = false;
    try { getDoc()?.body?.classList?.remove?.("map-interacting"); } catch (_) {}
    const pose = snapshotCameraPose(engine.mlMap);
    if (pose) engine._recoveryCameraPose = pose;
    pauseEngineGlActivity(engine);
    engine.callbacks?.onToast?.("图形上下文短暂重置，正在恢复 3D 地球…", "info", 4000);
    clearWatchdog();
    watchdogTimer = setTimeout(triggerWatchdogCheck, Math.max(0, Number(watchdogMs) || 5000));
    watchdogTimer?.unref?.();
  };

  const onContextRestored = () => {
    if (destroyed || !engine) return;
    clearWatchdog();
    dismissManualEarthReloadBanner(getDoc());
    engine.arcs3dLayer = null;
    engine.transitVehiclesLayer = null;
    engine.terminatorGlLayer = null;
    engine.atmosphereGlLayer = null;
    engine.fogGlLayer = null;
    if (engine.starfieldGlLayer) { try { engine.starfieldGlLayer.destroy?.(); } catch (_) {} engine.starfieldGlLayer = null; }
    engine._webglContextLost = false;
    engine._pendingRecoveryRestore = true;
    engine._triedRestoreStyleReapply = false;
    // Keep recovery watchdog armed until style.load actually fires (prevents pre-style.load context-lost black-screen deadlock)
    if (!engine.mlReady) {
      const preStyleLost = Boolean(
        engine.mlMap &&
          ((engine.mlMap._lostContextStyle && !engine.mlMap._lostContextStyle.style) ||
            (!engine.mlMap.style && !engine._everStyleLoaded))
      );
      if (preStyleLost && typeof engine._reapplyStyleAfterRestore === "function") {
        engine._triedRestoreStyleReapply = true;
        try { engine._reapplyStyleAfterRestore(); } catch (_) {}
      }
      watchdogTimer = setTimeout(triggerWatchdogCheck, Math.max(0, Number(watchdogMs) || 5000));
      watchdogTimer?.unref?.();
    }
  };

  const onStyleLoadAfterRecovery = (map) => {
    if (!canRender() || !engine._pendingRecoveryRestore || engine.mlMap !== map) return false;
    clearWatchdog();
    engine._pendingRecoveryRestore = false;
    engine._triedRestoreStyleReapply = false;
    dismissManualEarthReloadBanner(getDoc());
    const pose = sameWorld(recoveringWorld) && (engine._pendingRebuildCameraPose || engine._recoveryCameraPose);
    forgetCamera();
    if (pose) restoreCameraPose(map, pose);
    if (!engine._webglPaused) {
      try { engine._startSolarRefreshTimer?.(); } catch (_) {}
      try { engine.arcs3dLayer?.resume?.(); } catch (_) {}
      try { engine.transitVehiclesLayer?.resume?.(); } catch (_) {}
      try { engine.fogGlLayer?.resume?.(); } catch (_) {}
    }
    try { map?.resize?.(); } catch (_) {}
    engine.callbacks?.onToast?.("3D 地球已恢复", "info", 3200);
    return true;
  };

  return {
    onContextLost,
    onContextRestored,
    onStyleLoadAfterRecovery,
    rebuildInstance,
    suspend() {
      epoch++;
      forgetCamera();
      clearWatchdog();
      engine._pendingRecoveryRestore = false;
      engine._webglContextLost = false;
      dismissManualEarthReloadBanner(getDoc());
    },
    onVisibilityResume() {
      if (!canRender() || !isVisible() || engine._rebuildingMapLibre) return;
      if (engine._pendingRecoveryRestore && engine.mlReady && engine.mlMap) return onStyleLoadAfterRecovery(engine.mlMap);
      const activeNeed = engine._webglContextLost || engine._pendingRecoveryRestore;
      if (activeNeed && isVisible() && watchdogTimer === null) {
        triggerWatchdogCheck();
      }
    },
    get rebuildCountInWindow() {
      const now = Date.now();
      return rebuildTimestamps.filter((ts) => now - ts < rebuildWindowMs).length;
    },
    destroy() {
      destroyed = true;
      clearWatchdog();
      dismissManualEarthReloadBanner(getDoc());
    },
  };
}

export function installWindowWebglHooks(engine, win = typeof window !== "undefined" ? window : null) {
  if (!win || !engine) return () => {};
  const pauseFn = () => {
    try {
      engine._webglPaused = true;
      pauseEngineGlActivity(engine);
      engine.tier0?.stop?.();
      return { ok: true, paused: true };
    } catch (_) {
      return { ok: false, paused: true };
    }
  };
  const resumeFn = () => {
    try {
      if (engine.renderTier === "text") return { ok: true, paused: true };
      engine._webglPaused = false;
      if (engine._viewHidden) return { ok: true, paused: true };
      if (engine._webglContextLost || engine._pendingRecoveryRestore) {
        engine._webglRecovery?.onVisibilityResume?.();
        return { ok: true, paused: false, recovering: true };
      }
      if (engine.activeTier === "tier0_offline" && !engine._offlineGlobeActive) {
        engine.tier0?.start?.();
      } else {
        resumeEngineGlActivity(engine);
      }
      return { ok: true, paused: false };
    } catch (_) {
      return { ok: false, paused: false };
    }
  };
  const trimFn = () => {
    try {
      return trimEngineGpuCache(engine);
    } catch (_) {
      return { ok: false, trimmed: 0 };
    }
  };
  win.__MC_PAUSE_WEBGL__ = pauseFn;
  win.__MC_RESUME_WEBGL__ = resumeFn;
  win.__MC_TRIM_GPU_CACHE__ = trimFn;
  return () => {
    if (win.__MC_PAUSE_WEBGL__ === pauseFn) win.__MC_PAUSE_WEBGL__ = () => ({ ok: true, paused: true });
    if (win.__MC_RESUME_WEBGL__ === resumeFn) win.__MC_RESUME_WEBGL__ = () => ({ ok: true, paused: false });
    if (win.__MC_TRIM_GPU_CACHE__ === trimFn) win.__MC_TRIM_GPU_CACHE__ = () => ({ ok: true, trimmed: 0 });
  };
}
