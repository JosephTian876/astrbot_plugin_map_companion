/** 陪伴地图 · 按需动态模块加载器与轻量代理 (lazy-controllers.js) */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
const ensureModalDom = (id, app) => import("./lazy-dom-hydrator.js?v=1.3.2").then((m) => m.ensureModalDom(id, app));
const ensureViewDom = (key, app) => import("./lazy-dom-hydrator.js?v=1.3.2").then((m) => m.ensureViewDom(key, app));

export const LAZY_PANEL_MODULES = Object.freeze({
  mapArtStudio: "./map-art-studio.js",
  indoorStudio: "./indoor-studio-controller.js",
  modelSettings: "./model-settings-panel.js",
  travelAlbum: "./travel-album.js",
  globalSearch: "./global-search.js",
  offlinePacksUi: "../offline-packs-ui.js",
  sceneArtGallery: "./scene-art-gallery.js",
  memoryCapsuleModal: "./memory-capsule-modal.js",
  cocreateStudio: "./cocreate-studio.js",
});

export function attachLazyControllers(app) {
  const loaded = Object.create(null);
  const pending = Object.create(null);
  app._lazyLoaded = loaded;
  app.ensureModalDom = (modalId) => ensureModalDom(modalId, app);
  app.ensureViewDom = (viewKey) => ensureViewDom(viewKey, app);

  const loadOnce = (key, factory) => {
    if (loaded[key]) return Promise.resolve(loaded[key]);
    if (!pending[key]) {
      pending[key] = Promise.resolve()
        .then(factory)
        .then((inst) => {
          loaded[key] = inst;
          return inst;
        })
        .catch((err) => {
          pending[key] = null;
          throw err;
        });
    }
    return pending[key];
  };

  // ==================== 重型视图引擎（按需加载） ====================

  app.ensureMapEngine = () =>
    loadOnce("mapEngine", async () => {
      const { MapEngineManager } = await import("./map-engine-manager.js?v=1.3.2");
      const eng = new MapEngineManager(
        {
          slotTier0: document.getElementById("slot-tier0-canvas"),
          slotTier1: document.getElementById("slot-tier1-maplibre"),
          slotTier2: document.getElementById("slot-tier2-china"),
          slotTier3: document.getElementById("slot-tier3-cesium"),
          tier0Canvas: document.getElementById("tier0-canvas"),
          statusLabel: document.getElementById("engine-status-label"),
          statusDot: document.getElementById("engine-status-dot"),
          googleAttrib: document.getElementById("google-3d-attrib"),
        },
        {
          onSelectPlace: (place) => app.selectPlace(place),
          onEnterIndoor: (place) => app.enterIndoorForPlace(place),
          onMovePlace: (place, coords) => app.saveMovedPlace(place, coords),
          onOpenPhoto: (pin) => app.ui.openPhotoLightbox(pin),
          onToast: (msg, tone, dur) => app.ui.toast(msg, tone, dur),
          onDismissToast: (msg) => app.ui.dismissToast?.(msg),
          onQuotaUpdate: (q) => store.set({ quota: { ...store.state.quota, ...q } }, "quota"),
          isHintDismissed: (id) => store.isHintDismissed(id),
          onDismissHint: (id) => app.dismissHint?.(id),
          onRouteLineModeChange: (m, opts) => app.setRouteLineMode?.(m, opts),
          onReplayTour: () => app.replayOnboardingTour?.(),
          onUseText: () => app.switchRenderTier("text"),
          onPreviewOfflineGlobe: () => app.offlinePacksUi?.previewOfflineGlobe?.(),
          onManageWishlist: (item, act) => app.manageWishlist?.(item, act),
          onOpenQuickChat: (ctx) => app.mobileUx?.bridge?.openQuickChat?.(ctx) || false,
          onHudSync: (info) => {
            if (info?.layerMode && store.state.mapLayerMode !== info.layerMode) {
              store.state.mapLayerMode = info.layerMode;
            }
            app.mobileUx?.syncMapChrome?.();
          },
        }
      );
      app.mapEngine = eng;
      return eng;
    });

  app.ensureIndoorRenderer = () =>
    loadOnce("indoorRenderer", async () => {
      const { createIndoorRenderer } = await import("./lazy-view-factories.js?v=1.3.2");
      const r = await createIndoorRenderer(app);
      app.indoorRenderer = r;
      return r;
    });

  app.ensureCustomCanvas = () =>
    loadOnce("customCanvas", async () => {
      const { createCustomCanvas } = await import("./lazy-view-factories.js?v=1.3.2");
      const c = await createCustomCanvas(app);
      app.customCanvas = c;
      return c;
    });

  app.ensureVnStage = () =>
    loadOnce("vnStage", async () => {
      const { createVnStage } = await import("./lazy-view-factories.js?v=1.3.2");
      const stage = await createVnStage(app);
      app.vnStage = stage;
      return stage;
    });

  // ==================== 8 个非首屏工坊 / 弹窗动态加载 ====================

  app.ensureArtStudio = () =>
    loadOnce("artStudio", async () => {
      await ensureModalDom("modal-art-studio", app);
      const { MapArtStudio } = await import("./map-art-studio.js?v=1.3.2");
      const inst = new MapArtStudio(app);
      app.artStudio = inst;
      return inst;
    });
  app.artStudio = {
    open: (...a) => app.ensureArtStudio().then((c) => c.open(...a)),
    _prepareMaskBase: (...a) => (loaded.artStudio ? loaded.artStudio._prepareMaskBase?.(...a) : undefined),
    _loadHistory: (...a) => (loaded.artStudio ? loaded.artStudio._loadHistory?.(...a) : undefined),
  };

  app.ensureIndoorStudio = () =>
    loadOnce("indoorStudio", async () => {
      const { IndoorStudioController } = await import("./indoor-studio-controller.js?v=1.3.2");
      const inst = new IndoorStudioController(app);
      app.indoorStudio = inst;
      return inst;
    });
  app.indoorStudio = {
    syncState: (...a) => app.ensureIndoorStudio().then((c) => c.syncState(...a)).catch((err) => app.handleLazyChunkError?.(err, "indoor")),
    onViewLeave: () => loaded.indoorStudio?.onViewLeave?.(),
    closeOpenOverlays: () => loaded.indoorStudio?.closeOpenOverlays?.(),
  };

  app.ensureModelSettings = () =>
    loadOnce("modelSettings", async () => {
      await ensureModalDom("modal-settings", app);
      const { ModelSettingsPanel } = await import("./model-settings-panel.js?v=1.3.2");
      const inst = new ModelSettingsPanel(app);
      inst.bindEvents();
      inst.syncFromState?.(store.state);
      app.modelSettings = inst;
      return inst;
    });
  app.modelSettings = {
    bindEvents: () => {},
    refreshProviders: (...a) => app.ensureModelSettings().then((c) => c.refreshProviders?.(...a)),
    syncFromState: (st) => loaded.modelSettings?.syncFromState?.(st),
    collectSettingsPatch: () => loaded.modelSettings?.collectSettingsPatch?.() || {},
  };

  app.ensureTravelAlbum = () =>
    loadOnce("travelAlbum", async () => {
      await ensureModalDom("modal-travel-album", app);
      const { TravelAlbumController } = await import("./travel-album.js?v=1.3.2");
      const inst = new TravelAlbumController(app);
      inst.bindEvents();
      inst.render?.(store.state);
      app.travelAlbum = inst;
      return inst;
    });
  app.travelAlbum = {
    bindEvents: () => {},
    open: (...a) => app.ensureTravelAlbum().then((c) => c.open?.(...a)),
    async openJourneyPostcard(entry) {
      const target = store.target;
      const album = await app.ensureTravelAlbum();
      if (target === store.target) return album.openJourneyPostcard(entry);
      return null;
    },
    loadEntries: (...a) => (loaded.travelAlbum ? loaded.travelAlbum.loadEntries?.(...a) : undefined),
    render: (st) => loaded.travelAlbum?.render?.(st),
  };
  app.openTravelAlbum = (...a) => app.travelAlbum.open(...a);

  app.ensureGlobalSearch = () =>
    loadOnce("globalSearch", async () => {
      await ensureModalDom("modal-global-search", app);
      const { GlobalSearchPalette } = await import("./global-search.js?v=1.3.2");
      const inst = new GlobalSearchPalette(app);
      inst.bindEvents();
      app.globalSearch = inst;
      return inst;
    });
  app.globalSearch = {
    get isOpen() { return Boolean(loaded.globalSearch?.isOpen); },
    bindEvents: () => {},
    open: (...a) => app.ensureGlobalSearch().then((c) => c.open?.(...a)),
    close: () => loaded.globalSearch?.close?.(),
    jumpToSettingField: (...a) => app.ensureGlobalSearch().then((c) => c.jumpToSettingField?.(...a)),
    jumpToConfigPath: (...a) => app.ensureGlobalSearch().then((c) => c.jumpToConfigPath?.(...a)),
  };

  app.ensureOfflinePacksUi = () =>
    loadOnce("offlinePacksUi", async () => {
      await ensureModalDom("modal-settings", app);
      const { OfflinePacksUiController } = await import("../offline-packs-ui.js?v=1.3.2");
      const inst = new OfflinePacksUiController(app);
      inst.mount?.();
      app.offlinePacksUi = inst;
      return inst;
    });
  app.offlinePacksUi = {
    mount: () => {},
    refresh: (...a) => app.ensureOfflinePacksUi().then((c) => c.refresh?.(...a)),
    setExpanded: (...a) => app.ensureOfflinePacksUi().then(c => c.setExpanded(...a)),
    previewOfflineGlobe: (...a) => app.ensureOfflinePacksUi().then((c) => c.previewOfflineGlobe?.(...a)),
  };

  app.ensureSceneGallery = () =>
    loadOnce("sceneGallery", async () => {
      await Promise.all([ensureViewDom("scene", app), ensureModalDom("modal-art-studio", app)]);
      const { SceneArtGallery } = await import("./scene-art-gallery.js?v=1.3.2");
      const inst = new SceneArtGallery(app);
      inst.syncFromState?.(store.state);
      app.sceneGallery = inst;
      return inst;
    });
  app.sceneGallery = {
    open: (...a) => app.ensureSceneGallery().then((c) => c.open?.(...a)),
    syncFromState: (st) => loaded.sceneGallery?.syncFromState?.(st),
    setFitMode: (m) => app.ensureSceneGallery().then((c) => c.setFitMode?.(m)),
    togglePureArt: (v) => app.ensureSceneGallery().then((c) => c.togglePureArt?.(v)),
  };

  app.ensureMemoryModal = () =>
    loadOnce("memoryModal", async () => {
      await ensureModalDom("modal-memory-detail", app);
      const { MemoryCapsuleModal } = await import("./memory-capsule-modal.js?v=1.3.2");
      const inst = new MemoryCapsuleModal(app);
      app.memoryModal = inst;
      return inst;
    });
  app.memoryModal = {
    open: async mem => {
      const target = store.target;
      const modal = await app.ensureMemoryModal();
      if (target === store.target) return modal.open(mem);
    },
  };

  // ==================== 次级浮窗、工坊与生态桥按需加载 ====================

  app.ensureMoodPopover = () =>
    loadOnce("moodPopover", async () => {
      const { MoodPopoverController } = await import("./mood-popover.js?v=1.3.2");
      const inst = new MoodPopoverController(app);
      app.moodPopover = inst;
      return inst;
    });
  app.moodPopover = {
    toggle: (el, opts) => app.ensureMoodPopover().then((c) => c.toggle?.(el, opts)),
    open: (el, opts) => app.ensureMoodPopover().then((c) => c.open?.(el, opts)),
    close: () => loaded.moodPopover?.close?.(),
    syncIfOpen: () => loaded.moodPopover?.syncIfOpen?.(),
  };

  app.ensureCustomSceneArt = () =>
    loadOnce("customSceneArt", async () => {
      await ensureViewDom("scene", app);
      const mod = await import("./scene-custom-art-popover.js?v=1.3.2");
      const inst = new mod.SceneCustomArtPopover(app);
      inst.syncFromState?.(store.state);
      app.customSceneArt = inst;
      app._buildSceneArtRequestPayload = mod.buildSceneArtRequestPayload;
      return inst;
    });
  app.customSceneArt = {
    get isOpen() { return Boolean(loaded.customSceneArt?.isOpen); },
    open: (opts) => app.ensureCustomSceneArt().then((c) => c.open?.(opts)),
    close: () => loaded.customSceneArt?.close?.(),
    syncFromState: (st) => loaded.customSceneArt?.syncFromState?.(st),
    showActionableWarning: (res) => app.ensureCustomSceneArt().then((c) => c.showActionableWarning?.(res)),
  };

  const pendingSubs = new Map(), pendingJobs = new Map();
  let nextSub = 0, trackerOff = false, pendingPollTimer = null;
  const clearPendingPoll = () => {
    if (pendingPollTimer) { clearTimeout(pendingPollTimer); pendingPollTimer = null; }
  };
  const sameScope = (e) => {
    const c = store.target, t = e?.target || e;
    return !t || ((!t.role_id || !c.role_id || t.role_id === c.role_id) && (!t.world_id || !c.world_id || t.world_id === c.world_id) && (!t.scope || t.scope === c.scope));
  };
  const hasPending = (sc) => [...pendingSubs.values()].some((s) => (s.kind === "scene_art") === sc && sameScope(s)) ||
    [...pendingJobs.values()].some((j) => (j.kind === "scene_art") === sc && (!j.status || j.status === "running" || j.status === "queued") && sameScope(j));
  const syncPending = () => {
    if (!pendingJobs.size) clearPendingPoll();
    store.set({ sceneArtGenerating: hasPending(true), backdropGenerating: hasPending(false), activeArtJobs: [...pendingJobs.values()].filter(sameScope) }, "art_jobs_pending");
  };
  const schedulePendingFallbackPoll = () => {
    if (trackerOff || loaded.artJobTracker || !pendingJobs.size || pendingPollTimer) return;
    pendingPollTimer = setTimeout(async () => {
      pendingPollTimer = null;
      if (trackerOff || loaded.artJobTracker || !pendingJobs.size) return;
      for (const id of [...pendingJobs.keys()]) {
        try { await app.artJobTracker.queryPendingJob(id); } catch (_) { pendingJobs.delete(id); syncPending(); }
      }
      if (!trackerOff && !loaded.artJobTracker && pendingJobs.size) schedulePendingFallbackPoll();
    }, 4500);
    pendingPollTimer.unref?.();
  };

  app.ensureArtJobTracker = () =>
    loadOnce("artJobTracker", async () => {
      const { ArtJobTracker } = await import("./art-job-tracker.js?v=1.3.2");
      const inst = new ArtJobTracker(app, {
        onBackdropReady: async (a, job, res) => { await a.hydrateWorldBackdrops?.(); await a.artStudio?.onBackdropJobReady?.(job, res); },
      });
      if (trackerOff) { inst.destroy(); return inst; }
      clearPendingPoll();
      for (const [tk, s] of pendingSubs) inst.adoptSubmission?.(tk, s);
      pendingSubs.clear();
      const queued = [...pendingJobs.values()];
      pendingJobs.clear();
      app.artJobTracker = inst;
      for (const j of queued) inst.trackJob(j);
      return inst;
    });
  app.artJobTracker = {
    beginSubmission: (kind, target = store.target) => {
      if (loaded.artJobTracker) return loaded.artJobTracker.beginSubmission(kind, target);
      const tk = `sub_${++nextSub}`;
      pendingSubs.set(tk, { kind, target }); syncPending(); return tk;
    },
    endSubmission: (tk) => { if (!tk) return; if (loaded.artJobTracker) return loaded.artJobTracker.endSubmission(tk); if (pendingSubs.delete(tk)) syncPending(); },
    hydrateFromBootstrap: (jobs) => {
      if (trackerOff || !Array.isArray(jobs) || !jobs.length) return undefined;
      let removed = false;
      for (const j of jobs) {
        if (j?.job_id && j.status !== "running" && j.status !== "queued" && pendingJobs.delete(j.job_id)) removed = true;
      }
      if (removed) syncPending();
      return app.ensureArtJobTracker().then((t) => t.hydrateFromBootstrap?.(jobs)).catch(() => false);
    },
    handleWsJobEvent: (job) => {
      if (trackerOff || !job?.job_id) return undefined;
      const st = String(job.status || job.action || "").trim().toLowerCase();
      if ((st === "completed" || st === "failed") && pendingJobs.delete(job.job_id)) syncPending();
      return app.ensureArtJobTracker().then((t) => t.handleWsJobEvent?.(job)).catch(() => false);
    },
    trackJob: async (job) => {
      if (trackerOff || !job?.job_id) return false;
      if (loaded.artJobTracker) { loaded.artJobTracker.trackJob(job); return true; }
      const entry = { status: "running", ...job };
      pendingJobs.set(job.job_id, entry); syncPending();
      try {
        const t = await app.ensureArtJobTracker();
        if (trackerOff) return false;
        if (pendingJobs.delete(job.job_id)) t.trackJob(entry);
        return true;
      } catch (_) {
        if (trackerOff || (entry.status !== "running" && entry.status !== "queued")) {
          pendingJobs.delete(job.job_id);
        } else {
          schedulePendingFallbackPoll();
        }
        syncPending();
        return false;
      }
    },
    queryPendingJob: async (id) => {
      if (loaded.artJobTracker) return loaded.artJobTracker.queryJob?.(id);
      const job = (await apiClient.getArtJob(id, { data: apiClient.isDashboardHost ? 1 : 0, ...store.target }))?.job || null;
      if (!job || (job.status !== "running" && job.status !== "queued")) { pendingJobs.delete(id); syncPending(); }
      return job;
    },
    hasActiveSceneJob: () => Boolean(loaded.artJobTracker ? loaded.artJobTracker.hasActiveSceneJob?.() : hasPending(true)),
    hasActiveBackdropJob: () => Boolean(loaded.artJobTracker ? loaded.artJobTracker.hasActiveBackdropJob?.() : hasPending(false)),
    hasSettledJob: (id) => Boolean(loaded.artJobTracker?.hasSettledJob?.(id)),
    destroy: () => { trackerOff = true; clearPendingPoll(); pendingSubs.clear(); pendingJobs.clear(); loaded.artJobTracker?.destroy?.(); },
  };

  app.ensureWorldStudio = () =>
    loadOnce("worldStudio", async () => {
      await Promise.all([ensureViewDom("workshop", app), ensureModalDom("modal-world-apply-confirm", app)]);
      const mod = await import("./world-studio-controller.js?v=1.3.2");
      mod.bindWorldStudioEvents(app);
      return mod;
    });

  app.renderWorldStudioIfOpen = (state) => {
    if (state.workshopOpen) {
      app.ensureWorldStudio().then((mod) => {
        if (!store.state.workshopOpen) return;
        mod.renderTemplateSwitcherGrid(store.state, tid => app.worldStudioPage.previewTemplate(tid));
        mod.renderV22StudioWidgets(store.state, app);
      });
    }
    if (state.mapSubView === "custom" && loaded.worldStudio) {
      loaded.worldStudio.syncVectorBackdropBar(state);
    }
  };

  app.hydrateWorldBackdrops = async ({ commit = true } = {}) => {
    const space = store.getActiveIndoorSpace();
    const vecMap = store.state.world?.vector_map || {};
    const needIndoor = Boolean(space && space.backdrop_mode && space.backdrop_mode !== "vector");
    const needVector = Boolean(vecMap.backdrop_mode && vecMap.backdrop_mode !== "vector");
    if (!needIndoor && !needVector) {
      const patch = {};
      if (store.state.resolvedIndoorBackdropSrc) patch.resolvedIndoorBackdropSrc = "";
      if (store.state.resolvedVectorBackdropSrc) patch.resolvedVectorBackdropSrc = "";
      if (commit && Object.keys(patch).length) store.set(patch, "backdrop_hydrated");
      return patch;
    }
    const mod = await app.ensureWorldStudio();
    return mod.hydrateWorldBackdrops(app, { commit });
  };

  app.ensureCinemaControllers = () =>
    loadOnce("cinema", async () => {
      const mod = await import("./v241-cinema-bridge.js?v=1.3.2");
      mod.attachV241CinemaControllers(app);
      return mod;
    });

  // 在 v241-cinema-bridge 按需加载前的透明转发存根（加载后由桥接模块无缝覆写）
  app.dismissHint = (id) => app.ensureCinemaControllers().then(() => app.dismissHint?.(id));
  app.setRouteLineMode = (m, opts) => app.ensureCinemaControllers().then(() => app.setRouteLineMode?.(m, opts));
  app.replayOnboardingTour = () => app.ensureCinemaControllers().then(() => app.replayOnboardingTour?.());
  app.toggleFogWithToast = () => app.ensureCinemaControllers().then(() => app.toggleFogWithToast?.());
  app.refreshSceneMemories = async opts => {
    const target = store.target;
    await app.ensureCinemaControllers();
    if (store.target === target) return app.refreshSceneMemories(opts);
  };
  app.photoWall = {
    get isOpen() { return Boolean(loaded.cinema && app._realPhotoWall?.isOpen); },
    toggle: () => app.ensureCinemaControllers().then(() => app.photoWall?.toggle?.()),
    close: () => loaded.cinema && app.photoWall?.close?.(),
    render: (st) => loaded.cinema && app.photoWall?.render?.(st),
  };

  app.ensureSettingsMedia = () =>
    loadOnce("settingsMedia", async () => {
      await ensureModalDom("modal-settings", app);
      const mod = await import("./settings-media-controller.js?v=1.3.2");
      mod.bindSettingsAndMediaEvents(app);
      return mod;
    });

  app.ensureUserAvatar = () =>
    loadOnce("userAvatar", async () => {
      const { UserAvatarController } = await import("./user-avatar-controller.js?v=1.3.2");
      const inst = new UserAvatarController(app);
      inst.bindEvents();
      inst.renderSettings?.(store.state);
      app.userAvatar = inst;
      return inst;
    });
  app.userAvatar = {
    bindEvents: () => {},
    refresh: (...a) => app.ensureUserAvatar().then((c) => c.refresh(...a)),
    renderSettings: (st) => loaded.userAvatar?.renderSettings?.(st),
    setMode: (m) => app.ensureUserAvatar().then((c) => c.setMode(m)),
    uploadFile: (f) => app.ensureUserAvatar().then((c) => c.uploadFile(f)),
  };

  app.ensureWorldWelcome = () =>
    loadOnce("worldWelcome", async () => {
      const { WorldWelcomeCardController } = await import("./world-welcome-card.js?v=1.3.2");
      const inst = new WorldWelcomeCardController(app);
      inst.bindEvents();
      inst.render?.(store.state);
      app.worldWelcome = inst;
      return inst;
    });

  app.ensureCoCreateStudio = () =>
    loadOnce("cocreateStudio", async () => {
      const { CoCreateStudioController } = await import("./cocreate-studio.js?v=1.3.2");
      const inst = new CoCreateStudioController(app, store, apiClient);
      inst.mount();
      app.cocreateStudio = inst;
      return inst;
    });
  app.cocreateStudio = {
    isOpen: false,
    open: (...a) => app.ensureCoCreateStudio().then((c) => c.open(...a)),
    close: () => loaded.cocreateStudio?.close?.(),
    toggle: () => app.ensureCoCreateStudio().then((c) => c.toggle()),
    refresh: (...a) => app.ensureCoCreateStudio().then((c) => c.refresh(...a)),
    handleSseEvent: (...a) => app.ensureCoCreateStudio().then((c) => c.handleSseEvent(...a)),
  };

  // 轻量延迟入口监听：点击即按需导入，导入后交由模块自身接管
  if (typeof document !== "undefined") {
    for (const [id, sectionId] of [
      ["btn-open-settings", null],
      ["btn-engine-status-pill", null],
      ["btn-brand-icon", "settings-brand-icon-section"],
      ["sidebar-role-avatar", "settings-avatar-section"],
      ["topbar-live-pill", "settings-weather-sync-section"],
    ]) {
      const el = document.getElementById(id);
      if (!el) continue;
      const trigger = () => {
        if (id === "topbar-live-pill" && store.state.scope === "group") return;
        if (!loaded.settingsMedia) {
          app.ensureSettingsMedia().then((m) => m.openSettingsModal?.(app, sectionId));
        }
      };
      el.addEventListener("click", trigger);
      if (id === "topbar-live-pill") {
        el.addEventListener("keydown", (ev) => {
          if (store.state.scope === "group") return;
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            trigger();
          }
        });
      }
    }
    document.getElementById("btn-add-photo")?.addEventListener("click", () => app.ui.openAddPhotoModal());
    document.getElementById("btn-add-memory")?.addEventListener("click", () => app.ui.openAddMemoryModal());
    document.getElementById("btn-open-global-search")?.addEventListener("click", () => {
      if (!loaded.globalSearch) app.globalSearch.open();
    });
    document.getElementById("btn-open-album")?.addEventListener("click", () => {
      if (!loaded.travelAlbum) app.travelAlbum.open();
    });
    document.getElementById("btn-scene-open-album")?.addEventListener("click", () => {
      if (!loaded.travelAlbum) app.travelAlbum.open();
    });
    document.getElementById("btn-scene-custom-art-trigger")?.addEventListener("click", (e) => {
      if (!loaded.customSceneArt) {
        e.stopPropagation();
        app.customSceneArt.open();
      }
    });
    for (const [id, fn] of [
      ["btn-scene-fit-contain", (g) => g.setFitMode?.("contain")],
      ["btn-scene-fit-cover", (g) => g.setFitMode?.("cover")],
      ["btn-scene-crop-adjust", (g) => g.toggleCropAdjust?.()],
      ["btn-scene-pure-art", (g) => g.togglePureArt?.()],
      ["btn-scene-pure-exit", (g) => g.togglePureArt?.(false)],
    ]) {
      document.getElementById(id)?.addEventListener("click", () => {
        if (!loaded.sceneGallery) app.ensureSceneGallery().then(fn);
      });
    }
    for (const id of ["sidebar-mood-badge", "sheet-mood-badge", "vn-mood-pill"]) {
      document.getElementById(id)?.addEventListener("click", (e) => {
        e.stopPropagation();
        app.moodPopover.toggle(e.currentTarget);
      });
    }
    for (const id of ["btn-open-skills", "btn-workshop-open-skills"]) {
      document.getElementById(id)?.addEventListener("click", () => {
        if (!loaded.cinema) app.ensureCinemaControllers().then(() => app.openSkillsGuide?.());
      });
    }
    document.getElementById("btn-open-cocreate-studio")?.addEventListener("click", () => {
      app.cocreateStudio.open();
    });
    if (typeof window !== "undefined") {
      window.addEventListener("keydown", (e) => {
        if (!loaded.globalSearch && (e.ctrlKey || e.metaKey) && String(e.key || "").toLowerCase() === "k") {
          e.preventDefault();
          app.globalSearch.open();
        }
      });
    }
  }

  return loaded;
}
