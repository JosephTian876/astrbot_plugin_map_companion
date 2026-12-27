/** 陪伴地图 · 生态三端导航与安全跨窗口通信辅助模块 */

import { getSafeStorageAdapter, registerSafeStorageAdapter } from "./theme-core.js";
import { resolvePluginViewBridge, readPluginViewContextQuery } from "./page-scope.js";
export { registerSafeStorageAdapter, resolvePluginViewBridge, readPluginViewContextQuery };

export const COTTAGE_PLUGIN_NAME = "astrbot_plugin_private_companion";
export const COTTAGE_PAGE_NAME = "陪伴小屋";
export const COTTAGE_PLUGIN_VIEW_HASH =
  "/#/plugin-view/astrbot_plugin_private_companion/%E9%99%AA%E4%BC%B4%E5%B0%8F%E5%B1%8B";

export const MEMORY_PLUGIN_NAME = "astrbot_plugin_memory_companion";
export const MEMORY_PAGE_NAME = "记忆面板";
export const MEMORY_PLUGIN_VIEW_HASH =
  "/#/plugin-view/astrbot_plugin_memory_companion/%E8%AE%B0%E5%BF%86%E9%9D%A2%E6%9D%BF";

const esc = (s) =>
  String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

function parseHttpUrl(raw) {
  const clean = String(raw || "").trim();
  if (!/^https?:\/\//i.test(clean)) return null;
  try {
    return new URL(clean);
  } catch (_) {
    return null;
  }
}

export function isLoopbackHostname(hostname) {
  const h = String(hostname || "").trim().toLowerCase();
  return h === "localhost" || h === "::1" || h === "[::1]" || h === "0.0.0.0" || /^127(?:\.\d{1,3}){3}$/.test(h);
}

function isMapProxyPath(pathname) {
  return /^\/map(?:\/|$)/i.test(String(pathname || "").trim());
}

export function isAndroidEmbedContext(
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null
) {
  if (win?.CompanionAndroidChannel || win?.CompanionAndroidBridge) return true;
  if (doc?.documentElement?.dataset?.embed === "android") return true;
  try {
    const sp = new URLSearchParams(String(win?.location?.search || ""));
    return String(sp.get("embed") || "").trim().toLowerCase() === "android";
  } catch (_) {
    return false;
  }
}

export function isMobileOrTouchContext(
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null
) {
  if (isAndroidEmbedContext(win, doc)) return true;
  if (doc?.documentElement?.classList?.contains?.("mc-mobile-ui")) return true;
  if (typeof win?.innerWidth === "number" && win.innerWidth > 0 && win.innerWidth <= 820) return true;
  try {
    if (win?.matchMedia?.("(pointer: coarse)")?.matches) return true;
  } catch (_) {}
  return false;
}

export function isAllowedMessageOrigin(
  origin,
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, source = null } = {}
) {
  const raw = String(origin ?? "").trim();
  if (!raw) return false;
  if (raw === "null") {
    return Boolean(win?.location?.origin === "null" && source && source === win?.parent);
  }
  const parsed = parseHttpUrl(raw);
  if (!parsed) return false;
  if (isLoopbackHostname(parsed.hostname)) return true;
  const winOrigin = parseHttpUrl(win?.location?.origin || "")?.origin || "";
  if (winOrigin && parsed.origin === winOrigin) return true;
  const configured = parseHttpUrl(
    state?.config?.companion_dashboard_url || state?.companion_dashboard_url || state?.config?.dashboard_origin || ""
  );
  if (configured && parsed.origin === configured.origin) return true;
  const ref = parseHttpUrl(win?.document?.referrer || doc?.referrer || "");
  if (ref && parsed.origin === ref.origin) return true;
  return false;
}

export function playThemeCrossfadeVeil(
  previousTheme,
  nextTheme,
  { doc = typeof document !== "undefined" ? document : null, win = typeof window !== "undefined" ? window : null } = {}
) {
  if (!doc?.body || !previousTheme || !nextTheme || previousTheme === nextTheme) return false;
  if (doc.documentElement?.dataset?.motion === "off") return false;
  try {
    if (win?.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return false;
  } catch (_) {}
  doc.querySelectorAll?.(".mc-theme-crossfade-veil")?.forEach?.((n) => n.remove?.());
  const veil = doc.createElement("div");
  veil.className = "mc-theme-crossfade-veil";
  veil.setAttribute("aria-hidden", "true");
  veil.dataset.theme = previousTheme;
  doc.body.appendChild(veil);
  void veil.offsetHeight;
  const startFade = () => {
    veil.classList.add("is-fading");
    veil.addEventListener?.("transitionend", () => veil.remove?.(), { once: true });
    const t = setTimeout(() => veil.remove?.(), 420);
    t?.unref?.();
  };
  if (typeof win?.requestAnimationFrame === "function") win.requestAnimationFrame(startFade);
  else startFade();
  return true;
}

export function resolveDashboardOrigin(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const configured = parseHttpUrl(
    state?.dashboard_origin ||
      state?.config?.dashboard_origin ||
      state?.config?.companion_dashboard_url ||
      state?.companion_dashboard_url ||
      ""
  );
  if (configured) return configured.origin;

  const ref = parseHttpUrl(win?.document?.referrer || doc?.referrer || "");
  const winOrigin = parseHttpUrl(win?.location?.origin || "")?.origin || "";
  if (ref && (!winOrigin || ref.origin !== winOrigin) && !isMapProxyPath(ref.pathname)) {
    return ref.origin;
  }

  const parsedWin = parseHttpUrl(win?.location?.origin || win?.location?.href || "");
  const proto = String(win?.location?.protocol || parsedWin?.protocol || "").trim().toLowerCase();
  const host = String(win?.location?.hostname || parsedWin?.hostname || "127.0.0.1").trim() || "127.0.0.1";
  if (proto === "https:" && !isLoopbackHostname(host)) return "";
  return `http://${host}:6185`;
}

export function resolveSafeParentOrigin(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const ref = parseHttpUrl(win?.document?.referrer || doc?.referrer || "");
  if (ref) return ref.origin;

  const configured = parseHttpUrl(
    state?.dashboard_origin ||
      state?.config?.dashboard_origin ||
      state?.config?.companion_dashboard_url ||
      state?.companion_dashboard_url ||
      ""
  );
  if (configured) return configured.origin;

  const winParsed = parseHttpUrl(win?.location?.origin || "");
  if (winParsed) {
    const cfgPort = String(state?.standalone_port ?? state?.config?.standalone_port ?? "").trim();
    const portNum = Number(winParsed.port || 0);
    const isStandalonePort =
      (cfgPort && winParsed.port === cfgPort) ||
      (Number.isFinite(portNum) && portNum >= 18760 && portNum <= 18799);
    if (isStandalonePort && isLoopbackHostname(winParsed.hostname)) {
      return `http://${winParsed.hostname}:6185`;
    }
    return winParsed.origin;
  }

  return "*";
}

function extractDashboardBasePath(urlObj) {
  if (!urlObj) return "";
  let p = String(urlObj.pathname || "").replace(/\/+$/, "");
  if (!p || p === "/" || isMapProxyPath(p)) return "";
  // 若配置的是完整插件页地址，剥离尾部插件/页面片段只保留控制台部署子目录
  p = p.replace(/\/(?:plugin-view|pages)(?:\/.*)?$/i, "");
  return p === "/" ? "" : p;
}

export function resolveDashboardBaseUrl(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const configured = parseHttpUrl(
    state?.dashboard_origin ||
      state?.config?.dashboard_origin ||
      state?.config?.companion_dashboard_url ||
      state?.companion_dashboard_url ||
      ""
  );
  if (configured) return `${configured.origin}${extractDashboardBasePath(configured)}`;

  const ref = parseHttpUrl(win?.document?.referrer || doc?.referrer || "");
  const winOrigin = parseHttpUrl(win?.location?.origin || "")?.origin || "";
  if (ref && (!winOrigin || ref.origin !== winOrigin) && !isMapProxyPath(ref.pathname)) {
    return `${ref.origin}${extractDashboardBasePath(ref)}`;
  }

  const origin = resolveDashboardOrigin(state, { win, doc });
  return origin || "";
}

export function buildCottageDeepLinkQuery({ section = "", focus = "", ext = "" } = {}) {
  const out = {};
  const sec = String(section || "").trim();
  const foc = String(focus || "").trim();
  const extId = String(ext || "").trim();
  if (sec) out.section = sec;
  if (foc) out.focus = foc;
  if (extId) out.ext = extId;
  return out;
}

export function appendQueryToHashUrl(url, queryObj = null) {
  const base = String(url || "").trim();
  if (!base || !queryObj || typeof queryObj !== "object") return base;
  const entries = Object.entries(queryObj).filter(([, v]) => String(v || "").trim());
  if (!entries.length) return base;
  const params = new URLSearchParams();
  for (const [k, v] of entries) params.set(k, String(v).trim());
  const qs = params.toString();
  if (!qs) return base;
  const hashIdx = base.indexOf("#");
  const targetPart = hashIdx >= 0 ? base.slice(hashIdx) : base;
  const sep = targetPart.includes("?") ? "&" : "?";
  return `${base}${sep}${qs}`;
}

export function buildCottageDashboardUrl(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, section = "", focus = "", ext = "" } = {}
) {
  const deepQuery = buildCottageDeepLinkQuery({ section, focus, ext });
  const rawCfg = String(state?.config?.companion_dashboard_url || state?.companion_dashboard_url || "").trim();
  const parsedCfg = parseHttpUrl(rawCfg);
  if (parsedCfg) {
    const hasPath = Boolean(parsedCfg.pathname && parsedCfg.pathname !== "/");
    const endsWithSlash = hasPath && parsedCfg.pathname.endsWith("/");
    const isExplicitPluginTarget =
      Boolean(parsedCfg.hash) ||
      Boolean(parsedCfg.search) ||
      /\/(?:plugin-view|pages)\//i.test(parsedCfg.pathname || "") ||
      (hasPath && !endsWithSlash);
    if (isExplicitPluginTarget) return appendQueryToHashUrl(rawCfg, deepQuery);
    const base = `${parsedCfg.origin}${extractDashboardBasePath(parsedCfg)}`;
    return appendQueryToHashUrl(`${base}${COTTAGE_PLUGIN_VIEW_HASH}`, deepQuery);
  }
  const base = resolveDashboardBaseUrl(state, { win, doc });
  return base ? appendQueryToHashUrl(`${base}${COTTAGE_PLUGIN_VIEW_HASH}`, deepQuery) : "";
}

export function buildMemoryGalaxyQueryObject({ geo_place_id = "", place_name = "", memory_id = "", world_id = "" } = {}) {
  const obj = { view: "atlas", tab: "vector", dim: "3d" };
  const pid = String(geo_place_id || "").trim();
  const pname = String(place_name || "").trim();
  const mid = String(memory_id || "").trim();
  const wid = String(world_id || "").trim();
  if (pid) obj.geo_place_id = pid;
  if (mid) obj.memory_id = mid;
  if (wid) obj.world_id = wid;
  if (pname) obj.place_name = pname;
  return obj;
}

export function buildMemoryGalaxyQuery(queryParams = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(buildMemoryGalaxyQueryObject(queryParams))) {
    if (v) params.set(k, v);
  }
  return `?${params.toString()}`;
}

export function buildMemoryDashboardUrl(
  queryParams = {},
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const base = resolveDashboardBaseUrl(state, { win, doc });
  const qs = buildMemoryGalaxyQuery(queryParams);
  return base ? `${base}${MEMORY_PLUGIN_VIEW_HASH}${qs}` : "";
}

export function openQuickJumpPopover(
  targetUrl,
  {
    id = "mc-cottage-jump-popover", title = "🏡 前往陪伴小屋", ariaLabel = "前往陪伴小屋快捷入口",
    inputLabel = "陪伴小屋地址", copiedToast = "已复制陪伴小屋直达地址", reason = "点击下方按钮或复制链接直达陪伴小屋主页：",
    badgeText = "", linkUrl = "", sandboxed = null, onToast = null, win = typeof window !== "undefined" ? window : null,
  } = {}
) {
  if (typeof document === "undefined" || !document.body) return null;
  document.getElementById(id)?.remove?.();
  const displayUrl = String(targetUrl || COTTAGE_PLUGIN_VIEW_HASH).trim();
  const hrefUrl = String(linkUrl || "").trim();
  const inPluginSandbox = sandboxed !== null ? Boolean(sandboxed) : Boolean(win?.AstrBotPluginView || win?.AstrBotPluginPage);
  const showExternalLink = !inPluginSandbox && /^https?:\/\//i.test(hrefUrl);
  const mobileTouch = isMobileOrTouchContext(win, document);
  const pop = document.createElement("div");
  pop.id = id;
  pop.className = "mc-cottage-jump-popover";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", ariaLabel);
  pop.innerHTML = `<div class="mc-cjp-head"><strong>${esc(title)}</strong><button type="button" class="mc-cjp-close" aria-label="关闭">✕</button></div>${badgeText ? `<span class="mc-cjp-badge">${esc(badgeText)}</span>` : ""}<p class="mc-cjp-desc">${esc(reason)}</p><div class="mc-cjp-row"><input type="text" class="mc-cjp-input" readonly value="${esc(displayUrl)}" aria-label="${esc(inputLabel)}" /><button type="button" class="mc-btn mc-btn-sm mc-cjp-copy">复制</button></div>${showExternalLink ? `<div class="mc-cjp-actions"><a class="mc-btn mc-btn-primary mc-btn-sm" href="${esc(hrefUrl)}" target="_blank" rel="noopener noreferrer">在新标签页打开 ↗</a></div>` : ""}`;
  const closePop = () => { document.removeEventListener?.("keydown", onKey); document.removeEventListener?.("pointerdown", onOutside, true); pop.remove(); };
  const onKey = (ev) => { if (ev?.key === "Escape") closePop(); };
  const onOutside = (ev) => { if (ev?.target && !pop.contains?.(ev.target)) closePop(); };
  pop.querySelector(".mc-cjp-close")?.addEventListener("click", closePop);
  pop.querySelector(".mc-cjp-copy")?.addEventListener("click", async () => {
    const inp = pop.querySelector(".mc-cjp-input");
    let copied = false;
    try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(displayUrl); copied = true; } } catch (_) {}
    if (!copied && inp) { try { inp.focus(); inp.select(); copied = Boolean(document.execCommand?.("copy")); } catch (_) {} }
    onToast?.(copied ? copiedToast : (mobileTouch ? "已选中地址，请长按复制" : "已选中地址，请按 Ctrl+C 复制"), copied ? "info" : "warn", 2600);
  });
  document.addEventListener?.("keydown", onKey);
  document.addEventListener?.("pointerdown", onOutside, true);
  document.body.appendChild(pop);
  return pop;
}

export function openCottageQuickJumpPopover(targetUrl, { onToast = null, reason = "", linkUrl = "" } = {}) {
  return openQuickJumpPopover(targetUrl, {
    id: "mc-cottage-jump-popover",
    title: "🏡 前往陪伴小屋",
    ariaLabel: "前往陪伴小屋快捷入口",
    inputLabel: "陪伴小屋地址",
    copiedToast: "已复制陪伴小屋直达地址",
    reason: reason || "点击下方按钮或复制链接直达陪伴小屋主页：",
    linkUrl,
    onToast,
  });
}

export function dispatchThreeContextNavigation({
  pluginName,
  pageName,
  hashUrl,
  fullUrl,
  queryParams = null,
  payload,
  ackTypes = [],
  state = {},
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null,
  onToast = null,
  ackTimeoutMs = 650,
  popoverMeta = {},
  sandboxFallbackReason = "",
  openedToast = "",
  blockedToast = "",
  fallbackToast = "",
} = {}) {
  const showFallback = (url, reason, extra = {}) =>
    openQuickJumpPopover(url, { ...popoverMeta, ...extra, onToast, reason, linkUrl: fullUrl, win });

  // Context 0: Android WebView 原生宿主直回陪伴小屋 / 关闭地图页（优先同源 CompanionAndroidChannel）
  if (isAndroidEmbedContext(win, doc) && pluginName === COTTAGE_PLUGIN_NAME) {
    const ch = win?.CompanionAndroidChannel || null;
    if (ch && typeof ch.postMessage === "function") {
      try {
        const androidMsg = {
          action: "navigate_to_cottage",
          type: "navigate_to_cottage",
          space_id: payload?.space_id || "",
          place_id: payload?.place_id || "",
        };
        if (payload?.section) androidMsg.section = payload.section;
        if (payload?.focus) androidMsg.focus = payload.focus;
        if (payload?.ext) androidMsg.ext = payload.ext;
        ch.postMessage(JSON.stringify(androidMsg));
        return { dispatched: true, navigated: true, standalone: false, context: "android_channel", url: hashUrl, payload };
      } catch (_) {}
    }
    const nb = win?.CompanionAndroidBridge || null;
    if (nb && typeof nb.navigateToCottage === "function") {
      try {
        nb.navigateToCottage();
        return { dispatched: true, navigated: true, standalone: false, context: "android_bridge", url: hashUrl, payload };
      } catch (_) {}
    }
    if (nb && typeof nb.closeMapView === "function") {
      try {
        nb.closeMapView();
        return { dispatched: true, navigated: true, standalone: false, context: "android_bridge", url: hashUrl, payload };
      } catch (_) {}
    }
    onToast?.("请点击顶部原生返回键回到陪伴空间主页。", "info", 3000);
    return { dispatched: false, navigated: false, standalone: false, context: "android_embed_hint", url: hashUrl, payload };
  }

  // Context 1: AstrBot Plugin-Page Host (`window.AstrBotPluginView || window.AstrBotPluginPage`)
  const pv = win?.AstrBotPluginView || win?.AstrBotPluginPage || null;
  if (pv) {
    const fallbackText =
      sandboxFallbackReason || `当前 AstrBot 宿主版本未启用跨插件直跳，请点击左侧栏「${pageName}」切换，或复制下方路径：`;
    if (typeof pv.navigatePluginView === "function") {
      try {
        const navCall = queryParams ? pv.navigatePluginView(pluginName, pageName, queryParams) : pv.navigatePluginView(pluginName, pageName);
        const pending = Promise.resolve(navCall).then(
          (r) => {
            if (r === false || r?.ok === false || r?.supported === false || r?.navigated === false || (r?.code && !r?.navigated)) {
              showFallback(hashUrl, fallbackText, { sandboxed: true });
              return { ok: false, fallback: true };
            }
            return { ok: true, fallback: false };
          },
          () => {
            showFallback(hashUrl, fallbackText, { sandboxed: true });
            return { ok: false, fallback: true };
          }
        );
        return { dispatched: true, standalone: false, context: "astrbot_plugin_view", url: hashUrl, payload, pending };
      } catch (_) {
        showFallback(hashUrl, fallbackText, { sandboxed: true });
        return { dispatched: false, standalone: false, context: "astrbot_plugin_view_fallback", url: hashUrl, payload };
      }
    }
    showFallback(hashUrl, fallbackText, { sandboxed: true });
    return { dispatched: false, standalone: false, context: "astrbot_plugin_view_fallback", url: hashUrl, payload };
  }

  // Context 2: Embedded inside parent iframe (e.g., Cottage iframe)
  if (win?.parent && win.parent !== win && typeof win.parent.postMessage === "function") {
    const targetOrigin = resolveSafeParentOrigin(state, { win, doc });
    const reqId = `mc_nav_${++_navReqSeq}_${Date.now()}`;
    const popId = String(popoverMeta?.id || pluginName || "nav");
    _latestNavReqByPopover.set(popId, reqId);
    const outPayload = payload && typeof payload === "object" ? { ...payload, request_id: reqId } : payload;
    let acked = false;
    if (typeof win.addEventListener === "function" && Number(ackTimeoutMs) > 0) {
      const onAck = (ev) => {
        if (ev?.source !== undefined && ev.source !== null && ev.source !== win.parent) return;
        if (typeof ev?.origin === "string" && ev.origin !== "" && !isAllowedMessageOrigin(ev.origin, state, { win, doc, source: ev.source })) {
          return;
        }
        const d = ev?.data;
        if (!d || typeof d !== "object") return;
        if (d.request_id && d.request_id !== reqId) return;
        if (ackTypes.includes(d.type) || (d.type === "companion:ack" && d.ack_for === payload?.type)) {
          acked = true;
          win.removeEventListener?.("message", onAck);
        }
      };
      win.addEventListener("message", onAck);
      const t = setTimeout(() => {
        win.removeEventListener?.("message", onAck);
        if (!acked && _latestNavReqByPopover.get(popId) === reqId) {
          showFallback(fullUrl, "未收到宿主页面响应，可点击下方链接或复制地址打开：");
        }
      }, Number(ackTimeoutMs));
      t?.unref?.();
    }
    try {
      win.parent.postMessage(outPayload, targetOrigin);
      return { dispatched: true, standalone: false, context: "cottage_iframe", url: fullUrl, targetOrigin, payload: outPayload, requestId: reqId };
    } catch (_) {}
  }

  // Context 3: Standalone browser tab (`window.parent === window`)
  if (!fullUrl) {
    const tunnelMsg = "当前通过公网 HTTPS 隧道访问，尚未配置 Dashboard 地址（companion_dashboard_url），请在设置中填写后一键直达。";
    showFallback(hashUrl, tunnelMsg);
    onToast?.(tunnelMsg, "warn", 4200);
    return { dispatched: false, navigated: false, standalone: true, context: "standalone_unconfigured_https", url: "", payload };
  }
  if (typeof win?.open === "function") {
    try {
      if (win.open(fullUrl, "_blank", "noopener,noreferrer")) {
        if (openedToast) onToast?.(openedToast, "info", 3200);
        return { dispatched: true, navigated: true, standalone: true, context: "standalone", url: fullUrl, payload };
      }
    } catch (_) {}
    showFallback(fullUrl, "浏览器拦截了新标签页弹窗，请点击下方链接或复制地址打开：");
    if (blockedToast) onToast?.(blockedToast, "info", 3800);
    return { dispatched: false, navigated: false, standalone: true, context: "standalone_popover", url: fullUrl, payload };
  }
  if (win?.location && typeof win.location.assign === "function") {
    try {
      win.location.assign(fullUrl);
      return { dispatched: true, navigated: true, standalone: true, context: "standalone", url: fullUrl, payload };
    } catch (_) {}
  }
  showFallback(fullUrl);
  if (fallbackToast) onToast?.(fallbackToast, "info", 3800);
  return { dispatched: false, standalone: true, context: "standalone", url: fullUrl, payload };
}

export function buildMemoryJumpFallbackCopy({ placeName = "", staged = null } = {}) {
  const label = String(placeName || "").trim() || "该地点";
  if (staged?.intent_staged) {
    const mc = staged.matched_count;
    if (typeof mc === "number" && Number.isFinite(mc) && mc > 0) {
      return { badgeText: `${mc} 条关联记忆已就绪`, reason: `「${label}」（${mc} 条记忆）已就绪，点击左侧栏「记忆面板」即可自动飞往 3D 星图。` };
    }
    const suffix = mc === 0 ? "（暂未匹配到关联记忆），点击左侧栏「记忆面板」即可查看。" : "，点击左侧栏「记忆面板」即可自动飞往。";
    return { badgeText: "3D 星图定位已就绪", reason: `「${label}」3D 星图定位已就绪${suffix}` };
  }
  return { badgeText: "", reason: `当前宿主未启用跨插件直跳，请点左侧栏「记忆面板」查看「${label}」，或复制路径：` };
}

export function dispatchMemoryGalaxyJump(
  clean,
  { state = {}, apiClient = null, win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null, onToast = null, ackTimeoutMs = 650 } = {}
) {
  const queryParams = buildMemoryGalaxyQueryObject(clean);
  const fallbackQuery = buildMemoryGalaxyQuery(clean);
  const hashUrl = `${MEMORY_PLUGIN_VIEW_HASH}${fallbackQuery}`;
  const fullUrl = buildMemoryDashboardUrl(clean, state, { win, doc });
  const payload = { type: "companion:navigate-memory", source: "map_companion", ...clean, ...queryParams, fallback_query: fallbackQuery };
  const runDispatch = (staged = null) => {
    if (staged?.installed === false) {
      openQuickJumpPopover(MEMORY_PLUGIN_NAME, {
        id: "mc-memory-jump-popover", title: "✦ 未安装记忆插件", ariaLabel: "未安装记忆插件提示",
        inputLabel: "记忆插件 ID", copiedToast: "已复制记忆插件 ID", badgeText: "选装联动", sandboxed: true, linkUrl: "", onToast, win,
        reason: `安装并启用「我会牢牢记住你」（${MEMORY_PLUGIN_NAME}）后，即可在 3D 星图查看「${clean.place_name || "该地点"}」记忆。`,
      });
      return { dispatched: false, navigated: false, installed: false, context: "memory_not_installed", url: hashUrl, payload, fallbackQuery, staged };
    }
    const copy = buildMemoryJumpFallbackCopy({ placeName: clean.place_name, staged });
    const res = dispatchThreeContextNavigation({
      pluginName: MEMORY_PLUGIN_NAME, pageName: MEMORY_PAGE_NAME, hashUrl, fullUrl, queryParams, payload,
      ackTypes: ["companion:navigate-memory-ack", "memory:navigate-ack"], state, win, doc, onToast, ackTimeoutMs,
      sandboxFallbackReason: copy.reason,
      popoverMeta: { id: "mc-memory-jump-popover", title: "✦ 在记忆星图中查看", ariaLabel: "前往记忆面板快捷入口", inputLabel: "记忆星图直达地址", copiedToast: "已复制记忆星图直达地址", badgeText: copy.badgeText },
      openedToast: "已为您在新标签页打开 3D 记忆星图。",
      blockedToast: "浏览器拦截了弹窗；已为您展示 3D 记忆星图直达卡片。",
      fallbackToast: `记忆星图定位已就绪（${clean.place_name || fallbackQuery}），请在记忆面板查看。`,
    });
    return { ...res, fallbackQuery, staged };
  };
  if (typeof apiClient?.stageMemoryAtlasJump !== "function") return runDispatch(null);
  const stagedP = Promise.resolve().then(() => apiClient.stageMemoryAtlasJump(queryParams)).catch(() => null);
  const timeoutP = new Promise((resolve) => { const t = setTimeout(() => resolve(null), 650); t?.unref?.(); });
  return Promise.race([stagedP, timeoutP]).then(runDispatch);
}

// ==================== 星图 #229 入站深链双模辅助（PluginView context.query + pending_map_intent 120s TTL） ====================

export const PENDING_MAP_INTENT_KEY = "pending_map_intent";
export const DEFAULT_PENDING_MAP_INTENT_TTL_MS = 120000;

let _navReqSeq = 0;
const _latestNavReqByPopover = new Map();

export function clearPendingMapIntent({ storage = null, expectedScope = "", expectedRoleId = "", onlyBeforeMs = null } = {}) {
  const stores = [];
  if (storage && typeof storage.getItem === "function") stores.push(storage);
  const adapter = getSafeStorageAdapter();
  if (adapter && !stores.includes(adapter)) stores.push(adapter);
  for (const st of stores) {
    try {
      const raw = st.getItem(PENDING_MAP_INTENT_KEY);
      if (!raw) continue;
      if (expectedScope || expectedRoleId || Number.isFinite(onlyBeforeMs)) {
        const parsed = JSON.parse(raw);
        if (expectedScope && parsed?.scope && parsed.scope !== expectedScope) continue;
        if (expectedRoleId && parsed?.role_id && parsed.role_id !== expectedRoleId) continue;
        if (Number.isFinite(onlyBeforeMs) && Number.isFinite(Number(parsed?.created_at)) && Number(parsed.created_at) > onlyBeforeMs) continue;
      }
      st.removeItem?.(PENDING_MAP_INTENT_KEY);
    } catch (_) {
      try { st.removeItem?.(PENDING_MAP_INTENT_KEY); } catch (_e) {}
    }
  }
}

export function readPendingMapIntent({
  storage = null,
  nowMs = Date.now(),
  ttlMs = DEFAULT_PENDING_MAP_INTENT_TTL_MS,
  consume = false,
  expectedScope = "",
  expectedRoleId = "",
} = {}) {
  const effNow = Number.isFinite(nowMs) ? Number(nowMs) : Date.now();
  const effTtl = Number.isFinite(Number(ttlMs)) ? Math.max(5000, Math.min(600000, Number(ttlMs))) : DEFAULT_PENDING_MAP_INTENT_TTL_MS;
  const stores = [];
  if (storage && typeof storage.getItem === "function") stores.push(storage);
  const adapter = getSafeStorageAdapter();
  if (adapter && !stores.includes(adapter)) stores.push(adapter);
  for (const st of stores) {
    let raw = null;
    try { raw = st.getItem(PENDING_MAP_INTENT_KEY); } catch (_) { continue; }
    if (!raw) continue;
    let parsed = null;
    try { parsed = JSON.parse(raw); } catch (_) {
      if (consume) { try { st.removeItem?.(PENDING_MAP_INTENT_KEY); } catch (_e) {} }
      continue;
    }
    if (!parsed || typeof parsed !== "object") continue;
    const exp = Number(parsed.expires_at);
    const createdAt = Number(parsed.created_at);
    const hasExp = Number.isFinite(exp) && exp > 0;
    const hasCreated = Number.isFinite(createdAt) && createdAt > 0;
    // 起止时间均缺失时无法确认有效期，拒绝自动跳转并清理
    const expired = (!hasExp && !hasCreated)
      || (hasExp && effNow > exp)
      || (!hasExp && hasCreated && (effNow - createdAt) > effTtl);
    if (expired) {
      try { st.removeItem?.(PENDING_MAP_INTENT_KEY); } catch (_e) {}
      continue;
    }
    if (expectedScope && parsed.scope && parsed.scope !== expectedScope) continue;
    if (expectedRoleId && parsed.role_id && parsed.role_id !== expectedRoleId) continue;
    if (consume) { try { st.removeItem?.(PENDING_MAP_INTENT_KEY); } catch (_e) {} }
    return parsed;
  }
  return null;
}

export function consumePendingMapIntent(options = {}) {
  return readPendingMapIntent({ ...options, consume: true });
}

function parseKvParams(raw) {
  let cleaned = String(raw || "").trim().replace(/^[#?]+/, "");
  const qIdx = cleaned.indexOf("?");
  if (qIdx >= 0) cleaned = cleaned.slice(qIdx + 1);
  return cleaned && cleaned.includes("=") ? new URLSearchParams(cleaned) : new URLSearchParams();
}

export function parseMapDeepLink({ hash = "", search = "", messageData = null, query = null, pendingIntent = null } = {}) {
  if (messageData && typeof messageData === "object") {
    if (String(messageData.kind || "").trim() === "context" && messageData.context?.query) {
      return parseDeepLinkObject(messageData.context.query);
    }
    if (String(messageData.type || "").trim() !== "companion:navigate-map") {
      return { worldId: "", placeId: "", roomId: "", memoryId: "", hasTarget: false };
    }
    return parseDeepLinkObject(messageData);
  }
  if (query && typeof query === "object") {
    const fromQuery = parseDeepLinkObject(query);
    if (fromQuery.hasTarget) return fromQuery;
  }
  if (pendingIntent && typeof pendingIntent === "object") {
    const fromPending = parseDeepLinkObject(pendingIntent);
    if (fromPending.hasTarget) return fromPending;
  }
  const sp = parseKvParams(search), hp = parseKvParams(hash);
  const pick = (...keys) => {
    for (const k of keys) { const v = String(hp.get(k) || "").trim(); if (v) return v; }
    for (const k of keys) { const v = String(sp.get(k) || "").trim(); if (v) return v; }
    return "";
  };
  const worldId = pick("world", "world_id");
  const placeId = pick("place", "place_id", "geo_place_id");
  const placeName = pick("place_name", "geo_place_name");
  const roomId = pick("room", "room_id");
  const memoryId = pick("memory", "memory_id");
  const configPath = pick("config_path", "configPath", "setting");
  const rawView = pick("view").toLowerCase();
  const view = rawView === "window" ? "scene" : (["map", "indoor", "scene"].includes(rawView) ? rawView : "");
  return {
    worldId,
    placeId,
    ...(placeName ? { placeName } : {}),
    roomId,
    memoryId,
    ...(configPath ? { configPath } : {}),
    ...(view ? { view } : {}),
    hasTarget: Boolean(worldId || placeId || placeName || roomId || memoryId || configPath || view),
  };
}

export function parseDeepLinkObject(obj) {
  if (!obj || typeof obj !== "object") {
    return { worldId: "", placeId: "", roomId: "", memoryId: "", hasTarget: false };
  }
  const worldId = String(obj.world_id || obj.worldId || obj.world || "").trim();
  const placeId = String(obj.place_id || obj.placeId || obj.geo_place_id || obj.geoPlaceId || obj.place || "").trim();
  const placeName = String(obj.place_name || obj.placeName || obj.geo_place_name || "").trim();
  const roomId = String(obj.room_id || obj.roomId || obj.room || "").trim();
  const memoryId = String(obj.memory_id || obj.memoryId || obj.memory || "").trim();
  const configPath = String(obj.config_path || obj.configPath || obj.setting || "").trim();
  const rawView = String(obj.view || "").trim().toLowerCase();
  const view = ["map", "indoor", "scene"].includes(rawView) ? rawView : "";
  return {
    worldId,
    placeId,
    ...(placeName ? { placeName } : {}),
    roomId,
    memoryId,
    ...(configPath ? { configPath } : {}),
    ...(view ? { view } : {}),
    hasTarget: Boolean(worldId || placeId || placeName || roomId || memoryId || configPath || view),
  };
}

export function computeDreamCardLayoutMetrics({
  stageRect,
  footerRect = null,
  svgBoxRect = null,
  fitBtnRect = null,
  isMobile = false,
  gapPx = 10,
} = {}) {
  if (!stageRect || !(stageRect.height > 0)) return null;
  const leftInset = isMobile ? 10 : 16;
  const hasFooter = Boolean(footerRect && footerRect.height > 0);
  const footerInset = hasFooter ? Math.max(0, stageRect.bottom - footerRect.top) : 0;
  let bottomOffset = hasFooter
    ? Math.ceil(footerInset) + gapPx
    : (isMobile ? 132 : 84);
  let maxWidth = Math.max(180, Math.floor((stageRect.width || 0) - leftInset * 2));
  if (isMobile && fitBtnRect && fitBtnRect.width > 0) {
    const besideFit = Math.floor(fitBtnRect.left - stageRect.left - leftInset - gapPx);
    if (besideFit >= 200) {
      maxWidth = Math.min(maxWidth, besideFit);
    } else if (fitBtnRect.height > 0) {
      const aboveFit = Math.ceil(Math.max(0, stageRect.bottom - fitBtnRect.top)) + gapPx;
      bottomOffset = Math.max(bottomOffset, aboveFit);
    }
  }
  const topBound = svgBoxRect && svgBoxRect.height > 0
    ? Math.max(stageRect.top, svgBoxRect.top) + gapPx
    : stageRect.top + gapPx;
  const availableH = Math.floor((stageRect.bottom - bottomOffset) - topBound);
  const maxHeight = Math.max(72, Math.min(availableH, isMobile ? 220 : 280));
  return { bottomOffset, maxHeight, maxWidth };
}

export function createDreamCardLayoutManager({ win = typeof window !== "undefined" ? window : null } = {}) {
  let resizeObs = null;
  let observedFooter = null;
  let observedSvgBox = null;
  let mutObs = null;
  let rafId = 0;
  let activeStage = null;

  const apply = (stageBody = activeStage) => {
    if (!stageBody || typeof document === "undefined") return;
    const card = stageBody.querySelector?.("#indoor-last-dream-card") || document.getElementById("indoor-last-dream-card");
    if (!card || card.hidden || typeof stageBody.getBoundingClientRect !== "function") return;
    const stageRect = stageBody.getBoundingClientRect();
    if (!stageRect || !(stageRect.height > 0)) return;
    const footerEl = stageBody.querySelector?.(".mc-indoor-footer") || null;
    const svgBoxEl = stageBody.querySelector?.(".mc-indoor-svg-box") || null;
    const fitBtnEl = stageBody.querySelector?.("#btn-m-indoor-fit") || null;
    const docEl = document.documentElement;
    const isMobile = Boolean(
      docEl?.classList?.contains?.("mc-mobile-ui") ||
      docEl?.dataset?.embed === "android" ||
      (win?.innerWidth && win.innerWidth <= 640)
    );
    const metrics = computeDreamCardLayoutMetrics({
      stageRect,
      footerRect: footerEl?.getBoundingClientRect?.() || null,
      svgBoxRect: svgBoxEl?.getBoundingClientRect?.() || null,
      fitBtnRect: fitBtnEl && !fitBtnEl.hidden ? (fitBtnEl.getBoundingClientRect?.() || null) : null,
      isMobile,
    });
    if (!metrics) return;
    card.style?.setProperty?.("--mc-dream-bottom-offset", `${metrics.bottomOffset}px`);
    card.style?.setProperty?.("--mc-dream-max-height", `${metrics.maxHeight}px`);
    if (isMobile) card.style?.setProperty?.("--mc-dream-max-width", `${metrics.maxWidth}px`);
    else card.style?.removeProperty?.("--mc-dream-max-width");
  };

  const schedule = (stageBody = activeStage) => {
    if (!stageBody || typeof stageBody.getBoundingClientRect !== "function") return;
    activeStage = stageBody;
    const run = () => { rafId = 0; apply(stageBody); };
    if (typeof win?.requestAnimationFrame === "function") {
      if (rafId) return;
      rafId = win.requestAnimationFrame(run);
    } else {
      run();
    }
  };

  const observe = (stageBody) => {
    if (!stageBody) return;
    activeStage = stageBody;
    if (typeof ResizeObserver !== "undefined") {
      if (!resizeObs) {
        resizeObs = new ResizeObserver(() => schedule(stageBody));
        try { resizeObs.observe(stageBody); } catch (_) {}
      }
      const footerEl = stageBody.querySelector?.(".mc-indoor-footer") || null;
      if (footerEl && footerEl !== observedFooter) {
        if (observedFooter) { try { resizeObs.unobserve(observedFooter); } catch (_) {} }
        try { resizeObs.observe(footerEl); } catch (_) {}
        observedFooter = footerEl;
      }
      const svgBoxEl = stageBody.querySelector?.(".mc-indoor-svg-box") || null;
      if (svgBoxEl && svgBoxEl !== observedSvgBox) {
        if (observedSvgBox) { try { resizeObs.unobserve(observedSvgBox); } catch (_) {} }
        try { resizeObs.observe(svgBoxEl); } catch (_) {}
        observedSvgBox = svgBoxEl;
      }
    }
    if (!mutObs && typeof MutationObserver !== "undefined") {
      const rootEl = stageBody.querySelector?.("#indoor-renderer-root") || stageBody;
      mutObs = new MutationObserver(() => { observe(stageBody); schedule(stageBody); });
      try { mutObs.observe(rootEl, { childList: true }); } catch (_) {}
    }
    schedule(stageBody);
  };

  const onResize = () => { if (activeStage) schedule(activeStage); };
  win?.addEventListener?.("resize", onResize);

  const destroy = () => {
    win?.removeEventListener?.("resize", onResize);
    if (rafId && typeof win?.cancelAnimationFrame === "function") {
      try { win.cancelAnimationFrame(rafId); } catch (_) {}
    }
    rafId = 0;
    if (resizeObs) { try { resizeObs.disconnect(); } catch (_) {} resizeObs = null; }
    observedFooter = null;
    observedSvgBox = null;
    if (mutObs) { try { mutObs.disconnect(); } catch (_) {} mutObs = null; }
    activeStage = null;
  };

  return { observe, schedule, destroy };
}
