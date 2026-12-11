/**
 * 陪伴地图 · 应用总控入口 (v2.5 · Vanilla ES Module · 零构建零 CDN)
 * 组装 apiClient、store、MapEngineManager、IndoorSvgRenderer、CustomWorldCanvas、VnSceneStage、UiPanels 及 v2.5 模块化面板。
 */

import { apiClient } from "./api-client.js";
import { store, resolveUserFocusLatLng } from "./state-store.js";
import { UiPanels } from "./ui-panels.js";
import { setupAdaptiveRealtimeSync, routeSseEventToApp } from "./sse-sync-client.js";
import { attachRenderTierLifecycle } from "./render-tier-manager.js";
import { hydratePhotoPins } from "./photo-pin-hydrator.js";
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
      onQueueNextStop: (placeId, opts) => this.queueNextStop?.(placeId, opts),
      onRespondArrivalPrompt: (action, nextId) => this.respondArrivalPrompt?.(action, nextId),
      onEnterIndoor: (place) => this.enterIndoorForPlace(place),
      onFocusPlaceId: (pid) => this.focusPlaceById(pid),
      onOpenTimelinePostcard: (entry) => {
        if (entry?.place_id) this.focusPlaceById(entry.place_id);
        void this.travelAlbum?.openJourneyPostcard?.({
          place_id: entry?.place_id || "",
          place_name: entry?.place_name || "",
          caption: entry?.slice_text || entry?.summary || "",
          created_at: entry?.arrived_at || "",
          transit_mode: entry?.mode || "walk",
        });
      },
      onHoverRoute: (pid) => this.mapEngine?.setHoveredRouteKey?.(pid),
      onOpenMemoryDetail: (mem) => this.memoryModal?.open?.(mem),
      onSyncModelSettings: (st) => this.modelSettings?.syncFromState?.(st),
      onManageWishlist: (place, action) => this.manageWishlist(place, action),
      onOpenQuickChat: (ctx) => this.mobileUx?.bridge?.openQuickChat?.(ctx) || false,
      onOpenExternalNavigation: (place) => this.mobileUx?.bridge?.openExternalNavigation?.(place),
    });

    this.ui._photoPinAppRef = this; this.mobileUx = null; this._mobileUxPromise = null;
    this.ecosystemBridge = new EcosystemBridgeController(this, { store, apiClient });
    attachLazyControllers(this);
    attachRenderTierLifecycle(this, store, apiClient);
  }

  _ensureMobileUx() {
    if (this.mobileUx) return Promise.resolve(this.mobileUx);
    if (!this._mobileUxPromise) {
      this._mobileUxPromise = import("./mobile-ux-controller.js?v=1.0.0").then((m) => {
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
    apiClient.onHostContext(() => store.reapplyTheme());

    store.subscribe((state, reason, _prev, changedKeys) => {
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

    let renderBootPromise = null;
    let bootData = null;
    try {
      const data = await apiClient.bootstrap({ scope: store.state.scope });
      bootData = data;
      store.applyBootstrap(data);
      // 先解析三档渲染模式再启动地图引擎：text 模式完全跳过 MapLibre 与 map-engine-manager 加载！
      renderBootPromise = this.resolveAndInitRenderTier(data);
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
        ...(avRes || {}),
        ...(brRes || {}),
        ...(scRes || {}),
        ...(uavRes || {}),
        ...(bdRes && typeof bdRes === "object" ? bdRes : {}),
        ...(pinRes?.photo_pins ? { photo_pins: pinRes.photo_pins } : {}),
      };
      store.applyBootHydration(bootBundle, "boot_hydration");
      this.artJobTracker.hydrateFromBootstrap(data?.art_jobs || []);
    } catch (err) {
      console.error("[MapCompanion] bootstrap failed:", err);
      if (store.state.avatarState === "loading") store.set({ avatarState: "default" }, "avatar_fallback");
      this.ui.toast(`连接后端服务失败：${err.message || "请检查服务状态"}`, "risk", 5000);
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
    this._setupRealtimeSync();
    // 延迟背景挂载非首屏辅助模块（新手引导 / 欢迎浮卡），零阻塞首屏渲染
    const scheduleIdle = typeof window !== "undefined" && typeof window.requestIdleCallback === "function"
      ? (fn) => window.requestIdleCallback(fn, { timeout: 600 })
      : (fn) => setTimeout(fn, 250);
    scheduleIdle(() => {
      if (!store.isHintDismissed("world_welcome_card") && !store.state.world?.custom_origin) {
        this.ensureWorldWelcome().catch(() => {});
      }
      // 始终于首屏后静默水合今日行程、真实记忆胶囊与性能调优（引导已完成时 tour.maybeAutoStart 内部自动跳过）
      this.ensureCinemaControllers().then(() => this.hydrateV241OnBoot?.(bootData)).catch(() => {});
      if (store.state.scope !== "group") this.ensureCoCreateStudio().catch(() => {});
    });
  }

  async _hydrateAvatar(force = false, { commit = true } = {}) {
    const av = store.state.avatar, isHost = apiClient.isDashboardHost;
    const done = (payload) => {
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
      const data = await apiClient.getAvatarData({ role_id: store.state.world?.role_id });
      if (data) return done(data);
    } catch (_) {
      if (store.state.avatarState === "loading") {
        if (!commit) return { avatarState: "default" };
        store.set({ avatarState: "default" }, "avatar_fallback");
      }
    }
    return null;
  }

  async _hydrateBrandIcon(force = false, { commit = true } = {}) {
    const info = store.state.brand_icon, isHost = apiClient.isDashboardHost;
    const done = (payload) => {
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
    const done = (payload) => {
      if (!commit) return { scene_art: payload };
      store.applySceneArt(payload, { isDashboardHost: isHost });
      return null;
    };
    if (!art || !art.has_art) {
      if (store.state.resolvedSceneArtSrc) return done(null);
      return null;
    }
    if (!isHost) return done(art);
    if ((!force && art.data_url && store.state.resolvedSceneArtSrc) || !art.cache_key) return null;
    try {
      const res = await apiClient.getSceneArtData(art.cache_key);
      if (res) return done(res);
    } catch (_) {}
    return null;
  }

  _setupRealtimeSync() {
    apiClient.onWsEvent((msg) => {
      if (!msg || !msg.type) return;
      if (msg.type === "user_device_update" && store.state.scope === "group") return;
      if (
        msg.type === "presence_tick" ||
        msg.type === "scene_update" ||
        msg.type === "user_device_update"
      ) {
        store.applyLivePatch(msg.data, msg.type);
      } else if (msg.type === "backdrop_update" && msg.data) {
        store.applyLivePatch(msg.data, "backdrop_update");
        this.hydrateWorldBackdrops();
      } else if (msg.type === "art_job_update" && msg.data?.job) {
        this.artJobTracker.handleWsJobEvent(msg.data.job);
      } else if (msg.type === "quota_update" && msg.data) {
        store.set({ quota: { ...store.state.quota, ...msg.data } }, "quota");
      } else if (msg.type === "photo_pinned" && msg.data) {
        this._mergePhotoPins([msg.data]);
      } else if (msg.type === "wishlist_updated" && msg.data && store.state.scope !== "group") {
        store.applyLivePatch({ wishlist: msg.data.wishlist || [], ...(Array.isArray(msg.data.places) ? { places: msg.data.places } : {}) }, "wishlist_updated");
      } else if (msg.type === "memory_added" && msg.data) {
        const prev = store.state.place_memories || [];
        if (!prev.some((m) => m.memory_id === msg.data.memory_id)) {
          store.set({ place_memories: [msg.data, ...prev] }, "memory_added");
        }
      } else if (
        msg.type === "room_cobuild_delta" ||
        msg.type === "room_proposal_created" ||
        msg.type === "room_proposal_decided" ||
        msg.type === "indoor_layout_updated" ||
        msg.type === "world_updated" ||
        msg.type === "itinerary_updated" ||
        msg.type === "room_sync_updated" ||
        msg.type === "ui_prefs_updated" ||
        String(msg.type).startsWith("cocreate_")
      ) {
        routeSseEventToApp(this, store, msg);
      }
    });

    apiClient.connectWs();
    setupAdaptiveRealtimeSync(this, store, apiClient);

    this._pollTimer = setInterval(async () => {
      if (document.hidden) return;
      // WS 或 SSE 在线时服务端实时推送紧凑 presence_tick / scene_update 增量，停止 6.5s 全量 /state 轮询
      if (apiClient.isWsConnected || this.sseClient?.connected) return;
      try {
        const prevEtag = store.state.avatar?.etag || "";
        const prevBrandEtag = store.state.brand_icon?.etag || "";
        const prevUserAvEtag = store.state.user_avatar?.etag || "";
        const snap = await apiClient.getState({
          role_id: store.state.world?.role_id,
          world_id: store.state.world?.world_id,
          scope: store.state.scope,
        });
        store.applyLivePatch(snap, "poll");
        if ((snap?.avatar?.etag || "") !== prevEtag) await this._hydrateAvatar(true);
        if ((snap?.brand_icon?.etag || "") !== prevBrandEtag) await this._hydrateBrandIcon(true);
        if (store.state.scope !== "group" && (snap?.user_avatar?.etag || "") !== prevUserAvEtag) await this.userAvatar.refresh(true);
      } catch (_) {
        /* 静默等待下次心跳 */
      }
    }, 6500);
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
    if (view !== "indoor" && store.state.activeView === "indoor") {
      this.indoorStudio?.onViewLeave?.();
    }
    store.set({ activeView: view }, "view_switch");
    if (view === "map") {
      if (this.isTextRenderTier?.()) this.textCompanionPanel?.syncState?.(store.state);
      else if (store.state.mapSubView === "custom") this.ensureCustomCanvas().then((c) => c.render(store.state));
      else requestAnimationFrame(() => this.mapEngine?.resize?.());
    } else if (view === "scene") {
      this.ensureVnStage().then((st) => st.render(store.state));
      this.ensureSceneGallery();
      this._refreshSceneSnapshot();
      this.refreshSceneMemories?.({ placeId: store.state.scene_snapshot?.place_id, limit: 8 });
    } else if (view === "indoor") {
      Promise.all([this.ensureIndoorRenderer(), this.ensureIndoorStudio()]).then(([r, s]) => {
        r.render(store.state);
        s.syncState(store.state, "view_switch", { renderFloorplan: false });
      });
    }
  }

  async _refreshSceneSnapshot() {
    try {
      const data = await apiClient.getScene({
        role_id: store.state.world?.role_id,
        place_id: store.state.scene_snapshot?.place_id,
        scope: store.state.scope,
      });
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
    if (!roomId) return;
    const roomName = space?.rooms?.find((r) => r.room_id === roomId)?.name || roomId;
    try {
      const res = await apiClient.presenceAction({
        role_id: store.state.world?.role_id,
        action: "enter_room",
        place_id: space?.place_id,
        room_id: roomId,
      });
      store.applyLivePatch(res, "enter_room");
      store.set({ selectedRoomId: roomId, inspectedRoomId: roomId }, "enter_room");
      if (res?.auto_scene_art?.job?.job_id) this.artJobTracker?.trackJob(res.auto_scene_art.job);
      this.ui.toast(`已邀她慢慢走到「${roomName}」`);
    } catch (err) {
      this.ui.toast(err.message || "移动房间失败", "risk");
    }
  }

  async performPresenceAction(action, placeId = null, roomId = null, mood = null, extra = null) {
    try {
      const res = await apiClient.presenceAction({
        role_id: store.state.world?.role_id,
        action,
        place_id: placeId || store.state.scene_snapshot?.place_id,
        room_id: roomId || store.state.selectedRoomId || undefined,
        mood: mood || undefined,
        ...(extra && typeof extra === "object" ? extra : {}),
      });
      store.applyLivePatch(res, `presence_${action}`);
      if (res?.auto_scene_art?.job?.job_id) this.artJobTracker?.trackJob(res.auto_scene_art.job);
      if (action === "join") this.ui.toast("你轻轻走过去，现在正陪在她身边");
      else if (action === "observe") this.ui.toast("已切换为安静旁观模式");
      else if (action === "set_mood" && mood === "auto") this.ui.toast("已恢复跟随陪伴实时心情");
      else if (action === "set_mood" && mood) this.ui.toast(`已切换神态：${res?.scene_snapshot?.mood_label || extra?.mood_label || mood}`);
    } catch (err) {
      this.ui.toast(err.message || "状态切换失败", "risk");
    }
  }

  async startTravel(toPlaceId, mode = null, opts = {}) {
    if (!toPlaceId) return;
    try {
      const res = await apiClient.startTravel({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        to_place_id: toPlaceId,
        mode: mode || undefined,
        ...(opts?.journeyDays ? { journey_days: opts.journeyDays } : {}),
      });
      store.applyLivePatch(res, "travel_start");
      const target = store.getPlaceById(toPlaceId);
      this.ui.toast(`已出发前往「${target?.name || toPlaceId}」`);
      if (!this.isTextRenderTier?.() && target && Number.isFinite(target.lat) && store.state.activeView === "map" && store.state.mapSubView === "world") {
        this.mapEngine?.flyTo?.(target.lat, target.lng, 14.0);
      }
    } catch (err) {
      this.ui.toast(err.message || "出发失败", "risk");
    }
  }

  async manageWishlist(placeOrItem, action = "toggle") {
    if (!placeOrItem || store.state.scope === "group") return null;
    try {
      const res = await apiClient.manageWishlist({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        action,
        place_id: placeOrItem.place_id || "",
        name: placeOrItem.name || "",
        city: placeOrItem.city || "",
        region_name: placeOrItem.region_name || placeOrItem.region || "",
        lat: Number.isFinite(Number(placeOrItem.lat)) ? Number(placeOrItem.lat) : undefined,
        lng: Number.isFinite(Number(placeOrItem.lng)) ? Number(placeOrItem.lng) : undefined,
        note: placeOrItem.note || "",
      });
      if (res?.ok) {
        store.applyLivePatch({
          ...(Array.isArray(res.items) ? { wishlist: res.items } : {}),
          ...(Array.isArray(res.places) ? { places: res.places } : {}),
        }, "wishlist_updated");
        if (res.message) this.ui.toast(res.message);
      } else if (res?.message) {
        this.ui.toast(res.message, "warn");
      }
      return res;
    } catch (err) {
      this.ui.toast(err.message || "更新愿望清单失败", "risk");
      return null;
    }
  }

  async accompanyDeparture(etaState = null) {
    if (store.state.scope === "group") return;
    await this.performPresenceAction("join");
    const targetId = String(etaState?.toPlaceId || store.state.selectedPlaceId || "").trim();
    const curId = store.state.scene_snapshot?.place_id;
    const isCommuting = store.state.scene_snapshot?.status === "commuting";
    if (!isCommuting && targetId && targetId !== curId && store.getPlaceById(targetId)) {
      await this.startTravel(targetId);
    } else {
      this.ui.toast(`已邀请 ${store.state.scene_snapshot?.role_name || "TA"} 陪你一同出发`);
    }
  }

  _syncSynergyHud(state) {
    if (typeof document === "undefined") return;
    if (!this._synergyHudModPromise) {
      this._synergyHudModPromise = import("./map-synergy-hud.js?v=1.0.0").catch(() => {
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
    if (store.state.sceneArtGenerating || this.artJobTracker?.hasActiveSceneJob?.()) return false;
    store.set({ sceneArtGenerating: true }, "scene_art_loading");
    try {
      await this.ensureCustomSceneArt();
      const buildPayload = this._buildSceneArtRequestPayload;
      const req = typeof buildPayload === "function"
        ? buildPayload(opts, store.state, document.getElementById("scene-stage"), apiClient.isDashboardHost)
        : { role_id: store.state.world?.role_id, place_id: opts.placeId || store.state.scene_snapshot?.place_id, force: Boolean(opts.force) };
      const res = await apiClient.generateSceneArt(req);
      if (res?.async && res?.job) {
        this.artJobTracker.trackJob(res.job);
        if (!silentFail) this.ui.toast(res.message || "已转入后台绘制，切换插件或刷新页面也不会丢失结果");
        return true;
      }
      const artPayload = res?.scene_art || res;
      if (res?.ok && artPayload?.has_art) {
        store.applySceneArt(artPayload, { isDashboardHost: apiClient.isDashboardHost });
        if (res.pin) this._mergePhotoPins([res.pin]);
        if (res.curated_nsfw_warning && !silentFail) this.customSceneArt?.showActionableWarning?.(res);
        this.travelAlbum?.loadEntries?.({ silent: true });
        this.ui.toast(res.message || (res.cached ? "已加载此刻实景画作" : "此刻实景画作已绘制完成！"));
        return true;
      }
      if (!silentFail && (res?.llm_refine_status === "refused" || res?.llm_refine_status === "failed" || res?.curated_nsfw_warning)) {
        this.customSceneArt?.showActionableWarning?.(res);
      }
      if (!silentFail) this.ui.toast(res?.llm_refine_warning || res?.message || "未检测到可用生图服务，可在陪伴插件配置生图或上传本地照片。", "warn", 4800);
      return false;
    } catch (err) {
      if (!silentFail) this.ui.toast(err.message || "调用生图绘制场景失败", "risk");
      return false;
    } finally {
      if (!this.artJobTracker?.hasActiveSceneJob?.()) store.set({ sceneArtGenerating: false }, "scene_art_done");
    }
  }

  async syncSceneToChat() {
    try {
      const res = await apiClient.syncSceneToChat({
        role_id: store.state.world?.role_id,
        place_id: store.state.scene_snapshot?.place_id,
      });
      if (res?.private_chat_binding) {
        store.set({ private_chat_binding: res.private_chat_binding }, "chat_binding");
      }
      this.ui.toast(res?.message || "已同步此刻场景至私聊会话上下文");
    } catch (err) {
      this.ui.toast(err.message || "同步到私聊会话失败", "risk");
    }
  }

  async syncSceneToQq() {
    return this.syncSceneToChat();
  }

  async updateSettingsPartial(partial, { reloadEngine = false, silent = false, backgroundReload = false, suppressErrorToast = false } = {}) {
    try {
      const res = await apiClient.updateSettings(partial);
      store.applyLivePatch(res, "settings_update");
      const applySideEffects = async () => {
        if ("character_avatar_mode" in partial || "character_avatar_url" in partial || res?.avatar) {
          await this._hydrateAvatar(true);
        }
        const hasStylePatch = "default_map_style" in partial;
        const style = hasStylePatch ? String(partial.default_map_style || "3d_buildings").trim().toLowerCase() : "";
        const needTierReload = Boolean(reloadEngine && (partial.map_engine_tier || "proxy_url" in partial));
        if (hasStylePatch && style === "vector") {
          this.switchMapSubView("custom");
        } else if (needTierReload) {
          if (hasStylePatch && this.mapEngine) {
            const mapped = this.mapEngine.constructor?.mapStyleConfigToLayerMode?.(style) || (style === "3d_buildings" ? "vector3d" : style);
            this.mapEngine.currentLayerMode = mapped;
            store.set({ activeView: "map", mapSubView: "world", mapLayerMode: mapped }, "map_layer");
          }
          const tier = partial.map_engine_tier || store.state.config?.map_engine_tier || "auto";
          await this.mapEngine.switchTier(tier, { silent: false });
        } else if (hasStylePatch) {
          await this.selectMapLayer(style);
        }
      };
      if (backgroundReload) {
        applySideEffects().catch((err) => console.warn("[MapCompanion] background settings reload failed:", err));
      } else {
        await applySideEffects();
      }
      if (!silent) this.ui.toast("设置已保存并应用");
      return true;
    } catch (err) {
      if (!suppressErrorToast) this.ui.toast(err.message || "设置保存失败", "risk");
      return false;
    }
  }

  async saveMovedPlace(place, posOrCanvasX, maybeCanvasY) {
    if (!place?.place_id) return;
    const isGeo = posOrCanvasX && typeof posOrCanvasX === "object";
    const patch = isGeo
      ? { lat: Number(Number(posOrCanvasX.lat).toFixed(6)), lng: Number(Number(posOrCanvasX.lng).toFixed(6)) }
      : { canvas_x: Number(Number(posOrCanvasX).toFixed(4)), canvas_y: Number(Number(maybeCanvasY).toFixed(4)) };
    try {
      const res = await apiClient.upsertPlace({ role_id: store.state.world?.role_id, world_id: store.state.world?.world_id, scope: store.state.scope, place: { ...place, ...patch } });
      if (res?.place) {
        const nextPlaces = Array.isArray(res.places) ? res.places : (store.state.places || []).map((p) => (p.place_id === res.place.place_id ? res.place : p));
        store.set({ places: nextPlaces, ...(Array.isArray(res.edges) ? { edges: res.edges } : {}), ...(res.presence ? { presence: res.presence } : {}), ...(res.scene_snapshot ? { scene_snapshot: res.scene_snapshot } : {}) }, "place_moved");
        this.ui.toast(`已保存「${res.place.name}」新坐标`);
      }
    } catch (err) {
      this.ui.toast(err.message || "保存节点坐标失败", "risk");
    }
  }

  async handleConnectPlaceClick(place) {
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
        world_id: store.state.world?.world_id,
        from_place_id: fromId,
        to_place_id: place.place_id,
        mode: "walk",
        duration_min: 10,
      });
      const edges = [...(store.state.edges || [])];
      if (res?.edge) edges.push(res.edge);
      store.set({ edges, connectingFromPlaceId: null }, "edge_created");
      this.ui.toast(`已连通新路线 → ${place.name}`);
    } catch (err) {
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
    document.getElementById("workshop-world-select")?.addEventListener("change", async (e) => {
      const val = e.target.value || "";
      const [kind, id] = val.split(":");
      if (!id) return;
      try {
        const payload =
          kind === "preset"
            ? { preset_id: id, role_id: store.state.world?.role_id }
            : { world_id: id, role_id: store.state.world?.role_id };
        const res = await apiClient.switchWorld(payload);
        if (res?.bootstrap) {
          store.applyBootstrap(res.bootstrap);
        } else {
          const fresh = await apiClient.bootstrap({ world_id: id, scope: store.state.scope });
          store.applyBootstrap(fresh);
        }
        await this._hydrateSceneArt(true);
        this.ui.toast(`已切换至「${store.state.world?.name || id}」`);
      } catch (err) {
        this.ui.toast(err.message || "切换世界失败", "risk");
      }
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

    // 地标搜索
    document.getElementById("poi-search-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = document.getElementById("poi-search-input")?.value?.trim() || "";
      if (!q) return;
      try {
        const res = await apiClient.searchPoi({
          q,
          world_id: store.state.world?.world_id,
          lat: store.state.scene_snapshot?.latitude,
          lng: store.state.scene_snapshot?.longitude,
        });
        this.ui.renderPoiResults(res?.results || []);
      } catch (err) {
        this.ui.toast(err.message || "地点检索失败", "risk");
      }
    });

    // 工坊地点增删改
    document.getElementById("btn-reset-place-form")?.addEventListener("click", () => this.ui.fillPlaceForm(null));
    document.getElementById("workshop-place-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const isCustom = store.state.world?.mode === "custom";
      const existingId = document.getElementById("place-form-id").value.trim();
      const name = document.getElementById("place-form-name").value.trim();
      const city = document.getElementById("place-form-city").value.trim();
      const kind = document.getElementById("place-form-kind").value;
      const v1 = parseFloat(document.getElementById("place-form-lat").value);
      const v2 = parseFloat(document.getElementById("place-form-lng").value);
      const summary = document.getElementById("place-form-summary").value.trim();
      if (!name) return;

      const placePayload = {
        ...(existingId ? { place_id: existingId } : {}),
        name,
        city,
        region_name: city,
        kind,
        summary,
        ...(isCustom
          ? {
              canvas_x: Number.isFinite(v1) ? v1 : 0.5,
              canvas_y: Number.isFinite(v2) ? v2 : 0.5,
            }
          : {
              lat: Number.isFinite(v1) ? v1 : (store.state.scene_snapshot?.latitude ?? store.state.places?.[0]?.lat ?? this.mapEngine?.mlMap?.getCenter?.()?.lat ?? 0),
              lng: Number.isFinite(v2) ? v2 : (store.state.scene_snapshot?.longitude ?? store.state.places?.[0]?.lng ?? this.mapEngine?.mlMap?.getCenter?.()?.lng ?? 0),
            }),
      };

      try {
        const res = await apiClient.upsertPlace({
          world_id: store.state.world?.world_id,
          place: placePayload,
        });
        if (res?.place) {
          const exists = (store.state.places || []).some((p) => p.place_id === res.place.place_id);
          const nextPlaces = Array.isArray(res.places)
            ? res.places
            : exists
            ? store.state.places.map((p) => (p.place_id === res.place.place_id ? res.place : p))
            : [...(store.state.places || []), res.place];
          store.set(
            {
              places: nextPlaces,
              ...(Array.isArray(res.edges) ? { edges: res.edges } : {}),
              ...(res.presence ? { presence: res.presence } : {}),
              ...(res.scene_snapshot ? { scene_snapshot: res.scene_snapshot } : {}),
            },
            "place_upserted"
          );
          this.ui.fillPlaceForm(null);
          this.ui.toast(`已保存地点「${res.place.name}」`);
        }
      } catch (err) {
        this.ui.toast(err.message || "保存地点失败", "risk");
      }
    });

    document.getElementById("btn-delete-place")?.addEventListener("click", async () => {
      const pid = document.getElementById("place-form-id").value.trim();
      if (!pid) return;
      try {
        await apiClient.deletePlace({
          world_id: store.state.world?.world_id,
          place_id: pid,
        });
        store.set(
          {
            places: (store.state.places || []).filter((p) => p.place_id !== pid),
            selectedPlaceId: store.state.selectedPlaceId === pid ? null : store.state.selectedPlaceId,
          },
          "place_deleted"
        );
        this.ui.fillPlaceForm(null);
        this.ui.toast("已删除该地点");
      } catch (err) {
        this.ui.toast(err.message || "删除地点失败", "risk");
      }
    });

    // 对话建世界模态窗
    document.getElementById("btn-open-ai-builder")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      this.ui.openModal("modal-ai-builder");
    });
    document.getElementById("ai-builder-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = document.getElementById("btn-submit-ai-builder");
      const prompt = document.getElementById("ai-builder-prompt").value.trim();
      const mode = document.getElementById("ai-builder-mode").value;
      const theme_id = document.getElementById("ai-builder-theme").value;
      if (!prompt) return;
      btn.disabled = true;
      btn.textContent = "正在构建世界…";
      try {
        const res = await apiClient.buildWorldFromPrompt({
          prompt,
          mode,
          theme_id,
          role_id: store.state.world?.role_id,
        });
        const newWorldId = res?.world?.world_id;
        const fresh = await apiClient.bootstrap({
          world_id: newWorldId,
          role_id: store.state.world?.role_id,
          scope: store.state.scope,
        });
        store.applyBootstrap(fresh);
        this.ui.closeModal("modal-ai-builder");
        this.ui.toast(res?.summary || `新世界「${res?.world?.name || ""}」已就绪！`);
      } catch (err) {
        this.ui.toast(err.message || "创建世界失败", "risk");
      } finally {
        btn.disabled = false;
        btn.textContent = "生成并进入世界";
      }
    });

    // 360px 移动端预览
    document.getElementById("btn-open-preview-gate")?.addEventListener("click", () => {
      store.set({ workshopOpen: false }, "workshop_toggle");
      this.ui.openPreviewGateModal();
    });

    // .worldpack.zip 导出 & 导入
    document.getElementById("btn-export-worldpack")?.addEventListener("click", async () => {
      try {
        const res = await apiClient.exportWorldpack({
          world_id: store.state.world?.world_id,
          format: "base64",
        });
        if (res?.base64) {
          const { downloadBase64File } = await this.ensureSettingsMedia();
          downloadBase64File(res.base64, res.filename);
          this.ui.toast(`已导出 ${res.filename}`);
        }
      } catch (err) {
        this.ui.toast(err.message || "导出世界包失败", "risk");
      }
    });

    document.getElementById("input-import-worldpack")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (!file) return;
      try {
        const buf = await file.arrayBuffer();
        const { arrayBufferToBase64 } = await this.ensureSettingsMedia();
        const base64 = arrayBufferToBase64(buf);
        const res = await apiClient.importWorldpack({
          base64,
          filename: file.name,
          role_id: store.state.world?.role_id,
        });
        const fresh = await apiClient.bootstrap({
          world_id: res?.world?.world_id,
          scope: store.state.scope,
        });
        store.applyBootstrap(fresh);
        store.set({ workshopOpen: false }, "workshop_toggle");
        this.ui.toast(`已导入世界包「${res?.world?.name || file.name}」`);
      } catch (err) {
        this.ui.toast(err.message || "导入世界包失败", "risk");
      }
    });

    // 全局快捷键：1=3D地图，2=此刻场景，3=室内空间，Esc 关闭弹窗与抽屉（带 IME 80ms 守卫）
    window.addEventListener("keydown", (e) => {
      if (isImeEventGuarded(e)) return;
      const tag = document.activeElement?.tagName;
      const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if (e.key === "Escape") {
        if (this.globalSearch?.isOpen) { this.globalSearch.close(); return; }
        if (this.customSceneArt?.isOpen) { this.customSceneArt.close(); return; }
        if (this.photoWall?.isOpen) { this.photoWall.close(); return; }
        if (this.cocreateStudio?.isOpen) { this.cocreateStudio.close(); return; }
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
  async openStandalonePage() {
    const { computeReachableStandaloneUrl, openStandaloneFullscreen } = await import("./standalone-fullscreen.js?v=1.0.0");
    const url = computeReachableStandaloneUrl({
      tunnelUrl: store.state.tunnel?.public_url || "",
      standalonePort: Number(store.state.standalone_port ?? store.state.config?.standalone_port) || 18768,
      isDashboardHost: apiClient.isDashboardHost,
    });
    return openStandaloneFullscreen({
      url,
      apiClient,
      onTheaterFullscreen: (flag) => {
        document.body?.classList?.toggle("mc-globe-expanded", Boolean(flag));
        document.body?.classList?.toggle("mc-theater-fullscreen", Boolean(flag));
      },
      onShowPopover: () => this.ui.toast(`独立全屏地址：${url}`, "info", 5000),
      onToast: (m, t) => this.ui.toast(m, t),
    });
  }
}

const app = new MapCompanionApp();
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", () => app.boot());
} else {
  app.boot();
}
