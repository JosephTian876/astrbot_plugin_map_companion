/**
 * 陪伴地图 v2.7.0 · 沙盒 iframe 地点照片钉 data_url 水合与容错回退模块
 * ----------------------------------------------------------------------------
 * 1. 启动时在 AstrBot Dashboard 沙盒 iframe (`isDashboardHost`) 自动批量水合
 *    `store.state.photo_pins` 的 `data_url`（优先一次 `listUnifiedPhotos({ data: "1" })`，
 *    剩余项按 `photo_key` / `cache_key` 补齐），并写回 `store.state.photo_pins`。
 * 2. 提供统一 `resolvePhotoSrc(pin, apiClient)`，拦截不可直连的沙盒相对路径及
 *    外部 `/artifacts/*` 孤立路径，避免 404 破图。
 * 3. 为地图照片钉提供优雅 `onerror` 回退，彻底告别破损 `<img>` 图标。
 */

import { resolvePluginAssetUrl } from "./app-transport.js";

const PHOTO_KEY_RE = /(?:^|\/)api\/photos\/image\/([a-zA-Z0-9._-]+)/i;
const FOREIGN_ARTIFACT_RE = /^\/?artifacts\/imgart_/i;
const MAX_HYDRATED_CACHE = 120;

const _hydratedUrlCache = new Map();

function _cacheSet(k, v) {
  if (!k || !v) return;
  _hydratedUrlCache.delete(k); _hydratedUrlCache.set(k, v);
  while (_hydratedUrlCache.size > MAX_HYDRATED_CACHE) _hydratedUrlCache.delete(_hydratedUrlCache.keys().next().value);
}
function _scopePrefix(p, t = null) {
  const r = String(p?.role_id || t?.role_id || ""), w = String(p?.world_id || t?.world_id || ""), s = String(p?.scope || t?.scope || "");
  return r || w || s ? `${s}|${r}|${w}|` : "";
}
function _pinArtVersionKey(p) {
  const pk = extractPhotoKey(p); if (pk) return `pk:${pk}`;
  const ak = String(p?.art_key || "").trim(); if (ak) return `ak:${ak}`;
  const ck = String(p?.cache_key || "").trim(), et = String(p?.etag || "").trim();
  return ck ? `ck:${ck}${et ? `:${et}` : ""}` : "";
}
export function parseCoordPair(lat, lng) {
  if (lat === null || lat === undefined || lat === "" || lng === null || lng === undefined || lng === "") return null;
  const la = Number(lat), ln = Number(lng);
  return Number.isFinite(la) && Number.isFinite(ln) && la >= -90 && la <= 90 && ln >= -180 && ln <= 180 ? { lat: la, lng: ln } : null;
}
export function clearPhotoHydratorCache() { _hydratedUrlCache.clear(); }

export function extractPhotoKey(pin) {
  if (!pin || typeof pin !== "object") return "";
  const explicit = String(pin.photo_key || "").trim();
  if (explicit) return explicit;
  for (const candidate of [pin.thumb_ref, pin.image_url]) {
    const raw = String(candidate || "").trim();
    if (!raw) continue;
    const m = raw.match(PHOTO_KEY_RE);
    if (m && m[1]) return decodeURIComponent(m[1]);
  }
  return "";
}

export function isUnservableForeignArtifactRef(ref) {
  return FOREIGN_ARTIFACT_RE.test(String(ref || "").trim());
}

export function resolvePhotoSrc(pin, apiClientObj = null, target = null) {
  if (!pin || typeof pin !== "object") return "";
  const directData = String(pin.data_url || "").trim();
  if (directData) return directData;

  const pfx = _scopePrefix(pin, target);
  const verKey = _pinArtVersionKey(pin);
  const pinId = String(pin.pin_id || pin.photo_id || "").trim();
  const photoKey = extractPhotoKey(pin);
  if (verKey) {
    if (pfx && _hydratedUrlCache.has(pfx + verKey)) return _hydratedUrlCache.get(pfx + verKey);
    if (!pfx && _hydratedUrlCache.has(verKey)) return _hydratedUrlCache.get(verKey);
  }
  if (pinId && !String(pin.art_key || "").trim()) {
    if (pfx && _hydratedUrlCache.has(`${pfx}id:${pinId}`)) return _hydratedUrlCache.get(`${pfx}id:${pinId}`);
    if (!pfx && _hydratedUrlCache.has(`id:${pinId}`)) return _hydratedUrlCache.get(`id:${pinId}`);
  }
  if (photoKey && !pfx && _hydratedUrlCache.has(`pk:${photoKey}`)) return _hydratedUrlCache.get(`pk:${photoKey}`);

  const rawRef = String(pin.thumb_ref || pin.image_url || "").trim();
  if (!rawRef || isUnservableForeignArtifactRef(rawRef)) return "";
  if (rawRef.startsWith("data:") || rawRef.startsWith("blob:")) return rawRef;

  const isSandbox = Boolean(apiClientObj?.isDashboardHost);
  if (isSandbox) {
    return /^https?:\/\//i.test(rawRef) ? rawRef : "";
  }
  if (/^(?:\.?\/)?(?:api|assets)\//i.test(rawRef) && typeof window !== "undefined" && /^https?:/i.test(window.location?.protocol || window.location?.href || "")) {
    return resolvePluginAssetUrl(rawRef, window);
  }
  return rawRef;
}

function _cacheResolved(pin, dataUrl, target = null) {
  if (!dataUrl) return;
  const pfx = _scopePrefix(pin, target);
  const verKey = _pinArtVersionKey(pin);
  const pinId = String(pin?.pin_id || pin?.photo_id || "").trim();
  if (verKey) {
    _cacheSet(pfx + verKey, dataUrl);
    if (!pfx) _cacheSet(verKey, dataUrl);
  }
  if (pinId && !String(pin?.art_key || "").trim()) {
    _cacheSet(`${pfx}id:${pinId}`, dataUrl);
  }
}

function _sameScopeTarget(storeObj, snapTarget) {
  if (!snapTarget) return true;
  if (storeObj?.target && snapTarget.ref) return storeObj.target === snapTarget.ref;
  const w = storeObj?.state?.world || {};
  return String(w.role_id || "") === snapTarget.role_id &&
    String(w.world_id || "") === snapTarget.world_id &&
    String(storeObj?.state?.scope || "private") === snapTarget.scope;
}

function _pinIdentitySig(pin) {
  return [
    String(pin?.pin_id || pin?.photo_id || ""),
    extractPhotoKey(pin),
    String(pin?.art_key || ""),
    String(pin?.cache_key || ""),
    String(pin?.etag || ""),
    String(pin?.thumb_ref || pin?.image_url || ""),
  ].join("|");
}

export async function hydratePhotoPins(apiClientObj, storeObj, { force = false, maxIndividual = 16, commit = true } = {}) {
  if (!apiClientObj || !storeObj?.state) return { hydrated: 0, total: 0 };
  const pins = Array.isArray(storeObj.state.photo_pins) ? storeObj.state.photo_pins : [];
  if (!pins.length) return { hydrated: 0, total: 0 };

  const snapTarget = {
    ref: storeObj.target || null,
    role_id: String(storeObj.state.world?.role_id || ""),
    world_id: String(storeObj.state.world?.world_id || ""),
    scope: String(storeObj.state.scope || "private"),
  };
  const isSandbox = Boolean(apiClientObj.isDashboardHost);
  const needsHydration = (pin) => {
    if (!pin || typeof pin !== "object") return false;
    if (!force && String(pin.data_url || "").trim()) return false;
    if (isSandbox) return true;
    const rawRef = String(pin.thumb_ref || pin.image_url || "").trim();
    return !rawRef || isUnservableForeignArtifactRef(rawRef);
  };

  const targets = pins.filter(needsHydration);
  if (!targets.length) return { hydrated: 0, total: pins.length };
  const origSigById = new Map();
  for (const p of targets) {
    const id = String(p.pin_id || p.photo_id || "").trim();
    if (id) origSigById.set(id, _pinIdentitySig(p));
  }

  const dataById = new Map();
  const dataByVer = new Map();

  // 1. 优先通过一次 listUnifiedPhotos({ data: "1" }) 批量水合
  if (typeof apiClientObj.listUnifiedPhotos === "function") {
    try {
      const res = await apiClientObj.listUnifiedPhotos({
        data: "1",
        role_id: snapTarget.role_id || undefined,
        world_id: snapTarget.world_id || undefined,
      });
      if (!_sameScopeTarget(storeObj, snapTarget)) return { hydrated: 0, total: 0, photo_pins: null };
      const items = Array.isArray(res?.photos) ? res.photos : Array.isArray(res?.items) ? res.items : Array.isArray(res) ? res : [];
      for (const item of items) {
        const dUrl = String(item?.data_url || "").trim();
        if (!dUrl) continue;
        if ((item.world_id && snapTarget.world_id && item.world_id !== snapTarget.world_id) ||
            (item.role_id && snapTarget.role_id && item.role_id !== snapTarget.role_id)) continue;
        const vk = _pinArtVersionKey(item);
        if (vk) dataByVer.set(vk, dUrl);
        for (const id of [item.pin_id, item.photo_id]) {
          const cid = String(id || "").trim();
          if (cid) dataById.set(cid, { url: dUrl, art_key: String(item.art_key || "") });
        }
      }
    } catch (_) {
      /* 批量接口失败时静默降级至单张拉取 */
    }
  }

  // 2. 对仍缺少 data_url 的照片钉按 photo_key / art_key（绝不拿可变 cache_key 替代指定 art_key）逐个补齐
  let individualBudget = Math.max(0, Number(maxIndividual) || 0);
  const reqParams = { role_id: snapTarget.role_id || undefined, world_id: snapTarget.world_id || undefined };
  for (const pin of targets) {
    if (!_sameScopeTarget(storeObj, snapTarget)) return { hydrated: 0, total: 0, photo_pins: null };
    const pinId = String(pin.pin_id || pin.photo_id || "").trim();
    const pk = extractPhotoKey(pin);
    const ak = String(pin.art_key || "").trim();
    const vk = _pinArtVersionKey(pin);
    const idHit = pinId ? dataById.get(pinId) : null;
    if ((vk && dataByVer.has(vk)) || (idHit && (!ak || !idHit.art_key || idHit.art_key === ak))) {
      continue;
    }
    if (individualBudget <= 0) break;
    individualBudget -= 1;
    try {
      if (pk && typeof apiClientObj.getPhotoPinData === "function") {
        const res = await apiClientObj.getPhotoPinData(pk, reqParams);
        if (res?.data_url) {
          if (vk) dataByVer.set(vk, res.data_url);
          if (pinId) dataById.set(pinId, { url: res.data_url, art_key: ak });
        }
      } else if (ak && typeof apiClientObj.getSceneArtData === "function") {
        const res = await apiClientObj.getSceneArtData(ak, reqParams);
        if (res?.data_url) {
          dataByVer.set(`ak:${ak}`, res.data_url);
          if (pinId) dataById.set(pinId, { url: res.data_url, art_key: ak });
        }
      } else if (!ak && pin.cache_key && typeof apiClientObj.getSceneArtData === "function") {
        const res = await apiClientObj.getSceneArtData(pin.cache_key, reqParams);
        if (res?.data_url) {
          if (vk) dataByVer.set(vk, res.data_url);
          if (pinId) dataById.set(pinId, { url: res.data_url, art_key: "" });
        }
      }
    } catch (_) {
      /* 无原作时不自动借用可变当前图 */
    }
  }

  if (!_sameScopeTarget(storeObj, snapTarget)) return { hydrated: 0, total: 0, photo_pins: null };

  // 3. 仅合并到当前仍存在且原作版本一致的项，保留最新说明、删除与排序
  const livePins = Array.isArray(storeObj.state.photo_pins) ? storeObj.state.photo_pins : [];
  let hydrated = 0;
  const nextPins = livePins.map((pin) => {
    if (!pin || typeof pin !== "object") return pin;
    const pinId = String(pin.pin_id || pin.photo_id || "").trim();
    if (pinId && origSigById.has(pinId) && origSigById.get(pinId) !== _pinIdentitySig(pin)) {
      return pin;
    }
    const ak = String(pin.art_key || "").trim();
    const vk = _pinArtVersionKey(pin);
    const idHit = pinId ? dataById.get(pinId) : null;
    const idUrl = idHit && (!ak || !idHit.art_key || idHit.art_key === ak) ? idHit.url : "";
    const found =
      (vk && dataByVer.get(vk)) ||
      idUrl ||
      resolvePhotoSrc({ ...pin, data_url: "" }, apiClientObj, snapTarget) ||
      "";
    if (found && found.startsWith("data:") && found !== pin.data_url) {
      _cacheResolved(pin, found, snapTarget);
      hydrated += 1;
      return { ...pin, data_url: found };
    }
    if (pin.data_url) _cacheResolved(pin, pin.data_url, snapTarget);
    return pin;
  });

  if (commit && hydrated > 0 && typeof storeObj.set === "function") {
    storeObj.set({ photo_pins: nextPins }, "photo_pins_hydrated");
  }
  return { hydrated, total: livePins.length, photo_pins: hydrated > 0 ? nextPins : null };
}

export function attachPhotoPinErrorFallback(imgEl, wrapEl, pinOrRef, { apiClient = null } = {}) {
  if (!imgEl || !wrapEl) return;
  const getPin = typeof pinOrRef === "function" ? pinOrRef : pinOrRef?.getPin ? pinOrRef.getPin : () => pinOrRef;
  const getGen = pinOrRef?.getGen ? pinOrRef.getGen : () => 0;
  const showFallbackGlyph = (gen) => {
    if (getGen() !== gen) return;
    if (!wrapEl.classList?.contains?.("is-photo-fallback")) {
      wrapEl.classList?.add?.("is-photo-fallback");
      imgEl.style && (imgEl.style.display = "none");
      const badge = typeof document !== "undefined" ? document.createElement("span") : null;
      if (badge) {
        badge.className = "mc-ml-photo-fallback";
        badge.textContent = "📷";
        badge.setAttribute("aria-hidden", "true");
        wrapEl.appendChild(badge);
      }
    }
  };
  let lastRetriedKey = "";
  imgEl.addEventListener("error", async () => {
    const gen = getGen();
    const curPin = getPin();
    const pk = extractPhotoKey(curPin);
    const retryKey = `${gen}|${pk}`;
    if (pk && retryKey !== lastRetriedKey && typeof apiClient?.getPhotoPinData === "function") {
      lastRetriedKey = retryKey;
      try {
        const res = await apiClient.getPhotoPinData(pk, { role_id: curPin?.role_id, world_id: curPin?.world_id });
        if (getGen() !== gen) return;
        if (res?.data_url) {
          _cacheResolved(curPin, res.data_url);
          wrapEl.classList?.remove?.("is-photo-fallback");
          wrapEl.querySelector?.(".mc-ml-photo-fallback")?.remove?.();
          if (imgEl.style) imgEl.style.display = "";
          imgEl.src = res.data_url;
          return;
        }
      } catch (_) {
        /* fall through to graceful glyph */
      }
    }
    showFallbackGlyph(gen);
  });
}

async function _fetchSinglePinData(client, pin, reqParams) {
  const pk = extractPhotoKey(pin), ak = String(pin?.art_key || "").trim();
  if (pk && typeof client?.getPhotoPinData === "function") return (await client.getPhotoPinData(pk, reqParams))?.data_url || "";
  if (ak && typeof client?.getSceneArtData === "function") return (await client.getSceneArtData(ak, reqParams))?.data_url || "";
  if (!ak && pin?.cache_key && typeof client?.getSceneArtData === "function") return (await client.getSceneArtData(pin.cache_key, reqParams))?.data_url || "";
  return "";
}

export async function hydratePin(pin, apiClientObj = null) {
  if (!pin || typeof pin !== "object") return "";
  const resolved = resolvePhotoSrc(pin, apiClientObj);
  if (resolved) return resolved;
  const client = apiClientObj || (typeof window !== "undefined" ? window.__MC_API_CLIENT__ : null);
  try {
    const url = await _fetchSinglePinData(client, pin, { role_id: pin.role_id || undefined, world_id: pin.world_id || undefined });
    if (url) { _cacheResolved(pin, url); pin.data_url = url; return url; }
  } catch (_) {}
  return "";
}

export function resolvePhotoPinCoords(pin, places = []) {
  if (!pin || typeof pin !== "object") return null;
  const own = parseCoordPair(pin.lat, pin.lng);
  if (own) return { lat: own.lat, lng: own.lng, enRoute: Boolean(pin.en_route) };
  const place = Array.isArray(places) ? places.find((p) => p && p.place_id === pin.place_id) : null;
  const pCoord = parseCoordPair(place?.lat, place?.lng);
  if (pCoord) return { lat: pCoord.lat, lng: pCoord.lng, enRoute: false };
  return null;
}

export function flyToPhotoPin(pin, app, state = null) {
  if (!pin || !app) return false;
  const coords = resolvePhotoPinCoords(pin, state?.places || []);
  if (!coords) return false;
  app.switchView?.("map");
  const flew =
    app.mapEngine?.cinematicFlyTo?.(coords.lat, coords.lng, 15.4, { duration: 1800 }) ||
    app.mapEngine?.flyTo?.(coords.lat, coords.lng, 15.4);
  const label = coords.enRoute
    ? `途中拍摄坐标 (${coords.lat.toFixed(4)}, ${coords.lng.toFixed(4)})`
    : String(pin.place_name || (state?.places || []).find((p) => p.place_id === pin.place_id)?.name || "拍摄地").replace(/\s*\([^)]*\)/g, "");
  app.ui?.toast?.(`已飞往${coords.enRoute ? "" : "拍摄地「"}${label}${coords.enRoute ? "" : "」"}`);
  return Boolean(flew !== false);
}

export const MapCompanionPhotoHydrator = Object.freeze({
  hydratePhotoPins,
  hydratePin,
  resolvePhotoSrc,
  resolvePhotoPinCoords,
  flyToPhotoPin,
  extractPhotoKey,
  isUnservableForeignArtifactRef,
  attachPhotoPinErrorFallback,
  clearPhotoHydratorCache,
});

if (typeof window !== "undefined") {
  window.MapCompanionPhotoHydrator = MapCompanionPhotoHydrator;
}
