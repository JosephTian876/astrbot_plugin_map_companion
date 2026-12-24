/**
 * 陪伴地图 · Apple Maps / Google Earth Mobile 级移动端 3D 地球交互 HUD 模块
 * (mobile-map-hud.js)
 * ----------------------------------------------------------------------------
 * 职责单一、低耦合、100% 沙盒 iframe 安全、0 裸本地存储、桌面端 0 像素影响：
 * 1. 顶部单行自适应底图模式胶囊条 (`#mc-m-mode-bar`)：
 *    [3D建筑 | 卫星地球 | 实景夜景 | 矢量手绘 | 全球] + 原地平滑展开搜索钮 (`🔍`) + 菜单钮 (`☰`)。
 * 2. 右侧拇指顺手 4 组竖排浮钮轨 (`#mc-mobile-map-rail`，0 backdrop-filter)：
 *    - 组 1：定位TA / 我的位置（单击定位自己 · 双击或长按双城全景）/ 进屋
 *    - 组 2：足迹 / 迷雾 / 照片 / 2D-3D 倾角 (`0°↔56°`)
 *    - 组 3：单手紧凑 `[+ / −]` 缩放胶囊
 *    - 组 4：`⋯` 更多工具（测距/街景/环绕/昼夜/离线包/渲染档位/完整图层）
 * 3. 轻点地图空白处沉浸观球（`220ms cubic-bezier(0.22, 1, 0.36, 1)`，兼容 `prefers-reduced-motion`）。
 * 4. 底部比例尺 + 离线重连轻胶囊宿主页 + 智能指南针 (`|bearing| > 1.5°` 浮现)。
 */

import { watchMobileMapLayout } from "./mobile-map-layout.js";
import { roleMonogram } from "./avatar-state.js";
import { mcIcon } from "./mc-icons.js";
import { resolveSafeAvatarSrc } from "./api-client.js";

export const MOBILE_MODE_ITEMS = Object.freeze([
  Object.freeze({ id: "vector3d", label: "3D建筑", short: "建筑", icon: "building", title: "3D 立体城市建筑地球" }),
  Object.freeze({ id: "satellite", label: "卫星地球", short: "卫星", icon: "satellite", title: "高清蓝宝石真实卫星地球" }),
  Object.freeze({ id: "night", label: "实景夜景", short: "夜景", icon: "moon", title: "NASA 黑大理石实景夜景地球" }),
  Object.freeze({ id: "custom", label: "矢量手绘", short: "手绘", icon: "leaf", title: "手绘插画矢量地图" }),
  Object.freeze({ id: "globe", label: "全球", short: "全球", icon: "globe", title: "太空俯瞰 3D 地球与双城金色弧线" }),
]);

const INTERACTIVE_EXCLUDE_SEL =
  "button, a, input, textarea, select, label, [role='button'], [role='dialog'], " +
  ".maplibregl-marker, .maplibregl-ctrl, .maplibregl-popup, .mc-ml-pin, .mc-role-pin-pill, " +
  ".mc-ge-search-pin, .mc-earth-reload-banner, .mc-hud-travel-eta, .mc-sky-ribbon-badge, .mc-ge-gps-status-pill, " +
  "#mc-m-mode-bar, #mc-mobile-map-rail, #mc-m-layers-popover, #mobile-sheet, #ge-search-shell, #mc-mobile-bottom-chrome, " +
  "#mc-m-top-stack, #mc-offline-reconnect-pill, .mc-ge-knowledge-card, .mc-ge-search-dropdown, .mc-modal, .mc-popover";

export function resolveActiveModePillId(state = {}, engine = null) {
  if (state?.mapSubView === "custom") return "custom";
  const mlZoom = Number(engine?.mlMap?.getZoom?.());
  if (Number.isFinite(mlZoom) && mlZoom > 0 && mlZoom < 3.6 && engine?._globeOverviewPinned) {
    return "globe";
  }
  const layer = String(engine?.currentLayerMode || state?.mapLayerMode || "vector3d").trim().toLowerCase();
  if (layer === "satellite" || layer === "sentinel2") return "satellite";
  if (layer === "night") return "night";
  return "vector3d";
}

export function resolveTiltState(engine = null, state = {}) {
  const isCustom = state?.mapSubView === "custom";
  const rawPitch = Number(engine?.mlMap?.getPitch?.());
  const is3d = Number.isFinite(rawPitch) ? rawPitch >= 15 : state?.is3dTilt !== false;
  return { is3d, disabled: isCustom, label: is3d ? "3D" : "2D" };
}

export function mountMobileMapHud(
  ctrl,
  {
    doc = typeof document !== "undefined" ? document : null,
    win = doc?.defaultView || (typeof window !== "undefined" ? window : null),
    tapDebounceMs = 240,
  } = {}
) {
  if (!ctrl || !doc) return null;
  const viewMap = doc.getElementById("view-map");
  if (!viewMap) return null;

  let searchOpen = false;
  let hudHidden = false;
  let layersOpen = false;
  let lastUserLocTapAt = 0;
  let userLocLongTimer = null;
  let userLocLongFired = false;
  const _cleanups = [];

  const setLayersOpen = (next) => {
    const flag = Boolean(next);
    const pop = doc.getElementById("mc-m-layers-popover");
    const btn = doc.getElementById("btn-m-rail-layers-toggle");
    layersOpen = Boolean(flag && pop);
    if (pop) pop.hidden = !layersOpen;
    if (btn) {
      btn.setAttribute("aria-expanded", String(layersOpen));
      btn.classList.toggle("is-popover-open", layersOpen);
    }
  };

  const setHudHidden = (next) => {
    const flag = Boolean(next);
    if (hudHidden === flag) return;
    hudHidden = flag;
    if (flag && searchOpen) setSearchOpen(false);
    if (flag && layersOpen) setLayersOpen(false);
    for (const id of ["mc-m-mode-bar", "mc-mobile-map-rail", "mc-mobile-bottom-chrome", "btn-m-quick-map"]) {
      const el = doc.getElementById(id);
      if (!el) continue;
      if (flag && el.contains?.(doc.activeElement)) doc.activeElement?.blur?.();
      el.inert = flag || (id === "mc-mobile-bottom-chrome" && el.classList.contains("is-sheet-raised"));
    }
    viewMap.classList.toggle("is-m-hud-hidden", flag);
    const mainSheet = doc.getElementById("mobile-sheet");
    if (mainSheet) {
      const hide = flag && (mainSheet.dataset.snap || "peek") === "peek";
      if (hide && mainSheet.contains?.(doc.activeElement)) doc.activeElement?.blur?.();
      mainSheet.classList.toggle("is-immersive-hidden", hide);
      mainSheet.inert = hide || mainSheet.classList.contains("is-hidden") || mainSheet.classList.contains("is-obscured");
    }
  };

  let searchInput = null;
  const setSearchOpen = (open, { restore = true } = {}) => {
    if (!open && !searchOpen) return false;
    const bar = doc.getElementById("mc-m-mode-bar");
    const trigger = doc.getElementById("btn-m-mode-search");
    const shell = doc.getElementById("ge-search-shell");
    const previous = searchInput;
    if (open) {
      setHudHidden(false);
      setLayersOpen(false);
      ensureSearchCloseBtn();
      const state = ctrl.getState?.();
      const world = doc.getElementById("map-layer-world");
      const input = doc.getElementById("ge-search-input");
      if (state?.mapSubView !== "custom" && world?.classList.contains("is-active") && shell?.contains(input)) {
        viewMap.classList.add("is-m-search-open");
        if (input.getClientRects().length && !input.disabled) {
          input.focus({ preventScroll: true });
          if (doc.activeElement === input) searchInput = input;
        }
      }
    } else {
      searchInput = null;
      ctrl.app?.mapEngine?.geHud?.cancelSearch?.();
      previous?.blur?.();
    }
    searchOpen = Boolean(searchInput);
    viewMap.classList.toggle("is-m-search-open", searchOpen);
    if (bar) bar.inert = searchOpen || hudHidden;
    trigger?.setAttribute("aria-expanded", String(searchOpen));
    if (open && !searchOpen) doc.getElementById("btn-open-global-search")?.click();
    else if (!open && restore && !hudHidden) trigger?.focus?.({ preventScroll: true });
    return searchOpen;
  };

  const ensureSearchCloseBtn = () => {
    const searchBar = doc.querySelector("#ge-search-shell .mc-ge-search-bar");
    if (!searchBar || doc.getElementById("btn-m-search-close")) return;
    const closeBtn = doc.createElement("button");
    closeBtn.type = "button";
    closeBtn.id = "btn-m-search-close";
    closeBtn.className = "mc-m-search-close";
    closeBtn.setAttribute("aria-label", "收起地图搜索");
    closeBtn.title = "收起搜索栏";
    closeBtn.textContent = "✕";
    closeBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      setSearchOpen(false);
    });
    searchBar.appendChild(closeBtn);
  };

  // 1. 顶部单行自适应底图模式胶囊条 + 🔍 + ☰
  if (!doc.getElementById("mc-m-mode-bar")) {
    const bar = doc.createElement("div");
    bar.id = "mc-m-mode-bar";
    bar.className = "mc-m-mode-bar";
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "地球底图模式与快捷入口");
    bar.innerHTML = `
      <div class="mc-m-mode-pills" id="mc-m-mode-pills" role="tablist" aria-label="地球模式切换">
        ${MOBILE_MODE_ITEMS.map(
          (item) =>
            `<button type="button" class="mc-m-mode-pill" id="btn-m-mode-${item.id}" data-m-mode="${item.id}" role="tab" aria-selected="false" aria-label="${item.label}" title="${item.title}">
              <span class="mc-mode-full">${item.label}</span><span class="mc-mode-short">${item.short}</span>${mcIcon(item.icon)}
            </button>`
        ).join("")}
      </div>
      <div class="mc-m-mode-actions">
        <button type="button" class="mc-m-mode-ico-btn" id="btn-m-mode-search" aria-label="展开地图搜索" aria-expanded="false" title="搜索地球任意地点">${mcIcon("search")}</button>
        <button type="button" class="mc-m-mode-ico-btn mc-embed-menu-btn" id="btn-embed-search-menu" aria-label="更多菜单" title="手账、工坊、设置与离线包">${mcIcon("ellipsis")}</button>
      </div>
    `;
    const modes = Array.from(bar.querySelectorAll("[data-m-mode]"));
    modes.forEach((btn, index) => {
      btn.addEventListener("keydown", ev => {
        const next = { Home: 0, End: modes.length - 1, ArrowLeft: index - 1, ArrowRight: index + 1 }[ev.key];
        if (!Number.isInteger(next) || ev.altKey || ev.ctrlKey || ev.metaKey) return;
        ev.preventDefault();
        ev.stopPropagation();
        modes[(next + modes.length) % modes.length].focus();
      });
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const mode = btn.getAttribute("data-m-mode");
        ctrl.bridge?.triggerHaptic?.("light");
        const engine = ctrl.app?.mapEngine;
        if (mode === "custom") {
          if (engine) engine._globeOverviewPinned = false;
          ctrl.app?.switchMapSubView?.("custom");
        } else if (mode === "globe") {
          if (engine) engine._globeOverviewPinned = true;
          setLayersOpen(false);
          ctrl.collapseMainSheetToPeek?.();
          if (ctrl.getState?.()?.mapSubView === "custom") ctrl.app?.switchMapSubView?.("world");
          ctrl.app?.mapEngine?.flyToGlobe?.();
        } else {
          if (engine) engine._globeOverviewPinned = false;
          ctrl.app?.selectMapLayer?.(mode);
        }
        syncChrome(ctrl.getState?.());
      });
    });
    bar.querySelector("#btn-m-mode-search")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      setSearchOpen(!searchOpen);
    });
    bar.querySelector("#btn-embed-search-menu")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      ctrl.openSheet?.("overflow");
    });
    viewMap.appendChild(bar);
  }

  // 2. 右侧拇指顺手分组浮钮轨 (0 backdrop-filter)
  if (!doc.getElementById("btn-m-quick-map")) {
    const quick = doc.createElement("button");
    quick.id = "btn-m-quick-map";
    quick.type = "button";
    quick.className = "mc-btn";
    quick.setAttribute("aria-haspopup", "dialog");
    quick.setAttribute("aria-label", "地图工具与设置");
    quick.textContent = "工具";
    quick.addEventListener("click", () => ctrl.openSheet?.("quick-map"));
    viewMap.appendChild(quick);
  }
  let rail = doc.getElementById("mc-mobile-map-rail");
  if (!rail || !rail.querySelector?.("#btn-m-rail-tools")) {
    if (!rail) {
      rail = doc.createElement("div");
      rail.id = "mc-mobile-map-rail";
      rail.className = "mc-m-rail";
      rail.setAttribute("aria-label", "地图快捷控制轨");
      viewMap.appendChild(rail);
    }
    rail.innerHTML = `
      <div class="mc-m-rail-group" data-m-rail-group="locate" role="group" aria-label="定位控制">
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-locate-role" title="定位到伙伴所在位置" aria-label="定位TA">${mcIcon("locate")}</button>
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-locate-user" title="单击定位自己，双击或长按双城全景" aria-label="我的位置">${mcIcon("phone")}</button>
      </div>
      <div class="mc-m-rail-group" data-m-rail-group="layers" role="group" aria-label="图层与更多工具">
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-layers-toggle" aria-haspopup="dialog" aria-expanded="false" aria-controls="mc-m-layers-popover" title="切换足迹、迷雾、照片与 2D/3D 倾角" aria-label="图层">${mcIcon("layers")}</button>
        <button type="button" class="mc-m-rail-btn" id="btn-m-rail-tools" title="缩放、测距、街景、环绕、离线包与更多地图工具" aria-label="更多地图工具">${mcIcon("ellipsis")}</button>
      </div>
    `;

    let layersPop = doc.getElementById("mc-m-layers-popover");
    if (!layersPop) {
      layersPop = doc.createElement("div");
      layersPop.id = "mc-m-layers-popover";
      layersPop.className = "mc-m-layers-popover";
      layersPop.setAttribute("role", "dialog");
      layersPop.setAttribute("aria-label", "地图覆盖层与立体视角");
      layersPop.hidden = true;
      layersPop.innerHTML = `
        <button type="button" class="mc-m-layer-pop-btn" id="btn-m-rail-trails" title="显示或隐藏交通足迹弧线" aria-label="足迹" aria-pressed="true">${mcIcon("footprints")}<span class="mc-m-layer-pop-label">足迹</span><span class="mc-m-layer-pop-dot" aria-hidden="true"></span></button>
        <button type="button" class="mc-m-layer-pop-btn" id="btn-m-rail-fog" title="切换认知迷雾覆盖" aria-label="迷雾" aria-pressed="false">${mcIcon("fog")}<span class="mc-m-layer-pop-label">迷雾</span><span class="mc-m-layer-pop-dot" aria-hidden="true"></span></button>
        <button type="button" class="mc-m-layer-pop-btn" id="btn-m-rail-photos" title="显示或隐藏地点照片墙" aria-label="照片" aria-pressed="false">${mcIcon("camera")}<span class="mc-m-layer-pop-label">照片</span><span class="mc-m-layer-pop-dot" aria-hidden="true"></span></button>
        <button type="button" class="mc-m-layer-pop-btn mc-m-rail-tilt" id="btn-m-rail-tilt" title="平滑切换 2D 俯视 / 3D 立体倾角" aria-label="切换 2D 或 3D 视角" aria-pressed="true">${mcIcon("cube")}<span class="mc-m-layer-pop-label">立体视角</span><span class="mc-m-tilt-code" id="mc-m-tilt-code">3D</span></button>
        <button type="button" class="mc-m-layer-pop-btn mc-m-layer-pop-more" id="btn-m-layers-more" title="打开底图与路线完整设置">${mcIcon("sliders")}<span class="mc-m-layer-pop-label">更多底图…</span></button>
      `;
      viewMap.appendChild(layersPop);
    }

    let railAux = doc.getElementById("mc-m-rail-aux");
    if (!railAux) {
      railAux = doc.createElement("div");
      railAux.id = "mc-m-rail-aux";
      railAux.className = "mc-m-rail-aux";
      railAux.hidden = true;
      railAux.setAttribute("aria-hidden", "true");
      railAux.innerHTML = `
        <button type="button" id="btn-m-rail-indoor" tabindex="-1" hidden>进屋</button>
        <button type="button" id="btn-m-rail-zoom-in" tabindex="-1">放大</button>
        <button type="button" id="btn-m-rail-zoom-out" tabindex="-1">缩小</button>
      `;
      viewMap.appendChild(railAux);
    }

    rail.querySelector("#btn-m-rail-locate-role")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setLayersOpen(false);
      ctrl.bridge?.triggerHaptic?.("light");
      ctrl.app?.locateRole?.();
    });

    const userLocBtn = rail.querySelector("#btn-m-rail-locate-user");
    const clearUserLong = () => {
      if (userLocLongTimer !== null) { clearTimeout(userLocLongTimer); userLocLongTimer = null; }
    };
    userLocBtn?.addEventListener("pointerdown", () => {
      userLocLongFired = false;
      clearUserLong();
      userLocLongTimer = setTimeout(() => {
        userLocLongTimer = null;
        userLocLongFired = true;
        ctrl.bridge?.triggerHaptic?.("medium");
        ctrl._flyToDualCityOverview?.();
      }, 480);
    });
    userLocBtn?.addEventListener("pointerup", clearUserLong);
    userLocBtn?.addEventListener("pointercancel", clearUserLong);
    userLocBtn?.addEventListener("pointerleave", clearUserLong);
    userLocBtn?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setLayersOpen(false);
      clearUserLong();
      if (userLocLongFired) { userLocLongFired = false; return; }
      const nowTs = Date.now();
      if (nowTs - lastUserLocTapAt <= 320) {
        lastUserLocTapAt = 0;
        ctrl.bridge?.triggerHaptic?.("medium");
        ctrl._flyToDualCityOverview?.();
      } else {
        lastUserLocTapAt = nowTs;
        ctrl.bridge?.triggerHaptic?.("light");
        ctrl.app?.locateUser?.();
      }
    });

    rail.querySelector("#btn-m-rail-layers-toggle")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      setLayersOpen(!layersOpen);
    });

    layersPop.querySelector("#btn-m-rail-trails")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      doc.getElementById("fab-trails")?.click();
    });
    layersPop.querySelector("#btn-m-rail-fog")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      doc.getElementById("fab-fog")?.click();
    });
    layersPop.querySelector("#btn-m-rail-photos")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      setLayersOpen(false);
      doc.getElementById("fab-photos")?.click();
    });
    layersPop.querySelector("#btn-m-rail-tilt")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      const engine = ctrl.app?.mapEngine;
      const mlMap = engine?.mlMap;
      if (mlMap && typeof mlMap.easeTo === "function") {
        const is3d = Number(mlMap.getPitch?.() ?? 0) >= 15;
        const lite = Boolean(ctrl.getState?.()?.config?.lite_performance_mode);
        mlMap.easeTo({ pitch: is3d ? 0 : 56, bearing: is3d ? 0 : (mlMap.getBearing?.() || -16), duration: lite ? 220 : 480 });
      } else {
        engine?.toggle3dTilt?.();
      }
      setTimeout(() => syncTiltButton(ctrl.getState?.()), 120);
    });
    layersPop.querySelector("#btn-m-layers-more")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      setLayersOpen(false);
      ctrl.openSheet?.("layers");
    });

    railAux.querySelector("#btn-m-rail-indoor")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("medium");
      ctrl.app?.enterIndoorForPlace?.();
    });
    railAux.querySelector("#btn-m-rail-zoom-in")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      if (ctrl.getState?.()?.mapSubView === "custom") ctrl.app?.customCanvas?.zoomByStep?.(1.28);
      else ctrl.app?.mapEngine?.zoomIn?.();
    });
    railAux.querySelector("#btn-m-rail-zoom-out")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      if (ctrl.getState?.()?.mapSubView === "custom") ctrl.app?.customCanvas?.zoomByStep?.(0.78);
      else ctrl.app?.mapEngine?.zoomOut?.();
    });
    rail.querySelector("#btn-m-rail-tools")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      setLayersOpen(false);
      ctrl.bridge?.triggerHaptic?.("light");
      ctrl.openSheet?.("tools");
    });

    const onOutsideLayersClick = (ev) => {
      if (!layersOpen) return;
      const target = ev.target;
      if (layersPop.contains?.(target) || rail.querySelector("#btn-m-rail-layers-toggle")?.contains?.(target)) return;
      setLayersOpen(false);
    };
    if (typeof doc.addEventListener === "function") {
      doc.addEventListener("pointerdown", onOutsideLayersClick, { passive: true });
      _cleanups.push(() => doc.removeEventListener?.("pointerdown", onOutsideLayersClick));
    }
  }

  // 3. 底部比例尺 + 离线重连轻胶囊宿主页 + 智能指南针
  if (!doc.getElementById("mc-mobile-bottom-chrome")) {
    const bar = doc.createElement("div");
    bar.id = "mc-mobile-bottom-chrome";
    bar.className = "mc-m-bottom-chrome";
    bar.innerHTML = `
      <div class="mc-m-bottom-left" id="mc-mobile-bottom-left">
        <div class="mc-m-scale-pill" id="mc-mobile-scale-pill" aria-label="地图比例尺" hidden>
          <span class="mc-m-scale-line" id="mc-m-scale-line"></span>
          <span id="mc-m-scale-label"></span>
        </div>
      </div>
      <button type="button" class="mc-m-compass-btn" id="mc-mobile-compass" title="点击回正北方" aria-label="回正北方" hidden>
        <svg viewBox="0 0 32 32" width="22" height="22" id="mc-m-compass-needle" aria-hidden="true">
          <polygon points="16,4 20,16 16,13.5 12,16" fill="var(--mc-risk)" />
          <polygon points="16,28 20,16 16,18.5 12,16" fill="currentColor" opacity="0.55" />
          <circle cx="16" cy="16" r="2.2" fill="currentColor" />
        </svg>
      </button>
    `;
    bar.querySelector("#mc-mobile-compass")?.addEventListener("click", (ev) => {
      ev.stopPropagation();
      ctrl.bridge?.triggerHaptic?.("light");
      ctrl.app?.mapEngine?.resetNorth?.();
    });
    viewMap.appendChild(bar);
  }

  // 4. 轻点地图空白处沉浸观球（单指轻点 + 双击消抖 + 跨容器防卡死，再点唤醒）
  const engineHost = doc.getElementById("map-engine-host");
  if (engineHost && !engineHost.dataset.immersiveTapBound) {
    engineHost.dataset.immersiveTapBound = "1";
    let tapPtr = null;
    let multiTouch = false;
    let pendingTapTimer = null;
    let lastTapUpAt = 0;
    const activeIds = new Set();

    const cancelPendingTap = () => {
      if (pendingTapTimer !== null) {
        clearTimeout(pendingTapTimer);
        pendingTapTimer = null;
      }
    };
    const clearTap = (ev) => {
      if (ev && ev.pointerId !== undefined) activeIds.delete(ev.pointerId);
      if (activeIds.size === 0) multiTouch = false;
    };
    const resetAllPointers = () => {
      activeIds.clear();
      multiTouch = false;
      tapPtr = null;
      cancelPendingTap();
    };
    const isInsideEngineHost = (node) => Boolean(node && (node === engineHost || engineHost.contains?.(node)));

    engineHost.addEventListener("pointerdown", (ev) => {
      if (!ctrl.isMobileActive?.()) return;
      activeIds.add(ev.pointerId);
      if (activeIds.size > 1) { multiTouch = true; tapPtr = null; cancelPendingTap(); return; }
      const nowTs = Date.now();
      if (pendingTapTimer !== null || (lastTapUpAt && nowTs - lastTapUpAt <= Math.max(260, tapDebounceMs + 20))) {
        cancelPendingTap();
        tapPtr = null;
        lastTapUpAt = 0;
        return;
      }
      if (ev.target?.closest?.(INTERACTIVE_EXCLUDE_SEL)) { tapPtr = null; return; }
      const mlMap = ctrl.app?.mapEngine?.mlMap;
      tapPtr = {
        id: ev.pointerId,
        x: ev.clientX,
        y: ev.clientY,
        ts: nowTs,
        zoom: Number(mlMap?.getZoom?.()),
      };
      multiTouch = false;
    }, { capture: true, passive: true });

    engineHost.addEventListener("dblclick", () => { cancelPendingTap(); tapPtr = null; lastTapUpAt = 0; }, { capture: true, passive: true });
    engineHost.addEventListener("pointercancel", (ev) => { tapPtr = null; cancelPendingTap(); clearTap(ev); }, { capture: true, passive: true });
    engineHost.addEventListener("pointerup", (ev) => {
      const start = tapPtr;
      const wasMulti = multiTouch;
      tapPtr = null;
      clearTap(ev);
      if (!ctrl.isMobileActive?.() || !start || wasMulti || start.id !== ev.pointerId) return;
      if (searchOpen || ctrl._activeSheetType || ctrl.app?.mapEngine?.measureActive) return;
      const mainSheet = doc.getElementById("mobile-sheet");
      if (mainSheet && (mainSheet.dataset.snap || "peek") !== "peek") return;
      if (ev.target?.closest?.(INTERACTIVE_EXCLUDE_SEL)) return;
      const dist = Math.hypot(ev.clientX - start.x, ev.clientY - start.y);
      const dt = Date.now() - start.ts;
      if (dist <= 8 && dt <= 320) {
        cancelPendingTap();
        lastTapUpAt = Date.now();
        pendingTapTimer = setTimeout(() => {
          pendingTapTimer = null;
          if (!ctrl.isMobileActive?.() || searchOpen || ctrl._activeSheetType || ctrl.app?.mapEngine?.measureActive) return;
          if (multiTouch || activeIds.size > 0) return;
          const sheetNow = doc.getElementById("mobile-sheet");
          if (sheetNow && (sheetNow.dataset.snap || "peek") !== "peek") return;
          const mlMap = ctrl.app?.mapEngine?.mlMap;
          if (mlMap?.isZooming?.() || mlMap?.isMoving?.()) return;
          if (Number.isFinite(start.zoom)) {
            const zNow = Number(mlMap?.getZoom?.());
            if (Number.isFinite(zNow) && Math.abs(zNow - start.zoom) >= 0.05) return;
          }
          setHudHidden(!hudHidden);
        }, Math.max(0, Number(tapDebounceMs) || 0));
      }
    }, { capture: true, passive: true });

    const onWinPointerUpCapture = (ev) => {
      if (!isInsideEngineHost(ev.target)) { tapPtr = null; clearTap(ev); }
    };
    const onWinPointerCancelCapture = (ev) => { tapPtr = null; cancelPendingTap(); clearTap(ev); };
    const onDocVisibilityChange = () => { if (doc.hidden) resetAllPointers(); };
    if (win && typeof win.addEventListener === "function") {
      win.addEventListener("pointerup", onWinPointerUpCapture, { capture: true, passive: true });
      win.addEventListener("pointerup", clearTap, { capture: false, passive: true });
      win.addEventListener("pointercancel", onWinPointerCancelCapture, { capture: true, passive: true });
      win.addEventListener("blur", resetAllPointers, { passive: true });
      _cleanups.push(() => {
        win.removeEventListener?.("pointerup", onWinPointerUpCapture, { capture: true });
        win.removeEventListener?.("pointerup", clearTap, { capture: false });
        win.removeEventListener?.("pointercancel", onWinPointerCancelCapture, { capture: true });
        win.removeEventListener?.("blur", resetAllPointers);
      });
    }
    if (typeof doc.addEventListener === "function") {
      doc.addEventListener("visibilitychange", onDocVisibilityChange, { passive: true });
      _cleanups.push(() => doc.removeEventListener?.("visibilitychange", onDocVisibilityChange));
    }
    _cleanups.push(() => {
      cancelPendingTap();
      delete engineHost.dataset.immersiveTapBound;
    });
  }

  const syncTiltButton = (state = {}) => {
    const tiltBtn = doc.getElementById("btn-m-rail-tilt");
    const tiltCode = doc.getElementById("mc-m-tilt-code");
    if (!tiltBtn) return;
    const info = resolveTiltState(ctrl.app?.mapEngine, state);
    tiltBtn.disabled = info.disabled;
    tiltBtn.classList.toggle("is-active", !info.disabled && info.is3d);
    tiltBtn.setAttribute("aria-pressed", String(!info.disabled && info.is3d));
    if (tiltCode && tiltCode.textContent !== info.label) tiltCode.textContent = info.label;
  };

  const syncPeekAvatar = (state = {}) => {
    const handleRow = doc.querySelector("#mobile-sheet-handle .mc-sheet-header-row");
    if (!handleRow) return;
    let orb = doc.getElementById("sheet-role-avatar-mini");
    if (!orb) {
      orb = doc.createElement("span");
      orb.id = "sheet-role-avatar-mini";
      orb.className = "mc-sheet-mini-avatar";
      orb.setAttribute("aria-hidden", "true");
      handleRow.insertBefore(orb, handleRow.firstChild);
    }
    const snap = state?.scene_snapshot;
    const roleName = String(snap?.role_name || state?.world?.role_name || "伴").trim();
    const src = resolveSafeAvatarSrc(state, snap, ctrl.app?.apiClient);
    const mono = roleMonogram(roleName);
    orb.dataset.avatarMono = mono;
    if (src) {
      if (orb.dataset.avatarSrc !== src) {
        orb.dataset.avatarSrc = src;
        orb.textContent = "";
        const img = doc.createElement("img");
        img.src = src;
        img.alt = "";
        img.decoding = "async";
        img.addEventListener("error", () => {
          if (img.parentNode !== orb || orb.dataset.avatarSrc !== src) return;
          delete orb.dataset.avatarSrc;
          orb.textContent = orb.dataset.avatarMono;
        }, { once: true });
        orb.appendChild(img);
      }
    } else if (orb.dataset.avatarSrc || orb.textContent !== mono) {
      delete orb.dataset.avatarSrc;
      orb.textContent = mono;
    }
  };

  const syncChrome = (state = {}) => {
    if (searchOpen && (state?.mapSubView === "custom" || state?.activeView !== "map" || !searchInput?.isConnected)) {
      setSearchOpen(false, { restore: state?.activeView === "map" });
    }
    const activeId = resolveActiveModePillId(state, ctrl.app?.mapEngine);
    doc.querySelectorAll("#mc-m-mode-pills [data-m-mode]").forEach((btn) => {
      const active = btn.getAttribute("data-m-mode") === activeId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
      btn.tabIndex = active ? 0 : -1;
    });

    const isGroup = state?.scope === "group";
    const userLocBtn = doc.getElementById("btn-m-rail-locate-user");
    if (userLocBtn) userLocBtn.hidden = isGroup;
    const indoorBtn = doc.getElementById("btn-m-rail-indoor");
    if (indoorBtn) indoorBtn.hidden = !(state?.indoor_spaces || []).length;

    const trailsBtn = doc.getElementById("btn-m-rail-trails");
    const trailsOn = state?.showTrails !== false;
    trailsBtn?.classList.toggle("is-active", trailsOn);
    trailsBtn?.setAttribute("aria-pressed", String(trailsOn));

    const fogBtn = doc.getElementById("btn-m-rail-fog");
    const fogOn = Boolean(state?.showFog);
    fogBtn?.classList.toggle("is-active", fogOn);
    fogBtn?.setAttribute("aria-pressed", String(fogOn));

    const photosBtn = doc.getElementById("btn-m-rail-photos");
    const photosOn = Boolean(state?.photoWallOpen);
    photosBtn?.classList.toggle("is-active", photosOn);
    photosBtn?.setAttribute("aria-pressed", String(photosOn));

    syncTiltButton(state);
    syncPeekAvatar(state);
    ensureSearchCloseBtn();
  };

  const onSearchDetach = ev => {
    if (ev.target?.contains?.(searchInput)) setSearchOpen(false, { restore: false });
  };
  viewMap.addEventListener("mc-search-detach", onSearchDetach);
  _cleanups.push(() => viewMap.removeEventListener("mc-search-detach", onSearchDetach));
  _cleanups.push(watchMobileMapLayout(doc, win, () => ctrl.app?.mapEngine?.refreshMarkerVisibility?.()));

  const destroy = () => {
    if (userLocLongTimer !== null) {
      clearTimeout(userLocLongTimer);
      userLocLongTimer = null;
    }
    while (_cleanups.length) {
      const fn = _cleanups.pop();
      try { fn(); } catch (_) {}
    }
  };

  return {
    get isSearchOpen() { return searchOpen; },
    get isHudHidden() { return hudHidden; },
    get isLayersOpen() { return layersOpen; },
    openSearch: () => setSearchOpen(true),
    closeSearch: opts => setSearchOpen(false, opts),
    closeLayers: () => setLayersOpen(false),
    setHudHidden,
    syncTiltButton,
    syncChrome,
    destroy,
  };
}
