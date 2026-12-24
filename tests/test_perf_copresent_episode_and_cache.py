"""Tests for SQLite WAL tuning, async offload, ETag/gzip, prompt hygiene, co_present TTL & episode guard."""

from __future__ import annotations

import ast
import asyncio
import gzip
import json
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from bridges.companion_bridge import CompanionBridge
from core.map_service import MapCompanionService
from core.presence_fsm import compute_co_present_expires_at, is_co_present_expired
from core.sleep_sync import extract_active_episode_lock
from core.storage import MapStorage
from core.weather_service import WeatherInfo
from core.world_models import PresenceState
from transport.handlers_core import (
    _STATE_ETAG_CACHE,
    bootstrap as h_bootstrap,
    state as h_state,
    static_file as h_static_file,
)
from transport.http_core import NeutralRequest, RouterContext


def _iso_offset(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _make_service(tmpdir: str, *, hooks: dict | None = None, config=None) -> MapCompanionService:
    data_dir = Path(tmpdir) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "enabled": True,
        "default_world_preset": "cozy_apartment",
        "autonomous_roaming_enabled": True,
        "co_present_ttl_minutes": 90,
        **(config or {}),
    }
    svc = MapCompanionService(data_dir=data_dir, config=cfg, offline_weather_only=True)
    if hooks:
        svc.attach_hooks(**hooks)
    return svc


class TestPerfCoPresentEpisodeAndCache(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        _STATE_ETAG_CACHE.clear()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sqlite_wal_pragmas_indexes_transaction_and_checkpoint(self) -> None:
        db_path = Path(self._tmp.name) / "wal_check.sqlite3"
        storage = MapStorage(db_path)
        try:
            conn = storage._conn
            self.assertEqual(str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower(), "wal")
            self.assertEqual(int(conn.execute("PRAGMA busy_timeout").fetchone()[0]), 5000)
            self.assertEqual(int(conn.execute("PRAGMA temp_store").fetchone()[0]), 2)
            self.assertEqual(int(conn.execute("PRAGMA cache_size").fetchone()[0]), -32000)
            self.assertEqual(int(conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0]), 500)
            self.assertEqual(int(conn.execute("PRAGMA journal_size_limit").fetchone()[0]), 8388608)

            idx_rows = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
            self.assertTrue({"idx_places_world_id", "idx_transit_edges_world_id", "idx_indoor_spaces_world_id"} <= idx_rows)

            plan = " ".join(
                str(r[3]) for r in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM places WHERE world_id=?", ("w1",)).fetchall()
            )
            self.assertIn("idx_places_world_id", plan)

            rev0 = storage.write_revision
            try:
                with storage.transaction():
                    storage.save_setting("rollback_probe", "bad")
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            self.assertIsNone(storage.get_setting("rollback_probe"))

            with storage.transaction():
                storage.save_setting("commit_probe", "ok")
            self.assertEqual(storage.get_setting("commit_probe"), "ok")
            self.assertGreater(storage.write_revision, rev0)

            ckpt = storage.maintenance_checkpoint(truncate=True, optimize=True)
            self.assertEqual(ckpt.get("mode"), "TRUNCATE")
            self.assertIsNotNone(ckpt.get("durable"))
            self.assertTrue(ckpt.get("optimized"))
        finally:
            storage.close()

    def test_ast_zero_direct_blocking_storage_or_mood_calls_in_async_def(self) -> None:
        targets = [
            "core/services/state_snapshot.py",
            "core/services/presence_routine.py",
            "core/services/presence_itinerary.py",
            "core/services/presence_travel.py",
            "core/services/indoor_cobuild.py",
            "core/services/indoor_editing.py",
            "core/services/memory_chat.py",
            "core/world_snapshots.py",
            "bridges/scene_art_bridge.py",
        ]
        bad: list[str] = []

        def _scan_async_body(rel: str, node: ast.AST) -> None:
            for child in ast.iter_child_nodes(node):
                # Sync inner helpers/lambdas are offloaded via asyncio.to_thread()
                if isinstance(child, (ast.FunctionDef, ast.Lambda)):
                    continue
                if isinstance(child, ast.Call):
                    fn = child.func
                    if isinstance(fn, ast.Attribute):
                        if fn.attr in ("get_live_mood", "_resolve_live_mood"):
                            bad.append(f"{rel}:{child.lineno}:{fn.attr}")
                        elif isinstance(fn.value, ast.Attribute) and fn.value.attr == "storage":
                            bad.append(f"{rel}:{child.lineno}:self.storage.{fn.attr}")
                        elif isinstance(fn.value, ast.Name) and fn.value.id == "storage":
                            bad.append(f"{rel}:{child.lineno}:storage.{fn.attr}")
                _scan_async_body(rel, child)

        for rel in targets:
            tree = ast.parse((PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    _scan_async_body(rel, node)
        self.assertEqual(bad, [], f"Direct blocking calls in async def: {bad}")

    async def test_mood_ttl_cache_and_parallel_weather_gather(self) -> None:
        svc = _make_service(self._tmp.name)
        try:
            bridge = CompanionBridge(svc)
            calls = 0

            def fake_api_mood(**_kw):
                nonlocal calls
                calls += 1
                return {"mood_id": "calm", "mood_label": "平静", "mood_summary": "微风"}

            bridge._host_api = SimpleNamespace(get_live_mood=fake_api_mood)
            first = bridge.get_live_mood(role_id="r1")
            second = bridge.get_live_mood(role_id="r1")
            self.assertEqual(calls, 1)
            self.assertEqual(first["mood"], "calm")
            self.assertEqual(second["mood"], "calm")
            bridge.invalidate_mood_cache()
            bridge.get_live_mood(role_id="r1")
            self.assertEqual(calls, 2)

            svc.update_user_device_context({
                "available": True,
                "location": {"available": True, "lat": 35.68, "lng": 139.76, "city": "Tokyo"},
            })
            active = 0
            peak = 0

            async def slow_weather(lat: float, lng: float, **_kw):
                nonlocal active, peak
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.04)
                active -= 1
                return WeatherInfo(condition="晴朗", code="clear", temperature_c=22.0)

            svc.weather_service.get_weather = slow_weather  # type: ignore[method-assign]
            t0 = time.monotonic()
            snap = await svc.get_state(scope="private")
            elapsed = time.monotonic() - t0
            self.assertEqual(peak, 2, "Role and user weather fetches must run concurrently via asyncio.gather")
            self.assertLess(elapsed, 0.25)
            self.assertIn("scene_snapshot", snap)
        finally:
            svc.storage.close()

    async def test_mobile_snapshot_retries_changed_context_and_omits_heavy_reads(self) -> None:
        from dataclasses import replace
        from unittest.mock import patch
        from memory_fixture import private_target
        from transport.handlers_core import mobile_bundle

        svc = _make_service(self._tmp.name)
        try:
            ctx = RouterContext(SimpleNamespace(service=svc, bound_port=18768))
            rid, world, initial, place = svc.resolve_active_context()
            target = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != place.place_id)
            svc.attach_hooks(memory_target_fn=private_target("first"))
            request = NeutralRequest(transport="standalone", query={"include_bootstrap": "1"})
            started, release = asyncio.Event(), asyncio.Event()
            calls = []

            async def pause(*args, **kwargs):
                calls.append(kwargs["place_id"])
                if len(calls) == 1:
                    started.set()
                    await release.wait()
                return [{"id": kwargs["place_id"], "title": kwargs["place_id"]}]

            svc.attach_hooks(location_memory_querier=pause)
            pending = asyncio.create_task(mobile_bundle(ctx, request))
            await asyncio.wait_for(started.wait(), 3)
            svc.storage.upsert_presence(replace(initial, current_place_id=target.place_id, room_id=None))
            release.set()
            response = await pending
            assert response.status == 200
            result = response.body["data"]
            assert result["bootstrap"]["scene_snapshot"] == result["snapshot"]
            assert result["snapshot"]["place_id"] == target.place_id
            assert result["recent_memories_pins"][0]["id"] == target.place_id
            assert calls == [place.place_id, target.place_id]
            assert result["latest_sse_seq"] == svc.sse_hub.latest_seq
            check = NeutralRequest(transport="standalone", query=request.query, headers={"If-None-Match": response.headers["ETag"]})
            assert (await mobile_bundle(ctx, check)).status == 304
            assert len(calls) == 2
            svc.attach_hooks(memory_target_fn=lambda **kw: {})
            assert (await mobile_bundle(ctx, check)).status == 403
            svc.attach_hooks(memory_target_fn=private_target("second"))
            assert (await mobile_bundle(ctx, check)).status == 200
            svc.storage.upsert_presence(initial)
            lite = NeutralRequest(transport="standalone", query={"lite": "1", "include_bootstrap": "1"})
            with patch.object(svc, "get_bootstrap", side_effect=AssertionError("full bootstrap")), \
                    patch.object(svc, "get_state", side_effect=AssertionError("full state")), \
                    patch.object(svc.storage, "list_scene_messages", side_effect=AssertionError("messages")), \
                    patch.object(svc.storage, "list_journey_logs", side_effect=AssertionError("journal")), \
                    patch.object(svc, "get_scene_memories", side_effect=AssertionError("memory")):
                tiny = await mobile_bundle(ctx, lite)
            assert tiny.status == 200
            compact = tiny.body["data"]
            assert "bootstrap" not in compact and not compact["recent_memories_pins"]
            assert compact["indoor_summary"]["room_count"] > 0
            real_state = svc.get_state

            async def moving(**kwargs):
                result = await real_state(**kwargs)
                svc.bump_state_revision()
                return result

            with patch.object(svc, "get_state", side_effect=moving):
                response = await h_state(ctx, NeutralRequest(transport="standalone"))
            assert response.status == 200 and response.body["data"]["refresh_required"]
            assert "ETag" not in response.headers and "no-store" in response.headers["Cache-Control"]
        finally:
            svc.close()

    async def test_etag_304_gzip_immutable_static_and_compact_presence_tick(self) -> None:
        svc = _make_service(self._tmp.name)
        try:
            ctx = RouterContext(
                SimpleNamespace(
                    service=svc,
                    pages_dir=PLUGIN_ROOT / "pages" / "陪伴地图",
                    tunnel_manager=SimpleNamespace(status=lambda: {"status": "stopped", "public_url": ""}),
                    preferred_port=18768,
                    bound_port=18768,
                )
            )

            # 1. /bootstrap ETag + gzip -> 304 Not Modified -> 200 after write
            req1 = NeutralRequest(
                transport="standalone",
                method="GET",
                query={"scope": "private"},
                headers={"Accept-Encoding": "gzip"},
            )
            res1 = await h_bootstrap(ctx, req1)
            self.assertEqual(res1.status, 200)
            self.assertEqual(res1.headers.get("Content-Encoding"), "gzip")
            self.assertIn("ETag", res1.headers)
            etag1 = res1.headers["ETag"]
            decoded = json.loads(gzip.decompress(res1.body).decode("utf-8"))
            self.assertEqual(decoded["status"], "ok")
            self.assertLess(len(res1.body), len(gzip.decompress(res1.body)))

            req_304 = NeutralRequest(
                transport="standalone",
                method="GET",
                query={"scope": "private"},
                headers={"Accept-Encoding": "gzip", "If-None-Match": etag1},
            )
            res_304 = await h_bootstrap(ctx, req_304)
            self.assertEqual(res_304.status, 304)
            self.assertIsNone(res_304.body)

            # Mutate state -> revision bumps -> ETag changes -> HTTP 200
            svc.storage.save_setting("cache_bust_probe", "v2")
            svc.bump_state_revision()
            res2 = await h_bootstrap(ctx, req_304)
            self.assertEqual(res2.status, 200)
            self.assertNotEqual(res2.headers.get("ETag"), etag1)

            # 2. /state ETag + 304 + Dashboard keeps bare JSON envelope
            st_req = NeutralRequest(
                transport="standalone",
                method="GET",
                query={"scope": "private"},
                headers={"Accept-Encoding": "gzip"},
            )
            st_res = await h_state(ctx, st_req)
            self.assertEqual(st_res.status, 200)
            self.assertEqual(st_res.headers.get("Content-Encoding"), "gzip")
            st_304 = await h_state(
                ctx,
                NeutralRequest(
                    transport="standalone",
                    method="GET",
                    query={"scope": "private"},
                    headers={"If-None-Match": st_res.headers["ETag"]},
                ),
            )
            self.assertEqual(st_304.status, 304)

            dash_res = await h_state(
                ctx,
                NeutralRequest(transport="dashboard", method="GET", query={"scope": "private"}),
            )
            self.assertEqual(dash_res.status, 200)
            self.assertEqual(dash_res.kind, "json")

            # 3. Build-hashed ?v=4.0.0-a1b2c3d4 static JS immutable vs bare ?v=4.0.0 & unversioned no-cache
            js_v = await h_static_file(
                ctx,
                NeutralRequest(
                    transport="standalone",
                    method="GET",
                    query={"v": "4.0.0-a1b2c3d4"},
                    headers={"Accept-Encoding": "gzip"},
                    path_params={"path": "js/state-store.js"},
                ),
            )
            self.assertEqual(js_v.status, 200)
            self.assertEqual(js_v.headers.get("Cache-Control"), "public, max-age=31536000, immutable")
            self.assertEqual(js_v.headers.get("Content-Encoding"), "gzip")

            js_bare_ver = await h_static_file(
                ctx,
                NeutralRequest(
                    transport="standalone",
                    method="GET",
                    query={"v": "4.0.0"},
                    path_params={"path": "js/state-store.js"},
                ),
            )
            self.assertEqual(js_bare_ver.status, 200)
            self.assertEqual(js_bare_ver.headers.get("Cache-Control"), "no-cache")
            self.assertTrue(js_bare_ver.headers.get("ETag"))

            js_dev = await h_static_file(
                ctx,
                NeutralRequest(
                    transport="standalone",
                    method="GET",
                    query={},
                    path_params={"path": "js/state-store.js"},
                ),
            )
            self.assertEqual(js_dev.status, 200)
            self.assertEqual(js_dev.headers.get("Cache-Control"), "no-cache")

            # 4. tick() during in_transit pushes compact delta {presence, transit_progress} < 2 KB over WS & SSE
            world = svc.storage.list_worlds()[0]
            places = svc.storage.list_places(world.world_id)
            if len(places) >= 2:
                ws_events: list[tuple[str, dict]] = []

                async def _ws_cb(et: str, payload: dict) -> None:
                    ws_events.append((et, payload))

                svc.subscribe_ws(_ws_cb)
                await svc.start_travel({"to_place_id": places[1].place_id})
                ws_events.clear()
                before_seq = svc.sse_hub.latest_seq
                await svc.tick()
                tick_ws = [p for et, p in ws_events if et == "presence_tick"]
                self.assertTrue(tick_ws, "tick() must push presence_tick over WS during transit")
                delta = tick_ws[-1]
                self.assertIn("presence", delta)
                self.assertIn("transit_progress", delta)
                self.assertEqual(delta["transit_progress"]["journey_id"],
                                 svc.storage.get_presence(world.role_id).transit["journey_id"])
                from core.transit_leg import LEG_FIELDS
                for field in LEG_FIELDS:
                    self.assertIn(field, delta["transit_progress"])
                    self.assertEqual(delta["transit_progress"][field],
                                     svc.storage.get_presence(world.role_id).transit[field])
                self.assertNotIn("scene_snapshot", delta)
                self.assertLess(len(json.dumps(delta, ensure_ascii=False).encode("utf-8")), 2048)
                sse_events = svc.poll_sse_events(since_seq=before_seq, scope="private").get("events") or []
                ticks = [e for e in sse_events if e.get("type") == "presence_tick"]
                self.assertEqual(len(ticks), 1)
                self.assertEqual(ticks[0]["seq"], delta["seq"])
                self.assertEqual(ticks[0]["data"]["event_id"], delta["event_id"])
        finally:
            svc.storage.close()

    async def test_copresent_ttl_auto_release_unfreezes_itinerary_legs(self) -> None:
        from dataclasses import replace

        svc = _make_service(self._tmp.name, config={"co_present_ttl_minutes": 90})
        try:
            world = svc.storage.list_worlds()[0]
            places = svc.storage.list_places(world.world_id)
            self.assertGreaterEqual(len(places), 2)
            p0, p1 = places[0], places[1]

            # 1. Legacy stuck shared_watch row (co_present=1, empty co_present_expires_at, old updated_at)
            old_ts = _iso_offset(-130)
            stuck = PresenceState(
                role_id=world.role_id,
                world_id=world.world_id,
                current_place_id=p0.place_id,
                state="staying",
                activity="正在shared_watch中",
                co_present=True,
                co_present_expires_at="",
                updated_at=old_ts,
            )
            self.assertTrue(is_co_present_expired(stuck, default_ttl_minutes=90.0))
            svc.storage.upsert_presence(stuck)

            svc.storage.upsert_itinerary_leg(
                {
                    "id": "leg_unfreeze_1",
                    "role_id": world.role_id,
                    "world_id": world.world_id,
                    "place_id": p1.place_id,
                    "planned_depart_at": _iso_offset(-5),
                    "planned_arrive_at": _iso_offset(20),
                    "transit_mode": "walk",
                    "title": "散步买咖啡",
                    "status": "planned",
                }
            )

            res = await svc.advance_itinerary(role_id=world.role_id)
            self.assertTrue(res.get("advanced"), f"Stale co_present should auto-release and advance itinerary: {res}")
            cur_p = svc.storage.get_presence(world.role_id)
            self.assertIsNotNone(cur_p)
            self.assertFalse(cur_p.co_present)

            # 2. Fresh co_present stays locked; explicit together phase="end" releases immediately
            fresh_p = PresenceState(
                role_id=world.role_id,
                world_id=world.world_id,
                current_place_id=p0.place_id,
                state="staying",
                activity="正在shared_watch中",
                co_present=True,
                co_present_expires_at=compute_co_present_expires_at(ttl_minutes=90.0),
                updated_at=_iso_offset(0),
            )
            self.assertFalse(is_co_present_expired(fresh_p, default_ttl_minutes=90.0))
            svc.storage.upsert_presence(replace(fresh_p, activity="安静休整"))
            session = {"source": "together", "role_id": world.role_id, "activity": "shared_watch", "session_id": "fresh"}
            self.assertTrue((await svc.on_presence_interaction({**session, "phase": "start"}))["accepted"])
            svc.storage.upsert_itinerary_leg(
                {
                    "id": "leg_hold_1",
                    "role_id": world.role_id,
                    "world_id": world.world_id,
                    "place_id": p1.place_id,
                    "planned_depart_at": _iso_offset(-2),
                    "planned_arrive_at": _iso_offset(15),
                    "transit_mode": "walk",
                    "title": "去公园",
                    "status": "planned",
                }
            )
            held = await svc.advance_itinerary(role_id=world.role_id)
            self.assertFalse(held.get("advanced"))
            self.assertIn(held.get("reason"), ("guarded", "co_present_paused"))

            self.assertTrue((await svc.on_presence_interaction({**session, "phase": "end"}))["accepted"])
            after_end = svc.storage.get_presence(world.role_id)
            self.assertFalse(after_end.co_present)
            self.assertEqual(after_end.co_present_expires_at, "")
            self.assertNotIn("shared_watch", after_end.activity)
        finally:
            svc.storage.close()

    async def test_active_episode_guard_blocks_stroll_and_override(self) -> None:
        future_lock = _iso_offset(45)
        ep_state = {
            "active_episode": {
                "episode_id": "ep_dinner_1",
                "kind": "meal",
                "phase": "anticipating",
                "label": "晚饭前准备",
                "soft_lock_until": future_lock,
            }
        }
        pushed: list[dict] = []

        svc = _make_service(
            self._tmp.name,
            hooks={
                "companion_connected_fn": lambda: True,
                "companion_snapshot_fn": lambda *_a, **_kw: {"available": True, **ep_state},
                "live_mood_fn": lambda *_a, **_kw: {"synced": False},
                "presence_notify_fn": lambda payload: pushed.append(dict(payload)),
            },
        )
        try:
            lock = extract_active_episode_lock(svc._companion_snapshot_fn())
            self.assertTrue(lock["locked"])
            self.assertEqual(lock["domain"], "meal")

            world = svc.storage.list_worlds()[0]
            spaces = svc.storage.list_indoor_spaces(world.world_id)
            self.assertTrue(spaces)
            space = spaces[0]
            self.assertGreaterEqual(len(space.rooms), 2)
            r0 = space.rooms[0].room_id
            p = svc.storage.get_presence(world.role_id)
            p.current_place_id = space.place_id
            p.room_id = r0
            p.state = "staying"
            p.activity = "等待晚饭"
            p.updated_at = _iso_offset(-60)
            svc.storage.upsert_presence(p)

            res = await svc.sync_living_routine(role_id=world.role_id, force=True)
            self.assertFalse(res.get("moved"))
            self.assertEqual(res.get("reason"), "active_episode_guard")
            self.assertEqual(svc.storage.get_presence(world.role_id).room_id, r0)
            self.assertEqual(pushed, [], "active_episode_guard must NOT push conflicting mode=override presence")

            # Also blocks itinerary auto-depart while locked
            places = svc.storage.list_places(world.world_id)
            if len(places) >= 2:
                svc.storage.upsert_itinerary_leg(
                    {
                        "id": "leg_ep_guard",
                        "role_id": world.role_id,
                        "world_id": world.world_id,
                        "place_id": places[1].place_id,
                        "planned_depart_at": _iso_offset(-5),
                        "planned_arrive_at": _iso_offset(20),
                        "transit_mode": "walk",
                        "status": "planned",
                    }
                )
                it_res = await svc.advance_itinerary(role_id=world.role_id)
                self.assertEqual(it_res.get("reason"), "active_episode_guard")

            # Once episode lock expires, guard clears cleanly
            ep_state["active_episode"] = {
                "episode_id": "ep_dinner_1",
                "kind": "meal",
                "phase": "completed",
                "soft_lock_until": _iso_offset(-5),
            }
            self.assertFalse(extract_active_episode_lock(svc._companion_snapshot_fn())["locked"])
        finally:
            svc.storage.close()

    async def test_prompt_temp_part_and_group_scope_tool_gating(self) -> None:
        import main as map_main

        class FakeTextPart:
            def __init__(self, text: str = ""):
                self.text = text
                self._no_save = False

            def mark_as_temp(self):
                self._no_save = True
                return self

        class FakeToolSet:
            def __init__(self, tools):
                self.tools = list(tools)

        all_tools = [SimpleNamespace(name=n) for n in ["other_tool", *sorted(map_main.MAP_SKILL_TOOL_NAMES, reverse=True)]]
        shared_ts = FakeToolSet(all_tools)

        plugin = object.__new__(map_main.MapCompanionPlugin)
        plugin.enabled = True
        plugin.companion_bridge = SimpleNamespace(is_connected=False)
        plugin.service = SimpleNamespace(
            config={"enabled": True},
            build_standalone_ambient_context=lambda scope_kind="private": {
                "guidance": "STATIC GUIDANCE",
                "live_block": "LIVE SNAPSHOT NOW",
                "formatted": "STATIC GUIDANCE\nLIVE SNAPSHOT NOW",
            },
        )

        # 1. Standalone prompt injects live_block with .mark_as_temp() AND preserves all tools in private scope
        priv_req = SimpleNamespace(
            system_prompt="BASE",
            extra_user_content_parts=[],
            func_tool=shared_ts,
        )
        priv_event = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True)
        orig_part = map_main.AstrBotTextPart
        map_main.AstrBotTextPart = FakeTextPart
        try:
            await plugin.on_llm_request_ambient_world(priv_event, priv_req)
        finally:
            map_main.AstrBotTextPart = orig_part

        self.assertEqual(len(priv_req.extra_user_content_parts), 1)
        part = priv_req.extra_user_content_parts[0]
        self.assertTrue(part._no_save, "Standalone live world snapshot MUST call .mark_as_temp()")
        self.assertIn("LIVE SNAPSHOT NOW", part.text)
        priv_names = [t.name for t in priv_req.func_tool.tools]
        for heavy in map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS:
            self.assertIn(heavy, priv_names)
        # Deterministic sorted order for map tools
        priv_map_tools = [n for n in priv_names if n in map_main.MAP_SKILL_TOOL_NAMES]
        self.assertEqual(priv_map_tools, sorted(priv_map_tools))

        # 2. Group scope strips all 6 heavy authoring tools EVEN WHEN companion_bridge.is_connected is True
        plugin.companion_bridge = SimpleNamespace(is_connected=True)
        grp_req = SimpleNamespace(
            system_prompt="BASE",
            extra_user_content_parts=[],
            func_tool=shared_ts,
        )
        grp_event = SimpleNamespace(is_private_chat=lambda: False)
        await plugin.on_llm_request_ambient_world(grp_event, grp_req)
        self.assertEqual(grp_req.extra_user_content_parts, [], "No double-injection when bridge connected")
        grp_names = [t.name for t in grp_req.func_tool.tools]
        for heavy in map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS:
            self.assertNotIn(heavy, grp_names, f"Group scope must gate {heavy}")
        # Original shared ToolSet untouched (cloned, zero side-effect!)
        self.assertEqual(len(shared_ts.tools), len(all_tools))

        # Defense-in-depth runtime guard
        self.assertIsNotNone(plugin._group_scope_blocked_message(grp_event, "map_create_world"))
        self.assertIsNone(plugin._group_scope_blocked_message(priv_event, "map_create_world"))
