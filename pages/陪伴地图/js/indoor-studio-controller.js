/**
 * 陪伴地图 · 2D 室内建筑空间与共创总控外壳 (indoor-studio-controller.js)
 * ----------------------------------------------------------------------------
 * - 纯 2D 建筑平面外壳（零 Three.js / WebGL 静态依赖），默认且原生以 2D 建筑平面渲染
 * - 管理顶部空间/楼层切换条、装修工坊开关、Bot 共筑撤回横幅、重大改造审批提案卡、
 *   装修进化史时间线回溯以及 MCBP1 紧凑蓝图分享导入导出
 * - 预留可选扩展舞台挂载接口（`attachStage`），支持后续由拓展包按需注入增强视图
 */

import { mcIcon } from "./mc-icons.js";
import { apiClient } from "./api-client.js";
import { reviewBlueprint } from "./blueprint-review.js";
import { describe, reviewDialog } from "./review-dialog.js";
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

export class IndoorStudioController {
  constructor(app, deps = {}) {
    this.app = app;
    this.api = deps.apiClient || apiClient;
    this.store = deps.store || store;
    this.mode = DEFAULT_RENDER_MODE;
    this.lightingPreset = "natural";
    this.audioState = { playing: false, mode: "mute" };
    this.stage = null;
    this._roomTarget = null;
    this._proposalRead = this._historyRead = 0;
    this._historyRevs = [];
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
    const draft = this.app?.indoorRenderer?.draft;
    const working = draft?.spaceId === space?.space_id && draft?.draftSpace || space;
    this._renderModeHeader(working, state);

    const root2d = this._el("indoor-renderer-root");
    if (root2d) root2d.hidden = false;

    if (renderFloorplan) {
      this.app?.indoorRenderer?.render?.(state);
    }

    const context = this._syncRoomTarget();
    if (!context) return;
    this.app?.dashboardEventPoller?.nudge?.();
    if (!context.loading && !context.loaded && !context.failed) void this.loadPendingProposals();
  }

  _syncRoomTarget() {
    const target = this.store.target;
    const space = this.isActive() && this._getActiveSpace();
    const previous = this._roomTarget;
    const valid = target?.scope === "private" && target.role_id && target.world_id &&
      space?.world_id === target.world_id && space.space_id && space.place_id && space.layout_rev > 0;
    if (valid && this._current(previous)) return previous;
    if (previous) {
      this._closeHistoryPopover();
      this._proposalRead++;
      this._pendingProposals = [];
      this._historyRevs = [];
      this._historyReview?.close();
      for (const id of ["indoor-proposal-card", "indoor-cobuild-toast"]) {
        const panel = this._el(id);
        if (panel) { panel.hidden = true; panel.textContent = ""; }
      }
    }
    this._roomTarget = valid ? {
      target, params: { ...target, space_id: space.space_id, place_id: space.place_id, base_rev: space.layout_rev },
    } : null;
    return this._roomTarget;
  }

  _current(context) {
    if (!context || this._roomTarget !== context || context.target !== this.store.target || !this.isActive()) return false;
    const space = this._getActiveSpace();
    const { space_id, world_id, place_id, base_rev } = context.params;
    return space?.space_id === space_id && space.world_id === world_id &&
      space.place_id === place_id && space.layout_rev === base_rev;
  }

  _matches(item, context) {
    if (!item || !this._current(context)) return false;
    return ["role_id", "world_id", "space_id", "place_id"].every(key => !item[key] || item[key] === context.params[key]);
  }

  onViewLeave() {
    if (this._roomTarget) this._syncRoomTarget();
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
        ? `<span class="mc-indoor-space-picker"><select class="mc-select mc-indoor-space-select" id="indoor-header-space-select" aria-label="切换室内空间">${orderedSpaces
            .map(
              (s) =>
                `<option value="${esc(s.space_id)}"${s.space_id === space?.space_id ? " selected" : ""}>${s.companion_present ? "● " : ""}${esc(s.name || s.space_id)}</option>`
            )
            .join("")}</select><span class="mc-indoor-space-picker-ico" aria-hidden="true">${mcIcon("chevronDown")}</span></span>`
        : `<span class="mc-indoor-mode-title">${esc(space?.name || "室内空间")}</span>`;

    const shortFloorLabel = (fl) => {
      const full = String(fl?.label || fl?.floor_id || "1层").trim();
      return full.split("·")[0].trim() || fl?.floor_id || "1层";
    };

    // Hide redundant single-floor badge ("1层") to avoid clashing with single-level titles like "Apartment · 3F"
    const floorHtml =
      floors.length > 1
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
        <button type="button" class="mc-btn mc-btn-sm ${studioOpen ? "mc-btn-primary" : "mc-btn-quiet"}" id="btn-indoor-toggle-studio" data-arrange-toggle="true" aria-label="${studioOpen ? "完成布置" : "布置小家"}" aria-pressed="${studioOpen ? "true" : "false"}" title="${studioOpen ? "退出布置模式，回到纯净浏览视图" : "进入布置小家模式，拖拽摆放家具与更换款式"}">${studioOpen ? '完成<span class="mc-indoor-label-extra">布置</span>' : '布置<span class="mc-indoor-label-extra">小家</span>'}</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet${this._moreMenuOpen ? " is-active" : ""}" id="btn-indoor-more-btn" aria-haspopup="menu" aria-expanded="${this._moreMenuOpen ? "true" : "false"}" aria-label="更多室内选项" title="底图模式、精绘改图、锚点微调、进化史与蓝图"><span class="mc-indoor-more-full">⋯ 更多</span><span class="mc-indoor-more-short" aria-hidden="true">⋯</span></button>
        <button type="button" class="mc-embed-menu-btn" id="btn-embed-indoor-menu" aria-label="更多菜单" title="手账、工坊、设置与离线包">${mcIcon("menu")}</button>
        <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-exit" title="返回户外地图" aria-label="走出屋外">走出<span class="mc-indoor-label-extra">屋外</span></button>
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
    header.querySelector("#btn-embed-indoor-menu")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.mobileUx?.bridge?.triggerHaptic?.("light");
      this.app?.mobileUx?.openSheet?.("overflow");
    });
    header.querySelector("#btn-indoor-exit")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.exitIndoorView?.();
    });

    this._renderMorePopoverContent(space, state);
    this._syncMobileFloorPill(floors, activeFloor, roleFloorId);
  }

  _syncMobileFloorPill(floors, activeFloor, roleFloorId) {
    if (typeof document === "undefined" || typeof document.querySelector !== "function") return;
    const svgBox = document.querySelector("#indoor-renderer-root .mc-indoor-svg-box");
    if (!svgBox) return;
    let pill = svgBox.querySelector("#mc-m-indoor-floor-pill");
    if (!Array.isArray(floors) || floors.length <= 1) {
      if (pill) pill.remove();
      return;
    }
    if (!pill) {
      pill = document.createElement("div");
      pill.id = "mc-m-indoor-floor-pill";
      pill.className = "mc-m-indoor-floor-pill";
      pill.setAttribute("role", "tablist");
      pill.setAttribute("aria-label", "楼层快速切换");
      pill.addEventListener("pointerdown", (ev) => ev.stopPropagation());
      svgBox.appendChild(pill);
    }
    const shortFloorLabel = (fl) => {
      const full = String(fl?.label || fl?.floor_id || "1层").trim();
      return full.split("·")[0].trim() || fl?.floor_id || "1层";
    };
    pill.innerHTML = floors
      .map((fl) => {
        const isActive = fl.floor_id === activeFloor?.floor_id;
        const hasRole = fl.floor_id === roleFloorId;
        return `<button type="button" role="tab" aria-selected="${isActive ? "true" : "false"}" class="mc-m-indoor-floor-btn${isActive ? " is-active" : ""}${hasRole ? " has-role" : ""}" data-m-switch-floor="${esc(fl.floor_id)}">${esc(shortFloorLabel(fl))}${hasRole ? '<span class="mc-floor-role-dot" aria-hidden="true"></span>' : ""}</button>`;
      })
      .join("");
    pill.querySelectorAll("[data-m-switch-floor]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.store.set({ activeIndoorFloorId: btn.getAttribute("data-m-switch-floor") }, "indoor_floor");
      });
    });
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
        <button type="button" class="mc-more-pop-item mc-more-pop-mobile-only" role="menuitem" id="btn-indoor-more-exit">
          <span>走出屋外</span>
          <span class="mc-more-pop-hint">返回户外地图</span>
        </button>
        ${typeof document !== "undefined" && document.documentElement?.dataset?.embed === "android"
          ? `<button type="button" class="mc-more-pop-item mc-more-pop-mobile-only" role="menuitem" id="btn-indoor-more-app-menu">
          <span>更多功能</span>
          <span class="mc-more-pop-hint">手账、工坊、设置与离线包</span>
        </button>`
          : ""}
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
    pop.querySelector("#btn-indoor-more-exit")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.exitIndoorView?.();
    });
    pop.querySelector("#btn-indoor-more-app-menu")?.addEventListener("click", () => {
      this._closeMorePopover();
      this.app?.mobileUx?.bridge?.triggerHaptic?.("light");
      this.app?.mobileUx?.openSheet?.("overflow");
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
    pop.scrollTop = 0;
    const moreBtn = this._el("btn-indoor-more-btn");
    moreBtn?.setAttribute("aria-expanded", "true");
    moreBtn?.classList.add("is-active");
    pop.querySelector(".mc-more-seg-btn.is-active")?.focus?.({ preventScroll: true });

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
    if (pop) {
      if (pop.contains?.(document.activeElement)) this._el("btn-indoor-more-btn")?.focus?.({ preventScroll: true });
      pop.hidden = true;
    }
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

  }

  // ==================== Bot 实时共筑横幅、撤回与提案审批 ====================

  handleCoBuildDelta(delta) {
    const context = this._syncRoomTarget();
    if (!delta?.space_id || !this._matches(delta, context) || context.params.base_rev !== delta.layout_rev) return;
    if (this.store.state.activeView === "indoor") {
      this.app?.indoorRenderer?.render?.(this.store.state);
    }
    const isBot = String(delta.actor || "").toLowerCase() === "bot";
    if (isBot) {
      const roleName = this.store.state.scene_snapshot?.role_name || this.store.state.world?.role_name || "伙伴";
      const text =
        delta.narration ||
        (Array.isArray(delta.diff_summary) ? delta.diff_summary.join("、") : "为你微调了房间布置");
      this._showBotCoBuildBanner(`${roleName}：${text}`, context, delta.previous_revision_id);
    }
  }

  _showBotCoBuildBanner(message, context, revisionId) {
    const banner = this._el("indoor-cobuild-toast");
    if (!banner) {
      this.app?.ui?.toast?.(message, "info", 5200);
      return;
    }
    if (this._cobuildBannerTimer) clearTimeout(this._cobuildBannerTimer);
    banner.hidden = false;
    banner.innerHTML = `
      <span>✨ ${esc(message)}</span>
      <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" id="btn-i3d-undo-bot">查看并撤回</button>
      <button type="button" class="mc-btn mc-btn-ghost mc-btn-xs" id="btn-i3d-dismiss-bot">✕</button>
    `;
    banner.querySelector("#btn-i3d-undo-bot")?.addEventListener("click", async () => {
      banner.hidden = true;
      if (!this._current(context)) return;
      this._closeHistoryPopover();
      await this.toggleHistoryPopover();
      if (!this._current(context) || !revisionId) return;
      const previous = this._historyRevs.find(item => item.revision_id === revisionId);
      if (previous) this._reviewRevision(previous, context);
    });
    banner.querySelector("#btn-i3d-dismiss-bot")?.addEventListener("click", () => {
      banner.hidden = true;
    });
    this._cobuildBannerTimer = setTimeout(() => {
      banner.hidden = true;
    }, 9500);
  }

  async loadPendingProposals() {
    const context = this._syncRoomTarget();
    if (!context) return;
    const id = ++this._proposalRead;
    const current = () => this._current(context) && id === this._proposalRead;
    context.loading = true;
    context.failed = false;
    try {
      const res = await this.api.getIndoorProposals({ ...context.params, status: "pending" });
      if (!current()) return;
      if (!this._matches(res, context) || !res.space_id || !Array.isArray(res.proposals)) {
        throw new Error("未确认提案归属，请重新载入。");
      }
      this._pendingProposals = res.proposals.filter(prop =>
        prop.space_id && prop.world_id && prop.status === "pending" && this._matches(prop, context));
      context.loaded = true;
      this._renderProposalOverlay();
    } catch (error) {
      if (!current()) return;
      context.failed = true;
      const card = this._el("indoor-proposal-card");
      if (!card) return;
      card.hidden = false;
      card.textContent = "";
      describe(card, error.message || "提案暂时无法载入。", "p");
      const btn = describe(card, "重新加载提案", "button");
      btn.className = "mc-btn";
      btn.onclick = () => { if (this._current(context) && !context.loading) this.loadPendingProposals(); };
    } finally {
      if (current()) context.loading = false;
    }
  }

  handleProposalCreated(payload) {
    const prop = payload?.proposal || payload;
    const context = this._syncRoomTarget();
    if (prop?.proposal_id && prop.space_id && this._matches(prop, context)) return this.loadPendingProposals();
  }

  handleProposalDecided(payload) {
    const context = this._syncRoomTarget();
    if (!payload?.space_id || !this._matches(payload, context)) return;
    const id = payload.proposal_id || payload.proposal?.proposal_id;
    if (!id || id === context.deciding) return;
    this._pendingProposals = this._pendingProposals.filter(prop => prop.proposal_id !== id);
    this._renderProposalOverlay();
    return this.loadPendingProposals();
  }

  handleLayoutUpdated() {
    if (this.isActive()) this.syncState(this.store.state, "layout_updated");
  }

  _renderProposalOverlay() {
    const card = this._el("indoor-proposal-card");
    if (!card) return;
    const prop = this._pendingProposals[0];
    if (!prop) {
      card.hidden = true;
      return;
    }
    const context = this._roomTarget;
    if (!this._matches(prop, context)) return;
    const space = this._getActiveSpace();
    const room = space.rooms?.find(item => item.room_id === prop.room_id);
    const roleName = this.store.state.scene_snapshot?.role_name || "伙伴";
    const lines = formatProposalDiffLines(prop);
    const editable = this.store.state.edit_version === 1;
    const outdated = context.params.base_rev !== prop.base_rev;
    card.hidden = false;
    card.innerHTML = `
      <div class="mc-i3d-proposal-head">
        <span class="mc-i3d-proposal-title">✨ ${esc(roleName)}的房间改造提案</span>
        <span class="mc-badge mc-badge-accent">待确认${this._pendingProposals.length > 1 ? ` (${this._pendingProposals.length})` : ""}</span>
      </div>
      ${prop.narration ? `<p class="mc-hint" style="margin:0;">“${esc(prop.narration)}”</p>` : ""}
      <p class="mc-hint">${esc(space.name)} · ${esc(room?.name || prop.room_id)} · 基于版本 ${Number(prop.base_rev)}</p>
      ${outdated ? '<p class="mc-hint">布局已更改，请重新提案。</p>' : ""}
      ${editable ? "" : '<p class="mc-hint">更新地图服务后可以审批。</p>'}
      <ul class="mc-i3d-proposal-list">${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
      <div class="mc-i3d-proposal-actions">
        <button type="button" class="mc-btn mc-btn-sm" id="btn-proposal-reject">暂不采纳</button>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-proposal-approve">✅ 批准施工</button>
      </div>
    `;
    const buttons = card.querySelectorAll("button");
    for (const btn of buttons) {
      const approve = btn.id === "btn-proposal-approve";
      btn.disabled = !editable || (approve && outdated) || Boolean(context.deciding);
      btn.addEventListener("click", () => {
        if (btn.isConnected && this._current(context)) this.decideProposal(prop.proposal_id, approve ? "approve" : "reject");
      });
    }
  }

  async decideProposal(proposalId, decision) {
    const context = this._roomTarget;
    const prop = this._pendingProposals.find(item => item.proposal_id === proposalId);
    if (!this._matches(prop, context) || context.deciding || this.store.state.edit_version !== 1) return;
    if (decision === "approve" && prop.base_rev !== context.params.base_rev) return;
    context.deciding = proposalId;
    this._renderProposalOverlay();
    try {
      const res = await this.api.decideIndoorProposal(proposalId, decision, {
        ...context.params, room_id: prop.room_id, base_rev: prop.base_rev,
      });
      if (!this._current(context)) return;
      if (!res?.ok || res.conflict || !["approved", "rejected"].includes(res.decision) ||
          res.proposal?.proposal_id !== proposalId || !this._matches(res.proposal, context)) {
        throw new Error(res?.message || "提案仍待确认，请重新查看。");
      }
      this._pendingProposals = this._pendingProposals.filter(item => item.proposal_id !== proposalId);
      const accepted = res.decision === "approved";
      const label = accepted ? "采纳" : "拒绝";
      this.app.ui.toast((res.already_decided ? "其他窗口已" : "本次已") + label + "该提案。");
      if (accepted) {
        const space = res.result?.indoor_space;
        if (this._matches(space, context) && space.layout_rev > context.params.base_rev) {
          this.store.applyLivePatch({ indoor_space: space }, "proposal_approved");
        } else await this.app.refreshState?.();
      }
    } catch (error) {
      if (this._current(context)) this.app.ui.toast(error.message || "处理提案失败", "risk");
    } finally {
      context.deciding = null;
      if (this._current(context)) this._renderProposalOverlay();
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
    const context = this._syncRoomTarget();
    if (!context) return;
    const read = ++this._historyRead;
    const live = () => read === this._historyRead && !pop.hidden && this._current(context);
    pop.hidden = false;
    const listEl = this._el("indoor-history-list");
    if (listEl) listEl.innerHTML = `<p class="mc-hint">正在载入装修进化史…</p>`;
    try {
      this._historyRevs = [];
      const res = await this.api.getIndoorHistory({ ...context.params, limit: 24 });
      if (!live()) return;
      if (!this._matches(res, context) || !res.space_id || res.current_rev !== context.params.base_rev ||
          !Array.isArray(res.revisions)) throw new Error("当前布局已变化，请刷新。");
      this._historyRevs = normalizeFilmstripRevisions(res.revisions.filter(row => this._matches(row, context)));
      if (!this._historyRevs.length) {
        if (listEl) listEl.innerHTML = `<p class="mc-hint">暂无历史快照，完成任意一次共筑或改造后会自动记录。</p>`;
        return;
      }
      if (listEl) {
        listEl.innerHTML = this._historyRevs
          .map(
            (r, index) => {
              const revNum = Number(r.layout_rev) || 0;
              const enabled = this.store.state.edit_version === 1 && r.revision_id && revNum > 0;
              const thumb = r.thumbnail ? '<img class="mc-i3d-film-thumb" alt="该版房间预览" loading="lazy" src="' + esc(r.thumbnail) + '">'
                : '<div class="mc-i3d-film-thumb mc-i3d-film-thumb-empty">v' + revNum + '</div>';
              return `
            <div class="mc-i3d-film-frame">
              ${thumb}
              <div class="mc-i3d-film-meta">
                <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;">
                  <span class="mc-badge mc-badge-accent">v${revNum}</span>
                  <span class="mc-badge">${r.actor === "bot" ? "伙伴" : "我"}</span>
                </div>
                <div class="mc-i3d-film-summary" title="${esc(r.summary)}">${esc(r.summary)}</div>
                <div class="mc-hint">${esc(r.timeLabel)}</div>
              </div>
              <div class="mc-i3d-film-actions">
                <button type="button" class="mc-btn mc-btn-xs mc-btn-primary" data-restore-rev="${index}" ${enabled ? "" : "disabled"}>${enabled ? "恢复此版本" : "仅供查看"}</button>
              </div>
            </div>`;
            }
          )
          .join("");
        listEl.querySelectorAll("[data-restore-rev]").forEach((btn) =>
          btn.addEventListener("click", async () => {
            if (live() && btn.isConnected) this._reviewRevision(this._historyRevs[Number(btn.dataset.restoreRev)], context);
          })
        );
      }
    } catch (err) {
      if (!live() || !listEl) return;
      listEl.textContent = "";
      const retry = describe(listEl, "加载失败，点此重试", "button");
      retry.className = "mc-btn";
      retry.onclick = () => { if (live()) { pop.hidden = true; this.toggleHistoryPopover(); } };
    }
  }

  _closeHistoryPopover() {
    this._historyRead++;
    const pop = this._el("indoor-history-popover");
    if (pop) pop.hidden = true;
  }

  openBlueprintModal() {
    const space = this._getActiveSpace();
    if (!space || !space.space_id || space.world_id !== this.store.target.world_id) {
      this.app.ui.toast("请先打开一个已保存的室内空间。", "risk");
      return;
    }
    this._el("modal-indoor-blueprint")?.close();
    return reviewBlueprint({
      app: this.app, api: this.api, space,
      onApplied: result => {
        this.store.applyLivePatch({ indoor_space: result.indoor_space }, "blueprint_imported");
        this.syncState(this.store.state, "blueprint_imported");
      },
    });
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
    this._el("modal-indoor-blueprint")?.close();
  }

  applyPerformanceTuning(values = {}, snapshot = null) {
    this._perfTuningValues = { ...values };
    this._perfTuningSnapshot = snapshot;
    return this.stage?.applyPerformanceTuning?.(values, snapshot) || null;
  }

  _reviewRevision(entry, context) {
    if (!entry?.revision_id || !this._current(context) || this.store.state.edit_version !== 1) return;
    const review = reviewDialog("恢复房间布局", context.target);
    this._historyReview = review.dialog;
    describe(review.fields, this._getActiveSpace().name + " · 版本 " + context.params.base_rev + " → 版本 " + entry.layout_rev, "strong");
    describe(review.fields, entry.summary);
    describe(review.fields, "这会替换整个空间的布局，并保留当前版本。");
    review.next("确认恢复", async live => {
      const result = await this.restoreHistoryRevision(entry.layout_rev, context.params.space_id, entry.revision_id);
      if (!live()) return;
      if (!result) throw new Error("尚未确认恢复，请先刷新布局。");
      review.dialog.close();
      this._closeHistoryPopover();
    }, "正在恢复…", true);
  }

  async restoreHistoryRevision(rev, spaceId, revisionId) {
    const context = this._roomTarget;
    if (!this._current(context) || context.params.space_id !== spaceId || !revisionId || context.restoring ||
        this.store.state.edit_version !== 1) return;
    context.restoring = true;
    try {
      const res = await this.api.restoreIndoorHistory(rev, { ...context.params, revision_id: revisionId });
      if (!this._current(context)) return;
      const space = res?.indoor_space;
      if (!res?.ok || res.restored_from_rev !== rev || !this._matches(space, context) ||
          space.space_id !== spaceId || !(space.layout_rev > context.params.base_rev)) {
        throw new Error(res?.message || "恢复结果不完整，请刷新。");
      }
      this.store.applyLivePatch({ indoor_space: space }, "history_restored");
      this.app.ui.toast("已恢复版本 " + rev + " 的布局，当前版本为 " + space.layout_rev + "。");
      return res;
    } catch (error) {
      if (this._current(context)) this.app.ui.toast(error.message || "恢复历史版本失败", "risk");
      return null;
    } finally {
      context.restoring = false;
    }
  }

  dispose() {
    this._roomTarget = null;
    this._historyReview?.close();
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
