"""Canonical shared routine/outing constants for ``core/``.

Pure stdlib module shared by :mod:`core.living_routine` and :mod:`core.sleep_sync`
so structured outing-to-place mappings have a single source of truth.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

OUTING_KIND_TO_PLACE_KINDS: dict[str, tuple[str, ...]] = {
    "cafe": ("cafe", "teahouse", "bakery"),
    "dining": ("cafe", "restaurant", "dining", "teahouse", "market"),
    "walk": ("park", "beach", "harbor", "plaza", "landmark"),
    "errand": ("market", "bookstore", "shop", "plaza"),
    "social": ("cafe", "plaza", "park", "teahouse", "museum"),
    "transit": ("station", "airport", "harbor", "landmark", "plaza"),
    "travel": ("airport", "station", "harbor", "landmark", "beach"),
    "bookstore": ("bookstore", "library"),
    "library": ("library", "bookstore"),
    "park": ("park", "garden", "beach"),
    "teahouse": ("teahouse", "cafe"),
    "beach": ("beach", "harbor", "coast"),
    "museum": ("museum", "gallery"),
    "market": ("market", "shop", "plaza"),
    "studio": ("studio", "gallery"),
}

# Canonical room kind/id aliases (shared across indoor room resolution & schedule mapping).
SPATIAL_ROOM_ALIASES: dict[str, str] = {
    "living_room": "living",
    "lounge": "living",
    "salon": "living",
    "piano_room": "music",
    "music_room": "music",
    "practice_room": "music",
    "dining_room": "kitchen",
    "dining": "kitchen",
    "tea_room": "kitchen",
    "terrace": "balcony",
    "courtyard": "balcony",
    "atelier": "studio",
    "office": "study",
    "library": "study",
    "bath": "bathroom",
    "washroom": "bathroom",
}

SPATIAL_ROOM_FURNITURE: dict[str, tuple[str, ...]] = {
    "bedroom": ("bed",),
    "music": ("piano",),
    "studio": ("easel", "alchemy_desk"),
    "study": ("desk", "bookshelf"),
    "kitchen": ("kitchen_counter", "dining_table", "tea_table"),
    "living": ("sofa", "armchair", "rug"),
    "balcony": ("telescope", "plant"),
    "bathroom": ("bathtub", "sink"),
}

# Semantic indoor room cues ordered from most specific functional space to general living space.
# Used for neutral CEP v1 host life snapshots (role_state.location / active_calendar_item / busy)
# where private_companion intentionally emits zero map/floorplan/room_id terms.
SPATIAL_ROOM_SEMANTICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "music",
        (
            "琴房", "练琴", "钢琴", "弹琴", "琴凳", "琴键", "弱音踏板", "半踏板", "踏板",
            "乐谱", "独奏会", "独奏", "排练", "乐器", "作曲", "演奏", "练声", "小提琴", "吉他",
            "piano", "rehearse", "rehearsal", "music room", "recital", "instrument",
        ),
    ),
    (
        "studio",
        (
            "画室", "工作室", "工坊", "画画", "绘画", "素描", "插画", "水彩", "手作", "创作", "手账",
            "atelier", "studio", "painting", "drawing", "sketch", "craft",
        ),
    ),
    (
        "bathroom",
        (
            "浴室", "卫浴", "洗手间", "卫生间", "洗澡", "泡澡", "洗漱", "淋浴", "沐浴", "护肤", "刷牙", "洗脸",
            "bathroom", "shower", "bath", "skincare",
        ),
    ),
    (
        "balcony",
        (
            "露台", "阳台", "庭院", "花园", "观景", "吹风", "看星星", "观星", "看夕阳", "浇花", "晾衣服", "望远镜",
            "balcony", "terrace", "stargaze",
        ),
    ),
    (
        "study",
        (
            "书房", "自习", "书斋", "办公", "阅览", "阅读", "读书", "看书", "写字", "写作",
            "学习", "复习", "备课", "日记", "整理笔记", "写代码", "工作台",
            "study", "desk", "office", "reading", "writing", "homework",
        ),
    ),
    (
        "kitchen",
        (
            "厨房", "餐厅", "茶室", "餐厨", "吧台", "做饭", "烹饪", "下厨", "早餐", "早饭",
            "午餐", "午饭", "晚餐", "晚饭", "吃饭", "用餐", "宵夜", "下午茶", "泡茶", "煮茶",
            "泡咖啡", "手冲", "烘焙", "甜点", "煮饭",
            "kitchen", "dining", "cooking", "breakfast", "lunch", "dinner", "bake",
        ),
    ),
    (
        "bedroom",
        (
            "卧室", "寝室", "睡房", "主卧", "卧房", "休眠舱", "睡觉", "入睡", "午睡",
            "赖床", "就寝", "补觉", "早睡", "睡眠", "小憩", "午休", "起床", "醒来",
            "bedroom", "sleep", "nap", "bedtime",
        ),
    ),
    (
        "living",
        (
            "客厅", "起居", "暖桌", "大厅", "会客", "沙发", "看电影", "追剧", "看剧", "发呆", "晒太阳", "休闲",
            "living room", "sofa", "lounge",
        ),
    ),
)

# Neutral outdoor cues for CEP v1 schedule items that have no map place_id/outing_kind.
SPATIAL_OUTDOOR_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cafe", ("咖啡馆", "咖啡厅", "甜品店", "面包房", "cafe", "coffee shop", "bakery")),
    ("park", ("公园", "植物园", "湖边", "散步", "慢跑", "晨跑", "park", "stroll")),
    ("bookstore", ("书店", "旧书店", "买书", "bookstore", "bookshop")),
    ("library", ("图书馆", "library")),
    ("museum", ("博物馆", "美术馆", "音乐厅", "歌剧院", "演奏厅", "画展", "展览", "museum", "gallery", "concert hall", "opera")),
    ("market", ("超市", "集市", "菜市场", "采购", "逛街", "买菜", "商店街", "花店", "market", "shopping", "grocery")),
    ("teahouse", ("茶馆", "茶楼", "茶社", "teahouse")),
    ("beach", ("海边", "海滩", "码头", "灯塔", "海岸", "beach", "harbor")),
)

_ROOM_NAME_SPLIT_RE = re.compile(r"[\s/·•\-—|()（）]+")


def infer_indoor_category_from_text(*texts: str) -> str:
    """Infer canonical indoor room category from ordered host texts (highest-priority text first)."""
    for raw in texts:
        low = str(raw or "").strip().lower()
        if not low:
            continue
        for cat, cues in SPATIAL_ROOM_SEMANTICS:
            if any(cue in low for cue in cues):
                return cat
    return ""


def infer_outdoor_kind_from_text(*texts: str) -> str:
    """Infer canonical outdoor place kind from ordered host texts (returns ``""`` if none)."""
    for raw in texts:
        low = str(raw or "").strip().lower()
        if not low:
            continue
        for kind, cues in SPATIAL_OUTDOOR_CUES:
            if any(cue in low for cue in cues):
                return kind
    return ""


def _room_name_tokens(room: Any) -> list[str]:
    """Return lowercase matching tokens for a ``RoomSpec`` (full name + slash-delimited segments + id)."""
    tokens: list[str] = []
    name = str(getattr(room, "name", "") or "").strip().lower()
    if len(name) >= 2:
        tokens.append(name)
    for part in _ROOM_NAME_SPLIT_RE.split(name):
        part_clean = part.strip()
        if len(part_clean) >= 2 and part_clean not in tokens:
            tokens.append(part_clean)
    rid = str(getattr(room, "room_id", "") or "").strip().lower()
    if len(rid) >= 2 and rid not in tokens:
        tokens.append(rid)
    tokens.sort(key=len, reverse=True)
    return tokens


def resolve_room_in_space(
    space: Any | None,
    *,
    location_text: str = "",
    title_text: str = "",
    detail_text: str = "",
    busy_text: str = "",
    category: str = "",
) -> Any | None:
    """Match an indoor room inside ``space`` using direct room-name match, then semantic category + furniture.

    Zero hardcoded world/city/character lore: inspects ``space.rooms[].name``, ``room_id``, ``kind``,
    and ``furniture`` dynamically.
    """
    rooms: Sequence[Any] = getattr(space, "rooms", None) or ()
    if not rooms:
        return None

    ordered_texts = [
        str(t or "").strip().lower()
        for t in (location_text, title_text, detail_text, busy_text)
        if str(t or "").strip()
    ]

    # 1. Direct match against room names / segments / room_id (location_text has top priority!)
    for txt in ordered_texts:
        best_direct: tuple[int, int, Any] | None = None
        for idx, rm in enumerate(rooms):
            for tok in _room_name_tokens(rm):
                if tok in txt:
                    cand = (len(tok), -idx, rm)
                    if best_direct is None or cand > best_direct:
                        best_direct = cand
                    break
        if best_direct is not None:
            return best_direct[2]

    # 2. Semantic category match against room.kind / room_id / furniture
    eff_cat = str(category or "").strip().lower()
    if eff_cat in SPATIAL_ROOM_ALIASES:
        eff_cat = SPATIAL_ROOM_ALIASES[eff_cat]
    if not eff_cat:
        eff_cat = infer_indoor_category_from_text(location_text, title_text, detail_text, busy_text)
    if not eff_cat:
        return None

    best_scored: tuple[int, int, Any] | None = None
    preferred_furn = SPATIAL_ROOM_FURNITURE.get(eff_cat, ())
    for idx, rm in enumerate(rooms):
        r_kind = str(getattr(rm, "kind", "") or "").strip().lower()
        r_id = str(getattr(rm, "room_id", "") or "").strip().lower()
        r_name = str(getattr(rm, "name", "") or "").strip().lower()
        canon_kind = SPATIAL_ROOM_ALIASES.get(r_kind, r_kind)
        canon_id = SPATIAL_ROOM_ALIASES.get(r_id, r_id)
        score = 0
        if canon_kind == eff_cat:
            score += 60
        elif canon_id == eff_cat:
            score += 50
        elif eff_cat in r_id:
            score += 40
        for cue_cat, cues in SPATIAL_ROOM_SEMANTICS:
            if cue_cat == eff_cat and any(c in r_name for c in cues):
                score += 45
                break
        furn_types = {
            str(item.get("type") or "").strip().lower()
            for item in (getattr(rm, "furniture", None) or ())
            if isinstance(item, Mapping)
        }
        if preferred_furn and furn_types.intersection(preferred_furn):
            score += 30
        if score > 0:
            cand = (score, -idx, rm)
            if best_scored is None or cand > best_scored:
                best_scored = cand
    return best_scored[2] if best_scored is not None else None
