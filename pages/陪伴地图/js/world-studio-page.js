/**
 * 陪伴地图 v3.3.0 · 全画布「世界与家装工坊」工作台 (world-studio-page.js)
 * ----------------------------------------------------------------------------
 * 1. 方案存档、模板画廊、户型工坊与分享导入
 * 2. 零破坏沙盒预览：点击任意世界模板卡片仅调用只读 GET /api/world/templates/{id}/preview，
 *    右侧渲染交互式 2D 地标路线示意与房间清单，绝不写入 SQLite
 * 3. 显式影响摘要确认弹窗：清晰展示 3 种安全应用模式（默认新建独立方案存档 / 仅套用室内户型 / 切换活跃世界）
 * 4. 多方案存档管理（命名/备注/切换/复制/删除）+ 历史回档时间轴 + 应用后即时 [立即撤销回档] Toast
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { describe, requestId, reviewDialog } from "./review-dialog.js";

function esc(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function fmtTime(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "";
  try {
    const d = new Date(n * 1000);
    const pad = (x) => String(x).padStart(2, "0");
    return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch (_) {
    return "";
  }
}

/**
 * 纯函数：为模板只读预览数据渲染轻量交互式 2D 矢量地标与路线示意图 (SVG)
 */
export function renderTemplatePreviewSvg(previewData) {
  const places = Array.isArray(previewData?.places) ? previewData.places : [];
  const edges = Array.isArray(previewData?.edges) ? previewData.edges : [];
  const mode = previewData?.world?.mode || "real";
  if (!places.length) {
    return `<div class="mc-hint">该模板暂无可预览地标</div>`;
  }

  let coords = [];
  if (mode === "custom") {
    coords = places.map((p) => ({
      id: p.place_id,
      name: p.name || p.place_id,
      kind: p.kind || "landmark",
      x: Math.max(0.08, Math.min(0.92, Number(p.canvas_x ?? 0.5))),
      y: Math.max(0.12, Math.min(0.88, Number(p.canvas_y ?? 0.5))),
    }));
  } else {
    const lats = places.map((p) => Number(p.lat) || 0);
    const lngs = places.map((p) => Number(p.lng) || 0);
    const minLat = Math.min(...lats), maxLat = Math.max(...lats);
    const minLng = Math.min(...lngs), maxLng = Math.max(...lngs);
    const spanLat = Math.max(0.01, maxLat - minLat);
    const spanLng = Math.max(0.01, maxLng - minLng);
    coords = places.map((p) => ({
      id: p.place_id,
      name: p.name || p.place_id,
      kind: p.kind || "landmark",
      x: 0.14 + (((Number(p.lng) || 0) - minLng) / spanLng) * 0.72,
      y: 0.84 - (((Number(p.lat) || 0) - minLat) / spanLat) * 0.68,
    }));
  }
  const byId = new Map(coords.map((c) => [c.id, c]));
  const W = 400, H = 250;
  const edgeLines = edges
    .map((e) => {
      const a = byId.get(e.from_place_id);
      const b = byId.get(e.to_place_id);
      if (!a || !b) return "";
      return `<line x1="${(a.x * W).toFixed(1)}" y1="${(a.y * H).toFixed(1)}" x2="${(b.x * W).toFixed(1)}" y2="${(b.y * H).toFixed(1)}" stroke="var(--mc-accent)" stroke-width="1.8" stroke-dasharray="4 3" opacity="0.65" />`;
    })
    .join("");
  const nodes = coords
    .map(
      (c, i) => `
      <g>
        <circle cx="${(c.x * W).toFixed(1)}" cy="${(c.y * H).toFixed(1)}" r="${i === 0 ? 7 : 5}" fill="${i === 0 ? "var(--mc-accent-solid)" : "var(--mc-surface)"}" stroke="var(--mc-accent-solid)" stroke-width="2" />
        <text x="${(c.x * W).toFixed(1)}" y="${(c.y * H - 10).toFixed(1)}" text-anchor="middle" font-size="10.5" fill="var(--mc-text-strong)" font-weight="600">${esc(c.name.slice(0, 10))}</text>
      </g>`
    )
    .join("");
  return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" role="img" aria-label="世界模板沙盒地图预览">
    <rect width="${W}" height="${H}" fill="var(--mc-surface-soft)" />
    ${edgeLines}
    ${nodes}
  </svg>`;
}

export class WorldStudioPage {
  constructor(app) {
    this.app = app;
    this._bound = false;
    this._activeTab = "templates"; // saves | templates | builder
    this._previewData = null;
    this._previewId = 0;
    this._confirmation = null;
    this._pages = new Map();
    this._selectedApplyMode = "new_profile";
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  bind() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    // Studio navigation
    document.querySelectorAll("[data-ws-studio-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.setTab(btn.getAttribute("data-ws-studio-tab") || "templates");
      });
    });

    // Save current world as named multi-slot profile
    this._el("ws-save-slot-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nameIn = this._el("ws-save-slot-name");
      const noteIn = this._el("ws-save-slot-note");
      const btn = this._el("btn-ws-save-slot");
      const name = nameIn?.value?.trim() || `${store.state.world?.name || "当前世界"} · 方案`;
      const note = noteIn?.value?.trim() || "";
      const target = store.target;
      if (btn?.disabled || !this._canManage(target)) return;
      if (btn) btn.disabled = true;
      try {
        const saved = await apiClient.createWorldSnapshot({
          ...target,
          slot_kind: "manual",
          name,
          note,
        });
        if (target !== store.target) return;
        if (!saved?.snapshot_id || saved.world_id !== target.world_id || saved.role_id !== target.role_id) {
          throw new Error("没有收到有效存档，请刷新列表。");
        }
        if (nameIn?.value.trim() === name) nameIn.value = "";
        if (noteIn?.value.trim() === note) noteIn.value = "";
        this.app.ui?.toast?.(`已保存方案存档「${name}」`);
        await this.refreshSnapshots();
      } catch (err) {
        if (target === store.target) this.app.ui.toast(err.message || "保存方案存档失败", "risk");
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    this._el("btn-ws-refresh-snapshots")?.addEventListener("click", () => this.refreshSnapshots());

    const reset = () => {
      this._previewId++;
      this._previewLoading = false;
      this._previewData = this._confirmation = null;
      this._el("ws-template-sandbox-pane")?.replaceChildren();
      this.app.ui?.closeModal("modal-world-apply-confirm");
    };
    let target = store.target;
    store.subscribe((state, _, previous) => {
      if (store.target !== target || (previous.workshopOpen && !state.workshopOpen)) reset();
      if (store.target !== target) {
        this._pages.clear();
        this._el("ws-manual-slots-grid")?.replaceChildren();
        this._el("ws-auto-rollback-grid")?.replaceChildren();
        this._el("ws-save-slot-form")?.reset();
        this._rollbackToast?.remove();
        target = store.target;
        if (state.workshopOpen && this._activeTab === "saves") void this.refreshSnapshots();
      }
    });

    // Confirm Dialog bindings
    const modal = this._el("modal-world-apply-confirm");
    modal?.querySelectorAll("[data-apply-mode]").forEach((opt) => {
      opt.addEventListener("click", () => {
        const mode = opt.getAttribute("data-apply-mode") || "new_profile";
        this._selectApplyMode(mode);
      });
    });
    modal?.addEventListener("change", () => this._updateImpact());
    this._el("btn-confirm-apply-template")?.addEventListener("click", () => this._executeConfirmedApply());
    modal?.querySelectorAll("[data-close-modal='modal-world-apply-confirm']").forEach((b) => {
      b.addEventListener("click", () => modal.classList.remove("is-open"));
    });
  }

  setTab(tab) {
    const clean = ["saves", "templates", "builder", "sharing"].includes(tab) ? tab : "templates";
    const changed = clean !== this._activeTab;
    this._activeTab = clean;
    if (changed) this._el("workshop-drawer")?.querySelector(".mc-drawer-body")?.scrollTo(0, 0);
    document.querySelectorAll("[data-ws-studio-tab]").forEach((btn) => {
      const on = btn.getAttribute("data-ws-studio-tab") === clean;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    document.querySelectorAll("[data-ws-studio-pane]").forEach((pane) => {
      pane.hidden = pane.getAttribute("data-ws-studio-pane") !== clean;
    });
    if (clean === "saves") this.refreshSnapshots();
  }

  async onStudioOpened() {
    this.bind();
    this.setTab(this._activeTab);
    if (!this._previewData && !this._previewLoading) {
      const firstTid = store.state.presets?.[0]?.template_id || store.state.presets?.[0]?.preset_id;
      if (firstTid) this.previewTemplate(firstTid);
    }
  }

  /**
   * 100% READ-ONLY template sandbox preview (ZERO SQLite writes!)
   */
  async previewTemplate(templateId) {
    if (!templateId || this._applying) return;
    const id = ++this._previewId;
    this._previewData = null;
    this._previewLoading = true;
    const pane = this._el("ws-template-sandbox-pane");
    if (pane) pane.innerHTML = `<p class="mc-hint">正在只读加载模板「${esc(templateId)}」沙盒预览…</p>`;
    // Highlight selected card in template grid
    globalThis.document?.querySelectorAll("#workshop-template-grid [data-apply-template]").forEach((card) => {
      card.classList.toggle("is-previewing", card.getAttribute("data-apply-template") === templateId);
    });
    try {
      const data = await apiClient.previewWorldTemplate(templateId);
      if (id !== this._previewId) return;
      if (data?.template_id !== templateId || !data.summary) throw new Error("模板已变化，请重新选择。");
      this._previewData = data;
      this._renderSandboxPreview(data);
    } catch (err) {
      if (id === this._previewId && pane) pane.innerHTML = `<p class="mc-hint">加载模板预览失败：${esc(err.message || "未知错误")}</p>`;
    } finally {
      if (id === this._previewId) this._previewLoading = false;
    }
  }

  _renderSandboxPreview(data) {
    const pane = this._el("ws-template-sandbox-pane");
    if (!pane || !data) return;
    const sum = data.summary || {};
    const landmarks = Array.isArray(sum.landmarks) ? sum.landmarks : [];
    const rooms = Array.isArray(sum.rooms) ? sum.rooms : [];
    const modeLabel = sum.mode === "custom" ? "手绘矢量世界" : "真实地球世界";

    pane.innerHTML = `
      <div class="mc-card-head" style="margin-bottom:0;">
        <div>
          <h3 class="mc-card-title">${esc(sum.world_name || data.template_id)}</h3>
          <div class="mc-hint">${esc(sum.tagline || sum.description || "")}</div>
        </div>
        <span class="mc-badge mc-badge-ok">🔒 只读沙盒预览</span>
      </div>
      <div class="mc-ws-preview-map">${renderTemplatePreviewSvg(data)}</div>
      <div class="mc-ws-preview-chips">
        <span class="mc-badge mc-badge-accent">${esc(modeLabel)}</span>
        <span class="mc-badge">${Number(sum.place_count || 0)} 处地标</span>
        <span class="mc-badge">${Number(sum.edge_count || 0)} 条路线</span>
        <span class="mc-badge">${Number(sum.floor_count || 1)} 层 · ${Number(sum.room_count || 0)} 间房</span>
        <span class="mc-badge">主题：${esc(sum.theme_id || "muji_paper")}</span>
      </div>
      <div class="mc-field">
        <span class="mc-label">包含地标清单</span>
        <div class="mc-ws-preview-chips">
          ${landmarks.map((l) => `<span class="mc-badge">${esc(l.name)}</span>`).join("")}
        </div>
      </div>
      <div class="mc-field">
        <span class="mc-label">配套室内空间与房间</span>
        <div class="mc-ws-preview-chips">
          ${rooms.length ? rooms.map((r) => `<span class="mc-badge">${esc(r.name)} (${esc(r.flooring || "oak")})</span>`).join("") : `<span class="mc-hint">随地标动态生成室内空间</span>`}
        </div>
      </div>
      <p class="mc-hint">预览不会更改世界。确认前可以选择新建独立方案、仅更新户型或切换世界。</p>
      <div class="mc-action-row" style="margin-top:4px;">
        <button type="button" class="mc-btn mc-btn-primary" id="btn-ws-open-apply-confirm" style="width:100%;">✨ 应用此方案…</button>
      </div>
    `;

    pane.querySelector("#btn-ws-open-apply-confirm")?.addEventListener("click", () => {
      this.openApplyConfirmDialog(data);
    });
  }

  openApplyConfirmDialog(previewData = null) {
    const data = previewData || this._previewData;
    const modal = this._el("modal-world-apply-confirm");
    if (!modal || !data || data !== this._previewData || this._applying) return;
    const target = store.target;
    if (target.scope !== "private" || !target.role_id || !target.world_id || store.state.transfer_version !== 1) {
      this.app.ui.toast("当前仅可浏览。请确认地图服务已更新，并在私人窗口中操作。", "risk");
      return;
    }
    const sum = data.summary || {};
    const { world, places, indoor_spaces } = store.state;
    const buildings = new Map();
    for (const place of places) {
      if (place.kind === "wishlist") continue;
      const space = indoor_spaces.find(s => s.space_id === place.indoor_space_id && s.place_id === place.place_id);
      if (place.indoor_space_id && (!space || !(space.layout_rev >= 1))) continue;
      buildings.set(place.place_id, {
        target_place_id: place.place_id, target_space_id: space?.space_id || "", base_rev: space?.layout_rev || 0,
      });
    }
    this._confirmation = { data, target, buildings, updated: world.updated_at };
    this._el("ws-apply-move-char").checked = false;
    this._el("ws-apply-keep-loc").checked = false;
    const nameInput = this._el("ws-apply-profile-name");
    if (nameInput) nameInput.value = `${sum.world_name || data.template_id} · 方案`;

    // Populate target building select for indoor_only mode
    const placeSel = this._el("ws-apply-indoor-target");
    if (placeSel) {
      const places = store.state.places.filter(place => buildings.has(place.place_id));
      const curPid = store.state.scene_snapshot?.place_id || "";
      placeSel.innerHTML = places
        .map((p) => `<option value="${esc(p.place_id)}"${p.place_id === curPid ? " selected" : ""}>${esc(p.name)}</option>`)
        .join("");
    }
    this._selectApplyMode("new_profile");
    this.app.ui.openModal("modal-world-apply-confirm");
  }

  _updateImpact() {
    if (!this._confirmation) return;
    const { data, buildings } = this._confirmation;
    const target = this._el("ws-apply-indoor-target");
    const building = buildings.get(target.value);
    const move = this._el("ws-apply-move-char").checked;
    const keep = this._el("ws-apply-keep-loc").checked;
    const mode = this._selectedApplyMode;
    const impact = mode === "indoor_only"
      ? (building ? (building.base_rev ? "替换" : "新建") + "「" + target.selectedOptions[0].textContent + "」的室内布局，保留伙伴位置和主题。" : "没有可用的建筑，请刷新后重新预览。")
      : mode === "switch_world"
        ? "进入模板对应的世界并切换主题。" + (keep ? "沿用当前坐标和状态。" : "使用目标世界的位置和状态。")
        : move ? "新建独立方案，带伙伴前往新世界并切换主题。" : "新建独立方案，保留当前世界、伙伴位置和主题。";
    const current = store.state.world;
    const summary = this._el("ws-apply-impact-summary");
    summary.textContent = (current.role_name || current.role_id) + " · " + current.name + " → " +
      (data.summary.world_name || data.template_id) + "。" + impact;
    this._el("btn-confirm-apply-template").disabled = this._applying || (mode === "indoor_only" && !building);
  }

  _selectApplyMode(mode) {
    this._selectedApplyMode = mode;
    const modal = this._el("modal-world-apply-confirm");
    modal?.querySelectorAll("[data-apply-mode]").forEach((opt) => {
      const on = opt.getAttribute("data-apply-mode") === mode;
      opt.classList.toggle("is-selected", on);
      const radio = opt.querySelector('input[type="radio"]');
      if (radio) radio.checked = on;
    });
    const newBox = this._el("ws-apply-opt-new-profile");
    const indBox = this._el("ws-apply-opt-indoor-only");
    const swBox = this._el("ws-apply-opt-switch-world");
    if (newBox) newBox.hidden = mode !== "new_profile";
    if (indBox) indBox.hidden = mode !== "indoor_only";
    if (swBox) swBox.hidden = mode !== "switch_world";
    this._updateImpact();
  }

  async _executeConfirmedApply() {
    const confirmation = this._confirmation;
    const modal = this._el("modal-world-apply-confirm");
    if (!confirmation || this._applying || !modal?.classList.contains("is-open")) return;
    const { data, target, updated, buildings } = confirmation;
    const mode = this._selectedApplyMode;
    const opts = { mode };
    if (mode === "new_profile") {
      opts.profile_name = this._el("ws-apply-profile-name").value.trim();
      opts.move_character = this._el("ws-apply-move-char").checked;
      opts.sync_theme = opts.move_character;
    } else if (mode === "indoor_only") {
      const building = buildings.get(this._el("ws-apply-indoor-target").value);
      if (!building) return;
      const current = store.getIndoorSpaceForPlace(building.target_place_id);
      if ((current?.space_id || "") !== building.target_space_id || (current?.layout_rev || 0) !== building.base_rev) {
        return this.app.ui.toast("布局已更新，请重新预览。", "risk");
      }
      Object.assign(opts, building);
    } else if (mode === "switch_world") {
      opts.keep_character_location = this._el("ws-apply-keep-loc").checked;
      opts.sync_theme = true;
    }
    if (target !== store.target || store.state.world?.updated_at !== updated) {
      return this.app.ui.toast("世界已更改，请重新预览。", "risk");
    }
    const btn = this._el("btn-confirm-apply-template");
    this._applying = btn.disabled = true;
    modal.querySelector(".mc-modal-body").inert = true;
    btn.textContent = "正在应用…";
    try {
      const applied = await this.app.applyWorldTemplate(data.template_id, opts, target);
      if (!applied || this._confirmation !== confirmation) return;
      this.app.ui.closeModal(modal.id);
      this._confirmation = null;
      if (this._activeTab === "saves") await this.refreshSnapshots();
    } catch (error) {
      if (target === store.target) this.app.ui.toast(error.message || "应用失败，请重试。", "risk");
    } finally {
      this._applying = btn.disabled = false;
      modal.querySelector(".mc-modal-body").inert = false;
      btn.textContent = "确认应用此方案";
    }
  }

  _canManage(target) {
    return target.scope === "private" && target.world_id && target.role_id && store.state.transfer_version === 1;
  }

  async refreshSnapshots() {
    const target = store.target;
    const allowed = this._canManage(target);
    const save = this._el("btn-ws-save-slot");
    if (save) save.disabled = !allowed;
    if (!allowed) {
      this._el("ws-manual-slots-grid").textContent = "请在已更新服务的私人窗口中管理存档。";
      this._el("ws-auto-rollback-grid").replaceChildren();
      return;
    }
    await Promise.all(["manual", "auto"].map(kind => this._loadPage(kind, target)));
  }

  async _loadPage(kind, target, cursor = "") {
    if (target !== store.target) return;
    const host = this._el(kind === "manual" ? "ws-manual-slots-grid" : "ws-auto-rollback-grid");
    if (!host) return;
    const previous = this._pages.get(kind);
    const page = { rows: previous?.rows || [], cursor };
    this._pages.set(kind, page);
    const live = () => store.target === target && this._pages.get(kind) === page;
    host.setAttribute("aria-busy", "true");
    try {
      const data = await apiClient.listWorldSnapshots({ ...target, slot_kind: kind, cursor, limit: 12 });
      if (!live()) return;
      const rows = data?.snapshots;
      if (!Array.isArray(rows) || rows.some(row => !row.snapshot_id || row.role_id !== target.role_id) ||
          (data.has_more && (!data.next_cursor || data.next_cursor === cursor))) {
        throw new Error("未收到可确认的存档列表，请刷新。");
      }
      page.rows = cursor ? [...page.rows, ...rows] : rows;
      host.replaceChildren();
      if (!page.rows.length) describe(host, kind === "manual" ? "还没有命名存档。可以在上方保存当前方案。" : "还没有自动回档点。");
      for (const item of page.rows) this._renderSlot(host, item, kind, target);
      if (data.has_more) {
        const btn = describe(host, "继续加载（已显示 " + page.rows.length + " / " + data.total + "）", "button");
        btn.className = "mc-btn mc-ws-more";
        btn.onclick = () => {
          btn.disabled = true;
          this._loadPage(kind, target, data.next_cursor);
        };
      }
      if (cursor) host.children[previous.rows.length]?.querySelector("button")?.focus();
    } catch (error) {
      if (!live()) return;
      host.querySelector(".mc-ws-more")?.remove();
      const retry = describe(host, "加载失败，重新获取", "button");
      retry.className = "mc-btn mc-ws-more";
      retry.onclick = () => this._loadPage(kind, target);
      this.app.ui.toast(error.message || "存档列表暂不可用", "risk");
    } finally {
      if (live()) host.removeAttribute("aria-busy");
    }
  }

  _renderSlot(host, item, kind, target) {
    const card = describe(host, "", "article");
    card.className = "mc-ws-slot-card" + (kind === "auto" ? " is-auto" : "");
    describe(card, item.name || item.world_name, "strong");
    const counts = (item.world_name || "") + " · " + item.place_count + " 处地标 · " + item.room_count + " 间房";
    describe(card, item.damaged ? "内容损坏，已保留原存档。" : counts).className = "mc-hint";
    if (item.note && kind === "manual") describe(card, item.note);
    const location = item.current_place_name ? " · " + item.current_place_name : "";
    describe(card, fmtTime(item.created_at) + location).className = "mc-hint";
    const actions = describe(card, "", "div");
    actions.className = "mc-ws-slot-actions";
    const button = (type, caption, style, action) => {
      const control = describe(actions, caption, "button");
      control.type = "button";
      control.className = "mc-btn mc-btn-sm " + style;
      control.setAttribute("data-ws-" + type, item.snapshot_id);
      control.setAttribute("aria-label", caption + "「" + (item.name || item.world_name) + "」");
      control.onclick = () => {
        if (control.isConnected && target === store.target && this._canManage(target)) action();
      };
    };
    if (!item.damaged) {
      button("restore", "恢复", "mc-btn-primary", () => this._confirmRestore(item, target));
      button("clone", "复制", "", () => this._copySlot(item, target));
    }
    button("delete", "删除", "mc-btn-danger", () => this._deleteSlot(item, target));
  }

  _confirmRestore(item, target) {
    const review = reviewDialog("恢复世界存档", target);
    describe(review.fields, item.name || item.world_name, "strong");
    describe(review.fields, "将恢复存档中的世界布局、位置和主题，并切换至该世界。覆盖前会保存目标世界的回档点。");
    if (item.created_at) describe(review.fields, fmtTime(item.created_at) + " · " + item.world_name);
    review.next("恢复并进入", async live => {
      await this.app.restoreWorldSnapshot(item.snapshot_id, target);
      if (live()) review.dialog.close();
    }, "正在恢复…", true);
  }

  _deleteSlot(item, target) {
    const review = reviewDialog("删除存档", target);
    describe(review.fields, "删除「" + (item.name || item.world_name) + "」？", "strong");
    describe(review.fields, fmtTime(item.created_at) + " · 仅删除此存档，当前世界会保留。删除后无法恢复该存档。");
    review.next("删除此存档", async live => {
      const result = await apiClient.deleteWorldSnapshot(item.snapshot_id, target);
      if (!live()) return;
      if (result?.deleted !== true || result.snapshot_id !== item.snapshot_id) throw new Error("未确认删除，请刷新列表。");
      review.dialog.close();
      this.app.ui.toast("已删除所选存档。");
      await this.refreshSnapshots();
    }, "正在删除…", true);
  }

  _copySlot(item, target) {
    const review = reviewDialog("复制存档", target);
    describe(review.fields, "来源 · " + (item.name || item.world_name) + " · " + fmtTime(item.created_at), "strong");
    const payload = {
      ...target, mode: "copy", world_id: item.world_id, expected_world_id: target.world_id,
      profile_name: (item.name || item.world_name || "世界方案") + " · 副本",
    };
    const send = args => apiClient.restoreWorldSnapshot(item.snapshot_id, { ...payload, ...args });
    const load = async live => {
      const data = await send({ preview: true });
      if (!live()) return;
      if (!data?.preview || !data.preview_hash || data.world_id !== item.world_id || data.mode !== "copy") {
        throw new Error("无法确认存档来源，请刷新。");
      }
      describe(review.preview, "新建「" + data.name + "」，保留当前世界与位置。");
      describe(review.preview, data.place_count + " 处地标 · " + data.room_count + " 间房 · " + data.route_count + " 条路线");
      const confirmation = { preview: false, preview_hash: data.preview_hash, request_id: requestId() };
      review.next("创建副本", async current => {
        const result = await send(confirmation);
        if (!current()) return;
        if (!result?.profile_snapshot_id || result.character_moved !== false || !result.profile_world?.world_id) {
          throw new Error("未收到副本回执，请先刷新列表。");
        }
        review.dialog.close();
        this.app.ui.toast("已创建「" + result.profile_world.name + "」。");
        await this.refreshSnapshots();
      }, "正在复制…", true);
    };
    review.next("重新预览", load);
    review.run(load);
  }

  /**
   * 立即显示带 [立即撤销回档] 按钮的 Toast 通知
   */
  showRollbackToast(message, rollbackSnapshotId) {
    const stack = this._el("toast-stack");
    if (!stack || !rollbackSnapshotId) {
      this.app.ui?.toast?.(message);
      return;
    }
    const target = store.target;
    this._rollbackToast?.remove();
    const toast = this._rollbackToast = document.createElement("div");
    toast.className = "mc-toast";
    toast.innerHTML = `
      <div class="mc-toast-action-bar">
        <span>${esc(message)}</span>
        <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" data-instant-rollback="${esc(rollbackSnapshotId)}">↩ 立即撤销回档</button>
      </div>
    `;
    const timer = setTimeout(() => toast.remove(), 8000);
    toast.querySelector("[data-instant-rollback]")?.addEventListener("click", async (e) => {
      clearTimeout(timer);
      e.currentTarget.disabled = true;
      if (target === store.target && this._canManage(target)) {
        this._confirmRestore({ snapshot_id: rollbackSnapshotId, name: "操作前的自动回档点" }, target);
      }
      toast.remove();
    });
    stack.appendChild(toast);
  }
}
