import { store } from "./state-store.js";
import { apiClient } from "./api-client.js";
import { samePlace } from "./indoor-memories.js";
import { mergeMemories } from "./memory-records.js";

export function installSceneMemories(app) {
  let serial = 0;
  let target = store.target;
  store.subscribe((state, reason, prev) => {
    const next = state.scene_snapshot, old = prev.scene_snapshot;
    if (target !== store.target || next?.place_id !== old?.place_id || next?.room_id !== old?.room_id ||
        state.activeIndoorSpaceId !== prev.activeIndoorSpaceId || reason === "memory_deleted" ||
        reason === "memory_added" || reason === "bootstrap") {
      target = store.target;
      serial++;
    }
  });
  app.refreshSceneMemories = async ({
    placeId, roomId, furniture, furnitureId, spaceId, limit = 8,
  } = {}) => {
    const read = ++serial;
    const original = store.target;
    const scene = store.state.scene_snapshot;
    const place_id = placeId || scene?.place_id;
    const itemQuery = Boolean(furnitureId || furniture);
    const room_id = roomId || (place_id === scene?.place_id ? scene?.room_id : "") || "";
    if (original.scope !== "private" || !place_id || !original.role_id || !original.world_id) return [];
    if (spaceId && (store.getActiveIndoorSpace()?.space_id !== spaceId || store.getActiveIndoorSpace()?.place_id !== place_id)) return [];
    if (!spaceId && place_id !== scene?.place_id) return [];
    const active = () => original === store.target && read === serial;
    try {
      const response = await apiClient.getSceneMemories({
        ...original, place_id, room_id, furniture_id: furnitureId || "", furniture: furniture || "", limit,
      });
      if (!active() || response?.place_id !== place_id || (response.room_id && room_id && response.room_id !== room_id) ||
          (response.furniture_id && response.furniture_id !== furnitureId) ||
          (response.world_id && response.world_id !== original.world_id)) return [];
      const rows = response.memories || response.items;
      if (!Array.isArray(rows)) throw new Error("回忆暂不可用。");
      const result = rows.filter(item => samePlace(item, store.state, place_id));
      if (itemQuery) {
        if (spaceId && store.getActiveIndoorSpace()?.space_id !== spaceId) return [];
        store.set({ inspectedMemories: mergeMemories(result).slice(0, 16) }, "inspected_memories");
      } else {
        store.set({ memory_capsules: mergeMemories(result).slice(0, 16), inspectedMemories: [] }, "scene_memories");
      }
      return result;
    } catch (error) {
      if (active() && itemQuery) app.ui.toast("物件回忆暂时无法载入，请稍后重试。", "warn");
      return [];
    }
  };
}
