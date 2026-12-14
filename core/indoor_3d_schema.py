"""Unified 2D Room Schema, Atomic Co-Building Engine, Autonomy Gate & Blueprint Codec.

Pure ``core/`` module (ZERO AstrBot imports):
- 100% backward compatible with existing ``IndoorSpace`` / ``RoomSpec`` (640x440, 21 legacy types)
- Full 70+ item architectural furniture catalog
- Non-destructive atomic co-build operations (``place_item``, ``move_item``, ``rotate_item``,
  ``remove_item``, ``set_lighting``, ``set_room_style``, ``paint_surface``)
  with optimistic ``base_rev`` concurrency and bounds/door-clearance clamping
- User-approved Bot autonomy gate distinguishing cozy micro-surprises from major edits
- Compact 4-12 KB sanitized blueprint export/import for QQ-group sharing
"""

from __future__ import annotations

import base64
import copy
import gzip
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .world_models import (
    DEFAULT_VIEWBOX_H,
    DEFAULT_VIEWBOX_W,
    VALID_FLOORING_MATERIALS,
    IndoorSpace,
    RoomSpec,
    new_id,
    utc_now_iso,
)

# ----------------------------------------------------------------- Constants

VALID_RENDER_MODES: tuple[str, ...] = ("2d", "3d", "voxel")
DEFAULT_RENDER_MODE: str = "2d"

VALID_WALL_DISPLAY_MODES: tuple[str, ...] = ("full", "cutaway", "low")
DEFAULT_WALL_DISPLAY_MODE: str = "cutaway"

VALID_FLOOR_STACK_MODES: tuple[str, ...] = ("single", "translucent", "solid")
DEFAULT_FLOOR_STACK_MODE: str = "single"

VALID_ROOF_STYLES: tuple[str, ...] = ("none", "flat", "gable", "hipped")
DEFAULT_ROOF_STYLE: str = "none"

SURFACE_MATERIAL_IDS: frozenset[str] = frozenset({
    # Wall finishes
    "plaster",
    "plaster_cream",
    "sage_plaster",
    "terracotta_plaster",
    "warm_brick",
    "white_brick",
    "wood_panel",
    "cedar_siding",
    "siding",
    "ceramic_tile",
    "subway_tile",
    "wallpaper",
    "wallpaper_sage",
    "wallpaper_floral",
    "wallpaper_stripe",
    "concrete",
    "shoji_paper",
    "slate_stone",
    # Floor finishes (superset of VALID_FLOORING_MATERIALS)
    "oak_plank",
    "walnut_plank",
    "herringbone",
    "slate_tile",
    "tatami",
    "terrazzo",
    "woven_rug",
    "marble_tile",
    "checkerboard",
})
_SAFE_MAT_ID_RE = re.compile(r"^[A-Za-z0-9_#:-]{1,48}$")
_SAFE_SURFACE_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

VALID_HOUSE_STYLES: tuple[str, ...] = (
    "",
    "classic",
    "cabin",
    "coastal",
    "french",
    "loft",
    "washitsu",
)

VALID_AMBIENT_PRESETS: tuple[str, ...] = (
    "auto",
    "morning",
    "sunny",
    "golden",
    "cozy_lamp",
    "night_warm",
    "moonlight",
    "rainy_soft",
)

VALID_SURFACES: frozenset[str] = frozenset({"floor", "wall", "tabletop", "ceiling", "rug"})
VALID_ACTORS: frozenset[str] = frozenset({"user", "bot"})

MAX_VOXEL_BLOCKS_PER_SPACE: int = 4096
MAX_VOXEL_BLOCKS_PER_CALL: int = 256
MAX_VOXEL_MICRO_SURPRISE: int = 16
COURTYARD_VOXEL_MARGIN: int = 24
MAX_ROOM_FURNITURE: int = 64
MAX_HISTORY_REVISIONS_PER_SPACE: int = 20
DEFAULT_VOXEL_GRID_UNIT_M: float = 0.25
DEFAULT_VOXEL_BOUNDS: tuple[int, int, int] = (32, 16, 24)

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

HOUSE_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "classic": {
        "label": "经典暖木 · Classic",
        "theme": "muji_paper",
        "flooring": "oak_plank",
        "palette": {
            "wall": "#F5EFE6",
            "floor": "#C8A17A",
            "wood": "#8B6240",
            "accent": "#C97B5A",
            "fabric": "#E6D7C3",
            "glow": "#FFD99B",
        },
    },
    "cabin": {
        "label": "林间原木小屋 · Cabin",
        "theme": "dusk_amber",
        "flooring": "oak_plank",
        "palette": {
            "wall": "#E8D5BD",
            "floor": "#9E6E46",
            "wood": "#6E4427",
            "accent": "#B85D3B",
            "fabric": "#D9B99B",
            "glow": "#FFC570",
        },
    },
    "coastal": {
        "label": "海风白砂 · Coastal",
        "theme": "courtyard_sage",
        "flooring": "herringbone",
        "palette": {
            "wall": "#F4F8FA",
            "floor": "#D6C5A9",
            "wood": "#B59A78",
            "accent": "#5A9BB5",
            "fabric": "#DDEBF0",
            "glow": "#FFE7B8",
        },
    },
    "french": {
        "label": "法式奶油奶油风 · French",
        "theme": "classical_copper",
        "flooring": "herringbone",
        "palette": {
            "wall": "#FAF4EC",
            "floor": "#D8BC98",
            "wood": "#9B7B5C",
            "accent": "#C68B83",
            "fabric": "#EFE3D8",
            "glow": "#FFE0A8",
        },
    },
    "loft": {
        "label": "都市复式 · Loft",
        "theme": "starlight_blueprint",
        "flooring": "slate_tile",
        "palette": {
            "wall": "#E3DFDA",
            "floor": "#7D7A76",
            "wood": "#6E523C",
            "accent": "#C46D45",
            "fabric": "#B8BDC4",
            "glow": "#FFD08A",
        },
    },
    "washitsu": {
        "label": "和风茶室 · Washitsu",
        "theme": "courtyard_sage",
        "flooring": "tatami",
        "palette": {
            "wall": "#EFE9DC",
            "floor": "#C8BE8C",
            "wood": "#7A5838",
            "accent": "#6E8B6B",
            "fabric": "#E2DCCB",
            "glow": "#FFE0A3",
        },
    },
}

DEFAULT_PALETTE: dict[str, str] = dict(HOUSE_STYLE_PRESETS["classic"]["palette"])

DEFAULT_LIGHTING: dict[str, Any] = {
    "ambient_preset": "auto",
    "lamps_on": True,
    "curtain_open": True,
    "window_view": "auto",
}

# Voxel material dictionary (shared between backend schema, PIL renderer & Three.js InstancedMesh)
VOXEL_MATERIALS: dict[int, dict[str, Any]] = {
    1: {"name": "warm_oak", "color": "#C6976A", "emissive": False},
    2: {"name": "birch_wood", "color": "#E2C8A5", "emissive": False},
    3: {"name": "dark_walnut", "color": "#6E4B32", "emissive": False},
    4: {"name": "plaster_cream", "color": "#F4EDE2", "emissive": False},
    5: {"name": "warm_brick", "color": "#B8664B", "emissive": False},
    6: {"name": "slate_stone", "color": "#6F747A", "emissive": False},
    7: {"name": "ceramic_white", "color": "#F7F8FA", "emissive": False},
    8: {"name": "sage_leaf", "color": "#6F9B6E", "emissive": False},
    9: {"name": "sakura_petal", "color": "#F0B6C6", "emissive": False},
    10: {"name": "coastal_blue", "color": "#6CA6C1", "emissive": False},
    11: {"name": "cozy_wool", "color": "#DFC5AE", "emissive": False},
    12: {"name": "terracotta", "color": "#C77554", "emissive": False},
    13: {"name": "glass_pane", "color": "#BFE3F2", "emissive": False},
    14: {"name": "warm_lamp", "color": "#FFE19C", "emissive": True},
    15: {"name": "fairy_glow", "color": "#FFF0B8", "emissive": True},
    16: {"name": "fireplace_ember", "color": "#FF7E47", "emissive": True},
    17: {"name": "screen_glow", "color": "#89C9FF", "emissive": True},
    18: {"name": "lantern", "color": "#FFC266", "emissive": True},
    19: {"name": "water_crystal", "color": "#6ED8E8", "emissive": True},
    20: {"name": "tatami_straw", "color": "#CBBF8A", "emissive": False},
}

VOXEL_MATERIAL_NAME_TO_ID: dict[str, int] = {
    meta["name"]: mid for mid, meta in VOXEL_MATERIALS.items()
}


# ------------------------------------------------ 70+ Furniture Catalog (v2.8)


def _fspec(
    zh: str,
    en: str,
    cat: str,
    w: float,
    h: float,
    *,
    surface: str = "floor",
    wall_anchored: bool = False,
    elevation: float = 0.0,
    height_m: float = 0.9,
    micro: bool = False,
    color: str = "#B68A62",
) -> dict[str, Any]:
    return {
        "zh": zh,
        "en": en,
        "category": cat,
        "w": float(w),
        "h": float(h),
        "surface": surface,
        "wall_anchored": wall_anchored,
        "elevation": float(elevation),
        "height_m": float(height_m),
        "is_micro_decor": micro,
        "color": color,
    }


FURNITURE_CATALOG_V280: dict[str, dict[str, Any]] = {
    # Bedrooms
    "bed": _fspec("单人床", "bed", "bedroom", 88, 66, height_m=0.75, color="#D9C5B2"),
    "double_bed": _fspec("双人床", "double bed", "bedroom", 118, 86, height_m=0.8, color="#DEC8B4"),
    "bunk_bed": _fspec("上下铺床", "bunk bed", "bedroom", 92, 62, wall_anchored=True, height_m=1.9, color="#B0845C"),
    "nightstand": _fspec("床头柜", "nightstand", "bedroom", 32, 30, wall_anchored=True, height_m=0.55, color="#A87A54"),
    "wardrobe": _fspec("衣柜", "wardrobe", "bedroom", 76, 36, wall_anchored=True, height_m=2.0, color="#8D6545"),
    "cabinet": _fspec("储物高柜", "tall cabinet", "living", 74, 34, wall_anchored=True, height_m=1.88, color="#8E6848"),
    "vanity": _fspec("梳妆台", "vanity table", "bedroom", 68, 36, wall_anchored=True, height_m=1.35, color="#D4B094"),
    "hammock": _fspec("吊床", "hammock", "bedroom", 96, 44, height_m=0.95, color="#D9C7A3"),
    # Study / Music / Hobby
    "desk": _fspec("书桌", "desk", "study", 92, 46, wall_anchored=True, height_m=0.76, color="#9C714C"),
    "study_desk": _fspec("学习书桌", "study desk", "study", 98, 48, wall_anchored=True, height_m=0.78, color="#A47952"),
    "gaming_desk": _fspec("电竞桌面", "gaming desk", "study", 104, 50, wall_anchored=True, height_m=0.82, color="#556173"),
    "piano": _fspec("钢琴", "piano", "music", 88, 52, wall_anchored=True, height_m=1.18, color="#3A3636"),
    "grand_piano": _fspec("三角钢琴", "grand piano", "music", 104, 78, height_m=1.02, color="#333030"),
    "upright_piano": _fspec("立式钢琴", "upright piano", "music", 82, 36, wall_anchored=True, height_m=1.25, color="#493932"),
    "piano_bench": _fspec("琴凳", "piano bench", "music", 42, 22, height_m=0.48, color="#4A3F3B"),
    "piano_stool": _fspec("钢琴凳", "piano stool", "music", 38, 24, height_m=0.48, color="#4A3F3B"),
    "bookshelf": _fspec("书架", "bookshelf", "study", 96, 30, wall_anchored=True, height_m=1.95, color="#8C623F"),
    "easel": _fspec("画架", "art easel", "study", 42, 40, height_m=1.55, color="#C29463"),
    "telescope": _fspec("望远镜", "telescope", "study", 38, 34, height_m=1.35, color="#C29B59"),
    "sewing_table": _fspec("缝纫台", "sewing table", "study", 68, 40, wall_anchored=True, height_m=0.78, color="#B28460"),
    "vinyl_player": _fspec("黑胶唱机", "vinyl turntable", "music", 42, 32, height_m=0.75, micro=True, color="#73503A"),
    "guitar_stand": _fspec("吉他架", "guitar stand", "music", 28, 28, height_m=1.05, micro=True, color="#B87642"),
    "aquarium": _fspec("水族箱", "aquarium", "study", 76, 32, wall_anchored=True, height_m=1.15, color="#67B7CC"),
    "alchemy_desk": _fspec("炼金实验台", "alchemy desk", "study", 94, 46, wall_anchored=True, height_m=0.9, color="#6F597A"),
    # Living / Lounge
    "sofa": _fspec("沙发", "sofa", "living", 118, 46, height_m=0.82, color="#C99B78"),
    "l_sofa": _fspec("L型沙发", "L-shaped sofa", "living", 132, 86, height_m=0.82, color="#C79976"),
    "armchair": _fspec("扶手椅", "armchair", "living", 46, 44, height_m=0.82, color="#C28D6C"),
    "chair": _fspec("木椅", "chair", "living", 32, 32, height_m=0.8, color="#A87D55"),
    "rocking_chair": _fspec("摇椅", "rocking chair", "living", 48, 46, height_m=0.92, color="#9C6F49"),
    "coffee_table": _fspec("咖啡茶几", "coffee table", "living", 74, 42, height_m=0.44, color="#A77A52"),
    "rug": _fspec("编织地毯", "woven rug", "living", 138, 92, surface="rug", height_m=0.03, color="#E2D2BC"),
    "tv_console": _fspec("电视柜", "TV console", "living", 108, 32, wall_anchored=True, height_m=0.62, color="#7C5A40"),
    "fireplace": _fspec("壁炉", "fireplace", "living", 92, 38, wall_anchored=True, height_m=1.25, color="#A8614B"),
    "lamp": _fspec("暖光灯", "warm lamp", "living", 26, 26, height_m=1.35, micro=True, color="#F2C97D"),
    "floor_lamp": _fspec("落地灯", "floor lamp", "living", 28, 28, height_m=1.6, micro=True, color="#F2CC82"),
    "desk_lamp": _fspec("护眼台灯", "desk lamp", "living", 20, 20, surface="tabletop", elevation=0.76, height_m=0.4, micro=True, color="#F5D38C"),
    "fairy_lights": _fspec("星光串灯", "fairy lights", "living", 78, 16, surface="wall", wall_anchored=True, elevation=1.8, height_m=0.3, micro=True, color="#FFE694"),
    "curtains": _fspec("柔纱窗帘", "curtains", "living", 88, 16, surface="wall", wall_anchored=True, elevation=0.4, height_m=2.0, micro=True, color="#EDE4D5"),
    "window": _fspec("观景窗", "window", "living", 86, 16, surface="wall", wall_anchored=True, elevation=0.9, height_m=1.2, color="#B7DCEB"),
    "wall_clock": _fspec("挂钟", "wall clock", "living", 24, 14, surface="wall", wall_anchored=True, elevation=1.7, height_m=0.35, micro=True, color="#C89F66"),
    "mirror": _fspec("全身镜", "mirror", "living", 38, 20, wall_anchored=True, height_m=1.7, micro=True, color="#C7DCE3"),
    "photo_frame": _fspec("回忆相框", "photo frame", "living", 32, 14, surface="wall", wall_anchored=True, elevation=1.45, height_m=0.42, micro=True, color="#D8A76E"),
    "poster": _fspec("装饰画海报", "framed poster", "living", 42, 14, surface="wall", wall_anchored=True, elevation=1.45, height_m=0.6, micro=True, color="#D9987B"),
    "cat_tree": _fspec("猫爬架", "cat tree", "living", 44, 44, height_m=1.45, color="#D4BE9E"),
    "pet_bed": _fspec("宠物窝", "pet bed", "living", 38, 32, height_m=0.22, micro=True, color="#D9B496"),
    # Kitchen / Dining / Cafe
    "dining_table": _fspec("餐桌", "dining table", "dining", 104, 62, height_m=0.76, color="#A87C52"),
    "cafe_table": _fspec("咖啡圆桌", "cafe table", "dining", 50, 50, height_m=0.74, color="#B0845A"),
    "round_table": _fspec("圆桌", "round table", "dining", 52, 52, height_m=0.74, color="#B0845A"),
    "bar_counter": _fspec("吧台", "bar counter", "dining", 128, 38, height_m=1.02, color="#7D5A3F"),
    "coffee_bar": _fspec("手冲咖啡吧", "coffee bar", "dining", 136, 40, height_m=1.0, color="#7F5B40"),
    "kitchen_counter": _fspec("橱柜操作台", "kitchen counter", "dining", 124, 38, wall_anchored=True, height_m=0.9, color="#D8CFC2"),
    "counter": _fspec("操作台", "counter", "dining", 112, 38, wall_anchored=True, height_m=0.9, color="#CFC5B7"),
    "espresso_machine": _fspec("意式咖啡机", "espresso machine", "dining", 28, 24, surface="tabletop", elevation=0.9, height_m=0.38, micro=True, color="#6B6D72"),
    "fridge": _fspec("冰箱", "refrigerator", "dining", 46, 44, wall_anchored=True, height_m=1.85, color="#DFE6EA"),
    "stove": _fspec("炉灶", "cooking stove", "dining", 54, 42, wall_anchored=True, height_m=0.9, color="#5C5F66"),
    "kitchen_sink": _fspec("厨房水槽", "kitchen sink", "dining", 58, 40, wall_anchored=True, height_m=0.9, color="#C8D2D9"),
    "pastry_case": _fspec("甜品展示柜", "pastry display case", "dining", 86, 42, height_m=1.18, color="#E6C9A8"),
    "tea_table": _fspec("矮茶桌", "tea table", "dining", 72, 44, height_m=0.4, color="#9C714B"),
    "kotatsu": _fspec("暖桌被炉", "kotatsu", "dining", 78, 68, height_m=0.42, color="#C97C63"),
    "hot_drink": _fspec("热茶/手冲杯", "steaming hot drink", "dining", 18, 18, surface="tabletop", elevation=0.75, height_m=0.16, micro=True, color="#D98A56"),
    "flower_vase": _fspec("鲜花花瓶", "flower vase", "dining", 20, 20, surface="tabletop", elevation=0.75, height_m=0.32, micro=True, color="#E0949E"),
    "cake_stand": _fspec("点心蛋糕架", "cake stand", "dining", 24, 24, surface="tabletop", elevation=0.75, height_m=0.28, micro=True, color="#F2D2B6"),
    # Plants / Outdoor / Diorama / Venues
    "plant": _fspec("室内绿植", "potted plant", "plant", 30, 30, height_m=0.95, micro=True, color="#6D9B6B"),
    "potted_plant": _fspec("盆栽植物", "potted plant", "plant", 30, 30, height_m=0.95, micro=True, color="#6D9B6B"),
    "monstera": _fspec("龟背竹", "monstera plant", "plant", 36, 36, height_m=1.15, micro=True, color="#5A8F5E"),
    "bonsai": _fspec("松柏盆景", "bonsai tree", "plant", 26, 26, surface="tabletop", elevation=0.74, height_m=0.4, micro=True, color="#5B8554"),
    "hanging_plant": _fspec("垂吊绿萝", "hanging plant", "plant", 26, 26, surface="ceiling", elevation=2.1, height_m=0.6, micro=True, color="#73A36F"),
    "flower_box": _fspec("窗台花箱", "window flower box", "plant", 64, 24, wall_anchored=True, height_m=0.45, micro=True, color="#D98C8C"),
    "sakura_tree": _fspec("樱花树", "sakura tree", "outdoor", 72, 72, height_m=2.6, color="#F0B8C8"),
    "pine_tree": _fspec("松树", "pine tree", "outdoor", 64, 64, height_m=2.8, color="#4F7956"),
    "street_lamp": _fspec("街灯", "street lamp", "outdoor", 26, 26, height_m=2.5, color="#E8C67A"),
    "park_bench": _fspec("木质长椅", "park bench", "outdoor", 86, 34, height_m=0.82, color="#9C714B"),
    "bench": _fspec("长椅", "bench", "outdoor", 96, 32, height_m=0.52, color="#9C714B"),
    "fountain": _fspec("喷泉", "fountain", "outdoor", 76, 76, height_m=1.25, color="#8FC6D8"),
    "mini_cottage": _fspec("微缩木屋", "mini cottage", "diorama", 68, 56, height_m=1.5, color="#D6A980"),
    "mini_tower": _fspec("微缩钟塔", "mini tower", "diorama", 52, 52, height_m=2.4, color="#BFA894"),
    "bridge": _fspec("小木桥", "wooden bridge", "diorama", 92, 40, height_m=0.6, color="#A87E56"),
    "pond": _fspec("水池", "garden pond", "diorama", 96, 68, surface="rug", height_m=0.05, color="#7AC2D6"),
    "stage": _fspec("演奏舞台", "performance stage", "venue", 196, 92, surface="rug", height_m=0.3, color="#B8895C"),
    "display_shelf": _fspec("陈列展架", "display shelf", "venue", 96, 34, wall_anchored=True, height_m=1.65, color="#9A724E"),
    # Bath / Utility
    "bathtub": _fspec("浴缸", "bathtub", "bath", 92, 48, wall_anchored=True, height_m=0.62, color="#EFF3F5"),
    "shower": _fspec("淋浴房", "shower cabin", "bath", 58, 58, wall_anchored=True, height_m=2.1, color="#D4E8F0"),
    "sink_vanity": _fspec("洗手台", "bathroom sink vanity", "bath", 62, 36, wall_anchored=True, height_m=0.86, color="#E4EAEB"),
    "washing_machine": _fspec("洗衣机", "washing machine", "utility", 44, 44, wall_anchored=True, height_m=0.85, color="#E3E8EC"),
    "shoe_rack": _fspec("鞋柜", "shoe rack", "utility", 64, 28, wall_anchored=True, height_m=0.92, color="#A87D57"),
    "coat_rack": _fspec("衣帽架", "coat rack", "utility", 32, 32, height_m=1.75, micro=True, color="#8D6545"),
    "luggage": _fspec("行李箱", "luggage suitcase", "utility", 38, 26, height_m=0.58, micro=True, color="#B87654"),
}

ALL_FURNITURE_TYPES_V280: frozenset[str] = frozenset(FURNITURE_CATALOG_V280.keys())

MICRO_SURPRISE_ITEM_TYPES: frozenset[str] = frozenset(
    k for k, v in FURNITURE_CATALOG_V280.items() if v.get("is_micro_decor")
)

WALL_ANCHORED_ITEM_TYPES: frozenset[str] = frozenset(
    k for k, v in FURNITURE_CATALOG_V280.items() if v.get("wall_anchored")
)

# Common aliases -> canonical catalog keys
_FURNITURE_TYPE_ALIASES: dict[str, str] = {
    "table": "coffee_table",
    "side_table": "nightstand",
    "bedside_table": "nightstand",
    "couch": "sofa",
    "sectional_sofa": "l_sofa",
    "bookcase": "bookshelf",
    "shelf": "bookshelf",
    "cupboard": "cabinet",
    "closet": "wardrobe",
    "tv": "tv_console",
    "television": "tv_console",
    "tv_stand": "tv_console",
    "carpet": "rug",
    "mat": "rug",
    "curtain": "curtains",
    "flower": "flower_vase",
    "vase": "flower_vase",
    "mug": "hot_drink",
    "tea": "hot_drink",
    "coffee": "hot_drink",
    "cup": "hot_drink",
    "cake": "cake_stand",
    "clock": "wall_clock",
    "frame": "photo_frame",
    "picture": "photo_frame",
    "painting": "poster",
    "guitar": "guitar_stand",
    "record_player": "vinyl_player",
    "turntable": "vinyl_player",
    "refrigerator": "fridge",
    "sink": "kitchen_sink",
    "coffee_machine": "espresso_machine",
    "washer": "washing_machine",
    "suitcase": "luggage",
    "cat_tower": "cat_tree",
    "light": "lamp",
    "string_lights": "fairy_lights",
}


# ------------------------------------------------ Normalization Helpers


def normalize_render_mode(raw: Any) -> str:
    val = str(raw or DEFAULT_RENDER_MODE).strip().lower()
    return val if val in VALID_RENDER_MODES else DEFAULT_RENDER_MODE


def normalize_house_style(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_HOUSE_STYLES else ""


def normalize_wall_display_mode(raw: Any) -> str:
    val = str(raw or DEFAULT_WALL_DISPLAY_MODE).strip().lower()
    aliases = {"up": "full", "auto": "cutaway", "down": "low"}
    val = aliases.get(val, val)
    return val if val in VALID_WALL_DISPLAY_MODES else DEFAULT_WALL_DISPLAY_MODE


def normalize_floor_stack_mode(raw: Any) -> str:
    val = str(raw or DEFAULT_FLOOR_STACK_MODE).strip().lower()
    return val if val in VALID_FLOOR_STACK_MODES else DEFAULT_FLOOR_STACK_MODE


def normalize_roof_style(raw: Any) -> str:
    val = str(raw or DEFAULT_ROOF_STYLE).strip().lower()
    return val if val in VALID_ROOF_STYLES else DEFAULT_ROOF_STYLE


def normalize_surface_material_id(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if _HEX_COLOR_RE.match(val):
        return val.upper()
    low = val.lower().replace(" ", "_")
    if low in SURFACE_MATERIAL_IDS or low in VALID_FLOORING_MATERIALS:
        return low
    if _SAFE_MAT_ID_RE.fullmatch(val):
        return val[:48]
    return ""


def normalize_surface_materials(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ck = str(k or "").strip()[:64]
        cv = normalize_surface_material_id(v)
        if ck and cv and _SAFE_SURFACE_KEY_RE.fullmatch(ck):
            out[ck] = cv
    return out


def normalize_hex_color(raw: Any, fallback: str) -> str:
    val = str(raw or "").strip()
    if _HEX_COLOR_RE.match(val):
        return val.upper()
    if len(val) == 6 and all(c in "0123456789abcdefABCDEF" for c in val):
        return f"#{val.upper()}"
    return fallback


def normalize_palette(raw: Any, *, house_style: str = "") -> dict[str, str]:
    style_key = normalize_house_style(house_style)
    base = dict(HOUSE_STYLE_PRESETS.get(style_key, {}).get("palette") or DEFAULT_PALETTE)
    if not isinstance(raw, Mapping):
        return base
    out: dict[str, str] = {}
    for key, default_hex in base.items():
        out[key] = normalize_hex_color(raw.get(key), default_hex)
    return out


def normalize_lighting(raw: Any) -> dict[str, Any]:
    src = dict(raw) if isinstance(raw, Mapping) else {}
    preset = str(src.get("ambient_preset") or src.get("preset") or "auto").strip().lower()
    if preset not in VALID_AMBIENT_PRESETS:
        preset = "auto"
    lamps_raw = src.get("lamps_on", src.get("lamp_on", True))
    curtain_raw = src.get("curtain_open", True)
    window_view = str(src.get("window_view") or "auto").strip()[:48] or "auto"
    return {
        "ambient_preset": preset,
        "lamps_on": bool(lamps_raw),
        "curtain_open": bool(curtain_raw),
        "window_view": window_view,
    }


def normalize_furniture_type(raw: Any) -> str:
    val = str(raw or "desk").strip().lower().replace("-", "_").replace(" ", "_")
    if val in FURNITURE_CATALOG_V280:
        return val
    mapped = _FURNITURE_TYPE_ALIASES.get(val)
    if mapped and mapped in FURNITURE_CATALOG_V280:
        return mapped
    return "desk"


def normalize_voxel_material(raw: Any) -> int:
    if isinstance(raw, int) and raw in VOXEL_MATERIALS:
        return raw
    if isinstance(raw, float) and int(raw) in VOXEL_MATERIALS:
        return int(raw)
    text = str(raw or "").strip().lower()
    if text.isdigit() and int(text) in VOXEL_MATERIALS:
        return int(text)
    if text in VOXEL_MATERIAL_NAME_TO_ID:
        return VOXEL_MATERIAL_NAME_TO_ID[text]
    if _HEX_COLOR_RE.match(text):
        return _nearest_voxel_material_for_hex(text)
    return 1


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (198, 151, 106)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _nearest_voxel_material_for_hex(hex_color: str) -> int:
    r, g, b = _hex_to_rgb(hex_color)
    best_id = 1
    best_dist = 10**9
    for mid, meta in VOXEL_MATERIALS.items():
        mr, mg, mb = _hex_to_rgb(meta["color"])
        d = (r - mr) ** 2 + (g - mg) ** 2 + (b - mb) ** 2
        if d < best_dist:
            best_dist = d
            best_id = mid
    return best_id


def normalize_voxels(raw: Any) -> dict[str, Any]:
    """Normalize bounded voxel grid (``{grid_unit_m, bounds, blocks}``; hard cap 4096 blocks)."""
    if not isinstance(raw, Mapping):
        return {
            "grid_unit_m": DEFAULT_VOXEL_GRID_UNIT_M,
            "bounds": list(DEFAULT_VOXEL_BOUNDS),
            "blocks": [],
        }
    try:
        grid_unit = float(raw.get("grid_unit_m", DEFAULT_VOXEL_GRID_UNIT_M))
    except (TypeError, ValueError):
        grid_unit = DEFAULT_VOXEL_GRID_UNIT_M
    grid_unit = round(max(0.1, min(1.0, grid_unit)), 3)

    raw_bounds = raw.get("bounds")
    if isinstance(raw_bounds, (list, tuple)) and len(raw_bounds) >= 3:
        try:
            bw = max(4, min(64, int(raw_bounds[0])))
            bh = max(4, min(32, int(raw_bounds[1])))
            bd = max(4, min(64, int(raw_bounds[2])))
            bounds = [bw, bh, bd]
        except (TypeError, ValueError):
            bounds = list(DEFAULT_VOXEL_BOUNDS)
    else:
        bounds = list(DEFAULT_VOXEL_BOUNDS)

    block_map: dict[tuple[int, int, int], int] = {}
    raw_blocks = raw.get("blocks")
    if isinstance(raw_blocks, list):
        for entry in raw_blocks:
            if len(block_map) >= MAX_VOXEL_BLOCKS_PER_SPACE:
                break
            x = y = z = None
            mat_raw: Any = 1
            if isinstance(entry, (list, tuple)) and len(entry) >= 4:
                x, y, z, mat_raw = entry[0], entry[1], entry[2], entry[3]
            elif isinstance(entry, Mapping):
                x = entry.get("x")
                y = entry.get("y")
                z = entry.get("z")
                mat_raw = entry.get("mat_id", entry.get("material", entry.get("color", 1)))
            else:
                continue
            try:
                ix, iy, iz = int(x), int(y), int(z)
            except (TypeError, ValueError):
                continue
            if (
                -COURTYARD_VOXEL_MARGIN <= ix < bounds[0] + COURTYARD_VOXEL_MARGIN
                and 0 <= iy < bounds[1]
                and -COURTYARD_VOXEL_MARGIN <= iz < bounds[2] + COURTYARD_VOXEL_MARGIN
            ):
                block_map[(ix, iy, iz)] = normalize_voxel_material(mat_raw)

    blocks = [[x, y, z, mid] for (x, y, z), mid in block_map.items()]
    return {
        "grid_unit_m": grid_unit,
        "bounds": bounds,
        "blocks": blocks,
    }


def normalize_furniture_item(
    item: Mapping[str, Any],
    *,
    room: RoomSpec | None = None,
    default_actor: str = "user",
) -> dict[str, Any]:
    """Normalize one furniture item preserving 100% of legacy fields + v2.8 3D metadata."""
    f_type = normalize_furniture_type(item.get("type"))
    spec = FURNITURE_CATALOG_V280[f_type]
    item_id = str(item.get("item_id") or item.get("id") or "").strip()[:48] or new_id("itm")
    label = str(item.get("label") or spec["zh"]).strip()[:36] or spec["zh"]

    rx = float(room.x) if room is not None else 24.0
    ry = float(room.y) if room is not None else 38.0
    rw = float(room.w) if room is not None else DEFAULT_VIEWBOX_W - 48.0
    rh = float(room.h) if room is not None else DEFAULT_VIEWBOX_H - 76.0

    try:
        fw = float(item.get("w", spec["w"]))
    except (TypeError, ValueError):
        fw = spec["w"]
    try:
        fh = float(item.get("h", spec["h"]))
    except (TypeError, ValueError):
        fh = spec["h"]
    fw = round(max(14.0, min(max(16.0, rw - 8.0), fw)), 1)
    fh = round(max(14.0, min(max(16.0, rh - 8.0), fh)), 1)

    try:
        fx = float(item.get("x", rx + max(8.0, (rw - fw) * 0.5)))
    except (TypeError, ValueError):
        fx = rx + 12.0
    try:
        fy = float(item.get("y", ry + max(8.0, (rh - fh) * 0.5)))
    except (TypeError, ValueError):
        fy = ry + 12.0

    fx = round(max(rx + 4.0, min(rx + rw - fw - 4.0, fx)), 1)
    fy = round(max(ry + 4.0, min(ry + rh - fh - 4.0, fy)), 1)

    try:
        rot = (int(float(item.get("rotation", 0) or 0)) // 90 * 90) % 360
    except (TypeError, ValueError):
        rot = 0

    try:
        z_val = round(max(0.0, min(3.5, float(item.get("z", 0.0) or 0.0))), 3)
    except (TypeError, ValueError):
        z_val = 0.0
    try:
        elev = round(max(0.0, min(3.5, float(item.get("elevation", spec["elevation"]) or 0.0))), 3)
    except (TypeError, ValueError):
        elev = spec["elevation"]

    surface = str(item.get("surface") or spec["surface"]).strip().lower()
    if surface not in VALID_SURFACES:
        surface = spec["surface"]

    actor = str(item.get("placed_by") or default_actor).strip().lower()
    if actor not in VALID_ACTORS:
        actor = default_actor if default_actor in VALID_ACTORS else "user"

    out: dict[str, Any] = {
        "item_id": item_id,
        "type": f_type,
        "label": label,
        "x": fx,
        "y": fy,
        "w": fw,
        "h": fh,
        "rotation": rot,
        "z": z_val,
        "elevation": elev,
        "style": str(item.get("style") or "").strip()[:32],
        "surface": surface,
        "placed_by": actor,
        "updated_at": str(item.get("updated_at") or utc_now_iso()),
    }
    if item.get("photo_ref"):
        out["photo_ref"] = str(item["photo_ref"]).strip()[:256]
    if item.get("glb_url"):
        out["glb_url"] = str(item["glb_url"]).strip()[:256]
    if "lamp_on" in item:
        out["lamp_on"] = bool(item["lamp_on"])
    if isinstance(item.get("variant"), (int, str)):
        variant = item["variant"]
        out["variant"] = variant[:48] if isinstance(variant, str) else variant
    return out


# -------------------------------------------- Collision & Bounds Solver


def _footprint(item: Mapping[str, Any]) -> tuple[float, float, float, float]:
    x, y, w, h = (float(item[key]) for key in ("x", "y", "w", "h"))
    if int(item.get("rotation") or 0) % 180 == 90:
        return x + (w - h) / 2, y + (h - w) / 2, h, w
    return x, y, w, h


def _rects_overlap(a: Mapping[str, Any], b: Mapping[str, Any], pad: float = 4.0) -> bool:
    ax, ay, aw, ah = _footprint(a)
    bx, by, bw, bh = _footprint(b)
    return not (
        ax + aw + pad <= bx
        or bx + bw + pad <= ax
        or ay + ah + pad <= by
        or by + bh + pad <= ay
    )


def collect_all_room_doors(
    room: RoomSpec,
    all_rooms: Sequence[RoomSpec] | None = None,
) -> list[dict[str, Any]]:
    """Collect EVERY doorway affecting ``room``: own ``door``, ``doorways``, ``shared_doors``,
    AND any neighbor room's door sitting on a shared wall boundary projected inward onto ``room``."""
    out: list[dict[str, Any]] = []

    def _add(raw_door: Any, ori_override: str | None = None) -> None:
        if not isinstance(raw_door, Mapping) or not raw_door:
            return
        ori = (ori_override or str(raw_door.get("orientation") or "bottom")).strip().lower()
        if ori not in ("top", "bottom", "left", "right"):
            ori = "bottom"
        dx = float(raw_door.get("x", room.x + room.w * 0.5))
        dy = float(raw_door.get("y", room.y + room.h))
        rad = max(20.0, float(raw_door.get("radius") or 26.0))
        if ori == "top":
            dy = float(room.y)
        elif ori == "bottom":
            dy = float(room.y + room.h)
        elif ori == "left":
            dx = float(room.x)
        elif ori == "right":
            dx = float(room.x + room.w)
        for ex in out:
            if ex["orientation"] == ori and abs(ex["x"] - dx) < 16.0 and abs(ex["y"] - dy) < 16.0:
                if rad > ex["radius"]:
                    ex["radius"] = rad
                return
        entry: dict[str, Any] = {"x": round(dx, 1), "y": round(dy, 1), "orientation": ori, "radius": rad}
        if raw_door.get("to_room_id"):
            entry["to_room_id"] = str(raw_door["to_room_id"])
        out.append(entry)

    if isinstance(room.door, Mapping) and room.door:
        _add(room.door)
    for d in getattr(room, "doorways", None) or ():
        _add(d)
    for d in getattr(room, "shared_doors", None) or ():
        _add(d)

    tol = 14.0
    for nb in all_rooms or ():
        if nb is room or getattr(nb, "room_id", None) == room.room_id:
            continue
        if getattr(nb, "floor_id", "F1") != getattr(room, "floor_id", "F1"):
            continue
        nb_doors: list[Mapping[str, Any]] = []
        if isinstance(nb.door, Mapping) and nb.door:
            nb_doors.append(nb.door)
        for d in getattr(nb, "doorways", None) or ():
            if isinstance(d, Mapping):
                nb_doors.append(d)
        for d in getattr(nb, "shared_doors", None) or ():
            if isinstance(d, Mapping):
                nb_doors.append(d)
        for d in nb_doors:
            dx = float(d.get("x", nb.x + nb.w * 0.5))
            dy = float(d.get("y", nb.y + nb.h))
            ori = str(d.get("orientation") or "").strip().lower()
            rad = max(20.0, float(d.get("radius") or 26.0))
            if ori == "bottom" and abs((nb.y + nb.h) - room.y) <= tol and (room.x - 4.0) <= dx <= (room.x + room.w + 4.0):
                _add({"x": dx, "y": room.y, "radius": rad, "to_room_id": nb.room_id}, "top")
            elif ori == "top" and abs(nb.y - (room.y + room.h)) <= tol and (room.x - 4.0) <= dx <= (room.x + room.w + 4.0):
                _add({"x": dx, "y": room.y + room.h, "radius": rad, "to_room_id": nb.room_id}, "bottom")
            elif ori == "right" and abs((nb.x + nb.w) - room.x) <= tol and (room.y - 4.0) <= dy <= (room.y + room.h + 4.0):
                _add({"x": room.x, "y": dy, "radius": rad, "to_room_id": nb.room_id}, "left")
            elif ori == "left" and abs(nb.x - (room.x + room.w)) <= tol and (room.y - 4.0) <= dy <= (room.y + room.h + 4.0):
                _add({"x": room.x + room.w, "y": dy, "radius": rad, "to_room_id": nb.room_id}, "right")
    return out


def door_clearance_boxes_for_room(
    room: RoomSpec,
    all_rooms: Sequence[RoomSpec] | None = None,
) -> list[dict[str, Any]]:
    """Build inward door-swing clearance boxes matching JS ``checkDoorSwingClearance`` (0.88–1.15m arc)."""
    boxes: list[dict[str, Any]] = []
    for idx, d in enumerate(collect_all_room_doors(room, all_rooms)):
        dx, dy, ori, rad = float(d["x"]), float(d["y"]), str(d["orientation"]), float(d["radius"])
        # Cover BOTH centered legacy swing [dx-rad..dx+rad] AND JS anchor-offset full leaf swing [width_px]
        width_px = max(48.9, min(63.9, rad * 1.9))
        depth_px = max(width_px, rad + 12.0)
        if ori == "top":
            x0 = min(dx - rad, dx + rad * 0.5 - width_px * 0.5)
            x1 = max(dx + rad, dx + rad * 0.5 + width_px * 0.5)
            boxes.append({"item_id": f"_door_clr_{idx}", "surface": "floor", "x": round(x0, 1), "y": round(room.y + 1.0, 1), "w": round(x1 - x0, 1), "h": round(depth_px, 1), "orientation": ori})
        elif ori == "left":
            y0 = min(dy - rad, dy + rad * 0.5 - width_px * 0.5)
            y1 = max(dy + rad, dy + rad * 0.5 + width_px * 0.5)
            boxes.append({"item_id": f"_door_clr_{idx}", "surface": "floor", "x": round(room.x + 1.0, 1), "y": round(y0, 1), "w": round(depth_px, 1), "h": round(y1 - y0, 1), "orientation": ori})
        elif ori == "right":
            y0 = min(dy - rad, dy + rad * 0.5 - width_px * 0.5)
            y1 = max(dy + rad, dy + rad * 0.5 + width_px * 0.5)
            boxes.append({"item_id": f"_door_clr_{idx}", "surface": "floor", "x": round(room.x + room.w - depth_px - 1.0, 1), "y": round(y0, 1), "w": round(depth_px, 1), "h": round(y1 - y0, 1), "orientation": ori})
        else:
            x0 = min(dx - rad, dx + rad * 0.5 - width_px * 0.5)
            x1 = max(dx + rad, dx + rad * 0.5 + width_px * 0.5)
            boxes.append({"item_id": f"_door_clr_{idx}", "surface": "floor", "x": round(x0, 1), "y": round(room.y + room.h - depth_px - 1.0, 1), "w": round(x1 - x0, 1), "h": round(depth_px, 1), "orientation": ori})
    return boxes


def clamp_and_resolve_item_placement(
    item: dict[str, Any],
    room: RoomSpec,
    existing_items: list[dict[str, Any]],
    *,
    ignore_item_id: str = "",
    all_rooms: Sequence[RoomSpec] | None = None,
    respect_doors: bool = True,
) -> dict[str, Any]:
    """Clamp an item inside ``room`` and nudge floor items clear of existing obstacles & doorways.

    NEVER moves any untouched existing item! Rugs, wall items, ceiling items and
    tabletop decor layer naturally over floor furniture.
    """
    placed = normalize_furniture_item(item, room=room, default_actor=str(item.get("placed_by") or "user"))
    surface = placed["surface"]
    if surface in ("rug", "wall", "tabletop", "ceiling"):
        # Snap wall items neatly to nearest wall if requested or far inside
        if surface == "wall":
            placed = snap_item_to_nearest_wall(placed, room)
        return placed

    obstacles = [
        other
        for other in existing_items
        if str(other.get("item_id") or "") != ignore_item_id
        and str(other.get("surface") or FURNITURE_CATALOG_V280.get(str(other.get("type") or ""), {}).get("surface", "floor"))
        == "floor"
    ]
    if respect_doors:
        obstacles.extend(door_clearance_boxes_for_room(room, all_rooms))
    left, top, width, height = _footprint(placed)
    dx, dy = placed["x"] - left, placed["y"] - top
    min_x, max_x = room.x + 4 + dx, room.x + room.w - width - 4 + dx
    min_y, max_y = room.y + 4 + dy, room.y + room.h - height - 4 + dy
    if min_x > max_x or min_y > max_y:
        raise ValueError("旋转后的家具超出房间边界。")
    placed["x"] = min(max_x, max(min_x, placed["x"]))
    placed["y"] = min(max_y, max(min_y, placed["y"]))
    if not any(_rects_overlap(placed, ob, pad=4.0) for ob in obstacles):
        return placed

    orig_x, orig_y = placed["x"], placed["y"]

    # Deterministic spiral ring search around desired position (fast <1ms)
    best: tuple[float, float] | None = None
    best_dist = float("inf")
    step = 12.0
    for ring in range(1, 14):
        r = ring * step
        for angle_idx in range(16):
            ang = (2.0 * math.pi * angle_idx) / 16.0
            cx = round(max(min_x, min(max_x, orig_x + math.cos(ang) * r)), 1)
            cy = round(max(min_y, min(max_y, orig_y + math.sin(ang) * r)), 1)
            cand = {**placed, "x": cx, "y": cy}
            if not any(_rects_overlap(cand, ob, pad=4.0) for ob in obstacles):
                dist = (cx - orig_x) ** 2 + (cy - orig_y) ** 2
                if dist < best_dist:
                    best_dist = dist
                    best = (cx, cy)
        if best is not None:
            break

    if best is None:
        raise ValueError("房间没有足够的摆放空间，请调整后重试。")
    placed["x"], placed["y"] = best
    return placed


def snap_item_to_nearest_wall(item: dict[str, Any], room: RoomSpec) -> dict[str, Any]:
    """Snap a wall-anchored item flush to the closest wall with inward-facing rotation."""
    out = dict(item)
    fw = float(out["w"])
    fh = float(out["h"])
    cx = float(out["x"]) + fw * 0.5
    cy = float(out["y"]) + fh * 0.5

    d_top = abs(cy - room.y)
    d_bottom = abs((room.y + room.h) - cy)
    d_left = abs(cx - room.x)
    d_right = abs((room.x + room.w) - cx)
    nearest = min(
        (("top", d_top), ("bottom", d_bottom), ("left", d_left), ("right", d_right)),
        key=lambda pair: pair[1],
    )[0]

    margin = 4.0
    if nearest == "top":
        out["y"] = round(room.y + margin, 1)
        out["x"] = round(max(room.x + margin, min(room.x + room.w - fw - margin, float(out["x"]))), 1)
        out["rotation"] = 0
    elif nearest == "bottom":
        out["y"] = round(max(room.y + margin, room.y + room.h - fh - margin), 1)
        out["x"] = round(max(room.x + margin, min(room.x + room.w - fw - margin, float(out["x"]))), 1)
        out["rotation"] = 180
    elif nearest == "left":
        out["x"] = round(room.x + margin, 1)
        out["y"] = round(max(room.y + margin, min(room.y + room.h - fh - margin, float(out["y"]))), 1)
        out["rotation"] = 90
    else:
        out["x"] = round(max(room.x + margin, room.x + room.w - fw - margin), 1)
        out["y"] = round(max(room.y + margin, min(room.y + room.h - fh - margin, float(out["y"]))), 1)
        out["rotation"] = 270
    return out


# ------------------------------------------- Autonomy Gate Classification


@dataclass
class AutonomyDecision:
    allowed_immediately: bool
    requires_proposal: bool
    gate: str  # "user_direct" | "approved" | "micro_surprise" | "proposal_required" | "blocked"
    reason: str
    diff_summary: list[str] = field(default_factory=list)


def classify_cobuild_autonomy(
    ops: list[dict[str, Any]],
    *,
    actor: str = "bot",
    user_approved: bool = False,
    active_cobuild_session: bool = False,
    allow_bot_micro_surprises: bool = True,
    require_approval_for_major_room_edits: bool = True,
    target_room: RoomSpec | None = None,
) -> AutonomyDecision:
    """Enforce the user-approved Bot autonomy boundary cleanly and deterministically."""
    diff_summary = summarize_cobuild_ops(ops, target_room=target_room)
    eff_actor = str(actor or "user").strip().lower()
    if eff_actor == "user":
        return AutonomyDecision(True, False, "user_direct", "用户直接编辑", diff_summary)
    if user_approved is True or active_cobuild_session is True:
        return AutonomyDecision(True, False, "approved", "用户已授权本次共创编辑", diff_summary)

    # Evaluate whether the bot's batch qualifies as a harmless cozy micro-surprise
    is_micro = True
    micro_item_ops = 0
    major_reasons: list[str] = []

    existing_by_id: dict[str, dict[str, Any]] = {}
    if target_room is not None:
        for it in target_room.furniture:
            if isinstance(it, Mapping) and it.get("item_id"):
                existing_by_id[str(it["item_id"])] = dict(it)

    for op in ops:
        kind = str(op.get("op") or op.get("action") or "").strip().lower()
        if kind == "set_lighting":
            continue
        if kind == "set_room_style":
            is_micro = False
            major_reasons.append("更改房间整体风格/材质")
            continue
        if kind in ("paint_surface", "paint_wall", "paint_floor"):
            is_micro = False
            major_reasons.append("粉刷墙面或更换地面材质")
            continue
        if kind == "remove_item":
            is_micro = False
            major_reasons.append("移除房间家具")
            continue
        if kind in ("place_item", "move_item", "rotate_item"):
            micro_item_ops += 1
            actual = op.get("item") if isinstance(op.get("item"), Mapping) else {}
            raw_type = actual.get("type") or op.get("type")
            if kind in ("move_item", "rotate_item"):
                iid = str(op.get("item_id") or actual.get("item_id") or "").strip()
                existing = actual or existing_by_id.get(iid)
                if not existing or existing.get("placed_by") != "bot":
                    is_micro = False
                    major_reasons.append("移动/调整用户摆放的家具")
                    continue
                raw_type = existing.get("type")
            norm_type = normalize_furniture_type(raw_type) if raw_type else ""
            if norm_type not in MICRO_SURPRISE_ITEM_TYPES:
                is_micro = False
                major_reasons.append(f"涉及大型/主体家具({norm_type or 'item'})")
            if micro_item_ops > 3:
                is_micro = False
                major_reasons.append("单次调整超过 3 件物品")
            continue
        is_micro = False
        major_reasons.append(f"不支持或未知操作({kind})")

    if is_micro and allow_bot_micro_surprises:
        return AutonomyDecision(
            allowed_immediately=True,
            requires_proposal=False,
            gate="micro_surprise",
            reason="温馨小惊喜（灯光/小摆件）已即时生效，并自动保留可撤回快照。",
            diff_summary=diff_summary,
        )

    if require_approval_for_major_room_edits:
        why = "、".join(dict.fromkeys(major_reasons)) or "结构性房间调整"
        return AutonomyDecision(
            allowed_immediately=False,
            requires_proposal=True,
            gate="proposal_required",
            reason=f"本次改动包含「{why}」，已生成待确认装修提案，等待用户一键同意后生效。",
            diff_summary=diff_summary,
        )

    return AutonomyDecision(
        allowed_immediately=True,
        requires_proposal=False,
        gate="approved",
        reason="用户已关闭重大改动审批拦截，直接生效并保留撤回快照。",
        diff_summary=diff_summary,
    )


def summarize_cobuild_ops(ops: list[dict[str, Any]], *, target_room: RoomSpec | None = None) -> list[str]:
    """Generate concise human-readable Chinese change descriptions."""
    room_name = target_room.name if target_room is not None else "当前房间"
    out: list[str] = []
    for op in ops:
        kind = str(op.get("op") or op.get("action") or "").strip().lower()
        item = op.get("item") if isinstance(op.get("item"), Mapping) else op
        if kind == "place_item":
            raw_type = item.get("type") if isinstance(item, Mapping) else op.get("type")
            ftype = normalize_furniture_type(raw_type)
            label = str(
                (item.get("label") if isinstance(item, Mapping) else None)
                or op.get("label")
                or FURNITURE_CATALOG_V280[ftype]["zh"]
            )
            out.append(f"在{room_name}摆放「{label}」")
        elif kind in ("move_item", "rotate_item", "remove_item"):
            raw_type = (item.get("type") if isinstance(item, Mapping) else None) or op.get("type")
            type_zh = FURNITURE_CATALOG_V280[normalize_furniture_type(raw_type)]["zh"] if raw_type else ""
            label = str(
                (item.get("label") if isinstance(item, Mapping) else None)
                or op.get("label")
                or type_zh
                or (item.get("item_id") if isinstance(item, Mapping) else None)
                or op.get("item_id")
                or "家具"
            )
            verb = "移动" if kind == "move_item" else "旋转" if kind == "rotate_item" else "移走"
            out.append(f"{verb}{room_name}的「{label}」")
        elif kind == "set_lighting":
            parts = []
            if "lamps_on" in op or "lamp_on" in op:
                parts.append("开灯" if bool(op.get("lamps_on", op.get("lamp_on"))) else "关灯")
            if "curtain_open" in op:
                parts.append("拉开窗帘" if bool(op["curtain_open"]) else "拉上窗帘")
            if op.get("ambient_preset") or op.get("preset"):
                parts.append(f"氛围光={op.get('ambient_preset') or op.get('preset')}")
            out.append(f"调整{room_name}灯光（{'、'.join(parts) or '柔光'}）")
        elif kind == "set_room_style":
            style_bits = []
            if op.get("house_style"):
                style_bits.append(f"风格={op['house_style']}")
            if op.get("flooring"):
                style_bits.append(f"地板={op['flooring']}")
            if op.get("render_mode"):
                style_bits.append(f"模式={op['render_mode']}")
            out.append(f"更新{room_name}风格（{'、'.join(style_bits) or '材质配色'}）")
        elif kind in ("paint_surface", "paint_wall", "paint_floor"):
            wm_map = op.get("wall_materials") if isinstance(op.get("wall_materials"), Mapping) else {}
            fm_map = op.get("floor_materials") if isinstance(op.get("floor_materials"), Mapping) else {}
            if wm_map or fm_map:
                parts: list[str] = []
                if wm_map:
                    w_items = [f"{k}→{v or '默认'}" for k, v in list(wm_map.items())[:3]]
                    parts.append(f"墙面({', '.join(w_items)})")
                if fm_map:
                    f_items = [f"{k}→{v or '默认'}" for k, v in list(fm_map.items())[:3]]
                    parts.append(f"地面({', '.join(f_items)})")
                out.append(f"粉刷{room_name}{'、'.join(parts)}")
            else:
                surf = "wall" if kind == "paint_wall" else ("floor" if kind == "paint_floor" else str(op.get("surface") or "").strip().lower())
                mat = str(op.get("mat_id") or op.get("material") or op.get("material_id") or op.get("color") or "").strip()
                if surf == "wall" or op.get("wall_key") or op.get("wall"):
                    wkey = str(op.get("wall_key") or op.get("wall") or "墙面")
                    out.append(f"粉刷{room_name}墙面（{wkey} → {mat or '新材质'}）")
                else:
                    out.append(f"更换{room_name}地面材质（{mat or '新材质'}）")
    return out


# -------------------------------------------- Atomic Co-Build Applier


def _find_furniture_index(room: RoomSpec, op: Mapping[str, Any]) -> int:
    # An explicit identifier is authoritative. Ambiguous display names cannot authorize edits.
    for field in ("item_id", "label", "type"):
        raw = op.get(field) or (op.get("id") if field == "item_id" else "")
        value = str(raw or "").strip()
        if not value:
            continue
        matches = [
            idx for idx, item in enumerate(room.furniture)
            if (item.get(field) == value if field == "item_id" else
                str(item.get(field) or "").strip().casefold() == value.casefold())
        ]
        return matches[0] if len(matches) == 1 else -1
    return -1


def _hydrate_furniture(room: RoomSpec, space_id: str) -> list[dict[str, Any]]:
    hydrated = []
    for index, item in enumerate(room.furniture):
        if not isinstance(item, Mapping):
            raise ValueError("房间中有无法识别的家具记录，请先修正。")
        original = dict(item)
        if not (original.get("item_id") or original.get("id")):
            stable = json.dumps([space_id, room.room_id, index], ensure_ascii=False).encode()
            original["item_id"] = "legacy_" + hashlib.sha256(stable).hexdigest()[:18]
        normalized = normalize_furniture_item(original, room=room)
        hydrated.append({**original, **normalized})
    ids = {item["item_id"] for item in hydrated}
    if len(ids) != len(hydrated):
        raise ValueError("同一房间内存在重复家具编号。")
    return hydrated


def apply_cobuild_operations(
    space: IndoorSpace,
    ops: list[Mapping[str, Any]],
    *,
    room_id: str | None = None,
    actor: str = "user",
    base_rev: int | None = None,
) -> dict[str, Any]:
    """Apply atomic non-destructive co-build ops on a deep copy of ``space``.

    Never mutates untouched user items; enforces optimistic ``base_rev``,
    bounds/collision clamping, and voxel caps (256/call, 4096/space).
    """
    current_rev = max(1, int(getattr(space, "layout_rev", 1) or 1))
    if base_rev is not None and int(base_rev) != current_rev:
        return {
            "ok": False,
            "conflict": True,
            "current_rev": current_rev,
            "expected_rev": int(base_rev),
            "message": f"空间布局已被更新（当前版本 rev={current_rev}，提交版本 base_rev={base_rev}），请先同步最新房间状态后再编辑。",
        }

    if not isinstance(ops, list) or not ops:
        return {"ok": False, "conflict": False, "message": "操作列表 operations 不能为空。"}

    cloned = IndoorSpace.from_dict(space.to_dict())
    cloned.layout_rev = current_rev

    # Ensure every existing furniture item has a stable item_id
    for rm in cloned.rooms:
        rm.furniture = _hydrate_furniture(rm, space.space_id)

    target_room = cloned.find_room(room_id) if room_id else None
    if target_room is None and room_id:
        raise ValueError("目标房间已变更，请重新选择。")
    if target_room is None and cloned.rooms:
        target_room = cloned.rooms[0]
    if target_room is None:
        return {"ok": False, "conflict": False, "message": "当前室内空间尚未包含任何房间。"}

    eff_actor = "bot" if str(actor or "").strip().lower() == "bot" else "user"
    applied_ops: list[dict[str, Any]] = []
    highlight_item_ids: list[str] = []

    if len(ops) > 32:
        raise ValueError("每次最多提交 32 项改动，请拆分后再试。")
    for raw_op in ops:
        if not isinstance(raw_op, Mapping):
            raise ValueError("改动必须为对象。")
        op = dict(raw_op)
        kind = str(op.get("op") or op.get("action") or "").strip().lower()
        requested_room = str(op.get("room_id") or "").strip()
        op_room = cloned.find_room(requested_room) if requested_room else target_room
        if op_room is None:
            raise ValueError("操作中的房间已变更，请重新选择。")

        if kind == "place_item":
            if len(op_room.furniture) >= MAX_ROOM_FURNITURE:
                raise ValueError("目标房间已满，无法继续摆放家具。")
            item_in = dict(op.get("item") or op)
            item_in["item_id"] = new_id("itm")
            item_in["placed_by"] = eff_actor
            item_in["updated_at"] = utc_now_iso()
            placed = clamp_and_resolve_item_placement(item_in, op_room, op_room.furniture, all_rooms=cloned.rooms)
            op_room.furniture.append(placed)
            highlight_item_ids.append(placed["item_id"])
            applied_ops.append({"op": "place_item", "room_id": op_room.room_id, "item": placed})

        elif kind == "move_item":
            idx = _find_furniture_index(op_room, op)
            if idx < 0:
                raise ValueError("无法唯一定位家具，请重新选择房间和家具编号。")
            cur = dict(op_room.furniture[idx])
            if "x" in op:
                cur["x"] = float(op["x"])
            if "y" in op:
                cur["y"] = float(op["y"])
            if "z" in op:
                cur["z"] = float(op["z"])
            if "elevation" in op:
                cur["elevation"] = float(op["elevation"])
            if "rotation" in op:
                cur["rotation"] = (int(float(op["rotation"])) // 90 * 90) % 360
            if "label" in op and str(op["label"]).strip():
                cur["label"] = str(op["label"]).strip()[:36]
            cur["updated_at"] = utc_now_iso()
            moved = clamp_and_resolve_item_placement(
                cur,
                op_room,
                op_room.furniture,
                ignore_item_id=cur["item_id"],
                all_rooms=cloned.rooms,
            )
            op_room.furniture[idx] = moved
            highlight_item_ids.append(moved["item_id"])
            applied_ops.append({"op": "move_item", "room_id": op_room.room_id, "item": moved})

        elif kind == "rotate_item":
            idx = _find_furniture_index(op_room, op)
            if idx < 0:
                raise ValueError("无法唯一定位家具，请重新选择房间和家具编号。")
            cur = dict(op_room.furniture[idx])
            if "rotation" in op:
                new_rot = (int(float(op["rotation"])) // 90 * 90) % 360
            else:
                delta = int(float(op.get("delta_deg", 90) or 90))
                new_rot = ((int(cur.get("rotation", 0)) + delta) // 90 * 90) % 360
            cur["rotation"] = new_rot
            cur["updated_at"] = utc_now_iso()
            cur = clamp_and_resolve_item_placement(
                cur, op_room, op_room.furniture, ignore_item_id=cur["item_id"], all_rooms=cloned.rooms,
            )
            op_room.furniture[idx] = cur
            highlight_item_ids.append(cur["item_id"])
            applied_ops.append(
                {
                    "op": "rotate_item",
                    "room_id": op_room.room_id,
                    "item_id": cur["item_id"],
                    "type": cur.get("type", ""),
                    "label": cur.get("label", ""),
                    "rotation": new_rot,
                    "item": cur,
                }
            )

        elif kind == "remove_item":
            idx = _find_furniture_index(op_room, op)
            if idx < 0:
                raise ValueError("无法唯一定位家具，请重新选择房间和家具编号。")
            removed = op_room.furniture.pop(idx)
            applied_ops.append(
                {
                    "op": "remove_item",
                    "room_id": op_room.room_id,
                    "item_id": removed["item_id"],
                    "type": removed.get("type", ""),
                    "label": removed.get("label", ""),
                }
            )

        elif kind == "set_lighting":
            merged_space = normalize_lighting({**cloned.lighting, **op})
            merged_room = normalize_lighting({**(op_room.lighting or cloned.lighting), **op})
            cloned.lighting = merged_space
            op_room.lighting = merged_room
            applied_ops.append({"op": "set_lighting", "room_id": op_room.room_id, "lighting": merged_room})

        elif kind == "set_room_style":
            changed_style: dict[str, Any] = {}
            if "render_mode" in op and str(op["render_mode"]).strip():
                rm_mode = normalize_render_mode(op["render_mode"])
                cloned.render_mode = rm_mode
                changed_style["render_mode"] = rm_mode
            if "house_style" in op:
                hs = normalize_house_style(op["house_style"])
                cloned.house_style = hs
                changed_style["house_style"] = hs
                if hs in HOUSE_STYLE_PRESETS:
                    preset = HOUSE_STYLE_PRESETS[hs]
                    if "palette" not in op:
                        cloned.palette = dict(preset["palette"])
                    if "flooring" not in op:
                        op_room.flooring = preset["flooring"]
                    if "theme" not in op:
                        cloned.theme = preset["theme"]
            if "theme" in op and str(op["theme"]).strip():
                cloned.theme = str(op["theme"]).strip()[:32]
                changed_style["theme"] = cloned.theme
            if "flooring" in op:
                fl_val = str(op["flooring"] or "").strip().lower()
                if fl_val in VALID_FLOORING_MATERIALS:
                    op_room.flooring = fl_val
                    changed_style["flooring"] = fl_val
            if "wall_material" in op and str(op["wall_material"]).strip():
                op_room.wall_material = str(op["wall_material"]).strip()[:32]
                changed_style["wall_material"] = op_room.wall_material
            if isinstance(op.get("palette"), Mapping):
                cloned.palette = normalize_palette(
                    {**cloned.palette, **op["palette"]}, house_style=cloned.house_style
                )
                op_room.palette = dict(cloned.palette)
                changed_style["palette"] = dict(cloned.palette)
            if changed_style:
                applied_ops.append({"op": "set_room_style", "room_id": op_room.room_id, **changed_style})

        elif kind in ("paint_surface", "paint_wall", "paint_floor"):
            wall_mats = dict(normalize_surface_materials(getattr(cloned, "wall_materials", None)))
            floor_mats = dict(normalize_surface_materials(getattr(cloned, "floor_materials", None)))
            painted_walls: dict[str, str] = {}
            painted_floors: dict[str, str] = {}

            # Optional batch maps
            if isinstance(op.get("wall_materials"), Mapping):
                for wk, wm in normalize_surface_materials(op["wall_materials"]).items():
                    wall_mats[wk] = wm
                    painted_walls[wk] = wm
            if isinstance(op.get("floor_materials"), Mapping):
                for fk, fm in normalize_surface_materials(op["floor_materials"]).items():
                    floor_mats[fk] = fm
                    painted_floors[fk] = fm
                    rm_match = cloned.find_room(fk)
                    if rm_match is not None and fm in VALID_FLOORING_MATERIALS:
                        rm_match.flooring = fm

            # Single target wall/floor
            surf_raw = (
                "wall"
                if kind == "paint_wall"
                else ("floor" if kind == "paint_floor" else str(op.get("surface") or "").strip().lower())
            )
            if not surf_raw:
                surf_raw = "wall" if (op.get("wall_key") or op.get("wall")) else "floor"

            raw_mat = op.get("mat_id", op.get("material", op.get("material_id", op.get("color"))))
            clear_flag = bool(op.get("clear", False)) or bool(op.get("reset", False))
            mat_id = normalize_surface_material_id(raw_mat)

            if surf_raw == "wall":
                wkey = str(op.get("wall_key") or op.get("target") or op.get("key") or "").strip()[:64]
                if not wkey:
                    wall_side = str(op.get("wall") or op.get("side") or "north").strip().lower()[:16]
                    wkey = f"{op_room.room_id}:{wall_side}"
                if wkey and _SAFE_SURFACE_KEY_RE.fullmatch(wkey):
                    if clear_flag:
                        wall_mats.pop(wkey, None)
                        painted_walls[wkey] = ""
                    elif mat_id:
                        wall_mats[wkey] = mat_id
                        painted_walls[wkey] = mat_id
            elif surf_raw == "floor":
                fkey = str(op.get("room_id") or op.get("target") or op_room.room_id).strip()[:64]
                if fkey and _SAFE_SURFACE_KEY_RE.fullmatch(fkey):
                    if clear_flag:
                        floor_mats.pop(fkey, None)
                        painted_floors[fkey] = ""
                    elif mat_id:
                        floor_mats[fkey] = mat_id
                        painted_floors[fkey] = mat_id
                        rm_match = cloned.find_room(fkey) or op_room
                        if rm_match is not None and mat_id in VALID_FLOORING_MATERIALS:
                            rm_match.flooring = mat_id

            if painted_walls or painted_floors:
                cloned.wall_materials = wall_mats
                cloned.floor_materials = floor_mats
                applied_ops.append(
                    {
                        "op": "paint_surface",
                        "room_id": op_room.room_id,
                        **({"wall_materials": painted_walls} if painted_walls else {}),
                        **({"floor_materials": painted_floors} if painted_floors else {}),
                    }
                )

    if len(applied_ops) != len(ops):
        return {"ok": False, "conflict": False, "message": "存在无法执行的房间操作，未保存本次改动。"}

    cloned.layout_rev = current_rev + 1
    cloned._sync_floors_and_rooms(prefer_floors=True)

    return {
        "ok": True,
        "conflict": False,
        "space": cloned,
        "room_id": target_room.room_id,
        "room_name": target_room.name,
        "layout_rev": cloned.layout_rev,
        "applied_ops": applied_ops,
        "highlight_item_ids": list(dict.fromkeys(highlight_item_ids)),
        "diff_summary": [
            detail for op in applied_ops
            for detail in summarize_cobuild_ops([op], target_room=cloned.find_room(op["room_id"]))
        ],
    }


# ------------------------------------ Compact 4-12 KB Blueprint Export/Import


def export_room_blueprint(
    space: IndoorSpace, *, room_ids: frozenset[str] | None = None, include_names: bool = False,
) -> dict[str, Any]:
    """Export only reviewed structure. Live media, private notes and owner IDs stay local."""
    from .world_sharing import public_indoor

    clean = public_indoor(space, room_ids=room_ids, names=include_names is True)
    space = IndoorSpace.from_dict(clean)
    if not 1 <= len(space.rooms) <= 12:
        raise ValueError("蓝图需包含 1 至 12 个房间，请缩小分享范围。")
    clean_rooms: list[dict[str, Any]] = []
    for rm in space.rooms:
        clean_furn = []
        if len(rm.furniture) > MAX_ROOM_FURNITURE:
            raise ValueError("房间家具超出蓝图容量。")
        for it in rm.furniture:
            n = normalize_furniture_item(it, room=rm)
            entry: dict[str, Any] = {
                "id": n["item_id"],
                "t": n["type"],
                "l": n["label"],
                "x": n["x"],
                "y": n["y"],
                "w": n["w"],
                "h": n["h"],
                "r": n["rotation"],
                "by": n["placed_by"],
            }
            if n["z"]:
                entry["z"] = n["z"]
            if n["elevation"]:
                entry["e"] = n["elevation"]
            if n["style"]:
                entry["st"] = n["style"]
            if n["surface"] != FURNITURE_CATALOG_V280[n["type"]]["surface"]:
                entry["sf"] = n["surface"]
            clean_furn.append(entry)
        clean_rooms.append(
            {
                "id": rm.room_id,
                "name": rm.name,
                "kind": rm.kind[:20],
                "floor_id": rm.floor_id,
                "flooring": rm.flooring,
                "bounds": [round(rm.x, 1), round(rm.y, 1), round(rm.w, 1), round(rm.h, 1)],
                "door": dict(rm.door) if rm.door else {},
                "doorways": [dict(door) for door in rm.doorways],
                "windows": [dict(w) for w in rm.windows],
                "furniture": clean_furn,
                **({"lighting": normalize_lighting(rm.lighting)} if rm.lighting else {}),
                **({"palette": normalize_palette(rm.palette)} if rm.palette else {}),
            }
        )

    vox = normalize_voxels(space.voxels)
    bp: dict[str, Any] = {
        "schema": "map_companion.room_blueprint.v1",
        "name": str(space.name or "温馨空间"),
        "subtitle": str(space.subtitle or "")[:80],
        "theme": space.theme,
        "render_mode": normalize_render_mode(space.render_mode),
        "house_style": normalize_house_style(space.house_style),
        "palette": normalize_palette(space.palette, house_style=space.house_style),
        "lighting": normalize_lighting(space.lighting),
        "wall_materials": normalize_surface_materials(getattr(space, "wall_materials", None)),
        "floor_materials": normalize_surface_materials(getattr(space, "floor_materials", None)),
        "wall_display_mode": normalize_wall_display_mode(getattr(space, "wall_display_mode", DEFAULT_WALL_DISPLAY_MODE)),
        "floor_stack_mode": normalize_floor_stack_mode(getattr(space, "floor_stack_mode", DEFAULT_FLOOR_STACK_MODE)),
        "roof_style": normalize_roof_style(getattr(space, "roof_style", DEFAULT_ROOF_STYLE)),
        "floors": [
            {"floor_id": fl.floor_id, "label": fl.label[:28], "level": int(fl.level)} for fl in space.floors
        ],
        "rooms": clean_rooms,
        "voxels": vox,
    }
    raw_json = json.dumps(bp, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw_json) > 512 * 1024:
        raise ValueError("蓝图超过 512 KB，请减少分享的房间或陈设。")
    compact_gz = base64.b64encode(gzip.compress(raw_json, compresslevel=6, mtime=0)).decode("ascii")
    return {
        "blueprint": bp,
        "compact_code": f"MCBP1:{compact_gz}",
        "json_bytes": len(raw_json),
        "compact_bytes": len(compact_gz),
    }


def import_room_blueprint(
    raw_payload: Mapping[str, Any] | str,
    *,
    target_space: IndoorSpace,
) -> IndoorSpace:
    """Validate and apply an imported room blueprint onto ``target_space`` safely."""
    bp: dict[str, Any]
    if isinstance(raw_payload, str):
        text = raw_payload.strip()
        if text.startswith("MCBP1:"):
            try:
                from .proxy_config import decompress_gzip_bounded

                if len(text) > 720 * 1024:
                    raise ValueError("蓝图编码过长。")
                compressed = base64.b64decode(text[6:].encode("ascii"), validate=True)
                raw_bytes = decompress_gzip_bounded(compressed, 512 * 1024)
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"无法解析压缩蓝图码：{exc}") from exc
        else:
            if len(text.encode()) > 512 * 1024:
                raise ValueError("蓝图内容超过 512 KB。")
            parsed = json.loads(text)
        if not isinstance(parsed, Mapping):
            raise ValueError("蓝图数据必须为 JSON 对象。")
        bp = dict(parsed)
    elif isinstance(raw_payload, Mapping):
        if isinstance(raw_payload.get("compact_code"), str) and raw_payload["compact_code"].strip():
            return import_room_blueprint(raw_payload["compact_code"], target_space=target_space)
        inner = raw_payload.get("blueprint") if isinstance(raw_payload.get("blueprint"), Mapping) else raw_payload
        bp = dict(inner)
    else:
        raise ValueError("无效的蓝图输入格式。")

    if bp.get("schema", "map_companion.room_blueprint.v1") != "map_companion.room_blueprint.v1":
        raise ValueError("不支持的户型蓝图版本。")
    if len(json.dumps(bp, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()) > 512 * 1024:
        raise ValueError("蓝图内容超过 512 KB。")
    raw_rooms = bp.get("rooms")
    if not isinstance(raw_rooms, list) or not raw_rooms:
        raise ValueError("蓝图中缺少房间列表 rooms。")

    house_style = normalize_house_style(bp.get("house_style"))
    palette = normalize_palette(bp.get("palette"), house_style=house_style)
    lighting = normalize_lighting(bp.get("lighting"))
    render_mode = normalize_render_mode(bp.get("render_mode"))
    voxels = normalize_voxels(bp.get("voxels"))

    rebuilt_rooms: list[RoomSpec] = []
    if len(raw_rooms) > 12:
        raise ValueError("蓝图超过 12 个房间，请先拆分。")
    for idx, rm_raw in enumerate(raw_rooms, 1):
        if not isinstance(rm_raw, Mapping):
            raise ValueError("蓝图包含无效房间。")
        bounds = rm_raw.get("bounds")
        if isinstance(bounds, (list, tuple)) and len(bounds) >= 4:
            rx, ry, rw, rh = (float(n) for n in bounds[:4])
            if not all(math.isfinite(n) and 0 <= n <= 8192 for n in (rx, ry, rw, rh)) or min(rw, rh) < 48:
                raise ValueError("蓝图中的房间尺寸无效。")
        else:
            rx, ry, rw, rh = 36.0, 46.0, 560.0, 344.0

        room_obj = RoomSpec.from_dict(
            {
                "room_id": str(rm_raw.get("id") or rm_raw.get("room_id") or f"bp_room_{idx}")[:40],
                "name": str(rm_raw.get("name") or f"房间 {idx}"),
                "kind": str(rm_raw.get("kind") or "living")[:20],
                "floor_id": str(rm_raw.get("floor_id") or "F1"),
                "flooring": str(rm_raw.get("flooring") or "oak_plank"),
                "x": rx,
                "y": ry,
                "w": rw,
                "h": rh,
                "door": rm_raw.get("door") if isinstance(rm_raw.get("door"), Mapping) else {},
                "doorways": rm_raw.get("doorways") if isinstance(rm_raw.get("doorways"), list) else [],
                "windows": rm_raw.get("windows") if isinstance(rm_raw.get("windows"), list) else [],
                "lighting": rm_raw.get("lighting") if isinstance(rm_raw.get("lighting"), Mapping) else lighting,
                "palette": rm_raw.get("palette") if isinstance(rm_raw.get("palette"), Mapping) else palette,
            }
        )
        furn_list: list[dict[str, Any]] = []
        raw_furniture = rm_raw.get("furniture") or []
        if not isinstance(raw_furniture, list) or len(raw_furniture) > MAX_ROOM_FURNITURE:
            raise ValueError("房间家具数量或格式无效。")
        for f_raw in raw_furniture:
            if not isinstance(f_raw, Mapping):
                raise ValueError("蓝图含有无效家具。")
            expanded = {
                "item_id": f_raw.get("item_id") or f_raw.get("id") or new_id("itm"),
                "type": f_raw.get("type") or f_raw.get("t") or "desk",
                "label": f_raw.get("label") or f_raw.get("l") or "",
                "x": f_raw.get("x", rx + 16.0),
                "y": f_raw.get("y", ry + 16.0),
                "w": f_raw.get("w", 48.0),
                "h": f_raw.get("h", 36.0),
                "rotation": f_raw.get("rotation", f_raw.get("r", 0)),
                "z": f_raw.get("z", 0.0),
                "elevation": f_raw.get("elevation", f_raw.get("e", 0.0)),
                "style": f_raw.get("style", f_raw.get("st", "")),
                "surface": f_raw.get("surface", f_raw.get("sf", "")),
                "placed_by": f_raw.get("placed_by", f_raw.get("by", "user")),
            }
            furn_list.append(normalize_furniture_item(expanded, room=room_obj))
        room_obj.furniture = furn_list
        rebuilt_rooms.append(room_obj)

    ids = {room.room_id for room in rebuilt_rooms}
    if len(ids) != len(rebuilt_rooms):
        raise ValueError("蓝图中的房间编号重复。")
    for room in rebuilt_rooms:
        if any(door.get("to_room_id") and door["to_room_id"] not in ids for door in room.doorways):
            raise ValueError("蓝图中的房门指向未知房间。")

    updated = IndoorSpace.from_dict(target_space.to_dict())
    updated.name = str(bp.get("name") or updated.name)
    updated.subtitle = str(bp.get("subtitle") or updated.subtitle)[:80]
    updated.theme = str(bp.get("theme") or updated.theme)[:32]
    updated.render_mode = render_mode
    updated.house_style = house_style
    updated.palette = palette
    updated.lighting = lighting
    updated.voxels = voxels
    updated.wall_materials = normalize_surface_materials(bp.get("wall_materials"))
    updated.floor_materials = normalize_surface_materials(bp.get("floor_materials"))
    updated.wall_display_mode = normalize_wall_display_mode(bp.get("wall_display_mode"))
    updated.floor_stack_mode = normalize_floor_stack_mode(bp.get("floor_stack_mode"))
    updated.roof_style = normalize_roof_style(bp.get("roof_style"))
    updated.rooms = rebuilt_rooms
    updated.floors = []
    updated._sync_floors_and_rooms()
    # Apply optional floor labels from blueprint
    if isinstance(bp.get("floors"), list):
        fl_meta = {
            str(f.get("floor_id") or ""): f for f in bp["floors"] if isinstance(f, Mapping) and f.get("floor_id")
        }
        for fl in updated.floors:
            meta = fl_meta.get(fl.floor_id)
            if meta:
                if meta.get("label"):
                    fl.label = str(meta["label"])[:28]
                if meta.get("level") is not None:
                    fl.level = int(meta["level"])
    updated.layout_rev = max(1, int(getattr(target_space, "layout_rev", 1) or 1)) + 1
    return updated


def ensure_space_v28_fields(space: IndoorSpace) -> IndoorSpace:
    """Idempotently hydrate v2.8 optional fields & stable furniture item_ids on any IndoorSpace."""
    space.render_mode = normalize_render_mode(getattr(space, "render_mode", DEFAULT_RENDER_MODE))
    space.layout_rev = max(1, int(getattr(space, "layout_rev", 1) or 1))
    space.house_style = normalize_house_style(getattr(space, "house_style", ""))
    space.palette = normalize_palette(getattr(space, "palette", None), house_style=space.house_style)
    space.lighting = normalize_lighting(getattr(space, "lighting", None))
    space.voxels = normalize_voxels(getattr(space, "voxels", None))
    space.wall_materials = normalize_surface_materials(getattr(space, "wall_materials", None))
    space.floor_materials = normalize_surface_materials(getattr(space, "floor_materials", None))
    space.wall_display_mode = normalize_wall_display_mode(getattr(space, "wall_display_mode", DEFAULT_WALL_DISPLAY_MODE))
    space.floor_stack_mode = normalize_floor_stack_mode(getattr(space, "floor_stack_mode", DEFAULT_FLOOR_STACK_MODE))
    space.roof_style = normalize_roof_style(getattr(space, "roof_style", DEFAULT_ROOF_STYLE))
    for rm in space.rooms:
        rm.furniture = _hydrate_furniture(rm, space.space_id)
    return space


def compact_space_snapshot(space: IndoorSpace) -> dict[str, Any]:
    """Return a clean JSON-serializable snapshot of ``space`` for timeline revisions."""
    return copy.deepcopy(space.to_dict())
