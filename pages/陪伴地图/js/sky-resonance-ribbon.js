import { resolveUserFocusLatLng } from "./map-layer-prefs.js";
import { toggleQuickChat } from "./quick-chat-slot.js";
import { formatUnifiedTemp, resolveWeatherSourceMeta } from "./linkage-core.js";
/**
 * 陪伴地图 · 「晴雨天光共鸣带」(Dual-City Sky & Weather Resonance Ribbon)
 * ----------------------------------------------------------------------------
 * - 52px 高、严格三阶同心圆角 (--mc-r-panel / --mc-r-pill)，纯 CSS 令牌渐变（0 硬编码 #hex）。
 * - 复用内置太阳高度角天文算法与现有天气数据（0 新 API、0 额外 LLM Token）。
 * - 左端：你的城市实时天光；右端：伙伴城市实时天光；中央虚线弧标注距离与「同频」。
 * - 共鸣时刻检测：刚落地报平安 / 两城同雨 / 同赏日落 / 跨城温差 >= 12°C -> 呼吸暖光徽章，
 *   轻点直接携带双城天光上下文唤起「点哪聊哪」轻语！
 * - 严格群聊隐私隔离（group 作用域自动隐藏），全面尊重 prefers-reduced-motion 与高对比主题。
 */

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * 轻量纯前端太阳高度角估算（度，-90..+90），基于标准太阳赤纬与时角公式，零外部依赖。
 */
export function computeSolarElevationDeg(lat, lng, nowDate = new Date()) {
  if (!hasFiniteNum(lat) || !hasFiniteNum(lng)) return null;
  const nLat = Number(lat);
  const nLng = Number(lng);
  if (!Number.isFinite(nLat) || !Number.isFinite(nLng)) return null;
  const d = nowDate instanceof Date && Number.isFinite(nowDate.getTime()) ? nowDate : new Date();
  const startOfYear = Date.UTC(d.getUTCFullYear(), 0, 0);
  const dayOfYear = Math.floor((d.getTime() - startOfYear) / 86400000);
  const utcHours = d.getUTCHours() + d.getUTCMinutes() / 60 + d.getUTCSeconds() / 3600;
  const declRad = (23.44 * Math.PI / 180) * Math.sin(((2 * Math.PI) / 365) * (dayOfYear - 81));
  const solarTimeHours = (((utcHours + nLng / 15) % 24) + 24) % 24;
  const hourAngleRad = ((solarTimeHours - 12) * 15 * Math.PI) / 180;
  const latRad = (nLat * Math.PI) / 180;
  const sinAlt = Math.sin(latRad) * Math.sin(declRad) + Math.cos(latRad) * Math.cos(declRad) * Math.cos(hourAngleRad);
  return Math.asin(Math.max(-1, Math.min(1, sinAlt))) * (180 / Math.PI);
}

function getLocalHourFloat(tzName, nowDate = new Date()) {
  if (!tzName) return null;
  try {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: String(tzName),
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(nowDate);
    const hh = Number(parts.find((p) => p.type === "hour")?.value);
    const mm = Number(parts.find((p) => p.type === "minute")?.value);
    if (Number.isFinite(hh)) return (hh % 24) + (Number.isFinite(mm) ? mm / 60 : 0);
  } catch (_) {}
  return null;
}

const SOLAR_PHASE_HINT_ALIASES = Object.freeze({
  dawn: "dawn",
  morning: "morning",
  afternoon: "afternoon",
  golden_hour: "sunset",
  sunset: "sunset",
  dusk: "dusk",
  twilight: "dusk",
  blue_hour: "dusk",
  night: "night",
});

export function resolveCitySkyPhase({
  lat = null,
  lng = null,
  solarPhase = "",
  tzName = "",
  timezoneMode = "",
  followUser = false,
  fallbackPhase = "",
  nowDate = new Date(),
} = {}) {
  const rawHint = String(solarPhase || "").trim().toLowerCase();
  const hint = SOLAR_PHASE_HINT_ALIASES[rawHint] || "";
  const isFollowUser = Boolean(
    followUser || String(timezoneMode || "").trim().toLowerCase() === "follow_user"
  );
  // In follow_user mode, the role's day/night rhythm is synced to the user's
  // timezone rather than the remote city's astronomical solar elevation.
  const elev = isFollowUser ? null : computeSolarElevationDeg(lat, lng, nowDate);
  const localH = getLocalHourFloat(tzName, nowDate);

  if (hint) {
    return { phase: hint, elevationDeg: elev, localHour: localH };
  }
  if (elev !== null) {
    const isEvening = localH !== null ? localH >= 13 : true;
    if (elev <= -6) return { phase: "night", elevationDeg: elev, localHour: localH };
    if (elev <= 10) return { phase: isEvening ? "sunset" : "dawn", elevationDeg: elev, localHour: localH };
    if (elev <= 28) return { phase: isEvening ? "afternoon" : "morning", elevationDeg: elev, localHour: localH };
    return { phase: "afternoon", elevationDeg: elev, localHour: localH };
  }
  if (localH !== null) {
    if (localH >= 5 && localH < 7.5) return { phase: "dawn", elevationDeg: null, localHour: localH };
    if (localH >= 7.5 && localH < 12) return { phase: "morning", elevationDeg: null, localHour: localH };
    if (localH >= 12 && localH < 17) return { phase: "afternoon", elevationDeg: null, localHour: localH };
    if (localH >= 17 && localH < 19.5) return { phase: "sunset", elevationDeg: null, localHour: localH };
    if (localH >= 19.5 && localH < 21) return { phase: "dusk", elevationDeg: null, localHour: localH };
    return { phase: "night", elevationDeg: null, localHour: localH };
  }
  const cleanFallback = SOLAR_PHASE_HINT_ALIASES[String(fallbackPhase || "").trim().toLowerCase()] || "";
  if (cleanFallback) {
    return { phase: cleanFallback, elevationDeg: null, localHour: null };
  }
  return { phase: "afternoon", elevationDeg: null, localHour: null };
}

export function resolveSkyTokenForCity(skyPhase, weatherCond = "") {
  const cond = String(weatherCond || "").toLowerCase();
  const phase = String(skyPhase || "afternoon").toLowerCase();
  if (/雪|snow/.test(cond) && phase !== "night") return "var(--mc-sky-snow)";
  if (/雨|雷|rain|drizzle|shower|storm/.test(cond) && phase !== "night") return "var(--mc-sky-rain)";
  const map = {
    dawn: "var(--mc-sky-dawn)",
    morning: "var(--mc-sky-morning)",
    afternoon: "var(--mc-sky-afternoon)",
    sunset: "var(--mc-sky-sunset)",
    dusk: "var(--mc-sky-dusk)",
    night: "var(--mc-sky-night)",
  };
  return map[phase] || "var(--mc-sky-afternoon)";
}

function isRainyCondition(cond) {
  return /雨|雷|rain|drizzle|shower|storm/i.test(String(cond || ""));
}

function isSnowyCondition(cond) {
  return /雪|snow|sleet/i.test(String(cond || ""));
}

const hasFiniteNum = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));

function buildSkyWeatherFxSvg(model) {
  const rain = isRainyCondition(model.ownerWeatherCond) || isRainyCondition(model.roleWeatherCond);
  const snow = !rain && (isSnowyCondition(model.ownerWeatherCond) || isSnowyCondition(model.roleWeatherCond));
  const sunset = !rain && !snow && (
    model.ownerSkyPhase === "sunset" || model.roleSkyPhase === "sunset" ||
    model.ownerSkyPhase === "dawn" || model.roleSkyPhase === "dawn"
  );
  if (rain) {
    return `<svg class="mc-sky-fx-svg" viewBox="0 0 360 52" preserveAspectRatio="none" aria-hidden="true">
      <line class="mc-sky-fx-rain" x1="94" y1="6" x2="88" y2="20" />
      <line class="mc-sky-fx-rain" x1="196" y1="8" x2="190" y2="22" />
      <line class="mc-sky-fx-rain" x1="278" y1="5" x2="272" y2="19" />
    </svg>`;
  }
  if (snow) {
    return `<svg class="mc-sky-fx-svg" viewBox="0 0 360 52" preserveAspectRatio="none" aria-hidden="true">
      <circle class="mc-sky-fx-snow" cx="86" cy="12" r="1.7" />
      <circle class="mc-sky-fx-snow" cx="158" cy="18" r="1.4" />
      <circle class="mc-sky-fx-snow" cx="226" cy="11" r="1.8" />
      <circle class="mc-sky-fx-snow" cx="292" cy="16" r="1.5" />
    </svg>`;
  }
  if (sunset) {
    const cx = model.roleSkyPhase === "sunset" || model.roleSkyPhase === "dawn" ? 318 : 42;
    return `<svg class="mc-sky-fx-svg" viewBox="0 0 360 52" preserveAspectRatio="none" aria-hidden="true">
      <ellipse class="mc-sky-fx-glow" cx="${cx}" cy="46" rx="76" ry="26" />
    </svg>`;
  }
  return "";
}

function formatHHMM(tzName, nowDate = new Date()) {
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

/**
 * 识别 4 类「晴雨天光共鸣时刻」（优先级：刚落地报平安 > 两城同雨 > 同赏日落 > 温差 >= 12°C）。
 */
export function detectSkyResonanceMoment(model = {}, state = {}) {
  const snap = state?.scene_snapshot || {};
  const uTravel = state?.user_live_context?.travel || snap?.user_live_context?.travel || {};
  const justLanded = snap.just_arrived || snap.arrival_just_completed || snap.status === "arrived";
  if (!justLanded && uTravel.current_phase === "arrived") {
    return {
      kind: "just_landed", icon: "🛬", label: "我已抵达 · 报平安",
      promptHint: "我刚平安抵达" + (model.ownerCity || "") + "，和伙伴聊聊此刻的感受",
    };
  }
  if (justLanded) {
    return {
      kind: "just_landed",
      icon: "🛬",
      label: "刚落地报平安",
      promptHint: `${model.roleName}刚平安抵达${model.roleCity}，和TA聊聊落地这一刻的天色与心情`,
    };
  }
  if (isRainyCondition(model.ownerWeatherCond) && isRainyCondition(model.roleWeatherCond)) {
    return {
      kind: "shared_rain",
      icon: "🌧️",
      label: "两城同雨",
      promptHint: `${model.ownerCity}和${model.roleCity}此刻都在下雨，听着同一场雨轻声聊几句`,
    };
  }
  const sunsetPhases = new Set(["sunset", "dusk"]);
  if (sunsetPhases.has(model.ownerSkyPhase) && sunsetPhases.has(model.roleSkyPhase)) {
    return {
      kind: "shared_sunset",
      icon: "🌅",
      label: "同赏日落",
      promptHint: `${model.ownerCity}与${model.roleCity}正一起迎来日落暮色，分享此刻的晚霞`,
    };
  }
  if (Number.isFinite(model.ownerTemp) && Number.isFinite(model.roleTemp)) {
    const gap = Math.abs(Math.round(model.ownerTemp) - Math.round(model.roleTemp));
    if (gap >= 12) {
      return {
        kind: "temp_gap",
        icon: "🧣",
        label: `温差 ${gap}°C`,
        promptHint: `${model.ownerCity}（${Math.round(model.ownerTemp)}°C）与${model.roleCity}（${Math.round(model.roleTemp)}°C）温差达 ${gap}°C，提醒彼此添减衣物`,
      };
    }
  }
  return null;
}

/**
 * 构建晴雨天光共鸣带数据模型（群聊严格返回 null，零隐私泄漏）。
 */
export function buildSkyResonanceRibbonModel(state = {}, nowDate = new Date()) {
  if (!state || String(state.scope || "").toLowerCase() === "group") return null;
  const snap = state.scene_snapshot;
  if (!snap || typeof snap !== "object") return null;

  const roleName = String(snap.role_name || state.world?.role_name || "伙伴").trim() || "伙伴";
  const dArc = snap.distance_arc && typeof snap.distance_arc === "object" ? snap.distance_arc : {};
  const uHome = state.user_home && typeof state.user_home === "object" ? state.user_home : {};
  const uLive = state.user_live_context || snap.user_live_context || {};

  const focus = resolveUserFocusLatLng(state);
  const ownerCity = String(focus?.city || (uHome.city_configured !== false && uHome.freshness !== "revoked" && !uHome.source ? uHome.city : "") || "").trim();
  const roleCity = String(snap.city || snap.place_name || "").trim();
  if (!ownerCity && !roleCity) return null;

  const rawTzMode = String(
    snap.timezone_mode ||
    dArc.timezone_mode ||
    state.config?.role_timezone_mode ||
    ""
  ).trim().toLowerCase();
  const followUserTz = rawTzMode === "follow_user";

  const ownerTz = String(dArc.user_timezone || uHome.timezone || "Asia/Shanghai");
  const roleTz = followUserTz
    ? ownerTz
    : String(snap.timezone || "Asia/Shanghai");
  const ownerTime = formatHHMM(ownerTz, nowDate);
  const rawRoleTime = String(snap.local_time_label || "").trim();
  // 同频模式（follow_user）下伙伴时钟与用户时钟共用同一前端实时分钟时钟，彻底消灭 21:15 vs 21:14 差 1 分钟穿帮
  const roleTime = followUserTz
    ? ownerTime || formatHHMM(roleTz, nowDate)
    : rawRoleTime.match(/\b(\d{1,2}:\d{2})\b/)?.[1] || formatHHMM(roleTz, nowDate);

  const uw = uLive?.weather || dArc.user_weather || {};
  const rw = snap.weather || {};
  const ownerWeatherCond = String(uw.condition || "").trim();
  const roleWeatherCond = String(rw.condition || "").trim();
  const ownerTemp = hasFiniteNum(uw.temperature_c) ? Number(uw.temperature_c) : null;
  const roleTemp = hasFiniteNum(rw.temperature_c) ? Number(rw.temperature_c) : null;

  const ownerLat = focus?.lat;
  const ownerLng = focus?.lng;
  const roleLat = snap.latitude ?? null;
  const roleLng = snap.longitude ?? null;

  const ownerSky = resolveCitySkyPhase({ lat: ownerLat, lng: ownerLng, tzName: ownerTz, nowDate });
  const roleSky = resolveCitySkyPhase({
    lat: roleLat,
    lng: roleLng,
    solarPhase: snap.solar_phase || "",
    tzName: roleTz,
    timezoneMode: rawTzMode,
    followUser: followUserTz,
    fallbackPhase: followUserTz ? ownerSky.phase : "",
    nowDate,
  });

  const leftColorToken = resolveSkyTokenForCity(ownerSky.phase, ownerWeatherCond);
  const rightColorToken = resolveSkyTokenForCity(roleSky.phase, roleWeatherCond);
  const midColorToken = `color-mix(in srgb, ${leftColorToken} 50%, ${rightColorToken})`;

  const sameCity = Boolean(
    snap.same_city ||
    state.reality_care?.same_city ||
    (ownerCity && roleCity && ownerCity.replace(/市$/, "") === roleCity.replace(/市$/, ""))
  );
  const distKm = hasFiniteNum(dArc.distance_km) ? Number(dArc.distance_km) : NaN;
  const tzDiff = hasFiniteNum(dArc.timezone_diff_hours) ? Number(dArc.timezone_diff_hours) : NaN;

  let connector = "同频相伴";
  if (sameCity) {
    connector = "同城 · 同频";
  } else if (Number.isFinite(distKm) && distKm > 0) {
    const distStr = distKm >= 1000 ? `${Math.round(distKm).toLocaleString("en-US")} km` : distKm >= 100 ? `${Math.round(distKm)} km` : `${distKm.toFixed(1)} km`;
    const tzStr = followUserTz || !Number.isFinite(tzDiff) || tzDiff === 0 ? "同频" : `${tzDiff > 0 ? `+${tzDiff}` : tzDiff}h`;
    connector = `${distStr} · ${tzStr}`;
  } else if (followUserTz) {
    connector = "双城 · 同频";
  }

  const ownerTempStr = formatUnifiedTemp(ownerTemp);
  const roleTempStr = formatUnifiedTemp(roleTemp);
  const ownerWeatherSource = resolveWeatherSourceMeta(uw);
  const roleWeatherSource = resolveWeatherSourceMeta(rw);

  const model = {
    roleName,
    ownerCity: ownerCity || "你的城市",
    roleCity: roleCity || "伙伴所在",
    ownerTime,
    roleTime,
    ownerWeatherCond,
    roleWeatherCond,
    ownerTemp,
    roleTemp,
    ownerWeatherSource: ownerWeatherSource.code,
    ownerWeatherSourceLabel: ownerWeatherSource.label,
    roleWeatherSource: roleWeatherSource.code,
    roleWeatherSourceLabel: roleWeatherSource.label,
    ownerMeta: [ownerTime, ownerWeatherCond, ownerTempStr].filter(Boolean).join(" · "),
    roleMeta: [
      roleTime,
      roleWeatherCond,
      roleTempStr,
      roleWeatherSource.isFallback ? "估算" : "",
    ]
      .filter(Boolean)
      .join(" · "),
    ownerSkyPhase: ownerSky.phase,
    roleSkyPhase: roleSky.phase,
    ownerElevationDeg: ownerSky.elevationDeg,
    roleElevationDeg: roleSky.elevationDeg,
    leftColorToken,
    midColorToken,
    rightColorToken,
    sameCity,
    connector,
  };
  model.resonance = detectSkyResonanceMoment(model, state);
  return model;
}

/**
 * 渲染 52px「晴雨天光共鸣带」，轻点共鸣徽章或丝带即携带天光上下文唤起「点哪聊哪」。
 */
export function renderSkyResonanceRibbon(
  containerEl,
  state,
  { onOpenQuickChat = null, apiClient = null, store = null, onToast = null, compact = false, hideConnector = false } = {}
) {
  if (!containerEl || typeof document === "undefined") return null;
  const model = buildSkyResonanceRibbonModel(state);
  if (!model) {
    containerEl.hidden = true;
    containerEl.innerHTML = "";
    return null;
  }
  containerEl.hidden = false;

  const badgeHtml = model.resonance
    ? `<span class="mc-sky-ribbon-badge" data-resonance-kind="${esc(model.resonance.kind)}">${esc(model.resonance.icon)} ${esc(model.resonance.label)}</span>`
    : "";

  let wrap = containerEl.querySelector(".mc-sky-ribbon-wrap");
  if (!wrap) {
    containerEl.innerHTML = `<div class="mc-sky-ribbon-wrap">
      <button type="button" class="mc-sky-ribbon" aria-label="双城晴雨天光共鸣带，点击轻声聊两城天色"></button>
      <div class="mc-sky-ribbon-qc-slot"></div>
    </div>`;
    wrap = containerEl.querySelector(".mc-sky-ribbon-wrap");
  }

  const btn = wrap.querySelector(".mc-sky-ribbon");
  const qcSlot = wrap.querySelector(".mc-sky-ribbon-qc-slot");
  const containerWidth = Number(containerEl.clientWidth || containerEl.getBoundingClientRect?.().width || 0);
  const isNarrow = Boolean(
    compact ||
      (containerWidth > 0 && containerWidth <= 340) ||
      (containerWidth === 0 && typeof window !== "undefined" && window.innerWidth > 0 && window.innerWidth <= 400)
  );
  const omitConnector = Boolean(hideConnector || isNarrow);
  const hasResonance = Boolean(badgeHtml);
  btn.classList?.toggle?.("is-compact", isNarrow);
  btn.classList?.toggle?.("is-split-clean", omitConnector);
  btn.classList?.toggle?.("has-resonance", hasResonance);
  btn.style.setProperty("--mc-ribbon-left", model.leftColorToken);
  btn.style.setProperty("--mc-ribbon-mid", model.midColorToken);
  btn.style.setProperty("--mc-ribbon-right", model.rightColorToken);
  btn.dataset.ownerSky = model.ownerSkyPhase;
  btn.dataset.roleSky = model.roleSkyPhase;

  const shortRole = model.roleName.length > 4 ? model.roleName.slice(0, 4) : model.roleName;
  const leftCityLabel = isNarrow ? (model.sameCity ? `你 · ${model.ownerCity}` : model.ownerCity) : `你 · ${model.ownerCity}`;
  const rightCityLabel = isNarrow ? (model.sameCity ? `${shortRole} · ${model.roleCity}` : model.roleCity) : `${model.roleName} · ${model.roleCity}`;
  const srcSuffix = model.roleWeatherSourceLabel ? `（${model.roleWeatherSourceLabel}）` : "";
  btn.title = `你（${model.ownerCity} ${model.ownerMeta}）↔ ${model.roleName}（${model.roleCity} ${model.roleMeta}${srcSuffix}）`;

  const sig = `${isNarrow ? "1" : "0"}|${omitConnector ? "1" : "0"}|${leftCityLabel}|${model.ownerMeta}|${model.connector}|${model.resonance?.kind || ""}|${model.resonance?.label || ""}|${rightCityLabel}|${model.roleMeta}|${model.ownerSkyPhase}|${model.roleSkyPhase}|${model.ownerWeatherCond}|${model.roleWeatherCond}`;
  if (btn.dataset.skySig !== sig) {
    btn.dataset.skySig = sig;
    const fxSvg = buildSkyWeatherFxSvg(model);
    const arcSvg = omitConnector
      ? `<svg class="mc-sky-ribbon-arc-svg is-bridge" viewBox="0 0 360 52" preserveAspectRatio="none" aria-hidden="true">
          <path class="mc-sky-ribbon-arc-path" d="M 134 18 Q 180 6 226 18" />
          <circle class="mc-sky-ribbon-arc-dot" cx="134" cy="18" r="1.8" />
          <circle class="mc-sky-ribbon-arc-dot" cx="226" cy="18" r="1.8" />
        </svg>`
      : `<svg class="mc-sky-ribbon-arc-svg" viewBox="0 0 360 52" preserveAspectRatio="none" aria-hidden="true">
          <path class="mc-sky-ribbon-arc-path" d="M 96 42 Q 180 8 264 42" />
        </svg>`;
    const centerHtml = omitConnector
      ? hasResonance
        ? `<span class="mc-sky-ribbon-center is-badge-row">${badgeHtml}</span>`
        : ""
      : `<span class="mc-sky-ribbon-center">
          <span class="mc-sky-ribbon-connector">${esc(model.connector)}</span>
          ${badgeHtml}
        </span>`;
    btn.innerHTML = `
      ${fxSvg}
      ${arcSvg}
      <span class="mc-sky-ribbon-side">
        <span class="mc-sky-ribbon-city">${esc(leftCityLabel)}</span>
        <span class="mc-sky-ribbon-meta">${esc(model.ownerMeta || "本地天光")}</span>
      </span>
      ${centerHtml}
      <span class="mc-sky-ribbon-side is-role">
        <span class="mc-sky-ribbon-city">${esc(rightCityLabel)}</span>
        <span class="mc-sky-ribbon-meta">${esc(model.roleMeta || "此刻天光")}</span>
      </span>
    `;
  }

  btn._mcSkyModel = model;
  btn._mcSkyTarget = store?.target;
  if (!btn._mcSkyBound) {
    btn._mcSkyBound = true;
    btn.addEventListener("click", () => {
      if (!btn.isConnected || (store && (btn._mcSkyTarget !== store.target || store.state.scope !== "private"))) return;
      if (typeof window !== "undefined") window.McAndroidBridge?.triggerHaptic?.("light");
      const m = btn._mcSkyModel || model;
      const summary = m.resonance
        ? `${m.resonance.icon} ${m.resonance.label}：${m.resonance.promptHint}`
        : `两城天光共鸣（${m.connector}）：你（${m.ownerCity} ${m.ownerMeta}）↔ ${m.roleName}（${m.roleCity} ${m.roleMeta}）`;
      const ctx = {
        surface: "scene",
        kind: "sky_resonance",
        landmark_name: `${m.ownerCity} ↔ ${m.roleCity}`,
        city: m.roleCity,
        resonance_kind: m.resonance?.kind || "sky_ribbon",
        resonance_label: m.resonance?.label || m.connector,
        summary,
      };
      if (typeof onOpenQuickChat === "function" && onOpenQuickChat(ctx)) return;
      if (typeof window !== "undefined") {
        if (window.McAndroidBridge?.openQuickChat?.(ctx)) return;
        const nb = window.CompanionAndroidBridge;
        if (nb && typeof nb.openQuickChat === "function") {
          try { nb.openQuickChat(JSON.stringify(ctx)); return; } catch (_) {}
        }
      }
      if (!qcSlot) return;
      void toggleQuickChat(qcSlot, btn, () => import("./quick-chat-composer.js?v=1.1.0"), {
        context: ctx,
        apiClient: apiClient || undefined,
        store,
        onToast,
        placeholder: m.resonance
          ? `${m.resonance.icon} 趁着「${m.resonance.label}」和${m.roleName}说一句…`
          : `和${m.roleName}聊聊两座城此刻的天色…`,
      });
    });
  }
  return model;
}
