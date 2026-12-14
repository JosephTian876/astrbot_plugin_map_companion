"""Regression & feature verification suite for map_companion v1.0.0-beta.2.

Covers:
- P0: main.py:1307 authenticated_url(), main.py:1295 /地图 出发 <room>, AST self.service method integrity
- P1: /地图 group command gates + try/except + public_url signing/group privacy + use_t2i(False) clickable URLs
- P1: map_pin_memory group firewall + cross-place room/name isolation
- P1: Past-visit hint exact-place isolation, 3-tier ranking, place_sync cache anti-pollution
- P1: authenticated_url() RFC 3986 compliance, SSE Last-Event-ID replay + sync_required
- P1: CEP worker-thread coroutine dispatch without silent drops
- Contract B: Hook 5 3D Voxel Globe furniture descriptor + neutral get_telemetry projection
- Contract C: GET /api/mobile-bundle (ETag 304, ?lite=1, group privacy) + GET /api/auth/ping (401 remote)
- TOP 1 & TOP 2: Anchor metadata, <=95 tok CEP spatial resonance with quantized light bucket (0 HH:MM churn)
"""

from __future__ import annotations

import ast
import asyncio
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

import main as map_main
from bridges.companion_bridge import CompanionBridge, estimate_compact_tokens
from memory_fixture import private_target  # noqa: E402
from bridges.memory_bridge import MemoryBridge
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.world_models import PlaceNode


def _make_service(tmp_path: Path, config: dict[str, Any] | None = None) -> MapCompanionService:
    return MapCompanionService(data_dir=tmp_path / "map_data", config=config or {})


def _make_plugin_for_tests(tmp_path: Path, config: dict[str, Any] | None = None) -> map_main.MapCompanionPlugin:
    svc = _make_service(tmp_path, config=config)
    plugin = map_main.MapCompanionPlugin.__new__(map_main.MapCompanionPlugin)
    plugin.enabled = True
    plugin.config = dict(svc.config)
    plugin.service = svc
    plugin.web_server = MapWebServer(service=svc, host="127.0.0.1", port=18765)
    plugin.web_server.bound_port = 18765
    plugin.tunnel_manager = SimpleNamespace(status=lambda: {"running": False, "public_url": ""})
    plugin.companion_bridge = CompanionBridge(svc)
    plugin.memory_bridge = MemoryBridge(svc)
    plugin.scene_art_bridge = SimpleNamespace()
    return plugin


# ---------------------------------------------------------------------------
# 1. P0 + P1: /地图 command suite, clickable URLs under t2i=150, AST integrity
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_map_command_p0_p1_urls_rooms_group_gates_and_t2i(tmp_path: Path) -> None:
    plugin = _make_plugin_for_tests(tmp_path)
    plugin.tunnel_manager = SimpleNamespace(
        status=lambda: {"running": True, "public_url": "https://demo-tunnel.example.com/map"}
    )
    try:
        priv_ev = SimpleNamespace(message_str="/地图", is_private_chat=lambda: True, is_admin=lambda: True)
        priv_text = await plugin._handle_map_command(priv_ev)
        assert "<bound method" not in priv_text
        assert "?token=" not in priv_text
        assert re.search(r"http://127\.0\.0\.1:18765/\?code=[A-Za-z0-9_-]+", priv_text)
        assert re.search(r"https://demo-tunnel\.example\.com/map\?code=[A-Za-z0-9_-]+", priv_text)
        assert "/map/?code=" not in priv_text

        # Clickable URLs stay plain text even under AstrBot default t2i_word_threshold=150
        t2i_flags: list[bool] = []

        class _FakeResult:
            def __init__(self, body: str) -> None:
                self.body = body

            def use_t2i(self, flag: bool) -> "_FakeResult":
                t2i_flags.append(flag)
                return self

        fake_ev = SimpleNamespace(
            message_str="/地图",
            is_private_chat=lambda: True,
            is_admin=lambda: True,
            plain_result=lambda body: _FakeResult(body),
        )
        res_obj = plugin._build_map_command_result(fake_ev, priv_text)
        assert isinstance(res_obj, _FakeResult)
        assert t2i_flags == [False]

        # Group /地图 leaks ZERO URLs or tokens
        grp_ev = SimpleNamespace(message_str="/地图", is_private_chat=lambda: False)
        grp_text = await plugin._handle_map_command(grp_ev)
        assert "http://" not in grp_text
        assert "https://" not in grp_text
        assert "token=" not in grp_text
        assert "code=" not in grp_text
        assert "demo-tunnel.example.com" not in grp_text

        # All 5 mutating /地图 subcommands are blocked in group chat
        for cmd in ("/地图 同行", "/地图 旁观", "/地图 抵达", "/地图 切换 harbor", "/地图 出发 客厅"):
            g_ev = SimpleNamespace(message_str=cmd, is_private_chat=lambda: False)
            out = await plugin._handle_map_command(g_ev)
            assert "私聊" in out

        # Private /地图 出发 <room_name> works via presence_action("enter_room") (NO AttributeError!)
        summary = await plugin.service.build_text_summary(scope="private")
        rooms = summary.get("rooms") or []
        assert rooms, "Default home place should have indoor rooms"
        target_room = rooms[-1]
        room_ev = SimpleNamespace(
            message_str=f"/地图 出发 {target_room['name']}",
            is_private_chat=lambda: True,
            is_admin=lambda: True,
        )
        room_out = await plugin._handle_map_command(room_ev)
        assert target_room["name"] in room_out
        assert "已走进" in room_out

        # Invalid world switch returns friendly message, zero unhandled traceback
        bad_sw = SimpleNamespace(
            message_str="/地图 切换 totally_missing_world_xyz",
            is_private_chat=lambda: True,
            is_admin=lambda: True,
        )
        bad_out = await plugin._handle_map_command(bad_sw)
        assert "未找到" in bad_out or "失败" in bad_out
    finally:
        plugin.service.close()


def test_ast_main_service_and_webserver_attributes_exist(tmp_path: Path) -> None:
    """AST static check: every self.service.<attr> and self.web_server.<attr> in main.py must exist."""
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    svc = _make_service(tmp_path)
    ws = MapWebServer(service=svc, host="127.0.0.1", port=18765)
    missing: list[str] = []
    try:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
                if isinstance(node.value.value, ast.Name) and node.value.value.id == "self":
                    owner = node.value.attr
                    member = node.attr
                    if owner == "service" and not hasattr(svc, member):
                        missing.append(f"self.service.{member}:{node.lineno}")
                    elif owner == "web_server" and not hasattr(ws, member):
                        missing.append(f"self.web_server.{member}:{node.lineno}")
    finally:
        svc.close()
    assert missing == [], f"Unbound attributes detected in main.py: {missing}"


# ---------------------------------------------------------------------------
# 2. P1: map_pin_memory group firewall & cross-place room/caption isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_map_pin_memory_group_gate_and_cross_place_isolation(tmp_path: Path) -> None:
    plugin = _make_plugin_for_tests(tmp_path)
    try:
        assert "map_world_edit" in map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS
        grp_ev = SimpleNamespace(
            is_private_chat=lambda: False,
            get_sender_id=lambda: "u_other",
            get_group_id=lambda: "g_1001",
        )
        blocked = await plugin.map_pin_memory(grp_ev, title="hack", content="spam")
        assert "私聊" in blocked

        # Pin memory to a DIFFERENT place than current_place: must NOT copy current_place's room_id!
        _, world, presence, current_place = plugin.service.resolve_active_context()
        all_places = plugin.service.storage.list_places(world.world_id)
        other_place = next(p for p in all_places if p.place_id != current_place.place_id)
        priv_ev = SimpleNamespace(
            is_private_chat=lambda: True,
            is_admin=lambda: True,
            get_sender_id=lambda: "u_owner",
            get_group_id=lambda: "",
        )
        out = await plugin.map_pin_memory(
            priv_ev,
            kind="memory",
            title="异地咖啡",
            content="在另一家咖啡馆留下的小记",
            place_id=other_place.place_id,
        )
        assert "已封存" in out
        mems = plugin.service.storage.list_place_memories(world.world_id, place_id=other_place.place_id)
        assert mems
        md = mems[0].metadata or {}
        assert md.get("geo_room_id", "") == ""
        assert md.get("geo_place_id") == other_place.place_id
    finally:
        plugin.service.close()


# ---------------------------------------------------------------------------
# 3. P1: Past-visit exact-place isolation, 3-tier ranking & cache safety
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_past_visit_hint_zero_cross_place_contamination_and_ranking(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        _, world, _, place = svc.resolve_active_context()
        apt = PlaceNode(
            place_id="harbor:apartment",
            world_id=world.world_id,
            name="晨光公寓",
            city="晨光城",
            lat=35.6812,
            lng=139.7671,
        )

        # Case A: Same-city cafe memory must NEVER contaminate apartment past_visit_hint
        async def _cafe_only_querier(**kw: Any) -> list[dict[str, Any]]:
            if kw.get("exact_place_only"):
                return []
            return [
                {
                    "id": "cap_cafe",
                    "place_id": "harbor:cafe_central",
                    "place_name": "街角咖啡馆",
                    "match_scope": "city",
                    "summary": "抵达街角咖啡馆：喝手冲咖啡",
                }
            ]

        svc._location_memory_querier = _cafe_only_querier
        hint_empty = await svc.refresh_past_visit_hint_async(
            role_id="companion", world_id=world.world_id, place=apt, room_name="琴房"
        )
        assert hint_empty == ""

        # Case B: Even if a legacy querier ignores exact_place_only, consumer filter rejects wrong place_id/city!
        async def _leaky_querier(**_kw: Any) -> list[dict[str, Any]]:
            return [
                {
                    "id": "cap_wrong_place",
                    "place_id": "harbor:cafe_central",
                    "match_scope": "place",
                    "summary": "在咖啡馆喝拿铁",
                },
                {
                    "id": "cap_just_arrived",
                    "place_id": "harbor:apartment",
                    "match_scope": "place",
                    "summary": "抵达晨光公寓：刚刚推门进来",
                    "metadata": {"arrival_log_id": "log_now", "geo_event_kind": "footprint"},
                },
                {
                    "id": "cap_old_fp",
                    "place_id": "harbor:apartment",
                    "match_scope": "place",
                    "source": "memory_companion",
                    "summary": "抵达晨光公寓：窗外下着细雪",
                    "metadata": {"geo_event_kind": "footprint"},
                },
                {
                    "id": "cap_apt_mem",
                    "place_id": "harbor:apartment",
                    "match_scope": "place",
                    "summary": "一起在公寓煮热红酒",
                    "metadata": {"geo_event_kind": "co_build_milestone"},
                },
                {
                    "id": "cap_piano_mem",
                    "place_id": "harbor:apartment",
                    "match_scope": "place",
                    "room_name": "琴房",
                    "summary": "在琴房合奏夜曲",
                    "metadata": {"geo_room_name": "琴房", "geo_event_kind": "co_build_milestone"},
                },
            ]

        svc._location_memory_querier = _leaky_querier
        hint_piano = await svc.refresh_past_visit_hint_async(
            role_id="companion",
            world_id=world.world_id,
            place=apt,
            room_name="琴房",
            exclude_log_id="log_now",
        )
        assert hint_piano == "在琴房合奏夜曲"

        # Without room match -> prefers substantive place memory over footprint
        hint_apt = await svc.refresh_past_visit_hint_async(
            role_id="companion",
            world_id=world.world_id,
            place=apt,
            room_name="阳台",
            exclude_log_id="log_now",
        )
        assert hint_apt == "一起在公寓煮热红酒"

        # Case C: MemoryBridge place_sync cache anti-pollution
        mb = MemoryBridge(svc)

        class _FakeExternalMC:
            def query_geo_memories(
                self,
                geo_place_id: str = "",
                geo_city: str = "",
                **_kw: Any,
            ) -> list[dict[str, Any]]:
                if geo_place_id == "harbor:apartment":
                    return []
                if geo_city == "晨光城":
                    return [
                        {
                            "id": "mc_city_1",
                            "content": "街角咖啡馆的苹果派很香",
                            "geo": {"geo_place_id": "harbor:cafe_central", "geo_place_name": "街角咖啡馆", "geo_city": "晨光城"},
                        }
                    ]
                return []

        svc.attach_hooks(memory_target_fn=private_target())
        fake_mc = _FakeExternalMC()
        mb.get_external_bridge = lambda: fake_mc  # type: ignore[method-assign]
        # Non-exact browse gets city item tagged match_scope="city" (not fabricating apartment name!)
        broad = await mb.query_location_memories(
            "晨光公寓", "晨光城", place_id="harbor:apartment", world_id=world.world_id, exact_place_only=False
        )
        assert any(it.get("match_scope") == "city" and it.get("place_name") == "街角咖啡馆" for it in broad)

        # Strict exact_place_only skips city fallback completely -> 0 cross-place entries
        exact = await mb.query_location_memories(
            "晨光公寓", "晨光城", place_id="harbor:apartment", world_id=world.world_id, exact_place_only=True
        )
        assert exact == []

        # place_sync cache must NEVER hold cafe_central items under harbor:apartment
        for k, (_ts, items) in mb._location_cache.items():
            if k[0] == "place_sync" and k[-1] == "harbor:apartment":
                assert all(it.get("place_id") in ("", "harbor:apartment") for it in items)
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 4. P1 & Contract C: authenticated_url(), SSE Last-Event-ID, /api/mobile-bundle, /api/auth/ping
# ---------------------------------------------------------------------------
def test_authenticated_url_rfc3986_paths_and_queries(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        ws = MapWebServer(service=svc, host="127.0.0.1", port=18765)
        tok = ws.auth_token
        assert ws.authenticated_url("http://127.0.0.1:18765") == f"http://127.0.0.1:18765/?token={tok}"
        assert ws.authenticated_url("http://127.0.0.1:18765/") == f"http://127.0.0.1:18765/?token={tok}"
        assert ws.authenticated_url("https://map.example.com/index.html") == f"https://map.example.com/index.html?token={tok}"
        assert ws.authenticated_url("https://map.example.com/index.html?view=indoor") == f"https://map.example.com/index.html?view=indoor&token={tok}"
        assert ws.authenticated_url("https://map.example.com/?token=old&view=scene#top") == f"https://map.example.com/?view=scene&token={tok}#top"
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_sse_reset_scope_worker_dispatch_and_bounded_poll(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        hub = svc.sse_hub
        assert hub.replay_frames_with_max_seq(55) == ([], True, 0)
        assert svc.poll_sse_events(since_seq=55)["sync_required"]
        role, world, _, _ = svc.resolve_active_context()
        other, foreign, _, _ = svc.resolve_active_context("other")
        accepts = svc.event_filter(role_id=role, world_id=world.world_id)
        sub = hub.subscribe(scope_kind="group", accepts=accepts)
        await asyncio.to_thread(hub.publish, "presence_updated", {"role_id": other, "world_id": foreign.world_id})
        await asyncio.to_thread(hub.publish, "photo_pin_updated", {"role_id": role, "world_id": world.world_id,
                                                                   "caption": "never-public", "visibility": "private_pair"})
        for number in range(3):
            await asyncio.to_thread(hub.publish, "presence_updated", {
                "world_id": world.world_id, "role_id": role,
                "scene_snapshot": {"status_line": "never-public", "snapshot_id": str(number)},
            })
        visible = [await asyncio.wait_for(sub.queue.get(), 1) for _ in range(3)]
        assert sub.queue.empty() and b"never-public" not in b"".join(visible)
        replay, sync, head = hub.replay_frames_with_max_seq(1, scope_kind="group", accepts=accepts)
        assert not sync and replay == visible and head == 5
        assert hub.replay_frames_with_max_seq(1, server_boot_id="retired") == ([], True, 5)
        page = svc.poll_sse_events(since_seq=1, scope="group", limit=1)
        assert page["count"] == 1 and page["has_more"] and page["next_seq"] == 3
        next_page = svc.poll_sse_events(since_seq=page["next_seq"], scope="group")
        assert [entry["seq"] for entry in next_page["events"]] == [4, 5]
        hub.unsubscribe(sub)
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_contract_c_mobile_bundle_auth_ping_and_sse_replay(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    ws = MapWebServer(service=svc, host="127.0.0.1", port=18765)
    server = TestServer(ws.app)
    client = TestClient(server)
    await client.start_server()
    try:
        # 1. /api/auth/ping -> 200 on loopback, 401 when X-Forwarded-For simulates remote without token
        r_ok = await client.get("/api/auth/ping")
        assert r_ok.status == 200
        j_ok = await r_ok.json()
        assert j_ok["data"]["authenticated"] is True

        r_401 = await client.get("/api/auth/ping", headers={"X-Forwarded-For": "203.0.113.10"})
        assert r_401.status == 401

        # 2. /api/mobile-bundle -> 200 with ETag, then If-None-Match -> 304
        r_b1 = await client.get("/api/mobile-bundle")
        assert r_b1.status == 200
        etag = r_b1.headers.get("ETag")
        assert etag
        body = (await r_b1.json())["data"]
        for key in ("snapshot", "weather", "indoor_summary", "recent_memories_pins", "revision", "latest_sse_seq"):
            assert key in body

        r_304 = await client.get("/api/mobile-bundle", headers={"If-None-Match": etag})
        assert r_304.status == 304

        # ?lite=1 for Android Glance widget is compact
        r_lite = await client.get("/api/mobile-bundle?lite=1")
        assert r_lite.status == 200
        raw_lite = await r_lite.read()
        assert len(raw_lite) < 2048

        # 3. SSE Last-Event-ID replay from 64-event ring buffer
        svc.sse_hub.publish("presence_updated", {"step": 1})
        svc.sse_hub.publish("presence_updated", {"step": 2})
        svc.sse_hub.publish("mood_updated", {"step": 3})

        frames, needs_sync = svc.sse_hub.replay_frames_since(1)
        assert not needs_sync
        assert len(frames) == 2
        assert b"id: 2" in frames[0]
        assert b"id: 3" in frames[1]

        # Streaming GET /api/events with Last-Event-ID header replays missed events
        async with client.get("/api/events", headers={"Last-Event-ID": "1"}) as resp:
            assert resp.status == 200
            chunk = b""
            for _ in range(4):
                line = await asyncio.wait_for(resp.content.readline(), timeout=2.0)
                chunk += line
                if b'"step":3' in chunk or b'"step": 3' in chunk:
                    break
            # Read remaining replayed lines cleanly
            while b'"step":3' not in chunk and b'"step": 3' not in chunk:
                line = await asyncio.wait_for(resp.content.readline(), timeout=2.0)
                if not line:
                    break
                chunk += line
            assert b"event: connected" in chunk
            assert b"id: 2" in chunk
            assert b"id: 3" in chunk

        # Overflow (>64 events) sets needs_sync=True
        for i in range(70):
            svc.sse_hub.publish("presence_tick", {"n": i})
        _ov_frames, ov_sync = svc.sse_hub.replay_frames_since(1)
        assert ov_sync is True
    finally:
        await client.close()
        svc.close()


# ---------------------------------------------------------------------------
# 5. Contract B (3D Voxel Globe) + TOP 1/2 (<=95 tok CEP Resonance) + CEP Async Dispatch
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_contract_b_globe_top1_top2_resonance_and_cep_dispatch(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    svc._main_event_loop = asyncio.get_running_loop()
    try:
        _, world, _, place = svc.resolve_active_context()
        svc.update_user_device_context(
            {
                "available": True,
                "user_id": "u_owner",
                "location": {"lat": 31.2304, "lng": 121.4737, "city": "上海", "available": True},
            }
        )
        # TOP 1: Pin a furniture-anchored memory capsule in current room
        indoor = svc._resolve_indoor_for_place(world.world_id, place)
        room = indoor.rooms[0] if indoor and indoor.rooms else None
        svc.add_memory(
            {
                "role_id": "companion",
                "place_id": place.place_id,
                "room_id": room.room_id if room else "",
                "room_name": room.name if room else "",
                "anchor_item": "台灯",
                "title": "暖黄台灯夜谈",
                "content": "雨夜在台灯旁聊了很久",
            }
        )

        cbridge = CompanionBridge(svc)

        # Contract B: Hook 5 registration exposes furniture + get_telemetry
        captured_cards: list[dict[str, Any]] = []

        class _FakeHost:
            def register_ui_extension_card(self, spec: dict[str, Any]) -> str:
                captured_cards.append(dict(spec))
                return "card_1"

        assert cbridge.try_register(host_api=_FakeHost()) is True
        assert captured_cards
        card = captured_cards[0]
        assert card["furniture"]["kind"] == "world_globe"
        assert card["furniture"]["model"] == "globe"
        assert card["furniture"]["supports_theme_sync"] is True
        assert callable(card["get_telemetry"])

        # Contract B telemetry: neutral private & group-sanitized projections
        tel_priv = card["get_telemetry"]({"role_id": "companion"}, scope="private")
        assert tel_priv["provider_id"] == "astrbot_plugin_map_companion"
        assert "primary" in tel_priv and "arc" in tel_priv and "waypoints" in tel_priv
        assert tel_priv["companion_peer"] is not None
        assert "place_id" not in tel_priv["primary"]

        tel_grp = card["get_telemetry"]({"role_id": "companion"}, scope="group")
        assert tel_grp["companion_peer"] is None
        assert tel_grp["arc"]["distance_km"] is None
        assert "上海" not in str(tel_grp)

        # TOP 2: CEP v1 Resonance ContextProvider <= 95 tokens, quantized light bucket (no HH:MM churn!)
        cep_priv = cbridge._get_cep_context({"role_id": "companion"}, scope="private")
        assert cep_priv is not None
        assert estimate_compact_tokens(cep_priv) <= 95
        pctx = cep_priv["prompt_context"]
        assert "light" in pctx
        assert "local_time" not in pctx
        assert not re.search(r"\b\d{1,2}:\d{2}\b", str(cep_priv))

        cep_grp = cbridge._get_cep_context({"role_id": "companion"}, scope="group")
        assert cep_grp is not None
        assert estimate_compact_tokens(cep_grp) <= 95
        for secret_k in ("delta", "wx_gap", "anchor_note", "co_present", "user_city", "distance_km", "past_visit"):
            assert secret_k not in cep_grp["prompt_context"]
        assert "上海" not in str(cep_grp)
        assert "暖黄台灯" not in str(cep_grp)

        # P1 CEP async dispatch from a worker thread (no running loop in caller thread!)
        dispatched_box: list[Any] = []

        def _worker_emit() -> None:
            res = cbridge._on_cep_role_state_changed(
                {"kind": "room_sync", "schema": "companion.room-sync.v1", "role_id": "companion", "rooms": []}
            )
            dispatched_box.append(res)

        t = threading.Thread(target=_worker_emit)
        t.start()
        t.join(timeout=3.0)
        assert dispatched_box and dispatched_box[0].get("dispatched") == "main_loop"
        await asyncio.sleep(0.05)
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 6. /地图 足迹 album line deduplication (identical place/city/caption prefix)
# ---------------------------------------------------------------------------
def test_album_footprint_line_deduplicates_repeated_place_or_city() -> None:
    fmt = map_main.MapCompanionPlugin._format_album_footprint_line
    assert fmt({"place_name": "晨光公寓", "city": "晨光城", "caption": "晨光公寓 · 晴 -2°C"}) == "  · 晨光公寓 · 晴 -2°C"
    assert fmt({"place_name": "晨光公寓", "city": "晨光公寓", "caption": "晨光公寓 · 晨光公寓 · 晴 -2°C"}) == "  · 晨光公寓 · 晴 -2°C"
    assert fmt({"place_name": "晨光公寓", "city": "晨光城", "caption": "晨光公寓"}) == "  · 晨光公寓"
    assert fmt({"place_name": "晨光", "city": "晨光", "caption": "晨光公寓 · 晴 -2°C"}) == "  · 晨光 · 晨光公寓 · 晴 -2°C"
    assert fmt({"place_name": "", "city": "晨光城", "caption": "晨光城 - 午后咖啡"}) == "  · 晨光城 · 午后咖啡"
    assert fmt({"place_name": "海湾咖啡馆", "city": "晨光城", "caption": "拿铁与雨声"}) == "  · 海湾咖啡馆 · 拿铁与雨声"
