/**
 * 陪伴地图 v2.8 · 轻量级实时 SSE 订阅器 + Dashboard 自适应事件轮询桥
 * ----------------------------------------------------------------------------
 * - 严格尊重反向代理子路径（如 `/map/`），自动拼接 `./api/events/stream`；
 *   在 Dashboard 沙盒内优先探测本机直连 `:18768` SSE，不可达时无缝切换至
 *   1.5s 自适应 `/page/events/poll?since_seq=N`（空闲/切出室内视图自动退避，后台静默暂停）。
 * - 订阅全部 16 类服务端标准实时事件：
 *   `presence_updated`, `mood_updated`, `art_job_updated`, `avatar_updated`,
 *   `album_updated`, `routine_moved`, `room_cobuild_delta`, `room_proposal_created`,
 *   `room_proposal_decided`, `indoor_layout_updated`, `world_updated`,
 *   `photo_pinned`, `memory_added`, `memory_deleted`, `itinerary_updated`, `user_device_update`。
 */

export const SSE_EVENT_TYPES = Object.freeze([
  "presence_updated",
  "presence_tick",
  "mood_updated",
  "art_job_updated",
  "avatar_updated",
  "album_updated",
  "routine_moved",
  "room_cobuild_delta",
  "room_interaction",
  "room_proposal_created",
  "room_proposal_decided",
  "indoor_layout_updated",
  "town_cobuild_delta",
  "town_layout_updated",
  "town_proposal_created",
  "world_updated",
  "photo_pinned",
  "photo_pin_updated",
  "photo_pin_deleted",
  "sleep_state_changed",
  "memory_added",
  "memory_deleted",
  "itinerary_updated",
  "user_device_update",
  "spatial_activity",
  "room_sync_updated",
  "ui_prefs_updated",
  "sync_required",
  "cocreate_proposal_created",
  "cocreate_proposal_decided",
  "cocreate_scene_delta",
  "cocreate_session_changed",
  "cocreate_rule_fired",
]);

const RETRY_MIN_MS = 1500;
const RETRY_MAX_MS = 24000;
export const FAST_POLL_INTERVAL_MS = 1500;
export const IDLE_POLL_INTERVAL_MS = 7500;

/**
 * 计算严格遵循当前路径前缀（如 `/map/`）或直连本机 `:18768` 的 SSE 订阅 URL。
 */
export function buildSseUrl(locationHref = "", scope = "private", directLoopbackBase = "", options = {}) {
  const cleanScope = String(scope || "").trim().toLowerCase() === "group" ? "group" : "private";
  const cleanDirect = String(directLoopbackBase || "").trim().replace(/\/+$/, "");
  if (/^http:\/\/127\.0\.0\.1:\d+$/i.test(cleanDirect)) {
    return `${cleanDirect}/api/events/stream?scope=${encodeURIComponent(cleanScope)}`;
  }
  const hasDashboardBridge =
    typeof window !== "undefined" &&
    Boolean(window.AstrBotPluginView || window.AstrBotPluginPage);
  const isOpaqueWin =
    typeof window !== "undefined" &&
    (window.origin === "null" ||
      window.location?.origin === "null" ||
      window.location?.protocol === "about:" ||
      window.location?.protocol === "blob:");
  const isDash = Boolean(options?.isDashboardHost) || hasDashboardBridge;
  const rawHref = String(locationHref || "").trim();
  const isOpaqueHref = /^(?:about:|blob:|data:|null$)/i.test(rawHref);
  if (isDash || isOpaqueWin || isOpaqueHref) {
    return "";
  }
  try {
    if (rawHref && /^https?:/i.test(rawHref)) {
      const base = new URL(rawHref);
      const pathname = base.pathname || "/";
      // Ensure directory-relative resolution even when visited as `/map` (no trailing slash)
      const dirHref = pathname.endsWith("/") || /\.[a-z0-9]+$/i.test(pathname)
        ? base.href
        : `${base.origin}${pathname}/${base.search}`;
      const resolved = new URL("./api/events/stream", dirHref);
      resolved.searchParams.set("scope", cleanScope);
      return resolved.toString();
    }
  } catch (_) {
    /* fallback below */
  }
  return `./api/events/stream?scope=${encodeURIComponent(cleanScope)}`;
}

function safeParseJson(raw) {
  if (typeof raw !== "string") return raw ?? null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    return JSON.parse(trimmed);
  } catch (_) {
    return { raw: trimmed };
  }
}

export class SseSyncClient {
  constructor({
    urlProvider,
    onEvent,
    onStatusChange,
    onAuthProbe = null,
    EventSourceImpl = typeof EventSource !== "undefined" ? EventSource : null,
    enabled = true,
  } = {}) {
    this._urlProvider = urlProvider;
    this._onEvent = onEvent;
    this._onStatusChange = onStatusChange;
    this._onAuthProbe = typeof onAuthProbe === "function" ? onAuthProbe : null;
    this._onBootIdChanged = typeof arguments[0]?.onBootIdChanged === "function" ? arguments[0].onBootIdChanged : null;
    this._isAuthBlocked = typeof arguments[0]?.isAuthBlocked === "function" ? arguments[0].isAuthBlocked : () => false;
    this._EventSource = EventSourceImpl;
    this._enabled = Boolean(enabled);
    this._es = null;
    this._connected = false;
    this._closed = false;
    this._pausedByWs = false;
    this._retryMs = RETRY_MIN_MS;
    this._retryTimer = null;
    this._boundUnload = null;
    this._boundOnline = null;
    this._boundOffline = null;
    this._boundVis = null;
    this._lastEventId = 0;
    this._serverBootId = "";
    this._errorStreak = 0;
  }

  get lastEventId() {
    return this._lastEventId;
  }

  resetCursorForBoot(newBootId = "") {
    this._lastEventId = 0;
    if (newBootId) this._serverBootId = String(newBootId).trim();
  }

  _checkBootId(data) {
    const bootId = String(data?.server_boot_id || "").trim();
    if (data?.seq_reset === true) {
      this._lastEventId = 0;
      this._onBootIdChanged?.(bootId || "seq_reset");
      return true;
    }
    if (!bootId) return false;
    if (!this._serverBootId) {
      this._serverBootId = bootId;
      return false;
    }
    if (this._serverBootId !== bootId) {
      this._serverBootId = bootId;
      this._lastEventId = 0;
      this._onBootIdChanged?.(bootId);
      return true;
    }
    return false;
  }

  _recordEventId(ev, data) {
    const rawId = ev?.lastEventId ?? data?.latest_seq;
    const parsed = Number(rawId);
    if (Number.isFinite(parsed) && parsed > this._lastEventId) {
      this._lastEventId = Math.floor(parsed);
    }
  }

  _appendLastEventId(url) {
    if (!url || this._lastEventId <= 0) return url;
    try {
      const parsed = new URL(url, typeof window !== "undefined" ? window.location?.href : "http://127.0.0.1/");
      parsed.searchParams.set("last_event_id", String(this._lastEventId));
      return parsed.toString();
    } catch (_) {
      const sep = url.includes("?") ? "&" : "?";
      return `${url}${sep}last_event_id=${this._lastEventId}`;
    }
  }

  _shouldUseCredentials(url) {
    if (typeof window === "undefined" || !url) return false;
    try {
      const parsed = new URL(url, window.location?.href);
      return parsed.origin === window.location?.origin;
    } catch (_) {
      return !/^https?:\/\//i.test(url);
    }
  }

  reconnectNow() {
    if (!this._enabled || this._closed) return false;
    this._pausedByWs = false;
    this._retryMs = RETRY_MIN_MS;
    this._errorStreak = 0;
    this._clearTimer();
    this._closeSourceOnly();
    return this.connect();
  }

  get connected() {
    return this._connected;
  }

  pauseForWs() {
    this._pausedByWs = true;
    this._clearTimer();
    this._closeSourceOnly();
    if (this._connected) {
      this._connected = false;
      this._onStatusChange?.(false);
    }
  }

  resumeAfterWs() {
    if (!this._pausedByWs) return;
    this._pausedByWs = false;
    if (!this._closed && this._enabled) {
      this._retryMs = RETRY_MIN_MS;
      this.connect();
    }
  }

  connect() {
    if (!this._enabled || this._closed || this._pausedByWs || this._isAuthBlocked()) return false;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
    if (!this._EventSource) return false;
    if (this._es && this._es.readyState !== 2) return true;

    const baseUrl = typeof this._urlProvider === "function" ? this._urlProvider() : "";
    if (!baseUrl) return false;
    const url = this._appendLastEventId(baseUrl);

    this._clearTimer();
    try {
      const es = new this._EventSource(url, { withCredentials: this._shouldUseCredentials(url) });
      this._es = es;

      es.addEventListener("open", () => {
        if (this._es !== es) return;
        this._connected = true;
        this._retryMs = RETRY_MIN_MS;
        this._errorStreak = 0;
        this._onStatusChange?.(true);
      });

      es.addEventListener("connected", (ev) => {
        if (this._es !== es) return;
        const data = safeParseJson(ev?.data);
        this._checkBootId(data);
        this._recordEventId(ev, data);
      });

      const dispatchNamed = (eventType) => (ev) => {
        if (this._es !== es) return;
        const data = safeParseJson(ev?.data);
        this._checkBootId(data);
        this._recordEventId(ev, data);
        this._onEvent?.({ type: eventType, data });
      };

      for (const evtName of SSE_EVENT_TYPES) {
        es.addEventListener(evtName, dispatchNamed(evtName));
      }

      es.addEventListener("message", (ev) => {
        if (this._es !== es) return;
        const payload = safeParseJson(ev?.data);
        const inner = payload?.data ?? payload;
        this._checkBootId(inner);
        this._recordEventId(ev, inner);
        if (payload && typeof payload === "object" && typeof payload.type === "string") {
          this._onEvent?.({ type: payload.type, data: inner });
        }
      });

      es.addEventListener("error", () => {
        if (this._es !== es) return;
        const wasConnected = this._connected;
        this._connected = false;
        this._errorStreak += 1;
        if (wasConnected) this._onStatusChange?.(false);
        this._closeSourceOnly();
        if (this._isAuthBlocked()) return;
        const isOffline = typeof navigator !== "undefined" && navigator.onLine === false;
        const isHidden = typeof document !== "undefined" && Boolean(document.hidden);
        if (!isOffline && !isHidden && this._onAuthProbe && this._errorStreak >= 1) {
          try {
            void this._onAuthProbe();
          } catch (_) {
            /* ignore probe errors */
          }
        }
        if (!isOffline && !this._isAuthBlocked()) this._scheduleReconnect();
      });

      if (typeof window !== "undefined" && !this._boundUnload) {
        this._boundUnload = () => this.disconnect();
        window.addEventListener("beforeunload", this._boundUnload);
      }
      if (typeof window !== "undefined" && !this._boundOnline && typeof window.addEventListener === "function") {
        this._boundOnline = () => {
          if (this._closed || this._pausedByWs || this._connected || !this._enabled || this._isAuthBlocked()) return;
          this._retryMs = RETRY_MIN_MS;
          this._clearTimer();
          this.connect();
        };
        window.addEventListener("online", this._boundOnline);
      }
      if (typeof window !== "undefined" && !this._boundOffline && typeof window.addEventListener === "function") {
        this._boundOffline = () => { this._clearTimer(); this._closeSourceOnly(); };
        window.addEventListener("offline", this._boundOffline);
      }
      if (typeof document !== "undefined" && !this._boundVis && typeof document.addEventListener === "function") {
        this._boundVis = () => {
          if (!document.hidden && !this._closed && !this._pausedByWs && !this._connected && this._enabled && !this._isAuthBlocked()) {
            this._retryMs = RETRY_MIN_MS;
            this._clearTimer();
            this.connect();
          }
        };
        document.addEventListener("visibilitychange", this._boundVis);
      }
      return true;
    } catch (_) {
      this._scheduleReconnect();
      return false;
    }
  }

  _closeSourceOnly() {
    if (this._es) {
      const oldEs = this._es;
      this._es = null;
      try {
        oldEs.close();
      } catch (_) {
        /* ignore */
      }
    }
  }

  _clearTimer() {
    if (this._retryTimer) {
      clearTimeout(this._retryTimer);
      this._retryTimer = null;
    }
  }

  _scheduleReconnect() {
    if (this._closed || !this._enabled || this._pausedByWs || this._isAuthBlocked()) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    this._clearTimer();
    const hiddenMul = typeof document !== "undefined" && document.hidden ? 2 : 1;
    const jittered = Math.max(500, Math.round(this._retryMs * hiddenMul * (0.75 + Math.random() * 0.5)));
    this._retryMs = Math.min(RETRY_MAX_MS, Math.round(this._retryMs * 1.7));
    this._retryTimer = setTimeout(() => {
      this._retryTimer = null;
      this.connect();
    }, jittered);
    this._retryTimer?.unref?.();
  }

  disconnect() {
    this._closed = true;
    this._pausedByWs = false;
    this._clearTimer();
    this._closeSourceOnly();
    if (this._connected) {
      this._connected = false;
      this._onStatusChange?.(false);
    }
    if (typeof window !== "undefined" && this._boundUnload) {
      window.removeEventListener("beforeunload", this._boundUnload);
      this._boundUnload = null;
    }
    if (typeof window !== "undefined" && this._boundOnline) {
      window.removeEventListener("online", this._boundOnline);
      this._boundOnline = null;
    }
    if (typeof window !== "undefined" && this._boundOffline) {
      window.removeEventListener("offline", this._boundOffline);
      this._boundOffline = null;
    }
    if (typeof document !== "undefined" && this._boundVis) {
      document.removeEventListener("visibilitychange", this._boundVis);
      this._boundVis = null;
    }
  }
}

/**
 * 将后端 SSE 事件安全合入前端 StateStore 与各控制器（缺省字段绝不崩溃）。
 */
export function routeSseEventToApp(app, store, msg) {
  if (!msg || !msg.type) return;
  const { type, data } = msg;
  const payload = data && typeof data === "object" ? data : {};

  if (type === "sync_required") {
    const nowTs = Date.now();
    const lastTs = Number(app?._lastSyncRequiredAt || 0);
    if (!app || nowTs - lastTs >= 3000) {
      if (app) app._lastSyncRequiredAt = nowTs;
      app?.refreshState?.({ silent: true });
    }
    return;
  }

  if (type === "presence_tick" || type === "presence_update" || type === "scene_update") {
    store.applyLivePatch(payload, type);
    return;
  }

  if (type === "location_enriched") {
    if (store.state?.scope === "group") return;
    store.applyLivePatch(payload, "location_enriched");
    return;
  }

  if (type === "presence_updated" || type === "routine_moved") {
    store.applyLivePatch(payload, type);
    if (type === "routine_moved") {
      const msgText =
        payload.message ||
        (payload.room_name
          ? `日程动态：${payload.schedule_label ? `「${payload.schedule_label}」· ` : ""}已漫步前往「${payload.room_name}」`
          : payload.place_name
          ? `日程动态：已前往「${payload.place_name}」`
          : "");
      if (msgText) app?.ui?.toast?.(String(msgText));
    }
    return;
  }

  if (type === "mood_updated") {
    if (payload.scene_snapshot) {
      store.applyLivePatch(payload, "mood_updated");
    } else if (store.state.scene_snapshot) {
      const prevLm = store.state.scene_snapshot.live_mood || {};
      const incomingManual =
        typeof payload.manual_override === "boolean"
          ? payload.manual_override
          : payload.source === "manual";
      // 严禁手动覆盖事件把 live_mood.synced 抹成 false（保证“恢复实时同步”按钮永不消失！）
      const nextSynced =
        payload.live_mood && typeof payload.live_mood.synced === "boolean"
          ? payload.live_mood.synced
          : incomingManual
          ? Boolean(prevLm.synced || payload.synced)
          : typeof payload.synced === "boolean"
          ? payload.synced
          : Boolean(prevLm.synced);
      const nextLm = payload.live_mood
        ? {
            ...prevLm,
            ...payload.live_mood,
            synced: nextSynced,
            manual_override:
              typeof payload.live_mood.manual_override === "boolean"
                ? payload.live_mood.manual_override
                : incomingManual,
          }
        : {
            ...prevLm,
            ...(payload.mood_summary !== undefined ? { mood_summary: payload.mood_summary } : {}),
            ...(payload.mood_axes ? { mood_axes: payload.mood_axes } : {}),
            ...(payload.source ? { source: payload.source } : {}),
            synced: nextSynced,
            manual_override: incomingManual,
          };
      const nextSnap = {
        ...store.state.scene_snapshot,
        ...(payload.mood ? { mood: payload.mood } : {}),
        ...(payload.mood_label ? { mood_label: payload.mood_label } : {}),
        ...(payload.custom_mood_note !== undefined ? { custom_mood_note: payload.custom_mood_note } : {}),
        live_mood: nextLm,
      };
      store.applyLivePatch({ scene_snapshot: nextSnap }, "mood_updated");
    }
    return;
  }

  if (type === "art_job_updated") {
    const job = payload.job || (payload.job_id ? payload : null);
    if (job) {
      app?.artJobTracker?.handleWsJobEvent?.(job);
    }
    return;
  }

  if (type === "avatar_updated") {
    if (payload.avatar) {
      store.applyLivePatch({ avatar: payload.avatar }, "avatar_updated");
      app?._hydrateAvatar?.(true);
    }
    if (
      payload.target === "user" ||
      "user_avatar_mode" in payload ||
      "user_avatar_url" in payload ||
      payload.user_avatar
    ) {
      app?.userAvatar?.refresh?.(true, payload);
    } else if (!payload.avatar) {
      app?._hydrateAvatar?.(true);
      app?.userAvatar?.refresh?.(true);
    }
    return;
  }

  if (type === "itinerary_updated") {
    if (app?.itineraryPanel?.applyPayload) app.itineraryPanel.applyPayload(payload);
    else app?.ensureCinemaControllers?.().then(() => app.itineraryPanel?.applyPayload?.(payload)).catch(() => {});
    return;
  }

  if (type === "album_updated") {
    if (Array.isArray(payload.entries)) {
      store.setAlbumEntries(payload.entries, "album_updated");
    } else if (payload.action === "deleted" || payload.deleted_id) {
      const delId = payload.deleted_id || payload.entry_id;
      if (delId) {
        const prev = store.state.album_entries || [];
        store.setAlbumEntries(
          prev.filter((e) => e.entry_id !== delId),
          "album_updated"
        );
      }
    } else if (payload.entry && payload.entry.entry_id) {
      const prev = store.state.album_entries || [];
      const filtered = prev.filter((e) => e.entry_id !== payload.entry.entry_id);
      store.setAlbumEntries([payload.entry, ...filtered], "album_updated");
    } else {
      app?.travelAlbum?.loadEntries?.({ silent: true });
    }
    return;
  }

  if (type === "room_cobuild_delta") {
    if (payload.indoor_space && typeof payload.indoor_space === "object") {
      store.applyLivePatch({ indoor_space: payload.indoor_space }, "room_cobuild_delta");
    }
    app?.indoorStudio?.handleCoBuildDelta?.(payload);
    return;
  }

  if (type === "room_proposal_created") {
    app?.indoorStudio?.handleProposalCreated?.(payload);
    return;
  }

  if (type === "room_proposal_decided") {
    app?.indoorStudio?.handleProposalDecided?.(payload);
    return;
  }

  if (type === "indoor_layout_updated") {
    if (payload.indoor_space && typeof payload.indoor_space === "object") {
      store.applyLivePatch({ indoor_space: payload.indoor_space }, "indoor_layout_updated");
    }
    app?.indoorStudio?.handleLayoutUpdated?.(payload);
    return;
  }

  if (type === "town_cobuild_delta") {
    if (payload.town_layout && typeof payload.town_layout === "object") {
      store.set({ town_layout: payload.town_layout }, "town_cobuild_delta");
    }
    app?.townStudio?.handleCoBuildDelta?.(payload);
    return;
  }

  if (type === "town_layout_updated") {
    if (payload.town_layout && typeof payload.town_layout === "object") {
      store.set({ town_layout: payload.town_layout }, "town_layout_updated");
    }
    app?.townStudio?.handleLayoutUpdated?.(payload);
    return;
  }

  if (type === "town_proposal_created") {
    app?.townStudio?.handleProposalCreated?.(payload);
    return;
  }

  if (type === "world_updated") {
    store.applyLivePatch(payload, "world_updated");
    return;
  }

  if (type === "photo_pinned") {
    const pin = payload.pin || (payload.pin_id ? payload : null);
    if (pin) {
      app?._mergePhotoPins?.([pin]);
      if (app?.photoWall?.isOpen) {
        app.photoWall.render?.(store.state);
      }
    }
    return;
  }

  if (type === "photo_pin_updated") {
    const pin = payload.pin || (payload.pin_id ? payload : null);
    if (pin && pin.pin_id) {
      const nextPins = (store.state.photo_pins || []).map((p) =>
        p && p.pin_id === pin.pin_id ? { ...p, ...pin } : p
      );
      const nextUnified = (store.state.unified_photos || []).map((u) =>
        u && (u.pin_id === pin.pin_id || u.photo_id === pin.pin_id) ? { ...u, caption: pin.caption ?? u.caption } : u
      );
      store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_updated");
      if (app?.photoWall?.isOpen) app.photoWall.render?.(store.state);
    }
    return;
  }

  if (type === "photo_pin_deleted") {
    const delId = String(payload.pin_id || payload.photo_id || "").trim();
    if (delId) {
      const nextPins = (store.state.photo_pins || []).filter((p) => p && p.pin_id !== delId);
      const nextUnified = (store.state.unified_photos || []).filter(
        (u) => u && u.pin_id !== delId && u.photo_id !== delId
      );
      store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_deleted");
      if (app?.photoWall?.isOpen) app.photoWall.render?.(store.state);
    }
    return;
  }

  if (type === "sleep_state_changed") {
    if (payload.presence || payload.scene_snapshot) {
      store.applyLivePatch(payload, "sleep_state_changed");
    }
    return;
  }

  if (type === "memory_added") {
    const mem = payload.memory || (payload.memory_id ? payload : null);
    if (mem && mem.memory_id) {
      const prev = store.state.place_memories || [];
      if (!prev.some((m) => m.memory_id === mem.memory_id)) {
        store.set({ place_memories: [mem, ...prev] }, "memory_added");
      }
    }
    return;
  }

  if (type === "memory_deleted") {
    const delId = payload.memory_id || payload.deleted_id;
    if (delId) {
      const prev = store.state.place_memories || [];
      store.set(
        { place_memories: prev.filter((m) => m.memory_id !== delId) },
        "memory_deleted"
      );
    }
    return;
  }

  if (type === "user_device_update") {
    if (store.state.scope === "group") return;
    store.applyLivePatch(payload, "user_device_update");
    return;
  }

  if (type === "spatial_activity") {
    if (store.state.scope === "group") return;
    store.applyLivePatch(payload, "spatial_activity");
    return;
  }

  if (type === "room_sync_updated") {
    const syncDoc = payload.cottage_room_sync || payload.room_sync;
    if (syncDoc && typeof syncDoc === "object") {
      store.applyLivePatch({ cottage_room_sync: syncDoc }, "room_sync_updated");
    }
    return;
  }

  if (type === "ui_prefs_updated") {
    store.applyUiPrefs?.(payload, "ui_prefs_sse");
    const nextLayer = String(payload?.map_layer_mode || "").trim().toLowerCase();
    if (
      nextLayer &&
      store.state?.mapSubView !== "custom" &&
      app?.mapEngine &&
      app.mapEngine.currentLayerMode !== nextLayer
    ) {
      app.mapEngine.setMapLayerMode?.(nextLayer, { silent: true, persistServer: false });
    }
    return;
  }

  if (
    type === "cocreate_proposal_created" ||
    type === "cocreate_proposal_decided" ||
    type === "cocreate_scene_delta" ||
    type === "cocreate_session_changed" ||
    type === "cocreate_rule_fired"
  ) {
    if (store.state.scope === "group") return;
    app?.cocreateStudio?.handleSseEvent?.(type, payload);
  }
}

/**
 * AstrBot Dashboard 沙盒内自适应事件轮询器（`GET /page/events/poll?since_seq=N`）：
 * - 当室内 3D / 共筑面板打开时以 1.5s 极速轮询捕获 Bot 实时共筑与提案；
 * - 切离室内视图或页面空闲时自动退避至 7.5s；标签页隐藏或直连 SSE 已连通时自动暂停。
 */
export class DashboardEventPoller {
  constructor({
    pollFn,
    onEvent,
    isFastMode = () => false,
    isPaused = () => false,
    fastMs = FAST_POLL_INTERVAL_MS,
    idleMs = IDLE_POLL_INTERVAL_MS,
  } = {}) {
    this._pollFn = pollFn;
    this._onEvent = onEvent;
    this._isFastMode = isFastMode;
    this._isPaused = isPaused;
    this._fastMs = Math.max(400, Number(fastMs) || FAST_POLL_INTERVAL_MS);
    this._idleMs = Math.max(this._fastMs, Number(idleMs) || IDLE_POLL_INTERVAL_MS);
    this._sinceSeq = 0;
    this._serverBootId = "";
    this._onBootIdChanged = typeof arguments[0]?.onBootIdChanged === "function" ? arguments[0].onBootIdChanged : null;
    this._initialized = false;
    this._running = false;
    this._inflight = false;
    this._timer = null;
    this._failCount = 0;
    this._boundVis = null;
  }

  get lastSeq() {
    return this._sinceSeq;
  }

  start() {
    if (this._running || typeof this._pollFn !== "function") return false;
    this._running = true;
    if (typeof document !== "undefined" && !this._boundVis) {
      this._boundVis = () => {
        if (!document.hidden && this._running) this.nudge();
      };
      document.addEventListener("visibilitychange", this._boundVis);
    }
    this._schedule(250);
    return true;
  }

  nudge() {
    if (!this._running) return;
    this._clearTimer();
    this._schedule(150);
  }

  stop() {
    this._running = false;
    this._clearTimer();
    if (typeof document !== "undefined" && this._boundVis) {
      document.removeEventListener("visibilitychange", this._boundVis);
      this._boundVis = null;
    }
  }

  _clearTimer() {
    if (this._timer !== null) {
      clearTimeout(this._timer);
      this._timer = null;
    }
  }

  _computeNextDelay() {
    const base = this._isFastMode() ? this._fastMs : this._idleMs;
    if (this._failCount <= 0) return base;
    return Math.min(24000, Math.round(base * Math.pow(1.6, Math.min(this._failCount, 4))));
  }

  _schedule(delayMs = null) {
    if (!this._running) return;
    this._clearTimer();
    const ms = delayMs !== null ? delayMs : this._computeNextDelay();
    this._timer = setTimeout(() => {
      this._timer = null;
      this.pollOnce();
    }, ms);
    this._timer?.unref?.();
  }

  async pollOnce() {
    if (!this._running) return { skipped: true };
    const hidden = typeof document !== "undefined" && Boolean(document.hidden);
    if (hidden || this._isPaused() || this._inflight) {
      this._schedule(this._idleMs);
      return { skipped: true };
    }
    this._inflight = true;
    try {
      const res = await this._pollFn({ since_seq: this._sinceSeq, limit: 48 });
      this._failCount = 0;
      const incomingBoot = String(res?.server_boot_id || "").trim();
      if (res?.seq_reset === true) {
        this._sinceSeq = 0;
        this._onBootIdChanged?.(incomingBoot || "seq_reset");
      } else if (incomingBoot) {
        if (!this._serverBootId) this._serverBootId = incomingBoot;
        else if (this._serverBootId !== incomingBoot) {
          this._serverBootId = incomingBoot;
          this._sinceSeq = 0;
          this._onBootIdChanged?.(incomingBoot);
        }
      }
      const latest = Number(res?.latest_seq);
      const events = Array.isArray(res?.events) ? res.events : [];
      if (!this._initialized) {
        this._initialized = true;
        // 首次握手直接对齐服务端最新序列号，仅重放待处理提案类关键事件，避免重复弹出历史 Toast
        for (const ev of events) {
          const s = Number(ev?.seq || 0);
          if (s > this._sinceSeq) this._sinceSeq = s;
          if (
            ev?.type === "room_proposal_created" ||
            ev?.type === "town_proposal_created" ||
            ev?.type === "cocreate_proposal_created"
          ) {
            this._onEvent?.({ type: ev.type, data: ev.data ?? {}, seq: s });
          }
        }
        if (Number.isFinite(latest) && latest > this._sinceSeq) this._sinceSeq = latest;
      } else {
        for (const ev of events) {
          const s = Number(ev?.seq || 0);
          if (s <= this._sinceSeq) continue;
          this._sinceSeq = s;
          if (ev?.type) this._onEvent?.({ type: ev.type, data: ev.data ?? {}, seq: s });
        }
        if (Number.isFinite(latest) && latest > this._sinceSeq) this._sinceSeq = latest;
      }
      return { ok: true, count: events.length, latest_seq: this._sinceSeq };
    } catch (_) {
      this._failCount += 1;
      return { ok: false };
    } finally {
      this._inflight = false;
      this._schedule();
    }
  }
}

/**
 * 统一挂载独立端 WebSocket/SSE 与 Dashboard 沙盒（优先直连本机 `:18768` SSE → 回退 1.5s 自适应轮询）。
 */
export function setupAdaptiveRealtimeSync(app, store, apiClient) {
  const isDashboard = Boolean(apiClient?.isDashboardHost);

  const sseClient = new SseSyncClient({
    enabled: !isDashboard,
    urlProvider: () =>
      buildSseUrl(
        typeof window !== "undefined" ? window.location?.href : "",
        store.state.scope,
        apiClient.directLoopbackBase || "",
        { isDashboardHost: isDashboard }
      ),
    onStatusChange: (connected) => store.set({ sseConnected: Boolean(connected) }, "sse_status"),
    onAuthProbe: () => apiClient?.probeAuthPing?.(),
    isAuthBlocked: () => Boolean(apiClient?.isAuthCircuitOpen),
    onBootIdChanged: (bootId) => {
      if (bootId) apiClient?.observeServerBootId?.(bootId);
      app?.refreshState?.({ silent: true });
    },
    onEvent: (msg) => routeSseEventToApp(app, store, msg),
  });
  app.sseClient = sseClient;

  if (typeof apiClient?.onAuthRefreshed === "function") {
    apiClient.onAuthRefreshed(() => {
      if (!isDashboard && !apiClient.isWsConnected) {
        sseClient.reconnectNow();
      }
      app?.refreshState?.({ silent: true });
    });
  }

  const poller = new DashboardEventPoller({
    pollFn: (params) => apiClient.pollEvents({ ...params, scope: store.state.scope }),
    onEvent: (msg) => routeSseEventToApp(app, store, msg),
    onBootIdChanged: (bootId) => {
      if (bootId) apiClient?.observeServerBootId?.(bootId);
      app?.refreshState?.({ silent: true });
    },
    isFastMode: () =>
      store.state.activeView === "indoor" ||
      Boolean(app.indoorStudio?.isActive?.()) ||
      Boolean(app.townStudio?.isOpen?.()) ||
      Boolean(app.cocreateStudio?.isOpen),
    isPaused: () => Boolean(app.sseClient?.connected || apiClient.isWsConnected || apiClient?.isAuthCircuitOpen),
  });
  app.dashboardEventPoller = poller;

  if (typeof apiClient?.onServerBootIdChanged === "function") {
    apiClient.onServerBootIdChanged((newBootId) => {
      sseClient.resetCursorForBoot(newBootId);
      poller._sinceSeq = 0;
      poller._serverBootId = String(newBootId || "").trim();
      app?.refreshState?.({ silent: true });
    });
  }

  if (app && !app._lifecycleTeardownBound && typeof window !== "undefined") {
    app._lifecycleTeardownBound = true;
    app.destroy = () => {
      if (app._pollTimer) { clearInterval(app._pollTimer); app._pollTimer = null; }
      sseClient.disconnect?.();
      poller.stop?.();
      apiClient?.disconnectWs?.();
      app.mapEngine?.destroy?.();
      app.mobileUx?.mapHud?.destroy?.();
      app.mobileMapHud?.destroy?.();
      app.vnStage?.destroy?.();
      app.customCanvas?.destroy?.();
      app.indoorRenderer?.dispose?.();
      app.ecosystemBridge?.unmount?.();
    };
    window.addEventListener("pagehide", app.destroy);
    window.addEventListener("beforeunload", app.destroy);
  }

  if (!isDashboard) {
    if (typeof apiClient?.onWsEvent === "function") {
      apiClient.onWsEvent((msg) => {
        if (msg?.type !== "ws_status") return;
        if (msg.data?.connected) sseClient.pauseForWs();
        else sseClient.resumeAfterWs();
      });
    }
    if (apiClient?.isWsConnected) sseClient.pauseForWs();
    else sseClient.connect();
    return { sseClient, poller };
  }

  // Dashboard 沙盒：优先 600ms 静默探测本机 `:18768` 直连 SSE，不可达时启用 1.5s 自适应 `/page/events/poll`
  const tryConnectDirectSse = (directBase) => {
    if (!directBase) return false;
    apiClient.setDirectLoopbackBase(directBase);
    sseClient._enabled = true;
    return sseClient.connect();
  };

  if (apiClient.directLoopbackBase) {
    tryConnectDirectSse(apiClient.directLoopbackBase);
  } else {
    const port = Number(store.state.standalone_port ?? store.state.config?.standalone_port) || 18768;
    const enabled = (store.state.standalone_enabled ?? store.state.config?.standalone_enabled) !== false;
    import("./map-tile-transport.js?v=1.0.0")
      .then(({ probeDirectLoopbackBase }) =>
        probeDirectLoopbackBase({ standalonePort: port, standaloneEnabled: enabled })
      )
      .then((directBase) => {
        if (!tryConnectDirectSse(directBase)) poller.start();
      })
      .catch(() => poller.start());
  }
  // 同时预热兜底轮询（直连 SSE 连通后 isPaused 会自动静默跳过网络请求）
  poller.start();
  return { sseClient, poller };
}
