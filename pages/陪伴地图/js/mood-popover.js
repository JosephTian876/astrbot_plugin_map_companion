/**
 * 陪伴地图 v2.5.0 · 统一「✨ 神态与心情」浮窗控制器 (mood-popover.js)
 * ----------------------------------------------------------------------------
 * - 锚定到 `#btn-scene-mood-cycle`、`#vn-mood-pill`、`#sidebar-mood-badge`、`#sheet-mood-badge`，
 *   彻底替代盲切神态循环，与后端 `MOOD_LABELS` (7 种标准神态) 100% 统一；
 * - Hero 实时同步卡片：清晰区分 `live_mood.synced`（连接态）与 `live_mood.manual_override`（手动覆盖态），
 *   展示四维情绪小条与随笔，手动覆盖时始终提供醒目一键「🔄 恢复实时同步」；
 * - 自定义自由神态表单：支持输入短标签 (`≤12字`) + 表情/氛围补充 (`≤80字`)，持久化并直通 AI 场景生图提示词！
 * - 100% 视口边界防溢出钳制（360px 移动端与 1440px 桌面端零裁切），完全兼容不透明源沙盒。
 */

import { store } from "./state-store.js";
import { createImeGuard, isImeEventGuarded } from "./ime-guard.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export const MOOD_PRESETS = Object.freeze([
  { id: "focused", icon: "🎯", label: "专注" },
  { id: "calm", icon: "🍃", label: "平静" },
  { id: "smile", icon: "😊", label: "愉悦" },
  { id: "shy", icon: "🌸", label: "微赧" },
  { id: "thinking", icon: "💭", label: "思索" },
  { id: "tired", icon: "🌙", label: "微倦" },
  { id: "warm", icon: "☀️", label: "暖意" },
]);

export const MOOD_LABEL_MAP = Object.freeze(
  Object.fromEntries(MOOD_PRESETS.map((m) => [m.id, m.label]))
);

export function computeMoodPopoverRect({
  anchorRect = null,
  viewportWidth = 1280,
  viewportHeight = 800,
  popWidth = 324,
  popHeight = 420,
} = {}) {
  const vw = Math.max(320, Number(viewportWidth) || 1280);
  const vh = Math.max(320, Number(viewportHeight) || 800);
  const pw = Math.min(Number(popWidth) || 324, vw - 20);
  const ph = Math.min(Number(popHeight) || 420, vh - 24);

  if (!anchorRect || !anchorRect.width) {
    return {
      left: Math.round((vw - pw) * 0.5),
      top: Math.round(clamp((vh - ph) * 0.35, 12, Math.max(12, vh - ph - 12))),
      width: Math.round(pw),
    };
  }
  const preferBelow = anchorRect.bottom + 8 + ph <= vh - 12;
  const top = preferBelow
    ? anchorRect.bottom + 8
    : Math.max(12, Math.min(vh - ph - 12, anchorRect.top - ph - 8));
  const left = clamp(anchorRect.left, 10, Math.max(10, vw - pw - 10));
  return { left: Math.round(left), top: Math.round(top), width: Math.round(pw) };
}

export class MoodPopoverController {
  constructor(app) {
    this.app = app;
    this._anchorEl = null;
    this._bound = false;
    this._reqSeq = 0;
    this._draftVer = 0;
    this._draftDirty = false;
    this._bindGlobalDismiss();
  }

  get isOpen() {
    const pop = this._el();
    return Boolean(pop && !pop.hidden);
  }

  _el() {
    return typeof document !== "undefined" ? document.getElementById("mc-mood-popover") : null;
  }

  _bindGlobalDismiss() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;
    document.addEventListener("click", (ev) => {
      const pop = this._el();
      if (!pop || pop.hidden) return;
      if (pop.contains(ev.target)) return;
      if (
        ev.target?.closest?.(
          "#btn-scene-mood-cycle, #vn-mood-pill, #sidebar-mood-badge, #sheet-mood-badge"
        )
      ) {
        return;
      }
      this.close();
    });
    document.addEventListener("keydown", (ev) => {
      if (isImeEventGuarded(ev)) return;
      if (ev.key === "Escape" && this.isOpen) this.close({ restoreFocus: true });
    });
  }

  toggle(anchorEl, opts = {}) {
    if (this.isOpen && this._anchorEl === anchorEl && !opts.focusCustom) {
      this.close();
      return;
    }
    this.open(anchorEl, opts);
  }

  close({ restoreFocus = false } = {}) {
    const pop = this._el();
    const prevAnchor = this._anchorEl;
    if (pop) pop.hidden = true;
    this._anchorEl = null;
    this._draftDirty = false;
    if (restoreFocus && prevAnchor && prevAnchor.isConnected !== false) {
      try { prevAnchor.focus?.({ preventScroll: true }); } catch (_) {}
    }
  }

  open(anchorEl = null, { focusCustom = false } = {}) {
    const pop = this._el();
    if (!pop) return;
    this._anchorEl = anchorEl || document.getElementById("btn-scene-mood-cycle") || document.getElementById("vn-mood-pill");
    this.render();
    pop.hidden = false;
    this._positionPopover(pop, this._anchorEl);
    if (focusCustom) {
      requestAnimationFrame(() => {
        const input = pop.querySelector("#input-custom-mood-label");
        input?.focus?.();
        input?.select?.();
      });
    }
  }

  _positionPopover(pop, anchorEl) {
    const aRect =
      anchorEl && typeof anchorEl.getBoundingClientRect === "function"
        ? anchorEl.getBoundingClientRect()
        : null;
    const measured = pop.getBoundingClientRect();
    const pos = computeMoodPopoverRect({
      anchorRect: aRect && aRect.width > 0 ? aRect : null,
      viewportWidth: typeof window !== "undefined" ? window.innerWidth : 1280,
      viewportHeight: typeof window !== "undefined" ? window.innerHeight : 800,
      popWidth: measured.width || 324,
      popHeight: measured.height || 420,
    });
    pop.style.left = `${pos.left}px`;
    pop.style.top = `${pos.top}px`;
    pop.style.width = `${pos.width}px`;
  }

  syncIfOpen() {
    if (!this.isOpen) return;
    // Avoid clobbering active typing or unsubmitted custom mood edits
    const active = typeof document !== "undefined" ? document.activeElement : null;
    const pop = this._el();
    if (this._draftDirty) return;
    if (active && pop && pop.contains(active) && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) {
      return;
    }
    this.render();
    if (pop) this._positionPopover(pop, this._anchorEl);
  }

  render() {
    const pop = this._el();
    if (!pop) return;
    const snap = store.state.scene_snapshot || {};
    const lm = snap.live_mood || null;
    const isSynced = Boolean(lm && lm.synced);
    const isManual = Boolean(lm && lm.manual_override);
    const activeMood = String(snap.mood || "calm").trim().toLowerCase();
    const activeLabel = String(snap.mood_label || MOOD_LABEL_MAP[activeMood] || "平静");
    const customNote = String(snap.custom_mood_note || lm?.custom_mood_note || "").trim();
    const isCustomMood = activeMood === "custom" || (!MOOD_LABEL_MAP[activeMood] && Boolean(activeLabel));

    const axes = (lm && lm.mood_axes) || {};
    const axisSpecs = [
      ["joy", "喜", "#5a8f6f"],
      ["anger", "怒", "#c86d57"],
      ["sadness", "哀", "#6c87ad"],
      ["fear", "惧", "#947bb3"],
    ];
    const axisVals = Object.values(axes).map((v) => Number(v)).filter((v) => Number.isFinite(v));
    const maxScale = axisVals.some((v) => v > 1.5) ? 10 : 1;

    const axesHtml = axisVals.length
      ? `<div class="mc-mood-axes-grid">${axisSpecs
          .map(([k, label, col]) => {
            const raw = Number(axes[k]);
            if (!Number.isFinite(raw)) return "";
            const pct = clamp(Math.round((raw / maxScale) * 100), 4, 100);
            const disp = maxScale === 10 ? raw.toFixed(1).replace(/\.0$/, "") : `${Math.round(raw * 100)}%`;
            return `<div class="mc-mood-axis-row">
              <span class="mc-mood-axis-name">${label}</span>
              <span class="mc-mood-axis-track"><span class="mc-mood-axis-fill" style="width:${pct}%;background:${col};"></span></span>
              <span class="mc-mood-axis-val">${esc(disp)}</span>
            </div>`;
          })
          .join("")}</div>`
      : "";

    const intensityMap = { mild: "轻度", moderate: "明显", strong: "强烈" };
    const intLabel = lm?.intensity ? intensityMap[String(lm.intensity).toLowerCase()] || String(lm.intensity) : "";
    const liveLabel = String(lm?.mood_label || activeLabel);
    const showRestoreBtn = isManual || (isSynced && isCustomMood) || Boolean(customNote);

    const statusBadgeHtml = isSynced
      ? isManual
        ? `<span class="mc-mood-sync-tag is-manual">手动覆盖中</span>`
        : `<span class="mc-mood-sync-tag is-live">自动实时同步</span>`
      : `<span class="mc-mood-sync-tag">本地情景神态</span>`;

    const presetGridHtml = MOOD_PRESETS.map((p) => {
      const isActive = !isCustomMood && activeMood === p.id && (!isSynced || isManual || activeMood === p.id);
      return `<button type="button" class="mc-mood-preset-btn${isActive ? " is-active" : ""}" data-mood-preset="${p.id}" aria-pressed="${isActive}">
        <span class="mc-mood-preset-ico" aria-hidden="true">${p.icon}</span>
        <span class="mc-mood-preset-lbl">${esc(p.label)}</span>
      </button>`;
    }).join("");

    const customLabelVal = isCustomMood ? activeLabel : "";

    pop.innerHTML = `
      <div class="mc-mood-pop-head">
        <strong>✨ 神态与心情</strong>
        <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-close-mood-pop" aria-label="关闭">✕</button>
      </div>

      <div class="mc-mood-hero-card${isSynced && !isManual ? " is-live" : ""}${isManual ? " is-overridden" : ""}">
        <div class="mc-mood-hero-top">
          <div class="mc-mood-hero-title">
            <span class="mc-mood-hero-dot" aria-hidden="true"></span>
            <span>${esc(isSynced ? `陪伴小屋实时 · ${liveLabel}` : `当前神态 · ${activeLabel}`)}</span>
          </div>
          ${statusBadgeHtml}
        </div>
        ${intLabel || Number.isFinite(Number(lm?.baseline))
          ? `<div class="mc-mood-pop-meta">${esc([intLabel ? `强度：${intLabel}` : "", Number.isFinite(Number(lm?.baseline)) ? `基线：${lm.baseline}` : ""].filter(Boolean).join(" · "))}</div>`
          : ""}
        ${lm?.mood_summary
          ? `<p class="mc-mood-pop-summary">“${esc(lm.mood_summary)}”</p>`
          : `<p class="mc-mood-pop-hint">${isSynced ? "已实时连接陪伴小屋心情引擎，随聊天与生活节律自动流转。" : "连接陪伴小屋后将自动同步她的实时心情随笔与四维情绪状态。"}</p>`}
        ${axesHtml}
        ${showRestoreBtn
          ? `<div class="mc-mood-restore-row">
              <button type="button" class="mc-btn mc-btn-primary mc-btn-sm mc-mood-restore-btn" id="btn-mood-restore-sync">🔄 恢复实时同步</button>
            </div>`
          : ""}
      </div>

      <div class="mc-mood-section-label">快捷神态预设</div>
      <div class="mc-mood-preset-grid" role="group" aria-label="快捷神态预设">${presetGridHtml}</div>

      <div class="mc-mood-section-label">自定义此刻神态与表情</div>
      <form class="mc-mood-custom-form" id="form-custom-mood">
        <div class="mc-mood-custom-row">
          <input
            type="text"
            class="mc-input mc-mood-custom-input"
            id="input-custom-mood-label"
            maxlength="12"
            value="${esc(customLabelVal)}"
            placeholder="神态标签（≤12字，如 微醺惬意）"
            aria-label="自定义神态标签"
          />
          <button type="submit" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-apply-custom-mood">应用</button>
        </div>
        <input
          type="text"
          class="mc-input mc-mood-custom-note"
          id="input-custom-mood-note"
          maxlength="80"
          value="${esc(customNote)}"
          placeholder="表情与氛围补充（≤80字，可选，直通场景生图）"
          aria-label="自定义表情氛围补充"
        />
        <div class="mc-mood-pop-hint" id="mc-mood-feedback" role="status" aria-live="polite" hidden></div>
      </form>
    `;

    pop.querySelector("#btn-close-mood-pop")?.addEventListener("click", () => this.close({ restoreFocus: true }));
    pop.querySelector("#btn-mood-restore-sync")?.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await this.restoreLiveMood();
    });
    pop.querySelectorAll("[data-mood-preset]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const moodId = btn.getAttribute("data-mood-preset");
        if (!moodId) return;
        await this.applyMood({ mood: moodId, moodLabel: MOOD_LABEL_MAP[moodId] || moodId, moodNote: "" });
      });
    });
    const customForm = pop.querySelector("#form-custom-mood");
    const customLabelInp = pop.querySelector("#input-custom-mood-label");
    const customNoteInp = pop.querySelector("#input-custom-mood-note");
    const markDraftDirty = () => {
      this._draftVer += 1;
      this._draftDirty = true;
      const fb = pop.querySelector("#mc-mood-feedback");
      if (fb) fb.hidden = true;
    };
    customLabelInp?.addEventListener("input", markDraftDirty);
    customNoteInp?.addEventListener("input", markDraftDirty);
    const labelIme = createImeGuard(customLabelInp);
    const noteIme = createImeGuard(customNoteInp);
    const guardEnterIme = (guard) => (ev) => {
      if (ev.key === "Enter" && guard.isGuarded(ev)) ev.preventDefault();
    };
    customLabelInp?.addEventListener("keydown", guardEnterIme(labelIme));
    customNoteInp?.addEventListener("keydown", guardEnterIme(noteIme));
    customForm?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (labelIme.isGuarded(ev) || noteIme.isGuarded(ev)) return;
      const labelEl = customLabelInp;
      const noteEl = customNoteInp;
      const label = String(labelEl?.value || "").trim().slice(0, 12);
      const note = String(noteEl?.value || "").trim().slice(0, 80);
      if (!label && !note) {
        this.app?.ui?.toast?.("请先输入自定义神态标签或表情氛围", "warn");
        labelEl?.focus?.();
        return;
      }
      await this.applyMood({
        mood: "custom",
        moodLabel: label || activeLabel || "自定义",
        moodNote: note,
        isCustomForm: true,
      });
    });
  }

  _setFeedback(msg) {
    const fb = this._el()?.querySelector?.("#mc-mood-feedback");
    if (!fb) return;
    if (!msg) {
      fb.hidden = true;
      fb.textContent = "";
    } else {
      fb.hidden = false;
      fb.textContent = String(msg);
    }
  }

  async restoreLiveMood() {
    const seq = ++this._reqSeq;
    const btn = this._el()?.querySelector?.("#btn-mood-restore-sync");
    if (btn) btn.disabled = true;
    let res = null;
    try {
      res = await this.app?.performPresenceAction?.("set_mood", null, null, "auto");
    } catch (_) {
      res = null;
    }
    if (seq !== this._reqSeq) return false;
    if (res && res.ok !== false) {
      this._draftDirty = false;
      this.close({ restoreFocus: true });
      return true;
    }
    if (btn) btn.disabled = false;
    this._setFeedback("恢复实时同步未获确认，请重试。");
    return false;
  }

  async applyMood({ mood = "calm", moodLabel = "", moodNote = "", isCustomForm = false } = {}) {
    const seq = ++this._reqSeq;
    const draftVerAtSend = this._draftVer;
    const pop = this._el();
    const submitBtn = pop?.querySelector?.("#btn-apply-custom-mood");
    if (submitBtn && isCustomForm) submitBtn.disabled = true;
    let res = null;
    try {
      res = await this.app?.performPresenceAction?.("set_mood", null, null, mood, {
        mood_label: moodLabel || undefined,
        mood_note: moodNote || "",
      });
    } catch (_) {
      res = null;
    }
    if (seq !== this._reqSeq) return false;
    if (submitBtn && isCustomForm) submitBtn.disabled = false;
    if (!res || res.ok === false) {
      // Preserve user's custom label, note, and cursor on failure
      if (isCustomForm) this._draftDirty = true;
      this._setFeedback("神态保存失败，已保留你的输入，可重新提交。");
      return false;
    }
    if (this._draftVer === draftVerAtSend) {
      this._draftDirty = false;
      if (this.isOpen) {
        this.render();
        const curPop = this._el();
        if (curPop) this._positionPopover(curPop, this._anchorEl);
      }
    }
    return true;
  }
}
