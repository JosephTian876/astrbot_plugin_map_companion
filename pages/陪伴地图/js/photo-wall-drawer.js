/**
 * 陪伴地图 v2.4.1 · 统一「地点照片墙」侧滑抽屉 (Unified Photo Wall Drawer)
 * ----------------------------------------------------------------------------
 * - 统一拉取 `GET /api/photos`（融合手动上传的地点照片钉 + 旅途手账 AI 场景画作），
 *   并在 AstrBot 沙盒 iframe 中自动按 `data_url` / `photos/data/<photo_key>` / `scene/art-data/<cache_key>`
 *   安全解码呈现，绝不出现裂图。
 * - 支持按城市筛选、一键飞往拍摄地点、点击看高清灯箱；当照片墙为空时展示温润引导空态，
 *   支持一键「📷 上传 / 绘制地点照片」或「✨ 绘制此刻实景画」。
 */

import { apiClient } from "./api-client.js";
import { resolveTransitModeMeta } from "./mc-icons.js";
import { flyToPhotoPin, parseCoordPair } from "./photo-pin-hydrator.js";
import { store } from "./state-store.js";
import { createImeGuard } from "./ime-guard.js";

const MAX_WALL_CACHE = 96;

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function photoMatchesTarget(raw, target) {
  if (!target || !raw) return true;
  if (raw.scope && target.scope && raw.scope !== target.scope) return false;
  if (raw.role_id && target.role_id && raw.role_id !== target.role_id) return false;
  if (raw.world_id && target.world_id && raw.world_id !== target.world_id) return false;
  return true;
}

/**
 * 合并服务端统一照片列表与本地 state.photo_pins / state.album_entries，按来源与原编号去重并保留不可变原作标识。
 */
export function normalizeUnifiedPhotos(apiPhotos = [], localPins = [], albumEntries = [], placeMap = new Map(), { target = null } = {}) {
  const byId = new Map();
  const albumEntryIds = new Set();

  const pushItem = (raw) => {
    if (!raw || typeof raw !== "object" || !photoMatchesTarget(raw, target)) return;
    const rawEntryId = String(raw.entry_id || "").trim();
    const rawId = String(raw.photo_id || raw.pin_id || rawEntryId || "").trim();
    if (!rawId) return;
    const source = raw.source === "album" ? "album" : "upload";
    const id = source === "album" && rawEntryId && albumEntryIds.has(rawEntryId)
      ? rawEntryId
      : rawId;
    const place = raw.place_id ? placeMap.get(raw.place_id) : null;
    const ownCoord = parseCoordPair(raw.lat, raw.lng);
    const fallbackCoord = ownCoord ? null : parseCoordPair(place?.lat, place?.lng);
    const coord = ownCoord || fallbackCoord;
    const srcCandidate = String(raw.data_url || raw.image_url || raw.thumb_ref || "").trim();
    if (!srcCandidate && !raw.photo_key && !raw.art_key && !raw.cache_key) return;

    const item = {
      photo_id: id,
      pin_id: source === "album" ? "" : (raw.pin_id || id),
      entry_id: rawEntryId || (source === "album" ? id.replace(/^album:/, "") : ""),
      place_id: raw.place_id || "",
      place_name: String(raw.place_name || place?.name || "旅途地点").replace(/\s*\([^)]*\)/g, ""),
      city: String(raw.city || place?.city || place?.region_name || "").trim(),
      lat: coord ? coord.lat : null,
      lng: coord ? coord.lng : null,
      en_route: Boolean(raw.en_route),
      transit_mode: String(raw.transit_mode || raw.active_leg_mode || raw.mode || "").trim(),
      image_url: String(raw.image_url || raw.thumb_ref || "").trim(),
      data_url: String(raw.data_url || "").trim(),
      photo_key: String(raw.photo_key || "").trim(),
      art_key: String(raw.art_key || "").trim(),
      cache_key: String(raw.cache_key || "").trim(),
      etag: String(raw.etag || "").trim(),
      role_id: String(raw.role_id || target?.role_id || ""),
      world_id: String(raw.world_id || target?.world_id || ""),
      scope: String(raw.scope || target?.scope || ""),
      caption: String(raw.caption || raw.mood_summary || raw.place_name || "地点留影").trim(),
      source,
      created_at: String(raw.created_at || raw.taken_at || "").trim(),
    };
    if (source === "album" && item.entry_id) albumEntryIds.add(item.entry_id);
    const prev = byId.get(id);
    if (!prev || (!prev.data_url && item.data_url)) {
      byId.set(id, { ...(prev || {}), ...item });
    }
  };

  for (const p of Array.isArray(apiPhotos) ? apiPhotos : []) pushItem(p);
  for (const pin of Array.isArray(localPins) ? localPins : []) {
    pushItem({ ...pin, photo_id: pin.photo_id || pin.pin_id, source: "upload" });
  }
  for (const alb of Array.isArray(albumEntries) ? albumEntries : []) {
    if (!alb || !(alb.data_url || alb.image_url || alb.art_key || alb.cache_key)) continue;
    const eid = String(alb.entry_id || "").trim();
    if (eid && (byId.has(eid) || albumEntryIds.has(eid))) {
      const existing = byId.get(eid);
      if (existing && !existing.data_url && alb.data_url) existing.data_url = alb.data_url;
      continue;
    }
    pushItem({
      photo_id: eid ? `album:${eid}` : `album:${alb.art_key || alb.cache_key}`,
      entry_id: eid,
      place_id: alb.place_id || "",
      place_name: alb.place_name || "",
      city: alb.city || "",
      lat: alb.lat,
      lng: alb.lng,
      image_url: alb.image_url || "",
      data_url: alb.data_url || "",
      art_key: alb.art_key || "",
      cache_key: alb.cache_key || "",
      etag: alb.etag || "",
      role_id: alb.role_id || "",
      world_id: alb.world_id || "",
      transit_mode: alb.transit_mode || alb.active_leg_mode || alb.mode || "",
      caption: alb.caption || `${alb.place_name || "此刻场景"} · ${alb.mood_label || ""}`.trim(),
      source: "album",
      created_at: alb.created_at || "",
    });
  }

  return [...byId.values()].sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
}

export class PhotoWallDrawerController {
  constructor(app) {
    this.app = app;
    this.isOpen = false;
    this.activeCity = "all";
    this._loading = false;
    this._loadSeq = 0;
    this._target = null;
    this._resolvedCache = new Map();
    this._drawerEl = null;
    this._itemsById = new Map();
    this._editingId = null;
    this._editSeq = 0;
  }

  _cachePut(key, val) {
    if (!key || !val) return;
    if (this._resolvedCache.has(key)) this._resolvedCache.delete(key);
    this._resolvedCache.set(key, val);
    while (this._resolvedCache.size > MAX_WALL_CACHE) {
      const oldest = this._resolvedCache.keys().next().value;
      if (oldest === undefined) break;
      this._resolvedCache.delete(oldest);
    }
  }

  _itemCacheKey(item) {
    return [
      item.world_id || store.state.world?.world_id || "",
      item.role_id || store.state.world?.role_id || "",
      item.photo_id || "",
      item.photo_key || item.art_key || item.cache_key || "",
    ].join("|");
  }

  _resetForTarget(target) {
    this._target = target;
    this._loadSeq += 1;
    this._loading = false;
    this._editingId = null;
    this.activeCity = "all";
    this._resolvedCache.clear();
    this._itemsById.clear();
  }

  async open({ focusPlaceId = null } = {}) {
    if (this._target !== store.target) this._resetForTarget(store.target);
    this.isOpen = true;
    store.set({ photoWallOpen: true, showPhotos: true }, "photo_wall_open");
    this._ensureDom();
    if (focusPlaceId) {
      const p = store.getPlaceById(focusPlaceId);
      if (p?.city) this.activeCity = p.city;
    }
    this._drawerEl.hidden = false;
    this._drawerEl.classList.add("is-open");
    this.render(store.state);
    await this.refresh({ silent: true });
  }

  close() {
    this.isOpen = false;
    this._loadSeq += 1;
    this._editingId = null;
    this._resolvedCache.clear();
    store.set({ photoWallOpen: false }, "photo_wall_close");
    if (this._drawerEl) {
      this._drawerEl.classList.remove("is-open");
      this._drawerEl.hidden = true;
    }
  }

  async toggle() {
    if (this.isOpen) {
      this.close();
    } else {
      await this.open();
    }
  }

  async refresh({ silent = false } = {}) {
    const target = store.target;
    if (this._target !== target) this._resetForTarget(target);
    const seq = ++this._loadSeq;
    this._loading = true;
    if (this.isOpen) this.render(store.state);
    try {
      const res = await apiClient.listUnifiedPhotos({
        world_id: target.world_id || store.state.world?.world_id,
        role_id: target.role_id || store.state.world?.role_id,
        data: apiClient.isDashboardHost ? "1" : "",
      });
      if (seq !== this._loadSeq || target !== store.target) return;
      const list = Array.isArray(res?.photos) ? res.photos : Array.isArray(res?.items) ? res.items : [];
      const placeMap = new Map((store.state.places || []).map((p) => [p.place_id, p]));
      const unified = normalizeUnifiedPhotos(list, store.state.photo_pins, store.state.album_entries, placeMap, { target });
      store.set({ unified_photos: unified }, "unified_photos_loaded");
      if (apiClient.isDashboardHost) {
        this._hydrateBridgeImages(unified, seq, target);
      }
      if (!silent) {
        this.app?.ui?.toast?.(unified.length ? `照片墙已同步 · 共 ${unified.length} 张留影` : "地点照片墙暂空，可一键上传或绘制首张地点照片");
      }
    } catch (_) {
      if (seq !== this._loadSeq || target !== store.target) return;
      const placeMap = new Map((store.state.places || []).map((p) => [p.place_id, p]));
      const unified = normalizeUnifiedPhotos([], store.state.photo_pins, store.state.album_entries, placeMap, { target });
      store.set({ unified_photos: unified }, "unified_photos_fallback");
    } finally {
      if (seq === this._loadSeq && target === store.target) {
        this._loading = false;
        if (this.isOpen) this.render(store.state);
      }
    }
  }

  async _hydrateBridgeImages(items = [], seq = this._loadSeq, target = store.target) {
    const reqParams = { role_id: target.role_id || undefined, world_id: target.world_id || undefined };
    for (const item of items.slice(0, 12)) {
      if (seq !== this._loadSeq || target !== store.target || !this.isOpen) return;
      const ck = this._itemCacheKey(item);
      if (item.data_url || this._resolvedCache.has(ck)) continue;
      try {
        let dataUrl = "";
        if (item.photo_key) {
          const r = await apiClient.getPhotoPinData(item.photo_key, reqParams);
          dataUrl = r?.data_url || "";
        } else if (item.art_key) {
          const r = await apiClient.getSceneArtData(item.art_key, reqParams);
          dataUrl = r?.data_url || "";
        } else if (item.cache_key) {
          const r = await apiClient.getSceneArtData(item.cache_key, reqParams);
          dataUrl = r?.data_url || "";
        }
        if (seq !== this._loadSeq || target !== store.target || !this.isOpen) return;
        if (dataUrl) {
          this._cachePut(ck, dataUrl);
          this._patchCardThumb(item, dataUrl);
        }
      } catch (_) {
        /* 无原作时不借新图，保留占位 */
      }
    }
  }

  _patchCardThumb(item, dataUrl) {
    const grid = this._drawerEl?.querySelector(".mc-pw-grid");
    if (!grid) return;
    const card = Array.from(grid.children).find((n) => n.dataset?.pwId === item.photo_id);
    const thumbBtn = card?.querySelector(".mc-pw-thumb-btn");
    if (!thumbBtn) return;
    const existingImg = thumbBtn.querySelector(".mc-pw-thumb-img");
    if (existingImg) {
      if (existingImg.src !== dataUrl) existingImg.src = dataUrl;
      return;
    }
    const placeholder = thumbBtn.querySelector(".mc-pw-thumb-placeholder");
    if (placeholder) {
      const img = document.createElement("img");
      img.className = "mc-pw-thumb-img";
      img.src = dataUrl;
      img.alt = item.caption || item.place_name || "地点留影";
      img.loading = "lazy";
      placeholder.replaceWith(img);
    }
  }

  _resolveImgSrc(item) {
    if (!item) return "";
    if (item.data_url) return item.data_url;
    const ck = this._itemCacheKey(item);
    if (this._resolvedCache.has(ck)) return this._resolvedCache.get(ck);
    if (!apiClient.isDashboardHost && item.image_url) return item.image_url;
    return "";
  }

  _ensureDom() {
    if (this._drawerEl || typeof document === "undefined") return;
    const host = document.getElementById("mc-app") || document.body;
    const aside = document.createElement("aside");
    aside.className = "mc-photo-wall-drawer";
    aside.id = "photo-wall-drawer";
    aside.setAttribute("role", "dialog");
    aside.setAttribute("aria-label", "地点照片墙");
    aside.hidden = true;
    aside.innerHTML = `
      <div class="mc-pw-head">
        <div class="mc-pw-title-row">
          <h2 class="mc-pw-title">📷 地点照片墙</h2>
          <span class="mc-badge mc-badge-accent" id="photo-wall-count">0 张</span>
        </div>
        <div class="mc-pw-head-actions">
          <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-pw-upload">＋ 上传 / 绘制</button>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" id="btn-pw-close" aria-label="关闭照片墙">✕</button>
        </div>
      </div>
      <div class="mc-pw-filters" id="photo-wall-filters" role="tablist" aria-label="按城市筛选照片"></div>
      <div class="mc-pw-body" id="photo-wall-body"></div>
    `;
    host.appendChild(aside);
    this._drawerEl = aside;

    aside.querySelector("#btn-pw-close")?.addEventListener("click", () => this.close());
    aside.querySelector("#btn-pw-upload")?.addEventListener("click", () => {
      this.app?.ui?.openAddPhotoModal?.(store.state.scene_snapshot?.place_id);
    });
  }

  _createCardEl(item) {
    const article = document.createElement("article");
    article.className = "mc-pw-card";
    article.dataset.pwId = item.photo_id;
    const imgSrc = this._resolveImgSrc(item);
    const srcTag = item.en_route ? `${resolveTransitModeMeta(item.transit_mode).icon} 途中` : item.source === "album" ? "🎨 手账" : "📷 实景";
    const dateStr = String(item.created_at || "").slice(0, 10);
    const isPin = item.source !== "album" && Boolean(item.pin_id);
    article.innerHTML = `
      <button type="button" class="mc-pw-thumb-btn" data-pw-open="${esc(item.photo_id)}" title="点击查看大图">
        ${
          imgSrc
            ? `<img class="mc-pw-thumb-img" src="${esc(imgSrc)}" alt="${esc(item.caption)}" loading="lazy" />`
            : `<div class="mc-pw-thumb-placeholder">🖼️ ${esc(item.place_name)}（${item.source === "album" ? "手账" : "实景"}）</div>`
        }
        <span class="mc-pw-src-badge">${srcTag}</span>
      </button>
      <div class="mc-pw-meta">
        <div class="mc-pw-place-line">
          <strong class="mc-pw-place">${esc(item.place_name)}</strong>
          ${item.city ? `<span class="mc-pw-city">${esc(item.city)}</span>` : ""}
        </div>
        <p class="mc-pw-caption" data-pw-caption="${esc(item.photo_id)}">${esc(item.caption)}</p>
        <div class="mc-pw-foot">
          <span class="mc-pw-date">${esc(dateStr || "近期")}</span>
          <div class="mc-pw-foot-actions" style="display:flex;align-items:center;gap:4px;">
            ${
              Number.isFinite(item.lat) && Number.isFinite(item.lng)
                ? `<button type="button" class="mc-pw-fly-btn" data-pw-fly="${esc(item.photo_id)}" title="飞往真实拍摄坐标">${item.en_route ? "📍 途中" : "📍 飞往"}</button>`
                : ""
            }
            ${
              isPin
                ? `<button type="button" class="mc-pw-fly-btn" data-pw-edit="${esc(item.photo_id)}" title="编辑说明">✏️</button><button type="button" class="mc-pw-fly-btn" data-pw-delete="${esc(item.photo_id)}" title="删除照片钉">🗑️</button>`
                : ""
            }
          </div>
        </div>
      </div>
    `;
    const img = article.querySelector(".mc-pw-thumb-img");
    if (img) {
      img.addEventListener("error", () => {
        const fb = document.createElement("div");
        fb.className = "mc-pw-thumb-placeholder";
        fb.textContent = `🖼️ ${item.place_name || "地点留影"}`;
        img.replaceWith(fb);
      }, { once: true });
    }
    article.querySelector("[data-pw-open]")?.addEventListener("click", () => {
      const hit = this._itemsById.get(item.photo_id) || item;
      const resolved = this._resolveImgSrc(hit);
      this.app?.ui?.openPhotoLightbox?.({
        ...hit,
        data_url: resolved || hit.data_url,
        thumb_ref: resolved || hit.image_url,
      });
    });
    article.querySelector("[data-pw-fly]")?.addEventListener("click", () => {
      const hit = this._itemsById.get(item.photo_id) || item;
      if (hit && Number.isFinite(hit.lat) && Number.isFinite(hit.lng)) {
        flyToPhotoPin(hit, this.app, store.state);
      }
    });
    article.querySelector("[data-pw-edit]")?.addEventListener("click", () => this._openInlineEdit(article, item.photo_id));
    const delBtn = article.querySelector("[data-pw-delete]");
    if (delBtn) {
      let armed = false;
      delBtn.addEventListener("click", async () => {
        const hit = this._itemsById.get(item.photo_id) || item;
        if (!hit || !hit.pin_id) return;
        if (!armed) {
          armed = true;
          delBtn.textContent = "确认?";
          return;
        }
        delBtn.disabled = true;
        const target = store.target;
        try {
          await apiClient.post("photos/delete", {
            pin_id: hit.pin_id,
            role_id: target.role_id || store.state.world?.role_id,
            world_id: target.world_id || store.state.world?.world_id,
          });
          if (target !== store.target) return;
          const nextPins = (store.state.photo_pins || []).filter((p) => p && p.pin_id !== hit.pin_id);
          const nextUnified = (store.state.unified_photos || []).filter(
            (u) => u && u.pin_id !== hit.pin_id && u.photo_id !== hit.pin_id
          );
          if (this._editingId === item.photo_id) this._editingId = null;
          store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_deleted");
          this.app?.ui?.toast?.("已删除该地点照片钉");
          this.render(store.state);
        } catch (err) {
          armed = false;
          delBtn.textContent = "🗑️";
          delBtn.disabled = false;
          if (target === store.target) this.app?.ui?.toast?.(err?.message || "删除照片钉失败", "risk");
        }
      });
    }
    return article;
  }

  _updateCardEl(card, item) {
    const capEl = card.querySelector(".mc-pw-caption");
    if (capEl && capEl.textContent !== item.caption) capEl.textContent = item.caption;
    const placeEl = card.querySelector(".mc-pw-place");
    if (placeEl && placeEl.textContent !== item.place_name) placeEl.textContent = item.place_name;
    const imgSrc = this._resolveImgSrc(item);
    if (imgSrc) this._patchCardThumb(item, imgSrc);
  }

  _openInlineEdit(card, photoId) {
    const hit = this._itemsById.get(photoId);
    if (!hit || !hit.pin_id) return;
    const capEl = card?.querySelector(".mc-pw-caption");
    if (!capEl || card.querySelector(".mc-pw-inline-edit")) return;
    this._editingId = photoId;
    const editSeq = ++this._editSeq;
    const row = document.createElement("div");
    row.className = "mc-pw-inline-edit";
    row.style.display = "flex";
    row.style.gap = "4px";
    row.style.margin = "4px 0";
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "mc-input";
    inp.maxLength = 160;
    inp.value = String(hit.caption || "");
    inp.style.flex = "1";
    const save = document.createElement("button");
    save.type = "button";
    save.className = "mc-btn mc-btn-sm mc-btn-primary";
    save.textContent = "保存";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "mc-btn mc-btn-sm mc-btn-ghost";
    cancel.textContent = "取消";
    const closeRow = () => {
      if (this._editingId === photoId) this._editingId = null;
      row.remove();
    };
    cancel.addEventListener("click", closeRow);
    const imeGuard = createImeGuard(inp);
    inp.addEventListener("keydown", (ev) => {
      if (imeGuard.isGuarded(ev)) return;
      if (ev.key === "Enter") {
        ev.preventDefault();
        save.click();
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        closeRow();
      }
    });
    save.addEventListener("click", async () => {
      const nextCap = inp.value.trim();
      if (!nextCap) return;
      save.disabled = true;
      const target = store.target;
      const pinId = hit.pin_id;
      try {
        const res = await apiClient.post("photos/update", {
          pin_id: pinId,
          caption: nextCap,
          role_id: target.role_id || store.state.world?.role_id,
          world_id: target.world_id || store.state.world?.world_id,
        });
        if (target !== store.target) return;
        const updatedPin = res?.pin || { ...hit, caption: nextCap };
        const nextPins = (store.state.photo_pins || []).map((p) =>
          p && p.pin_id === pinId ? { ...p, ...updatedPin } : p
        );
        const nextUnified = (store.state.unified_photos || []).map((u) =>
          u && (u.pin_id === pinId || u.photo_id === pinId) ? { ...u, caption: updatedPin.caption } : u
        );
        if (row.isConnected && this._editSeq === editSeq) closeRow();
        store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_updated");
        this.app?.ui?.toast?.("照片说明已更新");
        this.render(store.state);
      } catch (err) {
        if (target === store.target) this.app?.ui?.toast?.(err?.message || "更新照片说明失败", "risk");
      } finally {
        save.disabled = false;
      }
    });
    row.appendChild(inp);
    row.appendChild(save);
    row.appendChild(cancel);
    capEl.insertAdjacentElement("afterend", row);
    inp.focus();
  }

  render(state) {
    if (this._target !== store.target) {
      const switched = Boolean(this._target);
      this._resetForTarget(store.target);
      if (switched && this.isOpen) this.refresh({ silent: true });
    }
    if (!this._drawerEl || !this.isOpen) return;
    const target = store.target;
    const placeMap = new Map((state?.places || []).map((p) => [p.place_id, p]));
    const items = normalizeUnifiedPhotos(
      state?.unified_photos || [],
      state?.photo_pins || [],
      state?.album_entries || [],
      placeMap,
      { target }
    );
    this._itemsById = new Map(items.map((x) => [x.photo_id, x]));

    const countEl = this._drawerEl.querySelector("#photo-wall-count");
    if (countEl) countEl.textContent = `${items.length} 张`;

    const cities = [...new Set(items.map((x) => x.city).filter(Boolean))];
    if (this.activeCity !== "all" && !cities.includes(this.activeCity)) this.activeCity = "all";

    const filterHost = this._drawerEl.querySelector("#photo-wall-filters");
    if (filterHost) {
      filterHost.hidden = cities.length <= 1;
      const filterSig = `${this.activeCity}|${items.length}|${cities.map((c) => `${c}:${items.filter((x) => x.city === c).length}`).join(",")}`;
      if (filterHost.dataset.filterSig !== filterSig) {
        filterHost.dataset.filterSig = filterSig;
        filterHost.innerHTML = [
          `<button type="button" class="mc-pw-chip${this.activeCity === "all" ? " is-active" : ""}" data-pw-city="all">全部 (${items.length})</button>`,
          ...cities.map((c) => {
            const n = items.filter((x) => x.city === c).length;
            return `<button type="button" class="mc-pw-chip${this.activeCity === c ? " is-active" : ""}" data-pw-city="${esc(c)}">${esc(c)} (${n})</button>`;
          }),
        ].join("");
        filterHost.querySelectorAll("[data-pw-city]").forEach((btn) => {
          btn.addEventListener("click", () => {
            this.activeCity = btn.getAttribute("data-pw-city") || "all";
            this.render(store.state);
          });
        });
      }
    }

    const bodyEl = this._drawerEl.querySelector("#photo-wall-body");
    if (!bodyEl) return;

    const filtered = this.activeCity === "all" ? items : items.filter((x) => x.city === this.activeCity);
    if (!filtered.length) {
      this._editingId = null;
      bodyEl.innerHTML = `
        <div class="mc-pw-empty">
          <div class="mc-pw-empty-ico" aria-hidden="true">🖼️</div>
          <strong>${this._loading ? "正在读取地点照片墙…" : "这里还没有收藏的地点照片"}</strong>
          <p class="mc-hint">上传旅途实景照片，或直接让 AI 绘制此刻场景画作，都会自动收录到地图图钉与本照片墙。</p>
          <div class="mc-pw-empty-actions">
            <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-pw-empty-add">📷 上传 / 绘制地点照片</button>
            <button type="button" class="mc-btn mc-btn-sm" id="btn-pw-empty-gen">✨ 绘制此刻实景</button>
          </div>
        </div>
      `;
      bodyEl.querySelector("#btn-pw-empty-add")?.addEventListener("click", () => {
        this.app?.ui?.openAddPhotoModal?.(store.state.scene_snapshot?.place_id);
      });
      bodyEl.querySelector("#btn-pw-empty-gen")?.addEventListener("click", () => {
        this.close();
        this.app?.switchView?.("scene");
        this.app?.generateSceneArt?.({ force: false, pinToPlace: true });
      });
      return;
    }

    // 增量卡片协调：保留正在行内编辑的卡片节点、输入法组合与焦点（兼容纯字符串 innerHTML 轻量测试替身）
    const innerDesc = Object.getOwnPropertyDescriptor(bodyEl, "innerHTML");
    const canReconcileDom =
      typeof bodyEl.insertBefore === "function" && (!innerDesc || typeof innerDesc.get === "function");
    if (!canReconcileDom) {
      bodyEl.innerHTML = `<div class="mc-pw-grid">${filtered.map((item) => this._createCardEl(item).innerHTML).join("")}</div>`;
      return;
    }
    let grid = bodyEl.querySelector(".mc-pw-grid");
    if (!grid) {
      bodyEl.innerHTML = "";
      grid = document.createElement("div");
      grid.className = "mc-pw-grid";
      bodyEl.appendChild(grid);
    }
    const existingById = new Map();
    for (const child of Array.from(grid.children)) {
      const id = child.dataset?.pwId;
      if (id) existingById.set(id, child);
      else child.remove();
    }
    const desiredIds = new Set(filtered.map((x) => x.photo_id));
    for (const [id, node] of existingById) {
      if (!desiredIds.has(id)) {
        if (this._editingId === id) this._editingId = null;
        node.remove();
        existingById.delete(id);
      }
    }
    filtered.forEach((item, index) => {
      let card = existingById.get(item.photo_id);
      if (card) {
        this._updateCardEl(card, item);
      } else {
        card = this._createCardEl(item);
      }
      const curAtIndex = grid.children[index];
      if (curAtIndex !== card) {
        grid.insertBefore(card, curAtIndex || null);
      }
    });
  }
}
