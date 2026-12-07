/**
 * 陪伴地图 · 轻量 2D 渲染档辅助、WebGL 上下文丢失守护与按需导航 ETA 玻璃浮标
 * ----------------------------------------------------------------------------
 * 1. `normalizeRenderTier` / `sanitizeStyleForFlatTier` / `applyFlatTierMapOptions`:
 *    支持 `renderTier === "flat"` 以 Mercator 平面 2D、低功耗上下文初始化 MapLibre，
 *    跳过 3D 地形、建筑挤出、天空大气与 WebGL 自定义图层。
 * 2. `attachWebglContextLostGuard`:
 *    监听 `webglcontextlost`，派发 `mc:webgl-context-lost` 自定义事件并触发安全降级。
 * 3. `syncNavEtaPillDom`:
 *    仅在活跃通勤或悬停/选中路线预览时呈现克制的玻璃 ETA 导航胶囊，静息态严格隐藏。
 */

import { buildActiveRouteNavPillData } from "./route-geometry.js";
import { isMapStyleAlive } from "./webgl-recovery.js";

export function normalizeRenderTier(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  if (clean === "flat" || clean === "tier2" || clean === "2d") return "flat";
  if (clean === "text" || clean === "tier1" || clean === "minimal") return "text";
  return "full";
}

export function sanitizeStyleForFlatTier(styleObj) {
  if (!styleObj || typeof styleObj !== "object") return styleObj;
  const layers = Array.isArray(styleObj.layers)
    ? styleObj.layers.filter((lyr) => lyr && lyr.type !== "fill-extrusion" && lyr.type !== "hillshade")
    : [];
  const next = { ...styleObj, projection: { type: "mercator" }, layers };
  delete next.sky;
  delete next.terrain;
  return next;
}

export function applyFlatTierMapOptions(mapOpts) {
  if (!mapOpts || typeof mapOpts !== "object") return mapOpts;
  mapOpts.pitch = 0;
  mapOpts.maxPitch = 0;
  mapOpts.bearing = 0;
  mapOpts.pixelRatio = 1;
  mapOpts.dragRotate = false;
  mapOpts.pitchWithRotate = false;
  mapOpts.touchPitch = false;
  mapOpts.maxTileCacheSize = Math.min(Number(mapOpts.maxTileCacheSize) || 256, 192);
  mapOpts.canvasContextAttributes = {
    antialias: false,
    alpha: true,
    powerPreference: "low-power",
  };
  return mapOpts;
}

export const FLAT_TIER_HIDDEN_LAYER_IDS = Object.freeze([
  "mc-3d-parabolic-arcs",
  "mc-3d-arcs-gl",
  "mc-3d-transit-vehicles",
  "mc-3d-transit-vehicles-gl",
  "mc-solar-terminator-gl",
  "mc-globe-atmosphere-gl",
  "mc-fog-of-war-gl",
  "building-3d",
  "mc-buildings-extrusion",
  "mc-sat-ofm-3d-buildings",
  "world-terrain-hillshade",
  "mc-solar-twilight-outer",
  "mc-solar-twilight-fill",
  "mc-solar-night-fill",
  "mc-solar-sunset-rim",
]);

export function applyFlatTierToLiveMap(engine) {
  const map = engine?.mlMap || null;
  if (engine?._webglContextLost) return;
  if (engine && "mlReady" in engine && !engine.mlReady) return;
  try { engine?.arcs3dLayer?.setArcs?.([], { enabled: false }); } catch (_) {}
  try { engine?.transitVehiclesLayer?.setVehicles?.([], { enabled: false }); } catch (_) {}
  try { engine?.terminatorGlLayer?.updateSolar?.({ visible: false }); } catch (_) {}
  try { engine?.atmosphereGlLayer?.updateAtmosphere?.({ visible: false }); } catch (_) {}
  if (engine) engine._terrainMeshActive = false;
  if (!map || !isMapStyleAlive(map)) return;
  try { map.setTerrain?.(null); } catch (_) {}
  try { map.setSky?.(undefined); } catch (_) {}
  try { map.setProjection?.({ type: "mercator" }); } catch (_) {}
  try { map.setMaxPitch?.(0); } catch (_) {}
  try { map.setPixelRatio?.(1); } catch (_) {}
  try { map.easeTo?.({ pitch: 0, bearing: 0, duration: 240 }); } catch (_) {}
  for (const lid of FLAT_TIER_HIDDEN_LAYER_IDS) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", "none"); } catch (_) {}
    }
  }
}

export function attachWebglContextLostGuard(
  map,
  { getDetail = null, onContextLost = null, onContextRestored = null } = {}
) {
  const canvas = map?.getCanvas?.();
  if (!canvas || typeof canvas.addEventListener !== "function") return () => {};
  let isLost = false;
  const emitWindowEvent = (eventName, detail) => {
    if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      try {
        const customEv =
          typeof CustomEvent === "function"
            ? new CustomEvent(eventName, { detail })
            : { type: eventName, detail };
        window.dispatchEvent(customEv);
      } catch (_) {}
    }
  };
  const onLost = (ev) => {
    try {
      ev?.preventDefault?.();
    } catch (_) {}
    if (isLost) return;
    isLost = true;
    const detail = {
      reason: "webglcontextlost",
      timestamp: Date.now(),
      ...(typeof getDetail === "function" ? getDetail() || {} : {}),
    };
    emitWindowEvent("mc:webgl-context-lost", detail);
    try {
      onContextLost?.(detail);
    } catch (_) {}
  };
  const onRestored = () => {
    isLost = false;
    const detail = {
      reason: "webglcontextrestored",
      timestamp: Date.now(),
      ...(typeof getDetail === "function" ? getDetail() || {} : {}),
    };
    emitWindowEvent("mc:webgl-context-restored", detail);
    try {
      onContextRestored?.(detail);
    } catch (_) {}
  };
  canvas.addEventListener("webglcontextlost", onLost, false);
  canvas.addEventListener("webglcontextrestored", onRestored, false);
  return () => {
    try {
      canvas.removeEventListener("webglcontextlost", onLost, false);
      canvas.removeEventListener("webglcontextrestored", onRestored, false);
    } catch (_) {}
  };
}

export function removeNavEtaPillDom() {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
  document.getElementById("mc-nav-eta-pill")?.remove?.();
}

export function syncNavEtaPillDom(state, { hoveredRouteKey = null, onFlyTo = null } = {}) {
  const data = buildActiveRouteNavPillData(state, { hoveredRouteKey });
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return data;

  const host = document.getElementById("map-layer-world");
  let el = document.getElementById("mc-nav-eta-pill");
  if (!data) {
    if (el) el.hidden = true;
    return null;
  }
  if (!el && host && typeof document.createElement === "function") {
    el = document.createElement("button");
    el.type = "button";
    el.id = "mc-nav-eta-pill";
    el.className = "mc-nav-eta-pill";
    const titleSpan = document.createElement("span");
    titleSpan.className = "mc-nav-eta-title";
    const metaSpan = document.createElement("span");
    metaSpan.className = "mc-nav-eta-meta";
    el.appendChild(titleSpan);
    el.appendChild(metaSpan);
    el.addEventListener("click", () => {
      const lat = Number(el.dataset.targetLat);
      const lng = Number(el.dataset.targetLng);
      if (Number.isFinite(lat) && Number.isFinite(lng)) {
        el._mcOnFlyTo?.(lat, lng, 14.5);
      }
    });
    host.appendChild(el);
  }
  if (el) {
    el._mcOnFlyTo = onFlyTo || el._mcOnFlyTo || null;
    el.hidden = false;
    el.classList?.toggle?.("is-transit", data.kind === "transit");
    el.classList?.toggle?.("is-preview", data.kind === "preview");
    const titleNode = el.children?.[0] || el.querySelector?.(".mc-nav-eta-title");
    const metaNode = el.children?.[1] || el.querySelector?.(".mc-nav-eta-meta");
    if (titleNode) titleNode.textContent = data.title;
    if (metaNode) metaNode.textContent = data.meta;
    el.dataset.kind = data.kind;
    el.dataset.targetLat = data.targetLat !== null ? String(data.targetLat) : "";
    el.dataset.targetLng = data.targetLng !== null ? String(data.targetLng) : "";
    el.title = `${data.title}${data.meta ? ` · ${data.meta}` : ""}`;
  }
  return data;
}

export function openPhotorealistic3dGuideForEngine(engine, buildPhotorealistic3dSheet) {
  if (typeof document === "undefined") return;
  const host = document.getElementById("map-layer-world");
  if (!host) return;
  engine.closePhotorealistic3dGuide();
  const tier3Status = { ...(engine.state?.engine_status?.tiers?.tier3_cesium_google || {}), quota: engine.state?.quota || {} };
  engine._photo3dSheetEl = buildPhotorealistic3dSheet({
    status: tier3Status,
    onClose: () => engine.closePhotorealistic3dGuide(),
    onReturnFree3d: () => { engine.closePhotorealistic3dGuide(); engine.setMapLayerMode("satellite", { silent: true }); engine._activateTier1MapLibre({ silent: true }); },
    onApplyKeys: ({ googleApiKey, cesiumIonToken }) => {
      engine._sessionPhotoKeys = { googleApiKey: String(googleApiKey || "").trim(), cesiumIonToken: String(cesiumIonToken || "").trim() };
      engine.closePhotorealistic3dGuide();
      engine._activateTier3Google3D({ silent: false });
    },
  });
  host.appendChild(engine._photo3dSheetEl);
}

export async function activateTier3Google3D(engine, { apiClient, mountCesiumPhotorealisticGlobe, defaultCenter, silent = false } = {}) {
  const cfg = engine.state?.config || {};
  const googleKey = engine._sessionPhotoKeys.googleApiKey || String(cfg.google_3d_api_key || "").trim();
  const cesiumToken = engine._sessionPhotoKeys.cesiumIonToken || String(cfg.cesium_ion_token || "").trim();

  let sessionResp = null;
  try { sessionResp = await apiClient.requestGoogle3dSession({ force_new: false }); }
  catch (err) { sessionResp = { allowed: false, message: err?.message || "无法校验实景 3D 配额状态" }; }
  if (sessionResp && typeof engine.callbacks.onQuotaUpdate === "function") engine.callbacks.onQuotaUpdate(sessionResp);

  const googleAllowed = Boolean(sessionResp?.allowed) || Boolean(googleKey && !sessionResp?.fuse_tripped);
  const cesiumAllowed = Boolean(cesiumToken);
  if (!googleAllowed && !cesiumAllowed) {
    if (!silent) {
      engine.callbacks.onToast?.(sessionResp?.message || "尚未填写 Google 3D 密钥或 Cesium Ion 访问密钥，已切回免费卫星 + 3D 地形", "warn");
      engine.openPhotorealistic3dGuide();
    }
    await engine._activateTier1MapLibre({ silent: true });
    if (engine.activeTier === "tier1_maplibre") engine._updateBadge("免费卫星 3D 地形（实景未激活）", true);
    return;
  }

  const used = sessionResp?.used_count ?? 0;
  const cap = sessionResp?.hard_cap ?? 800;
  const snap = engine.state?.scene_snapshot;
  try {
    const viewer = await mountCesiumPhotorealisticGlobe({
      containerEl: engine.dom.slotTier3,
      googleApiKey: googleAllowed ? googleKey : "",
      cesiumIonToken: cesiumToken,
      center: { lat: snap?.latitude ?? defaultCenter.lat, lng: snap?.longitude ?? defaultCenter.lng },
      roleName: snap?.role_name || "你的伙伴",
      realDayNight: engine.realDayNight,
    });
    if (viewer) {
      engine._destroyCesiumViewer();
      engine.cesiumViewer = viewer;
      engine.activeTier = "tier3_cesium_google";
      engine.tier0?.stop();
      engine._showSlot("slot-tier3-cesium");
      engine._updateBadge(googleAllowed ? `照片级 3D 实景（本月 ${used}/${cap}）` : "Cesium Ion 3D 全球实景", false);
      if (!silent) engine.callbacks.onToast?.(googleAllowed ? `已开启 Google 照片级 3D 实景地球（本月 ${used}/${cap}，零本地缓存）` : "已开启 Cesium Ion 全球 3D 实景地球");
      return;
    }
  } catch (_) {
    engine._destroyCesiumViewer();
  }
  await engine._activateTier1MapLibre({ silent: true });
  if (engine.dom.googleAttrib && googleAllowed) engine.dom.googleAttrib.classList.add("is-visible");
  engine._updateBadge(googleAllowed ? `免费卫星 3D（已验配额 ${used}/${cap}）` : "免费卫星 3D（Cesium 待载入）", false);
  if (!silent) engine.callbacks.onToast?.(googleAllowed ? `实景 3D 会话已就绪（本月 ${used}/${cap}），当前以零延迟卫星 + 3D 地形呈现` : "已以零延迟卫星 + 3D 地形地球呈现");
}
