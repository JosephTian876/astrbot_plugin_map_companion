import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { requestId } from "./review-dialog.js";

let request;

export async function inviteToIndoorRoom(app, target, space, roomId) {
  if (target !== store.target) return;
  const current = store.state.indoor_spaces.find(item => item.space_id === space?.space_id);
  if (!target.role_id || !target.world_id || target.scope !== "private" || !roomId ||
      !current || current.place_id !== space.place_id || current.world_id !== target.world_id ||
      current.layout_rev !== space.layout_rev || !current.rooms?.some(room => room.room_id === roomId)) {
    return app.ui.toast("请先保存这间房，再从当前户型发出邀请。", "risk");
  }
  if (request?.target === target && request.pending) return;
  const payload = { ...target, action: "enter_room", place_id: current.place_id,
    space_id: current.space_id, base_rev: current.layout_rev, room_id: roomId };
  const key = JSON.stringify(payload);
  if (request?.target !== target || request.key !== key) request = { target, key, id: requestId() };
  const ticket = request;
  ticket.pending = true;
  try {
    const result = await apiClient.presenceAction({ ...payload, request_id: ticket.id });
    if (store.target !== target || request !== ticket) return;
    const arrived = result?.presence;
    const active = store.state.indoor_spaces.find(item => item.space_id === current.space_id);
    const room = active?.rooms?.find(item => item.room_id === arrived?.room_id);
    if (!room || arrived.world_id !== target.world_id || arrived.role_id !== target.role_id ||
        arrived.current_place_id !== current.place_id || arrived.room_id !== roomId ||
        result.scene_snapshot?.room_id !== roomId || active.layout_rev !== current.layout_rev) {
      throw new Error("尚未确认到达这间房，请刷新位置。");
    }
    request = null;
    store.applyLivePatch(result, "enter_room");
    if (store.getActiveIndoorSpace()?.space_id === current.space_id &&
        (!store.state.inspectedRoomId || store.state.inspectedRoomId === roomId)) {
      store.set({ selectedRoomId: roomId, inspectedRoomId: roomId }, "enter_room");
    }
    if (result.auto_scene_art?.job?.job_id) app.artJobTracker?.trackJob(result.auto_scene_art.job);
    app.ui.toast("伙伴已到「" + room.name + "」。");
  } catch (error) {
    if (store.target === target) app.ui.toast(error.message || "邀请未确认，请先核对位置。", "risk");
  } finally {
    ticket.pending = false;
  }
}
