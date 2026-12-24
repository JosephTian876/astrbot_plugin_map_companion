/**
 * 陪伴地图 · 绘本风 2D 活态建筑平面图渲染引擎 (indoor-svg-renderer.js)
 * ----------------------------------------------------------------------------
 * - 静态建筑层与活态角色层彻底分离（static-plan / snap-guides / live-actors / calibration）
 * - 单一合并建筑墙体层 + 真实门洞切口 + 90° 门扇弧线 + 木质窗台窗帘 + 绘本房名绶带
 * - 默认纯净生活浏览态；点击「布置小家」切换极简布置模式与微调房间位置锚点校准
 */

import {
  buildFlooringPatternDefs,
  computeSmartRoomLabelPosition,
  getFlooringPatternFill,
  getRecommendedFurnitureForRoom,
  renderDoorClearanceZones,
  renderIndoorStudioPanel,
  renderInlineSvgIcon,
  renderSvgGlyphGroup,
  smartWallSnapFurniture,
} from "./indoor-studio-editor.js";
import {
  bindIndoorCalibrationDrag,
  bindIndoorFurnitureInteractions,
  IndoorDraftManager,
} from "./indoor-draft-controller.js";
import { currentDraft, saveCurrentDraft } from "./indoor-draft-session.js";
import { locateItem, memoriesAt, openItem } from "./indoor-memories.js";
import {
  buildIndoorStudioCallbacks,
  ensureAndSwitchToPlaceIndoor,
  renderUnoccupiedSpaceBanner,
} from "./indoor-architect-panel.js";
import { apiClient, resolveSafeAvatarSrc } from "./api-client.js";
import { displayTheme, isDarkTheme } from "./theme-core.js";
import { store } from "./state-store.js";
import {
  attachIndoorUserAvatarFallback,
  buildIdleActivityPhrase,
  computeDoorwayWaypoints,
  computeSideBySideUserAnchor,
  getFurnitureInteractionMeta,
  getSolarLightingProfile,
  renderFurniturePopoverHtml,
  renderLivingLightingDefs,
  renderLivingLightingOverlay,
  renderMemoryFirefliesLayer,
  renderWindowWeatherOverlay,
} from "./indoor-living-effects.js";
import { IndoorPopoverController } from "./indoor-popover-controller.js";
import {
  renderArchitecturalDoors,
  renderInnerWallShadows,
  renderStorybookRoomLabel,
  renderStorybookWindows,
  renderWallLayer,
  syncStorybookRoomRibbonStates,
} from "./indoor-wall-layer.js";
import {
  ALL_FURNITURE_TYPES,
  FURNITURE_LIBRARY_TYPES,
  FURNITURE_VARIANTS,
  FURNITURE_Z_LAYERS,
  getFurnitureZLayer,
  renderFurnitureItem,
  renderPetEntity,
  sortFurnitureByZOrder,
  VENUE_FURNITURE_TYPES,
} from "./indoor-furniture-art.js";
import {
  buildLiveActorsMarkup,
  computeIdleSpotNearFurniture,
  estimateSvgPillWidth,
  renderActivityBubbleSvg,
  runCompanionWalkAnimation,
  truncateVisualLabel,
} from "./indoor-avatar-motion.js";
import { parseSolarHour } from "./indoor-studio-controller.js";

export {
  ALL_FURNITURE_TYPES,
  FURNITURE_LIBRARY_TYPES,
  FURNITURE_VARIANTS,
  FURNITURE_Z_LAYERS,
  getFurnitureZLayer,
  renderFurnitureItem,
  renderPetEntity,
  renderWallLayer,
  sortFurnitureByZOrder,
  VENUE_FURNITURE_TYPES,
};

const esc = (s) =>
  String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function prefersReducedMotion() {
  try {
    return Boolean(typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  } catch (_) {
    return false;
  }
}

function isDomLiteMode() {
  try {
    return Boolean(typeof document !== "undefined" && document.documentElement?.dataset?.lite === "true");
  } catch (_) {
    return false;
  }
}

function parseViewBox(vb) {
  const parts = Array.isArray(vb) ? vb.map(Number) : String(vb || "0 0 640 440").trim().split(/[\s,]+/).map(Number);
  const x = Number.isFinite(parts[0]) ? parts[0] : 0;
  const y = Number.isFinite(parts[1]) ? parts[1] : 0;
  const w = Number.isFinite(parts[2]) && parts[2] > 0 ? parts[2] : 640;
  const h = Number.isFinite(parts[3]) && parts[3] > 0 ? parts[3] : 440;
  return { x, y, w, h, str: `${x} ${y} ${w} ${h}` };
}

function roomAnchorOf(room, { w = 640, h = 440, x = 0, y = 0 } = {}) {
  if (Array.isArray(room?.anchor) && room.anchor.length >= 2) {
    const ax = Number(room.anchor[0]);
    const ay = Number(room.anchor[1]);
    if (Number.isFinite(ax) && Number.isFinite(ay)) {
      return { x: x + clamp(ax, 0.03, 0.97) * w, y: y + clamp(ay, 0.03, 0.97) * h };
    }
  }
  if (room?.role_anchor && Number.isFinite(room.role_anchor.x) && Number.isFinite(room.role_anchor.y)) {
    return { x: Number(room.role_anchor.x), y: Number(room.role_anchor.y) };
  }
  return {
    x: Number(room?.x || 100) + Number(room?.w || 100) * 0.5,
    y: Number(room?.y || 100) + Number(room?.h || 100) * 0.5,
  };
}

function normalizeSpaceFloors(space) {
  if (Array.isArray(space?.floors) && space.floors.length) {
    return space.floors.map((fl, idx) => ({
      floor_id: String(fl?.floor_id || `F${idx + 1}`).toUpperCase(),
      label: String(fl?.label || `${idx + 1}层`),
      level: Number.isFinite(Number(fl?.level)) ? Number(fl.level) : idx + 1,
      rooms: Array.isArray(fl?.rooms)
        ? fl.rooms.map((r) => ({ ...r, floor_id: String(fl?.floor_id || r?.floor_id || `F${idx + 1}`).toUpperCase() }))
        : [],
    }));
  }
  const fallback = Array.isArray(space?.rooms)
    ? space.rooms.map((r) => ({ ...r, floor_id: String(r?.floor_id || "F1").toUpperCase() }))
    : [];
  return [{ floor_id: "F1", label: "1层", level: 1, rooms: fallback }];
}

function shortFloorTabLabel(fl) {
  return String(fl?.label || fl?.floor_id || "1层").trim().split("·")[0].trim() || fl?.floor_id || "1层";
}

function parseClockTime(snap = {}, fallbackHour = 10) {
  const wp = String(snap?.weather?.solar_phase || "").trim().toLowerCase();
  const m = String(snap?.local_time_label || "").match(/(\d{1,2})\s*[:：]\s*(\d{2})/);
  if (m && !((wp === "dawn" || wp === "morning" || wp === "afternoon") && snap?.distance_arc?.timezone_mode === "follow_user" && (Number(m[1]) < 5 || Number(m[1]) >= 20))) return { hour: Number(m[1]) % 24, minute: Number(m[2]) % 60 };
  const h = Number.isFinite(Number(fallbackHour)) ? Number(fallbackHour) : 10;
  return { hour: Math.floor(h) % 24, minute: Math.floor((h - Math.floor(h)) * 60) % 60 };
}

function collectDeclaredPets(space, state) {
  const out = [];
  const seen = new Set();
  const addList = (list) => {
    if (!Array.isArray(list)) return;
    for (const p of list) {
      if (!p || typeof p !== "object") continue;
      const pid = String(p.id || p.pet_id || `${p.species || "pet"}:${p.name || out.length}`);
      if (seen.has(pid)) continue;
      seen.add(pid);
      out.push(p);
    }
  };
  addList(space?.pets);
  addList(state?.world?.world_canon?.pets);
  addList(state?.world?.world_canon?.household_pets);
  return out;
}

function resolvePetAnchorPos(pet, rooms = []) {
  if (!Array.isArray(rooms) || !rooms.length) return null;
  if (Number.isFinite(Number(pet?.x)) && Number.isFinite(Number(pet?.y)) && (Number(pet.x) > 0 || Number(pet.y) > 0)) {
    return { x: Number(pet.x), y: Number(pet.y) };
  }
  const targetRoom = (pet?.room_id && rooms.find((r) => r.room_id === pet.room_id)) || rooms[0];
  if (!targetRoom) return null;
  const anchorKind = String(pet?.anchor || "rug").trim().toLowerCase();
  const furn = Array.isArray(targetRoom.furniture) ? targetRoom.furniture : [];
  const host =
    furn.find((f) => String(f?.type || "").toLowerCase() === anchorKind) ||
    furn.find((f) => ["rug", "bed", "sofa"].includes(String(f?.type || "").toLowerCase()));
  if (host) {
    return {
      x: Number(host.x || targetRoom.x || 0) + Number(host.w || 40) * 0.72,
      y: Number(host.y || targetRoom.y || 0) + Number(host.h || 32) * 0.68,
    };
  }
  return {
    x: Number(targetRoom.x || 0) + Number(targetRoom.w || 120) * 0.65,
    y: Number(targetRoom.y || 0) + Number(targetRoom.h || 100) * 0.68,
  };
}

const STEAM_FURNITURE_TYPES = new Set([
  "kitchen_counter", "tea_table", "kotatsu", "alchemy_desk", "coffee_bar", "espresso_machine", "hot_drink",
]);

function isSleepingState(snap = {}, state = null) {
  const s1 = String(snap?.status || "").trim().toLowerCase();
  const s2 = String(state?.presence?.state || "").trim().toLowerCase();
  return Boolean(s1 === "sleeping" || s2 === "sleeping" || snap?.is_sleeping === true || String(snap?.activity || "").trim() === "安静睡眠中");
}

function isWanderBlockedState(snap = {}, state = null) {
  if (isSleepingState(snap, state)) return true;
  const st = String(snap?.status || state?.presence?.state || "").trim().toLowerCase();
  if (st === "commuting" || st === "in_transit") return true;
  if (snap?.active_episode_locked === true || snap?.episode_locked === true || snap?.active_episode?.locked === true) {
    return true;
  }
  return false;
}

export class IndoorSvgRenderer {
  constructor(container, callbacks = {}) {
    this.container = container;
    this.callbacks = callbacks;
    this.state = null;
    this.draft = new IndoorDraftManager();
    this._lastSpaceId = null;
    this._lastFloorId = null;
    this._lastViewBoxStr = null;
    this._lastRoleRoomId = null;
    this._lastRolePos = null;
    this._lastStaticKey = null;
    this._lastFirefliesKey = null;
    this._lastLiveKey = null;
    this._lastLiveVisualKey = null;
    this._lastBannersHtml = null;
    this._lastPillHtml = null;
    this._lastFooterHtml = null;
    this._lastRenderCtx = null;
    this._popoverCtrl = new IndoorPopoverController(this);
    this._staticPlanMemo = new Map();
    this._staticPlanBuildCount = 0;
    this._walkRaf = null;
    this._walkStepTimer = null;
    this._idleTimer = null;
    this._bubbleTimer = null;
    this._idleTargetIdx = -1;
    this._drawerExpanded = false;
    this._lastDrawerKey = null;
    this._furnPopover = null;
    this._activeWalkDestRoomId = null;
  }

  focusFurniture(roomId, index) {
    if (!roomId || !Number.isInteger(index) || index < 0) return;
    this._furnPopover = openItem(this, this._lastRenderCtx?.rooms.find(room => room.room_id === roomId), index);
    if (this.state) this.render(this.state);
  }

  openStudioDrawer(tab = null) {
    if (tab) this.draft.activeStudioTab = tab;
    this._drawerExpanded = true;
    if (this.state) this.render(this.state);
  }

  onViewLeave() {
    this.getSvgElement()?._mcCancelCalibration?.();
    this.getSvgElement()?._mcCancelFurniture?.();
    this._cancelWalk();
    this._cancelIdleWander();
    this._popoverCtrl.teardownGuards();
  }

  dispose() {
    this.onViewLeave();
  }

  _cancelWalk() {
    if (this._walkRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(this._walkRaf);
    this._walkRaf = null;
    this._activeWalkDestRoomId = null;
    if (this._walkStepTimer) {
      clearTimeout(this._walkStepTimer);
      this._walkStepTimer = null;
    }
    const stepsLayer = this.getSvgElement()?.querySelector?.("#mc-indoor-footsteps");
    if (stepsLayer) stepsLayer.innerHTML = "";
  }

  _cancelIdleWander() {
    if (this._idleTimer) {
      clearTimeout(this._idleTimer);
      this._idleTimer = null;
    }
    if (this._bubbleTimer) {
      clearTimeout(this._bubbleTimer);
      this._bubbleTimer = null;
    }
  }

  getSvgElement() {
    return this.container?.querySelector("#mc-indoor-svg") || this.container?.querySelector("svg") || null;
  }

  _buildStaticPlanMarkup(ctx) {
    const {
      space, serverSpace, floors, activeFloor, vb, rooms, inspectedRoom, roleRoom, selFurn,
      arrangeMode, usingImageBackdrop, backdropSrc, lightingProf, weather, showCityWeather,
      isCompanionInThisSpace, isSleeping, snap, state, lite, reducedMotion,
    } = ctx;
    const staticMotion = Boolean(lite || reducedMotion);

    const defsHtml = `
      ${buildFlooringPatternDefs()}
      ${renderLivingLightingDefs(lightingProf, { lite, disableSketch: staticMotion, weatherCode: weather.code || weather.condition || "" })}
      <clipPath id="mc-indoor-avatar-clip"><circle cx="0" cy="0" r="16" /></clipPath>
      <clipPath id="mc-indoor-user-avatar-clip"><circle cx="0" cy="0" r="14" /></clipPath>
    `;

    const imageBackdropLayer = usingImageBackdrop
      ? `<image id="mc-indoor-backdrop-img" href="${esc(backdropSrc)}" x="0" y="0" width="${vb.w}" height="${vb.h}" preserveAspectRatio="xMidYMid slice" />`
      : `<rect class="mc-fp-paper-backdrop" x="0" y="0" width="${vb.w}" height="${vb.h}" fill="url(#mc-fp-paper-grain)" />`;

    const botanicalCorner = usingImageBackdrop
      ? ""
      : `<g class="mc-fp-botanical" opacity="0.46" stroke="var(--mc-indoor-plant)" fill="none" stroke-width="1.3" stroke-linecap="round" pointer-events="none">
           <path d="M 10 38 Q 22 20 34 10" /><path d="M 18 28 L 10 21 M 22 22 L 29 24 M 26 16 L 19 10" />
           <circle cx="15" cy="14" r="1.5" fill="var(--mc-indoor-plant)" />
         </g>`;

    const timeText = showCityWeather
      ? `${esc(snap.local_time_label || "")}${state.config?.role_timezone_mode === "role_city" ? "" : snap.local_time_label ? " · 同频陪伴" : "同频陪伴"}`
      : esc(serverSpace.place_city || "");
    const showFloorPrefix = Array.isArray(floors) && floors.length > 1;
    const rawLeftCaption = `${showFloorPrefix ? `${activeFloor?.label || "1层"} · ` : ""}${space.exterior_label || "窗外风景"}${
      showCityWeather
        ? ` · ${weather.condition || "晴"}${Number.isFinite(weather.temperature_c) ? ` ${weather.temperature_c}°C` : ""}`
        : ` · ${serverSpace.place_city || "另一座城市"} · 当前空置`
    }`;
    const maxLeftChars = Math.max(18, Math.floor((vb.w - (timeText ? 228 : 96)) / 10.5));
    const safeLeftCaption = truncateVisualLabel(rawLeftCaption, maxLeftChars);
    const headerCaptionSvg = usingImageBackdrop
      ? ""
      : `<text class="mc-fp-caption-left" x="48" y="25" fill="var(--mc-text-soft)" font-size="11" font-family="var(--mc-font-sans)">${esc(safeLeftCaption)}</text>
         ${timeText ? `<text class="mc-fp-caption-right" x="${(vb.w - 36).toFixed(1)}" y="25" text-anchor="end" fill="var(--mc-text-faint)" font-size="10.5" font-family="var(--mc-font-mono)">${timeText}</text>` : ""}`;

    let planBodySvg = "";
    if (usingImageBackdrop) {
      planBodySvg = rooms
        .map((room) => {
          const isInspected = room.room_id === inspectedRoom?.room_id;
          const isRoleHere = room.room_id === roleRoom?.room_id;
          const pt = roomAnchorOf(room, vb);
          const cleanTitle = computeSmartRoomLabelPosition(room).label;
          const pillW = Math.max(76, [...cleanTitle].length * 11 + 28);
          return `<g class="mc-indoor-room-group is-image-hotspot${isInspected ? " is-selected" : ""}${isRoleHere ? " is-role-here" : ""}" data-room-id="${esc(room.room_id)}" tabindex="0" role="button" aria-label="查看房间：${esc(cleanTitle)}">
            <rect class="mc-room-highlight" x="${room.x}" y="${room.y}" width="${room.w}" height="${room.h}" rx="10" fill="var(--mc-accent)" fill-opacity="${isInspected ? "0.14" : "0.01"}" stroke="${isInspected ? "var(--mc-accent)" : "var(--mc-fp-ribbon-edge)"}" stroke-width="${isInspected ? "2" : "1"}" stroke-dasharray="${isInspected ? "5 3" : "3 5"}" />
            <g class="mc-indoor-hotspot-pill" transform="translate(${pt.x.toFixed(1)}, ${(pt.y - 28).toFixed(1)})" opacity="${isInspected || isRoleHere ? "1" : "0.92"}">
              <rect x="${(-pillW * 0.5).toFixed(1)}" y="-11" width="${pillW.toFixed(1)}" height="22" rx="11" fill="var(--mc-fp-ribbon-bg)" stroke="${isInspected ? "var(--mc-accent)" : "var(--mc-fp-ribbon-edge)"}" stroke-width="1.2" />
              ${renderSvgGlyphGroup(room.kind, -pillW * 0.5 + 6, -6.2, 0.76, isInspected ? "var(--mc-accent-ink)" : "var(--mc-text-soft)")}
              <text x="${(-pillW * 0.5 + 22).toFixed(1)}" dy="3.5" fill="var(--mc-text-strong)" font-size="10.5" font-weight="600" font-family="var(--mc-heading-font)">${esc(cleanTitle)}</text>
            </g>
          </g>`;
        })
        .join("");
    } else {
      const canon = state?.world?.world_canon || {};
      const eraOrGenre = String(canon.era || canon.setting_genre || "modern").trim().toLowerCase();
      const allowModernClock = !["ancient", "fantasy", "historical"].includes(eraOrGenre);
      const clockTime = parseClockTime(snap, lightingProf.hour);
      const isCommercialVenue = Boolean(
        ["cafe", "teahouse", "restaurant", "bakery"].includes(String(space?.archetype || "").toLowerCase())
      );

      const floorsHtml = rooms
        .map((room) => {
          const isInspected = room.room_id === inspectedRoom?.room_id;
          const isRoleHere = room.room_id === roleRoom?.room_id;
          const lbl = computeSmartRoomLabelPosition(room);
          return `<g class="mc-indoor-room-group${isInspected ? " is-selected" : ""}${isRoleHere ? " is-role-here" : ""}" data-room-id="${esc(room.room_id)}" tabindex="0" role="button" aria-label="查看房间：${esc(lbl.label)}">
            <rect class="mc-room-floor" x="${room.x}" y="${room.y}" width="${room.w}" height="${room.h}" fill="${getFlooringPatternFill(room.flooring, room.kind)}" />
            <rect class="mc-room-highlight" x="${room.x + 2}" y="${room.y + 2}" width="${Math.max(0, room.w - 4)}" height="${Math.max(0, room.h - 4)}" fill="var(--mc-accent)" opacity="${isInspected ? "0.09" : "0"}" />
          </g>`;
        })
        .join("");

      // Strict deterministic 5-Layer Z-Order:
      // Layer 0 (floor_cover: rug) -> Layer 1 (furniture) -> Layer 2 (tabletop/decor) -> Layer 3 (declared pets) -> Layer 4 (live actors)
      const floorCoverChunks = [];
      const furnitureChunks = [];
      const decorChunks = [];
      for (const room of rooms) {
        const isRoleInThisRoom = Boolean(isCompanionInThisSpace && !isSleeping && roleRoom && roleRoom.room_id === room.room_id);
        const allowSteamInRoom = isRoleInThisRoom || (isCommercialVenue && isCompanionInThisSpace && !isSleeping);
        for (const entry of sortFurnitureByZOrder(room.furniture || [])) {
          const f = entry.item;
          const idx = entry.index;
          const markup = renderFurnitureItem(f, lightingProf.lighting?.lamps_on ?? (lightingProf.isWarmNight || lightingProf.lampHalo), {
            roomId: room.room_id,
            index: idx,
            lite: staticMotion,
            arrangeMode,
            withCat: false,
            allowSteam: allowSteamInRoom,
            allowModernClock,
            localHour: clockTime.hour,
            localMinute: clockTime.minute,
            selected: Boolean(arrangeMode && selFurn && selFurn.roomId === room.room_id && selFurn.index === idx),
          });
          if (entry.layer === FURNITURE_Z_LAYERS.FLOOR_COVER) floorCoverChunks.push(markup);
          else if (entry.layer === FURNITURE_Z_LAYERS.TABLETOP_DECOR) decorChunks.push(markup);
          else furnitureChunks.push(markup);
        }
      }

      // Layer 3: Explicit declared pets ONLY (ZERO phantom cats when pets list is empty!)
      const declaredPets = collectDeclaredPets(space, state);
      const petsHtml = declaredPets
        .map((pet) => {
          const pos = resolvePetAnchorPos(pet, rooms);
          return pos ? renderPetEntity(pet, pos, { lite: staticMotion }) : "";
        })
        .join("");

      const labelsHtml = rooms
        .map((room) =>
          renderStorybookRoomLabel(room, computeSmartRoomLabelPosition(room), {
            isInspected: room.room_id === inspectedRoom?.room_id,
            isRoleHere: room.room_id === roleRoom?.room_id,
          })
        )
        .join("");

      const clearanceHtml = arrangeMode
        ? `<g class="mc-fp-clearance-layer" pointer-events="none">${rooms.map((r) => renderDoorClearanceZones(r, true)).join("")}</g>`
        : "";

      planBodySvg = `
        <g class="mc-fp-floor-base" data-sublayer="floor-base">${floorsHtml}</g>
        ${renderInnerWallShadows(rooms)}
        <g class="mc-fp-furniture-layer" data-sublayer="furniture">
          <g class="mc-fp-z-floor-cover" data-z-layer="0">${floorCoverChunks.join("")}</g>
          <g class="mc-fp-z-furniture" data-z-layer="1">${furnitureChunks.join("")}</g>
          <g class="mc-fp-z-decor" data-z-layer="2">${decorChunks.join("")}</g>
        </g>
        ${petsHtml ? `<g class="mc-fp-pets-layer" data-sublayer="pets" data-z-layer="3">${petsHtml}</g>` : ""}
        ${renderWallLayer(rooms, { lite: staticMotion })}
        ${renderStorybookWindows(rooms, lightingProf)}
        ${renderArchitecturalDoors(rooms)}
        ${clearanceHtml}
        <g class="mc-fp-labels-layer" data-sublayer="room-labels">${labelsHtml}</g>
      `;
    }

    const weatherCode = weather.code || weather.condition || "";
    const lightingOverlay = usingImageBackdrop
      ? ""
      : renderLivingLightingOverlay(rooms, lightingProf, vb.w, vb.h, staticMotion, { weatherCode });
    const weatherOverlay = renderWindowWeatherOverlay(rooms, weatherCode, lightingProf, staticMotion, vb.w, vb.h);

    const hintW = Math.min(380, Math.max(240, vb.w - 80));
    const emptyFloorHint = !rooms.length
      ? `<g pointer-events="none">
           <rect x="${((vb.w - hintW) * 0.5).toFixed(1)}" y="${(vb.h * 0.5 - 37).toFixed(1)}" width="${hintW.toFixed(1)}" height="74" rx="14" fill="var(--mc-fp-ribbon-bg)" stroke="var(--mc-line-firm)" />
           <text x="${(vb.w * 0.5).toFixed(1)}" y="${(vb.h * 0.5 - 6).toFixed(1)}" text-anchor="middle" fill="var(--mc-text-strong)" font-size="13" font-weight="600">${esc(activeFloor?.label || "当前楼层")} 暂无房间</text>
           <text x="${(vb.w * 0.5).toFixed(1)}" y="${(vb.h * 0.5 + 16).toFixed(1)}" text-anchor="middle" fill="var(--mc-text-soft)" font-size="11">点右上角「布置小家」或「⋯ 更多」即可添加或迁入房间</text>
         </g>`
      : "";

    return {
      defsHtml,
      staticPlanHtml: `${imageBackdropLayer}${botanicalCorner}${headerCaptionSvg}${planBodySvg}${lightingOverlay}${weatherOverlay}${emptyFloorHint}`,
    };
  }

  _buildCalibrationMarkup(rooms, vb, calibrating) {
    if (!calibrating) return "";
    return rooms
      .map((room) => {
        const pt = roomAnchorOf(room, vb);
        const calLabel = truncateVisualLabel(room.name, 14);
        const pillW = estimateSvgPillWidth(calLabel, { minWidth: 72, maxWidth: 168, padX: 18 });
        return `<g class="mc-indoor-anchor-handle" data-calibrate-room="${esc(room.room_id)}" transform="translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)})">
          <circle r="15" fill="var(--mc-warn)" fill-opacity="0.24" stroke="var(--mc-warn)" stroke-width="1.6" stroke-dasharray="3 2" />
          <circle r="7.5" fill="var(--mc-warn)" stroke="var(--mc-surface-raised)" stroke-width="2" />
          <rect x="${(-pillW * 0.5).toFixed(1)}" y="13" width="${pillW.toFixed(1)}" height="17" rx="8.5" fill="var(--mc-surface-raised)" stroke="var(--mc-warn)" stroke-width="1" />
          <text text-anchor="middle" y="24.5" fill="var(--mc-text-strong)" font-size="9.5" font-weight="600">${esc(calLabel)}</text>
        </g>`;
      })
      .join("");
  }

  render(state) {
    this.state = state;
    if (!this.container) return;

    const serverSpace = this._resolveSpace(state);
    if (!serverSpace) {
      this._cancelWalk();
      this._cancelIdleWander();
      this._lastSpaceId = null;
      this._lastFloorId = null;
      this._lastStaticKey = null;
      this._lastFirefliesKey = null;
      this._lastBannersHtml = null;
      this._lastPillHtml = null;
      this._lastFooterHtml = null;
      this._popoverCtrl.reset();
      this.container.innerHTML = `
        <div class="mc-indoor-stage-card" style="padding: 28px; text-align: center; height: auto;">
          <h3>当前地点暂无室内平面图</h3>
          <p class="mc-hint" style="margin: 8px 0 14px;">可在「世界工坊」一键切换 7 套通用空间模板，或开启移动基地随旅程同行。</p>
          <button type="button" class="mc-btn mc-btn-primary" id="btn-indoor-empty-exit">${renderInlineSvgIcon("home", 14)} 返回地图</button>
        </div>
      `;
      this.container.querySelector("#btn-indoor-empty-exit")?.addEventListener("click", () => this.callbacks.onExitIndoor?.());
      return;
    }

    const space = currentDraft(this, serverSpace, state, IndoorDraftManager);
    const isDraftDirty = this.draft.isDirty();
    const selFurn = this.draft.selectedFurniture;
    const vb = parseViewBox(space.viewbox || space.view_box);
    const snap = state.scene_snapshot || {};
    const weather = snap.weather || {};
    const solarPhase = snap.weather?.solar_phase || snap.solar_phase || "afternoon";
    const isLightTheme = !isDarkTheme(displayTheme(state));
    const lighting = serverSpace.effective_lighting ?? space.lighting;
    const lightingProf = getSolarLightingProfile({ lighting, hour: parseSolarHour(snap, state), solarPhase, weatherSolarPhase: weather.solar_phase || "", lightTheme: isLightTheme, isSleeping: isSleepingState(snap, state), weatherCode: weather.code || weather.condition || "" });
    const lite = Boolean(state.config?.lite_performance_mode || isDomLiteMode());
    const reducedMotion = prefersReducedMotion();
    const floors = normalizeSpaceFloors(space);
    const allRooms = floors.flatMap((fl) => fl.rooms);

    const backdropMode = ["vector", "ai_art", "custom_image"].includes(space.backdrop_mode) ? space.backdrop_mode : "vector";
    const backdropSrc = backdropMode === "vector" ? "" : state.resolvedIndoorBackdropSrc || space.backdrop_image_url || "";
    const usingImageBackdrop = Boolean(backdropMode !== "vector" && backdropSrc);
    const calibrating = Boolean(state.indoorCalibrateMode);
    const studioOpen = Boolean(state.indoorStudioOpen);
    const arrangeMode = Boolean(studioOpen || isDraftDirty);
    const generating = Boolean(state.backdropGenerating);
    if (!studioOpen) this._drawerExpanded = false;

    const isCommuting =
      snap.status === "commuting" ||
      snap.status === "in_transit" ||
      (!snap.status && (state.presence?.state === "commuting" || Boolean(state.presence?.transit)));
    const hasLiveSnapLoc = Boolean(snap.indoor_space_id || snap.place_id);
    const isCompanionInThisSpace = hasLiveSnapLoc
      ? !isCommuting &&
        Boolean((snap.indoor_space_id && space.space_id === snap.indoor_space_id) || (space.place_id && space.place_id === snap.place_id))
      : typeof serverSpace.companion_present === "boolean"
      ? serverSpace.companion_present
      : false;
    const roleRoomId = isCompanionInThisSpace ? snap.room_id || state.presence?.room_id || allRooms[0]?.room_id : null;
    const roleRoom = isCompanionInThisSpace ? allRooms.find((r) => r.room_id === roleRoomId) || allRooms[0] || null : null;
    const roleFloorId = roleRoom?.floor_id || null;
    const inspectedGlobal = allRooms.find((r) => r.room_id === state.inspectedRoomId) || null;
    const activeFloorId =
      (state.activeIndoorFloorId && floors.some((f) => f.floor_id === state.activeIndoorFloorId)
        ? state.activeIndoorFloorId
        : inspectedGlobal?.floor_id || roleFloorId) || floors[0]?.floor_id;
    const activeFloor = floors.find((f) => f.floor_id === activeFloorId) || floors[0];
    const rooms = activeFloor?.rooms || [];
    const roleOnThisFloor = Boolean(isCompanionInThisSpace && roleRoom && rooms.some((r) => r.room_id === roleRoom.room_id));
    const inspectedRoom = rooms.find((r) => r.room_id === state.inspectedRoomId) || (roleOnThisFloor ? roleRoom : rooms[0]) || null;
    const isSameAsRole = Boolean(isCompanionInThisSpace && inspectedRoom && roleRoom && inspectedRoom.room_id === roleRoom.room_id);
    const coPresent = Boolean(isCompanionInThisSpace && snap.co_present);
    const roleName = snap.role_name || state.world?.role_name || "你的伙伴";
    const avatarSrc = resolveSafeAvatarSrc(state, snap, apiClient);
    const showCityWeather = isCompanionInThisSpace || !serverSpace.place_city || !snap.city || serverSpace.place_city === snap.city;

    const targetRolePos = roleOnThisFloor ? roomAnchorOf(roleRoom, vb) : { x: vb.w * 0.5, y: vb.h * 0.5 };
    const sameStage = this._lastSpaceId === space.space_id && this._lastFloorId === (activeFloor?.floor_id || null) && this._lastViewBoxStr === vb.str;
    const shouldAnimateWalk = Boolean(
      roleOnThisFloor && !lite && !prefersReducedMotion() && !calibrating && sameStage &&
      this._lastRoleRoomId && this._lastRoleRoomId !== roleRoom?.room_id && this._lastRolePos
    );
    const prevRoom = shouldAnimateWalk ? rooms.find((r) => r.room_id === this._lastRoleRoomId) : null;
    const startPos = shouldAnimateWalk ? { ...this._lastRolePos } : targetRolePos;
    const walkPathPts = shouldAnimateWalk ? computeDoorwayWaypoints(prevRoom, roleRoom, startPos, targetRolePos) : [targetRolePos];
    const walkAlreadyTargetingSameRoom = Boolean(
      this._walkRaf && sameStage && roleOnThisFloor && (!this._activeWalkDestRoomId || this._activeWalkDestRoomId === roleRoom?.room_id)
    );

    this._lastSpaceId = space.space_id;
    this._lastFloorId = activeFloor?.floor_id || null;
    this._lastViewBoxStr = vb.str;
    this._lastRoleRoomId = roleRoom?.room_id || null;
    if (roleOnThisFloor && !walkAlreadyTargetingSameRoom) this._lastRolePos = { ...targetRolePos };

    const userAnchor = computeSideBySideUserAnchor(roleRoom, targetRolePos, vb.w, vb.h);
    const userAvatarSrc = state.scope === "group" ? "" : state.resolvedUserAvatarSrc || "";
    const userAvatarMode = state.config?.user_avatar_mode || state.user_avatar?.mode || "auto_qq";

    const isSleeping = isSleepingState(snap, state);
    const wanderBlocked = isWanderBlockedState(snap, state);
    const staticCtx = {
      space, serverSpace, floors, activeFloor, vb, rooms, inspectedRoom, roleRoom, selFurn,
      arrangeMode, usingImageBackdrop, backdropSrc, lightingProf, weather, showCityWeather,
      isCompanionInThisSpace, isSleeping, snap, state, lite, reducedMotion,
    };
    const layoutRev = Number(space.layout_rev || serverSpace?.layout_rev || 1);
    const draftRev = Number(this.draft?.draftRevision || 0);
    const declaredPetsSig = collectDeclaredPets(space, state).map((p) => `${p.id || ""}:${p.species || ""}:${p.name || ""}:${p.room_id || ""}`).join(",");
    const clockBucket = parseClockTime(snap, lightingProf.hour);
    const isCommercialVenue = ["cafe", "teahouse", "restaurant", "bakery"].includes(String(space?.archetype || "").toLowerCase());
    const roleRoomHasSteam = Boolean(roleRoom && (roleRoom.furniture || []).some((f) => STEAM_FURNITURE_TYPES.has(String(f?.type || "").toLowerCase())));
    const occSteamKey = !isCompanionInThisSpace || isSleeping ? "0" : isCommercialVenue ? "venue" : roleRoomHasSteam ? roleRoom.room_id : "awake";
    const staticKey = JSON.stringify({
      sid: space.space_id, fid: activeFloor?.floor_id || "", fc: floors.length, rev: layoutRev, drev: draftRev,
      dirty: isDraftDirty ? rooms.map((r) => [r.room_id, r.x, r.y, r.w, r.h, r.flooring, (r.furniture || []).length]) : 0,
      vb: vb.str, bm: backdropMode, bs: backdropSrc,
      ir: usingImageBackdrop ? (inspectedRoom?.room_id || "") : "", sf: arrangeMode ? selFurn : null,
      am: arrangeMode, cal: calibrating, lite, rm: reducedMotion, hb: Math.round(lightingProf.hour * 4) / 4,
      ck: `${clockBucket.hour}:${Math.floor(clockBucket.minute / 5)}`,
      wk: weather.code || weather.condition || "", scw: showCityWeather, lighting, lt: isLightTheme ? 1 : 0,
      occ: occSteamKey, slp: isSleeping ? 1 : 0,
      pets: declaredPetsSig, era: state?.world?.world_canon?.era || state?.world?.world_canon?.setting_genre || "",
    });
    const firefliesCaps = state.scope === "group" || arrangeMode || usingImageBackdrop ? [] : memoriesAt(state, space);
    const firefliesKey = `${layoutRev}|${space.space_id}|${activeFloor?.floor_id || ""}|${arrangeMode}|${usingImageBackdrop}|${lite}|${reducedMotion}|${firefliesCaps
      .map((m) => `${m?.id || m?.memory_id || ""}:${m?.room_id || ""}:${m?.furniture_id || m?.metadata?.furniture_id || m?.anchor_item || m?.furniture || ""}`)
      .join(",")}`;
    const buildFirefliesHtml = () =>
      !firefliesCaps.length
        ? ""
        : renderMemoryFirefliesLayer(rooms, firefliesCaps, { lite: Boolean(lite || reducedMotion), reducedMotion });
    const liveVisualKey = `${roleOnThisFloor}:${coPresent}:${calibrating}:${isSleeping}:${roleName}:${avatarSrc}:${userAvatarSrc}:${userAvatarMode}:${lite}:${reducedMotion}`;
    const liveKey = `${liveVisualKey}:${roleRoom?.room_id}:${Math.round(startPos.x)}:${Math.round(startPos.y)}`;
    const liveCtx = { roleOnThisFloor, coPresent, calibrating, isSleeping, state, startPos, userAnchor, roleRoom, roleName, avatarSrc, userAvatarSrc, userAvatarMode, lite, reducedMotion };

    const getMemoizedStaticPlan = () => {
      const cached = this._staticPlanMemo.get(staticKey);
      if (cached) return cached;
      const built = this._buildStaticPlanMarkup(staticCtx);
      this._staticPlanBuildCount += 1;
      if (this._staticPlanMemo.size >= 16) {
        const firstKey = this._staticPlanMemo.keys().next().value;
        if (firstKey !== undefined) this._staticPlanMemo.delete(firstKey);
      }
      this._staticPlanMemo.set(staticKey, built);
      return built;
    };

    const existingSvg = this.getSvgElement();
    const canIncrementalPatch = Boolean(
      sameStage && existingSvg &&
      existingSvg.querySelector('[data-layer="static-plan"]') &&
      existingSvg.querySelector('[data-layer="live-actors"]') &&
      this.container.querySelector("#mc-indoor-banners-slot") &&
      this.container.querySelector("#mc-indoor-footer-slot")
    );

    if (!canIncrementalPatch || this._lastStaticKey !== staticKey) {
      existingSvg?._mcCancelCalibration?.();
      existingSvg?._mcCancelFurniture?.();
    }
    if (!canIncrementalPatch) {
      this._cancelWalk();
      this._cancelIdleWander();
      const { defsHtml, staticPlanHtml } = getMemoizedStaticPlan();
      const firefliesHtml = buildFirefliesHtml();
      const live = buildLiveActorsMarkup(liveCtx);
      const calSvg = this._buildCalibrationMarkup(rooms, vb, calibrating);
      this._lastStaticKey = staticKey;
      this._lastCalibration = calSvg;
      this._lastFirefliesKey = firefliesKey;
      this._lastLiveKey = liveKey;
      this._lastLiveVisualKey = liveVisualKey;
      this._lastBannersHtml = null;
      this._lastPillHtml = null;
      this._lastFooterHtml = null;
      this._popoverCtrl.reset();

      this.container.innerHTML = `
        <div class="mc-indoor-workspace${arrangeMode ? " is-arrange-mode" : " is-living-view"}">
          <div class="mc-indoor-stage-card">
            <div id="mc-indoor-banners-slot"></div>
            <div class="mc-indoor-svg-box${isCompanionInThisSpace ? "" : " is-unoccupied-space"}${arrangeMode ? " is-arrange-mode" : ""}">
              <svg id="mc-indoor-svg" viewBox="${esc(vb.str)}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="${esc(space.name)} 室内平面图">
                <defs data-layer="defs">${defsHtml}</defs>
                <g data-layer="static-plan" id="mc-indoor-static-plan">${staticPlanHtml}</g>
                <g data-layer="memory-fireflies" id="mc-indoor-fireflies-layer" pointer-events="none">${firefliesHtml}</g>
                <g data-layer="snap-guides" id="mc-indoor-snap-guides" pointer-events="none"></g>
                <g data-layer="live-actors" id="mc-indoor-live-actors">
                  <g id="mc-indoor-footsteps" pointer-events="none"></g>
                  <g id="mc-indoor-copresent-layer" pointer-events="none">${live.coLineHtml}</g>
                  <g id="mc-indoor-role-actor-host" pointer-events="none">${live.roleAvatarHtml}</g>
                  <g id="mc-indoor-user-actor-host" pointer-events="none">${live.userAvatarHtml}</g>
                  <g id="mc-indoor-activity-bubble-host" pointer-events="none"></g>
                </g>
                <g data-layer="calibration" id="mc-indoor-calibration-layer">${calSvg}</g>
              </svg>
              <div id="mc-indoor-overlays-slot"></div>
              <div id="mc-arrange-pill-slot"></div>
            </div>
            <div class="mc-indoor-footer"><div id="mc-indoor-footer-slot"></div></div>
          </div>
          <aside id="mc-indoor-studio-drawer" class="mc-indoor-studio-drawer" ${studioOpen && this._drawerExpanded ? "" : "hidden"} aria-label="软装与地板工坊右侧抽屉"></aside>
        </div>
      `;
    } else {
      const wsEl = this.container.querySelector(".mc-indoor-workspace");
      if (wsEl) {
        wsEl.classList.toggle("is-arrange-mode", arrangeMode);
        wsEl.classList.toggle("is-living-view", !arrangeMode);
      }
      const boxEl = this.container.querySelector(".mc-indoor-svg-box");
      if (boxEl) {
        boxEl.classList.toggle("is-unoccupied-space", !isCompanionInThisSpace);
        boxEl.classList.toggle("is-arrange-mode", arrangeMode);
      }
      if (this._lastStaticKey !== staticKey) {
        const { defsHtml, staticPlanHtml } = getMemoizedStaticPlan();
        const defsEl = existingSvg.querySelector('[data-layer="defs"]');
        const staticEl = existingSvg.querySelector('[data-layer="static-plan"]');
        if (defsEl) defsEl.innerHTML = defsHtml;
        if (staticEl) staticEl.innerHTML = staticPlanHtml;
        this._lastStaticKey = staticKey;
      } else {
        const rightCap = existingSvg.querySelector(".mc-fp-caption-right");
        if (rightCap) {
          const timeText = showCityWeather
            ? `${snap.local_time_label || ""}${state.config?.role_timezone_mode === "role_city" ? "" : snap.local_time_label ? " · 同频陪伴" : "同频陪伴"}`
            : String(serverSpace.place_city || "");
          if (rightCap.textContent !== timeText) rightCap.textContent = timeText;
        }
        const roleRid = roleRoom?.room_id || "";
        const inspRid = inspectedRoom?.room_id || "";
        existingSvg.querySelectorAll?.(".mc-indoor-room-group[data-room-id]")?.forEach((g) => {
          const rid = g.getAttribute("data-room-id");
          g.classList?.toggle("is-role-here", Boolean(roleRid && rid === roleRid));
          const sel = Boolean(inspRid && rid === inspRid);
          g.classList?.toggle("is-selected", sel);
          const hl = g.querySelector?.(".mc-room-highlight");
          if (hl) hl.setAttribute?.("opacity", sel ? "0.09" : "0");
        });
        syncStorybookRoomRibbonStates(existingSvg, roleRid, inspRid);
      }
      if (this._lastFirefliesKey !== firefliesKey) {
        const ffLayer = existingSvg.querySelector('[data-layer="memory-fireflies"]');
        if (ffLayer) ffLayer.innerHTML = buildFirefliesHtml();
        this._lastFirefliesKey = firefliesKey;
      }
      const calLayer = existingSvg.querySelector('[data-layer="calibration"]');
      if (calLayer) {
        const calMarkup = this._buildCalibrationMarkup(rooms, vb, calibrating);
        if (this._lastCalibration !== calMarkup) {
          existingSvg._mcCancelCalibration?.();
          calLayer.innerHTML = calMarkup;
          this._lastCalibration = calMarkup;
        }
      }
      if (!walkAlreadyTargetingSameRoom && (this._lastLiveKey !== liveKey || shouldAnimateWalk)) {
        const coLayer = existingSvg.querySelector("#mc-indoor-copresent-layer");
        const roleHost = existingSvg.querySelector("#mc-indoor-role-actor-host");
        const userHost = existingSvg.querySelector("#mc-indoor-user-actor-host");
        const existingRoleEl = roleHost?.querySelector?.("#mc-indoor-role-avatar");
        const existingUserEl = userHost?.querySelector?.("#mc-indoor-user-avatar");
        const existingCoLine = coLayer?.querySelector?.("#mc-indoor-copresent-line");
        const canTransformInPlace = Boolean(
          this._lastLiveVisualKey === liveVisualKey &&
          (!roleOnThisFloor || calibrating || existingRoleEl) &&
          (!coPresent || !roleOnThisFloor || calibrating || state.scope === "group" || existingUserEl)
        );
        if (canTransformInPlace) {
          if (existingRoleEl) {
            const tx = `translate(${startPos.x.toFixed(1)}, ${startPos.y.toFixed(1)})`;
            existingRoleEl.setAttribute?.("transform", tx);
            if (existingRoleEl.style?.transform) existingRoleEl.style.transform = "";
            existingRoleEl.setAttribute?.("data-role-room", roleRoom?.room_id || "");
          }
          if (existingUserEl) {
            existingUserEl.setAttribute?.("transform", `translate(${userAnchor.x.toFixed(1)}, ${userAnchor.y.toFixed(1)})`);
          }
          if (existingCoLine) {
            existingCoLine.setAttribute?.("x1", startPos.x.toFixed(1));
            existingCoLine.setAttribute?.("y1", startPos.y.toFixed(1));
            existingCoLine.setAttribute?.("x2", userAnchor.x.toFixed(1));
            existingCoLine.setAttribute?.("y2", userAnchor.y.toFixed(1));
          }
        } else {
          const live = buildLiveActorsMarkup(liveCtx);
          if (coLayer) coLayer.innerHTML = live.coLineHtml;
          if (roleHost) roleHost.innerHTML = live.roleAvatarHtml;
          if (userHost) userHost.innerHTML = live.userAvatarHtml;
          this._lastLiveVisualKey = liveVisualKey;
        }
        this._lastLiveKey = liveKey;
      }
    }

    this._renderPeripheralSlots({
      serverSpace, space, state, snap, vb, floors, activeFloor, rooms, inspectedRoom, roleRoom,
      roleFloorId, roleOnThisFloor, isCompanionInThisSpace, isCommuting, isSameAsRole, coPresent,
      roleName, backdropMode, usingImageBackdrop, calibrating, studioOpen, arrangeMode, isDraftDirty, generating, selFurn, lite, reducedMotion,
    });

    attachIndoorUserAvatarFallback(this.getSvgElement());

    if (shouldAnimateWalk && !wanderBlocked) {
      this._cancelIdleWander();
      this._activeWalkDestRoomId = roleRoom?.room_id || null;
      this._animateWalk(walkPathPts, {
        speedPxPerSec: 90,
        onArrive: () => {
          this._activeWalkDestRoomId = null;
          this._scheduleIdleWander(roleRoom, targetRolePos, rooms, state);
        },
      });
    } else if (roleOnThisFloor && !arrangeMode && !calibrating && !lite && !prefersReducedMotion() && !this._walkRaf && !wanderBlocked) {
      this._scheduleIdleWander(roleRoom, this._lastRolePos || targetRolePos, rooms, state);
    } else if (arrangeMode || calibrating || lite || !roleOnThisFloor || wanderBlocked) {
      this._cancelIdleWander();
      this._clearActivityBubble();
    }
  }

  _renderPeripheralSlots(ctx) {
    const {
      serverSpace, space, state, snap, vb, floors, activeFloor, rooms, inspectedRoom, roleRoom,
      roleFloorId, roleOnThisFloor, isCompanionInThisSpace, isCommuting, isSameAsRole, coPresent,
      roleName, backdropMode, usingImageBackdrop, calibrating, studioOpen, arrangeMode, isDraftDirty, generating, selFurn, lite, reducedMotion,
    } = ctx;
    this._lastRenderCtx = { serverSpace, space, vb, rooms, inspectedRoom, roleRoom, coPresent, calibrating, usingImageBackdrop, arrangeMode };

    const spaces = state.indoor_spaces || [];
    const companionSpace = !isCommuting
      ? spaces.find((sp) => sp.companion_present || (snap.indoor_space_id && sp.space_id === snap.indoor_space_id)) || null
      : null;

    const emptyBackdropPrompt =
      backdropMode !== "vector" && !usingImageBackdrop
        ? `<div class="mc-calibrate-banner" style="background:var(--mc-accent-quiet);border-color:var(--mc-accent);color:var(--mc-accent-ink);">
             <span>${backdropMode === "ai_art" ? "尚未为这套户型生成 AI 精绘底图（当前暂以矢量手绘呈现）" : "尚未上传自定义底图，可直接上传本地平面图或精绘插画"}</span>
             <div style="display:flex;gap:6px;">
               ${backdropMode === "ai_art" ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-indoor-quick-gen" ${generating ? "disabled" : ""}>${generating ? "绘制中…" : "立即绘制精绘底图"}</button>` : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-indoor-quick-upload">上传本地底图</button>`}
             </div>
           </div>`
        : "";

    const unoccupiedBannerHtml = isCompanionInThisSpace ? "" : renderUnoccupiedSpaceBanner({ space, snap, roleName, companionSpace, isCommuting });
    const calibrateBanner = calibrating
      ? `<div class="mc-calibrate-banner">
           <span>微调房间位置中：直接拖动任意房间圆点对齐底图位置，调完后点击「保存修改」</span>
           <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-calibrate-done">退出锚点模式</button>
         </div>`
      : "";

    const draftBarHtml = isDraftDirty || this.draft.redoStack.length
      ? `<div class="mc-draft-bar" id="mc-indoor-draft-bar">
           <span class="mc-draft-bar-status"><span class="mc-draft-bar-dot" aria-hidden="true"></span><span>${this.draft.conflict ? "其他窗口已更新，草稿保留中" : this.draft.pending ? "正在保存…" : this.draft.changeCount + " 处未保存改动"}</span></span>
           <div class="mc-draft-bar-actions">
             <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-draft-undo" ${this.draft.undoStack.length && !this.draft.pending ? "" : "disabled"}>↩ 撤销</button>
             <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-draft-redo" ${this.draft.redoStack.length && !this.draft.pending ? "" : "disabled"}>↪ 重做</button>
             <button type="button" class="mc-btn mc-btn-sm" id="btn-indoor-draft-cancel" ${this.draft.pending ? "disabled" : ""}>放弃草稿</button>
             <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-indoor-draft-save" ${!isDraftDirty || this.draft.pending || this.draft.conflict ? "disabled" : ""}>保存修改</button>
           </div>
         </div>`
      : "";

    const bannersSlot = this.container.querySelector("#mc-indoor-banners-slot");
    const nextBannersHtml = `${emptyBackdropPrompt}${unoccupiedBannerHtml}${calibrateBanner}${draftBarHtml}`;
    const bannersChanged = Boolean(bannersSlot && this._lastBannersHtml !== nextBannersHtml);
    if (bannersChanged) {
      bannersSlot.innerHTML = nextBannersHtml;
      this._lastBannersHtml = nextBannersHtml;
    }

    let selectedFurnItem = null;
    if (arrangeMode && selFurn && !usingImageBackdrop && !calibrating) {
      const fRoom = rooms.find((r) => r.room_id === selFurn.roomId);
      if (fRoom?.furniture?.[selFurn.index]) selectedFurnItem = { room: fRoom, item: fRoom.furniture[selFurn.index], index: selFurn.index };
    }
    const curVar = selectedFurnItem
      ? FURNITURE_VARIANTS.find((v) => v.id === String(selectedFurnItem.item.variant || "classic").toLowerCase()) || FURNITURE_VARIANTS[0]
      : null;

    const furnToolbarHtml = selectedFurnItem
      ? `<div class="mc-furn-mini-toolbar" id="mc-furn-mini-toolbar" role="toolbar" aria-label="家具快捷操作" style="left:${clamp(((Number(selectedFurnItem.item.x || 0) + Number(selectedFurnItem.item.w || 40) * 0.5) / vb.w) * 100, 16, 84).toFixed(1)}%;top:${clamp((Number(selectedFurnItem.item.y || 0) / vb.h) * 100 - 2, 14, 90).toFixed(1)}%;">
           <span class="mc-furn-mini-name">${esc(selectedFurnItem.item.label || selectedFurnItem.item.type)}</span>
           <button type="button" class="mc-furn-mini-btn" id="btn-furn-toolbar-rotate" title="顺时针旋转 90°">↻ 旋转 90°</button>
           <button type="button" class="mc-furn-mini-btn" id="btn-furn-toolbar-variant" title="切换材质款式">✦ ${esc(curVar?.label || "换款式")}</button>
           <button type="button" class="mc-furn-mini-btn is-danger" id="btn-furn-toolbar-remove" title="移除此家具">移除</button>
         </div>`
      : "";

    let livingPopoverHtml = "";
    let livingPopoverCtx = null;
    if (this._furnPopover && !arrangeMode && !calibrating && !usingImageBackdrop && !selectedFurnItem) {
      const current = locateItem(this._furnPopover, rooms, space);
      if (current) {
        const { item: pItem, room: pRoom } = current;
        const meta = getFurnitureInteractionMeta(pItem, pRoom, memoriesAt(state, space), {
          canon: state?.world?.world_canon, rooms: floors.flatMap(floor => floor.rooms), space, snap,
        });
        livingPopoverCtx = { ...current, meta };
        livingPopoverHtml = renderFurniturePopoverHtml({
          meta,
          item: pItem,
          vb,
          isRoleInRoom: Boolean(roleRoom && roleRoom.room_id === pRoom.room_id),
          roleName,
          canPinNote: state.scope !== "group",
        });
      }
    }

    const overlaysSlot = this.container.querySelector("#mc-indoor-overlays-slot");
    const toolbarChanged = this._popoverCtrl.syncOverlaysSlot({
      overlaysSlot,
      furnToolbarHtml,
      livingPopoverHtml,
      livingPopoverCtx,
      space,
      vb,
      isRoleInRoom: Boolean(livingPopoverCtx && roleRoom && roleRoom.room_id === livingPopoverCtx.room.room_id),
      roleName,
      canPinNote: state.scope !== "group",
      lite: Boolean(lite),
      reducedMotion: Boolean(reducedMotion),
    });

    const pillSlot = this.container.querySelector("#mc-arrange-pill-slot");
    const nextPillHtml =
      studioOpen && !calibrating && !usingImageBackdrop
        ? `
          <div class="mc-arrange-floating-pill" id="mc-arrange-pill" role="toolbar" aria-label="布置小家快捷栏">
            <span class="mc-arrange-pill-room">${renderInlineSvgIcon(inspectedRoom?.kind || "home", 13)} ${esc(inspectedRoom?.name || "当前房间")}</span>
            <div class="mc-arrange-pill-chips">${(inspectedRoom ? getRecommendedFurnitureForRoom(inspectedRoom) : []).map((rec, idx) => `<button type="button" class="mc-arrange-chip" draggable="true" data-pill-add-rec="${idx}" title="点击或拖入平面图放置${esc(rec.label)}">＋ ${esc(rec.label)}</button>`).join("")}</div>
            <div class="mc-arrange-pill-actions">
              <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" id="btn-arrange-smart-snap">${renderInlineSvgIcon("snap", 12)} 贴墙整理</button>
              <button type="button" class="mc-btn mc-btn-xs ${this._drawerExpanded ? "mc-btn-primary" : "mc-btn-quiet"}" id="btn-arrange-drawer-toggle">${this._drawerExpanded ? "收起工坊" : "全部软装与地板"}</button>
            </div>
          </div>`
        : "";
    const pillChanged = Boolean(pillSlot && this._lastPillHtml !== nextPillHtml);
    if (pillChanged) {
      pillSlot.innerHTML = nextPillHtml;
      this._lastPillHtml = nextPillHtml;
    }

    const furnSummary = (inspectedRoom?.furniture || []).map((f) => f.label).filter(Boolean).slice(0, 4).join("、");
    const footerSlot = this.container.querySelector("#mc-indoor-footer-slot");
    const nextFooterHtml = `
        <div class="mc-indoor-ambient">
          <div class="mc-indoor-room-headline">
            <strong>${esc(inspectedRoom?.name || activeFloor?.label || "")}</strong>
            <span class="mc-badge ${isSameAsRole ? "mc-badge-ok" : isCompanionInThisSpace ? "mc-badge-accent" : ""}">
              ${!isCompanionInThisSpace ? "空置房间 · 无人在此" : isSameAsRole ? `${esc(roleName)}正在这里` : roleOnThisFloor ? "查看房间中" : `${esc(roleName)}在 ${esc(shortFloorTabLabel(floors.find((f) => f.floor_id === roleFloorId)))}`}
            </span>
          </div>
          <div class="mc-indoor-room-desc" id="mc-indoor-room-details">
            ${esc(inspectedRoom?.ambient_text || (isCompanionInThisSpace ? snap.status_line : "这间房此刻安静空置着，你可以先调整软装或改造户型。") || "")}${furnSummary ? `（内有：${esc(furnSummary)}）` : ""}
          </div>
        </div>
        <div class="mc-action-row" style="margin-top:0;flex-shrink:0;">
          ${inspectedRoom && !isSameAsRole ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-indoor-invite-room"${
            serverSpace.rooms?.some(room => room.room_id === inspectedRoom.room_id)
              ? ">邀伙伴来这间房" : " disabled>请先保存这间房"
          }</button>` : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-indoor-join">${coPresent ? "回到旁观" : "过去陪伴"}</button>`}
          <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="btn-indoor-goto-scene">此刻场景</button>
        </div>`;
    const footerChanged = Boolean(footerSlot && this._lastFooterHtml !== nextFooterHtml);
    if (footerChanged) {
      footerSlot.innerHTML = nextFooterHtml;
      this._lastFooterHtml = nextFooterHtml;
    }

    const drawerEl = this.container.querySelector("#mc-indoor-studio-drawer");
    if (drawerEl) {
      drawerEl.hidden = !(studioOpen && this._drawerExpanded);
      const draft = this.draft;
      const key = JSON.stringify([this._draftKey, draft.draftRevision, draft.activeStudioTab, inspectedRoom?.room_id,
        activeFloor?.floor_id, draft.preview?.id, !!draft.previewBusy, draft.conflict]);
      if (studioOpen && this._drawerExpanded && (drawerEl !== this._drawer || this._lastDrawerKey !== key)) {
        this._drawer = drawerEl;
        this._lastDrawerKey = key;
        renderIndoorStudioPanel(
          drawerEl,
          { ...state, activeIndoorSpaceId: space.space_id, inspectedRoomId: inspectedRoom?.room_id },
          {
            ...buildIndoorStudioCallbacks(this, serverSpace, space),
            onCloseDrawer: () => {
              this._drawerExpanded = false;
              this.render(this.state);
            },
          }
        );
      }
    }

    this._bindDomHandlers(serverSpace, space, vb, rooms, inspectedRoom, roleRoom, coPresent, calibrating, usingImageBackdrop, arrangeMode, {
      bannersChanged,
      pillChanged,
      footerChanged,
      toolbarChanged,
    });
  }

  _bindDomHandlers(serverSpace, space, vb, rooms, inspectedRoom, roleRoom, coPresent, calibrating, usingImageBackdrop, arrangeMode, slotChanges = {}) {
    const { bannersChanged = true, pillChanged = true, footerChanged = true, toolbarChanged = true } = slotChanges;
    const ctxOf = () => this._lastRenderCtx || { serverSpace, space, vb, rooms, inspectedRoom, roleRoom, coPresent, calibrating, usingImageBackdrop, arrangeMode };

    if (!calibrating) {
      this.container.querySelectorAll("[data-room-id]").forEach((el) => {
        if (el._mcRoomClickBound) return;
        el._mcRoomClickBound = true;
        const handler = (ev) => {
          if (ev?.target?.closest?.("[data-furn-room]")) return;
          if (this.draft.selectedFurniture) this.draft.clearSelection();
          if (this._furnPopover) this._popoverCtrl.close({ animated: true });
          this.callbacks.onInspectRoom?.(el.getAttribute("data-room-id"), space);
        };
        el.addEventListener("click", handler);
        el.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); handler(ev); } });
      });
      if (!usingImageBackdrop) {
        bindIndoorFurnitureInteractions({
          svg: this.getSvgElement(), vb, rooms, inspectedRoom, serverSpace, draft: this.draft,
          studioOpen: Boolean(this.state?.indoorStudioOpen), arrangeMode,
          onFurnitureInteract: (room, item, index) => {
            const opening = !(this._furnPopover && this._furnPopover.roomId === room.room_id && this._furnPopover.index === index);
            this._furnPopover = opening ? openItem(this, room, index) : null;
            this.render(this.state);
            if (opening) this.callbacks.onInspectFurniture?.(space, room, item);
          },
          onRerender: () => this.render(this.state),
        });
      }
    } else {
      bindIndoorCalibrationDrag({ svg: this.getSvgElement(), vb, serverSpace, draft: this.draft, onRerender: () => this.render(this.state) });
    }

    if (pillChanged) {
      const recItems = inspectedRoom ? getRecommendedFurnitureForRoom(inspectedRoom) : [];
      this.container.querySelectorAll("[data-pill-add-rec]").forEach((btn) => {
        const preset = recItems[Number(btn.getAttribute("data-pill-add-rec"))];
        if (!preset) return;
        btn.addEventListener("click", () => { const c = ctxOf(); if (c.inspectedRoom && this.draft.stageAddFurniture(c.serverSpace, c.inspectedRoom.room_id, preset)) this.render(this.state); });
        btn.addEventListener("dragstart", (ev) => { ev.dataTransfer?.setData("application/x-mc-furniture", JSON.stringify(preset)); ev.dataTransfer?.setData("text/plain", preset.type); });
      });
      this.container.querySelector("#btn-arrange-smart-snap")?.addEventListener("click", () => {
        const c = ctxOf();
        if (c.inspectedRoom && this.draft.stageUpdateRoomFurniture(c.serverSpace, c.inspectedRoom.room_id, smartWallSnapFurniture(c.inspectedRoom))) this.render(this.state);
      });
      this.container.querySelector("#btn-arrange-drawer-toggle")?.addEventListener("click", () => { this._drawerExpanded = !this._drawerExpanded; this.render(this.state); });
    }

    if (bannersChanged) {
      for (const action of ["undo", "redo"]) {
        this.container.querySelector("#btn-indoor-draft-" + action)?.addEventListener("click", () => {
          if (!this.draft[action]()) return;
          const view = this.draft.view;
          if (view) this.callbacks.onSwitchFloor?.(view.floor, view.room);
          this.render(this.state);
        });
      }
      this.container.querySelector("#btn-indoor-draft-cancel")?.addEventListener("click", () => {
        this.draft.cancel();
        if (ctxOf().calibrating) this.callbacks.onToggleCalibrate?.("indoor", false);
        this.render(this.state);
      });
      this.container.querySelector("#btn-indoor-draft-save")?.addEventListener("click", () => saveCurrentDraft(this));
      this.container.querySelector("#btn-indoor-goto-companion-space")?.addEventListener("click", (ev) => this.callbacks.onGotoCompanionSpace?.(ev.currentTarget?.getAttribute("data-target-space") || ""));
      this.container.querySelectorAll("[data-ensure-place-indoor]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const pid = btn.getAttribute("data-ensure-place-indoor");
          if (!pid) return;
          btn.disabled = true;
          try { await ensureAndSwitchToPlaceIndoor(pid, { apiClient, store }); } finally { btn.disabled = false; }
        });
      });
      this.container.querySelector("#btn-indoor-quick-gen")?.addEventListener("click", () => this.callbacks.onOpenArtStudio?.("indoor", ctxOf().space, { autoGenerate: true }));
      this.container.querySelector("#btn-indoor-quick-upload")?.addEventListener("click", () => document.getElementById("input-indoor-backdrop-file")?.click());
      this.container.querySelector("#btn-indoor-calibrate-done")?.addEventListener("click", () => this.callbacks.onToggleCalibrate?.("indoor", false));
    }

    if (toolbarChanged) {
      this.container.querySelector("#btn-furn-toolbar-rotate")?.addEventListener("click", (ev) => { ev.stopPropagation(); const sel = this.draft.selectedFurniture; if (sel && this.draft.stageRotateFurniture(ctxOf().serverSpace, sel.roomId, sel.index)) this.render(this.state); });
      this.container.querySelector("#btn-furn-toolbar-variant")?.addEventListener("click", (ev) => { ev.stopPropagation(); const sel = this.draft.selectedFurniture; if (sel && this.draft.stageCycleFurnitureVariant(ctxOf().serverSpace, sel.roomId, sel.index)) this.render(this.state); });
      this.container.querySelector("#btn-furn-toolbar-remove")?.addEventListener("click", (ev) => { ev.stopPropagation(); const sel = this.draft.selectedFurniture; if (sel && this.draft.stageRemoveFurniture(ctxOf().serverSpace, sel.roomId, sel.index)) this.render(this.state); });
    }

    if (footerChanged) {
      this.container.querySelector("#btn-indoor-invite-room")?.addEventListener("click", () => { const c = ctxOf(); this.callbacks.onInviteToRoom?.(c.inspectedRoom?.room_id, c.space); });
      this.container.querySelector("#btn-indoor-join")?.addEventListener("click", () => { const c = ctxOf(); this.callbacks.onRoomAction?.(c.coPresent ? "observe" : "join", c.roleRoom?.room_id, c.space); });
      this.container.querySelector("#btn-indoor-goto-scene")?.addEventListener("click", () => this.callbacks.onOpenScene?.());
    }
  }

  _clearActivityBubble() {
    const host = this.getSvgElement()?.querySelector("#mc-indoor-activity-bubble-host");
    if (host) host.innerHTML = "";
  }

  _showActivityBubble(pos, text) {
    const host = this.getSvgElement()?.querySelector("#mc-indoor-activity-bubble-host");
    if (!host || !pos || !text) return;
    const vb = parseViewBox(this.state ? this._resolveSpace(this.state)?.viewbox : null);
    host.innerHTML = renderActivityBubbleSvg(pos, text, vb.w);
    if (this._bubbleTimer) clearTimeout(this._bubbleTimer);
    this._bubbleTimer = setTimeout(() => { this._clearActivityBubble(); this._bubbleTimer = null; }, 4600);
  }

  _scheduleIdleWander(roleRoom, curPos, _rooms, state) {
    if (typeof window === "undefined" || !roleRoom || this._idleTimer || this._walkRaf) return;
    if (state?.config?.lite_performance_mode || prefersReducedMotion()) return;
    if (isWanderBlockedState(state?.scene_snapshot, state)) return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    const furnList = Array.isArray(roleRoom.furniture) ? roleRoom.furniture : [];
    if (!furnList.length) return;

    const delayMs = 8200 + Math.floor(Math.random() * 4800);
    this._idleTimer = setTimeout(() => {
      this._idleTimer = null;
      if (!this.state || this.state.activeView !== "indoor" || this.state.indoorStudioOpen || this.state.indoorCalibrateMode || this.draft.isDirty()) return;
      if (this.state.config?.lite_performance_mode || prefersReducedMotion() || this._walkRaf) return;
      if (isWanderBlockedState(this.state?.scene_snapshot, this.state)) {
        this._clearActivityBubble();
        return;
      }
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;

      const idx = (this._idleTargetIdx + 1 + Math.floor(Math.random() * Math.max(1, furnList.length - 1))) % furnList.length;
      this._idleTargetIdx = idx;
      const item = furnList[idx];
      if (!item) return;
      const fromPt = this._lastRolePos || curPos || roomAnchorOf(roleRoom);
      const toPt = computeIdleSpotNearFurniture(roleRoom, item);
      const activeSpace = this._resolveSpace(this.state);
      const phraseCtx = {
        canon: this.state?.world?.world_canon,
        space: activeSpace,
        snap: this.state?.scene_snapshot,
      };
      const meta = getFurnitureInteractionMeta(item, roleRoom, [], phraseCtx);
      const bubbleText = buildIdleActivityPhrase(item, meta, phraseCtx);
      if (Math.hypot(toPt.x - fromPt.x, toPt.y - fromPt.y) < 14) {
        this._showActivityBubble(fromPt, bubbleText);
        this._scheduleIdleWander(roleRoom, fromPt, _rooms, this.state);
        return;
      }
      this._animateWalk([fromPt, toPt], {
        speedPxPerSec: 58,
        onArrive: () => {
          this._lastRolePos = { ...toPt };
          if (!isWanderBlockedState(this.state?.scene_snapshot, this.state)) {
            this._showActivityBubble(toPt, bubbleText);
            this._scheduleIdleWander(roleRoom, toPt, _rooms, this.state);
          }
        },
      });
    }, delayMs);
  }

  _animateWalk(pathPts, opts = {}) {
    this._cancelWalk();
    this._clearActivityBubble();
    runCompanionWalkAnimation(this, pathPts, opts);
  }

  _resolveSpace(state) {
    const spaces = state.indoor_spaces || [];
    if (!spaces.length) return null;
    if (state.activeIndoorSpaceId) {
      const match = spaces.find((s) => s.space_id === state.activeIndoorSpaceId);
      if (match) return match;
    }
    const snapSpace = state.scene_snapshot?.indoor_space_id;
    if (snapSpace) {
      const match = spaces.find((s) => s.space_id === snapSpace);
      if (match) return match;
    }
    return spaces[0];
  }
}
