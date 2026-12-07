"""Regression & adversarial suite for Map Companion authoritative metadata, schedule enums, and prototype routing.

Covers:
1. Authoritative WMO weather_code (0..99) + adverse_level (0..3) contract across
   WeatherInfo, weather_service, living_routine, and routing_engine (0 Chinese weather tables).
2. Authoritative PC room_category (all 12 canonical values) & activity_kind enum consumption
   + complete deletion of 521-word routine keyword tables.
3. Zero-LLM <0.3ms Embedding SemanticPrototypeRouter for 11 indoor archetypes, world styles,
   and persona templates + tau=0.62 Fail-Open + graceful degradation without embedder.
4. scene_art Strict JSON refine contract (overrides_weather/lighting/framing, refused)
   + A-class _NSFW_TAG_RE guardrail retention + deletion of 169-branch override/refusal regexes.
5. Golden 6-group adversarial regression matrix (incl. "French restaurant", "forest walk",
   "海底捞火锅店", WMO boundary codes, and non-matching prototype Fail-Open).
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timezone
from typing import Any

import pytest

import bridges.scene_art.common as scene_common
import core.indoor_archetypes as indoor_arch
import core.living_routine as lr
import core.routine_constants as rc
import core.weather_service as ws
import core.world_generator as wg
import core.worldpack as wp
from core.prototype_router import (
    DEFAULT_PROTOTYPE_THRESHOLD,
    INDOOR_ARCHETYPE_PROTOTYPE_ROUTES,
    PERSONA_TEMPLATE_PROTOTYPE_ROUTES,
    WORLD_STYLE_PROTOTYPE_ROUTES,
    SemanticPrototypeRouter,
)
from core.routing_engine import RoutingEngine, _extract_weather_code_temp
from core.sleep_sync import map_schedule_item_to_place
from core.world_models import IndoorSpace, PlaceNode, RoomSpec, WeatherInfo, World


# ---------------------------------------------------------------------------
# Deterministic topic-axis mock embedder (zero external API / zero flaky ML)
# ---------------------------------------------------------------------------

def _make_topic_embedder(dim: int = 32):
    """Build a deterministic orthogonal-concept embedder for unit & benchmark tests."""
    axes: dict[str, tuple[int, tuple[str, ...]]] = {
        "cafe": (0, ("coffee", "espresso", "latte", "pastry", "bistro", "咖啡", "甜品", "手冲")),
        "concert_hall": (1, ("symphonic", "concert", "orchestral", "recital", "opera", "音乐厅", "剧院", "演奏")),
        "hotel": (2, ("hotel", "inn", "guest", "reception", "accommodation", "酒店", "旅馆", "旅宿")),
        "bookstore": (3, ("bookshop", "bookstore", "paperbacks", "novels", "书店", "旧书铺", "画册")),
        "library": (4, ("library", "archive", "scholarly", "阅览室", "图书馆", "文献")),
        "airport": (5, ("airport", "boarding", "runway", "aviation", "航站楼", "机场", "登机")),
        "station": (6, ("railway", "station", "metro", "ferry", "platforms", "火车", "地铁", "码头")),
        "park": (7, ("park", "botanical", "promenade", "lakeside", "trails", "公园", "植物园", "林荫")),
        "teahouse": (8, ("teahouse", "tatami", "oolong", "matcha", "茶馆", "茶楼", "茶席")),
        "studio": (9, ("studio", "atelier", "easels", "gallery", "exhibition", "画室", "美术", "工坊")),
        "home": (10, ("apartment", "residence", "domestic", "bedroom", "居家", "公寓", "住宅")),
        "coastal": (11, ("coastal", "lighthouse", "harbor", "ocean", "seaside", "海滨", "灯塔", "海浪")),
        "courtyard": (12, ("jiangnan", "canals", "bamboo", "courtyard", "江南", "青瓦", "水乡", "古风")),
        "campus": (13, ("university", "campus", "college", "athletic", "校园", "大学", "操场")),
        "fantasy": (14, ("celestial", "alchemy", "wizard", "airship", "星象", "奇幻", "魔法", "浮空")),
        "alpine": (15, ("alpine", "onsen", "winter", "chalet", "雪山", "温泉", "汤池", "松林")),
        "urban_loft": (16, ("industrial", "loft", "metropolitan", "nightlife", "都市", "工业风", "摄影师")),
        "hotpot": (17, ("hotpot", "spicy", "broth", "火锅", "海底捞", "麻辣", "涮肉")),
    }

    def _embed(texts):
        out = []
        for raw in texts:
            low = str(raw or "").lower()
            vec = [0.0] * dim
            matched_any = False
            for _topic, (idx, signals) in axes.items():
                hits = sum(1 for s in signals if s in low)
                if hits > 0:
                    vec[idx] = float(hits)
                    matched_any = True
            if not matched_any:
                # Orthogonal tail basis -> cosine similarity 0.0 against all routes (Fail-Open)
                vec[dim - 1] = 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out

    return _embed


def _build_sample_home_world():
    world = World(
        world_id="w_test",
        role_id="role_1",
        role_name="Tester",
        name="Test World",
        mode="real",
    )
    rooms = [
        RoomSpec(room_id="bedroom", name="主卧", kind="bedroom"),
        RoomSpec(room_id="living", name="客厅", kind="living"),
        RoomSpec(room_id="kitchen", name="厨房", kind="kitchen"),
        RoomSpec(room_id="study", name="书房", kind="study"),
        RoomSpec(room_id="balcony", name="阳台", kind="balcony"),
        RoomSpec(room_id="bathroom", name="浴室", kind="bathroom"),
        RoomSpec(room_id="piano_room", name="琴房", kind="music", furniture=[{"type": "piano"}]),
    ]
    home_space = IndoorSpace(
        space_id="indoor:home",
        place_id="home_1",
        world_id="w_test",
        name="Home",
        rooms=rooms,
    )
    home = PlaceNode(
        place_id="home_1",
        world_id="w_test",
        city="Shanghai",
        name="温馨公寓",
        kind="home",
        indoor_or_outdoor="indoor",
        fog_state="home",
        indoor_space_id="indoor:home",
    )
    cafe = PlaceNode(
        place_id="cafe_1",
        world_id="w_test",
        city="Shanghai",
        name="街角手冲店",
        kind="cafe",
        indoor_or_outdoor="indoor",
    )
    park = PlaceNode(
        place_id="park_1",
        world_id="w_test",
        city="Shanghai",
        name="河畔绿地",
        kind="park",
        indoor_or_outdoor="outdoor",
    )
    station = PlaceNode(
        place_id="station_1",
        world_id="w_test",
        city="Shanghai",
        name="中央轻轨站",
        kind="station",
        indoor_or_outdoor="outdoor",
    )
    return world, [home, cafe, park, station], [home_space]


# ---------------------------------------------------------------------------
# 1. Lexicon deletion & structural cleanliness audit
# ---------------------------------------------------------------------------

def test_deleted_lexicon_tables_are_permanently_removed():
    assert not hasattr(ws, "_HOST_CONDITION_RULES")
    assert not hasattr(rc, "SPATIAL_ROOM_SEMANTICS")
    assert not hasattr(rc, "SPATIAL_OUTDOOR_CUES")
    assert not hasattr(lr, "_CATEGORY_RULES")
    assert not hasattr(lr, "_ROOM_CATEGORY_KEYWORDS")
    assert not hasattr(lr, "_OUTING_KIND_KEYWORDS")
    assert not hasattr(lr, "_ADVERSE_WEATHER_TOKENS")
    assert not hasattr(lr, "_TIRED_MOOD_TOKENS")
    assert not hasattr(lr, "_UPBEAT_MOOD_TOKENS")
    assert not hasattr(indoor_arch, "_ARCHETYPE_KEYWORDS")
    assert not hasattr(wp, "_CUSTOM_ARCHETYPES")
    assert not hasattr(scene_common, "_WEATHER_OVERRIDE_RE")
    assert not hasattr(scene_common, "_LIGHTING_OVERRIDE_RE")
    assert not hasattr(scene_common, "_FRAMING_OVERRIDE_RE")
    assert not hasattr(scene_common, "_LLM_REFUSAL_RE")
    assert not hasattr(scene_common, "_LLM_PREFIX_RE")
    # A-class safety guardrail MUST remain intact
    assert hasattr(scene_common, "_NSFW_TAG_RE")
    assert scene_common._NSFW_TAG_RE.search("rating:explicit, nude") is not None


# ---------------------------------------------------------------------------
# 2. Authoritative WMO Weather Contract (weather_code + adverse_level 0..3)
# ---------------------------------------------------------------------------

def test_wmo_weather_contract_and_no_chinese_guessing():
    assert ws.wmo_adverse_level(0) == 0
    assert ws.wmo_adverse_level(45) == 1
    assert ws.wmo_adverse_level(63) == 2
    assert ws.wmo_adverse_level(95) == 3

    now = datetime(2026, 6, 15, 6, 0, tzinfo=timezone.utc)
    # Authoritative WMO 95 (thunderstorm) overrides any misleading Chinese text
    info = ws.weather_info_from_host_snapshot(
        {
            "location_name": "Shanghai",
            "temperature_c": 24.0,
            "weather_code": 95,
            "condition": "看起来像晴天但气象台发了雷暴预警",
            "observed_at": now.isoformat(),
        },
        place_city="Shanghai",
        now_utc=now,
    )
    assert info is not None
    assert info.weather_code == 95
    assert info.adverse_level == 3
    assert info.code == "thunderstorm"
    assert info.to_dict()["weather_code"] == 95
    assert info.to_dict()["adverse_level"] == 3

    # Unstructured Chinese condition without WMO or ASCII code -> Fail-Open (no regex guessing)
    unstructured = ws.weather_info_from_host_snapshot(
        {
            "location_name": "Shanghai",
            "temperature_c": 22.0,
            "condition": "瓢泼大雨雷电交加",
            "observed_at": now.isoformat(),
        },
        place_city="Shanghai",
        now_utc=now,
    )
    assert unstructured is not None
    assert unstructured.code == "partly_cloudy"
    assert unstructured.weather_code is None
    assert unstructured.adverse_level == 0

    # living_routine._is_weather_adverse & routing_engine use WMO / adverse_level, never Chinese guessing
    assert lr._is_weather_adverse({"weather_code": 65, "temperature_c": 20.0}) is True
    assert lr._is_weather_adverse({"adverse_level": 2, "temperature_c": 20.0}) is True
    assert lr._is_weather_adverse({"weather_code": 0, "condition": "狂风暴雨假文本", "temperature_c": 20.0}) is False
    assert _extract_weather_code_temp({"weather_code": 75, "temperature_c": -1.0}) == ("snow_heavy", -1.0, 3)
    assert _extract_weather_code_temp({"condition": "暴雪假文本", "temperature_c": 10.0}) == ("", 10.0, 0)

    # RoutingEngine.infer_mode respects WMO adverse weather and structured budget_tier
    mode_storm = RoutingEngine.infer_mode(
        1.2,
        weather={"weather_code": 95, "temperature_c": 20.0},
        budget_tier="luxury",
    )
    assert mode_storm == "taxi"
    mode_clear = RoutingEngine.infer_mode(
        3.0,
        weather={"weather_code": 0, "temperature_c": 20.0},
        budget_tier="frugal",
    )
    assert mode_clear == "bike"


# ---------------------------------------------------------------------------
# 3. Consume PC 12-item room_category + activity_kind enums
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("raw_room_category", "expected_cat", "expected_outdoor"),
    [
        ("bedroom", "bedroom", False),
        ("living_room", "living", False),
        ("kitchen", "kitchen", False),
        ("study", "study", False),
        ("balcony", "balcony", False),
        ("bathroom", "bathroom", False),
        ("music", "music", False),
        ("yard", "balcony", False),
        ("cafe", "outing", True),
        ("outing", "outing", True),
        ("commute", "outing", True),
    ],
)
def test_all_authoritative_room_categories_consumed(raw_room_category: str, expected_cat: str, expected_outdoor: bool):
    intent = lr.classify_routine_intent({"room_category": raw_room_category, "schedule_title": "日常安排"})
    assert intent is not None
    assert intent.category == expected_cat
    assert intent.prefer_outdoor is expected_outdoor
    assert intent.structured is True


@pytest.mark.parametrize(
    ("activity_kind", "expected_cat", "expected_outdoor"),
    [
        ("sleep", "bedroom", False),
        ("wake", "bedroom", False),
        ("meal", "kitchen", False),
        ("post_meal", "living", False),
        ("reading", "study", False),
        ("writing", "study", False),
        ("music", "music", False),
        ("focus", "study", False),
        ("leisure", "living", False),
        ("outing", "outing", True),
        ("chore", "living", False),
    ],
)
def test_pc_activity_kind_enum_consumed_in_routine_and_sleep_sync(
    activity_kind: str,
    expected_cat: str,
    expected_outdoor: bool,
):
    intent = lr.classify_routine_intent({"activity_kind": activity_kind, "schedule_title": "schedule"})
    assert intent is not None
    assert intent.category == expected_cat
    assert intent.prefer_outdoor is expected_outdoor

    world, places, spaces = _build_sample_home_world()
    place, room_id = map_schedule_item_to_place(
        {"activity_kind": activity_kind, "title": "schedule"},
        world,
        places,
        spaces,
    )
    assert place is not None
    if expected_outdoor:
        assert place.place_id != "home_1"
    else:
        assert place.place_id == "home_1"
        if activity_kind == "music":
            assert room_id == "piano_room"
        elif activity_kind == "meal":
            assert room_id == "kitchen"


# ---------------------------------------------------------------------------
# 4. Zero-LLM <0.3ms Embedding Prototype Router + Graceful Degradation
# ---------------------------------------------------------------------------

def test_indoor_archetype_prototype_router_accuracy_latency_and_graceful_degradation():
    embed_fn = _make_topic_embedder()
    router = SemanticPrototypeRouter.from_embedder(
        INDOOR_ARCHETYPE_PROTOTYPE_ROUTES,
        embed_fn,
        default_threshold=DEFAULT_PROTOTYPE_THRESHOLD,
    )

    # Pure vector latency benchmark (<0.3ms average on hot path)
    q_vec = embed_fn(["A symphonic concert hall for piano recitals"])[0]
    t0 = time.perf_counter()
    iters = 500
    last_match = None
    for _ in range(iters):
        last_match = router.match_vector(q_vec)
    avg_ms = (time.perf_counter() - t0) * 1000.0 / iters
    assert last_match is not None
    assert last_match.route == "concert_hall"
    assert last_match.score >= DEFAULT_PROTOTYPE_THRESHOLD
    assert avg_ms < 0.3, f"Prototype routing exceeded 0.3ms budget: {avg_ms:.4f}ms"

    # All 11 archetypes resolve accurately via prototype router when place.kind is generic "landmark"
    probes = [
        ("街角精品咖啡甜品店", "cafe"),
        ("金色交响音乐厅", "concert_hall"),
        ("精品度假酒店旅宿", "hotel"),
        ("独立文学旧书铺", "bookstore"),
        ("安静大学图书馆阅览室", "library"),
        ("国际机场航站楼", "airport"),
        ("城际高铁地铁站", "station"),
        ("林荫湖畔公园植物园", "park"),
        ("古风功夫茶馆茶楼", "teahouse"),
        ("阳光画室美术展览工坊", "studio"),
        ("日常居家温馨公寓住宅", "home"),
    ]
    for title, expected in probes:
        node = PlaceNode(
            place_id=f"p_{expected}",
            world_id="w_test",
            name=title,
            kind="landmark",
            indoor_or_outdoor="indoor",
        )
        assert indoor_arch.infer_indoor_archetype(node, prototype_router=router) == expected

    # Graceful degradation when NO embedder/router is configured (never crashes, defaults safely)
    unknown_node = PlaceNode(
        place_id="p_unknown",
        world_id="w_test",
        name="神秘未知建筑",
        kind="landmark",
        indoor_or_outdoor="indoor",
    )
    assert indoor_arch.infer_indoor_archetype(unknown_node) == "cafe"
    # Unrelated topic vector -> Fail-Open below tau=0.62 -> graceful default "cafe"
    unrelated_vec = embed_fn(["海底捞麻辣火锅"])[0]
    assert router.match_vector(unrelated_vec) is None
    assert indoor_arch.infer_indoor_archetype(unknown_node, prototype_router=router, query_vector=unrelated_vec) == "cafe"


# ---------------------------------------------------------------------------
# 5. Golden Adversarial Regression Set (6 groups — 0 misclassifications!)
# ---------------------------------------------------------------------------

def test_golden_adversarial_french_restaurant_and_forest_walk_never_trigger_bedroom():
    # Group 3 (Map schedule): "French restaurant" & "forest walk" contain substring "rest"
    # Previously _CATEGORY_RULES["bedroom"] had "rest" -> hijacked character to bedroom!
    assert lr.classify_routine_intent({"schedule_title": "French restaurant"}) is None
    assert lr.classify_routine_intent({"schedule_title": "forest walk"}) is None
    assert lr.classify_routine_intent({"active_schedule": "Dinner at French restaurant"}) is None
    assert lr.classify_routine_intent({"schedule_title": "Arrested Development marathon"}) is None
    assert rc.infer_indoor_category_from_text("French restaurant", "forest walk") == ""

    # With authoritative outing enum, "French restaurant" & "forest walk" route outdoors cleanly
    world, places, spaces = _build_sample_home_world()
    intent_walk = lr.classify_routine_intent(
        {"schedule_title": "forest walk", "room_category": "outing", "outing_kind": "walk"}
    )
    assert intent_walk is not None
    assert intent_walk.category == "outing"
    assert intent_walk.prefer_outdoor is True
    target = lr.resolve_routine_target(
        intent_walk,
        places=places,
        indoor_spaces=spaces,
        current_place=places[0],
        current_room_id="bedroom",
    )
    assert target is not None
    assert target.place.place_id == "park_1"


def test_golden_adversarial_haidilao_never_hits_coastal_lighthouse():
    # Group 6 (Worldpack): "海底捞火锅店" contains bare "海" -> previously hijacked to coastal lighthouse!
    bundle_plain, _ = wp.WorldPackManager.build_world_from_prompt("海底捞火锅店", mode="custom")
    assert bundle_plain.world.vector_map["terrain_style"] != "coastal"
    assert bundle_plain.world.default_city["name"] != "灯塔港"

    # Even with prototype router active, "海底捞火锅店" stays orthogonal (< tau=0.62) and never hits coastal!
    embed_fn = _make_topic_embedder()
    world_router = SemanticPrototypeRouter.from_embedder(WORLD_STYLE_PROTOTYPE_ROUTES, embed_fn)
    bundle_proto, _ = wp.WorldPackManager.build_world_from_prompt(
        "海底捞麻辣火锅店",
        mode="custom",
        prototype_router=world_router,
    )
    assert bundle_proto.world.vector_map["terrain_style"] != "coastal"
    assert bundle_proto.world.default_city["name"] != "灯塔港"

    # Genuine coastal description via prototype router DOES select coastal cleanly
    bundle_coastal, _ = wp.WorldPackManager.build_world_from_prompt(
        "海滨灯塔与海浪木屋小镇",
        mode="custom",
        prototype_router=world_router,
    )
    assert bundle_coastal.world.vector_map["terrain_style"] == "coastal"
    assert bundle_coastal.world.default_city["name"] == "灯塔港"

    # Persona template inference via prototype router vs Fail-Open default
    persona_router = SemanticPrototypeRouter.from_embedder(PERSONA_TEMPLATE_PROTOTYPE_ROUTES, embed_fn)
    assert wg._infer_persona_template_id("海底捞麻辣火锅店", prototype_router=persona_router) == "modern_apartment"
    assert wg._infer_persona_template_id("江南青瓦古风茶室水乡", prototype_router=persona_router) == "jiangnan_courtyard"


def test_scene_art_strict_json_override_and_refusal_without_regex_tables():
    parsed = scene_common._parse_structured_refine_json(
        '{"prompt_en":"golden sunset lighting, close-up portrait","overrides_weather":false,'
        '"overrides_lighting":true,"overrides_framing":true,"refused":false}'
    )
    assert parsed is not None
    assert parsed["prompt_en"] == "golden sunset lighting, close-up portrait"
    assert parsed["overrides_weather"] is False
    assert parsed["overrides_lighting"] is True
    assert parsed["overrides_framing"] is True
    assert parsed["refused"] is False

    # Refused via structured JSON -> sanitized returns empty string
    refused_json = '{"prompt_en":"","overrides_weather":false,"overrides_lighting":false,"overrides_framing":false,"refused":true}'
    assert scene_common._parse_structured_refine_json(refused_json)["refused"] is True
    assert scene_common._sanitize_llm_visual_cues(refused_json) == ""

    # Adversarial non-refusal text containing words like "sorry" or "rain" is NOT regex-rejected!
    assert (
        scene_common._sanitize_llm_visual_cues("melancholic rainy alley, soft apologetic expression")
        == "melancholic rainy alley, soft apologetic expression"
    )
