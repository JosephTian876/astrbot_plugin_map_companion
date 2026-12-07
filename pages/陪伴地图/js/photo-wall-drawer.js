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
import { flyToPhotoPin } from "./photo-pin-hydrator.js";
import { store } from "./state-store.js";
import { createImeGuard } from "./ime-guard.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * 合并服务端统一照片列表与本地 state.photo_pins / state.album_entries，按 photo_id 去重并按时间倒序。
 */
export function normalizeUnifiedPhotos(apiPhotos = [], localPins = [], albumEntries = [], placeMap = new Map()) {
  const byId = new Map();

  const pushItem = (raw) => {
    if (!raw || typeof raw !== "object") return;
    const id = String(raw.photo_id || raw.pin_id || raw.entry_id || "").trim();
    if (!id) return;
    const place = raw.place_id ? placeMap.get(raw.place_id) : null;
    const lat = Number.isFinite(Number(raw.lat)) ? Number(raw.lat) : Number.isFinite(Number(place?.lat)) ? Number(place.lat) : null;
    const lng = Number.isFinite(Number(raw.lng)) ? Number(raw.lng) : Number.isFinite(Number(place?.lng)) ? Number(place.lng) : null;
    const srcCandidate = String(raw.data_url || raw.image_url || raw.thumb_ref || "").trim();
    if (!srcCandidate && !raw.photo_key && !raw.cache_key) return;

    const item = {
      photo_id: id,
      pin_id: raw.pin_id || id,
      place_id: raw.place_id || "",
      place_name: String(raw.place_name || place?.name || "旅途地点").replace(/\s*\([^)]*\)/g, ""),
      city: String(raw.city || place?.city || place?.region_name || "").trim(),
      lat,
      lng,
      en_route: Boolean(raw.en_route),
      transit_mode: String(raw.transit_mode || raw.active_leg_mode || raw.mode || "").trim(),
      image_url: String(raw.image_url || raw.thumb_ref || "").trim(),
      data_url: String(raw.data_url || "").trim(),
      photo_key: String(raw.photo_key || "").trim(),
      cache_key: String(raw.cache_key || "").trim(),
      caption: String(raw.caption || raw.mood_summary || raw.place_name || "地点留影").trim(),
      source: raw.source === "album" ? "album" : "upload",
      created_at: String(raw.created_at || raw.taken_at || "").trim(),
    };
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
    if (alb && (alb.data_url || alb.image_url || alb.cache_key)) {
      pushItem({
        photo_id: `album:${alb.entry_id || alb.cache_key}`,
        place_id: alb.place_id || "",
        place_name: alb.place_name || "",
        city: alb.city || "",
        image_url: alb.image_url || "",
        data_url: alb.data_url || "",
        cache_key: alb.cache_key || "",
        transit_mode: alb.transit_mode || alb.active_leg_mode || alb.mode || "",
        caption: alb.caption || `${alb.place_name || "此刻场景"} · ${alb.mood_label || ""}`.trim(),
        source: "album",
        created_at: alb.created_at || "",
      });
    }
  }

  return [...byId.values()].sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
}

export class PhotoWallDrawerController {
  constructor(app) {
    this.app = app;
    this.isOpen = false;
    this.activeCity = "all";
    this._loading = false;
    this._resolvedCache = new Map();
    this._drawerEl = null;
  }

  async open({ focusPlaceId = null } = {}) {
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
    if (this._loading) return;
    this._loading = true;
    if (this.isOpen) this.render(store.state);
    try {
      const res = await apiClient.listUnifiedPhotos({
        world_id: store.state.world?.world_id,
        role_id: store.state.world?.role_id,
        data: apiClient.isDashboardHost ? "1" : "",
      });
      const list = Array.isArray(res?.photos) ? res.photos : Array.isArray(res?.items) ? res.items : [];
      const placeMap = new Map((store.state.places || []).map((p) => [p.place_id, p]));
      const unified = normalizeUnifiedPhotos(list, store.state.photo_pins, store.state.album_entries, placeMap);
      store.set({ unified_photos: unified }, "unified_photos_loaded");
      if (apiClient.isDashboardHost) {
        this._hydrateBridgeImages(unified);
      }
      if (!silent) {
        this.app?.ui?.toast?.(unified.length ? `照片墙已同步 · 共 ${unified.length} 张留影` : "地点照片墙暂空，可一键上传或绘制首张地点照片");
      }
    } catch (_) {
      const placeMap = new Map((store.state.places || []).map((p) => [p.place_id, p]));
      const unified = normalizeUnifiedPhotos([], store.state.photo_pins, store.state.album_entries, placeMap);
      store.set({ unified_photos: unified }, "unified_photos_fallback");
    } finally {
      this._loading = false;
      if (this.isOpen) this.render(store.state);
    }
  }

  async _hydrateBridgeImages(items = []) {
    let changed = false;
    for (const item of items.slice(0, 12)) {
      if (item.data_url || this._resolvedCache.has(item.photo_id)) continue;
      try {
        if (item.photo_key) {
          const r = await apiClient.getPhotoPinData(item.photo_key);
          if (r?.data_url) {
            this._resolvedCache.set(item.photo_id, r.data_url);
            changed = true;
          }
        } else if (item.cache_key) {
          const r = await apiClient.getSceneArtData(item.cache_key);
          if (r?.data_url) {
            this._resolvedCache.set(item.photo_id, r.data_url);
            changed = true;
          }
        }
      } catch (_) {
        /* ignore individual missing blob */
      }
    }
    if (changed && this.isOpen) this.render(store.state);
  }

  _resolveImgSrc(item) {
    if (!item) return "";
    if (item.data_url) return item.data_url;
    if (this._resolvedCache.has(item.photo_id)) return this._resolvedCache.get(item.photo_id);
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

  render(state) {
    if (!this._drawerEl || !this.isOpen) return;
    const placeMap = new Map((state?.places || []).map((p) => [p.place_id, p]));
    const items = normalizeUnifiedPhotos(
      state?.unified_photos || [],
      state?.photo_pins || [],
      state?.album_entries || [],
      placeMap
    );

    const countEl = this._drawerEl.querySelector("#photo-wall-count");
    if (countEl) countEl.textContent = `${items.length} 张`;

    const cities = [...new Set(items.map((x) => x.city).filter(Boolean))];
    if (this.activeCity !== "all" && !cities.includes(this.activeCity)) this.activeCity = "all";

    const filterHost = this._drawerEl.querySelector("#photo-wall-filters");
    if (filterHost) {
      filterHost.hidden = cities.length <= 1;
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

    const bodyEl = this._drawerEl.querySelector("#photo-wall-body");
    if (!bodyEl) return;

    const filtered = this.activeCity === "all" ? items : items.filter((x) => x.city === this.activeCity);
    if (!filtered.length) {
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

    bodyEl.innerHTML = `<div class="mc-pw-grid">${filtered
      .map((item) => {
        const imgSrc = this._resolveImgSrc(item);
        const srcTag = item.en_route ? `${resolveTransitModeMeta(item.transit_mode).icon} 途中` : item.source === "album" ? "🎨 手账" : "📷 实景";
        const dateStr = String(item.created_at || "").slice(0, 10);
        const isPin = item.source !== "album" && Boolean(item.pin_id);
        return `
          <article class="mc-pw-card" data-pw-id="${esc(item.photo_id)}">
            <button type="button" class="mc-pw-thumb-btn" data-pw-open="${esc(item.photo_id)}" title="点击查看大图">
              ${
                imgSrc
                  ? `<img class="mc-pw-thumb-img" src="${esc(imgSrc)}" alt="${esc(item.caption)}" loading="lazy" />`
                  : `<div class="mc-pw-thumb-placeholder">🖼️ ${esc(item.place_name)}</div>`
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
          </article>
        `;
      })
      .join("")}</div>`;

    bodyEl.querySelectorAll(".mc-pw-thumb-img").forEach((img) => {
      img.addEventListener("error", () => {
        const fb = document.createElement("div");
        fb.className = "mc-pw-thumb-placeholder";
        fb.textContent = `🖼️ ${img.alt || "地点留影"}`;
        img.replaceWith(fb);
      }, { once: true });
    });

    bodyEl.querySelectorAll("[data-pw-open]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-pw-open");
        const hit = filtered.find((x) => x.photo_id === id);
        if (!hit) return;
        const resolved = this._resolveImgSrc(hit);
        this.app?.ui?.openPhotoLightbox?.({
          ...hit,
          data_url: resolved || hit.data_url,
          thumb_ref: resolved || hit.image_url,
        });
      });
    });

    bodyEl.querySelectorAll("[data-pw-fly]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-pw-fly");
        const hit = filtered.find((x) => x.photo_id === id);
        if (hit && Number.isFinite(hit.lat) && Number.isFinite(hit.lng)) {
          flyToPhotoPin(hit, this.app, store.state);
        }
      });
    });

    bodyEl.querySelectorAll("[data-pw-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.getAttribute("data-pw-edit");
        const hit = filtered.find((x) => x.photo_id === id);
        if (!hit || !hit.pin_id) return;
        const card = btn.closest(".mc-pw-card");
        const capEl = card?.querySelector(`[data-pw-caption="${CSS?.escape ? CSS.escape(id) : id}"]`) || card?.querySelector(".mc-pw-caption");
        if (!capEl || card?.querySelector(".mc-pw-inline-edit")) return;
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
        cancel.addEventListener("click", () => row.remove());
        const imeGuard = createImeGuard(inp);
        inp.addEventListener("keydown", (ev) => {
          if (imeGuard.isGuarded(ev)) return;
          if (ev.key === "Enter") {
            ev.preventDefault();
            save.click();
          } else if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            row.remove();
          }
        });
        save.addEventListener("click", async () => {
          const nextCap = inp.value.trim();
          if (!nextCap) return;
          save.disabled = true;
          try {
            const res = await apiClient.post("photos/update", {
              pin_id: hit.pin_id,
              caption: nextCap,
              role_id: store.state.world?.role_id,
              world_id: store.state.world?.world_id,
            });
            const updatedPin = res?.pin || { ...hit, caption: nextCap };
            const nextPins = (store.state.photo_pins || []).map((p) =>
              p && p.pin_id === hit.pin_id ? { ...p, ...updatedPin } : p
            );
            const nextUnified = (store.state.unified_photos || []).map((u) =>
              u && (u.pin_id === hit.pin_id || u.photo_id === hit.pin_id) ? { ...u, caption: updatedPin.caption } : u
            );
            store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_updated");
            this.app?.ui?.toast?.("照片说明已更新");
            this.render(store.state);
          } catch (err) {
            this.app?.ui?.toast?.(err?.message || "更新照片说明失败", "risk");
          } finally {
            save.disabled = false;
          }
        });
        row.appendChild(inp);
        row.appendChild(save);
        row.appendChild(cancel);
        capEl.insertAdjacentElement("afterend", row);
        inp.focus();
      });
    });

    bodyEl.querySelectorAll("[data-pw-delete]").forEach((btn) => {
      let armed = false;
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-pw-delete");
        const hit = filtered.find((x) => x.photo_id === id);
        if (!hit || !hit.pin_id) return;
        if (!armed) {
          armed = true;
          btn.textContent = "确认?";
          return;
        }
        btn.disabled = true;
        try {
          await apiClient.post("photos/delete", {
            pin_id: hit.pin_id,
            role_id: store.state.world?.role_id,
            world_id: store.state.world?.world_id,
          });
          const nextPins = (store.state.photo_pins || []).filter((p) => p && p.pin_id !== hit.pin_id);
          const nextUnified = (store.state.unified_photos || []).filter(
            (u) => u && u.pin_id !== hit.pin_id && u.photo_id !== hit.pin_id
          );
          store.set({ photo_pins: nextPins, unified_photos: nextUnified }, "photo_pin_deleted");
          this.app?.ui?.toast?.("已删除该地点照片钉");
          this.render(store.state);
        } catch (err) {
          armed = false;
          btn.textContent = "🗑️";
          btn.disabled = false;
          this.app?.ui?.toast?.(err?.message || "删除照片钉失败", "risk");
        }
      });
    });
  }
}
