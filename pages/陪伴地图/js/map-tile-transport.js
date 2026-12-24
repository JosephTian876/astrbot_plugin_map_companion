/**
 * 陪伴地图 v2.7.1 · 高速瓦片传输层（本机直连二进制快车道 + 12ms 微批处理桥接回退）
 * ----------------------------------------------------------------------------
 * 1. Dashboard 沙盒 iframe 启动时静默探测 `http://127.0.0.1:${standalonePort}/health`（600ms CORS 超时）：
 *    - 可达时将瓦片/代理/字形/雪碧图直接改写至本机二进制 `http://127.0.0.1:${port}/api/...`
 *      （彻底绕过 `:6185` 代理、Base64 +33.7% 膨胀、JSON 解析、postMessage 克隆与桥接并发瓶颈）。
 *    - 不可达时（远程浏览器 / HTTPS / 移动端 / 独立服关闭）零报错平滑走增强版批量桥接。
 * 2. 桥接回退微批处理调度器（`POST /page/tiles-batch-b64`）：
 *    - 12ms 微批窗口合并最多 12 个待发瓦片请求为 1 次 HTTP/1.1 批量调用（上限 4 并发批次，逻辑并发 16）；
 *    - 若旧后端返回 404/405 自动永久降级至单瓦片回退，零破坏兼容。
 */

import { canRetryTile, tileAbortError, tileStatus } from "./map-tile-errors.js";
export { isTransientTileFailure } from "./map-tile-errors.js";
import { createConcurrencySemaphore } from "./api-client.js";
import { probeWebGLSupportCached } from "./webgl-probe.js";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);
function isLoopbackHost(hostname) {
  const clean = String(hostname || "").trim().toLowerCase();
  return Boolean(clean && (LOOPBACK_HOSTS.has(clean) || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(clean)));
}

/**
 * 判断当前文档是否处于浏览器不透明沙盒源（如 AstrBot `sandbox="allow-scripts"` 无 `allow-same-origin`，
 * `window.origin === "null"` 或 `location.origin === "null"`，以及 `file:`/`data:`）。
 * 此类环境下浏览器 `fetch` 固定发送 `Origin: null`，独立 `:18768` 服务出于安全策略严格拒绝 `Origin: null`，
 * 直接跳过跨域探测可彻底消除 Chromium 控制台 CORS 报错并避免无谓等待，同时无缝走 12ms 批量桥接通道。
 */
export function isOpaqueSandboxOrigin({
  locationObj = typeof window !== "undefined" ? window.location : null,
  windowOrigin = typeof window !== "undefined" ? window.origin : undefined,
} = {}) {
  const winOrig = String(windowOrigin ?? "").trim().toLowerCase();
  const locOrig = String(locationObj?.origin ?? "").trim().toLowerCase();
  if (winOrig === "null" || locOrig === "null") return true;
  const locProto = String(locationObj?.protocol || "").trim().toLowerCase();
  if (locProto === "file:" || locProto === "data:") return true;
  return false;
}

export const MAX_BRIDGE_CONCURRENT = 16;
export const MAX_BATCH_INFLIGHT = 4;
export const MAX_BATCH_ITEMS = 12;
export const BATCH_WINDOW_MS = 12;
export const DIRECT_PROBE_TIMEOUT_MS = 600;

export function decodeBridgeBase64(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

/**
 * 静默探测本机独立二进制服务 `http://127.0.0.1:${standalonePort}/health`（CORS, credentials: omit）。
 * 严格避免在远程 HTTPS 宿主中触发混合内容告警，并在不透明沙盒源（`origin === "null"`）下静默跳过探测以避免 CORS 控制台报错；
 * 超时、沙盒不透明或不可达时返回空字符串 `""`。
 */
export async function probeDirectLoopbackBase({
  standalonePort = 18768,
  standaloneEnabled = true,
  timeoutMs = DIRECT_PROBE_TIMEOUT_MS,
  fetchImpl = typeof fetch === "function" ? fetch : null,
  locationObj = typeof window !== "undefined" ? window.location : null,
  windowOrigin = typeof window !== "undefined" ? window.origin : undefined,
  referrer = typeof document !== "undefined" ? document.referrer : "",
} = {}) {
  if (!standaloneEnabled || !fetchImpl) return "";
  const port = Number(standalonePort) || 18768;
  if (!Number.isFinite(port) || port <= 0 || port > 65535) return "";
  if (isOpaqueSandboxOrigin({ locationObj, windowOrigin })) return "";

  const locProto = String(locationObj?.protocol || "").toLowerCase();
  const locHost = String(locationObj?.hostname || "").trim();
  if (locProto === "https:" && locHost && !isLoopbackHost(locHost)) return "";
  if (referrer) {
    try {
      const refUrl = new URL(referrer);
      if (refUrl.protocol === "https:" && !isLoopbackHost(refUrl.hostname)) return "";
    } catch (_) {
      /* ignore malformed referrer */
    }
  }

  const base = `http://127.0.0.1:${port}`;
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  let timer = null;
  const ms = Math.max(50, Number(timeoutMs) || DIRECT_PROBE_TIMEOUT_MS);
  if (controller) {
    timer = setTimeout(() => {
      try { controller.abort(); } catch (_) {}
    }, ms);
    timer?.unref?.();
  }
  try {
    const init = {
      method: "GET",
      mode: "cors",
      credentials: "omit",
      headers: { Accept: "application/json" },
      ...(controller ? { signal: controller.signal } : {}),
    };
    const resp = await fetchImpl(`${base}/health`, init);
    if (!resp || !resp.ok) return "";
    const doc = await resp.json();
    if (doc?.status === "ok" && doc?.plugin === "astrbot_plugin_map_companion") {
      return base;
    }
    return "";
  } catch (_) {
    return "";
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

/**
 * 将 `mcbridge://tiles/...` 或 `mcbridge://proxy?url=...` 转为批量接口严格允许的相对路径。
 */
export function mcBridgeUrlToBatchPath(rawUrl) {
  const raw = String(rawUrl || "").trim();
  const tileMatch = raw.match(/^mcbridge:\/\/tiles\/([^/?#]+)\/(\d+)\/(\d+)\/(\d+)/i);
  if (tileMatch) {
    const src = decodeURIComponent(tileMatch[1]);
    if (!/^[A-Za-z0-9_-]+$/.test(src)) return null;
    return `/api/tiles/${src}/${tileMatch[2]}/${tileMatch[3]}/${tileMatch[4]}`;
  }
  const proxyMatch = raw.match(/^mcbridge:\/\/proxy((?:@2x)?\.(?:json|png))?\?(.*)$/i);
  if (proxyMatch) {
    const suffix = proxyMatch[1] || "";
    const queryStr = proxyMatch[2] || "";
    const qIdx = queryStr.indexOf("url=");
    const upstream = qIdx >= 0 ? queryStr.slice(qIdx + 4) : "";
    const decoded = upstream.startsWith("https%3A") || upstream.startsWith("https%3a")
      ? decodeURIComponent(upstream)
      : upstream;
    if (!decoded.startsWith("https://")) return null;
    return `/api/tile-proxy${suffix}?url=${encodeURIComponent(decoded)}`;
  }
  return null;
}

function decodeProtocolResult(b64, contentType, paramType) {
  const buf = decodeBridgeBase64(b64);
  if (paramType === "json" || String(contentType || "").includes("json")) {
    return { data: JSON.parse(new TextDecoder().decode(buf)) };
  }
  return { data: buf };
}

function waitForRetry(ms, signal) {
  if (signal?.aborted) return Promise.reject(tileAbortError());
  if (!ms) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(tileAbortError()); };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", abort, { once: true });
  });
}

/**
 * 12ms 微批处理 `mcbridge://` 协议分发器（单次打包 <= 12 瓦片，上限 4 并发批量 HTTP 调用；
 * 若后端暂未提供批量接口则自动优雅降级至单瓦片并发通道；对偶发 5xx/429/超时自动退避重试）。
 */
export function createMcBridgeBatchDispatcher({
  apiClient,
  batchWindowMs = BATCH_WINDOW_MS,
  maxBatchItems = MAX_BATCH_ITEMS,
  maxBatchInflight = MAX_BATCH_INFLIGHT,
  maxTileRetries = 2,
  retryBaseMs = 260,
  singleFallbackSemaphore = null,
  handleOfflineBridgeProtocol = null,
} = {}) {
  const batchSem = createConcurrencySemaphore(Math.max(1, Number(maxBatchInflight) || MAX_BATCH_INFLIGHT));
  const fallbackSem = singleFallbackSemaphore || createConcurrencySemaphore(MAX_BRIDGE_CONCURRENT);
  const maxItems = Math.max(1, Math.min(16, Number(maxBatchItems) || MAX_BATCH_ITEMS));
  const windowMs = Math.max(1, Number(batchWindowMs) || BATCH_WINDOW_MS);
  const tileRetries = Math.max(0, Math.min(3, Math.floor(Number(maxTileRetries) ?? 2)));
  const retryDelayBase = Math.max(0, Number(retryBaseMs) ?? 260);

  let batchSupported = true;
  let seq = 0;
  let pending = [];
  let flushTimer = null;

  const dispatchSingle = async (params) => {
    const rawUrl = String(params?.url || "");
    return fallbackSem.run(async () => {
      if (params.signal?.aborted) throw tileAbortError();
      const proxyMatch = rawUrl.match(/^mcbridge:\/\/proxy((?:@2x)?\.(?:json|png))?\?(.*)$/i);
      if (proxyMatch) {
        const suffix = proxyMatch[1] || "";
        const qStr = proxyMatch[2] || "";
        const qIdx = qStr.indexOf("url=");
        const upstream = qIdx >= 0 ? qStr.slice(qIdx + 4) : "";
        let decoded = upstream.startsWith("https%3A") || upstream.startsWith("https%3a")
          ? decodeURIComponent(upstream)
          : upstream;
        if (suffix && !decoded.toLowerCase().endsWith(suffix.toLowerCase())) decoded += suffix;
        if (!decoded.startsWith("https://")) throw new Error(`Invalid bridge proxy URL: ${rawUrl}`);
        const res = await apiClient.getTileProxyBase64(decoded, { signal: params.signal });
        if (!res?.base64) throw new Error("Empty bridge proxy payload");
        return decodeProtocolResult(res.base64, res.content_type, params?.type);
      }
      const m = rawUrl.match(/^mcbridge:\/\/tiles\/([^/]+)\/(\d+)\/(\d+)\/(\d+)/i);
      if (!m) throw new Error(`Invalid bridge tile URL: ${rawUrl}`);
      const res = await apiClient.getTileBase64(decodeURIComponent(m[1]), m[2], m[3], m[4], { signal: params.signal });
      if (!res?.base64) throw new Error("Empty bridge tile payload");
      return { data: decodeBridgeBase64(res.base64) };
    });
  };

  const dispatchSingleWithRetry = async (params, attempt = 0) => {
    for (;;) {
      await waitForRetry(retryDelayBase * attempt, params.signal);
      try {
        return await dispatchSingle(params);
      } catch (error) {
        if (!canRetryTile(error)) throw error;
        if (attempt++ >= tileRetries) throw Object.assign(error, { retryExhausted: true });
      }
    }
  };

  const resolveItem = (job, item, attempt) => {
    if (job.done) return;
    if (item?.ok && item.b64) {
      try {
        job.resolve(decodeProtocolResult(item.b64, item.content_type, job.params.type));
      } catch (error) {
        job.reject(error);
      }
      return;
    }
    const error = Object.assign(new Error(item?.error || "Missing batch tile"), {
      status: Number(item?.status) || 0, origin: "provider",
    });
    if (canRetryTile(error) && attempt < tileRetries) {
      dispatchSingleWithRetry(job.params, attempt + 1).then(job.resolve, job.reject);
    } else {
      error.retryExhausted = attempt >= tileRetries;
      job.reject(error);
    }
  };

  const executeBatch = jobs => {
    const shared = new AbortController();
    // Consumers may go away independently while the request waits for a slot.
    for (const job of jobs) job.onCancel = () => {
      if (jobs.every(j => j.done)) shared.abort();
    };
    batchSem.run(async () => {
      for (let attempt = 0; ; attempt++) {
        await waitForRetry(attempt * retryDelayBase, shared.signal);
        const live = jobs.filter(j => !j.done);
        if (!live.length) return;
        if (!batchSupported) {
          for (const job of live) dispatchSingleWithRetry(job.params).then(job.resolve, job.reject);
          return;
        }
        let response;
        try {
          const payload = live.map(({id, path}) => ({id, path}));
          response = await apiClient.getTilesBatchBase64(payload, { signal: shared.signal });
        } catch (error) {
          if (shared.signal.aborted || error.name === "AbortError") throw error;
          if ([404, 405].includes(tileStatus(error))) {
            batchSupported = false;
            for (const job of live) {
              if (!job.done) dispatchSingleWithRetry(job.params, attempt).then(job.resolve, job.reject);
            }
            return;
          }
          if (!canRetryTile(error)) throw error;
          if (attempt >= tileRetries) throw Object.assign(error, { retryExhausted: true });
          continue;
        }
        if (!Array.isArray(response?.items)) throw new Error("Invalid tile batch response");
        const byId = new Map(response.items.map(item => [String(item?.id), item]));
        for (const job of live) resolveItem(job, byId.get(job.id), attempt);
        return;
      }
    }).catch(error => {
      for (const job of jobs) job.reject(error);
    });
  };

  const flush = () => {
    if (flushTimer !== null) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    while (pending.length > 0) {
      const slice = pending.splice(0, maxItems);
      executeBatch(slice);
    }
  };

  return {
    get isBatchSupported() {
      return batchSupported;
    },
    setBatchSupported(flag) {
      batchSupported = Boolean(flag);
    },
    flush,
    dispatch(params) {
      const rawUrl = String(params?.url || "");
      if (params?.signal?.aborted) return Promise.reject(tileAbortError());
      if (rawUrl.startsWith("mcbridge://offline-")) {
        if (typeof handleOfflineBridgeProtocol === "function") {
          return handleOfflineBridgeProtocol(rawUrl, apiClient);
        }
        return Promise.reject(new Error(`Offline bridge handler missing: ${rawUrl}`));
      }
      const path = mcBridgeUrlToBatchPath(rawUrl);
      return new Promise((resolve, reject) => {
        const job = { id: "b" + (++seq), path, params, done: false };
        const finish = callback => value => {
          if (job.done) return;
          job.done = true;
          params.signal?.removeEventListener("abort", cancel);
          callback(value);
        };
        job.resolve = finish(resolve);
        job.reject = finish(reject);
        const cancel = () => {
          job.reject(tileAbortError());
          const index = pending.indexOf(job);
          if (index >= 0) pending.splice(index, 1);
          if (!pending.length && flushTimer !== null) {
            clearTimeout(flushTimer);
            flushTimer = null;
          }
          job.onCancel?.();
        };
        params.signal?.addEventListener("abort", cancel, { once: true });
        if (!path || !batchSupported || typeof apiClient?.getTilesBatchBase64 !== "function") {
          dispatchSingleWithRetry(params).then(job.resolve, job.reject);
          return;
        }
        pending.push(job);
        if (pending.length >= maxItems) {
          flush();
        } else if (flushTimer === null) {
          flushTimer = setTimeout(flush, windowMs);
        }
      });
    },
  };
}

/**
 * 动态解析当前页面的反代挂载基路径（如 `http://host:6322/map/` 或 `http://127.0.0.1:18768/`），
 * 即使访问 `/map`（无尾斜杠）或 `/map/index.html` 也能稳定保留 `/map/` 子路径前缀。
 */
export function resolveAppBaseHref(locationObj = typeof window !== "undefined" ? window.location : null) {
  const origin = String(locationObj?.origin || "");
  if (!/^https?:\/\//i.test(origin)) return "";
  const rawHref = String(locationObj?.href || "");
  try {
    const parsed = new URL(rawHref || `${origin}/`);
    const p = parsed.pathname || "/";
    let dirPath;
    if (p.endsWith("/")) {
      dirPath = p;
    } else if (/\.(?:html?|js|mjs|css|json|png|jpe?g|webp|svg|ico)$/i.test(p)) {
      dirPath = p.slice(0, p.lastIndexOf("/") + 1) || "/";
    } else {
      dirPath = `${p}/`;
    }
    return `${parsed.origin}${dirPath}`;
  } catch (_) {
    return `${origin}/`;
  }
}

/**
 * 统一改写样式中的瓦片 / 代理 / 雪碧图 / 字形 URL：
 * - 优先走已探测可达的本机直连二进制地址 `directBaseUrl`（如 `http://127.0.0.1:18768`）；
 * - 否则在 Dashboard 沙盒内走 `mcbridge://` 批量桥接；
 * - 独立页 / `/map/` 网关反代下动态保留完整挂载前缀，绝不丢失 `/map`！
 */
export function rewriteSingleUrl(
  u,
  useBridge,
  directBaseUrl = "",
  locationObj = typeof window !== "undefined" ? window.location : null
) {
  if (typeof u !== "string" || !u) return u;
  const direct = String(directBaseUrl || "").trim().replace(/\/+$/, "");
  if (direct && !u.startsWith("mcbridge://offline-")) {
    const tm = u.match(/(?:mcbridge:\/\/|\/)tiles\/([^/]+)\/\{z\}\/\{x\}\/\{y\}/i);
    if (tm) return `${direct}/api/tiles/${tm[1]}/{z}/{x}/{y}`;
    const pm = u.match(/(?:mcbridge:\/\/proxy|\/tile-proxy)\?url=(.+)$/i);
    if (pm) return `${direct}/api/tile-proxy?url=${pm[1]}`;
    if (u.startsWith("https://")) return `${direct}/api/tile-proxy?url=${encodeURIComponent(u)}`;
  }
  if (useBridge) {
    if (u.startsWith("mcbridge://")) return u;
    const tm = u.match(/\/tiles\/([^/]+)\/\{z\}\/\{x\}\/\{y\}/i);
    if (tm) return `mcbridge://tiles/${tm[1]}/{z}/{x}/{y}`;
    const pm = u.match(/\/tile-proxy\?url=(.+)$/i);
    if (pm) return `mcbridge://proxy?url=${pm[1]}`;
    if (u.startsWith("https://")) return `mcbridge://proxy?url=${encodeURIComponent(u)}`;
    return u;
  }
  const baseHref = resolveAppBaseHref(locationObj);
  if (baseHref) {
    const baseNoSlash = baseHref.replace(/\/+$/, "");
    let origin = String(locationObj?.origin || "").replace(/\/+$/, "");
    let basePrefix = "";
    try {
      const bp = new URL(baseHref);
      origin = bp.origin;
      basePrefix = bp.pathname.replace(/\/+$/, "");
    } catch (_) {}
    if (basePrefix && /^https?:\/\//i.test(u)) {
      const mAbs = u.match(/^(https?:\/\/[^/?#]+)(\/[^#]*)(#.*)?$/i);
      if (mAbs) {
        const uOrigin = mAbs[1];
        const pathAndQuery = mAbs[2];
        const hashPart = mAbs[3] || "";
        const isSameOrigin = Boolean(origin && uOrigin.toLowerCase() === origin.toLowerCase());
        const isLoopback = /^https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?$/i.test(uOrigin);
        if (
          (isSameOrigin || isLoopback) &&
          pathAndQuery.startsWith("/api/") &&
          !pathAndQuery.startsWith(`${basePrefix}/api/`)
        ) {
          return `${baseNoSlash}${pathAndQuery}${hashPart}`;
        }
      }
    }
    const tm = !/\/offline\/tiles\//i.test(u) ? u.match(/\/tiles\/([^/]+)\/\{z\}\/\{x\}\/\{y\}/i) : null;
    if (tm && !/^https?:\/\//i.test(u)) {
      return `${baseNoSlash}/api/tiles/${tm[1]}/{z}/{x}/{y}`;
    }
    if (u.startsWith("./")) {
      return `${baseNoSlash}/${u.slice(2)}`;
    }
    if (u.startsWith("/")) {
      if (basePrefix && (u === basePrefix || u.startsWith(`${basePrefix}/`))) {
        return `${origin}${u}`;
      }
      return `${baseNoSlash}${u}`;
    }
  }
  return u;
}

export function normalizeStyleTileUrls(styleObj, useBridge = false, directBaseUrl = "") {
  if (!styleObj || typeof styleObj !== "object") return styleObj;
  const rw = (u) => rewriteSingleUrl(u, useBridge, directBaseUrl);
  if (styleObj.sky && typeof styleObj.sky === "object") styleObj.sky["atmosphere-blend"] = 0;
  if (typeof styleObj.sprite === "string") styleObj.sprite = rw(styleObj.sprite);
  else if (Array.isArray(styleObj.sprite)) {
    for (const s of styleObj.sprite) if (s && typeof s.url === "string") s.url = rw(s.url);
  }
  if (typeof styleObj.glyphs === "string") styleObj.glyphs = rw(styleObj.glyphs);
  if (styleObj.sources && typeof styleObj.sources === "object") {
    for (const [srcId, src] of Object.entries(styleObj.sources)) {
      if (!src || typeof src !== "object") continue;
      if (typeof src.url === "string") src.url = rw(src.url);
      if (Array.isArray(src.tiles)) src.tiles = src.tiles.map(rw);
      // Versioned archives have their own zoom range. Online caps can make small DEMs
      // invalid and would drop high-resolution local streets.
      const archived = Array.isArray(src.tiles) && src.tiles.length && src.tiles.every((tile) =>
        /^mcbridge:\/\/offline-(?:tiles|dem)\//.test(tile) || /\/offline\/(?:tiles|dem)\//.test(tile)
      );
      if (archived) continue;
      if (src.type === "raster" && (!Number.isFinite(src.maxzoom) || src.maxzoom > 18)) src.maxzoom = 18;
      else if (src.type === "raster-dem") {
        if (srcId === "world-hillshade-dem") {
          src.minzoom = Math.max(6, Number(src.minzoom) || 0);
          src.maxzoom = Math.min(11, Number.isFinite(src.maxzoom) ? src.maxzoom : 11);
        } else {
          if (srcId === "world-terrain-dem") src.minzoom = Math.max(5, Number(src.minzoom) || 0);
          if (!Number.isFinite(src.maxzoom) || src.maxzoom > 12) src.maxzoom = 12;
        }
      } else if (src.type === "vector" && (!Number.isFinite(src.maxzoom) || src.maxzoom > 14)) {
        src.maxzoom = 14;
      }
    }
  }
  return styleObj;
}

function canonicalDemTemplate(url) {
  return String(url || "").trim().replace(/\/tiles\/terrain\//i, "/tiles/aws_terrarium/");
}

export function deduplicateStyleDemSources(styleObj) {
  const srcs = styleObj?.sources;
  if (!srcs || typeof srcs !== "object") return styleObj;
  const t = srcs["world-terrain-dem"];
  const h = srcs["world-hillshade-dem"];
  const layers = Array.isArray(styleObj.layers) ? styleObj.layers : [];
  const hillshadeLayers = layers.filter((lyr) => lyr && lyr.type === "hillshade");

  // MapLibre GL warns & artifacts when a hillshade layer shares the exact same raster-dem source as 3D terrain.
  // Keep `world-hillshade-dem` strictly separate whenever hillshade is active, and drop it only if unused.
  if (t?.type === "raster-dem" && h?.type === "raster-dem") {
    if (hillshadeLayers.length === 0) {
      delete srcs["world-hillshade-dem"];
      return styleObj;
    }
    h.minzoom = Math.max(6, Number(h.minzoom) || 0);
    h.maxzoom = Math.min(11, Number.isFinite(h.maxzoom) ? h.maxzoom : 11);
    for (const lyr of hillshadeLayers) {
      if (lyr.source === "world-terrain-dem" || lyr.source === "world-hillshade-dem") {
        lyr.source = "world-hillshade-dem";
        if (!Number.isFinite(lyr.minzoom) || lyr.minzoom < 6) lyr.minzoom = 6;
      }
    }
    return styleObj;
  }

  // If a style has hillshade pointing at world-terrain-dem alongside 3D terrain, synthesize a dedicated hillshade DEM source.
  if (t?.type === "raster-dem" && !h && hillshadeLayers.some((lyr) => lyr.source === "world-terrain-dem")) {
    const baseTiles = Array.isArray(t.tiles) ? t.tiles : [];
    if (baseTiles.length) {
      const hsTiles = baseTiles.map((u) => String(u).replace(/\/tiles\/aws_terrarium\//i, "/tiles/terrain/"));
      srcs["world-hillshade-dem"] = {
        ...t,
        tiles: hsTiles,
        minzoom: 6,
        maxzoom: Math.min(11, Number.isFinite(t.maxzoom) ? t.maxzoom : 11),
      };
      for (const lyr of hillshadeLayers) {
        if (lyr.source === "world-terrain-dem") {
          lyr.source = "world-hillshade-dem";
          if (!Number.isFinite(lyr.minzoom) || lyr.minzoom < 6) lyr.minzoom = 6;
        }
      }
    }
  }
  return styleObj;
}

/**
 * 地形开关关闭时从 Style JSON 中剔除冗余 `world-hillshade-dem` 源及山体阴影层，
 * 避免未开启 3D 地形时下载高体积 AWS Terrarium DEM 瓦片。
 */
export function stripDisabledTerrainFromStyle(styleObj, terrainEnabled = true, { skipHillshadeDem = false } = {}) {
  if (!styleObj || typeof styleObj !== "object" || (terrainEnabled && !skipHillshadeDem)) return styleObj;
  if (styleObj.sources && typeof styleObj.sources === "object") {
    delete styleObj.sources["world-hillshade-dem"];
  }
  if (Array.isArray(styleObj.layers)) {
    styleObj.layers = styleObj.layers.filter(
      (lyr) => !(lyr && typeof lyr === "object" && lyr.id === "world-terrain-hillshade")
    );
  }
  return styleObj;
}

/**
 * HTTP/1.1 直连（独立服同源 / Dashboard 本机快车道）时浏览器每个源只有 6 条 TCP 连接：
 * 把 MapLibre 图片并发收敛到 6，排队留在 MapLibre 侧（缩放时可零成本取消），矢量 PBF / 字形不再被 24 路 DEM/栅格请求堵住；
 * 桥接批量通道（`mcbridge://` 微批 POST）与 HTTPS（通常为 HTTP/2 多路复用）保持原预算。
 */
export const DIRECT_HTTP1_MAX_PARALLEL_IMAGE_REQUESTS = 6;
export function resolveTileRequestConcurrency(budget = {}, apiClient = null, locationObj = typeof window !== "undefined" ? window.location : null) {
  const base = Math.max(1, Math.round(Number(budget?.maxParallelImageRequests) || 16));
  const bridged = Boolean(apiClient?.isDashboardHost) && !apiClient?.directLoopbackBase;
  const httpsPage = String(locationObj?.protocol || "").toLowerCase() === "https:" && !isLoopbackHost(locationObj?.hostname);
  if (bridged || (httpsPage && !apiClient?.directLoopbackBase)) return base;
  return Math.min(base, DIRECT_HTTP1_MAX_PARALLEL_IMAGE_REQUESTS);
}

export function hasWebGLContext() {
  return probeWebGLSupportCached().webgl;
}

let _mcBridgeProtocolInstalled = false;

export function ensureMcBridgeProtocolInstalled(dispatchFn) {
  if (_mcBridgeProtocolInstalled || typeof window === "undefined" || typeof window.maplibregl?.addProtocol !== "function") {
    return;
  }
  _mcBridgeProtocolInstalled = true;
  window.maplibregl.addProtocol("mcbridge", dispatchFn);
}

/**
 * 拉取、标准化并应用地形裁剪的 MapLibre 样式（直连快车道优先 + 桥接回退）。
 */
export async function fetchNormalizedMapStyle({
  apiClient,
  theme,
  mode,
  terrainEnabled = true,
  skipHillshadeDem = false,
  ensureProtocol = null,
  buildClientSentinel2Style,
  buildClientNightStyle,
  buildClientClassicStyle,
  onCacheOfmBuildingSource = null,
} = {}) {
  if (apiClient?.isDashboardHost) ensureProtocol?.();
  const direct = apiClient?.directLoopbackBase || "";
  const useBridge = Boolean(apiClient?.isDashboardHost);
  const tpl = (src) => rewriteSingleUrl(`/api/tiles/${src}/{z}/{x}/{y}`, useBridge, direct);
  const finish = (style) =>
    stripDisabledTerrainFromStyle(normalizeStyleTileUrls(style, useBridge, direct), terrainEnabled, { skipHillshadeDem });

  if (mode === "sentinel2") return finish(buildClientSentinel2Style(tpl));
  let styleObj = null;
  try {
    styleObj = await apiClient.getTileStyle(theme, mode);
  } catch (_) {
    styleObj = null;
  }
  if (!styleObj || typeof styleObj !== "object" || !styleObj.version) {
    if (mode === "night") return finish(buildClientNightStyle(tpl));
    if (mode === "classic") return finish(buildClientClassicStyle(tpl));
    return null;
  }
  finish(styleObj);
  if ((mode === "vector3d" || mode === "night") && styleObj.sources?.openmaptiles) {
    onCacheOfmBuildingSource?.(styleObj.sources.openmaptiles);
  }
  return styleObj;
}
