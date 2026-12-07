/**
 * 陪伴地图 · MapLibre 零闪烁原地 Diff 标记协调器 (map-marker-reconciler.js)
 * ----------------------------------------------------------------------------
 * - 彻底根治每次 6.5s 轮询 / SSE 局部推送时销毁并重建 mlRoleMarker / mlUserMarker /
 *   地标 / 城市 / 照片图钉引发的头像 <img> 闪白、外圈呼吸波纹动画重置归零问题。
 * - 按稳定主键（role / user / place_id / city / photo_id）持久化复用已挂载 DOM 与
 *   maplibregl.Marker：仅在坐标变化 > 1e-7 时调用 setLngLat，仅在文本/类名/图片源
 *   真正变更时最小化原地更新 DOM，其余轮询周期实现严格 0 DOM 变更、0 remove()！
 */

import { apiClient } from "./api-client.js";
import { buildUnifiedCharacterPinElement } from "./map-controls-3d.js";
import { attachUserTravelPill, formatUserTravelModePill } from "./map-cinematic-camera.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { attachPhotoPinErrorFallback, resolvePhotoSrc } from "./photo-pin-hydrator.js";
import { buildUserPinElement, updateUserPinElement } from "./user-avatar-controller.js";

const COORD_EPS = 1e-7;
let _dismissedGpsHintKey = "";

export function formatStaleAgeShort(ageMinutes) {
  const mins = Number(ageMinutes);
  if (!Number.isFinite(mins) || mins <= 1) return "刚刚";
  if (mins < 60) return `${Math.round(mins)}分钟前`;
  if (mins < 1440) {
    const hrs = mins / 60;
    return hrs < 10 ? `${Number(hrs.toFixed(1))}小时前` : `${Math.round(hrs)}小时前`;
  }
  return `${Math.max(1, Math.round(mins / 1440))}天前`;
}

/**
 * 解析私聊用户的 3 档地图定位状态（fresh -> stale_recent -> user_home 静态兜底），
 * 严禁在手机离线/过期时删除用户地球头像；群聊模式下严格返回 null。
 */
export function resolveUserMarkerDisplayState(state = {}, snap = null) {
  if (!state || state.scope === "group" || state.scope_kind === "group") return null;
  const liveUser = state.user_live_context || state.user_device_context || snap?.user_live_context || null;
  const uLoc = liveUser && (liveUser.available !== false || liveUser.location_source === "stale_recent") ? liveUser.location : null;
  const cfg = state.config || {};
  const userHome =
    state.user_home ||
    snap?.user_home ||
    (Number.isFinite(Number(cfg.user_home_lat)) && Number.isFinite(Number(cfg.user_home_lng))
      ? { lat: Number(cfg.user_home_lat), lng: Number(cfg.user_home_lng), city: cfg.user_home_city || "" }
      : null);
  const dArc = snap?.distance_arc || null;

  const uLat = Number(uLoc?.lat);
  const uLng = Number(uLoc?.lng);
  if (uLoc && uLoc.available !== false && Number.isFinite(uLat) && Number.isFinite(uLng)) {
    const isStale = Boolean(
      uLoc.stale || uLoc.is_stale || uLoc.fresh === false || uLoc.freshness === "stale_recent" || liveUser?.location_source === "stale_recent"
    );
    const label = String(uLoc.display_label || uLoc.label || uLoc.city || "我的位置").trim() || "我的位置";
    if (!isStale) {
      return {
        tier: "fresh",
        lat: uLat,
        lng: uLng,
        label,
        city: String(uLoc.city || "").trim(),
        accuracyM: Number.isFinite(Number(uLoc.accuracy_m)) ? Number(uLoc.accuracy_m) : null,
        statusPill: "",
        staleHint: "",
        showCanvasHint: false,
        statusKey: "fresh",
      };
    }
    const rawAgeMin = Number(uLoc.age_minutes);
    const rawAgeSec = Number(uLoc.age_seconds);
    const derivedAge =
      Number.isFinite(rawAgeMin) && rawAgeMin > 0
        ? rawAgeMin
        : Number.isFinite(rawAgeSec) && rawAgeSec > 0
        ? rawAgeSec / 60
        : Number.isFinite(Number(uLoc.captured_at ?? uLoc.observed_at)) && Number(uLoc.captured_at ?? uLoc.observed_at) > 0
        ? Math.max(1, (Date.now() / 1000 - Number(uLoc.captured_at ?? uLoc.observed_at)) / 60)
        : 60;
    const ageShort = formatStaleAgeShort(derivedAge);
    return {
      tier: "stale_recent",
      lat: uLat,
      lng: uLng,
      label,
      city: String(uLoc.city || "").trim(),
      accuracyM: Number.isFinite(Number(uLoc.accuracy_m)) ? Number(uLoc.accuracy_m) : null,
      ageMinutes: Math.round(derivedAge),
      statusPill: `上次定位 · ${ageShort}`,
      staleHint: String(uLoc.stale_hint || `上次定位：${label} · ${ageShort}，等待手机唤醒刷新`),
      showCanvasHint: true,
      statusKey: `stale:${Math.round(derivedAge / 15)}`,
    };
  }

  const hLat = Number(userHome?.lat ?? dArc?.user_lat);
  const hLng = Number(userHome?.lng ?? dArc?.user_lng);
  if (!Number.isFinite(hLat) || !Number.isFinite(hLng)) return null;

  const homeStale = Boolean(userHome?.stale || userHome?.freshness === "stale_recent" || userHome?.source === "reality_phone_stale");
  const isRevoked = String(userHome?.freshness || "").trim().toLowerCase() === "revoked";
  const cityLabel = String(userHome?.display_label || userHome?.city || dArc?.user_city || "常驻城市").trim() || "常驻城市";
  if (homeStale) {
    const ageShort = formatStaleAgeShort(userHome?.age_minutes ?? 60);
    return {
      tier: "stale_recent",
      lat: hLat,
      lng: hLng,
      label: cityLabel,
      city: String(userHome?.city || "").trim(),
      accuracyM: Number.isFinite(Number(userHome?.accuracy_m)) ? Number(userHome.accuracy_m) : null,
      ageMinutes: Number.isFinite(Number(userHome?.age_minutes)) ? Number(userHome.age_minutes) : 60,
      statusPill: `上次定位 · ${ageShort}`,
      staleHint: String(userHome?.stale_hint || `上次定位：${cityLabel} · ${ageShort}`),
      showCanvasHint: true,
      statusKey: `stale_home:${cityLabel}`,
    };
  }
  return {
    tier: isRevoked ? "revoked" : "static",
    lat: hLat,
    lng: hLng,
    label: cityLabel,
    city: String(userHome?.city || "").trim(),
    accuracyM: null,
    statusPill: isRevoked ? "手机定位已暂停 · 常驻城市" : "手机定位未开启 · 常驻城市",
    staleHint: isRevoked
      ? `手机端已暂停共享实时定位，当前使用常驻城市（${cityLabel}）`
      : `手机定位未开启，当前使用常驻城市（${cityLabel}）`,
    showCanvasHint: true,
    statusKey: `${isRevoked ? "revoked" : "offline"}:${cityLabel}`,
  };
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
  if (!displayState || !displayState.showCanvasHint) {
    if (pill) pill.hidden = true;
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
    displayState.tier === "stale_recent"
      ? `📱 ${displayState.statusPill} · 重连说明`
      : displayState.tier === "revoked"
      ? `📱 手机定位已暂停 · 常驻城市${cityText} · 说明`
      : `📱 手机定位未开启 · 常驻城市${cityText} · 说明`;
  if (mainBtn && mainBtn.textContent !== nextLabel) mainBtn.textContent = nextLabel;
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
  const mono = String(roleName || "伴").slice(0, 1);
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
            img.remove?.();
            if (!avatarWrap.querySelector?.(".mc-role-pin-mono")) {
              const span = document.createElement("span");
              span.className = "mc-role-pin-mono";
              span.textContent = mono;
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
  syncGpsCanvasStatusPill(resolved);

  if (!resolved) {
    closeUserGpsReconnectPopover();
    if (mgr.mlUserMarker) {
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
    onFlyTo?.(uLat, uLng, isFresh ? 15.2 : 13.6);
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
  { onEnterIndoor, onSelectPlace, onFlyTo, onOpenPhoto } = {}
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
  const cityBuckets = new Map();

  for (const place of places) {
    if (!Number.isFinite(place.lat) || !Number.isFinite(place.lng)) continue;
    const cityKey = String(place.city || place.region_name || place.name).trim();
    if (!cityBuckets.has(cityKey)) cityBuckets.set(cityKey, { city: cityKey, latSum: 0, lngSum: 0, count: 0, hasRole: false });
    const b = cityBuckets.get(cityKey);
    b.latSum += place.lat; b.lngSum += place.lng; b.count += 1;
    if (place.place_id === currentId) b.hasRole = true;
    if (place.place_id === currentId && !snap?.transit) continue;

    const key = String(place.place_id || `${place.name}|${place.lat}|${place.lng}`);
    const isFog = isPlaceUndiscovered(place, state?.world, state?.showFog !== false);
    const isHome = Boolean(place.indoor_space_id);
    const wishSt = state?.scope === "group" ? "" : (place.wishlist_status || ((place.tags || []).includes("wishlist:visited") ? "visited" : ((place.tags || []).includes("wishlist:want") || place.kind === "wishlist") ? "want" : ""));
    const nextClass = `mc-ml-pin${isFog ? " is-fog" : ""}${isHome ? " is-home" : ""}${wishSt === "want" ? " is-wishlist-want" : wishSt === "visited" ? " is-wishlist-visited" : ""}`;
    const shortName = String(place.name || "").replace(/\s*\([^)]*\)/g, "");
    const nextText = wishSt === "want" ? `♡ ${shortName}` : wishSt === "visited" ? `✓ ${shortName}` : isHome ? `居所 · ${shortName}` : isFog ? `未访 · ${shortName}` : shortName;

    const reused = prevLandmarks.get(key);
    if (reused) {
      prevLandmarks.delete(key);
      reused.place = place;
      reused.stateRef = state;
      if (reused.pinEl) {
        if (reused.pinEl.className !== nextClass) reused.pinEl.className = nextClass;
        if (reused.pinEl.textContent !== nextText) reused.pinEl.textContent = nextText;
      }
      if (coordsChanged(reused.lat, reused.lng, place.lat, place.lng)) {
        reused.marker.setLngLat([place.lng, place.lat]);
        reused.lat = place.lat;
        reused.lng = place.lng;
      }
      landmarkEntries.push(reused);
    } else {
      const el = document.createElement("div"); el.className = "mc-ml-marker";
      const pin = document.createElement("button"); pin.type = "button";
      pin.className = nextClass;
      pin.textContent = nextText;
      const entry = {
        key,
        marker: null,
        el,
        pinEl: pin,
        place,
        stateRef: state,
        lat: place.lat,
        lng: place.lng,
      };
      pin.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const curP = entry.place;
        const curHome = Boolean(curP?.indoor_space_id);
        if (curHome && entry.stateRef?.selectedPlaceId === curP.place_id) onEnterIndoor?.(curP);
        else onSelectPlace?.(curP);
      });
      el.appendChild(pin);
      entry.marker = new window.maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([place.lng, place.lat]).addTo(map);
      landmarkEntries.push(entry);
    }
  }

  for (const b of cityBuckets.values()) {
    if (b.hasRole) continue;
    const avgLat = b.latSum / b.count, avgLng = b.lngSum / b.count;
    const key = b.city;
    const reused = prevCities.get(key);
    if (reused) {
      prevCities.delete(key);
      reused.count = b.count;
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
        lat: avgLat,
        lng: avgLng,
      };
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const targetZoom = Number(btn.dataset.clusterCount) > 0 ? 7.6 : 14.2;
        onFlyTo?.(entry.lat, entry.lng, targetZoom);
      });
      el.appendChild(btn);
      entry.marker = new window.maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([avgLng, avgLat]).addTo(map);
      cityEntries.push(entry);
    }
  }

  if (state?.showPhotos !== false) {
    const seenIds = new Set();
    const allPins = [];
    for (const pin of state?.photo_pins || []) {
      if (!pin) continue;
      const id = String(pin.pin_id || pin.photo_id || "");
      if (id && seenIds.has(id)) continue;
      if (id) seenIds.add(id);
      if (pin.data_url || pin.thumb_ref || pin.image_url) allPins.push(pin);
    }
    for (const up of state?.unified_photos || []) {
      if (!up) continue;
      const id = String(up.photo_id || up.pin_id || "");
      if (id && seenIds.has(id)) continue;
      if (id) seenIds.add(id);
      if (up.data_url || up.image_url) allPins.push(up);
    }
    for (const pin of allPins) {
      const place = pin.place_id ? placeMap.get(pin.place_id) : null;
      const pLat = Number.isFinite(Number(pin.lat)) ? Number(pin.lat) : Number(place?.lat);
      const pLng = Number.isFinite(Number(pin.lng)) ? Number(pin.lng) : Number(place?.lng);
      if (!Number.isFinite(pLat) || !Number.isFinite(pLng)) continue;
      const src = resolvePhotoSrc(pin, apiClient);
      if (!src) continue;
      const key = String(pin.pin_id || pin.photo_id || `${pLat.toFixed(5)},${pLng.toFixed(5)}`);
      const nextTitle = pin.caption || "查看地点照片";
      const reused = prevPhotos.get(key);
      if (reused) {
        prevPhotos.delete(key);
        reused.pin = pin;
        if (reused.wrapEl && reused.wrapEl.title !== nextTitle) reused.wrapEl.title = nextTitle;
        if (reused.imgEl && reused.src !== src) {
          reused.src = src;
          reused.imgEl.src = src;
        }
        if (coordsChanged(reused.lat, reused.lng, pLat, pLng)) {
          reused.marker.setLngLat([pLng, pLat]);
          reused.lat = pLat;
          reused.lng = pLng;
        }
        photoEntries.push(reused);
        photoMarkers.push(reused.marker);
      } else {
        const wrap = document.createElement("button"); wrap.type = "button"; wrap.className = "mc-ml-photo-pin"; wrap.title = nextTitle;
        const img = document.createElement("img"); img.className = "mc-ml-photo-img"; img.alt = pin.caption || "地点照片"; img.src = src;
        attachPhotoPinErrorFallback(img, wrap, pin, { apiClient });
        wrap.appendChild(img);
        const entry = {
          key,
          marker: null,
          wrapEl: wrap,
          imgEl: img,
          pin,
          src,
          lat: pLat,
          lng: pLng,
        };
        wrap.addEventListener("click", (ev) => { ev.stopPropagation(); onOpenPhoto?.(entry.pin); });
        entry.marker = new window.maplibregl.Marker({ element: wrap, offset: [28, -14] }).setLngLat([pLng, pLat]).addTo(map);
        photoEntries.push(entry);
        photoMarkers.push(entry.marker);
      }
    }
  }

  for (const stale of prevLandmarks.values()) { try { stale.marker.remove(); } catch (_) {} }
  for (const stale of prevCities.values()) { try { stale.marker.remove(); } catch (_) {} }
  for (const stale of prevPhotos.values()) { try { stale.marker.remove(); } catch (_) {} }

  return { map, landmarkEntries, cityEntries, photoEntries, photoMarkers };
}
