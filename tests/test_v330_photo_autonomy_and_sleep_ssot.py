"""Comprehensive regression & contract tests for Map Companion v3.3.0 Track 3:

- Item #3: Automatic Photo Pin Sync, art_key/sha256 dedup, live photo_pinned SSE,
  accurate target-place & en-route commuting captions + real coordinate binding,
  plus inline caption edit & delete.
- Item #4: Opt-in ``auto_photo_on_arrival`` (default False), cross-place arrival only,
  sleep/indoor-hop/group guards, atomic reservation reuse.
- Item #5: Human-like ``autonomous_photo_share_mode`` (default ``"proactive_budget"``),
  fixed ``map_generate_scene_art`` (``scope_kind``, ``pin_to_place``, ``send_to_user``,
  fail-closed delivery gate), proactive structured factual context delegation to
  ``private_companion`` with graceful ``pin_only`` fallback — ZERO word-lists!
- Item #14: Single-Source-of-Truth Hard Sleep Lock, tick() order, 同频陪伴 timezone
  & solar_phase alignment (private + group), structured schedule mapping (never drops
  sleep/home blocks), real-time ``on_sleep_state_changed`` push receiver, deterministic
  ``user_id``/``role_id`` snapshot probing, and removal of broken ``sleep.status`` SQL probe.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import inspect
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.scene_art_bridge import SceneArtBridge
from core.config_defaults import (
    DEFAULT_AUTO_PHOTO_ON_ARRIVAL,
    DEFAULT_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES,
    DEFAULT_AUTONOMOUS_PHOTO_DAILY_LIMIT,
    DEFAULT_AUTONOMOUS_PHOTO_SHARE_MODE,
    normalize_auto_photo_on_arrival,
    normalize_autonomous_photo_cooldown_minutes,
    normalize_autonomous_photo_daily_limit,
    normalize_autonomous_photo_share_mode,
)
from core.living_routine import pick_organic_indoor_room, synthesize_autonomous_daily_itinerary
from core.map_service import MapCompanionService
from core.photo_autonomy import (
    AutonomousPhotoBudgetLedger,
    build_autonomous_photo_moment_payload,
    evaluate_arrival_photo_policy,
    evaluate_autonomous_photo_moment,
    format_photo_pin_caption,
)
from core.presence_fsm import build_scene_snapshot
from core.sleep_sync import (
    extract_sleep_state,
    has_authoritative_companion_agenda,
    is_ambient_slice_fresh,
    is_companion_sleeping,
    map_schedule_item_to_place,
    resolve_authoritative_home_bedroom,
    resolve_authoritative_timezone,
)
from core.world_models import (
    IndoorSpace,
    PlaceNode,
    PresenceState,
    RoomSpec,
    WeatherInfo,
    World,
)

# Valid 1x1 PNG fixtures (distinct payloads for sha256 dedup tests)
PNG_A = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
PNG_B = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _seed_european_city_world(svc: MapCompanionService, *, role_id: str = "role_sync") -> tuple[World, PlaceNode, PlaceNode, IndoorSpace]:
    """Create a generic European-timezone world (home apartment + bedroom + historic cafe) with zero personal lore."""
    world = World(
        world_id="world_alpine_city",
        role_id=role_id,
        role_name="测试伙伴",
        name="阿尔卑斯湖畔城",
        mode="real",
        default_center={"lat": 47.3769, "lng": 8.5417, "zoom": 13},
        default_city={"name": "苏黎世", "timezone": "Europe/Zurich"},
    )
    svc.storage.upsert_world(world)

    home_space = IndoorSpace(
        space_id="indoor:alpine_apt",
        world_id=world.world_id,
        place_id="city:home_apt",
        name="老城暖光公寓",
        rooms=[
            RoomSpec(room_id="living", name="客厅", kind="living", x=0, y=0, w=200, h=160),
            RoomSpec(room_id="bedroom", name="卧室", kind="bedroom", x=200, y=0, w=180, h=160),
            RoomSpec(room_id="study", name="书房", kind="study", x=0, y=160, w=180, h=140),
        ],
    )
    svc.storage.upsert_indoor_space(home_space)

    home_place = PlaceNode(
        place_id="city:home_apt",
        world_id=world.world_id,
        name="老城暖光公寓",
        city="苏黎世",
        kind="home",
        indoor_or_outdoor="indoor",
        lat=47.3769,
        lng=8.5417,
        timezone="Europe/Zurich",
        indoor_space_id=home_space.space_id,
        fog_state="home",
        visit_count=20,
    )
    cafe_place = PlaceNode(
        place_id="city:central_cafe",
        world_id=world.world_id,
        name="街角古典咖啡馆",
        city="苏黎世",
        kind="cafe",
        indoor_or_outdoor="indoor",
        lat=47.3712,
        lng=8.5423,
        timezone="Europe/Zurich",
        fog_state="known",
        visit_count=3,
    )
    svc.storage.upsert_place(home_place)
    svc.storage.upsert_place(cafe_place)

    presence = PresenceState(
        role_id=role_id,
        world_id=world.world_id,
        current_place_id=home_place.place_id,
        room_id="living",
        state="staying",
        presence_mode="observing",
        co_present=False,
        current_lat=home_place.lat,
        current_lng=home_place.lng,
        activity="在客厅看窗外",
    )
    svc.storage.activate_presence(presence)
    return world, home_place, cafe_place, home_space


class TestSleepSSOTAndTimezoneAlignment(unittest.TestCase):
    """Tests #1, #2, #3 — Fig. 13 Hard Sleep Lock, 同频陪伴 Timezone, Wake-up Transition."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=Path(self._tmp.name),
            config={
                "default_role_id": "role_sync",
                "user_home_timezone": "Asia/Shanghai",
                "role_timezone_mode": "follow_user",
                "autonomous_itinerary_enabled": True,
            },
            offline_weather_only=True,
        )
        self.world, self.home_place, self.cafe_place, self.home_space = _seed_european_city_world(
            self.svc, role_id="role_sync"
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def test_fig13_regression_active_sleep_0023_0823_at_0704_cst_locks_home_bedroom(self) -> None:
        """Exact Fig. 13 regression: active sleep 00:23-08:23 CST at 07:04 CST must NEVER depart to cafe!"""
        now_0704_cst = datetime(2026, 12, 4, 7, 4, 0, tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
        sleep_snapshot = {
            "connected": True,
            "user_id": "u_test_1",
            "role_id": "role_sync",
            "is_sleeping": True,
            "active_sleep_execution": {
                "resting": True,
                "kind": "sleep",
                "started_at": "2026-12-04T00:23:00+08:00",
                "planned_wake_at": "2026-12-04T08:23:00+08:00",
                "reason": "nightly_rest",
            },
            "effective_timezone": "Asia/Shanghai",
            "today_calendar_items": [
                {
                    "id": "cal_sleep_1",
                    "activity_kind": "sleep",
                    "title": "夜间睡眠",
                    "start_at": "2026-12-04T00:23:00+08:00",
                    "end_at": "2026-12-04T08:23:00+08:00",
                    "status": "active",
                },
                {
                    "id": "cal_cafe_1",
                    "activity_kind": "cafe",
                    "title": "下午咖啡小憩",
                    "start_at": "2026-12-04T16:50:00+08:00",
                    "end_at": "2026-12-04T17:50:00+08:00",
                    "place_id": self.cafe_place.place_id,
                    "status": "planned",
                },
            ],
        }
        self.svc.attach_hooks(
            companion_connected_fn=lambda: True,
            companion_snapshot_fn=lambda role_id="": sleep_snapshot,
        )

        # Plant a due cafe itinerary leg at 07:00 CST (before 07:04 CST) that previously hijacked sleep!
        self.svc.storage.replace_planned_itinerary_legs(
            self.world.world_id,
            "role_sync",
            [
                {
                    "id": "leg_cafe_due",
                    "world_id": self.world.world_id,
                    "role_id": "role_sync",
                    "seq": 1,
                    "place_id": self.cafe_place.place_id,
                    "room_id": "",
                    "title": "去街角古典咖啡馆喝咖啡",
                    "detail": "",
                    "transit_mode": "walk",
                    "planned_depart_at": (now_0704_cst - timedelta(minutes=4)).isoformat(timespec="seconds"),
                    "planned_arrive_at": (now_0704_cst + timedelta(minutes=8)).isoformat(timespec="seconds"),
                    "dwell_minutes": 45,
                    "status": "planned",
                    "source": "autonomous_daily",
                }
            ],
        )

        async def _run() -> None:
            # 1. is_companion_sleeping detects structured sleep accurately at 07:04 CST (no 06:00 bug!)
            self.assertTrue(is_companion_sleeping(sleep_snapshot, now_ts=now_0704_cst.timestamp()))
            # Also works via structured calendar item alone (even without resting flag)
            cal_only_snap = {"today_calendar_items": sleep_snapshot["today_calendar_items"]}
            self.assertTrue(is_companion_sleeping(cal_only_snap, now_ts=now_0704_cst.timestamp()))

            # 2. plan_autonomous_itinerary returns empty legs while sleeping
            plan_res = await self.svc.plan_autonomous_itinerary(
                role_id="role_sync",
                world_id=self.world.world_id,
                now_utc=now_0704_cst,
                snapshot_override=sleep_snapshot,
            )
            self.assertFalse(plan_res["planned"])
            self.assertEqual(plan_res["reason"], "sleeping")
            self.assertEqual(plan_res["legs"], [])

            # 3. synthesize_autonomous_daily_itinerary returns [] while sleeping
            synth = synthesize_autonomous_daily_itinerary(
                world_id=self.world.world_id,
                role_id="role_sync",
                places=[self.home_place, self.cafe_place],
                indoor_spaces=[self.home_space],
                current_place=self.home_place,
                now_utc=now_0704_cst,
                local_hour=7,
                companion_snapshot=sleep_snapshot,
            )
            self.assertEqual(synth, [])

            # 4. organic_indoor_stroll disabled while sleeping
            self.assertIsNone(
                pick_organic_indoor_room(
                    space=self.home_space,
                    current_room_id="bedroom",
                    local_hour=7,
                    is_sleeping=True,
                )
            )

            # 5. sync_living_routine settles presence at home_place + bedroom with status="sleeping" + planned_wake_at
            routine_res = await self.svc.sync_living_routine(
                role_id="role_sync",
                force=True,
                snapshot_override=sleep_snapshot,
                now_utc=now_0704_cst,
            )
            self.assertTrue(routine_res["moved"])
            self.assertEqual(routine_res["status"], "sleeping")
            self.assertEqual(routine_res["planned_wake_at"], "2026-12-04T08:23:00+08:00")
            self.assertEqual(routine_res["place_id"], self.home_place.place_id)
            self.assertEqual(routine_res["room_id"], "bedroom")

            # 6. advance_itinerary freezes non-home cafe departure completely!
            adv_res = await self.svc.advance_itinerary(
                role_id="role_sync",
                world_id=self.world.world_id,
                now_utc=now_0704_cst,
                snapshot_override=sleep_snapshot,
            )
            self.assertFalse(adv_res["advanced"])
            self.assertEqual(adv_res["reason"], "sleeping")

            # 7. Full tick() keeps character 100% locked at home_place / bedroom (NEVER commuting to cafe!)
            await self.svc.tick()
            presence_after = self.svc.storage.get_presence("role_sync")
            self.assertIsNotNone(presence_after)
            self.assertEqual(presence_after.state, "staying")
            self.assertEqual(presence_after.current_place_id, self.home_place.place_id)
            self.assertEqual(presence_after.room_id, "bedroom")
            self.assertIsNone(presence_after.transit)

            snap = self.svc._build_snapshot_sync(
                world=self.world,
                presence=presence_after,
                place=self.home_place,
                now_utc=now_0704_cst,
                companion_snapshot=sleep_snapshot,
            )
            self.assertEqual(snap.status, "sleeping")

        asyncio.run(_run())

    def test_follow_user_timezone_alignment_0801_cst_not_0101_night(self) -> None:
        """同频陪伴 alignment: 08:01 CST in CET city must render 08:01 / morning (NOT 01:01 / night!) in BOTH private & group."""
        dt_0801_cst = datetime(2026, 12, 4, 8, 1, 0, tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
        snap_host = {
            "connected": True,
            "effective_timezone": "Asia/Shanghai",
            "timezone_mode": "follow_user",
            "active_sleep_execution": {"resting": False},
            "is_sleeping": False,
        }
        self.svc.attach_hooks(
            companion_connected_fn=lambda: True,
            companion_snapshot_fn=lambda role_id="": snap_host,
        )

        tz = resolve_authoritative_timezone(snap_host, fallback_tz="Europe/Zurich", place_timezone="Europe/Zurich")
        self.assertEqual(tz, "Asia/Shanghai")

        presence = self.svc.storage.get_presence("role_sync")
        # Even if a weather object carries geographic CET "night", 同频陪伴 MUST stay morning!
        cet_night_weather = WeatherInfo(
            code="snow_light",
            condition="小雪",
            temperature_c=-1.0,
            humidity_pct=78,
            solar_phase="night",
            source="test",
        )
        for scope in ("private", "group"):
            scene_snap = self.svc._build_snapshot_sync(
                world=self.world,
                presence=presence,
                place=self.home_place,
                weather=cet_night_weather,
                scope_kind=scope,
                companion_snapshot=snap_host,
                now_utc=dt_0801_cst,
            )
            self.assertEqual(scene_snap.timezone, "Asia/Shanghai", f"Wrong timezone in {scope} scope")
            self.assertEqual(scene_snap.local_hour, 8, f"Wrong local_hour in {scope} scope")
            self.assertIn("08:01", scene_snap.local_time_label)
            self.assertIn(scene_snap.solar_phase, ("dawn", "morning"), f"Must be daytime, got {scene_snap.solar_phase}")
            self.assertNotEqual(scene_snap.solar_phase, "night")

    def test_wake_up_transition_and_structured_schedule_mapping(self) -> None:
        """Real-time sleep push + wake-up transition smoothly allows 16:50 cafe departure; sleep/home items never dropped."""
        bridge = CompanionBridge(self.svc)
        # 1. Real-time push: sleep starts -> immediately settles at home_place + bedroom without tick()
        push_start = bridge.on_sleep_state_changed(
            {
                "role_id": "role_sync",
                "event": "started",
                "resting": True,
                "planned_wake_at": "2026-12-04T08:23:00+08:00",
            }
        )
        self.assertTrue(push_start["accepted"])
        self.assertTrue(push_start["is_sleeping"])
        self.assertEqual(push_start["place_id"], self.home_place.place_id)
        self.assertEqual(push_start["room_id"], "bedroom")

        # Verify commit_schedule_items maps structured sleep/home items instead of dropping them!
        commit_res = self.svc.commit_schedule_items(
            "role_sync",
            [
                {
                    "id": "blk_sleep",
                    "activity_kind": "sleep",
                    "title": "夜间休眠",
                    "start_at": "2026-12-04T00:23:00+08:00",
                    "end_at": "2026-12-04T08:23:00+08:00",
                },
                {
                    "id": "blk_cafe",
                    "activity_kind": "cafe",
                    "title": "傍晚咖啡时光",
                    "place_id": self.cafe_place.place_id,
                    "start_at": "2026-12-04T16:50:00+08:00",
                    "end_at": "2026-12-04T17:45:00+08:00",
                },
            ],
        )
        self.assertEqual(commit_res["planned_legs"], 2, "Sleep block MUST NOT be silently dropped!")
        self.assertEqual(commit_res["legs"][0]["place_id"], self.home_place.place_id)
        self.assertEqual(commit_res["legs"][0]["room_id"], "bedroom")

        # 2. Real-time push: sleep finishes -> releases lock immediately
        push_end = bridge.on_sleep_state_changed(
            {"role_id": "role_sync", "event": "finished", "resting": False}
        )
        self.assertTrue(push_end["accepted"])
        self.assertFalse(push_end["is_sleeping"])

        # 3. At 16:50 CST awake, planned cafe leg smoothly departs to cafe!
        dt_1650_cst = datetime(2026, 12, 4, 16, 50, 0, tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
        awake_snap = {
            "connected": True,
            "is_sleeping": False,
            "active_sleep_execution": {"resting": False},
            "effective_timezone": "Asia/Shanghai",
            "today_calendar_items": [
                {
                    "id": "blk_cafe",
                    "activity_kind": "cafe",
                    "start_at": "2026-12-04T16:50:00+08:00",
                    "end_at": "2026-12-04T17:45:00+08:00",
                    "place_id": self.cafe_place.place_id,
                    "status": "planned",
                }
            ],
        }
        self.svc.attach_hooks(
            companion_connected_fn=lambda: True,
            companion_snapshot_fn=lambda role_id="": awake_snap,
        )

        # Suppress competing autonomous itinerary while companion agenda owns today
        async def _run() -> None:
            suppress_res = await self.svc.plan_autonomous_itinerary(
                role_id="role_sync",
                world_id=self.world.world_id,
                force=False,
                now_utc=dt_1650_cst,
                snapshot_override=awake_snap,
            )
            self.assertFalse(suppress_res["planned"])
            self.assertEqual(suppress_res["reason"], "companion_agenda_authoritative")

            # Replace legs with just the 16:50 cafe leg due now and advance!
            self.svc.storage.replace_planned_itinerary_legs(
                self.world.world_id,
                "role_sync",
                [
                    {
                        "id": "leg_cafe_1650",
                        "world_id": self.world.world_id,
                        "role_id": "role_sync",
                        "seq": 1,
                        "place_id": self.cafe_place.place_id,
                        "room_id": "",
                        "title": "傍晚咖啡时光",
                        "detail": "",
                        "transit_mode": "walk",
                        "planned_depart_at": dt_1650_cst.isoformat(timespec="seconds"),
                        "planned_arrive_at": (dt_1650_cst + timedelta(minutes=10)).isoformat(timespec="seconds"),
                        "dwell_minutes": 45,
                        "status": "planned",
                        "source": "companion_schedule",
                    }
                ],
            )
            adv = await self.svc.advance_itinerary(
                role_id="role_sync",
                world_id=self.world.world_id,
                now_utc=dt_1650_cst,
                snapshot_override=awake_snap,
            )
            self.assertTrue(adv["advanced"])
            self.assertEqual(adv["action"], "commute_started")
            self.assertEqual(adv["to_place_id"], self.cafe_place.place_id)

        asyncio.run(_run())

    def test_companion_snapshot_passes_resolved_identity_and_no_broken_sleep_status_sql(self) -> None:
        """CompanionBridge passes resolved user_id & role_id into get_companion_snapshot and never probes sleep.status."""
        captured_calls: list[dict[str, Any]] = []
        queried_sql: list[tuple[str, Any]] = []

        class _FakeStore:
            def read_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
                queried_sql.append((sql, tuple(params)))
                return []

        class _FakeHost:
            def __init__(self) -> None:
                self.controller = types.SimpleNamespace(
                    session=types.SimpleNamespace(
                        profile=types.SimpleNamespace(
                            role_id="role_sync",
                            target=types.SimpleNamespace(user_id="user_9988"),
                        ),
                        application=types.SimpleNamespace(runtime=types.SimpleNamespace(configuration_store=_FakeStore())),
                    ),
                )

            def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
                captured_calls.append({"user_id": user_id, "role_id": role_id})
                return {
                    "user_id": user_id,
                    "role_id": role_id,
                    "effective_timezone": "Asia/Shanghai",
                    "active_sleep_execution": {"resting": True, "planned_wake_at": "2026-12-04T08:23:00+08:00"},
                }

        bridge = CompanionBridge(self.svc)
        bridge._host_api = _FakeHost()
        bridge._registration_id = "reg_identity_check"
        snap = bridge.get_companion_snapshot()
        self.assertGreaterEqual(len(captured_calls), 1)
        self.assertEqual(captured_calls[0]["user_id"], "user_9988")
        self.assertEqual(captured_calls[0]["role_id"], "role_sync")
        self.assertTrue(snap["is_sleeping"])
        self.assertEqual(snap["effective_timezone"], "Asia/Shanghai")
        for sql, params in queried_sql:
            self.assertNotIn("sleep.status", sql)
            self.assertNotIn("sleep.status", params)

    def test_plan_a_role_life_timezone_sql_world_live_context_and_stale_slice_gate(self) -> None:
        """Verify all 4 Plan-A items from #891: role.life.* SQL priority, world_live_context.timezone_mode & stale slice gating."""
        # 1. SQL fallback probes role.life.timezone_mode / role.life.sleep_timezone / role.life.timezone FIRST
        captured_params: list[tuple[Any, ...]] = []

        class _FakeConfigStore:
            def read_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
                captured_params.append(tuple(params))
                return [
                    {"field_id": "role.life.timezone_mode", "value_json": json.dumps("follow_user")},
                    {"field_id": "role.life.timezone", "value_json": json.dumps("Asia/Shanghai")},
                    {"field_id": "role.profile.timezone_mode", "value_json": json.dumps("role_city")},
                    {"field_id": "role.profile.timezone", "value_json": json.dumps("Europe/Zurich")},
                ]

        bridge = CompanionBridge(self.svc)
        bridge._host_api = types.SimpleNamespace(
            controller=types.SimpleNamespace(
                runtime=types.SimpleNamespace(configuration_store=_FakeConfigStore())
            )
        )
        bridge._registration_id = "reg_tz_sql"
        prof = bridge.get_connected_role_profile()
        self.assertTrue(captured_params)
        self.assertEqual(
            captured_params[0][:3],
            ("role.life.timezone_mode", "role.life.sleep_timezone", "role.life.timezone"),
        )
        self.assertEqual(prof["timezone_mode"], "follow_user")
        self.assertEqual(prof["effective_role_timezone"], "Asia/Shanghai")

        # 2. Stale ambient slice (>4h old OR mismatched solar phase e.g. 22:30 night vs 08:01 morning) is gated out!
        dt_0801_cst = datetime(2026, 12, 4, 8, 1, 0, tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
        last_night_2230 = "2026-12-03T14:30:35+00:00"  # 22:30 CST (9.5h old & night bucket!)
        same_morning_0730 = "2026-12-03T23:30:00+00:00"  # 07:30 CST (31m old & day bucket!)
        self.assertFalse(
            is_ambient_slice_fresh(
                last_night_2230,
                now_utc=dt_0801_cst,
                effective_tz="Asia/Shanghai",
                current_solar_phase="morning",
            )
        )
        # Even 2h old across night->morning boundary (e.g. 04:50 night vs 07:05 dawn/morning) is gated!
        self.assertFalse(
            is_ambient_slice_fresh(
                "2026-12-03T20:50:00+00:00",
                now_utc=datetime(2026, 12, 4, 7, 5, 0, tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc),
                effective_tz="Asia/Shanghai",
                current_solar_phase="morning",
            )
        )
        self.assertTrue(
            is_ambient_slice_fresh(
                same_morning_0730,
                now_utc=dt_0801_cst,
                effective_tz="Asia/Shanghai",
                current_solar_phase="morning",
            )
        )

        # 3. Live get_live_location & build_standalone_ambient_context include timezone_mode and strip stale last_slice_text!
        cur_p = self.svc.storage.get_presence("role_sync")
        stale_p = PresenceState(
            **{
                **cur_p.to_dict(),
                "last_slice_text": "夜色里暖灯安静亮着，手边热茶冒着轻烟。",
                "last_slice_at": "2020-01-01T14:30:00+00:00",
            }
        )
        self.svc.storage.upsert_presence(stale_p)
        loc = bridge.get_live_location({"role_id": "role_sync", "scope_kind": "group"})
        self.assertIsNotNone(loc)
        self.assertEqual(loc["prompt_context"].get("timezone_mode"), "follow_user")
        self.assertEqual(loc["recent_slice"], "")
        self.assertNotIn("recent_slice", loc["prompt_context"])

        standalone = self.svc.build_standalone_ambient_context(role_id="role_sync", scope_kind="group")
        self.assertEqual(standalone["context"].get("timezone_mode"), "follow_user")
        self.assertNotIn("recent_slice", standalone["context"])


class TestPhotoPinSyncCaptionsAndAutonomy(unittest.TestCase):
    """Tests #4, #5, #6, #7 — Commuting Captions, Auto-Pin Dedup & SSE, LLM Tool, Arrival & Autonomy."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=Path(self._tmp.name),
            config={"default_role_id": "role_sync", "user_home_timezone": "Asia/Shanghai"},
            offline_weather_only=True,
        )
        self.world, self.home_place, self.cafe_place, self.home_space = _seed_european_city_world(
            self.svc, role_id="role_sync"
        )
        self.cbridge = CompanionBridge(self.svc)
        self.sbridge = SceneArtBridge(self.svc, companion_bridge=self.cbridge)
        self.cbridge.attach_scene_art_bridge(self.sbridge)

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def test_commuting_photo_pin_binds_interpolated_coords_and_transit_caption(self) -> None:
        """While commuting, on_photo_generated pins interpolated en-route coords + 前往...途中 caption (NEVER origin!)."""
        mid_lat, mid_lng = 47.3740, 8.5420
        now_utc = datetime.now(timezone.utc)
        commuting_presence = PresenceState(
            role_id="role_sync",
            world_id=self.world.world_id,
            current_place_id=self.home_place.place_id,  # stays on origin until arrival!
            room_id=None,
            state="commuting",
            presence_mode="observing",
            co_present=False,
            current_lat=mid_lat,
            current_lng=mid_lng,
            transit={
                "mode": "walk",
                "mode_label": "步行",
                "from_place_id": self.home_place.place_id,
                "from_place_name": self.home_place.name,
                "to_place_id": self.cafe_place.place_id,
                "to_place_name": self.cafe_place.name,
                "started_at": (now_utc - timedelta(minutes=5)).isoformat(timespec="seconds"),
                "eta_at": (now_utc + timedelta(minutes=5)).isoformat(timespec="seconds"),
                "duration_min": 10.0,
                "progress": 0.5,
                "waypoints": [[self.home_place.lat, self.home_place.lng], [mid_lat, mid_lng], [self.cafe_place.lat, self.cafe_place.lng]],
                "current_lat": mid_lat,
                "current_lng": mid_lng,
            },
        )
        self.svc.storage.upsert_presence(commuting_presence)

        res = self.cbridge.on_photo_generated(
            {
                "role_id": "role_sync",
                "scope_kind": "private",
                "image_bytes": PNG_A,
                # No place_id, empty caption -> must use en-route coords & transit caption!
                "caption": "",
            }
        )
        self.assertIsNotNone(res)
        self.assertTrue(res["pinned"])
        self.assertTrue(res["en_route"])
        self.assertAlmostEqual(res["lat"], mid_lat, places=4)
        self.assertAlmostEqual(res["lng"], mid_lng, places=4)
        self.assertIn("前往街角古典咖啡馆的步行途中", res["caption"])
        self.assertNotIn("老城暖光公寓", res["caption"])

        # Explicit target_place_id in save_uploaded_photo_pin & pin_photo uses target_place.name (NOT active place!)
        up = self.sbridge.save_uploaded_photo_pin(
            raw_bytes=PNG_B,
            filename="cafe.png",
            role_id="role_sync",
            place_id=self.cafe_place.place_id,
            caption="",
        )
        self.assertTrue(up["ok"])
        self.assertIn("街角古典咖啡馆", up["pin"]["caption"])
        self.assertNotIn("老城暖光公寓", up["pin"]["caption"])

        # Inline caption edit & delete work cleanly and emit SSE events
        pin_id = up["pin"]["pin_id"]
        upd = self.svc.update_photo_pin({"pin_id": pin_id, "caption": "手冲咖啡与阳光窗边", "role_id": "role_sync"})
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["pin"]["caption"], "手冲咖啡与阳光窗边")
        del_res = self.svc.delete_photo_pin(pin_id, role_id="role_sync")
        self.assertTrue(del_res["deleted"])

    def test_photo_taken_in_transit_keeps_its_location_after_arrival_and_restart(self) -> None:
        from dataclasses import replace
        from core.world_models import PhotoPin

        origin = self.svc.storage.get_presence("role_sync")
        now = datetime.now(timezone.utc)
        tr = {
            "journey_id": "trip_a", "mode": "walk", "from_place_id": self.home_place.place_id,
            "to_place_id": self.cafe_place.place_id, "to_place_name": self.cafe_place.name,
            "started_at": (now - timedelta(minutes=1)).isoformat(),
            "eta_at": (now + timedelta(minutes=9)).isoformat(),
            "current_lat": 47.374, "current_lng": 8.542, "progress": 0.1,
        }
        moving = replace(origin, state="commuting", transit=tr, current_lat=47.374, current_lng=8.542)
        self.svc.storage.upsert_presence(moving)

        async def arrive_before_image(*args, **kwargs):
            self.svc.storage.upsert_presence(replace(origin, current_place_id=self.cafe_place.place_id))
            return PNG_A, "fixture"

        self.sbridge._invoke_image_backend = arrive_before_image
        result = asyncio.run(self.sbridge.generate_scene_art(
            role_id="role_sync", place_id=self.home_place.place_id, force=True,
            trigger_source="auto:scene_opened", save_to_companion_album=False,
        ))
        pin, entry = result["pin"], result["album_entry"]
        assert pin["en_route"] and pin["lat"] == 47.374 and pin["lng"] == 8.542
        assert pin["taken_at"] == entry["created_at"]
        assert pin["journey_id"] == entry["capture"]["journey_id"] == "trip_a"
        assert entry["place_id"] == self.cafe_place.place_id
        assert entry["capture"]["from_place_id"] == self.home_place.place_id
        wall = self.svc.list_unified_photos(role_id="role_sync")
        assert wall["total"] == 1
        assert wall["photos"][0]["lat"] == 47.374 and wall["photos"][0]["en_route"]
        with self.svc.storage.transaction():
            for idx in range(410):
                self.svc.storage.add_photo_pin(PhotoPin(
                    pin_id=f"extra_{idx}", role_id="role_sync", world_id=self.world.world_id,
                    place_id=self.home_place.place_id, caption=str(idx), capture={"lat": 12.0, "lng": 34.0},
                ))
        self.svc.close()
        self.svc = MapCompanionService(
            data_dir=Path(self._tmp.name), config={"default_role_id": "role_sync"}, offline_weather_only=True,
        )
        stored = self.svc.storage.list_photo_pins(
            self.world.world_id, role_id="role_sync", pin_id=pin["pin_id"],
        )[0]
        assert stored.capture["lat"] == 47.374 and stored.capture["journey_id"] == "trip_a"
        assert self.svc.storage.get_travel_album_entry(entry["entry_id"])["capture"]["lat"] == 47.374
        again = self.svc.pin_photo({
            "role_id": "role_sync", "world_id": self.world.world_id, "place_id": self.home_place.place_id,
            "art_key": pin["art_key"], "lat": 1, "lng": 2,
        })
        assert again["deduplicated"] and again["pin"]["pin_id"] == pin["pin_id"]
        assert again["pin"]["lat"] == 47.374 and again["pin"]["en_route"]

    def test_scene_art_default_pin_to_place_dedup_and_sse(self) -> None:
        """Manual & arrival scene art default pin_to_place=True, dedup by art_key/sha256, and emit photo_pinned SSE."""
        sig = inspect.signature(self.sbridge.generate_scene_art)
        self.assertIs(sig.parameters["pin_to_place"].default, True)

        async def _fake_generate(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            return PNG_A, "mock_backend"

        self.sbridge._invoke_image_backend = _fake_generate  # type: ignore[method-assign]

        async def _run() -> None:
            before_seq = self.svc.sse_hub.poll_events(since_seq=0)["latest_seq"]
            res1 = await self.sbridge.generate_scene_art(role_id="role_sync")
            self.assertTrue(res1["ok"])
            self.assertIn("pin", res1)
            self.assertTrue(res1["pin"]["pin_id"])

            # Verify photo_pinned SSE was emitted immediately!
            polled = self.svc.sse_hub.poll_events(since_seq=before_seq)
            ev_types = [e["type"] for e in polled["events"]]
            self.assertIn("photo_pinned", ev_types)

            pins_after_1 = self.svc.storage.list_photo_pins(self.world.world_id, include_private=True)
            self.assertEqual(len(pins_after_1), 1)

            # Repeat generation (cached hit + forced regeneration with identical image sha256) -> ZERO duplicate pins!
            res2 = await self.sbridge.generate_scene_art(role_id="role_sync", force=False)
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["cached"])
            res3 = await self.sbridge.generate_scene_art(role_id="role_sync", force=True)
            self.assertTrue(res3["ok"])
            pins_after_3 = self.svc.storage.list_photo_pins(self.world.world_id, include_private=True)
            self.assertEqual(len(pins_after_3), 1, "Repeated art_key / sha256 MUST NOT create duplicate photo pins!")

        asyncio.run(_run())

    def test_map_generate_scene_art_tool_scope_kind_fix_and_delivery_gate(self) -> None:
        """map_generate_scene_art passes scope_kind (zero TypeError!) and routes send_to_user through delivery gate."""
        import main as map_main

        source = inspect.getsource(map_main.MapCompanionPlugin.map_generate_scene_art)
        self.assertIn("scope_kind=", source)
        self.assertNotIn('scope="private"', source)

        delivered_calls: list[dict[str, Any]] = []

        class _FakeHostAPI:
            def deliver_world_photo_to_user(self, payload: dict[str, Any]) -> dict[str, Any]:
                delivered_calls.append(dict(payload))
                if payload.get("scope_kind") == "group":
                    return {"delivered": False, "blocked": True, "reason": "group_image_review_gate_blocked"}
                return {"delivered": True, "blocked": False, "mode": "image"}

        self.cbridge._host_api = _FakeHostAPI()
        self.cbridge._registration_id = "reg_deliver"

        async def _fake_generate(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            return PNG_B, "mock_backend"

        self.sbridge._invoke_image_backend = _fake_generate  # type: ignore[method-assign]

        # Build lightweight plugin stub bound to our real service/bridges
        stub_plugin = types.SimpleNamespace(
            service=self.svc,
            scene_art_bridge=self.sbridge,
            companion_bridge=self.cbridge,
            _disabled_tool_message=lambda name: None,
            _detect_event_scope=map_main.MapCompanionPlugin._detect_event_scope,
        )

        class _FakeEvent:
            def __init__(self, *, private: bool, sender: str = "u_1", group: str = "") -> None:
                self._private = private
                self._sender = sender
                self._group = group

            def is_private_chat(self) -> bool:
                return self._private

            def get_sender_id(self) -> str:
                return self._sender

            def get_group_id(self) -> str:
                return self._group

        async def _run() -> None:
            # 1. Private chat with send_to_user=True -> succeeds cleanly, zero TypeError!
            msg_priv = await map_main.MapCompanionPlugin.map_generate_scene_art(
                stub_plugin,
                _FakeEvent(private=True),
                custom_note="午后柔和日光",
                pin_to_place=True,
                send_to_user=True,
                caption="窗边的午后留影",
            )
            self.assertIn("发送给用户", msg_priv)
            self.assertEqual(len(delivered_calls), 1)
            self.assertEqual(delivered_calls[0]["scope_kind"], "private")
            self.assertEqual(delivered_calls[0]["caption"], "窗边的午后留影")

            # 2. Group chat with send_to_user=True -> fail-closed review gate blocks cleanly!
            msg_grp = await map_main.MapCompanionPlugin.map_generate_scene_art(
                stub_plugin,
                _FakeEvent(private=False, group="g_100"),
                pin_to_place=True,
                send_to_user=True,
            )
            self.assertIn("审核门控已拦截", msg_grp)
            self.assertEqual(delivered_calls[1]["scope_kind"], "group")

        asyncio.run(_run())

    def test_auto_photo_on_arrival_and_autonomous_photo_share_mode_guards(self) -> None:
        """Defaults, sleep-lock, daily cap, cooldown, proactive delegation, pin_only fallback, and ZERO word-lists."""
        # 1. Verify schema & runtime defaults
        raw_schema = json.loads((REPO_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        schema = {}
        for k, v in raw_schema.items():
            if isinstance(v, dict) and v.get("type") == "object" and isinstance(v.get("items"), dict):
                schema.update(v["items"])
            else:
                schema[k] = v
        self.assertIs(schema["auto_photo_on_arrival"]["default"], False)
        self.assertEqual(schema["autonomous_photo_share_mode"]["default"], "proactive_budget")
        self.assertEqual(schema["autonomous_photo_daily_limit"]["default"], 2)
        self.assertEqual(schema["autonomous_photo_cooldown_minutes"]["default"], 120)

        pub = self.svc._public_config()
        self.assertIs(pub["auto_photo_on_arrival"], False)
        self.assertEqual(pub["autonomous_photo_share_mode"], "proactive_budget")
        self.assertEqual(pub["autonomous_photo_daily_limit"], 2)
        self.assertEqual(pub["autonomous_photo_cooldown_minutes"], 120)

        # 2. auto_photo_on_arrival guards (default off, indoor room hop blocked, sleep blocked, group blocked)
        ok_off, r_off = evaluate_arrival_photo_policy(
            config={"auto_photo_on_arrival": False},
            origin_place_id=self.home_place.place_id,
            dest_place_id=self.cafe_place.place_id,
        )
        self.assertFalse(ok_off)
        self.assertEqual(r_off, "disabled")

        ok_room, r_room = evaluate_arrival_photo_policy(
            config={"auto_photo_on_arrival": True},
            origin_place_id=self.home_place.place_id,
            dest_place_id=self.home_place.place_id,
        )
        self.assertFalse(ok_room)
        self.assertEqual(r_room, "not_cross_place_arrival")

        ok_sleep, r_sleep = evaluate_arrival_photo_policy(
            config={"auto_photo_on_arrival": True},
            origin_place_id=self.home_place.place_id,
            dest_place_id=self.cafe_place.place_id,
            companion_snapshot={"active_sleep_execution": {"resting": True}},
        )
        self.assertFalse(ok_sleep)
        self.assertEqual(r_sleep, "sleeping")

        # 3. Proactive autonomous_photo_share_mode: delegation, cooldown & daily limit enforcement!
        submitted_moments: list[dict[str, Any]] = []

        async def _mock_submit(payload: dict[str, Any]) -> dict[str, Any]:
            submitted_moments.append(dict(payload))
            return {"submitted": True, "accepted": True}

        self.svc.attach_hooks(
            companion_connected_fn=lambda: True,
            companion_snapshot_fn=lambda role_id="": {
                "connected": True,
                "user_id": "u_77",
                "is_sleeping": False,
                "active_sleep_execution": {"resting": False},
                "energy": 0.82,
                "today_outfit": "米白羊绒针织开衫",
            },
            autonomous_photo_moment_fn=_mock_submit,
        )
        presence = self.svc.storage.get_presence("role_sync")
        snap = self.svc._build_snapshot_sync(world=self.world, presence=presence, place=self.cafe_place)
        t0 = 1796370000.0

        async def _run() -> None:
            # First cross-place arrival -> dispatched cleanly with full structured factual context
            r1 = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                now_ts=t0,
            )
            self.assertTrue(r1["autonomous_photo"]["dispatched"])
            self.assertEqual(r1["autonomous_photo"]["mode"], "proactive_budget")
            self.assertEqual(len(submitted_moments), 1)
            for req_key in ("place_name", "visit_count", "weather", "local_time", "mood", "energy", "outfit", "recent_photos_today", "share_mode"):
                self.assertIn(req_key, submitted_moments[0])

            # 30 minutes later (< 120m cooldown) -> blocked by cooldown!
            r_cd = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                now_ts=t0 + 30 * 60,
            )
            self.assertFalse(r_cd["autonomous_photo"]["allowed"])
            self.assertEqual(r_cd["autonomous_photo"]["reason"], "cooldown_active")

            # 125 minutes later -> 2nd photo allowed
            r2 = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                now_ts=t0 + 125 * 60,
            )
            self.assertTrue(r2["autonomous_photo"]["dispatched"])
            self.assertEqual(len(submitted_moments), 2)

            # 250 minutes later -> blocked by daily_limit (default 2/day)!
            r_cap = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                now_ts=t0 + 250 * 60,
            )
            self.assertFalse(r_cap["autonomous_photo"]["allowed"])
            self.assertEqual(r_cap["autonomous_photo"]["reason"], "daily_limit_reached")

            # While sleeping -> strictly blocked even next day!
            r_sleep_b = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                companion_snapshot={"active_sleep_execution": {"resting": True}},
                now_ts=t0 + 86400 + 3600,
            )
            self.assertFalse(r_sleep_b["autonomous_photo"]["allowed"])
            self.assertEqual(r_sleep_b["autonomous_photo"]["reason"], "sleeping")

            # Standalone fallback (private_companion absent) -> degrades gracefully to pin_only!
            self.svc.attach_hooks(
                companion_connected_fn=lambda: False,
                autonomous_photo_moment_fn=None,
                scene_auto_art_trigger_fn=lambda **kw: {"ok": True, "triggered": True, "reason": kw.get("reason")},
            )
            r_fb = await self.svc._on_cross_place_arrival_autonomy(
                world=self.world,
                origin_place_id=self.home_place.place_id,
                dest_place=self.cafe_place,
                snapshot=snap,
                scope="private",
                companion_snapshot={"is_sleeping": False},
                now_ts=t0 + 86400 + 7200,
            )
            self.assertTrue(r_fb["autonomous_photo"]["dispatched"])
            self.assertEqual(r_fb["autonomous_photo"]["mode"], "pin_only")

            # Runtime settings update round-trip
            upd_cfg = await self.svc.update_settings(
                {
                    "auto_photo_on_arrival": True,
                    "autonomous_photo_share_mode": "pin_only",
                    "autonomous_photo_daily_limit": 4,
                    "autonomous_photo_cooldown_minutes": 90,
                }
            )
            self.assertTrue(upd_cfg["config"]["auto_photo_on_arrival"])
            self.assertEqual(upd_cfg["config"]["autonomous_photo_share_mode"], "pin_only")
            self.assertEqual(upd_cfg["config"]["autonomous_photo_daily_limit"], 4)
            self.assertEqual(upd_cfg["config"]["autonomous_photo_cooldown_minutes"], 90)

        asyncio.run(_run())

    def test_zero_wordlist_shit_mountain_and_pure_core_ast_guard(self) -> None:
        """Pure-core purity (zero astrbot imports) AND ZERO keyword/regex word-lists in new core modules."""
        for rel in ("core/sleep_sync.py", "core/photo_autonomy.py", "core/config_defaults.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("astrbot"), f"Host import in {rel}")
                        self.assertNotEqual(alias.name, "re", f"Zero regex word-list heuristics allowed in {rel}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(mod.startswith("astrbot"), f"Host import in {rel}")
                    self.assertNotEqual(mod, "re", f"Zero regex word-list heuristics allowed in {rel}")
            # Ensure zero Chinese sleep/photogenic keyword word-lists crept into sleep_sync / photo_autonomy!
            for forbidden in ("睡觉", "入睡", "午睡", "晚安", "出片", "好看", "适合拍照", "photogenic"):
                self.assertNotIn(forbidden, src, f"Forbidden word-list token {forbidden!r} found in {rel}")

        # Verify frontend modules satisfy v3.3.0 Track 3 contracts
        popover_js = (REPO_ROOT / "pages/陪伴地图/js/scene-custom-art-popover.js").read_text(encoding="utf-8")
        self.assertIn("pinToPlace = true", popover_js)
        sse_js = (REPO_ROOT / "pages/陪伴地图/js/sse-sync-client.js").read_text(encoding="utf-8")
        for ev in ("photo_pinned", "photo_pin_updated", "photo_pin_deleted", "sleep_state_changed"):
            self.assertIn(f'"{ev}"', sse_js)
        settings_js = (REPO_ROOT / "pages/陪伴地图/js/settings-media-controller.js").read_text(encoding="utf-8")
        for ctrl in (
            "settings-auto-photo-on-arrival",
            "settings-autonomous-photo-share-mode",
            "settings-autonomous-photo-daily-limit",
            "settings-autonomous-photo-cooldown",
        ):
            self.assertIn(ctrl, settings_js)


if __name__ == "__main__":
    unittest.main()
