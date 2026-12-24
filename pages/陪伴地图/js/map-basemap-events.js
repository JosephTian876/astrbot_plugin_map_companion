import { isOverseasBasemapActive, isOverseasBasemapSourceEvent } from "./standalone-fullscreen.js";

import { canRetryTile } from "./map-tile-errors.js";
import { isAuthTileError } from "./map-resilience.js";
import { hideMapLoadChoices, showMapLoadChoices } from "./map-load-choices.js";

const FAILURE_WINDOW_MS = 12000;
const MAX_FAILURES = 14;
const FAST_OFFLINE_WINDOW_MS = 6000;
const FAST_OFFLINE_MAX_FAILURES = 4;

export function clearBootVeilTimer(engine) {
  if (engine?._bootVeilTimer) {
    clearTimeout(engine._bootVeilTimer);
    engine._bootVeilTimer = null;
  }
  if (engine) engine._bootVeilPending = false;
}

export function scheduleBootVeilDismiss(engine, map = engine?.mlMap, maxWaitMs = 2500) {
  if (!engine || typeof document === "undefined") return;
  const veil = document.getElementById("mc-map-boot-veil");
  if (!veil || veil.classList.contains("is-ready")) return;
  if (engine._basemap?.ready || engine._offlineGlobeActive || engine.renderTier === "flat" || !map) {
    engine._dismissBootVeil(false);
    return;
  }
  if (engine._bootVeilPending) return;
  engine._bootVeilPending = true;
  engine._bootVeilTimer = setTimeout(() => {
    engine._dismissBootVeil(false);
  }, maxWaitMs);
}

export function beginBasemap(engine, style) {
  engine._basemap?.finish?.(false);
  // A DEM, labels or weather may load even when every base tile fails.
  const source = style?.layers?.find(layer => {
    const type = style.sources?.[layer.source]?.type;
    return type === "raster" && layer.type === "raster" ||
      type === "vector" && ["fill", "line", "fill-extrusion"].includes(layer.type);
  })?.source;
  const fastOffline = Boolean(style?.metadata?.mc_fast_offline_recommended);
  engine._basemap = { source, ready: false, failures: [], finish: null, fastOffline };
}

function currentBaseTile(engine, ev) {
  if (!ev?.tile || !ev.sourceId || ev.sourceId !== engine._basemap?.source ||
      engine._offlineGlobeActive || engine.activeTier !== "tier1_maplibre") return false;
  const managers = engine.mlMap?.style?.tileManagers || engine.mlMap?.style?.sourceCaches;
  const tiles = managers?.[ev.sourceId]?._inViewTiles;
  const id = ev.tile.tileID?.key;
  return !tiles?.getTileById || id == null || tiles.getTileById(id) === ev.tile;
}

export function recordBasemapFailure(engine, ev, now = Date.now()) {
  if (!currentBaseTile(engine, ev) || !canRetryTile({ ...ev.error, name: ev.error?.name,
    message: ev.error?.message, retryExhausted: false })) return false;
  const base = engine._basemap;
  const windowMs = base.fastOffline ? FAST_OFFLINE_WINDOW_MS : FAILURE_WINDOW_MS;
  const maxFailures = base.fastOffline ? FAST_OFFLINE_MAX_FAILURES : MAX_FAILURES;
  base.failures = base.failures.filter(time => now - time < windowMs);
  base.failures.push(now);
  if (base.failures.length < maxFailures) return false;
  base.failures = [];
  if (base.finish) {
    base.finish(false);
    return false;
  }
  return true;
}

export function handleMapTileError(engine, ev) {
  const msg = String(ev?.error?.message || ""), srcId = String(ev?.sourceId || "");
  if (ev?.error?.name === "AbortError") return;
  if (isAuthTileError(ev)) {
    if (ev.error?.origin !== "provider") engine._offlineRecovery?.handleAuthError?.(ev);
    return;
  }
  if (/sprite|glyph|font/i.test(msg)) return;
  if (srcId === "world-terrain-dem" || srcId === "world-hillshade-dem" || /aws_terrarium/i.test(msg)) {
    engine._terrainErrorCount += 1;
    if (engine._terrainErrorCount >= 4 && !engine.terrainDegraded) {
      engine.terrainDegraded = true; engine._applyTerrainState(); engine._syncHud();
    }
    return;
  }
  if (srcId === "esri-ref-labels" || srcId === "esri-ref-transport" || /esri_ref_/i.test(msg)) {
    engine._labelErrorCount += 1;
    if (engine._labelErrorCount >= 4 && !engine.labelsFallbackApplied) {
      engine.labelsFallbackApplied = true; engine._swapToFallbackLabels();
    }
    return;
  }
  if (srcId === "mc-sat-ofm-buildings" || srcId === "nasa-modis-clouds" || srcId === "nasa-imerg-precip" || srcId === "nasa-black-marble") {
    if (srcId === "mc-sat-ofm-buildings") engine._tileRetry?.onTileError?.(ev);
    return;
  }
  if (engine._tileRetry?.onTileError?.(ev)) return;

  if (!recordBasemapFailure(engine, ev)) return;
  if (engine.state?.config?.offline_auto_fallback === false) {
    if (!engine._basemap.ready && !engine._mapChoices) showMapLoadChoices(engine);
  } else if (!engine._offlineRecovery?.isOfflineFallbackActive) {
    const fastHint = Boolean(engine._basemap?.fastOffline);
    engine._activateTier0(
      fastHint ? "离线 3D 地球（当前网络直连模式）" : "离线 3D 地球（网络波动已保护切换）",
      true
    );
    engine._offlineRecovery?.enterAutoOfflineFallback?.(engine.currentLayerMode);
    engine.callbacks.onToast?.(
      fastHint
        ? "当前网络直连离线地图，配置高德 Key 或代理可解锁高清街景。"
        : "地图暂时离线，可点「重连」恢复。",
      "warn"
    );
  }
}

export function watchInitialBasemap(engine) {
  if (!engine._basemap?.source || engine._offlineGlobeActive ||
      engine.state?.config?.offline_auto_fallback !== false) return;
  const request = engine._styleRequest;
  const base = engine._basemap;
  waitForBasemap(engine).then(ready => {
    if (!ready && request === engine._styleRequest && base === engine._basemap &&
        !engine._offlineGlobeActive && !engine._mapChoices && engine.renderTier !== "text" &&
        engine.state?.config?.offline_auto_fallback === false) showMapLoadChoices(engine);
  });
}

export function snapshotOfflineGlobe(engine) {
  if (!engine._offlineGlobeActive || !engine._offlineStyle) return null;
  return {
    style: engine._offlineStyle, key: engine._appliedStyleKey,
    label: engine.activeLabel, fallback: engine.isFallback, zoom: engine.mlMap?.getMaxZoom?.(),
  };
}

export function restoreOfflineGlobe(engine, snapshot) {
  if (!snapshot?.style) return;
  engine._offlineGlobeActive = true;
  engine.activeTier = "tier0_offline";
  engine._appliedStyleKey = snapshot.key;
  engine.resolvedStyleMode = "offline_globe";
  if (snapshot.zoom != null) engine.mlMap.setMaxZoom(snapshot.zoom);
  engine._safeSetStyle(snapshot.style);
  engine._updateBadge(snapshot.label, snapshot.fallback);
  engine._syncHud();
}

export function waitForBasemap(engine, timeout = null) {
  const base = engine._basemap;
  if (!base?.source) return Promise.resolve(false);
  if (base.ready) return Promise.resolve(true);
  const waitMs = timeout ?? (base.fastOffline ? FAST_OFFLINE_WINDOW_MS : FAILURE_WINDOW_MS);
  return new Promise(resolve => {
    const timer = setTimeout(() => base.finish?.(false), waitMs);
    base.finish = ok => {
      clearTimeout(timer);
      base.finish = null;
      resolve(ok);
    };
  });
}

export function bindBasemapEvents(engine, map) {
  map.on("dataloading", (ev) => {
    if (map !== engine.mlMap) return;
    if (ev?.dataType === "source" && isOverseasBasemapSourceEvent(ev, engine._basemapCtx())) {
      engine._streamTotal += 1;
      const pct = Math.min(94, Math.round((engine._streamLoaded / Math.max(1, engine._streamTotal)) * 100));
      engine.geHud?.updateStreamProgress?.(pct, { overseas: true });
    }
  });
  map.on("sourcedata", (ev) => {
    if (map !== engine.mlMap) return;
    if (ev?.tile) {
      engine._tileRetry?.onTileLoaded?.(ev);
      if (ev.tile.state === "loaded" && currentBaseTile(engine, ev)) {
        const base = engine._basemap;
        if (!base.ready) hideMapLoadChoices(engine);
        base.ready = true;
        base.failures = [];
        base.finish?.(true);
        if (engine._bootVeilPending) engine._dismissBootVeil?.(false);
        engine._offlineRecovery?.notifyOnlineTileLoaded?.();
      }
    }
    if (ev?.sourceId === "world-terrain-dem" && ev?.isSourceLoaded) {
      engine._applyTerrainState();
      engine._maybeResyncTerrainArcs(map);
    }
    if (!isOverseasBasemapSourceEvent(ev, engine._basemapCtx())) return;
    if (ev?.isSourceLoaded) {
      engine._streamTotal = 0; engine._streamLoaded = 0;
      engine.geHud?.updateStreamProgress?.(100, { overseas: true });
    } else if (engine._streamTotal > 0 && ev?.tile) {
      engine._streamLoaded = Math.min(engine._streamTotal, engine._streamLoaded + 1);
      const pct = Math.min(96, Math.round((engine._streamLoaded / Math.max(1, engine._streamTotal)) * 100));
      engine.geHud?.updateStreamProgress?.(pct, { overseas: true });
    }
  });
  map.on("idle", () => {
    if (map !== engine.mlMap) return;
    if (engine._bootVeilPending) engine._dismissBootVeil?.(false);
    engine._maybeResyncTerrainArcs(map);
    engine._streamTotal = 0; engine._streamLoaded = 0;
    engine.geHud?.updateStreamProgress?.(100, { overseas: isOverseasBasemapActive(engine._basemapCtx()) });
  });
}
