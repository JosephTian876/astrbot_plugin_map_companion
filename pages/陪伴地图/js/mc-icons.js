/**
 * 陪伴地图 · 统一 1.6px 单色线性 SVG 图标系统 (mc-icons.js)
 * ----------------------------------------------------------------------------
 * 彻底替换移动端浮控轨、搜索栏、顶栏、底抽屉与 3D 地球 HUD 中的系统彩色 Emoji，
 * 100% 跟随 currentColor（亮纸主题温润墨色 / 星夜主题清澈月白），0 外部图标字体依赖。
 */

export const MC_ICON_PATHS = Object.freeze({
  search: '<circle cx="11" cy="11" r="6.8"/><path d="m20 20-4.2-4.2"/>',
  layers: '<polygon points="12 3.5 3.5 8 12 12.5 20.5 8 12 3.5"/><path d="M3.5 12.5 12 17l8.5-4.5"/><path d="M3.5 17 12 21.5 20.5 17"/>',
  locate: '<circle cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3"/>',
  pin: '<path d="M12 21s-6.5-5.3-6.5-10.5a6.5 6.5 0 1 1 13 0C18.5 15.7 12 21 12 21Z"/><circle cx="12" cy="10.5" r="2.2"/>',
  home: '<path d="M3.5 10.8 12 4l8.5 6.8"/><path d="M5.5 9.8V19.5a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V9.8"/><path d="M9.8 20.5v-5.8h4.4v5.8"/>',
  toolbox: '<rect x="3.5" y="7.5" width="17" height="12.5" rx="2"/><path d="M8.5 7.5V5.5a1.5 1.5 0 0 1 1.5-1.5h4a1.5 1.5 0 0 1 1.5 1.5v2"/><path d="M3.5 12.5h17M10 12.5v2.2M14 12.5v2.2"/>',
  image: '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="9.5" r="1.5"/><path d="m4.2 17.2 4.6-4.6 3.4 3.4 3.1-3.1 4.5 4.3"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.2M12 18.8V21M4.9 6.5l1.8 1.2M17.3 16.3l1.8 1.2M3 12h2.2M18.8 12H21M4.9 17.5l1.8-1.2M17.3 7.7l1.8-1.2"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  compass: '<circle cx="12" cy="12" r="8.5"/><polygon points="15.8 8.2 13.7 13.7 8.2 15.8 10.3 10.3 15.8 8.2"/>',
  ruler: '<path d="M16.2 3.8 20.2 7.8 7.8 20.2 3.8 16.2Z"/><path d="m13.2 6.8 1.8 1.8M10.4 9.6l1.8 1.8M7.6 12.4l1.8 1.8"/>',
  globe: '<circle cx="12" cy="12" r="8.5"/><ellipse cx="12" cy="12" rx="3.8" ry="8.5"/><path d="M3.8 12h16.4M5.2 7.8h13.6M5.2 16.2h13.6"/>',
  mail: '<rect x="3.5" y="5.5" width="17" height="13" rx="2"/><path d="m4.5 6.8 7.5 5.8 7.5-5.8"/>',
  wrench: '<path d="M14.7 6.3a4.5 4.5 0 0 0-5.4 6.1L4.2 17.5a1.6 1.6 0 0 0 2.3 2.3l5.1-5.1a4.5 4.5 0 0 0 6.1-5.4l-2.6 2.6-2.2-.8-.8-2.2Z"/>',
  cloud: '<path d="M7 18h10.5a4 4 0 0 0 .8-7.9A5.5 5.5 0 0 0 7.7 8.6 4.2 4.2 0 0 0 7 18Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6"/>',
  moon: '<path d="M19.5 14.5A7.5 7.5 0 0 1 9.5 4.5a7.8 7.8 0 1 0 10 10Z"/>',
  sunset: '<path d="M3 17.5h18M7.5 17.5a4.5 4.5 0 0 1 9 0M12 7v2.5M6.3 10.5l1.6 1.6M17.7 10.5l-1.6 1.6"/>',
  footprints: '<circle cx="5.5" cy="18" r="2"/><circle cx="18.5" cy="6" r="2"/><path d="M7.5 18h4a3.5 3.5 0 0 0 0-7h-1a3.5 3.5 0 0 1 0-7h6"/>',
  fog: '<path d="M4 9h14M6 13h14M3.5 17h12"/>',
  camera: '<path d="M4 8.5h3l1.6-2.5h6.8L17 8.5h3a1.5 1.5 0 0 1 1.5 1.5v8a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 18v-8A1.5 1.5 0 0 1 4 8.5Z"/><circle cx="12" cy="13.8" r="3.2"/>',
  heart: '<path d="M12 19.6 4.8 12.8a4.6 4.6 0 0 1 6.5-6.5l.7.7.7-.7a4.6 4.6 0 0 1 6.5 6.5Z"/>',
  phone: '<rect x="6.5" y="3" width="11" height="18" rx="2"/><path d="M10.5 17.8h3"/>',
  mountain: '<path d="m3 19 6.2-10.5 4.2 6.5 2.6-3.8L21 19Z"/>',
  tag: '<path d="M4 11.5V5a1 1 0 0 1 1-1h6.5l8.3 8.3a1.4 1.4 0 0 1 0 2l-5.5 5.5a1.4 1.4 0 0 1-2 0Z"/><circle cx="8.2" cy="8.2" r="1.1"/>',
  building: '<rect x="5" y="4" width="14" height="16.5" rx="1"/><path d="M9 8h2M13 8h2M9 12h2M13 12h2M10 20.5V16h4v4.5"/>',
  cube: '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9Z"/><path d="M12 12v9M12 12l8-4.5M12 12 4 7.5"/>',
  walk: '<circle cx="12" cy="5.2" r="1.8"/><path d="M9.5 11.5 12 9l2.8 2.2M12 9v5.2l-2.8 5.3M12 14.2l3 5.3"/>',
  orbit: '<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4.5v3.8h-3.8"/>',
  dice: '<rect x="4" y="4" width="16" height="16" rx="2.5"/><circle cx="8.5" cy="8.5" r="0.9" fill="currentColor"/><circle cx="12" cy="12" r="0.9" fill="currentColor"/><circle cx="15.5" cy="15.5" r="0.9" fill="currentColor"/>',
  box: '<path d="M3.5 8.5 12 4l8.5 4.5v7L12 20l-8.5-4.5Z"/><path d="M3.5 8.5 12 13l8.5-4.5M12 13v7"/>',
  help: '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.6a2.5 2.5 0 1 1 3.7 2.2c-.8.4-1.3 1-1.3 1.9"/><circle cx="12" cy="16.8" r="0.6" fill="currentColor"/>',
  leaf: '<path d="M19.5 4.5C12 4.5 6 8.5 5 18.5c9-1 14.5-6.5 14.5-14Z"/><path d="M5 18.5c3.5-3.5 7-6.5 11.5-9.5"/>',
  satellite: '<path d="m13.5 6.5 4 4-5.5 5.5-4-4Z"/><path d="m6.5 3.5 3.5 3.5-2.5 2.5-3.5-3.5Z"/><path d="m14.5 14.5 3.5 3.5-2.5 2.5-3.5-3.5Z"/><path d="M5 16.5a3.5 3.5 0 0 0 2.5 2.5"/>',
  map: '<path d="m3.5 6.2 5.5-2.2 6 2.4 5.5-2.2v13.6l-5.5 2.2-6-2.4-5.5 2.2Z"/><path d="M9 4v13.6M15 6.4V20"/>',
  palette: '<circle cx="12" cy="12" r="8.5"/><circle cx="9" cy="10" r="1"/><circle cx="12.5" cy="8.2" r="1"/><circle cx="15.5" cy="10.8" r="1"/><path d="M14.5 15.5a2 2 0 1 0 2 2"/>',
  brush: '<path d="m18.5 4.5-8.2 8.2a3.5 3.5 0 0 0-4.8 4.8c2.2.5 4.6-.2 6-1.6l8.2-8.2Z"/>',
  edit: '<path d="m15.5 5.5 3 3-9.5 9.5H6v-3Z"/><path d="M13 8l3 3"/>',
  eye: '<path d="M2.5 12s3.8-6 9.5-6 9.5 6 9.5 6-3.8 6-9.5 6-9.5-6-9.5-6Z"/><circle cx="12" cy="12" r="2.6"/>',
  target: '<circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="3"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2"/>',
  sliders: '<path d="M4 7h16M4 12h16M4 17h16"/><circle cx="9" cy="7" r="1.8" fill="var(--mc-surface, currentColor)"/><circle cx="15" cy="12" r="1.8" fill="var(--mc-surface, currentColor)"/><circle cx="10.5" cy="17" r="1.8" fill="var(--mc-surface, currentColor)"/>',
  book: '<path d="M4 5.5h5.5A2.5 2.5 0 0 1 12 8v11.5A2 2 0 0 0 10 17.5H4Z"/><path d="M20 5.5h-5.5A2.5 2.5 0 0 0 12 8v11.5a2 2 0 0 1 2-2h6Z"/>',
  door: '<path d="M14 4H6.5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1H14"/><path d="M10.5 12h9M16.5 9l3 3-3 3"/>',
  stairs: '<path d="M4 19h5v-4.5h5V10h5V5.5"/>',
  lock: '<rect x="5" y="10.5" width="14" height="9.5" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3"/>',
  radar: '<circle cx="12" cy="12" r="1.6" fill="currentColor"/><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.5 5.5a9.2 9.2 0 0 0 0 13M18.5 5.5a9.2 9.2 0 0 1 0 13"/>',
  plane: '<path d="M20.5 4.5 3.5 11l6.8 2.4L13 20.5Z"/><path d="m10.3 13.4 10.2-8.9"/>',
  clipboard: '<rect x="5.5" y="5" width="13" height="15.5" rx="2"/><path d="M9 5V3.8h6V5"/>',
  bulb: '<path d="M9 17.5h6M10 20.5h4M8.5 14.5a5.5 5.5 0 1 1 7 0c-.6.6-1 1.4-1 2.2v.8h-5v-.8c0-.8-.4-1.6-1-2.2Z"/>',
  expand: '<path d="M14 4h6v6M10 20H4v-6M20 4l-6 6M4 20l6-6"/>',
  popout: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  dot: '<circle cx="12" cy="12" r="4.5" fill="currentColor" stroke="none"/>',
});

export function mcIcon(name, { className = "", size = "1em", strokeWidth = 1.6 } = {}) {
  const key = String(name || "").trim();
  const body = MC_ICON_PATHS[key] || MC_ICON_PATHS.pin;
  const cls = className ? `mc-ico ${className}` : "mc-ico";
  return `<svg class="${cls}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="${strokeWidth}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export function escIconText(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function mcIconLabel(name, text, opts = {}) {
  return `${mcIcon(name, opts)}<span>${escIconText(text)}</span>`;
}

const TRANSIT_MODE_TABLE = Object.freeze({
  bike: Object.freeze({ mode: "bike", icon: "🚲", label: "骑行" }),
  walk: Object.freeze({ mode: "walk", icon: "🚶", label: "步行" }),
  car: Object.freeze({ mode: "car", icon: "🚗", label: "驾车" }),
  taxi: Object.freeze({ mode: "taxi", icon: "🚕", label: "打车" }),
  bus: Object.freeze({ mode: "bus", icon: "🚌", label: "公交" }),
  subway: Object.freeze({ mode: "subway", icon: "🚇", label: "轨交" }),
  tram: Object.freeze({ mode: "tram", icon: "🚊", label: "电车" }),
  rail: Object.freeze({ mode: "rail", icon: "🚆", label: "列车" }),
  flight: Object.freeze({ mode: "flight", icon: "✈️", label: "航班" }),
  ferry: Object.freeze({ mode: "ferry", icon: "⛴️", label: "轮渡" }),
  commuting: Object.freeze({ mode: "commuting", icon: "🚌", label: "通勤" }),
  stay: Object.freeze({ mode: "stay", icon: "📍", label: "停留" }),
});

const TRANSIT_MODE_ALIASES = Object.freeze({
  bike: "bike", cycling: "bike", bicycle: "bike", cycle: "bike", ebike: "bike",
  walk: "walk", walking: "walk", foot: "walk", on_foot: "walk", stroll: "walk", hike: "walk", hiking: "walk",
  car: "car", drive: "car", driving: "car", in_vehicle: "car", auto: "car",
  taxi: "taxi", ridehail: "taxi", cab: "taxi", rideshare: "taxi",
  bus: "bus", transit: "bus", coach: "bus", shuttle: "bus",
  commuting: "commuting",
  subway: "subway", metro: "subway", underground: "subway",
  tram: "tram", streetcar: "tram", light_rail: "tram", lightrail: "tram",
  rail: "rail", train: "rail", hsr: "rail", high_speed_rail: "rail", shinkansen: "rail", railway: "rail",
  flight: "flight", plane: "flight", air: "flight", airplane: "flight", fly: "flight", flying: "flight",
  ferry: "ferry", ship: "ferry", boat: "ferry", cruise: "ferry", water_taxi: "ferry",
  stay: "stay", idle: "stay", staying: "stay", stationary: "stay", resting: "stay",
});

export function resolveTransitModeMeta(mode = "") {
  const raw = String(mode ?? "").trim().toLowerCase();
  const canonical = TRANSIT_MODE_ALIASES[raw];
  if (canonical && TRANSIT_MODE_TABLE[canonical]) {
    return TRANSIT_MODE_TABLE[canonical];
  }
  return { mode: raw || "unknown", icon: "🧭", label: "前行" };
}
