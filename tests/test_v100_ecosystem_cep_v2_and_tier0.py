"""Commit 4: Companion Ecosystem Deep Synergy (Tier-0 Vanilla Bridge, CEP v2, Visual Brief Guard & Artifact API)."""

from __future__ import annotations

import base64
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import main as map_main
from bridges.companion_bridge import (
    EXTERNAL_PROACTIVE_SCHEMA,
    EXTERNAL_STATE_SCHEMA,
    CompanionBridge,
)
from core.map_service import MapCompanionService

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _make_service(tmp_path: Path) -> MapCompanionService:
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False, "enable_companion_bridge": True},
    )


@pytest.mark.asyncio
async def test_window_notifications_refresh_one_slot_and_discard_revoked_candidates(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from bridges.extension_window import COMPANION_ID
    from core.world_models import ProactiveCandidate

    svc = _make_service(tmp_path)
    rid, world, _, place = svc.resolve_active_context()
    callbacks, writes, events = [], [], []
    grant = dict(
        ok=True, user_id="owner", role_id="role-live", window_id="window", account_id="account",
        platform="qq", session_id="qq:FriendMessage:bound", owner_bot_id="owner-bot", persona_id="persona",
        authorization_version="one", capabilities=["external_state.write", "role_activities.read", "proactive.signal"],
    )

    def publish(*args, **kwargs):
        writes.append(kwargs)
        return {"ok": True, "token": "only-this-row"}

    methods = ["get_extension_target", "register_extension", "put_external_state",
               "list_role_activities", "push_extension_mobile_event"]
    api = SimpleNamespace(
        capabilities=lambda: {"cep_v2_primitives": methods},
        register_extension=lambda *args, **kw: "secret",
        unregister_extension=lambda *args, **kw: True,
        get_extension_target=lambda **kw: dict(grant),
        register_context_provider=lambda *args, **kw: callbacks.append(kw) or "provider",
        unregister_context_provider=lambda *args, **kw: True,
        put_external_state=publish,
        list_role_activities=lambda **kw: {"ok": True, "role_id": grant["role_id"], "window_id": grant["window_id"],
            "activities": [{"activity_id": "activity", "state": "active", "description": "private marker"}]},
        push_extension_mobile_event=lambda **kw: events.append(kw["payload"]) or {"ok": True, "scheduled": 1},
    )
    star = SimpleNamespace(name=COMPANION_ID, activated=True, star_cls=SimpleNamespace(extension_api=api))
    bridge = CompanionBridge(svc, plugin=object(), astrbot_context=SimpleNamespace(get_registered_star=lambda name: star))
    svc.attach_hooks(private_chat_binding_fn=bridge.get_private_chat_binding)
    context = {"role_id": grant["role_id"], "window_id": "window", "user_id": "owner"}
    try:
        assert bridge.try_register() and bridge.try_register()
        assert len(callbacks) == len(writes) == 1
        assert bridge.host_handles_context_injection
        assert callbacks[0]["get_context"](context) is None
        bridge.refresh_authorized_window()
        assert len(writes) == 1
        version, expiry, token = bridge._state_leases["window"]
        bridge._state_leases["window"] = (version, expiry - 901, token)
        bridge.refresh_authorized_window()
        assert len(writes) == 2 and writes[-1]["token"] == token
        assert callbacks[0]["get_context"](context) is None
        assert bridge.push_mobile_event("memory_added", {"world_id": world.world_id, "role_id": rid, "text": "private marker"}) == 1
        assert set(events[0]) == {"event_id", "world_id", "role_id", "kind", "revision", "scope"}
        state = await svc.get_state()
        assert state["companion_permissions"]["granted"] == sorted(grant["capabilities"])
        assert state["role_activities"] == [{"activity_id": "activity", "state": "active"}]
        assert not (await svc.get_state(scope="group"))["role_activities"]
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        svc.storage.add_proactive_candidate(ProactiveCandidate(
            "real-event", rid, "first_visit", "title", "summary", place.place_id, expires_at=expires,
        ))
        poll = callbacks[0]["poll_proactive"]
        result = poll(context)
        assert result[0]["signal_id"] == "real-event" and result[0]["expires_at"] == expires
        assert not poll({**context, "window_id": "different"})
        grant.update(authorization_version="two", capabilities=["role_activities.read"])
        assert not poll(context) and not bridge.host_handles_context_injection
        assert not bridge.push_mobile_event("memory_added", {"world_id": world.world_id, "role_id": rid})
        assert not (await svc.get_state())["role_activities"]
        bridge.unregister()
        assert not poll(context)
    finally:
        bridge.unregister()
        svc.close()


@pytest.mark.asyncio
async def test_async_readonly_role_is_scoped_coalesced_and_retired_on_reload(tmp_path: Path) -> None:
    from core.services.role_scope import bind_memory_target

    svc = _make_service(tmp_path)
    bridge = CompanionBridge(svc)
    gate = asyncio.Event()
    started = asyncio.Event()
    calls = []

    async def snapshot(*, user_id, role_id, window_id):
        calls.append((user_id, role_id, window_id))
        started.set()
        await gate.wait()
        if user_id == "denied":
            return {"ok": False, "role_name": "never shown"}
        return {
            "schema": "companion.role-context-snapshot.v1", "role_profile": {"name": "same name"},
            "role_id": role_id, "user_id": user_id, "window_id": window_id,
            "role_state": {"location": window_id, "private": "private marker"},
            "recent_self_utterances": [{"text": "private marker"}],
        }

    try:
        actor = SimpleNamespace(get_role_context_snapshot=snapshot)
        assert not bridge.try_register(host_api=actor)
        assert bridge.has_readonly_host and not bridge.is_connected
        target = {"user_id": "one", "role_id": "role-one", "window_id": "a"}
        operations = [asyncio.create_task(bridge.refresh_readonly_role(**target)) for _ in range(12)]
        await asyncio.wait_for(started.wait(), 2)
        operations[0].cancel()
        gate.set()
        outcomes = await asyncio.gather(*operations, return_exceptions=True)
        assert len(calls) == 1 and bridge.is_connected and bridge.tier0_readonly_active
        assert all(row["role_id"] == "role-one" for row in outcomes[1:])
        assert "private marker" not in str(outcomes)
        with bind_memory_target(target):
            view = bridge.get_companion_snapshot(role_id="role-one")
            assert view["role_state"]["location"] == "a"
        with bind_memory_target({**target, "window_id": "b"}):
            assert not bridge.get_companion_snapshot(role_id="role-one")["connected"]
        second = await bridge.refresh_readonly_role(**{**target, "role_id": "role-two", "window_id": "b"})
        assert second["role_state"]["location"] == "b" and second["role_id"] == "role-two"
        assert not await bridge.refresh_readonly_role(**{**target, "user_id": "denied"})
        gate.clear()
        bridge._reader.timeout = 0.02
        assert not await bridge.refresh_readonly_role(**target)
        with bind_memory_target(target):
            assert not bridge.get_companion_snapshot(role_id="role-one")["connected"]
        bridge._reader.timeout = 2.0
        started.clear()
        stale = asyncio.create_task(bridge.refresh_readonly_role(**target))
        await asyncio.wait_for(started.wait(), 1)
        for index in range(20):
            current = SimpleNamespace(
                get_role_context_snapshot=lambda **kw: {"role_id": "role-live", "role_name": "live"},
            )
            assert bridge.try_register(host_api=current)
        gate.set()
        assert not await stale and bridge.get_companion_snapshot()["role_id"] == "role-live"
        assert bridge._resolved_user_id == ""
    finally:
        bridge.unregister()
        svc.close()


@pytest.mark.asyncio
async def test_private_window_rechecks_receipts_and_never_calls_the_legacy_writer(tmp_path: Path) -> None:
    from bridges.extension_window import COMPANION_ID, MAP_ID

    svc = _make_service(tmp_path)
    plugin = object()
    permissions = ["scene_chat.reply"]
    calls = []
    started, release = asyncio.Event(), asyncio.Event()
    version = "one"
    registered = {}

    def register(extension_id, *, plugin_id, plugin, capabilities, is_active):
        assert extension_id == plugin_id == MAP_ID
        assert "scene_chat.deliver" in capabilities and is_active()
        registered["plugin"] = plugin
        return "test-in-memory"

    def target(**auth):
        assert auth["extension_token"] == "test-in-memory"
        return dict(ok=True, account_id="account", role_id="role-a", owner_bot_id="bot-a", bot_id="route",
                    platform="qq", session_id="qq:FriendMessage:window", user_id="user", window_id="window",
                    persona_id="persona", authorization_version=version, capabilities=list(permissions))

    async def whisper(**params):
        calls.append(params)
        started.set()
        await release.wait()
        return {"ok": True, "reply": "old window", "history_recorded": True, "delivered": True}

    api = SimpleNamespace(
        capabilities=lambda: dict(cep_v2_primitives=["register_extension", "get_extension_target", "extension_scene_whisper"]),
        register_extension=register, get_extension_target=target, extension_scene_whisper=whisper,
        companion_whisper=lambda **kw: pytest.fail("legacy send is not an authorization fallback"),
        unregister_extension=lambda *args, **kwargs: True,
    )
    meta = SimpleNamespace(name=COMPANION_ID, activated=False, star_cls=SimpleNamespace(extension_api=api))
    context = SimpleNamespace(get_registered_star=lambda key: meta if key == COMPANION_ID else None)
    bridge = CompanionBridge(svc, plugin=plugin, astrbot_context=context)
    try:
        assert not bridge.try_register()
        meta.activated = True
        assert bridge.try_register() and registered["plugin"] is plugin
        assert "test-in-memory" not in str(bridge.host_capabilities())
        assert "test-in-memory" not in str(svc.memory_target())
        assert svc.private_owner() and svc.private_owner() != "standalone"
        blocked = await svc.scene_chat({"text": "fixture", "sync_to_qq": True, "request_id": "one"})
        assert not blocked["ok"] and not calls
        permissions.append("scene_chat.deliver")
        pending = asyncio.create_task(svc.scene_chat({"text": "fixture", "sync_to_qq": True, "request_id": "two"}))
        await asyncio.wait_for(started.wait(), 2)
        version = "two"
        release.set()
        old = await pending
        assert not old["ok"] and "old window" not in str(old)
        assert len(calls) == 1 and calls[0]["request_id"] == "two"
        new = await svc.scene_chat({"text": "fixture", "sync_to_qq": True, "request_id": "three"})
        assert new["delivered"] and new["history_recorded"] and calls[-1]["authorization_version"] == "two"
        meta.star_cls = SimpleNamespace(extension_api=object())
        assert not bridge.is_connected
        assert (await bridge._host_api.extension_scene_whisper(text="after unload"))["ok"] is False
        assert len(calls) == 2
    finally:
        bridge.unregister()
        svc.close()


# ---------------------------------------------------------------------------
# 1. Tier-0 upstream vanilla private_companion readonly-snapshot bridge
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_tier0_vanilla_readonly_bridge_connects_and_keeps_standalone_context(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # Upstream vanilla private_companion exposes ONLY readonly snapshot (no CEP hooks, no register_world_provider)
        vanilla_api = SimpleNamespace(
            get_role_context_snapshot=lambda user_id="", role_id="": {
                "user_id": "owner_u1",
                "role_id": "role_vanilla",
                "role_name": "星见遥",
                "is_sleeping": False,
                "sleep_state": "awake",
                "timezone_mode": "follow_user",
                "mood": {"mood": "warm", "label": "柔和开心", "energy": 0.8},
            },
            get_role_profile=lambda user_id="", role_id="": {
                "name": "星见遥",
                "city": "青岛",
            },
        )
        cb = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)
        assert cb.try_register(host_api=vanilla_api) is True
        assert cb.is_connected is True
        assert cb.tier0_readonly_active is True
        assert cb.bridge_tier == "tier0_readonly"
        assert cb.host_handles_context_injection is False

        caps_diag = cb.host_capabilities()
        assert caps_diag["bridge_tier"] == "tier0_readonly"
        assert caps_diag["tier0_readonly"] is True
        assert caps_diag["host_handles_context_injection"] is False

        # Role profile pulled from vanilla snapshot
        prof = cb.get_connected_role_profile()
        assert prof["role_name"] == "星见遥"

        # Standalone on_llm_request_ambient_world MUST still inject context under tier0_readonly!
        plugin = object.__new__(map_main.MapCompanionPlugin)
        plugin.enabled = True
        plugin.service = svc
        plugin.companion_bridge = cb
        plugin.context = None
        req = SimpleNamespace(system_prompt="Base prompt.")
        ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True)
        await plugin.on_llm_request_ambient_world(ev, req)
        assert "<map_world_live_context>" in req.system_prompt

        # Clean unregister resets Tier-0 state
        assert cb.unregister() is True
        assert cb.is_connected is False
        assert cb.bridge_tier == "standalone"
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 2. CEP v2: external-state.v1, external-proactive.v1, room.state_synced & honest delivery
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_cep_v2_external_state_proactive_room_sync_and_honest_delivery(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        pushed_states: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
        cleared_states: list[tuple[str, str]] = []
        proactive_signals: list[tuple[str, dict[str, Any]]] = []
        afterglows: list[tuple[str, dict[str, Any]]] = []
        subscribed_topics: dict[str, Any] = {}

        def _put_external_state(namespace: str, slot: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
            pushed_states.append((namespace, slot, dict(payload), dict(kwargs)))
            return {"ok": True, "token": "ext_tok_1"}

        def _clear_external_state(namespace: str, slot: str, **kwargs: Any) -> bool:
            cleared_states.append((namespace, slot))
            return True

        def _subscribe_event(topic: str, handler: Any, **kwargs: Any) -> str:
            subscribed_topics[topic] = handler
            return f"tok:{topic}"

        async def _submit_proactive_signal(signal_id: str, **kwargs: Any) -> dict[str, Any]:
            proactive_signals.append((signal_id, dict(kwargs)))
            # Test honest delivery check: ok=True with queued=False must NOT report submitted=True!
            if signal_id == "sig_not_queued":
                return {"ok": True, "queued": False, "delivered": False, "reason": "quiet_hours"}
            return {"ok": True, "accepted": True, "queued": True, "signal_id": signal_id}

        def _record_external_afterglow(event_id: str, **kwargs: Any) -> dict[str, Any]:
            afterglows.append((event_id, dict(kwargs)))
            return {"ok": True}

        cep_v2_api = SimpleNamespace(
            put_external_state=_put_external_state,
            clear_external_state=_clear_external_state,
            subscribe_event=_subscribe_event,
            unsubscribe_event=lambda tok: True,
            submit_proactive_signal=_submit_proactive_signal,
            record_external_afterglow=_record_external_afterglow,
            submit_extension_media_moment=lambda payload, mode="active_chat", **kw: {
                "ok": True,
                "delivered": False,
                "sent": False,
                "reason": "channel_unavailable",
            },
        )

        cb = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)
        assert cb.try_register(host_api=cep_v2_api) is True
        assert cb.cep_v2_active is True
        assert cb.bridge_tier == "cep_v2"
        assert cb.host_handles_context_injection is True

        # 1. room.state_synced + extension.permissions_changed subscribed alongside the 5 existing topics
        assert "room.state_synced" in subscribed_topics
        assert "extension.permissions_changed" in subscribed_topics
        assert len(subscribed_topics) == 7

        # 2. Initial put_external_state pushed with usage_hints & exclude_actions
        assert len(pushed_states) >= 1
        ns, slot, payload, kwargs = pushed_states[-1]
        assert ns == "map" and slot == "location"
        assert payload["schema"] == EXTERNAL_STATE_SCHEMA
        assert "chat_ambient" in payload["usage_hints"]
        assert "image.edit" in payload["exclude_actions"]
        assert "cosplay" in payload["exclude_actions"]

        # 3. record_external_afterglow works cleanly
        ag_res = cb.record_cep_v2_afterglow(
            event_id="ev_sunset_1",
            kind="map_arrival",
            summary="刚走到海滨栈道看晚霞",
            mood_cue="relaxed",
        )
        assert ag_res["ok"] is True
        assert len(afterglows) == 1

        # 4. submit_autonomous_photo_moment prefers CEP v2 submit_proactive_signal
        ok_sig = await cb.submit_autonomous_photo_moment(
            {"signal_id": "sig_ok_1", "place_name": "海滨栈道", "caption": "晚霞很美"},
            host_api=cep_v2_api,
        )
        assert ok_sig["submitted"] is True
        assert ok_sig["fallback_pin_only"] is False
        assert proactive_signals[-1][1]["facts"]["schema"] == EXTERNAL_PROACTIVE_SCHEMA

        # 5. Honest delivery check: ok=True + queued=False -> submitted=False & fallback_pin_only=True!
        not_queued = await cb.submit_autonomous_photo_moment(
            {"signal_id": "sig_not_queued", "place_name": "海滨栈道"},
            host_api=cep_v2_api,
        )
        assert not_queued["submitted"] is False
        assert not_queued["fallback_pin_only"] is True

        # 6. Honest active-chat delivery check: ok=True + delivered=False -> delivered=False!
        not_sent = await cb.deliver_world_photo_to_user(
            {"place_name": "海滨栈道", "caption": "测试"},
            host_api=cep_v2_api,
        )
        assert not_sent["delivered"] is False

        # 7. Unregister cleanly clears external state slot
        cb.unregister()
        assert ("map", "location") in cleared_states
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 3. Visual brief suppression for image.edit / cosplay + zero native_image.sqlite3 os.walk
# ---------------------------------------------------------------------------
def test_visual_brief_excludes_image_edit_and_cosplay_and_artifact_api_only(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        cb = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)

        # Normal daily selfie / ambient request gets crisp visual brief with exclude_actions metadata
        normal = cb._get_cep_visual_brief({"action": "daily_selfie"})
        assert isinstance(normal, dict) and normal.get("summary")
        assert "image.edit" in normal.get("exclude_actions", [])
        assert "cosplay" in normal.get("exclude_actions", [])

        # image.edit / cosplay / reference_edit / outfit_swap MUST return None (zero sofa/room contamination!)
        for req in (
            {"action": "image.edit"},
            {"purpose": "cosplay"},
            {"intent": "cosplay_shoot"},
            {"task_kind": "reference_edit"},
            {"mode": "outfit_swap"},
            {"is_cosplay": True},
            {"is_image_edit": True},
            SimpleNamespace(action="image.edit"),
        ):
            assert cb._get_cep_visual_brief(req) is None, f"Failed to suppress CEP brief for {req!r}"
            assert cb.get_scene_visual_brief(req) is None, f"Failed to suppress scene brief for {req!r}"

        # Artifact resolution uses CEP read_extension_artifact (zero os.walk / native_image.sqlite3!)
        cb._host_api = SimpleNamespace(
            read_extension_artifact=lambda aid: {"content": _TINY_PNG} if aid == "imgart_cep_v2" else None
        )
        assert cb._resolve_foreign_artifact_bytes(artifact_id="imgart_cep_v2") is None
        from approved_artifact_fixture import ArtifactHost
        cb._host_api = ArtifactHost(svc._primary_role_id(), {"imgart_cep_v2": _TINY_PNG}).window
        assert cb._resolve_foreign_artifact_bytes(artifact_id="imgart_cep_v2") == _TINY_PNG
        assert cb._resolve_foreign_artifact_bytes(artifact_id="imgart_missing") is None

        # Static source guard: bridges/companion_bridge.py MUST NOT use os.walk or native_image.sqlite3!
        src = (PLUGIN_ROOT / "bridges" / "companion_bridge.py").read_text(encoding="utf-8")
        assert "native_image.sqlite3" not in src
        assert "os.walk(" not in src
        assert not hasattr(cb, "_discover_native_image_dbs")
    finally:
        svc.close()
