/**
 * 陪伴地图 v2.3 · 室内「房型改造」可视化建筑面板 + 空置空间提示横幅
 * ----------------------------------------------------------------------------
 * - 室内工坊第 4 标签页「📐 房型改造」：
 *   1) ✨ 一句话 AI 辅助改造户型（纯草稿预览，支持撤销/保存，绝不自动覆盖！）
 *   2) 当前房间结构微调（重命名、房型种类、8px 网格尺寸 X/Y/W/H、门位朝向、删除房间）
 *   3) 新增房间（指定房间名、类型、所属楼层，自动排布写入草稿）
 * - 空置室内空间横幅：当伙伴当前不在该室内空间时，清晰展示实际位置与 1 键前往按钮
 */

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const ROOM_KIND_OPTIONS = Object.freeze([
  { id: "living", label: "客厅 / 起居" },
  { id: "bedroom", label: "卧室 / 寝居" },
  { id: "study", label: "书房 / 阅览" },
  { id: "music", label: "琴房 / 音乐室" },
  { id: "atelier", label: "画室 / 手作" },
  { id: "tea", label: "茶室 / 和室" },
  { id: "kitchen", label: "厨房 / 备餐" },
  { id: "dining", label: "餐厅 / 会客" },
  { id: "balcony", label: "阳台 / 阳光房" },
  { id: "courtyard", label: "庭院 / 花园" },
  { id: "observatory", label: "观星室 / 露台" },
  { id: "alchemy", label: "工坊 / 实验室" },
  { id: "hallway", label: "玄关 / 走廊" },
]);

const DOOR_ORIENTATIONS = Object.freeze([
  { id: "top", label: "上墙门" },
  { id: "bottom", label: "下墙门" },
  { id: "left", label: "左墙门" },
  { id: "right", label: "右墙门" },
]);

function cleanPlaceTitle(name) {
  return String(name || "").replace(/\s*[\(（][^)）]*[\)）]\s*/g, "").trim() || String(name || "");
}

/**
 * 渲染 5 种公共场所专属模块化矢量家具（咖啡吧台 / 圆桌 / 舞台 / 陈列展架 / 长椅）。
 */
export function renderVenueFurnitureSvg(rawType, x, y, w, h, { stroke, fill, wood, fabric, accent }) {
  switch (rawType) {
    case "coffee_bar":
      return `
        <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="${wood}" stroke="${stroke}" stroke-width="1.4" opacity="0.92" />
        <rect x="${x + 6}" y="${y + 5}" width="${Math.min(34, w * 0.28)}" height="${Math.max(10, h - 10)}" rx="3" fill="${fill}" stroke="${stroke}" stroke-width="1" />
        <circle cx="${x + w * 0.56}" cy="${y + h * 0.5}" r="${Math.min(6, h * 0.22)}" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${x + w * 0.74}" cy="${y + h * 0.5}" r="${Math.min(5, h * 0.18)}" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.9" />
        <line x1="${x + 4}" y1="${y + h - 4}" x2="${x + w - 4}" y2="${y + h - 4}" stroke="${accent}" stroke-width="1.2" opacity="0.55" />
      `;
    case "round_table": {
      const cx = x + w * 0.5;
      const cy = y + h * 0.5;
      const r = Math.max(8, Math.min(w, h) * 0.34);
      return `
        <circle cx="${x + 6}" cy="${cy}" r="5" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${x + w - 6}" cy="${cy}" r="5" fill="${fabric}" stroke="${stroke}" stroke-width="0.9" />
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="${wood}" stroke="${stroke}" stroke-width="1.3" opacity="0.92" />
        <circle cx="${cx - 4}" cy="${cy - 2}" r="2.6" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.7" />
        <circle cx="${cx + 4}" cy="${cy + 3}" r="2.2" fill="var(--mc-surface-raised)" stroke="${stroke}" stroke-width="0.7" />
      `;
    }
    case "stage":
      return `
        <path d="M ${x} ${y + 6} Q ${x + w * 0.5} ${y - 4} ${x + w} ${y + 6} L ${x + w} ${y + h - 6} Q ${x + w * 0.5} ${y + h + 4} ${x} ${y + h - 6} Z" fill="${wood}" fill-opacity="0.34" stroke="${stroke}" stroke-width="1.5" />
        <line x1="${x + 12}" y1="${y + h - 12}" x2="${x + w - 12}" y2="${y + h - 12}" stroke="${accent}" stroke-width="1.3" stroke-dasharray="5 3" opacity="0.7" />
        <line x1="${x + 24}" y1="${y + h - 6}" x2="${x + w - 24}" y2="${y + h - 6}" stroke="${stroke}" stroke-width="0.9" opacity="0.55" />
      `;
    case "display_shelf":
      return `
        <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="3" fill="${fill}" stroke="${stroke}" stroke-width="1.3" />
        <line x1="${x + 3}" y1="${y + h * 0.5}" x2="${x + w - 3}" y2="${y + h * 0.5}" stroke="${stroke}" stroke-width="0.9" />
        <rect x="${x + 7}" y="${y + 4}" width="${Math.max(8, w * 0.22)}" height="${Math.max(6, h * 0.32)}" rx="1.5" fill="${accent}" fill-opacity="0.35" stroke="${stroke}" stroke-width="0.7" />
        <rect x="${x + w * 0.42}" y="${y + 4}" width="${Math.max(8, w * 0.22)}" height="${Math.max(6, h * 0.32)}" rx="1.5" fill="${wood}" fill-opacity="0.45" stroke="${stroke}" stroke-width="0.7" />
        <circle cx="${x + w * 0.82}" cy="${y + h * 0.72}" r="${Math.min(4.5, h * 0.18)}" fill="var(--mc-window-glow)" stroke="${stroke}" stroke-width="0.7" />
      `;
    case "bench":
      return `
        <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="4" fill="${wood}" stroke="${stroke}" stroke-width="1.3" opacity="0.88" />
        <line x1="${x + 4}" y1="${y + h * 0.34}" x2="${x + w - 4}" y2="${y + h * 0.34}" stroke="${stroke}" stroke-width="0.8" opacity="0.55" />
        <line x1="${x + 4}" y1="${y + h * 0.68}" x2="${x + w - 4}" y2="${y + h * 0.68}" stroke="${stroke}" stroke-width="0.8" opacity="0.55" />
      `;
    default:
      return "";
  }
}

/**
 * 渲染多地点室内空间切换器：伙伴当前所在地点始终置顶，>4 个空间时自动收拢为紧凑下拉框防止换行。
 */
export function renderIndoorSpaceSwitcher({ spaces = [], activeSpace, snap, isCommuting = false }) {
  const list = Array.isArray(spaces) ? spaces : [];
  const curPid = !isCommuting ? String(snap?.place_id || "") : "";
  const curName = cleanPlaceTitle(snap?.place_name || "当前地点");
  const curHasSpace = Boolean(curPid && list.some((sp) => sp.place_id === curPid || sp.companion_present));

  // Pin companion's current space first
  const ordered = [...list].sort((a, b) => {
    const aLive = a.companion_present || (curPid && a.place_id === curPid) ? 1 : 0;
    const bLive = b.companion_present || (curPid && b.place_id === curPid) ? 1 : 0;
    return bLive - aLive;
  });

  const ensureChip =
    curPid && !curHasSpace
      ? `<button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-ensure-place-indoor="${esc(curPid)}" title="零等待展开伙伴当前所在地的室内平面图">✨ 展开「${esc(curName)}」</button>`
      : "";

  if (ordered.length <= 1 && !ensureChip) return "";

  if (ordered.length > 4) {
    const opts = ordered
      .map(
        (sp) =>
          `<option value="${esc(sp.space_id)}" ${sp.space_id === activeSpace?.space_id ? "selected" : ""}>${sp.companion_present ? "● " : ""}${esc(sp.name)}</option>`
      )
      .join("");
    return `<div style="display:flex;gap:6px;align-items:center;flex-wrap:nowrap;">${ensureChip}<select class="mc-select mc-select-compact" data-role="indoor-space-select" aria-label="切换室内平面图" style="max-width:210px;">${opts}</select></div>`;
  }

  return `<div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">${ensureChip}${ordered
    .map(
      (sp) =>
        `<button type="button" class="mc-btn mc-btn-sm ${sp.space_id === activeSpace?.space_id ? "is-active" : ""}" data-switch-space="${esc(sp.space_id)}">${sp.companion_present ? '<span class="mc-space-live-dot" title="伙伴在此空间"></span>' : ""}${esc(sp.name)}</button>`
    )
    .join("")}</div>`;
}

/**
 * 调用后端 POST /api/indoor/ensure 为任意地点秒速展开并切换室内平面图。
 */
export async function ensureAndSwitchToPlaceIndoor(placeId, { apiClient, store, worldId = null } = {}) {
  if (!placeId || !apiClient || !store) return null;
  const res = await apiClient.post("/indoor/ensure", {
    place_id: placeId,
    world_id: worldId || store.state?.world?.world_id,
    role_id: store.state?.world?.role_id,
    scope: store.state?.scope || "private",
  });
  if (res) {
    store.applyLivePatch(res, "indoor_ensure");
    const spId = res.indoor_space?.space_id || null;
    if (spId) {
      store.set(
        {
          activeView: "indoor",
          activeIndoorSpaceId: spId,
          activeIndoorFloorId: null,
          inspectedRoomId: null,
        },
        "indoor_ensure_switch"
      );
    }
  }
  return res;
}

/**
 * 构建空置空间优雅提示横幅（杜绝“幽灵头像”的同时告知伙伴真实去向，支持一键展开当前地点平面图）。
 */
export function renderUnoccupiedSpaceBanner({ space, snap, roleName, companionSpace, isCommuting }) {
  const actualPlace = cleanPlaceTitle(snap?.place_name || "城中别处");
  const actualCity = snap?.city ? `${snap.city} · ` : "";
  const tr = snap?.transit || null;
  const toPlace = cleanPlaceTitle(tr?.to_place_name || tr?.to_city || actualPlace);
  const modeLabel = tr?.mode_label ? `乘${tr.mode_label}` : "";
  const locationText = isCommuting
    ? `正在${modeLabel}前往「${toPlace}」的途中`
    : `目前在 ${actualCity}${actualPlace}${snap?.room_name ? ` · ${snap.room_name}` : ""}`;

  const canEnsureCurrent = Boolean(!isCommuting && !companionSpace && snap?.place_id);
  const ensureBtnHtml = canEnsureCurrent
    ? `<button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-indoor-ensure-current-place" data-ensure-place-indoor="${esc(snap.place_id)}">✨ 展开「${esc(actualPlace)}」室内平面</button>`
    : "";
  const ctaLabel = companionSpace
    ? `📍 前往TA所在空间（${companionSpace.name}）`
    : "🗺️ 去地图看看TA在哪里";
  const gotoBtnClass = canEnsureCurrent ? "mc-btn mc-btn-sm" : "mc-btn mc-btn-sm mc-btn-primary";

  return `
    <div class="mc-unoccupied-banner" id="mc-indoor-unoccupied-banner" role="status">
      <div class="mc-unoccupied-banner-text">
        <span class="mc-unoccupied-dot" aria-hidden="true"></span>
        <span class="mc-unoccupied-banner-copy"><strong>当前空置</strong> · ${esc(roleName)} ${esc(locationText)}</span>
      </div>
      <div class="mc-unoccupied-banner-actions">
        ${ensureBtnHtml}
        <button type="button" class="${gotoBtnClass}" id="btn-indoor-goto-companion-space" data-target-space="${esc(companionSpace?.space_id || "")}">
          ${esc(ctaLabel)}
        </button>
      </div>
    </div>
  `;
}

/**
 * 渲染右侧悬浮工坊抽屉中的「📐 房型改造」标签页 HTML。
 */
export function renderIndoorArchitectTab({
  activeSpace,
  floors,
  allRooms,
  activeFloorId,
  activeRoom,
  roomPickerBlock,
  aiRemodelBusy = false,
  aiRemodelNotice = null,
}) {
  const floorOpts = floors
    .map(
      (fl) =>
        `<option value="${esc(fl.floor_id)}" ${fl.floor_id === activeFloorId ? "selected" : ""}>${esc(fl.label || fl.floor_id)}</option>`
    )
    .join("");

  const kindOptsFor = (current) =>
    ROOM_KIND_OPTIONS.map(
      (k) => `<option value="${esc(k.id)}" ${k.id === current ? "selected" : ""}>${esc(k.label)}</option>`
    ).join("");

  const curDoorOri = String(activeRoom?.door?.orientation || "bottom").toLowerCase();
  const doorBtns = DOOR_ORIENTATIONS.map(
    (d) =>
      `<button type="button" class="mc-btn mc-btn-sm ${curDoorOri === d.id ? "mc-btn-primary" : "mc-btn-quiet"}" data-arch-door="${d.id}">${d.label}</button>`
  ).join("");

  const aiNoticeHtml = aiRemodelNotice
    ? `<div class="mc-arch-ai-result">
         <div class="mc-arch-ai-summary">✨ ${esc(aiRemodelNotice.summary || "已生成改造预览")}</div>
         ${
           Array.isArray(aiRemodelNotice.changes) && aiRemodelNotice.changes.length
             ? `<ul class="mc-arch-ai-list">${aiRemodelNotice.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`
             : ""
         }
         <div class="mc-hint">${aiRemodelNotice.stale ? "布局已变化，此预览仅供比较。请重新生成。" : "预览尚未应用，加入草稿后仍可撤销。"}</div>
         <button type="button" class="mc-btn mc-btn-sm" data-action="arch-apply-preview" ${aiRemodelNotice.stale ? "disabled" : ""}>应用预览</button>
       </div>`
    : "";

  const vbParts = Array.isArray(activeSpace?.viewbox)
    ? activeSpace.viewbox.map(Number)
    : String(activeSpace?.viewbox || "0 0 640 440").trim().split(/\s+/).map(Number);
  const vbW = Math.max(640, Number.isFinite(vbParts[2]) && vbParts[2] > 0 ? vbParts[2] : 640);
  const vbH = Math.max(440, Number.isFinite(vbParts[3]) && vbParts[3] > 0 ? vbParts[3] : 440);
  const maxX = Math.max(120, Math.round(vbW - 104));
  const maxY = Math.max(112, Math.round(vbH - 104));
  const maxW = Math.max(160, Math.round(vbW - 48));
  const maxH = Math.max(140, Math.round(vbH - 72));

  const roomEditorBlock = activeRoom
    ? `
      ${roomPickerBlock}
      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>📐 房间结构与尺寸（8px 网格对齐）</span>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" data-action="arch-delete-room" ${allRooms.length <= 1 ? "disabled" : ""} title="删除当前房间（至少保留 1 间）">🗑 删除</button>
        </div>
        <div class="mc-arch-grid-2">
          <label class="mc-arch-field">
            <span>房间名称</span>
            <input type="text" class="mc-input mc-input-sm" data-arch-field="name" value="${esc(activeRoom.name || "")}" maxlength="28" />
          </label>
          <label class="mc-arch-field">
            <span>房间类型</span>
            <select class="mc-select mc-select-compact" data-arch-field="kind">${kindOptsFor(activeRoom.kind)}</select>
          </label>
        </div>
        <div class="mc-arch-grid-4">
          <label class="mc-arch-field">
            <span>X</span>
            <input type="number" step="8" min="24" max="${maxX}" class="mc-input mc-input-sm" data-arch-field="x" value="${Math.round(Number(activeRoom.x || 32))}" />
          </label>
          <label class="mc-arch-field">
            <span>Y</span>
            <input type="number" step="8" min="40" max="${maxY}" class="mc-input mc-input-sm" data-arch-field="y" value="${Math.round(Number(activeRoom.y || 48))}" />
          </label>
          <label class="mc-arch-field">
            <span>宽 W</span>
            <input type="number" step="8" min="80" max="${maxW}" class="mc-input mc-input-sm" data-arch-field="w" value="${Math.round(Number(activeRoom.w || 240))}" />
          </label>
          <label class="mc-arch-field">
            <span>高 H</span>
            <input type="number" step="8" min="72" max="${maxH}" class="mc-input mc-input-sm" data-arch-field="h" value="${Math.round(Number(activeRoom.h || 168))}" />
          </label>
        </div>
        <div class="mc-arch-field">
          <span>门扇所在墙面</span>
          <div class="mc-arch-door-row">${doorBtns}</div>
        </div>
      </div>
    `
    : `<p class="mc-hint">请先在左侧平面图选择一个房间进行结构微调。</p>`;

  return `
    <div class="mc-indoor-studio-block mc-arch-ai-card">
      <div class="mc-studio-subhead">
        <span>✨ 一句话 AI 辅助改造户型</span>
        <span class="mc-badge mc-badge-accent">草稿预览</span>
      </div>
      <textarea class="mc-input mc-arch-ai-input" rows="2" data-role="arch-ai-prompt" aria-label="改造要求" placeholder="例如：二楼加一间和风茶室，把书房改成带三角钢琴的琴房，地面换人字拼木"></textarea>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <span class="mc-hint" style="margin:0;">生成后仅预览，点「💾 保存修改」才生效</span>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="arch-ai-remodel" ${aiRemodelBusy ? "disabled" : ""}>
          ${aiRemodelBusy ? "正在构思方案…" : "✨ 生成改造预览"}
        </button>
      </div>
      ${aiNoticeHtml}
    </div>

    ${roomEditorBlock}

    <div class="mc-indoor-studio-block">
      <div class="mc-studio-subhead">
        <span>＋ 新增房间</span>
        <span class="mc-badge">${allRooms.length} 间房</span>
      </div>
      <div class="mc-arch-grid-2">
        <input type="text" class="mc-input mc-input-sm" data-role="arch-new-room-name" placeholder="房间名（如 星空琴房 / 阳光茶室）" maxlength="28" />
        <select class="mc-select mc-select-compact" data-role="arch-new-room-kind">${kindOptsFor("music")}</select>
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <select class="mc-select mc-select-compact" data-role="arch-new-room-floor" style="flex:1;">${floorOpts}</select>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="arch-add-room">＋ 添加到草稿</button>
      </div>
    </div>
  `;
}

/**
 * 绑定「📐 房型改造」标签页的所有草稿预览交互事件。
 */
export function bindIndoorArchitectEvents(container, { activeSpace, activeRoom, callbacks }) {
  if (!container) return;

  // 房间属性微调（名称 / 类型 / X Y W H）
  container.querySelectorAll("[data-arch-field]").forEach((el) => {
    el.addEventListener("change", () => {
      if (!activeRoom) return;
      const field = el.getAttribute("data-arch-field");
      const val = ["x", "y", "w", "h"].includes(field) ? Number(el.value) : el.value;
      callbacks.onDraftRoomUpdate?.(activeRoom.room_id, { [field]: val });
    });
  });

  // 门位朝向切换
  container.querySelectorAll("[data-arch-door]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!activeRoom) return;
      callbacks.onDraftRoomUpdate?.(activeRoom.room_id, {
        doorOrientation: btn.getAttribute("data-arch-door"),
      });
    });
  });

  // 删除房间
  container.querySelector('[data-action="arch-delete-room"]')?.addEventListener("click", () => {
    if (!activeRoom) return;
    callbacks.onDraftDeleteRoom?.(activeRoom.room_id);
  });

  // 新增房间
  container.querySelector('[data-action="arch-add-room"]')?.addEventListener("click", () => {
    const nameInput = container.querySelector('[data-role="arch-new-room-name"]');
    const kindSel = container.querySelector('[data-role="arch-new-room-kind"]');
    const floorSel = container.querySelector('[data-role="arch-new-room-floor"]');
    const name = nameInput?.value?.trim() || "新建房间";
    const kind = kindSel?.value || "living";
    const floorId = floorSel?.value || "F1";
    callbacks.onDraftAddRoom?.(floorId, { name, kind });
  });

  const prompt = container.querySelector('[data-role="arch-ai-prompt"]');
  if (prompt) {
    prompt.value = callbacks.aiPrompt || "";
    prompt.addEventListener("input", () => callbacks.onPromptInput?.(prompt.value));
  }
  container.querySelector('[data-action="arch-apply-preview"]')?.addEventListener("click", () => callbacks.onApplyPreview?.());

  // ✨ 一句话 AI 辅助改造户型（纯 Draft Preview）
  container.querySelector('[data-action="arch-ai-remodel"]')?.addEventListener("click", () => {
    const promptEl = container.querySelector('[data-role="arch-ai-prompt"]');
    const instruction = promptEl?.value?.trim() || "";
    if (!instruction) {
      promptEl?.focus?.();
      return;
    }
    callbacks.onAiRemodelRequest?.(instruction, activeSpace?.space_id);
  });
}

/**
 * 组装室内工坊右侧抽屉与草稿控制器的全部回调（软装 / 地板 / 房型改造 / 楼层 / AI 预览）。
 */
export function buildIndoorStudioCallbacks(renderer, serverSpace, workingSpace) {
  const draft = renderer.draft;
  const current = () => draft === renderer.draft && renderer.state.activeView === "indoor";
  const rerender = () => { if (current()) renderer.render(renderer.state); };
  return {
    drawerMode: true,
    workingSpace,
    activeTab: renderer.draft.activeStudioTab,
    aiRemodelBusy: Boolean(draft.previewBusy),
    aiRemodelNotice: draft.preview && { ...draft.preview, stale: draft.preview.revision !== draft.draftRevision || draft.conflict },
    aiPrompt: draft.prompt,
    onPromptInput: value => { draft.prompt = value; },
    onApplyPreview: () => {
      const preview = draft.preview;
      if (!current() || !preview || preview.revision !== draft.draftRevision || draft.conflict) return;
      if (draft.stageApplyAiRemodelDraft(serverSpace, preview.layout)) {
        draft.preview = null;
        rerender();
      }
    },
    onCloseDrawer: () => renderer.callbacks.onToggleIndoorStudio?.(false),
    onChangeTab: (tab) => {
      renderer.draft.activeStudioTab = tab;
      rerender();
    },
    onSelectStudioRoom: (rid, fid) => renderer.callbacks.onSwitchFloor?.(fid, rid),
    onSelectFurniture: (rid, idx) => {
      renderer.draft.selectFurniture(rid, idx);
      rerender();
    },
    onDraftFlooring: (rid, matId) => {
      if (renderer.draft.stageFlooring(serverSpace, rid, matId)) rerender();
    },
    onDraftAddFurniture: (rid, preset) => {
      if (renderer.draft.stageAddFurniture(serverSpace, rid, preset)) rerender();
    },
    onDraftRotateFurniture: (rid, idx) => {
      if (renderer.draft.stageRotateFurniture(serverSpace, rid, idx)) rerender();
    },
    onDraftCycleVariant: (rid, idx) => {
      if (renderer.draft.stageCycleFurnitureVariant(serverSpace, rid, idx)) rerender();
    },
    onDraftRemoveFurniture: (rid, idx) => {
      if (renderer.draft.stageRemoveFurniture(serverSpace, rid, idx)) rerender();
    },
    onDraftSetRoomFurniture: (rid, list) => {
      if (renderer.draft.stageUpdateRoomFurniture(serverSpace, rid, list)) rerender();
    },
    onDraftRoomUpdate: (rid, patch) => {
      if (renderer.draft.stageRoomUpdate(serverSpace, rid, patch)) rerender();
    },
    onDraftAddRoom: (fid, spec) => {
      const newRid = renderer.draft.stageAddRoom(serverSpace, fid, spec);
      if (newRid) {
        renderer.callbacks.onSwitchFloor?.(fid, newRid);
        rerender();
      }
    },
    onDraftDeleteRoom: (rid) => {
      const fallbackRid = renderer.draft.stageDeleteRoom(serverSpace, rid);
      if (fallbackRid) {
        renderer.callbacks.onInspectRoom?.(fallbackRid, workingSpace);
        rerender();
      }
    },
    onDraftFloorAdd: (opts) => {
      const fid = renderer.draft.stageFloorAdd(serverSpace, opts);
      if (fid) {
        renderer.callbacks.onSwitchFloor?.(fid, null);
        rerender();
      }
    },
    onDraftFloorRename: (fid, label) => {
      if (renderer.draft.stageFloorRename(serverSpace, fid, label)) rerender();
    },
    onDraftFloorDelete: (fid) => {
      const fallbackFid = renderer.draft.stageFloorDelete(serverSpace, fid);
      if (fallbackFid) {
        renderer.callbacks.onSwitchFloor?.(fallbackFid, null);
        rerender();
      }
    },
    onDraftFloorReorder: (fid, delta) => {
      if (renderer.draft.stageFloorReorder(serverSpace, fid, delta)) rerender();
    },
    onDraftMoveRoomFloor: (rid, targetFid) => {
      if (renderer.draft.stageMoveRoomFloor(serverSpace, rid, targetFid)) {
        renderer.callbacks.onSwitchFloor?.(targetFid, rid);
        rerender();
      }
    },
    onDraftMobileBase: (patch) => {
      if (renderer.draft.stageMobileBase(serverSpace, patch)) rerender();
    },
    onAiRemodelRequest: async (instruction, spaceId) => {
      if (!current() || draft.previewBusy || !renderer.callbacks.onAiRemodelIndoor) return;
      const revision = draft.draftRevision;
      const id = (draft.previewRequest || 0) + 1;
      draft.previewRequest = id;
      draft.previewBusy = true;
      draft.preview = null;
      rerender();
      try {
        const result = await renderer.callbacks.onAiRemodelIndoor(instruction, spaceId);
        if (!current() || id !== draft.previewRequest || draft.spaceId !== spaceId) return;
        if (!result?.ok || !result.preview_only || !result.draft_space) {
          throw new Error(result?.message || "未能生成改造预览，请重试。");
        }
        draft.preview = { id, revision, layout: result.draft_space, summary: result.summary, changes: result.changes || [] };
      } catch (error) {
        if (current()) renderer.callbacks.onToast?.(error.message || "改造预览失败", "risk");
      } finally {
        if (draft.previewRequest === id) draft.previewBusy = false;
        rerender();
      }
    },
  };
}
