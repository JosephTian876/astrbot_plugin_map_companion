import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { describe, reviewDialog } from "./review-dialog.js";
import { IndoorDraftManager } from "./indoor-draft-controller.js";
import { renderIndoorStudioPanel, smartWallSnapFurniture } from "./indoor-studio-editor.js";

const queues = new Map();

function roomIn(space, id) {
  return space?.rooms?.find(room => room.room_id === id) ||
    space?.floors?.flatMap(floor => floor.rooms || []).find(room => room.room_id === id);
}

function itemAt(space, [room, index]) {
  return roomIn(space, room)?.furniture?.[index];
}

// Commands run on the previous receipt. A different editor's layout must be
// reviewed again, even when it contains an identically named room.
async function commitStep(queue, command) {
  const { target, id } = queue;
  const { app, method, args, picked, roomId, sourceSpace } = command;
  if (target !== store.target) return false;
  const current = store.state.indoor_spaces.find(s => s.space_id === id);
  if (!current || current.world_id !== target.world_id || current.place_id !== sourceSpace.place_id ||
      !current.layout_rev || current.layout_rev !== queue.revision) {
    throw new Error("布局已在别处更新，请核对当前房间后重试。");
  }
  const draft = new IndoorDraftManager();
  draft.onWarning = message => app.ui.toast(message, "risk");
  const next = [...args];
  if (picked) {
    const items = roomIn(current, roomId)?.furniture || [];
    if (picked.item_id) next[1] = items.findIndex(item => item.item_id === picked.item_id);
    else if (sourceSpace.layout_rev !== current.layout_rev) next[1] = -1;
    if (next[1] < 0 || !items[next[1]]) throw new Error("家具已变化，请重新选择。");
  }
  if (method === "stageUpdateRoomFurniture") next[1] = smartWallSnapFurniture(roomIn(current, roomId));
  const value = draft[method](current, ...next);
  const body = draft.buildSavePayload();
  if (!body) return false;
  const result = await apiClient.updateIndoorSpace({ ...target, ...body });
  if (target !== store.target) return false;
  const saved = result?.indoor_space;
  if (!saved || result.ok === false || result.conflict || saved.space_id !== current.space_id ||
      saved.world_id !== target.world_id || saved.place_id !== current.place_id ||
      !(saved.layout_rev > current.layout_rev) ||
      (method === "stageFloorAdd" && (saved.floors?.length !== current.floors.length + 1 ||
       !saved.floors.some(floor => floor.floor_id === value)))) {
    throw new Error(result?.message || "未确认布局变更，请刷新后核对。");
  }
  queue.revision = saved.layout_rev;
  const latest = store.state.indoor_spaces.find(s => s.space_id === id);
  if (latest && latest.layout_rev < saved.layout_rev) store.applyLivePatch({ indoor_space: saved }, "indoor_updated");
  if (store.getActiveIndoorSpace()?.space_id === id) {
    if (method === "stageFloorAdd" || method === "stageFloorDelete") {
      store.set({ activeIndoorFloorId: value, inspectedRoomId: null }, "indoor_floor");
    } else if (method === "stageMoveRoomFloor") store.set({ activeIndoorFloorId: args[1] }, "indoor_floor");
  }
  app.ui.toast("已保存「" + (roomIn(saved, roomId)?.name || saved.name) + "」的修改。");
  return true;
}

function enqueue(target, sourceSpace, app, method, args) {
  if (target !== store.target) return;
  if (target.scope !== "private" || store.state.edit_version !== 1 || !sourceSpace?.space_id) {
    app.ui.toast("请在私人窗口更新服务并重新载入布局。", "risk");
    return;
  }
  const id = sourceSpace.space_id;
  let queue = queues.get(id);
  if (!queue || queue.target !== target) {
    queue = { target, id, revision: sourceSpace.layout_rev, tail: Promise.resolve() };
    queues.set(id, queue);
  }
  const indexed = ["stageRotateFurniture", "stageCycleFurnitureVariant", "stageRemoveFurniture"].includes(method);
  const picked = indexed ? itemAt(sourceSpace, args) : undefined;
  if (indexed && !picked) return;
  const command = { app, method, args, sourceSpace, picked, roomId: args[0] };
  const pending = queue.tail.then(() => {
    if (queue.failed) return;
    return commitStep(queue, command);
  }).catch(error => {
    queue.failed = true;
    if (store.target === target) app.ui.toast(error.message || "保存失败，请检查连接后重试。", "risk");
  }).finally(() => {
    if (queues.get(id)?.tail === pending) queues.delete(id);
  });
  queue.tail = pending;
  return pending;
}

export function renderDirectEditor(host, app, state) {
  const sourceSpace = store.getActiveIndoorSpace();
  const target = store.target;
  const key = JSON.stringify([sourceSpace?.space_id, sourceSpace?.layout_rev, state.inspectedRoomId, state.activeIndoorFloorId]);
  if (host._mcLayoutKey === key && host._mcTarget === target) return;
  host._mcLayoutKey = key;
  host._mcTarget = target;
  const commit = method => (...args) => {
    if (host._mcLayoutKey === key && host._mcTarget === target) return enqueue(target, sourceSpace, app, method, args);
  };
  renderIndoorStudioPanel(host, state, {
    workingSpace: sourceSpace,
    onSelectStudioRoom(roomId, floorId) {
      if (target !== store.target || !roomIn(sourceSpace, roomId)) return;
      store.set({ inspectedRoomId: roomId, activeIndoorFloorId: floorId }, "studio_room_select");
    },
    async onSelectFurniture(roomId, index) {
      const [renderer] = await Promise.all([app.ensureIndoorRenderer(), app.ensureIndoorStudio()]);
      if (target !== store.target || host._mcLayoutKey !== key) return;
      const room = roomIn(sourceSpace, roomId);
      if (!room?.furniture?.[index]) return;
      store.set({ activeIndoorSpaceId: sourceSpace.space_id, inspectedRoomId: roomId, activeIndoorFloorId: room.floor_id,
        activeView: "indoor", workshopOpen: false, indoorStudioOpen: true }, "focus_furniture");
      const item = room.furniture[index];
      const furniture = roomIn(renderer.draft.getWorkingSpace(sourceSpace), roomId)?.furniture || [];
      const position = item.item_id ? furniture.findIndex(v => v.item_id === item.item_id) : furniture.indexOf(item);
      if (position < 0) return app.ui.toast("草稿中的家具已变化，请重新选择。", "risk");
      renderer.draft.selectFurniture(roomId, position);
      renderer.render(store.state);
    },
    onDraftFlooring: commit("stageFlooring"),
    onDraftAddFurniture: commit("stageAddFurniture"),
    onDraftRotateFurniture: commit("stageRotateFurniture"),
    onDraftCycleVariant: commit("stageCycleFurnitureVariant"),
    onDraftRemoveFurniture: commit("stageRemoveFurniture"),
    onDraftSetRoomFurniture: commit("stageUpdateRoomFurniture"),
    onDraftFloorAdd: commit("stageFloorAdd"),
    onDraftFloorRename: commit("stageFloorRename"),
    onDraftFloorDelete(floorId) {
      const floor = sourceSpace.floors?.find(f => f.floor_id === floorId);
      if (!floor || store.target !== target || host._mcLayoutKey !== key) return;
      const review = reviewDialog("删除楼层", target);
      describe(review.fields, sourceSpace.name + " · " + floor.label, "strong");
      describe(review.fields, "确认后将删除这一层，并将 " + (floor.rooms?.length || 0) + " 间房移到首层。没有足够空间时会保留原布局。");
      review.next("确认删除", async live => {
        if (host._mcLayoutKey !== key) throw new Error("布局已更新，请重新检查。");
        const changed = await enqueue(target, sourceSpace, app, "stageFloorDelete", [floorId]);
        if (!live()) return;
        if (changed) review.dialog.close();
        else throw new Error("未确认删除，空间不足或布局已更新。请核对后再试。");
      }, "正在保存…", true);
    },
    onDraftFloorReorder: commit("stageFloorReorder"),
    onDraftMoveRoomFloor: commit("stageMoveRoomFloor"),
    onDraftMobileBase: commit("stageMobileBase"),
  });
}
