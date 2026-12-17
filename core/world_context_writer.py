"""Unified Human-Like Ambient Spatial Context Writer.

Pure ``core/`` module (ZERO AstrBot hard imports):
- Single pure serializer producing rich, natural, human-like ``world_live_context``
  strictly bounded to ``<= 140`` tokens (KV-cache safe: static guidance hoisted,
  compact dynamic state serialized cleanly).
- Enforces STRICT ``scope_kind == "group"`` privacy stripping: NEVER exposes
  ``co_present``, user GPS/city/distance/timezone-delta/weather, or ``private_pair``
  pins/memories in group chats!
- Feeds BOTH:
  1. ``bridges/companion_bridge.py`` (``get_live_location`` ``prompt_context`` &
     ``get_scene_visual_brief``) when ``private_companion`` is active.
  2. Standalone ``@filter.on_llm_request`` hook in ``main.py`` (auto-skipped
     whenever ``private_companion`` bridge is active -> zero double-injection!).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

from .fog_of_war import visible_by_distance
from .indoor_3d_schema import (
    DEFAULT_RENDER_MODE,
    FURNITURE_CATALOG_V280,
    normalize_furniture_type,
    normalize_house_style,
    normalize_lighting,
    normalize_render_mode,
)
from .world_models import IndoorSpace, PlaceNode, RoomSpec, SceneSnapshot

MAX_WORLD_CONTEXT_TOKENS = 135
MAX_VISUAL_BRIEF_CHARS = 80
MAX_PAST_VISIT_HINT_CHARS = 28

LIGHTING_MOOD_ZH: dict[str, str] = {
    "auto": "自然光影",
    "morning": "晨光微透",
    "sunny": "明朗日光",
    "golden": "黄昏暖金光",
    "cozy_lamp": "暖黄台灯",
    "night_warm": "夜色暖灯",
    "moonlight": "月光静谧",
    "rainy_soft": "雨天柔光",
}

SOLAR_LIGHT_ZH: dict[str, str] = {
    "dawn": "清晨微光",
    "morning": "上午自然光",
    "afternoon": "午后柔光",
    "dusk": "黄昏暖金暮色",
    "blue_hour": "蓝调暖街灯",
    "night": "静谧夜色暖灯",
}

_NIGHT_SOLAR_PHASES: frozenset[str] = frozenset({"night", "blue_hour"})
_CLEAR_DAY_CONDITIONS: frozenset[str] = frozenset({"晴", "晴朗", "大晴", "晴天"})


def format_weather_condition_for_solar_phase(condition: str, solar_phase: str) -> str:
    """Qualify clear-sky meteorological labels as ``晴夜`` during night / blue_hour."""
    cond = str(condition or "晴朗").strip() or "晴朗"
    phase = str(solar_phase or "").strip().lower()
    if phase in _NIGHT_SOLAR_PHASES and cond in _CLEAR_DAY_CONDITIONS:
        return "晴夜"
    return cond


def estimate_context_tokens(obj: Any) -> int:
    """Fast conservative CJK/ASCII token estimator for KV-cache budget enforcement."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return cjk + math.ceil(other / 3.5)


def truncate_chars(text: str, max_chars: int) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip() + "…"


def describe_room_compact(
    space: IndoorSpace | None,
    room: RoomSpec | None,
    *,
    solar_phase: str = "afternoon",
) -> dict[str, Any] | None:
    """Summarize active 2D/3D/voxel room into compact human-like sight cues."""
    if space is None and room is None:
        return None
    lighting = normalize_lighting(
        (room.lighting if room is not None and room.lighting else None)
        or (space.lighting if space is not None else None)
    )
    preset = str(lighting.get("ambient_preset") or "auto")
    lamps_on = bool(lighting.get("lamps_on", True))
    curtain_open = bool(lighting.get("curtain_open", True))

    if preset == "auto":
        mood_zh = SOLAR_LIGHT_ZH.get(solar_phase, "柔和光影")
        if solar_phase in ("night", "blue_hour", "dusk") and lamps_on:
            mood_zh = "夜色暖灯" if solar_phase == "night" else "暮色暖灯"
    else:
        mood_zh = LIGHTING_MOOD_ZH.get(preset, "柔和暖光")
    if not lamps_on and solar_phase in ("night", "blue_hour"):
        mood_zh = "未开灯·月光静谧"
    elif not curtain_open:
        mood_zh = f"{mood_zh}·拉着窗帘"

    sig_items: list[str] = []
    if room is not None and room.furniture:
        for it in room.furniture[:16]:
            if not isinstance(it, Mapping):
                continue
            ftype = normalize_furniture_type(it.get("type"))
            lbl = str(it.get("label") or FURNITURE_CATALOG_V280[ftype]["zh"]).strip()
            if lbl and lbl not in sig_items:
                sig_items.append(lbl[:12])
            if len(sig_items) >= 4:
                break

    out: dict[str, Any] = {
        "name": truncate_chars(room.name if room is not None else (space.name if space is not None else "室内"), 18),
        "mode": normalize_render_mode(getattr(space, "render_mode", DEFAULT_RENDER_MODE)) if space is not None else DEFAULT_RENDER_MODE,
        "light": truncate_chars(mood_zh, 14),
    }
    hs = normalize_house_style(getattr(space, "house_style", "")) if space is not None else ""
    if hs:
        out["style"] = hs
    if sig_items:
        out["items"] = sig_items
    return out


def format_room_atmosphere(
    space: IndoorSpace | None,
    room: RoomSpec | None,
    *,
    solar_phase: str = "afternoon",
) -> str:
    """Format a compact single-string room atmosphere cue (e.g. ``暖光客厅·夜色暖灯·窗边沙发``)."""
    info = describe_room_compact(space, room, solar_phase=solar_phase)
    if info is None:
        return ""
    parts: list[str] = []
    name = str(info.get("name") or "").strip()
    light = str(info.get("light") or "").strip()
    items = [str(x).strip() for x in (info.get("items") or []) if str(x).strip()][:2]
    if name:
        parts.append(name)
    if light:
        parts.append(light)
    if items:
        parts.append("/".join(items))
    return truncate_chars("·".join(parts), 34)


def build_world_live_context(
    *,
    snap: SceneSnapshot,
    place: PlaceNode,
    local_time_label: str,
    indoor_space: IndoorSpace | None = None,
    active_room: RoomSpec | None = None,
    nearby_places: list[PlaceNode] | None = None,
    recent_room_change: str = "",
    recent_slice: str = "",
    transit_out: Mapping[str, Any] | None = None,
    world_familiarity: str = "mostly_known",
    scope_kind: str = "private",
    timezone_mode: str = "",
    past_visit: str = "",
    world_canon: Mapping[str, Any] | None = None,
    user_home: Mapping[str, Any] | None = None,
    max_tokens: int = MAX_WORLD_CONTEXT_TOKENS,
) -> dict[str, Any]:
    """Serialize compact ``world_live_context`` (<= 135 tokens) with strict group privacy."""
    is_group = str(scope_kind or "private").strip().lower() == "group"
    w_cond = format_weather_condition_for_solar_phase(
        str((snap.weather or {}).get("condition") or "晴朗"),
        snap.solar_phase,
    )
    w_temp = int(round(float((snap.weather or {}).get("temperature_c", 16.0))))
    weather_short = f"{w_cond} {w_temp}°C"

    scenery_src = (
        str(snap.status_line or "")
        if transit_out is not None
        else str(place.visual_brief or place.summary or snap.status_line or "")
    )
    scenery_short = truncate_chars(scenery_src, 30) if scenery_src.strip() else ""

    ctx: dict[str, Any] = {
        "place": truncate_chars(snap.place_name, 20),
        "city": truncate_chars(snap.city, 14),
        "local_time": local_time_label,
        "weather": weather_short,
        "status": snap.status,
        "activity": truncate_chars(snap.activity, 24),
        "familiarity": snap.familiarity_label,
    }
    clean_tz_mode = str(timezone_mode or "").strip().lower()
    if clean_tz_mode in ("follow_user", "role_city"):
        ctx["timezone_mode"] = clean_tz_mode

    if transit_out is not None:
        t_dict: dict[str, Any] = {
            "mode": transit_out.get("mode", "walk"),
            "mode_label": transit_out.get("mode_label", "步行"),
            "from_place_name": truncate_chars(str(transit_out.get("from_place_name") or ""), 14),
            "to_place_name": truncate_chars(str(transit_out.get("to_place_name") or ""), 14),
            "eta_minutes": transit_out.get("eta_minutes", 1),
            "progress_pct": transit_out.get("progress_pct", 0),
            "phase_label": truncate_chars(str(transit_out.get("phase_label") or "行进中"), 10),
        }
        if transit_out.get("is_multi_day"):
            jp_lbl = str(transit_out.get("journey_progress_label") or "").strip()
            if not jp_lbl:
                cur_d = int(transit_out.get("current_day", 1) or 1)
                tot_d = int(transit_out.get("total_days", 1) or 1)
                jp_lbl = f"第{cur_d}/{tot_d}天"
            t_dict["journey_label"] = truncate_chars(jp_lbl, 16)
        ctx["transit"] = t_dict
    else:
        room_atmo = format_room_atmosphere(indoor_space, active_room, solar_phase=snap.solar_phase)
        if active_room is not None and active_room.name:
            ctx["room"] = truncate_chars(active_room.name, 18)
        elif snap.room_name:
            ctx["room"] = truncate_chars(snap.room_name, 18)
        if room_atmo:
            ctx["room_atmosphere"] = room_atmo

    if recent_room_change and str(recent_room_change).strip():
        ctx["recent_room_change"] = truncate_chars(recent_room_change, 28)
    if scenery_short:
        ctx["scenery"] = scenery_short
    if recent_slice and str(recent_slice).strip():
        ctx["recent_slice"] = truncate_chars(recent_slice, 26)

    if nearby_places and transit_out is None:
        near_names = [
            truncate_chars(p.name, 12)
            for p in visible_by_distance(
                nearby_places, place, world_mode=snap.world_mode, familiarity=world_familiarity,
                discovered_place_ids=snap.discovered_place_ids, public=is_group,
            )
            if p.place_id != place.place_id and p.name
        ][:3]
        if near_names:
            ctx["nearby"] = near_names

    if world_familiarity == "fog_explore":
        ctx["anti_spoiler"] = "严防剧透未抵达地点"

    # Declared WorldCanon pets ONLY (0 extra tokens when no pets are explicitly owned!)
    declared_pets: list[Mapping[str, Any]] = []
    if indoor_space is not None and getattr(indoor_space, "pets", None):
        declared_pets.extend(p for p in indoor_space.pets if isinstance(p, Mapping))
    if isinstance(world_canon, Mapping):
        canon_pets = world_canon.get("pets") or world_canon.get("household_pets") or []
        if isinstance(canon_pets, list):
            seen_ids = {str(p.get("id") or "") for p in declared_pets if p.get("id")}
            for p in canon_pets:
                if isinstance(p, Mapping):
                    pid = str(p.get("id") or "")
                    if not pid or pid not in seen_ids:
                        declared_pets.append(p)
    if declared_pets:
        pet_labels: list[str] = []
        for p in declared_pets[:3]:
            sp = str(p.get("species") or "pet").strip()
            nm = str(p.get("name") or "").strip()
            pet_labels.append(truncate_chars(f"{nm}({sp})" if nm else sp, 14))
        if pet_labels:
            ctx["pets"] = pet_labels

    # PRIVATE SCOPE ONLY — 100% stripped when scope_kind == "group"!
    if not is_group:
        ctx["co_present"] = bool(snap.co_present)
        if isinstance(snap.distance_arc, Mapping):
            dist_km = snap.distance_arc.get("distance_km")
            tz_diff = snap.distance_arc.get("timezone_diff_hours")
            u_city = str(snap.distance_arc.get("user_city") or "").strip()
            if u_city and u_city != "你的城市":
                ctx["user_city"] = truncate_chars(u_city, 12)
            if isinstance(dist_km, (int, float)):
                ctx["distance_km"] = round(float(dist_km), 1)
            if isinstance(tz_diff, (int, float)) and abs(float(tz_diff)) >= 0.5:
                ctx["tz_diff_h"] = round(float(tz_diff), 1)
            arc_uw = snap.distance_arc.get("user_weather")
            if isinstance(arc_uw, Mapping) and arc_uw.get("condition"):
                uw_cond = str(arc_uw.get("condition") or "").strip()
                uw_temp = arc_uw.get("temperature_c")
                if uw_cond and isinstance(uw_temp, (int, float)):
                    ctx["user_weather"] = truncate_chars(f"{uw_cond} {int(round(float(uw_temp)))}°C", 16)
        ulc = snap.user_live_context if isinstance(snap.user_live_context, Mapping) else None
        if ulc:
            u_weather = str(ulc.get("weather_summary") or ulc.get("weather") or "").strip()
            if u_weather and "user_weather" not in ctx:
                ctx["user_weather"] = truncate_chars(u_weather, 16)
            if "user_city" not in ctx:
                loc_city = str((ulc.get("location") or {}).get("city") or ulc.get("city") or "").strip()
                if loc_city and loc_city != "你的城市":
                    ctx["user_city"] = truncate_chars(loc_city, 12)
        # Travel-away separation: 0 extra tokens when at_home; compact +2 fields only when traveling_away!
        stay_source = user_home if isinstance(user_home, Mapping) else {}
        if not stay_source and isinstance(ulc, Mapping):
            stay_source = ulc.get("location") if isinstance(ulc.get("location"), Mapping) else {}
        stay_mode = str(stay_source.get("stay_mode") or "").strip().lower()
        if stay_mode == "traveling_away":
            hb = stay_source.get("home_base") if isinstance(stay_source.get("home_base"), Mapping) else {}
            hb_city = str(hb.get("city") or stay_source.get("home_city") or "").strip()
            if hb_city and hb_city != "你的城市":
                ctx["user_home_city"] = truncate_chars(hb_city, 12)
            ctx["user_stay_mode"] = "traveling_away"
        if past_visit and str(past_visit).strip():
            ctx["past_visit"] = truncate_chars(past_visit, MAX_PAST_VISIT_HINT_CHARS)

    return compact_world_context(ctx, max_tokens=max_tokens)


def compact_world_context(raw: Mapping[str, Any], *, max_tokens: int = MAX_WORLD_CONTEXT_TOKENS) -> dict[str, Any]:
    """Deterministically trim optional low-priority keys so output stays <= ``max_tokens``."""
    out = dict(raw)
    if estimate_context_tokens(out) <= max_tokens:
        return out

    # Step 1: Trim verbose strings
    for key, lim in (
        ("recent_slice", 16),
        ("scenery", 18),
        ("recent_room_change", 22),
        ("room_atmosphere", 24),
        ("activity", 16),
    ):
        if key in out and isinstance(out[key], str) and len(out[key]) > lim:
            out[key] = truncate_chars(out[key], lim)
            if estimate_context_tokens(out) <= max_tokens:
                return out

    if isinstance(out.get("nearby"), list) and len(out["nearby"]) > 2:
        out["nearby"] = out["nearby"][:2]
        if estimate_context_tokens(out) <= max_tokens:
            return out

    # Step 2: Drop lowest-priority optional fields in fixed order (preserve core spatial & private recall fields)
    drop_order = (
        "recent_slice",
        "scenery",
        "nearby",
        "familiarity",
        "user_weather",
        "tz_diff_h",
        "user_city",
        "room",
    )
    for k in drop_order:
        if k in out:
            out.pop(k, None)
            if estimate_context_tokens(out) <= max_tokens:
                return out
    return out


def build_scene_visual_brief_text(
    *,
    snap: SceneSnapshot,
    place: PlaceNode,
    indoor_space: IndoorSpace | None = None,
    active_room: RoomSpec | None = None,
    max_chars: int = MAX_VISUAL_BRIEF_CHARS,
) -> str:
    """Build a crisp <= 80-char visual brief incorporating 3D room furniture & lighting."""
    w_cond = format_weather_condition_for_solar_phase(
        str((snap.weather or {}).get("condition") or "晴朗"),
        snap.solar_phase,
    )
    solar_zh = SOLAR_LIGHT_ZH.get(snap.solar_phase, "柔和光线")
    room_info = (
        describe_room_compact(indoor_space, active_room, solar_phase=snap.solar_phase)
        if snap.indoor_or_outdoor == "indoor" and snap.status != "commuting"
        else None
    )
    if room_info is not None:
        items_str = "、".join(room_info.get("items") or [])
        item_seg = f"有{items_str}" if items_str else ""
        parts = [f"{snap.place_name}{room_info['name']}", item_seg, room_info["light"], w_cond]
        combined = "，".join(p for p in parts if p)
    else:
        base_brief = place.visual_brief or f"{snap.city}{snap.place_name}，{snap.indoor_or_outdoor}场景"
        combined = f"{base_brief}，{solar_zh}，{w_cond}"
    return truncate_chars(combined, max_chars)


STANDALONE_SPATIAL_GUIDANCE = (
    "【空间在场】系统随消息附带实时世界与房间环境，请自然感知光线、摆设与变化，严禁复述坐标/ID；"
    "查询周边/天气/行程/回忆用 map_observe，出行/房间共创/生图用 map_room_studio，建世界/地标/愿望单/封存回忆用 map_world_edit。"
)


def format_standalone_live_block(world_live_context: Mapping[str, Any]) -> str:
    """Format ONLY the dynamic live JSON block (for trailing ``extra_user_content_parts`` — KV-cache safe!)."""
    compact_json = json.dumps(dict(world_live_context), ensure_ascii=False, separators=(",", ":"))
    return f"<map_world_live_context>\n{compact_json}\n</map_world_live_context>"


def format_standalone_llm_context(world_live_context: Mapping[str, Any]) -> str:
    """Format a combined standalone prompt block (legacy fallback when ``extra_user_content_parts`` unavailable)."""
    compact_json = json.dumps(dict(world_live_context), ensure_ascii=False, separators=(",", ":"))
    return f"<map_world_live_context>\n{STANDALONE_SPATIAL_GUIDANCE}\n{compact_json}\n</map_world_live_context>"
