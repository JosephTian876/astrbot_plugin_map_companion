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

/**
 * 统一解析用户视角聚焦坐标（供 app.locateUser 与 mapEngine.cinematicTargetOrbit 单一真源复用）。
 * 当 city_configured === false 且无实时 GPS 时返回 null，绝不硬编码上海坐标。
 */
export function resolveUserFocusLatLng(state) {
  if (!state || state.scope === "group" || state.scope_kind === "group") return null;
  const snap = state.scene_snapshot || null;
  const live = state.user_live_context || state.user_device_context || snap?.user_live_context || null;
  const loc = live?.location;
  if (loc && loc.available !== false && Number.isFinite(Number(loc.lat)) && Number.isFinite(Number(loc.lng))) {
    return {
      lat: Number(loc.lat),
      lng: Number(loc.lng),
      isLive: true,
      label: String(loc.display_label || loc.label || loc.city || "我的位置").trim() || "我的位置",
      zoom: 15.0,
    };
  }
  const uHome = state.user_home || snap?.user_home || null;
  const dArc = snap?.distance_arc || null;
  const homeStale = Boolean(uHome?.stale || uHome?.freshness === "stale_recent" || uHome?.source === "reality_phone_stale");
  if (uHome?.city_configured === false && !homeStale) return null;
  const rawLat = dArc?.user_lat ?? uHome?.lat;
  const rawLng = dArc?.user_lng ?? uHome?.lng;
  if (rawLat === null || rawLat === undefined || rawLat === "" || rawLng === null || rawLng === undefined || rawLng === "") return null;
  const lat = Number(rawLat);
  const lng = Number(rawLng);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  return {
    lat,
    lng,
    isLive: false,
    label: String(uHome?.display_label || uHome?.city || dArc?.user_city || "常驻城市").trim() || "常驻城市",
    zoom: 12.6,
  };
}
