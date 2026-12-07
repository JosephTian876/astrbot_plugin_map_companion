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

import { navigateToMemoryGalaxy } from "./ecosystem-bridge.js";
import { createImeGuard } from "./ime-guard.js";

const PHOTO_KEY_RE = /(?:^|\/)api\/photos\/image\/([a-zA-Z0-9._-]+)/i;
const FOREIGN_ARTIFACT_RE = /^\/?artifacts\/imgart_/i;

const _hydratedUrlCache = new Map();

export function clearPhotoHydratorCache() {
  _hydratedUrlCache.clear();
}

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

export function resolvePhotoSrc(pin, apiClientObj = null) {
  if (!pin || typeof pin !== "object") return "";
  const directData = String(pin.data_url || "").trim();
  if (directData) return directData;

  const pinId = String(pin.pin_id || pin.photo_id || "").trim();
  const photoKey = extractPhotoKey(pin);
  if (pinId && _hydratedUrlCache.has(pinId)) return _hydratedUrlCache.get(pinId);
  if (photoKey && _hydratedUrlCache.has(photoKey)) return _hydratedUrlCache.get(photoKey);

  const rawRef = String(pin.thumb_ref || pin.image_url || "").trim();
  if (!rawRef || isUnservableForeignArtifactRef(rawRef)) return "";
  if (rawRef.startsWith("data:") || rawRef.startsWith("blob:")) return rawRef;

  const isSandbox = Boolean(apiClientObj?.isDashboardHost);
  if (isSandbox) {
    return /^https?:\/\//i.test(rawRef) ? rawRef : "";
  }
  return rawRef;
}

function _cacheResolved(pin, dataUrl) {
  if (!dataUrl) return;
  const pinId = String(pin?.pin_id || pin?.photo_id || "").trim();
  const photoKey = extractPhotoKey(pin);
  if (pinId) _hydratedUrlCache.set(pinId, dataUrl);
  if (photoKey) _hydratedUrlCache.set(photoKey, dataUrl);
}

export async function hydratePhotoPins(apiClientObj, storeObj, { force = false, maxIndividual = 16, commit = true } = {}) {
  if (!apiClientObj || !storeObj?.state) return { hydrated: 0, total: 0 };
  const pins = Array.isArray(storeObj.state.photo_pins) ? storeObj.state.photo_pins : [];
  if (!pins.length) return { hydrated: 0, total: 0 };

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

  const dataById = new Map();
  const dataByKey = new Map();

  // 1. 优先通过一次 listUnifiedPhotos({ data: "1" }) 批量水合，极大节省沙盒桥接往返次数
  if (typeof apiClientObj.listUnifiedPhotos === "function") {
    try {
      const res = await apiClientObj.listUnifiedPhotos({
        data: "1",
        role_id: storeObj.state.world?.role_id,
        world_id: storeObj.state.world?.world_id,
      });
      const items = Array.isArray(res?.photos) ? res.photos : Array.isArray(res?.items) ? res.items : Array.isArray(res) ? res : [];
      for (const item of items) {
        const dUrl = String(item?.data_url || "").trim();
        if (!dUrl) continue;
        for (const id of [item.pin_id, item.photo_id]) {
          const cid = String(id || "").trim();
          if (cid) dataById.set(cid, dUrl);
        }
        const pk = extractPhotoKey(item);
        if (pk) dataByKey.set(pk, dUrl);
        if (item.cache_key) dataByKey.set(`art:${item.cache_key}`, dUrl);
      }
    } catch (_) {
      /* 批量接口失败时静默降级至单张拉取 */
    }
  }

  // 2. 对仍缺少 data_url 的照片钉按 photo_key / cache_key 逐个补齐
  let individualBudget = Math.max(0, Number(maxIndividual) || 0);
  for (const pin of targets) {
    const pinId = String(pin.pin_id || pin.photo_id || "").trim();
    const pk = extractPhotoKey(pin);
    const artKey = pin.cache_key ? `art:${pin.cache_key}` : "";
    if (
      (pinId && (dataById.has(pinId) || _hydratedUrlCache.has(pinId))) ||
      (pk && (dataByKey.has(pk) || _hydratedUrlCache.has(pk))) ||
      (artKey && dataByKey.has(artKey))
    ) {
      continue;
    }
    if (individualBudget <= 0) break;
    individualBudget -= 1;
    try {
      if (pk && typeof apiClientObj.getPhotoPinData === "function") {
        const res = await apiClientObj.getPhotoPinData(pk);
        if (res?.data_url) {
          dataByKey.set(pk, res.data_url);
          if (pinId) dataById.set(pinId, res.data_url);
        }
      } else if (pin.cache_key && typeof apiClientObj.getSceneArtData === "function") {
        const res = await apiClientObj.getSceneArtData(pin.cache_key);
        if (res?.data_url) {
          dataByKey.set(artKey, res.data_url);
          if (pinId) dataById.set(pinId, res.data_url);
        }
      }
    } catch (_) {
      /* 忽略单张缺失或过期文件 */
    }
  }

  // 3. 写回 store.state.photo_pins，让地图图钉、侧栏卡片与灯箱立即共享 data_url
  let hydrated = 0;
  const nextPins = pins.map((pin) => {
    if (!pin || typeof pin !== "object") return pin;
    const pinId = String(pin.pin_id || pin.photo_id || "").trim();
    const pk = extractPhotoKey(pin);
    const artKey = pin.cache_key ? `art:${pin.cache_key}` : "";
    const found =
      (pinId && dataById.get(pinId)) ||
      (pk && dataByKey.get(pk)) ||
      (artKey && dataByKey.get(artKey)) ||
      (pinId && _hydratedUrlCache.get(pinId)) ||
      (pk && _hydratedUrlCache.get(pk)) ||
      "";
    if (found && found !== pin.data_url) {
      _cacheResolved(pin, found);
      hydrated += 1;
      return { ...pin, data_url: found };
    }
    if (pin.data_url) _cacheResolved(pin, pin.data_url);
    return pin;
  });

  if (commit && hydrated > 0 && typeof storeObj.set === "function") {
    storeObj.set({ photo_pins: nextPins }, "photo_pins_hydrated");
  }
  return { hydrated, total: pins.length, photo_pins: hydrated > 0 ? nextPins : null };
}

export function attachPhotoPinErrorFallback(imgEl, wrapEl, pin, { apiClient = null } = {}) {
  if (!imgEl || !wrapEl) return;
  const showFallbackGlyph = () => {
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
  let retried = false;
  imgEl.addEventListener("error", async () => {
    const pk = extractPhotoKey(pin);
    if (!retried && pk && typeof apiClient?.getPhotoPinData === "function") {
      retried = true;
      try {
        const res = await apiClient.getPhotoPinData(pk);
        if (res?.data_url) {
          _cacheResolved(pin, res.data_url);
          imgEl.src = res.data_url;
          return;
        }
      } catch (_) {
        /* fall through to graceful glyph */
      }
    }
    showFallbackGlyph();
  });
}

export async function hydratePin(pin, apiClientObj = null) {
  if (!pin || typeof pin !== "object") return "";
  const resolved = resolvePhotoSrc(pin, apiClientObj);
  if (resolved) return resolved;
  const client = apiClientObj || (typeof window !== "undefined" ? window.__MC_API_CLIENT__ : null);
  const pk = extractPhotoKey(pin);
  try {
    if (pk && typeof client?.getPhotoPinData === "function") {
      const res = await client.getPhotoPinData(pk);
      if (res?.data_url) {
        _cacheResolved(pin, res.data_url);
        pin.data_url = res.data_url;
        return res.data_url;
      }
    } else if (pin.cache_key && typeof client?.getSceneArtData === "function") {
      const res = await client.getSceneArtData(pin.cache_key);
      if (res?.data_url) {
        _cacheResolved(pin, res.data_url);
        pin.data_url = res.data_url;
        return res.data_url;
      }
    }
  } catch (_) {
    /* 忽略单张过期或不可达资源，回退至优雅占位符 */
  }
  return "";
}

export function resolvePhotoPinCoords(pin, places = []) {
  if (!pin || typeof pin !== "object") return null;
  const rawLat = Number(pin.lat);
  const rawLng = Number(pin.lng);
  if (Number.isFinite(rawLat) && Number.isFinite(rawLng) && (rawLat !== 0 || rawLng !== 0)) {
    return { lat: rawLat, lng: rawLng, enRoute: Boolean(pin.en_route) };
  }
  const place = Array.isArray(places) ? places.find((p) => p && p.place_id === pin.place_id) : null;
  const pLat = Number(place?.lat);
  const pLng = Number(place?.lng);
  if (Number.isFinite(pLat) && Number.isFinite(pLng) && (pLat !== 0 || pLng !== 0)) {
    return { lat: pLat, lng: pLng, enRoute: false };
  }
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

export function attachPhotoLightboxActions(bodyEl, pin, { apiClient = null, store = null, app = null, onClose = null } = {}) {
  if (!bodyEl || !pin || typeof document === "undefined") return;
  const state = store?.state || app?.ui?.state || null;
  const coords = resolvePhotoPinCoords(pin, state?.places || []);
  const pinId = String(pin.pin_id || "").trim();
  const canMutate = Boolean(pinId && pin.source !== "album");

  const bar = document.createElement("div");
  bar.className = "mc-photo-lightbox-actions";
  bar.style.display = "flex";
  bar.style.flexWrap = "wrap";
  bar.style.alignItems = "center";
  bar.style.gap = "8px";
  bar.style.marginTop = "12px";

  if (coords && app) {
    const flyBtn = document.createElement("button");
    flyBtn.type = "button";
    flyBtn.className = "mc-btn mc-btn-sm mc-btn-primary";
    flyBtn.textContent = coords.enRoute ? "📍 飞往途中拍摄点" : "📍 飞往拍摄地点";
    flyBtn.addEventListener("click", () => {
      onClose?.();
      flyToPhotoPin(pin, app, state);
    });
    bar.appendChild(flyBtn);
  }

  if (canMutate && apiClient) {
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "mc-btn mc-btn-sm";
    editBtn.textContent = "✏️ 编辑说明";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "mc-btn mc-btn-sm mc-btn-ghost";
    delBtn.textContent = "🗑️ 删除";

    let editRow = null;
    editBtn.addEventListener("click", () => {
      if (editRow) {
        editRow.remove();
        editRow = null;
        return;
      }
      editRow = document.createElement("div");
      editRow.style.display = "flex";
      editRow.style.gap = "6px";
      editRow.style.width = "100%";
      editRow.style.marginTop = "6px";
      const input = document.createElement("input");
      input.type = "text";
      input.className = "mc-input";
      input.maxLength = 160;
      input.value = String(pin.caption || "");
      input.style.flex = "1";
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "mc-btn mc-btn-sm mc-btn-primary";
      saveBtn.textContent = "保存";
      saveBtn.addEventListener("click", async () => {
        const nextCaption = input.value.trim();
        if (!nextCaption) return;
        saveBtn.disabled = true;
        try {
          const res = await apiClient.post("photos/update", {
            pin_id: pinId,
            caption: nextCaption,
            role_id: state?.world?.role_id,
            world_id: state?.world?.world_id,
          });
          const updatedPin = res?.pin || { ...pin, caption: nextCaption };
          pin.caption = updatedPin.caption;
          const capEl = bodyEl.querySelector("p");
          if (capEl) capEl.textContent = `“${updatedPin.caption}”`;
          if (store?.state) {
            const nextPins = (store.state.photo_pins || []).map((p) =>
              p && p.pin_id === pinId ? { ...p, ...updatedPin } : p
            );
            const nextUnified = (store.state.unified_photos || []).map((u) =>
              u && (u.pin_id === pinId || u.photo_id === pinId) ? { ...u, caption: updatedPin.caption } : u
            );
            store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_updated");
          }
          editRow?.remove();
          editRow = null;
          app?.ui?.toast?.("照片说明已更新");
        } catch (err) {
          app?.ui?.toast?.(err?.message || "更新照片说明失败", "risk");
        } finally {
          saveBtn.disabled = false;
        }
      });
      editRow.appendChild(input);
      editRow.appendChild(saveBtn);
      bar.appendChild(editRow);
      const imeGuard = createImeGuard(input);
      input.addEventListener("keydown", (ev) => {
        if (imeGuard.isGuarded(ev)) return;
        if (ev.key === "Enter") {
          ev.preventDefault();
          saveBtn.click();
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          ev.stopPropagation();
          editRow?.remove();
          editRow = null;
        }
      });
      input.focus();
    });

    let confirmDelete = false;
    delBtn.addEventListener("click", async () => {
      if (!confirmDelete) {
        confirmDelete = true;
        delBtn.textContent = "确认删除？";
        return;
      }
      delBtn.disabled = true;
      try {
        await apiClient.post("photos/delete", {
          pin_id: pinId,
          role_id: state?.world?.role_id,
          world_id: state?.world?.world_id,
        });
        if (store?.state) {
          const nextPins = (store.state.photo_pins || []).filter((p) => p && p.pin_id !== pinId);
          const nextUnified = (store.state.unified_photos || []).filter(
            (u) => u && u.pin_id !== pinId && u.photo_id !== pinId
          );
          store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_deleted");
        }
        onClose?.();
        app?.ui?.toast?.("已删除该地点照片钉");
      } catch (err) {
        confirmDelete = false;
        delBtn.textContent = "🗑️ 删除";
        delBtn.disabled = false;
        app?.ui?.toast?.(err?.message || "删除照片钉失败", "risk");
      }
    });

    bar.appendChild(editBtn);
    bar.appendChild(delBtn);
  }

  const placeId = String(pin.place_id || "").trim();
  const placeName = String(
    pin.place_name || (state?.places || []).find((p) => p && p.place_id === placeId)?.name || ""
  ).trim();
  if (placeId || pin.memory_id) {
    const galaxyBtn = document.createElement("button");
    galaxyBtn.type = "button";
    galaxyBtn.id = "btn-photo-memory-galaxy";
    galaxyBtn.className = "mc-btn mc-btn-sm mc-btn-quiet";
    galaxyBtn.textContent = "✦ 在星图中查看";
    galaxyBtn.title = "在记忆星图中查看与此照片地点相连的记忆节点";
    galaxyBtn.addEventListener("click", () => {
      navigateToMemoryGalaxy(
        {
          geo_place_id: placeId,
          place_name: placeName,
          memory_id: String(pin.memory_id || "").trim(),
          world_id: String(state?.world?.world_id || "").trim(),
        },
        { onToast: (m, t, d) => app?.ui?.toast?.(m, t, d) }
      );
    });
    bar.appendChild(galaxyBtn);
  }

  if (bar.childElementCount > 0) {
    bodyEl.appendChild(bar);
  }
}

export const MapCompanionPhotoHydrator = Object.freeze({
  hydratePhotoPins,
  hydratePin,
  resolvePhotoSrc,
  resolvePhotoPinCoords,
  flyToPhotoPin,
  attachPhotoLightboxActions,
  extractPhotoKey,
  isUnservableForeignArtifactRef,
  attachPhotoPinErrorFallback,
  clearPhotoHydratorCache,
});

if (typeof window !== "undefined") {
  window.MapCompanionPhotoHydrator = MapCompanionPhotoHydrator;
}
