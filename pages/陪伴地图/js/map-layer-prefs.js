/**
 * 陪伴地图 · 轻量底图偏好解析纯函数 (map-layer-prefs.js)
 * 优先级：URL ?layer= > 服务端 ui_prefs.map_layer_mode > 本地缓存 > config.default_map_style > config.map_layer_mode
 */

export const VALID_MAP_LAYER_MODES = Object.freeze([
  "vector3d",
  "satellite",
  "night",
  "sentinel2",
  "classic",
]);

const VALID_SET = new Set(VALID_MAP_LAYER_MODES);

export function normalizeClientMapLayerMode(raw, fallback = null) {
  const clean = String(raw || "").trim().toLowerCase();
  if (!clean) return fallback;
  if (clean === "3d_buildings") return "vector3d";
  return VALID_SET.has(clean) ? clean : fallback;
}

export function readLayerModeFromSearch(search = typeof window !== "undefined" ? window.location?.search : "") {
  try {
    const raw = new URLSearchParams(String(search || "")).get("layer");
    return normalizeClientMapLayerMode(raw, null);
  } catch (_) {
    return null;
  }
}

export function resolveInitialMapLayerMode({
  search = typeof window !== "undefined" ? window.location?.search : "",
  uiPrefs = null,
  savedLayer = null,
  defaultMapStyle = null,
  configLayerMode = null,
} = {}) {
  const fromUrl = readLayerModeFromSearch(search);
  if (fromUrl) return { mode: fromUrl, source: "url" };

  const fromServerPrefs = normalizeClientMapLayerMode(uiPrefs?.map_layer_mode, null);
  if (fromServerPrefs) return { mode: fromServerPrefs, source: "server_ui_prefs" };

  const fromSaved = normalizeClientMapLayerMode(savedLayer, null);
  if (fromSaved) return { mode: fromSaved, source: "local_storage" };

  const rawDefault = String(defaultMapStyle || "").trim().toLowerCase();
  if (rawDefault && rawDefault !== "vector") {
    const mappedDefault = normalizeClientMapLayerMode(rawDefault, null);
    if (mappedDefault) return { mode: mappedDefault, source: "config_default" };
  }

  const fromConfig = normalizeClientMapLayerMode(configLayerMode, null);
  if (fromConfig) return { mode: fromConfig, source: "config_layer" };

  return { mode: "vector3d", source: "fallback" };
}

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

function optionalNumber(value) {
  if (typeof value !== "number" && (typeof value !== "string" || !value.trim())) return null;
  return Number.isFinite(Number(value)) ? Number(value) : null;
}

// Location is authoritative only within its sharing window. Never reconstruct
// a missing position from a previous distance arc or an unconfigured default.
export function resolveUserFocusLatLng(state, snap = state?.scene_snapshot, now = Date.now() / 1000) {
  if (!state || state.scope === "group" || state.scope_kind === "group") return null;
  const live = "user_live_context" in state ? state.user_live_context : state.user_device_context ?? snap?.user_live_context;
  if (live?.scope_kind === "group") return null;
  const loc = live?.location;
  const home = "user_home" in state ? state.user_home : snap?.user_home;
  const cfg = state.config || {};
  const revoked = [home?.freshness, loc?.freshness, live?.location_source, live?.freshness].includes("revoked");
  if (revoked || state.deviceSyncPending) return null;
  const fallback = home?.home_base || (home?.city_configured !== false && !String(home?.source || "").startsWith("reality_phone") &&
    !home?.stale && !["fresh", "stale_recent", "stale_travel", "expired"].includes(home?.freshness) ? home : null);
  const legacy = !("user_home" in state) && !home && cfg.user_home_city
    ? { lat: cfg.user_home_lat, lng: cfg.user_home_lng, city: cfg.user_home_city } : null;
  for (const point of [loc, home?.current_presence || home, fallback || legacy]) {
    if (!point || point.available === false || point.city_configured === false) continue;
    const lat = optionalNumber(point.lat), lng = optionalNumber(point.lng);
    if (lat === null || lng === null || Math.abs(lat) > 90 || Math.abs(lng) > 180) continue;
    const phone = point === loc || String(point.source || "").startsWith("reality_phone") || point.stale ||
      ["fresh", "stale_recent", "stale_travel"].includes(point.freshness);
    const freshness = point.freshness || (point === loc && live.location_source);
    if (freshness === "expired" || freshness === "revoked" || point === loc && live.available === false && !point.stale) continue;
    if (!phone && (!point.city_configured && !point.city || home?.city_configured === false)) continue;
    if (phone && point !== loc && loc?.available === false) continue;
    const expires = optionalNumber(point.expires_at), retained = optionalNumber(point.retained_until);
    const stale = phone && (point.stale || point.is_stale || point.fresh === false ||
      point.source === "reality_phone_stale" || ["stale_recent", "stale_travel"].includes(freshness) ||
      expires !== null && now >= expires);
    if (phone && (retained !== null && now >= retained ||
        expires !== null && now >= expires && retained === null)) continue;
    const isLive = phone && !stale;
    const label = String(point.display_label || point.label || point.city || (phone ? "我的位置" : "常驻城市"));
    const captured = optionalNumber(point.captured_at ?? point.observed_at);
    const age = captured ? Math.max(0, (now - captured) / 60) :
      optionalNumber(point.age_minutes) ?? (optionalNumber(point.age_seconds) ?? NaN) / 60;
    const hint = stale ? "上次定位" + (Number.isFinite(age) ? " · " + formatStaleAgeShort(age) : "") :
      isLive ? "" : "手机定位未开启 · 常驻城市";
    const tier = stale ? "stale_recent" : isLive ? "fresh" : "static";
    return {
      lat, lng, label, tier, isLive, zoom: isLive ? 15 : 12.6, city: point.city || "",
      stale: Boolean(stale), freshness: stale && freshness === "stale_travel" ? freshness : tier,
      accuracyM: optionalNumber(point.accuracy_m), ageMinutes: Number.isFinite(age) ? Math.round(age) : null,
      statusPill: hint, showCanvasHint: !isLive, statusKey: [tier, label, hint].join("|"),
      staleHint: isLive ? "" : String(point.stale_hint || hint + "（" + label + "）"),
      nextChange: (stale ? retained : expires ?? retained) || 0,
    };
  }
  return null;
}
