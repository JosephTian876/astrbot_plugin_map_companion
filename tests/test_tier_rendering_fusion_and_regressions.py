"""Tests for 3-tier rendering, pure-text companion mode, ecosystem fusion,
anti-drift GPS/timezone accuracy, Hook 6 memory sync, and live log regression fixes.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import tempfile
import threading
import time
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import bridges.http_transport as http_transport
from bridges.companion_bridge import CompanionBridge
from bridges.memory_bridge import MemoryBridge
from memory_fixture import private_target
from bridges.web_server import MapWebServer
from core.art_review_gate import ArtVisionReviewGate
from core.map_service import MAP_SKILL_TOOL_NAMES, MapCompanionService
from core.performance_tuner import (
    detect_hardware_profile,
    resolve_performance_plan,
    resolve_render_tier,
)
from core.services.common import CHAT_FIRST_SKILL_TOOL_NAMES
from core.world_context_writer import (
    MAX_WORLD_CONTEXT_TOKENS,
    STANDALONE_SPATIAL_GUIDANCE,
    build_world_live_context,
    estimate_context_tokens,
)
from core.world_models import PlaceNode
from unittest.mock import patch

import main as plugin_main
from main import MapCompanionPlugin


def _make_service(tmp_path: Path, config: dict[str, Any] | None = None) -> MapCompanionService:
    cfg = {
        "default_preset": "modern_apartment",
        "enable_online_routing": False,
        "enable_companion_bridge": True,
        **(config or {}),
    }
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "data",
        config=cfg,
        offline_weather_only=True,
    )


# ---------------------------------------------------------------------------
# 1. Live Log Regression Fixes (#1 aiohttp eviction, #2 worker loop notify, #3 device sync offload)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_aiohttp_eviction_identity_guard_cooldown_grace_close_and_log() -> None:
    http_transport._AIOHTTP_POOL.clear()
    http_transport._LAST_EVICT_AT.clear()
    http_transport._CLIENT_ERROR_STREAKS.clear()
    http_transport._INFLIGHT_COUNTS.clear()

    class _DummySession:
        def __init__(self, label: str) -> None:
            self.label = label
            self.closed = False
            self.close_calls = 0

        async def close(self) -> None:
            self.close_calls += 1
            self.closed = True

    key = (id(asyncio.get_running_loop()), "http://proxy.test:8080")
    sess_a = _DummySession("a")
    sess_b = _DummySession("b")
    http_transport._AIOHTTP_POOL[key] = sess_b  # Already replaced by sibling

    # Stale caller holding sess_a must NOT evict sess_b!
    await http_transport._record_pool_error(
        "aiohttp",
        key,
        force_evict=True,
        client_obj=sess_a,
        host="tile.example.org",
        exc=ConnectionResetError("WinError 10054"),
    )
    assert http_transport._AIOHTTP_POOL.get(key) is sess_b
    assert sess_b.closed is False

    # Active sibling in-flight triggers grace close instead of abrupt immediate close
    http_transport._INFLIGHT_COUNTS[id(sess_b)] = 1
    with patch.object(http_transport.diagnostics, "logger") as sink:
        await http_transport._record_pool_error(
            "aiohttp",
            key,
            force_evict=True,
            client_obj=sess_b,
            host="tile.example.org",
            exc=ConnectionResetError("WinError 10054"),
        )
    assert key not in http_transport._AIOHTTP_POOL
    assert sess_b.closed is False  # Still in grace window while sibling finishes
    sink.warning.assert_called_once()
    message, *args = sink.warning.call_args.args
    rendered = message % tuple(args)
    assert "tile.example.org" in rendered and "ConnectionResetError" in rendered
    assert key[1] not in rendered

    # Cooldown suppresses immediate repeat eviction cascade on newly created session
    sess_c = _DummySession("c")
    http_transport._AIOHTTP_POOL[key] = sess_c
    for _ in range(6):
        await http_transport._record_pool_error(
            "aiohttp",
            key,
            force_evict=False,
            client_obj=sess_c,
            host="tile.example.org",
            exc=ConnectionResetError("WinError 10054"),
        )
    assert http_transport._AIOHTTP_POOL.get(key) is sess_c

    # Release sibling in-flight counter so grace close finishes promptly
    http_transport._INFLIGHT_COUNTS.pop(id(sess_b), None)
    for _ in range(25):
        if sess_b.closed:
            break
        await asyncio.sleep(0.02)
    assert sess_b.closed is True
    http_transport._AIOHTTP_POOL.clear()
    http_transport._LAST_EVICT_AT.clear()
    http_transport._CLIENT_ERROR_STREAKS.clear()
    http_transport._INFLIGHT_COUNTS.clear()


@pytest.mark.asyncio
async def test_schedule_host_presence_notify_from_worker_thread_and_no_loop_leak(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    delivered: list[dict[str, Any]] = []
    done_ev = threading.Event()

    async def _async_notify(**payload: Any) -> None:
        delivered.append(dict(payload))
        done_ev.set()

    svc.attach_hooks(presence_notify_fn=_async_notify)
    svc.set_main_event_loop(asyncio.get_running_loop())

    # Invoke from a worker thread with NO running asyncio loop
    t = threading.Thread(target=lambda: svc._schedule_host_presence_notify(kind="arrival", place="cafe"))
    t.start()
    t.join(timeout=2.0)

    # Yield event loop so run_coroutine_threadsafe task completes
    for _ in range(20):
        if done_ev.is_set():
            break
        await asyncio.sleep(0.01)
    assert delivered and delivered[0]["place"] == "cafe"

    # Without any usable loop, coroutine is closed cleanly (ZERO RuntimeWarning)
    svc.set_main_event_loop(None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        t2 = threading.Thread(target=lambda: svc._schedule_host_presence_notify(kind="no_loop"))
        t2.start()
        t2.join(timeout=2.0)
    unawaited = [w for w in caught if "was never awaited" in str(w.message)]
    assert not unawaited
    svc.close()


def test_user_device_context_callback_offloads_and_debounces_sqlite_writes(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    persist_calls: list[tuple[float, float]] = []
    orig_persist = svc._persist_last_known_user_location

    def _slow_persist(loc: Any, *args: Any, **kwargs: Any) -> bool:
        time.sleep(0.12)
        res = orig_persist(loc, *args, **kwargs)
        if res:
            persist_calls.append((time.monotonic(), float((loc or {}).get("lat", 0.0)) if isinstance(loc, dict) else 0.0))
        return res

    svc._persist_last_known_user_location = _slow_persist  # type: ignore[method-assign]
    bridge = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)

    t0 = time.monotonic()
    res = bridge.on_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.2304,
                "lng": 121.4737,
                "city": "上海",
                "accuracy_m": 15.0,
            },
            "device": {"available": True, "timezone": "Asia/Shanghai"},
            "activity": {"available": True, "motion_state": "stationary"},
        }
    )
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert res.get("accepted") is True or res.get("ok") is True
    assert elapsed_ms < 80.0, f"on_user_device_context blocked synchronously for {elapsed_ms:.1f}ms"

    # Wait briefly if background daemon thread picked up the immediate first persist, then flush
    svc.flush_pending_device_io()
    for _ in range(25):
        if len(persist_calls) >= 1:
            break
        time.sleep(0.02)
    assert len(persist_calls) == 1

    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.23045,  # ~5.5m jitter
                "lng": 121.47372,
                "city": "上海",
                "accuracy_m": 15.0,
            },
            "device": {"available": True, "timezone": "Asia/Shanghai"},
            "activity": {"available": True, "motion_state": "stationary"},
        },
        defer_io=True,
    )
    svc.flush_pending_device_io()
    time.sleep(0.05)
    assert len(persist_calls) == 1
    svc.close()


# ---------------------------------------------------------------------------
# 2. Anti-Drift Trail Filter, HUD Badge Gate, Live Timezone, Multi-Role Mood
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_anti_drift_trail_filter_hampel_wgs84_hud_tz_and_multi_role_mood(tmp_path: Path) -> None:
    svc = _make_service(tmp_path, config={"user_home_timezone": "Asia/Shanghai", "user_home_city": "上海"})
    base_ts = time.time() - 900.0

    # 1. Stationary points & poor accuracy (>60m) must NOT pollute trail even with dt > 120s
    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.2304,
                "lng": 121.4737,
                "accuracy_m": 12.0,
                "city": "苏黎世",
            },
            "device": {"available": True, "timezone": "Europe/Zurich"},
            "activity": {"available": True, "motion_state": "stationary", "speed_mps": 4.8},
            "observed_at": base_ts,
        }
    )
    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.2305,  # ~11m stationary jitter, dt=300s (previously leaked via `and` bug!)
                "lng": 121.4738,
                "accuracy_m": 12.0,
                "city": "苏黎世",
            },
            "device": {"available": True, "timezone": "Europe/Zurich"},
            "activity": {"available": True, "motion_state": "stationary", "speed_mps": 5.2},
            "observed_at": base_ts + 300.0,
        }
    )
    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.2330,
                "lng": 121.4760,
                "accuracy_m": 85.0,  # Exceeds 60m cap -> rejected
                "city": "苏黎世",
            },
            "device": {"available": True, "timezone": "Europe/Zurich"},
            "activity": {"available": True, "motion_state": "walking"},
            "observed_at": base_ts + 360.0,
        }
    )
    trail_initial = svc._scoped_device_state().user_travel_trail
    assert len(trail_initial) <= 1

    # Verify HUD badge suppresses cycling pill while stationary despite high raw speed_mps
    hud = svc._build_user_hud_badges(
        {"available": True, "lat": 31.2305, "lng": 121.4738, "speed_mps": 5.5},
        {"available": True, "motion_state": "stationary", "speed_mps": 5.5},
        {"available": False},
        {"available": True, "timezone": "Europe/Zurich"},
    )
    assert not any("骑行" in str(b.get("label") or "") for b in hud)

    # Verify live phone timezone propagated into user_home & snapshot
    user_home = svc._scope_user_home_dict()
    assert user_home["timezone"] == "Europe/Zurich"
    state = await svc.get_state(scope="private")
    assert state["user_home"]["timezone"] == "Europe/Zurich"

    # 2. Genuine walking movement + single GPS jump spike (Hampel/speed guard rejects spike)
    for i in range(1, 5):
        svc.update_user_device_context(
            {
                "available": True,
                "location": {
                    "available": True,
                    "lat": 31.2304 + i * 0.0005,  # ~55m steps
                    "lng": 121.4737 + i * 0.0002,
                    "accuracy_m": 10.0,
                    "coord_system": "wgs84",
                },
                "activity": {"available": True, "motion_state": "walking"},
                "observed_at": base_ts + 400.0 + i * 35.0,
            }
        )
    before_spike = len(svc._scoped_device_state().user_travel_trail)
    assert before_spike >= 4

    # Sudden 20km jump in 5 seconds on ground walking -> rejected by speed/Hampel guard
    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 31.4200,
                "lng": 121.6200,
                "accuracy_m": 15.0,
            },
            "activity": {"available": True, "motion_state": "walking"},
            "observed_at": base_ts + 545.0,
        }
    )
    assert len(svc._scoped_device_state().user_travel_trail) == before_spike

    # Genuine flight (>15km + motion_state=flying) IS preserved!
    svc.update_user_device_context(
        {
            "available": True,
            "location": {
                "available": True,
                "lat": 39.9042,
                "lng": 116.4074,
                "accuracy_m": 30.0,
            },
            "activity": {"available": True, "motion_state": "flying"},
            "travel": {"current_phase": "in_flight"},
            "observed_at": base_ts + 900.0,
        }
    )
    assert len(svc._scoped_device_state().user_travel_trail) == before_spike + 1

    # 3. Multi-role mood isolation: _resolve_live_mood passes role_id
    seen_roles: list[str] = []

    def _mood_fn(role_id: str | None = None) -> dict[str, Any]:
        seen_roles.append(str(role_id or ""))
        return {"mood": "warm" if role_id == "role_a" else "melancholy", "label": "温暖"}

    svc.attach_hooks(live_mood_fn=_mood_fn)
    m_a = svc._resolve_live_mood("role_a")
    m_b = svc._resolve_live_mood("role_b")
    assert seen_roles == ["role_a", "role_b"]
    assert m_a and m_a["mood"] == "warm"
    assert m_b and m_b["mood"] == "melancholy"
    svc.close()


# ---------------------------------------------------------------------------
# 3. 3-Tier Rendering, Pure-Text Mode, REST Endpoint & QQ /地图 Commands
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_tier_resolution_text_summary_boot_savings_and_chat_commands(tmp_path: Path) -> None:
    # 1. Hardware-based tier resolution
    hw_full = detect_hardware_profile(
        client_hardware={"webgl2_supported": True, "gpu_renderer": "NVIDIA RTX 4070", "device_memory_gb": 16, "hardware_concurrency": 12}
    )
    hw_flat = detect_hardware_profile(
        client_hardware={"webgl2_supported": True, "gpu_renderer": "Google SwiftShader", "device_memory_gb": 4, "hardware_concurrency": 4}
    )
    hw_text = detect_hardware_profile(
        client_hardware={"webgl2_supported": False, "webgl1_supported": False, "save_data": True}
    )
    assert resolve_render_tier("auto", hw_full) == "full"
    assert resolve_render_tier("auto", hw_flat) == "flat"
    assert resolve_render_tier("auto", hw_text) == "text"
    assert resolve_render_tier("auto", hw_full, lite_performance_mode=True) == "flat"

    plan = resolve_performance_plan({"render_tier": "text"}, hardware=hw_full)
    assert plan.render_tier == "text"
    assert plan.resolved_render_tier == "text"

    # 2. Pure-text tool narrowing & text summary REST endpoint + privacy stripping
    svc = _make_service(tmp_path, config={"render_tier": "text", "user_home_city": "上海"})
    disabled = set(svc.get_disabled_llm_tools())
    enabled = set(MAP_SKILL_TOOL_NAMES) - disabled
    assert enabled == set(CHAT_FIRST_SKILL_TOOL_NAMES)

    priv_summary = await svc.build_text_summary(scope="private")
    grp_summary = await svc.build_text_summary(scope="group")
    assert priv_summary["scope"] == "private"
    assert "陪伴地图" in priv_summary["text_card"]
    assert grp_summary["distance_arc"] is None
    assert grp_summary["co_present"] is False
    assert grp_summary["past_visit_hint"] == ""
    assert grp_summary["recent_album"] == []

    server = MapWebServer(svc, host="127.0.0.1", port=0)
    async with TestClient(TestServer(server.app)) as client:
        r_priv = await client.get("/api/companion/text-summary?scope=private")
        assert r_priv.status == 200
        d_priv = (await r_priv.json())["data"]
        assert d_priv["render_tier"] == "text"
        assert d_priv["text_card"]

        r_grp = await client.get("/api/companion/text-summary?scope=group")
        assert r_grp.status == 200
        d_grp = (await r_grp.json())["data"]
        assert d_grp["distance_arc"] is None
        assert d_grp["co_present"] is False

    # 3. QQ-only text tier boot savings: skips web_server.start(), slow 45s tick, narrowed tools
    plugin = MapCompanionPlugin(context=None, config={"render_tier": "text", "enable_standalone_server": True})
    plugin.service.close()
    plugin.service = _make_service(tmp_path / "p_text", config={"render_tier": "text", "enable_standalone_server": True})
    plugin.companion_bridge.service = plugin.service
    plugin.memory_bridge.service = plugin.service
    web_started = {"called": False}
    tick_intervals: list[float] = []

    async def _fake_web_start() -> None:
        web_started["called"] = True

    async def _fake_bg_start(interval_seconds: float = 5.0) -> None:
        tick_intervals.append(interval_seconds)

    plugin.web_server.start = _fake_web_start  # type: ignore[method-assign]
    plugin.service.start_background_loop = _fake_bg_start  # type: ignore[method-assign]
    await plugin.initialize()
    assert web_started["called"] is False
    assert tick_intervals == [45.0]

    # 4. Upgraded /地图 chat-first subcommands
    ev_main = SimpleNamespace(message_str="/地图", is_private_chat=lambda: True, is_admin=lambda: True)
    ev_itin = SimpleNamespace(message_str="/地图 行程", is_private_chat=lambda: True, is_admin=lambda: True)
    ev_room = SimpleNamespace(message_str="/地图 房间", is_private_chat=lambda: True, is_admin=lambda: True)
    ev_foot = SimpleNamespace(message_str="/地图 足迹", is_private_chat=lambda: True, is_admin=lambda: True)
    assert "陪伴地图" in await plugin._handle_map_command(ev_main)
    assert "陪伴行程" in await plugin._handle_map_command(ev_itin)
    assert "房间动态" in await plugin._handle_map_command(ev_room)
    assert "旅行足迹" in await plugin._handle_map_command(ev_foot)

    places = plugin.service.storage.list_places(plugin.service.resolve_active_context()[1].world_id)
    dest = next((p for p in places if p.place_id != plugin.service.resolve_active_context()[3].place_id), None)
    if dest is not None:
        ev_go = SimpleNamespace(message_str=f"/地图 出发 {dest.name}", is_private_chat=lambda: True, is_admin=lambda: True)
        go_reply = await plugin._handle_map_command(ev_go)
        assert dest.name in go_reply

    await plugin.terminate()
    svc.close()


# ---------------------------------------------------------------------------
# 4. Ecosystem Fusion: Zero-Config Models, Cottage Theme, Sleep/Calendar, KV-Cache, Hook 6 Memory
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ecosystem_zero_config_models_theme_sleep_calendar_kv_cache_and_hook6_memory(tmp_path: Path) -> None:
    svc = _make_service(tmp_path, config={"ui_theme": "auto_follow_cottage", "companion_dashboard_url": "https://dash.example.com"})
    host_snapshot = {
        "is_sleeping": True,
        "sleep_state": "sleeping",
        "ui_theme": "walnut",
        "today_calendar_items": [{"title": "下午茶约会", "start_time": "15:00"}],
    }
    svc.attach_hooks(companion_snapshot_fn=lambda: dict(host_snapshot))

    # 1. Cottage ui_theme inheritance & companion_dashboard_url in public config
    pub = svc._public_config()
    assert pub["ui_theme"] == "walnut"
    assert pub["companion_dashboard_url"] == "https://dash.example.com"

    # 2. Hard Sleep Lock in poll even with manual override + calendar suppresses competing auto-itinerary
    rid, world, presence, _ = svc.resolve_active_context()
    svc.living_routine.mark_manual_override(rid)
    routine_res = await svc.sync_living_routine(role_id=rid, force=True)
    assert routine_res.get("checked") is True
    assert routine_res.get("moved") is True
    assert routine_res.get("status") == "sleeping"
    _, _, post_sleep_presence, _ = svc.resolve_active_context(role_id=rid)
    assert post_sleep_presence.activity == "安静睡眠中"

    # Switch snapshot to awake with active host calendar -> competing autonomous itinerary skipped
    host_snapshot["is_sleeping"] = False
    host_snapshot["sleep_state"] = "awake"
    svc.living_routine._manual_override_until.pop(rid, None)
    svc.apply_sleep_state_change({"role_id": rid, "state": "awake", "is_sleeping": False})
    itin_res = await svc.plan_autonomous_itinerary(role_id=rid, force=False)
    assert itin_res["planned"] is False
    assert itin_res["reason"] == "companion_agenda_authoritative"

    # 3. Zero-config task_model_route inheritance (main LLM, Vision LLM, Art Review Gate)
    called_pids: list[str] = []

    class _FakeProv:
        def __init__(self, pid: str) -> None:
            self.pid = pid
            self.provider_config = {"id": pid, "modalities": ["image"]}

        async def text_chat(self, **kwargs: Any) -> Any:
            called_pids.append(self.pid)
            return SimpleNamespace(completion_text='{"passed": true, "score": 95, "issues": [], "suggested_fix": ""}')

    fake_ctx = SimpleNamespace(get_provider_by_id=lambda pid: _FakeProv(pid))
    plugin = MapCompanionPlugin(context=fake_ctx, config={"llm_provider_world_gen": "", "vision_provider_map_analyze": ""})
    plugin.service.close()
    plugin.service = _make_service(tmp_path / "p_models")
    plugin.companion_bridge.service = plugin.service
    plugin.memory_bridge.service = plugin.service
    plugin.companion_bridge.get_task_model_route = lambda kind="": {  # type: ignore[method-assign]
        "life.planning": {"connected": True, "provider": "host_planner_llm", "fallback": ""},
        "screen.interpretation": {"connected": True, "provider": "host_vision_vlm", "fallback": ""},
        "image.review": {"connected": True, "provider": "host_review_vlm", "fallback": ""},
    }.get(kind, {"connected": True, "provider": "", "fallback": ""})

    await plugin._invoke_astrbot_llm("sys", "usr")
    await plugin._invoke_astrbot_vision_llm("sys", "usr", ["data:image/jpeg;base64,AAAA"])
    assert "host_planner_llm" in called_pids
    assert "host_vision_vlm" in called_pids

    gate = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True, "vision_provider_map_analyze": ""},
        astrbot_context_getter=lambda: fake_ctx,
        task_model_route_getter=plugin.companion_bridge.get_task_model_route,
    )
    sample = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(sample, format="PNG")
    review_res = await gate.review_image(
        sample.getvalue(),
        target="scene",
        context_meta={"place_name": "海滨咖啡馆"},
    )
    assert review_res.passed is True
    assert review_res.provider_id == "host_review_vlm"
    assert "host_review_vlm" in called_pids

    # 4. Standalone KV-cache hoisting: static guidance in system_prompt, dynamic JSON as AstrBot TextPart
    try:
        from astrbot.core.agent.message import TextPart as _TextPart
        _text_part_patch = None
    except ImportError:
        class _TextPart:  # type: ignore[no-redef]
            def __init__(self, text: str = "") -> None:
                self.text = text
                self.is_temp = False

            def mark_as_temp(self):
                self.is_temp = True
                return self

        _text_part_patch = patch.object(plugin_main, "AstrBotTextPart", _TextPart)

    req = SimpleNamespace(system_prompt="You are a warm companion.", extra_user_content_parts=[])
    ev_priv = SimpleNamespace(is_private_chat=lambda: True)
    if _text_part_patch is not None:
        _text_part_patch.start()
    try:
        await plugin.on_llm_request_ambient_world(ev_priv, req)
        assert STANDALONE_SPATIAL_GUIDANCE in req.system_prompt
        assert "<map_world_live_context>" not in req.system_prompt
        assert len(req.extra_user_content_parts) == 1
        assert isinstance(req.extra_user_content_parts[0], _TextPart)
        assert "<map_world_live_context>" in req.extra_user_content_parts[0].text

        # Calling again on the same request is idempotent (no duplicate injection)
        await plugin.on_llm_request_ambient_world(ev_priv, req)
        assert len(req.extra_user_content_parts) == 1
    finally:
        if _text_part_patch is not None:
            _text_part_patch.stop()

    # Pure-text context stays <= 135 tokens and strips private fields in group
    rid2, w2, pres2, p2 = plugin.service.resolve_active_context()
    snap_priv = plugin.service._build_snapshot_sync(world=w2, presence=pres2, place=p2, scope_kind="private")
    snap_grp = plugin.service._build_snapshot_sync(world=w2, presence=pres2, place=p2, scope_kind="group")
    ctx_priv = build_world_live_context(
        snap=snap_priv, place=p2, local_time_label="14:00 (CST)", scope_kind="private", past_visit="上次下雨一起喝了拿铁"
    )
    ctx_grp = build_world_live_context(
        snap=snap_grp, place=p2, local_time_label="14:00 (CST)", scope_kind="group", past_visit="上次下雨一起喝了拿铁"
    )
    assert estimate_context_tokens(ctx_priv) <= MAX_WORLD_CONTEXT_TOKENS
    assert ctx_priv.get("past_visit") == "上次下雨一起喝了拿铁"
    assert "past_visit" not in ctx_grp
    assert "co_present" not in ctx_grp
    assert "distance_km" not in ctx_grp
    assert "user_weather" not in ctx_grp

    # 5. Hook 6 Memory Fusion: record_capsule pure metadata (ZERO tags!), edit/delete sync, async query bridge
    recorded: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    deleted: list[dict[str, Any]] = []

    class _FakeMemoryHost:
        def record_capsule(
            self,
            *,
            role_id: str = "",
            user_id: str = "",
            title: str = "",
            content: str = "",
            capsule_kind: str = "",
            visibility: str = "",
            metadata: dict[str, Any] | None = None,
            source_plugin: str = "",
            idempotency_key: str = "",
        ) -> dict[str, Any]:
            recorded.append(
                {
                    "role_id": role_id,
                    "user_id": user_id,
                    "title": title,
                    "content": content,
                    "capsule_kind": capsule_kind,
                    "metadata": metadata,
                    "source_plugin": source_plugin,
                    "idempotency_key": idempotency_key,
                }
            )
            return {"ok": True, "memory_id": "cap_1"}

        def update_capsule(self, **kw: Any) -> dict[str, Any]:
            updated.append(dict(kw))
            return {"ok": True}

        def delete_capsule(self, **kw: Any) -> dict[str, Any]:
            deleted.append(dict(kw))
            return {"ok": True}

        async def query_geo_memories(self, **kw: Any) -> list[dict[str, Any]]:
            return [{"title": "海边咖啡馆初遇", "summary": "靠窗位置看海喝拿铁", "content": "靠窗位置看海喝拿铁"}]

    mbridge = MemoryBridge(svc)
    fake_mem_host = _FakeMemoryHost()
    mbridge.get_external_bridge = lambda: fake_mem_host  # type: ignore[method-assign]
    svc.attach_hooks(
        memory_target_fn=private_target(),
        memory_capsule_emitter=mbridge.emit_capsule,
        memory_updater=mbridge.update_capsule_sync,
        memory_deleter=mbridge.delete_capsule_sync,
        memory_querier=mbridge.query_place_memories,
        location_memory_querier=mbridge.query_location_memories,
    )

    add_res = svc.add_memory({"title": "落日咖啡", "content": "窗外有海风", "place_id": p2.place_id})
    assert recorded, "add_memory must unify onto record_capsule"
    for rec in recorded:
        assert "tags" not in rec, "Hook 6 violation: tags must NEVER be passed to record_capsule"
        assert rec.get("idempotency_key", "").startswith("cap_")
        assert isinstance(rec.get("metadata"), dict)
        assert rec["metadata"].get("geo_place_id")

    mem_id = add_res["memory"]["memory_id"]
    del_res = svc.delete_memory(mem_id)
    assert del_res["deleted"] is True
    assert deleted, "delete_memory must propagate deletion to memory bridge"

    # Async host query_geo_memories works seamlessly via async refresh_past_visit_hint_async + sync query_place_memories
    hint = await svc.refresh_past_visit_hint_async(role_id=rid, world_id=world.world_id, place=p2)
    assert hint and len(hint) <= 28
    assert svc.get_cached_past_visit_hint(role_id=rid, world_id=world.world_id, place_id=p2.place_id, scope_kind="private") == hint
    assert svc.get_cached_past_visit_hint(role_id=rid, world_id=world.world_id, place_id=p2.place_id, scope_kind="group") == ""
    sync_hits = mbridge.query_place_memories(role_id=rid, place_id=p2.place_id, world_id=world.world_id, limit=3)
    assert isinstance(sync_hits, list) and len(sync_hits) >= 1

    await plugin.terminate()
    svc.close()
