/**
 * 陪伴地图 · 2D 绘本风模块化家具矢量插画与生活小细节 (indoor-furniture-art.js)
 * ----------------------------------------------------------------------------
 * - 16 件核心居家家具 + 5 件公共场所家具 + 兼容别名，全部纯语义 CSS 令牌驱动（0 硬编码 #hex）
 * - 支持 4 套软装款式变体（classic / linen / walnut / botanical）供布置模式一键换款
 * - 柔和 SVG 投影滤镜（低功耗模式自动关闭）与细腻生活微动态：
 *   茶案/吧台袅袅热气、绿植微风轻摆、地毯/床角蜷睡小猫、书房指针时钟
 *   所有微动效受 lite 开关与 @media (prefers-reduced-motion: reduce) 严格约束
 */

import { renderVenueFurnitureSvg } from "./indoor-architect-panel.js";

export const FURNITURE_LIBRARY_TYPES = Object.freeze([
  "sofa", "bed", "desk", "bookshelf", "dining_table", "kitchen_counter",
  "armchair", "plant", "rug", "piano", "easel", "tea_table",
  "alchemy_desk", "telescope", "lamp", "window",
]);

export const VENUE_FURNITURE_TYPES = Object.freeze([
  "coffee_bar", "round_table", "stage", "display_shelf", "bench",
]);

export const ALL_FURNITURE_TYPES = Object.freeze([
  ...FURNITURE_LIBRARY_TYPES,
  ...VENUE_FURNITURE_TYPES,
]);

export const FURNITURE_VARIANTS = Object.freeze([
  { id: "classic", label: "经典原木" },
  { id: "linen", label: "柔白亚麻" },
  { id: "walnut", label: "深暖胡桃" },
  { id: "botanical", label: "森系苔绿" },
]);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function r1(n) {
  return Number(Number(n || 0).toFixed(1));
}

function resolveVariantPalette(variant = "classic") {
  const v = String(variant || "classic").trim().toLowerCase();
  const base = {
    stroke: "var(--mc-indoor-furn-stroke)",
    fill: "var(--mc-indoor-furn)",
    wood: "var(--mc-indoor-wood)",
    fabric: "var(--mc-indoor-fabric)",
    plant: "var(--mc-indoor-plant)",
    accent: "var(--mc-accent)",
  };
  if (v === "linen") {
    return { ...base, fabric: "var(--mc-surface-raised)", fill: "var(--mc-surface-soft)", wood: "var(--mc-fp-sill)" };
  }
  if (v === "walnut") {
    return { ...base, wood: "var(--mc-fp-ink-soft)", fabric: "var(--mc-accent-quiet)", fill: "var(--mc-indoor-wall-fill)" };
  }
  if (v === "botanical") {
    return { ...base, fabric: "var(--mc-ok-quiet)", accent: "var(--mc-indoor-plant)", fill: "var(--mc-surface-soft)" };
  }
  return base;
}

function renderRisingSteam(cx, cy, lite) {
  const cls = `mc-life-steam${lite ? " is-static" : ""}`;
  return `
    <g class="${cls}" fill="none" stroke="var(--mc-fp-ink-soft)" stroke-width="0.95" stroke-linecap="round" opacity="0.52" pointer-events="none">
      <path class="mc-life-steam-wisp" d="M ${r1(cx - 2.5)} ${r1(cy - 1)} Q ${r1(cx - 4.5)} ${r1(cy - 5.5)} ${r1(cx - 2)} ${r1(cy - 9.5)}" />
      <path class="mc-life-steam-wisp is-delayed" d="M ${r1(cx + 2.2)} ${r1(cy - 0.5)} Q ${r1(cx + 4.2)} ${r1(cy - 4.5)} ${r1(cx + 1.8)} ${r1(cy - 8.5)}" />
    </g>
  `;
}

function renderSleepingCat(cx, cy, lite) {
  const cls = `mc-life-cat-sleep${lite ? " is-static" : ""}`;
  return `
    <g class="mc-life-cat-anchor" transform="translate(${r1(cx)}, ${r1(cy)})" pointer-events="none">
      <g class="${cls}">
        <ellipse cx="0" cy="1.2" rx="7.2" ry="4.8" fill="var(--mc-fp-cat)" stroke="var(--mc-fp-ink)" stroke-width="0.85" />
        <circle cx="-4.6" cy="-1.2" r="3.1" fill="var(--mc-fp-cat)" stroke="var(--mc-fp-ink)" stroke-width="0.8" />
        <polygon points="-6.8,-3.2 -5.8,-6.0 -4.1,-3.8" fill="var(--mc-fp-cat)" stroke="var(--mc-fp-ink)" stroke-width="0.65" />
        <polygon points="-3.6,-3.8 -2.3,-5.9 -1.7,-3.1" fill="var(--mc-fp-cat)" stroke="var(--mc-fp-ink)" stroke-width="0.65" />
        <path d="M 5.4 2.4 Q 8.8 0.4 6.8 -2.6" fill="none" stroke="var(--mc-fp-cat)" stroke-width="1.8" stroke-linecap="round" />
        <path d="M -5.8 -1.0 Q -5.1 -0.4 -4.4 -1.0 M -3.6 -1.0 Q -3.0 -0.4 -2.4 -1.0" fill="none" stroke="var(--mc-fp-ink)" stroke-width="0.65" stroke-linecap="round" />
      </g>
    </g>
  `;
}

function renderMiniClock(cx, cy, lite) {
  const cls = `mc-life-clock${lite ? " is-static" : ""}`;
  return `
    <g class="${cls}" transform="translate(${r1(cx)}, ${r1(cy)})" pointer-events="none">
      <circle r="4.6" fill="var(--mc-surface-raised)" stroke="var(--mc-fp-ink)" stroke-width="0.95" />
      <line x1="0" y1="0" x2="0" y2="-2.6" stroke="var(--mc-fp-ink)" stroke-width="0.85" stroke-linecap="round" />
      <line class="mc-life-clock-hand" x1="0" y1="0" x2="2.4" y2="0.6" stroke="var(--mc-accent)" stroke-width="0.8" stroke-linecap="round" />
      <circle r="0.7" fill="var(--mc-fp-ink)" />
    </g>
  `;
}

/**
 * 16 件核心 + 5 件场馆模块化 SVG 家具绘本渲染器（含变体色板、柔和投影与生活小细节）。
 */
export function renderFurnitureItem(item, isWarmNight = false, opts = {}) {
  const rawType = String(item?.type || "desk").trim().toLowerCase();
  const boxX = Number(item?.x || 0);
  const boxY = Number(item?.y || 0);
  const boxW = Math.max(10, Number(item?.w || 40));
  const boxH = Math.max(10, Number(item?.h || 32));
  const rot = (((Number(item?.rotation || 0) || 0) % 360) + 360) % 360;
  const cxBox = boxX + boxW * 0.5;
  const cyBox = boxY + boxH * 0.5;
  const isQuarterTurn = rot === 90 || rot === 270;
  const w = isQuarterTurn ? boxH : boxW;
  const h = isQuarterTurn ? boxW : boxH;
  const x = cxBox - w * 0.5;
  const y = cyBox - h * 0.5;
  const label = item?.label || rawType;
  const lite = Boolean(opts?.lite);
  const variant = String(item?.variant || "classic").toLowerCase();
  const allowCat = Boolean(opts?.withCat);

  const pal = resolveVariantPalette(variant);
  const { stroke, fill, wood, fabric, plant, accent } = pal;
  let shape = "";
  const isFlatFloorPiece = rawType === "rug" || rawType === "window";

  switch (rawType) {
    case "sofa":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="7.5" fill="${fabric}" stroke="${stroke}" stroke-width="1.3" />
        <rect x="${r1(x + 4.5)}" y="${r1(y + 3)}" width="${r1(Math.max(8, w - 9))}" height="${r1(Math.max(8, h * 0.34))}" rx="4.5" fill="${fill}" stroke="${stroke}" stroke-width="0.9" />
        <rect x="${r1(x + 2)}" y="${r1(y + 4)}" width="${r1(Math.min(8, w * 0.08))}" height="${r1(Math.max(8, h - 8))}" rx="3.5" fill="${fill}" stroke="${stroke}" stroke-width="0.85" />
        <rect x="${r1(x + w - Math.min(10, w * 0.08 + 2))}" y="${r1(y + 4)}" width="${r1(Math.min(8, w * 0.08))}" height="${r1(Math.max(8, h - 8))}" rx="3.5" fill="${fill}" stroke="${stroke}" stroke-width="0.85" />
        <line x1="${r1(x + w * 0.5)}" y1="${r1(y + h * 0.36)}" x2="${r1(x + w * 0.5)}" y2="${r1(y + h - 3)}" stroke="${stroke}" stroke-width="0.85" opacity="0.58" />
        <rect x="${r1(x + w * 0.14)}" y="${r1(y + h * 0.42)}" width="${r1(Math.min(14, w * 0.14))}" height="${r1(Math.min(11, h * 0.32))}" rx="3" fill="${accent}" fill-opacity="0.32" stroke="${stroke}" stroke-width="0.7" transform="rotate(-7 ${r1(x + w * 0.2)} ${r1(y + h * 0.56)})" />
      `;
      break;
    case "bed":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="5.5" fill="${fabric}" stroke="${stroke}" stroke-width="1.35" />
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(Math.min(13, w * 0.15))}" height="${r1(h)}" rx="3" fill="${wood}" stroke="${stroke}" stroke-width="1.2" />
        <rect x="${r1(x + Math.min(17, w * 0.19))}" y="${r1(y + 6)}" width="${r1(Math.min(18, w * 0.21))}" height="${r1(Math.max(8, h * 0.36))}" rx="4.5" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.9" />
        <rect x="${r1(x + Math.min(17, w * 0.19))}" y="${r1(y + h * 0.54)}" width="${r1(Math.min(18, w * 0.21))}" height="${r1(Math.max(8, h * 0.36))}" rx="4.5" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.9" />
        <path d="M ${r1(x + w * 0.46)} ${r1(y + 2)} Q ${r1(x + w * 0.43)} ${r1(y + h * 0.5)} ${r1(x + w * 0.46)} ${r1(y + h - 2)}" fill="none" stroke="${stroke}" stroke-width="1" stroke-dasharray="3 2" />
        <rect x="${r1(x + w * 0.46)}" y="${r1(y + 2.5)}" width="${r1(Math.max(8, w * 0.52))}" height="${r1(Math.max(8, h - 5))}" rx="4" fill="${accent}" fill-opacity="0.14" />
        ${allowCat ? renderSleepingCat(x + w * 0.74, y + h * 0.66, lite) : ""}
      `;
      break;
    case "desk":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="4" fill="${wood}" stroke="${stroke}" stroke-width="1.3" opacity="0.9" />
        <rect x="${r1(x + w * 0.14)}" y="${r1(y + h * 0.18)}" width="${r1(Math.max(12, w * 0.32))}" height="${r1(Math.max(8, h * 0.56))}" rx="1.8" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.8" />
        <line x1="${r1(x + w * 0.3)}" y1="${r1(y + h * 0.22)}" x2="${r1(x + w * 0.3)}" y2="${r1(y + h * 0.7)}" stroke="${stroke}" stroke-width="0.6" opacity="0.5" />
        <circle cx="${r1(x + w * 0.72)}" cy="${r1(y + h * 0.52)}" r="${r1(Math.min(4.2, Math.min(w, h) * 0.15))}" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.8" />
        ${w >= 72 ? renderMiniClock(x + w * 0.87, y + h * 0.36, lite) : ""}
      `;
      break;
    case "bookshelf":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="2.5" fill="${wood}" stroke="${stroke}" stroke-width="1.25" />
        <line x1="${r1(x + 2)}" y1="${r1(y + h * 0.33)}" x2="${r1(x + w - 2)}" y2="${r1(y + h * 0.33)}" stroke="${stroke}" stroke-width="0.85" />
        <line x1="${r1(x + 2)}" y1="${r1(y + h * 0.66)}" x2="${r1(x + w - 2)}" y2="${r1(y + h * 0.66)}" stroke="${stroke}" stroke-width="0.85" />
        <rect x="${r1(x + 3)}" y="${r1(y + 3)}" width="${r1(Math.max(4, w * 0.28))}" height="${r1(Math.max(4, h * 0.26))}" rx="1" fill="${accent}" fill-opacity="0.34" />
        <rect x="${r1(x + w * 0.42)}" y="${r1(y + h * 0.37)}" width="${r1(Math.max(4, w * 0.36))}" height="${r1(Math.max(4, h * 0.25))}" rx="1" fill="${plant}" fill-opacity="0.32" />
        <line x1="${r1(x + w * 0.35)}" y1="${r1(y + 2)}" x2="${r1(x + w * 0.35)}" y2="${r1(y + h - 2)}" stroke="${stroke}" stroke-width="0.7" opacity="0.52" />
        <line x1="${r1(x + w * 0.68)}" y1="${r1(y + 2)}" x2="${r1(x + w * 0.68)}" y2="${r1(y + h - 2)}" stroke="${stroke}" stroke-width="0.7" opacity="0.52" />
      `;
      break;
    case "dining_table":
      shape = `
        <rect x="${r1(x + 4)}" y="${r1(y + 4)}" width="${r1(Math.max(10, w - 8))}" height="${r1(Math.max(10, h - 8))}" rx="5.5" fill="${wood}" stroke="${stroke}" stroke-width="1.3" opacity="0.9" />
        <rect x="${r1(x + w * 0.28)}" y="${r1(y + 6)}" width="${r1(Math.max(8, w * 0.44))}" height="${r1(Math.max(6, h - 12))}" rx="2" fill="${fabric}" fill-opacity="0.55" />
        <circle cx="${r1(x + w * 0.28)}" cy="${r1(y + 2)}" r="4.2" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${r1(x + w * 0.72)}" cy="${r1(y + 2)}" r="4.2" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${r1(x + w * 0.28)}" cy="${r1(y + h - 2)}" r="4.2" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${r1(x + w * 0.72)}" cy="${r1(y + h - 2)}" r="4.2" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${r1(x + w * 0.5)}" cy="${r1(y + h * 0.5)}" r="3.4" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.75" />
      `;
      break;
    case "kitchen_counter":
    case "counter":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="3.5" fill="${fill}" stroke="${stroke}" stroke-width="1.3" />
        <rect x="${r1(x + 8)}" y="${r1(y + 5)}" width="${r1(Math.min(24, w * 0.28))}" height="${r1(Math.max(10, h - 10))}" rx="3" fill="var(--mc-indoor-floor)" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${r1(x + w - 26)}" cy="${r1(y + h * 0.5)}" r="5.5" fill="none" stroke="${stroke}" stroke-width="1" />
        <circle cx="${r1(x + w - 12)}" cy="${r1(y + h * 0.5)}" r="4.5" fill="none" stroke="${stroke}" stroke-width="1" />
        ${renderRisingSteam(x + w - 26, y + h * 0.42, lite)}
      `;
      break;
    case "armchair":
    case "chair":
    case "piano_bench":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="7.5" fill="${fabric}" stroke="${stroke}" stroke-width="1.2" />
        <path d="M ${r1(x + 5)} ${r1(y + 6)} Q ${r1(x + w * 0.5)} ${r1(y + h * 0.28)} ${r1(x + w - 5)} ${r1(y + 6)}" fill="none" stroke="${stroke}" stroke-width="1" />
        <rect x="${r1(x + 4)}" y="${r1(y + h * 0.42)}" width="${r1(Math.max(6, w - 8))}" height="${r1(Math.max(6, h * 0.44))}" rx="4" fill="${fill}" opacity="0.68" />
      `;
      break;
    case "plant": {
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      const r = Math.min(w, h) * 0.44;
      const swayCls = `mc-life-plant-sway${lite ? " is-static" : ""}`;
      shape = `
        <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r * 0.58)}" fill="${wood}" opacity="0.52" stroke="${stroke}" stroke-width="0.9" />
        <g class="${swayCls}" style="transform-origin:${r1(cx)}px ${r1(cy)}px;">
          <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r)}" fill="${plant}" opacity="0.28" stroke="${plant}" stroke-width="1.1" />
          <ellipse cx="${r1(cx - r * 0.38)}" cy="${r1(cy - r * 0.22)}" rx="${r1(r * 0.56)}" ry="${r1(r * 0.36)}" transform="rotate(-24 ${r1(cx - r * 0.38)} ${r1(cy - r * 0.22)})" fill="${plant}" opacity="0.68" />
          <ellipse cx="${r1(cx + r * 0.36)}" cy="${r1(cy + r * 0.18)}" rx="${r1(r * 0.52)}" ry="${r1(r * 0.34)}" transform="rotate(28 ${r1(cx + r * 0.36)} ${r1(cy + r * 0.18)})" fill="${plant}" opacity="0.62" />
          <ellipse cx="${r1(cx + r * 0.14)}" cy="${r1(cy - r * 0.36)}" rx="${r1(r * 0.42)}" ry="${r1(r * 0.26)}" transform="rotate(-58 ${r1(cx + r * 0.14)} ${r1(cy - r * 0.36)})" fill="${plant}" opacity="0.58" />
          <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r * 0.22)}" fill="${wood}" opacity="0.82" />
        </g>
      `;
      break;
    }
    case "rug":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="6" fill="${fabric}" stroke="${stroke}" stroke-width="1" stroke-dasharray="4 3" opacity="0.88" />
        <rect x="${r1(x + 6)}" y="${r1(y + 6)}" width="${r1(Math.max(4, w - 12))}" height="${r1(Math.max(4, h - 12))}" rx="3.5" fill="none" stroke="${accent}" stroke-width="0.8" opacity="0.45" />
        <path d="M ${r1(x + w * 0.5)} ${r1(y + 10)} L ${r1(x + w - 12)} ${r1(y + h * 0.5)} L ${r1(x + w * 0.5)} ${r1(y + h - 10)} L ${r1(x + 12)} ${r1(y + h * 0.5)} Z" fill="none" stroke="${stroke}" stroke-width="0.65" opacity="0.28" />
        ${allowCat ? renderSleepingCat(x + w * 0.72, y + h * 0.68, lite) : ""}
      `;
      break;
    case "piano":
    case "grand_piano":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="4.5" fill="var(--mc-fp-piano)" stroke="${stroke}" stroke-width="1.35" />
        <rect x="${r1(x + 4)}" y="${r1(y + h - Math.min(10, h * 0.34))}" width="${r1(Math.max(8, w - 8))}" height="${r1(Math.min(8, h * 0.28))}" rx="1.2" fill="var(--mc-fp-piano-keys)" stroke="${stroke}" stroke-width="0.75" />
        <rect x="${r1(x + w * 0.34)}" y="${r1(y + 4)}" width="${r1(Math.max(10, w * 0.32))}" height="${r1(Math.min(10, h * 0.28))}" rx="1" fill="var(--mc-surface-raised)" opacity="0.86" />
        <line x1="${r1(x + 8)}" y1="${r1(y + 6)}" x2="${r1(x + w - 8)}" y2="${r1(y + 6)}" stroke="var(--mc-fp-piano-keys)" stroke-opacity="0.26" stroke-width="1" />
      `;
      break;
    case "easel":
      shape = `
        <line x1="${r1(x + w * 0.5)}" y1="${r1(y + 3)}" x2="${r1(x + 4)}" y2="${r1(y + h - 3)}" stroke="${wood}" stroke-width="2" stroke-linecap="round" />
        <line x1="${r1(x + w * 0.5)}" y1="${r1(y + 3)}" x2="${r1(x + w - 4)}" y2="${r1(y + h - 3)}" stroke="${wood}" stroke-width="2" stroke-linecap="round" />
        <rect x="${r1(x + w * 0.16)}" y="${r1(y + h * 0.16)}" width="${r1(w * 0.68)}" height="${r1(h * 0.48)}" rx="2" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="1.2" />
        <path d="M ${r1(x + w * 0.24)} ${r1(y + h * 0.5)} Q ${r1(x + w * 0.45)} ${r1(y + h * 0.28)} ${r1(x + w * 0.72)} ${r1(y + h * 0.48)}" fill="none" stroke="${accent}" stroke-width="1.4" opacity="0.82" />
      `;
      break;
    case "tea_table":
    case "kotatsu": {
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      shape = `
        <rect x="${r1(x - 3)}" y="${r1(y - 3)}" width="${r1(w + 6)}" height="${r1(h + 6)}" rx="8" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" opacity="0.76" />
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="5" fill="${wood}" stroke="${stroke}" stroke-width="1.3" opacity="0.92" />
        <circle cx="${r1(cx - 6)}" cy="${r1(cy)}" r="3.8" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.8" />
        <circle cx="${r1(cx + 6)}" cy="${r1(cy + 2)}" r="2.7" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.8" />
        ${renderRisingSteam(cx - 6, cy - 2, lite)}
      `;
      break;
    }
    case "alchemy_desk":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="4" fill="${wood}" stroke="${stroke}" stroke-width="1.3" />
        <circle cx="${r1(x + w * 0.3)}" cy="${r1(y + h * 0.5)}" r="${r1(Math.min(7, h * 0.28))}" fill="var(--mc-accent-quiet)" stroke="${accent}" stroke-width="1.1" />
        <polygon points="${r1(x + w * 0.62)},${r1(y + h * 0.25)} ${r1(x + w * 0.52)},${r1(y + h * 0.76)} ${r1(x + w * 0.72)},${r1(y + h * 0.76)}" fill="var(--mc-ok-quiet)" stroke="var(--mc-ok)" stroke-width="1" />
        <circle cx="${r1(x + w * 0.84)}" cy="${r1(y + h * 0.42)}" r="3" fill="var(--mc-fp-lamp)" />
        ${renderRisingSteam(x + w * 0.3, y + h * 0.38, lite)}
      `;
      break;
    case "telescope": {
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      shape = `
        <line x1="${r1(cx)}" y1="${r1(cy)}" x2="${r1(x + 4)}" y2="${r1(y + h - 3)}" stroke="${stroke}" stroke-width="1.4" />
        <line x1="${r1(cx)}" y1="${r1(cy)}" x2="${r1(x + w - 4)}" y2="${r1(y + h - 3)}" stroke="${stroke}" stroke-width="1.4" />
        <line x1="${r1(x + 5)}" y1="${r1(y + h * 0.72)}" x2="${r1(x + w - 5)}" y2="${r1(y + 6)}" stroke="${accent}" stroke-width="4.2" stroke-linecap="round" />
        <circle cx="${r1(x + w - 5)}" cy="${r1(y + 6)}" r="3.5" fill="var(--mc-fp-lamp)" stroke="${stroke}" stroke-width="0.9" />
      `;
      break;
    }
    case "lamp": {
      // 暖光大光晕完全交由 indoor-living-effects.js 统一叠加渲染（杜绝双重光晕）
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      const r = Math.min(w, h) * 0.44;
      shape = `
        <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r)}" fill="${isWarmNight ? "var(--mc-fp-lamp)" : "var(--mc-surface-raised)"}" stroke="${stroke}" stroke-width="1.2" />
        <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r * 0.62)}" fill="var(--mc-fp-lamp-soft)" opacity="${isWarmNight ? "0.62" : "0.28"}" />
        <circle cx="${r1(cx)}" cy="${r1(cy)}" r="${r1(r * 0.28)}" fill="var(--mc-surface-raised)" />
      `;
      break;
    }
    case "window":
      shape = `
        <rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(Math.max(6, Math.min(h, 10)))}" rx="2"
              fill="${isWarmNight ? "var(--mc-fp-sun)" : "var(--mc-fp-glass)"}"
              stroke="var(--mc-fp-ink)" stroke-width="1.2" />
        <line x1="${r1(x + 4)}" y1="${r1(y + Math.max(3, Math.min(h, 10) * 0.5))}" x2="${r1(x + w - 4)}" y2="${r1(y + Math.max(3, Math.min(h, 10) * 0.5))}"
              stroke="var(--mc-fp-ink)" stroke-width="0.9" opacity="0.7" />
      `;
      break;
    default: {
      const venueSvg = renderVenueFurnitureSvg(rawType, x, y, w, h, { stroke, fill, wood, fabric, accent });
      shape = venueSvg
        ? `${venueSvg}${rawType === "coffee_bar" ? renderRisingSteam(x + w * 0.56, y + h * 0.35, lite) : ""}`
        : `<rect x="${r1(x)}" y="${r1(y)}" width="${r1(w)}" height="${r1(h)}" rx="4" fill="${fill}" stroke="${stroke}" stroke-width="1.1" />`;
    }
  }

  const rotAttr = rot ? ` transform="rotate(${rot} ${r1(cxBox)} ${r1(cyBox)})"` : "";
  const shadowAttr = !lite && !isFlatFloorPiece ? ' filter="url(#mc-fp-furn-shadow)"' : "";
  const isSelected = Boolean(opts?.selected);
  const dataAttrs =
    opts?.roomId !== undefined && Number.isInteger(opts?.index)
      ? ` data-furn-room="${esc(opts.roomId)}" data-furn-idx="${opts.index}"`
      : "";
  const selOutline = isSelected
    ? `<rect x="${r1(boxX - 3)}" y="${r1(boxY - 3)}" width="${r1(boxW + 6)}" height="${r1(boxH + 6)}" rx="5.5" fill="var(--mc-accent)" fill-opacity="0.12" stroke="var(--mc-accent-solid)" stroke-width="1.6" stroke-dasharray="4 2" pointer-events="none" />`
    : "";
  const hitRect = `<rect x="${r1(boxX)}" y="${r1(boxY)}" width="${r1(boxW)}" height="${r1(boxH)}" fill="transparent" />`;
  const titleHint = opts?.arrangeMode
    ? `${label}（拖拽移动，点击旋转、换款或移除）`
    : `${label}（轻点查看氛围与记忆）`;

  return `<g class="mc-indoor-furn mc-furn-item${isSelected ? " is-selected" : ""}" data-type="${esc(rawType)}" data-variant="${esc(variant)}" data-rotation="${rot}"${dataAttrs}>${selOutline}<g class="mc-furn-body"${rotAttr}${shadowAttr}>${shape}</g>${hitRect}<title>${esc(titleHint)}</title></g>`;
}
