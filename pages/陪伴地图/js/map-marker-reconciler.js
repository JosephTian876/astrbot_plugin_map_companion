/**
 * 陪伴地图 · MapLibre 零闪烁原地 Diff 标记协调器 (map-marker-reconciler.js)
 * ----------------------------------------------------------------------------
 * - 彻底根治每次 6.5s 轮询 / SSE 局部推送时销毁并重建 mlRoleMarker / mlUserMarker /
 *   地标 / 城市 / 照片图钉引发的头像 <img> 闪白、外圈呼吸波纹动画重置归零问题。
 * - 按稳定主键（role / user / place_id / city / photo_id）持久化复用已挂载 DOM 与
 *   maplibregl.Marker：仅在坐标变化 > 1e-7 时调用 setLngLat，仅在文本/类名/图片源
 *   真正变更时最小化原地更新 DOM，其余轮询周期实现严格 0 DOM 变更、0 remove()！
 */

import { roleMonogram } from "./avatar-state.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { buildUnifiedCharacterPinElement } from "./map-controls-3d.js";
import { resolveUserFocusLatLng } from "./map-layer-prefs.js";
import { registerMapPhotoEntries } from "./map-marker-visibility.js";
export { resolveUserFocusLatLng };
import { attachUserTravelPill, formatUserTravelModePill } from "./map-cinematic-camera.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { attachPhotoPinErrorFallback, parseCoordPair, resolvePhotoSrc } from "./photo-pin-hydrator.js";
import { buildUserPinElement, updateUserPinElement } from "./user-avatar-controller.js";

const COORD_EPS = 1e-7;
const DEG2RAD = Math.PI / 180;
const PHOTO_STACK_CLUSTER_METERS = 25;
const PHOTO_ROLE_AVOID_METERS = 45;
const PHOTO_OFFSET_DEFAULT = [34, 14];
const PHOTO_OFFSET_AVOID_ROLE = [44, -4];
let _dismissedGpsHintKey = "";

function approxDistanceMeters(latA, lngA, latB, lngB) {
  const cosLat = Math.max(0.08, Math.cos(((latA + latB) * 0.5) * DEG2RAD));
  return Math.hypot((latA - latB) * 111320, (lngA - lngB) * 111320 * cosLat);
}

/**
 * Apple Photos 风格同地标/近邻坐标 (<25m) 照片聚合：
 * - 每个地点严格产出 1 枚相片栈（彻底消除 42 重 DOM 阴影叠罗汉导致的 Skia 8-bit 彩虹鬼影与 GPU 浪费）；
 * - 按拍摄时间倒序取最新封面；自动检测与角色坐标重合时外扩偏移 [44, -4] 避开头像绿点。
 */
export function clusterPhotoPinsByLocation(
  photoPins = [],
  unifiedPhotos = [],
  placeMap = new Map(),
  { maxMeters = PHOTO_STACK_CLUSTER_METERS, rolePos = null, resolveSrc = null, target = null } = {}
) {
  const srcFn = typeof resolveSrc === "function" ? resolveSrc : (pin) => resolvePhotoSrc(pin, apiClient);
  const byId = new Map();
  const rawOrder = [];
  const pushRaw = (pin) => {
    if (!pin || typeof pin !== "object") return;
    if (target) {
      if (pin.scope && target.scope && pin.scope !== target.scope) return;
      if (pin.role_id && target.role_id && pin.role_id !== target.role_id) return;
      if (pin.world_id && target.world_id && pin.world_id !== target.world_id) return;
    }
    if (!(pin.data_url || pin.thumb_ref || pin.image_url)) return;
    const id = String(pin.pin_id || pin.photo_id || "").trim();
    if (id) {
      const prev = byId.get(id);
      if (prev) {
        if (!prev.data_url && pin.data_url) byId.set(id, { ...prev, ...pin });
        return;
      }
      byId.set(id, pin);
      rawOrder.push(id);
    } else {
      rawOrder.push(pin);
    }
  };
  for (const pin of Array.isArray(photoPins) ? photoPins : []) pushRaw(pin);
  for (const up of Array.isArray(unifiedPhotos) ? unifiedPhotos : []) pushRaw(up);

  const clusters = [];
  const byPlaceId = new Map();
  const roleCoord = parseCoordPair(rolePos?.lat, rolePos?.lng);
  const hasRole = Boolean(roleCoord);
  const rLat = roleCoord?.lat ?? NaN;
  const rLng = roleCoord?.lng ?? NaN;
  const rolePlaceId = String(rolePos?.placeId || "").trim();

  for (const token of rawOrder) {
    const pin = typeof token === "string" ? byId.get(token) : token;
    if (!pin) continue;
    const placeId = String(pin.place_id || "").trim();
    const place = placeId && placeMap?.get ? placeMap.get(placeId) : null;
    const ownCoord = parseCoordPair(pin.lat, pin.lng);
    const placeCoord = parseCoordPair(place?.lat, place?.lng);
    const coord = ownCoord || placeCoord;
    if (!coord) continue;
    const pLat = coord.lat;
    const pLng = coord.lng;
    const src = srcFn(pin);
    if (!src) continue;

    // 途中拍摄或自带显著偏离地标的坐标按真实拍摄点聚合，绝不强并入远方同名地点
    const isFarFromPlace = Boolean(ownCoord && placeCoord && approxDistanceMeters(ownCoord.lat, ownCoord.lng, placeCoord.lat, placeCoord.lng) > maxMeters);
    const useCoordCluster = Boolean(pin.en_route || isFarFromPlace);

    let targetCluster = !useCoordCluster && placeId ? byPlaceId.get(placeId) : null;
    if (targetCluster && approxDistanceMeters(targetCluster.lat, targetCluster.lng, pLat, pLng) > maxMeters) {
      targetCluster = null;
    }
    if (!targetCluster) {
      for (const c of clusters) {
        if (approxDistanceMeters(c.lat, c.lng, pLat, pLng) <= maxMeters) {
          targetCluster = c;
          break;
        }
      }
    }
    const item = { pin, src, ts: String(pin.created_at || pin.taken_at || ""), idx: clusters.length };
    if (targetCluster) {
      targetCluster._items.push(item);
      if (!useCoordCluster && !targetCluster.placeId && placeId) {
        targetCluster.placeId = placeId;
        byPlaceId.set(placeId, targetCluster);
      }
      if (!targetCluster.placeName && (place?.name || pin.place_name)) {
        targetCluster.placeName = String(place?.name || pin.place_name || "").replace(/\s*\([^)]*\)/g, "").trim();
      }
    } else {
      const placeName = String(place?.name || pin.place_name || "").replace(/\s*\([^)]*\)/g, "").trim();
      const key = !useCoordCluster && placeId ? `place:${placeId}` : `coord:${pLat.toFixed(4)},${pLng.toFixed(4)}`;
      const c = { key, placeId: useCoordCluster ? "" : placeId, placeName, lat: pLat, lng: pLng, _items: [item] };
      clusters.push(c);
      if (!useCoordCluster && placeId && !byPlaceId.has(placeId)) byPlaceId.set(placeId, c);
    }
  }

  return clusters.map((c) => {
    c._items.sort((a, b) => (b.ts !== a.ts ? b.ts.localeCompare(a.ts) : 0));
    const coverEntry = c._items[0];
    const items = c._items.map((x) => x.pin);
    const count = items.length;
    const overlapsRole = Boolean(
      (rolePlaceId && c.placeId && c.placeId === rolePlaceId) ||
        (hasRole && approxDistanceMeters(c.lat, c.lng, rLat, rLng) <= PHOTO_ROLE_AVOID_METERS)
    );
    const baseLabel = c.placeName || coverEntry.pin.caption || "地点照片";
    const title = count > 1 ? `${baseLabel} · 共 ${count} 张照片（点击浏览）` : (coverEntry.pin.caption || "查看地点照片");
    return {
      key: c.key,
      placeId: c.placeId,
      placeName: c.placeName,
      lat: c.lat,
      lng: c.lng,
      cover: coverEntry.pin,
      items,
      count,
      src: coverEntry.src,
      title,
      overlapsRole,
      offset: overlapsRole ? [...PHOTO_OFFSET_AVOID_ROLE] : [...PHOTO_OFFSET_DEFAULT],
    };
  });
}

export function closePhotoStackGallery({ restoreFocus = false } = {}) {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
  const sheet = document.getElementById("mc-photo-stack-sheet");
  if (!sheet) return;
  const opener = restoreFocus ? sheet._mcOpener : null;
  try { sheet._mcCleanup?.(); } catch (_) {}
  sheet.remove?.();
  if (opener && opener.isConnected && typeof opener.focus === "function") {
    try { opener.focus({ preventScroll: true }); } catch (_) {}
  }
}

export function openPhotoStackGallery(cluster, { onOpenPhoto = null, hostEl = null, map = null, worldId = "" } = {}) {
  if (!cluster || !Array.isArray(cluster.items) || !cluster.items.length) return null;
  if (cluster.items.length === 1 || typeof document === "undefined") {
    onOpenPhoto?.(cluster.cover || cluster.items[0]);
    return null;
  }
  const host =
    hostEl ||
    (typeof document.getElementById === "function" ? document.getElementById("map-layer-world") : null) ||
    document.body;
  if (!host || typeof document.createElement !== "function") {
    onOpenPhoto?.(cluster.cover || cluster.items[0]);
    return null;
  }

  const opener = document.activeElement || null;
  closePhotoStackGallery();
  const sheet = document.createElement("div");
  sheet.id = "mc-photo-stack-sheet";
  sheet.className = "mc-photo-stack-sheet";
  sheet.setAttribute("role", "dialog");
  sheet.setAttribute("aria-label", `${cluster.placeName || "地点"}相片集`);
  sheet._mcOpener = opener;
  if (sheet.dataset) {
    sheet.dataset.stackKey = String(cluster.key || "");
    sheet.dataset.worldId = String(worldId || "");
    sheet.dataset.itemSig = cluster.items.map((x) => x?.pin_id || x?.photo_id || "").join(",");
  }

  const dismiss = (restoreFocus = true) => {
    try { sheet._mcCleanup?.(); } catch (_) {}
    sheet.remove?.();
    if (restoreFocus && opener && opener.isConnected && typeof opener.focus === "function") {
      try { opener.focus({ preventScroll: true }); } catch (_) {}
    }
  };
  const onKeyDown = (ev) => {
    if (ev?.key === "Escape") dismiss(true);
  };
  const onOutsidePointer = (ev) => {
    const tgt = ev?.target;
    if (!tgt || tgt === sheet || sheet.contains?.(tgt)) return;
    dismiss(false);
  };
  const onMapMove = () => dismiss(false);
  if (typeof window !== "undefined") window.addEventListener?.("keydown", onKeyDown);
  document.addEventListener?.("pointerdown", onOutsidePointer, true);
  map?.on?.("movestart", onMapMove);
  sheet._mcCleanup = () => {
    if (typeof window !== "undefined") window.removeEventListener?.("keydown", onKeyDown);
    document.removeEventListener?.("pointerdown", onOutsidePointer, true);
    map?.off?.("movestart", onMapMove);
    sheet._mcCleanup = null;
  };

  const head = document.createElement("div");
  head.className = "mc-photo-stack-head";
  const titleEl = document.createElement("strong");
  titleEl.className = "mc-photo-stack-title";
  titleEl.textContent = `${cluster.placeName || "地点留影"} · ${cluster.items.length} 张`;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "mc-photo-stack-close";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "关闭地点相片集");
  closeBtn.addEventListener("click", (ev) => { ev.stopPropagation(); dismiss(true); });
  head.append(titleEl, closeBtn);

  const grid = document.createElement("div");
  grid.className = "mc-photo-stack-grid";
  const PAGE_SIZE = 60;
  let rendered = 0;
  let moreBtn = null;
  const appendBatch = () => {
    const slice = cluster.items.slice(rendered, rendered + PAGE_SIZE);
    rendered += slice.length;
    for (const item of slice) {
      const src = resolvePhotoSrc(item, apiClient);
      if (!src) continue;
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "mc-photo-stack-tile";
      tile.title = item.caption || cluster.placeName || "查看照片";
      const img = document.createElement("img");
      img.className = "mc-photo-stack-tile-img";
      img.loading = "lazy";
      img.decoding = "async";
      img.alt = item.caption || "地点照片";
      img.src = src;
      tile.appendChild(img);
      tile.addEventListener("click", (ev) => {
        ev.stopPropagation();
        dismiss(false);
        onOpenPhoto?.(item);
      });
      grid.appendChild(tile);
    }
    const remaining = cluster.items.length - rendered;
    if (remaining > 0) {
      if (!moreBtn) {
        moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "mc-btn mc-btn-sm mc-photo-stack-more";
        moreBtn.addEventListener("click", (ev) => { ev.stopPropagation(); appendBatch(); });
        sheet.appendChild(moreBtn);
      }
      moreBtn.textContent = `加载更多（剩余 ${remaining} 张）`;
    } else if (moreBtn) {
      moreBtn.remove?.();
      moreBtn = null;
    }
  };
  sheet.append(head, grid);
  appendBatch();
  host.appendChild(sheet);
  return sheet;
}

export { formatStaleAgeShort } from "./map-layer-prefs.js";

export function resolveUserMarkerDisplayState(state, snap) {
  return resolveUserFocusLatLng(state, snap);
}

function attachUserGpsStatusPill(userEl, statusText, tier) {
  if (!userEl) return;
  const existing = userEl.querySelector?.(".mc-user-gps-pill") || null;
  if (!statusText || tier === "fresh") {
    existing?.remove?.();
    return;
  }
  if (existing) {
    if (existing.textContent !== statusText) existing.textContent = statusText;
    existing.classList?.toggle?.("is-stale", tier === "stale_recent");
    existing.classList?.toggle?.("is-offline", tier !== "stale_recent");
    return;
  }
  if (typeof document === "undefined") return;
  const pill = document.createElement("span");
  pill.className = `mc-user-gps-pill ${tier === "stale_recent" ? "is-stale" : "is-offline"}`;
  pill.textContent = statusText;
  userEl.appendChild?.(pill);
}

export function closeUserGpsReconnectPopover() {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
  document.getElementById("mc-user-gps-popover")?.remove?.();
}

export function openUserGpsReconnectPopover(displayState, { hostEl = null } = {}) {
  if (typeof document === "undefined" || !displayState) return null;
  const container =
    hostEl ||
    (typeof document.getElementById === "function" ? document.getElementById("map-layer-world") : null) ||
    document.body;
  if (!container) return null;

  const existing = typeof document.getElementById === "function" ? document.getElementById("mc-user-gps-popover") : null;
  if (existing) {
    existing.remove?.();
    return null;
  }

  const pop = document.createElement("div");
  pop.id = "mc-user-gps-popover";
  pop.className = "mc-gps-help-popover";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", "手机实时定位重连指引");

  const badgeText = displayState.tier === "stale_recent" ? "缓存定位" : "常驻城市";
  const head = document.createElement("div");
  head.className = "mc-gps-pop-head";
  const title = document.createElement("strong");
  title.className = "mc-gps-pop-title";
  title.textContent = `📱 ${displayState.statusPill || "手机定位暂未刷新"}`;
  const badge = document.createElement("span");
  badge.className = `mc-badge ${displayState.tier === "stale_recent" ? "mc-badge-warn" : ""}`;
  badge.textContent = badgeText;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "mc-gps-pop-close";
  closeBtn.textContent = "✕";
  closeBtn.setAttribute("aria-label", "关闭定位重连说明");
  closeBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    pop.remove();
  });
  head.append(title, badge, closeBtn);

  const summary = document.createElement("p");
  summary.className = "mc-gps-pop-summary";
  summary.textContent = displayState.staleHint || "当前正在显示最近保存的位置坐标。";

  const steps = document.createElement("ol");
  steps.className = "mc-gps-pop-steps";
  for (const txt of [
    "确认手机端与电脑已连接同一个 Tailscale 组网，且伴侣服务在线。",
    "打开手机伴侣 App，点击「立即上报定位」按钮主动刷新坐标。",
    "若暂时无需实时定位，可在顶部「⚙️ 设置 → 你所在的城市」微调离线常驻城市。",
  ]) {
    const li = document.createElement("li");
    li.textContent = txt;
    steps.appendChild(li);
  }

  const actions = document.createElement("div");
  actions.className = "mc-gps-pop-actions";
  const settingsBtn = document.createElement("button");
  settingsBtn.type = "button";
  settingsBtn.className = "mc-btn mc-btn-sm";
  settingsBtn.textContent = "⚙️ 常驻城市设置";
  settingsBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    pop.remove();
    document.getElementById?.("btn-open-settings")?.click?.();
  });
  const okBtn = document.createElement("button");
  okBtn.type = "button";
  okBtn.className = "mc-btn mc-btn-primary mc-btn-sm";
  okBtn.textContent = "我知道了";
  okBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    pop.remove();
  });
  actions.append(settingsBtn, okBtn);

  pop.append(head, summary, steps, actions);
  container.appendChild(pop);
  return pop;
}

export function syncGpsCanvasStatusPill(displayState, { hostEl = null } = {}) {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return null;
  const host = hostEl || document.getElementById("map-layer-world");
  if (!host) return null;
  let pill = document.getElementById("ge-gps-status-pill");
  if (!displayState || !displayState.showCanvasHint || displayState.tier === "static_home") {
    if (pill) {
      pill.hidden = true;
      pill._mcGpsState = null;
    }
    if (displayState?.tier === "fresh") _dismissedGpsHintKey = "";
    return null;
  }
  if (_dismissedGpsHintKey && _dismissedGpsHintKey === displayState.statusKey) {
    if (pill) pill.hidden = true;
    return pill;
  }
  if (!pill) {
    pill = document.createElement("div");
    pill.id = "ge-gps-status-pill";
    pill.className = "mc-ge-gps-status-pill";
    pill.setAttribute("role", "status");

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "mc-ge-gps-status-main";
    openBtn.id = "btn-ge-gps-status-help";
    openBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (pill._mcGpsState?.tier === "unconfigured") {
        document.getElementById?.("btn-open-settings")?.click?.();
        return;
      }
      openUserGpsReconnectPopover(pill._mcGpsState, { hostEl: host });
    });

    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "mc-ge-gps-status-dismiss";
    dismissBtn.id = "btn-ge-gps-status-dismiss";
    dismissBtn.textContent = "✕";
    dismissBtn.setAttribute("aria-label", "暂不提示定位状态");
    dismissBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      _dismissedGpsHintKey = String(pill._mcGpsState?.statusKey || "dismissed");
      pill.hidden = true;
      closeUserGpsReconnectPopover();
    });

    pill.append(openBtn, dismissBtn);
    host.appendChild(pill);
  }
  pill._mcGpsState = displayState;
  pill.hidden = false;
  pill.classList.toggle("is-stale", displayState.tier === "stale_recent");
  pill.classList.toggle("is-offline", displayState.tier !== "stale_recent");
  const mainBtn = pill.querySelector("#btn-ge-gps-status-help");
  const cityText = displayState.label ? `（${displayState.label}）` : "";
  const nextLabel =
    displayState.tier === "unconfigured"
      ? "📍 未设置常驻城市 · 去设置定位你的城市"
      : displayState.tier === "stale_recent"
      ? `📱 ${displayState.statusPill} · 重连说明`
      : displayState.tier === "revoked"
      ? `📱 手机定位已暂停 · 常驻城市${cityText} · 说明`
      : `📱 手机定位未开启 · 常驻城市${cityText} · 说明`;
  if (mainBtn) {
    const compact = displayState.tier === "unconfigured" ? "设置常驻城市"
      : displayState.tier === "stale_recent" ? "定位未更新"
      : displayState.tier === "revoked" ? "定位已暂停" : "定位未开启";
    const label = document.documentElement?.classList?.contains("mc-mobile-ui") ? compact : nextLabel;
    if (mainBtn.textContent !== label) mainBtn.textContent = label;
    mainBtn.title = nextLabel;
    mainBtn.setAttribute("aria-label", nextLabel);
  }
  return pill;
}

export function resetDismissedGpsHint() {
  _dismissedGpsHintKey = "";
}

export function coordsChanged(aLat, aLng, bLat, bLng) {
  if (!Number.isFinite(aLat) || !Number.isFinite(aLng)) return true;
  if (!Number.isFinite(bLat) || !Number.isFinite(bLng)) return true;
  return Math.abs(aLat - bLat) > COORD_EPS || Math.abs(aLng - bLng) > COORD_EPS;
}

function isPlaceUndiscovered(place, world, showFog = true) {
  if (!showFog || !place) return false;
  if (world?.fog_enabled === false) return false;
  return place.fog_state !== "visited";
}

/**
 * 原地增量同步已挂载角色图钉 DOM（零节点重建、零 <img> 闪烁、零呼吸圈动画重置）。
 */
export function updateUnifiedCharacterPinElement(
  root,
  { roleName = "你的伙伴", placeName = "", avatarSrc = "", coPresent = false, isTransit = false, transitMode = "", onClick = null } = {}
) {
  if (!root) return root;
  root._mcOnClick = typeof onClick === "function" ? onClick : null;

  const shortPlace = String(placeName || "").replace(/\s*\([^)]*\)/g, "").trim();
  const mono = roleMonogram(roleName);
  const nextTitle = `${roleName}${shortPlace ? ` · ${shortPlace}` : ""}`;

  if (root.classList) {
    const hasCo = Boolean(root.classList.contains?.("is-copresent"));
    if (hasCo !== Boolean(coPresent)) root.classList.toggle("is-copresent", Boolean(coPresent));
    const hasTr = Boolean(root.classList.contains?.("is-transit"));
    if (hasTr !== Boolean(isTransit)) root.classList.toggle("is-transit", Boolean(isTransit));
  }
  if (root.title !== nextTitle) root.title = nextTitle;

  const avatarWrap = root.querySelector?.(".mc-role-pin-avatar") || null;
  const existingPill = root.querySelector?.(".mc-role-pin-pill") || null;
  const nextPillText = shortPlace ? (isTransit ? `${resolveTransitModeMeta(transitMode).icon} ${shortPlace}` : shortPlace) : "";
  if (nextPillText) {
    if (existingPill) {
      if (existingPill.textContent !== nextPillText) existingPill.textContent = nextPillText;
    } else if (typeof document !== "undefined") {
      const pill = document.createElement("div");
      pill.className = "mc-role-pin-pill";
      pill.textContent = nextPillText;
      if (avatarWrap && typeof root.insertBefore === "function") root.insertBefore(pill, avatarWrap);
      else root.appendChild?.(pill);
    }
  } else if (existingPill) {
    existingPill.remove?.();
  }

  if (avatarWrap) {
    const cleanSrc = String(avatarSrc || "").trim();
    const avatarSig = cleanSrc ? `img|${cleanSrc}` : `mono|${mono}`;
    if (cleanSrc && avatarWrap.dataset?.avatarSig === avatarSig) {
      const img = avatarWrap.querySelector?.("img.mc-avatar-img");
      if (img && img.alt !== roleName) img.alt = roleName;
      const fallback = avatarWrap.querySelector?.(".mc-role-pin-mono");
      if (fallback && fallback.textContent !== mono) fallback.textContent = mono;
    }
    if (avatarWrap.dataset?.avatarSig !== avatarSig) {
      if (avatarWrap.dataset) avatarWrap.dataset.avatarSig = avatarSig;
      const dot = avatarWrap.querySelector?.(".mc-role-pin-dot") || null;
      const prevImg = avatarWrap.querySelector?.("img.mc-avatar-img") || null;
      const prevMono = avatarWrap.querySelector?.(".mc-role-pin-mono") || null;
      if (cleanSrc) {
        prevMono?.remove?.();
        if (prevImg) {
          if (prevImg.alt !== roleName) prevImg.alt = roleName;
          if (prevImg.getAttribute?.("src") !== cleanSrc && prevImg.src !== cleanSrc) {
            prevImg.src = cleanSrc;
          }
          if (prevImg.complete && prevImg.naturalWidth > 0) prevImg.classList?.add?.("is-loaded");
        } else if (typeof document !== "undefined") {
          const img = document.createElement("img");
          img.className = "mc-avatar-img";
          img.alt = roleName;
          img.decoding = "async";
          img.addEventListener("load", () => img.classList?.add?.("is-loaded"));
          img.addEventListener("error", () => {
            if (img.parentNode !== avatarWrap) return;
            img.remove?.();
            if (!avatarWrap.querySelector?.(".mc-role-pin-mono")) {
              const span = document.createElement("span");
              span.className = "mc-role-pin-mono";
              span.textContent = roleMonogram(img.alt);
              if (dot && typeof avatarWrap.insertBefore === "function") avatarWrap.insertBefore(span, dot);
              else avatarWrap.appendChild?.(span);
            }
          });
          img.src = cleanSrc;
          if (img.complete && img.naturalWidth > 0) img.classList?.add?.("is-loaded");
          if (dot && typeof avatarWrap.insertBefore === "function") avatarWrap.insertBefore(img, dot);
          else avatarWrap.appendChild?.(img);
        }
      } else {
        prevImg?.remove?.();
        if (prevMono) {
          if (prevMono.textContent !== mono) prevMono.textContent = mono;
        } else if (typeof document !== "undefined") {
          const span = document.createElement("span");
          span.className = "mc-role-pin-mono";
          span.textContent = mono;
          if (dot && typeof avatarWrap.insertBefore === "function") avatarWrap.insertBefore(span, dot);
          else avatarWrap.appendChild?.(span);
        }
      }
    }
  }
  return root;
}

/**
 * 持久化协调伙伴角色定位图钉（mlRoleMarker）：同地图实例原地复用 DOM 与 Marker。
 */
export function reconcileRoleMarker(mgr, map, { snap, rolePos, placeMap, avatarSrc, onSelectPlace } = {}) {
  if (!map || typeof window === "undefined" || !window.maplibregl) return null;
  if (!snap || !rolePos) {
    if (mgr.mlRoleMarker) {
      try { mgr.mlRoleMarker.remove(); } catch (_) {}
      mgr.mlRoleMarker = null;
    }
    mgr._mlRoleMeta = null;
    return null;
  }

  const { lat: rLat, lng: rLng, isTransit } = rolePos;
  const curPlace = placeMap?.get?.(snap.place_id);
  const roleName = snap.role_name || "你的伙伴";
  const transitMode = snap.transit?.active_leg_mode || snap.transit?.mode || "";
  const placeName = isTransit
    ? (snap.transit?.journey_progress_label || `前往 ${snap.transit?.to_place_name || ""}`)
    : snap.place_name || "";
  const coPresent = Boolean(snap.co_present);
  const onClick = () => { if (curPlace) onSelectPlace?.(curPlace); };

  if (mgr.mlRoleMarker && mgr._mlRoleMeta?.map === map) {
    updateUnifiedCharacterPinElement(mgr._mlRoleMeta.el, {
      roleName, placeName, avatarSrc, coPresent, isTransit, transitMode, onClick,
    });
    if (coordsChanged(mgr._mlRoleMeta.lat, mgr._mlRoleMeta.lng, rLat, rLng)) {
      mgr.mlRoleMarker.setLngLat([rLng, rLat]);
      mgr._mlRoleMeta.lat = rLat;
      mgr._mlRoleMeta.lng = rLng;
    }
    return mgr.mlRoleMarker;
  }

  if (mgr.mlRoleMarker) {
    try { mgr.mlRoleMarker.remove(); } catch (_) {}
    mgr.mlRoleMarker = null;
  }
  const roleEl = buildUnifiedCharacterPinElement({
    roleName, placeName, avatarSrc, coPresent, isTransit, transitMode, onClick,
  });
  const marker = new window.maplibregl.Marker({ element: roleEl, anchor: "bottom" }).setLngLat([rLng, rLat]).addTo(map);
  mgr.mlRoleMarker = marker;
  mgr._mlRoleMeta = { map, el: roleEl, lat: rLat, lng: rLng };
  return marker;
}

/**
 * 持久化协调主人定位图钉（mlUserMarker）：同地图实例原地复用 DOM 与 Marker。
 * 手机定位离线/过期时绝不移除用户头像，平滑回退至 stale_recent 或 user_home 并附带清晰重连指引。
 */
export function reconcileUserMarker(mgr, map, { state, snap, markerClass = "mc-ml-user-marker", onFlyTo } = {}) {
  if (!map || typeof window === "undefined" || !window.maplibregl) return null;
  const resolved = resolveUserMarkerDisplayState(state, snap);
  const isPrivateUnconfigured =
    !resolved &&
    state &&
    state.scope !== "group" &&
    state.scope_kind !== "group" &&
    (state.user_home?.city_configured === false ||
      (!state.config?.user_home_city && !state.user_home?.city && !state.user_live_context?.location?.available));
  syncGpsCanvasStatusPill(
    resolved ||
      (isPrivateUnconfigured
        ? {
            tier: "unconfigured",
            showCanvasHint: true,
            statusPill: "未设置常驻城市",
            staleHint: "尚未配置常驻城市或开启手机实时定位，点此前往「设置」选择你的城市。",
            statusKey: "unconfigured_home",
            label: "",
          }
        : null)
  );

  if (!resolved) {
    closeUserGpsReconnectPopover();
    if (mgr.mlUserMarker) {
      if (mgr._mlUserMeta?.el) mgr._mlUserMeta.el._mcOnClick = null;
      try { mgr.mlUserMarker.remove(); } catch (_) {}
      mgr.mlUserMarker = null;
    }
    mgr._mlUserMeta = null;
    return null;
  }

  const isFresh = resolved.tier === "fresh";
  const isStale = resolved.tier === "stale_recent";
  const isOffline = !isFresh && !isStale;
  const travelPill = isFresh ? formatUserTravelModePill(state) : "";
  const avatarSrc = state?.resolvedUserAvatarSrc || "";
  const mode = state?.config?.user_avatar_mode || state?.user_avatar?.mode || "auto_qq";
  const prefixTitle = isFresh
    ? `我的实时位置 · ${resolved.label}`
    : `${resolved.statusPill} · ${resolved.label}`;
  const title = `${prefixTitle}${travelPill ? ` · ${travelPill}` : ""}${Number.isFinite(resolved.accuracyM) ? ` (±${Math.round(resolved.accuracyM)}m)` : ""}`;
  const uLat = resolved.lat;
  const uLng = resolved.lng;
  const onClick = () => {
    onFlyTo?.(uLat, uLng, resolved.zoom);
    if (!isFresh) openUserGpsReconnectPopover(resolved);
  };

  if (mgr.mlUserMarker && mgr._mlUserMeta?.map === map) {
    const userEl = mgr._mlUserMeta.el;
    userEl._mcOnClick = onClick;
    userEl.classList?.toggle?.("is-stale", isStale);
    userEl.classList?.toggle?.("is-offline", isOffline);
    if (userEl.title !== title) {
      userEl.title = title;
      userEl.setAttribute?.("aria-label", title);
    }
    updateUserPinElement(userEl, { avatarSrc, mode });
    attachUserTravelPill(userEl, travelPill);
    attachUserGpsStatusPill(userEl, resolved.statusPill, resolved.tier);
    if (coordsChanged(mgr._mlUserMeta.lat, mgr._mlUserMeta.lng, uLat, uLng)) {
      mgr.mlUserMarker.setLngLat([uLng, uLat]);
      mgr._mlUserMeta.lat = uLat;
      mgr._mlUserMeta.lng = uLng;
    }
    return mgr.mlUserMarker;
  }

  if (mgr.mlUserMarker) {
    try { mgr.mlUserMarker.remove(); } catch (_) {}
    mgr.mlUserMarker = null;
  }
  const userEl = buildUserPinElement({ avatarSrc, mode, title, onClick });
  userEl.classList?.add?.(markerClass);
  userEl.classList?.toggle?.("is-stale", isStale);
  userEl.classList?.toggle?.("is-offline", isOffline);
  attachUserTravelPill(userEl, travelPill);
  attachUserGpsStatusPill(userEl, resolved.statusPill, resolved.tier);
  const marker = new window.maplibregl.Marker({ element: userEl, anchor: "center" }).setLngLat([uLng, uLat]).addTo(map);
  mgr.mlUserMarker = marker;
  mgr._mlUserMeta = { map, el: userEl, lat: uLat, lng: uLng };
  return marker;
}

/**
 * 按稳定主键原地协调地标图钉、城市胶囊与照片图钉（0 闪烁复用未变更 DOM）。
 */
export function reconcilePlaceCityAndPhotoMarkers(
  map,
  state,
  placeMap,
  prev = {},
  { onEnterIndoor, onSelectPlace, onFlyTo, onOpenPhoto, onMovePlace } = {}
) {
  const sameMap = prev?.map === map;
  const prevLandmarks = new Map();
  const prevCities = new Map();
  const prevPhotos = new Map();

  for (const item of prev?.landmarkEntries || []) {
    if (sameMap && item?.key) prevLandmarks.set(item.key, item);
    else { try { item?.marker?.remove?.(); } catch (_) {} }
  }
  for (const item of prev?.cityEntries || []) {
    if (sameMap && item?.key) prevCities.set(item.key, item);
    else { try { item?.marker?.remove?.(); } catch (_) {} }
  }
  for (const item of prev?.photoEntries || []) {
    if (sameMap && item?.key) prevPhotos.set(item.key, item);
    else { try { item?.marker?.remove?.(); } catch (_) {} }
  }

  const landmarkEntries = [];
  const cityEntries = [];
  const photoEntries = [];
  const photoMarkers = [];
  if (!map || typeof window === "undefined" || !window.maplibregl) {
    for (const item of prevLandmarks.values()) { try { item.marker.remove(); } catch (_) {} }
    for (const item of prevCities.values()) { try { item.marker.remove(); } catch (_) {} }
    for (const item of prevPhotos.values()) { try { item.marker.remove(); } catch (_) {} }
    return { map, landmarkEntries, cityEntries, photoEntries, photoMarkers };
  }

  const places = state?.places || [];
  const snap = state?.scene_snapshot;
  const currentId = snap?.place_id;
  const isEditMode = Boolean(state?.workshopEditMode);
  const DEG = Math.PI / 180;
  const cityBuckets = new Map();
  const findOrCreateCityBucket = (cityKey, lat, lng) => {
    let list = cityBuckets.get(cityKey);
    if (!list) { list = []; cityBuckets.set(cityKey, list); }
    for (const b of list) {
      const dLat = Math.abs(lat - b.anchorLat);
      let dLng = Math.abs(lng - b.anchorLng);
      if (dLng > 180) dLng = 360 - dLng;
      // 同名但相距 >250km 的异地城市拆为独立胶囊，绝不合出海洋中点
      if (dLat <= 2.3 && dLng * Math.cos(lat * DEG) <= 2.5) return b;
    }
    const idx = list.length;
    const b = {
      key: idx === 0 ? cityKey : `${cityKey}#${idx}`,
      city: cityKey,
      anchorLat: lat,
      anchorLng: lng,
      latSum: 0,
      sinLng: 0,
      cosLng: 0,
      count: 0,
      hasRole: false,
      places: [],
    };
    list.push(b);
    return b;
  };

  for (const place of places) {
    if (!Number.isFinite(place.lat) || !Number.isFinite(place.lng)) continue;
    const cityKey = String(place.city || place.region_name || place.name).trim();
    const b = findOrCreateCityBucket(cityKey, place.lat, place.lng);
    b.latSum += place.lat;
    b.sinLng += Math.sin(place.lng * DEG);
    b.cosLng += Math.cos(place.lng * DEG);
    b.count += 1;
    b.places.push(place);
    if (place.place_id === currentId) b.hasRole = true;
    if (place.place_id === currentId && !snap?.transit && !isEditMode) continue;

    const key = String(place.place_id || `${place.name}|${place.lat}|${place.lng}`);
    const isFog = isPlaceUndiscovered(place, state?.world, state?.showFog !== false);
    const isHome = Boolean(place.indoor_space_id || place.kind === "home");
    const wishSt = state?.scope === "group" ? "" : (place.wishlist_status || ((place.tags || []).includes("wishlist:visited") ? "visited" : ((place.tags || []).includes("wishlist:want") || place.kind === "wishlist") ? "want" : ""));
    const nextClass = `mc-ml-pin${isFog ? " is-fog" : ""}${isHome ? " is-home" : ""}${wishSt === "want" ? " is-wishlist-want" : wishSt === "visited" ? " is-wishlist-visited" : ""}${isEditMode ? " is-draggable" : ""}`;
    const shortName = String(place.name || "").replace(/\s*\([^)]*\)/g, "");
    const nextText = wishSt === "want" ? `♡ ${shortName}` : wishSt === "visited" ? `✓ ${shortName}` : isHome ? `居所 · ${shortName}` : isFog ? `未访 · ${shortName}` : shortName;
    const nextTitle = isEditMode ? `拖动调整「${shortName}」位置` : String(place.name || shortName);

    const reused = prevLandmarks.get(key);
    if (reused) {
      prevLandmarks.delete(key);
      reused.place = place;
      reused.stateRef = state;
      reused.onMovePlace = onMovePlace;
      reused.el?.classList?.toggle?.("is-draggable", isEditMode);
      if (reused.pinEl) {
        if (reused.pinEl.className !== nextClass) reused.pinEl.className = nextClass;
        if (reused.pinEl.textContent !== nextText) reused.pinEl.textContent = nextText;
        if (reused.pinEl.title !== nextTitle) reused.pinEl.title = nextTitle;
      }
      if (typeof reused.marker?.setDraggable === "function") {
        const curDrag = typeof reused.marker.isDraggable === "function" ? Boolean(reused.marker.isDraggable()) : false;
        if (curDrag !== isEditMode) reused.marker.setDraggable(isEditMode);
      }
      if (!reused._isDragging && coordsChanged(reused.lat, reused.lng, place.lat, place.lng)) {
        reused.marker.setLngLat([place.lng, place.lat]);
        reused.lat = place.lat;
        reused.lng = place.lng;
      }
      landmarkEntries.push(reused);
    } else {
      const el = document.createElement("div");
      el.className = `mc-ml-marker${isEditMode ? " is-draggable" : ""}`;
      const pin = document.createElement("button"); pin.type = "button";
      pin.className = nextClass;
      pin.textContent = nextText;
      if (nextTitle) pin.title = nextTitle;
      const entry = {
        key,
        marker: null,
        el,
        pinEl: pin,
        place,
        stateRef: state,
        lat: place.lat,
        lng: place.lng,
        onMovePlace,
        _isDragging: false,
        _suppressClickUntil: 0,
      };
      pin.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (entry._suppressClickUntil > Date.now()) return;
        const curP = entry.place;
        if (entry.stateRef?.workshopEditMode) {
          onSelectPlace?.(curP);
          return;
        }
        const curHome = Boolean(curP?.indoor_space_id);
        if (curHome && entry.stateRef?.selectedPlaceId === curP.place_id) onEnterIndoor?.(curP);
        else onSelectPlace?.(curP);
      });
      el.appendChild(pin);
      const marker = new window.maplibregl.Marker({ element: el, anchor: "bottom", draggable: isEditMode })
        .setLngLat([place.lng, place.lat])
        .addTo(map);
      if (typeof marker.on === "function") {
        marker.on("dragstart", () => {
          entry._isDragging = true;
          entry.el?.classList?.add?.("is-dragging");
        });
        marker.on("dragend", () => {
          entry._isDragging = false;
          entry._suppressClickUntil = Date.now() + 280;
          entry.el?.classList?.remove?.("is-dragging");
          const ll = marker.getLngLat?.();
          if (ll && Number.isFinite(ll.lat) && Number.isFinite(ll.lng)) {
            entry.lat = ll.lat;
            entry.lng = ll.lng;
            entry.onMovePlace?.(entry.place, { lat: ll.lat, lng: ll.lng });
          }
        });
      }
      entry.marker = marker;
      landmarkEntries.push(entry);
    }
  }

  for (const list of cityBuckets.values()) for (const b of list) {
    if (b.hasRole) continue;
    const avgLat = b.latSum / b.count;
    const avgLng = (Math.atan2(b.sinLng, b.cosLng) * 180) / Math.PI;
    const key = b.key;
    const reused = prevCities.get(key);
    if (reused) {
      prevCities.delete(key);
      reused.count = b.count;
      reused.places = b.places;
      if (coordsChanged(reused.lat, reused.lng, avgLat, avgLng)) {
        reused.marker.setLngLat([avgLng, avgLat]);
        reused.lat = avgLat;
        reused.lng = avgLng;
      }
      const nextTitle = `抛物线飞往 ${b.city}（${b.count} 处地标）`;
      if (reused.pillEl && !reused.pillEl.dataset?.clusterCount && reused.pillEl.title !== nextTitle) {
        reused.pillEl.title = nextTitle;
      }
      cityEntries.push(reused);
    } else {
      const el = document.createElement("div"); el.className = "mc-ml-city-marker";
      const btn = document.createElement("button"); btn.type = "button"; btn.className = "mc-ml-city-pill"; btn.textContent = b.city;
      btn.dataset.baseCity = b.city;
      btn.title = `抛物线飞往 ${b.city}（${b.count} 处地标）`;
      const entry = {
        key,
        marker: null,
        el,
        pillEl: btn,
        city: b.city,
        count: b.count,
        places: b.places,
        lat: avgLat,
        lng: avgLng,
      };
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const curZ = Number(map?.getZoom?.() ?? 2);
        const clustered = Number(btn.dataset.clusterCount) > 0;
        // 点击聚合胶囊只进不退：严格放大至可拆分级别，若已临近地标级则直接进 14.2 展示地标
        const targetZoom = clustered
          ? (curZ >= 9.6 ? 14.2 : Math.min(11.2, Math.max(curZ + 2.0, 7.6)))
          : Math.max(curZ, 14.2);
        onFlyTo?.(entry.lat, entry.lng, targetZoom);
      });
      el.appendChild(btn);
      entry.marker = new window.maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([avgLng, avgLat]).addTo(map);
      cityEntries.push(entry);
    }
  }

  if (state?.showPhotos !== false) {
    const rolePlace = currentId && placeMap?.get ? placeMap.get(currentId) : null;
    const rolePos = {
      placeId: currentId || "",
      lat: Number.isFinite(Number(snap?.latitude)) ? Number(snap.latitude) : Number(rolePlace?.lat),
      lng: Number.isFinite(Number(snap?.longitude)) ? Number(snap.longitude) : Number(rolePlace?.lng),
    };
    const stacks = clusterPhotoPinsByLocation(state?.photo_pins, state?.unified_photos, placeMap, {
      maxMeters: PHOTO_STACK_CLUSTER_METERS,
      rolePos,
      target: {
        role_id: String(state?.world?.role_id || ""),
        world_id: String(state?.world?.world_id || ""),
        scope: String(state?.scope || "private"),
      },
    });
    const syncBadge = (wrapEl, prevBadge, count) => {
      if (count > 1) {
        const label = count > 99 ? "99+" : String(count);
        let badge = prevBadge || wrapEl.querySelector?.(".mc-ml-photo-count") || null;
        if (!badge && typeof document !== "undefined") {
          badge = document.createElement("span");
          badge.className = "mc-ml-photo-count";
          badge.setAttribute("aria-hidden", "true");
          wrapEl.appendChild(badge);
        }
        if (badge && badge.textContent !== label) badge.textContent = label;
        return badge;
      }
      prevBadge?.remove?.();
      return null;
    };

    for (const st of stacks) {
      const reused = prevPhotos.get(st.key);
      if (reused) {
        prevPhotos.delete(st.key);
        const prevCoverId = String(reused.pin?.pin_id || reused.pin?.photo_id || "");
        const nextCoverId = String(st.cover?.pin_id || st.cover?.photo_id || "");
        const coverChanged = reused.src !== st.src || prevCoverId !== nextCoverId;
        reused.pin = st.cover;
        reused.items = st.items;
        reused.count = st.count;
        reused.placeId = st.placeId;
        reused.placeName = st.placeName;
        reused.overlapsRole = st.overlapsRole;
        if (reused.wrapEl) {
          if (reused.wrapEl.title !== st.title) reused.wrapEl.title = st.title;
          reused.wrapEl.classList?.toggle?.("is-stack", st.count > 1);
          if (reused.wrapEl.dataset) {
            reused.wrapEl.dataset.photoCount = String(st.count);
            reused.wrapEl.dataset.placeId = st.placeId || "";
          }
          reused.badgeEl = syncBadge(reused.wrapEl, reused.badgeEl, st.count);
        }
        if (reused.imgEl && coverChanged) {
          reused._coverGen = (reused._coverGen || 0) + 1;
          reused.src = st.src;
          reused.wrapEl?.classList?.remove?.("is-photo-fallback");
          reused.wrapEl?.querySelector?.(".mc-ml-photo-fallback")?.remove?.();
          if (reused.imgEl.style) reused.imgEl.style.display = "";
          reused.imgEl.alt = st.cover?.caption || st.placeName || "地点照片";
          reused.imgEl.src = st.src;
        }
        if (coordsChanged(reused.lat, reused.lng, st.lat, st.lng)) {
          reused.marker.setLngLat([st.lng, st.lat]);
          reused.lat = st.lat;
          reused.lng = st.lng;
        }
        if (!reused.offset || reused.offset[0] !== st.offset[0] || reused.offset[1] !== st.offset[1]) {
          reused.marker.setOffset?.(st.offset);
          reused.offset = st.offset;
        }
        photoEntries.push(reused);
        photoMarkers.push(reused.marker);
      } else {
        const wrap = document.createElement("button");
        wrap.type = "button";
        wrap.className = st.count > 1 ? "mc-ml-photo-pin is-stack" : "mc-ml-photo-pin";
        wrap.title = st.title;
        if (wrap.dataset) {
          wrap.dataset.photoCount = String(st.count);
          wrap.dataset.placeId = st.placeId || "";
        }
        const inner = document.createElement("span");
        inner.className = "mc-ml-photo-pin-inner";
        const img = document.createElement("img");
        img.className = "mc-ml-photo-img";
        img.alt = st.cover?.caption || st.placeName || "地点照片";
        img.src = st.src;
        const badgeEl = syncBadge(wrap, null, st.count);
        const entry = {
          key: st.key,
          marker: null,
          el: wrap,
          wrapEl: wrap,
          imgEl: img,
          badgeEl,
          pin: st.cover,
          items: st.items,
          count: st.count,
          placeId: st.placeId,
          placeName: st.placeName,
          overlapsRole: st.overlapsRole,
          offset: st.offset,
          src: st.src,
          lat: st.lat,
          lng: st.lng,
          _coverGen: 1,
          _detached: false,
        };
        attachPhotoPinErrorFallback(img, wrap, { getPin: () => entry.pin, getGen: () => entry._coverGen }, { apiClient });
        inner.appendChild(img);
        wrap.appendChild(inner);
        wrap.addEventListener("click", (ev) => {
          ev.stopPropagation();
          if (entry.count > 1) openPhotoStackGallery(entry, { onOpenPhoto, map, worldId: state?.world?.world_id });
          else onOpenPhoto?.(entry.pin);
        });
        entry.marker = new window.maplibregl.Marker({ element: wrap, offset: st.offset }).setLngLat([st.lng, st.lat]).addTo(map);
        photoEntries.push(entry);
        photoMarkers.push(entry.marker);
      }
    }
  }

  if (typeof document !== "undefined" && typeof document.getElementById === "function") {
    const openSheet = document.getElementById("mc-photo-stack-sheet");
    if (openSheet) {
      const curWorld = String(state?.world?.world_id || "");
      const sheetKey = openSheet.dataset?.stackKey || "";
      const match = state?.showPhotos === false ? null : photoEntries.find((e) => e.key === sheetKey);
      const nextSig = match ? match.items.map((x) => x?.pin_id || x?.photo_id || "").join(",") : "";
      if (!match || (openSheet.dataset?.worldId && curWorld && openSheet.dataset.worldId !== curWorld) ||
          (openSheet.dataset?.itemSig && openSheet.dataset.itemSig !== nextSig)) {
        closePhotoStackGallery();
      }
    }
  }

  for (const stale of prevLandmarks.values()) { try { stale.marker.remove(); } catch (_) {} }
  for (const stale of prevCities.values()) { try { stale.marker.remove(); } catch (_) {} }
  for (const stale of prevPhotos.values()) { try { stale.marker.remove(); } catch (_) {} }

  registerMapPhotoEntries(map, photoEntries);
  return { map, landmarkEntries, cityEntries, photoEntries, photoMarkers };
}

export function syncMapMarkers(engine, map, { snap, placeMap, rolePos }) {
  const reconciled = reconcilePlaceCityAndPhotoMarkers(
    map,
    engine.state,
    placeMap,
    { map: engine._mlMarkerMap, landmarkEntries: engine.mlLandmarkEntries, cityEntries: engine.mlCityEntries, photoEntries: engine._mlPhotoEntries },
    {
      onEnterIndoor: (p) => engine.callbacks.onEnterIndoor?.(p),
      onSelectPlace: (p) => engine.callbacks.onSelectPlace?.(p),
      onFlyTo: (la, ln, zm) => engine.flyTo(la, ln, zm),
      onOpenPhoto: (pin) => engine.callbacks.onOpenPhoto?.(pin),
      onMovePlace: (p, coords) => engine.callbacks.onMovePlace?.(p, coords),
    }
  );
  engine._mlMarkerMap = reconciled.map;
  engine.mlLandmarkEntries = reconciled.landmarkEntries;
  engine.mlCityEntries = reconciled.cityEntries;
  engine._mlPhotoEntries = reconciled.photoEntries;
  engine.mlPhotoMarkers = reconciled.photoMarkers;

  reconcileRoleMarker(engine, map, {
    snap, rolePos, placeMap,
    avatarSrc: resolveSafeAvatarSrc(engine.state, snap, apiClient),
    onSelectPlace: (p) => engine.callbacks.onSelectPlace?.(p),
  });
  reconcileUserMarker(engine, map, {
    state: engine.state, snap, markerClass: "mc-ml-user-marker",
    onFlyTo: (la, ln, zm) => engine.flyTo(la, ln, zm),
  });
}
