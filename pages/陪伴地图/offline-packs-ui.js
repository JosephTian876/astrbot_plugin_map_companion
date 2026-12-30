/**
 * 陪伴地图 · 四层离线地图包管理器 & 离线 3D 博物馆级地球引擎模块
 * ----------------------------------------------------------------------------
 * - 零外部 CDN、零直接浏览器存储读写（沙盒 iframe 100% 安全）、零个人设定。
 * - 管理：内置自然地球底图 / 全球矢量基础包 / 城市离线包（轻享城际版 vs 精细街景+3D建筑版）
 *   / 本地 .pmtiles v3 & .mbtiles 档案挂载与安全卸载。
 * - 负责离线 3D MapLibre 地球样式激活、Dashboard iframe 桥接瓦片解码（含自动 gzip 解压）
 *   与断网自动降级切换。
 */

import { store } from "./js/state-store.js";
import { apiClient } from "./js/api-client.js";
import { probeWebGLSupportCached } from "./js/webgl-probe.js";
import { createImeGuard } from "./js/ime-guard.js";
import { confirmDiscardUnsavedSettings } from "./js/settings-persistence.js";

const STYLE_ELEMENT_ID = "mc-offline-packs-style";
const POLL_INTERVAL_MS = 1600;

export const OFFLINE_DETAIL_TIERS = [
  {
    id: "city_light",
    title: "轻享城际版",
    zoom: "z0–z12",
    sizeHint: "约 5–12 MB",
    desc: "主干道、水系、绿地与中文地名，省空间秒下",
  },
  {
    id: "city_3d",
    title: "精细街景 + 3D 建筑版",
    zoom: "z0–z15",
    sizeHint: "约 20–50 MB",
    desc: "完整街区路网 + 3D 立体建筑轮廓与高度，离线俯仰漫游",
  },
];

function escHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatBytesCompact(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function decodeBase64Bytes(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

async function maybeGunzipBytes(bytes, forceGzip = false) {
  const isGzip = forceGzip || (bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b);
  if (!isGzip) return bytes.buffer;
  if (typeof DecompressionStream === "function") {
    try {
      const ds = new DecompressionStream("gzip");
      const stream = new Blob([bytes]).stream().pipeThrough(ds);
      return await new Response(stream).arrayBuffer();
    } catch (_) {
      return bytes.buffer;
    }
  }
  return bytes.buffer;
}

/**
 * Dashboard iframe `mcbridge://offline-*` 协议处理器（零外部依赖，支持离线矢量瓦片自动 gunzip）
 */
export async function handleOfflineBridgeProtocol(rawUrl, client = apiClient) {
  const url = String(rawUrl || "");
  if (url.startsWith("mcbridge://offline-glyphs/")) {
    return { data: new Uint8Array([0x0a, 0x00]).buffer };
  }
  const version = new URLSearchParams(url.split("?")[1] || "").get("v");
  const revision = version ? [version] : [];
  const demMatch = url.match(/^mcbridge:\/\/offline-dem\/(\d+)\/(\d+)\/(\d+)/i);
  if (demMatch) {
    const [, z, x, y] = demMatch;
    const res = await client.getOfflineDemBase64?.(z, x, y, ...revision);
    if (!res || res.empty || !res.base64) return { data: new ArrayBuffer(0) };
    return { data: decodeBase64Bytes(res.base64).buffer };
  }
  const m = url.match(/^mcbridge:\/\/offline-tiles\/([^/]+)\/(\d+)\/(\d+)\/(\d+)/i);
  if (!m) return null;
  const [, packId, z, x, y] = m;
  const res = await client.getOfflineTileBase64(decodeURIComponent(packId), z, x, y, ...revision);
  if (!res || res.empty || !res.base64) {
    return { data: new ArrayBuffer(0) };
  }
  const bytes = decodeBase64Bytes(res.base64);
  const buf = await maybeGunzipBytes(bytes, Boolean(res.is_gzip));
  return { data: buf };
}

/**
 * 客户端离线兜底样式生成器（当服务端样式暂不可达时，依然能用自然地球 GeoJSON 渲染 3D 球体）
 */
export function buildClientOfflineFallbackStyle(themeId = "dawn", geoData = null) {
  const clean = String(themeId || "dawn").trim().toLowerCase();
  const isDark = clean === "starlight_blueprint" || clean === "night" || clean === "walnut" || clean === "midnight_ink" || clean === "walnut_study";
  const isWalnut = clean === "walnut" || clean === "walnut_study";
  const isCourtyard = clean === "courtyard" || clean === "courtyard_sage" || clean === "moss_courtyard";
  const isContrast = clean === "contrast" || clean === "high_contrast";
  const ocean = isWalnut ? "#161411" : isDark ? "#0a162b" : isContrast ? "#dce8f5" : isCourtyard ? "#b9d3cf" : "#bdd3df";
  const land = isWalnut ? "#26221b" : isDark ? "#172b49" : isContrast ? "#f7f7f7" : isCourtyard ? "#e4ece1" : "#ede6d6";
  const border = isWalnut ? "#8a6c4a" : isDark ? "#4a79b3" : isContrast ? "#333333" : "#8a785f";
  const countries =
    geoData && geoData.type === "FeatureCollection"
      ? { type: "FeatureCollection", features: geoData.features || [] }
      : { type: "FeatureCollection", features: [] };

  return {
    version: 8,
    name: `MapCompanion Offline Globe · ${themeId}`,
    metadata: {
      mc_style_mode: "offline_globe",
      mc_offline: true,
      mc_max_zoom: 10.0,
      mc_has_3d_buildings: false,
      mc_has_terrain: false,
      mc_installed_packs: 0,
    },
    projection: { type: "globe" },
    sky: {
      "sky-color": isDark ? "#0e2242" : "#254976",
      "horizon-color": isDark ? "#3b6ba3" : "#a6cae3",
      "fog-color": isDark ? "#172b47" : "#dce8ef",
      "sky-horizon-blend": 0.45,
      "horizon-fog-blend": 0.55,
      "fog-ground-blend": 0.5,
      "atmosphere-blend": 0,
    },
    sources: {
      "ne-countries": { type: "geojson", data: countries },
    },
    layers: [
      { id: "offline-ocean-bg", type: "background", paint: { "background-color": ocean } },
      { id: "offline-countries-fill", type: "fill", source: "ne-countries", paint: { "fill-color": land, "fill-opacity": 0.98 } },
      { id: "offline-countries-border", type: "line", source: "ne-countries", paint: { "line-color": border, "line-width": 1.0 } },
    ],
  };
}

/**
 * 激活 100% 离线 3D 地球模式：
 * - 若浏览器支持 WebGL + MapLibre：直接加载「内置自然地球 + 已安装/挂载离线包（含 3D 建筑）」完整 3D 球体！
 * - 若无 WebGL：无缝回退至升级版 Canvas2D 自然地球仪（绝不白屏）。
 */
export async function activateOfflineGlobeMode(
  engine,
  { label = "离线 3D 地球", isFallback = false, silent = false } = {}
) {
  if (!engine || engine.renderTier === "text") return false;
  if (!isFallback) engine._offlineRecovery?.exitOfflineFallback?.();
  const request = engine._beginStyleChange?.();
  const { world_id, role_id } = engine.state?.world || {};
  const valid = () => engine.renderTier !== "text" && request === engine._styleRequest &&
    world_id === engine.state?.world?.world_id && role_id === engine.state?.world?.role_id &&
    (!isFallback || engine.state?.config?.offline_auto_fallback !== false);
  const canWebGL =
    typeof window !== "undefined" &&
    Boolean(window.maplibregl) &&
    probeWebGLSupportCached().webgl;

  if (!canWebGL) {
    engine._activateTier0Canvas?.(label, isFallback);
    return false;
  }

  const theme = engine.state?.config?.ui_theme || "muji_paper";
  let styleObj = null;
  try {
    styleObj = await apiClient.getOfflineStyle(theme);
  } catch (_) {
    styleObj = null;
  }
  if (!styleObj || typeof styleObj !== "object" || !styleObj.version) {
    let geo = engine.tier0?.geoData || null;
    if (!geo) {
      try {
        geo = await apiClient.getOfflineGeo();
      } catch (_) {
        geo = null;
      }
    }
    styleObj = buildClientOfflineFallbackStyle(theme, geo);
  }

  if (!valid()) return false;
  const meta = styleObj.metadata || {};
  const packCount = Number(meta.mc_installed_packs) || 0;
  const has3d = Boolean(meta.mc_has_3d_buildings);
  const targetMaxZoom = Number(meta.mc_max_zoom) || (packCount > 0 ? 18.5 : 10.0);
  const badgeText =
    packCount > 0
      ? `离线 3D 地球 · ${packCount} 个离线包${has3d ? " (3D 建筑)" : ""}`
      : isFallback
        ? label || "离线自然地球（断网自动切换）"
        : "离线自然地球（零下载可用）";

  engine._offlineStyle = styleObj;
  engine.tier0?.stop?.();
  engine._showSlot?.("slot-tier1-maplibre");
  engine.activeTier = "tier0_offline";
  engine.resolvedStyleMode = "offline_globe";
  engine._offlineGlobeActive = true;
  engine._updateBadge?.(badgeText, isFallback);

  if (engine.mlMap) {
    engine.currentTheme = theme;
    engine._appliedStyleKey = `${theme}|offline_globe|${packCount}`;
    engine.mlMap.setMaxZoom?.(targetMaxZoom);
    if ((engine.mlMap.getZoom?.() ?? 2) > targetMaxZoom) engine.mlMap.setZoom?.(targetMaxZoom);
    engine._safeSetStyle?.(styleObj);
    engine.mlMap.resize?.();
    engine._syncHud?.();
    return true;
  }

  // 尚未创建 MapLibre 实例时复用引擎初始化流程（传入预解析离线样式）
  try {
    const activation = engine._activateTier1MapLibre?.({ silent: true, presetStyleObj: styleObj });
    const styleRequest = engine._styleRequest;
    await activation;
    if (engine.renderTier === "text" || !engine.mlMap || styleRequest !== engine._styleRequest) return false;
    engine.activeTier = "tier0_offline";
    engine.resolvedStyleMode = "offline_globe";
    engine._offlineGlobeActive = true;
    engine._updateBadge?.(badgeText, isFallback);
    if (!silent && isFallback) {
      engine.callbacks?.onToast?.("已自动切换至离线 3D 自然地球", "warn");
    }
    return true;
  } catch (_) {
    if (engine.renderTier === "text" || engine._offlineStyle !== styleObj) return false;
    engine._offlineGlobeActive = false;
    engine._activateTier0Canvas?.(label, isFallback);
    return false;
  }
}

function injectOfflinePanelStyles() {
  if (typeof document === "undefined" || document.getElementById(STYLE_ELEMENT_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ELEMENT_ID;
  style.textContent = `
    .mc-op-card { display: flex; flex-direction: column; gap: 10px; min-width: 0; border-radius: var(--mc-r-panel); }
    .mc-op-head-right { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
    .mc-op-body { display: flex; flex-direction: column; gap: 12px; padding-top: 8px; border-top: 1px solid var(--mc-line, rgba(128,128,128,0.18)); min-width: 0; }
    .mc-op-body[hidden] { display: none !important; }
    .mc-op-strip {
      display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
      padding: 9px 11px; border-radius: var(--mc-r-subcard); min-width: 0; overflow-wrap: anywhere;
      background: var(--mc-surface-sunken, rgba(0,0,0,0.04)); font-size: 12px; color: var(--mc-text, inherit);
    }
    .mc-op-tier-tabs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
    .mc-op-tier-btn {
      text-align: left; padding: 9px 11px; border-radius: var(--mc-r-control); min-width: 0;
      border: 1.5px solid var(--mc-line-firm, rgba(128,128,128,0.28));
      background: var(--mc-surface, transparent); color: var(--mc-text, inherit);
      cursor: pointer; transition: border-color .15s, background .15s;
    }
    .mc-op-tier-btn.is-active {
      border-color: var(--mc-accent, #9a6f45);
      background: var(--mc-accent-quiet, rgba(154,111,69,0.12));
    }
    .mc-op-tier-btn strong { display: block; font-size: 13px; color: var(--mc-text-strong, inherit); }
    .mc-op-tier-btn span { display: block; font-size: 11px; color: var(--mc-text-soft, inherit); margin-top: 2px; }
    .mc-op-city-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(146px, 1fr)); gap: 8px; }
    .mc-op-city-card {
      display: flex; flex-direction: column; gap: 6px; padding: 9px 10px; min-width: 0; overflow-wrap: anywhere;
      border-radius: var(--mc-r-subcard); border: 1px solid var(--mc-line, rgba(128,128,128,0.2));
      background: var(--mc-surface, transparent);
    }
    .mc-op-city-top { display: flex; align-items: center; justify-content: space-between; gap: 4px; min-width: 0; }
    .mc-op-city-name { font-weight: 600; font-size: 13px; color: var(--mc-text-strong, inherit); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .mc-op-list { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
    .mc-op-item {
      display: flex; flex-direction: column; gap: 6px; padding: 9px 11px; min-width: 0; overflow-wrap: anywhere;
      border-radius: var(--mc-r-subcard); border: 1px solid var(--mc-line, rgba(128,128,128,0.22));
      background: var(--mc-surface, transparent);
    }
    .mc-op-item-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; min-width: 0; }
    .mc-op-item-meta { font-size: 11px; color: var(--mc-text-soft, inherit); display: flex; gap: 8px; flex-wrap: wrap; min-width: 0; }
    .mc-op-progress { height: 6px; border-radius: var(--mc-r-pill); background: var(--mc-surface-sunken, rgba(128,128,128,0.18)); overflow: hidden; }
    .mc-op-progress-fill { height: 100%; background: var(--mc-accent, #9a6f45); transition: width .25s ease; }
    .mc-op-inline-form { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; min-width: 0; }
    .mc-op-inline-form .mc-input { flex: 1 1 160px; min-width: 0; border-radius: var(--mc-r-control); }
    .mc-op-section-title { font-size: 12px; font-weight: 600; color: var(--mc-text-strong, inherit); margin-bottom: 4px; }
    .mc-op-status-msg { font-size: 12px; color: var(--mc-text-soft, inherit); min-height: 16px; overflow-wrap: anywhere; }
    .mc-op-status-msg.is-ok { color: var(--mc-ok, #3a7a4d); }
    .mc-op-status-msg.is-err { color: var(--mc-risk, #b8443a); }
    @media (max-width: 520px) {
      .mc-op-tier-tabs { grid-template-columns: 1fr; }
      .mc-op-city-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .mc-op-inline-form .mc-btn { width: 100%; }
    }
    @media (max-width: 420px) {
      .mc-op-strip { flex-direction: column; align-items: stretch; }
      .mc-op-strip .mc-btn { width: 100%; }
      .mc-op-city-grid { grid-template-columns: 1fr; }
    }
  `;
  document.head.appendChild(style);
}

/**
 * 离线地图包管理面板控制器（挂载于设置模态窗「真实地球地图模式」正下方）
 */
export class OfflinePacksUiController {
  constructor(app, containerEl = null) {
    this.app = app;
    this.container =
      containerEl || (typeof document !== "undefined" ? document.getElementById("settings-offline-packs-section") : null);
    this.expanded = false;
    this.selectedTier = "city_3d";
    this.statusData = null;
    this.searchResults = null;
    this._pollTimer = null;
    this._refreshInFlight = null;
    this._settings = Promise.resolve();
    this._pendingFields = new Map();
    this._failures = 0;
    this._activeJobIds = new Set();
    this._mounted = false;
  }

  mount() {
    if (!this.container || this._mounted) return;
    this._mounted = true;
    this._destroyed = false;
    injectOfflinePanelStyles();
    this._renderSkeleton();
    this._bindEvents();
    const modal = this.container.closest?.(".mc-modal-backdrop");
    if (modal) {
      this._observer = new MutationObserver(() => {
        if (!modal.classList.contains("is-open")) this.setExpanded(false);
      });
      this._observer.observe(modal, { attributes: true, attributeFilter: ["class"] });
    }
    this._unsubscribe = store.subscribe(() => {
      if (this._owner && store.target !== this._owner) {
        this.setExpanded(false);
        this.statusData = this.searchResults = this._owner = null;
        this._activeJobIds.clear();
        this._pendingFields.clear();
        this._dirDirty = false;
        this._packsKey = this._citiesKey = null;
        this._renderSkeleton();
        this._bindEvents();
      }
    });
  }

  _renderSkeleton() {
    this.container.classList.add("mc-op-card");
    this.container.innerHTML = `
      <div class="mc-fuse-head">
        <span>📦 离线地图包管理（断网可用 · 支持 3D 建筑）</span>
        <div class="mc-op-head-right">
          <span class="mc-badge" id="offline-packs-summary-badge">已内置自然地球</span>
          <button type="button" class="mc-btn mc-btn-sm" id="btn-toggle-offline-panel" aria-expanded="false">展开管理</button>
        </div>
      </div>
      <div class="mc-hint" id="offline-packs-brief-hint">
        零下载已内置全球自然地球矢量底图；可按需下载全球基础包、单城 3D 建筑包，或直接挂载本机离线地图档案。
      </div>
      <div class="mc-op-body" id="offline-packs-panel-body" hidden>
        <!-- 1. 内置自然地球状态与快速预览 -->
        <div class="mc-op-strip">
          <span id="offline-ne-status">✅ 已内置博物馆级自然地球矢量底图（零下载 · 断网可用）</span>
          <button type="button" class="mc-btn mc-btn-sm" id="btn-offline-refresh">刷新目录</button>
          <button type="button" class="mc-btn mc-btn-sm" id="btn-offline-preview-globe">🌐 立即预览离线 3D 地球</button>
        </div>

        <div role="status" class="mc-hint" id="offline-catalog-status"></div>
        <!-- 2. 存放目录配置 & 断网自动降级 -->
        <div>
          <div class="mc-op-section-title">💾 存放目录与占用空间（可设至 D 盘节省系统盘）</div>
          <div class="mc-op-inline-form">
            <input type="text" class="mc-input" id="offline-packs-dir-input" placeholder="留空使用默认目录，例如 D:\\OfflineMaps" autocomplete="off" />
            <button type="button" class="mc-btn mc-btn-sm" id="btn-offline-save-dir">保存目录</button>
          </div>
          <div class="mc-op-item-row" style="margin-top:6px;">
            <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12px;">
              <input type="checkbox" id="offline-auto-fallback-toggle" checked />
              <span>网络受阻时自动切换至离线 3D 地球</span>
            </label>
            <span class="mc-badge" id="offline-total-size-badge">已占用 0 B</span>
          </div>
        </div>

        <!-- 3. 城市离线包（推荐城市 + 搜索任意城市 + 两档清晰度） -->
        <div>
          <div class="mc-op-section-title">🏙️ 按城市下载离线包</div>
          <div class="mc-hint" id="offline-source-notice" role="status" hidden>
            尚未设置授权离线图源。可在插件设置中配置已获批量下载许可的图源，也可直接挂载本地地图包或预览内置地球。
          </div>
          <div class="mc-op-tier-tabs" id="offline-tier-selector" role="radiogroup" aria-label="城市离线包清晰度档位">
            ${OFFLINE_DETAIL_TIERS.map(
              (t) => `
              <button type="button" class="mc-op-tier-btn ${t.id === this.selectedTier ? "is-active" : ""}" data-offline-tier="${t.id}" aria-pressed="${t.id === this.selectedTier}">
                <strong>${escHtml(t.title)} · ${escHtml(t.zoom)}</strong>
                <span>${escHtml(t.sizeHint)} · ${escHtml(t.desc)}</span>
              </button>`
            ).join("")}
          </div>
          <div class="mc-op-inline-form" style="margin-top:8px;">
            <input type="text" class="mc-input" id="offline-city-search-input" placeholder="搜索任意城市（如：京都、上海、苏黎世、伦敦…）" autocomplete="off" />
            <button type="button" class="mc-btn mc-btn-sm" id="btn-offline-city-search">🔍 查找城市</button>
            <button type="button" class="mc-btn mc-btn-sm" id="btn-offline-dl-global">🌍 下载全球基础包 (z0–z5)</button>
          </div>
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-size:12px;margin-top:6px;">
            <input type="checkbox" id="offline-include-dem-toggle" checked />
            <span>同步缓存低分辨率 3D 地形高程 (z0–z10)</span>
          </label>
          <label class="mc-op-item-row">
            <input type="checkbox" id="offline-include-routes-toggle" />
            <span>仅下次城市包附带当前角色和世界的已缓存路线。包含个人地点，请谨慎分享。</span>
          </label>
          <div class="mc-op-city-grid" id="offline-recommended-cities" style="margin-top:8px;"></div>
        </div>

        <!-- 4. 进行中的下载任务 -->
        <div id="offline-jobs-wrap" hidden>
          <div class="mc-op-section-title">⏳ 后台下载进度</div>
          <div class="mc-op-list" id="offline-jobs-list"></div>
        </div>

        <!-- 5. 已安装与已挂载的离线包 -->
        <div>
          <div class="mc-op-section-title">🗂️ 已安装与外部挂载的离线地图包</div>
          <div class="mc-op-list" id="offline-installed-list">
            <div class="mc-hint">暂未下载额外城市包，当前使用内置自然地球矢量底图。</div>
          </div>
        </div>

        <!-- 6. 挂载本地 .pmtiles / .mbtiles 文件 -->
        <div>
          <div class="mc-op-section-title">📂 挂载本机离线地图档案（零复制直读）</div>
          <div class="mc-op-inline-form">
            <input type="text" class="mc-input" id="offline-mount-path-input" placeholder="输入本机离线地图文件的完整路径（如 D:\\Maps\\city-pack）" autocomplete="off" />
            <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-offline-mount-file">挂载本地文件</button>
          </div>
          <div class="mc-op-status-msg" id="offline-mount-status">挂载外部文件后仅按需分片读取，卸载时绝不删除您的本机源文件。</div>
        </div>
      </div>
    `;
  }

  setExpanded(flag = true) {
    this.expanded = Boolean(flag);
    if (!this.container) return;
    const body = this.container.querySelector("#offline-packs-panel-body");
    const btn = this.container.querySelector("#btn-toggle-offline-panel");
    if (!this.expanded) {
      this._refreshInFlight = this._cityRequest = null;
      this._syncPolling(false);
      this._refreshAgain = false;
      if (body?.contains?.(globalThis.document?.activeElement)) btn?.focus({ preventScroll: true });
      const include = this.container.querySelector("#offline-include-routes-toggle");
      if (include) include.checked = false;
    }
    if (body) body.hidden = !this.expanded;
    if (btn) {
      btn.textContent = this.expanded ? "收起面板" : "展开管理";
      btn.setAttribute?.("aria-expanded", String(this.expanded));
    }
    if (this.expanded) return this.refresh();
  }

  async previewOfflineGlobe() {
    if (!(await confirmDiscardUnsavedSettings(this.app, "预览离线地球"))) return false;
    this.app?.switchView?.("map");
    if (this.app?.isTextRenderTier?.()) await this.app.switchRenderTier("flat");
    const engine = this.app?.mapEngine;
    const ok = await activateOfflineGlobeMode(engine, { label: "离线 3D 地球", isFallback: false, silent: false });
    this.app?.ui?.closeModal?.("modal-settings");
    if (ok && engine?._offlineGlobeActive) {
      this.app?.ui?.toast?.("已切换至离线 3D 博物馆级地球视图");
    } else if (engine?.activeTier === "tier0_offline") {
      this.app?.ui?.toast?.("当前环境使用离线手绘 2D 地球视图（未启用 3D 渲染）", "warn");
    } else {
      this.app?.ui?.toast?.("暂无法切换至离线地球视图，请稍后重试。", "risk");
    }
    return ok;
  }

  _bindEvents() {
    const q = (id) => this.container.querySelector(`#${id}`);

    q("btn-toggle-offline-panel")?.addEventListener("click", () => {
      this.setExpanded(!this.expanded);
    });

    q("btn-offline-preview-globe")?.addEventListener("click", () => {
      this.previewOfflineGlobe();
    });

    const input = q("offline-packs-dir-input");
    input?.addEventListener("input", () => { this._dirDirty = true; });
    q("btn-offline-refresh")?.addEventListener("click", () => this.refresh());
    q("btn-offline-save-dir")?.addEventListener("click", () =>
      this._saveSetting("offline_packs_dir", input.value.trim()));
    q("offline-auto-fallback-toggle")?.addEventListener("change", event =>
      this._saveSetting("offline_auto_fallback", event.target.checked));

    this.container.querySelectorAll("[data-offline-tier]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tier = btn.getAttribute("data-offline-tier");
        if (!tier) return;
        this.selectedTier = tier;
        this.container.querySelectorAll("[data-offline-tier]").forEach((b) => {
          const active = b.getAttribute("data-offline-tier") === tier;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", String(active));
        });
      });
    });

    const runCitySearch = async () => {
      const request = this._cityRequest = {};
      const query = q("offline-city-search-input")?.value?.trim() || "";
      if (!query) {
        this.searchResults = null;
        this._renderCities();
        return;
      }
      try {
        const res = await apiClient.searchOfflineCities(query);
        let cities = Array.isArray(res?.cities) ? res.cities : [];
        if (!cities.length && typeof apiClient.geoSearch === "function") {
          try {
            const geoRes = await apiClient.geoSearch({ q: query, mode: "city", limit: 8 });
            const rawHits = Array.isArray(geoRes?.results) ? geoRes.results : Array.isArray(geoRes) ? geoRes : [];
            cities = rawHits
              .filter((h) => h && Number.isFinite(Number(h.lat)) && Number.isFinite(Number(h.lng)))
              .map((h, idx) => ({
                id: String(h.id || `geo_${idx + 1}`),
                name: String(h.name || h.city || query),
                en: String(h.en || ""),
                country: String(h.region || h.country || ""),
                lat: Number(h.lat),
                lng: Number(h.lng),
              }));
          } catch (_) {
            /* ignore optional live city fallback failure */
          }
        }
        if (request !== this._cityRequest || q("offline-city-search-input").value.trim() !== query) return;
        this.searchResults = cities;
        this._renderCities();
      } catch (err) {
        if (request === this._cityRequest) this.app?.ui?.toast?.(err.message || "城市查找失败", "risk");
      }
    };
    q("btn-offline-city-search")?.addEventListener("click", runCitySearch);
    const citySearchInput = q("offline-city-search-input");
    const citySearchIme = createImeGuard(citySearchInput);
    citySearchInput?.addEventListener("keydown", (e) => {
      if (citySearchIme.isGuarded(e)) return;
      if (e.key === "Enter") {
        e.preventDefault();
        runCitySearch();
      }
    });

    q("btn-offline-dl-global")?.addEventListener("click", async () => {
      try {
        const task = await apiClient.startOfflineDownload({ tier: "global_base", max_zoom: 5, include_cached_routes: false });
        this._track(task);
        this.app?.ui?.toast?.("已开始后台下载全球矢量基础包 (z0–z5)");
        await this.refresh();
      } catch (err) {
        this.app?.ui?.toast?.(err.message || "启动全球基础包下载失败", "risk");
      }
    });

    q("btn-offline-mount-file")?.addEventListener("click", async () => {
      const pathInput = q("offline-mount-path-input");
      const statusEl = q("offline-mount-status");
      const rawPath = pathInput?.value?.trim() || "";
      if (!rawPath) {
        if (statusEl) {
          statusEl.textContent = "请先填写本机离线地图文件的完整路径。";
          statusEl.className = "mc-op-status-msg is-err";
        }
        return;
      }
      try {
        const info = await apiClient.mountOfflinePack({ path: rawPath });
        if (pathInput) pathInput.value = "";
        if (statusEl) {
          statusEl.textContent = `✅ 已挂载「${info.name}」(${info.kind} · z${info.min_zoom}–z${info.max_zoom} · ${formatBytesCompact(info.size_bytes)})`;
          statusEl.className = "mc-op-status-msg is-ok";
        }
        this.app?.ui?.toast?.(`已成功挂载离线地图「${info.name}」`);
        await this.refresh();
        this._maybeReloadOfflineGlobe();
      } catch (err) {
        if (statusEl) {
          statusEl.textContent = `❌ ${err.message || "挂载失败"}`;
          statusEl.className = "mc-op-status-msg is-err";
        }
        this.app?.ui?.toast?.(err.message || "挂载本地离线地图失败", "risk");
      }
    });
  }

  _saveSetting(field, value) {
    const owner = store.target;
    const attempt = {};
    this._pendingFields.set(field, attempt);
    this._settings = this._settings.then(async () => {
      if (owner !== store.target) return;
      const current = () => owner === store.target && this._pendingFields.get(field) === attempt;
      try {
        const data = await apiClient.updateOfflineSettings({ [field]: value });
        if (owner !== store.target) return;
        if (field === "offline_auto_fallback") {
          if (data?.offline_auto_fallback !== value) throw new Error();
          this._confirmFallback(value);
        } else {
          if (typeof data?.storage_dir !== "string") throw new Error();
          const input = this.container.querySelector("#offline-packs-dir-input");
          if (current() && input.value.trim() === value) {
            this._dirDirty = false;
            input.value = data.storage_dir;
          }
        }
        if (current()) this.app?.ui?.toast?.("离线设置已保存。");
      } catch (_) {
        if (current()) this.app?.ui?.toast?.("未能保存离线设置，请检查权限或目录后重试。", "risk");
      } finally {
        if (current()) {
          this._pendingFields.delete(field);
          if (field === "offline_auto_fallback") {
            this.container.querySelector("#offline-auto-fallback-toggle").checked = store.state.config?.offline_auto_fallback !== false;
          }
          if (this.expanded) this.refresh();
        }
      }
    });
  }

  _confirmFallback(value) {
    if (typeof value === "boolean" && value !== store.state.config?.offline_auto_fallback) {
      store.set({ config: { ...store.state.config, offline_auto_fallback: value } }, "offline_fallback");
      if (!value) this.app?.mapEngine?._offlineRecovery?.exitOfflineFallback?.();
    }
  }

  _track(task) {
    if (!task?.job_id || !task.status) throw new Error("未收到下载任务编号，请刷新目录。");
    this._activeJobIds.add(task.job_id);
    this._renderJobs([task, ...(this.statusData?.active_jobs || []).filter(j => j.job_id !== task.job_id)]);
  }

  async refresh() {
    if (this._destroyed) return;
    const modal = this.container?.closest?.(".mc-modal-backdrop");
    if (modal && !modal.classList.contains("is-open")) return;
    if (this._refreshInFlight) {
      this._refreshAgain = this.expanded;
      return;
    }
    this._syncPolling(false);
    const owner = this._owner = store.target;
    const request = this._refreshInFlight = {};
    const active = () => request === this._refreshInFlight && owner === store.target;
    const status = this.container?.querySelector("#offline-catalog-status");
    const revision = this._settings;
    try {
      const data = await apiClient.getOfflinePacks({ role_id: owner.role_id, world_id: owner.world_id });
      if (!active() || this._refreshAgain || revision !== this._settings) return;
      if (!Array.isArray(data?.active_jobs) || !Array.isArray(data?.packs)) throw new Error();
      const completed = data.active_jobs.some(j => this._activeJobIds.has(j.job_id) && j.status === "completed");
      const tracked = new Set(this._activeJobIds);
      for (const job of data.active_jobs) {
        if (["completed", "cancelled", "failed"].includes(job.status)) tracked.delete(job.job_id);
        else tracked.add(job.job_id);
      }
      this._activeJobIds = tracked;
      this._failures = 0;
      if (status) status.textContent = [...tracked].some(id => !data.active_jobs.some(j => j.job_id === id))
        ? "部分任务状态待确认，稍后会自动刷新。" : "";
      this.statusData = data;
      this._renderStatus(data);
      if (completed) this._maybeReloadOfflineGlobe();
    } catch (_) {
      if (!active()) return;
      this._failures++;
      if (status) status.textContent = "暂时无法读取目录，保留上次确认的状态。可手动刷新或稍后重试。";
    } finally {
      if (active()) {
        this._refreshInFlight = null;
        if (this._refreshAgain && this.expanded) {
          this._refreshAgain = false;
          void this.refresh();
        } else this._syncPolling(this._activeJobIds.size || this._failures);
      }
    }
  }

  _syncPolling(shouldPoll) {
    clearTimeout(this._pollTimer);
    this._pollTimer = null;
    if (shouldPoll && this.expanded) {
      const delay = Math.min(30000, POLL_INTERVAL_MS * 2 ** this._failures);
      this._pollTimer = setTimeout(() => this.refresh(), delay);
    }
  }

  _maybeReloadOfflineGlobe() {
    if (this.app?.mapEngine?._offlineGlobeActive) {
      activateOfflineGlobeMode(this.app.mapEngine, { label: "离线 3D 地球", isFallback: false, silent: true }).catch(() => {});
    }
  }

  _renderStatus(data) {
    const q = (id) => this.container.querySelector(`#${id}`);
    const packs = Array.isArray(data.packs) ? data.packs : [];
    const jobs = Array.isArray(data.active_jobs) ? data.active_jobs : [];
    const totalBytes = Number(data.total_bytes) || 0;
    const ne = data.natural_earth || {};

    const summary = q("offline-packs-summary-badge");
    if (summary) {
      summary.textContent =
        packs.length > 0
          ? `${packs.length} 个扩展包 · ${formatBytesCompact(totalBytes)}`
          : "已内置自然地球";
    }
    const neEl = q("offline-ne-status");
    if (neEl) {
      const kb = ne.size_bytes ? `${Math.round(ne.size_bytes / 1024)} KB` : "已内置";
      neEl.textContent = `✅ 内置自然地球矢量底图（${ne.country_count || 177} 国界 · ${ne.city_count || 100} 城市 · ${kb} · 断网可用）`;
    }
    const dirInput = q("offline-packs-dir-input");
    if (dirInput && !this._dirDirty && document.activeElement !== dirInput) {
      dirInput.value = data.storage_dir || "";
    }
    const fbToggle = q("offline-auto-fallback-toggle");
    if (fbToggle && !this._pendingFields.has("offline_auto_fallback")) {
      this._confirmFallback(data.offline_auto_fallback);
      fbToggle.checked = store.state.config?.offline_auto_fallback !== false;
    }
    const routes = q("offline-include-routes-toggle");
    if (routes) {
      const { scope, role_id, world_id } = store.target;
      routes.disabled = scope !== "private" || !role_id || !world_id;
      if (routes.disabled) routes.checked = false;
    }

    const sizeBadge = q("offline-total-size-badge");
    if (sizeBadge) {
      const extra = Number(data.mounted_bytes) > 0 ? ` + 外部 ${formatBytesCompact(data.mounted_bytes)}` : "";
      sizeBadge.textContent = `托管占用 ${formatBytesCompact(totalBytes)}${extra}`;
    }

    const needsSource = data.download_configured === false;
    const notice = q("offline-source-notice");
    if (notice) notice.hidden = !needsSource;
    const globalPack = q("btn-offline-dl-global");
    if (globalPack) globalPack.disabled = needsSource;
    const citiesKey = JSON.stringify([needsSource, data.recommended_cities || []]);
    if (citiesKey !== this._citiesKey) this._renderCities();
    this._citiesKey = citiesKey;
    this._renderJobs(jobs);
    const packsKey = JSON.stringify(packs);
    if (packsKey !== this._packsKey) this._renderInstalledPacks(packs);
    this._packsKey = packsKey;
  }

  _renderCities() {
    const host = this.container.querySelector("#offline-recommended-cities");
    if (!host) return;
    const list =
      this.searchResults !== null
        ? this.searchResults
        : Array.isArray(this.statusData?.recommended_cities)
          ? this.statusData.recommended_cities.slice(0, 8)
          : [];
    if (!list.length) {
      host.innerHTML = `<div class="mc-hint">未找到匹配城市，可尝试输入中文或英文城市名。</div>`;
      return;
    }
    host.innerHTML = list
      .map(
        (c) => `
        <div class="mc-op-city-card">
          <div class="mc-op-city-top">
            <span class="mc-op-city-name">${escHtml(c.name)}</span>
            ${c.badge ? `<span class="mc-badge">${escHtml(c.badge)}</span>` : ""}
          </div>
          <div class="mc-hint" style="font-size:11px;">${escHtml(c.country || c.en || "")}</div>
          <button type="button" class="mc-btn mc-btn-sm" data-dl-city-id="${escHtml(c.id)}" data-dl-city-name="${escHtml(c.name)}" data-dl-lat="${escHtml(c.lat)}" data-dl-lng="${escHtml(c.lng)}">
            ⬇ 下载离线包
          </button>
        </div>`
      )
      .join("");

    host.querySelectorAll("[data-dl-city-id]").forEach((btn) => {
      btn.disabled = this.statusData?.download_configured === false;
      btn.addEventListener("click", async () => {
        const cityName = btn.getAttribute("data-dl-city-name") || "";
        const cityId = btn.getAttribute("data-dl-city-id") || "";
        const lat = Number(btn.getAttribute("data-dl-lat"));
        const lng = Number(btn.getAttribute("data-dl-lng"));
        try {
          const includeDem = Boolean(this.container.querySelector("#offline-include-dem-toggle")?.checked);
          const owner = store.target;
          const routes = this.container.querySelector("#offline-include-routes-toggle");
          const include = Boolean(routes?.checked && !routes.disabled && owner.scope === "private" && owner.world_id && owner.role_id);
          if (routes) routes.checked = false;
          const task = await apiClient.startOfflineDownload({
            tier: this.selectedTier,
            city_id: cityId,
            city_name: cityName,
            lat,
            lng,
            include_dem: includeDem,
            include_cached_routes: include,
            ...(include ? { role_id: owner.role_id, world_id: owner.world_id } : {}),
          });
          if (owner !== store.target) return;
          this._track(task);
          const label = this.selectedTier === "city_3d" ? "精细街景 + 3D 建筑版" : "轻享城际版";
          this.app?.ui?.toast?.(`已开始后台下载「${cityName} · ${label}」`);
          await this.refresh();
        } catch (err) {
          this.app?.ui?.toast?.(err.message || "启动城市离线包下载失败", "risk");
        }
      });
    });
  }

  _renderJobs(jobs) {
    const wrap = this.container.querySelector("#offline-jobs-wrap");
    const listEl = this.container.querySelector("#offline-jobs-list");
    if (!wrap || !listEl) return;
    const visible = jobs.filter((j) => j.status === "queued" || j.status === "running" || j.status === "failed");
    wrap.hidden = visible.length === 0;
    if (!visible.length) return;

    listEl.innerHTML = visible
      .map((j) => {
        const pct = Math.max(0, Math.min(100, Number(j.percent) || 0));
        const active = j.status === "queued" || j.status === "running";
        return `
          <div class="mc-op-item">
            <div class="mc-op-item-row">
              <strong>${escHtml(j.name || j.pack_id)}</strong>
              <span class="mc-badge">${active ? `${pct.toFixed(1)}%` : j.status === "failed" ? "失败" : j.status}</span>
            </div>
            <div class="mc-op-progress"><div class="mc-op-progress-fill" style="width:${pct}%"></div></div>
            <div class="mc-op-item-row">
              <div class="mc-op-item-meta">
                <span>瓦片 ${escHtml(j.tiles_done || 0)} / ${escHtml(j.tiles_total || 0)}</span>
                <span>已下载 ${formatBytesCompact(j.bytes_downloaded || 0)}</span>
                ${j.error ? `<span style="color:var(--mc-risk)">${escHtml(j.error)}</span>` : ""}
              </div>
              ${
                active
                  ? `<button type="button" class="mc-btn mc-btn-sm" data-cancel-job="${escHtml(j.job_id)}">⏹ 取消下载</button>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("");

    listEl.querySelectorAll("[data-cancel-job]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const jobId = btn.getAttribute("data-cancel-job");
        try {
          await apiClient.cancelOfflineDownload({ job_id: jobId });
          this.app?.ui?.toast?.("已取消该离线包下载任务");
          await this.refresh();
        } catch (err) {
          this.app?.ui?.toast?.(err.message || "取消下载失败", "risk");
        }
      });
    });
  }

  _renderInstalledPacks(packs) {
    const listEl = this.container.querySelector("#offline-installed-list");
    if (!listEl) return;
    if (!packs.length) {
      listEl.innerHTML = `<div class="mc-hint">暂未下载额外城市包，断网时将自动渲染内置自然地球矢量底图。</div>`;
      return;
    }

    listEl.innerHTML = packs
      .map((p) => {
        const isExt = Boolean(p.external);
        const delLabel = isExt ? "⏏️ 卸载（保留源文件）" : "🗑️ 删除";
        return `
          <div class="mc-op-item">
            <div class="mc-op-item-row">
              <strong>${escHtml(p.name || p.pack_id)}</strong>
              <div class="mc-op-head-right">
                <span class="mc-badge">离线地图包</span>
                ${p.has_3d_buildings ? `<span class="mc-badge mc-badge-ok">3D 建筑</span>` : ""}
                ${p.has_dem ? `<span class="mc-badge mc-badge-ok">3D 地形 DEM</span>` : ""}
                ${isExt ? `<span class="mc-badge">外部挂载</span>` : ""}
              </div>
            </div>
            <div class="mc-op-item-row">
              <div class="mc-op-item-meta">
                <span>缩放 z${escHtml(p.min_zoom ?? 0)}–z${escHtml(p.max_zoom ?? 14)}</span>
                <span>大小 ${formatBytesCompact(p.size_bytes || 0)}</span>
                ${p.tile_count ? `<span>瓦片 ${escHtml(p.tile_count)}</span>` : ""}
              </div>
              <div class="mc-op-head-right">
                ${
                  Array.isArray(p.center) && p.center.length >= 2
                    ? `<button type="button" class="mc-btn mc-btn-sm" data-fly-pack-lng="${escHtml(p.center[0])}" data-fly-pack-lat="${escHtml(p.center[1])}" data-fly-pack-z="${escHtml(Math.min(14.5, Math.max(11, Number(p.max_zoom) || 12)))}">📍 查看</button>`
                    : ""
                }
                ${p.cached_route_count > 0 ? '<span class="mc-badge">含个人路线</span>' : ""}
                ${p.can_copy_without_routes && p.content_version && store.target.scope === "private"
                  ? '<button type="button" class="mc-btn mc-btn-sm" data-copy-pack="' + escHtml(p.pack_id) + '">创建不含路线的副本</button>' : ""}
                <button type="button" class="mc-btn mc-btn-sm" data-delete-pack="${escHtml(p.pack_id)}">${delLabel}</button>
              </div>
            </div>
          </div>`;
      })
      .join("");

    listEl.querySelectorAll("[data-fly-pack-lat]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!(await confirmDiscardUnsavedSettings(this.app, "查看离线地图包"))) return;
        const lat = Number(btn.getAttribute("data-fly-pack-lat"));
        const lng = Number(btn.getAttribute("data-fly-pack-lng"));
        const z = Number(btn.getAttribute("data-fly-pack-z")) || 13;
        await activateOfflineGlobeMode(this.app?.mapEngine, { label: "离线 3D 地球", isFallback: false, silent: true });
        this.app?.mapEngine?.flyTo?.(lat, lng, z);
        this.app?.ui?.closeModal?.("modal-settings");
      });
    });

    const owner = store.target;
    listEl.querySelectorAll("[data-copy-pack]").forEach(btn => {
      btn.addEventListener("click", async () => {
        const pack = packs.find(p => p.pack_id === btn.dataset.copyPack);
        if (!pack?.content_version || !btn.isConnected || owner !== store.target || owner.scope !== "private") return;
        btn.disabled = true;
        try {
          const result = await apiClient.copyOfflinePackWithoutRoutes(pack);
          if (owner !== store.target) return;
          if (!result?.pack_id || result.pack_id === pack.pack_id || result.source_pack_id !== pack.pack_id ||
              result.cached_route_count !== 0) throw new Error();
          this.app?.ui?.toast?.("已创建不含路线的副本，原件已保留。");
        } catch (err) {
          if (owner === store.target) this.app?.ui?.toast?.(err?.status === 409 ?
            "原包已变更，请在更新后的目录中重新选择。" : "未确认创建副本，请检查目录后重试。", "warn");
        } finally {
          btn.disabled = false;
          if (owner === store.target && this.expanded) this.refresh();
        }
      });
    });

    listEl.querySelectorAll("[data-delete-pack]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.getAttribute("data-delete-pack");
        try {
          const res = await apiClient.deleteOfflinePack(pid);
          this.app?.ui?.toast?.(res?.message || "操作已完成");
          await this.refresh();
          this._maybeReloadOfflineGlobe();
        } catch (err) {
          this.app?.ui?.toast?.(err.message || "删除或卸载失败", "risk");
        }
      });
    });
  }

  destroy() {
    this._mounted = false;
    this._destroyed = true;
    this._observer?.disconnect();
    this._unsubscribe?.();
    this.setExpanded(false);
  }
}
