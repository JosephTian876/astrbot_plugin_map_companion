/* Keep history per saved space. A mutation works on a copy and enters the
 * history only when it actually changes the document. */
const MAX_HISTORY = 30;

export function cloneLayout(value) {
  if (typeof structuredClone === "function") {
    try { return structuredClone(value); } catch { /* plain records from older web views */ }
  }
  return JSON.parse(JSON.stringify(value));
}

function snapshot(draft) {
  return {
    space: draft.draftSpace,
    changeCount: draft.changeCount,
    selectedFurniture: draft.selectedFurniture,
    view: draft.view,
  };
}

function sameLayout(a, b) {
  if (a === b) return true;
  const fields = space => [space.floors?.length ? space.floors : space.rooms,
    space.is_mobile_base, space.mobile_base_kind, space.mobile_base_label];
  return JSON.stringify(fields(a)) === JSON.stringify(fields(b));
}

function remember(stack, item) {
  stack.push(item);
  if (stack.length > MAX_HISTORY) stack.shift();
}

export class IndoorDraftSession {
  constructor() {
    this.draftRevision = 0;
    this.activeStudioTab = "furniture";
    this._reset(null);
  }

  _reset(space) {
    this.baselineSpace = space;
    this.spaceId = space?.space_id;
    this.draftSpace = this.selectedFurniture = this.preview = this.pending = null;
    this._before = null;
    this.previewBusy = false;
    this.previewRequest = (this.previewRequest || 0) + 1;
    this.changeCount = 0;
    this.undoStack = [];
    this.redoStack = [];
    this.conflict = false;
    this.draftRevision++;
  }

  syncBaseline(space) {
    if (space === this.baselineSpace) return;
    if (!space || this.spaceId !== space.space_id || this.baselineSpace?.world_id !== space.world_id) {
      this._reset(space);
      return;
    }
    if (space.layout_rev !== this.baselineSpace?.layout_rev) {
      if (this.isDirty()) this.conflict = true;
      else this._reset(space);
    } else if (!this.isDirty()) this.baselineSpace = space;
  }

  getWorkingSpace(space) {
    this.syncBaseline(space);
    return this.draftSpace || space;
  }

  isDirty() {
    return this.changeCount > 0 && Boolean(this.draftSpace);
  }

  _ensureDraft(serverSpace) {
    this.syncBaseline(serverSpace);
    this._before = snapshot(this);
    return this.draftSpace = cloneLayout(this.draftSpace || this.baselineSpace);
  }

  _discardMutation(message = "") {
    this.draftSpace = this._before.space;
    this.selectedFurniture = this._before.selectedFurniture;
    this._before = null;
    if (message) this.onWarning?.(message);
    return false;
  }

  _bumpMutation() {
    if (sameLayout(this._before.space || this.baselineSpace, this.draftSpace)) return this._discardMutation();
    remember(this.undoStack, this._before);
    this._before = null;
    this.changeCount++;
    this.draftRevision++;
    this.redoStack = [];
    return true;
  }

  _step(from, to) {
    if (!from.length || this.pending) return false;
    remember(to, snapshot(this));
    const state = from.pop();
    this.draftSpace = state.space;
    this.changeCount = state.changeCount;
    this.selectedFurniture = state.selectedFurniture;
    this.view = state.view;
    this.draftRevision++;
    return true;
  }

  undo() { return this._step(this.undoStack, this.redoStack); }
  redo() { return this._step(this.redoStack, this.undoStack); }

  cancel() {
    if (!this.baselineSpace || this.pending) return false;
    this._reset(this.baselineSpace);
    return true;
  }

  beginSave() {
    if (!this.isDirty() || this.pending) return null;
    if (this.conflict) {
      this.onWarning?.("另一端已更新布局。草稿已保留，请核对后再保存。");
      return null;
    }
    this.pending = { revision: this.draftRevision, count: this.changeCount };
    return this.pending;
  }

  finishSave(ticket, savedSpace) {
    if (!ticket || ticket !== this.pending) return false;
    this.pending = null;
    if (!savedSpace || savedSpace.space_id !== this.spaceId || savedSpace.world_id !== this.baselineSpace.world_id ||
        savedSpace.place_id !== this.baselineSpace.place_id || !(savedSpace.layout_rev > this.baselineSpace.layout_rev)) return false;
    if (this.draftRevision === ticket.revision) {
      this._reset(savedSpace);
    } else {
      // Undo, redo and discard are locked during a save. Only edits made
      // since this request started remain on the undo stack.
      this.baselineSpace = savedSpace;
      this.draftSpace.layout_rev = savedSpace.layout_rev;
      this.changeCount -= ticket.count;
      this.undoStack = this.undoStack.filter(item => item.changeCount >= ticket.count);
      for (const item of this.undoStack) {
        item.changeCount -= ticket.count;
        if (!item.changeCount) item.space = null;
        else item.space.layout_rev = savedSpace.layout_rev;
      }
      this.conflict = false;
      this.draftRevision++;
    }
    return true;
  }
}

export function currentDraft(renderer, space, state, Draft) {
  const account = JSON.stringify([state.authEpoch, state.scope, state.world?.role_id]);
  if (renderer._draftAccount !== account) {
    renderer._drafts = new Map();
    renderer._staticPlanMemo.clear();
    renderer._draftAccount = account;
    renderer._draftKey = null;
  }
  const key = JSON.stringify([state.world?.world_id, space.place_id, space.space_id]);
  if (renderer._draftKey !== key) {
    const old = renderer.draft;
    if (renderer._draftKey && (old.isDirty() || old.redoStack.length || old.preview || old.prompt)) {
      renderer._drafts.set(renderer._draftKey, old);
    }
    renderer.draft = renderer._drafts.get(key) || new Draft();
    renderer.draft.onWarning = message => renderer.callbacks.onToast?.(message, "risk");
    renderer._drafts.delete(key);
    renderer._draftKey = key;
    renderer._staticPlanMemo.clear();
    renderer._lastStaticKey = renderer._lastDrawerKey = null;
    renderer._popoverCtrl.reset();
    renderer._furnPopover = null;
  }
  renderer.draft.view = { room: state.inspectedRoomId, floor: state.activeIndoorFloorId };
  return renderer.draft.getWorkingSpace(space);
}

export async function saveCurrentDraft(renderer) {
  const draft = renderer.draft;
  const payload = draft.buildSavePayload();
  if (!payload) return;
  const ticket = draft.beginSave();
  if (!ticket) return;
  renderer.render(renderer.state);
  try {
    await renderer.callbacks.onSaveIndoorDraft(payload, draft, ticket);
  } catch (error) {
    if (draft === renderer.draft) renderer.callbacks.onToast?.(error.message || "未能保存，请重试。", "risk");
  } finally {
    draft.finishSave(ticket, null);
    if (renderer.draft === draft && renderer.state?.activeView === "indoor") renderer.render(renderer.state);
  }
}
