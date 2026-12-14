"""Built-in WorldPack v2 preset loader, safe ``.json`` & ``.worldpack.zip``
export/import (with ZipSlip, ZipBomb & schema guards), and deterministic
Conversational NL World Builder.
"""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .city_seeds import REAL_CITY_SEEDS as _CANONICAL_REAL_CITY_SEEDS
from .world_models import (
    DEFAULT_CENTER_LAT,
    DEFAULT_CENTER_LNG,
    DEFAULT_ROLE_ID,
    DEFAULT_ROLE_NAME,
    IndoorSpace,
    JourneyLog,
    PhotoPin,
    PlaceMemory,
    PlaceNode,
    RoomSpec,
    TransitEdge,
    World,
    new_id,
    utc_now_iso,
)

WORLDPACK_SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = "map_companion.worldpack.v1"
MAX_ZIP_BYTES = 20 * 1024 * 1024        # 20 MB compressed guard
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024   # 50 MB uncompressed ZipBomb guard
MAX_JSON_BYTES = 4 * 1024 * 1024        # 4 MB JSON WorldPack guard
MAX_ZIP_ENTRIES = 200

TEMPLATE_DISPLAY_ORDER: tuple[str, ...] = (
    "modern_apartment",
    "urban_loft",
    "jiangnan_courtyard",
    "campus_town",
    "coastal_cottage",
    "fantasy_tower",
    "mobile_ark",
)

# Neutral real-world city seeds for deterministic NL World Builder (0 personal lore)
_REAL_CITY_SEEDS: dict[str, dict[str, Any]] = _CANONICAL_REAL_CITY_SEEDS

# Custom fantasy/cozy archetype templates keyed by canonical ID (zero prose keyword tables).
# Resolution uses explicit ``world_archetype`` ID or <0.3ms SemanticPrototypeRouter (tau=0.62 Fail-Open).
_CUSTOM_ARCHETYPES_BY_ID: dict[str, dict[str, Any]] = {
    "coastal": {
        "title": "潮汐灯塔海滨小镇",
        "region": "望潮湾",
        "city": "灯塔港",
        "theme": "muji_paper",
        "terrain_style": "coastal",
        "home_name": "临海木屋",
        "home_sub": "推窗见海浪与灯塔微光",
        "exterior_label": "窗外 · 潮汐海湾与礁石海岸",
        "places": [
            ("灯塔崖", "landmark", "outdoor", 0.78, 0.24, "coastal_pier", "白色石砌老灯塔与海风长椅"),
            ("海风咖啡馆", "cafe", "indoor", 0.56, 0.42, "corner_cafe", "木质露台与手冲蓝山香气"),
            ("潮汐旧书店", "bookstore", "indoor", 0.36, 0.34, "sunlit_studio", "堆满航海图与诗集的街角书屋"),
            ("栈桥渔市", "station", "outdoor", 0.68, 0.70, "coastal_pier", "傍晚挂起暖黄串灯的木码头"),
            ("白沙观星滩", "park", "outdoor", 0.24, 0.68, "waterside_park", "潮退后能倒映星空的细沙滩"),
        ],
    },
    "courtyard": {
        "title": "竹影烟雨古风雅镇",
        "region": "青瓦水乡",
        "city": "听雨镇",
        "theme": "courtyard_sage",
        "terrain_style": "courtyard",
        "home_name": "竹影听雨院",
        "home_sub": "青砖黛瓦 · 临水茶席与雕花木窗",
        "exterior_label": "窗外 · 烟雨河道与青翠修竹",
        "places": [
            ("青石拱桥渡口", "landmark", "outdoor", 0.68, 0.60, "waterside_park", "乌篷船缓缓摇过的石拱桥码头"),
            ("烟雨茶楼", "cafe", "indoor", 0.64, 0.34, "courtyard_pavilion", "二楼临河雅座与桂花清茶"),
            ("宣纸旧书铺", "bookstore", "indoor", 0.34, 0.30, "courtyard_pavilion", "松烟墨香与雕版古籍小店"),
            ("荷风曲水长廊", "park", "outdoor", 0.28, 0.66, "waterside_park", "九曲回廊与满池清荷"),
            ("白塔古街", "landmark", "outdoor", 0.80, 0.26, "courtyard_pavilion", "暮鼓亮灯时分最静美的古巷"),
        ],
    },
    "campus": {
        "title": "梧桐青春校园街区",
        "region": "大学城",
        "city": "梧桐学苑",
        "theme": "muji_paper",
        "terrain_style": "campus",
        "home_name": "阳光学生公寓",
        "home_sub": "明媚书桌与梧桐窗景",
        "exterior_label": "窗外 · 梧桐大道与操场晚霞",
        "places": [
            ("穹顶图书馆", "library", "indoor", 0.66, 0.30, "campus_library", "玻璃穹顶下的安静自习阅览室"),
            ("夕阳绿茵操场", "park", "outdoor", 0.26, 0.60, "waterside_park", "晚风轻拂的跑道与看台长椅"),
            ("银杏甜品咖啡街", "cafe", "indoor", 0.72, 0.64, "corner_cafe", "下课后小聚的舒芙蕾与拿铁小店"),
            ("社团创意楼", "studio", "indoor", 0.36, 0.26, "sunlit_studio", "充满画架、吉他与摄影作品的大楼"),
            ("南门轻轨站", "station", "outdoor", 0.50, 0.80, "urban_terrace", "周末结伴去市区的启程站点"),
        ],
    },
    "fantasy": {
        "title": "云端星象奇幻秘境",
        "region": "星海空域",
        "city": "星辉浮岛",
        "theme": "starlight_blueprint",
        "terrain_style": "fantasy",
        "home_name": "星象观测塔楼",
        "home_sub": "琉璃穹顶 · 古籍书库与炼金工坊",
        "exterior_label": "窗外 · 流动星云与悬浮云海",
        "places": [
            ("浮空石桥集市", "cafe", "outdoor", 0.68, 0.38, "star_observatory", "挂满星光提灯的云端香料市集"),
            ("晶石飞艇港", "station", "outdoor", 0.76, 0.66, "star_observatory", "连接群岛航线的云帆泊位"),
            ("秘银药草温室", "park", "indoor", 0.28, 0.60, "waterside_park", "培育月光花与荧光蕨类的玻璃穹顶"),
            ("古树钟楼广场", "landmark", "outdoor", 0.34, 0.26, "star_observatory", "整点洒下微光尘埃的古老钟塔"),
            ("迷雾星海断崖", "landmark", "outdoor", 0.22, 0.80, "star_observatory", "晴夜流星划过云海的秘境尽头"),
        ],
    },
    "alpine": {
        "title": "雪麓温泉山谷",
        "region": "白桦雪原",
        "city": "雾松温泉镇",
        "theme": "dusk_amber",
        "terrain_style": "atelier",
        "home_name": "松木温泉旅宿",
        "home_sub": "地暖榻榻米与雪见窗廊",
        "exterior_label": "窗外 · 白雪松林与氤氲温泉雾",
        "places": [
            ("雪见露天汤池", "park", "outdoor", 0.30, 0.58, "waterside_park", "热气蒸腾的石砌池畔与落雪枝头"),
            ("暖炉咖啡屋", "cafe", "indoor", 0.60, 0.38, "corner_cafe", "肉桂热红酒与噼啪松木壁炉"),
            ("山谷小火车站", "station", "outdoor", 0.76, 0.68, "waterside_park", "穿行雪松林间的复古红色车厢月台"),
            ("雪原观景台", "landmark", "outdoor", 0.22, 0.26, "coastal_pier", "俯瞰连绵雪峰与山谷灯火的高坡"),
            ("暖木画册书房", "bookstore", "indoor", 0.56, 0.64, "sunlit_studio", "藏满冬日散文与黑胶唱片的小店"),
        ],
    },
}

_DEFAULT_CUSTOM_ARCHETYPE: dict[str, Any] = {
    "title": "晨雾松林手绘小镇",
    "region": "清风谷",
    "city": "微光镇",
    "theme": "courtyard_sage",
    "terrain_style": "atelier",
    "home_name": "无印暖木小屋",
    "home_sub": "手绘蓝图平面 · 落地窗与暖茶角",
    "exterior_label": "窗外 · 石板庭院与林荫晨雾",
    "places": [
        ("松风石径花园", "park", "outdoor", 0.32, 0.56, "waterside_park", "铺着细碎鹅卵石的散步花园"),
        ("琥珀手冲咖啡馆", "cafe", "indoor", 0.62, 0.36, "corner_cafe", "木质吧台与轻柔黑胶声"),
        ("旧时光书屋", "bookstore", "indoor", 0.74, 0.52, "sunlit_studio", "靠窗阅读座与手写明信片墙"),
        ("静水湖畔栈桥", "landmark", "outdoor", 0.26, 0.30, "coastal_pier", "黄昏亮起提灯的原木小码头"),
        ("林间复古小站", "station", "outdoor", 0.66, 0.74, "waterside_park", "通往下一段旅程的安静月台"),
    ],
}


@dataclass
class WorldBundle:
    """In-memory representation of a full WorldPack v2 payload."""

    world: World
    places: list[PlaceNode]
    indoor_spaces: list[IndoorSpace]
    edges: list[TransitEdge]
    initial_presence: dict[str, Any]
    sample_logs: list[JourneyLog]
    sample_photos: list[PhotoPin]
    sample_memories: list[PlaceMemory]
    embedded_assets: dict[str, bytes] = field(default_factory=dict)


def _validate_zip_member_name(name: str) -> None:
    """Strictly reject ZipSlip / path traversal / absolute paths."""
    if not name or name.startswith(("/", "\\")):
        raise ValueError(f"Unsafe zip entry path: {name!r}")
    if re.match(r"^[A-Za-z]:", name):
        raise ValueError(f"Unsafe Windows drive path in zip entry: {name!r}")
    parts = re.split(r"[/\\]", name)
    if any(part == ".." for part in parts):
        raise ValueError(f"Path traversal detected in zip entry: {name!r}")


def _build_default_indoor_rooms(
    home_name: str,
    prompt_text: str = "",
    *,
    room_style: str = "",
    prototype_router: Any | None = None,
    query_vector: Any | None = None,
    embed_fn: Any | None = None,
) -> list[RoomSpec]:
    """Build 5 default indoor rooms using explicit ``room_style`` or optional prototype router (Fail-Open)."""
    style = str(room_style or "").strip().lower()
    if style not in ("alchemy", "atelier", "study"):
        router = prototype_router
        if router is None and embed_fn is not None and (query_vector is not None or prompt_text):
            from .prototype_router import (
                HOME_STUDY_STYLE_PROTOTYPE_ROUTES,
                get_cached_prototype_router,
            )

            router = get_cached_prototype_router(
                "home_study_style.v1",
                HOME_STUDY_STYLE_PROTOTYPE_ROUTES,
                embed_fn,
            )
        if router is not None:
            match = (
                router.match_vector(query_vector)
                if query_vector is not None
                else router.match_text(prompt_text, embed_fn=embed_fn)
            )
            if match is not None and match.route in ("alchemy", "atelier", "study"):
                style = match.route
    if style == "alchemy":
        first_room_name = "星象炼金工坊"
        first_icon = "⚗️"
        first_kind = "alchemy"
        first_furniture = [
            {"type": "alchemy_desk", "label": "水晶炼金台", "x": 86, "y": 98, "w": 112, "h": 54},
            {"type": "telescope", "label": "黄铜望远镜", "x": 220, "y": 90, "w": 36, "h": 36},
            {"type": "bookshelf", "label": "古籍书架", "x": 46, "y": 166, "w": 24, "h": 76},
        ]
    elif style == "atelier":
        first_room_name = "阳光画室"
        first_icon = "🎨"
        first_kind = "atelier"
        first_furniture = [
            {"type": "easel", "label": "原木画架", "x": 100, "y": 94, "w": 52, "h": 58},
            {"type": "desk", "label": "调色工作台", "x": 176, "y": 102, "w": 84, "h": 44},
            {"type": "bookshelf", "label": "画册架", "x": 46, "y": 166, "w": 24, "h": 76},
        ]
    else:
        first_room_name = "采光书房"
        first_icon = "📚"
        first_kind = "study"
        first_furniture = [
            {"type": "desk", "label": "原木书桌", "x": 92, "y": 104, "w": 110, "h": 54},
            {"type": "bookshelf", "label": "落地书架", "x": 46, "y": 166, "w": 24, "h": 76},
            {"type": "lamp", "label": "落地暖灯", "x": 230, "y": 72, "w": 22, "h": 22},
        ]
    return [
        RoomSpec.from_dict(
            {
                "room_id": "study_room",
                "name": first_room_name,
                "kind": first_kind,
                "icon": first_icon,
                "x": 36, "y": 46, "w": 250, "h": 210,
                "door": {"x": 286, "y": 136, "orientation": "right", "radius": 30},
                "windows": [{"x": 76, "y": 46, "w": 116, "side": "top"}],
                "furniture": first_furniture,
                "ambient_text": f"在{home_name}的{first_room_name}里，柔和天光落在木质桌面与书页上。",
                "role_anchor": {"x": 146, "y": 176},
                "user_anchor": {"x": 222, "y": 196},
            }
        ),
        RoomSpec.from_dict(
            {
                "room_id": "living_lounge",
                "name": "暖茶客厅",
                "kind": "living",
                "icon": "🛋️",
                "x": 286, "y": 46, "w": 218, "h": 210,
                "door": {"x": 392, "y": 256, "orientation": "bottom", "radius": 28},
                "windows": [{"x": 334, "y": 46, "w": 116, "side": "top"}],
                "furniture": [
                    {"type": "rug", "label": "亚麻编织毯", "x": 312, "y": 120, "w": 152, "h": 92},
                    {"type": "sofa", "label": "亚麻沙发", "x": 324, "y": 82, "w": 122, "h": 38},
                    {"type": "tea_table", "label": "暖木茶桌", "x": 344, "y": 138, "w": 84, "h": 54},
                    {"type": "plant", "label": "绿植盆栽", "x": 464, "y": 72, "w": 24, "h": 24},
                ],
                "ambient_text": "矮桌上温着刚泡好的茶，窗帘轻轻晃动。",
                "role_anchor": {"x": 384, "y": 124},
                "user_anchor": {"x": 384, "y": 210},
            }
        ),
        RoomSpec.from_dict(
            {
                "room_id": "view_balcony",
                "name": "观景露台",
                "kind": "balcony",
                "icon": "🌿",
                "x": 504, "y": 46, "w": 96, "h": 210,
                "door": {"x": 504, "y": 146, "orientation": "left", "radius": 24},
                "windows": [{"x": 600, "y": 70, "w": 160, "side": "right"}],
                "furniture": [
                    {"type": "armchair", "label": "藤编椅", "x": 530, "y": 102, "w": 36, "h": 36},
                    {"type": "plant", "label": "花箱", "x": 556, "y": 196, "w": 28, "h": 42},
                ],
                "ambient_text": "推开玻璃门吹一会儿微风，整个小镇的轮廓近在眼前。",
                "role_anchor": {"x": 548, "y": 152},
                "user_anchor": {"x": 548, "y": 192},
            }
        ),
        RoomSpec.from_dict(
            {
                "room_id": "cozy_bedroom",
                "name": "安静卧室",
                "kind": "bedroom",
                "icon": "🛏️",
                "x": 36, "y": 256, "w": 250, "h": 144,
                "door": {"x": 286, "y": 318, "orientation": "right", "radius": 26},
                "windows": [{"x": 86, "y": 400, "w": 100, "side": "bottom"}],
                "furniture": [
                    {"type": "bed", "label": "橡木大床", "x": 58, "y": 280, "w": 116, "h": 88},
                    {"type": "lamp", "label": "暖光夜灯", "x": 182, "y": 348, "w": 18, "h": 18},
                ],
                "ambient_text": "棉麻床品带着阳光气息，床头夜灯柔和暖黄。",
                "role_anchor": {"x": 156, "y": 330},
                "user_anchor": {"x": 222, "y": 356},
            }
        ),
        RoomSpec.from_dict(
            {
                "room_id": "tea_kitchen",
                "name": "餐厨与玄关",
                "kind": "kitchen",
                "icon": "☕",
                "x": 286, "y": 256, "w": 314, "h": 144,
                "door": {"x": 540, "y": 400, "orientation": "bottom", "radius": 28},
                "windows": [{"x": 348, "y": 400, "w": 92, "side": "bottom"}],
                "furniture": [
                    {"type": "kitchen_counter", "label": "原木灶台", "x": 304, "y": 272, "w": 124, "h": 34},
                    {"type": "dining_table", "label": "双人餐桌", "x": 456, "y": 292, "w": 84, "h": 54},
                ],
                "ambient_text": "水壶轻轻冒着白气，餐桌上摆着刚烤好的点心。",
                "role_anchor": {"x": 388, "y": 334},
                "user_anchor": {"x": 496, "y": 330},
            }
        ),
    ]


class WorldPackManager:
    """Manages 7 built-in WorldPack v2 templates, JSON & ZIP export/import, and NL world building."""

    def __init__(self, presets_dir: str | Path) -> None:
        self.presets_dir = Path(presets_dir)

    def list_presets(self) -> list[dict[str, Any]]:
        """Return rich metadata list of all bundled WorldPack v2 templates."""
        if not self.presets_dir.exists():
            return []
        raw_by_id: dict[str, dict[str, Any]] = {}
        for path in sorted(self.presets_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                w = raw.get("world") or {}
                pid = str(raw.get("template_id") or raw.get("preset_id") or path.stem)
                spaces = raw.get("indoor_spaces") or []
                first_space = spaces[0] if spaces and isinstance(spaces[0], dict) else {}
                first_floors = first_space.get("floors") or []
                if first_floors and isinstance(first_floors, list):
                    first_rooms = [
                        r
                        for fl in first_floors
                        if isinstance(fl, dict)
                        for r in (fl.get("rooms") or [])
                        if isinstance(r, dict)
                    ]
                    floor_count = len(first_floors)
                else:
                    first_rooms = [r for r in (first_space.get("rooms") or []) if isinstance(r, dict)]
                    floor_count = 1 if first_rooms else 0
                vm = raw.get("vector_map") or w.get("vector_map") or {}
                raw_by_id[pid] = {
                    "preset_id": pid,
                    "template_id": pid,
                    "world_id": str(w.get("world_id") or raw.get("world_id") or pid),
                    "icon": str(raw.get("icon") or "🗺️"),
                    "name": str(w.get("name") or raw.get("name") or pid),
                    "tagline": str(raw.get("tagline") or w.get("tagline") or ""),
                    "aesthetic_hint": str(raw.get("aesthetic_hint") or w.get("aesthetic_hint") or ""),
                    "description": str(w.get("description") or raw.get("description") or ""),
                    "mode": str(w.get("mode") or "real"),
                    "theme_id": str(w.get("theme_id") or "muji_paper"),
                    "terrain_style": str(vm.get("terrain_style") or "coastal"),
                    "place_count": len(raw.get("places") or []),
                    "indoor_count": len(spaces),
                    "floor_count": floor_count,
                    "room_count": len(first_rooms),
                    "room_names": [str(r.get("name") or "") for r in first_rooms if r.get("name")],
                    "schema_version": int(raw.get("schema_version") or 2),
                }
            except Exception:
                continue

        ordered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for tid in TEMPLATE_DISPLAY_ORDER:
            if tid in raw_by_id:
                ordered.append(raw_by_id[tid])
                seen.add(tid)
        for tid, item in raw_by_id.items():
            if tid not in seen:
                ordered.append(item)
        return ordered

    def load_preset(
        self,
        preset_id: str,
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        """Load a built-in template JSON by ``preset_id`` / ``template_id``."""
        safe_id = re.sub(r"[^A-Za-z0-9_\-]", "", preset_id or "")
        path = self.presets_dir / f"{safe_id}.json"
        if not path.exists():
            raise FileNotFoundError(f"Template '{preset_id}' not found in {self.presets_dir}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        return self.parse_bundle_dict(
            raw,
            override_role_id=override_role_id,
            override_role_name=override_role_name,
        )

    @staticmethod
    def bundle_to_worldpack_v2_dict(bundle: WorldBundle) -> dict[str, Any]:
        """Serialize a ``WorldBundle`` into the canonical WorldPack v2 JSON dict."""
        w_dict = bundle.world.to_dict()
        return {
            "schema_version": WORLDPACK_SCHEMA_VERSION,
            "exported_at": utc_now_iso(),
            "world_id": bundle.world.world_id,
            "name": bundle.world.name,
            "tagline": bundle.world.tagline,
            "aesthetic_hint": bundle.world.aesthetic_hint,
            "default_city": dict(bundle.world.default_city),
            "vector_map": dict(w_dict.get("vector_map") or {}),
            "world_canon": dict(w_dict.get("world_canon") or {}),
            "world": w_dict,
            "indoor_spaces": [s.to_dict() for s in bundle.indoor_spaces],
            "places": [p.to_dict() for p in bundle.places],
            "transit_edges": [e.to_dict() for e in bundle.edges],
            "initial_presence": dict(bundle.initial_presence),
            "sample_logs": [l.to_dict() for l in bundle.sample_logs],
            "sample_photos": [p.to_dict() for p in bundle.sample_photos],
            "sample_memories": [m.to_dict() for m in bundle.sample_memories],
        }

    @staticmethod
    def parse_bundle_dict(
        raw: Mapping[str, Any],
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        """Parse & validate WorldPack v2 (or legacy v1) JSON dict into a clean ``WorldBundle``."""
        if not isinstance(raw, Mapping):
            raise ValueError("世界包格式无效：必须为 JSON 对象。")

        w_raw = dict(raw.get("world") or {}) if isinstance(raw.get("world"), Mapping) else {}
        # Accept top-level WorldPack v2 flat keys alongside nested `world` object
        for key in (
            "world_id",
            "name",
            "tagline",
            "aesthetic_hint",
            "description",
            "mode",
            "theme_id",
            "default_city",
            "default_center",
            "vector_map",
            "world_familiarity",
            "discovered_place_ids",
            "template_id",
            "preset_id",
            "tags",
            "world_canon",
            "canon",
            "role_id",
            "role_name",
        ):
            if key not in w_raw and raw.get(key) not in (None, ""):
                w_raw[key] = raw.get(key)
        if not w_raw.get("name"):
            raise ValueError("世界包缺少必填字段：世界名称 (name)。")

        if override_role_id:
            w_raw["role_id"] = override_role_id
        if override_role_name:
            w_raw["role_name"] = override_role_name
        w_raw["schema_version"] = WORLDPACK_SCHEMA_VERSION
        world = World.from_dict(w_raw)

        raw_places = raw.get("places") or []
        if not isinstance(raw_places, list):
            raise ValueError("世界包中的 places 字段格式无效。")
        places = [
            PlaceNode.from_dict(item, default_world_id=world.world_id)
            for item in raw_places
            if isinstance(item, Mapping)
        ]
        if not places:
            # Synthesize a safe default home place so every imported world is always navigable
            city_info = world.default_city or {}
            places = [
                PlaceNode(
                    place_id=f"{world.world_id}:home",
                    world_id=world.world_id,
                    region_name=str(city_info.get("region") or ""),
                    city=str(city_info.get("name") or world.name),
                    name=f"{world.name} · 起点居所",
                    kind="home",
                    indoor_or_outdoor="indoor",
                    lat=float(world.default_center.get("lat", DEFAULT_CENTER_LAT)),
                    lng=float(world.default_center.get("lng", DEFAULT_CENTER_LNG)),
                    canvas_x=0.5,
                    canvas_y=0.5,
                    timezone=str(city_info.get("timezone") or "Asia/Shanghai"),
                    familiarity_score=1.0,
                    visit_count=1,
                    fog_state="home",
                    backdrop_key="warm_apartment",
                    summary=world.tagline or world.description or f"{world.name}的起点居所。",
                )
            ]

        raw_spaces = raw.get("indoor_spaces") or []
        indoor_spaces = [
            IndoorSpace.from_dict(item, default_world_id=world.world_id)
            for item in (raw_spaces if isinstance(raw_spaces, list) else [])
            if isinstance(item, Mapping)
        ]
        # Bind indoor_space_id back to its host place if omitted
        place_by_id = {p.place_id: p for p in places}
        for sp in indoor_spaces:
            if not sp.place_id and places:
                sp.place_id = places[0].place_id
            host_place = place_by_id.get(sp.place_id)
            if host_place is not None and not host_place.indoor_space_id:
                host_place.indoor_space_id = sp.space_id

        raw_edges = raw.get("transit_edges") or raw.get("edges") or []
        edges = [
            TransitEdge.from_dict(item, default_world_id=world.world_id)
            for item in (raw_edges if isinstance(raw_edges, list) else [])
            if isinstance(item, Mapping)
        ]
        # Also synthesize edges from `vector_map.routes` or per-place `travel_routes` when missing
        seen_pairs = {(e.from_place_id, e.to_place_id) for e in edges} | {
            (e.to_place_id, e.from_place_id) for e in edges if e.bidirectional
        }
        vm_routes = (world.vector_map or {}).get("routes") or []
        for rt in vm_routes:
            if not isinstance(rt, Mapping):
                continue
            fp = str(rt.get("from") or rt.get("from_place_id") or "")
            tp = str(rt.get("to") or rt.get("to_place_id") or "")
            if fp and tp and fp != tp and (fp, tp) not in seen_pairs and fp in place_by_id and tp in place_by_id:
                edges.append(
                    TransitEdge.from_dict(
                        {
                            "from_place_id": fp,
                            "to_place_id": tp,
                            "mode": rt.get("mode") or "walk",
                            "label": rt.get("label") or "步行",
                            "duration_min": rt.get("duration_min") or 10.0,
                        },
                        default_world_id=world.world_id,
                    )
                )
                seen_pairs.add((fp, tp))
                seen_pairs.add((tp, fp))

        for raw_p, parsed_p in zip(
            [item for item in raw_places if isinstance(item, Mapping)],
            places,
        ):
            tr = raw_p.get("travel_routes")
            if isinstance(tr, list):
                for target in tr:
                    tid = str(target.get("to_place_id") or target.get("to") or "") if isinstance(target, Mapping) else str(target or "")
                    if tid and tid != parsed_p.place_id and tid in place_by_id and (parsed_p.place_id, tid) not in seen_pairs:
                        edges.append(
                            TransitEdge(
                                edge_id=f"edge:{parsed_p.place_id}->{tid}:walk",
                                world_id=world.world_id,
                                from_place_id=parsed_p.place_id,
                                to_place_id=tid,
                                mode="walk",
                                label="漫步路线",
                                duration_min=10.0,
                            )
                        )
                        seen_pairs.add((parsed_p.place_id, tid))
                        seen_pairs.add((tid, parsed_p.place_id))

        sample_logs = [
            JourneyLog.from_dict(item, default_role_id=world.role_id, default_world_id=world.world_id)
            for item in (raw.get("sample_logs") or raw.get("logs") or [])
            if isinstance(item, Mapping)
        ]
        sample_photos = [
            PhotoPin.from_dict(item, default_role_id=world.role_id, default_world_id=world.world_id)
            for item in (raw.get("sample_photos") or raw.get("photo_pins") or [])
            if isinstance(item, Mapping)
        ]
        sample_memories = [
            PlaceMemory.from_dict(item, default_role_id=world.role_id, default_world_id=world.world_id)
            for item in (raw.get("sample_memories") or raw.get("place_memories") or [])
            if isinstance(item, Mapping)
        ]
        init_presence = dict(raw.get("initial_presence") or {}) if isinstance(raw.get("initial_presence"), Mapping) else {}
        if override_role_id:
            init_presence["role_id"] = override_role_id

        return WorldBundle(
            world=world,
            places=places,
            indoor_spaces=indoor_spaces,
            edges=edges,
            initial_presence=init_presence,
            sample_logs=sample_logs,
            sample_photos=sample_photos,
            sample_memories=sample_memories,
        )

    @classmethod
    def export_worldpack_json(cls, bundle: WorldBundle) -> tuple[str, dict[str, Any]]:
        """Serialize a ``WorldBundle`` into a clean WorldPack v2 ``.json`` filename + dict."""
        safe_slug = re.sub(r"[^A-Za-z0-9_\-]", "_", bundle.world.world_id).strip("_") or "world"
        filename = f"{safe_slug}.worldpack.json"
        return filename, cls.bundle_to_worldpack_v2_dict(bundle)

    @classmethod
    def export_world_json_dict(cls, bundle: WorldBundle) -> tuple[str, dict[str, Any]]:
        """Alias for ``export_worldpack_json``."""
        return cls.export_worldpack_json(bundle)

    @classmethod
    def import_world_json(
        cls,
        raw_input: str | bytes | Mapping[str, Any],
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        """Alias for ``import_worldpack_json``."""
        return cls.import_worldpack_json(
            raw_input,
            override_role_id=override_role_id,
            override_role_name=override_role_name,
        )

    @classmethod
    def import_worldpack_json(
        cls,
        raw_input: str | bytes | Mapping[str, Any],
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        """Safely validate and import a WorldPack v2/v1 JSON document."""
        if isinstance(raw_input, Mapping):
            parsed: Any = dict(raw_input)
        else:
            raw_bytes = raw_input.encode("utf-8") if isinstance(raw_input, str) else bytes(raw_input)
            if not raw_bytes:
                raise ValueError("世界文件为空，请重新选择。")
            if len(raw_bytes) > MAX_JSON_BYTES:
                raise ValueError("世界文件超过 4 MB 安全大小上限。")
            # Reject obvious HTML/SVG/script injection payloads before JSON parsing
            head = raw_bytes[:256].lstrip()
            if head.startswith((b"<", b"<?xml", b"<!DOCTYPE")):
                raise ValueError("检测到非法的 HTML/SVG 内容，已拒绝导入。")
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except Exception as exc:
                raise ValueError("世界文件解析失败，请确认文件完整有效。") from exc

        if not isinstance(parsed, dict):
            raise ValueError("世界文件顶层必须为对象结构。")
        version = parsed.get("schema_version", 1)
        if isinstance(version, bool) or version not in (1, 2, "1", "2", LEGACY_SCHEMA_VERSION):
            raise ValueError("无法识别世界包版本，请升级地图后再导入。")
        # Basic anti-XSS guard on serialized text for executable script tags
        serialized_check = json.dumps(parsed, ensure_ascii=False, allow_nan=False)
        if len(serialized_check.encode()) > MAX_JSON_BYTES:
            raise ValueError("世界文件超过 4 MB 安全大小上限。")
        if "<script" in serialized_check.lower() or "javascript:" in serialized_check.lower():
            raise ValueError("世界文件包含不安全的脚本内容，已拒绝导入。")

        return cls.parse_bundle_dict(
            parsed,
            override_role_id=override_role_id,
            override_role_name=override_role_name,
        )

    @classmethod
    def export_worldpack_bytes(
        cls,
        bundle: WorldBundle,
    ) -> tuple[str, bytes]:
        """Serialize a ``WorldBundle`` into a safe ``.worldpack.zip`` byte payload."""
        safe_slug = re.sub(r"[^A-Za-z0-9_\-]", "_", bundle.world.world_id).strip("_") or "world"
        filename = f"{safe_slug}.worldpack.zip"
        payload = cls.bundle_to_worldpack_v2_dict(bundle)
        return filename, cls.archive_payload(payload, bundle.embedded_assets)

    @staticmethod
    def archive_payload(payload: Mapping[str, Any], assets: Mapping[str, bytes]) -> bytes:
        """Archive exactly the supplied document, without reading any live world state."""
        manifest = {
            "schema_version": WORLDPACK_SCHEMA_VERSION,
            "world_id": payload["world_id"],
            "name": payload["name"],
            "tagline": payload.get("tagline", ""),
            "mode": payload["world"]["mode"],
            "place_count": len(payload["places"]),
            "indoor_count": len(payload["indoor_spaces"]),
            "exported_at": payload["exported_at"],
        }

        document = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        if len(document) > MAX_JSON_BYTES or len(assets) + 2 > MAX_ZIP_ENTRIES:
            raise ValueError("世界包超过可导入的结构或附件数量上限。")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            zf.writestr("worldpack.json", document)
            for asset_name, asset_bytes in assets.items():
                if not asset_bytes:
                    continue
                safe_name = re.sub(r"[^A-Za-z0-9._\-]", "_", Path(asset_name).name)
                if safe_name and not safe_name.startswith("."):
                    zf.writestr(f"assets/{safe_name}", bytes(asset_bytes))
            if sum(item.file_size for item in zf.infolist()) > MAX_UNZIPPED_BYTES:
                raise ValueError("世界包解压内容过大，请减少所选图片。")
        if buf.tell() > MAX_ZIP_BYTES:
            raise ValueError("世界包压缩后超过 20 MB，请减少所选图片。")
        return buf.getvalue()

    @classmethod
    def import_worldpack_bytes(
        cls,
        raw_bytes: bytes,
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        """Safely validate and import a ``.worldpack.zip`` or ``.json`` (ZipSlip & ZipBomb protected)."""
        if not raw_bytes:
            raise ValueError("Empty worldpack payload")
        # Auto-accept raw JSON payloads too!
        if raw_bytes.lstrip().startswith(b"{"):
            return cls.import_worldpack_json(
                raw_bytes,
                override_role_id=override_role_id,
                override_role_name=override_role_name,
            )

        if len(raw_bytes) > MAX_ZIP_BYTES:
            raise ValueError(f"WorldPack exceeds maximum compressed size ({MAX_ZIP_BYTES // (1024 * 1024)} MB)")

        try:
            zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid .worldpack.zip archive") from exc

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValueError(f"WorldPack contains too many entries ({len(infos)} > {MAX_ZIP_ENTRIES})")

            total_uncompressed = 0
            worldpack_member: str | None = None
            members = set()
            for info in infos:
                _validate_zip_member_name(info.filename)
                normalized = info.filename.replace("\\", "/").casefold()
                if normalized in members:
                    raise ValueError("世界包存在同名文件。")
                members.add(normalized)
                # Reject symlinks (Unix mode S_IFLNK = 0o120000)
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise ValueError(f"Symlink entry not permitted in WorldPack: {info.filename}")
                total_uncompressed += int(info.file_size)
                if total_uncompressed > MAX_UNZIPPED_BYTES:
                    raise ValueError("WorldPack uncompressed size exceeds safety limit (ZipBomb guard)")
                lower = info.filename.lower()
                if lower == "worldpack.json" or lower.endswith("/worldpack.json"):
                    if worldpack_member is not None:
                        raise ValueError("世界包中存在多份 worldpack.json。")
                    worldpack_member = info.filename

            if worldpack_member is None:
                json_candidates = [
                    i.filename for i in infos
                    if i.filename.lower().endswith(".json") and "manifest" not in i.filename.lower()
                ]
                if len(json_candidates) > 1:
                    raise ValueError("世界包缺少明确的世界文档。")
                if not json_candidates:
                    raise ValueError("WorldPack archive is missing worldpack.json")
                worldpack_member = json_candidates[0]

            if zf.getinfo(worldpack_member).file_size > MAX_JSON_BYTES:
                raise ValueError("世界文件超过 4 MB 安全大小上限。")
            raw_json = zf.read(worldpack_member)
            bundle = cls.import_worldpack_json(
                raw_json,
                override_role_id=override_role_id,
                override_role_name=override_role_name,
            )
            embedded: dict[str, bytes] = {}
            for info in infos:
                norm_name = info.filename.replace("\\", "/")
                if norm_name.startswith("assets/") and not info.is_dir():
                    base = Path(norm_name).name
                    if base and base.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                        if base in embedded or not 0 < info.file_size <= 8 * 1024 * 1024:
                            raise ValueError("世界包中的底图重名、为空或过大。")
                        embedded[base] = zf.read(info)
            bundle.embedded_assets = embedded
            return bundle

    @classmethod
    def import_worldpack_base64(
        cls,
        b64_data: str,
        *,
        override_role_id: str | None = None,
        override_role_name: str | None = None,
    ) -> WorldBundle:
        cleaned = (b64_data or "").strip()
        if "," in cleaned and cleaned.startswith("data:"):
            cleaned = cleaned.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(cleaned, validate=True)
        except Exception as exc:
            raise ValueError("Invalid base64 worldpack string") from exc
        return cls.import_worldpack_bytes(
            raw_bytes,
            override_role_id=override_role_id,
            override_role_name=override_role_name,
        )

    @staticmethod
    def build_world_from_prompt(
        prompt: str,
        *,
        mode: str | None = None,
        theme_id: str | None = None,
        role_id: str = DEFAULT_ROLE_ID,
        role_name: str = DEFAULT_ROLE_NAME,
        world_archetype: str | None = None,
        room_style: str = "",
        prototype_router: Any | None = None,
        query_vector: Any | None = None,
        embed_fn: Any | None = None,
    ) -> tuple[WorldBundle, str]:
        """Deterministic Conversational NL World Builder (0 LLM tokens, 0 brittle keyword tables)."""
        text = (prompt or "").strip()
        lower = text.lower()
        world_id = new_id("world")

        matched_cities: list[dict[str, Any]] = []
        seen_city_names: set[str] = set()
        for kw, spec in _REAL_CITY_SEEDS.items():
            if kw in lower and spec["city"] not in seen_city_names:
                seen_city_names.add(spec["city"])
                matched_cities.append(spec)

        if mode in ("real", "custom"):
            resolved_mode = mode
        elif matched_cities:
            resolved_mode = "real"
        else:
            resolved_mode = "custom"

        if resolved_mode == "real" and matched_cities:
            primary = matched_cities[0]
            resolved_theme = theme_id or primary["theme"]
            title_cities = " · ".join(c["city"] for c in matched_cities[:2])
            world_name = f"{title_cities} · 旅途定制世界"
            world = World(
                world_id=world_id,
                role_id=role_id,
                role_name=role_name,
                name=world_name,
                tagline=f"围绕{title_cities}展开的真实地理陪伴世界",
                aesthetic_hint=f"{primary['city']}真实城市氛围，暖木居所与本地咖啡街角",
                description=text or f"围绕{title_cities}生成的真实地理陪伴世界。",
                mode="real",
                active_renderer="auto",
                realism_level=1,
                theme_id=resolved_theme,
                default_center={"lat": primary["lat"], "lng": primary["lng"], "zoom": 13.5},
                default_city={
                    "name": primary["city"],
                    "region": primary["region"],
                    "lat": primary["lat"],
                    "lng": primary["lng"],
                    "timezone": primary["tz"],
                    "zoom": 13.5,
                },
                vector_map={
                    "backdrop_mode": "vector",
                    "backdrop_image_url": "",
                    "terrain_style": "urban",
                    "routes": [],
                    "anchors": {},
                },
                tags=["nl_built", "real", *[c["city"] for c in matched_cities[:3]]],
            )
            home_id = f"{world_id}:home"
            indoor_id = f"indoor:{world_id}_home"
            home_name = f"{primary['city']}暖居公寓"
            indoor_space = IndoorSpace(
                space_id=indoor_id,
                place_id=home_id,
                world_id=world_id,
                name=f"{home_name} · 室内平面",
                subtitle=f"{primary['city']}安静街区 · 五室采光格局",
                theme=resolved_theme,
                exterior_label=f"窗外 · {primary['city']}街景天际线",
                rooms=_build_default_indoor_rooms(
                    home_name,
                    text,
                    room_style=room_style,
                    embed_fn=embed_fn,
                ),
            )
            places: list[PlaceNode] = [
                PlaceNode(
                    place_id=home_id,
                    world_id=world_id,
                    region_name=primary["region"],
                    city=primary["city"],
                    name=home_name,
                    subtitle="温馨常驻落脚点 · 支持室内平面图",
                    kind="home",
                    indoor_or_outdoor="indoor",
                    lat=primary["lat"],
                    lng=primary["lng"],
                    canvas_x=0.45,
                    canvas_y=0.46,
                    timezone=primary["tz"],
                    familiarity_score=1.0,
                    visit_count=12,
                    fog_state="home",
                    indoor_space_id=indoor_id,
                    backdrop_key="warm_apartment",
                    visual_brief=f"{primary['city']}暖木色公寓，高窗自然光与舒适起居角落",
                    summary=f"在{primary['city']}的专属居所，点击可展开无印风室内平面图。",
                ),
            ]
            local_offsets = [
                ("艺术与展览中心", "studio", "indoor", 0.008, 0.010, 0.64, 0.36, primary["backdrop"]),
                ("街角手冲咖啡馆", "cafe", "indoor", -0.006, 0.009, 0.58, 0.64, "corner_cafe"),
                ("林荫河畔公园", "park", "outdoor", 0.009, -0.011, 0.28, 0.54, "waterside_park"),
                ("独立书店与唱片行", "bookstore", "indoor", -0.007, -0.008, 0.34, 0.30, "sunlit_studio"),
            ]
            edges: list[TransitEdge] = []
            for idx, (label, kind, io, dlat, dlng, cx, cy, bkey) in enumerate(local_offsets, 1):
                pid = f"{world_id}:spot_{idx}"
                places.append(
                    PlaceNode(
                        place_id=pid,
                        world_id=world_id,
                        region_name=primary["region"],
                        city=primary["city"],
                        name=f"{primary['city']}{label}",
                        subtitle=f"根据描述生成的{primary['city']}地标",
                        kind=kind,
                        indoor_or_outdoor=io,
                        lat=round(primary["lat"] + dlat, 6),
                        lng=round(primary["lng"] + dlng, 6),
                        canvas_x=cx,
                        canvas_y=cy,
                        timezone=primary["tz"],
                        familiarity_score=0.55 if idx <= 2 else 0.15,
                        visit_count=3 if idx <= 2 else 0,
                        fog_state="visited" if idx <= 2 else "heard",
                        backdrop_key=bkey,
                        visual_brief=f"{primary['city']}极具本地氛围的{label}，光线层次柔和",
                        summary=f"位于{primary['city']}的{label}，适合漫步或小坐。",
                        tags=["approx_coord"],
                    )
                )
                edges.append(
                    TransitEdge(
                        edge_id=f"edge:{home_id}->{pid}",
                        world_id=world_id,
                        from_place_id=home_id,
                        to_place_id=pid,
                        mode="tram" if idx % 2 == 1 else "walk",
                        label="电车短途" if idx % 2 == 1 else "步行散步",
                        duration_min=12.0 if idx % 2 == 1 else 7.0,
                    )
                )
            for extra in matched_cities[1:3]:
                epid = f"{world_id}:city_{extra['city']}"
                places.append(
                    PlaceNode(
                        place_id=epid,
                        world_id=world_id,
                        region_name=extra["region"],
                        city=extra["city"],
                        name=f"{extra['city']}中心地标",
                        subtitle="跨城巡游站点（迷雾待点亮）",
                        kind="landmark",
                        indoor_or_outdoor="outdoor",
                        lat=extra["lat"],
                        lng=extra["lng"],
                        canvas_x=0.80,
                        canvas_y=0.30,
                        timezone=extra["tz"],
                        familiarity_score=0.12,
                        visit_count=0,
                        fog_state="heard",
                        backdrop_key=extra["backdrop"],
                        visual_brief=f"{extra['city']}经典城市天际线与历史街角",
                        summary=f"由自然语言描述添加的{extra['city']}远行站点。",
                    )
                )
                edges.append(
                    TransitEdge(
                        edge_id=f"edge:{home_id}->{epid}:flight",
                        world_id=world_id,
                        from_place_id=home_id,
                        to_place_id=epid,
                        mode="flight",
                        label=f"直飞航线 {primary['city']} → {extra['city']}",
                        duration_min=180.0,
                    )
                )
        else:
            archetype_id = str(world_archetype or "").strip().lower()
            if archetype_id not in _CUSTOM_ARCHETYPES_BY_ID:
                router = prototype_router
                if router is None and embed_fn is not None and (query_vector is not None or text):
                    from .prototype_router import (
                        WORLD_STYLE_PROTOTYPE_ROUTES,
                        get_cached_prototype_router,
                    )

                    router = get_cached_prototype_router(
                        "world_style.v1",
                        WORLD_STYLE_PROTOTYPE_ROUTES,
                        embed_fn,
                    )
                if router is not None:
                    match = (
                        router.match_vector(query_vector)
                        if query_vector is not None
                        else router.match_text(text, embed_fn=embed_fn)
                    )
                    if match is not None and match.route in _CUSTOM_ARCHETYPES_BY_ID:
                        archetype_id = match.route

            archetype = _CUSTOM_ARCHETYPES_BY_ID.get(archetype_id, _DEFAULT_CUSTOM_ARCHETYPE)
            eff_room_style = room_style or ("alchemy" if archetype_id == "fantasy" else "")

            resolved_theme = theme_id or archetype["theme"]
            short_title = text[:16].strip("，。！？ ") if text else archetype["title"]
            world_name = short_title if len(short_title) >= 4 else archetype["title"]
            base_lat, base_lng = DEFAULT_CENTER_LAT, DEFAULT_CENTER_LNG

            world = World(
                world_id=world_id,
                role_id=role_id,
                role_name=role_name,
                name=world_name,
                tagline=archetype["home_sub"],
                aesthetic_hint=archetype["exterior_label"],
                description=text or f"根据描述构建的手绘自设世界：{world_name}。",
                mode="custom",
                active_renderer="vector",
                realism_level=1,
                theme_id=resolved_theme,
                default_center={"lat": base_lat, "lng": base_lng, "zoom": 13.0},
                default_city={
                    "name": archetype["city"],
                    "region": archetype["region"],
                    "lat": base_lat,
                    "lng": base_lng,
                    "timezone": "Asia/Shanghai",
                    "zoom": 13.0,
                },
                vector_map={
                    "backdrop_mode": "vector",
                    "backdrop_image_url": "",
                    "terrain_style": archetype.get("terrain_style", "atelier"),
                    "routes": [],
                    "anchors": {},
                },
                tags=["nl_built", "custom_world", archetype["city"]],
            )

            home_id = f"{world_id}:home"
            indoor_id = f"indoor:{world_id}_home"
            home_name = archetype["home_name"]
            indoor_space = IndoorSpace(
                space_id=indoor_id,
                place_id=home_id,
                world_id=world_id,
                name=f"{home_name} · 室内平面",
                subtitle=archetype["home_sub"],
                theme=resolved_theme,
                exterior_label=archetype["exterior_label"],
                rooms=_build_default_indoor_rooms(
                    home_name,
                    text,
                    room_style=eff_room_style,
                    embed_fn=embed_fn,
                ),
            )

            places = [
                PlaceNode(
                    place_id=home_id,
                    world_id=world_id,
                    region_name=archetype["region"],
                    city=archetype["city"],
                    name=home_name,
                    subtitle=archetype["home_sub"],
                    kind="home",
                    indoor_or_outdoor="indoor",
                    lat=base_lat,
                    lng=base_lng,
                    canvas_x=0.48,
                    canvas_y=0.46,
                    timezone="Asia/Shanghai",
                    familiarity_score=1.0,
                    visit_count=16,
                    fog_state="home",
                    indoor_space_id=indoor_id,
                    backdrop_key="warm_apartment",
                    visual_brief=f"{home_name}，无印风暖灯与宽阔窗景",
                    summary=f"{world_name}的核心居所，支持推门展开 5 间室内平面图。",
                )
            ]
            edges = []
            for idx, (pname, kind, io, cx, cy, bkey, desc) in enumerate(archetype["places"], 1):
                pid = f"{world_id}:node_{idx}"
                places.append(
                    PlaceNode(
                        place_id=pid,
                        world_id=world_id,
                        region_name=archetype["region"],
                        city=archetype["city"],
                        name=pname,
                        subtitle=desc,
                        kind=kind,
                        indoor_or_outdoor=io,
                        lat=round(base_lat + (0.5 - cy) * 0.03, 5),
                        lng=round(base_lng + (cx - 0.5) * 0.04, 5),
                        canvas_x=cx,
                        canvas_y=cy,
                        timezone="Asia/Shanghai",
                        familiarity_score=0.65 if idx <= 3 else 0.12,
                        visit_count=4 if idx <= 3 else 0,
                        fog_state="visited" if idx <= 3 else "heard",
                        backdrop_key=bkey,
                        visual_brief=f"{pname}，{desc}",
                        summary=desc,
                    )
                )
                edges.append(
                    TransitEdge(
                        edge_id=f"edge:{home_id}->{pid}",
                        world_id=world_id,
                        from_place_id=home_id,
                        to_place_id=pid,
                        mode="walk",
                        label="手绘步道",
                        duration_min=float(4 + idx * 3),
                    )
                )

        bundle = WorldBundle(
            world=world,
            places=places,
            indoor_spaces=[indoor_space],
            edges=edges,
            initial_presence={
                "role_id": role_id,
                "current_place_id": places[0].place_id,
                "room_id": indoor_space.rooms[0].room_id if indoor_space.rooms else None,
                "state": "staying",
                "presence_mode": "observing",
                "mood": "calm",
                "activity": f"在{places[0].name}熟悉新环境",
                "status_line": f"刚搬进{world.name}的{places[0].name}，窗外光线刚好很柔和。",
            },
            sample_logs=[
                JourneyLog(
                    log_id=new_id("log"),
                    role_id=role_id,
                    world_id=world.world_id,
                    place_id=places[0].place_id,
                    place_name=places[0].name,
                    time_label="10:00",
                    summary=f"抵达并安顿在{places[0].name}",
                    weather_summary="清风 18°C",
                    slice_text=f"推开{places[0].name}的窗，整个{world.name}慢慢展开在眼前。",
                )
            ],
            sample_photos=[],
            sample_memories=[],
        )
        summary = (
            f"已创建「{world.name}」（{'真实地球模式' if world.mode == 'real' else '自设手绘模式'}），"
            f"包含 {len(places)} 个地点、1 套 {len(indoor_space.rooms)} 室室内平面图与 {len(edges)} 条通行路线。"
        )
        return bundle, summary
