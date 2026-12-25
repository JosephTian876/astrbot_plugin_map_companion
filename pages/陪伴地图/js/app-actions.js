/**
 * 陪伴地图 · 延迟加载交互动作集 (app-actions.js)
 * 将用户点击/触发型动作从 boot-shell 拆出，保证首屏 <= 60 KB gzipped。
 */

import { apiClient } from "./api-client.js";
import { sameSceneArt, store } from "./state-store.js";

export async function performPresenceAction(app, action, placeId = null, roomId = null, mood = null, extra = null) {
  const target = store.target;
  if (target.scope !== "private") return;
  if (action === "enter_room") return app.inviteToIndoorRoom(roomId, store.getIndoorSpaceForPlace(placeId));
  const snap = store.state.scene_snapshot;
  const room = roomId && !["commuting", "in_transit"].includes(snap?.status)
    ? store.getIndoorSpaceForPlace(placeId || snap?.place_id) : null;
  if (roomId && !room?.rooms?.some(value => value.room_id === roomId)) {
    app.ui.toast("所选房间已变化，请重新选择。", "warn");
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
    if (res?.auto_scene_art?.job?.job_id) app.artJobTracker?.trackJob(res.auto_scene_art.job);
    if (action === "join") app.ui.toast("你轻轻走过去，现在正陪在她身边");
    else if (action === "observe") app.ui.toast("已切换为安静旁观模式");
    else if (action === "set_mood" && mood === "auto") app.ui.toast("已恢复跟随陪伴实时心情");
    else if (action === "set_mood" && mood) app.ui.toast(`已切换神态：${res?.scene_snapshot?.mood_label || extra?.mood_label || mood}`);
    return res;
  } catch (err) {
    if (store.target === target) app.ui.toast(err.message || "状态切换失败", "risk");
  }
}

export async function startTravel(app, toPlaceId, mode = null, opts = {}) {
  const target = store.target;
  if (!toPlaceId || !store.getPlaceById(toPlaceId) || target.scope !== "private" || app._departing === target) return;
  app._departing = target;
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
    app.ui.toast("已出发前往「" + (destination?.name || toPlaceId) + "」。");
    if (!app.isTextRenderTier?.() && Number.isFinite(destination?.lat) && Number.isFinite(destination?.lng) &&
        store.state.activeView === "map" && store.state.mapSubView === "world") {
      app.mapEngine?.flyTo?.(destination.lat, destination.lng, 14);
    }
    return res;
  } catch (err) {
    if (target === store.target) app.ui.toast(err.message || "出发失败", "risk");
  } finally {
    if (app._departing === target) app._departing = null;
  }
}

export async function manageWishlist(app, placeOrItem, action = "toggle") {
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
      if (res.message) app.ui.toast(res.message);
    } else if (res?.message) {
      app.ui.toast(res.message, "warn");
    }
    return res;
  } catch (err) {
    if (target === store.target) app.ui.toast(err.message || "更新愿望清单失败", "risk");
    return null;
  }
}

export async function arriveNow(app) {
  try {
    const res = await apiClient.arriveTravel({
      role_id: store.state.world?.role_id,
      world_id: store.state.world?.world_id,
    });
    store.applyLivePatch(res, "travel_arrive");
    if (res?.auto_scene_art?.job?.job_id) app.artJobTracker?.trackJob(res.auto_scene_art.job);
    await app._hydrateSceneArt(true);
    const name = res?.scene_snapshot?.place_name || "目的地";
    app.ui.toast(res?.newly_discovered ? `已抵达「${name}」，新地标已点亮！` : `已准点抵达「${name}」`);
  } catch (err) {
    app.ui.toast(err.message || "抵达操作失败", "risk");
  }
}

export async function generateSceneArt(app, opts = {}) {
  const { silentFail = false } = opts;
  const target = store.target;
  const placeId = opts.placeId || store.state.scene_snapshot?.place_id;
  if (target.scope !== "private" || !store.getPlaceById(placeId)) return false;
  if (store.state.sceneArtGenerating || app.artJobTracker?.hasActiveSceneJob?.()) return false;
  const submitToken = app.artJobTracker?.beginSubmission?.("scene_art", target);
  store.set({ sceneArtGenerating: true }, "scene_art_loading");
  try {
    await app.ensureCustomSceneArt();
    if (target !== store.target || !store.getPlaceById(placeId)) return false;
    if (opts.mode === "edit") {
      const liveArt = store.state.scene_art || store.state.scene_snapshot?.scene_art || {};
      const livePlace = store.state.scene_snapshot?.place_id || "";
      const sameBase = (!opts.baseArtKey || !liveArt.art_key || liveArt.art_key === opts.baseArtKey) &&
        (!opts.baseCacheKey || !liveArt.cache_key || liveArt.cache_key === opts.baseCacheKey);
      if (livePlace !== placeId || !sameBase) {
        if (!silentFail) app.ui.toast("当前场景或底图已切换，已取消本次编图微调，请确认新画面后再试。", "warn");
        return false;
      }
    }
    const buildPayload = app._buildSceneArtRequestPayload;
    const req = typeof buildPayload === "function"
      ? buildPayload(opts, store.state, document.getElementById("scene-stage"), apiClient.isDashboardHost)
      : { role_id: store.state.world?.role_id, place_id: opts.placeId || store.state.scene_snapshot?.place_id, force: Boolean(opts.force) };
    const res = await apiClient.generateSceneArt({ ...req, ...target, place_id: placeId, selected_place: opts.selectedPlace === true });
    if (target !== store.target) return false;
    if (res?.async && res?.job) {
      const job = { ...res.job, role_id: res.job.role_id || target.role_id, world_id: res.job.world_id || target.world_id, scope: res.job.scope || target.scope };
      const tracked = await app.artJobTracker.trackJob(job);
      const alreadySettled =
        job.status === "completed" || job.status === "failed" || Boolean(app.artJobTracker?.hasSettledJob?.(job.job_id));
      if (!silentFail) {
        if (tracked === false) {
          app.ui.toast(`任务已受理（${job.job_id}），追踪模块暂不可用，请稍后刷新查询，无需重复提交。`, "warn");
        } else if (!alreadySettled) {
          app.ui.toast(
            res.message || "已转入后台绘制，切换插件或刷新页面也不会丢失结果",
            "info",
            3400,
            { key: "art-job-queued" }
          );
        }
      }
      return true;
    }
    const artPayload = res?.scene_art || res;
    if (res?.ok && artPayload?.has_art) {
      if (store.state.scene_snapshot?.place_id === placeId) store.applySceneArt(artPayload, { isDashboardHost: apiClient.isDashboardHost });
      if (res.pin) app._mergePhotoPins([res.pin]);
      app.travelAlbum?.loadEntries?.({ silent: true });
      app.ui.toast(res.message || (res.cached ? "已加载此刻实景画作" : "此刻实景画作已绘制完成！"));
      return true;
    }
    if (!silentFail && ["refused", "failed", "unavailable"].includes(res?.llm_refine_status)) {
      app.customSceneArt?.showActionableWarning?.(res);
    }
    if (!silentFail) app.ui.toast(res?.llm_refine_warning || res?.message || "未检测到可用生图服务，可在陪伴插件配置生图或上传本地照片。", "warn", 4800);
    return false;
  } catch (err) {
    if (!silentFail) app.ui.toast(err.message || "调用生图绘制场景失败", "risk");
    return false;
  } finally {
    app.artJobTracker?.endSubmission?.(submitToken);
    if (target === store.target && !app.artJobTracker?.hasActiveSceneJob?.()) store.set({ sceneArtGenerating: false }, "scene_art_done");
  }
}

export async function saveMovedPlace(app, place, posOrCanvasX, maybeCanvasY) {
  const target = store.target;
  const base = store.state.world_revision;
  if (target.scope !== "private" || !base || store.state.world_edit_version !== 1 ||
      !place?.place_id || !store.getPlaceById(place.place_id)) {
    app.ui.toast("请在已更新的私人窗口中重新确认地标。", "warn");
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
    app.ui.toast("已更新「" + res.place.name + "」的位置。");
    return true;
  } catch (error) {
    if (target === store.target) app.ui.toast(error.message || "坐标保存失败，已保留原位置。", "risk");
    return false;
  }
}

export async function handleConnectPlaceClick(app, place) {
  const target = store.target;
  if (store.state.world_edit_version !== 1 || !store.state.world_revision || target.scope !== "private") {
    return app.ui.toast("请在已更新的私人窗口中连接路线。", "warn");
  }
  const fromId = store.state.connectingFromPlaceId;
  if (fromId === "__pick__") {
    store.set({ connectingFromPlaceId: place.place_id }, "connect_start");
    app.ui.toast(`已选起点「${place.name}」，请点击终点地标完成连线`);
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
    app.ui.toast(`已连通新路线 → ${place.name}`);
  } catch (err) {
    if (target !== store.target) return;
    app.ui.toast(err.message || "连接路线失败", "risk");
    store.set({ connectingFromPlaceId: null }, "connect_cancel");
  }
}

export async function switchWorld(app, id, { preset = false } = {}) {
  const target = store.target;
  if (!id || app._sessionPaused || app._switching || !target.role_id || target.scope !== "private") return false;
  app._switching = true;
  app._refreshing = null;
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
    app.ui.toast("已切换至「" + world.name + "」。");
    const { hydratePhotoPins } = await import("./photo-pin-hydrator.js?v=1.3.1");
    await Promise.all([app._hydrateSceneArt(false), app.hydrateWorldBackdrops(), hydratePhotoPins(apiClient, store)]);
    return true;
  } catch (error) {
    if (target === store.target) app.ui.toast(error.message || "切换世界失败。", "risk");
    return false;
  } finally {
    app._switching = false;
    if (select) {
      select.disabled = store.target.scope !== "private";
      select.value = store.target.world_id || "";
    }
  }
}

export async function refreshSceneSnapshot(app) {
  const target = store.target;
  const place_id = store.state.scene_snapshot?.place_id;
  const artBefore = store.state.scene_art;
  const token = app._sceneRead = {};
  const active = () => app._sceneRead === token && store.target === target &&
    store.state.activeView === "scene" && store.state.scene_snapshot?.place_id === place_id;
  try {
    const data = await apiClient.getScene({ ...target, place_id });
    if (!active() || (data?.scene_snapshot?.place_id && data.scene_snapshot.place_id !== place_id)) return;
    if (data?.scene_snapshot || data?.scene_art || data?.capabilities) {
      const curArt = store.state.scene_art;
      const keepFreshArt = Boolean(
        data.scene_art !== undefined && !data.scene_art?.has_art && (
          (curArt?.has_art && (!artBefore?.has_art || !sameSceneArt(artBefore, curArt, place_id, place_id))) ||
          app._shouldKeepRecentSceneArt?.(data.scene_art, place_id, target, data.scene_snapshot?.room_id || "")
        )
      );
      store.applyLivePatch(
        {
          ...(data.scene_snapshot ? { scene_snapshot: data.scene_snapshot } : {}),
          ...(data.scene_art !== undefined ? { scene_art: keepFreshArt ? curArt : data.scene_art } : {}),
          ...(data.capabilities ? { capabilities: data.capabilities } : {}),
          ...(Array.isArray(data.art_jobs) ? { art_jobs: data.art_jobs } : {}),
        },
        "scene_refresh"
      );
      await app._hydrateSceneArt(false);
    }
    if (!active()) return null;
    return data;
  } catch (_) {
    /* 保留当前快照 */
    return null;
  } finally {
    if (active()) void app.refreshSceneMemories?.({ placeId: place_id, limit: 8 });
  }
}

export async function selectMapLayerAction(app, layerMode) {
  const raw = String(layerMode || "vector3d").trim().toLowerCase();
  const clean =
    raw === "3d_buildings"
      ? "vector3d"
      : ["vector3d", "satellite", "night", "classic", "sentinel2"].includes(raw)
      ? raw
      : "vector3d";
  store.set({ activeView: "map", mapSubView: "world", mapLayerMode: clean }, "map_layer");
  if (app.isTextRenderTier?.()) return;
  const engine = app.mapEngine || (await app.ensureMapEngine());
  requestAnimationFrame(() => engine?.resize?.());
  await engine?.setMapLayerMode?.(clean);
}

export function focusPlaceByIdAction(app, placeId) {
  const place = store.getPlaceById(placeId);
  if (!place) return;
  store.set({ activeView: "map", selectedPlaceId: place.place_id }, "focus_place");
  if (app.isTextRenderTier?.()) return;
  if (store.state.mapSubView === "custom") {
    app.ensureCustomCanvas().then((c) => c.focusPlace(place)).catch((err) => app.handleLazyChunkError(err, "custom"));
  } else if (Number.isFinite(place.lat) && Number.isFinite(place.lng)) {
    app.mapEngine?.flyTo?.(place.lat, place.lng, 14.8);
  }
}

export function locateRoleAction(app) {
  const snap = store.state.scene_snapshot;
  if (!snap) return;
  if (store.state.activeView !== "map") store.set({ activeView: "map" }, "locate_role");
  if (app.isTextRenderTier?.()) { app.textCompanionPanel?.syncState?.(store.state); return; }
  if (store.state.mapSubView === "custom") {
    const p = store.getPlaceById(snap.place_id);
    if (p) app.ensureCustomCanvas().then((c) => c.focusPlace(p)).catch((err) => app.handleLazyChunkError(err, "custom"));
    app.ui.toast(`已定位至 ${snap.role_name || "她"} 所在的「${snap.place_name || ""}」`);
  } else if (Number.isFinite(snap.latitude) && Number.isFinite(snap.longitude)) {
    app.mapEngine?.cinematicCompanionSwoop?.() || app.mapEngine?.flyTo?.(snap.latitude, snap.longitude, 14.8);
  }
}
