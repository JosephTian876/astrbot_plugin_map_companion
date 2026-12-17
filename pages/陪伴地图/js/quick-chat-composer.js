import { apiClient as defaultApiClient } from "./api-client.js";
import { observeScopedPreference, safeStorageGet, safeStorageRemove, safeStorageSet, store as defaultStore } from "./state-store.js";
import { requestId } from "./review-dialog.js";
import { createImeGuard } from "./ime-guard.js";

export const QUICK_CHAT_SYNC_QQ_STORAGE_KEY = "mc_quick_chat_sync_to_qq_v1";

const mounted = new WeakMap();
const drafts = new WeakMap();
const syncButtons = new Set();

function draftBook(store) {
  const state = store.state;
  const owner = JSON.stringify([state.scope, state.authEpoch, state.client_scope, state.world?.role_id]);
  if (drafts.get(store)?.owner !== owner) drafts.set(store, { owner, entries: new Map() });
  return drafts.get(store).entries;
}

function contextKey(state, context, hostId) {
  const place = context.landmark_id || context.place_id || state.scene_snapshot?.place_id;
  const surface = context.surface || "landmark";
  const detail = context.capsule_id ? [context.source, context.capsule_id] :
    surface === "streetview" ? [context.provider, context.image_id, context.lat, context.lng] :
    (!context.landmark_id && !context.place_id ? [context.kind, context.landmark_name, context.lat, context.lng] : "");
  return JSON.stringify([hostId, state.world?.world_id, place, surface, detail]);
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 读取持久化的「同步到 QQ」开关状态（严格默认 OFF / false）。
 */
export function readQuickChatSyncToQqPref() {
  return safeStorageGet(QUICK_CHAT_SYNC_QQ_STORAGE_KEY) === "1";
}

/**
 * 持久化「同步到 QQ」开关状态（经由沙盒安全的 safeStorageSet）。
 */
export function writeQuickChatSyncToQqPref(enabled) {
  const flag = Boolean(enabled);
  if (flag) safeStorageSet(QUICK_CHAT_SYNC_QQ_STORAGE_KEY, "1");
  else safeStorageRemove(QUICK_CHAT_SYNC_QQ_STORAGE_KEY);
  for (const render of syncButtons) render();
  return flag;
}

/**
 * 组装发送至 `/api/scene/chat` 的结构化「点哪聊哪」请求体。
 */
export function buildQuickChatPayload({ text = "", context = {}, syncToQq = false, state = {} } = {}) {
  const ctx = context && typeof context === "object" ? { ...context } : {};
  const isGroup = String(state?.scope || "").trim().toLowerCase() === "group";
  const placeId = String(ctx.landmark_id || ctx.place_id || state?.scene_snapshot?.place_id || "").trim();
  return {
    role_id: state?.world?.role_id || undefined,
    world_id: state?.world?.world_id || undefined,
    scope: isGroup ? "group" : "private",
    request_id: requestId(),
    place_id: placeId || undefined,
    text: String(text || "").trim(),
    mode: "quick_chat",
    sync_to_qq: isGroup ? false : Boolean(syncToQq),
    context: ctx,
  };
}

/**
 * 规整后端 `/api/scene/chat` 返回，区分正常回复与诚实未连接通道态。
 */
export function normalizeQuickChatResponse(res = null) {
  if (!res || typeof res !== "object") {
    return {
      ok: false,
      unavailable: true,
      message: "当前未连接角色对话通道",
      replyText: "",
      speakerName: "",
      syncToQq: false,
      syncedToQq: false,
      memorySynced: false,
    };
  }
  const replyText = String(res?.reply_message?.text || res?.reply || "").trim();
  if (res.ok === false || res.status === "unavailable" || res.status === "unknown" || !replyText) {
    return {
      ok: false,
      unavailable: true,
      message: String(res.message || "当前未连接角色对话通道").trim() || "当前未连接角色对话通道",
      replyText: "",
      speakerName: "",
      syncToQq: false,
      syncedToQq: false,
      memorySynced: false,
    };
  }
  return {
    ok: true,
    unavailable: false,
    message: "",
    replyText,
    speakerName: String(res?.reply_message?.name || "伙伴"),
    syncToQq: res.sync_to_qq === true,
    syncedToQq: res.synced_to_qq === true && res.delivered === true && res.delivery_status === "delivered",
    memorySynced: res.memory_synced === true && (!res.memory_status || ["recorded", "deduplicated"].includes(res.memory_status)),
    historyRecorded: res.history_recorded === true,
    deliveryStatus: String(res.delivery_status || ""),
  };
}

function surfaceHintLabel(ctx = {}) {
  const surface = String(ctx?.surface || "landmark");
  if (surface === "streetview") {
    const h = Number.isFinite(Number(ctx.heading)) ? ` · 朝向 ${Math.round(Number(ctx.heading))}°` : "";
    return `360° 街景${ctx.place_name || ctx.landmark_name ? ` · ${ctx.place_name || ctx.landmark_name}` : ""}${h}`;
  }
  if (surface === "memory_capsule") {
    return `记忆胶囊${ctx.title ? ` · ${ctx.title}` : ""}`;
  }
  return `地标${ctx.landmark_name || ctx.place_name ? ` · ${ctx.landmark_name || ctx.place_name}` : ""}`;
}

/**
 * 在指定宿主节点中挂载紧凑内联「点哪聊哪」面板。
 */
export function mountInlineQuickChat(
  hostEl,
  {
    context = {},
    getContext = null,
    apiClient = defaultApiClient,
    store = defaultStore,
    placeholder = "就这里和 TA 聊两句…",
    onReply = null,
    onClose = null,
    onToast = null,
  } = {}
) {
  if (!hostEl || typeof document === "undefined") return null;

  let currentCtx = context && typeof context === "object" ? { ...context } : {};
  mounted.get(hostEl)?.destroy();
  const target = store.target;
  const state = store.state;
  if (state.scope !== "private" || !state.world?.role_id || !state.world?.world_id) return null;
  const place = state.scene_snapshot?.place_id;
  const book = draftBook(store);
  let pending = null, closed = false, inputRevision = 0;
  const resolveCtx = () => {
    const dyn = typeof getContext === "function" ? getContext() : null;
    return dyn && typeof dyn === "object" ? { ...currentCtx, ...dyn } : { ...currentCtx };
  };
  const identity = (ctx = resolveCtx()) => contextKey(state, ctx, hostEl.id);
  let key = identity();
  const current = () => !closed && target === store.target && store.state.scope === "private" &&
    store.state.activeView === state.activeView && store.state.scene_snapshot?.place_id === place &&
    store.state.scene_snapshot?.room_id === state.scene_snapshot?.room_id &&
    hostEl.isConnected !== false && box.isConnected !== false &&
    !hostEl.closest?.("[hidden]") && book === draftBook(store);
  const canSync = () => Boolean(store.state.client_scope && store.state.private_chat_binding?.bound === true);
  const syncEnabled = () => canSync() && readQuickChatSyncToQqPref();

  hostEl.innerHTML = "";
  hostEl.hidden = false;

  const box = document.createElement("div");
  box.className = "mc-qc-panel";
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", "点哪聊哪快捷对话");

  const ctxLine = document.createElement("div");
  ctxLine.className = "mc-qc-ctx-bar";
  const ctxLabel = document.createElement("span");
  ctxLabel.className = "mc-qc-ctx-label";
  const updateLabel = () => {
    const ctx = resolveCtx();
    const external = !ctx.landmark_id && !ctx.place_id && ["streetview", "landmark"].includes(ctx.surface);
    const where = external ? " · 记录在「" + (state.scene_snapshot?.place_name || "当前地点") + "」" : "";
    ctxLabel.textContent = surfaceHintLabel(ctx) + where;
  };
  updateLabel();
  ctxLine.appendChild(ctxLabel);

  const feed = document.createElement("div");
  feed.className = "mc-qc-feed";
  feed.hidden = true;
  feed.setAttribute("role", "log");
  feed.setAttribute("aria-live", "polite");

  const form = document.createElement("form");
  form.className = "mc-qc-form";

  const input = document.createElement("input");
  input.type = "text";
  input.className = "mc-input mc-qc-input";
  input.maxLength = 300;
  input.autocomplete = "off";
  input.placeholder = placeholder;
  input.setAttribute("aria-label", "点哪聊哪输入框");

  const syncBtn = document.createElement("button");
  syncBtn.type = "button";
  syncBtn.className = "mc-btn mc-btn-xs mc-qc-sync-toggle";
  syncBtn.dataset.qcSyncQq = "1";
  const renderSyncBtn = () => {
    const on = syncEnabled();
    syncBtn.disabled = !canSync();
    syncBtn.setAttribute("aria-pressed", String(on));
    syncBtn.classList.toggle("is-active", on);
    syncBtn.textContent = !canSync() ? "仅地图" : on ? "同步到 QQ ✓" : "同步到 QQ";
    syncBtn.title = !canSync() ? "当前未确认私聊绑定" : on ? "下次尝试将回复同步至已绑定的私聊" : "回复仅在地图内显示";
  };
  renderSyncBtn();
  syncButtons.add(renderSyncBtn);
  const unwatch = observeScopedPreference(QUICK_CHAT_SYNC_QQ_STORAGE_KEY, renderSyncBtn);
  syncBtn.addEventListener("click", () => {
    if (current() && canSync()) writeQuickChatSyncToQqPref(!syncEnabled());
  });

  const sendBtn = document.createElement("button");
  sendBtn.type = "submit";
  sendBtn.className = "mc-btn mc-btn-primary mc-btn-xs mc-qc-send";
  sendBtn.textContent = "发送";

  form.append(input, syncBtn, sendBtn);
  box.append(ctxLine, feed, form);
  hostEl.appendChild(box);

  const appendBubble = (role, text, meta = "") => {
    feed.hidden = false;
    const item = document.createElement("div");
    item.className = `mc-qc-msg is-${role}`;
    item.innerHTML = `<div class="mc-qc-msg-text">${esc(text)}</div>${
      meta ? `<div class="mc-qc-msg-meta">${esc(meta)}</div>` : ""
    }`;
    feed.appendChild(item);
    feed.scrollTop = feed.scrollHeight;
  };

  const imeGuard = createImeGuard(input);
  const unlock = () => {
    pending = null;
    sendBtn.disabled = false;
    sendBtn.textContent = "发送";
  };
  const restore = () => {
    const draft = book.get(key);
    input.value = draft?.text || "";
    if (draft?.payload) appendBubble("unavailable", "上次结果待核对。再次发送相同内容会沿用原请求。");
  };
  restore();
  input.addEventListener("input", () => {
    if (!current()) return;
    inputRevision++;
    const payload = book.get(key)?.payload;
    if (input.value) book.set(key, { text: input.value, payload: payload?.text === input.value.trim() ? payload : undefined });
    else book.delete(key);
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && imeGuard.isGuarded(event)) event.preventDefault();
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (pending || !current() || imeGuard.isGuarded(event)) return;
    const text = String(input.value || "").trim();
    if (!text) return;
    const ctx = resolveCtx();
    if (key !== identity(ctx)) {
      appendBubble("unavailable", "对话对象已变化，请重新打开。");
      return;
    }
    const selected = syncEnabled();
    if (String(selected) !== syncBtn.getAttribute("aria-pressed")) {
      renderSyncBtn();
      appendBubble("unavailable", "同步选择已变化，请确认后再发送。");
      return;
    }
    const previous = book.get(key)?.payload;
    if (previous?.text === text && previous.sync_to_qq !== selected) {
      appendBubble("unavailable", "上次结果待核对。同步方式已改变，请先核对上次记录。");
      return;
    }
    const payload = previous?.text === text ? previous :
      buildQuickChatPayload({ text, context: ctx, syncToQq: selected, state });
    if (!payload.place_id || (store.getPlaceById && !store.getPlaceById(payload.place_id))) {
      appendBubble("unavailable", "原地点已变化，请重新选择。");
      return;
    }
    const revision = inputRevision;
    const scene = store.state.scene_snapshot;
    const draft = { text: input.value, payload };
    pending = draft;
    book.set(key, draft);
    sendBtn.disabled = true;
    sendBtn.textContent = "发送中";
    const active = () => pending === draft && current() && identity() === key;
    try {
      const res = await apiClient.sendSceneChat(payload);
      if (!active()) return;
      if (res?.request_id !== payload.request_id || [res, res.user_message, res.reply_message].some(row =>
          row && ["role_id", "world_id", "place_id"].some(k => row[k] && row[k] !== payload[k]))) {
        appendBubble("unavailable", "未能确认回复归属，输入已保留。");
        return;
      }
      const reply = normalizeQuickChatResponse(res);
      if (reply.unavailable) {
        if (!selected && res.status === "unavailable" && res.delivery_status !== "unknown") delete draft.payload;
        appendBubble("unavailable", reply.message);
        return;
      }
      const meta = [];
      if (payload.sync_to_qq) {
        meta.push(reply.syncedToQq ? "已同步到 QQ" : reply.deliveryStatus === "unknown" ? "QQ 送达待核对" : "未确认 QQ 送达");
      } else meta.push("地图内回复");
      if (reply.historyRecorded) meta.push("已记录对话");
      if (reply.memorySynced) meta.push("已记录回忆");
      appendBubble("user", text);
      appendBubble("role", reply.speakerName + "：" + reply.replyText, meta.join(" · "));
      if (revision === inputRevision && book.get(key) === draft) {
        input.value = "";
        book.delete(key);
      }
      if (res.active_scene === true && !res.deduplicated && res.scene_snapshot && store.state.scene_snapshot === scene &&
          (!store.accepts || store.accepts(res)) &&
          res.scene_snapshot.place_id === place && payload.place_id === place &&
          res.scene_snapshot.room_id === scene?.room_id) {
        store.applyLivePatch?.({ scene_snapshot: res.scene_snapshot }, "quick_chat_reply");
      }
      if (active()) onReply?.(reply, res);
    } catch (error) {
      if (active()) appendBubble("unavailable", error.message || "结果待核对，输入已保留。");
    } finally {
      if (pending === draft && current()) unlock();
    }
  });

  const controller = {
    focus() { if (current()) input.focus?.(); },
    setContext(nextCtx) {
      if (!current()) return;
      currentCtx = { ...nextCtx };
      const next = identity();
      if (key !== next) {
        key = next;
        inputRevision++;
        unlock();
        feed.innerHTML = "";
        feed.hidden = true;
        restore();
      }
      updateLabel();
    },
    getSyncToQq() { return current() && syncEnabled(); },
    destroy() {
      if (closed) return;
      closed = true;
      observer?.disconnect();
      unsubscribe?.();
      unwatch();
      syncButtons.delete(renderSyncBtn);
      imeGuard.destroy();
      mounted.delete(hostEl);
      hostEl.innerHTML = "";
      hostEl.hidden = true;
      onClose?.();
    },
  };
  mounted.set(hostEl, controller);
  const unsubscribe = store.subscribe?.((next, reason, previous) => {
    draftBook(store);
    if (!current()) return controller.destroy();
    if (next.private_chat_binding !== previous?.private_chat_binding) renderSyncBtn();
  });
  const observer = typeof MutationObserver !== "undefined" ? new MutationObserver(() => {
    if (!current()) controller.destroy();
  }) : null;
  // Watch the host and its ancestors without observing every map animation.
  if (observer) for (let node = hostEl; node; node = node.parentElement) {
    observer.observe(node, { childList: true, attributeFilter: ["hidden"] });
  }
  return controller;
}
