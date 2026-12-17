"""Declarative L3 safe widget catalog & deterministic Trigger-Action automation engine.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.

Security & anti-explosion invariants:
- A2UI-style whitelisted widget catalog (5 native widgets), pure JSON data only, ZERO ``eval``,
  ZERO raw HTML/JS/CSS attributes.
- Deterministic Trigger-Action gentle rule engine:
  - Whitelisted finite trigger conditions & safe read/atmosphere/indoor actions only
    (NO paid image generation, NO external HTTP, NO spammy private chat delivery, NO code execution).
  - Mandatory cooldown ``>= 30`` minutes; hard ceiling ``<= 12`` rules per world.
  - Compile-time direct self-loop detection AND runtime re-entry guard (``from_rule_engine``).
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from typing import Any

from .cocreate_themes import ALLOWED_PARTICLE_KINDS, ALLOWED_SOUNDSCAPE_TRACKS, sanitize_plain_text
from .world_models import new_id, utc_now_iso

MAX_WIDGETS_PER_WORLD = 8
MAX_RULES_PER_WORLD = 12
MIN_RULE_COOLDOWN_MINUTES = 30
MAX_RULE_COOLDOWN_MINUTES = 10_080  # 7 days

ALLOWED_WIDGET_PLACEMENTS: frozenset[str] = frozenset({
    "sidebar",
    "room_corner",
    "scene_badge",
})

ALLOWED_ACCENT_TONES: frozenset[str] = frozenset({
    "warm",
    "sage",
    "dusk",
    "sky",
    "paper",
})

ALLOWED_PET_SPECIES: frozenset[str] = frozenset({
    "monstera",
    "succulent",
    "bonsai",
    "cat",
    "shiba",
})

WIDGET_CATALOG: dict[str, dict[str, str]] = {
    "anniversary_plaque": {
        "title": "纪念日倒计时木牌",
        "desc": "纸感木牌展示约定日期与倒数/纪念天数",
    },
    "mood_weather_jar": {
        "title": "晴雨心情玻璃瓶",
        "desc": "以暖光玻璃瓶呈现两城晴雨与此刻陪伴心境",
    },
    "co_checklist_card": {
        "title": "双人约定清单",
        "desc": "可勾选的共同小约定（看电影、打卡咖啡馆等，最多 12 条）",
    },
    "vinyl_playlist_shelf": {
        "title": "黑胶歌单角",
        "desc": "收藏聊过的音乐曲目与心情附注（最多 8 首）",
    },
    "desk_plant_pet": {
        "title": "窗台小盆栽 / 桌角小伴宠",
        "desc": "随陪伴打卡缓慢成长的龟背竹、多肉、盆景或打盹小猫",
    },
}

ALLOWED_WEATHER_CONDITIONS: frozenset[str] = frozenset({
    "rain",
    "snow",
    "clear",
    "cloudy",
    "storm",
    "fog",
})

ALLOWED_ROOM_KINDS: frozenset[str] = frozenset({
    "living",
    "bedroom",
    "study",
    "kitchen",
    "balcony",
    "cafe",
    "garden",
    "any",
})

ALLOWED_TRIGGERS: frozenset[str] = frozenset({
    "user_weather",
    "bot_weather",
    "local_hour_range",
    "bot_room_kind",
    "arrive_wishlist",
    "lamp_toggled",
    "sticky_note_added",
    "co_present_changed",
})

ALLOWED_ACTIONS: frozenset[str] = frozenset({
    "set_lighting",
    "set_soundscape",
    "add_sticky_note",
    "trigger_atmosphere_fx",
    "unlock_memory_prompt",
    "show_gentle_toast",
})

# Direct self-loop pairs forbidden at rule validation time
_DIRECT_LOOP_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("sticky_note_added", "add_sticky_note"),
    ("lamp_toggled", "set_lighting"),
})

_FORBIDDEN_SCRIPT_RE = re.compile(
    r"(?:<\s*/?\s*script|javascript\s*:|vbscript\s*:|on(?:click|load|error|mouseover)\s*=|"
    r"\beval\s*\(|\bexec\s*\(|__import__|Function\s*\()",
    re.IGNORECASE,
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _assert_no_code_injection(obj: Any, path: str = "payload") -> None:
    if isinstance(obj, str):
        if _FORBIDDEN_SCRIPT_RE.search(obj):
            raise ValueError(f"{path} 包含被禁止的脚本或事件注入内容。")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            ks = str(k)
            if _FORBIDDEN_SCRIPT_RE.search(ks):
                raise ValueError(f"{path}.{ks} 键名包含非法脚本注入内容。")
            _assert_no_code_injection(v, f"{path}.{ks}")
        return
    if isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _assert_no_code_injection(item, f"{path}[{i}]")


def validate_widget_spec(raw: Mapping[str, Any], *, actor: str = "bot") -> dict[str, Any]:
    """Validate and normalize one A2UI declarative safe widget JSON specification."""
    if not isinstance(raw, Mapping):
        raise ValueError("Widget 必须是 JSON 对象。")
    _assert_no_code_injection(raw, "widget")

    wtype = str(raw.get("type") or raw.get("widget_type") or "").strip().lower()
    if wtype not in WIDGET_CATALOG:
        raise ValueError(f"不支持的小组件类型：{wtype}（仅支持白名单：{', '.join(sorted(WIDGET_CATALOG))}）")

    placement = str(raw.get("placement") or "sidebar").strip().lower()
    if placement not in ALLOWED_WIDGET_PLACEMENTS:
        raise ValueError(f"不支持的小组件落位：{placement}")

    tone = str(raw.get("accent_tone") or "warm").strip().lower()
    if tone not in ALLOWED_ACCENT_TONES:
        tone = "warm"

    widget_id = str(raw.get("widget_id") or "").strip()
    if not widget_id or not re.fullmatch(r"[a-zA-Z0-9_-]{3,40}", widget_id):
        widget_id = new_id("wgt")

    title = sanitize_plain_text(raw.get("title") or WIDGET_CATALOG[wtype]["title"], 36)
    cfg_raw = raw.get("config") if isinstance(raw.get("config"), Mapping) else raw
    cfg: dict[str, Any] = {}

    if wtype == "anniversary_plaque":
        target_date = str(cfg_raw.get("target_date") or "").strip()
        if not _DATE_RE.match(target_date):
            raise ValueError("anniversary_plaque 的 target_date 必须是 YYYY-MM-DD 格式。")
        cfg = {
            "target_date": target_date,
            "subtitle": sanitize_plain_text(cfg_raw.get("subtitle") or "一起期待的日子", 48),
        }
    elif wtype == "mood_weather_jar":
        cfg = {
            "caption": sanitize_plain_text(cfg_raw.get("caption") or "把今天的晴雨装进玻璃瓶", 60),
            "show_dual_city": bool(cfg_raw.get("show_dual_city", True)),
        }
    elif wtype == "co_checklist_card":
        raw_items = cfg_raw.get("items") or []
        if not isinstance(raw_items, list):
            raise ValueError("co_checklist_card.items 必须是数组。")
        items: list[dict[str, Any]] = []
        if len(raw_items) > 12:
            raise ValueError("约定清单最多保留 12 项，请拆分后再试。")
        for idx, it in enumerate(raw_items):
            if isinstance(it, str):
                txt = sanitize_plain_text(it, 48)
                if txt:
                    items.append({"id": f"ck_{idx + 1}", "text": txt, "done": False, "by": actor})
            elif isinstance(it, Mapping):
                txt = sanitize_plain_text(it.get("text") or it.get("label") or "", 48)
                if txt:
                    items.append({
                        "id": sanitize_plain_text(it.get("id") or f"ck_{idx + 1}", 24) or f"ck_{idx + 1}",
                        "text": txt,
                        "done": bool(it.get("done", False)),
                        "by": "bot" if actor == "bot" else "user",
                    })
        if len({it["id"] for it in items}) != len(items):
            raise ValueError("约定清单项编号重复，请重新编号。")
        cfg = {"items": items}
    elif wtype == "vinyl_playlist_shelf":
        raw_tracks = cfg_raw.get("tracks") or []
        if not isinstance(raw_tracks, list):
            raise ValueError("vinyl_playlist_shelf.tracks 必须是数组。")
        tracks: list[dict[str, str]] = []
        for tr in raw_tracks[:8]:
            if isinstance(tr, str):
                t_name = sanitize_plain_text(tr, 40)
                if t_name:
                    tracks.append({"title": t_name, "artist": "", "note": ""})
            elif isinstance(tr, Mapping):
                t_name = sanitize_plain_text(tr.get("title") or tr.get("name") or "", 40)
                if t_name:
                    tracks.append({
                        "title": t_name,
                        "artist": sanitize_plain_text(tr.get("artist") or "", 32),
                        "note": sanitize_plain_text(tr.get("note") or "", 48),
                    })
        cfg = {"tracks": tracks}
    elif wtype == "desk_plant_pet":
        species = str(cfg_raw.get("species") or "monstera").strip().lower()
        if species not in ALLOWED_PET_SPECIES:
            raise ValueError(f"desk_plant_pet 不支持的物种：{species}")
        try:
            stage = max(1, min(5, int(cfg_raw.get("stage", 1))))
        except (TypeError, ValueError):
            stage = 1
        cfg = {
            "species": species,
            "name": sanitize_plain_text(cfg_raw.get("name") or "窗台小绿植", 24),
            "stage": stage,
            "care_note": sanitize_plain_text(cfg_raw.get("care_note") or "晒着柔和午后阳光", 48),
        }

    return {
        "widget_id": widget_id,
        "type": wtype,
        "title": title,
        "placement": placement,
        "accent_tone": tone,
        "enabled": bool(raw.get("enabled", True)),
        "author": "bot" if actor == "bot" else "user",
        "config": cfg,
        "updated_at": str(raw.get("updated_at") or utc_now_iso()),
    }


def validate_rule_spec(raw: Mapping[str, Any], *, actor: str = "bot") -> dict[str, Any]:
    """Validate a deterministic Trigger-Action gentle rule with cooldown >= 30m and anti-loop guard."""
    if not isinstance(raw, Mapping):
        raise ValueError("Rule 必须是 JSON 对象。")
    _assert_no_code_injection(raw, "rule")

    rule_id = str(raw.get("rule_id") or "").strip()
    if not rule_id or not re.fullmatch(r"[a-zA-Z0-9_-]{3,40}", rule_id):
        rule_id = new_id("rule")

    name = sanitize_plain_text(raw.get("name") or "温柔小机关", 40) or "温柔小机关"

    # Cooldown validation: strictly >= 30 minutes
    raw_cd = raw.get("cooldown_minutes", 60)
    if isinstance(raw_cd, bool):
        raise ValueError("cooldown_minutes 必须是数字。")
    try:
        cooldown_min = int(raw_cd)
    except (TypeError, ValueError) as exc:
        raise ValueError("cooldown_minutes 必须是整数分钟数。") from exc
    if cooldown_min < MIN_RULE_COOLDOWN_MINUTES:
        raise ValueError(
            f"规则冷却时间 cooldown_minutes 必须 >= {MIN_RULE_COOLDOWN_MINUTES} 分钟（防刷屏与防风暴保护）。"
        )
    cooldown_min = min(MAX_RULE_COOLDOWN_MINUTES, cooldown_min)

    # Validate triggers (`when`)
    raw_when = raw.get("when")
    if not isinstance(raw_when, Mapping) or not raw_when:
        raise ValueError("规则必须包含非空的 when 触发条件对象。")
    clean_when: dict[str, Any] = {}
    for tk, tv in raw_when.items():
        tname = str(tk or "").strip().lower()
        if tname not in ALLOWED_TRIGGERS:
            raise ValueError(f"不支持的触发条件：{tname}（仅支持白名单：{', '.join(sorted(ALLOWED_TRIGGERS))}）")
        if tname in ("user_weather", "bot_weather"):
            cond = str(tv or "").strip().lower()
            if cond not in ALLOWED_WEATHER_CONDITIONS:
                raise ValueError(f"{tname} 条件非法：{cond}")
            clean_when[tname] = cond
        elif tname == "local_hour_range":
            if not isinstance(tv, (list, tuple)) or len(tv) != 2:
                raise ValueError("local_hour_range 必须是 [start_hour, end_hour]。")
            h0, h1 = int(tv[0]), int(tv[1])
            if not (0 <= h0 <= 23 and 0 <= h1 <= 23):
                raise ValueError("local_hour_range 小时必须在 0..23。")
            clean_when[tname] = [h0, h1]
        elif tname == "bot_room_kind":
            rk = str(tv or "").strip().lower()
            if rk not in ALLOWED_ROOM_KINDS:
                raise ValueError(f"bot_room_kind 非法：{rk}")
            clean_when[tname] = rk
        elif tname in ("arrive_wishlist", "lamp_toggled", "co_present_changed"):
            clean_when[tname] = bool(tv)
        elif tname == "sticky_note_added":
            au = str(tv or "any").strip().lower()
            if au not in ("user", "bot", "any"):
                au = "any"
            clean_when[tname] = au

    # Validate actions (`do`)
    raw_do = raw.get("do")
    if isinstance(raw_do, Mapping):
        raw_do = [raw_do]
    if not isinstance(raw_do, list) or not raw_do:
        raise ValueError("规则必须包含 1~4 条 do 安全动作。")
    if len(raw_do) > 4:
        raise ValueError("单条规则最多包含 4 个安全动作。")

    clean_do: list[dict[str, Any]] = []
    for idx, act in enumerate(raw_do):
        if not isinstance(act, Mapping):
            raise ValueError(f"do[{idx}] 必须是对象。")
        op = str(act.get("op") or act.get("action") or "").strip().lower()
        if op not in ALLOWED_ACTIONS:
            raise ValueError(f"不允许的规则动作：{op}（严禁外部请求/生图/刷屏发消息；仅支持 {', '.join(sorted(ALLOWED_ACTIONS))}）")
        for trig_key in clean_when:
            if (trig_key, op) in _DIRECT_LOOP_PAIRS:
                raise ValueError(f"检测到潜在死循环规则：触发器 {trig_key} 禁止直接执行动作 {op}。")

        if op == "set_lighting":
            clean_do.append({
                "op": op,
                "lamps_on": bool(act.get("lamps_on", True)),
                "curtain_open": bool(act.get("curtain_open", True)),
                "ambient_preset": sanitize_plain_text(act.get("ambient_preset") or "cozy_lamp", 24),
            })
        elif op == "set_soundscape":
            track = str(act.get("track") or "rain").strip().lower()
            if track not in ALLOWED_SOUNDSCAPE_TRACKS and track != "mute":
                raise ValueError(f"set_soundscape 音轨非法：{track}")
            clean_do.append({"op": op, "track": track, "playing": bool(act.get("playing", track != "mute"))})
        elif op == "add_sticky_note":
            txt = sanitize_plain_text(act.get("text") or "", 80)
            if not txt:
                raise ValueError("add_sticky_note 动作必须包含 text 文案。")
            tone = str(act.get("color_tone") or "warm").strip().lower()
            if tone not in ALLOWED_ACCENT_TONES:
                tone = "warm"
            clean_do.append({
                "op": op,
                "text": txt,
                "color_tone": tone,
                "anchor": sanitize_plain_text(act.get("anchor") or "desk", 24),
            })
        elif op == "trigger_atmosphere_fx":
            pt = str(act.get("particles") or "dust_motes").strip().lower()
            if pt not in ALLOWED_PARTICLE_KINDS:
                raise ValueError(f"trigger_atmosphere_fx 粒子类型非法：{pt}")
            dur = max(5, min(60, int(act.get("duration_sec", 15))))
            clean_do.append({"op": op, "particles": pt, "duration_sec": dur})
        elif op == "unlock_memory_prompt":
            ptxt = sanitize_plain_text(act.get("prompt_text") or "记下此刻的小瞬间", 80)
            clean_do.append({"op": op, "prompt_text": ptxt})
        elif op == "show_gentle_toast":
            msg = sanitize_plain_text(act.get("message") or "", 80)
            if not msg:
                raise ValueError("show_gentle_toast 必须包含 message。")
            clean_do.append({"op": op, "message": msg})

    return {
        "rule_id": rule_id,
        "name": name,
        "enabled": bool(raw.get("enabled", True)),
        "when": clean_when,
        "do": clean_do,
        "cooldown_minutes": cooldown_min,
        "last_fired_ts": float(raw.get("last_fired_ts") or 0.0),
        "author": "bot" if actor == "bot" else "user",
        "updated_at": str(raw.get("updated_at") or utc_now_iso()),
    }


def _hour_in_range(hour: int, h0: int, h1: int) -> bool:
    if h0 <= h1:
        return h0 <= hour <= h1
    # Overnight wrap (e.g. 23..5)
    return hour >= h0 or hour <= h1


def rule_matches_context(rule: Mapping[str, Any], event_ctx: Mapping[str, Any]) -> bool:
    when = rule.get("when")
    if not isinstance(when, Mapping) or not when:
        return False
    for tk, expected in when.items():
        if tk in ("user_weather", "bot_weather"):
            actual = str(event_ctx.get(tk) or "").strip().lower()
            if actual != expected:
                return False
        elif tk == "local_hour_range":
            actual_h = event_ctx.get("local_hour")
            if actual_h is None or not _hour_in_range(int(actual_h), int(expected[0]), int(expected[1])):
                return False
        elif tk == "bot_room_kind":
            if expected != "any":
                actual_rk = str(event_ctx.get("bot_room_kind") or "").strip().lower()
                if actual_rk != expected:
                    return False
        elif tk in ("arrive_wishlist", "lamp_toggled", "co_present_changed"):
            if event_ctx.get(tk) is None or bool(event_ctx.get(tk)) != bool(expected):
                return False
        elif tk == "sticky_note_added":
            actual_au = str(event_ctx.get("sticky_note_added") or "").strip().lower()
            if not actual_au:
                return False
            if expected != "any" and actual_au != expected:
                return False
        else:
            return False
    return True


def evaluate_rules(
    rules: list[dict[str, Any]],
    event_ctx: Mapping[str, Any],
    *,
    now_ts: float | None = None,
    dry_run: bool = False,
    from_rule_engine: bool = False,
) -> list[dict[str, Any]]:
    """Evaluate all enabled rules deterministically with anti-loop and >=30m cooldown enforcement."""
    if from_rule_engine:
        # Hard anti-reentrancy barrier: rule actions can NEVER re-trigger rules.
        return []
    now = time.time() if now_ts is None else float(now_ts)
    fired: list[dict[str, Any]] = []
    for rule in rules[:MAX_RULES_PER_WORLD]:
        if not isinstance(rule, dict) or not rule.get("enabled", True):
            continue
        cd_sec = max(MIN_RULE_COOLDOWN_MINUTES, int(rule.get("cooldown_minutes", 60))) * 60.0
        last_ts = float(rule.get("last_fired_ts") or 0.0)
        if not dry_run and last_ts > 0.0 and (now - last_ts) < cd_sec:
            continue
        if not rule_matches_context(rule, event_ctx):
            continue
        if not dry_run:
            rule["last_fired_ts"] = now
        fired.append({
            "rule_id": rule["rule_id"],
            "name": rule["name"],
            "dry_run": bool(dry_run),
            "actions": list(rule.get("do") or []),
            "fired_at": utc_now_iso(),
        })
    return fired
