/**
 * 陪伴地图 v3.2.0 (Zenith Edition) · 交互式海拔剖面仪 × 电影级「▶ 重温旅途」回放 × GPX 1.1 / GeoJSON 导出
 * ----------------------------------------------------------------------------
 * 1. 悬停/拖拽可交互海拔剖面图（实时海拔 m / 坡度 % / 累积距离 km + 3D 地球同步脉冲指示针）
 * 2. 「▶ 重温旅途」电影级 3D 地球航迹回放控制条（播放 / 暂停 / 1x·2x·4x 倍速 / 进度跳转 / 停止 + 明信片浮卡）
 * 3. 一键导出标准 GPX 1.1 XML 与 RFC 7946 GeoJSON FeatureCollection（纯本地 0 CDN 0 外部依赖）
 */

import { longitudeAt } from "./route-geometry.js";

const finite = value => (typeof value === "number" || typeof value === "string" && value.trim() !== "") &&
  Number.isFinite(Number(value));
const hasCoordinates = point => finite(point?.lat) && finite(point?.lng) &&
  Math.abs(point.lat) <= 90 && Math.abs(point.lng) <= 180;

const DEG2RAD = Math.PI / 180;
const EARTH_RADIUS_KM = 6371.0088;
const KM_TO_MI = 0.621371192;
const M_TO_FT = 3.280839895;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export const REPLAY_SPEEDS = Object.freeze([1, 2, 4]);

const escHtml = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const escXml = (s) => escHtml(s).replace(/'/g, "&apos;");

function haversineKm(lat1, lng1, lat2, lng2) {
  const dLat = (lat2 - lat1) * DEG2RAD, dLng = (lng2 - lng1) * DEG2RAD;
  const a = Math.sin(dLat * 0.5) ** 2 + Math.cos(lat1 * DEG2RAD) * Math.cos(lat2 * DEG2RAD) * Math.sin(dLng * 0.5) ** 2;
  return EARTH_RADIUS_KM * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

// ==================== 1. 交互式悬停可拖拽海拔剖面 (Elevation + Slope % + Distance) ====================

/** 归一化路径高程采样点，计算每点累积距离 (km)、局部坡度 (%) 与海拔统计汇总。 */
export function computeElevationProfileData(samples = [], { totalKm = null, unitSystem = "metric" } = {}) {
  const rawList = (Array.isArray(samples) ? samples : [])
    .map((s) => (typeof s === "number" ? { lat: NaN, lng: NaN, elevM: s } : s && typeof s === "object"
      ? { lat: Number(s.lat ?? s.latitude), lng: Number(s.lng ?? s.longitude), elevM: Number(s.elevM ?? s.elevation ?? s.ele), distKm: Number(s.distKm) } : null))
    .filter(Boolean);
  if (rawList.filter(p => Number.isFinite(p.elevM)).length < 2) return null;

  const hasGeo = rawList.every((p) => Number.isFinite(p.lat) && Number.isFinite(p.lng));
  let cumKm = 0;
  const points = rawList.map((p, idx) => {
    if (idx > 0) {
      if (Number.isFinite(p.distKm) && p.distKm >= cumKm) cumKm = p.distKm;
      else if (hasGeo) cumKm += haversineKm(rawList[idx - 1].lat, rawList[idx - 1].lng, p.lat, p.lng);
      else if (Number.isFinite(Number(totalKm)) && Number(totalKm) > 0) cumKm = (Number(totalKm) * idx) / (rawList.length - 1);
      else cumKm += 0.25;
    }
    return { lat: p.lat, lng: p.lng, elevM: p.elevM, distKm: cumKm, slopePct: 0, ratio: 0 };
  });

  const maxDistKm = Math.max(0, points[points.length - 1].distKm);
  let gain = 0, loss = 0, maxSlopePct = 0;
  for (let i = 0; i < points.length; i += 1) {
    points[i].ratio = maxDistKm > 1e-6 ? points[i].distKm / maxDistKm : i / (points.length - 1);
    if (i > 0 && Number.isFinite(points[i].elevM) && Number.isFinite(points[i - 1].elevM)) { const dE = points[i].elevM - points[i - 1].elevM; if (dE > 0) gain += dE; else loss += -dE; }
    const a = points[Math.max(0, i - 1)], b = points[Math.min(points.length - 1, i + 1)];
    if (![a, b, points[i]].every(p => Number.isFinite(p.elevM))) continue;
    const runM = Math.max(1, (b.distKm - a.distKm) * 1000);
    points[i].slopePct = Number(clamp(((b.elevM - a.elevM) / runM) * 100, -100, 100).toFixed(1));
    if (Math.abs(points[i].slopePct) > maxSlopePct) maxSlopePct = Math.abs(points[i].slopePct);
  }

  const sorted = points.map((p) => p.elevM).filter(Number.isFinite).sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const median = sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) * 0.5;
  return {
    points, hasGeo, unitSystem, totalKm: Number(maxDistKm.toFixed(3)),
    stats: { min: Math.round(sorted[0]), median: Math.round(median), max: Math.round(sorted[sorted.length - 1]), gain: Math.round(gain), loss: Math.round(loss), maxSlopePct: Number(maxSlopePct.toFixed(1)), count: sorted.length },
  };
}

/** 根据进度比例 ratio ∈ [0, 1] 线性插值剖面坐标、海拔、坡度与距离。 */
export function interpolateElevationSampleAtRatio(profileData, ratio = 0) {
  const pts = profileData?.points;
  if (!Array.isArray(pts) || pts.length < 2) return null;
  const r = clamp(Number(ratio) || 0, 0, 1);
  let lo = 0, hi = pts.length - 1;
  while (lo < hi - 1) { const m = (lo + hi) >> 1; if (pts[m].ratio <= r) lo = m; else hi = m; }
  const a = pts[lo], b = pts[hi], f = clamp((r - a.ratio) / Math.max(1e-6, b.ratio - a.ratio), 0, 1);
  if (f === 0 || f === 1) {
    const point = f === 0 ? a : b;
    if (!Number.isFinite(point.elevM)) return null;
    return { ...point, index: f === 0 ? lo : hi, ratio: r };
  }
  if (!Number.isFinite(a.elevM) || !Number.isFinite(b.elevM)) return null;
  const lerp = (u, v) => (Number.isFinite(u) && Number.isFinite(v) ? u + (v - u) * f : NaN);
  return {
    ratio: r, index: lo, lat: lerp(a.lat, b.lat), lng: longitudeAt(a.lng, b.lng, f),
    elevM: Number((a.elevM + (b.elevM - a.elevM) * f).toFixed(1)),
    distKm: Number((a.distKm + (b.distKm - a.distKm) * f).toFixed(3)),
    slopePct: Number((a.slopePct + (b.slopePct - a.slopePct) * f).toFixed(1)),
  };
}

export function formatScrubReadout(point, unitSystem = "metric") {
  if (!point) return "悬停剖面图查看海拔、坡度与同步坐标";
  const elevStr = unitSystem === "imperial" ? `${Math.round(point.elevM * M_TO_FT).toLocaleString("en-US")}ft` : `${Math.round(point.elevM).toLocaleString("en-US")}m`;
  const distStr = unitSystem === "imperial" ? `${(point.distKm * KM_TO_MI).toFixed(2)}mi` : point.distKm < 1 ? `${Math.round(point.distKm * 1000)}m` : `${point.distKm.toFixed(2)}km`;
  return `海拔 ${elevStr} · 坡度 ${point.slopePct > 0 ? "+" : ""}${point.slopePct.toFixed(1)}% · 距离 ${distStr}`;
}

function profileSummary(stats, units) {
  const fmt = m => units === "imperial" ? Math.round(m * M_TO_FT).toLocaleString("en-US") + "ft" :
    Math.round(m).toLocaleString("en-US") + "m";
  return "最低 " + fmt(stats.min) + " · 中位 " + fmt(stats.median) + " · 最高 " + fmt(stats.max) + " · 爬升 +" + fmt(stats.gain);
}

/** 构建带悬停十字准星与脉冲指示点的交互式海拔剖面 SVG HTML。 */
export function buildInteractiveElevationProfile(samples = [], { unitSystem = "metric", width = 280, height = 56, totalKm = null } = {}) {
  const data = computeElevationProfileData(samples, { totalKm, unitSystem });
  if (!data) return null;
  const padX = 4, padY = 6, innerW = Math.max(40, width - padX * 2), innerH = Math.max(20, height - padY * 2);
  const span = Math.max(10, data.stats.max - data.stats.min);
  const svgPts = data.points.map((p) => [Number((padX + innerW * p.ratio).toFixed(1)), Number((padY + innerH - ((p.elevM - data.stats.min) / span) * innerH).toFixed(1))]);
  const segments = [];
  svgPts.forEach(([x, y], i) => {
    if (!Number.isFinite(y)) return;
    if (!Number.isFinite(svgPts[i - 1]?.[1])) segments.push([]);
    segments.at(-1).push([x, y]);
  });
  const line = segment => "M" + segment.join(" L");
  const linePath = segments.map(line).join(" ");
  const areaPath = segments.map(segment => line(segment) +
    " L" + segment.at(-1)[0] + "," + (height - padY) +
    " L" + segment[0][0] + "," + (height - padY) + " Z").join(" ");
  const medY = Number((padY + innerH - ((data.stats.median - data.stats.min) / span) * innerH).toFixed(1));
  return {
    data, stats: data.stats, layout: { width, height, padX, padY, innerW, innerH, span },
    summaryText: profileSummary(data.stats, unitSystem),
    svg: `<svg class="mc-ge-elev-svg is-interactive" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="交互式海拔剖面图"><defs><linearGradient id="mcElevGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#64e3ff" stop-opacity="0.48"/><stop offset="100%" stop-color="#64e3ff" stop-opacity="0.04"/></linearGradient></defs><line x1="${padX}" y1="${medY}" x2="${width - padX}" y2="${medY}" stroke="#ffd479" stroke-opacity="0.42" stroke-dasharray="3 3" stroke-width="1"/><path d="${areaPath}" fill="url(#mcElevGrad)"/><path d="${linePath}" fill="none" stroke="#64e3ff" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/><line class="mc-elev-crosshair" x1="${padX}" y1="${padY}" x2="${padX}" y2="${height - padY}" stroke="#ffd479" stroke-width="1.2" stroke-dasharray="2 2" opacity="0"/><circle class="mc-elev-dot" cx="${padX}" cy="${medY}" r="3.6" fill="#ffd479" stroke="#102030" stroke-width="1.4" opacity="0"/></svg>`,
  };
}

/** 挂载悬停/拖拽海拔剖面仪到容器，并与 3D 地球上的脉冲实时定位针同步。 */
export function mountInteractiveElevationProfile(
  containerEl, samples = [],
  { map = null, unitSystem = "metric", totalKm = null, width = 280, height = 56, headerPrefix = "海拔剖面", onScrub = null, onLeave = null } = {}
) {
  if (!containerEl) return null;
  const built = buildInteractiveElevationProfile(samples, { unitSystem, width, height, totalKm });
  if (!built) { containerEl.innerHTML = ""; containerEl.hidden = true; return null; }

  containerEl.innerHTML = `<div class="mc-ge-elev-hdr">${escHtml(headerPrefix)} · ${escHtml(built.summaryText)}</div><div class="mc-ge-elev-chart-box">${built.svg}</div><div class="mc-ge-elev-scrub-readout">悬停剖面查看海拔、坡度与地球同步坐标</div>`;
  containerEl.hidden = false;

  const svgEl = containerEl.querySelector(".mc-ge-elev-svg");
  const crosshair = containerEl.querySelector(".mc-elev-crosshair");
  const dot = containerEl.querySelector(".mc-elev-dot");
  const readout = containerEl.querySelector(".mc-ge-elev-scrub-readout");
  let scrubMarker = null, selectedPoint = null;

  const syncGlobePin = (pt) => {
    if (!map || !pt || !Number.isFinite(pt.lat) || !Number.isFinite(pt.lng)) return;
    if (typeof window !== "undefined" && window.maplibregl?.Marker) {
      if (!scrubMarker) {
        const el = document.createElement("div"); el.className = "mc-elev-scrub-pin"; el.setAttribute("aria-hidden", "true");
        const inner = document.createElement("span"); inner.className = "mc-elev-scrub-dot"; el.appendChild?.(inner);
        scrubMarker = new window.maplibregl.Marker({ element: el, anchor: "center" }).setLngLat([pt.lng, pt.lat]).addTo(map);
      } else scrubMarker.setLngLat([pt.lng, pt.lat]);
    }
  };
  const clearPin = () => { if (scrubMarker) { try { scrubMarker.remove(); } catch (_) {} scrubMarker = null; } };

  const scrubRatio = (rawRatio) => {
    const pt = interpolateElevationSampleAtRatio(built.data, rawRatio);
    if (!pt) {
      onOut();
      if (readout) readout.textContent = "这段路线暂无海拔数据";
      return null;
    }
    const { padX, padY, innerW, innerH, span } = built.layout;
    const cx = padX + innerW * pt.ratio, cy = padY + innerH - ((pt.elevM - built.stats.min) / span) * innerH;
    if (crosshair) { crosshair.setAttribute("x1", cx.toFixed(1)); crosshair.setAttribute("x2", cx.toFixed(1)); crosshair.setAttribute("opacity", "0.92"); }
    if (dot) { dot.setAttribute("cx", cx.toFixed(1)); dot.setAttribute("cy", cy.toFixed(1)); dot.setAttribute("opacity", "1"); }
    selectedPoint = pt;
    if (readout) readout.textContent = formatScrubReadout(pt, unitSystem);
    syncGlobePin(pt); onScrub?.(pt);
    return pt;
  };
  const onMove = (ev) => { const r = svgEl?.getBoundingClientRect?.(); if (r && r.width > 0) scrubRatio(clamp((ev.clientX - r.left) / r.width, 0, 1)); };
  const onOut = () => {
    selectedPoint = null;
    if (crosshair) crosshair.setAttribute("opacity", "0");
    if (dot) dot.setAttribute("opacity", "0");
    if (readout) readout.textContent = "悬停剖面查看海拔、坡度与地球同步坐标";
    clearPin(); onLeave?.();
  };
  svgEl?.addEventListener?.("pointermove", onMove);
  svgEl?.addEventListener?.("pointerdown", onMove);
  svgEl?.addEventListener?.("pointerleave", onOut);

  return {
    profile: built, scrubRatio,
    setUnits(next) {
      unitSystem = next;
      built.data.unitSystem = next;
      const header = containerEl.querySelector(".mc-ge-elev-hdr");
      built.summaryText = profileSummary(built.stats, next);
      if (header) header.textContent = headerPrefix + " · " + built.summaryText;
      if (selectedPoint && readout) readout.textContent = formatScrubReadout(selectedPoint, next);
    },
    destroy() {
      svgEl?.removeEventListener?.("pointermove", onMove);
      svgEl?.removeEventListener?.("pointerdown", onMove);
      svgEl?.removeEventListener?.("pointerleave", onOut);
      clearPin();
    },
  };
}

// ==================== 2. 旅途航点汇总 & GPX 1.1 / GeoJSON 导出 ====================

/** 仅在当前筛选的旅途手账中，按时间汇总有可靠位置的航点。 */
export function extractJourneyWaypoints(state = {}, albumEntries = null) {
  const places = Array.isArray(state?.places) ? state.places : [];
  const byId = new Map(places.map((p) => [String(p.place_id || ""), p]));
  if (state?.scope === "group") return [];
  const rawEntries = Array.isArray(albumEntries) ? albumEntries : (Array.isArray(state?.album_entries) ? state.album_entries : []);
  const sorted = [...rawEntries].filter((e) => e && typeof e === "object").sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
  const stops = [];

  const pushStop = (item) => {
    if (!hasCoordinates(item)) return;
    const lat = Number(item.lat), lng = Number(item.lng);
    const prev = stops[stops.length - 1];
    const distFromPrevKm = prev ? Number(haversineKm(prev.lat, prev.lng, lat, lng).toFixed(2)) : 0;
    stops.push({
      id: String(item.id || `stop_${stops.length + 1}`), name: String(item.name || "旅途驿站").trim(),
      city: String(item.city || "").trim(), lat: Number(lat.toFixed(6)), lng: Number(lng.toFixed(6)),
      elevationM: finite(item.elevationM) ? Number(item.elevationM) : null,
      timestamp: String(item.timestamp || "").trim(), caption: String(item.caption || "").trim(),
      imageSrc: String(item.imageSrc || "").trim(), mood: String(item.mood || "").trim(),
      weather: String(item.weather || "").trim(), placeId: String(item.placeId || "").trim(),
      distFromPrevKm, mode: item.mode || (distFromPrevKm >= 450 ? "flight" : distFromPrevKm >= 55 ? "rail" : distFromPrevKm >= 5 ? "car" : "walk"),
    });
  };

  for (const e of sorted) {
    if (e.world_id && e.world_id !== state.world?.world_id || e.role_id && e.role_id !== state.world?.role_id) continue;
    const m = e.place_id ? byId.get(String(e.place_id)) : null;
    const point = hasCoordinates(e) ? e : hasCoordinates(e.capture) ? e.capture :
      (e.capture?.en_route || e.is_commute || e.city && m?.city && e.city !== m.city ? null : m);
    if (!hasCoordinates(point)) continue;
    pushStop({
      id: e.entry_id || `album_${stops.length + 1}`, name: e.place_name || m?.name || e.city || "旅途记忆",
      city: e.city || m?.city || "", lat: point.lat,
      lng: point.lng, elevationM: e.elevation_m,
      timestamp: e.created_at || "", caption: e.caption || e.mood_summary || "", imageSrc: e.data_url || e.image_url || "",
      mood: e.mood_label || "", weather: e.weather_label || "", placeId: e.place_id || m?.place_id || "",
    });
  }

  return stops;
}

/** 生成标准 GPX 1.1 XML（兼容 Garmin / Organic Maps / Google Earth）。 */
export function buildJourneyGpx11(waypoints = [], { name = "陪伴地图旅途足迹", description = "Exported from AstrBot MapCompanion", creator = "AstrBot MapCompanion 3.2.0" } = {}) {
  const valid = (Array.isArray(waypoints) ? waypoints : []).filter(hasCoordinates);
  const nowIso = new Date().toISOString();
  const wptXml = valid.map((w) => {
    const ele = finite(w.elevationM) ? `<ele>${Number(w.elevationM).toFixed(1)}</ele>` : "";
    const time = w.timestamp ? `<time>${escXml(w.timestamp)}</time>` : "";
    const desc = [w.city, w.weather, w.mood, w.caption].filter(Boolean).join(" · ");
    return `  <wpt lat="${Number(w.lat).toFixed(6)}" lon="${Number(w.lng).toFixed(6)}">${ele}${time}<name>${escXml(w.name || "Waypoint")}</name>${desc ? `<desc>${escXml(desc)}</desc>` : ""}</wpt>`;
  }).join("\n");
  const trkptXml = valid.map((w) => {
    const ele = finite(w.elevationM) ? `<ele>${Number(w.elevationM).toFixed(1)}</ele>` : "";
    const time = w.timestamp ? `<time>${escXml(w.timestamp)}</time>` : "";
    return `      <trkpt lat="${Number(w.lat).toFixed(6)}" lon="${Number(w.lng).toFixed(6)}">${ele}${time}</trkpt>`;
  }).join("\n");
  return [
    `<?xml version="1.0" encoding="UTF-8"?>`,
    `<gpx version="1.1" creator="${escXml(creator)}" xmlns="http://www.topografix.com/GPX/1/1">`,
    `  <metadata><name>${escXml(name)}</name><desc>${escXml(description)}</desc><time>${escXml(nowIso)}</time></metadata>`,
    wptXml,
    ...(valid.length > 1 ? [
      `  <trk><name>${escXml(name)}</name><trkseg>`, trkptXml, "  </trkseg></trk>",
    ] : []),
    `</gpx>`,
  ].filter(Boolean).join("\n");
}

/** 生成标准 RFC 7946 GeoJSON FeatureCollection（含 LineString 路线 + Point 航点）。 */
export function buildJourneyGeoJson(waypoints = [], { name = "陪伴地图旅途足迹", description = "Exported from AstrBot MapCompanion" } = {}) {
  const valid = (Array.isArray(waypoints) ? waypoints : []).filter(hasCoordinates);
  const features = [];
  let totalKm = 0;
  for (let i = 1; i < valid.length; i += 1) totalKm += haversineKm(Number(valid[i - 1].lat), Number(valid[i - 1].lng), Number(valid[i].lat), Number(valid[i].lng));
  const toCoord = (w) => finite(w.elevationM)
    ? [Number(Number(w.lng).toFixed(6)), Number(Number(w.lat).toFixed(6)), Number(Number(w.elevationM).toFixed(1))]
    : [Number(Number(w.lng).toFixed(6)), Number(Number(w.lat).toFixed(6))];
  if (valid.length >= 2) {
    features.push({
      type: "Feature",
      properties: { kind: "journey_track", name, description, stop_count: valid.length, total_distance_km: Number(totalKm.toFixed(2)), generator: "AstrBot MapCompanion 3.2.0", exported_at: new Date().toISOString() },
      geometry: { type: "LineString", coordinates: valid.map(toCoord) },
    });
  }
  valid.forEach((w, idx) => {
    features.push({
      type: "Feature",
      properties: { kind: "journey_waypoint", index: idx + 1, name: w.name || `第 ${idx + 1} 站`, city: w.city || "", timestamp: w.timestamp || "", caption: w.caption || "", mood: w.mood || "", weather: w.weather || "", place_id: w.placeId || "", elevation_m: finite(w.elevationM) ? Number(w.elevationM) : null },
      geometry: { type: "Point", coordinates: toCoord(w) },
    });
  });
  return { type: "FeatureCollection", features };
}

export function triggerTextDownload(content, filename, mimeType = "application/octet-stream") {
  if (typeof document === "undefined" || typeof Blob === "undefined") return false;
  let url, link;
  try {
    url = URL.createObjectURL(new Blob([content], { type: mimeType }));
    link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    return true;
  } catch (_) {
    return false;
  } finally {
    link?.remove();
    if (url) setTimeout(() => URL.revokeObjectURL(url), 1500);
  }
}

// ==================== 3. 电影级「▶ 重温旅途」3D 地球航迹回放控制器 ====================

export class TravelTimelineReplayController {
  constructor({ mapEngine = null, getMapEngine = null, getHost = null, onToast = () => {}, onStateChange = null } = {}) {
    this._mapEngine = mapEngine;
    this._getMapEngine = getMapEngine || (() => this._mapEngine);
    this._getHost = getHost || (() => (typeof document !== "undefined" ? document.getElementById("map-layer-world") : null));
    this.onToast = onToast; this.onStateChange = onStateChange;
    this.waypoints = []; this.active = false; this.playing = false; this.speed = 1; this.currentIndex = 0;
    this._timer = null; this._barEl = null; this._activePin = null;
  }

  _clearTimer() { if (this._timer !== null) { clearTimeout(this._timer); this._timer = null; } }
  _clearPin() { if (this._activePin) { try { this._activePin.remove(); } catch (_) {} this._activePin = null; } }

  _setReplayActiveClass(active) {
    if (typeof document === "undefined") return;
    document.body?.classList?.toggle("mc-replay-active", Boolean(active));
    this._getHost?.()?.classList?.toggle("mc-replay-active", Boolean(active));
    if (active) { const kc = document.getElementById("ge-knowledge-card"); if (kc) kc.hidden = true; }
  }

  start(waypoints = [], { autoPlay = true, speed = 1 } = {}) {
    const valid = (Array.isArray(waypoints) ? waypoints : []).filter(hasCoordinates);
    if (!valid.length) { this.onToast?.("暂无带坐标的旅途记录可供重温，请先前往任意地标或生成场景手账。", "warn"); return false; }
    this.stop({ silent: true });
    this.waypoints = valid; this.active = true; this.currentIndex = 0;
    this.speed = REPLAY_SPEEDS.includes(Number(speed)) ? Number(speed) : 1;
    this._setReplayActiveClass(true);
    this._mountBar(); this._applyStop(0);
    if (autoPlay && valid.length > 1) this.play(); else { this.playing = false; this._renderBar(); }
    this.onToast?.(`▶ 开始重温旅途（共 ${valid.length} 处足迹）`);
    return true;
  }

  play() {
    if (!this.active || !this.waypoints.length) return false;
    if (this.currentIndex >= this.waypoints.length - 1) this.currentIndex = 0;
    this.playing = true; this._applyStop(this.currentIndex); this._scheduleNext(); this._renderBar();
    return true;
  }
  pause() { this._clearTimer(); this.playing = false; this._renderBar(); return true; }
  togglePlay() { return this.playing ? this.pause() : this.play(); }

  setSpeed(nextSpeed = null) {
    if (nextSpeed === null) this.speed = REPLAY_SPEEDS[(REPLAY_SPEEDS.indexOf(this.speed) + 1) % REPLAY_SPEEDS.length];
    else if (REPLAY_SPEEDS.includes(Number(nextSpeed))) this.speed = Number(nextSpeed);
    if (this.playing) this._scheduleNext();
    this._renderBar();
    return this.speed;
  }

  seekTo(index) {
    if (!this.active || !this.waypoints.length) return false;
    this.currentIndex = clamp(Math.round(Number(index) || 0), 0, this.waypoints.length - 1);
    this._applyStop(this.currentIndex);
    if (this.playing) this._scheduleNext();
    this._renderBar();
    return true;
  }
  next() { return this.seekTo(Math.min(this.waypoints.length - 1, this.currentIndex + 1)); }
  prev() { return this.seekTo(Math.max(0, this.currentIndex - 1)); }

  stop({ silent = false } = {}) {
    this._clearTimer(); this._clearPin(); this._clearReplayLayer();
    if (this._barEl) { try { this._barEl.remove(); } catch (_) {} this._barEl = null; }
    const wasActive = this.active;
    this.active = false; this.playing = false; this.currentIndex = 0;
    this._setReplayActiveClass(false);
    this.onStateChange?.(this.getStatus());
    if (wasActive && !silent) this.onToast?.("已结束旅途重温回放");
    return true;
  }

  getStatus() {
    return { active: this.active, playing: this.playing, speed: this.speed, currentIndex: this.currentIndex, total: this.waypoints.length, currentStop: this.waypoints[this.currentIndex] || null, timerActive: this._timer !== null };
  }

  _scheduleNext() {
    this._clearTimer();
    if (!this.active || !this.playing || this.waypoints.length <= 1) return;
    this._timer = setTimeout(() => {
      this._timer = null;
      if (!this.active || !this.playing) return;
      if (this.currentIndex < this.waypoints.length - 1) {
        this.currentIndex += 1; this._applyStop(this.currentIndex); this._renderBar(); this._scheduleNext();
      } else { this.playing = false; this._renderBar(); this.onToast?.("✨ 旅途回放已完成"); }
    }, Math.max(950, Math.round(3600 / this.speed)));
    this._timer?.unref?.();
  }

  _syncReplayLayer(uptoIndex) {
    const map = this._getMapEngine?.()?.mlMap; if (!map) return;
    const coords = this.waypoints.slice(0, uptoIndex + 1).map((w) => [w.lng, w.lat]);
    const fc = coords.length >= 2
      ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } }] }
      : { type: "FeatureCollection", features: [] };
    try {
      if (!map.getSource?.("mc-replay-trail")) {
        map.addSource?.("mc-replay-trail", { type: "geojson", data: fc });
        map.addLayer?.({ id: "mc-replay-trail-line", type: "line", source: "mc-replay-trail", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#ffd479", "line-width": 3.6, "line-opacity": 0.92, "line-dasharray": [2.2, 1.4] } });
      } else map.getSource("mc-replay-trail")?.setData?.(fc);
    } catch (_) {}
  }

  _clearReplayLayer() { try { this._getMapEngine?.()?.mlMap?.getSource?.("mc-replay-trail")?.setData?.({ type: "FeatureCollection", features: [] }); } catch (_) {} }

  _applyStop(idx) {
    const stop = this.waypoints[idx], eng = this._getMapEngine?.(); if (!stop) return;
    const dist = stop.distFromPrevKm || 0, zoom = dist > 800 ? 6.2 : dist > 100 ? 9.8 : 13.8;
    const dur = Math.max(700, Math.round((dist > 500 ? 2200 : 1450) / this.speed));
    if (eng?.cinematicFlyTo) eng.cinematicFlyTo(stop.lat, stop.lng, zoom, { pitch: dist > 500 ? 38 : 58, bearing: -16 + idx * 14, duration: dur });
    else eng?.flyTo?.(stop.lat, stop.lng, zoom);
    this._syncReplayLayer(idx);
    const map = eng?.mlMap;
    if (map && typeof window !== "undefined" && window.maplibregl?.Marker) {
      if (!this._activePin) {
        const el = document.createElement("div"); el.className = "mc-elev-scrub-pin is-replay";
        const inner = document.createElement("span"); inner.className = "mc-elev-scrub-dot"; el.appendChild?.(inner);
        this._activePin = new window.maplibregl.Marker({ element: el, anchor: "center" }).setLngLat([stop.lng, stop.lat]).addTo(map);
      } else this._activePin.setLngLat([stop.lng, stop.lat]);
    }
    this.onStateChange?.(this.getStatus());
  }

  _mountBar() {
    const host = this._getHost?.(); if (!host || typeof document === "undefined") return;
    if (this._barEl) this._barEl.remove();
    const bar = document.createElement("div"); bar.id = "mc-journey-replay-bar"; bar.className = "mc-replay-bar";
    bar.setAttribute("role", "region"); bar.setAttribute("aria-label", "旅途重温回放控制条");
    host.appendChild(bar); this._barEl = bar; this._renderBar();
  }

  _renderBar() {
    if (!this._barEl) return;
    const stop = this.waypoints[this.currentIndex]; if (!stop) return;
    const total = this.waypoints.length;
    const meta = [stop.city, stop.timestamp ? stop.timestamp.slice(0, 10) : "", stop.weather, stop.mood].filter(Boolean).join(" · ");
    this._barEl.innerHTML = `<div class="mc-replay-postcard">${stop.imageSrc ? `<img class="mc-replay-thumb" src="${escHtml(stop.imageSrc)}" alt="${escHtml(stop.name)}" />` : `<div class="mc-replay-thumb is-placeholder">🗺️</div>`}<div class="mc-replay-copy"><div class="mc-replay-title">${escHtml(stop.name)} <span class="mc-replay-step">${this.currentIndex + 1} / ${total}</span></div>${meta ? `<div class="mc-replay-meta">${escHtml(meta)}</div>` : ""}${stop.caption ? `<div class="mc-replay-caption">${escHtml(stop.caption.slice(0, 64))}</div>` : ""}</div></div><div class="mc-replay-controls"><button type="button" class="mc-btn mc-btn-xs" data-replay-act="prev" aria-label="上一站">⏮</button><button type="button" class="mc-btn mc-btn-primary mc-btn-xs" data-replay-act="toggle">${this.playing ? "⏸ 暂停" : "▶ 播放"}</button><button type="button" class="mc-btn mc-btn-xs" data-replay-act="next" aria-label="下一站">⏭</button><button type="button" class="mc-btn mc-btn-xs" data-replay-act="speed" title="切换回放倍速">${this.speed}x</button><input type="range" class="mc-replay-slider" min="0" max="${Math.max(0, total - 1)}" value="${this.currentIndex}" aria-label="旅途进度" /><button type="button" class="mc-btn mc-btn-ghost mc-btn-xs" data-replay-act="stop">⏹ 停止</button></div>`;
    this._barEl.querySelector('[data-replay-act="prev"]')?.addEventListener("click", () => this.prev());
    this._barEl.querySelector('[data-replay-act="toggle"]')?.addEventListener("click", () => this.togglePlay());
    this._barEl.querySelector('[data-replay-act="next"]')?.addEventListener("click", () => this.next());
    this._barEl.querySelector('[data-replay-act="speed"]')?.addEventListener("click", () => this.setSpeed());
    this._barEl.querySelector('[data-replay-act="stop"]')?.addEventListener("click", () => this.stop());
    this._barEl.querySelector(".mc-replay-slider")?.addEventListener("input", (ev) => this.seekTo(Number(ev.target.value)));
  }

  destroy() { this.stop({ silent: true }); }
}
