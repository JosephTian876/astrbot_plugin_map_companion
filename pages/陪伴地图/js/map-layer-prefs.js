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
