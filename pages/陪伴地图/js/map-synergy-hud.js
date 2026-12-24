import { toggleQuickChat } from "./quick-chat-slot.js";
/**
 * 陪伴地图 · 愿望清单徽章、实时出行 ETA 进度 HUD 与双城作息天气同频条 (Map Synergy HUD)
 * ----------------------------------------------------------------------------
 * - 100% 事件/状态驱动，零额外轮询定时器、零额外 LLM 调用、零缓存污染。
 * - 支持按需动态 import()，不增加首屏静态 JS 体积。
 * - 所有视觉样式通过 tokens.css 变量呈现（零裸 #hex，零裸 px border-radius）。
 */

import { resolveTransitModeMeta } from "./mc-icons.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const hasFiniteNum = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));

function normalizeProgressPct(src, fallback = 0) {
  if (!src || typeof src !== "object") return fallback;
  if (hasFiniteNum(src.progress_pct)) return Number(src.progress_pct);
  if (hasFiniteNum(src.progress_percent)) return Number(src.progress_percent);
  if (hasFiniteNum(src.progress)) {
    const raw = Number(src.progress);
    return raw > 0 && raw <= 1 ? raw * 100 : raw;
  }
  return fallback;
}

const MODE_LABELS = Object.freeze({
  walk: "步行",
  walking: "步行",
  bike: "骑行",
  cycling: "骑行",
  tram: "电车",
  subway: "轨交",
  metro: "轨交",
  rail: "列车",
  train: "列车",
  flight: "航班",
  car: "乘车",
  driving: "驾车",
  in_vehicle: "乘车",
  taxi: "打车",
  bus: "公交",
  transit: "通勤",
  ferry: "轮渡",
  commuting: "通勤",
});

const SOLAR_PHASE_ROUTINE_ZH = Object.freeze({
  dawn: "清晨醒来",
  morning: "上午时光",
  noon: "午间小憩",
  afternoon: "午后日常",
  dusk: "黄昏将晚",
  blue_hour: "蓝调夜色",
  night: "夜色安歇",
});

const ETA_RING_CIRCUMFERENCE = 87.96; // 2 * Math.PI * 14

// ==================== 1. 共同愿望清单辅助 ====================

export function resolvePlaceWishlistStatus(place, wishlist = []) {
  if (!place || typeof place !== "object") return "";
  const hit = place.place_id && Array.isArray(wishlist) && wishlist.find(w => w?.place_id === place.place_id);
  if (hit) return hit.status === "visited" ? "visited" : "want";
  const direct = String(place.wishlist_status || "").trim().toLowerCase();
  if (direct === "want" || direct === "visited") return direct;
  if (place.wishlist_status === "") return "";
  const tags = Array.isArray(place.tags) ? place.tags : [];
  if (tags.includes("wishlist:visited")) return "visited";
  if (tags.includes("wishlist:want") || String(place.kind || "").toLowerCase() === "wishlist") return "want";
  return "";
}

export function formatWishlistActionMeta(status = "") {
  const s = String(status || "").trim().toLowerCase();
  if (s === "want") {
    return { status: "want", nextAction: "checkin", buttonLabel: "✓ 打卡愿望", badgeText: "♡ 想去", title: "点击将「想去」标记为「已打卡」" };
  }
  if (s === "visited") {
    return { status: "visited", nextAction: "remove", buttonLabel: "✓ 已打卡 · 移出愿望", badgeText: "✓ 已打卡", title: "已完成愿望打卡（点击可移出愿望清单）" };
  }
  return { status: "", nextAction: "add", buttonLabel: "♡ 想去", badgeText: "", title: "加入共同愿望清单" };
}

/**
 * 在地球搜索知识卡片（#ge-knowledge-card）上挂接「💬 聊这里」与「♡ 想去」按钮及内联快聊槽。
 */
export function attachKnowledgeCardSynergyActions(
  knowledgeCard,
  actionsEl,
  item,
  { onManageWishlist = null, onOpenQuickChat = null, apiClient = null, store = null, onToast = null } = {}
) {
  if (!knowledgeCard || !actionsEl || !item || typeof document === "undefined") return;
  const isGroup = String(store?.state?.scope || "").toLowerCase() === "group";

  const chatBtn = document.createElement("button");
  chatBtn.type = "button";
  chatBtn.className = "mc-ge-kc-btn";
  chatBtn.id = "btn-ge-kc-quick-chat";
  chatBtn.textContent = "💬 聊这里";

  const slot = document.createElement("div");
  slot.className = "mc-qc-slot";
  slot.id = "ge-kc-quick-chat-slot";
  slot.hidden = true;

  const target = store?.target;
  chatBtn.addEventListener("click", () => {
    if (target !== store?.target || isGroup || chatBtn.isConnected === false) return;
    const ctx = {
      surface: "landmark",
      landmark_id: String(item.place_id || ""),
      landmark_name: String(item.name || ""),
      place_name: String(item.name || ""),
      city: String(item.city || ""),
      lat: Number(item.lat),
      lng: Number(item.lng),
      summary: String(item.blurb || item.summary || "").slice(0, 180),
    };
    if (typeof onOpenQuickChat === "function" && onOpenQuickChat(ctx)) return;
    void toggleQuickChat(slot, chatBtn, () => import("./quick-chat-composer.js?v=1.3.0"), {
      context: ctx,
      apiClient: apiClient || undefined,
      store: store || undefined,
      placeholder: `就「${item.name || "这里"}」和 TA 聊两句…`,
      onToast,
    });
  });
  if (!isGroup) actionsEl.appendChild(chatBtn);

  if (!isGroup && typeof onManageWishlist === "function") {
    const curStatus = resolvePlaceWishlistStatus(item, store?.state?.wishlist || []);
    let currentMeta = formatWishlistActionMeta(curStatus);
    const wishBtn = document.createElement("button");
    wishBtn.type = "button";
    wishBtn.className = `mc-ge-kc-btn${curStatus ? " is-wishlist" : ""}`;
    wishBtn.id = "btn-ge-kc-wishlist";
    wishBtn.textContent = currentMeta.buttonLabel;
    wishBtn.title = currentMeta.title;
    wishBtn.addEventListener("click", async () => {
      if (target !== store?.target || wishBtn.isConnected === false || wishBtn.disabled) return;
      const action = currentMeta.nextAction;
      wishBtn.disabled = true;
      let res;
      try { res = await onManageWishlist(item, action); }
      finally { wishBtn.disabled = false; }
      if (target !== store?.target || !res || res.ok === false || (!res.removed && !res.pin?.status)) return;
      const nextSt = res.removed ? "" : res.pin.status;
      currentMeta = formatWishlistActionMeta(nextSt);
      wishBtn.textContent = currentMeta.buttonLabel;
      wishBtn.title = currentMeta.title;
      wishBtn.classList.toggle("is-wishlist", Boolean(nextSt));
      if (typeof window !== "undefined") {
        window.McAndroidBridge?.triggerHaptic?.(nextSt === "visited" ? "medium" : "light");
      }
    });
    actionsEl.appendChild(wishBtn);
  }
  knowledgeCard.appendChild(slot);
}

// ==================== 2. 实时出行 ETA 进度弧/条 HUD ====================

export function resolveActiveTravelEtaState(state = {}) {
  const isGroup = String(state?.scope || "").toLowerCase() === "group";
  const snap = state?.scene_snapshot || null;
  const roleName = String(snap?.role_name || state?.world?.role_name || "TA");
  const transit = snap?.transit && typeof snap.transit === "object" ? snap.transit : null;

  if (transit && (snap?.status === "commuting" || snap?.status === "in_transit")) {
    const rawPct = normalizeProgressPct(transit, 0);
    const pct = Math.max(0, Math.min(100, Math.round(Number.isFinite(rawPct) ? rawPct : 0)));
    const etaMin = hasFiniteNum(transit.eta_minutes) ? Math.max(0, Math.round(Number(transit.eta_minutes))) : null;
    const modeKey = String(transit.active_leg_mode || transit.mode || "walk").toLowerCase();
    const modeMeta = resolveTransitModeMeta(modeKey);
    const modeLabel = String(transit.mode_label || MODE_LABELS[modeKey] || (modeMeta.mode !== "unknown" ? modeMeta.label : "出行"));
    const destination = String(transit.to_place_name || transit.dest_city || snap?.place_name || "下一站").replace(/\s*[\(（][^)）]*[\)）]\s*/g, "").trim();
    return {
      active: true,
      actor: "companion",
      roleName,
      destination: destination || "下一站",
      toPlaceId: String(transit.to_place_id || ""),
      mode: modeKey,
      modeLabel,
      pct,
      etaMinutes: etaMin,
      etaText: etaMin !== null ? `${modeLabel} · 预计 ${etaMin} 分钟 · ${pct}%` : `${modeLabel} · ${pct}%`,
      coPresent: Boolean(!isGroup && snap?.co_present),
      showAccompanyCta: Boolean(!isGroup && !snap?.co_present),
    };
  }

  if (!isGroup) {
    const live = state?.user_live_context || snap?.user_live_context || null;
    const uTravel = live?.travel || live?.transit || state?.user_travel_state || null;
    const uTrip = live?.trip_plan || state?.user_trip_plan || null;
    const motion = String(live?.location?.motion_state || live?.health?.activity_state || "").toLowerCase();
    const tripStatus = String(uTrip?.status || "").trim().toLowerCase();
    const tripStopped = tripStatus === "cancelled" || tripStatus === "completed" || Boolean(uTrip?.cancelled || uTrip?.completed);
    const travelSignal =
      (uTravel && (uTravel.active || uTravel.in_transit || hasFiniteNum(uTravel.eta_minutes)))
        ? uTravel
        : (uTrip && !tripStopped && (uTrip.active || tripStatus === "in_transit" || hasFiniteNum(uTrip.eta_minutes)))
        ? uTrip
        : null;
    if (travelSignal || (["driving", "in_vehicle", "commuting", "cycling"].includes(motion) && live?.location?.available)) {
      const src = travelSignal || {};
      const rawPct = normalizeProgressPct(src, 0);
      const pct = Math.max(4, Math.min(100, Math.round(Number.isFinite(rawPct) && rawPct > 0 ? rawPct : 25)));
      const etaMin = hasFiniteNum(src.eta_minutes) ? Math.max(0, Math.round(Number(src.eta_minutes))) : null;
      const modeKey = String(src.mode || motion || "commuting").toLowerCase();
      const modeMeta = resolveTransitModeMeta(modeKey);
      const modeLabel = String(src.mode_label || MODE_LABELS[modeKey] || (modeMeta.mode !== "unknown" ? modeMeta.label : "出行中"));
      const destination = String(src.destination || src.dest_city || src.to_place_name || src.arrival_city || live?.location?.display_label || "目的地").trim();
      return {
        active: true,
        actor: "owner",
        roleName,
        destination,
        toPlaceId: String(src.to_place_id || ""),
        mode: modeKey,
        modeLabel,
        pct,
        etaMinutes: etaMin,
        etaText: etaMin !== null ? `${modeLabel} · 预计 ${etaMin} 分钟 · ${pct}%` : `${modeLabel} · ${pct}%`,
        coPresent: Boolean(snap?.co_present),
        showAccompanyCta: Boolean(!snap?.co_present),
      };
    }
  }
  return { active: false };
}

export function renderTravelEtaHud(containerEl, state, { onAccompanyDeparture = null } = {}) {
  if (!containerEl || typeof document === "undefined") return null;
  const viewMap = typeof document.getElementById === "function" ? document.getElementById("view-map") : null;
  const info = resolveActiveTravelEtaState(state);
  if (!info.active) {
    containerEl._mcEtaInfo = null;
    containerEl.hidden = true;
    viewMap?.classList?.toggle?.("is-travel-eta-visible", false);
    return info;
  }
  containerEl.hidden = false;
  viewMap?.classList?.toggle?.("is-travel-eta-visible", true);
  const offset = (ETA_RING_CIRCUMFERENCE * (1 - info.pct / 100)).toFixed(2);
  const headline = info.actor === "owner"
    ? `你在途中 · 前往 ${info.destination}`
    : `前往 ${info.destination}`;
  const ctaLabel = info.actor === "companion"
    ? "去陪TA"
    : `让 ${info.roleName} 陪我出发`;

  if (!containerEl.querySelector("#hud-travel-eta-arc-fg")) {
    containerEl.innerHTML = `
      <div class="mc-hud-eta-ring" aria-hidden="true">
        <svg viewBox="0 0 36 36" width="34" height="34">
          <circle class="mc-hud-eta-arc-bg" cx="18" cy="18" r="14" />
          <circle class="mc-hud-eta-arc-fg" id="hud-travel-eta-arc-fg" cx="18" cy="18" r="14" stroke-dasharray="${ETA_RING_CIRCUMFERENCE}" stroke-dashoffset="${offset}" />
        </svg>
        <span class="mc-hud-eta-pct" id="hud-travel-eta-pct">${info.pct}%</span>
      </div>
      <div class="mc-hud-eta-body">
        <div class="mc-hud-eta-label" id="hud-travel-eta-label">${esc(headline)}</div>
        <div class="mc-hud-eta-time" id="hud-travel-eta-text">${esc(info.etaText)}</div>
      </div>
      <button type="button" class="mc-btn mc-btn-primary mc-btn-xs mc-hud-eta-cta" id="btn-hud-accompany-departure">${esc(ctaLabel)}</button>
    `;
    containerEl.querySelector("#btn-hud-accompany-departure")?.addEventListener("click", () => {
      if (containerEl._mcEtaInfo?.showAccompanyCta) onAccompanyDeparture?.(containerEl._mcEtaInfo);
    });
  } else {
    const fg = containerEl.querySelector("#hud-travel-eta-arc-fg");
    if (fg) fg.setAttribute("stroke-dashoffset", offset);
    const pctEl = containerEl.querySelector("#hud-travel-eta-pct");
    if (pctEl && pctEl.textContent !== `${info.pct}%`) pctEl.textContent = `${info.pct}%`;
    const lblEl = containerEl.querySelector("#hud-travel-eta-label");
    if (lblEl && lblEl.textContent !== headline) lblEl.textContent = headline;
    const txtEl = containerEl.querySelector("#hud-travel-eta-text");
    if (txtEl && txtEl.textContent !== info.etaText) txtEl.textContent = info.etaText;
  }
  containerEl._mcEtaInfo = info;
  const ctaBtn = containerEl.querySelector("#btn-hud-accompany-departure");
  if (ctaBtn) {
    ctaBtn.hidden = !info.showAccompanyCta;
    ctaBtn.textContent = ctaLabel;
  }
  return info;
}

// ==================== 3. 双城天气与作息同频条 ====================

function formatCityLocalTime(tzName, nowDate = new Date()) {
  if (!tzName) return "";
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: String(tzName),
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(nowDate);
  } catch (_) {
    return "";
  }
}

export function buildDualCityResonanceModel(state = {}, nowDate = new Date()) {
  if (!state || String(state.scope || "").toLowerCase() === "group") return null;
  const snap = state.scene_snapshot;
  if (!snap) return null;

  const roleName = String(snap.role_name || state.world?.role_name || "TA");
  const dArc = snap.distance_arc && typeof snap.distance_arc === "object" ? snap.distance_arc : null;
  const uHome = state.user_home && typeof state.user_home === "object" ? state.user_home : null;
  const uLive = state.user_live_context || snap.user_live_context || null;

  const ownerCity = String(uLive?.location?.city || dArc?.user_city || uHome?.city || "").trim();
  const roleCity = String(snap.city || snap.place_name || "").trim();
  if (!ownerCity && !roleCity) return null;

  const rawTzMode = String(snap.timezone_mode || dArc?.timezone_mode || state.config?.role_timezone_mode || "").trim().toLowerCase();
  const followUserTz = rawTzMode === "follow_user";
  const ownerTz = String(dArc?.user_timezone || uHome?.timezone || "Asia/Shanghai");
  const roleTz = followUserTz ? ownerTz : String(snap.timezone || "Asia/Shanghai");
  const ownerTime = formatCityLocalTime(ownerTz, nowDate);
  const rawRoleTime = String(snap.local_time_label || "").trim();
  const roleTime = followUserTz
    ? ownerTime || formatCityLocalTime(roleTz, nowDate)
    : rawRoleTime.match(/\b(\d{1,2}:\d{2})\b/)?.[1] || formatCityLocalTime(roleTz, nowDate);

  const uw = uLive?.weather || dArc?.user_weather || null;
  const rw = snap.weather || null;
  const fmtWeather = (w) => {
    if (!w || !w.condition) return "";
    const t = hasFiniteNum(w.temperature_c) ? ` ${Math.round(Number(w.temperature_c))}°C` : "";
    return `${w.condition}${t}`;
  };

  const ownerWeather = fmtWeather(uw);
  const roleWeather = fmtWeather(rw);
  const sameCity = Boolean(
    snap.same_city ||
      state.reality_care?.same_city ||
      (ownerCity && roleCity && ownerCity.replace(/市$/, "") === roleCity.replace(/市$/, ""))
  );
  const distKm = hasFiniteNum(dArc?.distance_km) ? Number(dArc.distance_km) : NaN;
  const tzDiff = hasFiniteNum(dArc?.timezone_diff_hours) ? Number(dArc.timezone_diff_hours) : NaN;
  let connector = sameCity ? "同城同频" : "双城相望";
  if (!sameCity && Number.isFinite(distKm) && distKm > 0) {
    const distLabel =
      distKm >= 1000
        ? `${Math.round(distKm).toLocaleString("en-US")} km`
        : distKm >= 100
        ? `${Math.round(distKm)} km`
        : `${distKm.toFixed(1)} km`;
    const tzLabel = Number.isFinite(tzDiff) && tzDiff !== 0 ? ` · 时差 ${tzDiff > 0 ? `+${tzDiff}` : tzDiff}h` : " · 同频时区";
    connector = `${distLabel}${tzLabel}`;
  } else if (sameCity && state.reality_care?.delta_label) {
    connector = `同城 · ${state.reality_care.delta_label}`;
  }

  const roleRoutine = String(
    snap.status === "sleeping"
      ? "安睡中"
      : snap.activity || SOLAR_PHASE_ROUTINE_ZH[snap.solar_phase] || ""
  ).trim().slice(0, 18);
  const ownerRoutine = String(
    (Array.isArray(uLive?.hud_badges) && uLive.hud_badges[0]?.label) || (ownerWeather ? "" : "本地时刻")
  ).trim().slice(0, 14);

  const uLoc = uLive?.location && typeof uLive.location === "object" ? uLive.location : null;
  const locAgeMin = Number(uLoc?.age_minutes);
  const locAge = Number(uLoc?.age_seconds);
  const locFresh = String(uLoc?.freshness || "").trim().toLowerCase();
  const isLiveLocationFresh = Boolean(
    uLive?.available && uLoc?.available && uLoc?.stale !== true && (
      locFresh === "live" || locFresh === "fresh" ||
      (Number.isFinite(locAgeMin) && locAgeMin <= 3) ||
      (Number.isFinite(locAge) && locAge <= 180) ||
      (!locFresh && !Number.isFinite(locAgeMin) && !Number.isFinite(locAge))
    )
  );
  const liveLocationSyncLabel = isLiveLocationFresh
    ? (Number.isFinite(locAgeMin) && locAgeMin >= 1
        ? `实时定位 · ${Math.round(locAgeMin)}分钟前`
        : Number.isFinite(locAge) && locAge >= 60
        ? `实时定位 · ${Math.round(locAge / 60)}分钟前`
        : "实时定位 · 刚刚同步")
    : "";

  return {
    ownerCity: ownerCity || "你的城市",
    ownerTime,
    ownerWeather,
    ownerRoutine,
    roleName,
    roleCity: roleCity || "伙伴所在",
    roleTime,
    roleWeather,
    roleRoutine,
    sameCity,
    connector,
    liveLocationSyncLabel,
  };
}

let _skyRibbonModPromise = null;

export function renderDualCityResonance(containerEl, state, opts = {}) {
  if (!containerEl || typeof document === "undefined") return null;
  const model = buildDualCityResonanceModel(state);
  if (!model) {
    containerEl.hidden = true;
    return null;
  }
  containerEl.hidden = false;

  let skySlot = containerEl.querySelector?.(".mc-dual-city-sky-slot");
  let headBadge = containerEl.querySelector?.(".mc-dual-city-badge");
  let syncPill = containerEl.querySelector?.(".mc-live-loc-sync-pill");
  if (!skySlot) {
    containerEl.innerHTML = `
      <div class="mc-dual-city-head">
        <span class="mc-dual-city-title">🌤️ 晴雨天光共鸣</span>
        <span class="mc-dual-city-head-badges">
          <span class="mc-live-loc-sync-pill" title="你的实时定位已同步至 3D 地球"${model.liveLocationSyncLabel ? "" : " hidden"}><span class="mc-live-loc-dot" aria-hidden="true"></span><span class="mc-live-loc-sync-text">${esc(model.liveLocationSyncLabel)}</span></span>
          <span class="mc-badge mc-dual-city-badge ${model.sameCity ? "mc-badge-ok" : "mc-badge-accent"}">${esc(model.connector)}</span>
        </span>
      </div>
      <div class="mc-dual-city-sky-slot">
        <div class="mc-dual-city-grid">
          <div class="mc-dual-city-col">
            <div class="mc-dual-city-who">你 · ${esc(model.ownerCity)}</div>
            <div class="mc-dual-city-meta">${esc([model.ownerTime, model.ownerWeather || model.ownerRoutine].filter(Boolean).join(" · ") || "同步中")}</div>
          </div>
          <div class="mc-dual-city-divider" aria-hidden="true">↔</div>
          <div class="mc-dual-city-col is-role">
            <div class="mc-dual-city-who">${esc(model.roleName)} · ${esc(model.roleCity)}</div>
            <div class="mc-dual-city-meta">${esc([model.roleTime, model.roleWeather, model.roleRoutine].filter(Boolean).join(" · "))}</div>
          </div>
        </div>
      </div>
    `;
    skySlot = containerEl.querySelector?.(".mc-dual-city-sky-slot");
    headBadge = containerEl.querySelector?.(".mc-dual-city-badge");
    syncPill = containerEl.querySelector?.(".mc-live-loc-sync-pill");
  } else {
    if (headBadge) {
      headBadge.className = `mc-badge mc-dual-city-badge ${model.sameCity ? "mc-badge-ok" : "mc-badge-accent"}`;
      if (headBadge.textContent !== model.connector) headBadge.textContent = model.connector;
    }
    if (syncPill) {
      syncPill.hidden = !model.liveLocationSyncLabel;
      const syncTxt = syncPill.querySelector?.(".mc-live-loc-sync-text");
      if (syncTxt && syncTxt.textContent !== model.liveLocationSyncLabel) syncTxt.textContent = model.liveLocationSyncLabel;
    }
  }

  if (skySlot) {
    skySlot._mcLatestState = state;
    skySlot._mcLatestOpts = { compact: true, hideConnector: true, ...opts };
    if (!_skyRibbonModPromise) {
      _skyRibbonModPromise = import("./sky-resonance-ribbon.js?v=1.3.0").catch(() => {
        _skyRibbonModPromise = null;
        return null;
      });
    }
    _skyRibbonModPromise.then((mod) => {
      if (mod && skySlot.isConnected !== false) {
        mod.renderSkyResonanceRibbon(skySlot, skySlot._mcLatestState || state, skySlot._mcLatestOpts || { compact: true, hideConnector: true, ...opts });
      }
    });
  }
  return model;
}
