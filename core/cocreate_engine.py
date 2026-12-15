"""Unified Shared Scene Graph Co-Creation Engine (L1 / L2 / L3 + Ledger + Proposals + Progressive Guides).

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.

Capabilities:
- L1 Content Co-Creation: dual-author sticky notes wall, co-authored journey story routes,
  5-minute active co-build session state & unified room/world ledger.
- L2 Visual Co-Creation: safe declarative ``ThemeOverlay`` with automatic WCAG AA >= 4.5:1
  calibrator, storybook atmosphere particles & soundscape mixer, ``MCBP2:`` blueprint codec.
- L3 Playful Extensions: A2UI whitelisted declarative safe widgets & deterministic Trigger-Action
  gentle automation rules (anti-loop, >=30m cooldown, <=12 rules/world).
- Shared-State Concurrency & Time-Machine: ``base_rev`` optimistic lock, zero-DB-write proposal
  preview & discard, atomic approval commit, and 1-click lossless revision rollback.
- Progressive Topic Guides: single source of truth backing ``map_room_studio(action="cocreate_draft", sub_action="help")``
  and WebUI skill guide with ZERO KV-Cache prefix pollution.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from . import diagnostics
from .cocreate_themes import (
    ALLOWED_PARTICLE_KINDS,
    ALLOWED_SOUNDSCAPE_TRACKS,
    ALLOWED_THEME_TOKENS,
    decode_mcbp2_blueprint,
    encode_mcbp2_blueprint,
    normalize_atmosphere_config,
    sanitize_plain_text,
    soften_theme_overlay,
    validate_and_calibrate_theme_overlay,
)
from .cocreate_widgets_rules import (
    ALLOWED_ACTIONS,
    ALLOWED_TRIGGERS,
    MAX_RULES_PER_WORLD,
    MAX_WIDGETS_PER_WORLD,
    MIN_RULE_COOLDOWN_MINUTES,
    WIDGET_CATALOG,
    evaluate_rules,
    validate_rule_spec,
    validate_widget_spec,
)
from .world_models import new_id, utc_now_iso

MAX_STICKY_NOTES_PER_WORLD = 24
MAX_STORY_ROUTES_PER_WORLD = 8
MAX_LEDGER_REVISIONS_PER_WORLD = 40

_COCREATE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cocreate_state (
    world_id TEXT PRIMARY KEY,
    rev INTEGER NOT NULL DEFAULT 1,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cocreate_proposals (
    owner_key TEXT NOT NULL DEFAULT '',
    proposal_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    base_rev INTEGER NOT NULL,
    actor TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    narration TEXT NOT NULL DEFAULT '',
    patch_json TEXT NOT NULL,
    preview_state_json TEXT NOT NULL,
    wcag_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_cocreate_proposals_world_status
    ON cocreate_proposals(world_id, status);

CREATE TABLE IF NOT EXISTS cocreate_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    world_id TEXT NOT NULL,
    rev INTEGER NOT NULL,
    prev_rev INTEGER NOT NULL,
    actor TEXT NOT NULL,
    domain TEXT NOT NULL,
    summary TEXT NOT NULL,
    before_state_json TEXT NOT NULL,
    after_state_json TEXT NOT NULL,
    patch_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cocreate_ledger_world_rev
    ON cocreate_ledger(world_id, rev);
"""

# Single-source progressive topic guides (each strictly compact <450 tokens; returned on demand!)
TOPIC_GUIDES: dict[str, str] = {
    "overview": (
        "【陪伴地图 3 域工具与共创速查】3 个高内聚域工具覆盖全部能力："
        "1) map_observe(action='look|check|itinerary|memories|album') 只读感知与查询（群聊安全）；"
        "2) map_room_studio(action='move|plan_itinerary|cobuild|edit_indoor|design_floorplan|cocreate_draft|generate_scene_art') 出行、室内共创、L1-L3 共创提案与生图；"
        "3) map_world_edit(action='create_world|apply_template|add_landmark|manage_place_or_route|manage_wishlist|pin_memory|generate_illustrated_map') 世界构筑、地标路网与回忆封存。"
        "调 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"help\",\"topic\":\"theme|atmosphere|widget|rule|sticky|story|floorplan|world|itinerary|art|wishlist\"}') 可按需拉取精准参数配方。"
    ),
    "theme": (
        "【L2 主题配色与氛围配方】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"theme\",\"patch_json\":...}')："
        "支持 base_theme(dawn|courtyard|dusk|night|walnut|contrast)、name、paper_grain(0~1) 与白名单 --mc-* 颜色令牌"
        "（--mc-canvas/--mc-surface/--mc-text/--mc-accent/--mc-accent-solid/--mc-map-ocean/--mc-window-glow 等）。"
        "系统自动校验并校准 WCAG AA >= 4.5:1，严禁 CSS url()/script；默认生成试穿提案卡供用户预览采纳。"
        "示例：{\"name\":\"梅雨青瓷\",\"base_theme\":\"courtyard\",\"tokens\":{\"--mc-canvas\":\"#eef3f4\",\"--mc-accent\":\"#c86d3b\",\"--mc-window-glow\":\"#ffbe6b\"}}"
    ),
    "atmosphere": (
        "【L2 绘本粒子与白噪音混音】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"atmosphere\",\"patch_json\":...}')："
        "particles 可选 none|sakura|snow|fireflies|dust_motes|rain|autumn_leaves；particle_density/paper_grain/window_warmth 为 0~1；"
        "soundscape_mix 最多混 3 轨（rain|fireplace|cafe|lofi|wind|ocean|night_crickets）。"
        "示例：{\"particles\":\"rain\",\"particle_density\":0.55,\"soundscape_mix\":{\"rain\":0.7,\"fireplace\":0.3}}"
    ),
    "widget": (
        "【L3 安全声明式小组件目录】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"widget\",\"patch_json\":...}')："
        "仅支持 5 种白名单积木（0 HTML / 0 eval，单世界 <=8 个）："
        "1) anniversary_plaque(target_date YYYY-MM-DD, subtitle)；2) mood_weather_jar(caption, show_dual_city)；"
        "3) co_checklist_card(items:[{text,done}])；4) vinyl_playlist_shelf(tracks:[{title,artist,note}])；"
        "5) desk_plant_pet(species:monstera|succulent|bonsai|cat|shiba, name, stage:1~5)。"
        "示例：{\"op\":\"upsert\",\"widget\":{\"type\":\"anniversary_plaque\",\"title\":\"京都之约\",\"placement\":\"sidebar\",\"config\":{\"target_date\":\"2026-10-01\",\"subtitle\":\"一起去岚山喝抹茶\"}}}"
    ),
    "rule": (
        "【L3 温柔小机关规则配方】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"rule\",\"patch_json\":...}')："
        "触发器 when 白名单：user_weather/bot_weather(rain|snow|clear|cloudy|storm|fog)、local_hour_range([h0,h1])、"
        "bot_room_kind、arrive_wishlist、lamp_toggled、sticky_note_added、co_present_changed。"
        "动作 do 白名单（1~4条）：set_lighting、set_soundscape、add_sticky_note、trigger_atmosphere_fx、unlock_memory_prompt、show_gentle_toast。"
        "硬约束：cooldown_minutes >= 30，单世界 <=12 条，禁止死循环。示例："
        "{\"op\":\"upsert\",\"rule\":{\"name\":\"雨天暖灯小纸条\",\"when\":{\"user_weather\":\"rain\",\"bot_room_kind\":\"study\"},\"do\":[{\"op\":\"set_lighting\",\"lamps_on\":true},{\"op\":\"set_soundscape\",\"track\":\"rain\",\"playing\":true},{\"op\":\"add_sticky_note\",\"text\":\"外面下雨啦记得带伞\"}],\"cooldown_minutes\":180}}"
    ),
    "sticky": (
        "【L1 双人纸感便利贴】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"sticky_note\",\"patch_json\":...}')："
        "op 支持 add|remove；字段 text(<=80字)、anchor(fridge|desk|window|cafe|landmark)、color_tone(warm|sage|dusk|sky|paper)。"
        "单条小便签在允许温馨小惊喜时即时贴上并记入时光机账本。"
    ),
    "story": (
        "【L1 双人共创旅途故事线】使用 map_room_studio(action='cocreate_draft', params_json='{\"sub_action\":\"propose\",\"domain\":\"story_route\",\"patch_json\":...}')："
        "op 支持 upsert|checkin|remove；包含 title、tagline、stops:[{place_name, prompt, transit_mode, done}]（最多 6 站）。"
    ),
    "floorplan": (
        "【户型与多楼层改造】使用 map_room_studio(action='edit_indoor', params_json=...) "
        "执行 add_room/update_room/delete_room/add_floor/rename_floor/set_room_flooring/update_room_furniture/set_mobile_base，"
        "或 map_room_studio(action='design_floorplan', params_json=...) 设计多房间平面。mode=append 新增，update 按 room_id 修改，rebuild 重建。已有布局先预览，等用户批准。"
    ),
    "world": (
        "【建世界/切模板/地标路网】使用 map_world_edit："
        "action='apply_template'（7套模板：modern_apartment/urban_loft/jiangnan_courtyard/campus_town/coastal_cottage/fantasy_tower/mobile_ark）；"
        "action='create_world'（prompt, mode, theme_id）；action='add_landmark'；action='manage_place_or_route'。"
    ),
    "itinerary": (
        "【多站自主行程】使用 map_room_studio(action='plan_itinerary', params_json=...)："
        "传 {\"legs_json\":\"[]\"} 自动规划今日 2~4 站，或传自定义 legs 数组（place_name, transit_mode, depart_in_minutes, dwell_minutes, title）。"
    ),
    "art": (
        "【场景插画与精绘底图】使用 map_room_studio(action='generate_scene_art', params_json=...) "
        "传 custom_note/prompt_mode(blend_scene|custom_priority|raw_nai_tags)/send_to_user；"
        "或 map_world_edit(action='generate_illustrated_map', params_json=...) 传 target(indoor|vector) 与 style_hint。"
    ),
    "wishlist": (
        "【共同愿望清单（仅私聊）】使用 map_world_edit(action='manage_wishlist', params_json=...)："
        "传 sub_action(add|checkin|remove|list)、place_name、city、note。"
    ),
}


def default_cocreate_state() -> dict[str, Any]:
    return {
        "sticky_notes": [],
        "story_routes": [],
        "theme_overlay": {},
        "atmosphere": {
            "particles": "none",
            "particle_density": 0.45,
            "paper_grain": 0.25,
            "window_warmth": 0.55,
            "soundscape_mix": {},
        },
        "widgets": [],
        "rules": [],
    }


def get_topic_guide(topic: str = "overview") -> dict[str, Any]:
    key = str(topic or "overview").strip().lower()
    aliases = {
        "theme_widget": "theme",
        "themes": "theme",
        "widgets": "widget",
        "rules": "rule",
        "notes": "sticky",
        "sticky_note": "sticky",
        "story_route": "story",
        "room": "floorplan",
        "scene_art": "art",
    }
    resolved = aliases.get(key, key)
    if key == "theme_widget":
        text = TOPIC_GUIDES["theme"] + "\n" + TOPIC_GUIDES["widget"]
    elif resolved in TOPIC_GUIDES:
        text = TOPIC_GUIDES[resolved]
    else:
        resolved = "overview"
        text = TOPIC_GUIDES["overview"]
    return {
        "ok": True,
        "topic": resolved,
        "available_topics": sorted(TOPIC_GUIDES.keys()),
        "guide": text,
    }


def _validate_sticky_note(raw: Mapping[str, Any], *, actor: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("便利贴必须是对象。")
    text = sanitize_plain_text(raw.get("text") or raw.get("content") or "", 80)
    if not text:
        raise ValueError("便利贴内容不能为空。")
    tone = str(raw.get("color_tone") or "warm").strip().lower()
    if tone not in ("warm", "sage", "dusk", "sky", "paper"):
        tone = "warm"
    anchor = sanitize_plain_text(raw.get("anchor") or "desk", 24) or "desk"
    note_id = str(raw.get("note_id") or "").strip()
    if not note_id or not re.fullmatch(r"[a-zA-Z0-9_-]{3,40}", note_id):
        note_id = new_id("note")
    return {
        "note_id": note_id,
        "text": text,
        "anchor": anchor,
        "room_id": sanitize_plain_text(raw.get("room_id") or "", 32),
        "place_id": sanitize_plain_text(raw.get("place_id") or "", 40),
        "color_tone": tone,
        "author": "bot" if actor == "bot" else "user",
        "created_at": str(raw.get("created_at") or utc_now_iso()),
    }


def _validate_story_route(raw: Mapping[str, Any], *, actor: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError("故事线必须是对象。")
    title = sanitize_plain_text(raw.get("title") or "", 40)
    if not title:
        raise ValueError("故事线必须有 title。")
    route_id = str(raw.get("route_id") or "").strip()
    if not route_id or not re.fullmatch(r"[a-zA-Z0-9_-]{3,40}", route_id):
        route_id = new_id("story")
    raw_stops = raw.get("stops") or []
    if not isinstance(raw_stops, list) or not raw_stops:
        raise ValueError("故事线必须包含 1~6 个站点 stops。")
    stops: list[dict[str, Any]] = []
    for idx, st in enumerate(raw_stops[:6]):
        if isinstance(st, str):
            pname = sanitize_plain_text(st, 32)
            if pname:
                stops.append({"stop_id": f"st_{idx + 1}", "place_name": pname, "prompt": "", "transit_mode": "walk", "done": False})
        elif isinstance(st, Mapping):
            pname = sanitize_plain_text(st.get("place_name") or st.get("name") or "", 32)
            if pname:
                mode = str(st.get("transit_mode") or "walk").strip().lower()
                if mode not in ("walk", "bike", "transit", "drive", "train", "flight"):
                    mode = "walk"
                stops.append({
                    "stop_id": sanitize_plain_text(st.get("stop_id") or f"st_{idx + 1}", 24) or f"st_{idx + 1}",
                    "place_name": pname,
                    "prompt": sanitize_plain_text(st.get("prompt") or st.get("note") or "", 64),
                    "transit_mode": mode,
                    "done": bool(st.get("done", False)),
                })
    if not stops:
        raise ValueError("故事线站点不能为空。")
    return {
        "route_id": route_id,
        "title": title,
        "tagline": sanitize_plain_text(raw.get("tagline") or "", 64),
        "stops": stops,
        "author": "co-authored" if str(raw.get("author") or "").lower() == "co-authored" else ("bot" if actor == "bot" else "user"),
        "updated_at": str(raw.get("updated_at") or utc_now_iso()),
    }


def _validate_unique_ids(state: Mapping[str, Any]) -> None:
    for key, field in (("sticky_notes", "note_id"), ("story_routes", "route_id"),
                       ("widgets", "widget_id"), ("rules", "rule_id")):
        rows = state.get(key) or []
        ids = [row.get(field) for row in rows]
        if not all(ids) or len(ids) != len(set(ids)):
            raise ValueError(f"{key} 存在缺失或重复的编号。")
    for widget in state.get("widgets") or []:
        if widget.get("type") == "co_checklist_card":
            ids = [item.get("id") for item in widget["config"]["items"]]
            if not all(ids) or len(ids) != len(set(ids)):
                raise ValueError("约定清单中的条目编号必须唯一。")


def _bundle_items(patch: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    if "patches" in patch and "operations" in patch:
        raise ValueError("组合提案只能提供一份操作列表。")
    items = patch.get("patches", patch.get("operations", []))
    if not isinstance(items, list):
        raise ValueError("组合提案必须包含操作列表。")
    items = list(items)
    if "theme" in patch:
        if not isinstance(patch["theme"], Mapping) or any(
            isinstance(row, Mapping) and row.get("domain") in ("theme", "theme_overlay") for row in items
        ):
            raise ValueError("组合提案的主题不明确。")
        items.append({"domain": "theme", "patch": patch["theme"]})
    return items


def apply_cocreate_patch(
    base_state: Mapping[str, Any],
    domain: str,
    patch: Mapping[str, Any],
    *,
    actor: str = "bot",
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """Pure, non-mutating patch application onto a state clone. Returns ``(new_state, diff_summary, meta)``."""
    state = copy.deepcopy(default_cocreate_state())
    if isinstance(base_state, Mapping):
        for k in state:
            if k in base_state and base_state[k] is not None:
                state[k] = copy.deepcopy(base_state[k])

    dom = str(domain or "").strip().lower()
    diffs: list[str] = []
    meta: dict[str, Any] = {}

    if dom == "bundle":
        items = _bundle_items(patch)
        if not isinstance(items, list) or not items:
            raise ValueError("bundle 领域必须包含非空 patches 数组。")
        if len(items) > 8:
            raise ValueError("单次 bundle 提案最多包含 8 个子补丁。")
        cur = state
        for sub in items:
            if not isinstance(sub, Mapping):
                raise ValueError("bundle 子补丁必须是对象。")
            sub_dom = str(sub.get("domain") or "").strip().lower()
            if sub_dom == "bundle":
                raise ValueError("禁止嵌套 bundle 补丁。")
            sub_patch = sub.get("patch") if isinstance(sub.get("patch"), Mapping) else sub
            cur, sub_diffs, sub_meta = apply_cocreate_patch(cur, sub_dom, sub_patch, actor=actor)
            diffs.extend(sub_diffs)
            meta.update(sub_meta)
        return cur, diffs, meta

    if dom in ("sticky_note", "sticky"):
        op = str(patch.get("op") or "add").strip().lower()
        notes: list[dict[str, Any]] = list(state.get("sticky_notes") or [])
        if op == "remove":
            nid = str(patch.get("note_id") or "").strip()
            before = len(notes)
            notes = [n for n in notes if n.get("note_id") != nid]
            if len(notes) == before:
                raise ValueError(f"未找到便利贴：{nid}")
            diffs.append(f"撕下便利贴 {nid}")
        else:
            source = patch.get("note") if isinstance(patch.get("note"), Mapping) else patch
            if op == "add":
                if len(notes) >= MAX_STICKY_NOTES_PER_WORLD:
                    raise ValueError("便利贴已满，请先明确移除一张。")
                note = _validate_sticky_note({**source, "note_id": new_id("note"), "created_at": utc_now_iso()}, actor=actor)
            elif op in ("update", "replace"):
                nid = str(source.get("note_id") or patch.get("note_id") or "")
                existing = [n for n in notes if n.get("note_id") == nid]
                if len(existing) != 1:
                    raise ValueError("请重新选择一张可编辑的便利贴。")
                old = existing[0]
                note = _validate_sticky_note({**old, **source, "note_id": nid,
                                              "created_at": old["created_at"]}, actor=old["author"])
                notes.remove(old)
            else:
                raise ValueError("不支持的便利贴操作。")
            notes.insert(0, note)
            diffs.append(f"贴上纸感便利贴「{note['text'][:18]}」")
        state["sticky_notes"] = notes
        return state, diffs, meta

    if dom in ("story_route", "story"):
        op = str(patch.get("op") or "upsert").strip().lower()
        routes: list[dict[str, Any]] = list(state.get("story_routes") or [])
        if op == "remove":
            rid = str(patch.get("route_id") or "").strip()
            routes = [r for r in routes if r.get("route_id") != rid]
            diffs.append(f"移除故事线 {rid}")
        elif op == "checkin":
            rid = str(patch.get("route_id") or "").strip()
            sid = str(patch.get("stop_id") or "").strip()
            found = False
            for r in routes:
                if r.get("route_id") == rid:
                    for st in r.get("stops") or []:
                        if st.get("stop_id") == sid:
                            st["done"] = bool(patch.get("done", True))
                            found = True
                            diffs.append(f"故事线「{r['title']}」打卡「{st['place_name']}」")
            if not found:
                raise ValueError("未找到要打卡的故事线站点。")
        else:
            route = _validate_story_route(patch.get("route") if isinstance(patch.get("route"), Mapping) else patch, actor=actor)
            routes = [r for r in routes if r.get("route_id") != route["route_id"]]
            routes.insert(0, route)
            routes = routes[:MAX_STORY_ROUTES_PER_WORLD]
            diffs.append(f"共创旅途故事线「{route['title']}」（{len(route['stops'])} 站）")
        state["story_routes"] = routes
        return state, diffs, meta

    if dom == "theme":
        if bool(patch.get("reset", False)):
            state["theme_overlay"] = {}
            diffs.append("还原默认官方配色主题")
            return state, diffs, {"wcag": {"wcag_passed": True, "wcag_min_ratio": 21.0}}
        if bool(patch.get("soften", False)):
            if isinstance(patch.get("tokens"), Mapping) or isinstance(patch.get("effective_tokens"), Mapping):
                # Soften the candidate overlay currently being tried on (even when committed theme is empty)
                candidate = dict(patch)
                if not isinstance(candidate.get("tokens"), Mapping) and isinstance(candidate.get("effective_tokens"), Mapping):
                    candidate["tokens"] = dict(candidate["effective_tokens"])
                overlay = soften_theme_overlay(candidate)
            elif state.get("theme_overlay"):
                overlay = soften_theme_overlay(state["theme_overlay"])
            else:
                overlay = validate_and_calibrate_theme_overlay(patch)
        else:
            # Merge with current overlay tokens if partial update requested
            base_ov = dict(state.get("theme_overlay") or {}) if patch.get("merge_existing") else {}
            merged_tokens = {**(base_ov.get("tokens") or {}), **(patch.get("tokens") or {})}
            overlay = validate_and_calibrate_theme_overlay({
                **base_ov,
                **dict(patch),
                "tokens": merged_tokens,
            })
        state["theme_overlay"] = overlay
        diffs.append(f"调制专属配色主题「{overlay['name']}」（WCAG 最低对比度 {overlay['wcag_min_ratio']}:1）")
        meta["wcag"] = {
            "wcag_passed": overlay["wcag_passed"],
            "wcag_min_ratio": overlay["wcag_min_ratio"],
            "wcag_adjustments": overlay["wcag_adjustments"],
        }
        return state, diffs, meta

    if dom == "atmosphere":
        merged = {**(state.get("atmosphere") or {}), **dict(patch)}
        atmo = normalize_atmosphere_config(merged)
        state["atmosphere"] = atmo
        diffs.append(f"调整绘本氛围（粒子：{atmo['particles']}，声景轨数：{len(atmo['soundscape_mix'])}）")
        return state, diffs, meta

    if dom == "widget":
        op = str(patch.get("op") or "upsert").strip().lower()
        widgets: list[dict[str, Any]] = list(state.get("widgets") or [])
        if op == "remove":
            wid = str(patch.get("widget_id") or "").strip()
            before = len(widgets)
            widgets = [w for w in widgets if w.get("widget_id") != wid]
            if len(widgets) == before:
                raise ValueError(f"未找到小组件：{wid}")
            diffs.append(f"移除小组件 {wid}")
        elif op == "toggle_checklist_item":
            wid = str(patch.get("widget_id") or "").strip()
            item_id = str(patch.get("item_id") or "").strip()
            matched = False
            for w in widgets:
                if w.get("widget_id") == wid and w.get("type") == "co_checklist_card":
                    for it in (w.get("config") or {}).get("items") or []:
                        if it.get("id") == item_id:
                            if matched:
                                raise ValueError("清单项编号不唯一，请重新选择。")
                            if "done" in patch and type(patch["done"]) is not bool:
                                raise ValueError("勾选状态无效。")
                            it["done"] = not bool(it.get("done", False)) if "done" not in patch else bool(patch["done"])
                            matched = True
                            diffs.append(f"更新约定清单「{it.get('text', '')[:16]}」")
            if not matched:
                raise ValueError("未找到目标约定清单项。")
        else:
            raw_w = patch.get("widget") if isinstance(patch.get("widget"), Mapping) else patch
            widget = validate_widget_spec(raw_w, actor=actor)
            existing_ids = {w.get("widget_id") for w in widgets}
            if widget["widget_id"] not in existing_ids and len(widgets) >= MAX_WIDGETS_PER_WORLD:
                raise ValueError(f"单个世界最多放置 {MAX_WIDGETS_PER_WORLD} 个安全小组件。")
            widgets = [w for w in widgets if w.get("widget_id") != widget["widget_id"]]
            widgets.append(widget)
            diffs.append(f"装配安全小组件「{widget['title']}」（{widget['type']}）")
        state["widgets"] = widgets
        return state, diffs, meta

    if dom == "rule":
        op = str(patch.get("op") or "upsert").strip().lower()
        rules: list[dict[str, Any]] = list(state.get("rules") or [])
        if op == "remove":
            rid = str(patch.get("rule_id") or "").strip()
            before = len(rules)
            rules = [r for r in rules if r.get("rule_id") != rid]
            if len(rules) == before:
                raise ValueError(f"未找到小机关规则：{rid}")
            diffs.append(f"移除温柔小机关 {rid}")
        elif op == "toggle":
            rid = str(patch.get("rule_id") or "").strip()
            found = False
            for r in rules:
                if r.get("rule_id") == rid:
                    r["enabled"] = bool(patch.get("enabled", not r.get("enabled", True)))
                    found = True
                    diffs.append(f"{'启用' if r['enabled'] else '暂停'}小机关「{r['name']}」")
            if not found:
                raise ValueError(f"未找到小机关规则：{rid}")
        else:
            raw_r = patch.get("rule") if isinstance(patch.get("rule"), Mapping) else patch
            rule = validate_rule_spec(raw_r, actor=actor)
            existing_ids = {r.get("rule_id") for r in rules}
            if rule["rule_id"] not in existing_ids and len(rules) >= MAX_RULES_PER_WORLD:
                raise ValueError(f"单个世界最多配置 {MAX_RULES_PER_WORLD} 条温柔小机关规则。")
            rules = [r for r in rules if r.get("rule_id") != rule["rule_id"]]
            rules.append(rule)
            diffs.append(f"配置温柔小机关「{rule['name']}」（冷却 {rule['cooldown_minutes']} 分钟）")
        state["rules"] = rules
        return state, diffs, meta

    raise ValueError(
        f"不支持的共创领域：{domain}（支持 sticky_note / story_route / theme / atmosphere / widget / rule / bundle）"
    )


class CoCreateEngine:
    """Unified L1/L2/L3 Shared Scene Graph Co-Creation Service."""

    def __init__(
        self,
        storage: Any,
        *,
        broadcast_fn: Callable[[str, dict[str, Any]], None] | None = None,
        record_change_fn: Callable[..., Any] | None = None,
        config_getter: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        self.storage = storage
        self._broadcast_fn = broadcast_fn
        self._record_change_fn = record_change_fn
        self._config_getter = config_getter or (lambda: {})
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        with self.storage._lock:
            conn = self.storage._conn
            conn.executescript(_COCREATE_SCHEMA_SQL)
            fields = {row[1] for row in conn.execute("PRAGMA table_info(cocreate_proposals)")}
            if "owner_key" not in fields:
                conn.execute("ALTER TABLE cocreate_proposals ADD COLUMN owner_key TEXT NOT NULL DEFAULT ''")
            conn.commit()

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if callable(self._broadcast_fn):
            try:
                self.storage.after_commit(lambda: self._broadcast_fn(event_type, payload))
            except Exception as exc:
                diagnostics.logger.debug("CoCreate broadcast %s skipped: %s", event_type, type(exc).__name__)

    @staticmethod
    def _get_state_locked(conn: Any, world_id: str) -> dict[str, Any]:
        wid = str(world_id or "").strip()
        row = conn.execute(
            "SELECT rev, state_json, updated_at FROM cocreate_state WHERE world_id = ?",
            (wid,),
        ).fetchone()
        if row is None:
            return {
                "world_id": wid,
                "rev": 1,
                "state": default_cocreate_state(),
                "updated_at": "",
            }
        try:
            loaded = json.loads(row["state_json"])
            if not isinstance(loaded, dict):
                loaded = default_cocreate_state()
        except Exception:
            loaded = default_cocreate_state()
        base = default_cocreate_state()
        base.update({k: loaded[k] for k in base if k in loaded})
        return {
            "world_id": wid,
            "rev": int(row["rev"] or 1),
            "state": base,
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_state(self, world_id: str) -> dict[str, Any]:
        with self.storage._lock:
            return self._get_state_locked(self.storage._conn, world_id)

    def _proposal_owner(self, world_id: str) -> str:
        world = self.storage.get_world(world_id)
        if not world:
            raise ValueError("目标世界不可用。")
        owner = self.storage.private_owner(world.role_id)
        if not owner:
            raise ValueError("当前窗口没有访问此提案的权限。")
        return owner

    def list_proposals(
        self, world_id: str, *, status: str = "pending", limit: int = 20, proposal_id: str = "",
    ) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        st = str(status or "pending").strip().lower()
        with self.storage._lock:
            conn = self.storage._conn
            filters = ["world_id=?", "owner_key=?"]
            params = [wid, self._proposal_owner(wid)]
            if proposal_id:
                filters.append("proposal_id=?")
                params.append(proposal_id)
            elif st != "all":
                filters.append("status=?")
                params.append(st)
            rows = conn.execute(
                f"SELECT * FROM cocreate_proposals WHERE {' AND '.join(filters)} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (*params, max(1, min(50, int(limit)))),
            ).fetchall()
        return [self._row_to_proposal(r) for r in rows]

    @staticmethod
    def _row_to_proposal(row: Any) -> dict[str, Any]:
        def _j(raw: str, default: Any) -> Any:
            try:
                return json.loads(raw)
            except Exception:
                return default

        return {
            "proposal_id": row["proposal_id"],
            "world_id": row["world_id"],
            "domain": row["domain"],
            "base_rev": int(row["base_rev"]),
            "actor": row["actor"],
            "title": row["title"],
            "summary": row["summary"],
            "narration": row["narration"],
            "patch": _j(row["patch_json"], {}),
            "preview_state": _j(row["preview_state_json"], {}),
            "wcag": _j(row["wcag_json"], {}),
            "status": row["status"],
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    def list_ledger(self, world_id: str, *, limit: int = 25) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        with self.storage._lock:
            conn = self.storage._conn
            rows = conn.execute(
                "SELECT id, world_id, rev, prev_rev, actor, domain, summary, created_at "
                "FROM cocreate_ledger WHERE world_id = ? ORDER BY rev DESC LIMIT ?",
                (wid, max(1, min(MAX_LEDGER_REVISIONS_PER_WORLD, int(limit)))),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "world_id": r["world_id"],
                "rev": int(r["rev"]),
                "prev_rev": int(r["prev_rev"]),
                "actor": r["actor"],
                "domain": r["domain"],
                "summary": r["summary"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def preview_ephemeral(
        self,
        world_id: str,
        domain: str,
        patch: Mapping[str, Any],
        *,
        actor: str = "user",
    ) -> dict[str, Any]:
        """Compute a pure in-memory preview with ZERO SQLite writes (for live try-on / soften)."""
        cur = self.get_state(world_id)
        next_state, diffs, meta = apply_cocreate_patch(cur["state"], domain, patch, actor=actor)
        return {
            "ok": True,
            "ephemeral": True,
            "world_id": world_id,
            "base_rev": cur["rev"],
            "domain": domain,
            "diff_summary": diffs,
            "preview_state": next_state,
            **meta,
        }

    def _commit_state_locked(
        self,
        conn: Any,
        *,
        world_id: str,
        prev_rev: int,
        before_state: dict[str, Any],
        after_state: dict[str, Any],
        actor: str,
        domain: str,
        summary: str,
        patch: Mapping[str, Any],
    ) -> int:
        _validate_unique_ids(after_state)
        next_rev = prev_rev + 1
        now_iso = utc_now_iso()
        after_json = json.dumps(after_state, ensure_ascii=False, separators=(",", ":"))
        before_json = json.dumps(before_state, ensure_ascii=False, separators=(",", ":"))
        patch_json = json.dumps(dict(patch), ensure_ascii=False, separators=(",", ":"))

        conn.execute(
            "INSERT INTO cocreate_state (world_id, rev, state_json, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(world_id) DO UPDATE SET rev = excluded.rev, state_json = excluded.state_json, updated_at = excluded.updated_at",
            (world_id, next_rev, after_json, now_iso),
        )
        conn.execute(
            "INSERT INTO cocreate_ledger "
            "(world_id, rev, prev_rev, actor, domain, summary, before_state_json, after_state_json, patch_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (world_id, next_rev, prev_rev, actor, domain, summary[:160], before_json, after_json, patch_json, now_iso),
        )
        # Keep rolling bounded history
        conn.execute(
            "DELETE FROM cocreate_ledger WHERE world_id = ? AND id NOT IN ("
            "  SELECT id FROM cocreate_ledger WHERE world_id = ? ORDER BY id DESC LIMIT ?"
            ")",
            (world_id, world_id, MAX_LEDGER_REVISIONS_PER_WORLD),
        )
        return next_rev

    def submit_draft(
        self,
        world_id: str,
        domain: str,
        patch: Mapping[str, Any],
        *,
        actor: str = "bot",
        base_rev: int | None = None,
        title: str = "",
        narration: str = "",
        user_approved: bool = False,
        scope: str = "private",
        active_session: bool = False,
    ) -> dict[str, Any]:
        """Validate and either commit (green lane) or stage a try-on Proposal (yellow lane)."""
        if str(scope or "private").strip().lower() == "group":
            return {
                "ok": False,
                "blocked": True,
                "code": "group_scope_blocked",
                "message": "群聊模式下已拦截所有地图共创写入与提案，仅在私聊/主人视角开放。",
            }

        eff_actor = "bot" if str(actor or "user").strip().lower() == "bot" else "user"
        dom = str(domain or "").strip().lower()
        cfg = self._config_getter()
        allow_micro = bool(cfg.get("allow_bot_micro_surprises", True))
        # Autonomy Gate: L2 themes/atmosphere & L3 widgets/rules & story routes ALWAYS preview-approve for Bot
        # unless user explicitly approved; single L1 sticky note qualifies as harmless micro-surprise.
        is_green_lane = (
            eff_actor == "user"
            or (dom in ("sticky_note", "sticky") and (allow_micro or active_session) and str(patch.get("op") or "add") == "add")
        )

        # Single atomic critical section: read cur_rev -> verify optimistic lock -> patch -> commit (0 TOCTOU!)
        proposal: dict[str, Any] | None = None
        next_rev: int = 1
        with self.storage.transaction() as conn:
            cur = self._get_state_locked(conn, world_id)
            cur_rev = cur["rev"]
            if base_rev is not None and int(base_rev) != cur_rev:
                return {
                    "ok": False,
                    "conflict": True,
                    "code": "revision_conflict",
                    "current_rev": cur_rev,
                    "expected_rev": int(base_rev),
                    "message": f"并发版本冲突：当前版本已更新为 rev={cur_rev}（你基于 rev={base_rev}），请刷新最新状态后重试。",
                }

            next_state, diffs, meta = apply_cocreate_patch(cur["state"], dom, patch, actor=eff_actor)
            _validate_unique_ids(next_state)
            summary_txt = "；".join(diffs) or f"{dom} 共创更新"
            clean_title = sanitize_plain_text(title or summary_txt, 48) or "地图共创提案"
            clean_narration = sanitize_plain_text(narration or summary_txt, 160)

            if not is_green_lane:
                prop_id = new_id("cprop")
                now_iso = utc_now_iso()
                conn.execute(
                    "INSERT INTO cocreate_proposals "
                    "(owner_key, proposal_id, world_id, domain, base_rev, actor, title, summary, narration, "
                    " patch_json, preview_state_json, wcag_json, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                    (
                        self._proposal_owner(world_id),
                        prop_id,
                        world_id,
                        dom,
                        cur_rev,
                        eff_actor,
                        clean_title,
                        summary_txt,
                        clean_narration,
                        json.dumps(dict(patch), ensure_ascii=False, separators=(",", ":")),
                        json.dumps(next_state, ensure_ascii=False, separators=(",", ":")),
                        json.dumps(meta.get("wcag") or {}, ensure_ascii=False, separators=(",", ":")),
                        now_iso,
                    ),
                )
                proposal = {
                    "proposal_id": prop_id,
                    "world_id": world_id,
                    "domain": dom,
                    "base_rev": cur_rev,
                    "actor": eff_actor,
                    "title": clean_title,
                    "summary": summary_txt,
                    "narration": clean_narration,
                    "patch": dict(patch),
                    "preview_state": next_state,
                    "wcag": meta.get("wcag") or {},
                    "status": "pending",
                    "created_at": now_iso,
                    "decided_at": "",
                }
            else:
                next_rev = self._commit_state_locked(
                    conn,
                    world_id=world_id,
                    prev_rev=cur_rev,
                    before_state=cur["state"],
                    after_state=next_state,
                    actor=eff_actor,
                    domain=dom,
                    summary=summary_txt,
                    patch=patch,
                )

        if proposal is not None:
            self._emit("cocreate_proposal_created", {"world_id": world_id, "proposal": proposal})
            return {
                "ok": True,
                "applied": False,
                "status": "pending_approval",
                "gate": "proposal_required",
                "rev": cur_rev,
                "proposal": proposal,
                "diff_summary": diffs,
                "message": f"已生成共创试穿提案（{proposal['proposal_id']}）：{summary_txt}。点开地图即可实时试穿预览，一键采纳或丢弃。",
                **meta,
            }

        if callable(self._record_change_fn):
            try:
                self._record_change_fn(world_id=world_id, actor=eff_actor, detail=summary_txt)
            except Exception:
                pass
        self._emit(
            "cocreate_scene_delta",
            {
                "world_id": world_id,
                "rev": next_rev,
                "domain": dom,
                "actor": eff_actor,
                "summary": summary_txt,
                "state": next_state,
            },
        )
        return {
            "ok": True,
            "applied": True,
            "status": "applied",
            "gate": "user_direct" if eff_actor == "user" else ("approved" if user_approved else "micro_surprise"),
            "rev": next_rev,
            "state": next_state,
            "diff_summary": diffs,
            "message": f"已生效（rev={next_rev}）：{summary_txt}",
            **meta,
        }

    def decide_proposal(
        self,
        proposal_id: str,
        decision: str,
        *,
        expected_rev: int | None = None,
        scope: str = "private",
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Approve or reject a staged proposal. Rejecting makes ZERO mutations to cocreate_state/ledger."""
        if str(scope or "private").strip().lower() == "group":
            return {"ok": False, "blocked": True, "code": "group_scope_blocked", "message": "群聊不可审批共创提案。"}

        dec = str(decision or "").strip().lower()
        if dec not in ("approve", "approved", "approve_softened", "reject", "rejected", "discard"):
            raise ValueError("decision 必须是 approve 或 reject。")

        # Single atomic critical section: check proposal pending -> check rev -> apply -> commit (0 TOCTOU!)
        rejected_result: dict[str, Any] | None = None
        with self.storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM cocreate_proposals WHERE proposal_id = ?",
                (str(proposal_id or "").strip(),),
            ).fetchone()
            if (row is None or (world_id and row["world_id"] != world_id)
                    or row["owner_key"] != self._proposal_owner(row["world_id"])):
                raise ValueError("未找到当前世界的共创提案。")
            prop = self._row_to_proposal(row)
            if prop["status"] != "pending":
                return {"ok": True, "already_decided": True, "proposal": prop, "decision": prop["status"]}
            if expected_rev is not None and expected_rev != prop["base_rev"]:
                return {"ok": False, "conflict": True, "message": "提案基准版本已变化，请重新预览。"}

            now_iso = utc_now_iso()
            if dec in ("reject", "rejected", "discard"):
                conn.execute(
                    "UPDATE cocreate_proposals SET status = 'rejected', decided_at = ? WHERE proposal_id = ?",
                    (now_iso, prop["proposal_id"]),
                )
                prop["status"] = "rejected"
                prop["decided_at"] = now_iso
                rejected_result = {"ok": True, "decision": "rejected", "proposal": prop, "db_state_mutated": False}
            else:
                cur = self._get_state_locked(conn, prop["world_id"])
                check_rev = prop["base_rev"]
                if int(check_rev) != cur["rev"] or (expected_rev is not None and expected_rev != check_rev):
                    return {
                        "ok": False,
                        "conflict": True,
                        "code": "revision_conflict",
                        "current_rev": cur["rev"],
                        "expected_rev": int(check_rev),
                        "message": f"版本已变更（当前 rev={cur['rev']}，提案基于 rev={check_rev}），为防覆盖请重新预览后再合并。",
                    }

                # Commit the validated preview exactly once. Reapplying the original patch
                # would generate different identifiers, authors or creation timestamps.
                next_state = copy.deepcopy(prop["preview_state"])
                if set(next_state) != set(default_cocreate_state()):
                    raise ValueError("提案预览不完整，请重新生成。")
                _validate_unique_ids(next_state)
                summary_txt = prop["summary"]
                if dec == "approve_softened":
                    themed = prop["domain"] in ("theme", "theme_overlay")
                    if prop["domain"] == "bundle":
                        themed = any(
                            str(item.get("domain") or "").lower() in ("theme", "theme_overlay")
                            for item in _bundle_items(prop["patch"]) if isinstance(item, Mapping)
                        )
                    if not themed or not next_state.get("theme_overlay"):
                        raise ValueError("只有主题提案可以柔化后采用。")
                    next_state["theme_overlay"] = soften_theme_overlay(next_state["theme_overlay"])
                    summary_txt = "柔化后采用 · " + summary_txt
                meta = {"wcag": prop["wcag"]} if prop["wcag"] else {}
                next_rev = self._commit_state_locked(
                    conn,
                    world_id=prop["world_id"],
                    prev_rev=cur["rev"],
                    before_state=cur["state"],
                    after_state=next_state,
                    actor=prop["actor"],
                    domain=prop["domain"],
                    summary=summary_txt,
                    patch=prop["patch"],
                )
                conn.execute(
                    "UPDATE cocreate_proposals SET status = 'approved', decided_at = ? WHERE proposal_id = ?",
                    (now_iso, prop["proposal_id"]),
                )
                prop["status"] = "approved"
                prop["decided_at"] = now_iso

        if rejected_result is not None:
            self._emit(
                "cocreate_proposal_decided",
                {"world_id": prop["world_id"], "proposal_id": prop["proposal_id"], "decision": "rejected"},
            )
            return rejected_result
        if callable(self._record_change_fn):
            try:
                self._record_change_fn(world_id=prop["world_id"], actor="user", detail=f"采纳了{prop['title']}")
            except Exception:
                pass
        self._emit(
            "cocreate_scene_delta",
            {
                "world_id": prop["world_id"],
                "rev": next_rev,
                "domain": prop["domain"],
                "actor": prop["actor"],
                "summary": summary_txt,
                "state": next_state,
            },
        )
        self._emit(
            "cocreate_proposal_decided",
            {
                "world_id": prop["world_id"],
                "proposal_id": prop["proposal_id"],
                "decision": "approved",
                "rev": next_rev,
            },
        )
        return {
            "ok": True,
            "decision": "approved",
            "rev": next_rev,
            "state": next_state,
            "proposal": prop,
            **meta,
        }

    def rollback_to_revision(
        self,
        world_id: str,
        target_rev: int,
        *,
        scope: str = "private",
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        """Losslessly restore the world co-creation state to ``target_rev`` (recording a new ledger rev)."""
        if str(scope or "private").strip().lower() == "group":
            return {"ok": False, "blocked": True, "code": "group_scope_blocked", "message": "群聊不可回滚世界状态。"}

        t_rev = int(target_rev)
        with self.storage.transaction() as conn:
            cur = self._get_state_locked(conn, world_id)
            if base_rev is not None and base_rev != cur["rev"]:
                return {"ok": False, "conflict": True, "current_rev": cur["rev"], "message": "当前版本已变化，请重新确认。"}
            if t_rev == 1:
                row = conn.execute(
                    "SELECT before_state_json FROM cocreate_ledger WHERE world_id = ? AND prev_rev = 1 ORDER BY id ASC LIMIT 1",
                    (world_id,),
                ).fetchone()
                restored_state = json.loads(row["before_state_json"]) if row else default_cocreate_state()
            else:
                row = conn.execute(
                    "SELECT after_state_json FROM cocreate_ledger WHERE world_id = ? AND rev = ? ORDER BY id DESC LIMIT 1",
                    (world_id, t_rev),
                ).fetchone()
                if row is None:
                    raise ValueError(f"时光机账本中未找到目标版本 rev={t_rev}。")
                restored_state = json.loads(row["after_state_json"])

            next_rev = self._commit_state_locked(
                conn,
                world_id=world_id,
                prev_rev=cur["rev"],
                before_state=cur["state"],
                after_state=restored_state,
                actor="user",
                domain="rollback",
                summary=f"时光机无损回滚至 rev={t_rev}",
                patch={"rollback_to_rev": t_rev},
            )

        self._emit(
            "cocreate_scene_delta",
            {
                "world_id": world_id,
                "rev": next_rev,
                "domain": "rollback",
                "actor": "user",
                "summary": f"时光机回滚至 rev={t_rev}",
                "state": restored_state,
            },
        )
        return {
            "ok": True,
            "restored_from_rev": t_rev,
            "rev": next_rev,
            "state": restored_state,
            "message": f"已无损回滚至版本 rev={t_rev}（当前版本 rev={next_rev}）。",
        }

    def export_mcbp2(
        self, world_id: str, *, title: str = "", selected: frozenset[str] = frozenset(),
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        cur = self.get_state(world_id)
        if selected and base_rev != cur["rev"]:
            raise ValueError("共创内容已变更，请刷新预览后重新选择。")
        state = cur["state"]
        overlay = state.get("theme_overlay") or {}
        if overlay:
            overlay = validate_and_calibrate_theme_overlay({
                **overlay, "name": overlay.get("name") if "theme_name" in selected else "共享主题"
            })
        public = {
            "title": title or "陪伴地图共创蓝图",
            "theme_overlay": overlay,
            "atmosphere": normalize_atmosphere_config(state.get("atmosphere")),
        }
        known = {"theme_name"}
        for key in ("sticky_notes", "story_routes", "widgets", "rules"):
            public[key] = []
            for index, item in enumerate(state.get(key) or []):
                selector = f"{key}:{index}"
                known.add(selector)
                if selector in selected:
                    public[key].append(item)
        if selected - known:
            raise ValueError("部分选项已不存在，请刷新后重新选择。")
        code = encode_mcbp2_blueprint(public)
        return {"ok": True, "world_id": world_id, "rev": cur["rev"], "blueprint": code, "length": len(code),
                "preview": decode_mcbp2_blueprint(code)}

    @staticmethod
    def prepare_blueprint(code: str) -> dict[str, Any]:
        actor = "user"
        decoded = decode_mcbp2_blueprint(code)
        for key, maximum in (
            ("sticky_notes", MAX_STICKY_NOTES_PER_WORLD), ("story_routes", MAX_STORY_ROUTES_PER_WORLD),
            ("widgets", MAX_WIDGETS_PER_WORLD), ("rules", MAX_RULES_PER_WORLD),
        ):
            rows = decoded.get(key, [])
            if not isinstance(rows, list) or len(rows) > maximum or any(not isinstance(r, Mapping) for r in rows):
                raise ValueError("蓝图项目格式有误或超过上限。")
        # Re-validate EVERY layer strictly before committing!
        clean_state = default_cocreate_state()
        if decoded.get("theme_overlay"):
            clean_state["theme_overlay"] = validate_and_calibrate_theme_overlay(decoded["theme_overlay"])
        if decoded.get("atmosphere"):
            clean_state["atmosphere"] = normalize_atmosphere_config(decoded["atmosphere"])
        for n in (decoded.get("sticky_notes") or [])[:MAX_STICKY_NOTES_PER_WORLD]:
            if isinstance(n, Mapping):
                clean_state["sticky_notes"].append(_validate_sticky_note(n, actor=actor))
        for sr in (decoded.get("story_routes") or [])[:MAX_STORY_ROUTES_PER_WORLD]:
            if isinstance(sr, Mapping):
                clean_state["story_routes"].append(_validate_story_route(sr, actor=actor))
        for w in (decoded.get("widgets") or [])[:MAX_WIDGETS_PER_WORLD]:
            if isinstance(w, Mapping):
                clean_state["widgets"].append(validate_widget_spec(w, actor=actor))
        for r in (decoded.get("rules") or [])[:MAX_RULES_PER_WORLD]:
            if isinstance(r, Mapping):
                clean_state["rules"].append(validate_rule_spec(r, actor=actor))

        _validate_unique_ids(clean_state)
        return clean_state

    def commit_reviewed_blueprint(self, conn: Any, world_id: str, state: dict[str, Any]) -> int:
        cur = self._get_state_locked(conn, world_id)
        return self._commit_state_locked(
            conn, world_id=world_id, prev_rev=cur["rev"], before_state=cur["state"],
            after_state=state, actor="user", domain="blueprint_import",
            summary="导入已确认的共创蓝图", patch={"schema": "mcbp.v2"},
        )

    def evaluate_world_rules(
        self,
        world_id: str,
        event_ctx: Mapping[str, Any],
        *,
        now_ts: float | None = None,
        dry_run: bool = False,
        from_rule_engine: bool = False,
    ) -> dict[str, Any]:
        """Run deterministic Trigger-Action rules for a world (safe dry-run or live)."""
        cur = self.get_state(world_id)
        rules = copy.deepcopy(cur["state"].get("rules") or [])
        fired = evaluate_rules(rules, event_ctx, now_ts=now_ts, dry_run=dry_run, from_rule_engine=from_rule_engine)
        if fired and not dry_run:
            updated = copy.deepcopy(cur["state"])
            updated["rules"] = rules
            with self.storage._lock:
                conn = self.storage._conn
                conn.execute(
                    "UPDATE cocreate_state SET state_json = ?, updated_at = ? WHERE world_id = ?",
                    (json.dumps(updated, ensure_ascii=False, separators=(",", ":")), utc_now_iso(), world_id),
                )
            self._emit("cocreate_rule_fired", {"world_id": world_id, "fired": fired})
        return {"ok": True, "world_id": world_id, "dry_run": bool(dry_run), "fired": fired}
