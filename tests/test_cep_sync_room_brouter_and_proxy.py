"""Regression tests for CEP v1 snapshot/event sync, indoor room resolution, host weather sync,
SQLite itinerary truncation fix, BRouter transit duration & cache self-healing, and sprite/hillshade fixes.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from core.geo_gateway import GeoGateway  # noqa: E402
from core.living_routine import (  # noqa: E402
    classify_routine_intent,
    extract_structured_life_signals,
    resolve_routine_target,
)
from core.map_service import MapCompanionService  # noqa: E402
from core.routing_engine import (  # noqa: E402
    RoutingEngine,
    estimate_routed_duration_min,
    is_brouter_fake_45kmh_duration,
)
from core.sleep_sync import map_schedule_item_to_place  # noqa: E402
from core.weather_service import (  # noqa: E402
    get_local_time_info,
    weather_info_from_host_snapshot,
)
from core.world_models import (  # noqa: E402
    IndoorSpace,
    PlaceNode,
    PresenceState,
    RoomSpec,
    TransitEdge,
    World,
)
from transport.handlers_core import tile_proxy  # noqa: E402
from transport.http_core import STANDALONE, NeutralRequest, RouterContext  # noqa: E402


def _make_alpine_service(tmp_dir: Path) -> tuple[MapCompanionService, World, PlaceNode, PlaceNode, PlaceNode, IndoorSpace]:
    svc = MapCompanionService(
        plugin_root=ROOT,
        data_dir=tmp_dir,
        config={"default_role_id": "role_pianist", "default_role_name": "林澄", "enable_online_routing": True},
        offline_weather_only=True,
    )
    world = World(
        world_id="alpine_world",
        role_id="role_pianist",
        role_name="林澄",
        name="阿尔卑斯冬日",
        mode="real",
        default_city={"name": "苏黎世", "timezone": "Europe/Zurich", "lat": 47.3769, "lng": 8.5417},
    )
    svc.storage.upsert_world(world)
    apt = PlaceNode(
        place_id="zurich:apartment",
        world_id=world.world_id,
        name="苏黎世公寓",
        city="苏黎世",
        kind="home",
        fog_state="home",
        lat=47.3769,
        lng=8.5417,
        timezone="Europe/Zurich",
        indoor_space_id="indoor:zurich_apartment",
    )
    park = PlaceNode(
        place_id="zurich:city_park",
        world_id=world.world_id,
        name="苏黎世湖畔公园",
        city="苏黎世",
        kind="park",
        lat=47.3663,
        lng=8.5450,
        timezone="Europe/Zurich",
    )
    geneva = PlaceNode(
        place_id="geneva:festival_hall",
        world_id=world.world_id,
        name="日内瓦音乐节大厅",
        city="日内瓦",
        kind="landmark",
        lat=46.2044,
        lng=6.1432,
        timezone="Europe/Zurich",
    )
    concert = PlaceNode(
        place_id="zurich:tonhalle",
        world_id=world.world_id,
        name="苏黎世交响音乐厅",
        city="苏黎世",
        kind="landmark",
        lat=47.3660,
        lng=8.5380,
        timezone="Europe/Zurich",
    )
    for p in (apt, park, geneva, concert):
        svc.storage.upsert_place(p)

    space = IndoorSpace(
        space_id="indoor:zurich_apartment",
        world_id=world.world_id,
        place_id=apt.place_id,
        name="苏黎世公寓",
        rooms=[
            RoomSpec(room_id="living_room", name="客厅 / 暖桌角", kind="living", furniture=[{"type": "sofa"}]),
            RoomSpec(room_id="piano_room", name="琴房", kind="music", furniture=[{"type": "piano"}]),
            RoomSpec(room_id="bedroom", name="卧室", kind="bedroom", furniture=[{"type": "bed"}]),
            RoomSpec(room_id="kitchen", name="餐厨角", kind="kitchen", furniture=[{"type": "dining_table"}]),
            RoomSpec(room_id="study", name="书房", kind="study", furniture=[{"type": "desk"}]),
        ],
    )
    svc.storage.upsert_indoor_space(space)
    # Remove auto-bootstrapped default world so alpine_world is the sole world
    with svc.storage._lock:
        svc.storage._conn.execute("DELETE FROM worlds WHERE world_id != ?", (world.world_id,))
        svc.storage._conn.execute("DELETE FROM places WHERE world_id != ?", (world.world_id,))
        svc.storage._conn.execute("DELETE FROM indoor_spaces WHERE world_id != ?", (world.world_id,))
        svc.storage._conn.execute("DELETE FROM presence_state WHERE world_id != ?", (world.world_id,))
    svc.storage.upsert_presence(
        PresenceState(
            role_id="role_pianist",
            world_id=world.world_id,
            current_place_id=park.place_id,
            room_id="living_room",
            state="staying",
            activity="抵达苏黎世湖畔公园",
            status_line="透过高窗落进屋里的天光很淡，桌上的书页与茶杯安静摆在顺手的位置。",
            current_lat=park.lat,
            current_lng=park.lng,
        )
    )
    return svc, world, apt, park, geneva, space


class _MockCepV1Host:
    """Minimal neutral CEP v1 private_companion host mock (zero map concepts)."""

    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot
        self.handlers: dict[str, list[Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def register_context_provider(self, provider_id: str, **kwargs: Any) -> str:
        return f"ctx:{provider_id}"

    def subscribe_event(self, topic: str, handler: Any, **kwargs: Any) -> str:
        self.handlers.setdefault(topic, []).append(handler)
        return f"ev:{topic}"

    def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
        self.calls.append(("get_companion_snapshot", {"user_id": user_id, "role_id": role_id}))
        return dict(self.snapshot)

    async def emit(self, topic: str, payload: dict[str, Any]) -> list[Any]:
        import inspect
        out: list[Any] = []
        for fn in self.handlers.get(topic, []):
            res = fn(payload)
            if inspect.isawaitable(res):
                res = await res
            out.append(res)
        return out


# ---------------------------------------------------------------------------
# 1 & 2. CEP v1 snapshot/event sync, role_id mapping, schedule priority & piano_room resolution
# ---------------------------------------------------------------------------
def test_piano_room_resolution_under_structured_signals() -> None:
    """Regression: 苏黎世公寓琴房 + 下午深度练琴与弱音踏板校验 MUST map to piano_room even with joy=6.0 structured signals."""
    with tempfile.TemporaryDirectory() as td:
        svc, world, apt, _park, _gen, _space = _make_alpine_service(Path(td))
        try:
            snap = {
                "connected": True,
                "role_id": "role-1000000001-0000000000000001",
                "timezone_policy": {"timezone_mode": "follow_user", "effective_role_timezone": "Asia/Shanghai"},
                "mood_axes": {"joy": 6.0, "anger": 1.0, "sadness": 1.0, "fear": 1.0},
                "role_state": {
                    "revision": 1343,
                    "location": "苏黎世公寓琴房",
                    "busy": "捧着甜红茶暖开指尖进了琴房，正把标满批注的乐谱摊在谱架上，专心磨冬季独奏会安静乐段的弱音踏板与半踏板过渡",
                    "mood_summary": "喝过甜红茶才坐回琴凳上，一个人安静抠弱音踏板的共鸣和过渡",
                },
                "active_calendar_item": {
                    "id": "planned-f739",
                    "title": "下午深度练琴与弱音踏板校验",
                    "detail": "冬季独奏会弱音踏板过渡练习",
                    "presence": "深度练琴中",
                    "room_category": "music",
                    "activity_kind": "music",
                    "interruptibility": "busy",
                },
            }
            structured = extract_structured_life_signals(snap)
            assert structured is not None
            intent = classify_routine_intent(snap, structured=structured)
            assert intent is not None
            assert intent.category == "music"
            assert intent.label == "下午深度练琴与弱音踏板校验"
            assert "弱音踏板" in intent.status_line
            assert "透过高窗" not in intent.status_line

            places = svc.storage.list_places(world.world_id)
            spaces = svc.storage.list_indoor_spaces(world.world_id)
            target = resolve_routine_target(
                intent,
                places=places,
                indoor_spaces=spaces,
                current_place=apt,
                current_room_id="living_room",
                structured=structured,
            )
            assert target is not None
            assert target.place.place_id == "zurich:apartment"
            assert target.room is not None
            assert target.room.room_id == "piano_room"

            # map_schedule_item_to_place MUST also resolve piano_room (NOT empty "") for neutral CEP calendar items!
            mapped_place, mapped_room_id = map_schedule_item_to_place(
                snap["active_calendar_item"],
                world,
                places,
                spaces,
            )
            assert mapped_place is not None and mapped_place.place_id == "zurich:apartment"
            assert mapped_room_id == "piano_room"
        finally:
            svc.storage.close()


@pytest.mark.asyncio
async def test_cep_v1_bootstrap_sync_role_alias_and_autonomous_suppression() -> None:
    """CEP v1 connect pulls full snapshot, merges orphan presence row, replaces stale autonomous_daily, and blocks hijacks."""
    with tempfile.TemporaryDirectory() as td:
        svc, world, apt, park, _gen, _space = _make_alpine_service(Path(td))
        try:
            pc_role_id = "role-1000000001-0000000000000001"
            # Seed stale duplicate orphan presence_state row AND stale unfinished autonomous_daily fake trip!
            svc.storage.upsert_presence(
                PresenceState(
                    role_id=pc_role_id,
                    world_id=world.world_id,
                    current_place_id=apt.place_id,
                    room_id=None,
                    activity="停留在苏黎世公寓",
                )
            )
            now = datetime.now(timezone.utc)
            sh_today_start = (
                get_local_time_info("Asia/Shanghai")["local_dt"]
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .astimezone(timezone.utc)
            )
            breakfast_start = max(sh_today_start + timedelta(minutes=1), now - timedelta(hours=5))
            breakfast_end = max(breakfast_start + timedelta(minutes=10), now - timedelta(hours=4))
            piano_start = max(sh_today_start + timedelta(minutes=2), now - timedelta(minutes=30))
            piano_end = max(piano_start + timedelta(minutes=30), now + timedelta(minutes=90))
            svc.storage.upsert_itinerary_leg(
                {
                    "id": "auto_fake_park",
                    "world_id": world.world_id,
                    "role_id": "role_pianist",
                    "seq": 1,
                    "place_id": park.place_id,
                    "room_id": "",
                    "title": "骑车去湖畔公园",
                    "planned_depart_at": (now - timedelta(minutes=5)).isoformat(timespec="seconds"),
                    "planned_arrive_at": (now + timedelta(minutes=40)).isoformat(timespec="seconds"),
                    "dwell_minutes": 45,
                    "status": "planned",
                    "source": "autonomous_daily",
                }
            )

            host_snapshot = {
                "available": True,
                "role_id": pc_role_id,
                "role_name": "林澄",
                "user_id": "u_1000000001",
                "timezone_policy": {"timezone_mode": "follow_user", "effective_role_timezone": "Asia/Shanghai"},
                "mood_axes": {"joy": 6.0, "anger": 1.0, "sadness": 1.0, "fear": 1.0},
                "life_lease": {"owner": "practice", "kind": "focus"},
                "active_episode": None,
                "role_state": {
                    "revision": 1343,
                    "updated_at": now.isoformat(timespec="seconds"),
                    "location": "苏黎世公寓琴房",
                    "busy": "捧着甜红茶暖开指尖进了琴房，正把标满批注的乐谱摊在谱架上",
                    "mood_summary": "心里稳当踏实",
                },
                "active_calendar_item": {
                    "id": "cal_piano_afternoon",
                    "title": "下午深度练琴与弱音踏板校验",
                    "detail": "冬季独奏会排练",
                    "start_at": piano_start.isoformat(timespec="seconds"),
                    "end_at": piano_end.isoformat(timespec="seconds"),
                    "duration_minutes": 120,
                    "presence": "深度练琴中",
                    "interruptibility": "busy",
                    "status": "active",
                },
                "today_calendar_items": [
                    {
                        "id": "cal_morning_breakfast",
                        "title": "清晨早餐与红茶",
                        "activity_kind": "meal",
                        "room_category": "kitchen",
                        "start_at": breakfast_start.isoformat(timespec="seconds"),
                        "end_at": breakfast_end.isoformat(timespec="seconds"),
                        "duration_minutes": 60,
                        "status": "completed",
                    },
                    {
                        "id": "cal_piano_afternoon",
                        "title": "下午深度练琴与弱音踏板校验",
                        "activity_kind": "music",
                        "room_category": "music",
                        "start_at": piano_start.isoformat(timespec="seconds"),
                        "end_at": piano_end.isoformat(timespec="seconds"),
                        "duration_minutes": 120,
                        "presence": "深度练琴中",
                        "status": "active",
                    },
                    {
                        "id": "cal_evening_dinner",
                        "title": "晚餐料理与整理乐谱",
                        "start_at": (now + timedelta(hours=2)).isoformat(timespec="seconds"),
                        "end_at": (now + timedelta(hours=3)).isoformat(timespec="seconds"),
                        "duration_minutes": 60,
                        "status": "upcoming",
                    },
                ],
                "weather": {
                    "provider": "qweather",
                    "condition": "晴间多云",
                    "temperature_c": -3.0,
                    "humidity_pct": 89,
                    "wind_kph": 17.0,
                    "observed_at": (now - timedelta(minutes=3)).isoformat(timespec="seconds"),
                    "location_name": "苏黎世",
                },
                "daily_outfit": {
                    "local_date": "2026-12-07",
                    "name": "深灰羊绒针织衫",
                    "slot": "day",
                    "prompt": "cozy dark gray cashmere sweater",
                    "style_tags": ["winter", "knit"],
                    "has_photo": False,
                },
                "body_clock": {
                    "state": "awake",
                    "is_sleeping": False,
                    "kind": "night",
                    "workload_score": 40,
                    "sleep_debt_minutes": 0,
                },
                "last_dream": {
                    "local_date": "2026-12-07",
                    "updated_at": now.isoformat(timespec="seconds"),
                    "summary": "梦见音乐厅的冬日回声",
                    "afterglow": "余韵悠长",
                    "recall": "clear",
                    "fragments": ["钢琴", "冬雪"],
                },
            }
            host = _MockCepV1Host(host_snapshot)
            bridge = CompanionBridge(svc)
            svc.attach_hooks(
                companion_connected_fn=lambda: bridge.is_connected,
                companion_snapshot_fn=bridge.get_companion_snapshot,
                role_profile_fn=bridge.get_connected_role_profile,
            )

            assert bridge.try_register(host_api=host) is True

            # 1. Only the canonical role is active. Preserve orphaned data for owner review.
            presences = svc.storage.list_presences()
            assert [p.role_id for p in presences] == ["role_pianist"]
            assert svc.storage.get_presence(pc_role_id).current_place_id == apt.place_id

            # 2. Bidirectional role_id mapping resolves role_pianist <-> role-1000000001-...
            assert bridge.resolve_host_role_id("role_pianist") == pc_role_id
            assert bridge.resolve_map_role_id(pc_role_id) == "role_pianist"

            # 3. Presence immediately reconciled to 苏黎世公寓 · 琴房 with authentic activity & status_line!
            pres = svc.storage.get_presence("role_pianist")
            assert pres is not None
            assert pres.current_place_id == "zurich:apartment"
            assert pres.room_id == "piano_room"
            assert pres.activity == "下午深度练琴与弱音踏板校验"
            assert "甜红茶" in pres.status_line

            # 4. Stale autonomous_daily fake trip cancelled; companion_schedule legs saved with room_ids!
            fake_leg = svc.storage.get_itinerary_leg("auto_fake_park")
            assert fake_leg is not None and fake_leg["status"] == "cancelled"
            itin = svc.get_itinerary(role_id="role_pianist", world_id=world.world_id)
            by_id = {lg["id"]: lg for lg in itin["legs"]}
            assert "cal_piano_afternoon" in by_id
            assert by_id["cal_piano_afternoon"]["room_id"] == "piano_room"
            assert by_id["cal_morning_breakfast"]["status"] == "completed"
            assert by_id["cal_morning_breakfast"]["room_id"] == "kitchen"

            # 5. Autonomous planner & advancer strictly refuse to hijack while host owns schedule/location!
            auto_plan = await svc.plan_autonomous_itinerary(role_id="role_pianist", world_id=world.world_id, force=False)
            assert auto_plan["planned"] is False
            assert auto_plan["reason"] == "companion_agenda_authoritative"

            # 6. Real-time role.state_changed(kind="role_state") moves her into study smoothly!
            host.snapshot["role_state"] = {
                "revision": 1344,
                "location": "苏黎世公寓书房",
                "busy": "在书桌前整理独奏会曲目注释",
            }
            host.snapshot["active_calendar_item"] = {
                "id": "cal_study_notes",
                "title": "整理曲目注释与书房阅读",
                "start_at": now.isoformat(timespec="seconds"),
                "end_at": (now + timedelta(minutes=60)).isoformat(timespec="seconds"),
                "presence": "书房整理中",
            }
            await host.emit(
                "role.state_changed",
                {
                    "kind": "role_state",
                    "role_id": pc_role_id,
                    "revision": 1344,
                    "location": "苏黎世公寓书房",
                    "busy": "在书桌前整理独奏会曲目注释",
                },
            )
            pres2 = svc.storage.get_presence("role_pianist")
            assert pres2 is not None
            assert pres2.room_id == "study"
            assert pres2.activity == "整理曲目注释与书房阅读"
            assert "书桌前整理" in pres2.status_line

            # 7. Dual-side weather consistency + cottage_room_sync.window refreshed (zero stale 小雪!)
            boot = await svc.get_bootstrap(role_id="role_pianist", world_id=world.world_id, scope="private")
            assert boot["scene_snapshot"]["weather"]["condition"] == "晴间多云"
            assert boot["scene_snapshot"]["weather"]["temperature_c"] == -3.0
            assert boot["scene_snapshot"]["weather"]["source"] == "host:qweather"
            assert boot["cottage_room_sync"]["window"]["weather_label"] == "晴间多云"
            assert boot["cottage_room_sync"]["window"]["weather_code"] == "partly_cloudy"
            assert boot["daily_outfit"]["name"] == "深灰羊绒针织衫"
            assert boot["daily_outfit"]["summary"] == "深灰羊绒针织衫"
            assert boot["body_clock"]["state"] == "awake"
            assert boot["last_dream"]["summary"] == "梦见音乐厅的冬日回声"
            assert boot["last_dream"]["mood"] == "余韵悠长"

            # 8. role.state_changed(kind="schedule") carrying BOTH nested schedule dict AND top-level items!
            # Clamp inside current local day so late-night runs (e.g. 23:45) never spill past midnight
            shanghai_local = get_local_time_info("Asia/Shanghai")["local_dt"]
            day_end_utc = shanghai_local.replace(hour=23, minute=55, second=0, microsecond=0).astimezone(timezone.utc)
            ev_end_dt = min(day_end_utc, now + timedelta(hours=4))
            ev_start_dt = min(ev_end_dt - timedelta(minutes=10), now + timedelta(hours=3))
            new_ev_start = ev_start_dt.isoformat(timespec="seconds")
            new_ev_end = ev_end_dt.isoformat(timespec="seconds")
            await host.emit(
                "role.state_changed",
                {
                    "kind": "schedule",
                    "action": "schedule.updated",
                    "role_id": pc_role_id,
                    "schedule": {"source": "state_api"},
                    "items": [
                        {
                            "id": "cal_night_tea",
                            "title": "睡前热茶与钢琴曲谱整理",
                            "room_category": "music",
                            "start_at": new_ev_start,
                            "end_at": new_ev_end,
                            "duration_minutes": 60,
                            "presence": "整理乐谱",
                            "interruptibility": "free",
                            "status": "upcoming",
                        }
                    ],
                },
            )
            itin_after = svc.get_itinerary(role_id="role_pianist", world_id=world.world_id)
            assert any(lg["id"] == "cal_night_tea" and lg["room_id"] == "piano_room" for lg in itin_after["legs"])
        finally:
            svc.storage.close()


# ---------------------------------------------------------------------------
# 3. Host weather freshness, universal timezone/bilingual matching & city-mismatch fallback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_weather_preserves_observation_until_its_actual_expiry(tmp_path: Path) -> None:
    import asyncio
    from dataclasses import replace
    from unittest.mock import AsyncMock
    from core.weather_service import WeatherService
    from core.world_models import WeatherInfo

    now = datetime(2026, 12, 7, 17, 50, tzinfo=timezone.utc)
    observation = {
        "temperature_c": 0, "humidity_pct": 0, "wind_kph": 0, "weather_code": 67,
        "observed_at": (now - timedelta(minutes=89)).isoformat(), "location_name": "Zurich",
    }
    assert weather_info_from_host_snapshot(
        observation, place_city="日内瓦", place_id="zurich:one", place_timezone="Europe/Zurich",
        now_utc=now, max_age_seconds=5400,
    ) is None
    svc = MapCompanionService(data_dir=tmp_path, config={"enable_online_routing": False}, offline_weather_only=True)
    try:
        rid, world, _, p = svc.resolve_active_context()
        world = replace(world, mode="real")
        place = replace(p, city="苏黎世")
        target = dict(world=world, place=place, eff_tz="Europe/Zurich", allow_cached_host=True)
        cold = svc._resolve_host_weather_if_fresh(**target, companion_snapshot={"weather": observation}, now_utc=now)
        assert cold.weather_code == 67 and cold.wind_kph == cold.humidity_pct == 0
        assert svc._resolve_host_weather_if_fresh(**target, now_utc=now).fetched_at == cold.fetched_at
        for elapsed in (60, 120):
            assert svc._resolve_host_weather_if_fresh(**target, now_utc=now + timedelta(seconds=elapsed)) is None
        assert svc._resolve_live_user_timezone({"device": {"timezone": "bad/zone"}}, "Europe/Paris") == "Europe/Paris"

        clear = WeatherInfo(source="open-meteo", fetched_at=now.isoformat())
        rain = replace(clear, code="rain", fetched_at=(now + timedelta(minutes=2)).isoformat())
        svc._record_weather_shift(world, place, clear)
        svc._record_weather_shift(replace(world, world_id="elsewhere"), place, rain)
        with patch.object(svc.storage, "add_proactive_candidate", side_effect=RuntimeError("disk")):
            with pytest.raises(RuntimeError):
                svc._record_weather_shift(world, place, rain)
        with patch.object(svc.storage, "add_proactive_candidate") as save:
            await asyncio.gather(*(asyncio.to_thread(svc._record_weather_shift, world, place, rain) for _ in range(8)))
            assert save.call_count == 1
    finally:
        svc.close()

    service = WeatherService(ttl_seconds=3600)
    opts = dict(lat=45.0, lng=5.0, tz_name="UTC", city="fixture")
    raw = dict(temperature_2m=0, relative_humidity_2m=0, wind_speed_10m=0, time=now.isoformat(), weather_code=67)
    payload = json.dumps({"current": raw}).encode()
    fake = AsyncMock(side_effect=[
        (503, b"", ""), (200, payload, "application/json"), (200, b'{"current":{"weather_code":67}}', ""),
    ])
    with patch("core.weather_service.http_get_bytes", fake):
        assert (await service.get_weather(**opts, now_utc=now)).source == "fallback"
        assert (await service.get_weather(**opts, now_utc=now + timedelta(seconds=59))).source == "fallback"
        recovered = await service.get_weather(**opts, now_utc=now + timedelta(seconds=61))
        warm = await service.get_weather(**opts, now_utc=now + timedelta(minutes=3))
        sync = service.get_weather_sync(**opts, now_utc=now + timedelta(minutes=3))
        assert recovered.source == "open-meteo" and warm.weather_code == sync.weather_code == 67
        assert warm.fetched_at == recovered.fetched_at == sync.fetched_at
        assert warm.adverse_level == sync.adverse_level == recovered.adverse_level and warm.wind_kph == 0
        stale = await service.get_weather(**opts, now_utc=now + timedelta(minutes=4), force_refresh=True)
        assert stale.source == "open-meteo:stale_cache" and stale.weather_code == 67 and stale.fetched_at == recovered.fetched_at
        assert fake.await_count == 3

    service = WeatherService(ttl_seconds=12 * 3600)
    day = now.replace(hour=12)
    clear = WeatherInfo(source="open-meteo", weather_code=0, icon="sun", fetched_at=day.isoformat())
    with patch.object(service, "_fetch_open_meteo", AsyncMock(return_value=clear)):
        assert (await service.get_weather(**opts, now_utc=day)).icon == "sun"
        late = await service.get_weather(**opts, now_utc=day.replace(hour=22))
        assert late.icon == "moon" and late.weather_code == 0
        assert service.get_weather_sync(**opts, now_utc=day.replace(hour=22)).icon == "moon"


def test_host_weather_freshness_and_city_fallback() -> None:
    now = datetime(2026, 12, 7, 7, 0, 0, tzinfo=timezone.utc)
    fresh_zurich = {
        "provider": "qweather",
        "condition": "晴间多云",
        "temperature_c": -3.0,
        "humidity_pct": 89,
        "wind_kph": 17.0,
        "observed_at": (now - timedelta(minutes=5)).isoformat(),
        "location_name": "Zurich",
    }
    w_ok = weather_info_from_host_snapshot(
        fresh_zurich,
        place_city="苏黎世",
        place_name="苏黎世公寓",
        place_id="zurich:apartment",
        place_timezone="Europe/Zurich",
        tz_name="Asia/Shanghai",
        now_utc=now,
    )
    assert w_ok is not None
    assert w_ok.condition == "晴间多云"
    assert w_ok.temperature_c == -3.0
    assert w_ok.code == "partly_cloudy"
    assert w_ok.source == "host:qweather"

    # Verified multilingual alias, independent of the display timezone.
    fresh_lisbon = {**fresh_zurich, "location_name": "Lisbon"}
    w_tz = weather_info_from_host_snapshot(
        fresh_lisbon,
        place_city="里斯本",
        place_name="里斯本公寓",
        place_timezone="Europe/Lisbon",
        tz_name="Asia/Shanghai",
        now_utc=now,
    )
    assert w_tz is not None and w_tz.temperature_c == -3.0

    # 22 min old host weather is STILL valid within 90 min host window (no premature fallback to MD5 fake snow!)
    still_valid = {**fresh_zurich, "observed_at": (now - timedelta(minutes=22)).isoformat()}
    w_22 = weather_info_from_host_snapshot(still_valid, place_city="苏黎世", tz_name="Asia/Shanghai", now_utc=now)
    assert w_22 is not None and w_22.temperature_c == -3.0

    # Expired (>90 min) -> None (falls back to Open-Meteo)
    stale = {**fresh_zurich, "observed_at": (now - timedelta(minutes=95)).isoformat()}
    assert weather_info_from_host_snapshot(stale, place_city="苏黎世", tz_name="Asia/Shanghai", now_utc=now) is None

    # City mismatch (Zurich weather when visiting Geneva) -> None (falls back to Open-Meteo)
    assert (
        weather_info_from_host_snapshot(
            fresh_zurich,
            place_city="日内瓦",
            place_name="日内瓦音乐节大厅",
            place_timezone="Europe/Geneva",
            tz_name="Asia/Shanghai",
            now_utc=now,
        )
        is None
    )


# ---------------------------------------------------------------------------
# 4. SQLite list_itinerary_legs no-truncation fix
# ---------------------------------------------------------------------------
def test_calendar_complete_empty_is_scoped_and_replay_safe(tmp_path: Path) -> None:
    from memory_fixture import private_target

    svc, world, apt, park, _, _ = _make_alpine_service(tmp_path)
    rid, wid = world.role_id, world.world_id
    now = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
    day = dict(calendar_date="2026-12-15", calendar_timezone="Europe/Zurich", calendar_source="companion",
               calendar_complete=True, calendar_revision=10)
    meeting = {"title": "同名活动", "place_id": apt.place_id, "room_id": "study",
               "start_at": "11:00", "duration_minutes": 35}
    rows = [meeting, meeting, {**meeting, "room_id": "piano_room"},
            {**meeting, "start_at": "13:00"}, {**meeting, "id": "outing", "place_id": park.place_id}]

    def commit(items, rev, **changes):
        return svc.commit_schedule_items(rid, items, calendar={**day, "calendar_revision": rev, **changes}, now_utc=now)

    def plans():
        return svc.storage.list_itinerary_legs(wid, rid, statuses=("planned",))

    try:
        svc.attach_hooks(memory_target_fn=private_target("first"))
        svc.storage.upsert_itinerary_leg({
            "world_id": wid, "role_id": rid, "id": "manual", "place_id": park.place_id, "source": "user_queue",
            "planned_depart_at": "2026-12-15T11:10:00+00:00",
        })
        confirmed = commit(rows, 10)
        assert confirmed["accepted"] and confirmed["planned_legs"] == 4 and confirmed["deduplicated"] == 1
        assert {x["room_id"] for x in confirmed["legs"]} == {"study", "piano_room", ""}
        assert all(x["activity_ends_at"] > x["planned_depart_at"] for x in confirmed["legs"])
        assert len(plans()) == 5
        assert not commit([], 9)["accepted"]
        assert commit(rows, 10)["reason"] == "duplicate"
        assert not commit([], 10)["accepted"]
        assert not commit([], 11, calendar_source="other")["accepted"]
        assert not commit([], 11, calendar_timezone="invalid")["accepted"]
        assert not commit([], 11, calendar_complete="true")["accepted"]
        assert not commit([], 11, calendar_complete=False)["cancelled"]
        assert not commit([{"id": "truncated", "title": "bad"}], 12)["cancelled"]
        assert not commit([], 13, calendar_date="2026-12-16")["cancelled"]
        assert len(plans()) == 5
        svc.attach_hooks(memory_target_fn=private_target("second"))
        assert not plans() and not commit([], 20)["cancelled"]
        assert commit(rows, 21)["planned_legs"] == 4
        svc.attach_hooks(memory_target_fn=private_target("first"))
        assert len(plans()) == 5
        assert commit([], 14)["cancelled"] == 4
        assert [r["id"] for r in plans()] == ["manual"]
        assert not commit(rows, 13)["accepted"]
        svc.attach_hooks(memory_target_fn=private_target("second"))
        assert len(plans()) == 4
        gone = commit([{"id": "outing", "status": "cancelled"}], 22, calendar_complete=False)
        assert gone["cancelled"] == 1 and len(plans()) == 3
        modified = commit([{**meeting, "id": "outing", "place_id": park.place_id, "start_at": "15:00"}], 23)
        assert modified["planned_legs"] == 1 and len(plans()) == 1
        stale = commit([{**meeting, "start_at": "07:00", "minutes": 5}], 24)
        assert stale["legs"][0]["status"] == "skipped" and not plans()
    finally:
        svc.close()


def test_list_itinerary_legs_never_truncates_today_or_upcoming_behind_old_history() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc, world, apt, park, _gen, _space = _make_alpine_service(Path(td))
        try:
            now = datetime.now(timezone.utc)
            # Seed 32 old completed legs from 4 days ago (previously filled LIMIT 24 completely!)
            for i in range(32):
                old_dt = now - timedelta(days=4, hours=i % 12, minutes=i)
                svc.storage.upsert_itinerary_leg(
                    {
                        "id": f"old_leg_{i:02d}",
                        "world_id": world.world_id,
                        "role_id": "role_pianist",
                        "seq": i + 1,
                        "place_id": apt.place_id,
                        "title": f"历史日程 {i}",
                        "planned_depart_at": old_dt.isoformat(timespec="seconds"),
                        "planned_arrive_at": (old_dt + timedelta(minutes=30)).isoformat(timespec="seconds"),
                        "dwell_minutes": 30,
                        "status": "completed",
                        "source": "companion_schedule",
                    }
                )
            # Seed today's completed, arrived, and planned legs (clamped to local calendar day so midnight runs stay deterministic)
            local_today_start = (
                get_local_time_info(svc._resolve_role_display_timezone(apt))["local_dt"]
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .astimezone(timezone.utc)
            )
            local_today_end = local_today_start + timedelta(hours=23, minutes=58)
            today_next_dt = min(local_today_end, max(local_today_start + timedelta(minutes=3), now + timedelta(hours=1)))
            today_active_dt = min(today_next_dt - timedelta(minutes=1), max(local_today_start + timedelta(minutes=2), now - timedelta(minutes=15)))
            today_done_dt = min(today_active_dt - timedelta(minutes=1), max(local_today_start + timedelta(minutes=1), now - timedelta(hours=2)))
            for lid, dt, st in (
                ("today_done", today_done_dt, "completed"),
                ("today_active", today_active_dt, "arrived"),
                ("today_next", today_next_dt, "planned"),
            ):
                svc.storage.upsert_itinerary_leg(
                    {
                        "id": lid,
                        "world_id": world.world_id,
                        "role_id": "role_pianist",
                        "seq": 100,
                        "place_id": apt.place_id if lid != "today_next" else park.place_id,
                        "room_id": "piano_room" if lid == "today_active" else "",
                        "title": f"今日 {lid}",
                        "planned_depart_at": dt.isoformat(timespec="seconds"),
                        "planned_arrive_at": (dt + timedelta(minutes=45)).isoformat(timespec="seconds"),
                        "dwell_minutes": 45,
                        "status": st,
                        "source": "companion_schedule",
                    }
                )

            raw_legs = svc.storage.list_itinerary_legs(world.world_id, "role_pianist", limit=24)
            ids = [lg["id"] for lg in raw_legs]
            assert "today_done" in ids
            assert "today_active" in ids
            assert "today_next" in ids
            # Chronological ascending order preserved
            assert ids.index("today_done") < ids.index("today_active") < ids.index("today_next")

            itin = svc.get_itinerary(role_id="role_pianist", world_id=world.world_id)
            itin_ids = [lg["id"] for lg in itin["legs"]]
            assert {"today_done", "today_active", "today_next"}.issubset(set(itin_ids))
            assert "old_leg_00" not in itin_ids
        finally:
            svc.storage.close()


# ---------------------------------------------------------------------------
# 5. BRouter 45 km/h fake duration fix + dirty cache/edge self-healing
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_brouter_rail_and_tram_duration_recompute_and_dirty_cache_self_heal() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc, world, apt, _park, geneva, _space = _make_alpine_service(Path(td))
        try:
            # Verify formula directly (exact real-world 323.66 km rail & 7.43 km tram cases!)
            assert 148.0 <= estimate_routed_duration_min(323.66, "rail") <= 155.0
            assert 26.0 <= estimate_routed_duration_min(7.43, "tram") <= 31.0
            assert is_brouter_fake_45kmh_duration(323.66, 431.6, "rail") is True
            assert is_brouter_fake_45kmh_duration(7.43, 9.9, "tram") is True
            assert is_brouter_fake_45kmh_duration(22.74, 28.5, "rail") is False  # 47.9 km/h airport rail

            # 1. Live BRouter fetch for 323.66km rail (BRouter reports 25893s = 431.6 min at 45 km/h!)
            router = RoutingEngine(enable_online_routing=True, storage=svc.storage, assets_dir=ROOT / "assets")

            async def fake_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
                if "brouter.de/brouter" in url:
                    payload = json.dumps(
                        {
                            "type": "FeatureCollection",
                            "features": [
                                {
                                    "type": "Feature",
                                    "properties": {"track-length": "323660", "total-time": "25893"},
                                    "geometry": {
                                        "type": "LineString",
                                        "coordinates": [
                                            [8.5417, 47.3769],
                                            [7.4474, 46.9480],
                                            [6.1432, 46.2044],
                                        ],
                                    },
                                }
                            ],
                        }
                    ).encode("utf-8")
                    return 200, payload, "application/json"
                raise RuntimeError("valhalla unavailable")

            base_plan = router.plan_route(apt, geneva, world_mode="real", requested_mode="rail")
            with patch("core.routing_engine.http_get_bytes", side_effect=fake_http_get):
                enhanced = await router.enhance_route_async(base_plan, apt, geneva)
            assert enhanced.source == "brouter"
            assert enhanced.distance_km == 323.66
            assert 148.0 <= enhanced.duration_min <= 155.0  # 150.7 min, NOT 431.6 min!

            # 2. Dirty persisted route_cache & transit_edges self-heal automatically!
            ckey_rail = router.make_cache_key(apt.lat, apt.lng, geneva.lat, geneva.lng, "rail")
            svc.storage.put_cached_route(
                cache_key=ckey_rail,
                mode="rail",
                waypoints=[[47.3769, 8.5417], [46.2044, 6.1432]],
                distance_km=323.66,
                duration_min=431.6,
                source="brouter",
            )
            svc.storage.upsert_edge(
                TransitEdge(
                    edge_id="edge:zurich:apartment->geneva:festival_hall:rail",
                    origin="brouter_v1",
                    world_id=world.world_id,
                    from_place_id=apt.place_id,
                    to_place_id=geneva.place_id,
                    mode="rail",
                    label="城际高铁",
                    duration_min=431.6,
                    distance_km=323.66,
                    waypoints=[[47.3769, 8.5417], [46.2044, 6.1432]],
                )
            )
            svc.storage.upsert_edge(
                TransitEdge(
                    edge_id="edge:zurich:apartment->zurich:tonhalle:tram",
                    origin="brouter_v1",
                    world_id=world.world_id,
                    from_place_id=apt.place_id,
                    to_place_id="zurich:tonhalle",
                    mode="tram",
                    label="市区有轨电车",
                    duration_min=9.9,
                    distance_km=7.43,
                    waypoints=[[47.3769, 8.5417], [47.3660, 8.5380]],
                )
            )
            for source in ("manual", "unknown", "imported"):
                svc.storage.upsert_edge(TransitEdge(
                    edge_id=f"hand_{source}", world_id=world.world_id, origin=source,
                    from_place_id=geneva.place_id, to_place_id=apt.place_id,
                    mode="rail", distance_km=45.0, duration_min=60.0,
                ))
            expiry = svc.storage.get_cached_route(ckey_rail)["expires_at"]
            res = router.heal_brouter_dirty_caches(svc.storage)
            assert res["route_cache_healed"] >= 1
            assert res["edges_healed"] >= 2

            healed_rc = svc.storage.get_cached_route(ckey_rail)
            assert healed_rc is not None and 148.0 <= healed_rc["duration_min"] <= 155.0
            assert healed_rc["expires_at"] == expiry
            edges_by_id = {e.edge_id: e for e in svc.storage.list_edges(world.world_id)}
            for source in ("manual", "unknown", "imported"):
                assert edges_by_id[f"hand_{source}"].duration_min == 60.0
            assert 148.0 <= edges_by_id["edge:zurich:apartment->geneva:festival_hall:rail"].duration_min <= 155.0
            assert 26.0 <= edges_by_id["edge:zurich:apartment->zurich:tonhalle:tram"].duration_min <= 31.0
        finally:
            svc.storage.close()


# ---------------------------------------------------------------------------
# 6. OpenFreeMap Sprite proxy resilience & Hillshade separate DEM source
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sprite_proxy_retry_fallback_and_hillshade_distinct_source() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc, _world, _apt, _park, _gen, _space = _make_alpine_service(Path(td))
        try:
            gw: GeoGateway = svc.geo_gateway

            # 1. Separate DEM source tile templates prevent deduplicateStyleDemSources collapse
            dem_sources = gw._build_terrain_dem_sources("/api")
            assert dem_sources["world-terrain-dem"]["tiles"][0] != dem_sources["world-hillshade-dem"]["tiles"][0]
            assert "/tiles/aws_terrarium/" in dem_sources["world-terrain-dem"]["tiles"][0]
            assert "/tiles/terrain/" in dem_sources["world-hillshade-dem"]["tiles"][0]

            # 2. Sprite JSON retry succeeds on 2nd attempt after transient 502
            attempts = {"n": 0}

            async def flaky_sprite(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
                attempts["n"] += 1
                if attempts["n"] == 1:
                    return 502, b"bad gateway", "text/plain"
                return 200, b'{"bus":{"width":16,"height":16,"x":0,"y":0}}', "application/json"

            sprite_url = "https://tiles.maps.eox.at/wmts/1.0.0/sprites/ofm_f384/ofm.json"
            with patch("core.geo_gateway.http_get_bytes", side_effect=flaky_sprite):
                body, ctype = await gw.fetch_allowlisted_proxy_url(sprite_url)
            assert attempts["n"] == 2
            assert b"bus" in body
            assert "json" in ctype

            # 3. Total upstream sprite outage returns graceful empty JSON {} (200) instead of 502!
            class _FakeServer:
                service = svc

            ctx = RouterContext(_FakeServer())
            req_sprite = NeutralRequest(
                transport=STANDALONE,
                method="GET",
                raw_path="/api/tile-proxy.json",
                query={"url": "https://tiles.maps.eox.at/wmts/1.0.0/sprites/ofm_f384/ofm_outage"},
                path_params={"suffix": ".json"},
            )
            with patch("core.geo_gateway.http_get_bytes", side_effect=RuntimeError("network down")):
                res = await tile_proxy(ctx, req_sprite)
            assert res.status == 200
            assert res.body == b"{}"
            assert res.headers.get("X-MC-Fallback") == "empty-sprite"

            # 4. SSRF-forbidden host with /sprites/ STILL strictly returns 403!
            req_ssrf = NeutralRequest(
                transport=STANDALONE,
                method="GET",
                raw_path="/api/tile-proxy.json",
                query={"url": "https://127.0.0.1/sprites/evil"},
                path_params={"suffix": ".json"},
            )
            res_ssrf = await tile_proxy(ctx, req_ssrf)
            assert res_ssrf.status == 403
        finally:
            svc.storage.close()
