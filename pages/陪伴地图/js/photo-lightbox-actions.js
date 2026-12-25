/**
 * 陪伴地图 · 照片钉灯箱操作栏（按需懒加载，不占首屏启动体积）
 * ----------------------------------------------------------------------------
 * - 严格按 openSeq + pinId + store.target 守卫迟到回执，避免旧照片编辑/删除覆盖新打开的灯箱
 */

import { roleMonogram } from "./avatar-state.js";
import { resolveSafeAvatarSrc } from "./api-client.js";
import { navigateToMemoryGalaxy } from "./ecosystem-bridge.js";
import { createImeGuard } from "./ime-guard.js";
import { flyToPhotoPin, hydratePin, resolvePhotoPinCoords } from "./photo-pin-hydrator.js";

function escHtml(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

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

export function renderPhotoLightboxModal(ui, pin, { apiClient, store, quickPhotoSrc }) {
  const body = document.getElementById("photo-lightbox-body");
  if (!body || !pin) return;
  const openSeq = String((ui._photoLightboxOpenSeq = (ui._photoLightboxOpenSeq || 0) + 1));
  if (body.dataset) { body.dataset.lightboxSeq = openSeq; body.dataset.lightboxPinId = String(pin.pin_id || pin.photo_id || ""); }
  const placeName = (ui.state?.places || []).find((p) => p.place_id === pin.place_id)?.name || pin.place_id;
  const imgSrc = quickPhotoSrc(pin);
  const fbHtml = `<div class="mc-photo-fallback" style="text-align:center;padding:24px;${imgSrc ? "display:none;" : ""}"><div style="font-size:28px;margin-bottom:6px;">📷</div><div style="font-family:var(--mc-font-serif);font-size:16px;">${escHtml(placeName)}</div></div>`;
  body.innerHTML = `<div style="border-radius:var(--mc-r-md);overflow:hidden;aspect-ratio:16/10;background:var(--mc-surface-sunken);display:flex;align-items:center;justify-content:center;color:var(--mc-text-soft);position:relative;"><img id="photo-lightbox-img" ${imgSrc ? `src="${escHtml(imgSrc)}"` : "hidden"} alt="${escHtml(pin.caption || "")}" style="width:100%;height:100%;object-fit:cover;" />${fbHtml}</div><p data-lightbox-caption style="font-family:var(--mc-font-serif);font-size:16px;color:var(--mc-text-strong);">“${escHtml(pin.caption || "")}”</p><div class="mc-hint">📍 ${escHtml(placeName)} · 拍摄于 ${escHtml(String(pin.taken_at || "").replace("T", " ").slice(0, 16))}</div>`;
  const imgEl = body.querySelector("#photo-lightbox-img");
  if (imgEl) imgEl.onerror = () => { if (body.dataset?.lightboxSeq !== openSeq) return; imgEl.hidden = true; const fb = body.querySelector(".mc-photo-fallback"); if (fb) fb.style.display = "block"; };
  if (!imgSrc || !pin.data_url) {
    const hydP = typeof window !== "undefined" && window.MapCompanionPhotoHydrator?.hydratePin ? Promise.resolve(window.MapCompanionPhotoHydrator.hydratePin(pin, apiClient)) : hydratePin(pin, apiClient);
    hydP.then((u) => { if (u && imgEl && body.dataset?.lightboxSeq === openSeq) { imgEl.hidden = false; imgEl.src = u; const fb = body.querySelector(".mc-photo-fallback"); if (fb) fb.style.display = "none"; } }).catch(() => {});
  }
  attachPhotoLightboxActions(body, pin, { apiClient, store, app: ui._photoPinAppRef, onClose: () => ui.closeModal("modal-photo-lightbox"), openSeq });
  ui.openModal("modal-photo-lightbox");
}

export function renderPreviewGateModal(ui, { apiClient, store }) {
  ui._previewOrigin = document.activeElement;
  const mapSlot = document.getElementById("preview-gate-map-slot");
  const portraitSlot = document.getElementById("preview-gate-portrait-slot");
  const tag = document.getElementById("preview-gate-world-tag");
  if (tag) tag.textContent = ui.state?.world?.name || "当前世界";
  if (mapSlot && ui.state) {
    const snapState = ui.state;
    const target = store.target;
    const render = async () => {
      mapSlot.textContent = "正在准备预览…";
      try {
        const module = await import("./custom-world-canvas.js?v=1.3.1");
        if (target === store.target) module.renderCustomWorldPreview(mapSlot, snapState);
      } catch {
        if (target !== store.target) return;
        const retry = document.createElement("button");
        retry.className = "mc-btn";
        retry.textContent = "预览加载失败，重新载入";
        retry.onclick = render;
        mapSlot.replaceChildren(retry);
      }
    };
    void render();
  }
  if (portraitSlot && ui.state) {
    const snap = ui.state.scene_snapshot || {};
    const roleName = snap.role_name || ui.state.world?.role_name || "你的伙伴";
    const avatarSrc = resolveSafeAvatarSrc(ui.state, snap, apiClient);
    portraitSlot.innerHTML = `<div style="display:flex;flex-direction:column;align-items:center;gap:10px;padding:16px;text-align:center;"><div style="width:112px;height:112px;border-radius:50%;overflow:hidden;border:3px solid var(--mc-accent);background:var(--mc-accent-quiet);display:flex;align-items:center;justify-content:center;box-shadow:var(--mc-shadow);">${
      avatarSrc
        ? `<img src="${escHtml(avatarSrc)}" alt="${escHtml(roleName)}" style="width:100%;height:100%;object-fit:cover;" />`
        : `<span style="font-family:var(--mc-font-serif);font-size:36px;font-weight:700;color:var(--mc-accent-ink);">${escHtml(roleMonogram(roleName))}</span>`
    }</div><div style="font-family:var(--mc-font-serif);font-size:15px;font-weight:600;color:var(--mc-text-strong);">${escHtml(roleName)}</div><span class="mc-badge mc-badge-accent">${escHtml(snap.mood_label || "专注")}</span></div>`;
  }
  ui.openModal("modal-preview-gate");
}
