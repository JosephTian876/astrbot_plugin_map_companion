/**
 * 陪伴地图 · 单一真相源响应式状态仓 (Pub/Sub Store)
 * ----------------------------------------------------------------------------
 * 核心不变量：
 * 1. 所有天气、太阳时段、室内外状态、情绪、地点记录严格取自 `scene_snapshot`。
 * 2. `getPlaceLogsStrict(placeId)` 强制校验 `log.place_id === placeId`，零跨地点污染。
 * 3. `applyBootstrap` 与局部更新均通知订阅器并同步 DOM 主题与轻量化属性。
 */

import { readThemeFromSearch, registerSafeStorageAdapter, resolveCanonicalTheme } from "./ecosystem-bridge.js";
import { normalizeClientMapLayerMode, resolveInitialMapLayerMode, resolveUserFocusLatLng } from "./map-layer-prefs.js";
export { resolveUserFocusLatLng };

function normalizeTheme(themeId) {
  return resolveCanonicalTheme(themeId, "dawn");
}

export function normalizeTimelinePayload(raw, fallback = []) {
  if (Array.isArray(raw)) return raw;
  if (!raw || typeof raw !== "object") return Array.isArray(fallback) ? fallback : [];
  const out = [], seen = new Set();
  for (const [k, def] of [["yesterday", -1], ["today", 0], ["tomorrow", 1], ["items", 0]]) {
    for (const e of Array.isArray(raw[k]) ? raw[k] : []) {
      if (!e || typeof e !== "object") continue;
      const off = Number.isFinite(Number(e.day_offset)) ? Number(e.day_offset) : def;
      const key = e.log_id ? `id:${e.log_id}` : `${off}|${e.time_label || ""}|${e.place_id || ""}|${e.summary || ""}`;
      if (!seen.has(key)) { seen.add(key); out.push(e.day_offset === undefined ? { ...e, day_offset: off } : e); }
    }
  }
  return out;
}

function detectInitialScope() {
  if (typeof window === "undefined") return "private";
  try {
    const raw = new URLSearchParams(window.location.search || "").get("scope");
    return String(raw || "").trim().toLowerCase() === "group" ? "group" : "private";
  } catch (_) {
    return "private";
  }
}

function sanitizeSnapshotForGroup(snap) {
  if (!snap || typeof snap !== "object") return snap;
  return {
    ...snap,
    user_live_context: null,
    distance_arc: null,
    co_present: false,
    presence_mode: "observing",
    status: snap.status === "co_present" ? "staying" : snap.status,
    recent_messages: [],
    last_dream: null,
    spatial_activity: null,
    reality_care: null,
  };
}

const AVATAR_CACHE_KEY = "mc_char_avatar_v1";
const AVATAR_CACHE_MAX_LEN = 280000;
const BRAND_ICON_CACHE_KEY = "mc_brand_icon_v1";
const BRAND_ICON_CACHE_MAX_LEN = 280000;

// AstrBot renders plugin WebUIs inside `<iframe sandbox="allow-scripts">` (NO `allow-same-origin`),
// where even reading the `window.localStorage` property getter throws `DOMException (SecurityError)`.
// Route 100% of storage accesses through this safe helper with in-memory Map fallback.
const _memStorageFallback = new Map();

export function safeStorageGet(key) {
  if (typeof window !== "undefined") {
    try {
      const store = window.localStorage;
      if (store) {
        const v = store.getItem(key);
        if (v !== null && v !== undefined) return v;
      }
    } catch (_) {
      /* sandboxed iframe without allow-same-origin */
    }
  }
  return _memStorageFallback.has(key) ? _memStorageFallback.get(key) : null;
}

export function safeStorageSet(key, value) {
  const str = String(value ?? "");
  _memStorageFallback.set(key, str);
  if (typeof window !== "undefined") {
    try {
      const store = window.localStorage;
      if (store) store.setItem(key, str);
    } catch (_) {
      /* sandboxed iframe or quota exceeded — in-memory fallback remains active */
    }
  }
}

export function safeStorageRemove(key) {
  _memStorageFallback.delete(key);
  if (typeof window !== "undefined") {
    try {
      const store = window.localStorage;
      if (store) store.removeItem(key);
    } catch (_) {
      /* sandboxed iframe without allow-same-origin */
    }
  }
}

registerSafeStorageAdapter({ getItem: safeStorageGet, removeItem: safeStorageRemove });

function readCachedBrandIcon() {
  if (typeof window === "undefined") return null;
  if (window.__MC_BRAND_ICON_CACHE__ && typeof window.__MC_BRAND_ICON_CACHE__ === "object") {
    return window.__MC_BRAND_ICON_CACHE__;
  }
  try {
    const raw = safeStorageGet(BRAND_ICON_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && (parsed.state === "custom" || parsed.state === "default")) return parsed;
  } catch (_) {
    /* ignore malformed cache */
  }
  return null;
}

export function persistBrandIconCache(entry) {
  if (typeof window === "undefined") return;
  try {
    if (!entry) return;
    if (entry.state === "custom" && typeof entry.src === "string" && entry.src && entry.src.length <= BRAND_ICON_CACHE_MAX_LEN) {
      const payload = { state: "custom", src: entry.src, etag: String(entry.etag || ""), updatedAt: Date.now() };
      window.__MC_BRAND_ICON_CACHE__ = payload;
      safeStorageSet(BRAND_ICON_CACHE_KEY, JSON.stringify(payload));
    } else if (entry.state === "default") {
      const payload = { state: "default", src: "", etag: "", updatedAt: Date.now() };
      window.__MC_BRAND_ICON_CACHE__ = payload;
      safeStorageSet(BRAND_ICON_CACHE_KEY, JSON.stringify(payload));
    }
  } catch (_) {
    /* ignore */
  }
}

export function clearBrandIconCache() {
  if (typeof window === "undefined") return;
  try {
    delete window.__MC_BRAND_ICON_CACHE__;
    safeStorageRemove(BRAND_ICON_CACHE_KEY);
  } catch (_) {
    /* ignore */
  }
}

function readCachedAvatar() {
  if (typeof window === "undefined") return null;
  if (window.__MC_AVATAR_CACHE__ && typeof window.__MC_AVATAR_CACHE__ === "object") {
    return window.__MC_AVATAR_CACHE__;
  }
  try {
    const raw = safeStorageGet(AVATAR_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && (parsed.state === "custom" || parsed.state === "default")) return parsed;
  } catch (_) {
    /* ignore malformed cache */
  }
  return null;
}

export function persistAvatarCache(entry) {
  if (typeof window === "undefined") return;
  try {
    if (!entry || entry.state === "loading") return;
    if (entry.state === "custom" && typeof entry.src === "string" && entry.src && entry.src.length <= AVATAR_CACHE_MAX_LEN) {
      const payload = { state: "custom", src: entry.src, etag: String(entry.etag || ""), updatedAt: Date.now() };
      window.__MC_AVATAR_CACHE__ = payload;
      safeStorageSet(AVATAR_CACHE_KEY, JSON.stringify(payload));
    } else if (entry.state === "default") {
      const payload = { state: "default", src: "", etag: "", updatedAt: Date.now() };
      window.__MC_AVATAR_CACHE__ = payload;
      safeStorageSet(AVATAR_CACHE_KEY, JSON.stringify(payload));
    }
  } catch (_) {
    /* ignore */
  }
}

export function clearAvatarCache() {
  if (typeof window === "undefined") return;
  try {
    delete window.__MC_AVATAR_CACHE__;
    safeStorageRemove(AVATAR_CACHE_KEY);
  } catch (_) {
    /* ignore */
  }
}

class StateStore {
  constructor() {
    this._listeners = new Set();
    const initialScope = detectInitialScope();
    const cachedAvatar = readCachedAvatar();
    const cachedBrand = readCachedBrandIcon();
    const initialAvatarState =
      cachedAvatar?.state === "custom" && cachedAvatar.src
        ? "custom"
        : cachedAvatar?.state === "default"
        ? "default"
        : "loading";
    const initialBrandState =
      cachedBrand?.state === "custom" && cachedBrand.src ? "custom" : "default";
    this._state = {
      scope: initialScope,
      // 后端全量状态
      world: null,
      worlds: [],
      presets: [],
      places: [],
      edges: [],
      indoor_spaces: [],
      presence: null,
      scene_snapshot: null,
      timeline: [],
      photo_pins: [],
      place_memories: [],
      engine_status: {
        resolved_tier: "tier0_offline",
        active_tier: "tier0_offline",
        preferred_tier: "auto",
        label: "初始化中…",
        fallback_reason: "",
      },
      quota: {
        used_count: 0,
        hard_cap: 800,
        remaining: 800,
        active_session: false,
        expires_at: null,
      },
      config: {
        ui_theme: "dawn",
        map_engine_tier: "auto",
        commute_realism_level: 1,
        lite_performance_mode: false,
        user_home_city: "",
        user_home_lat: null,
        user_home_lng: null,
        user_home_timezone: "Asia/Shanghai",
        role_timezone_mode: "follow_user",
        proxy_url: "",
        proxy_bypass_domains: ["localhost", "127.0.0.1", "::1", ".amap.com", "restapi.amap.com"],
        character_avatar_mode: "auto_sync",
        character_avatar_url: "",
        user_avatar_mode: "auto_qq",
        custom_image_api_url: "",
        custom_image_model: "",
        scene_auto_generate: false,
        scene_auto_generate_cooldown_minutes: 30,
        scene_auto_generate_daily_limit: 8,
        auto_generate_scene_art: false,
        default_map_style: "3d_buildings",
        map_layer_mode: "vector3d",
        route_line_mode: "arc_3d",
        world_familiarity: "mostly_known",
        google_3d_monthly_cap: 800,
      },
      ui_prefs: {
        dismissed_hints: [],
        onboarding_completed: false,
        onboarding_version: 0,
        route_line_mode: "arc_3d",
      },
      memory_capsules: [],
      wishlist: [],
      unified_photos: [],
      photoWallOpen: false,
      hoveredRouteKey: null,
      avatar: {
        mode: "auto_sync",
        source: "monogram",
        source_detail: "",
        has_image: Boolean(cachedAvatar?.state === "custom" && cachedAvatar.src),
        etag: String(cachedAvatar?.etag || ""),
        mime_type: "",
        image_url: "",
        data_url: "",
        custom_url: "",
        custom_upload_exists: false,
        synced_available: false,
      },
      avatarState: initialAvatarState,
      resolvedAvatarSrc: cachedAvatar?.state === "custom" ? String(cachedAvatar.src || "") : "",
      user_avatar: {
        mode: "auto_qq",
        source: "initials",
        has_image: false,
        etag: "",
        image_url: "",
        data_url: "",
      },
      resolvedUserAvatarSrc: "",
      album_entries: [],
      albumLoaded: false,
      sseConnected: false,
      brand_icon: {
        custom: Boolean(cachedBrand?.state === "custom" && cachedBrand.src),
        etag: String(cachedBrand?.etag || ""),
        mime_type: "image/png",
        image_url: "./assets/plugin-icon.png",
        data_url: cachedBrand?.state === "custom" ? String(cachedBrand.src || "") : "",
      },
      brandIconState: initialBrandState,
      resolvedBrandIconSrc:
        cachedBrand?.state === "custom" && cachedBrand.src
          ? String(cachedBrand.src)
          : "./assets/plugin-icon.png",
      scene_art: null,
      capabilities: {
        scene_art_available: false,
        scene_art_backend_label: "",
        scene_art_edit_supported: false,
        scene_art_edit_has_base_art: false,
        scene_art_edit_ready: false,
        scene_art_edit_reason: "",
        scene_art_edit_providers: [],
        scene_art_llm_refine_available: false,
        custom_note_max_length: 500,
        supported_aspect_ratios: ["16:9", "3:2", "4:3", "1:1", "3:4"],
      },
      art_jobs: [],
      activeArtJobs: [],
      resolvedSceneArtSrc: "",
      sceneArtGenerating: false,
      user_home: {
        city: "你的城市",
        display_label: "你的城市",
        city_configured: false,
        lat: null,
        lng: null,
        timezone: "Asia/Shanghai",
      },
      user_live_context: null,
      companion_connected: false,
      connected_role_profile: null,
      private_chat_binding: null,
      tunnel: null,

      // 混合底图与锚点校准状态
      resolvedIndoorBackdropSrc: "",
      resolvedVectorBackdropSrc: "",
      backdropGenerating: false,
      indoorCalibrateMode: false,
      vectorCalibrateMode: false,
      virtualWorldEditorOpen: false,
      backdropHistory: { indoor: [], vector: [] },

      // UI 交互状态
      activeView: "map", // "map" | "scene" | "indoor"
      mapSubView: "world", // "world" | "custom"
      mapLayerMode: "vector3d", // "vector3d" | "satellite"
      is3dTilt: true,
      selectedPlaceId: null,
      selectedRoomId: null,
      inspectedRoomId: null,
      timelineDayOffset: 0, // -1 昨 | 0 今 | 1 明
      sceneDrawerTab: "logs", // "logs" | "photos" | "memories"
      sceneDrawerOpen: false, // 叠层滑出，默认不挤压场景插画画幅
      workshopOpen: false, // 严格默认收起!
      workshopEditMode: false,
      connectingFromPlaceId: null,
      showFog: false,
      showPhotos: true,
      showTrails: true,
      activeIndoorSpaceId: null,
      activeIndoorFloorId: null,
      indoorStudioOpen: false,
      chatMessages: [],
      placeLogsOverride: null,
      isLoading: true,
    };
  }

  get state() {
    return this._state;
  }

  subscribe(listener) {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  set(partial, reason = "update") {
    const prev = this._state;
    const patch = partial && typeof partial === "object" ? partial : {};
    this._state = { ...prev, ...patch };
    this._syncDomAttributes();
    this._notify(reason, prev, new Set(Object.keys(patch)));
  }

  _syncDomAttributes() {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    const isAndroidEmbed = root.dataset.embed === "android" || (typeof window !== "undefined" && Boolean(window.__MC_ANDROID_LOCKED_THEME__));
    const lockedAndroidTheme = isAndroidEmbed
      ? (typeof window !== "undefined" && (window.__MC_ANDROID_LOCKED_THEME__ || readThemeFromSearch(window.location?.search || ""))) || null
      : null;
    const theme = normalizeTheme(lockedAndroidTheme || this._state.config?.ui_theme || this._state.world?.theme_id || "muji_paper");
    if (root.dataset.theme !== theme) root.dataset.theme = theme;
    root.dataset.lite = this._state.config?.lite_performance_mode ? "true" : "false";
    const avState = this._state.avatarState || "loading";
    if (root.dataset.avatarState !== avState) root.dataset.avatarState = avState;
    const brandState = this._state.brandIconState || "default";
    if (root.dataset.brandIconState !== brandState) root.dataset.brandIconState = brandState;
    const activeView = this._state.activeView || "map";
    if (root.dataset.activeView !== activeView) root.dataset.activeView = activeView;
  }

  _notify(reason, prev, changedKeys = null) {
    const keys = changedKeys instanceof Set ? changedKeys : new Set();
    for (const fn of this._listeners) {
      try {
        fn(this._state, reason, prev, keys);
      } catch (err) {
        console.error("[MapCompanion Store listener error]", err);
      }
    }
  }

  /** Batch all post-bootstrap hydrations into ONE atomic store commit (<=2 total boot renders). */
  applyBootHydration(bundle = {}, reason = "boot_hydration") {
    if (!bundle || typeof bundle !== "object") return;
    const isDashboardHost = Boolean(bundle.isDashboardHost);
    const patch = {};
    if (bundle.avatar !== undefined) Object.assign(patch, this._resolveAvatarPatch(bundle.avatar, { isDashboardHost }));
    if (bundle.brand_icon !== undefined) Object.assign(patch, this._resolveBrandIconPatch(bundle.brand_icon, { isDashboardHost }));
    if (bundle.scene_art !== undefined) Object.assign(patch, this._resolveSceneArtPatch(bundle.scene_art, { isDashboardHost }));
    if (bundle.user_avatar !== undefined) Object.assign(patch, this._resolveUserAvatarPatch(bundle.user_avatar, { isDashboardHost }));
    if (typeof bundle.resolvedIndoorBackdropSrc === "string") patch.resolvedIndoorBackdropSrc = bundle.resolvedIndoorBackdropSrc;
    if (typeof bundle.resolvedVectorBackdropSrc === "string") patch.resolvedVectorBackdropSrc = bundle.resolvedVectorBackdropSrc;
    if (Array.isArray(bundle.photo_pins)) patch.photo_pins = bundle.photo_pins;
    if (bundle.avatarState && !patch.avatarState) patch.avatarState = bundle.avatarState;
    if (Object.keys(patch).length) this.set(patch, reason);
  }

  reapplyTheme() {
    this._syncDomAttributes();
  }

  _resolveAvatarPatch(avatarInfo, { isDashboardHost = false } = {}) {
    if (!avatarInfo || typeof avatarInfo !== "object") return {};
    const prev = this._state.avatar || {};
    const sameEtag = Boolean(avatarInfo.etag && avatarInfo.etag === prev.etag);
    const merged = {
      ...prev, ...avatarInfo,
      data_url: typeof avatarInfo.data_url === "string" ? avatarInfo.data_url : sameEtag ? prev.data_url || "" : "",
    };
    let resolvedSrc = "";
    if (merged.has_image) {
      if (merged.data_url) resolvedSrc = merged.data_url;
      else if (merged.source === "custom_url" && merged.image_url) resolvedSrc = merged.image_url;
      else if (!isDashboardHost && merged.image_url) resolvedSrc = merged.image_url;
      else if (sameEtag && this._state.resolvedAvatarSrc) resolvedSrc = this._state.resolvedAvatarSrc;
    }
    const nextAvatarState = merged.has_image ? (resolvedSrc ? "custom" : "loading") : "default";
    if (nextAvatarState === "custom" && resolvedSrc) persistAvatarCache({ state: "custom", src: resolvedSrc, etag: merged.etag });
    else if (nextAvatarState === "default") persistAvatarCache({ state: "default", src: "", etag: "" });
    const nextSnap = this._state.scene_snapshot
      ? {
          ...this._state.scene_snapshot,
          character_layer: {
            ...(this._state.scene_snapshot.character_layer || {}),
            avatar_url: resolvedSrc, avatar_source: merged.source || "monogram",
            avatar_mode: merged.mode || "auto_sync", avatar_etag: merged.etag || "", avatar_has_image: Boolean(merged.has_image),
          },
        }
      : this._state.scene_snapshot;
    return { avatar: merged, avatarState: nextAvatarState, resolvedAvatarSrc: resolvedSrc, scene_snapshot: nextSnap };
  }

  applyAvatar(avatarInfo, opts = {}) {
    const patch = this._resolveAvatarPatch(avatarInfo, opts);
    if (Object.keys(patch).length) this.set(patch, "avatar");
  }

  _resolveBrandIconPatch(iconInfo, { isDashboardHost = false } = {}) {
    if (!iconInfo || typeof iconInfo !== "object") return {};
    const prev = this._state.brand_icon || {};
    const sameEtag = Boolean(iconInfo.etag && iconInfo.etag === prev.etag);
    const merged = {
      ...prev, ...iconInfo,
      data_url: typeof iconInfo.data_url === "string" ? iconInfo.data_url : sameEtag ? prev.data_url || "" : "",
    };
    let resolvedSrc = "./assets/plugin-icon.png";
    let nextState = "default";
    if (merged.custom) {
      if (merged.data_url) { resolvedSrc = merged.data_url; nextState = "custom"; }
      else if (!isDashboardHost && merged.image_url) { resolvedSrc = merged.image_url; nextState = "custom"; }
      else if (sameEtag && this._state.resolvedBrandIconSrc && this._state.brandIconState === "custom") {
        resolvedSrc = this._state.resolvedBrandIconSrc; nextState = "custom";
      }
    }
    if (nextState === "custom" && resolvedSrc) persistBrandIconCache({ state: "custom", src: resolvedSrc, etag: merged.etag });
    else if (!merged.custom) persistBrandIconCache({ state: "default", src: "", etag: "" });
    return { brand_icon: merged, brandIconState: nextState, resolvedBrandIconSrc: resolvedSrc };
  }

  applyBrandIcon(iconInfo, opts = {}) {
    const patch = this._resolveBrandIconPatch(iconInfo, opts);
    if (Object.keys(patch).length) this.set(patch, "brand_icon");
  }

  _resolveSceneArtPatch(artInfo, { isDashboardHost = false } = {}) {
    const prev = this._state.scene_art || {};
    if (!artInfo || typeof artInfo !== "object") return { scene_art: null, resolvedSceneArtSrc: "" };
    const sameEtag = Boolean(artInfo.etag && artInfo.etag === prev.etag);
    const merged = {
      ...prev, ...artInfo,
      data_url: typeof artInfo.data_url === "string" ? artInfo.data_url : sameEtag ? prev.data_url || "" : "",
    };
    let resolvedSrc = "";
    if (merged.has_art) {
      if (merged.data_url) resolvedSrc = merged.data_url;
      else if (!isDashboardHost && merged.image_url) resolvedSrc = merged.image_url;
      else if (sameEtag && this._state.resolvedSceneArtSrc) resolvedSrc = this._state.resolvedSceneArtSrc;
    }
    return { scene_art: merged, resolvedSceneArtSrc: resolvedSrc };
  }

  applySceneArt(artInfo, opts = {}) {
    this.set(this._resolveSceneArtPatch(artInfo, opts), "scene_art");
  }

  _resolveUserAvatarPatch(info, { isDashboardHost = false } = {}) {
    if (!info || typeof info !== "object") return {};
    if (this._state.scope === "group") return { resolvedUserAvatarSrc: "" };
    const prev = this._state.user_avatar || {};
    const mode = ["auto_qq", "custom", "initials"].includes(info.mode) ? info.mode : prev.mode || this._state.config?.user_avatar_mode || "auto_qq";
    const sameEtag = Boolean(info.etag && info.etag === prev.etag);
    const merged = {
      ...prev, ...info, mode,
      data_url: typeof info.data_url === "string" ? info.data_url : sameEtag ? prev.data_url || "" : "",
    };
    let resolvedSrc = "";
    if (mode !== "initials") {
      if (merged.data_url) resolvedSrc = merged.data_url;
      else if (!isDashboardHost && merged.image_url) resolvedSrc = merged.image_url;
      else if (!isDashboardHost && merged.has_image !== false) {
        resolvedSrc = merged.etag ? `./api/avatar/user?v=${encodeURIComponent(merged.etag)}` : "./api/avatar/user";
      } else if (sameEtag && this._state.resolvedUserAvatarSrc) resolvedSrc = this._state.resolvedUserAvatarSrc;
    }
    return { user_avatar: merged, resolvedUserAvatarSrc: resolvedSrc, config: { ...this._state.config, user_avatar_mode: mode } };
  }

  applyUserAvatar(info, opts = {}) {
    const patch = this._resolveUserAvatarPatch(info, opts);
    if (Object.keys(patch).length) this.set(patch, "user_avatar");
  }

  setAlbumEntries(entries = [], reason = "album") {
    const clean = Array.isArray(entries) ? entries.filter((e) => e && typeof e === "object") : [];
    this.set({ album_entries: clean, albumLoaded: true }, reason);
  }

  applyUiPrefs(rawPrefs = {}, reason = "ui_prefs") {
    if (!rawPrefs || typeof rawPrefs !== "object") return;
    const prev = this._state.ui_prefs || {
      dismissed_hints: [],
      onboarding_completed: false,
      onboarding_version: 0,
      route_line_mode: "arc_3d",
    };
    const resetHints = Boolean(rawPrefs.reset_hints);
    const prevHints = resetHints ? [] : Array.isArray(prev.dismissed_hints) ? prev.dismissed_hints : [];
    const incomingHints = Array.isArray(rawPrefs.dismissed_hints) ? rawPrefs.dismissed_hints : [];
    const mergedHints = [...new Set([...prevHints, ...incomingHints].map((h) => String(h || "").trim()).filter(Boolean))];
    const rawRouteMode = String(rawPrefs.route_line_mode || prev.route_line_mode || this._state.config?.route_line_mode || "arc_3d").trim();
    const routeMode = ["arc_3d", "ground_xray", "hover_only"].includes(rawRouteMode) ? rawRouteMode : "arc_3d";
    const prefLayer = normalizeClientMapLayerMode(rawPrefs.map_layer_mode ?? prev.map_layer_mode, null);
    const nextPrefs = {
      dismissed_hints: mergedHints,
      onboarding_completed:
        typeof rawPrefs.onboarding_completed === "boolean"
          ? rawPrefs.onboarding_completed
          : Boolean(prev.onboarding_completed),
      onboarding_version: Number.isFinite(Number(rawPrefs.onboarding_version))
        ? Math.max(Number(prev.onboarding_version || 0), Number(rawPrefs.onboarding_version))
        : Number(prev.onboarding_version || 0),
      route_line_mode: routeMode,
      ...(prefLayer ? { map_layer_mode: prefLayer } : {}),
    };
    if (nextPrefs.dismissed_hints.includes("drag_tilt_hint")) {
      safeStorageSet("mc_ge_orbit_hint_dismissed_v1", "1");
    } else if (resetHints) {
      safeStorageRemove("mc_ge_orbit_hint_dismissed_v1");
    }
    this.set(
      {
        ui_prefs: nextPrefs,
        config: { ...this._state.config, route_line_mode: routeMode, ...(prefLayer ? { map_layer_mode: prefLayer } : {}) },
        ...(prefLayer ? { mapLayerMode: prefLayer } : {}),
      },
      reason
    );
  }

  isHintDismissed(hintId = "drag_tilt_hint") {
    const id = String(hintId || "").trim();
    if (!id) return false;
    const list = this._state.ui_prefs?.dismissed_hints;
    if (Array.isArray(list) && list.includes(id)) return true;
    if (id === "drag_tilt_hint" && safeStorageGet("mc_ge_orbit_hint_dismissed_v1") === "1") return true;
    return false;
  }

  setScope(scope) {
    const norm = String(scope || "").trim().toLowerCase() === "group" ? "group" : "private";
    if (norm === "group") {
      this.set(
        {
          scope: "group",
          user_live_context: null,
          user_home: null,
          resolvedUserAvatarSrc: "",
          last_dream: null,
          spatial_activity: null,
          reality_care: null,
          scene_snapshot: sanitizeSnapshotForGroup(this._state.scene_snapshot),
        },
        "scope_change"
      );
    } else {
      this.set({ scope: "private" }, "scope_change");
    }
  }

  applyBootstrap(data) {
    if (!data || typeof data !== "object") return;
    const isGroup = this._state.scope === "group";
    const world = data.world || this._state.world;
    const places = Array.isArray(data.places) ? data.places : this._state.places;
    const edges = Array.isArray(data.edges) ? data.edges : this._state.edges;
    const indoor_spaces = Array.isArray(data.indoor_spaces)
      ? data.indoor_spaces
      : this._state.indoor_spaces;
    const rawPresence = data.presence || this._state.presence;
    const presence =
      isGroup && rawPresence
        ? { ...rawPresence, co_present: false, presence_mode: "observing" }
        : rawPresence;
    const rawSnapshot = data.scene_snapshot || this._state.scene_snapshot;
    const scene_snapshot = isGroup ? sanitizeSnapshotForGroup(rawSnapshot) : rawSnapshot;
    const config = {
      ...this._state.config,
      ...(data.config || {}),
    };
    const isInitialBootstrap = Boolean(this._state.isLoading);
    const urlThemeOverride =
      typeof window !== "undefined" ? readThemeFromSearch(window.location?.search || "") : null;
    if (urlThemeOverride && isInitialBootstrap) {
      config.ui_theme = urlThemeOverride;
    } else if (!config.ui_theme && world?.theme_id) {
      config.ui_theme = normalizeTheme(world.theme_id);
    }

    const currentPlaceId =
      scene_snapshot?.place_id ||
      presence?.current_place_id ||
      places[0]?.place_id ||
      null;

    // 优先级：URL ?layer= > 服务端 ui_prefs.map_layer_mode > 本地缓存 > config.default_map_style > config.map_layer_mode
    const defaultStyle = String(config.default_map_style || "3d_buildings").trim().toLowerCase();
    const resolvedLayer = resolveInitialMapLayerMode({
      search: typeof window !== "undefined" ? window.location?.search || "" : "",
      uiPrefs: data.ui_prefs,
      savedLayer: safeStorageGet("mc_ge_layer_mode_v1"),
      defaultMapStyle: defaultStyle,
      configLayerMode: config.map_layer_mode,
    });
    let nextSubView = this._state.mapSubView;
    let nextLayerMode = this._state.mapLayerMode || "vector3d";
    if (world?.mode === "custom") {
      nextSubView = nextSubView === "indoor" ? "indoor" : "custom";
    } else if (isInitialBootstrap) {
      const explicitOnline = resolvedLayer.source === "url" || resolvedLayer.source === "server_ui_prefs";
      nextSubView = defaultStyle === "vector" && !explicitOnline ? "custom" : "world";
      nextLayerMode = resolvedLayer.mode;
    } else {
      if (world?.mode === "real" && nextSubView === "custom" && defaultStyle !== "vector") nextSubView = "world";
      const serverLayer = normalizeClientMapLayerMode(data.ui_prefs?.map_layer_mode, null);
      if (serverLayer) nextLayerMode = serverLayer; if (nextLayerMode) config.map_layer_mode = nextLayerMode;
    }

    const activeIndoorSpaceId =
      scene_snapshot?.indoor_space_id ||
      places.find((p) => p.place_id === currentPlaceId)?.indoor_space_id ||
      indoor_spaces[0]?.space_id ||
      null;

    const recentMessages = Array.isArray(scene_snapshot?.recent_messages)
      ? scene_snapshot.recent_messages
      : this._state.chatMessages;

    this.set(
      {
        world,
        worlds: Array.isArray(data.worlds) ? data.worlds : this._state.worlds,
        presets: Array.isArray(data.presets) ? data.presets : this._state.presets,
        places,
        wishlist: isGroup ? [] : (Array.isArray(data.wishlist) ? data.wishlist : this._state.wishlist),
        edges,
        indoor_spaces,
        presence,
        scene_snapshot,
        timeline: normalizeTimelinePayload(data.timeline, this._state.timeline),
        ...(Number.isFinite(Number(data.standalone_port)) ? { standalone_port: Number(data.standalone_port) } : {}),
        ...(typeof data.standalone_enabled === "boolean" ? { standalone_enabled: data.standalone_enabled } : {}),
        photo_pins: Array.isArray(data.photo_pins) ? data.photo_pins : this._state.photo_pins,
        place_memories: Array.isArray(data.place_memories)
          ? data.place_memories
          : this._state.place_memories,
        engine_status: {
          ...this._state.engine_status,
          ...(data.engine_status || {}),
        },
        quota: {
          ...this._state.quota,
          ...(data.quota || {}),
        },
        config,
        user_home: isGroup
          ? null
          : data.user_home || {
              city: config.user_home_city || "你的城市",
              display_label: config.user_home_city || "你的城市",
              city_configured: Boolean(config.user_home_city),
              lat: config.user_home_lat !== null && config.user_home_lat !== undefined && config.user_home_lat !== "" && Number.isFinite(Number(config.user_home_lat)) ? Number(config.user_home_lat) : null,
              lng: config.user_home_lng !== null && config.user_home_lng !== undefined && config.user_home_lng !== "" && Number.isFinite(Number(config.user_home_lng)) ? Number(config.user_home_lng) : null,
              timezone: config.user_home_timezone || "Asia/Shanghai",
            },
        user_live_context: isGroup
          ? null
          : data.user_live_context ?? scene_snapshot?.user_live_context ?? null,
        companion_connected: Boolean(data.companion_connected),
        daily_outfit: data.daily_outfit ?? scene_snapshot?.daily_outfit ?? this._state.daily_outfit ?? null,
        body_clock: data.body_clock ?? scene_snapshot?.body_clock ?? this._state.body_clock ?? null,
        cottage_room_sync: data.cottage_room_sync ?? scene_snapshot?.cottage_room_sync ?? this._state.cottage_room_sync ?? null,
        last_dream: isGroup ? null : (data.last_dream ?? scene_snapshot?.last_dream ?? this._state.last_dream ?? null),
        spatial_activity: isGroup ? null : (data.spatial_activity ?? scene_snapshot?.spatial_activity ?? this._state.spatial_activity ?? null),
        reality_care: isGroup ? null : (data.reality_care ?? scene_snapshot?.reality_care ?? this._state.reality_care ?? null),
        connected_role_profile: data.connected_role_profile ?? this._state.connected_role_profile,
        private_chat_binding: isGroup
          ? null
          : data.private_chat_binding ?? this._state.private_chat_binding,
        ...(data.avatar
          ? (() => {
              const sameEtag = Boolean(data.avatar.etag && data.avatar.etag === this._state.avatar?.etag);
              const nextResolved = data.avatar.has_image
                ? data.avatar.data_url
                  ? data.avatar.data_url
                  : data.avatar.source === "custom_url"
                  ? data.avatar.image_url || ""
                  : sameEtag && this._state.resolvedAvatarSrc
                  ? this._state.resolvedAvatarSrc
                  : ""
                : "";
              const nextAvState = data.avatar.has_image
                ? nextResolved
                  ? "custom"
                  : "loading"
                : "default";
              if (nextAvState === "custom" && nextResolved) {
                persistAvatarCache({ state: "custom", src: nextResolved, etag: data.avatar.etag });
              } else if (nextAvState === "default") {
                persistAvatarCache({ state: "default", src: "", etag: "" });
              }
              return {
                avatar: { ...this._state.avatar, ...data.avatar },
                avatarState: nextAvState,
                resolvedAvatarSrc: nextResolved,
              };
            })()
          : {}),
        tunnel: data.tunnel ?? this._state.tunnel,
        brand_icon: data.brand_icon ? { ...this._state.brand_icon, ...data.brand_icon } : this._state.brand_icon,
        scene_art: data.scene_art ?? scene_snapshot?.scene_art ?? this._state.scene_art,
        capabilities:
          data.capabilities && typeof data.capabilities === "object"
            ? { ...this._state.capabilities, ...data.capabilities }
            : this._state.capabilities,
        ...(() => {
          if (isGroup) return { resolvedUserAvatarSrc: "" };
          const rawMode = data.user_avatar_mode || data.user_avatar?.mode || config.user_avatar_mode || "auto_qq";
          const uMode = ["auto_qq", "custom", "initials"].includes(rawMode) ? rawMode : "auto_qq";
          const uUrl = String(data.user_avatar_url || data.user_avatar?.image_url || "").trim();
          const uData = String(data.user_avatar?.data_url || "").trim();
          const uEtag = String(data.user_avatar?.etag || "").trim();
          const isBridgeEnv =
            typeof window !== "undefined" && Boolean(window.AstrBotPluginView || window.AstrBotPluginPage);
          const uObj = {
            ...this._state.user_avatar,
            ...(data.user_avatar && typeof data.user_avatar === "object" ? data.user_avatar : {}),
            mode: uMode,
            image_url: uUrl || this._state.user_avatar?.image_url || "",
            ...(uData ? { data_url: uData } : {}),
            ...(uEtag ? { etag: uEtag } : {}),
          };
          const safeUrl = isBridgeEnv && uUrl && !uUrl.startsWith("data:") ? "" : uUrl;
          const nextUserSrc =
            uMode === "initials" ? "" : uData || safeUrl || this._state.resolvedUserAvatarSrc || "";
          return {
            config: { ...config, user_avatar_mode: uMode },
            user_avatar: uObj,
            resolvedUserAvatarSrc: nextUserSrc,
          };
        })(),
        ...(() => {
          const incomingPrefs = data.ui_prefs && typeof data.ui_prefs === "object" ? data.ui_prefs : {};
          const prevPrefs = this._state.ui_prefs || {};
          const rawRouteMode = String(
            incomingPrefs.route_line_mode || config.route_line_mode || prevPrefs.route_line_mode || "arc_3d"
          ).trim();
          const routeMode = ["arc_3d", "ground_xray", "hover_only"].includes(rawRouteMode) ? rawRouteMode : "arc_3d";
          const hints = [
            ...new Set(
              [
                ...(Array.isArray(prevPrefs.dismissed_hints) ? prevPrefs.dismissed_hints : []),
                ...(Array.isArray(incomingPrefs.dismissed_hints) ? incomingPrefs.dismissed_hints : []),
              ]
                .map((h) => String(h || "").trim())
                .filter(Boolean)
            ),
          ];
          if (hints.includes("drag_tilt_hint")) safeStorageSet("mc_ge_orbit_hint_dismissed_v1", "1");
          const bootPrefLayer = normalizeClientMapLayerMode(incomingPrefs.map_layer_mode ?? prevPrefs.map_layer_mode, null);
          return {
            config: {
              ...config,
              user_avatar_mode:
                !isGroup
                  ? (["auto_qq", "custom", "initials"].includes(
                      data.user_avatar_mode || data.user_avatar?.mode || config.user_avatar_mode || "auto_qq"
                    )
                      ? data.user_avatar_mode || data.user_avatar?.mode || config.user_avatar_mode || "auto_qq"
                      : "auto_qq")
                  : config.user_avatar_mode,
              route_line_mode: routeMode,
              ...(bootPrefLayer ? { map_layer_mode: bootPrefLayer } : {}),
            },
            ui_prefs: {
              dismissed_hints: hints,
              onboarding_completed:
                typeof incomingPrefs.onboarding_completed === "boolean"
                  ? incomingPrefs.onboarding_completed
                  : Boolean(prevPrefs.onboarding_completed),
              onboarding_version: Number(incomingPrefs.onboarding_version ?? prevPrefs.onboarding_version ?? 0) || 0,
              route_line_mode: routeMode,
              ...(bootPrefLayer ? { map_layer_mode: bootPrefLayer } : {}),
            },
          };
        })(),
        ...(Array.isArray(data.memory_capsules)
          ? { memory_capsules: isGroup ? [] : data.memory_capsules }
          : {}),
        ...(Array.isArray(data.album_entries)
          ? { album_entries: data.album_entries, albumLoaded: true }
          : Array.isArray(data.album)
          ? { album_entries: data.album, albumLoaded: true }
          : {}),
        mapLayerMode: nextLayerMode,
        mapSubView: nextSubView,
        activeIndoorSpaceId,
        activeIndoorFloorId: scene_snapshot?.floor_id || this._state.activeIndoorFloorId || null,
        selectedRoomId: scene_snapshot?.room_id || presence?.room_id || this._state.selectedRoomId,
        inspectedRoomId: this._state.inspectedRoomId || scene_snapshot?.room_id || presence?.room_id || null,
        chatMessages: isGroup ? [] : recentMessages,
        welcome_needed: Boolean(!isGroup && data.welcome_needed),
        isLoading: false,
      },
      "bootstrap"
    );
  }

  applyLivePatch(data, reason = "live") {
    if (!data || typeof data !== "object") return;
    const isGroup = this._state.scope === "group";
    if (isGroup && reason === "user_device_update") return;
    const patch = {};
    if (data.presence) {
      let nextP = isGroup
        ? { ...data.presence, co_present: false, presence_mode: "observing" }
        : data.presence;
      const prevP = this._state.presence;
      const prevTr = prevP?.transit || this._state.scene_snapshot?.transit;
      const tpObj = data.transit_progress && typeof data.transit_progress === "object" ? data.transit_progress : null;
      if (prevP && !("transit" in nextP)) {
        nextP = {
          ...prevP,
          ...nextP,
          ...(prevTr && tpObj ? { transit: { ...prevTr, ...tpObj } } : {}),
        };
      } else if (nextP.transit && prevTr && !nextP.transit.waypoints && prevTr.waypoints && prevTr.edge_id === nextP.transit.edge_id) {
        nextP = { ...nextP, transit: { ...prevTr, ...nextP.transit } };
      }
      patch.presence = nextP;
    }
    if (data.scene_snapshot) {
      const nextSnap = isGroup
        ? sanitizeSnapshotForGroup(data.scene_snapshot)
        : data.scene_snapshot;
      patch.scene_snapshot = nextSnap;
      if (isGroup) {
        patch.user_live_context = null;
        patch.user_home = null;
      } else if ("user_live_context" in nextSnap) {
        patch.user_live_context = nextSnap.user_live_context ?? null;
      }
      if (!isGroup && Array.isArray(nextSnap.recent_messages) && nextSnap.recent_messages.length) {
        patch.chatMessages = nextSnap.recent_messages;
      }
      if (nextSnap.indoor_space_id) {
        patch.activeIndoorSpaceId = nextSnap.indoor_space_id;
      }
      if (nextSnap.room_id) {
        patch.selectedRoomId = nextSnap.room_id;
      }
      if (nextSnap.floor_id) {
        patch.activeIndoorFloorId = nextSnap.floor_id;
      }
    } else if ((data.presence || data.transit_progress) && this._state.scene_snapshot) {
      // Compact delta patch during inTransit / presence_tick without full scene_snapshot payload
      const p = patch.presence || data.presence || {};
      const tp = data.transit_progress && typeof data.transit_progress === "object"
        ? data.transit_progress
        : Number.isFinite(Number(data.transit_progress))
        ? { progress: Number(data.transit_progress) }
        : null;
      const prevSnap = this._state.scene_snapshot;
      const mergedTransit = p.transit
        ? { ...(prevSnap.transit || {}), ...p.transit, ...(tp || {}) }
        : tp
        ? { ...(prevSnap.transit || {}), ...tp }
        : prevSnap.transit;
      const nextLat = Number.isFinite(Number(tp?.lat)) ? Number(tp.lat) : Number.isFinite(Number(p.current_lat)) ? Number(p.current_lat) : prevSnap.latitude;
      const nextLng = Number.isFinite(Number(tp?.lng)) ? Number(tp.lng) : Number.isFinite(Number(p.current_lng)) ? Number(p.current_lng) : prevSnap.longitude;
      const nextStatus = tp?.status || p.state || prevSnap.status;
      const mergedSnap = {
        ...prevSnap,
        latitude: nextLat,
        longitude: nextLng,
        status: isGroup && nextStatus === "co_present" ? "staying" : nextStatus,
        ...(p.activity !== undefined ? { activity: p.activity } : {}),
        ...(p.status_line !== undefined ? { status_line: p.status_line } : {}),
        ...(p.room_id !== undefined ? { room_id: p.room_id } : {}),
        ...(mergedTransit !== undefined ? { transit: mergedTransit } : {}),
        ...(typeof p.co_present === "boolean" ? { co_present: isGroup ? false : p.co_present } : {}),
      };
      patch.scene_snapshot = isGroup ? sanitizeSnapshotForGroup(mergedSnap) : mergedSnap;
    }
    if (!isGroup && "user_live_context" in data) {
      patch.user_live_context = data.user_live_context ?? null;
    }
    if (!isGroup && data.user_home) {
      patch.user_home = data.user_home;
    }
    if (isGroup) {
      patch.user_live_context = null;
      patch.user_home = null;
    }
    if (Array.isArray(data.wishlist)) {
      patch.wishlist = isGroup ? [] : data.wishlist;
    }
    if (data.engine_status) patch.engine_status = { ...this._state.engine_status, ...data.engine_status };
    if (data.quota) patch.quota = { ...this._state.quota, ...data.quota };
    if (data.timeline !== undefined && data.timeline !== null) patch.timeline = normalizeTimelinePayload(data.timeline, this._state.timeline);
    if (data.config) patch.config = { ...this._state.config, ...data.config };
    if (data.brand_icon && typeof data.brand_icon === "object") patch.brand_icon = { ...this._state.brand_icon, ...data.brand_icon };
    if ("scene_art" in data) patch.scene_art = data.scene_art;
    else if (data.scene_snapshot?.scene_art) patch.scene_art = data.scene_snapshot.scene_art;
    if (data.capabilities && typeof data.capabilities === "object") patch.capabilities = { ...this._state.capabilities, ...data.capabilities };
    if (typeof data.companion_connected === "boolean") patch.companion_connected = data.companion_connected;
    if ("daily_outfit" in data) patch.daily_outfit = data.daily_outfit ?? null;
    if ("body_clock" in data) patch.body_clock = data.body_clock ?? null;
    if ("cottage_room_sync" in data) patch.cottage_room_sync = data.cottage_room_sync ?? null;
    if (!isGroup && "last_dream" in data) patch.last_dream = data.last_dream ?? null;
    if (!isGroup && "spatial_activity" in data) patch.spatial_activity = data.spatial_activity ?? null;
    if (!isGroup && "reality_care" in data) patch.reality_care = data.reality_care ?? null;
    if (!isGroup && data.private_chat_binding) {
      patch.private_chat_binding = data.private_chat_binding;
    }
    if (data.world && typeof data.world === "object") {
      patch.world = { ...(this._state.world || {}), ...data.world };
    }
    if (Array.isArray(data.indoor_spaces)) {
      patch.indoor_spaces = data.indoor_spaces;
    } else if (data.indoor_space && typeof data.indoor_space === "object") {
      const list = this._state.indoor_spaces || [];
      const exists = list.some((s) => s.space_id === data.indoor_space.space_id);
      patch.indoor_spaces = exists
        ? list.map((s) => (s.space_id === data.indoor_space.space_id ? data.indoor_space : s))
        : [data.indoor_space, ...list];
    }
    if (Array.isArray(data.places)) {
      patch.places = data.places;
    }
    if (data.avatar && typeof data.avatar === "object") {
      const prevAv = this._state.avatar || {};
      const sameEtag = Boolean(data.avatar.etag && data.avatar.etag === prevAv.etag);
      patch.avatar = {
        ...prevAv,
        ...data.avatar,
        data_url:
          typeof data.avatar.data_url === "string"
            ? data.avatar.data_url
            : sameEtag
            ? prevAv.data_url || ""
            : "",
      };
      if (!data.avatar.has_image) {
        patch.resolvedAvatarSrc = "";
      } else if (patch.avatar.data_url) {
        patch.resolvedAvatarSrc = patch.avatar.data_url;
      } else if (data.avatar.source === "custom_url" && data.avatar.image_url) {
        patch.resolvedAvatarSrc = data.avatar.image_url;
      }
    }
    if (!isGroup && ("user_avatar_mode" in data || "user_avatar_url" in data || data.user_avatar || data.config?.user_avatar_mode)) {
      const prevU = this._state.user_avatar || {};
      const incomingU = data.user_avatar && typeof data.user_avatar === "object" ? data.user_avatar : null;
      const nextModeRaw =
        data.user_avatar_mode || incomingU?.mode || data.config?.user_avatar_mode || prevU.mode || "auto_qq";
      const nextMode = ["auto_qq", "custom", "initials"].includes(nextModeRaw) ? nextModeRaw : "auto_qq";
      const incomingEtag = String(incomingU?.etag || "").trim();
      const prevEtag = String(prevU.etag || "").trim();
      const etagChanged = Boolean(incomingEtag && prevEtag && incomingEtag !== prevEtag);
      const nextUrl = String(data.user_avatar_url ?? incomingU?.image_url ?? prevU.image_url ?? "").trim();
      const incomingData = typeof incomingU?.data_url === "string" ? incomingU.data_url.trim() : "";
      const hasImageFalse = incomingU?.has_image === false;
      const preservedData = hasImageFalse ? "" : incomingData || (!etagChanged ? String(prevU.data_url || "").trim() : "");
      const isBridgeEnv =
        typeof window !== "undefined" && Boolean(window.AstrBotPluginView || window.AstrBotPluginPage);
      const prevResolved = String(this._state.resolvedUserAvatarSrc || "").trim();
      const isRelApi = Boolean(nextUrl && !nextUrl.startsWith("data:") && !/^https?:\/\//i.test(nextUrl));
      const safeUrl =
        hasImageFalse || (isBridgeEnv && nextUrl && !nextUrl.startsWith("data:")) || (prevResolved.startsWith("data:image/") && isRelApi)
          ? ""
          : nextUrl;
      patch.user_avatar = {
        ...prevU,
        ...(incomingU || {}),
        mode: nextMode,
        image_url: nextUrl,
        ...(preservedData ? { data_url: preservedData } : hasImageFalse || etagChanged ? { data_url: "" } : {}),
      };
      patch.config = { ...(patch.config || this._state.config), user_avatar_mode: nextMode };
      patch.resolvedUserAvatarSrc =
        nextMode === "initials" || hasImageFalse ? "" : preservedData || safeUrl || prevResolved || "";
    }
    if (Array.isArray(data.album_entries)) {
      patch.album_entries = data.album_entries;
      patch.albumLoaded = true;
    } else if (Array.isArray(data.album)) {
      patch.album_entries = data.album;
      patch.albumLoaded = true;
    }
    if (Array.isArray(data.memory_capsules)) {
      patch.memory_capsules = isGroup ? [] : data.memory_capsules;
    }
    if (data.ui_prefs && typeof data.ui_prefs === "object") {
      const prevP = this._state.ui_prefs || {};
      const rm = String(data.ui_prefs.route_line_mode || prevP.route_line_mode || "arc_3d").trim();
      const validRm = ["arc_3d", "ground_xray", "hover_only"].includes(rm) ? rm : "arc_3d";
      const mergedHints = [
        ...new Set(
          [
            ...(Array.isArray(prevP.dismissed_hints) ? prevP.dismissed_hints : []),
            ...(Array.isArray(data.ui_prefs.dismissed_hints) ? data.ui_prefs.dismissed_hints : []),
          ].filter(Boolean)
        ),
      ];
      const incomingLayer = normalizeClientMapLayerMode(data.ui_prefs.map_layer_mode, null);
      const nextMapLayer = incomingLayer || normalizeClientMapLayerMode(prevP.map_layer_mode, null);
      patch.ui_prefs = {
        dismissed_hints: mergedHints,
        onboarding_completed:
          typeof data.ui_prefs.onboarding_completed === "boolean"
            ? data.ui_prefs.onboarding_completed
            : Boolean(prevP.onboarding_completed),
        onboarding_version: Number(data.ui_prefs.onboarding_version ?? prevP.onboarding_version ?? 0) || 0,
        route_line_mode: validRm,
        ...(nextMapLayer ? { map_layer_mode: nextMapLayer } : {}),
      };
      patch.config = { ...(patch.config || this._state.config), route_line_mode: validRm, ...(nextMapLayer ? { map_layer_mode: nextMapLayer } : {}) };
      if (incomingLayer) patch.mapLayerMode = incomingLayer;
    }
    this.set(patch, reason);
  }

  // ==================== 单一真相源选择器 ====================

  getTheme() {
    return normalizeTheme(
      this._state.config?.ui_theme || this._state.world?.theme_id || "muji_paper"
    );
  }

  getPlaceById(placeId) {
    if (!placeId) return null;
    return this._state.places.find((p) => p.place_id === placeId) || null;
  }

  getCurrentPlace() {
    const pid =
      this._state.scene_snapshot?.place_id ||
      this._state.presence?.current_place_id ||
      null;
    return this.getPlaceById(pid);
  }

  getIndoorSpaceForPlace(placeId) {
    const place = this.getPlaceById(placeId);
    const sid = place?.indoor_space_id;
    if (sid) {
      const exact = this._state.indoor_spaces.find((s) => s.space_id === sid);
      if (exact) return exact;
    }
    return this._state.indoor_spaces.find((s) => s.place_id === placeId) || null;
  }

  getActiveIndoorSpace() {
    const snap = this._state.scene_snapshot;
    if (this._state.activeIndoorSpaceId) {
      const byId = this._state.indoor_spaces.find(
        (s) => s.space_id === this._state.activeIndoorSpaceId
      );
      if (byId) return byId;
    }
    if (snap?.indoor_space_id) {
      const bySnap = this._state.indoor_spaces.find(
        (s) => s.space_id === snap.indoor_space_id
      );
      if (bySnap) return bySnap;
    }
    const cur = this.getCurrentPlace();
    if (cur?.indoor_space_id) {
      const byCur = this._state.indoor_spaces.find(
        (s) => s.space_id === cur.indoor_space_id
      );
      if (byCur) return byCur;
    }
    return this._state.indoor_spaces[0] || null;
  }

  /**
   * 严格按 place_id 隔离场景记录，杜绝任何跨地点日志串味。
   */
  getPlaceLogsStrict(placeId) {
    const targetId = placeId || this._state.scene_snapshot?.place_id;
    if (!targetId) return [];
    const logs = Array.isArray(this._state.scene_snapshot?.place_logs)
      ? this._state.scene_snapshot.place_logs
      : [];
    return logs.filter((item) => item && item.place_id === targetId);
  }

  getPlacePhotosStrict(placeId) {
    const targetId = placeId || this._state.scene_snapshot?.place_id;
    if (!targetId) return [];
    return (this._state.photo_pins || []).filter((p) => p && p.place_id === targetId);
  }

  getPlaceMemoriesStrict(placeId) {
    const targetId = placeId || this._state.scene_snapshot?.place_id;
    if (!targetId) return [];
    return (this._state.place_memories || []).filter((m) => m && m.place_id === targetId);
  }

  getOutgoingEdges(placeId) {
    const pid = placeId || this._state.scene_snapshot?.place_id;
    if (!pid) return [];
    const res = [];
    for (const edge of this._state.edges || []) {
      if (edge.from_place_id === pid) {
        res.push({ ...edge, target_place_id: edge.to_place_id });
      } else if (edge.to_place_id === pid) {
        res.push({
          ...edge,
          from_place_id: pid,
          to_place_id: edge.from_place_id,
          target_place_id: edge.from_place_id,
        });
      }
    }
    return res;
  }
}

export const store = new StateStore();
