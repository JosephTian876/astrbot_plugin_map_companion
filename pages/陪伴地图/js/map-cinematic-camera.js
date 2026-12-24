/**
 * 陪伴地图 v2.4.1 · Google-Earth 电影级丝滑相机与 3D 叠加层编排器
 * ----------------------------------------------------------------------------
 * 1. 电影级抛物线飞越与轨道环绕 (`🎯 靶子` / `❤ 爱心` / `定位TA` / `我的位置` / `全球视角`)：
 *    - 全部采用 `map.flyTo({ curve: 1.55, speed: 0.72, duration: 2100, essential: true })`，彻底告别生硬瞬移！
 *    - `🎯`（靶子）：丝滑飞往目标点并在落地后无缝衔接 `rAF` 逐帧时间步长 360° 轨道环绕巡航；
 *    - `❤`（爱心）：抛物线拉升俯瞰 → 浪漫俯冲切入伙伴视角（双城跨洲自动弧线飞越，同城先拉升再俯冲）；
 *    - 任意指针按下 / 滚轮 / 触控即刻干脆中断，绝不抢夺用户手感。
 * 2. 3D 抛物光弧 3 档模式 (`arc_3d` / `ground_xray` / `hover_only`) + X 光透视建筑半透明控制。
 * 3. 无极点空洞 WebGL2 球面晨昏线与探索迷雾层同步。
 */

import { companionPoint } from "./transit-progress.js";
import { computeSolarSkyAndLight, haversineDistanceKm } from "./map-controls-3d.js";
import { create3dArcsCustomLayer, normalizeRouteLineMode } from "./map-3d-arcs-layer.js";
import { create3dTransitVehiclesLayer, extractActiveTransitVehicles } from "./map-3d-transit-vehicles.js";
import { createSphericalTerminatorLayer } from "./map-globe-terminator-gl.js";
import { createGlobeAtmosphereLayer } from "./map-globe-atmosphere-gl.js";
import { createFogOfWarCustomLayer } from "./map-fog-of-war-gl.js";
import { createCelestialStarfieldCustomLayer } from "./celestial-starfield.js";
import { buildFogOfWarGeoJson, elevateCompanionOverlayLayers } from "./map-earth-tools.js";
import {
  buildRouteDirectionChevronsGeoJson,
  computePolylineBoundingDiameterMeters,
  computeStreetTetherBadge,
  isCompanionTravelling,
  isDistanceArcVisible,
  activeRoute, visibleRoutes, extractOwnerUserTravel,
  isGroundTransitMode,
  isOwnerUserTravelling,
  normalizeWaypointsLngLat,
  splitPolylineByProgress,
} from "./route-geometry.js";
import { syncNavEtaPillDom } from "./map-nav-overlay.js";
import { isMapStyleAlive } from "./webgl-recovery.js";
import { setSourceDataIfChanged } from "./map-engine-perf.js";

export const STREET_TETHER_CROSSFADE_ZOOM = 9.0;

export const CINEMATIC_FLIGHT_DEFAULTS = Object.freeze({
  curve: 1.55,
  speed: 0.72,
  duration: 2100,
  essential: true,
});

/**
 * TOP 4: Critically damped spring solver (stiffness=220, damping=26) for silky 60fps camera motion.
 * Smoothly converges with zero overshoot and supports instant pointer interruption.
 */
export function stepCriticallyDampedSpring(
  current,
  velocity,
  target,
  dtSeconds,
  { stiffness = 220, damping = 26 } = {}
) {
  const dt = Math.min(0.05, Math.max(0.001, Number(dtSeconds) || 0.016));
  const displacement = Number(current) - Number(target);
  const accel = -stiffness * displacement - damping * Number(velocity || 0);
  const nextVel = Number(velocity || 0) + accel * dt;
  const nextPos = Number(current) + nextVel * dt;
  return { position: nextPos, velocity: nextVel };
}

const SPRING_EASE_END = 1 - Math.exp(-6.5) * (1 + 6.5 * 0.42);

export function springEaseOut(t) {
  const x = Math.max(0, Math.min(1, Number(t) || 0));
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  return (1 - Math.exp(-6.5 * x) * (1 + 6.5 * x * 0.42)) / SPRING_EASE_END;
}

function prefersReducedMotion() {
  try {
    return Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  } catch (_) {
    return false;
  }
}

export const AERIAL_LONG_HAUL_FRAMING = Object.freeze({
  zoom: 5.8,
  pitch: 28,
  bearing: -12,
});

export function resolveCompanionCoords(snap) {
  if (!snap) return null;
  const point = companionPoint(snap);
  if (!point) return null;
  return {
    ...point,
    isTransit: Boolean(snap.transit && Number.isFinite(Number(snap.transit.progress))),
  };
}

export function resolveCompanionFraming(snap, { defaultZoom = 14.2, defaultPitch = 56, isSwoop = false } = {}) {
  const transit = snap?.transit;
  const isTransit = Boolean(transit && Number.isFinite(Number(transit.progress)));
  const mode = String(transit?.mode || "").trim().toLowerCase();
  const distKm = Number(transit?.distance_km ?? transit?.total_distance_km ?? 0);
  const isLongHaul = isTransit && (mode === "flight" || distKm > 80);
  const transitLabel = isTransit
    ? String(transit.journey_progress_label || "").trim() ||
      (transit.to_place_name ? `前往 ${transit.to_place_name}` : snap?.place_name || "旅途中")
    : String(snap?.place_name || "");
  if (isLongHaul) {
    return {
      isTransit: true,
      isLongHaul: true,
      zoom: AERIAL_LONG_HAUL_FRAMING.zoom,
      pitch: AERIAL_LONG_HAUL_FRAMING.pitch,
      bearing: AERIAL_LONG_HAUL_FRAMING.bearing,
      label: transitLabel,
    };
  }
  return {
    isTransit,
    isLongHaul: false,
    zoom: isSwoop ? 15.0 : defaultZoom,
    pitch: isSwoop ? 62 : defaultPitch,
    bearing: isSwoop ? -24 : -16,
    label: transitLabel,
  };
}

export function resolveDefaultMapCameraPadding(zoom = 14.2) {
  if (Number(zoom) < 6) return { top: 24, right: 24, bottom: 24, left: 24 };
  const vw = typeof window !== "undefined" ? Number(window.innerWidth || 0) : 0;
  if (vw > 0 && vw < 820) return { top: 76, right: 18, bottom: 132, left: 18 };
  return { top: 68, right: 156, bottom: 112, left: 32 };
}

export function buildCinematicFlyOptions({
  center,
  zoom = 14.8,
  pitch = 60,
  bearing = -18,
  curve = CINEMATIC_FLIGHT_DEFAULTS.curve,
  speed = CINEMATIC_FLIGHT_DEFAULTS.speed,
  duration = CINEMATIC_FLIGHT_DEFAULTS.duration,
  liteMode = false,
  maxZoom = 19.0,
  minZoom = 1.3,
  padding = null,
} = {}) {
  const clampedZoom = Math.max(minZoom, Math.min(maxZoom, Number(zoom) || 14.8));
  const finalDuration = liteMode ? 520 : Math.max(1150, Math.round(duration));
  return {
    center,
    zoom: clampedZoom,
    pitch: Math.max(0, Math.min(80, Number(pitch) || 0)),
    bearing: Number.isFinite(Number(bearing)) ? Number(bearing) : 0,
    curve: Number(curve) || CINEMATIC_FLIGHT_DEFAULTS.curve,
    speed: Number(speed) || CINEMATIC_FLIGHT_DEFAULTS.speed,
    duration: finalDuration,
    easing: springEaseOut,
    padding: padding || resolveDefaultMapCameraPadding(clampedZoom),
    essential: true,
  };
}

export class CinematicCameraController {
  constructor({ getMap, getState, onOrbitChange, onToast } = {}) {
    this._getMap = getMap;
    this._getState = getState;
    this._onOrbitChange = onOrbitChange;
    this._onToast = onToast;
    this.orbiting = false;
    this._orbitRaf = null;
    this._lastTs = 0;
    this._pendingMoveEnd = null;
    this._pendingMap = null;
    this._flightToken = 0;
    this._flightCancelled = false;
    this._cancelCleanups = [];
  }

  cancelFlightAndOrbit() {
    this._flightToken += 1;
    this._flightCancelled = true;
    this.stopOrbit();
  }

  attachUserCancelListeners(map) {
    this.detachUserCancelListeners();
    const canvas = map?.getCanvas?.();
    if (!canvas) return;
    const cancelAll = () => this.cancelFlightAndOrbit();
    const events = ["pointerdown", "wheel", "touchstart"];
    for (const ev of events) {
      canvas.addEventListener(ev, cancelAll, { passive: true });
      this._cancelCleanups.push(() => canvas.removeEventListener(ev, cancelAll));
    }
  }

  detachUserCancelListeners() {
    for (const fn of this._cancelCleanups) {
      try { fn(); } catch (_) {}
    }
    this._cancelCleanups = [];
  }

  _clearPendingArrival() {
    const map = this._pendingMap || this._getMap?.();
    if (this._pendingMoveEnd && map) {
      try { map.off?.("moveend", this._pendingMoveEnd); } catch (_) {}
    }
    this._pendingMoveEnd = null;
    this._pendingMap = null;
  }

  stopOrbit() {
    this._clearPendingArrival();
    if (!this.orbiting && this._orbitRaf === null) return;
    this.orbiting = false;
    if (this._orbitRaf !== null && typeof cancelAnimationFrame === "function") {
      cancelAnimationFrame(this._orbitRaf);
    }
    this._orbitRaf = null;
    this._lastTs = 0;
    this._onOrbitChange?.(false);
  }

  startSmoothOrbit({ degPerSec = 9.2, targetPitch = 62 } = {}) {
    const map = this._getMap?.();
    if (!map) return false;
    this.stopOrbit();
    this.orbiting = true;
    this._onOrbitChange?.(true);

    const nowFn = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
    const startTs = nowFn();
    this._lastTs = startTs;
    const startPitch = Number(map.getPitch?.() ?? 0);
    const shouldLerpPitch = Number.isFinite(startPitch) && startPitch < 38 && Number.isFinite(Number(targetPitch));
    const pitchDurationMs = 720;

    const step = (ts) => {
      if (!this.orbiting) {
        this._orbitRaf = null;
        return;
      }
      const m = this._getMap?.();
      if (!m) {
        this.stopOrbit();
        return;
      }
      const curTs = Number.isFinite(ts) ? ts : nowFn();
      const dtSec = Math.min(0.06, Math.max(0.004, (curTs - this._lastTs) * 0.001));
      this._lastTs = curTs;

      if (typeof document === "undefined" || !document.hidden) {
        try {
          const curBear = m.getBearing?.() ?? 0;
          const jumpOpts = { bearing: (curBear + degPerSec * dtSec) % 360 };
          if (shouldLerpPitch) {
            const rawT = Math.min(1, Math.max(0, (curTs - startTs) / pitchDurationMs));
            const eased = 1 - Math.pow(1 - rawT, 3);
            jumpOpts.pitch = startPitch + (Number(targetPitch) - startPitch) * eased;
          }
          m.jumpTo?.(jumpOpts);
        } catch (_) {}
      }
      if (typeof requestAnimationFrame === "function") {
        this._orbitRaf = requestAnimationFrame(step);
      }
    };

    if (typeof requestAnimationFrame === "function") {
      this._orbitRaf = requestAnimationFrame(step);
    }
    return true;
  }

  flyTo(lat, lng, zoom = 14.8, extra = {}) {
    const map = this._getMap?.();
    if (!map || !Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    this.stopOrbit();
    const token = ++this._flightToken;
    this._flightCancelled = false;
    const reduced = prefersReducedMotion();
    const state = this._getState?.();
    const cur = map.getCenter?.();
    const distKm = cur && Number.isFinite(cur.lat) ? haversineDistanceKm(cur.lat, cur.lng, lat, lng) : 0;
    const isLong = distKm > 80;
    const isIntercontinental = distKm > 800;
    const defaultDur = isIntercontinental ? 2600 : isLong ? 1850 : 1150;
    const opts = buildCinematicFlyOptions({
      center: [lng, lat],
      zoom,
      pitch: extra.pitch ?? (zoom < 6 ? 8 : isLong ? 62 : 56),
      bearing: extra.bearing ?? (zoom < 6 ? 0 : isLong ? -24 : -16),
      curve: extra.curve ?? (isLong ? 1.65 : CINEMATIC_FLIGHT_DEFAULTS.curve),
      speed: extra.speed ?? CINEMATIC_FLIGHT_DEFAULTS.speed,
      duration: extra.duration ?? defaultDur,
      liteMode: Boolean(state?.config?.lite_performance_mode),
      maxZoom: map.getMaxZoom?.() ?? 19.0,
      minZoom: map.getMinZoom?.() ?? 1.3,
      padding: extra.padding ?? resolveDefaultMapCameraPadding(zoom),
    });
    if (reduced) opts.duration = 0;

    if (typeof extra.onArrive === "function" && !reduced) {
      const cb = () => {
        if (this._pendingMoveEnd === cb && this._flightToken === token && !this._flightCancelled && this._getMap?.() === map) {
          this._pendingMoveEnd = null;
          this._pendingMap = null;
          extra.onArrive();
        }
      };
      this._pendingMoveEnd = cb;
      this._pendingMap = map;
      map.once?.("moveend", cb);
    }

    try {
      if (reduced && typeof map.jumpTo === "function") map.jumpTo({ center: opts.center, zoom: opts.zoom, pitch: opts.pitch, bearing: opts.bearing, padding: opts.padding });
      else map.flyTo?.(opts);
    } catch (_) {}

    return opts;
  }

  /**
   * 🎯 靶子按钮：电影级抛物线飞往「我的位置」（群聊模式飞往当前地标），落地后丝滑接管 360° 环绕扫视！
   */
  cinematicTargetOrbit({ lat, lng, zoom = 15.2, label = "" } = {}) {
    const map = this._getMap?.();
    if (!map || !Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    const cur = map.getCenter?.();
    const distKm = cur && Number.isFinite(cur.lat) ? haversineDistanceKm(cur.lat, cur.lng, lat, lng) : 999;
    const curZoom = map.getZoom?.() ?? 2;

    if (distKm < 0.35 && Math.abs(curZoom - zoom) < 1.2) {
      if (this.orbiting) {
        this.stopOrbit();
        this._onToast?.("已停止 360° 轨道环绕");
        return null;
      }
      const opts = this.flyTo(lat, lng, Math.max(zoom, 15.4), {
        pitch: 64,
        bearing: ((map.getBearing?.() ?? 0) + 42) % 360,
        duration: 1450,
        curve: 1.45,
        onArrive: () => this.startSmoothOrbit({ degPerSec: 9.5, targetPitch: 64 }),
      });
      this._onToast?.(`🎯 已开启 360° 环绕视角${label ? ` · ${label}` : ""}（轻触地图即停）`);
      return opts;
    }

    const opts = this.flyTo(lat, lng, zoom, {
      pitch: 62,
      bearing: -20,
      curve: 1.55,
      speed: 0.72,
      duration: 2100,
      onArrive: () => this.startSmoothOrbit({ degPerSec: 8.8, targetPitch: 62 }),
    });
    this._onToast?.(`🎯 正在抛物线飞往${label ? `「${label}」` : "你的实时坐标"}并开启环绕巡航…`);
    return opts;
  }

  /**
   * 🩷 爱心按钮：Google-Earth 电影级浪漫抛物线拉升俯冲飞往伙伴所在坐标！
   * 跨城/长途航班通勤时自动切换高空航线俯瞰（z≈5.8, pitch=28°），兼顾伙伴与完整飞越光弧！
   */
  cinematicCompanionSwoop({
    lat,
    lng,
    roleName = "伙伴",
    placeName = "",
    userLat = null,
    userLng = null,
    isLongHaulTransit = false,
    targetZoom = null,
    targetPitch = null,
  } = {}) {
    const map = this._getMap?.();
    if (!map || !Number.isFinite(lat) || !Number.isFinite(lng)) return null;

    if (isLongHaulTransit) {
      const opts = this.flyTo(lat, lng, Number.isFinite(Number(targetZoom)) ? Number(targetZoom) : AERIAL_LONG_HAUL_FRAMING.zoom, {
        pitch: Number.isFinite(Number(targetPitch)) ? Number(targetPitch) : AERIAL_LONG_HAUL_FRAMING.pitch,
        bearing: AERIAL_LONG_HAUL_FRAMING.bearing,
        curve: 1.65,
        speed: 0.72,
        duration: 2400,
      });
      this._onToast?.(`🩷 航线俯瞰 ${roleName}${placeName ? ` · ${placeName}` : ""}`);
      return opts;
    }

    const cur = map.getCenter?.();
    const distKm = cur && Number.isFinite(cur.lat) ? haversineDistanceKm(cur.lat, cur.lng, lat, lng) : 500;
    const curZoom = map.getZoom?.() ?? 2;

    // 已在伙伴附近时：先优雅拉升微俯瞰再换角度丝滑俯冲回落，零瞬移卡顿感
    if (distKm < 1.5 && curZoom >= 12.5) {
      const nextBear = ((map.getBearing?.() ?? -18) + 48) % 360;
      const opts = this.flyTo(lat, lng, 15.3, {
        pitch: 64,
        bearing: nextBear,
        curve: 1.78,
        speed: 0.68,
        duration: 2150,
      });
      this._onToast?.(`🩷 浪漫视角环切至 ${roleName}${placeName ? ` · ${placeName}` : ""}`);
      return opts;
    }

    const hasDualCity = Number.isFinite(userLat) && Number.isFinite(userLng) && haversineDistanceKm(userLat, userLng, lat, lng) > 120;
    const opts = this.flyTo(lat, lng, 15.0, {
      pitch: 62,
      bearing: -24,
      curve: hasDualCity ? 1.68 : 1.55,
      speed: 0.72,
      duration: hasDualCity ? 2400 : 2100,
    });
    this._onToast?.(`🩷 正在飞越前往 ${roleName} 所在的「${placeName || "此刻位置"}」`);
    return opts;
  }

  destroy() {
    this.stopOrbit();
    this.detachUserCancelListeners();
  }
}

function decodeBridgeBase64(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

export async function dispatchMcBridgeProtocolRequest(params, { apiClient, semaphore, handleOfflineBridgeProtocol, batchDispatcher = null }) {
  const rawUrl = String(params?.url || "");
  if (rawUrl.startsWith("mcbridge://offline-")) return handleOfflineBridgeProtocol(rawUrl, apiClient);
  if (batchDispatcher && typeof batchDispatcher.dispatch === "function") {
    return batchDispatcher.dispatch(params);
  }
  return semaphore.run(async () => {
    if (rawUrl.startsWith("mcbridge://proxy?")) {
      const qIdx = rawUrl.indexOf("url=");
      const upstream = qIdx >= 0 ? rawUrl.slice(qIdx + 4) : "";
      const decoded = upstream.startsWith("https%3A") ? decodeURIComponent(upstream) : upstream;
      if (!decoded.startsWith("https://")) throw new Error(`Invalid bridge proxy URL: ${rawUrl}`);
      const res = await apiClient.getTileProxyBase64(decoded);
      if (!res?.base64) throw new Error("Empty bridge proxy payload");
      const buf = decodeBridgeBase64(res.base64);
      return params?.type === "json" || (res.content_type || "").includes("json")
        ? { data: JSON.parse(new TextDecoder().decode(buf)) }
        : { data: buf };
    }
    const m = rawUrl.match(/^mcbridge:\/\/tiles\/([^/]+)\/(\d+)\/(\d+)\/(\d+)/i);
    if (!m) throw new Error(`Invalid bridge tile URL: ${rawUrl}`);
    const res = await apiClient.getTileBase64(decodeURIComponent(m[1]), m[2], m[3], m[4]);
    if (!res?.base64) throw new Error("Empty bridge tile payload");
    return { data: decodeBridgeBase64(res.base64) };
  });
}

export { extractOwnerUserTravel };

export function buildUserTrailGeoJson(state) {
  const empty = { type: "FeatureCollection", features: [] };
  if (state?.showTrails === false) return empty;
  const travel = extractOwnerUserTravel(state);
  if (!travel || !isOwnerUserTravelling(travel)) return empty;
  const rawPts = Array.isArray(travel?.user_trail) ? travel.user_trail : [];
  const coords = [];
  for (const pt of rawPts) {
    let lat = NaN;
    let lng = NaN;
    if (Array.isArray(pt) && pt.length >= 2) {
      lat = Number(pt[0]);
      lng = Number(pt[1]);
    } else if (pt && typeof pt === "object") {
      lat = Number(pt.lat ?? pt.latitude);
      lng = Number(pt.lng ?? pt.longitude);
    }
    if (Number.isFinite(lat) && Number.isFinite(lng) && lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180) {
      coords.push([lng, lat]);
    }
  }
  if (coords.length < 2) return empty;
  if (computePolylineBoundingDiameterMeters(coords) < 80) return empty;
  return {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: { mode: String(travel?.mode || "commuting"), kind: "user_trail" },
        geometry: { type: "LineString", coordinates: coords },
      },
    ],
  };
}

export function formatUserTravelModePill(state) {
  const travel = extractOwnerUserTravel(state);
  if (!travel) return "";
  const phase = String(travel.current_phase || travel.phase || "").trim().toLowerCase();
  const mode = String(travel.mode || travel.trip_plan?.mode || "").trim().toLowerCase();
  const activePhases = new Set(["commuting", "departed", "airport", "arrived_airport", "in_flight", "flight_offline", "in_transit", "boarding"]);
  const hasActivePhase = activePhases.has(phase);
  const planActive = ["boarding", "in_transit"].includes(String(travel.trip_plan?.status || "").trim().toLowerCase());
  if (!hasActivePhase && !planActive) return "";
  if (phase === "flight_offline") return "✈️ 飞行静默";
  if (phase === "airport" || phase === "arrived_airport" || phase === "boarding") return "🛫 候机中";
  const dest = String(travel.trip_plan?.dest_city || travel.flight_arc?.dest_city || "").trim();
  const modeMap = {
    flight: dest ? `✈️ 飞往${dest}` : "✈️ 飞行中",
    rail: dest ? `🚄 前往${dest}` : "🚄 高铁",
    car: "🚗 驾车",
    transit: "🚇 通勤",
    bike: "🚲 骑行",
    walk: "🚶 步行",
  };
  return modeMap[mode] || (phase === "in_flight" ? "✈️ 飞行中" : "🧭 出行中");
}

export function attachUserTravelPill(userEl, pillText) {
  if (!userEl) return;
  const existing = userEl.querySelector?.(".mc-user-travel-pill");
  if (!pillText) {
    existing?.remove?.();
    return;
  }
  if (existing) {
    if (existing.textContent !== pillText) existing.textContent = pillText;
    return;
  }
  const pill = typeof document !== "undefined" ? document.createElement("span") : null;
  if (!pill) return;
  pill.className = "mc-user-travel-pill";
  pill.textContent = pillText;
  if (pill.style) {
    pill.style.position = "absolute";
    pill.style.top = "-22px";
    pill.style.left = "50%";
    pill.style.transform = "translateX(-50%)";
    pill.style.whiteSpace = "nowrap";
    pill.style.padding = "2px 7px";
    pill.style.fontSize = "11px";
    pill.style.lineHeight = "1.2";
    pill.style.borderRadius = "var(--mc-r-pill)";
    pill.style.background = "rgba(18, 42, 62, 0.88)";
    pill.style.color = "#d6f4ff";
    pill.style.border = "1px solid rgba(124, 232, 255, 0.45)";
    pill.style.pointerEvents = "none";
  }
  userEl.appendChild(pill);
}

/**
 * 街道缩放 (zoom >= 9.0) 用户↔伙伴方向罗盘数据计算（纯计算返回，不向画布顶部注入冗余悬浮胶囊）。
 */
export function syncStreetZoomTetherOverlay(map, state) {
  const isGroup = state?.scope === "group" || state?.scope_kind === "group";
  const snap = state?.scene_snapshot || null;
  const dArc = isGroup ? null : snap?.distance_arc || null;
  const zoom = Number(map?.getZoom?.() ?? 2);
  const center = map?.getCenter?.() || null;
  const bearing = Number(map?.getBearing?.() ?? 0);
  if (typeof document !== "undefined" && typeof document.getElementById === "function") {
    document.getElementById("mc-street-tether-badge")?.remove?.();
  }
  return computeStreetTetherBadge({
    distanceArc: dArc,
    mapCenter: center,
    zoom,
    mapBearing: bearing,
    roleName: state?.world?.role_name || snap?.role_name || "伙伴",
    showTrails: state?.showTrails !== false,
    isGroup,
  });
}

/**
 * 同步 3 档按需导航路线样式 (`arc_3d` / `ground_xray` / `hover_only`) 到 MapLibre 矢量线、3D 建筑透明度与 WebGL2 3D 光弧层。
 * 预设路线默认隐藏，仅在悬停、选中或活跃通勤时呈现，保持画布澄净。
 */
export function syncRouteLineModeAnd3dArcs(
  map,
  arcsLayer,
  state,
  {
    routeLineMode = "arc_3d",
    hoveredRouteKey = null,
    currentLayerMode = "vector3d",
    liteMode = false,
    isFlatTier = false,
    webglContextLost = false,
    onFlyTo = null,
    skipElevate = false,
    geoMemo = null,
  } = {}
) {
  if (!map || webglContextLost || !isMapStyleAlive(map)) return;
  const mode = normalizeRouteLineMode(routeLineMode);
  const showTrails = state?.showTrails !== false;
  const isDarkMap = currentLayerMode === "satellite" || currentLayerMode === "sentinel2" || currentLayerMode === "night";
  const hoverKey = String(hoveredRouteKey || "").trim();
  const snap = state?.scene_snapshot;
  const selectedId = state?.selectedPlaceId || null;
  const travelling = isCompanionTravelling(snap);
  const edges = Array.isArray(state?.edges) ? state.edges : [];
  const places = state?.places || [];
  const placeMap = new Map(places.map((p) => [p.place_id, p]));

  const visibleEdgeEntries = visibleRoutes(state, {
    hoveredRouteKey: hoverKey, selectedPlaceId: selectedId, snap, travelling,
  });

  // 1. 仅对当前按需激活的路线（悬停 / 选中 / 活跃通勤）显示贴地矢量线与穿墙虚线；静息态严格零杂线
  const useNativeGroundXray = mode === "ground_xray" && showTrails && visibleEdgeEntries.length > 0;
  const hasRoutedGroundEdges =
    showTrails &&
    visibleEdgeEntries.some(({ edge }) =>
      isFlatTier || (mode !== "hover_only" && isGroundTransitMode(edge?.mode) && normalizeWaypointsLngLat(edge?.waypoints).length >= 3)
    );
  const streetBaseVis = useNativeGroundXray || hasRoutedGroundEdges ? "visible" : "none";
  for (const lid of ["mc-edges-casing", "mc-edges-line"]) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", streetBaseVis); } catch (_) {}
    }
  }
  if (map.getLayer?.("mc-edges-xray-ghost")) {
    try { map.setLayoutProperty("mc-edges-xray-ghost", "visibility", useNativeGroundXray ? "visible" : "none"); } catch (_) {}
  }

  // 1b. 用户↔伙伴跨城距离弧：仅在悬停 __distance_arc__ 或在途通勤时显示
  const dArc = state?.scope === "group" || state?.scope_kind === "group" ? null : snap?.distance_arc;
  const allowDistArc = isDistanceArcVisible({ hoveredRouteKey: hoverKey, snap, travelling });
  const hasDistArc = Boolean(
    showTrails &&
      allowDistArc &&
      dArc &&
      Number.isFinite(Number(dArc.user_lat ?? dArc.from_lat)) &&
      Number.isFinite(Number(dArc.target_lat ?? dArc.to_lat))
  );
  const distVis = hasDistArc ? "visible" : "none";
  for (const lid of ["mc-distance-glow", "mc-distance-casing", "mc-distance-line", "mc-distance-dash"]) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", distVis); } catch (_) {}
    }
  }

  // 1c. 地面/铁路活跃通勤：真实折线按进度拆分为「已走过暖金流光段」+「前方虚线预览段」+ 方向 V 形箭头
  const tr = activeRoute(state);
  let trTraversed = [];
  let trRemaining = [];
  const chevronLines = [];
  if (tr && isGroundTransitMode(tr.mode) && tr.progress !== null) {
    const trCoords = tr.coords;
    if (trCoords.length >= 2) {
      chevronLines.push(trCoords);
      const split = splitPolylineByProgress(trCoords, Number(tr.progress) || 0);
      if (split.traversed.length >= 2) {
        trTraversed = [{ type: "Feature", properties: { mode: tr.mode || "walk" }, geometry: { type: "LineString", coordinates: split.traversed } }];
      }
      if (split.remaining.length >= 2) {
        trRemaining = [{ type: "Feature", properties: { mode: tr.mode || "walk" }, geometry: { type: "LineString", coordinates: split.remaining } }];
      }
    }
  } else if (streetBaseVis === "visible") {
    for (const { edge } of visibleEdgeEntries) {
      const wps = normalizeWaypointsLngLat(edge.waypoints);
      if (wps.length >= 2) {
        chevronLines.push(wps);
      } else {
        const a = placeMap.get(edge.from_place_id);
        const b = placeMap.get(edge.to_place_id);
        if (a && b && Number.isFinite(Number(a.lat)) && Number.isFinite(Number(b.lat))) {
          chevronLines.push([[Number(a.lng), Number(a.lat)], [Number(b.lng), Number(b.lat)]]);
        }
      }
    }
  }
  setSourceDataIfChanged(map, "mc-transit-traversed", { type: "FeatureCollection", features: trTraversed }, geoMemo);
  setSourceDataIfChanged(map, "mc-transit-remaining", { type: "FeatureCollection", features: trRemaining }, geoMemo);
  const chevFc = buildRouteDirectionChevronsGeoJson(chevronLines);
  setSourceDataIfChanged(map, "mc-nav-direction-chevrons", chevFc, geoMemo);
  const trTravVis = trTraversed.length > 0 ? "visible" : "none";
  const trRemVis = trRemaining.length > 0 ? "visible" : "none";
  for (const lid of ["mc-transit-traversed-glow", "mc-transit-traversed-casing", "mc-transit-traversed-line"]) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", trTravVis); } catch (_) {}
    }
  }
  if (map.getLayer?.("mc-transit-remaining-line")) {
    try { map.setLayoutProperty("mc-transit-remaining-line", "visibility", trRemVis); } catch (_) {}
  }
  if (map.getLayer?.("mc-nav-direction-chevrons")) {
    try { map.setLayoutProperty("mc-nav-direction-chevrons", "visibility", chevFc.features.length > 0 ? "visible" : "none"); } catch (_) {}
  }

  // 2. 同步 3D 建筑不透明度并按路线模式精确排序图层（ground_xray 下街道线位于 3D 建筑下、穿墙虚线位于 3D 建筑上）
  // 常规 3D 模式（含夜景与卫星）一律实心 1.0：触发 MapLibre 单遍 Early-Z 深度剔除，消除双遍 Depth+Blend GPU 翻倍开销与半透重影；仅 ground_xray 透视模式启用半透
  if (!isFlatTier) {
    const bldgOpacity = mode === "ground_xray" ? (isDarkMap ? 0.58 : 0.84) : 1.0;
    for (const lid of ["building-3d", "mc-buildings-extrusion", "mc-sat-ofm-3d-buildings"]) {
      if (map.getLayer?.(lid)) {
        try { map.setPaintProperty(lid, "fill-extrusion-opacity", bldgOpacity); } catch (_) {}
      }
    }
  }
  if (!skipElevate) elevateCompanionOverlayLayers(map, { routeLineMode: mode });

  // 2b. 同步主人私密实时通勤轨迹线（静息/室内漂移/群聊严格零渲染）
  const userTrailFc = buildUserTrailGeoJson(state);
  setSourceDataIfChanged(map, "mc-user-trail", userTrailFc, geoMemo);
  if (map.getLayer?.("mc-user-trail-line")) {
    try {
      map.setLayoutProperty("mc-user-trail-line", "visibility", userTrailFc.features.length > 0 ? "visible" : "none");
    } catch (_) {}
  }

  // 2c. 活跃导航/路线预览轻玻璃 ETA 胶囊（静息无选中严格隐藏）
  syncNavEtaPillDom(state, { hoveredRouteKey: hoverKey, onFlyTo });

  if (isFlatTier) {
    arcsLayer?.setArcs?.([], { mode, isDarkMap, liteMode: true, enabled: false });
    arcsLayer?._vehiclesLayer?.setVehicles?.([], { mode, isDarkMap, liteMode: true, enabled: false });
    return;
  }
  if (!arcsLayer) return;

  // 3. 构建按需渲染的 3D 抛物光弧列表（仅悬停 / 选中 / 活跃通勤边；已有真实路网的地面边紧贴街道）
  const arcs = [];
  if (showTrails) {
    if (mode !== "ground_xray") {
      for (const { edge, vis } of visibleEdgeEntries) {
        const a = edge.from || placeMap.get(edge.from_place_id);
        const b = edge.to || placeMap.get(edge.to_place_id);
        if (![a?.lat, a?.lng, b?.lat, b?.lng].every(Number.isFinite)) continue;

        // 地面/铁路边若已拥有真实街道/铁道折线 (≥3 点)，由原生贴地矢量线承接，仅航班与跨洲大圆走 3D 抛物光弧
        if (mode !== "hover_only" && isGroundTransitMode(edge.mode) && normalizeWaypointsLngLat(edge.waypoints).length >= 3) {
          continue;
        }

        arcs.push({
          fromLat: Number(a.lat),
          fromLng: Number(a.lng),
          toLat: Number(b.lat),
          toLng: Number(b.lng),
          mode: edge.mode || "walk",
          isDistanceArc: false,
          highlighted: vis.highlighted,
        });
      }
    }

    const dFromLat = Number(dArc?.user_lat ?? dArc?.from_lat);
    const dFromLng = Number(dArc?.user_lng ?? dArc?.from_lng);
    const dToLat = Number(dArc?.target_lat ?? dArc?.to_lat);
    const dToLng = Number(dArc?.target_lng ?? dArc?.to_lng);
    if (
      dArc &&
      allowDistArc &&
      Number.isFinite(dFromLat) &&
      Number.isFinite(dFromLng) &&
      Number.isFinite(dToLat) &&
      Number.isFinite(dToLng)
    ) {
      arcs.push({
        fromLat: dFromLat,
        fromLng: dFromLng,
        toLat: dToLat,
        toLng: dToLng,
        mode: "flight",
        isDistanceArc: true,
        highlighted: hoverKey === "__distance_arc__" || travelling,
      });
    }

    // 主人私密真实航班大圆弧（青蓝色，严格区别于伙伴暖琥珀弧线；群聊模式绝不渲染）
    const userTravel = extractOwnerUserTravel(state);
    const uArc = userTravel?.flight_arc || (userTravel?.trip_plan?.mode === "flight" ? userTravel.trip_plan : null);
    const uFromLat = Number(uArc?.from_lat ?? uArc?.origin_lat);
    const uFromLng = Number(uArc?.from_lng ?? uArc?.origin_lng);
    const uToLat = Number(uArc?.to_lat ?? uArc?.dest_lat);
    const uToLng = Number(uArc?.to_lng ?? uArc?.dest_lng);
    if (
      uArc &&
      Number.isFinite(uFromLat) &&
      Number.isFinite(uFromLng) &&
      Number.isFinite(uToLat) &&
      Number.isFinite(uToLng) &&
      (mode === "arc_3d" || mode === "ground_xray" || hoverKey === "__user_flight_arc__")
    ) {
      arcs.push({
        fromLat: uFromLat,
        fromLng: uFromLng,
        toLat: uToLat,
        toLng: uToLng,
        mode: "flight",
        isDistanceArc: false,
        isUserArc: true,
        highlighted: hoverKey === "__user_flight_arc__",
      });
    }
  }

  const sampleElevation =
    map.getTerrain?.() && typeof map.queryTerrainElevation === "function"
      ? (lng, lat) => map.queryTerrainElevation([lng, lat], { exaggerated: true })
      : null;

  arcsLayer.setArcs(arcs, {
    mode,
    isDarkMap,
    liteMode: Boolean(liteMode),
    enabled: showTrails,
    sampleElevation,
  });

  const vehiclesLayer = arcsLayer?._vehiclesLayer || null;
  if (vehiclesLayer && typeof vehiclesLayer.setVehicles === "function") {
    const activeVehicles = showTrails ? extractActiveTransitVehicles(state, arcs) : [];
    vehiclesLayer.setVehicles(activeVehicles, {
      mode,
      isDarkMap,
      liteMode: Boolean(liteMode),
      enabled: showTrails && (travelling || (mode !== "hover_only" && mode !== "nav_on_demand")),
    });
  }
}

/**
 * 同步无极点空洞 WebGL2 球面晨昏线与旧 GeoJSON 降级带（WebGL2 就绪时隐藏阶梯状 GeoJSON 多边形）。
 */
export function syncSphericalTerminatorOverlay(
  map,
  terminatorLayer,
  lighting,
  { realDayNight = true, currentLayerMode = "vector3d", atmosphereLayer = null, atmosphereEnabled = true } = {}
) {
  if (!map || !lighting) return;
  const showTerm = Boolean(realDayNight) && currentLayerMode !== "night";
  const glReady = Boolean(terminatorLayer?.isReady?.());
  const isVectorMode = currentLayerMode === "vector3d";

  terminatorLayer?.updateSolar?.({
    subsolarLat: lighting.subsolar?.lat ?? 0,
    subsolarLng: lighting.subsolar?.lng ?? 0,
    visible: showTerm,
    isVectorMode,
  });

  atmosphereLayer?.updateAtmosphere?.({
    subsolarLat: lighting.subsolar?.lat ?? 0,
    subsolarLng: lighting.subsolar?.lng ?? 0,
    visible: Boolean(atmosphereEnabled),
    intensity: currentLayerMode === "night" ? 0.86 : isVectorMode ? 1.05 : 1.0,
  });

  // WebGL2 连续球面晨昏线就绪时彻底隐藏离散阶梯状 GeoJSON 灰带；仅在无 WebGL 降级时回退
  const showGeoFallback = showTerm && !glReady;
  for (const lid of ["mc-solar-twilight-outer", "mc-solar-twilight-fill", "mc-solar-night-fill", "mc-solar-sunset-rim"]) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", showGeoFallback ? "visible" : "none"); } catch (_) {}
    }
  }
}

/**
 * 同步 WebGL2 体积感羽化探索迷雾层 (`mc-fog-of-war-gl`)；仅在非 WebGL 降级环境回退至 GeoJSON（彻底禁用旧白斑 `mc-fog-circle`）。
 */
export function syncFogOfWarOverlay(
  map,
  state,
  { fogGlLayer = null, currentLayerMode = "vector3d", liteMode = false } = {}
) {
  if (!map) return;
  const isDarkMap = currentLayerMode === "satellite" || currentLayerMode === "sentinel2" || currentLayerMode === "night";
  const glReady = Boolean(fogGlLayer?.isReady?.());
  fogGlLayer?.updateFog?.(state, { isDarkMap, liteMode: Boolean(liteMode) });

  const showLegacyGeo = Boolean(state?.showFog) && !glReady;
  const { veilFeatures, haloFeatures } = showLegacyGeo ? buildFogOfWarGeoJson(state) : { veilFeatures: [], haloFeatures: [] };
  map.getSource?.("mc-fog-veil")?.setData({ type: "FeatureCollection", features: veilFeatures });
  map.getSource?.("mc-fog-halos")?.setData({ type: "FeatureCollection", features: haloFeatures });

  const legacyVis = showLegacyGeo ? "visible" : "none";
  for (const lid of ["mc-fog-veil-fill", "mc-fog-unlocked-halo", "mc-fog-unlocked-ring"]) {
    if (map.getLayer?.(lid)) {
      try { map.setLayoutProperty(lid, "visibility", legacyVis); } catch (_) {}
    }
  }
  if (map.getLayer?.("mc-fog-circle")) {
    try { map.setLayoutProperty("mc-fog-circle", "visibility", "none"); } catch (_) {}
  }
}

/**
 * 挂载全部 4 个 WebGL2 球面自定义图层（球面晨昏线 / 紧贴外缘瑞利大气晕 / 体积感羽化迷雾 / 高细分 3D 光弧）。
 */
export function mountGlobeCustomGlLayers(map, refs = {}) {
  if (!map || refs?._webglContextLost || !isMapStyleAlive(map)) return refs;
  const budget = refs?._gpuBudget || null;
  const isMobile = Boolean(budget?.isMobile);
  const [atmoLat, atmoLon] = Array.isArray(budget?.atmosphereSegments) ? budget.atmosphereSegments : (isMobile ? [48, 96] : [96, 192]);
  const [termLat, termLon] = Array.isArray(budget?.terminatorSegments) ? budget.terminatorSegments : (isMobile ? [32, 64] : [64, 128]);
  const [fogLat, fogLon] = Array.isArray(budget?.fogSphereSegments) ? budget.fogSphereSegments : (isMobile ? [24, 48] : [40, 80]);
  if (!map.getLayer?.("mc-cosmos-starfield-gl")) {
    try {
      const firstLayerId = map.getStyle?.()?.layers?.[0]?.id;
      refs.starfieldGlLayer = createCelestialStarfieldCustomLayer("mc-cosmos-starfield-gl", { liteMode: Boolean(refs?.state?.config?.lite_performance_mode) });
      map.addLayer(refs.starfieldGlLayer, firstLayerId);
    } catch (_) { refs.starfieldGlLayer = null; }
  }
  const beforeFog = map.getLayer?.("mc-fog-veil-fill") ? "mc-fog-veil-fill" : undefined;
  if (!map.getLayer?.("mc-solar-terminator-gl")) {
    try { refs.terminatorGlLayer = createSphericalTerminatorLayer("mc-solar-terminator-gl", { latBands: termLat, lonBands: termLon }); map.addLayer(refs.terminatorGlLayer, beforeFog); } catch (_) { refs.terminatorGlLayer = null; }
  }
  if (!map.getLayer?.("mc-globe-atmosphere-gl")) {
    try { refs.atmosphereGlLayer = createGlobeAtmosphereLayer("mc-globe-atmosphere-gl", { latBands: atmoLat, lonBands: atmoLon }); map.addLayer(refs.atmosphereGlLayer, beforeFog); } catch (_) { refs.atmosphereGlLayer = null; }
  }
  if (!map.getLayer?.("mc-fog-of-war-gl")) {
    try { refs.fogGlLayer = createFogOfWarCustomLayer("mc-fog-of-war-gl", { latBands: fogLat, lonBands: fogLon, isMobile }); map.addLayer(refs.fogGlLayer); } catch (_) { refs.fogGlLayer = null; }
  }
  if (!map.getLayer?.("mc-3d-parabolic-arcs")) {
    try { refs.arcs3dLayer = create3dArcsCustomLayer("mc-3d-parabolic-arcs", { isMobile }); map.addLayer(refs.arcs3dLayer); } catch (_) { refs.arcs3dLayer = null; }
  }
  if (!map.getLayer?.("mc-3d-transit-vehicles")) {
    try { refs.transitVehiclesLayer = create3dTransitVehiclesLayer("mc-3d-transit-vehicles", { isMobile }); map.addLayer(refs.transitVehiclesLayer); } catch (_) { refs.transitVehiclesLayer = null; }
  }
  if (refs.arcs3dLayer && refs.transitVehiclesLayer) {
    refs.arcs3dLayer._vehiclesLayer = refs.transitVehiclesLayer;
  }
  return refs;
}

/**
 * 严格按缩放分层同步太阳光照：
 * - 全球视角 (z < 6.5)：锁定中性深空 sky/light 常量，旋转地球绝不偏移昼夜或翻转右上角太阳徽章；
 * - 城市视角 (z >= 7.0)：仅对当前局部街区施加太阳方位光影与山体阴影，徽章仍绑定伙伴当地/UTC 太阳相位。
 */
export function applySolarLightingToMap(map, ctx, nowDate = new Date()) {
  if (!map || !ctx?.mlReady || ctx?._webglContextLost || !isMapStyleAlive(map)) return null;
  const zoom = Number(map.getZoom?.() ?? 2);
  const center = map.getCenter?.() || ctx.defaultCenter || { lat: 47.3769, lng: 8.5417 };
  const snap = ctx.state?.scene_snapshot;
  const badgeRef = snap && Number.isFinite(Number(snap.latitude)) && Number.isFinite(Number(snap.longitude))
    ? { lat: Number(snap.latitude), lng: Number(snap.longitude) }
    : ctx.defaultCenter || { lat: 47.3769, lng: 8.5417 };
  const weatherCode = String(snap?.weather?.code || snap?.weather?.condition || "").trim();
  const isCity = zoom >= 7.0;
  // WebGL2 球面晨昏线就绪时旧 GeoJSON 灰带图层已隐藏：不再构建 ~1,050 次三角运算的多边形、也不再跨 Worker 克隆 setData
  const glTerminatorReady = Boolean(ctx.terminatorGlLayer?.isReady?.());
  const lighting = computeSolarSkyAndLight(isCity ? center.lat : badgeRef.lat, isCity ? center.lng : badgeRef.lng, {
    date: nowDate, realDayNight: ctx.realDayNight, layerMode: ctx.currentLayerMode, theme: ctx.currentTheme, zoom, weatherCode,
    includeTerminatorGeoJson: !glTerminatorReady, skipTerminatorGeoJson: glTerminatorReady,
  });
  const badgeLighting = isCity
    ? computeSolarSkyAndLight(badgeRef.lat, badgeRef.lng, {
        date: nowDate, realDayNight: ctx.realDayNight, layerMode: ctx.currentLayerMode, theme: ctx.currentTheme, zoom: 12, weatherCode,
        includeTerminatorGeoJson: false, skipTerminatorGeoJson: true,
      })
    : lighting;
  const sig = isCity
    ? `c|${lighting.atmospherePreset || ""}|${lighting.phase}|${lighting.light.color}|${lighting.light.position.join(",")}|${ctx.currentLayerMode}|${ctx.currentTheme}`
    : `g|${ctx.realDayNight}|${ctx.currentLayerMode}`;
  if (sig !== ctx._lastSolarSig) {
    ctx._lastSolarSig = sig;
    try { map.setSky?.(lighting.sky); } catch (_) {}
    try { map.setLight?.(lighting.light); } catch (_) {}
  }
  const hsSig = isCity ? `${lighting.hillshadeDirection}|${lighting.hillshadeAltitude}` : "";
  if (isCity && hsSig !== ctx._lastHillshadeSig && map.getLayer?.("world-terrain-hillshade")) {
    ctx._lastHillshadeSig = hsSig;
    try {
      map.setPaintProperty("world-terrain-hillshade", "hillshade-illumination-direction", lighting.hillshadeDirection);
      if (Number.isFinite(lighting.hillshadeAltitude)) {
        map.setPaintProperty("world-terrain-hillshade", "hillshade-illumination-altitude", lighting.hillshadeAltitude);
      }
    } catch (_) {}
  }
  if (lighting.terminatorGeoJson && !glTerminatorReady) {
    setSourceDataIfChanged(map, "mc-solar-terminator", lighting.terminatorGeoJson, ctx._geoMemo instanceof Map ? ctx._geoMemo : null);
  }
  // 太阳直射点每分钟仅移动约 0.25°：参数未变时不重复推送 uniform、不重复 triggerRepaint
  const sub = lighting.subsolar || {};
  const termSig = [
    Number(sub.lat ?? 0).toFixed(2), Number(sub.lng ?? 0).toFixed(2),
    ctx.realDayNight, ctx.currentLayerMode, ctx._atmosphereGlEnabled !== false, glTerminatorReady,
  ].join("|");
  if (termSig !== ctx._lastTerminatorSig) {
    ctx._lastTerminatorSig = termSig;
    syncSphericalTerminatorOverlay(map, ctx.terminatorGlLayer, lighting, {
      realDayNight: ctx.realDayNight, currentLayerMode: ctx.currentLayerMode, atmosphereLayer: ctx.atmosphereGlLayer,
      atmosphereEnabled: ctx._atmosphereGlEnabled !== false,
    });
  }
  ctx.geHud?.updateSolarBadge?.(badgeLighting);
  return lighting;
}

export function registerMissingStyleImageHandler(map) {
  map?.on?.("styleimagemissing", (ev) => {
    const id = ev?.id;
    if (id && !map.hasImage?.(id)) {
      try { map.addImage?.(id, { width: 1, height: 1, data: new Uint8Array(4) }); } catch (_) {}
    }
  });
}

export function seedMapEnginePerformanceTuning(engine, tuning = null, { capabilities = null } = {}) {
  if (!engine) return null;
  if (tuning && typeof tuning === "object" && tuning.values && typeof tuning.values === "object") {
    const vals = tuning.values;
    engine._perfTuningValues = { ...(engine._perfTuningValues || {}), ...vals };
    engine._perfTuningSnapshot = tuning;
    if (vals.enable_3d_buildings !== undefined) {
      engine._perfEnable3dBuildings = Boolean(vals.enable_3d_buildings);
      engine.satBuildingsEnabled = engine._perfEnable3dBuildings;
    }
    if (vals.enable_terrain_3d !== undefined) engine.terrainEnabled = Boolean(vals.enable_terrain_3d);
    if (vals.enable_atmosphere_gl !== undefined) engine._atmosphereGlEnabled = Boolean(vals.enable_atmosphere_gl);
    if (typeof window !== "undefined" && !window.__MC_PERF_TUNING__?.values) {
      window.__MC_PERF_TUNING__ = { ...tuning, values: { ...vals } };
    }
    return engine._perfTuningValues;
  }
  if (!engine._perfTuningValues && capabilities && (!capabilities.webgl2 || capabilities.gpuTier === "software")) {
    const preValues = { enable_3d_buildings: false, enable_terrain_3d: false, enable_atmosphere_gl: false };
    engine._perfTuningValues = preValues;
    engine._perfTuningSnapshot = {
      profile: "auto",
      resolved_profile: capabilities.webgl2 ? "eco" : "compat",
      pre_seeded: true,
      values: { ...preValues },
    };
    engine._perfEnable3dBuildings = false;
    engine.satBuildingsEnabled = false;
    engine.terrainEnabled = false;
    engine._atmosphereGlEnabled = false;
    return preValues;
  }
  return engine._perfTuningValues || null;
}

export function prepareStyleWithPerfTuning(styleObj, engine, sanitizeFlat) {
  const base = engine?.renderTier === "flat" && typeof sanitizeFlat === "function" ? sanitizeFlat(styleObj) : styleObj;
  if (!base || !Array.isArray(base.layers)) return base;
  const disable3d = engine?._perfEnable3dBuildings === false || engine?._perfTuningValues?.enable_3d_buildings === false;
  if (!disable3d) return base;
  return {
    ...base,
    layers: base.layers.map((layer) =>
      layer && ["building-3d", "mc-buildings-extrusion", "mc-sat-ofm-3d-buildings"].includes(layer.id)
        ? { ...layer, layout: { ...(layer.layout || {}), visibility: "none" } }
        : layer
    ),
  };
}

/**
 * Live hot-apply performance tuning knobs (`enable_3d_buildings`, `enable_terrain_3d`,
 * `enable_atmosphere_gl`, `max_dpr`, `arc_animation_mode`, `target_fps`) onto a live
 * `MapEngineManager` / MapLibre instance without requiring a page reload.
 */
export function applyMapEnginePerformanceTuning(engine, values = {}, snapshot = null) {
  if (!engine || !values || typeof values !== "object") return null;
  engine._perfTuningValues = { ...(engine._perfTuningValues || {}), ...values };
  engine._perfTuningSnapshot = snapshot || engine._perfTuningSnapshot || null;
  const map = engine.mlMap || null;
  const ready = Boolean(map && engine.mlReady && !engine._webglContextLost && isMapStyleAlive(map));
  const applied = {};

  if (values.enable_3d_buildings !== undefined) {
    const enabled = Boolean(values.enable_3d_buildings);
    engine.satBuildingsEnabled = enabled;
    engine._perfEnable3dBuildings = enabled;
    const vis = enabled ? "visible" : "none";
    if (ready) {
      if (enabled) engine._maybeAttachSatelliteStreetBuildings?.();
      for (const lid of ["building-3d", "mc-buildings-extrusion", "mc-sat-ofm-3d-buildings"]) {
        if (map.getLayer?.(lid)) {
          try { map.setLayoutProperty(lid, "visibility", vis); } catch (_) {}
        }
      }
    }
    applied.enable_3d_buildings = enabled;
  }

  if (values.enable_terrain_3d !== undefined) {
    const enabled = Boolean(values.enable_terrain_3d);
    engine.terrainEnabled = enabled;
    if (enabled) {
      engine.terrainDegraded = false;
      engine._terrainErrorCount = 0;
      engine._ensureTerrainAndHillshade?.();
    }
    engine._applyTerrainState?.();
    applied.enable_terrain_3d = enabled;
  }

  if (values.enable_atmosphere_gl !== undefined) {
    const enabled = Boolean(values.enable_atmosphere_gl);
    engine._atmosphereGlEnabled = enabled;
    engine.atmosphereGlLayer?.updateAtmosphere?.({ visible: enabled });
    if (ready) engine._applySolarLighting?.();
    applied.enable_atmosphere_gl = enabled;
  }

  if (Number.isFinite(Number(values.max_dpr))) {
    const dprCap = Math.min(2.0, Math.max(1.0, Number(values.max_dpr)));
    const hostDpr = typeof window !== "undefined" && Number(window.devicePixelRatio) > 0 ? Number(window.devicePixelRatio) : dprCap;
    const effDpr = Math.min(hostDpr, dprCap);
    if (typeof engine._setBasePixelRatio === "function") engine._setBasePixelRatio(effDpr);
    else { try { map?.setPixelRatio?.(effDpr); } catch (_) {} }
    applied.max_dpr = effDpr;
  }

  if (values.arc_animation_mode !== undefined) {
    const mode = String(values.arc_animation_mode || "smooth").trim().toLowerCase();
    engine._arcAnimationMode = mode;
    if (mode === "static") engine._stopArcPulseLoop?.();
    applied.arc_animation_mode = mode;
  }

  if (values.target_fps !== undefined) {
    engine._targetFps = Math.max(0, Math.round(Number(values.target_fps) || 0));
    applied.target_fps = engine._targetFps;
  }

  if (typeof engine._syncHud === "function") engine._syncHud();
  else if (engine.activeTier === "tier1_maplibre" && typeof engine._updateBadge === "function" && typeof engine._badgeForStyleMode === "function") {
    engine._updateBadge(engine._badgeForStyleMode(engine.resolvedStyleMode), engine.resolvedStyleMode === "raster_fallback");
  }
  if (ready) { try { map?.triggerRepaint?.(); } catch (_) {} }
  return applied;
}
