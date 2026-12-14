"""v2.3.0 comprehensive verification tests for astrbot_plugin_map_companion.

Covers:
1. ZERO CARTO URLs/sources anywhere across backend & frontend files.
2. Default startup map style (`default_map_style = "3d_buildings"`) & config persistence.
3. 7th universal template `mobile_ark` (移动陆行舰 · 大陆巡航) + zero personal lore.
4. Indoor atomic `save_draft` persistence (furniture drag/rotate/remove + flooring + anchors).
5. Virtual world editor atomic save (`POST /api/world/editor/save`) + AI Vision Draft Preview
   (`POST /api/world/vision-analyze-map`) + graceful no-vision fallback.
6. Uploaded custom world map endpoints (`/api/world/map-image`, `/api/world/map-image-data`)
   + `.worldpack.zip` embedded asset export/import roundtrip.
7. Cross-platform `/api/state` & `/api/bootstrap` sync fields (`world_mode`, `world_name`,
   `world_map_image_url`, `nodes`, `routes`, `indoor_floors`).
8. Optional `register_scene_chat_handler` & `reply_text_override` (private-only, group-safe).
9. Tile HTTP `ETag` + `304 Not Modified` + `Cache-Control` headers.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.world_generator import extract_json_object  # noqa: E402
from core.world_vision import normalize_vision_map_proposal  # noqa: E402


def _make_png(rgb: tuple[int, int, int] = (48, 112, 168), size: tuple[int, int] = (96, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


class TestV23OverhaulBackendAndHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18765},
            offline_weather_only=True,
        )
        self.art_bridge = SceneArtBridge(self.svc)
        self.web = MapWebServer(self.svc, scene_art_bridge=self.art_bridge)
        return self.web.app

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    async def test_default_map_style_is_3d_buildings_and_persists(self) -> None:
        r = await self.client.get("/api/bootstrap")
        self.assertEqual(r.status, 200)
        boot = (await r.json())["data"]
        self.assertEqual(boot["config"]["default_map_style"], "3d_buildings")

        # Update to night and verify persistence
        r2 = await self.client.post("/api/settings/update", json={"default_map_style": "night"})
        self.assertEqual(r2.status, 200)
        self.assertEqual((await r2.json())["data"]["config"]["default_map_style"], "night")

        # Invalid style falls back safely to 3d_buildings
        r3 = await self.client.post("/api/settings/update", json={"default_map_style": "invalid_style_xyz"})
        self.assertEqual(r3.status, 200)
        self.assertEqual((await r3.json())["data"]["config"]["default_map_style"], "3d_buildings")

        # Tile style accepts 3d_buildings alias cleanly
        r_style = await self.client.get("/api/tile-style/muji_paper?mode=3d_buildings")
        self.assertEqual(r_style.status, 200)
        st = await r_style.json()
        self.assertNotIn("carto", json.dumps(st, ensure_ascii=False).lower())

    async def test_mobile_ark_template_and_android_sync_schema(self) -> None:
        r = await self.client.post("/api/world/apply-template", json={"template_id": "mobile_ark"})
        self.assertEqual(r.status, 200)
        data = (await r.json())["data"]
        self.assertEqual(data["world"]["world_id"], "mobile_ark")
        self.assertEqual(data["world"]["mode"], "custom")

        # Verify Android/Web cross-platform virtual sync fields in both /api/state and /api/bootstrap
        for ep in ("/api/state", "/api/bootstrap"):
            resp = await self.client.get(ep)
            self.assertEqual(resp.status, 200)
            payload = (await resp.json())["data"]
            self.assertEqual(payload["world_mode"], "virtual")
            self.assertTrue(bool(payload["world_name"]))
            self.assertIsInstance(payload["nodes"], list)
            self.assertGreaterEqual(len(payload["nodes"]), 5)
            self.assertIsInstance(payload["routes"], list)
            self.assertGreaterEqual(len(payload["routes"]), 4)
            indoor_floors_obj = payload["indoor_floors"]
            self.assertIsInstance(indoor_floors_obj, dict)
            self.assertTrue(indoor_floors_obj.get("is_mobile_base"))
            self.assertEqual(indoor_floors_obj.get("mobile_base_kind"), "landship")
            self.assertGreaterEqual(len(indoor_floors_obj.get("floors") or []), 2)
            # Check landship mobile base persisted
            spaces = payload.get("indoor_spaces") or self.svc.storage.list_indoor_spaces("mobile_ark")
            self.assertTrue(any(
                (s.get("is_mobile_base") if isinstance(s, dict) else s.is_mobile_base)
                and (s.get("mobile_base_kind") if isinstance(s, dict) else s.mobile_base_kind) == "landship"
                for s in spaces
            ))

    async def test_full_draft_preserves_unedited_room_and_door_connections(self) -> None:
        async def home():
            data = (await (await self.client.get("/api/bootstrap")).json())["data"]
            return next(s for s in data["indoor_spaces"] if s["place_id"] == "apt:home")

        space = await home()
        before = space["rooms"][0]
        self.assertEqual(before["doorways"][0]["to_room_id"], "study_room")
        space["floors"][0]["rooms"][1]["flooring"] = "tatami"
        rooms = [{k: room[k] for k in ("room_id", "door", "flooring", "furniture", "windows", "anchor")}
                 for floor in space["floors"] for room in floor["rooms"]]
        response = await self.client.post("/api/indoor/update", json={
            "space_id": space["space_id"], "action": "save_draft", "base_rev": space["layout_rev"],
            "floors": space["floors"], "rooms": rooms,
        })
        self.assertEqual(response.status, 200)
        saved = await home()
        self.assertEqual(saved["rooms"][1]["flooring"], "tatami")
        self.assertEqual(saved["rooms"][0], before)
        self.assertEqual(saved["floors"][0]["rooms"][0], before)
        moved = {**before["door"], "y": before["door"]["y"] + 4}
        edited = await self.svc.update_indoor_space({
            "space_id": space["space_id"], "action": "update_room", "base_rev": saved["layout_rev"],
            "room_id": before["room_id"], "door": moved,
        })
        doors = edited["indoor_space"]["rooms"][0]["doorways"]
        self.assertEqual(doors[0], {**before["doorways"][0], **moved})
        self.assertEqual(doors[1:], before["doorways"][1:])

    async def test_indoor_save_draft_persists_furniture_flooring_and_anchors(self) -> None:
        r_boot = await self.client.get("/api/bootstrap")
        boot = (await r_boot.json())["data"]
        space = boot["indoor_spaces"][0]
        room = space["rooms"][0]
        new_furn = [
            {"type": "sofa", "label": "布艺沙发", "x": 120.5, "y": 98.0, "w": 110, "h": 42, "rotation": 90},
            {"type": "plant", "label": "绿植", "x": 44.0, "y": 54.0, "w": 28, "h": 28, "rotation": 0},
        ]
        r_save = await self.client.post(
            "/api/indoor/update",
            json={
                "space_id": space["space_id"],
                "action": "save_draft",
                "rooms": [
                    {
                        "room_id": room["room_id"],
                        "flooring": "tatami",
                        "furniture": new_furn,
                        "anchor": [0.42, 0.38],
                    }
                ],
            },
        )
        self.assertEqual(r_save.status, 200)
        reloaded = self.svc.storage.get_indoor_space(space["space_id"])
        assert reloaded is not None
        target = next(rm for rm in reloaded.rooms if rm.room_id == room["room_id"])
        self.assertEqual(target.flooring, "tatami")
        self.assertEqual(len(target.furniture), 2)
        self.assertEqual(target.furniture[0]["rotation"], 90)
        self.assertAlmostEqual(target.furniture[0]["x"], 120.5, places=1)
        self.assertAlmostEqual(target.anchor[0], 0.42, places=3)

    async def test_world_editor_preserves_visits_and_binds_one_primary_residence(self) -> None:
        from dataclasses import replace

        svc = self.svc
        rid, world, initial, home = svc.resolve_active_context()
        store = svc.storage
        candidates = [p for p in store.list_places(world.world_id) if p.place_id != home.place_id]
        venue, new_home, other = candidates[:3]
        svc.ensure_place_indoor_space(venue.place_id)
        original_room = store.get_indoor_space(home.indoor_space_id)
        venue = store.get_place(world.world_id, venue.place_id)
        before = await svc.get_bootstrap()
        self.assertEqual([x["place_id"] for x in before["nodes"] if x["is_home"]], [home.place_id])
        change = dict(role_id=rid, world_id=world.world_id, base_world_revision=before["world_revision"],
                      backdrop_revision=before["backdrop_revision"], expected_current_place_id=initial.current_place_id)
        store.upsert_place(replace(venue, visit_count=777, familiarity_score=0.9, fog_state="visited"))
        self.assertEqual((await svc.get_state())["world_revision"], before["world_revision"])
        nodes = before["places"]
        request = {**change, "places": nodes, "home_place_id": new_home.place_id,
                   "space_links": {home.indoor_space_id: new_home.place_id},
                   "fog_changes": {other.place_id: "hidden"}}
        for bad in (dict(base_world_revision="old"), dict(role_id="wrong"), dict(world_id="wrong"),
                    dict(backdrop_revision="old"), dict(expected_current_place_id="elsewhere"),
                    dict(places=nodes + [nodes[0]]), dict(space_links={home.indoor_space_id: venue.place_id})):
            with self.assertRaises(ValueError):
                await svc.save_world_editor_draft({**request, **bad})
        with patch.object(store, "rebind_indoor_space", side_effect=OSError("no space")):
            with self.assertRaises(OSError):
                await svc.save_world_editor_draft(request)
        self.assertEqual(store.get_indoor_space(home.indoor_space_id).place_id, home.place_id)
        self.assertEqual((await svc.get_bootstrap())["world_revision"], before["world_revision"])
        saved = await svc.save_world_editor_draft(request)
        self.assertTrue(saved["rollback_snapshot_id"])
        current = await svc.get_state()
        self.assertEqual(current["world_revision"], saved["world_revision"])
        self.assertEqual(current["world"]["home_place_id"], new_home.place_id)
        self.assertEqual([p["place_id"] for p in current["nodes"] if p["is_home"]], [new_home.place_id])
        self.assertEqual(store.get_place(world.world_id, venue.place_id).visit_count, 777)
        self.assertEqual(store.get_place(world.world_id, venue.place_id).indoor_space_id, venue.indoor_space_id)
        self.assertEqual(store.get_place(world.world_id, home.place_id).kind, home.kind)
        self.assertFalse(store.get_place(world.world_id, home.place_id).indoor_space_id)
        self.assertEqual(store.get_place(world.world_id, new_home.place_id).indoor_space_id, home.indoor_space_id)
        moved = store.get_indoor_space(home.indoor_space_id)
        self.assertEqual((moved.place_id, moved.layout_rev), (new_home.place_id, original_room.layout_rev + 1))
        self.assertNotIn(other.place_id, current["world"]["discovered_place_ids"])
        with self.assertRaises(ValueError):
            await svc.save_world_editor_draft(request)
        with self.assertRaises(ValueError):
            await svc.switch_world({"role_id": rid, "expected_world_id": "wrong", "world_id": world.world_id})

    async def test_late_world_vision_result_stays_with_its_original_backdrop(self) -> None:
        import asyncio

        svc = self.svc
        started, release = asyncio.Event(), asyncio.Event()
        async def analyze(system_prompt, user_prompt, images):
            started.set()
            await release.wait()
            return json.dumps({
                "recommended_home_id": "second",
                "places": [{"id": "first", "name": "旧住所", "kind": "home"},
                           {"id": "second", "name": "新基地", "kind": "home"}],
            })

        svc.attach_hooks(vision_llm_callable=analyze)
        selection = svc.world_edit_target({})
        request = asyncio.create_task(svc.analyze_world_map_vision(
            selection, image_ref="data:image/png;base64," + base64.b64encode(_make_png()).decode(),
        ))
        await asyncio.wait_for(started.wait(), timeout=2)
        svc.update_backdrop_state(target="vector", backdrop_mode="custom_image", backdrop_cache_key="new-key")
        release.set()
        late = await request
        self.assertTrue(late["stale"])
        self.assertFalse(late["ok"])
        self.assertEqual(late["draft"]["backdrop_revision"], selection["backdrop_revision"])
        self.assertEqual([p["is_home"] for p in late["draft"]["places"]], [False, True])
        self.assertTrue(late["affected_spaces"])
        with self.assertRaises(ValueError):
            await svc.save_world_editor_draft(late["draft"])

    async def test_world_edit_does_not_create_lost_targets_or_merge_reverse_routes(self) -> None:
        svc = self.svc
        boot = await svc.get_bootstrap()
        rid, world, _, place = svc.resolve_active_context()
        other = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != place.place_id)
        operation = dict(role_id=rid, world_id=world.world_id, base_world_revision=boot["world_revision"])
        for invalid in (dict(action="update", place_id="gone", name="ghost"),
                        dict(action="create", place_id=place.place_id, name="collision")):
            with self.assertRaises(ValueError):
                svc.upsert_place({**operation, **invalid})
        edge = dict(from_place_id=place.place_id, to_place_id=other.place_id,
                    bidirectional=False, mode="walk", edge_id="one", duration_min=9)
        reverse = {**edge, "from_place_id": other.place_id, "to_place_id": place.place_id, "edge_id": "two"}
        with self.assertRaises(ValueError):
            svc.upsert_edge({**operation, **edge, "to_place_id": "gone"})
        applied = await svc.save_world_editor_draft({**operation, "places": boot["places"], "edges": [edge, reverse]})
        self.assertEqual({(e["edge_id"], e["origin"], e["bidirectional"]) for e in applied["edges"]},
                         {("one", "manual", False), ("two", "manual", False)})
        self.assertIsNone(svc.storage.get_place(world.world_id, "gone"))
        old = await self.client.post("/api/world/editor/save", json={"world_id": world.world_id,
                                                                   "places": boot["places"]})
        self.assertEqual(old.status, 400)

    async def test_uploaded_world_map_endpoints_vision_draft_editor_save_and_worldpack_zip(self) -> None:
        # 1. Switch to custom world & upload custom map image
        await self.client.post("/api/world/apply-template", json={"template_id": "mobile_ark"})
        png_bytes = _make_png((24, 96, 148), size=(128, 72))
        r_up = await self.client.post(
            "/api/world/backdrop/upload",
            json={
                "target": "vector",
                "base64": base64.b64encode(png_bytes).decode("ascii"),
                "filename": "continent_map.png",
            },
        )
        self.assertEqual(r_up.status, 200)

        # 2. Verify /api/world/map-image & /api/world/map-image-data & /api/state world_map_image_url
        r_img = await self.client.get("/api/world/map-image")
        self.assertEqual(r_img.status, 200)
        self.assertTrue(r_img.content_type.startswith("image/"))
        r_img_data = await self.client.get("/api/world/map-image-data")
        self.assertEqual(r_img_data.status, 200)
        self.assertTrue((await r_img_data.json())["data"]["has_image"])
        r_st = await self.client.get("/api/state")
        st = (await r_st.json())["data"]
        self.assertIn("/api/world/map-image", st["world_map_image_url"])

        # 3. AI Vision without configured vision LLM returns graceful non-crashing message
        r_vis_none = await self.client.post("/api/world/vision-analyze-map", json={})
        self.assertEqual(r_vis_none.status, 200)
        vis_none = (await r_vis_none.json())["data"]
        self.assertFalse(vis_none["ok"])
        self.assertTrue(bool(vis_none["message"]))

        # 4. AI Vision with mocked vision LLM returns Draft Preview WITHOUT mutating live places!
        live_before = len(self.svc.storage.list_places("mobile_ark"))

        async def fake_vision_llm(system_prompt: str, user_prompt: str, images: list[str]) -> str:
            return json.dumps(
                {
                    "world_title": "云海群岛",
                    "tagline": "浮岛与云轨交织的航路",
                    "recommended_home_id": "v_harbor",
                    "places": [
                        {"place_id": "v_harbor", "name": "翡翠港", "kind": "home", "x_pct": 0.22, "y_pct": 0.65, "summary": "起航母港", "fog_state": "home"},
                        {"place_id": "v_spire", "name": "风铃尖塔", "kind": "tower", "x_pct": 0.56, "y_pct": 0.34, "summary": "云端观测塔", "fog_state": "visited"},
                        {"place_id": "v_glacier", "name": "冰雾极境", "kind": "landmark", "x_pct": 0.84, "y_pct": 0.24, "summary": "未知雪峰", "fog_state": "heard"},
                    ],
                    "routes": [
                        {"from_place_id": "v_harbor", "to_place_id": "v_spire", "mode": "rail", "duration_min": 45, "label": "云轨干线"},
                        {"from_place_id": "v_spire", "to_place_id": "v_glacier", "mode": "flight", "duration_min": 90, "label": "极地航线"},
                    ],
                },
                ensure_ascii=False,
            )

        self.svc.attach_hooks(vision_llm_callable=fake_vision_llm)
        r_vis = await self.client.post("/api/world/vision-analyze-map", json={})
        self.assertEqual(r_vis.status, 200)
        vis = (await r_vis.json())["data"]
        self.assertTrue(vis["ok"])
        self.assertIn("draft", vis)
        draft = vis["draft"]
        self.assertEqual(len(draft["places"]), 3)
        self.assertEqual(len(draft["routes"]), 2)
        self.assertEqual(len(self.svc.storage.list_places("mobile_ark")), live_before, "Vision must NOT overwrite live world before Save!")

        # 5. Manual Editor atomic save persists new places, routes, home & current location
        r_ed = await self.client.post(
            "/api/world/editor/save",
            json={
                "world_id": "mobile_ark",
                "role_id": draft["role_id"],
                "base_world_revision": draft["base_world_revision"],
                "backdrop_revision": draft["backdrop_revision"],
                "places": draft["places"],
                "edges": draft["routes"],
                "home_place_id": draft["places"][0]["place_id"],
                "current_place_id": draft["places"][1]["place_id"],
            },
        )
        self.assertEqual(r_ed.status, 200)
        ed_data = (await r_ed.json())["data"]
        self.assertEqual(len(ed_data["places"]), 3)
        self.assertEqual(len(ed_data["edges"]), 2)
        self.assertEqual(ed_data["presence"]["current_place_id"], draft["places"][1]["place_id"])

        # 6. .worldpack.zip export bundles embedded custom backdrop asset and restores cleanly
        r_exp = await self.client.get("/api/worldpack/export?world_id=mobile_ark&format=base64")
        self.assertEqual(r_exp.status, 200)
        import zipfile
        public = (await r_exp.json())["data"]["base64"]
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(public))) as zf:
            self.assertEqual(set(zf.namelist()), {"manifest.json", "worldpack.json"})
            doc = json.loads(zf.read("worldpack.json"))
            self.assertEqual(doc["initial_presence"], {})
            self.assertNotIn("role_id", doc["world"])
            self.assertFalse(any("lat" in place for place in doc["places"]))
        url = "/api/worldpack/export?world_id=mobile_ark&assets=world"
        preview = (await (await self.client.get(url + "&format=preview")).json())["data"]
        digest = preview["preview_hash"]
        self.assertEqual(len(digest), 64)
        rejected = await self.client.get(url + "&include_names=1&preview_hash=" + digest)
        self.assertEqual(rejected.status, 409)
        r_exp = await self.client.get(url + "&preview_hash=" + digest)
        self.assertEqual(r_exp.status, 200)
        reviewed = (await r_exp.json())["data"]
        self.assertEqual(reviewed["preview_hash"], digest)
        zip_b64 = reviewed["base64"]
        self.assertTrue(bool(zip_b64))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(zip_b64)), "r") as zf:
            names = zf.namelist()
            self.assertTrue(any(n.startswith("assets/") for n in names), f"Expected bundled custom map asset in zip, got {names}")
        # Import into an independent data directory to rule out accidental local cache hits.
        from bridges.scene_art.common import sanitize_and_strip_exif
        with tempfile.TemporaryDirectory() as target:
            copy = MapCompanionService(data_dir=target, offline_weather_only=True)
            try:
                restored = copy.import_worldpack({"base64": zip_b64}, cleaner=sanitize_and_strip_exif)
                key = restored["world"]["vector_map"]["backdrop_cache_key"]
                self.assertTrue(key.startswith("wp_"))
                self.assertTrue((Path(target) / "map_art" / (key + ".png")).is_file())
            finally:
                copy.close()

    async def test_scene_chat_handler_and_reply_override_private_only(self) -> None:
        calls: list[dict] = []

        async def custom_handler(payload, snapshot):
            calls.append({"text": payload["text"], "place": snapshot["place_name"]})
            return {"reply": f"私聊真回复：{payload['text']}", "mood": "warm"}

        self.svc.register_scene_chat_handler(custom_handler)
        r1 = await self.client.post("/api/scene/chat", json={"text": "一起泡杯茶吧"})
        self.assertEqual(r1.status, 200)
        d1 = (await r1.json())["data"]
        self.assertEqual(d1["reply_message"]["text"], "私聊真回复：一起泡杯茶吧")
        self.assertEqual(len(calls), 1)

        # Explicit reply_text_override takes precedence without invoking handler again
        r2 = await self.client.post(
            "/api/scene/chat",
            json={"text": "晚安", "reply_text_override": "桥接直通回复：晚安好梦"},
        )
        self.assertEqual(r2.status, 200)
        self.assertEqual((await r2.json())["data"]["reply_message"]["text"], "桥接直通回复：晚安好梦")
        self.assertEqual(len(calls), 1)

        # Group scope routes through scene_chat_handler with sanitized snapshot,
        # NEVER honoring private reply_text_override or sync_to_qq
        r3 = await self.client.post(
            "/api/scene/chat",
            json={"text": "群里打招呼", "scope": "group", "sync_to_qq": True, "reply_text_override": "SECRET_PRIVATE"},
        )
        self.assertEqual(r3.status, 200)
        d3 = (await r3.json())["data"]
        self.assertTrue(d3["ok"])
        self.assertNotIn("SECRET_PRIVATE", d3["reply_message"]["text"])
        self.assertFalse(d3["sync_to_qq"])
        self.assertEqual(len(calls), 2)

    async def test_tile_etag_304_and_cache_control(self) -> None:
        sample = _make_png((10, 20, 30), size=(8, 8))

        async def fake_tile(source, z, x, y):
            return (sample, "image/png")

        with patch.object(self.svc.geo_gateway, "fetch_tile", side_effect=fake_tile):
            r1 = await self.client.get("/api/tiles/nasa_black_marble/2/1/1")
            self.assertEqual(r1.status, 200)
            self.assertIn("max-age=86400", r1.headers.get("Cache-Control", ""))
            etag = r1.headers.get("ETag")
            self.assertTrue(bool(etag))

            r2 = await self.client.get("/api/tiles/nasa_black_marble/2/1/1", headers={"If-None-Match": etag})
            self.assertEqual(r2.status, 304)

    def test_zero_carto_urls_in_production_code(self) -> None:
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith((".git/", "tests/", "data/", "pages/陪伴地图/vendor/", "__pycache__/")):
                continue
            if path.suffix.lower() not in {".py", ".js", ".mjs", ".html", ".css", ".json", ".yaml", ".yml"}:
                continue
            txt = path.read_text(encoding="utf-8", errors="ignore").lower()
            self.assertNotIn("cartocdn.com", txt, f"CARTO URL leaked in {rel}")
            self.assertNotIn("carto_dark", txt, f"carto_dark leaked in {rel}")
            self.assertNotIn("carto_light", txt, f"carto_light leaked in {rel}")

    def test_vision_json_parser_edge_cases(self) -> None:
        raw = extract_json_object('```json\n{"places":[{"name":"北城","x_pct":1.5,"y_pct":-0.2}],"routes":[]}\n```')
        parsed = normalize_vision_map_proposal(raw, world_id="w_test")
        self.assertEqual(len(parsed["places"]), 1)
        self.assertLessEqual(parsed["places"][0]["canvas_x"], 0.95)
        self.assertGreaterEqual(parsed["places"][0]["canvas_y"], 0.06)

    async def test_live_companion_mood_sync_override_and_scene_prompt_injection(self) -> None:
        live_mood_payload = {
            "synced": True,
            "source": "companion_live",
            "mood": "happy",
            "mood_label": "小开心",
            "mood_summary": "上午那几段练得还算顺手，整个人轻快不少。",
            "mood_axes": {"joy": 8.2, "anger": 1.0, "sadness": 1.2, "fear": 1.1},
            "baseline": 6.5,
            "intensity": "moderate",
            "updated_at": "2026-12-02T05:30:00+00:00",
        }
        self.svc.attach_hooks(live_mood_fn=lambda: dict(live_mood_payload))

        # 1. Private bootstrap & scene snapshot automatically reflect synced live mood
        r_boot = await self.client.get("/api/bootstrap")
        self.assertEqual(r_boot.status, 200)
        snap = (await r_boot.json())["data"]["scene_snapshot"]
        self.assertEqual(snap["mood"], "happy")
        self.assertEqual(snap["mood_label"], "小开心")
        self.assertTrue(snap["live_mood"]["synced"])
        self.assertIn("练得还算顺手", snap["live_mood"]["mood_summary"])

        # 2. Scene art prompt organically injects live mood summary & framing cues
        rid, world, presence, place = self.svc.resolve_active_context()
        snap_obj = await self.svc._build_snapshot_async(world=world, presence=presence, place=place, scope_kind="private")
        prompt = self.art_bridge._compose_scene_prompt(snap_obj)
        self.assertIn("小开心", prompt)
        self.assertIn("练得还算顺手", prompt)
        self.assertIn("generous headroom", prompt)

        # 3. Manual神态 override still works AND "auto" restores live mood sync
        r_ov = await self.client.post("/api/presence/action", json={"action": "set_mood", "mood": "thinking"})
        self.assertEqual(r_ov.status, 200)
        ov_snap = (await r_ov.json())["data"]["scene_snapshot"]
        self.assertEqual(ov_snap["mood"], "thinking")
        self.assertTrue(ov_snap["live_mood"]["manual_override"])

        r_auto = await self.client.post("/api/presence/action", json={"action": "set_mood", "mood": "auto"})
        self.assertEqual(r_auto.status, 200)
        auto_snap = (await r_auto.json())["data"]["scene_snapshot"]
        self.assertEqual(auto_snap["mood"], "happy")
        self.assertEqual(auto_snap["mood_label"], "小开心")
        self.assertFalse(auto_snap["live_mood"]["manual_override"])

        # 4. Group scope strips private mood_summary & axes defensively
        r_grp = await self.client.get("/api/state?scope=group")
        self.assertEqual(r_grp.status, 200)
        grp_lm = (await r_grp.json())["data"]["scene_snapshot"]["live_mood"]
        self.assertEqual(grp_lm["mood_summary"], "")
        self.assertEqual(grp_lm["mood_axes"], {})

    async def test_background_art_job_survives_caller_disconnect_and_persists_to_disk(self) -> None:
        import asyncio

        started = asyncio.Event()
        release = asyncio.Event()
        sample_png = _make_png((212, 178, 134), size=(96, 54))

        async def slow_fake_backend(*args, **kwargs):
            started.set()
            await release.wait()
            return (sample_png, "MockArtBackend")

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=slow_fake_backend):
            # 1. Start a synchronous-mode job and simulate caller disconnecting/cancelling mid-flight!
            caller_task = asyncio.create_task(
                self.art_bridge.submit_art_job(
                    kind="scene_art",
                    role_id="companion",
                    world_id="modern_apartment",
                    place_id="apt:home",
                    target="scene",
                    wait_for_completion=True,
                    coro_factory=lambda: self.art_bridge.generate_scene_art(force=True, aspect_ratio="16:9"),
                )
            )
            await asyncio.wait_for(started.wait(), timeout=2.0)

            # Verify running job is visible in /api/bootstrap & /api/art/jobs while in progress
            r_list = await self.client.get("/api/art/jobs")
            self.assertEqual(r_list.status, 200)
            jobs_running = (await r_list.json())["data"]["jobs"]
            self.assertEqual(len(jobs_running), 1)
            job_id = jobs_running[0]["job_id"]
            self.assertEqual(jobs_running[0]["status"], "running")

            # Disconnect caller (as if user switched AstrBot plugin tab!)
            caller_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller_task

            # Release backend work — detached server-side task MUST still finish & persist!
            release.set()
            for _ in range(30):
                await asyncio.sleep(0.05)
                r_job = await self.client.get(f"/api/art/jobs/{job_id}?data=1")
                self.assertEqual(r_job.status, 200)
                job_doc = (await r_job.json())["data"]["job"]
                if job_doc["status"] == "completed":
                    break
            else:
                self.fail("Background art job did not complete after caller disconnected!")

            self.assertEqual(job_doc["status"], "completed")
            sa = job_doc["result"]["scene_art"]
            self.assertTrue(sa["has_art"])
            self.assertTrue(sa["data_url"].startswith("data:image/"))

            # Returning to /api/bootstrap sees BOTH completed job AND disk-persisted scene artwork!
            r_boot = await self.client.get("/api/bootstrap")
            boot = (await r_boot.json())["data"]
            self.assertTrue(boot["scene_art"]["has_art"])
            self.assertTrue(any(j["job_id"] == job_id and j["status"] == "completed" for j in boot["art_jobs"]))

    async def test_scene_art_framing_defaults_and_custom_crop_persistence(self) -> None:
        # 1. Default framing is zero-crop contain + cover upper-third focal (50%, 22%)
        r_boot = await self.client.get("/api/bootstrap")
        self.assertEqual(r_boot.status, 200)
        boot = (await r_boot.json())["data"]
        framing0 = boot["scene_art"]["framing"]
        self.assertEqual(framing0["fit_mode"], "contain")
        self.assertAlmostEqual(framing0["focal_x"], 50.0, places=1)
        self.assertAlmostEqual(framing0["focal_y"], 22.0, places=1)
        self.assertAlmostEqual(framing0["zoom"], 1.0, places=2)

        # 2. Persist custom cover focal crop + zoom
        ck = boot["scene_art"]["cache_key"]
        pid = boot["scene_snapshot"]["place_id"]
        r_save = await self.client.post(
            "/api/scene/art-framing",
            json={
                "cache_key": ck,
                "place_id": pid,
                "fit_mode": "cover",
                "focal_x": 62.5,
                "focal_y": 18.0,
                "zoom": 1.24,
            },
        )
        self.assertEqual(r_save.status, 200)
        saved = (await r_save.json())["data"]["framing"]
        self.assertEqual(saved["fit_mode"], "cover")
        self.assertAlmostEqual(saved["focal_x"], 62.5, places=1)
        self.assertAlmostEqual(saved["focal_y"], 18.0, places=1)
        self.assertAlmostEqual(saved["zoom"], 1.24, places=2)

        # 3. Reloading /api/scene returns persisted custom framing
        r_scene = await self.client.get("/api/scene")
        self.assertEqual(r_scene.status, 200)
        f2 = (await r_scene.json())["data"]["scene_art"]["framing"]
        self.assertEqual(f2["fit_mode"], "cover")
        self.assertAlmostEqual(f2["focal_x"], 62.5, places=1)
        self.assertAlmostEqual(f2["focal_y"], 18.0, places=1)
        self.assertAlmostEqual(f2["zoom"], 1.24, places=2)

    async def test_unoccupied_indoor_space_strict_companion_present_flags(self) -> None:
        from core.world_models import IndoorSpace, PlaceNode, RoomSpec

        _, world, presence, cur_place = self.svc.resolve_active_context()
        other_place = PlaceNode(
            place_id=f"{world.world_id}:other_city_loft",
            world_id=world.world_id,
            region_name="北京",
            city="北京",
            name="京郊画室公寓",
            kind="studio",
            lat=39.9042,
            lng=116.4074,
            indoor_space_id="sp_unoccupied_beijing",
        )
        self.svc.storage.upsert_place(other_place)
        other_space = IndoorSpace(
            space_id="sp_unoccupied_beijing",
            world_id=world.world_id,
            place_id=other_place.place_id,
            name="京郊空置画室",
            rooms=[
                RoomSpec(
                    room_id="rm_bj_atelier",
                    name="北窗画室",
                    kind="atelier",
                    floor_id="F1",
                    flooring="oak_plank",
                    x=40, y=50, w=260, h=180,
                )
            ],
        )
        self.svc.storage.upsert_indoor_space(other_space)

        r_boot = await self.client.get("/api/bootstrap")
        self.assertEqual(r_boot.status, 200)
        spaces = (await r_boot.json())["data"]["indoor_spaces"]
        by_id = {s["space_id"]: s for s in spaces}
        self.assertIn("sp_unoccupied_beijing", by_id)

        unocc = by_id["sp_unoccupied_beijing"]
        self.assertFalse(unocc["companion_present"], "Unoccupied space must report companion_present=False")
        self.assertEqual(unocc["place_city"], "北京")
        self.assertTrue(all(not fl["companion_present"] for fl in unocc["floors"]))
        self.assertTrue(all(not rm["companion_present"] for rm in unocc["rooms"]))

        # Companion's actual home space has companion_present=True on exactly 1 floor & 1 room
        active_spaces = [s for s in spaces if s["companion_present"]]
        self.assertEqual(len(active_spaces), 1)
        self.assertNotEqual(active_spaces[0]["space_id"], "sp_unoccupied_beijing")
        self.assertEqual(sum(1 for fl in active_spaces[0]["floors"] if fl["companion_present"]), 1)
        self.assertEqual(sum(1 for rm in active_spaces[0]["rooms"] if rm["companion_present"]), 1)

        # While commuting, ZERO indoor spaces should claim companion_present=True
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone
        now_dt = datetime.now(timezone.utc)
        self.svc.storage.upsert_presence(
            replace(
                presence,
                state="commuting",
                transit={
                    "from_place_id": cur_place.place_id,
                    "to_place_id": other_place.place_id,
                    "started_at": now_dt.isoformat(),
                    "eta_at": (now_dt + timedelta(minutes=25)).isoformat(),
                    "duration_min": 25.0,
                    "progress": 0.4,
                    "waypoints": [[cur_place.lat, cur_place.lng], [other_place.lat, other_place.lng]],
                },
            )
        )
        r_state = await self.client.get("/api/state")
        self.assertEqual(r_state.status, 200)
        commute_spaces = (await r_state.json())["data"]["indoor_spaces"]
        self.assertTrue(all(not s["companion_present"] for s in commute_spaces))

    async def test_indoor_architect_crud_and_ai_remodel_draft_preview(self) -> None:
        r_boot = await self.client.get("/api/bootstrap")
        boot = (await r_boot.json())["data"]
        sp0 = boot["indoor_spaces"][0]
        sp_id = sp0["space_id"]
        orig_floor_count = len(sp0["floors"])

        # 1. Without LLM connected, AI remodel returns honest llm_unavailable & mutates NOTHING
        r_no_llm = await self.client.post(
            "/api/indoor/ai-remodel",
            json={"space_id": sp_id, "instruction": "不要钢琴"},
        )
        self.assertEqual(r_no_llm.status, 200)
        no_llm_data = (await r_no_llm.json())["data"]
        self.assertFalse(no_llm_data["ok"])
        self.assertEqual(no_llm_data["reason"], "llm_unavailable")

        # With real LLM callable, AI remodel returns Draft Preview ONLY — never mutates SQLite!
        async def _fake_remodel_llm(_sys: str, _usr: str) -> str:
            return json.dumps({
                "summary": "二楼加一间和风茶室",
                "changes": ["新增二楼和风茶室"],
                "floors": [
                    *sp0["floors"],
                    {
                        "floor_id": "F2",
                        "label": "2层 · 茶室",
                        "level": 2,
                        "rooms": [
                            {
                                "room_id": "tea_f2",
                                "name": "和风茶室",
                                "kind": "tea",
                                "flooring": "tatami",
                                "x": 40, "y": 50, "w": 240, "h": 180,
                                "furniture": [],
                            }
                        ],
                    },
                ],
            }, ensure_ascii=False)

        self.svc._llm_callable = _fake_remodel_llm
        r_ai = await self.client.post(
            "/api/indoor/ai-remodel",
            json={
                "space_id": sp_id,
                "instruction": "二楼加一间和风茶室，再加一间静谧琴房，地板换和风榻榻米",
            },
        )
        self.assertEqual(r_ai.status, 200)
        ai_data = (await r_ai.json())["data"]
        self.assertTrue(ai_data["ok"])
        self.assertTrue(ai_data["preview_only"])
        draft_sp = ai_data["draft_space"]
        self.assertGreater(len(draft_sp["floors"]), orig_floor_count)
        self.assertTrue(any("茶室" in r["name"] or "琴房" in r["name"] for r in draft_sp["rooms"]))

        # Verify DB is completely unchanged before explicit Save
        sp_after_preview = self.svc.storage.get_indoor_space(sp_id)
        self.assertEqual(len(sp_after_preview.floors), orig_floor_count)

        # 2. Full architect CRUD: add_floor, rename_floor, reorder_floors, add_room, update_room, delete_room, delete_floor
        r_add_fl = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "add_floor", "floor_id": "F2", "label": "二层阁楼", "level": 2},
        )
        self.assertEqual(r_add_fl.status, 200)
        r_ren = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "rename_floor", "floor_id": "F2", "label": "二层 · 星空画室"},
        )
        self.assertEqual(r_ren.status, 200)
        fls = (await r_ren.json())["data"]["indoor_space"]["floors"]
        self.assertEqual(next(f for f in fls if f["floor_id"] == "F2")["label"], "二层 · 星空画室")

        r_reord = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "reorder_floors", "floor_order": ["F2", "F1"]},
        )
        self.assertEqual(r_reord.status, 200)
        self.assertEqual((await r_reord.json())["data"]["indoor_space"]["floors"][0]["floor_id"], "F2")

        r_add_rm = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "add_room", "floor_id": "F2", "name": "观星琴房", "kind": "music"},
        )
        self.assertEqual(r_add_rm.status, 200)
        rooms_now = (await r_add_rm.json())["data"]["indoor_space"]["rooms"]
        music_rm = next(r for r in rooms_now if r["name"] == "观星琴房")

        r_upd = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "update_room", "room_id": music_rm["room_id"], "name": "海景琴房", "w": 256, "h": 160},
        )
        self.assertEqual(r_upd.status, 200)
        upd_rm = next(r for r in (await r_upd.json())["data"]["indoor_space"]["rooms"] if r["room_id"] == music_rm["room_id"])
        self.assertEqual(upd_rm["name"], "海景琴房")
        self.assertAlmostEqual(upd_rm["w"], 256.0)

        r_del_rm = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "delete_room", "room_id": music_rm["room_id"]},
        )
        self.assertEqual(r_del_rm.status, 200)
        self.assertFalse(any(r["room_id"] == music_rm["room_id"] for r in (await r_del_rm.json())["data"]["indoor_space"]["rooms"]))

        r_del_fl = await self.client.post(
            "/api/indoor/update",
            json={"space_id": sp_id, "action": "delete_floor", "floor_id": "F2"},
        )
        self.assertEqual(r_del_fl.status, 200)
        self.assertEqual(len((await r_del_fl.json())["data"]["indoor_space"]["floors"]), orig_floor_count)

        # 3. Verify updated world-architect SKILL.md covers 3-domain indoor capabilities
        skill_text = (ROOT / "skills" / "world-architect" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("mobile_ark", skill_text)
        self.assertIn("map_room_studio", skill_text)
        self.assertIn("edit_indoor", skill_text)
        self.assertIn("companion_present", skill_text)


if __name__ == "__main__":
    unittest.main()
