"""Plan-A M1 bridge seam parity & Stage II room-sync/spatial-interaction tests.

Verifies ``bridges/companion_bridge.py`` and ``bridges/memory_bridge.py`` against:
1. Strict fake Plan-A peers (exact ``PC-PR-69`` and ``MC-PR-27`` signatures, NO ``**kwargs``)
   — asserting ZERO ``TypeError`` / ``AttributeError`` swallowed and 1-shot invocation.
2. Fake legacy peers (7-callback host, missing cottage layout/room_sync, narrower
   ``query_geo_memories``/``search``/``record_capsule``, standalone ``None``)
   — asserting 100% graceful resilience and ZERO unawaited coroutine warnings.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import (  # noqa: E402
    PLUGIN_ID,
    ROOM_SYNC_SCHEMA,
    SPATIAL_INTERACTION_SCHEMA,
    CompanionBridge,
    normalize_room_sync_payload,
    normalize_spatial_interaction,
)
from bridges.memory_bridge import MemoryBridge  # noqa: E402
from bridges.peer_probe import PeerCallable, PeerCapabilities  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.world_models import PlaceNode  # noqa: E402


# ---------------------------------------------------------------------------
# Strict Plan-A Fakes (exact PC-PR-69 & MC-PR-27 signatures — NO **kwargs!)
# ---------------------------------------------------------------------------
class _StrictPlanACompanionHost:
    """Mirrors ``private_companion`` PC-PR-69 ``UnifiedCompanionExtensionAPI`` signatures."""

    api_version = "2.1.0-plan-a"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.registered_callbacks: dict[str, Any] = {}
        self.layout: dict[str, Any] = {
            "version": 1,
            "houseStyle": "classic",
            "items": {"desk": {"x": 2, "y": 1}, "window": {"x": 0, "y": 0}},
        }
        self.room_sync_state: dict[str, Any] = {}
        self.unregistered_ids: list[str] = []

    def register_world_provider(
        self,
        provider_id: str,
        *,
        plugin: Any,
        get_live_location: Any = None,
        get_planning_places: Any = None,
        on_schedule_committed: Any = None,
        get_scene_visual_brief: Any = None,
        on_photo_generated: Any = None,
        poll_proactive_candidates: Any = None,
        on_presence_interaction: Any = None,
        on_user_device_context: Any = None,
        on_room_hint: Any = None,
        on_sleep_state_changed: Any = None,
        on_room_sync: Any = None,
        display_name: str = "",
        priority: int = 0,
        is_active: Any = None,
        timeout_seconds: float = 3.0,
    ) -> str:
        self.calls.append(("register_world_provider", {"provider_id": provider_id}))
        self.registered_callbacks = {
            "plugin": plugin,
            "get_live_location": get_live_location,
            "get_planning_places": get_planning_places,
            "on_schedule_committed": on_schedule_committed,
            "get_scene_visual_brief": get_scene_visual_brief,
            "on_photo_generated": on_photo_generated,
            "poll_proactive_candidates": poll_proactive_candidates,
            "on_presence_interaction": on_presence_interaction,
            "on_user_device_context": on_user_device_context,
            "on_room_hint": on_room_hint,
            "on_sleep_state_changed": on_sleep_state_changed,
            "on_room_sync": on_room_sync,
            "display_name": display_name,
            "priority": priority,
            "is_active": is_active,
            "timeout_seconds": timeout_seconds,
        }
        return "reg-plan-a-01"

    def unregister_world_provider(self, registration_id: str) -> bool:
        self.unregistered_ids.append(registration_id)
        return True

    def register_sleep_state_listener(self, provider_id: str, callback: Any, *, plugin: Any = None) -> str:
        self.calls.append(("register_sleep_state_listener", {"provider_id": provider_id}))
        return "sleep-tok-should-not-be-called"

    def register_room_hint_listener(self, provider_id: str, callback: Any, *, plugin: Any = None) -> str:
        self.calls.append(("register_room_hint_listener", {"provider_id": provider_id}))
        return "hint-tok-should-not-be-called"

    def get_timezone_policy(self, user_id: str = "") -> dict[str, Any]:
        self.calls.append(("get_timezone_policy", {"user_id": user_id}))
        return {
            "schema": "companion.timezone-policy.v1",
            "timezone_mode": "follow_user",
            "configured_mode": "follow_user",
            "mode_explicit": True,
            "user_timezone": "Asia/Shanghai",
            "configured_role_timezone": "Europe/Berlin",
            "effective_role_timezone": "Asia/Shanghai",
            "role_timezone": "Asia/Shanghai",
            "is_cross_timezone": False,
        }

    def get_companion_mood(self, user_id: str = "", *, role_id: str = "") -> dict[str, Any]:
        self.calls.append(("get_companion_mood", {"user_id": user_id, "role_id": role_id}))
        return {
            "available": True,
            "role_id": role_id or "role_alpha",
            "mood": "happy",
            "mood_label": "开心",
            "mood_summary": "阳光正好，心情轻快",
            "mood_axes": {"joy": 8, "anger": 1, "sadness": 1, "sorrow": 1, "fear": 1},
            "baseline": 6,
            "intensity": "moderate",
            "energy": 82,
            "updated_at": "2026-12-04T09:00:00+08:00",
        }

    def get_companion_snapshot(self, user_id: str = "", *, role_id: str = "") -> dict[str, Any]:
        self.calls.append(("get_companion_snapshot", {"user_id": user_id, "role_id": role_id}))
        return {
            "schema": "companion.snapshot.v1",
            "api_version": self.api_version,
            "available": True,
            "user_id": user_id or "u_owner_42",
            "owner_user_id": user_id or "u_owner_42",
            "role_id": role_id or "role_alpha",
            "role_name": "星野澄",
            "effective_timezone": "Asia/Shanghai",
            "timezone_mode": "follow_user",
            "timezone_policy": {
                "timezone_mode": "follow_user",
                "user_timezone": "Asia/Shanghai",
                "effective_role_timezone": "Asia/Shanghai",
                "is_cross_timezone": False,
            },
            "active_sleep_execution": {"resting": False, "state": "awake"},
            "is_sleeping": False,
            "sleep_status": "awake",
            "sleep": {"is_sleeping": False, "status": "awake", "until": ""},
            "mood": {
                "available": True,
                "mood": "happy",
                "mood_label": "开心",
                "mood_axes": {"joy": 8, "anger": 1, "sadness": 1, "fear": 1},
                "energy": 82,
            },
            "mood_axes": {"joy": 8, "anger": 1, "sadness": 1, "fear": 1},
            "energy": 82,
            "daily_outfit": {
                "local_date": "2026-12-04",
                "outfit_id": "outfit_knit_01",
                "label": "米白针织开衫",
                "summary": "米白针织开衫配深蓝百褶裙",
                "image_id": "outfit_knit_01",
                "outing_kind": "cafe",
            },
            "last_dream": {
                "title": "玻璃花房里的钢琴声",
                "summary": "梦见在洒满晨光的玻璃花房里听见柔和的琴声。",
                "mood": "warm",
                "date": "2026-12-04",
                "local_date": "2026-12-04",
            },
            "body_clock": {
                "basis": "execution_receipt",
                "state": "awake",
                "kind": "night",
                "slept_minutes": 470,
                "sleep_pressure": 22,
                "sleep_debt_minutes": 0,
                "workload_score": 30,
                "awake_minutes": 140,
                "has_sleep_history": True,
            },
        }

    def get_cottage_room_layout(
        self,
        user_id: str = "",
        *,
        role_id: str = "",
        scope: Any = None,
        username: str = "",
    ) -> dict[str, Any]:
        self.calls.append(("get_cottage_room_layout", {"user_id": user_id, "role_id": role_id}))
        return dict(self.layout)

    def patch_cottage_room_layout(
        self,
        patch: dict[str, Any],
        user_id: str = "",
        *,
        role_id: str = "",
        scope: Any = None,
        username: str = "",
    ) -> dict[str, Any]:
        self.calls.append(("patch_cottage_room_layout", {"patch": dict(patch), "user_id": user_id, "role_id": role_id}))
        if "houseStyle" in patch:
            self.layout["houseStyle"] = patch["houseStyle"]
        return {
            "ok": True,
            "schema": ROOM_SYNC_SCHEMA,
            "houseStyle": self.layout["houseStyle"],
            "items_preserved": len(self.layout["items"]),
            "layout": dict(self.layout),
        }

    def apply_room_sync(
        self,
        payload: dict[str, Any],
        user_id: str = "",
        *,
        role_id: str = "",
        scope: Any = None,
        username: str = "",
    ) -> dict[str, Any]:
        self.calls.append(("apply_room_sync", {"payload": dict(payload), "user_id": user_id, "role_id": role_id}))
        if payload.get("decor_style"):
            self.layout["houseStyle"] = payload["decor_style"]
        self.room_sync_state = dict(payload)
        return {"ok": True, "synced": True, "schema": ROOM_SYNC_SCHEMA, "houseStyle": self.layout["houseStyle"]}

    def get_room_sync_state(self, user_id: str = "", *, role_id: str = "") -> dict[str, Any]:
        self.calls.append(("get_room_sync_state", {"user_id": user_id, "role_id": role_id}))
        return dict(self.room_sync_state)

    def on_map_presence_changed(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(("on_map_presence_changed", dict(payload or {})))
        return {"ok": True, "accepted": True}

    async def submit_autonomous_photo_moment(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(("submit_autonomous_photo_moment", dict(payload or {})))
        return {"ok": True, "accepted": True, "event_type": "arrival_photo_moment"}

    async def deliver_world_photo_to_user(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append(("deliver_world_photo_to_user", dict(payload or {})))
        return {"ok": True, "delivered": True, "blocked_by_image_review": False}

    def task_model_route(self, user_id: str, kind: str) -> dict[str, Any]:
        self.calls.append(("task_model_route", {"user_id": user_id, "kind": kind}))
        return {"provider": "openai_gpt_image", "fallback": "local_sd"}


class _StrictPlanAMemoryPeer:
    """Mirrors ``memory_companion`` MC-PR-27 ``MemoryCompanionBridge`` signatures (NO **kwargs!)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def record_capsule(
        self,
        *,
        role_id: str = "",
        user_id: str = "",
        title: str = "",
        content: str = "",
        capsule_kind: str = "",
        place_id: str = "",
        geo_place_id: str = "",
        place_name: str = "",
        geo_place_name: str = "",
        world_id: str = "",
        geo_world_id: str = "",
        room_id: str = "",
        geo_room_id: str = "",
        room_name: str = "",
        geo_room_name: str = "",
        city: str = "",
        geo_city: str = "",
        event_kind: str = "",
        geo_event_kind: str = "",
        lat: float | None = None,
        lng: float | None = None,
        mood: str = "",
        photo_url: str = "",
        metadata: dict[str, Any] | None = None,
        scope: str = "private",
        source_plugin: str = "astrbot_plugin_map_companion",
        source_surface: str = "",
    ) -> str:
        self.calls.append((
            "record_capsule",
            {
                "role_id": role_id,
                "user_id": user_id,
                "title": title,
                "content": content,
                "capsule_kind": capsule_kind,
                "geo_place_id": geo_place_id,
                "geo_place_name": geo_place_name,
                "geo_world_id": geo_world_id,
                "geo_room_id": geo_room_id,
                "geo_room_name": geo_room_name,
                "geo_city": geo_city,
                "geo_event_kind": geo_event_kind,
                "lat": lat,
                "lng": lng,
                "mood": mood,
                "photo_url": photo_url,
                "metadata": dict(metadata or {}),
                "scope": scope,
                "source_plugin": source_plugin,
                "source_surface": source_surface,
            },
        ))
        return "mem_cap_plan_a_1"

    async def record_shared_experience(
        self,
        *,
        content: str,
        experience_type: str,
        user_id: str = "",
        scope: str = "private",
        source_plugin: str = "external",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append((
            "record_shared_experience",
            {"content": content, "experience_type": experience_type, "user_id": user_id, "scope": scope, "metadata": metadata},
        ))
        return "mem_shared_1"

    async def record_persona_life(
        self,
        *,
        content: str,
        metadata: dict[str, Any] | None = None,
        source_plugin: str = "",
    ) -> str:
        self.calls.append(("record_persona_life", {"content": content, "metadata": metadata, "source_plugin": source_plugin}))
        return "mem_life_1"

    async def query_geo_memories(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        geo_place_id: str = "",
        geo_world_id: str = "",
        geo_city: str = "",
        scope: str = "private",
        include_private: bool = True,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        self.calls.append((
            "query_geo_memories",
            {
                "user_id": user_id,
                "role_id": role_id,
                "geo_place_id": geo_place_id,
                "geo_world_id": geo_world_id,
                "geo_city": geo_city,
                "scope": scope,
                "include_private": include_private,
                "limit": limit,
            },
        ))
        if geo_place_id:
            return [
                {
                    "id": "geo_mem_1",
                    "title": "窗边拿铁",
                    "content": "在转角咖啡馆靠窗喝了手冲咖啡。",
                    "mood": "warm",
                    "photo_url": "./api/photos/image/ph_01",
                    "geo": {
                        "geo_place_id": geo_place_id,
                        "geo_world_id": geo_world_id,
                        "geo_place_name": "转角咖啡馆",
                        "geo_city": "晨光城",
                        "geo_room_id": "cafe_hall",
                        "geo_room_name": "临窗大厅",
                    },
                    "metadata": {"geo_place_id": geo_place_id},
                }
            ]
        return []

    async def search(
        self,
        query: str,
        *,
        session_context: dict[str, Any] | None = None,
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        self.calls.append(("search", {"query": query, "session_context": session_context, "top_k": top_k}))
        return [
            {
                "id": "search_mem_2",
                "content": "傍晚沿着河岸散步时聊起旧唱片。",
                "metadata": {"geo_city": "晨光城"},
            }
        ]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
@contextmanager
def _temp_service() -> Iterator[MapCompanionService]:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"enabled": True, "enable_companion_bridge": True})
        try:
            yield svc
        finally:
            svc.close()
            tc = getattr(svc, "tile_cache", None)
            conn = getattr(tc, "_conn", None) if tc is not None else None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            if callable(getattr(tc, "close", None)):
                tc.close()


def _sample_place() -> PlaceNode:
    return PlaceNode(
        place_id="cafe_central",
        world_id="w_harbor",
        name="转角咖啡馆",
        kind="cafe",
        city="晨光城",
        lat=48.2102,
        lng=16.3653,
    )


# ---------------------------------------------------------------------------
# 1. PeerCallable & PeerCapabilities unit tests
# ---------------------------------------------------------------------------
def test_peer_callable_signature_filtering_and_required_guard() -> None:
    def _narrow(a: str, *, flag: bool = False) -> tuple[str, bool]:
        return a, flag

    pc = PeerCallable.from_callable("_narrow", _narrow)
    assert pc.can_call("ok", flag=True, unknown_future_arg=123)
    assert pc.call("ok", flag=True, unknown_future_arg=123) == ("ok", True)
    assert not pc.can_call(flag=True)  # required positional 'a' missing

    def _kw_only(*, x: int, y: int = 2) -> int:
        return x + y

    pc_kw = PeerCallable.from_callable("_kw_only", _kw_only)
    assert pc_kw.can_call_with_payload({"x": 5, "extra": "ignored"})
    assert pc_kw.call_with_payload({"x": 5, "extra": "ignored"}) == 7
    assert not pc_kw.can_call_with_payload({"y": 3})  # required 'x' missing

    async def _async_fn(payload: dict[str, Any]) -> dict[str, Any]:
        return payload

    pc_async = PeerCallable.from_callable("_async_fn", _async_fn)
    assert pc_async.is_coroutine_function is True
    assert PeerCapabilities(object()).has("missing") is False


# ---------------------------------------------------------------------------
# 2. CompanionBridge — strict Plan-A parity (zero TypeError fallbacks!)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_companion_bridge_plan_a_full_seam_parity() -> None:
    with _temp_service() as svc:
        host = _StrictPlanACompanionHost()
        bridge = CompanionBridge(svc)

        # Registration: 1 call, all 4 optional callbacks accepted, zero secondary listeners
        assert bridge.try_register(host_api=host) is True
        reg_calls = [c for c in host.calls if c[0] == "register_world_provider"]
        assert len(reg_calls) == 1
        for cb_name in ("on_user_device_context", "on_room_hint", "on_sleep_state_changed", "on_room_sync"):
            assert callable(host.registered_callbacks[cb_name])
        assert not any(c[0] in ("register_sleep_state_listener", "register_room_hint_listener") for c in host.calls)

        caps_diag = bridge.host_capabilities()
        assert caps_diag["connected"] is True
        assert caps_diag["api_version"] == "2.1.0-plan-a"
        assert caps_diag["features"]["apply_room_sync"] is True
        assert caps_diag["features"]["patch_cottage_room_layout"] is True
        assert set(caps_diag["accepted_callbacks"]) == {
            "on_room_hint",
            "on_room_sync",
            "on_sleep_state_changed",
            "on_user_device_context",
        }

        # Snapshot: propagates structured daily_outfit / last_dream / body_clock / timezone_policy / mood_axes
        snap = bridge.get_companion_snapshot(user_id="u_owner_42", role_id="role_alpha")
        assert snap["daily_outfit"]["outfit_id"] == "outfit_knit_01"
        assert snap["last_dream"]["title"] == "玻璃花房里的钢琴声"
        assert snap["body_clock"]["state"] == "awake"
        assert snap["body_clock"]["sleep_pressure"] == 22
        assert snap["timezone_policy"]["timezone_mode"] == "follow_user"
        assert snap["mood_axes"]["joy"] == 8.0
        assert snap["today_outfit"]

        # Role profile & live mood & task model route
        prof = bridge.get_connected_role_profile()
        assert prof["role_name"] == "星野澄"
        assert prof["timezone_mode"] == "follow_user"
        mood = bridge.get_live_mood(user_id="u_owner_42")
        assert mood is not None and mood["mood_axes"]["joy"] == 8.0
        route = bridge.get_task_model_route("image.prompt_authoring", user_id="u_owner_42")
        assert route["provider"] == "openai_gpt_image"

        # Cottage layout pull + push (preserves functional stations!)
        pull = bridge.sync_cottage_house_style(direction="pull", user_id="u_owner_42")
        assert pull["synced"] is True and pull["house_style"] == "classic"
        push = bridge.sync_cottage_house_style("french", direction="push", user_id="u_owner_42")
        assert push["synced"] is True and host.layout["houseStyle"] == "french"
        assert set(host.layout["items"].keys()) == {"desk", "window"}

        # Stage II outbound push_room_sync -> prefers apply_room_sync on Plan-A host
        sync_payload = {
            "schema": ROOM_SYNC_SCHEMA,
            "role_id": "role_alpha",
            "user_id": "u_owner_42",
            "origin": "map_companion",
            "decor_style": "washitsu",
            "window": {"weather_code": "clear", "weather_label": "晴朗", "solar_phase": "morning", "lighting": "warm"},
            "wardrobe": {"outfit_id": "outfit_knit_01", "label": "米白针织开衫", "summary": "针织开衫", "image_url": ""},
            "travel_frame": {"photo_url": "./api/photos/image/ph_1", "place_id": "p1", "place_name": "咖啡馆", "captured_at": "2026-12-04T09:00:00Z"},
            "updated_at": "2026-12-04T09:01:00Z",
        }
        assert await bridge.push_room_sync(sync_payload) is True
        assert host.layout["houseStyle"] == "washitsu"
        assert host.room_sync_state["window"]["weather_code"] == "clear"

        # Pull room sync back from Plan-A host
        pulled_sync = bridge.pull_room_sync(user_id="u_owner_42", role_id="role_alpha")
        assert pulled_sync is not None
        assert pulled_sync["decor_style"] == "washitsu"
        assert pulled_sync["travel_frame"]["place_name"] == "咖啡馆"

        # Outbound presence notification + autonomous photo moment + active photo delivery
        assert await bridge.notify_host_presence_interaction(
            action="join", place_name="转角咖啡馆", room_name="临窗", co_present=True
        ) is True
        moment = await bridge.submit_autonomous_photo_moment({"place_name": "转角咖啡馆"})
        assert moment["submitted"] is True
        delivery = await bridge.deliver_world_photo_to_user({"image_base64": "abc", "caption": "晴天"})
        assert delivery["delivered"] is True

        # Clean unregister
        assert bridge.unregister() is True
        assert host.unregistered_ids == ["reg-plan-a-01"]


@pytest.mark.asyncio
async def test_companion_bridge_inbound_room_sync_and_spatial_interactions() -> None:
    with _temp_service() as svc:
        bridge = CompanionBridge(svc)

        # Attach fake Stage II async service handlers (matching core/map_service contract)
        received_spatial: list[dict[str, Any]] = []
        received_room_sync: list[dict[str, Any]] = []

        async def _fake_on_presence_interaction(event: dict[str, Any]) -> dict[str, Any]:
            received_spatial.append(event)
            return {"accepted": True, "extension": event["extension"]}

        async def _fake_apply_room_sync(payload: dict[str, Any]) -> dict[str, Any]:
            received_room_sync.append(payload)
            return {"accepted": True, "decor_style": payload["decor_style"]}

        svc.on_presence_interaction = _fake_on_presence_interaction  # type: ignore[attr-defined]
        svc.apply_room_sync = _fake_apply_room_sync  # type: ignore[attr-defined]

        # 1. Native-extension spatial events (together/game/live/reality) via on_presence_interaction
        for ext, action, detail in (
            ("together", "together_started", "一起看电影"),
            ("game", "game_started", "五子棋对局"),
            ("live", "live2d_interaction", "轻轻眨眼"),
            ("reality", "location_sync", {"city": "上海"}),
        ):
            ev = {
                "schema": SPATIAL_INTERACTION_SCHEMA,
                "source": ext,
                "extension": ext,
                "action": action,
                "kind": action,
                "room_hint": "living_room",
                "co_present": True,
                "user_id": "u1",
                "role_id": "r1",
                "detail": detail,
            }
            res = await bridge.on_presence_interaction(ev)
            assert res["accepted"] is True and res["extension"] == ext
        assert [e["extension"] for e in received_spatial] == ["together", "game", "live", "reality"]
        assert received_spatial[0]["detail"] == "一起看电影"
        assert received_spatial[3]["detail"] == {"city": "上海"}

        # Privacy red line: group-scoped spatial interaction is rejected
        grp = await bridge.on_presence_interaction({
            "schema": SPATIAL_INTERACTION_SCHEMA,
            "extension": "reality",
            "kind": "gps",
            "scope_kind": "group",
        })
        assert grp["accepted"] is False and grp["reason"] == "private_scope_required"

        # 2. Inbound cottage -> map room sync (both direct & via on_presence_interaction)
        inbound = {
            "schema": ROOM_SYNC_SCHEMA,
            "role_id": "r1",
            "user_id": "u1",
            "origin": "private_companion",
            "decor_style": "cabin",
            "window": {"weather_code": "snow", "solar_phase": "dusk"},
            "wardrobe": {"outfit_id": "coat_02", "label": "格纹大衣"},
            "travel_frame": {"photo_url": "./api/photos/image/ph_9", "place_id": "p2", "place_name": "雪松广场"},
        }
        r_direct = await bridge.on_room_sync(inbound)
        assert r_direct["accepted"] is True and r_direct["decor_style"] == "cabin"
        r_via_presence = await bridge.on_presence_interaction(inbound)
        assert r_via_presence["accepted"] is True

        # Echo suppression: map-originated room_sync coming back inbound is ignored;
        # cottage-originated room_sync is never pushed back outbound.
        echo = await bridge.on_room_sync({**inbound, "origin": "map_companion"})
        assert echo["accepted"] is False and echo["reason"] == "echo_suppressed"
        assert await bridge.push_room_sync(inbound) is False

        # 3. Legacy presence join still works synchronously
        legacy_join = bridge.on_presence_interaction({"role_id": "companion", "action": "join"})
        assert isinstance(legacy_join, dict) and legacy_join["ok"] is True

        # Normalizer edge checks
        assert normalize_room_sync_payload({"schema": "other.v1"}) is None
        assert normalize_spatial_interaction({"action": "join"}) is None


# ---------------------------------------------------------------------------
# 3. CompanionBridge — legacy peers & standalone resilience
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_companion_bridge_legacy_peer_and_standalone_resilience() -> None:
    class _LegacySevenCallbackHost:
        """Older host: only 7 callbacks on register_world_provider, no cottage/room_sync, push_role_state only."""

        def __init__(self) -> None:
            self.register_attempts = 0
            self.sleep_tokens: list[str] = []
            self.hint_tokens: list[str] = []
            self.unregistered: list[str] = []
            self.role_state_pushes: list[tuple[str, dict[str, Any]]] = []
            self.layout_patches: list[dict[str, Any]] = []

        def register_world_provider(
            self,
            provider_id: str,
            *,
            plugin: Any,
            get_live_location: Any = None,
            get_planning_places: Any = None,
            on_schedule_committed: Any = None,
            get_scene_visual_brief: Any = None,
            on_photo_generated: Any = None,
            poll_proactive_candidates: Any = None,
            on_presence_interaction: Any = None,
            display_name: str = "",
            priority: int = 0,
            is_active: Any = None,
            timeout_seconds: float = 3.0,
        ) -> str:
            self.register_attempts += 1
            return "legacy-reg-1"

        def unregister_world_provider(self, reg_id: str) -> bool:
            self.unregistered.append(reg_id)
            return True

        def register_sleep_state_listener(self, provider_id: str, callback: Any, *, plugin: Any = None) -> str:
            self.sleep_tokens.append("slp-1")
            return "slp-1"

        def unregister_sleep_state_listener(self, tok: str) -> bool:
            self.unregistered.append(tok)
            return True

        def register_room_hint_listener(self, provider_id: str, callback: Any, *, plugin: Any = None) -> str:
            self.hint_tokens.append("hnt-1")
            return "hnt-1"

        def unregister_room_hint_listener(self, tok: str) -> bool:
            self.unregistered.append(tok)
            return True

        def get_companion_snapshot(self) -> dict[str, Any]:  # legacy 0-arg signature!
            return {"active_schedule": "午后阅读", "user_id": "u_legacy"}

        def push_role_state(
            self,
            provider_id: str,
            *,
            plugin: Any,
            location: str = "",
            busy: str = "",
            mode: str = "override",
            display_name: str = "",
            user_id: str = "",
            role_id: str = "",
        ) -> bool:
            self.role_state_pushes.append((provider_id, {"plugin": plugin, "location": location, "busy": busy}))
            return True

        def patch_cottage_room_layout(self, patch: dict[str, Any]) -> dict[str, Any]:  # 1-arg layout-only fallback
            self.layout_patches.append(dict(patch))
            return {"ok": True}

    with _temp_service() as svc:
        legacy = _LegacySevenCallbackHost()
        bridge = CompanionBridge(svc)

        # Registers on attempt #1 (NEVER triggers a TypeError retry!) and binds secondary listeners
        assert bridge.try_register(host_api=legacy) is True
        assert legacy.register_attempts == 1
        assert legacy.sleep_tokens == ["slp-1"]
        assert legacy.hint_tokens == ["hnt-1"]

        # 0-arg legacy get_companion_snapshot works cleanly with empty structured dicts
        snap = bridge.get_companion_snapshot(user_id="u_legacy", role_id="r1")
        assert snap["active_schedule"] == "午后阅读"
        assert snap["daily_outfit"] == {} and snap["last_dream"] == {} and snap["body_clock"] == {}

        # Presence notification falls back to real push_role_state(provider_id, *, plugin, location, busy) signature
        assert await bridge.notify_host_presence_interaction(
            place_name="书店", room_name="二楼", activity="翻画册"
        ) is True
        assert len(legacy.role_state_pushes) == 1
        assert legacy.role_state_pushes[0][0] == PLUGIN_ID
        assert legacy.role_state_pushes[0][1]["location"] == "书店 · 二楼"

        # push_room_sync degrades gracefully to patch_cottage_room_layout when apply_room_sync is absent
        assert await bridge.push_room_sync({
            "schema": ROOM_SYNC_SCHEMA,
            "origin": "map_companion",
            "decor_style": "loft",
        }) is True
        assert legacy.layout_patches and legacy.layout_patches[0]["houseStyle"] == "loft"

        # Missing methods degrade gracefully
        assert bridge.sync_cottage_house_style(direction="pull")["reason"] == "api_method_absent"
        assert (await bridge.submit_autonomous_photo_moment({"place_name": "书店"}))["reason"] == "api_method_absent"

        # Unregister cleans up provider + both secondary listener tokens
        assert bridge.unregister() is True
        assert set(legacy.unregistered) == {"legacy-reg-1", "slp-1", "hnt-1"}

        # Standalone (no host at all)
        standalone = CompanionBridge(svc)
        assert standalone.host_capabilities()["connected"] is False
        assert await standalone.push_room_sync({"schema": ROOM_SYNC_SCHEMA, "origin": "map_companion", "decor_style": "cabin"}) is False
        assert standalone.pull_room_sync() is None


# ---------------------------------------------------------------------------
# 4. MemoryBridge — strict Plan-A MC-PR-27 parity & legacy resilience
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_memory_bridge_plan_a_mc_pr27_parity() -> None:
    with _temp_service() as svc:
        mbridge = MemoryBridge(svc)
        peer = _StrictPlanAMemoryPeer()
        place = _sample_place()

        caps = mbridge.peer_capabilities(external_bridge=peer)
        assert caps["connected"] is True
        assert all(caps["features"].values())

        # emit_capsule -> Plan-A record_capsule with flat geo fields + metadata (zero tags!)
        emitted = mbridge.emit_capsule(
            role_id="role_alpha",
            world_id="w_harbor",
            place=place,
            event_kind="photo_pin",
            title="转角咖啡馆留影",
            content="在临窗位置喝了拿铁",
            user_id="u_owner_42",
            room_id="cafe_hall",
            room_name="临窗大厅",
            extra_meta={"mood": "warm", "photo_url": "./api/photos/image/ph_01"},
            external_bridge=peer,
        )
        await asyncio.sleep(0)
        assert emitted["emitted"] is True and emitted["method"] == "record_capsule"
        cap_call = next(c[1] for c in peer.calls if c[0] == "record_capsule")
        assert cap_call["geo_place_id"] == "cafe_central"
        assert cap_call["geo_room_id"] == "cafe_hall"
        assert cap_call["geo_event_kind"] == "photo_pin"
        assert cap_call["mood"] == "warm"
        assert cap_call["photo_url"] == "./api/photos/image/ph_01"
        assert cap_call["source_surface"] == "map_companion"
        assert "tags" not in cap_call

        # record_memory co_present=True -> record_shared_experience; False -> record_persona_life
        r_shared = mbridge.record_memory(
            role_id="role_alpha",
            world_id="w_harbor",
            place=place,
            title="同游咖啡馆",
            content="聊了很久",
            co_present=True,
            user_id="u_owner_42",
            external_bridge=peer,
        )
        r_solo = mbridge.record_memory(
            role_id="role_alpha",
            world_id="w_harbor",
            place=place,
            title="独自小憩",
            content="窗外微风",
            co_present=False,
            external_bridge=peer,
        )
        await asyncio.sleep(0)
        assert r_shared["method"] == "record_shared_experience"
        assert r_solo["method"] == "record_persona_life"

        # query_location_memories -> Plan-A query_geo_memories (with role_id + include_private) + search
        items = await mbridge.query_location_memories(
            place_name="转角咖啡馆",
            city="晨光城",
            role_id="role_alpha",
            world_id="w_harbor",
            place_id="cafe_central",
            user_id="u_owner_42",
            external_bridge=peer,
            include_local=False,
        )
        assert len(items) == 2
        assert items[0]["id"] == "geo_mem_1"
        assert items[0]["room_name"] == "临窗大厅"
        assert items[0]["image_url"] == "./api/photos/image/ph_01"
        assert items[0]["emotion"] == "warm"
        geo_calls = [c[1] for c in peer.calls if c[0] == "query_geo_memories"]
        assert geo_calls[0]["role_id"] == "role_alpha"
        assert geo_calls[0]["include_private"] is True
        assert geo_calls[0]["geo_place_id"] == "cafe_central"
        assert geo_calls[1]["geo_city"] == "晨光城"

        # Sync query_place_memories skips async query_geo_memories with ZERO RuntimeWarning
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", RuntimeWarning)
            sync_res = mbridge.query_place_memories(
                role_id="role_alpha", place_id="cafe_central", world_id="w_harbor", external_bridge=peer
            )
        assert isinstance(sync_res, list)
        assert not [w for w in caught if issubclass(w.category, RuntimeWarning)]


@pytest.mark.asyncio
async def test_memory_bridge_legacy_peer_no_typeerror_fallback() -> None:
    class _LegacyMemoryPeer:
        """Older peer: no record_capsule, 3-arg query_geo_memories (no geo_city/role_id), 1-arg search."""

        def __init__(self) -> None:
            self.geo_calls = 0
            self.search_calls = 0
            self.persona_calls = 0

        def record_persona_life(self, *, content: str, metadata: dict[str, Any] | None = None) -> str:
            self.persona_calls += 1
            return "legacy_life"

        async def query_geo_memories(self, *, user_id: str, geo_place_id: str, limit: int = 5) -> list[dict[str, Any]]:
            self.geo_calls += 1
            return [{"id": "leg_1", "content": "旧版地理记忆", "metadata": {"geo_place_id": geo_place_id}}]

        async def search(self, query: str) -> list[dict[str, Any]]:
            self.search_calls += 1
            return [{"id": "leg_2", "content": f"旧版检索：{query}"}]

    with _temp_service() as svc:
        mbridge = MemoryBridge(svc)
        legacy = _LegacyMemoryPeer()
        place = _sample_place()

        # No record_capsule -> directly routes to record_persona_life without TypeError
        res = mbridge.emit_capsule(
            role_id="r1",
            world_id="w1",
            place=place,
            event_kind="footprint",
            title="路过",
            content="短暂停留",
            external_bridge=legacy,
        )
        assert res["emitted"] is True and res["method"] == "record_persona_life"
        assert legacy.persona_calls == 1

        # query_location_memories calls query_geo_memories ONCE (skips city query since geo_city not declared!)
        # and calls 1-arg search ONCE without top_k / session_context!
        rows = await mbridge.query_location_memories(
            place_name="转角咖啡馆",
            city="晨光城",
            place_id="cafe_central",
            user_id="u1",
            external_bridge=legacy,
            include_local=False,
        )
        assert legacy.geo_calls == 1
        assert legacy.search_calls == 1
        assert {r["id"] for r in rows} == {"leg_1", "leg_2"}

        # Group scope strictly isolated
        assert await mbridge.query_location_memories(
            place_name="转角咖啡馆", city="晨光城", scope_kind="group", external_bridge=legacy
        ) == []
