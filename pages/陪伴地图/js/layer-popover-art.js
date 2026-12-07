/**
 * 陪伴地图 v2.4.1 · Apple Maps / 植物纸感微缩制图 SVG 艺术画册与图层卡片配置
 * ----------------------------------------------------------------------------
 * 彻底替换左下角空白米色方块与错位 2-1-2 弹层：
 * - 为每种底图样式绘制精致微缩矢量制图艺术缩略图（等轴 3D 建筑、海湾卫星地形、
 *   午夜星海金网、植物铜版矢量、经典政区与离线自然地球），0 外部图片依赖，任意 DPR 锐利如印刷。
 * - 提供严格平衡的 2×2 核心样式卡片矩阵 + 紧凑辅助底图条 + 3 档「路线连线样式」分段控件元数据。
 */

export const LAYER_STYLE_ART_SVG = Object.freeze({
  vector3d: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="mcArtVecBg" x1="0" y1="0" x2="96" y2="72" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#f6efe2"/>
        <stop offset="100%" stop-color="#e7dcc7"/>
      </linearGradient>
    </defs>
    <rect width="96" height="72" fill="url(#mcArtVecBg)"/>
    <path d="M-4 46 C 18 39, 34 52, 54 42 C 72 33, 82 22, 100 24 L 100 34 C 82 33, 72 44, 54 53 C 34 62, 18 50, -4 56 Z" fill="#9bc2db"/>
    <path d="M8 10 L 42 26 L 34 38 L 2 22 Z" fill="#cedec4" opacity="0.9"/>
    <path d="M62 50 L 90 58 L 84 72 L 54 64 Z" fill="#cedec4" opacity="0.85"/>
    <path d="M-2 28 L 98 62 M 26 -2 L 74 74" stroke="#fffbf2" stroke-width="2.6" opacity="0.92"/>
    <g>
      <polygon points="34,34 46,28 56,33 44,39" fill="#fdf8ef"/>
      <polygon points="34,34 44,39 44,49 34,44" fill="#d9cab0"/>
      <polygon points="44,39 56,33 56,43 44,49" fill="#c3b193"/>
      <polygon points="56,16 69,10 80,15 67,21" fill="#fffaf0"/>
      <polygon points="56,16 67,21 67,35 56,30" fill="#d7c4a5"/>
      <polygon points="67,21 80,15 80,29 67,35" fill="#bda886"/>
      <polygon points="14,44 24,39 33,43 23,48" fill="#fbf5e8"/>
      <polygon points="14,44 23,48 23,58 14,54" fill="#d7c7ad"/>
      <polygon points="23,48 33,43 33,53 23,58" fill="#bfb096"/>
    </g>
    <path d="M24 44 Q 48 6 70 22" stroke="#c98034" stroke-width="2.2" stroke-linecap="round" fill="none"/>
    <circle cx="24" cy="44" r="2.6" fill="#c98034" stroke="#fffdf8" stroke-width="1"/>
    <circle cx="70" cy="22" r="2.6" fill="#3b8f68" stroke="#fffdf8" stroke-width="1"/>
  </svg>`,

  satellite: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="mcArtSatSea" x1="0" y1="0" x2="96" y2="72" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#113858"/>
        <stop offset="55%" stop-color="#17526d"/>
        <stop offset="100%" stop-color="#0b2442"/>
      </linearGradient>
      <linearGradient id="mcArtSatLand" x1="12" y1="8" x2="72" y2="66" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#4e7d57"/>
        <stop offset="55%" stop-color="#31614c"/>
        <stop offset="100%" stop-color="#6d7c52"/>
      </linearGradient>
    </defs>
    <rect width="96" height="72" fill="url(#mcArtSatSea)"/>
    <path d="M0 0 L 66 0 C 56 14, 62 24, 48 34 C 34 44, 44 56, 28 72 L 0 72 Z" fill="url(#mcArtSatLand)"/>
    <path d="M58 0 C 50 14, 56 24, 44 34 C 32 44, 40 56, 24 72" stroke="#7dd0c4" stroke-width="2.4" opacity="0.45" fill="none"/>
    <path d="M8 14 C 22 12, 32 19, 44 15 M 4 30 C 16 26, 24 35, 34 32 M 6 50 C 14 48, 22 52, 26 58" stroke="#9ec48f" stroke-width="1.2" opacity="0.48" fill="none"/>
    <path d="M68 38 C 76 34, 86 38, 92 48 C 84 54, 72 52, 68 38 Z" fill="#3a6e54" stroke="#7dd0c4" stroke-width="1" stroke-opacity="0.45"/>
    <path d="M22 24 Q 52 10 78 44" stroke="#ffd885" stroke-width="1.9" stroke-linecap="round" fill="none"/>
    <circle cx="22" cy="24" r="2.2" fill="#ffe6a8"/>
    <circle cx="78" cy="44" r="2.2" fill="#5ce8b0"/>
  </svg>`,

  night: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="mcArtNgtBg" x1="0" y1="0" x2="96" y2="72" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#070e20"/>
        <stop offset="55%" stop-color="#0e1b38"/>
        <stop offset="100%" stop-color="#050a16"/>
      </linearGradient>
    </defs>
    <rect width="96" height="72" fill="url(#mcArtNgtBg)"/>
    <path d="M6 54 L 30 34 L 58 26 L 88 18 M 30 34 L 46 58 M 58 26 L 76 48 M 14 22 L 30 34" stroke="#f2b857" stroke-width="1.1" stroke-opacity="0.55"/>
    <circle cx="30" cy="34" r="9" fill="#f5b84c" opacity="0.16"/>
    <circle cx="30" cy="34" r="4.2" fill="#ffd982" opacity="0.45"/>
    <circle cx="30" cy="34" r="1.8" fill="#fff5d6"/>
    <circle cx="58" cy="26" r="7.5" fill="#f5b84c" opacity="0.14"/>
    <circle cx="58" cy="26" r="3.4" fill="#ffd479" opacity="0.48"/>
    <circle cx="58" cy="26" r="1.5" fill="#fff6db"/>
    <circle cx="76" cy="48" r="2.5" fill="#ffcf70" opacity="0.52"/>
    <circle cx="46" cy="58" r="1.8" fill="#ffdf94" opacity="0.72"/>
    <circle cx="14" cy="22" r="1.4" fill="#ffe6b0" opacity="0.75"/>
    <circle cx="82" cy="14" r="1.1" fill="#cfe6ff" opacity="0.88"/>
    <circle cx="18" cy="10" r="0.9" fill="#ffffff" opacity="0.82"/>
    <circle cx="68" cy="10" r="0.9" fill="#dcecff" opacity="0.76"/>
    <circle cx="88" cy="34" r="0.9" fill="#ffffff" opacity="0.7"/>
    <path d="M30 34 Q 46 10 58 26" stroke="#7bc8ff" stroke-width="1.6" stroke-linecap="round" fill="none" opacity="0.88"/>
  </svg>`,

  sentinel2: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="mcArtBotBg" x1="0" y1="0" x2="96" y2="72" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#e5f0e3"/>
        <stop offset="100%" stop-color="#cde0ce"/>
      </linearGradient>
    </defs>
    <rect width="96" height="72" fill="url(#mcArtBotBg)"/>
    <path d="M-4 54 C 18 40, 38 44, 56 30 C 72 18, 84 22, 100 12" stroke="#5b8a64" stroke-width="1.4" fill="none" opacity="0.75"/>
    <path d="M-4 64 C 22 50, 40 54, 62 38 C 78 26, 86 30, 100 22" stroke="#5b8a64" stroke-width="1.1" fill="none" opacity="0.52"/>
    <path d="M-4 32 C 16 24, 34 26, 52 14 C 66 4, 82 8, 98 0" stroke="#7ba682" stroke-width="1.1" fill="none" opacity="0.45"/>
    <ellipse cx="26" cy="28" rx="14" ry="8" fill="#8bb78c" opacity="0.34"/>
    <ellipse cx="72" cy="52" rx="16" ry="9" fill="#77a783" opacity="0.34"/>
    <path d="M16 58 C 30 48, 42 56, 56 44 C 68 34, 80 38, 92 26" stroke="#6aa6ba" stroke-width="3.2" stroke-linecap="round" fill="none" opacity="0.62"/>
    <circle cx="76" cy="18" r="7" stroke="#426b4b" stroke-width="1" opacity="0.55"/>
    <path d="M76 12 L 77.6 18 L 76 24 L 74.4 18 Z" fill="#426b4b" opacity="0.65"/>
  </svg>`,

  classic: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <rect width="96" height="72" fill="#d7e7f2"/>
    <path d="M0 10 C 20 8, 30 16, 44 12 C 58 8, 72 18, 86 14 L 96 24 L 96 60 C 78 56, 62 66, 46 60 C 28 54, 16 62, 0 54 Z" fill="#efe7d6" stroke="#b9a98e" stroke-width="1"/>
    <path d="M0 36 L 96 36 M 32 0 L 32 72 M 64 0 L 64 72" stroke="#7d9ab2" stroke-width="0.7" stroke-dasharray="3 2" opacity="0.55"/>
    <path d="M14 26 L 48 34 L 78 26" stroke="#c98540" stroke-width="1.5" fill="none"/>
    <circle cx="48" cy="34" r="2.4" fill="#9a6f45"/>
  </svg>`,

  offline: `<svg class="mc-layer-art-svg" viewBox="0 0 96 72" preserveAspectRatio="xMidYMid slice" fill="none" aria-hidden="true">
    <rect width="96" height="72" fill="#cddfe5"/>
    <circle cx="48" cy="36" r="26" fill="#e8e0cf" stroke="#8f836d" stroke-width="1.2"/>
    <path d="M26 30 C 34 24, 46 28, 54 22 C 62 16, 68 24, 70 34 C 60 40, 50 38, 42 48 C 34 44, 28 38, 26 30 Z" fill="#b7cca9"/>
    <ellipse cx="48" cy="36" rx="26" ry="10" stroke="#7c8f99" stroke-width="0.8" stroke-dasharray="2 2" fill="none"/>
    <ellipse cx="48" cy="36" rx="11" ry="26" stroke="#7c8f99" stroke-width="0.8" stroke-dasharray="2 2" fill="none"/>
  </svg>`,
});

let _svgIdSeq = 0;

export function getStyleThumbSvg(mode = "vector3d", idPrefix = "") {
  const clean = String(mode || "vector3d").trim().toLowerCase();
  const base = LAYER_STYLE_ART_SVG[clean] || LAYER_STYLE_ART_SVG.vector3d;
  const rawPfx = String(idPrefix || "").trim() || `s${++_svgIdSeq}`;
  const pfx = rawPfx.replace(/[^a-zA-Z0-9_-]/g, "");
  if (!pfx) return base;
  return base
    .replace(/\bid="([^"]+)"/g, (_, id) => `id="${id}_${pfx}"`)
    .replace(/url\(#([^)]+)\)/g, (_, id) => `url(#${id}_${pfx})`);
}

/** 严格平衡的 2×2 底图样式网格（告别别扭的 2-1-2 拉伸行！） */
export const LAYER_MODE_CARDS_2X2 = Object.freeze([
  { id: "vector3d", label: "3D 建筑", sub: "立体街区" },
  { id: "satellite", label: "卫星实景", sub: "高清影像" },
  { id: "night", label: "实景夜景", sub: "星海夜幕" },
  { id: "sentinel2", label: "无云 S2", sub: "自然地貌" },
]);

/** 次级辅助底图胶囊（与 2×2 卡片齐整排布） */
export const LAYER_SECONDARY_MODES = Object.freeze([
  { id: "classic", label: "经典政区", icon: "map" },
  { id: "offline", label: "离线自然地球", icon: "globe" },
]);

export const LAYER_THUMB_LABELS = Object.freeze({
  vector3d: "3D 建筑",
  satellite: "卫星实景",
  night: "实景夜景",
  sentinel2: "无云 S2",
  classic: "经典政区",
  offline: "离线地球",
});
