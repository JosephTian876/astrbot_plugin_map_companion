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

import { resolveUserFocusLatLng, store } from "./state-store.js";
import { keepSheetPosition, sheetSignature, sheetTarget } from "./mobile-sheet-state.js";
import { apiClient } from "./api-client.js";
import { routeSseEventToApp } from "./sse-sync-client.js";
import { mcIcon } from "./mc-icons.js";
import { probeWebGLSupportCached } from "./webgl-probe.js";
import { isImeEventGuarded } from "./ime-guard.js";
import {
  applyNativeThemeAndPalette,
  createAndroidBridge,
  handleNativeBackStack,
  registerAndroidNativeHooks,
  registerNativeDownloadResultHandler,
  resolveCanonicalTheme,
} from "./android-bridge-helpers.js";
import { resolveKnownThemeOrNull } from "./ecosystem-bridge.js";
export { createAndroidBridge };

let _sheetsRendererPromise = null;
let _sheetsLoadAttempts = 0;
function loadMobileSheetsRenderer() {
  if (!_sheetsRendererPromise) {
    const attempt = _sheetsLoadAttempts++;
    const src = "./mobile-sheets-renderer.js?v=1.3.0" + (attempt ? "&retry=" + attempt : "");
    _sheetsRendererPromise = import(src).catch((err) => {
      _sheetsRendererPromise = null;
      throw err;
    });
  }
  return _sheetsRendererPromise;
}

let _mapHudPromise = null;
function loadMobileMapHud(retry = false) {
  if (!_mapHudPromise) {
    const pending = retry
      ? import("./mobile-map-hud.js?v=1.3.0&retry=1")
      : import("./mobile-map-hud.js?v=1.3.0");
    _mapHudPromise = pending.catch((err) => {
      _mapHudPromise = null;
      throw err;
    });
  }
  return _mapHudPromise;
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
  const out = { embed: "", isAndroidEmbed: false, themeParam: "", isGenericThemeParam: false, locksEmbedTheme: false };
  try {
    const sp = new URLSearchParams(String(searchStr || ""));
    const embed = String(sp.get("embed") || "").trim().toLowerCase();
    const theme = String(sp.get("theme") || "").trim().toLowerCase();
    out.embed = embed;
    out.isAndroidEmbed = embed === "android";
    const isGeneric = theme === "dark" || theme === "light";
    out.themeParam = isGeneric
      ? theme
      : (resolveKnownThemeOrNull(theme) || "");
    out.isGenericThemeParam = isGeneric;
    out.locksEmbedTheme = Boolean(out.themeParam) && (out.isAndroidEmbed || !isGeneric);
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
  const peekH = Math.max(54, Number(peekHeight) || 74);
  const halfH = Math.round(vh * 0.46);
  const fullH = Math.round(vh * 0.80);
  const deltaH = endHeight - startHeight;

  if (Math.abs(deltaH) < 10 && Math.abs(velocityY) < 0.25) {
    const order = ["peek", "half", "full"];
    return order[(order.indexOf(currentSnap) + 1) % order.length];
  }
  if (velocityY < -0.45) {
    return (endHeight >= (halfH + fullH) * 0.52 || velocityY < -1.35)
      ? "full"
      : (currentSnap === "peek" ? "half" : "full");
  }
  if (velocityY > 0.45) {
    return (endHeight <= (peekH + halfH) * 0.55 || velocityY > 1.35)
      ? "peek"
      : (currentSnap === "full" ? "half" : "peek");
  }

  const candidates = [
    { name: "peek", dist: Math.abs(endHeight - peekH) },
    { name: "half", dist: Math.abs(endHeight - halfH) },
    { name: "full", dist: Math.abs(endHeight - fullH) },
  ];
  candidates.sort((a, b) => a.dist - b.dist);
  return candidates[0].name;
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
    this._embedThemeLocked = Boolean(this.params.locksEmbedTheme);
    this._resizeRaf = null;
    this._lastActiveView = store.state?.activeView || "map";
    this._suppressNextViewCallback = false;
    this.mapHud = null;
  }

  getState() { return store.state; }
  syncMapChrome() { this.mapHud?.syncChrome?.(store.state); }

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
    this._nativeHooksCleanup = registerAndroidNativeHooks(this.app, this, {
      store,
      apiClient,
      routeEvent: routeSseEventToApp,
      win: window,
      doc: document,
    });

    if (this.params.isAndroidEmbed) {
      document.documentElement.dataset.embed = "android";
      document.documentElement.classList.add("mc-embed-android");
    }
    if (this.params.isAndroidEmbed && this.params.themeParam) {
      this.applyEmbedTheme(this.params.themeParam);
    } else if (this.params.locksEmbedTheme && this.params.themeParam) {
      const target = resolveCanonicalTheme(this.params.themeParam, "dawn");
      if (this.app?.ecosystemBridge?.applySyncedTheme) {
        this.app.ecosystemBridge.applySyncedTheme(target, { persist: false, broadcast: false });
      } else {
        document.documentElement.dataset.theme = target;
      }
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
    const finish = () => {
      this._syncWebglNotice();
      this.sync(store.state);
      this.bridge.notifyReady({
        embed: this.params.embed || "browser",
        mobile: this.isMobileActive(),
        theme: document.documentElement.dataset.theme || "muji_paper",
        webgl: hasWebGLSupport(),
      });
    };
    if (this.isMobileActive() && !this.mapHud) {
      this._ensureMobileMapHud();
      if (_mapHudPromise) {
        _mapHudPromise.then(finish, finish);
        return;
      }
    }
    finish();
  }

  _ensureMobileMapHud(retry = false) {
    if (this.mapHud || typeof document === "undefined" || !this.isMobileActive()) return;
    loadMobileMapHud(retry)
      .then((mod) => {
        if (this.mapHud || !this.isMobileActive()) return;
        this.mapHud = mod?.mountMobileMapHud?.(this) || null;
        this._setHudFallback(!this.mapHud);
        this.mapHud?.syncChrome?.(store.state);
        this.app?.mapEngine?._offlineRecovery?.syncPillHost?.();
        this._syncScaleAndCompass();
        this._syncBottomChromeVisibility();
      })
      .catch(() => this._setHudFallback(!this.mapHud));
  }

  _setHudFallback(show) {
    for (const id of ["mc-mobile-search-fallback", "btn-mobile-hud-retry"]) {
      const el = document.getElementById(id);
      if (el) el.hidden = !show;
    }
  }

  _syncViewportClass() {
    const mobile = this.isMobileActive();
    document.documentElement.classList.toggle("mc-mobile-ui", mobile);
    if (mobile) this._ensureMobileMapHud();
    this.app?.mapEngine?._offlineRecovery?.syncPillHost?.();
    if (!mobile && this._activeSheetType) this.closeSheet();
    if (!mobile) this.mapHud?.closeSearch?.();
    if (!mobile) this.mapHud?.setHudHidden?.(false);
    this._syncBottomChromeVisibility();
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

    window.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || isImeEventGuarded(ev) || ev.defaultPrevented || !this.isMobileActive()) return;
      if (document.querySelector("dialog[open], .mc-modal-backdrop.is-open") || this.app?.globalSearch?.isOpen) return;
      if (this._activeSheetType) this.closeSheet();
      else if (store.state?.workshopOpen || store.state?.photoWallOpen) return;
      else if (this.mapHud?.isLayersOpen) this.mapHud.closeLayers();
      else if (this.mapHud?.isSearchOpen) this.mapHud.closeSearch();
      else if (this.mapHud?.isHudHidden) this.mapHud.setHudHidden(false);
      else return;
      ev.preventDefault();
      ev.stopImmediatePropagation();
    }, true);

    document.addEventListener("click", (ev) => {
      if (ev.target?.closest?.("#settings-theme-grid")) {
        this._embedThemeLocked = false;
      }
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
      btn.innerHTML = mcIcon("ellipsis");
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
      const retry = document.createElement("button");
      retry.id = "btn-mobile-hud-retry";
      retry.className = "mc-btn mc-btn-primary";
      retry.type = "button";
      retry.textContent = "重试加载地图工具";
      retry.addEventListener("click", () => this._ensureMobileMapHud(true));
      retry.hidden = fb.hidden = true;
      viewMap.append(fb, retry);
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
      const railStub = document.createElement("div");
      railStub.id = "mc-mobile-map-rail";
      railStub.className = "mc-m-rail";
      railStub.setAttribute("aria-label", "地图快捷控制轨");
      viewMap.appendChild(railStub);
    }
    this._ensureMobileMapHud();
  }

  _setLocatePopover() {}

  _flyToDualCityOverview() {
    const state = store.state;
    const snap = state?.scene_snapshot;
    const focus = resolveUserFocusLatLng(state);
    const rLat = snap?.latitude;
    const rLng = snap?.longitude;
    const uLat = focus?.lat;
    const uLng = focus?.lng;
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
    sheet.dataset.mobileGestureOwned = "1";

    if (!document.getElementById("btn-sheet-peek-chevron")) {
      const moodBadge = document.getElementById("sheet-mood-badge");
      const rightWrap = document.createElement("div");
      rightWrap.className = "mc-sheet-header-right";
      rightWrap.style.cssText = "display:inline-flex;align-items:center;gap:4px;flex-shrink:0;";
      if (moodBadge && moodBadge.parentElement === headerRow) rightWrap.appendChild(moodBadge);
      const chevron = document.createElement("button");
      chevron.type = "button";
      chevron.id = "btn-sheet-peek-chevron";
      chevron.className = "mc-sheet-peek-chevron";
      chevron.setAttribute("aria-label", "展开或收起状态面板");
      chevron.setAttribute("aria-expanded", "false");
      chevron.title = "展开或收起状态详情";
      chevron.innerHTML = mcIcon("chevronUp");
      chevron.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      chevron.addEventListener("pointerup", (ev) => ev.stopPropagation());
      chevron.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.bridge.triggerHaptic("light");
        const nextSnap = (sheet.dataset.snap || "peek") === "peek" ? "half" : "peek";
        applySnap(nextSnap);
      });
      rightWrap.appendChild(chevron);
      headerRow.appendChild(rightWrap);
    }

    let dragging = false;
    let startY = 0;
    let startHeight = 70;
    let lastY = 0;
    let lastTs = 0;
    let velocityY = 0;
    const getPeekH = () => parseFloat(getComputedStyle(sheet).getPropertyValue("--mc-m-sheet-peek")) || 74;
    const summary = document.getElementById("sheet-summary");
    const body = document.getElementById("mobile-sheet-body");

    const applySnap = (snap) => {
      sheet.classList.remove("is-dragging");
      sheet.style.height = "";
      sheet.dataset.snap = snap;
      summary?.setAttribute("aria-expanded", String(snap !== "peek"));
      document.getElementById("btn-sheet-peek-chevron")?.setAttribute("aria-expanded", String(snap !== "peek"));
      if (body) {
        if (snap === "peek" && body.contains(document.activeElement)) summary?.focus({ preventScroll: true });
        body.inert = snap === "peek";
      }
      if (snap !== "peek") {
        this.mapHud?.setHudHidden?.(false);
        this.mapHud?.closeLayers?.();
        this.mapHud?.setLayersOpen?.(false);
        this.app?.ui?.closePlacePopover?.();
      }
      if (this.app?.ui) this.app.ui._sheetSnap = snap;
      this._syncBottomChromeVisibility();
    };

    this.collapseMainSheetToPeek = () => applySnap("peek");
    // Pointer taps already settle through the drag handler. Allow accessibility
    // services to issue an activation without generating a pointer sequence.
    summary?.addEventListener("click", (ev) => {
      if (ev.detail === 0) applySnap(sheet.dataset.snap === "peek" ? "full" : "peek");
    });
    summary?.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" && ev.key !== " ") return;
      ev.preventDefault();
      ev.stopPropagation();
      applySnap(sheet.dataset.snap === "peek" ? "full" : "peek");
    });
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
    // A touch tap can synthesize a second click at the original coordinate
    // after the panel has moved. That point may now contain a map action.
    handle.addEventListener("touchend", ev => {
      if (ev.cancelable && !ev.target?.closest?.("button")) ev.preventDefault();
    }, { passive: false });
    handle.addEventListener("pointerup", endDrag, { capture: true });
    handle.addEventListener("pointercancel", endDrag, { capture: true });
  }

  _syncBottomChromeVisibility() {
    const bar = document.getElementById("mc-mobile-bottom-chrome");
    const sheet = document.getElementById("mobile-sheet");
    const blocked = Boolean(this.isMobileActive() &&
      (this._activeSheetType || store.state?.workshopOpen || store.state?.photoWallOpen));
    const view = document.getElementById("view-map");
    if (sheet) {
      const wasBlocked = sheet.classList.contains("is-obscured");
      if (blocked && !wasBlocked) {
        this._mapFocus = document.activeElement;
        this._mapScroll = document.getElementById("mobile-sheet-body")?.scrollTop || 0;
      }
      sheet.classList.toggle("is-obscured", blocked);
      sheet.inert = blocked || sheet.classList.contains("is-hidden") || sheet.classList.contains("is-immersive-hidden");
      if (view) view.inert = blocked;
      if (!blocked && wasBlocked) {
        const body = document.getElementById("mobile-sheet-body");
        if (body) body.scrollTop = this._mapScroll;
        const focus = this._mapFocus;
        this._mapFocus = null;
        if (focus?.isConnected && !document.querySelector("dialog[open], .mc-modal-backdrop.is-open")) {
          focus.focus({ preventScroll: true });
        }
      }
    }
    if (!bar) return;
    const raised = sheet && !sheet.classList.contains("is-hidden") && sheet.dataset.snap !== "peek";
    bar.classList.toggle("is-sheet-raised", Boolean(raised));
    bar.inert = Boolean(raised || this.mapHud?.isHudHidden);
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
      const expand = document.getElementById("btn-vn-expand");
      const toggleText = () => {
        if (!this.isMobileActive()) return;
        const open = vnCard.classList.toggle("is-expanded");
        expand?.setAttribute("aria-expanded", String(open));
        if (expand) expand.textContent = open ? "收起" : "展开";
      };
      speech.addEventListener("click", toggleText);
      expand?.addEventListener("click", toggleText);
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

    const svgBox = card.querySelector(".mc-indoor-svg-box");
    const svgEl = svgBox?.querySelector("#mc-indoor-svg") || svgBox?.querySelector("svg");
    if (svgBox && svgEl) {
      if (!svgBox.querySelector("#btn-m-indoor-fit")) {
        const fitBtn = document.createElement("button");
        fitBtn.type = "button";
        fitBtn.id = "btn-m-indoor-fit";
        fitBtn.className = "mc-m-indoor-fit-btn";
        fitBtn.textContent = "↺ 居中";
        fitBtn.hidden = true;
        fitBtn.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        fitBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          this.bridge.triggerHaptic("light");
          this._indoorTransform = { scale: 1, x: 0, y: 0 };
          this._applyIndoorTransform(svgEl);
        });
        svgBox.appendChild(fitBtn);
      }
      this._applyIndoorTransform(svgEl);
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
      handleBtn.setAttribute("aria-expanded", "false");
      handleBtn.setAttribute("aria-controls", "mc-indoor-room-details");
      handleBtn.addEventListener("click", () => {
        const open = footer.classList.toggle("is-expanded");
        handleBtn.setAttribute("aria-expanded", String(open));
        footer.scrollTop = 0;
      });
      footer.insertBefore(handleBtn, footer.firstChild);
    }
  }

  _applyIndoorTransform(svgEl) {
    if (!svgEl) return;
    const { scale, x, y } = this._indoorTransform;
    const isIdentity = Math.abs(scale - 1) < 0.005 && Math.abs(x) < 0.5 && Math.abs(y) < 0.5;
    if (isIdentity) {
      svgEl.style.transform = "";
    } else {
      svgEl.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) scale(${scale.toFixed(3)})`;
    }
    const fitBtn =
      svgEl.closest?.(".mc-indoor-svg-box")?.querySelector?.("#btn-m-indoor-fit") ||
      (typeof document !== "undefined" ? document.getElementById("btn-m-indoor-fit") : null);
    if (fitBtn) fitBtn.hidden = isIdentity;
  }

  _bindIndoorPanZoom(svgBox, svgEl) {
    const pointers = new Map();
    let lastDist = 0;
    let lastMid = null;
    let lastTapTs = 0;
    const getDist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    const getMid = (a, b) => ({ x: (a.x + b.x) * 0.5, y: (a.y + b.y) * 0.5 });

    svgBox.addEventListener("pointerdown", (ev) => {
      if (!this.isMobileActive() || svgEl.classList.contains("is-dragging-furn") || svgEl._mcCalDrag ||
          ev.target?.closest?.("[data-calibrate-room]")) return;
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
      if (!this.isMobileActive() || !pointers.has(ev.pointerId) || svgEl._mcCalDrag || svgEl.classList.contains("is-dragging-furn")) return;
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
    svgBox.addEventListener("lostpointercapture", clearPtr);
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
    sheet.setAttribute("aria-labelledby", "mc-m-bs-title");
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
    if (!this._activeSheetType) this._sheetFocus = document.activeElement;
    this._sheetTarget = sheetTarget(store.state);
    this._activeSheetType = type;
    this._lastSheetSig = "";
    const backdrop = document.getElementById("mc-mobile-sheet-backdrop");
    const sheet = document.getElementById("mc-mobile-bottom-sheet");
    if (!backdrop || !sheet) return;
    const body = sheet.querySelector("#mc-m-bs-body");
    body.replaceChildren();
    body.scrollTop = 0;
    sheet.querySelector("#mc-m-bs-title").textContent = "正在加载…";
    this.refreshSheet({ force: true });
    backdrop.hidden = false;
    sheet.hidden = false;
    this._syncBottomChromeVisibility();
    sheet.querySelector("#btn-m-bs-close")?.focus({ preventScroll: true });
  }

  closeSheet() {
    this._activeSheetType = null;
    this._lastSheetSig = "";
    const backdrop = document.getElementById("mc-mobile-sheet-backdrop");
    const sheet = document.getElementById("mc-mobile-bottom-sheet");
    if (backdrop) backdrop.hidden = true;
    if (sheet) sheet.hidden = true;
    this._syncBottomChromeVisibility();
    if (this._sheetFocus?.isConnected && !document.querySelector("dialog[open], .mc-modal-backdrop.is-open")) {
      this._sheetFocus.focus({ preventScroll: true });
    }
    this._sheetFocus = null;
  }

  _computeSheetSignature(type) {
    return sheetSignature(type, store.state, this.app?.mapEngine || {});
  }

  _hasSheetTarget() {
    if (this._sheetTarget === sheetTarget(store.state)) return true;
    this.closeSheet();
    this.app?.ui?.toast?.("当前页面、空间或权限已变，请重新打开菜单。", "warn");
    return false;
  }

  refreshSheet({ force = false } = {}) {
    const sheetType = this._activeSheetType;
    if (!sheetType || !this._hasSheetTarget()) return;
    const titleEl = document.getElementById("mc-m-bs-title");
    const bodyEl = document.getElementById("mc-m-bs-body");
    const nextSig = this._computeSheetSignature(sheetType);
    if (!force && this._lastSheetSig === nextSig && bodyEl && bodyEl.childElementCount > 0) {
      return;
    }
    const request = this._sheetRequest = {};
    const current = () => this._sheetRequest === request && this._activeSheetType === sheetType;
    loadMobileSheetsRenderer()
      .then((mod) => {
        if (!current() || !this._hasSheetTarget()) return;
        const restore = keepSheetPosition(bodyEl);
        const liveSig = this._computeSheetSignature(sheetType);
        if (!force && this._lastSheetSig === liveSig && bodyEl && bodyEl.childElementCount > 0) return;
        mod?.renderMobileBottomSheet?.(
          {
            app: this.app,
            bridge: this.bridge,
            closeSheet: () => this.closeSheet(),
            refreshSheet: () => this.refreshSheet({ force: true }),
            syncMeasureBar: () => this.syncMeasureBar(),
            openOfflineManager: () => this.openOfflineManager(),
          },
          sheetType,
          titleEl,
          bodyEl
        );
        this._lastSheetSig = liveSig;
        for (const el of bodyEl.querySelectorAll("button")) {
          el.addEventListener("click", event => {
            if (!current() || !el.isConnected || !this._hasSheetTarget()) {
              event.stopImmediatePropagation();
              return;
            }
            if (this._computeSheetSignature(sheetType) !== liveSig) {
              event.stopImmediatePropagation();
              this.refreshSheet({ force: true });
              this.app?.ui?.toast?.("选项已更新，请重新选择。", "warn");
            }
          }, { capture: true });
        }
        restore();
      })
      .catch(() => {
        if (!current()) return;
        titleEl.textContent = "暂时无法打开菜单";
        const retry = document.createElement("button");
        retry.className = "mc-btn";
        retry.textContent = "重试";
        retry.addEventListener("click", () => this.openSheet(sheetType));
        bodyEl.replaceChildren(retry);
      });
  }

  async openOfflineManager() {
    await this.app?.ui?.openModal?.("modal-settings");
    await this.app?.ensureOfflinePacksUi?.();
    const toggleBtn = document.getElementById("btn-toggle-offline-panel");
    if (toggleBtn && toggleBtn.getAttribute("aria-expanded") !== "true") toggleBtn.click();
    if (this._offlineScrollTimer) clearTimeout(this._offlineScrollTimer);
    this._offlineScrollTimer = setTimeout(() => {
      this._offlineScrollTimer = null;
      if (!document.getElementById("modal-settings")?.classList?.contains?.("is-open")) return;
      const reduced = Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
      document.getElementById("settings-offline-packs-section")?.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "start" });
    }, 140);
  }

  _bindMapEngineListeners() {
    const mlMap = this.app?.mapEngine?.mlMap;
    if (!mlMap || this._mapBound === mlMap) return;
    this._mapBound = mlMap;
    const scheduleSync = () => {
      if (!this.isMobileActive() || this._scaleRaf) return;
      this._scaleRaf = requestAnimationFrame(() => { this._scaleRaf = null; this._syncScaleAndCompass(); });
    };
    mlMap.on?.("move", scheduleSync);
    mlMap.on?.("zoom", scheduleSync);
    mlMap.on?.("rotate", scheduleSync);
    mlMap.on?.("pitch", scheduleSync);
    mlMap.on?.("load", scheduleSync);
    scheduleSync();
  }

  _syncScaleAndCompass() {
    if (!this.isMobileActive()) return;
    const engine = this.app?.mapEngine;
    const showWorld = store.state.mapSubView !== "custom" && !engine?._webglContextLost &&
      (engine?.activeTier !== "tier0_offline" || engine?._offlineGlobeActive);
    const mlMap = showWorld ? engine?.mlMap : null;
    const scale = document.getElementById("mc-mobile-scale-pill");
    const hasScale = typeof mlMap?.getZoom === "function" && Number.isFinite(mlMap.getZoom());
    if (scale && scale.hidden === hasScale) scale.hidden = !hasScale;
    const scaleLine = document.getElementById("mc-m-scale-line");
    const scaleLabel = document.getElementById("mc-m-scale-label");
    const compassBtn = document.getElementById("mc-mobile-compass");
    const needle = document.getElementById("mc-m-compass-needle");
    if (hasScale) {
      const spec = computeMobileScaleBar(mlMap.getZoom(), mlMap.getCenter?.()?.lat || 0, 74);
      const tf = spec?.widthPx ? `scaleX(${Math.max(0.32, Math.min(1.05, spec.widthPx / 74)).toFixed(4)})` : "";
      if (scaleLine && tf && tf !== this._lastMobileScaleTf) { this._lastMobileScaleTf = tf; scaleLine.style.transform = tf; }
      if (scaleLabel && spec?.label && spec.label !== this._lastMobileScaleText) { this._lastMobileScaleText = spec.label; scaleLabel.textContent = spec.label; }
      const bearing = Number(mlMap.getBearing?.() || 0);
      const hideCompass = Math.abs(bearing) <= 1.5;
      if (compassBtn && hideCompass !== this._lastMobileCompassHidden) { this._lastMobileCompassHidden = hideCompass; compassBtn.hidden = hideCompass; }
      const needleTf = `rotate(${(-bearing).toFixed(1)}deg)`;
      if (needle && !hideCompass && needleTf !== this._lastMobileNeedleTf) { this._lastMobileNeedleTf = needleTf; needle.style.transform = needleTf; }
      this.mapHud?.syncTiltButton?.(store.state);
    } else if (compassBtn && this._lastMobileCompassHidden !== true) {
      this._lastMobileCompassHidden = true; compassBtn.hidden = true;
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
    document.documentElement.classList.toggle("mc-map-tab-active", curView === "map");
    if (curView !== this._lastActiveView) {
      this._lastActiveView = curView;
      if (curView !== "map") {
        this.mapHud?.closeLayers?.();
        this.mapHud?.closeSearch?.({ restore: false });
        this.mapHud?.setHudHidden?.(false);
      }
      if (!this._suppressNextViewCallback) {
        this.bridge.notifyViewChanged(curView);
      }
    }

    if (this._embedThemeLocked && this.params.themeParam) {
      const target = resolveCanonicalTheme(this.params.themeParam, "dawn");
      if (document.documentElement.dataset.theme !== target) {
        document.documentElement.dataset.theme = target;
      }
    }

    this._bindMapEngineListeners();
    this.mapHud?.syncChrome?.(state);

    if (this.mapHud) this._setHudFallback(false);

    this._syncWebglNotice();
    this.syncMeasureBar();
    this._syncScaleAndCompass();
    this._syncBottomChromeVisibility();

    if (state.activeView === "indoor") this._decorateIndoorStage();
    if (this._activeSheetType) this.refreshSheet();
  }
}
