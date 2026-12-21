"""Canonical data models for astrbot_plugin_map_companion.

All models are pure Python 3.11+ dataclasses with deterministic ``to_dict()``
and ``from_dict()`` serialization so storage, REST API, WebSocket events, and
WorldPack bundles share a single schema contract.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    """Generate a compact deterministic-prefix unique identifier."""
    return f"{prefix}_{uuid4().hex[:12]}"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _safe_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return []


def _safe_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


CANONICAL_UI_THEMES: tuple[str, ...] = (
    "dawn",
    "courtyard",
    "dusk",
    "night",
    "walnut",
    "contrast",
)
LEGACY_UI_THEMES: tuple[str, ...] = (
    "muji_paper",
    "courtyard_sage",
    "dusk_amber",
    "classical_copper",
    "starlight_blueprint",
)
AUTO_FOLLOW_COTTAGE_THEME = "auto_follow_cottage"
VALID_UI_THEMES: frozenset[str] = frozenset((*CANONICAL_UI_THEMES, *LEGACY_UI_THEMES, AUTO_FOLLOW_COTTAGE_THEME))
UI_THEME_ALIASES: dict[str, str] = {
    "auto": AUTO_FOLLOW_COTTAGE_THEME,
    "follow_cottage": AUTO_FOLLOW_COTTAGE_THEME,
    "warm_cream": "dawn",
    "light": "dawn",
    "mist": "dawn",
    "moss_courtyard": "courtyard",
    "grove": "courtyard",
    "amber_dusk": "dusk",
    "coral": "dusk",
    "midnight_ink": "night",
    "dark": "night",
    "walnut_study": "walnut",
    "high_contrast": "contrast",
    "hc": "contrast",
}
CANONICAL_TO_TILE_THEME: dict[str, str] = {
    "dawn": "muji_paper",
    "courtyard": "courtyard_sage",
    "dusk": "dusk_amber",
    "night": "starlight_blueprint",
    "walnut": "starlight_blueprint",
    "contrast": "muji_paper",
    AUTO_FOLLOW_COTTAGE_THEME: "muji_paper",
}


def normalize_ui_theme(raw: Any, default: str = "dawn") -> str:
    """Validate canonical Companion Cottage UI themes while preserving legacy IDs & aliases."""
    clean = str(raw or "").strip().lower()
    if not clean:
        return default
    if clean in VALID_UI_THEMES:
        return clean
    if clean in UI_THEME_ALIASES:
        return UI_THEME_ALIASES[clean]
    if clean.endswith("_copper") or "copper" in clean:
        return "classical_copper"
    return default


def resolve_tile_theme_id(theme_id: Any, default: str = "muji_paper") -> str:
    """Resolve either a canonical or legacy UI theme ID onto its MapLibre tile theme token key."""
    norm = normalize_ui_theme(theme_id, default=default)
    if norm in LEGACY_UI_THEMES:
        return norm
    return CANONICAL_TO_TILE_THEME.get(norm, default)


DEFAULT_ROLE_ID = "companion"
DEFAULT_ROLE_NAME = "你的伙伴"
DEFAULT_CENTER_LAT = 36.0671
DEFAULT_CENTER_LNG = 120.3826
DEFAULT_VIEWBOX_W = 640.0
DEFAULT_VIEWBOX_H = 440.0


@dataclass(frozen=True)
class IndoorCanvas:
    """Coordinate conversion for a floor plan, including non-zero SVG origins."""

    x: float = 0.0
    y: float = 0.0
    width: float = DEFAULT_VIEWBOX_W
    height: float = DEFAULT_VIEWBOX_H

    @classmethod
    def parse(cls, value: str, *, strict: bool = False) -> IndoorCanvas:
        try:
            x, y, width, height = map(float, str(value).replace(",", " ").split())
            if width > 0 and height > 0 and all(map(math.isfinite, (x, y, x + width, y + height))):
                return cls(x, y, width, height)
        except ValueError:
            pass
        if strict:
            raise ValueError("户型画布范围无效，请先修复画布。")
        return cls()

    def normalized(self, x: float, y: float) -> list[float]:
        return [round((x - self.x) / self.width, 6), round((y - self.y) / self.height, 6)]

    def point(self, x: float, y: float) -> dict[str, float]:
        return {"x": round(self.x + x * self.width, 2), "y": round(self.y + y * self.height, 2)}


VALID_BACKDROP_MODES = frozenset({"vector", "ai_art", "custom_image"})
VALID_TERRAIN_STYLES = frozenset({"coastal", "courtyard", "urban", "campus", "fantasy", "atelier"})
VALID_FLOORING_MATERIALS = frozenset({
    "oak_plank",
    "herringbone",
    "slate_tile",
    "tatami",
    "terrazzo",
    "woven_rug",
})
DEFAULT_FLOORING_BY_KIND: dict[str, str] = {
    "living": "oak_plank",
    "study": "herringbone",
    "music": "herringbone",
    "atelier": "oak_plank",
    "bedroom": "oak_plank",
    "balcony": "slate_tile",
    "kitchen": "terrazzo",
    "dining": "oak_plank",
    "tea": "tatami",
    "courtyard": "slate_tile",
    "alchemy": "slate_tile",
    "observatory": "slate_tile",
    "hallway": "terrazzo",
}
VALID_WORLD_FAMILIARITIES = frozenset({"all_known", "mostly_known", "fog_explore"})
VALID_MOBILE_BASE_KINDS = frozenset({"", "campervan", "yacht", "airship", "touring_rv", "landship"})
VALID_WALL_DISPLAY_MODES = frozenset({"full", "cutaway", "low"})
VALID_FLOOR_STACK_MODES = frozenset({"single", "translucent", "solid"})
VALID_ROOF_STYLES = frozenset({"none", "flat", "gable", "hipped"})
# Canonical 41-piece reusable 2D architectural SVG furniture catalog (SSOT)
CANONICAL_SVG_FURNITURE_TYPES: tuple[str, ...] = (
    "sofa",
    "bed",
    "desk",
    "bookshelf",
    "dining_table",
    "kitchen_counter",
    "armchair",
    "plant",
    "rug",
    "piano",
    "easel",
    "tea_table",
    "alchemy_desk",
    "telescope",
    "lamp",
    "window",
    # Venue, cafe & architectural detail pieces (25 additional -> 41 total)
    "coffee_bar",
    "round_table",
    "stage",
    "display_shelf",
    "bench",
    "coat_rack",
    "arched_window",
    "bar_counter",
    "bar_stool",
    "cafe_table",
    "cake_stand",
    "curtains",
    "espresso_machine",
    "floor_lamp",
    "flower_vase",
    "hot_drink",
    "menu_chalkboard",
    "mirror",
    "monstera",
    "pastry_case",
    "pendant_lamp",
    "photo_frame",
    "potted_plant",
    "velvet_banquette",
    "wall_clock",
)

# Full accepted set including backward-compatible legacy furniture aliases
VALID_FURNITURE_TYPES = frozenset(CANONICAL_SVG_FURNITURE_TYPES) | frozenset({
    "counter",
    "chair",
    "grand_piano",
    "piano_bench",
    "kotatsu",
})

VALID_SETTING_GENRES = frozenset({
    "modern",
    "historical",
    "ancient",
    "fantasy",
    "scifi",
    "campus",
    "coastal",
    "urban",
})
VALID_WORLD_ERAS = frozenset({
    "modern",
    "historical",
    "ancient",
    "fantasy",
    "futuristic",
})
VALID_AMBIENT_TONES = frozenset({
    "warm",
    "restrained",
    "playful",
    "formal",
})


def normalize_pet_entities(raw: Any) -> list[dict[str, Any]]:
    """Normalize explicit pet entity declarations (strictly empty unless declared)."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(_safe_list(raw), 1):
        if isinstance(item, str):
            clean = item.strip()
            if not clean:
                continue
            item = {"species": "cat", "name": clean}
        if not isinstance(item, Mapping):
            continue
        species = str(item.get("species") or item.get("kind") or "cat").strip().lower()[:24] or "cat"
        name = str(item.get("name") or item.get("label") or "").strip()[:32]
        pid = str(item.get("id") or item.get("pet_id") or f"pet_{idx}").strip()[:48] or f"pet_{idx}"
        if pid in seen:
            continue
        seen.add(pid)
        entry: dict[str, Any] = {
            "id": pid,
            "species": species,
            "name": name,
            "room_id": str(item.get("room_id") or "").strip()[:64],
            "anchor": str(item.get("anchor") or "rug").strip().lower()[:32] or "rug",
        }
        if item.get("variant"):
            entry["variant"] = str(item.get("variant")).strip()[:32]
        if item.get("x") is not None and item.get("y") is not None:
            entry["x"] = round(_safe_float(item.get("x"), 0.0), 1)
            entry["y"] = round(_safe_float(item.get("y"), 0.0), 1)
        out.append(entry)
        if len(out) >= 6:
            break
    return out


def default_world_canon(
    *,
    setting_genre: str = "modern",
    era: str = "modern",
    ambient_tone: str = "warm",
) -> dict[str, Any]:
    """Declarative single source of truth for world facts (0 keyword tables, default 0 pets)."""
    sg = str(setting_genre or "modern").strip().lower()
    if sg not in VALID_SETTING_GENRES:
        sg = "modern"
    er = str(era or "").strip().lower()
    if er not in VALID_WORLD_ERAS:
        er = "ancient" if sg == "ancient" else ("historical" if sg == "historical" else ("fantasy" if sg == "fantasy" else ("futuristic" if sg == "scifi" else "modern")))
    tone = str(ambient_tone or "warm").strip().lower()
    if tone not in VALID_AMBIENT_TONES:
        tone = "warm"
    return {
        "setting_genre": sg,
        "era": er,
        "pets": [],
        "constraints": [],
        "forbid_visual_elements": [],
        "ambient_tone": tone,
        "owner_verified": False,
    }


def normalize_world_canon(raw: Any, *, fallback_genre: str = "modern") -> dict[str, Any]:
    """Normalize a declarative ``WorldCanon`` mapping cleanly while preserving backward compat."""
    src = _safe_dict(raw)
    sg_raw = str(src.get("setting_genre") or fallback_genre or "modern").strip().lower()
    sg = sg_raw if sg_raw in VALID_SETTING_GENRES else "modern"
    base = default_world_canon(
        setting_genre=sg,
        era=str(src.get("era") or "").strip().lower(),
        ambient_tone=str(src.get("ambient_tone") or "warm").strip().lower(),
    )
    pets_raw = src.get("pets") if src.get("pets") is not None else src.get("household_pets")
    base["pets"] = normalize_pet_entities(pets_raw)
    constraints = [
        str(c).strip()[:120]
        for c in _safe_list(src.get("constraints"))
        if str(c or "").strip()
    ][:12]
    forbid = [
        str(c).strip()[:64]
        for c in _safe_list(src.get("forbid_visual_elements"))
        if str(c or "").strip()
    ][:12]
    base["constraints"] = list(dict.fromkeys(constraints))
    base["forbid_visual_elements"] = list(dict.fromkeys(forbid))
    base["owner_verified"] = bool(src.get("owner_verified", False))
    return base


def _normalize_backdrop_mode(raw: Any) -> str:
    val = str(raw or "vector").strip().lower()
    return val if val in VALID_BACKDROP_MODES else "vector"


def _normalize_terrain_style(raw: Any) -> str:
    val = str(raw or "coastal").strip().lower()
    return val if val in VALID_TERRAIN_STYLES else "coastal"


def _normalize_flooring(raw: Any, kind: str = "living") -> str:
    val = str(raw or "").strip().lower()
    if val in VALID_FLOORING_MATERIALS:
        return val
    return DEFAULT_FLOORING_BY_KIND.get(str(kind or "living").strip().lower(), "oak_plank")


def _normalize_world_familiarity(raw: Any) -> str:
    val = str(raw or "mostly_known").strip().lower()
    return val if val in VALID_WORLD_FAMILIARITIES else "mostly_known"


def _normalize_mobile_base_kind(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_MOBILE_BASE_KINDS else ""


def _normalize_wall_display_mode(raw: Any) -> str:
    val = str(raw or "cutaway").strip().lower()
    aliases = {"up": "full", "auto": "cutaway", "down": "low"}
    val = aliases.get(val, val)
    return val if val in VALID_WALL_DISPLAY_MODES else "cutaway"


def _normalize_floor_stack_mode(raw: Any) -> str:
    val = str(raw or "single").strip().lower()
    return val if val in VALID_FLOOR_STACK_MODES else "single"


def _normalize_roof_style(raw: Any) -> str:
    val = str(raw or "none").strip().lower()
    return val if val in VALID_ROOF_STYLES else "none"


def _normalize_surface_materials(raw: Any) -> dict[str, str]:
    src = _safe_dict(raw)
    out: dict[str, str] = {}
    for k, v in src.items():
        ck = str(k or "").strip()[:64]
        cv = str(v or "").strip()[:48]
        if ck and cv:
            out[ck] = cv
    return out


def _normalize_floor_id(raw: Any) -> str:
    val = str(raw or "F1").strip()
    return val or "F1"


def _infer_floor_level(floor_id: str, fallback: int = 1) -> int:
    fid = (floor_id or "F1").strip().upper()
    if fid.startswith("B") and fid[1:].isdigit():
        return -int(fid[1:])
    if fid.startswith("F") and fid[1:].isdigit():
        return int(fid[1:])
    if fid.isdigit():
        return int(fid)
    return fallback


def _default_floor_label(floor_id: str) -> str:
    fid = (floor_id or "F1").strip().upper()
    if fid.startswith("B") and fid[1:].isdigit():
        return f"地下{fid[1:]}层"
    if fid.startswith("F") and fid[1:].isdigit():
        return f"{fid[1:]}层"
    return floor_id or "1层"


def _default_vector_map(terrain_style: str = "coastal") -> dict[str, Any]:
    return {
        "backdrop_mode": "vector",
        "backdrop_image_url": "",
        "backdrop_cache_key": "",
        "ai_backdrop_url": "",
        "ai_backdrop_key": "",
        "custom_backdrop_url": "",
        "custom_backdrop_key": "",
        "terrain_style": _normalize_terrain_style(terrain_style),
        "routes": [],
        "anchors": {},
    }


def _normalize_vector_map(raw: Any) -> dict[str, Any]:
    src = _safe_dict(raw)
    base = _default_vector_map(src.get("terrain_style") or "coastal")
    mode = _normalize_backdrop_mode(src.get("backdrop_mode"))
    ai_url = _safe_str(src.get("ai_backdrop_url"), "")
    ai_key = _safe_str(src.get("ai_backdrop_key"), "")
    custom_url = _safe_str(src.get("custom_backdrop_url"), "")
    custom_key = _safe_str(src.get("custom_backdrop_key"), "")
    active_url = _safe_str(src.get("backdrop_image_url"), "")
    active_key = _safe_str(src.get("backdrop_cache_key"), "")
    if mode == "ai_art":
        ai_url = ai_url or active_url
        ai_key = ai_key or active_key
        active_url = ai_url
        active_key = ai_key
    elif mode == "custom_image":
        custom_url = custom_url or active_url
        custom_key = custom_key or active_key
        active_url = custom_url
        active_key = custom_key
    anchors_raw = _safe_dict(src.get("anchors"))
    anchors: dict[str, list[float]] = {}
    for k, v in anchors_raw.items():
        if isinstance(v, (list, tuple)) and len(v) >= 2:
            anchors[str(k)] = [
                round(max(0.04, min(0.96, _safe_float(v[0], 0.5))), 4),
                round(max(0.04, min(0.96, _safe_float(v[1], 0.5))), 4),
            ]
    routes = [dict(r) for r in _safe_list(src.get("routes")) if isinstance(r, Mapping)]
    base.update({
        "backdrop_mode": mode,
        "backdrop_image_url": active_url,
        "backdrop_cache_key": active_key,
        "ai_backdrop_url": ai_url,
        "ai_backdrop_key": ai_key,
        "custom_backdrop_url": custom_url,
        "custom_backdrop_key": custom_key,
        "terrain_style": _normalize_terrain_style(src.get("terrain_style")),
        "routes": routes,
        "anchors": anchors,
        "home_place_id": _safe_str(src.get("home_place_id"), ""),
        "fog_revision": _safe_str(src.get("fog_revision"), ""),
    })
    return base


@dataclass
class World:
    """Top-level world container (real Earth or stylized custom world, WorldPack v2)."""

    world_id: str
    role_id: str = DEFAULT_ROLE_ID
    role_name: str = DEFAULT_ROLE_NAME
    name: str = "未命名世界"
    tagline: str = ""
    aesthetic_hint: str = ""
    description: str = ""
    mode: str = "real"  # "real" | "custom"
    active_renderer: str = "auto"
    realism_level: int = 1
    theme_id: str = "muji_paper"
    default_center: dict[str, float] = field(
        default_factory=lambda: {"lat": DEFAULT_CENTER_LAT, "lng": DEFAULT_CENTER_LNG, "zoom": 13.0}
    )
    default_city: dict[str, Any] = field(
        default_factory=lambda: {
            "name": "晨光海滨城",
            "region": "海滨湾区",
            "lat": DEFAULT_CENTER_LAT,
            "lng": DEFAULT_CENTER_LNG,
            "timezone": "Asia/Shanghai",
            "zoom": 13.0,
        }
    )
    vector_map: dict[str, Any] = field(default_factory=_default_vector_map)
    world_familiarity: str = "mostly_known"  # "all_known" | "mostly_known" | "fog_explore"
    discovered_place_ids: list[str] = field(default_factory=list)
    schema_version: int = 2
    template_id: str = ""
    tags: list[str] = field(default_factory=list)
    world_canon: dict[str, Any] = field(default_factory=default_world_canon)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": int(self.schema_version or 2),
            "world_id": self.world_id,
            "template_id": self.template_id,
            "role_id": self.role_id,
            "role_name": self.role_name,
            "name": self.name,
            "tagline": self.tagline,
            "aesthetic_hint": self.aesthetic_hint,
            "description": self.description,
            "mode": self.mode,
            "active_renderer": self.active_renderer,
            "realism_level": int(self.realism_level),
            "theme_id": self.theme_id,
            "default_center": dict(self.default_center),
            "default_city": dict(self.default_city),
            "vector_map": _normalize_vector_map(self.vector_map),
            "home_place_id": str(self.vector_map.get("home_place_id") or ""),
            "world_familiarity": _normalize_world_familiarity(self.world_familiarity),
            "discovered_place_ids": list(dict.fromkeys(str(p) for p in self.discovered_place_ids if str(p).strip())),
            "tags": list(self.tags),
            "world_canon": normalize_world_canon(self.world_canon),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> World:
        center_raw = _safe_dict(data.get("default_center"))
        city_raw = _safe_dict(data.get("default_city"))
        lat = _safe_float(center_raw.get("lat"), _safe_float(city_raw.get("lat"), DEFAULT_CENTER_LAT))
        lng = _safe_float(center_raw.get("lng"), _safe_float(city_raw.get("lng"), DEFAULT_CENTER_LNG))
        zoom = _safe_float(center_raw.get("zoom"), _safe_float(city_raw.get("zoom"), 13.0))
        center = {"lat": lat, "lng": lng, "zoom": zoom}
        default_city = {
            "name": _safe_str(city_raw.get("name"), "晨光海滨城"),
            "region": _safe_str(city_raw.get("region"), ""),
            "lat": lat,
            "lng": lng,
            "timezone": _safe_str(city_raw.get("timezone"), "Asia/Shanghai"),
            "zoom": zoom,
        }
        theme_raw = normalize_ui_theme(_safe_str(data.get("theme_id"), "muji_paper"), default="muji_paper")
        now = utc_now_iso()
        disc_ids = list(
            dict.fromkeys(str(p).strip() for p in _safe_list(data.get("discovered_place_ids")) if str(p).strip())
        )
        tpl_id = _safe_str(data.get("template_id") or data.get("preset_id"), "")
        vmap = _normalize_vector_map(data.get("vector_map"))
        inferred_genre = (
            "fantasy" if tpl_id == "fantasy_tower" or vmap.get("terrain_style") == "fantasy"
            else "historical" if tpl_id == "jiangnan_courtyard"
            else "scifi" if tpl_id == "mobile_ark"
            else "campus" if tpl_id == "campus_town"
            else "coastal" if tpl_id == "coastal_cottage"
            else "modern"
        )
        raw_canon = data.get("world_canon") if data.get("world_canon") is not None else data.get("canon")
        return cls(
            world_id=_safe_str(data.get("world_id")) or new_id("world"),
            role_id=_safe_str(data.get("role_id"), DEFAULT_ROLE_ID),
            role_name=_safe_str(data.get("role_name"), DEFAULT_ROLE_NAME),
            name=_safe_str(data.get("name"), "未命名世界"),
            tagline=_safe_str(data.get("tagline"), ""),
            aesthetic_hint=_safe_str(data.get("aesthetic_hint"), ""),
            description=_safe_str(data.get("description"), ""),
            mode=_safe_str(data.get("mode"), "real") if data.get("mode") in ("real", "custom") else "real",
            active_renderer=_safe_str(data.get("active_renderer"), "auto"),
            realism_level=max(1, min(3, _safe_int(data.get("realism_level"), 1))),
            theme_id=theme_raw,
            default_center=center,
            default_city=default_city,
            vector_map=vmap,
            world_familiarity=_normalize_world_familiarity(data.get("world_familiarity")),
            discovered_place_ids=disc_ids,
            schema_version=max(2, _safe_int(data.get("schema_version"), 2)),
            template_id=tpl_id,
            tags=[str(t) for t in _safe_list(data.get("tags")) if str(t).strip()],
            world_canon=normalize_world_canon(raw_canon, fallback_genre=inferred_genre),
            created_at=_safe_str(data.get("created_at")) or now,
            updated_at=_safe_str(data.get("updated_at")) or now,
        )


@dataclass
class PlaceNode:
    """Geographic or stylized map location node."""

    place_id: str
    world_id: str
    name: str
    region_name: str = ""
    city: str = ""
    subtitle: str = ""
    kind: str = "landmark"
    indoor_or_outdoor: str = "outdoor"  # "indoor" | "outdoor"
    lat: float = 0.0
    lng: float = 0.0
    canvas_x: float = 0.5
    canvas_y: float = 0.5
    timezone: str = "Asia/Shanghai"
    familiarity_score: float = 0.15
    visit_count: int = 0
    fog_state: str = "heard"  # "hidden" | "heard" | "visited" | "home"
    indoor_space_id: str | None = None
    backdrop_key: str = "warm_apartment"
    backdrop_url: str = ""
    visual_brief: str = ""
    summary: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        cx = round(float(self.canvas_x), 4)
        cy = round(float(self.canvas_y), 4)
        return {
            "id": self.place_id,
            "place_id": self.place_id,
            "world_id": self.world_id,
            "region_name": self.region_name,
            "city": self.city,
            "name": self.name,
            "subtitle": self.subtitle,
            "kind": self.kind,
            "category": self.kind,
            "indoor_or_outdoor": self.indoor_or_outdoor,
            "lat": round(float(self.lat), 6),
            "lng": round(float(self.lng), 6),
            "canvas_x": cx,
            "canvas_y": cy,
            "canvas_pos": [cx, cy],
            "timezone": self.timezone,
            "familiarity_score": round(float(self.familiarity_score), 4),
            "visit_count": int(self.visit_count),
            "fog_state": self.fog_state,
            "indoor_space_id": self.indoor_space_id,
            "backdrop_key": self.backdrop_key,
            "backdrop_url": self.backdrop_url,
            "visual_brief": self.visual_brief,
            "summary": self.summary,
            "description": self.summary,
            "tags": list(self.tags),
            "approx_coord": "approx_coord" in self.tags,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], default_world_id: str = "") -> PlaceNode:
        lat = data.get("lat")
        if lat is None:
            lat = data.get("latitude", 0.0)
        lng = data.get("lng")
        if lng is None:
            lng = data.get("longitude", 0.0)
        raw_kind = _safe_str(data.get("kind") or data.get("category"), "landmark")
        io = _safe_str(data.get("indoor_or_outdoor"), "").lower()
        if io not in ("indoor", "outdoor"):
            io = "indoor" if raw_kind in ("home", "cafe", "hotel", "studio", "library", "bookstore", "airport", "tea_house", "atelier", "tower") else "outdoor"
        fog = _safe_str(data.get("fog_state"), "heard").lower()
        if fog not in ("hidden", "heard", "visited", "home"):
            fog = "heard"
        indoor_id = data.get("indoor_space_id")
        indoor_id_str = str(indoor_id) if indoor_id not in (None, "") else None
        canvas_pos = data.get("canvas_pos")
        raw_cx = data.get("canvas_x")
        raw_cy = data.get("canvas_y")
        if isinstance(canvas_pos, (list, tuple)) and len(canvas_pos) >= 2:
            if raw_cx is None:
                raw_cx = canvas_pos[0]
            if raw_cy is None:
                raw_cy = canvas_pos[1]
        summary = _safe_str(data.get("summary") or data.get("description"), "")
        return cls(
            place_id=_safe_str(data.get("place_id") or data.get("id")) or new_id("place"),
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            region_name=_safe_str(data.get("region_name") or data.get("region"), ""),
            city=_safe_str(data.get("city"), ""),
            name=_safe_str(data.get("name"), "未命名地点"),
            subtitle=_safe_str(data.get("subtitle"), ""),
            kind=raw_kind,
            indoor_or_outdoor=io,
            lat=max(-85.0, min(85.0, _safe_float(lat, 0.0))),
            lng=max(-180.0, min(180.0, _safe_float(lng, 0.0))),
            canvas_x=max(0.04, min(0.96, _safe_float(raw_cx, 0.5))),
            canvas_y=max(0.04, min(0.96, _safe_float(raw_cy, 0.5))),
            timezone=_safe_str(data.get("timezone"), "Asia/Shanghai"),
            familiarity_score=max(0.0, min(1.0, _safe_float(data.get("familiarity_score"), 0.15))),
            visit_count=max(0, _safe_int(data.get("visit_count"), 0)),
            fog_state=fog,
            indoor_space_id=indoor_id_str,
            backdrop_key=_safe_str(data.get("backdrop_key"), "warm_apartment"),
            backdrop_url=_safe_str(data.get("backdrop_url"), ""),
            visual_brief=_safe_str(data.get("visual_brief"), ""),
            summary=summary,
            tags=[str(t) for t in _safe_list(data.get("tags")) if str(t).strip()],
        )


@dataclass
class RoomSpec:
    """Architectural room specification inside an IndoorSpace floorplan (WorldPack v2.2)."""

    room_id: str
    name: str
    kind: str = "living"
    icon: str = "🛋️"
    floor_id: str = "F1"
    flooring: str = "oak_plank"
    x: float = 40.0
    y: float = 40.0
    w: float = 200.0
    h: float = 160.0
    door: dict[str, Any] = field(default_factory=dict)
    doorways: list[dict[str, Any]] = field(default_factory=list)
    windows: list[dict[str, Any]] = field(default_factory=list)
    furniture: list[dict[str, Any]] = field(default_factory=list)
    ambient_text: str = ""
    role_anchor: dict[str, float] = field(default_factory=lambda: {"x": 120.0, "y": 120.0})
    user_anchor: dict[str, float] = field(default_factory=lambda: {"x": 180.0, "y": 140.0})
    anchor: list[float] = field(default_factory=lambda: [0.1875, 0.2727])
    wall_material: str = ""
    palette: dict[str, str] = field(default_factory=dict)
    lighting: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, *, canvas: IndoorCanvas = IndoorCanvas()) -> dict[str, Any]:
        ra_x = float(self.role_anchor.get("x", self.x + self.w * 0.45))
        ra_y = float(self.role_anchor.get("y", self.y + self.h * 0.55))
        doorways = [dict(d) for d in self.doorways] if self.doorways else ([dict(self.door)] if self.door else [])
        primary_door = dict(self.door) if self.door else (dict(doorways[0]) if doorways else {})
        out: dict[str, Any] = {
            "id": self.room_id,
            "room_id": self.room_id,
            "name": self.name,
            "kind": self.kind,
            "icon": self.icon,
            "floor_id": _normalize_floor_id(self.floor_id),
            "flooring": _normalize_flooring(self.flooring, self.kind),
            "x": float(self.x),
            "y": float(self.y),
            "w": float(self.w),
            "h": float(self.h),
            "bounds": [float(self.x), float(self.y), float(self.w), float(self.h)],
            "door": primary_door,
            "doorways": doorways,
            "windows": [dict(w) for w in self.windows],
            "furniture": [dict(f) for f in self.furniture],
            "ambient_text": self.ambient_text,
            "role_anchor": {"x": round(ra_x, 2), "y": round(ra_y, 2)},
            "user_anchor": dict(self.user_anchor),
            "anchor": canvas.normalized(ra_x, ra_y),
        }
        if self.wall_material:
            out["wall_material"] = str(self.wall_material)
        if self.palette:
            out["palette"] = dict(self.palette)
        if self.lighting:
            out["lighting"] = dict(self.lighting)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, canvas: IndoorCanvas = IndoorCanvas()) -> RoomSpec:
        bounds = data.get("bounds")
        if isinstance(bounds, (list, tuple)) and len(bounds) >= 4:
            x = _safe_float(bounds[0], 40.0)
            y = _safe_float(bounds[1], 40.0)
            w = max(48.0, _safe_float(bounds[2], 200.0))
            h = max(48.0, _safe_float(bounds[3], 160.0))
        else:
            x = _safe_float(data.get("x"), 40.0)
            y = _safe_float(data.get("y"), 40.0)
            w = max(48.0, _safe_float(data.get("w"), 200.0))
            h = max(48.0, _safe_float(data.get("h"), 160.0))

        ra_raw = _safe_dict(data.get("role_anchor"))
        anchor_raw = data.get("anchor")
        if ra_raw and "x" in ra_raw and "y" in ra_raw:
            ra_x = _safe_float(ra_raw.get("x"), x + w * 0.45)
            ra_y = _safe_float(ra_raw.get("y"), y + h * 0.55)
        elif isinstance(anchor_raw, (list, tuple)) and len(anchor_raw) >= 2:
            ax_in = _safe_float(anchor_raw[0], (x + w * 0.45) / DEFAULT_VIEWBOX_W)
            ay_in = _safe_float(anchor_raw[1], (y + h * 0.55) / DEFAULT_VIEWBOX_H)
            if 0.0 <= ax_in <= 1.0 and 0.0 <= ay_in <= 1.0:
                ra_x = canvas.x + ax_in * canvas.width
                ra_y = canvas.y + ay_in * canvas.height
            else:
                ra_x, ra_y = ax_in, ay_in
        else:
            ra_x = x + w * 0.45
            ra_y = y + h * 0.55

        ua = _safe_dict(data.get("user_anchor"))
        door_raw = _safe_dict(data.get("door"))
        doorways_raw = [_safe_dict(item) for item in _safe_list(data.get("doorways")) if isinstance(item, Mapping)]
        if not doorways_raw and door_raw:
            doorways_raw = [dict(door_raw)]
        elif not door_raw and doorways_raw:
            door_raw = dict(doorways_raw[0])

        kind = _safe_str(data.get("kind"), "living")
        default_icons = {
            "living": "🛋️",
            "study": "📚",
            "music": "🎵",
            "atelier": "🎨",
            "bedroom": "🛏️",
            "balcony": "🌿",
            "kitchen": "☕",
            "tea": "🍵",
            "courtyard": "🎋",
            "alchemy": "⚗️",
            "observatory": "🔭",
            "hallway": "🚪",
        }
        icon = _safe_str(data.get("icon"), default_icons.get(kind, "🏠"))
        norm_anchor = canvas.normalized(ra_x, ra_y)
        furn_list: list[dict[str, Any]] = []
        for item in _safe_list(data.get("furniture")):
            if isinstance(item, Mapping):
                f_copy = dict(item)
                if "rotation" in f_copy:
                    f_copy["rotation"] = (_safe_int(f_copy.get("rotation"), 0) // 90 * 90) % 360
                furn_list.append(f_copy)
        return cls(
            room_id=_safe_str(data.get("room_id") or data.get("id")) or new_id("room"),
            name=_safe_str(data.get("name"), "房间"),
            kind=kind,
            icon=icon,
            floor_id=_normalize_floor_id(data.get("floor_id")),
            flooring=_normalize_flooring(data.get("flooring"), kind),
            x=x,
            y=y,
            w=w,
            h=h,
            door=door_raw,
            doorways=doorways_raw,
            windows=[_safe_dict(item) for item in _safe_list(data.get("windows")) if isinstance(item, Mapping)],
            furniture=furn_list,
            ambient_text=_safe_str(data.get("ambient_text"), ""),
            role_anchor={"x": round(ra_x, 2), "y": round(ra_y, 2)},
            user_anchor={
                "x": _safe_float(ua.get("x"), min(x + w - 18.0, ra_x + 42.0)),
                "y": _safe_float(ua.get("y"), min(y + h - 18.0, ra_y + 16.0)),
            },
            anchor=norm_anchor,
            wall_material=_safe_str(data.get("wall_material"), "")[:32],
            palette={str(k): str(v) for k, v in _safe_dict(data.get("palette")).items() if str(v).strip()},
            lighting=_safe_dict(data.get("lighting")),
        )


@dataclass
class FloorSpec:
    """Single floor level inside a multi-floor IndoorSpace (WorldPack v2.2)."""

    floor_id: str = "F1"
    label: str = "1层"
    level: int = 1
    rooms: list[RoomSpec] = field(default_factory=list)

    def to_dict(self, *, canvas: IndoorCanvas = IndoorCanvas()) -> dict[str, Any]:
        return {
            "floor_id": _normalize_floor_id(self.floor_id),
            "label": self.label or _default_floor_label(self.floor_id),
            "level": int(self.level),
            "rooms": [room.to_dict(canvas=canvas) for room in self.rooms],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, default_index: int = 1,
                  canvas: IndoorCanvas = IndoorCanvas()) -> FloorSpec:
        fid = _normalize_floor_id(data.get("floor_id") or data.get("id") or f"F{default_index}")
        level = _safe_int(data.get("level"), _infer_floor_level(fid, default_index))
        label = _safe_str(data.get("label") or data.get("name"), _default_floor_label(fid))
        rooms: list[RoomSpec] = []
        for item in _safe_list(data.get("rooms")):
            room = item if isinstance(item, RoomSpec) else RoomSpec.from_dict(_safe_dict(item), canvas=canvas)
            room.floor_id = fid
            rooms.append(room)
        return cls(floor_id=fid, label=label, level=level, rooms=rooms)


@dataclass
class IndoorSpace:
    """Multi-floor hybrid architectural floorplan (Vector SVG / AI Art / Custom Upload) with optional mobile base."""

    space_id: str
    place_id: str
    world_id: str = ""
    name: str = "室内空间"
    subtitle: str = ""
    theme: str = "muji_paper"
    viewbox: str = "0 0 640 440"
    exterior_label: str = "窗外风景"
    backdrop_mode: str = "vector"  # "vector" | "ai_art" | "custom_image"
    backdrop_image_url: str = ""
    backdrop_cache_key: str = ""
    ai_backdrop_url: str = ""
    ai_backdrop_key: str = ""
    custom_backdrop_url: str = ""
    custom_backdrop_key: str = ""
    rooms: list[RoomSpec] = field(default_factory=list)
    floors: list[FloorSpec] = field(default_factory=list)
    is_mobile_base: bool = False
    mobile_base_kind: str = ""
    mobile_base_label: str = ""
    render_mode: str = "2d"  # "2d" | "3d" | "voxel"
    layout_rev: int = 1
    house_style: str = ""  # classic | cabin | coastal | french | loft | washitsu | ""
    palette: dict[str, str] = field(default_factory=dict)
    lighting: dict[str, Any] = field(default_factory=dict)
    voxels: dict[str, Any] = field(default_factory=dict)
    wall_materials: dict[str, str] = field(default_factory=dict)
    floor_materials: dict[str, str] = field(default_factory=dict)
    wall_display_mode: str = "cutaway"  # "full" | "cutaway" | "low"
    floor_stack_mode: str = "single"  # "single" | "translucent" | "solid"
    roof_style: str = "none"  # "none" | "flat" | "gable" | "hipped"
    pets: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.mobile_base_kind = _normalize_mobile_base_kind(self.mobile_base_kind)
        self.is_mobile_base = bool(self.is_mobile_base)
        rm_val = str(self.render_mode or "2d").strip().lower()
        self.render_mode = rm_val if rm_val in ("2d", "3d", "voxel") else "2d"
        self.layout_rev = max(1, _safe_int(self.layout_rev, 1))
        hs_val = str(self.house_style or "").strip().lower()
        self.house_style = hs_val if hs_val in ("classic", "cabin", "coastal", "french", "loft", "washitsu") else ""
        self.palette = {str(k): str(v) for k, v in _safe_dict(self.palette).items() if str(v).strip()}
        self.lighting = _safe_dict(self.lighting)
        self.voxels = _safe_dict(self.voxels)
        self.wall_materials = _normalize_surface_materials(self.wall_materials)
        self.floor_materials = _normalize_surface_materials(self.floor_materials)
        self.wall_display_mode = _normalize_wall_display_mode(self.wall_display_mode)
        self.floor_stack_mode = _normalize_floor_stack_mode(self.floor_stack_mode)
        self.roof_style = _normalize_roof_style(self.roof_style)
        self.pets = normalize_pet_entities(self.pets)
        self._sync_floors_and_rooms()

    def assign_legacy_item_ids(self) -> None:
        """Expose legacy objects with the same stable ids used in proposals until their next save."""
        for room in self.rooms:
            for index, item in enumerate(room.furniture):
                if not item.get("item_id"):
                    stable = json.dumps([self.space_id, room.room_id, index], ensure_ascii=False).encode()
                    item["item_id"] = item.get("id") or "legacy_" + hashlib.sha256(stable).hexdigest()[:18]

    def _sync_floors_and_rooms(self, *, prefer_floors: bool = False) -> None:
        if self.floors and self.rooms and not prefer_floors:
            floor_flat: list[RoomSpec] = [rm for fl in self.floors for rm in fl.rooms]
            if self.rooms != floor_flat:
                # Caller updated self.rooms (e.g. dataclasses.replace(space, rooms=...));
                # sync those updated rooms back into existing floor buckets while preserving floor labels/levels.
                by_floor: dict[str, list[RoomSpec]] = {}
                for rm in self.rooms:
                    fid = _normalize_floor_id(rm.floor_id)
                    rm.floor_id = fid
                    by_floor.setdefault(fid, []).append(rm)
                existing_fids: set[str] = set()
                new_floors: list[FloorSpec] = []
                for fl in self.floors:
                    fid = _normalize_floor_id(fl.floor_id)
                    existing_fids.add(fid)
                    new_floors.append(
                        FloorSpec(
                            floor_id=fid,
                            label=fl.label or _default_floor_label(fid),
                            level=int(fl.level),
                            rooms=list(by_floor.get(fid, [])),
                        )
                    )
                for idx, (fid, fl_rooms) in enumerate(by_floor.items(), len(new_floors) + 1):
                    if fid not in existing_fids:
                        new_floors.append(
                            FloorSpec(
                                floor_id=fid,
                                label=_default_floor_label(fid),
                                level=_infer_floor_level(fid, idx),
                                rooms=list(fl_rooms),
                            )
                        )
                self.floors = new_floors

        if self.floors:
            flattened: list[RoomSpec] = []
            seen_ids: set[str] = set()
            for fl in self.floors:
                fl.floor_id = _normalize_floor_id(fl.floor_id)
                if not fl.label:
                    fl.label = _default_floor_label(fl.floor_id)
                for rm in fl.rooms:
                    rm.floor_id = fl.floor_id
                    if rm.room_id not in seen_ids:
                        seen_ids.add(rm.room_id)
                        flattened.append(rm)
            self.rooms = flattened
        elif self.rooms:
            by_floor = {}
            for rm in self.rooms:
                fid = _normalize_floor_id(rm.floor_id)
                rm.floor_id = fid
                by_floor.setdefault(fid, []).append(rm)
            self.floors = [
                FloorSpec(
                    floor_id=fid,
                    label=_default_floor_label(fid),
                    level=_infer_floor_level(fid, idx),
                    rooms=fl_rooms,
                )
                for idx, (fid, fl_rooms) in enumerate(by_floor.items(), 1)
            ]

    def to_dict(self) -> dict[str, Any]:
        self._sync_floors_and_rooms()
        canvas = IndoorCanvas.parse(self.viewbox)
        mode = _normalize_backdrop_mode(self.backdrop_mode)
        active_url = (
            self.ai_backdrop_url or self.backdrop_image_url
            if mode == "ai_art"
            else (self.custom_backdrop_url or self.backdrop_image_url if mode == "custom_image" else "")
        )
        active_key = (
            self.ai_backdrop_key or self.backdrop_cache_key
            if mode == "ai_art"
            else (self.custom_backdrop_key or self.backdrop_cache_key if mode == "custom_image" else "")
        )
        return {
            "id": self.space_id,
            "space_id": self.space_id,
            "place_id": self.place_id,
            "world_id": self.world_id,
            "name": self.name,
            "subtitle": self.subtitle,
            "theme": self.theme,
            "viewbox": self.viewbox,
            "exterior_label": self.exterior_label,
            "backdrop_mode": mode,
            "backdrop_image_url": active_url,
            "backdrop_cache_key": active_key,
            "ai_backdrop_url": self.ai_backdrop_url,
            "ai_backdrop_key": self.ai_backdrop_key,
            "custom_backdrop_url": self.custom_backdrop_url,
            "custom_backdrop_key": self.custom_backdrop_key,
            "is_mobile_base": bool(self.is_mobile_base),
            "mobile_base_kind": self.mobile_base_kind,
            "mobile_base_label": self.mobile_base_label,
            "render_mode": self.render_mode if self.render_mode in ("2d", "3d", "voxel") else "2d",
            "layout_rev": max(1, int(self.layout_rev or 1)),
            "house_style": self.house_style,
            "palette": dict(self.palette),
            "lighting": dict(self.lighting),
            "voxels": dict(self.voxels) if self.voxels else {"grid_unit_m": 0.25, "bounds": [32, 16, 24], "blocks": []},
            "wall_materials": dict(self.wall_materials),
            "floor_materials": dict(self.floor_materials),
            "wall_display_mode": _normalize_wall_display_mode(self.wall_display_mode),
            "floor_stack_mode": _normalize_floor_stack_mode(self.floor_stack_mode),
            "roof_style": _normalize_roof_style(self.roof_style),
            "pets": normalize_pet_entities(self.pets),
            "floor_count": max(1, len(self.floors)) if self.rooms else len(self.floors),
            "floors": [fl.to_dict(canvas=canvas) for fl in self.floors],
            "rooms": [room.to_dict(canvas=canvas) for room in self.rooms],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], default_world_id: str = "") -> IndoorSpace:
        canvas = IndoorCanvas.parse(str(data.get("viewbox") or ""))
        raw_floors = _safe_list(data.get("floors"))
        floors: list[FloorSpec] = [
            item if isinstance(item, FloorSpec) else FloorSpec.from_dict(_safe_dict(item), default_index=idx, canvas=canvas)
            for idx, item in enumerate(raw_floors, 1)
            if isinstance(item, (FloorSpec, Mapping))
        ]
        rooms = [
            item if isinstance(item, RoomSpec) else RoomSpec.from_dict(_safe_dict(item), canvas=canvas)
            for item in _safe_list(data.get("rooms"))
            if isinstance(item, (RoomSpec, Mapping))
        ]
        mode = _normalize_backdrop_mode(data.get("backdrop_mode"))
        active_url = _safe_str(data.get("backdrop_image_url"), "")
        active_key = _safe_str(data.get("backdrop_cache_key"), "")
        ai_url = _safe_str(data.get("ai_backdrop_url"), active_url if mode == "ai_art" else "")
        ai_key = _safe_str(data.get("ai_backdrop_key"), active_key if mode == "ai_art" else "")
        custom_url = _safe_str(data.get("custom_backdrop_url"), active_url if mode == "custom_image" else "")
        custom_key = _safe_str(data.get("custom_backdrop_key"), active_key if mode == "custom_image" else "")
        return cls(
            space_id=_safe_str(data.get("space_id") or data.get("id")) or new_id("indoor"),
            place_id=_safe_str(data.get("place_id"), ""),
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            name=_safe_str(data.get("name"), "室内空间"),
            subtitle=_safe_str(data.get("subtitle"), ""),
            theme=_safe_str(data.get("theme"), "muji_paper"),
            viewbox=_safe_str(data.get("viewbox"), "0 0 640 440"),
            exterior_label=_safe_str(data.get("exterior_label"), "窗外风景"),
            backdrop_mode=mode,
            backdrop_image_url=active_url,
            backdrop_cache_key=active_key,
            ai_backdrop_url=ai_url,
            ai_backdrop_key=ai_key,
            custom_backdrop_url=custom_url,
            custom_backdrop_key=custom_key,
            rooms=[] if floors else rooms,
            floors=floors,
            is_mobile_base=bool(data.get("is_mobile_base", False)),
            mobile_base_kind=_normalize_mobile_base_kind(data.get("mobile_base_kind")),
            mobile_base_label=_safe_str(data.get("mobile_base_label"), ""),
            render_mode=_safe_str(data.get("render_mode"), "2d"),
            layout_rev=max(1, _safe_int(data.get("layout_rev"), 1)),
            house_style=_safe_str(data.get("house_style"), ""),
            palette={str(k): str(v) for k, v in _safe_dict(data.get("palette")).items() if str(v).strip()},
            lighting=_safe_dict(data.get("lighting")),
            voxels=_safe_dict(data.get("voxels")),
            wall_materials=_normalize_surface_materials(data.get("wall_materials")),
            floor_materials=_normalize_surface_materials(data.get("floor_materials")),
            wall_display_mode=_normalize_wall_display_mode(data.get("wall_display_mode")),
            floor_stack_mode=_normalize_floor_stack_mode(data.get("floor_stack_mode")),
            roof_style=_normalize_roof_style(data.get("roof_style")),
            pets=normalize_pet_entities(data.get("pets")),
        )

    def find_room(self, room_id: str | None) -> RoomSpec | None:
        if not room_id:
            return None
        for room in self.rooms:
            if room.room_id == room_id:
                return room
        return None

    def find_floor(self, floor_id: str | None) -> FloorSpec | None:
        if not floor_id:
            return None
        target = _normalize_floor_id(floor_id)
        for fl in self.floors:
            if fl.floor_id == target:
                return fl
        return None

    def find_floor_of_room(self, room_id: str | None) -> FloorSpec | None:
        if not room_id:
            return None
        for fl in self.floors:
            for rm in fl.rooms:
                if rm.room_id == room_id:
                    return fl
        return None

    def add_floor(self, floor_id: str, label: str = "", level: int | None = None) -> FloorSpec:
        self._sync_floors_and_rooms()
        fid = _normalize_floor_id(floor_id)
        existing = self.find_floor(fid)
        if existing is not None:
            if label:
                existing.label = label
            return existing
        resolved_level = level if level is not None else _infer_floor_level(fid, len(self.floors) + 1)
        fl = FloorSpec(
            floor_id=fid,
            label=label.strip() if label else _default_floor_label(fid),
            level=int(resolved_level),
            rooms=[],
        )
        self.floors.append(fl)
        self.floors.sort(key=lambda item: (item.level, item.floor_id))
        self._sync_floors_and_rooms(prefer_floors=True)
        return fl

    def move_room_to_floor(self, room_id: str, target_floor_id: str) -> bool:
        self._sync_floors_and_rooms()
        target_fl = self.find_floor(target_floor_id)
        if target_fl is None:
            target_fl = self.add_floor(target_floor_id)
        moving_room: RoomSpec | None = None
        for fl in self.floors:
            for idx, rm in enumerate(fl.rooms):
                if rm.room_id == room_id:
                    if fl.floor_id == target_fl.floor_id:
                        return True
                    moving_room = fl.rooms.pop(idx)
                    break
            if moving_room is not None:
                break
        if moving_room is None:
            return False
        moving_room.floor_id = target_fl.floor_id
        target_fl.rooms.append(moving_room)
        self._sync_floors_and_rooms(prefer_floors=True)
        return True


@dataclass
class TransitEdge:
    """Directed or bidirectional route edge connecting two places."""

    edge_id: str
    world_id: str
    from_place_id: str
    to_place_id: str
    mode: str = "walk"  # walk | tram | subway | rail | flight | car | custom
    label: str = ""
    duration_min: float = 10.0
    distance_km: float = 0.0
    waypoints: list[list[float]] = field(default_factory=list)
    bidirectional: bool = True
    origin: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "world_id": self.world_id,
            "from_place_id": self.from_place_id,
            "to_place_id": self.to_place_id,
            "mode": self.mode,
            "label": self.label,
            "duration_min": round(float(self.duration_min), 1),
            "distance_km": round(float(self.distance_km), 2),
            "waypoints": [list(pt) for pt in self.waypoints],
            "bidirectional": bool(self.bidirectional),
            "origin": self.origin,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], default_world_id: str = "") -> TransitEdge:
        from_id = _safe_str(data.get("from_place_id"), "")
        to_id = _safe_str(data.get("to_place_id"), "")
        mode = _safe_str(data.get("mode"), "walk").lower()
        edge_id = _safe_str(data.get("edge_id")) or f"edge:{from_id}->{to_id}:{mode}"
        raw_wps = _safe_list(data.get("waypoints"))
        waypoints: list[list[float]] = []
        for pt in raw_wps:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                waypoints.append([_safe_float(pt[0]), _safe_float(pt[1])])
        return cls(
            edge_id=edge_id,
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            from_place_id=from_id,
            to_place_id=to_id,
            mode=mode,
            label=_safe_str(data.get("label"), ""),
            duration_min=max(1.0, _safe_float(data.get("duration_min"), 10.0)),
            distance_km=max(0.0, _safe_float(data.get("distance_km"), 0.0)),
            waypoints=waypoints,
            bidirectional=bool(data.get("bidirectional", True)),
            origin=str(data.get("origin") or "unknown"),
        )


_ADVERSE_LEVEL_BY_CANONICAL_CODE: dict[str, int] = {
    "clear": 0,
    "partly_cloudy": 0,
    "overcast": 0,
    "cloudy": 0,
    "fog": 1,
    "drizzle": 1,
    "rain_light": 1,
    "light_rain": 1,
    "rain": 2,
    "showers": 2,
    "snow_light": 2,
    "light_snow": 2,
    "snow": 2,
    "sleet": 2,
    "rain_heavy": 3,
    "heavy_rain": 3,
    "snow_heavy": 3,
    "heavy_snow": 3,
    "thunderstorm": 3,
    "storm": 3,
    "hail": 3,
    "typhoon": 3,
    "blizzard": 3,
    "squall": 3,
}


def _wmo_to_adverse_level(weather_code: int | None, canonical_code: str = "") -> int:
    if weather_code is not None and not isinstance(weather_code, bool):
        wc = int(weather_code)
        if wc in (0, 1, 2, 3):
            return 0
        if wc in (45, 48, 51, 53, 55, 56, 57, 61, 80):
            return 1
        if wc in (63, 66, 71, 73, 77, 81, 85):
            return 2
        if wc in (65, 67, 75, 82, 86, 95, 96, 99):
            return 3
        if wc >= 95:
            return 3
        if wc >= 70:
            return 2
        if wc >= 50:
            return 1
        return 0
    return _ADVERSE_LEVEL_BY_CANONICAL_CODE.get(str(canonical_code or "").strip().lower(), 0)


@dataclass
class WeatherInfo:
    """Real-time or deterministic offline weather state for a location.

    Authoritative weather metadata contract:
    - ``weather_code`` carries standard WMO integer code (0..99) when known.
    - ``adverse_level`` carries normalized severity ``0..3`` (0=benign,
      1=mild drizzle/fog, 2=moderate rain/snow, 3=heavy storm/blizzard/thunder).
    """

    code: str = "clear"
    condition: str = "晴朗"
    temperature_c: float = 16.0
    humidity_pct: int = 58
    wind_kph: float = 8.0
    icon: str = "sun"
    solar_phase: str = "afternoon"
    source: str = "fallback"  # "open-meteo" | "fallback"
    fetched_at: str = field(default_factory=utc_now_iso)
    weather_code: int | None = None
    adverse_level: int | None = None
    valid_until: str = ""

    def __post_init__(self) -> None:
        if self.weather_code is not None and not isinstance(self.weather_code, bool):
            try:
                wc = int(self.weather_code)
                self.weather_code = wc if 0 <= wc <= 99 else None
            except (TypeError, ValueError):
                self.weather_code = None
        else:
            self.weather_code = None
        if self.adverse_level is None or isinstance(self.adverse_level, bool):
            self.adverse_level = _wmo_to_adverse_level(self.weather_code, self.code)
        else:
            try:
                self.adverse_level = max(0, min(3, int(self.adverse_level)))
            except (TypeError, ValueError):
                self.adverse_level = _wmo_to_adverse_level(self.weather_code, self.code)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "condition": self.condition,
            "temperature_c": round(float(self.temperature_c), 1),
            "humidity_pct": int(self.humidity_pct),
            "wind_kph": round(float(self.wind_kph), 1),
            "icon": self.icon,
            "solar_phase": self.solar_phase,
            "source": self.source,
            "fetched_at": self.fetched_at,
            "valid_until": self.valid_until,
            "estimated": self.source == "fallback",
            "adverse_level": int(self.adverse_level if self.adverse_level is not None else 0),
        }
        if self.weather_code is not None:
            payload["weather_code"] = int(self.weather_code)
        return payload

    def short_summary(self) -> str:
        temp_val = round(self.temperature_c)
        return f"{self.condition} {temp_val}°C"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WeatherInfo:
        raw_wc = data.get("weather_code")
        wc: int | None = None
        if raw_wc is not None and not isinstance(raw_wc, bool) and str(raw_wc).strip() != "":
            try:
                parsed_wc = int(raw_wc)
                if 0 <= parsed_wc <= 99:
                    wc = parsed_wc
            except (TypeError, ValueError):
                wc = None
        raw_adv = data.get("adverse_level")
        adv: int | None = None
        if raw_adv is not None and not isinstance(raw_adv, bool) and str(raw_adv).strip() != "":
            try:
                adv = max(0, min(3, int(raw_adv)))
            except (TypeError, ValueError):
                adv = None
        return cls(
            code=_safe_str(data.get("code"), "clear"),
            condition=_safe_str(data.get("condition"), "晴朗"),
            temperature_c=_safe_float(data.get("temperature_c"), 16.0),
            humidity_pct=max(0, min(100, _safe_int(data.get("humidity_pct"), 58))),
            wind_kph=max(0.0, _safe_float(data.get("wind_kph"), 8.0)),
            icon=_safe_str(data.get("icon"), "sun"),
            solar_phase=_safe_str(data.get("solar_phase"), "afternoon"),
            source=_safe_str(data.get("source"), "fallback"),
            fetched_at=_safe_str(data.get("fetched_at")) or utc_now_iso(),
            valid_until=_safe_str(data.get("valid_until")),
            weather_code=wc,
            adverse_level=adv,
        )


MOOD_LABELS: dict[str, str] = {
    "focused": "专注",
    "calm": "平静",
    "smile": "愉悦",
    "shy": "微赧",
    "thinking": "思索",
    "tired": "微倦",
    "warm": "暖意",
}


@dataclass
class PresenceState:
    """Live zero-token FSM presence state for a character in a world."""

    role_id: str
    world_id: str
    current_place_id: str
    room_id: str | None = None
    state: str = "staying"  # "staying" | "commuting" | "co_present" | "observing"
    presence_mode: str = "observing"  # "observing" | "co_present" | "staying"
    co_present: bool = False
    co_present_expires_at: str = ""
    mood: str = "focused"
    mood_label: str = "专注"
    custom_mood_note: str = ""
    activity: str = "安静待在原地"
    status_line: str = ""
    current_lat: float = 0.0
    current_lng: float = 0.0
    transit: dict[str, Any] | None = None
    queue_revision: str = ""
    queued_next_place_id: str | None = None
    pending_arrival_prompt: dict[str, Any] | None = None
    last_slice_text: str = ""
    last_slice_at: str = ""
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_id": self.role_id,
            "world_id": self.world_id,
            "current_place_id": self.current_place_id,
            "room_id": self.room_id,
            "state": self.state,
            "presence_mode": self.presence_mode,
            "co_present": bool(self.co_present),
            "co_present_expires_at": self.co_present_expires_at,
            "mood": self.mood,
            "mood_label": self.mood_label or MOOD_LABELS.get(self.mood, "平静"),
            "custom_mood_note": self.custom_mood_note,
            "activity": self.activity,
            "status_line": self.status_line,
            "current_lat": round(float(self.current_lat), 6),
            "current_lng": round(float(self.current_lng), 6),
            "transit": dict(self.transit) if isinstance(self.transit, Mapping) else None,
            "queue_revision": self.queue_revision,
            "queued_next_place_id": self.queued_next_place_id,
            "pending_arrival_prompt": (
                dict(self.pending_arrival_prompt) if isinstance(self.pending_arrival_prompt, Mapping) else None
            ),
            "last_slice_text": self.last_slice_text,
            "last_slice_at": self.last_slice_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PresenceState:
        mood = _safe_str(data.get("mood"), "calm")
        state = _safe_str(data.get("state"), "staying").lower()
        if state not in ("staying", "commuting", "co_present", "observing"):
            state = "staying"
        co_present = bool(data.get("co_present", state == "co_present"))
        presence_mode = _safe_str(
            data.get("presence_mode"),
            "co_present" if co_present else "observing",
        )
        room_raw = data.get("room_id")
        room_id = str(room_raw) if room_raw not in (None, "") else None
        transit_raw = data.get("transit")
        transit = dict(transit_raw) if isinstance(transit_raw, Mapping) else None
        queued_raw = data.get("queued_next_place_id")
        queued_next = str(queued_raw).strip() if queued_raw not in (None, "") else None
        prompt_raw = data.get("pending_arrival_prompt")
        pending_prompt = dict(prompt_raw) if isinstance(prompt_raw, Mapping) else None
        return cls(
            role_id=_safe_str(data.get("role_id"), DEFAULT_ROLE_ID),
            world_id=_safe_str(data.get("world_id"), ""),
            current_place_id=_safe_str(data.get("current_place_id"), ""),
            room_id=room_id,
            state=state,
            presence_mode=presence_mode,
            co_present=co_present,
            co_present_expires_at=_safe_str(data.get("co_present_expires_at"), ""),
            mood=mood,
            mood_label=_safe_str(data.get("mood_label")) or MOOD_LABELS.get(mood, "平静"),
            custom_mood_note=_safe_str(data.get("custom_mood_note"), "")[:80],
            activity=_safe_str(data.get("activity"), "安静休整"),
            status_line=_safe_str(data.get("status_line"), ""),
            current_lat=_safe_float(data.get("current_lat"), 0.0),
            current_lng=_safe_float(data.get("current_lng"), 0.0),
            transit=transit,
            queue_revision=str(data.get("queue_revision") or ""),
            queued_next_place_id=queued_next,
            pending_arrival_prompt=pending_prompt,
            last_slice_text=_safe_str(data.get("last_slice_text"), ""),
            last_slice_at=_safe_str(data.get("last_slice_at"), ""),
            updated_at=_safe_str(data.get("updated_at")) or utc_now_iso(),
        )


@dataclass
class JourneyLog:
    """Chronological arrival or spatial activity entry scoped to a place_id."""

    log_id: str
    role_id: str
    world_id: str
    place_id: str
    summary: str
    place_name: str = ""
    arrived_at: str = field(default_factory=utc_now_iso)
    day_offset: int = 0  # -1 yesterday, 0 today, +1 tomorrow
    time_label: str = ""
    weather_summary: str = ""
    slice_text: str = ""
    mode: str = "stay"
    visibility: str = "public"  # "public" | "private_pair"

    def to_dict(self) -> dict[str, Any]:
        return {
            "log_id": self.log_id,
            "role_id": self.role_id,
            "world_id": self.world_id,
            "place_id": self.place_id,
            "place_name": self.place_name,
            "arrived_at": self.arrived_at,
            "day_offset": int(self.day_offset),
            "time_label": self.time_label,
            "summary": self.summary,
            "weather_summary": self.weather_summary,
            "slice_text": self.slice_text,
            "mode": self.mode,
            "visibility": self.visibility,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, default_role_id: str = DEFAULT_ROLE_ID, default_world_id: str = "") -> JourneyLog:
        arrived = _safe_str(data.get("arrived_at")) or utc_now_iso()
        t_label = _safe_str(data.get("time_label"))
        if not t_label and len(arrived) >= 16 and "T" in arrived:
            t_label = arrived[11:16]
        return cls(
            log_id=_safe_str(data.get("log_id")) or new_id("log"),
            role_id=_safe_str(data.get("role_id")) or default_role_id,
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            place_id=_safe_str(data.get("place_id"), ""),
            place_name=_safe_str(data.get("place_name"), ""),
            arrived_at=arrived,
            day_offset=_safe_int(data.get("day_offset"), 0),
            time_label=t_label,
            summary=_safe_str(data.get("summary"), ""),
            weather_summary=_safe_str(data.get("weather_summary"), ""),
            slice_text=_safe_str(data.get("slice_text"), ""),
            mode=_safe_str(data.get("mode"), "stay"),
            visibility=_safe_str(data.get("visibility"), "public"),
        )


@dataclass
class PhotoPin:
    """Geo-tagged Polaroid photo pin anchored to a place_id."""

    pin_id: str
    role_id: str
    world_id: str
    place_id: str
    caption: str
    taken_at: str = field(default_factory=utc_now_iso)
    thumb_ref: str = ""
    artifact_id: str = ""
    palette: list[str] = field(default_factory=lambda: ["#2d3b55", "#d9a96a", "#f4efe6"])
    visibility: str = "private_pair"  # "private_pair" | "public"

    capture: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pin_id": self.pin_id,
            "role_id": self.role_id,
            "world_id": self.world_id,
            "place_id": self.place_id,
            "caption": self.caption,
            "taken_at": self.taken_at,
            "thumb_ref": self.thumb_ref,
            "artifact_id": self.artifact_id,
            "palette": list(self.palette),
            "visibility": self.visibility,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, default_role_id: str = DEFAULT_ROLE_ID, default_world_id: str = "") -> PhotoPin:
        palette = [str(c) for c in _safe_list(data.get("palette")) if str(c).strip()]
        if not palette:
            palette = ["#2d3b55", "#d9a96a", "#f4efe6"]
        return cls(
            pin_id=_safe_str(data.get("pin_id")) or new_id("pin"),
            role_id=_safe_str(data.get("role_id")) or default_role_id,
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            place_id=_safe_str(data.get("place_id"), ""),
            caption=_safe_str(data.get("caption"), ""),
            taken_at=_safe_str(data.get("taken_at")) or utc_now_iso(),
            thumb_ref=_safe_str(data.get("thumb_ref"), ""),
            artifact_id=_safe_str(data.get("artifact_id"), ""),
            palette=palette,
            visibility=_safe_str(data.get("visibility"), "private_pair"),
        )


@dataclass
class PlaceMemory:
    """Geo-tagged memory capsule (local mirror & memory_companion bridge payload)."""

    memory_id: str
    role_id: str
    world_id: str
    place_id: str
    title: str
    content: str
    created_at: str = field(default_factory=utc_now_iso)
    visibility: str = "private_pair"  # "private_pair" | "public"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "role_id": self.role_id,
            "world_id": self.world_id,
            "place_id": self.place_id,
            "title": self.title,
            "content": self.content,
            "created_at": self.created_at,
            "visibility": self.visibility,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, default_role_id: str = DEFAULT_ROLE_ID, default_world_id: str = "") -> PlaceMemory:
        return cls(
            memory_id=_safe_str(data.get("memory_id")) or new_id("mem"),
            role_id=_safe_str(data.get("role_id")) or default_role_id,
            world_id=_safe_str(data.get("world_id")) or default_world_id,
            place_id=_safe_str(data.get("place_id"), ""),
            title=_safe_str(data.get("title"), "此地回忆"),
            content=_safe_str(data.get("content"), ""),
            created_at=_safe_str(data.get("created_at")) or utc_now_iso(),
            visibility=_safe_str(data.get("visibility"), "private_pair"),
            metadata=_safe_dict(data.get("metadata")),
        )


@dataclass
class ProactiveCandidate:
    """High-resonance map journey event candidate for private_companion proactive pool."""

    candidate_id: str
    role_id: str
    event_type: str  # "flight_landed" | "first_visit" | "weather_shift"
    title: str
    detail: str
    place_id: str
    source_owner: str = "map.journey"
    thought_origin: str = "map_journey_event"
    note: str = "可按角色性格决定是否简短分享。"
    occurred_at: str = field(default_factory=utc_now_iso)
    expires_at: str = ""
    resonance_score: float = 0.8
    consumed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "source_owner": self.source_owner,
            "thought_origin": self.thought_origin,
            "event_type": self.event_type,
            "title": self.title,
            "detail": self.detail,
            "note": self.note,
            "place_id": self.place_id,
            "occurred_at": self.occurred_at,
            "expires_at": self.expires_at,
            "resonance_score": round(float(self.resonance_score), 3),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], default_role_id: str = DEFAULT_ROLE_ID) -> ProactiveCandidate:
        return cls(
            candidate_id=_safe_str(data.get("candidate_id")) or new_id("map_cand"),
            role_id=_safe_str(data.get("role_id")) or default_role_id,
            source_owner=_safe_str(data.get("source_owner"), "map.journey"),
            thought_origin=_safe_str(data.get("thought_origin"), "map_journey_event"),
            event_type=_safe_str(data.get("event_type"), "first_visit"),
            title=_safe_str(data.get("title"), ""),
            detail=_safe_str(data.get("detail"), ""),
            note=_safe_str(data.get("note"), "可按角色性格决定是否简短分享。"),
            place_id=_safe_str(data.get("place_id"), ""),
            occurred_at=_safe_str(data.get("occurred_at")) or utc_now_iso(),
            expires_at=_safe_str(data.get("expires_at"), ""),
            resonance_score=max(0.0, min(1.0, _safe_float(data.get("resonance_score"), 0.8))),
            consumed=bool(data.get("consumed", False)),
        )


@dataclass
class SceneMessage:
    """Message rendered in the VN Scene Stage & Chat Triad."""

    id: str
    role_id: str
    world_id: str
    place_id: str
    sender: str  # "role" | "user" | "system"
    name: str
    text: str
    timestamp: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    mode: str = "scene"
    visibility: str = "private_pair"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role_id": self.role_id,
            "world_id": self.world_id,
            "place_id": self.place_id,
            "sender": self.sender,
            "name": self.name,
            "text": self.text,
            "timestamp": self.timestamp or (self.created_at[11:16] if len(self.created_at) >= 16 else ""),
            "created_at": self.created_at,
            "mode": self.mode,
            "visibility": self.visibility,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SceneMessage:
        created = _safe_str(data.get("created_at")) or utc_now_iso()
        ts = _safe_str(data.get("timestamp")) or (created[11:16] if len(created) >= 16 else "")
        return cls(
            id=_safe_str(data.get("id")) or new_id("msg"),
            role_id=_safe_str(data.get("role_id"), DEFAULT_ROLE_ID),
            world_id=_safe_str(data.get("world_id"), ""),
            place_id=_safe_str(data.get("place_id"), ""),
            sender=_safe_str(data.get("sender"), "role"),
            name=_safe_str(data.get("name"), ""),
            text=_safe_str(data.get("text"), ""),
            timestamp=ts,
            created_at=created,
            mode=_safe_str(data.get("mode"), "scene"),
            visibility=_safe_str(data.get("visibility"), "private_pair"),
        )


@dataclass
class SceneSnapshot:
    """Canonical Single-Source-of-Truth snapshot driving Map, Header, Indoor & VN Stage."""

    snapshot_id: str
    captured_at: str
    role_id: str
    role_name: str
    world_id: str
    world_mode: str
    place_id: str
    place_name: str
    place_kind: str
    city: str
    region: str
    indoor_or_outdoor: str
    has_indoor_floorplan: bool
    indoor_space_id: str | None
    room_id: str | None
    room_name: str | None
    latitude: float
    longitude: float
    timezone: str
    local_time_label: str
    local_hour: int
    solar_phase: str
    weather: dict[str, Any]
    status: str
    presence_mode: str
    co_present: bool
    mood: str
    mood_label: str
    activity: str
    status_line: str
    familiarity_score: float
    visit_count: int
    familiarity_label: str
    backdrop_key: str
    backdrop_url: str
    character_layer: dict[str, Any]
    transit: dict[str, Any] | None = None
    distance_arc: dict[str, Any] | None = None
    user_live_context: dict[str, Any] | None = None
    place_logs: list[dict[str, Any]] = field(default_factory=list)
    recent_messages: list[dict[str, Any]] = field(default_factory=list)
    floor_id: str | None = None
    floor_label: str | None = None
    world_familiarity: str = "mostly_known"
    discovered_place_ids: list[str] = field(default_factory=list)
    anti_spoiler_hint: str = ""
    queue_revision: str = ""
    queued_next_place_id: str | None = None
    queued_next_place_name: str | None = None
    pending_arrival_prompt: dict[str, Any] | None = None
    live_mood: dict[str, Any] | None = None
    custom_mood_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "captured_at": self.captured_at,
            "role_id": self.role_id,
            "role_name": self.role_name,
            "world_id": self.world_id,
            "world_mode": self.world_mode,
            "place_id": self.place_id,
            "place_name": self.place_name,
            "place_kind": self.place_kind,
            "city": self.city,
            "region": self.region,
            "indoor_or_outdoor": self.indoor_or_outdoor,
            "has_indoor_floorplan": bool(self.has_indoor_floorplan),
            "indoor_space_id": self.indoor_space_id,
            "floor_id": self.floor_id,
            "floor_label": self.floor_label,
            "room_id": self.room_id,
            "room_name": self.room_name,
            "latitude": round(float(self.latitude), 6),
            "longitude": round(float(self.longitude), 6),
            "timezone": self.timezone,
            "local_time_label": self.local_time_label,
            "local_hour": int(self.local_hour),
            "solar_phase": self.solar_phase,
            "weather": dict(self.weather),
            "status": self.status,
            "presence_mode": self.presence_mode,
            "co_present": bool(self.co_present),
            "mood": self.mood,
            "mood_label": self.mood_label,
            "custom_mood_note": self.custom_mood_note,
            "activity": self.activity,
            "status_line": self.status_line,
            "familiarity_score": round(float(self.familiarity_score), 4),
            "visit_count": int(self.visit_count),
            "familiarity_label": self.familiarity_label,
            "world_familiarity": _normalize_world_familiarity(self.world_familiarity),
            "discovered_place_ids": list(self.discovered_place_ids),
            "anti_spoiler_hint": self.anti_spoiler_hint,
            "backdrop_key": self.backdrop_key,
            "backdrop_url": self.backdrop_url,
            "character_layer": dict(self.character_layer),
            "transit": dict(self.transit) if isinstance(self.transit, Mapping) else None,
            "queue_revision": self.queue_revision,
            "queued_next_place_id": self.queued_next_place_id,
            "queued_next_place_name": self.queued_next_place_name,
            "pending_arrival_prompt": (
                dict(self.pending_arrival_prompt) if isinstance(self.pending_arrival_prompt, Mapping) else None
            ),
            "live_mood": dict(self.live_mood) if isinstance(self.live_mood, Mapping) else None,
            "distance_arc": dict(self.distance_arc) if isinstance(self.distance_arc, Mapping) else None,
            "user_live_context": dict(self.user_live_context) if isinstance(self.user_live_context, Mapping) else None,
            "place_logs": [dict(item) for item in self.place_logs],
            "recent_messages": [dict(item) for item in self.recent_messages],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SceneSnapshot:
        return cls(
            snapshot_id=_safe_str(data.get("snapshot_id")) or new_id("snap"),
            captured_at=_safe_str(data.get("captured_at")) or utc_now_iso(),
            role_id=_safe_str(data.get("role_id"), DEFAULT_ROLE_ID),
            role_name=_safe_str(data.get("role_name"), DEFAULT_ROLE_NAME),
            world_id=_safe_str(data.get("world_id"), ""),
            world_mode=_safe_str(data.get("world_mode"), "real"),
            place_id=_safe_str(data.get("place_id"), ""),
            place_name=_safe_str(data.get("place_name"), ""),
            place_kind=_safe_str(data.get("place_kind"), "landmark"),
            city=_safe_str(data.get("city"), ""),
            region=_safe_str(data.get("region"), ""),
            indoor_or_outdoor=_safe_str(data.get("indoor_or_outdoor"), "outdoor"),
            has_indoor_floorplan=bool(data.get("has_indoor_floorplan", False)),
            indoor_space_id=data.get("indoor_space_id"),
            floor_id=data.get("floor_id"),
            floor_label=data.get("floor_label"),
            room_id=data.get("room_id"),
            room_name=data.get("room_name"),
            latitude=_safe_float(data.get("latitude"), 0.0),
            longitude=_safe_float(data.get("longitude"), 0.0),
            timezone=_safe_str(data.get("timezone"), "Asia/Shanghai"),
            local_time_label=_safe_str(data.get("local_time_label"), ""),
            local_hour=_safe_int(data.get("local_hour"), 12),
            solar_phase=_safe_str(data.get("solar_phase"), "afternoon"),
            weather=_safe_dict(data.get("weather")),
            status=_safe_str(data.get("status"), "staying"),
            presence_mode=_safe_str(data.get("presence_mode"), "observing"),
            co_present=bool(data.get("co_present", False)),
            mood=_safe_str(data.get("mood"), "calm"),
            mood_label=_safe_str(data.get("mood_label"), "平静"),
            activity=_safe_str(data.get("activity"), ""),
            status_line=_safe_str(data.get("status_line"), ""),
            familiarity_score=_safe_float(data.get("familiarity_score"), 0.0),
            visit_count=_safe_int(data.get("visit_count"), 0),
            familiarity_label=_safe_str(data.get("familiarity_label"), ""),
            world_familiarity=_normalize_world_familiarity(data.get("world_familiarity")),
            discovered_place_ids=[str(p) for p in _safe_list(data.get("discovered_place_ids")) if str(p).strip()],
            anti_spoiler_hint=_safe_str(data.get("anti_spoiler_hint"), ""),
            backdrop_key=_safe_str(data.get("backdrop_key"), "warm_apartment"),
            backdrop_url=_safe_str(data.get("backdrop_url"), ""),
            character_layer=_safe_dict(data.get("character_layer")),
            transit=_safe_dict(data.get("transit")) if isinstance(data.get("transit"), Mapping) else None,
            queue_revision=str(data.get("queue_revision") or ""),
            queued_next_place_id=data.get("queued_next_place_id"),
            queued_next_place_name=data.get("queued_next_place_name"),
            pending_arrival_prompt=(
                _safe_dict(data.get("pending_arrival_prompt"))
                if isinstance(data.get("pending_arrival_prompt"), Mapping)
                else None
            ),
            live_mood=_safe_dict(data.get("live_mood")) if isinstance(data.get("live_mood"), Mapping) else None,
            custom_mood_note=_safe_str(data.get("custom_mood_note"), "")[:80],
            distance_arc=_safe_dict(data.get("distance_arc")) if isinstance(data.get("distance_arc"), Mapping) else None,
            user_live_context=_safe_dict(data.get("user_live_context")) if isinstance(data.get("user_live_context"), Mapping) else None,
            place_logs=[_safe_dict(item) for item in _safe_list(data.get("place_logs"))],
            recent_messages=[_safe_dict(item) for item in _safe_list(data.get("recent_messages"))],
        )
