"""v2.4.3 «此刻场景 · 定制重绘与编图微调» comprehensive unit & integration tests.

Covers:
1. Version 2.4.3 metadata (`metadata.yaml`, `main.py`, `RELEASE_NOTES.md`) & Dashboard route parity.
2. `custom_note` 500-char support, high semantic priority in `_compose_scene_prompt`,
   and clean conflict override of default weather / lighting / framing phrases.
3. `mode="edit"` supported flow (`reference_image_bytes` + `operation="edit"`),
   capabilities reporting in `/api/bootstrap` & `/api/scene`, and graceful Chinese errors
   when base artwork is missing, backend doesn't support edit, instruction is empty, or mode is invalid.
4. `save_to_companion_album=True` unique revision key (`{cache_key}:rev:{sha[:10]}`) +
   `allow_replace_cache_key=True` ensuring repeated custom/edit regenerations at the same
   place are NEVER silently skipped as duplicates, with searchable source labels & notes;
   plus `save_to_companion_album=False` skipping external album registration cleanly.
5. `POST /api/scene/preview-prompt` & `prompt_override` direct pass-through.
6. `refine_prompt_with_llm` visual cue elevation, meta-instruction sanitization,
   explicit opt-out, and silent graceful fallback when LLM is unavailable / refuses / errors.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from bridges.scene_art_bridge import (  # noqa: E402
    MAX_CUSTOM_NOTE_CHARS,
    SceneArtBridge,
    _sanitize_llm_visual_cues,
)
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
import main as plugin_main  # noqa: E402


def _make_png(color: tuple[int, int, int] = (120, 160, 210), size: tuple[int, int] = (384, 256)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeEditCapableCompanionHost:
    """Mock private_companion host supporting BOTH album registration & edit hooks."""

    def __init__(self, *, user_id: str = "owner_demo", support_edit: bool = True) -> None:
        self.user_id = user_id
        self.album_calls: list[dict[str, Any]] = []
        self.image_calls: list[dict[str, Any]] = []
        self._support_edit = support_edit
        if not support_edit:
            # Expose only qzone_life_images.generate (text2img only — NO edit support)
            async def _life_gen(ctx: Any, prompt: str, **kw: Any) -> bytes:
                self.image_calls.append({"via": "qzone_life_images", "prompt": prompt, **kw})
                return _make_png((88, 130, 170))

            self.controller = types.SimpleNamespace(
                session=types.SimpleNamespace(
                    profile=types.SimpleNamespace(target=types.SimpleNamespace(platform="webchat")),
                    application=types.SimpleNamespace(
                        qzone_life_images=types.SimpleNamespace(generate=_life_gen)
                    ),
                ),
                native_extensions=None,
            )
        else:
            self.edit_world_image = self._edit_world_image
            self.generate_world_scene_image = self._generate_world_scene_image

    async def _edit_world_image(
        self,
        *,
        prompt: str,
        role_id: str = "",
        operation: str = "edit",
        base_image: bytes | None = None,
        reference_image_bytes: bytes | None = None,
        aspect_ratio: str = "16:9",
    ) -> bytes:
        self.image_calls.append(
            {
                "via": "edit_world_image",
                "prompt": prompt,
                "role_id": role_id,
                "operation": operation,
                "base_image": base_image,
                "reference_image_bytes": reference_image_bytes,
                "aspect_ratio": aspect_ratio,
            }
        )
        return _make_png((200 + len(self.image_calls) * 7 % 50, 140, 110))

    async def _generate_world_scene_image(
        self,
        *,
        prompt: str,
        role_id: str = "",
        operation: str = "generate",
        base_image: bytes | None = None,
        reference_image_bytes: bytes | None = None,
        aspect_ratio: str = "16:9",
    ) -> bytes:
        self.image_calls.append(
            {
                "via": "generate_world_scene_image",
                "prompt": prompt,
                "role_id": role_id,
                "operation": operation,
                "base_image": base_image,
                "reference_image_bytes": reference_image_bytes,
                "aspect_ratio": aspect_ratio,
            }
        )
        return _make_png((60 + len(self.image_calls) * 23 % 180, 150, 190))

    def register_world_provider(self, provider_id: str, **kwargs: Any) -> str:
        return f"reg_{provider_id}"

    def unregister_world_provider(self, reg_id: str) -> bool:
        return True

    def get_companion_snapshot(self, user_id: str = "") -> dict[str, Any]:
        return {"user_id": self.user_id}

    async def record_external_album_image(
        self,
        *,
        plugin: object,
        content: bytes | None = None,
        image_path: str | None = None,
        cache_key: str = "",
        user_id: str = "",
        role_id: str = "",
        created_at: str | None = None,
        tool_name: str = "map_companion.scene_artwork",
        prompt: str = "",
        caption: str = "",
        source_label: str = "",
        model: str = "",
        size: str = "",
        source_plugin: str = "",
    ) -> dict[str, Any]:
        rec = {
            "plugin": plugin,
            "content": content,
            "image_path": image_path,
            "cache_key": cache_key,
            "user_id": user_id,
            "role_id": role_id,
            "created_at": created_at,
            "tool_name": tool_name,
            "prompt": prompt,
            "caption": caption,
            "source_label": source_label,
            "model": model,
            "size": size,
            "source_plugin": source_plugin,
        }
        self.album_calls.append(rec)
        return {"ok": True, "recorded": True, "image_id": f"ext-img:{len(self.album_calls):04d}"}


class TestV243CustomSceneRegen(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.service = MapCompanionService(
            data_dir=self.data_dir,
            plugin_root=ROOT,
            offline_weather_only=True,
            config={
                "enabled": True,
                "default_preset": "modern_apartment",
                "default_role_id": "companion",
                "default_role_name": "你的伙伴",
            },
        )
        self.fake_plugin = types.SimpleNamespace(name="astrbot_plugin_map_companion")
        self.companion_bridge = CompanionBridge(self.service, plugin=self.fake_plugin)
        self.art_bridge = SceneArtBridge(
            self.service,
            host_api_fn=lambda: self.companion_bridge._host_api,
            companion_bridge=self.companion_bridge,
            plugin=self.fake_plugin,
        )
        self.service.attach_hooks(
            scene_art_info_fn=self.art_bridge.get_scene_art_info,
            scene_art_capabilities_fn=self.art_bridge.get_scene_art_capabilities,
            scene_auto_art_trigger_fn=self.art_bridge.maybe_auto_generate_scene_art,
            art_jobs_fn=self.art_bridge.list_art_jobs,
            companion_snapshot_fn=self.companion_bridge.get_companion_snapshot,
        )

    async def asyncTearDown(self) -> None:
        await self.art_bridge.shutdown_art_jobs()
        self.service.close()
        self._tmp.cleanup()

    async def _wait_for_job(self, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            job = self.art_bridge.get_art_job(job_id)
            if job and job.get("status") in ("completed", "failed"):
                return job
            await asyncio.sleep(0.02)
        self.fail(f"Art job {job_id} did not finish within {timeout}s")

    # ------------------------------------------------- 1. Version & Metadata
    async def test_version_243_metadata_and_release_notes(self) -> None:
        p_ver = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?", str(plugin_main.PLUGIN_VERSION))
        self.assertIsNotNone(p_ver)
        self.assertGreaterEqual(tuple(int(g) for g in p_ver.groups()), (1, 0, 0))
        meta_text = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        m_ver = re.search(r'^version:\s*"?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?"?\s*$', meta_text, re.M)
        self.assertIsNotNone(m_ver)
        self.assertGreaterEqual(tuple(int(g) for g in m_ver.groups()), (1, 0, 0))
        rn_path = ROOT / "RELEASE_NOTES.md"
        self.assertTrue(rn_path.is_file())
        rn_text = rn_path.read_text(encoding="utf-8")
        self.assertIn(f"v{plugin_main.PLUGIN_VERSION}", rn_text)
        self.assertIn("定制重绘", rn_text)

    # ------------------------------------------------- 2. Prompt Priority & 500-char Limit
    async def test_custom_note_500_chars_high_priority_and_conflict_override(self) -> None:
        _, world, presence, place = self.service.resolve_active_context()
        snap = await self.service._build_snapshot_async(world=world, presence=presence, place=place)
        snap.weather = {"condition": "晴朗", "code": "clear", "temperature_c": 22}
        snap.solar_phase = "afternoon"

        # 500-char custom note with weather, lighting & framing directives
        prefix = "换成黄昏逆光、窗外飘细雪、近景特写突出眼神与钢琴琴键，"
        long_note = prefix + ("柔和暖金光线拂过原木书桌与杯中红茶，" * 30)
        self.assertGreater(len(long_note), 500)

        prompt = self.art_bridge._compose_scene_prompt(snap, custom_note=long_note)
        self.assertIn("PRIMARY SCENE DIRECTIVE:", prompt)
        # Appears BEFORE character & location (high semantic priority!)
        self.assertLess(prompt.index("PRIMARY SCENE DIRECTIVE:"), prompt.index("character:"))
        self.assertLess(prompt.index("PRIMARY SCENE DIRECTIVE:"), prompt.index("location:"))
        # Retains far more than old 160-char cap (full 500 chars included!)
        self.assertIn(long_note[:MAX_CUSTOM_NOTE_CHARS], prompt)
        self.assertNotIn(long_note[:510], prompt)
        # Overrides conflicting default weather, lighting & wide framing!
        self.assertNotIn("晴朗 22°C", prompt)
        self.assertNotIn("warm gentle afternoon light", prompt)
        self.assertNotIn("balanced wide framing", prompt)

        # When custom_note does NOT specify weather/lighting/framing, defaults remain intact!
        plain_prompt = self.art_bridge._compose_scene_prompt(snap, custom_note="桌上多放一束白色洋桔梗")
        self.assertIn("PRIMARY SCENE DIRECTIVE: 桌上多放一束白色洋桔梗", plain_prompt)
        self.assertIn("balanced wide framing", plain_prompt)
        self.assertIn("晴朗 22°C", plain_prompt)
        self.assertIn("warm gentle afternoon light", plain_prompt)

    # ------------------------------------------------- 3. Mode="edit" Supported & Graceful Unsupported
    async def test_edit_mode_supported_passes_reference_bytes_and_handles_missing_base(self) -> None:
        host = _FakeEditCapableCompanionHost(support_edit=True)
        self.companion_bridge.try_register(host_api=host)

        # Capabilities reflect edit support, but not ready until a base artwork exists
        boot = await self.service.get_bootstrap()
        self.assertTrue(boot["capabilities"]["scene_art_edit_supported"])
        self.assertFalse(boot["capabilities"]["scene_art_edit_ready"])
        self.assertIn("尚未生成场景底图", boot["capabilities"]["scene_art_edit_reason"])

        # Attempting edit BEFORE any base art exists fails cleanly (zero crash, zero backend calls)
        no_base = await self.art_bridge.generate_scene_art(mode="edit", custom_note="加上飘雪")
        self.assertFalse(no_base["ok"])
        self.assertEqual(no_base["code"], "edit_base_image_missing")
        self.assertEqual(len(host.image_calls), 0)

        # Invalid mode fails cleanly
        bad_mode = await self.art_bridge.generate_scene_art(mode="sculpt_3d")
        self.assertFalse(bad_mode["ok"])
        self.assertEqual(bad_mode["code"], "invalid_mode")

        # Generate initial base artwork first
        base_res = await self.art_bridge.generate_scene_art(force=True)
        self.assertTrue(base_res["ok"])
        base_key = base_res["scene_art"]["cache_key"]
        loaded_base = self.art_bridge.get_scene_art_bytes(base_key)
        assert loaded_base is not None
        expected_base_bytes = loaded_base[0]

        # Now capabilities report edit_ready=True on /api/scene!
        scene_data = await self.service.get_scene()
        self.assertTrue(scene_data["capabilities"]["scene_art_edit_supported"])
        self.assertTrue(scene_data["capabilities"]["scene_art_edit_ready"])

        # Edit with empty instruction fails cleanly
        empty_edit = await self.art_bridge.generate_scene_art(mode="edit", custom_note="   ")
        self.assertFalse(empty_edit["ok"])
        self.assertEqual(empty_edit["code"], "edit_instruction_required")

        # Real edit passes exact base artwork bytes + operation="edit" into _invoke_image_backend!
        edit_res = await self.art_bridge.generate_scene_art(
            mode="edit",
            custom_note="换成黄昏逆光并让窗外飘起细雪",
            refine_prompt_with_llm=False,
        )
        self.assertTrue(edit_res["ok"])
        self.assertEqual(edit_res["mode"], "edit")
        self.assertEqual(edit_res["trigger_source"], "manual_edit")
        self.assertEqual(edit_res["source_label"], "地图场景 · 微调重绘")
        self.assertEqual(len(host.image_calls), 2)
        edit_call = host.image_calls[1]
        self.assertEqual(edit_call["via"], "edit_world_image")
        self.assertEqual(edit_call["operation"], "edit")
        self.assertEqual(edit_call["reference_image_bytes"], expected_base_bytes)
        self.assertIn("PRIMARY VISUAL ADJUSTMENTS:", edit_call["prompt"])
        self.assertIn("换成黄昏逆光并让窗外飘起细雪", edit_call["prompt"])

    async def test_edit_mode_gracefully_rejected_when_backend_only_supports_generate(self) -> None:
        host = _FakeEditCapableCompanionHost(support_edit=False)
        self.companion_bridge.try_register(host_api=host)

        # Generate initial artwork via qzone_life_images (generate-only)
        gen_res = await self.art_bridge.generate_scene_art(force=True)
        self.assertTrue(gen_res["ok"])
        self.assertEqual(len(host.image_calls), 1)

        # Capabilities accurately say edit_supported=False with clear Chinese reason
        scene_data = await self.service.get_scene()
        self.assertTrue(scene_data["capabilities"]["scene_art_available"])
        self.assertFalse(scene_data["capabilities"]["scene_art_edit_supported"])
        self.assertIn("仅支持文生图", scene_data["capabilities"]["scene_art_edit_reason"])

        # Requesting edit mode returns clean Chinese error and NEVER calls backend!
        edit_res = await self.art_bridge.generate_scene_art(mode="edit", custom_note="窗外飘雪")
        self.assertFalse(edit_res["ok"])
        self.assertEqual(edit_res["code"], "edit_mode_unsupported")
        self.assertIn("仅支持文生图", edit_res["message"])
        self.assertEqual(len(host.image_calls), 1)

    # ------------------------------------------------- 4. Companion Album Dedup Fix & Toggle
    async def test_repeated_custom_and_edit_regens_never_skipped_and_opt_out_skips_album(self) -> None:
        host = _FakeEditCapableCompanionHost(support_edit=True)
        self.companion_bridge.try_register(host_api=host)

        img_a = _make_png((210, 110, 90))
        img_b = _make_png((95, 165, 220))
        img_c = _make_png((130, 195, 120))
        img_d = _make_png((175, 125, 210))
        queue = [img_a, img_b, img_c, img_d]

        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            return queue.pop(0), "NAI 绘图插件"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            # 1st custom regen (note: force=False, custom_note set -> still regenerates & records!)
            r1 = await self.art_bridge.generate_scene_art(
                force=False,
                custom_note="黄昏逆光、落地窗前弹钢琴",
                caption="黄昏听琴",
                save_to_companion_album=True,
                refine_prompt_with_llm=False,
            )
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["companion_album"]["recorded"])
            base_ck = r1["scene_art"]["cache_key"]
            sha_a = hashlib.sha256(img_a).hexdigest()[:10]
            self.assertEqual(r1["companion_album"]["cache_key"], f"{base_ck}:rev:{sha_a}")

            # 2nd custom regen at the EXACT SAME place -> MUST NOT be skipped as duplicate_cache_key!
            r2 = await self.art_bridge.generate_scene_art(
                force=False,
                custom_note="窗外飘细雪、暖黄室内光",
                caption="雪夜暖灯",
                save_to_companion_album=True,
                refine_prompt_with_llm=False,
            )
            self.assertTrue(r2["ok"])
            self.assertTrue(r2["companion_album"]["recorded"])
            sha_b = hashlib.sha256(img_b).hexdigest()[:10]
            self.assertEqual(r2["companion_album"]["cache_key"], f"{base_ck}:rev:{sha_b}")
            self.assertNotEqual(r1["companion_album"]["cache_key"], r2["companion_album"]["cache_key"])

            # 3rd edit regen at the EXACT SAME place -> MUST ALSO record with 微调重绘 label!
            r3 = await self.art_bridge.generate_scene_art(
                mode="edit",
                custom_note="镜头拉远一点露出整架钢琴",
                save_to_companion_album=True,
                refine_prompt_with_llm=False,
            )
            self.assertTrue(r3["ok"])
            self.assertTrue(r3["companion_album"]["recorded"])
            self.assertEqual(len(host.album_calls), 3)

            # Verify searchable metadata in recorded prompts & source labels
            self.assertEqual(host.album_calls[0]["source_label"], "地图场景 · 定制重绘")
            self.assertIn("地图场景 · 定制重绘", host.album_calls[0]["prompt"])
            self.assertIn("黄昏逆光、落地窗前弹钢琴", host.album_calls[0]["prompt"])
            self.assertIn("黄昏听琴", host.album_calls[0]["prompt"])

            self.assertEqual(host.album_calls[2]["source_label"], "地图场景 · 微调重绘")
            self.assertIn("地图场景 · 微调重绘", host.album_calls[2]["prompt"])
            self.assertIn("镜头拉远一点露出整架钢琴", host.album_calls[2]["prompt"])

            # 4th regen with save_to_companion_album=False -> generates preview & local album, SKIPS companion album!
            r4 = await self.art_bridge.generate_scene_art(
                force=True,
                custom_note="极简留白构图",
                save_to_companion_album=False,
                refine_prompt_with_llm=False,
            )
            self.assertTrue(r4["ok"])
            self.assertTrue(r4["scene_art"]["has_art"])
            self.assertFalse(r4["save_to_companion_album"])
            self.assertFalse(r4["companion_album"]["recorded"])
            self.assertEqual(r4["companion_album"]["reason"], "user_opted_out")
            self.assertIn("未收录", r4["message"])
            self.assertEqual(len(host.album_calls), 3)

    # ------------------------------------------------- 5. LLM Prompt Refinement & Offline Fallback
    async def test_llm_prompt_refinement_sanitization_and_graceful_fallback(self) -> None:
        self.assertEqual(_sanitize_llm_visual_cues("```text\nPrompt: golden hour backlighting, gentle snowfall\n```"), "golden hour backlighting, gentle snowfall")
        self.assertEqual(_sanitize_llm_visual_cues("I cannot assist with that request."), "")

        llm_calls: list[tuple[str, str]] = []

        async def _fake_llm(sys_p: str, usr_p: str) -> str:
            llm_calls.append((sys_p, usr_p))
            return "Prompt: cinematic golden-hour backlighting, delicate snow falling outside wide window, distant shot showing full upright piano"

        self.art_bridge._llm_callable = _fake_llm
        caps = self.art_bridge.get_scene_art_capabilities()
        self.assertTrue(caps["scene_art_llm_refine_available"])

        captured_prompts: list[str] = []

        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            captured_prompts.append(prompt)
            return _make_png((150, 140, 200)), "mock_backend"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            # Default None + Chinese custom_note + available LLM -> auto-refines cleanly!
            res = await self.art_bridge.generate_scene_art(
                force=True,
                custom_note="换成黄昏逆光、窗外飘细雪、拉远露出整架钢琴",
                save_to_companion_album=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["llm_refined"])
            self.assertEqual(len(llm_calls), 1)
            self.assertIn("cinematic golden-hour backlighting", captured_prompts[-1])
            self.assertNotIn("Prompt:", captured_prompts[-1])
            self.assertEqual(res["custom_note"], "换成黄昏逆光、窗外飘细雪、拉远露出整架钢琴")

            # Explicit refine_prompt_with_llm=False skips LLM
            res_off = await self.art_bridge.generate_scene_art(
                force=True,
                custom_note="窗外小雨",
                refine_prompt_with_llm=False,
                save_to_companion_album=False,
            )
            self.assertTrue(res_off["ok"])
            self.assertFalse(res_off["llm_refined"])
            self.assertEqual(len(llm_calls), 1)
            self.assertIn("窗外小雨", captured_prompts[-1])

            # Failing / offline LLM on CJK input surfaces explicit llm_refine_status="failed" warning
            # instead of silently passing raw CJK or silently reusing old cached art! (v2.5.0 Item #11)
            async def _failing_llm(sys_p: str, usr_p: str) -> str:
                raise RuntimeError("LLM network offline")

            self.art_bridge._llm_callable = _failing_llm
            prev_prompt_count = len(captured_prompts)
            res_fb = await self.art_bridge.generate_scene_art(
                force=True,
                custom_note="暖黄台灯与安静雨夜",
                refine_prompt_with_llm=True,
                save_to_companion_album=False,
            )
            self.assertFalse(res_fb["ok"])
            self.assertFalse(res_fb["llm_refined"])
            self.assertEqual(res_fb["llm_refine_status"], "failed")
            self.assertEqual(res_fb["code"], "llm_refine_failed")
            self.assertIn("润色模型", res_fb["llm_refine_warning"])
            self.assertEqual(len(captured_prompts), prev_prompt_count)

    # ------------------------------------------------- 6. HTTP Preview-Prompt, Override & Full API Roundtrip
    async def test_http_preview_prompt_prompt_override_and_custom_generate_roundtrip(self) -> None:
        host = _FakeEditCapableCompanionHost(support_edit=True)
        self.companion_bridge.try_register(host_api=host)

        web = MapWebServer(
            self.service,
            host="127.0.0.1",
            port=18943,
            scene_art_bridge=self.art_bridge,
        )
        port = await web.start()
        base = f"http://127.0.0.1:{port}"
        try:
            async with aiohttp.ClientSession() as client:
                # 1. /api/bootstrap & /api/scene expose capabilities
                async with client.get(f"{base}/api/bootstrap?scope=private") as r:
                    self.assertEqual(r.status, 200)
                    bdoc = (await r.json())["data"]
                    self.assertIn("capabilities", bdoc)
                    self.assertTrue(bdoc["capabilities"]["scene_art_edit_supported"])
                    self.assertEqual(bdoc["capabilities"]["custom_note_max_length"], 500)

                # 2. POST /api/scene/preview-prompt returns composed prompt
                async with client.post(
                    f"{base}/api/scene/preview-prompt",
                    json={
                        "custom_note": "换成黄昏逆光、拉远景别",
                        "mode": "generate",
                        "refine_prompt_with_llm": False,
                    },
                ) as r:
                    self.assertEqual(r.status, 200)
                    pdoc = (await r.json())["data"]
                    self.assertTrue(pdoc["ok"])
                    self.assertIn("PRIMARY SCENE DIRECTIVE: 换成黄昏逆光、拉远景别", pdoc["prompt"])
                    self.assertTrue(pdoc["edit_supported"])

                # 3. POST /api/scene/generate-art with prompt_override uses EXACT hand-edited prompt!
                hand_prompt = "masterpiece, hand-crafted sunset balcony view with soft snow and grand piano"
                async with client.post(
                    f"{base}/api/scene/generate-art",
                    json={
                        "force": True,
                        "mode": "generate",
                        "aspect_ratio": "3:2",
                        "custom_note": "阳台黄昏",
                        "caption": "手改提示词版本",
                        "prompt_override": hand_prompt,
                        "save_to_companion_album": True,
                        "async_mode": True,
                    },
                ) as r:
                    self.assertEqual(r.status, 200)
                    gres = (await r.json())["data"]
                    self.assertTrue(gres["accepted"])
                    job_id = gres["job_id"]

                done_job = await self._wait_for_job(job_id)
                self.assertEqual(done_job["status"], "completed")
                self.assertEqual(host.image_calls[0]["prompt"], hand_prompt)
                self.assertEqual(host.image_calls[0]["aspect_ratio"], "3:2")
                self.assertEqual(len(host.album_calls), 1)
                self.assertIn("手改提示词版本", host.album_calls[0]["prompt"])

                # 4. POST /api/scene/generate-art in mode="edit" via HTTP updates artwork using previous image!
                async with client.post(
                    f"{base}/api/scene/generate-art",
                    json={
                        "mode": "edit",
                        "custom_note": "加上暖黄落地灯光晕",
                        "save_to_companion_album": True,
                        "refine_prompt_with_llm": False,
                        "async_mode": False,
                    },
                ) as r:
                    self.assertEqual(r.status, 200)
                    eres = (await r.json())["data"]
                    self.assertTrue(eres["ok"])
                    self.assertEqual(eres["mode"], "edit")
                    self.assertTrue(eres["companion_album"]["recorded"])
                    self.assertEqual(len(host.album_calls), 2)
                    self.assertEqual(host.image_calls[1]["operation"], "edit")
                    self.assertIsNotNone(host.image_calls[1]["reference_image_bytes"])
        finally:
            await web.stop()


if __name__ == "__main__":
    unittest.main()
