/**
 * 陪伴地图 · 全站中文 IME 输入法 80ms 宽限窗与全局 Escape 守卫 (ime-guard.js)
 * ----------------------------------------------------------------------------
 * 1. 兼容 Chromium (`ev.isComposing` / `keyCode === 229`) 与 macOS/iOS Safari WebKit
 *    (`compositionend` 后约 10–60ms 才派发确认回车 `keydown(Enter, isComposing:false)`)。
 * 2. 提供每输入框守卫 `createImeGuard(inputEl, { graceMs = 80 })` 与全局文档追踪
 *    `isImeEventGuarded(ev)`，杜绝选词回车误提交与组词期按 Escape 误关弹窗。
 */

export const DEFAULT_IME_GRACE_MS = 80;

const _docTrackers = new WeakMap();
const _elTrackers = new WeakMap();

function nowMs() {
  if (typeof performance !== "undefined" && typeof performance.now === "function") {
    return performance.now();
  }
  return Date.now();
}

export function ensureGlobalImeTracking(doc = typeof document !== "undefined" ? document : null) {
  if (!doc || typeof doc.addEventListener !== "function") return null;
  let state = _docTrackers.get(doc);
  if (state) return state;
  state = { composing: false, lastEndAt: -1e9, activeEl: null };
  _docTrackers.set(doc, state);
  doc.addEventListener(
    "compositionstart",
    (ev) => {
      state.composing = true;
      state.activeEl = ev?.target || null;
    },
    true
  );
  doc.addEventListener(
    "compositionend",
    () => {
      state.composing = false;
      state.lastEndAt = nowMs();
    },
    true
  );
  doc.addEventListener(
    "blur",
    (ev) => {
      if (state.composing && (!state.activeEl || ev?.target === state.activeEl)) {
        state.composing = false;
        state.activeEl = null;
      }
    },
    true
  );
  return state;
}

export function isImeEventGuarded(ev, { graceMs = DEFAULT_IME_GRACE_MS, guard = null, doc = null } = {}) {
  if (ev) {
    if (ev.isComposing === true) return true;
    const kc = Number(ev.keyCode ?? ev.which ?? 0);
    if (kc === 229 || ev.key === "Process") return true;
  }
  const winGrace = Math.max(0, Number(graceMs) || DEFAULT_IME_GRACE_MS);
  const now = nowMs();
  if (guard) {
    if (guard.isComposing?.()) return true;
    if (now - (guard.lastCompositionEndAt?.() ?? -1e9) < winGrace) return true;
  }
  const target = ev?.target || null;
  if (target && typeof target === "object") {
    const elState = _elTrackers.get(target);
    if (elState && (elState.composing || now - elState.lastEndAt < winGrace)) return true;
  }
  const targetDoc = doc || target?.ownerDocument || (typeof document !== "undefined" ? document : null);
  const docState = targetDoc ? _docTrackers.get(targetDoc) : null;
  if (docState) {
    if (docState.composing) {
      const active = docState.activeEl;
      const stillSameFocus =
        !active ||
        (active.isConnected !== false &&
          (target === active || targetDoc?.activeElement === active));
      if (stillSameFocus) return true;
      docState.composing = false;
      docState.activeEl = null;
    }
    if (now - docState.lastEndAt < winGrace) return true;
  }
  return false;
}

export function createImeGuard(inputEl, { graceMs = DEFAULT_IME_GRACE_MS } = {}) {
  const state = { composing: false, lastEndAt: -1e9 };
  const doc = inputEl?.ownerDocument || (typeof document !== "undefined" ? document : null);
  if (doc) ensureGlobalImeTracking(doc);
  if (inputEl && typeof inputEl === "object") _elTrackers.set(inputEl, state);

  const onStart = () => {
    state.composing = true;
  };
  const onEnd = () => {
    state.composing = false;
    state.lastEndAt = nowMs();
  };
  const onBlur = () => {
    state.composing = false;
  };

  if (inputEl && typeof inputEl.addEventListener === "function") {
    inputEl.addEventListener("compositionstart", onStart);
    inputEl.addEventListener("compositionend", onEnd);
    inputEl.addEventListener("blur", onBlur);
  }

  return {
    isComposing: () => state.composing,
    lastCompositionEndAt: () => state.lastEndAt,
    markCompositionStart: onStart,
    markCompositionEnd: onEnd,
    isGuarded: (ev) => {
      if (ev?.isComposing === true) return true;
      const kc = Number(ev?.keyCode ?? ev?.which ?? 0);
      if (kc === 229 || ev?.key === "Process") return true;
      if (state.composing) return true;
      return nowMs() - state.lastEndAt < Math.max(0, Number(graceMs) || DEFAULT_IME_GRACE_MS);
    },
    destroy: () => {
      if (inputEl && typeof inputEl.removeEventListener === "function") {
        inputEl.removeEventListener("compositionstart", onStart);
        inputEl.removeEventListener("compositionend", onEnd);
        inputEl.removeEventListener("blur", onBlur);
      }
      if (inputEl && typeof inputEl === "object") _elTrackers.delete(inputEl);
    },
  };
}
