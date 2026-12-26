/**
 * 陪伴地图 · 轻量主题核心令牌解析器 (theme-core.js)
 * 供 state-store 与 ui-panels 在首屏 boot-shell 中零冗余使用，
 * 完整生态桥接 (ecosystem-bridge.js / ecosystem-nav-helpers.js) 延迟加载。
 */

export const CANONICAL_THEMES = Object.freeze([
  Object.freeze({ id: "dawn", label: "晨雾", note: "纸页细线与衬线标题，安静柔和", mode: "light", tileTheme: "muji_paper" }),
  Object.freeze({ id: "courtyard", label: "庭院", note: "窗格纹理与轻圆角，清爽通透", mode: "light", tileTheme: "courtyard_sage" }),
  Object.freeze({ id: "dusk", label: "暮色", note: "陶土斜纹与暖橙余晖，温暖利落", mode: "light", tileTheme: "dusk_amber" }),
  Object.freeze({ id: "night", label: "夜读", note: "墨色书页与月白经纬，低照度舒适", mode: "dark", tileTheme: "starlight_blueprint" }),
  Object.freeze({ id: "walnut", label: "深林", note: "胡桃木纹与苔绿深调，沉稳耐看", mode: "dark", tileTheme: "starlight_blueprint" }),
  Object.freeze({ id: "contrast", label: "高对比", note: "纯白高反差与醒目焦点，清晰易读", mode: "light", tileTheme: "muji_paper" }),
]);

export const CANONICAL_THEME_IDS = Object.freeze(CANONICAL_THEMES.map((t) => t.id));
export const EMBED_THEMES = Object.freeze([
  Object.freeze({ id: "botanical", label: "植韵浅色", note: "手机陪伴空间青翠浅纸色板", mode: "light", tileTheme: "courtyard_sage" }),
  Object.freeze({ id: "botanical_dark", label: "植韵深色", note: "手机陪伴空间青翠夜色色板", mode: "dark", tileTheme: "starlight_blueprint" }),
]);
export const ALL_SUPPORTED_THEMES = Object.freeze([...CANONICAL_THEMES, ...EMBED_THEMES]);
export const ALL_SUPPORTED_THEME_IDS = Object.freeze(ALL_SUPPORTED_THEMES.map((t) => t.id));
const SUPPORTED_SET = new Set(ALL_SUPPORTED_THEME_IDS);

export const THEME_LEGACY_ALIASES = Object.freeze({
  muji_paper: "dawn", warm_cream: "dawn", light: "dawn", mist: "dawn", classical_copper: "dawn",
  courtyard_sage: "courtyard", moss_courtyard: "courtyard", grove: "courtyard",
  dusk_amber: "dusk", amber_dusk: "dusk", coral: "dusk",
  starlight_blueprint: "night", midnight_ink: "night", dark: "night",
  walnut_study: "walnut", high_contrast: "contrast", hc: "contrast",
  botanical_light: "botanical",
});

const LEGACY_TILE_SET = new Set(["muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"]);

export function resolveCanonicalTheme(raw, fallback = "dawn") {
  const clean = String(raw || "").trim().toLowerCase();
  if (!clean) return SUPPORTED_SET.has(fallback) ? fallback : "dawn";
  if (SUPPORTED_SET.has(clean)) return clean;
  if (THEME_LEGACY_ALIASES[clean]) return THEME_LEGACY_ALIASES[clean];
  if (clean.endsWith("_copper")) return "dawn";
  return SUPPORTED_SET.has(fallback) ? fallback : "dawn";
}

export function resolveTileStyleTheme(themeId) {
  const clean = String(themeId || "").trim().toLowerCase();
  if (LEGACY_TILE_SET.has(clean)) return clean;
  const canonical = resolveCanonicalTheme(clean);
  return ALL_SUPPORTED_THEMES.find((t) => t.id === canonical)?.tileTheme || "muji_paper";
}

export function isDarkTheme(themeId) {
  const canonical = resolveCanonicalTheme(themeId);
  return canonical === "night" || canonical === "walnut" || canonical === "botanical_dark";
}

export function getThemeLabel(themeId) {
  const canonical = resolveCanonicalTheme(themeId);
  return ALL_SUPPORTED_THEMES.find((t) => t.id === canonical)?.label || canonical;
}

export function resolveKnownThemeOrNull(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  return clean && (SUPPORTED_SET.has(clean) || THEME_LEGACY_ALIASES[clean]) ? resolveCanonicalTheme(clean) : null;
}

export function followsCottage(config) {
  return ["auto_follow_cottage", "auto", "follow_cottage"].includes(
    String(config?.ui_theme_configured || config?.ui_theme || "").trim().toLowerCase()
  );
}

export function displayTheme(state, locked = globalThis.window?.__MC_ANDROID_LOCKED_THEME__) {
  const config = state?.config || {};
  const fixed = resolveKnownThemeOrNull(config.ui_theme_configured);
  const cottage = state?.liveCottageTheme || state?.companion_snapshot?.ui_theme ||
    config.cottage_ui_theme || state?.scene_snapshot?.ui_theme;
  const hostFallback = typeof state?.hostDarkMode === "boolean" ? (state.hostDarkMode ? "night" : "dawn") : null;
  return resolveCanonicalTheme(locked || state?.initialTheme ||
    (followsCottage(config) ? (cottage || hostFallback) : fixed) || config.ui_theme || state?.world?.theme_id);
}

export const POLARITY_THEMES = new Set(["light", "dark"]);
export function readThemeFromSearchInfo(search = "") {
  try {
    const raw = String(new URLSearchParams(String(search || "")).get("theme") || "").trim().toLowerCase();
    const theme = resolveKnownThemeOrNull(raw);
    return { raw, theme, generic: Boolean(theme && POLARITY_THEMES.has(raw)) };
  } catch (_) { return { raw: "", theme: null, generic: false }; }
}
export function readThemeFromSearch(search = "") { return readThemeFromSearchInfo(search).theme; }

export function resolveBootstrapUrlTheme(search = "", config = {}, cottageTheme = "") {
  const info = readThemeFromSearchInfo(search);
  if (!info.theme) return null;
  if (!info.generic) return info.theme;
  const cottage = resolveKnownThemeOrNull(cottageTheme);
  if (followsCottage(config) && cottage) return info.raw === "light" || isDarkTheme(cottage) === (info.raw === "dark") ? null : info.theme;
  const fixed = resolveKnownThemeOrNull(config?.ui_theme_configured);
  if (fixed && info.raw === "light" && !isDarkTheme(fixed)) return null;
  return info.theme;
}

let _safeStorageAdapter = null;
export function registerSafeStorageAdapter(adapter) {
  if (adapter && typeof adapter.getItem === "function") _safeStorageAdapter = adapter;
}
export function getSafeStorageAdapter() {
  return _safeStorageAdapter;
}
