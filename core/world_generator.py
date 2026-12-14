"""Universal Persona -> WorldPack v2 Auto-Generator, Layout Validator & Floorplan Designer.

Pure ``core/`` module (ZERO AstrBot hard dependency):
- ``generate_world_from_persona`` calls any supplied ``llm_callable`` **once** with a strict
  JSON-only ``WorldPack v2`` prompt, parses & validates non-overlapping room bounds, doorway
  connectivity, modular furniture, and geographic/canvas coordinates, and persists the resulting
  ``WorldPack v2`` under ``data/worlds/`` for zero recurring token cost.
- Gracefully degrades to smart deterministic persona synthesis if the LLM is unavailable,
  raises an exception, or returns malformed JSON.
- ``design_floorplan_rooms`` powers ``map_room_studio(action="design_floorplan")`` so an AI companion
  can renovate/build a home or add a new room mid-conversation.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import diagnostics
from .world_import import prepare_copy, validate_topology
from .world_models import (
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LNG,
    DEFAULT_ROLE_ID,
    DEFAULT_ROLE_NAME,
    DEFAULT_VIEWBOX_H,
    DEFAULT_VIEWBOX_W,
    VALID_FURNITURE_TYPES,
    VALID_TERRAIN_STYLES,
    IndoorSpace,
    PlaceNode,
    RoomSpec,
    TransitEdge,
    new_id,
    utc_now_iso,
)
from .worldpack import WORLDPACK_SCHEMA_VERSION, WorldBundle, WorldPackManager

CANONICAL_FURNITURE_TYPES: frozenset[str] = VALID_FURNITURE_TYPES

# Canonical 16-piece reusable SVG furniture library + friendly synonyms
FURNITURE_ALIASES: dict[str, str] = {
    "sofa": "sofa",
    "couch": "sofa",
    "bed": "bed",
    "desk": "desk",
    "workdesk": "desk",
    "study_desk": "desk",
    "bookshelf": "bookshelf",
    "bookcase": "bookshelf",
    "shelf": "bookshelf",
    "dining_table": "dining_table",
    "table": "dining_table",
    "kitchen_counter": "kitchen_counter",
    "counter": "kitchen_counter",
    "bar": "kitchen_counter",
    "armchair": "armchair",
    "chair": "armchair",
    "plant": "plant",
    "tree": "plant",
    "flower": "plant",
    "rug": "rug",
    "carpet": "rug",
    "piano": "piano",
    "grand_piano": "piano",
    "piano_bench": "armchair",
    "easel": "easel",
    "canvas": "easel",
    "tea_table": "tea_table",
    "coffee_table": "tea_table",
    "kotatsu": "tea_table",
    "alchemy_desk": "alchemy_desk",
    "cauldron": "alchemy_desk",
    "telescope": "telescope",
    "lamp": "lamp",
    "lantern": "lamp",
    "window": "window",
}

DEFAULT_ROOM_FURNITURE: dict[str, list[tuple[str, str]]] = {
    "living": [("rug", "棉麻地毯"), ("sofa", "舒适沙发"), ("tea_table", "原木茶几"), ("plant", "绿植盆栽")],
    "study": [("desk", "宽大书桌"), ("bookshelf", "落地书架"), ("armchair", "阅读椅"), ("lamp", "暖光台灯")],
    "atelier": [("easel", "实木画架"), ("desk", "创作工作台"), ("bookshelf", "灵感书架"), ("lamp", "落地灯")],
    "music": [("piano", "声学钢琴"), ("bookshelf", "乐谱唱片架"), ("armchair", "单人沙发"), ("lamp", "暖光落地灯")],
    "bedroom": [("rug", "柔绒地毯"), ("bed", "原木大床"), ("lamp", "床头夜灯")],
    "balcony": [("armchair", "藤编休闲椅"), ("tea_table", "阳台小圆桌"), ("plant", "花箱绿植")],
    "kitchen": [("kitchen_counter", "开放式料理台"), ("dining_table", "原木餐桌")],
    "tea": [("tea_table", "品茶矮桌"), ("armchair", "软垫坐席"), ("plant", "盆景绿植"), ("lamp", "纸灯笼")],
    "courtyard": [("plant", "修竹与庭石"), ("tea_table", "庭院石桌"), ("lamp", "石灯笼")],
    "alchemy": [("alchemy_desk", "水晶炼金台"), ("bookshelf", "草药典籍柜"), ("lamp", "星辉灯")],
    "observatory": [("telescope", "黄铜望远镜"), ("desk", "星图测绘桌"), ("rug", "星轨圆毯"), ("lamp", "暖光壁灯")],
    "hallway": [("bookshelf", "收纳玄关柜"), ("plant", "迎客盆栽"), ("lamp", "玄关壁灯")],
}

PERSONA_WORLD_SYSTEM_PROMPT = """你是一位世界级的空间建筑师与互动地图设计师。
请根据用户提供的角色人设描述，输出一个严格合法、可直接解析的 JSON 对象（不要输出任何 Markdown 解释文字或注释，只返回纯 JSON！）。

JSON 必须严格遵循 WorldPack v2 结构：
{
  "schema_version": 2,
  "name": "世界名称（简短优美，6-16字）",
  "tagline": "一句氛围副标题（10-24字）",
  "aesthetic_hint": "整体美术与建筑风格描述（用于AI底图生成参考）",
  "mode": "real 或 custom",
  "theme_id": "dawn | courtyard | dusk | night | walnut | contrast",
  "default_city": {"name": "城市或小镇名", "region": "区域", "lat": 30.27, "lng": 120.15, "timezone": "Asia/Shanghai", "zoom": 13.5},
  "vector_map": {"backdrop_mode": "vector", "terrain_style": "coastal | courtyard | urban | campus | fantasy | atelier"},
  "world_canon": {
    "era": "modern | historical | ancient | fantasy | futuristic",
    "setting_genre": "modern | historical | ancient | fantasy | scifi | campus | coastal | urban",
    "pets": [],
    "constraints": [],
    "forbid_visual_elements": [],
    "ambient_tone": "warm | restrained | playful | formal"
  },
  "places": [
    {
      "id": "p_home",
      "name": "常驻居所名称",
      "category": "home",
      "indoor_or_outdoor": "indoor",
      "lat": 30.274, "lng": 120.155,
      "canvas_pos": [0.46, 0.46],
      "fog_state": "home",
      "indoor_space_id": "indoor_home",
      "description": "一句生动介绍",
      "travel_routes": ["p_2", "p_3"]
    }
  ],
  "indoor_spaces": [
    {
      "id": "indoor_home",
      "place_id": "p_home",
      "name": "居所平面图名称",
      "subtitle": "格局简介",
      "exterior_label": "窗外风景描述",
      "rooms": [
        {
          "id": "room_1",
          "name": "房间名",
          "kind": "living | study | bedroom | balcony | kitchen | tea | atelier | music | alchemy | observatory | courtyard",
          "icon": "🛋️",
          "bounds": [36, 46, 244, 208],
          "furniture": [
            {"type": "sofa", "label": "亚麻沙发"}
          ],
          "ambient_text": "房间里的日常氛围描写"
        }
      ]
    }
  ]
}

约束：
1. 生成 5-6 个相互连通的地点（第 1 个为 home 并绑定 indoor_space_id，至少 1 个地点 fog_state 为 "heard" 作为待探索迷雾地点）。
2. 生成 4-6 个互不重叠的室内房间，总画布范围 x∈[36,604], y∈[46,402]（推荐上排 2-3 间、下排 2-3 间紧密拼接）。
3. 家具 type 仅限以下 16 种：sofa, bed, desk, bookshelf, dining_table, kitchen_counter, armchair, plant, rug, piano, easel, tea_table, alchemy_desk, telescope, lamp, window。
4. world_canon 必须严格忠实于角色人设：仅当人设明确写明角色养有宠物时才在 pets 中声明 [{"species":"cat|dog|bird|...","name":"...","room_id":"..."}]；未明确提及养宠物时，pets 必须为空数组 []，绝不擅自添加猫狗！
5. 只输出合法 JSON，禁止任何额外文本。"""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly extract a JSON dict from LLM text (handles code fences & surrounding prose)."""
    text = str(raw_text or "").strip()
    if not text:
        raise ValueError("Empty LLM response")

    # Strip ```json ... ``` fences if present
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: scan outermost balanced {...}
    start = text.find("{")
    if start < 0:
        raise ValueError("No JSON object found in response")
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : idx + 1]
                # Tolerate trailing commas before } or ]
                cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    return parsed
                break
    raise ValueError("Unable to parse valid JSON object from response")


def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    # Allow touching shared walls (1px tolerance)
    return (ax < bx + bw - 2.0) and (ax + aw > bx + 2.0) and (ay < by + bh - 2.0) and (ay + ah > by + 2.0)


def _rooms_have_overlap_or_out_of_bounds(rooms: list[RoomSpec]) -> bool:
    if not rooms:
        return True
    rects_by_floor: dict[str, list[tuple[float, float, float, float]]] = {}
    for r in rooms:
        if r.w < 56 or r.h < 56:
            return True
        if r.x < 18 or r.y < 30 or (r.x + r.w) > DEFAULT_VIEWBOX_W - 14 or (r.y + r.h) > DEFAULT_VIEWBOX_H - 18:
            return True
        fid = str(getattr(r, "floor_id", "F1") or "F1").strip().upper()
        floor_rects = rects_by_floor.setdefault(fid, [])
        rect = (r.x, r.y, r.w, r.h)
        for prev in floor_rects:
            if _rects_overlap(rect, prev):
                return True
        floor_rects.append(rect)
    return False


def auto_pack_floorplan_rooms(rooms: list[RoomSpec]) -> list[RoomSpec]:
    """Pack 1..8 rooms per floor into a crisp, non-overlapping 2-row architectural grid inside 640x440."""
    if not rooms:
        return []
    # If rooms span multiple floors, pack each floor independently so floors never collide
    floor_groups: dict[str, list[RoomSpec]] = {}
    for r in rooms:
        fid = str(getattr(r, "floor_id", "F1") or "F1").strip().upper()
        floor_groups.setdefault(fid, []).append(r)
    if len(floor_groups) > 1:
        packed_all: list[RoomSpec] = []
        for fl_rooms in floor_groups.values():
            packed_all.extend(auto_pack_floorplan_rooms(fl_rooms))
        return packed_all
    count = len(rooms)
    origin_x, origin_y = 36.0, 46.0
    total_w, total_h = 568.0, 356.0

    if count == 1:
        layout = [(origin_x, origin_y, total_w, total_h)]
    elif count == 2:
        w1 = round(total_w * 0.52)
        layout = [
            (origin_x, origin_y, w1, total_h),
            (origin_x + w1, origin_y, total_w - w1, total_h),
        ]
    else:
        top_n = (count + 1) // 2
        bot_n = count - top_n
        top_h = 208.0
        bot_h = total_h - top_h
        layout = []
        # Top row (slightly narrower last room if balcony)
        for i in range(top_n):
            if top_n == 3 and i == 2 and rooms[i].kind in ("balcony", "courtyard"):
                w_first = 240.0
                w_mid = 216.0
                w_last = total_w - w_first - w_mid
                layout[-2] = (origin_x, origin_y, w_first, top_h)
                layout[-1] = (origin_x + w_first, origin_y, w_mid, top_h)
                layout.append((origin_x + w_first + w_mid, origin_y, w_last, top_h))
            else:
                cell_w = round(total_w / top_n)
                rx = origin_x + i * cell_w
                rw = (origin_x + total_w - rx) if i == top_n - 1 else cell_w
                layout.append((rx, origin_y, rw, top_h))
        # Bottom row
        for j in range(bot_n):
            cell_w = round(total_w / bot_n)
            rx = origin_x + j * cell_w
            rw = (origin_x + total_w - rx) if j == bot_n - 1 else cell_w
            layout.append((rx, origin_y + top_h, rw, bot_h))

    packed: list[RoomSpec] = []
    for idx, (room, (rx, ry, rw, rh)) in enumerate(zip(rooms, layout)):
        # Auto-assign doorways to ensure full graph connectivity between adjacent rooms
        doorways = []
        if idx < (count + 1) // 2:
            if idx < ((count + 1) // 2) - 1:
                doorways.append({
                    "x": rx + rw,
                    "y": round(ry + rh * 0.45),
                    "orientation": "right",
                    "radius": 26,
                    "to_room_id": rooms[idx + 1].room_id,
                })
            elif idx > 0:
                doorways.append({
                    "x": rx,
                    "y": round(ry + rh * 0.45),
                    "orientation": "left",
                    "radius": 24,
                    "to_room_id": rooms[idx - 1].room_id,
                })
            if count > 2 and idx == 0:
                doorways.append({
                    "x": round(rx + rw * 0.5),
                    "y": ry + rh,
                    "orientation": "bottom",
                    "radius": 26,
                    "to_room_id": rooms[(count + 1) // 2].room_id,
                })
            windows = [{"x": round(rx + rw * 0.18), "y": ry, "w": round(min(132.0, rw * 0.62)), "side": "top"}]
            if rx + rw >= origin_x + total_w - 2:
                windows.append({"x": rx + rw, "y": round(ry + 24), "w": round(min(150.0, rh - 48)), "side": "right"})
        else:
            bot_idx = idx - ((count + 1) // 2)
            bot_n = count - ((count + 1) // 2)
            if bot_idx < bot_n - 1:
                doorways.append({
                    "x": rx + rw,
                    "y": round(ry + rh * 0.42),
                    "orientation": "right",
                    "radius": 26,
                    "to_room_id": rooms[idx + 1].room_id,
                })
            else:
                doorways.append({
                    "x": round(rx + rw - 52),
                    "y": ry + rh,
                    "orientation": "bottom",
                    "radius": 26,
                    "to_room_id": "exterior",
                })
            windows = [{"x": round(rx + rw * 0.2), "y": ry + rh, "w": round(min(114.0, rw * 0.52)), "side": "bottom"}]

        furniture = _normalize_room_furniture(room.furniture, room.kind, rx, ry, rw, rh)
        ra_x = round(rx + rw * 0.48, 1)
        ra_y = round(ry + rh * 0.58, 1)
        ua_x = round(min(rx + rw - 24.0, ra_x + 42.0), 1)
        ua_y = round(min(ry + rh - 22.0, ra_y + 16.0), 1)
        packed.append(
            RoomSpec(
                room_id=room.room_id,
                name=room.name,
                kind=room.kind,
                icon=room.icon,
                floor_id=getattr(room, "floor_id", "F1") or "F1",
                flooring=getattr(room, "flooring", "oak_plank") or "oak_plank",
                x=rx,
                y=ry,
                w=rw,
                h=rh,
                door=doorways[0] if doorways else {},
                doorways=doorways,
                windows=windows,
                furniture=furniture,
                ambient_text=room.ambient_text or f"安静舒适的{room.name}，柔和光线在室内的角落缓缓流动。",
                role_anchor={"x": ra_x, "y": ra_y},
                user_anchor={"x": ua_x, "y": ua_y},
                anchor=[round(ra_x / DEFAULT_VIEWBOX_W, 4), round(ra_y / DEFAULT_VIEWBOX_H, 4)],
            )
        )
    return packed


def _normalize_room_furniture(
    items: list[dict[str, Any]],
    kind: str,
    rx: float,
    ry: float,
    rw: float,
    rh: float,
) -> list[dict[str, Any]]:
    """Validate furniture types & ensure every piece sits cleanly inside its parent room bounds."""
    raw_items = [dict(it) for it in (items or []) if isinstance(it, Mapping)]
    if not raw_items:
        defaults = DEFAULT_ROOM_FURNITURE.get(kind, DEFAULT_ROOM_FURNITURE["living"])
        raw_items = [{"type": ftype, "label": label} for ftype, label in defaults]

    default_sizes: dict[str, tuple[float, float]] = {
        "rug": (min(rw * 0.68, 152.0), min(rh * 0.46, 90.0)),
        "sofa": (min(rw * 0.56, 128.0), 38.0),
        "bed": (min(rw * 0.52, 122.0), min(rh * 0.58, 84.0)),
        "desk": (min(rw * 0.52, 114.0), 44.0),
        "bookshelf": (24.0, min(rh * 0.46, 86.0)),
        "dining_table": (min(rw * 0.36, 84.0), 50.0),
        "kitchen_counter": (min(rw * 0.48, 130.0), 34.0),
        "armchair": (36.0, 36.0),
        "plant": (26.0, 26.0),
        "piano": (min(rw * 0.42, 86.0), 64.0),
        "easel": (44.0, 50.0),
        "tea_table": (min(rw * 0.36, 78.0), 44.0),
        "alchemy_desk": (min(rw * 0.54, 124.0), 48.0),
        "telescope": (34.0, 34.0),
        "lamp": (20.0, 20.0),
        "window": (min(rw * 0.42, 84.0), 12.0),
    }

    normalized: list[dict[str, Any]] = []
    # Arrange missing-coord items cleanly in non-overlapping interior slots
    slot_positions = [
        (rx + 18, ry + 32),
        (rx + rw * 0.52, ry + 32),
        (rx + 22, ry + rh * 0.54),
        (rx + rw * 0.56, ry + rh * 0.56),
        (rx + rw - 38, ry + 26),
        (rx + rw - 38, ry + rh - 38),
    ]
    for idx, item in enumerate(raw_items[:8]):
        raw_type = str(item.get("type") or "desk").strip().lower()
        ftype = FURNITURE_ALIASES.get(raw_type, raw_type if raw_type in VALID_FURNITURE_TYPES else "desk")
        dw, dh = default_sizes.get(ftype, (40.0, 40.0))
        fw = float(item.get("w") or dw)
        fh = float(item.get("h") or dh)
        fw = max(14.0, min(fw, max(16.0, rw - 24.0)))
        fh = max(12.0, min(fh, max(16.0, rh - 36.0)))

        has_xy = ("x" in item and "y" in item) and item.get("x") is not None and item.get("y") is not None
        if has_xy:
            fx = float(item["x"])
            fy = float(item["y"])
        else:
            sx, sy = slot_positions[idx % len(slot_positions)]
            fx, fy = sx, sy

        # Clamp safely inside room bounds leaving margin for room title header
        fx = max(rx + 8.0, min(fx, rx + rw - fw - 8.0))
        fy = max(ry + 24.0, min(fy, ry + rh - fh - 8.0))
        entry = {
            "type": ftype,
            "label": str(item.get("label") or ftype)[:24],
            "x": round(fx, 1),
            "y": round(fy, 1),
            "w": round(fw, 1),
            "h": round(fh, 1),
        }
        if item.get("rotation") not in (None, "", 0, "0"):
            try:
                entry["rotation"] = (int(item["rotation"]) // 90 * 90) % 360
            except (TypeError, ValueError):
                pass
        normalized.append(entry)
    return normalized


class WorldPackValidator:
    """Validates & repairs any WorldPack v2 bundle into guaranteed-renderable geometry."""

    @staticmethod
    def validate_and_repair(bundle: WorldBundle) -> WorldBundle:
        world = bundle.world
        # Ensure terrain_style is valid
        vm = dict(world.vector_map or {})
        if vm.get("terrain_style") not in VALID_TERRAIN_STYLES:
            vm["terrain_style"] = "coastal" if world.mode == "real" else "atelier"
        world = replace(world, schema_version=WORLDPACK_SCHEMA_VERSION, vector_map=vm)

        # Ensure places have valid coordinates & spread canvas positions
        places = list(bundle.places)
        if not places:
            city_name = str((world.default_city or {}).get("name") or world.name)
            places = [
                PlaceNode(
                    place_id=f"{world.world_id}:home",
                    world_id=world.world_id,
                    city=city_name,
                    name=f"{world.name} · 起点居所",
                    kind="home",
                    indoor_or_outdoor="indoor",
                    lat=float(world.default_center.get("lat", DEFAULT_CENTER_LAT)),
                    lng=float(world.default_center.get("lng", DEFAULT_CENTER_LNG)),
                    canvas_x=0.46,
                    canvas_y=0.46,
                    familiarity_score=1.0,
                    visit_count=1,
                    fog_state="home",
                    backdrop_key="warm_apartment",
                )
            ]

        # De-collide identical canvas_x / canvas_y pins
        used_xy: list[tuple[float, float]] = []
        repaired_places: list[PlaceNode] = []
        default_spots = [(0.46, 0.46), (0.68, 0.34), (0.30, 0.32), (0.68, 0.66), (0.28, 0.64), (0.80, 0.50), (0.20, 0.48)]
        for idx, p in enumerate(places):
            cx, cy = p.canvas_x, p.canvas_y
            if any(abs(cx - ux) < 0.05 and abs(cy - uy) < 0.05 for ux, uy in used_xy):
                cx, cy = default_spots[idx % len(default_spots)]
            used_xy.append((cx, cy))
            lat = p.lat if (-85.0 <= p.lat <= 85.0 and (p.lat != 0.0 or p.lng != 0.0)) else float(world.default_center.get("lat", DEFAULT_CENTER_LAT)) + (idx * 0.004)
            lng = p.lng if (-180.0 <= p.lng <= 180.0 and (p.lat != 0.0 or p.lng != 0.0)) else float(world.default_center.get("lng", DEFAULT_CENTER_LNG)) + (idx * 0.005)
            repaired_places.append(
                replace(
                    p,
                    world_id=world.world_id,
                    lat=round(max(-85.0, min(85.0, lat)), 6),
                    lng=round(max(-180.0, min(180.0, lng)), 6),
                    canvas_x=round(max(0.06, min(0.94, cx)), 4),
                    canvas_y=round(max(0.08, min(0.92, cy)), 4),
                )
            )

        # Validate indoor spaces: non-overlapping room bounds, doorways, and clamped furniture
        repaired_spaces: list[IndoorSpace] = []
        for sp in bundle.indoor_spaces:
            rooms = list(sp.rooms)
            if not rooms:
                rooms = [
                    RoomSpec.from_dict({"room_id": "living_room", "name": "起居客厅", "kind": "living", "icon": "🛋️"}),
                    RoomSpec.from_dict({"room_id": "study_room", "name": "采光书房", "kind": "study", "icon": "📚"}),
                    RoomSpec.from_dict({"room_id": "bedroom", "name": "安静卧室", "kind": "bedroom", "icon": "🛏️"}),
                    RoomSpec.from_dict({"room_id": "kitchen", "name": "暖木餐厨", "kind": "kitchen", "icon": "☕"}),
                ]
            if _rooms_have_overlap_or_out_of_bounds(rooms):
                rooms = auto_pack_floorplan_rooms(rooms)
            else:
                fixed_rooms: list[RoomSpec] = []
                for r in rooms:
                    furn = _normalize_room_furniture(r.furniture, r.kind, r.x, r.y, r.w, r.h)
                    door = r.door or (r.doorways[0] if r.doorways else {"x": r.x + r.w, "y": round(r.y + r.h * 0.45), "orientation": "right", "radius": 26})
                    doorways = r.doorways or [door]
                    fixed_rooms.append(replace(r, furniture=furn, door=door, doorways=doorways))
                rooms = fixed_rooms
            host_pid = sp.place_id if any(p.place_id == sp.place_id for p in repaired_places) else repaired_places[0].place_id
            repaired_spaces.append(replace(sp, world_id=world.world_id, place_id=host_pid, rooms=rooms))

        # Bind primary indoor space to home place
        if repaired_spaces:
            sp0 = repaired_spaces[0]
            repaired_places = [
                replace(p, indoor_space_id=sp0.space_id) if (p.place_id == sp0.place_id and not p.indoor_space_id) else p
                for p in repaired_places
            ]

        # Ensure edges connect all places cleanly from home if none exist
        valid_pids = {p.place_id for p in repaired_places}
        edges = [
            replace(e, world_id=world.world_id)
            for e in bundle.edges
            if e.from_place_id in valid_pids and e.to_place_id in valid_pids and e.from_place_id != e.to_place_id
        ]
        if not edges and len(repaired_places) > 1:
            home_id = repaired_places[0].place_id
            for idx, p in enumerate(repaired_places[1:], 1):
                edges.append(
                    TransitEdge(
                        edge_id=f"edge:{home_id}->{p.place_id}:walk",
                        world_id=world.world_id,
                        from_place_id=home_id,
                        to_place_id=p.place_id,
                        mode="walk",
                        label="漫步路线",
                        duration_min=float(5 + idx * 3),
                    )
                )

        return WorldBundle(
            world=world,
            places=repaired_places,
            indoor_spaces=repaired_spaces,
            edges=edges,
            initial_presence=dict(bundle.initial_presence or {}),
            sample_logs=list(bundle.sample_logs),
            sample_photos=list(bundle.sample_photos),
            sample_memories=list(bundle.sample_memories),
        )


def _persist_generated_world(bundle: WorldBundle, data_worlds_dir: str | Path | None) -> Path | None:
    if data_worlds_dir is None:
        return None
    out_dir = Path(data_worlds_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = re.sub(r"[^A-Za-z0-9_\-]", "_", bundle.world.world_id).strip("_") or "world"
    target = out_dir / f"{safe_slug}.json"
    doc = WorldPackManager.bundle_to_worldpack_v2_dict(bundle)
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


_PERSONA_TEMPLATE_IDS: frozenset[str] = frozenset({
    "jiangnan_courtyard",
    "fantasy_tower",
    "campus_town",
    "coastal_cottage",
    "urban_loft",
    "modern_apartment",
    "mobile_ark",
})


def _hashed_ngram_embed(texts: Sequence[str], dim: int = 256) -> list[list[float]]:
    """Zero-dependency hashed character-bigram/trigram L2-normalized embedder for offline centroid routing."""
    import hashlib
    import math

    out: list[list[float]] = []
    for raw in texts:
        clean = re.sub(r"\s+", " ", str(raw or "").strip().lower())
        vec = [0.0] * dim
        if clean:
            grams: list[str] = []
            # Character bigrams & trigrams (works symmetrically across Chinese, Japanese, English with 0 wordlists)
            compact = clean.replace(" ", "")
            for n in (2, 3):
                for i in range(max(0, len(compact) - n + 1)):
                    grams.append(compact[i : i + n])
            # Whole ASCII tokens for English exemplar fidelity
            for tok in re.findall(r"[a-z]{3,}", clean):
                grams.append(f"w:{tok}")
            for g in grams:
                digest = hashlib.blake2b(g.encode("utf-8"), digest_size=4).digest()
                h = int.from_bytes(digest, "little")
                idx = h % dim
                sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 1e-12:
                inv = 1.0 / norm
                vec = [v * inv for v in vec]
        out.append(vec)
    return out


def _infer_persona_template_id(
    persona_text: str,
    *,
    template_hint: str = "",
    prototype_router: Any | None = None,
    query_vector: Any | None = None,
    embed_fn: Any | None = None,
) -> str:
    """Resolve persona world template via explicit ID or <0.3ms SemanticPrototypeRouter (Fail-Open)."""
    hint = str(template_hint or "").strip().lower()
    if hint in _PERSONA_TEMPLATE_IDS:
        return hint
    direct = str(persona_text or "").strip().lower()
    if direct in _PERSONA_TEMPLATE_IDS:
        return direct
    router = prototype_router
    if router is None and embed_fn is not None and (query_vector is not None or direct):
        from .prototype_router import (
            PERSONA_TEMPLATE_PROTOTYPE_ROUTES,
            get_cached_prototype_router,
        )

        router = get_cached_prototype_router(
            "persona_template.v1",
            PERSONA_TEMPLATE_PROTOTYPE_ROUTES,
            embed_fn,
        )
    if router is not None:
        match = (
            router.match_vector(query_vector)
            if query_vector is not None
            else router.match_text(persona_text, embed_fn=embed_fn)
        )
        if match is not None and match.route in _PERSONA_TEMPLATE_IDS:
            return match.route
    return "modern_apartment"


def _synthesize_fallback_persona_world(
    persona_text: str,
    role_name: str,
    role_id: str,
    presets_dir: str | Path | None,
    *,
    embed_fn: Any | None = None,
    prototype_router: Any | None = None,
) -> WorldBundle:
    """Smart zero-token deterministic persona -> WorldPack v2 fallback."""
    clean_name = (role_name or "").strip() or DEFAULT_ROLE_NAME
    text = (persona_text or "").strip()

    # Route persona across all 7 archetypes via SemanticPrototypeRouter (caller embedder or zero-dep offline ngram centroids)
    eff_router = prototype_router
    eff_embed = embed_fn
    if eff_router is None and eff_embed is None and text:
        from .prototype_router import (
            PERSONA_TEMPLATE_PROTOTYPE_ROUTES,
            get_cached_prototype_router,
        )

        eff_embed = _hashed_ngram_embed
        eff_router = get_cached_prototype_router(
            "persona_template.v1.offline_ngram",
            PERSONA_TEMPLATE_PROTOTYPE_ROUTES,
            eff_embed,
            default_threshold=0.14,
        )
    tpl_id = _infer_persona_template_id(
        text,
        prototype_router=eff_router,
        embed_fn=eff_embed,
    )
    if presets_dir and (Path(presets_dir) / f"{tpl_id}.json").is_file():
        mgr = WorldPackManager(presets_dir)
        base = mgr.load_preset(tpl_id, override_role_id=role_id, override_role_name=clean_name)
        new_wid = new_id("world")
        id_map = {p.place_id: f"{new_wid}:{p.place_id.split(':', 1)[-1]}" for p in base.places}
        space_map = {s.space_id: f"indoor:{new_wid}_{idx}" for idx, s in enumerate(base.indoor_spaces, 1)}
        title_prefix = f"{clean_name}的" if clean_name != DEFAULT_ROLE_NAME else ""
        base_title = base.world.name.split("·")[0].strip()
        world = replace(
            base.world,
            world_id=new_wid,
            template_id=tpl_id,
            role_id=role_id,
            role_name=clean_name,
            name=f"{title_prefix}{base_title}专属世界",
            description=base.world.description,
            tags=list({*base.world.tags, "persona_generated"}),
            created_at=utc_now_iso(),
            updated_at=utc_now_iso(),
        )
        places = [
            replace(
                p,
                place_id=id_map[p.place_id],
                world_id=new_wid,
                indoor_space_id=space_map.get(p.indoor_space_id) if p.indoor_space_id else None,
            )
            for p in base.places
        ]
        spaces = [
            replace(
                s,
                space_id=space_map[s.space_id],
                place_id=id_map.get(s.place_id, places[0].place_id),
                world_id=new_wid,
            )
            for s in base.indoor_spaces
        ]
        edges = [
            replace(
                e,
                edge_id=f"edge:{id_map.get(e.from_place_id, e.from_place_id)}->{id_map.get(e.to_place_id, e.to_place_id)}",
                world_id=new_wid,
                from_place_id=id_map.get(e.from_place_id, e.from_place_id),
                to_place_id=id_map.get(e.to_place_id, e.to_place_id),
            )
            for e in base.edges
        ]
        init_p = dict(base.initial_presence or {})
        init_p["role_id"] = role_id
        if init_p.get("current_place_id") in id_map:
            init_p["current_place_id"] = id_map[init_p["current_place_id"]]
        return WorldPackValidator.validate_and_repair(
            WorldBundle(
                world=world,
                places=places,
                indoor_spaces=spaces,
                edges=edges,
                initial_presence=init_p,
                sample_logs=[],
                sample_photos=[],
                sample_memories=[],
            )
        )

    bundle, _ = WorldPackManager.build_world_from_prompt(
        "温暖安静的专属居所与街区",
        role_id=role_id,
        role_name=clean_name,
    )
    return WorldPackValidator.validate_and_repair(bundle)


async def generate_world_from_persona(
    persona_text: str,
    role_name: str = "",
    llm_callable: Callable[..., Any] | None = None,
    *,
    role_id: str = DEFAULT_ROLE_ID,
    data_worlds_dir: str | Path | None = None,
    persist_dir: str | Path | None = None,
    presets_dir: str | Path | None = None,
    preferred_mode: str | None = None,
    preferred_theme: str | None = None,
    embed_fn: Any | None = None,
    prototype_router: Any | None = None,
) -> dict[str, Any]:
    """Generate a validated ``WorldPack v2`` from character persona text via 1 LLM call (with fallback).

    Persists the generated WorldPack JSON under ``data/worlds/`` so it is reused forever with 0
    recurring token cost.
    """
    clean_persona = (persona_text or "").strip()
    clean_name = (role_name or "").strip() or DEFAULT_ROLE_NAME
    used_llm = False
    fallback_reason = ""
    warnings_list: list[str] = []
    bundle: WorldBundle | None = None
    target_worlds_dir = persist_dir if persist_dir is not None else data_worlds_dir

    if callable(llm_callable) and clean_persona:
        mode_hint = f"\n偏好模式：{preferred_mode}" if preferred_mode in ("real", "custom") else ""
        theme_hint = f"\n偏好主题：{preferred_theme}" if preferred_theme else ""
        user_prompt = (
            f"角色名称：{clean_name}\n"
            f"角色人设与生活设定：\n{clean_persona[:2200]}{mode_hint}{theme_hint}\n\n"
            "请为这位角色一次性量身设计一个完整、充满生活气息的 WorldPack v2 世界与室内平面图，只输出纯 JSON。"
        )
        try:
            raw_res = llm_callable(PERSONA_WORLD_SYSTEM_PROMPT, user_prompt)
            if inspect.isawaitable(raw_res):
                raw_res = await raw_res
            if isinstance(raw_res, Mapping):
                parsed = dict(raw_res)
            else:
                # Support AstrBot LLMResponse (.completion_text / .text) or raw str
                raw_str = getattr(raw_res, "completion_text", None)
                if raw_str is None:
                    raw_str = getattr(raw_res, "text", None)
                if raw_str is None:
                    raw_str = str(raw_res or "")
                parsed = extract_json_object(raw_str)

            # Model IDs are only references within this document, never local storage keys.
            parsed = dict(parsed)
            world_fields = dict(parsed["world"]) if isinstance(parsed.get("world"), Mapping) else {}
            if preferred_mode in ("real", "custom"):
                world_fields["mode"] = preferred_mode
            if preferred_theme:
                world_fields["theme_id"] = preferred_theme
            parsed["world"] = world_fields
            parsed["schema_version"] = WORLDPACK_SCHEMA_VERSION
            bundle = WorldPackManager.parse_bundle_dict(
                parsed,
                override_role_id=role_id,
                override_role_name=clean_name,
            )
            validate_topology(bundle)
            generated = prepare_copy(WorldPackValidator.validate_and_repair(bundle), None)
            bundle = replace(generated, world=replace(generated.world, role_name=clean_name))
            used_llm = True
        except Exception as exc:
            fallback_reason = type(exc).__name__
            warnings_list.append("未能验证生成结果，已采用本地模板。")
            diagnostics.logger.warning("Persona LLM world generation fell back to deterministic builder: %s", type(exc).__name__)
            bundle = None
    elif not callable(llm_callable):
        fallback_reason = "no_llm_configured"

    if bundle is None:
        bundle = await asyncio.to_thread(
            _synthesize_fallback_persona_world, clean_persona,
            clean_name,
            role_id,
            presets_dir,
            embed_fn=embed_fn,
            prototype_router=prototype_router,
        )
        if preferred_mode in ("real", "custom") or preferred_theme:
            bundle = replace(
                bundle,
                world=replace(
                    bundle.world,
                    mode=preferred_mode if preferred_mode in ("real", "custom") else bundle.world.mode,
                    theme_id=preferred_theme or bundle.world.theme_id,
                ),
            )

    saved_path = await asyncio.to_thread(_persist_generated_world, bundle, target_worlds_dir) if target_worlds_dir else None
    saved_str = str(saved_path) if saved_path else ""
    return {
        "bundle": bundle,
        "worldpack": WorldPackManager.bundle_to_worldpack_v2_dict(bundle),
        "used_llm": used_llm,
        "source": "llm" if used_llm else "fallback",
        "fallback_reason": fallback_reason,
        "warnings": warnings_list,
        "saved_path": saved_str,
        "persisted_path": saved_str,
        "summary": (
            f"已根据「{clean_name}」的人设{'由智能模型定制' if used_llm else '智能匹配'}生成专属世界「{bundle.world.name}」，"
            f"含 {len(bundle.places)} 处地点与 {len(bundle.indoor_spaces[0].rooms) if bundle.indoor_spaces else 0} 间室内格局。"
        ),
    }


def design_floorplan_rooms(
    space_name: str,
    rooms_input: str | list[Mapping[str, Any]],
    *,
    description: str = "",
    existing_space: IndoorSpace | None = None,
    world_id: str = "",
    place_id: str = "",
    theme: str = "muji_paper",
    append_if_single: bool = True,
) -> IndoorSpace:
    """Create or update an ``IndoorSpace`` from natural-language/LLM room specs with auto layout."""
    if isinstance(rooms_input, str):
        text = rooms_input.strip()
        fence = re.search(r"```(?:json)?\s*([\[{][\s\S]*[\]}])\s*```", text, re.IGNORECASE)
        if fence:
            text = fence.group(1).strip()
        parsed_raw = json.loads(text)
        if isinstance(parsed_raw, dict) and isinstance(parsed_raw.get("rooms"), list):
            raw_list = parsed_raw["rooms"]
        elif isinstance(parsed_raw, list):
            raw_list = parsed_raw
        elif isinstance(parsed_raw, dict):
            raw_list = [parsed_raw]
        else:
            raise ValueError("rooms_json 必须是房间列表或房间对象。")
    elif isinstance(rooms_input, list):
        raw_list = list(rooms_input)
    else:
        raise ValueError("rooms_json 格式无效。")

    new_rooms = [RoomSpec.from_dict(dict(item)) for item in raw_list if isinstance(item, Mapping)]
    if not new_rooms:
        raise ValueError("请至少提供 1 个有效房间。")

    # If caller passes 1-2 new rooms on an existing floorplan with unique names, merge gracefully!
    if existing_space is not None and append_if_single and len(new_rooms) <= 2:
        existing_ids = {r.room_id for r in existing_space.rooms}
        existing_names = {r.name for r in existing_space.rooms}
        if not any(r.room_id in existing_ids or r.name in existing_names for r in new_rooms) and len(existing_space.rooms) + len(new_rooms) <= 8:
            merged_rooms = auto_pack_floorplan_rooms([*existing_space.rooms, *new_rooms])
            return replace(
                existing_space,
                name=(space_name or existing_space.name).strip(),
                subtitle=(description or existing_space.subtitle).strip(),
                rooms=merged_rooms,
            )

    if _rooms_have_overlap_or_out_of_bounds(new_rooms):
        final_rooms = auto_pack_floorplan_rooms(new_rooms)
    else:
        final_rooms = [
            replace(
                r,
                furniture=_normalize_room_furniture(r.furniture, r.kind, r.x, r.y, r.w, r.h),
                door=r.door or (r.doorways[0] if r.doorways else {"x": r.x + r.w, "y": round(r.y + r.h * 0.45), "orientation": "right", "radius": 26}),
                doorways=r.doorways or [r.door or {"x": r.x + r.w, "y": round(r.y + r.h * 0.45), "orientation": "right", "radius": 26}],
            )
            for r in new_rooms
        ]

    return IndoorSpace(
        space_id=existing_space.space_id if existing_space else new_id("indoor"),
        place_id=place_id or (existing_space.place_id if existing_space else ""),
        world_id=world_id or (existing_space.world_id if existing_space else ""),
        name=(space_name or (existing_space.name if existing_space else "定制室内空间")).strip(),
        subtitle=(description or (existing_space.subtitle if existing_space else f"定制 {len(final_rooms)} 室格局")).strip(),
        theme=existing_space.theme if existing_space else theme,
        exterior_label=existing_space.exterior_label if existing_space else "窗外风景",
        backdrop_mode="vector",
        rooms=final_rooms,
    )
