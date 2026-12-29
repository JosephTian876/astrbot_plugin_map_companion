/** 陪伴地图 · 单一真相源响应式状态仓 (Pub/Sub Store · 严格 place_id 隔离与 DOM 主题同步) */

import { displayTheme, registerSafeStorageAdapter, resolveBootstrapUrlTheme, resolveCanonicalTheme } from "./theme-core.js";
import { normalizeClientMapLayerMode, resolveInitialMapLayerMode, resolveUserFocusLatLng } from "./map-layer-prefs.js";
import { detectPageScope } from "./page-scope.js";
import { mergeTransitDelta } from "./transit-progress.js";
import { memoryVisible, mergeMemories } from "./memory-records.js";
import { normalizeAvatar, userAvatarPatch } from "./avatar-state.js";
export { resolveUserFocusLatLng };

const dashboard = () => typeof window !== "undefined" && Boolean(window.AstrBotPluginView || window.AstrBotPluginPage);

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
const personalKeys = new Set([AVATAR_CACHE_KEY, BRAND_ICON_CACHE_KEY, "mc_quick_chat_sync_to_qq_v1",
  "mc_seen_completed_art_jobs_v1", "mc_scene_art_aspect_ratio_v1", "mc_ge_orbit_hint_dismissed_v1"]);
const sessionKeys = new Set(["mc_ge_recent_searches_v1"]);
let storageScope = "";

function selectStorageScope(scope, changed) {
  if (changed) for (const key of sessionKeys) _memStorageFallback.delete(key);
  if (scope !== storageScope || (changed && !scope)) {
    for (const key of personalKeys) _memStorageFallback.delete(privateKey(key));
  }
  storageScope = scope;
}

function privateKey(key) {
  return personalKeys.has(key) && storageScope ? key + ":" + storageScope : key;
}

function persistent(key) {
  return !sessionKeys.has(key) && (!personalKeys.has(key) || Boolean(storageScope));
}

export function observeScopedPreference(key, handler) {
  if (typeof window === "undefined" || !window.addEventListener) return () => {};
  const listener = event => {
    const name = privateKey(key);
    if (!persistent(key) || (event.key !== null && event.key !== name)) return;
    _memStorageFallback.delete(name);
    handler();
  };
  window.addEventListener("storage", listener);
  return () => window.removeEventListener("storage", listener);
}

export function safeStorageGet(key) {
  const disk = persistent(key);
  key = privateKey(key);
  // Only values not written to disk belong in the fallback. A deleted key in
  // another tab must not resurrect an earlier choice here.
  if (_memStorageFallback.has(key)) return _memStorageFallback.get(key);
  if (disk && typeof window !== "undefined") {
    try {
      return window.localStorage?.getItem(key) ?? null;
    } catch (_) {
      /* sandboxed iframe without allow-same-origin */
    }
  }
  return null;
}

export function safeStorageSet(key, value) {
  const disk = persistent(key);
  key = privateKey(key);
  const str = String(value ?? "");
  _memStorageFallback.set(key, str);
  if (disk && typeof window !== "undefined") {
    try {
      const store = window.localStorage;
      if (store) {
        store.setItem(key, str);
        _memStorageFallback.delete(key);
      }
    } catch (_) {
      /* sandboxed iframe or quota exceeded — in-memory fallback remains active */
    }
  }
}

export function safeStorageRemove(key) {
  const disk = persistent(key);
  key = privateKey(key);
  _memStorageFallback.delete(key);
  if (disk && typeof window !== "undefined") {
    try {
      const store = window.localStorage;
      if (store) store.removeItem(key);
    } catch (_) {
      _memStorageFallback.set(key, null);
    }
  }
}

registerSafeStorageAdapter({ getItem: safeStorageGet, removeItem: safeStorageRemove });

function cachedPicture(key, etag) {
  if (!etag || !storageScope) return "";
  try {
    const entry = JSON.parse(safeStorageGet(key));
    return entry?.etag === etag && /^data:image\/(png|webp|jpeg);base64,/i.test(entry.src) ? entry.src : "";
  } catch { return ""; }
}

function savePicture(key, entry, limit) {
  if (!entry || !storageScope || entry.state === "loading") return;
  if (entry.etag && entry.src?.startsWith("data:image/") && entry.src.length <= limit) {
    safeStorageSet(key, JSON.stringify({ etag: entry.etag, src: entry.src }));
  } else safeStorageRemove(key);
}

export function persistBrandIconCache(entry) { savePicture(BRAND_ICON_CACHE_KEY, entry, BRAND_ICON_CACHE_MAX_LEN); }
export function persistAvatarCache(entry) { savePicture(AVATAR_CACHE_KEY, entry, AVATAR_CACHE_MAX_LEN); }
export function clearAvatarCache() { safeStorageRemove(AVATAR_CACHE_KEY); }
export function clearBrandIconCache() { safeStorageRemove(BRAND_ICON_CACHE_KEY); }

export function mergeUiPrefs(prev = {}, raw = {}, { partial = false } = {}) {
  const next = { ...prev };
  const oldHints = raw.reset_hints ? [] : prev.dismissed_hints || [];
  const incoming = Array.isArray(raw.dismissed_hints) ? raw.dismissed_hints : null;
  const hints = incoming ? (partial ? [...oldHints, ...incoming] : incoming) : oldHints;
  next.dismissed_hints = [...new Set(hints.map(id => String(id || "").trim()).filter(Boolean))];
  next.onboarding_completed = typeof raw.onboarding_completed === "boolean" ? raw.onboarding_completed : !!prev.onboarding_completed;
  next.onboarding_version = Math.max(0, Number(raw.onboarding_version ?? prev.onboarding_version) || 0);
  const mode = raw.route_line_mode ?? prev.route_line_mode;
  next.route_line_mode = ["arc_3d", "ground_xray", "hover_only", "nav_on_demand"].includes(mode) ? mode : "arc_3d";
  if ("map_layer_mode" in raw) {
    const layer = normalizeClientMapLayerMode(raw.map_layer_mode, null);
    if (layer) next.map_layer_mode = layer;
    else delete next.map_layer_mode;
  }
  if ("scene_art_aspect_ratio" in raw) {
    const ratio = raw.scene_art_aspect_ratio;
    if (["16:9", "3:2", "4:3", "1:1", "3:4"].includes(ratio)) next.scene_art_aspect_ratio = ratio;
    else delete next.scene_art_aspect_ratio;
  }
  return next;
}

function mirrorHints(prefs) {
  if (prefs.dismissed_hints.includes("drag_tilt_hint")) safeStorageSet("mc_ge_orbit_hint_dismissed_v1", "1");
  else safeStorageRemove("mc_ge_orbit_hint_dismissed_v1");
}

export function sameSceneArt(prev, next, prevPlace = "", nextPlace = "") {
  if (!prev || !next || !prev.has_art || !next.has_art) return false;
  const pArt = String(prev.art_key || "").trim();
  const nArt = String(next.art_key || "").trim();
  const pCache = String(prev.cache_key || "").trim();
  const nCache = String(next.cache_key || "").trim();
  if (!(pArt || pCache) || !(nArt || nCache)) return false;
  const p0 = String(prev.place_id || prevPlace || "");
  const p1 = String(next.place_id || nextPlace || "");
  if (p0 && p1 && p0 !== p1) return false;
  const e0 = String(prev.etag || "").trim();
  const e1 = String(next.etag || "").trim();
  if (e0 && e1 && e0 !== e1) return false;
  if (pArt && nArt) return pArt === nArt;
  if (pCache && nCache && pCache === nCache) return true;
  if (pArt && nCache && pArt === nCache) return true;
  if (nArt && pCache && nArt === pCache) return true;
  return false;
}

class StateStore {
  constructor() {
    this._listeners = new Set();
    const initialScope = detectPageScope();
    this._state = {
      scope: initialScope,
      transfer_version: 0,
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
        weather_sync_mode: "auto_match",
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
        scene_auto_decision_gate: "auto_jev",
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
      pendingSceneRatio: null,
      wishlist: [],
      unified_photos: [],
      photoWallOpen: false,
      hoveredRouteKey: null,
      avatar: {
        mode: "auto_sync",
        source: "monogram",
        source_detail: "",
        has_image: false,
        etag: "",
        mime_type: "",
        image_url: "",
        data_url: "",
        custom_url: "",
        custom_upload_exists: false,
        synced_available: false,
      },
      avatarState: "loading",
      resolvedAvatarSrc: "",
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
        custom: false,
        etag: "",
        mime_type: "image/png",
        image_url: "./assets/plugin-icon.png",
        data_url: "",
      },
      brandIconState: "default",
      resolvedBrandIconSrc: "./assets/plugin-icon.png",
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
      weather_diagnostics: null,
      connected_role_profile: null,
      private_chat_binding: null,
      tunnel: null,
      story_arc: null,
      dual_city_resonance: null,
      step_fog: null,
      unclaimed_legacy_footprints: null,
      scene_auto_art_status: null,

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
    this._defaults = this._state;
    this.target = Object.freeze({ scope: initialScope });
    this.deletedAlbumIds = new Set();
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
    // Keep the original request target across updates, but retire it even on A → B → A.
    const { scope, world } = this._state;
    const { role_id, world_id } = world || {};
    if (this.target.scope !== scope || this.target.role_id !== role_id ||
        this.target.world_id !== world_id || prev.authEpoch !== this._state.authEpoch) {
      const key = scope === "private" ? String(this._state.client_scope || "") : "";
      selectStorageScope(key, true);
      this.target = Object.freeze({ scope, role_id, world_id });
      this.deletedAlbumIds.clear();
      if (!Array.isArray(patch.album_entries)) Object.assign(this._state, { album_entries: [], albumLoaded: false });
    }
    if (Array.isArray(patch.album_entries)) {
      const seen = new Set(this.deletedAlbumIds);
      this._state.album_entries = scope === "group" ? [] : patch.album_entries.filter(entry => {
        if (!entry?.entry_id || seen.has(entry.entry_id) || !this.accepts(entry)) return false;
        seen.add(entry.entry_id);
        return true;
      });
    }
    for (const key of ["place_memories", "memory_capsules", "inspectedMemories"]) {
      if (Array.isArray(patch[key]) && patch[key].length) {
        this._state[key] = mergeMemories(patch[key]).filter(row => memoryVisible(row, this.target));
      }
    }
    if ("user_home" in patch || "user_live_context" in patch || "deviceSyncPending" in patch) {
      clearTimeout(this._locationTimer);
      const focus = resolveUserFocusLatLng(this._state);
      if (!focus && this._state.scene_snapshot?.distance_arc) {
        this._state.scene_snapshot = { ...this._state.scene_snapshot, distance_arc: null };
      }
      if (focus?.nextChange && typeof window !== "undefined") {
        const delay = Math.min(2147483647, Math.max(1, Math.ceil(focus.nextChange * 1000 - Date.now())));
        this._locationTimer = setTimeout(() => {
          const next = resolveUserFocusLatLng(this._state);
          if (!next || next.tier === "static") this.clearDeviceLocation(false);
          else this.set({ user_live_context: this._state.user_live_context }, "location_expired");
        }, delay);
        this._locationTimer.unref?.();
      }
    }
    this._syncDomAttributes();
    this._notify(reason, prev, new Set(Object.keys(patch)));
  }

  _syncDomAttributes() {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    const theme = displayTheme(this._state);
    // Keep active CoCreate try-on overlay intact across ordinary live polls while tracking latest confirmed baseline
    if (root.dataset.mcOverlayActive === "true") {
      root.dataset.mcPreOverlayTheme = theme;
    } else {
      if (root.dataset.mapTheme !== theme) root.dataset.mapTheme = theme;
      if (root.dataset.theme !== theme) root.dataset.theme = theme;
    }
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

  _resolveAvatarPatch(avatarInfo, { isDashboardHost = dashboard(), prior = this._state, world = prior.world,
    snapshot = prior.scene_snapshot, bootstrap = false, client = prior.client_scope || "" } = {}) {
    const info = this._state.scope === "group" ? null : avatarInfo;
    const { resolved, ...merged } = normalizeAvatar(info || { has_image: false }, prior.avatar,
      world?.role_id, { dashboard: isDashboardHost, client });
    const cacheTag = merged.etag && JSON.stringify([world?.role_id, merged.source_version, merged.etag]);
    const resolvedSrc = resolved || (bootstrap && merged.has_image ? cachedPicture(AVATAR_CACHE_KEY, cacheTag) : "");
    const nextAvatarState = merged.has_image ? (resolvedSrc ? "custom" : "loading") : "default";
    if (nextAvatarState === "custom" && resolvedSrc) persistAvatarCache({ state: "custom", src: resolvedSrc, etag: cacheTag });
    else if (nextAvatarState === "default") persistAvatarCache({ state: "default", src: "", etag: "" });
    const nextSnap = snapshot && {
      ...snapshot,
      character_layer: {
        ...snapshot.character_layer,
        avatar_url: resolvedSrc, avatar_source: merged.source || "monogram",
        avatar_mode: merged.mode, avatar_etag: merged.etag || "", avatar_has_image: merged.has_image,
      },
    };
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

  _resolveSceneArtPatch(artInfo, {
    isDashboardHost = dashboard(),
    prev = this._state.scene_art,
    prevSrc = this._state.resolvedSceneArtSrc,
    prevPlace = this._state.scene_snapshot?.place_id,
    nextPlace = prevPlace,
    scopeChanged = false,
  } = {}) {
    if (this._state.scope === "group" || !artInfo || typeof artInfo !== "object") {
      return { scene_art: null, resolvedSceneArtSrc: "" };
    }
    const { role_id, world_id, scope } = this.target;
    if ((artInfo.role_id && role_id && artInfo.role_id !== role_id) ||
        (artInfo.world_id && world_id && artInfo.world_id !== world_id) ||
        (artInfo.scope && artInfo.scope !== scope)) {
      return {};
    }
    const same = !scopeChanged && sameSceneArt(prev, artInfo, prevPlace, nextPlace);
    const nextDataUrl = typeof artInfo.data_url === "string" && artInfo.data_url ? artInfo.data_url : "";
    const merged = same
      ? {
          ...prev,
          ...artInfo,
          art_key: artInfo.art_key || prev.art_key || "",
          cache_key: artInfo.cache_key || prev.cache_key || "",
          etag: artInfo.etag || prev.etag || "",
          data_url: nextDataUrl || prev.data_url || "",
        }
      : { ...artInfo, data_url: nextDataUrl };
    let resolvedSrc = "";
    if (merged.has_art) {
      if (merged.data_url) resolvedSrc = merged.data_url;
      else if (!isDashboardHost && merged.image_url) resolvedSrc = merged.image_url;
      else if (same && prevSrc) resolvedSrc = prevSrc;
    }
    return { scene_art: merged, resolvedSceneArtSrc: resolvedSrc };
  }

  applySceneArt(artInfo, opts = {}) {
    const patch = this._resolveSceneArtPatch(artInfo, opts);
    if (Object.keys(patch).length) this.set(patch, "scene_art");
  }

  _resolveUserAvatarPatch(info, { isDashboardHost = dashboard() } = {}) {
    if (this._state.scope === "group") return { resolvedUserAvatarSrc: "" };
    return userAvatarPatch({ user_avatar: info }, this._state.user_avatar, this._state.config,
      this.target.role_id, isDashboardHost, this._state.client_scope || "");
  }

  applyUserAvatar(info, opts = {}) {
    const patch = this._resolveUserAvatarPatch(info, opts);
    if (Object.keys(patch).length) this.set(patch, "user_avatar");
  }

  removeAlbumEntry(id) {
    if (!id || this.deletedAlbumIds.has(id)) return;
    this.deletedAlbumIds.add(id);
    const key = String(id);
    const nextUnified = (this._state.unified_photos || []).filter(
      (u) => u && String(u.entry_id || "") !== key && String(u.photo_id || "") !== key && String(u.photo_id || "") !== `album:${key}`
    );
    const clean = Array.isArray(this._state.album_entries) ? this._state.album_entries.filter((e) => e && typeof e === "object") : [];
    this.set({ album_entries: clean, albumLoaded: true, unified_photos: nextUnified }, "album_deleted");
  }

  setAlbumEntries(entries = [], reason = "album") {
    const clean = Array.isArray(entries) ? entries.filter((e) => e && typeof e === "object") : [];
    this.set({ album_entries: clean, albumLoaded: true }, reason);
  }

  applyUiPrefs(rawPrefs = {}, reason = "ui_prefs") {
    if (!rawPrefs || typeof rawPrefs !== "object") return;
    const partial = !["ui_prefs_sse", "ui_prefs_boot", "ui_prefs_confirmed"].includes(reason);
    const ui_prefs = mergeUiPrefs(this._state.ui_prefs, rawPrefs, { partial });
    mirrorHints(ui_prefs);
    const config = { ...this._state.config, route_line_mode: ui_prefs.route_line_mode };
    const layer = "map_layer_mode" in rawPrefs && ui_prefs.map_layer_mode;
    if (layer) config.map_layer_mode = layer;
    this.set({ ui_prefs, config, ...(layer ? { mapLayerMode: layer } : {}) }, reason);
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
    if (norm === this._state.scope) return;
    this.clearSession(norm);
  }

  clearDeviceLocation(pending = true) {
    const { scene_snapshot: snap, user_home: home } = this._state;
    const base = pending ? null : home?.home_base || null;
    this.set({
      deviceSyncPending: pending, user_live_context: null, user_device_context: null,
      user_home: base, user_travel_state: null, user_trip_plan: null,
      scene_snapshot: snap && { ...snap, user_live_context: null, user_home: base, distance_arc: null },
    }, "user_device_update");
  }

  clearSession(scope = this._state.scope) {
    selectStorageScope("", true);
    this.set({
      ...this._defaults, scope, authEpoch: (this._state.authEpoch || 0) + 1, client_scope: "",
      world_revision: "", world_edit_version: 0, edit_version: 0, media_version: 0, itinerary_version: 0,
      providerCatalog: null, inspectedMemories: [], companion_permissions: null, role_activities: [],
      bridge_tier: "", linkage_status: "", linkage_diagnostics: null, cottage_room_sync: null, weather_diagnostics: null,
      deviceSyncPending: false, user_device_context: null, spatial_activity: null,
      companion_snapshot: null, user_home: null, user_travel_state: null, user_trip_plan: null,
      liveCottageTheme: null, initialTheme: null, world_map_image_url: "",
      unified_photos: [], photo_pins: [], album_entries: [], albumLoaded: false,
      renderTier: this._state.renderTier, requestedRenderTier: this._state.requestedRenderTier,
    }, "scope_change");
  }

  accepts(data) {
    if (!data || typeof data !== "object") return false;
    const { role_id, world_id, scope } = this.target;
    if (data.scope && data.scope !== scope) return false;
    if ("client_scope" in data && String(data.client_scope || "") !== this._state.client_scope) return false;
    return [data, data.world, data.presence, data.scene_snapshot, data.indoor_space].every(row =>
      !row || ((!row.world_id || !world_id || row.world_id === world_id) &&
        (!row.role_id || !role_id || row.role_id === role_id)));
  }

  applyBootstrap(data) {
    if (!data || typeof data !== "object") return;
    if (data.scope && data.scope !== this._state.scope) return false;
    const isGroup = this._state.scope === "group";
    const world = data.world || this._state.world;
    if ([data.presence, data.scene_snapshot].some(record => record &&
        ((world?.world_id && record.world_id && record.world_id !== world.world_id) ||
         (world?.role_id && record.role_id && record.role_id !== world.role_id)))) return false;
    const previous = this._state;
    const client = isGroup ? "" : String(data.client_scope || "");
    const userChanged = client !== (previous.client_scope || "") || world?.role_id !== previous.world?.role_id;
    const changed = userChanged || world?.world_id !== previous.world?.world_id;
    selectStorageScope(client, changed);
    const prior = changed ? this._defaults : previous;
    const authEpoch = (previous.authEpoch || 0) + Number(userChanged);
    const reset = changed ? {
      ...this._defaults, scope: previous.scope, renderTier: previous.renderTier, requestedRenderTier: previous.requestedRenderTier,
      workshopOpen: !userChanged && previous.workshopOpen, providerCatalog: null, inspectedMemories: [],
      virtualWorldEditorOpen: false, liveCottageTheme: null, art_jobs: [], activeArtJobs: [], selectedPlaceId: null,
      companion_snapshot: null, world_map_image_url: "", placeLogsOverride: null, user_travel_state: null,
      unified_photos: [], photo_pins: [], album_entries: [], albumLoaded: false,
    } : {};
    const places = Array.isArray(data.places) ? data.places : prior.places;
    const edges = Array.isArray(data.edges) ? data.edges : prior.edges;
    const indoor_spaces = Array.isArray(data.indoor_spaces)
      ? data.indoor_spaces
      : prior.indoor_spaces;
    const rawPresence = data.presence || prior.presence;
    const presence =
      isGroup && rawPresence
        ? { ...rawPresence, co_present: false, presence_mode: "observing" }
        : rawPresence;
    const rawSnapshot = data.scene_snapshot || prior.scene_snapshot;
    const scene_snapshot = isGroup ? sanitizeSnapshotForGroup(rawSnapshot) : rawSnapshot;
    const config = {
      ...prior.config,
      ...(data.config || {}),
    };
    const isInitialBootstrap = Boolean(previous.isLoading);
    const cottageTheme = data.companion_snapshot?.ui_theme || config.cottage_ui_theme || scene_snapshot?.ui_theme || "";
    const urlThemeOverride =
      typeof window !== "undefined" ? resolveBootstrapUrlTheme(window.location?.search || "", config, cottageTheme) : null;
    const nextInitialTheme = isInitialBootstrap ? urlThemeOverride : (previous.initialTheme ?? null);
    if (nextInitialTheme) {
      config.ui_theme = nextInitialTheme;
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
    let nextSubView = prior.mapSubView;
    let nextLayerMode = prior.mapLayerMode || "vector3d";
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

    const recentMessages = Array.isArray(scene_snapshot?.recent_messages) ? scene_snapshot.recent_messages : [];
    const ui_prefs = mergeUiPrefs({ ...prior.ui_prefs, route_line_mode: config.route_line_mode }, data.ui_prefs || {});
    config.route_line_mode = ui_prefs.route_line_mode;
    if (ui_prefs.map_layer_mode) config.map_layer_mode = ui_prefs.map_layer_mode;
    mirrorHints(ui_prefs);
    const keepView = !changed && previous.activeView === "indoor" &&
      indoor_spaces.some(space => space.space_id === previous.activeIndoorSpaceId);
    const cachedBrand = cachedPicture(BRAND_ICON_CACHE_KEY, data.brand_icon?.etag);

    this.set(
      {
        ...reset, authEpoch, client_scope: client, world,
        world_revision: data.world_revision ?? "",
        revision: data.revision, server_boot_id: data.server_boot_id, latest_sse_seq: data.latest_sse_seq ?? 0,
        role_activities: isGroup ? [] : data.role_activities || [],
        world_edit_version: data.world_edit_version ?? 0,
        initialTheme: nextInitialTheme,
        liveCottageTheme: null,
        transfer_version: data.transfer_version ?? 0,
        edit_version: data.edit_version ?? 0,
        media_version: data.media_version ?? 0,
        itinerary_version: data.itinerary_version ?? 0,
        companion_permissions: isGroup ? null : data.companion_permissions ?? null,
        bridge_tier: isGroup ? "" : String(data.bridge_tier || ""),
        linkage_status: isGroup ? "" : String(data.linkage_status || ""),
        linkage_diagnostics: isGroup ? null : data.linkage_diagnostics ?? null,
        weather_diagnostics: isGroup ? null : data.weather_diagnostics ?? null,
        worlds: Array.isArray(data.worlds) ? data.worlds : prior.worlds,
        presets: Array.isArray(data.presets) ? data.presets : prior.presets,
        places,
        wishlist: isGroup ? [] : (Array.isArray(data.wishlist) ? data.wishlist : prior.wishlist),
        edges,
        indoor_spaces,
        presence,
        scene_snapshot,
        timeline: normalizeTimelinePayload(data.timeline, prior.timeline),
        standalone_port: Number(data.standalone_port) || undefined,
        standalone_enabled: data.standalone_enabled ?? data.config?.standalone_enabled,
        standalone_available: (data.standalone_available ?? data.config?.standalone_available) === true,
        dashboard_origin: data.dashboard_origin || "",
        photo_pins: Array.isArray(data.photo_pins) ? data.photo_pins.filter(pin => !isGroup || pin.visibility === "public") : prior.photo_pins,
        place_memories: !isGroup && Array.isArray(data.place_memories) ? data.place_memories : [],
        engine_status: {
          ...prior.engine_status,
          ...(data.engine_status || {}),
        },
        quota: {
          ...prior.quota,
          ...(data.quota || {}),
        },
        config,
        deviceSyncPending: false,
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
          : "user_live_context" in data ? data.user_live_context : scene_snapshot?.user_live_context ?? null,
        companion_connected: Boolean(data.companion_connected),
        daily_outfit: data.daily_outfit ?? scene_snapshot?.daily_outfit ?? prior.daily_outfit ?? null,
        body_clock: data.body_clock ?? scene_snapshot?.body_clock ?? prior.body_clock ?? null,
        cottage_room_sync: isGroup ? null : (data.cottage_room_sync ?? scene_snapshot?.cottage_room_sync ?? prior.cottage_room_sync ?? null),
        story_arc: isGroup ? null : ("story_arc" in data ? data.story_arc : prior.story_arc ?? null),
        dual_city_resonance: isGroup ? null : ("dual_city_resonance" in data ? data.dual_city_resonance : prior.dual_city_resonance ?? null),
        step_fog: isGroup ? null : ("step_fog" in data ? data.step_fog : prior.step_fog ?? null),
        unclaimed_legacy_footprints: isGroup ? null : ("unclaimed_legacy_footprints" in data ? data.unclaimed_legacy_footprints : prior.unclaimed_legacy_footprints ?? null),
        scene_auto_art_status: isGroup ? null : ("scene_auto_art_status" in data ? data.scene_auto_art_status : prior.scene_auto_art_status ?? null),
        last_dream: isGroup ? null : (data.last_dream ?? scene_snapshot?.last_dream ?? prior.last_dream ?? null),
        spatial_activity: isGroup ? null : ("spatial_activity" in data ? data.spatial_activity : scene_snapshot?.spatial_activity ?? null),
        reality_care: isGroup ? null : (data.reality_care ?? scene_snapshot?.reality_care ?? prior.reality_care ?? null),
        connected_role_profile: data.connected_role_profile ?? prior.connected_role_profile,
        private_chat_binding: isGroup
          ? null
          : data.private_chat_binding ?? null,
        ...("avatar" in data ? this._resolveAvatarPatch(data.avatar, {
          prior, world, client, snapshot: scene_snapshot, bootstrap: true,
        }) : {}),
        tunnel: data.tunnel ?? prior.tunnel,
        brand_icon: data.brand_icon ? { ...prior.brand_icon, ...data.brand_icon } : prior.brand_icon,
        ...(cachedBrand && data.brand_icon?.custom ? { resolvedBrandIconSrc: cachedBrand, brandIconState: "custom" } : {}),
        ...(isGroup
          ? { scene_art: null, resolvedSceneArtSrc: "" }
          : this._resolveSceneArtPatch(data.scene_art ?? scene_snapshot?.scene_art ?? null, {
              isDashboardHost: dashboard(),
              prev: prior.scene_art,
              prevSrc: prior.resolvedSceneArtSrc,
              prevPlace: previous.scene_snapshot?.place_id,
              nextPlace: scene_snapshot?.place_id,
              scopeChanged: changed,
            })),
        art_jobs: isGroup ? [] : data.art_jobs || [],
        capabilities:
          data.capabilities && typeof data.capabilities === "object"
            ? { ...prior.capabilities, ...data.capabilities }
            : prior.capabilities,
        ...(isGroup ? { resolvedUserAvatarSrc: "" } :
          userAvatarPatch(data, prior.user_avatar, config, world?.role_id, dashboard(), client)),
        ui_prefs,
        memory_capsules: !isGroup && Array.isArray(data.memory_capsules) ? data.memory_capsules : [],
        inspectedMemories: [],
        ...(isGroup
          ? { album_entries: [], albumLoaded: false, unified_photos: [] }
          : Array.isArray(data.album_entries)
          ? { album_entries: data.album_entries, albumLoaded: true }
          : Array.isArray(data.album)
          ? { album_entries: data.album, albumLoaded: true }
          : {}),
        mapLayerMode: nextLayerMode,
        mapSubView: nextSubView,
        activeIndoorSpaceId: keepView ? previous.activeIndoorSpaceId : activeIndoorSpaceId,
        activeIndoorFloorId: keepView ? previous.activeIndoorFloorId : scene_snapshot?.floor_id || null,
        selectedRoomId: scene_snapshot?.room_id || presence?.room_id || prior.selectedRoomId,
        inspectedRoomId: prior.inspectedRoomId || scene_snapshot?.room_id || presence?.room_id || null,
        chatMessages: isGroup ? [] : recentMessages,
        welcome_needed: Boolean(!isGroup && data.welcome_needed),
        isLoading: false,
      },
      "bootstrap"
    );
    return true;
  }

  applyLivePatch(data, reason = "live") {
    if (!this.accepts(data)) return false;
    const isGroup = this._state.scope === "group";
    if (isGroup && reason === "user_device_update") return;
    const patch = {};
    for (const key of ["revision", "server_boot_id", "latest_sse_seq", "world_revision", "role_activities", "companion_permissions", "bridge_tier", "linkage_status", "linkage_diagnostics", "weather_diagnostics"]) {
      if (key in data && !(isGroup && ["role_activities", "companion_permissions", "bridge_tier", "linkage_status", "linkage_diagnostics", "weather_diagnostics"].includes(key))) patch[key] = data[key];
    }
    if (Array.isArray(data.edges)) patch.edges = data.edges;
    if (Array.isArray(data.worlds)) patch.worlds = data.worlds;
    if (data.presence) {
      let nextP = isGroup
        ? { ...data.presence, co_present: false, presence_mode: "observing" }
        : data.presence;
      const prevP = this._state.presence;
      const prevTr = prevP?.transit || this._state.scene_snapshot?.transit;
      if (prevP && !("transit" in nextP)) {
        nextP = { ...prevP, ...nextP };
      } else if (nextP.transit && prevTr && !nextP.transit.waypoints && prevTr.waypoints &&
                 prevTr.edge_id === nextP.transit.edge_id && prevTr.journey_id === nextP.transit.journey_id) {
        nextP = { ...nextP, transit: { ...prevTr, ...nextP.transit } };
      }
      patch.presence = nextP;
    }
    if (data.scene_snapshot) {
      const nextSnap = isGroup
        ? sanitizeSnapshotForGroup(data.scene_snapshot)
        : data.scene_snapshot;
      if (nextSnap.place_id !== this._state.scene_snapshot?.place_id || nextSnap.room_id !== this._state.scene_snapshot?.room_id) {
        patch.memory_capsules = patch.inspectedMemories = [];
      }
      patch.scene_snapshot = nextSnap;
      if (isGroup) {
        patch.user_live_context = null;
        patch.user_home = null;
      } else if ("user_live_context" in nextSnap) {
        patch.user_live_context = nextSnap.user_live_context ?? null;
      }
      if (!isGroup && Array.isArray(nextSnap.recent_messages)) {
        patch.chatMessages = nextSnap.recent_messages;
      }
      const viewingLayout = this._state.activeView === "indoor" || this._state.workshopOpen;
      if (!viewingLayout && nextSnap.indoor_space_id) {
        patch.activeIndoorSpaceId = nextSnap.indoor_space_id;
      }
      if (nextSnap.room_id) {
        patch.selectedRoomId = nextSnap.room_id;
      }
      if (!viewingLayout && nextSnap.floor_id) {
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
      const { transit: mergedTransit, point } = mergeTransitDelta(prevSnap, data.presence || {}, tp);
      if (tp || patch.presence) {
        patch.presence = {
          ...(patch.presence || this._state.presence), transit: mergedTransit,
          ...(point ? { current_lat: point.lat, current_lng: point.lng } : {}),
        };
      }
      const nextStatus = tp?.status || p.state || prevSnap.status;
      const mergedSnap = {
        ...prevSnap,
        latitude: point?.lat ?? null,
        longitude: point?.lng ?? null,
        status: isGroup && nextStatus === "co_present" ? "staying" : nextStatus,
        ...(p.activity !== undefined ? { activity: p.activity } : {}),
        ...(p.status_line !== undefined ? { status_line: p.status_line } : {}),
        ...(p.room_id !== undefined ? { room_id: p.room_id } : {}),
        ...(p.queued_next_place_id !== undefined ? { queued_next_place_id: p.queued_next_place_id } : {}),
        ...(p.queue_revision !== undefined ? { queue_revision: p.queue_revision } : {}),
        ...(p.pending_arrival_prompt !== undefined ? { pending_arrival_prompt: p.pending_arrival_prompt } : {}),
        ...(mergedTransit !== undefined ? { transit: mergedTransit } : {}),
        ...(typeof p.co_present === "boolean" ? { co_present: isGroup ? false : p.co_present } : {}),
      };
      patch.scene_snapshot = isGroup ? sanitizeSnapshotForGroup(mergedSnap) : mergedSnap;
    }
    if (!isGroup && "user_live_context" in data) {
      patch.user_live_context = data.user_live_context ?? null;
    }
    if (!isGroup && "user_home" in data) {
      patch.user_home = data.user_home;
    }
    if (isGroup) {
      patch.user_live_context = null;
      patch.user_home = null;
      patch.story_arc = null;
      patch.dual_city_resonance = null;
      patch.step_fog = null;
      patch.unclaimed_legacy_footprints = null;
      patch.scene_auto_art_status = null;
    } else {
      if ("story_arc" in data) patch.story_arc = data.story_arc;
      if ("dual_city_resonance" in data) patch.dual_city_resonance = data.dual_city_resonance;
      if ("step_fog" in data) patch.step_fog = data.step_fog;
      if ("unclaimed_legacy_footprints" in data) patch.unclaimed_legacy_footprints = data.unclaimed_legacy_footprints;
      if ("scene_auto_art_status" in data) patch.scene_auto_art_status = data.scene_auto_art_status;
    }
    if (Array.isArray(data.wishlist)) {
      patch.wishlist = isGroup ? [] : data.wishlist;
    }
    if (data.engine_status) patch.engine_status = { ...this._state.engine_status, ...data.engine_status };
    if (data.quota) patch.quota = { ...this._state.quota, ...data.quota };
    if (data.timeline !== undefined && data.timeline !== null) patch.timeline = normalizeTimelinePayload(data.timeline, this._state.timeline);
    if (data.config) {
      patch.config = { ...this._state.config, ...data.config };
      if (reason === "settings_update" && ("ui_theme" in data.config || "ui_theme_configured" in data.config)) {
        patch.initialTheme = null;
      }
    }
    if (data.brand_icon && typeof data.brand_icon === "object") patch.brand_icon = { ...this._state.brand_icon, ...data.brand_icon };
    const nextSnapPlace = patch.scene_snapshot?.place_id ?? this._state.scene_snapshot?.place_id;
    const placeMoved = Boolean(patch.scene_snapshot && patch.scene_snapshot.place_id !== this._state.scene_snapshot?.place_id);
    if (isGroup) {
      patch.scene_art = null;
      patch.resolvedSceneArtSrc = "";
    } else if ("scene_art" in data) {
      Object.assign(patch, this._resolveSceneArtPatch(data.scene_art, { prevPlace: this._state.scene_snapshot?.place_id, nextPlace: nextSnapPlace }));
    } else if (data.scene_snapshot && "scene_art" in data.scene_snapshot) {
      Object.assign(patch, this._resolveSceneArtPatch(data.scene_snapshot.scene_art, { prevPlace: this._state.scene_snapshot?.place_id, nextPlace: nextSnapPlace }));
    } else if (placeMoved) {
      patch.scene_art = null;
      patch.resolvedSceneArtSrc = "";
    }
    if (data.capabilities && typeof data.capabilities === "object") patch.capabilities = { ...this._state.capabilities, ...data.capabilities };
    if (typeof data.companion_connected === "boolean") patch.companion_connected = data.companion_connected;
    if ("daily_outfit" in data) patch.daily_outfit = data.daily_outfit ?? null;
    if ("body_clock" in data) patch.body_clock = data.body_clock ?? null;
    if (isGroup) patch.cottage_room_sync = null;
    else if ("cottage_room_sync" in data) patch.cottage_room_sync = data.cottage_room_sync ?? null;
    if (!isGroup && "last_dream" in data) patch.last_dream = data.last_dream ?? null;
    if (!isGroup && "spatial_activity" in data) {
      patch.spatial_activity = data.spatial_activity ?? null;
      const baseSnap = patch.scene_snapshot || this._state.scene_snapshot;
      if (baseSnap && typeof baseSnap === "object") {
        patch.scene_snapshot = { ...baseSnap, spatial_activity: data.spatial_activity ?? null };
      }
    }
    if (!isGroup && "reality_care" in data) {
      patch.reality_care = data.reality_care ?? null;
      const baseSnap = patch.scene_snapshot || this._state.scene_snapshot;
      if (baseSnap && typeof baseSnap === "object") {
        patch.scene_snapshot = { ...baseSnap, reality_care: data.reality_care ?? null };
      }
    }
    if (!isGroup && "private_chat_binding" in data) {
      patch.private_chat_binding = data.private_chat_binding;
    }
    if (data.world && typeof data.world === "object") {
      patch.world = { ...(this._state.world || {}), ...data.world };
    }
    if (!isGroup && Array.isArray(data.indoor_spaces)) {
      const current = new Map(this._state.indoor_spaces.map(space => [space.space_id, space]));
      patch.indoor_spaces = data.indoor_spaces.map(space => {
        const known = current.get(space.space_id);
        return known && known.layout_rev > space.layout_rev ? known : space;
      });
    } else if (!isGroup && data.indoor_space && typeof data.indoor_space === "object") {
      const list = this._state.indoor_spaces || [];
      const exists = list.some((s) => s.space_id === data.indoor_space.space_id);
      patch.indoor_spaces = exists
        ? list.map(s => s.space_id === data.indoor_space.space_id && !(s.layout_rev > data.indoor_space.layout_rev) ? data.indoor_space : s)
        : [data.indoor_space, ...list];
    }
    if (Array.isArray(data.places)) {
      patch.places = data.places;
      if (this._state.selectedPlaceId && !data.places.some(place => place.place_id === this._state.selectedPlaceId)) {
        patch.selectedPlaceId = null;
      }
    }
    if ("avatar" in data) {
      Object.assign(patch, this._resolveAvatarPatch(data.avatar, { snapshot: patch.scene_snapshot || this._state.scene_snapshot }));
    }
    if (!isGroup && ("user_avatar_mode" in data || "user_avatar_url" in data || "user_avatar" in data || data.config?.user_avatar_mode)) {
      Object.assign(patch, userAvatarPatch(data, this._state.user_avatar, patch.config || this._state.config,
        this.target.role_id, dashboard(), this._state.client_scope || ""));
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
      const prefs = patch.ui_prefs = mergeUiPrefs(this._state.ui_prefs, data.ui_prefs);
      mirrorHints(prefs);
      patch.config = { ...(patch.config || this._state.config), route_line_mode: prefs.route_line_mode };
      if (prefs.map_layer_mode && "map_layer_mode" in data.ui_prefs) {
        patch.mapLayerMode = patch.config.map_layer_mode = prefs.map_layer_mode;
      }
    }
    this.set(patch, reason);
    return true;
  }

  // ==================== 单一真相源选择器 ====================

  getTheme() { return displayTheme(this._state); }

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
    const { indoor_spaces, activeIndoorSpaceId, scene_snapshot } = this._state;
    const find = (id) => id && indoor_spaces.find(s => s.space_id === id);
    return find(activeIndoorSpaceId) || find(scene_snapshot?.indoor_space_id)
      || find(this.getCurrentPlace()?.indoor_space_id) || indoor_spaces[0] || null;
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
