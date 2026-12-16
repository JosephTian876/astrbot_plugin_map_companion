/**
 * 陪伴地图 · 照片钉灯箱操作栏（按需懒加载，不占首屏启动体积）
 * ----------------------------------------------------------------------------
 * - 严格按 openSeq + pinId + store.target 守卫迟到回执，避免旧照片编辑/删除覆盖新打开的灯箱
 */

import { navigateToMemoryGalaxy } from "./ecosystem-bridge.js";
import { createImeGuard } from "./ime-guard.js";
import { flyToPhotoPin, resolvePhotoPinCoords } from "./photo-pin-hydrator.js";

export function attachPhotoLightboxActions(bodyEl, pin, { apiClient = null, store = null, app = null, onClose = null, openSeq = null } = {}) {
  if (!bodyEl || !pin || typeof document === "undefined") return;
  const state = store?.state || app?.ui?.state || null;
  const coords = resolvePhotoPinCoords(pin, state?.places || []);
  const pinId = String(pin.pin_id || "").trim();
  const canMutate = Boolean(pinId && pin.source !== "album");
  const capturedSeq = String(openSeq ?? bodyEl.dataset?.lightboxSeq ?? "");
  const ownerRole = String(pin.role_id || state?.world?.role_id || "");
  const ownerWorld = String(pin.world_id || state?.world?.world_id || "");
  const ownerRef = store?.target || null;
  const stillOwnsLightbox = () => Boolean(
    capturedSeq
      ? bodyEl.dataset?.lightboxSeq === capturedSeq && bodyEl.dataset?.lightboxPinId === pinId
      : bodyEl.dataset?.lightboxPinId === pinId && bar.isConnected
  );
  const stillOwnsStore = () => {
    if (!store?.state) return false;
    if (ownerRef && store.target && store.target !== ownerRef) return false;
    const w = store.state.world || {};
    return (!ownerRole || !w.role_id || w.role_id === ownerRole) && (!ownerWorld || !w.world_id || w.world_id === ownerWorld);
  };

  const bar = document.createElement("div");
  bar.className = "mc-photo-lightbox-actions";
  bar.style.display = "flex";
  bar.style.flexWrap = "wrap";
  bar.style.alignItems = "center";
  bar.style.gap = "8px";
  bar.style.marginTop = "12px";

  if (coords && app) {
    const flyBtn = document.createElement("button");
    flyBtn.type = "button";
    flyBtn.className = "mc-btn mc-btn-sm mc-btn-primary";
    flyBtn.textContent = coords.enRoute ? "📍 飞往途中拍摄点" : "📍 飞往拍摄地点";
    flyBtn.addEventListener("click", () => {
      onClose?.();
      flyToPhotoPin(pin, app, state);
    });
    bar.appendChild(flyBtn);
  }

  if (canMutate && apiClient) {
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "mc-btn mc-btn-sm";
    editBtn.textContent = "✏️ 编辑说明";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "mc-btn mc-btn-sm mc-btn-ghost";
    delBtn.textContent = "🗑️ 删除";

    let editRow = null;
    editBtn.addEventListener("click", () => {
      if (editRow) {
        editRow.remove();
        editRow = null;
        return;
      }
      editRow = document.createElement("div");
      editRow.style.display = "flex";
      editRow.style.gap = "6px";
      editRow.style.width = "100%";
      editRow.style.marginTop = "6px";
      const input = document.createElement("input");
      input.type = "text";
      input.className = "mc-input";
      input.maxLength = 160;
      input.value = String(pin.caption || "");
      input.style.flex = "1";
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "mc-btn mc-btn-sm mc-btn-primary";
      saveBtn.textContent = "保存";
      saveBtn.addEventListener("click", async () => {
        const nextCaption = input.value.trim();
        if (!nextCaption) return;
        saveBtn.disabled = true;
        try {
          const res = await apiClient.post("photos/update", {
            pin_id: pinId,
            caption: nextCaption,
            role_id: ownerRole || undefined,
            world_id: ownerWorld || undefined,
          });
          const updatedPin = res?.pin || { ...pin, caption: nextCaption };
          pin.caption = updatedPin.caption;
          if (stillOwnsStore()) {
            const nextPins = (store.state.photo_pins || []).map((p) =>
              p && p.pin_id === pinId ? { ...p, ...updatedPin } : p
            );
            const nextUnified = (store.state.unified_photos || []).map((u) =>
              u && (u.pin_id === pinId || u.photo_id === pinId) ? { ...u, caption: updatedPin.caption } : u
            );
            store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_updated");
          }
          if (stillOwnsLightbox()) {
            const capEl = bodyEl.querySelector("[data-lightbox-caption]") || bodyEl.querySelector("p");
            if (capEl) capEl.textContent = `“${updatedPin.caption}”`;
            editRow?.remove();
            editRow = null;
          }
          app?.ui?.toast?.("照片说明已更新");
        } catch (err) {
          if (stillOwnsLightbox()) app?.ui?.toast?.(err?.message || "更新照片说明失败", "risk");
        } finally {
          saveBtn.disabled = false;
        }
      });
      editRow.appendChild(input);
      editRow.appendChild(saveBtn);
      bar.appendChild(editRow);
      const imeGuard = createImeGuard(input);
      input.addEventListener("keydown", (ev) => {
        if (imeGuard.isGuarded(ev)) return;
        if (ev.key === "Enter") {
          ev.preventDefault();
          saveBtn.click();
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          ev.stopPropagation();
          editRow?.remove();
          editRow = null;
        }
      });
      input.focus();
    });

    let confirmDelete = false;
    delBtn.addEventListener("click", async () => {
      if (!confirmDelete) {
        confirmDelete = true;
        delBtn.textContent = "确认删除？";
        return;
      }
      delBtn.disabled = true;
      try {
        await apiClient.post("photos/delete", {
          pin_id: pinId,
          role_id: ownerRole || undefined,
          world_id: ownerWorld || undefined,
        });
        if (stillOwnsStore()) {
          const nextPins = (store.state.photo_pins || []).filter((p) => p && p.pin_id !== pinId);
          const nextUnified = (store.state.unified_photos || []).filter(
            (u) => u && u.pin_id !== pinId && u.photo_id !== pinId
          );
          store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_deleted");
        }
        if (stillOwnsLightbox()) onClose?.();
        app?.ui?.toast?.("已删除该地点照片钉");
      } catch (err) {
        if (stillOwnsLightbox()) {
          confirmDelete = false;
          delBtn.textContent = "🗑️ 删除";
          delBtn.disabled = false;
          app?.ui?.toast?.(err?.message || "删除照片钉失败", "risk");
        }
      }
    });

    bar.appendChild(editBtn);
    bar.appendChild(delBtn);
  }

  const placeId = String(pin.place_id || "").trim();
  const placeName = String(
    pin.place_name || (state?.places || []).find((p) => p && p.place_id === placeId)?.name || ""
  ).trim();
  if (placeId || pin.memory_id) {
    const galaxyBtn = document.createElement("button");
    galaxyBtn.type = "button";
    galaxyBtn.id = "btn-photo-memory-galaxy";
    galaxyBtn.className = "mc-btn mc-btn-sm mc-btn-quiet";
    galaxyBtn.textContent = "✦ 在星图中查看";
    galaxyBtn.title = "在记忆星图中查看与此照片地点相连的记忆节点";
    galaxyBtn.addEventListener("click", () => {
      navigateToMemoryGalaxy(
        {
          geo_place_id: placeId,
          place_name: placeName,
          memory_id: String(pin.memory_id || "").trim(),
          world_id: String(state?.world?.world_id || "").trim(),
        },
        { state, apiClient, onToast: (m, t, d) => app?.ui?.toast?.(m, t, d) }
      );
    });
    bar.appendChild(galaxyBtn);
  }

  if (bar.childElementCount > 0) {
    bodyEl.appendChild(bar);
  }
}
