"""Zero-Token Schedule-Driven Living Routine Engine.

Pure ``core/`` module: ZERO AstrBot imports, ZERO extra LLM calls!
Inspects ``private_companion``'s active schedule / activity / sleep status
snapshot and smoothly maps it to matching rooms & landmarks in the active
world while strictly respecting manual user overrides and cooldowns.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .routine_constants import (
    OUTING_KIND_TO_PLACE_KINDS,
    infer_indoor_category_from_text,
    infer_outdoor_kind_from_text,
    resolve_room_in_space,
)
from .sleep_sync import is_companion_sleeping
from .world_models import IndoorSpace, PlaceNode, RoomSpec, WeatherInfo, new_id

DEFAULT_MANUAL_COOLDOWN_SECONDS = 1800.0  # 30 minutes: never fight recent manual user actions
DEFAULT_ROUTINE_CHECK_INTERVAL_SECONDS = 30.0
DEFAULT_LOCAL_OUTING_RADIUS_KM = 35.0
_PAREN_SUFFIX_RE = re.compile(r"\s*[\(（]([^)）]*)[\)）]\s*")


def _normalize_city_name(city: str | None) -> str:
    raw = str(city or "").strip().lower()
    if raw.endswith("市") and len(raw) > 2:
        raw = raw[:-1]
    return raw


def _place_name_variants(name: str | None) -> list[str]:
    """Return canonical lowercase matching variants (full, stripped bilingual base, inner alias)."""
    raw = str(name or "").strip()
    if not raw:
        return []
    variants: list[str] = []
    full = raw.lower()
    if len(full) >= 2:
        variants.append(full)
    base = _PAREN_SUFFIX_RE.sub(" ", raw).strip()
    base_low = re.sub(r"\s+", " ", base).lower()
    if len(base_low) >= 2 and base_low not in variants:
        variants.append(base_low)
    for m in _PAREN_SUFFIX_RE.finditer(raw):
        inner = m.group(1).strip().lower()
        if len(inner) >= 3 and inner not in variants:
            variants.append(inner)
    return variants


def _is_same_city_or_nearby(
    origin: PlaceNode,
    candidate: PlaceNode,
    *,
    max_km: float = DEFAULT_LOCAL_OUTING_RADIUS_KM,
) -> bool:
    """Hard same-city or local-radius guardrail preventing bogus cross-city jumps."""
    if origin.place_id == candidate.place_id:
        return True
    c1 = _normalize_city_name(origin.city)
    c2 = _normalize_city_name(candidate.city)
    if c1 and c2 and c1 == c2:
        return True
    # Custom/canvas worlds with zeroed lat/lng are treated as one local world unless cities diverge sharply
    if origin.lat == 0.0 and origin.lng == 0.0 and candidate.lat == 0.0 and candidate.lng == 0.0:
        return _approx_km(origin, candidate) <= max_km
    return _approx_km(origin, candidate) <= max_km


def _explicit_schedule_cities(schedule_low: str, places: Sequence[PlaceNode]) -> set[str]:
    found: set[str] = set()
    for p in places:
        cn = _normalize_city_name(p.city)
        if len(cn) >= 2 and cn in schedule_low:
            found.add(cn)
    return found


def _matches_place_id(place_id: str, schedule_low: str) -> bool:
    pid = str(place_id or "").strip().lower()
    if len(pid) < 2 or not schedule_low:
        return False
    if ":" in pid or "_" in pid or "-" in pid:
        return pid in schedule_low
    return bool(re.search(rf"(?<![a-z0-9_:-]){re.escape(pid)}(?![a-z0-9_:-])", schedule_low))


@dataclass(frozen=True)
class RoutineIntent:
    """Normalized zero-token routine intent extracted from a companion snapshot."""

    category: str  # bedroom | music | studio | study | kitchen | living | bathroom | balcony | outing
    label: str
    schedule_text: str
    fingerprint: str
    prefer_outdoor: bool = False
    outing_kind: str = ""
    room_hint: str = ""
    structured: bool = False
    status_line: str = ""
    location_text: str = ""
    busy_text: str = ""
    calendar_title: str = ""
    from_host_live: bool = False


STRUCTURED_INDOOR_ROOM_CATEGORIES: frozenset[str] = frozenset({
    "bedroom",
    "study",
    "living",
    "kitchen",
    "balcony",
    "studio",
    "music",
    "bathroom",
})

STRUCTURED_OUTDOOR_ROOM_CATEGORIES: frozenset[str] = frozenset({
    "cafe",
    "outdoor",
    "transit",
})

STRUCTURED_ROOM_CATEGORIES: frozenset[str] = (
    STRUCTURED_INDOOR_ROOM_CATEGORIES
    | STRUCTURED_OUTDOOR_ROOM_CATEGORIES
    | frozenset({"other"})
)

STRUCTURED_OUTING_KINDS: frozenset[str] = frozenset({
    "stay_in",
    "errand",
    "walk",
    "cafe",
    "dining",
    "transit",
    "travel",
    "social",
})

_CATEGORY_DEFAULT_LABELS: dict[str, str] = {
    "bedroom": "休息睡眠",
    "music": "练琴与音乐",
    "studio": "创作与手作",
    "study": "学习与工作",
    "kitchen": "料理与茶歇",
    "bathroom": "洗漱沐浴",
    "balcony": "露台观景",
    "living": "客厅放松",
    "outing": "外出漫步",
    "cafe": "咖啡馆小憩",
    "outdoor": "外出漫步",
    "transit": "通勤出行",
}

_OUTING_KIND_TO_PLACE_KINDS: dict[str, tuple[str, ...]] = OUTING_KIND_TO_PLACE_KINDS


@dataclass(frozen=True)
class RoutineTarget:
    """Resolved target place and optional room for a smooth routine transition."""

    place: PlaceNode
    room: RoomSpec | None
    intent: RoutineIntent
    reason: str


_STRUCTURED_ROOM_ALIASES: dict[str, str] = {
    "living_room": "living",
    "lounge": "living",
    "piano_room": "music",
    "music_room": "music",
    "practice_room": "music",
    "dining_room": "kitchen",
    "dining": "kitchen",
    "tea_room": "kitchen",
    "terrace": "balcony",
    "atelier": "studio",
    "office": "study",
    "bath": "bathroom",
}

_TIMEZONE_POLICY_SNAPSHOT_KEYS: tuple[str, ...] = (
    "timezone_mode",
    "configured_mode",
    "mode_explicit",
    "user_timezone",
    "configured_role_timezone",
    "effective_role_timezone",
    "role_timezone",
    "is_cross_timezone",
    "effective_timezone",
    "planning_timezone",
)

_SLEEP_PHASES: frozenset[str] = frozenset({"sleep", "sleeping", "nap", "napping", "resting"})
_WIND_DOWN_PHASES: frozenset[str] = frozenset({"wind_down", "drowsy", "high_pressure", "tired"})
_WAKE_RECOVERY_PHASES: frozenset[str] = frozenset({"wake_recovery", "interrupted", "waking"})
_FOCUSED_PHASES: frozenset[str] = frozenset({"focused", "peak", "work", "study"})


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _shallow_copy_mapping(raw: Any, *, max_keys: int = 32) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for k, v in list(raw.items())[:max_keys]:
        if not isinstance(k, str):
            continue
        if v is None or isinstance(v, (bool, int, float, str)):
            out[k] = v
        elif isinstance(v, Mapping):
            out[k] = _shallow_copy_mapping(v, max_keys=max_keys)
        elif isinstance(v, (list, tuple)):
            out[k] = [
                x if (x is None or isinstance(x, (bool, int, float, str))) else _shallow_copy_mapping(x, max_keys=16)
                for x in list(v)[:16]
            ]
    return out


def _normalize_numeric_mood_axes(raw: Any) -> dict[str, float]:
    if not isinstance(raw, Mapping):
        return {}
    axes: dict[str, float] = {}
    for canonical, aliases in (
        ("joy", ("joy",)),
        ("anger", ("anger",)),
        ("sadness", ("sadness", "sorrow")),
        ("fear", ("fear",)),
    ):
        for key in aliases:
            num = _finite_float(raw.get(key))
            if num is not None:
                axes[canonical] = round(num, 2)
                break
    return axes


def _derive_body_clock_phase(body_clock: Mapping[str, Any], *, is_sleeping: bool) -> str:
    explicit = str(body_clock.get("phase") or "").strip().lower()
    if explicit:
        return explicit
    state = str(body_clock.get("state") or "").strip().lower()
    if is_sleeping or state == "sleeping":
        return "sleep"
    if state == "interrupted":
        return "wake_recovery"
    pressure = _finite_float(body_clock.get("sleep_pressure"))
    debt = _finite_float(body_clock.get("sleep_debt_minutes"))
    if (pressure is not None and pressure >= 75.0) or (debt is not None and debt >= 120.0):
        return "wind_down"
    awake_min = _finite_float(body_clock.get("awake_minutes"))
    if awake_min is not None and 0.0 <= awake_min < 45.0:
        return "wake_recovery"
    workload = _finite_float(body_clock.get("workload_score"))
    if workload is not None and workload >= 60.0:
        return "focused"
    if state == "awake" or body_clock.get("has_sleep_history") is True or awake_min is not None or pressure is not None:
        return "active"
    return ""


def _derive_dominant_mood_axis(mood_axes: Mapping[str, float]) -> str:
    if not mood_axes:
        return ""
    anger = mood_axes.get("anger", 1.0)
    sadness = mood_axes.get("sadness", 1.0)
    fear = mood_axes.get("fear", 1.0)
    joy = mood_axes.get("joy", 5.0)
    if anger >= 6.0 and anger >= max(sadness, fear):
        return "anger"
    if sadness >= 6.0 and sadness >= fear:
        return "sadness"
    if fear >= 6.0:
        return "fear"
    if joy >= 7.0:
        return "joy"
    return max(mood_axes.items(), key=lambda pair: pair[1])[0]


@dataclass(frozen=True)
class StructuredLifeSignals:
    """Plan-A structured life signals extracted from ``private_companion`` snapshots.

    Drives zero-keyword routine, room, and mood-energy resolution when connected to a
    Plan-A ``private_companion`` host. Pure stdlib, JSON-serializable via :meth:`to_dict`.
    """

    daily_outfit: dict[str, Any] = field(default_factory=dict)
    last_dream: dict[str, Any] = field(default_factory=dict)
    body_clock: dict[str, Any] = field(default_factory=dict)
    timezone_policy: dict[str, Any] = field(default_factory=dict)
    mood_axes: dict[str, float] = field(default_factory=dict)
    energy: float | None = None
    is_sleeping: bool = False
    sleep_state: str = ""
    body_clock_phase: str = ""
    dominant_mood_axis: str = ""

    def effective_is_sleeping(self) -> bool:
        return bool(
            self.is_sleeping
            or self.sleep_state == "sleeping"
            or self.body_clock_phase in _SLEEP_PHASES
            or str(self.body_clock.get("state") or "").strip().lower() == "sleeping"
        )

    def resolved_energy(self, default: float = 0.65) -> float:
        """Numeric energy in ``[0.05, 1.0]`` derived solely from structured numeric signals."""
        val = self.energy
        if val is None:
            bc_energy = _finite_float(self.body_clock.get("energy"))
            if bc_energy is not None:
                val = bc_energy / 100.0 if bc_energy > 1.5 else bc_energy
        if val is None:
            pressure = _finite_float(self.body_clock.get("sleep_pressure"))
            if pressure is not None:
                val = 1.0 - max(0.0, min(100.0, pressure)) / 120.0
        if val is None:
            val = float(default)
        else:
            val = val / 100.0 if val > 1.5 else val

        if self.body_clock_phase in _SLEEP_PHASES:
            val = min(val, 0.20)
        elif self.body_clock_phase in _WIND_DOWN_PHASES:
            val = min(val, 0.35)
        elif self.body_clock_phase in _WAKE_RECOVERY_PHASES:
            val = min(val, 0.50)

        if self.mood_axes:
            joy = self.mood_axes.get("joy", 5.0)
            distress = max(
                self.mood_axes.get("anger", 1.0),
                self.mood_axes.get("sadness", 1.0),
                self.mood_axes.get("fear", 1.0),
            )
            if distress >= 6.0:
                val = min(val, 0.38)
            elif joy >= 7.0 and distress <= 3.0 and self.body_clock_phase not in (_SLEEP_PHASES | _WIND_DOWN_PHASES):
                val = max(val, 0.78)
        return max(0.05, min(1.0, round(val, 3)))

    def outfit_structured_context(self) -> tuple[str, str]:
        """Return ``(room_category, outing_kind)`` strictly from structured ``daily_outfit`` enum fields."""
        if not self.daily_outfit:
            return "", ""
        raw_room = str(self.daily_outfit.get("room_category") or "").strip().lower()
        raw_room = _STRUCTURED_ROOM_ALIASES.get(raw_room, raw_room)
        if raw_room in STRUCTURED_INDOOR_ROOM_CATEGORIES:
            return raw_room, "stay_in"

        raw_outing = str(self.daily_outfit.get("outing_kind") or "").strip().lower()
        if raw_outing == "stay_in":
            return "", "stay_in"
        if raw_outing in STRUCTURED_OUTING_KINDS or raw_outing in _OUTING_KIND_TO_PLACE_KINDS:
            return "", raw_outing

        activities = self.daily_outfit.get("activities")
        if isinstance(activities, (list, tuple)):
            for item in activities:
                cand = ""
                if isinstance(item, str):
                    cand = item.strip().lower()
                elif isinstance(item, Mapping):
                    cand = str(item.get("outing_kind") or item.get("kind") or "").strip().lower()
                if cand and cand != "stay_in" and (cand in STRUCTURED_OUTING_KINDS or cand in _OUTING_KIND_TO_PLACE_KINDS):
                    return "", cand

        io_hint = str(self.daily_outfit.get("indoor_or_outdoor") or "").strip().lower()
        if io_hint == "outdoor":
            return "", "walk"
        if io_hint == "indoor":
            return "", "stay_in"
        return "", ""

    def preferred_indoor_category(self, *, local_hour: int | None = None) -> str:
        """Pick a natural indoor room category purely from structured signals (zero keyword lists)."""
        if self.effective_is_sleeping():
            return "bedroom"
        phase = self.body_clock_phase or _derive_body_clock_phase(self.body_clock, is_sleeping=False)
        energy = self.resolved_energy()
        dom = self.dominant_mood_axis or _derive_dominant_mood_axis(self.mood_axes)

        if phase in _WAKE_RECOVERY_PHASES:
            pressure = _finite_float(self.body_clock.get("sleep_pressure"))
            if pressure is not None and pressure >= 70.0:
                return "bedroom"
            if local_hour is not None and 6 <= local_hour < 11:
                return "kitchen"
            return "living"

        if phase in _WIND_DOWN_PHASES:
            if local_hour is None or local_hour >= 21 or local_hour < 6 or energy <= 0.30:
                return "bedroom"
            return "living"

        if dom in ("sadness", "fear") and self.mood_axes.get(dom, 0.0) >= 6.0:
            return "bedroom"
        if dom == "anger" and self.mood_axes.get("anger", 0.0) >= 6.0:
            return "balcony"
        if phase in _FOCUSED_PHASES:
            return "study"

        outfit_room, _ = self.outfit_structured_context()
        if outfit_room in STRUCTURED_INDOOR_ROOM_CATEGORIES:
            return outfit_room

        if local_hour is not None:
            if local_hour >= 23 or local_hour < 6:
                return "bedroom"
            if 6 <= local_hour < 9 or 12 <= local_hour < 14:
                return "kitchen"
            if 9 <= local_hour < 12:
                return "study"
            if 14 <= local_hour < 17:
                return "studio" if (self.mood_axes.get("joy", 0.0) >= 7.0 and energy >= 0.65) else "living"
            if 17 <= local_hour < 20:
                return "balcony" if energy >= 0.45 else "living"
            return "living"

        if self.mood_axes.get("joy", 0.0) >= 7.0 and energy >= 0.72:
            return "studio"
        if energy <= 0.35:
            return "bedroom"
        return "living"

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_outfit": dict(self.daily_outfit),
            "last_dream": dict(self.last_dream),
            "body_clock": dict(self.body_clock),
            "timezone_policy": dict(self.timezone_policy),
            "mood_axes": dict(self.mood_axes),
            "energy": self.energy,
            "is_sleeping": self.effective_is_sleeping(),
            "sleep_state": self.sleep_state,
            "body_clock_phase": self.body_clock_phase,
            "dominant_mood_axis": self.dominant_mood_axis,
        }


def extract_structured_life_signals(snapshot: Mapping[str, Any] | None) -> StructuredLifeSignals | None:
    """Extract Plan-A structured life signals from a ``private_companion`` snapshot.

    Uses the exact Plan-A ``get_companion_snapshot()`` field names:
    ``daily_outfit`` (or dict ``today_outfit``), ``last_dream``, ``body_clock``,
    ``timezone_policy``, and numeric ``mood_axes`` (top-level or under ``mood``).
    Returns ``None`` when no Plan-A structured signal is present so standalone /
    legacy callers stay on the legacy path unchanged.
    """
    if not isinstance(snapshot, Mapping):
        return None

    raw_outfit = snapshot.get("daily_outfit")
    if not (isinstance(raw_outfit, Mapping) and raw_outfit):
        alt_outfit = snapshot.get("today_outfit")
        raw_outfit = alt_outfit if isinstance(alt_outfit, Mapping) else {}
    daily_outfit = _shallow_copy_mapping(raw_outfit)

    last_dream = _shallow_copy_mapping(snapshot.get("last_dream"))
    body_clock = _shallow_copy_mapping(snapshot.get("body_clock"))

    raw_tz = snapshot.get("timezone_policy")
    if isinstance(raw_tz, Mapping) and raw_tz:
        timezone_policy = _shallow_copy_mapping(raw_tz)
    else:
        spread_tz = {
            k: snapshot[k]
            for k in _TIMEZONE_POLICY_SNAPSHOT_KEYS
            if k in snapshot and snapshot[k] not in (None, "")
        }
        timezone_policy = _shallow_copy_mapping(spread_tz) if (
            spread_tz.get("timezone_mode") or spread_tz.get("effective_role_timezone")
        ) else {}

    mood_obj = snapshot.get("mood") if isinstance(snapshot.get("mood"), Mapping) else {}
    mood_axes = (
        _normalize_numeric_mood_axes(snapshot.get("mood_axes"))
        or _normalize_numeric_mood_axes(mood_obj.get("mood_axes"))
        or _normalize_numeric_mood_axes(mood_obj.get("axes"))
    )

    if not (daily_outfit or last_dream or body_clock or timezone_policy or mood_axes):
        return None

    energy: float | None = None
    for cand in (snapshot.get("energy"), mood_obj.get("energy"), body_clock.get("energy")):
        num = _finite_float(cand)
        if num is not None:
            energy = round(max(0.0, min(1.0, num / 100.0 if num > 1.5 else num)), 3)
            break

    sleep_exec = snapshot.get("active_sleep_execution") if isinstance(snapshot.get("active_sleep_execution"), Mapping) else {}
    sleep_obj = snapshot.get("sleep") if isinstance(snapshot.get("sleep"), Mapping) else {}
    bc_state = str(body_clock.get("state") or "").strip().lower()
    is_sleeping = bool(
        bc_state == "sleeping"
        or sleep_exec.get("resting") is True
        or snapshot.get("is_sleeping") is True
        or sleep_obj.get("is_sleeping") is True
    )
    sleep_state = bc_state or ("sleeping" if is_sleeping else ("awake" if sleep_exec.get("resting") is False else ""))
    phase = _derive_body_clock_phase(body_clock, is_sleeping=is_sleeping)
    dominant_axis = _derive_dominant_mood_axis(mood_axes)

    return StructuredLifeSignals(
        daily_outfit=daily_outfit,
        last_dream=last_dream,
        body_clock=body_clock,
        timezone_policy=timezone_policy,
        mood_axes=mood_axes,
        energy=energy,
        is_sleeping=is_sleeping,
        sleep_state=sleep_state,
        body_clock_phase=phase,
        dominant_mood_axis=dominant_axis,
    )


# Deterministic keyword tables (Chinese + English) -> 0 tokens, 0 LLM calls.
_SLEEP_STATUS_TRUE: frozenset[str] = frozenset({
    "sleeping",
    "asleep",
    "sleep",
    "napping",
    "nap",
    "bedtime",
    "resting",
    "rest",
    "睡眠",
    "睡觉",
    "入睡",
    "午睡",
    "休眠",
})

_CATEGORY_RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "bedroom",
        "休息睡眠",
        (
            "睡觉", "入睡", "午睡", "小憩", "赖床", "就寝", "晚安", "睡眠", "休息", "补觉", "早睡",
            "sleep", "nap", "bedtime", "resting", "rest", "bedroom",
        ),
    ),
    (
        "music",
        "练琴与音乐",
        (
            "练琴", "钢琴", "弹琴", "作曲", "琴房", "演奏", "乐器", "吉他", "小提琴", "练声", "排练",
            "piano", "practice", "rehearse", "music room", "instrument",
        ),
    ),
    (
        "studio",
        "创作与手作",
        (
            "画画", "绘画", "素描", "插画", "水彩", "手作", "画室", "工作室", "创作", "手账", "做手工",
            "paint", "drawing", "sketch", "studio", "craft", "atelier",
        ),
    ),
    (
        "study",
        "学习与工作",
        (
            "学习", "读书", "看书", "阅读", "写字", "写作", "工作", "办公", "复习", "整理", "写代码",
            "书房", "自习", "作业", "备课", "日记",
            "study", "work", "reading", "read", "writing", "write", "homework", "desk", "office",
        ),
    ),
    (
        "kitchen",
        "料理与茶歇",
        (
            "做饭", "烹饪", "下厨", "早餐", "早饭", "午餐", "午饭", "晚餐", "晚饭", "吃饭", "用餐",
            "宵夜", "下午茶", "泡茶", "喝茶", "泡咖啡", "手冲", "咖啡时间", "烘焙", "甜点", "厨房", "餐厅",
            "cook", "cooking", "meal", "eat", "breakfast", "lunch", "dinner", "tea", "coffee", "bake", "kitchen", "dining",
        ),
    ),
    (
        "bathroom",
        "洗漱沐浴",
        (
            "洗澡", "泡澡", "洗漱", "淋浴", "沐浴", "护肤", "刷牙", "洗脸",
            "bath", "shower", "wash", "skincare",
        ),
    ),
    (
        "balcony",
        "露台观景",
        (
            "露台", "阳台", "吹风", "看星星", "观星", "看夕阳", "浇花", "晾衣服", "望远镜",
            "balcony", "terrace", "stargaze", "garden",
        ),
    ),
    (
        "living",
        "客厅放松",
        (
            "客厅", "沙发", "放松", "看电影", "追剧", "看剧", "听歌", "听音乐", "发呆", "晒太阳", "休闲",
            "living", "sofa", "relax", "movie", "chill", "lounge",
        ),
    ),
    (
        "outing",
        "外出漫步",
        (
            "外出", "出门", "散步", "逛街", "采风", "郊游", "出行", "逛逛", "公园", "咖啡馆", "书店",
            "海边", "海滩", "博物馆", "图书馆", "美术馆", "超市", "集市", "花店", "茶馆", "街头", "买菜",
            "outing", "walk", "stroll", "park", "cafe", "bookstore", "museum", "library", "beach", "market", "shopping",
        ),
    ),
)

_ROOM_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "bedroom": ("bedroom", "bed", "卧室", "寝室", "睡房", "卧房", "主卧", "休眠舱"),
    "music": ("music", "piano", "琴房", "音乐", "排练"),
    "studio": ("studio", "atelier", "art", "alchemy", "工作室", "画室", "工坊", "创作"),
    "study": ("study", "library", "office", "desk", "书房", "自习", "书斋", "办公", "阅览", "观测"),
    "kitchen": ("kitchen", "dining", "tea", "tea_room", "厨房", "餐厅", "茶室", "吧台", "餐厨"),
    "living": ("living", "lounge", "hall", "salon", "客厅", "起居", "大厅", "会客", "甲板", "舰桥"),
    "bathroom": ("bathroom", "bath", "浴室", "卫浴", "洗手间"),
    "balcony": ("balcony", "terrace", "courtyard", "garden", "露台", "阳台", "庭院", "花园", "观景"),
}

_ROOM_CATEGORY_FURNITURE: dict[str, tuple[str, ...]] = {
    "bedroom": ("bed",),
    "music": ("piano",),
    "studio": ("easel", "alchemy_desk"),
    "study": ("desk", "bookshelf"),
    "kitchen": ("kitchen_counter", "dining_table", "tea_table"),
    "living": ("sofa", "armchair", "rug"),
    "balcony": ("telescope", "plant"),
}

_OUTING_KIND_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cafe", ("咖啡馆", "咖啡", "甜品", "下午茶", "cafe", "coffee")),
    ("bookstore", ("书店", "旧书", "买书", "bookstore", "bookshop")),
    ("library", ("图书馆", "阅览", "library")),
    ("park", ("公园", "散步", "植物园", "花园", "湖边", "park", "walk", "stroll")),
    ("teahouse", ("茶馆", "茶楼", "茶社", "teahouse")),
    ("beach", ("海边", "海滩", "灯塔", "海岸", "码头", "beach", "harbor", "coast")),
    ("museum", ("博物馆", "美术馆", "展览", "画展", "museum", "gallery")),
    ("market", ("超市", "集市", "逛街", "买菜", "商店街", "花店", "market", "shopping")),
    ("studio", ("画室", "工作室", "排练厅", "琴行", "studio")),
)


def _normalize_room_hint_value(raw_hint: Any) -> tuple[str, str]:
    """Extract ``(room_value, mood_or_note)`` from structured ``<pc_meta>`` ``room_hint``."""
    if isinstance(raw_hint, Mapping):
        room_val = str(
            raw_hint.get("room")
            or raw_hint.get("room_id")
            or raw_hint.get("room_category")
            or raw_hint.get("room_name")
            or ""
        ).strip()
        note_val = str(raw_hint.get("surprise") or raw_hint.get("activity") or "").strip()
        return room_val, note_val
    if isinstance(raw_hint, str):
        return raw_hint.strip(), ""
    return "", ""


def _resolve_hint_to_category(room_val: str, *, bypass_keywords: bool = False) -> tuple[str, bool, str]:
    """Map an explicit ``room_hint`` string to ``(category, prefer_outdoor, outing_kind)``."""
    low = str(room_val or "").strip().lower()
    if not low:
        return "", False, ""
    if low in STRUCTURED_INDOOR_ROOM_CATEGORIES:
        return low, False, ""
    if low in _STRUCTURED_ROOM_ALIASES:
        return _STRUCTURED_ROOM_ALIASES[low], False, ""
    if low == "cafe":
        return "outing", True, "cafe"
    if low == "transit":
        return "outing", True, "transit"
    if low in ("outdoor", "outing", "outside"):
        return "outing", True, "walk"
    if bypass_keywords:
        # Custom room_id/name on the structured path stays indoors and matches structurally by room_hint.
        return "living", False, ""
    if low in ("外出", "出门", "户外"):
        return "outing", True, "walk"
    if any(tok in low for tok in ("咖啡馆", "cafe", "coffee shop")):
        return "outing", True, "cafe"
    for cat, kws in _ROOM_CATEGORY_KEYWORDS.items():
        if any(k in low for k in kws):
            return cat, False, ""
    # Non-empty custom room name/id (e.g. "sunny_nook" / "琴房二楼") -> stay indoors & match by room_hint!
    return "living", False, ""


def _extract_host_live_context(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Extract authoritative CEP v1 host life context (``role_state`` + ``active_calendar_item``)."""
    rs = snapshot.get("role_state") if isinstance(snapshot.get("role_state"), Mapping) else {}
    act_cal = snapshot.get("active_calendar_item") if isinstance(snapshot.get("active_calendar_item"), Mapping) else {}
    location = str(
        rs.get("location")
        or snapshot.get("role_state_location")
        or act_cal.get("location")
        or act_cal.get("place_hint")
        or ""
    ).strip()
    busy = str(rs.get("busy") or snapshot.get("role_state_busy") or "").strip()
    cal_id = str(act_cal.get("id") or act_cal.get("slot_id") or "").strip()
    cal_title = str(act_cal.get("title") or "").strip()
    cal_detail = str(act_cal.get("detail") or "").strip()
    cal_presence = str(act_cal.get("presence") or "").strip()
    mood_summary = str(rs.get("mood_summary") or "").strip()
    has_signal = bool(location or busy or cal_title or cal_detail or cal_presence)
    return {
        "has_signal": has_signal,
        "location": location[:120],
        "busy": busy[:240],
        "cal_id": cal_id[:64],
        "cal_title": cal_title[:120],
        "cal_detail": cal_detail[:240],
        "cal_presence": cal_presence[:80],
        "mood_summary": mood_summary[:240],
    }


def _concise_busy_label(busy: str, max_len: int = 40) -> str:
    txt = str(busy or "").strip()
    if not txt:
        return ""
    for sep in ("。", "；", ";", "，", ","):
        if sep in txt:
            head = txt.split(sep, 1)[0].strip()
            if 4 <= len(head) <= max_len:
                return head
    return txt[:max_len]


def classify_routine_intent(
    snapshot: Mapping[str, Any] | None,
    *,
    structured: StructuredLifeSignals | None = None,
) -> RoutineIntent | None:
    """Map a companion snapshot to a ``RoutineIntent`` (0 LLM calls).

    When ``structured`` (:class:`StructuredLifeSignals`) is supplied (connected Plan-A path),
    ALL 6 legacy keyword word-lists are completely bypassed and intent is resolved solely
    from structured enums, ``body_clock`` phase, numeric ``mood_axes``, and ``daily_outfit``.
    When ``structured is None``, legacy behavior is preserved verbatim.
    """
    if not isinstance(snapshot, Mapping):
        if structured is None:
            return None
        snapshot = {}

    use_structured = structured is not None
    sleep_status = str(snapshot.get("sleep_status") or "").strip().lower()
    if use_structured:
        is_sleeping = bool(is_companion_sleeping(snapshot) or structured.effective_is_sleeping())
    else:
        is_sleeping = is_companion_sleeping(snapshot) or (sleep_status in _SLEEP_STATUS_TRUE)

    def _text_of(val: Any) -> str:
        if isinstance(val, Mapping):
            return str(
                val.get("title") or val.get("label") or val.get("name") or val.get("activity") or val.get("detail") or ""
            ).strip()
        return str(val or "").strip()

    raw_parts = [
        _text_of(snapshot.get("active_schedule")),
        _text_of(snapshot.get("schedule_title")),
        _text_of(snapshot.get("current_activity")),
        _text_of(snapshot.get("schedule_location")),
    ]
    schedule_text = " · ".join(p for p in raw_parts if p).strip()
    slot_id = str(snapshot.get("schedule_slot_id") or "").strip()

    if is_sleeping:
        label = schedule_text or "安静休息中"
        fp = f"sleep|{slot_id}|{sleep_status or (structured.sleep_state if use_structured else '')}|{schedule_text[:48]}"
        return RoutineIntent(
            category="bedroom",
            label=label[:64],
            schedule_text=schedule_text or "睡眠中",
            fingerprint=fp,
            prefer_outdoor=False,
            structured=True,
        )

    # Extract structured enums (checking top-level and optional nested schedule/activity dicts)
    nested_sched = snapshot.get("active_schedule") if isinstance(snapshot.get("active_schedule"), Mapping) else {}
    nested_act = snapshot.get("current_activity") if isinstance(snapshot.get("current_activity"), Mapping) else {}

    raw_room_hint = (
        snapshot.get("room_hint")
        or nested_sched.get("room_hint")
        or nested_act.get("room_hint")
    )
    hint_room, hint_note = _normalize_room_hint_value(raw_room_hint)

    raw_room_cat = str(
        snapshot.get("room_category")
        or nested_sched.get("room_category")
        or nested_act.get("room_category")
        or ""
    ).strip().lower()
    raw_outing_kind = str(
        snapshot.get("outing_kind")
        or nested_sched.get("outing_kind")
        or nested_act.get("outing_kind")
        or ""
    ).strip().lower()

    # 1. Authoritative structured room_hint (freshest Main LLM <pc_meta> turn hint)
    if hint_room:
        hint_cat, hint_outdoor, hint_ok = _resolve_hint_to_category(hint_room, bypass_keywords=use_structured)
        if hint_cat:
            eff_ok = raw_outing_kind if raw_outing_kind and raw_outing_kind != "stay_in" else hint_ok
            lbl = (hint_note or schedule_text or _CATEGORY_DEFAULT_LABELS.get(hint_cat, hint_room))[:64]
            fp = f"hint:{hint_cat}|{hint_room.lower()[:32]}|{eff_ok}|{slot_id}"
            return RoutineIntent(
                category=hint_cat,
                label=lbl,
                schedule_text=(schedule_text or hint_note or hint_room)[:120],
                fingerprint=fp,
                prefer_outdoor=hint_outdoor,
                outing_kind=eff_ok,
                room_hint=hint_room,
                structured=True,
            )

    # 2. Authoritative structured room_category enum (replaces brittle _CATEGORY_RULES!)
    if raw_room_cat in STRUCTURED_INDOOR_ROOM_CATEGORIES:
        eff_ok = "stay_in" if raw_outing_kind == "stay_in" else raw_outing_kind
        lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(raw_room_cat, raw_room_cat))[:64]
        fp = f"enum:{raw_room_cat}|{eff_ok}|{slot_id}|{schedule_text[:48]}"
        return RoutineIntent(
            category=raw_room_cat,
            label=lbl,
            schedule_text=(schedule_text or _CATEGORY_DEFAULT_LABELS.get(raw_room_cat, raw_room_cat))[:120],
            fingerprint=fp,
            prefer_outdoor=False,
            outing_kind=eff_ok,
            structured=True,
        )

    if raw_room_cat in STRUCTURED_OUTDOOR_ROOM_CATEGORIES:
        if raw_outing_kind and raw_outing_kind != "stay_in":
            eff_ok = raw_outing_kind
        elif raw_room_cat == "cafe":
            eff_ok = "cafe"
        elif raw_room_cat == "transit":
            eff_ok = "transit"
        else:
            eff_ok = "walk"
        lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(raw_room_cat, "外出漫步"))[:64]
        fp = f"enum:outing|{raw_room_cat}|{eff_ok}|{slot_id}|{schedule_text[:48]}"
        return RoutineIntent(
            category="outing",
            label=lbl,
            schedule_text=(schedule_text or lbl)[:120],
            fingerprint=fp,
            prefer_outdoor=True,
            outing_kind=eff_ok,
            structured=True,
        )

    # 3. Authoritative structured outing_kind enum (when room_category is absent or "other")
    if raw_outing_kind:
        if raw_outing_kind == "stay_in":
            if use_structured:
                indoor_cat = structured.preferred_indoor_category()
            else:
                low_txt = schedule_text.lower()
                indoor_cat = "living"
                for cat, _dl, kws in _CATEGORY_RULES:
                    if cat == "outing":
                        continue
                    if any(kw in low_txt for kw in kws):
                        indoor_cat = cat
                        break
            lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(indoor_cat, "宅家放松"))[:64]
            fp = f"enum:stay_in|{indoor_cat}|{slot_id}|{schedule_text[:48]}"
            return RoutineIntent(
                category=indoor_cat,
                label=lbl,
                schedule_text=(schedule_text or lbl)[:120],
                fingerprint=fp,
                prefer_outdoor=False,
                outing_kind="stay_in",
                structured=True,
            )
        if raw_outing_kind in STRUCTURED_OUTING_KINDS or raw_outing_kind in _OUTING_KIND_TO_PLACE_KINDS:
            lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(raw_outing_kind, "外出漫步"))[:64]
            fp = f"enum:outing|{raw_outing_kind}|{slot_id}|{schedule_text[:48]}"
            return RoutineIntent(
                category="outing",
                label=lbl,
                schedule_text=(schedule_text or lbl)[:120],
                fingerprint=fp,
                prefer_outdoor=True,
                outing_kind=raw_outing_kind,
                structured=True,
            )

    # 3a. Authoritative CEP v1 host live context (role_state.location / busy / active_calendar_item)
    #     Runs EVEN when use_structured=True: structured signals provide mood/body-clock baseline
    #     and NEVER mask explicit host location, active calendar item, or room semantics!
    host_ctx = _extract_host_live_context(snapshot)
    if host_ctx["has_signal"]:
        h_loc = host_ctx["location"]
        h_title = host_ctx["cal_title"]
        h_presence = host_ctx["cal_presence"]
        h_detail = host_ctx["cal_detail"]
        h_busy = host_ctx["busy"]
        h_slot = host_ctx["cal_id"] or slot_id

        inferred_indoor = infer_indoor_category_from_text(h_loc, h_title, h_presence, h_detail, h_busy)
        inferred_outdoor = "" if inferred_indoor else infer_outdoor_kind_from_text(h_loc, h_title, h_presence)

        if inferred_indoor:
            eff_cat = inferred_indoor
            prefer_out = False
            eff_ok = ""
        elif inferred_outdoor:
            eff_cat = "outing"
            prefer_out = True
            eff_ok = inferred_outdoor
        elif use_structured:
            eff_cat = structured.preferred_indoor_category()
            prefer_out = False
            eff_ok = ""
        else:
            eff_cat = "living"
            prefer_out = False
            eff_ok = ""

        label = (
            h_title
            or h_presence
            or _concise_busy_label(h_busy)
            or schedule_text
            or _CATEGORY_DEFAULT_LABELS.get(eff_cat, "日常活动中")
        )[:64]
        status_text = (
            h_busy
            or h_detail
            or (f"{h_title} · {h_presence}" if (h_title and h_presence and h_presence not in h_title) else (h_title or h_presence))
        )[:160]
        combined_text = " · ".join(p for p in (h_loc, h_title, h_presence, h_detail, h_busy) if p)[:240]
        fp = f"host:{eff_cat}|{h_slot}|{h_loc[:32]}|{h_title[:32]}|{h_busy[:24]}"
        return RoutineIntent(
            category=eff_cat,
            label=label,
            schedule_text=combined_text or label,
            fingerprint=fp,
            prefer_outdoor=prefer_out,
            outing_kind=eff_ok,
            room_hint=h_loc[:120],
            structured=use_structured,
            status_line=status_text,
            location_text=h_loc[:120],
            busy_text=h_busy[:240],
            calendar_title=h_title[:120],
            from_host_live=True,
        )

    # 3b. Connected Plan-A structured path: explicit indoor activity semantics first (without touching
    #     Plan-A legacy word-lists), then body_clock / mood_axes / daily_outfit baseline.
    if use_structured:
        if schedule_text:
            explicit_indoor_cat = infer_indoor_category_from_text(schedule_text)
            if explicit_indoor_cat:
                lbl = schedule_text[:64] or _CATEGORY_DEFAULT_LABELS.get(explicit_indoor_cat, explicit_indoor_cat)
                fp = f"structured_sem:{explicit_indoor_cat}|{slot_id}|{schedule_text[:48]}"
                return RoutineIntent(
                    category=explicit_indoor_cat,
                    label=lbl,
                    schedule_text=schedule_text[:120],
                    fingerprint=fp,
                    prefer_outdoor=False,
                    structured=True,
                    calendar_title=schedule_text[:120],
                    from_host_live=True,
                )
        outfit_room, outfit_outing = structured.outfit_structured_context()
        phase = structured.body_clock_phase or _derive_body_clock_phase(structured.body_clock, is_sleeping=False)
        energy = structured.resolved_energy()
        if (
            outfit_outing
            and outfit_outing != "stay_in"
            and phase not in (_SLEEP_PHASES | _WIND_DOWN_PHASES | _WAKE_RECOVERY_PHASES)
            and energy >= 0.45
        ):
            lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(outfit_outing, "外出漫步"))[:64]
            fp = f"structured:outing|{outfit_outing}|{phase}|{slot_id}"
            return RoutineIntent(
                category="outing",
                label=lbl,
                schedule_text=(schedule_text or lbl)[:120],
                fingerprint=fp,
                prefer_outdoor=True,
                outing_kind=outfit_outing,
                structured=True,
            )
        if phase or structured.mood_axes or outfit_room or structured.daily_outfit or structured.last_dream:
            indoor_cat = outfit_room or structured.preferred_indoor_category()
            lbl = (schedule_text or _CATEGORY_DEFAULT_LABELS.get(indoor_cat, indoor_cat))[:64]
            dom = structured.dominant_mood_axis or _derive_dominant_mood_axis(structured.mood_axes)
            fp = f"structured:{indoor_cat}|{phase}|{dom}|{slot_id}"
            return RoutineIntent(
                category=indoor_cat,
                label=lbl,
                schedule_text=(schedule_text or lbl)[:120],
                fingerprint=fp,
                prefer_outdoor=False,
                outing_kind="stay_in" if outfit_outing == "stay_in" else "",
                structured=True,
            )
        return None

    if not schedule_text:
        return None

    # 4. Offline degraded keyword fallback (ONLY when structured is None and no structured enum was supplied)
    low = schedule_text.lower()
    for category, default_label, keywords in _CATEGORY_RULES:
        if any(kw in low for kw in keywords):
            fp = f"{category}|{slot_id}|{schedule_text[:64]}"
            return RoutineIntent(
                category=category,
                label=schedule_text[:64] or default_label,
                schedule_text=schedule_text[:120],
                fingerprint=fp,
                prefer_outdoor=(category == "outing"),
                structured=False,
            )
    return None


def _score_room_for_category(
    room: RoomSpec,
    category: str,
    schedule_low: str,
    *,
    room_hint: str = "",
    structured: bool = False,
    bypass_keywords: bool = False,
) -> int:
    score = 0
    r_kind = (room.kind or "").strip().lower()
    r_name = (room.name or "").strip().lower()
    r_id = (room.room_id or "").strip().lower()

    hint_low = str(room_hint or "").strip().lower()
    if hint_low:
        if hint_low == r_id or (r_name and hint_low == r_name):
            score += 150
        elif (r_name and (hint_low in r_name or r_name in hint_low)) or (r_id and hint_low in r_id):
            score += 110

    if not structured and not bypass_keywords and r_name and r_name in schedule_low:
        score += 100

    if bypass_keywords:
        canon_kind = _STRUCTURED_ROOM_ALIASES.get(r_kind, r_kind)
        canon_id = _STRUCTURED_ROOM_ALIASES.get(r_id, r_id)
        if canon_kind == category:
            score += 50
        elif canon_id == category:
            score += 40
    else:
        cat_keys = _ROOM_CATEGORY_KEYWORDS.get(category, ())
        if r_kind == category or r_kind in cat_keys:
            score += 50
        if any(k in r_name or k in r_id for k in cat_keys):
            score += 35

    furn_types = {
        str(item.get("type") or "").strip().lower()
        for item in (room.furniture or [])
        if isinstance(item, Mapping)
    }
    preferred_furn = _ROOM_CATEGORY_FURNITURE.get(category, ())
    if furn_types.intersection(preferred_furn):
        score += 28

    # Reasonable secondary fallbacks (e.g. practice/study -> studio or study -> living)
    if score == 0:
        if category == "music" and (r_kind in ("studio", "study", "living") or "piano" in furn_types):
            score += 12
        elif category == "studio" and r_kind in ("study", "music"):
            score += 12
        elif category == "study" and r_kind in ("studio", "bedroom"):
            score += 10
        elif category == "kitchen" and r_kind == "living":
            score += 8
    return score


def _find_home_place(places: Sequence[PlaceNode]) -> PlaceNode | None:
    for p in places:
        if (p.kind or "").strip().lower() == "home" or p.fog_state == "home":
            return p
    for p in places:
        if p.indoor_space_id:
            return p
    return places[0] if places else None


def resolve_routine_target(
    intent: RoutineIntent,
    *,
    places: Sequence[PlaceNode],
    indoor_spaces: Sequence[IndoorSpace],
    current_place: PlaceNode,
    current_room_id: str | None = None,
    structured: StructuredLifeSignals | None = None,
) -> RoutineTarget | None:
    """Resolve a ``RoutineIntent`` onto an existing place/room in the active world.

    When ``structured`` (:class:`StructuredLifeSignals`) is supplied, room and outing
    scoring bypasses ``_ROOM_CATEGORY_KEYWORDS`` and ``_OUTING_KIND_KEYWORDS`` completely.
    """
    if not places:
        return None

    use_structured = structured is not None
    schedule_low = (intent.schedule_text or "").lower()
    space_by_id = {sp.space_id: sp for sp in indoor_spaces}
    mobile_base = next((sp for sp in indoor_spaces if sp.is_mobile_base), None)

    def _space_for(place: PlaceNode) -> IndoorSpace | None:
        if place.indoor_space_id and place.indoor_space_id in space_by_id:
            return space_by_id[place.indoor_space_id]
        return mobile_base

    def _best_room_for_place(place: PlaceNode) -> RoomSpec | None:
        sp = _space_for(place)
        if not (sp and sp.rooms):
            return None
        scored = sorted(
            (
                (
                    _score_room_for_category(
                        rm,
                        intent.category,
                        schedule_low,
                        room_hint=intent.room_hint,
                        structured=intent.structured or use_structured,
                        bypass_keywords=use_structured,
                    ),
                    idx,
                    rm,
                )
                for idx, rm in enumerate(sp.rooms)
            ),
            key=lambda t: (-t[0], t[1]),
        )
        return scored[0][2] if scored[0][0] > 0 else sp.rooms[0]

    # 0a. Authoritative host live location / active calendar room resolution
    #     Matches location_text -> PlaceNode + IndoorSpace.rooms[] directly (e.g. "公寓琴房" -> piano_room).
    if intent.from_host_live or intent.location_text or intent.busy_text or intent.calendar_title:
        loc_low = (intent.location_text or "").strip().lower()
        title_txt = intent.calendar_title or intent.label
        detail_txt = intent.schedule_text
        busy_txt = intent.busy_text

        # First: try matching explicit place name/id inside role_state.location
        if loc_low:
            loc_place_matches: list[tuple[int, PlaceNode]] = []
            for p in places:
                matched_len = 0
                if _matches_place_id(p.place_id, loc_low):
                    matched_len = max(matched_len, len(p.place_id) + 10)
                for v in _place_name_variants(p.name):
                    if v in loc_low:
                        matched_len = max(matched_len, len(v))
                if matched_len >= 2:
                    priority = matched_len * 10
                    if p.place_id == current_place.place_id:
                        priority += 30
                    elif _is_same_city_or_nearby(current_place, p):
                        priority += 15
                    loc_place_matches.append((priority, p))
            if loc_place_matches:
                loc_place_matches.sort(key=lambda item: (-item[0], item[1].place_id))
                chosen_place = loc_place_matches[0][1]
                chosen_room: RoomSpec | None = None
                if chosen_place.indoor_space_id and chosen_place.indoor_space_id in space_by_id:
                    sp_chosen = space_by_id[chosen_place.indoor_space_id]
                    chosen_room = resolve_room_in_space(
                        sp_chosen,
                        location_text=intent.location_text,
                        title_text=title_txt,
                        detail_text=detail_txt,
                        busy_text=busy_txt,
                        category=intent.category,
                    )
                    if chosen_room is None:
                        chosen_room = _best_room_for_place(chosen_place)
                return RoutineTarget(
                    place=chosen_place,
                    room=chosen_room,
                    intent=intent,
                    reason=(
                        f"host_location_room:{chosen_place.place_id}:{chosen_room.room_id}"
                        if chosen_room is not None
                        else f"host_location:{chosen_place.place_id}"
                    ),
                )

        # Second: if indoor intent (not prefer_outdoor), resolve room inside home/current indoor space
        if not intent.prefer_outdoor:
            home_place_live = _find_home_place(places)
            live_indoor_places: list[PlaceNode] = []
            # Prefer home_place first when current_place isn't home and host signals a home room (e.g. piano_room)
            if current_place.indoor_space_id and current_place.indoor_space_id in space_by_id:
                live_indoor_places.append(current_place)
            if (
                home_place_live is not None
                and home_place_live.indoor_space_id
                and home_place_live.indoor_space_id in space_by_id
                and home_place_live.place_id not in {p.place_id for p in live_indoor_places}
                and _is_same_city_or_nearby(current_place, home_place_live)
            ):
                live_indoor_places.append(home_place_live)
            for p in places:
                if (
                    p.indoor_space_id
                    and p.indoor_space_id in space_by_id
                    and p.place_id not in {cp.place_id for cp in live_indoor_places}
                    and _is_same_city_or_nearby(current_place, p)
                ):
                    live_indoor_places.append(p)
            for cp in live_indoor_places:
                sp_cp = space_by_id[cp.indoor_space_id]  # type: ignore[index]
                rm_hit = resolve_room_in_space(
                    sp_cp,
                    location_text=intent.location_text,
                    title_text=title_txt,
                    detail_text=detail_txt,
                    busy_text=busy_txt,
                    category=intent.category,
                )
                if rm_hit is not None:
                    return RoutineTarget(
                        place=cp,
                        room=rm_hit,
                        intent=intent,
                        reason=f"host_room:{cp.place_id}:{rm_hit.room_id}",
                    )

    # When structured indoor routing is authoritative (e.g. room_category="bedroom" on
    # "不想去咖啡馆，在卧室看书"), NEVER let raw substring landmark matches hijack to a café!
    allow_prose_landmark_scan = not ((intent.structured or use_structured) and not intent.prefer_outdoor)

    # 0. Exact canonical place_id match in schedule text (highest precision!)
    if allow_prose_landmark_scan:
        for p in places:
            if _matches_place_id(p.place_id, schedule_low):
                return RoutineTarget(
                    place=p,
                    room=_best_room_for_place(p),
                    intent=intent,
                    reason=f"place_id_match:{p.place_id}",
                )

        # 1. Normalized landmark name / base CJK / parenthetical alias match (prefer current/same-city!)
        name_matches: list[tuple[int, PlaceNode]] = []
        for p in places:
            variants = _place_name_variants(p.name)
            matched_len = max((len(v) for v in variants if v in schedule_low), default=0)
            if matched_len >= 2:
                priority = matched_len * 10
                if p.place_id == current_place.place_id:
                    priority += 50
                elif _is_same_city_or_nearby(current_place, p):
                    priority += 25
                name_matches.append((priority, p))
        if name_matches:
            name_matches.sort(key=lambda item: (-item[0], item[1].place_id))
            chosen = name_matches[0][1]
            return RoutineTarget(
                place=chosen,
                room=_best_room_for_place(chosen),
                intent=intent,
                reason=f"landmark_match:{chosen.name}",
            )

    # 2. Outing intent -> strict same-city / <=35km filter (unless schedule explicitly names another city)
    if intent.prefer_outdoor:
        desired_kinds: list[str] = []
        eff_outing_kind = intent.outing_kind
        if not eff_outing_kind and use_structured:
            _, outfit_outing = structured.outfit_structured_context()
            if outfit_outing and outfit_outing != "stay_in":
                eff_outing_kind = outfit_outing
        if eff_outing_kind:
            for mapped_k in _OUTING_KIND_TO_PLACE_KINDS.get(eff_outing_kind, (eff_outing_kind,)):
                if mapped_k not in desired_kinds:
                    desired_kinds.append(mapped_k)
        if not use_structured and (not intent.structured or not desired_kinds):
            for kind_name, kws in _OUTING_KIND_KEYWORDS:
                if any(kw in schedule_low for kw in kws) and kind_name not in desired_kinds:
                    desired_kinds.append(kind_name)
        if use_structured and not desired_kinds:
            desired_kinds.extend(("park", "cafe", "plaza", "landmark"))

        explicit_cities = _explicit_schedule_cities(schedule_low, places)
        non_home = [p for p in places if (p.kind or "").strip().lower() != "home"]
        base_pool = non_home or list(places)
        if explicit_cities:
            candidates = [p for p in base_pool if _normalize_city_name(p.city) in explicit_cities]
        else:
            candidates = [p for p in base_pool if _is_same_city_or_nearby(current_place, p)]
        if not candidates:
            return None

        def _score_outing_place(p: PlaceNode) -> int:
            p_kind = (p.kind or "").strip().lower()
            sc = 0
            if p_kind in desired_kinds:
                sc += 60
            if use_structured:
                p_tags = {str(t or "").strip().lower() for t in (p.tags or [])}
                if p_tags.intersection(desired_kinds):
                    sc += 25
                return sc
            p_text = f"{p.name} {p.subtitle} {p.summary} {' '.join(p.tags or [])}".lower()
            for dk in desired_kinds:
                if dk in p_text:
                    sc += 25
            for _kn, kws in _OUTING_KIND_KEYWORDS:
                for kw in kws:
                    if kw in schedule_low and kw in p_text:
                        sc += 30
            return sc

        current_outing_score = _score_outing_place(current_place) if current_place in candidates else 0
        best_place: PlaceNode | None = None
        best_score = -1
        for p in candidates:
            sc = _score_outing_place(p)
            # Never penalize staying when current_place already satisfies the outing intent!
            if current_outing_score > 0:
                if p.place_id == current_place.place_id:
                    sc += 2
            elif p.place_id != current_place.place_id:
                sc += 5
            if sc > best_score:
                best_score = sc
                best_place = p

        if best_place is not None and (best_score > 0 or best_place.place_id != current_place.place_id):
            sp = _space_for(best_place)
            room = sp.rooms[0] if (sp and sp.rooms and best_place.indoor_space_id) else None
            return RoutineTarget(
                place=best_place,
                room=room,
                intent=intent,
                reason=f"outing:{best_place.kind or 'landmark'}",
            )
        return None

    # 3. Indoor room category -> prefer current indoor space or same-city indoor spaces (never cross-city auto-fly)
    home_place = _find_home_place(places)
    explicit_cities = _explicit_schedule_cities(schedule_low, places)
    candidate_places: list[PlaceNode] = []
    if current_place.indoor_space_id and current_place.indoor_space_id in space_by_id:
        candidate_places.append(current_place)
    if (
        home_place is not None
        and home_place.place_id not in {p.place_id for p in candidate_places}
        and (
            _is_same_city_or_nearby(current_place, home_place)
            or (_normalize_city_name(home_place.city) in explicit_cities)
        )
    ):
        candidate_places.append(home_place)
    for p in places:
        if p.indoor_space_id and p.place_id not in {cp.place_id for cp in candidate_places}:
            if _is_same_city_or_nearby(current_place, p) or (_normalize_city_name(p.city) in explicit_cities):
                candidate_places.append(p)

    best_match: tuple[int, PlaceNode, RoomSpec] | None = None
    for cp in candidate_places:
        sp = _space_for(cp)
        if sp is None or not sp.rooms:
            continue
        for rm in sp.rooms:
            sc = _score_room_for_category(
                rm,
                intent.category,
                schedule_low,
                room_hint=intent.room_hint,
                structured=intent.structured or use_structured,
                bypass_keywords=use_structured,
            )
            if sc <= 0:
                continue
            # Slight bonus for staying at current place (smooth indoor walk instead of jumping places)
            if cp.place_id == current_place.place_id:
                sc += 6
            if best_match is None or sc > best_match[0]:
                best_match = (sc, cp, rm)

    if best_match is not None:
        _sc, target_place, target_room = best_match
        return RoutineTarget(
            place=target_place,
            room=target_room,
            intent=intent,
            reason=f"indoor_room:{intent.category}",
        )

    # Fallback: if sleeping and no bedroom-tagged room was found, return to home place
    if intent.category == "bedroom" and home_place is not None:
        sp = _space_for(home_place)
        rm = sp.rooms[0] if (sp and sp.rooms) else None
        return RoutineTarget(
            place=home_place,
            room=rm,
            intent=intent,
            reason="sleep_return_home",
        )

    return None


class LivingRoutineEngine:
    """Stateful zero-token coordinator guarding manual overrides, cooldowns, and dedup."""

    def __init__(
        self,
        *,
        manual_cooldown_seconds: float = DEFAULT_MANUAL_COOLDOWN_SECONDS,
        check_interval_seconds: float = DEFAULT_ROUTINE_CHECK_INTERVAL_SECONDS,
    ) -> None:
        self.manual_cooldown_seconds = max(0.0, float(manual_cooldown_seconds))
        self.check_interval_seconds = max(0.0, float(check_interval_seconds))
        self._manual_override_until: dict[str, float] = {}
        self._last_checked_at: dict[str, float] = {}
        self._last_applied_fingerprint: dict[str, str] = {}
        self._last_indoor_stroll_at: dict[str, float] = {}
        self._last_auto_plan_day: dict[str, str] = {}

    def should_stroll_indoor(
        self,
        role_id: str,
        *,
        min_interval_seconds: float = 1200.0,
        now: float | None = None,
    ) -> bool:
        rid = str(role_id or "default").strip() or "default"
        ts = time.monotonic() if now is None else float(now)
        if (ts - self._last_indoor_stroll_at.get(rid, -1e9)) < max(0.0, float(min_interval_seconds)):
            return False
        self._last_indoor_stroll_at[rid] = ts
        return True

    def mark_auto_plan_day(self, role_id: str, day_key: str) -> None:
        rid = str(role_id or "default").strip() or "default"
        self._last_auto_plan_day[rid] = str(day_key or "")

    def already_auto_planned_day(self, role_id: str, day_key: str) -> bool:
        rid = str(role_id or "default").strip() or "default"
        return bool(day_key) and self._last_auto_plan_day.get(rid) == day_key

    def mark_manual_override(self, role_id: str, *, cooldown_seconds: float | None = None) -> None:
        """Record a manual user interaction so routine sync will not override the user."""
        rid = str(role_id or "default").strip() or "default"
        cd = self.manual_cooldown_seconds if cooldown_seconds is None else max(0.0, float(cooldown_seconds))
        self._manual_override_until[rid] = time.monotonic() + cd

    def is_manual_override_active(self, role_id: str, *, now: float | None = None) -> bool:
        rid = str(role_id or "default").strip() or "default"
        ts = time.monotonic() if now is None else float(now)
        return ts < self._manual_override_until.get(rid, 0.0)

    def should_check(self, role_id: str, *, force: bool = False, now: float | None = None) -> bool:
        rid = str(role_id or "default").strip() or "default"
        ts = time.monotonic() if now is None else float(now)
        if not force and (ts - self._last_checked_at.get(rid, -1e9)) < self.check_interval_seconds:
            return False
        self._last_checked_at[rid] = ts
        return True

    def evaluate(
        self,
        *,
        role_id: str,
        snapshot: Mapping[str, Any] | None,
        presence_state: str,
        co_present: bool,
        places: Sequence[PlaceNode],
        indoor_spaces: Sequence[IndoorSpace],
        current_place: PlaceNode,
        current_room_id: str | None,
        now: float | None = None,
        structured: StructuredLifeSignals | None = None,
    ) -> RoutineTarget | None:
        """Return a ``RoutineTarget`` if a smooth automatic move should occur, else ``None``."""
        rid = str(role_id or "default").strip() or "default"
        if presence_state == "commuting" or co_present:
            return None
        if self.is_manual_override_active(rid, now=now):
            return None

        intent = classify_routine_intent(snapshot, structured=structured)
        if intent is None:
            return None

        target = resolve_routine_target(
            intent,
            places=places,
            indoor_spaces=indoor_spaces,
            current_place=current_place,
            current_room_id=current_room_id,
            structured=structured,
        )
        if target is None:
            return None

        target_room_id = target.room.room_id if target.room is not None else None
        same_location = (
            target.place.place_id == current_place.place_id
            and target_room_id == current_room_id
        )
        if same_location:
            self._last_applied_fingerprint[rid] = intent.fingerprint
            return None
        if self._last_applied_fingerprint.get(rid) == intent.fingerprint:
            return None

        self._last_applied_fingerprint[rid] = intent.fingerprint
        return target


# ============================================== Autonomous Daily Itinerary Planner
_ADVERSE_WEATHER_TOKENS: tuple[str, ...] = (
    "rain", "storm", "thunder", "snow", "hail", "typhoon", "blizzard",
    "雨", "暴雨", "雷", "雪", "冰雹", "台风", "大风", "雾霾",
)
_TIRED_MOOD_TOKENS: tuple[str, ...] = ("tired", "sleepy", "quiet", "melancholy", "sad", "low", "疲惫", "困", "安静", "低落")
_UPBEAT_MOOD_TOKENS: tuple[str, ...] = ("happy", "excited", "warm", "playful", "curious", "joy", "开心", "轻快", "兴奋", "好奇", "温暖")


def _approx_km(a: PlaceNode, b: PlaceNode) -> float:
    if a.lat == 0.0 and a.lng == 0.0 and b.lat == 0.0 and b.lng == 0.0:
        dx = float(a.canvas_x) - float(b.canvas_x)
        dy = float(a.canvas_y) - float(b.canvas_y)
        return round(math.hypot(dx, dy) * 8.0, 2)
    r = 6371.0
    lat1, lat2 = math.radians(float(a.lat)), math.radians(float(b.lat))
    dlat = math.radians(float(b.lat) - float(a.lat))
    dlng = math.radians(float(b.lng) - float(a.lng))
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return round(2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, h)))), 2)


def _infer_autonomous_transit(dist_km: float, *, adverse_weather: bool = False) -> tuple[str, int]:
    if dist_km <= 1.2 and not adverse_weather:
        return "walk", max(6, int(round(dist_km * 13)) + 5)
    if dist_km <= 3.5 and not adverse_weather:
        return "bike", max(8, int(round(dist_km * 5)) + 4)
    if dist_km <= 22.0:
        return "transit", max(12, int(round(dist_km * 2.2)) + 8)
    if dist_km <= 180.0:
        return "train", max(25, int(round(dist_km * 0.65)) + 15)
    return "flight", max(60, int(round(dist_km * 0.12)) + 45)


_STRUCTURED_ADVERSE_WEATHER_CODES: frozenset[str] = frozenset({
    "rain", "light_rain", "heavy_rain", "drizzle", "showers",
    "storm", "thunderstorm", "snow", "light_snow", "heavy_snow",
    "sleet", "hail", "typhoon", "blizzard", "squall",
})


def _is_weather_adverse(
    weather: WeatherInfo | Mapping[str, Any] | None,
    *,
    structured: bool = False,
) -> bool:
    if weather is None:
        return False
    if isinstance(weather, WeatherInfo):
        code = str(weather.code or "").strip().lower()
        hay = f"{weather.code} {weather.condition}".lower()
        temp = float(weather.temperature_c)
    else:
        code = str(weather.get("code") or weather.get("condition_code") or "").strip().lower()
        hay = f"{weather.get('code', '')} {weather.get('condition', '')} {weather.get('condition_code', '')} {weather.get('condition_zh', '')} {weather.get('summary', '')}".lower()
        try:
            temp = float(weather.get("temperature_c", 20.0))
        except Exception:
            temp = 20.0
    if temp <= -5.0 or temp >= 37.0:
        return True
    if structured:
        return code in _STRUCTURED_ADVERSE_WEATHER_CODES
    return any(tok in hay for tok in _ADVERSE_WEATHER_TOKENS)


def _extract_mood_energy(
    mood: Mapping[str, Any] | None,
    snapshot: Mapping[str, Any] | None = None,
    *,
    structured: StructuredLifeSignals | None = None,
) -> tuple[str, float]:
    if structured is not None:
        return "", structured.resolved_energy()
    m_map = mood if isinstance(mood, Mapping) else {}
    s_map = snapshot if isinstance(snapshot, Mapping) else {}
    mood_txt = " ".join(
        str(x or "").strip()
        for x in (
            m_map.get("mood"),
            m_map.get("mood_label"),
            m_map.get("mood_summary"),
            s_map.get("mood_label"),
        )
        if x
    ).lower()
    energy = 0.65
    for cand in (
        s_map.get("energy"),
        (m_map.get("mood_axes") or {}).get("energy") if isinstance(m_map.get("mood_axes"), Mapping) else None,
        (m_map.get("mood_axes") or {}).get("arousal") if isinstance(m_map.get("mood_axes"), Mapping) else None,
    ):
        try:
            if cand is not None:
                val = float(cand)
                energy = val / 100.0 if val > 1.5 else val
                break
        except Exception:
            pass
    if any(tok in mood_txt for tok in _TIRED_MOOD_TOKENS):
        energy = min(energy, 0.35)
    elif any(tok in mood_txt for tok in _UPBEAT_MOOD_TOKENS):
        energy = max(energy, 0.80)
    return mood_txt, max(0.05, min(1.0, energy))


def _place_time_score(place: PlaceNode, hour: int, *, adverse_weather: bool, day_seed: int) -> int:
    kind = (place.kind or "").strip().lower()
    is_indoor = (place.indoor_or_outdoor or "").strip().lower() == "indoor" or kind in (
        "home", "cafe", "bookstore", "library", "museum", "studio", "teahouse", "gallery", "hotel",
    )
    score = 20
    if 7 <= hour < 11:
        if kind in ("cafe", "park", "bakery", "campus", "studio", "study"):
            score += 35
    elif 11 <= hour < 14:
        if kind in ("cafe", "teahouse", "market", "bookstore", "plaza"):
            score += 32
    elif 14 <= hour < 18:
        if kind in ("bookstore", "library", "museum", "gallery", "studio", "park", "beach", "teahouse", "cafe"):
            score += 35
    elif 18 <= hour < 22:
        if kind in ("park", "beach", "harbor", "teahouse", "cafe", "plaza", "landmark"):
            score += 30
    else:
        if kind == "home":
            score += 60

    if adverse_weather:
        score += 30 if is_indoor else -35
    elif 15 <= hour <= 19 and not is_indoor:
        score += 12

    # Deterministic daily variety jitter (zero randomness flakiness, changes naturally each day)
    h = int(hashlib.sha256(f"{day_seed}:{place.place_id}".encode("utf-8")).hexdigest()[:6], 16)
    score += h % 15
    return score


def _pick_room_for_hour(
    space: IndoorSpace | None,
    hour: int,
    *,
    is_sleeping: bool = False,
    mood_text: str = "",
    structured: StructuredLifeSignals | None = None,
) -> RoomSpec | None:
    if space is None or not space.rooms:
        return None
    if structured is not None:
        desired_cat = "bedroom" if (is_sleeping or structured.effective_is_sleeping()) else structured.preferred_indoor_category(local_hour=hour)
        scored = sorted(
            (
                (
                    _score_room_for_category(rm, desired_cat, "", structured=True, bypass_keywords=True),
                    idx,
                    rm,
                )
                for idx, rm in enumerate(space.rooms)
            ),
            key=lambda t: (-t[0], t[1]),
        )
        if scored and scored[0][0] > 0:
            return scored[0][2]
        return space.rooms[0]
    if is_sleeping or hour >= 23 or hour < 6:
        desired_cat = "bedroom"
    elif 6 <= hour < 9:
        desired_cat = "kitchen"
    elif 9 <= hour < 12:
        desired_cat = "study"
    elif 12 <= hour < 14:
        desired_cat = "kitchen"
    elif 14 <= hour < 17:
        desired_cat = "studio" if any(k in mood_text for k in ("curious", "inspired", "创作", "专注")) else "living"
    elif 17 <= hour < 20:
        desired_cat = "balcony"
    else:
        desired_cat = "living"

    scored = sorted(
        ((_score_room_for_category(rm, desired_cat, mood_text), idx, rm) for idx, rm in enumerate(space.rooms)),
        key=lambda t: (-t[0], t[1]),
    )
    if scored and scored[0][0] > 0:
        return scored[0][2]
    return space.rooms[0]


def pick_organic_indoor_room(
    *,
    space: IndoorSpace | None,
    current_room_id: str | None,
    local_hour: int,
    mood: Mapping[str, Any] | None = None,
    is_sleeping: bool = False,
    structured: StructuredLifeSignals | None = None,
) -> RoomSpec | None:
    """Select a natural room inside a multi-room space for gentle autonomous strolling."""
    if is_sleeping or (structured is not None and structured.effective_is_sleeping()) or space is None or len(space.rooms) < 2:
        return None
    if structured is not None:
        target = _pick_room_for_hour(space, local_hour, is_sleeping=False, structured=structured)
    else:
        mood_txt, _ = _extract_mood_energy(mood)
        target = _pick_room_for_hour(space, local_hour, is_sleeping=False, mood_text=mood_txt)
    if target is None or target.room_id == current_room_id:
        return None
    return target


def synthesize_autonomous_daily_itinerary(
    *,
    world_id: str,
    role_id: str,
    places: Sequence[PlaceNode],
    indoor_spaces: Sequence[IndoorSpace],
    current_place: PlaceNode,
    now_utc: datetime | None = None,
    local_hour: int | None = None,
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    mood: Mapping[str, Any] | None = None,
    companion_snapshot: Mapping[str, Any] | None = None,
    max_stops: int = 4,
    allow_upcoming_day_if_night: bool = False,
    structured: StructuredLifeSignals | None = None,
) -> list[dict[str, Any]]:
    """Synthesize a natural 2-4 stop daily itinerary from world landmarks, time, weather & mood (0 LLM calls)."""
    if len(places) < 2:
        return []

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    hour = int(local_hour) if local_hour is not None else now.hour
    snap = companion_snapshot if isinstance(companion_snapshot, Mapping) else {}
    use_structured = structured is not None
    sleep_status = str(snap.get("sleep_status") or "").strip().lower()
    if use_structured:
        is_sleeping = bool(is_companion_sleeping(snap, now_ts=now.timestamp()) or structured.effective_is_sleeping())
    else:
        is_sleeping = is_companion_sleeping(snap, now_ts=now.timestamp()) or (sleep_status in _SLEEP_STATUS_TRUE)
    # Hard Sleep Invariant: NEVER plan outings or departures while companion is sleeping!
    if is_sleeping:
        return []

    has_authoritative_awake = bool(
        (
            isinstance(snap.get("active_sleep_execution"), Mapping)
            and snap["active_sleep_execution"].get("resting") is False
        )
        or (use_structured and structured.sleep_state == "awake")
    )
    home_place = _find_home_place(places)
    space_by_id = {sp.space_id: sp for sp in indoor_spaces}
    adverse = _is_weather_adverse(weather, structured=use_structured)
    mood_txt, energy = _extract_mood_energy(mood, snap, structured=structured)
    day_seed = int(now.strftime("%Y%m%d"))

    # Resolve local shelter/home within same-city or <=35km (never auto-fly home across continents!)
    local_home = (
        home_place
        if (home_place is not None and _is_same_city_or_nearby(current_place, home_place))
        else next(
            (
                p
                for p in places
                if p.place_id != current_place.place_id
                and _is_same_city_or_nearby(current_place, p)
                and (p.indoor_space_id or (p.kind or "").strip().lower() in ("home", "hotel", "dorm"))
            ),
            None,
        )
    )

    # Standalone late-night quiet hours ONLY when companion_snapshot has no authoritative awake receipt
    start_delay_minutes = 8
    if not has_authoritative_awake and (hour >= 23 or hour < 6) and not allow_upcoming_day_if_night:
        if local_home is not None and local_home.place_id != current_place.place_id:
            dist = _approx_km(current_place, local_home)
            mode, dur_min = _infer_autonomous_transit(dist, adverse_weather=adverse)
            depart_at = now + timedelta(minutes=2)
            arrive_at = depart_at + timedelta(minutes=dur_min)
            sp = space_by_id.get(local_home.indoor_space_id or "")
            room = _pick_room_for_hour(sp, hour, is_sleeping=True, mood_text=mood_txt, structured=structured)
            return [
                {
                    "id": new_id("leg"),
                    "world_id": world_id,
                    "role_id": role_id,
                    "seq": 1,
                    "place_id": local_home.place_id,
                    "room_id": room.room_id if room else "",
                    "title": f"夜深回{local_home.name}休息",
                    "detail": "天色已晚，准备慢慢回家休息了。",
                    "transit_mode": mode,
                    "planned_depart_at": depart_at.isoformat(timespec="seconds"),
                    "planned_arrive_at": arrive_at.isoformat(timespec="seconds"),
                    "dwell_minutes": 180,
                    "status": "planned",
                    "source": "autonomous_daily",
                }
            ]
        return []
    if allow_upcoming_day_if_night and (hour >= 23 or hour < 6):
        hours_until_morning = (9 - hour) if hour < 6 else (33 - hour)
        start_delay_minutes = max(60, hours_until_morning * 60)
        hour = 9

    # Strict same-city or <=35km guardrail: NEVER schedule cross-city flights for daily autonomous outings!
    non_home = [
        p
        for p in places
        if (local_home is None or p.place_id != local_home.place_id)
        and (home_place is None or p.place_id != home_place.place_id)
        and _is_same_city_or_nearby(current_place, p)
    ]
    if not non_home:
        return []

    # Decide natural stop count (2-4) based on remaining daytime & companion energy
    desired_outings = 3 if energy >= 0.72 else (2 if energy >= 0.42 else 1)
    if hour >= 19:
        desired_outings = min(desired_outings, 1)
    elif hour >= 15:
        desired_outings = min(desired_outings, 2)
    desired_outings = max(1, min(desired_outings, len(non_home), max(1, int(max_stops) - 1)))

    # Pick distinct outing stops scored for upcoming time slots
    chosen: list[PlaceNode] = []
    used_ids: set[str] = {current_place.place_id}
    cursor_hour = hour
    for slot_idx in range(desired_outings):
        pool = [p for p in non_home if p.place_id not in used_ids]
        if not pool:
            pool = [p for p in non_home if not chosen or p.place_id != chosen[-1].place_id]
        if not pool:
            break
        ranked = sorted(
            pool,
            key=lambda p: (-_place_time_score(p, (cursor_hour + slot_idx * 2) % 24, adverse_weather=adverse, day_seed=day_seed + slot_idx), p.place_id),
        )
        pick = ranked[0]
        chosen.append(pick)
        used_ids.add(pick.place_id)

    # Return to local home/hotel as the gentle closing leg (only within same-city / <=35km!)
    if local_home is not None and chosen and chosen[-1].place_id != local_home.place_id:
        if len(chosen) < max(2, int(max_stops)):
            chosen.append(local_home)

    legs: list[dict[str, Any]] = []
    prev_place = current_place
    cursor_time = now + timedelta(minutes=start_delay_minutes)
    weather_note = "外头天气不太好，先挑个室内暖和的地方待着。" if adverse else "趁着此刻天色正好，出去走走看看风景。"

    for idx, target in enumerate(chosen, start=1):
        dist = _approx_km(prev_place, target)
        mode, travel_min = _infer_autonomous_transit(dist, adverse_weather=adverse)
        depart_at = cursor_time
        arrive_at = depart_at + timedelta(minutes=travel_min)
        is_return_home = (
            (local_home is not None and target.place_id == local_home.place_id)
            or (home_place is not None and target.place_id == home_place.place_id)
        )
        dwell = 90 if is_return_home else (65 if energy < 0.45 else 45)
        est_local_hour = (hour + int((depart_at - now).total_seconds() // 3600)) % 24
        sp = space_by_id.get(target.indoor_space_id or "")
        room = _pick_room_for_hour(sp, est_local_hour, is_sleeping=False, mood_text=mood_txt, structured=structured)
        title = (
            f"回到{target.name}歇脚"
            if is_return_home
            else f"去{target.name}逛逛"
        )
        detail = (
            f"结束外出的小旅行，回到{target.name}整理今日见闻。"
            if is_return_home
            else (target.subtitle or target.summary or weather_note)
        )
        legs.append(
            {
                "id": new_id("leg"),
                "world_id": world_id,
                "role_id": role_id,
                "seq": idx,
                "place_id": target.place_id,
                "room_id": room.room_id if room else "",
                "title": title[:120],
                "detail": str(detail)[:240],
                "transit_mode": mode,
                "planned_depart_at": depart_at.isoformat(timespec="seconds"),
                "planned_arrive_at": arrive_at.isoformat(timespec="seconds"),
                "dwell_minutes": dwell,
                "status": "planned",
                "source": "autonomous_daily",
            }
        )
        prev_place = target
        cursor_time = arrive_at + timedelta(minutes=dwell)

    return legs
