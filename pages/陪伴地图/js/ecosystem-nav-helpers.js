/**
 * 陪伴地图 · 生态三端导航与安全跨窗口通信辅助模块
 * ----------------------------------------------------------------------------
 * - 统一 AstrBot Dashboard `/#/plugin-page/<plugin>/<page>` 标准路由（陪伴小屋 & 记忆面板）。
 * - 从 `companion_dashboard_url` / `document.referrer` / `:6185` 自动推导 Dashboard 基地址。
 * - `postMessage` 在可知来源时严格传递目标 origin，避免不必要通配符 `"*"`。
 * - 为「回到小屋」与「在记忆星图中查看」提供一致的 3-Context 回退策略。
 */

export const COTTAGE_PLUGIN_NAME = "astrbot_plugin_private_companion";
export const COTTAGE_PAGE_NAME = "陪伴小屋";
export const COTTAGE_PLUGIN_VIEW_HASH =
  "/#/plugin-page/astrbot_plugin_private_companion/%E9%99%AA%E4%BC%B4%E5%B0%8F%E5%B1%8B";

export const MEMORY_PLUGIN_NAME = "astrbot_plugin_memory_companion";
export const MEMORY_PAGE_NAME = "记忆面板";
export const MEMORY_PLUGIN_VIEW_HASH =
  "/#/plugin-page/astrbot_plugin_memory_companion/%E8%AE%B0%E5%BF%86%E9%9D%A2%E6%9D%BF";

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
  if (win?.CompanionAndroidBridge) return true;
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
    state?.config?.companion_dashboard_url || state?.companion_dashboard_url || state?.config?.dashboard_origin || ""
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
    state?.config?.companion_dashboard_url || state?.companion_dashboard_url || state?.config?.dashboard_origin || ""
  );
  if (configured) return configured.origin;

  const winParsed = parseHttpUrl(win?.location?.origin || "");
  if (winParsed) {
    if (winParsed.port === "18768" && isLoopbackHostname(winParsed.hostname)) {
      return `http://${winParsed.hostname}:6185`;
    }
    return winParsed.origin;
  }

  return "*";
}

export function buildCottageDashboardUrl(
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const rawCfg = String(state?.config?.companion_dashboard_url || state?.companion_dashboard_url || "").trim();
  const parsedCfg = parseHttpUrl(rawCfg);
  if (parsedCfg) {
    const hasSpecificTarget =
      (parsedCfg.pathname && parsedCfg.pathname !== "/") || Boolean(parsedCfg.hash) || Boolean(parsedCfg.search);
    return hasSpecificTarget ? rawCfg : `${parsedCfg.origin}${COTTAGE_PLUGIN_VIEW_HASH}`;
  }
  const origin = resolveDashboardOrigin(state, { win, doc });
  return origin ? `${origin}${COTTAGE_PLUGIN_VIEW_HASH}` : "";
}

export function buildMemoryGalaxyQuery({ geo_place_id = "", place_name = "", memory_id = "", world_id = "" } = {}) {
  const params = new URLSearchParams();
  params.set("view", "inspect");
  if (geo_place_id) params.set("geo_place_id", String(geo_place_id).trim());
  if (memory_id) params.set("memory_id", String(memory_id).trim());
  if (world_id) params.set("world_id", String(world_id).trim());
  if (place_name) params.set("place_name", String(place_name).trim());
  return `?${params.toString()}`;
}

export function buildMemoryDashboardUrl(
  queryParams = {},
  state = {},
  { win = typeof window !== "undefined" ? window : null, doc = typeof document !== "undefined" ? document : null } = {}
) {
  const origin = resolveDashboardOrigin(state, { win, doc });
  const qs = buildMemoryGalaxyQuery(queryParams);
  return origin ? `${origin}${MEMORY_PLUGIN_VIEW_HASH}${qs}` : "";
}

export function openQuickJumpPopover(
  targetUrl,
  {
    id = "mc-cottage-jump-popover",
    title = "🏡 前往陪伴小屋",
    ariaLabel = "前往陪伴小屋快捷入口",
    inputLabel = "陪伴小屋地址",
    copiedToast = "已复制陪伴小屋直达地址",
    reason = "点击下方按钮或复制链接直达陪伴小屋主页：",
    linkUrl = "",
    onToast = null,
    win = typeof window !== "undefined" ? window : null,
  } = {}
) {
  if (typeof document === "undefined" || !document.body) return null;
  document.getElementById(id)?.remove?.();
  const displayUrl = String(targetUrl || COTTAGE_PLUGIN_VIEW_HASH).trim();
  const hrefUrl = String(linkUrl || "").trim();
  const hasHttpHref = /^https?:\/\//i.test(hrefUrl);
  const mobileTouch = isMobileOrTouchContext(win, document);
  const pop = document.createElement("div");
  pop.id = id;
  pop.className = "mc-cottage-jump-popover";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", ariaLabel);
  pop.innerHTML = `<div class="mc-cjp-head"><strong>${esc(title)}</strong><button type="button" class="mc-cjp-close" aria-label="关闭">✕</button></div><p class="mc-cjp-desc">${esc(reason)}</p><div class="mc-cjp-row"><input type="text" class="mc-cjp-input" readonly value="${esc(displayUrl)}" aria-label="${esc(inputLabel)}" /><button type="button" class="mc-btn mc-btn-sm mc-cjp-copy">复制</button></div>${hasHttpHref ? `<div class="mc-cjp-actions"><a class="mc-btn mc-btn-primary mc-btn-sm" href="${esc(hrefUrl)}" target="_blank" rel="noopener noreferrer">在新标签页打开 ↗</a></div>` : ""}`;
  pop.querySelector(".mc-cjp-close")?.addEventListener("click", () => pop.remove());
  pop.querySelector(".mc-cjp-copy")?.addEventListener("click", async () => {
    const inp = pop.querySelector(".mc-cjp-input");
    let copied = false;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(displayUrl);
        copied = true;
      }
    } catch (_) {}
    if (!copied && inp) {
      try {
        inp.focus();
        inp.select();
        copied = Boolean(document.execCommand?.("copy"));
      } catch (_) {}
    }
    const manualHint = mobileTouch ? "已选中地址，请长按复制" : "已选中地址，请按 Ctrl+C 复制";
    onToast?.(copied ? copiedToast : manualHint, copied ? "info" : "warn", 2600);
  });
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
  payload,
  ackTypes = [],
  state = {},
  win = typeof window !== "undefined" ? window : null,
  doc = typeof document !== "undefined" ? document : null,
  onToast = null,
  ackTimeoutMs = 650,
  popoverMeta = {},
  openedToast = "",
  blockedToast = "",
  fallbackToast = "",
} = {}) {
  const showFallback = (url, reason) =>
    openQuickJumpPopover(url, { ...popoverMeta, onToast, reason, linkUrl: fullUrl, win });

  // Context 0: Android WebView 原生宿主直回陪伴小屋 / 关闭地图页
  if (isAndroidEmbedContext(win, doc) && pluginName === COTTAGE_PLUGIN_NAME) {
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

  // Context 1: AstrBot Plugin-Page Host (`window.AstrBotPluginView`)
  if (win?.AstrBotPluginView) {
    const pv = win.AstrBotPluginView;
    if (typeof pv.navigatePluginView === "function") {
      try {
        const pending = Promise.resolve(pv.navigatePluginView(pluginName, pageName)).then(
          (r) => {
            if (r === false || r?.ok === false || r?.supported === false || r?.navigated === false || (r?.code && !r?.navigated)) {
              showFallback(hashUrl, "当前宿主版本暂未启用标签页直跳，可点此或复制下方路径直达：");
              return { ok: false, fallback: true };
            }
            return { ok: true, fallback: false };
          },
          () => {
            showFallback(hashUrl, "宿主标签页跳转受限，请点击下方链接或复制路径打开：");
            return { ok: false, fallback: true };
          }
        );
        return { dispatched: true, standalone: false, context: "astrbot_plugin_view", url: hashUrl, payload, pending };
      } catch (_) {
        showFallback(hashUrl, "宿主标签页跳转受限，请点击下方链接或复制路径打开：");
        return { dispatched: false, standalone: false, context: "astrbot_plugin_view_fallback", url: hashUrl, payload };
      }
    }
    showFallback(hashUrl, "当前宿主桥接未暴露直跳接口，请点击下方链接或复制路径前往：");
    return { dispatched: false, standalone: false, context: "astrbot_plugin_view_fallback", url: hashUrl, payload };
  }

  // Context 2: Embedded inside parent iframe (e.g., Cottage iframe)
  if (win?.parent && win.parent !== win && typeof win.parent.postMessage === "function") {
    const targetOrigin = resolveSafeParentOrigin(state, { win, doc });
    let acked = false;
    if (typeof win.addEventListener === "function" && Number(ackTimeoutMs) > 0) {
      const onAck = (ev) => {
        if (typeof ev?.origin === "string" && ev.origin !== "" && !isAllowedMessageOrigin(ev.origin, state, { win, doc, source: ev.source })) {
          return;
        }
        const d = ev?.data;
        if (d && (ackTypes.includes(d.type) || (d.type === "companion:ack" && d.ack_for === payload?.type))) {
          acked = true;
          win.removeEventListener?.("message", onAck);
        }
      };
      win.addEventListener("message", onAck);
      const t = setTimeout(() => {
        win.removeEventListener?.("message", onAck);
        if (!acked) showFallback(fullUrl, "未收到宿主页面响应，可点击下方链接或复制地址打开：");
      }, Number(ackTimeoutMs));
      t?.unref?.();
    }
    try {
      win.parent.postMessage(payload, targetOrigin);
      return { dispatched: true, standalone: false, context: "cottage_iframe", url: fullUrl, targetOrigin, payload };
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
