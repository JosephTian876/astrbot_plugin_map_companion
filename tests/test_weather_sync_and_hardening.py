"""Weather sync, linkage, and security hardening backend regression tests for astrbot_plugin_map_companion.

Covers:
1. Weather Sync root fixes: compound Chinese/bilingual city normalization, seed-coord
   <= 25 km matching when host omits lat/lng, distinct-city rejection (Zurich vs Geneva),
   weather_sync_mode (auto_match / follow_companion / open_meteo_only), GET /api/weather/status,
   POST /api/weather/sync, and Map -> Companion structured weather facts.
2. ExtensionWindow hardening: "companion" alias normalization, current(grant) passing user_id
   in multi-channel windows, decision_infer in _PERMISSIONS.
3. 3D Globe telemetry: CEP v2 _get_cep_globe_telemetry works for page_api.py (without window_id),
   works in group scope (sanitized), and fails closed on unauthorized / spoofed window_id.
4. Honest room_sync: revision=0 => synced=False, confirmed=False; revision>0 => confirmed=True.
5. Cross-city story arc guard, :standalone: orphan adoption/retirement, local-day rotation.
6. KV-Cache protection: put_external_state emits ZERO minute-level HH:MM timestamps.
7. Event-loop offload: role.state_changed(kind="mood" / action="state.maintain") offloaded via thread.
8. Server-side scope="group" fail-closed HTTP 403 across all sensitive/mutating routes + test_proxy.
9. Idempotent reconcile_aliased_role_footprints SQLite migration.
10. Hygiene & Independence: zero sys.modules/controller reflection, zero _NSFW_TAG_RE, zero logging import.
"""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import re
import tempfile
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
import pytest

from bridges.companion_bridge import CompanionBridge
from bridges import extension_window as ext_win_mod
from bridges.extension_window import ExtensionWindow
from bridges.scene_art import common as scene_common
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.world_models import PlaceNode
from core.story_arc_engine import render_story_arc_line, sync_story_arc_for_time
from core import weather_service as ws


REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Weather Sync Root Fixes
# ---------------------------------------------------------------------------

def test_weather_compound_chinese_cities_seed_coords_and_modes():
    now = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)
    # Compound province+city+district strings match canonical city cleanly
    for host_city, map_city, lat, lng in [
        ("浙江省杭州市西湖区", "杭州", 30.2741, 120.1551),
        ("北京市朝阳区", "北京", 39.9042, 116.4074),
        ("上海市浦东新区", "Shanghai", 31.2304, 121.4737),
        ("中国·上海", "上海市", 31.2304, 121.4737),
        ("上海 浦东", "上海", 31.2304, 121.4737),
        ("江苏省苏州市姑苏区", "苏州", 31.2989, 120.5853),
    ]:
        info = ws.weather_info_from_host_snapshot(
            {
                "location_name": host_city,
                "temperature_c": 11.5,
                "weather_code": 3,
                "condition": "多云",
                "observed_at": now.isoformat(),
                "provider": "amap",
            },
            place_city=map_city,
            place_lat=lat,
            place_lng=lng,
            now_utc=now,
        )
        assert info is not None, f"Failed to match host_city={host_city!r} with map_city={map_city!r}"
        assert info.source == "host:amap"
        assert info.temperature_c == pytest.approx(11.5)

    # Distinct cities (Zurich vs Geneva, ~224 km apart) MUST still be rejected in auto_match!
    rejected = ws.weather_info_from_host_snapshot(
        {
            "location_name": "Geneva",
            "temperature_c": 6.0,
            "weather_code": 61,
            "condition": "小雨",
            "observed_at": now.isoformat(),
        },
        place_city="Zurich",
        place_lat=47.3769,
        place_lng=8.5417,
        now_utc=now,
    )
    assert rejected is None

    # follow_companion mode explicitly trusts companion weather even across different cities
    followed = ws.weather_info_from_host_snapshot(
        {
            "location_name": "杭州",
            "temperature_c": 9.0,
            "weather_code": 61,
            "condition": "小雨",
            "observed_at": now.isoformat(),
            "provider": "qweather",
        },
        place_city="东京",
        place_lat=35.6762,
        place_lng=139.6503,
        now_utc=now,
        sync_mode="follow_companion",
    )
    assert followed is not None
    assert followed.condition == "小雨"
    assert followed.temperature_c == pytest.approx(9.0)
    assert followed.source == "host:qweather"

    # open_meteo_only skips host snapshot completely
    skipped = ws.weather_info_from_host_snapshot(
        {
            "location_name": "上海",
            "temperature_c": 12.0,
            "weather_code": 0,
            "condition": "晴",
            "observed_at": now.isoformat(),
        },
        place_city="上海",
        now_utc=now,
        sync_mode="open_meteo_only",
    )
    assert skipped is None

    # Diagnostics explain city_mismatch clearly
    diag = ws.diagnose_host_weather_match(
        {
            "location_name": "杭州市西湖区",
            "temperature_c": 10.0,
            "weather_code": 61,
            "condition": "小雨",
            "observed_at": now.isoformat(),
        },
        place_city="东京",
        place_lat=35.6762,
        place_lng=139.6503,
        now_utc=now,
        sync_mode="auto_match",
    )
    assert diag["matched"] is False
    assert diag["code"] == "city_mismatch"
    assert "杭州" in diag["reason_zh"]


@pytest.mark.asyncio
async def test_weather_http_status_and_sync_endpoints():
    now_iso = datetime.now(timezone.utc).isoformat()
    host_weather = {
        "location_name": "浙江省杭州市西湖区",
        "temperature_c": 14.2,
        "weather_code": 2,
        "condition": "多云",
        "observed_at": now_iso,
        "source": "qweather",
    }
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"weather_sync_mode": "auto_match"})
        try:
            svc.attach_hooks(
                companion_connected_fn=lambda: True,
                companion_snapshot_fn=lambda role_id="": {
                    "connected": True,
                    "weather": {**dict(host_weather), "provider": "qweather"},
                },
            )
            server = MapWebServer(svc)
            async with TestClient(TestServer(server.app)) as client:
                # 1. GET /api/weather/status returns actionable diagnostics
                r_stat = await client.get("/api/weather/status")
                assert r_stat.status == 200
                env_stat = await r_stat.json()
                assert env_stat["status"] == "ok"
                body_stat = env_stat["data"]
                assert body_stat["ok"] is True
                assert "weather_diagnostics" in body_stat

                # 2. POST /api/weather/sync with mode=follow_companion syncs host weather immediately!
                r_sync = await client.post("/api/weather/sync", json={"mode": "follow_companion"})
                assert r_sync.status == 200
                env_sync = await r_sync.json()
                assert env_sync["status"] == "ok"
                body_sync = env_sync["data"]
                assert body_sync["ok"] is True
                assert body_sync["weather_diagnostics"]["match_status"] == "synced_from_companion"
                assert body_sync["weather_diagnostics"]["mode"] == "follow_companion"
                assert body_sync["scene_snapshot"]["weather"]["temperature_c"] == pytest.approx(14.2)
                assert body_sync["config"]["weather_sync_mode"] == "follow_companion"

                # 3. Group scope MUST fail-closed HTTP 403 on POST /api/weather/sync
                r_grp = await client.post("/api/weather/sync?scope=group", json={"mode": "follow_companion"})
                assert r_grp.status == 403
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 2. ExtensionWindow ("companion" alias, multi-channel user_id, decision_infer)
# ---------------------------------------------------------------------------

def test_extension_window_companion_alias_multichannel_and_decision_infer():
    assert ext_win_mod._PERMISSIONS["decision_infer"] == "decision.infer"
    assert ext_win_mod._PERMISSIONS["lookup_vision_caption"] == "media.vision.read"
    assert ext_win_mod._PERMISSIONS["publish_vision_caption"] == "media.vision.write"

    class _MultiChannelHostApi:
        def __init__(self) -> None:
            self.seen_calls: list[dict[str, Any]] = []
            self.targets = [
                {
                    "role_id": "role_alpha",
                    "window_id": "win_qq",
                    "account_id": "qq_1001",
                    "user_id": "qq_1001",
                    "authorization_version": "3",
                    "platform": "aiocqhttp",
                    "session_id": "sess_qq_1",
                    "owner_bot_id": "bot_1",
                    "persona_id": "persona_alpha",
                    "capabilities": ["role_context.read", "external_state.write", "room_state.sync", "decision.infer"],
                },
                {
                    "role_id": "role_alpha",
                    "window_id": "win_android",
                    "account_id": "android_2002",
                    "user_id": "android_2002",
                    "authorization_version": "3",
                    "platform": "android",
                    "session_id": "sess_and_2",
                    "owner_bot_id": "bot_1",
                    "persona_id": "persona_alpha",
                    "capabilities": ["role_context.read", "external_state.write", "room_state.sync", "decision.infer"],
                },
            ]

        def capabilities(self) -> dict[str, Any]:
            return {
                "cep_v2_primitives": ["register_extension", "get_extension_target", "decision_infer"],
                "extension_data_capabilities": ["role_context.read", "external_state.write", "room_state.sync", "decision.infer"],
            }

        def register_extension(self, extension_id: str, **_kw: Any) -> str:
            return "tok_secret"

        def get_extension_target(
            self,
            extension_id: str = "",
            extension_token: str = "",
            *,
            role_id: str = "",
            user_id: str = "",
            **_kw: Any,
        ):
            matched = [t for t in self.targets if (not user_id or t["user_id"] == user_id)]
            if len(matched) == 1:
                return {"ok": True, **matched[0]}
            return {"ok": False, "reason": "ambiguous_target"}

        def decision_infer(self, extension_id: str, extension_token: str, request: dict[str, Any], **kwargs: Any):
            self.seen_calls.append({"request": request, **kwargs})
            return {"ok": True, "parsed_json": {"q": True}}

    host = _MultiChannelHostApi()
    win = ExtensionWindow(
        host,
        plugin=SimpleNamespace(),
        primary_role="role_alpha",
        active=lambda: True,
    )
    # "companion" alias resolves cleanly when user_id disambiguates multi-channel window
    grant_qq = win.target(role_id="companion", user_id="qq_1001")
    assert grant_qq["ok"] is True
    assert grant_qq["window_id"] == "win_qq"
    assert grant_qq["role_id"] == "role_alpha"
    # current(grant) MUST pass user_id so multi-channel does NOT falsely fail with ambiguous_target!
    assert win.current(grant_qq) is True

    # decision_infer calls through cleanly via ExtensionWindow
    res = win.decision_infer(role_id="companion", user_id="qq_1001", request={"questions": {"q": {}}})
    assert res["ok"] is True
    assert host.seen_calls and host.seen_calls[0]["window_id"] == "win_qq"


# ---------------------------------------------------------------------------
# 3. 3D Globe Telemetry (_guard_listener) + Honest room_sync + KV-Cache
# ---------------------------------------------------------------------------

def test_globe_telemetry_honest_room_sync_and_kv_cache_safe_external_state():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            recorded_external: list[dict[str, Any]] = []

            class _HostCepV2Api:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": [
                            "register_extension",
                            "get_extension_target",
                            "put_external_state",
                            "sync_room_state",
                        ],
                        "extension_data_capabilities": [
                            "role_identity.read",
                            "role_context.read",
                            "external_state.write",
                            "room_state.sync",
                        ],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_1"

                def get_extension_target(self, extension_id: str = "", extension_token: str = "", **_kw: Any):
                    return {
                        "ok": True,
                        "role_id": "companion",
                        "window_id": "w_private_1",
                        "account_id": "u_owner",
                        "user_id": "u_owner",
                        "authorization_version": "7",
                        "platform": "aiocqhttp",
                        "session_id": "sess_owner_1",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_companion",
                        "capabilities": [
                            "role_identity.read",
                            "role_context.read",
                            "external_state.write",
                            "room_state.sync",
                        ],
                    }

                def put_external_state(self, *args: Any, **kwargs: Any):
                    recorded_external.append({"args": args, **dict(kwargs)})
                    return {"ok": True, "token": "lease_1", "window_id": "w_private_1", "role_id": "companion"}

                def sync_room_state(self, action: str = "get", patch: Any = None, **kwargs: Any):
                    act = str(action or kwargs.get("action") or "get").lower()
                    if act in ("get", "read"):
                        return {
                            "ok": True,
                            "state": {"role_id": "companion", "revision": 0, "house_style": "default"},
                        }
                    next_style = str((patch or {}).get("house_style") or "cabin")
                    next_rev = int((patch or {}).get("expected_revision") or 0) + 1
                    return {
                        "ok": True,
                        "state": {"role_id": "companion", "revision": next_rev, "house_style": next_style},
                    }

            host_api = _HostCepV2Api()
            win = ExtensionWindow(
                host_api,
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._cep_mode = True

            # (a) 3D Globe Telemetry via real _guard_listener: page_api.py calls with ONLY role_id/scope (no window_id!)
            guarded_globe = bridge._guard_listener(win, bridge._get_cep_globe_telemetry, "external_state.write")
            tel_priv = guarded_globe({"role_id": "companion", "scope": "private"})
            assert isinstance(tel_priv, dict) and tel_priv.get("provider_id") == "astrbot_plugin_map_companion"
            assert isinstance(tel_priv.get("primary"), dict) and tel_priv["primary"].get("label")

            # Group scope also works (sanitized)
            tel_grp = guarded_globe({"role_id": "companion", "scope": "group"})
            assert isinstance(tel_grp, dict) and isinstance(tel_grp.get("primary"), dict) and tel_grp["primary"].get("label")

            # Spoofed window_id MUST fail closed!
            tel_spoof = guarded_globe(
                {"role_id": "companion", "scope": "private", "window_id": "w_attacker"}
            )
            assert tel_spoof is None

            # (b) Honest room_sync: revision=0 NEVER sets confirmed=True / synced=True
            st0 = bridge.get_room_sync_status("companion")
            assert st0["confirmed"] is False
            assert st0["synced"] is False
            assert st0["confirmed_revision"] == 0

            # Pulling rev=0 stays unconfirmed
            bridge.pull_room_sync(role_id="companion")
            st_after_zero = bridge.get_room_sync_status("companion")
            assert st_after_zero["confirmed"] is False
            assert st_after_zero["confirmed_revision"] == 0

            # Receiving real revision > 0 confirms sync honestly!
            sync_res = bridge.sync_cottage_house_style(house_style="cabin", role_id="companion")
            assert sync_res["synced"] is True
            st_confirmed = bridge.get_room_sync_status("companion")
            assert st_confirmed["confirmed"] is True
            assert st_confirmed["synced"] is True
            assert st_confirmed["confirmed_revision"] == 1
            assert st_confirmed["house_style"] == "cabin"

            # (c) KV-Cache protection: put_external_state NEVER injects HH:MM clock strings
            res_ext = bridge.sync_cep_v2_external_state(role_id="companion")
            assert res_ext is not None and res_ext.get("ok") is True
            assert recorded_external
            sent = recorded_external[-1]
            payload_doc = next((a for a in sent.get("args", ()) if isinstance(a, dict)), sent)
            summary_str = str(payload_doc.get("summary") or "")
            facts = payload_doc.get("facts") or {}
            assert re.search(r"\b\d{1,2}:\d{2}\b", summary_str) is None, f"HH:MM leaked into KV-Cache summary: {summary_str}"
            assert "local_time" not in facts
            assert "light" in facts
            assert "weather_condition" in facts
            assert "temperature_c" in facts
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 4. Cross-City Story Arc Guard + :standalone: Adoption + Local-Day Rotation
# ---------------------------------------------------------------------------

def test_story_arc_cross_city_guard_orphan_adoption_and_local_day_rotation():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"owner_user_ids": ["u_owner_1"]})
        try:
            _, world, _, place = svc.resolve_active_context("companion")
            tokyo_place = PlaceNode(
                place_id="p_ginza",
                world_id=world.world_id,
                name="银座咖啡馆",
                city="东京",
                lat=35.6717,
                lng=139.7650,
            )
            london_place = PlaceNode(
                place_id="p_soho",
                world_id=world.world_id,
                name="苏活区公寓",
                city="伦敦",
                lat=51.5136,
                lng=-0.1365,
            )
            # Cross-city guard: chapter anchored in Tokyo MUST NOT splice onto London!
            tokyo_arc = {
                "world_id": world.world_id,
                "title": "银座的暖光",
                "current_chapter_index": 0,
                "chapters": [
                    {
                        "day": 1,
                        "title": "银座的暖光",
                        "place_city": "东京",
                        "place_id": "p_ginza",
                        "beat_summary": "在银座巷口买了杯手冲",
                    }
                ],
            }
            assert render_story_arc_line(tokyo_arc, place=london_place) == ""
            matched_line = render_story_arc_line(tokyo_arc, place=tokyo_place)
            assert "银座" in matched_line

            # Orphan `:standalone:` adoption & retirement when owner-scoped key is active
            svc.private_owner = lambda role_id="": "owner_bound_1"  # type: ignore[method-assign]
            owner_key = svc._story_arc_setting_key(world.role_id, world.world_id)
            standalone_key = f"story_arc_v2:standalone:{world.role_id}:{world.world_id}"
            assert owner_key != standalone_key
            svc.storage.save_setting(
                standalone_key,
                {
                    "arc_id": "arc_orphan_1",
                    "world_id": world.world_id,
                    "title": "雨后街角",
                    "started_day": "2026-12-29",
                    "current_chapter_index": 0,
                    "chapters": [
                        {
                            "day": 1,
                            "title": "雨后街角",
                            "place_city": place.city or "上海",
                            "place_id": place.place_id,
                            "beat_summary": "巷口咖啡香",
                        }
                    ],
                },
            )
            adopted, _ = svc._ensure_story_arc_sync(
                world,
                [place],
                now_utc=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
                place=place,
                schedule_llm_upgrade=False,
            )
            assert adopted.get("arc_id") == "arc_orphan_1"
            assert svc.storage.get_setting(standalone_key) is None
            assert svc.storage.get_setting(owner_key) is not None

            # Local-day rotation: advancing 5 local days in Asia/Shanghai rotates expired 1-chapter arc
            rotated, changed = sync_story_arc_for_time(
                adopted,
                world=world,
                places=[place],
                now_utc=datetime(2027, 1, 5, 10, 0, tzinfo=timezone.utc),
                tz_name="Asia/Shanghai",
            )
            assert changed is True
            assert rotated.get("arc_id") != "arc_orphan_1"
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 5. Event-Loop Offload for role.state_changed(mood / state.maintain)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_role_state_changed_offloaded_off_event_loop():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            bridge = CompanionBridge(svc)
            bridge._cep_mode = True
            main_tid = threading.get_ident()
            worker_tids: list[int] = []
            orig_sync = bridge._handle_cep_role_state_changed_sync

            def _spy(payload):
                worker_tids.append(threading.get_ident())
                return orig_sync(payload)

            bridge._handle_cep_role_state_changed_sync = _spy  # type: ignore[method-assign]

            task_mood = bridge._on_cep_role_state_changed({"kind": "mood", "mood": "calm", "role_id": "companion"})
            assert asyncio.isfuture(task_mood) or asyncio.iscoroutine(task_mood)
            await task_mood

            task_maint = bridge._on_cep_role_state_changed({"action": "state.maintain", "role_id": "companion"})
            assert asyncio.isfuture(task_maint) or asyncio.iscoroutine(task_maint)
            await task_maint

            assert len(worker_tids) == 2
            assert all(tid != main_tid for tid in worker_tids), "role.state_changed MUST run on worker thread, not event loop"
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 6. Server-Side scope=="group" Fail-Closed 403 Across Sensitive/Mutating Routes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_group_scope_fail_closed_403_across_all_sensitive_routes():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                sensitive_posts = [
                    ("/api/proxy/test", {"proxy_url": "http://127.0.0.1:7890"}),
                    ("/api/worlds/switch", {"world_id": "w_other"}),
                    ("/api/worlds/create", {"name": "hacked"}),
                    ("/api/worlds/build-from-prompt", {"prompt": "hack"}),
                    ("/api/skills/tools/toggle", {"tool_name": "map_travel", "enabled": False}),
                    ("/api/world/apply-template", {"template_id": "modern_apartment"}),
                    ("/api/world/generate-from-persona", {"persona": "hack"}),
                    ("/api/world/anchors/update", {"anchors": []}),
                    ("/api/indoor/cobuild", {"ops": []}),
                    ("/api/performance/tuning", {"render_tier": "text"}),
                    ("/api/offline/packs/download", {"pack_id": "natural_earth"}),
                    ("/api/weather/sync", {"mode": "follow_companion"}),
                ]
                for path, payload in sensitive_posts:
                    resp = await client.post(f"{path}?scope=group", json=payload)
                    assert resp.status == 403, f"Expected HTTP 403 for group scope on {path}, got {resp.status}"
            finally:
                svc.close()


# ---------------------------------------------------------------------------
# 7. Idempotent Aliased Role Footprint SQLite Migration
# ---------------------------------------------------------------------------

def test_idempotent_reconcile_aliased_role_footprints():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            _, world, _, place = svc.resolve_active_context("companion")
            canon_rid = world.role_id
            orphan_rid = "pc_legacy_cat_role"
            # Seed orphaned footprint in place_memories under orphan_rid (which owns NO world)
            with svc.storage.transaction():
                svc.storage._conn.execute(
                    "INSERT INTO place_memories (memory_id, world_id, place_id, role_id, title, content, visibility, created_at) "
                    "VALUES (?, ?, ?, ?, '早年孤立记忆', '午后阳光', 'private', '2026-12-29T06:00:00+00:00')",
                    ("mem_orphan_1", world.world_id, place.place_id, orphan_rid),
                )
            row_before = svc.storage._conn.execute(
                "SELECT role_id FROM place_memories WHERE memory_id=?", ("mem_orphan_1",)
            ).fetchone()
            assert row_before["role_id"] == orphan_rid

            res1 = svc.storage.reconcile_aliased_role_footprints(orphan_rid, canon_rid)
            assert res1["ok"] is True
            assert res1["total"] >= 1
            assert res1["migrated"].get("place_memories") == 1

            row_after = svc.storage._conn.execute(
                "SELECT role_id FROM place_memories WHERE memory_id=?", ("mem_orphan_1",)
            ).fetchone()
            assert row_after["role_id"] == canon_rid

            # Second call is 100% idempotent (0 rows migrated)
            res2 = svc.storage.reconcile_aliased_role_footprints(orphan_rid, canon_rid)
            assert res2["ok"] is True
            assert res2["total"] == 0
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 8. Hygiene & Independence Static Guard
# ---------------------------------------------------------------------------

def test_independence_and_hygiene_guards():
    assert not hasattr(scene_common, "_NSFW_TAG_RE")

    for rel in ("bridges/companion_bridge.py", "bridges/scene_art/providers.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "sys", f"Forbidden `import sys` found in {rel}"
            elif isinstance(node, ast.Attribute):
                assert not (
                    isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr == "modules"
                ), f"Forbidden sys.modules reflection found in {rel}"
                assert node.attr != "_companion_v2_laya_decision_port", f"Forbidden reflection attr in {rel}"
        assert "_companion_v2_laya_decision_port" not in src, f"Forbidden reflection attr found in {rel}"

    # Zero `import logging` across all shipped .py files (must use core.diagnostics.logger)
    for py_file in REPO_ROOT.rglob("*.py"):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        if rel.startswith(("tests/", "scripts/", ".venv/")):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "logging", f"Forbidden `import logging` in {rel}"
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "logging", f"Forbidden `from logging import ...` in {rel}"


# ---------------------------------------------------------------------------
# 9. Globe Telemetry, Scope Hardening & Room Sync Regression Tests
# ---------------------------------------------------------------------------

def test_globe_telemetry_kwargs_and_nested_spoof_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            class _GlobeHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target"],
                        "extension_data_capabilities": ["role_context.read"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_g"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_auth_1",
                        "account_id": "acc_1",
                        "user_id": "acc_1",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_1",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_1",
                        "role_id": "companion",
                        "capabilities": ["role_context.read"],
                    }

            bridge = CompanionBridge(svc)
            bridge._cep_mode = True
            win = ExtensionWindow(
                _GlobeHost(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge._host_api = win
            bridge._explicit_host_api = True

            guarded = bridge._guard_listener(win, bridge._get_cep_globe_telemetry, "role_context.read")

            # 1) Keyword-argument call from private_companion page_api.py MUST NOT raise TypeError!
            res_priv = guarded(scope="private", role_id="companion")
            assert isinstance(res_priv, dict) and res_priv.get("provider_id") == "astrbot_plugin_map_companion"

            # 2) Group scope via kwargs returns sanitized public telemetry (companion_peer stripped)
            res_grp = guarded(scope="group", role_id="companion")
            assert isinstance(res_grp, dict) and res_grp.get("provider_id") == "astrbot_plugin_map_companion"
            assert res_grp.get("companion_peer") is None

            # 3) Spoofed window_id inside nested req["payload"] MUST fail closed (None)
            assert guarded({"payload": {"window_id": "w_spoofed"}, "role_id": "companion"}) is None

            # 4) Spoofed window_id via kwargs MUST fail closed (None)
            assert guarded(scope="private", role_id="companion", window_id="w_spoofed") is None

            # 5) Authorized nested payload succeeds and passes bound role_id
            res_ok = guarded({"payload": {"window_id": "w_auth_1", "account_id": "acc_1", "authorization_version": "1"}})
            assert isinstance(res_ok, dict) and res_ok.get("provider_id") == "astrbot_plugin_map_companion"

            # 6) Non-mapping context object carrying group scope works & spoofed ctx fails closed
            grp_ctx = SimpleNamespace(scope=SimpleNamespace(kind="group"), role="companion")
            res_ctx_grp = guarded(grp_ctx)
            assert isinstance(res_ctx_grp, dict) and res_ctx_grp.get("provider_id") == "astrbot_plugin_map_companion"
            assert res_ctx_grp.get("companion_peer") is None
            spoof_ctx = SimpleNamespace(window_id="w_spoofed", scope=SimpleNamespace(kind="private"))
            assert guarded(spoof_ctx) is None
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_group_scope_bypass_hardening_all_routes_and_multipart():
    from aiohttp import FormData

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"auto_generate_scene_art": True})
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                # 1) /api/scene/generate-art: query scope=group + body scope="private" -> 403 for manual
                resp_bad = await client.post(
                    "/api/scene/generate-art?scope=group",
                    json={"mode": "generate", "scope": "private"},
                )
                assert resp_bad.status == 403
                # Query scope_kind=group -> 403 for manual
                r1b = await client.post(
                    "/api/scene/generate-art?scope_kind=group",
                    json={"mode": "generate", "scope": "private"},
                )
                assert r1b.status == 403
                # Auto mode in group scope preserves HTTP 200 {triggered: False, reason: "group_scope_disallowed"}
                r1_auto = await client.post(
                    "/api/scene/generate-art?scope=group",
                    json={"auto": True, "scope": "private"},
                )
                assert r1_auto.status == 200
                auto_body = await r1_auto.json()
                assert auto_body["data"]["triggered"] is False
                assert auto_body["data"]["reason"] == "group_scope_disallowed"

                # 2) Multipart form-field scope=group MUST be rejected with 403 on ALL 5 upload endpoints
                for path, field_name, fname in [
                    ("/api/avatar/upload", "file", "a.png"),
                    ("/api/avatar/user", "file", "u.png"),
                    ("/api/brand-icon/upload", "file", "b.png"),
                    ("/api/packs/import", "file", "pack.zip"),
                    ("/api/vision/snapshot", "file", "snap.jpg"),
                ]:
                    form = FormData()
                    form.add_field("scope", "group")
                    form.add_field(field_name, b"\x89PNG\r\n\x1a\n", filename=fname, content_type="application/octet-stream")
                    resp = await client.post(path, data=form)
                    assert resp.status == 403, f"Expected 403 for multipart scope=group on {path}, got {resp.status}"

                # 3) /api/wishlist/manage?scope_kind=group MUST NOT mutate wishlist
                r_wish = await client.post(
                    "/api/wishlist/manage?scope_kind=group",
                    json={"action": "add", "name": "秘密海滩", "city": "上海", "lat": 31.2, "lng": 121.4, "scope": "private"},
                )
                assert r_wish.status in (200, 403)
                if r_wish.status == 200:
                    w_data = (await r_wish.json()).get("data") or {}
                    assert w_data.get("ok") is False or not w_data.get("item")

                # 4) /api/memory/atlas-jump?scope=group with body scope="private" MUST honor group scope
                captured_scopes: list[str] = []
                svc._memory_atlas_jump_fn = lambda **kw: (captured_scopes.append(kw.get("scope", "")) or {"ok": True, "intent_staged": False})
                r_jump = await client.post(
                    "/api/memory/atlas-jump?scope=group",
                    json={"scope": "private", "place_name": "咖啡馆"},
                )
                assert r_jump.status == 200
                assert captured_scopes == ["group"]

                # 5) Sibling routes in handlers_living.py: ?scope=group + body scope="private" -> 403
                for living_path, body in [
                    ("/api/window/interact", {"action": "wave", "scope": "private"}),
                    ("/api/story-arc/advance", {"scope": "private"}),
                ]:
                    r_liv = await client.post(f"{living_path}?scope=group", json=body)
                    assert r_liv.status == 403, f"Expected 403 for {living_path}?scope=group"
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_honest_room_sync_revocation_isolation_rev0_and_push_persistence():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"sync_cottage_house_style": True})
        try:
            bridge = CompanionBridge(svc)
            bridge._cep_mode = True
            apply_calls: list[dict[str, Any]] = []
            granted_caps: list[str] = ["room_state.sync", "role_context.read"]
            auth_ver = [1]
            current_rev = [0]
            current_style = ["classic"]

            class _RoomHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target", "sync_room_state"],
                        "extension_data_capabilities": ["room_state.sync", "role_context.read"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_r"

                def get_extension_target(self, *_a: Any, role_id: str = "", **_kw: Any) -> dict[str, Any]:
                    if role_id and role_id != "role_a":
                        return {"ok": False, "reason": "not_found"}
                    return {
                        "ok": True,
                        "window_id": "w_a",
                        "account_id": "acc_a",
                        "user_id": "acc_a",
                        "authorization_version": str(auth_ver[0]),
                        "platform": "aiocqhttp",
                        "session_id": "sess_a",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_a",
                        "role_id": "role_a",
                        "capabilities": list(granted_caps),
                    }

                def sync_room_state(
                    self,
                    action: str = "get",
                    patch: dict[str, Any] | None = None,
                    **kwargs: Any,
                ) -> dict[str, Any]:
                    act = str(action or kwargs.get("action") or "get").lower()
                    if act in ("get", "read"):
                        return {
                            "ok": True,
                            "state": {
                                "role_id": "role_a",
                                "house_style": current_style[0],
                                "revision": current_rev[0],
                            },
                        }
                    apply_calls.append(dict(patch or {}))
                    current_rev[0] += 1
                    current_style[0] = str((patch or {}).get("house_style") or current_style[0])
                    return {
                        "ok": True,
                        "state": {
                            "role_id": "role_a",
                            "house_style": current_style[0],
                            "revision": current_rev[0],
                        },
                    }

            svc.resolve_active_context("role_a")
            win = ExtensionWindow(
                _RoomHost(),
                plugin=SimpleNamespace(),
                primary_role="role_a",
                active=lambda: True,
            )
            bridge._host_api = win
            bridge._explicit_host_api = True

            # 1) Initial rev=0 with default style "classic" MUST still apply and advance to rev=1!
            res_sync = bridge.sync_cottage_house_style("classic", role_id="role_a")
            assert res_sync["synced"] is True
            assert res_sync["revision"] == 1
            assert res_sync["confirmed"] is True
            assert len(apply_calls) == 1

            # 2) Strict per-role receipt isolation: role_b MUST NOT inherit role_a's receipt!
            st_a = bridge.get_room_sync_status("role_a")
            st_b = bridge.get_room_sync_status("role_b")
            assert st_a["confirmed"] is True and st_a["revision"] == 1
            assert st_b["confirmed"] is False and st_b["revision"] == 0

            # 3) Revoking room_state.sync immediately clears confirmed/revision & capability_granted
            granted_caps[:] = ["role_context.read"]
            auth_ver[0] = 2
            st_revoked = bridge.get_room_sync_status("role_a")
            assert st_revoked["confirmed"] is False
            assert st_revoked["revision"] == 0
            assert st_revoked["capability_granted"] is False

            # Restore grant, then test push_room_sync wiring into SpatialHooksMixin
            granted_caps[:] = ["room_state.sync", "role_context.read"]
            auth_ver[0] = 3
            svc.attach_hooks(
                room_sync_fn=bridge.push_room_sync,
                room_sync_status_fn=bridge.get_room_sync_status,
                companion_connected_fn=lambda: True,
            )
            pushed = await svc.push_room_sync(role_id="role_a", decor_style="cabin")
            assert pushed["pushed"] is True
            assert pushed["room_sync"]["confirmed"] is True
            assert pushed["room_sync"]["revision"] == 2
            assert svc._resolve_room_sync_diagnostics(
                role_id="role_a", connected=True, room_cap_granted=True
            )["confirmed"] is True

            # Disabling sync_cottage_house_style config forces confirmed=False everywhere
            svc.config["sync_cottage_house_style"] = False
            assert bridge.get_room_sync_status("role_a")["confirmed"] is False
            assert svc.build_room_sync_payload(role_id="role_a")["confirmed"] is False
            assert svc._resolve_room_sync_diagnostics(
                role_id="role_a", connected=True, room_cap_granted=True
            )["confirmed"] is False
        finally:
            svc.close()


def test_weather_short_aliases_tz_fallback_and_diagnostics():
    now = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)

    # No false "la" / "sf" / "nyc" substring or split-token hijack!
    for city_name, lat, lng in [
        ("Manila", 14.5995, 120.9842),
        ("Glasgow", 55.8642, -4.2518),
        ("Lausanne", 46.5197, 6.6323),
        ("Atlanta", 33.7490, -84.3880),
        ("Orlando", 28.5383, -81.3792),
        ("La Paz", -16.4897, -68.1193),
    ]:
        tz = ws.infer_physical_timezone(city=city_name, lat=lat, lng=lng)
        assert tz != "America/Los_Angeles", f"{city_name} must NEVER hijack to America/Los_Angeles (got {tz})"

    # Exact short aliases still normalize cleanly when whole string
    assert ws._normalize_weather_city("LA") == "los angeles"
    assert ws._normalize_weather_city("SF") == "san francisco"
    assert ws._normalize_weather_city("NYC") == "new york"
    assert ws._normalize_weather_city("La Paz") == "la paz"

    # Los Angeles host weather MUST NOT match La Paz place
    la_host = {
        "location_name": "Los Angeles",
        "temperature_c": 22.0,
        "condition": "晴朗",
        "weather_code": 0,
        "observed_at": now.isoformat(),
    }
    assert ws.weather_info_from_host_snapshot(
        la_host,
        place_city="La Paz",
        place_lat=-16.4897,
        place_lng=-68.1193,
        now_utc=now,
        sync_mode="auto_match",
    ) is None

    # diagnose_host_weather_match distinguishes invalid_payload & station_mismatch from city_mismatch
    no_cond_diag = ws.diagnose_host_weather_match(
        {"location_name": "上海", "temperature_c": 12.0, "observed_at": now.isoformat()},
        place_city="上海",
        now_utc=now,
    )
    assert no_cond_diag["code"] == "invalid_payload"

    station_diag = ws.diagnose_host_weather_match(
        {
            "location_name": "上海",
            "geo_place_id": "p_other_station",
            "temperature_c": 12.0,
            "condition": "多云",
            "observed_at": now.isoformat(),
        },
        place_city="上海",
        place_id="p_current",
        now_utc=now,
    )
    assert station_diag["code"] == "station_mismatch"

    # 100% of _CANON_CITY_PHYSICAL_TZ zones exist in _FALLBACK_TZ_OFFSETS & 4 EU cities restored
    missing = set(ws._CANON_CITY_PHYSICAL_TZ.values()) - set(ws._FALLBACK_TZ_OFFSETS.keys())
    assert not missing, f"Missing fallback TZ offsets: {sorted(missing)}"
    for raw_c, expected_c in [("里昂", "lyon"), ("马赛", "marseille"), ("尼斯", "nice"), ("Köln", "cologne")]:
        assert ws._normalize_weather_city(raw_c) == expected_c


@pytest.mark.asyncio
async def test_decision_port_cache_and_optional_caps():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            bridge = CompanionBridge(svc)
            bridge._cep_mode = True
            main_tid = threading.get_ident()
            seen_calls: list[dict[str, Any]] = []

            class _DecisionHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target", "decision_infer"],
                        "extension_data_capabilities": ["role_context.read", "decision.infer"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_d"

                def get_extension_target(self, *_a: Any, user_id: str = "", **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_mc",
                        "account_id": "acc_mc",
                        "user_id": user_id or "user_mc_1",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_mc",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_mc",
                        "role_id": "companion",
                        "capabilities": ["role_context.read", "decision.infer"],
                    }

                def decision_infer(self, extension_id: str = "", extension_token: str = "", request: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
                    req = request if isinstance(request, dict) else (kwargs.get("request") or {})
                    seen_calls.append({"tid": threading.get_ident(), "request": req, **kwargs})
                    if "bad_prob" in str(req.get("prompt") or ""):
                        return {"ok": True, "parsed_json": {"should_act": {"noul": "high"}}}
                    return {"ok": True, "parsed_json": {"should_act": {"noul": 0.88}}}

            win_dec = ExtensionWindow(
                _DecisionHost(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge._host_api = win_dec
            bridge._explicit_host_api = True

            # sync decision_infer runs off event loop, forwards role_id/user_id, guards bad prob
            port = bridge.get_laya_decision_port()
            assert port is not None
            ok_res = await port.ask_boolean("should_act", "check", {"text": "hello"})
            assert ok_res["status"] == "ok" and ok_res["answer"] is True
            assert seen_calls[0]["tid"] != main_tid
            assert seen_calls[0].get("window_id") == "w_mc"

            bad_res = await port.ask_boolean("should_act", "check", {"text": "bad_prob"})
            assert bad_res["status"] == "error"

            # bind_role_id_mapping reconciles SQLite footprints at most ONCE per (pc, map) pair
            with patch.object(svc.storage, "reconcile_aliased_role_footprints", wraps=svc.storage.reconcile_aliased_role_footprints) as spy_rec:
                bridge.bind_role_id_mapping("pc_alias_x", "companion")
                bridge.bind_role_id_mapping("pc_alias_x", "companion")
                bridge.bind_role_id_mapping("pc_alias_x", "companion")
                assert spy_rec.call_count == 1

            # update_settings clears host weather cache BEFORE building snapshot
            call_order: list[str] = []
            orig_clear = svc.clear_host_weather_cache
            orig_snap = svc._build_snapshot_sync

            def _track_clear(*a, **kw):
                call_order.append("clear_host_weather_cache")
                return orig_clear(*a, **kw)

            def _track_snap(*a, **kw):
                call_order.append("_build_snapshot_sync")
                return orig_snap(*a, **kw)

            svc.clear_host_weather_cache = _track_clear  # type: ignore[method-assign]
            svc._build_snapshot_sync = _track_snap  # type: ignore[method-assign]
            await svc.update_settings({"weather_sync_mode": "open_meteo_only"})
            assert "clear_host_weather_cache" in call_order and "_build_snapshot_sync" in call_order
            assert call_order.index("clear_host_weather_cache") < call_order.index("_build_snapshot_sync")

            # Optional CEP v2.5 capabilities NOT surfaced as missing pending alerts on standard hosts
            class _StdHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target"],
                        "extension_data_capabilities": ["role_context.read", "role_identity.read"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_s"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_std",
                        "account_id": "acc_std",
                        "user_id": "acc_std",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_std",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_std",
                        "role_id": "companion",
                        "capabilities": ["role_context.read", "role_identity.read"],
                    }

            std_win = ExtensionWindow(
                _StdHost(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            perms = std_win.permissions()
            for opt_cap in ("decision.infer", "media.vision.read", "media.vision.write"):
                assert opt_cap not in perms.get("pending", [])
                assert opt_cap not in perms.get("unavailable", [])

            # Wikipedia category limit uses "max" in geo_gateway.py
            geo_src = (REPO_ROOT / "core" / "geo_gateway.py").read_text(encoding="utf-8")
            assert '"cllimit": "max"' in geo_src
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 10. Public Scope, Timezone Bounds, Retry Isolation & Async Sync Regression Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scope_kind_group_blocks_snapshots_photos_and_events_poll():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                from core.world_models import PhotoPin
                _, world, _, place = svc.resolve_active_context("companion")
                # Seed a private_pair photo pin and a private SSE event
                svc.storage.add_photo_pin(
                    PhotoPin(
                        pin_id="pin_priv_photo",
                        role_id=world.role_id,
                        world_id=world.world_id,
                        place_id=place.place_id,
                        caption="私密合照",
                        thumb_ref="data:image/png;base64,iVBORw0KGgo=",
                        visibility="private_pair",
                    )
                )
                svc.publish_sse_event(
                    "memory_added",
                    {"role_id": world.role_id, "world_id": world.world_id, "title": "秘密日记"},
                )

                # 1) /api/world/snapshots?scope_kind=group MUST return HTTP 403
                r_snap = await client.get("/api/world/snapshots?scope_kind=group")
                assert r_snap.status == 403

                # 2) /api/photos?scope_kind=group&data=1 MUST NOT leak private_pair photo
                r_photos = await client.get("/api/photos?scope_kind=group&data=1")
                assert r_photos.status == 200
                photos_data = (await r_photos.json()).get("data") or {}
                assert photos_data.get("photos") == []

                # 3) /api/events/poll?scope_kind=group&since_seq=0 MUST NOT leak private memory_added event
                r_ev = await client.get("/api/events/poll?scope_kind=group&since_seq=0")
                assert r_ev.status == 200
                ev_list = ((await r_ev.json()).get("data") or {}).get("events") or []
                assert not any(e.get("event") == "memory_added" for e in ev_list)
            finally:
                svc.close()


def test_globe_telemetry_non_private_whitelist_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            class _GlobeHost2:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target"],
                        "extension_data_capabilities": ["role_context.read", "external_state.write"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_g2"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_priv_2",
                        "account_id": "acc_2",
                        "user_id": "acc_2",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_2",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_2",
                        "role_id": "companion",
                        "capabilities": ["role_context.read", "external_state.write"],
                    }

            win = ExtensionWindow(
                _GlobeHost2(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._explicit_host_api = True
            bridge._cep_mode = True
            guarded = bridge._guard_listener(win, bridge._get_cep_globe_telemetry, "external_state.write")

            # Unknown/public/channel scopes MUST sanitize to group (companion_peer=None), NEVER escalate to private!
            for non_priv in ("public", "channel", "guild", "broadcast", "not_private"):
                res = guarded(scope=non_priv, role_id="companion")
                assert isinstance(res, dict) and res.get("provider_id") == "astrbot_plugin_map_companion"
                assert res.get("companion_peer") is None, f"scope={non_priv!r} leaked private companion_peer!"

            # Non-mapping ctx object carrying ONLY role_binding MUST fail closed (None)
            rb_ctx = SimpleNamespace(role_binding=SimpleNamespace(role=SimpleNamespace(role_id="spoof")))
            assert guarded(rb_ctx) is None
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_sync_weather_now_preserves_world_config_and_diagnostics():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={
                "ui_theme": "dawn",
                "commute_realism_level": 1,
                "weather_sync_mode": "auto_match",
                "sync_cottage_house_style": True,
                "enable_companion_bridge": True,
            },
        )
        try:
            _, world, _, place = svc.resolve_active_context("companion")
            # Override per-world theme & realism via update_settings(world_id=...)
            await svc.update_settings(
                {
                    "world_id": world.world_id,
                    "role_id": world.role_id,
                    "ui_theme": "night",
                    "commute_realism_level": 3,
                    "scope": "private",
                },
                skip_weather_warmup=True,
            )
            rev_before = int(svc.storage.get_setting("settings_revision", 0))

            now = datetime.now(timezone.utc)
            host_snap = {
                "weather": {
                    "location_name": "上海",
                    "geo_place_id": "other_station_id",
                    "temperature_c": 14.5,
                    "condition": "晴朗",
                    "weather_code": 0,
                    "observed_at": now.isoformat(),
                    "provider": "open_meteo",
                }
            }
            svc.attach_hooks(
                companion_connected_fn=lambda: True,
                companion_snapshot_fn=lambda **_: host_snap,
            )

            # 1) Calling sync_weather_now with UNCHANGED mode preserves per-world config & settings_revision!
            with patch.object(svc.weather_service, "get_weather", wraps=svc.weather_service.get_weather) as spy_wx:
                res = await svc.sync_weather_now(
                    role_id=world.role_id,
                    world_id=world.world_id,
                    scope="private",
                    mode="auto_match",
                )
            assert spy_wx.await_count >= 1
            assert res["config"]["ui_theme"] == "night"
            assert res["config"]["commute_realism_level"] == 3
            assert int(svc.storage.get_setting("settings_revision", 0)) == rev_before
            # station_mismatch exposes can_switch_follow_companion=True
            diag_st = svc.get_weather_sync_diagnostics(
                role_id=world.role_id,
                world_id=world.world_id,
                scope="private",
                companion_snapshot=host_snap,
            )
            assert diag_st["match_status"] == "station_mismatch"
            assert diag_st["can_switch_follow_companion"] is True

            # 2) Switching mode -> follow_companion increments revision once, keeps per-world theme,
            #    and makes ZERO wasted Open-Meteo calls when host weather is present!
            with patch.object(svc.weather_service, "get_weather", AsyncMock()) as mock_om:
                res2 = await svc.sync_weather_now(
                    role_id=world.role_id,
                    world_id=world.world_id,
                    scope="private",
                    mode="follow_companion",
                )
                assert mock_om.await_count == 0
            assert res2["synced_from_companion"] is True
            assert res2["config"]["ui_theme"] == "night"
            assert res2["config"]["commute_realism_level"] == 3
            assert int(svc.storage.get_setting("settings_revision", 0)) == rev_before + 1

            # Standalone mode without _room_sync_status_fn & disconnected host MUST NOT report confirmed=True
            sp = svc._resolve_indoor_for_place(world.world_id, place)
            owner = svc.private_owner(world.role_id) or "local"
            if sp is not None:
                svc.storage.save_setting(f"cottage_revision:{owner}:{world.role_id}:{world.world_id}:{sp.space_id}", 7)
            svc._room_sync_status_fn = None
            svc._companion_connected_fn = lambda: False
            standalone_payload = svc.build_room_sync_payload(role_id=world.role_id)
            assert standalone_payload["confirmed"] is False
            assert standalone_payload["synced"] is False
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_tz_boxes_concurrent_retry_after_async_put_and_cjk_kv():
    # Korea -> Japan -> tightened China coordinate timezone resolution
    assert ws.infer_physical_timezone(lat=33.4996, lng=126.5312) == "Asia/Seoul"   # Jeju
    assert ws.infer_physical_timezone(lat=37.4563, lng=126.7052) == "Asia/Seoul"   # Incheon
    assert ws.infer_physical_timezone(lat=34.3853, lng=132.4553) == "Asia/Tokyo"   # Hiroshima
    assert ws.infer_physical_timezone(lat=28.6139, lng=77.2090) != "Asia/Shanghai"  # New Delhi
    assert ws.infer_physical_timezone(lat=21.0285, lng=105.8542) != "Asia/Shanghai"  # Hanoi
    assert ws.infer_physical_timezone(lat=18.2528, lng=109.5120) == "Asia/Shanghai"  # Sanya
    assert ws.infer_physical_timezone(lat=43.8256, lng=87.6168) == "Asia/Shanghai"   # Urumqi

    # Concurrent 429(retry_after=120) + 200 OK MUST NOT cross-contaminate cache TTL!
    svc_wx = ws.WeatherService(ttl_seconds=1800.0)
    assert not hasattr(svc_wx, "_last_http_retry_after")
    assert not hasattr(svc_wx, "_active_fetch_now")
    gate = asyncio.Event()

    async def _fake_http(url: str, **_kw: Any) -> tuple[int, bytes, dict[str, str]]:
        if "47.37" in url:
            # Zurich returns 429 first and signals Shanghai to proceed
            gate.set()
            return 429, b'{"retry_after": 120}', {}
        await gate.wait()
        await asyncio.sleep(0.01)
        body = (
            b'{"current":{"temperature_2m":18.5,"relative_humidity_2m":55,'
            b'"weather_code":0,"wind_speed_10m":6.0,"time":"2026-12-29T08:00:00+00:00"}}'
        )
        return 200, body, {}

    now = datetime(2026, 12, 29, 8, 5, tzinfo=timezone.utc)
    with patch.object(ws, "http_get_bytes", side_effect=_fake_http):
        t0 = ws.time.monotonic()
        w_zrh, w_sh = await asyncio.gather(
            svc_wx.get_weather(lat=47.3769, lng=8.5417, tz_name="Europe/Zurich", city="Zurich", cache_key="k_zrh", now_utc=now),
            svc_wx.get_weather(lat=31.2304, lng=121.4737, tz_name="Asia/Shanghai", city="Shanghai", cache_key="k_sh", now_utc=now),
        )
    assert w_sh.source == "open-meteo"
    sh_entry = svc_wx._cache.get("k_sh")
    assert sh_entry is not None
    assert (sh_entry.expires_monotonic - t0) > 1000.0, "Shanghai 200 OK TTL was truncated by concurrent Zurich 429!"

    # async put_external_state works when called from asyncio.to_thread + CJK-adjacent HH:MM stripped
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            svc.set_main_event_loop(asyncio.get_running_loop())
            put_done = asyncio.Event()
            captured_payloads: list[dict[str, Any]] = []

            class _AsyncPutHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target", "put_external_state"],
                        "extension_data_capabilities": ["external_state.write", "role_context.read"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_ap"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_ap",
                        "account_id": "acc_ap",
                        "user_id": "acc_ap",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_ap",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_ap",
                        "role_id": "companion",
                        "capabilities": ["external_state.write", "role_context.read"],
                    }

                async def put_external_state(self, namespace: str, key: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
                    captured_payloads.append(dict(payload))
                    put_done.set()
                    return {"ok": True, "token": "lease_async_1", "window_id": "w_ap", "role_id": "companion"}

            win = ExtensionWindow(
                _AsyncPutHost(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._explicit_host_api = True
            bridge._cep_mode = True

            # Inject CJK-adjacent HH:MM into state summary to verify Unicode regex
            orig_collect = bridge._compute_location_state

            def _cjk_time_state(*a: Any, **kw: Any) -> dict[str, Any]:
                st = orig_collect(*a, **kw)
                st["summary"] = "当地时间14:32 在咖啡馆看雨"
                return st

            bridge._compute_location_state = _cjk_time_state  # type: ignore[method-assign]

            res_thread = await asyncio.to_thread(bridge.sync_cep_v2_external_state, scope="private", role_id="companion")
            assert res_thread.get("ok") is True and res_thread.get("scheduled") is True
            await asyncio.wait_for(put_done.wait(), timeout=2.0)
            assert captured_payloads, "async put_external_state was silently dropped!"
            assert "14:32" not in captured_payloads[0]["summary"]
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 11. Multipart Smuggling, Context-Key Scope & Story-Arc Adoption Regression Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_multipart_json_smuggling_and_group_wishlist_weather_privacy():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                # Content-Type: multipart/form-data carrying JSON body {"scope": "group"} MUST return 403!
                headers = {"Content-Type": "multipart/form-data; boundary=x"}
                for path, body in [
                    ("/api/performance/tuning/reset", '{"scope":"group"}'),
                    ("/api/world/backdrop/mode", '{"scope":"group","target":"indoor","mode":"vector"}'),
                    ("/api/brand-icon/reset", '{"scope":"group"}'),
                ]:
                    resp = await client.post(path, data=body.encode("utf-8"), headers=headers)
                    assert resp.status == 403, f"Multipart+JSON smuggling bypassed 403 on {path} (got {resp.status})"

                # GET /api/weather/status?scope=group at a wishlist place MUST NOT leak secret city/name
                _, world, presence, _ = svc.resolve_active_context("companion")
                secret_place = PlaceNode(
                    place_id="p_secret_wishlist",
                    world_id=world.world_id,
                    name="我们的秘密求婚地",
                    city="绝密私聊城市",
                    kind="wishlist",
                    lat=35.68,
                    lng=139.76,
                )
                from dataclasses import replace as _dc_replace
                svc.storage.upsert_place(secret_place)
                svc.storage.upsert_presence(_dc_replace(presence, current_place_id=secret_place.place_id))
                r_wx = await client.get("/api/weather/status?scope=group")
                assert r_wx.status == 200
                wx_data = (await r_wx.json()).get("data") or {}
                assert "绝密私聊城市" not in str(wx_data.get("map_city") or "")
                assert "秘密求婚地" not in str(wx_data.get("map_city") or "")
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_globe_context_key_async_put_honest_result_and_edge_consistency():
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"sync_cottage_house_style": True})
        try:
            class _AsyncQuotaHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target", "put_external_state"],
                        "extension_data_capabilities": ["role_context.read", "external_state.write"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_async_lease"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {
                        "ok": True,
                        "window_id": "w_async_lease",
                        "account_id": "acc_async_lease",
                        "user_id": "acc_async_lease",
                        "authorization_version": "1",
                        "platform": "aiocqhttp",
                        "session_id": "sess_async_lease",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_async_lease",
                        "role_id": "companion",
                        "capabilities": ["role_context.read", "external_state.write"],
                    }

                async def put_external_state(self, namespace: str, key: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
                    return {"ok": False, "reason": "quota_exceeded"}

            win = ExtensionWindow(
                _AsyncQuotaHost(),
                plugin=SimpleNamespace(),
                primary_role="companion",
                active=lambda: True,
            )
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._explicit_host_api = True
            bridge._cep_mode = True

            # {"context_key": "group:999999"} MUST sanitize to group (companion_peer=None)
            guarded = bridge._guard_listener(win, bridge._get_cep_globe_telemetry, "external_state.write")
            res_ck = guarded({"context_key": "group:999999"})
            assert isinstance(res_ck, dict) and res_ck.get("provider_id") == "astrbot_plugin_map_companion"
            assert res_ck.get("companion_peer") is None
            # Even direct _extract_scope_and_role with explicit scope="private" + group context_key fails closed!
            sc_extracted, _ = bridge._extract_scope_and_role({"context_key": "group:999999"}, scope="private")
            assert sc_extracted == "group"

            # sync_cep_v2_external_state_async truly awaits async host & honestly reports ok=False
            res_async = await bridge.sync_cep_v2_external_state_async(scope="private", role_id="companion")
            assert res_async.get("ok") is False
            assert res_async.get("reason") == "quota_exceeded"
            assert "w_async_lease" not in bridge._state_leases

            # advance_story_arc adopts :standalone: orphan when owner-scoped key is active
            _, world, _, place = svc.resolve_active_context("companion")
            svc.private_owner = lambda role_id="": "owner_bound_scope"  # type: ignore[method-assign]
            owner_key = svc._story_arc_setting_key(world.role_id, world.world_id)
            standalone_key = f"story_arc_v2:standalone:{world.role_id}:{world.world_id}"
            svc.storage.save_setting(
                standalone_key,
                {
                    "arc_id": "arc_orphan_story",
                    "world_id": world.world_id,
                    "title": "旧孤儿故事",
                    "started_day": "2026-12-29",
                    "current_chapter_index": 0,
                    "chapters": [
                        {"day": 1, "title": "第一章", "place_city": place.city or "上海", "place_id": place.place_id, "beat_summary": "起点"},
                        {"day": 2, "title": "第二章", "place_city": place.city or "上海", "place_id": place.place_id, "beat_summary": "延续"},
                    ],
                },
            )
            adv_summary = await svc.advance_story_arc(role_id=world.role_id, world_id=world.world_id, scope="private")
            assert adv_summary.get("title") == "旧孤儿故事"
            assert svc.storage.get_setting(standalone_key) is None
            assert svc.storage.get_setting(owner_key) is not None

            # Non-ExtensionWindow sync_room_state with rev=0 reports synced=False & confirmed=False
            cep_v1_host = SimpleNamespace(
                sync_room_state=lambda op="get", payload=None, **kw: {"ok": True, "state": {"house_style": "cabin", "revision": 0}}
            )
            b_v1 = CompanionBridge(svc)
            b_v1._host_api = cep_v1_host
            b_v1._explicit_host_api = True
            pull_rev0 = b_v1.sync_cottage_house_style(direction="pull", role_id=world.role_id)
            assert pull_rev0["synced"] is False and pull_rev0["confirmed"] is False
            push_rev0 = b_v1.sync_cottage_house_style("cabin", direction="push", role_id=world.role_id)
            assert push_rev0["synced"] is False and push_rev0["confirmed"] is False
        finally:
            svc.close()


# ---------------------------------------------------------------------------
# 12. Mixed-Scope Auth, Wishlist Telemetry, HPP & Timezone Regression Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_mixed_scope_auth_globe_wishlist_and_group_weather():
    from dataclasses import replace as _dc_replace

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"weather_sync_mode": "follow_companion", "user_home_city": "上海", "user_home_lat": 31.23, "user_home_lng": 121.47},
        )
        try:
            _, world, presence, place = svc.resolve_active_context("companion")
            # Mark private co_present + distance context
            svc.storage.upsert_presence(_dc_replace(presence, co_present=True, presence_mode="co_present"))

            # Unauthorized ExtensionWindow MUST NOT leak private context on mixed scopes!
            class _UnauthHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target"],
                        "extension_data_capabilities": ["role_context.read", "external_state.write"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_unauth"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    return {"ok": False, "reason": "account_not_authorized"}

            win = ExtensionWindow(_UnauthHost(), plugin=SimpleNamespace(), primary_role="companion", active=lambda: True)
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._explicit_host_api = True
            bridge._cep_mode = True
            guarded_ctx = bridge._guard_listener(win, bridge._get_cep_context, "role_context.read")
            guarded_vb = bridge._guard_listener(win, bridge._get_cep_visual_brief, "role_context.read")

            # Pure private -> denied (None)
            assert guarded_ctx({"scope": "private"}) is None
            assert guarded_vb({"scope": "private"}) is None

            # Mixed scopes -> MUST be forced to group-sanitized (zero co_present / distance_km / anchor_note)
            for args_call, kw_call in [
                (({"scope_kind": "private", "scope": "group"},), {}),
                (({"scope": "private", "payload": {"scope": "group"}},), {}),
                (({"scope": "group"},), {"scope": "private"}),
            ]:
                ctx_out = guarded_ctx(*args_call, **kw_call)
                assert isinstance(ctx_out, dict)
                pctx = ctx_out.get("prompt_context") or {}
                assert "co_present" not in pctx
                assert "distance_km" not in pctx
                assert "anchor_note" not in pctx
                vb_out = guarded_vb(*args_call, **kw_call)
                if isinstance(vb_out, dict):
                    assert "co_present" not in vb_out

            # Group globe telemetry strips wishlist place from BOTH waypoints AND current primary!
            secret_wish = PlaceNode(
                place_id="p_secret_wish_kyoto",
                world_id=world.world_id,
                name="秘密约会咖啡馆",
                city="京都",
                kind="wishlist",
                lat=35.0116,
                lng=135.7681,
            )
            svc.storage.upsert_place(secret_wish)
            tel_away = bridge._get_cep_globe_telemetry(scope="group", role_id=world.role_id)
            assert isinstance(tel_away, dict)
            for wp in tel_away.get("waypoints") or []:
                assert "秘密约会咖啡馆" not in str(wp.get("label") or "")
                assert (wp.get("lat"), wp.get("lon")) != (35.0116, 135.7681)

            # Move character onto the wishlist place & invalidate globe cache
            svc.storage.upsert_presence(_dc_replace(presence, current_place_id=secret_wish.place_id))
            bridge._globe_telemetry_cache.clear()
            tel_at = bridge._get_cep_globe_telemetry(scope="group", role_id=world.role_id)
            assert isinstance(tel_at, dict)
            prim = tel_at.get("primary") or {}
            assert "秘密约会咖啡馆" not in str(prim.get("label") or "")
            assert (prim.get("lat"), prim.get("lon")) != (35.0116, 135.7681)

            # Move back to normal public place for group weather isolation test
            svc.storage.upsert_presence(_dc_replace(presence, current_place_id=place.place_id))
            now = datetime.now(timezone.utc)
            private_host_snap = {
                "weather": {
                    "location_name": "雷克雅未克",
                    "temperature_c": -14.5,
                    "condition": "暴风雪",
                    "weather_code": 75,
                    "observed_at": now.isoformat(),
                    "provider": "qweather",
                }
            }
            svc.attach_hooks(
                companion_connected_fn=lambda: True,
                companion_snapshot_fn=lambda **_: private_host_snap,
            )
            # Warm private state first so _cached_host_weather_by_place is populated
            priv_state = await svc.get_state(role_id=world.role_id, scope="private")
            assert priv_state["scene_snapshot"]["weather"]["condition"] == "暴风雪"

            # Group get_state, get_bootstrap, and _get_cep_context MUST NOT leak private host weather!
            grp_state = await svc.get_state(role_id=world.role_id, scope="group")
            grp_boot = await svc.get_bootstrap(role_id=world.role_id, scope="group")
            grp_cep = bridge._get_cep_context({"scope": "group"})
            for w_obj in (
                grp_state["scene_snapshot"]["weather"],
                grp_boot["scene_snapshot"]["weather"],
            ):
                assert w_obj.get("condition") != "暴风雪"
                assert w_obj.get("temperature_c") != -14.5
            assert "暴风雪" not in str((grp_cep or {}).get("summary") or "")
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_auto_art_db_hpp_multipart_diag_and_tz():
    from aiohttp import FormData
    import main as map_main
    from transport import http_router as router_mod

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"scene_auto_generate": False, "weather_sync_mode": "follow_companion"},
        )
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                _, world, _, _ = svc.resolve_active_context("companion")

                # scene_auto_generate=False + group auto=true -> group_scope_disallowed & ZERO DB write!
                before_st = svc.storage.get_scene_auto_art_status(world.role_id)
                r_auto = await client.post(
                    "/api/scene/generate-art?scope=group",
                    json={"auto": True, "reason": "group_attacker_probe"},
                )
                assert r_auto.status == 200
                auto_data = (await r_auto.json()).get("data") or {}
                assert auto_data.get("triggered") is False
                assert auto_data.get("reason") == "group_scope_disallowed"
                after_st = svc.storage.get_scene_auto_art_status(world.role_id)
                assert after_st.get("last_outcome") == before_st.get("last_outcome")
                assert after_st.get("last_skip_reason") == before_st.get("last_skip_reason")

                # Query HPP (?scope=private&scope=group) MUST fail closed with HTTP 403
                r_hpp = await client.post("/api/worlds/create?scope=private&scope=group", json={"name": "hpp_test"})
                assert r_hpp.status == 403

                # Multipart duplicate scope=group followed by scope=private MUST fail closed with HTTP 403
                form = FormData()
                form.add_field("scope", "group")
                form.add_field("scope", "private")
                form.add_field("file", b"\x89PNG\r\n\x1a\n", filename="dup.png", content_type="image/png")
                r_dup = await client.post("/api/avatar/upload", data=form)
                assert r_dup.status == 403

                # Starlette-style Dashboard request (no .files and no .content_type attr, header only!)
                # sets is_multipart=True & blocks JSON!
                fake_starlette_req = SimpleNamespace(
                    method="POST",
                    headers={"Content-Type": "multipart/form-data; boundary=abc"},
                    query={},
                    json=AsyncMock(return_value={"scope": "group"}),
                )
                assert await map_main._dashboard_json(fake_starlette_req) is None
                plugin_stub = map_main.MapCompanionPlugin.__new__(map_main.MapCompanionPlugin)
                with patch.object(map_main, "_active_dashboard_request", return_value=fake_starlette_req):
                    nreq = plugin_stub._build_dashboard_request({})
                assert nreq.is_multipart is True
                spec_reset = next((r for r in router_mod.ROUTES if r.handler == "performance_tuning_reset"), None)
                assert spec_reset is not None
                res_dash = await router_mod.dispatch_route(spec_reset, server._router_ctx, nreq)
                assert res_dash.status == 403

                # sync_weather_now(force_open_meteo=True) with matching host snapshot emits non-contradictory diagnosis_zh
                now = datetime.now(timezone.utc)
                svc.attach_hooks(
                    companion_connected_fn=lambda: True,
                    companion_snapshot_fn=lambda **_: {
                        "weather": {
                            "location_name": "上海",
                            "temperature_c": 11.0,
                            "condition": "小雨",
                            "weather_code": 61,
                            "observed_at": now.isoformat(),
                            "provider": "qweather",
                        }
                    },
                )
                om_weather = ws.WeatherInfo(
                    code="clear",
                    condition="晴朗",
                    temperature_c=19.0,
                    humidity_pct=50,
                    wind_kph=5.0,
                    icon="sun",
                    solar_phase="afternoon",
                    source="open-meteo",
                    fetched_at=now.isoformat(timespec="seconds"),
                    weather_code=0,
                )
                with patch.object(svc.weather_service, "get_weather", AsyncMock(return_value=om_weather)):
                    res_om = await svc.sync_weather_now(role_id=world.role_id, world_id=world.world_id, force_open_meteo=True)
                assert res_om["synced_from_companion"] is False
                assert res_om["weather_diagnostics"]["match_status"] == "live_open_meteo"
                assert "同步小屋实况" not in res_om["weather_diagnostics"]["diagnosis_zh"]
                assert "Open-Meteo" in res_om["weather_diagnostics"]["diagnosis_zh"]
            finally:
                svc.close()

    # Naive UTC now_utc is treated as UTC (NOT local host TZ offset)
    naive_now = datetime(2026, 12, 29, 8, 10, 0)
    fresh_host = {
        "location_name": "上海",
        "temperature_c": 15.0,
        "condition": "多云",
        "weather_code": 2,
        "observed_at": "2026-12-29T08:00:00+00:00",
    }
    w_naive = ws.weather_info_from_host_snapshot(fresh_host, place_city="上海", now_utc=naive_now)
    assert w_naive is not None and w_naive.temperature_c == 15.0
    d_naive = ws.diagnose_host_weather_match(fresh_host, place_city="上海", now_utc=naive_now)
    assert d_naive["matched"] is True and d_naive["code"] == "matched"

    # Lhasa / Nyingchi / Shigatse / Xishuangbanna -> Asia/Shanghai; New Delhi & Hanoi excluded
    assert ws.infer_physical_timezone(lat=29.6525, lng=91.1721, fallback="UTC") == "Asia/Shanghai"  # Lhasa
    assert ws.infer_physical_timezone(lat=29.6500, lng=94.3600, fallback="UTC") == "Asia/Shanghai"  # Nyingchi
    assert ws.infer_physical_timezone(lat=29.2700, lng=88.8800, fallback="UTC") == "Asia/Shanghai"  # Shigatse
    assert ws.infer_physical_timezone(lat=21.9900, lng=100.8000, fallback="UTC") == "Asia/Shanghai"  # Jinghong
    assert ws.infer_physical_timezone(lat=28.6139, lng=77.2090, fallback="UTC") != "Asia/Shanghai"  # New Delhi
    assert ws.infer_physical_timezone(lat=21.0285, lng=105.8542, fallback="UTC") != "Asia/Shanghai"  # Hanoi


@pytest.mark.asyncio
async def test_ws_sse_cep_envelope_and_multipart_scope_fail_closed():
    from aiohttp import FormData
    import main as map_main
    from bridges.extension_window import ExtensionWindow

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"enabled": True, "enable_companion_bridge": True},
        )
        svc.attach_hooks(
            tunnel_status_fn=lambda: {
                "enabled": True,
                "binary_available": True,
                "running": True,
                "local_url": "http://127.0.0.1:18768",
                "public_url": "https://secret-tunnel-test.trycloudflare.com",
                "last_error": "",
            }
        )
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                # /ws must honor effective_request_scope for ?scope_kind=group and HPP ?scope=private&scope=group
                for qs in ("?scope_kind=group", "?scope=private&scope=group"):
                    async with client.ws_connect(f"/ws{qs}") as sock:
                        hello = await sock.receive_json(timeout=3.0)
                        assert hello["type"] == "connected"
                        assert hello["data"]["scope"] == "group"
                        # Broadcast a private-only event followed by a public event
                        await svc.broadcast_event("user_device_update", {"lat": 31.23, "lng": 121.47})
                        await svc.broadcast_event(
                            "scene_update",
                            {
                                "event_id": "evt_ws_pub",
                                "scene_snapshot": {
                                    "place_id": "p1",
                                    "place_name": "海滨",
                                    "distance_arc": {"distance_km": 12.3, "user_lat": 31.23},
                                    "user_live_context": {"city": "私密家"},
                                },
                            },
                        )
                        msg = await sock.receive_json(timeout=3.0)
                        assert msg["type"] == "scene_update"
                        assert msg["data"]["scene_snapshot"]["distance_arc"] is None
                        assert msg["data"]["scene_snapshot"]["user_live_context"] is None

                # /api/events/stream must honor effective_request_scope for ?scope_kind=group and HPP
                rid0, world0, _, _ = svc.resolve_active_context("companion")
                svc.sse_hub.publish("weather_updated", {"event_id": "evt_seed", "world_id": world0.world_id, "role_id": rid0})
                seq_before = svc.sse_hub.latest_seq
                svc.sse_hub.publish(
                    "user_device_update",
                    {"lat": 31.23, "lng": 121.47, "secret_gps": True, "world_id": world0.world_id, "role_id": rid0},
                )
                svc.sse_hub.publish(
                    "weather_updated",
                    {"event_id": "evt_sse_pub", "revision": 7, "world_id": world0.world_id, "role_id": rid0},
                )
                for qs in (
                    f"?scope_kind=group&since_seq={seq_before}",
                    f"?scope=private&scope=group&since_seq={seq_before}",
                ):
                    resp = await client.get(f"/api/events/stream{qs}")
                    assert resp.status == 200
                    chunks: list[str] = []
                    for _ in range(16):
                        line = await asyncio.wait_for(resp.content.readline(), timeout=3.0)
                        text = line.decode("utf-8", errors="ignore")
                        chunks.append(text)
                        if "evt_sse_pub" in "".join(chunks):
                            break
                    resp.close()
                    joined = "".join(chunks)
                    assert "secret_gps" not in joined
                    assert "user_device_update" not in joined
                    assert "evt_sse_pub" in joined

                # Non-upload POST route /api/scene/generate-art rejects BOTH multipart/form-data AND form-urlencoded smuggling with HTTP 403
                form_url = FormData()
                form_url.add_field("scope", "group")
                form_url.add_field("reason", "urlencoded_bypass_attempt")
                r_url = await client.post("/api/scene/generate-art", data=form_url)
                assert r_url.status == 403

                mp_body = (
                    "--b123\r\n"
                    'Content-Disposition: form-data; name="scope"\r\n\r\n'
                    "group\r\n"
                    "--b123--\r\n"
                ).encode("utf-8")
                r_mp = await client.post(
                    "/api/scene/generate-art",
                    data=mp_body,
                    headers={"Content-Type": "multipart/form-data; boundary=b123"},
                )
                assert r_mp.status == 403

                # /api/tunnel/status?scope=group redacts public_url & /api/laya/gate-status?scope=group returns 403
                r_tun = await client.get("/api/tunnel/status?scope=group")
                assert r_tun.status == 200
                tun_data = (await r_tun.json())["data"]
                assert tun_data["public_url"] == ""
                assert tun_data["running"] is False

                r_laya = await client.get("/api/laya/gate-status?scope=group")
                assert r_laya.status == 403

                # Dashboard _dashboard_read_multipart checks getall/getlist even when .items() also exists
                class _HybridForm:
                    def items(self):
                        return [("scope", "private"), ("note", "hi")]

                    def getall(self, key):
                        if key == "scope":
                            return ["group", "private"]
                        raise KeyError(key)

                fake_dash_req = SimpleNamespace(form=AsyncMock(return_value=_HybridForm()))
                up = await map_main._dashboard_read_multipart(fake_dash_req, ("file",), 1024)
                assert up.fields.get("scope") == "group"

                # Unified CEP v2 scope/envelope guard: nested mapping context, object attrs, uppercase/str kinds
                class _AuthorizedV2Host:
                    def capabilities(self) -> dict[str, Any]:
                        return {
                            "cep_v2_primitives": ["register_extension", "get_extension_target", "sync_room_state"],
                            "extension_data_capabilities": ["role_context.read", "room_state.sync"],
                        }

                    def register_extension(self, extension_id: str, **_kw: Any) -> str:
                        return "tok_priv_1"

                    def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                        return {
                            "ok": True,
                            "window_id": "win_priv_1",
                            "role_id": "companion",
                            "user_id": "owner_1",
                            "account_id": "acct_1",
                            "authorization_version": "v1",
                            "platform": "qq",
                            "session_id": "sess_1",
                            "owner_bot_id": "bot_1",
                            "persona_id": "persona_1",
                            "capabilities": ["role_context.read", "room_state.sync"],
                        }

                    def sync_room_state(self, **kwargs: Any) -> dict[str, Any]:
                        return {"ok": True, "revision": 1}

                ew = ExtensionWindow(
                    _AuthorizedV2Host(),
                    plugin=SimpleNamespace(),
                    primary_role="companion",
                    active=lambda: True,
                )
                assert ew.target()["ok"] is True

                # callback_target & _prepare reject uppercase GROUP, channel, and plain-str scope.kind="group"
                assert ew.callback_target({"scope": "GROUP", "window_id": "win_priv_1"}, "room_state.sync") is None
                assert ew.callback_target({"scope_kind": "channel", "window_id": "win_priv_1"}, "room_state.sync") is None
                str_kind_ctx = SimpleNamespace(
                    key="win_priv_1",
                    scope=SimpleNamespace(kind="group", native_scope_id="owner_1", account_id="acct_1"),
                    role_binding=SimpleNamespace(role=SimpleNamespace(subject_id="companion")),
                )
                assert ew.callback_target(str_kind_ctx, "room_state.sync") is None
                prep_bad1, _ = ew._prepare("sync_room_state", {"scope": "GROUP", "role_id": "companion"})
                prep_bad2, _ = ew._prepare("sync_room_state", {"scope_kind": "channel", "role_id": "companion"})
                assert prep_bad1["ok"] is False and prep_bad2["ok"] is False

                cb = CompanionBridge(svc)
                cb._host_api = ew
                cb._explicit_host_api = True
                cb._cep_mode = True
                guarded_globe = cb._guard_listener(ew, cb._get_cep_globe_telemetry, "role_context.read")

                # Nested Mapping context with group scope -> stripped group projection (no peer / no sub_label)
                res_nested_grp = guarded_globe({"context": {"scope": "group", "window_id": "win_other"}})
                assert isinstance(res_nested_grp, dict)
                assert res_nested_grp["companion_peer"] is None
                assert res_nested_grp["primary"]["sub_label"] == ""

                # Nested Mapping context with foreign private window -> fail closed (None)
                assert guarded_globe({"context": {"scope": "private", "window_id": "win_other"}}) is None
                # Non-mapping object with foreign context_key or window_id/account_id -> fail closed (None)
                assert guarded_globe(SimpleNamespace(context_key="private:win_other")) is None
                assert guarded_globe(SimpleNamespace(window_id="win_other", account_id="acct_other")) is None
                # Legitimate Cottage page_api.py envelope-less private call still succeeds
                res_ok_priv = guarded_globe(scope="private", role_id="companion")
                assert isinstance(res_ok_priv, dict) and "primary" in res_ok_priv
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_group_wishlist_pre_sanitization_globe_rev_story_arc_stale_weather_and_afterglow():
    from dataclasses import replace
    from datetime import timedelta
    from core.world_models import PlaceNode
    import core.story_arc_engine as arc_engine

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"enabled": True, "weather_sync_mode": "auto_match", "role_timezone_mode": "physical"},
            offline_weather_only=False,
        )
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                rid, world, presence, home_place = svc.resolve_active_context("companion")
                # Ensure world.default_city is Qingdao (Asia/Shanghai)
                world = replace(
                    world,
                    default_city={
                        "name": "青岛",
                        "region": "山东",
                        "lat": 36.0671,
                        "lng": 120.3826,
                        "timezone": "Asia/Shanghai",
                        "zoom": 13.0,
                    },
                )
                svc.storage.upsert_world(world)

                # First check normal indoor home in group mode: build_text_summary & get_atmospheric_window strip rooms & mood
                svc.storage.upsert_presence(
                    replace(presence, current_place_id=home_place.place_id, mood="shy", mood_label="害羞")
                )
                grp_sum_home = await svc.build_text_summary(scope="group")
                assert grp_sum_home["rooms"] == []
                assert grp_sum_home["indoor_space_name"] == ""
                assert grp_sum_home["room_id"] is None
                assert grp_sum_home["room_name"] == ""
                assert grp_sum_home["mood"] == ""
                assert grp_sum_home["mood_label"] == ""

                grp_win_home = await svc.get_atmospheric_window(scope="group")
                assert grp_win_home["room_id"] is None
                assert grp_win_home["room_name"] == ""
                assert grp_win_home["mood"] == ""
                assert grp_win_home["mood_label"] == ""

                # Move character to a secret Tokyo wishlist place and seed cached Tokyo weather (-2.4C 小雪)
                secret_wish = PlaceNode(
                    place_id="place_secret_wish_tokyo",
                    world_id=world.world_id,
                    name="东京秘密心愿咖啡馆",
                    city="东京",
                    region_name="东京都",
                    kind="wishlist",
                    indoor_or_outdoor="indoor",
                    lat=35.6762,
                    lng=139.6503,
                    timezone="Asia/Tokyo",
                )
                svc.storage.upsert_place(secret_wish)
                svc.storage.upsert_presence(
                    replace(
                        presence,
                        current_place_id=secret_wish.place_id,
                        current_lat=35.6762,
                        current_lng=139.6503,
                        mood="shy",
                        mood_label="害羞",
                    )
                )
                now = datetime.now(timezone.utc)
                tokyo_w = ws.WeatherInfo(
                    code="snow",
                    condition="小雪",
                    temperature_c=-2.4,
                    humidity_pct=82,
                    wind_kph=9.0,
                    icon="snow",
                    solar_phase="afternoon",
                    source="open-meteo",
                    fetched_at=now.isoformat(timespec="seconds"),
                    weather_code=71,
                )
                tokyo_key = svc._weather_cache_key(world, secret_wish, "Asia/Tokyo")
                svc.weather_service._store(tokyo_key, 35.6762, 139.6503, tokyo_w, now, svc.weather_service._generation)
                svc.weather_service.offline_only = True

                # Every group endpoint MUST mask wishlist place_id, coords, timezone AND cached Tokyo weather
                r_wx = await client.get("/api/weather/status?scope=group")
                assert r_wx.status == 200
                wx_d = (await r_wx.json())["data"]
                assert wx_d["map_city"] == ""
                assert wx_d["active_condition"] != "小雪"
                assert wx_d["active_temperature_c"] != -2.4

                r_st = await client.get("/api/state?scope=group")
                assert r_st.status == 200
                st_d = (await r_st.json())["data"]
                assert st_d["presence"]["current_place_id"] == ""
                assert st_d["scene_snapshot"]["place_id"] == ""
                assert st_d["scene_snapshot"]["timezone"] == ""
                assert st_d["scene_snapshot"]["weather"] == {}

                r_boot = await client.get("/api/bootstrap?scope=group")
                assert r_boot.status == 200
                boot_d = (await r_boot.json())["data"]
                assert boot_d["presence"]["current_place_id"] == ""
                assert boot_d["scene_snapshot"]["timezone"] == ""
                assert boot_d["scene_snapshot"]["weather"] == {}

                cb = CompanionBridge(svc)
                globe_grp = cb._build_cep_globe_telemetry_projection(scope_kind="group", role_id=rid)
                assert globe_grp["primary"]["lat"] == 36.0671
                assert globe_grp["primary"]["lon"] == 120.3826
                assert globe_grp["primary"]["tz"] == "Asia/Shanghai"
                assert "小雪" not in globe_grp["primary"]["weather"]

                live_grp = cb.get_live_location({"scope_kind": "group"})
                assert live_grp is not None
                assert live_grp["place_id"] == ""
                assert live_grp["latitude"] == 36.0671
                assert live_grp["timezone"] == "Asia/Shanghai"
                assert "place_secret_wish_tokyo" not in live_grp["discovered_place_ids"]
                assert live_grp["weather"]["condition"] != "小雪"

                grp_sum_wish = await svc.build_text_summary(scope="group")
                assert grp_sum_wish["place_id"] == ""
                assert grp_sum_wish["timezone"] == ""
                assert grp_sum_wish["weather"] == {}
                assert grp_sum_wish["mood"] == ""

                grp_win_wish = await svc.get_atmospheric_window(scope="group")
                assert grp_win_wish["place_id"] == ""
                assert grp_win_wish["timezone"] == "Asia/Shanghai"
                assert grp_win_wish["mood"] == ""

                # Globe cache revision tracks BOTH current_state_revision() and weather_service.revision
                rev_before = cb._globe_cache_revision()
                svc.weather_service.note_change()
                rev_after_wx = cb._globe_cache_revision()
                assert rev_after_wx[1] > rev_before[1]
                svc.storage.upsert_presence(
                    replace(presence, current_place_id=home_place.place_id)
                )
                rev_after_db = cb._globe_cache_revision()
                assert rev_after_db[0] > rev_after_wx[0]

                # get_atmospheric_window passes places_by_id into render_story_arc_line
                captured_kw: dict[str, Any] = {}
                orig_render = arc_engine.render_story_arc_line

                def _spy_render(*args, **kwargs):
                    captured_kw.update(kwargs)
                    return orig_render(*args, **kwargs)

                with patch("core.services.living_experience.render_story_arc_line", side_effect=_spy_render):
                    await svc.get_atmospheric_window(scope="private")
                assert isinstance(captured_kw.get("places_by_id"), dict)
                assert home_place.place_id in captured_kw["places_by_id"]

                # update_settings switching to auto_match warms weather via _resolve_place_weather_async
                warm_calls: list[str] = []

                async def _spy_resolve_weather(**kwargs):
                    warm_calls.append(str(kwargs.get("eff_tz") or ""))
                    return tokyo_w

                with patch.object(svc, "_resolve_place_weather_async", side_effect=_spy_resolve_weather):
                    await svc.update_settings({"weather_sync_mode": "auto_match"})
                    await asyncio.sleep(0.05)
                assert len(warm_calls) >= 1

                # open-meteo:stale_cache preserves original fetched_at while caching for retry backoff
                w_svc = ws.WeatherService(offline_only=False, ttl_seconds=600)
                t0 = datetime(2026, 12, 29, 8, 0, 0, tzinfo=timezone.utc)
                orig_real = ws.WeatherInfo(
                    code="rain",
                    condition="小雨",
                    temperature_c=12.0,
                    humidity_pct=75,
                    wind_kph=6.0,
                    icon="rain",
                    solar_phase="morning",
                    source="open-meteo",
                    fetched_at=t0.isoformat(timespec="seconds"),
                    weather_code=61,
                )
                w_svc._store("stale_k", 31.23, 121.47, orig_real, t0, w_svc._generation)
                t1 = t0 + timedelta(minutes=30)
                with patch.object(w_svc, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    stale_out = await w_svc.get_weather(
                        lat=31.23, lng=121.47, tz_name="Asia/Shanghai", cache_key="stale_k", now_utc=t1
                    )
                assert stale_out.source == "open-meteo:stale_cache"
                assert stale_out.fetched_at == t0.isoformat(timespec="seconds")
                assert w_svc._get_cached("stale_k", 31.23, 121.47, t1 + timedelta(seconds=10)) is not None

                # record_cep_v2_afterglow tracks async task in _cep_bg_tasks and falls back to _main_event_loop
                afterglow_hits: list[str] = []

                async def _async_afterglow(event_id, **kwargs):
                    await asyncio.sleep(0)
                    afterglow_hits.append(event_id)
                    return {"ok": True}

                svc.set_main_event_loop(asyncio.get_running_loop())
                async_host = SimpleNamespace(record_external_afterglow=_async_afterglow)
                cb._host_api = async_host
                cb._is_connected = True
                r_ag_loop = cb.record_cep_v2_afterglow(
                    event_id="ag_loop_1", kind="map_moment", summary="海风很轻", host_api=async_host
                )
                assert r_ag_loop["ok"] is True and r_ag_loop.get("scheduled") is True
                r_ag_thread = await asyncio.to_thread(
                    cb.record_cep_v2_afterglow,
                    event_id="ag_thread_2",
                    kind="map_moment",
                    summary="跨线程余温",
                    host_api=async_host,
                )
                assert r_ag_thread["ok"] is True and r_ag_thread.get("scheduled") is True
                await asyncio.sleep(0.05)
                assert "ag_loop_1" in afterglow_hits
                assert "ag_thread_2" in afterglow_hits
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_cep_context_kwarg_wishlist_visual_brief_scene_chat_weather_cache_and_fail_closed():
    from dataclasses import replace
    from datetime import timedelta
    import main as map_main
    from bridges.extension_window import ExtensionWindow, inspect_cep_request_scope
    from core.world_models import IndoorSpace, PlaceNode, RoomSpec

    # inspect_cep_request_scope fail-closed on non-str truthy values, nested scope.group_id, and kwargs["context"]
    assert inspect_cep_request_scope({"scope": ["group"]})["is_non_private"] is True
    assert inspect_cep_request_scope({"scope": 123})["is_non_private"] is True
    assert inspect_cep_request_scope({"scope": {"group_id": "g_nested"}})["is_non_private"] is True
    assert inspect_cep_request_scope(SimpleNamespace(scope=SimpleNamespace(group_id="g_attr")))["is_non_private"] is True
    ext_grp_info = inspect_cep_request_scope(
        None,
        extra={"context": SimpleNamespace(scope=SimpleNamespace(kind="group"), group_id="grp_999", window_id="win_grp")},
    )
    assert ext_grp_info["is_non_private"] is True and ext_grp_info["has_explicit_envelope"] is True
    ext_foreign_info = inspect_cep_request_scope(
        None,
        extra={"context": {"scope": "private", "window_id": "win_OTHER", "account_id": "acc_OTHER"}},
    )
    assert ext_foreign_info["is_non_private"] is False and ext_foreign_info["has_explicit_envelope"] is True

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"enabled": True, "enable_companion_bridge": True, "user_home_city": "上海", "user_home_lat": 31.23, "user_home_lng": 121.47},
            offline_weather_only=True,
        )
        try:
            rid, world, presence, _ = svc.resolve_active_context("companion")
            # Seed a private wishlist place with secret visual_brief AND a linked private indoor space
            secret_indoor = IndoorSpace(
                space_id="indoor_secret_wish",
                place_id="pl_secret_wish_priv",
                world_id=world.world_id,
                name="秘密二人海景别院",
                house_style="washitsu",
                rooms=[RoomSpec(room_id="rm_secret", name="秘密二人包厢", kind="living")],
            )
            svc.storage.upsert_indoor_space(secret_indoor)
            secret_wish = PlaceNode(
                place_id="pl_secret_wish_priv",
                world_id=world.world_id,
                name="秘密约会小岛",
                city="冲绳",
                region_name="冲绳县",
                kind="wishlist",
                indoor_or_outdoor="indoor",
                lat=26.2124,
                lng=127.6809,
                timezone="Asia/Tokyo",
                indoor_space_id="indoor_secret_wish",
                visual_brief="绝密二人纪念海滩",
                backdrop_key="secret_island",
                backdrop_url="https://example.invalid/secret.png",
                tags=["secret_date"],
            )
            svc.storage.upsert_place(secret_wish)
            svc.storage.upsert_presence(
                replace(
                    presence,
                    current_place_id=secret_wish.place_id,
                    room_id="rm_secret",
                    current_lat=26.2124,
                    current_lng=127.6809,
                    co_present=True,
                    presence_mode="co_present",
                )
            )

            # ExtensionWindow target() rejects non-private scope_kind / context_key from host
            class _ScopedHost:
                def __init__(self, target_override: dict[str, Any] | None = None):
                    self.target_override = target_override

                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target"],
                        "extension_data_capabilities": ["role_context.read"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_ctx_kw"

                def get_extension_target(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                    base = {
                        "ok": True,
                        "window_id": "win_priv_1",
                        "role_id": rid,
                        "user_id": "owner_1",
                        "account_id": "acct_1",
                        "authorization_version": "v1",
                        "platform": "qq",
                        "session_id": "sess_1",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_1",
                        "capabilities": ["role_context.read"],
                    }
                    if self.target_override:
                        base.update(self.target_override)
                    return base

            ew_bad_target = ExtensionWindow(
                _ScopedHost({"scope_kind": "group"}),
                plugin=SimpleNamespace(),
                primary_role=rid,
                active=lambda: True,
            )
            assert ew_bad_target.target()["ok"] is False

            ew = ExtensionWindow(_ScopedHost(), plugin=SimpleNamespace(), primary_role=rid, active=lambda: True)
            cb = CompanionBridge(svc)
            cb._host_api = ew
            cb._explicit_host_api = True
            cb._cep_mode = True
            guarded_globe = cb._guard_listener(ew, cb._get_cep_globe_telemetry, "role_context.read")

            # context= keyword argument with group context MUST downgrade to sanitized group telemetry
            res_kw_grp = guarded_globe(
                context=SimpleNamespace(scope=SimpleNamespace(kind="group"), group_id="grp_999", window_id="win_grp")
            )
            assert isinstance(res_kw_grp, dict)
            assert res_kw_grp["companion_peer"] is None
            assert res_kw_grp["primary"]["label"] == "旅途中"
            assert "秘密约会小岛" not in str(res_kw_grp)

            # context= keyword argument with foreign private window MUST fail closed (None)
            res_kw_foreign = guarded_globe(
                context={"scope": "private", "window_id": "win_OTHER", "account_id": "acc_OTHER"}
            )
            assert res_kw_foreign is None

            # Group get_live_location, get_scene_visual_brief & _get_cep_visual_brief NEVER leak visual_brief/indoor_space
            live_grp = cb.get_live_location({"scope": "group"}, scope="group")
            assert live_grp is not None
            for secret_tok in ("绝密二人纪念海滩", "秘密二人包厢", "秘密约会小岛", "washitsu"):
                assert secret_tok not in str(live_grp)

            vb_grp = cb.get_scene_visual_brief({"scope": "group"}, scope="group")
            assert vb_grp is not None
            for secret_tok in ("绝密二人纪念海滩", "秘密二人包厢", "秘密约会小岛", "washitsu"):
                assert secret_tok not in str(vb_grp)

            cep_vb_grp = cb._get_cep_visual_brief({"scope": "group"}, scope="group")
            assert cep_vb_grp is not None
            for secret_tok in ("绝密二人纪念海滩", "秘密二人包厢", "秘密约会小岛", "washitsu"):
                assert secret_tok not in str(cep_vb_grp)

            # _get_cep_context strips CJK-adjacent HH:MM timestamps cleanly
            with patch.object(
                cb,
                "_compute_location_state",
                return_value={
                    "is_group": True,
                    "snap": SimpleNamespace(solar_phase="afternoon", status="staying"),
                    "world": world,
                    "place": secret_wish,
                    "local_time_paren": "14:32",
                    "summary": "海滨广场，当地时间14:32，晴朗",
                    "prompt_ctx": {"place": "海滨广场", "local_time": "14:32"},
                },
            ):
                cep_ctx = cb._get_cep_context({"scope": "group"}, scope="group")
            assert cep_ctx is not None
            assert "14:32" not in cep_ctx["summary"]

            # Group scene_chat without explicit place_id at wishlist place NEVER leaks wishlist place_id
            seen_handler_payloads: list[dict[str, Any]] = []

            async def _fake_chat_handler(payload, snapshot):
                seen_handler_payloads.append(dict(payload))
                return {"reply": "正在路上哦。"}

            svc.attach_hooks(scene_chat_handler=_fake_chat_handler)
            chat_res = await svc.scene_chat({"scope": "group", "text": "你在哪"})
            assert seen_handler_payloads and seen_handler_payloads[0]["place_id"] == ""
            assert chat_res["user_message"]["place_id"] == ""
            assert chat_res["reply_message"]["place_id"] == ""

            # Group get_atmospheric_window redacts ambient_soundscape
            with patch.object(
                svc,
                "get_ambient_soundscape",
                return_value={"playing": True, "track": "rain", "track_label": "雨声", "updated_at": "2026-12-29"},
            ):
                win_grp = await svc.get_atmospheric_window(scope="group")
            assert win_grp["ambient_soundscape"]["playing"] is False
            assert win_grp["ambient_soundscape"]["track"] == "mute"

            # WeatherService._store never lets offline fallback suppress real open-meteo, and bool temps are rejected
            w_svc = ws.WeatherService(offline_only=False, ttl_seconds=1200)
            t_obs = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
            t_fb = t_obs + timedelta(minutes=4, seconds=30)
            t_fetch = t_obs + timedelta(minutes=5)
            fb_w = ws.WeatherInfo(
                code="clear", condition="离线晴", temperature_c=16.0, humidity_pct=50, wind_kph=5.0,
                icon="sun", solar_phase="morning", source="fallback", fetched_at=t_fb.isoformat(timespec="seconds"), weather_code=0,
            )
            real_w = ws.WeatherInfo(
                code="rain", condition="中雨", temperature_c=9.5, humidity_pct=88, wind_kph=14.0,
                icon="rain", solar_phase="morning", source="open-meteo", fetched_at=t_obs.isoformat(timespec="seconds"), weather_code=63,
            )
            w_svc._store("fb_vs_real", 31.23, 121.47, fb_w, t_fb, w_svc._generation, retry_soon=True)
            stored_real = w_svc._store("fb_vs_real", 31.23, 121.47, real_w, t_fetch, w_svc._generation)
            assert stored_real.source == "open-meteo" and stored_real.temperature_c == 9.5

            assert ws.weather_info_from_host_snapshot({"temperature_c": True, "location_name": "上海"}, place_city="上海") is None
            assert ws.weather_info_from_host_snapshot({"temperature_c": False, "location_name": "上海"}, place_city="上海") is None
            d_bool = ws.diagnose_host_weather_match({"temperature_c": True, "location_name": "上海"}, place_city="上海")
            assert d_bool["matched"] is False and d_bool["code"] == "invalid_payload"

            # Dashboard multipart form read exception fails closed to group scope
            bad_form_req = SimpleNamespace(form=AsyncMock(side_effect=RuntimeError("corrupt multipart")))
            up_err = await map_main._dashboard_read_multipart(bad_form_req, ("file",), 1024)
            assert up_err.fields.get("scope") == "group"

            # build_room_sync_payload fails closed when _room_sync_status_fn raises (ignores stale stored revision)
            svc.storage.save_setting(f"cottage_revision:owner_1:{rid}:{world.world_id}:indoor_secret_wish", 9)
            svc.attach_hooks(
                room_sync_status_fn=lambda _rid: (_ for _ in ()).throw(RuntimeError("probe boom")),
                memory_target_fn=lambda **_kw: {"ok": True, "user_id": "owner_1", "role_id": rid},
            )
            rs = svc.build_room_sync_payload(role_id=rid, world_id=world.world_id)
            assert rs["confirmed"] is False and rs["synced"] is False and rs["revision"] == 0
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_starlette_packs_import_hpp_sse_wishlist_worlds_soundscape_force_refresh_and_globe_time():
    from dataclasses import replace
    from datetime import timedelta
    from starlette.datastructures import FormData as StarletteFormData
    import main as map_main
    from bridges.extension_window import ExtensionWindow
    from core.public_scope import public_snapshot
    from core.world_models import PlaceNode, World
    from transport import http_router as router_mod

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"enabled": True, "user_home_city": "上海", "user_home_lat": 31.23, "user_home_lng": 121.47, "user_home_timezone": "Asia/Shanghai"},
            offline_weather_only=False,
        )
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                rid, world, presence, _ = svc.resolve_active_context("companion")

                # Starlette FormData duplicate scope=(group, private) on Dashboard POST /api/packs/import -> HTTP 403
                starlette_fd = StarletteFormData([("scope", "group"), ("scope", "private"), ("pack_id", "evil_pack")])
                fake_dash_req = SimpleNamespace(
                    method="POST",
                    headers={"Content-Type": "multipart/form-data; boundary=xyz"},
                    query={},
                    form=AsyncMock(return_value=starlette_fd),
                    files={},
                )
                plugin_stub = map_main.MapCompanionPlugin.__new__(map_main.MapCompanionPlugin)
                with patch.object(map_main, "_active_dashboard_request", return_value=fake_dash_req):
                    nreq = plugin_stub._build_dashboard_request({})
                spec_import = next((r for r in router_mod.ROUTES if r.handler == "packs_import"), None)
                assert spec_import is not None
                res_imp = await router_mod.dispatch_route(spec_import, server._router_ctx, nreq)
                assert res_imp.status == 403

                # Seed a second private world + a Paris wishlist place
                second_world = World(world_id="world_secret_second", role_id=rid, name="私密隐藏世界", mode="real")
                svc.storage.upsert_world(second_world)
                paris_wish = PlaceNode(
                    place_id="pl_secret_paris_wish",
                    world_id=world.world_id,
                    name="巴黎秘密书店",
                    city="巴黎",
                    region_name="法兰西岛",
                    kind="wishlist",
                    indoor_or_outdoor="indoor",
                    lat=48.8566,
                    lng=2.3522,
                    timezone="Europe/Paris",
                )
                svc.storage.upsert_place(paris_wish)
                wish_pres = replace(
                    presence,
                    current_place_id=paris_wish.place_id,
                    current_lat=48.8566,
                    current_lng=2.3522,
                    co_present=True,
                    presence_mode="co_present",
                )
                svc.storage.upsert_presence(wish_pres)

                # Live SSE/WS events without scene_snapshot mask wishlist current_place_id
                san_pres_ev = svc.sanitize_event_for_scope(
                    "presence_updated",
                    {"world_id": world.world_id, "role_id": rid, "presence": wish_pres.to_dict()},
                    scope_kind="group",
                )
                assert san_pres_ev is not None
                assert san_pres_ev["presence"]["current_place_id"] == ""

                # public_snapshot masks unsanitized private wishlist scene_snapshot completely
                pub_wish_snap = public_snapshot(
                    {
                        "place_id": "pl_secret_paris_wish",
                        "place_name": "巴黎秘密书店",
                        "place_kind": "wishlist",
                        "city": "巴黎",
                        "region": "法兰西岛",
                        "indoor_or_outdoor": "indoor",
                        "has_indoor_floorplan": True,
                        "indoor_space_id": "sp_paris",
                        "timezone": "Europe/Paris",
                        "local_time_label": "03:15 CET",
                        "local_hour": 3,
                        "solar_phase": "night",
                        "status": "staying",
                        "weather": {"condition": "中雨", "weather_code": 63, "temperature_c": 7.3, "solar_phase": "night"},
                    }
                )
                assert pub_wish_snap["place_id"] == ""
                assert pub_wish_snap["place_kind"] == ""
                assert pub_wish_snap["has_indoor_floorplan"] is False
                assert pub_wish_snap["timezone"] == ""
                assert pub_wish_snap["local_time_label"] == ""
                assert pub_wish_snap["local_hour"] is None
                assert pub_wish_snap["weather"] == {}

                # get_bootstrap(group) & get_state(group) redact ambient_soundscape; GET /api/worlds?scope=group projects public_world
                with patch.object(
                    svc,
                    "get_ambient_soundscape",
                    return_value={"playing": True, "track": "rain_night", "track_label": "深夜细雨", "updated_at": "2026-12-29"},
                ):
                    svc.weather_service.offline_only = True
                    boot_g = await svc.get_bootstrap(scope="group")
                    state_g = await svc.get_state(scope="group")
                assert boot_g["ambient_soundscape"]["playing"] is False and boot_g["ambient_soundscape"]["track"] == "mute"
                assert state_g["ambient_soundscape"]["playing"] is False and state_g["ambient_soundscape"]["track"] == "mute"

                r_worlds = await client.get("/api/worlds?scope=group")
                assert r_worlds.status == 200
                w_list = (await r_worlds.json())["data"]["worlds"]
                assert len(w_list) == 1
                assert w_list[0]["world_id"] == world.world_id
                assert "world_canon" not in w_list[0] and "default_city" not in w_list[0]

                # get_weather(force_refresh=True) & sync_weather_now preserve _last_real_cache on transient failure
                w_svc = ws.WeatherService(offline_only=False, ttl_seconds=1200)
                t0 = datetime(2026, 12, 29, 9, 0, 0, tzinfo=timezone.utc)
                real_rain = ws.WeatherInfo(
                    code="rain", condition="中雨", temperature_c=11.5, humidity_pct=85, wind_kph=12.0,
                    icon="rain", solar_phase="morning", source="open-meteo", fetched_at=t0.isoformat(timespec="seconds"), weather_code=63,
                )
                w_svc._store("force_k", 31.23, 121.47, real_rain, t0, w_svc._generation)
                t1 = t0 + timedelta(minutes=5)
                with patch.object(w_svc, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 300.0))):
                    out_fr = await w_svc.get_weather(
                        lat=31.23, lng=121.47, tz_name="Asia/Shanghai", cache_key="force_k", now_utc=t1, force_refresh=True
                    )
                assert out_fr.source == "open-meteo:stale_cache"
                assert out_fr.temperature_c == 11.5 and out_fr.condition == "中雨"

                # invalidate_active_cache clears hot _cache while retaining _last_real_cache
                w_svc.invalidate_active_cache()
                assert w_svc._get_cached("force_k", 31.23, 121.47, t1) is None
                assert w_svc._get_recent_real_cached("force_k", 31.23, 121.47, t1) is not None

                # _store blocks synthetic fallback from overwriting still-fresh real open-meteo cache
                w_svc._store("fresh_k", 31.23, 121.47, real_rain, t0, w_svc._generation)
                fb_fake = ws.WeatherInfo(
                    code="cloudy", condition="假多云", temperature_c=13.5, humidity_pct=60, wind_kph=5.0,
                    icon="cloud", solar_phase="morning", source="fallback", fetched_at=t1.isoformat(timespec="seconds"), weather_code=3,
                )
                kept = w_svc._store("fresh_k", 31.23, 121.47, fb_fake, t1, w_svc._generation)
                assert kept.source == "open-meteo" and kept.temperature_c == 11.5

                # get_local_time_info includes "hhmm" & 3D globe companion_peer["local_time"] is non-empty
                lt = ws.get_local_time_info("Asia/Shanghai", t0)
                assert lt["hhmm"] == "17:00"
                cb = CompanionBridge(svc)
                proj_priv = cb._build_cep_globe_telemetry_projection(scope_kind="private", role_id=rid)
                if proj_priv.get("companion_peer") is not None:
                    assert len(proj_priv["companion_peer"]["local_time"]) == 5 and ":" in proj_priv["companion_peer"]["local_time"]

                # _dispatch_cep_result schedules coroutine cleanly on running loop without RuntimeWarning
                dispatched_ran: list[bool] = []

                async def _cep_coro():
                    await asyncio.sleep(0)
                    dispatched_ran.append(True)
                    return {"ok": True}

                dispatched = cb._dispatch_cep_result(_cep_coro())
                assert isinstance(dispatched, asyncio.Task)
                await dispatched
                assert dispatched_ran == [True]

                # _put_globe_cache bounds _globe_telemetry_cache size <= 32
                for idx in range(45):
                    cb._put_globe_cache(("private", f"role_{idx}", ""), float(idx), (1, 1), {"idx": idx})
                assert len(cb._globe_telemetry_cache) <= 32

                # ExtensionWindow.target uses clean_uid (incl. fallback_uid retry) in identity_conflict check
                class _MismatchRetryHost:
                    def capabilities(self) -> dict[str, Any]:
                        return {
                            "cep_v2_primitives": ["register_extension", "get_extension_target"],
                            "extension_data_capabilities": ["role_context.read"],
                        }

                    def register_extension(self, extension_id: str, **_kw: Any) -> str:
                        return "tok_retry"

                    def get_extension_target(self, *_a: Any, user_id: str = "", **_kw: Any) -> dict[str, Any]:
                        if not user_id:
                            return {"ok": False, "reason": "ambiguous_target"}
                        return {
                            "ok": True,
                            "window_id": "win_1",
                            "role_id": rid,
                            "user_id": "different_owner_id",
                            "account_id": "acct_1",
                            "authorization_version": "v1",
                            "platform": "qq",
                            "session_id": "s1",
                            "owner_bot_id": "b1",
                            "persona_id": "p1",
                            "capabilities": ["role_context.read"],
                        }

                ew_mm = ExtensionWindow(
                    _MismatchRetryHost(),
                    plugin=SimpleNamespace(),
                    primary_role=rid,
                    active=lambda: True,
                    default_user_id_fn=lambda: "expected_owner_id",
                )
                mm_res = ew_mm.target()
                assert mm_res["ok"] is False and mm_res["reason"] == "identity_conflict"
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_wishlist_transit_diary_starlette_uploadfile_cross_city_cache_and_form_gate():
    from dataclasses import replace
    from datetime import timedelta
    from io import BytesIO
    from starlette.datastructures import FormData as StarletteFormData, UploadFile as StarletteUploadFile
    import main as map_main
    from core.world_models import JourneyLog, PlaceNode
    from transport.pack_upload import dashboard_parts, spool_pack

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            data_dir=Path(td),
            config={"enabled": True, "weather_sync_mode": "follow_companion", "user_home_city": "上海", "user_home_lat": 31.23, "user_home_lng": 121.47},
            offline_weather_only=True,
        )
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                rid, world, presence, home_place = svc.resolve_active_context("companion")
                secret_beach = PlaceNode(
                    place_id="w_secret_beach",
                    world_id=world.world_id,
                    name="秘密约会海滩",
                    city="三亚",
                    region_name="海南",
                    kind="wishlist",
                    indoor_or_outdoor="outdoor",
                    lat=18.2528,
                    lng=109.5119,
                    timezone="Asia/Shanghai",
                )
                svc.storage.upsert_place(secret_beach)

                # Commuting TO wishlist place: ZERO group surface or SSE/WS event may leak wishlist name/city/id
                to_wish_transit = {
                    "mode": "flight",
                    "mode_label": "航班",
                    "from_place_id": home_place.place_id,
                    "from_place_name": home_place.name,
                    "to_place_id": secret_beach.place_id,
                    "to_place_name": secret_beach.name,
                    "to_city": secret_beach.city,
                    "progress": 0.15,
                    "eta_minutes": 180,
                }
                pres_to_wish = replace(
                    presence,
                    current_place_id=home_place.place_id,
                    state="commuting",
                    transit=to_wish_transit,
                )
                svc.storage.upsert_presence(pres_to_wish)

                cb = CompanionBridge(svc)
                surfaces_to_wish = [
                    await (await client.get("/api/bootstrap?scope=group")).json(),
                    await (await client.get("/api/state?scope=group")).json(),
                    await (await client.get("/api/window/now?scope=group")).json(),
                    await (await client.get("/api/companion/text-summary?scope=group")).json(),
                    cb._get_cep_globe_telemetry(scope="group", role_id=rid),
                    cb._get_cep_context({"scope": "group"}, scope="group"),
                    cb.get_live_location({"scope": "group"}, scope="group"),
                ]
                priv_snap_commute = await svc._build_snapshot_async(
                    world=world, presence=pres_to_wish, place=home_place, scope_kind="private"
                )
                san_commute_ev = svc.sanitize_event_for_scope(
                    "scene_update",
                    {"world_id": world.world_id, "role_id": rid, "presence": pres_to_wish.to_dict(), "scene_snapshot": priv_snap_commute.to_dict()},
                    scope_kind="group",
                )
                surfaces_to_wish.append(san_commute_ev)
                for surf in surfaces_to_wish:
                    blob = str(surf)
                    for secret_tok in ("秘密约会海滩", "三亚", "w_secret_beach"):
                        assert secret_tok not in blob

                # Commuting FROM wishlist place: ZERO group surface may leak origin wishlist name/id
                from_wish_transit = {
                    "mode": "walk",
                    "mode_label": "步行",
                    "from_place_id": secret_beach.place_id,
                    "from_place_name": secret_beach.name,
                    "to_place_id": home_place.place_id,
                    "to_place_name": home_place.name,
                    "progress": 0.25,
                    "eta_minutes": 18,
                }
                pres_from_wish = replace(
                    presence,
                    current_place_id=secret_beach.place_id,
                    state="commuting",
                    transit=from_wish_transit,
                )
                svc.storage.upsert_presence(pres_from_wish)
                for surf in (
                    cb._get_cep_context({"scope": "group"}, scope="group"),
                    cb.get_live_location({"scope": "group"}, scope="group"),
                ):
                    blob = str(surf)
                    for secret_tok in ("秘密约会海滩", "三亚", "w_secret_beach"):
                        assert secret_tok not in blob

                # Wishlist arrival saves JourneyLog as private_pair & group text-summary filters legacy public wishlist logs too
                svc.storage.upsert_presence(pres_to_wish)
                await svc.arrive_travel({"role_id": rid, "world_id": world.world_id, "scope": "private"})
                all_logs = svc.storage.list_journey_logs(world.world_id, limit=10, include_private=True)
                wish_logs = [lg for lg in all_logs if lg.place_id == secret_beach.place_id]
                assert wish_logs and all(lg.visibility == "private_pair" for lg in wish_logs)

                # Simulate legacy DB containing an old visibility="public" wishlist JourneyLog
                svc.storage.add_journey_log(
                    JourneyLog(
                        log_id="log_legacy_public_wish",
                        role_id=rid,
                        world_id=world.world_id,
                        place_id=secret_beach.place_id,
                        place_name=secret_beach.name,
                        arrived_at="2026-12-28T10:00:00+00:00",
                        day_offset=0,
                        time_label="18:00",
                        summary="经航班抵达秘密约会海滩",
                        weather_summary="晴 26°C",
                        slice_text="",
                        mode="flight",
                        visibility="public",
                    )
                )
                grp_sum = await svc.build_text_summary(scope="group")
                assert all(item["place_id"] != secret_beach.place_id for item in grp_sum["recent_diary"])
                assert "秘密约会海滩" not in str(grp_sum["recent_diary"])

                # Real Starlette FormData + UploadFile binary streaming works in both dashboard_parts & _dashboard_read_multipart
                zip_bytes = b"PK\x03\x04fakezippayload"
                fd_pack = StarletteFormData([
                    ("pack_id", "demo_pack"),
                    ("file", StarletteUploadFile(BytesIO(zip_bytes), filename="pack.zip")),
                ])
                req_pack = SimpleNamespace(form=AsyncMock(return_value=fd_pack))
                spooled = await spool_pack(dashboard_parts(req_pack), ("file", "pack"), 1024 * 1024, Path(td) / "spool")
                assert spooled.found is True and spooled.filename == "pack.zip"
                assert spooled.fields == {"pack_id": "demo_pack"}
                assert spooled.spool_path is not None and spooled.spool_path.read_bytes() == zip_bytes
                spooled.spool_path.unlink(missing_ok=True)

                png_bytes = b"\x89PNG\r\n\x1a\nstarlette_avatar_bytes"
                fd_av = StarletteFormData([
                    ("role_id", "companion"),
                    ("file", StarletteUploadFile(BytesIO(png_bytes), filename="av.png")),
                ])
                req_av = SimpleNamespace(form=AsyncMock(return_value=fd_av))  # Note: NO .files attr (real Starlette!)
                up_av = await map_main._dashboard_read_multipart(req_av, ("file", "avatar"), 1024 * 1024)
                assert up_av.found is True and up_av.filename == "av.png" and up_av.data == png_bytes
                assert up_av.fields == {"role_id": "companion"}

                # Hostile UploadFile under "scope" field fails closed to scope="group"
                fd_hostile = StarletteFormData([
                    ("scope", StarletteUploadFile(BytesIO(b"private"), filename="s.txt")),
                    ("file", StarletteUploadFile(BytesIO(png_bytes), filename="av.png")),
                ])
                up_hostile = await map_main._dashboard_read_multipart(SimpleNamespace(form=AsyncMock(return_value=fd_hostile)), ("file",), 1024)
                assert up_hostile.fields.get("scope") == "group"

                # WeatherService._store blocks cross-location cache poisoning after >15km coordinate move
                w_svc = ws.WeatherService(offline_only=False, ttl_seconds=1200)
                t0 = datetime(2026, 12, 29, 9, 0, 0, tzinfo=timezone.utc)
                zurich_snow = ws.WeatherInfo(
                    code="snow", condition="大雪", temperature_c=-3.5, humidity_pct=90, wind_kph=15.0,
                    icon="snow", solar_phase="morning", source="open-meteo", fetched_at=t0.isoformat(timespec="seconds"), weather_code=75,
                )
                w_svc._store("shared_k", 47.37, 8.54, zurich_snow, t0, w_svc._generation)
                with patch.object(w_svc, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    tokyo_out = await w_svc.get_weather(
                        lat=35.68, lng=139.65, tz_name="Asia/Tokyo", city="Tokyo",
                        cache_key="shared_k", now_utc=t0 + timedelta(minutes=2), force_refresh=True,
                    )
                assert tokyo_out.source == "fallback" and tokyo_out.condition != "大雪"

                # application/x-www-form-urlencoded returns HTTP 403 unconditionally, including accepts_multipart=True routes
                for mp_path in ("/api/avatar/upload", "/api/avatar/user", "/api/vision/snapshot", "/api/packs/import"):
                    r_form = await client.post(
                        mp_path,
                        data="scope=group",
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    assert r_form.status == 403, f"Expected 403 for urlencoded POST {mp_path}, got {r_form.status}"

                # sync_weather_now rejects invalid explicit mode with HTTP 400 and preserves existing mode
                r_bad_mode = await client.post("/api/weather/sync", json={"mode": "follow_comp"})
                assert r_bad_mode.status == 400
                assert svc._effective_weather_sync_mode() == "follow_companion"

                # _read_window_room / _update_window_style safely discard awaitables without RuntimeWarning
                async def _async_room_sync(*_a, **_kw):
                    return {"ok": True}

                fake_async_api = SimpleNamespace(sync_room_state=_async_room_sync, current=lambda _g: True)
                fake_grant = {"map_role_id": rid, "role_id": rid, "user_id": "u1", "authorization_version": "v1", "capabilities": ("room_state.sync",)}
                assert cb._read_window_room(fake_async_api, fake_grant) is None
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_globe_multi_user_isolation_zero_nplus1_replay_stale_weather_mode_switch_and_wishlist_media():
    """Verify multi-user globe isolation, zero N+1 replay DB lookups, stale cache retention on mode switch, wishlist media defense, and per-key weather epoch."""
    import json
    from dataclasses import replace as _dc_replace
    from datetime import timedelta
    from core.services.role_scope import current_scope
    from core.world_models import PhotoPin, PlaceMemory, PlaceNode

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"weather_sync_mode": "auto_match"})
        try:
            rid, world, presence, pub_place = svc.resolve_active_context("companion")

            # 1) Multi-user CEP v2 3D globe telemetry isolation via grant["user_id"] and request["user_id"]
            class _MultiUserHost:
                def capabilities(self) -> dict[str, Any]:
                    return {
                        "cep_v2_primitives": ["register_extension", "get_extension_target", "get_extension_window"],
                        "extension_data_capabilities": ["role_context.read", "external_state.write"],
                    }

                def register_extension(self, extension_id: str, **_kw: Any) -> str:
                    return "tok_multi_user"

                def get_extension_target(self, *, role_id: str | None = None, user_id: str | None = None, **_kw: Any) -> dict[str, Any]:
                    uid = str(user_id or "owner_default")
                    return {
                        "ok": True,
                        "window_id": f"w_{uid}",
                        "account_id": f"acc_{uid}",
                        "user_id": uid,
                        "authorization_version": "v1",
                        "platform": "aiocqhttp",
                        "session_id": f"sess_{uid}",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_shared",
                        "role_id": str(role_id or rid),
                        "capabilities": ["role_context.read", "external_state.write"],
                    }

                def get_extension_window(self, window_id: str, **_kw: Any) -> dict[str, Any]:
                    uid = window_id.removeprefix("w_")
                    return {
                        "ok": True,
                        "window_id": window_id,
                        "account_id": f"acc_{uid}",
                        "user_id": uid,
                        "authorization_version": "v1",
                        "platform": "aiocqhttp",
                        "session_id": f"sess_{uid}",
                        "owner_bot_id": "bot_1",
                        "persona_id": "persona_shared",
                        "role_id": rid,
                        "capabilities": ["role_context.read", "external_state.write"],
                    }

            win = ExtensionWindow(_MultiUserHost(), plugin=SimpleNamespace(), primary_role=rid, active=lambda: True)
            bridge = CompanionBridge(svc)
            bridge._host_api = win
            bridge._explicit_host_api = True
            bridge._cep_mode = True

            seen_scopes: list[tuple[str, str]] = []
            orig_build_proj = bridge._build_cep_globe_telemetry_projection

            def _spy_build_proj(*, scope_kind: str, role_id: str | None, user_id: str = "", skip_host_reentry: bool = True):
                seen_scopes.append((scope_kind, user_id))
                out = orig_build_proj(scope_kind=scope_kind, role_id=role_id, user_id=user_id, skip_host_reentry=skip_host_reentry)
                if scope_kind == "private":
                    out["companion_peer"] = {"city": f"City_{user_id}", "lat": 31.0 if user_id == "user_A" else 48.8, "lng": 121.0}
                return out

            bridge._build_cep_globe_telemetry_projection = _spy_build_proj  # type: ignore[method-assign]
            guarded = bridge._guard_listener(win, bridge._get_cep_globe_telemetry, "role_context.read")

            # Envelope calls without redundant user_id kwarg MUST isolate user_A vs user_B
            env_a = {"scope": "private", "window_id": "w_user_A", "role_id": rid, "user_id": "user_A", "account_id": "acc_user_A", "authorization_version": "v1"}
            env_b = {"scope": "private", "window_id": "w_user_B", "role_id": rid, "user_id": "user_B", "account_id": "acc_user_B", "authorization_version": "v1"}
            res_a = guarded(env_a)
            res_b = guarded(env_b)
            assert res_a["companion_peer"]["city"] == "City_user_A"
            assert res_b["companion_peer"]["city"] == "City_user_B"
            assert ("private", rid, "user_A") in bridge._globe_telemetry_cache
            assert ("private", rid, "user_B") in bridge._globe_telemetry_cache
            assert ("private", rid, "") not in bridge._globe_telemetry_cache

            # Windowless private call binds grant["user_id"] from api.target()
            res_winless = guarded(scope="private", role_id=rid)
            assert res_winless["companion_peer"]["city"] == "City_owner_default"
            assert ("private", rid, "owner_default") in bridge._globe_telemetry_cache

            # Direct non-ExtensionWindow call extracts request["user_id"] into cache key & bind_scope
            bound_observed: list[tuple[str, str]] = []
            bridge._build_cep_globe_telemetry_projection = orig_build_proj  # type: ignore[method-assign]
            orig_resolve = svc.resolve_active_context

            def _capture_scope_resolve(*a, **kw):
                bound_observed.append(current_scope())
                return orig_resolve(*a, **kw)

            with patch.object(svc, "resolve_active_context", side_effect=_capture_scope_resolve):
                bridge._get_cep_globe_telemetry({"scope": "private", "user_id": "user_direct_req", "role_id": rid})
            assert ("private", rid, "user_direct_req") in bridge._globe_telemetry_cache
            assert any(u == "user_direct_req" for u, _ in bound_observed)

            # Group call MUST drop any user_id and return companion_peer=None
            res_grp = guarded({"scope": "group", "user_id": "user_A", "role_id": rid}, user_id="user_A")
            assert res_grp["companion_peer"] is None
            assert ("group", rid, "") in bridge._globe_telemetry_cache
            assert ("group", rid, "user_A") not in bridge._globe_telemetry_cache

            # 2) Zero N+1 sync SQLite lookups during group WS/SSE replay of non-wishlist events
            other_pub = PlaceNode(
                place_id="p_public_dest",
                world_id=world.world_id,
                name="公共公园",
                city="上海",
                kind="landmark",
                lat=31.23,
                lng=121.48,
            )
            svc.storage.upsert_place(other_pub)
            tick_payload = svc._event_payload(
                "presence_tick",
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "presence": {
                        "world_id": world.world_id,
                        "role_id": rid,
                        "current_place_id": pub_place.place_id,
                        "state": "commuting",
                        "transit": {"from_place_id": pub_place.place_id, "to_place_id": other_pub.place_id},
                    },
                },
            )
            assert "_is_wishlist_place" in tick_payload and tick_payload["_is_wishlist_place"] is False
            get_place_calls = 0
            orig_get_place = svc.storage.get_place

            def _counting_get_place(*a, **kw):
                nonlocal get_place_calls
                get_place_calls += 1
                return orig_get_place(*a, **kw)

            with patch.object(svc.storage, "get_place", side_effect=_counting_get_place):
                for _ in range(10):
                    g_ev = svc.sanitize_event_for_scope("presence_tick", tick_payload, scope_kind="group")
                    assert g_ev is not None and "_is_wishlist_place" not in g_ev
                p_ev = svc.sanitize_event_for_scope("presence_tick", tick_payload, scope_kind="private")
                assert p_ev is not None and "_is_wishlist_place" not in p_ev
            assert get_place_calls == 0

            # 3) Switching weather_sync_mode retains _last_real_cache for transient Open-Meteo failover
            t_now = datetime.now(timezone.utc)
            eff_tz = svc._resolve_role_display_timezone(pub_place)
            ck = svc._weather_cache_key(world, pub_place, eff_tz)
            real_obs = ws.WeatherInfo(
                code="rain",
                condition="小雨",
                temperature_c=19.5,
                humidity_pct=78,
                wind_kph=9.0,
                icon="rain",
                solar_phase="day",
                source="open-meteo",
                fetched_at=(t_now - timedelta(minutes=5)).isoformat(timespec="seconds"),
                weather_code=61,
            )
            svc.weather_service._store(ck, pub_place.lat, pub_place.lng, real_obs, t_now, svc.weather_service._generation)
            with patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                sync_out = await svc.sync_weather_now(role_id=rid, mode="open_meteo_only")
            assert sync_out["weather"]["source"] == "open-meteo:stale_cache"
            assert sync_out["weather"]["weather_code"] == 61

            # 4) Wishlist media/memory write clamping + group defense-in-depth across bootstrap/scene/photos/events
            wish = PlaceNode(
                place_id="p_wish_media",
                world_id=world.world_id,
                name="秘密星空阁",
                city="极秘城市",
                kind="wishlist",
                lat=46.55,
                lng=7.98,
            )
            svc.storage.upsert_place(wish)

            # Write-side clamping: explicit visibility="public" on wishlist MUST downgrade to "private_pair"
            pin_res = svc.pin_photo(
                {
                    "role_id": rid,
                    "place_id": wish.place_id,
                    "caption": "秘密照片",
                    "thumb_ref": "data:image/png;base64,iVBORw0KGgo=",
                    "visibility": "public",
                },
            )
            assert pin_res["pin"]["visibility"] == "private_pair"
            mem_res = svc.add_memory(
                {
                    "role_id": rid,
                    "place_id": wish.place_id,
                    "title": "秘密约定",
                    "content": "只有我们知道的约定",
                    "visibility": "public",
                },
            )
            assert mem_res["memory"]["visibility"] == "private_pair"

            # Seed legacy public rows directly in SQLite to verify read-side group defense-in-depth
            svc.storage.add_photo_pin(
                PhotoPin(
                    pin_id="pin_legacy_wish_pub",
                    role_id=rid,
                    world_id=world.world_id,
                    place_id=wish.place_id,
                    caption="遗留心愿单公开照片",
                    thumb_ref="data:image/png;base64,iVBORw0KGgo=",
                    visibility="public",
                )
            )
            svc.storage.add_place_memory(
                PlaceMemory(
                    memory_id="mem_legacy_wish_pub",
                    role_id=rid,
                    world_id=world.world_id,
                    place_id=wish.place_id,
                    title="遗留心愿单公开记忆",
                    content="不应出现在群聊",
                    visibility="public",
                )
            )
            # Legacy wishlist photo_pinned event is also dropped in group scope
            wish_pin_ev = svc._event_payload(
                "photo_pinned",
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "pin": {"pin_id": "pin_legacy_wish_pub", "world_id": world.world_id, "place_id": wish.place_id, "visibility": "public"},
                },
            )
            assert wish_pin_ev.get("_is_wishlist_place") is True
            assert svc.sanitize_event_for_scope("photo_pinned", wish_pin_ev, scope_kind="group") is None

            # Move role onto wishlist place and turn on ambient soundscape
            svc.storage.upsert_presence(_dc_replace(presence, current_place_id=wish.place_id, state="staying", transit=None))
            svc._ambient_soundscape[(rid, world.world_id)] = {
                "playing": True,
                "track": "rain",
                "track_label": "雨声",
                "updated_at": "2026-12-29T10:00:00+00:00",
            }

            with (
                patch.object(svc.geo_gateway, "aget_engine_status", AsyncMock(return_value={})),
                patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))),
            ):
                boot_g = await svc.get_bootstrap(role_id=rid, scope="group")
                scene_g = await svc.get_scene(role_id=rid, scope="group")
            assert not any(p.get("place_id") == wish.place_id for p in (boot_g.get("photo_pins") or []))
            assert not any(m.get("place_id") == wish.place_id for m in (boot_g.get("place_memories") or []))

            assert scene_g.get("place_photos") == []
            assert scene_g.get("place_memories") == []
            assert scene_g.get("place_logs") == []
            assert (scene_g.get("ambient_soundscape") or {}).get("playing") is False
            assert (scene_g.get("ambient_soundscape") or {}).get("track") == "mute"
            assert "秘密星空阁" not in json.dumps(scene_g, ensure_ascii=False)
            assert "极秘城市" not in json.dumps(scene_g, ensure_ascii=False)

            photos_all_g = svc.list_unified_photos(role_id=rid, scope="group")
            assert not any(p.get("place_id") == wish.place_id for p in (photos_all_g.get("photos") or []))
            photos_wish_g = svc.list_unified_photos(role_id=rid, place_id=wish.place_id, scope="group")
            assert photos_wish_g.get("photos") == []

            # 5) WeatherService per-key monotonic epoch blocks slow stale cross-city fetch from overwriting newer force_refresh
            w_race = ws.WeatherService(offline_only=False, ttl_seconds=1200)
            t_race = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
            zurich_gate = asyncio.Event()
            zurich_started = asyncio.Event()

            async def _race_fetch(lat: float, lng: float, solar_phase: str, *, generation: int, now: datetime | None = None):
                if abs(lat - 47.37) < 0.5:
                    zurich_started.set()
                    await zurich_gate.wait()
                    return (
                        ws.WeatherInfo(
                            code="snow", condition="大雪", temperature_c=-4.0, humidity_pct=90, wind_kph=12.0,
                            icon="snow", solar_phase=solar_phase, source="open-meteo",
                            fetched_at=(t_race + timedelta(seconds=1)).isoformat(timespec="seconds"), weather_code=75,
                        ),
                        0.0,
                    )
                return (
                    ws.WeatherInfo(
                        code="clear", condition="晴", temperature_c=14.0, humidity_pct=45, wind_kph=6.0,
                        icon="sun", solar_phase=solar_phase, source="open-meteo",
                        fetched_at=t_race.isoformat(timespec="seconds"), weather_code=0,
                    ),
                    0.0,
                )

            with patch.object(w_race, "_fetch_open_meteo_coalesced", side_effect=_race_fetch):
                slow_task = asyncio.create_task(
                    w_race.get_weather(
                        lat=47.37, lng=8.54, tz_name="Europe/Zurich", city="Zurich",
                        cache_key="race_k", now_utc=t_race,
                    )
                )
                await zurich_started.wait()
                tokyo_res = await w_race.get_weather(
                    lat=35.68, lng=139.65, tz_name="Asia/Tokyo", city="Tokyo",
                    cache_key="race_k", now_utc=t_race, force_refresh=True,
                )
                assert tokyo_res.condition == "晴"
                zurich_gate.set()
                await slow_task

            cached_after = w_race._cache.get("race_k")
            assert cached_after is not None
            assert cached_after.weather.condition == "晴"
            assert abs(cached_after.lat - 35.68) < 0.1
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_postcard_media_wishlist_zero_loop_sqlite_disambiguation_multiuser_slots_cold_race_and_tick_weather():
    """Verify group postcard/media wishlist guards, O(1) zero-loop SQLite wishlist lookup, ExtensionWindow user disambiguation, multi-user slot isolation, cold cross-city weather race, and tick weather unification."""
    import hashlib
    import json
    import threading
    from dataclasses import replace as _dc_replace
    from datetime import timedelta
    from core.media_access import MediaTarget
    from core.services.role_scope import bind_memory_target, bind_scope
    from core.world_models import PhotoPin, PlaceNode

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"weather_sync_mode": "follow_companion", "owner_user_ids": ["owner_u1"]})
        server = MapWebServer(svc)
        async with TestClient(TestServer(server.app)) as client:
            try:
                rid, world, presence, pub_place = svc.resolve_active_context("companion")

                # 1) Group postcard feed/widget & photo media authorization reject legacy public wishlist pins
                wish = PlaceNode(
                    place_id="p_wish_postcard",
                    world_id=world.world_id,
                    name="秘密樱花丘",
                    city="绝密雪国",
                    kind="wishlist",
                    lat=35.6812,
                    lng=139.7671,
                )
                svc.storage.upsert_place(wish)
                img_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
                img_digest = hashlib.sha256(img_bytes).hexdigest()
                photo_dir = Path(td) / "photos"
                photo_dir.mkdir(parents=True, exist_ok=True)
                (photo_dir / "wishkey01.png").write_bytes(img_bytes)
                (photo_dir / "wishleg02.png").write_bytes(img_bytes)
                svc.storage.add_photo_pin(
                    PhotoPin(
                        pin_id="pin_wish_indexed",
                        role_id=rid,
                        world_id=world.world_id,
                        place_id=wish.place_id,
                        caption="愿望清单绝密明信片",
                        thumb_ref="./api/photos/image/wishkey01",
                        visibility="public",
                    )
                )
                svc.storage.register_media_file(
                    "photo",
                    "wishkey01",
                    MediaTarget(owner=svc.private_owner(rid), role_id=rid, world_id=world.world_id),
                    img_digest,
                    pin_id="pin_wish_indexed",
                )
                svc.storage.add_photo_pin(
                    PhotoPin(
                        pin_id="pin_wish_legacy",
                        role_id=rid,
                        world_id=world.world_id,
                        place_id=wish.place_id,
                        caption="愿望清单遗留照片",
                        thumb_ref="./api/photos/image/wishleg02",
                        visibility="public",
                    )
                )

                for ep in ("/api/postcards/feed?scope=group", "/api/postcards/widget?scope=group"):
                    r_pc = await client.get(ep)
                    assert r_pc.status == 200
                    body_txt = await r_pc.text()
                    assert "秘密樱花丘" not in body_txt
                    assert "绝密雪国" not in body_txt
                    assert "愿望清单绝密明信片" not in body_txt
                    assert "35.6812" not in body_txt

                assert svc.storage.authorize_media_file("photo", "wishkey01", role_id=rid, world_id=world.world_id, public=True) is None
                assert svc.storage.authorize_media_file("photo", "wishkey01", role_id=rid, world_id=world.world_id, public=False) == img_digest
                assert svc.storage.resolve_legacy_photo_pin_for_media("wishleg02", role_id=rid, world_id=world.world_id, public=True) is None
                assert svc.storage.resolve_legacy_photo_pin_for_media("wishleg02", role_id=rid, world_id=world.world_id, public=False) is not None

                for media_ep in (
                    "/api/photos/image/wishkey01?scope=group",
                    "/api/photos/data/wishkey01?scope=group",
                    "/api/photos/image/wishleg02?scope=group",
                ):
                    r_m = await client.get(media_ep)
                    assert r_m.status in (403, 404), f"Wishlist photo leaked on {media_ep}: HTTP {r_m.status}"

                # 2) Pure-memory O(1) wishlist lookup: ZERO sync storage.get_place() calls on the event loop
                assert svc.storage.is_wishlist_place_cached(world.world_id, wish.place_id) is True
                assert svc.storage.is_wishlist_place_cached(world.world_id, pub_place.place_id) is False
                loop_tid = threading.get_ident()
                loop_sqlite_hits: list[tuple[str, str]] = []
                orig_get_place = svc.storage.get_place

                def _watch_get_place(wid: str, pid: str):
                    if threading.get_ident() == loop_tid:
                        loop_sqlite_hits.append((wid, pid))
                    return orig_get_place(wid, pid)

                with (
                    patch.object(svc.storage, "get_place", side_effect=_watch_get_place),
                    patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))),
                ):
                    await svc.sync_weather_now(role_id=rid, scope="private")
                    await svc.broadcast_event("presence_updated", {"world_id": world.world_id, "role_id": rid, "presence": {"world_id": world.world_id, "current_place_id": pub_place.place_id}})
                    svc.publish_sse_event("presence_tick", {"world_id": world.world_id, "role_id": rid, "presence": {"world_id": world.world_id, "current_place_id": wish.place_id}})
                    # Even unpremarked events entering sanitize_event_for_scope hit pure memory (0 SQLite)
                    g_unmarked = svc.sanitize_event_for_scope(
                        "presence_updated",
                        {"world_id": world.world_id, "presence": {"world_id": world.world_id, "current_place_id": wish.place_id}},
                        scope_kind="group",
                    )
                    assert g_unmarked is not None and g_unmarked["presence"]["current_place_id"] == ""
                assert loop_sqlite_hits == [], f"Sync SQLite storage.get_place ran on event loop: {loop_sqlite_hits}"

                # Rollback keeps wishlist index synchronized
                try:
                    with svc.storage.transaction():
                        svc.storage.upsert_place(_dc_replace(wish, place_id="p_wish_rolled_back"))
                        assert svc.storage.is_wishlist_place_cached(world.world_id, "p_wish_rolled_back") is True
                        raise RuntimeError("abort_tx")
                except RuntimeError:
                    pass
                assert svc.storage.is_wishlist_place_cached(world.world_id, "p_wish_rolled_back") is False

                # 3) legacy_compat._default_user_id disambiguates ambiguous_target via memory_target, current_scope, single owner_user_ids, and fails closed on group / multi-owner
                class _AmbiguousHost:
                    def capabilities(self) -> dict[str, Any]:
                        return {
                            "cep_v2_primitives": ["register_extension", "get_extension_target", "get_extension_window", "sync_room_state", "decision_infer"],
                            "extension_data_capabilities": ["role_context.read", "external_state.write", "room_state.sync", "decision.infer"],
                        }

                    def register_extension(self, extension_id: str, **_kw: Any) -> str:
                        return "tok_ambig"

                    def get_extension_target(self, *, role_id: str | None = None, user_id: str | None = None, **_kw: Any) -> dict[str, Any]:
                        uid = str(user_id or "").strip()
                        if not uid:
                            return {"ok": False, "reason": "ambiguous_target", "error": "ambiguous_target"}
                        if uid == "uB_revoked":
                            return {"ok": False, "reason": "window_not_authorized", "error": "window_not_authorized"}
                        return {
                            "ok": True,
                            "window_id": f"win_{uid}",
                            "account_id": f"acc_{uid}",
                            "user_id": uid,
                            "authorization_version": "v1",
                            "platform": "aiocqhttp",
                            "session_id": f"sess_{uid}",
                            "owner_bot_id": "bot_1",
                            "persona_id": "persona_shared",
                            "role_id": str(role_id or rid),
                            "capabilities": ["role_context.read", "external_state.write", "room_state.sync", "decision.infer"],
                        }

                    def sync_room_state(self, op: str, payload: Any = None, *, user_id: str = "", **_kw: Any) -> dict[str, Any]:
                        rev = 5 if user_id == "uA" else 2
                        style = "cabin" if user_id == "uA" else "loft"
                        return {"ok": True, "state": {"role_id": rid, "revision": rev, "house_style": style, "source_plugin": "private_companion"}}

                    async def decision_infer(self, *_a: Any, **_kw: Any) -> dict[str, Any]:
                        return {"ok": True, "result": {}}

                cb_ambig = CompanionBridge(svc)
                assert cb_ambig.try_register(_AmbiguousHost()) is True
                api_win = cb_ambig._host_api
                assert isinstance(api_win, ExtensionWindow)

                with bind_memory_target({"user_id": "u_mem", "scope": "private"}):
                    assert api_win.target(role_id=rid)["user_id"] == "u_mem"
                with bind_scope(user_id="u_rest", role_key=rid):
                    assert api_win.target(role_id=rid)["user_id"] == "u_rest"
                # Single owner fallback when unbound
                assert api_win.target(role_id=rid)["user_id"] == "owner_u1"
                # Group memory_target fails closed (never falls back to single owner_user_ids)
                with bind_memory_target({"user_id": "u_mem", "scope": "group"}):
                    assert api_win.target(role_id=rid)["ok"] is False
                # Multi-owner unbound fails closed
                svc.config["owner_user_ids"] = ["owner_u1", "owner_u2"]
                assert api_win.target(role_id=rid)["reason"] == "ambiguous_target"

                # 4) Multi-user same-role CEP v2 isolation: _window_keys, _state_leases, _room_sync_receipts, _CepV2DecisionPortAdapter
                g_a = cb_ambig._window_target(role_id=rid, user_id="uA")
                assert g_a is not None and g_a["window_id"] == "win_uA"
                cb_ambig._state_leases["win_uA"] = ("v1", 999999999.0, "hA")
                cb_ambig._activity_summaries["win_uA"] = ("v1", [{"kind": "reading"}])
                assert cb_ambig.sync_cottage_house_style(direction="pull", role_id=rid, user_id="uA")["revision"] == 5

                g_b = cb_ambig._window_target(role_id=rid, user_id="uB")
                assert g_b is not None and g_b["window_id"] == "win_uB"
                cb_ambig._state_leases["win_uB"] = ("v1", 999999999.0, "hB")
                assert cb_ambig.sync_cottage_house_style(direction="pull", role_id=rid, user_id="uB")["revision"] == 2

                # uB's registration MUST NOT wipe uA's leases, activities, or room sync receipts!
                assert "win_uA" in cb_ambig._state_leases
                assert "win_uA" in cb_ambig._activity_summaries
                st_a = cb_ambig.get_room_sync_status(rid, user_id="uA")
                st_b = cb_ambig.get_room_sync_status(rid, user_id="uB")
                assert st_a["confirmed"] is True and st_a["revision"] == 5 and st_a["house_style"] == "cabin"
                assert st_b["confirmed"] is True and st_b["revision"] == 2 and st_b["house_style"] == "loft"
                with bind_scope(user_id="uA", role_key=rid):
                    assert cb_ambig.get_room_sync_status(rid)["revision"] == 5
                # Unscoped ambiguous_target MUST NOT wipe uA or uB
                assert cb_ambig._window_target(role_id=rid) is None
                assert "win_uA" in cb_ambig._state_leases and "win_uB" in cb_ambig._state_leases
                # _CepV2DecisionPortAdapter reads current_scope()[0] over stale _resolved_user_id
                cb_ambig._resolved_user_id = "uA"
                with bind_scope(user_id="uB", role_key=rid):
                    adapter = cb_ambig.get_laya_decision_port()
                    assert adapter is not None
                    assert adapter._target_identity()[1] == "uB"

                # 5) WeatherService cold-cache cross-city concurrency (force_refresh=False) never lets slow old city overwrite fast new city
                w_cold = ws.WeatherService(offline_only=False, ttl_seconds=1200)
                t_cold = datetime(2026, 12, 29, 11, 0, 0, tzinfo=timezone.utc)
                sh_gate = asyncio.Event()
                sh_started = asyncio.Event()

                async def _cold_race_fetch(lat: float, lng: float, solar_phase: str, *, generation: int, now: datetime | None = None):
                    if abs(lat - 31.23) < 0.5:
                        sh_started.set()
                        await sh_gate.wait()
                        return (
                            ws.WeatherInfo(
                                code="rain", condition="上海暴雨", temperature_c=18.0, humidity_pct=92, wind_kph=22.0,
                                icon="rain", solar_phase=solar_phase, source="open-meteo",
                                fetched_at=(t_cold + timedelta(seconds=1)).isoformat(timespec="seconds"), weather_code=65,
                            ),
                            0.0,
                        )
                    return (
                        ws.WeatherInfo(
                            code="clear", condition="东京晴朗", temperature_c=28.0, humidity_pct=40, wind_kph=5.0,
                            icon="sun", solar_phase=solar_phase, source="open-meteo",
                            fetched_at=t_cold.isoformat(timespec="seconds"), weather_code=0,
                        ),
                        0.0,
                    )

                with patch.object(w_cold, "_fetch_open_meteo_coalesced", side_effect=_cold_race_fetch):
                    slow_sh = asyncio.create_task(
                        w_cold.get_weather(
                            lat=31.23, lng=121.47, tz_name="Asia/Shanghai", city="Shanghai",
                            cache_key="cold_race_k", now_utc=t_cold, force_refresh=False,
                        )
                    )
                    await sh_started.wait()
                    fast_tk = await w_cold.get_weather(
                        lat=35.68, lng=139.76, tz_name="Asia/Tokyo", city="Tokyo",
                        cache_key="cold_race_k", now_utc=t_cold, force_refresh=False,
                    )
                    assert fast_tk.condition == "东京晴朗"
                    sh_gate.set()
                    await slow_sh

                assert w_cold._cache["cold_race_k"].weather.condition == "东京晴朗"
                assert w_cold._last_real_cache["cold_race_k"][2].condition == "东京晴朗"

                # 6) presence_travel.tick uses _resolve_place_weather_async (honors companion host weather & canonical cache key)
                host_snap = {
                    "weather": {
                        "location_name": pub_place.city or "上海",
                        "condition_label": "和风微晴",
                        "weather_code": 1,
                        "temperature_c": 23.4,
                        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "provider": "open_meteo",
                    }
                }
                svc.attach_hooks(companion_connected_fn=lambda: True, companion_snapshot_fn=lambda **_: host_snap)
                past_iso = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
                arr_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
                svc.storage.upsert_presence(
                    _dc_replace(
                        presence,
                        state="commuting",
                        current_place_id=pub_place.place_id,
                        transit={
                            "journey_id": "j_tick_wx",
                            "from_place_id": pub_place.place_id,
                            "to_place_id": pub_place.place_id,
                            "from_name": pub_place.name,
                            "to_name": pub_place.name,
                            "mode": "walk",
                            "started_at": past_iso,
                            "eta_at": arr_iso,
                            "duration_minutes": 9,
                        },
                    )
                )
                with patch.object(svc.weather_service, "get_weather", wraps=svc.weather_service.get_weather) as spy_raw_get:
                    await svc.tick()
                assert "default" not in svc.weather_service._cache
                assert spy_raw_get.await_count == 0

                # 7) REST vs SSE group wishlist snapshot shape parity
                svc.storage.upsert_presence(_dc_replace(presence, state="staying", current_place_id=wish.place_id, transit=None))
                with patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    st_g = await svc.get_state(role_id=rid, scope="group")
                snap_g = st_g.get("scene_snapshot") or {}
                assert snap_g.get("place_id") == ""
                assert snap_g.get("place_name") == "旅途中"
                assert snap_g.get("timezone") == ""
                assert snap_g.get("local_time_label") == ""
                assert snap_g.get("local_hour") is None
                assert snap_g.get("weather") == {}
                assert "秘密樱花丘" not in json.dumps(st_g, ensure_ascii=False)
            finally:
                svc.close()


@pytest.mark.asyncio
async def test_multiuser_weather_endpoints_zero_loop_host_reentry_unregister_receipts_and_summary_hygiene():
    """Verify multi-user weather_status/weather_sync user_id propagation, zero MainThread host re-entry in async weather/snapshot, unregister receipt clearing, and KV/group summary hygiene."""
    import threading
    from dataclasses import replace as _dc_replace
    from core.world_models import PlaceNode

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"weather_sync_mode": "auto_match", "owner_user_ids": ["u1", "u2"]})
        rid, world, presence, pub_place = svc.resolve_active_context("companion")

        ext_state_calls: list[dict[str, Any]] = []
        target_threads: list[tuple[str, str, str]] = []
        fresh_room_rev = {"rev": 5}

        class _MultiUserWeatherHost:
            def capabilities(self) -> dict[str, Any]:
                return {
                    "cep_v2_primitives": ["register_extension", "get_extension_target", "get_extension_window", "put_external_state", "sync_room_state"],
                    "extension_data_capabilities": ["role_context.read", "external_state.write", "room_state.sync"],
                }

            def register_extension(self, extension_id: str, **_kw: Any) -> str:
                return "tok_multi_wx"

            def get_extension_target(self, *, role_id: str | None = None, user_id: str | None = None, **_kw: Any) -> dict[str, Any]:
                target_threads.append((threading.current_thread().name, str(role_id or ""), str(user_id or "")))
                uid = str(user_id or "").strip()
                if uid not in ("u1", "u2"):
                    return {"ok": False, "reason": "ambiguous_target", "error": "ambiguous_target"}
                return {
                    "ok": True,
                    "window_id": f"win_{uid}",
                    "account_id": f"acc_{uid}",
                    "user_id": uid,
                    "authorization_version": "v1",
                    "platform": "aiocqhttp",
                    "session_id": f"sess_{uid}",
                    "owner_bot_id": "bot_1",
                    "persona_id": "persona_shared",
                    "role_id": str(role_id or rid),
                    "capabilities": ["role_context.read", "external_state.write", "room_state.sync"],
                }

            def get_role_context(self, **_kw: Any) -> dict[str, Any]:
                return {"ok": True, "weather": {}}

            async def put_external_state(self, namespace: str, key: str, payload: dict[str, Any], **kw: Any) -> dict[str, Any]:
                ext_state_calls.append({"namespace": namespace, "key": key, "kw": dict(kw), "payload": dict(payload)})
                return {"ok": True}

            def sync_room_state(self, op: str, payload: Any = None, **_kw: Any) -> dict[str, Any]:
                return {"ok": True, "state": {"role_id": rid, "revision": fresh_room_rev["rev"], "house_style": "cabin", "source_plugin": "private_companion"}}

        cb = CompanionBridge(svc)
        svc.attach_hooks(
            companion_connected_fn=lambda: cb.is_connected,
            companion_snapshot_fn=cb.get_companion_snapshot,
            private_chat_binding_fn=cb.get_private_chat_binding,
            room_sync_status_fn=cb.get_room_sync_status,
        )
        try:
            assert cb.try_register(_MultiUserWeatherHost()) is True
            server = MapWebServer(svc)
            server.companion_bridge = cb

            async with TestClient(TestServer(server.app)) as client:
                # 1) GET /api/weather/status?user_id=u2 binds u2 via @role_scoped (no false permission_missing!)
                r_st = await client.get("/api/state?scope=private&user_id=u2")
                r_wx = await client.get("/api/weather/status?scope=private&user_id=u2")
                assert r_st.status == 200 and r_wx.status == 200
                st_diag = ((await r_st.json())["data"]).get("weather_diagnostics") or {}
                wx_diag = ((await r_wx.json())["data"]).get("weather_diagnostics") or {}
                assert st_diag.get("context_permission_granted") is True
                assert wx_diag.get("context_permission_granted") is True
                assert wx_diag.get("match_status") != "permission_missing"

                # 2) POST /api/weather/sync forwards payload.user_id and resolved role_id into put_external_state
                with patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    r_sync = await client.post("/api/weather/sync", json={"user_id": "u2", "mode": "open_meteo_only"})
                assert r_sync.status == 200
                assert len(ext_state_calls) >= 1
                assert ext_state_calls[-1]["kw"].get("user_id") == "u2"

                # 3) Zero MainThread host get_extension_target() re-entry inside _resolve_place_weather_async / _build_snapshot_async
                eff_tz = svc._resolve_role_display_timezone(pub_place)
                target_threads.clear()
                with patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    await svc._resolve_place_weather_async(world=world, place=pub_place, eff_tz=eff_tz, companion_snapshot={"weather": {}})
                    await svc._build_snapshot_async(world=world, presence=presence, place=pub_place, scope_kind="private", companion_snapshot={"weather": {}})
                main_hits = [row for row in target_threads if row[0] == "MainThread"]
                assert main_hits == [], f"Host get_extension_target ran on MainThread: {main_hits}"

                # 4) unregister() and clear_caches() wipe stale _room_sync_receipts & _reconciled_role_alias_pairs
                assert cb.sync_cottage_house_style(direction="pull", role_id=rid, user_id="u2")["revision"] == 5
                assert cb.get_room_sync_status(rid, user_id="u2")["confirmed"] is True
                cb._reconciled_role_alias_pairs.add(("pc_a", rid))
                cb.unregister()
                assert cb._room_sync_receipts == {}
                assert cb._reconciled_role_alias_pairs == set()
                fresh_room_rev["rev"] = 0
                assert cb.try_register(_MultiUserWeatherHost()) is True
                st_fresh = cb.get_room_sync_status(rid, user_id="u2")
                assert st_fresh["confirmed"] is False and st_fresh["revision"] == 0

                # 5) Group hidden wishlist text_card omits dangling time separator / synthetic 16°C
                wish = PlaceNode(
                    place_id="p_wish_card_clean",
                    world_id=world.world_id,
                    name="秘密海角",
                    city="秘密湾",
                    kind="wishlist",
                    lat=35.68,
                    lng=139.76,
                )
                svc.storage.upsert_place(wish)
                svc.storage.upsert_presence(_dc_replace(presence, current_place_id=wish.place_id, state="staying", transit=None))
                with patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))):
                    summary_g = await svc.build_text_summary(role_id=rid, scope="group")
                card_txt = str(summary_g.get("text_card") or "")
                assert "🕒 当地时间：" not in card_txt
                assert "16°C" not in card_txt

                # 6) KV-cache summary collapses parenthesized timestamps cleanly & non-private guard preserves kwarg role_id
                with patch.object(cb, "_get_cep_context", return_value={"ok": True}) as spy_ctx:
                    guarded_ctx = cb._guard_listener(cb._host_api, cb._get_cep_context, "role_context.read")
                    guarded_ctx(scope="group", role_id="custom_role_x")
                    spy_ctx.assert_called_once_with(scope="group", role_id="custom_role_x")

                orig_compute = cb._compute_location_state
                with patch.object(
                    cb,
                    "_compute_location_state",
                    side_effect=lambda *a, **kw: {**orig_compute(*a, **kw), "summary": "正在书房 (当地时间 14:32 CET)"},
                ):
                    err_p, prep = cb._prepare_cep_v2_external_state(scope="private", role_id=rid, user_id="u2")
                assert err_p is None and prep is not None
                sum_out = str(prep["payload"].get("summary") or "")
                assert "14:32" not in sum_out
                assert "当地时间" not in sum_out
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_group_route_privacy_decision_port_isolation_offload_and_disconnect_cleanup():
    """Verify group privacy on /providers /skills/tools /ui/prefs, decision port fail-closed group/multi-user isolation & off-loop probing, and disconnect cache/task cleanup."""
    import threading
    import time
    from core.art_review_gate import ArtVisionReviewGate
    from core.services.role_scope import bind_memory_target, bind_scope

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"owner_user_ids": ["u1", "u2"]})
        rid, world, _, place = svc.resolve_active_context("companion")
        target_threads: list[str] = []

        class _StrictMultiHost:
            def capabilities(self) -> dict[str, Any]:
                return {
                    "cep_v2_primitives": ["register_extension", "get_extension_target", "decision_infer"],
                    "extension_data_capabilities": ["role_context.read", "decision.infer"],
                }

            def register_extension(self, extension_id: str, **_kw: Any) -> str:
                return "tok_strict_multi"

            def get_extension_target(self, *, role_id: str | None = None, user_id: str | None = None, **_kw: Any) -> dict[str, Any]:
                target_threads.append(threading.current_thread().name)
                uid = str(user_id or "").strip()
                if uid not in ("u1", "u2"):
                    return {"ok": False, "reason": "ambiguous_target", "error": "ambiguous_target"}
                return {
                    "ok": True,
                    "window_id": f"win_{uid}",
                    "account_id": f"acc_{uid}",
                    "user_id": uid,
                    "authorization_version": "v1",
                    "platform": "aiocqhttp",
                    "session_id": f"sess_{uid}",
                    "owner_bot_id": "bot_1",
                    "persona_id": "persona_shared",
                    "role_id": str(role_id or rid),
                    "capabilities": ["role_context.read", "decision.infer"],
                }

            async def decision_infer(self, **_kw: Any) -> dict[str, Any]:
                return {"ok": True, "result": {"answer": True}}

        cb = CompanionBridge(svc)
        try:
            assert cb.try_register(_StrictMultiHost()) is True
            svc.update_ui_prefs({"dismiss_hint": "secret_owner_hint", "onboarding_completed": True})
            server = MapWebServer(svc)
            server.companion_bridge = cb

            async with TestClient(TestServer(server.app)) as client:
                # 1) Group-scope privacy on /providers, /skills/tools, /ui/prefs
                r_prov_g = await client.get("/api/providers?scope=group")
                assert r_prov_g.status == 403
                r_tools_g = await client.get("/api/skills/tools?scope=group")
                assert r_tools_g.status == 403
                r_prefs_g = await client.get("/api/ui/prefs?scope=group")
                assert r_prefs_g.status == 200
                prefs_g_data = (await r_prefs_g.json()).get("data")
                assert prefs_g_data == {}
                # Private scope still works normally
                assert (await client.get("/api/providers?scope=private")).status == 200
                assert (await client.get("/api/skills/tools?scope=private")).status == 200
                prefs_p_data = (await (await client.get("/api/ui/prefs?scope=private")).json()).get("data") or {}
                assert "secret_owner_hint" in (prefs_p_data.get("dismissed_hints") or [])

            # 2) _CepV2DecisionPortAdapter fails closed on group scope and NEVER impersonates _resolved_user_id
            cb._resolved_user_id = "u1"
            with bind_scope(user_id="u2", role_key=rid):
                port = cb.get_laya_decision_port()
            assert port is not None
            # Unbound multi-user MUST NOT inherit _resolved_user_id="u1" -> fails closed (is_ready=False)
            assert port._target_identity()[1] == ""
            assert port.is_ready() is False
            # Group memory_target MUST fail closed on both is_ready() and _invoke_infer()
            with bind_memory_target({"user_id": "u1", "scope": "group"}):
                assert port.is_ready() is False
                assert await port._invoke_infer({"questions": {}}) is None

            # 3) Async decision port probing in media_jobs & art_review_gate runs off MainThread
            target_threads.clear()
            gate = ArtVisionReviewGate(
                decision_service_getter=lambda: cb.get_laya_decision_port(),
                astrbot_context_getter=lambda: None,
            )
            with bind_scope(user_id="u2", role_key=rid):
                await gate._try_tier1_decision(
                    downscaled=b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
                    mime="image/png",
                    target="scene",
                    context_meta={"place": place.name},
                )
            assert "MainThread" not in target_threads, f"Decision probe ran on MainThread: {target_threads}"

            # 4) disconnect() increments _host_generation first, clears host weather cache, cancels _globe_refresh_tasks, and blocks stale cache re-population
            svc._cached_host_weather_by_place[("standalone", world.role_id, world.world_id, place.place_id)] = (
                time.monotonic(),
                ws.WeatherInfo(
                    code="rain", condition="旧宿主暴雨", temperature_c=17.0, humidity_pct=85, wind_kph=14.0,
                    icon="rain", solar_phase="day", source="host_companion",
                    fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), weather_code=63,
                ),
            )
            svc.set_main_event_loop(asyncio.get_running_loop())
            refresh_started = asyncio.Event()
            release_refresh = asyncio.Event()
            orig_proj = cb._build_cep_globe_telemetry_projection

            def _slow_proj(*a, **kw):
                loop = getattr(svc, "_main_event_loop", None)
                if loop is not None:
                    loop.call_soon_threadsafe(refresh_started.set)
                # Wait briefly on a threading event bridged from release_refresh
                deadline = time.monotonic() + 2.0
                while not release_refresh.is_set() and time.monotonic() < deadline:
                    time.sleep(0.01)
                return orig_proj(*a, **kw)

            cb._build_cep_globe_telemetry_projection = _slow_proj  # type: ignore[method-assign]
            cb._schedule_globe_telemetry_refresh("private", rid, "u2")
            await asyncio.wait_for(refresh_started.wait(), timeout=2.0)
            assert ("private", rid, "u2") in cb._globe_refresh_tasks
            gen_before = cb._host_generation
            cb.unregister()
            assert cb._host_generation > gen_before
            assert svc._cached_host_weather_by_place == {}
            assert cb._globe_refresh_tasks == {}
            assert cb._globe_telemetry_cache == {}
            release_refresh.set()
            await asyncio.sleep(0.05)
            assert cb._globe_telemetry_cache == {}, "Stale in-flight refresh re-populated cache after disconnect!"
        finally:
            svc.close()
