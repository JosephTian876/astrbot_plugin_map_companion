/**
 * 陪伴地图 · 4合1 场景画廊、自定义构图裁剪器与实时心情浮窗 (SceneArtGallery)
 * ----------------------------------------------------------------------------
 * 1. 默认「完整画幅」(object-fit: contain) + 同图低饱和柔和氛围衬底 (Ambient Matte)
 *    —— 100% 不裁切人物头部或乐器道具，零生硬黑边！
 * 2. 一键切换「铺满舞台」(cover，默认黄金上三分构图 50% 22%) + 「🎯 调整构图」交互式焦点
 *    裁剪器（舞台直拖焦点 + 1.0x–1.6x 微调缩放 + 三分构图参考线 + 重置/取消/保存持久化）。
 * 3. 「👁 纯净赏图」一键淡隐全部 HUD / 对话框 + 点击画面弹出全屏赏图灯箱（滚轮缩放 + 一键下载原图）。
 * 4. 实时同步陪伴小屋「心情」浮窗（完整心情随笔 + 喜/怒/哀/惧四维条 + 恢复实时同步按钮）。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { isImeEventGuarded } from "./ime-guard.js";
import { resolveAbsoluteImageUrl } from "./android-bridge-helpers.js";

export const DEFAULT_FRAMING = Object.freeze({
  fit_mode: "contain",
  focal_x: 50,
  focal_y: 22,
  zoom: 1.0,
});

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

export function normalizeFraming(raw) {
  const src = raw && typeof raw === "object" ? raw : {};
  const fit = src.fit_mode === "cover" ? "cover" : "contain";
  const fx = Number.isFinite(Number(src.focal_x)) ? clamp(Number(src.focal_x), 0, 100) : DEFAULT_FRAMING.focal_x;
  const fy = Number.isFinite(Number(src.focal_y)) ? clamp(Number(src.focal_y), 0, 100) : DEFAULT_FRAMING.focal_y;
  const zm = Number.isFinite(Number(src.zoom)) ? clamp(Number(src.zoom), 1.0, 1.6) : DEFAULT_FRAMING.zoom;
  return {
    fit_mode: fit,
    focal_x: Number(fx.toFixed(1)),
    focal_y: Number(fy.toFixed(1)),
    zoom: Number(zm.toFixed(2)),
  };
}

/**
 * 根据当前场景舞台容器宽高比自动匹配最佳生图画幅，源头避免裁切。
 */
export function detectStageAspectRatio(stageEl) {
  if (!stageEl) return "16:9";
  const w = stageEl.clientWidth || 1280;
  const h = stageEl.clientHeight || 720;
  const ratio = w / Math.max(1, h);
  if (ratio >= 1.55) return "16:9";
  if (ratio >= 1.32) return "3:2";
  if (ratio >= 1.1) return "4:3";
  if (ratio >= 0.88) return "1:1";
  return "3:4";
}

export class SceneArtGallery {
  constructor(app) {
    this.app = app;
    this.framing = { ...DEFAULT_FRAMING };
    this._savedFraming = { ...DEFAULT_FRAMING };
    this._lastFramingKey = "";
    this.cropAdjusting = false;
    this.pureArtMode = false;

    // Lightbox state
    this._lbZoom = 1.0;
    this._lbPanX = 0;
    this._lbPanY = 0;
    this._lbDragging = false;
    this._lbStart = null;
    this._lbSrc = "";
    this._lbName = "scene_art";

    // Crop drag state
    this._cropDragging = false;
    this._cropDragStart = null;

    this._bindEvents();
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  syncFromState(state) {
    const art = state?.scene_art || state?.scene_snapshot?.scene_art || null;
    const hasArt = Boolean(state?.resolvedSceneArtSrc || state?.scene_snapshot?.backdrop_url);
    const cacheKey = String(art?.cache_key || "");
    const placeId = String(state?.scene_snapshot?.place_id || "");
    const sig = `${cacheKey}|${placeId}|${JSON.stringify(art?.framing || null)}`;

    if (!this.cropAdjusting && sig !== this._lastFramingKey) {
      this._lastFramingKey = sig;
      if (art?.framing) {
        this.framing = normalizeFraming(art.framing);
        this._savedFraming = { ...this.framing };
      }
    }

    const stage = this._el("scene-stage");
    if (stage) {
      stage.dataset.artFit = this.framing.fit_mode;
      stage.style.setProperty("--art-fx", `${this.framing.focal_x}%`);
      stage.style.setProperty("--art-fy", `${this.framing.focal_y}%`);
      stage.style.setProperty("--art-zoom", String(this.framing.fit_mode === "cover" ? this.framing.zoom : 1.0));
      stage.classList.toggle("is-crop-adjusting", this.cropAdjusting);
      stage.classList.toggle("is-pure-art", this.pureArtMode && hasArt);
    }

    const fitGroup = this._el("scene-art-fit-group");
    if (fitGroup) fitGroup.hidden = !hasArt;
    this._el("btn-scene-fit-contain")?.classList.toggle("is-active", this.framing.fit_mode === "contain");
    this._el("btn-scene-fit-cover")?.classList.toggle("is-active", this.framing.fit_mode === "cover");

    const cropBtn = this._el("btn-scene-crop-adjust");
    if (cropBtn) {
      cropBtn.hidden = !hasArt || this.framing.fit_mode !== "cover";
      cropBtn.classList.toggle("is-active", this.cropAdjusting);
    }
    const pureBtn = this._el("btn-scene-pure-art");
    if (pureBtn) {
      pureBtn.hidden = !hasArt;
      pureBtn.classList.toggle("is-active", this.pureArtMode);
    }
    const exitPill = this._el("scene-pure-exit-pill");
    if (exitPill) exitPill.hidden = !(this.pureArtMode && hasArt);

    this._syncCropHud();
  }

  _syncCropHud() {
    const overlay = this._el("scene-crop-overlay");
    const bar = this._el("scene-crop-bar");
    if (overlay) overlay.hidden = !this.cropAdjusting;
    if (bar) bar.hidden = !this.cropAdjusting;
    if (!this.cropAdjusting) return;

    const crosshair = this._el("scene-crop-crosshair");
    if (crosshair) {
      crosshair.style.left = `${this.framing.focal_x}%`;
      crosshair.style.top = `${this.framing.focal_y}%`;
    }
    const slider = this._el("scene-crop-zoom-slider");
    if (slider) slider.value = String(this.framing.zoom);
    const readout = this._el("scene-crop-readout");
    if (readout) {
      readout.textContent = `焦点 ${Math.round(this.framing.focal_x)}% · ${Math.round(this.framing.focal_y)}% · ${this.framing.zoom.toFixed(2)}×`;
    }
  }

  async setFitMode(mode, { persist = true } = {}) {
    const clean = mode === "cover" ? "cover" : "contain";
    if (clean === "contain" && this.cropAdjusting) {
      this.cropAdjusting = false;
    }
    this.framing = { ...this.framing, fit_mode: clean };
    this._savedFraming = { ...this.framing };
    this.syncFromState(store.state);
    if (persist) {
      await this._persistFraming({ silent: true });
    }
  }

  enterCropAdjust() {
    if (this.framing.fit_mode !== "cover") {
      this.framing = { ...this.framing, fit_mode: "cover" };
    }
    this._savedFraming = { ...this.framing };
    this.cropAdjusting = true;
    this.pureArtMode = false;
    this.syncFromState(store.state);
  }

  cancelCropAdjust() {
    this.framing = { ...this._savedFraming };
    this.cropAdjusting = false;
    this.syncFromState(store.state);
  }

  resetCropDefault() {
    this.framing = {
      fit_mode: "cover",
      focal_x: DEFAULT_FRAMING.focal_x,
      focal_y: DEFAULT_FRAMING.focal_y,
      zoom: DEFAULT_FRAMING.zoom,
    };
    this.syncFromState(store.state);
  }

  async saveCropAdjust() {
    const ok = await this._persistFraming({ silent: false });
    if (ok) {
      this._savedFraming = { ...this.framing };
      this.cropAdjusting = false;
      this.syncFromState(store.state);
    }
  }

  async _persistFraming({ silent = false } = {}) {
    const art = store.state.scene_art || store.state.scene_snapshot?.scene_art || {};
    const placeId = store.state.scene_snapshot?.place_id || "";
    try {
      const res = await apiClient.saveSceneArtFraming({
        cache_key: art.cache_key || "",
        place_id: placeId,
        fit_mode: this.framing.fit_mode,
        focal_x: this.framing.focal_x,
        focal_y: this.framing.focal_y,
        zoom: this.framing.zoom,
      });
      if (res?.framing) {
        this.framing = normalizeFraming(res.framing);
        if (store.state.scene_art) {
          store.set({ scene_art: { ...store.state.scene_art, framing: this.framing } }, "scene_framing");
        }
      }
      if (!silent) this.app.ui?.toast("构图焦点已保存");
      return true;
    } catch (err) {
      if (!silent) this.app.ui?.toast(err.message || "保存构图失败", "risk");
      return false;
    }
  }

  togglePureArt(forced = null) {
    const hasArt = Boolean(store.state.resolvedSceneArtSrc || store.state.scene_snapshot?.backdrop_url);
    if (!hasArt) return;
    this.pureArtMode = forced === null ? !this.pureArtMode : Boolean(forced);
    if (this.pureArtMode) this.cropAdjusting = false;
    this.syncFromState(store.state);
  }

  openFullscreenLightbox() {
    const src = store.state.resolvedSceneArtSrc || store.state.scene_snapshot?.backdrop_url || "";
    if (!src) return;
    const modal = this._el("scene-art-lightbox");
    const img = this._el("scene-art-lb-img");
    const title = this._el("scene-art-lb-title");
    if (!modal || !img) return;
    this._lbSrc = src;
    this._lbName = `${store.state.scene_snapshot?.place_name || "scene_art"}.png`;
    this._lbZoom = 1.0;
    this._lbPanX = 0;
    this._lbPanY = 0;
    img.src = src;
    if (title) {
      const snap = store.state.scene_snapshot || {};
      title.textContent = `${snap.place_name || "此刻场景"} · ${snap.city || ""}`;
    }
    this._applyLightboxTransform();
    modal.hidden = false;
    modal.classList.add("is-open");
  }

  closeFullscreenLightbox() {
    const modal = this._el("scene-art-lightbox");
    if (!modal) return;
    modal.classList.remove("is-open");
    modal.hidden = true;
  }

  _applyLightboxTransform() {
    const img = this._el("scene-art-lb-img");
    const pct = this._el("scene-art-lb-zoom-pct");
    if (img) {
      img.style.transform = `translate3d(${this._lbPanX}px, ${this._lbPanY}px, 0) scale(${this._lbZoom})`;
    }
    if (pct) pct.textContent = `${Math.round(this._lbZoom * 100)}%`;
  }

  downloadOriginalArt() {
    const src = String(this._lbSrc || "").trim();
    if (!src) return false;
    const safeName = String(this._lbName || "scene_art.png").replace(/[\\/:*?"<>|]+/g, "_") || "scene_art.png";
    const appBridge = this.app?.mobileUx?.bridge;
    if (typeof appBridge?.downloadImage === "function" && appBridge.downloadImage(src, safeName)) {
      return true;
    }
    const win = typeof window !== "undefined" ? window : null;
    if (typeof win?.McAndroidBridge?.downloadImage === "function" && win.McAndroidBridge.downloadImage(src, safeName)) {
      return true;
    }
    if (typeof win?.CompanionAndroidBridge?.downloadImage === "function") {
      try {
        win.CompanionAndroidBridge.downloadImage(resolveAbsoluteImageUrl(src, win), safeName);
        return true;
      } catch (_) {}
    }
    if (typeof document !== "undefined") {
      const a = document.createElement("a");
      a.href = src;
      a.download = safeName;
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      a.remove();
      return true;
    }
    return false;
  }

  // ==================== 实时陪伴心情浮窗（委托给统一 MoodPopoverController） ====================
  openMoodPopover(anchorEl, opts = {}) {
    if (this.app?.moodPopover?.open) {
      this.app.moodPopover.open(anchorEl, opts);
      return;
    }
    const pop = this._el("mc-mood-popover");
    if (pop) pop.hidden = false;
  }

  _bindEvents() {
    if (typeof document === "undefined") return;

    this._el("btn-scene-fit-contain")?.addEventListener("click", () => this.setFitMode("contain"));
    this._el("btn-scene-fit-cover")?.addEventListener("click", () => this.setFitMode("cover"));
    this._el("btn-scene-crop-adjust")?.addEventListener("click", () => {
      if (this.cropAdjusting) this.cancelCropAdjust();
      else this.enterCropAdjust();
    });
    this._el("btn-scene-pure-art")?.addEventListener("click", () => this.togglePureArt());
    this._el("btn-scene-pure-exit")?.addEventListener("click", () => this.togglePureArt(false));
    this._el("btn-scene-pure-lightbox")?.addEventListener("click", () => this.openFullscreenLightbox());

    this._el("btn-scene-crop-reset")?.addEventListener("click", () => this.resetCropDefault());
    this._el("btn-scene-crop-cancel")?.addEventListener("click", () => this.cancelCropAdjust());
    this._el("btn-scene-crop-save")?.addEventListener("click", () => this.saveCropAdjust());
    this._el("scene-crop-zoom-slider")?.addEventListener("input", (e) => {
      this.framing = { ...this.framing, zoom: clamp(Number(e.target.value) || 1.0, 1.0, 1.6) };
      this.syncFromState(store.state);
    });

    // Click scene artwork -> Fullscreen Lightbox (when not adjusting crop)
    this._el("scene-backdrop")?.addEventListener("click", () => {
      if (this.cropAdjusting) return;
      const hasArt = Boolean(store.state.resolvedSceneArtSrc || store.state.scene_snapshot?.backdrop_url);
      if (hasArt) this.openFullscreenLightbox();
    });

    // Interactive stage drag in Crop Adjust mode
    const overlay = this._el("scene-crop-overlay");
    if (overlay) {
      overlay.addEventListener("pointerdown", (e) => {
        if (!this.cropAdjusting) return;
        e.preventDefault();
        this._cropDragging = true;
        this._cropDragStart = {
          x: e.clientX,
          y: e.clientY,
          fx: this.framing.focal_x,
          fy: this.framing.focal_y,
        };
        overlay.setPointerCapture?.(e.pointerId);
      });
      overlay.addEventListener("pointermove", (e) => {
        if (!this._cropDragging || !this._cropDragStart) return;
        const rect = overlay.getBoundingClientRect();
        const dxPct = ((e.clientX - this._cropDragStart.x) / Math.max(1, rect.width)) * 100;
        const dyPct = ((e.clientY - this._cropDragStart.y) / Math.max(1, rect.height)) * 100;
        this.framing = {
          ...this.framing,
          focal_x: Number(clamp(this._cropDragStart.fx - dxPct, 0, 100).toFixed(1)),
          focal_y: Number(clamp(this._cropDragStart.fy - dyPct, 0, 100).toFixed(1)),
        };
        this.syncFromState(store.state);
      });
      const stopCropDrag = () => {
        this._cropDragging = false;
        this._cropDragStart = null;
      };
      overlay.addEventListener("pointerup", stopCropDrag);
      overlay.addEventListener("pointercancel", stopCropDrag);
    }

    // Lightbox controls (wheel zoom, pan, download, close)
    this._el("btn-scene-lb-close")?.addEventListener("click", () => this.closeFullscreenLightbox());
    this._el("btn-scene-lb-download")?.addEventListener("click", () => this.downloadOriginalArt());
    this._el("btn-scene-lb-zoom-in")?.addEventListener("click", () => {
      this._lbZoom = clamp(this._lbZoom * 1.25, 1.0, 4.0);
      this._applyLightboxTransform();
    });
    this._el("btn-scene-lb-zoom-out")?.addEventListener("click", () => {
      this._lbZoom = clamp(this._lbZoom / 1.25, 1.0, 4.0);
      if (this._lbZoom <= 1.02) { this._lbZoom = 1.0; this._lbPanX = 0; this._lbPanY = 0; }
      this._applyLightboxTransform();
    });
    this._el("btn-scene-lb-zoom-reset")?.addEventListener("click", () => {
      this._lbZoom = 1.0; this._lbPanX = 0; this._lbPanY = 0;
      this._applyLightboxTransform();
    });
    const lbCanvas = this._el("scene-art-lb-stage");
    if (lbCanvas) {
      lbCanvas.addEventListener("wheel", (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.16 : 1 / 1.16;
        this._lbZoom = clamp(this._lbZoom * factor, 1.0, 4.0);
        if (this._lbZoom <= 1.02) { this._lbZoom = 1.0; this._lbPanX = 0; this._lbPanY = 0; }
        this._applyLightboxTransform();
      }, { passive: false });
      lbCanvas.addEventListener("pointerdown", (e) => {
        if (e.target === lbCanvas) {
          this.closeFullscreenLightbox();
          return;
        }
        if (this._lbZoom <= 1.02) return;
        this._lbDragging = true;
        this._lbStart = { x: e.clientX, y: e.clientY, px: this._lbPanX, py: this._lbPanY };
        lbCanvas.setPointerCapture?.(e.pointerId);
      });
      lbCanvas.addEventListener("pointermove", (e) => {
        if (!this._lbDragging || !this._lbStart) return;
        this._lbPanX = this._lbStart.px + (e.clientX - this._lbStart.x);
        this._lbPanY = this._lbStart.py + (e.clientY - this._lbStart.y);
        this._applyLightboxTransform();
      });
      const stopLb = () => { this._lbDragging = false; this._lbStart = null; };
      lbCanvas.addEventListener("pointerup", stopLb);
      lbCanvas.addEventListener("pointercancel", stopLb);
    }

    // Mood badge clicks -> toggle unified MoodPopoverController
    for (const id of ["sidebar-mood-badge", "vn-mood-pill", "sheet-mood-badge"]) {
      this._el(id)?.addEventListener("click", (e) => {
        e.stopPropagation();
        this.app?.moodPopover?.toggle?.(e.currentTarget);
      });
    }

    // Close pure art / lightbox on Escape (outside-click for mood popover is handled by MoodPopoverController)
    document.addEventListener("keydown", (e) => {
      if (isImeEventGuarded(e)) return;
      if (e.key !== "Escape") return;
      const lb = this._el("scene-art-lightbox");
      if (lb && !lb.hidden) {
        this.closeFullscreenLightbox();
        return;
      }
      if (this.cropAdjusting) {
        this.cancelCropAdjust();
        return;
      }
      if (this.pureArtMode) {
        this.togglePureArt(false);
      }
    });
  }
}
