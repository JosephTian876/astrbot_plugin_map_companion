"""v2.4.1 Backend Preferences & Three-Plugin Bidirectional Synergy tests.

Covers all 3 v2.4.1 backend deliverables:
1. Server-Persisted ``ui_prefs`` (SQLite ``ui_prefs`` table, ``GET/POST /api/ui/prefs``,
   Dashboard ``/astrbot_plugin_map_companion/page/ui/prefs``, ``bootstrap`` & ``state``
   embedding, ``dismissed_hints`` union merge & ``reset_hints``, ``onboarding_*``,
   and bidirectional ``route_line_mode`` sync with ``_conf_schema.json`` & ``/api/settings/update``).
2. Bidirectional Real Memory Capsules from ``memory_companion``
   (``MemoryBridge.query_location_memories``, async ``query_geo_memories`` + ``search``,
   timeout guard, short-TTL caching & invalidation, strict ``scope=group`` zero-leak
   isolation, standalone fallback, ``GET /api/scene/memories``, Dashboard bridge, and
   ``memory_capsules`` in ``/api/scene`` & ``/api/bootstrap``).
3. Unified Landmark Photo Wall API (``GET /api/photos`` + Dashboard ``/page/photos``,
   combining uploaded ``photo_pins`` + ``travel_album`` scene illustrations, exact schema
   fields including ``photo_key``/``cache_key`` & optional ``?data=1``, ``world_id``/``place_id``
   filtering, deduplication, ``scope=group`` privacy, and clean ``total: 0`` empty metadata).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory_fixture import private_target  # noqa: E402
from bridges.memory_bridge import MemoryBridge  # noqa: E402
from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from main import MapCompanionPlugin  # noqa: E402


def _make_png(rgb: tuple[int, int, int] = (92, 168, 214), size: tuple[int, int] = (48, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


class _FakeMemoryCompanionBridge:
    """Mimics live ``astrbot_plugin_memory_companion.core.bridge.MemoryCompanionBridge``."""

    def __init__(
        self,
        *,
        geo_items: list[dict[str, Any]] | None = None,
        search_items: list[dict[str, Any]] | None = None,
        delay_seconds: float = 0.0,
        raise_on_call: bool = False,
    ) -> None:
        self.geo_items = list(geo_items or [])
        self.search_items = list(search_items or [])
        self.delay_seconds = delay_seconds
        self.raise_on_call = raise_on_call
        self.geo_calls: list[dict[str, Any]] = []
        self.search_calls: list[dict[str, Any]] = []

    async def query_geo_memories(
        self,
        *,
        user_id: str = "",
        owner_bot_id: str = "",
        persona_id: str = "",
        role_id: str = "",
        geo_place_id: str = "",
        geo_world_id: str = "",
        geo_city: str = "",
        source_surface: str = "",
        scope: str = "private",
        group_id: str = "",
        session_id: str = "",
        bot_id: str = "",
        platform: str = "",
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        self.geo_calls.append(
            {
                "user_id": user_id,
                "geo_place_id": geo_place_id,
                "geo_world_id": geo_world_id,
                "geo_city": geo_city,
                "scope": scope,
                "limit": limit,
            }
        )
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.raise_on_call:
            raise RuntimeError("simulated memory_companion geo error")
        return list(self.geo_items)[:limit]

    async def search(
        self,
        query: str,
        *,
        session_context: dict[str, Any] | None = None,
        top_k: int | None = None,
        p5_attestation: Any = None,
        p5_attestation_consumer: Any = None,
    ) -> list[dict[str, Any]]:
        self.search_calls.append(
            {
                "query": query,
                "session_context": dict(session_context or {}),
                "top_k": top_k,
            }
        )
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if self.raise_on_call:
            raise RuntimeError("simulated memory_companion search error")
        lim = top_k or 8
        return list(self.search_items)[:lim]

    async def record_persona_life(
        self,
        *,
        content: str,
        metadata: dict[str, Any] | None = None,
        source_plugin: str = "",
    ) -> dict[str, Any]:
        return {"ok": True, "content": content, "metadata": metadata, "source_plugin": source_plugin}


class _FakeDashboardRequest:
    """Minimal mock request object matching AstrBot Quart/Starlette request helpers."""

    def __init__(
        self,
        *,
        method: str = "GET",
        args: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> None:
        self.method = method
        self.args = dict(args or {})
        self.query_params = dict(args or {})
        self._json_body = dict(json_body or {})

    async def get_json(self, silent: bool = True) -> dict[str, Any]:
        return dict(self._json_body)


class _FakeAstrBotContext:
    def __init__(self) -> None:
        self.registered: dict[str, tuple[Any, list[str], str]] = {}

    def register_web_api(self, path: str, handler: Any, methods: list[str], desc: str) -> None:
        self.registered[path] = (handler, list(methods), desc)


class TestV241PrefsAndSynergyHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18765},
            offline_weather_only=True,
        )
        self.memory_bridge = MemoryBridge(self.svc)
        self.scene_art_bridge = SceneArtBridge(self.svc)
        self.fake_mc = _FakeMemoryCompanionBridge(
            geo_items=[
                {
                    "id": "mc_geo_1",
                    "scope": "private",
                    "visibility": "private_pair",
                    "content": "我们在海滨客厅的落地窗边一起喝了桂花乌龙茶。",
                    "canonical_summary": "海滨客厅窗边喝桂花乌龙茶",
                    "created_at": "2026-12-01T14:20:00+08:00",
                    "metadata": {
                        "title": "窗边热茶时光",
                        "room_name": "暖光客厅",
                        "furniture": "茶几",
                        "emotion": "温暖",
                    },
                    "geo": {
                        "geo_place_name": "晨光海滨公寓",
                        "geo_city": "晨光海滨城",
                    },
                }
            ],
            search_items=[
                {
                    "id": "mc_search_1",
                    "scope": "private",
                    "visibility": "private_pair",
                    "content": "那天聊起晨光海滨城的日落，约定周末一起去海边散步。",
                    "canonical_summary": "约定周末去海边散步看日落",
                    "occurred_at": "2026-11-30T18:45:00+08:00",
                    "metadata": {
                        "emotion": "期待",
                    },
                },
                {
                    "id": "mc_group_leak",
                    "scope": "group",
                    "visibility": "group_public",
                    "content": "群聊里的闲聊不应混入私密地点胶囊",
                    "created_at": "2026-11-29T10:00:00+08:00",
                },
            ],
        )

        # Patch live bridge discovery on this instance via hook + companion snapshot
        self._orig_get_ext = self.memory_bridge.get_external_bridge
        self.memory_bridge.get_external_bridge = lambda: self.fake_mc  # type: ignore[method-assign]

        self.svc.attach_hooks(
            memory_target_fn=private_target("test_user_42"),
            memory_recorder=self.memory_bridge.record_memory,
            memory_querier=self.memory_bridge.query_place_memories,
            location_memory_querier=self.memory_bridge.query_location_memories,
            memory_connected_fn=lambda: self.memory_bridge.is_connected,
            memory_cache_invalidator=self.memory_bridge.invalidate_location_cache,
            memory_capsule_emitter=self.memory_bridge.emit_capsule,
            companion_snapshot_fn=lambda: {"connected": True, "user_id": "test_user_42"},
        )
        self.web_server = MapWebServer(
            self.svc,
            host="127.0.0.1",
            port=18765,
            pages_dir=ROOT / "pages" / "陪伴地图",
            scene_art_bridge=self.scene_art_bridge,
        )
        return self.web_server._build_app()

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    # ---------------------------------------- 1. Server-Persisted ui_prefs
    async def test_conf_schema_and_ui_prefs_persistence_roundtrip(self) -> None:
        raw_schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        schema = {}
        for k, v in raw_schema.items():
            if isinstance(v, dict) and v.get("type") == "object" and isinstance(v.get("items"), dict):
                schema.update(v["items"])
            else:
                schema[k] = v
        self.assertIn("route_line_mode", schema)
        self.assertEqual(schema["route_line_mode"]["default"], "arc_3d")
        self.assertEqual(
            schema["route_line_mode"]["options"],
            ["arc_3d", "ground_xray", "hover_only", "nav_on_demand"],
        )

        # Default GET /api/ui/prefs
        resp = await self.client.get("/api/ui/prefs")
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(
            body["data"],
            {
                "dismissed_hints": [],
                "onboarding_completed": False,
                "onboarding_version": 0,
                "route_line_mode": "arc_3d",
            },
        )

        # POST union-merges dismissed_hints + sets onboarding + route_line_mode
        resp = await self.client.post(
            "/api/ui/prefs",
            json={
                "dismissed_hints": ["map_drag_tip", "fog_tip"],
                "onboarding_completed": True,
                "onboarding_version": 2,
                "route_line_mode": "ground_xray",
            },
        )
        self.assertEqual(resp.status, 200)
        data = (await resp.json())["data"]
        self.assertEqual(data["dismissed_hints"], ["map_drag_tip", "fog_tip"])
        self.assertTrue(data["onboarding_completed"])
        self.assertEqual(data["onboarding_version"], 2)
        self.assertEqual(data["route_line_mode"], "ground_xray")

        # Second POST merges new hint without dropping existing ones or duplicating
        resp = await self.client.post(
            "/api/ui/prefs",
            json={"dismissed_hints": ["fog_tip", "indoor_tip"]},
        )
        self.assertEqual(resp.status, 200)
        data = (await resp.json())["data"]
        self.assertEqual(data["dismissed_hints"], ["map_drag_tip", "fog_tip", "indoor_tip"])
        self.assertTrue(data["onboarding_completed"])
        self.assertEqual(data["route_line_mode"], "ground_xray")

        # Reflected inside /api/bootstrap and /api/state AND config.route_line_mode
        boot = (await (await self.client.get("/api/bootstrap")).json())["data"]
        self.assertEqual(boot["ui_prefs"]["dismissed_hints"], ["map_drag_tip", "fog_tip", "indoor_tip"])
        self.assertEqual(boot["ui_prefs"]["route_line_mode"], "ground_xray")
        self.assertEqual(boot["config"]["route_line_mode"], "ground_xray")

        state = (await (await self.client.get("/api/state")).json())["data"]
        self.assertEqual(state["ui_prefs"]["onboarding_completed"], True)
        self.assertEqual(state["ui_prefs"]["route_line_mode"], "ground_xray")

        # Bidirectional sync from /api/settings/update -> ui_prefs
        upd = (
            await (
                await self.client.post("/api/settings/update", json={"route_line_mode": "hover_only"})
            ).json()
        )["data"]
        self.assertEqual(upd["config"]["route_line_mode"], "hover_only")
        self.assertEqual(upd["ui_prefs"]["route_line_mode"], "hover_only")

        # Verify SQLite persistence across brand-new service restart (iframe reload proof!)
        reloaded_svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18765},
            offline_weather_only=True,
        )
        try:
            reloaded_prefs = reloaded_svc.get_ui_prefs()
            self.assertEqual(reloaded_prefs["dismissed_hints"], ["map_drag_tip", "fog_tip", "indoor_tip"])
            self.assertTrue(reloaded_prefs["onboarding_completed"])
            self.assertEqual(reloaded_prefs["onboarding_version"], 2)
            self.assertEqual(reloaded_prefs["route_line_mode"], "hover_only")
            self.assertEqual(reloaded_svc._public_config()["route_line_mode"], "hover_only")
        finally:
            reloaded_svc.close()

        # reset_hints clears dismissed_hints cleanly
        reset_res = (
            await (await self.client.post("/api/ui/prefs", json={"reset_hints": True})).json()
        )["data"]
        self.assertEqual(reset_res["dismissed_hints"], [])
        self.assertEqual(reset_res["route_line_mode"], "hover_only")

        # Invalid route_line_mode normalizes safely to arc_3d
        norm_res = (
            await (await self.client.post("/api/ui/prefs", json={"route_line_mode": "invalid_xyz"})).json()
        )["data"]
        self.assertEqual(norm_res["route_line_mode"], "arc_3d")

        # SSE ui_prefs_updated event emitted on POST /api/ui/prefs
        sub = self.svc.sse_hub.subscribe(scope_kind="private")
        try:
            await self.client.post("/api/ui/prefs", json={"dismiss_hint": "sse_hint_check"})
            raw_frame = sub.queue.get_nowait()
            self.assertIsNotNone(raw_frame)
            text_frame = raw_frame.decode("utf-8")
            self.assertIn("event: ui_prefs_updated", text_frame)
            self.assertIn("sse_hint_check", text_frame)
        finally:
            self.svc.sse_hub.unsubscribe(sub)

    # -------------------------------- 2. Live Memory Capsules & Privacy
    async def test_scene_memories_endpoint_bootstrap_and_group_isolation(self) -> None:
        # Add a local place memory as well to test seamless merging
        _, world, _, place = self.svc.resolve_active_context()
        self.svc.add_memory(
            {
                "place_id": place.place_id,
                "title": "本地手记",
                "content": "在窗台摆上了新买的小盆栽。",
                "room_name": "暖光客厅",
                "furniture": "窗台",
                "emotion": "平静",
            }
        )

        # GET /api/scene/memories (private scope)
        resp = await self.client.get(
            f"/api/scene/memories?place_id={place.place_id}&room_id=living_room&furniture=茶几&limit=8"
        )
        self.assertEqual(resp.status, 200)
        data = (await resp.json())["data"]
        self.assertTrue(data["connected"])
        self.assertGreaterEqual(data["total"], 3)
        ids = [m["id"] for m in data["memories"]]
        self.assertIn("mc_geo_1", ids)
        self.assertIn("mc_search_1", ids)
        # Group-scoped external memory record must NEVER leak into private capsules
        self.assertNotIn("mc_group_leak", ids)

        # Verify exact locked JSON fields on every capsule
        required_keys = {
            "id",
            "title",
            "summary",
            "content",
            "place_name",
            "city",
            "room_name",
            "furniture",
            "emotion",
            "created_at",
            "source",
        }
        for item in data["memories"]:
            self.assertTrue(required_keys.issubset(item.keys()), f"Missing keys in {item}")
            self.assertIn(item["source"], ("memory_companion", "local"))

        # Verify /api/scene and /api/bootstrap populate memory_capsules in private scope
        scene_data = (await (await self.client.get("/api/scene")).json())["data"]
        self.assertIn("memory_capsules", scene_data)
        self.assertGreaterEqual(len(scene_data["memory_capsules"]), 2)

        boot_data = (await (await self.client.get("/api/bootstrap")).json())["data"]
        self.assertIn("memory_capsules", boot_data)
        self.assertGreaterEqual(len(boot_data["memory_capsules"]), 2)

        # STRICT GROUP PRIVACY: scope=group MUST return [] and NEVER query memory_companion
        geo_before = len(self.fake_mc.geo_calls)
        search_before = len(self.fake_mc.search_calls)

        grp_mem = (await (await self.client.get("/api/scene/memories?scope=group")).json())["data"]
        self.assertEqual(grp_mem["memories"], [])
        self.assertEqual(grp_mem["total"], 0)
        self.assertFalse(grp_mem["connected"])

        grp_scene = (await (await self.client.get("/api/scene?scope=group")).json())["data"]
        self.assertEqual(grp_scene["memory_capsules"], [])

        grp_boot = (await (await self.client.get("/api/bootstrap?scope=group")).json())["data"]
        self.assertEqual(grp_boot["memory_capsules"], [])

        self.assertEqual(len(self.fake_mc.geo_calls), geo_before)
        self.assertEqual(len(self.fake_mc.search_calls), search_before)

    # ---------------------------------- 3. Unified Landmark Photo Wall API
    async def test_unified_photos_wall_empty_merge_filter_privacy_and_data_url(self) -> None:
        _, world, _, place = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        other_place = next((p for p in places if p.place_id != place.place_id), place)

        # 1. Truly empty world -> clean empty metadata with total: 0
        empty_res = (await (await self.client.get("/api/photos")).json())["data"]
        self.assertEqual(empty_res["photos"], [])
        self.assertEqual(empty_res["total"], 0)
        self.assertEqual(empty_res["world_id"], world.world_id)

        # 2. Upload a real photo pin (private_pair by default) at place 1
        png_b64 = base64.b64encode(_make_png((180, 90, 60))).decode("ascii")
        up_resp = await self.client.post(
            "/api/photos/upload",
            json={
                "base64": png_b64,
                "filename": "sunset.png",
                "place_id": place.place_id,
                "caption": "窗外落日照片",
            },
        )
        self.assertEqual(up_resp.status, 200)
        uploaded_pin = (await up_resp.json())["data"]["pin"]

        # Also add a public uploaded pin at other_place
        self.svc.pin_photo(
            {
                "place_id": other_place.place_id,
                "caption": "广场公开合影",
                "thumb_ref": "./api/photos/image/ph_public_demo?v=1",
                "artifact_id": "local:ph_public_demo",
                "taken_at": "2026-12-01T10:00:00+08:00",
                "visibility": "public",
            }
        )

        # 3. Record a travel_album generated scene illustration at place 1
        # Write matching cached scene art file so ?data=1 resolves it too!
        art_key = "sc_test_album_art"
        self.scene_art_bridge._write_image_by_key(
            self.scene_art_bridge.scene_art_dir,
            art_key,
            _make_png((40, 120, 180)),
        )
        self.svc.record_album_entry(
            {
                "entry_id": "alb_demo_1",
                "world_id": world.world_id,
                "place_id": place.place_id,
                "place_name": place.name,
                "city": place.city,
                "image_url": f"./api/scene/art/{art_key}?v=abc",
                "cache_key": art_key,
                "caption": "晨光微风插画",
                "created_at": "2026-12-02T09:00:00+08:00",
            }
        )

        # Duplicate pin referencing the exact same scene art cache_key should deduplicate!
        self.svc.pin_photo(
            {
                "place_id": place.place_id,
                "caption": "重复插画引用",
                "thumb_ref": f"./api/scene/art/{art_key}?v=abc",
                "artifact_id": f"scene_art:{art_key}",
                "taken_at": "2026-12-02T09:00:01+08:00",
                "visibility": "public",
            }
        )

        # 4. Query unified GET /api/photos?data=1
        res = (await (await self.client.get("/api/photos?data=1")).json())["data"]
        self.assertEqual(res["total"], 3)
        self.assertEqual(len(res["photos"]), 3)
        sources = {p["source"] for p in res["photos"]}
        self.assertEqual(sources, {"upload", "album"})
        # Sorted newest-first across both uploads and album entries
        created_dates = [p["created_at"] for p in res["photos"]]
        self.assertEqual(created_dates, sorted(created_dates, reverse=True))

        required_fields = {
            "photo_id",
            "place_id",
            "place_name",
            "city",
            "lat",
            "lng",
            "image_url",
            "photo_key",
            "cache_key",
            "caption",
            "source",
            "created_at",
        }
        by_id = {p["photo_id"]: p for p in res["photos"]}
        for item in res["photos"]:
            self.assertTrue(required_fields.issubset(item.keys()), f"Missing fields in {item}")
            self.assertIsInstance(item["lat"], float)
            self.assertIsInstance(item["lng"], float)

        # Verify uploaded photo has photo_key + inline data_url
        up_item = by_id[uploaded_pin["pin_id"]]
        self.assertEqual(up_item["source"], "upload")
        self.assertTrue(up_item["photo_key"].startswith("ph_"))
        self.assertEqual(up_item["cache_key"], "")
        self.assertTrue(str(up_item.get("data_url") or "").startswith("data:image/"))

        # Verify album item has cache_key + inline data_url
        alb_item = by_id["alb_demo_1"]
        self.assertEqual(alb_item["source"], "album")
        self.assertEqual(alb_item["cache_key"], art_key)
        self.assertEqual(alb_item["photo_key"], "")
        self.assertTrue(str(alb_item.get("data_url") or "").startswith("data:image/"))

        # 5. Filter by place_id
        place_only = (
            await (await self.client.get(f"/api/photos?place_id={place.place_id}")).json()
        )["data"]
        self.assertEqual(place_only["total"], 2)
        self.assertTrue(all(p["place_id"] == place.place_id for p in place_only["photos"]))

        # 6. Filter by unknown world_id -> strictly empty, never leaks active world!
        other_world = (await (await self.client.get("/api/photos?world_id=nonexistent_world")).json())["data"]
        self.assertEqual(other_world["photos"], [])
        self.assertEqual(other_world["total"], 0)
        self.assertEqual(other_world["world_id"], "nonexistent_world")

        # 7. Group scope excludes private_pair uploaded photo pin
        grp_photos = (await (await self.client.get("/api/photos?scope=group")).json())["data"]
        grp_ids = {p["photo_id"] for p in grp_photos["photos"]}
        self.assertNotIn(uploaded_pin["pin_id"], grp_ids)
        self.assertNotIn("alb_demo_1", grp_ids)
        captions = [p["caption"] for p in grp_photos["photos"]]
        self.assertNotIn("晨光微风插画", captions)
        self.assertIn("重复插画引用", captions)


class TestV241MemoryBridgeResilienceAndDashboardParity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            offline_weather_only=True,
        )
        self.svc.attach_hooks(memory_target_fn=private_target())
        self.mbridge = MemoryBridge(self.svc)

    async def asyncTearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    async def test_query_location_memories_timeout_standalone_and_cache(self) -> None:
        # 1. Slow external bridge times out gracefully without raising
        slow_bridge = _FakeMemoryCompanionBridge(
            search_items=[{"id": "slow_1", "content": "不会等到"}],
            delay_seconds=0.8,
        )
        res_timeout = await self.mbridge.query_location_memories(
            "晨光海滨公寓",
            "晨光海滨城",
            room_name="暖光客厅",
            furniture_name="书桌",
            limit=5,
            external_bridge=slow_bridge,
            timeout_seconds=0.12,
        )
        self.assertIsInstance(res_timeout, list)
        self.assertNotIn("slow_1", [m["id"] for m in res_timeout])

        # 2. Broken external bridge degrades cleanly without crashing
        broken_bridge = _FakeMemoryCompanionBridge(raise_on_call=True)
        res_broken = await self.mbridge.query_location_memories(
            "晨光海滨公寓",
            "晨光海滨城",
            external_bridge=broken_bridge,
        )
        self.assertIsInstance(res_broken, list)

        # 3. Standalone (no bridge) returns [] or local SQLite memories cleanly
        res_standalone = await self.mbridge.query_location_memories(
            "晨光海滨公寓",
            "晨光海滨城",
            limit=8,
        )
        self.assertEqual(res_standalone, [])

        # 4. Strict group-scope guard returns [] immediately
        good_bridge = _FakeMemoryCompanionBridge(
            search_items=[{"id": "priv_1", "scope": "private", "content": "私密回忆"}]
        )
        res_group = await self.mbridge.query_location_memories(
            "晨光海滨公寓",
            "晨光海滨城",
            scope_kind="group",
            external_bridge=good_bridge,
        )
        self.assertEqual(res_group, [])
        self.assertEqual(len(good_bridge.search_calls), 0)

        # 5. Short-TTL caching & write invalidation on live bridge
        self.mbridge.get_external_bridge = lambda: good_bridge  # type: ignore[method-assign]
        first = await self.mbridge.query_location_memories("晨光海滨公寓", "晨光海滨城", limit=4)
        second = await self.mbridge.query_location_memories("晨光海滨公寓", "晨光海滨城", limit=4)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(len(good_bridge.search_calls), 1)

        # Invalidate cache and verify fresh query executes
        self.mbridge.invalidate_location_cache()
        await self.mbridge.query_location_memories("晨光海滨公寓", "晨光海滨城", limit=4)
        self.assertEqual(len(good_bridge.search_calls), 2)

    async def test_private_windows_cannot_read_edit_or_delete_another_owners_rows(self) -> None:
        from core.services.role_scope import bind_memory_target
        from core.world_models import SceneMessage

        svc = self.svc
        rid, world, _, place = svc.resolve_active_context()
        wid = world.world_id
        first = private_target("owner_a")(role_id=rid)
        second = private_target("owner_b")(role_id=rid)
        with bind_memory_target(first):
            mem = svc.add_memory({"title": "first", "content": "private marker"})["memory"]
            pin = svc.pin_photo({"caption": "private marker", "artifact_id": "synthetic"})["pin"]
            svc.storage.add_scene_message(SceneMessage("message", rid, wid, place.place_id, "user", "name", "private marker", "10:00"))
            svc.storage.add_travel_album_entry({"entry_id": "album", "world_id": wid, "caption": "private marker"}, role_id=rid)
            svc.storage.upsert_art_job({"job_id": "job", "world_id": wid, "status": "completed", "message": "private marker"}, role_id=rid)
            event = svc._tag_event_scope({"memory": mem})
            assert svc.event_filter()(event)
            assert "_record_owner" not in svc.sanitize_event_for_scope("memory_added", event)
            assert "owner_a" not in str(mem)
        for foreign in (second, {**first, "account_id": "another"}, {**first, "window_id": "another"},
                        {**first, "persona_id": "another"}, {**first, "owner_bot_id": "another"}, {}):
            with bind_memory_target(foreign):
                assert not svc.event_filter()(event)
                assert not svc.storage.list_scene_messages(wid)
                assert not svc.storage.list_photo_pins(wid)
                assert not svc.storage.list_place_memories(wid)
                assert not svc.storage.get_art_job("job")
                assert not svc.storage.list_art_jobs()
                assert svc.storage.list_travel_album() == ([], 0)
                assert not svc.storage.delete_travel_album_entry("album")
                assert not svc.delete_memory(mem["memory_id"])["deleted"]
                assert not svc.delete_photo_pin(pin["pin_id"])["deleted"]
                with self.assertRaises(ValueError):
                    svc.update_photo_pin({"pin_id": pin["pin_id"], "caption": "changed"})
                with self.assertRaises(ValueError):
                    svc.storage.upsert_art_job({"job_id": "job", "world_id": wid}, role_id=rid)
                assert "private marker" not in str(await svc.get_bootstrap())
        with bind_memory_target(first):
            assert svc.storage.get_place_memory(mem["memory_id"]).content == "private marker"
            assert svc.storage.get_travel_album_entry("album")["caption"] == "private marker"
            assert svc.storage.list_scene_messages(wid)[0].text == "private marker"
            assert svc.storage.list_photo_pins(wid)[0].caption == "private marker"
            assert svc.storage.get_art_job("job")["message"] == "private marker"
            assert svc.delete_photo_pin(pin["pin_id"])["deleted"]
            assert svc.delete_memory(mem["memory_id"])["deleted"]

    async def test_memory_recall_cache_hard_limit_reload_and_late_delete(self) -> None:
        _, world, _, place = self.svc.resolve_active_context()
        peer = _FakeMemoryCompanionBridge(geo_items=[{"id": "remote", "content": "before edit"}])
        self.mbridge.get_external_bridge = lambda: peer
        target = dict(role_id=world.role_id, world_id=world.world_id, include_local=False)

        async def read(pid: str):
            return await self.mbridge.query_location_memories("place", place_id=pid, **target)

        for idx in range(100):
            assert await read(f"place_{idx}")
            assert len(self.mbridge._location_cache) <= 64
        peer.geo_calls.clear()
        results = await asyncio.gather(*(read(place.place_id) for _ in range(16)))
        assert len(peer.geo_calls) == 1
        results[0][0]["metadata"]["room_name"] = "caller mutated"
        assert "room_name" not in (await read(place.place_id))[0]["metadata"]

        started, release = asyncio.Event(), asyncio.Event()

        class SlowPeer:
            async def query_geo_memories(self, **kwargs: Any):
                started.set()
                await release.wait()
                return [{"id": "deleted", "content": "stale"}]

        peer = SlowPeer()
        late = asyncio.create_task(read(place.place_id))
        await asyncio.wait_for(started.wait(), 1)
        self.mbridge.invalidate_location_cache()
        release.set()
        assert await late == []
        assert not self.mbridge._location_cache

        peer = _FakeMemoryCompanionBridge(geo_items=[{"id": "after", "content": "reconnected"}])
        assert (await read(place.place_id))[0]["id"] == "after"
        peer._active = False
        assert await read(place.place_id) == []
        peer._active = True
        peer.geo_items = []
        assert await read(place.place_id) == []
        assert len(peer.geo_calls) == 2

    async def test_sealing_note_uses_saved_item_identity_and_one_local_receipt(self) -> None:
        rid, world, _, place = self.svc.resolve_active_context()
        store = self.svc.storage
        room_space = store.require_indoor_space(place.indoor_space_id, world.world_id)
        room = room_space.rooms[0]
        room.furniture = [{"type": "lamp", "label": "灯"}, {"type": "lamp", "label": "灯"}]
        store.upsert_indoor_space(room_space)
        reloaded = store.get_indoor_space(room_space.space_id)
        lamps = reloaded.rooms[0].furniture
        self.assertNotEqual(lamps[0]["item_id"], lamps[1]["item_id"])
        request = dict(role_id=rid, world_id=world.world_id, place_id=place.place_id,
                       space_id=room_space.space_id, base_rev=room_space.layout_rev,
                       room_id=room.room_id, item_id=lamps[1]["item_id"], furniture="wrong",
                       content="memo", request_id="memo-1")
        events = []
        self.svc.attach_hooks(memory_capsule_emitter=lambda **kw: events.append(kw))
        for invalid in (dict(room_id="gone"), dict(item_id="gone"), dict(world_id="gone"), dict(place_id="gone"),
                        dict(furniture_id=lamps[0]["item_id"]), dict(base_rev=0), dict(visibility="unknown")):
            with self.assertRaises(ValueError):
                self.svc.add_memory({**request, **invalid})
        sealed = await asyncio.gather(*(asyncio.to_thread(self.svc.add_memory, request) for _ in range(8)))
        self.assertEqual(len(events), 1)
        self.assertEqual(sum(row["deduplicated"] for row in sealed), 7)
        self.assertEqual(len({row["memory"]["memory_id"] for row in sealed}), 1)
        memory = sealed[0]["memory"]
        self.assertEqual(memory["metadata"]["furniture_id"], request["item_id"])
        self.assertEqual(memory["metadata"]["furniture"], "灯")
        self.assertEqual(memory["metadata"]["geo_room_name"], room.name)
        self.assertEqual(memory["visibility"], "private_pair")
        with self.assertRaises(ValueError):
            self.svc.add_memory({**request, "content": "changed"})
        self.svc.delete_memory(memory["memory_id"])
        with self.assertRaises(ValueError):
            self.svc.add_memory(request)
        self.assertIsNone(store.get_place_memory(memory["memory_id"]))

    async def test_memory_recall_keeps_distinct_sources_and_actual_furniture(self) -> None:
        from core.memory_recall import capsule_key

        rid, world, _, place = self.svc.resolve_active_context()
        room_space = self.svc.storage.require_indoor_space(place.indoor_space_id, world.world_id)
        room_space.rooms[0].room_id = "room_a"
        room_space.rooms[0].furniture = [{"item_id": "table_a", "type": "desk", "label": "桌子"}]
        self.svc.storage.upsert_indoor_space(room_space)
        common = "shared opening " * 10
        local = self.svc.add_memory({
            "title": "local", "content": common + "A", "room_id": "room_a",
            "furniture_id": "table_a", "furniture": "桌子",
        })
        external = [
            {"id": "place", "content": common + "B", "metadata": {"account_id": "private"}},
            {"id": "other", "content": common + "C",
             "metadata": {"geo_room_id": "room_b", "furniture": "桌子"}},
            {"id": "room", "content": common + "D", "metadata": {"geo_room_id": "room_a"}},
            {"id": "other_user", "content": "wrong", "metadata": {"user_id": "wrong"}},
        ]
        peer = _FakeMemoryCompanionBridge(geo_items=external)
        self.mbridge.get_external_bridge = lambda: peer
        target = dict(
            place_name=place.name, place_id=place.place_id, world_id=world.world_id, role_id=rid,
            room_id="room_a", furniture_name="桌子", furniture_id="table_a",
        )
        rows = await self.mbridge.query_location_memories(**target, limit=3)
        assert [r["id"] for r in rows] == [local["memory"]["memory_id"], "room", "place"]
        assert [r["match_scope"] for r in rows] == ["item", "room", "place"]
        assert not rows[-1]["room_name"] and not rows[-1]["furniture"]
        assert "account_id" not in rows[-1]["metadata"]
        rows = await self.mbridge.query_location_memories(**target, limit=8)
        assert [r["content"][-1] for r in rows] == ["A", "D", "B", "C"]
        assert rows[-1]["room_id"] == "room_b" and rows[-1]["match_scope"] == "place"
        peer.geo_items[0]["external_event_id"] = capsule_key(local["memory"]["memory_id"])
        rows = await self.mbridge.query_location_memories(**target, bypass_cache=True)
        assert [r["content"][-1] for r in rows] == ["A", "D", "C"]
        peer.raise_on_call = True
        rows = await self.mbridge.query_location_memories(**target, bypass_cache=True)
        assert [r["id"] for r in rows] == [local["memory"]["memory_id"]]
        for idx in range(24):
            self.svc.add_memory({"title": "at this location", "content": str(idx)})
        rows = await self.mbridge.query_location_memories(**target, limit=1, bypass_cache=True)
        assert rows[0]["id"] == local["memory"]["memory_id"]
        with self.assertRaises(ValueError):
            await self.svc.get_scene_memories(place_id="deleted_place")

    async def test_dashboard_bridge_routes_mirror_all_v241_endpoints(self) -> None:
        ctx = _FakeAstrBotContext()
        with patch("main.StarTools.get_data_dir", return_value=str(self.tmp_dir / "plugin_data")):
            plugin = MapCompanionPlugin(context=ctx, config={"enable_standalone_server": False})
        try:
            # Verify all 3 Dashboard bridge routes are registered under /astrbot_plugin_map_companion/page/...
            self.assertIn("/astrbot_plugin_map_companion/page/ui/prefs", ctx.registered)
            self.assertEqual(
                ctx.registered["/astrbot_plugin_map_companion/page/ui/prefs"][1],
                ["GET", "POST"],
            )
            self.assertIn("/astrbot_plugin_map_companion/page/scene/memories", ctx.registered)
            self.assertIn("/astrbot_plugin_map_companion/page/photos", ctx.registered)

            # Call POST /page/ui/prefs then GET /page/ui/prefs via mocked dashboard request
            post_req = _FakeDashboardRequest(
                method="POST",
                json_body={
                    "dismissed_hints": ["tour_step_1"],
                    "onboarding_completed": True,
                    "onboarding_version": 1,
                    "route_line_mode": "ground_xray",
                },
            )
            with patch("main._active_dashboard_request", return_value=post_req):
                post_res = await plugin._api_ui_prefs()
            self.assertEqual(post_res["status"], "ok")
            self.assertEqual(post_res["data"]["dismissed_hints"], ["tour_step_1"])
            self.assertEqual(post_res["data"]["route_line_mode"], "ground_xray")

            get_req = _FakeDashboardRequest(method="GET")
            with patch("main._active_dashboard_request", return_value=get_req):
                get_res = await plugin._api_ui_prefs()
            self.assertEqual(get_res["status"], "ok")
            self.assertEqual(get_res["data"]["onboarding_completed"], True)
            self.assertEqual(get_res["data"]["route_line_mode"], "ground_xray")

            # Call GET /page/scene/memories (private + group)
            with patch("main._active_dashboard_request", return_value=_FakeDashboardRequest(args={"scope": "group"})):
                mem_grp = await plugin._api_scene_memories()
            self.assertEqual(mem_grp["status"], "ok")
            self.assertEqual(mem_grp["data"]["memories"], [])
            self.assertEqual(mem_grp["data"]["total"], 0)

            # Call GET /page/photos on empty world
            with patch("main._active_dashboard_request", return_value=_FakeDashboardRequest()):
                photos_res = await plugin._api_photos_list()
            self.assertEqual(photos_res["status"], "ok")
            self.assertEqual(photos_res["data"]["photos"], [])
            self.assertEqual(photos_res["data"]["total"], 0)
        finally:
            plugin.service.close()


if __name__ == "__main__":
    unittest.main()
