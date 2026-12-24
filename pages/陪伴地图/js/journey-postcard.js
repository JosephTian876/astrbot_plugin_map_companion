/**
 * 陪伴地图 · 「时光明信片 · 旅途微缩绘卷」(Journey Postcard · 懒加载模块)
 * ----------------------------------------------------------------------------
 * - 0 首屏 JS 负担（由 travel-album.js 按需动态 import），0 额外 LLM Token，0 硬编码 #hex。
 * - 正面：场景画作（带破图回退）或纯前端手绘微缩路径弧线 SVG + 双色地理邮戳 + 宋体心声。
 * - 背面：弹簧物理 3D 翻面 + 桌面 ±3° 微倾纸纹柔光 + 两城气温对照 + 真实 MC/本地回忆摘要
 *   （支持「换一条回忆」切换，群聊严格屏蔽私密信息）+ 齿孔双头像联名邮票。
 * - 一键冲印 1200×900 高清 PNG（Emoji 安全折行 + 背面双圆形头像邮票与双色邮戳），
 *   优先调用 M-1 原生 CompanionAndroidBridge.downloadImage 并避免双 Toast。
 */

import { roleMonogram } from "./avatar-state.js";
import { albumDate, fittedText, graphemes, sliceCodePoints, wrapCanvasLines } from "./postcard-text.js";
import { store } from "./state-store.js";
import { requestImageDownload } from "./android-bridge-helpers.js";
import { locationPair } from "./transit-progress.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { isImeEventGuarded } from "./ime-guard.js";

const hasFiniteNum = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));

let _activeClose = null;

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export { graphemes, wrapCanvasLines };

function formatCoordCompact(lat, lng) {
  if (!hasFiniteNum(lat) || !hasFiniteNum(lng)) return "";
  const nLat = Number(lat);
  const nLng = Number(lng);
  const ns = nLat >= 0 ? "N" : "S";
  const ew = nLng >= 0 ? "E" : "W";
  return `${Math.abs(nLat).toFixed(2)}°${ns} ${Math.abs(nLng).toFixed(2)}°${ew}`;
}

function resolveWeatherEmoji(text) {
  const s = String(text || "").toLowerCase();
  if (/雷|storm|thunder/.test(s)) return "⛈️";
  if (/雪|snow/.test(s)) return "❄️";
  if (/雨|rain|drizzle|shower|storm/.test(s)) return "🌧️";
  if (/雾|fog|mist|haze/.test(s)) return "🌫️";
  if (/云|阴|cloud|overcast/.test(s)) return "⛅";
  if (/夜|night/.test(s)) return "🌙";
  return /晴|sunny|clear/.test(s) ? "☀️" : "";
}

const WEATHER_TEMP_RE = /([+-]?\d+(?:\.\d+)?)\s*(?:°\s*[cC]|℃)/;
const WEATHER_TEMP_STRIP_RE = /(?:[·•|\-\s]*)([+-]?\d+(?:\.\d+)?)\s*(?:°\s*[cC]|℃)/g;

export function parseWeatherConditionAndTemp(rawText, explicitTempNum, fallbackCond = "") {
  const raw = String(rawText || "").trim();
  const match = WEATHER_TEMP_RE.exec(raw);
  const parsedNum = match && Number.isFinite(Number(match[1])) ? Math.round(Number(match[1])) : null;
  const tempNum = explicitTempNum !== null && explicitTempNum !== undefined && Number.isFinite(Number(explicitTempNum))
    ? Math.round(Number(explicitTempNum))
    : parsedNum;
  const stripped = raw
    .replace(WEATHER_TEMP_STRIP_RE, "")
    .replace(/^[·•|\s]+|[·•|\s]+$/g, "")
    .trim();
  const cond = stripped || fallbackCond;
  const tempStr = tempNum !== null ? `${tempNum}°C` : "";
  const label = [cond, tempStr].filter(Boolean).join(" ");
  return { cond, tempNum, tempStr, label };
}

export function formatPostcardTempCompare(tempStr, cond) {
  const cleanTemp = String(tempStr || "").trim();
  const cleanCond = String(cond || "").trim();
  const parts = [];
  if (cleanTemp && cleanTemp !== "--°C") parts.push(cleanTemp);
  if (cleanCond) parts.push(cleanCond);
  return parts.length ? parts.join(" · ") : "--°C";
}

function formatDistanceLabel(km) {
  if (!hasFiniteNum(km)) return "";
  const n = Number(km);
  if (n <= 0) return "";
  return n >= 100 ? `${Math.round(n)} km` : `${n.toFixed(1)} km`;
}

function collectPlaceMemoryCandidates(entry, state, { placeId, city, placeName, exact }) {
  const rawCaps = Array.isArray(state?.memory_capsules) ? state.memory_capsules : [];
  const rawLocal = Array.isArray(state?.place_memories) ? state.place_memories : [];
  const norm = (s) => String(s || "").trim().toLowerCase().replace(/市$/, "");
  const targetPid = String(placeId || "").trim();
  const targetCity = norm(city);
  const targetPlace = norm(placeName);

  const scored = [];
  const seenText = new Set();
  const seenId = new Set();

  const ingest = (m, defaultSource) => {
    if (!m || typeof m !== "object") return;
    if (String(m.visibility || "").toLowerCase() === "hidden") return;
    const mid = String(m.memory_id || m.id || "").trim();
    const title = String(m.title || "").trim();
    const body = String(m.content || m.summary || m.text || m.excerpt || "").trim();
    const text = body || title;
    if (!text) return;
    const textKey = text.slice(0, 64);
    if ((mid && seenId.has(mid)) || seenText.has(textKey)) return;

    const mPid = String(m.place_id || m.geo_place_id || m.metadata?.geo_place_id || "").trim();
    const mCity = norm(m.city || m.geo_city || m.metadata?.geo_city || "");
    const mPlace = norm(m.place_name || m.geo_place_name || m.metadata?.geo_place_name || "");
    const pidMatch = Boolean(targetPid && mPid && mPid === targetPid);
    const placeMatch = Boolean(targetPlace && mPlace && (mPlace === targetPlace || mPlace.includes(targetPlace) || targetPlace.includes(mPlace)));
    const cityMatch = Boolean(targetCity && mCity && (mCity === targetCity || mCity.includes(targetCity)));
    const textMention = Boolean((targetPlace && text.toLowerCase().includes(targetPlace)) || (targetCity && text.toLowerCase().includes(targetCity)));

    if (exact && (!pidMatch || mCity && targetCity && mCity !== targetCity)) return;
    if (!pidMatch && !placeMatch && !cityMatch && !textMention) return;

    const src = String(m.source || defaultSource || "").trim().toLowerCase();
    const isMc = src === "memory_companion" || src === "mc" || String(m.source_plugin || "").includes("memory_companion");
    let score = 0;
    if (isMc) score += 100;
    if (pidMatch) score += 50;
    else if (placeMatch) score += 35;
    else if (cityMatch) score += 20;
    else score += 10;

    if (mid) seenId.add(mid);
    seenText.add(textKey);
    const formatted = title && body && !body.includes(title) ? `${title} · ${body}` : text;
    scored.push({
      id: mid || `mem_${scored.length}`,
      title,
      text: sliceCodePoints(formatted, 220),
      source: isMc ? "memory_companion" : (src || "local"),
      date: albumDate(m.created_at || m.timestamp).stampDate,
      score,
    });
  };

  for (const c of rawCaps) ingest(c, "memory_companion");
  for (const lm of rawLocal) ingest(lm, "local");
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, 8);
}

/**
 * 从旅途手账条目与当前 SceneSnapshot 组装零 Token 时光明信片数据模型。
 * - 群聊（state.scope === "group"）严格屏蔽主人城市/天气/头像与私密记忆胶囊。
 * - 私聊自动按 place_id / city 匹配 memory_capsules（优先 memory_companion）与 place_memories。
 */
export function buildJourneyPostcardModel(entry = {}, state = {}) {
  const isGroup = String(state?.scope || "").trim().toLowerCase() === "group";
  const historic = entry.snapshot_source !== "current";
  const snap = !historic && state?.scene_snapshot && typeof state.scene_snapshot === "object" ? state.scene_snapshot : {};
  const singleCity = isGroup || historic;
  const dArc = !isGroup && snap.distance_arc && typeof snap.distance_arc === "object" ? snap.distance_arc : {};
  const uHome = !singleCity && state?.user_home && typeof state.user_home === "object" ? state.user_home : {};
  const uLive = !singleCity ? (state?.user_live_context || snap.user_live_context || {}) : {};

  const roleName = String(entry.role_name || snap.role_name || state?.world?.role_name || "伙伴").trim() || "伙伴";
  const placeId = String(entry.place_id || snap.place_id || "").trim();
  const placeName = String(entry.place_name || snap.place_name || "旅途驿站").replace(/^在途\s*·\s*前往\s*/, "").trim() || "旅途驿站";
  const city = sliceCodePoints(String(entry.city || snap.city || placeName).trim(), 16) || "旅途驿站";
  const rawFromCity = String(
    entry.from_city || entry.origin_city || snap.transit?.from_place_name || (!isGroup ? (uLive?.location?.city || uHome?.city || "") : "")
  ).trim();
  const fromCity = sliceCodePoints(rawFromCity, 16);
  const { stampDate } = albumDate(entry.created_at || snap.updated_at);

  const transitMode = entry.transit_mode || entry.active_leg_mode || entry.mode || snap.transit?.active_leg_mode || snap.transit?.mode || "";
  const transitMeta = resolveTransitModeMeta(transitMode);

  const roleWeatherObj = snap.weather && typeof snap.weather === "object" ? snap.weather : {};
  const roleExplicitTemp = hasFiniteNum(entry.temperature_c)
    ? Math.round(Number(entry.temperature_c))
    : (hasFiniteNum(roleWeatherObj.temperature_c) ? Math.round(Number(roleWeatherObj.temperature_c)) : null);
  const roleWeatherParsed = parseWeatherConditionAndTemp(
    entry.weather_label || entry.weather_text || roleWeatherObj.condition || "",
    roleExplicitTemp,
    ""
  );
  const roleCond = roleWeatherParsed.cond;
  const roleTempStr = roleWeatherParsed.tempStr;

  const ownerCity = singleCity
    ? ""
    : (sliceCodePoints(String(uLive?.location?.city || dArc.user_city || uHome.city || "你的城市").trim(), 16) || "你的城市");
  const ownerWeatherObj = isGroup ? {} : (uLive?.weather || dArc.user_weather || {});
  const ownerExplicitTemp = !isGroup && hasFiniteNum(ownerWeatherObj.temperature_c) ? Math.round(Number(ownerWeatherObj.temperature_c)) : null;
  const ownerWeatherParsed = singleCity
    ? { cond: "", tempStr: "", label: "" }
    : parseWeatherConditionAndTemp(ownerWeatherObj.condition || "", ownerExplicitTemp, "");
  const ownerCond = ownerWeatherParsed.cond;
  const ownerTempStr = ownerWeatherParsed.tempStr;

  const recorded = locationPair(entry.capture?.lat, entry.capture?.lng) || locationPair(entry.lat, entry.lng);
  const place = placeId && state.places?.find?.(p => p.place_id === placeId && (!entry.city || p.city === entry.city));
  const reference = !entry.capture?.en_route && !entry.is_commute && locationPair(place?.lat, place?.lng);
  const point = recorded || locationPair(snap.latitude, snap.longitude) || reference;
  const coordsText = point ? (!historic || recorded ? "" : "地标参考 ") + formatCoordCompact(point.lat, point.lng) : "";
  const distanceKm = isGroup
    ? null
    : (hasFiniteNum(entry.distance_km) ? Number(entry.distance_km) : (hasFiniteNum(dArc.distance_km) ? Number(dArc.distance_km) : null));
  const distanceText = formatDistanceLabel(distanceKm);

  const whisper = sliceCodePoints(
    String(entry.caption || entry.mood_summary || snap.status_line || `抵达${placeName}的这一刻，风里都是你的名字。`).trim(),
    120
  );

  const memoryCandidates = isGroup || historic && !placeId ? [] :
    collectPlaceMemoryCandidates(entry, state, { placeId, city, placeName, exact: historic });
  const explicitMem = String(entry.memory_summary || "").trim();
  if (!isGroup && explicitMem && !memoryCandidates.some((c) => c.text === explicitMem)) {
    memoryCandidates.unshift({ id: "entry_summary", title: "", text: sliceCodePoints(explicitMem, 220), source: "entry", date: stampDate, score: 999 });
  }
  const primaryMem = memoryCandidates[0] || null;
  const memoryNote = sliceCodePoints(
    String(
      explicitMem ||
      (historic ? entry.caption || entry.mood_summary : "") || primaryMem?.text ||
      entry.mood_summary ||
      entry.caption ||
      snap.activity ||
      `在${city}记下这段并肩时光。`
    ).trim(),
    220
  );

  return {
    entryId: String(entry.entry_id || `milestone_${stampDate}`),
    placeId,
    isGroup, singleCity, historic,
    roleName,
    placeName,
    city,
    fromCity: fromCity && fromCity !== city ? fromCity : (ownerCity || "启程地"),
    stampDate,
    coordsText,
    distanceKm,
    distanceText,
    weatherIcon: roleCond ? resolveWeatherEmoji(roleCond) : "",
    roleWeatherLabel: roleWeatherParsed.label || "天气未记录",
    roleTempStr: roleTempStr || "--°C",
    roleCond,
    ownerCity,
    ownerWeatherLabel: singleCity ? "" : (ownerWeatherParsed.label || [ownerCond || "同步中", ownerTempStr].filter(Boolean).join(" ")),
    ownerTempStr: singleCity ? "" : (ownerTempStr || "--°C"),
    ownerCond: singleCity ? "" : ownerCond,
    moodLabel: String(entry.mood_label || snap.mood_label || "").trim(),
    transitMeta,
    artSrc: String(entry.data_url || entry.image_url || "").trim(),
    roleAvatarSrc: String(state?.resolvedAvatarSrc || "").trim(),
    ownerAvatarSrc: singleCity ? "" : String(state?.resolvedUserAvatarSrc || "").trim(),
    whisper,
    memoryNote,
    memoryCandidates,
    memorySource: primaryMem?.source || "",
    isMilestone: Boolean(entry.is_milestone || entry.is_commute || (hasFiniteNum(distanceKm) && distanceKm >= 5)),
  };
}

/**
 * 若当前快照处于跨城抵达/刚结束行程或存在有效地点，直接零成本合成一张纪念时光明信片。
 */
export function buildMilestonePostcardFromSnapshot(state = {}) {
  const snap = state?.scene_snapshot;
  if (!snap || typeof snap !== "object") return null;
  const distKm = hasFiniteNum(snap.distance_arc?.distance_km) ? Number(snap.distance_arc.distance_km) : null;
  const entry = {
    snapshot_source: "current",
    entry_id: `snap_${snap.place_id || "now"}`,
    place_id: snap.place_id || "",
    role_name: snap.role_name,
    place_name: snap.place_name || "此刻驿站",
    city: snap.city || snap.place_name || "此刻城市",
    weather_label: snap.weather?.condition || "",
    temperature_c: snap.weather?.temperature_c,
    mood_label: snap.mood_label || "",
    caption: snap.status_line || snap.activity || "",
    lat: snap.latitude,
    lng: snap.longitude,
    distance_km: distKm,
    transit_mode: snap.transit?.active_leg_mode || snap.transit?.mode || "",
    image_url: state?.resolvedSceneArtSrc || snap.backdrop_url || "",
    created_at: snap.updated_at || new Date().toISOString(),
    is_milestone: true,
  };
  return buildJourneyPostcardModel(entry, state);
}

/**
 * 纯前端手绘微缩路径弧线 SVG（无场景图或破图回退时呈现纸感地理绘卷，0 #hex）。
 */
export function buildMiniatureRouteSvg(model) {
  const fromLbl = esc(model.fromCity || "启程地");
  const toLbl = esc(model.city || model.placeName || "目的地");
  const distLbl = esc(model.distanceText || model.transitMeta?.label || "旅途足迹");
  const ico = esc(model.transitMeta?.icon || "🧭");
  return `<svg class="mc-jp-route-svg" viewBox="0 0 640 340" role="img" aria-label="旅途微缩路径绘卷">
    <defs>
      <pattern id="mc-jp-grid" width="32" height="32" patternUnits="userSpaceOnUse">
        <path d="M 32 0 L 0 0 0 32" fill="none" stroke="var(--mc-map-grid)" stroke-width="1"/>
      </pattern>
    </defs>
    <rect width="640" height="340" fill="var(--mc-indoor-bg)" />
    <rect width="640" height="340" fill="url(#mc-jp-grid)" />
    <path d="M 0 260 Q 170 225 320 250 T 640 230 L 640 340 L 0 340 Z" fill="var(--mc-map-land)" opacity="0.65" />
    <path d="M 110 218 Q 320 68 530 198" fill="none" stroke="var(--mc-map-arc)" stroke-width="3" stroke-dasharray="7 6" stroke-linecap="round" />
    <circle cx="110" cy="218" r="7" fill="var(--mc-surface)" stroke="var(--mc-map-distance)" stroke-width="3" />
    <circle cx="530" cy="198" r="8" fill="var(--mc-accent)" stroke="var(--mc-surface)" stroke-width="3" />
    <g transform="translate(320 116)">
      <rect x="-56" y="-16" width="112" height="28" rx="14" fill="var(--mc-surface)" stroke="var(--mc-line-firm)" />
      <text x="0" y="3" text-anchor="middle" fill="var(--mc-text-strong)" font-size="12" font-family="var(--mc-font-sans)">${ico} ${distLbl}</text>
    </g>
    <text x="110" y="246" text-anchor="middle" fill="var(--mc-text-soft)" font-size="13" font-family="var(--mc-font-serif)">${fromLbl}</text>
    <text x="530" y="228" text-anchor="middle" fill="var(--mc-text-strong)" font-size="14" font-weight="700" font-family="var(--mc-font-serif)">${toLbl}</text>
  </svg>`;
}

/**
 * 双色地理邮戳 SVG（自动跟随 6 套官方主题令牌：外环 --mc-risk，内文 --mc-accent-ink）。
 */
export function buildDualTonePostmarkSvg(model) {
  const city = esc(sliceCodePoints(model.city || "驿站", 7));
  const date = esc(model.stampDate || "");
  const sub = esc(model.distanceText || sliceCodePoints(model.coordsText, 15) || "JOURNEY");
  const wIco = esc(model.weatherIcon || "");
  return `<svg class="mc-jp-postmark" viewBox="0 0 120 120" aria-hidden="true">
    <g transform="rotate(-11 60 60)">
      <circle cx="60" cy="60" r="52" fill="var(--mc-veil)" stroke="var(--mc-risk)" stroke-width="2.4" />
      <circle cx="60" cy="60" r="44" fill="none" stroke="var(--mc-accent)" stroke-width="1.2" stroke-dasharray="4 3" />
      <path d="M 18 46 Q 60 40 102 46" fill="none" stroke="var(--mc-risk)" stroke-width="1" opacity="0.65" />
      <path d="M 18 74 Q 60 80 102 74" fill="none" stroke="var(--mc-risk)" stroke-width="1" opacity="0.65" />
      <text x="60" y="35" text-anchor="middle" fill="var(--mc-risk)" font-size="11.5" font-weight="700" font-family="var(--mc-font-serif)">${wIco} ${city}</text>
      <text x="60" y="64" text-anchor="middle" fill="var(--mc-accent-ink)" font-size="11" font-weight="700" font-family="var(--mc-font-mono)">${date}</text>
      <text x="60" y="90" text-anchor="middle" fill="var(--mc-risk)" font-size="8.5" font-family="var(--mc-font-mono)">${sub}</text>
    </g>
  </svg>`;
}

function readThemePalette() {
  const fallback = {
    paper: "rgb(247, 242, 231)",
    paperSoft: "rgb(249, 246, 239)",
    border: "rgb(183, 158, 124)",
    inkStrong: "rgb(40, 37, 32)",
    inkSoft: "rgb(109, 103, 91)",
    accent: "rgb(154, 111, 69)",
    accentQuiet: "rgb(243, 235, 223)",
    onSolid: "rgb(255, 255, 255)",
    stamp: "rgb(168, 96, 85)",
  };
  if (typeof window === "undefined" || typeof document === "undefined" || typeof window.getComputedStyle !== "function") {
    return fallback;
  }
  try {
    const cs = window.getComputedStyle(document.documentElement);
    const pick = (name, fb) => (cs.getPropertyValue(name) || "").trim() || fb;
    return {
      paper: pick("--mc-surface", fallback.paper),
      paperSoft: pick("--mc-surface-soft", fallback.paperSoft),
      border: pick("--mc-line-firm", fallback.border),
      inkStrong: pick("--mc-text-strong", fallback.inkStrong),
      inkSoft: pick("--mc-text-soft", fallback.inkSoft),
      accent: pick("--mc-accent", fallback.accent),
      accentQuiet: pick("--mc-accent-quiet", fallback.accentQuiet),
      onSolid: pick("--mc-on-solid", fallback.onSolid),
      stamp: pick("--mc-risk", fallback.stamp),
    };
  } catch (_) {
    return fallback;
  }
}

export function loadImgSafe(src, signal) {
  if (!src || signal?.aborted || typeof Image === "undefined") return Promise.resolve(null);
  return new Promise(resolve => {
    const img = new Image();
    const finish = value => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", cancel);
      img.onload = img.onerror = null;
      if (!value) img.removeAttribute("src");
      resolve(value);
    };
    const cancel = () => finish(null);
    const timer = setTimeout(cancel, 5000);
    signal?.addEventListener("abort", cancel, { once: true });
    img.crossOrigin = "anonymous";
    img.onload = () => finish(img.naturalWidth > 0 ? img : null);
    img.onerror = cancel;
    img.src = src;
  });
}

function drawCircularAvatarStamp(ctx, cx, cy, r, img, fallbackChar, pal) {
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fillStyle = pal.accent;
  ctx.fill();
  if (img && img.naturalWidth > 0) {
    ctx.save();
    ctx.clip();
    const s = Math.max((r * 2) / img.naturalWidth, (r * 2) / img.naturalHeight);
    const dw = img.naturalWidth * s;
    const dh = img.naturalHeight * s;
    ctx.drawImage(img, cx - dw / 2, cy - dh / 2, dw, dh);
    ctx.restore();
  } else {
    ctx.fillStyle = pal.onSolid;
    ctx.font = `700 ${Math.round(r * 0.92)}px Georgia, "Songti SC", serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(roleMonogram(fallbackChar), cx, cy + 1);
  }
  ctx.strokeStyle = pal.paper;
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();
}

function drawDualTonePostmarkCanvas(ctx, cx, cy, radius, model, pal) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(-0.18);
  ctx.beginPath();
  ctx.arc(0, 0, radius, 0, Math.PI * 2);
  ctx.fillStyle = pal.paper;
  ctx.fill();
  ctx.strokeStyle = pal.stamp;
  ctx.lineWidth = 3;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(0, 0, radius * 0.84, 0, Math.PI * 2);
  ctx.strokeStyle = pal.accent;
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.fillStyle = pal.stamp;
  ctx.textAlign = "center";
  ctx.font = `700 ${Math.round(radius * 0.25)}px Georgia, "Songti SC", serif`;
  ctx.fillText(fittedText(ctx, [model.weatherIcon, model.city].filter(Boolean).join(" "), radius * 1.65), 0, -radius * 0.22);
  ctx.fillStyle = pal.accent;
  ctx.font = `700 ${Math.round(radius * 0.23)}px ui-monospace, monospace`;
  ctx.fillText(model.stampDate, 0, radius * 0.16);
  ctx.fillStyle = pal.stamp;
  ctx.font = `${Math.round(radius * 0.17)}px ui-monospace, monospace`;
  ctx.fillText(fittedText(ctx, model.distanceText || model.coordsText || "POSTMARK", radius * 1.35), 0, radius * 0.5);
  ctx.restore();
}

export function triggerPostcardSave(dataUrl, filename, app) {
  const safeName = String(filename || "journey_postcard.png").replace(/[\\/:*?"<>|\s]+/g, "_");
  return requestImageDownload(dataUrl, safeName, app);
}

/**
 * 冲印 1200×900 高清纸感明信片 PNG（支持正面绘卷或背面双人圆形邮票+双色邮戳手札，0 #hex）。
 */
export function renderJourneyPostcardCanvas(
  canvas,
  model,
  { face = "front", artImg = null, roleAvatarImg = null, ownerAvatarImg = null, palette = null } = {}
) {
  if (!canvas || typeof canvas.getContext !== "function") return null;
  const pal = palette || readThemePalette();
  const W = 1200;
  const H = 900;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  ctx.fillStyle = pal.paper;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = pal.border;
  ctx.lineWidth = 4;
  ctx.strokeRect(24, 24, W - 48, H - 48);

  if (face === "back") {
    ctx.strokeStyle = pal.border;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(W * 0.56, 76);
    ctx.lineTo(W * 0.56, H - 76);
    ctx.stroke();

    ctx.fillStyle = pal.accent;
    ctx.font = '700 22px ui-monospace, monospace';
    ctx.fillText(model.singleCity ? "JOURNEY POSTCARD · 旅途手札" : "JOURNEY POSTCARD · 两城气象手札", 66, 112);

    ctx.fillStyle = pal.paperSoft;
    ctx.fillRect(66, 140, 560, 108);
    ctx.strokeStyle = pal.border;
    ctx.strokeRect(66, 140, 560, 108);
    ctx.fillStyle = pal.inkStrong;
    ctx.font = '700 24px Georgia, "Songti SC", serif';
    if (model.singleCity) {
      ctx.fillText(`${model.roleName} · ${model.city}  ${model.roleWeatherLabel}`, 90, 202, 510);
    } else {
      ctx.fillText(`你 · ${model.ownerCity}  ${model.ownerWeatherLabel}`, 90, 186, 510);
      ctx.fillText(`${model.roleName} · ${model.city}  ${model.roleWeatherLabel}`, 90, 226, 510);
    }

    ctx.fillStyle = pal.inkStrong;
    ctx.font = '26px Georgia, "Songti SC", serif';
    const noteLines = wrapCanvasLines(ctx, model.memoryNote || model.whisper || "", 550, 5);
    noteLines.forEach((line, i) => {
      ctx.fillText(line, 66, 320 + i * 44);
    });

    ctx.fillStyle = pal.inkSoft;
    ctx.font = '18px ui-monospace, monospace';
    ctx.fillText(`${model.coordsText || ""}  ${model.distanceText || ""}`.trim(), 66, H - 72);

    // Perforated postage stamp with real dual circular avatars + tilted dual-tone postmark
    const sx = W - 268, sy = 70, sw = 200, sh = 122;
    ctx.fillStyle = pal.accentQuiet;
    ctx.fillRect(sx, sy, sw, sh);
    ctx.strokeStyle = pal.accent;
    ctx.lineWidth = 2;
    ctx.strokeRect(sx + 6, sy + 6, sw - 12, sh - 12);
    // Semi-circular stamp perforation punches
    ctx.fillStyle = pal.paper;
    for (let px = sx + 14; px <= sx + sw - 14; px += 18) {
      ctx.beginPath(); ctx.arc(px, sy, 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.beginPath(); ctx.arc(px, sy + sh, 4.5, 0, Math.PI * 2); ctx.fill();
    }
    for (let py = sy + 16; py <= sy + sh - 16; py += 18) {
      ctx.beginPath(); ctx.arc(sx, py, 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.beginPath(); ctx.arc(sx + sw, py, 4.5, 0, Math.PI * 2); ctx.fill();
    }
    if (model.singleCity) {
      drawCircularAvatarStamp(ctx, sx + 82, sy + 61, 34, roleAvatarImg, model.roleName, pal);
    } else {
      drawCircularAvatarStamp(ctx, sx + 56, sy + 61, 32, ownerAvatarImg, "你", pal);
      drawCircularAvatarStamp(ctx, sx + 114, sy + 61, 32, roleAvatarImg, model.roleName, pal);
    }
    ctx.fillStyle = pal.accent;
    ctx.font = '700 16px Georgia, "Songti SC", serif';
    ctx.textAlign = "center";
    ctx.fillText("纪", sx + 172, sy + 44);
    ctx.fillText("念", sx + 172, sy + 68);
    ctx.fillText("邮", sx + 172, sy + 92);
    ctx.textAlign = "left";

    // Tilted dual-tone postmark overlapping stamp corner
    drawDualTonePostmarkCanvas(ctx, sx - 30, sy + 110, 56, model, pal);

    const rows = [
      model.singleCity ? `PLACE: ${model.placeName}` : `TO: ${model.ownerCity} 的你`,
      `FROM: ${model.city} · ${model.placeName}`,
      `DATE: ${model.stampDate}`,
      `MODE: ${model.transitMeta?.icon || ""} ${model.transitMeta?.label || "旅途"}`,
    ];
    ctx.font = '22px Georgia, "Songti SC", serif';
    rows.forEach((line, idx) => {
      const y = 360 + idx * 82;
      ctx.fillStyle = pal.inkStrong;
      const rows = wrapCanvasLines(ctx, line, W * 0.4 - 72, 2);
      rows.forEach((row, i) => ctx.fillText(row, W * 0.6, y - (rows.length - i - 1) * 29));
      ctx.strokeStyle = pal.border;
      ctx.beginPath();
      ctx.moveTo(W * 0.6, y + 16);
      ctx.lineTo(W - 66, y + 16);
      ctx.stroke();
    });
    return canvas;
  }

  // Front face: artwork or miniature path arc
  const rx = 56, ry = 56, rw = W - 112, rh = 580;
  ctx.fillStyle = pal.paperSoft;
  ctx.fillRect(rx, ry, rw, rh);
  if (artImg) {
    const scale = Math.max(rw / artImg.naturalWidth, rh / artImg.naturalHeight);
    const dw = artImg.naturalWidth * scale;
    const dh = artImg.naturalHeight * scale;
    ctx.save();
    ctx.beginPath();
    ctx.rect(rx, ry, rw, rh);
    ctx.clip();
    ctx.drawImage(artImg, rx + (rw - dw) / 2, ry + (rh - dh) / 2, dw, dh);
    ctx.restore();
  } else {
    ctx.strokeStyle = pal.accent;
    ctx.lineWidth = 4;
    ctx.setLineDash([12, 10]);
    ctx.beginPath();
    ctx.moveTo(rx + 140, ry + 410);
    ctx.quadraticCurveTo(W / 2, ry + 90, rx + rw - 140, ry + 360);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = pal.inkStrong;
    ctx.font = '700 28px Georgia, "Songti SC", serif';
    ctx.fillText(model.fromCity || "启程地", rx + 100, ry + 462, 370);
    ctx.fillText(model.city || model.placeName, rx + rw - 360, ry + 416, 330);
  }
  ctx.strokeStyle = pal.border;
  ctx.lineWidth = 2;
  ctx.strokeRect(rx, ry, rw, rh);

  // Dual-tone postmark top-right
  drawDualTonePostmarkCanvas(ctx, W - 154, 152, 74, model, pal);

  // Bottom whisper & metadata (Emoji-safe wrapping)
  ctx.textAlign = "left";
  ctx.fillStyle = pal.inkStrong;
  ctx.font = '700 30px Georgia, "Songti SC", serif';
  const whisperLines = wrapCanvasLines(ctx, model.whisper, W - 130, 2);
  whisperLines.forEach((line, idx) => {
    ctx.fillText(line, 62, 704 + idx * 38);
  });
  ctx.fillStyle = pal.inkSoft;
  ctx.font = '20px system-ui, sans-serif';
  const metaLine = [
    `${model.city} · ${model.placeName}`,
    model.roleWeatherLabel,
    model.distanceText,
    model.coordsText,
  ].filter(Boolean).join("  ·  ");
  wrapCanvasLines(ctx, metaLine, W - 130, 2).forEach((line, i) => ctx.fillText(line, 62, 773 + 25 * i));
  ctx.fillStyle = pal.accent;
  ctx.font = '18px ui-monospace, monospace';
  ctx.fillText(`陪伴地图 · 时光明信片 · ${model.stampDate}`, 62, 826);
  return canvas;
}

function buildAvatarStampHtml(src, fallbackLabel) {
  const mono = esc(roleMonogram(fallbackLabel));
  if (src) {
    return `<span class="mc-jp-stamp-avatar" data-fallback-mono="${mono}"><img src="${esc(src)}" alt="${esc(fallbackLabel)}" /></span>`;
  }
  return `<span class="mc-jp-stamp-avatar" data-fallback-mono="${mono}">${mono}</span>`;
}

/**
 * 打开可 3D 翻面的实体纸感「时光明信片」弹层（严格遵循 tokens.css + 无障碍键盘焦点 + 零泄漏）。
 */
export function openJourneyPostcardModal(entry, { app = null, state = {}, onToast = () => {} } = {}) {
  if (typeof document === "undefined") return null;
  if (typeof _activeClose === "function") {
    try { _activeClose({ immediate: true }); } catch (_) {}
    _activeClose = null;
  }

  const prevFocus = document.activeElement;
  const target = store.target;
  const model = entry?.entryId && entry?.whisper && entry?.stampDate ? { ...entry } : buildJourneyPostcardModel(entry, state);
  const candidates = Array.isArray(model.memoryCandidates) ? model.memoryCandidates : [];
  let memIdx = candidates.findIndex(c => c.text === model.memoryNote);

  let backdrop = document.getElementById("mc-journey-postcard-modal");
  if (backdrop) backdrop.remove();

  backdrop = document.createElement("div");
  backdrop.id = "mc-journey-postcard-modal";
  backdrop.className = "mc-jp-backdrop is-open";
  backdrop.setAttribute("role", "dialog");
  backdrop.setAttribute("aria-modal", "true");
  backdrop.setAttribute("aria-label", `时光明信片：${model.placeName}`);

  const artBlock = model.artSrc
    ? `<img class="mc-jp-front-img" src="${esc(model.artSrc)}" alt="${esc(model.placeName)}" />`
    : buildMiniatureRouteSvg(model);

  const memCycleHtml = candidates.length > 1
    ? `<button type="button" class="mc-btn mc-btn-xs mc-btn-quiet mc-jp-mem-cycle" id="btn-jp-cycle-memory">↻ 换一条回忆 (1/${candidates.length})</button>`
    : "";
  const memSourceBadge = !model.isGroup && model.memorySource === "memory_companion"
    ? `<span class="mc-badge mc-badge-accent mc-jp-mem-src">✦ 共同回忆</span>`
    : "";

  const roleCompareText = model.roleCond || model.roleTempStr !== "--°C" ? formatPostcardTempCompare(model.roleTempStr, model.roleCond) : "天气未记录";
  const ownerCompareText = model.ownerCond || model.ownerTempStr !== "--°C" ? formatPostcardTempCompare(model.ownerTempStr, model.ownerCond) : "天气未记录";
  const tempCompareHtml = model.singleCity
    ? `<div class="mc-jp-temp-compare is-group">
        <div>
          <div class="mc-jp-temp-city">${esc(model.roleName)} · ${esc(model.city)}</div>
          <div class="mc-jp-temp-val">${esc(roleCompareText)}</div>
        </div>
      </div>`
    : `<div class="mc-jp-temp-compare">
        <div>
          <div class="mc-jp-temp-city">你 · ${esc(model.ownerCity)}</div>
          <div class="mc-jp-temp-val">${esc(ownerCompareText)}</div>
        </div>
        <span aria-hidden="true">↔</span>
        <div style="text-align:right">
          <div class="mc-jp-temp-city">${esc(model.roleName)} · ${esc(model.city)}</div>
          <div class="mc-jp-temp-val">${esc(roleCompareText)}</div>
        </div>
      </div>`;

  backdrop.innerHTML = `
    <div class="mc-jp-dialog" tabindex="-1">
      <div class="mc-jp-topbar">
        <span class="mc-jp-heading">💌 时光明信片 · ${esc(model.city)} · ${esc(model.placeName)}</span>
        <button type="button" class="mc-btn mc-btn-ghost mc-jp-close-btn" id="btn-jp-close" aria-label="关闭明信片">✕</button>
      </div>
      <div class="mc-jp-stage">
        <div class="mc-jp-card" id="mc-jp-flip-card" role="button" tabindex="0" aria-pressed="false" aria-label="点击翻转明信片正反面">
          <div class="mc-jp-face mc-jp-front">
            <div class="mc-jp-front-art">
              ${artBlock}
              ${buildDualTonePostmarkSvg(model)}
            </div>
            <div class="mc-jp-front-foot">
              <div class="mc-jp-whisper-wrap">
                <p class="mc-jp-whisper">「${esc(model.whisper)}」</p>
                <div class="mc-jp-front-meta">
                  <span>${esc(model.transitMeta.icon)} ${esc(model.transitMeta.label)}</span>
                  <span>${esc(model.weatherIcon)} ${esc(model.roleWeatherLabel || "微风")}</span>
                  ${model.distanceText ? `<span>${esc(model.transitMeta.icon)} ${esc(model.distanceText)}</span>` : ""}
                  ${model.coordsText ? `<span>${esc(model.coordsText)}</span>` : ""}
                </div>
              </div>
              <span class="mc-jp-flip-hint">点击翻面 ↻</span>
            </div>
          </div>
          <div class="mc-jp-face mc-jp-back">
            <div class="mc-jp-back-grid">
              <div class="mc-jp-back-left">
                <div class="mc-jp-back-head">
                  <div class="mc-jp-back-head-meta">
                    <span class="mc-jp-back-kicker">${model.singleCity ? "POSTCARD · 旅途足迹" : "POSTCARD · 两城气象与回忆"}</span>
                    ${memSourceBadge}
                  </div>
                  <div class="mc-jp-back-head-actions">
                    ${memCycleHtml}
                    <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet mc-jp-edit-note" id="btn-jp-edit-note">✏️ 亲手题字</button>
                  </div>
                </div>
                ${tempCompareHtml}
                <p class="mc-jp-back-note" id="mc-jp-back-note">${esc(model.memoryNote)}</p>
                <div class="mc-jp-note-editor" id="mc-jp-note-editor" hidden>
                  <textarea class="mc-input mc-jp-note-textarea" id="input-jp-custom-note" rows="3" maxlength="160" placeholder="写下想印在明信片背面的手写寄语…">${esc(model.memoryNote)}</textarea>
                  <div class="mc-jp-note-editor-actions">
                    <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" id="btn-jp-note-cancel">取消</button>
                    <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" id="btn-jp-note-apply">印上明信片</button>
                  </div>
                </div>
                <div class="mc-jp-back-coords">${esc([model.stampDate, model.coordsText, model.distanceText].filter(Boolean).join(" · "))}</div>
              </div>
              <div class="mc-jp-back-divider" aria-hidden="true"></div>
              <div class="mc-jp-back-right">
                <div class="mc-jp-stamp-box" aria-label="双人联名邮票">
                  ${model.singleCity ? "" : buildAvatarStampHtml(model.ownerAvatarSrc, "你")}
                  ${buildAvatarStampHtml(model.roleAvatarSrc, model.roleName)}
                  <span class="mc-jp-stamp-caption">纪念邮票</span>
                </div>
                <div class="mc-jp-address-lines">
                  ${model.singleCity ? "" : `<div class="mc-jp-addr-row"><span class="mc-jp-addr-label">TO</span>${esc(model.ownerCity)} 的你</div>`}
                  <div class="mc-jp-addr-row"><span class="mc-jp-addr-label">FROM</span>${esc(model.city)} · ${esc(model.placeName)}</div>
                  <div class="mc-jp-addr-row"><span class="mc-jp-addr-label">DATE</span>${esc(model.stampDate)}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div class="mc-jp-actions">
        <button type="button" class="mc-btn mc-btn-sm" id="btn-jp-flip">🔄 翻看背面</button>
        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-jp-save">💾 存相册 / 下载明信片</button>
      </div>
    </div>
  `;

  document.body.appendChild(backdrop);

  const dialog = backdrop.querySelector(".mc-jp-dialog");
  const card = backdrop.querySelector("#mc-jp-flip-card");
  const flipBtn = backdrop.querySelector("#btn-jp-flip");
  const saveBtn = backdrop.querySelector("#btn-jp-save");
  const closeBtn = backdrop.querySelector("#btn-jp-close");
  const cycleBtn = backdrop.querySelector("#btn-jp-cycle-memory");
  const backNoteEl = backdrop.querySelector("#mc-jp-back-note");
  const editNoteBtn = backdrop.querySelector("#btn-jp-edit-note");
  const noteEditorEl = backdrop.querySelector("#mc-jp-note-editor");
  const customNoteInput = backdrop.querySelector("#input-jp-custom-note");
  const noteCancelBtn = backdrop.querySelector("#btn-jp-note-cancel");
  const noteApplyBtn = backdrop.querySelector("#btn-jp-note-apply");

  // 破图回退：正面场景画作 404 时无缝回退至手绘微缩路径绘卷 SVG；邮票头像 404 回退首字徽章
  const frontImg = backdrop.querySelector(".mc-jp-front-img");
  if (frontImg) {
    frontImg.addEventListener("error", () => {
      const artHost = frontImg.parentElement;
      if (!artHost) return;
      frontImg.remove();
      artHost.insertAdjacentHTML("afterbegin", buildMiniatureRouteSvg(model));
    }, { once: true });
  }
  backdrop.querySelectorAll(".mc-jp-stamp-avatar img").forEach((img) => {
    img.addEventListener("error", () => {
      const box = img.parentElement;
      if (box) box.textContent = box.getAttribute("data-fallback-mono") || "伴";
    }, { once: true });
  });

  // 桌面端悬停 ±3° 微倾 + 纸纹漫反射柔光（触摸屏与 prefers-reduced-motion 自动跳过）
  const supportsHoverTilt =
    typeof window !== "undefined" &&
    window.matchMedia?.("(hover: hover) and (pointer: fine)")?.matches &&
    !window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  if (supportsHoverTilt && card) {
    card.addEventListener("pointermove", (ev) => {
      const rect = card.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = (ev.clientX - rect.left) / rect.width;
      const ny = (ev.clientY - rect.top) / rect.height;
      const rx = ((0.5 - ny) * 6).toFixed(2);
      const ry = ((nx - 0.5) * 6).toFixed(2);
      card.style.setProperty("--mc-jp-rx", `${rx}deg`);
      card.style.setProperty("--mc-jp-ry", `${ry}deg`);
      card.style.setProperty("--mc-jp-gx", `${(nx * 100).toFixed(1)}%`);
      card.style.setProperty("--mc-jp-gy", `${(ny * 100).toFixed(1)}%`);
    });
    card.addEventListener("pointerleave", () => {
      card.style.setProperty("--mc-jp-rx", "0deg");
      card.style.setProperty("--mc-jp-ry", "0deg");
      card.style.setProperty("--mc-jp-gx", "50%");
      card.style.setProperty("--mc-jp-gy", "50%");
    });
  }

  let flipped = false;
  let flipShadowTimer = null;

  const setFlipped = (next) => {
    flipped = Boolean(next);
    front.inert = flipped;
    back.inert = !flipped;
    if (card) {
      card.classList.add("is-flipping");
      card.classList.toggle("is-flipped", flipped);
      card.setAttribute("aria-pressed", String(flipped));
      if (flipShadowTimer) clearTimeout(flipShadowTimer);
      flipShadowTimer = setTimeout(() => card.classList.remove("is-flipping"), 560);
    }
    if (flipBtn) flipBtn.textContent = flipped ? "🔄 翻回正面" : "🔄 翻看背面";
    app?.mobileUx?.bridge?.triggerHaptic?.("light");
  };

  const front = card.querySelector(".mc-jp-front");
  const back = card.querySelector(".mc-jp-back");
  back.inert = true;
  let closed = false;
  const lifetime = new AbortController();
  const unsubscribe = store.subscribe(() => {
    if (target !== store.target || entry?.entry_id && store.deletedAlbumIds.has(entry.entry_id)) close();
  });
  const close = ({ immediate = false } = {}) => {
    if (closed) return;
    closed = true;
    lifetime.abort();
    unsubscribe();
    if (flipShadowTimer) clearTimeout(flipShadowTimer);
    document.removeEventListener("keydown", onKeyDown, true);
    if (_activeClose === close) _activeClose = null;
    if (typeof window !== "undefined" && window.__MC_CLOSE_JOURNEY_POSTCARD__ === close) {
      window.__MC_CLOSE_JOURNEY_POSTCARD__ = null;
    }
    const reduced = typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
    const canAnimate = !immediate && !reduced && typeof setTimeout === "function" && typeof window !== "undefined" && typeof window.requestAnimationFrame === "function";
    if (canAnimate) {
      backdrop.inert = true;
      backdrop.classList?.remove?.("is-open");
      backdrop.classList?.add?.("is-closing");
      setTimeout(() => { backdrop.remove(); }, 185);
    } else {
      backdrop.remove();
    }
    if (prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected !== false) {
      try { prevFocus.focus(); } catch (_) {}
    }
  };
  _activeClose = close;
  if (typeof window !== "undefined") window.__MC_CLOSE_JOURNEY_POSTCARD__ = close;

  const onKeyDown = (ev) => {
    if (isImeEventGuarded(ev)) return;
    if (ev.key === "Escape") { ev.preventDefault(); ev.stopImmediatePropagation(); close(); }
    if (ev.key === "Tab") {
      const items = [...dialog.querySelectorAll("button, textarea, [tabindex='0']")].filter(
        el => !el.disabled && !el.closest("[inert], [hidden]"));
      const index = items.indexOf(document.activeElement);
      if (items.length && (index < 0 || (ev.shiftKey ? index === 0 : index === items.length - 1))) {
        ev.preventDefault();
        items[ev.shiftKey ? items.length - 1 : 0].focus();
      }
    }
  };
  document.addEventListener("keydown", onKeyDown, true);

  closeBtn?.addEventListener("click", close);
  backdrop.addEventListener("click", (ev) => {
    if (ev.target === backdrop) close();
  });
  flipBtn?.addEventListener("click", () => setFlipped(!flipped));
  cycleBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (!candidates.length || !noteEditorEl.hidden) return;
    memIdx = (memIdx + 1) % candidates.length;
    const chosen = candidates[memIdx];
    model.memoryNote = chosen.text;
    model.memorySource = chosen.source;
    if (backNoteEl) backNoteEl.textContent = chosen.text;
    if (customNoteInput) customNoteInput.value = chosen.text;
    cycleBtn.textContent = `↻ 换一条回忆 (${memIdx + 1}/${candidates.length})`;
    app?.mobileUx?.bridge?.triggerHaptic?.("light");
  });
  editNoteBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (!noteEditorEl) return;
    const opening = noteEditorEl.hidden;
    noteEditorEl.hidden = !opening;
    if (backNoteEl) backNoteEl.hidden = opening;
    if (opening && customNoteInput) {
      customNoteInput.value = model.memoryNote || "";
      customNoteInput.focus();
    }
  });
  noteCancelBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (noteEditorEl) noteEditorEl.hidden = true;
    if (backNoteEl) backNoteEl.hidden = false;
  });
  noteApplyBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const custom = sliceCodePoints(String(customNoteInput?.value || "").trim(), 160);
    if (custom) {
      model.memoryNote = custom;
      model.memorySource = "co_create";
      if (backNoteEl) backNoteEl.textContent = custom;
    }
    if (noteEditorEl) noteEditorEl.hidden = true;
    if (backNoteEl) backNoteEl.hidden = false;
    app?.mobileUx?.bridge?.triggerHaptic?.("light");
  });
  card?.addEventListener("click", (ev) => {
    if (ev.target?.closest?.("button, textarea, .mc-jp-note-editor")) return;
    setFlipped(!flipped);
  });
  card?.addEventListener("keydown", (ev) => {
    if (ev.target?.closest?.("button, textarea, .mc-jp-note-editor")) return;
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      setFlipped(!flipped);
    }
  });

  saveBtn?.addEventListener("click", async () => {
    if (flipped && !noteEditorEl.hidden) {
      onToast("请先确认或取消题字，再保存背面。", "info");
      customNoteInput?.focus();
      return;
    }
    saveBtn.disabled = true;
    const frozen = { ...model };
    const face = flipped ? "back" : "front";
    const needsImage = face === "front" && Boolean(frozen.artSrc);
    const palette = readThemePalette();
    const live = () => !closed && target === store.target && !store.deletedAlbumIds.has(entry?.entry_id);
    try {
      const [artImg, roleAvatarImg, ownerAvatarImg] = await Promise.all([
        needsImage ? loadImgSafe(frozen.artSrc, lifetime.signal) : null,
        face === "back" ? loadImgSafe(frozen.roleAvatarSrc, lifetime.signal) : null,
        face === "back" && !frozen.singleCity ? loadImgSafe(frozen.ownerAvatarSrc, lifetime.signal) : null,
      ]);
      if (!live()) return;
      if (needsImage && !artImg) throw new Error("原画暂时无法读取，请重试。");
      const canvas = document.createElement("canvas");
      if (!renderJourneyPostcardCanvas(canvas, frozen, { face, artImg, roleAvatarImg, ownerAvatarImg, palette })) {
        throw new Error("暂时无法绘制明信片，请重试。");
      }
      const dataUrl = canvas.toDataURL("image/png");
      const filename = ["时光明信片", frozen.city, frozen.stampDate.replace(/\./g, "-"), face].join("_") + ".png";
      const res = triggerPostcardSave(dataUrl, filename, app);
      if (res.ok && !res.native) onToast("已发起下载 " + filename);
      else if (!res.ok) onToast("无法发起下载，请重试。", "risk");
    } catch (_) {
      if (live()) onToast("图片暂时无法读取或下载，请重试。", "risk");
    } finally {
      if (live()) saveBtn.disabled = false;
    }
  });

  dialog?.focus?.();
  return { model, close, setFlipped, isFlipped: () => flipped, el: backdrop };
}
