/**
 * 陪伴地图 · 延迟 DOM 模板水合器 (lazy-dom-hydrator.js)
 * ----------------------------------------------------------------------------
 * 将 12 个模态窗与 3 个非首屏视图从静态 index.html 移至按需分块，使 index.html <= 35 KB，
 * 首次点击打开时无缝挂载 DOM 并一次性绑定局部事件。
 */

import { store } from "./state-store.js";

const _inflightModals = new Map();
const _inflightViews = new Map();
const _boundModals = new Set();
const _boundViews = new Set();

function _bindModalDomOnce(modalId, app) {
  if (_boundModals.has(modalId) || typeof document === "undefined") return;
  _boundModals.add(modalId);
  if (modalId === "modal-settings") {
    const bar = document.getElementById("mc-v340-launcher-bar");
    if (bar && !bar._mcLauncherBound) {
      bar._mcLauncherBound = true;
      bar.querySelector("#btn-open-perf-tuner")?.addEventListener("click", () => {
        void app?.ensureCinemaControllers?.().then(() => app?.openPerformanceTuner?.());
      });
      bar.querySelector("#btn-open-expansion-hub")?.addEventListener("click", () => {
        void app?.ensureCinemaControllers?.().then(() => app?.openExpansionHub?.());
      });
    }
    app?.mountV340SettingsLauncherBar?.();
  } else if (modalId === "modal-ai-builder") {
    document.getElementById("ai-builder-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const { submitAiWorldBuilder } = await import("./world-transfer.js?v=1.3.0");
        await submitAiWorldBuilder(app);
      } catch (err) {
        app?.ui?.toast?.(err?.message || "创建世界失败", "risk");
      }
    });
  } else if (modalId === "modal-skill-guide") {
    document.getElementById("btn-skill-open-workshop")?.addEventListener("click", () => {
      app?.ui?.closeModal?.("modal-skill-guide");
      store.set({ workshopOpen: true }, "skill_open_workshop");
      app?.ensureWorldStudio?.()
        .then(() => app?.worldStudioPage?.onStudioOpened?.())
        .catch((err) => app?.handleLazyChunkError?.(err, "workshop"));
    });
    document.getElementById("btn-skill-open-models")?.addEventListener("click", () => {
      app?.ui?.closeModal?.("modal-skill-guide");
      app?.globalSearch?.jumpToSettingField?.("settings-model-config-section");
    });
  }
}

function _bindViewDomOnce(viewKey, app) {
  if (_boundViews.has(viewKey) || typeof document === "undefined") return;
  _boundViews.add(viewKey);

  if (viewKey === "scene") {
    document.getElementById("btn-scene-generate-art")?.addEventListener("click", () => {
      app?.generateSceneArt?.({ force: Boolean(store.state.resolvedSceneArtSrc) });
    });
    document.getElementById("btn-scene-custom-art-trigger")?.addEventListener("click", (e) => {
      if (!app?._lazyLoaded?.customSceneArt) {
        e.stopPropagation();
        app?.customSceneArt?.open?.();
      }
    });
    document.getElementById("btn-scene-open-album")?.addEventListener("click", () => {
      if (!app?._lazyLoaded?.travelAlbum) app?.travelAlbum?.open?.();
    });
    document.getElementById("vn-mood-pill")?.addEventListener("click", (e) => {
      e.stopPropagation();
      app?.moodPopover?.toggle?.(e.currentTarget);
    });
    for (const [id, fn] of [
      ["btn-scene-fit-contain", (g) => g.setFitMode?.("contain")],
      ["btn-scene-fit-cover", (g) => g.setFitMode?.("cover")],
      ["btn-scene-crop-adjust", (g) => g.toggleCropAdjust?.()],
      ["btn-scene-pure-art", (g) => g.togglePureArt?.()],
      ["btn-scene-pure-exit", (g) => g.togglePureArt?.(false)],
    ]) {
      document.getElementById(id)?.addEventListener("click", () => {
        if (!app?._lazyLoaded?.sceneGallery) app?.ensureSceneGallery?.().then(fn).catch(() => {});
      });
    }
    app?.mobileUx?._mountSceneMobileControls?.();
    document.getElementById("btn-scene-sync-qq")?.addEventListener("click", () => app?.syncSceneToQq?.());
    document.getElementById("btn-vn-presence-cta")?.addEventListener("click", (e) => {
      const next = e.currentTarget.dataset.nextAction || "join";
      app?.performPresenceAction?.(next);
    });
    document.getElementById("btn-scene-mood-cycle")?.addEventListener("click", (e) => {
      e.stopPropagation();
      app?.moodPopover?.toggle?.(e.currentTarget);
    });
    document.getElementById("btn-scene-indoor")?.addEventListener("click", () => app?.enterIndoorForPlace?.());
    document.getElementById("btn-toggle-scene-drawer")?.addEventListener("click", () => {
      store.set({ sceneDrawerOpen: !store.state.sceneDrawerOpen }, "scene_drawer");
    });
    document.getElementById("btn-close-scene-drawer")?.addEventListener("click", () => {
      store.set({ sceneDrawerOpen: false }, "scene_drawer");
    });
    document.querySelectorAll("[data-scene-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        store.set({ sceneDrawerTab: btn.getAttribute("data-scene-tab") }, "scene_tab");
      });
    });
  } else if (viewKey === "custom") {
    document.getElementById("btn-vector-back-3d")?.addEventListener("click", () => {
      app?.switchMapSubView?.("world");
    });
    document.getElementById("btn-custom-zoom-in")?.addEventListener("click", () => app?.customCanvas?.zoomByStep?.(1.28));
    document.getElementById("btn-custom-zoom-out")?.addEventListener("click", () => app?.customCanvas?.zoomByStep?.(0.78));
    document.getElementById("btn-custom-zoom-reset")?.addEventListener("click", () => app?.customCanvas?.resetView?.());
    document.getElementById("btn-exit-custom-edit")?.addEventListener("click", () => {
      store.set({ workshopEditMode: false, vectorCalibrateMode: false, connectingFromPlaceId: null }, "exit_edit");
    });
  } else if (viewKey === "workshop") {
    const closeWorkshop = () => store.set({ workshopOpen: false }, "workshop_toggle");
    document.getElementById("btn-close-workshop")?.addEventListener("click", closeWorkshop);
    document.getElementById("workshop-world-select")?.addEventListener("change", (event) => {
      const option = event.target.selectedOptions?.[0];
      if (option) void app?.switchWorld?.(option.value, { preset: option.dataset.kind === "preset" });
    });
    document.getElementById("btn-toggle-drag-edit")?.addEventListener("click", () => {
      app?.ui?.toggleWorkshopDragEdit?.();
    });
    const wsSkillsBtn = document.getElementById("btn-workshop-open-skills");
    if (wsSkillsBtn && !wsSkillsBtn._mcSkillsBound) {
      wsSkillsBtn._mcSkillsBound = true;
      wsSkillsBtn.addEventListener("click", () => {
        void app?.ensureCinemaControllers?.().then(() => app?.openSkillsGuide?.());
      });
    }
    document.getElementById("btn-toggle-connect-mode")?.addEventListener("click", () => {
      const next = store.state.connectingFromPlaceId ? null : "__pick__";
      store.set(
        {
          activeView: "map",
          mapSubView: "custom",
          workshopEditMode: false,
          connectingFromPlaceId: next,
          workshopOpen: false,
        },
        "toggle_connect"
      );
      if (next) app?.ui?.toast?.("请依次点击起点与终点地标完成连线");
    });
    document.getElementById("btn-open-ai-builder")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      app?.ui?.openModal?.("modal-ai-builder");
    });
    document.getElementById("btn-open-preview-gate")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      app?.ui?.openPreviewGateModal?.();
    });
    for (const type of ["world-json", "worldpack"]) {
      const zipped = type === "worldpack";
      const picker = document.getElementById("input-import-" + type);
      let recipient;
      const open = async (target, file) => {
        try {
          const { openWorldTransfer } = await import("./world-transfer.js?v=1.3.0");
          if (target === store.target) openWorldTransfer(app, { target, zipped, file });
        } catch (error) {
          app?.ui?.toast?.(error.message || "请重新打开分享窗口", "risk");
        }
      };
      document.getElementById("btn-export-" + type)?.addEventListener("click", () => open(store.target));
      picker?.addEventListener("click", () => {
        recipient = store.target;
      });
      picker?.addEventListener("change", () => {
        const file = picker.files?.[0];
        const target = recipient || store.target;
        picker.value = "";
        recipient = null;
        if (target !== store.target) return app?.ui?.toast?.("目标已切换，请重新选择文件", "risk");
        if (file) open(target, file);
      });
    }
  }
}

export async function ensureModalDom(modalId, app = null) {
  if (!modalId || typeof document === "undefined") return null;
  const existing = document.getElementById(modalId);
  if (existing) {
    _bindModalDomOnce(modalId, app);
    return existing;
  }
  if (_inflightModals.has(modalId)) return _inflightModals.get(modalId);
  const task = (async () => {
    let html = "";
    if (modalId === "modal-settings") {
      const mod = await import("./lazy-settings-markup.js?v=1.3.0");
      html = mod.SETTINGS_MODAL_MARKUP || "";
    } else {
      const mod = await import("./lazy-modals-markup.js?v=1.3.0");
      html = mod.LAZY_MODAL_MARKUP?.[modalId] || "";
    }
    if (!html) return document.getElementById(modalId);
    if (!document.getElementById(modalId)) {
      const host = document.getElementById("mc-lazy-modals-root") || document.body;
      if (host && typeof host.insertAdjacentHTML === "function") {
        host.insertAdjacentHTML("beforeend", html);
      } else if (host && typeof document.createElement === "function") {
        const wrap = document.createElement("div");
        wrap.innerHTML = html;
        while (wrap.firstChild) host.appendChild(wrap.firstChild);
      }
    }
    _bindModalDomOnce(modalId, app);
    return document.getElementById(modalId);
  })().finally(() => {
    _inflightModals.delete(modalId);
  });
  _inflightModals.set(modalId, task);
  return task;
}

const _VIEW_CONTAINER_IDS = Object.freeze({
  scene: "view-scene",
  workshop: "workshop-drawer",
  custom: "map-layer-custom",
});

export async function ensureViewDom(viewKey, app = null) {
  const containerId = _VIEW_CONTAINER_IDS[viewKey];
  if (!containerId || typeof document === "undefined") return null;
  const el = document.getElementById(containerId);
  if (!el) return null;
  if (!el.hasAttribute?.("data-lazy-view") && el.children?.length > 0) {
    _bindViewDomOnce(viewKey, app);
    return el;
  }
  if (_inflightViews.has(viewKey)) return _inflightViews.get(viewKey);
  const task = (async () => {
    const mod = await import("./lazy-views-markup.js?v=1.3.0");
    const html = mod.LAZY_VIEW_MARKUP?.[viewKey] || "";
    if (html && (el.hasAttribute?.("data-lazy-view") || !el.children?.length)) {
      el.innerHTML = html;
      el.removeAttribute?.("data-lazy-view");
    }
    _bindViewDomOnce(viewKey, app);
    return el;
  })().finally(() => {
    _inflightViews.delete(viewKey);
  });
  _inflightViews.set(viewKey, task);
  return task;
}
