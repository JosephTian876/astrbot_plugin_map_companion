/** 陪伴地图 · 生态融合桥接与空间 UX 模块 (6 套主题同源 / 回到小屋 / 昨夜梦境 / 共处状态 / 记忆星图双向深链) */

import {
  COTTAGE_PAGE_NAME, COTTAGE_PLUGIN_NAME, COTTAGE_PLUGIN_VIEW_HASH,
  DEFAULT_PENDING_MAP_INTENT_TTL_MS, MEMORY_PAGE_NAME, MEMORY_PLUGIN_NAME,
  MEMORY_PLUGIN_VIEW_HASH, PENDING_MAP_INTENT_KEY, buildCottageDashboardUrl,
  buildMemoryDashboardUrl, buildMemoryGalaxyQuery, buildMemoryGalaxyQueryObject, clearPendingMapIntent,
  consumePendingMapIntent, computeDreamCardLayoutMetrics, createDreamCardLayoutManager,
  dispatchMemoryGalaxyJump, dispatchThreeContextNavigation,
  isAllowedMessageOrigin, openCottageQuickJumpPopover, openQuickJumpPopover,
  parseMapDeepLink, playThemeCrossfadeVeil, readPendingMapIntent,
  readPluginViewContextQuery, registerSafeStorageAdapter, resolveDashboardBaseUrl, resolveDashboardOrigin,
  resolvePluginViewBridge, resolveSafeParentOrigin,
} from "./ecosystem-nav-helpers.js";

export {
  COTTAGE_PAGE_NAME, COTTAGE_PLUGIN_NAME, COTTAGE_PLUGIN_VIEW_HASH,
  DEFAULT_PENDING_MAP_INTENT_TTL_MS, MEMORY_PAGE_NAME, MEMORY_PLUGIN_NAME,
  MEMORY_PLUGIN_VIEW_HASH, PENDING_MAP_INTENT_KEY, buildCottageDashboardUrl,
  buildMemoryDashboardUrl, buildMemoryGalaxyQuery, buildMemoryGalaxyQueryObject, clearPendingMapIntent,
  computeDreamCardLayoutMetrics, consumePendingMapIntent, openCottageQuickJumpPopover, openQuickJumpPopover,
  parseMapDeepLink, playThemeCrossfadeVeil, readPendingMapIntent, readPluginViewContextQuery,
  registerSafeStorageAdapter, resolveDashboardBaseUrl, resolveDashboardOrigin, resolveSafeParentOrigin,
};

export const CANONICAL_THEMES = Object.freeze([
  Object.freeze({ id: "dawn", label: "晨雾", note: "纸页细线与衬线标题，安静柔和", mode: "light", tileTheme: "muji_paper" }),
  Object.freeze({ id: "courtyard", label: "庭院", note: "窗格纹理与轻圆角，清爽通透", mode: "light", tileTheme: "courtyard_sage" }),
  Object.freeze({ id: "dusk", label: "暮色", note: "陶土斜纹与暖橙余晖，温暖利落", mode: "light", tileTheme: "dusk_amber" }),
  Object.freeze({ id: "night", label: "夜读", note: "墨色书页与月白经纬，低照度舒适", mode: "dark", tileTheme: "starlight_blueprint" }),
  Object.freeze({ id: "walnut", label: "深林", note: "胡桃木纹与苔绿深调，沉稳耐看", mode: "dark", tileTheme: "starlight_blueprint" }),
  Object.freeze({ id: "contrast", label: "高对比", note: "纯白高反差与醒目焦点，清晰易读", mode: "light", tileTheme: "muji_paper" }),
]);

export const CANONICAL_THEME_IDS = Object.freeze(CANONICAL_THEMES.map((t) => t.id));
const CANONICAL_SET = new Set(CANONICAL_THEME_IDS);

export const THEME_LEGACY_ALIASES = Object.freeze({
  muji_paper: "dawn", warm_cream: "dawn", light: "dawn", mist: "dawn", classical_copper: "dawn",
  courtyard_sage: "courtyard", moss_courtyard: "courtyard", grove: "courtyard",
  dusk_amber: "dusk", amber_dusk: "dusk", coral: "dusk",
  starlight_blueprint: "night", midnight_ink: "night", dark: "night",
  walnut_study: "walnut", high_contrast: "contrast", hc: "contrast",
});

const LEGACY_TILE_SET = new Set(["muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"]);
const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export function resolveCanonicalTheme(raw, fallback = "dawn") {
  const clean = String(raw || "").trim().toLowerCase();
  if (!clean) return CANONICAL_SET.has(fallback) ? fallback : "dawn";
  if (CANONICAL_SET.has(clean)) return clean;
  if (THEME_LEGACY_ALIASES[clean]) return THEME_LEGACY_ALIASES[clean];
  if (clean.endsWith("_copper")) return "dawn";
  return CANONICAL_SET.has(fallback) ? fallback : "dawn";
}

export function resolveTileStyleTheme(themeId) {
  const clean = String(themeId || "").trim().toLowerCase();
  if (LEGACY_TILE_SET.has(clean)) return clean;
  const canonical = resolveCanonicalTheme(clean);
  return CANONICAL_THEMES.find((t) => t.id === canonical)?.tileTheme || "muji_paper";
}

export function isDarkTheme(themeId) {
  const canonical = resolveCanonicalTheme(themeId);
  return canonical === "night" || canonical === "walnut";
}

export function getThemeLabel(themeId) {
  const canonical = resolveCanonicalTheme(themeId);
  return CANONICAL_THEMES.find((t) => t.id === canonical)?.label || canonical;
}

export function resolveKnownThemeOrNull(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  return clean && (CANONICAL_SET.has(clean) || THEME_LEGACY_ALIASES[clean]) ? resolveCanonicalTheme(clean) : null;
}

export function followsCottage(config) {
  return ["auto_follow_cottage", "auto", "follow_cottage"].includes(
    String(config?.ui_theme_configured || config?.ui_theme || "").trim().toLowerCase()
  );
}

export function displayTheme(state, locked = globalThis.window?.__MC_ANDROID_LOCKED_THEME__) {
  const config = state?.config || {};
  const fixed = resolveKnownThemeOrNull(config.ui_theme_configured);
  const cottage = state?.liveCottageTheme || state?.companion_snapshot?.ui_theme ||
    config.cottage_ui_theme || state?.scene_snapshot?.ui_theme;
  return resolveCanonicalTheme(locked || state?.initialTheme ||
    (followsCottage(config) ? cottage : fixed) || config.ui_theme || state?.world?.theme_id);
}

const POLARITY_THEMES = new Set(["light", "dark"]);
export function readThemeFromSearchInfo(search = "") {
  try {
    const raw = String(new URLSearchParams(String(search || "")).get("theme") || "").trim().toLowerCase();
    const theme = resolveKnownThemeOrNull(raw);
    return { raw, theme, generic: Boolean(theme && POLARITY_THEMES.has(raw)) };
  } catch (_) { return { raw: "", theme: null, generic: false }; }
}
export function readThemeFromSearch(search = "") { return readThemeFromSearchInfo(search).theme; }
export function resolveBootstrapUrlTheme(search = "", config = {}, cottageTheme = "") {
  const info = readThemeFromSearchInfo(search);
  if (!info.theme) return null;
  if (!info.generic) return info.theme;
  const cottage = resolveKnownThemeOrNull(cottageTheme);
  if (followsCottage(config) && cottage) return info.raw === "light" || isDarkTheme(cottage) === (info.raw === "dark") ? null : info.theme;
  const fixed = resolveKnownThemeOrNull(config?.ui_theme_configured);
  if (fixed && info.raw === "light" && !isDarkTheme(fixed)) return null;
  return info.theme;
}
function rawThemeFromMessage(data) {
  if (!data || typeof data !== "object") return "";
  const type = String(data.type || "").trim();
  if (type === "companion:theme-changed" || type === "companion:theme-change" || type === "cottage:theme-change" || data.channel === "companion-extension") {
    const c = data.theme ?? data.theme_id ?? data.value ?? data.detail?.theme;
    return c !== undefined ? String(c || "").trim().toLowerCase() : "";
  }
  if (data.channel === "companion-workspace") {
    if (data.kind === "theme") return String(data.theme || "").trim().toLowerCase();
    if (data.kind === "appearance") return String(data.appearance?.theme ?? (data.name === "theme" ? data.value : "") ?? "").trim().toLowerCase();
  }
  return "";
}
export function extractThemeFromMessage(data) {
  const raw = rawThemeFromMessage(data);
  return raw ? resolveKnownThemeOrNull(raw) : null;
}

export function broadcastThemeChange(
  themeId,
  { state = {}, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const canonical = resolveCanonicalTheme(themeId);
  const payload = {
    type: "companion:theme-changed",
    channel: "companion-extension",
    source: "map_companion",
    theme: canonical,
    scheme: isDarkTheme(canonical) ? "dark" : "light",
  };
  if (win?.parent && win.parent !== win && typeof win.parent.postMessage === "function") {
    const targetOrigin = resolveSafeParentOrigin(state, { win, doc });
    try {
      win.parent.postMessage(payload, targetOrigin);
      return { dispatched: true, targetOrigin, payload };
    } catch (_) {}
  }
  return { dispatched: false, payload };
}

// ==================== 「回到小屋」空间导航 (3-Context) ====================

export function isCottageReturnVisible(state = {}, { win = typeof window !== "undefined" ? window : null } = {}) {
  return Boolean(win?.AstrBotPluginView || (win && win.parent && win.parent !== win) || state?.companion_connected);
}

export function buildNavigateCottagePayload(state = {}) {
  const snap = state?.scene_snapshot || {};
  return {
    type: "companion:navigate-cottage",
    source: "map_companion",
    space_id: String(state?.activeIndoorSpaceId || snap.indoor_space_id || "").trim(),
    place_id: String(state?.selectedPlaceId || snap.place_id || "").trim(),
  };
}

export function navigateToCottage(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, onToast = null, ackTimeoutMs = 650 } = {}
) {
  const payload = buildNavigateCottagePayload(state);
  const fullUrl = buildCottageDashboardUrl(state, { win, doc });
  return dispatchThreeContextNavigation({
    pluginName: COTTAGE_PLUGIN_NAME, pageName: COTTAGE_PAGE_NAME, hashUrl: COTTAGE_PLUGIN_VIEW_HASH, fullUrl, payload,
    ackTypes: ["companion:navigate-cottage-ack", "cottage:navigate-ack"],
    state, win, doc, onToast, ackTimeoutMs,
    popoverMeta: { id: "mc-cottage-jump-popover", title: "🏡 前往陪伴小屋", ariaLabel: "前往陪伴小屋快捷入口", inputLabel: "陪伴小屋地址", copiedToast: "已复制陪伴小屋直达地址" },
    openedToast: "已在独立地图窗口为您打开陪伴小屋主页。",
    blockedToast: "当前处于独立地图窗口；已为您展示陪伴小屋直达链接。",
    fallbackToast: fullUrl ? `当前处于独立地图窗口；可通过 ${fullUrl} 打开陪伴小屋主页。` : "当前处于独立地图窗口；请在设置中配置 companion_dashboard_url。",
  });
}

// ==================== 晨间卧室「昨夜梦境」结构化暖纸卡 ====================

export function extractLastDream(state = {}) {
  if (!state || typeof state !== "object" || state.scope === "group") return null;
  const raw = state.last_dream || state.scene_snapshot?.last_dream || state.companion_snapshot?.last_dream || null;
  if (!raw || typeof raw !== "object") return null;
  const title = String(raw.title || raw.dream_title || "").trim();
  const summary = String(raw.summary || raw.content || raw.excerpt || "").trim();
  const mood = String(raw.mood || raw.mood_label || "").trim();
  const date = String(raw.date || raw.dream_date || raw.created_at || "").trim().slice(0, 10);
  if (!title && !summary) return null;
  return { title: title || "昨夜轻梦", summary, mood, date };
}

export function isBedroomRoom(room) {
  if (!room || typeof room !== "object") return false;
  const kind = String(room.room_type || room.type || room.kind || room.role || "").trim().toLowerCase();
  if (kind === "bedroom" || kind === "master_bedroom" || kind === "guest_bedroom") return true;
  const id = String(room.room_id || "").trim().toLowerCase();
  return id === "bedroom" || id.startsWith("bedroom_") || id.endsWith("_bedroom");
}

function findRoomsInSpace(space) {
  if (!space || typeof space !== "object") return [];
  if (Array.isArray(space.floors) && space.floors.length) return space.floors.flatMap((fl) => (Array.isArray(fl?.rooms) ? fl.rooms : []));
  return Array.isArray(space.rooms) ? space.rooms : [];
}
export function shouldShowLastDreamCard(state = {}, { activeSpace = null, focusedRoomId = null } = {}) {
  if (!extractLastDream(state) || state?.activeView !== "indoor") return false;
  const rooms = findRoomsInSpace(activeSpace);
  if (!rooms.some(isBedroomRoom)) return false;
  const targetRoomId = String(focusedRoomId || state?.inspectedRoomId || "").trim();
  if (targetRoomId && rooms.length) {
    const matched = rooms.find((r) => r && r.room_id === targetRoomId);
    if (matched && (matched.room_type || matched.type || matched.kind || matched.role) && !isBedroomRoom(matched)) return false;
  }
  return true;
}

export function renderLastDreamCard(hostEl, state = {}, { activeSpace = null, collapsed = false, onToggle = null } = {}) {
  if (!hostEl || typeof document === "undefined") return null;
  let card = hostEl.querySelector?.("#indoor-last-dream-card") || document.getElementById("indoor-last-dream-card");
  const dream = extractLastDream(state);
  if (!shouldShowLastDreamCard(state, { activeSpace }) || !dream) {
    if (card) card.hidden = true;
    return card || null;
  }
  if (!card) {
    card = document.createElement("section");
    card.id = "indoor-last-dream-card";
    card.className = "mc-dream-card";
    card.setAttribute("aria-label", "昨夜梦境");
    hostEl.appendChild(card);
  }
  card.hidden = false;
  card.classList.toggle("is-collapsed", Boolean(collapsed));
  const sig = `${dream.title}|${dream.summary}|${dream.mood}|${dream.date}|${collapsed ? "1" : "0"}`;
  if (card.dataset.dreamSig === sig) return card;
  card.dataset.dreamSig = sig;
  card.innerHTML = `<div class="mc-dream-head"><div class="mc-dream-head-left"><span class="mc-dream-kicker">☾ 昨夜梦境</span>${dream.date ? `<span class="mc-dream-date">${esc(dream.date)}</span>` : ""}${dream.mood ? `<span class="mc-badge mc-badge-accent mc-dream-mood" title="${esc(dream.mood)}">${esc(dream.mood)}</span>` : ""}</div><button type="button" class="mc-dream-toggle" id="btn-dream-card-toggle" aria-expanded="${String(!collapsed)}" title="${collapsed ? "展开昨夜梦境" : "收起昨夜梦境"}">${collapsed ? "展开" : "收起"}</button></div><div class="mc-dream-body"${collapsed ? " hidden" : ""}><div class="mc-dream-title">${esc(dream.title)}</div>${dream.summary ? `<p class="mc-dream-summary">${esc(dream.summary)}</p>` : ""}</div>`;
  card.querySelector("#btn-dream-card-toggle")?.addEventListener("click", () => onToggle?.());
  return card;
}

// ==================== 原生扩展共处状态胶囊（纯结构化字段，零关键词匹配） ====================

const SOURCE_DEFAULTS = Object.freeze({
  together: { label: "正在一起看", location: "客厅沙发", tone: "accent" },
  game: { label: "对弈中", location: "茶几棋桌", tone: "warn" },
  live: { label: "桌面互动中", location: "", tone: "accent" },
  reality: { label: "同城共处中", location: "", tone: "ok" },
});

export function resolveSpatialActivityPill(state = {}) {
  if (!state || typeof state !== "object" || state.scope === "group") return null;
  const snap = state.scene_snapshot || {};
  const act = snap.spatial_activity || state.spatial_activity || snap.presence_interaction || state.presence_interaction || null;
  if (act && typeof act === "object" && act.active !== false) {
    const source = String(act.source || act.extension || "").trim().toLowerCase();
    const kind = String(act.kind || act.activity_type || "").trim().toLowerCase();
    const customLabel = String(act.label || "").trim();
    const loc = String(act.furniture_label || act.room_name || "").trim();
    const defaults = SOURCE_DEFAULTS[source] || null;
    let head = customLabel;
    if (!head && source === "together") head = kind === "voice_call" || kind === "call" ? "语音通话中" : defaults.label;
    else if (!head && source === "game") head = act.game_name ? `对弈中 · ${String(act.game_name).trim()}` : defaults.label;
    else if (!head && defaults) head = defaults.label;
    if (head) {
      const spot = loc || (customLabel ? "" : defaults?.location || "");
      const text = spot && !head.includes(spot) ? `${head} · ${spot}` : head;
      const deltaTip = String(act.weather_delta_label || "").trim();
      return {
        source: source || "custom", text, tooltip: deltaTip ? `${text}（${deltaTip}）` : text,
        tone: defaults?.tone || "accent", roomId: String(act.room_id || "").trim(),
        placeId: String(act.place_id || snap.place_id || "").trim(),
        coPresent: Boolean(act.co_present ?? snap.co_present ?? true),
      };
    }
  }
  const reality = snap.reality_care || state.reality_care || snap.weather_delta || state.weather_delta || null;
  if (snap.same_city === true || reality?.same_city === true) {
    let deltaLabel = String(reality?.delta_label || reality?.label || "").trim();
    if (!deltaLabel && typeof reality?.delta_temperature_c === "number" && Number.isFinite(reality.delta_temperature_c) && Math.abs(reality.delta_temperature_c) >= 0.5) {
      deltaLabel = `温差 ${reality.delta_temperature_c > 0 ? "+" : ""}${reality.delta_temperature_c.toFixed(1)}°C`;
    }
    const text = deltaLabel ? `同城共处中 · ${deltaLabel}` : "同城共处中";
    return {
      source: "reality", text, tooltip: String(reality?.care_tip || text), tone: "ok",
      roomId: String(snap.room_id || "").trim(), placeId: String(snap.place_id || "").trim(), coPresent: true,
    };
  }
  return null;
}

export function renderSpatialActivityPill(pillEl, state = {}, { onActivate = null } = {}) {
  if (!pillEl) return null;
  const info = resolveSpatialActivityPill(state);
  if (!info) { pillEl.hidden = true; pillEl.removeAttribute("data-activity-source"); return null; }
  pillEl.hidden = false; pillEl.dataset.activitySource = info.source; pillEl.dataset.activityTone = info.tone; pillEl.title = info.tooltip;
  const textNode = pillEl.querySelector?.("#topbar-spatial-activity-text") || pillEl;
  if (textNode.textContent !== info.text) textNode.textContent = info.text;
  if (onActivate && !pillEl._mcSpatialClickBound) {
    pillEl._mcSpatialClickBound = true;
    pillEl.addEventListener("click", () => { const latest = resolveSpatialActivityPill(pillEl._mcLatestState || state); if (latest) onActivate(latest); });
  }
  pillEl._mcLatestState = state;
  return info;
}
export function navigateToMemoryGalaxy(
  { geo_place_id = "", place_name = "", memory_id = "", world_id = "" } = {},
  { state = {}, apiClient = null, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, onToast = null, ackTimeoutMs = 650 } = {}
) {
  return dispatchMemoryGalaxyJump({
    geo_place_id: String(geo_place_id || "").trim(), place_name: String(place_name || "").trim(),
    memory_id: String(memory_id || "").trim(), world_id: String(world_id || "").trim(),
  }, { state, apiClient, win, doc, onToast, ackTimeoutMs });
}

export async function executeMapDeepLink(target, { app, store, apiClient } = {}) {
  if (!target || !target.hasTarget || !store) return { applied: false };
  const result = { applied: false, worldSwitched: false, placeFocused: false, roomFocused: false, memoryOpened: false };
  if (target.worldId && store.state?.world?.world_id !== target.worldId) {
    if (!apiClient?.bootstrap) return { ...result, worldUnavailable: true };
    try {
      const fresh = await apiClient.bootstrap({ world_id: target.worldId, scope: store.state.scope });
      if (!fresh || (fresh.world?.world_id && fresh.world.world_id !== target.worldId)) return { ...result, worldUnavailable: true };
      store.applyBootstrap?.(fresh); result.worldSwitched = true; result.applied = true;
    } catch (_) { return { ...result, worldUnavailable: true }; }
  }
  const places = store.state?.places || [];
  const normName = String(target.placeName || "").trim().toLowerCase();
  const matchedPlace = (target.placeId
    ? places.find((p) => p && (p.place_id === target.placeId || p.name === target.placeId))
    : null)
    || (normName
      ? places.find((p) => p && (String(p.name || "").trim().toLowerCase() === normName || String(p.name || "").trim().toLowerCase().includes(normName)))
      : null);
  if (matchedPlace) {
    if (typeof app?.focusPlaceById === "function") app.focusPlaceById(matchedPlace.place_id);
    else store.set({ activeView: "map", selectedPlaceId: matchedPlace.place_id }, "deeplink_place");
    result.placeFocused = true;
    result.applied = true;
  }
  if (target.roomId) {
    const spaces = store.state?.indoor_spaces || [];
    const targetSpace = spaces.find((sp) => findRoomsInSpace(sp).some((r) => r && r.room_id === target.roomId))
      || (matchedPlace && store.getIndoorSpaceForPlace?.(matchedPlace.place_id)) || spaces[0] || null;
    if (targetSpace) {
      store.set({ activeView: "indoor", activeIndoorSpaceId: targetSpace.space_id, inspectedRoomId: target.roomId, selectedRoomId: target.roomId }, "deeplink_room");
      app?.indoorStudio?.syncState?.(store.state, "deeplink_room");
      app?.indoorStudio?.stage?.focusRoom?.(target.roomId);
      result.roomFocused = true;
      result.applied = true;
    }
  } else if (target.view) {
    if (typeof app?.switchView === "function") app.switchView(target.view);
    else store.set({ activeView: target.view }, "deeplink_view");
    result.applied = true;
  }
  if (target.memoryId) {
    const allMems = [...(store.state?.memory_capsules || []), ...(store.state?.place_memories || [])];
    const matchedMem = allMems.find((m) => m && (m.memory_id === target.memoryId || m.id === target.memoryId));
    store.set({ highlightedMemoryId: target.memoryId }, "deeplink_memory");
    if (matchedMem && typeof app?.memoryModal?.open === "function") app.memoryModal.open(matchedMem);
    if (typeof document !== "undefined") {
      document.querySelectorAll(".mc-memory-card").forEach((el) => {
        el.classList.toggle("is-deeplink-highlight", el.dataset.memoryId === target.memoryId);
      });
    }
    result.memoryOpened = Boolean(matchedMem);
    result.applied = true;
  }
  if (target.configPath) {
    const gs = typeof app?.ensureGlobalSearch === "function" ? await app.ensureGlobalSearch() : app?.globalSearch;
    const cfg = await gs?.jumpToConfigPath?.(target.configPath);
    result.configPath = target.configPath;
    result.configPathFocused = Boolean(cfg?.matched);
    if (cfg?.matched) result.applied = true;
  }
  return result;
}

// ==================== 生态桥接运行时控制器 ====================

export class EcosystemBridgeController {
  constructor(app, { store, apiClient, win = typeof window !== "undefined" ? window : null } = {}) {
    this.app = app; this.store = store; this.apiClient = apiClient; this.win = win;
    this._dreamCollapsed = false; this._mounted = false; this._urlThemeLocked = false; this._appliedSnapshotTheme = "";
    this._contextUnsub = null; this._lastDeepLinkSig = ""; this._lastDeepLinkAt = 0; this._dreamLayout = null;
  }

  _dispatchDeepLinkDedup(deepLink) {
    if (!deepLink || !deepLink.hasTarget) return Promise.resolve({ applied: false });
    const sig = `${deepLink.worldId || ""}|${deepLink.placeId || ""}|${deepLink.placeName || ""}|${deepLink.roomId || ""}|${deepLink.memoryId || ""}|${deepLink.view || ""}|${deepLink.configPath || ""}`;
    const now = Date.now();
    if (sig && sig === this._lastDeepLinkSig && (now - this._lastDeepLinkAt) < 800) {
      return Promise.resolve({ applied: false, deduplicated: true });
    }
    this._lastDeepLinkSig = sig;
    this._lastDeepLinkAt = now;
    return executeMapDeepLink(deepLink, { app: this.app, store: this.store, apiClient: this.apiClient });
  }

  mount() {
    if (this._mounted || !this.win) return;
    this._mounted = true;
    const urlInfo = readThemeFromSearchInfo(this.win.location?.search || "");
    if (urlInfo.theme) {
      this._urlThemeLocked = !urlInfo.generic;
      this.applySyncedTheme(urlInfo.theme, { persist: false, broadcast: false });
    }

    const receiveTheme = (theme, raw = "") => {
      if (!followsCottage(this.store?.state?.config) || this.win.__MC_ANDROID_LOCKED_THEME__) return;
      const cleanRaw = String(raw || "").trim().toLowerCase();
      if (POLARITY_THEMES.has(cleanRaw)) {
        const st = this.store?.state || {};
        const cur = resolveKnownThemeOrNull(st.liveCottageTheme || st.companion_snapshot?.ui_theme || st.config?.cottage_ui_theme || st.scene_snapshot?.ui_theme);
        if (cur && (cleanRaw === "light" || isDarkTheme(cur) === (cleanRaw === "dark"))) return;
      }
      this._urlThemeLocked = false;
      this.store.set({ liveCottageTheme: theme, initialTheme: null }, "cottage_theme");
    };
    this._onMessage = (event) => {
      const data = event?.data;
      if (!data || typeof data !== "object") return;
      if (typeof event?.origin === "string" && event.origin !== "") {
        if (!isAllowedMessageOrigin(event.origin, this.store?.state, { win: this.win, source: event.source })) return;
      }
      const rawTheme = rawThemeFromMessage(data);
      const incomingTheme = rawTheme ? resolveKnownThemeOrNull(rawTheme) : null;
      if (incomingTheme) {
        receiveTheme(incomingTheme, rawTheme);
        return;
      }
      const deepLink = parseMapDeepLink({ messageData: data });
      if (deepLink.hasTarget) void this._dispatchDeepLinkDedup(deepLink);
    };
    this._onThemeChangedEvent = (ev) => {
      const detail = ev?.detail;
      const rawEv = typeof detail === "string" ? detail : (detail?.theme ?? detail?.theme_id ?? detail?.value);
      const incoming = resolveKnownThemeOrNull(rawEv);
      if (!incoming) return;
      receiveTheme(incoming, rawEv);
    };
    this._onHashChange = () => {
      const deepLink = parseMapDeepLink({ hash: this.win.location?.hash || "", search: this.win.location?.search || "" });
      if (deepLink.hasTarget) void this._dispatchDeepLinkDedup(deepLink);
    };
    this.win.addEventListener("message", this._onMessage);
    this.win.addEventListener("companion:theme-changed", this._onThemeChangedEvent);
    this.win.addEventListener("hashchange", this._onHashChange);
    this._dreamLayout = createDreamCardLayoutManager({ win: this.win });
    const pluginBridge = resolvePluginViewBridge(this.win);
    if (pluginBridge && typeof pluginBridge.onContextChange === "function") {
      try {
        const unsub = pluginBridge.onContextChange((ctx) => {
          const deepLink = parseMapDeepLink({ query: ctx?.query });
          if (deepLink.hasTarget) void this._dispatchDeepLinkDedup(deepLink);
        });
        if (typeof unsub === "function") this._contextUnsub = unsub;
      } catch (_) {}
    }
    if (typeof document !== "undefined") {
      document.getElementById("btn-return-cottage")?.addEventListener("click", () => {
        navigateToCottage(this.store?.state, { win: this.win, onToast: (m, t, d) => this.app?.ui?.toast?.(m, t, d) });
      });
    }
  }

  unmount() {
    if (!this._mounted || !this.win) return;
    this._mounted = false;
    if (this._onMessage) this.win.removeEventListener("message", this._onMessage);
    if (this._onThemeChangedEvent) this.win.removeEventListener("companion:theme-changed", this._onThemeChangedEvent);
    if (this._onHashChange) this.win.removeEventListener("hashchange", this._onHashChange);
    this._dreamLayout?.destroy?.(); this._dreamLayout = null;
    if (typeof this._contextUnsub === "function") { try { this._contextUnsub(); } catch (_) {} this._contextUnsub = null; }
  }

  applySyncedTheme(themeId, { persist = false, broadcast = true, crossfade = false } = {}) {
    const canonical = resolveCanonicalTheme(themeId);
    if (typeof document !== "undefined") {
      const root = document.documentElement;
      const prevTheme = root.dataset.theme || "";
      if (crossfade && prevTheme && prevTheme !== canonical) playThemeCrossfadeVeil(prevTheme, canonical, { doc: document, win: this.win });
      root.dataset.theme = canonical;
      root.dataset.embedTheme = isDarkTheme(canonical) ? "dark" : "light";
      if (persist && root.style?.removeProperty) {
        for (const k of ["--mc-accent", "--mc-accent-solid", "--mc-accent-soft", "--mc-accent-quiet", "--mc-surface", "--mc-canvas", "--mc-text", "--mc-text-soft", "--mc-text-faint"]) root.style.removeProperty(k);
        if (root.dataset.mcOverlayActive === "true") delete root.dataset.mcPreOverlayTheme;
      }
    }
    if (persist) this.app?.updateSettingsPartial?.({ ui_theme: canonical }, { silent: true });
    if (broadcast) broadcastThemeChange(canonical, { state: this.store?.state, win: this.win });
    return canonical;
  }

  async handleInitialDeepLink(options = {}) {
    if (!this.win) return { applied: false };
    const scopeOpts = { storage: options.storage || null, nowMs: options.nowMs, ttlMs: options.ttlMs, expectedScope: this.store?.state?.scope || "", expectedRoleId: this.store?.state?.world?.role_id || "" };
    let target = parseMapDeepLink({ hash: this.win.location?.hash || "", search: this.win.location?.search || "" });
    if (!target.hasTarget) { const q = readPluginViewContextQuery(this.win); if (q) target = parseMapDeepLink({ query: q }); }
    if (target.hasTarget) {
      clearPendingMapIntent({ storage: scopeOpts.storage, expectedScope: scopeOpts.expectedScope, expectedRoleId: scopeOpts.expectedRoleId });
      return this._dispatchDeepLinkDedup(target);
    }
    const pending = readPendingMapIntent({ ...scopeOpts, consume: false });
    if (!pending) return { applied: false };
    target = parseMapDeepLink({ pendingIntent: pending });
    if (!target.hasTarget) { clearPendingMapIntent({ storage: scopeOpts.storage }); return { applied: false }; }
    const res = await this._dispatchDeepLinkDedup(target);
    if (res?.applied) clearPendingMapIntent({ storage: scopeOpts.storage, expectedScope: scopeOpts.expectedScope, expectedRoleId: scopeOpts.expectedRoleId });
    return res;
  }

  syncState(state = this.store?.state) {
    if (typeof document === "undefined" || !state) return;
    if (!this._urlThemeLocked) {
      const theme = displayTheme(state, this.win?.__MC_ANDROID_LOCKED_THEME__);
      const docDs = document.documentElement?.dataset;
      if (docDs?.mcOverlayActive === "true") docDs.mcPreOverlayTheme = theme;
      else if (theme !== docDs?.theme) this.applySyncedTheme(theme, { persist: false, broadcast: false });
    }
    const showReturn = isCottageReturnVisible(state, { win: this.win });
    const topBtn = document.getElementById("btn-return-cottage");
    if (topBtn) topBtn.hidden = !showReturn;
    this._syncIndoorReturnButton(state, showReturn);
    const pillEl = document.getElementById("topbar-spatial-activity-pill");
    if (pillEl) renderSpatialActivityPill(pillEl, state, {
      onActivate: (info) => info.roomId ? executeMapDeepLink({ worldId: "", placeId: info.placeId, roomId: info.roomId, memoryId: "", hasTarget: true }, { app: this.app, store: this.store, apiClient: this.apiClient }) : info.placeId && this.app?.focusPlaceById?.(info.placeId),
    });
    const stageBody = document.getElementById("indoor-stage-body");
    if (stageBody) {
      const dreamCard = renderLastDreamCard(stageBody, state, { activeSpace: this.store?.getActiveIndoorSpace?.() || null, collapsed: this._dreamCollapsed, onToggle: () => { this._dreamCollapsed = !this._dreamCollapsed; this.syncState(this.store?.state); } });
      if (dreamCard && !dreamCard.hidden) (this._dreamLayout ||= createDreamCardLayoutManager({ win: this.win })).observe(stageBody);
    }
    this._enhancePlacePopover(state);
  }

  _syncIndoorReturnButton(state, showReturn) {
    const rightSlot = document.querySelector("#indoor-mode-header .mc-indoor-mode-right");
    if (!rightSlot) return;
    let btn = rightSlot.querySelector("#btn-indoor-return-cottage");
    if (!showReturn) { if (btn) btn.hidden = true; return; }
    if (!btn) {
      btn = document.createElement("button");
      btn.type = "button";
      btn.id = "btn-indoor-return-cottage";
      btn.className = "mc-btn mc-btn-sm mc-btn-quiet mc-cottage-return-btn";
      btn.title = "回到陪伴小屋";
      btn.textContent = "🏡 回到小屋";
      btn.addEventListener("click", () => {
        navigateToCottage(this.store?.state, { win: this.win, onToast: (m, t, d) => this.app?.ui?.toast?.(m, t, d) });
      });
      rightSlot.appendChild(btn);
    }
    btn.hidden = false;
  }

  _enhancePlacePopover(state) {
    const actions = document.getElementById("pop-place-actions");
    if (!actions || !state.selectedPlaceId || state.activeView !== "map") return;
    const place = (state.places || []).find((p) => p && p.place_id === state.selectedPlaceId);
    if (!place || actions.querySelector("#pop-btn-memory-galaxy")) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "pop-btn-memory-galaxy";
    btn.className = "mc-btn mc-btn-sm mc-btn-quiet";
    btn.textContent = "✦ 在星图中查看";
    btn.title = "在记忆星图中查看与此地相连的记忆节点";
    btn.addEventListener("click", () => {
      navigateToMemoryGalaxy(
        { geo_place_id: place.place_id, place_name: place.name || "", world_id: state.world?.world_id || "" },
        { state, apiClient: this.apiClient, win: this.win, onToast: (m, t, d) => this.app?.ui?.toast?.(m, t, d) }
      );
    });
    actions.appendChild(btn);
  }
}
