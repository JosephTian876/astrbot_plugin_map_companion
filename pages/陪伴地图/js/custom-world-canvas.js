/**
 * 陪伴地图 · 通用手绘矢量世界图集与混合 AI 底图画布 (World Engine v2)
 * ----------------------------------------------------------------------------
 * - 6 套风格化矢量地形渲染器（coastal / courtyard / urban / campus / fantasy / atelier）。
 * - 无缝支持 3 种底图模式：📐 矢量建筑手绘（默认 · 0 费用）| 🎨 AI 精绘底图 | 🖼️ 自传底图。
 * - AI/自传底图模式下在可缩放画布内渲染高清底图，叠加可交互地标针、平滑路线、
 *   照片钉、认知迷雾、统一伙伴圆形实景头像与「📍 微调地标位置」拖拽校准！
 * - 丝滑交互：指针锚定滚轮缩放 ([0.65x, 4.5x])、惯性拖拽平移、双击放大、双指捏合缩放。
 */

import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { formatJourneyProgress, isPlaceUndiscovered } from "./journey-planner.js";
import { VirtualWorldEditor } from "./virtual-world-editor.js";

const VB_W = 960;
const VB_H = 620;
const MIN_SCALE = 0.5;
const MAX_SCALE = 6.0;

export const TERRAIN_STYLES = Object.freeze([
  "coastal",
  "courtyard",
  "urban",
  "campus",
  "fantasy",
  "atelier",
]);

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

function landmarkMiniArt(kind, isCur) {
  const stroke = isCur ? "#ffffff" : "var(--mc-text-strong)";
  const accent = isCur ? "rgba(255,255,255,0.28)" : "var(--mc-accent-quiet)";
  switch (kind) {
    case "home":
    case "dorm":
    case "cottage":
      return `
        <path d="M-9 1 L0 -8 L9 1 Z" fill="${accent}" stroke="${stroke}" stroke-width="1.4" />
        <rect x="-6.5" y="1" width="13" height="7" rx="1" fill="none" stroke="${stroke}" stroke-width="1.4" />
        <rect x="-2" y="3.5" width="4" height="4.5" fill="none" stroke="${stroke}" stroke-width="1.1" />
      `;
    case "studio":
    case "atelier":
    case "concert_hall":
      return `
        <polygon points="-9,-2 0,-8.5 9,-2" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <path d="M-8 7 H8 M-6 -2 V7 M-2 -2 V7 M2 -2 V7 M6 -2 V7" fill="none" stroke="${stroke}" stroke-width="1.3" />
      `;
    case "cafe":
    case "teahouse":
      return `
        <path d="M-6 -1 H4 V4 A4 4 0 0 1 -6 4 Z" fill="${accent}" stroke="${stroke}" stroke-width="1.4" />
        <path d="M4 0 H7 A2 2 0 0 1 7 3.8 H4 M-3 -4.5 Q-2 -6.5 -3 -8 M1 -4.5 Q2 -6.5 1 -8" fill="none" stroke="${stroke}" stroke-width="1.3" />
      `;
    case "park":
    case "courtyard":
      return `
        <path d="M0 -8 L-6 1 H6 Z M0 -3 L-7 4 H7 Z" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <path d="M0 4 V8 M-5 8 H5" fill="none" stroke="${stroke}" stroke-width="1.4" />
      `;
    case "bookstore":
    case "library":
      return `
        <path d="M-8 -5 H-1 V6 H-8 Z M1 -5 H8 V6 H1 Z" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <path d="M-5.5 -2 H-3 M3 -2 H5.5 M-5.5 1 H-3 M3 1 H5.5" fill="none" stroke="${stroke}" stroke-width="1.1" />
      `;
    case "station":
      return `
        <rect x="-5.5" y="-6.5" width="11" height="9.5" rx="2.5" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <path d="M-3 -3 H3 M-4 3 L-6.5 7.5 M4 3 L6.5 7.5 M-2.5 0.5 H-2 M2 0.5 H2.5" fill="none" stroke="${stroke}" stroke-width="1.3" />
      `;
    case "airport":
      return `<path d="M0 -8.5 V7.5 M-8 0 L0 -2.4 L8 0 M-3.5 5.5 L0 4.2 L3.5 5.5" fill="none" stroke="${stroke}" stroke-width="1.5" />`;
    case "tower":
      return `
        <polygon points="0,-9 -5,7 5,7" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <circle cx="0" cy="-2" r="2.2" fill="var(--mc-window-glow)" />
      `;
    case "hotel":
      return `
        <rect x="-7" y="-6" width="14" height="13" rx="1.5" fill="${accent}" stroke="${stroke}" stroke-width="1.3" />
        <path d="M-4 -2.5 H-1.5 M1.5 -2.5 H4 M-4 1 H-1.5 M1.5 1 H4 M-1.5 7 V4 H1.5 V7" fill="none" stroke="${stroke}" stroke-width="1.2" />
      `;
    default:
      return `<circle cx="0" cy="-1.5" r="4.5" fill="${accent}" stroke="${stroke}" stroke-width="1.4" /><path d="M0 3 V8" fill="none" stroke="${stroke}" stroke-width="1.5" />`;
  }
}

function placeToCanvasXY(place, idx, total, vbW = VB_W, vbH = VB_H) {
  let cx = Number(place.canvas_x);
  let cy = Number(place.canvas_y);
  if (!Number.isFinite(cx) || !Number.isFinite(cy)) {
    const angle = (idx / Math.max(1, total)) * Math.PI * 2;
    cx = 0.5 + Math.cos(angle) * 0.28;
    cy = 0.5 + Math.sin(angle) * 0.24;
  }
  return {
    x: clamp(cx, 0.04, 0.96) * vbW,
    y: clamp(cy, 0.05, 0.95) * vbH,
  };
}

function renderPineCluster(x, y, scale = 1) {
  return `
    <g transform="translate(${x}, ${y}) scale(${scale})">
      <ellipse cx="0" cy="7" rx="14" ry="5" fill="var(--mc-map-land-stroke)" opacity="0.22" />
      <path d="M-11 4 L-5 -10 L1 4 Z" fill="var(--mc-indoor-plant)" opacity="0.36" />
      <path d="M0 5 L6 -13 L12 5 Z" fill="var(--mc-indoor-plant)" opacity="0.46" />
      <circle cx="-1" cy="-2" r="6.5" fill="var(--mc-map-park)" stroke="var(--mc-indoor-plant)" stroke-width="0.9" opacity="0.72" />
    </g>
  `;
}

export function buildTerrainSvg(terrainStyle = "coastal") {
  const style = TERRAIN_STYLES.includes(terrainStyle) ? terrainStyle : "coastal";
  const frameAndCompass = `
    <rect x="14" y="14" width="${VB_W - 28}" height="${VB_H - 28}" rx="12" fill="none" stroke="var(--mc-map-land-stroke)" stroke-width="1.2" opacity="0.48" />
    <g transform="translate(46, 578)" opacity="0.78">
      <line x1="0" y1="0" x2="90" y2="0" stroke="var(--mc-text-soft)" stroke-width="1.4" />
      <line x1="0" y1="-4" x2="0" y2="4" stroke="var(--mc-text-soft)" stroke-width="1.4" />
      <line x1="45" y1="-3" x2="45" y2="3" stroke="var(--mc-text-soft)" stroke-width="1.1" />
      <line x1="90" y1="-4" x2="90" y2="4" stroke="var(--mc-text-soft)" stroke-width="1.4" />
      <text x="45" y="-8" text-anchor="middle" fill="var(--mc-text-soft)" font-size="9.5" font-family="var(--mc-font-mono)">500 m</text>
    </g>
    <g transform="translate(894, 84)" stroke="var(--mc-map-land-stroke)" fill="none" stroke-width="1.1" opacity="0.82">
      <circle r="24" />
      <circle r="19" stroke-dasharray="2 3" opacity="0.6" />
      <path d="M0 -20 L4.5 0 L0 20 L-4.5 0 Z" fill="var(--mc-accent)" opacity="0.52" stroke="var(--mc-accent)" />
      <path d="M-20 0 L0 -4.2 L20 0 L0 4.2 Z" fill="var(--mc-surface-raised)" opacity="0.72" />
      <circle r="3" fill="var(--mc-accent-solid)" stroke="none" />
      <text x="0" y="-29" text-anchor="middle" fill="var(--mc-text-strong)" font-size="10.5" font-weight="600" font-family="var(--mc-font-serif)" stroke="none">北</text>
    </g>
  `;

  let terrainBody = "";
  if (style === "coastal") {
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-ocean)" />
      <path d="M-80 -60 L980 -60 L980 280 C820 310 720 430 560 448 C395 466 285 388 150 420 C60 442 -20 410 -80 390 Z"
            fill="var(--mc-map-land)" stroke="var(--mc-map-land-stroke)" stroke-width="2.2" />
      <path d="M-60 406 C30 434 115 446 215 416 C355 376 470 470 620 442 C765 416 865 322 990 296"
            fill="none" stroke="var(--mc-surface-raised)" stroke-width="2" stroke-dasharray="9 6" opacity="0.65" />
      <path d="M120 510 Q240 492 360 512 M520 544 Q640 526 760 544 M760 468 Q830 456 900 468"
            fill="none" stroke="var(--mc-surface-raised)" stroke-width="1.5" opacity="0.55" />
      <path d="M88 110 C150 68 275 74 318 128 C355 174 310 226 225 224 C135 222 48 152 88 110 Z" fill="var(--mc-map-park)" opacity="0.6" />
      ${renderPineCluster(148, 138, 1.0)}
      ${renderPineCluster(224, 152, 0.9)}
      ${renderPineCluster(786, 168, 1.0)}
    `;
  } else if (style === "courtyard") {
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-land)" />
      <path d="M-40 248 C130 225 240 272 390 262 C550 250 675 305 1000 282"
            fill="none" stroke="var(--mc-map-water)" stroke-width="34" stroke-linecap="round" opacity="0.9" />
      <path d="M360 -30 C392 140 355 290 420 440 C455 515 440 570 460 650"
            fill="none" stroke="var(--mc-map-water)" stroke-width="26" stroke-linecap="round" opacity="0.88" />
      <path d="M620 356 C710 318 830 352 856 432 C878 500 798 564 704 552 C610 540 544 456 620 356 Z"
            fill="var(--mc-map-water)" stroke="var(--mc-map-land-stroke)" stroke-width="1.4" opacity="0.92" />
      <g transform="translate(388, 262) rotate(-12)">
        <rect x="-20" y="-16" width="40" height="32" rx="5" fill="var(--mc-surface)" stroke="var(--mc-map-land-stroke)" stroke-width="1.5" />
        <line x1="-16" y1="-11" x2="16" y2="-11" stroke="var(--mc-accent)" stroke-width="1.4" />
        <line x1="-16" y1="11" x2="16" y2="11" stroke="var(--mc-accent)" stroke-width="1.4" />
      </g>
      <path d="M84 360 C160 326 286 346 318 418 C346 482 260 554 166 534 C72 514 26 402 84 360 Z" fill="var(--mc-map-park)" opacity="0.58" />
      ${renderPineCluster(152, 412, 1.05)}
      ${renderPineCluster(224, 444, 0.92)}
      ${renderPineCluster(732, 146, 0.98)}
    `;
  } else if (style === "urban") {
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-land)" />
      <g stroke="var(--mc-map-road)" stroke-width="8" opacity="0.9">
        <line x1="0" y1="140" x2="960" y2="140" />
        <line x1="0" y1="300" x2="960" y2="300" />
        <line x1="0" y1="470" x2="960" y2="470" />
        <line x1="190" y1="0" x2="190" y2="620" />
        <line x1="470" y1="0" x2="470" y2="620" />
        <line x1="740" y1="0" x2="740" y2="620" />
      </g>
      <path d="M-40 376 C170 356 340 402 520 384 C700 366 835 398 1000 374"
            fill="none" stroke="var(--mc-map-water)" stroke-width="30" stroke-linecap="round" opacity="0.88" />
      <rect x="235" y="168" width="188" height="106" rx="18" fill="var(--mc-map-park)" opacity="0.72" />
      <rect x="520" y="426" width="184" height="114" rx="18" fill="var(--mc-map-park)" opacity="0.62" />
      ${renderPineCluster(292, 214, 0.9)}
      ${renderPineCluster(368, 226, 0.85)}
    `;
  } else if (style === "campus") {
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-land)" />
      <rect x="96" y="110" width="768" height="400" rx="28" fill="var(--mc-map-park)" opacity="0.44" />
      <g stroke="var(--mc-map-road)" stroke-width="10" stroke-linecap="round">
        <line x1="80" y1="310" x2="880" y2="310" />
        <line x1="480" y1="70" x2="480" y2="550" />
      </g>
      <rect x="590" y="352" width="186" height="108" rx="54" fill="var(--mc-map-park)" stroke="var(--mc-accent)" stroke-width="5" opacity="0.72" />
      <rect x="614" y="372" width="138" height="68" rx="34" fill="var(--mc-indoor-plant)" opacity="0.28" />
      ${renderPineCluster(186, 180, 1.0)}
      ${renderPineCluster(246, 206, 0.9)}
      ${renderPineCluster(746, 174, 0.96)}
      ${renderPineCluster(216, 462, 0.95)}
    `;
  } else if (style === "fantasy") {
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-ocean-deep)" />
      <g fill="none" stroke="var(--mc-accent)" opacity="0.22">
        <circle cx="480" cy="310" r="148" stroke-dasharray="6 6" />
        <circle cx="480" cy="310" r="245" stroke-dasharray="3 8" />
        <line x1="120" y1="310" x2="840" y2="310" stroke-width="0.8" />
        <line x1="480" y1="50" x2="480" y2="570" stroke-width="0.8" />
      </g>
      <ellipse cx="480" cy="306" rx="188" ry="126" fill="var(--mc-map-land)" stroke="var(--mc-accent)" stroke-width="1.6" opacity="0.92" />
      <ellipse cx="212" cy="212" rx="106" ry="72" fill="var(--mc-map-land)" stroke="var(--mc-map-land-stroke)" stroke-width="1.3" opacity="0.88" />
      <ellipse cx="760" cy="224" rx="108" ry="74" fill="var(--mc-map-land)" stroke="var(--mc-map-land-stroke)" stroke-width="1.3" opacity="0.88" />
      <ellipse cx="270" cy="466" rx="112" ry="66" fill="var(--mc-map-land)" stroke="var(--mc-map-land-stroke)" stroke-width="1.3" opacity="0.88" />
      <ellipse cx="728" cy="456" rx="108" ry="66" fill="var(--mc-map-land)" stroke="var(--mc-map-land-stroke)" stroke-width="1.3" opacity="0.88" />
      <g fill="var(--mc-window-glow)" opacity="0.7">
        <circle cx="96" cy="96" r="2.2" /><circle cx="144" cy="520" r="1.8" /><circle cx="860" cy="140" r="2.4" />
        <circle cx="828" cy="542" r="2" /><circle cx="430" cy="84" r="2.2" /><circle cx="566" cy="554" r="1.8" />
      </g>
    `;
  } else {
    // atelier
    terrainBody = `
      <rect x="-300" y="-220" width="${VB_W + 600}" height="${VB_H + 440}" fill="var(--mc-map-land)" />
      <g fill="none" stroke="var(--mc-map-land-stroke)" stroke-linecap="round" opacity="0.34">
        <path d="M-30 120 C120 55 240 140 410 105 C565 72 720 145 990 92" stroke-width="1.2" />
        <path d="M-20 278 C170 218 330 296 510 258 C695 218 820 272 985 245" stroke-width="1.1" />
        <path d="M-25 462 C195 398 370 486 555 440 C725 396 845 452 990 426" stroke-width="1.2" />
      </g>
      <path d="M62 110 C110 64 235 66 292 115 C340 156 305 224 225 226 C135 228 32 162 62 110 Z" fill="var(--mc-map-park)" opacity="0.62" />
      <path d="M668 122 C735 84 852 96 888 156 C912 198 855 248 775 244 C692 240 622 152 668 122 Z" fill="var(--mc-map-park)" opacity="0.54" />
      <path d="M-40 342 C110 310 205 388 350 368 C475 352 532 410 635 432 C740 455 835 395 1000 412"
            fill="none" stroke="var(--mc-map-water)" stroke-width="26" stroke-linecap="round" opacity="0.9" />
      ${renderPineCluster(128, 134, 1.05)}
      ${renderPineCluster(238, 120, 0.95)}
      ${renderPineCluster(742, 148, 1.0)}
      ${renderPineCluster(224, 496, 1.08)}
    `;
  }

  return `
    <g class="mc-custom-terrain" data-terrain-style="${esc(style)}" pointer-events="none">
      <defs>
        <pattern id="mc-atlas-grain" width="44" height="44" patternUnits="userSpaceOnUse">
          <path d="M 44 0 L 0 0 0 44" fill="none" stroke="var(--mc-map-grid)" stroke-width="0.65" opacity="0.52" />
          <circle cx="22" cy="22" r="0.8" fill="var(--mc-map-land-stroke)" opacity="0.28" />
        </pattern>
      </defs>
      ${terrainBody}
      <rect x="0" y="0" width="${VB_W}" height="${VB_H}" fill="url(#mc-atlas-grain)" opacity="0.55" />
      ${frameAndCompass}
    </g>
  `;
}

export class CustomWorldCanvas {
  constructor(svgEl, bannerEl, callbacks = {}) {
    this.svg = svgEl;
    this.banner = bannerEl;
    this.callbacks = callbacks;
    this.state = null;
    this.editor = new VirtualWorldEditor();

    this.vbW = VB_W;
    this.vbH = VB_H;
    this._probedBackdropSrc = "";
    this._backdropAspectMap = new Map();

    this.scale = 1;
    this.tx = 0;
    this.ty = 0;
    this._targetScale = 1;
    this._targetTx = 0;
    this._targetTy = 0;
    this._animRaf = null;

    this._panning = false;
    this._draggingPlace = null;
    this._dragStart = { x: 0, y: 0 };
    this._dragMoved = false;
    this._velX = 0;
    this._velY = 0;
    this._lastMoveTs = 0;
    this._pinchPointers = new Map();
    this._pinchStartDist = 0;
    this._pinchStartScale = 1;

    this._bindInteractions();
  }

  getSvgElement() {
    return this.svg;
  }

  _probeBackdropAspect(src) {
    if (!src || this._backdropAspectMap.has(src) || typeof Image === "undefined") return;
    if (this._probedBackdropSrc === src) return;
    this._probedBackdropSrc = src;
    const img = new Image();
    img.onload = () => {
      if (img.naturalWidth > 0 && img.naturalHeight > 0) {
        this._backdropAspectMap.set(src, img.naturalWidth / img.naturalHeight);
        if (this.state) this.render(this.state);
      }
    };
    img.src = src;
  }

  _applyViewportAttr() {
    const vp = this.svg?.querySelector("#custom-world-viewport");
    if (vp) {
      vp.setAttribute(
        "transform",
        `translate(${this.tx.toFixed(2)}, ${this.ty.toFixed(2)}) scale(${this.scale.toFixed(4)})`
      );
    }
    const pctEl = typeof document !== "undefined" ? document.getElementById("custom-zoom-pct") : null;
    if (pctEl) pctEl.textContent = `${Math.round(this.scale * 100)}%`;
  }

  _ensureSmoothLoop() {
    if (this._animRaf) return;
    const step = () => {
      const ds = this._targetScale - this.scale;
      const dx = this._targetTx - this.tx;
      const dy = this._targetTy - this.ty;
      const done = Math.abs(ds) < 0.001 && Math.abs(dx) < 0.25 && Math.abs(dy) < 0.25;
      if (done) {
        this.scale = this._targetScale;
        this.tx = this._targetTx;
        this.ty = this._targetTy;
        this._applyViewportAttr();
        this._animRaf = null;
        return;
      }
      this.scale += ds * 0.24;
      this.tx += dx * 0.24;
      this.ty += dy * 0.24;
      this._applyViewportAttr();
      this._animRaf = requestAnimationFrame(step);
    };
    this._animRaf = requestAnimationFrame(step);
  }

  zoomAtClientPoint(clientX, clientY, factor) {
    if (!this.svg) return;
    const rect = this.svg.getBoundingClientRect();
    const sx = ((clientX - rect.left) / Math.max(1, rect.width)) * this.vbW;
    const sy = ((clientY - rect.top) / Math.max(1, rect.height)) * this.vbH;
    const nextScale = clamp(this._targetScale * factor, MIN_SCALE, MAX_SCALE);
    const ratio = nextScale / this._targetScale;
    this._targetTx = sx - (sx - this._targetTx) * ratio;
    this._targetTy = sy - (sy - this._targetTy) * ratio;
    this._targetScale = nextScale;
    this._ensureSmoothLoop();
  }

  zoomByStep(factor) {
    if (!this.svg) return;
    const rect = this.svg.getBoundingClientRect();
    this.zoomAtClientPoint(rect.left + rect.width * 0.5, rect.top + rect.height * 0.5, factor);
  }

  resetView() {
    this._targetScale = 1;
    this._targetTx = 0;
    this._targetTy = 0;
    this._ensureSmoothLoop();
  }

  render(state) {
    this.state = state;
    if (!this.svg) return;

    const editorOpen = Boolean(this.editor.isOpen);
    const editing = Boolean(editorOpen || state.workshopEditMode || state.vectorCalibrateMode);
    const calibrating = Boolean(state.vectorCalibrateMode);
    const connectingFrom = editorOpen ? this.editor.routeFromId : state.connectingFromPlaceId;
    this.svg.classList.toggle("is-editing", editing || Boolean(connectingFrom));

    if (this.banner) {
      const showBanner = !editorOpen && (editing || Boolean(connectingFrom));
      this.banner.classList.toggle("is-active", showBanner);
      const hint = this.banner.querySelector("#custom-edit-hint");
      if (hint) {
        hint.textContent = connectingFrom
          ? "🔗 连接路线模式：请点击目标地点完成路线连接"
          : calibrating
          ? "📍 地标位置校准中：直接拖动任意地标对齐底图，松手自动保存"
          : "✏️ 工坊编辑模式：直接拖拽任意地标微调位置，松手自动保存";
      }
    }

    const vecMap = state.world?.vector_map || {};
    const terrainStyle = vecMap.terrain_style || "coastal";
    const backdropMode = ["vector", "ai_art", "custom_image"].includes(vecMap.backdrop_mode)
      ? vecMap.backdrop_mode
      : "vector";
    const backdropSrc =
      backdropMode === "vector"
        ? ""
        : state.resolvedVectorBackdropSrc || vecMap.backdrop_image_url || "";
    const usingImageBackdrop = Boolean(backdropMode !== "vector" && backdropSrc);

    // 上传自定义世界地图时自动匹配原始自然宽高比（绝不拉伸变形、绝不裁剪地图边缘！）
    if (usingImageBackdrop) {
      this._probeBackdropAspect(backdropSrc);
      const natAspect = this._backdropAspectMap.get(backdropSrc);
      this.vbW = VB_W;
      this.vbH = natAspect ? Math.round(clamp(VB_W / natAspect, 380, 1180)) : VB_H;
    } else {
      this.vbW = VB_W;
      this.vbH = VB_H;
    }
    this.svg.setAttribute("viewBox", `0 0 ${this.vbW} ${this.vbH}`);

    const places = this.editor.getWorkingPlaces(state);
    const edges = this.editor.getWorkingEdges(state);
    const posMap = new Map();
    places.forEach((p, idx) => {
      posMap.set(p.place_id, placeToCanvasXY(p, idx, places.length, this.vbW, this.vbH));
    });

    const snap = state.scene_snapshot;
    const curPlaceId = editorOpen ? this.editor.currentPlaceId || snap?.place_id : snap?.place_id;
    const selectedId = editorOpen ? this.editor.selectedPlaceId : state.selectedPlaceId;

    const backdropSvg = usingImageBackdrop
      ? `<g class="mc-custom-image-backdrop" pointer-events="none">
           <rect x="-420" y="-320" width="${this.vbW + 840}" height="${this.vbH + 640}" fill="var(--mc-surface-sunken)" />
           <image id="mc-vector-backdrop-img" href="${esc(backdropSrc)}" x="0" y="0" width="${this.vbW}" height="${this.vbH}" preserveAspectRatio="xMidYMid meet" />
           <rect x="6" y="6" width="${this.vbW - 12}" height="${this.vbH - 12}" rx="12" fill="none" stroke="rgba(255,255,255,0.42)" stroke-width="1.4" />
         </g>`
      : buildTerrainSvg(terrainStyle);

    // 1. 平滑弧形贝塞尔路线
    let edgesSvg = "";
    if (state.showTrails !== false) {
      edgesSvg = edges
        .map((edge) => {
          const a = posMap.get(edge.from_place_id);
          const b = posMap.get(edge.to_place_id);
          if (!a || !b) return "";
          const mx = (a.x + b.x) * 0.5;
          const my = (a.y + b.y) * 0.5 - 26;
          const dash = edge.mode === "walk" ? "5 5" : "10 4";
          return `
            <path d="M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}"
                  fill="none" stroke="var(--mc-surface-raised)" stroke-width="4.4" stroke-linecap="round" opacity="0.62" />
            <path d="M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}"
                  fill="none" stroke="var(--mc-map-arc)" stroke-width="2.3" stroke-dasharray="${dash}" stroke-linecap="round" opacity="0.90" />
          `;
        })
        .join("");
    }

    // 2. 地标微插画节点 + 迷雾 + 防遮挡标签 + 校准环
    const nodesSvg = places
      .map((place) => {
        const pos = posMap.get(place.place_id);
        if (!pos) return "";
        const isCur = place.place_id === curPlaceId;
        const isSel = place.place_id === selectedId;
        const isConn = place.place_id === connectingFrom;
        const isFog = isPlaceUndiscovered(place, state.world, state.showFog !== false) && !calibrating;
        const isHome = Boolean(place.indoor_space_id);
        const shortName = String(place.name || "").replace(/\s*\([^)]*\)/g, "");
        const displayName = isFog ? `${shortName} · 未访` : shortName;
        const pillW = Math.max(88, [...displayName].length * 11.5 + (isHome ? 28 : 20));
        const classes = [
          "mc-custom-node",
          isCur ? "is-current" : "",
          isSel ? "is-selected" : "",
          isFog ? "is-fog" : "",
          calibrating ? "is-calibrating" : "",
        ]
          .filter(Boolean)
          .join(" ");

        const fogCloud = isFog
          ? `<g opacity="0.86" pointer-events="none">
               <circle cx="-13" cy="-4" r="20" fill="var(--mc-map-fog)" />
               <circle cx="14" cy="-6" r="18" fill="var(--mc-map-fog)" />
               <circle cx="0" cy="6" r="19" fill="var(--mc-map-fog)" />
             </g>`
          : "";

        const homeDotSvg = isHome
          ? `<circle cx="${(-pillW * 0.5 + 11).toFixed(1)}" cy="0" r="3.4" fill="var(--mc-accent)" />`
          : "";

        return `
          <g class="${classes}" data-place-id="${esc(place.place_id)}" transform="translate(${pos.x.toFixed(1)}, ${pos.y.toFixed(1)})">
            ${fogCloud}
            ${calibrating ? '<circle r="25" fill="var(--mc-warn)" fill-opacity="0.18" stroke="var(--mc-warn)" stroke-width="2" stroke-dasharray="4 3" />' : ""}
            ${isConn ? '<circle r="26" fill="none" stroke="var(--mc-warn)" stroke-width="2.4" stroke-dasharray="4 3" />' : ""}
            <circle r="${isCur || isHome ? 20 : 16}" fill="${isCur ? "var(--mc-accent-solid)" : "var(--mc-surface-raised)"}"
                    stroke="${isSel || isCur ? "var(--mc-accent)" : "var(--mc-map-land-stroke)"}" stroke-width="${isSel || isCur ? 2.5 : 1.6}" opacity="${isFog ? "0.78" : "1"}" />
            ${landmarkMiniArt(place.kind, isCur)}
            <g class="mc-custom-node-label" transform="translate(0, 32)">
              <rect x="${(-pillW * 0.5).toFixed(1)}" y="-11.5" width="${pillW.toFixed(1)}" height="23" rx="11.5"
                    fill="var(--mc-surface-raised)" fill-opacity="0.96"
                    stroke="${isCur || isSel ? "var(--mc-accent)" : "var(--mc-line-firm)"}" stroke-width="${isCur || isSel ? "1.5" : "1.1"}" />
              ${homeDotSvg}
              <text x="${isHome ? "5" : "0"}" text-anchor="middle" dy="3.8" fill="var(--mc-text-strong)" font-size="11" font-weight="600" font-family="var(--mc-font-sans)">
                ${esc(displayName)}
              </text>
            </g>
          </g>
        `;
      })
      .join("");

    // 3. 仅渲染有真实图片的地点照片钉
    let photosSvg = "";
    if (state.showPhotos !== false) {
      photosSvg = (state.photo_pins || [])
        .filter((pin) => pin && (pin.thumb_ref || pin.data_url))
        .map((pin) => {
          const pos = posMap.get(pin.place_id);
          if (!pos) return "";
          const imgSrc = pin.data_url || pin.thumb_ref;
          return `
            <g class="mc-custom-photo" data-photo-id="${esc(pin.pin_id)}" transform="translate(${(pos.x + 25).toFixed(1)}, ${(pos.y - 22).toFixed(1)})" style="cursor:pointer;">
              <rect x="-11" y="-13" width="22" height="25" rx="3" fill="#ffffff" stroke="var(--mc-accent)" stroke-width="1.3" />
              <image href="${esc(imgSrc)}" x="-9" y="-11" width="18" height="16" preserveAspectRatio="xMidYMid slice" />
            </g>
          `;
        })
        .join("");
    }

    // 4. 伙伴统一圆形实景头像
    let roleSvg = "";
    if (snap && !calibrating) {
      let rx = null;
      let ry = null;
      if (snap.transit && Number.isFinite(snap.transit.progress)) {
        const a = posMap.get(snap.transit.from_place_id);
        const b = posMap.get(snap.transit.to_place_id);
        if (a && b) {
          const t = clamp(snap.transit.progress, 0, 1);
          rx = a.x + (b.x - a.x) * t;
          ry = a.y + (b.y - a.y) * t;
        }
      }
      if (rx === null && posMap.has(snap.place_id)) {
        const p = posMap.get(snap.place_id);
        rx = p.x;
        ry = p.y - 34;
      }
      if (rx !== null) {
        const lite = Boolean(state.config?.lite_performance_mode);
        const roleName = snap.role_name || state.world?.role_name || "你的伙伴";
        const avatarSrc = resolveSafeAvatarSrc(state, snap, apiClient);
        const avatarInner = avatarSrc
          ? `<image href="${esc(avatarSrc)}" x="-17" y="-17" width="34" height="34" preserveAspectRatio="xMidYMid slice" clip-path="url(#mc-custom-avatar-clip)" />`
          : `<text text-anchor="middle" dy="4.5" fill="#ffffff" font-size="12.5" font-weight="700" font-family="var(--mc-font-serif)">${esc(String(roleName).slice(0, 1))}</text>`;
        const journey = formatJourneyProgress(snap.transit);
        const journeyPillSvg = journey.active
          ? (() => {
              const pText = journey.pillText;
              const pw = Math.max(108, [...pText].length * 10.5 + 24);
              return `
                <g class="mc-custom-transit-pill" transform="translate(0, -34)">
                  <rect x="${(-pw * 0.5).toFixed(1)}" y="-11.5" width="${pw.toFixed(1)}" height="23" rx="11.5"
                        fill="var(--mc-surface-raised)" fill-opacity="0.98"
                        stroke="var(--mc-accent)" stroke-width="1.4" />
                  <text text-anchor="middle" dy="3.6" fill="var(--mc-text-strong)" font-size="10.5" font-weight="700" font-family="var(--mc-font-sans)">${esc(pText)}</text>
                </g>
              `;
            })()
          : "";
        roleSvg = `
          <g class="mc-custom-role-avatar" transform="translate(${rx.toFixed(1)}, ${ry.toFixed(1)})" pointer-events="none">
            <circle r="24" fill="var(--mc-window-glow)" opacity="0.38">
              ${lite ? "" : '<animate attributeName="r" values="19;27;19" dur="2.6s" repeatCount="indefinite" />'}
            </circle>
            <circle r="17.5" fill="var(--mc-accent-solid)" stroke="#ffffff" stroke-width="2.6" />
            ${avatarInner}
            ${journeyPillSvg}
          </g>
        `;
      }
    }

    const crosshairSvg =
      editorOpen && this.editor.dragReadout
        ? (() => {
            const dr = this.editor.dragReadout;
            return `
              <g pointer-events="none">
                <line x1="${dr.x.toFixed(1)}" y1="0" x2="${dr.x.toFixed(1)}" y2="${this.vbH}" stroke="var(--mc-accent)" stroke-width="1" stroke-dasharray="4 4" opacity="0.7" />
                <line x1="0" y1="${dr.y.toFixed(1)}" x2="${this.vbW}" y2="${dr.y.toFixed(1)}" stroke="var(--mc-accent)" stroke-width="1" stroke-dasharray="4 4" opacity="0.7" />
                <rect x="${(dr.x + 12).toFixed(1)}" y="${(dr.y - 28).toFixed(1)}" width="112" height="20" rx="6" fill="rgba(16,22,36,0.9)" />
                <text x="${(dr.x + 18).toFixed(1)}" y="${(dr.y - 14.5).toFixed(1)}" fill="#ffe29a" font-size="10.5" font-family="var(--mc-font-mono)">${(dr.normX * 100).toFixed(1)}%, ${(dr.normY * 100).toFixed(1)}%</text>
              </g>
            `;
          })()
        : "";

    this.svg.innerHTML = `
      <defs>
        <clipPath id="mc-custom-avatar-clip">
          <circle cx="0" cy="0" r="17" />
        </clipPath>
      </defs>
      <g id="custom-world-viewport" transform="translate(${this.tx.toFixed(2)}, ${this.ty.toFixed(2)}) scale(${this.scale.toFixed(4)})">
        ${backdropSvg}
        <g class="mc-custom-edges">${edgesSvg}</g>
        <g class="mc-custom-nodes">${nodesSvg}</g>
        <g class="mc-custom-photos">${photosSvg}</g>
        ${roleSvg}
        ${crosshairSvg}
      </g>
    `;

    const pctEl = typeof document !== "undefined" ? document.getElementById("custom-zoom-pct") : null;
    if (pctEl) pctEl.textContent = `${Math.round(this.scale * 100)}%`;

    if (typeof document !== "undefined") {
      this.editor.renderDraftBar(document.getElementById("virtual-world-draft-bar"), {
        onChange: () => this.render(this.state),
        onCancel: () => this.callbacks.onCancelWorldEditor?.(),
        onSave: () => this.callbacks.onSaveWorldEditor?.(),
      });
      this.editor.renderPinPopover(document.getElementById("virtual-world-pin-popover"), this.state, {
        onChange: () => this.render(this.state),
      });
    }
  }

  focusPlace(place) {
    if (!place || !this.state) return;
    const places = this.editor.getWorkingPlaces(this.state);
    const idx = places.findIndex((p) => p.place_id === place.place_id);
    if (idx < 0) return;
    const pos = placeToCanvasXY(place, idx, places.length, this.vbW, this.vbH);
    this._targetScale = 1.35;
    this._targetTx = this.vbW * 0.5 - pos.x * this._targetScale;
    this._targetTy = this.vbH * 0.5 - pos.y * this._targetScale;
    this._ensureSmoothLoop();
  }

  _clientToWorld(clientX, clientY) {
    const rect = this.svg.getBoundingClientRect();
    const scaleFit = Math.min(rect.width / this.vbW, rect.height / this.vbH) || 1;
    const offX = rect.left + (rect.width - this.vbW * scaleFit) * 0.5;
    const offY = rect.top + (rect.height - this.vbH * scaleFit) * 0.5;
    const sx = (clientX - offX) / scaleFit;
    const sy = (clientY - offY) / scaleFit;
    return {
      x: (sx - this.tx) / this.scale,
      y: (sy - this.ty) / this.scale,
    };
  }

  _bindInteractions() {
    if (!this.svg) return;

    this.svg.addEventListener("pointerdown", (e) => {
      this._pinchPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (this._pinchPointers.size === 2) {
        const pts = [...this._pinchPointers.values()];
        this._pinchStartDist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        this._pinchStartScale = this._targetScale;
        this._pinchLastMid = { x: (pts[0].x + pts[1].x) * 0.5, y: (pts[0].y + pts[1].y) * 0.5 };
        this._panning = false;
        this._dragMoved = true;
        return;
      }

      const nodeEl = e.target.closest?.("[data-place-id]");
      const photoEl = e.target.closest?.("[data-photo-id]");
      if (photoEl) {
        const pid = photoEl.getAttribute("data-photo-id");
        const pin = (this.state?.photo_pins || []).find((p) => p.pin_id === pid);
        if (pin) this.callbacks.onOpenPhoto?.(pin);
        return;
      }

      this._dragStart = { x: e.clientX, y: e.clientY };
      this._dragMoved = false;
      this._velX = 0;
      this._velY = 0;
      this._lastMoveTs = performance.now();

      if (nodeEl && (this.editor.isOpen || this.state?.workshopEditMode || this.state?.vectorCalibrateMode)) {
        if (this.editor.isOpen && this.editor.tool === "add_route") {
          return;
        }
        const placeId = nodeEl.getAttribute("data-place-id");
        const workingPlaces = this.editor.getWorkingPlaces(this.state);
        this._draggingPlace = workingPlaces.find((p) => p.place_id === placeId) || null;
        this.svg.setPointerCapture?.(e.pointerId);
        return;
      }

      this._panning = true;
      this.svg.setPointerCapture?.(e.pointerId);
    });

    this.svg.addEventListener("pointermove", (e) => {
      if (this._pinchPointers.has(e.pointerId)) {
        this._pinchPointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      }
      if (this._pinchPointers.size === 2) {
        const pts = [...this._pinchPointers.values()];
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        const midX = (pts[0].x + pts[1].x) * 0.5;
        const midY = (pts[0].y + pts[1].y) * 0.5;
        if (this._pinchLastMid) {
          const rect = this.svg.getBoundingClientRect();
          const panStepX = ((midX - this._pinchLastMid.x) / Math.max(1, rect.width)) * this.vbW;
          const panStepY = ((midY - this._pinchLastMid.y) / Math.max(1, rect.height)) * this.vbH;
          this.tx += panStepX;
          this.ty += panStepY;
          this._targetTx = this.tx;
          this._targetTy = this.ty;
        }
        this._pinchLastMid = { x: midX, y: midY };
        const desired = clamp(this._pinchStartScale * (dist / this._pinchStartDist), MIN_SCALE, MAX_SCALE);
        this.zoomAtClientPoint(midX, midY, desired / this._targetScale);
        return;
      }

      const dx = e.clientX - this._dragStart.x;
      const dy = e.clientY - this._dragStart.y;
      if (Math.hypot(dx, dy) > 4) this._dragMoved = true;

      if (this._draggingPlace) {
        const pt = this._clientToWorld(e.clientX, e.clientY);
        const normX = clamp(pt.x / this.vbW, 0.04, 0.96);
        const normY = clamp(pt.y / this.vbH, 0.05, 0.95);
        this._draggingPlace = {
          ...this._draggingPlace,
          canvas_x: normX,
          canvas_y: normY,
        };
        if (this.editor.isOpen) {
          this.editor.dragReadout = { x: normX * this.vbW, y: normY * this.vbH, normX, normY };
          this.editor.draftPlaces = (this.editor.draftPlaces || []).map((p) =>
            p.place_id === this._draggingPlace.place_id ? this._draggingPlace : p
          );
          this.render(this.state);
        } else {
          const updatedPlaces = (this.state.places || []).map((p) =>
            p.place_id === this._draggingPlace.place_id ? this._draggingPlace : p
          );
          this.render({ ...this.state, places: updatedPlaces });
        }
        return;
      }

      if (this._panning) {
        const rect = this.svg.getBoundingClientRect();
        const stepX = (dx / Math.max(1, rect.width)) * this.vbW;
        const stepY = (dy / Math.max(1, rect.height)) * this.vbH;
        const now = performance.now();
        const dt = Math.max(8, now - this._lastMoveTs);
        this._velX = stepX / dt;
        this._velY = stepY / dt;
        this._lastMoveTs = now;

        this.tx += stepX;
        this.ty += stepY;
        this._targetTx = this.tx;
        this._targetTy = this.ty;
        this._dragStart = { x: e.clientX, y: e.clientY };
        this._applyViewportAttr();
      }
    });

    const finishPointer = (e) => {
      const wasMulti = this._pinchPointers.size >= 2;
      this._pinchPointers.delete(e.pointerId);
      if (wasMulti && this._pinchPointers.size === 1) {
        const rem = [...this._pinchPointers.values()][0];
        this._pinchLastMid = null;
        this._dragStart = { x: rem.x, y: rem.y };
        this._dragMoved = true;
        this._panning = true;
        this._velX = 0;
        this._velY = 0;
        this._lastMoveTs = performance.now();
        return;
      }
      if (this._pinchPointers.size < 2) this._pinchLastMid = null;
      if (this._draggingPlace) {
        const moved = this._draggingPlace;
        this._draggingPlace = null;
        this.editor.dragReadout = null;
        if (this.editor.isOpen) {
          if (this._dragMoved) {
            this.editor.stageMovePin(this.state, moved.place_id, moved.canvas_x, moved.canvas_y);
          } else {
            this.editor.selectedPlaceId = moved.place_id;
          }
          this.render(this.state);
          return;
        }
        if (this._dragMoved) {
          if (this.state?.vectorCalibrateMode && this.callbacks.onCalibratePlaceAnchor) {
            this.callbacks.onCalibratePlaceAnchor(moved, moved.canvas_x, moved.canvas_y);
          } else {
            this.callbacks.onMovePlace?.(moved, moved.canvas_x, moved.canvas_y);
          }
        }
        return;
      }

      if (this._panning) {
        this._panning = false;
        if (this._dragMoved && (Math.abs(this._velX) > 0.06 || Math.abs(this._velY) > 0.06)) {
          this._targetTx = this.tx + clamp(this._velX * 95, -180, 180);
          this._targetTy = this.ty + clamp(this._velY * 95, -180, 180);
          this._ensureSmoothLoop();
        }
      }

      if (!this._dragMoved) {
        const nodeEl = e.target.closest?.("[data-place-id]");
        if (this.editor.isOpen) {
          if (nodeEl) {
            const placeId = nodeEl.getAttribute("data-place-id");
            if (this.editor.tool === "add_route") {
              if (!this.editor.routeFromId) {
                this.editor.routeFromId = placeId;
              } else if (this.editor.routeFromId === placeId) {
                this.editor.routeFromId = null;
              } else {
                this.editor.stageToggleRoute(this.state, this.editor.routeFromId, placeId);
                this.editor.routeFromId = null;
              }
              this.render(this.state);
              return;
            }
            this.editor.selectedPlaceId = placeId;
            this.render(this.state);
            return;
          }
          if (this.editor.tool === "add_pin") {
            const pt = this._clientToWorld(e.clientX, e.clientY);
            this.editor.stageAddPin(this.state, pt.x / this.vbW, pt.y / this.vbH);
            this.render(this.state);
            return;
          }
        }
        if (nodeEl) {
          const placeId = nodeEl.getAttribute("data-place-id");
          const place = (this.state?.places || []).find((p) => p.place_id === placeId);
          if (!place) return;
          if (this.state?.connectingFromPlaceId) {
            this.callbacks.onConnectPlace?.(place);
          } else if (place.indoor_space_id && this.state?.selectedPlaceId === place.place_id) {
            this.callbacks.onEnterIndoor?.(place);
          } else {
            this.callbacks.onSelectPlace?.(place);
          }
        }
      }
    };

    this.svg.addEventListener("pointerup", finishPointer);
    this.svg.addEventListener("pointercancel", (e) => {
      this._pinchPointers.delete(e.pointerId);
      this._panning = false;
      this._draggingPlace = null;
    });

    this.svg.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = Math.exp(-e.deltaY * 0.0018);
        this.zoomAtClientPoint(e.clientX, e.clientY, factor);
      },
      { passive: false }
    );

    this.svg.addEventListener("dblclick", (e) => {
      if (e.target.closest?.("[data-place-id]")) return;
      e.preventDefault();
      this.zoomAtClientPoint(e.clientX, e.clientY, 1.45);
    });
  }
}

export function renderCustomWorldPreview(container, state) {
  if (!container) return;
  container.innerHTML = `<svg viewBox="0 0 ${VB_W} ${VB_H}" style="width:100%;height:100%;display:block;"></svg>`;
  const svg = container.querySelector("svg");
  const temp = new CustomWorldCanvas(svg, null, {});
  temp.render({ ...state, workshopEditMode: false, vectorCalibrateMode: false, connectingFromPlaceId: null });
}
