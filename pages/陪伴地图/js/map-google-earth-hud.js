/**
 * 陪伴地图 · Google Earth Web 旗舰交互 HUD v2
 * ----------------------------------------------------------------------------
 * - 全球搜索栏（近期搜索 + 底部「🎲 手气不错」）+ 维基百科知识卡片（氛围虚化图框 + 灯箱 + 360° 街景直达）
 * - 沉浸大图 / 真全屏 / 独立全屏页 + 实时太阳光照微胶囊
 * - 左下角缩略图层卡 + 4 档细节预设（简洁/探索/全部/自定义）+ NASA 云层降水 / EOX 无云卫星 / 金色经纬网格
 * - 右下角多模态指南针（拖拽旋转/单击俯仰方向滑块/双击回正北）、Pegman 360° 街景、360° 环绕巡航、测距面积+海拔剖面 SVG
 * - 底部遥测条：实时瓦片流加载环形进度（0%–100%）、可点击公/英制比例尺、相机高度、实时海拔、可点击 DMS/十进制坐标
 * - 100% 通过 safeStorage* 访问持久化状态（沙盒 iframe 零 SecurityError）。
 */

import { safeStorageGet, safeStorageSet } from "./state-store.js";
import { bindCompassDialInteraction } from "./map-controls-3d.js";
import { buildElevationProfileSvg, computeCompassPopoverPosition, computeScaleBarByUnit, DETAIL_PRESET_CONFIGS, formatAltitudeByUnit, formatAreaByUnit, formatCoordByMode, formatDistanceByUnit, formatElevationByUnit, openShortcutsModal } from "./map-earth-tools.js";
export { computeCompassPopoverPosition };
import { openPhotoLightbox } from "./map-streetview-modal.js";
import { canUseNativeFullscreen, copyTextSafe, openStandaloneFullscreen } from "./standalone-fullscreen.js";
import { getStyleThumbSvg, LAYER_MODE_CARDS_2X2, LAYER_SECONDARY_MODES, LAYER_THUMB_LABELS } from "./layer-popover-art.js";
import { ROUTE_LINE_MODES, ROUTE_LINE_MODE_META } from "./map-3d-arcs-layer.js";
import { mountInteractiveElevationProfile } from "./map-elevation-replay.js";
import { escIconText, mcIcon, mcIconLabel } from "./mc-icons.js";
import { isImeComposingEvent } from "./global-search.js";
import { createImeGuard, isImeEventGuarded } from "./ime-guard.js";
import { closeUserGpsReconnectPopover } from "./map-marker-reconciler.js";
import { createSearchHelpButton, openSearchGuideModal } from "./search-guide-modal.js";
import { attachKnowledgeCardSynergyActions } from "./map-synergy-hud.js";

const EXPANDED_KEY = "mc_ge_expanded_v1";
const RECENT_SEARCH_KEY = "mc_ge_recent_searches_v1";
const COORD_FMT_KEY = "mc_ge_coord_fmt_v1";
const UNIT_SYS_KEY = "mc_ge_unit_sys_v1";

const KIND_ICONS = {
  mountain: "mountain", ocean: "globe", park: "leaf", concert_hall: "building",
  cafe: "pin", bookstore: "book", airport: "plane", station: "footprints",
  home: "home", coordinate: "compass", landmark: "building",
};

// ==================== 1. 兼容旧导出：纯数学遥测、DMS 坐标、比例尺与测距计算 ====================

export function formatDmsCoord(lat, lng) {
  return formatCoordByMode(lat, lng, "dms");
}

function clampLat(lat) {
  return Math.max(-85, Math.min(85, Number.isFinite(lat) ? lat : 0));
}

export function computeCameraAltitudeMeters(zoom, lat = 0, viewportHeightPx = 720, fovDeg = 36.87) {
  const z = Number.isFinite(zoom) ? zoom : 2;
  const cosLat = Math.max(0.08, Math.cos((clampLat(lat) * Math.PI) / 180));
  const metersPerPx = (78271.51696 * cosLat) / Math.pow(2, z);
  const halfHeightM = metersPerPx * Math.max(200, viewportHeightPx) * 0.5;
  const tanHalfFov = Math.tan(((fovDeg * 0.5) * Math.PI) / 180);
  return Math.max(15, Math.round(halfHeightM / Math.max(0.1, tanHalfFov)));
}

export function formatCameraAltitudeZh(meters) {
  return formatAltitudeByUnit(meters, "metric");
}

export function formatDistanceZh(km) {
  return formatDistanceByUnit(km, "metric");
}

export function computeScaleBarSpec(zoom, lat = 0, maxWidthPx = 108) {
  return computeScaleBarByUnit(zoom, lat, maxWidthPx, "metric");
}

export function parseClientCoordinateQuery(raw) {
  const text = String(raw || "").trim();
  if (!text) return null;
  const dmsRe = /^\s*(\d{1,2})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″"秒]?\s*([NnSs])\s*[,，;\s]+\s*(\d{1,3})\s*[°度]\s*(\d{1,2})\s*[′'分]\s*(\d{1,2}(?:\.\d+)?)\s*[″"秒]?\s*([EeWw])\s*$/;
  const decRe = /^\s*([+-]?\d{1,2}(?:\.\d+)?)\s*°?\s*([NnSs])?\s*[,，;\s]+\s*([+-]?\d{1,3}(?:\.\d+)?)\s*°?\s*([EeWw])?\s*$/;
  let lat, lng;
  const md = text.match(dmsRe);
  if (md) {
    lat = Number(md[1]) + Number(md[2]) / 60 + Number(md[3]) / 3600;
    lng = Number(md[5]) + Number(md[6]) / 60 + Number(md[7]) / 3600;
    if (md[4].toUpperCase() === "S") lat = -lat;
    if (md[8].toUpperCase() === "W") lng = -lng;
  } else {
    const m = text.match(decRe);
    if (!m) return null;
    lat = Number(m[1]); lng = Number(m[3]);
    if (m[2]?.toUpperCase() === "S") lat = -Math.abs(lat);
    if (m[2]?.toUpperCase() === "N") lat = Math.abs(lat);
    if (m[4]?.toUpperCase() === "W") lng = -Math.abs(lng);
    if (m[4]?.toUpperCase() === "E") lng = Math.abs(lng);
  }
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return {
    source: "coordinates",
    name: `坐标 ${formatDmsCoord(lat, lng)}`,
    city: "经纬度直达",
    region: "全球坐标",
    kind: "coordinate",
    lat: Number(lat.toFixed(6)),
    lng: Number(lng.toFixed(6)),
  };
}

export function computeGeodesicPathDistanceKm(points = [], haversineFn = null) {
  if (!Array.isArray(points) || points.length < 2) return 0;
  const dist = typeof haversineFn === "function"
    ? haversineFn
    : (lat1, lng1, lat2, lng2) => {
        const r = Math.PI / 180;
        const dLat = (lat2 - lat1) * r, dLng = (lng2 - lng1) * r;
        const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dLng / 2) ** 2;
        return 6371.0 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
      };
  let total = 0;
  for (let i = 1; i < points.length; i += 1) total += dist(points[i - 1].lat, points[i - 1].lng, points[i].lat, points[i].lng);
  return total;
}

function readRecentSearches() {
  try {
    const parsed = JSON.parse(safeStorageGet(RECENT_SEARCH_KEY) || "[]");
    return Array.isArray(parsed) ? parsed.filter((x) => x && x.name && Number.isFinite(Number(x.lat))).slice(0, 5) : [];
  } catch (_) { return []; }
}

function saveRecentSearch(item) {
  if (!item?.name || !Number.isFinite(Number(item.lat)) || !Number.isFinite(Number(item.lng))) return;
  const next = [
    { name: item.name, city: item.city || "", region: item.region || "", kind: item.kind || "landmark", lat: Number(item.lat), lng: Number(item.lng) },
    ...readRecentSearches().filter((x) => x.name !== item.name),
  ].slice(0, 5);
  safeStorageSet(RECENT_SEARCH_KEY, JSON.stringify(next));
}

// ==================== 2. Google Earth Web 旗舰交互 HUD v2 挂载器 ====================

export function attachGoogleEarthHud(map, worldLayer, callbacks = {}) {
  const noop = {
    syncHudState() {}, updateSolarBadge() {}, updateTelemetry() {},
    showKnowledgeCard() {}, updateKnowledgeCardWiki() {}, updateMeasureState() {},
    updateMeasureCursorPill() {}, updateStreamProgress() {}, toggleBaseMapPopover() {},
    setExpanded() {}, destroy() {},
  };
  if (!map || !worldLayer || typeof document === "undefined") return noop;

  const cleanups = [];
  const nodes = [];
  worldLayer.classList.add("has-ge-hud");

  let coordFormat = safeStorageGet(COORD_FMT_KEY) === "decimal" ? "decimal" : "dms";
  let unitSystem = safeStorageGet(UNIT_SYS_KEY) === "imperial" ? "imperial" : "metric";

  const mk = (tag, cls, text = "") => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  };
  const mkIco = (tag, cls, icon, text = "") => {
    const el = mk(tag, cls);
    el.innerHTML = text ? mcIconLabel(icon, text) : mcIcon(icon);
    return el;
  };
  const on = (el, ev, fn, opts) => {
    el.addEventListener(ev, fn, opts);
    cleanups.push(() => el.removeEventListener(ev, fn, opts));
  };

  // ---------- A. 左上角：全局搜索栏（近期搜索 + 手气不错）+ 维基百科知识卡片 ----------
  const searchShell = mk("div", "mc-ge-search-shell");
  searchShell.id = "ge-search-shell";

  const searchBar = mk("div", "mc-ge-search-bar");
  const searchIcon = mkIco("span", "mc-ge-search-icon", "search");
  searchIcon.setAttribute("aria-hidden", "true");
  const searchInput = document.createElement("input");
  searchInput.type = "search"; searchInput.className = "mc-ge-search-input"; searchInput.id = "ge-search-input";
  const syncSearchPlaceholder = () => {
    const compact = typeof window !== "undefined" && Number(window.innerWidth) > 0 && Number(window.innerWidth) <= 480;
    searchInput.placeholder = compact ? "搜索地点、城市或山脉" : "搜索地球任意地点、山脉、城市或经纬度…";
  };
  syncSearchPlaceholder();
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") on(window, "resize", syncSearchPlaceholder, { passive: true });
  searchInput.autocomplete = "off"; searchInput.setAttribute("aria-label", "搜索地球任意地点");

  const clearSearchBtn = mk("button", "mc-ge-search-clear", "✕");
  clearSearchBtn.type = "button"; clearSearchBtn.hidden = true; clearSearchBtn.setAttribute("aria-label", "清空搜索");
  const helpSearchBtn = createSearchHelpButton({ id: "btn-ge-search-help", label: "? 使用说明", context: "earth_search", className: "mc-ge-search-help" });
  searchBar.append(searchIcon, searchInput, clearSearchBtn, ...(helpSearchBtn ? [helpSearchBtn] : []));

  const dropdown = mk("div", "mc-ge-search-dropdown");
  dropdown.id = "ge-search-dropdown"; dropdown.hidden = true;

  const knowledgeCard = mk("div", "mc-ge-knowledge-card");
  knowledgeCard.id = "ge-knowledge-card"; knowledgeCard.hidden = true;

  searchShell.append(searchBar, dropdown, knowledgeCard);
  worldLayer.appendChild(searchShell);
  nodes.push(searchShell);

  let searchTimer = null, lastSearchToken = 0, lastResults = [];
  let activeCardItem = null;

  const appendLuckyFooter = () => {
    const luckyBtn = mk("button", "mc-ge-search-lucky");
    luckyBtn.type = "button"; luckyBtn.id = "btn-ge-dropdown-lucky";
    luckyBtn.append(
      mkIco("span", "mc-ge-search-item-ico", "dice"),
      mk("span", "mc-ge-search-lucky-text", "手气不错 · 随机飞往世界奇观"),
    );
    on(luckyBtn, "click", () => { dropdown.hidden = true; callbacks.onFeelingLucky?.(); });
    dropdown.appendChild(luckyBtn);
  };

  const renderDropdown = (items = [], { heading = "" } = {}) => {
    lastResults = items;
    dropdown.innerHTML = "";
    if (heading && items.length) dropdown.appendChild(mk("div", "mc-ge-search-group-hdr", heading));
    for (const item of items.slice(0, 7)) {
      const row = mk("button", "mc-ge-search-item");
      row.type = "button";
      const icon = mkIco("span", "mc-ge-search-item-ico", KIND_ICONS[item.kind] || "pin");
      const meta = mk("span", "mc-ge-search-item-meta");
      const title = mk("strong", "mc-ge-search-item-title", item.name || "未知地点");
      const subParts = [item.city, item.region].filter(Boolean);
      const sub = mk("span", "mc-ge-search-item-sub", subParts.join(" · ") || "全球坐标");
      meta.append(title, sub);
      row.append(icon, meta);
      if (Number.isFinite(item.distance_km)) {
        row.appendChild(mk("span", "mc-ge-search-item-dist", formatDistanceByUnit(item.distance_km, unitSystem)));
      }
      on(row, "click", () => {
        dropdown.hidden = true;
        searchInput.value = item.name || "";
        clearSearchBtn.hidden = !searchInput.value;
        saveRecentSearch(item);
        callbacks.onSelectSearchResult?.(item);
      });
      dropdown.appendChild(row);
    }
    appendLuckyFooter();
    dropdown.hidden = false;
  };

  const runSearch = async (rawQuery) => {
    const q = String(rawQuery || "").trim();
    clearSearchBtn.hidden = !q;
    if (!q) { renderDropdown(readRecentSearches(), { heading: "近期搜索" }); return; }
    const token = ++lastSearchToken;
    const coordHit = parseClientCoordinateQuery(q);
    const localHits = typeof callbacks.onLocalSearch === "function" ? (callbacks.onLocalSearch(q) || []) : [];
    const immediate = coordHit ? [coordHit, ...localHits] : localHits;
    if (immediate.length) renderDropdown(immediate, { heading: localHits.length ? "精选地标 · 正在补充在线检索…" : "" });
    if (typeof callbacks.onSearchQuery !== "function") return;
    try {
      const items = await callbacks.onSearchQuery(q, (partial) => {
        if (token !== lastSearchToken || !Array.isArray(partial) || !partial.length) return;
        renderDropdown(coordHit ? [coordHit, ...partial] : partial, { heading: "精选地标 · 正在补充在线检索…" });
      });
      if (token !== lastSearchToken) return;
      const merged = coordHit && !items.some((x) => x.source === "coordinates") ? [coordHit, ...items] : items;
      renderDropdown(merged);
    } catch (_) {
      if (immediate.length && token === lastSearchToken) renderDropdown(immediate);
    }
  };

  const searchImeGuard = createImeGuard(searchInput);
  on(searchInput, "compositionend", () => {
    const val = searchInput.value;
    clearSearchBtn.hidden = !val;
    if (val.trim()) { clearTimeout(searchTimer); searchTimer = setTimeout(() => runSearch(val), 180); }
  });
  on(searchInput, "focus", () => {
    if (!searchInput.value.trim()) renderDropdown(readRecentSearches(), { heading: "近期搜索" });
  });
  on(searchInput, "input", (ev) => {
    if (searchImeGuard.isComposing() || ev?.isComposing || ev?.keyCode === 229) return;
    clearTimeout(searchTimer);
    const val = searchInput.value;
    const q = val.trim();
    clearSearchBtn.hidden = !val;
    if (!q) { renderDropdown(readRecentSearches(), { heading: "近期搜索" }); return; }
    // Optimistically render local World Wonders in <50ms without waiting for remote searchPoi
    const localHits = typeof callbacks.onLocalSearch === "function" ? (callbacks.onLocalSearch(q) || []) : [];
    if (localHits.length) renderDropdown(localHits, { heading: "精选地标 · 秒速直达" });
    searchTimer = setTimeout(() => runSearch(val), 220);
  });
  on(searchInput, "keydown", (ev) => {
    if (searchImeGuard.isGuarded(ev) || isImeComposingEvent(ev, false)) return;
    if (ev.key === "Enter") {
      ev.preventDefault();
      if (!dropdown.hidden && lastResults.length) {
        dropdown.hidden = true;
        saveRecentSearch(lastResults[0]);
        callbacks.onSelectSearchResult?.(lastResults[0]);
      } else {
        runSearch(searchInput.value);
      }
    } else if (ev.key === "Escape") {
      dropdown.hidden = true; searchInput.blur();
    }
  });
  on(clearSearchBtn, "click", () => {
    searchInput.value = ""; clearSearchBtn.hidden = true;
    dropdown.hidden = true; knowledgeCard.hidden = true;
    callbacks.onClearSearchPin?.();
  });
  on(document, "click", (ev) => {
    if (!searchShell.contains(ev.target)) dropdown.hidden = true;
  });

  let wikiSlotEl = null;
  let kcHeroSlotEl = null;

  const showKnowledgeCard = (item, extra = {}) => {
    if (!item) { activeCardItem = null; knowledgeCard.hidden = true; return; }
    activeCardItem = item;
    knowledgeCard.innerHTML = "";

    kcHeroSlotEl = mk("div", "mc-ge-kc-hero-slot");
    kcHeroSlotEl.hidden = true;

    const head = mk("div", "mc-ge-kc-head");
    const titleBox = mk("div", "mc-ge-kc-title-box");
    const h4 = mkIco("h4", "mc-ge-kc-title", KIND_ICONS[item.kind] || "pin", item.name || "探索地点");
    const regionLine = [item.city, item.region].filter(Boolean).join(" · ") || "地球坐标";
    const sub = mk("div", "mc-ge-kc-sub", `${regionLine} · ${formatCoordByMode(item.lat, item.lng, coordFormat)}`);
    titleBox.append(h4, sub);
    const closeBtn = mk("button", "mc-ge-kc-close", "✕");
    closeBtn.type = "button"; closeBtn.setAttribute("aria-label", "关闭地点知识卡片");
    on(closeBtn, "click", () => { activeCardItem = null; knowledgeCard.hidden = true; callbacks.onClearSearchPin?.(); });
    head.append(titleBox, closeBtn);

    wikiSlotEl = mk("div", "mc-ge-kc-wiki");
    if (extra.blurb) {
      wikiSlotEl.appendChild(mk("p", "mc-ge-kc-wiki-text", extra.blurb));
    } else {
      wikiSlotEl.appendChild(mkIco("span", "mc-ge-kc-wiki-loading", "book", "正在检索维基百科地标简介…"));
    }

    const metrics = mk("div", "mc-ge-kc-metrics");
    if (extra.weatherText) metrics.appendChild(mkIco("span", "mc-ge-kc-chip", "cloud", extra.weatherText));
    if (Number.isFinite(extra.distToRoleKm)) {
      metrics.appendChild(mkIco("span", "mc-ge-kc-chip", "heart", `距伙伴 ${formatDistanceByUnit(extra.distToRoleKm, unitSystem)}`));
    }
    if (Number.isFinite(extra.distToUserKm)) {
      metrics.appendChild(mkIco("span", "mc-ge-kc-chip", "locate", `距你 ${formatDistanceByUnit(extra.distToUserKm, unitSystem)}`));
    }

    const actions = mk("div", "mc-ge-kc-actions");
    const btnInvite = mkIco("button", "mc-ge-kc-btn is-primary", "plane", "邀伙伴去这里");
    btnInvite.type = "button"; on(btnInvite, "click", () => callbacks.onInviteToPlace?.(item));
    const btnStreetView = mkIco("button", "mc-ge-kc-btn is-sv", "walk", "360° 街景");
    btnStreetView.type = "button"; btnStreetView.id = "btn-ge-kc-streetview";
    on(btnStreetView, "click", () => callbacks.onOpenStreetViewAt?.(item));
    const btnBookmark = mkIco("button", "mc-ge-kc-btn", "pin", "收藏地标");
    btnBookmark.type = "button"; on(btnBookmark, "click", () => callbacks.onSaveLandmark?.(item));
    const btnMeasure = mkIco("button", "mc-ge-kc-btn", "ruler", "测距");
    btnMeasure.type = "button"; on(btnMeasure, "click", () => callbacks.onMeasureToPlace?.(item));
    const btnKcHelp = mk("button", "mc-ge-kc-btn is-help", "? 使用说明");
    btnKcHelp.type = "button"; btnKcHelp.id = "btn-ge-kc-help";
    on(btnKcHelp, "click", () => openSearchGuideModal({ context: "search_result_card" }));
    actions.append(btnInvite, btnStreetView, btnBookmark, btnMeasure, btnKcHelp);
    knowledgeCard.append(kcHeroSlotEl, head, wikiSlotEl, metrics, actions);
    attachKnowledgeCardSynergyActions(knowledgeCard, actions, item, {
      onManageWishlist: callbacks.onManageWishlist, onOpenQuickChat: callbacks.onOpenQuickChat,
      apiClient: callbacks.apiClient, store: callbacks.store, onToast: callbacks.onToast,
    });
    knowledgeCard.hidden = false;
  };

  const updateKnowledgeCardWiki = (item, wiki, resolvedPhotoUrl = "") => {
    if (!activeCardItem || !item || activeCardItem.name !== item.name || !wikiSlotEl) return;
    if (resolvedPhotoUrl && kcHeroSlotEl) {
      kcHeroSlotEl.innerHTML = "";
      const frame = mk("button", "mc-ge-kc-ambient-btn");
      frame.type = "button"; frame.title = "点击查看大图与版权信息";
      const bg = mk("div", "mc-ge-ambient-bg");
      bg.style.backgroundImage = `url("${resolvedPhotoUrl.replace(/"/g, "%22")}")`;
      const img = document.createElement("img");
      img.className = "mc-ge-ambient-img"; img.src = resolvedPhotoUrl; img.alt = wiki?.title || item.name || "地标实景";
      const badge = mkIco("span", "mc-ge-kc-hero-badge", "search", "维基影像");
      frame.append(bg, img, badge);
      on(frame, "click", () => openPhotoLightbox(worldLayer, {
        src: resolvedPhotoUrl,
        title: wiki?.title || item.name || "",
        attribution: "Wikipedia / Wikimedia Commons (CC-BY-SA-4.0)",
        pageUrl: wiki?.pageUrl || "",
      }));
      kcHeroSlotEl.appendChild(frame);
      kcHeroSlotEl.hidden = false;
    }
    wikiSlotEl.innerHTML = "";
    if (wiki?.found && wiki.extract) {
      wikiSlotEl.appendChild(mk("p", "mc-ge-kc-wiki-text", wiki.extract));
      const link = document.createElement("a");
      link.className = "mc-ge-kc-wiki-link";
      link.href = /^https?:\/\//i.test(String(wiki.pageUrl || "")) ? wiki.pageUrl : "https://zh.wikipedia.org/";
      link.target = "_blank"; link.rel = "noopener noreferrer";
      link.textContent = `维基百科：${wiki.title}（CC-BY-SA-4.0）↗`;
      wikiSlotEl.appendChild(link);
    } else if (item.blurb) {
      wikiSlotEl.appendChild(mk("p", "mc-ge-kc-wiki-text", item.blurb));
    }
  };

  // ---------- B. 右上角：沉浸大图 / 真全屏 / 独立全屏页 + 实时太阳光照微胶囊 ----------
  const topRight = mk("div", "mc-ge-topright-stack");
  topRight.id = "ge-viewport-controls";

  const vpRow = mk("div", "mc-ge-vp-bar");
  const btnExpand = mk("button", "mc-ge-vp-btn", "◧ 沉浸大图");
  btnExpand.type = "button"; btnExpand.id = "btn-ge-expand";
  btnExpand.title = "收起侧栏，将 3D 地球扩展至 100% 视口面积";
  const btnFullscreen = mk("button", "mc-ge-vp-btn", "⛶ 全屏");
  btnFullscreen.type = "button"; btnFullscreen.id = "btn-ge-fullscreen";
  btnFullscreen.title = "进入沉浸全屏模式（沙盒环境自动启用满屏展开）";
  const btnPopout = mk("button", "mc-ge-vp-btn is-popout", "↗ 独立全屏页");
  btnPopout.type = "button"; btnPopout.id = "btn-ge-popout";
  btnPopout.title = "在新标签页打开零边框独立 3D 地球（支持 F11 真全屏）";
  vpRow.append(btnExpand, btnFullscreen, btnPopout);

  const solarBadge = mk("div", "mc-ge-solar-badge");
  solarBadge.id = "ge-solar-badge";
  const solarTextEl = mkIco("span", "mc-ge-solar-text", "sun", "实时太阳光照 · 同步世界时间");
  const solarToggleBtn = mk("button", "mc-ge-solar-mode-btn", "真实昼夜");
  solarToggleBtn.type = "button"; solarToggleBtn.id = "btn-ge-solar-mode";
  solarToggleBtn.title = "切换「真实昼夜」与「常亮清晰」";
  on(solarToggleBtn, "click", () => callbacks.onToggleRealDayNight?.());
  solarBadge.append(solarTextEl, solarToggleBtn);

  topRight.append(vpRow, solarBadge);
  worldLayer.appendChild(topRight);
  nodes.push(topRight);

  let isExpanded = safeStorageGet(EXPANDED_KEY) === "1";
  let isTheaterFullscreen = false;

  // 独立全屏页地址弹层（解决 AstrBot <iframe sandbox="allow-scripts"> 静默拦截 window.open）
  const standalonePopover = mk("div", "mc-ge-standalone-popover");
  standalonePopover.id = "ge-standalone-popover";
  standalonePopover.hidden = true;
  standalonePopover.setAttribute("role", "dialog");
  standalonePopover.setAttribute("aria-label", "独立全屏页地址");

  const spHead = mk("div", "mc-ge-sp-head");
  spHead.appendChild(mk("strong", "mc-ge-sp-title", "↗ 独立全屏地图地址"));
  const spClose = mk("button", "mc-ge-sp-close", "✕");
  spClose.type = "button";
  spClose.setAttribute("aria-label", "关闭独立全屏地址弹窗");
  on(spClose, "click", () => { standalonePopover.hidden = true; });
  spHead.appendChild(spClose);

  const spUrlRow = mk("div", "mc-ge-sp-url-row");
  const spUrlInput = document.createElement("input");
  spUrlInput.type = "text";
  spUrlInput.readOnly = true;
  spUrlInput.className = "mc-ge-sp-input";
  spUrlInput.id = "ge-standalone-url-input";
  spUrlInput.setAttribute("aria-label", "独立全屏页链接");
  const spCopyBtn = mkIco("button", "mc-ge-sp-copy-btn", "clipboard", "复制链接");
  spCopyBtn.type = "button";
  spCopyBtn.id = "btn-ge-copy-standalone";
  spUrlRow.append(spUrlInput, spCopyBtn);

  const spFoot = mk("div", "mc-ge-sp-foot");
  const spHint = mk(
    "span",
    "mc-ge-sp-hint",
    "当前已自动展开沉浸满屏；如浏览器拦截弹窗，请一键复制链接到新标签页打开。"
  );
  const spDirectLink = document.createElement("a");
  spDirectLink.className = "mc-ge-sp-link";
  spDirectLink.id = "link-ge-standalone-direct";
  spDirectLink.target = "_blank";
  spDirectLink.rel = "noopener noreferrer";
  spDirectLink.textContent = "新标签打开 ↗";
  spFoot.append(spHint, spDirectLink);
  standalonePopover.append(spHead, spUrlRow, spFoot);
  topRight.appendChild(standalonePopover);

  // 影院满屏退出悬浮胶囊（始终可见于 100vw×100vh 满屏态）
  const theaterExitBtn = mk("button", "mc-ge-theater-exit", "✕ 退出满屏");
  theaterExitBtn.type = "button";
  theaterExitBtn.id = "btn-ge-theater-exit";
  theaterExitBtn.hidden = true;
  worldLayer.appendChild(theaterExitBtn);
  nodes.push(theaterExitBtn);

  const setTheaterFullscreen = (flag) => {
    isTheaterFullscreen = Boolean(flag);
    document.body?.classList?.toggle("mc-theater-fullscreen", isTheaterFullscreen);
    document.getElementById("mc-app")?.classList?.toggle("mc-theater-fullscreen", isTheaterFullscreen);
    theaterExitBtn.hidden = !isTheaterFullscreen;
    btnFullscreen.classList.toggle("is-active", isTheaterFullscreen || Boolean(document.fullscreenElement));
    btnFullscreen.textContent = isTheaterFullscreen || document.fullscreenElement ? "⛶ 退出全屏" : "⛶ 全屏";
    setTimeout(() => { try { map.resize?.(); } catch (_) {} }, 120);
  };

  const setExpanded = (flag) => {
    isExpanded = Boolean(flag);
    safeStorageSet(EXPANDED_KEY, isExpanded ? "1" : "0");
    document.body?.classList?.toggle("mc-globe-expanded", isExpanded);
    document.getElementById("mc-app")?.classList?.toggle("mc-globe-expanded", isExpanded);
    btnExpand.classList.toggle("is-active", isExpanded);
    btnExpand.textContent = isExpanded ? "◨ 恢复侧栏" : "◧ 沉浸大图";
    if (!isExpanded && isTheaterFullscreen) {
      setTheaterFullscreen(false);
    }
    setTimeout(() => { try { map.resize?.(); } catch (_) {} }, 140);
  };
  if (isExpanded) setExpanded(true);

  const openStandalonePopover = (url, meta = {}) => {
    spUrlInput.value = url;
    spDirectLink.href = url;
    spHint.textContent =
      meta?.reason === "remote" || meta?.reason === "mobile"
        ? "已启用页内沉浸满屏；当前为远程/移动端访问，可一键复制此可达地址在浏览器独立打开。"
        : "当前已自动展开沉浸满屏；如浏览器拦截弹窗，请一键复制链接到新标签页打开。";
    standalonePopover.hidden = false;
    spCopyBtn.innerHTML = mcIconLabel("clipboard", "复制链接");
    spCopyBtn.classList.remove("is-copied");
  };

  on(spCopyBtn, "click", async () => {
    const url = spUrlInput.value || callbacks.getStandaloneUrl?.() || "";
    const ok = await copyTextSafe(url, spUrlInput);
    if (ok) {
      spCopyBtn.textContent = "✓ 已复制";
      spCopyBtn.classList.add("is-copied");
      callbacks.onToast?.(`已复制独立全屏链接：${url}`);
      setTimeout(() => {
        spCopyBtn.innerHTML = mcIconLabel("clipboard", "复制链接");
        spCopyBtn.classList.remove("is-copied");
      }, 2200);
    } else {
      spUrlInput.focus();
      spUrlInput.select();
      callbacks.onToast?.("已选中链接，请按 Ctrl+C 复制后在浏览器新标签页打开", "warn");
    }
  });

  on(theaterExitBtn, "click", () => {
    setTheaterFullscreen(false);
    setExpanded(false);
    standalonePopover.hidden = true;
    if (document.fullscreenElement) {
      try { document.exitFullscreen?.(); } catch (_) {}
    }
  });

  on(btnExpand, "click", () => setExpanded(!isExpanded));
  on(btnFullscreen, "click", async () => {
    if (document.fullscreenElement) {
      try { await document.exitFullscreen?.(); } catch (_) {}
      setTheaterFullscreen(false);
      return;
    }
    if (isTheaterFullscreen) {
      setTheaterFullscreen(false);
      setExpanded(false);
      return;
    }
    if (canUseNativeFullscreen(document)) {
      try {
        await document.documentElement.requestFullscreen();
        setExpanded(true);
        setTheaterFullscreen(true);
        return;
      } catch (_) { /* iframe lacks allow="fullscreen" or user gesture blocked -> theater fallback */ }
    }
    setExpanded(true);
    setTheaterFullscreen(true);
    callbacks.onToast?.("已展开 100% 影院满屏视图；点「↗ 独立全屏页」可获取浏览器独立标签页地址");
  });

  on(btnPopout, "click", async () => {
    const url = callbacks.getStandaloneUrl?.() || "";
    const res = await openStandaloneFullscreen({
      url,
      apiClient: callbacks.apiClient || null,
      onTheaterFullscreen: (flag) => {
        setExpanded(flag);
        setTheaterFullscreen(flag);
      },
      onShowPopover: (targetUrl, meta) => {
        openStandalonePopover(targetUrl, meta);
        btnPopout.classList.add("is-highlighted");
      },
      onToast: (m, t) => callbacks.onToast?.(m, t),
    });
    if (res?.opened) btnPopout.classList.remove("is-highlighted");
  });

  on(document, "fullscreenchange", () => {
    const inNativeFs = Boolean(document.fullscreenElement);
    if (!inNativeFs && isTheaterFullscreen) {
      setTheaterFullscreen(false);
    } else {
      btnFullscreen.textContent = inNativeFs || isTheaterFullscreen ? "⛶ 退出全屏" : "⛶ 全屏";
      btnFullscreen.classList.toggle("is-active", inNativeFs || isTheaterFullscreen);
    }
    setTimeout(() => { try { map.resize?.(); } catch (_) {} }, 120);
  });
  on(document, "keydown", (ev) => {
    if (isImeEventGuarded(ev)) return;
    if (ev.key === "Escape") {
      if (!standalonePopover.hidden) standalonePopover.hidden = true;
      if (isTheaterFullscreen) {
        setTheaterFullscreen(false);
        setExpanded(false);
      }
    }
  });

  // ---------- C. 左下角：Apple Maps / 植物纸感微缩 SVG 图层卡 + 双主题平衡 2×2 图层弹层 ----------
  const layerDeck = mk("div", "mc-ge-layer-deck");
  layerDeck.id = "ge-layer-deck";

  const layerPopover = mk("div", "mc-ge-layer-popover");
  layerPopover.id = "ge-layer-popover"; layerPopover.hidden = true;
  layerPopover.setAttribute("role", "dialog");
  layerPopover.setAttribute("aria-label", "地球底图与立体图层");

  const popHead = mk("div", "mc-ge-lp-head");
  const popTitle = mk("div", "mc-ge-lp-title", "地图样式与立体图层");
  const popKbd = mk("kbd", "mc-ge-lp-kbd", "Ctrl+B");
  popHead.append(popTitle, popKbd);

  // 严格平衡的 2×2 微缩制图 SVG 样式卡片矩阵（零尴尬拉伸行！）
  const modeGrid = mk("div", "mc-ge-lp-modes");
  const modeBtns = new Map();
  for (const card of LAYER_MODE_CARDS_2X2) {
    const b = mk("button", `mc-ge-lp-mode thumb-${card.id}`);
    b.type = "button";
    b.dataset.geMode = card.id;
    const artWrap = mk("span", "mc-ge-lp-mode-art");
    artWrap.innerHTML = getStyleThumbSvg(card.id, `pop_${card.id}`);
    const meta = mk("span", "mc-ge-lp-mode-meta");
    meta.append(mk("span", "mc-ge-lp-mode-lbl", card.label), mk("span", "mc-ge-lp-mode-sub", card.sub));
    b.append(artWrap, meta);
    on(b, "click", () => callbacks.onSelectLayerMode?.(card.id));
    modeGrid.appendChild(b);
    modeBtns.set(card.id, b);
  }

  // 紧凑次级底图快捷条（经典政区 / 离线自然地球）
  const secondaryRow = mk("div", "mc-ge-lp-secondary");
  for (const sec of LAYER_SECONDARY_MODES) {
    const sb = mkIco("button", "mc-ge-lp-sec-btn", sec.icon, sec.label);
    sb.type = "button";
    sb.dataset.geMode = sec.id;
    on(sb, "click", () => {
      if (sec.id === "offline") callbacks.onPreviewOfflineGlobe?.();
      else callbacks.onSelectLayerMode?.(sec.id);
    });
    secondaryRow.appendChild(sb);
    modeBtns.set(sec.id, sb);
  }

  // 路线连线样式 3 档分段控件（3D 凌空光弧 / 贴地透视 / 悬停升弧）
  const routeModeWrap = mk("div", "mc-ge-lp-section");
  routeModeWrap.id = "ge-route-mode-section";
  const routeModeLabel = mk("div", "mc-ge-lp-sec-label", "路线连线样式");
  const routeModeBar = mk("div", "mc-ge-lp-route-seg");
  routeModeBar.setAttribute("role", "radiogroup");
  routeModeBar.setAttribute("aria-label", "路线连线样式");
  const routeModeBtns = new Map();
  for (const rmKey of ROUTE_LINE_MODES) {
    const rm = ROUTE_LINE_MODE_META[rmKey];
    const rb = mk("button", "mc-ge-lp-route-btn", rm.shortLabel);
    rb.type = "button";
    rb.dataset.routeLineMode = rmKey;
    rb.title = `${rm.label}：${rm.desc}`;
    on(rb, "click", () => callbacks.onSelectRouteLineMode?.(rmKey));
    routeModeBar.appendChild(rb);
    routeModeBtns.set(rmKey, rb);
  }
  routeModeWrap.append(routeModeLabel, routeModeBar);

  const presetBar = mk("div", "mc-ge-lp-presets");
  presetBar.id = "ge-detail-presets";
  const presetBtns = new Map();
  for (const pKey of ["clean", "explore", "everything", "custom"]) {
    const cfg = DETAIL_PRESET_CONFIGS[pKey];
    const pb = mk("button", "mc-ge-lp-preset-btn", cfg.label);
    pb.type = "button"; pb.dataset.detailPreset = pKey; pb.title = cfg.desc;
    on(pb, "click", () => callbacks.onSelectDetailPreset?.(pKey));
    presetBar.appendChild(pb); presetBtns.set(pKey, pb);
  }

  const toggleBox = mk("div", "mc-ge-lp-toggles");
  const makeLpToggle = (id, icon, label, handler) => {
    const b = mkIco("button", "mc-ge-lp-toggle", icon, label);
    b.type = "button"; b.id = id;
    on(b, "click", handler); toggleBox.appendChild(b); return b;
  };
  const btnLpTerrain = makeLpToggle("btn-ge-terrain", "mountain", "3D 山脉地形", () => callbacks.onToggleTerrain?.());
  const btnLpLabels = makeLpToggle("btn-ge-labels", "tag", "中文地名注记", () => callbacks.onToggleLabels?.());
  const btnLpSatBldg = makeLpToggle("btn-ge-sat-buildings", "building", "卫星立体建筑", () => callbacks.onToggleSatBuildings?.());
  const btnLpClouds = makeLpToggle("btn-ge-clouds", "cloud", "实时云层降水", () => callbacks.onToggleClouds?.());
  const btnLpGraticule = makeLpToggle("btn-ge-graticule", "globe", "经纬网格", () => callbacks.onToggleGraticule?.());
  const btnLpSolar = makeLpToggle("btn-ge-lp-solar", "sun", "真实太阳昼夜", () => callbacks.onToggleRealDayNight?.());

  let popoverPinned = false;
  const setLayerPopover = (open, { pinned = false } = {}) => {
    popoverPinned = Boolean(open && pinned);
    layerPopover.hidden = !open;
  };

  const popFoot = mk("div", "mc-ge-lp-foot");
  const btnLpPhoto3d = mkIco("button", "mc-ge-lp-photo3d", "cube", "谷歌照片级 3D 实景指南");
  btnLpPhoto3d.type = "button"; btnLpPhoto3d.id = "btn-ge-photo3d-guide";
  on(btnLpPhoto3d, "click", () => { setLayerPopover(false); callbacks.onOpenPhoto3dGuide?.(); });
  popFoot.appendChild(btnLpPhoto3d);

  layerPopover.append(popHead, modeGrid, secondaryRow, routeModeWrap, presetBar, toggleBox, popFoot);

  const thumbCard = mk("button", "mc-ge-thumb-card thumb-vector3d");
  thumbCard.type = "button"; thumbCard.id = "btn-ge-layer-thumb";
  thumbCard.title = "切换地图样式、3D 凌空光弧、地形与实时天气图层（Ctrl+B）";
  const thumbPreview = mk("div", "mc-ge-thumb-preview");
  thumbPreview.innerHTML = getStyleThumbSvg("vector3d", "thumb_vector3d");
  const thumbBadge = mk("span", "mc-ge-thumb-label", "3D 建筑");
  thumbCard.append(thumbPreview, thumbBadge);
  on(thumbCard, "click", (ev) => {
    ev.stopPropagation();
    setLayerPopover(!popoverPinned, { pinned: !popoverPinned });
  });
  on(layerDeck, "mouseenter", () => { layerPopover.hidden = false; });
  on(layerDeck, "mouseleave", () => { if (!popoverPinned) layerPopover.hidden = true; });

  layerDeck.append(layerPopover, thumbCard);
  worldLayer.appendChild(layerDeck);
  nodes.push(layerDeck);

  // ---------- D. 右下角：测距+面积+海拔剖面 / 多模态指南针滑块 / 圆形控件簇 / 遥测条 ----------
  const rightHud = mk("div", "mc-ge-right-hud");
  rightHud.id = "ge-right-hud";

  // 测距悬浮横幅（支持折线距离、闭合面积周长、迷你 SVG 海拔剖面图）
  const measureBanner = mk("div", "mc-ge-measure-banner");
  measureBanner.id = "ge-measure-banner"; measureBanner.hidden = true;
  const measureTop = mk("div", "mc-ge-measure-top");
  const measureText = mkIco("span", "mc-ge-measure-text", "ruler", "点击地图添加测距/面积点");
  const btnMeasureUndo = mk("button", "mc-ge-measure-act", "撤销");
  btnMeasureUndo.type = "button";
  const btnMeasureClear = mk("button", "mc-ge-measure-act", "清除");
  btnMeasureClear.type = "button";
  on(btnMeasureUndo, "click", () => callbacks.onMeasureUndo?.());
  on(btnMeasureClear, "click", () => callbacks.onMeasureClear?.());
  measureTop.append(measureText, btnMeasureUndo, btnMeasureClear);

  const measureProfileWrap = mk("div", "mc-ge-measure-profile");
  measureProfileWrap.id = "ge-measure-profile"; measureProfileWrap.hidden = true;
  measureBanner.append(measureTop, measureProfileWrap);

  // 实时光标附着测距暖金浮标
  const cursorMeasurePill = mk("div", "mc-ge-cursor-measure-pill");
  cursorMeasurePill.id = "ge-cursor-measure-pill"; cursorMeasurePill.hidden = true;
  worldLayer.appendChild(cursorMeasurePill);
  nodes.push(cursorMeasurePill);

  // 多模态指南针单击滑块浮层（倾斜度 0–80° & 方向角 0–360°）
  const compassPopover = mk("div", "mc-ge-compass-popover");
  compassPopover.id = "ge-compass-popover"; compassPopover.hidden = true;
  const cpHead = mk("div", "mc-ge-cp-head");
  cpHead.append(mkIco("span", "mc-ge-cp-title", "compass", "相机姿态微调"));
  const cpResetBtn = mk("button", "mc-ge-cp-reset", "重置北向");
  cpResetBtn.type = "button";
  on(cpResetBtn, "click", () => callbacks.onResetNorth?.());
  cpHead.appendChild(cpResetBtn);

  const pitchRow = mk("label", "mc-ge-cp-row");
  const pitchLbl = mk("span", "mc-ge-cp-lbl", "倾斜 56°");
  const pitchSlider = document.createElement("input");
  pitchSlider.type = "range"; pitchSlider.min = "0"; pitchSlider.max = "80"; pitchSlider.value = "56";
  pitchSlider.className = "mc-ge-cp-slider"; pitchSlider.id = "ge-slider-pitch";
  on(pitchSlider, "input", () => { map.jumpTo?.({ pitch: Number(pitchSlider.value) }); });
  pitchRow.append(pitchLbl, pitchSlider);

  const bearRow = mk("label", "mc-ge-cp-row");
  const bearLbl = mk("span", "mc-ge-cp-lbl", "方向 0°");
  const bearSlider = document.createElement("input");
  bearSlider.type = "range"; bearSlider.min = "0"; bearSlider.max = "359"; bearSlider.value = "0";
  bearSlider.className = "mc-ge-cp-slider"; bearSlider.id = "ge-slider-bearing";
  on(bearSlider, "input", () => { map.jumpTo?.({ bearing: Number(bearSlider.value) }); });
  bearRow.append(bearLbl, bearSlider);

  const cpTip = mk("div", "mc-ge-cp-tip", "技巧：按住 Shift+左键或右键自由倾斜 · 双击罗盘回正北方");
  compassPopover.append(cpHead, pitchRow, bearRow, cpTip);

  const cluster = mk("div", "mc-ge-circle-cluster");
  const mkCircle = (id, label, title, fn, extraCls = "", iconName = "") => {
    const b = iconName ? mkIco("button", `mc-ge-circle-btn ${extraCls}`.trim(), iconName) : mk("button", `mc-ge-circle-btn ${extraCls}`.trim(), label);
    b.type = "button"; b.id = id; b.title = title; b.setAttribute("aria-label", title);
    on(b, "click", fn); return b;
  };

  const btnPegman = mkCircle("btn-ge-streetview", "", "查看当前位置附近 360° 开源街景 (Ctrl+Shift+V)", () => callbacks.onOpenStreetViewCenter?.(), "", "walk");
  const btnOrbit = mkCircle("btn-ge-orbit", "", "360° 环绕巡航（轻触画面自动停止）", () => callbacks.onToggleAutoOrbit?.(), "", "orbit");
  const btnLucky = mkCircle("btn-ge-lucky", "", "随心漫游 · 随机飞往世界奇观", () => callbacks.onFeelingLucky?.(), "", "dice");
  const btnMeasure = mkCircle("btn-ge-measure", "", "测距与面积测量 + 海拔剖面 (Ctrl+Shift+M)", () => callbacks.onToggleMeasure?.(), "", "ruler");
  const btnLocUser = mkCircle("btn-ge-locate-user", "", "电影级抛物线飞往我的位置并 360° 环绕", () => callbacks.onLocateUser?.(), "", "locate");
  const btnLocRole = mkCircle("btn-ge-locate-role", "", "电影级浪漫俯冲飞往伙伴所在位置", () => callbacks.onLocateRole?.(), "", "heart");
  const btnTilt3d = mkCircle("btn-ge-hud-tilt", "3D", "一键切换 3D 倾斜 62° / 2D 俯视 (O)", () => callbacks.onToggleTilt?.(), "is-tilt-pill");

  const compassDial = mk("button", "mc-ge-circle-btn mc-ge-dial-btn");
  compassDial.type = "button"; compassDial.id = "btn-ge-hud-compass";
  compassDial.innerHTML = `<svg viewBox="0 0 36 36" width="26" height="26" id="ge-hud-compass-needle" aria-hidden="true">
    <circle cx="18" cy="18" r="15.5" fill="none" stroke="currentColor" stroke-opacity="0.24" stroke-width="1.2"/>
    <polygon points="18,4 22.2,18 18,14.8 13.8,18" fill="#e5484d"/>
    <polygon points="18,32 22.2,18 18,21.2 13.8,18" fill="currentColor" opacity="0.62"/>
    <circle cx="18" cy="18" r="2.2" fill="currentColor"/>
  </svg>`;
  const positionCompassPopover = () => {
    if (compassPopover.hidden) return;
    const aRect = compassDial.getBoundingClientRect();
    const fabEl = document.querySelector("#view-map .mc-map-fab-stack");
    const fabRect = fabEl && window.getComputedStyle(fabEl).display !== "none" ? fabEl.getBoundingClientRect() : null;
    const popRect = compassPopover.getBoundingClientRect();
    const pos = computeCompassPopoverPosition({
      anchorRect: aRect,
      fabRect,
      viewportWidth: window.innerWidth,
      viewportHeight: window.innerHeight,
      popWidth: popRect.width || 248,
      popHeight: popRect.height || 148,
    });
    compassPopover.style.left = `${pos.left}px`;
    compassPopover.style.top = `${pos.top}px`;
  };
  on(window, "resize", positionCompassPopover, { passive: true });
  cleanups.push(bindCompassDialInteraction(compassDial, map, {
    onSingleClick: () => {
      compassPopover.hidden = !compassPopover.hidden;
      if (!compassPopover.hidden) positionCompassPopover();
    },
    onDoubleClick: () => { compassPopover.hidden = true; callbacks.onResetNorth?.(); },
  }));

  const zoomPill = mk("div", "mc-ge-zoom-pill");
  const btnZoomOut = mk("button", "mc-ge-zoom-btn", "−");
  btnZoomOut.type = "button"; btnZoomOut.id = "btn-ge-hud-zoom-out"; btnZoomOut.title = "缩小";
  const btnZoomIn = mk("button", "mc-ge-zoom-btn", "＋");
  btnZoomIn.type = "button"; btnZoomIn.id = "btn-ge-hud-zoom-in"; btnZoomIn.title = "放大";
  on(btnZoomOut, "click", () => callbacks.onZoomOut?.());
  on(btnZoomIn, "click", () => callbacks.onZoomIn?.());
  zoomPill.append(btnZoomOut, btnZoomIn);

  const btnHelp = mkCircle(
    "btn-ge-shortcuts",
    "?",
    "键盘快捷键与新手引导 (?)",
    () => openShortcutsModal(worldLayer, { onReplayTour: callbacks.onReplayTour }),
    "is-help-btn"
  );

  cluster.append(btnPegman, btnOrbit, btnLucky, btnMeasure, btnLocUser, btnLocRole, btnTilt3d, compassDial, zoomPill, btnHelp);

  // 底部遥测条（含实时瓦片流加载进度环 0%-100%、可切单位比例尺、相机高度、实时海拔、可切 DMS/十进制坐标）
  const telemetry = mk("div", "mc-ge-telemetry-bar");
  telemetry.id = "ge-telemetry-bar";

  const streamWrap = mk("span", "mc-ge-stream-wrap");
  streamWrap.id = "ge-stream-ring"; streamWrap.title = "实时瓦片流加载进度";
  streamWrap.innerHTML = `<svg class="mc-ge-stream-svg" viewBox="0 0 20 20" width="16" height="16" aria-hidden="true">
    <circle cx="10" cy="10" r="7.5" fill="none" stroke="rgba(255,255,255,0.22)" stroke-width="2.2"/>
    <circle id="ge-stream-arc" cx="10" cy="10" r="7.5" fill="none" stroke="#64e3ff" stroke-width="2.2" stroke-linecap="round" stroke-dasharray="47.12" stroke-dashoffset="0" transform="rotate(-90 10 10)"/>
  </svg><span class="mc-ge-stream-pct" id="ge-stream-pct">100%</span>`;

  const scaleWrap = mk("button", "mc-ge-scale-wrap is-clickable");
  scaleWrap.type = "button"; scaleWrap.title = "点击切换公制（公里/米）与英制（英里/英尺）";
  const scaleBar = mk("span", "mc-ge-scale-bar"); scaleBar.id = "ge-scale-bar-line";
  const scaleLabel = mk("span", "mc-ge-scale-label", "1,000 公里"); scaleLabel.id = "ge-scale-bar-label";
  scaleWrap.append(scaleBar, scaleLabel);

  const altEl = mk("span", "mc-ge-telemetry-item", "相机: --"); altEl.id = "ge-camera-alt";
  const elevEl = mk("span", "mc-ge-telemetry-item is-elev", "海拔: --"); elevEl.id = "ge-cursor-elev";
  const dmsEl = mk("button", "mc-ge-telemetry-item is-dms is-clickable", "0°00'00.00\"N 0°00'00.00\"E");
  dmsEl.type = "button"; dmsEl.id = "ge-cursor-dms";
  dmsEl.title = "点击切换度分秒 (DMS) 与十进制度数格式";

  on(scaleWrap, "click", () => {
    unitSystem = unitSystem === "metric" ? "imperial" : "metric";
    safeStorageSet(UNIT_SYS_KEY, unitSystem);
    updateTelemetry();
    callbacks.onToast?.(unitSystem === "metric" ? "已切换为公制单位（公里 / 米 / 平方公里）" : "已切换为英制单位（英里 / 英尺 / 平方英里）");
  });
  on(dmsEl, "click", () => {
    coordFormat = coordFormat === "dms" ? "decimal" : "dms";
    safeStorageSet(COORD_FMT_KEY, coordFormat);
    updateTelemetry();
  });

  telemetry.append(streamWrap, scaleWrap, altEl, elevEl, dmsEl);
  rightHud.append(measureBanner, cluster, telemetry);
  worldLayer.append(rightHud, compassPopover);
  nodes.push(rightHud, compassPopover);

  on(document, "click", (ev) => {
    if (!compassPopover.hidden && !compassPopover.contains(ev.target) && !compassDial.contains(ev.target)) {
      compassPopover.hidden = true;
    }
    if (popoverPinned && !layerDeck.contains(ev.target)) {
      setLayerPopover(false);
    }
  });

  // 顶部快捷底图胶囊追加 🌙 NASA夜景
  const pillGroup = document.querySelector("#view-map .mc-map-pill-group");
  let btnTopNight = null;
  if (pillGroup && !document.getElementById("btn-layer-night")) {
    btnTopNight = mkIco("button", "mc-map-sub-btn", "moon", "实景夜景");
    btnTopNight.type = "button"; btnTopNight.id = "btn-layer-night";
    btnTopNight.setAttribute("data-map-layer", "night");
    const customBtn = document.getElementById("btn-sub-custom");
    if (customBtn && customBtn.parentElement === pillGroup) pillGroup.insertBefore(btnTopNight, customBtn);
    else pillGroup.appendChild(btnTopNight);
    on(btnTopNight, "click", () => callbacks.onSelectLayerMode?.("night"));
    nodes.push(btnTopNight);
  }

  // ---------- 实时遥测、海拔采样 & 瓦片流进度环（rAF 合批 + 拖拽期零布局重排） ----------
  let lastCursor = null;
  let lastElevQueryTs = 0;
  let lastElevM = null;
  let isMapMoving = false;
  let telemetryRaf = 0;
  let mouseMoveRaf = 0;
  let pendingMouseEv = null;
  let cachedVh = worldLayer.clientHeight || 720;
  const hudNeedle = compassDial.querySelector("#ge-hud-compass-needle");
  const streamArc = streamWrap.querySelector("#ge-stream-arc");
  const streamPct = streamWrap.querySelector("#ge-stream-pct");

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver((entries) => {
      const h = entries?.[0]?.contentRect?.height;
      if (Number.isFinite(h) && h > 100) cachedVh = h;
    });
    ro.observe(worldLayer);
    cleanups.push(() => ro.disconnect());
  }

  const STALL_HINT_MSG = "海外底图加载较慢，可在「设置 → 真实地球地图模式」切国内直连或离线地球";
  const stallTimeoutMs = Number.isFinite(Number(callbacks.stallTimeoutMs)) ? Math.max(0, Number(callbacks.stallTimeoutMs)) : 12000;
  let streamSettleTimer = null, latestPct = 100, streamOverseas = true, stallHintShown = false, stallHintActive = false;
  const clearStreamSettleTimer = () => { if (streamSettleTimer) { clearTimeout(streamSettleTimer); streamSettleTimer = null; } };
  const dismissStallToast = () => {
    if (!stallHintActive) return;
    stallHintActive = false;
    callbacks.onDismissToast?.(STALL_HINT_MSG);
    document.querySelectorAll?.("#toast-stack .mc-toast").forEach((el) => {
      if (el.dataset?.toastKey === STALL_HINT_MSG || el.textContent === STALL_HINT_MSG) el.remove();
    });
  };
  cleanups.push(() => { clearStreamSettleTimer(); dismissStallToast(); });

  const updateStreamProgress = (pct = 100, opts = {}) => {
    latestPct = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
    if (typeof opts?.overseas === "boolean") streamOverseas = opts.overseas;
    const circ = 47.12;
    if (streamArc) streamArc.setAttribute("stroke-dashoffset", String((circ * (1 - latestPct / 100)).toFixed(2)));
    if (streamPct) streamPct.textContent = `${latestPct}%`;
    streamWrap.classList.toggle("is-streaming", latestPct < 100);
    if (latestPct >= 95 || !streamOverseas) dismissStallToast();
    if (latestPct >= 100 || !streamOverseas) { clearStreamSettleTimer(); return; }
    if (!streamSettleTimer) {
      streamSettleTimer = setTimeout(() => {
        streamSettleTimer = null;
        if (streamArc) streamArc.setAttribute("stroke-dashoffset", "0");
        if (streamPct) streamPct.textContent = "100%";
        streamWrap.classList.remove("is-streaming");
        const isOverseas = typeof callbacks.isOverseasBasemap === "function" ? callbacks.isOverseasBasemap() : streamOverseas;
        const loaded = typeof callbacks.isBasemapLoaded === "function" ? callbacks.isBasemapLoaded() : false;
        if (!stallHintShown && isOverseas && !loaded && latestPct < 95) {
          stallHintShown = true; stallHintActive = true;
          callbacks.onToast?.(STALL_HINT_MSG, "info", 7000);
        }
      }, stallTimeoutMs);
    }
  };

  const queryElevationSafe = (lat, lng) => {
    try {
      if (typeof map.queryTerrainElevation === "function") {
        const val = map.queryTerrainElevation([lng, lat], { exaggerated: false });
        if (Number.isFinite(val)) return val;
      }
    } catch (_) {}
    return null;
  };

  const updateTelemetry = () => {
    const center = map.getCenter?.() || { lat: 0, lng: 0 };
    const z = map.getZoom?.() ?? 2;
    const bearing = map.getBearing?.() ?? 0;
    const pitch = map.getPitch?.() ?? 0;
    const vh = cachedVh || 720;

    if (hudNeedle) hudNeedle.style.transform = `rotate(${(-bearing).toFixed(1)}deg)`;
    btnTilt3d.textContent = pitch > 8 ? "2D" : "3D";
    btnTilt3d.classList.toggle("is-active", pitch > 8);

    if (!compassPopover.hidden) {
      const normBear = ((Math.round(bearing) % 360) + 360) % 360;
      pitchLbl.textContent = `倾斜 ${Math.round(pitch)}°`;
      pitchSlider.value = String(Math.round(pitch));
      bearLbl.textContent = `方向 ${normBear}°`;
      bearSlider.value = String(normBear);
    }

    const sc = computeScaleBarByUnit(z, center.lat, 108, unitSystem);
    scaleBar.style.width = `${sc.widthPx}px`;
    scaleLabel.textContent = sc.label;

    const altMeters = computeCameraAltitudeMeters(z, center.lat, vh);
    altEl.textContent = formatAltitudeByUnit(altMeters, unitSystem);

    const pt = lastCursor || center;
    dmsEl.textContent = formatCoordByMode(pt.lat, pt.lng, coordFormat);
    // 拖拽缩放期跳过同步地形海拔查询，避免每帧卡顿；停止后在 moveend 精确刷新
    if (!isMapMoving) {
      const eVal = queryElevationSafe(pt.lat, pt.lng);
      if (Number.isFinite(eVal)) lastElevM = eVal;
      elevEl.textContent = formatElevationByUnit(lastElevM, unitSystem);
    }
  };

  const scheduleTelemetry = () => {
    if (telemetryRaf) return;
    if (typeof requestAnimationFrame !== "function") {
      updateTelemetry();
      return;
    }
    telemetryRaf = requestAnimationFrame(() => {
      telemetryRaf = 0;
      updateTelemetry();
    });
  };

  const onMapMoveStart = () => { isMapMoving = true; };
  const onMapMoveEnd = () => { isMapMoving = false; scheduleTelemetry(); };

  const flushMouseMove = () => {
    mouseMoveRaf = 0;
    const ev = pendingMouseEv;
    pendingMouseEv = null;
    if (!ev?.lngLat || !Number.isFinite(ev.lngLat.lat) || !Number.isFinite(ev.lngLat.lng)) return;
    lastCursor = { lat: ev.lngLat.lat, lng: ev.lngLat.lng };
    dmsEl.textContent = formatCoordByMode(lastCursor.lat, lastCursor.lng, coordFormat);
    if (!isMapMoving) {
      const now = Date.now();
      if (now - lastElevQueryTs >= 120) {
        lastElevQueryTs = now;
        const eVal = queryElevationSafe(lastCursor.lat, lastCursor.lng);
        if (Number.isFinite(eVal)) {
          lastElevM = eVal;
          elevEl.textContent = formatElevationByUnit(eVal, unitSystem);
        }
      }
    }
    callbacks.onCursorMove?.(ev);
  };

  const onMapMouseMove = (ev) => {
    pendingMouseEv = ev;
    if (mouseMoveRaf) return;
    if (typeof requestAnimationFrame !== "function") {
      flushMouseMove();
      return;
    }
    mouseMoveRaf = requestAnimationFrame(flushMouseMove);
  };
  map.on("mousemove", onMapMouseMove);
  map.on("movestart", onMapMoveStart);
  map.on("moveend", onMapMoveEnd);
  map.on("move", scheduleTelemetry);
  cleanups.push(() => {
    if (telemetryRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(telemetryRaf);
    if (mouseMoveRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(mouseMoveRaf);
    map.off("mousemove", onMapMouseMove);
    map.off("movestart", onMapMoveStart);
    map.off("moveend", onMapMoveEnd);
    map.off("move", scheduleTelemetry);
  });
  updateTelemetry();

  const syncHudState = ({
    layerMode = "vector3d", detailPreset = "explore", routeLineMode = "arc_3d", offlineActive = false,
    terrainEnabled = true, terrainDegraded = false,
    labelsEnabled = true, satBuildingsEnabled = true, cloudsEnabled = false, graticuleEnabled = false,
    realDayNight = true, autoOrbiting = false,
  } = {}) => {
    document.getElementById("btn-layer-satellite")?.classList.toggle("is-active", !offlineActive && layerMode === "satellite");
    document.getElementById("btn-layer-vector3d")?.classList.toggle("is-active", !offlineActive && layerMode === "vector3d");
    btnTopNight?.classList.toggle("is-active", !offlineActive && layerMode === "night");

    const activeVisualMode = offlineActive ? "offline" : layerMode;
    for (const [k, b] of modeBtns.entries()) b.classList.toggle("is-active", k === activeVisualMode);
    for (const [k, b] of presetBtns.entries()) b.classList.toggle("is-active", k === detailPreset);
    for (const [k, b] of routeModeBtns.entries()) {
      const isAct = k === routeLineMode;
      b.classList.toggle("is-active", isAct);
      b.setAttribute("aria-checked", isAct ? "true" : "false");
    }

    thumbCard.className = `mc-ge-thumb-card thumb-${activeVisualMode}`;
    if (thumbPreview.dataset.artMode !== activeVisualMode) {
      thumbPreview.dataset.artMode = activeVisualMode;
      thumbPreview.innerHTML = getStyleThumbSvg(activeVisualMode, `thumb_${activeVisualMode}`);
    }
    thumbBadge.textContent = LAYER_THUMB_LABELS[activeVisualMode] || LAYER_THUMB_LABELS.vector3d;

    btnLpTerrain.classList.toggle("is-active", Boolean(terrainEnabled && !terrainDegraded));
    btnLpTerrain.innerHTML = mcIconLabel("mountain", terrainDegraded ? "地形暂不可用" : "3D 山脉地形");
    btnLpLabels.classList.toggle("is-active", Boolean(labelsEnabled));
    btnLpSatBldg.classList.toggle("is-active", Boolean(satBuildingsEnabled));
    btnLpClouds.classList.toggle("is-active", Boolean(cloudsEnabled));
    btnLpGraticule.classList.toggle("is-active", Boolean(graticuleEnabled));
    btnLpSolar.classList.toggle("is-active", Boolean(realDayNight));
    btnOrbit.classList.toggle("is-active", Boolean(autoOrbiting));
    solarToggleBtn.textContent = realDayNight ? "真实昼夜" : "常亮清晰";
    solarToggleBtn.classList.toggle("is-bright", !realDayNight);
  };

  const updateSolarBadge = (lighting) => {
    if (!lighting) return;
    const ico = !lighting.realDayNight ? "bulb" : lighting.phase === "night" ? "moon" : lighting.phase === "twilight" ? "sunset" : "sun";
    solarTextEl.innerHTML = mcIconLabel(ico, lighting.realDayNight ? "实时太阳光照 · 同步世界时间" : "常亮清晰视图 · 全天候高亮");
    const sub = lighting.subsolar || {};
    solarBadge.title = `太阳直射点 ${sub.lat ?? 0}°, ${sub.lng ?? 0}° · 高度角 ${lighting.solarAltDeg ?? 0}°（${lighting.phaseLabel || ""}）`;
    solarToggleBtn.textContent = lighting.realDayNight ? "真实昼夜" : "常亮清晰";
    solarToggleBtn.classList.toggle("is-bright", !lighting.realDayNight);
  };

  let elevProfileHandle = null;
  const updateMeasureState = ({ active = false, points = [], totalKm = 0, perimeterKm = 0, areaKm2 = 0, elevationSamples = [] } = {}) => {
    btnMeasure.classList.toggle("is-active", active);
    measureBanner.hidden = !active && points.length === 0;
    if (!active) cursorMeasurePill.hidden = true;
    const msg =
      points.length === 0 ? "点击地球添加测距点（≥3 点自动计算闭合面积与周长）"
      : points.length === 1 ? "已定起点，移动光标查看实时段距并继续点选"
      : points.length >= 3 && areaKm2 > 0
        ? `折线 ${formatDistanceByUnit(totalKm, unitSystem)} · 周长 ${formatDistanceByUnit(perimeterKm, unitSystem)} · 面积 ${formatAreaByUnit(areaKm2, unitSystem)}`
        : `总测距：${formatDistanceByUnit(totalKm, unitSystem)}（${points.length} 点）`;
    measureText.innerHTML = mcIconLabel("ruler", msg);

    elevProfileHandle?.destroy?.();
    elevProfileHandle = points.length >= 2
      ? mountInteractiveElevationProfile(measureProfileWrap, elevationSamples, { map, unitSystem, totalKm, width: 280, height: 56 })
      : null;
    if (!elevProfileHandle) { measureProfileWrap.innerHTML = ""; measureProfileWrap.hidden = true; }
  };

  const updateMeasureCursorPill = ({ visible = false, x = 0, y = 0, segKm = 0 } = {}) => {
    if (!visible || segKm <= 0) { cursorMeasurePill.hidden = true; return; }
    cursorMeasurePill.textContent = `当前段: ${formatDistanceByUnit(segKm, unitSystem)}`;
    cursorMeasurePill.style.left = `${Math.round(x + 14)}px`;
    cursorMeasurePill.style.top = `${Math.round(y - 26)}px`;
    cursorMeasurePill.hidden = false;
  };

  const toggleBaseMapPopover = (forceVal = null) => {
    const nextOpen = forceVal === null ? layerPopover.hidden : Boolean(forceVal);
    setLayerPopover(nextOpen, { pinned: nextOpen });
  };

  return {
    syncHudState,
    updateSolarBadge,
    updateTelemetry,
    showKnowledgeCard,
    updateKnowledgeCardWiki,
    updateMeasureState,
    updateMeasureCursorPill,
    updateStreamProgress,
    toggleBaseMapPopover,
    setExpanded,
    destroy() {
      elevProfileHandle?.destroy?.();
      clearTimeout(searchTimer);
      closeUserGpsReconnectPopover();
      document.getElementById("ge-gps-status-pill")?.remove?.();
      worldLayer.classList.remove("has-ge-hud");
      document.body?.classList?.remove("mc-globe-expanded", "mc-theater-fullscreen");
      document.getElementById("mc-app")?.classList?.remove("mc-globe-expanded", "mc-theater-fullscreen");
      for (const fn of cleanups) { try { fn(); } catch (_) {} }
      for (const n of nodes) { try { n.remove(); } catch (_) {} }
    },
  };
}
