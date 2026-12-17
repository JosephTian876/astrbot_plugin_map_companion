/**
 * 陪伴地图 · 应用总控入口 (v2.5 · Vanilla ES Module · 零构建零 CDN)
 * 组装 apiClient、store、MapEngineManager、IndoorSvgRenderer、CustomWorldCanvas、VnSceneStage、UiPanels 及 v2.5 模块化面板。
 */

import { apiClient, detectPageScope } from "./api-client.js";
import { store, resolveUserFocusLatLng, sameSceneArt } from "./state-store.js";
import { syncSceneToChat } from "./scene-context.js";
import { UiPanels } from "./ui-panels.js";
import { readAvatar } from "./avatar-requests.js";
import { avatarBelongsTo, sameAvatarVersion } from "./avatar-state.js";
import { setupAdaptiveRealtimeSync, routeSseEventToApp } from "./sse-sync-client.js";
import { attachRenderTierLifecycle } from "./render-tier-manager.js";
const hydratePhotoPins = (...a) => import("./photo-pin-hydrator.js?v=1.1.1").then((m) => m.hydratePhotoPins(...a));
import { EcosystemBridgeController } from "./ecosystem-bridge.js";
import { attachLazyControllers } from "./lazy-controllers.js";
import { ensureGlobalImeTracking, isImeEventGuarded } from "./ime-guard.js";

class MapCompanionApp {
  constructor() {
    this._pollTimer = null;
    this.mapEngine = null;
    this.indoorRenderer = null;
    this.customCanvas = null;
    this.vnStage = null;
    this.worldWelcome = null;
    this.sseClient = null;

    this.ui = new UiPanels({
      onSwitchView: (v) => this.switchView(v),
      onStartTravel: (toPlaceId, mode, opts) => this.startTravel(toPlaceId, mode, opts),
      onQueueNextStop: (placeId, opts) => this.actOnStop(opts.clear ? "clear" : opts.depart ? "depart" : "queue", placeId, opts.selection),
      onRespondArrivalPrompt: (action, nextId, selection) => this.actOnStop(action, nextId, selection),
      onEnterIndoor: (place) => this.enterIndoorForPlace(place),
      onFocusPlaceId: (pid) => this.focusPlaceById(pid),
      onOpenTimelinePostcard: (entry) => {
        if (!entry || !store.accepts(entry) || store.target.scope !== "private") return;
        void this.travelAlbum.openJourneyPostcard({
          ...entry, snapshot_source: "timeline",
          caption: entry.slice_text || entry.summary || entry.caption || "",
          created_at: entry.arrived_at || entry.created_at || "",
          transit_mode: entry.mode || entry.transit_mode || "",
        });
      },
      onHoverRoute: (pid) => this.mapEngine?.setHoveredRouteKey?.(pid),
      onOpenMemoryDetail: (mem) => this.memoryModal?.open?.(mem),
      onSyncModelSettings: (st) => this.modelSettings?.syncFromState?.(st),
      onManageWishlist: (place, action) => this.manageWishlist(place, action),
      onOpenQuickChat: (ctx) => this.mobileUx?.bridge?.openQuickChat?.(ctx) || false,
      onOpenExternalNavigation: (place) => this.mobileUx?.bridge?.openExternalNavigation?.(place),
      onOpenCottageAuth: () => this.openCottageAuthorization(),
      onSyncLinkage: () => this.syncCompanionLinkageNow(),
    });

    this.ui._photoPinAppRef = this; this.mobileUx = null; this._mobileUxPromise = null;
    this.ecosystemBridge = new EcosystemBridgeController(this, { store, apiClient });
    attachLazyControllers(this);
    attachRenderTierLifecycle(this, store, apiClient);
  }

  _ensureMobileUx() {
    if (this.mobileUx) return Promise.resolve(this.mobileUx);
    if (!this._mobileUxPromise) {
      this._mobileUxPromise = import("./mobile-ux-controller.js?v=1.1.1").then((m) => {
        this.mobileUx = new m.MobileUxController(this); this.mobileUx.mount();
        if (store.state?.world) this.mobileUx.sync(store.state);
        return this.mobileUx;
      }).catch((err) => { this._mobileUxPromise = null; throw err; });
    }
    return this._mobileUxPromise;
  }

  async boot() {
    ensureGlobalImeTracking(document);
    this._bindEvents();
    const mobileUxPromise = this._ensureMobileUx().catch(() => null);
    this.ecosystemBridge?.mount();


    store.subscribe((state, reason, _prev, changedKeys) => {
      if (state.authEpoch !== _prev.authEpoch || state.scope !== _prev.scope ||
          state.world?.role_id !== _prev.world?.role_id || state.world?.world_id !== _prev.world?.world_id) {
        this._sceneRead = null;
        this.ui.closeAllModals();
        this.ui.closePlaceChat();
        this._switchMapTarget();
      }
      if (state.activeView !== _prev.activeView || state.mapSubView !== _prev.mapSubView) {
        this.mapEngine?.setMapVisible?.(state.activeView === "map" && state.mapSubView === "world");
        if (state.activeView !== "scene" && _prev.activeView === "scene") this.vnStage?.stopWeatherLoop?.();
        else if (state.activeView === "scene" && _prev.activeView !== "scene") this.vnStage?.startWeatherLoop?.();
      }
      if (reason === "sse_status") return;
      if (reason === "presence_tick") {
        this.ui.updatePresenceTick(state);
        if (state.activeView === "indoor") this.indoorRenderer?.render?.(state);
        else if (state.activeView === "scene") this.vnStage?.render?.(state);
        else if (this.isTextRenderTier?.()) this.textCompanionPanel?.syncState?.(state);
        else if (state.mapSubView === "custom") this.customCanvas?.render?.(state);
        else this.mapEngine?.updateState?.(state, "presence_tick");
        return;
      }

      this.ui.render(state);
      if (state.activeView === "scene") {
        this.vnStage?.render?.(state);
        this.sceneGallery?.syncFromState?.(state);
        this.customSceneArt?.syncFromState?.(state);
      }
      this.moodPopover?.syncIfOpen?.();
      this.worldWelcome?.render?.(state);
      if (!changedKeys || changedKeys.has("user_avatar") || changedKeys.has("resolvedUserAvatarSrc") || changedKeys.has("config")) {
        this.userAvatar.renderSettings(state);
      }
      this.travelAlbum?.render?.(state);
      this.photoWall?.render?.(state);
      this.mobileUx?.sync(state);
      this.ecosystemBridge?.syncState(state);
      this._syncSynergyHud(state);
      this.textCompanionPanel?.syncState?.(state);
      this.renderWorldStudioIfOpen?.(state);
      if (state.activeView === "indoor") {
        this.indoorRenderer?.render?.(state);
        this.indoorStudio?.syncState?.(state, reason, { renderFloorplan: false });
      } else {
        this.indoorStudio?.onViewLeave?.();
        if (this.isTextRenderTier?.()) return;
        if (state.mapSubView === "custom") this.customCanvas?.render?.(state);
        else this.mapEngine?.updateState?.(state, reason);
      }
    });

    this._setupRealtimeSync();
    this._offContext = apiClient.onHostContext(context => {
      if (store.target.scope === "private" && detectPageScope(window, context?.query) === "group") {
        apiClient.setScope("group");
        store.clearSession("group");
        this._validateMapSession();
      } else store.reapplyTheme();
    });
    let renderBootPromise = null;
    let bootData = null, bootTarget = null;
    try {
      const data = await apiClient.bootstrap({ scope: store.state.scope });
      const loaded = data?.world?.world_id && (data.presence || data.scene_snapshot) && store.applyBootstrap(data);
      if (!loaded) {
        throw new Error("未收到完整的地图，请重新连接。");
      }
      bootData = data;
      bootTarget = store.target;
      this._adoptSnapshot(data);
      // 先解析三档渲染模式再启动地图引擎：text 模式完全跳过 MapLibre 与 map-engine-manager 加载！
      renderBootPromise = this.resolveAndInitRenderTier(data);
      const target = store.target;
      const role = readAvatar("role"), brand = readAvatar("brand"), user = readAvatar("user");
      const [avRes, brRes, scRes, uavRes, bdRes, pinRes] = await Promise.all([
        this._hydrateAvatar(true, { commit: false }),
        this._hydrateBrandIcon(true, { commit: false }),
        this._hydrateSceneArt(true, { commit: false }),
        this.userAvatar.refresh(true, null, { commit: false }),
        this.hydrateWorldBackdrops({ commit: false }),
        hydratePhotoPins(apiClient, store, { commit: false }),
      ]);
      const bootBundle = {
        isDashboardHost: apiClient.isDashboardHost,
        ...(role() && avRes || {}),
        ...(brand() && brRes || {}),
        ...(scRes || {}),
        ...(user() && uavRes || {}),
        ...(bdRes && typeof bdRes === "object" ? bdRes : {}),
        ...(pinRes?.photo_pins ? { photo_pins: pinRes.photo_pins } : {}),
      };
      if (store.target === target) {
        store.applyBootHydration(bootBundle, "boot_hydration");
        this.artJobTracker.hydrateFromBootstrap(data?.art_jobs || []);
      }
    } catch (err) {
      if (err.code !== "STALE_SESSION") {
        this._showSyncStatus(true);
        console.error("[MapCompanion] bootstrap failed:", err);
      }
      if (store.state.avatarState === "loading") store.set({ avatarState: "default" }, "avatar_fallback");
    }

    await Promise.all([renderBootPromise || this.resolveAndInitRenderTier(null), mobileUxPromise]);
    this.mapEngine?.syncUserAvatarPin?.();
    this.mobileUx?.sync?.(store.state);
    this.mobileUx?.notifyReady();
    await this.ecosystemBridge?.handleInitialDeepLink();
    if (store.state.mapSubView === "custom") {
      this.ensureCustomCanvas().then((c) => c.render(store.state));
      this.ensureWorldStudio();
    }
    // 延迟背景挂载非首屏辅助模块（新手引导 / 欢迎浮卡），零阻塞首屏渲染
    const scheduleIdle = typeof window !== "undefined" && typeof window.requestIdleCallback === "function"
      ? (fn) => window.requestIdleCallback(fn, { timeout: 600 })
      : (fn) => setTimeout(fn, 250);
    scheduleIdle(() => {
      if (!store.isHintDismissed("world_welcome_card") && !store.state.world?.custom_origin) {
        this.ensureWorldWelcome().catch(() => {});
      }
      // 始终于首屏后静默水合今日行程、真实记忆胶囊与性能调优（引导已完成时 tour.maybeAutoStart 内部自动跳过）
      if (bootTarget) this.ensureCinemaControllers().then(() => {
        if (bootTarget === store.target) this.hydrateV241OnBoot?.(bootData);
      }).catch(() => {});
      if (store.state.scope !== "group") this.ensureCoCreateStudio().catch(() => {});
    });
  }

  async _hydrateAvatar(force = false, { commit = true } = {}) {
    const av = store.state.avatar, isHost = apiClient.isDashboardHost;
    const active = readAvatar("role");
    const done = (payload) => {
      if (!active() || store.state.avatar?.etag !== av?.etag) return null;
      if (!commit) return { avatar: payload };
      store.applyAvatar(payload, { isDashboardHost: isHost });
      return null;
    };
    if (!av || !av.has_image) {
      if (store.state.resolvedAvatarSrc) return done(av || { has_image: false, source: "monogram" });
      return null;
    }
    if (av.source === "custom_url" || !isHost) return done(av);
    if (!force && av.data_url && store.state.resolvedAvatarSrc) return null;
    try {
      const role_id = store.target.role_id;
      if (!role_id) return done({ has_image: false });
      const data = await apiClient.getAvatarData({ role_id, v: av.etag || undefined });
      if (avatarBelongsTo(data, role_id) && (!av.etag || av.etag === data.etag) &&
          (!av.source_version || av.source_version === data.source_version)) return done(data);
      return done({ has_image: false });
    } catch (err) {
      if (err.status === 409 && active()) {
        try {
          const data = await apiClient.getAvatarData({ role_id: store.target.role_id });
          if (avatarBelongsTo(data, store.target.role_id)) return done(data);
        } catch (_) { /* A second failure leaves the initials visible. */ }
        return done({ has_image: false });
      }
      if (active() && store.state.avatarState === "loading") {
        if (!commit) return { avatarState: "default" };
        store.set({ avatarState: "default" }, "avatar_fallback");
      }
    }
    return null;
  }

  async _hydrateBrandIcon(force = false, { commit = true } = {}) {
    const info = store.state.brand_icon, isHost = apiClient.isDashboardHost;
    const active = readAvatar("brand");
    const done = (payload) => {
      if (!active() || store.state.brand_icon?.etag !== info?.etag) return null;
      if (!commit) return { brand_icon: payload };
      store.applyBrandIcon(payload, { isDashboardHost: isHost });
      return null;
    };
    if (!info || !info.custom || !isHost) return done(info || { custom: false });
    if (!force && info.data_url && store.state.resolvedBrandIconSrc.startsWith("data:")) return null;
    try {
      const res = await apiClient.getBrandIconInfo({ data: true });
      if (res) return done(res);
    } catch (_) {}
    return null;
  }

  async _hydrateSceneArt(force = false, { commit = true } = {}) {
    const art = store.state.scene_art, isHost = apiClient.isDashboardHost;
    const target = store.target, placeId = store.state.scene_snapshot?.place_id || "";
    const sameCurrent = () => store.target === target &&
      (store.state.scene_snapshot?.place_id || "") === placeId &&
      (!art ? !store.state.scene_art?.has_art : sameSceneArt(art, store.state.scene_art, placeId, placeId) ||
        (art.art_key && art.art_key === store.state.scene_art?.art_key) ||
        (!art.art_key && !store.state.scene_art?.art_key && art.cache_key === store.state.scene_art?.cache_key && art.etag === store.state.scene_art?.etag));
    const done = (payload) => {
      if (!sameCurrent()) return null;
      if (!commit) return { scene_art: payload };
      store.applySceneArt(payload, { isDashboardHost: isHost });
      return null;
    };
    if (!art || !art.has_art) {
      if (store.state.resolvedSceneArtSrc) return done(null);
      return null;
    }
    if (!isHost) return done(art);
    const lookupKey = art.art_key || art.cache_key;
    if ((!force && art.data_url && store.state.resolvedSceneArtSrc) || !lookupKey) return null;
    try {
      const res = await apiClient.getSceneArtData(lookupKey, { role_id: target.role_id, world_id: target.world_id });
      if (res) return done({ ...art, ...res });
    } catch (_) {}
    return null;
  }

  _setupRealtimeSync() {
    this._offWs = apiClient.onWsEvent(message => routeSseEventToApp(this, store, message));
    setupAdaptiveRealtimeSync(this, store, apiClient);
    let failed = 0, retryAt = 0;
    this._pollTimer = setInterval(async () => {
      if (document.hidden || !navigator.onLine || apiClient.isAuthCircuitOpen || this._sessionPaused || this._refreshing ||
          this._switching || Date.now() < retryAt) return;
      if (apiClient.isWsConnected || this.sseClient?.connected) return;
      if (apiClient.isDashboardHost && this.dashboardEventPoller?.healthy) return;
      const target = store.target;
      const snap = await this.refreshState({ silent: true, full: Boolean(store.state.deviceSyncPending) });
      if (snap) { failed = retryAt = 0; return; }
      if (target !== store.target || this._sessionPaused) return;
      retryAt = Date.now() + Math.min(52000, 6500 * 2 ** Math.min(++failed, 3));
      this._showSyncStatus(true);
    }, 6500);
  }

  refreshState({ silent = false, full = true, revalidate = false } = {}) {
    const target = store.target;
    if (apiClient.isAuthCircuitOpen || (!revalidate && (this._sessionPaused || this._switching))) return Promise.resolve(null);
    if (this._refreshing?.target === target && this._refreshing.deviceGeneration === this._deviceGeneration) {
      if (full && !this._refreshing.full) this._refreshing.upgrade = true;
      return this._refreshing.result;
    }
    const read = this._refreshing = { target, deviceGeneration: this._deviceGeneration, full: full || !target.world_id };
    const current = () => this._refreshing === read && read.deviceGeneration === this._deviceGeneration && target === store.target && !apiClient.isAuthCircuitOpen && (revalidate || !this._sessionPaused);
    read.result = (async () => {
      try {
        const prevEtag = store.state.avatar?.etag || "";
        const prevBrandEtag = store.state.brand_icon?.etag || "";
        const prevUserAvEtag = store.state.user_avatar?.etag || "";
        const params = { role_id: revalidate ? undefined : target.role_id, scope: target.scope };
        const before = store.state;
        let snap = read.full ? await apiClient.bootstrap(params) : await apiClient.getState(params);
        if (!current()) return null;
        const newerWorld = snap.world_revision && snap.world_revision !== before.world_revision;
        const restarted = snap.server_boot_id && before.server_boot_id && snap.server_boot_id !== before.server_boot_id;
        if (!read.full && (read.upgrade || newerWorld || restarted || !store.accepts(snap))) {
          read.full = true;
          snap = await apiClient.bootstrap(params);
          if (!current()) return null;
        }
        if (!revalidate && target.role_id && snap?.world?.role_id && target.role_id !== snap.world.role_id) return null;
        if (!snap?.world?.world_id || (!snap.scene_snapshot && !snap.presence)) throw new Error("返回的地图状态不完整。");
        if (!revalidate && before !== store.state && (before.world_revision !== store.state.world_revision ||
            before.config?.settings_revision !== store.state.config?.settings_revision ||
            !sameAvatarVersion(before.avatar, store.state.avatar) || !sameAvatarVersion(before.user_avatar, store.state.user_avatar) ||
            before.scene_snapshot?.snapshot_id !== store.state.scene_snapshot?.snapshot_id)) return null;
        if (read.full) {
          if (revalidate && !snap.client_scope) store.clearSession();
          if (!store.applyBootstrap(snap)) throw new Error("地图归属已变化，请重新载入。");
        } else if (!store.applyLivePatch(snap, "poll")) return null;
        if (read.full) this._adoptSnapshot(snap);
        else this._showSyncStatus(false);
        const moved = target !== store.target;
        if (moved) {
          this.artJobTracker.hydrateFromBootstrap(snap.art_jobs || []);
          this.ensureCinemaControllers().then(() => {
            if (store.state.world === snap.world) this.hydrateV241OnBoot?.(snap);
          }).catch(() => {});
        }
        const media = [];
        if (moved || store.state.avatar?.etag !== prevEtag || !sameAvatarVersion(before.avatar, store.state.avatar)) media.push(this._hydrateAvatar(true));
        if (moved || store.state.brand_icon?.etag !== prevBrandEtag) media.push(this._hydrateBrandIcon(true));
        if (store.state.scope !== "group" && (moved || store.state.user_avatar?.etag !== prevUserAvEtag || !sameAvatarVersion(before.user_avatar, store.state.user_avatar))) media.push(this.userAvatar.refresh(true));
        if (moved || !sameSceneArt(before.scene_art, store.state.scene_art, before.scene_snapshot?.place_id, store.state.scene_snapshot?.place_id) ||
            (store.state.scene_art?.has_art && !store.state.resolvedSceneArtSrc)) media.push(this._hydrateSceneArt(true));
        if (read.full) media.push(this.hydrateWorldBackdrops(), hydratePhotoPins(apiClient, store));
        const refreshed = store.target;
        await Promise.all(media);
        return refreshed === store.target ? snap : null;
      } catch (error) {
        if (current() && revalidate && [401, 403].includes(error.status)) apiClient.tripStandaloneAuthCircuit("登录已过期");
        if (current() && !silent) this.ui.toast(error.message || "地图刷新失败，请稍后重试。", "warn");
        return null;
      } finally {
        if (this._refreshing === read) this._refreshing = null;
      }
    })();
    return read.result;
  }

  async switchWorld(id, { preset = false } = {}) {
    const target = store.target;
    if (!id || this._sessionPaused || this._switching || !target.role_id || target.scope !== "private") return false;
    this._switching = true;
    this._refreshing = null;
    const select = document.getElementById("workshop-world-select");
    if (select) select.disabled = true;
    try {
      const result = await apiClient.switchWorld({
        role_id: target.role_id, expected_world_id: target.world_id, scope: target.scope,
        ...(preset ? { preset_id: id } : { world_id: id }),
      });
      if (target !== store.target) return false;
      const world = result?.world;
      if (result?.ok === false || result?.refused || !world?.world_id || world.role_id !== target.role_id ||
          (!preset && world.world_id !== id) || (preset && world.template_id !== id && world.world_id !== id)) {
        throw new Error("未确认目标世界，请重新载入。");
      }
      const data = result.bootstrap || await apiClient.bootstrap({ role_id: target.role_id, scope: target.scope });
      if (target !== store.target) return false;
      if (data?.world?.world_id !== world.world_id || data.world.role_id !== target.role_id || !store.applyBootstrap(data)) {
        throw new Error("世界已变化，请重新载入。");
      }
      this.ui.toast("已切换至「" + world.name + "」。");
      await Promise.all([this._hydrateSceneArt(true), this.hydrateWorldBackdrops(), hydratePhotoPins(apiClient, store)]);
      return true;
    } catch (error) {
      if (target === store.target) this.ui.toast(error.message || "切换世界失败。", "risk");
      return false;
    } finally {
      this._switching = false;
      if (select) {
        select.disabled = store.target.scope !== "private";
        select.value = store.target.world_id || "";
      }
    }
  }

  _mergePhotoPins(newPins = []) {
    const prev = store.state.photo_pins || [];
    const byId = new Map(prev.map((p) => [p.pin_id, p]));
    const added = [];
    for (const pin of newPins) {
      if (!pin || !pin.pin_id) continue;
      if (!pin.thumb_ref && !pin.data_url) continue;
      if (!byId.has(pin.pin_id)) {
        added.push(pin);
        byId.set(pin.pin_id, pin);
      }
    }
    if (added.length) {
      store.set({ photo_pins: [...added, ...prev] }, "photo_pinned");
      if (apiClient.isDashboardHost && added.some((p) => !p.data_url)) {
        hydratePhotoPins(apiClient, store).catch(() => {});
      }
    }
  }

  // ==================== 核心视图与交互动作 ====================

  switchView(view) {
    if (!["map", "scene", "indoor"].includes(view)) return;
    if (view === "indoor" && !(store.state.indoor_spaces || []).length) {
      this.ui.toast("当前世界尚未配置室内空间", "warn");
      return;
    }
    if (view !== "indoor" && store.state.activeView === "indoor") this.indoorStudio?.onViewLeave?.();
    if (view !== "scene" && store.state.activeView === "scene") this.vnStage?.stopWeatherLoop?.();
    if (view !== "map") {
      this.onboardingTour?.cancelAutoStart?.();
      this.mapEngine?.cinematicCam?.cancelFlightAndOrbit?.();
    }
    store.set({ activeView: view }, "view_switch");
    if (view === "map") {
      if (this.isTextRenderTier?.()) this.textCompanionPanel?.syncState?.(store.state);
      else if (store.state.mapSubView === "custom") this.ensureCustomCanvas().then((c) => c.render(store.state));
      else requestAnimationFrame(() => this.mapEngine?.resize?.());
    } else if (view === "scene") {
      this.ensureVnStage().then((st) => { st.render(store.state); st.startWeatherLoop?.(); });
      this.ensureSceneGallery();
      this._refreshSceneSnapshot();
    } else if (view === "indoor") {
      Promise.all([this.ensureIndoorRenderer(), this.ensureIndoorStudio()]).then(([r, s]) => {
        r.render(store.state);
        s.syncState(store.state, "view_switch", { renderFloorplan: false });
      });
    }
  }

  async _refreshSceneSnapshot() {
    const target = store.target;
    const place_id = store.state.scene_snapshot?.place_id;
    const token = this._sceneRead = {};
    const active = () => this._sceneRead === token && store.target === target &&
      store.state.activeView === "scene" && store.state.scene_snapshot?.place_id === place_id;
    try {
      const data = await apiClient.getScene({ ...target, place_id });
      if (!active() || (data?.scene_snapshot?.place_id && data.scene_snapshot.place_id !== place_id)) return;
      if (data?.scene_snapshot || data?.scene_art || data?.capabilities) {
        store.applyLivePatch(
          {
            ...(data.scene_snapshot ? { scene_snapshot: data.scene_snapshot } : {}),
            ...(data.scene_art !== undefined ? { scene_art: data.scene_art } : {}),
            ...(data.capabilities ? { capabilities: data.capabilities } : {}),
            ...(Array.isArray(data.art_jobs) ? { art_jobs: data.art_jobs } : {}),
          },
          "scene_refresh"
        );
        await this._hydrateSceneArt(true);
      }
      if (!active()) return;
      if (data?.auto_scene_art?.job?.job_id) {
        this.artJobTracker?.trackJob(data.auto_scene_art.job);
      } else if (
        data?.auto_scene_art === undefined &&
        store.state.scope !== "group" &&
        (store.state.config?.scene_auto_generate || store.state.config?.auto_generate_scene_art) &&
        !store.state.resolvedSceneArtSrc &&
        !store.state.sceneArtGenerating
      ) {
        this.generateSceneArt({ force: false, silentFail: true, auto: true });
      }
    } catch (_) {
      /* 保留当前快照 */
    } finally {
      if (active()) void this.refreshSceneMemories?.({ placeId: place_id, limit: 8 });
    }
  }

  async selectMapLayer(layerMode) {
    const raw = String(layerMode || "vector3d").trim().toLowerCase();
    const clean =
      raw === "3d_buildings"
        ? "vector3d"
        : ["vector3d", "satellite", "night", "classic", "sentinel2"].includes(raw)
        ? raw
        : "vector3d";
    store.set({ activeView: "map", mapSubView: "world", mapLayerMode: clean }, "map_layer");
    if (this.isTextRenderTier?.()) return;
    const engine = this.mapEngine || (await this.ensureMapEngine());
    requestAnimationFrame(() => engine?.resize?.());
    await engine?.setMapLayerMode?.(clean);
  }

  switchMapSubView(sub) {
    if (sub === "custom") {
      store.set({ activeView: "map", mapSubView: "custom" }, "map_sub_view");
      this.ensureCustomCanvas().then((c) => c.render(store.state));
      this.ensureWorldStudio();
      return;
    }
    store.set({ activeView: "map", mapSubView: "world" }, "map_sub_view");
    if (!this.isTextRenderTier?.()) requestAnimationFrame(() => this.mapEngine?.resize?.());
  }

  selectPlace(place) {
    if (!place) return;
    store.set({ selectedPlaceId: place.place_id }, "select_place");
  }

  focusPlaceById(placeId) {
    const place = store.getPlaceById(placeId);
    if (!place) return;
    store.set({ activeView: "map", selectedPlaceId: place.place_id }, "focus_place");
    if (this.isTextRenderTier?.()) return;
    if (store.state.mapSubView === "custom") {
      this.ensureCustomCanvas().then((c) => c.focusPlace(place));
    } else if (Number.isFinite(place.lat) && Number.isFinite(place.lng)) {
      this.mapEngine?.flyTo?.(place.lat, place.lng, 14.8);
    }
  }

  locateRole() {
    const snap = store.state.scene_snapshot;
    if (!snap) return;
    if (store.state.activeView !== "map") store.set({ activeView: "map" }, "locate_role");
    if (this.isTextRenderTier?.()) { this.textCompanionPanel?.syncState?.(store.state); return; }
    if (store.state.mapSubView === "custom") {
      const p = store.getPlaceById(snap.place_id);
      if (p) this.ensureCustomCanvas().then((c) => c.focusPlace(p));
      this.ui.toast(`已定位至 ${snap.role_name || "她"} 所在的「${snap.place_name || ""}」`);
    } else if (Number.isFinite(snap.latitude) && Number.isFinite(snap.longitude)) {
      this.mapEngine?.cinematicCompanionSwoop?.() || this.mapEngine?.flyTo?.(snap.latitude, snap.longitude, 14.8);
    }
  }

  locateUser() {
    if (store.state.scope === "group" || this.isTextRenderTier?.()) return;
    const focus = resolveUserFocusLatLng(store.state);
    if (!focus) {
      this.ui.toast("尚未配置常驻城市或开启手机定位，请在「⚙️ 设置」选择你的城市。", "warn");
      return;
    }
    const needSwitch = store.state.activeView !== "map" || store.state.mapSubView !== "world";
    if (needSwitch) {
      store.set({ activeView: "map", mapSubView: "world" }, "locate_user");
      this.mapEngine?.resize?.();
    }
    this.mapEngine?.cinematicFlyTo?.(focus.lat, focus.lng, focus.zoom, { pitch: 48 });
  }

  openIndoorSpace(placeId, _opts = {}) {
    const place = placeId ? store.getPlaceById(placeId) : store.getCurrentPlace();
    const space = (placeId && store.getIndoorSpaceForPlace(placeId)) || (place && store.getIndoorSpaceForPlace(place.place_id)) || store.getActiveIndoorSpace();
    if (!space) { this.ui.toast("该地点暂未配置室内空间", "warn"); return false; }
    store.set({ activeView: "indoor", activeIndoorSpaceId: space.space_id, inspectedRoomId: null, selectedPlaceId: null }, "enter_indoor");
    Promise.all([this.ensureIndoorRenderer(), this.ensureIndoorStudio()]).then(([r, s]) => {
      r.render(store.state);
      s.syncState(store.state, "enter_indoor", { renderFloorplan: false });
    });
    return true;
  }
  enterIndoorForPlace(place) {
    const target = place || store.getCurrentPlace(), space = target ? store.getIndoorSpaceForPlace(target.place_id) : store.getActiveIndoorSpace();
    if (!space) { this.ui.toast("该地点暂未配置室内空间，先回公寓或宅邸吧", "warn"); return; }
    store.set({ activeView: "indoor", activeIndoorSpaceId: space.space_id, inspectedRoomId: null, selectedPlaceId: null }, "enter_indoor");
    Promise.all([this.ensureIndoorRenderer(), this.ensureIndoorStudio()]).then(([r, s]) => {
      r.render(store.state);
      s.syncState(store.state, "enter_indoor", { renderFloorplan: false });
    });
  }

  exitIndoorView() {
    store.set({ activeView: "map" }, "exit_indoor");
    if (!this.isTextRenderTier?.() && store.state.mapSubView !== "custom") {
      requestAnimationFrame(() => this.mapEngine?.resize?.());
    }
  }

  // 点击室内房间仅查看高亮，绝不瞬移角色！
  inspectIndoorRoom(roomId) {
    if (!roomId) return;
    store.set({ inspectedRoomId: roomId }, "inspect_room");
  }

  // 用户点击「✨ 邀她来这间房」后，平滑沿门洞步行过去
  async inviteToIndoorRoom(roomId, space) {
    const target = store.target;
    try {
      const { inviteToIndoorRoom } = await import("./indoor-actions.js?v=1.1.1");
      return await inviteToIndoorRoom(this, target, space, roomId);
    } catch (error) {
      if (target === store.target) this.ui.toast(error.message || "暂时无法邀请。", "risk");
    }
  }

  async performPresenceAction(action, placeId = null, roomId = null, mood = null, extra = null) {
    const target = store.target;
    if (target.scope !== "private") return;
    if (action === "enter_room") return this.inviteToIndoorRoom(roomId, store.getIndoorSpaceForPlace(placeId));
    const snap = store.state.scene_snapshot;
    const room = roomId && !["commuting", "in_transit"].includes(snap?.status)
      ? store.getIndoorSpaceForPlace(placeId || snap?.place_id) : null;
    if (roomId && !room?.rooms?.some(value => value.room_id === roomId)) {
      this.ui.toast("所选房间已变化，请重新选择。", "warn");
      return;
    }
    try {
      const res = await apiClient.presenceAction({
        ...target,
        action,
        place_id: placeId || store.state.scene_snapshot?.place_id,
        ...(room ? { room_id: roomId, space_id: room.space_id, base_rev: room.layout_rev } : {}),
        mood: mood || undefined,
        ...(extra && typeof extra === "object" ? extra : {}),
      });
      if (target !== store.target) return;
      if (!res?.presence || res.ok === false || res.refused || (action === "join" && !res.presence.co_present)) {
        throw new Error(res?.message || "未能确认当前位置。");
      }
      store.applyLivePatch(res, `presence_${action}`);
      if (res?.auto_scene_art?.job?.job_id) this.artJobTracker?.trackJob(res.auto_scene_art.job);
      if (action === "join") this.ui.toast("你轻轻走过去，现在正陪在她身边");
      else if (action === "observe") this.ui.toast("已切换为安静旁观模式");
      else if (action === "set_mood" && mood === "auto") this.ui.toast("已恢复跟随陪伴实时心情");
      else if (action === "set_mood" && mood) this.ui.toast(`已切换神态：${res?.scene_snapshot?.mood_label || extra?.mood_label || mood}`);
      return res;
    } catch (err) {
      if (store.target === target) this.ui.toast(err.message || "状态切换失败", "risk");
    }
  }

  async startTravel(toPlaceId, mode = null, opts = {}) {
    const target = store.target;
    if (!toPlaceId || !store.getPlaceById(toPlaceId) || target.scope !== "private" || this._departing === target) return;
    this._departing = target;
    try {
      const res = await apiClient.startTravel({
        ...target,
        to_place_id: toPlaceId,
        mode: mode || undefined,
        ...(opts?.journeyDays ? { journey_days: opts.journeyDays } : {}),
      });
      if (target !== store.target) return;
      if (!res?.presence || !res.scene_snapshot || res.ok === false || res.refused) throw new Error(res?.message || "未确认出发。");
      store.applyLivePatch(res, "travel_start");
      const destination = store.getPlaceById(toPlaceId);
      this.ui.toast("已出发前往「" + (destination?.name || toPlaceId) + "」。");
      if (!this.isTextRenderTier?.() && Number.isFinite(destination?.lat) && Number.isFinite(destination?.lng) &&
          store.state.activeView === "map" && store.state.mapSubView === "world") {
        this.mapEngine?.flyTo?.(destination.lat, destination.lng, 14);
      }
      return res;
    } catch (err) {
      if (target === store.target) this.ui.toast(err.message || "出发失败", "risk");
    } finally {
      if (this._departing === target) this._departing = null;
    }
  }

  async manageWishlist(placeOrItem, action = "toggle") {
    const target = store.target;
    const pid = placeOrItem?.place_id;
    if (!pid || target.scope !== "private" || !store.getPlaceById(pid)) return null;
    const wish = store.state.wishlist.find(row => row.place_id === pid);
    try {
      const res = await apiClient.manageWishlist({
        ...target, action, place_id: pid, wishlist_id: wish?.wishlist_id,
      });
      if (target !== store.target) return null;
      if (res?.ok) {
        store.applyLivePatch({
          ...(res.world_revision ? { world_revision: res.world_revision } : {}),
          ...(Array.isArray(res.items) ? { wishlist: res.items } : {}),
          ...(Array.isArray(res.places) ? { places: res.places } : {}),
        }, "wishlist_updated");
        if (res.message) this.ui.toast(res.message);
      } else if (res?.message) {
        this.ui.toast(res.message, "warn");
      }
      return res;
    } catch (err) {
      if (target === store.target) this.ui.toast(err.message || "更新愿望清单失败", "risk");
      return null;
    }
  }

  async actOnStop(action, placeId, selection) {
    const target = store.target;
    try {
      const mod = await import("./travel-actions.js?v=1.1.1");
      return await mod.actOnStop(this, target, action, placeId, selection);
    } catch (error) {
      if (target === store.target) this.ui.toast(error.message || "请重新打开行程卡片。", "risk");
    }
  }

  async accompanyDeparture(eta) {
    const target = store.target;
    try {
      const mod = await import("./travel-actions.js?v=1.1.1");
      return await mod.accompany(this, target, eta);
    } catch (error) {
      if (store.target === target) this.ui.toast(error.message || "请重试同行。", "warn");
    }
  }

  _syncSynergyHud(state) {
    if (typeof document === "undefined") return;
    if (!this._synergyHudModPromise) {
      this._synergyHudModPromise = import("./map-synergy-hud.js?v=1.1.1").catch(() => {
        this._synergyHudModPromise = null;
        return null;
      });
    }
    this._synergyHudModPromise.then((mod) => {
      if (!mod) return;
      const latest = store.state || state;
      mod.renderTravelEtaHud(document.getElementById("hud-travel-eta"), latest, {
        onAccompanyDeparture: (etaInfo) => this.accompanyDeparture(etaInfo),
      });
      const dcOpts = {
        onOpenQuickChat: (ctx) => this.mobileUx?.bridge?.openQuickChat?.(ctx) || false,
        apiClient,
        store,
        onToast: (m, t) => this.ui?.toast?.(m, t),
      };
      mod.renderDualCityResonance(document.getElementById("sidebar-dual-city-resonance"), latest, { ...dcOpts, compact: true });
      mod.renderDualCityResonance(document.getElementById("mobile-dual-city-resonance"), latest, { ...dcOpts, compact: true });
    });
  }

  async arriveNow() {
    try {
      const res = await apiClient.arriveTravel({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
      });
      store.applyLivePatch(res, "travel_arrive");
      if (res?.auto_scene_art?.job?.job_id) this.artJobTracker?.trackJob(res.auto_scene_art.job);
      await this._hydrateSceneArt(true);
      const name = res?.scene_snapshot?.place_name || "目的地";
      this.ui.toast(res?.newly_discovered ? `已抵达「${name}」，新地标已点亮！` : `已准点抵达「${name}」`);
    } catch (err) {
      this.ui.toast(err.message || "抵达操作失败", "risk");
    }
  }

  async generateSceneArt(opts = {}) {
    const { silentFail = false } = opts;
    const target = store.target;
    const placeId = opts.placeId || store.state.scene_snapshot?.place_id;
    if (target.scope !== "private" || !store.getPlaceById(placeId)) return false;
    if (store.state.sceneArtGenerating || this.artJobTracker?.hasActiveSceneJob?.()) return false;
    const submitToken = this.artJobTracker?.beginSubmission?.("scene_art", target);
    store.set({ sceneArtGenerating: true }, "scene_art_loading");
    try {
      await this.ensureCustomSceneArt();
      if (target !== store.target || !store.getPlaceById(placeId)) return false;
      if (opts.mode === "edit") {
        const liveArt = store.state.scene_art || store.state.scene_snapshot?.scene_art || {};
        const livePlace = store.state.scene_snapshot?.place_id || "";
        const sameBase = (!opts.baseArtKey || !liveArt.art_key || liveArt.art_key === opts.baseArtKey) &&
          (!opts.baseCacheKey || !liveArt.cache_key || liveArt.cache_key === opts.baseCacheKey);
        if (livePlace !== placeId || !sameBase) {
          if (!silentFail) this.ui.toast("当前场景或底图已切换，已取消本次编图微调，请确认新画面后再试。", "warn");
          return false;
        }
      }
      const buildPayload = this._buildSceneArtRequestPayload;
      const req = typeof buildPayload === "function"
        ? buildPayload(opts, store.state, document.getElementById("scene-stage"), apiClient.isDashboardHost)
        : { role_id: store.state.world?.role_id, place_id: opts.placeId || store.state.scene_snapshot?.place_id, force: Boolean(opts.force) };
      const res = await apiClient.generateSceneArt({ ...req, ...target, place_id: placeId, selected_place: opts.selectedPlace === true });
      if (target !== store.target) return false;
      if (res?.async && res?.job) {
        const job = { ...res.job, role_id: res.job.role_id || target.role_id, world_id: res.job.world_id || target.world_id, scope: res.job.scope || target.scope };
        const tracked = await this.artJobTracker.trackJob(job);
        if (!silentFail) {
          this.ui.toast(tracked === false
            ? `任务已受理（${job.job_id}），追踪模块暂不可用，请稍后刷新查询，无需重复提交。`
            : res.message || "已转入后台绘制，切换插件或刷新页面也不会丢失结果", tracked === false ? "warn" : undefined);
        }
        return true;
      }
      const artPayload = res?.scene_art || res;
      if (res?.ok && artPayload?.has_art) {
        if (store.state.scene_snapshot?.place_id === placeId) store.applySceneArt(artPayload, { isDashboardHost: apiClient.isDashboardHost });
        if (res.pin) this._mergePhotoPins([res.pin]);
        this.travelAlbum?.loadEntries?.({ silent: true });
        this.ui.toast(res.message || (res.cached ? "已加载此刻实景画作" : "此刻实景画作已绘制完成！"));
        return true;
      }
      if (!silentFail && ["refused", "failed", "unavailable"].includes(res?.llm_refine_status)) {
        this.customSceneArt?.showActionableWarning?.(res);
      }
      if (!silentFail) this.ui.toast(res?.llm_refine_warning || res?.message || "未检测到可用生图服务，可在陪伴插件配置生图或上传本地照片。", "warn", 4800);
      return false;
    } catch (err) {
      if (!silentFail) this.ui.toast(err.message || "调用生图绘制场景失败", "risk");
      return false;
    } finally {
      this.artJobTracker?.endSubmission?.(submitToken);
      if (target === store.target && !this.artJobTracker?.hasActiveSceneJob?.()) store.set({ sceneArtGenerating: false }, "scene_art_done");
    }
  }

  syncSceneToChat() {
    return syncSceneToChat(this);
  }

  async syncSceneToQq() {
    return this.syncSceneToChat();
  }

  async updateSettingsPartial(partial, options = {}) {
    const target = store.target;
    const session = this.settingsSession;
    const { saveSettings } = await import("./settings-persistence.js?v=1.1.1");
    return saveSettings(this, partial, { session, ...options }, target);
  }

  async saveMovedPlace(place, posOrCanvasX, maybeCanvasY) {
    const target = store.target;
    const base = store.state.world_revision;
    if (target.scope !== "private" || !base || store.state.world_edit_version !== 1 ||
        !place?.place_id || !store.getPlaceById(place.place_id)) {
      this.ui.toast("请在已更新的私人窗口中重新确认地标。", "warn");
      return false;
    }
    const geo = posOrCanvasX && typeof posOrCanvasX === "object";
    const patch = geo ? { lat: posOrCanvasX.lat, lng: posOrCanvasX.lng } : { canvas_x: posOrCanvasX, canvas_y: maybeCanvasY };
    if (!Object.values(patch).every(Number.isFinite)) return false;
    try {
      const res = await apiClient.upsertPlace({ ...target, action: "update", base_world_revision: base,
        place: { place_id: place.place_id, ...patch } });
      if (target !== store.target) return false;
      if (res?.place?.place_id !== place.place_id || res.conflict || !res.world_revision ||
          ![base, res.world_revision].includes(store.state.world_revision) || !store.applyLivePatch(res, "place_moved")) {
        throw new Error("未能确认坐标变更，请刷新地图。");
      }
      this.ui.toast("已更新「" + res.place.name + "」的位置。");
      return true;
    } catch (error) {
      if (target === store.target) this.ui.toast(error.message || "坐标保存失败，已保留原位置。", "risk");
      return false;
    }
  }

  async handleConnectPlaceClick(place) {
    const target = store.target;
    if (store.state.world_edit_version !== 1 || !store.state.world_revision || target.scope !== "private") {
      return this.ui.toast("请在已更新的私人窗口中连接路线。", "warn");
    }
    const fromId = store.state.connectingFromPlaceId;
    if (fromId === "__pick__") {
      store.set({ connectingFromPlaceId: place.place_id }, "connect_start");
      this.ui.toast(`已选起点「${place.name}」，请点击终点地标完成连线`);
      return;
    }
    if (fromId === place.place_id) {
      store.set({ connectingFromPlaceId: null }, "connect_cancel");
      return;
    }
    try {
      const res = await apiClient.upsertEdge({
        ...target, base_world_revision: store.state.world_revision, origin: "manual",
        from_place_id: fromId,
        to_place_id: place.place_id,
        mode: "walk",
        duration_min: 10,
      });
      if (target !== store.target) return;
      if (!Array.isArray(res?.edges) || !res.world_revision || !store.applyLivePatch(res, "edge_created")) {
        throw new Error("未确认连线，请刷新。");
      }
      store.set({ connectingFromPlaceId: null }, "edge_connected");
      this.ui.toast(`已连通新路线 → ${place.name}`);
    } catch (err) {
      if (target !== store.target) return;
      this.ui.toast(err.message || "连接路线失败", "risk");
      store.set({ connectingFromPlaceId: null }, "connect_cancel");
    }
  }

  // ==================== DOM 事件与快捷键绑定 ====================

  _bindEvents() {
    // 核心三视图切换：3D 地图 / 此刻场景 / 室内空间
    document.querySelectorAll(".mc-triad-btn[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => this.switchView(btn.getAttribute("data-view")));
    });

    // 地图图层模式切换：3D 建筑 / 卫星地球 / 实景夜景 / 矢量手绘 / 全球视角
    document.getElementById("btn-layer-vector3d")?.addEventListener("click", () => this.selectMapLayer("vector3d"));
    document.getElementById("btn-layer-satellite")?.addEventListener("click", () => this.selectMapLayer("satellite"));
    document.getElementById("btn-layer-night")?.addEventListener("click", () => this.selectMapLayer("night"));
    document.getElementById("btn-sub-custom")?.addEventListener("click", () => this.switchMapSubView("custom"));
    document.getElementById("btn-globe-overview")?.addEventListener("click", () => {
      store.set({ activeView: "map", mapSubView: "world" }, "globe_overview");
      requestAnimationFrame(() => {
        this.mapEngine?.resize?.();
        this.mapEngine?.flyToGlobe?.();
      });
    });

    // Google-Earth 风格交互控件簇（回正北方 / 缩放 / 3D 倾斜 / 旋转俯仰微调）
    document.getElementById("btn-ge-compass")?.addEventListener("click", () => this.mapEngine?.resetNorth?.());
    document.getElementById("btn-ge-zoom-in")?.addEventListener("click", () => this.mapEngine?.zoomIn?.());
    document.getElementById("btn-ge-zoom-out")?.addEventListener("click", () => this.mapEngine?.zoomOut?.());
    document.getElementById("btn-toggle-3d-tilt")?.addEventListener("click", () => this.mapEngine?.toggle3dTilt?.());
    document.getElementById("btn-ge-rot-l")?.addEventListener("click", () => this.mapEngine?.nudgeBearing?.(-28));
    document.getElementById("btn-ge-rot-r")?.addEventListener("click", () => this.mapEngine?.nudgeBearing?.(28));
    document.getElementById("btn-ge-tilt-up")?.addEventListener("click", () => this.mapEngine?.nudgePitch?.(14));
    document.getElementById("btn-ge-tilt-dn")?.addEventListener("click", () => this.mapEngine?.nudgePitch?.(-14));

    // 手绘矢量画布缩放控制按钮
    document.getElementById("btn-custom-zoom-in")?.addEventListener("click", () => this.customCanvas?.zoomByStep?.(1.28));
    document.getElementById("btn-custom-zoom-out")?.addEventListener("click", () => this.customCanvas?.zoomByStep?.(0.78));
    document.getElementById("btn-custom-zoom-reset")?.addEventListener("click", () => this.customCanvas?.resetView?.());

    // 侧栏核心操作
    document.getElementById("btn-sidebar-join")?.addEventListener("click", () => this.performPresenceAction("join"));
    document.getElementById("btn-sidebar-observe")?.addEventListener("click", () => this.performPresenceAction("observe"));
    document.getElementById("btn-sidebar-indoor")?.addEventListener("click", () => this.enterIndoorForPlace());
    document.getElementById("btn-arrive-now")?.addEventListener("click", () => this.arriveNow());

    // 移动端 Bottom Sheet 快捷按钮
    document.getElementById("sheet-btn-join")?.addEventListener("click", () => this.performPresenceAction("join"));
    document.getElementById("sheet-btn-observe")?.addEventListener("click", () => this.performPresenceAction("observe"));
    document.getElementById("sheet-btn-scene")?.addEventListener("click", () => this.switchView("scene"));

    // 3 档通勤拟真度
    document.querySelectorAll(".mc-realism-btn[data-realism]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const level = Number(btn.getAttribute("data-realism"));
        this.updateSettingsPartial({ commute_realism_level: level });
      });
    });

    // 昨 / 今 / 明 三日轨迹时间线
    document.querySelectorAll(".mc-day-tab[data-day]").forEach((btn) => {
      btn.addEventListener("click", () => {
        store.set({ timelineDayOffset: Number(btn.getAttribute("data-day")) }, "timeline_day");
      });
    });

    // 地图右下悬浮微控
    document.getElementById("fab-locate")?.addEventListener("click", () => this.locateRole());
    document.getElementById("fab-locate-user")?.addEventListener("click", () => this.locateUser());
    document.getElementById("topbar-distance-pill")?.addEventListener("click", () => {
      if (store.state.scope !== "group") this.locateUser();
    });
    document.getElementById("fab-trails")?.addEventListener("click", () => {
      store.set({ showTrails: !store.state.showTrails }, "toggle_trails");
    });
    document.getElementById("fab-fog")?.addEventListener("click", () => this.toggleFogWithToast?.());
    document.getElementById("fab-photos")?.addEventListener("click", () => this.photoWall?.toggle?.());
    document.getElementById("fab-indoor")?.addEventListener("click", () => this.enterIndoorForPlace());
    document.getElementById("btn-close-popover")?.addEventListener("click", () => {
      store.set({ selectedPlaceId: null }, "close_popover");
    });

    // 此刻场景舞台按钮（AI 生图 / 神态 / 进屋 / QQ 同步 / 抽屉）
    document.getElementById("btn-scene-generate-art")?.addEventListener("click", () => {
      this.generateSceneArt({ force: Boolean(store.state.resolvedSceneArtSrc) });
    });
    document.getElementById("btn-scene-sync-qq")?.addEventListener("click", () => this.syncSceneToQq());
    document.getElementById("btn-vn-presence-cta")?.addEventListener("click", (e) => {
      const next = e.currentTarget.dataset.nextAction || "join";
      this.performPresenceAction(next);
    });
    document.getElementById("btn-scene-mood-cycle")?.addEventListener("click", (e) => {
      e.stopPropagation();
      this.moodPopover?.toggle(e.currentTarget);
    });
    document.getElementById("btn-scene-indoor")?.addEventListener("click", () => this.enterIndoorForPlace());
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

    // 世界与家装工坊开关（严格默认收起，首次打开时按需加载工坊控制器）
    const setWorkshop = (open) => {
      store.set({ workshopOpen: open }, "workshop_toggle");
      if (open) this.ensureWorldStudio().then(() => this.worldStudioPage?.onStudioOpened?.());
    };
    document.getElementById("btn-open-workshop")?.addEventListener("click", () => setWorkshop(!store.state.workshopOpen));
    document.getElementById("btn-close-workshop")?.addEventListener("click", () => setWorkshop(false));
    document.getElementById("workshop-backdrop")?.addEventListener("click", () => setWorkshop(false));

    // 工坊切换世界/预设
    document.getElementById("workshop-world-select")?.addEventListener("change", event => {
      const option = event.target.selectedOptions[0];
      if (option) void this.switchWorld(option.value, { preset: option.dataset.kind === "preset" });
    });

    // 工坊拖拽编辑 & 连线模式（同时支持真实 3D/卫星地图与手绘矢量地图）
    document.getElementById("btn-toggle-drag-edit")?.addEventListener("click", () => {
      const next = !store.state.workshopEditMode;
      const sub = store.state.mapSubView === "custom" ? "custom" : "world";
      store.set({ activeView: "map", mapSubView: sub, workshopEditMode: next, connectingFromPlaceId: null, workshopOpen: false }, "toggle_edit");
      if (next) this.ui.toast(sub === "custom" ? "已进入手绘地图拖拽编辑模式，拖动任意地标松手即保存" : "已开启真实地图拖拽编辑模式，拖动任意地标或居所松手即保存");
    });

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
      if (next) this.ui.toast("请依次点击起点与终点地标完成连线");
    });

    document.getElementById("btn-exit-custom-edit")?.addEventListener("click", () => {
      store.set({ workshopEditMode: false, vectorCalibrateMode: false, connectingFromPlaceId: null }, "exit_edit");
    });
    document.getElementById("btn-exit-world-edit")?.addEventListener("click", () => {
      store.set({ workshopEditMode: false }, "exit_edit");
    });
    document.getElementById("fab-drag-edit")?.addEventListener("click", () => {
      document.getElementById("btn-toggle-drag-edit")?.click();
    });

    // 对话建世界模态窗（按需加载 world-transfer.js 中的安全提交器：去重、回执短路、建后载入失败仅重试读取）
    document.getElementById("btn-open-ai-builder")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      this.ui.openModal("modal-ai-builder");
    });
    document.getElementById("ai-builder-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const { submitAiWorldBuilder } = await import("./world-transfer.js?v=1.1.1");
        await submitAiWorldBuilder(this);
      } catch (err) {
        this.ui.toast(err?.message || "创建世界失败", "risk");
      }
    });

    // 360px 移动端预览
    document.getElementById("btn-open-preview-gate")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      this.ui.openPreviewGateModal();
    });

    for (const type of ["world-json", "worldpack"]) {
      const zipped = type === "worldpack";
      const picker = document.getElementById("input-import-" + type);
      let recipient;
      const open = async (target, file) => {
        try {
          const { openWorldTransfer } = await import("./world-transfer.js?v=1.1.1");
          if (target === store.target) openWorldTransfer(this, { target, zipped, file });
        } catch (error) {
          this.ui.toast(error.message || "请重新打开分享窗口", "risk");
        }
      };
      document.getElementById("btn-export-" + type)?.addEventListener("click", () => open(store.target));
      picker?.addEventListener("click", () => { recipient = store.target; });
      picker?.addEventListener("change", () => {
        const file = picker.files?.[0];
        const target = recipient || store.target;
        picker.value = "";
        recipient = null;
        if (target !== store.target) return this.ui.toast("目标已切换，请重新选择文件", "risk");
        if (file) open(target, file);
      });
    }

    // 全局快捷键：1=3D地图，2=此刻场景，3=室内空间，Esc 关闭弹窗与抽屉（带 IME 80ms 守卫）
    window.addEventListener("keydown", (e) => {
      if (isImeEventGuarded(e) || document.querySelector("dialog[open]")) return;
      const tag = document.activeElement?.tagName;
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if (e.key === "Escape") {
        if (this.globalSearch?.isOpen) { this.globalSearch.close(); return; }
        if (this.customSceneArt?.isOpen) { this.customSceneArt.close(); return; }
        if (this.photoWall?.isOpen) { this.photoWall.close(); return; }
        if (this.cocreateStudio?.isOpen) { this.cocreateStudio.close(); return; }
        const child = document.querySelector(".mc-modal-backdrop.is-open[id^='modal-v340-']");
        if (child) { this.ui.closeModal(child.id); return; }
        this.ui.closeAllModals();
        this.indoorStudio?.closeOpenOverlays?.();
        if (store.state.workshopOpen) store.set({ workshopOpen: false }, "esc");
        if (store.state.selectedPlaceId) store.set({ selectedPlaceId: null }, "esc");
        if (store.state.workshopEditMode) store.set({ workshopEditMode: false }, "esc");
        if (store.state.connectingFromPlaceId) store.set({ connectingFromPlaceId: null }, "esc");
        if (store.state.indoorCalibrateMode) store.set({ indoorCalibrateMode: false }, "esc");
        if (store.state.vectorCalibrateMode) store.set({ vectorCalibrateMode: false }, "esc");
        return;
      }
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "1") this.switchView("map");
      else if (e.key === "2") this.switchView("scene");
      else if (e.key === "3") this.switchView("indoor");
      else if ((e.key === "r" || e.key === "R") && store.state.activeView === "scene") { e.preventDefault(); this.customSceneArt?.open?.(); }
    });
  }
  openCottageAuthorization() {
    void import("./linkage-diagnostics.js?v=1.1.1").then((m) => m.openCottageAuthAction(this, store));
  }

  syncCompanionLinkageNow() {
    return import("./linkage-diagnostics.js?v=1.1.1").then((m) => m.syncCompanionLinkageAction(this, store, apiClient));
  }

  async openStandalonePage() {
    const target = store.target;
    const { computeReachableStandaloneUrl, openStandaloneFullscreen, showStandaloneAddress, canUseNativeFullscreen } =
      await import("./standalone-fullscreen.js?v=1.1.1");
    if (target !== store.target) return;
    const url = computeReachableStandaloneUrl({
      scope: target.scope,
      standaloneEnabled: store.state.standalone_enabled !== false && (!apiClient.isDashboardHost || store.state.standalone_available === true),
      tunnelUrl: store.state.tunnel?.public_url || "",
      standalonePort: Number(store.state.standalone_port ?? store.state.config?.standalone_port) || 18768,
      isDashboardHost: apiClient.isDashboardHost,
    });
    return openStandaloneFullscreen({
      url, apiClient,
      onTheaterFullscreen: () => {
        if (target !== store.target || document.fullscreenElement || !canUseNativeFullscreen()) return;
        document.documentElement.requestFullscreen().catch(() => {});
      },
      onShowPopover: address => {
        if (target !== store.target) return;
        showStandaloneAddress(address, target);
      },
      onToast: (message, type) => { if (target === store.target) this.ui.toast(message, type); },
    });
  }
}

const app = new MapCompanionApp();
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", () => app.boot());
} else {
  app.boot();
}
