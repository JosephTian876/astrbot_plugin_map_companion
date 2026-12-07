/**
 * 陪伴地图 v3.4.0 · 实时硬件性能监控浮窗 (Brainstorm Bonus #3)
 * ----------------------------------------------------------------------------
 * - 可选开关的游戏级性能 HUD：实时显示 FPS / 帧耗时 (ms) / 活跃 rAF / JS 堆内存 / 渲染调用。
 * - 关闭时零定时器、零 rAF 占用；开启时可拖拽移动、不遮挡主画布交互。
 * - 严格零直接浏览器存储读写、零外部 CDN、全语义 CSS Token。
 */

export class FpsOverlayHud {
  constructor({ onClose = null } = {}) {
    this._onClose = typeof onClose === "function" ? onClose : null;
    this._visible = false;
    this._el = null;
    this._rafId = null;
    this._lastTs = 0;
    this._frameCount = 0;
    this._accumMs = 0;
    this._lastUpdateTs = 0;
    this._fps = 0;
    this._frameTimeMs = 0;
    this._origRaf = null;
    this._activeRafIds = new Set();
    this._dragState = null;
    this._metrics = {
      fps: 0,
      frameTimeMs: 0,
      activeRaf: 0,
      jsHeapMb: null,
      drawCalls: null,
      triangles: null,
    };
  }

  get visible() {
    return this._visible;
  }

  getSnapshot() {
    return { ...this._metrics, visible: this._visible };
  }

  setVisible(next) {
    const want = Boolean(next);
    if (want === this._visible) return this._visible;
    if (want) {
      this._start();
    } else {
      this._stop();
    }
    return this._visible;
  }

  toggle() {
    return this.setVisible(!this._visible);
  }

  _installRafHook() {
    if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") return;
    if (this._origRaf) return;
    const self = this;
    const origRaf = window.requestAnimationFrame.bind(window);
    const origCancel = typeof window.cancelAnimationFrame === "function"
      ? window.cancelAnimationFrame.bind(window)
      : null;
    this._origRaf = origRaf;
    this._origCancel = origCancel;
    window.requestAnimationFrame = function patchedRaf(cb) {
      let id = 0;
      id = origRaf((ts) => {
        self._activeRafIds.delete(id);
        return cb(ts);
      });
      self._activeRafIds.add(id);
      return id;
    };
    if (origCancel) {
      window.cancelAnimationFrame = function patchedCancelRaf(id) {
        self._activeRafIds.delete(id);
        return origCancel(id);
      };
    }
  }

  _uninstallRafHook() {
    if (typeof window === "undefined" || !this._origRaf) return;
    try {
      window.requestAnimationFrame = this._origRaf;
      if (this._origCancel) window.cancelAnimationFrame = this._origCancel;
    } catch (_) {}
    this._origRaf = null;
    this._origCancel = null;
    this._activeRafIds.clear();
  }

  _ensureDom() {
    if (typeof document === "undefined") return null;
    if (this._el && this._el.isConnected) return this._el;
    const el = document.createElement("aside");
    el.id = "mc-fps-overlay-hud";
    el.className = "mc-fps-hud";
    el.setAttribute("role", "status");
    el.setAttribute("aria-label", "实时性能监控浮窗");
    el.innerHTML = `
      <div class="mc-fps-hud-head" data-fps-drag>
        <span class="mc-fps-hud-fps" data-fps-val>-- FPS</span>
        <button type="button" class="mc-fps-hud-close" data-fps-close title="关闭性能浮窗" aria-label="关闭性能浮窗">✕</button>
      </div>
      <div class="mc-fps-hud-grid">
        <span>帧耗时 <strong data-fps-ms>-- ms</strong></span>
        <span>活跃 rAF <strong data-fps-raf>0</strong></span>
        <span>JS 内存 <strong data-fps-mem>--</strong></span>
        <span>DrawCall <strong data-fps-draws>--</strong></span>
      </div>
    `;
    el.querySelector("[data-fps-close]")?.addEventListener("click", () => {
      this.setVisible(false);
      if (this._onClose) this._onClose(false);
    });
    const dragHead = el.querySelector("[data-fps-drag]");
    if (dragHead) {
      dragHead.addEventListener("pointerdown", (ev) => {
        if (ev.target?.closest?.("[data-fps-close]")) return;
        const rect = el.getBoundingClientRect?.();
        if (!rect) return;
        this._dragState = { dx: ev.clientX - rect.left, dy: ev.clientY - rect.top };
        const onMove = (mv) => {
          if (!this._dragState || !this._el) return;
          const x = Math.max(8, Math.min((window.innerWidth || 1280) - 210, mv.clientX - this._dragState.dx));
          const y = Math.max(8, Math.min((window.innerHeight || 720) - 90, mv.clientY - this._dragState.dy));
          this._el.style.left = `${x}px`;
          this._el.style.top = `${y}px`;
          this._el.style.right = "auto";
        };
        const onUp = () => {
          this._dragState = null;
          window.removeEventListener("pointermove", onMove);
          window.removeEventListener("pointerup", onUp);
        };
        window.addEventListener("pointermove", onMove);
        window.addEventListener("pointerup", onUp);
      });
    }
    document.body?.appendChild?.(el);
    this._el = el;
    return el;
  }

  _sampleExternalStats() {
    let jsHeapMb = null;
    try {
      const mem = typeof performance !== "undefined" ? performance.memory : null;
      if (mem && Number.isFinite(mem.usedJSHeapSize)) {
        jsHeapMb = Math.round((mem.usedJSHeapSize / (1024 * 1024)) * 10) / 10;
      }
    } catch (_) {}
    let drawCalls = null;
    let triangles = null;
    try {
      const ext = typeof window !== "undefined" ? window.__MC_RENDER_STATS__ : null;
      if (ext && typeof ext === "object") {
        if (Number.isFinite(Number(ext.calls))) drawCalls = Number(ext.calls);
        if (Number.isFinite(Number(ext.triangles))) triangles = Number(ext.triangles);
      }
    } catch (_) {}
    return { jsHeapMb, drawCalls, triangles };
  }

  _renderMetrics() {
    if (!this._el) return;
    const fpsEl = this._el.querySelector("[data-fps-val]");
    const msEl = this._el.querySelector("[data-fps-ms]");
    const rafEl = this._el.querySelector("[data-fps-raf]");
    const memEl = this._el.querySelector("[data-fps-mem]");
    const drawEl = this._el.querySelector("[data-fps-draws]");
    if (fpsEl) {
      fpsEl.textContent = `${this._metrics.fps} FPS`;
      fpsEl.classList?.toggle?.("is-warn", this._metrics.fps >= 25 && this._metrics.fps < 50);
      fpsEl.classList?.toggle?.("is-risk", this._metrics.fps > 0 && this._metrics.fps < 25);
    }
    if (msEl) msEl.textContent = `${this._metrics.frameTimeMs.toFixed(1)} ms`;
    if (rafEl) rafEl.textContent = String(this._metrics.activeRaf);
    if (memEl) memEl.textContent = this._metrics.jsHeapMb != null ? `${this._metrics.jsHeapMb} MB` : "N/A";
    if (drawEl) drawEl.textContent = this._metrics.drawCalls != null ? String(this._metrics.drawCalls) : "空闲";
  }

  _tick = (ts) => {
    if (!this._visible) return;
    if (this._lastTs > 0) {
      const dt = Math.max(0.1, ts - this._lastTs);
      this._frameCount += 1;
      this._accumMs += dt;
    }
    this._lastTs = ts;
    if (this._lastUpdateTs === 0) this._lastUpdateTs = ts;
    if (ts - this._lastUpdateTs >= 450 && this._frameCount > 0) {
      const avgMs = this._accumMs / this._frameCount;
      const fps = Math.round(1000 / Math.max(1, avgMs));
      const ext = this._sampleExternalStats();
      this._metrics = {
        fps,
        frameTimeMs: Math.round(avgMs * 10) / 10,
        activeRaf: Math.max(0, this._activeRafIds.size),
        jsHeapMb: ext.jsHeapMb,
        drawCalls: ext.drawCalls,
        triangles: ext.triangles,
      };
      this._renderMetrics();
      this._frameCount = 0;
      this._accumMs = 0;
      this._lastUpdateTs = ts;
    }
    if (this._origRaf) {
      this._rafId = this._origRaf(this._tick);
    }
  };

  _start() {
    this._visible = true;
    this._lastTs = 0;
    this._frameCount = 0;
    this._accumMs = 0;
    this._lastUpdateTs = 0;
    this._ensureDom();
    this._installRafHook();
    if (this._origRaf) {
      this._rafId = this._origRaf(this._tick);
    }
  }

  _stop() {
    this._visible = false;
    if (this._rafId !== null && this._origCancel) {
      try {
        this._origCancel(this._rafId);
      } catch (_) {}
    }
    this._rafId = null;
    this._uninstallRafHook();
    if (this._el) {
      this._el.remove?.();
      this._el = null;
    }
  }

  destroy() {
    this._stop();
  }
}
