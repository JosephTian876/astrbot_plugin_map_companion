/**
 * 陪伴地图 v3.3.0 · 全画布「世界与家装工坊」工作台 (world-studio-page.js)
 * ----------------------------------------------------------------------------
 * 1. 三大宽敞分区：我的方案存档 | 世界模板画廊 | 户型与软装工坊
 * 2. 零破坏沙盒预览：点击任意世界模板卡片仅调用只读 GET /api/world/templates/{id}/preview，
 *    右侧渲染交互式 2D 地标路线示意与房间清单，绝不写入 SQLite
 * 3. 显式影响摘要确认弹窗：清晰展示 3 种安全应用模式（默认新建独立方案存档 / 仅套用室内户型 / 切换活跃世界）
 * 4. 多方案存档管理（命名/备注/切换/复制/删除）+ 历史回档时间轴 + 应用后即时 [立即撤销回档] Toast
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";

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
    this._previewLoading = false;
    this._snapshots = { manual_slots: [], auto_snapshots: [] };
    this._selectedApplyMode = "new_profile";
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  bind() {
    if (this._bound || typeof document === "undefined") return;
    this._bound = true;

    // 3-tab Studio switching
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
      if (btn) btn.disabled = true;
      try {
        await apiClient.createWorldSnapshot({
          role_id: store.state.world?.role_id,
          world_id: store.state.world?.world_id,
          slot_kind: "manual",
          name,
          note,
        });
        if (nameIn) nameIn.value = "";
        if (noteIn) noteIn.value = "";
        this.app.ui?.toast?.(`已保存方案存档「${name}」`);
        await this.refreshSnapshots();
      } catch (err) {
        this.app.ui?.toast?.(err.message || "保存方案存档失败", "risk");
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    this._el("btn-ws-refresh-snapshots")?.addEventListener("click", () => this.refreshSnapshots());

    // Confirm Dialog bindings
    const modal = this._el("modal-world-apply-confirm");
    modal?.querySelectorAll("[data-apply-mode]").forEach((opt) => {
      opt.addEventListener("click", () => {
        const mode = opt.getAttribute("data-apply-mode") || "new_profile";
        this._selectApplyMode(mode);
      });
    });
    this._el("btn-confirm-apply-template")?.addEventListener("click", () => this._executeConfirmedApply());
    modal?.querySelectorAll("[data-close-modal='modal-world-apply-confirm']").forEach((b) => {
      b.addEventListener("click", () => modal.classList.remove("is-open"));
    });
  }

  setTab(tab) {
    const clean = ["saves", "templates", "builder"].includes(tab) ? tab : "templates";
    this._activeTab = clean;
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
    await this.refreshSnapshots();
    if (!this._previewData) {
      const firstTid = store.state.presets?.[0]?.template_id || store.state.presets?.[0]?.preset_id;
      if (firstTid) this.previewTemplate(firstTid);
    }
  }

  /**
   * 100% READ-ONLY template sandbox preview (ZERO SQLite writes!)
   */
  async previewTemplate(templateId) {
    if (!templateId) return;
    this._previewLoading = true;
    const pane = this._el("ws-template-sandbox-pane");
    if (pane) pane.innerHTML = `<p class="mc-hint">正在只读加载模板「${esc(templateId)}」沙盒预览…</p>`;
    // Highlight selected card in template grid
    document.querySelectorAll("#workshop-template-grid [data-apply-template]").forEach((card) => {
      card.classList.toggle("is-previewing", card.getAttribute("data-apply-template") === templateId);
    });
    try {
      const data = await apiClient.previewWorldTemplate(templateId);
      this._previewData = data;
      this._renderSandboxPreview(data);
    } catch (err) {
      if (pane) pane.innerHTML = `<p class="mc-hint">加载模板预览失败：${esc(err.message || "未知错误")}</p>`;
    } finally {
      this._previewLoading = false;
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
      <p class="mc-hint">浏览模板不会写入数据库；点击下方按钮后可在影响确认框选择「新建独立方案」「仅套用室内户型」或「切换世界」，且应用前自动保存回档点。</p>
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
    if (!modal || !data) return;
    const sum = data.summary || {};
    const curWorld = store.state.world?.name || "当前世界";
    const curPlace = store.state.scene_snapshot?.place_name || "当前位置";
    const summaryEl = this._el("ws-apply-impact-summary");
    if (summaryEl) {
      summaryEl.innerHTML = `
        <strong>变更摘要：</strong>当前处于「${esc(curWorld)} · ${esc(curPlace)}」，即将套用模板「${esc(sum.world_name || data.template_id)}」（${Number(sum.place_count || 0)} 处地标、${Number(sum.room_count || 0)} 间房）。<br/>
        <span style="color:var(--mc-ok-ink);">🛡️ 安全保障：应用前将自动生成完整回档点（保留最近 20 个），应用后可随时一键回档！</span>
      `;
    }
    const nameInput = this._el("ws-apply-profile-name");
    if (nameInput) nameInput.value = `${sum.world_name || data.template_id} · 方案`;

    // Populate target building select for indoor_only mode
    const placeSel = this._el("ws-apply-indoor-target");
    if (placeSel) {
      const places = store.state.places || [];
      const curPid = store.state.scene_snapshot?.place_id || "";
      placeSel.innerHTML = places
        .map((p) => `<option value="${esc(p.place_id)}"${p.place_id === curPid ? " selected" : ""}>${esc(p.name)}</option>`)
        .join("");
    }
    this._selectApplyMode("new_profile");
    modal.classList.add("is-open");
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
  }

  async _executeConfirmedApply() {
    const data = this._previewData;
    if (!data?.template_id) return;
    const btn = this._el("btn-confirm-apply-template");
    if (btn) { btn.disabled = true; btn.textContent = "正在安全应用…"; }
    try {
      const mode = this._selectedApplyMode || "new_profile";
      const opts = { mode };
      if (mode === "new_profile") {
        opts.profile_name = this._el("ws-apply-profile-name")?.value?.trim() || "";
        opts.move_character = Boolean(this._el("ws-apply-move-char")?.checked);
        opts.sync_theme = opts.move_character;
      } else if (mode === "indoor_only") {
        opts.target_place_id = this._el("ws-apply-indoor-target")?.value || "";
      } else if (mode === "switch_world") {
        opts.keep_character_location = Boolean(this._el("ws-apply-keep-loc")?.checked);
        opts.sync_theme = true;
      }
      this._el("modal-world-apply-confirm")?.classList?.remove("is-open");
      await this.app.applyWorldTemplate?.(data.template_id, opts);
      await this.refreshSnapshots();
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "✨ 确认应用此方案"; }
    }
  }

  async refreshSnapshots() {
    try {
      const res = await apiClient.listWorldSnapshots({
        role_id: store.state.world?.role_id,
        limit: 60,
      });
      this._snapshots = {
        manual_slots: Array.isArray(res?.manual_slots) ? res.manual_slots : [],
        auto_snapshots: Array.isArray(res?.auto_snapshots) ? res.auto_snapshots : [],
      };
      this._renderSnapshotsPane();
    } catch (_) {
      /* ignore transient offline error */
    }
  }

  _renderSnapshotsPane() {
    const manualHost = this._el("ws-manual-slots-grid");
    const autoHost = this._el("ws-auto-rollback-grid");
    if (manualHost) {
      const list = this._snapshots.manual_slots;
      manualHost.innerHTML = list.length
        ? list
            .map(
              (s) => `
            <div class="mc-ws-slot-card">
              <div class="mc-card-head" style="margin-bottom:0;">
                <strong style="font-size:13.5px;color:var(--mc-text-strong);">${esc(s.name || s.world_name)}</strong>
                <span class="mc-badge mc-badge-accent">${s.world_mode === "custom" ? "手绘" : "实景"}</span>
              </div>
              <div class="mc-hint">${esc(s.world_name)} · ${Number(s.place_count || 0)} 地标 · ${Number(s.room_count || 0)} 间房${s.current_place_name ? ` · 位于「${esc(s.current_place_name)}」` : ""}</div>
              ${s.note ? `<p class="mc-hint" style="color:var(--mc-text);">${esc(s.note)}</p>` : ""}
              <div class="mc-hint">保存于 ${esc(fmtTime(s.created_at))} · 主题 ${esc(s.ui_theme || "muji_paper")}</div>
              <div class="mc-ws-slot-actions">
                <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" data-ws-restore="${esc(s.snapshot_id)}">🔄 一键切换</button>
                <button type="button" class="mc-btn mc-btn-xs" data-ws-clone="${esc(s.snapshot_id)}" data-ws-clone-name="${esc(s.name || s.world_name)}">📋 复制</button>
                <button type="button" class="mc-btn mc-btn-xs mc-btn-danger" data-ws-delete="${esc(s.snapshot_id)}">删除</button>
              </div>
            </div>`
            )
            .join("")
        : `<p class="mc-hint">尚未保存命名方案。在上方填写方案名点击「保存当前方案」，即可随时多世界无损切换。</p>`;
      this._bindSnapshotButtons(manualHost);
    }

    if (autoHost) {
      const list = this._snapshots.auto_snapshots;
      autoHost.innerHTML = list.length
        ? list
            .map(
              (s) => `
            <div class="mc-ws-slot-card is-auto">
              <div class="mc-card-head" style="margin-bottom:0;">
                <strong style="font-size:13px;color:var(--mc-text-strong);">${esc(s.name || s.world_name)}</strong>
                <span class="mc-badge">${esc(fmtTime(s.created_at))}</span>
              </div>
              <div class="mc-hint">${esc(s.world_name)} · ${Number(s.place_count || 0)} 地标 · ${Number(s.room_count || 0)} 间房${s.current_place_name ? ` · 伙伴在「${esc(s.current_place_name)}」` : ""}</div>
              <div class="mc-ws-slot-actions">
                <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" data-ws-restore="${esc(s.snapshot_id)}">↩ 回档至此</button>
                <button type="button" class="mc-btn mc-btn-xs mc-btn-ghost" data-ws-delete="${esc(s.snapshot_id)}">移除</button>
              </div>
            </div>`
            )
            .join("")
        : `<p class="mc-hint">暂无自动回档点；每次套用模板、人设生成或导入世界前会自动保留最近 20 个回档点。</p>`;
      this._bindSnapshotButtons(autoHost);
    }
  }

  _bindSnapshotButtons(container) {
    container.querySelectorAll("[data-ws-restore]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.getAttribute("data-ws-restore");
        if (!sid) return;
        btn.disabled = true;
        try {
          await this.app.restoreWorldSnapshot?.(sid);
          await this.refreshSnapshots();
        } finally {
          btn.disabled = false;
        }
      });
    });
    container.querySelectorAll("[data-ws-clone]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const baseName = btn.getAttribute("data-ws-clone-name") || "世界方案";
        try {
          await apiClient.createWorldSnapshot({
            role_id: store.state.world?.role_id,
            world_id: store.state.world?.world_id,
            slot_kind: "manual",
            name: `${baseName} · 副本`,
            note: "从方案列表快速复制",
          });
          this.app.ui?.toast?.(`已创建方案副本「${baseName} · 副本」`);
          await this.refreshSnapshots();
        } catch (err) {
          this.app.ui?.toast?.(err.message || "复制方案失败", "risk");
        }
      });
    });
    container.querySelectorAll("[data-ws-delete]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = btn.getAttribute("data-ws-delete");
        if (!sid) return;
        try {
          await apiClient.deleteWorldSnapshot(sid);
          this.app.ui?.toast?.("已删除该方案快照");
          await this.refreshSnapshots();
        } catch (err) {
          this.app.ui?.toast?.(err.message || "删除方案失败", "risk");
        }
      });
    });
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
    const toast = document.createElement("div");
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
      await this.app.restoreWorldSnapshot?.(rollbackSnapshotId);
      toast.remove();
    });
    stack.appendChild(toast);
  }
}
