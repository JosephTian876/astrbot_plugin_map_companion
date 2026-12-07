/**
 * 陪伴地图 · 室内家具互动弹窗持久控制器 (indoor-popover-controller.js)
 * ----------------------------------------------------------------------------
 * - 定位层（外层锚点像素坐标）与入场动效层（内层 `.mc-lfp-surface` 纯 GPU 合成）完全正交，0px 瞬移。
 * - 同一家具重渲染时持久复用弹窗 DOM 外壳，仅原地增量补丁 `.mc-lfp-notes-slot` 与主按钮，
 *   100% 保护 `#mc-lfp-note-form` 输入草稿与光标焦点不被轮询或 presence_tick 清除。
 * - 折算 SVG `preserveAspectRatio="xMidYMid meet"` 信箱边距 + 4 象限防裁切 + 指向尖角 + Esc/点外优雅关闭。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import {
  computeFurniturePopoverPixelRect,
  renderFurniturePopoverNotesHtml,
} from "./indoor-living-effects.js";

function prefersReducedMotion() {
  try {
    return Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  } catch (_) {
    return false;
  }
}

function isDomLiteMode() {
  try {
    return Boolean(typeof document !== "undefined" && document.documentElement?.dataset?.lite === "true");
  } catch (_) {
    return false;
  }
}

export class IndoorPopoverController {
  constructor(renderer) {
    this.renderer = renderer;
    this._lastToolbarHtml = null;
    this._lastTargetKey = null;
    this._lastNotesSig = null;
    this._lastActionSig = null;
    this._ctx = null;
    this._closeTimer = null;
    this._enterTimer = null;
    this._keyHandler = null;
    this._outsideHandler = null;
    this._resizeObserver = null;
  }

  reset() {
    this.teardownGuards();
    this._lastToolbarHtml = null;
    this._lastTargetKey = null;
    this._lastNotesSig = null;
    this._lastActionSig = null;
    this._ctx = null;
  }

  teardownGuards() {
    if (this._closeTimer) {
      clearTimeout(this._closeTimer);
      this._closeTimer = null;
    }
    if (this._enterTimer) {
      clearTimeout(this._enterTimer);
      this._enterTimer = null;
    }
    if (this._keyHandler && typeof document !== "undefined") {
      document.removeEventListener?.("keydown", this._keyHandler);
      this._keyHandler = null;
    }
    if (this._outsideHandler && typeof document !== "undefined") {
      document.removeEventListener?.("pointerdown", this._outsideHandler, true);
      this._outsideHandler = null;
    }
    if (this._resizeObserver) {
      try {
        this._resizeObserver.disconnect?.();
      } catch (_) {}
      this._resizeObserver = null;
    }
  }

  positionPopover(pop, item, vb) {
    if (!pop || !item || !vb || typeof document === "undefined") return;
    const rootEl = document.documentElement;
    if (rootEl?.classList?.contains?.("mc-mobile-ui") || rootEl?.dataset?.embed === "android") {
      pop.classList?.remove?.("is-pixel-positioned");
      return;
    }
    const svg = this.renderer.getSvgElement();
    const box = this.renderer.container?.querySelector?.(".mc-indoor-svg-box");
    if (!svg?.getBoundingClientRect || !box?.getBoundingClientRect) return;
    const svgRect = svg.getBoundingClientRect();
    const boxRect = box.getBoundingClientRect();
    if (!svgRect?.width || !svgRect?.height || !boxRect?.width || !boxRect?.height) return;
    const cardW = pop.offsetWidth || 280;
    const cardH = pop.offsetHeight || 156;
    const pos = computeFurniturePopoverPixelRect({ item, vb, svgRect, boxRect, cardWidth: cardW, cardHeight: cardH });
    pop.classList?.add?.("is-pixel-positioned");
    pop.classList?.toggle?.("is-below", pos.placement === "below");
    pop.style.left = `${pos.left}px`;
    pop.style.top = `${pos.top}px`;
    pop.style.setProperty?.("--mc-lfp-arrow-x", `${pos.arrowX}px`);
    pop.style.setProperty?.("--mc-lfp-origin-x", `${pos.originX}px`);
    pop.style.setProperty?.("--mc-lfp-origin-y", `${pos.originY}px`);
  }

  close({ animated = true } = {}) {
    this.renderer._furnPopover = null;
    this._ctx = null;
    this._lastTargetKey = null;
    this._lastNotesSig = null;
    this._lastActionSig = null;
    this.teardownGuards();
    const overlaysSlot = this.renderer.container?.querySelector?.("#mc-indoor-overlays-slot");
    const pop = overlaysSlot?.querySelector?.("#mc-living-furn-popover");
    if (!pop) return;
    if (animated && !prefersReducedMotion() && !isDomLiteMode() && typeof setTimeout === "function") {
      pop.classList?.remove?.("is-entering");
      pop.classList?.add?.("is-closing");
      this._closeTimer = setTimeout(() => {
        this._closeTimer = null;
        if (!this.renderer._furnPopover && overlaysSlot && !this._lastToolbarHtml) overlaysSlot.innerHTML = "";
      }, 115);
      return;
    }
    if (!this._lastToolbarHtml && overlaysSlot) overlaysSlot.innerHTML = "";
  }

  _bindHandlers(pop) {
    if (!pop) return;
    const getCtx = () => this._ctx;
    pop.querySelector("#btn-lfp-close")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      this.close({ animated: true });
    });
    const bindPrimaryBtn = (btn) => {
      if (!btn || btn._mcPrimaryBound) return;
      btn._mcPrimaryBound = true;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const cur = getCtx();
        if (!cur) return;
        if (btn.id === "btn-lfp-whisper") {
          apiClient.performAndroidHaptic("tick");
          this.close({ animated: false });
          this.renderer.callbacks.onFurnitureWhisper?.(cur.meta, cur.room, cur.space);
        } else {
          apiClient.performAndroidHaptic("soft");
          this.close({ animated: false });
          this.renderer.callbacks.onInviteToRoom?.(cur.room.room_id, cur.space);
        }
      });
    };
    bindPrimaryBtn(pop.querySelector("#btn-lfp-whisper"));
    bindPrimaryBtn(pop.querySelector("#btn-lfp-invite"));
    pop.querySelector("#btn-lfp-edit")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const cur = getCtx();
      if (!cur) return;
      this.close({ animated: false });
      this.renderer.draft.selectFurniture(cur.room.room_id, cur.index);
      this.renderer.callbacks.onToggleIndoorStudio?.(true);
    });
    const noteForm = pop.querySelector("#mc-lfp-note-form");
    const noteInput = pop.querySelector("#input-lfp-note");
    pop.querySelector("#btn-lfp-pin-note")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (!noteForm) return;
      noteForm.hidden = !noteForm.hidden;
      const cur = getCtx();
      if (cur) this.positionPopover(pop, cur.item, cur.vb);
      if (!noteForm.hidden) noteInput?.focus?.();
    });
    pop.querySelector("#btn-lfp-note-cancel")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (noteForm) noteForm.hidden = true;
      const cur = getCtx();
      if (cur) this.positionPopover(pop, cur.item, cur.vb);
    });
    noteForm?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const cur = getCtx();
      const text = String(noteInput?.value || "").trim();
      if (!cur || !text) return;
      const saveBtn = pop.querySelector("#btn-lfp-note-save");
      if (saveBtn) saveBtn.disabled = true;
      try {
        const added = await apiClient.addMemory({
          place_id: cur.space.place_id || this.renderer.state?.scene_snapshot?.place_id || "",
          room_id: cur.room.room_id,
          room_name: cur.room.name,
          anchor_item: cur.meta.label,
          furniture: cur.meta.label,
          title: `${cur.meta.label} · 便签`,
          content: text,
          geo_event_kind: "co_build_milestone",
          visibility: this.renderer.state?.scope === "group" ? "public" : "private_pair",
        });
        apiClient.performAndroidHaptic("tick");
        if (added?.memory) {
          const nextMems = [added.memory, ...(this.renderer.state?.memory_capsules || [])];
          store.set({ memory_capsules: nextMems }, "memory_note_added");
        }
        if (noteInput) noteInput.value = "";
        if (noteForm) noteForm.hidden = true;
        this.renderer.render(store.state);
      } catch (_) {
        /* handled cleanly by apiClient */
      } finally {
        if (saveBtn) saveBtn.disabled = false;
      }
    });
  }

  _installGuards(pop) {
    this.teardownGuards();
    if (typeof document !== "undefined") {
      this._keyHandler = (ev) => {
        if (ev?.key !== "Escape" || !this.renderer._furnPopover) return;
        const form = pop.querySelector?.("#mc-lfp-note-form");
        if (form && !form.hidden) {
          form.hidden = true;
          const cur = this._ctx;
          if (cur) this.positionPopover(pop, cur.item, cur.vb);
          return;
        }
        this.close({ animated: true });
      };
      this._outsideHandler = (ev) => {
        if (!this.renderer._furnPopover) return;
        const t = ev?.target;
        if (t?.closest?.("#mc-living-furn-popover, [data-furn-room]")) return;
        this.close({ animated: true });
      };
      document.addEventListener?.("keydown", this._keyHandler);
      document.addEventListener?.("pointerdown", this._outsideHandler, true);
    }
    const box = this.renderer.container?.querySelector?.(".mc-indoor-svg-box");
    if (box && typeof ResizeObserver === "function") {
      this._resizeObserver = new ResizeObserver(() => {
        const cur = this._ctx;
        const curPop = this.renderer.container?.querySelector?.("#mc-living-furn-popover");
        if (cur && curPop) this.positionPopover(curPop, cur.item, cur.vb);
      });
      this._resizeObserver.observe(box);
    }
  }

  syncOverlaysSlot({
    overlaysSlot,
    furnToolbarHtml,
    livingPopoverHtml,
    livingPopoverCtx,
    space,
    vb,
    isRoleInRoom,
    roleName,
    canPinNote,
    lite,
    reducedMotion,
  }) {
    if (!overlaysSlot) return false;
    if (furnToolbarHtml) {
      this._ctx = null;
      this._lastTargetKey = null;
      this._lastNotesSig = null;
      this._lastActionSig = null;
      this.teardownGuards();
      if (this._lastToolbarHtml !== furnToolbarHtml) {
        overlaysSlot.innerHTML = furnToolbarHtml;
        this._lastToolbarHtml = furnToolbarHtml;
        return true;
      }
      return false;
    }
    if (!livingPopoverCtx) {
      if (this._lastToolbarHtml) {
        overlaysSlot.innerHTML = "";
        this._lastToolbarHtml = "";
      } else if (this._lastTargetKey) {
        this.close({ animated: false });
      }
      return false;
    }
    const targetKey = `${space.space_id}:${livingPopoverCtx.room.room_id}:${livingPopoverCtx.index}`;
    const notesSig = renderFurniturePopoverNotesHtml(livingPopoverCtx.meta);
    const actionSig = `${isRoleInRoom}|${roleName}|${canPinNote}`;
    this._ctx = { ...livingPopoverCtx, space, vb, isRoleInRoom, roleName };
    const existingPop = overlaysSlot.querySelector?.("#mc-living-furn-popover");
    if (existingPop && this._lastTargetKey === targetKey) {
      if (this._closeTimer) {
        clearTimeout(this._closeTimer);
        this._closeTimer = null;
      }
      existingPop.classList?.remove?.("is-closing");
      if (this._lastNotesSig !== notesSig) {
        const slot = existingPop.querySelector?.(".mc-lfp-notes-slot");
        if (slot) slot.innerHTML = notesSig;
        this._lastNotesSig = notesSig;
        this.positionPopover(existingPop, livingPopoverCtx.item, vb);
      }
      if (this._lastActionSig !== actionSig) {
        const oldPrimary = existingPop.querySelector?.("#btn-lfp-whisper, #btn-lfp-invite");
        if (oldPrimary) {
          oldPrimary.id = isRoleInRoom ? "btn-lfp-whisper" : "btn-lfp-invite";
          oldPrimary.textContent = isRoleInRoom ? livingPopoverCtx.meta.actionLabel : `邀${roleName || "伙伴"}来这里`;
        }
        this._lastActionSig = actionSig;
      }
      return false;
    }
    this._lastToolbarHtml = "";
    this.teardownGuards();
    overlaysSlot.innerHTML = livingPopoverHtml;
    const pop = overlaysSlot.querySelector?.("#mc-living-furn-popover");
    this._lastTargetKey = targetKey;
    this._lastNotesSig = notesSig;
    this._lastActionSig = actionSig;
    if (pop) {
      this._bindHandlers(pop);
      this.positionPopover(pop, livingPopoverCtx.item, vb);
      if (!reducedMotion && !lite) {
        pop.classList?.add?.("is-entering");
        const clearEnter = () => pop.classList?.remove?.("is-entering");
        pop.addEventListener?.("animationend", clearEnter, { once: true });
        this._enterTimer = setTimeout(() => {
          this._enterTimer = null;
          clearEnter();
        }, 200);
      }
      this._installGuards(pop);
    }
    return false;
  }
}
