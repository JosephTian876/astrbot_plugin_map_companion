/**
 * 陪伴地图 · 2D 室内建筑空间与共创总控外壳 (indoor-studio-controller.js)
 * ----------------------------------------------------------------------------
 * - 纯 2D 建筑平面外壳（零 Three.js / WebGL 静态依赖），默认且原生以 2D 建筑平面渲染
 * - 管理顶部空间/楼层切换条、装修工坊开关、Bot 共筑撤回横幅、重大改造审批提案卡、
 *   装修进化史时间线回溯以及 MCBP1 紧凑蓝图分享导入导出
 * - 预留可选扩展舞台挂载接口（`attachStage`），支持后续由拓展包按需注入增强视图
 */

import { apiClient } from "./api-client.js";
import { safeStorageGet, safeStorageSet, store } from "./state-store.js";
import {
  DEFAULT_RENDER_MODE,
  FURNITURE_CATALOG,
  FURNITURE_PICKER_CATEGORIES,
  HOUSE_STYLE_OPTIONS,
  LIGHTING_PRESETS,
  ROOM_PX_TO_M,
  SOUNDSCAPE_MODES,
  normalizeFilmstripRevisions,
} from "./indoor-catalog.js";

export {
  DEFAULT_RENDER_MODE,
  FURNITURE_CATALOG,
  FURNITURE_PICKER_CATEGORIES,
  HOUSE_STYLE_OPTIONS,
  LIGHTING_PRESETS,
  ROOM_PX_TO_M,
  SOUNDSCAPE_MODES,
};

const MODE_STORAGE_KEY = "mc_indoor_render_mode_v1";

const esc = (str) =>
  String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

const PHASE_HOUR_MAP = {
  dawn: 6.5,
  morning: 9.5,
  afternoon: 14.5,
  dusk: 18.0,
  golden_hour: 17.6,
  blue_hour: 19.6,
  twilight: 19.6,
  night: 21.5,
};

export function resolveSolarPhaseLabel(hour) {
  const h = Number(hour);
  return !Number.isFinite(h) || h < 5 || h >= 20.5
    ? "星夜"
    : h < 7.5
      ? "晨曦"
      : h < 11.5
        ? "清晨"
        : h < 16.5
          ? "午后"
          : h < 19
            ? "落日"
            : "暮色";
}

function getTzHourNow(tz) {
  if (!tz || typeof Intl === "undefined") return null;
  try {
    const m = new Intl.DateTimeFormat("en-GB", {
      timeZone: String(tz),
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    })
      .format(new Date())
      .match(/(\d{1,2}):(\d{2})/);
    return m ? Math.min(23.9, Math.max(0, (Number(m[1]) % 24) + Number(m[2]) / 60)) : null;
  } catch (_) {
    return null;
  }
}

export function parseSolarHour(snap = {}, state = null) {
  const phaseRaw = String(snap?.solar_phase || snap?.weather?.solar_phase || "").trim().toLowerCase();
  const phaseHour = PHASE_HOUR_MAP[phaseRaw] ?? null;
  if (Number.isFinite(Number(snap?.solar_altitude))) {
    const alt = Number(snap.solar_altitude);
    if (phaseHour !== null) return phaseHour;
    return alt < -6 ? 22 : alt < 0 ? 19.6 : alt < 12 ? 17.6 : 14.2;
  }
  const m = String(snap?.local_time_label || "").match(/(\d{1,2})\s*[:：]\s*(\d{2})/);
  const lblHour = m
    ? Math.min(23.9, Math.max(0, Number(m[1]) + Number(m[2]) / 60))
    : Number.isFinite(Number(snap?.local_hour))
      ? Math.min(23.9, Math.max(0, Number(snap.local_hour)))
      : null;
  const isFollow =
    snap?.distance_arc?.timezone_mode === "follow_user" ||
    state?.config?.role_timezone_mode === "follow_user";
  const curPlace = Array.isArray(state?.places)
    ? state.places.find((p) => p?.place_id === snap?.place_id)
    : null;
  const destTz = curPlace?.timezone || "";
  if (isFollow) {
    const tzH = destTz && destTz !== snap?.timezone ? getTzHourNow(destTz) : null;
    if (tzH !== null && (phaseHour === null || resolveSolarPhaseLabel(tzH) === resolveSolarPhaseLabel(phaseHour))) {
      return tzH;
    }
    if (phaseHour !== null) return phaseHour;
  }
  if (lblHour !== null && phaseHour !== null && resolveSolarPhaseLabel(lblHour) !== resolveSolarPhaseLabel(phaseHour)) {
    return phaseHour;
  }
  return lblHour ?? phaseHour ?? 14.5;
}

export function resolveInitialIndoorMode(space, lastMode = null, { allowExtension = false } = {}) {
  if (!allowExtension) return DEFAULT_RENDER_MODE;
  const valid = new Set(["2d", "3d", "voxel"]);
  const saved = String(lastMode || "").trim().toLowerCase();
  if (valid.has(saved)) return saved;
  const spMode = String(space?.render_mode || "").trim().toLowerCase();
  if (valid.has(spMode)) return spMode;
  return DEFAULT_RENDER_MODE;
}

export function buildStageEnvironmentFromState(state = {}, lightingPreset = "natural") {
  const snap = state?.scene_snapshot || {};
  const weatherObj = snap.weather || {};
  const preset = LIGHTING_PRESETS.find((p) => p.id === lightingPreset) || LIGHTING_PRESETS[0];
  const hour = preset.hour !== null ? preset.hour : parseSolarHour(snap, state);
  const weather = String(weatherObj.condition || weatherObj.code || "clear");
  const tempC = Number.isFinite(Number(weatherObj.temperature_c)) ? Number(weatherObj.temperature_c) : 22;
  const locationName = String(snap.city || snap.place_name || state?.world?.name || "").trim();
  const rawMood = snap.live_mood || state?.live_mood || snap.mood || state?.mood;
  const mood = (
    typeof rawMood === "string"
      ? rawMood
      : String(rawMood?.mood || rawMood?.mood_label || rawMood?.label || rawMood?.current || snap.mood || "")
  ).trim();
  return { hour, weather, tempC, locationName, mood, presetId: preset.id };
}

export function resolveMemoryPhotoUrlsForSpace(state = {}, space = null) {
  const pins = Array.isArray(state?.photo_pins) ? state.photo_pins : [];
  const placeId = space?.place_id || state?.scene_snapshot?.place_id || "";
  const sorted = [
    ...pins.filter((p) => p && (!placeId || p.place_id === placeId)),
    ...pins.filter((p) => p && placeId && p.place_id !== placeId),
  ];
  const urls = [];
  for (const pin of sorted) {
    const src = String(pin.data_url || pin.image_url || pin.thumb_ref || "").trim();
    if (!src || src.startsWith("PCNIMG1:")) continue;
    if (!urls.some((u) => u.url === src)) urls.push({ url: src, pin });
    if (urls.length >= 8) break;
  }
  return urls;
}

export function formatProposalDiffLines(proposal = {}) {
  if (Array.isArray(proposal.diff_summary) && proposal.diff_summary.length) {
    return proposal.diff_summary.map((s) => String(s || "").trim()).filter(Boolean).slice(0, 6);
  }
  if (proposal.summary) return [String(proposal.summary)];
  return ["房间布置与风格优化方案"];
}

export function normalizeCoBuildDeltaForStage(delta = {}) {
  const rawOps = Array.isArray(delta.ops) ? delta.ops : [];
  const ops = rawOps.map((op) => {
    if (!op || typeof op !== "object") return op;
    const kind = String(op.op || op.action || "").toLowerCase();
    if ((kind === "move_item" || kind === "rotate_item") && op.item && typeof op.item === "object") {
      return {
        ...op,
        item_id: op.item_id || op.item.item_id,
        x: op.x ?? op.item.x,
        y: op.y ?? op.item.y,
        rotation: op.rotation ?? op.item.rotation,
      };
    }
    return op;
  });
  return { ...delta, ops };
}

async function copyTextSafely(text) {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {
    /* clipboard blocked inside iframe */
  }
  return false;
}

export class IndoorStudioController {
  constructor(app, deps = {}) {
    this.app = app;
    this.api = deps.apiClient || apiClient;
    this.store = deps.store || store;
    this.mode = DEFAULT_RENDER_MODE;
    this.lightingPreset = "natural";
    this.audioState = { playing: false, mode: "mute" };
    this.stage = null;
    this._localRevThumbs = {};
    this._historyRevs = [];
    this._lastProposalsSpaceId = "";
    this._pendingProposals = [];
    this._cobuildBannerTimer = null;
    this._moreMenuOpen = false;
    this._outsideMoreClickHandler = null;
    this._perfTuningValues = null;
    this._perfTuningSnapshot = null;
  }

  isActive() {
    return this.store.state.activeView === "indoor";
  }

  _el(id) {
    return typeof document !== "undefined" ? document.getElementById(id) : null;
  }

  _getActiveSpace(state = this.store.state) {
    const spaces = state?.indoor_spaces || [];
    if (!spaces.length) return null;
    return (
      (state.activeIndoorSpaceId && spaces.find((s) => s.space_id === state.activeIndoorSpaceId)) ||
      (state?.scene_snapshot?.indoor_space_id && spaces.find((s) => s.space_id === state.scene_snapshot.indoor_space_id)) ||
      spaces[0]
    );
  }

  _getActiveFloorAndRooms(space, state = this.store.state) {
    const floors =
      Array.isArray(space?.floors) && space.floors.length
        ? space.floors
        : [{ floor_id: "F1", label: "1层", level: 1, rooms: Array.isArray(space?.rooms) ? space.rooms : [] }];
    const fid =
      state?.activeIndoorFloorId && floors.some((f) => f.floor_id === state.activeIndoorFloorId)
        ? state.activeIndoorFloorId
        : floors[0]?.floor_id;
    const floor = floors.find((f) => f.floor_id === fid) || floors[0];
    return { floors, activeFloor: floor, rooms: Array.isArray(floor?.rooms) ? floor.rooms : [] };
  }

  _ensureModeInitialized(space) {
    if (!this.mode) {
      this.mode = resolveInitialIndoorMode(space, safeStorageGet(MODE_STORAGE_KEY), {
        allowExtension: Boolean(this.stage),
      });
    }
    return this.mode;
  }

  // ==================== 主入口：2D 室内外壳与状态同步 ====================

  syncState(state = this.store.state, _reason = "", { renderFloorplan = true } = {}) {
    if (typeof document === "undefined") return;
    if (state.activeView !== "indoor") {
      this.onViewLeave();
      return;
    }
    this._ensureOverlaysMounted();
    const space = this._getActiveSpace(state);
    this._ensureModeInitialized(space);
    this._renderModeHeader(space, state);

    const root2d = this._el("indoor-renderer-root");
    if (root2d) root2d.hidden = false;

    if (renderFloorplan) {
      this.app?.indoorRenderer?.render?.(state);
    }

    if (!space) {
      this._renderProposalOverlay();
      return;
    }

    this.app?.dashboardEventPoller?.nudge?.();
    if (this._lastProposalsSpaceId !== space.space_id) {
      this._lastProposalsSpaceId = space.space_id;
      this.loadPendingProposals(space.space_id);
    }
    this._renderProposalOverlay();
  }

  onViewLeave() {
    if (typeof this.stage?.pause === "function") this.stage.pause();
    else this.stage?._stopLoop?.();
    this.app?.indoorRenderer?.onViewLeave?.();
    this._closeMorePopover();
    this._closeHistoryPopover();
  }

  setMode(nextMode, { persist = true } = {}) {
    const requested = String(nextMode || "").trim().toLowerCase();
    const clean = requested === "2d" || !this.stage ? DEFAULT_RENDER_MODE : requested;
    this.mode = clean;
    if (persist) safeStorageSet(MODE_STORAGE_KEY, clean);
    if (this.store.state.activeView === "indoor") {
      this.syncState(this.store.state, "mode_switch");
    }
    return clean;
  }

  // ==================== 4合1 极简室内顶栏与「⋯ 更多」弹出菜单 ====================

  _renderModeHeader(space, state) {
    const header = this._el("indoor-mode-header");
    if (!header) return;
    const spaces = Array.isArray(state?.indoor_spaces) ? state.indoor_spaces : [];
    const snap = state?.scene_snapshot || {};
    const isCommuting = state?.presence?.state === "commuting" || Boolean(state?.presence?.transit);
    const curPid = !isCommuting ? String(snap?.place_id || "") : "";
    const orderedSpaces = [...spaces].sort((a, b) => {
      const aLive = a.companion_present || (curPid && a.place_id === curPid) ? 1 : 0;
      const bLive = b.companion_present || (curPid && b.place_id === curPid) ? 1 : 0;
      return bLive - aLive;
    });

    const { floors, activeFloor } = space
      ? this._getActiveFloorAndRooms(space, state)
      : { floors: [], activeFloor: null };

    const roleRoomId = snap?.room_id || state?.presence?.room_id || null;
    const roleFloorId =
      roleRoomId && space
        ? floors.find((fl) => (fl.rooms || []).some((r) => r.room_id === roleRoomId))?.floor_id || null
        : null;

    const spaceSelectHtml =
      orderedSpaces.length > 1
        ? `<select class="mc-select mc-indoor-space-select" id="indoor-header-space-select" aria-label="切换室内空间">${orderedSpaces
            .map(
              (s) =>
                `<option value="${esc(s.space_id)}"${s.space_id === space?.space_id ? " selected" : ""}>${s.companion_present ? "● " : ""}${esc(s.name || s.space_id)}</option>`
            )
            .join("")}</select>`
        : `<span class="mc-indoor-mode-title">${esc(space?.name || "室内空间")}</span>`;

    const shortFloorLabel = (fl) => {
      const full = String(fl?.label || fl?.floor_id || "1层").trim();
      return full.split("·")[0].trim() || fl?.floor_id || "1层";
    };

    const floorHtml =
      floors.length > 0
        ? `<div class="mc-i3d-chip-grid mc-indoor-floor-track" role="tablist" aria-label="楼层切换">${floors
            .map((fl) => {
              const isActive = fl.floor_id === activeFloor?.floor_id;
              const hasRole = fl.floor_id === roleFloorId;
              return `<button type="button" role="tab" aria-selected="${isActive ? "true" : "false"}" class="mc-i3d-pill-btn${isActive ? " is-active" : ""}${hasRole ? " has-role" : ""}" data-i3d-floor="${esc(fl.floor_id)}" data-switch-floor="${esc(fl.floor_id)}" title="${esc(fl.label || fl.floor_id)}">${esc(shortFloorLabel(fl))}${hasRole ? '<span class="mc-floor-role-dot" aria-hidden="true"></span>' : ""}</button>`;
            })
            .join("")}</div>`
        : "";

    const mobileTagHtml = space?.is_mobile_base
      ? `<span class="mc-badge mc-badge-accent mc-indoor-mobile-pill">${esc(space.mobile_base_label || "移动基地")}</span>`
      : "";

    const studioOpen = Boolean(state?.indoorStudioOpen);
    const preservedReturnBtn = header.querySelector("#btn-indoor-return-cottage");

    header.innerHTML = `
      <div class="mc-indoor-mode-left">
        ${spaceSelectHtml}
        ${floorHtml}
        ${mobileTagHtml}
      </div>
      <div class="mc-indoor-mode-right">
        <button type="button" class="mc-btn mc-btn-sm ${studioOpen ? "mc-btn-primary" : "mc-btn-quiet"}" id="btn-indoor-toggle-studio" data-arrange-toggle="true" aria-pressed="${studioOpen ? "true" : "false"}" title="${studioOpen ? "退出布置模式，回到纯净浏览视图" : "进入布置小家模式，拖拽摆放家具与更换款式"}">${studioOpen ? "完成布置" : "布置小家"}</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet${this._moreMenuOpen ? " is-active" : ""}" id="btn-indoor-more-btn" aria-haspopup="menu" aria-expanded="${this._moreMenuOpen ? "true" : "false"}" title="底图模式、精绘改图、锚点微调、进化史与蓝图">⋯ 更多</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-exit" title="返回户外地图">走出屋外</button>
      </div>
    `;

    if (preservedReturnBtn) {
      header.querySelector(".mc-indoor-mode-right")?.appendChild(preservedReturnBtn);
    }

    header.querySelector("#indoor-header-space-select")?.addEventListener("change", (e) => {
      if (e.target?.value) {
        this.store.set({ activeIndoorSpaceId: e.target.value, activeIndoorFloorId: null, inspectedRoomId: null }, "indoor_space");
        this.app?.indoorRenderer?.callbacks?.onSwitchSpace?.(e.target.value);
      }
    });
    header.querySelectorAll("[data-i3d-floor]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this.store.set({ activeIndoorFloorId: btn.getAttribute("data-i3d-floor") }, "indoor_floor");
      })
    );
    header.querySelector("#btn-indoor-toggle-studio")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.store.set({ indoorStudioOpen: !this.store.state.indoorStudioOpen }, "toggle_indoor_studio");
    });
    header.querySelector("#btn-indoor-more-btn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      this.toggleMorePopover(space, state);
    });
    header.querySelector("#btn-indoor-exit")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.exitIndoorView?.();
    });

    this._renderMorePopoverContent(space, state);
  }

  _renderMorePopoverContent(space, state) {
    const pop = this._el("indoor-more-popover");
    if (!pop) return;
    const backdropMode = ["vector", "ai_art", "custom_image"].includes(space?.backdrop_mode)
      ? space.backdrop_mode
      : "vector";
    const calibrating = Boolean(state?.indoorCalibrateMode);

    pop.innerHTML = `
      <div class="mc-more-pop-section">
        <div class="mc-more-pop-label">底图风格</div>
        <div class="mc-more-seg" role="tablist" aria-label="室内底图模式">
          <button type="button" class="mc-more-seg-btn${backdropMode === "vector" ? " is-active" : ""}" data-indoor-backdrop-mode="vector" title="零费用矢量建筑手绘（默认）">矢量建筑手绘</button>
          <button type="button" class="mc-more-seg-btn${backdropMode === "ai_art" ? " is-active" : ""}" data-indoor-backdrop-mode="ai_art" title="AI 精绘俯视户型底图">AI 精绘底图</button>
          <button type="button" class="mc-more-seg-btn${backdropMode === "custom_image" ? " is-active" : ""}" data-indoor-backdrop-mode="custom_image" title="上传自定义平面图">自传底图</button>
        </div>
        <input type="file" id="input-indoor-backdrop-file" accept="image/png,image/jpeg,image/webp" hidden />
      </div>
      <div class="mc-more-pop-divider"></div>
      <div class="mc-more-pop-list" role="menu">
        <button type="button" class="mc-more-pop-item" role="menuitem" id="btn-indoor-open-art-studio">
          <span>精绘 / 蒙版改图</span>
          <span class="mc-more-pop-hint">局部重绘与风格调整</span>
        </button>
        <button type="button" class="mc-more-pop-item${calibrating ? " is-active" : ""}" role="menuitem" id="btn-indoor-calibrate">
          <span>${calibrating ? "退出房间位置微调" : "微调房间位置"}</span>
          <span class="mc-more-pop-hint">对齐底图锚点</span>
        </button>
        <button type="button" class="mc-more-pop-item" role="menuitem" id="btn-indoor-quick-add-floor">
          <span>扩建楼层 / 房型工坊</span>
          <span class="mc-more-pop-hint">地板、墙体与多楼层</span>
        </button>
        <button type="button" class="mc-more-pop-item" role="menuitem" id="btn-indoor-history-btn">
          <span>装修进化史</span>
          <span class="mc-more-pop-hint">查看并恢复历史版本</span>
        </button>
        <button type="button" class="mc-more-pop-item" role="menuitem" id="btn-indoor-blueprint-btn">
          <span>分享 / 导入蓝图</span>
          <span class="mc-more-pop-hint">MCBP1 紧凑蓝图码</span>
        </button>
      </div>
    `;

    pop.querySelectorAll("[data-indoor-backdrop-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-indoor-backdrop-mode");
        this._closeMorePopover();
        if (mode === "custom_image" && !space?.custom_backdrop_url) {
          pop.querySelector("#input-indoor-backdrop-file")?.click();
          return;
        }
        this.app?.indoorRenderer?.callbacks?.onChangeBackdropMode?.("indoor", mode, space);
      });
    });
    pop.querySelector("#input-indoor-backdrop-file")?.addEventListener("change", (e) => {
      const file = e.target?.files?.[0];
      if (e.target) e.target.value = "";
      if (file) this.app?.indoorRenderer?.callbacks?.onUploadBackdrop?.("indoor", file, space);
    });
    pop.querySelector("#btn-indoor-open-art-studio")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.indoorRenderer?.callbacks?.onOpenArtStudio?.("indoor", space);
    });
    pop.querySelector("#btn-indoor-calibrate")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.indoorRenderer?.callbacks?.onToggleCalibrate?.("indoor");
    });
    pop.querySelector("#btn-indoor-quick-add-floor")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.store.set({ indoorStudioOpen: true }, "toggle_indoor_studio");
      this.app?.indoorRenderer?.openStudioDrawer?.("floors");
    });
    pop.querySelector("#btn-indoor-history-btn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      this._closeMorePopover();
      this.toggleHistoryPopover();
    });
    pop.querySelector("#btn-indoor-blueprint-btn")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.openBlueprintModal();
    });
  }

  toggleMorePopover(space = null, state = this.store.state) {
    this._ensureOverlaysMounted();
    const pop = this._el("indoor-more-popover");
    if (!pop) return;
    if (this._moreMenuOpen) {
      this._closeMorePopover();
      return;
    }
    this._closeHistoryPopover();
    this._moreMenuOpen = true;
    this._renderMorePopoverContent(space || this._getActiveSpace(state), state);
    pop.hidden = false;
    const moreBtn = this._el("btn-indoor-more-btn");
    moreBtn?.setAttribute("aria-expanded", "true");
    moreBtn?.classList.add("is-active");

    if (!this._outsideMoreClickHandler && typeof document !== "undefined") {
      this._outsideMoreClickHandler = (ev) => {
        const p = this._el("indoor-more-popover");
        const b = this._el("btn-indoor-more-btn");
        if (!p || p.hidden) return;
        if (p.contains(ev.target) || b?.contains(ev.target)) return;
        this._closeMorePopover();
      };
      document.addEventListener("click", this._outsideMoreClickHandler);
    }
  }

  _closeMorePopover() {
    this._moreMenuOpen = false;
    const pop = this._el("indoor-more-popover");
    if (pop) pop.hidden = true;
    const moreBtn = this._el("btn-indoor-more-btn");
    moreBtn?.setAttribute("aria-expanded", "false");
    moreBtn?.classList.remove("is-active");
  }

  // ==================== 覆盖层 DOM（共筑横幅 / 提案卡 / 进化史 / 蓝图） ====================

  _ensureOverlaysMounted() {
    if (typeof document === "undefined") return;
    const stageBody = this._el("indoor-stage-body");
    if (stageBody) {
      if (!this._el("indoor-cobuild-toast")) {
        const toast = document.createElement("div");
        toast.className = "mc-i3d-cobuild-banner";
        toast.id = "indoor-cobuild-toast";
        toast.hidden = true;
        stageBody.appendChild(toast);
      }
      if (!this._el("indoor-proposal-card")) {
        const card = document.createElement("div");
        card.className = "mc-i3d-proposal-card";
        card.id = "indoor-proposal-card";
        card.hidden = true;
        stageBody.appendChild(card);
      }
    }

    const shell = this._el("indoor-studio-shell");
    if (shell && !this._el("indoor-more-popover")) {
      const morePop = document.createElement("div");
      morePop.className = "mc-indoor-more-popover";
      morePop.id = "indoor-more-popover";
      morePop.setAttribute("role", "menu");
      morePop.setAttribute("aria-label", "室内平面更多工具");
      morePop.hidden = true;
      shell.appendChild(morePop);
    }
    if (shell && !this._el("indoor-history-popover")) {
      const pop = document.createElement("div");
      pop.className = "mc-i3d-history-popover mc-i3d-filmstrip-drawer";
      pop.id = "indoor-history-popover";
      pop.hidden = true;
      pop.innerHTML = `
        <div class="mc-modal-head mc-modal-header" style="padding:10px 14px;">
          <strong style="font-size:var(--mc-text-sm);">🎞️ 装修进化史</strong>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-xs" id="btn-close-indoor-history" aria-label="关闭">✕</button>
        </div>
        <div class="mc-i3d-filmstrip-track" id="indoor-history-list"></div>
      `;
      shell.appendChild(pop);
      pop.querySelector("#btn-close-indoor-history")?.addEventListener("click", () => this._closeHistoryPopover());
    }

    const appRoot = this._el("mc-app") || document.body;
    if (appRoot && !this._el("modal-indoor-blueprint")) {
      const m = document.createElement("div");
      m.className = "mc-modal-backdrop";
      m.id = "modal-indoor-blueprint";
      m.setAttribute("role", "dialog");
      m.setAttribute("aria-modal", "true");
      m.innerHTML = `
        <div class="mc-modal mc-modal-card">
          <div class="mc-modal-head mc-modal-header">
            <h2>📦 分享房间蓝图</h2>
            <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-close-indoor-bp">✕</button>
          </div>
          <div class="mc-modal-body" style="display:flex;flex-direction:column;gap:12px;">
            <div class="mc-field">
              <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px;">
                <label class="mc-label" for="bp-export-text">当前房间紧凑蓝图码（MCBP1）</label>
                <span class="mc-badge" id="bp-export-size">生成中…</span>
              </div>
              <textarea class="mc-textarea" id="bp-export-text" rows="3" readonly></textarea>
              <div class="mc-action-row" style="margin-top:6px;">
                <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-bp-copy">📋 复制蓝图码</button>
              </div>
            </div>
            <div class="mc-field">
              <label class="mc-label" for="bp-import-text">导入好友分享的蓝图码（粘贴 MCBP1: 开头代码）</label>
              <textarea class="mc-textarea" id="bp-import-text" rows="3" placeholder="粘贴 MCBP1:... 蓝图分享码"></textarea>
              <div class="mc-action-row" style="margin-top:6px;">
                <button type="button" class="mc-btn mc-btn-sm" id="btn-bp-import">📥 导入并应用蓝图</button>
              </div>
            </div>
          </div>
          <div class="mc-modal-foot mc-modal-footer">
            <button type="button" class="mc-btn" id="btn-done-indoor-bp">完成</button>
          </div>
        </div>
      `;
      appRoot.appendChild(m);
      this._bindBlueprintModal(m);
    }
  }

  _bindBlueprintModal(m) {
    const close = () => m.classList.remove("is-open");
    m.querySelector("#btn-close-indoor-bp")?.addEventListener("click", close);
    m.querySelector("#btn-done-indoor-bp")?.addEventListener("click", close);
    m.querySelector("#btn-bp-copy")?.addEventListener("click", async () => {
      const code = m.querySelector("#bp-export-text")?.value?.trim() || "";
      if (!code) return;
      const ok = await copyTextSafely(code);
      this.app?.ui?.toast?.(ok ? "已复制 MCBP1 房间蓝图码，可直接发给好友！" : "请手动全选复制上方蓝图码");
    });
    m.querySelector("#btn-bp-import")?.addEventListener("click", async () => {
      const raw = m.querySelector("#bp-import-text")?.value?.trim() || "";
      if (!raw) {
        this.app?.ui?.toast?.("请先粘贴 MCBP1: 蓝图码", "warn");
        return;
      }
      try {
        const space = this._getActiveSpace();
        const payload = raw.startsWith("MCBP1:")
          ? { compact_code: raw, space_id: space?.space_id, role_id: this.store.state.world?.role_id }
          : { blueprint: JSON.parse(raw), space_id: space?.space_id, role_id: this.store.state.world?.role_id };
        const res = await this.api.importIndoorBlueprint(payload);
        if (res?.indoor_space) {
          this.store.applyLivePatch({ indoor_space: res.indoor_space }, "blueprint_imported");
          this.syncState(this.store.state, "blueprint_imported");
        }
        close();
        this.app?.ui?.toast?.("蓝图已导入并生效！");
      } catch (err) {
        this.app?.ui?.toast?.(err.message || "蓝图码格式有误", "risk");
      }
    });
  }

  // ==================== Bot 实时共筑横幅、撤回与提案审批 ====================

  handleCoBuildDelta(delta) {
    if (!delta || typeof delta !== "object") return;
    if (this.store.state.activeView === "indoor") {
      this.app?.indoorRenderer?.render?.(this.store.state);
    }
    const isBot = String(delta.actor || "").toLowerCase() === "bot";
    if (isBot) {
      const rev = Number(delta.layout_rev || 2);
      const prevRev = Math.max(1, rev - 1);
      const roleName = this.store.state.scene_snapshot?.role_name || this.store.state.world?.role_name || "伙伴";
      const text =
        delta.narration ||
        (Array.isArray(delta.diff_summary) ? delta.diff_summary.join("、") : "为你微调了房间布置");
      this._showBotCoBuildBanner(`${roleName}：${text}`, prevRev, delta.space_id);
    }
  }

  _showBotCoBuildBanner(message, prevRev, spaceId) {
    const banner = this._el("indoor-cobuild-toast");
    if (!banner) {
      this.app?.ui?.toast?.(message, "info", 5200);
      return;
    }
    if (this._cobuildBannerTimer) clearTimeout(this._cobuildBannerTimer);
    banner.hidden = false;
    banner.innerHTML = `
      <span>✨ ${esc(message)}</span>
      <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" id="btn-i3d-undo-bot">↩ 撤回</button>
      <button type="button" class="mc-btn mc-btn-ghost mc-btn-xs" id="btn-i3d-dismiss-bot">✕</button>
    `;
    banner.querySelector("#btn-i3d-undo-bot")?.addEventListener("click", async () => {
      banner.hidden = true;
      await this.restoreHistoryRevision(prevRev, spaceId);
    });
    banner.querySelector("#btn-i3d-dismiss-bot")?.addEventListener("click", () => {
      banner.hidden = true;
    });
    this._cobuildBannerTimer = setTimeout(() => {
      banner.hidden = true;
    }, 9500);
  }

  async loadPendingProposals(spaceId = null) {
    try {
      const sid = spaceId || this._getActiveSpace()?.space_id || "";
      const res = await this.api.getIndoorProposals({
        space_id: sid,
        status: "pending",
        role_id: this.store.state.world?.role_id,
      });
      this._pendingProposals = Array.isArray(res?.proposals) ? res.proposals : [];
      this._renderProposalOverlay();
    } catch (_) {
      /* silent */
    }
  }

  handleProposalCreated(payload) {
    const prop = payload?.proposal || payload;
    if (!prop?.proposal_id) return;
    if (!this._pendingProposals.some((p) => p.proposal_id === prop.proposal_id)) {
      this._pendingProposals = [prop, ...this._pendingProposals];
    }
    this._renderProposalOverlay();
    const roleName = this.store.state.scene_snapshot?.role_name || "伙伴";
    this.app?.ui?.toast?.(`${roleName}提交了一份房间装修提案，等你确认施工！`, "info", 4800);
  }

  handleProposalDecided(payload) {
    const pid = payload?.proposal_id || payload?.proposal?.proposal_id;
    if (pid) this._pendingProposals = this._pendingProposals.filter((p) => p.proposal_id !== pid);
    this._renderProposalOverlay();
  }

  handleLayoutUpdated() {
    if (this.store.state.activeView === "indoor") {
      this.syncState(this.store.state, "layout_updated");
    }
  }

  _renderProposalOverlay() {
    const card = this._el("indoor-proposal-card");
    if (!card) return;
    const prop = this._pendingProposals[0];
    if (!prop) {
      card.hidden = true;
      return;
    }
    const roleName = this.store.state.scene_snapshot?.role_name || "伙伴";
    const lines = formatProposalDiffLines(prop);
    card.hidden = false;
    card.innerHTML = `
      <div class="mc-i3d-proposal-head">
        <span class="mc-i3d-proposal-title">✨ ${esc(roleName)}的房间改造提案</span>
        <span class="mc-badge mc-badge-accent">待确认${this._pendingProposals.length > 1 ? ` (${this._pendingProposals.length})` : ""}</span>
      </div>
      ${prop.narration ? `<p class="mc-hint" style="margin:0;">“${esc(prop.narration)}”</p>` : ""}
      <ul class="mc-i3d-proposal-list">${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
      <div class="mc-i3d-proposal-actions">
        <button type="button" class="mc-btn mc-btn-sm" id="btn-proposal-reject">暂不采纳</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-proposal-approve">✅ 批准施工</button>
      </div>
    `;
    card.querySelector("#btn-proposal-approve")?.addEventListener("click", () => this.decideProposal(prop.proposal_id, "approve"));
    card.querySelector("#btn-proposal-reject")?.addEventListener("click", () => this.decideProposal(prop.proposal_id, "reject"));
  }

  async decideProposal(proposalId, decision) {
    try {
      const res = await this.api.decideIndoorProposal(proposalId, decision, {
        role_id: this.store.state.world?.role_id,
      });
      this._pendingProposals = this._pendingProposals.filter((p) => p.proposal_id !== proposalId);
      this._renderProposalOverlay();
      if (decision === "approve") {
        const sp = res?.result?.indoor_space || res?.indoor_space;
        if (sp) this.store.applyLivePatch({ indoor_space: sp }, "proposal_approved");
        this.app?.ui?.toast?.("已批准施工，房间已焕然一新！");
      } else {
        this.app?.ui?.toast?.("已暂缓该装修提案，原房间保持不变");
      }
    } catch (err) {
      this.app?.ui?.toast?.(err.message || "处理提案失败", "risk");
    }
  }

  // ==================== 进化史时间线与 MCBP1 蓝图弹窗 ====================

  async toggleHistoryPopover() {
    this._ensureOverlaysMounted();
    const pop = this._el("indoor-history-popover");
    if (!pop) return;
    if (!pop.hidden) {
      this._closeHistoryPopover();
      return;
    }
    pop.hidden = false;
    const listEl = this._el("indoor-history-list");
    if (listEl) listEl.innerHTML = `<p class="mc-hint">正在载入装修进化史…</p>`;
    try {
      const space = this._getActiveSpace();
      const res = await this.api.getIndoorHistory({
        space_id: space?.space_id,
        role_id: this.store.state.world?.role_id,
        limit: 24,
      });
      this._historyRevs = normalizeFilmstripRevisions(res?.revisions || [], this._localRevThumbs);
      if (!this._historyRevs.length) {
        if (listEl) listEl.innerHTML = `<p class="mc-hint">暂无历史快照，完成任意一次共筑或改造后会自动记录。</p>`;
        return;
      }
      if (listEl) {
        listEl.innerHTML = this._historyRevs
          .map(
            (r) => `
            <div class="mc-i3d-film-frame">
              <div class="mc-i3d-film-thumb mc-i3d-film-thumb-empty">v${r.layout_rev}</div>
              <div class="mc-i3d-film-meta">
                <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
                  <span class="mc-badge mc-badge-accent">v${r.layout_rev}</span>
                  <span class="mc-badge">${r.actor === "bot" ? "伙伴" : "我"}</span>
                </div>
                <div class="mc-i3d-film-summary" title="${esc(r.summary)}">${esc(r.summary)}</div>
                <div class="mc-hint">${esc(r.timeLabel)}</div>
              </div>
              <div class="mc-i3d-film-actions">
                <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" data-restore-rev="${r.layout_rev}">恢复此版本</button>
              </div>
            </div>`
          )
          .join("");
        listEl.querySelectorAll("[data-restore-rev]").forEach((btn) =>
          btn.addEventListener("click", async () => {
            await this.restoreHistoryRevision(Number(btn.getAttribute("data-restore-rev")), space?.space_id);
            this._closeHistoryPopover();
          })
        );
      }
    } catch (err) {
      if (listEl) listEl.innerHTML = `<p class="mc-hint">加载失败：${esc(err.message)}</p>`;
    }
  }

  _closeHistoryPopover() {
    const pop = this._el("indoor-history-popover");
    if (pop) pop.hidden = true;
  }

  async openBlueprintModal() {
    this._ensureOverlaysMounted();
    const m = this._el("modal-indoor-blueprint");
    if (!m) return;
    m.classList.add("is-open");
    const out = m.querySelector("#bp-export-text");
    const sz = m.querySelector("#bp-export-size");
    if (out) out.value = "正在打包蓝图…";
    try {
      const space = this._getActiveSpace();
      const res = await this.api.exportIndoorBlueprint({
        space_id: space?.space_id,
        role_id: this.store.state.world?.role_id,
      });
      if (out) out.value = res?.compact_code || "";
      if (sz) sz.textContent = `${(Number(res?.compact_bytes || 0) / 1024).toFixed(1)} KB`;
    } catch (err) {
      if (out) out.value = "";
      if (sz) sz.textContent = "导出失败";
      this.app?.ui?.toast?.(err.message || "导出蓝图失败", "risk");
    }
  }

  selectSoundscape(mode = "mute") {
    this.audioState = { playing: mode !== "mute", mode };
    const def = SOUNDSCAPE_MODES.find((m) => m.id === this.audioState.mode);
    const space = this._getActiveSpace();
    this.app?.ui?.toast?.(
      this.audioState.playing ? `🎵 已切换白噪音音景：${def?.label || this.audioState.mode}` : "🔇 已静音室内白噪音"
    );
    this.api
      .postIndoorInteraction?.({
        kind: "vinyl_toggle",
        track: this.audioState.mode,
        mode: this.audioState.mode,
        playing: this.audioState.playing,
        space_id: space?.space_id,
        role_id: this.store.state.world?.role_id,
      })
      ?.catch?.(() => {});
    return this.audioState;
  }

  closeOpenOverlays() {
    this._closeMorePopover();
    this._closeHistoryPopover();
    this._el("modal-indoor-blueprint")?.classList?.remove("is-open");
  }

  applyPerformanceTuning(values = {}, snapshot = null) {
    this._perfTuningValues = { ...values };
    this._perfTuningSnapshot = snapshot;
    return this.stage?.applyPerformanceTuning?.(values, snapshot) || null;
  }

  async restoreHistoryRevision(rev, spaceId = null) {
    try {
      const sid = spaceId || this._getActiveSpace()?.space_id;
      const res = await this.api.restoreIndoorHistory(rev, {
        space_id: sid,
        role_id: this.store.state.world?.role_id,
      });
      if (res?.indoor_space) {
        this.store.applyLivePatch({ indoor_space: res.indoor_space }, "history_restored");
        this.syncState(this.store.state, "history_restored");
      }
      this.app?.ui?.toast?.(`已恢复至历史版本 v${rev}`);
      return res;
    } catch (err) {
      this.app?.ui?.toast?.(err.message || "恢复历史版本失败", "risk");
      return null;
    }
  }

  dispose() {
    if (this._cobuildBannerTimer) clearTimeout(this._cobuildBannerTimer);
    if (this._outsideMoreClickHandler && typeof document !== "undefined") {
      document.removeEventListener("click", this._outsideMoreClickHandler);
      this._outsideMoreClickHandler = null;
    }
    this.stage?.unmount?.();
    this.closeOpenOverlays();
    this.stage = null;
  }
}
