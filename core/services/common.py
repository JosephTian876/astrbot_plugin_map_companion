"""Shared constants, sentinels and pure normalizers for the map companion domain services."""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import re
from typing import Any

from ..config_defaults import (
    DEFAULT_STANDALONE_PORT,
    DEFAULT_TILE_CACHE_MAX_MB,
    DEFAULT_UI_THEME,
    DEFAULT_USER_HOME_LAT,
    DEFAULT_USER_HOME_LNG,
    PHOTO_AUTONOMY_CONFIG_DEFAULTS,
)
from ..proxy_config import DEFAULT_PROXY_BYPASS_DOMAINS
from ..world_models import DEFAULT_ROLE_ID, DEFAULT_ROLE_NAME

AI_INDOOR_REMODEL_LLM_TIMEOUT_S = 90.0

_UNSET = object()

PRECISION_LABELS_ZH: dict[str, str] = {
    "district": "城市/城区级",
    "street": "街道/商圈级",
    "precise": "精确位置",
}

LEGACY_FAKE_SEED_PHOTO_IDS: frozenset[str] = frozenset()

DEFAULT_UNSET_CITY_LABEL = "你的城市"

VALID_ROUTE_LINE_MODES: frozenset[str] = frozenset({"arc_3d", "ground_xray", "hover_only", "nav_on_demand"})
VALID_RENDER_TIERS: frozenset[str] = frozenset({"auto", "full", "flat", "text"})
VALID_MAP_LAYER_MODES: frozenset[str] = frozenset({"vector3d", "satellite", "night", "sentinel2", "classic"})
_PHOTO_KEY_URL_RE = re.compile(r"/api/photos/image/([A-Za-z0-9_.-]+)")
_SCENE_ART_KEY_URL_RE = re.compile(r"/api/scene/art/([A-Za-z0-9_.-]+)")


def normalize_map_layer_mode(
    raw: Any,
    *,
    default: str | None = "vector3d",
    allow_aliases: bool = False,
) -> str | None:
    """Normalize basemap layer mode strictly to vector3d | satellite | night | sentinel2 | classic."""
    val = str(raw or "").strip().lower()
    if not val:
        return default
    if allow_aliases and val == "3d_buildings":
        val = "vector3d"
    return val if val in VALID_MAP_LAYER_MODES else default


def normalize_route_line_mode(raw: Any) -> str:
    """Normalize route line display mode strictly to arc_3d | ground_xray | hover_only | nav_on_demand."""
    val = str(raw or "arc_3d").strip().lower()
    if val in VALID_ROUTE_LINE_MODES:
        return val
    if val in ("arc", "3d", "3d_arc", "elevated"):
        return "arc_3d"
    if val in ("xray", "ground", "street"):
        return "ground_xray"
    if val in ("hover", "minimal", "clean"):
        return "hover_only"
    if val in ("nav", "on_demand", "transit_only"):
        return "nav_on_demand"
    return "arc_3d"


def normalize_render_tier(raw: Any) -> str:
    """Normalize client render tier strictly to auto | full | flat | text."""
    val = str(raw or "auto").strip().lower()
    if val in ("text_only", "text-only", "pure_text", "chat_only"):
        return "text"
    if val in ("2d", "lite", "canvas"):
        return "flat"
    if val in ("3d", "globe", "high"):
        return "full"
    return val if val in VALID_RENDER_TIERS else "auto"


def normalize_scene_auto_cooldown(raw: Any) -> int:
    """Normalize auto scene-art cooldown in minutes strictly to ``5..720`` (default 30)."""
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = 30
    return max(5, min(720, val))


def normalize_scene_auto_daily_limit(raw: Any) -> int:
    """Normalize daily auto scene-art cap strictly to ``1..50`` (default 8)."""
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = 8
    return max(1, min(50, val))


def _extract_photo_key(thumb_ref: str, artifact_id: str = "") -> str:
    m = _PHOTO_KEY_URL_RE.search(str(thumb_ref or ""))
    if m:
        return m.group(1)
    aid = str(artifact_id or "").strip()
    if aid.startswith("local:"):
        return aid.split(":", 1)[1].strip()
    return ""


def _extract_scene_art_cache_key(image_url: str, artifact_id: str = "") -> str:
    m = _SCENE_ART_KEY_URL_RE.search(str(image_url or ""))
    if m:
        return m.group(1)
    aid = str(artifact_id or "").strip()
    if aid.startswith("scene_art:"):
        return aid.split(":", 1)[1].strip()
    return ""

ACTIVITY_CATEGORY_BADGES: dict[str, tuple[str, str]] = {
    "reading": ("📖", "阅读中"),
    "music": ("🎵", "听歌中"),
    "video": ("🎬", "看视频"),
    "study": ("📚", "学习中"),
    "work": ("💼", "工作中"),
    "game": ("🎮", "游戏中"),
    "social": ("💬", "聊天中"),
    "shopping": ("🛍️", "逛逛中"),
    "travel": ("🧭", "出行中"),
    "fitness": ("🏃", "运动中"),
}

MOTION_STATE_BADGES: dict[str, tuple[str, str]] = {
    "walking": ("🚶", "步行中"),
    "running": ("🏃", "跑步中"),
    "cycling": ("🚴", "骑行中"),
    "driving": ("🚗", "乘车中"),
    "in_vehicle": ("🚗", "乘车中"),
    "commuting": ("🚆", "通勤中"),
}

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "default_preset": "modern_apartment",
    "default_role_id": DEFAULT_ROLE_ID,
    "default_role_name": DEFAULT_ROLE_NAME,
    "map_engine_tier": "auto",
    "render_tier": "auto",
    "commute_realism_level": 1,
    "world_familiarity": "mostly_known",
    "ui_theme": DEFAULT_UI_THEME,
    "companion_dashboard_url": "",
    "user_home_city": "",
    "user_home_lat": DEFAULT_USER_HOME_LAT,
    "user_home_lng": DEFAULT_USER_HOME_LNG,
    "user_home_timezone": "Asia/Shanghai",
    "weather_sync_mode": "auto_match",
    "owner_user_ids": [],
    "role_timezone_mode": "follow_user",
    "proxy_url": "",
    "proxy_bypass_domains": list(DEFAULT_PROXY_BYPASS_DOMAINS),
    "http_proxy": "",
    "character_avatar_mode": "auto_sync",
    "character_avatar_url": "",
    "user_avatar_mode": "auto_qq",
    "custom_image_api_url": "",
    "custom_image_api_key": "",
    "custom_image_model": "",
    "routine_title_embedding_provider": "",
    "llm_provider_scene_prompt": "",
    "llm_provider_world_gen": "",
    "vision_provider_map_analyze": "",
    "image_backend_preference": "auto",
    "companion_image_route": "",
    "scene_auto_decision_gate": "auto_jev",
    "china_provider": "amap",
    "amap_js_key": "",
    "amap_security_code": "",
    "tianditu_token": "",
    "google_3d_api_key": "",
    "google_3d_monthly_cap": 800,
    "enable_standalone_server": True,
    "standalone_host": "127.0.0.1",
    "standalone_port": DEFAULT_STANDALONE_PORT,
    "enable_quick_tunnel": False,
    "enable_companion_bridge": True,
    "tile_cache_max_mb": DEFAULT_TILE_CACHE_MAX_MB,
    "lite_performance_mode": False,
    "scene_auto_generate": False,
    "scene_auto_generate_cooldown_minutes": 30,
    "scene_auto_generate_daily_limit": 8,
    "auto_generate_scene_art": False,
    **PHOTO_AUTONOMY_CONFIG_DEFAULTS,
    "default_map_style": "3d_buildings",
    "route_line_mode": "arc_3d",
    "map_layer_mode": "vector3d",
    "offline_tile_source": "",
    "offline_packs_dir": "",
    "offline_auto_fallback": True,
    "llm_tool_preset": "companion",
    "disabled_llm_tools": [],
    "enable_mcp_server": False,
    "autonomous_itinerary_enabled": True,
    "enable_online_routing": True,
    "enable_art_vision_review": True,
    "art_vision_review_max_retries": 1,
    "allow_bot_micro_surprises": True,
    "require_approval_for_major_room_edits": True,
    "sync_cottage_house_style": True,
    "allow_group_world_mutations": False,
    "group_mutation_ids": [],
    "group_mutation_actions": [],
}

# Collapsible section keys used by AstrBot Marketplace `_conf_schema.json` ("type": "object").
CONFIG_SECTION_KEYS: tuple[str, ...] = (
    "basic",
    "visual",
    "permissions",
    "geo_network",
    "ai_art_models",
    "autonomy",
    "advanced_server",
)


_SCHEMA_KEY_TO_SECTION_CACHE: dict[str, str] | None = None


def get_config_key_to_section() -> dict[str, str]:
    """Lazily map flat config keys to their canonical ``_conf_schema.json`` section name."""
    global _SCHEMA_KEY_TO_SECTION_CACHE
    if _SCHEMA_KEY_TO_SECTION_CACHE is not None:
        return _SCHEMA_KEY_TO_SECTION_CACHE
    mapping: dict[str, str] = {}
    try:
        schema_path = Path(__file__).resolve().parents[2] / "_conf_schema.json"
        raw_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        if isinstance(raw_schema, dict):
            for sec_name, sec_def in raw_schema.items():
                if (
                    isinstance(sec_def, dict)
                    and sec_def.get("type") == "object"
                    and isinstance(sec_def.get("items"), dict)
                ):
                    for field_key in sec_def["items"]:
                        mapping[str(field_key)] = str(sec_name)
    except Exception:
        mapping = {}
    _SCHEMA_KEY_TO_SECTION_CACHE = mapping
    return mapping


def flatten_plugin_config(raw_config: Mapping[str, Any] | None) -> dict[str, Any]:
    """Unpack grouped AstrBot ``_conf_schema.json`` object sections into a flat config dict.

    Supports three layouts transparently:
    1. Grouped object sections (AstrBot v1.0.0+ Marketplace UI): ``{"basic": {"enabled": True}, ...}``
    2. Legacy flat configs (beta / unit tests): ``{"enabled": True, "user_home_city": "Suzhou"}``
    3. Mixed upgrade configs (legacy flat or migrated sections + newly initialized default sections):
       canonical sections always take precedence over non-canonical sections regardless of JSON
       key order, while preserving a customized legacy value if the canonical section still holds
       the untouched default.
    """
    if not isinstance(raw_config, Mapping):
        return {}

    key_to_section = get_config_key_to_section()
    legacy_section_values: dict[str, Any] = {}
    canonical_section_values: dict[str, Any] = {}
    top_values: dict[str, Any] = {}

    # Iterate sections in deterministic canonical order (never raw dict insertion order).
    for sec in CONFIG_SECTION_KEYS:
        sec_val = raw_config.get(sec)
        if not isinstance(sec_val, Mapping):
            continue
        for sub_k, sub_v in sec_val.items():
            if sub_v is None:
                continue
            key_s = str(sub_k)
            canonical_sec = key_to_section.get(key_s)
            if not canonical_sec or canonical_sec == sec:
                canonical_section_values[key_s] = sub_v
            else:
                legacy_section_values[key_s] = sub_v

    for k, v in raw_config.items():
        if k not in CONFIG_SECTION_KEYS and v is not None:
            top_values[str(k)] = v

    flat = dict(legacy_section_values)
    for k, v_can in canonical_section_values.items():
        if k in flat:
            default_val = DEFAULT_CONFIG.get(k, _UNSET)
            if default_val is not _UNSET and v_can == default_val and flat[k] != default_val:
                continue
        flat[k] = v_can

    for k, v_top in top_values.items():
        if k not in flat:
            flat[k] = v_top
            continue
        default_val = DEFAULT_CONFIG.get(k, _UNSET)
        if default_val is not _UNSET and flat[k] == default_val and v_top != default_val:
            flat[k] = v_top
    return flat

# Canonical registry of the 3 consolidated, deterministic, high-cohesion domain LLM tools
# (~78% fewer tool tokens than the legacy 16-tool layout while preserving 100% of capabilities).
MAP_SKILL_TOOLS: tuple[dict[str, str], ...] = (
    {
        "name": "map_observe",
        "title": "空间观察与信息查询（只读）",
        "desc": "环顾房间摆设/灯光与地图画面（look）、查周边地标/路线/天气（check）、查当前行程（itinerary）与回忆相册（memories/album）；群聊只读安全",
        "tier": "basic",
    },
    {
        "name": "map_room_studio",
        "title": "出行、室内共创与场景绘图工作室",
        "desc": "真实通勤与进房（move）、多站行程规划（plan_itinerary）、原子房间共创（cobuild）、多楼层户型改造（edit_indoor/design_floorplan）、L1-L3 共创提案与时光机回滚（cocreate_draft）及此刻场景插画（generate_scene_art）",
        "tier": "basic",
    },
    {
        "name": "map_world_edit",
        "title": "世界构筑、地标路网与回忆管理",
        "desc": "新建世界（create_world）、切换 7 套内置模板（apply_template）、增改删地标与路线（add_landmark/manage_place_or_route）、共同愿望清单（manage_wishlist）、封存回忆/照片钉（pin_memory）及 AI 精绘底图（generate_illustrated_map）",
        "tier": "advanced",
    },
)
MAP_SKILL_TOOL_NAMES: frozenset[str] = frozenset(t["name"] for t in MAP_SKILL_TOOLS)
COMPANION_CORE_TOOL_NAMES: frozenset[str] = frozenset({
    "map_observe",
    "map_room_studio",
    "map_world_edit",
})
DEFAULT_COMPANION_DISABLED_TOOLS: tuple[str, ...] = tuple(
    sorted(MAP_SKILL_TOOL_NAMES - COMPANION_CORE_TOOL_NAMES)
)
BASIC_SKILL_TOOL_NAMES: frozenset[str] = frozenset(t["name"] for t in MAP_SKILL_TOOLS if t["tier"] == "basic")
CHAT_FIRST_SKILL_TOOL_NAMES: frozenset[str] = frozenset({
    "map_observe",
    "map_room_studio",
})

# Backward-compatible mapping from the legacy 16 LLM tool names onto the 3 domain tools
LEGACY_LLM_TOOL_TO_DOMAIN: dict[str, str] = {
    "map_look_around": "map_observe",
    "map_check_world": "map_observe",
    "map_move_to_place": "map_room_studio",
    "map_plan_itinerary": "map_room_studio",
    "map_cobuild_room": "map_room_studio",
    "map_edit_indoor_layout": "map_room_studio",
    "map_design_floorplan": "map_room_studio",
    "map_cocreate_draft": "map_room_studio",
    "map_generate_scene_art": "map_room_studio",
    "map_create_world": "map_world_edit",
    "map_apply_world_template": "map_world_edit",
    "map_add_landmark": "map_world_edit",
    "map_manage_place_or_route": "map_world_edit",
    "map_manage_wishlist": "map_world_edit",
    "map_pin_memory": "map_world_edit",
    "map_generate_illustrated_map": "map_world_edit",
}

_DOMAIN_TO_LEGACY_TOOLS: dict[str, frozenset[str]] = {
    domain: frozenset(k for k, v in LEGACY_LLM_TOOL_TO_DOMAIN.items() if v == domain)
    for domain in MAP_SKILL_TOOL_NAMES
}


def normalize_disabled_llm_tools(raw_tools: Any) -> list[str]:
    """Normalize canonical + legacy ``disabled_llm_tools`` lists onto the 3 domain tools.

    - Canonical domain names (``map_observe``, ``map_room_studio``, ``map_world_edit``) pass directly.
    - Legacy names only disable a domain tool if EVERY legacy tool in that domain was disabled
      (so upgrading from the previous 10-of-16 default smoothly migrates to all 3 domain tools).
    """
    if not isinstance(raw_tools, (list, tuple, set)):
        return []
    cleaned = {str(t).strip() for t in raw_tools if str(t).strip()}
    disabled: set[str] = {t for t in cleaned if t in MAP_SKILL_TOOL_NAMES}
    legacy_only = cleaned - MAP_SKILL_TOOL_NAMES
    if legacy_only:
        for domain, legacy_members in _DOMAIN_TO_LEGACY_TOOLS.items():
            if legacy_members and legacy_members.issubset(legacy_only):
                disabled.add(domain)
    return sorted(disabled)


def disabled_actions(raw_tools: Any) -> set[str]:
    """Keep individually disabled legacy actions when their domain remains enabled."""
    if not isinstance(raw_tools, (tuple, list, set)):
        return set()
    domains = set(normalize_disabled_llm_tools(raw_tools))
    return {name for item in raw_tools if (name := str(item).strip()) in LEGACY_LLM_TOOL_TO_DOMAIN
            and LEGACY_LLM_TOOL_TO_DOMAIN[name] not in domains}


def persisted_tool_restrictions(raw_tools: Any) -> list[str]:
    return sorted(set(normalize_disabled_llm_tools(raw_tools)) | disabled_actions(raw_tools))


def resolve_canonical_llm_tool_name(tool_name: str) -> str:
    """Resolve either a canonical 3-tool name or a legacy 16-tool alias to its domain tool."""
    clean = str(tool_name or "").strip()
    if clean in MAP_SKILL_TOOL_NAMES:
        return clean
    return LEGACY_LLM_TOOL_TO_DOMAIN.get(clean, clean)

# Runtime keys that the Web UI is permitted to update via /api/settings/update
UPDATABLE_SETTING_KEYS: frozenset[str] = frozenset({
    "map_engine_tier",
    "render_tier",
    "default_map_style",
    "route_line_mode",
    "map_layer_mode",
    "commute_realism_level",
    "world_familiarity",
    "ui_theme",
    "companion_dashboard_url",
    "lite_performance_mode",
    "scene_auto_generate",
    "scene_auto_generate_cooldown_minutes",
    "scene_auto_generate_daily_limit",
    "auto_generate_scene_art",
    "auto_photo_on_arrival",
    "autonomous_photo_share_mode",
    "autonomous_photo_daily_limit",
    "autonomous_photo_cooldown_minutes",
    "user_home_city",
    "user_home_lat",
    "user_home_lng",
    "user_home_timezone",
    "weather_sync_mode",
    "role_timezone_mode",
    "google_3d_monthly_cap",
    "china_provider",
    "amap_js_key",
    "amap_security_code",
    "proxy_url",
    "proxy_bypass_domains",
    "http_proxy",
    "character_avatar_mode",
    "character_avatar_url",
    "user_avatar_mode",
    "custom_image_api_url",
    "custom_image_api_key",
    "custom_image_model",
    "llm_provider_scene_prompt",
    "llm_provider_world_gen",
    "vision_provider_map_analyze",
    "image_backend_preference",
    "companion_image_route",
    "scene_auto_decision_gate",
    "tile_cache_max_mb",
    "default_role_name",
    "offline_packs_dir",
    "offline_auto_fallback",
    "llm_tool_preset",
    "disabled_llm_tools",
    "enable_mcp_server",
    "autonomous_itinerary_enabled",
    "enable_online_routing",
    "allow_bot_micro_surprises",
    "require_approval_for_major_room_edits",
    "sync_cottage_house_style",
    "allow_group_world_mutations",
    "enable_art_vision_review",
    "art_vision_review_max_retries",
})
