/**
 * 陪伴地图 v2.5 · 记忆胶囊详情模态窗 (MemoryCapsuleModal)
 * ----------------------------------------------------------------------------
 * 将侧栏与「此刻场景」抽屉中的 `.mc-memory-card` 升级为完整可点击卡片，打开详情弹窗：
 * - 完整未截断正文、来源徽章（🧠 记忆陪伴联动 vs 📍 本地封存）、隐私标签与时间戳
 * - 城市 / 地点 / 房间 / 家具 / 情绪标签
 * - 关联场景画作缩略图（支持点击放大预览或直达旅途手账画册）
 * - 快捷动作：📍 定位此地 · 🖼️ 打开此刻场景 · 📋 复制内容 · 🗑️ 删除（仅本地封存胶囊）
 */

import { toggleQuickChat, closeQuickChat } from "./quick-chat-slot.js";
import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { applyMemoryChange, memoryKey, memoryVisible } from "./memory-records.js";
import { navigateToMemoryGalaxy } from "./ecosystem-bridge.js";
import { describe, reviewDialog } from "./review-dialog.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 纯函数：格式化记忆胶囊视图模型，补全地点名、隐私文案、来源徽章与关联场景画作。
 */
export function normalizeCapsuleViewModel(mem = {}, state = {}, options = {}) {
  const m = mem && typeof mem === "object" ? mem : {};
  const meta = m.metadata && typeof m.metadata === "object" ? m.metadata : {};
  const places = Array.isArray(state?.places) ? state.places : [];
  const albums = Array.isArray(state?.album_entries) ? state.album_entries : [];
  const api = options?.apiClient || apiClient;
  const isDashboard = Boolean(api?.isDashboardHost);
  const isOpaque =
    typeof window !== "undefined" &&
    (window.origin === "null" ||
      window.location?.origin === "null" ||
      window.location?.protocol === "about:" ||
      window.location?.protocol === "blob:");
  const directLoopback = String(api?.directLoopbackBase || "").trim().replace(/\/+$/, "");

  const placeId = String(m.place_id || meta.geo_place_id || "").trim();
  const matchedPlace = places.find((p) => p && p.place_id === placeId) || null;
  const placeName =
    String(m.place_name || meta.geo_place_name || matchedPlace?.name || "").trim() || "共同记忆";
  const city = String(m.city || meta.geo_city || matchedPlace?.city || "").trim();
  const roomName = String(m.room_name || meta.room_name || "").trim();
  const furniture = String(m.furniture || meta.furniture || "").trim();
  const emotion = String(m.emotion || meta.emotion || meta.mood_label || "").trim();
  const isLive = m.source === "memory_companion";
  const visibility = String(m.visibility || "private_pair").trim().toLowerCase();
  const isPrivate = visibility !== "public";
  const canDelete = Boolean(!isLive && (m.can_delete !== false) && (m.memory_id || m.id));

  const albumEntryId = String(m.album_entry_id || meta.album_entry_id || "").trim();
  const candidates = albums.filter(entry => {
    if (!entry || (entry.world_id && entry.world_id !== state.world?.world_id) ||
        (entry.role_id && entry.role_id !== state.world?.role_id) || (entry.place_id && placeId && entry.place_id !== placeId)) return false;
    if (albumEntryId) return entry.entry_id === albumEntryId;
    const key = m.art_key || meta.art_key || m.cache_key || meta.cache_key;
    return key && (key === entry.art_key || key === entry.cache_key);
  });
  const matchedAlbum = candidates.length === 1 ? candidates[0] : null;

  const artKey = String(m.art_key || meta.art_key || matchedAlbum?.art_key || "").trim();
  const cacheKey = String(m.cache_key || meta.cache_key || matchedAlbum?.cache_key || "").trim();
  const rawImageUrl = String(
    m.data_url ||
      m.image_url ||
      meta.image_url ||
      matchedAlbum?.data_url ||
      matchedAlbum?.image_url ||
      (artKey ? `./api/scene/art/${artKey}` : cacheKey ? `./api/scene/art/${cacheKey}` : "")
  ).trim();
  let imageUrl = rawImageUrl;
  if ((isDashboard || isOpaque) && /^\.?\/api\//i.test(rawImageUrl)) {
    imageUrl = directLoopback ? `${directLoopback}/${rawImageUrl.replace(/^\.?\//, "")}` : "";
  }

  const fullText = String(m.content || m.summary || "").trim();
  const title = String(m.title || (isLive ? "共度记忆" : "地点记忆")).trim();
  const createdRaw = String(m.created_at || "").trim();
  const createdDisplay = createdRaw ? createdRaw.replace("T", " ").slice(0, 16) : "时间未知";

  return {
    id: String(m.memory_id || m.id || "").trim(),
    title,
    fullText,
    source: isLive ? "memory_companion" : "local",
    sourceLabel: isLive ? "🧠 记忆陪伴联动" : "📍 本地封存",
    isLive,
    visibility,
    privacyLabel: isPrivate ? "🔒 私密双人" : "🌐 公开可见",
    createdDisplay,
    placeId,
    placeName,
    city,
    roomName,
    furniture,
    emotion,
    albumEntryId: matchedAlbum?.entry_id || albumEntryId,
    artKey,
    cacheKey,
    imageUrl,
    canDelete,
  };
}

export class MemoryCapsuleModal {
  constructor(app) {
    this.app = app;
    this._current = null;
    store.subscribe((state, reason) => {
      const vm = this._current;
      if (!vm) return;
      if (this._target !== store.target || !memoryVisible(vm, store.target)) {
        this.close();
        this.app.ui.closeModal("modal-memory-detail");
        return;
      }
      if (reason !== "memory_added") return;
      const match = state.place_memories.find(memory => memoryKey(memory) === memoryKey(vm));
      if (!match) return;
      vm.title = match.title || vm.title;
      vm.fullText = match.content || match.summary || vm.fullText;
      const title = document.getElementById("memory-detail-title");
      const content = document.querySelector("#memory-detail-body .mc-mem-detail-content");
      if (title) title.textContent = vm.title;
      if (content) content.textContent = vm.fullText;
    });
  }

  close() {
    this._current = null;
    closeQuickChat(this._chatSlot);
    this._chatSlot = null;
    this._watch?.disconnect();
    this._watch = null;
  }

  async open(rawMemory) {
    if (typeof document === "undefined" || !rawMemory) return;
    const modal = document.getElementById("modal-memory-detail");
    const body = document.getElementById("memory-detail-body");
    const titleEl = document.getElementById("memory-detail-title");
    if (!modal || !body) return;

    this.close();
    const target = this._target = store.target;
    if (!memoryVisible(rawMemory, target)) return;
    const vm = normalizeCapsuleViewModel(rawMemory, store.state, { apiClient });
    this._current = vm;

    if (titleEl) titleEl.textContent = vm.title;
    this._renderBody(body, vm);
    this.app?.ui?.openModal?.("modal-memory-detail");

    if (typeof MutationObserver !== "undefined") {
      this._watch = new MutationObserver(() => {
        if (!modal.classList.contains("is-open")) this.close();
      });
      this._watch.observe(modal, { attributes: true, attributeFilter: ["class"] });
    }
    const live = () => this._current === vm && target === store.target;
    if (vm.albumEntryId && !vm.imageUrl && !vm.artKey && !vm.cacheKey) {
      try {
        const response = await apiClient.listAlbum({ ...target, entry_id: vm.albumEntryId, data: "1" });
        if (!live()) return;
        const matches = response?.entries?.filter(item => item.entry_id === vm.albumEntryId) || [];
        if (matches.length === 1) Object.assign(vm, normalizeCapsuleViewModel(rawMemory, { ...store.state, album_entries: matches }));
      } catch {
        if (live()) this.app.ui.toast("关联手账暂时无法载入。", "warn");
      }
    }
    const key = vm.artKey || vm.cacheKey;
    if (apiClient.isDashboardHost && key && !vm.imageUrl.startsWith("data:")) {
      try {
        const res = await apiClient.getSceneArtData(key, target);
        if (!live()) return;
        if (res?.data_url) vm.imageUrl = res.data_url;
      } catch {
        if (live()) this.app.ui.toast("关联图片暂时无法载入。", "warn");
      }
    }
    if (live()) this._renderArt(body, vm);
  }

  _renderArt(body, vm) {
    const slot = body.querySelector(".mc-mem-art-slot");
    if (!slot) return;
    if (!vm.imageUrl && !vm.albumEntryId) return;
    slot.innerHTML = `
      <div class="mc-mem-art-card">
        ${vm.imageUrl ? `<button type="button" class="mc-mem-art-thumb-btn" id="btn-mem-art-zoom" title="点击放大查看场景留影">
          <img src="${esc(vm.imageUrl)}" alt="${esc(vm.title)}" class="mc-mem-art-img" />
          <span class="mc-mem-art-badge">关联场景画作 · 点击放大</span>
        </button>` : '<span class="mc-hint">暂时没有可显示的关联图片。</span>'}
        ${vm.albumEntryId ? '<button type="button" class="mc-btn mc-btn-sm" id="btn-mem-open-album">在旅途手账中查看</button>' : ""}
      </div>`;
    slot.querySelector("#btn-mem-open-album")?.addEventListener("click", () => {
      if (this._current !== vm) return;
      this.app.ui.closeModal("modal-memory-detail");
      this.app.travelAlbum.open({ focusEntryId: vm.albumEntryId });
    });
    slot.querySelector("#btn-mem-art-zoom")?.addEventListener("click", () => {
      if (this._current !== vm) return;
      this.app.ui.openPhotoLightbox({ place_id: vm.placeId, caption: vm.title,
        taken_at: vm.createdDisplay, thumb_ref: vm.imageUrl, data_url: vm.imageUrl });
    });
  }

  _renderBody(body, vm) {
    const tags = [
      vm.city ? `🏙️ ${vm.city}` : "",
      vm.placeName ? `📍 ${vm.placeName}` : "",
      vm.roomName ? `🏠 ${vm.roomName}` : "",
      vm.furniture ? `🪑 ${vm.furniture}` : "",
      vm.emotion ? `✨ ${vm.emotion}` : "",
    ].filter(Boolean);

    body.innerHTML = `
      <div class="mc-mem-detail-badges">
        <span class="mc-badge ${vm.isLive ? "mc-badge-ok" : "mc-badge-accent"}">${esc(vm.sourceLabel)}</span>
        <span class="mc-badge">${esc(vm.privacyLabel)}</span>
        <span class="mc-mem-detail-time">🕒 ${esc(vm.createdDisplay)}</span>
      </div>

      ${
        tags.length
          ? `<div class="mc-mem-detail-tags">${tags.map((t) => `<span class="mc-mem-tag">${esc(t)}</span>`).join("")}</div>`
          : ""
      }

      <div class="mc-mem-detail-content">${esc(vm.fullText || "（暂无详细内容）")}</div>

      <div class="mc-mem-art-slot"></div>

      <div class="mc-mem-detail-actions">
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-mem-quick-chat">💬 聊这段回忆</button>
        ${
          vm.placeId
            ? `<button type="button" class="mc-btn mc-btn-sm" id="btn-mem-locate">📍 定位此地</button>
               <button type="button" class="mc-btn mc-btn-sm" id="btn-mem-scene">🖼️ 打开此刻场景</button>`
            : ""
        }
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-mem-galaxy" title="在记忆星图中查看关联记忆节点">✦ 在星图中查看</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-mem-copy">📋 复制内容</button>
        ${
          vm.canDelete
            ? `<button type="button" class="mc-btn mc-btn-sm mc-btn-danger" id="btn-mem-delete" style="margin-left:auto;">🗑️ 删除</button>`
            : ""
        }
      </div>
      <div class="mc-qc-slot" id="mem-quick-chat-slot" hidden></div>
    `;

    const target = store.target;
    body.querySelector("#btn-mem-quick-chat")?.addEventListener("click", event => {
      if (this._current !== vm || target !== store.target) return;
      const ctx = {
        surface: "memory_capsule",
        capsule_id: vm.id,
        source: vm.source,
        title: vm.title,
        snippet: vm.fullText.slice(0, 240),
        place_id: vm.placeId,
        landmark_id: vm.placeId,
        landmark_name: vm.placeName,
        place_name: vm.placeName,
        city: vm.city,
        room_name: vm.roomName,
      };
      if (this.app?.mobileUx?.bridge?.openQuickChat?.(ctx)) return;
      this._chatSlot = body.querySelector("#mem-quick-chat-slot");
      void toggleQuickChat(this._chatSlot, event.currentTarget, () => import("./quick-chat-composer.js?v=1.1.0"), {
        context: ctx,
        apiClient,
        store,
        placeholder: `聊聊「${vm.title || vm.placeName}」这段回忆…`,
        onToast: (m, t) => this.app?.ui?.toast?.(m, t),
      });
    });

    body.querySelector("#btn-mem-locate")?.addEventListener("click", () => {
      this.app?.ui?.closeModal?.("modal-memory-detail");
      if (vm.placeId) this.app?.focusPlaceById?.(vm.placeId);
    });

    body.querySelector("#btn-mem-scene")?.addEventListener("click", () => {
      this.app?.ui?.closeModal?.("modal-memory-detail");
      this.app?.switchView?.("scene");
    });

    body.querySelector("#btn-mem-galaxy")?.addEventListener("click", () => {
      navigateToMemoryGalaxy(
        {
          geo_place_id: vm.placeId,
          place_name: vm.placeName,
          memory_id: vm.id,
          world_id: store.state?.world?.world_id || "",
        },
        { state: store.state, apiClient, onToast: (m, t, d) => this.app?.ui?.toast?.(m, t, d) }
      );
    });

    body.querySelector("#btn-mem-copy")?.addEventListener("click", async () => {
      const text = `${vm.title}\n${vm.fullText}`;
      try {
        if (navigator?.clipboard?.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
        }
        this.app?.ui?.toast?.("已复制记忆胶囊内容");
      } catch (_) {
        this.app?.ui?.toast?.("复制失败，请手动选中文本复制", "warn");
      }
    });

    body.querySelector("#btn-mem-delete")?.addEventListener("click", () => {
      if (!vm.id || !vm.canDelete || this._current !== vm || target !== store.target) return;
      const review = reviewDialog("删除这条回忆？", target);
      describe(review.fields, vm.title, "strong");
      describe(review.fields, "将删除所选的本地回忆。如已关联长期记忆，还会请求同步删除。");
      review.next("删除回忆", async live => {
        if (this._current !== vm) return review.dialog.close();
        const result = await apiClient.deleteMemory(vm.id, target);
        if (!live()) return;
        if (!result?.deleted || result.memory_id !== vm.id) throw new Error("尚未确认删除，请刷新核对。");
        applyMemoryChange(store, vm, true);
        review.dialog.close();
        if (this._current === vm) this.app.ui.closeModal("modal-memory-detail");
        this.app.ui.toast("已删除本地回忆。");
      }, "正在删除…", true);
    });
  }
}
