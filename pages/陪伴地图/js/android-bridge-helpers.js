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
    else if (/\.[a-z0-9]{1,8}$/i.test(p)) dirPath = p.slice(0, p.lastIndexOf("/") + 1) || "/";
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

export function resolveAbsoluteImageUrl(rawUrl, win = typeof window !== "undefined" ? window : null) {
  const safeUrl = String(rawUrl || "").trim();
  if (!safeUrl) return "";
  if (/^(?:data:|blob:|https?:\/\/)/i.test(safeUrl)) return safeUrl;
  const baseHref = resolveAppBaseDirUrl(win?.location) || String(win?.location?.href || "").trim();
  if (/^https?:\/\//i.test(baseHref)) {
    try {
      return new URL(safeUrl, baseHref).href;
    } catch (_) {}
  }
  return safeUrl;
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
      if (app?.ecosystemBridge?.applySyncedTheme) {
        app.ecosystemBridge.applySyncedTheme(resolved, { persist: false, broadcast: false, crossfade: true });
      } else {
        root.dataset.theme = resolved;
        root.dataset.embedTheme = isDarkTheme(resolved) ? "dark" : "light";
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
  const bridge = window.CompanionAndroidBridge;
  if (!bridge) return false;
  try {
    if (typeof bridge.performHaptic === "function") {
      bridge.performHaptic(String(style || "tick"));
      return true;
    }
    if (typeof bridge.triggerHaptic === "function") {
      bridge.triggerHaptic(String(style || "tick"));
      return true;
    }
  } catch (_) {
    /* ignore non-Android or unsupported haptic */
  }
  return false;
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
      client._notifyAndroidSessionRefresh();
      return { ok: false, status: 401 };
    }
    return { ok: Boolean(resp && resp.ok), status: resp?.status || 0 };
  } catch (_) {
    return { ok: false, status: 0 };
  } finally {
    client._authProbeInFlight = false;
  }
}
