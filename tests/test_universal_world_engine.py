"""Comprehensive tests for Universal World Engine v2, Built-in Skill, LLM Tools,
Zero-Lore Hygiene, Hybrid AI Illustrated Map & Floorplan Studio, Reference-Image
& Mask Inpainting Compositing, 8-Version History, and Draggable Anchor Calibration.
"""

from __future__ import annotations

import base64
import io
import json
import re
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main as plugin_main
from bridges.companion_bridge import CompanionBridge
from bridges.scene_art_bridge import (
    MAX_BACKDROP_HISTORY,
    MAX_BACKDROP_UPLOAD_BYTES,
    SceneArtBridge,
    compose_floorplan_prompt,
    compose_vector_map_prompt,
    composite_masked_edit,
    sanitize_and_strip_exif,
)
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.world_generator import (
    CANONICAL_FURNITURE_TYPES,
    _rooms_have_overlap_or_out_of_bounds,
    design_floorplan_rooms,
    generate_world_from_persona,
)
from core.worldpack import TEMPLATE_DISPLAY_ORDER, WorldPackManager

# Forbidden personal lore regex built via unicode escapes so this test file itself
# has 0 literal hits during repo-wide hygiene checks.
_FORBIDDEN_LORE_RE = re.compile(
    "|".join(
        [
            "\u7ef4\u4e5f\u7eb3",
            "Vi" + "enna",
            "\u91d1\u8272\u5927\u5385",
            "Musik" + "verein",
            "\u4e09\u5f97\u5229",
            "Sun" + "tory",
            "\u51ac\u9a6c",
            "\u548c\u7eb1",
            "ka" + "zusa",
            "\u6709\u6240\u601d",
            "\u897f\u5b89",
            "Xi'" + "an",
            "\u5e1d\u56fd\u9152\u5e97",
            "\u4e2d\u592e\u5496\u5561\u9986",
            "\u8428\u5c14\u8328\u5821",
        ]
    ),
    re.IGNORECASE,
)

# Full merged repo scanned with ZERO file exclusions for personal lore hygiene
_PEER_OWNED_RELPATHS: set[str] = set()


def _make_png(rgb: tuple[int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif(rgb: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    img = Image.new("RGB", (48, 32), rgb)
    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMake"
    exif[0x0110] = "SecretModelX"
    exif[0x013B] = "PrivateAuthorName"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_center_mask_png(size: tuple[int, int] = (64, 64), box: tuple[int, int, int, int] = (20, 20, 44, 44)) -> bytes:
    """White rectangle in center (repaint), black outside (keep)."""
    img = Image.new("L", size, 0)
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            img.putpixel((x, y), 255)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _data_url(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


class TestUniversalTemplatesSkillAndHygiene(unittest.TestCase):
    def test_six_universal_templates_schema_v2_and_non_overlapping_rooms(self) -> None:
        mgr = WorldPackManager(ROOT / "assets" / "presets")
        presets = mgr.list_presets()
        ids = [p["template_id"] for p in presets]
        self.assertEqual(ids, list(TEMPLATE_DISPLAY_ORDER))
        self.assertEqual(len(presets), 7)

        for tid in TEMPLATE_DISPLAY_ORDER:
            path = ROOT / "assets" / "presets" / f"{tid}.json"
            self.assertTrue(path.is_file(), f"Missing template {tid}.json")
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw.get("schema_version"), 2, f"{tid} must be schema_version 2")
            self.assertTrue(raw.get("default_city", {}).get("name"), f"{tid} missing default_city.name")
            self.assertIn(
                raw.get("vector_map", {}).get("terrain_style"),
                {"coastal", "courtyard", "urban", "campus", "fantasy", "atelier"},
            )
            self.assertEqual(raw.get("sample_photos") or [], [], f"{tid} must not include fake photos")

            bundle = mgr.load_preset(tid)
            self.assertGreaterEqual(len(bundle.places), 5, f"{tid} needs >= 5 places")
            self.assertTrue(
                any(p.fog_state == "heard" for p in bundle.places),
                f"{tid} should include at least 1 fog ('heard') place",
            )
            self.assertGreaterEqual(len(bundle.indoor_spaces), 1, f"{tid} needs >= 1 indoor space")
            for sp in bundle.indoor_spaces:
                self.assertGreaterEqual(len(sp.rooms), 4, f"{tid}:{sp.space_id} needs >= 4 rooms")
                self.assertFalse(
                    _rooms_have_overlap_or_out_of_bounds(sp.rooms),
                    f"{tid}:{sp.space_id} has overlapping or out-of-bounds rooms!",
                )
                for room in sp.rooms:
                    for item in room.furniture:
                        self.assertIn(
                            item.get("type"),
                            CANONICAL_FURNITURE_TYPES,
                            f"{tid}:{room.room_id} uses unknown furniture type {item.get('type')!r}",
                        )

    def test_zero_hardcoded_personal_lore_across_all_owned_files(self) -> None:
        scan_exts = {".py", ".js", ".mjs", ".html", ".css", ".json", ".md", ".yaml", ".yml"}
        hits: list[str] = []
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith((".git/", "data/", "pages/陪伴地图/vendor/", "__pycache__/")):
                continue
            if "/__pycache__/" in rel or rel in _PEER_OWNED_RELPATHS:
                continue
            if path.suffix.lower() not in scan_exts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            m = _FORBIDDEN_LORE_RE.search(text)
            if m:
                hits.append(f"{rel}: matched {m.group(0)!r}")
        self.assertEqual(hits, [], f"Personal character/city lore found in owned files: {hits}")

    def test_builtin_world_architect_skill_file_valid(self) -> None:
        skill_path = ROOT / "skills" / "world-architect" / "SKILL.md"
        self.assertTrue(skill_path.is_file(), "Missing skills/world-architect/SKILL.md")
        content = skill_path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---"), "SKILL.md must begin with YAML frontmatter")
        parts = content.split("---", 2)
        self.assertGreaterEqual(len(parts), 3, "SKILL.md must have closed YAML frontmatter")
        fm = parts[1]
        self.assertIn("name: world-architect", fm)
        self.assertIn("description:", fm)
        body = parts[2]
        for token in (
            "schema_version",
            "map_observe",
            "map_room_studio",
            "map_world_edit",
            "apply_template",
            "design_floorplan",
            "add_landmark",
            "generate_illustrated_map",
            "NO text labels",
            "alchemy_desk",
            "telescope",
        ):
            self.assertIn(token, body, f"SKILL.md missing required guidance for {token}")

    def test_exif_stripping_and_feathered_mask_compositing(self) -> None:
        jpeg_exif = _make_jpeg_with_exif()
        self.assertIn(b"SecretCameraMake", jpeg_exif)
        cleaned, mime, ext = sanitize_and_strip_exif(jpeg_exif, filename="photo.jpg")
        self.assertEqual(mime, "image/jpeg")
        self.assertEqual(ext, "jpg")
        self.assertNotIn(b"SecretCameraMake", cleaned, "EXIF camera make must be stripped!")
        self.assertNotIn(b"PrivateAuthorName", cleaned, "EXIF author must be stripped!")

        # Feathered mask compositing: outer pixels MUST stay 100% original Blue; center MUST become Red!
        orig = _make_png((0, 0, 255), size=(64, 64))
        edited = _make_png((255, 0, 0), size=(64, 64))
        mask = _make_center_mask_png(size=(64, 64), box=(20, 20, 44, 44))
        out_bytes = composite_masked_edit(orig, edited, mask, feather_px=6)
        out_img = Image.open(io.BytesIO(out_bytes)).convert("RGB")
        # Corners far outside mask + feather radius: 100% pixel-identical original Blue!
        for pt in ((0, 0), (2, 2), (61, 61), (2, 61), (61, 2)):
            self.assertEqual(out_img.getpixel(pt), (0, 0, 255), f"Unmasked pixel {pt} was altered!")
        # Center well inside mask: Red from edited image!
        center_px = out_img.getpixel((32, 32))
        self.assertGreater(center_px[0], 235)
        self.assertLess(center_px[2], 20)


class TestPersonaGeneratorAndCompanionProfile(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def test_persona_generator_valid_json_fenced_overlap_repack_and_malformed_fallback(self) -> None:
        worlds_dir = self.tmp_path / "worlds"

        # 1. Valid LLM JSON with intentionally overlapping rooms -> auto-repacked into clean grid!
        fenced_payload = """Here is your world:
```json
{
  "schema_version": 2,
  "name": "山茶花书屋小镇",
  "tagline": "雨后石板路与旧书香气",
  "aesthetic_hint": "温暖手绘水彩小镇与木质阁楼书屋",
  "mode": "custom",
  "theme_id": "dusk_amber",
  "default_city": {"name": "山茶镇", "region": "南麓谷", "lat": 30.25, "lng": 120.15, "timezone": "Asia/Shanghai"},
  "vector_map": {"backdrop_mode": "vector", "terrain_style": "courtyard"},
  "places": [
    {"id": "cam:home", "name": "山茶阁楼书屋", "category": "home", "indoor_or_outdoor": "indoor", "canvas_pos": [0.45, 0.45], "fog_state": "home", "indoor_space_id": "indoor:cam_home", "travel_routes": ["cam:tea", "cam:hill"]},
    {"id": "cam:tea", "name": "石桥茶亭", "category": "teahouse", "indoor_or_outdoor": "indoor", "canvas_pos": [0.68, 0.36], "fog_state": "visited"},
    {"id": "cam:hill", "name": "观云茶坡", "category": "park", "indoor_or_outdoor": "outdoor", "canvas_pos": [0.25, 0.68], "fog_state": "heard"}
  ],
  "indoor_spaces": [
    {
      "id": "indoor:cam_home",
      "place_id": "cam:home",
      "name": "山茶阁楼书屋 · 平面",
      "rooms": [
        {"id": "r1", "name": "阅览厅", "kind": "living", "bounds": [50, 50, 220, 200], "furniture": [{"type": "sofa"}, {"type": "bookshelf"}]},
        {"id": "r2", "name": "手账书房", "kind": "study", "bounds": [60, 60, 220, 200], "furniture": [{"type": "desk"}, {"type": "lamp"}]},
        {"id": "r3", "name": "阁楼卧房", "kind": "bedroom", "bounds": [60, 60, 200, 150], "furniture": [{"type": "bed"}]},
        {"id": "r4", "name": "观雨茶廊", "kind": "balcony", "bounds": [70, 70, 150, 150], "furniture": [{"type": "tea_table"}, {"type": "plant"}]}
      ]
    }
  ]
}
```
"""
        llm_calls = []

        async def mock_llm_ok(sys_p: str, usr_p: str) -> str:
            llm_calls.append((sys_p, usr_p))
            return fenced_payload

        res = await generate_world_from_persona(
            "喜欢旧书、山茶花与雨后泡茶的温柔图书管理员",
            role_name="阿宁",
            llm_callable=mock_llm_ok,
            persist_dir=worlds_dir,
        )
        self.assertEqual(len(llm_calls), 1, "LLM must be called exactly ONCE")
        self.assertEqual(res["source"], "llm")
        self.assertEqual(res["bundle"].world.name, "山茶花书屋小镇")
        self.assertEqual(res["bundle"].world.role_name, "阿宁")
        self.assertTrue(Path(res["saved_path"]).is_file(), "Generated WorldPack must be persisted under data/worlds/")
        rooms = res["bundle"].indoor_spaces[0].rooms
        self.assertEqual(len(rooms), 4)
        self.assertFalse(_rooms_have_overlap_or_out_of_bounds(rooms), "Overlapping LLM rooms must be auto-repacked!")

        # 2. Malformed LLM output -> graceful fallback, never crashes!
        async def mock_llm_broken(sys_p: str, usr_p: str) -> str:
            return "sorry, I cannot output json right now {{{ broken"

        fb = await generate_world_from_persona(
            "居住在海边灯塔与画室的自由插画师",
            role_name="小海",
            llm_callable=mock_llm_broken,
            persist_dir=worlds_dir,
        )
        self.assertEqual(fb["source"], "fallback")
        self.assertGreaterEqual(len(fb["bundle"].places), 4)
        self.assertGreaterEqual(len(fb["bundle"].indoor_spaces[0].rooms), 4)
        self.assertTrue(Path(fb["saved_path"]).is_file())
        self.assertNotIn("居住在海边灯塔与画室的自由插画师", json.dumps(fb["worldpack"], ensure_ascii=False))

    async def test_repeated_model_ids_create_separate_homes_and_do_not_persist_persona(self) -> None:
        fixed = {
            "world_id": "from-model",
            "world": {"world_id": "modern_apartment", "name": "书院", "mode": "custom"},
            "places": [{"place_id": "home", "name": "阁楼", "indoor_space_id": "indoor_home"}],
            "indoor_spaces": [{"space_id": "indoor_home", "place_id": "home", "rooms": []}],
        }
        ids = {}
        service = MapCompanionService(data_dir=self.tmp_path, offline_weather_only=True)
        try:
            for role in ("owner_a", "owner_b"):
                for n in range(2):
                    result = await service.generate_world_from_persona(
                        {"role_id": role, "persona_text": f"private-{role}"},
                        llm_callable=lambda *_: fixed,
                    )
                    self.assertEqual(result["source"], "llm")
                    world_id = result["world"]["world_id"]
                    home = service.storage.list_indoor_spaces(world_id)[0]
                    home.name = f"{role}-{n}"
                    service.storage.upsert_indoor_space(home)
                    ids[home.space_id] = (role, world_id, home.name)
                    self.assertNotIn("private-", Path(result["saved_path"]).read_text(encoding="utf-8"))
        finally:
            service.close()
        self.assertEqual(len(ids), 4)
        self.assertEqual(len({row[1] for row in ids.values()}), 4)
        service = MapCompanionService(data_dir=self.tmp_path, offline_weather_only=True)
        try:
            for space_id, (role, world_id, name) in ids.items():
                self.assertEqual(service.storage.get_world(world_id).role_id, role)
                self.assertEqual(service.storage.require_indoor_space(space_id, world_id).name, name)
                self.assertEqual(service.storage.get_place(world_id, "home").indoor_space_id, space_id)
        finally:
            service.close()

    async def test_unset_user_city_and_dynamic_private_companion_role_profile(self) -> None:
        pc_data = self.tmp_path / "pc_data"
        db_path = pc_data / "configuration" / "companion-v2.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "CREATE TABLE configuration_values (target_key TEXT, field_id TEXT, value_json TEXT, revision INTEGER)"
            )
            conn.execute(
                "INSERT INTO configuration_values VALUES (?, ?, ?, ?)",
                ("role:default", "role.profile.name", json.dumps("private database marker", ensure_ascii=False), 1),
            )
            conn.execute(
                "INSERT INTO configuration_values VALUES (?, ?, ?, ?)",
                ("role:default", "role.profile.persona", json.dumps("住在江南水乡的茶艺师", ensure_ascii=False), 1),
            )
            conn.execute(
                "INSERT INTO configuration_values VALUES (?, ?, ?, ?)",
                ("role:default", "role.profile.city", json.dumps("苏州", ensure_ascii=False), 1),
            )
            conn.commit()
        finally:
            conn.close()

        svc = MapCompanionService(
            data_dir=self.tmp_path / "map_data",
            plugin_root=ROOT,
            offline_weather_only=True,
            config={},
        )
        try:
            # 1. Unset user_home_city -> "你的城市"
            boot0 = await svc.get_bootstrap(scope="private")
            self.assertEqual(boot0["user_home"]["city"], "你的城市")
            self.assertIn("你的城市", boot0["scene_snapshot"]["distance_arc"]["label"])

            # 2. Connected private_companion dynamically pulls real role profile & private chat binding!
            fake_target = types.SimpleNamespace(
                platform="telegram",
                unified_msg_origin="telegram:FriendMessage:998877",
                display_name="Telegram 私聊",
            )
            fake_host = types.SimpleNamespace(
                get_role_profile=lambda **kwargs: {
                    "name": "林清浅", "persona": "住在江南水乡的茶艺师", "city": "苏州",
                    "private_chat_binding": {"bound": True, "platform": "telegram", "platform_label": "Telegram 私聊"},
                },
                controller=types.SimpleNamespace(
                    data_root=pc_data,
                    runtime=types.SimpleNamespace(data_root=pc_data),
                    session=types.SimpleNamespace(profile=types.SimpleNamespace(target=fake_target)),
                ),
                register_world_provider=lambda pid, **kw: f"reg_{pid}",
                unregister_world_provider=lambda rid: True,
            )
            cb = CompanionBridge(svc)
            self.assertTrue(cb.try_register(host_api=fake_host))
            profile = cb.get_connected_role_profile()
            self.assertTrue(profile["connected"])
            self.assertEqual(profile["role_name"], "林清浅")
            self.assertIn("茶艺师", profile["persona_text"])
            binding = cb.get_private_chat_binding()
            self.assertTrue(binding["bound"])
            self.assertEqual(binding["platform"], "telegram")

            svc.attach_hooks(
                companion_connected_fn=lambda: cb.is_connected,
                role_profile_fn=cb.get_connected_role_profile,
                private_chat_binding_fn=cb.get_private_chat_binding,
            )
            cb.sync_role_profile_from_host()
            boot1 = await svc.get_bootstrap(scope="private")
            self.assertEqual(boot1["connected_role_profile"]["role_name"], "林清浅")
            self.assertTrue(boot1["private_chat_binding"]["bound"])
            self.assertEqual(boot1["scene_snapshot"]["role_name"], "林清浅")
        finally:
            svc.close()


class TestProMapArtStudioAndHttpRoutes(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.gen_calls: list[dict[str, Any]] = []
        self.next_gen_bytes = _make_png((20, 160, 120), size=(64, 64))
        self.native_mask_supported = False

        outer = self

        class _FakeHostImageAPI:
            async def generate_world_scene_image(
                self,
                prompt: str,
                role_id: str = "",
                operation: str = "generate",
                base_image: bytes | None = None,
                mask_bytes: bytes | None = None,
                reference_images: list[bytes] | None = None,
                structure_ref: bytes | None = None,
                strength: float = 0.65,
                aspect_ratio: str = "3:2",
            ) -> dict[str, Any]:
                outer.gen_calls.append(
                    {
                        "prompt": prompt,
                        "operation": operation,
                        "has_base": base_image is not None,
                        "has_mask": mask_bytes is not None,
                        "ref_count": len(reference_images or []),
                        "has_structure_ref": structure_ref is not None,
                        "strength": strength,
                    }
                )
                return {
                    "bytes": outer.next_gen_bytes,
                    "native_mask_applied": outer.native_mask_supported,
                }

        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_path / "data",
            config={},
            offline_weather_only=True,
        )
        self.art_bridge = SceneArtBridge(self.svc, host_api_fn=lambda: _FakeHostImageAPI())
        self.web = MapWebServer(self.svc, scene_art_bridge=self.art_bridge)
        return self.web.app

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    async def test_templates_json_export_import_security_and_anchors(self):
        # 1. List 7 templates (including mobile_ark) & apply jiangnan_courtyard
        r = await self.client.get("/api/world/templates")
        self.assertEqual(r.status, 200)
        tpls = (await r.json())["data"]["templates"]
        self.assertEqual(len(tpls), 7)

        r = await self.client.post("/api/world/apply-template", json={"template_id": "jiangnan_courtyard"})
        self.assertEqual(r.status, 200)
        applied = (await r.json())["data"]
        self.assertEqual(applied["world"]["world_id"], "jiangnan_courtyard")
        self.assertEqual(applied["world"]["vector_map"]["terrain_style"], "courtyard")

        # 1b. HTTP 1-click Persona -> WorldPack generator persists under data/worlds/
        r_gen = await self.client.post(
            "/api/world/generate-from-persona",
            json={"persona_text": "热爱看海和画水彩的温柔插画师，住在海边灯塔小屋", "role_name": "海风"},
        )
        self.assertEqual(r_gen.status, 200)
        gen_data = (await r_gen.json())["data"]
        self.assertTrue(bool(gen_data["saved_path"]))
        self.assertTrue(Path(gen_data["saved_path"]).is_file())
        self.assertGreaterEqual(gen_data["places_created"], 4)

        # Switch back to jiangnan_courtyard for clean export/import round-trip check
        r_back = await self.client.post("/api/world/apply-template", json={"template_id": "jiangnan_courtyard"})
        self.assertEqual(r_back.status, 200)

        # 2. Export clean WorldPack v2 .json and re-import
        r = await self.client.get("/api/world/export")
        self.assertEqual(r.status, 200)
        exp = (await r.json())["data"]
        self.assertTrue(exp["filename"].endswith(".worldpack.json"))
        wp = exp["worldpack"]
        self.assertEqual(wp["schema_version"], 2)

        wp["world_id"] = "imported_custom_yard"
        wp["name"] = "导入测试雅院"
        wp["world"]["world_id"] = "imported_custom_yard"
        wp["world"]["name"] = "导入测试雅院"
        r = await self.client.post("/api/world/import", json={"worldpack": wp})
        self.assertEqual(r.status, 200)
        imp = (await r.json())["data"]
        self.assertEqual(imp["world"]["name"], "导入测试雅院")

        # 3. Security guard: reject XSS script payload
        r_bad = await self.client.post(
            "/api/world/import",
            json={"worldpack": {"name": "<script>alert(1)</script>", "places": []}},
        )
        self.assertEqual(r_bad.status, 400)

        # 4. Draggable anchor calibration persistence (indoor rooms + vector landmarks)
        spaces = self.svc.storage.list_indoor_spaces(imp["world"]["world_id"])
        space = spaces[0]
        r0 = space.rooms[0]
        r_upd = await self.client.post(
            "/api/world/anchors/update",
            json={
                "target": "indoor",
                "space_id": space.space_id,
                "anchors": {r0.room_id: [0.33, 0.44]},
            },
        )
        self.assertEqual(r_upd.status, 200)
        reloaded_space = self.svc.storage.get_indoor_space(space.space_id)
        assert reloaded_space is not None
        self.assertAlmostEqual(reloaded_space.rooms[0].anchor[0], 0.33, places=3)
        self.assertAlmostEqual(reloaded_space.rooms[0].anchor[1], 0.44, places=3)

        places = self.svc.storage.list_places(imp["world"]["world_id"])
        p0 = places[0]
        r_vupd = await self.client.post(
            "/api/world/anchors/update",
            json={
                "target": "vector",
                "world_id": imp["world"]["world_id"],
                "anchors": {p0.place_id: [0.71, 0.29]},
            },
        )
        self.assertEqual(r_vupd.status, 200)
        reloaded_p0 = self.svc.storage.get_place(imp["world"]["world_id"], p0.place_id)
        assert reloaded_p0 is not None
        self.assertAlmostEqual(reloaded_p0.canvas_x, 0.71, places=3)
        self.assertAlmostEqual(reloaded_p0.canvas_y, 0.29, places=3)

    async def test_hybrid_ai_backdrop_cache_refs_mask_inpainting_upload_and_8_version_history(self):
        # Verify spatial prompt has NO text labels invariant
        _, world, _, _ = self.svc.resolve_active_context()
        space = self.svc.storage.list_indoor_spaces(world.world_id)[0]
        fp_prompt = compose_floorplan_prompt(space, style_hint="watercolor")
        self.assertIn("NO text labels", fp_prompt)
        vm_prompt = compose_vector_map_prompt(world, self.svc.storage.list_places(world.world_id))
        self.assertIn("NO text labels", vm_prompt)

        # 1. Generate indoor AI floorplan -> 1st call invokes backend, 2nd call hits disk cache!
        self.next_gen_bytes = _make_png((0, 0, 255), size=(64, 64))
        r1 = await self.client.post("/api/world/backdrop/generate", json={"target": "indoor", "style_hint": "暖木水彩"})
        self.assertEqual(r1.status, 200)
        d1 = (await r1.json())["data"]
        self.assertTrue(d1["ok"])
        self.assertFalse(d1["cached"])
        self.assertEqual(len(self.gen_calls), 1)
        art_key = d1["art_key"]

        r2 = await self.client.post("/api/world/backdrop/generate", json={"target": "indoor", "style_hint": "暖木水彩"})
        self.assertEqual(r2.status, 200)
        d2 = (await r2.json())["data"]
        self.assertTrue(d2["cached"])
        self.assertEqual(len(self.gen_calls), 1, "2nd identical request must hit permanent disk cache!")

        # Serve cached art bytes (+ ETag 304) and data URL
        r_img = await self.client.get(f"/api/world/art/{art_key}")
        self.assertEqual(r_img.status, 200)
        etag = r_img.headers.get("ETag")
        r_304 = await self.client.get(f"/api/world/art/{art_key}", headers={"If-None-Match": etag})
        self.assertEqual(r_304.status, 304)
        r_data = await self.client.get(f"/api/world/art-data/{art_key}")
        self.assertEqual(r_data.status, 200)
        self.assertTrue((await r_data.json())["data"]["data_url"].startswith("data:image/"))

        # 2. Reference-image + Structure-ref generation passes refs & strength cleanly
        ref_url = _data_url(_make_png((100, 200, 50), size=(32, 32)))
        struct_url = _data_url(_make_png((240, 240, 240), size=(64, 64)))
        r_ref = await self.client.post(
            "/api/world/backdrop/generate",
            json={
                "target": "indoor",
                "style_hint": "吉卜力质感",
                "reference_images": [ref_url, ref_url],
                "structure_ref_data_url": struct_url,
                "strength": 0.55,
            },
        )
        self.assertEqual(r_ref.status, 200)
        last_call = self.gen_calls[-1]
        self.assertEqual(last_call["operation"], "edit")
        self.assertEqual(last_call["ref_count"], 2)
        self.assertTrue(last_call["has_structure_ref"])
        self.assertAlmostEqual(last_call["strength"], 0.55, places=2)

        # 3. Interactive Mask Inpainting: unmasked corners stay 100% original Blue, center becomes Red!
        self.next_gen_bytes = _make_png((255, 0, 0), size=(64, 64))
        self.native_mask_supported = False
        mask_url = _data_url(_make_center_mask_png(size=(64, 64), box=(20, 20, 44, 44)))
        base_blue_url = _data_url(_make_png((0, 0, 255), size=(64, 64)))
        r_edit = await self.client.post(
            "/api/world/backdrop/edit",
            json={
                "target": "indoor",
                "edit_prompt": "把客厅沙发换成原木茶席",
                "base_image_data_url": base_blue_url,
                "mask_data_url": mask_url,
                "strength": 0.72,
            },
        )
        self.assertEqual(r_edit.status, 200)
        d_edit = (await r_edit.json())["data"]
        self.assertTrue(d_edit["ok"])
        edited_loaded = self.art_bridge.get_map_art_bytes(d_edit["art_key"])
        assert edited_loaded is not None
        out_img = Image.open(io.BytesIO(edited_loaded[0])).convert("RGB")
        self.assertEqual(out_img.getpixel((2, 2)), (0, 0, 255), "Unmasked corner must remain 100% original Blue!")
        self.assertGreater(out_img.getpixel((32, 32))[0], 235, "Masked center must show new Red edit!")

        # 4. Custom Upload security: EXIF stripped, SVG rejected, >8MiB rejected
        jpeg_exif = _make_jpeg_with_exif()
        r_up = await self.client.post(
            "/api/world/backdrop/upload",
            json={
                "target": "vector",
                "base64": base64.b64encode(jpeg_exif).decode("ascii"),
                "filename": "my_map.jpg",
            },
        )
        self.assertEqual(r_up.status, 200)
        d_up = (await r_up.json())["data"]
        loaded_up = self.art_bridge.get_map_art_bytes(d_up["art_key"])
        assert loaded_up is not None
        self.assertNotIn(b"SecretCameraMake", loaded_up[0], "Uploaded custom backdrop must have EXIF stripped!")

        r_svg = await self.client.post(
            "/api/world/backdrop/upload",
            json={
                "target": "indoor",
                "base64": base64.b64encode(b"<svg><script>alert(1)</script></svg>").decode("ascii"),
                "filename": "bad.svg",
            },
        )
        self.assertEqual(r_svg.status, 400)

        # Oversize upload directly against bridge guard (> 8 MiB)
        with self.assertRaises(ValueError):
            self.art_bridge.save_uploaded_backdrop(
                target="indoor",
                raw_bytes=_make_png((10, 10, 10)) + b"\x00" * (MAX_BACKDROP_UPLOAD_BYTES + 64),
                filename="huge.png",
            )

        # 5. Switch backdrop modes cleanly
        r_mode = await self.client.post(
            "/api/world/backdrop/mode",
            json={"target": "indoor", "backdrop_mode": "vector"},
        )
        self.assertEqual(r_mode.status, 200)
        self.assertEqual((await r_mode.json())["data"]["backdrop_mode"], "vector")

        # 6. 8-Version History pruning + 1-click revert
        for i in range(9):
            color_bytes = _make_png((i * 25, 100, 200), size=(32, 32))
            self.art_bridge.save_uploaded_backdrop(
                target="indoor",
                raw_bytes=color_bytes,
                filename=f"ver_{i}.png",
            )
        r_hist = await self.client.get("/api/world/backdrop/history?target=indoor")
        self.assertEqual(r_hist.status, 200)
        hist = (await r_hist.json())["data"]["versions"]
        self.assertEqual(len(hist), MAX_BACKDROP_HISTORY, "History must prune cleanly to max 8 versions")

        target_ver = hist[2]["version_id"]
        r_rev = await self.client.post(
            "/api/world/backdrop/revert",
            json={"target": "indoor", "version_id": target_ver},
        )
        self.assertEqual(r_rev.status, 200)
        self.assertTrue((await r_rev.json())["data"]["ok"])

        # 7. Merged Google-Earth 3D routes: /api/geo/wiki-summary, /api/geo/streetview, /api/geo/solar,
        #    /api/tiles/terrain/{z}/{x}/{y} alias, and tile-style modes (classic, night, sentinel2)
        async def fake_wiki(lat, lng, query="", radius_m=3000):
            return {"found": True, "lang": "zh", "title": "苏黎世湖", "extract": "阿尔卑斯山麓湖泊。", "license": "CC-BY-SA-4.0"}

        async def fake_sv(lat, lng, radius_m=400):
            return {"found": True, "provider": "panoramax", "is_360": True, "best": {"id": "p360"}, "items": []}

        async def fake_tile(source, z, x, y):
            self.assertEqual(source, "aws_terrarium")
            return (_make_png((128, 0, 0), size=(4, 4)), "image/png")

        with (
            patch.object(self.svc.geo_gateway, "fetch_wiki_knowledge_card", side_effect=fake_wiki),
            patch.object(self.svc.geo_gateway, "fetch_streetview_nearby", side_effect=fake_sv),
            patch.object(self.svc.geo_gateway, "fetch_tile", side_effect=fake_tile),
        ):
            rw = await self.client.get("/api/geo/wiki-summary?lat=47.37&lng=8.54&q=苏黎世湖")
            self.assertEqual(rw.status, 200)
            self.assertEqual((await rw.json())["data"]["title"], "苏黎世湖")

            rs = await self.client.get("/api/geo/streetview?lat=47.37&lng=8.54")
            self.assertEqual(rs.status, 200)
            self.assertTrue((await rs.json())["data"]["is_360"])

            rsol = await self.client.get("/api/geo/solar?lat=47.37&lng=8.54")
            self.assertEqual(rsol.status, 200)
            self.assertIn("elevation_deg", (await rsol.json())["data"])

            rter = await self.client.get("/api/tiles/terrain/6/33/22")
            self.assertEqual(rter.status, 200)
            self.assertEqual(rter.content_type, "image/png")

        for mode in ("classic", "night", "sentinel2", "satellite"):
            rm = await self.client.get(f"/api/tile-style/muji_paper?mode={mode}")
            self.assertEqual(rm.status, 200, f"tile-style mode={mode} failed")
            st = await rm.json()
            self.assertEqual(st["metadata"]["mc_style_mode"], mode)

        # Reverse-proxy HTTPS/Host/Prefix forwarding prevents mixed-content http:// tile URLs
        rfwd = await self.client.get(
            "/api/tile-style/muji_paper?mode=satellite",
            headers={
                "X-Forwarded-Proto": "https, http",
                "X-Forwarded-Host": "map.example.com, internal:8080",
                "X-Forwarded-Prefix": "/companion-map/",
            },
        )
        self.assertEqual(rfwd.status, 200)
        st_fwd = await rfwd.json()
        tile_url = st_fwd["sources"]["companion-basemap"]["tiles"][0]
        self.assertTrue(
            tile_url.startswith("https://map.example.com/companion-map/api/tiles/"),
            f"Unexpected forwarded tile URL: {tile_url}",
        )

        # Malformed X-Forwarded-Host / X-Forwarded-Prefix MUST be rejected safely
        rbad = await self.client.get(
            "/api/tile-style/muji_paper?mode=satellite",
            headers={
                "X-Forwarded-Proto": "javascript",
                "X-Forwarded-Host": "evil.com/path@inject",
                "X-Forwarded-Prefix": "https://evil.com/x",
            },
        )
        self.assertEqual(rbad.status, 200)
        st_bad = await rbad.json()
        bad_tile_url = st_bad["sources"]["companion-basemap"]["tiles"][0]
        self.assertNotIn("evil.com", bad_tile_url)
        self.assertTrue(bad_tile_url.startswith("http://"))


class TestNaiBridgeAndAstrBotLlmTools(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def test_nai_bridge_receives_ref_paths_and_strict_no_fallback_refs(self) -> None:
        captured: list[dict[str, Any]] = []

        class _MockNaiExtApi:
            async def generate_for_companion(self, caller: Any, req: dict[str, Any]) -> bytes:
                # Verify temp files exist while inside call
                paths = req.get("reference_image_paths") or []
                for p in paths:
                    assert Path(p).is_file(), f"Missing NAI temp ref file {p}"
                captured.append(dict(req))
                return _make_png((80, 140, 220), size=(64, 64))

        fake_ctx = types.SimpleNamespace(
            get_registered_star=lambda name: (
                types.SimpleNamespace(
                    activated=True,
                    star_cls=types.SimpleNamespace(extension_api=_MockNaiExtApi()),
                )
                if name == "astrbot_plugin_nai_image"
                else None
            )
        )
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_path / "nai_data",
            config={},
            offline_weather_only=True,
        )
        try:
            sab = SceneArtBridge(svc, astrbot_context=fake_ctx)
            res = await sab.generate_illustrated_floorplan(
                style_hint="水彩平面",
                reference_images=[_data_url(_make_png((200, 100, 50), size=(32, 32)))],
                structure_ref_data_url=_data_url(_make_png((250, 250, 250), size=(64, 64))),
                strength=0.60,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(len(captured), 1)
            req = captured[0]
            self.assertEqual(req["workflow_kind"], "edit")
            self.assertFalse(req["allow_fallback_references"])
            self.assertEqual(len(req["reference_image_paths"]), 2)
            self.assertAlmostEqual(req["strength"], 0.60, places=2)
        finally:
            svc.close()

    async def test_all_four_astrbot_llm_tools_and_dashboard_routes(self) -> None:
        registered_routes: list[tuple[str, list[str]]] = []

        class _FakeCtx:
            def register_web_api(self, route: str, handler: Any, methods: list[str], desc: str) -> None:
                registered_routes.append((route, methods))

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=self.tmp_path / "plug"):
            plugin = plugin_main.MapCompanionPlugin(
                context=_FakeCtx(),
                config={
                    "enabled": True,
                    "enable_standalone_server": False,
                    "enable_companion_bridge": False,
                    "disabled_llm_tools": [],
                },
            )
        try:
            route_paths = {r for r, _ in registered_routes}
            for expected in (
                f"/{plugin_main.PLUGIN_NAME}/page/world/templates",
                f"/{plugin_main.PLUGIN_NAME}/page/world/apply-template",
                f"/{plugin_main.PLUGIN_NAME}/page/world/generate-from-persona",
                f"/{plugin_main.PLUGIN_NAME}/page/world/export",
                f"/{plugin_main.PLUGIN_NAME}/page/world/import",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/generate",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/edit",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/upload",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/mode",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/history",
                f"/{plugin_main.PLUGIN_NAME}/page/world/backdrop/revert",
                f"/{plugin_main.PLUGIN_NAME}/page/world/anchors/update",
                f"/{plugin_main.PLUGIN_NAME}/page/scene/sync-chat",
                f"/{plugin_main.PLUGIN_NAME}/page/geo/search",
                f"/{plugin_main.PLUGIN_NAME}/page/geo/wiki-summary",
                f"/{plugin_main.PLUGIN_NAME}/page/geo/streetview",
                f"/{plugin_main.PLUGIN_NAME}/page/geo/solar",
            ):
                self.assertIn(expected, route_paths, f"Missing Dashboard route {expected}")

            dummy_ev = types.SimpleNamespace(message_str="", is_private_chat=lambda: True, is_admin=lambda: True)

            # Tool 1: map_apply_world_template
            out1 = await plugin.map_apply_world_template(dummy_ev, "fantasy_tower")
            self.assertIn("星象塔楼", out1)

            # Tool 2: map_design_floorplan
            rooms_spec = json.dumps(
                [
                    {"name": "榻榻米客厅", "kind": "living", "icon": "🍵", "furniture": [{"type": "tea_table"}, {"type": "rug"}]},
                    {"name": "影音放映室", "kind": "atelier", "icon": "🎬", "furniture": [{"type": "sofa"}, {"type": "lamp"}]},
                    {"name": "静谧卧房", "kind": "bedroom", "icon": "🛏️", "furniture": [{"type": "bed"}]},
                    {"name": "竹影庭院", "kind": "courtyard", "icon": "🎋", "furniture": [{"type": "plant"}]},
                ],
                ensure_ascii=False,
            )
            out2 = await plugin.map_design_floorplan(
                dummy_ev, space_name="京都榻榻米一户建", rooms_json=rooms_spec, description="带竹影庭院与影音室"
            )
            self.assertIn("京都榻榻米一户建", out2)
            self.assertIn("4", out2)

            # Tool 3: map_add_landmark
            out3 = await plugin.map_add_landmark(
                dummy_ev,
                name="哲学之道旧书店",
                city="京都",
                lat=35.0262,
                lng=135.7955,
                category="bookstore",
                description="樱花树荫下的安静木屋书店",
            )
            self.assertIn("哲学之道旧书店", out3)

            # Tool 4: map_generate_illustrated_map (with mocked host image generator)
            fake_img_host = types.SimpleNamespace(
                generate_world_scene_image=lambda **kw: _make_png((90, 180, 150), size=(64, 64))
            )
            plugin.scene_art_bridge._host_api_fn = lambda: fake_img_host
            out4 = await plugin.map_generate_illustrated_map(dummy_ev, target="indoor", style_hint="温暖水彩")
            self.assertIn("底图", out4)
        finally:
            await plugin.terminate()

    async def test_role_timezone_mode_follow_user_vs_role_city_and_companion_sync(self) -> None:
        from bridges.companion_bridge import CompanionBridge
        from core.world_models import PlaceNode

        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_path / "tz_mode_data",
            config={"user_home_city": "上海", "user_home_timezone": "Asia/Shanghai"},
            offline_weather_only=True,
        )
        try:
            # Add an overseas place (Zurich, Europe/Zurich) to test cross-timezone behavior
            _, world, _, _ = svc.resolve_active_context()
            zurich = PlaceNode(
                place_id="zurich_lakeside",
                world_id=world.world_id,
                name="苏黎世湖畔长廊",
                city="苏黎世",
                region_name="瑞士",
                kind="park",
                indoor_or_outdoor="outdoor",
                lat=47.3667,
                lng=8.5450,
                timezone="Europe/Zurich",
            )
            svc.storage.upsert_place(zurich)
            _, _, presence, _ = svc.resolve_active_context()
            from dataclasses import replace as _dc_replace

            svc.storage.upsert_presence(_dc_replace(presence, current_place_id=zurich.place_id))

            # 1. Default mode = follow_user (同频陪伴): keeps city/scenery, unifies clock to user's timezone
            boot_follow = await svc.get_bootstrap(scope="private")
            self.assertEqual(boot_follow["config"]["role_timezone_mode"], "follow_user")
            snap_follow = boot_follow["scene_snapshot"]
            self.assertEqual(snap_follow["city"], "苏黎世")
            self.assertEqual(snap_follow["timezone"], "Asia/Shanghai")
            self.assertEqual(snap_follow["distance_arc"]["timezone_mode"], "follow_user")
            self.assertEqual(snap_follow["distance_arc"]["timezone_diff_hours"], 0)
            self.assertIn("同频陪伴", snap_follow["distance_arc"]["compact_label"])
            self.assertNotIn("时差", snap_follow["distance_arc"]["compact_label"])

            # 2. Switch to role_city via settings: shows city's real timezone & 时差 Xh
            await svc.update_settings({"role_timezone_mode": "role_city"})
            boot_city = await svc.get_bootstrap(scope="private")
            self.assertEqual(boot_city["config"]["role_timezone_mode"], "role_city")
            snap_city = boot_city["scene_snapshot"]
            self.assertEqual(snap_city["city"], "苏黎世")
            self.assertEqual(snap_city["timezone"], "Europe/Zurich")
            self.assertEqual(snap_city["distance_arc"]["timezone_mode"], "role_city")
            self.assertNotEqual(snap_city["distance_arc"]["timezone_diff_hours"], 0)
            self.assertIn("时差", snap_city["distance_arc"]["compact_label"])
            self.assertNotIn("同频陪伴", snap_city["distance_arc"]["compact_label"])

            # 3. Companion host profile timezone_mode auto-sync overrides cleanly when connected
            bridge = CompanionBridge(svc)

            class _TzHostApi:
                def register_world_provider(self, pid, **kw):
                    return f"reg:{pid}"

                def get_role_profile(self):
                    return {
                        "name": "云端伙伴",
                        "timezone_mode": "follow_user",
                        "effective_role_timezone": "Asia/Shanghai",
                    }

            self.assertTrue(bridge.try_register(host_api=_TzHostApi()))
            svc.attach_hooks(role_profile_fn=bridge.get_connected_role_profile)
            loc = bridge.get_live_location({"scope_kind": "private"})
            self.assertIsNotNone(loc)
            self.assertEqual(loc["timezone_mode"], "follow_user")
            self.assertEqual(loc["timezone"], "Asia/Shanghai")
            self.assertEqual(loc["timezone_diff_hours"], 0)
        finally:
            svc.close()


if __name__ == "__main__":
    unittest.main()
