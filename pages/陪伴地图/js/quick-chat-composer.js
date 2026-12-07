/**
 * 陪伴地图 · 全图「点哪聊哪」内联快聊组件 (Lazy-loaded Quick Chat Composer)
 * ----------------------------------------------------------------------------
 * - 默认按需动态 import() 加载，零增加首屏静态 JS 体积。
 * - 默认模式 A（sync_to_qq: false）：回复直接在地图浮层内展示并静默同步至记忆；
 *   输入框旁提供持久 1 键开关「同步到 QQ」（经由 safeStorageGet/Set 持久化，沙盒安全）。
 * - 后端返回 unavailable 时诚实展示「当前未连接角色对话通道」，绝不展示假台词。
 */

import { apiClient as defaultApiClient } from "./api-client.js";
import { safeStorageGet, safeStorageSet, store as defaultStore } from "./state-store.js";
import { createImeGuard } from "./ime-guard.js";

export const QUICK_CHAT_SYNC_QQ_STORAGE_KEY = "mc_quick_chat_sync_to_qq_v1";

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
  safeStorageSet(QUICK_CHAT_SYNC_QQ_STORAGE_KEY, flag ? "1" : "0");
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
  if (res.ok === false || res.status === "unavailable" || !replyText) {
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
    syncToQq: Boolean(res.sync_to_qq),
    syncedToQq: Boolean(res.synced_to_qq),
    memorySynced: Boolean(res.memory_synced),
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
    onToast = null,
  } = {}
) {
  if (!hostEl || typeof document === "undefined") return null;

  let currentCtx = context && typeof context === "object" ? { ...context } : {};
  let syncToQq = readQuickChatSyncToQqPref();
  let busy = false;
  let isComposing = false;
  const resolveCtx = () => {
    const dyn = typeof getContext === "function" ? getContext() : null;
    return dyn && typeof dyn === "object" ? { ...currentCtx, ...dyn } : { ...currentCtx };
  };
  const isGroup = () => String(store?.state?.scope || "").trim().toLowerCase() === "group";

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
  ctxLabel.textContent = `💬 聊此刻：${surfaceHintLabel(resolveCtx())}`;
  ctxLine.appendChild(ctxLabel);

  const feed = document.createElement("div");
  feed.className = "mc-qc-feed";
  feed.hidden = true;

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
    const grp = isGroup();
    syncBtn.hidden = grp;
    const on = !grp && syncToQq;
    syncBtn.setAttribute("aria-pressed", on ? "true" : "false");
    syncBtn.classList.toggle("is-active", on);
    syncBtn.textContent = on ? "同步到 QQ ✓" : "同步到 QQ";
    syncBtn.title = on
      ? "已开启：回复将同步推送至私聊 QQ（点击关闭为仅地图内展示+静默记入记忆）"
      : "默认关闭（模式 A）：回复仅在地图内展示并静默记入记忆；点击可同步到 QQ";
  };
  renderSyncBtn();
  syncBtn.addEventListener("click", () => {
    syncToQq = writeQuickChatSyncToQqPref(!syncToQq);
    renderSyncBtn();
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
  input.addEventListener("compositionstart", () => { isComposing = true; });
  input.addEventListener("compositionend", () => { isComposing = false; });
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && (isComposing || imeGuard.isGuarded(ev))) {
      ev.preventDefault();
    }
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (busy || isComposing || imeGuard.isGuarded(ev)) return;
    const text = String(input.value || "").trim();
    if (!text) return;
    const activeCtx = resolveCtx();
    ctxLabel.textContent = `💬 聊此刻：${surfaceHintLabel(activeCtx)}`;
    busy = true;
    input.disabled = true;
    sendBtn.disabled = true;
    sendBtn.textContent = "…";
    appendBubble("user", text);
    input.value = "";
    try {
      const payload = buildQuickChatPayload({
        text,
        context: activeCtx,
        syncToQq: isGroup() ? false : syncToQq,
        state: store?.state || {},
      });
      const rawRes = await apiClient.sendSceneChat(payload);
      const norm = normalizeQuickChatResponse(rawRes);
      if (norm.unavailable) {
        appendBubble("unavailable", norm.message || "当前未连接角色对话通道");
      } else {
        const metaParts = [];
        if (norm.syncedToQq) metaParts.push("已同步到 QQ");
        else if (!isGroup()) metaParts.push(norm.memorySynced ? "已静默记入记忆" : "地图内回复");
        appendBubble("role", `${norm.speakerName}：${norm.replyText}`, metaParts.join(" · "));
        if (rawRes?.scene_snapshot && typeof store?.applyLivePatch === "function") {
          store.applyLivePatch({ scene_snapshot: rawRes.scene_snapshot }, "quick_chat_reply");
        }
        onReply?.(norm, rawRes);
      }
    } catch (err) {
      const msg = String(err?.message || "").trim();
      appendBubble("unavailable", msg || "当前未连接角色对话通道");
      onToast?.(msg || "当前未连接角色对话通道", "warn");
    } finally {
      busy = false;
      input.disabled = false;
      sendBtn.disabled = false;
      sendBtn.textContent = "发送";
      input.focus?.();
    }
  });

  return {
    focus() {
      input.focus?.();
    },
    setContext(nextCtx) {
      currentCtx = nextCtx && typeof nextCtx === "object" ? { ...nextCtx } : {};
      ctxLabel.textContent = `💬 聊此刻：${surfaceHintLabel(resolveCtx())}`;
    },
    getSyncToQq() {
      return isGroup() ? false : syncToQq;
    },
    destroy() {
      hostEl.innerHTML = "";
      hostEl.hidden = true;
    },
  };
}
