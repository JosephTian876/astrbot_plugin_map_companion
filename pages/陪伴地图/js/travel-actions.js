import { store } from "./state-store.js";
import { apiClient } from "./api-client.js";
import { reviewDialog, describe } from "./review-dialog.js";
import { stopSelection } from "./journey-planner.js";

let busy;

export async function actOnStop(app, target, action, placeId, selection) {
  if (target !== store.target || target.scope !== "private" || busy === target) return;
  const checked = stopSelection(store.state);
  if (!selection || JSON.stringify(selection) !== JSON.stringify(checked) ||
      store.state.itinerary_version !== 1 || (placeId && !store.getPlaceById(placeId))) {
    app.ui.toast("预约已变化或服务未更新，请刷新并重新选择。", "warn");
    return;
  }
  const params = { ...target, ...selection };
  busy = target;
  try {
    const prompt = action === "continue" || action === "dismiss";
    const clear = action === "clear";
    let result;
    if (prompt) {
      if (!selection.prompt_revision || !placeId) throw new Error("请刷新后重新确认下一站。");
      result = await apiClient.respondArrivalPrompt({ ...params, action, next_place_id: placeId });
    } else if (action === "depart") {
      if (selection.expected_next_place_id !== placeId) throw new Error("预约已发生变化。");
      result = await apiClient.startTravel({ ...params, to_place_id: placeId });
    } else result = await apiClient.queueNextStop({ ...params, clear, place_id: clear ? "" : placeId });
    if (store.target !== target) return;
    if (!result?.presence || !result.scene_snapshot || result.presence.world_id !== target.world_id ||
        result.presence.role_id !== target.role_id || result.ok === false || result.conflict) {
      throw new Error(result?.message || "未确认预约结果，请刷新。");
    }
    if (JSON.stringify(stopSelection(store.state)) !== JSON.stringify(checked)) {
      await app.refreshState?.({ silent: true });
      return;
    }
    store.applyLivePatch(result, prompt ? "arrival_prompt" : "queue_next_stop");
    if (clear) app.ui.toast("已取消下一站预约。");
    else if (action === "dismiss") app.ui.toast("已暂留当前地点。");
    else {
      const name = store.getPlaceById(placeId)?.name || "下一站";
      app.ui.toast(action === "queue" ? "已预约下一站「" + name + "」。" : "已出发前往「" + name + "」。");
    }
  } catch (error) {
    if (target !== store.target) return;
    app.ui.toast(error.message || "行程未更新，请刷新后再试。", "risk");
    await app.refreshState?.({ silent: true });
  } finally {
    if (busy === target) busy = null;
  }
}

export async function accompany(app, target, eta) {
  if (target !== store.target || target.scope !== "private" || app._joining === target) return;
  const location = store.state.scene_snapshot?.place_id;
  const selected = store.state.selectedPlaceId;
  const id = eta?.actor === "owner" && eta.toPlaceId;
  if (id && !store.getPlaceById(id)) return app.ui.toast("目的地已变化，请重新选择。", "warn");
  app._joining = target;
  try {
    const result = await app.performPresenceAction("join", location);
    if (store.target !== target || !result?.presence?.co_present || !id ||
        selected !== store.state.selectedPlaceId || store.state.scene_snapshot?.place_id !== location ||
        id === location || store.state.presence?.transit) return;
    const place = store.getPlaceById(id);
    if (!place) return;
    const review = reviewDialog("要让伙伴也前往这里吗？", target);
    describe(review.fields, store.state.world.name + " · " + place.name, "strong");
    describe(review.fields, "已开启同行。确认后，伙伴会从当前位置出发。");
    review.next("确认出发", async () => {
      if (location !== store.state.scene_snapshot?.place_id || selected !== store.state.selectedPlaceId ||
          !store.getPlaceById(id) || store.state.presence?.transit) throw new Error("当前行程已变化，请重新选择。");
      const started = await app.startTravel(id);
      if (started) review.dialog.close();
    }, "正在确认路线…", true);
  } finally {
    if (app._joining === target) app._joining = null;
  }
}
