"""PR-M1 Backend Regression Suite: 4-state linkage diagnostics, <1s permission hot-heal,
anti-schizophrenia guards, and home schedule graceful resolution."""

from __future__ import annotations

import asyncio
import base64
import io
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from bridges.avatar_bridge import CharacterAvatarBridge
from bridges.companion_bridge import (
    DEFAULT_SYNC_CAPABILITIES,
    EXTENSION_PERMISSIONS_CHANGED_TOPIC,
    CompanionBridge,
)
from bridges.extension_window import COMPANION_ID, MAP_ID
from core.host_calendar import CalendarBatch, resolve_entries
from core.map_service import MapCompanionService
from core.services.state_snapshot import derive_linkage_diagnostics
import transport.handlers_core  # noqa: F401
from transport.http_core import HANDLERS, NeutralRequest, RouterContext

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_jpeg_data_url() -> str:
    img = Image.new("RGB", (64, 64), (72, 138, 126))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _make_service(tmp_path: Path) -> MapCompanionService:
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False, "enable_companion_bridge": True},
    )


def _make_cep_v2_harness(tmp_path: Path, *, initial_caps: list[str] | None = None):
    svc = _make_service(tmp_path)
    rid, world, _, _place = svc.resolve_active_context()
    avatar_data_url = _make_jpeg_data_url()
    subscribed: dict[str, Any] = {}
    grant_state: dict[str, Any] = {
        "ok": bool(initial_caps),
        "reason": "" if initial_caps else "account_not_authorized",
        "user_id": "owner-1",
        "role_id": "role-live",
        "window_id": "win-1",
        "account_id": "acc-1",
        "platform": "qq",
        "session_id": "qq:FriendMessage:owner-1",
        "owner_bot_id": "bot-1",
        "persona_id": "persona-1",
        "authorization_version": "ver-1" if initial_caps else "",
        "capabilities": list(initial_caps or []),
    }

    now_day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()

    def _get_target(**kw: Any) -> dict[str, Any]:
        if not grant_state.get("ok"):
            return {"ok": False, "reason": grant_state.get("reason") or "account_not_authorized"}
        return dict(grant_state)

    def _get_snapshot(**kw: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "connected": True,
            "available": True,
            "role_id": grant_state["role_id"],
            "user_id": grant_state["user_id"],
            "window_id": grant_state["window_id"],
            "calendar_source": "companion",
            "calendar_date": now_day,
            "calendar_timezone": "Asia/Shanghai",
            "calendar_revision": 7,
            "calendar_complete": True,
            "today_calendar_items": [
                {
                    "id": "home-vinyl-1",
                    "title": "被炉听黑胶与闲聊放松",
                    "start_at": "21:10",
                    "end_at": "22:35",
                    "outing_kind": "stay_in",
                    "room_category": "living",
                }
            ],
            "role_state": {
                "location": "客厅被炉里",
                "room_category": "living",
                "outing_kind": "stay_in",
                "busy": "在客厅听黑胶放松",
            },
        }

    async def _get_public_identity(**kw: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "available": True,
            "role_id": grant_state["role_id"],
            "account_id": grant_state["account_id"],
            "window_id": grant_state["window_id"],
            "user_id": grant_state["user_id"],
            "authorization_version": grant_state["authorization_version"],
            "avatar_data_url": avatar_data_url,
            "avatar_version": "rev-1",
        }

    methods = [
        "register_extension",
        "unregister_extension",
        "get_extension_target",
        "get_role_public_identity",
        "get_extension_role_snapshot",
        "put_external_state",
        "clear_external_state",
        "sync_room_state",
        "get_device_context",
        "list_role_activities",
    ]
    api = SimpleNamespace(
        capabilities=lambda: {
            "cep_v2_primitives": methods,
            "extension_data_capabilities": sorted(DEFAULT_SYNC_CAPABILITIES | {"role_activities.read"}),
        },
        register_extension=lambda *a, **kw: "ext-tok-1",
        unregister_extension=lambda *a, **kw: True,
        get_extension_target=_get_target,
        get_role_public_identity=_get_public_identity,
        get_extension_role_snapshot=_get_snapshot,
        put_external_state=lambda *a, **kw: {"ok": True, "token": "state-tok"},
        clear_external_state=lambda *a, **kw: True,
        sync_room_state=lambda *a, **kw: {"ok": True},
        get_device_context=lambda *a, **kw: {"ok": True, "available": False},
        list_role_activities=lambda *a, **kw: {
            "ok": True,
            "role_id": grant_state["role_id"],
            "window_id": grant_state["window_id"],
            "activities": [],
        },
        subscribe_event=lambda topic, handler, **kw: subscribed.setdefault(topic, handler) and f"tok:{topic}",
        unsubscribe_event=lambda tok: True,
    )
    star = SimpleNamespace(name=COMPANION_ID, activated=True, star_cls=SimpleNamespace(extension_api=api))
    ctx = SimpleNamespace(get_registered_star=lambda name: star if name == COMPANION_ID else None)
    bridge = CompanionBridge(svc, plugin=object(), astrbot_context=ctx)
    avatar_bridge = CharacterAvatarBridge(
        svc,
        host_api_fn=lambda: bridge._host_api,
        companion_connected_fn=lambda: bridge.is_connected,
    )
    bridge.set_avatar_sync_fn(avatar_bridge.sync_from_companion)
    svc.attach_hooks(
        companion_connected_fn=lambda: bridge.is_connected,
        private_chat_binding_fn=bridge.get_private_chat_binding,
        companion_snapshot_fn=bridge.get_companion_snapshot,
        avatar_info_fn=avatar_bridge.get_avatar_info,
    )
    return svc, bridge, avatar_bridge, grant_state, subscribed, rid, world


def test_derive_linkage_diagnostics_four_states_and_four_core_defaults() -> None:
    st_stand, d_stand = derive_linkage_diagnostics(companion_connected=False, bridge_tier="standalone")
    assert st_stand == "standalone"
    assert d_stand["total_default_count"] == 4
    assert d_stand["granted_count"] == 0
    assert [c["key"] for c in d_stand["capabilities"]] == [
        "role_identity.read",
        "role_context.read",
        "external_state.write",
        "room_state.sync",
    ]

    st_pend, d_pend = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={"bound": False, "reason": "account_not_authorized", "granted": [], "pending": list(DEFAULT_SYNC_CAPABILITIES)},
    )
    assert st_pend == "pending_authorization"
    assert d_pend["authorized"] is False
    assert d_pend["granted_count"] == 0
    assert len(d_pend["missing_default_capabilities"]) == 4

    st_part, d_part = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "reason": "",
            "granted": ["role_identity.read", "role_context.read", "external_state.write"],
            "pending": ["room_state.sync"],
        },
    )
    assert st_part == "partial"
    assert d_part["authorized"] is True
    assert d_part["granted_count"] == 3
    assert d_part["missing_default_capabilities"] == ["room_state.sync"]

    # Pure-QQ user clicking Cottage's 4-item recommended preset (WITHOUT mobile device_context.read) gets full!
    st_full, d_full = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "reason": "",
            "granted": sorted(DEFAULT_SYNC_CAPABILITIES),
            "pending": ["device_context.read"],
        },
    )
    assert st_full == "full"
    assert d_full["authorized"] is True
    assert d_full["granted_count"] == 4
    assert d_full["missing_default_capabilities"] == []
    assert all(item["granted"] and item["status"] == "granted" for item in d_full["capabilities"])


@pytest.mark.asyncio
async def test_permissions_changed_event_hot_heals_avatar_schedule_and_sse_in_1s(tmp_path: Path) -> None:
    svc, bridge, avatar_bridge, grant_state, subscribed, rid, world = _make_cep_v2_harness(tmp_path, initial_caps=[])
    try:
        assert bridge.try_register() is True
        assert EXTENSION_PERMISSIONS_CHANGED_TOPIC in subscribed
        # At 0 grants: honest diagnostics (pending_authorization, not authorized, avatar permission false)
        assert bridge.is_connected is True
        assert bridge.is_authorized is False
        state0 = await svc.get_state()
        assert state0["linkage_status"] == "pending_authorization"
        assert state0["bridge_tier"] == "cep_v2"
        assert state0["linkage_diagnostics"]["authorized"] is False
        assert state0["private_chat_binding"]["authorized"] is False
        assert state0["private_chat_binding"]["badge_label"] == "尚未授权私聊窗口"
        assert state0["avatar"]["has_image"] is False
        assert state0["avatar"]["avatar_permission_granted"] is False
        assert state0["avatar"]["permission_reason"] == "account_not_authorized"

        # Group scope strips private linkage diagnostics
        group_state = await svc.get_state(scope="group")
        assert group_state["linkage_diagnostics"] is None

        # Other extension's permission event is ignored
        other_res = subscribed[EXTENSION_PERMISSIONS_CHANGED_TOPIC]({"extension_id": "some_other_plugin"})
        assert other_res["accepted"] is False

        # Grant all 5 default sync capabilities and emit extension.permissions_changed!
        seq_before = svc.sse_hub.latest_seq
        grant_state.update(
            ok=True,
            reason="",
            authorization_version="ver-granted-1",
            capabilities=sorted(DEFAULT_SYNC_CAPABILITIES),
        )
        res = subscribed[EXTENSION_PERMISSIONS_CHANGED_TOPIC]({"extension_id": MAP_ID})
        assert res["accepted"] is True

        # Wait for scheduled hot-heal task (<1s!) to finish avatar + schedule + scene_update SSE events
        ev_types: set[str] = set()
        for _ in range(40):
            polled = svc.poll_sse_events(since_seq=seq_before, scope="private", limit=64)
            ev_types = {ev["type"] for ev in polled["events"]}
            if (
                avatar_bridge.get_avatar_info(role_id=rid)["has_image"]
                and {"avatar_updated", "presence_updated", "itinerary_updated"} <= ev_types
            ):
                break
            await asyncio.sleep(0.025)

        av_info = avatar_bridge.get_avatar_info(role_id=rid)
        assert av_info["has_image"] is True
        assert av_info["source"] == "companion_sync"
        assert av_info["avatar_permission_granted"] is True

        # Verify SSE emitted avatar_updated, presence_updated (scene_update), and itinerary_updated
        assert "avatar_updated" in ev_types
        assert "presence_updated" in ev_types
        assert "itinerary_updated" in ev_types

        # Verify schedule was committed and linkage_status is now full!
        state1 = await svc.get_state()
        assert state1["linkage_status"] == "full"
        assert state1["linkage_diagnostics"]["granted_count"] == 4
        assert bridge.is_authorized is True
        itin = svc.get_itinerary(role_id=rid, world_id=world.world_id)
        assert any(leg.get("title") == "被炉听黑胶与闲聊放松" for leg in itin["legs"])

        # Revoke role_identity.read -> SSE immediately emits avatar_updated(has_image=False) and linkage drops to partial
        seq_revoke = svc.sse_hub.latest_seq
        grant_state.update(
            authorization_version="ver-revoked-2",
            capabilities=sorted(DEFAULT_SYNC_CAPABILITIES - {"role_identity.read"}),
        )
        await bridge.reconcile_permissions_change_async(force=False, reason="permissions_changed")
        polled_rev = svc.poll_sse_events(since_seq=seq_revoke, scope="private", limit=64)
        av_events = [ev for ev in polled_rev["events"] if ev["type"] == "avatar_updated"]
        assert av_events and av_events[-1]["data"]["has_image"] is False
        state2 = await svc.get_state()
        assert state2["linkage_status"] == "partial"
        assert "role_identity.read" in state2["linkage_diagnostics"]["missing_default_capabilities"]
    finally:
        bridge.unregister()
        svc.close()


@pytest.mark.asyncio
async def test_watchdog_fallback_heals_avatar_and_schedule_without_bus_event(tmp_path: Path) -> None:
    svc, bridge, avatar_bridge, grant_state, _subscribed, rid, _world = _make_cep_v2_harness(tmp_path, initial_caps=[])
    try:
        assert bridge.try_register() is True
        assert avatar_bridge.get_avatar_info(role_id=rid)["has_image"] is False

        # Grant permissions WITHOUT emitting any bus event -> 30s watchdog catches & heals!
        grant_state.update(
            ok=True,
            reason="",
            authorization_version="ver-watchdog-1",
            capabilities=sorted(DEFAULT_SYNC_CAPABILITIES),
        )
        res = await bridge.watchdog_sync_permissions_async()
        assert res["changed"] is True
        assert res["avatar_synced"] is True
        assert res["reconciled"] is True
        assert avatar_bridge.get_avatar_info(role_id=rid)["has_image"] is True
    finally:
        bridge.unregister()
        svc.close()


@pytest.mark.asyncio
async def test_anti_schizophrenia_blocks_fake_outings_and_stroll_when_role_context_pending(tmp_path: Path) -> None:
    svc, bridge, _av, _grant_state, _subscribed, rid, world = _make_cep_v2_harness(tmp_path, initial_caps=[])
    try:
        assert bridge.try_register() is True
        # Connected via CEP v2, 0 grants -> MUST NOT fabricate autonomous_daily or organic_indoor_stroll!
        plan_res = await svc.plan_autonomous_itinerary(role_id=rid, world_id=world.world_id, force=False)
        assert plan_res["planned"] is False
        assert plan_res["reason"] == "companion_authorization_pending"
        assert not svc.storage.list_itinerary_legs(world.world_id, rid, statuses=("planned",))

        adv_res = await svc.advance_itinerary(role_id=rid, world_id=world.world_id, auto_plan_if_empty=True)
        assert adv_res["advanced"] is False
        assert not svc.storage.list_itinerary_legs(world.world_id, rid, statuses=("planned",))

        # Force organic stroll eligibility -> MUST STILL BE BLOCKED while authorization is pending!
        svc.living_routine.should_stroll_indoor = lambda _rid: True  # type: ignore[method-assign]
        routine_res = await svc.sync_living_routine(role_id=rid, force=False)
        assert routine_res["moved"] is False
        assert routine_res["reason"] == "companion_authorization_pending"
    finally:
        bridge.unregister()
        svc.close()


def test_host_calendar_gracefully_maps_home_schedules_to_home_place_and_room(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        rid, world, _, _ = svc.resolve_active_context()
        places = svc.storage.list_places(world.world_id)
        spaces = svc.storage.list_indoor_spaces(world.world_id)
        now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        batch = CalendarBatch.parse(
            {
                "calendar_source": "companion",
                "calendar_date": "2026-12-16",
                "calendar_timezone": "UTC",
                "calendar_revision": 1,
                "calendar_complete": True,
            },
            now=now,
            default_timezone="UTC",
        )
        items = [
            # Generic alias place_id="home" with indoor room_category -> must map to home_place + room, NOT skip!
            {
                "id": "home-alias-1",
                "title": "被炉听黑胶与闲聊放松",
                "place_id": "home",
                "outing_kind": "stay_in",
                "room_category": "living",
                "start_at": "11:00",
                "end_at": "12:30",
            },
            # Empty title with only indoor location hint -> must map to home_place + room, NOT skip!
            {
                "id": "home-empty-title-2",
                "title": "",
                "location": "书房",
                "start_at": "13:00",
                "end_at": "14:00",
            },
            # Explicit unknown outdoor place_id with no home signal -> still skipped safely
            {
                "id": "unknown-outdoor-3",
                "title": "神秘站点",
                "place_id": "nonexistent_outdoor_place_999",
                "outing_kind": "cafe",
                "start_at": "15:00",
                "end_at": "16:00",
            },
        ]
        changes = resolve_entries(items, batch, world=world, places=places, spaces=spaces, owner="owner-a", now=now)
        assert len(changes.entries) == 2
        assert changes.skipped == 1
        assert all(entry["room_id"] for entry in changes.entries)
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_companion_sync_endpoint_triggers_hot_sync_and_blocks_group(tmp_path: Path) -> None:
    svc, bridge, _av, grant_state, _subscribed, _rid, _world = _make_cep_v2_harness(
        tmp_path, initial_caps=sorted(DEFAULT_SYNC_CAPABILITIES)
    )
    try:
        assert bridge.try_register() is True
        ctx = RouterContext(
            SimpleNamespace(
                service=svc,
                companion_bridge=bridge,
                tunnel_manager=SimpleNamespace(status=lambda: {}),
                plugin_root=PLUGIN_ROOT,
            )
        )
        group_res = await HANDLERS["companion_sync"](ctx, NeutralRequest(transport="standalone", query={"scope": "group"}))
        assert group_res.status == 403

        priv_res = await HANDLERS["companion_sync"](ctx, NeutralRequest(transport="standalone", query={"scope": "private"}))
        assert priv_res.status == 200
        data = priv_res.body["data"]
        assert data["linkage_status"] == "full"
        assert data["avatar_synced"] is True
        assert data["avatar"]["has_image"] is True
    finally:
        bridge.unregister()
        svc.close()
