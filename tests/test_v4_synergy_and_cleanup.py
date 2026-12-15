"""Backend tests for map synergy (quick chat, wishlist pins, geo bridge) and cleanup refactors."""

from __future__ import annotations

import ast
import asyncio
from dataclasses import replace
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory_fixture import private_target  # noqa: E402
from bridges.memory_bridge import VALID_GEO_EVENT_KINDS, MemoryBridge
from bridges.scene_art_bridge import (
    MAX_BACKDROP_HISTORY,
    SCENE_PROMPT_LLM_TIMEOUT_S,
    SUPPORTED_NAI_MODELS,
    SceneArtBridge,
    build_scene_signature,
)
from bridges.web_server import MapWebServer
from core import city_seeds, living_routine, offline_packs, routine_constants, sleep_sync, worldpack
from core.geo_gateway import GeoGateway
from core.map_service import MAP_SKILL_TOOL_NAMES, MapCompanionService
import main as map_main


class _RecordingMemoryHost:
    def __init__(self) -> None:
        self.capsule_calls: list[dict[str, Any]] = []

    def record_capsule(
        self,
        *,
        role_id: str,
        user_id: str,
        title: str,
        content: str,
        capsule_kind: str = "landmark_visit",
        metadata: dict[str, Any] | None = None,
        source_plugin: str = "",
        geo_place_id: str = "",
        geo_place_name: str = "",
        geo_world_id: str = "",
        geo_city: str = "",
        geo_room_id: str = "",
        geo_room_name: str = "",
        geo_event_kind: str = "",
        lat: float = 0.0,
        lng: float = 0.0,
        source_surface: str = "",
        scope: str = "private",
        visibility: str = "",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        self.capsule_calls.append(
            {
                "role_id": role_id,
                "title": title,
                "content": content,
                "capsule_kind": capsule_kind,
                "metadata": dict(metadata or {}),
                "geo_event_kind": geo_event_kind,
                "geo_place_name": geo_place_name,
            }
        )
        return {"ok": True, "memory_id": "cap_rec_1"}


class TestMapSynergyAndCleanup(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.svc = MapCompanionService(
            data_dir=Path(self._tmp.name) / "data",
            config={"enabled": True, "default_preset": "modern_apartment"},
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    async def test_scene_chat_removes_canned_replies_and_routes_group_through_bridge(self) -> None:
        self.assertFalse(hasattr(self.svc, "_compose_contextual_reply"))

        # 1. Disconnected bridge/LLM returns honest unavailable (never fake canned persona replies!)
        rev_before = self.svc.storage.write_revision
        for probe in ("穿帮了哈哈", "真让人吃惊", "外面冷不冷", "今天好累"):
            res = await self.svc.scene_chat({"text": probe})
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "unavailable")
            self.assertIsNone(res["reply_message"])
            self.assertFalse(res["sync_to_qq"])
        self.assertEqual(self.svc.storage.write_revision, rev_before)

        # 2. Connected scene_chat_handler handles BOTH private (default sync_to_qq=False) and group scopes
        calls: list[dict[str, Any]] = []
        qq_sync_notes: list[str] = []
        cap_events: list[dict[str, Any]] = []

        async def _handler(payload: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
            calls.append({"payload": dict(payload), "snapshot": dict(snapshot)})
            return {"reply": f"真实回复({payload['scope']}): {payload['text']}", "mood": "warm"}

        async def _qq_sync(*, role_id: str | None = None, note: str = "") -> dict[str, Any]:
            qq_sync_notes.append(note)
            return {"ok": True, "connected": True}

        def _cap_emit(**kw: Any) -> dict[str, Any]:
            cap_events.append(kw)
            return {"emitted": True, "memory_id": "fixture_saved"}

        self.svc.attach_hooks(
            scene_chat_handler=_handler,
            scene_chat_qq_sync_fn=_qq_sync,
            memory_capsule_emitter=_cap_emit,
        )

        # Mode A default: sync_to_qq omitted -> False, silent memory sync active, structured streetview context passed
        r_priv = await self.svc.scene_chat(
            {
                "text": "这处街景光线真好看",
                "mode": "quick_chat",
                "context": {
                    "surface": "streetview",
                    "landmark_name": "鸭川河岸",
                    "room_name": "二楼露台",
                    "heading": 124.5,
                    "pitch": 6.0,
                    "fov": 75.0,
                    "lat": 35.6762,
                    "lng": 139.6503,
                },
            }
        )
        self.assertTrue(r_priv["ok"])
        self.assertFalse(r_priv["sync_to_qq"])
        self.assertFalse(r_priv["synced_to_qq"])
        self.assertTrue(r_priv["memory_synced"])
        self.assertEqual(calls[0]["payload"]["sync_to_qq"], False)
        self.assertEqual(calls[0]["payload"]["context"]["surface"], "streetview")
        self.assertEqual(calls[0]["payload"]["context"]["heading"], 124.5)
        self.assertEqual(calls[0]["payload"]["landmark_name"], "鸭川河岸")
        self.assertEqual(calls[0]["payload"]["room_name"], "二楼露台")
        self.assertEqual(
            calls[0]["payload"]["streetview"],
            {"location": "鸭川河岸", "heading": 124.5, "pitch": 6.0, "fov": 75.0},
        )
        self.assertEqual(qq_sync_notes, [])
        self.assertEqual(len(cap_events), 1)

        # Explicit sync_to_qq=True in private scope forwards flag + flat memory capsule fields
        r_qq = await self.svc.scene_chat(
            {
                "text": "同步一下这段回忆",
                "mode": "quick_chat",
                "sync_to_qq": True,
                "context": {
                    "surface": "memory_capsule",
                    "capsule_id": "mem_1",
                    "title": "海风慢步",
                    "snippet": "傍晚在海边一起听了浪声",
                },
            }
        )
        self.assertTrue(r_qq["ok"])
        self.assertTrue(r_qq["sync_to_qq"])
        self.assertEqual(calls[1]["payload"]["sync_to_qq"], True)
        self.assertEqual(calls[1]["payload"]["context"]["capsule_id"], "mem_1")
        self.assertEqual(calls[1]["payload"]["capsule_id"], "mem_1")
        self.assertEqual(calls[1]["payload"]["capsule_title"], "海风慢步")
        self.assertEqual(calls[1]["payload"]["memory_snippet"], "傍晚在海边一起听了浪声")

        # Group scope MUST route through scene_chat_handler (no longer hard-skipped!),
        # with sanitized snapshot and sync_to_qq forced False
        r_grp = await self.svc.scene_chat(
            {
                "text": "大家好呀",
                "scope": "group",
                "sync_to_qq": True,
                "reply_text_override": "SHOULD_BE_IGNORED",
            }
        )
        self.assertTrue(r_grp["ok"])
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2]["payload"]["scope"], "group")
        self.assertFalse(calls[2]["payload"]["sync_to_qq"])
        self.assertIsNone(calls[2]["snapshot"]["user_live_context"])
        self.assertNotIn("SHOULD_BE_IGNORED", r_grp["reply_message"]["text"])
        self.assertFalse(r_qq["synced_to_qq"])
        self.assertEqual(r_qq["delivery_status"], "unknown")
        self.assertFalse(qq_sync_notes)
        marker = r_qq["reply_message"]["text"]
        for public in (
            calls[2], await self.svc.get_bootstrap(scope="group"), await self.svc.get_state(scope="group"),
            await self.svc.build_text_summary(scope="group"), self.svc.poll_sse_events(scope="group"),
        ):
            self.assertNotIn(marker, json.dumps(public, ensure_ascii=False))

    async def test_quick_chat_retries_preserve_distinct_operations_and_durable_replies(self) -> None:
        from core.services.role_scope import bind_memory_target

        rid, world, _, place = self.svc.resolve_active_context()
        delivered, remembered = [], []

        async def reply(payload, snapshot):
            delivered.append(payload["request_id"])
            await asyncio.sleep(0)
            return {"reply": payload["text"], "delivered": True, "history_recorded": True}

        self.svc.attach_hooks(
            scene_chat_handler=reply,
            memory_capsule_emitter=lambda **kw: remembered.append(kw["extra_meta"]["idempotency_key"]) or {"queued": True},
        )
        common = "这段正文的开头相同" * 14
        target = dict(mode="quick_chat", sync_to_qq=True, role_id=rid, world_id=world.world_id, place_id=place.place_id)
        payloads = [dict(target, request_id=suffix, text=common + suffix) for suffix in ("A", "B")]
        auth = private_target("owner")(role_id=rid)
        with bind_memory_target(auth):
            answers = await asyncio.gather(*(self.svc.scene_chat(p) for p in payloads for _ in range(10)))
            assert all(row["delivered"] and row["history_recorded"] for row in answers)
            assert len({row["reply_message"]["id"] for row in answers}) == 2
            assert sum(1 for row in answers if row["deduplicated"]) == 18
            assert len(self.svc.storage.list_scene_messages(world.world_id)) == 4
            with self.assertRaises(ValueError):
                await self.svc.scene_chat({**payloads[0], "text": "changed"})
            self.svc.close()
            self.svc = MapCompanionService(data_dir=Path(self._tmp.name) / "data", offline_weather_only=True)
            retry = await self.svc.scene_chat(payloads[0])
            assert retry["reply_message"] == answers[0]["reply_message"]
        assert sorted(delivered) == ["A", "B"]
        assert len(remembered) == len(set(remembered)) == 2
        with bind_memory_target(private_target("another")(role_id=rid)):
            assert not self.svc.storage.list_scene_messages(world.world_id)
            unknown = await self.svc.scene_chat(payloads[0])
            assert not unknown["ok"] and unknown["reply_message"] is None
            assert (await self.svc.scene_chat(payloads[0]))["status"] == "unknown"

    async def test_interrupted_or_rebound_chat_never_dispatches_twice(self) -> None:
        calls = []
        started = asyncio.Event()
        finish = asyncio.Event()

        async def delayed(payload, snapshot):
            calls.append(payload["request_id"])
            started.set()
            await finish.wait()
            return {"reply": "first window", "delivered": True}

        self.svc.attach_hooks(memory_target_fn=private_target("one"), scene_chat_handler=delayed)
        payload = dict(mode="quick_chat", text="long operation", request_id="cancel", sync_to_qq=True)
        pending = asyncio.create_task(self.svc.scene_chat(payload))
        await asyncio.wait_for(started.wait(), 2)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        assert (await self.svc.scene_chat(payload))["status"] == "unknown"
        started.clear()
        payload["request_id"] = "rebind"
        pending = asyncio.create_task(self.svc.scene_chat(payload))
        await asyncio.wait_for(started.wait(), 2)
        self.svc.attach_hooks(memory_target_fn=private_target("two"))
        finish.set()
        with self.assertRaises(ValueError):
            await pending
        _, world, _, _ = self.svc.resolve_active_context()
        assert not self.svc.storage.list_scene_messages(world.world_id)
        self.svc.attach_hooks(memory_target_fn=private_target("one"))
        assert (await self.svc.scene_chat(payload))["status"] == "unknown"
        assert calls == ["cancel", "rebind"]

    async def test_delayed_chat_does_not_restore_old_position_or_status(self) -> None:
        svc = self.svc
        rid, world, initial, place = svc.resolve_active_context()
        waits = {text: asyncio.Event() for text in ("a", "b")}
        entered = asyncio.Queue()

        async def reply(payload, snapshot):
            text = payload["text"]
            entered.put_nowait(text)
            await waits[text].wait()
            return {"reply": f"private-{text}", "mood": "happy", "history_recorded": True}

        svc.attach_hooks(scene_chat_handler=reply)
        first = asyncio.create_task(svc.scene_chat({"text": "a"}))
        self.assertEqual(await entered.get(), "a")
        second = asyncio.create_task(svc.scene_chat({"text": "b"}))
        self.assertEqual(await entered.get(), "b")
        revised = replace(initial, queued_next_place_id="next", status_line="current", mood="calm")
        svc.storage.upsert_presence(revised)
        waits["b"].set()
        self.assertTrue((await second)["history_recorded"])
        self.assertEqual(svc.storage.get_presence(rid), revised)
        await svc.switch_world({"preset_id": "campus_town"})
        current = svc.storage.get_presence(rid)
        waits["a"].set()
        self.assertFalse((await first)["active_scene"])
        self.assertEqual(svc.storage.get_presence(rid), current)
        old = svc.storage.list_scene_messages(world.world_id, place_id=place.place_id)
        self.assertTrue({"private-a", "private-b"}.issubset({message.text for message in old}))

    async def test_indoor_ai_remodel_honest_unavailable_and_zero_storage_mutation(self) -> None:
        _, world, _, _ = self.svc.resolve_active_context()
        spaces_before = self.svc.storage.list_indoor_spaces(world.world_id)
        furn_before = [len(rm.furniture) for rm in spaces_before[0].rooms]
        snaps_before = self.svc.storage.list_world_snapshots(world.role_id)
        rev_before = self.svc.storage.write_revision

        # Negation prompt ("不要钢琴") without LLM MUST NOT add a piano or a potted plant!
        res_neg = await self.svc.ai_remodel_indoor_space({"instruction": "不要钢琴"})
        self.assertFalse(res_neg["ok"])
        self.assertEqual(res_neg["reason"], "llm_unavailable")
        self.assertFalse(res_neg["used_llm"])
        self.assertNotIn("draft_space", res_neg)

        res_other = await self.svc.ai_remodel_indoor_space({"instruction": "帮我微调一下采光"})
        self.assertFalse(res_other["ok"])
        self.assertEqual(res_other["reason"], "llm_unavailable")

        spaces_after = self.svc.storage.list_indoor_spaces(world.world_id)
        furn_after = [len(rm.furniture) for rm in spaces_after[0].rooms]
        snaps_after = self.svc.storage.list_world_snapshots(world.role_id)
        self.assertEqual(furn_after, furn_before)
        self.assertEqual(len(snaps_after), len(snaps_before))
        self.assertEqual(self.svc.storage.write_revision, rev_before)

        # Malformed LLM reply also returns llm_unavailable with ZERO storage mutation
        async def _bad_llm(_sys: str, _usr: str) -> str:
            return "not-json"

        self.svc._llm_callable = _bad_llm
        res_bad = await self.svc.ai_remodel_indoor_space({"instruction": "不要钢琴"})
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["reason"], "llm_unavailable")
        self.assertEqual(self.svc.storage.write_revision, rev_before)

    async def test_wishlist_pin_persistence_api_geo_bridge_and_group_gating(self) -> None:
        self.assertIn("wishlist", VALID_GEO_EVENT_KINDS)
        self.assertIn("map_world_edit", MAP_SKILL_TOOL_NAMES)
        self.assertIn("map_world_edit", map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS)

        host = _RecordingMemoryHost()
        mem_bridge = MemoryBridge(self.svc)
        mem_bridge.get_external_bridge = lambda: host
        self.svc.attach_hooks(memory_target_fn=private_target(), memory_capsule_emitter=mem_bridge.emit_capsule)

        web = MapWebServer(self.svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(web._build_app())) as client:
            # 1. Add wishlist pin via REST API
            r_add = await client.post(
                "/api/wishlist/manage",
                json={"action": "add", "name": "京都哲学之道", "city": "京都", "lat": 35.0262, "lng": 135.7955, "note": "春天一起看樱花"},
            )
            self.assertEqual(r_add.status, 200)
            d_add = (await r_add.json())["data"]
            self.assertTrue(d_add["ok"])
            self.assertEqual(d_add["pin"]["status"], "want")
            self.assertEqual(d_add["place"]["kind"], "wishlist")
            self.assertEqual(d_add["place"]["wishlist_status"], "want")
            self.assertNotIn("春天一起看樱花", d_add["place"]["summary"])
            self.assertNotIn("春天一起看樱花", d_add["place"]["description"])
            for data in (await self.svc.get_bootstrap(scope="group"), await self.svc.get_state(scope="group"),
                         self.svc.export_world_json(names=True)):
                self.assertNotIn("春天一起看樱花", json.dumps(data, ensure_ascii=False))
                self.assertNotIn("京都哲学之道", json.dumps(data, ensure_ascii=False))
            self.assertEqual(len(host.capsule_calls), 1)
            self.assertEqual(host.capsule_calls[0]["geo_event_kind"], "wishlist")
            self.assertEqual(host.capsule_calls[0]["metadata"]["geo_event_kind"], "wishlist")

            # 2. Check-off ("想去" -> "已打卡")
            wish_id = d_add["pin"]["wishlist_id"]
            r_chk = await client.post(
                "/api/wishlist/manage",
                json={"action": "checkin", "wishlist_id": wish_id},
            )
            self.assertEqual(r_chk.status, 200)
            d_chk = (await r_chk.json())["data"]
            self.assertEqual(d_chk["pin"]["status"], "visited")
            self.assertEqual(d_chk["place"]["wishlist_status"], "visited")
            self.assertEqual(len(host.capsule_calls), 2)
            self.assertEqual(host.capsule_calls[1]["geo_event_kind"], "wishlist")
            repeated = self.svc.manage_wishlist({"action": "checkin", "wishlist_id": wish_id})
            self.assertFalse(repeated["changed"])
            self.assertEqual(len(host.capsule_calls), 2)

            # 3. GET /api/wishlist returns persisted pins in private, empty in group
            r_list = await client.get("/api/wishlist")
            self.assertEqual((await r_list.json())["data"]["visited_count"], 1)
            r_grp_list = await client.get("/api/wishlist?scope=group")
            self.assertEqual((await r_grp_list.json())["data"]["items"], [])

            # 4. Group mutation refused
            r_grp_add = await client.post(
                "/api/wishlist/manage",
                json={"action": "add", "name": "秘密地点", "scope": "group"},
            )
            self.assertTrue((await r_grp_add.json())["data"]["refused"])

            # 5. Remove wishlist pin
            r_rm = await client.post(
                "/api/wishlist/manage",
                json={"action": "remove", "wishlist_id": wish_id},
            )
            self.assertTrue((await r_rm.json())["data"]["removed"])

        # 6. Standalone (memory_companion absent): graceful no-op with zero crash
        standalone_bridge = MemoryBridge(self.svc)
        standalone_bridge.get_external_bridge = lambda: None
        self.svc.attach_hooks(memory_capsule_emitter=standalone_bridge.emit_capsule)
        res_sa = self.svc.manage_wishlist({"action": "add", "name": "海边灯塔", "lat": 0, "lng": 0})
        self.assertTrue(res_sa["ok"])
        self.assertEqual(res_sa["geo_bridge"]["reason"], "standalone")

        # 7. LLM tool group-scope gating & private execution (unlock architect tool first)
        await self.svc.toggle_skill_tools({"tool_name": "map_manage_wishlist", "enabled": True})
        plugin = object.__new__(map_main.MapCompanionPlugin)
        plugin.service = self.svc
        grp_ev = SimpleNamespace(is_private_chat=lambda: False)
        priv_ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True)
        blocked_msg = await plugin.map_manage_wishlist(grp_ev, action="add", place_name="群聊拦截测试")
        self.assertIn("仅在私聊", blocked_msg)
        ok_msg = await plugin.map_manage_wishlist(priv_ev, action="list")
        self.assertIn("海边灯塔", ok_msg)

    async def test_visited_wish_keeps_history_and_stale_invite_cannot_depart(self) -> None:
        svc = self.svc
        rid, world, presence, _ = svc.resolve_active_context()
        target = {"role_id": rid, "world_id": world.world_id}
        before = svc.list_wishlist(**target)
        created = svc.manage_wishlist({**target, "action": "add", "name": "book shop",
                                       "lat": 23.2, "lng": 112.4, "note": "private-test"})
        pid = created["pin"]["place_id"]
        visit = svc.manage_wishlist({**target, "action": "checkin", "place_id": pid})
        late = svc.manage_wishlist({**target, "action": "add", "place_id": pid, "note": "old"})
        self.assertFalse(late["changed"])
        self.assertEqual(late["pin"], visit["pin"])
        self.assertEqual(late["world_revision"], svc.list_wishlist(**target)["world_revision"])
        self.assertNotEqual(late["world_revision"], before["world_revision"])
        self.assertNotIn("private-test", str(svc.poll_sse_events()))
        with self.assertRaisesRegex(ValueError, "世界内容已更新"):
            await svc.start_travel({**target, "to_place_id": pid, "base_world_revision": before["world_revision"]})
        self.assertEqual(svc.storage.get_presence(rid), presence)

    async def test_wishlist_pending_coordinates_owner_checks_and_retryable_reads(self) -> None:
        from transport.handlers_core import wishlist_list
        from transport.http_core import NeutralRequest

        svc = self.svc
        _, world, _, _ = svc.resolve_active_context()
        before = svc.storage.list_places(world.world_id)
        pending = svc.manage_wishlist({"name": "书店", "city": "甲"})["pin"]
        self.assertTrue(pending["location_pending"])
        self.assertIsNone(pending["lat"])
        self.assertEqual(before, svc.storage.list_places(world.world_id))
        with self.assertRaises(ValueError):
            svc.manage_wishlist({"name": "书店", "city": "乙", "lat": 0})
        with patch.object(svc.storage, "upsert_wishlist_pin", side_effect=OSError):
            with self.assertRaises(OSError):
                svc.manage_wishlist({"name": "书店", "city": "乙", "lat": 0, "lng": 0})
        self.assertEqual(before, svc.storage.list_places(world.world_id))
        located = svc.manage_wishlist({"name": "书店", "city": "乙", "lat": 0, "lng": 0})["pin"]
        self.assertNotEqual(pending["wishlist_id"], located["wishlist_id"])
        self.assertEqual((located["lat"], located["lng"]), (0, 0))
        for params in ({"name": "书店"}, {"wishlist_id": "missing", "name": "书店"},
                       {"wishlist_id": located["wishlist_id"], "role_id": "other"}):
            with self.assertRaises(ValueError):
                svc.manage_wishlist({"action": "remove", **params})
        for transport in ("standalone", "dashboard"):
            req = NeutralRequest(transport=transport)
            with patch.object(svc, "list_wishlist", side_effect=OSError("internal")):
                response = await wishlist_list(SimpleNamespace(service=svc), req)
                self.assertEqual(response.status, 503)
                self.assertIn("重试", response.body["message"])
                self.assertNotIn("internal", response.body["message"])
            recovered = await wishlist_list(SimpleNamespace(service=svc), req)
            self.assertEqual(recovered.body["data"]["total"], 2)

    def test_modular_scene_art_facade_and_deduplicated_tables(self) -> None:
        # 1. SceneArtBridge facade parity & clean submodule layout
        self.assertEqual(SCENE_PROMPT_LLM_TIMEOUT_S, 90.0)
        self.assertEqual(MAX_BACKDROP_HISTORY, 8)
        self.assertTrue(len(SUPPORTED_NAI_MODELS) >= 6)
        self.assertTrue(callable(build_scene_signature))
        bridge = SceneArtBridge(self.svc)
        for method in (
            "generate_scene_art",
            "preview_scene_prompt",
            "generate_illustrated_floorplan",
            "generate_illustrated_vector_map",
            "edit_backdrop_with_mask",
            "sync_scene_to_chat",
            "sync_scene_to_qq",
            "submit_art_job",
            "maybe_auto_generate_scene_art",
        ):
            self.assertTrue(callable(getattr(bridge, method, None)), f"Missing SceneArtBridge.{method}")

        # Zero direct blocking self.storage.* calls inside async def across bridges/scene_art/*.py
        sub_dir = ROOT / "bridges" / "scene_art"
        sub_files = sorted(sub_dir.glob("*.py"))
        self.assertGreaterEqual(len(sub_files), 5)
        bad: list[str] = []

        def _scan(rel: str, node: ast.AST) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.Lambda)):
                    continue
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                    v = child.func.value
                    if isinstance(v, ast.Attribute) and v.attr == "storage":
                        bad.append(f"{rel}:{child.lineno}:self.storage.{child.func.attr}")
                _scan(rel, child)

        for sf in sub_files:
            tree = ast.parse(sf.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                if isinstance(n, ast.AsyncFunctionDef):
                    _scan(sf.relative_to(ROOT).as_posix(), n)
        self.assertEqual(bad, [])

        # 2. Deduplicated outing mapping is identical object across living_routine & sleep_sync
        self.assertIs(living_routine._OUTING_KIND_TO_PLACE_KINDS, routine_constants.OUTING_KIND_TO_PLACE_KINDS)
        self.assertIs(sleep_sync._OUTING_KIND_PLACE_KINDS, routine_constants.OUTING_KIND_TO_PLACE_KINDS)

        # 3. Unified canonical city seed tables across geo_gateway, offline_packs, worldpack
        self.assertIs(GeoGateway._CURATED_CITIES, city_seeds.CURATED_CITIES)
        self.assertIs(offline_packs.CURATED_OFFLINE_CITIES, city_seeds.CURATED_OFFLINE_CITIES)
        self.assertIs(worldpack._REAL_CITY_SEEDS, city_seeds.REAL_CITY_SEEDS)
        self.assertEqual(len(GeoGateway._CURATED_CITIES), 41)
        self.assertEqual(len(offline_packs.CURATED_OFFLINE_CITIES), 72)
        self.assertEqual(len(worldpack._REAL_CITY_SEEDS), 24)
        self.assertIsNotNone(city_seeds.lookup_city_seed("上海"))
        self.assertIsNotNone(city_seeds.lookup_city_seed("tokyo"))
