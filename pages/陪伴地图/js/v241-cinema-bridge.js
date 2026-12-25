/**
 * 陪伴地图 v2.4.1 · 电影级前端总控桥接模块 (ui_prefs / 新手引导 / 3D 光弧 / 迷雾 / 照片墙 / 真实记忆联动)
 * ----------------------------------------------------------------------------
 * 将 v2.4.1 全部跨控制器协同逻辑精炼封装于此，保持 `app.js` 严格精简模块化 (< 1,200 行)。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { OnboardingTourController, ONBOARDING_TOUR_VERSION } from "./onboarding-tour.js";
import { PhotoWallDrawerController } from "./photo-wall-drawer.js";
import { SkillsToolsController } from "./skills-tools-controller.js";
import { installSceneMemories } from "./scene-memories.js";
import { ItineraryPanelController } from "./itinerary-panel.js";
import { normalizeRouteLineMode, ROUTE_LINE_MODE_META } from "./map-3d-arcs-layer.js";
import { computeFogExplorationStats } from "./map-earth-tools.js";
import { FpsOverlayHud } from "./fps-overlay-hud.js";
import { PerformanceTunerPage } from "./performance-tuner-page.js";
import { ExpansionHubPage } from "./expansion-hub-page.js";

function ensureExpansionTunerStylesheet() {
  if (typeof document === "undefined") return;
  if (document.getElementById("mc-v340-expansion-tuner-css")) return;
  const assetVer = document.querySelector?.('meta[name="mc-asset-version"]')?.content || "1.3.1";
  const link = document.createElement("link");
  link.id = "mc-v340-expansion-tuner-css";
  link.rel = "stylesheet";
  link.href = `./css/expansion-tuner.css?v=${encodeURIComponent(assetVer)}`;
  document.head?.appendChild?.(link);
}

function escModalText(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function createV340ModalHost(id, title, onOpen, onClose) {
  if (typeof document === "undefined") return null;
  let backdrop = document.getElementById(id);
  if (backdrop) return backdrop;
  backdrop = document.createElement("div");
  backdrop.className = "mc-modal-backdrop";
  backdrop.id = id;
  backdrop.setAttribute("role", "dialog");
  backdrop.setAttribute("aria-modal", "true");
  backdrop.setAttribute("aria-label", title);
  backdrop.innerHTML = `<div class="mc-modal mc-modal-card mc-v340-modal-shell">
    <div class="mc-modal-head mc-modal-header">
      <h2>${escModalText(title)}</h2>
      <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-v340-close aria-label="关闭">✕</button>
    </div>
    <div class="mc-modal-body mc-v340-modal-body" data-v340-slot></div>
  </div>`;
  let origin;
  const close = () => {
    if (!backdrop.classList.contains("is-open")) return;
    backdrop.classList.remove("is-open");
    onClose?.();
    if (origin?.isConnected) origin.focus?.({ preventScroll: true });
    origin = null;
  };
  backdrop.querySelector("[data-v340-close]")?.addEventListener("click", close);
  backdrop.addEventListener("click", (ev) => {
    if (ev.target === backdrop) close();
  });
  document.body?.appendChild?.(backdrop);
  backdrop._mcOpen = () => {
    if (backdrop.classList.contains("is-open")) return;
    origin = document.activeElement;
    backdrop.classList.add("is-open");
    backdrop.querySelector("[data-v340-close]")?.focus();
    const slot = backdrop.querySelector("[data-v340-slot]");
    onOpen?.(slot);
  };
  backdrop.addEventListener("keydown", event => {
    if (event.key !== "Tab") return;
    const controls = [...backdrop.querySelectorAll("button, input, select, textarea, a[href], [tabindex]")]
      .filter(el => el.tabIndex >= 0 && !el.disabled && !el.closest("[inert]") && el.getClientRects().length);
    const first = controls[0], last = controls.at(-1);
    if (event.shiftKey ? event.target === first : event.target === last) {
      event.preventDefault();
      (event.shiftKey ? last : first)?.focus();
    }
  });
  backdrop._mcClose = close;
  return backdrop;
}

export function mountV340SettingsLauncherBar(app) {
  if (typeof document === "undefined") return;
  const tunerModal = createV340ModalHost(
    "modal-v340-perf-tuner",
    "⚡ 性能调优与硬件自适应",
    (slot) => app.perfTuner?.mount?.(slot),
    () => app.perfTuner?.unmount?.()
  );
  const hubModal = createV340ModalHost(
    "modal-v340-expansion-hub",
    "🧩 统一拓展包中心 (Expansion Pack Hub)",
    (slot) => app.expansionHub?.mount?.(slot),
    () => app.expansionHub?.unmount?.()
  );
  app.openPerformanceTuner = () => tunerModal?._mcOpen?.();
  app.openExpansionHub = () => hubModal?._mcOpen?.();

  const body = document.querySelector("#settings-form .mc-modal-body");
  let bar = document.getElementById("mc-v340-launcher-bar");
  if (!bar) {
    if (!body) return;
    bar = document.createElement("div");
    bar.id = "mc-v340-launcher-bar";
    bar.className = "mc-v340-launcher-bar";
    bar.innerHTML = `
    <button type="button" class="mc-v340-launcher-btn" id="btn-open-perf-tuner">
      <strong>⚡ 性能调优 &amp; 帧率浮窗</strong>
      <span>硬件体检 · 五档画质预设（自动 / 平衡 / 立体建筑 / 清晰度与渲染档位）· 14 项即时生效</span>
    </button>
    <button type="button" class="mc-v340-launcher-btn" id="btn-open-expansion-hub">
      <strong>🧩 拓展包中心</strong>
      <span>可选离线地图与路网拓展包 · 断点续传 &amp; 离线导入</span>
    </button>
  `;
    body.insertBefore(bar, body.firstChild);
  }

  if (!bar._mcLauncherBound) {
    bar._mcLauncherBound = true;
    bar.querySelector("#btn-open-perf-tuner")?.addEventListener("click", () => tunerModal?._mcOpen?.());
    bar.querySelector("#btn-open-expansion-hub")?.addEventListener("click", () => hubModal?._mcOpen?.());
  }
}

export function attachV241CinemaControllers(app) {
  app.photoWall = new PhotoWallDrawerController(app);
  app.skillsTools = new SkillsToolsController(app);
  app.openSkillsGuide = () => app.skillsTools?.openModal?.();
  if (typeof document !== "undefined") {
    for (const btnId of ["btn-open-skills", "btn-workshop-open-skills"]) {
      const btn = document.getElementById(btnId);
      if (btn && !btn._mcSkillsBound) {
        btn._mcSkillsBound = true;
        btn.addEventListener("click", () => app.skillsTools?.openModal?.());
      }
    }
  }
  app.itineraryPanel = new ItineraryPanelController(app);
  ensureExpansionTunerStylesheet();
  app.fpsHud = new FpsOverlayHud({
    onClose: () => {
      if (app.perfTuner?.state) app.perfTuner.state.draftShowFps = false;
    },
  });
  app.perfTuner = new PerformanceTunerPage(app);
  app.expansionHub = new ExpansionHubPage(app);
  app.mountV340SettingsLauncherBar = () => mountV340SettingsLauncherBar(app);
  mountV340SettingsLauncherBar(app);
  if (typeof window !== "undefined") {
    window.__MC_V340_HUB__ = {
      fpsHud: app.fpsHud,
      perfTuner: app.perfTuner,
      expansionHub: app.expansionHub,
    };
  }
  app.tour = new OnboardingTourController(app, {
    onComplete: async ({ onboarding_completed, onboarding_version }) => {
      const payload = {
        onboarding_completed: Boolean(onboarding_completed),
        onboarding_version: Number(onboarding_version) || ONBOARDING_TOUR_VERSION,
      };
      store.applyUiPrefs(payload, "tour_complete");
      try {
        await apiClient.updateUiPrefs(payload);
      } catch (_) {
        /* 服务端暂不可达时已在状态仓与本地镜像持久化 */
      }
    },
  });

  app.getUiPrefs = () => store.state.ui_prefs || {};

  app.dismissHint = async (hintId = "drag_tilt_hint") => {
    const clean = String(hintId || "").trim();
    if (!clean) return;
    store.applyUiPrefs({ dismissed_hints: [clean] }, "hint_dismissed");
    try {
      await apiClient.updateUiPrefs({ dismissed_hints: [clean] });
    } catch (_) {
      /* 沙盒内已记住内存与本地镜像 */
    }
  };

  let savingRouteMode = Promise.resolve();
  app.setRouteLineMode = (rawMode, { silent = false } = {}) => {
    const target = store.target;
    const mode = normalizeRouteLineMode(rawMode);
    if (store.state.ui_prefs.route_line_mode === mode) return savingRouteMode;
    store.applyUiPrefs({ route_line_mode: mode }, "route_line_mode");
    if (!silent) app.ui?.toast?.("路线样式已切换为" + ROUTE_LINE_MODE_META[mode].label);
    if (target.scope !== "private") return;
    savingRouteMode = savingRouteMode.then(async () => {
      if (target !== store.target || store.state.ui_prefs.route_line_mode !== mode) return;
      let confirmed = false;
      try {
        const receipt = await apiClient.updateUiPrefs({ ...target, route_line_mode: mode });
        confirmed = receipt?.route_line_mode === mode && store.accepts(receipt);
      } catch (_) { /* The selected mode stays usable in the current page. */ }
      if (!confirmed && target === store.target && store.state.ui_prefs.route_line_mode === mode) {
        app.ui?.toast?.("路线样式暂未保存，仅在本页生效。", "warn");
      }
    });
    return savingRouteMode;
  };

  app.replayOnboardingTour = () => {
    if (app.isTextRenderTier?.()) {
      app.ui?.toast?.("当前处于纯文字陪伴模式，切换至 3D 或平面地图后可体验地图引导。", "info", 3200);
      return;
    }
    store.set({ activeView: "map", mapSubView: "world" }, "tour_replay");
    requestAnimationFrame(() => {
      app.mapEngine?.resize?.();
      app.tour?.start?.(0);
    });
  };

  app.toggleFogWithToast = () => {
    const next = !store.state.showFog;
    store.set({ showFog: next }, "toggle_fog");
    const stats = computeFogExplorationStats(store.state);
    if (next) {
      app.ui?.toast?.(`🌫️ 探索迷雾已开启 · 已点亮 ${stats.litCount} / ${stats.totalCount} 处地点`);
    } else {
      app.ui?.toast?.("☀️ 探索迷雾已关闭 · 当前展示全图视野");
    }
  };

  installSceneMemories(app);

  app.hydrateV241OnBoot = async (bootstrapData = null) => {
    // 1. 若 bootstrap 未携带 ui_prefs，主动补拉 GET /api/ui/prefs
    if (!bootstrapData?.ui_prefs) {
      try {
        const prefs = await apiClient.getUiPrefs();
        if (prefs && typeof prefs === "object") store.applyUiPrefs(prefs, "ui_prefs_boot");
      } catch (_) {}
    }
    // 若服务端已记录关闭拖动旋转提示，立即移除可能先挂载的 DOM 浮条（零竞态）
    if (typeof document !== "undefined" && store.isHintDismissed("drag_tilt_hint")) {
      document.getElementById("ge-first-visit-hint")?.remove?.();
    }
    // 2. 同步当前世界熟知度决定默认迷雾（仅 fog_explore 默认开启，避免常态遮挡）
    if (store.state.world?.world_familiarity === "fog_explore" && !store.state.showFog) {
      store.set({ showFog: true }, "fog_explore_boot");
    }
    // 3. 若 bootstrap 未内联记忆胶囊，静默预拉真实记忆胶囊（零阻塞）
    if (!Array.isArray(bootstrapData?.memory_capsules) && store.state.scope !== "group") {
      app.refreshSceneMemories({ limit: 8 });
    }
    // 4. 静默预拉今日自主行程列表（零阻塞）
    app.itineraryPanel?.refresh?.({ silent: true });
    // 5. 首次访问（且服务端未标记已完成引导）自动启动 6 步聚光灯引导（纯文字模式跳过地图引导）
    if (!app.isTextRenderTier?.()) {
      app.tour?.maybeAutoStart?.(store.state.ui_prefs);
    }
    // 6. 静默拉取并热应用服务端保存的性能调优档位与实时 FPS 浮窗状态
    app.perfTuner?.hydrateOnBoot?.(bootstrapData);
  };
}
