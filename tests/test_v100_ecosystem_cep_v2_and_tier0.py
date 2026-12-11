"""Commit 4: Companion Ecosystem Deep Synergy (Tier-0 Vanilla Bridge, CEP v2, Visual Brief Guard & Artifact API)."""

from __future__ import annotations

import base64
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

        # 1. room.state_synced topic subscribed alongside the 5 existing topics
        assert "room.state_synced" in subscribed_topics
        assert len(subscribed_topics) == 6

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
        assert cb._resolve_foreign_artifact_bytes(artifact_id="imgart_cep_v2") == _TINY_PNG
        assert cb._resolve_foreign_artifact_bytes(artifact_id="imgart_missing") is None

        # Static source guard: bridges/companion_bridge.py MUST NOT use os.walk or native_image.sqlite3!
        src = (PLUGIN_ROOT / "bridges" / "companion_bridge.py").read_text(encoding="utf-8")
        assert "native_image.sqlite3" not in src
        assert "os.walk(" not in src
        assert not hasattr(cb, "_discover_native_image_dbs")
    finally:
        svc.close()
