"""Deterministic <5ms, 0-token bespoke IndoorSpace synthesizer for 11 venue archetypes.

Enables every indoor place (café, concert hall, hotel, bookstore, library, airport,
station, park pavilion, teahouse, studio, home) to open a rich, architecturally valid
multi-room SVG floorplan instantly without spending any LLM tokens.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from .world_models import FloorSpec, IndoorSpace, PlaceNode, RoomSpec

ARCHETYPE_NAMES: tuple[str, ...] = (
    "cafe",
    "concert_hall",
    "hotel",
    "bookstore",
    "library",
    "airport",
    "station",
    "park",
    "teahouse",
    "studio",
    "home",
)

VENUE_FURNITURE_TYPES: frozenset[str] = frozenset({
    "coffee_bar",
    "round_table",
    "stage",
    "display_shelf",
    "bench",
})

# v3.3.0 Rich Architectural Venue Style Presets (zero white-box interiors!)
VENUE_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "viennese_cafe": {
        "style_preset": "viennese_cafe",
        "house_style": "french",
        "label": "欧陆百年咖啡馆",
        "palette": {
            "style_preset": "viennese_cafe",
            "wall": "#e6d8be",
            "wallLower": "#4b3121",
            "wall_material": "walnut_wainscot",
            "floor": "#ab7542",
            "wood": "#6b4428",
            "accent": "#7b2d38",
            "fabric": "#8f3b46",
            "glow": "#ffcf7a",
            "trim": "#c9a255",
        },
        "wall_materials": {
            "default": "walnut_wainscot",
            "window_seats": "walnut_wainscot",
            "coffee_counter": "walnut_wainscot",
            "quiet_corner": "walnut_wainscot",
        },
        "floor_materials": {
            "window_seats": "herringbone",
            "coffee_counter": "checkered_marble",
            "quiet_corner": "herringbone",
        },
        "lighting": {
            "preset": "viennese_cafe",
            "kelvin": 2700,
            "pendant_glow": 1.48,
            "ambient_warmth": 0.92,
            "lamps_on_by_default": True,
            "sun_tint": "#ffe0ad",
        },
    },
    "warm_apartment": {
        "style_preset": "warm_apartment",
        "house_style": "classic",
        "label": "暖光木作寓所",
        "palette": {
            "style_preset": "warm_apartment",
            "wall": "#e5dccb",
            "wallLower": "#d6c8b0",
            "wall_material": "venetian_plaster",
            "floor": "#c89e70",
            "wood": "#a7774e",
            "accent": "#7a8f6b",
            "fabric": "#ebe1d2",
            "glow": "#ffd98c",
            "trim": "#f8f1e4",
        },
        "wall_materials": {"default": "venetian_plaster"},
        "floor_materials": {"home_living": "oak_plank", "home_study": "herringbone"},
        "lighting": {
            "preset": "warm_apartment",
            "kelvin": 3000,
            "pendant_glow": 1.18,
            "ambient_warmth": 0.84,
            "lamps_on_by_default": False,
            "sun_tint": "#fff0cf",
        },
    },
    "quiet_library": {
        "style_preset": "quiet_library",
        "house_style": "cabin",
        "label": "静谧典藏书馆",
        "palette": {
            "style_preset": "quiet_library",
            "wall": "#d7c3a3",
            "wallLower": "#7a583b",
            "wall_material": "wood_panel",
            "floor": "#9c7048",
            "wood": "#6d482d",
            "accent": "#3f6349",
            "fabric": "#ccb79a",
            "glow": "#ffc972",
            "trim": "#8c6644",
        },
        "wall_materials": {"default": "wood_panel"},
        "floor_materials": {"default": "herringbone"},
        "lighting": {
            "preset": "quiet_library",
            "kelvin": 2700,
            "pendant_glow": 1.38,
            "ambient_warmth": 0.88,
            "lamps_on_by_default": True,
            "sun_tint": "#ffe2b2",
        },
    },
    "boutique_hotel": {
        "style_preset": "boutique_hotel",
        "house_style": "french",
        "label": "典雅精品套房",
        "palette": {
            "style_preset": "boutique_hotel",
            "wall": "#f3ece1",
            "wallLower": "#e3d6c4",
            "wall_material": "venetian_plaster",
            "floor": "#c7a37c",
            "wood": "#8f6c4e",
            "accent": "#8c6654",
            "fabric": "#eee5d8",
            "glow": "#ffe0a3",
            "trim": "#faf5ec",
        },
        "wall_materials": {"default": "venetian_plaster"},
        "floor_materials": {"suite_living": "woven_rug", "suite_bedroom": "oak_plank"},
        "lighting": {
            "preset": "boutique_hotel",
            "kelvin": 2900,
            "pendant_glow": 1.24,
            "ambient_warmth": 0.85,
            "lamps_on_by_default": False,
            "sun_tint": "#ffedd0",
        },
    },
    "seaside_studio": {
        "style_preset": "seaside_studio",
        "house_style": "coastal",
        "label": "海风采光画室",
        "palette": {
            "style_preset": "seaside_studio",
            "wall": "#f2f4ec",
            "wallLower": "#dfe9e4",
            "wall_material": "venetian_plaster",
            "floor": "#dfd4bd",
            "wood": "#6d96a2",
            "accent": "#5b8d9d",
            "fabric": "#edf2f0",
            "glow": "#ffebb6",
            "trim": "#fbfbf5",
        },
        "wall_materials": {"default": "venetian_plaster"},
        "floor_materials": {"atelier_main": "birch_wood", "exhibition_gallery": "terrazzo"},
        "lighting": {
            "preset": "seaside_studio",
            "kelvin": 3800,
            "pendant_glow": 1.06,
            "ambient_warmth": 0.72,
            "lamps_on_by_default": False,
            "sun_tint": "#fff6e2",
        },
    },
    "garden_tea_house": {
        "style_preset": "garden_tea_house",
        "house_style": "washitsu",
        "label": "庭院花房茶寮",
        "palette": {
            "style_preset": "garden_tea_house",
            "wall": "#ebe5d2",
            "wallLower": "#d4cab0",
            "wall_material": "venetian_plaster",
            "floor": "#c6be94",
            "wood": "#a28354",
            "accent": "#657d5a",
            "fabric": "#e4ddc7",
            "glow": "#ffe1a2",
            "trim": "#856b46",
        },
        "wall_materials": {"default": "venetian_plaster"},
        "floor_materials": {"main_tea_room": "tatami", "private_tea_alcove": "tatami"},
        "lighting": {
            "preset": "garden_tea_house",
            "kelvin": 2850,
            "pendant_glow": 1.32,
            "ambient_warmth": 0.86,
            "lamps_on_by_default": True,
            "sun_tint": "#ffe9be",
        },
    },
}

ARCHETYPE_STYLE_MAP: dict[str, str] = {
    "cafe": "viennese_cafe",
    "home": "warm_apartment",
    "library": "quiet_library",
    "bookstore": "quiet_library",
    "concert_hall": "quiet_library",
    "hotel": "boutique_hotel",
    "studio": "seaside_studio",
    "airport": "seaside_studio",
    "station": "seaside_studio",
    "teahouse": "garden_tea_house",
    "park": "garden_tea_house",
}

# Authoritative canonical place.kind / tag -> venue archetype mapping (zero prose keyword tables).
_PLACE_KIND_TO_ARCHETYPE: dict[str, str] = {
    "concert_hall": "concert_hall",
    "music_hall": "concert_hall",
    "theater": "concert_hall",
    "theatre": "concert_hall",
    "opera": "concert_hall",
    "cafe": "cafe",
    "coffee": "cafe",
    "bakery": "cafe",
    "patisserie": "cafe",
    "bistro": "cafe",
    "restaurant": "cafe",
    "dining": "cafe",
    "teahouse": "teahouse",
    "tea_house": "teahouse",
    "hotel": "hotel",
    "inn": "hotel",
    "resort": "hotel",
    "lodge": "hotel",
    "ryokan": "hotel",
    "bookstore": "bookstore",
    "bookshop": "bookstore",
    "library": "library",
    "archive": "library",
    "airport": "airport",
    "terminal": "airport",
    "station": "station",
    "train_station": "station",
    "subway": "station",
    "tram_stop": "station",
    "harbor": "station",
    "port": "station",
    "pier": "station",
    "studio": "studio",
    "atelier": "studio",
    "gallery": "studio",
    "museum": "studio",
    "workshop": "studio",
    "lab": "studio",
    "park": "park",
    "garden": "park",
    "botanical": "park",
    "beach": "park",
    "coast": "park",
    "plaza": "park",
    "home": "home",
    "apartment": "home",
    "residence": "home",
    "house": "home",
    "dorm": "home",
    "villa": "home",
    "cottage": "home",
    "loft": "home",
    "base": "home",
}

_PAREN_RE = re.compile(r"\s*[\(（][^)）]*[\)）]\s*")


def _clean_place_title(name: str) -> str:
    cleaned = _PAREN_RE.sub("", str(name or "")).strip()
    return cleaned or str(name or "室内空间").strip()


def infer_indoor_archetype(
    place: PlaceNode,
    *,
    prototype_router: Any | None = None,
    query_vector: Any | None = None,
    embed_fn: Any | None = None,
) -> str:
    """Resolve the best venue archetype for any ``PlaceNode`` without keyword tables.

    Priority order (0 LLM calls, <0.3ms when prototype router is enabled):
    1. Authoritative ``place.kind`` (exact match against canonical kind -> archetype map).
    2. Explicit canonical ``place.tags`` (exact tag token match, e.g. ``"concert_hall"``).
    3. Zero-LLM ``<0.3ms`` :class:`core.prototype_router.SemanticPrototypeRouter` over
       the 11 natural-sentence indoor archetype centroids (``tau=0.62`` Fail-Open).
    4. Graceful degradation default (``"home"`` for home/residence, else ``"cafe"``).
    """
    kind = str(place.kind or "").strip().lower().replace("-", "_").replace(" ", "_")
    if kind in ARCHETYPE_NAMES:
        return kind
    if kind in _PLACE_KIND_TO_ARCHETYPE:
        return _PLACE_KIND_TO_ARCHETYPE[kind]

    for raw_tag in (place.tags or ()):
        tag_norm = str(raw_tag or "").strip().lower().replace("-", "_").replace(" ", "_")
        if tag_norm in ARCHETYPE_NAMES:
            return tag_norm
        if tag_norm in _PLACE_KIND_TO_ARCHETYPE:
            return _PLACE_KIND_TO_ARCHETYPE[tag_norm]

    router = prototype_router
    if router is None and embed_fn is not None:
        from .prototype_router import (
            INDOOR_ARCHETYPE_PROTOTYPE_ROUTES,
            get_cached_prototype_router,
        )

        router = get_cached_prototype_router(
            "indoor_archetypes.v1",
            INDOOR_ARCHETYPE_PROTOTYPE_ROUTES,
            embed_fn,
        )

    if router is not None:
        match = None
        if query_vector is not None:
            match = router.match_vector(query_vector)
        else:
            desc = " ".join(
                part
                for part in (
                    str(place.name or "").strip(),
                    str(place.subtitle or "").strip(),
                    str(place.visual_brief or "").strip(),
                )
                if part
            )
            if desc:
                match = router.match_text(desc, embed_fn=embed_fn)
        if match is not None and match.route in ARCHETYPE_NAMES:
            return match.route

    return "home" if (str(getattr(place, "fog_state", "") or "").strip().lower() == "home" or kind in ("residence", "base")) else "cafe"


def _room(
    *,
    room_id: str,
    name: str,
    kind: str,
    flooring: str,
    x: int,
    y: int,
    w: int,
    h: int,
    door: dict[str, Any],
    windows: list[dict[str, Any]],
    furniture: list[dict[str, Any]],
    ambient_text: str,
    anchor_dx: float = 0.48,
    anchor_dy: float = 0.56,
) -> RoomSpec:
    ax = round(x + w * anchor_dx, 1)
    ay = round(y + h * anchor_dy, 1)
    ux = round(min(x + w - 22.0, ax + 38.0), 1)
    uy = round(min(y + h - 22.0, ay + 12.0), 1)
    return RoomSpec(
        room_id=room_id,
        name=name,
        kind=kind,
        floor_id="F1",
        flooring=flooring,
        x=float(x),
        y=float(y),
        w=float(w),
        h=float(h),
        door=door,
        doorways=[dict(door)],
        windows=windows,
        furniture=furniture,
        ambient_text=ambient_text,
        role_anchor={"x": ax, "y": ay},
        user_anchor={"x": ux, "y": uy},
        anchor=[round(ax / 640.0, 4), round(ay / 440.0, 4)],
    )


def _archetype_rooms(arch: str, place_title: str, city: str, brief: str) -> tuple[str, str, list[RoomSpec]]:
    loc_tag = f"{city} · {place_title}" if city else place_title
    brief_suffix = f"（{brief[:36]}）" if brief else ""

    if arch == "cafe":
        rooms = [
            _room(
                room_id="window_seats",
                name="靠窗雅座区",
                kind="dining",
                flooring="herringbone",
                x=32, y=48, w=320, h=200,
                door={"x": 352, "y": 144, "orientation": "right", "radius": 24},
                windows=[{"x": 64, "y": 48, "w": 112, "side": "top"}, {"x": 208, "y": 48, "w": 112, "side": "top"}],
                furniture=[
                    {"type": "arched_window", "label": "欧式高拱窗·左", "x": 64, "y": 48, "w": 112, "h": 14, "rotation": 0, "surface": "wall"},
                    {"type": "arched_window", "label": "欧式高拱窗·右", "x": 208, "y": 48, "w": 112, "h": 14, "rotation": 0, "surface": "wall"},
                    {"type": "curtains", "label": "丝绒落地窗幔", "x": 60, "y": 50, "w": 120, "h": 12, "rotation": 0, "surface": "wall"},
                    {"type": "rug", "label": "波斯暖红织毯", "x": 48, "y": 106, "w": 236, "h": 106, "rotation": 0, "surface": "rug"},
                    {"type": "velvet_banquette", "label": "靠窗丝绒卡座 A", "x": 46, "y": 72, "w": 88, "h": 34, "rotation": 0},
                    {"type": "velvet_banquette", "label": "靠窗丝绒卡座 B", "x": 196, "y": 72, "w": 88, "h": 34, "rotation": 0},
                    {"type": "cafe_table", "label": "大理石铜边圆桌一", "x": 68, "y": 114, "w": 44, "h": 44, "rotation": 0},
                    {"type": "hot_drink", "label": "米朗琪热咖啡", "x": 76, "y": 126, "w": 16, "h": 16, "rotation": 0, "surface": "tabletop"},
                    {"type": "flower_vase", "label": "白玫瑰黄铜花瓶", "x": 92, "y": 126, "w": 14, "h": 14, "rotation": 0, "surface": "tabletop"},
                    {"type": "round_table", "label": "街景大理石圆桌二", "x": 218, "y": 114, "w": 44, "h": 44, "rotation": 0},
                    {"type": "hot_drink", "label": "热可可与鲜奶油", "x": 226, "y": 126, "w": 16, "h": 16, "rotation": 0, "surface": "tabletop"},
                    {"type": "cake_stand", "label": "萨赫巧克力蛋糕架", "x": 242, "y": 126, "w": 16, "h": 16, "rotation": 0, "surface": "tabletop"},
                    {"type": "armchair", "label": "曲木丝绒扶手椅一", "x": 70, "y": 172, "w": 40, "h": 36, "rotation": 0},
                    {"type": "armchair", "label": "曲木丝绒扶手椅二", "x": 246, "y": 168, "w": 40, "h": 36, "rotation": 0},
                    {"type": "pendant_lamp", "label": "黄铜奶白吊灯一", "x": 82, "y": 126, "w": 20, "h": 20, "rotation": 0, "surface": "ceiling"},
                    {"type": "pendant_lamp", "label": "黄铜奶白吊灯二", "x": 232, "y": 126, "w": 20, "h": 20, "rotation": 0, "surface": "ceiling"},
                    {"type": "monstera", "label": "铜盆棕榈绿植", "x": 304, "y": 198, "w": 32, "h": 32, "rotation": 0},
                ],
                ambient_text=f"坐在{place_title}的欧式高拱窗旁，胡桃木护墙与2700K暖金吊灯映着米朗琪咖啡的热气。",
            ),
            _room(
                room_id="coffee_counter",
                name="吧台与甜点柜",
                kind="kitchen",
                flooring="checkered_marble",
                x=352, y=48, w=256, h=200,
                door={"x": 352, "y": 144, "orientation": "left", "radius": 24},
                windows=[{"x": 424, "y": 48, "w": 120, "side": "top"}],
                furniture=[
                    {"type": "bar_counter", "label": "深胡桃木雕花吧台", "x": 408, "y": 80, "w": 150, "h": 40, "rotation": 0},
                    {"type": "espresso_machine", "label": "黄铜拉杆意式咖啡机", "x": 418, "y": 86, "w": 34, "h": 28, "rotation": 0, "surface": "tabletop"},
                    {"type": "hot_drink", "label": "手冲闻香杯", "x": 472, "y": 90, "w": 16, "h": 16, "rotation": 0, "surface": "tabletop"},
                    {"type": "bar_stool", "label": "胡桃黄铜吧台凳一", "x": 414, "y": 132, "w": 26, "h": 26, "rotation": 0},
                    {"type": "bar_stool", "label": "胡桃黄铜吧台凳二", "x": 462, "y": 132, "w": 26, "h": 26, "rotation": 0},
                    {"type": "bar_stool", "label": "胡桃黄铜吧台凳三", "x": 510, "y": 132, "w": 26, "h": 26, "rotation": 0},
                    {"type": "pastry_case", "label": "玻璃镀铜甜品陈列柜", "x": 412, "y": 184, "w": 108, "h": 42, "rotation": 0},
                    {"type": "cake_stand", "label": "肉桂苹果卷蛋糕", "x": 444, "y": 194, "w": 22, "h": 22, "rotation": 0, "surface": "tabletop"},
                    {"type": "coffee_bar", "label": "手冲滤煮与豆罐角", "x": 530, "y": 182, "w": 62, "h": 42, "rotation": 0},
                    {"type": "menu_chalkboard", "label": "手写当日咖啡单黑板", "x": 564, "y": 64, "w": 34, "h": 52, "rotation": 0, "surface": "wall"},
                    {"type": "wall_clock", "label": "复古黄铜挂钟", "x": 572, "y": 126, "w": 24, "h": 24, "rotation": 0, "surface": "wall"},
                    {"type": "pendant_lamp", "label": "吧台暖金吊灯", "x": 460, "y": 96, "w": 22, "h": 22, "rotation": 0, "surface": "ceiling"},
                ],
                ambient_text=f"黄铜咖啡机轻鸣，{place_title}的胡桃木吧台与玻璃甜点柜弥漫着烘焙焦香与肉桂甜意。",
            ),
            _room(
                room_id="quiet_corner",
                name="静谧沙龙报刊角",
                kind="living",
                flooring="herringbone",
                x=32, y=248, w=576, h=152,
                door={"x": 200, "y": 248, "orientation": "top", "radius": 24},
                windows=[{"x": 416, "y": 400, "w": 128, "side": "bottom"}],
                furniture=[
                    {"type": "rug", "label": "沙龙古典织纹地毯", "x": 48, "y": 284, "w": 292, "h": 96, "rotation": 0, "surface": "rug"},
                    {"type": "velvet_banquette", "label": "勃艮第丝绒角落卡座", "x": 48, "y": 304, "w": 122, "h": 42, "rotation": 0},
                    {"type": "cafe_table", "label": "报刊阅读大理石圆桌", "x": 246, "y": 304, "w": 50, "h": 50, "rotation": 0},
                    {"type": "hot_drink", "label": "伯爵红茶与银糖罐", "x": 256, "y": 316, "w": 16, "h": 16, "rotation": 0, "surface": "tabletop"},
                    {"type": "flower_vase", "label": "洋桔梗陶瓷瓶", "x": 274, "y": 316, "w": 14, "h": 14, "rotation": 0, "surface": "tabletop"},
                    {"type": "armchair", "label": "丝绒阅读单椅", "x": 308, "y": 308, "w": 42, "h": 38, "rotation": 0},
                    {"type": "floor_lamp", "label": "古铜褶皱罩落地灯", "x": 362, "y": 310, "w": 26, "h": 26, "rotation": 0},
                    {"type": "bookshelf", "label": "欧洲报刊与文史书架", "x": 418, "y": 264, "w": 128, "h": 28, "rotation": 0},
                    {"type": "mirror", "label": "鎏金巴洛克拱镜", "x": 42, "y": 260, "w": 24, "h": 56, "rotation": 0, "surface": "wall"},
                    {"type": "pendant_lamp", "label": "沙龙暖金吊灯", "x": 230, "y": 312, "w": 22, "h": 22, "rotation": 0, "surface": "ceiling"},
                    {"type": "potted_plant", "label": "高盆琴叶榕", "x": 562, "y": 336, "w": 30, "h": 30, "rotation": 0},
                ],
                ambient_text=f"丝绒卡座、鎏金挂镜与报刊书架围合出{place_title}最静谧的欧陆文学沙龙角落。",
            ),
        ]
        return f"欧陆暖金沙龙与手冲香气 · {loc_tag}{brief_suffix}", f"拱窗外 · {city or place_title}石板街景", rooms

    if arch == "concert_hall":
        rooms = [
            _room(
                room_id="main_stage_hall",
                name="主演奏厅与三角琴舞台",
                kind="music",
                flooring="herringbone",
                x=32, y=48, w=368, h=352,
                door={"x": 400, "y": 196, "orientation": "right", "radius": 24},
                windows=[{"x": 120, "y": 48, "w": 160, "side": "top"}],
                furniture=[
                    {"type": "stage", "label": "弧形演奏舞台", "x": 64, "y": 76, "w": 280, "h": 112, "rotation": 0},
                    {"type": "piano", "label": "音乐会大三角钢琴", "x": 158, "y": 100, "w": 92, "h": 54, "rotation": 0},
                    {"type": "bench", "label": "前排听众席", "x": 88, "y": 244, "w": 248, "h": 34, "rotation": 0},
                    {"type": "bench", "label": "中排听众席", "x": 88, "y": 308, "w": 248, "h": 34, "rotation": 0},
                ],
                ambient_text=f"站在{place_title}的主演奏厅中，木质声学穹顶与琴键余韵在空气里缓缓回荡。",
            ),
            _room(
                room_id="backstage_lounge",
                name="后台候场休息室",
                kind="living",
                flooring="woven_rug",
                x=400, y=48, w=208, h=176,
                door={"x": 400, "y": 128, "orientation": "left", "radius": 24},
                windows=[{"x": 464, "y": 48, "w": 96, "side": "top"}],
                furniture=[
                    {"type": "sofa", "label": "休息沙发", "x": 462, "y": 92, "w": 116, "h": 40, "rotation": 0},
                    {"type": "lamp", "label": "化妆镜暖灯", "x": 560, "y": 164, "w": 24, "h": 24, "rotation": 0},
                    {"type": "tea_table", "label": "润喉茶几", "x": 468, "y": 152, "w": 68, "h": 36, "rotation": 0},
                ],
                ambient_text=f"演出前后的静谧后台，桌边还放着温热的花茶与乐谱夹。",
            ),
            _room(
                room_id="score_foyer",
                name="乐谱廊厅",
                kind="hallway",
                flooring="terrazzo",
                x=400, y=224, w=208, h=176,
                door={"x": 400, "y": 288, "orientation": "left", "radius": 24},
                windows=[{"x": 464, "y": 400, "w": 96, "side": "bottom"}],
                furniture=[
                    {"type": "display_shelf", "label": "节目单与唱片展柜", "x": 462, "y": 244, "w": 130, "h": 32, "rotation": 0},
                    {"type": "armchair", "label": "廊厅休息椅", "x": 462, "y": 334, "w": 40, "h": 38, "rotation": 0},
                    {"type": "plant", "label": "典雅琴叶榕", "x": 544, "y": 332, "w": 30, "h": 30, "rotation": 0},
                ],
                ambient_text=f"步入{place_title}的乐谱长廊，墙面陈列着历年音乐会海报与珍藏唱片。",
            ),
        ]
        return f"金色声场与回响 · {loc_tag}{brief_suffix}", f"音乐厅外 · {city or place_title}", rooms

    if arch == "hotel":
        rooms = [
            _room(
                room_id="suite_living",
                name="景观套房会客厅",
                kind="living",
                flooring="woven_rug",
                x=32, y=48, w=320, h=208,
                door={"x": 352, "y": 144, "orientation": "right", "radius": 24},
                windows=[{"x": 88, "y": 48, "w": 184, "side": "top"}],
                furniture=[
                    {"type": "sofa", "label": "套房布艺沙发", "x": 76, "y": 96, "w": 136, "h": 42, "rotation": 0},
                    {"type": "tea_table", "label": "大理石茶几", "x": 100, "y": 156, "w": 88, "h": 42, "rotation": 0},
                    {"type": "armchair", "label": "观景单椅", "x": 244, "y": 112, "w": 44, "h": 42, "rotation": 0},
                    {"type": "plant", "label": "室内绿植", "x": 292, "y": 196, "w": 30, "h": 30, "rotation": 0},
                    {"type": "photo_frame", "label": "旅途回忆相框", "x": 36, "y": 116, "w": 14, "h": 36, "rotation": 90, "surface": "wall"},
                ],
                ambient_text=f"站在{place_title}的高层落地窗前，远处的城市天际线一览无余。",
            ),
            _room(
                room_id="suite_bedroom",
                name="静谧主卧",
                kind="bedroom",
                flooring="oak_plank",
                x=352, y=48, w=256, h=208,
                door={"x": 352, "y": 144, "orientation": "left", "radius": 24},
                windows=[{"x": 424, "y": 48, "w": 120, "side": "top"}],
                furniture=[
                    {"type": "bed", "label": "云朵双人床", "x": 420, "y": 92, "w": 132, "h": 92, "rotation": 0},
                    {"type": "lamp", "label": "床头暖灯", "x": 564, "y": 96, "w": 24, "h": 24, "rotation": 0},
                    {"type": "rug", "label": "床边柔毯", "x": 416, "y": 192, "w": 124, "h": 40, "rotation": 0},
                ],
                ambient_text=f"{place_title}的卧室安静温暖，柔软床品让人卸下旅途疲惫。",
            ),
            _room(
                room_id="window_desk_corner",
                name="临窗书桌与茶吧角",
                kind="study",
                flooring="herringbone",
                x=32, y=256, w=576, h=144,
                door={"x": 208, "y": 256, "orientation": "top", "radius": 24},
                windows=[{"x": 160, "y": 400, "w": 224, "side": "bottom"}],
                furniture=[
                    {"type": "desk", "label": "临窗写字台", "x": 52, "y": 312, "w": 124, "h": 46, "rotation": 0},
                    {"type": "coffee_bar", "label": "迷你手冲茶吧", "x": 356, "y": 292, "w": 156, "h": 40, "rotation": 0},
                    {"type": "lamp", "label": "台灯", "x": 186, "y": 320, "w": 24, "h": 24, "rotation": 0},
                ],
                ambient_text=f"在{place_title}的临窗书桌旁整理明信片与行程手账。",
            ),
        ]
        return f"旅途下榻套房 · {loc_tag}{brief_suffix}", f"窗外 · {city or place_title}全景", rooms

    if arch == "bookstore":
        rooms = [
            _room(
                room_id="reading_table_zone",
                name="阅览长桌区",
                kind="study",
                flooring="oak_plank",
                x=32, y=48, w=328, h=208,
                door={"x": 360, "y": 144, "orientation": "right", "radius": 24},
                windows=[{"x": 88, "y": 48, "w": 168, "side": "top"}],
                furniture=[
                    {"type": "dining_table", "label": "实木阅览长桌", "x": 76, "y": 100, "w": 152, "h": 64, "rotation": 0},
                    {"type": "lamp", "label": "绿色护眼台灯", "x": 140, "y": 120, "w": 24, "h": 24, "rotation": 0},
                    {"type": "display_shelf", "label": "新书推荐台", "x": 248, "y": 72, "w": 54, "h": 110, "rotation": 0},
                ],
                ambient_text=f"{place_title}的木质长桌上摊开着翻到一半的画册与便签。",
            ),
            _room(
                room_id="bookshelf_aisle",
                name="木质书架走廊",
                kind="study",
                flooring="herringbone",
                x=360, y=48, w=248, h=352,
                door={"x": 360, "y": 144, "orientation": "left", "radius": 24},
                windows=[{"x": 440, "y": 48, "w": 104, "side": "top"}],
                furniture=[
                    {"type": "bookshelf", "label": "人文典藏书架", "x": 422, "y": 84, "w": 160, "h": 34, "rotation": 0},
                    {"type": "bookshelf", "label": "艺术画册书架", "x": 422, "y": 172, "w": 160, "h": 34, "rotation": 0},
                    {"type": "bookshelf", "label": "独立出版书架", "x": 422, "y": 264, "w": 160, "h": 34, "rotation": 0},
                    {"type": "bench", "label": "走廊读书记事凳", "x": 436, "y": 336, "w": 112, "h": 30, "rotation": 0},
                ],
                ambient_text=f"纸墨清香弥漫在{place_title}高耸的木质书架之间。",
            ),
            _room(
                room_id="window_tea_nook",
                name="靠窗茶水角",
                kind="tea",
                flooring="oak_plank",
                x=32, y=256, w=328, h=144,
                door={"x": 196, "y": 256, "orientation": "top", "radius": 24},
                windows=[{"x": 96, "y": 400, "w": 176, "side": "bottom"}],
                furniture=[
                    {"type": "round_table", "label": "窗边小圆桌", "x": 88, "y": 312, "w": 52, "h": 52, "rotation": 0},
                    {"type": "armchair", "label": "阅读扶手椅", "x": 176, "y": 316, "w": 44, "h": 42, "rotation": 0},
                    {"type": "plant", "label": "窗台绿植", "x": 284, "y": 324, "w": 30, "h": 30, "rotation": 0},
                ],
                ambient_text=f"在{place_title}的靠窗角落捧一本书配一杯温热茶饮。",
            ),
        ]
        return f"纸墨与静读角落 · {loc_tag}{brief_suffix}", f"窗外 · {city or place_title}书街", rooms

    if arch == "library":
        rooms = [
            _room(
                room_id="reading_hall",
                name="静谧阅览大厅",
                kind="study",
                flooring="herringbone",
                x=32, y=48, w=360, h=208,
                door={"x": 392, "y": 144, "orientation": "right", "radius": 24},
                windows=[{"x": 80, "y": 48, "w": 240, "side": "top"}],
                furniture=[
                    {"type": "desk", "label": "阅览长案 A", "x": 56, "y": 86, "w": 118, "h": 44, "rotation": 0},
                    {"type": "desk", "label": "阅览长案 B", "x": 206, "y": 86, "w": 124, "h": 44, "rotation": 0},
                    {"type": "lamp", "label": "黄铜阅览灯", "x": 182, "y": 148, "w": 24, "h": 24, "rotation": 0},
                    {"type": "bench", "label": "木质阅览长椅", "x": 56, "y": 198, "w": 114, "h": 30, "rotation": 0},
                ],
                ambient_text=f"阳光斜落进{place_title}的阅览大厅，只有翻动书页的细微沙沙声。",
            ),
            _room(
                room_id="archive_stacks",
                name="典藏书架区",
                kind="study",
                flooring="oak_plank",
                x=392, y=48, w=216, h=352,
                door={"x": 392, "y": 144, "orientation": "left", "radius": 24},
                windows=[{"x": 456, "y": 48, "w": 96, "side": "top"}],
                furniture=[
                    {"type": "bookshelf", "label": "特藏书架一", "x": 448, "y": 92, "w": 136, "h": 34, "rotation": 0},
                    {"type": "bookshelf", "label": "特藏书架二", "x": 448, "y": 184, "w": 136, "h": 34, "rotation": 0},
                    {"type": "bookshelf", "label": "特藏书架三", "x": 448, "y": 276, "w": 136, "h": 34, "rotation": 0},
                ],
                ambient_text=f"穿过{place_title}整齐的书库通道，寻找心仪的典籍。",
            ),
            _room(
                room_id="window_study_nook",
                name="临窗自习角",
                kind="study",
                flooring="oak_plank",
                x=32, y=256, w=360, h=144,
                door={"x": 204, "y": 256, "orientation": "top", "radius": 24},
                windows=[{"x": 104, "y": 400, "w": 208, "side": "bottom"}],
                furniture=[
                    {"type": "desk", "label": "临窗单人书桌", "x": 60, "y": 310, "w": 112, "h": 44, "rotation": 0},
                    {"type": "armchair", "label": "安静阅读椅", "x": 252, "y": 314, "w": 42, "h": 40, "rotation": 0},
                    {"type": "plant", "label": "绿植", "x": 324, "y": 324, "w": 28, "h": 28, "rotation": 0},
                ],
                ambient_text=f"靠窗的一隅光线柔和，在{place_title}专心做笔记与查阅资料。",
            ),
        ]
        return f"静谧典藏与光影 · {loc_tag}{brief_suffix}", f"窗外 · {city or place_title}林荫", rooms

    if arch == "airport":
        rooms = [
            _room(
                room_id="boarding_concourse",
                name="候机落地窗廊",
                kind="hallway",
                flooring="terrazzo",
                x=32, y=48, w=576, h=192,
                door={"x": 312, "y": 240, "orientation": "bottom", "radius": 24},
                windows=[{"x": 72, "y": 48, "w": 208, "side": "top"}, {"x": 344, "y": 48, "w": 208, "side": "top"}],
                furniture=[
                    {"type": "bench", "label": "候机长排座椅 A", "x": 76, "y": 106, "w": 184, "h": 34, "rotation": 0},
                    {"type": "bench", "label": "候机长排座椅 B", "x": 360, "y": 106, "w": 184, "h": 34, "rotation": 0},
                    {"type": "display_shelf", "label": "航班信息与纪念柜", "x": 276, "y": 144, "w": 76, "h": 34, "rotation": 0},
                ],
                ambient_text=f"透过{place_title}宽阔的落地玻璃，跑道与远方的云层尽收眼底。",
            ),
            _room(
                room_id="vip_lounge",
                name="贵宾休息角",
                kind="living",
                flooring="woven_rug",
                x=32, y=240, w=320, h=160,
                door={"x": 352, "y": 312, "orientation": "right", "radius": 24},
                windows=[{"x": 96, "y": 400, "w": 176, "side": "bottom"}],
                furniture=[
                    {"type": "sofa", "label": "候机软沙发", "x": 64, "y": 292, "w": 124, "h": 42, "rotation": 0},
                    {"type": "round_table", "label": "休息圆茶几", "x": 216, "y": 296, "w": 48, "h": 48, "rotation": 0},
                    {"type": "plant", "label": "旅途绿植", "x": 252, "y": 356, "w": 28, "h": 28, "rotation": 0},
                ],
                ambient_text=f"登机前的片刻悠闲，在{place_title}的休息角整理登机牌与随身小物。",
            ),
            _room(
                room_id="terminal_cafe",
                name="航站轻食咖啡吧",
                kind="kitchen",
                flooring="slate_tile",
                x=352, y=240, w=256, h=160,
                door={"x": 352, "y": 312, "orientation": "left", "radius": 24},
                windows=[{"x": 424, "y": 400, "w": 120, "side": "bottom"}],
                furniture=[
                    {"type": "coffee_bar", "label": "航站咖啡吧台", "x": 414, "y": 266, "w": 168, "h": 40, "rotation": 0},
                    {"type": "round_table", "label": "登机前小桌", "x": 448, "y": 332, "w": 46, "h": 46, "rotation": 0},
                ],
                ambient_text=f"出发前在{place_title}买一杯热拿铁，静候登机广播响起。",
            ),
        ]
        return f"启程与远方云端 · {loc_tag}{brief_suffix}", f"停机坪 · {city or place_title}", rooms

    if arch == "station":
        rooms = [
            _room(
                room_id="waiting_concourse",
                name="复古候车大厅",
                kind="hallway",
                flooring="slate_tile",
                x=32, y=48, w=368, h=352,
                door={"x": 400, "y": 196, "orientation": "right", "radius": 24},
                windows=[{"x": 96, "y": 48, "w": 224, "side": "top"}],
                furniture=[
                    {"type": "bench", "label": "木质候车长椅一", "x": 84, "y": 116, "w": 240, "h": 34, "rotation": 0},
                    {"type": "bench", "label": "木质候车长椅二", "x": 84, "y": 220, "w": 240, "h": 34, "rotation": 0},
                    {"type": "display_shelf", "label": "列车时刻展板", "x": 120, "y": 324, "w": 168, "h": 32, "rotation": 0},
                ],
                ambient_text=f"广播轻声报出站台号，{place_title}的大厅沐浴在拱窗洒下的光影里。",
            ),
            _room(
                room_id="station_tea_bar",
                name="站内茶歇角",
                kind="kitchen",
                flooring="terrazzo",
                x=400, y=48, w=208, h=352,
                door={"x": 400, "y": 196, "orientation": "left", "radius": 24},
                windows=[{"x": 456, "y": 48, "w": 104, "side": "top"}],
                furniture=[
                    {"type": "coffee_bar", "label": "站台热饮吧", "x": 436, "y": 96, "w": 136, "h": 42, "rotation": 0},
                    {"type": "round_table", "label": "候车小圆桌", "x": 476, "y": 216, "w": 52, "h": 52, "rotation": 0},
                    {"type": "lamp", "label": "复古壁灯", "x": 544, "y": 324, "w": 24, "h": 24, "rotation": 0},
                ],
                ambient_text=f"等车间隙在{place_title}的茶歇角喝口热饮，看往来旅人。",
            ),
        ]
        return f"铁道与出发钟声 · {loc_tag}{brief_suffix}", f"站台外 · {city or place_title}", rooms

    if arch == "park":
        rooms = [
            _room(
                room_id="glass_conservatory",
                name="玻璃花房温室",
                kind="balcony",
                flooring="slate_tile",
                x=32, y=48, w=328, h=352,
                door={"x": 360, "y": 208, "orientation": "right", "radius": 24},
                windows=[{"x": 80, "y": 48, "w": 224, "side": "top"}, {"x": 80, "y": 400, "w": 224, "side": "bottom"}],
                furniture=[
                    {"type": "plant", "label": "热带蕨类花坛", "x": 76, "y": 96, "w": 42, "h": 42, "rotation": 0},
                    {"type": "plant", "label": "白山茶花丛", "x": 268, "y": 96, "w": 42, "h": 42, "rotation": 0},
                    {"type": "round_table", "label": "花房铸铁圆桌", "x": 168, "y": 196, "w": 54, "h": 54, "rotation": 0},
                    {"type": "bench", "label": "花影木长椅", "x": 100, "y": 312, "w": 180, "h": 34, "rotation": 0},
                ],
                ambient_text=f"步入{place_title}的玻璃花房，满室草木清香与斑驳日光。",
            ),
            _room(
                room_id="garden_pavilion",
                name="林间休憩亭台",
                kind="courtyard",
                flooring="oak_plank",
                x=360, y=48, w=248, h=352,
                door={"x": 360, "y": 208, "orientation": "left", "radius": 24},
                windows=[{"x": 424, "y": 48, "w": 128, "side": "top"}],
                furniture=[
                    {"type": "tea_table", "label": "原木观景茶桌", "x": 440, "y": 144, "w": 88, "h": 52, "rotation": 0},
                    {"type": "bench", "label": "凭栏长椅", "x": 416, "y": 268, "w": 144, "h": 34, "rotation": 0},
                    {"type": "plant", "label": "庭院松景", "x": 540, "y": 332, "w": 34, "h": 34, "rotation": 0},
                ],
                ambient_text=f"微风拂过{place_title}的木质亭台，树影在地板上轻轻摇曳。",
            ),
        ]
        return f"玻璃花房与林间亭 · {loc_tag}{brief_suffix}", f"林荫外 · {city or place_title}", rooms

    if arch == "teahouse":
        rooms = [
            _room(
                room_id="main_tea_room",
                name="临水主茶席",
                kind="tea",
                flooring="tatami",
                x=32, y=48, w=344, h=224,
                door={"x": 376, "y": 152, "orientation": "right", "radius": 24},
                windows=[{"x": 88, "y": 48, "w": 216, "side": "top"}],
                furniture=[
                    {"type": "tea_table", "label": "乌木功夫茶案", "x": 128, "y": 116, "w": 124, "h": 64, "rotation": 0},
                    {"type": "rug", "label": "蔺草蒲团席", "x": 100, "y": 100, "w": 180, "h": 96, "rotation": 0},
                    {"type": "lamp", "label": "宣纸落地宫灯", "x": 316, "y": 92, "w": 26, "h": 26, "rotation": 0},
                ],
                ambient_text=f"炭火烹茶，{place_title}的主茶席飘散着清雅茗香。",
            ),
            _room(
                room_id="private_tea_alcove",
                name="和风雅室包间",
                kind="tea",
                flooring="tatami",
                x=376, y=48, w=232, h=224,
                door={"x": 376, "y": 152, "orientation": "left", "radius": 24},
                windows=[{"x": 448, "y": 48, "w": 104, "side": "top"}],
                furniture=[
                    {"type": "tea_table", "label": "静心小茶几", "x": 452, "y": 132, "w": 84, "h": 48, "rotation": 0},
                    {"type": "display_shelf", "label": "茶器博古架", "x": 428, "y": 76, "w": 132, "h": 30, "rotation": 0},
                    {"type": "plant", "label": "青竹盆景", "x": 544, "y": 212, "w": 30, "h": 30, "rotation": 0},
                ],
                ambient_text=f"拉上障子门，在{place_title}的雅室里静听水声。",
            ),
            _room(
                room_id="veranda_corridor",
                name="赏景竹廊",
                kind="courtyard",
                flooring="oak_plank",
                x=32, y=272, w=576, h=128,
                door={"x": 208, "y": 272, "orientation": "top", "radius": 24},
                windows=[{"x": 128, "y": 400, "w": 320, "side": "bottom"}],
                furniture=[
                    {"type": "bench", "label": "临水木廊椅", "x": 120, "y": 324, "w": 164, "h": 32, "rotation": 0},
                    {"type": "plant", "label": "庭廊绿竹", "x": 468, "y": 320, "w": 34, "h": 34, "rotation": 0},
                ],
                ambient_text=f"凭栏小坐，{place_title}的庭廊外水波微漾。",
            ),
        ]
        return f"烹茶听风雅舍 · {loc_tag}{brief_suffix}", f"庭外 · {city or place_title}水巷", rooms

    if arch == "studio":
        rooms = [
            _room(
                room_id="atelier_main",
                name="采光主创作区",
                kind="atelier",
                flooring="oak_plank",
                x=32, y=48, w=352, h=224,
                door={"x": 384, "y": 152, "orientation": "right", "radius": 24},
                windows=[{"x": 88, "y": 48, "w": 224, "side": "top"}],
                furniture=[
                    {"type": "easel", "label": "松木大画架", "x": 88, "y": 104, "w": 54, "h": 54, "rotation": 0},
                    {"type": "desk", "label": "颜料与工作长桌", "x": 186, "y": 112, "w": 136, "h": 52, "rotation": 0},
                    {"type": "plant", "label": "散尾葵", "x": 316, "y": 208, "w": 32, "h": 32, "rotation": 0},
                ],
                ambient_text=f"北向天光照亮{place_title}的画布与工作台，灵感随笔触蔓延。",
            ),
            _room(
                room_id="exhibition_gallery",
                name="作品陈列廊",
                kind="living",
                flooring="terrazzo",
                x=384, y=48, w=224, h=352,
                door={"x": 384, "y": 152, "orientation": "left", "radius": 24},
                windows=[{"x": 448, "y": 48, "w": 104, "side": "top"}],
                furniture=[
                    {"type": "display_shelf", "label": "画作与器物展架", "x": 424, "y": 92, "w": 144, "h": 34, "rotation": 0},
                    {"type": "bench", "label": "展廊观画长凳", "x": 436, "y": 208, "w": 124, "h": 32, "rotation": 0},
                    {"type": "display_shelf", "label": "手作收藏柜", "x": 424, "y": 312, "w": 144, "h": 34, "rotation": 0},
                ],
                ambient_text=f"缓步穿过{place_title}的陈列廊，欣赏近期完成的作品与草稿。",
            ),
            _room(
                room_id="inspiration_corner",
                name="灵感休憩角",
                kind="study",
                flooring="woven_rug",
                x=32, y=272, w=352, h=128,
                door={"x": 196, "y": 272, "orientation": "top", "radius": 24},
                windows=[{"x": 112, "y": 400, "w": 176, "side": "bottom"}],
                furniture=[
                    {"type": "sofa", "label": "布艺短沙发", "x": 52, "y": 326, "w": 112, "h": 40, "rotation": 0},
                    {"type": "bookshelf", "label": "画册灵感书架", "x": 248, "y": 296, "w": 112, "h": 32, "rotation": 0},
                ],
                ambient_text=f"画累了就在{place_title}的角落翻翻画册、喝口热茶。",
            ),
        ]
        return f"采光创作空间 · {loc_tag}{brief_suffix}", f"窗外 · {city or place_title}艺术街区", rooms

    # Default / home archetype
    rooms = [
        _room(
            room_id="home_living",
            name="暖光客厅",
            kind="living",
            flooring="oak_plank",
            x=32, y=48, w=328, h=200,
            door={"x": 360, "y": 144, "orientation": "right", "radius": 24},
            windows=[{"x": 96, "y": 48, "w": 176, "side": "top"}],
            furniture=[
                {"type": "sofa", "label": "柔软布艺沙发", "x": 64, "y": 84, "w": 128, "h": 42, "rotation": 0},
                {"type": "tea_table", "label": "原木茶几", "x": 86, "y": 142, "w": 82, "h": 40, "rotation": 0},
                {"type": "rug", "label": "米白编织地毯", "x": 56, "y": 78, "w": 152, "h": 112, "rotation": 0},
                {"type": "plant", "label": "琴叶榕", "x": 292, "y": 194, "w": 30, "h": 30, "rotation": 0},
                {"type": "photo_frame", "label": "旅途回忆相框", "x": 36, "y": 118, "w": 14, "h": 38, "rotation": 90, "surface": "wall"},
            ],
            ambient_text=f"暖黄灯光洒满{place_title}的客厅，窗外微风安静拂过。",
        ),
        _room(
            room_id="home_study",
            name="静谧书房",
            kind="study",
            flooring="herringbone",
            x=360, y=48, w=248, h=200,
            door={"x": 360, "y": 144, "orientation": "left", "radius": 24},
            windows=[{"x": 424, "y": 48, "w": 112, "side": "top"}],
            furniture=[
                {"type": "desk", "label": "靠窗写字台", "x": 416, "y": 92, "w": 124, "h": 46, "rotation": 0},
                {"type": "bookshelf", "label": "整墙原木书架", "x": 416, "y": 188, "w": 144, "h": 32, "rotation": 0},
                {"type": "lamp", "label": "暖调台灯", "x": 556, "y": 100, "w": 24, "h": 24, "rotation": 0},
            ],
            ambient_text=f"在{place_title}的书桌旁翻阅书页、记下今日灵感。",
        ),
        _room(
            room_id="home_bedroom",
            name="温馨卧室",
            kind="bedroom",
            flooring="oak_plank",
            x=32, y=248, w=328, h=152,
            door={"x": 200, "y": 248, "orientation": "top", "radius": 24},
            windows=[{"x": 112, "y": 400, "w": 144, "side": "bottom"}],
            furniture=[
                {"type": "bed", "label": "舒适双人床", "x": 48, "y": 294, "w": 118, "h": 86, "rotation": 0},
                {"type": "lamp", "label": "床头小夜灯", "x": 252, "y": 308, "w": 24, "h": 24, "rotation": 0},
                {"type": "photo_frame", "label": "旅途明信片画框", "x": 36, "y": 272, "w": 14, "h": 36, "rotation": 90, "surface": "wall"},
            ],
            ambient_text=f"夜色温柔，{place_title}的卧室安静而安心。",
        ),
        _room(
            room_id="home_kitchen",
            name="厨餐茶歇角",
            kind="kitchen",
            flooring="terrazzo",
            x=360, y=248, w=248, h=152,
            door={"x": 360, "y": 312, "orientation": "left", "radius": 24},
            windows=[{"x": 440, "y": 400, "w": 104, "side": "bottom"}],
            furniture=[
                {"type": "kitchen_counter", "label": "料理备餐台", "x": 422, "y": 266, "w": 160, "h": 36, "rotation": 0},
                {"type": "dining_table", "label": "双人餐桌", "x": 436, "y": 324, "w": 96, "h": 52, "rotation": 0},
            ],
            ambient_text=f"在{place_title}的厨餐角煮一壶热茶，准备简单温暖的点心。",
        ),
    ]
    return f"暖光日常居所 · {loc_tag}{brief_suffix}", f"窗外 · {city or place_title}", rooms


def indoor_id(world_id: str, place_id: str) -> str:
    """Derive a stable ID from untruncated Unicode identifiers in both scopes."""
    identity = f"{len(world_id)}:{world_id}{place_id}".encode()
    return "indoor:" + hashlib.sha256(identity).hexdigest()[:24]


def synthesize_archetype_indoor_space(
    place: PlaceNode,
    *,
    world_id: str | None = None,
    theme_id: str = "muji_paper",
    archetype_override: str | None = None,
    prototype_router: Any | None = None,
    query_vector: Any | None = None,
    embed_fn: Any | None = None,
) -> IndoorSpace:
    """Synthesize a bespoke multi-room ``IndoorSpace`` for ``place`` in <5ms (0 tokens)."""
    arch = (
        str(archetype_override).strip().lower()
        if archetype_override and str(archetype_override).strip().lower() in ARCHETYPE_NAMES
        else infer_indoor_archetype(
            place,
            prototype_router=prototype_router,
            query_vector=query_vector,
            embed_fn=embed_fn,
        )
    )
    title = _clean_place_title(place.name)
    subtitle, exterior_label, rooms = _archetype_rooms(arch, title, place.city or "", place.visual_brief or "")

    space_id = indoor_id(str(world_id or place.world_id or ""), place.place_id)
    style_key = ARCHETYPE_STYLE_MAP.get(arch, "warm_apartment")
    style_preset = VENUE_STYLE_PRESETS.get(style_key, VENUE_STYLE_PRESETS["warm_apartment"])
    floor_mats = dict(style_preset.get("floor_materials") or {})
    for rm in rooms:
        if rm.room_id not in floor_mats and rm.flooring:
            floor_mats[rm.room_id] = rm.flooring
    space = IndoorSpace(
        space_id=space_id,
        place_id=place.place_id,
        world_id=str(world_id or place.world_id or ""),
        name=title,
        subtitle=subtitle[:120],
        theme=str(theme_id or "muji_paper"),
        viewbox="0 0 640 440",
        exterior_label=exterior_label[:80],
        backdrop_mode="vector",
        floors=[FloorSpec(floor_id="F1", label="1层", level=1, rooms=rooms)],
        house_style=str(style_preset.get("house_style") or "classic"),
        palette=dict(style_preset.get("palette") or {}),
        wall_materials=dict(style_preset.get("wall_materials") or {}),
        floor_materials=floor_mats,
        lighting=dict(style_preset.get("lighting") or {}),
    )
    setattr(space, "origin_kind", "archetype")
    setattr(space, "archetype", arch)
    setattr(space, "venue_style", style_key)
    setattr(space, "designed_by", "system")
    setattr(space, "vision_review_json", "")
    return space


def maybe_upgrade_legacy_archetype_space(
    space: IndoorSpace | None,
    place: PlaceNode | None = None,
) -> IndoorSpace | None:
    """Auto-upgrade untouched pre-v3.3.0 legacy archetype rows in-place to rich v3.3.0 presets.

    NEVER touches user-customized spaces: requires ``layout_rev <= 1``, ``origin_kind == "archetype"``,
    ``designed_by in ("", "system")``, zero voxel edits, and empty/missing ``palette`` or ``wall_materials``.
    """
    if space is None:
        return None
    if int(getattr(space, "layout_rev", 1) or 1) > 1:
        return None
    if str(getattr(space, "origin_kind", "") or "").strip().lower() != "archetype":
        return None
    if str(getattr(space, "designed_by", "") or "").strip().lower() not in ("", "system"):
        return None
    has_palette = isinstance(space.palette, dict) and bool(space.palette)
    has_wall_mats = isinstance(space.wall_materials, dict) and bool(space.wall_materials)
    if has_palette and has_wall_mats:
        return None
    if has_palette and str(space.palette.get("style_preset") or "").strip():
        return None
    if isinstance(space.voxels, dict) and bool(space.voxels.get("blocks")):
        return None

    raw_arch = str(getattr(space, "archetype", "") or "").strip().lower()
    arch = raw_arch if raw_arch in ARCHETYPE_NAMES else (infer_indoor_archetype(place) if place is not None else "")
    if arch not in ARCHETYPE_NAMES:
        return None

    target_place = place or PlaceNode(
        place_id=space.place_id or "place",
        world_id=space.world_id,
        name=space.name or "室内空间",
        kind=arch,
        indoor_or_outdoor="indoor",
    )
    synthesized = synthesize_archetype_indoor_space(
        target_place,
        world_id=space.world_id,
        theme_id=space.theme or "muji_paper",
        archetype_override=arch,
    )
    upgraded = IndoorSpace(
        space_id=space.space_id,
        place_id=space.place_id,
        world_id=space.world_id,
        name=space.name or synthesized.name,
        subtitle=synthesized.subtitle,
        theme=space.theme or synthesized.theme,
        viewbox=synthesized.viewbox,
        exterior_label=synthesized.exterior_label,
        backdrop_mode=synthesized.backdrop_mode,
        floors=synthesized.floors,
        is_mobile_base=space.is_mobile_base,
        mobile_base_kind=space.mobile_base_kind,
        mobile_base_label=space.mobile_base_label,
        render_mode=space.render_mode,
        layout_rev=int(getattr(space, "layout_rev", 1) or 1),
        house_style=synthesized.house_style,
        palette=dict(synthesized.palette),
        lighting=dict(synthesized.lighting),
        voxels=dict(space.voxels or {}),
        wall_materials=dict(synthesized.wall_materials),
        floor_materials=dict(synthesized.floor_materials),
        wall_display_mode=space.wall_display_mode,
        floor_stack_mode=space.floor_stack_mode,
        roof_style=space.roof_style,
    )
    setattr(upgraded, "origin_kind", "archetype")
    setattr(upgraded, "archetype", arch)
    setattr(upgraded, "venue_style", str(getattr(synthesized, "venue_style", "") or ""))
    setattr(upgraded, "designed_by", "system")
    setattr(upgraded, "vision_review_json", str(getattr(space, "vision_review_json", "") or ""))
    return upgraded
