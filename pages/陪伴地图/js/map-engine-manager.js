/**
 * 陪伴地图 · Google-Earth 级 3D 地球渲染引擎控制器
 * 卫星地球 + 3D地形 + 中文双语注记 + 太阳昼夜大气 + 抛物线飞越 + 可选 CesiumJS 实景 3D。
 */

import {
  beginBasemap, bindBasemapEvents, clearBootVeilTimer, handleMapTileError, restoreOfflineGlobe,
  scheduleBootVeilDismiss, snapshotOfflineGlobe, waitForBasemap, watchInitialBasemap,
} from "./map-basemap-events.js";
import { apiClient, createConcurrencySemaphore, resolveSafeAvatarSrc } from "./api-client.js";
import { displayTheme, resolveTileStyleTheme } from "./ecosystem-bridge.js";
import { showMapLoadChoices, hideMapLoadChoices } from "./map-load-choices.js";
import { attachMapAttribution } from "./map-attribution.js";
import { MapTier0Canvas } from "./map-tier0-canvas.js";
import { safeStorageGet, safeStorageSet, resolveUserFocusLatLng, store } from "./state-store.js";
import {
  applyZoomMarkerVisibility, attachGoogleEarthControls, buildClientClassicStyle,
  buildClientNightStyle, buildClientSentinel2Style, buildPhotorealistic3dSheet,
  computeParabolicFlightOptions, computeSolarSkyAndLight,
  greatCircleGeoCoords, haversineDistanceKm, mountCesiumPhotorealisticGlobe,
  normalizeStyleTileUrls as normalizeStyleUrlsWithBridge, rewriteSingleUrl, wgs84ToGcj02,
} from "./map-controls-3d.js";
import { attachGoogleEarthHud, computeGeodesicPathDistanceKm, formatDistanceZh } from "./map-google-earth-hud.js";
import {
  attachFallbackLabelsLayer, attachEarthKeyboardShortcuts, buildStateOverlayGeoJson,
  computeClosedPerimeterKm, computeSphericalPolygonAreaKm2, DETAIL_PRESET_CONFIGS,
  detachGraticuleOverlay, elevateCompanionOverlayLayers, ensureBaseVectorOverlayLayers,
  parseEarthViewHash, pickRandomWorldWonder, registerLocalPlacesProvider, registerNaturalEarthCities, searchWorldWonders,
  resolveModeConflictGuardrails, sampleTerrainElevationPath,
  syncGraticuleOverlayLayers, syncMeasureVectorSources, syncWeatherOverlayLayers, writeEarthViewHash,
} from "./map-earth-tools.js";
import { distinctSearchResults, hasSearchCoordinates } from "./map-local-search-index.js";
import { fetchClientWikiKnowledgeCard, openStreetViewModal, resolveProxiedImageUrl } from "./map-streetview-modal.js";
import {
  computeReachableStandaloneUrl, createTilePrefetcher, isBasemapSourceLoaded,
  isOverseasBasemapActive, mapLayerModeToPrefetchProvider,
} from "./standalone-fullscreen.js";
import { updateUserPinElement } from "./user-avatar-controller.js";
import { closePhotoStackGallery, syncMapMarkers, reconcileRoleMarker } from "./map-marker-reconciler.js";
import { activateOfflineGlobeMode, handleOfflineBridgeProtocol } from "../offline-packs-ui.js";
import { normalizeRouteLineMode } from "./map-3d-arcs-layer.js";
import { computeGlobeFramingOptions } from "./map-globe-atmosphere-gl.js";
import { enhanceMapLibreTouchGestures, resolveDragPanInertia } from "./map-mobile-gestures.js";
import {
  applyMapEnginePerformanceTuning, applySolarLightingToMap, CinematicCameraController, dispatchMcBridgeProtocolRequest,
  mountGlobeCustomGlLayers, prepareStyleWithPerfTuning, registerMissingStyleImageHandler, resolveCompanionCoords,
  resolveCompanionFraming, resolveDefaultMapCameraPadding, seedMapEnginePerformanceTuning, syncFogOfWarOverlay, syncRouteLineModeAnd3dArcs,
} from "./map-cinematic-camera.js";
import {
  activateTier3Google3D, applyFlatTierMapOptions, applyFlatTierToLiveMap,
  attachWebglContextLostGuard, normalizeRenderTier, openPhotorealistic3dGuideForEngine,
  removeNavEtaPillDom, sanitizeStyleForFlatTier,
} from "./map-nav-overlay.js";
import {
  createMcBridgeBatchDispatcher, deduplicateStyleDemSources, fetchNormalizedMapStyle,
  hasWebGLContext, MAX_BRIDGE_CONCURRENT, probeDirectLoopbackBase, resolveTileRequestConcurrency,
} from "./map-tile-transport.js";
import {
  applyTerrainStateForEngine, buildSatellite3dBuildingPaint, configureMapLibreWorkerPool, createErroredTileRetryController, createMapInteractionController,
  DESKTOP_TILE_CACHE_ZOOM_LEVELS, installSpringWheelZoom, runMapSettledTasks, setSourceDataIfChanged, shouldUseInteractionDynamicDpr,
} from "./map-engine-perf.js";
import {
  createWebglRecoveryStateMachine, detectMobileGpuBudget, installWindowWebglHooks,
  isMapStyleAlive, pauseEngineGlActivity, resumeEngineGlActivity, teardownMapLibreInstance,
} from "./webgl-recovery.js";
import {
  createDebouncedServerLayerSync, createOfflineRecoveryController,
  MAP_LAYER_SWITCH_TOASTS, normalizeClientMapLayerMode, resolveInitialMapLayerMode,
} from "./map-resilience.js";

export { wgs84ToGcj02, haversineDistanceKm, greatCircleGeoCoords, computeParabolicFlightOptions, MAX_BRIDGE_CONCURRENT, deduplicateStyleDemSources };

export function normalizeStyleTileUrls(styleObj, forceBridge = null, directBaseUrl = null) {
  const useBridge = forceBridge === null ? apiClient.isDashboardHost : Boolean(forceBridge);
  const direct = directBaseUrl !== null ? String(directBaseUrl || "") : forceBridge === true ? "" : apiClient.directLoopbackBase;
  return normalizeStyleUrlsWithBridge(styleObj, useBridge, direct);
}

const DEFAULT_CENTER = { lat: 47.3769, lng: 8.5417, zoom: 13.8 };
const PREF_KEYS = {
  layerMode: "mc_ge_layer_mode_v1", detailPreset: "mc_ge_detail_preset_v1",
  terrain: "mc_ge_terrain_v1", labels: "mc_ge_labels_v1", satBuildings: "mc_ge_sat_buildings_v1",
  clouds: "mc_ge_clouds_v1", graticule: "mc_ge_graticule_v1", realDayNight: "mc_ge_real_daynight_v1",
};

export const mcBridgeSemaphore = createConcurrencySemaphore(MAX_BRIDGE_CONCURRENT);
export const mcBridgeBatchDispatcher = createMcBridgeBatchDispatcher({
  apiClient, singleFallbackSemaphore: mcBridgeSemaphore, handleOfflineBridgeProtocol,
});
let _mcBridgeProtocolReady = false;
function ensureBridgeTileProtocol() {
  if (_mcBridgeProtocolReady || typeof window === "undefined" || typeof window.maplibregl?.addProtocol !== "function") return;
  _mcBridgeProtocolReady = true;
  window.maplibregl.addProtocol("mcbridge", (params, controller) =>
    dispatchMcBridgeProtocolRequest({ ...params, signal: controller?.signal ?? params.signal }, { apiClient, semaphore: mcBridgeSemaphore, handleOfflineBridgeProtocol, batchDispatcher: mcBridgeBatchDispatcher })
  );
}

const readBoolPref = (key, fb) => {
  const raw = safeStorageGet(key);
  return raw === "1" || raw === "true" ? true : raw === "0" || raw === "false" ? false : fb;
};

export class MapEngineManager {
  constructor(dom, callbacks = {}) {
    this.dom = dom || {};
    this.callbacks = callbacks;
    this.activeTier = "tier0_offline"; this.activeLabel = "离线手绘地球";
    this.isFallback = false; this.currentTheme = "muji_paper";
    const savedLayer = safeStorageGet(PREF_KEYS.layerMode);
    this.currentLayerMode = ["vector3d", "satellite", "sentinel2", "classic", "night"].includes(savedLayer) ? savedLayer : "vector3d";
    this.resolvedStyleMode = this.currentLayerMode;
    const savedPreset = safeStorageGet(PREF_KEYS.detailPreset);
    this.detailPreset = DETAIL_PRESET_CONFIGS[savedPreset] ? savedPreset : "explore";
    this.terrainEnabled = readBoolPref(PREF_KEYS.terrain, true); this.terrainDegraded = false;
    this.labelsEnabled = readBoolPref(PREF_KEYS.labels, true); this.labelsFallbackApplied = false;
    this.satBuildingsEnabled = readBoolPref(PREF_KEYS.satBuildings, true);
    this.cloudsEnabled = readBoolPref(PREF_KEYS.clouds, false);
    this.graticuleEnabled = readBoolPref(PREF_KEYS.graticule, false);
    this.realDayNight = readBoolPref(PREF_KEYS.realDayNight, true);
    this.routeLineMode = "arc_3d"; this.hoveredRouteKey = null;
    this.renderTier = "full"; this._webglLostCleanup = null;
    this._webglContextLost = false; this._pendingRecoveryRestore = false;
    this._pendingRebuildCameraPose = null; this._recoveryCameraPose = null;
    this._rebuildingMapLibre = false; this._webglPaused = false;
    this._gpuBudget = detectMobileGpuBudget();
    this._webglRecovery = createWebglRecoveryStateMachine(this);
    this._webglHooksCleanup = installWindowWebglHooks(this);
    this._layerPrefSync = createDebouncedServerLayerSync(apiClient);
    this._offlineRecovery = createOfflineRecoveryController(this, { apiClient });
    this.arcs3dLayer = null; this.transitVehiclesLayer = null; this.terminatorGlLayer = null; this.atmosphereGlLayer = null; this.fogGlLayer = null; this.starfieldGlLayer = null;
    this.state = null; this._lastShowLandmarks = null; this._lastMarkerZoomBucket = null;
    this._deferredOverlaySync = false; this._touchGesturesCleanup = null; this._lastSolarSig = "";
    this.tier0 = this.dom.tier0Canvas ? new MapTier0Canvas(this.dom.tier0Canvas, callbacks) : null;
    this.mlMap = null; this.mlReady = false; this.mlControls = null; this.geHud = null;
    this.mlLandmarkEntries = []; this.mlCityEntries = [];
    this.mlGraticuleMarkers = []; this.mlPhotoMarkers = [];
    this._mlPhotoEntries = []; this._mlMarkerMap = null;
    this.mlRoleMarker = null; this.mlUserMarker = null; this.mlSearchMarker = null;
    this._mlRoleMeta = null; this._mlUserMeta = null;
    this.measureActive = false; this.measurePoints = [];
    this.autoOrbiting = false; this._lastWonderId = "";
    this.cinematicCam = new CinematicCameraController({
      getMap: () => this.mlMap,
      getState: () => this.state,
      onOrbitChange: (flag) => { this.autoOrbiting = Boolean(flag); this._syncHud(); },
      onToast: (m, t) => this.callbacks.onToast?.(m, t),
    });
    this._shortcutsCleanup = null; this._activeWikiPhotoRevoke = () => {};
    this._streamTotal = 0; this._streamLoaded = 0; this.cesiumViewer = null;
    this._sessionPhotoKeys = { googleApiKey: "", cesiumIonToken: "" };
    this._photo3dSheetEl = null; this._tileErrorCount = 0;
    this._terrainErrorCount = 0; this._labelErrorCount = 0;
    this._loadedOfflineGeo = false; this._solarTimer = null; this._arcPulseRaf = null;
    this._cachedOfmBuildingSource = null; this._terrainMeshActive = false; this._terrainArcsSynced = false;
    this._geoMemo = new Map(); this._terrainMemo = {}; this._interaction = null; this._springWheel = null;
    this._tilePrefetcher = createTilePrefetcher({
      apiClient,
      getProvider: (z) => mapLayerModeToPrefetchProvider(this.currentLayerMode, z),
      isEnabled: () => this.activeTier === "tier1_maplibre" && this.mlReady &&
        this.renderTier !== "text" && this.currentLayerMode === this.resolvedStyleMode &&
        !this._offlineGlobeActive && !this._webglPaused && !this._webglContextLost &&
        !this.state?.config?.lite_performance_mode && !this._viewHidden && !globalThis.document?.hidden,
    });
  }

  setMapVisible(visible) {
    this._viewHidden = !visible;
    if (!visible) {
      this.cinematicCam?.cancelFlightAndOrbit?.(); this._tilePrefetcher.cancel();
      this._stopArcPulseLoop(); pauseEngineGlActivity(this); this.tier0?.stop?.();
      if (this._offlineRecovery?.isOfflineFallbackActive) this._basemap?.finish?.(false);
    } else {
      this._webglRecovery?.onVisibilityResume?.();
      if (this.activeTier === "tier0_offline" && !this._offlineGlobeActive) this.tier0?.start?.();
      else if (!this._webglPaused && !this._webglContextLost && this.mlMap) { resumeEngineGlActivity(this); this._applySolarLighting(); }
    }
  }

  _beginStyleChange() {
    this._basemap?.finish?.(false);
    this._tilePrefetcher.cancel();
    hideMapLoadChoices(this);
    return this._styleRequest = {};
  }

  static mapStyleConfigToLayerMode(rawStyle) { return normalizeClientMapLayerMode(rawStyle, "vector3d"); }

  async init(stateOrOpts, opts = {}) {
    const isWrap = Boolean(stateOrOpts && typeof stateOrOpts === "object" && "state" in stateOrOpts && !("places" in stateOrOpts) && !("config" in stateOrOpts));
    const state = isWrap ? stateOrOpts.state : stateOrOpts;
    const mergedOpts = isWrap ? { ...stateOrOpts, ...opts } : (opts || {});
    this.state = state; registerLocalPlacesProvider(() => this.state?.places || []);
    this.renderTier = normalizeRenderTier(mergedOpts.renderTier ?? state?.render_tier ?? state?.config?.render_tier ?? this.renderTier);
    seedMapEnginePerformanceTuning(this, mergedOpts.performanceTuning || state?.performance_tuning || (typeof window !== "undefined" ? window.__MC_PERF_TUNING__ : null), { capabilities: mergedOpts.capabilities || null });
    this.tier0?.setRenderTier?.(this.renderTier);
    if (this.renderTier === "text") { this.tier0?.stop?.(); return; }
    this.currentTheme = displayTheme(state);
    this.routeLineMode = normalizeRouteLineMode(state?.ui_prefs?.route_line_mode || state?.config?.route_line_mode);
    this.currentLayerMode = resolveInitialMapLayerMode({
      search: typeof window !== "undefined" ? window.location?.search || "" : "", uiPrefs: state?.ui_prefs,
      savedLayer: safeStorageGet(PREF_KEYS.layerMode), defaultMapStyle: state?.config?.default_map_style, configLayerMode: state?.config?.map_layer_mode,
    }).mode;
    this.tier0?.setState(state);
    if (!this._loadedOfflineGeo) {
      this._loadedOfflineGeo = true;
      apiClient.getOfflineGeo().then((geo) => { if (geo) { this.tier0?.setGeoData(geo); registerNaturalEarthCities(geo); } }).catch(() => {});
    }
    if (apiClient.isDashboardHost && !apiClient.directLoopbackBase) {
      const sp = Number(state?.standalone_port ?? state?.config?.standalone_port) || 18768;
      const se = state?.standalone_enabled ?? state?.config?.standalone_enabled ?? true;
      apiClient.setDirectLoopbackBase(await probeDirectLoopbackBase({ standalonePort: sp, standaloneEnabled: Boolean(se) }));
    }
    await this.switchTier(state?.config?.map_engine_tier || "auto", { silent: true });
  }
  setRenderTier(nextTier = "full") {
    this.cinematicCam?.cancelFlightAndOrbit?.();
    if (nextTier === "text") this._beginStyleChange();
    this.renderTier = normalizeRenderTier(nextTier);
    this.tier0?.setRenderTier?.(this.renderTier);
    if (!this.mlMap || !this.mlReady || this._webglContextLost || !isMapStyleAlive(this.mlMap)) return;
    if (this.renderTier === "flat") {
      applyFlatTierToLiveMap(this);
      this._syncMapLibreOverlays();
    } else if (this.renderTier === "full") {
      this._gpuBudget = detectMobileGpuBudget({ isFlat: false, isLite: Boolean(this.state?.config?.lite_performance_mode) });
      try { this.mlMap.setProjection?.({ type: "globe" }); this.mlMap.setMaxPitch?.(80); this._setBasePixelRatio(this._gpuBudget.pixelRatio); } catch (_) {}
      this._ensureMapLibreVectorLayers(); this._applyTerrainState(); this._applySolarLighting(); this._syncMapLibreOverlays();
    }
  }
  _handleWebglContextLost() { this._interaction?.reset?.(); this._webglRecovery?.onContextLost?.(); }
  _handleWebglContextRestored() { this._webglRecovery?.onContextRestored?.(); }
  _reapplyStyleAfterRestore() { if (!this.mlMap || this._webglContextLost || !this._lastStyleObj) return false; try { this._safeSetStyle(this._lastStyleObj); return true; } catch (_) { return false; } }
  _rebuildMapLibreInstance(opts = {}) { return this._webglRecovery?.rebuildInstance?.(opts); }
  _teardownMapLibreForRebuild() { clearBootVeilTimer(this); this._detachEnginePerf(); teardownMapLibreInstance(this, detachGraticuleOverlay); }
  _detachEnginePerf() { this._interaction?.destroy?.(); this._interaction = null; this._springWheel?.uninstall?.(); this._springWheel = null; this._tileRetry?.destroy?.(); this._tileRetry = null; }
  _setBasePixelRatio(r) { if (!this._interaction?.setBasePixelRatio?.(r)) { try { this.mlMap?.setPixelRatio?.(r); } catch (_) {} } }
  _isMapBusy() { try { return Boolean(this._interaction?.isInteracting?.() && this.mlMap?.isMoving?.()); } catch (_) { return false; } }
  get _hasLiveMlMap() { return Boolean(this.mlMap && !this._webglContextLost && (this.activeTier === "tier1_maplibre" || this._offlineGlobeActive)); }
  async switchTier(requestedTier = "auto", { silent = false } = {}) {
    this._beginStyleChange();
    const tier = requestedTier === "auto" ? this._resolveAutoTier() : requestedTier;
    if (tier !== "tier3_cesium_google") this._destroyCesiumViewer();
    if (tier === "tier3_cesium_google") return this._activateTier3Google3D({ silent });
    if (tier === "tier2_china_direct") return this._activateTier2ChinaDirect({ silent });
    if (tier === "tier1_maplibre") return this._activateTier1MapLibre({ silent });
    this._activateTier0("离线手绘地球", false);
  }
  _resolveAutoTier() {
    const es = this.state?.engine_status;
    if ((es?.resolved_tier || es?.active_tier) === "tier0_offline") return "tier0_offline";
    return typeof window !== "undefined" && window.maplibregl && hasWebGLContext() ? "tier1_maplibre" : "tier0_offline";
  }

  _showSlot(slotId) {
    for (const s of [this.dom.slotTier0, this.dom.slotTier1, this.dom.slotTier2, this.dom.slotTier3]) {
      if (s) s.classList.toggle("is-active", s.id === slotId);
    }
    this.dom.googleAttrib?.classList.toggle("is-visible", slotId === "slot-tier3-cesium");
  }

  _updateBadge(label, isFallback = false) {
    this.activeLabel = label; this.isFallback = isFallback;
    if (this.dom.statusLabel) this.dom.statusLabel.textContent = label;
    this.dom.statusDot?.classList.toggle("is-fallback", isFallback);
  }

  _dismissBootVeil(tier0Fallback = false) {
    clearBootVeilTimer(this);
    if (typeof document === "undefined") return;
    document.getElementById("mc-map-boot-veil")?.classList?.add("is-ready");
    const wl = document.getElementById("map-layer-world");
    wl?.classList?.toggle("is-tier0-fallback", Boolean(tier0Fallback));
    const geNav = document.getElementById("ge-nav-cluster");
    if (geNav && tier0Fallback && !wl?.classList?.contains("has-ge-hud")) geNav.hidden = false;
  }

  _activateTier0Canvas(label = "离线手绘地球", isFallback = false) {
    this._beginStyleChange(); this._webglRecovery?.suspend?.();
    this.activeTier = "tier0_offline"; this._offlineGlobeActive = false;
    this._stopArcPulseLoop(); this._showSlot("slot-tier0-canvas");
    this.tier0?.setState(this.state); this.tier0?.start(); this._updateBadge(label, isFallback);
    this._dismissBootVeil(true);
  }
  async refreshOfflineGeoPack() {
    if (this.renderTier === "text") return;
    try {
      const geo = await apiClient.getOfflineGeo();
      if (geo) { this.tier0?.invalidateHdGeoPack?.(geo); registerNaturalEarthCities(geo); }
    } catch (_) {}
  }
  _activateTier0(label = "离线手绘地球", isFallback = false) {
    return activateOfflineGlobeMode(this, { label, isFallback, silent: true });
  }

  _badgeForStyleMode(styleMode) {
    const demTag = this.terrainEnabled && !this.terrainDegraded ? " · 3D地形" : "";
    if (styleMode === "satellite") return `真实卫星地球${demTag}`;
    if (styleMode === "sentinel2") return `无云卫星地球${demTag}`;
    if (styleMode === "classic") return `经典政区地球${demTag}`;
    if (styleMode === "night") return `实景夜景地球${demTag}`;
    if (styleMode === "vector3d") return (this.renderTier === "flat" || this._perfEnable3dBuildings === false || this._perfTuningValues?.enable_3d_buildings === false) ? `2D 矢量街区（省电模式）${demTag}` : `3D 矢量建筑${demTag}`;
    return "标准平面底图（点击切换卫星/手绘或配置代理开 3D）";
  }

  _fetchNormalizedStyle(theme, mode) {
    return fetchNormalizedMapStyle({
      apiClient, theme: resolveTileStyleTheme(theme), mode, terrainEnabled: this.terrainEnabled,
      skipHillshadeDem: Boolean(this._gpuBudget?.skipHillshadeDem),
      ensureProtocol: ensureBridgeTileProtocol,
      buildClientSentinel2Style, buildClientNightStyle, buildClientClassicStyle,
      onCacheOfmBuildingSource: (src) => { this._cachedOfmBuildingSource = src; },
    }).then((styleObj) => (styleObj ? deduplicateStyleDemSources(styleObj) : styleObj));
  }

  async _activateTier1MapLibre({ silent = false, presetStyleObj = null, canActivate } = {}) {
    if (typeof window === "undefined" || !window.maplibregl || !hasWebGLContext()) {
      this._activateTier0Canvas("离线手绘地球（已自动适配）", true);
      if (!silent) this.callbacks.onToast?.("当前浏览器暂不支持 3D 加速，已自动切换至离线手绘地球", "warn");
      return;
    }
    const theme = displayTheme(this.state), mode = this.currentLayerMode || "vector3d";
    if (!presetStyleObj) this._offlineGlobeActive = false;
    const request = this._beginStyleChange();
    const styleObj = presetStyleObj || (await this._fetchNormalizedStyle(theme, mode));
    if (request !== this._styleRequest || (!presetStyleObj && this._offlineGlobeActive) || canActivate?.() === false) return;
    if (!styleObj) {
      if (this.state?.config?.offline_auto_fallback === false) return showMapLoadChoices(this);
      this._activateTier0("离线自然地球（在线底图暂不可达）", true);
      this._offlineRecovery?.enterAutoOfflineFallback?.(mode);
      if (!silent) this.callbacks.onToast?.("地图暂时离线，可点「重连」恢复。", "warn");
      return;
    }

    const meta = styleObj.metadata || {};
    this.resolvedStyleMode = meta.mc_style_mode || mode;
    const targetMaxZoom = Number(meta.mc_max_zoom) || (this.resolvedStyleMode === "vector3d" ? 18.2 : 19.0);

    this.tier0?.stop();
    this._showSlot("slot-tier1-maplibre");
    this.activeTier = "tier1_maplibre";
    this._updateBadge(this._badgeForStyleMode(this.resolvedStyleMode), this.resolvedStyleMode === "raster_fallback");

    if (this.mlMap) {
      let styleChanged = false;
      if (this.currentTheme !== theme || this._appliedStyleKey !== `${theme}|${mode}`) {
        this.currentTheme = theme; this._appliedStyleKey = `${theme}|${mode}`; styleChanged = true;
        this.mlMap.setMaxZoom(targetMaxZoom);
        if (this.mlMap.getZoom() > targetMaxZoom) this.mlMap.setZoom(targetMaxZoom);
        this._safeSetStyle(styleObj);
      }
      this.setRenderTier(this.renderTier);
      this.mlMap.resize(); if (!styleChanged && this.mlReady) this._syncMapLibreOverlays(); this._syncHud();
      return;
    }

    const def = this.state?.world?.default_center || DEFAULT_CENTER;
    const snap = this.state?.scene_snapshot;
    const hashView = parseEarthViewHash();
    const pos = resolveCompanionCoords(snap);
    const frame = resolveCompanionFraming(snap, { defaultZoom: def.zoom || 13.8, defaultPitch: 56 });
    const savedPose = this._pendingRebuildCameraPose;
    const startLat = savedPose?.center?.[1] ?? hashView?.lat ?? pos?.lat ?? def.lat;
    const startLng = savedPose?.center?.[0] ?? hashView?.lng ?? pos?.lng ?? def.lng;
    const startZoom = savedPose?.zoom ?? hashView?.zoom ?? Math.min(targetMaxZoom, frame.zoom);
    const startPitch = savedPose?.pitch ?? hashView?.pitch ?? frame.pitch;
    const startBearing = savedPose?.bearing ?? hashView?.bearing ?? frame.bearing;

    try {
      this._tileErrorCount = 0; this._terrainErrorCount = 0; this._labelErrorCount = 0;
      const isFlat = this.renderTier === "flat";
      const isLite = isFlat || Boolean(this.state?.config?.lite_performance_mode);
      const budget = detectMobileGpuBudget({ isFlat, isLite });
      budget.maxParallelImageRequests = resolveTileRequestConcurrency(budget, apiClient);
      this._gpuBudget = budget;
      configureMapLibreWorkerPool(window.maplibregl, { budget });
      const effectiveStyle = prepareStyleWithPerfTuning(styleObj, this, sanitizeStyleForFlatTier);
      beginBasemap(this, styleObj);
      this._lastStyleObj = styleObj; this._everStyleLoaded = false;
      try { window.maplibregl?.setMaxParallelImageRequests?.(budget.maxParallelImageRequests); } catch (_) {}
      const mapOpts = {
        container: this.dom.slotTier1, style: effectiveStyle, center: [startLng, startLat],
        zoom: startZoom, minZoom: 1.3, maxZoom: targetMaxZoom,
        localIdeographFontFamily: "'Noto Sans SC','PingFang SC','Microsoft YaHei',sans-serif",
        pitch: startPitch, bearing: startBearing, maxPitch: 80,
        pixelRatio: budget.pixelRatio, maxTileCacheSize: budget.maxTileCacheSize, maxTileCacheZoomLevels: budget.isMobile ? 5 : DESKTOP_TILE_CACHE_ZOOM_LEVELS, refreshExpiredTiles: false,
        cancelPendingTileRequestsWhileZooming: true, collectResourceTiming: false, preserveDrawingBuffer: false,
        canvasContextAttributes: { antialias: budget.antialias, alpha: false, powerPreference: budget.powerPreference },
        dragPan: resolveDragPanInertia(startZoom), dragRotate: true, pitchWithRotate: true, boxZoom: false,
        touchPitch: true, touchZoomRotate: true, doubleClickZoom: true, scrollZoom: true,
        keyboard: true, fadeDuration: 120, renderWorldCopies: false, attributionControl: false,
      };
      if (isFlat) applyFlatTierMapOptions(mapOpts);
      const map = new window.maplibregl.Map(mapOpts);
      registerMissingStyleImageHandler(map); attachMapAttribution(map);
      this._webglLostCleanup?.();
      this._webglLostCleanup = attachWebglContextLostGuard(map, {
        getDetail: () => ({ activeTier: this.activeTier, renderTier: this.renderTier, layerMode: this.currentLayerMode }),
        onContextLost: () => this._handleWebglContextLost(),
        onContextRestored: () => this._handleWebglContextRestored(),
      });
      try { map.scrollZoom?.setWheelZoomRate?.(1 / 350); map.setPadding?.(resolveDefaultMapCameraPadding(startZoom)); } catch (_) {}
      this._detachEnginePerf();
      this._springWheel = installSpringWheelZoom(map);
      this._touchGesturesCleanup = enhanceMapLibreTouchGestures(map);
      this._tileRetry = createErroredTileRetryController(map);
      this._interaction = createMapInteractionController(map, {
        onSettle: () => this._onMapSettled(map),
        onViewHashSettle: () => this._writeViewHash(map),
        isDynamicDprEnabled: () => shouldUseInteractionDynamicDpr({ budget, isLite, renderTier: this.renderTier, configFlag: this.state?.config?.interaction_dynamic_dpr, perfFlag: this._perfTuningValues?.interaction_dynamic_dpr }),
      });

      this.mlControls = attachGoogleEarthControls(map, this.dom.slotTier1, {
        liteMode: isLite,
        useInlineStarfieldGl: !isFlat,
        disableStarfield: isFlat,
        getStarfieldLayer: () => this.starfieldGlLayer,
        onManualCameraStart: () => this.cinematicCam?.cancelFlightAndOrbit?.(),
        isHintDismissed: (hintId) => Boolean(this.callbacks.isHintDismissed?.(hintId)),
        onDismissHint: (hintId) => this.callbacks.onDismissHint?.(hintId),
        onCameraChange: ({ zoom }) => {
          const showLandmarks = zoom >= 10.5;
          const zBucket = zoom < 10.5 ? Math.floor(zoom * 2) : -1;
          if (showLandmarks !== this._lastShowLandmarks || (zoom < 10.5 && zBucket !== this._lastMarkerZoomBucket)) {
            this._lastShowLandmarks = showLandmarks; this._lastMarkerZoomBucket = zBucket;
            this.refreshMarkerVisibility(map);
          }
        },
      });

      const worldLayer = typeof document !== "undefined" ? document.getElementById("map-layer-world") : null;
      this.geHud = attachGoogleEarthHud(map, worldLayer, {
        onLocalSearch: (q) => searchWorldWonders(q),
        onSearchQuery: (q, onPartial) => this._handleGlobalSearchQuery(q, onPartial),
        onSelectSearchResult: (item) => this._handleSelectSearchResult(item),
        onClearSearchPin: () => this._clearSearchMarker(),
        onManageWishlist: (item, act) => this.callbacks.onManageWishlist?.(item, act),
        onOpenQuickChat: (ctx) => this.callbacks.onOpenQuickChat?.(ctx),
        onMeasureToPlace: (item) => this.measureToPlace(item),
        onOpenStreetViewAt: (item) => this.openStreetViewAt(item?.lat, item?.lng, item?.name || "", item?.place_id || "", item?.city || ""),
        onOpenStreetViewCenter: () => { const c = map.getCenter?.(); this.openStreetViewAt(c?.lat, c?.lng, "当前视野"); },
        onToggleAutoOrbit: () => this.toggleAutoOrbit(),
        onManualCameraStart: () => this.cinematicCam?.cancelFlightAndOrbit?.(),
        onFeelingLucky: () => this.flyToRandomWonder(),
        onSelectLayerMode: (m) => this.setMapLayerMode(m),
        onSelectRouteLineMode: (rm) => this.setRouteLineMode(rm),
        onPreviewOfflineGlobe: () => this.callbacks.onPreviewOfflineGlobe?.(),
        onSelectDetailPreset: (p) => this.setDetailPreset(p),
        onToggleTerrain: () => this.toggleTerrain(),
        onToggleLabels: () => this.toggleLabels(),
        onToggleSatBuildings: () => this.toggleSatelliteBuildings(),
        onToggleClouds: () => this.toggleWeatherClouds(),
        onToggleGraticule: () => this.toggleGraticule(),
        onToggleRealDayNight: () => this.toggleRealDayNight(),
        onOpenPhoto3dGuide: () => this.openPhotorealistic3dGuide(),
        onReplayTour: () => this.callbacks.onReplayTour?.(),
        onToggleMeasure: () => this.toggleMeasureMode(),
        onMeasureUndo: () => this.undoMeasurePoint(),
        onMeasureClear: () => this.clearMeasure(),
        onCursorMove: (ev) => this._handleMeasureCursorMove(ev),
        onLocateUser: () => this.cinematicTargetOrbit(),
        onLocateRole: () => this.cinematicCompanionSwoop(),
        onToggleTilt: () => this.toggle3dTilt(),
        onResetNorth: () => this.resetNorth(),
        onZoomIn: () => this.zoomIn(),
        onZoomOut: () => this.zoomOut(),
        onToast: (m, t, d) => this.callbacks.onToast?.(m, t, d),
        onDismissToast: (m) => this.callbacks.onDismissToast?.(m),
        isOverseasBasemap: () => isOverseasBasemapActive(this._basemapCtx()),
        isBasemapLoaded: () => isBasemapSourceLoaded(this.mlMap),
        getStandaloneUrl: () => this._resolveStandaloneUrl(),
        apiClient, store,
      });

      this._shortcutsCleanup = attachEarthKeyboardShortcuts(worldLayer, {
        onResetNorth: () => this.resetNorth(),
        onTopDown: () => this.mlMap?.easeTo({ pitch: 0, duration: 480 }),
        onToggleTilt: () => this.toggle3dTilt(),
        onResetView: () => this.mlMap?.easeTo({ bearing: 0, pitch: 0, duration: 520 }),
        onFlyToSpace: () => this.flyToSpace(),
        onToggleGraticule: () => this.toggleGraticule(),
        onToggleBaseMapPopover: () => this.geHud?.toggleBaseMapPopover?.(),
        onToggleMeasure: () => this.toggleMeasureMode(),
        onOpenStreetView: () => { const c = map.getCenter?.(); this.openStreetViewAt(c?.lat, c?.lng, "当前视野"); },
        onReplayTour: () => this.callbacks.onReplayTour?.(),
        onEscape: () => { if (this.measureActive) this.toggleMeasureMode(false); if (this.autoOrbiting) this.stopAutoOrbit(); },
      });

      this.cinematicCam.attachUserCancelListeners(map);

      map.on("style.load", () => {
        if (this.mlMap !== map || this._webglContextLost || !isMapStyleAlive(map)) return;
        const flat = this.renderTier === "flat";
        try { map.setProjection?.({ type: flat ? "mercator" : "globe" }); } catch (_) {}
        this.mlReady = true; this._everStyleLoaded = true; this._terrainArcsSynced = false;
        if (!flat && !this._offlineGlobeActive) { this._ensureTerrainAndHillshade(); this._ensureWeatherOverlay(); }
        this._applyLabelsVisibility();
        this._ensureMapLibreVectorLayers();
        this._ensureGraticuleOverlay();
        if (!flat) this._applySolarLighting();
        this._syncMapLibreOverlays();
        this._syncChineseGlobalLabels();
        this._syncMeasureOverlay();
        if (!flat) this._maybeAttachSatelliteStreetBuildings();
        elevateCompanionOverlayLayers(map, { routeLineMode: this.routeLineMode });
        const perfV = this._perfTuningValues || (typeof window !== "undefined" ? window.__MC_PERF_TUNING__?.values : null); if (perfV) this.applyPerformanceTuning(perfV, this._perfTuningSnapshot);
        this._syncHud();
        this._lastShowLandmarks = null; this._lastMarkerZoomBucket = null;
        this.refreshMarkerVisibility(map);
        scheduleBootVeilDismiss(this, map);
        this._webglRecovery?.onStyleLoadAfterRecovery?.(map);
      });

      bindBasemapEvents(this, map);
      watchInitialBasemap(this);
      map.on("click", (ev) => { if (this.measureActive && ev?.lngLat) this.addMeasurePoint(ev.lngLat.lat, ev.lngLat.lng); });
      map.on("error", (ev) => { if (map === this.mlMap) this._handleMapLibreError(ev); });

      this.mlMap = map; this.currentTheme = theme; this._appliedStyleKey = `${theme}|${mode}`;
      this._startSolarRefreshTimer();

      if (typeof window !== "undefined") {
        window.__MC_MAP_DEBUG__ = {
          getMap: () => this.mlMap, getStyleMode: () => this.resolvedStyleMode,
          getActiveTier: () => this.activeTier, getZoom: () => this.mlMap?.getZoom?.() ?? null,
          getMaxZoom: () => this.mlMap?.getMaxZoom?.() ?? null, getBearing: () => this.mlMap?.getBearing?.() ?? null,
          getPitch: () => this.mlMap?.getPitch?.() ?? null,
          isTerrainEnabled: () => Boolean(this.terrainEnabled && !this.terrainDegraded),
          isRealDayNight: () => this.realDayNight,
        };
      }
    } catch (_) {
      if (presetStyleObj) return this._activateTier0Canvas();
      if (this.state?.config?.offline_auto_fallback === false) return showMapLoadChoices(this);
      this._activateTier0("离线手绘地球（初始化回退）", true);
    }
  }

  _basemapCtx() {
    return { activeTier: this.activeTier, offlineGlobeActive: Boolean(this._offlineGlobeActive), resolvedStyleMode: this.resolvedStyleMode, engineTierConfig: this.state?.config?.map_engine_tier || "" };
  }
  _onMapSettled(map = this.mlMap) { runMapSettledTasks(this, map, { isMapStyleAlive, applyZoomMarkerVisibility }); }
  _writeViewHash(map = this.mlMap) {
    const c = map === this.mlMap ? map?.getCenter?.() : null;
    if (c) writeEarthViewHash({ lat: c.lat, lng: c.lng, zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch() });
  }

  _safeSetStyle(styleObj) {
    if (!this.mlMap || !styleObj || this._webglContextLost) return;
    this._tileRetry?.resetAttempts?.();
    beginBasemap(this, styleObj);
    this._lastStyleObj = styleObj; deduplicateStyleDemSources(styleObj);
    try { this.mlMap.setTerrain?.(null); } catch (_) {}
    this._terrainMemo = { key: "off" }; this.mlReady = false; this._streamTotal = 0; this._streamLoaded = 0;
    this.geHud?.updateStreamProgress?.(100, { overseas: isOverseasBasemapActive(this._basemapCtx()) });
    this.mlMap.setStyle(prepareStyleWithPerfTuning(styleObj, this, sanitizeStyleForFlatTier), { diff: false });
  }

  _handleMapLibreError(ev) { handleMapTileError(this, ev); }

  _syncHud() {
    this.mlControls?.setLiteMode?.(Boolean(this.state?.config?.lite_performance_mode));
    this.mlControls?.syncHintVisibility?.(Boolean(this.callbacks.isHintDismissed?.("drag_tilt_hint")));
    this.geHud?.syncHudState?.({
      layerMode: this.currentLayerMode, resolvedStyleMode: this.resolvedStyleMode, detailPreset: this.detailPreset,
      routeLineMode: this.routeLineMode, offlineActive: Boolean(this._offlineGlobeActive),
      terrainEnabled: this.terrainEnabled, terrainDegraded: this.terrainDegraded,
      labelsEnabled: this.labelsEnabled, satBuildingsEnabled: this.satBuildingsEnabled,
      cloudsEnabled: this.cloudsEnabled, graticuleEnabled: this.graticuleEnabled,
      realDayNight: this.realDayNight, autoOrbiting: this.autoOrbiting,
    });
    if (this.activeTier === "tier1_maplibre") {
      this._updateBadge(this._badgeForStyleMode(this.resolvedStyleMode), this.resolvedStyleMode === "raster_fallback");
    }
    this._offlineRecovery?.syncPillHost?.();
    this.callbacks.onHudSync?.({ layerMode: this.currentLayerMode, offlineActive: Boolean(this._offlineGlobeActive) });
  }

  // ==================== 全球地点搜索、知识卡片与地理测距仪 ====================

  async _handleGlobalSearchQuery(query, onPartial = null) {
    const wonders = searchWorldWonders(query), center = this.mlMap?.getCenter?.() || DEFAULT_CENTER;
    if (wonders.length && typeof onPartial === "function") onPartial(wonders);
    let remote = [];
    try {
      const res = await apiClient.searchPoi({ q: query, world_id: this.state?.world?.world_id, lat: Number(center.lat.toFixed(4)), lng: Number(center.lng.toFixed(4)) });
      remote = Array.isArray(res?.results) ? res.results : Array.isArray(res) ? res : [];
    } catch (_) {}
    return distinctSearchResults([...wonders, ...remote]);
  }

  _clearSearchMarker() {
    this._wikiRequest = null;
    this._activeWikiPhotoRevoke?.();
    this._activeWikiPhotoRevoke = null;
    if (this.mlSearchMarker) { this.mlSearchMarker.remove(); this.mlSearchMarker = null; }
  }

  _handleSelectSearchResult(item, { skipFly = false } = {}) {
    if (!hasSearchCoordinates(item)) return;
    const lat = Number(item.lat), lng = Number(item.lng);
    const zoomByKind = { ocean: 4.0, country: 5.2, mountain: 12.2, coordinate: 13.5 };
    if (!skipFly) this.flyTo(lat, lng, Number(item.zoom) || zoomByKind[item.kind] || 14.2);

    this._clearSearchMarker();
    closePhotoStackGallery();
    if (this.mlMap && typeof window !== "undefined" && window.maplibregl) {
      const pinEl = document.createElement("div");
      pinEl.className = "mc-ge-search-pin";
      pinEl.innerHTML = `<span class="mc-ge-search-pin-dot"></span><span class="mc-ge-search-pin-tag"></span>`;
      pinEl.querySelector(".mc-ge-search-pin-tag").textContent = item.name || "搜索位置";
      this.mlSearchMarker = new window.maplibregl.Marker({ element: pinEl, anchor: "top", offset: [0, -7] })
        .setLngLat([lng, lat]).addTo(this.mlMap);
    }

    const snap = this.state?.scene_snapshot;
    const distToRoleKm =
      snap && Number.isFinite(snap.latitude) && Number.isFinite(snap.longitude)
        ? haversineDistanceKm(snap.latitude, snap.longitude, lat, lng) : null;
    const uLoc = resolveUserFocusLatLng(this.state);
    const distToUserKm =
      uLoc && Number.isFinite(Number(uLoc.lat)) && Number.isFinite(Number(uLoc.lng))
        ? haversineDistanceKm(Number(uLoc.lat), Number(uLoc.lng), lat, lng) : null;

    this.geHud?.showKnowledgeCard(item, { distToRoleKm, distToUserKm, blurb: item.blurb || "" });
    this._hydrateKnowledgeCardWiki(item);
  }

  async _hydrateKnowledgeCardWiki(item) {
    const request = this._wikiRequest = { target: store.target, hud: this.geHud };
    const current = () => this._wikiRequest === request && request.target === store.target && request.hud === this.geHud;
    try {
      const wiki = await fetchClientWikiKnowledgeCard({
        lat: Number(item.lat), lng: Number(item.lng), query: item.name || "",
        wikiTitle: item.wikiTitle || "", wikiEnTitle: item.wikiEnTitle || "", apiClient,
      });
      if (!current()) return;
      const image = wiki?.thumbnailUrl && await resolveProxiedImageUrl(wiki.thumbnailUrl, apiClient);
      if (!current()) { image?.revoke?.(); return; }
      this._activeWikiPhotoRevoke = image?.revoke;
      this.geHud?.updateKnowledgeCardWiki?.(item, wiki, image?.url || "");
    } catch (_) {
      if (current()) this.geHud?.updateKnowledgeCardWiki?.(item, null);
    }
  }

  openStreetViewAt(lat, lng, placeName = "", placeId = "", city = "") {
    if (!Number.isFinite(Number(lat)) || !Number.isFinite(Number(lng)) || typeof document === "undefined") return;
    const worldLayer = document.getElementById("map-layer-world");
    if (!worldLayer) return;
    openStreetViewModal(worldLayer, { lat: Number(lat), lng: Number(lng), placeName, placeId, city, apiClient, onToast: this.callbacks.onToast, onOpenQuickChat: this.callbacks.onOpenQuickChat });
  }

  flyToRandomWonder() {
    const wonder = pickRandomWorldWonder(this._lastWonderId);
    this._lastWonderId = wonder.id;
    this._handleSelectSearchResult(wonder, { skipFly: true });
    this.cinematicCam.flyTo(wonder.lat, wonder.lng, Number.isFinite(wonder.zoom) ? wonder.zoom : 13.8, {
      pitch: wonder.pitch ?? 64, bearing: wonder.bearing ?? -20, curve: 1.65, speed: 0.85, duration: 2400,
    });
    this.callbacks.onToast?.(`🎲 随心漫游：飞往「${wonder.name}」`);
  }

  flyToSpace() {
    this.stopAutoOrbit();
    if (!this._hasLiveMlMap) { this.tier0?.flyTo(20, 105, 1.5); return; }
    const c = this.mlMap.getCenter?.() || DEFAULT_CENTER;
    this.cinematicCam.flyTo(c.lat, c.lng, 1.55, { pitch: 0, bearing: 0, curve: 1.45, speed: 0.9, duration: 2400 });
    this.callbacks.onToast?.("🚀 已飞向深空轨道 · 俯瞰完整 3D 地球");
  }

  toggleAutoOrbit() {
    if (this.autoOrbiting) { this.stopAutoOrbit(); this.callbacks.onToast?.("已停止 360° 环绕巡航"); return; }
    if (!this.mlMap || !this.mlReady) return;
    this.cinematicCam.startSmoothOrbit({ degPerSec: 9.2, targetPitch: 62 });
    this.callbacks.onToast?.("🔄 已开启 360° 环绕巡航（轻触地图即自动停止）");
  }

  stopAutoOrbit() { this.cinematicCam.stopOrbit(); }

  cinematicFlyTo(lat, lng, zoom = 14.8, extra = {}) {
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    this.tier0?.flyTo(lat, lng, zoom);
    return this.cinematicCam.flyTo(lat, lng, zoom, extra);
  }

  cinematicTargetOrbit() {
    const focus = resolveUserFocusLatLng(this.state);
    const snap = this.state?.scene_snapshot;
    const lat = focus ? focus.lat : Number(snap?.latitude);
    const lng = focus ? focus.lng : Number(snap?.longitude);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    const label = focus ? focus.label : snap?.place_name || "";
    return this.cinematicCam.cinematicTargetOrbit({ lat, lng, zoom: focus?.zoom ?? 14.6, label });
  }

  cinematicCompanionSwoop() {
    const snap = this.state?.scene_snapshot;
    const pos = resolveCompanionCoords(snap);
    if (!snap || !pos) return null;
    const frame = resolveCompanionFraming(snap, { isSwoop: true });
    const uLoc = resolveUserFocusLatLng(this.state);
    return this.cinematicCam.cinematicCompanionSwoop({
      lat: pos.lat, lng: pos.lng, roleName: snap.role_name || "伙伴", placeName: frame.label,
      userLat: Number.isFinite(Number(uLoc?.lat)) ? Number(uLoc.lat) : null,
      userLng: Number.isFinite(Number(uLoc?.lng)) ? Number(uLoc.lng) : null,
      isLongHaulTransit: frame.isLongHaul, targetZoom: frame.zoom, targetPitch: frame.pitch,
    });
  }

  _syncRouteOverlays(map = this.mlMap, { skipElevate = false } = {}) {
    if (!map || !this.mlReady || this._webglContextLost || !isMapStyleAlive(map) || !this.state) return;
    syncRouteLineModeAnd3dArcs(map, this.arcs3dLayer, this.state, {
      routeLineMode: this.routeLineMode, hoveredRouteKey: this.hoveredRouteKey, skipElevate, geoMemo: this._geoMemo,
      currentLayerMode: this.currentLayerMode, liteMode: Boolean(this.state?.config?.lite_performance_mode),
      isFlatTier: this.renderTier === "flat", webglContextLost: this._webglContextLost,
      onFlyTo: (la, ln, zm) => this.flyTo(la, ln, zm),
    });
  }

  setRouteLineMode(nextMode, { persist = true, silent = false } = {}) {
    const mode = normalizeRouteLineMode(nextMode);
    if (mode === this.routeLineMode) return;
    if (persist && this.callbacks.onRouteLineModeChange) return this.callbacks.onRouteLineModeChange(mode, { silent });
    this.routeLineMode = mode;
    this._syncRouteOverlays();
    this._syncHud();
  }

  setHoveredRouteKey(routeKey = null) {
    const next = routeKey ? String(routeKey) : null;
    if (next === this.hoveredRouteKey) return;
    this.hoveredRouteKey = next;
    this.tier0?.setHoveredRouteKey?.(next);
    if (this.mlMap && this.mlReady && this.state) {
      const { edgeFeatures, distFeatures } = buildStateOverlayGeoJson(this.state, greatCircleGeoCoords, { hoveredRouteKey: this.hoveredRouteKey });
      setSourceDataIfChanged(this.mlMap, "mc-edges", { type: "FeatureCollection", features: edgeFeatures }, this._geoMemo);
      setSourceDataIfChanged(this.mlMap, "mc-distance-arc", { type: "FeatureCollection", features: distFeatures }, this._geoMemo);
      this._syncRouteOverlays();
    }
  }

  syncUserAvatarPin() {
    const el = this.mlUserMarker?.getElement?.();
    if (!el || !this.state) return;
    updateUserPinElement(el, {
      avatarSrc: this.state.resolvedUserAvatarSrc || "",
      mode: this.state.config?.user_avatar_mode || this.state.user_avatar?.mode || "auto_qq",
    });
  }

  toggleMeasureMode(forceVal = null) {
    this.measureActive = forceVal === null ? !this.measureActive : Boolean(forceVal);
    this.mlMap?.getCanvas?.()?.classList?.toggle("is-measuring", this.measureActive);
    this._syncMeasureOverlay();
    if (this.measureActive) this.callbacks.onToast?.("测距模式已开启：在地球上依次点击两点即可测距");
  }
  addMeasurePoint(lat, lng) { if (Number.isFinite(lat) && Number.isFinite(lng)) { this.measurePoints.push({ lat, lng }); this._syncMeasureOverlay(); } }
  undoMeasurePoint() { this.measurePoints.pop(); this._syncMeasureOverlay(); }
  clearMeasure() { this.measurePoints = []; this.measureActive = false; this.mlMap?.getCanvas?.()?.classList?.remove("is-measuring"); this._syncMeasureOverlay(); }
  measureToPlace(item) {
    if (!item || !Number.isFinite(Number(item.lat)) || !Number.isFinite(Number(item.lng))) return;
    const snap = this.state?.scene_snapshot;
    this.measureActive = true;
    this.measurePoints = [{ lat: snap?.latitude ?? DEFAULT_CENTER.lat, lng: snap?.longitude ?? DEFAULT_CENTER.lng }, { lat: Number(item.lat), lng: Number(item.lng) }];
    this._syncMeasureOverlay();
    this.callbacks.onToast?.(`测距完成：距「${item.name}」约 ${formatDistanceZh(computeGeodesicPathDistanceKm(this.measurePoints, haversineDistanceKm))}`);
  }
  _handleMeasureCursorMove(ev) {
    if (!this.measureActive || !this.measurePoints.length || !ev?.lngLat || !ev?.point) { this.geHud?.updateMeasureCursorPill?.({ visible: false }); return; }
    const last = this.measurePoints[this.measurePoints.length - 1];
    this.geHud?.updateMeasureCursorPill?.({ visible: true, x: ev.point.x, y: ev.point.y, segKm: haversineDistanceKm(last.lat, last.lng, ev.lngLat.lat, ev.lngLat.lng) });
    this.mlMap?.getSource?.("mc-measure-cursor")?.setData({
      type: "FeatureCollection",
      features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: greatCircleGeoCoords(last.lat, last.lng, ev.lngLat.lat, ev.lngLat.lng, 20) } }],
    });
  }
  _syncMeasureOverlay() {
    const totalKm = computeGeodesicPathDistanceKm(this.measurePoints, haversineDistanceKm);
    const perimeterKm = this.measurePoints.length >= 3 ? computeClosedPerimeterKm(this.measurePoints, haversineDistanceKm) : totalKm;
    const areaKm2 = this.measurePoints.length >= 3 ? computeSphericalPolygonAreaKm2(this.measurePoints) : 0;
    const elevationSamples = this.mlMap && this.mlReady ? sampleTerrainElevationPath(this.mlMap, this.measurePoints, greatCircleGeoCoords, 24) : [];
    this.geHud?.updateMeasureState?.({ active: this.measureActive, points: this.measurePoints, totalKm, perimeterKm, areaKm2, elevationSamples });
    if (this.mlMap && this.mlReady) syncMeasureVectorSources(this.mlMap, this.measurePoints, this.measureActive, greatCircleGeoCoords);
  }

  _resolveStandaloneUrl() {
    return computeReachableStandaloneUrl({
      scope: this.state?.scope,
      standaloneEnabled: this.state?.standalone_enabled !== false && (!apiClient.isDashboardHost || this.state?.standalone_available === true),
      tunnelUrl: this.state?.tunnel?.public_url || "",
      standalonePort: Number(this.state?.standalone_port ?? this.state?.config?.standalone_port) || 18768,
      isDashboardHost: apiClient.isDashboardHost,
    });
  }

  // ==================== 3D 山体地形 / 中文双语注记 / 卫星立体建筑 / 太阳昼夜 ====================

  _ensureTerrainAndHillshade() {
    const map = this.mlMap;
    if (!map || !this.mlReady || this._webglContextLost || !isMapStyleAlive(map)) return;
    const rw = (u) => rewriteSingleUrl(u, apiClient.isDashboardHost, apiClient.directLoopbackBase);
    if (!map.getSource("world-terrain-dem")) {
      try { map.addSource("world-terrain-dem", { type: "raster-dem", tiles: [rw("/api/tiles/aws_terrarium/{z}/{x}/{y}")], tileSize: 256, encoding: "terrarium", minzoom: 5, maxzoom: 12 }); } catch (_) { this.terrainDegraded = true; }
    }
    if (map.getLayer?.("world-terrain-hillshade")?.source === "world-hillshade-dem" && !map.getSource("world-hillshade-dem") && this.terrainEnabled && !this._gpuBudget?.skipHillshadeDem) {
      try { map.addSource("world-hillshade-dem", { type: "raster-dem", tiles: [rw("/api/tiles/terrain/{z}/{x}/{y}")], tileSize: 256, encoding: "terrarium", minzoom: 6, maxzoom: 11 }); } catch (_) {}
    }
    this._applyTerrainState();
  }

  _applyTerrainState() { applyTerrainStateForEngine(this, this.mlMap, { isMapStyleAlive }); }

  toggleTerrain(forceValue = null) {
    this.terrainEnabled = forceValue === null ? !this.terrainEnabled : Boolean(forceValue);
    if (this.terrainEnabled) { this.terrainDegraded = false; this._terrainErrorCount = 0; this._terrainArcsSynced = false; this._ensureTerrainAndHillshade(); }
    safeStorageSet(PREF_KEYS.terrain, this.terrainEnabled ? "1" : "0");
    this._applyTerrainState(); this._maybeResyncTerrainArcs(); this._syncHud();
    this.callbacks.onToast?.(this.terrainEnabled ? "已开启免费 3D 山体地形高程" : "已关闭 3D 地形起伏");
  }

  _maybeResyncTerrainArcs(map = this.mlMap) {
    if (!map || !this.mlReady || !this.state || !this.arcs3dLayer || this._terrainArcsSynced) return false;
    if (!this._terrainMeshActive || !this.terrainEnabled || this.terrainDegraded) return false;
    let demReady = false;
    try { demReady = Boolean(map.isSourceLoaded?.("world-terrain-dem")); } catch (_) {}
    if (!demReady && typeof map.queryTerrainElevation === "function") {
      const pos = resolveCompanionCoords(this.state?.scene_snapshot);
      if (pos) { try { demReady = Number(map.queryTerrainElevation([pos.lng, pos.lat], { exaggerated: true }) || 0) > 0; } catch (_) {} }
    }
    if (!demReady) return false;
    this._terrainArcsSynced = true;
    this._syncRouteOverlays(map);
    return true;
  }

  _applyLabelsVisibility() {
    const map = this.mlMap;
    if (!map || !this.mlReady) return;
    const vis = this.labelsEnabled ? "visible" : "none";
    for (const lid of ["world-ref-transport", "world-ref-labels", "world-fallback-labels-fb"]) {
      if (map.getLayer(lid)) { try { map.setLayoutProperty(lid, "visibility", vis); } catch (_) {} }
    }
    elevateCompanionOverlayLayers(map, { routeLineMode: this.routeLineMode });
  }
  _syncChineseGlobalLabels() {}
  _swapToFallbackLabels() {
    if (!this.mlMap || !this.mlReady) return;
    attachFallbackLabelsLayer(this.mlMap, { layerMode: this.currentLayerMode, labelsEnabled: this.labelsEnabled, tpl: (s) => rewriteSingleUrl(`/api/tiles/${s}/{z}/{x}/{y}`, apiClient.isDashboardHost, apiClient.directLoopbackBase) });
  }
  _ensureWeatherOverlay() {
    if (!this.mlMap || !this.mlReady) return;
    syncWeatherOverlayLayers(this.mlMap, this.cloudsEnabled, (s) => rewriteSingleUrl(`/api/tiles/${s}/{z}/{x}/{y}`, apiClient.isDashboardHost, apiClient.directLoopbackBase));
  }
  toggleWeatherClouds(forceValue = null) {
    this.cloudsEnabled = forceValue === null ? !this.cloudsEnabled : Boolean(forceValue);
    safeStorageSet(PREF_KEYS.clouds, this.cloudsEnabled ? "1" : "0");
    this._ensureWeatherOverlay(); this._syncHud();
    this.callbacks.onToast?.(this.cloudsEnabled ? "已叠加 NASA 实时云层与 30 分钟降水雷达" : "已关闭实时云层与降水叠加");
  }
  _ensureGraticuleOverlay() { if (this.mlMap && this.mlReady) this.mlGraticuleMarkers = syncGraticuleOverlayLayers(this.mlMap, this.graticuleEnabled, this.mlGraticuleMarkers, { layerMode: this.currentLayerMode }); }
  toggleGraticule(forceValue = null) {
    this.graticuleEnabled = forceValue === null ? !this.graticuleEnabled : Boolean(forceValue);
    safeStorageSet(PREF_KEYS.graticule, this.graticuleEnabled ? "1" : "0");
    this._ensureGraticuleOverlay(); this._syncHud();
    this.callbacks.onToast?.(this.graticuleEnabled ? "已开启自适应经纬度网格与参考纬线" : "已隐藏经纬网格");
  }

  setDetailPreset(presetId = "explore") {
    const cfg = DETAIL_PRESET_CONFIGS[presetId] || DETAIL_PRESET_CONFIGS.explore;
    this.detailPreset = cfg.id;
    safeStorageSet(PREF_KEYS.detailPreset, cfg.id);
    if (cfg.labelsEnabled !== null) { this.labelsEnabled = cfg.labelsEnabled; safeStorageSet(PREF_KEYS.labels, this.labelsEnabled ? "1" : "0"); this._applyLabelsVisibility(); }
    if (cfg.satBuildingsEnabled !== null) { this.satBuildingsEnabled = cfg.satBuildingsEnabled; safeStorageSet(PREF_KEYS.satBuildings, this.satBuildingsEnabled ? "1" : "0"); this._maybeAttachSatelliteStreetBuildings(); }
    this._syncHud();
    this.callbacks.onToast?.(`细节预设：${cfg.label}（${cfg.desc}）`);
  }

  toggleLabels(forceValue = null) {
    this.labelsEnabled = forceValue === null ? !this.labelsEnabled : Boolean(forceValue);
    this.detailPreset = "custom";
    safeStorageSet(PREF_KEYS.labels, this.labelsEnabled ? "1" : "0");
    safeStorageSet(PREF_KEYS.detailPreset, "custom");
    this._applyLabelsVisibility(); this._syncHud();
    this.callbacks.onToast?.(this.labelsEnabled ? "已开启中文双语地名与路网注记" : "已切换为纯净无字卫星画面");
  }

  _maybeAttachSatelliteStreetBuildings() {
    const map = this.mlMap;
    if (!map || !this.mlReady || this.currentLayerMode === "vector3d") return;
    const vis = this.satBuildingsEnabled ? "visible" : "none";
    if (map.getLayer("mc-buildings-extrusion")) { try { map.setLayoutProperty("mc-buildings-extrusion", "visibility", vis); } catch (_) {} }
    const paint = buildSatellite3dBuildingPaint(this.currentLayerMode);
    if (this._cachedOfmBuildingSource && !map.getSource("mc-sat-ofm-buildings")) {
      try {
        map.addSource("mc-sat-ofm-buildings", { ...this._cachedOfmBuildingSource });
        map.addLayer({
          id: "mc-sat-ofm-3d-buildings", type: "fill-extrusion", source: "mc-sat-ofm-buildings",
          "source-layer": "building", minzoom: 15.0, layout: { visibility: vis },
          filter: ["!=", ["get", "hide_3d"], true], paint,
        });
      } catch (_) {}
    } else if (map.getLayer("mc-sat-ofm-3d-buildings")) {
      try {
        map.setLayoutProperty("mc-sat-ofm-3d-buildings", "visibility", vis);
        map.setPaintProperty("mc-sat-ofm-3d-buildings", "fill-extrusion-color", paint["fill-extrusion-color"]);
        map.setPaintProperty("mc-sat-ofm-3d-buildings", "fill-extrusion-opacity", 1.0);
      } catch (_) {}
    }
    elevateCompanionOverlayLayers(map, { routeLineMode: this.routeLineMode });
  }

  toggleSatelliteBuildings(forceValue = null) {
    this.satBuildingsEnabled = forceValue === null ? !this.satBuildingsEnabled : Boolean(forceValue);
    safeStorageSet(PREF_KEYS.satBuildings, this.satBuildingsEnabled ? "1" : "0");
    this._maybeAttachSatelliteStreetBuildings(); this._syncHud();
    this.callbacks.onToast?.(this.satBuildingsEnabled ? "街道视角 (z≥15) 已开启 3D 立体建筑" : "已关闭卫星底图 3D 建筑叠加");
  }

  _startSolarRefreshTimer() {
    if (this._solarTimer) { clearInterval(this._solarTimer); this._solarTimer = null; }
    if (this._viewHidden || this._webglPaused) return;
    this._solarTimer = setInterval(() => {
      if ((typeof document !== "undefined" && document.hidden) || this._viewHidden || this._webglPaused) return;
      if (this.activeTier === "tier1_maplibre" && this.mlReady) this._applySolarLighting();
    }, 60000);
  }

  _applySolarLighting(nowDate = new Date()) {
    if (!this.mlMap || !this.mlReady || this._webglContextLost || !isMapStyleAlive(this.mlMap)) return null;
    this.defaultCenter = DEFAULT_CENTER;
    return applySolarLightingToMap(this.mlMap, this, nowDate);
  }

  toggleRealDayNight(forceValue = null) {
    this.realDayNight = forceValue === null ? !this.realDayNight : Boolean(forceValue);
    safeStorageSet(PREF_KEYS.realDayNight, this.realDayNight ? "1" : "0");
    this._applySolarLighting(); this._syncHud();
    this.callbacks.onToast?.(
      this.realDayNight ? "已开启真实昼夜太阳光照（同步世界时间）" : "已切换至常亮清晰视图（夜间城市也明亮可见）"
    );
  }

  async setMapLayerMode(mode = "vector3d", { silent = false, persistServer = true, recovering = false } = {}) {
    const clean = normalizeClientMapLayerMode(mode, "vector3d");
    if (this.renderTier === "text") return false;
    const guard = resolveModeConflictGuardrails({ nextMode: clean, cloudsEnabled: this.cloudsEnabled });
    const request = this._beginStyleChange();
    const confirm = () => {
      if (guard.cloudsEnabled !== this.cloudsEnabled) {
        this.cloudsEnabled = guard.cloudsEnabled;
        safeStorageSet(PREF_KEYS.clouds, this.cloudsEnabled ? "1" : "0");
      }
      this.currentLayerMode = clean;
      this.labelsFallbackApplied = false; this._labelErrorCount = 0;
      safeStorageSet(PREF_KEYS.layerMode, clean);
      if (persistServer !== false) this._layerPrefSync?.push?.(clean);
      else this._layerPrefSync?.cancel?.();
    };
    if (typeof document !== "undefined") { document.getElementById("map-layer-world")?.classList.add("is-active"); document.getElementById("map-layer-custom")?.classList.remove("is-active"); }
    if ((this.activeTier === "tier1_maplibre" || this._offlineGlobeActive) && this.mlMap) {
      const theme = displayTheme(this.state);
      const map = this.mlMap;
      const styleObj = await this._fetchNormalizedStyle(theme, clean);
      if (request !== this._styleRequest || map !== this.mlMap) return false;
      if (styleObj) {
        if (recovering && (this._viewHidden || this.renderTier === "text")) return false;
        const restore = recovering ? snapshotOfflineGlobe(this) : null;
        this._offlineGlobeActive = false; this.activeTier = "tier1_maplibre";
        if (!recovering) this._offlineRecovery?.exitOfflineFallback?.({ resetBackoff: persistServer !== false });
        const meta = styleObj.metadata || {};
        this.resolvedStyleMode = meta.mc_style_mode || clean;
        const maxZ = Number(meta.mc_max_zoom) || (this.resolvedStyleMode === "vector3d" ? 18.2 : 19.0);
        this._appliedStyleKey = `${theme}|${clean}`;
        this.mlMap.setMaxZoom(maxZ);
        if (this.mlMap.getZoom() > maxZ) this.mlMap.setZoom(maxZ);
        this._tileErrorCount = 0;
        try { this._safeSetStyle(styleObj); } catch (error) { restoreOfflineGlobe(this, restore); throw error; }
        if (recovering) {
          const ready = await waitForBasemap(this);
          if (request !== this._styleRequest || map !== this.mlMap) return false;
          if (!ready) {
            restoreOfflineGlobe(this, restore);
            return false;
          }
        }
        confirm();
        this._syncHud();
        if (!silent) this.callbacks.onToast?.(guard.notice || MAP_LAYER_SWITCH_TOASTS[clean] || MAP_LAYER_SWITCH_TOASTS.satellite);
        return true;
      }
      return false;
    }
    confirm();
    if (!this.mlMap && this.activeTier === "tier0_offline") {
      await this._activateTier1MapLibre({ silent });
      this._syncHud();
      return this.activeTier === "tier1_maplibre" && Boolean(this.mlMap) && !this._offlineGlobeActive;
    }
    this._syncHud();
    return true;
  }
  retryOnlineEarth() { return this._offlineRecovery?.attemptOnlineRecovery?.({ trigger: "manual" }); }

  // ==================== 相机控制、抛物线飞越与矢量图层 ====================

  toggle3dTilt() {
    if (!this._hasLiveMlMap) return;
    const isTilted = this.mlMap.getPitch() > 8;
    this.mlMap.easeTo({ pitch: isTilted ? 0 : 62, bearing: isTilted ? 0 : -18, duration: this.state?.config?.lite_performance_mode ? 240 : 680 });
  }
  resetNorth() { if (this._hasLiveMlMap) this.mlMap.easeTo({ bearing: 0, duration: 480 }); }
  zoomIn() {
    if (!this._hasLiveMlMap) { if (this.tier0) this.tier0.targetZoom = Math.min(16.5, this.tier0.targetZoom + 1.2); return; }
    this.mlMap.easeTo({ zoom: Math.min(this.mlMap.getMaxZoom(), this.mlMap.getZoom() + 1.15), duration: 300 });
  }
  zoomOut() {
    if (!this._hasLiveMlMap) { if (this.tier0) this.tier0.targetZoom = Math.max(1.3, this.tier0.targetZoom - 1.2); return; }
    const next = Math.max(this.mlMap.getMinZoom(), this.mlMap.getZoom() - 1.15);
    const opts = { zoom: next, duration: 300 };
    if (next < 5.5 && this.mlMap.getPitch() > 14) { opts.pitch = 6; opts.bearing = 0; }
    this.mlMap.easeTo(opts);
  }
  nudgeBearing(deltaDeg = 28) { if (this._hasLiveMlMap) this.mlMap.easeTo({ bearing: this.mlMap.getBearing() + deltaDeg, duration: 320 }); }
  nudgePitch(deltaDeg = 15) { if (this._hasLiveMlMap) this.mlMap.easeTo({ pitch: Math.max(0, Math.min(80, this.mlMap.getPitch() + deltaDeg)), duration: 320 }); }
  _startArcPulseLoop() {}
  _stopArcPulseLoop() {}

  flyToGlobe() {
    if (!this._hasLiveMlMap) { this.tier0?.flyTo(35, 68, 2.1); return; }
    const snap = this.state?.scene_snapshot;
    const arc = this.state?.scope === "group" ? null : snap?.distance_arc;
    const rect = this.mlMap.getContainer?.()?.getBoundingClientRect?.();
    this.mlMap.flyTo(computeGlobeFramingOptions({
      snap, arc, defaultCenter: DEFAULT_CENTER,
      viewportWidth: rect?.width || (typeof window !== "undefined" ? window.innerWidth : 1280),
      viewportHeight: rect?.height || (typeof window !== "undefined" ? window.innerHeight : 800),
      liteMode: Boolean(this.state?.config?.lite_performance_mode),
    }));
  }

  _ensureMapLibreVectorLayers() {
    if (!this.mlMap || !this.mlReady) return;
    this._lastSolarSig = ""; this._lastTerminatorSig = ""; this._lastHillshadeSig = ""; this._geoMemo?.clear?.();
    const flatMode = this.renderTier === "flat";
    ensureBaseVectorOverlayLayers(this.mlMap, { currentLayerMode: this.currentLayerMode, satBuildingsEnabled: this.satBuildingsEnabled, flatMode });
    if (!flatMode) mountGlobeCustomGlLayers(this.mlMap, this);
    else { this.arcs3dLayer = null; this.transitVehiclesLayer = null; this.terminatorGlLayer = null; this.atmosphereGlLayer = null; this.fogGlLayer = null; this.starfieldGlLayer = null; }
  }

  _clearAllMarkers() {
    for (const item of this.mlLandmarkEntries) { try { item.marker.remove(); } catch (_) {} }
    for (const item of this.mlCityEntries) { try { item.marker.remove(); } catch (_) {} }
    for (const m of this.mlPhotoMarkers) { try { m.remove(); } catch (_) {} }
    this.mlLandmarkEntries = []; this.mlCityEntries = []; this.mlPhotoMarkers = [];
    this._mlPhotoEntries = []; this._mlMarkerMap = null;
    if (this.mlRoleMarker) { try { this.mlRoleMarker.remove(); } catch (_) {} this.mlRoleMarker = null; }
    if (this.mlUserMarker) { try { this.mlUserMarker.remove(); } catch (_) {} this.mlUserMarker = null; }
    this._mlRoleMeta = null; this._mlUserMeta = null;
  }

  refreshMarkerVisibility(map = this.mlMap) {
    if (!map || map !== this.mlMap || this._webglContextLost) return;
    applyZoomMarkerVisibility(map, this.mlLandmarkEntries, this.mlCityEntries, {
      roleMarker: this.mlRoleMarker, userMarker: this.mlUserMarker,
      selectedPlaceId: this.state?.selectedPlaceId, editMode: Boolean(this.state?.workshopEditMode),
    });
  }

  _syncMapLibreOverlays() {
    const map = this.mlMap;
    if (!map || !this.mlReady || this._webglContextLost || !isMapStyleAlive(map) || !this.state) return;
    const snap = this.state.scene_snapshot;
    const { placeMap, edgeFeatures, distFeatures, fogFeatures, bldgFeatures } = buildStateOverlayGeoJson(this.state, greatCircleGeoCoords, { hoveredRouteKey: this.hoveredRouteKey });
    const fc = (features) => ({ type: "FeatureCollection", features });
    setSourceDataIfChanged(map, "mc-edges", fc(edgeFeatures), this._geoMemo);
    setSourceDataIfChanged(map, "mc-distance-arc", fc(distFeatures), this._geoMemo);
    this._startArcPulseLoop(distFeatures.length > 0);
    setSourceDataIfChanged(map, "mc-fog-zones", fc(fogFeatures), this._geoMemo);
    setSourceDataIfChanged(map, "mc-buildings-3d", fc(bldgFeatures), this._geoMemo);
    syncFogOfWarOverlay(map, this.state, {
      fogGlLayer: this.fogGlLayer, currentLayerMode: this.currentLayerMode, liteMode: Boolean(this.state?.config?.lite_performance_mode),
    });
    this._syncRouteOverlays(map, { skipElevate: true });
    elevateCompanionOverlayLayers(map, { routeLineMode: this.routeLineMode });

    syncMapMarkers(this, map, { snap, placeMap, rolePos: resolveCompanionCoords(snap) });
    this.refreshMarkerVisibility(map);
  }

  // ==================== 国内直连 & 照片级 3D 实景 ====================

  async _activateTier2ChinaDirect({ silent = false } = {}) {
    const cfg = this.state?.config || {}, provider = cfg.china_provider || "amap";
    const amapProxyReady = Boolean(cfg.amap_proxy_available || this.state?.engine_status?.tiers?.tier2_china_direct?.amap_proxy_available);
    const hasOwnAmap = Boolean(cfg.amap_js_key);
    const hasKey = Boolean((provider === "amap" && (hasOwnAmap || amapProxyReady)) || (provider === "tianditu" && cfg.tianditu_token));
    const snap = this.state?.scene_snapshot, uLoc = this.state?.user_live_context?.location;
    const gcjPreview = uLoc?.available && Number.isFinite(uLoc.gcj02_lat)
      ? { lat: uLoc.gcj02_lat, lng: uLoc.gcj02_lng } : snap ? wgs84ToGcj02(snap.latitude, snap.longitude) : null;
    if (!hasKey) {
      if (!silent) this.callbacks.onToast?.(`国内直连地图（${provider === "amap" ? "高德地图" : "天地图"}）尚未填写密钥，已自动切换至免费 3D 卫星地球`, "warn");
      await this._activateTier1MapLibre({ silent: true });
      this._updateBadge(this.activeTier === "tier1_maplibre" ? "免费 3D 地球（未配国内密钥）" : "离线手绘地球", true);
      return;
    }
    await this._activateTier1MapLibre({ silent: true });
    this._updateBadge(
      provider === "amap" && !hasOwnAmap && amapProxyReady ? "国内直连地图 · 已复用高德服务"
        : provider === "amap" && gcjPreview ? "国内直连地图 · 高德精准纠偏" : "国内直连地图 · 天地图",
      false
    );
  }
  openPhotorealistic3dGuide() { return openPhotorealistic3dGuideForEngine(this, buildPhotorealistic3dSheet); }
  closePhotorealistic3dGuide() { if (this._photo3dSheetEl) { this._photo3dSheetEl.remove(); this._photo3dSheetEl = null; } }
  _destroyCesiumViewer() { if (this.cesiumViewer) { try { this.cesiumViewer.destroy?.(); } catch (_) {} this.cesiumViewer = null; } }
  _activateTier3Google3D({ silent = false } = {}) {
    return activateTier3Google3D(this, { apiClient, mountCesiumPhotorealisticGlobe, defaultCenter: DEFAULT_CENTER, silent });
  }

  // ==================== 公共更新、抛物线飞越与清理 ====================

  updateState(state, reason) {
    this.state = state;
    this.tier0?.setState(state);
    const nextRouteMode = normalizeRouteLineMode(state?.ui_prefs?.route_line_mode || state?.config?.route_line_mode || this.routeLineMode);
    if (nextRouteMode !== this.routeLineMode) this.routeLineMode = nextRouteMode;
    if (reason === "user_avatar") { this.syncUserAvatarPin(); return; }
    if (reason === "presence_tick" && this.mlReady && isMapStyleAlive(this.mlMap) && (this.activeTier === "tier1_maplibre" || this._offlineGlobeActive)) {
      if (this._isMapBusy()) { this._deferredOverlaySync = true; return; }
      const snap = state?.scene_snapshot, rolePos = resolveCompanionCoords(snap);
      if (snap && rolePos) {
        this._syncRouteOverlays(this.mlMap);
        reconcileRoleMarker(this, this.mlMap, { snap, rolePos, placeMap: new Map((state.places || []).map((p) => [p.place_id, p])), avatarSrc: resolveSafeAvatarSrc(state, snap, apiClient), onSelectPlace: (p) => this.callbacks.onSelectPlace?.(p) });
      }
      return;
    }
    const nextTheme = displayTheme(state);
    if (this._webglContextLost) return;
    if (this._offlineGlobeActive && this.mlMap && isMapStyleAlive(this.mlMap) && nextTheme !== this.currentTheme) {
      this.currentTheme = nextTheme;
      activateOfflineGlobeMode(this, { label: this.activeLabel, isFallback: this.isFallback, silent: true }).catch(() => {});
    } else if (this.activeTier === "tier1_maplibre" && this.mlMap && isMapStyleAlive(this.mlMap) && nextTheme !== this.currentTheme) {
      this.currentTheme = nextTheme;
      const mode = this.currentLayerMode || "satellite";
      const request = this._beginStyleChange();
      this._fetchNormalizedStyle(nextTheme, mode).then((styleObj) => {
        if (request !== this._styleRequest) return;
        if (styleObj && this.mlMap && !this._webglContextLost) { this._appliedStyleKey = `${nextTheme}|${mode}`; this._safeSetStyle(styleObj); }
      }).catch(() => {});
    }
    if (this.activeTier === "tier1_maplibre" || this._offlineGlobeActive) {
      if (this.mlReady && isMapStyleAlive(this.mlMap)) {
        if (this._isMapBusy()) this._deferredOverlaySync = true;
        else {
          this._syncMapLibreOverlays();
          if (this.renderTier !== "flat") this._applySolarLighting();
        }
      }
      this._syncHud();
    }
    if (reason === "bootstrap" || reason === "world_switch") {
      const snap = state?.scene_snapshot;
      const pos = resolveCompanionCoords(snap);
      if (snap && pos) {
        const frame = resolveCompanionFraming(snap, { defaultZoom: state?.world?.default_center?.zoom || 14.2 });
        this.flyTo(pos.lat, pos.lng, frame.zoom, { pitch: frame.pitch, bearing: frame.bearing });
      }
    }
  }

  flyTo(lat, lng, zoom = 14.5, extra = {}) {
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return;
    this.tier0?.flyTo(lat, lng, zoom);
    if ((this.activeTier === "tier1_maplibre" || this._offlineGlobeActive) && this.mlMap) {
      this.cinematicCam.flyTo(lat, lng, zoom, extra);
    }
  }

  applyPerformanceTuning(values = {}, snapshot = null) { return applyMapEnginePerformanceTuning(this, values, snapshot); }

  resize() {
    this.tier0?.resize();
    if (!this._webglContextLost && isMapStyleAlive(this.mlMap)) { try { this.mlMap?.resize?.(); } catch (_) {} }
    try { this.cesiumViewer?.resize?.(); } catch (_) {}
    this.geHud?.updateTelemetry?.();
  }

  destroy() {
    this._beginStyleChange();
    this._layerPrefSync?.cancel?.(); this._offlineRecovery?.destroy?.();
    this._webglRecovery?.destroy?.(); this._webglHooksCleanup?.();
    this.tier0?.stop(); this.cinematicCam.destroy(); this._stopArcPulseLoop(); removeNavEtaPillDom();
    this._clearSearchMarker();
    closePhotoStackGallery();
    this.closePhotorealistic3dGuide(); this._destroyCesiumViewer(); this._detachEnginePerf();
    teardownMapLibreInstance(this, detachGraticuleOverlay);
  }
}
