/** Tier 0 · 100% 离线保障 3D 正射地球仪 & 风格化 2.5D 城市微缩画布引擎（纯 Canvas2D） */
import { companionPoint } from "./transit-progress.js";
import { roleMonogram } from "./avatar-state.js";
import { resolveUserFocusLatLng } from "./map-layer-prefs.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { formatJourneyProgress, isPlaceUndiscovered } from "./journey-planner.js";
import { attachTier0PlaceDrag, createMultiTouchController } from "./map-mobile-gestures.js";
import { isDistanceArcVisible, isEdgeOnDemandVisible } from "./route-geometry.js";
import { clusterPhotoPinsByLocation } from "./map-marker-reconciler.js";

const DEG = Math.PI / 180;
const RAD = 180 / Math.PI;
const _poly = (id, name, coords) => ({ properties: { id, name }, geometry: { type: "Polygon", coordinates: [coords] } });
const FALLBACK_CONTINENTS = {
  type: "FeatureCollection",
  features: [
    _poly("eurasia", "欧亚大陆", [
      [-9.5, 37], [-4.5, 48.4], [8.5, 57], [28, 71], [74, 72.5], [135, 71.5], [165, 68.5], [156, 51], [135, 44], [122, 31],
      [114, 22.3], [103.8, 1.3], [89, 22], [77.5, 8.1], [67, 25], [45, 12.8], [35.5, 36.5], [13.5, 45.5], [-5.5, 36], [-9.5, 37],
    ]),
    _poly("japan", "日本列岛", [[130, 31.5], [135.5, 34.5], [139.8, 35.4], [145, 43.3], [141.5, 45.2], [138, 37.5], [130, 31.5]]),
    _poly("africa", "非洲", [[-17.5, 14.7], [-5.8, 35.8], [32.5, 31.2], [51.2, 11.8], [35, -24], [18.4, -34.4], [9, 4], [-17.5, 14.7]]),
    _poly("north_america", "北美洲", [[-165, 60], [-130, 70], [-65, 62], [-53, 47], [-81, 25], [-97, 19], [-117, 32.5], [-165, 60]]),
    _poly("south_america", "南美洲", [[-79, 9], [-50, 1.5], [-35, -6], [-48, -26], [-67, -54.5], [-72, -35], [-81, -5], [-79, 9]]),
    _poly("australia", "大洋洲", [[114, -22], [131, -12], [142.5, -10.8], [153.5, -28], [149.5, -37.5], [125, -33.5], [114, -22]]),
  ],
  cities: [
    { name: "苏黎世", lat: 47.3769, lng: 8.5417 }, { name: "上海", lat: 31.2304, lng: 121.4737 },
    { name: "新加坡", lat: 1.3521, lng: 103.8198 }, { name: "巴黎", lat: 48.8566, lng: 2.3522 },
  ],
};

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
function latLngToVec3(lat, lng) { const phi = lat * DEG, lam = lng * DEG, cp = Math.cos(phi); return [cp * Math.cos(lam), Math.sin(phi), cp * Math.sin(lam)]; }
function vec3ToLatLng(v) { return [Math.asin(clamp(v[1], -1, 1)) * RAD, Math.atan2(v[2], v[0]) * RAD]; }
function slerpPoints(lat1, lng1, lat2, lng2, steps = 36) {
  const a = latLngToVec3(lat1, lng1), b = latLngToVec3(lat2, lng2);
  const omega = Math.acos(clamp(a[0] * b[0] + a[1] * b[1] + a[2] * b[2], -1, 1));
  const pts = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    let x, y, z;
    if (omega < 1e-4) { x = a[0] + (b[0] - a[0]) * t; y = a[1] + (b[1] - a[1]) * t; z = a[2] + (b[2] - a[2]) * t; }
    else {
      const s0 = Math.sin((1 - t) * omega) / Math.sin(omega), s1 = Math.sin(t * omega) / Math.sin(omega);
      x = s0 * a[0] + s1 * b[0]; y = s0 * a[1] + s1 * b[1]; z = s0 * a[2] + s1 * b[2];
    }
    const len = Math.hypot(x, y, z) || 1;
    const [lat, lng] = vec3ToLatLng([x / len, y / len, z / len]);
    pts.push({ lat, lng, t });
  }
  return pts;
}

export class MapTier0Canvas {
  constructor(canvas, callbacks = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.callbacks = callbacks;

    this.geoData = FALLBACK_CONTINENTS;
    this._hdLayers = { countries: null, coastline: null, rivers: null, lakes: null };
    this._hdLoading = false; this._hdLoadedPackId = ""; this._hdPackMeta = null; this._hdSeq = 0;
    this.state = null;

    // 视图摄像机参数（zoom < 4.8 为 3D 地球仪，>= 4.8 为 2.5D 城市微缩图）
    this.centerLat = 36.0671; this.centerLng = 120.3826; this.zoom = 13.6;
    this.targetLat = 36.0671; this.targetLng = 120.3826; this.targetZoom = 13.6;
    this.width = 800; this.height = 600; this.dpr = 1;
    this._dragging = false; this._dragMoved = false; this._draggingPlace = null;
    this._lastX = 0; this._lastY = 0; this._hitTargets = []; this._particles = [];
    this._raf = null; this._active = false;
    this._lastTime = 0; this._lastRenderNow = 0; this._clock = 0;
    this.renderTier = "full"; this.hoveredRouteKey = null;
    this._avatarSrc = ""; this._avatarImg = null; this._avatarReady = false;
    this._boundResize = () => this.resize();
    this._paletteCache = null; this._paletteThemeKey = null; this._resizeObserver = null;
    this._bindEvents(); this._initParticles();
  }

  invalidateHdGeoPack(nextGeo = null) {
    this._hdSeq += 1; this._hdLoading = false; this._hdLoadedPackId = "";
    this._hdLayers = { countries: null, coastline: null, rivers: null, lakes: null };
    if (nextGeo) this.setGeoData(nextGeo);
  }

  setGeoData(geo) {
    if (!geo || !Array.isArray(geo.features) || !geo.features.length) return;
    this.geoData = geo;
    this._hdPackMeta = geo.hd_pack?.installed && geo.hd_pack.layers ? geo.hd_pack : null;
    if (!this._hdPackMeta) { this.invalidateHdGeoPack(); return; }
    // R16-17: Never prefetch HD Tier-0 layers during online WebGL boot or text tier; load only when Tier-0 is active
    if (this._active && this.renderTier !== "text") this._maybeLoadHdGeoPack(this._hdPackMeta);
  }

  async _maybeLoadHdGeoPack(hdPack) {
    if (!this._active || this.renderTier === "text" || typeof fetch !== "function") return;
    const pid = String(hdPack?.pack_id || "pack_offline_geo_hd_v1");
    const ver = String(hdPack?.content_version || hdPack?.version || hdPack?.updated_at || "");
    const cacheKey = `${pid}:${ver}`;
    if ((this._hdLoading && this._hdLoadingKey === cacheKey) || this._hdLoadedPackId === cacheKey) return;
    const seq = ++this._hdSeq;
    this._hdLoading = true; this._hdLoadingKey = cacheKey;
    const withVer = (u) => (!u || !ver ? u : `${u}${u.includes("?") ? "&" : "?"}v=${encodeURIComponent(ver)}`);
    const loadJson = async (url) => {
      if (!url) return null;
      try {
        const res = await fetch(withVer(url), { credentials: "same-origin" });
        if (!res.ok) return null;
        const doc = await res.json();
        return doc && Array.isArray(doc.features) ? doc.features : null;
      } catch (_) { return null; }
    };
    const isPoly = (f) => f?.geometry?.type === "Polygon" || f?.geometry?.type === "MultiPolygon";
    const isLine = (f) => f?.geometry?.type === "LineString" || f?.geometry?.type === "MultiLineString";
    try {
      const L = hdPack.layers || {};
      const [rawCountries, rawCoast, lakes, rivers] = await Promise.all([
        loadJson(L.countries?.url), loadJson(L.coastline?.url), loadJson(L.lakes?.url), loadJson(L.rivers?.url),
      ]);
      if (seq !== this._hdSeq || !this._active || this.renderTier === "text") return;
      const polys = (rawCountries || []).filter(isPoly);
      const coastLines = [...(rawCoast || []).filter(isLine), ...(rawCountries || []).filter(isLine)];
      this._hdLayers.countries = polys.length ? polys : null;
      this._hdLayers.coastline = coastLines.length ? coastLines : null;
      this._hdLayers.lakes = lakes?.length ? lakes.filter(isPoly) : null;
      this._hdLayers.rivers = rivers?.length ? rivers.filter(isLine) : null;
      if (polys.length || coastLines.length || lakes?.length || rivers?.length) this._hdLoadedPackId = cacheKey;
    } finally {
      if (seq === this._hdSeq) { this._hdLoading = false; this._hdLoadingKey = ""; }
    }
  }

  setState(appState) {
    const prevWorldId = this.state?.world?.world_id;
    this.state = appState;
    if (appState?.world?.world_id && appState.world.world_id !== prevWorldId) {
      const def = appState.world.default_center;
      if (def && Number.isFinite(def.lat) && Number.isFinite(def.lng)) {
        this.flyTo(def.lat, def.lng, def.zoom || 13.8, true);
      }
    }
  }

  setRenderTier(tier = "full") { this.renderTier = String(tier || "full").toLowerCase(); }
  setHoveredRouteKey(routeKey = null) { this.hoveredRouteKey = routeKey ? String(routeKey) : null; }

  start() {
    if (this._active) return;
    this._active = true;
    if (this._hdPackMeta && this.renderTier !== "text") this._maybeLoadHdGeoPack(this._hdPackMeta);
    if (!this._gestureCleanup) this._bindEvents();
    this.resize();
    window.addEventListener("resize", this._boundResize);
    if (typeof ResizeObserver === "function" && this.canvas) {
      try { this._resizeObserver = new ResizeObserver(() => this.resize()); this._resizeObserver.observe(this.canvas); } catch (_) {}
    }
    const tick = (now) => {
      if (!this._active) return;
      if (typeof document !== "undefined" && document.hidden) { this._raf = null; return; }
      const capped = Boolean(this.state?.config?.lite_performance_mode || this.renderTier === "flat");
      if (capped && this._lastRenderNow && now - this._lastRenderNow < 33.0) { this._raf = requestAnimationFrame(tick); return; }
      this._lastRenderNow = now;
      const dt = Math.min(0.05, Math.max(0.001, (now - this._lastTime) / 1000));
      this._lastTime = now; this._clock += dt;
      try { this._stepCamera(dt); this.render(dt); } catch (_) {}
      this._raf = requestAnimationFrame(tick);
    };
    this._tickLoop = tick;
    if (typeof document !== "undefined" && !this._boundVis) {
      this._boundVis = () => {
        if (!this._active) return;
        if (document.hidden) { if (this._raf) { cancelAnimationFrame(this._raf); this._raf = null; } }
        else if (!this._raf) { this._lastTime = performance.now(); this._raf = requestAnimationFrame(this._tickLoop); }
      };
      document.addEventListener("visibilitychange", this._boundVis, { passive: true });
    }
    this._lastTime = performance.now();
    this._lastRenderNow = 0;
    if (typeof document === "undefined" || !document.hidden) this._raf = requestAnimationFrame(tick);
  }

  stop() {
    this._active = false;
    window.removeEventListener("resize", this._boundResize);
    if (this._boundVis && typeof document !== "undefined") { document.removeEventListener("visibilitychange", this._boundVis); this._boundVis = null; }
    if (this._resizeObserver) { try { this._resizeObserver.disconnect(); } catch (_) {} this._resizeObserver = null; }
    if (this._raf) { cancelAnimationFrame(this._raf); this._raf = null; }
    this._gestureCleanup?.(); this._gestureCleanup = null;
    this._tier0DragCleanup?.(); this._tier0DragCleanup = null;
  }

  destroy() { this.stop(); }

  resize() {
    if (!this.canvas) return;
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const lite = Boolean(this.state?.config?.lite_performance_mode);
    const maxDpr = lite ? 1.25 : 2;
    this.dpr = Math.min(window.devicePixelRatio || 1, maxDpr);
    this.width = Math.round(rect.width);
    this.height = Math.round(rect.height);
    this.canvas.width = Math.round(this.width * this.dpr);
    this.canvas.height = Math.round(this.height * this.dpr);
  }

  flyTo(lat, lng, zoom = 14.0, immediate = false) {
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return;
    this.targetLat = clamp(lat, -82, 82);
    this.targetLng = ((lng + 540) % 360) - 180;
    this.targetZoom = clamp(zoom, 1.3, 16.5);
    if (immediate) {
      this.centerLat = this.targetLat;
      this.centerLng = this.targetLng;
      this.zoom = this.targetZoom;
    }
  }

  toggleGlobeView() {
    if (this.targetZoom >= 4.8) {
      this.flyTo(44, 68, 2.1);
    } else {
      const snap = this.state?.scene_snapshot;
      const lat = snap?.latitude ?? this.state?.world?.default_center?.lat ?? 36.0671;
      const lng = snap?.longitude ?? this.state?.world?.default_center?.lng ?? 120.3826;
      this.flyTo(lat, lng, 14.0);
    }
  }

  _stepCamera(dt) {
    const k = Math.min(1, dt * 6.5);
    this.centerLat += (this.targetLat - this.centerLat) * k;
    let dLng = this.targetLng - this.centerLng;
    if (dLng > 180) dLng -= 360;
    if (dLng < -180) dLng += 360;
    this.centerLng = ((this.centerLng + dLng * k + 540) % 360) - 180;
    this.zoom += (this.targetZoom - this.zoom) * k;
  }

  _bindEvents() {
    const el = this.canvas;
    if (!el) return;
    const applyPanDelta = (dx, dy, immediate = true) => {
      if (this.zoom < 4.8) {
        const scale = 0.28 / Math.max(0.7, this.zoom * 0.55);
        this.targetLng = ((this.targetLng - dx * scale + 540) % 360) - 180;
        this.targetLat = clamp(this.targetLat + dy * scale, -78, 78);
      } else {
        const degPerPx = 360 / (256 * Math.pow(2, this.zoom));
        const cosLat = Math.max(0.25, Math.cos(this.centerLat * DEG));
        this.targetLng = ((this.targetLng - (dx * degPerPx) / cosLat + 540) % 360) - 180;
        this.targetLat = clamp(this.targetLat + dy * degPerPx, -82, 82);
      }
      if (immediate) {
        this.centerLng = this.targetLng;
        this.centerLat = this.targetLat;
      }
    };
    this._tier0DragCleanup?.();
    this._tier0DragCleanup = attachTier0PlaceDrag(el, this);

    this._gestureCleanup?.();
    this._gestureCleanup = createMultiTouchController(el, {
      onPan: (dx, dy) => applyPanDelta(dx, dy, true),
      onFling: (vx, vy) => applyPanDelta(clamp(vx * 95, -240, 240), clamp(vy * 95, -240, 240), false),
      onPinch: ({ zoomDelta, panDx, panDy, midX, midY }) => {
        if (panDx || panDy) applyPanDelta(panDx, panDy, true);
        const prevZ = this.zoom;
        const nextZ = clamp(prevZ + zoomDelta, 1.3, 16.5);
        this.targetZoom = nextZ;
        this.zoom = nextZ;
        // 城市微缩模式下以双指中点为焦点缩放
        if (nextZ >= 4.8 && Math.abs(nextZ - prevZ) > 1e-4) {
          const rect = el.getBoundingClientRect?.();
          if (rect && rect.width > 0 && rect.height > 0) {
            const k = 1 - Math.pow(2, prevZ - nextZ);
            applyPanDelta((rect.width * 0.5 - midX) * k, (rect.height * 0.5 - midY) * k, true);
          }
        }
      },
      onTap: (x, y) => this._handleClick(x, y),
      onWheel: (deltaY) => { this.targetZoom = clamp(this.targetZoom + (deltaY > 0 ? -0.65 : 0.65), 1.3, 16.5); },
      onDoubleClick: () => { this.targetZoom = clamp(this.targetZoom + 2.2, 1.3, 16.5); },
    });
  }

  _handleClick(x, y) {
    for (let i = this._hitTargets.length - 1; i >= 0; i--) {
      const t = this._hitTargets[i];
      if (Math.hypot(x - t.x, y - t.y) <= t.r) {
        if (t.type === "photo" && this.callbacks.onOpenPhoto) {
          this.callbacks.onOpenPhoto(t.photo);
          return;
        }
        if (t.type === "place") {
          if (
            t.place.indoor_space_id &&
            this.state?.selectedPlaceId === t.place.place_id &&
            this.callbacks.onEnterIndoor
          ) {
            this.callbacks.onEnterIndoor(t.place);
            return;
          }
          if (this.zoom < 4.8 && Number.isFinite(t.place.lat)) {
            this.flyTo(t.place.lat, t.place.lng, 14.0);
          }
          this.callbacks.onSelectPlace?.(t.place);
          return;
        }
        if (t.type === "globe_toggle") {
          this.toggleGlobeView();
          return;
        }
      }
    }
  }

  _readPalette() {
    const themeKey = `${document.documentElement?.dataset?.theme || ""}|${document.documentElement?.dataset?.embedTheme || ""}`;
    if (this._paletteCache && this._paletteThemeKey === themeKey) return this._paletteCache;
    const cs = getComputedStyle(document.documentElement);
    const get = (k, fb) => cs.getPropertyValue(k).trim() || fb;
    this._paletteThemeKey = themeKey;
    this._paletteCache = {
      ocean: get("--mc-map-ocean", "#dce5e8"), oceanDeep: get("--mc-map-ocean-deep", "#c5d4db"),
      land: get("--mc-map-land", "#efe9dc"), landStroke: get("--mc-map-land-stroke", "#c4b79f"),
      park: get("--mc-map-park", "#dde6d5"), water: get("--mc-map-water", "#c8dce3"),
      road: get("--mc-map-road", "#fbf8f1"), roadMajor: get("--mc-map-road-major", "#e6d6bc"),
      building: get("--mc-map-building", "#e2d8c5"), buildingTop: get("--mc-map-building-top", "#f2ebe0"),
      arc: get("--mc-map-arc", "#b57c3e"), flight: get("--mc-map-flight", "#c88a3b"),
      distance: get("--mc-map-distance", "#6b889c"), fog: get("--mc-map-fog", "rgba(240,235,224,0.78)"),
      grid: get("--mc-map-grid", "rgba(120,104,82,0.12)"), accent: get("--mc-accent", "#9a6f45"),
      accentSolid: get("--mc-accent-solid", "#87613d"), surface: get("--mc-surface-raised", "#ffffff"),
      text: get("--mc-text-strong", "#25221d"), textSoft: get("--mc-text-soft", "#5f594e"),
      glow: get("--mc-window-glow", "#f5c978"), scheme: get("--mc-scheme", "light"),
    };
    return this._paletteCache;
  }

  _initParticles() {
    this._particles = [];
    for (let i = 0; i < 48; i++) {
      this._particles.push({
        x: Math.random(),
        y: Math.random(),
        speed: 0.14 + Math.random() * 0.25,
        size: 1.5 + Math.random() * 2.5,
        drift: (Math.random() - 0.5) * 0.12,
      });
    }
  }

  render(dt) {
    const ctx = this.ctx;
    if (!ctx || !this.width || !this.height) return;
    const pal = this._readPalette();
    this._hitTargets = [];

    ctx.save();
    ctx.scale(this.dpr, this.dpr);

    if (this.zoom < 4.8) {
      this._renderGlobe(ctx, pal);
    } else {
      this._renderCity(ctx, pal, dt);
    }

    // 左上角地球/城市快速缩放切钮提示（画布内轻提示，便于离线纯鼠标操控）
    this._renderZoomModeHint(ctx, pal);

    ctx.restore();
  }

  // ==================== 模式 A：正射 3D 旋转地球仪 ====================

  _projectGlobe(lat, lng, cx, cy, R, altitude = 0) {
    const phi = lat * DEG;
    const lam = lng * DEG;
    const phi0 = this.centerLat * DEG;
    const lam0 = this.centerLng * DEG;
    const dLam = lam - lam0;
    const cosPhi = Math.cos(phi);
    const sinPhi = Math.sin(phi);
    const cosPhi0 = Math.cos(phi0);
    const sinPhi0 = Math.sin(phi0);

    const cosC = sinPhi0 * sinPhi + cosPhi0 * cosPhi * Math.cos(dLam);
    const rEff = R * (1 + altitude);
    const x = cx + rEff * cosPhi * Math.sin(dLam);
    const y = cy - rEff * (cosPhi0 * sinPhi - sinPhi0 * cosPhi * Math.cos(dLam));
    return { x, y, visible: cosC >= -0.02, depth: cosC };
  }

  _renderGlobe(ctx, pal) {
    const w = this.width;
    const h = this.height;
    const cx = w * 0.5;
    const cy = h * 0.5;
    const baseR = Math.min(w, h) * 0.36;
    const R = clamp(baseR * (0.68 + this.zoom * 0.22), 95, Math.min(w, h) * 0.62);

    // 纸感星空 / 柔和背景
    const bgGrad = ctx.createRadialGradient(cx, cy, R * 0.4, cx, cy, Math.max(w, h) * 0.78);
    if (pal.scheme === "dark") {
      bgGrad.addColorStop(0, "#182742");
      bgGrad.addColorStop(1, "#090f1c");
    } else {
      bgGrad.addColorStop(0, pal.ocean);
      bgGrad.addColorStop(1, pal.oceanDeep);
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    // 球体外大气光晕
    const halo = ctx.createRadialGradient(cx, cy, R * 0.94, cx, cy, R * 1.16);
    halo.addColorStop(0, pal.scheme === "dark" ? "rgba(124,184,255,0.22)" : "rgba(154,111,69,0.16)");
    halo.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.16, 0, Math.PI * 2);
    ctx.fill();

    // 球体主体裁剪
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.clip();

    const sphereGrad = ctx.createRadialGradient(cx - R * 0.32, cy - R * 0.28, R * 0.12, cx, cy, R);
    sphereGrad.addColorStop(0, pal.ocean);
    sphereGrad.addColorStop(1, pal.oceanDeep);
    ctx.fillStyle = sphereGrad;
    ctx.fillRect(cx - R, cy - R, R * 2, R * 2);

    // 经纬网线
    ctx.strokeStyle = pal.grid;
    ctx.lineWidth = 0.8;
    for (let lat = -60; lat <= 60; lat += 30) {
      ctx.beginPath();
      let started = false;
      for (let lng = -180; lng <= 180; lng += 6) {
        const p = this._projectGlobe(lat, lng, cx, cy, R);
        if (p.visible) { if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); }
        else started = false;
      }
      ctx.stroke();
    }
    for (let lng = -180; lng < 180; lng += 30) {
      ctx.beginPath();
      let started = false;
      for (let lat = -84; lat <= 84; lat += 6) {
        const p = this._projectGlobe(lat, lng, cx, cy, R);
        if (p.visible) { if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); }
        else started = false;
      }
      ctx.stroke();
    }

    // 陆地多边形（仅接收真实 Polygon/MultiPolygon；纯线 coastline 叠加描边，绝不顶掉陆地底色）
    const features = (this._hdLayers.countries?.length ? this._hdLayers.countries : null) || this.geoData?.features || [];
    const stride = this._hdLayers.countries ? (this.zoom < 2.4 ? 4 : this.zoom < 3.6 ? 2 : 1) : 1;
    ctx.fillStyle = pal.land;
    ctx.strokeStyle = pal.landStroke;
    ctx.lineWidth = this._hdLayers.countries ? 0.85 : 1.1;
    for (const f of features) {
      const gType = f.geometry?.type;
      const rings = gType === "Polygon" ? f.geometry.coordinates : gType === "MultiPolygon" ? f.geometry.coordinates.flat(1) : [];
      for (const ring of rings) {
        ctx.beginPath();
        let anyVisible = false;
        let started = false;
        for (let i = 0; i < ring.length; i += stride) {
          const [lng, lat] = ring[i];
          const p = this._projectGlobe(lat, lng, cx, cy, R);
          if (p.depth > -0.18) {
            anyVisible = true;
            if (!started) { ctx.moveTo(p.x, p.y); started = true; } else { ctx.lineTo(p.x, p.y); }
          }
        }
        if (anyVisible) { ctx.closePath(); ctx.fill(); ctx.stroke(); }
      }
    }
    if (this._hdLayers.coastline?.length) {
      ctx.strokeStyle = pal.landStroke; ctx.lineWidth = 0.9;
      for (const f of this._hdLayers.coastline) {
        const g = f.geometry;
        const lines = g?.type === "LineString" ? [g.coordinates] : g?.type === "MultiLineString" ? g.coordinates : [];
        for (const line of lines) {
          ctx.beginPath(); let started = false;
          for (let i = 0; i < line.length; i += stride) {
            const p = this._projectGlobe(line[i][1], line[i][0], cx, cy, R);
            if (p.depth > -0.1) { if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); } else started = false;
          }
          ctx.stroke();
        }
      }
    }
    // 已安装 HD 拓展包时叠加 1:10m 湖泊与主要河流矢量层
    if (this._hdLayers.lakes?.length) {
      ctx.fillStyle = pal.ocean;
      for (const f of this._hdLayers.lakes) {
        const g = f.geometry;
        const rings = g?.type === "Polygon" ? g.coordinates : g?.type === "MultiPolygon" ? g.coordinates.flat(1) : [];
        for (const ring of rings) {
          ctx.beginPath();
          let any = false, started = false;
          for (let i = 0; i < ring.length; i += stride) {
            const p = this._projectGlobe(ring[i][1], ring[i][0], cx, cy, R);
            if (p.depth > 0.02) { any = true; if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); }
          }
          if (any) { ctx.closePath(); ctx.fill(); }
        }
      }
    }
    if (this._hdLayers.rivers?.length && this.zoom >= 1.8) {
      ctx.strokeStyle = pal.ocean;
      ctx.lineWidth = 0.7;
      for (const f of this._hdLayers.rivers) {
        const g = f.geometry;
        const lines = g?.type === "LineString" ? [g.coordinates] : g?.type === "MultiLineString" ? g.coordinates : [];
        for (const line of lines) {
          ctx.beginPath();
          let started = false;
          for (let i = 0; i < line.length; i += stride) {
            const p = this._projectGlobe(line[i][1], line[i][0], cx, cy, R);
            if (p.depth > 0.05) { if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); }
            else started = false;
          }
          ctx.stroke();
        }
      }
    }

    // 实时昼夜晨昏线阴影
    this._renderSolarTerminator(ctx, cx, cy, R, pal);

    ctx.restore();

    // 球体精致边框
    ctx.strokeStyle = pal.landStroke;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.stroke();

    // 跨洲航班弧线与真实距离弧线
    if (this.state?.showTrails !== false) {
      this._renderGlobeArcs(ctx, cx, cy, R, pal);
    }

    // 城市参考点
    for (const c of this.geoData?.cities || []) {
      const p = this._projectGlobe(c.lat, c.lng, cx, cy, R);
      if (!p.visible) continue;
      ctx.fillStyle = pal.textSoft;
      ctx.beginPath();
      ctx.arc(p.x, p.y, 2.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = "11px var(--mc-font-sans)";
      ctx.fillText(c.name, p.x + 5, p.y + 3);
    }

    // 世界地点节点与角色当前位置
    const places = this.state?.places || [];
    const curPlaceId = this.state?.scene_snapshot?.place_id;
    for (const place of places) {
      if (!Number.isFinite(place.lat) || !Number.isFinite(place.lng)) continue;
      const p = this._projectGlobe(place.lat, place.lng, cx, cy, R);
      if (!p.visible) continue;
      const isCur = place.place_id === curPlaceId;
      const isFog = place.fog_state === "heard" && this.state?.showFog;

      ctx.save();
      ctx.fillStyle = isCur ? pal.accentSolid : isFog ? pal.fog : pal.surface;
      ctx.strokeStyle = pal.accent;
      ctx.lineWidth = isCur ? 2.5 : 1.5;
      ctx.beginPath();
      ctx.arc(p.x, p.y, isCur ? 8 : 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.restore();

      this._hitTargets.push({ type: "place", place, x: p.x, y: p.y, r: 16 });
    }

    // 角色当前呼吸光环
    const snap = this.state?.scene_snapshot;
    if (snap && Number.isFinite(snap.latitude) && Number.isFinite(snap.longitude)) {
      const p = this._projectGlobe(snap.latitude, snap.longitude, cx, cy, R);
      if (p.visible) {
        this._drawRolePulse(ctx, p.x, p.y, pal, snap.role_name || "伴");
      }
    }
  }

  _renderSolarTerminator(ctx, cx, cy, R, pal) {
    const now = new Date();
    const utcHours = now.getUTCHours() + now.getUTCMinutes() / 60;
    const subSolarLng = (12 - utcHours) * 15;
    const dayOfYear = Math.floor((now - new Date(now.getUTCFullYear(), 0, 0)) / 86400000);
    const decl = -23.44 * Math.cos(((2 * Math.PI) / 365) * (dayOfYear + 10));
    const sunVec = latLngToVec3(decl, subSolarLng);

    // 用低频步长网格绘制柔和夜侧遮罩（零性能负担）
    const step = 12;
    ctx.fillStyle = pal.scheme === "dark" ? "rgba(4, 9, 20, 0.45)" : "rgba(25, 36, 58, 0.22)";
    for (let py = cy - R; py <= cy + R; py += step) {
      for (let px = cx - R; px <= cx + R; px += step) {
        const nx = (px - cx) / R;
        const ny = (cy - py) / R;
        const r2 = nx * nx + ny * ny;
        if (r2 > 1) continue;
        const nz = Math.sqrt(1 - r2);
        // 球面点逆投影回地理坐标
        const phi0 = this.centerLat * DEG;
        const lam0 = this.centerLng * DEG;
        const lat = Math.asin(clamp(ny * Math.cos(phi0) + nz * Math.sin(phi0), -1, 1));
        const lng = lam0 + Math.atan2(nx, nz * Math.cos(phi0) - ny * Math.sin(phi0));
        const v = [Math.cos(lat) * Math.cos(lng), Math.sin(lat), Math.cos(lat) * Math.sin(lng)];
        const dot = v[0] * sunVec[0] + v[1] * sunVec[1] + v[2] * sunVec[2];
        if (dot < 0) {
          ctx.fillRect(px - step * 0.5, py - step * 0.5, step + 0.5, step + 0.5);
        }
      }
    }
  }

  _renderGlobeArcs(ctx, cx, cy, R, pal) {
    const places = this.state?.places || [];
    const placeMap = new Map(places.map((p) => [p.place_id, p]));
    const snap = this.state?.scene_snapshot;
    const selectedPlaceId = this.state?.selectedPlaceId || null;

    // 按需渲染航班与跨城弧线（默认隐藏，仅悬停 / 选中 / 活跃通勤时呈现）
    for (const edge of this.state?.edges || []) {
      const vis = isEdgeOnDemandVisible(edge, { hoveredRouteKey: this.hoveredRouteKey, selectedPlaceId, snap });
      if (!vis.visible) continue;
      const a = placeMap.get(edge.from_place_id);
      const b = placeMap.get(edge.to_place_id);
      if (!a || !b || !Number.isFinite(a.lat) || !Number.isFinite(b.lat)) continue;
      const dist = Math.hypot(a.lat - b.lat, a.lng - b.lng);
      if (dist < 1.2 && edge.mode !== "flight" && !vis.highlighted) continue;

      const pts = slerpPoints(a.lat, a.lng, b.lat, b.lng, 40);
      ctx.save();
      ctx.strokeStyle = edge.mode === "flight" ? pal.flight : pal.arc;
      ctx.lineWidth = edge.mode === "flight" ? 2.2 : 1.5;
      ctx.setLineDash(edge.mode === "flight" ? [6, 4] : [3, 3]);
      ctx.beginPath();
      let started = false;
      for (const pt of pts) {
        const alt = Math.sin(pt.t * Math.PI) * (edge.mode === "flight" ? 0.16 : 0.06);
        const p = this._projectGlobe(pt.lat, pt.lng, cx, cy, R, alt);
        if (p.visible) {
          if (!started) {
            ctx.moveTo(p.x, p.y);
            started = true;
          } else {
            ctx.lineTo(p.x, p.y);
          }
        } else {
          started = false;
        }
      }
      ctx.stroke();

      // 飞行星光闪烁点
      const prog = (this._clock * 0.18) % 1;
      const idx = Math.min(pts.length - 1, Math.floor(prog * pts.length));
      const star = pts[idx];
      const sp = this._projectGlobe(
        star.lat,
        star.lng,
        cx,
        cy,
        R,
        Math.sin(star.t * Math.PI) * 0.16
      );
      if (sp.visible) {
        ctx.setLineDash([]);
        ctx.fillStyle = pal.glow;
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, 3.6, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    // 真实距离与时差弧线（群聊模式严格隐藏；默认静息隐藏，仅悬停或在途通勤时呈现）
    const dArc = this.state?.scope === "group" ? null : snap?.distance_arc;
    if (
      dArc &&
      isDistanceArcVisible({ hoveredRouteKey: this.hoveredRouteKey, snap }) &&
      Number.isFinite(dArc.user_lat) &&
      Number.isFinite(dArc.user_lng) &&
      Number.isFinite(dArc.target_lat) &&
      Number.isFinite(dArc.target_lng)
    ) {
      const pts = slerpPoints(dArc.user_lat, dArc.user_lng, dArc.target_lat, dArc.target_lng, 44);
      ctx.save();
      ctx.strokeStyle = pal.distance;
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      let started = false;
      for (const pt of pts) {
        const alt = Math.sin(pt.t * Math.PI) * 0.14;
        const p = this._projectGlobe(pt.lat, pt.lng, cx, cy, R, alt);
        if (p.visible) {
          if (!started) {
            ctx.moveTo(p.x, p.y);
            started = true;
          } else {
            ctx.lineTo(p.x, p.y);
          }
        } else {
          started = false;
        }
      }
      ctx.stroke();

      // 弧线中点距离时差徽章
      const mid = pts[Math.floor(pts.length / 2)];
      const mp = this._projectGlobe(mid.lat, mid.lng, cx, cy, R, 0.15);
      const arcLabel = dArc.compact_label || dArc.label;
      if (mp.visible && arcLabel) {
        this._drawPillLabel(ctx, mp.x, mp.y - 10, `✦ ${arcLabel}`, pal.surface, pal.text, pal.distance);
      }
      // 用户手机实时定位图钉（地球模式，仅私聊主人可见）
      const uLoc = resolveUserFocusLatLng(this.state);
      if (uLoc) {
        const up = this._projectGlobe(uLoc.lat, uLoc.lng, cx, cy, R, 0.012);
        if (up.visible) {
          this._drawUserPin(ctx, up.x, up.y, pal, uLoc.statusPill || uLoc.label);
        }
      }
      ctx.restore();
    }
  }

  // ==================== 模式 B：2.5D 风格化城市微缩地图 ====================

  _projectCity(lat, lng) {
    const scale = (256 * Math.pow(2, this.zoom)) / 360;
    const cosLat = Math.max(0.25, Math.cos(this.centerLat * DEG));
    const x = this.width * 0.5 + (lng - this.centerLng) * scale * cosLat;
    const y = this.height * 0.5 - (lat - this.centerLat) * scale;
    return { x, y };
  }

  _unprojectCity(x, y) {
    const scale = (256 * Math.pow(2, this.zoom)) / 360;
    const cosLat = Math.max(0.25, Math.cos(this.centerLat * DEG));
    const lng = clamp(this.centerLng + (x - this.width * 0.5) / (scale * cosLat), -180, 180);
    const lat = clamp(this.centerLat - (y - this.height * 0.5) / scale, -85, 85);
    return { lat, lng };
  }

  _renderCity(ctx, pal, dt) {
    const w = this.width;
    const h = this.height;

    // 暖纸底图
    ctx.fillStyle = pal.land;
    ctx.fillRect(0, 0, w, h);

    // 柔和河道与绿地装饰条（随视角平移）
    const origin = this._projectCity(this.centerLat, this.centerLng);
    ctx.save();
    ctx.strokeStyle = pal.water;
    ctx.lineWidth = 44;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(-60, h * 0.24 + (origin.y - h * 0.5) * 0.3);
    ctx.bezierCurveTo(w * 0.3, h * 0.14, w * 0.65, h * 0.42, w + 60, h * 0.28);
    ctx.stroke();

    // 建筑街区网格
    const gridPx = clamp(28 * Math.pow(1.25, this.zoom - 12), 26, 92);
    const offsetX = ((-this.centerLng * 4000) % gridPx + gridPx) % gridPx;
    const offsetY = ((this.centerLat * 4000) % gridPx + gridPx) % gridPx;
    ctx.strokeStyle = pal.road;
    ctx.lineWidth = 2.2;
    for (let x = offsetX; x < w; x += gridPx) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = offsetY; y < h; y += gridPx) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    // 环城主干道质感
    ctx.strokeStyle = pal.roadMajor;
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.ellipse(w * 0.5, h * 0.52, w * 0.32, h * 0.28, -0.14, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    const places = this.state?.places || [];
    const placeMap = new Map(places.map((p) => [p.place_id, p]));

    // 按需导航路线（默认隐藏，仅悬停 / 选中 / 活跃通勤时呈现暖色包边与方向流线）
    if (this.state?.showTrails !== false) {
      const snap = this.state?.scene_snapshot;
      const selectedPlaceId = this.state?.selectedPlaceId || null;
      for (const edge of this.state?.edges || []) {
        const vis = isEdgeOnDemandVisible(edge, { hoveredRouteKey: this.hoveredRouteKey, selectedPlaceId, snap });
        if (!vis.visible) continue;
        const a = placeMap.get(edge.from_place_id);
        const b = placeMap.get(edge.to_place_id);
        if (!a || !b || !Number.isFinite(a.lat) || !Number.isFinite(b.lat)) continue;
        const pa = this._projectCity(a.lat, a.lng);
        const pb = this._projectCity(b.lat, b.lng);
        if (Math.hypot(pa.x - pb.x, pa.y - pb.y) > w * 4) continue;
        const mx = (pa.x + pb.x) * 0.5;
        const my = (pa.y + pb.y) * 0.5 - 24;
        ctx.save();
        ctx.lineCap = "round";
        ctx.strokeStyle = pal.surface;
        ctx.lineWidth = edge.mode === "walk" ? 5 : 6;
        ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.quadraticCurveTo(mx, my, pb.x, pb.y); ctx.stroke();
        ctx.strokeStyle = edge.mode === "flight" ? pal.flight : pal.arc;
        ctx.lineWidth = edge.mode === "walk" ? 2.6 : 3.6;
        ctx.setLineDash(vis.isActiveTransit ? [] : edge.mode === "walk" ? [5, 4] : [8, 5]);
        ctx.beginPath(); ctx.moveTo(pa.x, pa.y); ctx.quadraticCurveTo(mx, my, pb.x, pb.y); ctx.stroke();
        ctx.restore();
      }
    }

    // 2.5D 立体地标建筑底座 + 标签 + 迷雾
    const curPlaceId = this.state?.scene_snapshot?.place_id;
    const selectedId = this.state?.selectedPlaceId;

    for (const place of places) {
      if (!Number.isFinite(place.lat) || !Number.isFinite(place.lng)) continue;
      const p = this._projectCity(place.lat, place.lng);
      if (p.x < -80 || p.x > w + 80 || p.y < -80 || p.y > h + 80) continue;

      const isCur = place.place_id === curPlaceId;
      const isSelected = place.place_id === selectedId;
      const isFog = isPlaceUndiscovered(place, this.state?.world, this.state?.showFog !== false);
      const isHome = Boolean(place.indoor_space_id);

      // 公园绿地衬底
      if (place.kind === "park") {
        ctx.fillStyle = pal.park;
        ctx.beginPath();
        ctx.ellipse(p.x, p.y + 4, 34, 22, 0, 0, Math.PI * 2);
        ctx.fill();
      }

      // 2.5D 建筑挤出块
      const bw = isHome || place.kind === "concert_hall" ? 30 : 22;
      const bh = isHome || place.kind === "concert_hall" ? 20 : 15;
      const ext = isCur ? 15 : 10;

      ctx.save();
      if (isFog) ctx.globalAlpha = 0.6;
      // 投影
      ctx.fillStyle = "rgba(35, 28, 20, 0.14)";
      ctx.beginPath();
      ctx.ellipse(p.x + 5, p.y + 7, bw * 0.65, bh * 0.45, 0, 0, Math.PI * 2);
      ctx.fill();

      // 建筑立面
      ctx.fillStyle = pal.building;
      ctx.strokeStyle = isCur || isSelected ? pal.accentSolid : pal.landStroke;
      ctx.lineWidth = isCur || isSelected ? 2 : 1.2;
      ctx.fillRect(p.x - bw / 2, p.y - bh / 2 - ext, bw, bh + ext);
      ctx.strokeRect(p.x - bw / 2, p.y - bh / 2 - ext, bw, bh + ext);

      // 屋顶面
      ctx.fillStyle = isHome ? pal.glow : pal.buildingTop;
      ctx.fillRect(p.x - bw / 2, p.y - bh / 2 - ext, bw, bh * 0.62);
      ctx.strokeRect(p.x - bw / 2, p.y - bh / 2 - ext, bw, bh * 0.62);
      ctx.restore();

      // 认知迷雾云层
      if (isFog) {
        ctx.save();
        ctx.fillStyle = pal.fog;
        ctx.beginPath();
        ctx.arc(p.x - 10, p.y - 6, 18, 0, Math.PI * 2);
        ctx.arc(p.x + 12, p.y - 8, 16, 0, Math.PI * 2);
        ctx.arc(p.x, p.y + 4, 15, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 地标短标签（无 emoji 缺字方块，高对比胶囊底板）
      const shortName = place.name.replace(/\s*\([^)]*\)/g, "");
      const tag = isHome ? `居所 · ${shortName}` : isFog ? `未访 · ${shortName}` : shortName;
      this._drawPillLabel(
        ctx,
        p.x,
        p.y + 18,
        tag,
        isCur ? pal.accentSolid : pal.surface,
        isCur ? "#fff" : pal.text,
        isSelected ? pal.accent : pal.landStroke
      );

      this._hitTargets.push({ type: "place", place, x: p.x, y: p.y - 4, r: 26 });
    }

    // 拍立得照片钉标记（与立体地图共用同一按拍摄点聚合与归属过滤结果）
    if (this.state?.showPhotos !== false) {
      const stacks = clusterPhotoPinsByLocation(this.state?.photo_pins || [], this.state?.unified_photos || [], placeMap, {
        target: { role_id: String(this.state?.world?.role_id || ""), world_id: String(this.state?.world?.world_id || ""), scope: String(this.state?.scope || "private") },
      });
      for (const st of stacks) {
        const p = this._projectCity(st.lat, st.lng);
        const px = p.x + 24;
        const py = p.y - 26;
        ctx.save();
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = pal.accent;
        ctx.lineWidth = 1.4;
        ctx.fillRect(px - 10, py - 12, 20, 23);
        ctx.strokeRect(px - 10, py - 12, 20, 23);
        ctx.fillStyle = pal.accent;
        ctx.fillRect(px - 8, py - 10, 16, 14);
        ctx.restore();
        this._hitTargets.push({ type: "photo", photo: st.cover, stack: st, x: px, y: py, r: 16 });
      }
    }

    // 角色当前位置（严格绑定后端大圆/实路坐标，绝不做线性经纬度插值偏移）
    const snap = this.state?.scene_snapshot;
    if (snap) {
      const point = companionPoint(snap);
      if (point) {
        const rp = this._projectCity(point.lat, point.lng);
        this._drawRolePulse(ctx, rp.x, rp.y - 18, pal, snap.role_name || "伴");
        const jProg = formatJourneyProgress(snap.transit);
        if (jProg.active) {
          this._drawPillLabel(ctx, rp.x, rp.y - 46, jProg.pillText, pal.surface, pal.text, pal.accent);
        }
      }
    }

    // 用户手机实时定位图钉（城市模式，仅私聊主人可见）
    const uLoc = resolveUserFocusLatLng(this.state);
    if (uLoc) {
      const up = this._projectCity(uLoc.lat, uLoc.lng);
      if (up.x >= -60 && up.x <= w + 60 && up.y >= -60 && up.y <= h + 60) {
        this._drawUserPin(ctx, up.x, up.y, pal, uLoc.statusPill || uLoc.label);
      }
    }

    // 城市微缩图实时天气粒子（同步 SceneSnapshot.weather）
    this._renderWeatherParticles(ctx, dt);
  }

  _syncUserAvatarImage(src) {
    const clean = typeof src === "string" ? src.trim() : "";
    if (clean === this._userAvatarSrc) return;
    this._userAvatarSrc = clean;
    this._userAvatarImg = null;
    this._userAvatarReady = false;
    if (!clean || typeof Image === "undefined") return;
    const img = new Image();
    if (/^https?:\/\//i.test(clean)) img.crossOrigin = "anonymous";
    img.onload = () => {
      if (this._userAvatarSrc === clean && img.naturalWidth > 0) this._userAvatarReady = true;
    };
    img.onerror = () => {
      if (this._userAvatarSrc === clean) this._userAvatarReady = false;
    };
    img.src = clean;
    this._userAvatarImg = img;
  }

  _drawUserPin(ctx, x, y, pal, label) {
    const uMode = this.state?.config?.user_avatar_mode || this.state?.user_avatar?.mode || "auto_qq";
    const uSrc = uMode === "initials" ? "" : this.state?.resolvedUserAvatarSrc || "";
    this._syncUserAvatarImage(uSrc);
    const pulse = (Math.sin(this._clock * 2.2) + 1) * 0.5;
    ctx.save();
    ctx.strokeStyle = pal.distance;
    ctx.globalAlpha = 0.42 * (1 - pulse * 0.65);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, 13 + pulse * 10, 0, Math.PI * 2);
    ctx.stroke();

    ctx.globalAlpha = 1;
    ctx.fillStyle = pal.distance;
    ctx.beginPath();
    ctx.arc(x, y, 12, 0, Math.PI * 2);
    ctx.fill();

    let drewImg = false;
    if (this._userAvatarReady && this._userAvatarImg && this._userAvatarImg.naturalWidth > 0) {
      try {
        ctx.save();
        ctx.beginPath();
        ctx.arc(x, y, 11, 0, Math.PI * 2);
        ctx.clip();
        const iw = this._userAvatarImg.naturalWidth;
        const ih = this._userAvatarImg.naturalHeight;
        const side = Math.min(iw, ih);
        ctx.drawImage(this._userAvatarImg, (iw - side) / 2, (ih - side) / 2, side, side, x - 11, y - 11, 22, 22);
        ctx.restore();
        drewImg = true;
      } catch (_) {
        drewImg = false;
      }
    }

    if (!drewImg) {
      ctx.fillStyle = "#ffffff";
      ctx.font = 'bold 11px "PingFang SC", "Microsoft YaHei", sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("你", x, y + 0.5);
    }

    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.arc(x, y, 12, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
    if (label) {
      const shortLbl = String(label).length > 16 ? `${String(label).slice(0, 15)}…` : String(label);
      this._drawPillLabel(ctx, x, y + 23, `定位 · ${shortLbl}`, pal.surface, pal.text, pal.distance);
    }
  }

  _syncAvatarImage(src) {
    const clean = typeof src === "string" ? src.trim() : "";
    if (clean === this._avatarSrc) return;
    this._avatarSrc = clean;
    this._avatarImg = null;
    this._avatarReady = false;
    if (!clean || typeof Image === "undefined") return;
    const img = new Image();
    if (/^https?:\/\//i.test(clean)) img.crossOrigin = "anonymous";
    img.onload = () => {
      if (this._avatarSrc === clean && img.naturalWidth > 0) this._avatarReady = true;
    };
    img.onerror = () => {
      if (this._avatarSrc === clean) this._avatarReady = false;
    };
    img.src = clean;
    this._avatarImg = img;
  }

  _drawRolePulse(ctx, x, y, pal, roleName) {
    const avatarSrc = resolveSafeAvatarSrc(this.state, this.state?.scene_snapshot, apiClient);
    this._syncAvatarImage(avatarSrc);
    const pulse = (Math.sin(this._clock * 2.6) + 1) * 0.5;
    ctx.save();
    ctx.strokeStyle = pal.accent;
    ctx.globalAlpha = 0.45 * (1 - pulse * 0.7);
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.arc(x, y, 16 + pulse * 14, 0, Math.PI * 2);
    ctx.stroke();

    ctx.globalAlpha = 1;
    ctx.fillStyle = pal.accentSolid;
    ctx.beginPath();
    ctx.arc(x, y, 15, 0, Math.PI * 2);
    ctx.fill();

    let drewImage = false;
    if (this._avatarReady && this._avatarImg && this._avatarImg.naturalWidth > 0) {
      try {
        ctx.save();
        ctx.beginPath();
        ctx.arc(x, y, 14, 0, Math.PI * 2);
        ctx.clip();
        const iw = this._avatarImg.naturalWidth;
        const ih = this._avatarImg.naturalHeight;
        const side = Math.min(iw, ih);
        ctx.drawImage(this._avatarImg, (iw - side) / 2, (ih - side) / 2, side, side, x - 14, y - 14, 28, 28);
        ctx.restore();
        drewImage = true;
      } catch (_) {
        drewImage = false;
      }
    }

    if (!drewImage) {
      ctx.fillStyle = "#ffffff";
      ctx.font = 'bold 13px "Noto Serif SC", serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(roleMonogram(roleName), x, y + 0.5);
    }

    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.arc(x, y, 15, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  _drawPillLabel(ctx, x, y, text, bg, fg, stroke) {
    ctx.save();
    ctx.font = '500 11px "PingFang SC", "Microsoft YaHei", sans-serif';
    const tw = ctx.measureText(text).width;
    const padX = 8;
    const bh = 20;
    const bw = tw + padX * 2;
    const rx = x - bw * 0.5;
    const ry = y - bh * 0.5;

    ctx.fillStyle = bg;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(rx, ry, bw, bh, 8);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = fg;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, x, y + 0.5);
    ctx.restore();
  }

  _renderWeatherParticles(ctx, dt) {
    if (this.state?.config?.lite_performance_mode) return;
    const code = String(this.state?.scene_snapshot?.weather?.code || "");
    const isSnow = code.includes("snow");
    const isRain = code.includes("rain") || code.includes("drizzle");
    if (!isSnow && !isRain) return;

    ctx.save();
    for (const p of this._particles) {
      p.y += p.speed * dt * (isRain ? 2.6 : 0.7);
      p.x += p.drift * dt * (isRain ? 1.8 : 0.6);
      if (p.y > 1) {
        p.y = -0.02;
        p.x = Math.random();
      }
      if (p.x < 0) p.x += 1;
      if (p.x > 1) p.x -= 1;

      const px = p.x * this.width;
      const py = p.y * this.height;
      if (isSnow) {
        ctx.fillStyle = "rgba(255,255,255,0.78)";
        ctx.beginPath();
        ctx.arc(px, py, p.size, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.strokeStyle = "rgba(130, 172, 214, 0.55)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(px - 3, py + 11);
        ctx.stroke();
      }
    }
    ctx.restore();
  }

  _renderZoomModeHint(ctx, pal) {
    const label = this.zoom < 4.8 ? "3D 地球模式 · 点切城市" : "城市微缩模式 · 点看地球";
    const x = 112;
    const y = 74;
    this._drawPillLabel(ctx, x, y, label, pal.surface, pal.text, pal.accent);
    this._hitTargets.push({ type: "globe_toggle", x, y, r: 62 });
  }
}
