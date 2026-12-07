/**
 * 陪伴地图 · 移动端与嵌入 WebUI 旗舰交互总控 (mobile-ux-controller.js)
 * ----------------------------------------------------------------------------
 * 低耦合独立模块，与桌面端 (>=768px) 零冲突、与主线分支 100% 无合并冲突：
 * - Tab 1 (3D 地图)：右侧 42×42 玻璃图标轨 (图层/定位/进屋/工具)、定位快捷气泡、
 *   极简底栏比例尺+迷你指南针、三档丝滑拖拽弹簧吸附 Apple-Maps Bottom Sheet。
 * - Tab 2 (此刻场景)：顶部 ··· 场景选项入口、底部叙事条点击展开/收起。
 * - Tab 3 (室内平面)：46px 单行顶栏 (空间/楼层/工坊)、SVG 画布单指平移+双指捏合缩放+双击居中、
 *   底部紧凑房间 Peek 栏点击展开。
 * - 全局与 ?embed=android 桥接：顶栏 ☰ 溢出菜单、?embed=android&theme=light|dark 零 FOUC 主题同步、
 *   window.__MC_READY__ + CompanionAndroidBridge 安全桥接、无 WebGL2 优雅降级提示。
 * - 100% 沙盒 iframe 安全（零直接浏览器存储读写，完全兼容不透明源沙盒）。
 */

import { store } from "./state-store.js";
import { mcIcon } from "./mc-icons.js";
import { probeWebGLSupportCached } from "./webgl-probe.js";
import { isImeEventGuarded } from "./ime-guard.js";
import { applyNativeThemeAndPalette, handleNativeBackStack, registerNativeDownloadResultHandler, resolveAbsoluteImageUrl, resolveCanonicalTheme } from "./android-bridge-helpers.js";

let _sheetsRendererPromise = null;
function loadMobileSheetsRenderer() {
  if (!_sheetsRendererPromise) {
    _sheetsRendererPromise = import("./mobile-sheets-renderer.js").catch((err) => {
      _sheetsRendererPromise = null;
      throw err;
    });
  }
  return _sheetsRendererPromise;
}

function computeMobileScaleBar(zoom, lat = 0, maxWidthPx = 74) {
  const z = Number.isFinite(zoom) ? zoom : 2;
  const cosLat = Math.max(0.08, Math.cos((clamp(Number.isFinite(lat) ? lat : 0, -85, 85) * Math.PI) / 180));
  const mpp = (78271.51696 * cosLat) / Math.pow(2, z);
  const maxM = mpp * maxWidthPx;
  const pow10 = Math.pow(10, Math.floor(Math.log10(Math.max(1, maxM))));
  let nice = pow10;
  for (const mul of [5, 2, 1]) {
    if (mul * pow10 <= maxM) { nice = mul * pow10; break; }
  }
  const widthPx = Math.max(24, Math.min(maxWidthPx, Math.round(nice / Math.max(1e-6, mpp))));
  return { meters: nice, widthPx, label: nice >= 1000 ? `${Math.round(nice / 1000).toLocaleString("en-US")} 公里` : `${Math.round(nice)} 米` };
}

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

export function parseEmbedParams(searchStr = "") {
  const out = { embed: "", isAndroidEmbed: false, themeParam: "" };
  try {
    const sp = new URLSearchParams(String(searchStr || ""));
    const embed = String(sp.get("embed") || "").trim().toLowerCase();
    const theme = String(sp.get("theme") || "").trim().toLowerCase();
    out.embed = embed;
    out.isAndroidEmbed = embed === "android";
    out.themeParam = theme === "dark" || theme === "light" ? theme : "";
  } catch (_) {
    /* ignore malformed query */
  }
  return out;
}

export function detectMobileViewport({ width = 1440, height = 900, embed = "" } = {}) {
  if (String(embed || "").toLowerCase() === "android") return true;
  const w = Number(width) || 1440;
  const h = Number(height) || 900;
  return w < 768 || (h <= 500 && w <= 960);
}

export function computeSnapDetent({
  currentSnap = "peek",
  startHeight = 70,
  endHeight = 70,
  velocityY = 0,
  viewportHeight = 844,
  peekHeight = 70,
} = {}) {
  const vh = Math.max(320, Number(viewportHeight) || 844);
  const peekH = Math.max(54, Number(peekHeight) || 70);
  const halfH = Math.round(vh * 0.46);
  const fullH = Math.round(vh * 0.82);
  const deltaH = endHeight - startHeight;

  if (Math.abs(deltaH) < 10 && Math.abs(velocityY) < 0.25) {
    const order = ["peek", "half", "full"];
    return order[(order.indexOf(currentSnap) + 1) % order.length];
  }
  if (velocityY < -0.45) return currentSnap === "peek" ? "half" : "full";
  if (velocityY > 0.45) return currentSnap === "full" ? "half" : "peek";

  const candidates = [
    { name: "peek", dist: Math.abs(endHeight - peekH) },
    { name: "half", dist: Math.abs(endHeight - halfH) },
    { name: "full", dist: Math.abs(endHeight - fullH) },
  ];
  candidates.sort((a, b) => a.dist - b.dist);
  return candidates[0].name;
}

export function createAndroidBridge(app, win = typeof window !== "undefined" ? window : null) {
  const nativeBridge = () => (win && win.CompanionAndroidBridge) || null;
  const savePostcardImpl = (dataUrl, filename = "companion-postcard.png") => {
    try {
      const nb = nativeBridge();
      const safeUrl = String(dataUrl || "");
      const safeName = String(filename || "companion-postcard.png");
      if (nb && typeof nb.saveOrSharePostcard === "function") {
        nb.saveOrSharePostcard(safeUrl, safeName);
        return true;
      }
      if (nb && typeof nb.savePostcardPng === "function") {
        nb.savePostcardPng(safeUrl, safeName);
        return true;
      }
      if (typeof document !== "undefined" && safeUrl) {
        const a = document.createElement("a");
        a.href = safeUrl;
        a.download = safeName;
        document.body.appendChild(a);
        a.click();
        a.remove();
        return true;
      }
    } catch (_) {}
    return false;
  };
  return {
    get isEmbedded() {
      return Boolean(win && document?.documentElement?.dataset?.embed === "android");
    },
    get hasNativeDownloadImage() {
      const nb = nativeBridge();
      return Boolean(nb && (typeof nb.downloadImage === "function" || typeof nb.saveOrSharePostcard === "function"));
    },
    triggerHaptic(style = "light") {
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.triggerHaptic === "function") {
          nb.triggerHaptic(String(style || "light"));
          return true;
        }
        if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
          navigator.vibrate(style === "heavy" ? 22 : style === "medium" ? 14 : 8);
          return true;
        }
      } catch (_) {}
      return false;
    },
    savePostcardPng(dataUrl, filename = "companion-postcard.png") {
      return savePostcardImpl(dataUrl, filename);
    },
    saveOrSharePostcard(dataUrl, filename = "companion-postcard.png") {
      return savePostcardImpl(dataUrl, filename);
    },
    downloadImage(urlOrDataUrl, filename = "scene_art.png") {
      const safeUrl = resolveAbsoluteImageUrl(urlOrDataUrl, win);
      const safeName = String(filename || "scene_art.png").replace(/[\\/:*?"<>|]+/g, "_") || "scene_art.png";
      if (!safeUrl) return false;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.downloadImage === "function") { nb.downloadImage(safeUrl, safeName); return true; }
        if (safeUrl.startsWith("data:")) return savePostcardImpl(safeUrl, safeName);
        if (typeof document === "undefined") return false;
        const a = Object.assign(document.createElement("a"), { href: safeUrl, download: safeName, rel: "noopener" });
        document.body.appendChild(a); a.click(); a.remove(); return true;
      } catch (_) { return false; }
    },
    openNativeSubView(target = "") {
      const clean = String(target || "").trim().toLowerCase();
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.openNativeSubView === "function") {
          nb.openNativeSubView(clean);
          return true;
        }
        if (clean === "privacy" && nb && typeof nb.openNativePrivacy === "function") {
          nb.openNativePrivacy();
          return true;
        }
        if (clean === "radar" && nb && typeof nb.openNativeRadar === "function") {
          nb.openNativeRadar();
          return true;
        }
      } catch (_) {}
      if (clean === "privacy") app?.ui?.openModal?.("modal-settings");
      else if (clean === "radar") app?.locateUser?.();
      return false;
    },
    openNativePrivacy() {
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.openNativePrivacy === "function") {
          nb.openNativePrivacy();
          return true;
        }
        if (nb && typeof nb.openNativeSubView === "function") {
          nb.openNativeSubView("privacy");
          return true;
        }
      } catch (_) {}
      app?.ui?.openModal?.("modal-settings");
      return false;
    },
    openNativeRadar() {
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.openNativeRadar === "function") {
          nb.openNativeRadar();
          return true;
        }
        if (nb && typeof nb.openNativeSubView === "function") {
          nb.openNativeSubView("radar");
          return true;
        }
      } catch (_) {}
      app?.locateUser?.();
      return false;
    },
    notifyViewChanged(view = "map") {
      const clean = String(view || "map").trim().toLowerCase();
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.onViewChanged === "function") {
          nb.onViewChanged(clean);
          return true;
        }
      } catch (_) {}
      return false;
    },
    openQuickChat(context = {}) {
      const raw = context && typeof context === "object" ? context : {};
      const payload = { ...raw, kind: raw.kind || raw.surface || "landmark" };
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.openQuickChat === "function") {
          nb.openQuickChat(JSON.stringify(payload));
          return true;
        }
      } catch (_) {}
      return false;
    },
    openExternalNavigation({ lat, lng, name = "", label = "" } = {}) {
      const nLat = Number(lat);
      const nLng = Number(lng);
      const title = String(label || name || "").trim();
      if (!Number.isFinite(nLat) || !Number.isFinite(nLng)) return false;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.openExternalNavigation === "function") {
          nb.openExternalNavigation(nLat, nLng, title);
          return true;
        }
      } catch (_) {}
      const url = `https://www.openstreetmap.org/?mlat=${nLat.toFixed(6)}&mlon=${nLng.toFixed(6)}#map=16/${nLat.toFixed(6)}/${nLng.toFixed(6)}`;
      try {
        if (win && typeof win.open === "function") {
          const opened = win.open(url, "_blank", "noopener,noreferrer");
          if (opened) return false;
        }
      } catch (_) {}
      app?.ui?.toast?.(`坐标 ${nLat.toFixed(4)}, ${nLng.toFixed(4)}${title ? ` · ${title}` : ""}`, "info");
      return false;
    },
    notifyReady(detail = {}) {
      if (!win) return;
      win.__MC_READY__ = true;
      try {
        win.dispatchEvent(new CustomEvent("mc:ready", { detail }));
      } catch (_) {}
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.onMapReady === "function") {
          const payload = JSON.stringify({ ready: true, ...detail });
          try {
            nb.onMapReady(payload);
          } catch (_) {
            // 兼容旧版 0 参 Kotlin @JavascriptInterface onMapReady() 签名，消除 1100ms 超时等待
            nb.onMapReady();
          }
        }
      } catch (_) {}
    },
  };
}

export function hasWebGLSupport() {
  return probeWebGLSupportCached().webgl;
}

export class MobileUxController {
  constructor(app) {
    this.app = app;
    this.params = typeof window !== "undefined" ? parseEmbedParams(window.location?.search) : parseEmbedParams("");
    this.bridge = createAndroidBridge(app);
    this._mounted = false;
    this._activeSheetType = null;
    this._mapBound = null;
    this._scaleRaf = null;
    this._indoorObserver = null;
    this._indoorTransform = { scale: 1, x: 0, y: 0 };
    this._webglBannerDismissed = false;
    this._embedThemeLocked = Boolean(this.params.themeParam);
    this._resizeRaf = null;
    this._lastActiveView = store.state?.activeView || "map";
    this._suppressNextViewCallback = false;
  }

  switchViewFromNative(view) {
    const clean = String(view || "").trim().toLowerCase();
    if (!["map", "scene", "indoor"].includes(clean)) return false;
    this._suppressNextViewCallback = true;
    try {
      this.app?.switchView?.(clean);
    } finally {
      this._suppressNextViewCallback = false;
    }
    const actual = store.state?.activeView || "map";
    this._lastActiveView = actual;
    if (actual !== clean) {
      this.bridge.notifyViewChanged(actual);
      return false;
    }
    return true;
  }

  isMobileActive() {
    if (typeof window === "undefined") return false;
    return detectMobileViewport({
      width: window.innerWidth,
      height: window.innerHeight,
      embed: this.params.embed,
    });
  }

  applyEmbedTheme(mode, palette = undefined) { return applyNativeThemeAndPalette(this.app, this, mode, palette); }

  mount() {
    if (this._mounted || typeof document === "undefined") return;
    this._mounted = true;

    window.McAndroidBridge = this.bridge;
    window.__MC_SET_THEME__ = (mode, palette) => this.applyEmbedTheme(mode, palette);
    window.__MC_SWITCH_VIEW__ = (view) => this.switchViewFromNative(view);
    window.__MC_HANDLE_BACK__ = () => handleNativeBackStack(this.app, this);
    registerNativeDownloadResultHandler(this.app, window);

    if (this.params.isAndroidEmbed) {
      document.documentElement.dataset.embed = "android";
      document.documentElement.classList.add("mc-embed-android");
    }
    if (this.params.themeParam) {
      this.applyEmbedTheme(this.params.themeParam);
    }

    this._syncViewportClass();
    this._mountTopbarChrome();
    this._mountMapMobileControls();
    this._mountPeekSheetEnhancements();
    this._mountSceneMobileControls();
    this._mountSharedBottomSheet();
    this._observeIndoorRoot();
    this._bindGlobalEvents();
    this.sync(store.state);
  }

  notifyReady() {
    this._bindMapEngineListeners();
    this._syncWebglNotice();
    this.sync(store.state);
    this.bridge.notifyReady({
      embed: this.params.embed || "browser",
      mobile: this.isMobileActive(),
      theme: document.documentElement.dataset.theme || "muji_paper",
      webgl: hasWebGLSupport(),
    });
  }

  _syncViewportClass() {
    const mobile = this.isMobileActive();
    document.documentElement.classList.toggle("mc-mobile-ui", mobile);
    if (!mobile && this._activeSheetType) this.closeSheet();
    if (!mobile) this._setLocatePopover(false);
  }

  _bindGlobalEvents() {
    const onResize = () => {
      if (this._resizeRaf) cancelAnimationFrame(this._resizeRaf);
      this._resizeRaf = requestAnimationFrame(() => {
        this._resizeRaf = null;
        this._syncViewportClass();
        this._syncScaleAndCompass();
        this.app?.mapEngine?.resize?.();
      });
    };
    window.addEventListener("resize", onResize, { passive: true });
    window.addEventListener("orientationchange", onResize, { passive: true });

    document.addEventListener("click", (ev) => {
      const pop = document.getElementById("mc-mobile-locate-pop");
      const locBtn = document.getElementById("btn-m-rail-locate");
      if (pop && !pop.hidden && !pop.contains(ev.target) && !locBtn?.contains(ev.target)) {
        this._setLocatePopover(false);
      }
    });

    window.addEventListener("keydown", (ev) => {
      if (isImeEventGuarded(ev)) return;
      if (ev.key === "Escape") {
        if (this._activeSheetType) this.closeSheet();
        this._setLocatePopover(false);
      }
    });

    document.getElementById("settings-theme-grid")?.addEventListener("click", () => {
      this._embedThemeLocked = false;
    });
  }

  _mountTopbarChrome() {
    const shortLabels = { map: "地图", scene: "场景", indoor: "室内" };
    document.querySelectorAll(".mc-triad-btn[data-view]").forEach((btn) => {
      const view = btn.getAttribute("data-view");
      if (!shortLabels[view] || btn.querySelector(".mc-triad-short")) return;
      const span = document.createElement("span");
      span.className = "mc-triad-short";
      span.textContent = shortLabels[view];
      btn.appendChild(span);
      btn.classList.add("has-mobile-short");
    });

    const rightBar = document.querySelector(".mc-topbar-right");
    if (rightBar && !document.getElementById("btn-mobile-overflow")) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.id = "btn-mobile-overflow";
      btn.className = "mc-btn mc-btn-sm mc-btn-icon";
      btn.setAttribute("aria-label", "更多菜单");
      btn.title = "手账、工坊、设置、离线包与独立全屏页";
      btn.innerHTML = mcIcon("menu");
      btn.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("overflow");
      });
      rightBar.appendChild(btn);
    }
  }

  _mountMapMobileControls() {
    const viewMap = document.getElementById("view-map");
    if (!viewMap) return;

    if (!document.getElementById("mc-mobile-search-fallback")) {
      const fb = document.createElement("button");
      fb.type = "button";
      fb.id = "mc-mobile-search-fallback";
      fb.className = "mc-m-search-fallback";
      fb.setAttribute("aria-label", "搜索地点、家具、手账与设置");
      fb.innerHTML = `${mcIcon("search")}<span>搜索地点、城市或山脉</span>`;
      fb.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        document.getElementById("btn-open-global-search")?.click();
      });
      viewMap.appendChild(fb);
    }

    if (!document.getElementById("mc-mobile-webgl-banner")) {
      const banner = document.createElement("div");
      banner.id = "mc-mobile-webgl-banner";
      banner.className = "mc-m-webgl-banner";
      banner.setAttribute("role", "status");
      banner.hidden = true;
      banner.innerHTML = `
        <span>设备暂不支持 WebGL 3D 加速，已切换至纯文字陪伴卡片</span>
        <button type="button" class="mc-m-webgl-banner-close" aria-label="关闭提示">✕</button>
      `;
      banner.querySelector(".mc-m-webgl-banner-close")?.addEventListener("click", () => {
        this._webglBannerDismissed = true;
        banner.hidden = true;
      });
      const stackHost = document.getElementById("mc-m-top-stack") || viewMap;
      stackHost.appendChild(banner);
    }

    if (!document.getElementById("mc-mobile-measure-bar")) {
      const mbar = document.createElement("div");
      mbar.id = "mc-mobile-measure-bar";
      mbar.className = "mc-m-measure-bar";
      mbar.hidden = true;
      mbar.innerHTML = `
        <span id="mc-m-measure-text">${mcIcon("ruler")} 轻点地图添加测距点</span>
        <span style="display:inline-flex;gap:4px;">
          <button type="button" class="mc-btn mc-btn-sm" id="btn-m-measure-undo">撤销</button>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-m-measure-done">完成</button>
        </span>
      `;
      mbar.querySelector("#btn-m-measure-undo")?.addEventListener("click", () => {
        this.app?.mapEngine?.undoMeasurePoint?.();
        this.syncMeasureBar();
      });
      mbar.querySelector("#btn-m-measure-done")?.addEventListener("click", () => {
        this.app?.mapEngine?.clearMeasure?.();
        this.app?.mapEngine?.toggleMeasureMode?.(false);
        this.syncMeasureBar();
      });
      const stackHost = document.getElementById("mc-m-top-stack") || viewMap;
      stackHost.appendChild(mbar);
    }

    if (!document.getElementById("mc-mobile-map-rail")) {
      const rail = document.createElement("div");
      rail.id = "mc-mobile-map-rail";
      rail.className = "mc-m-rail";
      rail.setAttribute("aria-label", "地图快捷控制轨");
      rail.innerHTML = `
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-menu" title="更多菜单（手账/工坊/设置/离线包）" aria-label="更多菜单" hidden>${mcIcon("menu")}</button>
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-layers" title="图层与视角" aria-label="切换地图图层">${mcIcon("layers")}</button>
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-locate" title="定位切换" aria-label="定位伙伴或我的位置">${mcIcon("locate")}</button>
        <button type="button" class="mc-m-rail-btn is-accent" id="btn-m-rail-indoor" title="进入空间" aria-label="进入空间" hidden>${mcIcon("home")}</button>
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-tools" title="地图工具箱" aria-label="打开地图工具">${mcIcon("toolbox")}</button>
      `;
      rail.querySelector("#btn-m-rail-menu")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this._setLocatePopover(false);
        this.openSheet("overflow");
      });
      rail.querySelector("#btn-m-rail-layers")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this._setLocatePopover(false);
        this.openSheet("layers");
      });
      rail.querySelector("#btn-m-rail-locate")?.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.bridge.triggerHaptic("light");
        const pop = document.getElementById("mc-mobile-locate-pop");
        this._setLocatePopover(pop ? pop.hidden : true);
      });
      rail.querySelector("#btn-m-rail-indoor")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("medium");
        this._setLocatePopover(false);
        this.app?.enterIndoorForPlace?.();
      });
      rail.querySelector("#btn-m-rail-tools")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this._setLocatePopover(false);
        this.openSheet("tools");
      });
      viewMap.appendChild(rail);
    }

    if (!document.getElementById("mc-mobile-locate-pop")) {
      const pop = document.createElement("div");
      pop.id = "mc-mobile-locate-pop";
      pop.className = "mc-m-locate-pop";
      pop.setAttribute("role", "menu");
      pop.hidden = true;
      pop.innerHTML = `
        <button type="button" class="mc-m-locate-opt" id="btn-m-loc-role">${mcIcon("heart")}<span>定位TA</span></button>
        <button type="button" class="mc-m-locate-opt" id="btn-m-loc-user">${mcIcon("phone")}<span>我的位置</span></button>
        <button type="button" class="mc-m-locate-opt" id="btn-m-loc-dual">${mcIcon("globe")}<span>双城全景</span></button>
      `;
      pop.querySelector("#btn-m-loc-role")?.addEventListener("click", () => {
        this._setLocatePopover(false);
        this.bridge.triggerHaptic("light");
        this.app?.locateRole?.();
      });
      pop.querySelector("#btn-m-loc-user")?.addEventListener("click", () => {
        this._setLocatePopover(false);
        this.bridge.triggerHaptic("light");
        this.app?.locateUser?.();
      });
      pop.querySelector("#btn-m-loc-dual")?.addEventListener("click", () => {
        this._setLocatePopover(false);
        this.bridge.triggerHaptic("light");
        this._flyToDualCityOverview();
      });
      viewMap.appendChild(pop);
    }

    if (!document.getElementById("mc-mobile-bottom-chrome")) {
      const bar = document.createElement("div");
      bar.id = "mc-mobile-bottom-chrome";
      bar.className = "mc-m-bottom-chrome";
      bar.innerHTML = `
        <div class="mc-m-scale-pill" id="mc-mobile-scale-pill" aria-label="地图比例尺">
          <span class="mc-m-scale-line" id="mc-m-scale-line"></span>
          <span id="mc-m-scale-label">500 米</span>
        </div>
        <button type="button" class="mc-m-compass-btn" id="mc-mobile-compass" title="点击回正北方" aria-label="回正北方" hidden>
          <svg viewBox="0 0 32 32" width="22" height="22" id="mc-m-compass-needle" aria-hidden="true">
            <polygon points="16,4 20,16 16,13.5 12,16" fill="var(--mc-risk)" />
            <polygon points="16,28 20,16 16,18.5 12,16" fill="currentColor" opacity="0.55" />
            <circle cx="16" cy="16" r="2.2" fill="currentColor" />
          </svg>
        </button>
      `;
      bar.querySelector("#mc-mobile-compass")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.app?.mapEngine?.resetNorth?.();
      });
      viewMap.appendChild(bar);
    }
  }

  _setLocatePopover(open) {
    const pop = document.getElementById("mc-mobile-locate-pop");
    const btn = document.getElementById("btn-m-rail-locate");
    if (!pop) return;
    pop.hidden = !open;
    btn?.classList.toggle("is-active", Boolean(open));
  }

  _flyToDualCityOverview() {
    const state = store.state;
    const snap = state?.scene_snapshot;
    const live = state?.scope === "group" ? null : state?.user_live_context || snap?.user_live_context;
    const dArc = state?.scope === "group" ? null : snap?.distance_arc;
    const rLat = Number(snap?.latitude);
    const rLng = Number(snap?.longitude);
    const uLat = live?.location?.available ? Number(live.location.lat) : Number(dArc?.user_lat);
    const uLng = live?.location?.available ? Number(live.location.lng) : Number(dArc?.user_lng);
    const mlMap = this.app?.mapEngine?.mlMap;

    if (state?.mapSubView === "custom") this.app?.switchMapSubView?.("world");
    if (mlMap && Number.isFinite(rLat) && Number.isFinite(rLng) && Number.isFinite(uLat) && Number.isFinite(uLng)) {
      try {
        mlMap.fitBounds(
          [[Math.min(rLng, uLng), Math.min(rLat, uLat)], [Math.max(rLng, uLng), Math.max(rLat, uLat)]],
          { padding: { top: 80, bottom: 130, left: 48, right: 64 }, maxZoom: 11.5, duration: 1200 }
        );
        return;
      } catch (_) {}
    }
    this.app?.mapEngine?.flyToSpace?.();
  }

  _mountPeekSheetEnhancements() {
    const sheet = document.getElementById("mobile-sheet");
    const handle = document.getElementById("mobile-sheet-handle");
    const headerRow = handle?.querySelector(".mc-sheet-header-row");
    if (!sheet || !handle || !headerRow) return;

    if (!document.getElementById("btn-sheet-peek-cta")) {
      const moodBadge = document.getElementById("sheet-mood-badge");
      const rightWrap = document.createElement("div");
      rightWrap.className = "mc-sheet-header-right";
      rightWrap.style.cssText = "display:inline-flex;align-items:center;gap:6px;flex-shrink:0;";
      if (moodBadge && moodBadge.parentElement === headerRow) rightWrap.appendChild(moodBadge);
      const cta = document.createElement("button");
      cta.type = "button";
      cta.id = "btn-sheet-peek-cta";
      cta.innerHTML = `${mcIcon("image")}<span>场景</span>`;
      cta.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      cta.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.bridge.triggerHaptic("light");
        this.app?.switchView?.("scene");
      });
      rightWrap.appendChild(cta);
      headerRow.appendChild(rightWrap);
    }

    let dragging = false;
    let startY = 0;
    let startHeight = 70;
    let lastY = 0;
    let lastTs = 0;
    let velocityY = 0;
    const getPeekH = () => (window.innerHeight <= 500 ? 60 : 70);

    const applySnap = (snap) => {
      sheet.classList.remove("is-dragging");
      sheet.style.height = "";
      sheet.dataset.snap = snap;
      if (this.app?.ui) this.app.ui._sheetSnap = snap;
      this._syncBottomChromeVisibility();
    };

    handle.addEventListener(
      "pointerdown",
      (ev) => {
        if (!this.isMobileActive() || ev.target?.closest?.("button")) return;
        ev.stopImmediatePropagation();
        dragging = true;
        startY = ev.clientY;
        lastY = ev.clientY;
        lastTs = performance.now();
        velocityY = 0;
        startHeight = sheet.getBoundingClientRect().height || getPeekH();
        sheet.classList.add("is-dragging");
        handle.setPointerCapture?.(ev.pointerId);
      },
      { capture: true }
    );

    handle.addEventListener(
      "pointermove",
      (ev) => {
        if (!dragging) return;
        ev.stopImmediatePropagation();
        const now = performance.now();
        velocityY = (ev.clientY - lastY) / Math.max(1, now - lastTs);
        lastY = ev.clientY;
        lastTs = now;
        const nextH = clamp(startHeight + (startY - ev.clientY), getPeekH() - 8, Math.round(window.innerHeight * 0.85));
        sheet.style.height = `${Math.round(nextH)}px`;
      },
      { capture: true }
    );

    const endDrag = (ev) => {
      if (!dragging) return;
      ev.stopImmediatePropagation();
      dragging = false;
      const curHeight = sheet.getBoundingClientRect().height || startHeight;
      const nextSnap = computeSnapDetent({
        currentSnap: sheet.dataset.snap || "peek",
        startHeight,
        endHeight: curHeight,
        velocityY,
        viewportHeight: window.innerHeight,
        peekHeight: getPeekH(),
      });
      this.bridge.triggerHaptic("light");
      applySnap(nextSnap);
    };
    handle.addEventListener("pointerup", endDrag, { capture: true });
    handle.addEventListener("pointercancel", endDrag, { capture: true });
  }

  _syncBottomChromeVisibility() {
    const bar = document.getElementById("mc-mobile-bottom-chrome");
    const sheet = document.getElementById("mobile-sheet");
    if (!bar) return;
    const raised = sheet && !sheet.classList.contains("is-hidden") && sheet.dataset.snap !== "peek";
    bar.classList.toggle("is-sheet-raised", Boolean(raised));
  }

  _mountSceneMobileControls() {
    const tools = document.querySelector("#view-scene .mc-scene-top-tools");
    if (tools && !document.getElementById("btn-mobile-scene-more")) {
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.id = "btn-mobile-scene-more";
      moreBtn.className = "mc-scene-glass-btn";
      moreBtn.setAttribute("aria-label", "更多场景选项");
      moreBtn.title = "定制重绘、画幅、纯净赏图、神态、室内、手账与场景记录";
      moreBtn.textContent = "···";
      moreBtn.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("scene");
      });
      tools.appendChild(moreBtn);
    }
    if (tools && !document.getElementById("btn-embed-scene-menu")) {
      const embedMenu = document.createElement("button");
      embedMenu.type = "button";
      embedMenu.id = "btn-embed-scene-menu";
      embedMenu.className = "mc-embed-menu-btn";
      embedMenu.setAttribute("aria-label", "更多菜单");
      embedMenu.title = "手账、工坊、设置与离线包";
      embedMenu.innerHTML = mcIcon("menu");
      embedMenu.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("overflow");
      });
      tools.appendChild(embedMenu);
    }

    const vnCard = document.querySelector("#view-scene .mc-vn-card");
    const speech = document.getElementById("vn-speech-text");
    if (vnCard && speech && !speech.dataset.mobileExpandBound) {
      speech.dataset.mobileExpandBound = "1";
      speech.addEventListener("click", () => {
        if (!this.isMobileActive()) return;
        vnCard.classList.toggle("is-expanded");
      });
    }
  }

  _observeIndoorRoot() {
    const root = document.getElementById("indoor-renderer-root");
    if (!root) return;
    this._decorateIndoorStage();
    if (typeof MutationObserver !== "undefined") {
      this._indoorObserver = new MutationObserver(() => this._decorateIndoorStage());
      this._indoorObserver.observe(root, { childList: true });
    }
  }

  _decorateIndoorStage() {
    const root = document.getElementById("indoor-renderer-root");
    const card = root?.querySelector(".mc-indoor-stage-card");
    if (!card) return;

    const state = store.state;
    const spaces = state?.indoor_spaces || [];
    const space =
      spaces.find((s) => s.space_id === state?.activeIndoorSpaceId) ||
      spaces.find((s) => s.place_id === state?.scene_snapshot?.place_id) ||
      spaces[0] ||
      null;
    const floors = Array.isArray(space?.floors) && space.floors.length ? space.floors : [{ floor_id: "F1", label: "1层" }];
    const activeFloor = floors.find((f) => f.floor_id === state?.activeIndoorFloorId) || floors[0];
    const shortFloor = String(activeFloor?.label || "1层").split(/[·\s]/)[0] || "1层";

    if (!card.querySelector("#mc-mobile-indoor-bar")) {
      const bar = document.createElement("div");
      bar.id = "mc-mobile-indoor-bar";
      bar.className = "mc-m-indoor-bar";
      bar.innerHTML = `
        <button type="button" class="mc-m-indoor-space-btn" id="btn-m-indoor-space" aria-label="切换室内空间">
          <span class="mc-m-indoor-space-label">${mcIcon("home")} ${esc(space?.name || "室内空间")}</span>
          <span aria-hidden="true">▾</span>
        </button>
        <button type="button" class="mc-m-indoor-floor-btn" id="btn-m-indoor-floor" aria-label="切换楼层">
          <span>${esc(shortFloor)}</span><span aria-hidden="true">▾</span>
        </button>
        <button type="button" class="mc-m-indoor-ws-btn ${state?.indoorStudioOpen ? "is-active" : ""}" id="btn-m-indoor-workshop" aria-label="室内工坊">
          <span>${mcIcon("wrench")} 工坊</span>
        </button>
        <button type="button" class="mc-embed-menu-btn" id="btn-embed-indoor-menu" aria-label="更多菜单" title="手账、工坊、设置与离线包">${mcIcon("menu")}</button>
      `;
      bar.querySelector("#btn-embed-indoor-menu")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("overflow");
      });
      bar.querySelector("#btn-m-indoor-space")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("indoor-space");
      });
      bar.querySelector("#btn-m-indoor-floor")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("indoor-floor");
      });
      bar.querySelector("#btn-m-indoor-workshop")?.addEventListener("click", () => {
        this.bridge.triggerHaptic("light");
        this.openSheet("indoor-workshop");
      });
      card.insertBefore(bar, card.firstChild);
    }

    const svgBox = card.querySelector(".mc-indoor-svg-box");
    const svgEl = svgBox?.querySelector("#mc-indoor-svg") || svgBox?.querySelector("svg");
    if (svgBox && svgEl) {
      this._applyIndoorTransform(svgEl);
      if (!svgBox.querySelector("#btn-m-indoor-fit")) {
        const fitBtn = document.createElement("button");
        fitBtn.type = "button";
        fitBtn.id = "btn-m-indoor-fit";
        fitBtn.className = "mc-m-indoor-fit-btn";
        fitBtn.textContent = "⟲ 居中";
        fitBtn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        fitBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          this.bridge.triggerHaptic("light");
          this._indoorTransform = { scale: 1, x: 0, y: 0 };
          this._applyIndoorTransform(svgEl);
        });
        svgBox.appendChild(fitBtn);
      }
      if (!svgBox.dataset.mobilePanZoomBound) {
        svgBox.dataset.mobilePanZoomBound = "1";
        this._bindIndoorPanZoom(svgBox, svgEl);
      }
    }

    const footer = card.querySelector(".mc-indoor-footer");
    if (footer && !footer.querySelector(".mc-m-indoor-peek-handle")) {
      const handleBtn = document.createElement("button");
      handleBtn.type = "button";
      handleBtn.className = "mc-m-indoor-peek-handle";
      handleBtn.setAttribute("aria-label", "展开或收起房间详情");
      handleBtn.addEventListener("click", () => footer.classList.toggle("is-expanded"));
      footer.insertBefore(handleBtn, footer.firstChild);
    }
  }

  _applyIndoorTransform(svgEl) {
    if (!svgEl) return;
    const { scale, x, y } = this._indoorTransform;
    if (Math.abs(scale - 1) < 0.005 && Math.abs(x) < 0.5 && Math.abs(y) < 0.5) {
      svgEl.style.transform = "";
    } else {
      svgEl.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) scale(${scale.toFixed(3)})`;
    }
  }

  _bindIndoorPanZoom(svgBox, svgEl) {
    const pointers = new Map();
    let lastDist = 0;
    let lastMid = null;
    let lastTapTs = 0;
    const getDist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    const getMid = (a, b) => ({ x: (a.x + b.x) * 0.5, y: (a.y + b.y) * 0.5 });

    svgBox.addEventListener("pointerdown", (ev) => {
      if (!this.isMobileActive() || svgEl.classList.contains("is-dragging-furn")) return;
      if (ev.target?.closest?.("button, .mc-living-furn-popover, .mc-furn-mini-toolbar")) return;
      pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY, startX: ev.clientX, startY: ev.clientY });
      if (pointers.size === 2) {
        const [p1, p2] = [...pointers.values()];
        lastDist = getDist(p1, p2);
        lastMid = getMid(p1, p2);
      } else if (pointers.size === 1) {
        const now = performance.now();
        if (now - lastTapTs < 290 && !ev.target?.closest?.("[data-furn-room]")) {
          this._indoorTransform = { scale: 1, x: 0, y: 0 };
          this._applyIndoorTransform(svgEl);
          lastTapTs = 0;
        } else {
          lastTapTs = now;
        }
      }
    });

    svgBox.addEventListener("pointermove", (ev) => {
      if (!this.isMobileActive() || !pointers.has(ev.pointerId) || svgEl.classList.contains("is-dragging-furn")) return;
      const prev = pointers.get(ev.pointerId);
      pointers.set(ev.pointerId, { ...prev, x: ev.clientX, y: ev.clientY });

      if (pointers.size === 2) {
        const [p1, p2] = [...pointers.values()];
        const dist = getDist(p1, p2);
        const mid = getMid(p1, p2);
        if (lastDist > 0 && lastMid) {
          this._indoorTransform.scale = clamp(this._indoorTransform.scale * (dist / lastDist), 0.85, 3.2);
          this._indoorTransform.x = clamp(this._indoorTransform.x + (mid.x - lastMid.x), -320, 320);
          this._indoorTransform.y = clamp(this._indoorTransform.y + (mid.y - lastMid.y), -260, 260);
          this._applyIndoorTransform(svgEl);
        }
        lastDist = dist;
        lastMid = mid;
      } else if (pointers.size === 1) {
        if (Math.hypot(ev.clientX - prev.startX, ev.clientY - prev.startY) > 5) {
          this._indoorTransform.x = clamp(this._indoorTransform.x + (ev.clientX - prev.x), -320, 320);
          this._indoorTransform.y = clamp(this._indoorTransform.y + (ev.clientY - prev.y), -260, 260);
          this._applyIndoorTransform(svgEl);
        }
      }
    });

    const clearPtr = (ev) => {
      const wasMulti = pointers.size >= 2;
      pointers.delete(ev.pointerId);
      if (wasMulti && pointers.size === 1) {
        const [remId, rem] = [...pointers.entries()][0];
        pointers.set(remId, { x: rem.x, y: rem.y, startX: rem.x, startY: rem.y });
      }
      if (pointers.size < 2) {
        lastDist = 0;
        lastMid = null;
      }
    };
    svgBox.addEventListener("pointerup", clearPtr);
    svgBox.addEventListener("pointercancel", clearPtr);
  }

  _mountSharedBottomSheet() {
    if (document.getElementById("mc-mobile-bottom-sheet")) return;
    const backdrop = document.createElement("div");
    backdrop.id = "mc-mobile-sheet-backdrop";
    backdrop.className = "mc-m-sheet-backdrop";
    backdrop.hidden = true;
    backdrop.addEventListener("click", () => this.closeSheet());

    const sheet = document.createElement("section");
    sheet.id = "mc-mobile-bottom-sheet";
    sheet.className = "mc-m-bottom-sheet";
    sheet.setAttribute("role", "dialog");
    sheet.setAttribute("aria-modal", "true");
    sheet.hidden = true;
    sheet.innerHTML = `
      <div class="mc-m-bs-handle" aria-hidden="true"></div>
      <div class="mc-m-bs-head">
        <h3 class="mc-m-bs-title" id="mc-m-bs-title">选项</h3>
        <button type="button" class="mc-m-bs-close" id="btn-m-bs-close" aria-label="关闭">✕</button>
      </div>
      <div class="mc-m-bs-body" id="mc-m-bs-body"></div>
    `;
    sheet.querySelector("#btn-m-bs-close")?.addEventListener("click", () => this.closeSheet());
    document.body.append(backdrop, sheet);
  }

  openSheet(type) {
    if (this.app?.customSceneArt?.isOpen) {
      this.app.customSceneArt.close();
    }
    this._activeSheetType = type;
    const backdrop = document.getElementById("mc-mobile-sheet-backdrop");
    const sheet = document.getElementById("mc-mobile-bottom-sheet");
    if (!backdrop || !sheet) return;
    this.refreshSheet();
    backdrop.hidden = false;
    sheet.hidden = false;
  }

  closeSheet() {
    this._activeSheetType = null;
    const backdrop = document.getElementById("mc-mobile-sheet-backdrop");
    const sheet = document.getElementById("mc-mobile-bottom-sheet");
    if (backdrop) backdrop.hidden = true;
    if (sheet) sheet.hidden = true;
  }

  refreshSheet() {
    const sheetType = this._activeSheetType;
    if (!sheetType) return;
    const titleEl = document.getElementById("mc-m-bs-title");
    const bodyEl = document.getElementById("mc-m-bs-body");
    loadMobileSheetsRenderer()
      .then((mod) => {
        if (this._activeSheetType !== sheetType) return;
        mod?.renderMobileBottomSheet?.(
          {
            app: this.app,
            bridge: this.bridge,
            closeSheet: () => this.closeSheet(),
            refreshSheet: () => this.refreshSheet(),
            syncMeasureBar: () => this.syncMeasureBar(),
            openOfflineManager: () => this.openOfflineManager(),
          },
          sheetType,
          titleEl,
          bodyEl
        );
      })
      .catch(() => {});
  }

  async openOfflineManager() {
    this.app?.ui?.openModal?.("modal-settings");
    await this.app?.ensureOfflinePacksUi?.();
    const toggleBtn = document.getElementById("btn-toggle-offline-panel");
    if (toggleBtn && toggleBtn.getAttribute("aria-expanded") !== "true") toggleBtn.click();
    setTimeout(() => {
      document.getElementById("settings-offline-packs-section")?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    }, 140);
  }

  _bindMapEngineListeners() {
    const mlMap = this.app?.mapEngine?.mlMap;
    if (!mlMap || this._mapBound === mlMap) return;
    this._mapBound = mlMap;
    const scheduleSync = () => {
      if (this._scaleRaf) return;
      this._scaleRaf = requestAnimationFrame(() => {
        this._scaleRaf = null;
        this._syncScaleAndCompass();
      });
    };
    mlMap.on?.("move", scheduleSync);
    mlMap.on?.("zoom", scheduleSync);
    mlMap.on?.("rotate", scheduleSync);
    mlMap.on?.("load", scheduleSync);
    scheduleSync();
  }

  _syncScaleAndCompass() {
    const engine = this.app?.mapEngine;
    const mlLive = Boolean(engine?.mlMap && !engine?._webglContextLost && engine?.activeTier !== "tier0_offline");
    const mlMap = mlLive ? engine.mlMap : null;
    const scaleLine = document.getElementById("mc-m-scale-line");
    const scaleLabel = document.getElementById("mc-m-scale-label");
    const compassBtn = document.getElementById("mc-mobile-compass");
    const needle = document.getElementById("mc-m-compass-needle");

    if (mlMap && typeof mlMap.getZoom === "function") {
      const spec = computeMobileScaleBar(mlMap.getZoom(), mlMap.getCenter?.()?.lat || 0, 74);
      if (scaleLine && spec?.widthPx) scaleLine.style.width = `${Math.max(24, Math.min(78, Math.round(spec.widthPx)))}px`;
      if (scaleLabel && spec?.label) scaleLabel.textContent = spec.label;

      const bearing = Number(mlMap.getBearing?.() || 0);
      if (compassBtn) compassBtn.hidden = Math.abs(bearing) <= 1.5;
      if (needle) needle.style.transform = `rotate(${(-bearing).toFixed(1)}deg)`;
    } else if (compassBtn) {
      compassBtn.hidden = true;
    }
  }

  _syncWebglNotice() {
    const banner = document.getElementById("mc-mobile-webgl-banner");
    if (!banner) return;
    banner.hidden = this._webglBannerDismissed || hasWebGLSupport() || store.state?.activeView !== "map";
  }

  syncMeasureBar() {
    const bar = document.getElementById("mc-mobile-measure-bar");
    const txt = document.getElementById("mc-m-measure-text");
    if (!bar) return;
    const active = Boolean(this.app?.mapEngine?.measureActive);
    bar.hidden = !active;
    if (active && txt) {
      const rawMsg = (document.querySelector("#ge-measure-banner .mc-ge-measure-text")?.textContent || "轻点地图添加测距点").replace(/^📏\s*/, "").trim();
      txt.innerHTML = `${mcIcon("ruler")} ${esc(rawMsg || "轻点地图添加测距点")}`;
    }
  }

  _ensureEmbedSearchMenu(geSearchVisible) {
    const isAndroid = this.params.isAndroidEmbed || document.documentElement?.dataset?.embed === "android";
    const searchBar = document.querySelector("#ge-search-shell .mc-ge-search-bar");
    let mountedInBar = false;
    if (isAndroid && searchBar) {
      let btn = document.getElementById("btn-embed-search-menu");
      if (!btn) {
        btn = document.createElement("button");
        btn.type = "button";
        btn.id = "btn-embed-search-menu";
        btn.className = "mc-embed-menu-btn";
        btn.setAttribute("aria-label", "更多菜单");
        btn.title = "手账、工坊、设置与离线包";
        btn.innerHTML = mcIcon("menu");
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          this.bridge.triggerHaptic("light");
          this.openSheet("overflow");
        });
        searchBar.appendChild(btn);
      }
      mountedInBar = Boolean(geSearchVisible);
    }
    const railMenu = document.getElementById("btn-m-rail-menu");
    if (railMenu) {
      railMenu.hidden = !(isAndroid && !mountedInBar);
    }
  }

  sync(state = store.state) {
    if (!this._mounted || !state) return;

    const curView = state.activeView || "map";
    if (curView !== this._lastActiveView) {
      this._lastActiveView = curView;
      if (!this._suppressNextViewCallback) {
        this.bridge.notifyViewChanged(curView);
      }
    }

    if (this._embedThemeLocked && this.params.themeParam) {
      const target = resolveCanonicalTheme(this.params.themeParam, "dawn");
      if (document.documentElement.dataset.theme !== target) {
        document.documentElement.dataset.theme = target;
      }
      if (state.config && state.config.ui_theme !== target) {
        state.config.ui_theme = target;
      }
    }

    this._bindMapEngineListeners();

    const railIndoor = document.getElementById("btn-m-rail-indoor");
    if (railIndoor) railIndoor.hidden = !(state.indoor_spaces || []).length;

    const locUserBtn = document.getElementById("btn-m-loc-user");
    if (locUserBtn) {
      const isGroup = state.scope === "group";
      const live = isGroup ? null : state.user_live_context || state.scene_snapshot?.user_live_context;
      const dArc = isGroup ? null : state.scene_snapshot?.distance_arc;
      locUserBtn.hidden = !(
        !isGroup &&
        ((live?.available && live?.location?.available) ||
          (Number.isFinite(Number(dArc?.user_lat)) && Number.isFinite(Number(dArc?.user_lng))))
      );
    }

    const worldLayer = document.getElementById("map-layer-world");
    const geSearchVisible = Boolean(
      worldLayer?.classList.contains("is-active") &&
        worldLayer?.classList.contains("has-ge-hud") &&
        document.getElementById("ge-search-shell")
    );
    const fallbackSearch = document.getElementById("mc-mobile-search-fallback");
    if (fallbackSearch) fallbackSearch.hidden = geSearchVisible;
    this._ensureEmbedSearchMenu(geSearchVisible);

    this._syncWebglNotice();
    this.syncMeasureBar();
    this._syncScaleAndCompass();
    this._syncBottomChromeVisibility();

    if (state.activeView === "indoor") this._decorateIndoorStage();
    if (this._activeSheetType) this.refreshSheet();
  }
}
