/**
 * 陪伴地图 v2.3 · 虚拟世界上传地图精确编辑器 & AI 识图草稿预览控制器
 * ----------------------------------------------------------------------------
 * - 支持在上传的自定义世界地图 / 矢量画布上：
 *   1. 点击任意位置新增地标针（add_pin）
 *   2. 拖拽已有地标针（实时显示百分比坐标与定位十字）
 *   3. 依次点击两个地标连接或取消路线（add_route）
 *   4. 点击地标打开紧凑属性浮卡：编辑名称 / 类型 / 气候备注 / 迷雾状态 / 设为基地 / 设为伙伴当前位置 / 删除
 *   5. 载入 AI 识图提案进入草稿预览（绝不未经确认直接覆盖原世界！）
 * - 统一草稿预览 → 撤销 / 取消 / 显式保存（POST /api/world/editor/save）。
 */

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function deepClone(obj) {
  try {
    return structuredClone(obj);
  } catch (_) {
    return JSON.parse(JSON.stringify(obj ?? null));
  }
}

const PLACE_KINDS = Object.freeze([
  ["landmark", "地标"],
  ["home", "居所 / 基地"],
  ["station", "停靠站 / 港口"],
  ["park", "公园 / 自然风光"],
  ["cafe", "茶馆 / 咖啡馆"],
  ["bookstore", "书店 / 图书馆"],
  ["studio", "工坊 / 剧场"],
  ["tower", "高塔 / 遗迹"],
  ["airport", "空港 / 航站"],
  ["hotel", "旅舍 / 营地"],
]);

export class VirtualWorldEditor {
  constructor() {
    this.isOpen = false;
    this.tool = "select"; // "select" | "add_pin" | "add_route"
    this.routeFromId = null;
    this.selectedPlaceId = null;
    this.worldId = null;
    this.draftPlaces = null;
    this.draftEdges = null;
    this.homePlaceId = "";
    this.currentPlaceId = "";
    this.undoStack = [];
    this.changeCount = 0;
    this.visionSummary = "";
    this.dragReadout = null; // { x, y, normX, normY }
  }

  isDirty() {
    return Boolean(this.isOpen && this.changeCount > 0);
  }

  enter(state) {
    const wid = state?.world?.world_id || "";
    if (!this.isOpen || this.worldId !== wid) {
      this.worldId = wid;
      this.draftPlaces = deepClone(state?.places || []);
      this.draftEdges = deepClone(state?.edges || []);
      this.homePlaceId =
        (this.draftPlaces.find((p) => p.indoor_space_id || p.kind === "home") || {}).place_id || "";
      this.currentPlaceId = state?.scene_snapshot?.place_id || state?.presence?.current_place_id || "";
      this.undoStack = [];
      this.changeCount = 0;
      this.visionSummary = "";
    }
    this.isOpen = true;
    this.tool = "select";
    this.routeFromId = null;
  }

  exit() {
    this.isOpen = false;
    this.tool = "select";
    this.routeFromId = null;
    this.selectedPlaceId = null;
    this.draftPlaces = null;
    this.draftEdges = null;
    this.undoStack = [];
    this.changeCount = 0;
    this.visionSummary = "";
    this.dragReadout = null;
  }

  _ensureDraft(state) {
    if (!this.isOpen) this.enter(state);
    this.undoStack.push({
      places: deepClone(this.draftPlaces || []),
      edges: deepClone(this.draftEdges || []),
      homePlaceId: this.homePlaceId,
      currentPlaceId: this.currentPlaceId,
      changeCount: this.changeCount,
      selectedPlaceId: this.selectedPlaceId,
    });
    if (this.undoStack.length > 30) this.undoStack.shift();
  }

  getWorkingPlaces(state) {
    if (this.isOpen && Array.isArray(this.draftPlaces)) return this.draftPlaces;
    return state?.places || [];
  }

  getWorkingEdges(state) {
    if (this.isOpen && Array.isArray(this.draftEdges)) return this.draftEdges;
    return state?.edges || [];
  }

  setTool(tool) {
    if (["select", "add_pin", "add_route"].includes(tool)) {
      this.tool = tool;
      this.routeFromId = null;
    }
  }

  stageAddPin(state, normX, normY) {
    this._ensureDraft(state);
    const nx = Number(clamp(normX, 0.04, 0.96).toFixed(4));
    const ny = Number(clamp(normY, 0.05, 0.95).toFixed(4));
    const num = (this.draftPlaces?.length || 0) + 1;
    const placeId = `pin_${Date.now().toString(36)}_${num}`;
    const newPlace = {
      place_id: placeId,
      world_id: this.worldId,
      name: `新地标 ${num}`,
      city: state?.world?.name || "自设世界",
      region_name: "",
      kind: "landmark",
      summary: "点击右侧浮卡可编辑名称、气候备注或探索状态。",
      canvas_x: nx,
      canvas_y: ny,
      fog_state: "discovered",
      discovered: true,
      tags: [],
    };
    this.draftPlaces.push(newPlace);
    this.selectedPlaceId = placeId;
    this.tool = "select";
    this.changeCount += 1;
    return newPlace;
  }

  stageMovePin(state, placeId, normX, normY) {
    this._ensureDraft(state);
    const nx = Number(clamp(normX, 0.04, 0.96).toFixed(4));
    const ny = Number(clamp(normY, 0.05, 0.95).toFixed(4));
    const idx = (this.draftPlaces || []).findIndex((p) => p.place_id === placeId);
    if (idx < 0) {
      this.undoStack.pop();
      return null;
    }
    const cur = this.draftPlaces[idx];
    if (Math.abs(Number(cur.canvas_x) - nx) < 0.001 && Math.abs(Number(cur.canvas_y) - ny) < 0.001) {
      this.undoStack.pop();
      return cur;
    }
    this.draftPlaces[idx] = { ...cur, canvas_x: nx, canvas_y: ny };
    this.selectedPlaceId = placeId;
    this.changeCount += 1;
    return this.draftPlaces[idx];
  }

  stageUpdatePin(state, placeId, patch = {}) {
    this._ensureDraft(state);
    const idx = (this.draftPlaces || []).findIndex((p) => p.place_id === placeId);
    if (idx < 0) {
      this.undoStack.pop();
      return null;
    }
    const prev = this.draftPlaces[idx];
    const next = { ...prev };
    if (typeof patch.name === "string" && patch.name.trim()) next.name = patch.name.trim();
    if (typeof patch.kind === "string" && patch.kind.trim()) next.kind = patch.kind.trim();
    if (typeof patch.region_name === "string") next.region_name = patch.region_name.trim();
    if (typeof patch.summary === "string") next.summary = patch.summary.trim();
    if (typeof patch.fog_state === "string") {
      next.fog_state = patch.fog_state === "undiscovered" ? "undiscovered" : "discovered";
      next.discovered = next.fog_state !== "undiscovered";
    }
    if (patch.setAsHome) {
      this.homePlaceId = placeId;
      next.kind = "home";
    }
    if (patch.setAsCurrent) {
      this.currentPlaceId = placeId;
    }
    this.draftPlaces[idx] = next;
    this.changeCount += 1;
    return next;
  }

  stageDeletePin(state, placeId) {
    this._ensureDraft(state);
    if ((this.draftPlaces || []).length <= 1) {
      this.undoStack.pop();
      return false;
    }
    this.draftPlaces = this.draftPlaces.filter((p) => p.place_id !== placeId);
    this.draftEdges = (this.draftEdges || []).filter(
      (e) => e.from_place_id !== placeId && e.to_place_id !== placeId
    );
    if (this.selectedPlaceId === placeId) this.selectedPlaceId = null;
    if (this.homePlaceId === placeId) this.homePlaceId = this.draftPlaces[0]?.place_id || "";
    if (this.currentPlaceId === placeId) this.currentPlaceId = this.draftPlaces[0]?.place_id || "";
    this.changeCount += 1;
    return true;
  }

  stageToggleRoute(state, fromId, toId, mode = "walk") {
    if (!fromId || !toId || fromId === toId) return null;
    this._ensureDraft(state);
    const matchIdx = (this.draftEdges || []).findIndex(
      (e) =>
        (e.from_place_id === fromId && e.to_place_id === toId) ||
        (e.from_place_id === toId && e.to_place_id === fromId)
    );
    if (matchIdx >= 0) {
      this.draftEdges.splice(matchIdx, 1);
      this.changeCount += 1;
      return { action: "removed" };
    }
    const a = this.draftPlaces.find((p) => p.place_id === fromId);
    const b = this.draftPlaces.find((p) => p.place_id === toId);
    const dist = a && b ? Math.hypot((a.canvas_x || 0.5) - (b.canvas_x || 0.5), (a.canvas_y || 0.5) - (b.canvas_y || 0.5)) : 0.25;
    const durationMin = Math.max(8, Math.min(240, Math.round(dist * 120)));
    const edge = {
      edge_id: `edge_${Date.now().toString(36)}`,
      world_id: this.worldId,
      from_place_id: fromId,
      to_place_id: toId,
      mode,
      duration_min: durationMin,
      label: mode === "rail" ? "巡航路线" : "探索路线",
    };
    this.draftEdges.push(edge);
    this.changeCount += 1;
    return { action: "added", edge };
  }

  loadVisionProposal(state, proposal) {
    const draftObj = proposal?.draft && typeof proposal.draft === "object" ? proposal.draft : proposal;
    const rawList = Array.isArray(draftObj?.places)
      ? draftObj.places
      : Array.isArray(draftObj?.nodes)
      ? draftObj.nodes
      : [];
    if (!rawList.length) return false;
    this._ensureDraft(state);
    const existingIndoor = (state?.places || []).find((p) => p.indoor_space_id)?.indoor_space_id || null;
    const mappedNodes = rawList.map((n, idx) => ({
      place_id: String(n.place_id || `vision_${idx + 1}`),
      world_id: this.worldId,
      name: String(n.name || `识别地标 ${idx + 1}`),
      city: String(n.city || n.region_name || draftObj.world_title || draftObj.world_name || state?.world?.name || "自设世界"),
      region_name: String(n.region_name || n.city || ""),
      kind: String(n.kind || (idx === 0 ? "home" : "landmark")),
      summary: String(n.summary || ""),
      canvas_x: clamp(Number(n.canvas_x ?? n.x_pct ?? 0.5), 0.04, 0.96),
      canvas_y: clamp(Number(n.canvas_y ?? n.y_pct ?? 0.5), 0.05, 0.95),
      fog_state: idx === 0 ? "home" : String(n.fog_state || "visited"),
      discovered: idx === 0 || (String(n.fog_state || "visited") !== "heard" && String(n.fog_state || "visited") !== "undiscovered"),
      ...(idx === 0 && existingIndoor ? { indoor_space_id: existingIndoor } : {}),
    }));
    const validIds = new Set(mappedNodes.map((n) => n.place_id));
    const rawRoutes = Array.isArray(draftObj?.routes) ? draftObj.routes : [];
    const mappedRoutes = rawRoutes
      .filter((r) => validIds.has(r.from_place_id) && validIds.has(r.to_place_id) && r.from_place_id !== r.to_place_id)
      .map((r, idx) => ({
        edge_id: `vision_edge_${idx + 1}`,
        world_id: this.worldId,
        from_place_id: r.from_place_id,
        to_place_id: r.to_place_id,
        mode: String(r.mode || "walk"),
        duration_min: Math.max(5, Math.min(720, Number(r.duration_min || r.duration_minutes || 20))),
        label: String(r.label || "识别路线"),
      }));

    this.draftPlaces = mappedNodes;
    this.draftEdges = mappedRoutes;
    const recHome = String(draftObj?.recommended_home_id || "");
    this.homePlaceId = validIds.has(recHome) ? recHome : mappedNodes[0]?.place_id || "";
    this.currentPlaceId = this.homePlaceId;
    this.selectedPlaceId = this.homePlaceId || null;
    this.visionSummary = String(proposal?.message || draftObj?.summary || `AI 已识别 ${mappedNodes.length} 处地标与 ${mappedRoutes.length} 条路线`);
    this.changeCount += 1;
    return true;
  }

  undo() {
    if (!this.undoStack.length) return false;
    const prev = this.undoStack.pop();
    this.draftPlaces = prev.places;
    this.draftEdges = prev.edges;
    this.homePlaceId = prev.homePlaceId;
    this.currentPlaceId = prev.currentPlaceId;
    this.changeCount = prev.changeCount;
    this.selectedPlaceId = prev.selectedPlaceId;
    return true;
  }

  buildSavePayload(worldId, roleId) {
    return {
      world_id: worldId || this.worldId,
      role_id: roleId || undefined,
      places: deepClone(this.draftPlaces || []),
      edges: deepClone(this.draftEdges || []),
      home_place_id: this.homePlaceId || undefined,
      current_place_id: this.currentPlaceId || undefined,
    };
  }

  renderDraftBar(barEl, callbacks = {}) {
    if (!barEl) return;
    if (!this.isOpen) {
      barEl.hidden = true;
      barEl.innerHTML = "";
      return;
    }
    barEl.hidden = false;
    const statusText = this.visionSummary
      ? `✨ ${this.visionSummary}（待确认保存）`
      : this.tool === "add_pin"
      ? "➕ 点击地图任意位置即可新增地标针"
      : this.tool === "add_route"
      ? this.routeFromId
        ? "🔗 已选起点，请点击终点地标连接/断开路线"
        : "🔗 请依次点击两个地标连接或断开路线"
      : `✏️ 编辑预览中 · ${this.changeCount} 处未保存改动（拖拽地标调位，单击编辑属性）`;

    barEl.innerHTML = `
      <span class="mc-draft-bar-status">
        <span class="mc-draft-bar-dot" aria-hidden="true"></span>
        <span>${esc(statusText)}</span>
      </span>
      <div class="mc-draft-bar-actions">
        <button type="button" class="mc-btn mc-btn-sm ${this.tool === "select" ? "mc-btn-primary" : ""}" data-vw-tool="select">🖱️ 选点拖拽</button>
        <button type="button" class="mc-btn mc-btn-sm ${this.tool === "add_pin" ? "mc-btn-primary" : ""}" data-vw-tool="add_pin">➕ 添地标</button>
        <button type="button" class="mc-btn mc-btn-sm ${this.tool === "add_route" ? "mc-btn-primary" : ""}" data-vw-tool="add_route">🔗 连路线</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-vw-undo" ${this.undoStack.length ? "" : "disabled"}>↩ 撤销</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-vw-cancel">取消</button>
        <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-vw-save" ${this.changeCount > 0 ? "" : "disabled"}>💾 保存世界修改</button>
      </div>
    `;

    barEl.querySelectorAll("[data-vw-tool]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.setTool(btn.getAttribute("data-vw-tool"));
        callbacks.onChange?.();
      });
    });
    barEl.querySelector("#btn-vw-undo")?.addEventListener("click", () => {
      if (this.undo()) callbacks.onChange?.();
    });
    barEl.querySelector("#btn-vw-cancel")?.addEventListener("click", () => {
      this.exit();
      callbacks.onCancel?.();
    });
    barEl.querySelector("#btn-vw-save")?.addEventListener("click", () => {
      callbacks.onSave?.();
    });
  }

  renderPinPopover(popEl, state, callbacks = {}) {
    if (!popEl) return;
    if (!this.isOpen || !this.selectedPlaceId) {
      popEl.hidden = true;
      popEl.innerHTML = "";
      return;
    }
    const pin = (this.draftPlaces || []).find((p) => p.place_id === this.selectedPlaceId);
    if (!pin) {
      popEl.hidden = true;
      popEl.innerHTML = "";
      return;
    }
    popEl.hidden = false;
    const isHome = pin.place_id === this.homePlaceId;
    const isCurrent = pin.place_id === this.currentPlaceId;
    const fogVal = pin.fog_state === "undiscovered" || pin.discovered === false ? "undiscovered" : "discovered";
    const kindOpts = PLACE_KINDS.map(
      ([k, lbl]) => `<option value="${esc(k)}" ${pin.kind === k ? "selected" : ""}>${esc(lbl)}</option>`
    ).join("");

    popEl.innerHTML = `
      <div class="mc-vw-pin-head">
        <h4 class="mc-vw-pin-title">📍 编辑地标属性</h4>
        <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-vw-pin-close" aria-label="关闭属性浮卡">✕</button>
      </div>
      <div class="mc-vw-pin-coords">坐标：X ${(Number(pin.canvas_x || 0.5) * 100).toFixed(1)}% · Y ${(Number(pin.canvas_y || 0.5) * 100).toFixed(1)}%</div>
      <div class="mc-field">
        <label class="mc-label" for="vw-pin-name">地标名称</label>
        <input type="text" class="mc-input mc-input-sm" id="vw-pin-name" value="${esc(pin.name || "")}" />
      </div>
      <div class="mc-grid-2">
        <div class="mc-field">
          <label class="mc-label" for="vw-pin-kind">地标类型</label>
          <select class="mc-select mc-input-sm" id="vw-pin-kind">${kindOpts}</select>
        </div>
        <div class="mc-field">
          <label class="mc-label" for="vw-pin-fog">迷雾状态</label>
          <select class="mc-select mc-input-sm" id="vw-pin-fog">
            <option value="discovered" ${fogVal === "discovered" ? "selected" : ""}>已探索点亮</option>
            <option value="undiscovered" ${fogVal === "undiscovered" ? "selected" : ""}>未访迷雾</option>
          </select>
        </div>
      </div>
      <div class="mc-field">
        <label class="mc-label" for="vw-pin-region">区域 / 气候备注</label>
        <input type="text" class="mc-input mc-input-sm" id="vw-pin-region" value="${esc(pin.region_name || pin.city || "")}" placeholder="如：北境雪原 · 微雪" />
      </div>
      <div class="mc-field">
        <label class="mc-label" for="vw-pin-summary">地点简介</label>
        <input type="text" class="mc-input mc-input-sm" id="vw-pin-summary" value="${esc(pin.summary || "")}" placeholder="一句话描述这里的风貌与故事" />
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <button type="button" class="mc-btn mc-btn-sm ${isHome ? "mc-btn-primary" : ""}" id="btn-vw-pin-home">${isHome ? "✓ 已为基地" : "🏠 设为基地"}</button>
        <button type="button" class="mc-btn mc-btn-sm ${isCurrent ? "mc-btn-primary" : ""}" id="btn-vw-pin-current">${isCurrent ? "✓ 伙伴在此" : "🩷 伙伴当前位置"}</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-vw-pin-apply">应用属性</button>
        <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-vw-pin-delete" style="color:var(--mc-risk-ink);">🗑 删除</button>
      </div>
    `;

    const collectAndApply = (extra = {}) => {
      this.stageUpdatePin(state, pin.place_id, {
        name: popEl.querySelector("#vw-pin-name")?.value || pin.name,
        kind: popEl.querySelector("#vw-pin-kind")?.value || pin.kind,
        fog_state: popEl.querySelector("#vw-pin-fog")?.value || fogVal,
        region_name: popEl.querySelector("#vw-pin-region")?.value ?? "",
        summary: popEl.querySelector("#vw-pin-summary")?.value ?? "",
        ...extra,
      });
      callbacks.onChange?.();
    };

    popEl.querySelector("#btn-vw-pin-close")?.addEventListener("click", () => {
      this.selectedPlaceId = null;
      callbacks.onChange?.();
    });
    popEl.querySelector("#btn-vw-pin-apply")?.addEventListener("click", () => collectAndApply());
    popEl.querySelector("#btn-vw-pin-home")?.addEventListener("click", () => collectAndApply({ setAsHome: true }));
    popEl.querySelector("#btn-vw-pin-current")?.addEventListener("click", () => collectAndApply({ setAsCurrent: true }));
    popEl.querySelector("#btn-vw-pin-delete")?.addEventListener("click", () => {
      if (this.stageDeletePin(state, pin.place_id)) callbacks.onChange?.();
    });
  }
}
