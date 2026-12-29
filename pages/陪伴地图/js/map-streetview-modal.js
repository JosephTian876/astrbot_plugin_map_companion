/**
 * 陪伴地图 · 零密钥 360° 开源街景（Pannellum + Panoramax / KartaView）与维基百科知识卡片模块
 * ----------------------------------------------------------------------------
 * - 动态按需加载本地 `./vendor/pannellum.js` 与 `./vendor/pannellum.css`（零外部 CDN、零修改 index.html）。
 * - 通过既有 SSRF 安全代理（`apiClient.getTileProxyBase64` / `./api/tile-proxy`）直连：
 *   1) `zh.wikipedia.org` / `en.wikipedia.org`（单次请求获取摘要 + 480px 缩略图 + CC-BY-SA-4.0 链接）
 *   2) `api.panoramax.xyz`（优先 360° 全景）与 `api.kartaview.org`（零密钥回退）
 * - 100% 沙盒 iframe 安全，关闭弹窗自动回收 Blob URL 与 WebGL 上下文。
 */

import { toggleQuickChat, closeQuickChat } from "./quick-chat-slot.js";
import { store } from "./state-store.js";
import { isImeEventGuarded } from "./ime-guard.js";
import { resolveAppRelativeUrl } from "./api-client.js";
import wikiGuardPatterns from "./wiki-guard-patterns.json" with { type: "json" };

const _wikiClientCache = new Map();
const _svClientCache = new Map();
let _pannellumLoadPromise = null;

function haversineMeters(lat1, lng1, lat2, lng2) {
  const r = Math.PI / 180;
  const dLat = (lat2 - lat1) * r, dLng = (lng2 - lng1) * r;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dLng / 2) ** 2;
  return 6371000 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

function decodeBase64ToBytes(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

// ==================== 1. 本地 Pannellum v2.5.7 按需懒加载 ====================

export function ensurePannellumLoaded() {
  if (typeof window === "undefined" || typeof document === "undefined") return Promise.resolve(false);
  if (_pannellumLoadPromise) return _pannellumLoadPromise;
  const load = (id, tag, attrs) => new Promise(resolve => {
    const prior = document.getElementById(id);
    if (prior?.sheet || tag === "script" && window.pannellum?.viewer) return resolve(true);
    prior?.remove();
    const el = Object.assign(document.createElement(tag), { id, ...attrs });
    const finish = ok => {
      clearTimeout(timer);
      el.onload = el.onerror = null;
      if (!ok) el.remove();
      resolve(ok);
    };
    const timer = setTimeout(() => finish(false), 10000);
    el.onload = () => finish(tag !== "script" || Boolean(window.pannellum?.viewer));
    el.onerror = () => finish(false);
    document.head.appendChild(el);
  });
  _pannellumLoadPromise = Promise.all([
    load("mc-vendor-pannellum-css", "link", { rel: "stylesheet", href: "./vendor/pannellum.css" }),
    load("mc-vendor-pannellum-js", "script", { async: true, src: "./vendor/pannellum.js" }),
  ]).then(results => results.every(Boolean)).finally(() => { _pannellumLoadPromise = null; });
  return _pannellumLoadPromise;
}

// ==================== 2. 统一 SSRF 代理请求助手（兼容独立页与 AstrBot 沙盒 iframe） ====================

export async function fetchAllowlistedJson(upstreamUrl, apiClient) {
  if (!upstreamUrl || !upstreamUrl.startsWith("https://")) return null;
  const directBase = String(apiClient?.directLoopbackBase || "").trim();
  if (directBase) {
    try {
      const resp = await fetch(`${directBase}/api/tile-proxy?url=${encodeURIComponent(upstreamUrl)}`, {
        mode: "cors",
        credentials: "omit",
      });
      if (resp.ok) return resp.json();
    } catch (_) {
      /* fallback to bridge / same-origin proxy */
    }
  }
  if (apiClient?.isDashboardHost && typeof apiClient.getTileProxyBase64 === "function") {
    const res = await apiClient.getTileProxyBase64(upstreamUrl);
    if (!res?.base64) return null;
    const text = new TextDecoder("utf-8").decode(decodeBase64ToBytes(res.base64));
    return JSON.parse(text);
  }
  const proxyEndpoint = resolveAppRelativeUrl(`api/tile-proxy?url=${encodeURIComponent(upstreamUrl)}`);
  const resp = await fetch(proxyEndpoint, { credentials: "same-origin" });
  if (!resp.ok) return null;
  return resp.json();
}

export async function resolveProxiedImageUrl(upstreamUrl, apiClient) {
  if (!upstreamUrl || !upstreamUrl.startsWith("https://")) return { url: "", revoke: () => {} };
  const directBase = String(apiClient?.directLoopbackBase || "").trim();
  if (directBase) {
    try {
      const resp = await fetch(`${directBase}/api/tile-proxy?url=${encodeURIComponent(upstreamUrl)}`, {
        mode: "cors",
        credentials: "omit",
      });
      if (resp.ok) {
        const blob = await resp.blob();
        const blobUrl = URL.createObjectURL(blob);
        return { url: blobUrl, revoke: () => { try { URL.revokeObjectURL(blobUrl); } catch (_) {} } };
      }
    } catch (_) {
      /* fallback to bridge / same-origin proxy */
    }
  }
  if (apiClient?.isDashboardHost && typeof apiClient.getTileProxyBase64 === "function") {
    try {
      const res = await apiClient.getTileProxyBase64(upstreamUrl);
      if (res?.base64) {
        const bytes = decodeBase64ToBytes(res.base64);
        const blob = new Blob([bytes], { type: res.content_type || "image/jpeg" });
        const blobUrl = URL.createObjectURL(blob);
        return { url: blobUrl, revoke: () => { try { URL.revokeObjectURL(blobUrl); } catch (_) {} } };
      }
    } catch (_) { /* Proxy failure leaves the media unavailable. */ }
    return { url: "", revoke: () => {} };
  }
  try {
    const proxyEndpoint = resolveAppRelativeUrl(`api/tile-proxy?url=${encodeURIComponent(upstreamUrl)}`);
    const resp = await fetch(proxyEndpoint, { credentials: "same-origin" });
    if (resp.ok) {
      const blob = await resp.blob();
      const blobUrl = URL.createObjectURL(blob);
      return { url: blobUrl, revoke: () => { try { URL.revokeObjectURL(blobUrl); } catch (_) {} } };
    }
  } catch (_) {}
  return { url: "", revoke: () => {} };
}

// ==================== 3. Wikipedia / Wikimedia Commons 知识卡片客户端 ====================

export const MAX_WIKI_SEARCH_DISTANCE_KM = Number(wikiGuardPatterns?.max_distance_km) || 60.0;
const WIKI_EXCLUDED_PAGEPROPS = new Set(
  (Array.isArray(wikiGuardPatterns?.excluded_pageprops) ? wikiGuardPatterns.excluded_pageprops : ["disambiguation"])
    .map((p) => String(p || "").trim().toLowerCase())
    .filter(Boolean)
);
const WIKI_EXCLUDED_CATEGORIES = (
  Array.isArray(wikiGuardPatterns?.excluded_categories) ? wikiGuardPatterns.excluded_categories : []
)
  .map((c) => String(c || "").trim().toLowerCase())
  .filter(Boolean);

export function splitBilingualWikiQuery(rawQuery = "") {
  const text = String(rawQuery || "").trim();
  if (!text) return { zhQuery: "", enQuery: "" };
  const parenParts = [];
  for (const m of text.matchAll(/[（(]([^()（）]+)[)）]/g)) {
    const seg = String(m[1] || "").trim();
    if (seg) parenParts.push(seg);
  }
  const base = text.replace(/[（(][^()（）]+[)）]/g, " ").replace(/\s+/g, " ").trim();
  let enQuery = parenParts.find((p) => /[A-Za-z]{2,}/.test(p)) || "";
  const hasCjkBase = /[\u3400-\u9fff]/.test(base);
  let zhQuery = hasCjkBase ? base : "";
  if (!enQuery && /[A-Za-z]{2,}/.test(base)) enQuery = base;
  if (!zhQuery && base) zhQuery = base;
  return { zhQuery, enQuery };
}

export function isExcludedWikiPage(page, rawQuery = "") {
  if (!page || typeof page !== "object") return false;
  const pprops = page.pageprops;
  if (pprops && typeof pprops === "object") {
    for (const k of WIKI_EXCLUDED_PAGEPROPS) {
      if (Object.prototype.hasOwnProperty.call(pprops, k)) return true;
    }
  }
  const cats = Array.isArray(page.categories) ? page.categories : [];
  if (cats.length && WIKI_EXCLUDED_CATEGORIES.length) {
    const qLow = String(rawQuery || "").trim().toLowerCase();
    for (const item of cats) {
      const cTitle = String(typeof item === "string" ? item : item?.title || "").trim().toLowerCase();
      if (!cTitle) continue;
      for (const excl of WIKI_EXCLUDED_CATEGORIES) {
        if (cTitle.includes(excl) && (!qLow || !qLow.includes(excl))) return true;
      }
    }
  }
  return false;
}

function wikiTitleOverlapScore(title = "", query = "") {
  const t = String(title || "").replace(/\s*\([^)]*\)\s*/g, "").trim().toLowerCase();
  const q = String(query || "").replace(/\s*\([^)]*\)\s*/g, "").trim().toLowerCase();
  if (!t || !q) return 0;
  if (t === q) return 100;
  if (t.includes(q) || q.includes(t)) {
    return 45 + 35 * (Math.min(t.length, q.length) / Math.max(t.length, q.length, 1));
  }
  const qWords = q.split(/[\s,·\-_/]+/).filter((w) => w.length >= 2);
  if (qWords.length && qWords.every((w) => /^[a-z0-9]+$/.test(w))) {
    const tSet = new Set(t.split(/[\s,·\-_/]+/).filter((w) => w.length >= 2));
    const hit = qWords.filter((w) => tSet.has(w)).length;
    return (hit / qWords.length) * 50;
  }
  const qChars = new Set([...q].filter((ch) => !/\s/.test(ch)));
  const tChars = new Set([...t].filter((ch) => !/\s/.test(ch)));
  if (!qChars.size) return 0;
  let overlap = 0;
  for (const ch of qChars) if (tChars.has(ch)) overlap += 1;
  return (overlap / qChars.size) * 40;
}

export function selectBestWikiPage(
  pages,
  { lat = null, lng = null, rawQuery = "", targetQuery = "", mode = "search", maxDistanceKm = MAX_WIKI_SEARCH_DISTANCE_KM } = {}
) {
  if (!pages || typeof pages !== "object") return null;
  const hasCoords = Number.isFinite(Number(lat)) && Number.isFinite(Number(lng));
  let best = null;
  let bestScore = -1e12;

  for (const page of Object.values(pages)) {
    if (!page || typeof page !== "object" || "missing" in page) continue;
    const title = String(page.title || "").trim();
    if (!title) continue;
    if (mode !== "curated" && isExcludedWikiPage(page, rawQuery)) continue;

    const c0 = Array.isArray(page.coordinates) && page.coordinates.length ? page.coordinates[0] : null;
    const pLat = c0 !== null ? Number(c0.lat) : NaN;
    const pLng = c0 !== null ? Number(c0.lon) : NaN;
    const pageHasCoords = Number.isFinite(pLat) && Number.isFinite(pLng);
    let distKm = null;

    if (hasCoords) {
      if (pageHasCoords) {
        distKm = haversineMeters(Number(lat), Number(lng), pLat, pLng) / 1000;
        if ((mode === "search" || mode === "geosearch") && distKm > maxDistanceKm) continue;
      } else if (mode === "search") {
        continue;
      }
    }

    let score = wikiTitleOverlapScore(title, targetQuery || rawQuery);
    if (distKm !== null) score += Math.max(0, 28 - distKm * 0.45);
    else if (mode === "geosearch") score += 10;
    if (page.thumbnail?.source) score += 8;
    if (String(page.extract || "").trim().length >= 24) score += 4;
    if (Number.isFinite(Number(page.index))) score -= Number(page.index) * 0.25;

    if (score > bestScore) {
      bestScore = score;
      best = page;
    }
  }
  return best;
}

function normalizeBackendWikiCard(raw) {
  if (!raw || typeof raw !== "object") return null;
  if (!raw.found) return { found: false };
  return {
    found: true,
    lang: String(raw.lang || "zh"),
    title: String(raw.title || "").trim(),
    extract: String(raw.extract || "").trim(),
    thumbnailUrl: String(raw.thumbnail_url || raw.thumbnailUrl || "").trim(),
    pageUrl: String(raw.page_url || raw.pageUrl || "").trim(),
    license: String(raw.license || "CC-BY-SA-4.0"),
    licenseUrl: String(raw.license_url || raw.licenseUrl || "https://creativecommons.org/licenses/by-sa/4.0/"),
  };
}

export async function fetchClientWikiKnowledgeCard({
  lat,
  lng,
  query = "",
  wikiTitle = "",
  wikiEnTitle = "",
  apiClient = null,
} = {}) {
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  const cleanQ = String(query || "").trim();
  const cleanWt = String(wikiTitle || "").trim();
  const cleanWet = String(wikiEnTitle || "").trim();
  const key = `${lat.toFixed(3)},${lng.toFixed(3)}|${cleanQ.toLowerCase()}|${cleanWt.toLowerCase()}|${cleanWet.toLowerCase()}`;
  const cached = _wikiClientCache.get(key);
  if (cached && Date.now() < cached.exp) return cached.data;

  // 1. 优先调用后端统一坐标校验接口 `/api/geo/wiki-summary`（统一 UA 策略 + 24h 服务端缓存）
  if (apiClient && typeof apiClient.getWikiSummary === "function") {
    try {
      const backendRaw = await apiClient.getWikiSummary({
        lat: Number(lat.toFixed(5)),
        lng: Number(lng.toFixed(5)),
        q: cleanQ,
        wiki_title: cleanWt,
        wiki_en_title: cleanWet,
      });
      const normalized = normalizeBackendWikiCard(backendRaw);
      if (normalized) {
        _wikiClientCache.set(key, { exp: Date.now() + (normalized.found ? 24 * 3600 * 1000 : 10 * 60 * 1000), data: normalized });
        if (_wikiClientCache.size > 160) _wikiClientCache.delete(_wikiClientCache.keys().next().value);
        return normalized;
      }
    } catch (_) {
      /* 后端暂不可达或旧版本不支持时平滑回退至升级版前端坐标校验解析器 */
    }
  }

  const { zhQuery, enQuery } = splitBilingualWikiQuery(cleanQ);
  const buildUrl = (lang, mode, textVal) => {
    const base = `https://${lang}.wikipedia.org/w/api.php`;
    const qs = new URLSearchParams({
      action: "query",
      prop: "extracts|pageimages|info|coordinates|categories|pageprops",
      colimit: "max",
      coprimary: "primary",
      cllimit: "max",
      clshow: "!hidden",
      ppprop: "disambiguation",
      exintro: "1",
      explaintext: "1",
      exsentences: "3",
      piprop: "thumbnail",
      pithumbsize: "480",
      inprop: "url",
      redirects: "1",
      converttitles: "1",
      format: "json",
    });
    if (lang === "zh") qs.set("variant", "zh-cn");
    if (mode === "curated") {
      qs.set("titles", textVal);
    } else if (mode === "search") {
      qs.set("generator", "search");
      qs.set("gsrsearch", textVal);
      qs.set("gsrlimit", "5");
    } else {
      qs.set("generator", "geosearch");
      qs.set("ggscoord", `${lat.toFixed(5)}|${lng.toFixed(5)}`);
      qs.set("ggsradius", "10000");
      qs.set("ggslimit", "5");
    }
    return `${base}?${qs.toString()}`;
  };

  const tryStage = async (lang, mode, textVal = "") => {
    if ((mode === "curated" || mode === "search") && !textVal) return null;
    try {
      const doc = await fetchAllowlistedJson(buildUrl(lang, mode, textVal), apiClient);
      const page = selectBestWikiPage(doc?.query?.pages, {
        lat,
        lng,
        rawQuery: cleanQ,
        targetQuery: textVal || cleanQ,
        mode,
        maxDistanceKm: MAX_WIKI_SEARCH_DISTANCE_KM,
      });
      if (!page || !page.title) return null;
      const title = String(page.title || "").trim();
      return {
        found: true,
        lang,
        title,
        extract: String(page.extract || "").trim(),
        thumbnailUrl: String(page.thumbnail?.source || "").trim(),
        pageUrl: String(page.fullurl || `https://${lang}.wikipedia.org/wiki/${encodeURIComponent(title)}`),
        license: "CC-BY-SA-4.0",
        licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0/",
      };
    } catch (_) {
      return null;
    }
  };

  let hit = null;
  if (cleanWt) hit = await tryStage("zh", "curated", cleanWt);
  if (!hit && zhQuery) hit = await tryStage("zh", "search", zhQuery);
  if (!hit) hit = await tryStage("zh", "geosearch", zhQuery);
  if (!hit && cleanWet) hit = await tryStage("en", "curated", cleanWet);
  if (!hit && enQuery) hit = await tryStage("en", "search", enQuery);
  if (!hit) hit = await tryStage("en", "geosearch", enQuery);

  const result = hit || { found: false };
  _wikiClientCache.set(key, { exp: Date.now() + (hit ? 24 * 3600 * 1000 : 10 * 60 * 1000), data: result });
  if (_wikiClientCache.size > 160) _wikiClientCache.delete(_wikiClientCache.keys().next().value);
  return result;
}

// ==================== 4. Panoramax + KartaView 零密钥 360° 街景检索 ====================

export function normalizePanoramaxFeatures(doc, lat, lng) {
  const feats = Array.isArray(doc?.features) ? doc.features : [];
  const items = [];
  for (const f of feats) {
    const props = f?.properties || {};
    const assets = f?.assets || {};
    const coords = f?.geometry?.coordinates || [];
    if (coords.length < 2) continue;
    const pLng = Number(coords[0]), pLat = Number(coords[1]);
    const fov = Number(props?.["pers:interior_orientation"]?.field_of_view) || 0;
    const sd = String(assets?.sd?.href || "");
    const hd = String(assets?.hd?.href || "");
    const thumb = String(assets?.thumb?.href || "");
    const imageUrl = sd || hd || thumb;
    if (!imageUrl) continue;
    const author = (f?.providers || []).find((p) => p?.name)?.name || "Panoramax Contributor";
    items.push({
      id: String(f.id || ""),
      provider: "panoramax",
      providerLabel: fov >= 350 ? "Panoramax 360° 全景" : "Panoramax 街景",
      is360: fov >= 350,
      fov: fov || 90,
      imageUrl,
      hdUrl: hd || imageUrl,
      thumbUrl: thumb || imageUrl,
      azimuthDeg: Number(props?.["view:azimuth"]) || 0,
      capturedAt: String(props?.datetime || "").slice(0, 10),
      author: String(author),
      license: String(props?.license || "CC-BY-SA-4.0"),
      licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0/",
      lat: pLat,
      lng: pLng,
      distanceM: Math.round(haversineMeters(lat, lng, pLat, pLng)),
    });
  }
  return items;
}

export function normalizeKartaViewRows(doc, lat, lng) {
  const rows = Array.isArray(doc?.result?.data) ? doc.result.data : [];
  const items = [];
  for (const r of rows) {
    const pLat = Number(r?.lat), pLng = Number(r?.lng);
    if (!Number.isFinite(pLat) || !Number.isFinite(pLng)) continue;
    const imageUrl = String(r?.fileurlProc || r?.fileurlLTh || "").trim();
    if (!imageUrl) continue;
    const proj = String(r?.projection || "").toUpperCase();
    const fov = Number(r?.fieldOfView) || (proj.includes("SPHERE") || proj.includes("EQUI") ? 360 : 90);
    const is360 = fov >= 350 || proj.includes("SPHERE") || proj.includes("EQUI");
    items.push({
      id: String(r.id || ""),
      provider: "kartaview",
      providerLabel: is360 ? "KartaView 360° 全景" : "KartaView 街景",
      is360,
      fov,
      imageUrl,
      hdUrl: imageUrl,
      thumbUrl: String(r?.fileurlLTh || imageUrl),
      azimuthDeg: Number(r?.heading) || 0,
      capturedAt: String(r?.shotDate || "").slice(0, 10),
      author: String(r?.username || "KartaView Contributor"),
      license: "CC-BY-SA-4.0",
      licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0/",
      lat: pLat,
      lng: pLng,
      distanceM: Math.round(haversineMeters(lat, lng, pLat, pLng)),
    });
  }
  return items;
}

export async function fetchClientStreetViewNearby({ lat, lng, radiusM = 500, apiClient = null } = {}) {
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return { found: false, items: [] };
  const rad = Math.max(100, Math.min(5000, Math.round(radiusM)));
  const key = [lat.toFixed(6), lng.toFixed(6), rad].join("|");
  const cached = _svClientCache.get(key);
  if (cached && Date.now() < cached.exp) return cached.data;

  let items = [], panoramaKnown = false, flatKnown = false;
  try {
    const panoUrl = `https://api.panoramax.xyz/api/search?place_position=${lng.toFixed(6)},${lat.toFixed(6)}&place_distance=0-${rad}&limit=12`;
    const doc = await fetchAllowlistedJson(panoUrl, apiClient);
    items = normalizePanoramaxFeatures(doc, lat, lng);
    panoramaKnown = Array.isArray(doc?.features) && doc.features.length === 0;
  } catch (_) {}

  if (!items.length) {
    try {
      const dLat = rad / 111320;
      const dLng = dLat / Math.max(0.15, Math.cos((lat * Math.PI) / 180));
      const kvUrl = `https://api.kartaview.org/2.0/photo/?bbTopLeft=${(lat + dLat).toFixed(6)},${(lng - dLng).toFixed(6)}&bbBottomRight=${(lat - dLat).toFixed(6)},${(lng + dLng).toFixed(6)}&ipp=8`;
      const doc = await fetchAllowlistedJson(kvUrl, apiClient);
      items = normalizeKartaViewRows(doc, lat, lng);
      flatKnown = Array.isArray(doc?.result?.data) && doc.result.data.length === 0;
    } catch (_) {}
  }

  items.sort((a, b) => (a.is360 === b.is360 ? a.distanceM - b.distanceM : a.is360 ? -1 : 1));
  const result = { found: items.length > 0, items: items.slice(0, 6), radiusM: rad };
  if (!items.length && !(panoramaKnown && flatKnown)) return { ...result, unavailable: true };
  _svClientCache.set(key, { exp: Date.now() + 15 * 60 * 1000, data: result });
  if (_svClientCache.size > 96) _svClientCache.delete(_svClientCache.keys().next().value);
  return result;
}

// ==================== 5. 知识卡片照片沉浸灯箱（虚化氛围背景） ====================

export function openPhotoLightbox(worldLayer, { src, title = "", attribution = "Wikipedia / Wikimedia Commons (CC-BY-SA-4.0)", pageUrl = "" } = {}) {
  if (!worldLayer || !src || typeof document === "undefined") return null;
  document.getElementById("ge-photo-lightbox")?.remove();

  const overlay = document.createElement("div");
  overlay.className = "mc-ge-modal-backdrop";
  overlay.id = "ge-photo-lightbox";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-label", title || "地标实景照片");

  const card = document.createElement("div");
  card.className = "mc-ge-lightbox-card";

  const frame = document.createElement("div");
  frame.className = "mc-ge-ambient-frame";
  const bg = document.createElement("div");
  bg.className = "mc-ge-ambient-bg";
  bg.style.backgroundImage = `url("${src.replace(/"/g, "%22")}")`;
  const img = document.createElement("img");
  img.className = "mc-ge-ambient-img";
  img.src = src;
  img.alt = title || "地标照片";
  frame.append(bg, img);

  const bar = document.createElement("div");
  bar.className = "mc-ge-lightbox-bar";
  const meta = document.createElement("div");
  meta.className = "mc-ge-lightbox-meta";
  const tEl = document.createElement("strong");
  tEl.textContent = title || "维基百科地标影像";
  const aEl = document.createElement(pageUrl ? "a" : "span");
  aEl.textContent = attribution;
  if (pageUrl) { aEl.href = pageUrl; aEl.target = "_blank"; aEl.rel = "noopener noreferrer"; }
  meta.append(tEl, aEl);

  const dismissOverlay = () => {
    const reduced = typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
    if (!reduced && typeof setTimeout === "function" && typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      overlay.inert = true;
      overlay.classList?.add?.("is-closing");
      setTimeout(() => overlay.remove(), 185);
    } else {
      overlay.remove();
    }
  };
  const closeBtn = document.createElement("button");
  closeBtn.type = "button"; closeBtn.className = "mc-ge-modal-close"; closeBtn.textContent = "✕";
  closeBtn.addEventListener("click", dismissOverlay);
  bar.append(meta, closeBtn);

  card.append(frame, bar);
  overlay.appendChild(card);
  overlay.addEventListener("click", (ev) => { if (ev.target === overlay) dismissOverlay(); });
  worldLayer.appendChild(overlay);
  return overlay;
}

// ==================== 6. 零密钥 360° 交互街景弹窗（Pannellum WebGL + 平滑回退） ====================

let closeCurrentStreetView = null;

export function openStreetViewModal(
  worldLayer,
  { lat, lng, placeName = "", placeId = "", city = "", apiClient = null, onToast = null, onOpenQuickChat = null } = {}
) {
  if (!worldLayer || typeof document === "undefined") return null;
  closeCurrentStreetView?.({ immediate: true });
  const returnFocus = document.activeElement;
  let imageSequence = 0;

  let activeViewer = null;
  let activeRevoke = () => {};
  let destroyed = false;
  let currentItems = [];
  let currentIdx = 0;
  const chatTarget = store.target;

  const buildStreetViewChatContext = () => {
    const item = currentItems[currentIdx] || null;
    const rawYaw = typeof activeViewer?.getYaw === "function" ? Number(activeViewer.getYaw()) : NaN;
    const baseAz = Number(item?.azimuthDeg);
    const heading = Number.isFinite(rawYaw)
      ? (((Number.isFinite(baseAz) ? baseAz : 0) + rawYaw) % 360 + 360) % 360
      : (Number.isFinite(baseAz) ? baseAz : 0);
    const rawPitch = typeof activeViewer?.getPitch === "function" ? Number(activeViewer.getPitch()) : 0;
    const rawFov = typeof activeViewer?.getHfov === "function" ? Number(activeViewer.getHfov()) : 100;
    return {
      surface: "streetview",
      landmark_id: String(placeId || ""),
      landmark_name: String(placeName || ""),
      place_name: String(placeName || ""),
      city: String(city || ""),
      lat: Number(item?.lat ?? lat),
      lng: Number(item?.lng ?? lng),
      heading: Number(heading.toFixed(1)),
      pitch: Number((Number.isFinite(rawPitch) ? rawPitch : 0).toFixed(1)),
      fov: Number((Number.isFinite(rawFov) ? rawFov : 100).toFixed(1)),
      provider: String(item?.providerLabel || ""),
      image_id: String(item?.id || ""),
    };
  };

  const destroyViewer = () => {
    const viewer = activeViewer;
    activeViewer = null;
    try { viewer?.destroy?.(); } catch (_) {}
  };
  const cleanupViewer = () => {
    destroyViewer();
    try { activeRevoke(); } catch (_) {}
    activeRevoke = () => {};
  };

  const overlay = document.createElement("div");
  overlay.className = "mc-ge-modal-backdrop";
  overlay.id = "ge-streetview-modal";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-label", "360° 开源街景漫游");

  const modal = document.createElement("div");
  modal.className = "mc-ge-sv-modal";

  const head = document.createElement("div");
  head.className = "mc-ge-modal-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "mc-ge-sv-title-wrap";
  const h3 = document.createElement("h3");
  h3.textContent = `🚶 开源 360° 街景漫游${placeName ? ` · ${placeName}` : ""}`;
  const subEl = document.createElement("div");
  subEl.className = "mc-ge-sv-sub";
  subEl.textContent = `正在检索 ${Number(lat).toFixed(4)}°, ${Number(lng).toFixed(4)}° 附近的开源街景…`;
  titleWrap.append(h3, subEl);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button"; closeBtn.className = "mc-ge-modal-close"; closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "关闭街景窗口");
  const close = ({ immediate = false } = {}) => {
    if (destroyed) return;
    destroyed = true;
    closeCurrentStreetView = null;
    unsubscribe();
    imageSequence++;
    closeQuickChat(qcSlot);
    cleanupViewer();
    window.removeEventListener("keydown", onEsc);
    const reduced = typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
    const canAnimate = !immediate && !reduced && typeof setTimeout === "function" && typeof window !== "undefined" && typeof window.requestAnimationFrame === "function";
    if (canAnimate) {
      overlay.inert = true;
      overlay.classList?.add?.("is-closing");
      setTimeout(() => { overlay.remove(); }, 185);
    } else {
      overlay.remove();
    }
    if (returnFocus?.isConnected) returnFocus.focus?.({ preventScroll: true });
  };
  closeCurrentStreetView = close;
  const unsubscribe = store.subscribe(() => { if (store.target !== chatTarget) close(); });
  const onEsc = (ev) => { if (!isImeEventGuarded(ev) && ev.key === "Escape") close(); };
  closeBtn.addEventListener("click", close);
  window.addEventListener("keydown", onEsc);
  head.append(titleWrap, closeBtn);

  const stage = document.createElement("div");
  stage.className = "mc-ge-sv-stage";
  stage.id = "ge-sv-stage";
  stage.innerHTML = `<div class="mc-ge-sv-loading">🌐 正在连接 Panoramax / KartaView 开源街景网络…</div>`;

  const footer = document.createElement("div");
  footer.className = "mc-ge-sv-footer";
  const navWrap = document.createElement("div");
  navWrap.className = "mc-ge-sv-nav";
  const prevBtn = document.createElement("button");
  prevBtn.type = "button"; prevBtn.className = "mc-ge-sv-nav-btn"; prevBtn.textContent = "◀ 上一张"; prevBtn.disabled = true;
  const counterEl = document.createElement("span");
  counterEl.className = "mc-ge-sv-counter"; counterEl.textContent = "0 / 0";
  const nextBtn = document.createElement("button");
  nextBtn.type = "button"; nextBtn.className = "mc-ge-sv-nav-btn"; nextBtn.textContent = "下一张 ▶"; nextBtn.disabled = true;
  const quickChatBtn = document.createElement("button");
  quickChatBtn.type = "button";
  quickChatBtn.disabled = true;
  quickChatBtn.className = "mc-ge-sv-nav-btn mc-ge-sv-chat-btn";
  quickChatBtn.id = "btn-ge-sv-quick-chat";
  quickChatBtn.textContent = "💬 聊这处街景";
  navWrap.append(prevBtn, counterEl, nextBtn);
  if (chatTarget.scope === "private") navWrap.appendChild(quickChatBtn);

  const attribEl = document.createElement("div");
  attribEl.className = "mc-ge-sv-attrib";
  attribEl.textContent = "零密钥开源街景 · Panoramax / KartaView (CC-BY-SA-4.0)";
  footer.append(navWrap, attribEl);

  const qcSlot = document.createElement("div");
  qcSlot.className = "mc-qc-slot mc-sv-qc-slot";
  qcSlot.id = "ge-sv-quick-chat-slot";
  qcSlot.hidden = true;

  quickChatBtn.addEventListener("click", () => {
    if (destroyed || chatTarget !== store.target || chatTarget.scope !== "private" || !quickChatBtn.isConnected) return;
    const ctx = buildStreetViewChatContext();
    if (typeof onOpenQuickChat === "function" && onOpenQuickChat(ctx)) return;
    try {
      const nb = typeof window !== "undefined" ? window.CompanionAndroidBridge : null;
      if (nb && typeof nb.openQuickChat === "function") {
        nb.openQuickChat(JSON.stringify({ ...ctx, kind: ctx.kind || ctx.surface || "streetview" }));
        return;
      }
    } catch (_) {}
    void toggleQuickChat(qcSlot, quickChatBtn, () => import("./quick-chat-composer.js?v=1.3.2"), {
      context: ctx,
      getContext: buildStreetViewChatContext,
      apiClient: apiClient || undefined,
      placeholder: `聊聊这处 360° 街景${placeName ? `（${placeName}）` : ""}…`,
      onToast,
    });
  });

  modal.append(head, stage, qcSlot, footer);
  overlay.appendChild(modal);
  overlay.addEventListener("click", (ev) => { if (ev.target === overlay) close(); });
  worldLayer.appendChild(overlay);

  closeBtn.focus({ preventScroll: true });
  const renderFlatFallback = (imgUrl, item, current) => {
    stage.innerHTML = "";
    const frame = document.createElement("div");
    frame.className = "mc-ge-ambient-frame is-sv";
    const bg = document.createElement("div");
    bg.className = "mc-ge-ambient-bg";
    const safeCssUrl = /^(?:https?:\/\/|blob:|data:image\/)/i.test(String(imgUrl || "").trim())
      ? String(imgUrl).trim().replace(/[\\"'()\r\n]/g, (c) => encodeURIComponent(c))
      : "";
    if (safeCssUrl) bg.style.backgroundImage = `url("${safeCssUrl}")`;
    const img = document.createElement("img");
    img.className = "mc-ge-ambient-img";
    const fail = () => {
      if (!current()) return;
      stage.innerHTML = "";
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "mc-ge-sv-nav-btn";
      retry.textContent = "街景加载失败 · 重新加载";
      retry.addEventListener("click", () => renderIndex(currentIdx));
      stage.appendChild(retry);
    };
    if (!imgUrl) return fail();
    img.onerror = fail;
    img.onload = () => { if (current()) quickChatBtn.disabled = false; };
    img.src = imgUrl;
    img.alt = item.providerLabel || "开源街景照片";
    frame.append(bg, img);
    stage.appendChild(frame);
  };

  const renderIndex = async (idx) => {
    if (destroyed || !currentItems.length) return;
    closeQuickChat(qcSlot);
    const request = ++imageSequence;
    const current = () => !destroyed && request === imageSequence && chatTarget === store.target;
    quickChatBtn.disabled = true;
    currentIdx = ((idx % currentItems.length) + currentItems.length) % currentItems.length;
    const item = currentItems[currentIdx];
    cleanupViewer();
    stage.innerHTML = `<div class="mc-ge-sv-loading">✨ 正在加载${item.is360 ? " 360° 球面全景" : "街景影像"}…</div>`;
    counterEl.textContent = `${currentIdx + 1} / ${currentItems.length}`;
    prevBtn.disabled = currentItems.length <= 1;
    nextBtn.disabled = currentItems.length <= 1;
    subEl.textContent = `${item.providerLabel} · 距目标 ${item.distanceM} 米 · 航向 ${Math.round(item.azimuthDeg)}°${item.capturedAt ? ` · 拍摄于 ${item.capturedAt}` : ""}`;
    attribEl.innerHTML = "";
    const licLink = document.createElement("a");
    licLink.href = /^https?:\/\//i.test(String(item.licenseUrl || ""))
      ? item.licenseUrl
      : "https://creativecommons.org/licenses/by-sa/4.0/";
    licLink.target = "_blank"; licLink.rel = "noopener noreferrer";
    licLink.textContent = `摄影：${item.author} · ${item.license}（零密钥开源街景）`;
    attribEl.appendChild(licLink);

    const [pannellumOk, resolved] = await Promise.all([
      item.is360 ? ensurePannellumLoaded() : Promise.resolve(false),
      resolveProxiedImageUrl(item.imageUrl, apiClient),
    ]);
    if (!current()) { resolved.revoke(); return; }
    activeRevoke = resolved.revoke;

    if (item.is360 && pannellumOk && window.pannellum?.viewer && resolved.url) {
      stage.innerHTML = "";
      const panoDiv = document.createElement("div");
      panoDiv.className = "mc-ge-sv-pannellum";
      panoDiv.id = `ge-pano-${Date.now()}`;
      stage.appendChild(panoDiv);
      try {
        activeViewer = window.pannellum.viewer(panoDiv, {
          type: "equirectangular",
          panorama: resolved.url,
          autoLoad: true,
          compass: true,
          yaw: 0,
          northOffset: Number(item.azimuthDeg) || 0,
          hfov: 100,
          showFullscreenCtrl: false,
          mouseZoom: true,
          crossOrigin: "anonymous",
          strings: { loadingLabel: "正在渲染 360° 全景球面…", loadButtonLabel: "点击进入 360° 街景" },
        });
        const viewer = activeViewer;
        viewer.on?.("load", () => {
          if (current() && viewer === activeViewer) quickChatBtn.disabled = false;
        });
        viewer.on?.("error", () => {
          if (!current() || activeViewer !== viewer) return;
          quickChatBtn.disabled = true;
          destroyViewer();
          renderFlatFallback(resolved.url, item, current);
        });
        return;
      } catch (_) {
        destroyViewer();
      }
    }
    renderFlatFallback(resolved.url, item, current);
  };

  prevBtn.addEventListener("click", () => renderIndex(currentIdx - 1));
  nextBtn.addEventListener("click", () => renderIndex(currentIdx + 1));

  const loadAtRadius = async (radiusM) => {
    stage.innerHTML = `<div class="mc-ge-sv-loading">🌐 正在搜索周边 ${radiusM} 米开源 360° 街景…</div>`;
    const res = await fetchClientStreetViewNearby({ lat, lng, radiusM, apiClient });
    if (destroyed) return;
    currentItems = res.items || [];
    if (res.unavailable) {
      subEl.textContent = "街景服务暂时不可用";
      stage.innerHTML = "";
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "mc-ge-sv-nav-btn";
      retry.textContent = "重新查询附近街景";
      retry.addEventListener("click", () => loadAtRadius(radiusM));
      stage.appendChild(retry);
      return;
    }
    if (!currentItems.length) {
      subEl.textContent = `周边 ${radiusM} 米暂无开源街景采集记录`;
      counterEl.textContent = "0 / 0";
      prevBtn.disabled = true; nextBtn.disabled = true;
      stage.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "mc-ge-sv-empty";
      const p = document.createElement("p");
      p.textContent = `该坐标周边 ${radiusM} 米内暂未收录 Panoramax / KartaView 开源街景。`;
      empty.appendChild(p);
      if (radiusM < 2500) {
        const expandBtn = document.createElement("button");
        expandBtn.type = "button"; expandBtn.className = "mc-ge-kc-btn is-primary";
        expandBtn.textContent = "🔎 扩大至 2.5 公里范围重搜";
        expandBtn.addEventListener("click", () => loadAtRadius(2500));
        empty.appendChild(expandBtn);
      }
      stage.appendChild(empty);
      onToast?.(`周边 ${radiusM} 米暂无开源街景，可尝试移至欧洲/北美/日本/大城市主干道`, "warn");
      return;
    }
    await renderIndex(0);
  };

  loadAtRadius(500);
  return { close, overlay };
}
