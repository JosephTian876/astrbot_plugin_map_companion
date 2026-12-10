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

import { performAndroidHapticFeedback, probeStandaloneAuthPing, resolveAppBaseDirUrl, resolveAppRelativeUrl } from "./android-bridge-helpers.js";
export { resolveAppBaseDirUrl, resolveAppRelativeUrl };

const WS_RETRY_MIN_MS = 1500;
const WS_RETRY_MAX_MS = 20000;
export const DEFAULT_API_TIMEOUT_MS = 15000;
export const TILE_STYLE_API_TIMEOUT_MS = 10000;
export const AI_GENERATION_API_TIMEOUT_MS = 60000;

export function resolveRequestTimeoutMs(cleanPath, overrideMs = null) {
  if (Number.isFinite(Number(overrideMs)) && Number(overrideMs) > 0) {
    return Number(overrideMs);
  }
  const p = String(cleanPath || "").toLowerCase();
  if (
    p.startsWith("tile-style") ||
    p.startsWith("tiles-b64") ||
    p.startsWith("tiles-batch-b64") ||
    p.startsWith("tile-proxy") ||
    p.startsWith("offline/tiles") ||
    p.startsWith("offline/style")
  ) {
    return TILE_STYLE_API_TIMEOUT_MS;
  }
  if (
    p.includes("generate-art") ||
    p.includes("backdrop/generate") ||
    p.includes("backdrop/edit") ||
    p.includes("ai-remodel") ||
    p.includes("build-from-prompt") ||
    p.includes("generate-from-persona") ||
    p.includes("vision-analyze-map")
  ) {
    return AI_GENERATION_API_TIMEOUT_MS;
  }
  return DEFAULT_API_TIMEOUT_MS;
}

export function withRequestTimeout(promise, timeoutMs, routeLabel = "") {
  const ms = Math.max(50, Number(timeoutMs) || DEFAULT_API_TIMEOUT_MS);
  let timer = null;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const err = new Error(`请求超时 (${Math.round(ms / 1000)}s)${routeLabel ? ` · ${routeLabel}` : ""}`);
      err.name = "TimeoutError";
      err.code = "REQUEST_TIMEOUT";
      reject(err);
    }, ms);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  });
}

export function createConcurrencySemaphore(maxConcurrent = 3) {
  const limit = Math.max(1, Math.floor(Number(maxConcurrent) || 3));
  let active = 0;
  const queue = [];
  const next = () => {
    if (active >= limit || !queue.length) return;
    const job = queue.shift();
    active += 1;
    Promise.resolve()
      .then(job.fn)
      .then(job.resolve, job.reject)
      .finally(() => {
        active -= 1;
        next();
      });
  };
  return {
    get activeCount() {
      return active;
    },
    get pendingCount() {
      return queue.length;
    },
    get limit() {
      return limit;
    },
    run(fn) {
      return new Promise((resolve, reject) => {
        queue.push({ fn, resolve, reject });
        next();
      });
    },
  };
}

export function detectPageScope() {
  if (typeof window === "undefined") return "private";
  try {
    const raw = new URLSearchParams(window.location.search || "").get("scope");
    return String(raw || "").trim().toLowerCase() === "group" ? "group" : "private";
  } catch (_) {
    return "private";
  }
}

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

function unwrapEnvelope(raw) {
  if (raw === null || raw === undefined) return raw;
  if (typeof raw === "object") {
    if (raw.status === "error") {
      throw new Error(raw.message || "服务返回错误");
    }
    if ("data" in raw && (raw.status === "ok" || Object.keys(raw).length <= 3)) {
      return raw.data;
    }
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
    this._ws1006Streak = 0;
    this._authProbeInFlight = false;
    this._lastAuthRefreshAt = 0;
    this._scope = detectPageScope();
    this._directLoopbackBase = "";
  }

  onAuthRefreshed(listener) {
    if (typeof listener !== "function") return () => {};
    this._authRefreshedListeners.add(listener);
    return () => this._authRefreshedListeners.delete(listener);
  }

  performAndroidHaptic(style = "tick") { return performAndroidHapticFeedback(style); }
  probeAuthPing() { return probeStandaloneAuthPing(this); }
  getMobileBundle(params = {}) { return this.get("mobile-bundle", { scope: this._scope, ...params }); }

  _notifyAndroidSessionRefresh() {
    if (typeof window === "undefined") return false;
    const isAndroid = Boolean(
      window.CompanionAndroidBridge ||
      (typeof document !== "undefined" && document.documentElement?.dataset?.embed === "android")
    );
    if (!isAndroid) return false;
    const now = Date.now();
    if (now - this._lastAuthRefreshAt < 15000) return false;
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
    if (bridge && typeof bridge.onContext === "function" && typeof handler === "function") {
      return bridge.onContext(handler);
    }
    return () => {};
  }

  get isWsConnected() {
    return this._wsConnected;
  }

  _httpUrl(route, params) {
    const { cleanPath, cleanParams } = splitRouteAndParams(route, params);
    const qs = buildQuery(cleanParams);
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
    return resolveAppRelativeUrl(`api/${cleanPath}${qs}`);
  }

  async _fetchWithTimeout(url, fetchInit, timeoutMs, routeLabel) {
    const ms = Math.max(50, Number(timeoutMs) || DEFAULT_API_TIMEOUT_MS);
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    let timer = null;
    if (controller) {
      timer = setTimeout(() => {
        try { controller.abort(); } catch (_) {}
      }, ms);
    }
    try {
      const init = controller ? { ...fetchInit, signal: controller.signal } : fetchInit;
      const req = fetch(url, init);
      const resp = controller ? await req : await withRequestTimeout(req, ms, routeLabel);
      if (resp && resp.status === 401) this._notifyAndroidSessionRefresh();
      return resp;
    } catch (err) {
      if (err && (err.name === "AbortError" || err.code === "REQUEST_TIMEOUT")) {
        const tErr = new Error(`请求超时 (${Math.round(ms / 1000)}s)${routeLabel ? ` · ${routeLabel}` : ""}`);
        tErr.name = "TimeoutError";
        tErr.code = "REQUEST_TIMEOUT";
        throw tErr;
      }
      throw err;
    } finally {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    }
  }

  async get(route, params = {}, options = {}) {
    const { cleanPath, cleanParams } = splitRouteAndParams(route, params);
    const timeoutMs = resolveRequestTimeoutMs(cleanPath, options?.timeoutMs);

    const bridge = getHostPluginBridge();
    if (bridge) {
      const endpoint = normalizeBridgeEndpoint(cleanPath);
      const res = await withRequestTimeout(
        Promise.resolve().then(() => bridge.apiGet(endpoint, cleanParams)),
        timeoutMs,
        cleanPath
      );
      return unwrapEnvelope(res);
    }

    const resp = await this._fetchWithTimeout(
      this._httpUrl(cleanPath, cleanParams),
      {
        method: "GET",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      },
      timeoutMs,
      cleanPath
    );

    const contentType = resp.headers.get("content-type") || "";
    if (!resp.ok) {
      let msg = `请求失败 (${resp.status})`;
      if (contentType.includes("application/json")) {
        try {
          const errJson = await resp.json();
          msg = errJson?.message || msg;
        } catch (_) {
          /* ignore */
        }
      }
      throw new Error(msg);
    }

    if (contentType.includes("application/json")) {
      const json = await resp.json();
      return unwrapEnvelope(json);
    }
    return resp;
  }

  async post(route, payload = {}, options = {}) {
    const { cleanPath } = splitRouteAndParams(route);
    const timeoutMs = resolveRequestTimeoutMs(cleanPath, options?.timeoutMs);

    const bridge = getHostPluginBridge();
    if (bridge) {
      const endpoint = normalizeBridgeEndpoint(cleanPath);
      const res = await withRequestTimeout(
        Promise.resolve().then(() => bridge.apiPost(endpoint, payload ?? {})),
        timeoutMs,
        cleanPath
      );
      return unwrapEnvelope(res);
    }

    const resp = await this._fetchWithTimeout(
      this._httpUrl(cleanPath),
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        credentials: "same-origin",
        body: JSON.stringify(payload ?? {}),
      },
      timeoutMs,
      cleanPath
    );

    let json = null;
    try {
      json = await resp.json();
    } catch (_) {
      json = null;
    }

    if (!resp.ok) {
      throw new Error(json?.message || `请求失败 (${resp.status})`);
    }
    return unwrapEnvelope(json);
  }

  async delete(route, options = {}) {
    const { cleanPath } = splitRouteAndParams(route);
    const timeoutMs = resolveRequestTimeoutMs(cleanPath, options?.timeoutMs);
    const bridge = getHostPluginBridge();
    if (bridge) {
      if (typeof bridge.apiDelete === "function") {
        const endpoint = normalizeBridgeEndpoint(cleanPath);
        const res = await withRequestTimeout(
          Promise.resolve().then(() => bridge.apiDelete(endpoint)),
          timeoutMs,
          cleanPath
        );
        return unwrapEnvelope(res);
      }
      // Dashboard bridge only guarantees apiGet/apiPost — caller handles fallback
      throw new Error("DELETE_UNSUPPORTED_IN_BRIDGE");
    }

    const resp = await this._fetchWithTimeout(
      this._httpUrl(cleanPath),
      {
        method: "DELETE",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      },
      timeoutMs,
      cleanPath
    );

    let json = null;
    try {
      json = await resp.json();
    } catch (_) {
      json = null;
    }

    if (!resp.ok) {
      throw new Error(json?.message || `请求失败 (${resp.status})`);
    }
    return unwrapEnvelope(json);
  }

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

  getAvatarImageUrl(etag = "") {
    return this._guardedHttpUrl("avatar/character", etag ? { v: etag } : {});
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
      } catch (_) {
        /* fallback to query-param endpoint below */
      }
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

  async deleteAlbumEntry(entryId) {
    const cleanId = String(entryId || "").trim();
    if (!cleanId) return { ok: false };
    if (this.isDashboardHost) {
      try {
        return await this.post("album/delete", { entry_id: cleanId });
      } catch (_) {
        return await this.delete(`album/${encodeURIComponent(cleanId)}`);
      }
    }
    try {
      return await this.delete(`album/${encodeURIComponent(cleanId)}`);
    } catch (err) {
      if (/404|405|Method Not Allowed/i.test(String(err?.message || ""))) {
        return this.post("album/delete", { entry_id: cleanId });
      }
      throw err;
    }
  }

  prefetchTiles(payload = {}) {
    return this.post("tiles/prefetch", payload);
  }

  getSseStreamUrl(locationHref = typeof window !== "undefined" ? window.location?.href : "") {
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

  resetBrandIcon() {
    return this.post("brand-icon/reset", {});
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

  getSceneArtData(cacheKey) {
    return this.get(`scene/art-data/${encodeURIComponent(cacheKey)}`);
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

  deleteWorldSnapshot(snapshotId) {
    const sid = String(snapshotId || "").trim();
    return this.post("world/snapshots/delete", { snapshot_id: sid });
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

  deleteMemory(memoryId) {
    return this.post("memories/delete", { memory_id: memoryId });
  }

  getProviders() {
    return this.get("providers");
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

  getOfflineGeo() {
    return this.get("offline-geo");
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

  getOfflineTileBase64(packId, z, x, y) {
    return this.get(
      `offline/tiles-b64/${encodeURIComponent(packId)}/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`
    );
  }

  getOfflineDemBase64(z, x, y) {
    return this.get(
      `offline/dem-b64/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`
    );
  }

  getTileStyle(theme = "muji_paper", mode = "") {
    const params = {};
    if (this.isDashboardHost) params.bridge = "1";
    if (mode) params.mode = mode;
    return this.get(`tile-style/${encodeURIComponent(theme)}`, params);
  }

  getTileBase64(source, z, x, y) {
    return this.get(
      `tiles-b64/${encodeURIComponent(source)}/${encodeURIComponent(z)}/${encodeURIComponent(x)}/${encodeURIComponent(y)}`
    );
  }

  getTilesBatchBase64(requests = []) {
    return this.post("tiles-batch-b64", { requests });
  }

  getTileProxyBase64(targetUrl) {
    return this.get("tile-proxy-b64", { url: targetUrl });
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

  connectWs() {
    if (this.isDashboardHost) return;
    if (typeof window === "undefined" || !("WebSocket" in window)) return;
    if (window.location.protocol !== "http:" && window.location.protocol !== "https:") return;
    if (this._ws && (this._ws.readyState === WebSocket.OPEN || this._ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    this._wsClosed = false;
    if (typeof window !== "undefined" && !this._wsOnlineHandler && typeof window.addEventListener === "function") {
      this._wsOnlineHandler = () => {
        if (this._wsClosed || this._wsConnected) return;
        this._wsRetryMs = WS_RETRY_MIN_MS;
        if (this._wsTimer) { clearTimeout(this._wsTimer); this._wsTimer = null; }
        this.connectWs();
      };
      window.addEventListener("online", this._wsOnlineHandler);
      if (!window.__MC_ON_AUTH_REFRESHED__) {
        window.__MC_ON_AUTH_REFRESHED__ = () => {
          this._wsRetryMs = WS_RETRY_MIN_MS;
          this._ws1006Streak = 0;
          if (!this._wsClosed) this.connectWs();
          for (const fn of this._authRefreshedListeners) { try { fn(); } catch (_) {} }
        };
      }
    }
    let wsUrl = "";
    try {
      const baseDir = resolveAppBaseDirUrl(window.location) || window.location.href;
      const resolved = new URL("./ws", baseDir);
      resolved.protocol = resolved.protocol === "https:" ? "wss:" : "ws:";
      resolved.searchParams.set("scope", this._scope);
      wsUrl = resolved.toString();
    } catch (_) {
      const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
      wsUrl = `${wsProto}//${window.location.host}/ws?scope=${encodeURIComponent(this._scope)}`;
    }

    try {
      const ws = new WebSocket(wsUrl);
      this._ws = ws;

      ws.addEventListener("open", () => {
        if (this._ws !== ws) return;
        this._wsConnected = true;
        this._wsRetryMs = WS_RETRY_MIN_MS;
        this._ws1006Streak = 0;
        this._emitWs({ type: "ws_status", data: { connected: true } });
      });

      ws.addEventListener("message", (evt) => {
        if (this._ws !== ws) return;
        try {
          const msg = JSON.parse(evt.data);
          if (msg && msg.type) {
            this._emitWs(msg);
          }
        } catch (_) {
          /* ignore malformed frames */
        }
      });

      ws.addEventListener("close", (evt) => {
        if (this._ws !== ws) return;
        this._wsConnected = false;
        this._emitWs({ type: "ws_status", data: { connected: false } });
        if (evt?.code === 4401 || evt?.code === 1008) this._notifyAndroidSessionRefresh();
        else if (evt?.code === 1006) { this._ws1006Streak += 1; void this.probeAuthPing(); }
        this._scheduleReconnect();
      });

      ws.addEventListener("error", () => {
        if (this._ws !== ws) return;
        this._wsConnected = false;
      });
    } catch (_) {
      this._scheduleReconnect();
    }
  }

  _scheduleReconnect() {
    if (this._wsClosed) return;
    if (this._wsTimer) clearTimeout(this._wsTimer);
    const jittered = Math.max(500, Math.round(this._wsRetryMs * (0.75 + Math.random() * 0.5)));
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
    if (typeof window !== "undefined" && this._wsOnlineHandler) {
      window.removeEventListener?.("online", this._wsOnlineHandler);
      this._wsOnlineHandler = null;
    }
    if (this._ws) {
      const oldWs = this._ws;
      this._ws = null;
      try {
        oldWs.close();
      } catch (_) {
        /* ignore */
      }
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
