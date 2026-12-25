/** Independent view, scoped address copying, and tile prefetch helpers. */

import { describe, reviewDialog } from "./review-dialog.js";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export function isLoopbackHost(hostname) {
  const clean = String(hostname || "").trim().toLowerCase();
  if (!clean) return false;
  if (LOOPBACK_HOSTS.has(clean)) return true;
  if (/^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(clean)) return true;
  return false;
}

export function isMobileClient(navigatorLike = typeof navigator !== "undefined" ? navigator : null) {
  const ua = String(navigatorLike?.userAgent || "");
  return /Android|iPhone|iPad|iPod|Mobile|HarmonyOS|MicroMessenger/i.test(ua);
}

function groupScope(search) {
  return new URLSearchParams(search || "").getAll("scope").some(value => value.trim().toLowerCase() === "group");
}

// Build from an origin and a mount path. Never forward credentials, arbitrary
// query strings, embedded options, or a deep link to a different viewer.
function scopedAddress(value, scope, location) {
  try {
    const url = new URL(value);
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) return "";
    const group = scope === "group" || groupScope(location?.search) || groupScope(url.search);
    const path = url.pathname.replace(/\/index\.html$/i, "/");
    return url.origin + path + (group ? "?scope=group" : "");
  } catch {
    return "";
  }
}

export function computeReachableStandaloneUrl({
  location = globalThis.window?.location,
  tunnelUrl = "",
  standalonePublicUrl = "",
  standalonePort = 18768,
  standaloneEnabled = true,
  isDashboardHost = false,
  scope = "",
  referrer = globalThis.document?.referrer || "",
} = {}) {
  if (!standaloneEnabled) return "";
  const clean = value => scopedAddress(value, scope, location);
  const proto = String(location?.protocol || "").toLowerCase();
  const host = String(location?.hostname || "");
  const formatHost = name => name.includes(":") && !name.startsWith("[") ? "[" + name + "]" : name;
  if (!isDashboardHost && /^https?:$/.test(proto) && host) {
    const port = location.port ? ":" + location.port : "";
    return clean(proto + "//" + formatHost(host) + port + (location.pathname || "/"));
  }
  for (const address of [tunnelUrl, standalonePublicUrl]) {
    if (address && clean(address)) return clean(address);
  }
  if (!isDashboardHost) return "";
  let origin;
  try {
    origin = new URL(host && /^https?:$/.test(proto) ? proto + "//" + formatHost(host) : referrer);
  } catch {
    return "";
  }
  const port = Number(standalonePort);
  if (!/^https?:$/.test(origin.protocol) || !Number.isInteger(port) || port < 1 || port > 65535) return "";
  return clean("http://" + formatHost(origin.hostname) + ":" + port + "/");
}

/**
 * 依据标准 Fullscreen API 能力位 (`document.fullscreenEnabled`) 判断当前文档是否允许原生全屏，
 * 避免跨源 iframe 因 `!window.frameElement` 被误判而无故跳过 `requestFullscreen()`。
 */
export function canUseNativeFullscreen(doc = typeof document !== "undefined" ? document : null) {
  if (!doc || typeof doc !== "object") return false;
  const root = doc.documentElement;
  if (!root || typeof root.requestFullscreen !== "function") return false;
  if (typeof doc.fullscreenEnabled === "boolean") return doc.fullscreenEnabled;
  if (typeof doc.webkitFullscreenEnabled === "boolean") return doc.webkitFullscreenEnabled;
  return true;
}

export function detectSandboxedIframe(win = typeof window !== "undefined" ? window : null) {
  if (!win) return false;
  try {
    const inIframe = win.self !== win.top;
    if (!inIframe) return false;
    if (
      win.origin === "null" ||
      win.location?.protocol === "about:" ||
      win.location?.protocol === "srcdoc:"
    ) {
      return true;
    }
    try {
      if (!win.frameElement) return true;
      const sb = win.frameElement.getAttribute?.("sandbox");
      if (sb !== null && sb !== undefined && !String(sb).includes("allow-popups")) {
        return true;
      }
    } catch (_) {
      return true;
    }
    return false;
  } catch (_) {
    return true;
  }
}

export async function copyTextSafe(text, inputEl = null) {
  const clean = String(text || "").trim();
  if (!clean) return false;

  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(clean);
      return true;
    }
  } catch (_) {
    /* sandboxed iframe or insecure context — fallback to execCommand */
  }

  if (inputEl && typeof document !== "undefined") {
    try {
      inputEl.value = clean;
      inputEl.focus?.();
      inputEl.select?.();
      inputEl.setSelectionRange?.(0, clean.length);
      if (typeof document.execCommand === "function" && document.execCommand("copy")) {
        return true;
      }
    } catch (_) {
      /* fallback to temporary textarea */
    }
  }

  if (typeof document !== "undefined" && document.body) {
    try {
      const ta = document.createElement("textarea");
      ta.value = clean;
      ta.setAttribute("readonly", "");
      ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = typeof document.execCommand === "function" && document.execCommand("copy");
      ta.remove();
      return Boolean(ok);
    } catch (_) {
      return false;
    }
  }
  return false;
}

export function showStandaloneAddress(address, target) {
  const review = reviewDialog("独立地图地址", target);
  describe(review.fields, "未能直接打开新标签。可复制链接，或在浏览器中打开。");
  const input = document.createElement("textarea");
  input.rows = 2;
  input.className = "mc-input";
  input.readOnly = true;
  input.setAttribute("aria-label", "独立地图地址");
  input.value = address;
  const link = document.createElement("a");
  link.className = "mc-btn mc-btn-quiet";
  review.fields.classList.add("mc-address-fields");
  Object.assign(link, { href: address, target: "_blank", rel: "noopener noreferrer", textContent: "在新标签中打开" });
  review.fields.append(input, link);
  review.next("复制链接", async live => {
    const ok = await copyTextSafe(address, input);
    if (live()) review.status.textContent = ok ? "已复制地图链接。" : "请选中地址后手动复制。";
  }, "正在复制…");
}

/**
 * 执行 3 级独立全屏页打开策略。
 */
export async function openStandaloneFullscreen({
  url,
  location = typeof window !== "undefined" ? window.location : null,
  navigatorLike = typeof navigator !== "undefined" ? navigator : null,
  win = typeof window !== "undefined" ? window : null,
  apiClient = null,
  onTheaterFullscreen = () => {},
  onShowPopover = () => {},
  onToast = () => {},
} = {}) {
  const scope = apiClient?.scope || "";
  const targetUrl = url === undefined ? computeReachableStandaloneUrl({ location, scope }) : scopedAddress(url, scope, location);
  if (!targetUrl) {
    onTheaterFullscreen(true);
    onToast("暂时无法确认独立服务的地址，请在当前页面查看。", "warn");
    return { tier: 3, opened: false, url: "", reason: "unavailable" };
  }
  const target = new URL(targetUrl);
  const loopback = isLoopbackHost(location?.hostname) && isLoopbackHost(target.hostname);
  const mobile = isMobileClient(navigatorLike);
  // Opening an address with noopener can return null even on success. First
  // reserve a blank tab, sever its opener, then navigate with no referrer.
  let tab;
  try {
    tab = win?.open?.("about:blank", "_blank");
    if (tab && !tab.closed) {
      tab.opener = null;
      const link = tab.document.createElement("a");
      link.rel = "noreferrer noopener";
      link.referrerPolicy = "no-referrer";
      link.href = targetUrl;
      link.click();
      return { tier: 1, opened: true, url: targetUrl };
    }
  } catch {
    try { tab?.close?.(); } catch { /* The blocked tab may already be closed. */ }
  }
  if (loopback && !mobile && target.pathname === "/" && !target.search && apiClient?.openLocalBrowser) {
    try {
      const res = await apiClient.openLocalBrowser({ scope: "private" });
      if (scope !== (apiClient.scope || "")) return { tier: 3, opened: false, url: "", reason: "changed" };
      if (res?.ok === true && res.opened === true) {
        onToast("已请求本机浏览器打开地图。");
        return { tier: 2, opened: true, url: targetUrl, reason: "local_browser" };
      }
    } catch { /* Keep the original page available for copying the address. */ }
  }
  onTheaterFullscreen(true);
  const reason = mobile ? "mobile" : !loopback ? "remote" : detectSandboxedIframe(win) ? "sandbox" : "blocked";
  onShowPopover(targetUrl, { reason, loopback, mobile });
  return { tier: 3, opened: false, url: targetUrl, reason };
}

export async function openStandalonePageAction(app, store, apiClient, standalonePort = 18768) {
  const target = store.target;
  const url = computeReachableStandaloneUrl({
    scope: target.scope,
    standaloneEnabled: store.state.standalone_enabled !== false && (!apiClient.isDashboardHost || store.state.standalone_available === true),
    tunnelUrl: store.state.tunnel?.public_url || "",
    standalonePort,
    isDashboardHost: apiClient.isDashboardHost,
  });
  return openStandaloneFullscreen({
    url,
    apiClient,
    onTheaterFullscreen: () => {
      if (target !== store.target || document.fullscreenElement || !canUseNativeFullscreen()) return;
      document.documentElement.requestFullscreen().catch(() => {});
    },
    onShowPopover: (address) => {
      if (target !== store.target) return;
      showStandaloneAddress(address, target);
    },
    onToast: (message, type) => {
      if (target === store.target) app.ui.toast(message, type);
    },
  });
}

// ==================== 轻量化邻域瓦片预热提示 (POST /api/tiles/prefetch) ====================

export function computeTileCoordsFromLatLng(lat, lng, zoom) {
  const z = Math.max(1, Math.min(18, Math.round(Number(zoom) || 2)));
  const n = Math.pow(2, z);
  const clampedLat = Math.max(-85.0511, Math.min(85.0511, Number(lat) || 0));
  const rad = (clampedLat * Math.PI) / 180;
  const x = Math.floor((((Number(lng) || 0) + 180) / 360) * n) % n;
  const y = Math.floor(((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * n);
  return {
    z,
    x: (x + n) % n,
    y: Math.max(0, Math.min(n - 1, y)),
  };
}

export function mapLayerModeToPrefetchProvider(layerMode, zoom = null) {
  const m = String(layerMode || "").trim().toLowerCase();
  if (m === "satellite") return "esri_imagery";
  if (m === "night") {
    const z = Number(zoom);
    return Number.isFinite(z) && z >= 9 ? null : "nasa_black_marble";
  }
  if (m === "sentinel2") return "eox_sentinel2";
  return null;
}

// Only listed sources may receive extra neighbour requests. Classic tiles are viewport-only.
export const PREFETCH_PROVIDER_MAX_ZOOM = Object.freeze({
  nasa_black_marble: 8,
  eox_sentinel2: 14,
  esri_imagery: 16,
});

export function createTilePrefetcher({ apiClient, getProvider, isEnabled, debounceMs = 500 } = {}) {
  let timer = null;
  let lastSig = "";

  const cancel = () => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };
  const enabled = () => typeof isEnabled !== "function" || isEnabled();
  const providerAt = z => {
    const provider = typeof getProvider === "function" ? getProvider(z) : "esri_imagery";
    return String(provider || "").trim().toLowerCase();
  };

  const trigger = (lat, lng, zoom) => {
    // Even an ineligible viewport supersedes the last scheduled one.
    cancel();
    if (typeof apiClient?.prefetchTiles !== "function" || !enabled()) return;
    if (![lat, lng, zoom].every(value => value != null && Number.isFinite(Number(value)))) return;
    const coords = computeTileCoordsFromLatLng(lat, lng, zoom);
    const normProvider = providerAt(coords.z);
    const maxZ = PREFETCH_PROVIDER_MAX_ZOOM[normProvider];
    if (!Number.isFinite(maxZ) || coords.z < 3 || coords.z > maxZ) return;
    const sig = `${normProvider}|${coords.z}|${coords.x}|${coords.y}`;
    if (sig === lastSig) return;
    timer = setTimeout(() => {
      timer = null;
      if (!enabled() || normProvider !== providerAt(coords.z)) return;
      lastSig = sig;
      apiClient.prefetchTiles({ provider: normProvider, z: coords.z, x: coords.x, y: coords.y }).catch(() => {});
    }, debounceMs);
  };

  return { trigger, cancel };
}

// ==================== 海外底图流式加载与卡顿判定辅助（仅追踪底图源，忽略 GeoJSON/国内/离线） ====================

const OVERSEAS_BASEMAP_SOURCE_IDS = new Set(["companion-basemap", "openmaptiles"]);

export function isOverseasBasemapActive({ activeTier = "", offlineGlobeActive = false, resolvedStyleMode = "", engineTierConfig = "" } = {}) {
  return activeTier === "tier1_maplibre" && !offlineGlobeActive && resolvedStyleMode !== "offline" && engineTierConfig !== "tier2_china_direct";
}

export function isOverseasBasemapSourceEvent(ev, ctx = {}) {
  if (!isOverseasBasemapActive(ctx)) return false;
  const srcType = String(ev?.source?.type || "").toLowerCase();
  if (srcType === "geojson") return false;
  const sid = String(ev?.sourceId || "");
  if (!OVERSEAS_BASEMAP_SOURCE_IDS.has(sid)) return false;
  const tiles = Array.isArray(ev?.source?.tiles) ? ev.source.tiles.join(" ") : String(ev?.source?.url || "");
  return !/tianditu|amap|autonavi|offline/i.test(tiles);
}

export function isBasemapSourceLoaded(map) {
  if (!map?.isSourceLoaded) return false;
  for (const sid of OVERSEAS_BASEMAP_SOURCE_IDS) {
    try {
      if (map.getSource?.(sid) && map.isSourceLoaded(sid)) return true;
    } catch (_) {}
  }
  return false;
}
