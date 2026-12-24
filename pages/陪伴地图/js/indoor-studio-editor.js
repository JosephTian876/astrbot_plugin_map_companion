/**
 * 陪伴地图 v2.3 · 多楼层居所、地板材质工坊、房型改造与智能软装控制器
 * ----------------------------------------------------------------------------
 * - 6 套纯矢量 SVG <pattern> 建筑地板材质 + 实时缩略色卡预览
 * - 全套高清内联矢量图标（杜绝 Windows 下 SVG <text> 缺字方块 □）
 * - 智能房间标签防遮挡定位（自动避开门扇弧线与底排狭窄截断）
 * - 房间类型智能家具推荐、90° 旋转、严格避开门扇避让区的「智能贴墙整理」与 4 标签工坊
 */
import { renderIndoorArchitectTab, bindIndoorArchitectEvents } from "./indoor-architect-panel.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

// ==================== 1. 6 套建筑级 SVG <pattern> 地板材质 ====================

export const FLOORING_MATERIALS = Object.freeze([
  {
    id: "oak_plank",
    label: "暖橡木地板",
    desc: "温润原木通铺木纹",
    patternId: "mc-floor-oak_plank",
  },
  {
    id: "herringbone",
    label: "人字拼木",
    desc: "经典法式人字木拼花",
    patternId: "mc-floor-herringbone",
  },
  {
    id: "slate_tile",
    label: "青灰石砖",
    desc: "哑光建筑石板工字铺",
    patternId: "mc-floor-slate_tile",
  },
  {
    id: "tatami",
    label: "和风榻榻米",
    desc: "细密蔺草织席与素边",
    patternId: "mc-floor-tatami",
  },
  {
    id: "terrazzo",
    label: "柔白水磨石",
    desc: "浅石底色配彩色碎石粒",
    patternId: "mc-floor-terrazzo",
  },
  {
    id: "woven_rug",
    label: "复古地毯",
    desc: "暖调织物菱格肌理",
    patternId: "mc-floor-woven_rug",
  },
]);

export const FLOORING_MATERIAL_IDS = Object.freeze(FLOORING_MATERIALS.map((m) => m.id));

export function normalizeFlooringId(raw, roomKind = "living") {
  const val = String(raw || "").trim().toLowerCase();
  if (FLOORING_MATERIAL_IDS.includes(val)) return val;
  const defaults = {
    living: "oak_plank",
    study: "herringbone",
    music: "herringbone",
    atelier: "oak_plank",
    bedroom: "oak_plank",
    balcony: "slate_tile",
    kitchen: "terrazzo",
    dining: "oak_plank",
    tea: "tatami",
    courtyard: "slate_tile",
    alchemy: "slate_tile",
    observatory: "slate_tile",
    hallway: "terrazzo",
  };
  return defaults[String(roomKind || "living").toLowerCase()] || "oak_plank";
}

export function getFlooringPatternFill(flooring, roomKind = "living") {
  const id = normalizeFlooringId(flooring, roomKind);
  return `url(#mc-floor-${id})`;
}

const FLOOR_PATTERNS = {
  oak_plank: idPrefix => `<pattern id="${idPrefix}oak_plank" width="48" height="24" patternUnits="userSpaceOnUse">
      <rect width="48" height="24" fill="var(--mc-indoor-floor)" />
      <rect x="0" y="0" width="48" height="12" fill="var(--mc-indoor-wood)" fill-opacity="0.16" />
      <rect x="0" y="12" width="48" height="12" fill="var(--mc-indoor-wood)" fill-opacity="0.10" />
      <line x1="0" y1="12" x2="48" y2="12" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.22" stroke-width="0.7" />
      <line x1="0" y1="24" x2="48" y2="24" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.22" stroke-width="0.7" />
      <line x1="18" y1="0" x2="18" y2="12" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.18" stroke-width="0.6" />
      <line x1="38" y1="12" x2="38" y2="24" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.18" stroke-width="0.6" />
      <path d="M4 5 Q11 4 16 6 M24 18 Q30 16.5 36 18.5" fill="none" stroke="var(--mc-indoor-wood)" stroke-opacity="0.24" stroke-width="0.6" />
    </pattern>`,
  herringbone: idPrefix => `<pattern id="${idPrefix}herringbone" width="28" height="28" patternUnits="userSpaceOnUse">
      <rect width="28" height="28" fill="var(--mc-indoor-floor-alt)" />
      <path d="M0 14 L14 0 L28 14 M0 28 L14 14 L28 28" fill="none" stroke="var(--mc-indoor-wood)" stroke-opacity="0.34" stroke-width="1.1" />
      <path d="M7 7 L14 14 L21 7" fill="none" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.20" stroke-width="0.7" />
      <polygon points="0,14 14,0 14,7 7,14" fill="var(--mc-indoor-wood)" fill-opacity="0.14" />
      <polygon points="14,14 28,0 28,7 21,14" fill="var(--mc-indoor-wood)" fill-opacity="0.09" />
    </pattern>`,
  slate_tile: idPrefix => `<pattern id="${idPrefix}slate_tile" width="36" height="36" patternUnits="userSpaceOnUse">
      <rect width="36" height="36" fill="var(--mc-indoor-floor-alt)" />
      <rect x="0.6" y="0.6" width="16.8" height="16.8" rx="1" fill="var(--mc-map-land-stroke)" fill-opacity="0.14" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.22" stroke-width="0.7" />
      <rect x="18.6" y="0.6" width="16.8" height="16.8" rx="1" fill="var(--mc-map-land-stroke)" fill-opacity="0.09" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.22" stroke-width="0.7" />
      <rect x="9.6" y="18.6" width="16.8" height="16.8" rx="1" fill="var(--mc-map-land-stroke)" fill-opacity="0.12" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.22" stroke-width="0.7" />
      <line x1="0" y1="18" x2="36" y2="18" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.20" stroke-width="0.7" />
    </pattern>`,
  tatami: idPrefix => `<pattern id="${idPrefix}tatami" width="44" height="22" patternUnits="userSpaceOnUse">
      <rect width="44" height="22" fill="var(--mc-indoor-floor)" />
      <rect x="1" y="1" width="42" height="20" fill="var(--mc-indoor-plant)" fill-opacity="0.13" stroke="var(--mc-indoor-plant)" stroke-opacity="0.34" stroke-width="1.3" />
      <line x1="2" y1="5" x2="42" y2="5" stroke="var(--mc-indoor-wood)" stroke-opacity="0.16" stroke-width="0.6" />
      <line x1="2" y1="9" x2="42" y2="9" stroke="var(--mc-indoor-wood)" stroke-opacity="0.16" stroke-width="0.6" />
      <line x1="2" y1="13" x2="42" y2="13" stroke="var(--mc-indoor-wood)" stroke-opacity="0.16" stroke-width="0.6" />
      <line x1="2" y1="17" x2="42" y2="17" stroke="var(--mc-indoor-wood)" stroke-opacity="0.16" stroke-width="0.6" />
    </pattern>`,
  terrazzo: idPrefix => `<pattern id="${idPrefix}terrazzo" width="40" height="40" patternUnits="userSpaceOnUse">
      <rect width="40" height="40" fill="var(--mc-surface-soft)" />
      <polygon points="6,8 11,6 10,12" fill="var(--mc-accent)" fill-opacity="0.26" />
      <polygon points="24,10 29,9 27,15" fill="var(--mc-indoor-plant)" fill-opacity="0.26" />
      <polygon points="14,24 19,22 18,28" fill="var(--mc-indoor-wood)" fill-opacity="0.32" />
      <polygon points="31,27 36,25 35,31" fill="var(--mc-indoor-furn-stroke)" fill-opacity="0.22" />
      <circle cx="8" cy="32" r="1.8" fill="var(--mc-accent)" fill-opacity="0.22" />
      <circle cx="33" cy="8" r="1.4" fill="var(--mc-indoor-wood)" fill-opacity="0.28" />
    </pattern>`,
  woven_rug: idPrefix => `<pattern id="${idPrefix}woven_rug" width="24" height="24" patternUnits="userSpaceOnUse">
      <rect width="24" height="24" fill="var(--mc-indoor-fabric)" fill-opacity="0.72" />
      <path d="M12 2 L22 12 L12 22 L2 12 Z" fill="none" stroke="var(--mc-accent)" stroke-opacity="0.28" stroke-width="1" />
      <path d="M0 0 L24 24 M24 0 L0 24" stroke="var(--mc-indoor-furn-stroke)" stroke-opacity="0.10" stroke-width="0.6" />
      <circle cx="12" cy="12" r="1.8" fill="var(--mc-accent)" fill-opacity="0.26" />
    </pattern>`,
};

export function buildFlooringPatternDefs(idPrefix = "mc-floor-") {
  return Object.values(FLOOR_PATTERNS).map(render => render(idPrefix)).join("");
}

export function renderFlooringSwatchSvg(flooringId, prefix = "mc-sw-") {
  const id = normalizeFlooringId(flooringId);
  const pid = prefix;
  return `
    <svg class="mc-flooring-swatch-svg" viewBox="0 0 44 28" width="44" height="28" aria-hidden="true">
      <defs>${FLOOR_PATTERNS[id](pid)}</defs>
      <rect x="0.5" y="0.5" width="43" height="27" rx="4" fill="url(#${pid}${id})" stroke="var(--mc-line-firm)" stroke-width="1" />
    </svg>
  `;
}

// ==================== 2. 高清内联矢量图标库（0 缺字方块） ====================

const ICON_PATHS = Object.freeze({
  living: '<rect x="2.5" y="6.5" width="11" height="5" rx="1.5" /><path d="M4 6.5V4.8C4 4 4.6 3.5 5.4 3.5h5.2c.8 0 1.4.5 1.4 1.3v1.7M4 11.5v1.6M12 11.5v1.6" />',
  study: '<path d="M3 3.5h4.2c.5 0 .8.3.8.8v8.2c0-.5-.4-.9-1-.9H3V3.5zM13 3.5H8.8c-.5 0-.8.3-.8.8v8.2c0-.5.4-.9 1-.9H13V3.5z" />',
  music: '<path d="M6 12V4.5l6-1.5v7.5" /><circle cx="4.5" cy="12" r="1.6" /><circle cx="10.5" cy="10.5" r="1.6" />',
  atelier: '<path d="M8 2.5L3 13.5M8 2.5L13 13.5M4.4 9.5h7.2" /><rect x="4.5" y="4.5" width="7" height="5" rx="0.8" />',
  bedroom: '<rect x="2.5" y="7" width="11" height="4.8" rx="1.2" /><path d="M2.5 9V5.2M13.5 11.8v1.4M2.5 11.8v1.4M4.8 7V5.6h2.8V7" />',
  balcony: '<path d="M8 13.2V6.8M8 9.2C5.2 9.2 4 7 4 4.6c2.2 0 4 1.4 4 4.6zM8 8.2C10.8 8.2 12 6 12 3.8c-2.2 0-4 1.2-4 4.4z" />',
  kitchen: '<path d="M4 7h6.5v3.5a2.8 2.8 0 0 1-2.8 2.8H6.8A2.8 2.8 0 0 1 4 10.5V7zM10.5 7.8h1.5a1.5 1.5 0 0 1 0 3h-1.5M5.8 4.6c0-.8.6-1.2.6-1.8M8.4 4.6c0-.8.6-1.2.6-1.8" />',
  dining: '<path d="M3 7.5h10M4.5 7.5v5M11.5 7.5v5M5.5 5h5" />',
  tea: '<path d="M3.5 7.2h9v2.6a3.5 3.5 0 0 1-3.5 3.5H7a3.5 3.5 0 0 1-3.5-3.5V7.2zM6 4.6c.4-.8 0-1.3.4-2M9.5 4.6c.4-.8 0-1.3.4-2" />',
  courtyard: '<path d="M6.5 13.5V3M10 13.5V4.5M6.5 6.5l-2.5-1.5M10 8l2.5-1.5M6.5 10l-2-1" />',
  alchemy: '<path d="M6.5 3h3M7 3v3.2L3.8 11.8A1.2 1.2 0 0 0 4.9 13.5h6.2a1.2 1.2 0 0 0 1.1-1.7L9 6.2V3M5.4 10.2h5.2" />',
  observatory: '<path d="M3.5 10.5l7.8-5.4 1.5 2.2-7.8 5.4-1.5-2.2zM8 9.2l-1.5 4.3M8 9.2l2.6 4.3" />',
  hallway: '<rect x="4" y="2.5" width="8" height="11" rx="1" /><circle cx="10" cy="8.2" r="0.8" fill="currentColor" />',
  home: '<path d="M2.5 8L8 3l5.5 5M4.2 7v6h7.6V7M6.8 13V9.6h2.4V13" />',
  floor: '<path d="M2.5 6.5L8 3.5l5.5 3L8 9.5l-5.5-3zM2.5 9.8L8 12.8l5.5-3" />',
  mobile: '<rect x="2" y="5" width="9.5" height="6.5" rx="1.4" /><path d="M11.5 7.2h1.8l1.2 1.8v2.5h-3" /><circle cx="5" cy="12" r="1.4" /><circle cx="11.5" cy="12" r="1.4" />',
  rotate: '<path d="M12.2 6.8A4.6 4.6 0 1 0 12.6 10M12.5 3.6v3.4H9.1" />',
  snap: '<path d="M4.5 3.5v5.2a3.5 3.5 0 0 0 7 0V3.5M4.5 6h2M9.5 6h2" />',
  studio: '<path d="M3 13l3.2-.8L12.6 5.8a1.6 1.6 0 0 0-2.3-2.3L3.9 9.9 3 13z" />',
  door: '<path d="M3 13V3.5h5.5V13M8.5 3.5A5.5 5.5 0 0 1 14 9" stroke-dasharray="2 1.5" />',
});

export function renderInlineSvgIcon(kind = "home", size = 14) {
  const key = String(kind || "home").trim().toLowerCase();
  const pathSvg = ICON_PATHS[key] || ICON_PATHS.home;
  return `<svg class="mc-inline-ico" viewBox="0 0 16 16" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${pathSvg}</svg>`;
}

export function renderSvgGlyphGroup(kind = "home", x = 0, y = 0, scale = 0.78, stroke = "var(--mc-accent-ink)") {
  const key = String(kind || "home").trim().toLowerCase();
  const pathSvg = ICON_PATHS[key] || ICON_PATHS.home;
  return `<g transform="translate(${x.toFixed(1)}, ${y.toFixed(1)}) scale(${scale})" fill="none" stroke="${stroke}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" pointer-events="none">${pathSvg}</g>`;
}

// ==================== 3. 门扇避让区几何与智能房间标签定位 ====================

export function getRoomDoorList(room) {
  const list = [];
  if (Array.isArray(room?.doorways) && room.doorways.length) {
    for (const d of room.doorways) {
      if (d && Number.isFinite(Number(d.x)) && Number.isFinite(Number(d.y))) list.push(d);
    }
  } else if (room?.door && Number.isFinite(Number(room.door.x)) && Number.isFinite(Number(room.door.y))) {
    list.push(room.door);
  }
  return list;
}

/**
 * 计算房间内所有门扇扫掠避让区矩形（带安全边距 pad）。
 */
export function getDoorClearanceRects(room, pad = 6) {
  const rects = [];
  for (const d of getRoomDoorList(room)) {
    const x = Number(d.x);
    const y = Number(d.y);
    const r = Math.max(18, Number(d.radius) || 26);
    const ori = String(d.orientation || "right").toLowerCase();
    let rx = x;
    let ry = y;
    let rw = r;
    let rh = r;
    if (ori === "right") {
      rx = x - r;
      ry = y;
    } else if (ori === "left") {
      rx = x;
      ry = y;
    } else if (ori === "top") {
      rx = x;
      ry = y;
    } else {
      // bottom
      rx = x;
      ry = y - r;
    }
    rects.push({
      x: rx - pad,
      y: ry - pad,
      w: rw + pad * 2,
      h: rh + pad * 2,
      door: { x, y, r, orientation: ori },
    });
  }
  return rects;
}

export function rectsOverlap(a, b) {
  return !(
    a.x + a.w <= b.x ||
    b.x + b.w <= a.x ||
    a.y + a.h <= b.y ||
    b.y + b.h <= a.y
  );
}

export function isOutsideDoorClearance(item, room, pad = 6) {
  const rect = {
    x: Number(item?.x || 0),
    y: Number(item?.y || 0),
    w: Math.max(10, Number(item?.w || 24)),
    h: Math.max(10, Number(item?.h || 24)),
  };
  const doorRects = getDoorClearanceRects(room, pad);
  return doorRects.every((dr) => !rectsOverlap(rect, dr));
}

/**
 * 绘制半透明虚线「门扇避让区」扇形（软装编辑模式高亮，日常轻柔提示）。
 */
export function renderDoorClearanceZones(room, emphasized = false) {
  const doors = getRoomDoorList(room);
  if (!doors.length) return "";
  const fillOpacity = emphasized ? "0.18" : "0.07";
  const strokeOpacity = emphasized ? "0.82" : "0.35";
  return doors
    .map((d) => {
      const x = Number(d.x);
      const y = Number(d.y);
      const r = Math.max(18, Number(d.radius) || 26);
      const ori = String(d.orientation || "right").toLowerCase();
      let pathD = "";
      if (ori === "right") {
        pathD = `M ${x} ${y} L ${x} ${y + r} A ${r} ${r} 0 0 1 ${x - r} ${y} Z`;
      } else if (ori === "left") {
        pathD = `M ${x} ${y} L ${x} ${y + r} A ${r} ${r} 0 0 0 ${x + r} ${y} Z`;
      } else if (ori === "top") {
        pathD = `M ${x} ${y} L ${x + r} ${y} A ${r} ${r} 0 0 1 ${x} ${y + r} Z`;
      } else {
        pathD = `M ${x} ${y} L ${x + r} ${y} A ${r} ${r} 0 0 0 ${x} ${y - r} Z`;
      }
      return `
        <g class="mc-door-clearance-zone" pointer-events="none">
          <title>门扇避让区</title>
          <path d="${pathD}" fill="var(--mc-warn)" fill-opacity="${fillOpacity}" stroke="var(--mc-warn)" stroke-opacity="${strokeOpacity}" stroke-width="1.2" stroke-dasharray="3.5 2.5" />
        </g>
      `;
    })
    .join("");
}

/**
 * 计算房间窗户（含窗台与内垂窗帘）的避让区矩形，避免房名绶带压在窗框或拱窗上。
 */
export function getWindowObstacleRects(room, pad = 4) {
  const rects = [];
  for (const win of room?.windows || []) {
    const wx = Number(win?.x);
    const wy = Number(win?.y);
    if (!Number.isFinite(wx) || !Number.isFinite(wy)) continue;
    const ww = Math.max(24, Number(win?.w || 84));
    const side = String(win?.side || "top").toLowerCase();
    if (side === "left") {
      rects.push({ x: wx - 4 - pad, y: wy - 3 - pad, w: 18 + pad * 2, h: ww + 6 + pad * 2 });
    } else if (side === "right") {
      rects.push({ x: wx - 14 - pad, y: wy - 3 - pad, w: 18 + pad * 2, h: ww + 6 + pad * 2 });
    } else if (side === "bottom") {
      rects.push({ x: wx - 3 - pad, y: wy - 14 - pad, w: ww + 6 + pad * 2, h: 18 + pad * 2 });
    } else {
      rects.push({ x: wx - 3 - pad, y: wy - 4 - pad, w: ww + 6 + pad * 2, h: 18 + pad * 2 });
    }
  }
  return rects;
}

/**
 * 计算房间内非地毯类家具的避让区矩形，避免房名绶带压在吧台/沙发/拱窗组件上。
 */
export function getFurnitureObstacleRects(room, pad = 3) {
  const rects = [];
  for (const item of room?.furniture || []) {
    if (!item || typeof item !== "object") continue;
    const t = String(item.type || "").trim().toLowerCase();
    if (t === "rug" || t === "carpet" || item.layer === 0) continue;
    const ix = Number(item.x);
    const iy = Number(item.y);
    if (!Number.isFinite(ix) || !Number.isFinite(iy)) continue;
    const iw = Math.max(10, Number(item.w || 24));
    const ih = Math.max(10, Number(item.h || 24));
    rects.push({ x: ix - pad, y: iy - pad, w: iw + pad * 2, h: ih + pad * 2 });
  }
  return rects;
}

function rectOverlapArea(a, b) {
  const ox = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
  const oy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  return ox * oy;
}

/**
 * 智能房间标签防碰撞定位：
 * - 自动避开门扇弧线、窗户/窗帘与非地毯家具（吧台/卡座/沙发/柜体等）
 * - 底排与窄宽房间绝不挤成 2 字窄条，始终保留完整清晰胶囊底板！
 */
export function computeSmartRoomLabelPosition(room) {
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 160));
  const rh = Math.max(60, Number(room?.h || 120));
  const cleanName = String(room?.name || "房间").replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\uFE0F]/gu, "").trim() || "房间";
  const charWidth = (ch) => (ch.codePointAt(0) > 0x2e7f ? 11.2 : 6.6);
  const chars = [...cleanName];
  const fullTextW = chars.reduce((acc, ch) => acc + charWidth(ch), 0);
  const idealW = Math.min(rw - 16, Math.max(68, fullTextW + 30));
  const availTextW = Math.max(22, idealW - 28);
  let displayLabel = cleanName;
  if (fullTextW > availTextW + 1) {
    let used = 0;
    let out = "";
    const budget = Math.max(12, availTextW - 9);
    for (const ch of chars) {
      const cw = charWidth(ch);
      if (out && used + cw > budget) break;
      out += ch;
      used += cw;
    }
    displayLabel = (out || chars[0] || "房") + "…";
  }
  const pillH = 21;
  const doorRects = getDoorClearanceRects(room, 4);
  const windowRects = getWindowObstacleRects(room, 4);
  const furnRects = getFurnitureObstacleRects(room, 3);
  const archRects = [...doorRects, ...windowRects];

  const minX = rx + 8;
  const maxX = Math.max(minX, rx + rw - idealW - 8);
  const minY = ry + 8;
  const maxY = Math.max(minY, ry + rh - pillH - 8);
  const midX = clamp(rx + (rw - idealW) * 0.5, minX, maxX);
  const midY = clamp(ry + (rh - pillH) * 0.5, minY, maxY);

  const maxArchBottomTopWall = archRects
    .filter((ar) => ar.y < ry + 34)
    .reduce((acc, ar) => Math.max(acc, ar.y + ar.h + 4), ry + 10);
  const safeTopY = clamp(maxArchBottomTopWall, minY, maxY);
  const bottomAboveWinY = clamp(
    windowRects.filter((wr) => wr.y + wr.h > ry + rh - 34).reduce((acc, wr) => Math.min(acc, wr.y - pillH - 4), maxY),
    minY,
    maxY
  );

  // 候选位置按美学优先级排列：顶左 -> 顶窗/门下方 -> 顶右 -> 底左 -> 底右 -> 顶/底居中 -> 中段留白 -> 细网格扫描
  const candidates = [
    { x: minX, y: minY },
    { x: minX, y: safeTopY },
    { x: maxX, y: minY },
    { x: maxX, y: safeTopY },
    { x: minX, y: bottomAboveWinY },
    { x: maxX, y: bottomAboveWinY },
    { x: midX, y: minY },
    { x: midX, y: safeTopY },
    { x: midX, y: bottomAboveWinY },
    { x: minX, y: midY },
    { x: maxX, y: midY },
    { x: midX, y: midY },
  ];

  // 追加室内细粒度候选网格（优先避开门窗与家具密集区）
  const stepX = Math.max(18, Math.floor((maxX - minX) / 4) || 18);
  const stepY = Math.max(16, Math.floor((maxY - minY) / 4) || 16);
  for (let cy = minY; cy <= maxY; cy += stepY) {
    for (let cx = minX; cx <= maxX; cx += stepX) {
      candidates.push({ x: cx, y: cy });
    }
  }

  let chosen = candidates[0];
  let bestScore = Infinity;
  for (let i = 0; i < candidates.length; i += 1) {
    const cand = candidates[i];
    const box = { x: cand.x, y: cand.y, w: idealW, h: pillH };
    const archOverlap = archRects.reduce((sum, r) => sum + rectOverlapArea(box, r), 0);
    const furnOverlap = furnRects.reduce((sum, r) => sum + rectOverlapArea(box, r), 0);
    if (archOverlap === 0 && furnOverlap === 0) {
      chosen = cand;
      break;
    }
    // 严重惩罚门窗遮挡（×8），其次惩罚家具遮挡，微弱偏好靠前的美学锚点
    const score = archOverlap * 8 + furnOverlap + i * 0.25;
    if (score < bestScore) {
      bestScore = score;
      chosen = cand;
    }
  }

  return {
    x: Number(chosen.x.toFixed(1)),
    y: Number(chosen.y.toFixed(1)),
    w: Number(idealW.toFixed(1)),
    h: pillH,
    label: displayLabel,
    fullLabel: cleanName,
  };
}

// ==================== 4. 智能房间类型家具推荐、旋转 90° 与贴墙整理 ====================

export const RECOMMENDED_FURNITURE_BY_KIND = Object.freeze({
  study: [
    { type: "desk", label: "写字台", w: 108, h: 48 },
    { type: "bookshelf", label: "书架", w: 26, h: 88 },
    { type: "lamp", label: "台灯", w: 22, h: 22 },
  ],
  bedroom: [
    { type: "bed", label: "双人床", w: 120, h: 86 },
    { type: "lamp", label: "落地灯", w: 22, h: 22 },
    { type: "plant", label: "绿植", w: 26, h: 26 },
  ],
  kitchen: [
    { type: "dining_table", label: "餐桌", w: 92, h: 54 },
    { type: "kitchen_counter", label: "料理台", w: 132, h: 36 },
    { type: "armchair", label: "餐椅", w: 34, h: 34 },
  ],
  dining: [
    { type: "dining_table", label: "餐桌", w: 96, h: 56 },
    { type: "kitchen_counter", label: "料理台", w: 124, h: 36 },
    { type: "lamp", label: "餐桌暖灯", w: 22, h: 22 },
  ],
  living: [
    { type: "sofa", label: "沙发", w: 124, h: 40 },
    { type: "tea_table", label: "茶几", w: 78, h: 44 },
    { type: "rug", label: "地毯", w: 148, h: 92 },
  ],
  tea: [
    { type: "tea_table", label: "茶几", w: 78, h: 48 },
    { type: "rug", label: "地毯", w: 140, h: 88 },
    { type: "sofa", label: "软榻沙发", w: 112, h: 38 },
  ],
  atelier: [
    { type: "easel", label: "画架", w: 48, h: 54 },
    { type: "piano", label: "钢琴", w: 84, h: 42 },
    { type: "armchair", label: "扶手椅", w: 40, h: 40 },
  ],
  music: [
    { type: "piano", label: "钢琴", w: 96, h: 46 },
    { type: "easel", label: "乐谱架", w: 44, h: 50 },
    { type: "armchair", label: "扶手椅", w: 40, h: 40 },
  ],
  alchemy: [
    { type: "alchemy_desk", label: "炼金台", w: 122, h: 50 },
    { type: "bookshelf", label: "标本架", w: 26, h: 84 },
    { type: "lamp", label: "暖灯", w: 22, h: 22 },
  ],
  observatory: [
    { type: "telescope", label: "望远镜", w: 46, h: 46 },
    { type: "desk", label: "星图长案", w: 116, h: 46 },
    { type: "lamp", label: "星辉灯", w: 22, h: 22 },
  ],
  balcony: [
    { type: "armchair", label: "扶手椅", w: 38, h: 38 },
    { type: "plant", label: "绿植", w: 28, h: 32 },
    { type: "tea_table", label: "露台茶几", w: 48, h: 36 },
  ],
  courtyard: [
    { type: "tea_table", label: "庭院茶桌", w: 64, h: 44 },
    { type: "plant", label: "竹景绿植", w: 32, h: 34 },
    { type: "armchair", label: "木椅", w: 36, h: 36 },
  ],
  hallway: [
    { type: "plant", label: "玄关绿植", w: 26, h: 26 },
    { type: "lamp", label: "玄关暖灯", w: 22, h: 22 },
    { type: "rug", label: "门厅地毯", w: 88, h: 46 },
  ],
});

export function getRecommendedFurnitureForRoom(room) {
  const kind = String(room?.kind || "living").trim().toLowerCase();
  return RECOMMENDED_FURNITURE_BY_KIND[kind] || RECOMMENDED_FURNITURE_BY_KIND.living;
}

/**
 * 旋转单件家具 90°（互换宽高并保持在房间边界且避开门扇区）。
 */
export function rotateFurniturePiece(item, room) {
  const pad = 10;
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 200));
  const rh = Math.max(60, Number(room?.h || 160));
  const oldW = Math.max(14, Number(item?.w || 48));
  const oldH = Math.max(14, Number(item?.h || 36));
  const newW = Math.min(rw - pad * 2, oldH);
  const newH = Math.min(rh - pad * 2, oldW);
  const cx = Number(item?.x || rx + rw * 0.5) + oldW * 0.5;
  const cy = Number(item?.y || ry + rh * 0.5) + oldH * 0.5;
  const nx = clamp(cx - newW * 0.5, rx + pad, rx + rw - newW - pad);
  const ny = clamp(cy - newH * 0.5, ry + pad, ry + rh - newH - pad);
  const nextRot = ((Number(item?.rotation || 0) || 0) + 90) % 360;
  const candidate = {
    ...item,
    x: Number(nx.toFixed(1)),
    y: Number(ny.toFixed(1)),
    w: Number(newW.toFixed(1)),
    h: Number(newH.toFixed(1)),
    rotation: nextRot,
  };
  if (pieceFits(candidate, room, item)) return candidate;
  const others = (room.furniture || []).filter(other => other !== item && other.type !== "rug");
  const snapped = findSafePositionInRoom(candidate, room, candidate.type === "rug" ? [] : others);
  return snapped ? { ...candidate, ...snapped } : null;
}

export function pieceFits(piece, room, original = null) {
  return piece.type === "rug" || (isOutsideDoorClearance(piece, room, 6) &&
    !(room.furniture || []).some(other => other !== original && other.type !== "rug" && rectsOverlap(other, piece)));
}

function findSafePositionInRoom(piece, room, placedRects = []) {
  const pad = 10;
  const minX = room.x + pad, minY = room.y + pad;
  const maxX = room.x + room.w - piece.w - pad, maxY = room.y + room.h - piece.h - pad;
  const blockers = [...getDoorClearanceRects(room, 6), ...placedRects];
  const xs = new Set([minX, maxX]);
  const ys = new Set([minY + 18, minY, maxY]);
  for (const rect of blockers) {
    xs.add(rect.x + rect.w);
    xs.add(rect.x - piece.w);
    ys.add(rect.y + rect.h);
    ys.add(rect.y - piece.h);
  }
  for (const y of ys) {
    if (y < minY || y > maxY) continue;
    for (const x of xs) {
      if (x < minX || x > maxX) continue;
      const candidate = { ...piece, x: Number(x.toFixed(1)), y: Number(y.toFixed(1)) };
      if (!blockers.some(rect => rectsOverlap(candidate, rect))) return { x: candidate.x, y: candidate.y };
    }
  }
  return null;
}

/**
 * 新增一件推荐家具到房间安全贴墙空位（严格避开门扇避让区）。
 */
export function addRecommendedFurnitureToRoom(room, preset) {
  const existing = Array.isArray(room?.furniture) ? room.furniture : [];
  const rw = Math.max(60, Number(room?.w || 200));
  const rh = Math.max(60, Number(room?.h || 160));
  const w = Math.min(rw - 24, Math.max(18, Number(preset?.w || 48)));
  const h = Math.min(rh - 24, Math.max(18, Number(preset?.h || 36)));
  const solidPlaced = existing
    .filter((f) => String(f?.type || "").toLowerCase() !== "rug")
    .map((f) => ({ x: Number(f.x), y: Number(f.y), w: Number(f.w), h: Number(f.h) }));
  const pos = findSafePositionInRoom({ w, h }, room, preset.type === "rug" ? [] : solidPlaced);
  if (!pos || existing.length >= 40) return null;
  const nextItem = {
    type: preset.type,
    label: preset.label,
    x: pos.x,
    y: pos.y,
    w: Number(w.toFixed(1)),
    h: Number(h.toFixed(1)),
    rotation: 0,
  };
  return preset.type === "rug" ? [nextItem, ...existing] : [...existing, nextItem];
}

/**
 * 智能贴墙整理：
 * - 地毯居中平铺于避开门扇区的中央净空
 * - 其余家具按尺寸由大到小整齐贴合四面内墙，严格避开所有「门扇避让区」且互不重叠！
 */
export function smartWallSnapFurniture(room) {
  const items = Array.isArray(room?.furniture) ? room.furniture : [];
  if (!items.length) return [];
  const pad = 10;
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 200));
  const rh = Math.max(60, Number(room?.h || 160));
  const doorRects = getDoorClearanceRects(room, 6);

  const rugs = items.filter((f) => String(f?.type || "").toLowerCase() === "rug");
  const solids = items
    .filter((f) => String(f?.type || "").toLowerCase() !== "rug")
    .sort((a, b) => Number(b.w || 0) * Number(b.h || 0) - Number(a.w || 0) * Number(a.h || 0));

  const arranged = new Map();
  for (const rug of rugs) {
    const w = Math.min(rw - pad * 2 - 8, Math.max(24, Number(rug.w || 120)));
    const h = Math.min(rh - pad * 2 - 22, Math.max(24, Number(rug.h || 80)));
    let cx = clamp(rx + (rw - w) * 0.5, rx + pad, rx + rw - pad - w);
    let cy = clamp(ry + (rh - h) * 0.5 + 8, ry + pad + 18, ry + rh - pad - h);
    const centered = { x: cx, y: cy, w, h };
    if (!doorRects.every((dr) => !rectsOverlap(centered, dr))) {
      const safe = findSafePositionInRoom({ w, h }, room, []);
      if (!safe) return null;
      cx = safe.x;
      cy = safe.y;
    }
    arranged.set(rug, {
      ...rug,
      x: Number(cx.toFixed(1)),
      y: Number(cy.toFixed(1)),
      w: Number(w.toFixed(1)),
      h: Number(h.toFixed(1)),
      rotation: Number(rug.rotation || 0) % 360,
    });
  }

  const placedSolids = [];
  for (const item of solids) {
    const w = Math.min(rw - pad * 2, Math.max(14, Number(item.w || 44)));
    const h = Math.min(rh - pad * 2, Math.max(14, Number(item.h || 34)));
    const pos = findSafePositionInRoom({ w, h }, room, placedSolids);
    if (!pos) return null;
    const finalItem = {
      ...item,
      x: pos.x,
      y: pos.y,
      w: Number(w.toFixed(1)),
      h: Number(h.toFixed(1)),
      rotation: Number(item.rotation || 0) % 360,
    };
    placedSolids.push({ x: finalItem.x - 4, y: finalItem.y - 4, w: finalItem.w + 8, h: finalItem.h + 8 });
    arranged.set(item, finalItem);
  }

  return items.map(item => arranged.get(item));
}

// ==================== 5. 室内楼层、地板与智能软装工坊面板（3 标签页右侧抽屉） ====================

const MOBILE_BASE_PRESETS = Object.freeze([
  { id: "campervan", label: "旅居房车" },
  { id: "yacht", label: "海湾游艇" },
  { id: "airship", label: "云帆飞艇" },
  { id: "landship", label: "移动陆行舰" },
  { id: "touring_rv", label: "环游露营车" },
]);

export const FURNITURE_CATALOG = Object.freeze([
  { type: "sofa", label: "沙发", icon: "🛋️", w: 120, h: 40, cat: "起居" },
  { type: "bed", label: "双人床", icon: "🛏️", w: 118, h: 84, cat: "卧室" },
  { type: "desk", label: "写字台", icon: "🪑", w: 104, h: 46, cat: "书房" },
  { type: "bookshelf", label: "书架", icon: "📚", w: 28, h: 84, cat: "书房" },
  { type: "tea_table", label: "茶几", icon: "🍵", w: 72, h: 44, cat: "起居" },
  { type: "dining_table", label: "餐桌", icon: "🍽️", w: 92, h: 52, cat: "餐厨" },
  { type: "kitchen_counter", label: "料理台", icon: "🍳", w: 124, h: 36, cat: "餐厨" },
  { type: "armchair", label: "扶手椅", icon: "💺", w: 38, h: 38, cat: "起居" },
  { type: "rug", label: "地毯", icon: "🧶", w: 138, h: 84, cat: "织物" },
  { type: "plant", label: "绿植", icon: "🪴", w: 28, h: 28, cat: "绿意" },
  { type: "lamp", label: "暖灯", icon: "💡", w: 24, h: 24, cat: "照明" },
  { type: "piano", label: "钢琴", icon: "🎹", w: 90, h: 44, cat: "乐器" },
  { type: "easel", label: "画架", icon: "🎨", w: 46, h: 52, cat: "艺创" },
  { type: "alchemy_desk", label: "工作台", icon: "⚗️", w: 116, h: 48, cat: "艺创" },
  { type: "telescope", label: "望远镜", icon: "🔭", w: 44, h: 44, cat: "观星" },
  { type: "window", label: "窗景框", icon: "🪟", w: 68, h: 12, cat: "采光" },
  { type: "coffee_bar", label: "咖啡吧台", icon: "☕", w: 148, h: 40, cat: "场馆" },
  { type: "round_table", label: "圆桌", icon: "🍽️", w: 50, h: 50, cat: "场馆" },
  { type: "stage", label: "演奏舞台", icon: "🎭", w: 220, h: 96, cat: "场馆" },
  { type: "display_shelf", label: "陈列展架", icon: "🖼️", w: 120, h: 32, cat: "场馆" },
  { type: "bench", label: "长椅", icon: "🪑", w: 152, h: 32, cat: "场馆" },
  { type: "coat_rack", label: "玄关衣架", icon: "🧥", w: 40, h: 22, cat: "玄关" },
  { type: "arched_window", label: "拱形高窗", icon: "🪟", w: 72, h: 16, cat: "采光" },
  { type: "velvet_banquette", label: "丝绒卡座", icon: "🛋️", w: 120, h: 42, cat: "场馆" },
  { type: "cafe_table", label: "大理石圆桌", icon: "☕", w: 54, h: 54, cat: "场馆" },
  { type: "bar_counter", label: "主吧台", icon: "🍸", w: 156, h: 42, cat: "场馆" },
  { type: "bar_stool", label: "高脚吧凳", icon: "🪑", w: 26, h: 26, cat: "场馆" },
  { type: "espresso_machine", label: "意式咖啡机", icon: "☕", w: 48, h: 32, cat: "场馆" },
  { type: "pastry_case", label: "甜品玻璃柜", icon: "🥐", w: 96, h: 36, cat: "场馆" },
  { type: "cake_stand", label: "多层点心架", icon: "🍰", w: 34, h: 34, cat: "场馆" },
  { type: "hot_drink", label: "热饮杯盘", icon: "🍵", w: 26, h: 24, cat: "摆件" },
  { type: "pendant_lamp", label: "暖光吊灯", icon: "💡", w: 28, h: 28, cat: "照明" },
  { type: "floor_lamp", label: "落地暖灯", icon: "🛋️", w: 28, h: 28, cat: "照明" },
  { type: "monstera", label: "龟背竹", icon: "🪴", w: 34, h: 34, cat: "绿意" },
  { type: "potted_plant", label: "窗边盆栽", icon: "🌿", w: 28, h: 28, cat: "绿意" },
  { type: "flower_vase", label: "花瓶插花", icon: "💐", w: 26, h: 26, cat: "摆件" },
  { type: "mirror", label: "复古壁镜", icon: "🪞", w: 56, h: 18, cat: "摆件" },
  { type: "curtains", label: "素麻窗帘", icon: "🪟", w: 68, h: 16, cat: "采光" },
  { type: "menu_chalkboard", label: "手写菜单板", icon: "📋", w: 48, h: 22, cat: "场馆" },
  { type: "photo_frame", label: "纪念相框", icon: "🖼️", w: 34, h: 22, cat: "摆件" },
  { type: "wall_clock", label: "挂钟", icon: "🕰️", w: 28, h: 28, cat: "摆件" },
]);

/**
 * 渲染右侧悬浮「软装与地板工坊」抽屉（或世界工坊内嵌面板）。
 * 支持 3 个清晰标签页：家具摆设（点击或拖拽放置）| 地板与材质 | 楼层与空间。
 */
export function renderIndoorStudioPanel(container, state, callbacks = {}) {
  if (!container) return;
  const spaces = Array.isArray(state?.indoor_spaces) ? state.indoor_spaces : [];
  const activeSpace =
    callbacks.workingSpace ||
    spaces.find((s) => s.space_id === state?.activeIndoorSpaceId) ||
    spaces[0] ||
    null;

  if (!activeSpace) {
    container.innerHTML = `<p class="mc-hint" style="padding:12px;">当前世界暂无室内平面图，可先在世界工坊切换任意模板。</p>`;
    return;
  }

  const floors =
    Array.isArray(activeSpace.floors) && activeSpace.floors.length
      ? activeSpace.floors
      : [{ floor_id: "F1", label: "1层", level: 1, rooms: activeSpace.rooms || [] }];
  const allRooms = floors.flatMap((fl) => (fl.rooms || []).map((r) => ({ ...r, floor_id: fl.floor_id })));
  const activeRoom =
    allRooms.find((r) => r.room_id === state?.inspectedRoomId) ||
    allRooms.find((r) => r.floor_id === state?.activeIndoorFloorId) ||
    allRooms.find((r) => r.room_id === state?.scene_snapshot?.room_id) ||
    allRooms[0] ||
    null;

  const activeFloorId = activeRoom?.floor_id || floors[0]?.floor_id || "F1";
  const currentFlooring = normalizeFlooringId(activeRoom?.flooring, activeRoom?.kind);
  const recommended = activeRoom ? getRecommendedFurnitureForRoom(activeRoom) : [];
  const currentFurn = Array.isArray(activeRoom?.furniture) ? activeRoom.furniture : [];
  const isMobile = Boolean(activeSpace.is_mobile_base);
  const mobileKind = activeSpace.mobile_base_kind || "campervan";
  const activeTab = ["furniture", "flooring", "architect", "floors"].includes(callbacks.activeTab)
    ? callbacks.activeTab
    : "furniture";
  const isDrawer = Boolean(callbacks.drawerMode);
  const visible = name => !isDrawer || activeTab === name;

  const roomOptions = allRooms
    .map(
      (r) =>
        `<option value="${esc(r.room_id)}" ${r.room_id === activeRoom?.room_id ? "selected" : ""}>${esc(r.name)} (${esc(r.floor_id)})</option>`
    )
    .join("");

  const floorOptions = floors
    .map(
      (fl) =>
        `<option value="${esc(fl.floor_id)}" ${fl.floor_id === activeFloorId ? "selected" : ""}>${esc(fl.label || fl.floor_id)}</option>`
    )
    .join("");

  const flooringSwatchesHtml = !visible("flooring") ? "" : FLOORING_MATERIALS.map((mat) => {
    const selected = mat.id === currentFlooring;
    return `
      <button type="button" class="mc-flooring-swatch${selected ? " is-active" : ""}" data-pick-flooring="${esc(mat.id)}" title="${esc(mat.desc)}">
        ${renderFlooringSwatchSvg(mat.id, isDrawer ? "mc-drawer-sw-" : "mc-studio-sw-")}
        <span class="mc-flooring-swatch-name">${esc(mat.label)}</span>
      </button>
    `;
  }).join("");

  const recommendChipsHtml = !visible("furniture") ? "" : recommended
    .map(
      (rec, idx) => `
      <button type="button" class="mc-btn mc-btn-sm mc-furn-rec-chip" data-add-rec-furn="${idx}">
        ＋ ${esc(rec.label)}
      </button>
    `
    )
    .join("");

  const catalogGridHtml = !visible("furniture") ? "" : FURNITURE_CATALOG.map(
    (item, idx) => `
      <button type="button" class="mc-furn-card" draggable="true" data-catalog-idx="${idx}" title="点击直接放入当前房间，或拖到左侧平面图任意位置">
        <span class="mc-furn-card-ico" aria-hidden="true">${item.icon}</span>
        <span class="mc-furn-card-meta">
          <span class="mc-furn-card-name">${esc(item.label)}</span>
          <span class="mc-furn-card-sub">${esc(item.cat)} · 拖放/点击</span>
        </span>
      </button>
    `
  ).join("");

  const furnListHtml = visible("furniture") && currentFurn.length
    ? currentFurn
        .map(
          (item, idx) => `
          <div class="mc-furn-row">
            <button type="button" class="mc-furn-row-name" data-focus-furn="${idx}" style="border:0;background:transparent;text-align:left;cursor:pointer;padding:0;">
              ${esc(item.label || item.type)}${item.rotation ? ` · ${item.rotation}°` : ""}
            </button>
            <div class="mc-furn-row-actions">
              <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-rotate-furn="${idx}" title="顺时针旋转 90°">
                ${renderInlineSvgIcon("rotate", 12)} 90°
              </button>
              <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-variant-furn="${idx}" title="切换家具材质款式">✦</button>
              <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" data-remove-furn="${idx}" title="移除该家具">×</button>
            </div>
          </div>
        `
        )
        .join("")
    : `<p class="mc-hint">该房间暂未摆放家具，点击或拖动上方家具卡片即可置入。</p>`;

  const mobileKindOpts = MOBILE_BASE_PRESETS.map(
    (m) => `<option value="${esc(m.id)}" ${m.id === mobileKind ? "selected" : ""}>${esc(m.label)}</option>`
  ).join("");

  const roomPickerBlock = isDrawer && activeRoom
    ? `<div class="mc-field" style="margin-bottom:2px;">
         <label class="mc-label">当前装修房间</label>
         <select class="mc-select" data-role="studio-room-select" aria-label="当前装修房间">${roomOptions}</select>
       </div>`
    : "";

  const tabFurnitureHtml = visible("furniture") && activeRoom
    ? `
      ${roomPickerBlock}
      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>推荐快捷摆件</span>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="smart-wall-snap" title="自动沿内墙整齐排列家具，并严格避开虚线门扇避让区">
            ${renderInlineSvgIcon("snap", 13)} 智能贴墙整理
          </button>
        </div>
        <div class="mc-furn-rec-row">${recommendChipsHtml}</div>
      </div>

      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>全部模块化家具库</span>
          <span class="mc-badge">点击或拖进平面图</span>
        </div>
        <div class="mc-furn-catalog-grid">${catalogGridHtml}</div>
      </div>

      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>已摆放在「${esc(activeRoom.name)}」</span>
          <span class="mc-badge">${currentFurn.length} 件</span>
        </div>
        <p class="mc-hint">${isDrawer ? "家具可以拖动、旋转、换款或移除。点「保存修改」后生效。" : "这里的改动会立即保存。点击家具名称可在平面图中查看。"}</p>
        <div class="mc-furn-list">${furnListHtml}</div>
      </div>
    `
    : `<p class="mc-hint">请先在左侧平面图选择一个房间。</p>`;

  const tabFlooringHtml = visible("flooring") && activeRoom
    ? `
      ${roomPickerBlock}
      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>地板材质（${esc(activeRoom.name)}）</span>
          <span class="mc-badge mc-badge-accent">${esc(FLOORING_MATERIALS.find((m) => m.id === currentFlooring)?.label || "暖橡木地板")}</span>
        </div>
        <p class="mc-hint">${isDrawer ? "点击预览，点「保存修改」后生效。" : "选择地板后立即保存。"}</p>
        <div class="mc-flooring-grid">${flooringSwatchesHtml}</div>
      </div>
    `
    : `<p class="mc-hint">请先选择一个房间以自定义地板材质。</p>`;

  const floorManageRowsHtml = !visible("floors") ? "" : floors
    .map(
      (fl, idx) => `
        <div class="mc-floor-manage-row">
          <input type="text" class="mc-input mc-input-sm" data-rename-floor="${esc(fl.floor_id)}" value="${esc(fl.label || fl.floor_id)}" maxlength="32" aria-label="楼层名称" />
          <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-reorder-floor="${esc(fl.floor_id)}" data-delta="-1" ${idx === 0 ? "disabled" : ""} title="上移楼层">↑</button>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" data-reorder-floor="${esc(fl.floor_id)}" data-delta="1" ${idx === floors.length - 1 ? "disabled" : ""} title="下移楼层">↓</button>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" data-delete-floor="${esc(fl.floor_id)}" ${floors.length <= 1 ? "disabled" : ""} title="删除该楼层（房间将自动并入首层）">×</button>
        </div>
      `
    )
    .join("");

  const tabArchitectHtml = !isDrawer || activeTab !== "architect" ? "" : renderIndoorArchitectTab({
    activeSpace,
    floors,
    allRooms,
    activeFloorId,
    activeRoom,
    roomPickerBlock,
    aiRemodelBusy: Boolean(callbacks.aiRemodelBusy),
    aiRemodelNotice: callbacks.aiRemodelNotice || null,
  });

  const tabFloorsHtml = !visible("floors") ? "" : `
    <div class="mc-indoor-studio-block">
      <div class="mc-studio-subhead">
        <span>${renderInlineSvgIcon("floor", 14)} 多楼层结构管理</span>
        <span class="mc-badge">${floors.length} 层 · ${allRooms.length} 间房</span>
      </div>
      <div class="mc-floor-manage-list">${floorManageRowsHtml}</div>
      <div class="mc-indoor-floor-add-row">
        <input type="text" class="mc-input mc-input-sm" data-role="new-floor-label" placeholder="新楼层名称（如 3层 · 星空阁楼 / B1 · 影音室）" />
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="add-floor">＋ 新增</button>
      </div>
      ${
        activeRoom
          ? `${roomPickerBlock}
             <div class="mc-field">
               <label class="mc-label">跨楼层移动当前房间</label>
               <div style="display:flex;gap:6px;">
                 <select class="mc-select" data-role="move-floor-select">${floorOptions}</select>
                 <button type="button" class="mc-btn mc-btn-sm" data-action="move-room-floor">移至</button>
               </div>
             </div>`
          : ""
      }
    </div>
    <div class="mc-indoor-studio-block">
      <div class="mc-studio-subhead">
        <span>${renderInlineSvgIcon("mobile", 14)} 移动居所与航行基地</span>
        <span class="mc-badge ${isMobile ? "mc-badge-ok" : ""}">${isMobile ? "已开启" : "固定宅邸"}</span>
      </div>
      <div class="mc-mobile-base-bar" style="border-top:0;padding-top:0;">
        <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12px;">
          <input type="checkbox" data-role="mobile-base-toggle" ${isMobile ? "checked" : ""} />
          <span>设为移动基地（随旅程停靠各站）</span>
        </label>
        <select class="mc-select mc-select-compact" data-role="mobile-base-kind" ${isMobile ? "" : "disabled"}>
          ${mobileKindOpts}
        </select>
      </div>
    </div>
  `;

  if (isDrawer) {
    const bodyHtml =
      activeTab === "furniture"
        ? tabFurnitureHtml
        : activeTab === "flooring"
        ? tabFlooringHtml
        : activeTab === "architect"
        ? tabArchitectHtml
        : tabFloorsHtml;
    container.innerHTML = `
      <div class="mc-indoor-drawer-head">
        <h3 class="mc-indoor-drawer-title">${renderInlineSvgIcon("studio", 14)} 软装与地板工坊</h3>
        <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-action="close-drawer" aria-label="收起软装工坊">✕</button>
      </div>
      <div class="mc-indoor-drawer-tabs" role="tablist" aria-label="软装工坊标签页">
        <button type="button" role="tab" class="mc-indoor-drawer-tab${activeTab === "furniture" ? " is-active" : ""}" data-studio-tab="furniture" aria-selected="${activeTab === "furniture"}">🛋️ 软装</button>
        <button type="button" role="tab" class="mc-indoor-drawer-tab${activeTab === "flooring" ? " is-active" : ""}" data-studio-tab="flooring" aria-selected="${activeTab === "flooring"}">🪵 地板</button>
        <button type="button" role="tab" class="mc-indoor-drawer-tab${activeTab === "architect" ? " is-active" : ""}" data-studio-tab="architect" aria-selected="${activeTab === "architect"}">📐 房型</button>
        <button type="button" role="tab" class="mc-indoor-drawer-tab${activeTab === "floors" ? " is-active" : ""}" data-studio-tab="floors" aria-selected="${activeTab === "floors"}">🏗️ 楼层</button>
      </div>
      <div class="mc-indoor-drawer-body">${bodyHtml}</div>
    `;
  } else {
    container.innerHTML = `<label class="mc-field mc-studio-room-picker">当前装修房间<select class="mc-select" data-role="studio-room-select">${roomOptions}</select></label>${tabFloorsHtml}${tabFlooringHtml}${tabFurnitureHtml}`;
  }

  container._mcStudioEvents?.abort();
  const events = container._mcStudioEvents = new AbortController();
  const bind = (type, handler) => container.addEventListener(type, handler, { signal: events.signal });
  if (isDrawer && activeTab === "architect") bindIndoorArchitectEvents(container, { activeSpace, activeRoom, callbacks });

  bind("change", event => {
    const control = event.target;
    const role = control.dataset.role;
    if (role === "studio-room-select") {
      const room = allRooms.find(item => item.room_id === control.value);
      if (room) callbacks.onSelectStudioRoom?.(room.room_id, room.floor_id);
    } else if (control.dataset.renameFloor && control.value.trim()) {
      callbacks.onDraftFloorRename?.(control.dataset.renameFloor, control.value.trim());
    } else if (role === "mobile-base-toggle" || role === "mobile-base-kind") {
      const enabled = container.querySelector('[data-role="mobile-base-toggle"]').checked;
      const kind = container.querySelector('[data-role="mobile-base-kind"]').value;
      const preset = MOBILE_BASE_PRESETS.find(item => item.id === kind);
      callbacks.onDraftMobileBase?.({ is_mobile_base: enabled, mobile_base_kind: kind, mobile_base_label: preset?.label || "移动基地" });
    }
  });

  bind("dragstart", event => {
    const button = event.target.closest?.("[data-catalog-idx]");
    const preset = FURNITURE_CATALOG[button?.dataset.catalogIdx];
    if (!preset || !isDrawer) return;
    event.dataTransfer?.setData("application/x-mc-furniture", JSON.stringify(preset));
    event.dataTransfer?.setData("text/plain", preset.type);
  });

  bind("click", event => {
    const control = event.target.closest?.("button");
    if (!control || !container.contains(control) || control.disabled) return;
    const attrs = control.dataset;
    if (attrs.studioTab) return callbacks.onChangeTab?.(attrs.studioTab);
    if (attrs.action === "close-drawer") return callbacks.onCloseDrawer?.();
    if (attrs.reorderFloor) return callbacks.onDraftFloorReorder?.(attrs.reorderFloor, Number(attrs.delta));
    if (attrs.deleteFloor) return callbacks.onDraftFloorDelete?.(attrs.deleteFloor);
    if (attrs.action === "add-floor") {
      const input = container.querySelector('[data-role="new-floor-label"]');
      return callbacks.onDraftFloorAdd?.({ label: input.value.trim() });
    }
    if (!activeRoom) return;
    const id = activeRoom.room_id;
    if (attrs.action === "move-room-floor") {
      const floorId = container.querySelector('[data-role="move-floor-select"]')?.value;
      if (floorId && floorId !== activeRoom.floor_id) callbacks.onDraftMoveRoomFloor?.(id, floorId);
    } else if (attrs.pickFlooring) callbacks.onDraftFlooring?.(id, attrs.pickFlooring);
    else if (attrs.addRecFurn != null) callbacks.onDraftAddFurniture?.(id, recommended[Number(attrs.addRecFurn)]);
    else if (attrs.catalogIdx != null) callbacks.onDraftAddFurniture?.(id, FURNITURE_CATALOG[Number(attrs.catalogIdx)]);
    else if (attrs.focusFurn != null) callbacks.onSelectFurniture?.(id, Number(attrs.focusFurn));
    else if (attrs.rotateFurn != null) callbacks.onDraftRotateFurniture?.(id, Number(attrs.rotateFurn));
    else if (attrs.variantFurn != null) callbacks.onDraftCycleVariant?.(id, Number(attrs.variantFurn));
    else if (attrs.removeFurn != null) callbacks.onDraftRemoveFurniture?.(id, Number(attrs.removeFurn));
    else if (attrs.action === "smart-wall-snap") callbacks.onDraftSetRoomFurniture?.(id, isDrawer ? smartWallSnapFurniture(activeRoom) : null);
  });
}
