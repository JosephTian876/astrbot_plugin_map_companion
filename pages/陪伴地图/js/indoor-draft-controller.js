/**
 * 陪伴地图 v2.3 · 室内软装与房间锚点「草稿预览 → 显式保存」控制器
 * ----------------------------------------------------------------------------
 * - 拖拽家具 / 旋转 / 增删 / 更换地板 / 微调房间锚点均在本地草稿实时预览，
 *   绝不在松手时静默覆盖持久化数据或连发重复 Toast。
 * - 支持自动贴墙吸附（wall-snap）与门扇扫掠避让区安全约束（door-clearance）。
 * - 统一提供：撤销（Undo）、恢复默认（Reset）、取消（Cancel）、保存修改（Save Draft）。
 */

import {
  addRecommendedFurnitureToRoom,
  getDoorClearanceRects,
  pieceFits,
  rectsOverlap,
  rotateFurniturePiece,
} from "./indoor-studio-editor.js";

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

import { IndoorDraftSession, cloneLayout as deepClone } from "./indoor-draft-session.js";
import { availableRoom, layoutBounds, nextFloor, overlapsRoom, redirectDoor, relocateRoom } from "./indoor-geometry.js";
import { screenPoint } from "./svg-coordinates.js";

export const parseSpaceViewBoxBounds = layoutBounds;

const VARIANT_CYCLE = ["classic", "linen", "walnut", "botanical"];

function findRoomInSpace(space, roomId) {
  if (!space || !roomId) return null;
  if (Array.isArray(space.floors)) {
    for (const fl of space.floors) {
      if (!Array.isArray(fl?.rooms)) continue;
      const found = fl.rooms.find((r) => r.room_id === roomId);
      if (found) return found;
    }
  }
  if (Array.isArray(space.rooms)) {
    return space.rooms.find((r) => r.room_id === roomId) || null;
  }
  return null;
}

function syncFlatRoomsFromFloors(space) {
  if (!space) return;
  if (Array.isArray(space.floors) && space.floors.length) {
    space.rooms = space.floors.flatMap((fl) => (Array.isArray(fl.rooms) ? fl.rooms : []));
  }
}

/**
 * 将拖拽中的家具坐标严格限制在所属房间内，并在贴近四面内墙时自动磁吸，
 * 同时对非地毯类家具避开虚线门扇扫掠避让区。
 */
export function clampFurniturePositionInRoom(item, room, targetX, targetY, { wallSnapPx = 10, pad = 8 } = {}) {
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 200));
  const rh = Math.max(60, Number(room?.h || 160));
  const w = Math.min(rw - pad * 2, Math.max(12, Number(item?.w || 40)));
  const h = Math.min(rh - pad * 2, Math.max(12, Number(item?.h || 32)));

  const minX = rx + pad;
  const maxX = Math.max(minX, rx + rw - pad - w);
  const minY = ry + pad;
  const maxY = Math.max(minY, ry + rh - pad - h);

  let nx = clamp(Number(targetX), minX, maxX);
  let ny = clamp(Number(targetY), minY, maxY);

  // 自动磁吸贴墙（距离内墙 <= wallSnapPx）
  if (Math.abs(nx - minX) <= wallSnapPx) nx = minX;
  else if (Math.abs(nx - maxX) <= wallSnapPx) nx = maxX;
  if (Math.abs(ny - minY) <= wallSnapPx) ny = minY;
  else if (Math.abs(ny - maxY) <= wallSnapPx) ny = maxY;

  const isRug = String(item?.type || "").trim().toLowerCase() === "rug";
  if (!isRug) {
    const doorRects = getDoorClearanceRects(room, 4);
    for (const dr of doorRects) {
      const box = { x: nx, y: ny, w, h };
      if (!rectsOverlap(box, dr)) continue;
      // 沿最小位移方向滑出门扇扫掠避让区
      const pushes = [
        { x: dr.x - w - 1, y: ny },
        { x: dr.x + dr.w + 1, y: ny },
        { x: nx, y: dr.y - h - 1 },
        { x: nx, y: dr.y + dr.h + 1 },
      ].filter((p) => p.x >= minX - 0.5 && p.x <= maxX + 0.5 && p.y >= minY - 0.5 && p.y <= maxY + 0.5);
      if (pushes.length) {
        pushes.sort((a, b) => Math.hypot(a.x - nx, a.y - ny) - Math.hypot(b.x - nx, b.y - ny));
        const valid = pushes.find((p) => doorRects.every((d2) => !rectsOverlap({ x: p.x, y: p.y, w, h }, d2)));
        const chosen = valid || pushes[0];
        nx = clamp(chosen.x, minX, maxX);
        ny = clamp(chosen.y, minY, maxY);
      }
    }
  }

  return {
    x: Number(nx.toFixed(1)),
    y: Number(ny.toFixed(1)),
    snappedWall: nx === minX || nx === maxX || ny === minY || ny === maxY,
  };
}

/**
 * Konva 风格边缘/中轴磁吸对齐辅助线计算：
 * 拖拽家具时自动探测同房间内壁、房间中轴与其他家具的左/中/右、上/中/下对齐点，
 * 返回吸附后坐标与实时辅助线数组（仅拖拽期间渲染）。
 */
export function computeMagneticSnapGuides(
  item,
  room,
  targetX,
  targetY,
  otherItems = [],
  { threshold = 6, pad = 8, wallSnapPx = 10 } = {}
) {
  const rx = Number(room?.x || 0);
  const ry = Number(room?.y || 0);
  const rw = Math.max(60, Number(room?.w || 200));
  const rh = Math.max(60, Number(room?.h || 160));
  const w = Math.min(rw - pad * 2, Math.max(12, Number(item?.w || 40)));
  const h = Math.min(rh - pad * 2, Math.max(12, Number(item?.h || 32)));

  const minX = rx + pad;
  const maxX = Math.max(minX, rx + rw - pad - w);
  const minY = ry + pad;
  const maxY = Math.max(minY, ry + rh - pad - h);

  let candX = clamp(Number(targetX), minX, maxX);
  let candY = clamp(Number(targetY), minY, maxY);

  // 收集 X / Y 磁吸对齐基准（房间内壁、房间中轴、其他家具边缘与中心）
  const vStops = [
    { pos: minX, kind: "wall" },
    { pos: rx + rw * 0.5, kind: "center" },
    { pos: rx + rw - pad, kind: "wall" },
  ];
  const hStops = [
    { pos: minY, kind: "wall" },
    { pos: ry + rh * 0.5, kind: "center" },
    { pos: ry + rh - pad, kind: "wall" },
  ];

  for (const other of otherItems || []) {
    if (!other) continue;
    const ox = Number(other.x || 0);
    const oy = Number(other.y || 0);
    const ow = Math.max(10, Number(other.w || 36));
    const oh = Math.max(10, Number(other.h || 28));
    vStops.push(
      { pos: ox, kind: "edge" },
      { pos: ox + ow * 0.5, kind: "center" },
      { pos: ox + ow, kind: "edge" }
    );
    hStops.push(
      { pos: oy, kind: "edge" },
      { pos: oy + oh * 0.5, kind: "center" },
      { pos: oy + oh, kind: "edge" }
    );
  }

  let bestV = null;
  const xAnchors = [
    { offset: 0, edge: "start" },
    { offset: w * 0.5, edge: "center" },
    { offset: w, edge: "end" },
  ];
  for (const stop of vStops) {
    for (const anc of xAnchors) {
      const dist = Math.abs(candX + anc.offset - stop.pos);
      const tol = stop.kind === "wall" ? wallSnapPx : threshold;
      if (dist <= tol && (!bestV || dist < bestV.dist)) {
        bestV = { dist, stop, snappedVal: stop.pos - anc.offset };
      }
    }
  }
  if (bestV) {
    candX = clamp(bestV.snappedVal, minX, maxX);
  }

  let bestH = null;
  const yAnchors = [
    { offset: 0, edge: "start" },
    { offset: h * 0.5, edge: "center" },
    { offset: h, edge: "end" },
  ];
  for (const stop of hStops) {
    for (const anc of yAnchors) {
      const dist = Math.abs(candY + anc.offset - stop.pos);
      const tol = stop.kind === "wall" ? wallSnapPx : threshold;
      if (dist <= tol && (!bestH || dist < bestH.dist)) {
        bestH = { dist, stop, snappedVal: stop.pos - anc.offset };
      }
    }
  }
  if (bestH) {
    candY = clamp(bestH.snappedVal, minY, maxY);
  }

  // 仍需满足房间内壁与门扇避让区安全约束
  const safe = clampFurniturePositionInRoom(item, room, candX, candY, { wallSnapPx: 0, pad });
  const guides = [];
  if (bestV && Math.abs(safe.x - candX) < 1.5) {
    guides.push({
      orientation: "v",
      pos: Number(bestV.stop.pos.toFixed(1)),
      start: Number((ry + 4).toFixed(1)),
      end: Number((ry + rh - 4).toFixed(1)),
      kind: bestV.stop.kind,
    });
  }
  if (bestH && Math.abs(safe.y - candY) < 1.5) {
    guides.push({
      orientation: "h",
      pos: Number(bestH.stop.pos.toFixed(1)),
      start: Number((rx + 4).toFixed(1)),
      end: Number((rx + rw - 4).toFixed(1)),
      kind: bestH.stop.kind,
    });
  }
  return { x: safe.x, y: safe.y, guides };
}

export class IndoorDraftManager extends IndoorDraftSession {
  selectFurniture(roomId, index) {
    if (!roomId || !Number.isInteger(index) || index < 0) {
      this.selectedFurniture = null;
      return;
    }
    this.selectedFurniture = { roomId, index };
  }

  clearSelection() {
    this.selectedFurniture = null;
  }

  stageMoveFurniture(serverSpace, roomId, index, targetX, targetY) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !Array.isArray(room.furniture) || !room.furniture[index]) {
      this._discardMutation();
      return null;
    }
    const item = room.furniture[index];
    const clamped = clampFurniturePositionInRoom(item, room, targetX, targetY);
    if (Math.abs(clamped.x - Number(item.x || 0)) < 0.2 && Math.abs(clamped.y - Number(item.y || 0)) < 0.2) {
      this._discardMutation();
      return item;
    }
    const replacement = { ...item, x: clamped.x, y: clamped.y };
    if (!pieceFits(replacement, room, item)) return this._discardMutation("这里挡住了门或其他家具，请换个位置。");
    room.furniture[index] = replacement;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    this.selectedFurniture = { roomId, index };
    return room.furniture[index];
  }

  stageRotateFurniture(serverSpace, roomId, index) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !Array.isArray(room.furniture) || !room.furniture[index]) {
      this._discardMutation();
      return null;
    }
    const rotated = rotateFurniturePiece(room.furniture[index], room);
    if (!rotated) return this._discardMutation("没有足够空间旋转，请先移开周围的家具。");
    room.furniture[index] = rotated;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    this.selectedFurniture = { roomId, index };
    return room.furniture[index];
  }

  stageCycleFurnitureVariant(serverSpace, roomId, index) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !Array.isArray(room.furniture) || !room.furniture[index]) {
      this._discardMutation();
      return null;
    }
    const item = room.furniture[index];
    const cur = String(item.variant || "classic").toLowerCase();
    const curIdx = VARIANT_CYCLE.indexOf(cur);
    const nextVariant = VARIANT_CYCLE[(curIdx + 1) % VARIANT_CYCLE.length];
    room.furniture[index] = { ...item, variant: nextVariant };
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    this.selectedFurniture = { roomId, index };
    return room.furniture[index];
  }

  stageRemoveFurniture(serverSpace, roomId, index) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !Array.isArray(room.furniture) || !room.furniture[index]) {
      this._discardMutation();
      return false;
    }
    room.furniture.splice(index, 1);
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    this.selectedFurniture = null;
    return true;
  }

  stageAddFurniture(serverSpace, roomId, preset, dropPt = null) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !preset) {
      this._discardMutation();
      return null;
    }
    const existing = Array.isArray(room.furniture) ? room.furniture : [];
    if (existing.length >= 40) return this._discardMutation("每个房间最多可放 40 件家具。");
    let nextFurn;
    let selectedIndex;
    if (dropPt && Number.isFinite(dropPt.x) && Number.isFinite(dropPt.y)) {
      const rw = Math.max(60, Number(room.w || 200));
      const rh = Math.max(60, Number(room.h || 160));
      const w = Math.min(rw - 20, Math.max(18, Number(preset.w || 48)));
      const h = Math.min(rh - 20, Math.max(18, Number(preset.h || 36)));
      const clamped = clampFurniturePositionInRoom(
        { type: preset.type, w, h },
        room,
        dropPt.x - w * 0.5,
        dropPt.y - h * 0.5
      );
      const item = {
        type: preset.type,
        label: preset.label,
        x: clamped.x,
        y: clamped.y,
        w: Number(w.toFixed(1)),
        h: Number(h.toFixed(1)),
        rotation: 0,
      };
      if (!pieceFits(item, room)) return this._discardMutation("这里没有合适的空位，请换个位置。");
      if (preset.type === "rug") {
        nextFurn = [item, ...existing];
        selectedIndex = 0;
      } else {
        nextFurn = [...existing, item];
        selectedIndex = nextFurn.length - 1;
      }
    } else {
      nextFurn = addRecommendedFurnitureToRoom(room, preset);
      if (!nextFurn) return this._discardMutation("房间空间不足，请先调整已有家具。");
      selectedIndex = preset.type === "rug" ? 0 : nextFurn.length - 1;
    }
    room.furniture = nextFurn;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    this.selectedFurniture = { roomId, index: selectedIndex };
    return nextFurn[selectedIndex];
  }

  stageUpdateRoomFurniture(serverSpace, roomId, furnitureList) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !Array.isArray(furnitureList)) return this._discardMutation("无法安全摆放所有家具，保留原布局。");
    const selected = this.selectedFurniture;
    if (selected?.roomId === roomId) {
      const old = room.furniture[selected.index];
      const index = old?.item_id ? furnitureList.findIndex(item => item.item_id === old.item_id) : -1;
      this.selectedFurniture = index >= 0 ? { roomId, index } : null;
    }
    room.furniture = deepClone(furnitureList);
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageFlooring(serverSpace, roomId, flooringId) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room || !flooringId) {
      this._discardMutation();
      return false;
    }
    if (room.flooring === flooringId) {
      this._discardMutation();
      return false;
    }
    room.flooring = flooringId;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageAnchorMove(serverSpace, roomId, nx, ny) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room) {
      this._discardMutation();
      return false;
    }
    if (![nx, ny].every(n => Number.isFinite(n) && n >= 0 && n <= 1)) return this._discardMutation();
    const bounds = layoutBounds(draft);
    room.anchor = [Number(clamp(nx, 0.04, 0.96).toFixed(5)), Number(clamp(ny, 0.04, 0.96).toFixed(5))];
    room.role_anchor = { x: bounds.x + bounds.w * room.anchor[0], y: bounds.y + bounds.h * room.anchor[1] };
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageAddRoom(serverSpace, floorId, spec = {}) {
    const draft = this._ensureDraft(serverSpace);
    const floors = Array.isArray(draft.floors) && draft.floors.length ? draft.floors : [];
    let targetFloor = floors.find((f) => f.floor_id === floorId);
    if (floors.length && !targetFloor) return this._discardMutation("目标楼层已变化，请重新选择。");
    if (!targetFloor) {
      targetFloor = { floor_id: floorId || "F1", label: "1层", level: 1, rooms: [] };
      draft.floors = [targetFloor];
    }
    const existing = Array.isArray(targetFloor.rooms) ? targetFloor.rooms : [];
    const bounds = parseSpaceViewBoxBounds(draft);
    const placement = availableRoom(existing, bounds);
    if (!placement) return this._discardMutation("这层没有足够的空位。请先调整房间尺寸，或选择其他楼层。");
    const { x: rx, y: ry, w: rw, h: rh } = placement;
    const roomName = String(spec.name || "新建房间").trim().slice(0, 28) || "新建房间";
    const roomKind = String(spec.kind || "living").trim().toLowerCase() || "living";
    const roomFlooring = String(spec.flooring || "oak_plank").trim().toLowerCase() || "oak_plank";
    const roomId = `room_${Date.now().toString(36)}_${Math.floor(Math.random() * 999)}`;
    const newRoom = {
      room_id: roomId,
      name: roomName,
      kind: roomKind,
      floor_id: targetFloor.floor_id,
      flooring: roomFlooring,
      x: rx,
      y: ry,
      w: rw,
      h: rh,
      door: { x: rx + rw * 0.5, y: ry + rh, orientation: "bottom", radius: 26 },
      windows: [{ x: rx + rw * 0.2, y: ry, w: rw * 0.6, side: "top" }],
      furniture: [],
      ambient_text: `新布置好的${roomName}，可随时拖拽家具或更换地板材质。`,
      role_anchor: { x: rx + rw * 0.5, y: ry + rh * 0.54 },
      user_anchor: { x: rx + rw * 0.68, y: ry + rh * 0.62 },
    };
    targetFloor.rooms = [...existing, newRoom];
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return roomId;
  }

  stageRoomUpdate(serverSpace, roomId, patch = {}) {
    const draft = this._ensureDraft(serverSpace);
    const room = findRoomInSpace(draft, roomId);
    if (!room) {
      this._discardMutation();
      return false;
    }
    let changed = false;
    if (typeof patch.name === "string" && patch.name.trim() && patch.name.trim() !== room.name) {
      room.name = patch.name.trim().slice(0, 28);
      changed = true;
    }
    if (typeof patch.kind === "string" && patch.kind.trim() && patch.kind.trim() !== room.kind) {
      room.kind = patch.kind.trim().toLowerCase().slice(0, 24);
      changed = true;
    }
    if (typeof patch.ambient_text === "string" && patch.ambient_text !== room.ambient_text) {
      room.ambient_text = patch.ambient_text.trim().slice(0, 140);
      changed = true;
    }
    if (["x", "y", "w", "h"].some((k) => Number.isFinite(Number(patch[k])))) {
      const snap8 = (v) => Math.round(Number(v) / 8) * 8;
      const bounds = parseSpaceViewBoxBounds(draft);
      const maxRight = bounds.x + bounds.w - 24;
      const maxBottom = bounds.y + bounds.h - 32;
      const x = clamp(snap8(patch.x ?? room.x), bounds.x + 24, maxRight - 80);
      const y = clamp(snap8(patch.y ?? room.y), bounds.y + 40, maxBottom - 72);
      const w = clamp(snap8(patch.w ?? room.w), 80, maxRight - x);
      const h = clamp(snap8(patch.h ?? room.h), 72, maxBottom - y);
      if (x !== room.x || y !== room.y || w !== room.w || h !== room.h) {
        const others = draft.floors?.find(f => f.rooms?.includes(room))?.rooms || draft.rooms || [];
        if (overlapsRoom({ x, y, w, h, room_id: roomId }, others)) {
          return this._discardMutation("这里和其他房间重叠，请调整位置或尺寸。");
        }
        relocateRoom(room, { x, y, w, h }, bounds);
        changed = true;
      }
    }
    if (typeof patch.doorOrientation === "string" && ["top", "bottom", "left", "right"].includes(patch.doorOrientation)) {
      redirectDoor(room, patch.doorOrientation);
      changed = true;
    }
    if (!changed) {
      this._discardMutation();
      return false;
    }
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageDeleteRoom(serverSpace, roomId) {
    const draft = this._ensureDraft(serverSpace);
    const total = (draft.floors || []).reduce((acc, fl) => acc + (fl.rooms || []).length, 0);
    if (total <= 1) {
      this._discardMutation();
      return null;
    }
    let removed = false;
    for (const fl of draft.floors || []) {
      const before = (fl.rooms || []).length;
      fl.rooms = (fl.rooms || []).filter((r) => r.room_id !== roomId);
      if (fl.rooms.length < before) removed = true;
    }
    if (!removed) {
      this._discardMutation();
      return null;
    }
    if (this.selectedFurniture?.roomId === roomId) this.selectedFurniture = null;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return draft.rooms?.[0]?.room_id || null;
  }

  stageFloorAdd(serverSpace, { floorId, label, level, seedRoom = true } = {}) {
    const draft = this._ensureDraft(serverSpace);
    const floors = Array.isArray(draft.floors) ? draft.floors : [];
    const allocated = nextFloor(floors, label || "");
    const fid = String(floorId || allocated.floorId).trim().toUpperCase();
    const flLabel = String(label || allocated.label).trim();
    const flLevel = Number.isInteger(level) ? level : allocated.level;
    if (floors.some(f => f.floor_id === fid || f.label === flLabel || Number(f.level) === flLevel)) {
      return this._discardMutation("该楼层编号、序号或名称已存在，请重新选择。");
    }
    const vb = layoutBounds(draft);
    const starter = availableRoom([], vb);
    if (seedRoom && !starter) return this._discardMutation("画布不足以放置新房间，请先调整画布。");
    const { x = 0, y = 0, w: rwStarter = 0, h: rhStarter = 0 } = starter || {};
    const starterRooms = seedRoom
      ? [
          {
            room_id: `room_${Date.now().toString(36)}`,
            name: `${flLabel}起居区`,
            kind: "living",
            floor_id: fid,
            flooring: "oak_plank",
            x, y,
            w: rwStarter,
            h: rhStarter,
            door: { x: x + Math.round(rwStarter * 0.48), y: y + rhStarter, orientation: "bottom", radius: 22 },
            windows: [{ x: x + rwStarter * 0.22, y, w: rwStarter * 0.44, side: "top" }],
            furniture: [
              { type: "rug", label: "亚麻编织毯", x: x + rwStarter * 0.24, y: y + rhStarter * 0.32, w: rwStarter * 0.52, h: rhStarter * 0.34, rotation: 0 },
              { type: "sofa", label: "暖调布艺沙发", x: x + rwStarter * 0.18, y: y + rhStarter * 0.16, w: rwStarter * 0.64, h: rhStarter * 0.22, rotation: 0 },
            ],
            ambient_text: `全新扩建的${flLabel}空间，随时可以自由搭配地板材质与软装家具。`,
            role_anchor: { x: x + rwStarter * 0.45, y: y + rhStarter * 0.48 },
            user_anchor: { x: x + rwStarter * 0.58, y: y + rhStarter * 0.52 },
          },
        ]
      : [];
    draft.floors = [...floors, { floor_id: fid, label: flLabel, level: flLevel, rooms: starterRooms }];
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return fid;
  }

  stageFloorRename(serverSpace, floorId, newLabel) {
    const clean = String(newLabel || "").trim().slice(0, 32);
    if (!clean) return false;
    const draft = this._ensureDraft(serverSpace);
    const fl = (draft.floors || []).find((f) => f.floor_id === floorId);
    if (!fl || fl.label === clean) {
      this._discardMutation();
      return false;
    }
    fl.label = clean;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageFloorDelete(serverSpace, floorId) {
    const draft = this._ensureDraft(serverSpace);
    const floors = Array.isArray(draft.floors) ? draft.floors : [];
    if (floors.length <= 1) {
      this._discardMutation();
      return null;
    }
    const target = floors.find((f) => f.floor_id === floorId);
    if (!target) {
      this._discardMutation();
      return null;
    }
    const remaining = floors.filter((f) => f.floor_id !== floorId);
    const dest = remaining[0];
    dest.rooms ||= [];
    for (const room of target.rooms || []) {
      const box = availableRoom(dest.rooms, layoutBounds(draft), room);
      if (!box) return this._discardMutation("其他楼层没有足够空间接收这些房间，请先调整布局。");
      relocateRoom(room, box, layoutBounds(draft));
      room.floor_id = dest.floor_id;
      dest.rooms.push(room);
    }
    draft.floors = remaining;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return dest.floor_id;
  }

  stageFloorReorder(serverSpace, floorId, delta) {
    const draft = this._ensureDraft(serverSpace);
    const floors = Array.isArray(draft.floors) ? [...draft.floors] : [];
    const idx = floors.findIndex((f) => f.floor_id === floorId);
    const nextIdx = idx + (delta < 0 ? -1 : 1);
    if (idx < 0 || nextIdx < 0 || nextIdx >= floors.length) {
      this._discardMutation();
      return false;
    }
    const [moved] = floors.splice(idx, 1);
    floors.splice(nextIdx, 0, moved);
    draft.floors = floors;
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageMoveRoomFloor(serverSpace, roomId, targetFloorId) {
    const draft = this._ensureDraft(serverSpace);
    const dest = (draft.floors || []).find((f) => f.floor_id === targetFloorId);
    if (!dest) {
      this._discardMutation();
      return false;
    }
    let found = null;
    for (const fl of draft.floors || []) {
      if (fl.floor_id === targetFloorId) continue;
      const idx = (fl.rooms || []).findIndex((r) => r.room_id === roomId);
      if (idx >= 0) {
        [found] = fl.rooms.splice(idx, 1);
        break;
      }
    }
    if (!found) {
      this._discardMutation();
      return false;
    }
    if (overlapsRoom(found, dest.rooms || [])) {
      const box = availableRoom(dest.rooms || [], layoutBounds(draft), found);
      if (!box) return this._discardMutation("目标楼层空间不足，请先调整布局。");
      relocateRoom(found, box, layoutBounds(draft));
    }
    found.floor_id = dest.floor_id;
    dest.rooms = [...(dest.rooms || []), found];
    syncFlatRoomsFromFloors(draft);
    this._bumpMutation();
    return true;
  }

  stageMobileBase(serverSpace, { is_mobile_base, mobile_base_kind, mobile_base_label } = {}) {
    const draft = this._ensureDraft(serverSpace);
    draft.is_mobile_base = Boolean(is_mobile_base);
    if (mobile_base_kind) draft.mobile_base_kind = String(mobile_base_kind);
    if (mobile_base_label !== undefined) draft.mobile_base_label = String(mobile_base_label || "").slice(0, 48);
    this._bumpMutation();
    return true;
  }

  stageApplyAiRemodelDraft(serverSpace, aiDraftSpace) {
    if (!aiDraftSpace || typeof aiDraftSpace !== "object") return false;
    const draft = this._ensureDraft(serverSpace);
    if (Array.isArray(aiDraftSpace.floors) && aiDraftSpace.floors.length) {
      draft.floors = deepClone(aiDraftSpace.floors);
    } else if (Array.isArray(aiDraftSpace.rooms) && aiDraftSpace.rooms.length) {
      draft.floors = [{ floor_id: "F1", label: "1层", level: 1, rooms: deepClone(aiDraftSpace.rooms) }];
    }
    if ("is_mobile_base" in aiDraftSpace) draft.is_mobile_base = Boolean(aiDraftSpace.is_mobile_base);
    if (aiDraftSpace.mobile_base_kind) draft.mobile_base_kind = aiDraftSpace.mobile_base_kind;
    if (aiDraftSpace.mobile_base_label !== undefined) draft.mobile_base_label = aiDraftSpace.mobile_base_label;
    syncFlatRoomsFromFloors(draft);
    this.selectedFurniture = null;
    this._bumpMutation();
    return true;
  }

  buildSavePayload() {
    if (!this.isDirty() || !this.draftSpace) return null;
    const floorsPayload = Array.isArray(this.draftSpace.floors) && this.draftSpace.floors.length
      ? deepClone(this.draftSpace.floors)
      : null;
    const allRooms = floorsPayload
      ? floorsPayload.flatMap((fl) => (Array.isArray(fl.rooms) ? fl.rooms : []))
      : Array.isArray(this.draftSpace.rooms)
      ? this.draftSpace.rooms
      : [];

    for (const room of allRooms) {
      if (room.furniture?.length > 40) {
        this.onWarning?.("「" + room.name + "」的家具超过 40 件，请减少后再保存。");
        return null;
      }
    }

    return {
      space_id: this.draftSpace.space_id,
      place_id: this.baselineSpace.place_id,
      world_id: this.baselineSpace.world_id,
      base_rev: this.baselineSpace.layout_rev,
      action: "save_draft",
      ...(floorsPayload ? { floors: floorsPayload } : {}),
      rooms: floorsPayload ? allRooms : deepClone(allRooms),
      is_mobile_base: Boolean(this.draftSpace.is_mobile_base),
      mobile_base_kind: this.draftSpace.mobile_base_kind || "fixed",
      mobile_base_label: this.draftSpace.mobile_base_label || "",
    };
  }

}

/**
 * 绑定室内 SVG 画布上的家具直接拖拽（含自动贴墙吸附与门扇避让约束）、
 * 单击选中浮标与右侧工坊卡片拖放事件（均仅写入草稿预览，不触发自动保存）。
 */
export function bindIndoorFurnitureInteractions({
  svg,
  vb,
  rooms,
  inspectedRoom,
  serverSpace,
  draft,
  studioOpen = false,
  arrangeMode = false,
  onFurnitureInteract = null,
  onRerender,
}) {
  if (!svg || !draft) return;
  const canDrag = Boolean(arrangeMode || studioOpen || draft.isDirty());
  const guideLayer = svg.querySelector("#mc-indoor-snap-guides");

  const clearGuides = () => {
    if (guideLayer) guideLayer.innerHTML = "";
  };

  const renderGuides = (guides = []) => {
    if (!guideLayer) return;
    if (!guides.length) {
      guideLayer.innerHTML = "";
      return;
    }
    guideLayer.innerHTML = guides
      .map((g) =>
        g.orientation === "v"
          ? `<line class="mc-snap-guide-line is-${g.kind}" x1="${g.pos}" y1="${g.start}" x2="${g.pos}" y2="${g.end}" />`
          : `<line class="mc-snap-guide-line is-${g.kind}" x1="${g.start}" y1="${g.pos}" x2="${g.end}" y2="${g.pos}" />`
      )
      .join("");
  };

  const clientToSvg = (x, y) => screenPoint(svg, vb, x, y);

  if (!svg._mcDropBound) {
    svg._mcDropBound = true;
    svg.addEventListener("dragover", (ev) => {
      ev.preventDefault();
    });
    svg.addEventListener("drop", (ev) => {
      ev.preventDefault();
      const ctx = svg._mcFurnCtx;
      if (!ctx) return;
      const raw = ev.dataTransfer?.getData("application/x-mc-furniture");
      if (!raw) return;
      try {
        const preset = JSON.parse(raw);
        const pt = ctx.clientToSvg(ev.clientX, ev.clientY);
        if (!pt) return;
        const targetRoom = ctx.rooms.find(r => pt.x >= r.x && pt.x <= r.x + r.w && pt.y >= r.y && pt.y <= r.y + r.h);
        if (targetRoom && ctx.draft.stageAddFurniture(ctx.serverSpace, targetRoom.room_id, preset, pt)) {
          ctx.onRerender?.();
        }
      } catch (_) {}
    });
  }

  let drag = null;

  svg._mcFurnCtx = {
    vb,
    rooms,
    inspectedRoom,
    serverSpace,
    draft,
    studioOpen,
    canDrag,
    onFurnitureInteract,
    onRerender,
    clientToSvg,
    clearGuides,
    renderGuides,
  };

  svg.querySelectorAll("[data-furn-room][data-furn-idx]").forEach((el) => {
    if (el._mcFurnPointerBound) return;
    el._mcFurnPointerBound = true;
    el.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0 || svg._mcActiveDrag || svg._mcCalDrag) return;
      const ctx = svg._mcFurnCtx;
      if (!ctx) return;
      ev.preventDefault();
      ev.stopPropagation();
      const roomId = el.getAttribute("data-furn-room");
      const index = Number(el.getAttribute("data-furn-idx"));
      const room = ctx.rooms.find((r) => r.room_id === roomId);
      const item = room?.furniture?.[index];
      if (!room || !item) return;
      const startPt = ctx.clientToSvg(ev.clientX, ev.clientY);
      if (!startPt) return;
      const otherItems = (room.furniture || []).filter((_, idx) => idx !== index);
      drag = {
        pointerId: ev.pointerId,
        el,
        roomId,
        index,
        room,
        item,
        otherItems,
        startClientX: ev.clientX,
        startClientY: ev.clientY,
        startSvgX: startPt.x,
        startSvgY: startPt.y,
        origX: Number(item.x || 0),
        origY: Number(item.y || 0),
        lastX: Number(item.x || 0),
        lastY: Number(item.y || 0),
        moved: false,
      };
      svg._mcActiveDrag = drag;
      if (ctx.canDrag) {
        el.classList.add("is-dragging");
        svg.classList.add("is-dragging-furn");
      }
      svg.setPointerCapture?.(ev.pointerId);
    });
  });

  if (!svg._mcPointerMoveBound) {
    svg._mcPointerMoveBound = true;
    svg.addEventListener("pointermove", (ev) => {
      const curDrag = svg._mcActiveDrag;
      const ctx = svg._mcFurnCtx;
      if (!curDrag || curDrag.pointerId !== ev.pointerId || !ctx?.canDrag) return;
      if (Math.hypot(ev.clientX - curDrag.startClientX, ev.clientY - curDrag.startClientY) > 3) {
        curDrag.moved = true;
      }
      if (!curDrag.moved) return;
      const pt = ctx.clientToSvg(ev.clientX, ev.clientY);
      if (!pt) return;
      const snapped = computeMagneticSnapGuides(
        curDrag.item,
        curDrag.room,
        curDrag.origX + (pt.x - curDrag.startSvgX),
        curDrag.origY + (pt.y - curDrag.startSvgY),
        curDrag.otherItems
      );
      curDrag.lastX = snapped.x;
      curDrag.lastY = snapped.y;
      curDrag.el.setAttribute(
        "transform",
        `translate(${(snapped.x - curDrag.origX).toFixed(1)}, ${(snapped.y - curDrag.origY).toFixed(1)})`
      );
      ctx.renderGuides(snapped.guides);
    });

    const finishDrag = ev => {
      const curDrag = svg._mcActiveDrag;
      const ctx = svg._mcFurnCtx;
      if (!curDrag || curDrag.pointerId !== ev.pointerId || !ctx) return;
      svg._mcActiveDrag = null;
      curDrag.el.classList.remove("is-dragging");
      svg.classList.remove("is-dragging-furn");
      curDrag.el.removeAttribute("transform");
      ctx.clearGuides();
      if (curDrag.moved && ctx.canDrag) {
        ctx.draft.stageMoveFurniture(ctx.serverSpace, curDrag.roomId, curDrag.index, curDrag.lastX, curDrag.lastY);
        ctx.onRerender?.();
      } else if (!ctx.canDrag && typeof ctx.onFurnitureInteract === "function") {
        ctx.onFurnitureInteract(curDrag.room, curDrag.item, curDrag.index);
      } else {
        ctx.draft.selectFurniture(curDrag.roomId, curDrag.index);
        ctx.onRerender?.();
      }
    };

    svg.addEventListener("pointerup", finishDrag);
    svg._mcCancelFurniture = ev => {
      const curDrag = svg._mcActiveDrag;
      const ctx = svg._mcFurnCtx;
      if (!curDrag || (ev && curDrag.pointerId !== ev.pointerId)) return;
      svg._mcActiveDrag = null;
      curDrag.el.classList.remove("is-dragging");
      svg.classList.remove("is-dragging-furn");
      curDrag.el.removeAttribute("transform");
      ctx?.clearGuides?.();
    };
    svg.addEventListener("pointercancel", svg._mcCancelFurniture);
    svg.addEventListener("lostpointercapture", svg._mcCancelFurniture);
  }
}

/**
 * 绑定房间锚点校准拖拽（写入草稿预览，点击「保存修改」后再统一落盘，彻底避免重复 Toast）。
 */
export function bindIndoorCalibrationDrag({ svg, vb, serverSpace, draft, onRerender }) {
  if (!svg || !draft) return;

  svg._mcCalCtx = { serverSpace, draft, onRerender, vb };
  if (svg._mcCalEventsBound) return;
  svg._mcCalEventsBound = true;
  const release = event => {
    const drag = svg._mcCalDrag;
    if (!drag || (event && drag.pointerId !== event.pointerId)) return;
    svg._mcCalDrag = null;
    drag.handle.setAttribute("transform", drag.original);
    if (svg.hasPointerCapture?.(drag.pointerId)) svg.releasePointerCapture(drag.pointerId);
    return drag;
  };
  svg._mcCancelCalibration = release;
  svg.addEventListener("pointerdown", event => {
    const handle = event.target?.closest?.("[data-calibrate-room]");
    if (!handle || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    if (svg._mcCalDrag || svg._mcActiveDrag) return;
    const { vb } = svg._mcCalCtx;
    if (!screenPoint(svg, vb, event.clientX, event.clientY)) return;
    svg._mcCalDrag = {
      pointerId: event.pointerId, handle, roomId: handle.getAttribute("data-calibrate-room"),
      original: handle.getAttribute("transform"),
    };
    svg.setPointerCapture?.(event.pointerId);
  });
  svg.addEventListener("pointermove", event => {
    const drag = svg._mcCalDrag;
    if (drag?.pointerId !== event.pointerId) return;
    event.stopPropagation();
    const { vb } = svg._mcCalCtx;
    const point = screenPoint(svg, vb, event.clientX, event.clientY);
    if (!point) return release(event);
    const x = vb.x || 0, y = vb.y || 0;
    const nx = (point.x - x) / vb.w, ny = (point.y - y) / vb.h;
    if (nx < 0 || nx > 1 || ny < 0 || ny > 1) {
      drag.preview = null;
      drag.handle.setAttribute("transform", drag.original);
      return;
    }
    drag.preview = { x: clamp(nx, 0.04, 0.96), y: clamp(ny, 0.04, 0.96) };
    const sx = x + drag.preview.x * vb.w, sy = y + drag.preview.y * vb.h;
    drag.handle.setAttribute("transform", "translate(" + sx.toFixed(1) + ", " + sy.toFixed(1) + ")");
  });
  svg.addEventListener("pointerup", event => {
    const drag = release(event);
    if (!drag?.preview) return;
    const { serverSpace, draft, onRerender } = svg._mcCalCtx;
    if (draft.stageAnchorMove(serverSpace, drag.roomId, drag.preview.x, drag.preview.y)) onRerender?.();
  });
  svg.addEventListener("pointercancel", release);
  svg.addEventListener("lostpointercapture", release);
}
