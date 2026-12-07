/**
 * 陪伴地图 v2.5 · 记忆胶囊详情模态窗 (MemoryCapsuleModal)
 * ----------------------------------------------------------------------------
 * 将侧栏与「此刻场景」抽屉中的 `.mc-memory-card` 升级为完整可点击卡片，打开详情弹窗：
 * - 完整未截断正文、来源徽章（🧠 记忆陪伴联动 vs 📍 本地封存）、隐私标签与时间戳
 * - 城市 / 地点 / 房间 / 家具 / 情绪标签
 * - 关联场景画作缩略图（支持点击放大预览或直达旅途手账画册）
 * - 快捷动作：📍 定位此地 · 🖼️ 打开此刻场景 · 📋 复制内容 · 🗑️ 删除（仅本地封存胶囊）
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { navigateToMemoryGalaxy } from "./ecosystem-bridge.js";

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
  const matchedAlbum =
    (albumEntryId && albums.find((a) => a && a.entry_id === albumEntryId)) ||
    (placeId && albums.find((a) => a && a.place_id === placeId)) ||
    null;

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
    this._zoomOpen = false;
  }

  async open(rawMemory) {
    if (typeof document === "undefined" || !rawMemory) return;
    const modal = document.getElementById("modal-memory-detail");
    const body = document.getElementById("memory-detail-body");
    const titleEl = document.getElementById("memory-detail-title");
    if (!modal || !body) return;

    const vm = normalizeCapsuleViewModel(rawMemory, store.state, { apiClient });
    this._current = vm;

    if (titleEl) titleEl.textContent = vm.title;
    this._renderBody(body, vm);
    this.app?.ui?.openModal?.("modal-memory-detail");

    // In Dashboard sandboxed iframe without direct loopback, hydrate immutable art_key / cache_key
    // as data_url via bridge BEFORE rendering any <img> tag (zero relative ./api/ 404s).
    const artLookupKey = vm.artKey || vm.cacheKey;
    const needsBridgeArt = Boolean(
      apiClient.isDashboardHost &&
        artLookupKey &&
        (!vm.imageUrl || (!vm.imageUrl.startsWith("data:") && !apiClient.directLoopbackBase))
    );
    if (needsBridgeArt) {
      try {
        const res = await apiClient.getSceneArtData(artLookupKey);
        if (res?.data_url && this._current === vm) {
          vm.imageUrl = res.data_url;
          this._renderBody(body, vm);
        }
      } catch (_) {
        /* keep fallback gracefully without emitting 404 */
      }
    }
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

      ${
        vm.imageUrl
          ? `
        <div class="mc-mem-art-card">
          <button type="button" class="mc-mem-art-thumb-btn" id="btn-mem-art-zoom" title="点击放大查看场景留影">
            <img src="${esc(vm.imageUrl)}" alt="${esc(vm.title)}" class="mc-mem-art-img" />
            <span class="mc-mem-art-badge">🖼️ 关联场景画作 · 点击放大</span>
          </button>
          <div class="mc-mem-art-actions">
            <button type="button" class="mc-btn mc-btn-xs" id="btn-mem-open-album">📮 在旅途手账中查看</button>
          </div>
        </div>
      `
          : ""
      }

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

    let qcHandle = null;
    body.querySelector("#btn-mem-quick-chat")?.addEventListener("click", async () => {
      const ctx = {
        surface: "memory_capsule",
        capsule_id: vm.id,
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
      const slot = body.querySelector("#mem-quick-chat-slot");
      if (!slot) return;
      if (qcHandle && !slot.hidden) {
        qcHandle.destroy();
        qcHandle = null;
        return;
      }
      const mod = await import("./quick-chat-composer.js");
      qcHandle = mod.mountInlineQuickChat(slot, {
        context: ctx,
        apiClient,
        store,
        placeholder: `聊聊「${vm.title || vm.placeName}」这段回忆…`,
        onToast: (m, t) => this.app?.ui?.toast?.(m, t),
      });
      qcHandle?.focus?.();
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
        { onToast: (m, t, d) => this.app?.ui?.toast?.(m, t, d) }
      );
    });

    body.querySelector("#btn-mem-open-album")?.addEventListener("click", () => {
      this.app?.ui?.closeModal?.("modal-memory-detail");
      this.app?.travelAlbum?.open?.({ focusEntryId: vm.albumEntryId || null });
    });

    body.querySelector("#btn-mem-art-zoom")?.addEventListener("click", () => {
      this.app?.ui?.openPhotoLightbox?.({
        place_id: vm.placeId,
        caption: vm.title,
        taken_at: vm.createdDisplay,
        thumb_ref: vm.imageUrl,
        data_url: vm.imageUrl,
      });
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

    body.querySelector("#btn-mem-delete")?.addEventListener("click", async () => {
      if (!vm.id || !vm.canDelete) return;
      const btn = body.querySelector("#btn-mem-delete");
      if (btn) btn.disabled = true;
      try {
        await apiClient.deleteMemory(vm.id);
        const nextLocal = (store.state.place_memories || []).filter(
          (item) => (item.memory_id || item.id) !== vm.id
        );
        const nextCaps = (store.state.memory_capsules || []).filter(
          (item) => (item.memory_id || item.id) !== vm.id
        );
        store.set(
          { place_memories: nextLocal, memory_capsules: nextCaps },
          "memory_deleted"
        );
        this.app?.ui?.closeModal?.("modal-memory-detail");
        this.app?.ui?.toast?.("已删除该本地记忆胶囊");
      } catch (err) {
        if (btn) btn.disabled = false;
        this.app?.ui?.toast?.(err?.message || "删除记忆胶囊失败", "risk");
      }
    });
  }
}
