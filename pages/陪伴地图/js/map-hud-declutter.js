/**
 * 陪伴地图 · 磨砂纸感玻璃 HUD 降噪与收纳控制器 (map-hud-declutter.js)
 * ----------------------------------------------------------------------------
 * - 将画布浮层由 10 组收束至 <= 5 组，消除同屏 6 处重复入口：
 *   1. 左上：轻量可展开地球搜索胶囊（取代重复的 5 键顶栏图层条）
 *   2. 右上：引擎状态徽章 + 「视图与天光」磨砂浮层（收纳 沉浸大图/全屏/独立页 + 太阳光照）
 *   3. 左下：Apple Maps 风格缩略图层卡（唯一底图切换入口，补齐矢量手绘与全球视角）
 *   4. 右侧：精简 4 键主操作条（定位TA / 我的位置 / 图层抽屉[足迹·迷雾·照片] / 拖移，去除重复进入空间）
 *   5. 右下：精简 4 控导航簇（2D/3D / 罗盘 / ±缩放 / ⋯ 更多探索工具浮层，收纳 7 项高阶 GIS 工具与遥测开关）
 * - 自动同步暗色底图 class（.is-dark-basemap），让浅色纸感主题下 HUD 采用半透暖白玻璃，
 *   仅在暗底图（卫星/夜景/太空）或深色主题下平滑切深色磨砂玻璃。
 */

import { isImeEventGuarded } from "./ime-guard.js";
import { mcIcon, mcIconLabel } from "./mc-icons.js";

export const DESKTOP_CANVAS_OVERLAY_GROUPS = Object.freeze([
  "ge-search-shell",
  "ge-topright-controls",
  "ge-layer-deck",
  "map-fab-rail",
  "ge-right-hud",
]);

export const DARK_BASEMAP_MODES = new Set(["satellite", "sentinel2", "night"]);

export function isDarkBasemapLayer(layerMode = "vector3d", { offlineActive = false } = {}) {
  if (offlineActive) return false;
  return DARK_BASEMAP_MODES.has(String(layerMode || "").trim().toLowerCase());
}

export function syncMapDarkBasemapClass(worldLayer, { layerMode = "vector3d", offlineActive = false } = {}) {
  if (!worldLayer?.classList) return false;
  const dark = isDarkBasemapLayer(layerMode, { offlineActive });
  worldLayer.classList.toggle("is-dark-basemap", dark);
  if (worldLayer.dataset) worldLayer.dataset.mapSurface = dark ? "dark" : "light";
  return dark;
}

/**
 * 右上角「视图与天光」磨砂折叠浮层：把 沉浸大图 / 全屏 / 独立全屏页 + 太阳昼夜胶囊统一收纳，
 * 保留所有原 DOM ID，消除右上角 3 层黑条堆叠。
 */
export function mountViewportSolarPopover(topRight, { vpRow, solarBadge, on }) {
  if (!topRight || !vpRow || !solarBadge || typeof document === "undefined") return { close() {} };
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.id = "btn-ge-vp-menu";
  trigger.className = "mc-ge-vp-menu-btn";
  trigger.setAttribute("aria-haspopup", "dialog");
  trigger.setAttribute("aria-expanded", "false");
  trigger.setAttribute("aria-controls", "ge-vp-popover");
  trigger.title = "展开视图与天光选项（沉浸大图、全屏、独立页与真实昼夜）";
  trigger.innerHTML = `${mcIcon("sun")}<span>视图与天光</span><span class="mc-ge-caret" aria-hidden="true">▾</span>`;

  const popover = document.createElement("div");
  popover.id = "ge-vp-popover";
  popover.className = "mc-ge-vp-popover";
  popover.setAttribute("role", "dialog");
  popover.setAttribute("aria-label", "视图与天光控制");
  popover.hidden = true;
  popover.append(vpRow, solarBadge);

  const setOpen = (open) => {
    const next = Boolean(open);
    popover.hidden = !next;
    trigger.setAttribute("aria-expanded", String(next));
    trigger.classList.toggle("is-active", next);
  };

  on(trigger, "click", (ev) => {
    ev.stopPropagation();
    setOpen(popover.hidden);
  });
  on(document, "click", (ev) => {
    if (!popover.hidden && !topRight.contains(ev.target)) setOpen(false);
  });
  on(document, "keydown", (ev) => {
    if (!isImeEventGuarded(ev) && ev.key === "Escape" && !popover.hidden) setOpen(false);
  });

  topRight.append(trigger, popover);
  return { trigger, popover, setOpen, close: () => setOpen(false) };
}

/**
 * 右下角精简导航簇 + 「⋯ 更多探索工具」磨砂玻璃浮层：
 * - 主控只留 4 项：2D/3D、指南针、±缩放、⋯ 探索工具
 * - 高阶工具（360°街景 / 环绕巡航 / 手气不错 / 测距 / 飞往我的位置 / 飞往伙伴 / 快捷键引导 + 坐标遥测开关）
 *   全部优雅收纳在可展开玻璃浮层内，零功能损失且保留全部原有 DOM ID。
 */
export function mountCompactToolsMoreCluster(
  cluster,
  rightHud,
  { primaryControls = [], overflowItems = [], telemetry = null, on }
) {
  if (!cluster || !rightHud || typeof document === "undefined") return { close() {} };

  const btnMore = document.createElement("button");
  btnMore.type = "button";
  btnMore.id = "btn-ge-tools-more";
  btnMore.className = "mc-ge-circle-btn is-more-btn";
  btnMore.setAttribute("aria-haspopup", "dialog");
  btnMore.setAttribute("aria-expanded", "false");
  btnMore.setAttribute("aria-controls", "ge-tools-more-popover");
  btnMore.title = "更多探索工具（街景、环绕巡航、测距、手气不错与快捷键）";
  btnMore.setAttribute("aria-label", "更多探索工具");
  btnMore.textContent = "⋯";

  const popover = document.createElement("div");
  popover.id = "ge-tools-more-popover";
  popover.className = "mc-ge-tools-popover";
  popover.setAttribute("role", "dialog");
  popover.setAttribute("aria-label", "更多探索与测量工具");
  popover.hidden = true;

  const head = document.createElement("div");
  head.className = "mc-ge-tp-head";
  const headTitle = document.createElement("span");
  headTitle.className = "mc-ge-tp-title";
  headTitle.textContent = "探索工具";
  head.appendChild(headTitle);

  if (telemetry) {
    telemetry.classList.add("is-compact");
    const btnTelem = document.createElement("button");
    btnTelem.type = "button";
    btnTelem.id = "btn-ge-toggle-telemetry";
    btnTelem.className = "mc-ge-tp-telem-btn";
    btnTelem.textContent = "展开坐标信息";
    btnTelem.setAttribute("aria-pressed", "false");
    on(btnTelem, "click", () => {
      const expanded = telemetry.classList.toggle("is-expanded");
      telemetry.classList.toggle("is-compact", !expanded);
      btnTelem.textContent = expanded ? "精简比例尺" : "展开坐标信息";
      btnTelem.setAttribute("aria-pressed", String(expanded));
    });
    head.appendChild(btnTelem);
  }

  const grid = document.createElement("div");
  grid.className = "mc-ge-tp-grid";
  for (const item of overflowItems) {
    if (!item?.el) continue;
    const row = document.createElement("div");
    row.className = "mc-ge-tp-cell";
    item.el.classList.add("is-in-tools-popover");
    const lbl = document.createElement("span");
    lbl.className = "mc-ge-tp-lbl";
    lbl.textContent = item.label || "";
    item.el.appendChild(lbl);
    row.appendChild(item.el);
    grid.appendChild(row);
  }

  popover.append(head, grid);
  cluster.append(...primaryControls, btnMore);
  rightHud.appendChild(popover);

  const syncToolsPopoverPosition = () => {
    if (popover.hidden || !popover.style) return;
    if (typeof document.querySelector !== "function" || typeof rightHud.getBoundingClientRect !== "function") return;
    const fabEl = document.querySelector("#view-map .mc-map-fab-stack");
    const fabStyle = fabEl && typeof window !== "undefined" && typeof window.getComputedStyle === "function"
      ? window.getComputedStyle(fabEl)
      : null;
    const fabVisible = Boolean(fabEl && (!fabStyle || (fabStyle.display !== "none" && fabStyle.visibility !== "hidden")));
    const fabRect = fabVisible && typeof fabEl.getBoundingClientRect === "function" ? fabEl.getBoundingClientRect() : null;
    const hudRect = rightHud.getBoundingClientRect();
    if (fabRect && fabRect.width > 0 && fabRect.height > 0 && hudRect && hudRect.width > 0) {
      const clearRight = Math.max(98, Math.ceil(hudRect.right - fabRect.left + 12));
      popover.style.right = `${clearRight}px`;
      popover.style.bottom = "84px";
    } else {
      popover.style.right = "";
      popover.style.bottom = "";
    }
  };

  const setOpen = (open) => {
    const next = Boolean(open);
    popover.hidden = !next;
    btnMore.setAttribute("aria-expanded", String(next));
    btnMore.classList.toggle("is-active", next);
    if (next) syncToolsPopoverPosition();
  };

  on(btnMore, "click", (ev) => {
    ev.stopPropagation();
    setOpen(popover.hidden);
  });
  on(document, "click", (ev) => {
    if (!popover.hidden && !popover.contains(ev.target) && !btnMore.contains(ev.target)) setOpen(false);
  });
  on(document, "keydown", (ev) => {
    if (!isImeEventGuarded(ev) && ev.key === "Escape" && !popover.hidden) setOpen(false);
  });
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    on(window, "resize", syncToolsPopoverPosition, { passive: true });
  }

  return { btnMore, popover, setOpen, close: () => setOpen(false) };
}

/**
 * 绑定右侧精简 FAB 栏中的「图层」可展开浮层（收纳 足迹 / 迷雾 / 照片），将右侧 7 键精简为 4 键。
 */
export function bindFabLayersPopover({ on, signal } = {}) {
  if (typeof document === "undefined") return { close() {}, destroy() {} };
  const wrap = document.getElementById("fab-layers-wrap");
  const toggleBtn = document.getElementById("fab-layers-toggle");
  const pop = document.getElementById("fab-layers-popover");
  if (!wrap || !toggleBtn || !pop) return { close() {}, destroy() {} };

  const ownAc = !on && !signal && typeof AbortController === "function" ? new AbortController() : null;
  const effSignal = signal || ownAc?.signal;
  const cleanups = [];
  const setOpen = (open) => {
    const next = Boolean(open);
    pop.hidden = !next;
    toggleBtn.setAttribute("aria-expanded", String(next));
    toggleBtn.classList.toggle("is-open", next);
  };

  const listen = typeof on === "function"
    ? on
    : (el, ev, fn) => {
        el.addEventListener(ev, fn, effSignal ? { signal: effSignal } : undefined);
        cleanups.push(() => el.removeEventListener(ev, fn));
      };

  listen(toggleBtn, "click", (ev) => {
    ev.stopPropagation();
    setOpen(pop.hidden);
  });
  listen(document, "click", (ev) => {
    if (!pop.hidden && !wrap.contains(ev.target)) setOpen(false);
  });
  listen(document, "keydown", (ev) => {
    if (!isImeEventGuarded(ev) && ev.key === "Escape" && !pop.hidden) setOpen(false);
  });
  return {
    setOpen,
    close: () => setOpen(false),
    destroy() {
      ownAc?.abort?.();
      for (const fn of cleanups) { try { fn(); } catch (_) {} }
      cleanups.length = 0;
    },
  };
}

/**
 * 在左下角图层弹层补齐「矢量手绘」与「全球视角」直达按钮，确保隐藏顶栏重复 5 键后零功能缺失。
 */
export function appendQuickViewActionsToLayerPopover(secondaryRow, { onOpenCustomVector, onFlyToGlobe, on }) {
  if (!secondaryRow || typeof document === "undefined") return [];
  const created = [];
  const mkSec = (id, icon, label, handler) => {
    const b = document.createElement("button");
    b.type = "button";
    b.id = id;
    b.className = "mc-ge-lp-sec-btn";
    b.innerHTML = mcIconLabel(icon, label);
    on(b, "click", handler);
    secondaryRow.appendChild(b);
    created.push(b);
    return b;
  };
  mkSec("btn-ge-lp-custom-vector", "leaf", "矢量手绘", () => {
    if (typeof onOpenCustomVector === "function") onOpenCustomVector();
    else document.getElementById("btn-sub-custom")?.click?.();
  });
  mkSec("btn-ge-lp-globe-view", "globe", "全球视角", () => {
    if (typeof onFlyToGlobe === "function") onFlyToGlobe();
    else document.getElementById("btn-globe-overview")?.click?.();
  });
  return created;
}

/**
 * 构建独立全屏页地址弹层（从 map-google-earth-hud.js 拆出以保持模块精炼）。
 */
export function buildStandaloneAddressPopover(topRight, { btnPopout, callbacks, copyTextSafe, on }) {
  const mk = (tag, cls, text = "") => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    return el;
  };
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
  on(spClose, "click", () => { standalonePopover.hidden = true; btnPopout.focus(); });
  spHead.appendChild(spClose);

  const spUrlRow = mk("div", "mc-ge-sp-url-row");
  const spUrlInput = document.createElement("input");
  spUrlInput.type = "text"; spUrlInput.readOnly = true;
  spUrlInput.className = "mc-ge-sp-input"; spUrlInput.id = "ge-standalone-url-input";
  spUrlInput.setAttribute("aria-label", "独立全屏页链接");
  const spCopyBtn = mk("button", "mc-ge-sp-copy-btn");
  spCopyBtn.type = "button"; spCopyBtn.id = "btn-ge-copy-standalone";
  spCopyBtn.innerHTML = mcIconLabel("clipboard", "复制链接");
  spUrlRow.append(spUrlInput, spCopyBtn);

  const spFoot = mk("div", "mc-ge-sp-foot");
  const spHint = mk("span", "mc-ge-sp-hint", "当前已自动展开沉浸满屏；如浏览器拦截弹窗，请一键复制链接到新标签页打开。");
  const spDirectLink = document.createElement("a");
  spDirectLink.className = "mc-ge-sp-link"; spDirectLink.id = "link-ge-standalone-direct";
  spDirectLink.target = "_blank"; spDirectLink.rel = "noopener noreferrer";
  spDirectLink.textContent = "新标签打开 ↗";
  spFoot.append(spHint, spDirectLink);
  standalonePopover.append(spHead, spUrlRow, spFoot);
  topRight.appendChild(standalonePopover);

  const openStandalonePopover = (url) => {
    spUrlInput.value = url;
    spDirectLink.href = url;
    spHint.textContent = "浏览器未打开新标签。可复制此地址，或直接打开链接。";
    standalonePopover.hidden = false;
    spCopyBtn.focus();
    spCopyBtn.innerHTML = mcIconLabel("clipboard", "复制链接");
    spCopyBtn.classList.remove("is-copied");
  };
  const checkAddress = () => {
    if (spUrlInput.value && spUrlInput.value === callbacks.getStandaloneUrl?.()) return true;
    spUrlInput.value = "";
    spDirectLink.removeAttribute("href");
    standalonePopover.hidden = true;
    return false;
  };
  on(spDirectLink, "click", (event) => { if (!checkAddress()) event.preventDefault(); });
  on(spCopyBtn, "click", async () => {
    if (!checkAddress()) return;
    const ok = await copyTextSafe(spUrlInput.value, spUrlInput);
    if (ok) {
      spCopyBtn.textContent = "✓ 已复制";
      spCopyBtn.classList.add("is-copied");
      callbacks.onToast?.("已复制独立地图链接。");
      setTimeout(() => { spCopyBtn.innerHTML = mcIconLabel("clipboard", "复制链接"); spCopyBtn.classList.remove("is-copied"); }, 2200);
    } else {
      spUrlInput.focus(); spUrlInput.select();
      callbacks.onToast?.("已选中链接，请按 Ctrl+C 复制后在浏览器新标签页打开", "warn");
    }
  });
  return { standalonePopover, openStandalonePopover, checkAddress };
}
