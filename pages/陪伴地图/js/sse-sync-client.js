/** 独立页 WebSocket/SSE 与 Dashboard 轮询自适应实时同步模块 */

import { progressDecision } from "./transit-progress.js";
import { applyMemoryChange, memoryKey } from "./memory-records.js";

export const SSE_EVENT_TYPES = Object.freeze([
  "presence_updated", "presence_update", "scene_update", "backdrop_update", "quota_update",
  "wishlist_updated", "location_enriched", "art_job_update", "presence_tick", "mood_updated",
  "art_job_updated", "avatar_updated", "album_updated", "routine_moved", "room_cobuild_delta",
  "room_interaction", "room_proposal_created", "room_proposal_decided", "indoor_layout_updated",
  "town_cobuild_delta", "town_layout_updated", "town_proposal_created", "world_updated",
  "photo_pinned", "photo_pin_updated", "photo_pin_deleted", "sleep_state_changed", "memory_added",
  "memory_deleted", "itinerary_updated", "user_device_update", "spatial_activity",
  "story_arc_updated", "room_sync_updated", "ui_prefs_updated", "step_fog_unlocked",
  "legacy_claimed", "sync_required",
  "resync_required",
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
    return null;
  }
}

export class SseSyncClient {
  constructor({
    urlProvider,
    onEvent,
    onStatusChange,
    onAuthProbe = null,
    onHandshake = null,
    onBootIdChanged = null,
    isAuthBlocked = () => false,
    EventSourceImpl = typeof EventSource !== "undefined" ? EventSource : null,
    enabled = true,
  } = {}) {
    this._urlProvider = urlProvider;
    this._onEvent = onEvent;
    this._onStatusChange = onStatusChange;
    this._onAuthProbe = typeof onAuthProbe === "function" ? onAuthProbe : null;
    this._onHandshake = onHandshake;
    this._onBootIdChanged = onBootIdChanged;
    this._isAuthBlocked = isAuthBlocked;
    this._EventSource = EventSourceImpl;
    this._enabled = Boolean(enabled);
    this._es = null;
    this._connected = false;
    this._closed = false;
    this._pausedByWs = false;
    this._retryMs = RETRY_MIN_MS;
    this._retryTimer = null;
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

  advanceCursor(value) {
    const seq = Number(value);
    if (Number.isSafeInteger(seq) && seq > this._lastEventId) this._lastEventId = seq;
  }

  _appendLastEventId(url) {
    const params = new URLSearchParams();
    if (this._lastEventId > 0) params.set("last_event_id", this._lastEventId);
    if (this._serverBootId) params.set("server_boot_id", this._serverBootId);
    return params.size ? url + (url.includes("?") ? "&" : "?") + params : url;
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
  }

  resumeAfterWs() {
    if (!this._pausedByWs) return;
    this._pausedByWs = false;
    if (!this._closed && this._enabled) {
      this._retryMs = RETRY_MIN_MS;
      this.connect();
    }
  }

  _bindLifecycle() {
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
  }

  connect() {
    if (this._enabled && !this._closed) this._bindLifecycle();
    if (!this._enabled || this._closed || this._pausedByWs || this._isAuthBlocked()) return false;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return false;
    if (!this._EventSource) return false;
    if (this._es && this._es.readyState !== 2) return true;
    if (this._es) this._closeSourceOnly();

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
        if (!data || this._checkBootId(data)) return;
        // latest_seq is the head of the queue, not the last delivered replay.
        this._onHandshake?.(data);
        if (!data.replayed) this.advanceCursor(ev?.lastEventId || data.latest_seq);
      });

      const dispatch = name => ev => {
        if (this._es !== es) return;
        const raw = safeParseJson(ev?.data);
        const data = name ? raw : raw?.data ?? raw;
        const type = name || raw?.type;
        if (!type || !data || typeof data !== "object" || this._checkBootId(data)) return;
        const seq = Number(ev?.lastEventId || raw?.seq) || 0;
        if (type !== "sync_required" && seq && seq <= this._lastEventId) return;
        this._onEvent?.({ type, data, seq });
        this.advanceCursor(seq);
      };
      for (const name of SSE_EVENT_TYPES) es.addEventListener(name, dispatch(name));
      es.addEventListener("message", dispatch());

      es.addEventListener("error", () => {
        if (this._es !== es) return;
        this._errorStreak += 1;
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

      return true;
    } catch (_) {
      this._scheduleReconnect();
      return false;
    }
  }

  _closeSourceOnly() {
    const connected = this._connected;
    this._connected = false;
    if (this._es) {
      const oldEs = this._es;
      this._es = null;
      try {
        oldEs.close();
      } catch (_) {
        /* ignore */
      }
    }
    if (connected) this._onStatusChange?.(false);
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
  if (type === "ws_status" || (payload.role_id && store.target?.role_id && payload.role_id !== store.target.role_id)) return;
  if (store.accepts && !store.accepts(payload)) {
    if (["scene_update", "world_updated", "presence_updated"].includes(type)) app?.refreshState?.({ silent: true });
    return;
  }
  if (app?._acceptMapEvent && !app._acceptMapEvent(msg)) return;
  if (type === "backdrop_update") {
    store.applyLivePatch(payload, type);
    app?.hydrateWorldBackdrops?.();
    return;
  }
  if (type === "quota_update") {
    store.set({ quota: { ...store.state.quota, ...(payload.quota || payload) } }, "quota");
    return;
  }
  if (type === "wishlist_updated") {
    if (store.state.scope === "group") return;
    if (payload.sync_required) app?.refreshState?.({ silent: true });
    else store.applyLivePatch(payload, type);
    return;
  }

  if (type === "sync_required") {
    const nowTs = Date.now();
    const lastTs = Number(app?._lastSyncRequiredAt || 0);
    if (!app || nowTs - lastTs >= 3000) {
      if (app) app._lastSyncRequiredAt = nowTs;
      app?.refreshState?.({ silent: true });
    }
    return;
  }

  if (["presence_tick", "presence_update", "presence_updated", "scene_update"].includes(type)) {
    const progress = payload.transit_progress;
    const partial = progress != null && !payload.scene_snapshot && !payload.places && !payload.indoor_spaces && !payload.world;
    if (partial) {
      const decision = progressDecision(store.state, payload);
      if (decision === "ignore") return;
      if (decision === "refresh") {
        if (app && app._transitRead !== store.target) {
          const target = store.target;
          app._transitRead = target;
          const clear = () => { if (app._transitRead === target) app._transitRead = null; };
          Promise.resolve(app.refreshState?.({ silent: true })).then(clear, clear);
        }
        return;
      }
    }
    const reason = partial ? "presence_tick" : type === "presence_tick" ? "presence_updated" : type;
    store.applyLivePatch(payload, reason);
    if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
      void app?._hydrateSceneArt?.(false);
    }
    return;
  }

  if (type === "location_enriched") {
    if (store.state?.scope === "group") return;
    store.applyLivePatch(payload, "location_enriched");
    if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
      void app?._hydrateSceneArt?.(false);
    }
    return;
  }

  if (type === "routine_moved") {
    store.applyLivePatch(payload, type);
    if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
      void app?._hydrateSceneArt?.(false);
    }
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
      if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
        void app?._hydrateSceneArt?.(false);
      }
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

  if (type === "art_job_updated" || type === "art_job_update") {
    const job = payload.job || (payload.job_id ? payload : null);
    if (job && store.state.scope !== "group") {
      app?.artJobTracker?.handleWsJobEvent?.(job);
    }
    return;
  }

  if (type === "avatar_updated") {
    if (!store.accepts(payload) || store.state.scope === "group") return;
    // Events announce a change. Only a fresh read may replace a confirmed image or mode.
    if (!payload.sync_required && payload.target === "user" && payload.user_avatar_mode === store.state.config?.user_avatar_mode) {
      app?.userAvatar?.refresh?.(true);
    } else {
      app?.refreshState?.({ silent: true, full: false });
    }
    return;
  }

  if (type === "itinerary_updated") {
    if (app?.itineraryPanel?.applyPayload) app.itineraryPanel.applyPayload(payload);
    else app?.ensureCinemaControllers?.().then(() => app.itineraryPanel?.applyPayload?.(payload)).catch(() => {});
    return;
  }

  if (type === "album_updated") {
    if (store.state.scope === "group" || !store.accepts(payload)) return;
    if (payload.action === "deleted" || payload.deleted_id) {
      store.removeAlbumEntry(payload.deleted_id || payload.entry_id);
    } else if (Array.isArray(payload.entries)) {
      store.setAlbumEntries(payload.entries, "album_updated");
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
    if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
      void app?._hydrateSceneArt?.(false);
    }
    return;
  }

  if (type === "photo_pinned") {
    const pin = payload.pin || (payload.pin_id ? payload : null);
    if (pin) {
      if (!pin.thumb_ref && !pin.data_url) {
        if (store.state.scope !== "group" && store.accepts(payload)) {
          void app?.refreshState?.({ silent: true });
        }
        return;
      }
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
      if (!pin.thumb_ref && !pin.data_url && !pin.caption) {
        if (store.state.scope !== "group" && store.accepts(payload)) {
          void app?.refreshState?.({ silent: true });
        }
        return;
      }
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
      if (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc) {
        void app?._hydrateSceneArt?.(false);
      }
    }
    return;
  }

  if (type === "memory_added" || type === "memory_deleted") {
    const item = payload.memory || payload;
    if (store.state.scope === "group" || !item ||
        [item, payload].some(row => row.world_id && row.world_id !== store.target?.world_id ||
          row.role_id && row.role_id !== store.target?.role_id)) return;
    const row = item.deleted_id ? { ...item, memory_id: item.deleted_id } : item;
    if (!memoryKey(row) || (type === "memory_added" && !row.content && !row.text && !row.summary)) {
      // Private notices identify a change, they do not carry the journal entry.
      void app?.refreshState?.({ silent: true });
    } else {
      const record = row.text && !row.content ? { ...row, content: row.text } : row;
      applyMemoryChange(store, record, type === "memory_deleted");
    }
    return;
  }

  if (type === "user_device_update") {
    if (store.state.scope === "group") return;
    if (payload.sync_required || !payload.user_live_context && !payload.user_home) {
      store.clearDeviceLocation?.();
      if (app) {
        app._deviceGeneration = (app._deviceGeneration || 0) + 1;
        clearTimeout(app._deviceRefreshTimer);
        const target = store.target;
        app._deviceRefreshTimer = setTimeout(() => {
          if (target === store.target) app.refreshState?.({ silent: true });
        }, 40);
      }
    } else store.applyLivePatch(payload, "user_device_update");
    return;
  }

  if (type === "spatial_activity") {
    if (store.state.scope === "group") return;
    if ("spatial_activity" in payload) store.applyLivePatch(payload, "spatial_activity");
    app?.refreshState?.({ silent: true });
    return;
  }

  if (type === "story_arc_updated") {
    if (store.state.scope === "group") return;
    if (payload && typeof payload === "object") {
      store.applyLivePatch({ story_arc: payload }, "story_arc_updated");
    }
    return;
  }

  if (type === "step_fog_unlocked") {
    if (store.state.scope === "group") return;
    const newly = Array.isArray(payload.newly_unlocked) ? payload.newly_unlocked : [];
    const names = newly.map((x) => x?.place_name || x?.name).filter(Boolean).slice(0, 2).join("、");
    if (newly.length > 0) {
      app?.ui?.toast?.(names ? `✨ 步数点亮新地标：${names}` : `✨ 步数里程碑点亮了 ${newly.length} 处迷雾地标`, "ok");
    }
    void app?.refreshState?.({ silent: true });
    return;
  }

  if (type === "legacy_claimed") {
    if (store.state.scope === "group") return;
    const n = Number(payload.claimed_total ?? payload.claimed ?? 0) || 0;
    if (n > 0) app?.ui?.toast?.(`✨ 已找回 ${n} 条历史足迹与旅途画作`, "ok");
    store.set({ unclaimed_legacy_footprints: { total: 0, can_claim: false } }, "legacy_claimed");
    void app?.refreshState?.({ silent: true });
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
    onBootIdChanged = null,
    onSyncRequired = onBootIdChanged,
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
    this._onSyncRequired = onSyncRequired;
    this._generation = 0;
    this._running = false;
    this._inflight = false;
    this._timer = null;
    this._failCount = 0;
    this._boundVis = null;
  }

  get lastSeq() {
    return this._sinceSeq;
  }

  get healthy() {
    return this._running && !this._failCount;
  }

  resetCursorForBoot(bootId, since = 0) {
    this._generation++;
    this._serverBootId = String(bootId || "");
    this._sinceSeq = Number(since) || 0;
  }

  advanceCursor(value) {
    const seq = Number(value);
    if (Number.isSafeInteger(seq) && seq > this._sinceSeq) this._sinceSeq = seq;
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
    this._generation++;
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
    const raw = Math.min(24000, Math.round(base * Math.pow(1.6, Math.min(this._failCount, 4))));
    return Math.max(400, Math.round(raw * (0.75 + Math.random() * 0.5)));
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

  async pollOnce({ catchUp = false } = {}) {
    if ((!this._running || this._isPaused() || globalThis.document?.hidden) && !catchUp) {
      this._schedule(this._idleMs);
      return { skipped: true };
    }
    if (this._inflight) return this._inflight;
    this._inflight = this._readPages(this._generation, catchUp);
    try {
      return await this._inflight;
    } finally {
      this._inflight = null;
      this._schedule();
    }
  }

  async _readPages(generation, catchUp) {
    let count = 0;
    try {
      // A bounded burst drains the ring without starving input under continuous updates.
      for (let page = 0; page < 4; page++) {
        const since = this._sinceSeq;
        const res = await this._pollFn({ since_seq: since, limit: 48, server_boot_id: this._serverBootId });
        if (generation !== this._generation || (!catchUp && this._isPaused())) return { skipped: true };
        const boot = String(res?.server_boot_id || "");
        if (res?.sync_required || res?.seq_reset || (boot && this._serverBootId && this._serverBootId !== boot)) {
          await this._onSyncRequired?.(boot);
          return { sync_required: true };
        }
        if (!Array.isArray(res?.events)) throw new Error("事件列表不完整。");
        if (boot) this._serverBootId = boot;
        for (const ev of res.events) {
          if (generation !== this._generation) return { skipped: true };
          const seq = Number(ev?.seq);
          if (!Number.isSafeInteger(seq) || !ev.type) throw new Error("事件格式不完整。");
          if (seq <= this._sinceSeq) continue;
          this._onEvent?.({ type: ev.type, data: ev.data ?? {}, seq });
          this.advanceCursor(seq);
          count++;
        }
        // Invisible events can advance next_seq. head_seq may include unread pages.
        this.advanceCursor(res.next_seq ?? (!res.has_more ? res.latest_seq : undefined));
        this._failCount = 0;
        if (!res.has_more) return { ok: true, count, latest_seq: this._sinceSeq };
        if (this._sinceSeq <= since) throw new Error("未能继续读取事件。");
      }
      return { ok: true, count, has_more: true, latest_seq: this._sinceSeq };
    } catch (_) {
      this._failCount++;
      return { ok: false };
    }
  }

}

// A Dashboard and its loopback service may belong to different sessions.
async function verifiedLoopback(store, apiClient, target) {
  const scope = store.state.client_scope;
  if (target.scope !== "private" || !scope || store.state.renderTier === "text") return "";
  let base = apiClient.directLoopbackBase;
  if (!base) {
    const { probeDirectLoopbackBase } = await import("./map-tile-transport.js?v=1.3.1");
    base = await probeDirectLoopbackBase({
      standalonePort: store.state.standalone_port ?? store.state.config?.standalone_port,
      standaloneEnabled: (store.state.standalone_enabled ?? store.state.config?.standalone_enabled) !== false,
    });
  }
  if (store.target !== target || !base || apiClient.isAuthCircuitOpen) return "";
  const url = new URL("/api/auth/ping", base);
  url.searchParams.set("scope", target.scope);
  url.searchParams.set("role_id", target.role_id);
  const response = await fetch(url, { cache: "no-store", credentials: "omit", signal: AbortSignal.timeout(3000) });
  if (!response.ok) return "";
  const { data } = await response.json();
  return data?.authenticated === true && data.client_scope === scope ? base : "";
}

function setupTarget(app, store, apiClient, target) {
  const dashboard = apiClient.isDashboardHost;
  let retired = false, direct = "", boot = store.state.server_boot_id || "";
  let retryTimer = null, failureCount = 0;
  let cursor = Number(store.state.latest_sse_seq || 0), needsFull = false, read = null;
  const active = () => !retired && store.target === target && !app._sessionPaused && !apiClient.isAuthCircuitOpen;
  const online = () => globalThis.navigator?.onLine !== false;
  const queued = [], seen = new Set();
  function advance(seq) {
    if (!Number.isSafeInteger(seq) || seq <= cursor) return;
    cursor = seq;
    poller.advanceCursor(seq);
    sseClient.advanceCursor(seq);
  }

  const receive = message => {
    if (active()) routeSseEventToApp(app, store, message);
  };
  const poller = app.dashboardEventPoller = new DashboardEventPoller({
    pollFn: params => apiClient.pollEvents({ ...params, ...target }),
    onEvent: msg => receive({ ...msg, replay: true }),
    onSyncRequired: () => { needsFull = true; if (!read) return recover(true); },
    isFastMode: () => store.state.activeView === "indoor" || app.indoorStudio?.isActive?.() ||
      app.townStudio?.isOpen?.() || !!app.cocreateStudio?.isOpen,
    isPaused: () => !active() || !online() || !!read || sseClient.connected || apiClient.isWsConnected,
  });
  function handshake(data) {
    if (!active()) return;
    if (data?.server_boot_id && boot && data.server_boot_id !== boot) return recover(true);
    if (!data?.replayed && data?.latest_seq > cursor) return recover(false);
  }
  const sseClient = app.sseClient = new SseSyncClient({
    enabled: !dashboard,
    urlProvider: () => {
      const url = dashboard ? buildSseUrl("", target.scope, direct) : apiClient.getSseStreamUrl();
      if (!url) return "";
      const params = new URLSearchParams();
      for (const key of ["role_id", "world_id"]) if (target[key]) params.set(key, target[key]);
      return url + "&" + params;
    },
    onStatusChange: connected => {
      if (!active()) return;
      store.set({ sseConnected: connected }, "sse_status");
      if (!connected && dashboard) poller.nudge();
    },
    onAuthProbe: () => !dashboard && active() && apiClient.probeAuthPing(),
    isAuthBlocked: () => !active(),
    onHandshake: handshake,
    onBootIdChanged: () => recover(true),
    onEvent: receive,
  });
  poller.resetCursorForBoot(boot, cursor);
  sseClient.resetCursorForBoot(boot);
  sseClient.advanceCursor(cursor);

  function recover(full = false) {
    needsFull ||= full;
    if (!active() || !online() || read) return read;
    clearTimeout(retryTimer);
    read = Promise.resolve().then(async () => {
      if (!active()) return;
      if (!boot || (!needsFull && !(await poller.pollOnce({ catchUp: true })).ok)) needsFull = true;
      if (active() && needsFull) {
        needsFull = false;
        if (!await app.refreshState({ silent: true })) needsFull = true;
      }
      if (active()) app._showSyncStatus(needsFull);
    }).finally(() => {
      read = null;
      if (!active()) return;
      if (needsFull && online()) {
        const baseDelay = Math.min(30000, 1500 * 2 ** Math.min(failureCount++, 5));
        const delay = Math.max(500, Math.round(baseDelay * (0.75 + Math.random() * 0.5)));
        retryTimer = setTimeout(() => recover(true), delay);
      } else {
        failureCount = 0;
        advance(poller.lastSeq);
      }
      for (const msg of queued.splice(0)) receive(msg);
    });
    return read;
  }

  app._acceptMapEvent = msg => {
    if (!active()) return false;
    const { type, data } = msg;
    if (type === "sync_required" || type === "resync_required") {
      void recover(true);
      return false;
    }
    if (read && !msg.replay) {
      if (queued.length < 128) queued.push(msg);
      else needsFull = true;
      return false;
    }
    const seq = Number(msg.seq || data?.seq), id = msg.event_id || data?.event_id;
    if (seq && seq <= cursor) return false;
    advance(seq);
    if (id) {
      if (seen.has(id)) return false;
      seen.add(id);
      if (seen.size > 256) seen.delete(seen.values().next().value);
    }
    return true;
  };
  const off = apiClient.onWsEvent(msg => {
    if (!active() || msg.type !== "ws_status") return;
    if (msg.data?.connected) {
      sseClient.pauseForWs();
      handshake(msg.data);
    } else {
      sseClient.resumeAfterWs();
      if (msg.data?.code === 1013) void recover(true);
    }
  });
  apiClient.setScope(target.scope);
  if (dashboard) {
    poller.start();
    Promise.resolve().then(() => verifiedLoopback(store, apiClient, target)).then(base => {
      if (!base || !active()) return;
      direct = base;
      sseClient._enabled = true;
      sseClient.connect();
    }).catch(() => { /* The authorized bridge stays active. */ });
  } else {
    apiClient.connectWs(target);
    sseClient.connect();
  }
  return {
    recover,
    adopt(snapshot) {
      if (snapshot.server_boot_id && boot && boot !== snapshot.server_boot_id) return app._switchMapTarget();
      boot ||= snapshot.server_boot_id || "";
      advance(Number(snapshot.latest_sse_seq));
    },
    close() {
      retired = true;
      clearTimeout(retryTimer);
      off();
      sseClient.disconnect();
      poller.stop();
      apiClient?.disconnectWs?.();
      queued.length = 0;
      seen.clear();
    },
  };
}

/** One owner for transport callbacks, account revalidation and history restoration. */
export function setupAdaptiveRealtimeSync(app, store, apiClient) {
  let session, destroyed = false, parked = false, validating = null;
  let lastUpdate = store.target.world_id ? Date.now() : 0;
  const button = document.getElementById("mc-sync-note");
  const root = document.documentElement;
  app._showSyncStatus = pending => {
    if (!pending && !app._sessionPaused && store.target.world_id) lastUpdate = Date.now();
    if (!button) return;
    button.hidden = !pending || apiClient.isAuthCircuitOpen;
    if (!button.hidden) {
      const time = lastUpdate && !app._sessionPaused ? new Date(lastUpdate).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
      button.textContent = time ? `上次更新 ${time} · 重新连接` : "暂未连上地图 · 点此重试";
      button.title = button.textContent;
    }
  };
  app._switchMapTarget = () => {
    session?.close();
    session = null;
    app._acceptMapEvent = () => false;
    if (!destroyed && !app._sessionPaused && !apiClient.isAuthCircuitOpen && store.target.world_id) {
      session = setupTarget(app, store, apiClient, store.target);
      app._showSyncStatus(false);
    }
  };
  app._adoptSnapshot = snap => {
    session?.adopt(snap);
    app._showSyncStatus(false);
  };
  const suspend = () => {
    app._sessionPaused = true;
    app._refreshing = null;
    validating = null;
    apiClient.invalidateSession();
    app._switchMapTarget();
    root.dataset.revalidating = "true";
    if (!parked) for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
    app._showSyncStatus(false);
  };
  const validate = () => {
    if (parked || destroyed || apiClient.isAuthCircuitOpen) return;
    suspend();
    if (globalThis.navigator?.onLine === false) {
      app._showSyncStatus(true);
      return;
    }
    const record = validating = {};
    void app.refreshState({ silent: true, revalidate: true }).then(data => {
      if (validating !== record) return;
      validating = null;
      if (!data) {
        app._showSyncStatus(true);
        return;
      }
      app._sessionPaused = false;
      delete root.dataset.revalidating;
      app._switchMapTarget();
    });
  };
  const online = () => {
    if (destroyed || apiClient.isAuthCircuitOpen || validating || parked) return;
    if (app._sessionPaused) return validate();
    if (session) return session.recover();
    return app.refreshState({ silent: true });
  };
  const offline = () => app._showSyncStatus(true);
  const pagehide = event => {
    if (!event.persisted) return app.destroy();
    parked = true;
    suspend();
  };
  const pageshow = event => {
    if (!event.persisted || !parked) return;
    parked = false;
    validate();
  };
  const offAuth = apiClient.onAuthRefreshed(validate);
  const offBlocked = apiClient.onAuthBlocked(suspend);
  apiClient.bindSessionSignals();
  app._validateMapSession = validate;
  button?.addEventListener("click", online);
  window.addEventListener("online", online);
  window.addEventListener("offline", offline);
  window.addEventListener("pagehide", pagehide);
  window.addEventListener("pageshow", pageshow);
  app.destroy = () => {
    if (destroyed) return;
    destroyed = true;
    suspend();
    if (app._pollTimer) { clearInterval(app._pollTimer); app._pollTimer = null; }
    button?.removeEventListener("click", online);
    window.removeEventListener("online", online);
    window.removeEventListener("offline", offline);
    window.removeEventListener("pagehide", pagehide);
    window.removeEventListener("pageshow", pageshow);
    offAuth();
    offBlocked();
    app._offWs?.();
    if (typeof app._offContext === "function") app._offContext();
    apiClient._unbindSessionSignals?.();
    app.artJobTracker?.destroy?.();
    app.mapEngine?.destroy?.();
    app.mobileUx?.mapHud?.destroy?.();
    app.mobileMapHud?.destroy?.();
    app.vnStage?.destroy?.();
    app.customCanvas?.destroy?.();
    app.indoorRenderer?.dispose?.();
    app.ecosystemBridge?.unmount?.();
  };
  app._switchMapTarget();
  if (apiClient.isAuthCircuitOpen) suspend();
  else if (globalThis.navigator?.onLine === false) offline();
}
