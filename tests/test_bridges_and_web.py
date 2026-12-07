"""Integration tests for CompanionBridge, MemoryBridge, Plugin standalone boot, and HTTP/WS server."""

from __future__ import annotations

import ast
import asyncio
import inspect
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge, estimate_compact_tokens
from bridges.memory_bridge import MemoryBridge
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
import main as plugin_main


class _MockCompanionHostAPI:
    def __init__(self) -> None:
        self.registered: dict[str, dict[str, Any]] = {}

    def register_world_provider(self, provider_id: str, **kwargs: Any) -> str:
        reg_id = f"reg_{provider_id}"
        self.registered[reg_id] = {"provider_id": provider_id, **kwargs}
        return reg_id

    def unregister_world_provider(self, reg_id: str) -> bool:
        return self.registered.pop(reg_id, None) is not None


class _MockAsyncMemoryBridge:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record_shared_experience(self, **kwargs: Any) -> str:
        self.calls.append({"method": "record_shared_experience", **kwargs})
        return "mem_ext_shared_1"

    async def record_persona_life(self, **kwargs: Any) -> str:
        self.calls.append({"method": "record_persona_life", **kwargs})
        return "mem_ext_life_1"


class TestCompanionAndMemoryBridges(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.service = MapCompanionService(
            data_dir=Path(self._tmp.name),
            plugin_root=ROOT,
            offline_weather_only=True,
            config={
                "enabled": True,
                "default_preset": "modern_apartment",
                "default_role_id": "companion",
                "default_role_name": "你的伙伴",
                "user_home_city": "上海",
                "user_home_lat": 31.2304,
                "user_home_lng": 121.4737,
                "user_home_timezone": "Asia/Shanghai",
            },
        )
        self.cbridge = CompanionBridge(self.service)
        self.mbridge = MemoryBridge(self.service)

    async def asyncTearDown(self) -> None:
        self.service.close()
        self._tmp.cleanup()

    async def test_companion_v2_status_is_strictly_sync_and_clean(self) -> None:
        self.assertFalse(inspect.iscoroutinefunction(self.cbridge.companion_v2_status))
        status = self.cbridge.companion_v2_status()
        self.assertEqual(status["schema"], "companion.provider-status.v1")
        self.assertEqual(status["plugin_id"], "astrbot_plugin_map_companion")
        self.assertIs(type(status["enabled"]), bool)
        self.assertIs(type(status["runtime_ready"]), bool)
        self.assertEqual(set(status.keys()), {"schema", "plugin_id", "enabled", "runtime_ready"})

    async def test_register_world_provider_and_all_7_callbacks(self) -> None:
        host = _MockCompanionHostAPI()
        self.assertTrue(self.cbridge.try_register(host_api=host))
        self.assertTrue(self.cbridge.is_connected)
        self.assertEqual(len(host.registered), 1)
        entry = next(iter(host.registered.values()))
        for cb in (
            "get_live_location",
            "get_planning_places",
            "on_schedule_committed",
            "get_scene_visual_brief",
            "on_photo_generated",
            "poll_proactive_candidates",
            "on_presence_interaction",
        ):
            self.assertTrue(callable(entry[cb]), f"Missing callback {cb}")

        # (A) get_live_location private vs group privacy stripping + <=120-token prompt_context
        priv_loc = self.cbridge.get_live_location({"role_id": "companion", "scope_kind": "private"})
        self.assertEqual(priv_loc["schema"], "companion.world-location.v1")
        self.assertIn("distance_to_user_km", priv_loc)
        self.assertLessEqual(estimate_compact_tokens(priv_loc["prompt_context"]), 120)

        grp_loc = self.cbridge.get_live_location({"role_id": "companion", "scope_kind": "group"})
        self.assertNotIn("co_present", grp_loc)
        self.assertNotIn("distance_to_user_km", grp_loc)
        self.assertNotIn("timezone_diff_hours", grp_loc)
        self.assertNotIn("co_present", grp_loc["prompt_context"])

        # (B) get_planning_places <= 15
        places = self.cbridge.get_planning_places({"role_id": "companion", "limit": 15})
        self.assertGreater(len(places), 0)
        self.assertLessEqual(len(places), 15)

        # (C) on_schedule_committed with dedup
        sched_res = self.cbridge.on_schedule_committed(
            {
                "role_id": "companion",
                "items": [
                    {"title": "海滨木栈道散步", "place_id": "apt:boardwalk", "detail": "吹海风"},
                    {"title": "海滨木栈道散步", "place_id": "apt:boardwalk", "detail": "吹海风"},
                    {"title": "拐角咖啡馆歇脚", "place_id": "apt:cafe", "detail": "喝手冲咖啡"},
                ],
            }
        )
        self.assertTrue(sched_res["accepted"])
        self.assertEqual(sched_res["deduplicated"], 1)

        # (D) get_scene_visual_brief <= 80 chars
        brief = self.cbridge.get_scene_visual_brief({"role_id": "companion", "scope_kind": "private"})
        self.assertEqual(brief["schema"], "companion.world-visual-brief.v1")
        self.assertLessEqual(len(brief["brief"]), 80)

        # (E) on_photo_generated pins photo when media is servable, and rejects unresolvable bare artifact_id
        pin_res = self.cbridge.on_photo_generated(
            {
                "role_id": "companion",
                "scope_kind": "private",
                "artifact_id": "art_01",
                "thumb_ref": "./api/photos/image/art_01",
                "caption": "海边晚霞留念",
            }
        )
        self.assertTrue(pin_res["pinned"])
        unresolvable = self.cbridge.on_photo_generated(
            {
                "role_id": "companion",
                "scope_kind": "private",
                "artifact_id": "art_generic_001",
                "caption": "空占位图不得落库",
            }
        )
        self.assertFalse(unresolvable["pinned"])
        self.assertEqual(unresolvable["reason"], "no_resolvable_media")

        # (G) on_presence_interaction join/leave
        join_res = self.cbridge.on_presence_interaction({"role_id": "companion", "action": "join"})
        self.assertTrue(join_res["ok"])
        self.assertEqual(join_res["mode"], "co_present")

        # (F) poll_proactive_candidates
        cands = self.cbridge.poll_proactive_candidates({"role_id": "companion"})
        self.assertIsInstance(cands, list)

        # Clean unregister
        self.assertTrue(self.cbridge.unregister())
        self.assertFalse(self.cbridge.is_connected)

    async def test_memory_bridge_strict_metadata_zero_tag_pollution(self) -> None:
        mock_mc = _MockAsyncMemoryBridge()
        _, world, _, _ = self.service.resolve_active_context("companion")
        target = self.service.storage.get_place(world.world_id, "apt:boardwalk")
        self.assertIsNotNone(target)

        res = self.mbridge.record_memory(
            role_id="companion",
            world_id=world.world_id,
            place=target,
            title="海滨木栈道落日",
            content="傍晚海风轻柔，浪花映着晚霞",
            co_present=True,
            user_id="user_001",
            external_bridge=mock_mc,
        )
        await asyncio.sleep(0.02)  # let scheduled async task finish cleanly
        self.assertTrue(res["forwarded"])
        self.assertEqual(len(mock_mc.calls), 1)
        call = mock_mc.calls[0]
        # STRICT INVARIANT: geo_* ONLY in metadata, NEVER in tags!
        self.assertNotIn("tags", call)
        self.assertEqual(call["metadata"]["source_surface"], "map_companion")
        self.assertEqual(call["metadata"]["geo_place_id"], "apt:boardwalk")
        self.assertEqual(call["metadata"]["geo_city"], "晨光海滨城")
        self.assertEqual(len(call["metadata"]["geo_coords"]), 2)

        # Group scope strictly strips private_pair memories
        self.service.add_memory(
            {
                "role_id": "companion",
                "place_id": "apt:boardwalk",
                "title": "私密海风约定",
                "content": "只在私聊里记下的晚霞瞬间",
                "visibility": "private_pair",
            }
        )
        priv_mems = self.mbridge.query_place_memories(
            role_id="companion", place_id="apt:boardwalk", scope_kind="private"
        )
        grp_mems = self.mbridge.query_place_memories(
            role_id="companion", place_id="apt:boardwalk", scope_kind="group"
        )
        self.assertGreater(len(priv_mems), 0)
        self.assertEqual(len(grp_mems), 0)


class TestStandalonePluginAndWebServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.service = MapCompanionService(
            data_dir=Path(self._tmp.name),
            plugin_root=ROOT,
            offline_weather_only=True,
            config={
                "enabled": True,
                "default_preset": "modern_apartment",
                "google_3d_api_key": "",
                "google_3d_monthly_cap": 800,
            },
        )
        self.server = MapWebServer(self.service, host="127.0.0.1", port=18910)
        self.port = await self.server.start()
        self.base = f"http://127.0.0.1:{self.port}"

    async def asyncTearDown(self) -> None:
        await self.server.stop()
        self.service.close()
        self._tmp.cleanup()

    async def test_full_http_api_static_tos_and_websocket_flow(self) -> None:
        async with aiohttp.ClientSession() as client:
            # Health + Static frontend serving (including local vendor MapLibre & World Studio!)
            async with client.get(f"{self.base}/health") as r:
                self.assertEqual(r.status, 200)
                h = await r.json()
                self.assertEqual(h["status"], "ok")

            async with client.get(f"{self.base}/") as r:
                self.assertEqual(r.status, 200)
                html = await r.text()
                self.assertIn("./vendor/maplibre-gl.js", html)

            async with client.get(f"{self.base}/vendor/maplibre-gl.js") as r:
                self.assertEqual(r.status, 200)
                self.assertGreater(len(await r.read()), 100_000)

            for asset_path in (
                "/assets/plugin-icon.png",
                "/vendor/maplibre-gl.css",
                "/styles/tokens.css",
                "/styles/layout.css",
                "/styles/map-views.css",
                "/styles/scene-stage.css",
                "/styles/world-studio.css",
                "/js/app.js",
                "/js/api-client.js",
                "/js/state-store.js",
                "/js/map-tier0-canvas.js",
                "/js/map-engine-manager.js",
                "/js/indoor-svg-renderer.js",
                "/js/custom-world-canvas.js",
                "/js/vn-scene-stage.js",
                "/js/ui-panels.js",
                "/js/settings-media-controller.js",
                "/js/map-art-studio.js",
                "/js/world-studio-controller.js",
            ):
                async with client.get(f"{self.base}{asset_path}") as r:
                    self.assertEqual(r.status, 200, f"Static asset {asset_path} returned {r.status}")
                    if asset_path == "/assets/plugin-icon.png":
                        self.assertEqual(r.content_type, "image/png")
                        self.assertEqual(await r.read(), (ROOT / "logo.png").read_bytes())

            # Bootstrap
            async with client.get(f"{self.base}/api/bootstrap") as r:
                self.assertEqual(r.status, 200)
                boot = (await r.json())["data"]
                self.assertEqual(boot["world"]["world_id"], "modern_apartment")
                self.assertGreaterEqual(len(boot["places"]), 6)
                self.assertGreaterEqual(len(boot["indoor_spaces"]), 1)
                self.assertEqual(boot["scene_snapshot"]["place_id"], "apt:home")

            # Tile proxy TOS 403 guard on Google 3D
            async with client.get(f"{self.base}/api/tiles/google_3d/12/1/1") as r:
                self.assertEqual(r.status, 403)

            # MapLibre v5 style JSON
            async with client.get(f"{self.base}/api/tile-style/muji_paper") as r:
                self.assertEqual(r.status, 200)
                style = await r.json()
                self.assertEqual(style["projection"]["type"], "globe")

            # Offline GeoJSON
            async with client.get(f"{self.base}/api/offline-geo") as r:
                self.assertEqual(r.status, 200)
                geo = await r.json()
                self.assertEqual(geo["type"], "FeatureCollection")

            # Live WebSocket receives scene_update when presence action triggers
            ws_events: list[dict[str, Any]] = []
            async with client.ws_connect(f"{self.base}/ws") as ws:
                async with client.post(
                    f"{self.base}/api/presence/action",
                    json={"action": "join", "place_id": "apt:home", "room_id": "study_room"},
                ) as r:
                    self.assertEqual(r.status, 200)
                    pres = (await r.json())["data"]
                    self.assertTrue(pres["scene_snapshot"]["co_present"])
                    self.assertEqual(pres["scene_snapshot"]["room_id"], "study_room")

                msg = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
                ws_events.append(msg)
            self.assertGreaterEqual(len(ws_events), 1)
            self.assertIn("type", ws_events[0])

            # Travel start -> arrive -> boardwalk!
            async with client.post(
                f"{self.base}/api/travel/start",
                json={"to_place_id": "apt:boardwalk", "mode": "walk"},
            ) as r:
                self.assertEqual(r.status, 200)
                t_start = (await r.json())["data"]
                self.assertEqual(t_start["presence"]["state"], "commuting")

            async with client.post(f"{self.base}/api/travel/arrive", json={}) as r:
                self.assertEqual(r.status, 200)
                t_arr = (await r.json())["data"]
                self.assertEqual(t_arr["scene_snapshot"]["place_id"], "apt:boardwalk")
                self.assertEqual(t_arr["scene_snapshot"]["timezone"], "Asia/Shanghai")

            # Scene chat: honest unavailable when no bridge/LLM is connected, real reply when connected
            async with client.post(
                f"{self.base}/api/scene/chat", json={"text": "海边风大不大？感觉怎么样？"}
            ) as r:
                self.assertEqual(r.status, 200)
                chat = (await r.json())["data"]
                self.assertFalse(chat["ok"])
                self.assertEqual(chat["status"], "unavailable")
                self.assertIsNone(chat["reply_message"])

            # Photo pin + Memory add + POI search
            async with client.post(
                f"{self.base}/api/photos/pin",
                json={"place_id": "apt:boardwalk", "caption": "海滨木栈道晚霞测试"},
            ) as r:
                self.assertEqual(r.status, 200)
                self.assertTrue(bool((await r.json())["data"]["pin"]["pin_id"]))

            async with client.post(
                f"{self.base}/api/memories/add",
                json={"place_id": "apt:boardwalk", "title": "海风慢步", "content": "令人难忘的傍晚"},
            ) as r:
                self.assertEqual(r.status, 200)
                self.assertTrue(bool((await r.json())["data"]["memory"]["memory_id"]))

            async with client.get(f"{self.base}/api/poi/search?q=晨光海滨城") as r:
                self.assertEqual(r.status, 200)
                self.assertGreater(len((await r.json())["data"]["results"]), 0)

            # Conversational World Builder + WorldPack export/import
            async with client.post(
                f"{self.base}/api/worlds/build-from-prompt",
                json={"prompt": "雪山脚下的木屋村庄，有温泉旅馆、钟楼和星光观景台", "mode": "custom"},
            ) as r:
                self.assertEqual(r.status, 200)
                built = (await r.json())["data"]
                self.assertGreaterEqual(built["places_created"], 4)

            async with client.get(f"{self.base}/api/worldpack/export?format=base64") as r:
                self.assertEqual(r.status, 200)
                exp = (await r.json())["data"]
                self.assertTrue(exp["filename"].endswith(".worldpack.zip"))
                self.assertTrue(bool(exp["base64"]))

            async with client.post(
                f"{self.base}/api/worldpack/import", json={"base64": exp["base64"]}
            ) as r:
                self.assertEqual(r.status, 200)
                imp = (await r.json())["data"]
                self.assertGreaterEqual(imp["imported_places"], 4)

            # Google 3D session without key returns safe fallback to tier1_maplibre
            async with client.post(f"{self.base}/api/engine/google3d/session", json={}) as r:
                self.assertEqual(r.status, 200)
                g3 = (await r.json())["data"]
                self.assertFalse(g3["allowed"])
                self.assertEqual(g3["fallback_tier"], "tier1_maplibre")

    async def test_plugin_standalone_instantiation_without_astrbot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(plugin_main.StarTools, "get_data_dir", return_value=Path(tmpdir)):
                plugin = plugin_main.MapCompanionPlugin(
                    context=None,
                    config={
                        "enabled": True,
                        "enable_standalone_server": False,
                        "enable_companion_bridge": False,
                    },
                )
                try:
                    st = plugin.extension_api.companion_v2_status()
                    self.assertEqual(st["schema"], "companion.provider-status.v1")
                    self.assertEqual(st["plugin_id"], "astrbot_plugin_map_companion")
                finally:
                    await plugin.terminate()

    def test_core_has_zero_astrbot_imports(self) -> None:
        for py_file in (ROOT / "core").glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(
                            alias.name.startswith("astrbot"),
                            f"core/{py_file.name} must not import astrbot ({alias.name})",
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(
                        node.module.startswith("astrbot"),
                        f"core/{py_file.name} must not import from astrbot ({node.module})",
                    )


if __name__ == "__main__":
    unittest.main()
