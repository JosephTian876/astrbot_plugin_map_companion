"""Comprehensive regression suite for companion integration fixes in map_companion.

Covers:
1. Structured room_category / outing_kind / activity_kind / location routing,
   optional SemanticPrototypeRouter integration (0 hardcoded Chinese keyword tables),
   and smooth cross-landmark commute instead of teleportation.
2. Host weather WMO weather_code & canonical code revival (rain/snow/storm)
   + window lighting dimming (including blue_hour & adverse_level).
3. Minimal 3-primitive CEP v1 outbound contract (record_external_album_image,
   submit_extension_media_moment, sync_room_state) + extension_bus emit_event("world.presence_changed")
   + capabilities() check + complete removal of dangerous push_role_state write-back.
4. UTC planned_wake_at -> role local timezone HH:MM across all 3 sleep paths,
   dual-key effective_role_timezone / effective_timezone & timezone_mode / mode,
   public get_timezone_policy() without controller/app, and maintain/cycle.align reconcile.
5. Strict coord_system == "wgs84" defense (no double gcj02_to_wgs84 with provider="amap"),
   bd09 support, and normalized_to_wgs84 / raw_coord_system guard.
"""

from __future__ import annotations

import base64
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge, HOST_FEATURE_METHODS, PLUGIN_ID, ROOM_SYNC_SCHEMA  # noqa: E402
from core.coord_transform import gcj02_to_bd09, haversine_km, wgs84_to_gcj02  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.prototype_router import PrototypeRoute, SemanticPrototypeRouter  # noqa: E402
from core.room_sync import build_window_lighting_state  # noqa: E402
from core.sleep_sync import (  # noqa: E402
    format_wake_time_local,
    map_schedule_item_to_place,
    resolve_authoritative_timezone,
)
from core.weather_service import weather_info_from_host_snapshot  # noqa: E402
from core.world_models import PlaceNode  # noqa: E402

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _make_service(tmp_path: Path, **extra_cfg: Any) -> MapCompanionService:
    return MapCompanionService(
        data_dir=tmp_path,
        plugin_root=ROOT,
        offline_weather_only=True,
        config={
            "enabled": True,
            "default_role_id": "companion",
            "default_preset": "modern_apartment",
            "enable_companion_bridge": True,
            "user_home_timezone": "Asia/Shanghai",
            **extra_cfg,
        },
    )


def _build_deterministic_routine_router() -> SemanticPrototypeRouter:
    """Offline deterministic 4D embedding router (zero external API, zero keyword tables in core)."""
    routes = (
        PrototypeRoute(name="kitchen", utterances=("cooking dinner in kitchen",)),
        PrototypeRoute(name="music", utterances=("practicing piano in music room",)),
        PrototypeRoute(name="cafe", utterances=("drinking pour-over coffee at cafe",)),
        PrototypeRoute(name="study", utterances=("reading and journaling at desk",)),
    )
    centroids = {
        "kitchen": [1.0, 0.0, 0.0, 0.0],
        "music": [0.0, 1.0, 0.0, 0.0],
        "cafe": [0.0, 0.0, 1.0, 0.0],
        "study": [0.0, 0.0, 0.0, 1.0],
    }

    def _embed(texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            if "咖啡" in t or "手冲" in t:
                out.append([0.0, 0.0, 1.0, 0.0])
            elif "晚饭" in t or "做饭" in t:
                out.append([1.0, 0.0, 0.0, 0.0])
            elif "肖邦" in t or "练琴" in t:
                out.append([0.0, 1.0, 0.0, 0.0])
            elif "日记" in t or "书桌" in t:
                out.append([0.0, 0.0, 0.0, 1.0])
            else:
                out.append([0.25, 0.25, 0.25, 0.25])
        return out

    return SemanticPrototypeRouter(routes, centroids, default_threshold=0.70, embed_fn=_embed)


# ---------------------------------------------------------------------------
# 1. Structured schedule/room routing + prototype_router + smooth commute
# ---------------------------------------------------------------------------
def test_structured_routing_prototype_router_and_smooth_commute(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        rid, world, presence, home_place = svc.resolve_active_context("companion")
        # Resolve existing cafe landmark in the active world (or create one if missing)
        existing_places = svc.storage.list_places(world.world_id)
        cafe_place = next((p for p in existing_places if p.kind == "cafe" and p.place_id != home_place.place_id), None)
        if cafe_place is None:
            cafe_place = PlaceNode(
                place_id=f"{world.world_id}:corner_cafe",
                world_id=world.world_id,
                name="街角手冲咖啡馆",
                city=home_place.city or "苏黎世",
                timezone=home_place.timezone or "Europe/Zurich",
                lat=home_place.lat + 0.015,
                lng=home_place.lng + 0.012,
                kind="cafe",
                fog_state="discovered",
            )
            svc.storage.upsert_place(cafe_place)

        # (a) Structured role_state.room_category="kitchen" moves directly to kitchen indoors
        res_kitchen = svc.reconcile_authoritative_host_presence(
            role_id=rid,
            snapshot={
                "role_state": {
                    "revision": 10,
                    "location": "家里",
                    "room_category": "kitchen",
                    "busy": "准备热腾腾的晚饭",
                },
            },
        )
        assert res_kitchen["updated"] is True
        pres_k = svc.storage.get_presence(rid)
        assert pres_k is not None
        assert pres_k.current_place_id == home_place.place_id
        assert pres_k.state == "staying"
        home_space = next(sp for sp in svc.storage.list_indoor_spaces(world.world_id) if sp.space_id == home_place.indoor_space_id)
        kitchen_room = next((r for r in home_space.rooms if r.kind == "kitchen"), None)
        if kitchen_room is not None:
            assert pres_k.room_id == kitchen_room.room_id

        # (b) Structured active_calendar_item outing_kind="cafe" initiates SMOOTH COMMUTE (never teleports!)
        res_cafe = svc.reconcile_authoritative_host_presence(
            role_id=rid,
            snapshot={
                "active_calendar_item": {
                    "id": "cal_cafe_1500",
                    "title": "下午茶与翻杂志",
                    "outing_kind": "cafe",
                    "activity_kind": "cafe",
                    "location": "街角咖啡",
                },
            },
        )
        assert res_cafe["updated"] is True
        assert res_cafe.get("commuting") is True
        assert res_cafe["place_id"] == cafe_place.place_id
        pres_c = svc.storage.get_presence(rid)
        assert pres_c is not None
        assert pres_c.state == "commuting"
        assert isinstance(pres_c.transit, dict)
        assert pres_c.transit.get("to_place_id") == cafe_place.place_id
        assert pres_c.transit.get("is_autonomous") is True

        # (c) Duplicate event while already commuting to same cafe does NOT reset commute!
        res_dup = svc.reconcile_authoritative_host_presence(
            role_id=rid,
            snapshot={
                "active_calendar_item": {
                    "id": "cal_cafe_1500",
                    "title": "下午茶与翻杂志",
                    "outing_kind": "cafe",
                },
            },
        )
        assert res_dup["updated"] is False
        assert res_dup["reason"] == "already_commuting"

        # (d) Optional prototype_router enables Chinese natural-language schedule routing with 0 keyword tables
        router = _build_deterministic_routine_router()
        svc.attach_hooks(prototype_router=router)
        places = svc.storage.list_places(world.world_id)
        spaces = svc.storage.list_indoor_spaces(world.world_id)
        mapped_cafe, _ = map_schedule_item_to_place(
            {"id": "cal_nl_1", "title": "去楼下喝一杯手冲咖啡"},
            world,
            places,
            spaces,
            prototype_router=router,
        )
        assert mapped_cafe is not None and mapped_cafe.place_id == cafe_place.place_id

        # Without prototype_router and without structured fields, natural text Fails Open cleanly
        mapped_no_router, _ = map_schedule_item_to_place(
            {"id": "cal_nl_2", "title": "去楼下喝一杯手冲咖啡"},
            world,
            places,
            spaces,
            prototype_router=None,
        )
        assert mapped_no_router is not None and mapped_no_router.place_id == home_place.place_id
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 2. Weather WMO weather_code & canonical code revival + window dimming
# ---------------------------------------------------------------------------
def test_wmo_weather_revival_and_window_lighting_dimming() -> None:
    now = datetime.now(timezone.utc)
    obs = (now - timedelta(minutes=5)).isoformat(timespec="seconds")

    # Heavy rain WMO 65 -> rain_heavy, rain icon, adverse_level 3 (NOT partly_cloudy!)
    w_rain = weather_info_from_host_snapshot(
        {
            "provider": "open_meteo",
            "condition": "大雨",
            "weather_code": 65,
            "code": "rain",
            "temperature_c": 14.2,
            "observed_at": obs,
            "location_name": "上海",
        },
        place_city="上海",
        tz_name="Asia/Shanghai",
        now_utc=now,
    )
    assert w_rain is not None
    assert w_rain.code == "rain_heavy"
    assert w_rain.icon == "rain"
    assert w_rain.weather_code == 65
    assert w_rain.adverse_level == 3

    # Heavy snow WMO 75 -> snow_heavy, snow icon, adverse_level 3
    w_snow = weather_info_from_host_snapshot(
        {
            "condition": "大雪",
            "weather_code": 75,
            "temperature_c": -2.5,
            "observed_at": obs,
            "location_name": "上海",
        },
        place_city="上海",
        tz_name="Asia/Shanghai",
        now_utc=now,
    )
    assert w_snow is not None
    assert w_snow.code == "snow_heavy"
    assert w_snow.icon == "snow"
    assert w_snow.adverse_level == 3

    # Thunderstorm via condition_group="storm" (even without WMO integer)
    w_storm = weather_info_from_host_snapshot(
        {
            "condition": "雷阵雨",
            "condition_group": "storm",
            "temperature_c": 21.0,
            "observed_at": obs,
            "location_name": "上海",
        },
        place_city="上海",
        tz_name="Asia/Shanghai",
        now_utc=now,
    )
    assert w_storm is not None
    assert w_storm.code == "thunderstorm"
    assert w_storm.icon == "storm"
    assert w_storm.adverse_level == 3

    # Window lighting MUST dim noticeably for rain_heavy / thunderstorm / snow_heavy & blue_hour!
    win_clear = build_window_lighting_state({"code": "clear", "solar_phase": "afternoon"})
    win_rain = build_window_lighting_state(w_rain, solar_phase="afternoon")
    win_storm = build_window_lighting_state(w_storm, solar_phase="afternoon")
    win_blue = build_window_lighting_state({"code": "clear", "solar_phase": "blue_hour"})
    win_wmo_map = build_window_lighting_state({"weather_code": 95, "solar_phase": "afternoon"})

    assert win_rain["lighting"]["brightness"] < win_clear["lighting"]["brightness"] * 0.75
    assert win_storm["lighting"]["brightness"] < win_clear["lighting"]["brightness"] * 0.72
    assert win_wmo_map["weather_code"] == "thunderstorm"
    assert win_wmo_map["lighting"]["brightness"] < win_clear["lighting"]["brightness"] * 0.72
    assert win_blue["lighting"]["preset"] == "blue_hour_twilight"
    assert win_blue["lighting"]["brightness"] < 0.45


# ---------------------------------------------------------------------------
# 3. Minimal 3-primitive CEP v1 contract + emit_event + NO push_role_state
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_minimal_three_primitives_emit_event_and_no_push_role_state(tmp_path: Path) -> None:
    class _MinimalCepV1Host:
        api_version = "2.0.0"

        def __init__(self) -> None:
            self.album_calls: list[tuple[dict[str, Any], dict[str, Any]]] = []
            self.media_calls: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
            self.room_sync_calls: list[tuple[str, Any, dict[str, Any]]] = []
            self.emitted_events: list[tuple[str, dict[str, Any]]] = []
            self.push_role_state_calls: list[Any] = []
            self._room_doc: dict[str, Any] = {
                "schema": ROOM_SYNC_SCHEMA,
                "role_id": "role-u1",
                "revision": 1,
                "house_style": "washitsu",
                "metadata": {"window": {"weather_code": "rain", "solar_phase": "dusk"}},
            }
            self.subscribers: dict[str, list[Any]] = {}

        def capabilities(self) -> dict[str, Any]:
            return {
                "api_version": "2.0.0",
                "amap_proxy": True,
                "cep_primitives": [
                    "record_external_album_image",
                    "submit_extension_media_moment",
                    "sync_room_state",
                ],
            }

        def register_context_provider(self, provider_id: str, **kwargs: Any) -> str:
            return f"ctx:{provider_id}"

        def unregister_context_provider(self, token: str) -> bool:
            return True

        def subscribe_event(self, topic: str, handler: Any, **kwargs: Any) -> str:
            self.subscribers.setdefault(topic, []).append(handler)
            return f"sub:{topic}"

        def unsubscribe_event(self, topic: str, token: str) -> bool:
            return True

        def emit_event(self, topic: str, payload: dict[str, Any]) -> bool:
            self.emitted_events.append((topic, dict(payload)))
            return True

        def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
            return {
                "available": True,
                "user_id": "u_owner",
                "role_id": "role-u1",
                "timezone_policy": {
                    "effective_role_timezone": "Asia/Shanghai",
                    "timezone_mode": "follow_user",
                },
            }

        def record_external_album_image(
            self,
            payload: dict[str, Any],
            *,
            user_id: str = "",
            role_id: str = "",
            context: Any = None,
        ) -> dict[str, Any]:
            self.album_calls.append((dict(payload), {"user_id": user_id, "role_id": role_id}))
            assert isinstance(payload.get("content"), (bytes, bytearray)) and len(payload["content"]) > 0
            return {"ok": True, "image_id": "ext-img-001"}

        def submit_extension_media_moment(
            self,
            payload: dict[str, Any],
            *,
            mode: str = "proactive",
            user_id: str = "",
            role_id: str = "",
            context: Any = None,
        ) -> dict[str, Any]:
            self.media_calls.append((dict(payload), mode, {"user_id": user_id, "role_id": role_id}))
            return {"ok": True, "mode": mode, "signal_id": f"sig-{mode}-1", "queued": mode == "proactive"}

        def sync_room_state(
            self,
            op: str = "get",
            payload: dict[str, Any] | None = None,
            *,
            user_id: str = "",
            role_id: str = "",
            context: Any = None,
        ) -> dict[str, Any]:
            self.room_sync_calls.append((op, payload, {"user_id": user_id, "role_id": role_id}))
            if op == "get":
                return {"ok": True, "state": dict(self._room_doc)}
            assert isinstance(payload, dict)
            if payload.get("house_style"):
                self._room_doc["house_style"] = payload["house_style"]
            self._room_doc["revision"] += 1
            return {"ok": True, "state": dict(self._room_doc)}

        def push_role_state(self, *args: Any, **kwargs: Any) -> bool:
            self.push_role_state_calls.append((args, kwargs))
            raise AssertionError("push_role_state MUST NEVER be called (anti dual-brain ping-pong invariant!)")

    assert "push_role_state" not in HOST_FEATURE_METHODS

    svc = _make_service(tmp_path)
    try:
        host = _MinimalCepV1Host()
        bridge = CompanionBridge(svc)
        assert bridge.try_register(host_api=host) is True

        # capabilities() surfaced cleanly
        diag = bridge.host_capabilities()
        assert diag["amap_proxy"] is True
        assert set(diag["cep_primitives"]) == {
            "record_external_album_image",
            "submit_extension_media_moment",
            "sync_room_state",
        }

        # Primitive #1: record_external_album_image(payload, *, user_id, role_id)
        img_file = tmp_path / "scene.png"
        img_file.write_bytes(_TINY_PNG)
        alb = await bridge.record_external_album_image(
            image_path=img_file,
            content=_TINY_PNG,
            cache_key="scene_beta3_1",
            prompt="rainy cafe window",
            user_id="u_owner",
            role_id="role-u1",
        )
        assert alb["recorded"] is True
        assert len(host.album_calls) == 1
        assert host.album_calls[0][0]["source_plugin"] == PLUGIN_ID

        # Primitive #2: submit_extension_media_moment (proactive & active_chat)
        pro = await bridge.submit_autonomous_photo_moment({"place_name": "咖啡馆", "caption": "拍了窗外雨景"})
        assert pro["submitted"] is True and pro["queued"] is True
        act = await bridge.deliver_world_photo_to_user({"place_name": "咖啡馆", "caption": "给你看这张"})
        assert act["delivered"] is True
        assert [m[1] for m in host.media_calls] == ["proactive", "active_chat"]

        # Primitive #3: sync_room_state (get & apply)
        pulled = bridge.pull_room_sync(user_id="u_owner", role_id="role-u1")
        assert pulled is not None and pulled["decor_style"] == "washitsu"
        pushed_ok = await bridge.push_room_sync(
            {"schema": ROOM_SYNC_SCHEMA, "origin": "map_companion", "decor_style": "coastal"}
        )
        assert pushed_ok is True
        assert host._room_doc["house_style"] == "coastal"
        style_pull = bridge.sync_cottage_house_style(direction="pull", user_id="u_owner")
        assert style_pull["synced"] is True and style_pull["house_style"] == "coastal"
        style_push = bridge.sync_cottage_house_style("french", direction="push", user_id="u_owner")
        assert style_push["synced"] is True and host._room_doc["house_style"] == "french"

        # One-way presence event via emit_event("world.presence_changed") & ZERO push_role_state!
        notified = await bridge.notify_host_presence_interaction(
            action="routine_room_moved",
            place_name="公寓",
            room_name="书房",
            activity="整理笔记",
        )
        assert notified is True
        assert any(topic == "world.presence_changed" for topic, _ in host.emitted_events)
        assert host.push_role_state_calls == []
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 4. UTC planned_wake_at -> role local TZ + dual-key + maintain/cycle.align
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_wake_time_timezone_conversion_and_maintain_sync(tmp_path: Path) -> None:
    # Pure helper: UTC 00:34 -> Asia/Shanghai 08:34 (NOT 00:34!)
    assert format_wake_time_local("2026-12-09T00:34:00+00:00", "Asia/Shanghai") == "08:34"
    assert format_wake_time_local("2026-12-09T00:34:00Z", "Asia/Shanghai") == "08:34"
    assert format_wake_time_local("2026-12-09T00:34:00+00:00", "Europe/Zurich") == "01:34"

    # Dual-key timezone_policy compatibility (effective_role_timezone + timezone_mode)
    assert resolve_authoritative_timezone(
        {"timezone_policy": {"effective_role_timezone": "Asia/Shanghai", "timezone_mode": "follow_user"}},
        fallback_tz="Europe/Zurich",
        place_timezone="Europe/Zurich",
    ) == "Asia/Shanghai"

    svc = _make_service(tmp_path)
    try:
        rid, world, _, home_place = svc.resolve_active_context("companion")
        tz_policy = {"effective_role_timezone": "Asia/Shanghai", "timezone_mode": "follow_user"}
        wake_utc = "2026-12-09T00:34:00+00:00"

        # Path 1: apply_sleep_state_change (presence_routine.py:287)
        res1 = svc.apply_sleep_state_change(
            {
                "role_id": rid,
                "is_sleeping": True,
                "planned_wake_at": wake_utc,
                "timezone_policy": tz_policy,
            }
        )
        assert "预计 08:34 醒来" in res1["presence"]["status_line"]
        assert "00:34" not in res1["presence"]["status_line"]

        # Release sleep lock, test Path 2: reconcile_authoritative_host_presence (presence_routine.py:408)
        svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": False})
        res2 = svc.reconcile_authoritative_host_presence(
            role_id=rid,
            snapshot={
                "active_sleep_execution": {"resting": True, "planned_wake_at": wake_utc},
                "timezone_policy": tz_policy,
            },
            now_utc=datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc),
        )
        assert res2["updated"] is True
        pres2 = svc.storage.get_presence(rid)
        assert pres2 is not None and "预计 08:34 醒来" in pres2.status_line

        # Release sleep lock, test Path 3: sync_living_routine (presence_routine.py:638)
        svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": False})
        res3 = await svc.sync_living_routine(
            role_id=rid,
            force=True,
            snapshot_override={
                "active_sleep_execution": {"resting": True, "planned_wake_at": wake_utc},
                "timezone_policy": tz_policy,
            },
            now_utc=datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc),
        )
        assert res3["moved"] is True
        assert "预计 08:34 醒来" in res3["presence"]["status_line"]

        # Public get_timezone_policy() works without controller/app,
        # and kind="mood", action="maintain" / "cycle.align" triggers presence reconciliation!
        svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": False})

        class _ControllerlessHost:
            def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
                return {
                    "available": True,
                    "role_id": rid,
                    "role_state": {"location": "家里", "room_category": "study", "busy": "整理笔记"},
                }

            def get_timezone_policy(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
                return {"effective_role_timezone": "Asia/Tokyo", "timezone_mode": "follow_user"}

        bridge = CompanionBridge(svc)
        bridge._host_api = _ControllerlessHost()
        snap = bridge.get_companion_snapshot(role_id=rid)
        assert snap["timezone_policy"]["effective_role_timezone"] == "Asia/Tokyo"
        assert snap["timezone_policy"]["effective_timezone"] == "Asia/Tokyo"
        assert snap["effective_timezone"] == "Asia/Tokyo"

        # Manual cottage actions "maintain" and "cycle.align" under kind="mood" trigger reconcile
        bridge._on_cep_role_state_changed({"kind": "mood", "action": "maintain", "role_id": rid})
        pres_m = svc.storage.get_presence(rid)
        assert pres_m is not None and pres_m.activity == "整理笔记"

        bridge._on_cep_role_state_changed(
            {
                "kind": "mood",
                "action": "cycle.align",
                "role_id": rid,
                "role_state": {"room_category": "balcony", "busy": "阳台吹吹晚风"},
            }
        )
        pres_a = svc.storage.get_presence(rid)
        assert pres_a is not None and pres_a.activity == "阳台吹吹晚风"
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 5. Coordinate double-transform defense (wgs84 + provider="amap", bd09)
# ---------------------------------------------------------------------------
def test_coordinate_double_transform_defense(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # True WGS-84 Shanghai People's Square
        true_wgs_lat, true_wgs_lng = 31.230400, 121.473700

        # Case 1: Gateway normalized to WGS-84 with coord_system="wgs84" AND provider="amap"
        # MUST NOT apply gcj02_to_wgs84 a second time!
        svc.update_user_device_context(
            {
                "available": True,
                "user_id": "u_owner",
                "location": {
                    "available": True,
                    "lat": true_wgs_lat,
                    "lng": true_wgs_lng,
                    "coord_system": "wgs84",
                    "provider": "amap",
                    "raw_coord_system": "gcj02",
                    "city": "上海市",
                },
            }
        )
        ctx = svc._active_user_live_context()
        assert ctx is not None
        loc = ctx["location"]
        drift_m = haversine_km(true_wgs_lat, true_wgs_lng, loc["lat"], loc["lng"]) * 1000.0
        assert drift_m < 1.0, f"Double GCJ-02 shift detected! drift={drift_m:.1f}m"

        # Case 2: Gateway stripped coord_system but tagged raw_coord_system="gcj02" & provider="amap"
        svc.update_user_device_context(
            {
                "available": True,
                "user_id": "u_owner",
                "location": {
                    "available": True,
                    "lat": true_wgs_lat,
                    "lng": true_wgs_lng,
                    "provider": "amap",
                    "raw_coord_system": "gcj02",
                    "city": "上海市",
                },
            }
        )
        loc2 = svc._active_user_live_context()["location"]
        assert haversine_km(true_wgs_lat, true_wgs_lng, loc2["lat"], loc2["lng"]) * 1000.0 < 1.0

        # Case 3: Genuine BD-09 input converts cleanly back to true WGS-84
        gcj_lat, gcj_lng = wgs84_to_gcj02(true_wgs_lat, true_wgs_lng)
        bd_lat, bd_lng = gcj02_to_bd09(gcj_lat, gcj_lng)
        svc.update_user_device_context(
            {
                "available": True,
                "user_id": "u_owner",
                "location": {
                    "available": True,
                    "lat": bd_lat,
                    "lng": bd_lng,
                    "coord_system": "bd09",
                    "provider": "baidu",
                    "city": "上海市",
                },
            }
        )
        loc3 = svc._active_user_live_context()["location"]
        assert haversine_km(true_wgs_lat, true_wgs_lng, loc3["lat"], loc3["lng"]) * 1000.0 < 5.0
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 6. Vector .pbf tile retry & crisp balanced DPR baseline
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_vector_tile_pbf_retry_and_crisp_balanced_dpr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from core import geo_gateway as gw_mod
    from core.performance_tuner import _CONCRETE_BASELINES

    # Balanced desktop profile preserves full 2.0x HiDPI sharpness
    assert _CONCRETE_BASELINES["balanced"]["max_dpr"] == 2.0

    # .pbf vector tiles retry up to 3 attempts on transient HTTP 502 and recover
    svc = _make_service(tmp_path)
    gw = svc.geo_gateway
    try:
        pbf_url = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/14/8936/5681.pbf"
        calls: list[dict[str, Any]] = []

        async def _fake_http_get_bytes(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            calls.append({"url": url, "timeout": kwargs.get("timeout_seconds")})
            if len(calls) < 3:
                return 502, b"Bad Gateway", "text/plain"
            return 200, b"\x1a\x02ok", "application/x-protobuf"

        async def _fast_sleep(_sec: float) -> None:
            return None

        monkeypatch.setattr(gw_mod, "http_get_bytes", _fake_http_get_bytes)
        monkeypatch.setattr(gw_mod.asyncio, "sleep", _fast_sleep)

        payload, ctype = await gw.fetch_allowlisted_proxy_url(pbf_url)
        assert payload == b"\x1a\x02ok"
        assert ctype == "application/x-protobuf"
        assert len(calls) == 3, f"Expected 3 attempts for transient 502 .pbf tile, got {len(calls)}"

        # Permanent 404 must NOT waste retries (stops on attempt 1)
        calls_404: list[str] = []

        async def _fake_404(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            calls_404.append(url)
            return 404, b"", "text/plain"

        monkeypatch.setattr(gw_mod, "http_get_bytes", _fake_404)
        with pytest.raises(RuntimeError, match="HTTP 404"):
            await gw.fetch_allowlisted_proxy_url("https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/14/1/1.pbf")
        assert len(calls_404) == 1
    finally:
        svc.close()
