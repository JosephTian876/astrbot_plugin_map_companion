/**
 * 陪伴地图 · 2D 建筑合并墙体、实切门洞、窗台窗帘与绘本房名绶带渲染器
 * ----------------------------------------------------------------------------
 * - 将所有房间的墙段按水平/垂直轴智能合并，消除共享墙体重复双描边
 * - 按门洞与窗洞真实区间切分墙段，绘制带端头门框与 90° 虚线门扇弧线的实体开口
 * - 绘制柔和内墙接触阴影、双线窗框与亚麻窗帘、以及手绘风纸感房名绶带
 */

import { getRoomDoorList, renderSvgGlyphGroup } from "./indoor-studio-editor.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function round1(n) {
  return Number(Number(n || 0).toFixed(1));
}

/**
 * 合并同一轴线上重叠或相邻的 1D 区间 [a, b]。
 */
export function mergeIntervals(intervals = [], gapTol = 2) {
  const valid = intervals
    .map((iv) => ({
      a: Math.min(Number(iv.a), Number(iv.b)),
      b: Math.max(Number(iv.a), Number(iv.b)),
    }))
    .filter((iv) => Number.isFinite(iv.a) && Number.isFinite(iv.b) && iv.b - iv.a > 0.5)
    .sort((p, q) => p.a - q.a || p.b - q.b);

  if (!valid.length) return [];
  const merged = [{ ...valid[0] }];
  for (let i = 1; i < valid.length; i += 1) {
    const cur = valid[i];
    const last = merged[merged.length - 1];
    if (cur.a <= last.b + gapTol) {
      last.b = Math.max(last.b, cur.b);
    } else {
      merged.push({ ...cur });
    }
  }
  return merged;
}

/**
 * 从合并墙段区间中扣除门洞与窗洞，返回保留的实体墙段（附带 cutStart / cutEnd 端头标记）。
 */
export function subtractOpenings(spans = [], openings = []) {
  const cleanOpenings = mergeIntervals(openings, 0.5);
  if (!cleanOpenings.length) {
    return spans.map((s) => ({ a: s.a, b: s.b, cutStart: false, cutEnd: false }));
  }

  let pieces = spans.map((s) => ({ a: s.a, b: s.b, cutStart: false, cutEnd: false }));
  for (const op of cleanOpenings) {
    const next = [];
    for (const seg of pieces) {
      if (op.b <= seg.a + 0.5 || op.a >= seg.b - 0.5) {
        next.push(seg);
        continue;
      }
      if (op.a > seg.a + 1.5) {
        next.push({ a: seg.a, b: op.a, cutStart: seg.cutStart, cutEnd: true });
      }
      if (op.b < seg.b - 1.5) {
        next.push({ a: op.b, b: seg.b, cutStart: true, cutEnd: seg.cutEnd });
      }
    }
    pieces = next;
  }
  return pieces.filter((p) => p.b - p.a > 1.5);
}

export const DEFAULT_WINDOW_WIDTH = 84;
const MIN_WINDOW_WIDTH = 24;

function collectRoomOpenings(rooms = []) {
  const doorOpenings = [];
  const winOpenings = [];

  for (const room of rooms) {
    if (!room) continue;
    const rx = Number(room.x || 0);
    const ry = Number(room.y || 0);
    const rw = Math.max(10, Number(room.w || 0));
    const rh = Math.max(10, Number(room.h || 0));

    for (const d of getRoomDoorList(room)) {
      const dx = Number(d.x);
      const dy = Number(d.y);
      const r = Math.max(16, Math.min(48, Number(d.radius) || 24));
      const ori = String(d.orientation || "right").toLowerCase();
      if (ori === "top" || ori === "bottom") {
        const a = Math.max(rx + 2, dx);
        const b = Math.min(rx + rw - 2, dx + r);
        if (b - a > 4) doorOpenings.push({ orient: "h", axis: dy, a, b, roomId: room.room_id });
      } else {
        const a = Math.max(ry + 2, dy);
        const b = Math.min(ry + rh - 2, dy + r);
        if (b - a > 4) doorOpenings.push({ orient: "v", axis: dx, a, b, roomId: room.room_id });
      }
    }

    for (const win of room.windows || []) {
      const wx = Number(win?.x);
      const wy = Number(win?.y);
      const ww = Math.max(MIN_WINDOW_WIDTH, Number(win?.w || DEFAULT_WINDOW_WIDTH));
      const side = String(win?.side || "top").toLowerCase();
      if (!Number.isFinite(wx) || !Number.isFinite(wy)) continue;
      if (side === "top" || side === "bottom") {
        winOpenings.push({ orient: "h", axis: wy, a: wx, b: wx + ww, roomId: room.room_id });
      } else {
        winOpenings.push({ orient: "v", axis: wx, a: wy, b: wy + ww, roomId: room.room_id });
      }
    }
  }
  return { doorOpenings, winOpenings };
}

function clusterWallTracks(rawEdges, axisTol = 4) {
  const sorted = [...rawEdges].sort((p, q) => p.axis - q.axis || p.a - q.a);
  const tracks = [];

  for (const edge of sorted) {
    let matched = null;
    for (const tr of tracks) {
      const diff = Math.abs(tr.axis - edge.axis);
      if (diff <= 1.5) {
        matched = tr;
        break;
      }
      if (diff <= axisTol) {
        const overlaps = tr.edges.some((e) => edge.a <= e.b + 4 && edge.b >= e.a - 4);
        if (overlaps) {
          matched = tr;
          break;
        }
      }
    }
    if (matched) {
      matched.edges.push(edge);
      matched.axis = round1(
        matched.edges.reduce((acc, e) => acc + e.axis, 0) / matched.edges.length
      );
    } else {
      tracks.push({ orient: edge.orient, axis: round1(edge.axis), edges: [edge] });
    }
  }
  return tracks;
}

/**
 * 计算所有房间合并去重并实切门窗开口后的建筑墙段。
 * @returns {{ horizontal: Array, vertical: Array, doorOpenings: Array, winOpenings: Array }}
 */
export function computeMergedWallSegments(rooms = [], { axisTol = 4, cutWindows = true } = {}) {
  const rawH = [];
  const rawV = [];

  for (const room of rooms) {
    if (!room) continue;
    const x = Number(room.x);
    const y = Number(room.y);
    const w = Number(room.w);
    const h = Number(room.h);
    if (!Number.isFinite(x) || !Number.isFinite(y) || w <= 0 || h <= 0) continue;
    rawH.push({ orient: "h", axis: y, a: x, b: x + w });
    rawH.push({ orient: "h", axis: y + h, a: x, b: x + w });
    rawV.push({ orient: "v", axis: x, a: y, b: y + h });
    rawV.push({ orient: "v", axis: x + w, a: y, b: y + h });
  }

  const { doorOpenings, winOpenings } = collectRoomOpenings(rooms);
  const allOpenings = cutWindows ? [...doorOpenings, ...winOpenings] : [...doorOpenings];

  const buildForTracks = (tracks, orient) => {
    const out = [];
    for (const tr of tracks) {
      const mergedSpans = mergeIntervals(tr.edges, 2);
      const matchingOps = allOpenings.filter(
        (op) => op.orient === orient && Math.abs(op.axis - tr.axis) <= axisTol + 2
      );
      const cutSegs = subtractOpenings(mergedSpans, matchingOps);
      for (const seg of cutSegs) {
        out.push({
          orient,
          axis: tr.axis,
          a: round1(seg.a),
          b: round1(seg.b),
          cutStart: seg.cutStart,
          cutEnd: seg.cutEnd,
        });
      }
    }
    return out;
  };

  return {
    horizontal: buildForTracks(clusterWallTracks(rawH, axisTol), "h"),
    vertical: buildForTracks(clusterWallTracks(rawV, axisTol), "v"),
    doorOpenings,
    winOpenings,
  };
}

/**
 * 渲染柔和的室内内墙接触阴影（让墙脚与木地板之间产生立体绘本纵深感）。
 */
export function renderInnerWallShadows(rooms = []) {
  if (!rooms.length) return "";
  const parts = [];
  for (const room of rooms) {
    const x = Number(room?.x || 0);
    const y = Number(room?.y || 0);
    const w = Math.max(0, Number(room?.w || 0));
    const h = Math.max(0, Number(room?.h || 0));
    if (w < 12 || h < 12) continue;
    const bandTop = Math.min(12, h * 0.14);
    const bandLeft = Math.min(10, w * 0.1);
    parts.push(`
      <g class="mc-fp-room-shadow" pointer-events="none">
        <rect x="${(x + 2.5).toFixed(1)}" y="${(y + 2.5).toFixed(1)}" width="${Math.max(0, w - 5).toFixed(1)}" height="${bandTop.toFixed(1)}" fill="url(#mc-fp-wall-shadow-top)" />
        <rect x="${(x + 2.5).toFixed(1)}" y="${(y + 2.5).toFixed(1)}" width="${bandLeft.toFixed(1)}" height="${Math.max(0, h - 5).toFixed(1)}" fill="url(#mc-fp-wall-shadow-left)" />
        <rect x="${(x + 3.2).toFixed(1)}" y="${(y + 3.2).toFixed(1)}" width="${Math.max(0, w - 6.4).toFixed(1)}" height="${Math.max(0, h - 6.4).toFixed(1)}" fill="none" stroke="var(--mc-fp-shadow)" stroke-opacity="0.09" stroke-width="1.4" />
      </g>
    `);
  }
  return `<g class="mc-fp-inner-shadows" data-sublayer="inner-wall-shadows" pointer-events="none">${parts.join("")}</g>`;
}

/**
 * 渲染单一合并建筑墙体层（含柔和落影、暖墨双线墙框、实体木石墙芯与门洞门槛虚线）。
 */
export function renderWallLayer(rooms = [], { lite = false } = {}) {
  const { horizontal, vertical, doorOpenings } = computeMergedWallSegments(rooms);
  const allSegs = [...horizontal, ...vertical];
  if (!allSegs.length) return "";

  const shadowLines = [];
  const inkLines = [];
  const coreLines = [];

  for (const seg of allSegs) {
    const extStart = seg.cutStart ? 0 : 3.0;
    const extEnd = seg.cutEnd ? 0 : 3.0;
    const coreInsetStart = seg.cutStart ? 1.4 : -1.6;
    const coreInsetEnd = seg.cutEnd ? 1.4 : -1.6;

    if (seg.orient === "h") {
      const x1Ink = round1(seg.a - extStart);
      const x2Ink = round1(seg.b + extEnd);
      const x1Core = round1(seg.a + coreInsetStart);
      const x2Core = round1(seg.b - coreInsetEnd);
      shadowLines.push(
        `<line x1="${x1Ink}" y1="${round1(seg.axis + 2)}" x2="${x2Ink}" y2="${round1(seg.axis + 2)}" />`
      );
      inkLines.push(
        `<line x1="${x1Ink}" y1="${seg.axis}" x2="${x2Ink}" y2="${seg.axis}" />`
      );
      if (x2Core > x1Core) {
        coreLines.push(
          `<line x1="${x1Core}" y1="${seg.axis}" x2="${x2Core}" y2="${seg.axis}" />`
        );
      }
    } else {
      const y1Ink = round1(seg.a - extStart);
      const y2Ink = round1(seg.b + extEnd);
      const y1Core = round1(seg.a + coreInsetStart);
      const y2Core = round1(seg.b - coreInsetEnd);
      shadowLines.push(
        `<line x1="${round1(seg.axis + 1.6)}" y1="${y1Ink}" x2="${round1(seg.axis + 1.6)}" y2="${y2Ink}" />`
      );
      inkLines.push(
        `<line x1="${seg.axis}" y1="${y1Ink}" x2="${seg.axis}" y2="${y2Ink}" />`
      );
      if (y2Core > y1Core) {
        coreLines.push(
          `<line x1="${seg.axis}" y1="${y1Core}" x2="${seg.axis}" y2="${y2Core}" />`
        );
      }
    }
  }

  const thresholds = doorOpenings
    .map((op) =>
      op.orient === "h"
        ? `<line class="mc-fp-door-threshold" x1="${round1(op.a)}" y1="${round1(op.axis)}" x2="${round1(op.b)}" y2="${round1(op.axis)}" stroke="var(--mc-fp-ink-soft)" stroke-width="0.9" stroke-dasharray="2.5 2.5" opacity="0.42" />`
        : `<line class="mc-fp-door-threshold" x1="${round1(op.axis)}" y1="${round1(op.a)}" x2="${round1(op.axis)}" y2="${round1(op.b)}" stroke="var(--mc-fp-ink-soft)" stroke-width="0.9" stroke-dasharray="2.5 2.5" opacity="0.42" />`
    )
    .join("");

  const sketchAttr = lite ? "" : ' filter="url(#mc-fp-sketch)"';
  return `
    <g class="mc-fp-wall-layer" data-sublayer="merged-walls" pointer-events="none">
      ${thresholds}
      <g class="mc-fp-wall-shadow" stroke="var(--mc-fp-shadow)" stroke-opacity="0.16" stroke-width="6.6" stroke-linecap="butt" stroke-linejoin="round">
        ${shadowLines.join("")}
      </g>
      <g class="mc-fp-wall-ink" stroke="var(--mc-fp-ink)" stroke-width="6" stroke-linecap="butt" stroke-linejoin="round"${sketchAttr}>
        ${inkLines.join("")}
      </g>
      <g class="mc-fp-wall-core" stroke="var(--mc-fp-wall-core)" stroke-width="3.2" stroke-linecap="butt" stroke-linejoin="round">
        ${coreLines.join("")}
      </g>
    </g>
  `;
}

/**
 * 渲染真实开口上的 90° 建筑木门扇与轻细虚线开合弧（绝不用地板色线遮盖假开口）。
 */
export function renderArchitecturalDoor(door) {
  if (!door || !Number.isFinite(Number(door.x)) || !Number.isFinite(Number(door.y))) return "";
  const x = round1(door.x);
  const y = round1(door.y);
  const r = Math.max(16, Math.min(48, Number(door.radius) || 24));
  const orientation = String(door.orientation || "right").toLowerCase();

  let leafX2 = x;
  let leafY2 = y;
  let arcD = "";
  let hingeCx = x;
  let hingeCy = y;

  if (orientation === "right") {
    leafX2 = round1(x - r);
    leafY2 = y;
    arcD = `M ${x} ${round1(y + r)} A ${r} ${r} 0 0 1 ${leafX2} ${leafY2}`;
  } else if (orientation === "left") {
    leafX2 = round1(x + r);
    leafY2 = y;
    arcD = `M ${x} ${round1(y + r)} A ${r} ${r} 0 0 0 ${leafX2} ${leafY2}`;
  } else if (orientation === "top") {
    leafX2 = x;
    leafY2 = round1(y + r);
    arcD = `M ${round1(x + r)} ${y} A ${r} ${r} 0 0 1 ${leafX2} ${leafY2}`;
  } else {
    leafX2 = x;
    leafY2 = round1(y - r);
    arcD = `M ${round1(x + r)} ${y} A ${r} ${r} 0 0 0 ${leafX2} ${leafY2}`;
  }

  return `
    <g class="mc-fp-door-arc" data-door-orientation="${esc(orientation)}" pointer-events="none">
      <path d="${arcD}" fill="none" stroke="var(--mc-fp-ink-soft)" stroke-width="1.05" stroke-dasharray="3.2 2.8" opacity="0.72" />
      <line x1="${hingeCx}" y1="${hingeCy}" x2="${leafX2}" y2="${leafY2}" stroke="var(--mc-fp-ink)" stroke-width="2.4" stroke-linecap="round" />
      <line x1="${hingeCx}" y1="${hingeCy}" x2="${leafX2}" y2="${leafY2}" stroke="var(--mc-fp-sill)" stroke-width="1.1" stroke-linecap="round" />
      <circle cx="${hingeCx}" cy="${hingeCy}" r="1.9" fill="var(--mc-fp-ink)" />
    </g>
  `;
}

export function renderArchitecturalDoors(rooms = []) {
  const doors = [];
  for (const room of rooms) {
    for (const d of getRoomDoorList(room)) {
      doors.push(renderArchitecturalDoor(d));
    }
  }
  return `<g class="mc-fp-doors-layer" data-sublayer="doors" pointer-events="none">${doors.join("")}</g>`;
}

/**
 * 渲染绘本风观景窗：木质窗台、双线玻璃窗棂与两侧轻垂亚麻窗帘。
 */
export function renderStorybookWindow(win, { isWarmNight = false, lampHalo = false } = {}) {
  if (!win || !Number.isFinite(Number(win.x)) || !Number.isFinite(Number(win.y))) return "";
  const x = round1(win.x);
  const y = round1(win.y);
  const w = Math.max(MIN_WINDOW_WIDTH, round1(win.w || DEFAULT_WINDOW_WIDTH));
  const side = String(win.side || "top").toLowerCase();
  const glassFill = isWarmNight ? "var(--mc-fp-sun-cool)" : lampHalo ? "var(--mc-fp-sun)" : "var(--mc-fp-glass)";
  const curtainLen = Math.min(18, Math.max(9, w * 0.16));

  if (side === "right" || side === "left") {
    const inward = side === "right" ? -1 : 1;
    const sillX = round1(x - 4.2);
    const curX = round1(x + inward * 4.2);
    const midY = round1(y + w * 0.5);
    return `
      <g class="mc-indoor-window mc-fp-window" data-win-side="${esc(side)}" pointer-events="none">
        <rect class="mc-fp-win-sill" x="${sillX}" y="${round1(y - 3)}" width="8.4" height="${round1(w + 6)}" rx="2" fill="var(--mc-fp-sill)" stroke="var(--mc-fp-ink)" stroke-width="1.05" />
        <rect class="mc-fp-win-glass" x="${round1(x - 2.6)}" y="${y}" width="5.2" height="${w}" rx="1" fill="${glassFill}" stroke="var(--mc-fp-ink)" stroke-width="1" />
        <line x1="${x}" y1="${round1(y + 2)}" x2="${x}" y2="${round1(y + w - 2)}" stroke="var(--mc-fp-ink)" stroke-width="0.75" opacity="0.6" />
        <line x1="${round1(x - 2.6)}" y1="${midY}" x2="${round1(x + 2.6)}" y2="${midY}" stroke="var(--mc-fp-ink)" stroke-width="1.1" />
        <path class="mc-fp-win-curtain" d="M ${curX} ${round1(y + 1)} Q ${round1(curX + inward * 6.5)} ${round1(y + curtainLen * 0.55)} ${curX} ${round1(y + curtainLen)}" fill="var(--mc-fp-curtain)" stroke="var(--mc-fp-ink-soft)" stroke-width="0.85" />
        <path class="mc-fp-win-curtain" d="M ${curX} ${round1(y + w - 1)} Q ${round1(curX + inward * 6.5)} ${round1(y + w - curtainLen * 0.55)} ${curX} ${round1(y + w - curtainLen)}" fill="var(--mc-fp-curtain)" stroke="var(--mc-fp-ink-soft)" stroke-width="0.85" />
      </g>
    `;
  }

  const inward = side === "bottom" ? -1 : 1;
  const sillY = round1(y - 4.2);
  const curY = round1(y + inward * 4.2);
  const midX = round1(x + w * 0.5);
  return `
    <g class="mc-indoor-window mc-fp-window" data-win-side="${esc(side)}" pointer-events="none">
      <rect class="mc-fp-win-sill" x="${round1(x - 3)}" y="${sillY}" width="${round1(w + 6)}" height="8.4" rx="2" fill="var(--mc-fp-sill)" stroke="var(--mc-fp-ink)" stroke-width="1.05" />
      <rect class="mc-fp-win-glass" x="${x}" y="${round1(y - 2.6)}" width="${w}" height="5.2" rx="1" fill="${glassFill}" stroke="var(--mc-fp-ink)" stroke-width="1" />
      <line x1="${round1(x + 2)}" y1="${y}" x2="${round1(x + w - 2)}" y2="${y}" stroke="var(--mc-fp-ink)" stroke-width="0.75" opacity="0.6" />
      <line x1="${midX}" y1="${round1(y - 2.6)}" x2="${midX}" y2="${round1(y + 2.6)}" stroke="var(--mc-fp-ink)" stroke-width="1.1" />
      <path class="mc-fp-win-curtain" d="M ${round1(x + 1)} ${curY} Q ${round1(x + curtainLen * 0.55)} ${round1(curY + inward * 6.5)} ${round1(x + curtainLen)} ${curY}" fill="var(--mc-fp-curtain)" stroke="var(--mc-fp-ink-soft)" stroke-width="0.85" />
      <path class="mc-fp-win-curtain" d="M ${round1(x + w - 1)} ${curY} Q ${round1(x + w - curtainLen * 0.55)} ${round1(curY + inward * 6.5)} ${round1(x + w - curtainLen)} ${curY}" fill="var(--mc-fp-curtain)" stroke="var(--mc-fp-ink-soft)" stroke-width="0.85" />
    </g>
  `;
}

export function renderStorybookWindows(rooms = [], lightingState = {}) {
  const items = [];
  for (const room of rooms) {
    for (const win of room?.windows || []) {
      items.push(renderStorybookWindow(win, lightingState));
    }
  }
  return `<g class="mc-fp-windows-layer" data-sublayer="windows" pointer-events="none">${items.join("")}</g>`;
}

/**
 * 渲染绘本手写风「房名小绶带」标签（严格复用 computeSmartRoomLabelPosition 防遮挡坐标）。
 */
export function renderStorybookRoomLabel(room, lbl, { isInspected = false, isRoleHere = false } = {}) {
  if (!lbl) return "";
  const x = round1(lbl.x);
  const y = round1(lbl.y);
  const w = round1(lbl.w);
  const h = round1(lbl.h || 21);
  const notch = 4.5;
  const midY = round1(y + h * 0.5);
  const xRight = round1(x + w);
  const yBot = round1(y + h);

  // 优雅的绘本燕尾小绶带轮廓（严控在 [x, x+w] × [y, y+h] 防碰撞盒内）
  const ribbonD = [
    `M ${round1(x + 2)} ${y}`,
    `L ${round1(xRight - 2)} ${y}`,
    `Q ${xRight} ${y} ${xRight} ${round1(y + 2)}`,
    `L ${round1(xRight - notch)} ${midY}`,
    `L ${xRight} ${round1(yBot - 2)}`,
    `Q ${xRight} ${yBot} ${round1(xRight - 2)} ${yBot}`,
    `L ${round1(x + 2)} ${yBot}`,
    `Q ${x} ${yBot} ${x} ${round1(yBot - 2)}`,
    `L ${round1(x + notch * 0.65)} ${midY}`,
    `L ${x} ${round1(y + 2)}`,
    `Q ${x} ${y} ${round1(x + 2)} ${y} Z`,
  ].join(" ");

  const borderColor = isInspected ? "var(--mc-accent)" : isRoleHere ? "var(--mc-ok)" : "var(--mc-fp-ribbon-edge)";
  const glyphColor = isInspected ? "var(--mc-accent-ink)" : isRoleHere ? "var(--mc-ok-ink)" : "var(--mc-fp-ink-soft)";
  const fullName = String(lbl.fullLabel || lbl.label || room?.name || "");

  return `
    <g class="mc-room-label-pill mc-fp-ribbon-label${isInspected ? " is-selected" : ""}${isRoleHere ? " is-role-here" : ""}" data-room-id="${esc(room?.room_id || "")}" data-full-label="${esc(fullName)}" pointer-events="none">
      <title>${esc(fullName)}</title>
      <path d="${ribbonD}" transform="translate(0, 1.4)" fill="var(--mc-fp-shadow)" opacity="0.12" />
      <path class="mc-fp-ribbon-bg" d="${ribbonD}" fill="var(--mc-fp-ribbon-bg)" stroke="${borderColor}" stroke-width="${isInspected ? "1.35" : "0.95"}" stroke-linejoin="round" />
      <line class="mc-fp-ribbon-stitch" x1="${round1(x + 7)}" y1="${round1(y + 2.4)}" x2="${round1(xRight - 9)}" y2="${round1(y + 2.4)}" stroke="${borderColor}" stroke-width="0.55" opacity="0.35" />
      ${renderSvgGlyphGroup(room?.kind, x + 6.2, y + 4.1, 0.74, glyphColor)}
      <text x="${round1(x + 21.5)}" y="${round1(y + 14.3)}" fill="var(--mc-text-strong)" font-size="10.8" font-weight="600" letter-spacing="0.02em" font-family="var(--mc-heading-font)">${esc(lbl.label)}</text>
    </g>
  `;
}

/** 局部刷新绘本房名绶带高亮状态（随角色移动/房间选中即时同步，无需重建静态平面） */
export function syncStorybookRoomRibbonStates(svg, roleRid, inspRid) {
  svg?.querySelectorAll?.(".mc-room-label-pill[data-room-id]")?.forEach((pill) => {
    const rid = pill.getAttribute("data-room-id");
    const isRole = Boolean(roleRid && rid === roleRid);
    const isSel = Boolean(inspRid && rid === inspRid);
    pill.classList?.toggle("is-role-here", isRole);
    pill.classList?.toggle("is-selected", isSel);
    const border = isSel ? "var(--mc-accent)" : isRole ? "var(--mc-ok)" : "var(--mc-fp-ribbon-edge)";
    const bg = pill.querySelector?.(".mc-fp-ribbon-bg");
    if (bg) { bg.setAttribute?.("stroke", border); bg.setAttribute?.("stroke-width", isSel ? "1.35" : "0.95"); }
    pill.querySelector?.(".mc-fp-ribbon-stitch")?.setAttribute?.("stroke", border);
  });
}
