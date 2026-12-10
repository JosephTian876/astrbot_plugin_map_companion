"""Shared constants, sentinels and pure normalizers for the map companion domain services."""

from __future__ import annotations

import re
from typing import Any

from ..config_defaults import DEFAULT_STANDALONE_PORT, PHOTO_AUTONOMY_CONFIG_DEFAULTS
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
    "ui_theme": "dawn",
    "companion_dashboard_url": "",
    "user_home_city": "",
    "user_home_lat": 31.2304,
    "user_home_lng": 121.4737,
    "user_home_timezone": "Asia/Shanghai",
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
    "llm_provider_scene_prompt": "",
    "llm_provider_world_gen": "",
    "vision_provider_map_analyze": "",
    "image_backend_preference": "auto",
    "nai_model_override": "",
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
    "tile_cache_max_mb": 512,
    "lite_performance_mode": False,
    "scene_auto_generate": False,
    "scene_auto_generate_cooldown_minutes": 30,
    "scene_auto_generate_daily_limit": 8,
    "auto_generate_scene_art": False,
    **PHOTO_AUTONOMY_CONFIG_DEFAULTS,
    "default_map_style": "3d_buildings",
    "route_line_mode": "arc_3d",
    "map_layer_mode": "vector3d",
    "offline_packs_dir": "",
    "offline_auto_fallback": True,
    "llm_tool_preset": "companion",
    "disabled_llm_tools": [
        "map_add_landmark",
        "map_apply_world_template",
        "map_create_world",
        "map_design_floorplan",
        "map_edit_indoor_layout",
        "map_generate_illustrated_map",
        "map_generate_scene_art",
        "map_manage_place_or_route",
        "map_manage_wishlist",
        "map_plan_itinerary",
    ],
    "enable_mcp_server": False,
    "autonomous_itinerary_enabled": True,
    "enable_online_routing": True,
    "enable_art_vision_review": True,
    "art_vision_review_max_retries": 1,
    "allow_bot_micro_surprises": True,
    "require_approval_for_major_room_edits": True,
    "sync_cottage_house_style": True,
    "allow_group_world_mutations": False,
}

# Canonical registry of all 15 individually toggleable world-architect & spatial-sight LLM tools
MAP_SKILL_TOOLS: tuple[dict[str, str], ...] = (
    {
        "name": "map_look_around",
        "title": "环顾当前地图与室内空间",
        "desc": "像人类一样看见当前房间灯光、摆设、墙地材质、周边地标、天气与可选画面快照",
        "tier": "basic",
    },
    {
        "name": "map_cobuild_room",
        "title": "与用户原子共创室内房间",
        "desc": "非破坏性增量摆放/移动/旋转家具、粉刷墙面地板、调节灯光与房间风格（含审批门控）",
        "tier": "basic",
    },
    {
        "name": "map_check_world",
        "title": "查询周边地标/路线/天气/回忆",
        "desc": "零冗余读取周边 POI、到用户城市距离与时差（仅私聊）、实时天气及此地回忆相册",
        "tier": "basic",
    },
    {
        "name": "map_pin_memory",
        "title": "封存地点回忆或钉上照片",
        "desc": "在当前地点或房间封存回忆胶囊或钉上照片，并同步写入记忆伴侣与实时墙面",
        "tier": "advanced",
    },
    {
        "name": "map_apply_world_template",
        "title": "切换内置世界模板",
        "desc": "一键切换 7 套零成本内置通用世界模板（公寓 / Loft / 江南雅院 / 校园 / 海滨 / 星象塔 / 陆行舰）",
        "tier": "basic",
    },
    {
        "name": "map_edit_indoor_layout",
        "title": "精细改造室内户型",
        "desc": "增量增删楼层与房间、更换 6 种地板材质、摆放/旋转 16 件家具或开启移动基地",
        "tier": "basic",
    },
    {
        "name": "map_design_floorplan",
        "title": "整体构筑建筑平面图",
        "desc": "一次性设计多房间建筑平面图、门窗开合与家具排版（自动防重叠）",
        "tier": "basic",
    },
    {
        "name": "map_add_landmark",
        "title": "新增地标与路网",
        "desc": "在当前真实或架空世界新增一处地标并自动连接通行路线",
        "tier": "basic",
    },
    {
        "name": "map_generate_illustrated_map",
        "title": "AI 精绘室内/手绘底图",
        "desc": "后台生成并永久缓存 AI 精绘室内俯视图或水彩手绘地图底图",
        "tier": "basic",
    },
    {
        "name": "map_create_world",
        "title": "一句话创建全新世界",
        "desc": "按自然语言描述从零构筑全新的真实城市或架空幻想世界（含地标、路网与居所）",
        "tier": "advanced",
    },
    {
        "name": "map_plan_itinerary",
        "title": "规划多站自主行程",
        "desc": "为伙伴编排带出发时间、交通方式与停留时长的多站日程计划，到点自动真实通勤",
        "tier": "advanced",
    },
    {
        "name": "map_move_to_place",
        "title": "发起通勤或步入房间",
        "desc": "发起前往任意地标的真实通勤动画，或自然步入当前居所的指定室内房间",
        "tier": "advanced",
    },
    {
        "name": "map_manage_place_or_route",
        "title": "编辑地标与连接路线",
        "desc": "修改/删除已有地标信息，或创建/调整任意两处地标间的交通路线与耗时",
        "tier": "advanced",
    },
    {
        "name": "map_generate_scene_art",
        "title": "绘制此刻场景插画",
        "desc": "为伙伴当前所在地点、天气与心境即时绘制「此刻场景」插画并收入旅途手账",
        "tier": "advanced",
    },
    {
        "name": "map_manage_wishlist",
        "title": "管理共同愿望清单地标",
        "desc": "仅限私聊：添加想去的地标到共同愿望清单、完成打卡或移出清单，并写入空间记忆桥接",
        "tier": "advanced",
    },
    {
        "name": "map_cocreate_draft",
        "title": "统一地图共创与进阶工坊入口",
        "desc": "5+1 精简默认核心入口：按需拉取专题配方(help)、提交 L1 便利贴/故事线、L2 主题/氛围、L3 小组件/温柔小机关提案、时光机回滚与进阶造景",
        "tier": "basic",
    },
)
MAP_SKILL_TOOL_NAMES: frozenset[str] = frozenset(t["name"] for t in MAP_SKILL_TOOLS)
COMPANION_CORE_TOOL_NAMES: frozenset[str] = frozenset({
    "map_look_around",
    "map_check_world",
    "map_move_to_place",
    "map_cobuild_room",
    "map_pin_memory",
    "map_cocreate_draft",
})
DEFAULT_COMPANION_DISABLED_TOOLS: tuple[str, ...] = tuple(
    sorted(MAP_SKILL_TOOL_NAMES - COMPANION_CORE_TOOL_NAMES)
)
BASIC_SKILL_TOOL_NAMES: frozenset[str] = frozenset(t["name"] for t in MAP_SKILL_TOOLS if t["tier"] == "basic")
CHAT_FIRST_SKILL_TOOL_NAMES: frozenset[str] = frozenset({
    "map_check_world",
    "map_move_to_place",
    "map_pin_memory",
    "map_generate_scene_art",
})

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
    "nai_model_override",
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
