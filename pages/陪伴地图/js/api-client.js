/**
 * 陪伴地图 · 双通道 API 与 WebSocket 客户端
 * ----------------------------------------------------------------------------
 * 自动识别运行环境：
 * 1. AstrBot Dashboard 内嵌 iframe (window.AstrBotPluginView / window.AstrBotPluginPage)
 *    -> 严格遵循 AstrBot PluginViewFrame 桥接契约：
 *       endpoint 路径绝不含 `?` / `#` / `://` / `\` / `.` / `..`，
 *       查询参数统一作为第二参数 `params` 传入 `apiGet("page/<route>", params)`！
 * 2. 独立移动端 Web 服务 (standalone aiohttp server / 手机 `/map/*` 反向代理)
 *    -> 逻辑路由映射为 `./api/<route>` + 自动重连 WebSocket (`./ws`)
 * 所有接口路径严格对齐 `docs/API_CONTRACT.md`。
 */

import { performAndroidHapticFeedback, postAndroidChannelMessage, probeStandaloneAuthPing, resolveAppBaseDirUrl, resolveAppRelativeUrl } from "./app-transport.js";
import {
  AI_GENERATION_API_TIMEOUT_MS,
  bindClientWsLifecycleListeners,
  buildPluginWsUrl,
  clearWsHeartbeatTimers,
  createConcurrencySemaphore,
  DEFAULT_API_TIMEOUT_MS,
  recordAuth401Failure,
  resolveRequestTimeoutMs,
  resetStandaloneAuthCircuit,
  startWsHeartbeat,
  TILE_STYLE_API_TIMEOUT_MS,
  trackServerBootId,
  unbindClientWsLifecycleListeners,
  withRequestTimeout,
  WS_RETRY_MAX_MS,
  WS_RETRY_MIN_MS,
} from "./api-ws-client.js";
export {
  AI_GENERATION_API_TIMEOUT_MS,
  createConcurrencySemaphore,
  DEFAULT_API_TIMEOUT_MS,
  resolveAppBaseDirUrl,
  resolveAppRelativeUrl,
  resolveRequestTimeoutMs,
  TILE_STYLE_API_TIMEOUT_MS,
  withRequestTimeout,
};

import { detectPageScope } from "./page-scope.js";
export { detectPageScope };

export function getHostPluginBridge(win = typeof window !== "undefined" ? window : null) {
  if (!win) return null;
  const candidate = win.AstrBotPluginView || win.AstrBotPluginPage || null;
  if (
    candidate &&
    typeof candidate.apiGet === "function" &&
    typeof candidate.apiPost === "function"
  ) {
    return candidate;
  }
  return null;
}

export function isOpaqueOriginWindow(win = typeof window !== "undefined" ? window : null) {
  if (!win) return false;
  return Boolean(
    win.origin === "null" ||
      win.location?.origin === "null" ||
      win.location?.protocol === "about:" ||
      win.location?.protocol === "blob:"
  );
}

export function resolveSafeAvatarSrc(state = null, snap = null, api = null) {
  const resolved = String(state?.resolvedAvatarSrc || "").trim();
  if (resolved) return resolved;
  // A bound response may deliberately have withdrawn the image. Ignore stale scene URLs.
  if (state?.avatar && state?.world?.role_id) return "";
  const raw = String(
    snap?.character_layer?.avatar_url || state?.scene_snapshot?.character_layer?.avatar_url || ""
  ).trim();
  if (!raw) return "";
  const isDash = api ? Boolean(api.isDashboardHost) : Boolean(getHostPluginBridge());
  if (isDash && /^\.?\/api\//i.test(raw)) {
    const direct = String(api?.directLoopbackBase || "").trim().replace(/\/+$/, "");
    if (direct) return `${direct}/${raw.replace(/^\.?\//, "")}`;
    return "";
  }
  return raw;
}

export function splitRouteAndParams(route, params = {}) {
  const raw = String(route ?? "").trim();
  const hashIdx = raw.indexOf("#");
  const withoutHash = hashIdx >= 0 ? raw.slice(0, hashIdx) : raw;
  const qIdx = withoutHash.indexOf("?");
  const pathPart = (qIdx >= 0 ? withoutHash.slice(0, qIdx) : withoutHash).replace(/^\/+/, "");
  const merged = {};
  if (qIdx >= 0) {
    const embedded = new URLSearchParams(withoutHash.slice(qIdx + 1));
    for (const [k, v] of embedded.entries()) {
      if (v !== undefined && v !== null && v !== "") merged[k] = String(v);
    }
  }
  if (params && typeof params === "object") {
    for (const [k, v] of Object.entries(params)) {
      if (v === undefined || v === null || v === "") continue;
      merged[k] = String(v);
    }
  }
  return { cleanPath: pathPart, cleanParams: merged };
}

/**
 * 严格遵循 AstrBot `PluginViewFrame.vue#normalizePluginEndpoint` 校验规则：
 * 禁止 `\`, `://`, `?`, `#`, 空路径段, `.`, `..`。
 */
export function normalizeBridgeEndpoint(route) {
  const { cleanPath } = splitRouteAndParams(route);
  const full = cleanPath.startsWith("page/") ? cleanPath : `page/${cleanPath}`;
  if (
    !full ||
    full.includes("\\") ||
    full.includes("://") ||
    full.includes("?") ||
    full.includes("#")
  ) {
    throw new Error("Plugin bridge endpoint is invalid.");
  }
  const segments = full.split("/");
  if (segments.some((seg) => !seg || seg === "." || seg === "..")) {
    throw new Error("Plugin bridge endpoint is invalid.");
  }
  return full;
}

function buildQuery(params = {}) {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    sp.set(k, String(v));
  }
  const str = sp.toString();
  return str ? `?${str}` : "";
}

function invalidReceipt() {
  return Object.assign(new Error("未收到完整回执"), { code: "INVALID_RECEIPT" });
}

function unwrapEnvelope(raw, path, bridge) {
  if (!raw || typeof raw !== "object") throw invalidReceipt();
  if (raw.status === "error") throw Object.assign(new Error(raw.message || "服务返回错误"), { refused: true });
  if (raw.status === "ok" && "data" in raw) {
    if (raw.data && typeof raw.data === "object") return raw.data;
    throw invalidReceipt();
  }
  if (path === "health" && raw.status === "ok" && raw.plugin) return raw;
  if (/^(?:offline-geo$|offline\/natural-earth$|(?:offline\/style|tile-style)\/)/.test(path)) return raw;
  // The Dashboard may already have unwrapped the envelope. The payload's own
  // "data" field (tile bytes, media, etc.) belongs to that payload.
  if (bridge && Object.keys(raw).length && !(raw.status === "ok" && Object.keys(raw).length === 1)) return raw;
  throw invalidReceipt();
}

async function readHttpReceipt(response, binary) {
  if (response.status === 401) throw Object.assign(new Error("登录已过期。"), { status: 401 });
  const type = response.headers.get("content-type") || "";
  if (response.ok && binary && (/^(?:application\/(?:zip|octet-stream)|image\/)/i.test(type) ||
      /^attachment\b/i.test(response.headers.get("content-disposition") || ""))) return response;
  let raw = null;
  if (/\b(?:json|geo\+json)\b/i.test(type)) {
    try { raw = await response.json(); } catch (error) {
      if (error.name === "AbortError") throw error;
    }
  }
  if (!response.ok) {
    throw Object.assign(new Error(raw?.message || `请求失败 (${response.status})`), { status: response.status });
  }
  return raw;
}

class MapCompanionApiClient {
  constructor() {
    this._ws = null;
    this._wsListeners = new Set();
    this._authRefreshedListeners = new Set();
    this._wsRetryMs = WS_RETRY_MIN_MS;
    this._wsTimer = null;
    this._wsClosed = false;
    this._wsConnected = false;
    this._wsOnlineHandler = null;
    this._wsOfflineHandler = null;
    this._wsVisibilityHandler = null;
    this._wsHeartbeatTimer = null;
    this._wsLastMessageAt = 0;
    this._ws1006Streak = 0;
    this._requestEpoch = 0;
    this._blockedListeners = new Set();
    this._lastAuthRefreshAt = 0;
    this._standalone401Streak = 0;
    this._authCircuitOpen = false;
    this._serverBootId = "";
    this._bootIdListeners = new Set();
    this._customBaseUrl = "";
    this._scope = detectPageScope();
    this._directLoopbackBase = "";
  }

  get isAuthCircuitOpen() { return Boolean(this._authCircuitOpen || this._nativeRefreshTimer); }
  get serverBootId() { return this._serverBootId; }

  onServerBootIdChanged(listener) {
    if (typeof listener !== "function") return () => {};
    this._bootIdListeners.add(listener);
    return () => this._bootIdListeners.delete(listener);
  }

  observeServerBootId(bootId) {
    return trackServerBootId(this, bootId);
  }

  setCustomBaseUrl(baseUrl) {
    const clean = String(baseUrl || "").trim().replace(/\/+$/, "");
    this._customBaseUrl = /^https?:\/\/[^/\s]+/i.test(clean) ? clean : "";
  }

  tripStandaloneAuthCircuit(reason = "", opts = {}) {
    return recordAuth401Failure(this, reason, { forceTrip: true, ...opts });
  }

  resetAuthCircuit() {
    resetStandaloneAuthCircuit(this);
  }

  _handleAuth401(reason = "") {
    if (this.isAuthCircuitOpen) return false;
    const refreshed = this._notifyAndroidSessionRefresh();
    if (refreshed) {
      this._nativeRefreshTimer = setTimeout(() => {
        this._nativeRefreshTimer = null;
        this.tripStandaloneAuthCircuit("暂未收到手机的登录确认");
      }, 15000);
      this._nativeRefreshTimer?.unref?.();
      for (const listener of this._blockedListeners) listener();
    } else recordAuth401Failure(this, reason);
    return refreshed;
  }

  onAuthBlocked(listener) {
    this._blockedListeners.add(listener);
    return () => this._blockedListeners.delete(listener);
  }

  invalidateSession() {
    this._requestEpoch++;
    this._authProbeInFlight = null;
    this._serverBootId = "";
    this._standalone401Streak = 0;
  }

  onAuthRefreshed(listener) {
    if (typeof listener !== "function") return () => {};
    this._authRefreshedListeners.add(listener);
    return () => this._authRefreshedListeners.delete(listener);
  }

  bindSessionSignals(win = globalThis.window) {
    if (!win || this.isDashboardHost || this._unbindSessionSignals) return;
    let lastId, recent = false;
    const resume = (detail = {}) => {
      const id = detail?.request_id || detail?.event_id;
      if (id ? id === lastId : recent) return;
      lastId = id;
      recent = true;
      queueMicrotask(() => { recent = false; });
      this.resetAuthCircuit();
      this._wsRetryMs = WS_RETRY_MIN_MS;
      this._ws1006Streak = 0;
      for (const listener of this._authRefreshedListeners) listener();
    };
    const onEvent = event => resume(event.detail);
    win.__MC_ON_AUTH_REFRESHED__ = resume;
    win.addEventListener("companion:auth-refreshed", onEvent);
    this._unbindSessionSignals = () => {
      if (win.__MC_ON_AUTH_REFRESHED__ === resume) delete win.__MC_ON_AUTH_REFRESHED__;
      win.removeEventListener("companion:auth-refreshed", onEvent);
      clearTimeout(this._nativeRefreshTimer);
      this._nativeRefreshTimer = null;
      this._unbindSessionSignals = null;
    };
  }

  performAndroidHaptic(style = "tick") { return performAndroidHapticFeedback(style); }
  probeAuthPing() { return probeStandaloneAuthPing(this); }
  getMobileBundle(params = {}) { return this.get("mobile-bundle", { scope: this._scope, ...params }); }

  _notifyAndroidSessionRefresh() {
    if (typeof window === "undefined") return false;
    const isAndroid = Boolean(
      window.CompanionAndroidChannel ||
      window.CompanionAndroidBridge ||
      (typeof document !== "undefined" && document.documentElement?.dataset?.embed === "android")
    );
    if (!isAndroid) return false;
    const now = Date.now();
    if (now - this._lastAuthRefreshAt < 15000) return false;
    if (postAndroidChannelMessage("auth_expired", { reason: "session_refresh" }, window)) {
      this._lastAuthRefreshAt = now;
      return true;
    }
    const fn = window.CompanionAndroidBridge?.requestSessionRefresh;
    if (typeof fn !== "function") return false;
    this._lastAuthRefreshAt = now;
    try {
      fn.call(window.CompanionAndroidBridge);
      return true;
    } catch (_) {
      return false;
    }
  }

  get directLoopbackBase() {
    return this._directLoopbackBase;
  }

  setDirectLoopbackBase(baseUrl) {
    const clean = String(baseUrl || "").trim().replace(/\/+$/, "");
    this._directLoopbackBase = /^http:\/\/127\.0\.0\.1:\d+$/i.test(clean) ? clean : "";
  }

  get scope() {
    return this._scope;
  }

  setScope(scope) {
    this._scope = String(scope || "").trim().toLowerCase() === "group" ? "group" : "private";
  }

  get isDashboardHost() {
    return Boolean(getHostPluginBridge());
  }

  onHostContext(handler) {
    const bridge = getHostPluginBridge();
    const subscribe = bridge?.onContextChange || bridge?.onContext;
    if (typeof subscribe === "function" && typeof handler === "function") {
      return subscribe.call(bridge, handler);
    }
    return () => {};
  }

  get isWsConnected() {
    return this._wsConnected;
  }

  _httpUrl(route, params) {
    const { cleanPath, cleanParams } = splitRouteAndParams(route, params);
    const qs = buildQuery(cleanParams);
    if (this._customBaseUrl) return `${this._customBaseUrl}/api/${cleanPath}${qs}`;
    return resolveAppRelativeUrl(`api/${cleanPath}${qs}`);
  }

  _guardedHttpUrl(route, params = {}) {
    const { cleanPath, cleanParams } = splitRouteAndParams(route, params);
    const qs = buildQuery(cleanParams);
    if (this.isDashboardHost || isOpaqueOriginWindow()) {
      if (this._directLoopbackBase) {
        return `${this._directLoopbackBase}/api/${cleanPath}${qs}`;
      }
      return "";
    }
    if (this._customBaseUrl) return `${this._customBaseUrl}/api/${cleanPath}${qs}`;
    return resolveAppRelativeUrl(`api/${cleanPath}${qs}`);
  }

  async _fetchWithTimeout(url, init, ms, consume) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const abort = () => controller?.abort();
    init.signal?.throwIfAborted?.();
    init.signal?.addEventListener("abort", abort, { once: true });
    try {
      // The same deadline covers both headers and the complete response body.
      return await withRequestTimeout(fetch(url, { ...init, signal: controller?.signal ?? init.signal }).then(consume), ms);
    } catch (error) {
      if (error.code === "REQUEST_TIMEOUT") controller?.abort();
      throw error;
    } finally {
      init.signal?.removeEventListener("abort", abort);
    }
  }

  async _request(method, route, values = {}, options = {}) {
    const { cleanPath, cleanParams } = splitRouteAndParams(route, method === "GET" ? values : {});
    const ms = resolveRequestTimeoutMs(cleanPath, options.timeoutMs);
    const bridge = getHostPluginBridge();
    const epoch = this._requestEpoch;
    const probe = cleanPath === "auth/ping";
    if (this.isAuthCircuitOpen && !probe) throw new Error("请先重新认证。");
    if (this._scope === "group") {
      if (["scene/chat", "scene/sync-chat", "scene/sync-qq", "ui/open-browser"].includes(cleanPath)) {
        throw new Error("群展示不提供私聊功能。");
      }
      cleanParams.scope = "group";
      if (method === "POST") values = { ...values, scope: "group" };
    }
    const binary = method === "GET" && ((cleanPath === "worldpack/export" && cleanParams.format === "zip") ||
      (cleanPath === "world/export" && cleanParams.download === "1") || options.binary === true);
    try {
      let raw;
      if (bridge) {
        const endpoint = normalizeBridgeEndpoint(cleanPath);
        const invoke = () => {
          options.signal?.throwIfAborted?.();
          if (method === "GET") return bridge.apiGet(endpoint, cleanParams);
          if (method === "POST") return bridge.apiPost(endpoint, values ?? {});
          if (typeof bridge.apiDelete === "function") return bridge.apiDelete(endpoint);
          throw Object.assign(new Error("DELETE_UNSUPPORTED_IN_BRIDGE"), { refused: true });
        };
        raw = await withRequestTimeout(Promise.resolve().then(invoke), ms);
      } else {
        const headers = { Accept: binary ? "*/*" : "application/json" };
        const init = { method, headers, credentials: this._customBaseUrl ? "include" : "same-origin" };
        if (options.signal) init.signal = options.signal;
        if (probe) init.cache = "no-store";
        if (method === "POST") {
          headers["Content-Type"] = "application/json";
          init.body = JSON.stringify(values ?? {});
        }
        raw = await this._fetchWithTimeout(this._httpUrl(cleanPath, cleanParams), init, ms, res => readHttpReceipt(res, binary));
      }
      options.signal?.throwIfAborted?.();
      if (epoch !== this._requestEpoch || (this.isAuthCircuitOpen && !probe)) {
        throw Object.assign(new Error("登录状态已变化"), { code: "STALE_SESSION" });
      }
      if (!bridge && binary && raw instanceof Response) return raw;
      const payload = unwrapEnvelope(raw, cleanPath, bridge);
      if (method !== "GET" && !Object.keys(payload).length) throw invalidReceipt();
      if (!probe && cleanPath !== "health" && !this.isAuthCircuitOpen && payload.ok !== false &&
          !payload.refused && !payload.conflict && payload.status !== "error") this._standalone401Streak = 0;
      if (cleanPath === "bootstrap" || cleanPath === "state") this.observeServerBootId(payload.server_boot_id);
      return payload;
    } catch (error) {
      options.signal?.throwIfAborted?.();
      if (epoch === this._requestEpoch && error.status === 401 && !this.isAuthCircuitOpen) this._handleAuth401("登录已过期");
      if (method !== "GET" && !error.refused && !(error.status >= 400 && error.status < 500)) {
        throw Object.assign(new Error((error.code ? error.message : "连接中断") + "，结果待核对。", { cause: error }),
          { code: error.code, status: error.status, unconfirmed: true });
      }
      throw error;
    }
  }

  get(route, params, options) { return this._request("GET", route, params, options); }
  post(route, payload, options) { return this._request("POST", route, payload, options); }
  delete(route, options) { return this._request("DELETE", route, {}, options); }

  // ==================== 契约核心接口 ====================

  bootstrap(params = {}) {
    return this.get("bootstrap", { scope: this._scope, ...params });
  }

  getState(params = {}) {
    return this.get("state", { scope: this._scope, ...params });
  }

  getScene(params = {}) {
    return this.get("scene", { scope: this._scope, ...params });
  }

  syncCompanionLinkage(payload = {}) {
    return this.post("companion/sync", { scope: this._scope, ...payload });
  }

  getSettingsSearchCatalog(params = {}) {
    return this.get("settings-search-catalog", params);
  }

  listWorlds(params = {}) {
    return this.get("worlds", params);
  }

  switchWorld(payload = {}) {
    return this.post("worlds/switch", { scope: this._scope, ...payload });
  }

  createWorld(payload = {}) {
    return this.post("worlds/create", payload);
  }

  buildWorldFromPrompt(payload = {}) {
    return this.post("worlds/build-from-prompt", { scope: this._scope, ...payload });
  }

  upsertPlace(payload = {}) {
    return this.post("places/upsert", payload);
  }

  deletePlace(payload = {}) {
    return this.post("places/delete", payload);
  }

  calibratePlaces(payload = {}) {
    return this.post("places/calibrate", { scope: this._scope, ...payload });
  }

  upsertEdge(payload = {}) {
    return this.post("edges/upsert", payload);
  }

  startTravel(payload = {}) {
    return this.post("travel/start", { scope: this._scope, ...payload });
  }

  arriveTravel(payload = {}) {
    return this.post("travel/arrive", { scope: this._scope, ...payload });
  }

  queueNextStop(payload = {}) {
    return this.post("travel/queue-next", { scope: this._scope, ...payload });
  }

  respondArrivalPrompt(payload = {}) {
    return this.post("travel/continue-next", { scope: this._scope, ...payload });
  }

  presenceAction(payload = {}) {
    return this.post("presence/action", { scope: this._scope, ...payload });
  }

  sendSceneChat(payload = {}) {
    return this.post("scene/chat", { scope: this._scope, ...payload });
  }

  getWishlist(params = {}) {
    return this.get("wishlist", { scope: this._scope, ...params });
  }

  manageWishlist(payload = {}) {
    return this.post("wishlist/manage", { scope: this._scope, ...payload });
  }

  updateSettings(payload = {}) {
    return this.post("settings/update", { scope: this._scope, ...payload });
  }

  testProxy(payload = {}) {
    return this.post("proxy/test", payload);
  }

  getAvatarInfo(params = {}) {
    return this.get("avatar/info", params);
  }

  getAvatarData(params = {}) {
    return this.get("avatar/data", params);
  }

  uploadAvatar(payload = {}) {
    return this.post("avatar/upload", payload);
  }

  syncAvatar(payload = {}) {
    return this.post("avatar/sync", payload);
  }

  getAvatarImageUrl(etag = "", role_id = "") {
    return role_id && etag ? this._guardedHttpUrl("avatar/character", { role_id, v: etag }) : "";
  }

  // ==================== v2.4.0 用户头像 / 独立浏览器 / 旅途手账 / 瓦片预热 / SSE ====================

  getUserAvatarUrl(etag = "") {
    return this._guardedHttpUrl("avatar/user", etag ? { v: etag } : {});
  }

  async getUserAvatarData(params = {}) {
    if (this.isDashboardHost) {
      try {
        const res = await this.get("avatar/user/data", params);
        if (res && typeof res === "object") return res;
      } catch (error) {
        if (params.refresh || ![404, 405].includes(error.status)) throw error;
      }
      if (params.refresh) return null;
    }
    return this.get("avatar/user", { data: "1", ...params });
  }

  uploadUserAvatar(payload = {}) {
    return this.post("avatar/user", payload);
  }

  // ==================== v2.4.1 持久化 UI 偏好 / 真实记忆胶囊 / 统一照片墙 ====================

  getUiPrefs(params = {}) {
    return this.get("ui/prefs", { scope: this._scope, ...params });
  }

  updateUiPrefs(payload = {}) {
    return this.post("ui/prefs", { scope: this._scope, ...payload });
  }

  getSceneMemories(params = {}) {
    return this.get("scene/memories", { scope: this._scope, ...params });
  }

  stageMemoryAtlasJump(payload = {}) {
    return this.post("memory/atlas-jump", { scope: this._scope, ...payload });
  }

  getTextSummary(params = {}) {
    return this.get("companion/text-summary", { scope: this._scope, ...params });
  }

  listUnifiedPhotos(params = {}) {
    return this.get("photos", { scope: this._scope, ...params });
  }

  openLocalBrowser(payload = {}) {
    return this.post("ui/open-browser", payload);
  }

  listAlbum(params = {}) {
    return this.get("album", params);
  }

  async deleteAlbumEntry(entryId, target = {}) {
    const entry_id = String(entryId || "").trim();
    if (!entry_id) return { ok: false };
    const payload = { ...target, entry_id };
    if (this.isDashboardHost) return this.post("album/delete", payload);
    try {
      return await this.delete(`album/${encodeURIComponent(entry_id)}${buildQuery(target)}`);
    } catch (error) {
      if (error.status === 405) return this.post("album/delete", payload);
      throw error;
    }
  }

  prefetchTiles(payload = {}) {
    return this.post("tiles/prefetch", payload);
  }

  getSseStreamUrl(locationHref = typeof window !== "undefined" ? window.location?.href : "") {
    if (this._customBaseUrl && !this.isDashboardHost) {
      return `${this._customBaseUrl}/api/events/stream?scope=${encodeURIComponent(this._scope)}`;
    }
    if (this._directLoopbackBase) {
      return `${this._directLoopbackBase}/api/events/stream?scope=${encodeURIComponent(this._scope)}`;
    }
    if (this.isDashboardHost || isOpaqueOriginWindow()) {
      return "";
    }
    const rawHref = String(locationHref || "").trim();
    if (/^(?:about:|blob:|data:|null$)/i.test(rawHref)) {
      return "";
    }
    try {
      if (rawHref && /^https?:/i.test(rawHref)) {
        const baseDir = resolveAppBaseDirUrl({ href: rawHref }) || rawHref;
        const resolved = new URL("./api/events/stream", baseDir);
        resolved.searchParams.set("scope", this._scope);
        return resolved.toString();
      }
    } catch (_) {
      /* fallback to relative URL */
    }
    return resolveAppRelativeUrl(`api/events/stream?scope=${encodeURIComponent(this._scope)}`);
  }

  pollEvents(params = {}) {
    return this.get("events/poll", { scope: this._scope, ...params });
  }

  getBrandIconInfo(params = {}) {
    return this.get("brand-icon/info", params);
  }

  uploadBrandIcon(payload = {}) {
    return this.post("brand-icon/upload", payload);
  }

  resetBrandIcon(payload = {}) {
    return this.post("brand-icon/reset", payload);
  }

  getBrandIconImageUrl(etag = "") {
    return this._guardedHttpUrl("brand-icon/image", etag ? { v: etag } : {});
  }

  generateSceneArt(payload = {}) {
    return this.post("scene/generate-art", payload);
  }

  previewScenePrompt(payload = {}) {
    return this.post("scene/preview-prompt", { scope: this._scope, ...payload });
  }

  saveSceneArtFraming(payload = {}) {
    return this.post("scene/art-framing", payload);
  }

  listArtJobs(params = {}) {
    return this.get("art/jobs", params);
  }

  getArtJob(jobId, params = {}) {
    return this.get(`art/jobs/${encodeURIComponent(jobId)}`, params);
  }

  getSceneArtData(cacheKey, params = {}) {
    return this.get(`scene/art-data/${encodeURIComponent(cacheKey)}`, params);
  }

  syncSceneToChat(payload = {}) {
    return this.post("scene/sync-chat", payload);
  }

  syncSceneToQq(payload = {}) {
    return this.post("scene/sync-chat", payload);
  }

  // ==================== 通用世界引擎 & 混合 AI 底图工坊接口 ====================

  listWorldTemplates() {
    return this.get("world/templates");
  }

  previewWorldTemplate(templateId) {
    const tid = String(templateId || "").trim();
    if (this.isDashboardHost || !tid) return this.get("world/templates/preview", { template_id: tid });
    return this.get(`world/templates/${encodeURIComponent(tid)}/preview`);
  }

  listWorldSnapshots(params = {}) {
    return this.get("world/snapshots", params);
  }

  createWorldSnapshot(payload = {}) {
    return this.post("world/snapshots", { scope: this._scope, ...payload });
  }

  restoreWorldSnapshot(snapshotId, payload = {}) {
    const sid = String(snapshotId || "").trim();
    const body = { snapshot_id: sid, scope: this._scope, ...payload };
    if (this.isDashboardHost || !sid) return this.post("world/snapshots/restore", body);
    return this.post(`world/snapshots/${encodeURIComponent(sid)}/restore`, body);
  }

  deleteWorldSnapshot(snapshotId, params = {}) {
    const sid = String(snapshotId || "").trim();
    return this.post("world/snapshots/delete", { scope: this._scope, ...params, snapshot_id: sid });
  }

  applyWorldTemplate(payload = {}) {
    return this.post("world/apply-template", { scope: this._scope, ...payload });
  }

  generateWorldFromPersona(payload = {}) {
    return this.post("world/generate-from-persona", { scope: this._scope, ...payload });
  }

  exportWorldJson(params = {}) {
    return this.get("world/export", params);
  }

  importWorldJson(payload = {}) {
    return this.post("world/import", { scope: this._scope, ...payload });
  }

  generateWorldBackdrop(payload = {}) {
    return this.post("world/backdrop/generate", payload);
  }

  editWorldBackdrop(payload = {}) {
    return this.post("world/backdrop/edit", payload);
  }

  uploadWorldBackdrop(payload = {}) {
    return this.post("world/backdrop/upload", payload);
  }

  setWorldBackdropMode(payload = {}) {
    return this.post("world/backdrop/mode", payload);
  }

  getWorldBackdropHistory(params = {}) {
    return this.get("world/backdrop/history", params);
  }

  revertWorldBackdrop(payload = {}) {
    return this.post("world/backdrop/revert", payload);
  }

  getWorldArtData(artKey) {
    return this.get(`world/art-data/${encodeURIComponent(artKey)}`);
  }

  updateWorldAnchors(payload = {}) {
    return this.post("world/anchors/update", payload);
  }

  updateWorldFamiliarity(payload = {}) {
    return this.post("world/familiarity", { scope: this._scope, ...payload });
  }

  updateIndoorSpace(payload = {}) {
    return this.post("indoor/update", { scope: this._scope, ...payload });
  }

  aiRemodelIndoor(payload = {}) {
    return this.post("indoor/ai-remodel", { scope: this._scope, ...payload });
  }

  // ==================== 室内原子共创 / 提案 / 进化史 / 蓝图 / 实时视觉 ====================

  postVisionSnapshot(payload = {}) {
    return this.post("vision/snapshot", { scope: this._scope, ...payload });
  }

  cobuildRoom(payload = {}) {
    return this.post("indoor/cobuild", { scope: this._scope, ...payload });
  }

  getIndoorProposals(params = {}) {
    return this.get("indoor/proposals", { scope: this._scope, ...params });
  }

  decideIndoorProposal(proposalId, decision, extra = {}) {
    const cleanId = String(proposalId || "").trim();
    const cleanDec = String(decision || "").trim().toLowerCase();
    const body = { proposal_id: cleanId, decision: cleanDec, scope: this._scope, ...extra };
    if (this.isDashboardHost || !cleanId) {
      return this.post("indoor/proposals/decide", body);
    }
    return this.post(`indoor/proposals/${encodeURIComponent(cleanId)}/decide`, body);
  }

  getIndoorHistory(params = {}) {
    return this.get("indoor/history", { scope: this._scope, ...params });
  }

  restoreIndoorHistory(rev, extra = {}) {
    const cleanRev = Number(rev);
    const body = { rev: cleanRev, scope: this._scope, ...extra };
    if (this.isDashboardHost) {
      return this.post("indoor/history/restore", body);
    }
    return this.post(`indoor/history/${encodeURIComponent(cleanRev)}/restore`, body);
  }

  exportIndoorBlueprint(params = {}) {
    return this.get("indoor/blueprint/export", { scope: this._scope, ...params });
  }

  importIndoorBlueprint(payload = {}) {
    return this.post("indoor/blueprint/import", { scope: this._scope, ...payload });
  }

  postIndoorInteraction(payload = {}) {
    return this.post("indoor/interaction", { scope: this._scope, ...payload });
  }

  getWorldMapImageData(params = {}) {
    return this.get("world/map-image-data", params);
  }

  visionAnalyzeWorldMap(payload = {}) {
    return this.post("world/vision-analyze-map", { scope: this._scope, ...payload });
  }

  saveWorldEditorDraft(payload = {}) {
    return this.post("world/editor/save", { scope: this._scope, ...payload });
  }

  uploadPhotoPin(payload = {}) {
    return this.post("photos/upload", payload);
  }

  syncCompanionPhotos(payload = {}) {
    return this.post("photos/sync-companion", payload);
  }

  getPhotoPinData(photoKey) {
    return this.get(`photos/data/${encodeURIComponent(photoKey)}`);
  }

  pinPhoto(payload = {}) {
    return this.post("photos/pin", payload);
  }

  addMemory(payload = {}) {
    return this.post("memories/add", payload);
  }

  deleteMemory(memoryId, params = {}) {
    return this.post("memories/delete", { scope: this._scope, ...params, memory_id: memoryId });
  }

  getProviders(params = {}) {
    return this.get("providers", params);
  }

  getSkillTools() {
    return this.get("skills/tools");
  }

  toggleSkillTools(payload = {}) {
    return this.post("skills/tools/toggle", payload);
  }

  getItinerary(params = {}) {
    return this.get("itinerary", params);
  }

  planItinerary(payload = {}) {
    return this.post("itinerary/plan", payload);
  }

  cancelItinerary(payload = {}) {
    return this.post("itinerary/cancel", payload);
  }

  searchPoi(params = {}) {
    return this.get("poi/search", params);
  }

  geoSearch(params = {}) {
    return this.get("geo/search", params);
  }

  getWikiSummary(params = {}) {
    return this.get("geo/wiki-summary", params);
  }

  getStreetViewNearby(params = {}) {
    return this.get("geo/streetview", params);
  }

  getSolarInfo(params = {}) {
    return this.get("geo/solar", params);
  }

  requestGoogle3dSession(payload = { force_new: false }) {
    return this.post("engine/google3d/session", payload);
  }

  exportWorldpack(params = {}) {
    return this.get("worldpack/export", { format: "base64", ...params });
  }

  importWorldpack(payload = {}) {
    return this.post("worldpack/import", payload);
  }

  getOfflineGeo(params = {}) {
    return this.get("offline-geo", params);
  }

  confirmUserReturnedHome(payload = {}) {
    return this.post("user/location/return-home", payload);
  }

  getOfflinePacks(params = {}) {
    return this.get("offline/packs", params);
  }

  searchOfflineCities(q = "") {
    return this.get("offline/cities", { q });
  }

  startOfflineDownload(payload = {}) {
    return this.post("offline/packs/download", payload);
  }

  copyOfflinePackWithoutRoutes({ pack_id, content_version }) {
    return this.post("offline/packs/copy-without-routes", { pack_id, content_version });
  }

  cancelOfflineDownload(payload = {}) {
    return this.post("offline/packs/cancel", payload);
  }

  mountOfflinePack(payload = {}) {
    return this.post("offline/packs/mount", payload);
  }

  deleteOfflinePack(packId) {
    return this.post("offline/packs/delete", { pack_id: packId });
  }

  updateOfflineSettings(payload = {}) {
    return this.post("offline/settings", payload);
  }

  getOfflineStyle(theme = "muji_paper") {
    const params = this.isDashboardHost ? { bridge: "1" } : {};
    return this.get(`offline/style/${encodeURIComponent(theme)}`, params);
  }

  getOfflineTileBase64(packId, z, x, y, version = "") {
    return this.get(
      `offline/tiles-b64/${encodeURIComponent(packId)}/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`, version ? { v: version } : {}
    );
  }

  getOfflineDemBase64(z, x, y, version = "") {
    return this.get(
      `offline/dem-b64/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`, version ? { v: version } : {}
    );
  }

  getTileStyle(theme = "muji_paper", mode = "") {
    const params = {};
    if (this.isDashboardHost) params.bridge = "1";
    if (mode) params.mode = mode;
    return this.get(`tile-style/${encodeURIComponent(theme)}`, params);
  }

  getTileBase64(source, z, x, y, options) {
    return this.get(
      `tiles-b64/${encodeURIComponent(source)}/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`, {}, options
    );
  }

  getTilesBatchBase64(requests = [], options) {
    return this.post("tiles-batch-b64", { requests }, options);
  }

  getTileProxyBase64(targetUrl, options) {
    return this.get("tile-proxy-b64", { url: targetUrl }, options);
  }

  getTileStyleUrl(theme = "muji_paper") {
    return this._guardedHttpUrl(`tile-style/${encodeURIComponent(theme)}`);
  }

  getTileUrlTemplate(source) {
    const enc = encodeURIComponent(source);
    if (this.isDashboardHost || isOpaqueOriginWindow()) {
      if (this._directLoopbackBase) {
        return `${this._directLoopbackBase}/api/tiles/${enc}/{z}/{x}/{y}`;
      }
      return "";
    }
    return resolveAppRelativeUrl(`api/tiles/${enc}/{z}/{x}/{y}`);
  }

  // ==================== WebSocket 实时推送 (/ws) ====================

  onWsEvent(listener) {
    this._wsListeners.add(listener);
    return () => this._wsListeners.delete(listener);
  }

  connectWs(target = this._eventTarget || {}) {
    if (this.isDashboardHost || this.isAuthCircuitOpen) return;
    if (typeof window === "undefined" || !("WebSocket" in window)) return;
    if (window.location.protocol !== "http:" && window.location.protocol !== "https:") return;
    this._eventTarget = target;
    this._wsClosed = false;
    bindClientWsLifecycleListeners(this);
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    if (this._ws && this._ws.readyState <= 1) return;
    const wsUrl = buildPluginWsUrl(window.location, this._scope, this._customBaseUrl, target);
    try {
      const ws = new WebSocket(wsUrl);
      this._ws = ws;
      const current = () => this._ws === ws && !this._wsClosed && !this.isAuthCircuitOpen &&
        (typeof navigator === "undefined" || navigator.onLine !== false);
      ws.addEventListener("open", () => {
        if (!current()) return;
        // A proxy can open a socket without forwarding any frames.
        if (!this._wsProbeTimer) startWsHeartbeat(this, ws);
      });
      ws.addEventListener("message", evt => {
        if (!current()) return;
        let msg;
        try { msg = JSON.parse(evt.data); } catch (_) { return; }
        if (!msg || typeof msg.type !== "string" || !msg.type || (msg.data?.scope && msg.data.scope !== this._scope)) return;
        this._wsLastMessageAt = Date.now();
        if (!this._wsHeartbeatTimer) startWsHeartbeat(this, ws);
        if (!this._wsConnected) {
          this._wsConnected = true;
          this._wsRetryMs = WS_RETRY_MIN_MS;
          this._ws1006Streak = 0;
          this._emitWs({ type: "ws_status", data: {
            connected: true, latest_seq: msg.data?.latest_seq, server_boot_id: msg.data?.server_boot_id,
          } });
        }
        if (msg.type !== "pong" && msg.type !== "connected") this._emitWs(msg);
      });
      ws.addEventListener("close", event => this._loseWs(ws, event));
      ws.addEventListener("error", () => {
        if (this._ws !== ws) return;
        this._loseWs(ws, { code: 1006 });
        try { ws.close(); } catch (_) {}
      });
    } catch (_) {
      this._scheduleReconnect();
    }
  }

  _loseWs(ws, event) {
    if (this._ws !== ws) return;
    this._ws = null;
    clearWsHeartbeatTimers(this);
    const connected = this._wsConnected;
    this._wsConnected = false;
    if (event?.code === 4401 || event?.code === 1008) this._handleAuth401("登录已过期");
    else if (event?.code === 1006) { this._ws1006Streak += 1; void this.probeAuthPing(); }
    if (connected || event?.code === 1013) this._emitWs({ type: "ws_status", data: { connected: false, code: event?.code } });
    this._scheduleReconnect();
  }

  _scheduleReconnect() {
    if (this._wsClosed || this.isAuthCircuitOpen) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    if (this._wsTimer) clearTimeout(this._wsTimer);
    const hiddenFactor = typeof document !== "undefined" && document.hidden ? 2 : 1;
    const jittered = Math.max(500, Math.round(this._wsRetryMs * hiddenFactor * (0.75 + Math.random() * 0.5)));
    this._wsRetryMs = Math.min(WS_RETRY_MAX_MS, Math.round(this._wsRetryMs * 1.7));
    this._wsTimer = setTimeout(() => {
      this._wsTimer = null;
      this.connectWs();
    }, jittered);
  }

  disconnectWs() {
    this._wsClosed = true;
    if (this._wsTimer) {
      clearTimeout(this._wsTimer);
      this._wsTimer = null;
    }
    unbindClientWsLifecycleListeners(this);
    if (this._ws) {
      const oldWs = this._ws;
      this._ws = null;
      try { oldWs.close(); } catch (_) {}
    }
    this._wsConnected = false;
  }

  _emitWs(msg) {
    for (const fn of this._wsListeners) {
      try {
        fn(msg);
      } catch (err) {
        console.error("[MapCompanion WS listener error]", err);
      }
    }
  }
}

export { MapCompanionApiClient };
export const apiClient = new MapCompanionApiClient();
