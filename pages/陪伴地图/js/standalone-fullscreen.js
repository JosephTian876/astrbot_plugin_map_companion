/**
 * 陪伴地图 v2.4 · 跨端 / 远程移动端 WebUI「独立全屏页」3 级智能升级 + 瓦片邻域预热
 * ----------------------------------------------------------------------------
 * 1. Tier 1：依据真实 `window.location` 推导可达地址（局域网 / Tailscale / 反向代理域名 / `/map/`
 *    子路径绝不硬编码 `127.0.0.1`），尝试 `window.open(url, '_blank', 'noopener,noreferrer')`。
 * 2. Tier 2：若弹窗被拦截且 `window.location.hostname` 严格为本机回环（`127.0.0.1`/`localhost`/`::1`），
 *    调用后端安全回环接口 `POST /api/ui/open-browser` 在本机默认浏览器直达独立页。
 * 3. Tier 3：若处于远程手机 / 局域网 / 无头服务器或仍被拦截，立即切入页内影院满屏，
 *    并弹出触控友好的真实远程地址浮层 + 一键复制（含沙盒 iframe `execCommand` 兜底）。
 */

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

/**
 * 推导对当前访客（本机 / 局域网 / Tailscale / HTTPS 域名 / `/map/` 子路径）真实可达的独立全屏页 URL。
 * 绝不在非本机访问时硬编码 `127.0.0.1`。
 */
export function computeReachableStandaloneUrl({
  location = typeof window !== "undefined" ? window.location : null,
  tunnelUrl = "",
  standalonePublicUrl = "",
  standalonePort = 18768,
  isDashboardHost = false,
  referrer = typeof document !== "undefined" ? document.referrer : "",
} = {}) {
  const cleanTunnel = String(tunnelUrl || "").trim();
  if (cleanTunnel && /^https?:\/\//i.test(cleanTunnel)) {
    return cleanTunnel;
  }
  const cleanPublic = String(standalonePublicUrl || "").trim();
  if (cleanPublic && /^https?:\/\//i.test(cleanPublic)) {
    return cleanPublic;
  }

  const port = Number(standalonePort) || 18768;
  const proto = String(location?.protocol || "").toLowerCase();
  const host = String(location?.hostname || "").trim();
  const curPort = String(location?.port || "").trim();
  const pathname = String(location?.pathname || "/");
  const isHttp = proto === "http:" || proto === "https:";
  const hasRealHost = Boolean(host && host !== "null" && host !== "about");

  // 场景 A：已在独立 Web 服务或反向代理路径（如 https://my.ts.net/map/ 或 http://192.168.1.9:18768/）
  if (!isDashboardHost && isHttp && hasRealHost) {
    const cleanPath = pathname.endsWith("/index.html")
      ? pathname.slice(0, -10)
      : pathname || "/";
    const portSuffix = curPort ? `:${curPort}` : "";
    const formattedHost = host.includes(":") && !host.startsWith("[") ? `[${host}]` : host;
    return `${proto}//${formattedHost}${portSuffix}${cleanPath.startsWith("/") ? cleanPath : `/${cleanPath}`}`;
  }

  // 场景 B：嵌入在 AstrBot Dashboard iframe 内（可能为 about:srcdoc，优先解析真实 hostname 或 referrer）
  let effectiveHost = hasRealHost ? host : "";
  if (!effectiveHost && referrer) {
    try {
      const refUrl = new URL(referrer);
      if (refUrl.protocol === "http:" || refUrl.protocol === "https:") {
        effectiveHost = refUrl.hostname;
      }
    } catch (_) {
      /* ignore malformed referrer */
    }
  }

  if (effectiveHost) {
    const formattedHost =
      effectiveHost.includes(":") && !effectiveHost.startsWith("[")
        ? `[${effectiveHost}]`
        : effectiveHost;
    // 独立 aiohttp 服务原生为明文 HTTP（无自签 TLS）；当 Dashboard 经 HTTPS 反向代理访问且未配置 tunnelUrl 时，
    // 绝不拼接必然触发 TLS 握手中止的 https://host:18768/，统一生成可达的 http://host:port/。
    return `http://${formattedHost}:${port}/`;
  }

  return `http://127.0.0.1:${port}/`;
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
  const targetUrl = String(url || "").trim() || computeReachableStandaloneUrl({ location });
  const sandboxed = detectSandboxedIframe(win);

  // 解析判断是否为严格本机回环（兼容 about:srcdoc 沙盒内通过 targetUrl 判定）
  let effectiveHostname = String(location?.hostname || "").trim();
  if (!effectiveHostname || effectiveHostname === "null" || effectiveHostname === "about") {
    try {
      effectiveHostname = new URL(targetUrl).hostname;
    } catch (_) {
      effectiveHostname = "";
    }
  }
  const loopback = isLoopbackHost(effectiveHostname);
  const mobile = isMobileClient(navigatorLike);

  // Tier 1: 直接 window.open（允许弹窗的正常桌面/移动浏览器 & 已补丁 allow-popups 的 iframe）
  let openedWin = null;
  if (win && typeof win.open === "function") {
    try {
      openedWin = win.open(targetUrl, "_blank", "noopener,noreferrer");
    } catch (_) {
      openedWin = null;
    }
  }
  const tier1Success = Boolean(openedWin && !openedWin.closed);
  if (tier1Success) {
    onToast("已在新标签页打开独立全屏地图");
    return { tier: 1, opened: true, url: targetUrl };
  }

  // Tier 2: 仅当严格本机回环（非手机/非远程访客）且弹窗被拦截时，尝试本机安全回环拉起浏览器
  if (loopback && !mobile && apiClient && typeof apiClient.openLocalBrowser === "function") {
    try {
      const res = await apiClient.openLocalBrowser({});
      if (res?.ok && res?.opened) {
        onToast("已在本机默认浏览器为您打开独立全屏地图");
        return { tier: 2, opened: true, url: targetUrl, reason: "local_browser" };
      }
    } catch (_) {
      /* 后端未升级或无桌面环境，无缝降级至 Tier 3 */
    }
  }

  // Tier 3: 远程/手机/无头或沙盒严格拦截 -> 立即启用页内影院满屏 + 展示真实可达远程地址浮层
  onTheaterFullscreen(true);
  const reason = mobile ? "mobile" : !loopback ? "remote" : sandboxed ? "sandbox" : "blocked";
  onShowPopover(targetUrl, { reason, loopback, mobile });
  onToast(
    !loopback
      ? "已展开页内满屏；可一键复制当前局域网/远程地址在浏览器独立打开"
      : "已展开页内满屏；点右上角「复制链接」即可在浏览器新标签页独立全屏打开"
  );
  return { tier: 3, opened: false, url: targetUrl, reason };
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

export function mapLayerModeToPrefetchProvider(layerMode) {
  const m = String(layerMode || "").trim().toLowerCase();
  if (m === "satellite") return "esri_imagery";
  if (m === "night") return "nasa_black_marble";
  if (m === "sentinel2") return "eox_sentinel2";
  if (m === "classic") return "osm";
  if (m === "vector3d" || m === "openfreemap" || m === "offline" || !m) return null;
  return null;
}

const SKIP_PREFETCH_PROVIDERS = new Set(["", "openfreemap", "vector3d", "offline"]);
export const PREFETCH_PROVIDER_MAX_ZOOM = Object.freeze({
  nasa_black_marble: 8,
  eox_sentinel2: 14,
  esri_imagery: 16,
  osm: 16,
});

export function createTilePrefetcher({ apiClient, getProvider, isEnabled, debounceMs = 500 } = {}) {
  let timer = null;
  let lastSig = "";

  const trigger = (lat, lng, zoom) => {
    if (!apiClient || typeof apiClient.prefetchTiles !== "function") return;
    if (typeof isEnabled === "function" && !isEnabled()) return;
    if (!Number.isFinite(Number(lat)) || !Number.isFinite(Number(lng))) return;
    const coords = computeTileCoordsFromLatLng(lat, lng, zoom);
    const provider = typeof getProvider === "function" ? getProvider() : "esri_imagery";
    const normProvider = String(provider || "").trim().toLowerCase();
    if (SKIP_PREFETCH_PROVIDERS.has(normProvider)) return;
    const maxZ = PREFETCH_PROVIDER_MAX_ZOOM[normProvider] ?? 16;
    if (coords.z < 3 || coords.z > maxZ) return;
    const sig = `${normProvider}|${coords.z}|${coords.x}|${coords.y}`;
    if (sig === lastSig) return;
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      lastSig = sig;
      apiClient.prefetchTiles({ provider: normProvider, z: coords.z, x: coords.x, y: coords.y }).catch(() => {});
    }, debounceMs);
  };

  const cancel = () => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  };

  return { trigger, cancel };
}

// ==================== 海外底图流式加载与卡顿判定辅助（仅追踪底图源，忽略 GeoJSON/国内/离线） ====================

const OVERSEAS_BASEMAP_SOURCE_IDS = new Set(["companion-basemap", "openmaptiles", "openfreemap"]);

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
