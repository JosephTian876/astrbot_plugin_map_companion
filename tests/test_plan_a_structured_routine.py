"""Stage II structured living routine tests (Plan-A pure-stdlib bypass of legacy word-lists).

Verifies:
1. ``extract_structured_life_signals(snapshot)`` extracts Plan-A snapshot fields
   (``daily_outfit``, ``last_dream``, ``body_clock``, ``timezone_policy``, numeric
   ``mood_axes``) into a frozen JSON-serializable ``StructuredLifeSignals`` dataclass,
   and returns ``None`` for empty/legacy snapshots.
2. When ``structured`` is provided, ALL 7 legacy keyword word-lists in
   ``core/living_routine.py`` (``_SLEEP_STATUS_TRUE``, ``_CATEGORY_RULES``,
   ``_ROOM_CATEGORY_KEYWORDS``, ``_OUTING_KIND_KEYWORDS``, ``_ADVERSE_WEATHER_TOKENS``,
   ``_TIRED_MOOD_TOKENS``, ``_UPBEAT_MOOD_TOKENS``) are NEVER touched — verified by
   monkeypatching every single one to raise ``AssertionError`` on any access!
3. Legacy behavior when ``structured is None`` remains 100% unchanged.
4. ``core/living_routine.py`` stays strictly pure stdlib (zero astrbot/aiohttp/bridges).
"""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.living_routine as lr  # noqa: E402
from core.living_routine import (  # noqa: E402
    LivingRoutineEngine,
    StructuredLifeSignals,
    classify_routine_intent,
    extract_structured_life_signals,
    pick_organic_indoor_room,
    resolve_routine_target,
    synthesize_autonomous_daily_itinerary,
)
from core.world_models import IndoorSpace, PlaceNode, RoomSpec, WeatherInfo  # noqa: E402


class _PoisonWordList:
    """Sentinel that explodes on ANY read/iteration/membership check."""

    def __init__(self, name: str) -> None:
        self._name = name

    def _boom(self, op: str) -> Any:
        raise AssertionError(f"Legacy keyword word-list {self._name!r} was touched via {op} on structured path!")

    def __iter__(self) -> Any:
        self._boom("__iter__")

    def __contains__(self, item: Any) -> bool:
        self._boom(f"__contains__({item!r})")
        return False

    def __getitem__(self, key: Any) -> Any:
        self._boom(f"__getitem__({key!r})")

    def get(self, key: Any, default: Any = None) -> Any:
        self._boom(f"get({key!r})")

    def items(self) -> Any:
        self._boom("items()")

    def keys(self) -> Any:
        self._boom("keys()")

    def values(self) -> Any:
        self._boom("values()")

    def __len__(self) -> int:
        self._boom("__len__")
        return 0

    def __bool__(self) -> bool:
        self._boom("__bool__")
        return False


_DELETED_LEGACY_WORDLIST_ATTRS: tuple[str, ...] = (
    "_CATEGORY_RULES",
    "_ROOM_CATEGORY_KEYWORDS",
    "_OUTING_KIND_KEYWORDS",
    "_ADVERSE_WEATHER_TOKENS",
    "_TIRED_MOOD_TOKENS",
    "_UPBEAT_MOOD_TOKENS",
)

_LEGACY_WORDLIST_ATTRS: tuple[str, ...] = (
    "_SLEEP_STATUS_TRUE",
)


@pytest.fixture
def poison_legacy_wordlists(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify legacy keyword tables are deleted and poison remaining enum set on structured path."""
    for removed in _DELETED_LEGACY_WORDLIST_ATTRS:
        assert not hasattr(lr, removed), f"Legacy keyword table {removed} should be permanently removed"
    for attr in _LEGACY_WORDLIST_ATTRS:
        assert hasattr(lr, attr), f"Expected enum set {attr} on core.living_routine"
        monkeypatch.setattr(lr, attr, _PoisonWordList(attr))


def _world_fixture() -> tuple[list[PlaceNode], list[IndoorSpace], PlaceNode, IndoorSpace]:
    home = PlaceNode(
        place_id="home_apt",
        world_id="w1",
        name="暖光公寓",
        kind="home",
        fog_state="home",
        city="晨光城",
        lat=48.2082,
        lng=16.3738,
        indoor_space_id="sp_home",
    )
    cafe = PlaceNode(
        place_id="corner_cafe",
        world_id="w1",
        name="转角咖啡馆",
        kind="cafe",
        city="晨光城",
        lat=48.2102,
        lng=16.3653,
        tags=["cafe", "cozy"],
    )
    park = PlaceNode(
        place_id="stadtpark",
        world_id="w1",
        name="市立公园",
        kind="park",
        city="晨光城",
        lat=48.2046,
        lng=16.3795,
        tags=["park", "walk"],
    )
    space = IndoorSpace(
        space_id="sp_home",
        world_id="w1",
        place_id="home_apt",
        name="暖光公寓",
        rooms=[
            RoomSpec(room_id="living", name="暖光客厅", kind="living", furniture=[{"type": "sofa"}]),
            RoomSpec(room_id="study", name="临窗书房", kind="study", furniture=[{"type": "desk"}]),
            RoomSpec(room_id="bedroom", name="安静卧室", kind="bedroom", furniture=[{"type": "bed"}]),
            RoomSpec(room_id="kitchen", name="明亮厨房", kind="kitchen", furniture=[{"type": "kitchen_counter"}]),
            RoomSpec(room_id="studio", name="创作画室", kind="studio", furniture=[{"type": "easel"}]),
            RoomSpec(room_id="balcony", name="观景露台", kind="balcony", furniture=[{"type": "telescope"}]),
            RoomSpec(room_id="music", name="琴房", kind="music", furniture=[{"type": "piano"}]),
        ],
    )
    return [home, cafe, park], [space], home, space


# ---------------------------------------------------------------------------
# 1. Extraction & dataclass contract
# ---------------------------------------------------------------------------
def test_extract_structured_life_signals_plan_a_and_legacy_none() -> None:
    assert extract_structured_life_signals(None) is None
    assert extract_structured_life_signals({}) is None
    # Legacy prose-only snapshot -> None (preserves legacy keyword path)
    assert extract_structured_life_signals({"active_schedule": "书房看书", "sleep_status": "awake"}) is None

    plan_a_snapshot = {
        "daily_outfit": {
            "local_date": "2026-12-04",
            "outfit_id": "outfit_01",
            "label": "米白针织开衫",
            "outing_kind": "cafe",
        },
        "last_dream": {
            "title": "玻璃花房",
            "summary": "清晨的琴声",
            "mood": "warm",
            "date": "2026-12-04",
            "local_date": "2026-12-04",
        },
        "body_clock": {
            "state": "awake",
            "sleep_pressure": 25,
            "sleep_debt_minutes": 0,
            "workload_score": 68,
            "awake_minutes": 180,
            "has_sleep_history": True,
        },
        "timezone_policy": {
            "timezone_mode": "follow_user",
            "user_timezone": "Asia/Shanghai",
            "effective_role_timezone": "Asia/Shanghai",
            "is_cross_timezone": False,
        },
        "mood": {
            "mood_axes": {"joy": 8, "anger": 1, "sorrow": 2, "fear": 1},
            "energy": 84,
        },
    }
    sig = extract_structured_life_signals(plan_a_snapshot)
    assert isinstance(sig, StructuredLifeSignals)
    assert sig.daily_outfit["outfit_id"] == "outfit_01"
    assert sig.last_dream["title"] == "玻璃花房"
    assert sig.body_clock["workload_score"] == 68
    assert sig.body_clock_phase == "focused"
    assert sig.timezone_policy["timezone_mode"] == "follow_user"
    assert sig.mood_axes == {"joy": 8.0, "anger": 1.0, "sadness": 2.0, "fear": 1.0}
    assert sig.dominant_mood_axis == "joy"
    assert sig.energy == 0.84
    assert sig.is_sleeping is False

    # Frozen dataclass
    with pytest.raises(FrozenInstanceError):
        sig.energy = 0.5  # type: ignore[misc]

    # JSON-serializable to_dict()
    as_dict = sig.to_dict()
    roundtrip = json.loads(json.dumps(as_dict, ensure_ascii=False))
    assert roundtrip["daily_outfit"]["outfit_id"] == "outfit_01"
    assert roundtrip["last_dream"]["title"] == "玻璃花房"
    assert roundtrip["body_clock"]["state"] == "awake"
    assert roundtrip["mood_axes"]["sadness"] == 2.0


# ---------------------------------------------------------------------------
# 2. Strict zero-keyword bypass on structured path (all 7 word-lists poisoned!)
# ---------------------------------------------------------------------------
def test_structured_routine_intent_and_target_bypass_all_wordlists(poison_legacy_wordlists: None) -> None:
    places, spaces, home, _space = _world_fixture()

    # (a) Sleeping via body_clock -> bedroom (even with prose mentioning cafe!)
    sleep_snap = {
        "active_schedule": "不想去咖啡馆散步",
        "sleep_status": "睡觉",  # would hit _SLEEP_STATUS_TRUE on legacy path!
        "body_clock": {"state": "sleeping", "kind": "night", "slept_minutes": 120},
    }
    sleep_sig = extract_structured_life_signals(sleep_snap)
    assert sleep_sig is not None
    sleep_intent = classify_routine_intent(sleep_snap, structured=sleep_sig)
    assert sleep_intent is not None and sleep_intent.category == "bedroom" and sleep_intent.structured is True
    sleep_target = resolve_routine_target(
        sleep_intent, places=places, indoor_spaces=spaces, current_place=home, current_room_id="living", structured=sleep_sig
    )
    assert sleep_target is not None and sleep_target.room is not None and sleep_target.room.room_id == "bedroom"

    # (b) High workload body_clock -> study (zero keyword scan!)
    focused_sig = StructuredLifeSignals(
        body_clock={"state": "awake", "workload_score": 75, "sleep_pressure": 20},
        mood_axes={"joy": 6.0, "anger": 1.0, "sadness": 1.0, "fear": 1.0},
        body_clock_phase="focused",
        dominant_mood_axis="joy",
    )
    focused_intent = classify_routine_intent({"active_schedule": "自由时间"}, structured=focused_sig)
    assert focused_intent is not None and focused_intent.category == "study"
    focused_target = resolve_routine_target(
        focused_intent, places=places, indoor_spaces=spaces, current_place=home, current_room_id="living", structured=focused_sig
    )
    assert focused_target is not None and focused_target.room is not None and focused_target.room.room_id == "study"

    # (c) Structured daily_outfit outing_kind="cafe" -> corner_cafe (zero _OUTING_KIND_KEYWORDS!)
    outfit_sig = StructuredLifeSignals(
        daily_outfit={"outfit_id": "o2", "outing_kind": "cafe"},
        body_clock={"state": "awake", "sleep_pressure": 18},
        mood_axes={"joy": 8.0, "anger": 1.0, "sadness": 1.0, "fear": 1.0},
        energy=0.82,
        body_clock_phase="active",
        dominant_mood_axis="joy",
    )
    cafe_intent = classify_routine_intent({}, structured=outfit_sig)
    assert cafe_intent is not None and cafe_intent.prefer_outdoor is True and cafe_intent.outing_kind == "cafe"
    cafe_target = resolve_routine_target(
        cafe_intent, places=places, indoor_spaces=spaces, current_place=home, current_room_id="living", structured=outfit_sig
    )
    assert cafe_target is not None and cafe_target.place.place_id == "corner_cafe"

    # (d) Numeric mood axes: sadness >= 6 -> bedroom; anger >= 6 -> balcony; joy >= 8 + high energy -> studio
    sad_sig = extract_structured_life_signals({"mood_axes": {"joy": 3, "anger": 1, "sadness": 8, "fear": 2}})
    assert sad_sig is not None
    assert classify_routine_intent({}, structured=sad_sig).category == "bedroom"  # type: ignore[union-attr]

    anger_sig = extract_structured_life_signals({"mood_axes": {"joy": 3, "anger": 8, "sadness": 1, "fear": 1}})
    assert anger_sig is not None
    assert classify_routine_intent({}, structured=anger_sig).category == "balcony"  # type: ignore[union-attr]

    joy_sig = extract_structured_life_signals({"mood_axes": {"joy": 9, "anger": 1, "sadness": 1, "fear": 1}, "energy": 88})
    assert joy_sig is not None
    assert classify_routine_intent({}, structured=joy_sig).category == "studio"  # type: ignore[union-attr]

    # (e) Structured room_hint ("living_room") & stay_in with prose bait ("去公园散步") -> zero keyword touch!
    hint_intent = classify_routine_intent(
        {"room_hint": {"room": "living_room", "mood": "warm"}, "active_schedule": "去咖啡馆"},
        structured=joy_sig,
    )
    assert hint_intent is not None and hint_intent.category == "living"
    stay_intent = classify_routine_intent(
        {"outing_kind": "stay_in", "active_schedule": "练琴画画去公园"},
        structured=focused_sig,
    )
    assert stay_intent is not None and stay_intent.prefer_outdoor is False and stay_intent.category == "study"


def test_structured_organic_room_engine_and_itinerary_bypass_all_wordlists(poison_legacy_wordlists: None) -> None:
    places, spaces, home, space = _world_fixture()

    # 1. pick_organic_indoor_room purely from numeric mood_axes + local_hour + body_clock
    upbeat_sig = extract_structured_life_signals({
        "body_clock": {"state": "awake", "sleep_pressure": 20},
        "mood_axes": {"joy": 9, "anger": 1, "sadness": 1, "fear": 1},
        "energy": 85,
    })
    assert upbeat_sig is not None
    picked = pick_organic_indoor_room(
        space=space,
        current_room_id="living",
        local_hour=15,
        mood={"mood_label": "疲惫困倦"},  # legacy text intentionally contradicts numeric joy=9; MUST be ignored!
        structured=upbeat_sig,
    )
    assert picked is not None and picked.room_id == "studio"

    # High sleep pressure -> wind_down -> bedroom in the evening
    drowsy_sig = extract_structured_life_signals({
        "body_clock": {"state": "awake", "sleep_pressure": 88},
        "mood_axes": {"joy": 5, "anger": 1, "sadness": 1, "fear": 1},
    })
    assert drowsy_sig is not None
    picked_sleepy = pick_organic_indoor_room(
        space=space, current_room_id="living", local_hour=21, structured=drowsy_sig
    )
    assert picked_sleepy is not None and picked_sleepy.room_id == "bedroom"

    # Sleeping -> None (never stroll while sleeping)
    sleeping_sig = extract_structured_life_signals({"body_clock": {"state": "sleeping"}})
    assert sleeping_sig is not None
    assert pick_organic_indoor_room(space=space, current_room_id="living", local_hour=10, structured=sleeping_sig) is None

    # 2. LivingRoutineEngine.evaluate end-to-end with dedup
    engine = LivingRoutineEngine(check_interval_seconds=0.0)
    target = engine.evaluate(
        role_id="r1",
        snapshot={"body_clock": {"state": "awake", "workload_score": 72}},
        presence_state="idle",
        co_present=False,
        places=places,
        indoor_spaces=spaces,
        current_place=home,
        current_room_id="living",
        structured=extract_structured_life_signals({"body_clock": {"state": "awake", "workload_score": 72}}),
    )
    assert target is not None and target.room is not None and target.room.room_id == "study"
    # Before a successful write the same target remains eligible for a retry.
    retry = engine.evaluate(
        role_id="r1", snapshot={"body_clock": {"state": "awake", "workload_score": 72}},
        presence_state="idle", co_present=False, places=places, indoor_spaces=spaces,
        current_place=home, current_room_id="living",
        structured=extract_structured_life_signals({"body_clock": {"state": "awake", "workload_score": 72}}),
    )
    assert retry == target
    # The actual applied position is the deduplication boundary.
    dup = engine.evaluate(
        role_id="r1",
        snapshot={"body_clock": {"state": "awake", "workload_score": 72}},
        presence_state="idle",
        co_present=False,
        places=places,
        indoor_spaces=spaces,
        current_place=home,
        current_room_id=target.room.room_id,
        structured=extract_structured_life_signals({"body_clock": {"state": "awake", "workload_score": 72}}),
    )
    assert dup is None

    # 3. synthesize_autonomous_daily_itinerary with structured signals (zero word-lists!)
    legs = synthesize_autonomous_daily_itinerary(
        world_id="w1",
        role_id="r1",
        places=places,
        indoor_spaces=spaces,
        current_place=home,
        now_utc=datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc),
        local_hour=10,
        weather=WeatherInfo(code="rain", condition="暴雨雷电", temperature_c=12.0),
        mood={"mood_label": "低落困倦"},  # ignored on structured path
        structured=upbeat_sig,
    )
    assert len(legs) >= 2
    assert synthesize_autonomous_daily_itinerary(
        world_id="w1",
        role_id="r1",
        places=places,
        indoor_spaces=spaces,
        current_place=home,
        now_utc=datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc),
        local_hour=10,
        structured=sleeping_sig,
    ) == []


# ---------------------------------------------------------------------------
# 3. Legacy compatibility (structured=None) & Pure-stdlib AST guard
# ---------------------------------------------------------------------------
def test_legacy_path_unchanged_when_structured_is_none() -> None:
    places, spaces, home, space = _world_fixture()
    assert classify_routine_intent({"room_category": "music", "active_schedule": "练琴两小时"}).category == "music"  # type: ignore[union-attr]
    assert classify_routine_intent({"room_category": "outing", "outing_kind": "cafe"}).category == "outing"  # type: ignore[union-attr]
    assert classify_routine_intent({"sleep_status": "sleeping"}).category == "bedroom"  # type: ignore[union-attr]
    # Unstructured prose without enums Fails Open (no substring keyword hijacking)
    assert classify_routine_intent({"active_schedule": "French restaurant"}) is None
    rm = pick_organic_indoor_room(
        space=space, current_room_id="living", local_hour=15, mood={"mood": "focused"}
    )
    assert rm is not None and rm.room_id == "studio"
    target = resolve_routine_target(
        classify_routine_intent({"activity_kind": "reading", "active_schedule": "书房阅读"}),  # type: ignore[arg-type]
        places=places,
        indoor_spaces=spaces,
        current_place=home,
        current_room_id="living",
    )
    assert target is not None and target.room is not None and target.room.room_id == "study"


def test_living_routine_stays_pure_stdlib() -> None:
    src = (ROOT / "core" / "living_routine.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = ("astrbot", "aiohttp", "quart", "starlette", "bridges", "requests", "httpx")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden), f"Forbidden import in core/living_routine.py: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden), f"Forbidden import in core/living_routine.py: {node.module}"
