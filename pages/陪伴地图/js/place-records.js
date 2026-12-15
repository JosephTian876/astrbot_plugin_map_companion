import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { requestId } from "./review-dialog.js";
import { arrayBufferToBase64 } from "./settings-media-controller.js";
import { applyMemoryChange } from "./memory-records.js";

const sessions = new Map();
store.subscribe((state, _, prev) => {
  if (state.authEpoch !== prev.authEpoch || state.scope !== prev.scope || state.world?.role_id !== prev.world?.role_id) sessions.clear();
});
const byId = id => document.getElementById(id);

function belongs(record, target, placeId) {
  return record?.place_id === placeId && (!record.world_id || record.world_id === target.world_id) &&
    (!record.role_id || record.role_id === target.role_id);
}

function currentPlace(target, placeId) {
  if (target !== store.target || target.scope !== "private" || !target.role_id || !target.world_id) return null;
  return store.getPlaceById(placeId);
}

export async function syncCompanionPhotos(app, target, placeId) {
  if (!currentPlace(target, placeId)) throw new Error("原地点已变化，请重新选择。");
  if (app._photoSync?.target === target) return false;
  const operation = app._photoSync = { target, placeId };
  try {
    const result = await apiClient.syncCompanionPhotos({ ...target, place_id: placeId, limit: 12 });
    if (!currentPlace(target, placeId)) return false;
    const pins = (result?.pins || []).filter(pin => belongs(pin, target, placeId));
    if (pins.length) app._mergePhotoPins(pins);
    const count = result?.imported_count ?? result?.synced_count ?? pins.length;
    const empty = result?.ok === true && result.reason === "no_new_photos";
    if (empty) app.ui.toast("没有新的生活照。");
    else if (result?.ok === true && count > 0) app.ui.toast("已同步 " + count + " 张生活照。");
    else app.ui.toast(result?.message || (count ? "部分照片已保存，请核对其余结果。" : "暂时无法同步，请检查相册授权。"), "warn");
    return count > 0 && result.ok === true;
  } finally {
    if (app._photoSync === operation) app._photoSync = null;
  }
}

export function openPlaceForm(app, kind, preferred, target) {
  if (target !== store.target) return;
  if (target.scope !== "private" || !target.role_id || !target.world_id) return app.ui.toast("请在私人窗口中添加照片或回忆。", "warn");
  const photo = kind === "photo";
  const modalId = "modal-add-" + kind;
  const modal = byId(modalId);
  const form = byId("add-" + kind + "-form");
  const choice = byId(kind + "-place-select");
  const fields = photo ? ["photo-caption-input", "photo-url-input"] : ["memory-title-input", "memory-content-input"];
  const [title, content] = fields.map(byId);
  const note = byId(kind + "-form-status");
  const key = JSON.stringify([target.role_id, target.world_id, kind]);
  const restored = sessions.get(key);
  const active = () => modal.classList.contains("is-open") && form._mcOpen === context && target === store.target;
  const context = { request: restored?.request, file: restored?.file, revision: 0, pending: false };
  form._mcOpen = context;
  sessions.delete(key);
  title.value = restored?.title || "";
  content.value = restored?.content || "";
  note.textContent = restored ? "已保留上次未完成的输入，请核对地点后继续。" : "";
  const warn = message => { note.textContent = message; };
  function options(id, previousLabel) {
    const place = currentPlace(target, id);
    choice.replaceChildren();
    if (!place) {
      choice.add(new Option(previousLabel ? previousLabel + "（已失效）" : "请选择地点", "", true, true));
      warn("原地点已失效，请重新选择。已输入的内容会保留。");
    }
    for (const entry of store.state.places) {
      if (entry.kind === "wishlist" && entry.location_pending) continue;
      choice.add(new Option(entry.name, entry.place_id, false, entry === place));
    }
  }
  options(restored?.placeId || preferred, restored?.label);
  const capability = photo ? "media_version" : "edit_version";
  if (store.state[capability] !== 1) warn("当前服务未支持按地点确认。请更新服务后保存。");

  function remember() {
    sessions.set(key, { title: title.value, content: content.value, file: context.file, request: context.request,
      placeId: choice.value, label: choice.selectedOptions[0]?.textContent });
  }
  const dispose = () => {
    watch.disconnect();
    unsubscribe();
    if (form._mcOpen !== context) return;
    form._mcOpen = null;
    form.onsubmit = form.oninput = null;
    if (photo) {
      byId("photo-local-file").onchange = null;
      for (const id of ["btn-photo-upload-local", "btn-photo-remove-file", "btn-photo-generate-ai", "btn-photo-sync-companion"]) {
        byId(id).onclick = null;
      }
    }
    context.file = null;
  };
  const watch = new MutationObserver(() => { if (!active()) dispose(); });
  watch.observe(modal, { attributes: true, attributeFilter: ["class"] });
  const unsubscribe = store.subscribe((state, _, prev) => {
    if (target !== store.target) {
      if (state.authEpoch === prev.authEpoch && target.role_id === store.target.role_id && store.target.scope === "private") {
        if (title.value || content.value || context.file) remember();
      } else sessions.clear();
      app.ui.closeModal(modalId);
      form.reset();
      choice.replaceChildren();
      dispose();
    } else if (choice.value && !currentPlace(target, choice.value)) {
      context.revision++;
      options(choice.value, choice.selectedOptions[0]?.textContent);
    }
  });
  form.oninput = event => {
    if (event.target.type === "file") return;
    context.request = null;
    context.revision++;
    if (!context.pending) note.textContent = "";
  };
  function lock(busy) {
    context.pending = busy;
    form.querySelectorAll("button:not([data-close-modal])").forEach(button => { button.disabled = busy; });
  }
  lock(false);
  async function submit(mode) {
    if (!active() || context.pending) return;
    const place_id = choice.value;
    if (!currentPlace(target, place_id)) return warn("请先重新选择地点。");
    if (store.state[capability] !== 1 && mode !== "sync") return warn("请更新服务后保存。");
    const revision = context.revision;
    const sameInput = () => active() && revision === context.revision && choice.value === place_id && currentPlace(target, place_id);
    const caption = title.value.trim();
    const text = content.value.trim();
    if (!context.request || context.request.mode !== mode) context.request = { mode, id: requestId() };
    const params = { ...target, place_id, request_id: context.request.id };
    lock(true);
    warn("正在核对并保存…");
    try {
      let message;
      if (mode === "sync") {
        if (!await syncCompanionPhotos(app, target, place_id)) return;
      } else if (mode === "generate") {
        if (!await app.generateSceneArt({ force: false, placeId: place_id, selectedPlace: true, pinToPlace: true, caption })) return;
      } else if (photo) {
        let result;
        if (mode === "file") {
          if (!context.file || !context.file.size || context.file.size > 8 * 1024 * 1024) throw new Error("请选择不超过 8 MB 的图片。");
          const buffer = await context.file.arrayBuffer();
          if (!sameInput()) return;
          result = await apiClient.uploadPhotoPin({ ...params, caption, base64: arrayBufferToBase64(buffer),
            filename: context.file.name, data: apiClient.isDashboardHost });
        } else {
          if (!text || !caption) throw new Error("请填写照片配文和图片链接，或选择本地图片。");
          result = await apiClient.pinPhoto({ ...params, caption, thumb_ref: text, visibility: "private_pair" });
        }
        if (!active()) return;
        if (!result?.pin?.pin_id || !belongs(result.pin, target, place_id)) throw new Error("未收到所选地点的照片回执，请核对后再试。");
        if (currentPlace(target, place_id)) app._mergePhotoPins([result.pin]);
        message = result.deduplicated ? "已找到这张照片，无需重复添加。" : "照片已保存到所选地点。";
      } else {
        if (!text) throw new Error("请填写回忆正文。");
        const result = await apiClient.addMemory({ ...params, title: caption || "地点记忆", content: text, visibility: "private_pair" });
        if (!active()) return;
        const memory = result?.memory || result?.local_memory;
        if (!memory?.memory_id || !belongs(memory, target, place_id)) throw new Error("未能确认回忆归属，请核对后再试。");
        if (!currentPlace(target, place_id) || !applyMemoryChange(store, memory)) {
          throw new Error("地点或回忆已变化，输入已保留，请核对后再试。");
        }
        message = "回忆已保存在本地。";
      }
      if (sameInput()) {
        app.ui.closeModal(modalId);
        dispose();
        form.reset();
      }
      if (message && target === store.target) app.ui.toast(message);
    } catch (error) {
      if (active()) warn(error.message || "结果未确认，请核对所选地点后重试。");
    } finally {
      if (active()) {
        lock(false);
        if (note.textContent === "正在核对并保存…") note.textContent = "";
      }
    }
  }
  form.onsubmit = event => {
    event.preventDefault();
    void submit(context.file ? "file" : "manual");
  };
  if (photo) {
    const file = byId("photo-local-file");
    file.value = "";
    byId("btn-photo-upload-local").onclick = () => {
      const version = context.revision;
      file.onchange = () => {
        if (!active() || version !== context.revision || !file.files?.[0]) return;
        context.file = file.files[0];
        context.request = null;
        file.value = "";
        showFile();
        void submit("file");
      };
      file.click();
    };
    const showFile = () => {
      byId("photo-upload-preview-note").textContent = context.file
        ? "待上传 · " + context.file.name : "支持 PNG、JPEG 和 WebP，最大 8 MB。";
      byId("btn-photo-remove-file").hidden = !context.file;
      title.required = !context.file;
      content.disabled = Boolean(context.file);
    };
    byId("btn-photo-remove-file").onclick = () => {
      context.file = context.request = null;
      context.revision++;
      showFile();
    };
    showFile();
    byId("btn-photo-generate-ai").onclick = () => submit("generate");
    byId("btn-photo-sync-companion").onclick = () => submit("sync");
  }
  app.ui.openModal(modalId);
}
