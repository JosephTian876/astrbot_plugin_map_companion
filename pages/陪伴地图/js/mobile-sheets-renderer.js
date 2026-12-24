/**
 * 陪伴地图 · 移动端玻璃底抽屉视图渲染器 (mobile-sheets-renderer.js)
 * ----------------------------------------------------------------------------
 * 渲染 7 类触控友好玻璃底抽屉：
 * - layers: 2×2 微缩制图 SVG 图层卡 + 全球视角 + 真实/虚拟 + 3D 光弧 + 实时叠加层
 * - tools: 足迹 / 迷雾 / 照片 / 2D-3D / 测距 / 街景 / 沉浸大图 / 全屏 / 离线包 / 使用指引
 * - overflow: 手账 / 工坊 / 设置 / 离线包 / 独立全屏页 (+ Android 客户端原生桥接入口)
 * - scene: 完整画幅/铺满舞台 / 纯净赏图 / 调整构图 / 神态 / 进屋平面 / 手账 / 场景记录
 * - indoor-space / indoor-floor / indoor-workshop: 空间切换 / 楼层切换 / 室内底图与软装工坊
 */

import { store } from "./state-store.js";
import { getStyleThumbSvg } from "./layer-popover-art.js";
import { mcIcon } from "./mc-icons.js";
import { resolveLinkageStatus } from "./linkage-core.js";

const ROUTE_LINE_MODES = Object.freeze(["arc_3d", "ground_xray", "hover_only", "nav_on_demand"]);
const ROUTE_LINE_MODE_META = Object.freeze({
  arc_3d: { id: "arc_3d", label: "3D 凌空光弧", shortLabel: "3D 光弧", desc: "高细分丝滑 C¹ 立体光弧自适应拱高飞越建筑屋顶，零遮挡" },
  ground_xray: { id: "ground_xray", label: "贴地透视路线", shortLabel: "贴地透视", desc: "原生贴地矢量路线 + 建筑轻盈透视虚影，零地形闪烁、零霓虹糊斑" },
  hover_only: { id: "hover_only", label: "极简纯净·悬停升弧", shortLabel: "悬停升弧", desc: "平时零线条干扰，悬停下一站或选中地标时丝滑升起光弧" },
  nav_on_demand: { id: "nav_on_demand", label: "仅导航与悬停显示", shortLabel: "导航按需", desc: "仅在通勤途中或悬停选中地标时显示路线，静息画布纯净无干扰" },
});

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const CUSTOM_VECTOR_THUMB_SVG = `<svg viewBox="0 0 120 72" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
  <rect width="120" height="72" fill="#efe7d7"/>
  <path d="M0 52 Q36 38 72 48 T120 42 V72 H0 Z" fill="#d9e5cf"/>
  <path d="M12 24 Q42 10 78 28 T112 18" fill="none" stroke="#a67c52" stroke-width="2" stroke-dasharray="4 3"/>
  <circle cx="38" cy="24" r="5" fill="#9a6f45"/><circle cx="84" cy="36" r="5" fill="#507144"/>
</svg>`;

function renderFullBleedThumb(modeId) {
  if (modeId === "custom") return CUSTOM_VECTOR_THUMB_SVG;
  const raw = String(getStyleThumbSvg(modeId, `mob_${modeId}`) || "");
  return raw.includes("preserveAspectRatio") ? raw : raw.replace("<svg ", '<svg preserveAspectRatio="xMidYMid slice" ');
}

export function renderMobileBottomSheet(ctx, type, titleEl, bodyEl) {
  if (!type || !titleEl || !bodyEl) return;
  if (type === "quick-map") return renderQuickMap(ctx, titleEl, bodyEl);
  if (type === "layers") return renderLayersSheet(ctx, titleEl, bodyEl);
  if (type === "tools") return renderToolsSheet(ctx, titleEl, bodyEl);
  if (type === "overflow") return renderOverflowSheet(ctx, titleEl, bodyEl);
  if (type === "scene") return renderSceneSheet(ctx, titleEl, bodyEl);
  if (type === "indoor-space") return renderIndoorSpaceSheet(ctx, titleEl, bodyEl);
  if (type === "indoor-floor") return renderIndoorFloorSheet(ctx, titleEl, bodyEl);
  if (type === "indoor-workshop") return renderIndoorWorkshopSheet(ctx, titleEl, bodyEl);
}

function renderLayersSheet(ctx, titleEl, bodyEl) {
  const state = store.state;
  const engine = ctx.app?.mapEngine;
  const isCustom = state.mapSubView === "custom";
  const layerMode = state.mapLayerMode || engine?.currentLayerMode || "vector3d";
  const routeMode = state.ui_prefs?.route_line_mode || engine?.routeLineMode || "arc_3d";

  titleEl.innerHTML = `${mcIcon("layers")}<span>地图图层与立体视角</span>`;

  const cards = [
    { id: "vector3d", label: "3D 建筑", sub: "立体街区", active: !isCustom && layerMode === "vector3d" },
    { id: "satellite", label: "卫星地球", sub: "实景航拍", active: !isCustom && layerMode === "satellite" },
    { id: "night", label: "实景夜景", sub: "灯火星空", active: !isCustom && layerMode === "night" },
    { id: "custom", label: "矢量手绘", sub: "插画图集", active: isCustom },
  ];

  bodyEl.innerHTML = `
    <div class="mc-m-layer-grid">
      ${cards
        .map(
          (c) => `
        <button type="button" class="mc-m-layer-card ${c.active ? "is-active" : ""}" data-m-layer="${c.id}">
          <span class="mc-m-layer-art">${renderFullBleedThumb(c.id)}</span>
          <span class="mc-m-layer-meta">
            <span class="mc-m-layer-name">${c.label}</span>
            <span class="mc-m-layer-sub">${c.sub}</span>
          </span>
        </button>`
        )
        .join("")}
    </div>
    <div class="mc-m-bs-sec-label">视角与世界模式</div>
    <div class="mc-m-pill-row is-3">
      <button type="button" class="mc-m-pill-btn" data-m-layer-act="globe">${mcIcon("globe")} 全球视角</button>
      <button type="button" class="mc-m-pill-btn ${!isCustom ? "is-active" : ""}" data-m-layer-act="real">${mcIcon("compass")} 真实地球</button>
      <button type="button" class="mc-m-pill-btn ${isCustom ? "is-active" : ""}" data-m-layer-act="virtual">${mcIcon("leaf")} 虚拟手绘</button>
    </div>
    <div class="mc-m-bs-sec-label">更多底图与路线风格</div>
    <div class="mc-m-pill-row">
      <button type="button" class="mc-m-pill-btn ${!isCustom && layerMode === "sentinel2" ? "is-active" : ""}" data-m-layer="sentinel2">${mcIcon("satellite")} 无云卫星</button>
      <button type="button" class="mc-m-pill-btn ${!isCustom && layerMode === "classic" ? "is-active" : ""}" data-m-layer="classic">${mcIcon("map")} 经典政区</button>
    </div>
    <div class="mc-m-pill-row">
      ${ROUTE_LINE_MODES.map((rm) => {
        const meta = ROUTE_LINE_MODE_META[rm];
        return `<button type="button" class="mc-m-pill-btn ${routeMode === rm ? "is-active" : ""}" data-m-route="${rm}">${esc(meta.shortLabel)}</button>`;
      }).join("")}
    </div>
    <div class="mc-m-bs-sec-label">立体与实时叠加层</div>
    <div class="mc-m-pill-row">
      <button type="button" class="mc-m-pill-btn ${engine?.terrainEnabled ? "is-active" : ""}" data-m-overlay="terrain">${mcIcon("mountain")} 3D 山脉地形</button>
      <button type="button" class="mc-m-pill-btn ${engine?.labelsEnabled !== false ? "is-active" : ""}" data-m-overlay="labels">${mcIcon("tag")} 中文地名</button>
      <button type="button" class="mc-m-pill-btn ${engine?.cloudsEnabled ? "is-active" : ""}" data-m-overlay="clouds">${mcIcon("cloud")} 实时云层</button>
      <button type="button" class="mc-m-pill-btn ${engine?.realDayNight !== false ? "is-active" : ""}" data-m-overlay="daynight">${mcIcon("sun")} 真实昼夜</button>
    </div>
  `;

  bodyEl.querySelectorAll("[data-m-layer]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-m-layer");
      ctx.bridge.triggerHaptic("light");
      if (mode === "custom") ctx.app?.switchMapSubView?.("custom");
      else ctx.app?.selectMapLayer?.(mode);
      ctx.closeSheet();
    });
  });

  bodyEl.querySelectorAll("[data-m-layer-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-m-layer-act");
      ctx.bridge.triggerHaptic("light");
      if (act === "globe") {
        if (store.state.mapSubView === "custom") ctx.app?.switchMapSubView?.("world");
        ctx.app?.mapEngine?.flyToSpace?.();
      } else if (act === "real") {
        ctx.app?.switchMapSubView?.("world");
      } else if (act === "virtual") {
        ctx.app?.switchMapSubView?.("custom");
      }
      ctx.closeSheet();
    });
  });

  bodyEl.querySelectorAll("[data-m-route]").forEach((btn) => {
    btn.addEventListener("click", () => {
      ctx.app?.setRouteLineMode?.(btn.getAttribute("data-m-route"));
      ctx.refreshSheet();
    });
  });

  bodyEl.querySelectorAll("[data-m-overlay]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.getAttribute("data-m-overlay");
      if (k === "terrain") engine?.toggleTerrain?.();
      else if (k === "labels") engine?.toggleLabels?.();
      else if (k === "clouds") engine?.toggleWeatherClouds?.();
      else if (k === "daynight") engine?.toggleRealDayNight?.();
      ctx.refreshSheet();
    });
  });
}

// The regular controls remain the single source of action, availability and
// pressed state. The compact menu adds text labels and a dual-city shortcut.
function renderQuickMap(ctx, titleEl, bodyEl) {
  titleEl.textContent = "地图工具";
  bodyEl.replaceChildren();
  const grid = document.createElement("div");
  grid.className = "mc-m-quick-map";
  bodyEl.appendChild(grid);
  const action = (id, text, fallback) => {
    const source = document.getElementById(id);
    if (!fallback && (!source || source.hidden)) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mc-btn";
    button.dataset.quickMap = id;
    button.textContent = text || source.textContent;
    button.disabled = Boolean(source?.disabled);
    const pressed = source?.getAttribute("aria-pressed");
    if (pressed != null) button.setAttribute("aria-pressed", pressed);
    button.addEventListener("click", () => {
      if (!fallback && (!source.isConnected || source.disabled || source.hidden)) return;
      ctx.closeSheet();
      if (fallback) fallback();
      else source.click();
    });
    grid.appendChild(button);
  };
  const modes = document.getElementById("mc-m-mode-pills");
  if (modes && !modes.offsetWidth) {
    for (const mode of modes.querySelectorAll("[data-m-mode]")) {
      action(mode.id, mode.getAttribute("aria-label"));
    }
    const scale = document.getElementById("mc-m-scale-label");
    if (scale?.textContent && !scale.offsetWidth && !scale.closest("[hidden]")) {
      const reading = document.createElement("strong");
      reading.textContent = "地图比例尺  " + scale.textContent;
      grid.appendChild(reading);
    }
  }
  action("btn-m-rail-zoom-in", "放大");
  action("btn-m-rail-zoom-out", "缩小");
  action("btn-m-rail-locate-role", "定位伙伴");
  action("btn-m-rail-locate-user", "我的位置");
  if (store.state.scope !== "group") action("dual-city", "双城全景", () => ctx.app.mobileUx?._flyToDualCityOverview?.());
  action("btn-m-rail-indoor", "进屋");
  action("btn-m-rail-trails", "足迹");
  action("btn-m-rail-fog", "迷雾");
  action("btn-m-rail-photos", "照片墙");
  action("btn-m-rail-tilt", "立体视角");
  action("btn-m-rail-tools", "更多工具");
  const gps = document.getElementById("ge-gps-status-pill");
  if (gps && !gps.hidden && store.state.mapSubView !== "custom") {
    action("btn-ge-gps-status-help");
    action("btn-ge-gps-status-dismiss", "暂不提示定位");
  }
  const welcome = document.getElementById("world-welcome-card");
  if (welcome && !welcome.hidden) {
    const title = document.createElement("strong");
    title.textContent = "设定世界";
    grid.appendChild(title);
    action("btn-welcome-from-persona", "从已连接人设自动生成");
    action("btn-welcome-real-city", "选择真实城市");
    action("btn-welcome-pick-template", "选择世界模板");
    action("btn-welcome-dismiss", "跳过设定");
  }
}

function renderToolsSheet(ctx, titleEl, bodyEl) {
  const state = store.state;
  const engine = ctx.app?.mapEngine;
  const isCustom = state.mapSubView === "custom";
  const is3d = (engine?.mlMap?.getPitch?.() ?? 56) >= 15;
  const expanded = document.body.classList.contains("mc-globe-expanded");
  const theater = document.body.classList.contains("mc-theater-fullscreen") || Boolean(document.fullscreenElement);

  titleEl.innerHTML = `${mcIcon("toolbox")}<span>地图工具箱</span>`;

  const tiles = [
    { id: "measure", ico: mcIcon("ruler"), label: "地理测距", active: Boolean(engine?.measureActive), disabled: isCustom },
    { id: "streetview", ico: mcIcon("walk"), label: "360° 街景", active: false, disabled: isCustom },
    { id: "orbit", ico: mcIcon("orbit"), label: engine?.autoOrbiting ? "停止环绕" : "自动环绕", active: Boolean(engine?.autoOrbiting), disabled: isCustom },
    { id: "daynight", ico: mcIcon(engine?.realDayNight !== false ? "sun" : "bulb"), label: engine?.realDayNight !== false ? "真实昼夜" : "常亮视图", active: engine?.realDayNight !== false, disabled: isCustom },
    { id: "offline", ico: mcIcon("box"), label: "离线地图", active: Boolean(engine?._offlineGlobeActive) },
    { id: "render-tier", ico: mcIcon("sliders"), label: "渲染档位", active: false },
    { id: "layers", ico: mcIcon("layers"), label: "更多底图", active: false },
    { id: "terrain", ico: mcIcon("mountain"), label: "3D 地形", active: Boolean(engine?.terrainEnabled), disabled: isCustom },
    { id: "labels", ico: mcIcon("tag"), label: "中文地名", active: engine?.labelsEnabled !== false, disabled: isCustom },
    { id: "clouds", ico: mcIcon("cloud"), label: "实时云层", active: Boolean(engine?.cloudsEnabled), disabled: isCustom },
    { id: "lucky", ico: mcIcon("dice"), label: "随心漫游", active: false, disabled: isCustom },
    { id: "standalone", ico: mcIcon("popout"), label: "独立全屏页", active: false },
  ];

  const rawZoom = Number(engine?.mlMap?.getZoom?.());
  const zoomText = isCustom ? "画布缩放" : (Number.isFinite(rawZoom) ? `当前缩放 z${rawZoom.toFixed(1)}` : "精细缩放");

  bodyEl.innerHTML = `
    <div class="mc-m-bs-sec-label">精细缩放 <span class="mc-m-zoom-readout" id="mc-m-tool-zoom-readout">${zoomText}</span></div>
    <div class="mc-m-pill-row mc-m-zoom-row">
      <button type="button" class="mc-m-pill-btn" id="btn-m-tool-zoom-out" data-m-zoom="out">${mcIcon("minus")} 缩小视野</button>
      <button type="button" class="mc-m-pill-btn" id="btn-m-tool-zoom-in" data-m-zoom="in">${mcIcon("plus")} 放大视野</button>
    </div>
    <div class="mc-m-tool-grid">
      ${tiles
        .map(
          (t) => `
        <button type="button" class="mc-m-tool-tile ${t.active ? "is-active" : ""}" data-m-tool="${t.id}" ${t.disabled ? "disabled" : ""}>
          <span class="mc-m-tile-ico" aria-hidden="true">${t.ico}</span>
          <span>${t.label}</span>
        </button>`
        )
        .join("")}
    </div>
    ${
      isCustom
        ? `<div class="mc-m-bs-sec-label">手绘地图工坊</div>
           <div class="mc-m-pill-row">
             <button type="button" class="mc-m-pill-btn" data-m-custom-act="art">${mcIcon("brush")} 精绘 / 蒙版</button>
             <button type="button" class="mc-m-pill-btn" data-m-custom-act="edit">${mcIcon("edit")} 编辑地标</button>
           </div>`
        : `<div class="mc-m-bs-sec-label">地标与居所位置</div>
           <div class="mc-m-pill-row">
             <button type="button" class="mc-m-pill-btn ${state.workshopEditMode ? "is-active" : ""}" data-m-world-act="drag-edit">${mcIcon("edit")} ${state.workshopEditMode ? "退出拖拽编辑" : "拖拽编辑地标"}</button>
           </div>`
    }
  `;

  bodyEl.querySelectorAll("[data-m-zoom]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dir = btn.getAttribute("data-m-zoom");
      ctx.bridge.triggerHaptic("light");
      if (store.state.mapSubView === "custom") {
        ctx.app?.customCanvas?.zoomByStep?.(dir === "in" ? 1.28 : 0.78);
      } else if (dir === "in") {
        engine?.zoomIn?.();
      } else {
        engine?.zoomOut?.();
      }
      setTimeout(() => {
        const el = document.getElementById("mc-m-tool-zoom-readout");
        const z = Number(engine?.mlMap?.getZoom?.());
        if (el && Number.isFinite(z)) el.textContent = `当前缩放 z${z.toFixed(1)}`;
      }, 260);
    });
  });

  bodyEl.querySelectorAll("[data-m-tool]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-m-tool");
      ctx.bridge.triggerHaptic("light");
      if (id === "trails") { document.getElementById("fab-trails")?.click(); ctx.refreshSheet(); return; }
      if (id === "fog") { document.getElementById("fab-fog")?.click(); ctx.refreshSheet(); return; }
      if (id === "photos") { ctx.closeSheet(); document.getElementById("fab-photos")?.click(); return; }
      if (id === "tilt") { engine?.toggle3dTilt?.(); ctx.closeSheet(); return; }
      if (id === "measure") { engine?.toggleMeasureMode?.(); ctx.syncMeasureBar(); ctx.closeSheet(); return; }
      if (id === "orbit") { engine?.toggleAutoOrbit?.(); ctx.refreshSheet(); return; }
      if (id === "daynight") { engine?.toggleRealDayNight?.(); ctx.refreshSheet(); return; }
      if (id === "terrain") { engine?.toggleTerrain?.(); ctx.refreshSheet(); return; }
      if (id === "labels") { engine?.toggleLabels?.(); ctx.refreshSheet(); return; }
      if (id === "clouds") { engine?.toggleWeatherClouds?.(); ctx.refreshSheet(); return; }
      if (id === "layers") { ctx.app?.mobileUx?.openSheet?.("layers"); return; }
      if (id === "render-tier") {
        ctx.closeSheet();
        ctx.app?.ui?.openModal?.("modal-settings");
        setTimeout(() => {
          if (!document.getElementById("modal-settings")?.classList?.contains?.("is-open")) return;
          const reduced = Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
          document.getElementById("settings-engine-tier")?.scrollIntoView?.({ behavior: reduced ? "auto" : "smooth", block: "center" });
        }, 120);
        return;
      }
      if (id === "streetview") {
        ctx.closeSheet();
        const c = engine?.mlMap?.getCenter?.();
        engine?.openStreetViewAt?.(c?.lat, c?.lng, "当前视野");
        return;
      }
      if (id === "expand") {
        ctx.closeSheet();
        const expandBtn = document.getElementById("btn-ge-expand");
        if (expandBtn) expandBtn.click();
        else {
          const next = !document.body.classList.contains("mc-globe-expanded");
          document.body.classList.toggle("mc-globe-expanded", next);
          document.getElementById("mc-app")?.classList.toggle("mc-globe-expanded", next);
        }
        return;
      }
      if (id === "fullscreen") {
        ctx.closeSheet();
        const fsBtn = document.getElementById("btn-ge-fullscreen");
        if (fsBtn) fsBtn.click();
        else ctx.app?.openStandalonePage?.();
        return;
      }
      if (id === "offline") { ctx.closeSheet(); ctx.openOfflineManager(); return; }
      if (id === "guide") {
        ctx.closeSheet();
        const worldLayer = document.getElementById("map-layer-world");
        if (worldLayer && !isCustom) {
          import("./map-earth-tools.js?v=1.3.0")
            .then((m) => m?.openShortcutsModal?.(worldLayer, { onReplayTour: () => ctx.app?.replayOnboardingTour?.() }))
            .catch(() => ctx.app?.replayOnboardingTour?.());
        } else ctx.app?.replayOnboardingTour?.();
        return;
      }
      if (id === "lucky") { ctx.closeSheet(); engine?.flyToRandomWonder?.(); return; }
      if (id === "standalone") { ctx.closeSheet(); ctx.app?.openStandalonePage?.(); }
    });
  });

  bodyEl.querySelectorAll("[data-m-custom-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-m-custom-act");
      ctx.closeSheet();
      if (act === "art") document.getElementById("btn-vector-open-art-studio")?.click();
      else if (act === "edit") document.getElementById("btn-vector-edit-world")?.click();
    });
  });
  bodyEl.querySelectorAll("[data-m-world-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-m-world-act");
      ctx.closeSheet();
      if (act === "drag-edit") document.getElementById("btn-toggle-drag-edit")?.click();
    });
  });
}

function renderOverflowSheet(ctx, titleEl, bodyEl) {
  titleEl.innerHTML = `${mcIcon("menu")}<span>更多功能</span>`;
  const state = ctx.getState?.() || store.state || {};
  const diag = resolveLinkageStatus(state);
  const rows = [
    { id: "album", ico: mcIcon("mail"), label: "旅途手账画册", sub: "复古邮戳明信片" },
    { id: "workshop", ico: mcIcon("wrench"), label: "世界工坊", sub: "存档、编辑与分享" },
    { id: "cocreate", ico: mcIcon("edit"), label: "地图共创", sub: "提案、主题与便签" },
    { id: "settings", ico: mcIcon("settings"), label: "外观与地图设置", sub: "主题、头像与模式" },
    { id: "offline", ico: mcIcon("box"), label: "离线地图包管理", sub: "断网 3D 地球" },
    { id: "standalone", ico: mcIcon("popout"), label: "独立全屏页", sub: "浏览器全屏体验" },
  ];
  if (ctx.bridge.isEmbedded) {
    rows.push(
      { id: "native-privacy", ico: mcIcon("lock"), label: "定位隐私与权限", sub: "客户端设置" },
      { id: "native-radar", ico: mcIcon("radar"), label: "切换原生雷达", sub: "客户端视角" }
    );
  }
  const linkageCardHtml = `
    <div class="mc-m-linkage-card ${esc(diag.cls)}" data-linkage-status="${esc(diag.status)}">
      <div class="mc-m-linkage-head">
        <span class="mc-m-linkage-pill ${esc(diag.cls)}">
          <span class="mc-m-linkage-dot" aria-hidden="true"></span>
          <span>小屋联动 · ${esc(diag.badgeLabel)}</span>
        </span>
        <span class="mc-m-linkage-sub">${diag.connected ? "权限与同步诊断" : "独立运行"}</span>
      </div>
      <div class="mc-m-pill-row mc-m-linkage-actions">
        <button type="button" class="mc-m-pill-btn" data-m-ov="linkage-diag">逐项诊断</button>
        <button type="button" class="mc-m-pill-btn" data-m-ov="linkage-sync">立即同步</button>
      </div>
    </div>
  `;
  bodyEl.innerHTML = `${linkageCardHtml}<div class="mc-m-action-list">${rows
    .map(
      (r) => `<button type="button" class="mc-m-action-item" data-m-ov="${r.id}">
        <span class="mc-m-action-item-left"><span aria-hidden="true">${r.ico}</span><span>${r.label}</span></span>
        <span class="mc-m-action-item-sub">${r.sub}</span>
      </button>`
    )
    .join("")}</div>`;

  bodyEl.querySelectorAll("[data-m-ov]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-m-ov");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      if (id === "linkage-diag") {
        const anchor = document.getElementById("btn-mobile-overflow") || document.getElementById("btn-brand-icon");
        void import("./linkage-diagnostics.js?v=1.3.0").then((m) =>
          m.openLinkageDiagnosticPopover(anchor, ctx.getState?.() || store.state || {}, {
            onNavigateCottage: () => ctx.app?.openCottageAuthorization?.(),
            onSyncNow: () => ctx.app?.syncCompanionLinkageNow?.(),
          })
        );
      } else if (id === "linkage-sync") ctx.app?.syncCompanionLinkageNow?.();
      else if (id === "album") document.getElementById("btn-open-album")?.click();
      else if (id === "workshop") document.getElementById("btn-open-workshop")?.click();
      else if (id === "cocreate") ctx.app.cocreateStudio.open();
      else if (id === "settings") document.getElementById("btn-open-settings")?.click();
      else if (id === "offline") ctx.openOfflineManager();
      else if (id === "standalone") ctx.app?.openStandalonePage?.();
      else if (id === "native-privacy") ctx.bridge.openNativePrivacy();
      else if (id === "native-radar") ctx.bridge.openNativeRadar();
    });
  });
}

function formatSceneAutoArtNote(state) {
  if (!state || String(state.scope || "").toLowerCase() === "group") return "";
  const autoSt = state.scene_auto_art_status;
  if (!autoSt) return "";
  if (!autoSt.enabled) return "自动绘景：未开启（可在设置按需启用）";
  const rawTime = String(autoSt.last_triggered_at || "").trim();
  const m = rawTime.match(/(\d{2}-\d{2})[T ](\d{2}:\d{2})/);
  const shortTime = !rawTime ? "暂无记录" : m ? `${m[1]} ${m[2]}` : rawTime.slice(0, 16).replace("T", " ");
  return `上次绘景：${shortTime} · ${autoSt.last_skip_reason_zh || autoSt.status_label || "已就绪"}（今日 ${autoSt.daily_count || 0}/${autoSt.daily_limit || 8}）`;
}

function renderSceneSheet(ctx, titleEl, bodyEl) {
  titleEl.innerHTML = `${mcIcon("image")}<span>场景舞台选项</span>`;
  const stage = document.getElementById("scene-stage");
  const hasArt = Boolean(stage?.classList.contains("has-scene-art"));
  const fitMode = stage?.dataset?.artFit || "contain";
  const hasIndoor = !document.getElementById("btn-scene-indoor")?.hidden;
  const syncBtn = document.getElementById("btn-scene-sync-qq");
  const canSyncChat = Boolean(syncBtn && !syncBtn.hidden);
  const autoArtNote = formatSceneAutoArtNote(ctx.getState?.() || store.state || {});

  bodyEl.innerHTML = `
    ${
      hasArt
        ? `<div class="mc-m-bs-sec-label">画幅呈现模式</div>
           <div class="mc-m-pill-row">
             <button type="button" class="mc-m-pill-btn ${fitMode === "contain" ? "is-active" : ""}" data-m-scene="fit-contain">完整画幅</button>
             <button type="button" class="mc-m-pill-btn ${fitMode === "cover" ? "is-active" : ""}" data-m-scene="fit-cover">铺满舞台</button>
           </div>`
        : ""
    }
    <div class="mc-m-action-list">
      <button type="button" class="mc-m-action-item" data-m-scene="custom-art"><span class="mc-m-action-item-left">${mcIcon("palette")}<span>定制重绘</span></span><span class="mc-m-action-item-sub">需求 / 编图微调</span></button>
      ${hasArt ? `<button type="button" class="mc-m-action-item" data-m-scene="pure"><span class="mc-m-action-item-left">${mcIcon("eye")}<span>纯净赏图</span></span><span class="mc-m-action-item-sub">隐藏悬浮层</span></button>` : ""}
      ${hasArt && fitMode === "cover" ? `<button type="button" class="mc-m-action-item" data-m-scene="crop"><span class="mc-m-action-item-left">${mcIcon("target")}<span>调整构图焦点</span></span><span class="mc-m-action-item-sub">拖动微调</span></button>` : ""}
      ${canSyncChat ? `<button type="button" class="mc-m-action-item" data-m-scene="sync-qq"><span class="mc-m-action-item-left">${mcIcon("mail")}<span>更新私聊场景</span></span><span class="mc-m-action-item-sub">仅同步上下文</span></button>` : ""}
      <button type="button" class="mc-m-action-item" data-m-scene="mood"><span class="mc-m-action-item-left">${mcIcon("sliders")}<span>切换神态预览</span></span><span class="mc-m-action-item-sub">情绪联动</span></button>
      ${hasIndoor ? `<button type="button" class="mc-m-action-item" data-m-scene="indoor"><span class="mc-m-action-item-left">${mcIcon("home")}<span>进屋平面图</span></span><span class="mc-m-action-item-sub">查看居所</span></button>` : ""}
      <button type="button" class="mc-m-action-item" data-m-scene="album"><span class="mc-m-action-item-left">${mcIcon("mail")}<span>旅途手账画册</span></span><span class="mc-m-action-item-sub">导出明信片</span></button>
      <button type="button" class="mc-m-action-item" data-m-scene="drawer"><span class="mc-m-action-item-left">${mcIcon("book")}<span>场景记录与记忆</span></span><span class="mc-m-action-item-sub">日志 / 照片</span></button>
    </div>
    ${autoArtNote ? `<div class="mc-m-scene-auto-art-note" role="status">🎨 ${esc(autoArtNote)}</div>` : ""}
  `;

  bodyEl.querySelectorAll("[data-m-scene]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-m-scene");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      if (act === "custom-art") {
        if (ctx.app?.customSceneArt?.open) {
          ctx.app.customSceneArt.open();
        } else {
          document.getElementById("btn-scene-custom-art-trigger")?.click();
        }
        return;
      }
      const map = {
        "fit-contain": "btn-scene-fit-contain",
        "fit-cover": "btn-scene-fit-cover",
        pure: "btn-scene-pure-art",
        crop: "btn-scene-crop-adjust",
        "sync-qq": "btn-scene-sync-qq",
        mood: "btn-scene-mood-cycle",
        indoor: "btn-scene-indoor",
        album: "btn-scene-open-album",
        drawer: "btn-toggle-scene-drawer",
      };
      if (map[act]) document.getElementById(map[act])?.click();
    });
  });
}

function renderIndoorSpaceSheet(ctx, titleEl, bodyEl) {
  titleEl.innerHTML = `${mcIcon("home")}<span>切换室内空间</span>`;
  const state = store.state;
  const spaces = state?.indoor_spaces || [];
  const activeId = state?.activeIndoorSpaceId || spaces[0]?.space_id;

  bodyEl.innerHTML = `<div class="mc-m-action-list">
    ${spaces
      .map(
        (sp) => `<button type="button" class="mc-m-action-item ${sp.space_id === activeId ? "is-active" : ""}" data-m-space="${esc(sp.space_id)}">
          <span class="mc-m-action-item-left">${sp.companion_present ? `<span style="color:var(--mc-ok)">${mcIcon("dot")}</span>` : mcIcon("home")}<span>${esc(sp.name)}</span></span>
          <span class="mc-m-action-item-sub">${sp.companion_present ? "伙伴在此" : "查看空间"}</span>
        </button>`
      )
      .join("")}
    <button type="button" class="mc-m-action-item" data-m-space="__exit__">
      <span class="mc-m-action-item-left">${mcIcon("door")}<span>走出屋外</span></span>
      <span class="mc-m-action-item-sub">返回 3D 地图</span>
    </button>
  </div>`;

  bodyEl.querySelectorAll("[data-m-space]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sid = btn.getAttribute("data-m-space");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      if (sid === "__exit__") {
        document.getElementById("btn-indoor-exit")?.click();
      } else {
        const safeSel = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(sid) : sid;
        const control = document.querySelector(`[data-switch-space="${safeSel}"]`);
        if (control) control.click();
        else store.set({ activeIndoorSpaceId: sid, activeIndoorFloorId: null, inspectedRoomId: null }, "indoor_space");
      }
    });
  });
}

function renderIndoorFloorSheet(ctx, titleEl, bodyEl) {
  titleEl.innerHTML = `${mcIcon("stairs")}<span>楼层切换</span>`;
  const state = store.state;
  const spaces = state?.indoor_spaces || [];
  const space = spaces.find((s) => s.space_id === state?.activeIndoorSpaceId) || spaces[0];
  const floors = Array.isArray(space?.floors) && space.floors.length ? space.floors : [{ floor_id: "F1", label: "1层" }];
  const activeFloorId = state?.activeIndoorFloorId || floors[0]?.floor_id;

  bodyEl.innerHTML = `<div class="mc-m-action-list">
    ${floors
      .map(
        (fl) => `<button type="button" class="mc-m-action-item ${fl.floor_id === activeFloorId ? "is-active" : ""}" data-m-floor="${esc(fl.floor_id)}">
          <span class="mc-m-action-item-left">${mcIcon("stairs")}<span>${esc(fl.label || fl.floor_id)}</span></span>
          <span class="mc-m-action-item-sub">${fl.floor_id === activeFloorId ? "当前楼层" : "切换"}</span>
        </button>`
      )
      .join("")}
    <button type="button" class="mc-m-action-item" data-m-floor="__add__">
      <span class="mc-m-action-item-left"><span>＋</span><span>扩建新楼层</span></span>
      <span class="mc-m-action-item-sub">打开软装工坊</span>
    </button>
  </div>`;

  bodyEl.querySelectorAll("[data-m-floor]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const fid = btn.getAttribute("data-m-floor");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      if (fid === "__add__") {
        document.getElementById("btn-indoor-quick-add-floor")?.click();
      } else {
        const safeSel = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(fid) : fid;
        document.querySelector(`[data-switch-floor="${safeSel}"]`)?.click();
      }
    });
  });
}

function renderIndoorWorkshopSheet(ctx, titleEl, bodyEl) {
  titleEl.innerHTML = `${mcIcon("wrench")}<span>室内平面工坊</span>`;
  const activeSpace = store.getActiveIndoorSpace?.() || null;
  const curMode = ["vector", "ai_art", "custom_image"].includes(activeSpace?.backdrop_mode)
    ? activeSpace.backdrop_mode
    : "vector";
  const studioOpen = Boolean(store.state?.indoorStudioOpen);
  const calibrating = Boolean(store.state?.indoorCalibrateMode);

  bodyEl.innerHTML = `
    <div class="mc-m-bs-sec-label">底图视觉模式</div>
    <div class="mc-m-pill-row is-3">
      <button type="button" class="mc-m-pill-btn ${curMode === "vector" ? "is-active" : ""}" data-m-ib="vector">矢量手绘</button>
      <button type="button" class="mc-m-pill-btn ${curMode === "ai_art" ? "is-active" : ""}" data-m-ib="ai_art">AI 精绘</button>
      <button type="button" class="mc-m-pill-btn ${curMode === "custom_image" ? "is-active" : ""}" data-m-ib="custom_image">自传底图</button>
    </div>
    <div class="mc-m-action-list">
      <button type="button" class="mc-m-action-item ${studioOpen ? "is-active" : ""}" data-m-iact="studio">
        <span class="mc-m-action-item-left">${mcIcon("palette")}<span>${studioOpen ? "收起软装与地板工坊" : "软装与地板工坊"}</span></span>
        <span class="mc-m-action-item-sub">家具 / 地板 / 改造</span>
      </button>
      <button type="button" class="mc-m-action-item" data-m-iact="art">
        <span class="mc-m-action-item-left">${mcIcon("brush")}<span>精绘 / 蒙版改图</span></span>
        <span class="mc-m-action-item-sub">AI 局部重绘</span>
      </button>
      <button type="button" class="mc-m-action-item ${calibrating ? "is-active" : ""}" data-m-iact="calibrate">
        <span class="mc-m-action-item-left">${mcIcon("pin")}<span>${calibrating ? "退出房间位置微调" : "微调房间位置"}</span></span>
        <span class="mc-m-action-item-sub">锚点对齐</span>
      </button>
      <button type="button" class="mc-m-action-item" data-m-iact="exit">
        <span class="mc-m-action-item-left">${mcIcon("door")}<span>走出屋外</span></span>
        <span class="mc-m-action-item-sub">回到 3D 地图</span>
      </button>
    </div>
  `;

  bodyEl.querySelectorAll("[data-m-ib]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-m-ib");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      const latestSpace = store.getActiveIndoorSpace?.() || activeSpace;
      if (mode === "custom_image" && !latestSpace?.custom_backdrop_url) {
        const fileInput = document.getElementById("input-indoor-backdrop-file");
        if (fileInput) {
          fileInput.click();
          return;
        }
      }
      const cb = ctx.app?.indoorRenderer?.callbacks?.onChangeBackdropMode;
      if (typeof cb === "function") {
        cb("indoor", mode, latestSpace);
      } else {
        document.querySelector(`#indoor-more-popover [data-indoor-backdrop-mode="${mode}"]`)?.click();
      }
    });
  });

  bodyEl.querySelectorAll("[data-m-iact]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.getAttribute("data-m-iact");
      ctx.bridge.triggerHaptic("light");
      ctx.closeSheet();
      if (act === "studio") document.getElementById("btn-indoor-toggle-studio")?.click();
      else if (act === "art") document.getElementById("btn-indoor-open-art-studio")?.click();
      else if (act === "calibrate") document.getElementById("btn-indoor-calibrate")?.click();
      else if (act === "exit") document.getElementById("btn-indoor-exit")?.click();
    });
  });
}
