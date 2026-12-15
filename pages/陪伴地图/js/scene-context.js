import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { requestId } from "./review-dialog.js";

export async function syncSceneToChat(app) {
  const target = store.target;
  const snap = store.state.scene_snapshot;
  if (target.scope !== "private" || !target.role_id || !target.world_id || !snap?.place_id) return;
  const button = document.getElementById("btn-scene-sync-qq");
  const here = () => target === store.target && store.state.activeView === "scene" &&
    ["place_id", "room_id", "snapshot_id"].every(key => snap[key] === store.state.scene_snapshot?.[key]);
  if (!here() || app._sceneSync?.target === target) return;
  const operation = app._sceneSync = { target, id: requestId() };
  if (button) button.disabled = true;
  try {
    const payload = { ...target, place_id: snap.place_id, room_id: snap.room_id || "", request_id: operation.id };
    const res = await apiClient.syncSceneToChat(payload);
    if (!here()) return;
    const matches = ["role_id", "world_id", "place_id", "room_id", "request_id"].every(key => res?.[key] === payload[key]);
    if (matches && res.ok === true && res.context_synced === true && res.context_status === "synced") {
      app.ui.toast("已更新私聊场景，未发送聊天消息。");
    } else if (matches && res.context_status === "unavailable") {
      app.ui.toast("暂未连接私聊场景服务。", "warn");
    } else {
      app.ui.toast("尚未确认私聊场景已更新，请稍后核对。", "warn");
    }
  } catch (error) {
    if (here()) app.ui.toast(error.message || "未确认私聊场景已更新。", "warn");
  } finally {
    if (app._sceneSync === operation) {
      app._sceneSync = null;
      if (button) button.disabled = false;
    }
  }
}
