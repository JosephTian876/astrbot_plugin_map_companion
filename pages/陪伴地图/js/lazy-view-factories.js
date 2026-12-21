/**
 * 陪伴地图 · 延迟视图工厂 (lazy-view-factories.js)
 * 将室内/手绘/此刻场景三大视图引擎的回调装配逻辑移出首屏 boot-shell。
 */

import { store } from "./state-store.js";

export async function createIndoorRenderer(app) {
  const { IndoorSvgRenderer } = await import("./indoor-svg-renderer.js?v=1.2.0");
  return new IndoorSvgRenderer(document.getElementById("indoor-renderer-root"), {
    onInspectRoom: (roomId) => app.inspectIndoorRoom(roomId),
    onInviteToRoom: (roomId, space) => app.inviteToIndoorRoom(roomId, space),
    onSwitchSpace: (spaceId) => {
      store.set({ activeIndoorSpaceId: spaceId, activeIndoorFloorId: null, inspectedRoomId: null }, "indoor_space");
      app.hydrateWorldBackdrops?.();
    },
    onSwitchFloor: (floorId, roomId = null) => {
      store.set({ activeIndoorFloorId: floorId || null, inspectedRoomId: roomId || null }, "indoor_floor");
    },
    onToggleIndoorStudio: (forced = null) => {
      const next = forced === null ? !store.state.indoorStudioOpen : Boolean(forced);
      store.set({ indoorStudioOpen: next }, "toggle_indoor_studio");
    },
    onToast: (message, tone) => app.ui.toast(message, tone),
    onSaveIndoorDraft: (payload, draft, ticket) => {
      const target = store.target;
      return app.ensureWorldStudio().then(() => app.saveIndoorDraft(payload, draft, ticket, target));
    },
    onAiRemodelIndoor: async (instruction, spaceId) => {
      const target = store.target;
      await app.ensureWorldStudio();
      if (target === store.target) return app.aiRemodelIndoor(instruction, spaceId);
    },
    onGotoCompanionSpace: (spaceId) => {
      if (spaceId) {
        store.set({ activeIndoorSpaceId: spaceId, activeIndoorFloorId: null, inspectedRoomId: null }, "indoor_goto_companion");
        app.hydrateWorldBackdrops?.();
      } else {
        app.exitIndoorView();
      }
    },
    onExitIndoor: () => app.exitIndoorView(),
    onRoomAction: (action, roomId, space) => app.performPresenceAction(action, space?.place_id, roomId),
    onFurnitureWhisper: (meta) => {
      if (meta?.whisper) app.ui.toast(`「${meta.label}」${meta.whisper}`, "info", 4200);
    },
    onInspectFurniture: (space, room, item) => {
      app.refreshSceneMemories({
        placeId: space.place_id, spaceId: space.space_id, roomId: room.room_id,
        furnitureId: item.item_id, furniture: item.label || item.type || "", limit: 6,
      });
    },
    onOpenScene: () => app.switchView("scene"),
    onChangeBackdropMode: (target, mode, space) => app.ensureWorldStudio().then(() => app.changeBackdropMode?.(target, mode, space)),
    onOpenArtStudio: (target, space, opts) => app.artStudio?.open(target, space, opts),
    onUploadBackdrop: (target, file, space) => app.ensureWorldStudio().then(() => app.uploadBackdropFile?.(target, file, space)),
    onToggleCalibrate: (target, forced) => app.ensureWorldStudio().then(() => app.toggleAnchorCalibrate?.(target, forced)),
    onSaveRoomAnchors: (space, anchors) => app.ensureWorldStudio().then(() => app.saveIndoorRoomAnchors?.(space, anchors)),
  });
}

export async function createCustomCanvas(app) {
  await app.ensureViewDom("custom");
  const { CustomWorldCanvas } = await import("./custom-world-canvas.js?v=1.2.0");
  return new CustomWorldCanvas(
    document.getElementById("custom-world-svg"),
    document.getElementById("custom-edit-banner"),
    {
      onSelectPlace: (place) => app.selectPlace(place),
      onEnterIndoor: (place) => app.enterIndoorForPlace(place),
      onOpenPhoto: (pin) => app.ui.openPhotoLightbox(pin),
      onMovePlace: (place, cx, cy) => app.saveMovedPlace(place, cx, cy),
      onCalibratePlaceAnchor: (place, cx, cy) => app.saveMovedPlace(place, cx, cy),
      onConnectPlace: (place) => app.handleConnectPlaceClick(place),
      onSaveWorldEditor: () => app.ensureWorldStudio().then(() => app.saveVirtualWorldDraft?.()),
      onCancelWorldEditor: () => app.toggleVirtualWorldEditor?.(false),
    }, {
      bar: document.getElementById("virtual-world-draft-bar"),
      pin: document.getElementById("virtual-world-pin-popover"),
      zoom: document.getElementById("custom-zoom-pct"),
    }
  );
}

export async function createVnStage(app) {
  await app.ensureViewDom("scene");
  const { VnSceneStage } = await import("./vn-scene-stage.js?v=1.2.0");
  const stage = new VnSceneStage(
    {
      stage: document.getElementById("scene-stage"),
      backdrop: document.getElementById("scene-backdrop"),
      weatherCanvas: document.getElementById("scene-weather-canvas"),
      placeName: document.getElementById("scene-place-name"),
      placeMeta: document.getElementById("scene-place-meta"),
      btnSceneIndoor: document.getElementById("btn-scene-indoor"),
      btnGenerateArt: document.getElementById("btn-scene-generate-art"),
      btnCustomArtTrigger: document.getElementById("btn-scene-custom-art-trigger"),
      charLayer: document.getElementById("scene-character-layer"),
      speakerAvatar: document.getElementById("vn-speaker-avatar"),
      speakerName: document.getElementById("vn-speaker-name"),
      moodPill: document.getElementById("vn-mood-pill"),
      presenceStatus: document.getElementById("vn-presence-status"),
      presenceCta: document.getElementById("btn-vn-presence-cta"),
      btnSceneSync: document.getElementById("btn-scene-sync-qq"),
      chatBindBadge: document.getElementById("vn-chat-bind-badge"),
      speechText: document.getElementById("vn-speech-text"),
      drawer: document.getElementById("scene-drawer"),
      drawerTitle: document.getElementById("scene-drawer-title"),
      drawerBody: document.getElementById("scene-drawer-body"),
      btnToggleDrawer: document.getElementById("btn-toggle-scene-drawer"),
    },
    {
      onOpenPhoto: (pin) => app.ui.openPhotoLightbox(pin),
      onOpenAddPhoto: (pid) => app.ui.openAddPhotoModal(pid),
      onOpenAddMemory: (pid) => app.ui.openAddMemoryModal(pid),
      onSyncCompanionPhotos: async (placeId) => {
        const target = store.target;
        try {
          const mod = await import("./place-records.js?v=1.2.0");
          if (target === store.target) await mod.syncCompanionPhotos(app, target, placeId);
        } catch (error) {
          if (target === store.target) app.ui.toast(error.message || "同步失败，请稍后重试。", "risk");
        }
      },
      onGenerateSceneArt: (opts) => app.generateSceneArt(opts),
      onOpenCustomSceneArt: (opts) => app.customSceneArt?.open?.(opts),
      onOpenMemoryDetail: (mem) => app.memoryModal?.open?.(mem),
    }
  );
  stage.render(store.state);
  stage.startWeatherLoop();
  return stage;
}
