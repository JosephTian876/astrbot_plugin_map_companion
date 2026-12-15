const clamp = (x, low, high) => Math.max(low, Math.min(x, high));
const rounded = n => Number(n.toFixed(2));

export function nextFloor(floors, label = "") {
  const name = label.trim();
  const sign = /^(?:B\d|地下)/i.test(name) ? -1 : 1;
  const levels = new Set(floors.map(floor => Number(floor.level)));
  const ids = new Set(floors.map(floor => String(floor.floor_id).toUpperCase()));
  let n = Number(name.match(/^(?:B|地下|F)?(\d+)(?:层|\s|$)/i)?.[1]) || 1;
  if (!Number.isSafeInteger(n)) n = 1;
  const prefix = sign === -1 ? "B" : "F";
  while (levels.has(n * sign) || ids.has(prefix + n)) n++;
  return { floorId: prefix + n, level: n * sign, label: name || n + "层 · 扩建空间" };
}

export function layoutBounds(space) {
  const raw = space?.viewbox || space?.view_box;
  const parts = Array.isArray(raw) ? raw : String(raw || "").trim().split(/[\s,]+/);
  const [x, y, w, h] = parts.map(Number);
  return {
    x: Number.isFinite(x) ? x : 0, y: Number.isFinite(y) ? y : 0,
    w: Number.isFinite(w) && w > 0 ? w : 640, h: Number.isFinite(h) && h > 0 ? h : 440,
  };
}

export function overlapsRoom(rect, rooms, gap = 0) {
  return rooms.some(other => other.room_id !== rect.room_id &&
    rect.x < other.x + other.w + gap && rect.x + rect.w + gap > other.x &&
    rect.y < other.y + other.h + gap && rect.y + rect.h + gap > other.y);
}

// Candidate coordinates only change at a wall or an existing room's edge.
// Searching this bounded set also fits large canvases without a pixel scan.
export function availableRoom(rooms, bounds, size) {
  const { x, y, w, h } = bounds;
  const gap = 8;
  const xs = [x + 24, ...rooms.map(room => room.x + room.w + gap)].sort((a, b) => a - b);
  const ys = [y + 40, ...rooms.map(room => room.y + room.h + gap)].sort((a, b) => a - b);
  const sizes = size ? [[size.w, size.h]] : [
    [Math.floor((w - 64) / 24) * 8, Math.floor((h - 80) / 16) * 8],
    [160, 128], [120, 104], [96, 80],
  ];
  for (const [width, height] of sizes) {
    if (width < 80 || height < 72) continue;
    for (const top of ys) {
      if (top < y + 40 || top + height > y + h - 32) continue;
      for (const left of xs) {
        if (left < x + 24 || left + width > x + w - 24) continue;
        const box = { x: left, y: top, w: width, h: height };
        if (!overlapsRoom(box, rooms, gap)) return box;
      }
    }
  }
  return null;
}

function primaryIndex(room) {
  return (room.doorways || []).findIndex(door => {
    const main = room.door;
    if (main?.door_id && door.door_id) return door.door_id === main.door_id;
    return door.x === main?.x && door.y === main?.y && door.orientation === main?.orientation;
  });
}

export function redirectDoor(room, orientation) {
  const index = primaryIndex(room);
  const horizontal = orientation === "top" || orientation === "bottom";
  const x = room.x + (horizontal ? room.w / 2 : orientation === "right" ? room.w : 0);
  const y = room.y + (!horizontal ? room.h / 2 : orientation === "bottom" ? room.h : 0);
  room.door = { radius: 26, ...room.door, x: rounded(x), y: rounded(y), orientation };
  const doors = [...(room.doorways || [])];
  if (index >= 0) doors[index] = { ...doors[index], ...room.door };
  else doors.unshift(room.door);
  room.doorways = doors;
}

export function relocateRoom(room, box, bounds) {
  const old = { ...room };
  const point = value => ({
    ...value,
    x: rounded(box.x + ((value.x - old.x) / old.w) * box.w),
    y: rounded(box.y + ((value.y - old.y) / old.h) * box.h),
  });
  if (old.door) room.door = point(old.door);
  if (old.doorways) room.doorways = old.doorways.map(point);
  if (old.windows) room.windows = old.windows.map(window => {
    const moved = point(window);
    const vertical = ["left", "right"].includes(window.side);
    if (window.w) moved.w = rounded(window.w * (vertical ? box.h / old.h : box.w / old.w));
    return moved;
  });
  if (old.user_anchor) room.user_anchor = point(old.user_anchor);
  const role = Array.isArray(old.anchor) && old.anchor.length >= 2
    ? { x: bounds.x + old.anchor[0] * bounds.w, y: bounds.y + old.anchor[1] * bounds.h }
    : old.role_anchor || { x: old.x + old.w / 2, y: old.y + old.h * 0.54 };
  const projected = point(role);
  room.role_anchor = {
    x: clamp(projected.x, box.x + 4, box.x + box.w - 4),
    y: clamp(projected.y, box.y + 4, box.y + box.h - 4),
  };
  room.anchor = [
    Number(((room.role_anchor.x - bounds.x) / bounds.w).toFixed(5)),
    Number(((room.role_anchor.y - bounds.y) / bounds.h).toFixed(5)),
  ];
  Object.assign(room, box);
  room.furniture = (old.furniture || []).map(item => {
    const w = Math.min(box.w - 16, item.w || 36);
    const h = Math.min(box.h - 16, item.h || 28);
    const center = point({ x: item.x + w / 2, y: item.y + h / 2 });
    return { ...item, w, h,
      x: rounded(clamp(center.x - w / 2, box.x + 8, box.x + box.w - w - 8)),
      y: rounded(clamp(center.y - h / 2, box.y + 8, box.y + box.h - h - 8)),
    };
  });
}
