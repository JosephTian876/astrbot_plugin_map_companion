/**
 * 陪伴地图 · Android 原生零重载桥接与返回栈辅助模块 (android-bridge-helpers.js)
 * ----------------------------------------------------------------------------
 * - URL 绝对化：将相对 `./api/scene/art/...` 解析为完整 `http(s)://.../map/api/scene/art/...`，
 *   根治 Android `CompanionAndroidBridge.downloadImage` 拒收相对路径 (S4 F-07)。
 * - 单 Toast 下载回执：`window.__MC_ON_DOWNLOAD_RESULT__` 接收原生落盘结果并精准提示。
 * - 无重载主题 + OKLCH 动态色板：`window.__MC_SET_THEME__(mode, palette?)`。
 * - 分层返回键消费：`window.__MC_HANDLE_BACK__()` 逐层关闭灯箱→明信片→弹窗/抽屉→搜索→底抽屉收回 peek。
 */

import { isDarkTheme, resolveCanonicalTheme } from "./ecosystem-bridge.js";
export { isDarkTheme, resolveCanonicalTheme };
import { store } from "./state-store.js";

const SAFE_CSS_COLOR_RE = /^(?:#[0-9a-fA-F]{3,8}|(?:oklch|oklab|rgb|rgba|hsl|hsla|lch|lab|color-mix)\([0-9a-zA-Z%,.\s/+-]{1,96}\))$/;
const SUPPORTED_NATIVE_EVENT_TYPES = new Set([
  "presence_update",
  "presence_updated",
  "presence_tick",
  "location_enriched",
  "room_cobuild_delta",
  "room_proposal_created",
  "room_proposal_decided",
  "indoor_layout_updated",
  "photo_pinned",
  "memory_added",
  "scene_update",
  "ui_prefs_updated",
  "sync_required",
]);

export function postAndroidChannelMessage(action, fields = {}, win = typeof window !== "undefined" ? window : null) {
  const ch = win?.CompanionAndroidChannel;
  if (!ch || typeof ch.postMessage !== "function") return false;
  const cleanAction = String(action || "").trim().toLowerCase();
  if (!cleanAction) return false;
  try {
    ch.postMessage(JSON.stringify({ action: cleanAction, type: cleanAction, ...(fields && typeof fields === "object" ? fields : {}) }));
    return true;
  } catch (_) {
    return false;
  }
}

export function sanitizeNativeCssColor(raw) {
  const clean = String(raw || "").trim();
  return SAFE_CSS_COLOR_RE.test(clean) ? clean : "";
}

export function resolveAppBaseDirUrl(locationObj = typeof window !== "undefined" ? window.location : null) {
  if (!locationObj) return "";
  const href = String(locationObj.href || "").trim();
  if (!href || /^(?:about:|blob:|data:|null$)/i.test(href)) return "";
  try {
    const parsed = new URL(href);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    const p = parsed.pathname || "/";
    let dirPath;
    if (p.endsWith("/")) dirPath = p;
    else if (/\.(?:html?|js|mjs|css|json|png|jpe?g|webp|svg|ico)$/i.test(p)) dirPath = p.slice(0, p.lastIndexOf("/") + 1) || "/";
    else dirPath = `${p}/`;
    return `${parsed.origin}${dirPath}`;
  } catch (_) {
    return "";
  }
}

export function resolveAppRelativeUrl(relPath, locationObj = typeof window !== "undefined" ? window.location : null) {
  const clean = String(relPath || "").replace(/^\.?\//, "");
  const base = resolveAppBaseDirUrl(locationObj);
  return base ? `${base}${clean}` : `./${clean}`;
}

export function resolvePluginAssetUrl(rawUrl, win = typeof window !== "undefined" ? window : null) {
  const safeUrl = String(rawUrl || "").trim();
  if (!safeUrl) return "";
  if (/^(?:data:|blob:|https?:\/\/)/i.test(safeUrl)) return safeUrl;
  const baseHref = resolveAppBaseDirUrl(win?.location) || String(win?.location?.href || "").trim();
  if (/^https?:\/\//i.test(baseHref)) {
    try {
      const baseParsed = new URL(baseHref);
      const basePrefix = baseParsed.pathname.replace(/\/+$/, "");
      // Preserve /map/ reverse-proxy mount prefix for leading /api/... or /assets/... paths
      if (basePrefix && /^\/(?:api|assets)\//i.test(safeUrl) && !safeUrl.startsWith(`${basePrefix}/`)) {
        return new URL(safeUrl.replace(/^\/+/, ""), baseHref).href;
      }
      return new URL(safeUrl, baseHref).href;
    } catch (_) {}
  }
  return safeUrl;
}

export function resolveAbsoluteImageUrl(rawUrl, win = typeof window !== "undefined" ? window : null) {
  return resolvePluginAssetUrl(rawUrl, win);
}

export function registerNativeDownloadResultHandler(app, win = typeof window !== "undefined" ? window : null) {
  if (!win) return null;
  const handler = (result, message = "") => {
    const ok =
      typeof result === "boolean"
        ? result
        : result && typeof result === "object"
          ? Boolean(result.ok ?? result.success ?? !result.error)
          : String(result || "").toLowerCase() === "ok" || Boolean(result);
    const customMsg =
      (typeof message === "string" && message.trim()) ||
      (result && typeof result === "object" && String(result.message || result.reason || "").trim()) ||
      "";
    const text = customMsg || (ok ? "已保存到系统相册" : "图片保存失败，请稍后重试");
    app?.ui?.toast?.(text, ok ? "info" : "risk", ok ? 2800 : 3800);
    if (ok) app?.mobileUx?.bridge?.triggerHaptic?.("medium");
    return ok;
  };
  win.__MC_ON_DOWNLOAD_RESULT__ = handler;
  return handler;
}

export function applyNativeThemeAndPalette(
  app,
  mobileUx,
  mode,
  palette = undefined,
  { doc = typeof document !== "undefined" ? document : null } = {}
) {
  if (!doc || !doc.documentElement) return null;
  const root = doc.documentElement;
  const clean = String(mode || "").trim().toLowerCase();
  let resolved = null;
  if (clean) {
    resolved = resolveCanonicalTheme(clean, "");
    if (resolved) {
      if (mobileUx) {
        mobileUx._embedThemeLocked = true;
        if (mobileUx.params) mobileUx.params.themeParam = resolved;
      }
      if (typeof window !== "undefined") window.__MC_ANDROID_LOCKED_THEME__ = resolved;
      root.dataset.embedTheme = isDarkTheme(resolved) ? "dark" : "light";
      if (app?.ecosystemBridge?.applySyncedTheme) {
        app.ecosystemBridge.applySyncedTheme(resolved, { persist: false, broadcast: false, crossfade: true });
      } else {
        root.dataset.theme = resolved;
        if (store?.state && store.state.config?.ui_theme !== resolved) {
          store.set({ config: { ...(store.state.config || {}), ui_theme: resolved } }, "ecosystem_theme");
        }
      }
    }
  }
  const style = root.style;
  if (style && typeof style.setProperty === "function") {
    if (palette === null || palette?.reset === true) {
      for (const k of ["--mc-accent", "--mc-accent-solid", "--mc-accent-soft", "--mc-accent-quiet", "--mc-surface"]) {
        style.removeProperty?.(k);
      }
    } else if (palette && typeof palette === "object") {
      const accent = sanitizeNativeCssColor(palette.accent || palette.accentHex || "");
      const accentSoft = sanitizeNativeCssColor(palette.accentSoft || palette.accent_soft || "");
      const surface = sanitizeNativeCssColor(palette.surface || palette.surfaceHex || "");
      if (accent) {
        style.setProperty("--mc-accent", accent);
        style.setProperty("--mc-accent-solid", accent);
      }
      if (accentSoft) {
        style.setProperty("--mc-accent-soft", accentSoft);
        style.setProperty("--mc-accent-quiet", accentSoft);
      }
      if (surface) style.setProperty("--mc-surface", surface);
    }
  }
  return resolved;
}

export function handleNativeBackStack(app, mobileUx, { doc = typeof document !== "undefined" ? document : null, win = typeof window !== "undefined" ? window : null } = {}) {
  if (!doc) return false;
  // 1. 全屏灯箱（场景原图灯箱 / 照片图钉灯箱）
  const sceneLb = doc.getElementById("scene-art-lightbox");
  if (sceneLb && (!sceneLb.hidden || sceneLb.classList?.contains?.("is-open"))) {
    if (typeof app?.sceneGallery?.closeFullscreenLightbox === "function") app.sceneGallery.closeFullscreenLightbox();
    else { sceneLb.classList?.remove?.("is-open"); sceneLb.hidden = true; }
    return true;
  }
  const photoLb = doc.getElementById("modal-photo-lightbox");
  if (photoLb && photoLb.classList?.contains?.("is-open")) {
    app?.ui?.closeModal?.("modal-photo-lightbox") ?? photoLb.classList.remove("is-open");
    return true;
  }
  // 2. #7 旅途纸感 3D 明信片弹窗
  const postcard = doc.getElementById("mc-journey-postcard-modal") || doc.getElementById("mc-journey-postcard-backdrop");
  if (postcard) {
    if (typeof win?.__MC_CLOSE_JOURNEY_POSTCARD__ === "function") win.__MC_CLOSE_JOURNEY_POSTCARD__();
    else postcard.querySelector?.("#btn-jp-close, .mc-jp-close-btn")?.click?.() ?? postcard.remove?.();
    return true;
  }
  // 3. 浮窗 / 抽屉 / 模态框（神态、全局搜索、自定义画作、照片墙、跳转卡、常规模态框、工坊、移动底表）
  const moodPop = doc.getElementById("mc-mood-popover");
  if (moodPop && !moodPop.hidden) {
    if (typeof app?.moodPopover?.close === "function") app.moodPopover.close();
    else moodPop.hidden = true;
    return true;
  }
  if (app?.globalSearch?.isOpen) { app.globalSearch.close(); return true; }
  if (app?.customSceneArt?.isOpen) { app.customSceneArt.close(); return true; }
  if (app?.photoWall?.isOpen) { app.photoWall.close(); return true; }
  for (const popId of ["mc-cottage-jump-popover", "mc-memory-jump-popover"]) {
    const p = doc.getElementById(popId);
    if (p) { p.remove?.(); return true; }
  }
  const openModals = [...(doc.querySelectorAll?.(".mc-modal-backdrop.is-open") || [])];
  if (openModals.length) {
    const top = openModals[openModals.length - 1];
    if (top.id && app?.ui?.closeModal) app.ui.closeModal(top.id);
    else top.classList?.remove?.("is-open");
    return true;
  }
  if (store?.state?.workshopOpen) {
    store.set({ workshopOpen: false }, "native_back");
    return true;
  }
  if (mobileUx?._activeSheetType) {
    mobileUx.closeSheet?.();
    return true;
  }
  const locPop = doc.getElementById("mc-mobile-locate-pop");
  if (locPop && !locPop.hidden) {
    mobileUx?._setLocatePopover?.(false);
    return true;
  }
  // 4. 移动端原地展开搜索栏 / 地图搜索下拉列表 / 沉浸观球唤醒
  if (mobileUx?.mapHud?.isSearchOpen) {
    mobileUx.mapHud.closeSearch();
    return true;
  }
  const geResults = doc.getElementById("ge-search-results") || doc.querySelector?.(".mc-ge-search-results");
  if (geResults && !geResults.hidden && geResults.children?.length > 0) {
    geResults.hidden = true;
    doc.getElementById("ge-search-input")?.blur?.();
    return true;
  }
  if (mobileUx?.mapHud?.isHudHidden) {
    mobileUx.mapHud.setHudHidden(false);
    return true;
  }
  // 5. 移动端底部主抽屉收回 peek
  const mainSheet = doc.getElementById("mobile-sheet");
  if (mainSheet && !mainSheet.hidden && !mainSheet.classList?.contains?.("is-hidden")) {
    const snap = String(mainSheet.dataset?.snap || "peek");
    if (snap !== "peek" || mainSheet.classList?.contains?.("is-expanded")) {
      if (typeof mobileUx?.collapseMainSheetToPeek === "function") mobileUx.collapseMainSheetToPeek();
      else {
        mainSheet.dataset.snap = "peek";
        mainSheet.classList?.remove?.("is-expanded");
        mainSheet.style && (mainSheet.style.height = "");
        mobileUx?._syncBottomChromeVisibility?.();
      }
      return true;
    }
  }
  return false;
}

export function performAndroidHapticFeedback(style = "tick") {
  if (typeof window === "undefined") return false;
  const cleanStyle = String(style || "tick");
  if (postAndroidChannelMessage("haptic", { style: cleanStyle }, window)) return true;
  const bridge = window.CompanionAndroidBridge;
  if (!bridge) return false;
  try {
    if (typeof bridge.performHaptic === "function") {
      bridge.performHaptic(cleanStyle);
      return true;
    }
    if (typeof bridge.triggerHaptic === "function") {
      bridge.triggerHaptic(cleanStyle);
      return true;
    }
  } catch (_) {
    /* ignore non-Android or unsupported haptic */
  }
  return false;
}

/**
 * 注册 Android WebView 原生反向推送的 4 个核心钩子：
 * 1. window.__MC_ON_NATIVE_EVENT__(type, payload) + mc:native-push CustomEvent（带同帧去重）
 * 2. window.__MC_SWITCH_RENDER_MODE__(mode)（支持室内 2d/3d/voxel 与地图档位 full/flat/text）
 * 3. window.__MC_ON_AUTH_REFRESH_FAILED__(reason)（熔断重试 + 诚实重认证提示）
 * 4. window.__MC_ON_ENDPOINT_ROAMED__(newBaseUrl, opts)（无缝切换网关基址并重建 WS/SSE）
 */
export function registerAndroidNativeHooks(
  app,
  mobileUx = null,
  {
    store: storeObj = store,
    apiClient = null,
    routeEvent = null,
    win = typeof window !== "undefined" ? window : null,
    doc = typeof document !== "undefined" ? document : null,
  } = {}
) {
  if (!win) return () => {};
  let lastEventSig = "";
  let lastEventAt = 0;

  const dispatchNativeEvent = (rawType, rawPayload = {}) => {
    const cleanType = String(rawType || "").trim().toLowerCase();
    if (!cleanType) return false;
    const payload =
      typeof rawPayload === "string"
        ? (() => { try { return JSON.parse(rawPayload); } catch (_) { return {}; } })()
        : rawPayload && typeof rawPayload === "object"
        ? rawPayload
        : {};
    const nowTs = Date.now();
    let sig = cleanType;
    try { sig = `${cleanType}|${JSON.stringify(payload).slice(0, 240)}`; } catch (_) {}
    if (sig === lastEventSig && nowTs - lastEventAt < 80) return false;
    lastEventSig = sig;
    lastEventAt = nowTs;

    if (typeof routeEvent === "function" && SUPPORTED_NATIVE_EVENT_TYPES.has(cleanType)) {
      routeEvent(app, storeObj, { type: cleanType, data: payload });
      return true;
    }
    if (typeof routeEvent === "function") {
      routeEvent(app, storeObj, { type: cleanType, data: payload });
      return true;
    }
    if (storeObj && typeof storeObj.applyLivePatch === "function") {
      storeObj.applyLivePatch(payload, cleanType);
      return true;
    }
    return false;
  };

  const switchRenderMode = (rawMode) => {
    const clean = String(rawMode || "").trim().toLowerCase();
    if (["full", "flat", "text"].includes(clean)) {
      if (typeof app?.switchRenderTier === "function") {
        void app.switchRenderTier(clean, { persistLocal: false });
      } else {
        storeObj?.set?.({ renderTier: clean, requestedRenderTier: clean }, "native_render_mode");
      }
      return { ok: true, target: "tier", mode: clean };
    }
    if (["2d", "3d", "voxel"].includes(clean)) {
      if (doc?.documentElement) doc.documentElement.dataset.indoorRenderMode = clean;
      storeObj?.set?.({ indoorRenderMode: clean }, "native_render_mode");
      if (typeof app?.indoorStudio?.setRenderMode === "function") {
        app.indoorStudio.setRenderMode(clean);
      } else if (typeof app?.indoorRenderer?.setRenderMode === "function") {
        app.indoorRenderer.setRenderMode(clean);
      } else {
        doc?.querySelector?.(`[data-render-mode="${clean}"]`)?.click?.();
      }
      return { ok: true, target: "indoor", mode: clean };
    }
    return { ok: false, target: "unknown", mode: clean };
  };

  const onAuthRefreshFailed = (reason = "") => {
    const cleanReason = String(reason || "").trim();
    apiClient?.tripStandaloneAuthCircuit?.(cleanReason || "refresh_failed", { forceTrip: true, doc });
    apiClient?.disconnectWs?.();
    app?.sseClient?.disconnect?.();
    app?.ui?.toast?.(
      cleanReason ? `登录凭证刷新失败（${cleanReason}），请重新登录后重试` : "登录凭证刷新失败，请返回重进地图或重新登录",
      "warn",
      5000
    );
    return { ok: true, circuitOpen: true, reason: cleanReason };
  };

  const onEndpointRoamed = (newBaseUrl = "", opts = {}) => {
    const raw = String(newBaseUrl || "").trim().replace(/\/+$/, "");
    if (!/^https?:\/\/[^/\s]+/i.test(raw)) return { ok: false, baseUrl: "" };
    let resolvedBase = raw;
    try {
      const parsedNew = new URL(raw);
      const curPath = String(win.location?.pathname || "");
      const hasMapPrefix = /^\/map(?:\/|$)/i.test(curPath);
      const newHasMapPrefix = /^\/map(?:\/|$)/i.test(parsedNew.pathname || "");
      if (hasMapPrefix && !newHasMapPrefix && opts?.preservePath !== true && (!parsedNew.pathname || parsedNew.pathname === "/")) {
        resolvedBase = `${parsedNew.origin}/map`;
      }
    } catch (_) {}
    apiClient?.setCustomBaseUrl?.(resolvedBase);
    apiClient?.resetAuthCircuit?.();
    if (!apiClient?.isDashboardHost) {
      apiClient?.disconnectWs?.();
      apiClient?.connectWs?.();
      app?.sseClient?.reconnectNow?.();
    }
    if (opts?.skipRefresh !== true) {
      void app?.refreshState?.({ silent: true });
    }
    mobileUx?.syncMapChrome?.();
    return { ok: true, baseUrl: resolvedBase };
  };

  win.__MC_ON_NATIVE_EVENT__ = dispatchNativeEvent;
  win.__MC_SWITCH_RENDER_MODE__ = switchRenderMode;
  win.__MC_ON_AUTH_REFRESH_FAILED__ = onAuthRefreshFailed;
  win.__MC_ON_ENDPOINT_ROAMED__ = onEndpointRoamed;

  const onNativePushEv = (ev) => {
    const detail = ev?.detail;
    if (detail && detail.type) dispatchNativeEvent(detail.type, detail.data ?? detail.payload ?? {});
  };
  const onAuthFailedEv = (ev) => { onAuthRefreshFailed(ev?.detail?.reason || ""); };
  const onRoamedEv = (ev) => {
    const u = ev?.detail?.baseUrl || ev?.detail?.url || "";
    if (u) onEndpointRoamed(u, ev?.detail || {});
  };

  if (typeof win.addEventListener === "function") {
    win.addEventListener("mc:native-push", onNativePushEv);
    win.addEventListener("companion:auth-refresh-failed", onAuthFailedEv);
    win.addEventListener("companion:endpoint-roamed", onRoamedEv);
  }

  return () => {
    if (typeof win.removeEventListener === "function") {
      win.removeEventListener("mc:native-push", onNativePushEv);
      win.removeEventListener("companion:auth-refresh-failed", onAuthFailedEv);
      win.removeEventListener("companion:endpoint-roamed", onRoamedEv);
    }
  };
}

export function createAndroidBridge(app, win = typeof window !== "undefined" ? window : null) {
  const nativeBridge = () => (win && win.CompanionAndroidBridge) || null;
  const savePostcardImpl = (dataUrl, filename = "companion-postcard.png") => {
    try {
      const nb = nativeBridge();
      const safeUrl = String(dataUrl || "");
      const safeName = String(filename || "companion-postcard.png");
      if (safeUrl && postAndroidChannelMessage("save_or_share_postcard", { dataUrl: safeUrl, title: safeName, filename: safeName }, win)) {
        return true;
      }
      if (nb && typeof nb.saveOrSharePostcard === "function") { nb.saveOrSharePostcard(safeUrl, safeName); return true; }
      if (nb && typeof nb.savePostcardPng === "function") { nb.savePostcardPng(safeUrl, safeName); return true; }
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
    get isEmbedded() { return Boolean(win && document?.documentElement?.dataset?.embed === "android"); },
    get hasNativeDownloadImage() {
      const nb = nativeBridge();
      return Boolean(
        win?.CompanionAndroidChannel?.postMessage ||
          (nb && (typeof nb.downloadImage === "function" || typeof nb.saveOrSharePostcard === "function"))
      );
    },
    triggerHaptic(style = "light") {
      try {
        const cleanStyle = String(style || "light");
        if (postAndroidChannelMessage("haptic", { style: cleanStyle }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.triggerHaptic === "function") { nb.triggerHaptic(cleanStyle); return true; }
        if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
          navigator.vibrate(style === "heavy" ? 22 : style === "medium" ? 14 : 8);
          return true;
        }
      } catch (_) {}
      return false;
    },
    savePostcardPng(dataUrl, filename = "companion-postcard.png") { return savePostcardImpl(dataUrl, filename); },
    saveOrSharePostcard(dataUrl, filename = "companion-postcard.png") { return savePostcardImpl(dataUrl, filename); },
    downloadImage(urlOrDataUrl, filename = "scene_art.png") {
      const safeUrl = resolveAbsoluteImageUrl(urlOrDataUrl, win);
      const safeName = String(filename || "scene_art.png").replace(/[\\/:*?"<>|]+/g, "_") || "scene_art.png";
      if (!safeUrl) return false;
      try {
        if (postAndroidChannelMessage("download_image", { url: safeUrl, filename: safeName }, win)) return true;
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
        if (postAndroidChannelMessage("open_sub_view", { target: clean }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.openNativeSubView === "function") { nb.openNativeSubView(clean); return true; }
        if (clean === "privacy" && nb && typeof nb.openNativePrivacy === "function") { nb.openNativePrivacy(); return true; }
        if (clean === "radar" && nb && typeof nb.openNativeRadar === "function") { nb.openNativeRadar(); return true; }
      } catch (_) {}
      if (clean === "privacy") app?.ui?.openModal?.("modal-settings");
      else if (clean === "radar") app?.locateUser?.();
      return false;
    },
    openNativePrivacy() {
      try {
        if (postAndroidChannelMessage("open_sub_view", { target: "privacy" }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.openNativePrivacy === "function") { nb.openNativePrivacy(); return true; }
        if (nb && typeof nb.openNativeSubView === "function") { nb.openNativeSubView("privacy"); return true; }
      } catch (_) {}
      app?.ui?.openModal?.("modal-settings");
      return false;
    },
    openNativeRadar() {
      try {
        if (postAndroidChannelMessage("open_sub_view", { target: "radar" }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.openNativeRadar === "function") { nb.openNativeRadar(); return true; }
        if (nb && typeof nb.openNativeSubView === "function") { nb.openNativeSubView("radar"); return true; }
      } catch (_) {}
      app?.locateUser?.();
      return false;
    },
    notifyViewChanged(view = "map") {
      const clean = String(view || "map").trim().toLowerCase();
      try {
        if (postAndroidChannelMessage("view_changed", { view: clean }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.onViewChanged === "function") { nb.onViewChanged(clean); return true; }
      } catch (_) {}
      return false;
    },
    openQuickChat(context = {}) {
      const raw = context && typeof context === "object" ? context : {};
      const payload = { ...raw, kind: raw.kind || raw.surface || "landmark" };
      try {
        if (postAndroidChannelMessage("open_quick_chat", { context: payload }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.openQuickChat === "function") { nb.openQuickChat(JSON.stringify(payload)); return true; }
      } catch (_) {}
      return false;
    },
    openExternalNavigation({ lat, lng, name = "", label = "" } = {}) {
      const nLat = Number(lat);
      const nLng = Number(lng);
      const title = String(label || name || "").trim();
      if (!Number.isFinite(nLat) || !Number.isFinite(nLng)) return false;
      try {
        if (postAndroidChannelMessage("open_external_navigation", { lat: nLat, lng: nLng, name: title, label: title }, win)) return true;
        const nb = nativeBridge();
        if (nb && typeof nb.openExternalNavigation === "function") { nb.openExternalNavigation(nLat, nLng, title); return true; }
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
    navigateToCottage(detail = {}) {
      if (postAndroidChannelMessage("navigate_to_cottage", detail, win)) return true;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.navigateToCottage === "function") { nb.navigateToCottage(); return true; }
      } catch (_) {}
      return false;
    },
    closeMapView() {
      if (postAndroidChannelMessage("close_map_view", {}, win)) return true;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.closeMapView === "function") { nb.closeMapView(); return true; }
      } catch (_) {}
      return false;
    },
    requestSessionRefresh(reason = "js_request_session_refresh") {
      if (postAndroidChannelMessage("auth_expired", { reason }, win)) return true;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.requestSessionRefresh === "function") { nb.requestSessionRefresh(); return true; }
      } catch (_) {}
      return false;
    },
    notifyReady(detail = {}) {
      if (!win) return;
      win.__MC_READY__ = true;
      try { win.dispatchEvent(new CustomEvent("mc:ready", { detail })); } catch (_) {}
      if (postAndroidChannelMessage("map_ready", { ready: true, ...detail }, win)) return;
      try {
        const nb = nativeBridge();
        if (nb && typeof nb.onMapReady === "function") {
          const payload = JSON.stringify({ ready: true, ...detail });
          try { nb.onMapReady(payload); } catch (_) { nb.onMapReady(); }
        }
      } catch (_) {}
    },
  };
}

export async function probeStandaloneAuthPing(client) {
  if (!client || client.isDashboardHost || client._authProbeInFlight) return { ok: true, status: 200 };
  if (typeof fetch !== "function") return { ok: true, status: 200 };
  if (typeof navigator !== "undefined" && navigator.onLine === false) return { ok: true, status: 0 };
  client._authProbeInFlight = true;
  try {
    const url = client._httpUrl("auth/ping", { scope: client._scope });
    const resp = await client._fetchWithTimeout(
      url,
      { method: "GET", credentials: "include", cache: "no-store" },
      5000,
      "auth/ping"
    );
    if (resp && resp.status === 401) {
      if (typeof client._handleAuth401 === "function") client._handleAuth401("auth_ping");
      else client._notifyAndroidSessionRefresh();
      return { ok: false, status: 401 };
    }
    return { ok: Boolean(resp && resp.ok), status: resp?.status || 0 };
  } catch (_) {
    return { ok: false, status: 0 };
  } finally {
    client._authProbeInFlight = false;
  }
}
