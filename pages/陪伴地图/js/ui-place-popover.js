/**
 * 陪伴地图 · 地图地点操作浮卡渲染器 (ui-place-popover.js)
 * 从 ui-panels.js 拆入 lazy-runtime 块，仅在点击地图地标图钉时按需加载，保持首屏 boot-shell <= 60 KB gz。
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { closeQuickChat, toggleQuickChat } from "./quick-chat-slot.js";
import { isPlaceUndiscovered, stopSelection } from "./journey-planner.js";

function esc(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

export function renderPlacePopoverDom(ui, state, placeOrId, reqTarget = null) {
  if (reqTarget && reqTarget !== store.target) return;
  const pop = document.getElementById("map-place-popover");
  const place = typeof placeOrId === "string"
    ? (state?.places || []).find((p) => p.place_id === placeOrId)
    : placeOrId;
  if (!pop || !place || state.activeView !== "map" || state.selectedPlaceId !== place.place_id) return;
  const qcSlot = document.getElementById("pop-quick-chat-slot");
  pop.classList.add("is-open");
  pop.inert = false;
  if (ui._popQcPlaceId !== place.place_id) closeQuickChat(qcSlot);
  ui._popQcPlaceId = place.place_id;
  document.getElementById("pop-place-name").textContent = place.name || "";
  const isGroup = state.scope === "group";
  const isFog = isPlaceUndiscovered(place, state.world, state.showFog !== false);
  const fogTag = isFog ? " · 待探索迷雾" : ` · 到访 ${place.visit_count ?? 0} 次`;
  const wishSt = isGroup
    ? ""
    : place.wishlist_status ||
      ((place.tags || []).includes("wishlist:visited")
        ? "visited"
        : (place.tags || []).includes("wishlist:want") || place.kind === "wishlist"
          ? "want"
          : "");
  const wishTag = wishSt === "visited" ? " · ✓ 已打卡" : wishSt === "want" ? " · ♡ 愿望清单" : "";
  document.getElementById("pop-place-sub").textContent = `${place.city || place.region_name || ""}${place.subtitle ? ` · ${place.subtitle}` : ""}${fogTag}${wishTag}`;
  document.getElementById("pop-place-desc").textContent = place.summary || place.visual_brief || "";
  const actions = document.getElementById("pop-place-actions");
  const isCurrent = state.scene_snapshot?.place_id === place.place_id;
  const selection = stopSelection(state);
  const isQueued = selection.expected_next_place_id === place.place_id;
  const hasIndoor = Boolean(place.indoor_space_id || (state.indoor_spaces || []).some((s) => s.is_mobile_base));
  const wishBtnLabel = wishSt === "want" ? "✓ 打卡愿望" : wishSt === "visited" ? "✓ 已打卡 · 移出愿望" : "♡ 想去";
  const wishNextAct = wishSt === "want" ? "checkin" : wishSt === "visited" ? "remove" : "add";
  const hasCoords = Number.isFinite(Number(place.lat)) && Number.isFinite(Number(place.lng)) && state.world?.mode !== "custom";
  const isEditing = Boolean(state.workshopEditMode);
  actions.innerHTML = `${!isCurrent ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="pop-btn-travel">前往这里</button><button type="button" class="mc-btn mc-btn-sm ${isQueued ? "is-active" : ""}" id="pop-btn-queue-next">${isQueued ? "已预约下一站" : "预约下一站"}</button>` : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="pop-btn-scene">此刻场景</button>`}<button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="pop-btn-quick-chat">💬 聊这里</button>${!isGroup ? `<button type="button" class="mc-btn mc-btn-sm${wishSt ? " is-active" : ""}" id="pop-btn-wishlist" data-wishlist-status="${esc(wishSt)}">${wishBtnLabel}</button>` : ""}${hasIndoor ? `<button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="pop-btn-indoor">进屋平面</button>` : ""}<button type="button" class="mc-btn mc-btn-sm" id="pop-btn-photo">钉照片</button>${hasCoords ? `<button type="button" class="mc-btn mc-btn-sm" id="pop-btn-ext-nav">🧭 导航</button>` : ""}<button type="button" class="mc-btn mc-btn-sm ${isEditing ? "is-active" : "mc-btn-quiet"}" id="pop-btn-drag-edit" title="在地图上拖拽调整地标与居所位置">${isEditing ? "✓ 完成拖移" : "✋ 拖移位置"}</button>`;
  if (isGroup) {
    for (const id of ["travel", "queue-next", "wishlist", "photo", "drag-edit", "quick-chat"]) {
      actions.querySelector("#pop-btn-" + id)?.remove();
    }
  }
  const chatTarget = store.target;
  actions.querySelector("#pop-btn-travel")?.addEventListener("click", () => ui.callbacks.onStartTravel?.(place.place_id));
  actions.querySelector("#pop-btn-queue-next")?.addEventListener("click", () => ui.callbacks.onQueueNextStop?.(isQueued ? null : place.place_id, { clear: isQueued, selection }));
  actions.querySelector("#pop-btn-scene")?.addEventListener("click", () => ui.callbacks.onSwitchView?.("scene"));
  actions.querySelector("#pop-btn-indoor")?.addEventListener("click", () => ui.callbacks.onEnterIndoor?.(place));
  actions.querySelector("#pop-btn-photo")?.addEventListener("click", () => ui.openAddPhotoModal(place.place_id));
  actions.querySelector("#pop-btn-wishlist")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    if (chatTarget !== store.target || !button.isConnected || button.disabled) return;
    button.disabled = true;
    try { await ui.callbacks.onManageWishlist?.(place, wishNextAct); }
    finally { button.disabled = false; }
  });
  actions.querySelector("#pop-btn-ext-nav")?.addEventListener("click", () => ui.callbacks.onOpenExternalNavigation?.(place));
  actions.querySelector("#pop-btn-drag-edit")?.addEventListener("click", () => ui.toggleWorkshopDragEdit());
  actions.querySelector("#pop-btn-quick-chat")?.addEventListener("click", (event) => {
    if (chatTarget !== store.target || !event.currentTarget.isConnected || store.state.selectedPlaceId !== place.place_id) return;
    const ctx = { surface: "landmark", landmark_id: place.place_id, landmark_name: place.name, place_name: place.name, city: place.city || "", lat: place.lat, lng: place.lng, summary: place.summary || "" };
    if (ui.callbacks.onOpenQuickChat?.(ctx) || !qcSlot) return;
    void toggleQuickChat(qcSlot, event.currentTarget, () => import("./quick-chat-composer.js?v=1.3.2"), {
      context: ctx, apiClient, store, placeholder: `就「${place.name}」聊两句…`, onToast: (m, t) => ui.toast(m, t),
    });
  });
}
