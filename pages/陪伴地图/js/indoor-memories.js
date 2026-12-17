import { applyMemoryChange, mergeMemories } from "./memory-records.js";
import { requestId } from "./review-dialog.js";

const text = value => String(value || "").trim();

export function samePlace(memory, state, placeId) {
  if (!memory || !placeId || state.scope === "group") return false;
  const metadata = memory.metadata || {};
  return (memory.place_id || metadata.geo_place_id) === placeId &&
    (!memory.world_id || memory.world_id === state.world?.world_id) &&
    (!metadata.geo_world_id || metadata.geo_world_id === state.world?.world_id) &&
    (!memory.role_id || memory.role_id === state.world?.role_id);
}

export function memoriesAt(state, space) {
  return mergeMemories(state.inspectedMemories, state.memory_capsules, state.place_memories)
    .filter(item => samePlace(item, state, space.place_id) && (!item.space_id || item.space_id === space.space_id));
}

// Older notes may be attached only when both room and furnishing are
// unambiguous. Never infer either identity from words in the note.
export function furnitureMemoryIndex(rooms, records) {
  const index = new Map();
  const roomIds = new Map(), roomNames = new Map();
  function unique(map, key, value) {
    if (key) map.set(key, map.has(key) ? null : value);
  }
  for (const room of rooms) {
    const ids = new Map(), labels = new Map();
    for (const furniture of room.furniture || []) {
      unique(ids, furniture.item_id, furniture);
      unique(labels, text(furniture.label), furniture);
    }
    const lookup = { ids, labels };
    unique(roomIds, room.room_id, lookup);
    unique(roomNames, text(room.name), lookup);
  }
  for (const memory of records) {
    if (!memory || ["city", "search"].includes(memory.match_scope)) continue;
    const meta = memory.metadata || {};
    const roomId = memory.room_id || meta.geo_room_id;
    const room = roomId ? roomIds.get(roomId) : roomNames.get(text(memory.room_name || meta.geo_room_name));
    if (!room) continue;
    const id = memory.furniture_id || meta.furniture_id;
    const label = text(memory.anchor_item || meta.geo_anchor_item || meta.anchor_item || memory.furniture || meta.furniture);
    const item = id ? room.ids.get(id) : room.labels.get(label);
    if (!item) continue;
    if (!index.has(item)) index.set(item, []);
    index.get(item).push(memory);
  }
  return index;
}

export function openItem(renderer, room, index) {
  const space = renderer._lastRenderCtx?.space;
  const item = room?.furniture?.[index];
  return item && space ? { roomId: room.room_id, spaceId: space.space_id,
    itemId: item.item_id, revision: space.layout_rev, index } : null;
}

export function locateItem(active, rooms, space) {
  if (active.spaceId && active.spaceId !== space.space_id) return null;
  const room = rooms.find(item => item.room_id === active.roomId);
  if (!room) return null;
  if (!active.itemId && active.revision !== space.layout_rev) return null;
  const index = active.itemId ? (room.furniture || []).findIndex(item => item.item_id === active.itemId) : active.index;
  return room.furniture?.[index] ? { room, item: room.furniture[index], index } : null;
}

export function bindNoteForm(controller, pop, api, store) {
  const form = pop.querySelector("#mc-lfp-note-form");
  const input = pop.querySelector("#input-lfp-note");
  const submit = pop.querySelector("#btn-lfp-note-save");
  if (!form || !input || !submit) return;
  const target = store.target;
  const key = controller._lastTargetKey;
  const renderer = controller.renderer;
  let revision = 0, request = null;
  input.addEventListener("input", () => { revision++; request = null; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    event.stopPropagation();
    const ctx = controller._ctx;
    const content = input.value.trim();
    const current = () => target === store.target && controller._lastTargetKey === key && pop.isConnected;
    if (!current() || !ctx || !content || submit.disabled) return;
    const { room, item, space, meta } = ctx;
    const stored = store.getActiveIndoorSpace();
    const record = stored?.rooms?.find(r => r.room_id === room.room_id);
    if (target.scope !== "private" || !target.role_id || !item.item_id || !space.place_id ||
        stored?.space_id !== space.space_id || stored.world_id !== target.world_id ||
        stored.layout_rev !== space.layout_rev || store.state.edit_version !== 1 ||
        !record?.furniture?.some(entry => entry.item_id === item.item_id)) {
      renderer.callbacks.onToast?.("请先保存家具并重新打开当前房间。", "risk");
      return;
    }
    const original = revision;
    request ||= requestId();
    submit.disabled = true;
    try {
      const response = await api.addMemory({
        ...target, request_id: request, space_id: space.space_id, place_id: space.place_id, base_rev: stored.layout_rev,
        room_id: room.room_id, room_name: room.name, furniture_id: item.item_id,
        furniture: meta.label, anchor_item: meta.label, title: meta.label + " · 便签",
        content, geo_event_kind: "co_build_milestone", visibility: "private_pair",
      });
      if (!current()) return;
      const saved = response?.memory || response?.local_memory;
      if (!samePlace(saved, store.state, space.place_id) || !saved.memory_id ||
          (saved.room_id || saved.metadata?.geo_room_id) !== room.room_id ||
          (saved.furniture_id || saved.metadata?.furniture_id) !== item.item_id) {
        throw new Error("便签结果尚未确认，请先核对。");
      }
      if (!applyMemoryChange(store, saved)) throw new Error("便签已变化，输入已保留，请核对后再试。");
      if (original === revision) {
        request = null;
        input.value = "";
        form.hidden = true;
      }
      api.performAndroidHaptic("tick");
      renderer.callbacks.onToast?.("已在「" + meta.label + "」上留下便签。");
    } catch (error) {
      if (current()) renderer.callbacks.onToast?.(error.message || "保存失败，输入已保留。", "risk");
    } finally {
      submit.disabled = false;
    }
  });
}
