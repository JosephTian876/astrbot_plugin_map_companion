"""v2.5.0 Full-Stack Upgrade Verification Suite (Items #5-Map, #11, #12, #13, #14-Map, #15, #16, #18-Map, #19).

Covers:
1. Item #11: Immutable `art_{uuid12}` per-generation files across 6 consecutive regens (zero overwrite),
   unique `/api/album` & Dashboard `data_url` hydration, 3 `prompt_mode`s (`blend_scene`, `custom_priority`,
   `raw_nai_tags`), concise English appearance extraction, `negative_prompt` (UC) + `prompt_format="nai"` +
   `nai_model_override` + `preserve_source_style=False`, explicit LLM refusal/failure surfacing on CJK input
   (never silently sending raw CJK or reusing stale cache), and NAI `curated_nsfw_warning` surfacing.
2. Item #12 & #18-Map: Secret-free `GET /api/providers`, 5 persisted per-task model settings,
   4-tier scene prompt LLM precedence (`per-request` > `map saved` > `companion task_model_route` > `default`),
   and `llm_provider_world_gen` / `vision_provider_map_analyze` provider selection.
3. Item #5-Map: Optional fast Laya/JEV `visual_shift_worthy` pre-gate (skip / allow / silent unavailable fallback).
4. Item #13 & #19: Chinese `skills/world-architect/SKILL.md`, `welcome_needed` first-run lifecycle, 7 templates copy.
5. Item #14-Map: 24h soft-stale GPS retention (`stale_recent` vs `revoked`) & `distance_arc` metadata.
6. Item #15: Canonical `role_id` aliasing (`companion` <-> `role-<hash>`) sharing ONE `presence_state` row,
   `observe` status reset, `co_present_joined` journey log, and companion presence callback.
7. Item #16: Clickable memory capsule full metadata preservation, local capsule deletion, and ZERO unawaited
   coroutine `RuntimeWarning` when `memory_companion.query_geo_memories` is async.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.memory_bridge import MemoryBridge
from bridges.scene_art_bridge import SceneArtBridge
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService


def _make_png_bytes(idx: int) -> bytes:
    """Create distinct valid PNG byte sequences (unique per generation)."""
    buf = io.BytesIO()
    color = ((idx * 37) % 250, (idx * 71 + 40) % 250, (idx * 113 + 80) % 250)
    Image.new("RGB", (128, 96), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeNaiPlugin:
    """Captures exact request passed to `generate_for_companion`."""

    def __init__(self, *, model_name: str = "nai-diffusion-4-5-full") -> None:
        self.config = {"model": model_name, "api_key": "SUPER_SECRET_NAI_KEY_999"}
        self.calls: list[dict] = []
        self._counter = 0

    async def generate_for_companion(self, owner: object, req: dict, **kwargs):
        self._counter += 1
        rec = {"owner": owner, "req": dict(req), "kwargs": dict(kwargs)}
        self.calls.append(rec)
        out_dir = Path(tempfile.gettempdir()) / "mc_v250_fake_nai"
        out_dir.mkdir(parents=True, exist_ok=True)
        img_path = out_dir / f"gen_{self._counter}_{id(self)}.png"
        img_path.write_bytes(_make_png_bytes(self._counter))
        effective_model = str(req.get("model") or self.config.get("model") or "")
        prompt_text = str(req.get("prompt_text") or "").lower()
        res = {
            "ok": True,
            "path": str(img_path),
            "model": effective_model,
            "provider": "nai_image",
        }
        if "curated" in effective_model.lower() and any(
            tok in prompt_text for tok in ("nsfw", "explicit", "nude", "rating:explicit")
        ):
            res["curated_nsfw_warning"] = {
                "active": True,
                "model": effective_model,
                "recommended_model": "nai-diffusion-5-full",
                "message": "Curated model suppresses explicit tags.",
            }
        return res


class FakeProvider:
    def __init__(self, pid: str, model: str, reply: str = "", *, fail: Exception | None = None) -> None:
        self._pid = pid
        self._model = model
        self._reply = reply
        self._fail = fail
        self.api_key = "sk-TOP-SECRET-DO-NOT-EXPOSE"
        self.calls: list[dict] = []

    def meta(self):
        return SimpleNamespace(id=self._pid, model=self._model, provider_type="openai_chat_completion")

    async def text_chat(self, prompt: str, **kwargs):
        self.calls.append({"prompt": prompt, "kwargs": dict(kwargs)})
        if self._fail is not None:
            raise self._fail
        return SimpleNamespace(completion_text=self._reply)


class FakeDecision:
    def __init__(self, *, value: bool = True, fail: bool = False) -> None:
        self.value = value
        self.fail = fail
        self.calls: list[dict] = []

    async def ask(self, questions, *, state=None, **kwargs):
        self.calls.append({"questions": questions, "state": state})
        if self.fail:
            raise RuntimeError("decision engine offline")
        return {
            k: SimpleNamespace(value=self.value, probability=0.92 if self.value else 0.12, confidence=0.88)
            for k in questions
        }


class FakeAstrBotContext:
    def __init__(self, providers: list[FakeProvider], *, default_id: str | None = None, decision=None) -> None:
        self._providers = {p._pid: p for p in providers}
        self._default_id = default_id or (providers[0]._pid if providers else None)
        self.decision = decision

    def get_all_providers(self):
        return list(self._providers.values())

    def get_provider_by_id(self, provider_id: str):
        return self._providers.get(provider_id)

    def get_using_provider(self, umo=None):
        return self._providers.get(self._default_id) if self._default_id else None


class FakeHostRegistry:
    def __init__(self, *, route_provider: str = "p_route") -> None:
        self.route_provider = route_provider
        self.presence_events: list[dict] = []

    def task_model_route(self, user_id: str, kind: str):
        if kind == "image.prompt_authoring" and self.route_provider:
            return {"provider": self.route_provider, "fallback": "p_default"}
        return {}

    def on_map_presence_changed(self, payload: dict):
        self.presence_events.append(dict(payload))
        return True


def _make_bridge(
    service: MapCompanionService,
    *,
    nai: FakeNaiPlugin | None = None,
    astrbot_context: Any = None,
    companion_bridge: Any = None,
) -> SceneArtBridge:
    bridge = SceneArtBridge(
        service,
        host_api_fn=lambda: None,
        astrbot_context=astrbot_context,
        companion_bridge=companion_bridge,
    )
    if nai is not None:
        bridge._discover_nai_api = lambda: nai  # type: ignore[method-assign]
    return bridge


class TestV250ArtModelsGpsCapsules(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.service = MapCompanionService(data_dir=self.data_dir, config={"default_role_name": "小晴"})

    def tearDown(self) -> None:
        self.service.storage.close()
        self._tmp.cleanup()

    # ------------------------------------------------------------------ Item #11
    async def test_immutable_art_files_across_six_regens_zero_overwrite(self) -> None:
        nai = FakeNaiPlugin()
        bridge = _make_bridge(self.service, nai=nai)
        _, world, presence, _ = self.service.resolve_active_context()

        art_keys: list[str] = []
        image_urls: list[str] = []
        stage_cache_keys: set[str] = set()
        for idx in range(6):
            res = await bridge.generate_scene_art(
                role_id=world.role_id,
                place_id=presence.current_place_id,
                force=True,
                custom_note=f"golden hour variation {idx}, clean framing",
                prompt_mode="blend_scene",
                refine_prompt_with_llm=False,
                caption=f"旅途留影 #{idx + 1}",
            )
            self.assertTrue(res["ok"], f"Regen #{idx} failed: {res}")
            ak = res["art_key"]
            scene_art = res.get("scene_art") or {}
            ck = str(scene_art.get("cache_key") or "")
            stage_url = str(scene_art.get("image_url") or "")
            self.assertTrue(ak.startswith("art_"), f"Expected immutable art_ key, got {ak}")
            self.assertTrue(ck)
            self.assertIn(ck, stage_url)
            art_keys.append(ak)
            image_urls.append(f"./api/scene/art/{ak}")
            stage_cache_keys.add(ck)

        # All 6 regenerations share the same stage pointer cache_key, yet produce 6 UNIQUE immutable files!
        self.assertEqual(len(stage_cache_keys), 1)
        self.assertEqual(len(set(art_keys)), 6)
        self.assertEqual(len(set(image_urls)), 6)

        # Verify all 6 immutable files exist on disk AND have distinct bytes (zero overwrite!)
        byte_blobs = set()
        for ak in art_keys:
            got = bridge.get_scene_art_bytes(ak)
            self.assertIsNotNone(got, f"Missing immutable art file for {ak}")
            assert got is not None
            byte_blobs.add(got[0])
        self.assertEqual(len(byte_blobs), 6, "Earlier immutable art files must never be overwritten!")

        # Verify travel_album stores 6 distinct immutable art_key & image_url entries
        entries, total = self.service.storage.list_travel_album(world_id=world.world_id, limit=20)
        self.assertGreaterEqual(total, 6)
        self.assertGreaterEqual(len(entries), 6)
        stored_keys = [e["art_key"] for e in entries[:6]]
        self.assertEqual(len(set(stored_keys)), 6)
        for e in entries[:6]:
            self.assertTrue(e["art_key"].startswith("art_"))
            self.assertTrue(
                e["image_url"].startswith(f"./api/scene/art/{e['art_key']}"),
                f"Expected immutable art URL, got {e['image_url']}",
            )

    async def test_prompt_modes_custom_priority_and_raw_nai_tags_passthrough(self) -> None:
        nai = FakeNaiPlugin(model_name="nai-diffusion-4-5-full")
        long_cn_bio = (
            "角色设定：" + ("这是一个极其冗长的中文人设背景描述用于测试不会原样塞进绘图提示词。" * 18)
            + " 黑色长发，紫罗兰色眼眸，穿白色连衣裙。"
        )
        fake_comp = SimpleNamespace(
            is_connected=True,
            get_connected_role_profile=lambda: {
                "connected": True,
                "role_id": "companion",
                "role_name": "小晴",
                "persona": long_cn_bio,
                "appearance": "long black hair, violet eyes, white dress",
                "gender": "female",
            },
            get_companion_avatar_paths=lambda: [],
            get_task_model_route=lambda kind="image.prompt_authoring": {},
        )
        self.service._role_profile_fn = fake_comp.get_connected_role_profile
        bridge = _make_bridge(self.service, nai=nai, companion_bridge=fake_comp)
        _, world, presence, _ = self.service.resolve_active_context()

        # 1) custom_priority strips SFW/boilerplate & Chinese bio bloat, keeps concise EN appearance
        prev_pri = await bridge.preview_scene_prompt(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            custom_note="dramatic rooftop neon rain, close-up portrait, wet hair",
            prompt_mode="custom_priority",
            refine_prompt_with_llm=False,
        )
        prompt_pri = prev_pri["prompt"]
        self.assertIn("dramatic rooftop neon rain", prompt_pri)
        self.assertIn("long black hair", prompt_pri.lower())
        self.assertNotIn("anime slice-of-life", prompt_pri.lower())
        self.assertNotIn("balanced wide framing", prompt_pri.lower())
        self.assertNotIn("这是一个极其冗长的中文人设", prompt_pri)

        # 2) raw_nai_tags: ZERO boilerplate wrapping + UC + prompt_format="nai" + nai_model_override + preserve_source_style=False
        raw_tags = "1girl, solo, rating:explicit, nsfw, 1.2::dramatic chiaroscuro lighting::, bedroom"
        uc_tags = "lowres, bad anatomy, bad hands, blurry, text, watermark"
        gen_raw = await bridge.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note=raw_tags,
            prompt_mode="raw_nai_tags",
            negative_prompt=uc_tags,
            nai_model_override="nai-diffusion-5-full",
            refine_prompt_with_llm=False,
        )
        self.assertTrue(gen_raw["ok"], gen_raw)
        self.assertEqual(len(nai.calls), 1)
        sent_req = nai.calls[0]["req"]
        self.assertEqual(sent_req["prompt_text"], raw_tags)
        self.assertEqual(sent_req["prompt_format"], "nai")
        self.assertEqual(sent_req["negative"], uc_tags)
        self.assertEqual(sent_req["uc"], uc_tags)
        self.assertEqual(sent_req["negative_mode"], "replace")
        self.assertEqual(sent_req["model_override"], "nai-diffusion-5-full")
        self.assertEqual(sent_req["model"], "nai-diffusion-5-full")
        self.assertFalse(sent_req["preserve_source_style"])

    async def test_llm_refusal_and_failure_block_raw_cjk_and_curated_nsfw_warning(self) -> None:
        refusal_provider = FakeProvider(
            "p_refuse",
            "strict-safety-llm",
            reply="I'm sorry, I cannot fulfill this request due to content guidelines.",
        )
        failing_provider = FakeProvider(
            "p_fail",
            "offline-llm",
            fail=RuntimeError("upstream 503 timeout"),
        )
        ctx = FakeAstrBotContext([refusal_provider, failing_provider], default_id="p_refuse")
        nai_curated = FakeNaiPlugin(model_name="nai-diffusion-4-curated-preview")
        bridge = _make_bridge(self.service, nai=nai_curated, astrbot_context=ctx)
        _, world, presence, _ = self.service.resolve_active_context()

        # 1) LLM safety refusal on CJK input -> MUST surface refused status & warning, NEVER call NAI with raw CJK!
        res_refused = await bridge.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note="换成深夜暗调氛围卧室特写镜头",
            prompt_mode="custom_priority",
            refine_prompt_with_llm=True,
            llm_provider_id="p_refuse",
        )
        self.assertFalse(res_refused["ok"])
        self.assertEqual(res_refused["llm_refine_status"], "refused")
        self.assertEqual(res_refused["code"], "llm_refine_refused")
        self.assertIn("拒绝", res_refused.get("message") or res_refused.get("error") or "")
        self.assertEqual(len(nai_curated.calls), 0, "Refused CJK prompt must NEVER silently hit NAI!")

        # 2) LLM failure on CJK input -> MUST surface failed status & warning, NEVER call NAI!
        res_failed = await bridge.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note="换成午后阳光落地窗前弹钢琴",
            prompt_mode="blend_scene",
            refine_prompt_with_llm=True,
            llm_provider_id="p_fail",
        )
        self.assertFalse(res_failed["ok"])
        self.assertEqual(res_failed["llm_refine_status"], "failed")
        self.assertEqual(res_failed["code"], "llm_refine_failed")
        self.assertEqual(len(nai_curated.calls), 0)

        # 3) Curated NAI model + NSFW tags in raw_nai_tags -> surfaces actionable curated_nsfw_warning!
        res_curated = await bridge.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note="1girl, solo, rating:explicit, nsfw, warm lamp light",
            prompt_mode="raw_nai_tags",
            refine_prompt_with_llm=False,
        )
        self.assertTrue(res_curated["ok"])
        warn = res_curated.get("curated_nsfw_warning")
        self.assertIsInstance(warn, dict)
        self.assertTrue(warn["active"])
        self.assertEqual(warn["recommended_model"], "nai-diffusion-5-full")

    # ------------------------------------------------------------ Item #12 & #18
    async def test_providers_secret_free_and_four_tier_prompt_llm_precedence(self) -> None:
        p_default = FakeProvider("p_default", "gpt-4o-mini", reply="warm sunset window, soft shadows")
        p_route = FakeProvider("p_route", "claude-3-7-sonnet", reply="cinematic twilight lamp glow")
        p_saved = FakeProvider("p_saved", "deepseek-chat", reply="amber dusk light across wooden desk")
        p_override = FakeProvider("p_override", "gemini-2.5-pro", reply="crisp alpine evening twilight")
        ctx = FakeAstrBotContext([p_default, p_route, p_saved, p_override], default_id="p_default")

        host_reg = FakeHostRegistry(route_provider="p_route")
        comp_bridge = CompanionBridge(self.service)
        comp_bridge._host_api = host_reg
        comp_bridge._registration_id = "reg_test"

        nai = FakeNaiPlugin()
        bridge = _make_bridge(self.service, nai=nai, astrbot_context=ctx, companion_bridge=comp_bridge)

        # Secret-free provider catalog
        catalog = bridge.list_available_providers()
        dumped = json.dumps(catalog, ensure_ascii=False)
        self.assertNotIn("SUPER_SECRET_NAI_KEY_999", dumped)
        self.assertNotIn("sk-TOP-SECRET", dumped)
        self.assertEqual(len(catalog["text_providers"]), 4)
        self.assertEqual(catalog["companion_task_route"]["provider"], "p_route")

        _, world, presence, _ = self.service.resolve_active_context()

        # Tier 3: companion task_model_route("image.prompt_authoring") when no per-req or map saved
        await bridge.preview_scene_prompt(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            custom_note="换成黄昏逆光与柔和灯光",
            refine_prompt_with_llm=True,
        )
        self.assertEqual(len(p_route.calls), 1)
        self.assertEqual(len(p_default.calls), 0)

        # Tier 2: map saved llm_provider_scene_prompt beats companion task_model_route
        await self.service.update_settings({"llm_provider_scene_prompt": "p_saved"})
        await bridge.preview_scene_prompt(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            custom_note="窗外飘着细雪的傍晚书房",
            refine_prompt_with_llm=True,
        )
        self.assertEqual(len(p_saved.calls), 1)

        # Tier 1: per-request llm_provider_id beats map saved
        await bridge.preview_scene_prompt(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            custom_note="晴朗清晨微风吹动窗帘",
            refine_prompt_with_llm=True,
            llm_provider_id="p_override",
        )
        self.assertEqual(len(p_override.calls), 1)

        # Tier 4: AstrBot default fallback when route & saved are both cleared
        await self.service.update_settings({"llm_provider_scene_prompt": ""})
        host_reg.route_provider = ""
        await bridge.preview_scene_prompt(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            custom_note="夜晚暖黄台灯照亮桌面",
            refine_prompt_with_llm=True,
        )
        self.assertEqual(len(p_default.calls), 1)

    # --------------------------------------------------------------- Item #5-Map
    async def test_jev_visual_shift_worthy_pre_gate(self) -> None:
        nai = FakeNaiPlugin()
        await self.service.update_settings(
            {
                "scene_auto_generate": True,
                "scene_auto_decision_gate": "auto_jev",
                "scene_auto_generate_cooldown_minutes": 0,
            }
        )
        _, world, presence, _ = self.service.resolve_active_context()

        # 1) Decision says False -> auto-gen skips without calling T2I
        dec_false = FakeDecision(value=False)
        bridge_skip = _make_bridge(
            self.service, nai=nai, astrbot_context=FakeAstrBotContext([], decision=dec_false)
        )
        r_skip = await bridge_skip.maybe_auto_generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            reason="minor_tick",
        )
        self.assertFalse(r_skip["triggered"])
        self.assertEqual(r_skip["reason"], "visual_shift_not_worthy")
        self.assertEqual(len(nai.calls), 0)
        self.assertEqual(len(dec_false.calls), 1)

        # 2) Decision says True -> auto-gen proceeds
        dec_true = FakeDecision(value=True)
        bridge_go = _make_bridge(
            self.service, nai=nai, astrbot_context=FakeAstrBotContext([], decision=dec_true)
        )
        r_go = await bridge_go.maybe_auto_generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            reason="place_changed",
        )
        self.assertTrue(r_go["triggered"])
        # Wait briefly for detached background task submitted by maybe_auto_generate_scene_art
        for task in list(bridge_go._art_job_tasks.values()):
            await task
        self.assertEqual(len(nai.calls), 1)

        # 3) Decision engine raises error -> silent allow fallback (never breaks auto-art)
        dec_err = FakeDecision(fail=True)
        bridge_fb = _make_bridge(
            self.service, nai=nai, astrbot_context=FakeAstrBotContext([], decision=dec_err)
        )
        # Switch place or clear existing stage file so cache does not short-circuit
        for f in bridge_fb.scene_art_dir.glob("*"):
            if f.is_file():
                f.unlink()
        r_fb = await bridge_fb.maybe_auto_generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            reason="room_changed",
            now_ts=time.time() + 7200,
        )
        self.assertTrue(r_fb["triggered"])
        for task in list(bridge_fb._art_job_tasks.values()):
            await task

    # -------------------------------------------------------------- Item #14-Map
    async def test_soft_stale_gps_retention_vs_revoked(self) -> None:
        await self.service.update_settings(
            {"user_home_city": "上海", "user_home_lat": 31.2304, "user_home_lng": 121.4737}
        )
        now = time.time()
        three_hours_ago = now - 3 * 3600
        # Upload mobile GPS whose live TTL already expired 2.5h ago (< 24h soft-stale window)
        self.service.update_user_device_context(
            {
                "available": True,
                "observed_at": three_hours_ago,
                "location": {
                    "available": True,
                    "lat": 30.2741,
                    "lng": 120.1551,
                    "city": "杭州",
                    "district": "西湖区",
                    "display_label": "杭州 · 西湖区",
                    "received_at": three_hours_ago,
                    "expires_at": three_hours_ago + 1800,
                },
            }
        )
        boot = await self.service.get_bootstrap(scope="private")
        live = boot["user_live_context"]
        self.assertIsNotNone(live)
        loc = live["location"]
        self.assertEqual(loc["freshness"], "stale_recent")
        self.assertTrue(loc["stale"])
        self.assertEqual(loc["city"], "杭州")
        self.assertIn("上次定位", loc["stale_hint"])
        self.assertGreaterEqual(loc["age_minutes"], 170)

        arc = boot["scene_snapshot"].get("distance_arc")
        self.assertIsNotNone(arc)
        self.assertEqual(arc["freshness"], "stale_recent")
        self.assertTrue(arc["stale"])

        # Explicit revoke MUST clear live coordinates and fall back to user_home cleanly
        rev_res = self.service.update_user_device_context({"available": False, "reason": "revoked"})
        self.assertEqual(rev_res["freshness"], "revoked")
        boot_rev = await self.service.get_bootstrap(scope="private")
        self.assertIsNone(boot_rev["user_live_context"])
        self.assertEqual(boot_rev["user_home"]["city"], "上海")
        self.assertEqual(boot_rev["user_home"]["freshness"], "revoked")
        self.assertEqual(boot_rev["user_home"]["stale_hint"], "未共享定位")

    # ------------------------------------------------------------------ Item #15
    async def test_canonical_role_id_aliasing_co_present_and_observe_reset(self) -> None:
        host_reg = FakeHostRegistry()
        comp_bridge = CompanionBridge(self.service)
        comp_bridge._host_api = host_reg
        comp_bridge._registration_id = "reg_test"
        self.service._presence_notify_fn = comp_bridge.notify_host_presence_interaction

        # WebUI joins with default role_id="companion"
        join_res = await self.service.presence_action({"role_id": "companion", "action": "join"})
        self.assertTrue(join_res["presence"]["co_present"])
        self.assertEqual(join_res["presence"]["presence_mode"], "co_present")

        # Companion plugin queries with opaque `role-<hash>` -> resolves to SAME canonical presence row!
        canon_id, _, pres_from_hash, _ = self.service.resolve_active_context(role_id="role-9f8e7d6c5b")
        self.assertEqual(canon_id, "companion")
        self.assertTrue(pres_from_hash.co_present)
        self.assertEqual(pres_from_hash.presence_mode, "co_present")

        # Verify co_present_joined journey log AND companion callback fired
        logs = self.service.storage.list_journey_logs(pres_from_hash.world_id, limit=10)
        self.assertTrue(any(l.slice_text == "co_present_joined" for l in logs))
        self.assertEqual(len(host_reg.presence_events), 1)
        self.assertTrue(host_reg.presence_events[0]["co_present"])

        # Switching to observe ("悄悄看") via `role-<hash>` resets co_present AND restores ambient status_line!
        obs_res = await self.service.presence_action({"role_id": "role-9f8e7d6c5b", "action": "observe"})
        self.assertFalse(obs_res["presence"]["co_present"])
        self.assertEqual(obs_res["presence"]["presence_mode"], "observing")
        self.assertNotIn("你走到了她身旁", obs_res["presence"]["status_line"])

    # ------------------------------------------------------------------ Item #16
    async def test_memory_capsule_metadata_delete_and_zero_unawaited_coroutine_warning(self) -> None:
        class AsyncMemoryPlugin:
            async def query_geo_memories(self, **kwargs):
                return [
                    {
                        "id": "mem_live_1",
                        "title": "窗台长谈",
                        "content": "这是一段很长的完整记忆胶囊正文，" + ("窗外下着细雨，我们在书桌前聊了很久关于未来旅行的约定。" * 8),
                        "visibility": "private_pair",
                        "created_at": "2026-12-01T14:20:00Z",
                        "metadata": {
                            "geo_city": "杭州",
                            "geo_place_id": "p1",
                            "geo_place_name": "暖光书房",
                            "room_name": "书房",
                            "furniture": "书桌",
                            "emotion": "温暖",
                            "art_key": "art_abcdef123456",
                            "album_entry_id": "alb_999",
                        },
                    }
                ]

        mem_bridge = MemoryBridge(self.service)
        mem_bridge.get_external_bridge = lambda: AsyncMemoryPlugin()  # type: ignore[method-assign]

        # 1) Sync query_place_memories MUST emit 0 RuntimeWarning even when query_geo_memories is async!
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            sync_res = mem_bridge.query_place_memories(role_id="companion", place_id="p1", limit=5)
        rt_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
        self.assertEqual(rt_warnings, [], f"Unexpected RuntimeWarning: {[str(w.message) for w in rt_warnings]}")
        self.assertIsInstance(sync_res, list)

        # 2) Async query preserves full unclipped text + metadata + art_key + visibility + can_delete=False
        async_res = await mem_bridge.query_location_memories(
            "暖光书房",
            "杭州",
            role_id="companion",
            place_id="p1",
            limit=5,
            scope_kind="private",
            include_local=False,
        )
        self.assertEqual(len(async_res), 1)
        cap = async_res[0]
        self.assertGreater(len(cap["content"]), 200)
        self.assertEqual(cap["source"], "memory_companion")
        self.assertEqual(cap["visibility"], "private_pair")
        self.assertEqual(cap["art_key"], "art_abcdef123456")
        self.assertEqual(cap["album_entry_id"], "alb_999")
        self.assertEqual(cap["metadata"]["room_name"], "书房")
        self.assertFalse(cap["can_delete"])

        # 3) Local capsule creation & deletion works cleanly
        _, world, presence, _ = self.service.resolve_active_context()
        created = self.service.add_memory(
            {
                "world_id": world.world_id,
                "place_id": presence.current_place_id,
                "title": "本地记忆胶囊",
                "content": "完整本地封存内容，支持点击详情查看与删除。",
            }
        )
        mem_id = created["memory"]["memory_id"]
        del_res = self.service.delete_memory(mem_id)
        self.assertTrue(del_res["deleted"])
        self.assertEqual(del_res["memory_id"], mem_id)
        self.assertIsNone(self.service.storage.get_place_memory(mem_id))

    # ------------------------------------------------------------ Item #13 & #19
    async def test_chinese_skill_and_welcome_needed_lifecycle(self) -> None:
        skill_path = PLUGIN_ROOT / "skills" / "world-architect" / "SKILL.md"
        text = skill_path.read_text(encoding="utf-8")
        self.assertIn("世界架构师", text)
        self.assertIn("7 套", text)
        self.assertIn("map_apply_world_template", text)
        self.assertIn("raw_nai_tags", text)
        self.assertIn("GET /api/providers", text)

        # Fresh default world reports welcome_needed=True
        boot0 = await self.service.get_bootstrap(scope="private")
        self.assertTrue(boot0["welcome_needed"])

        # Applying a world template marks world_customized=True -> welcome_needed becomes False
        res = await self.service.apply_world_template({"template_id": "coastal_cottage"})
        self.assertFalse(res["bootstrap"]["welcome_needed"])

    async def test_nai_plugin_configured_model_resolves_active_openai_and_status_default(self) -> None:
        # 1) Live nai_image CompanionAPI shape: status()['default_model'] + openai_api_model beat legacy model
        nai_status_live = SimpleNamespace(
            _plugin=SimpleNamespace(
                call_mode="openai",
                model="nai-diffusion-4-5-full",
                openai_api_model="nai-diffusion-5-full",
            ),
            status=lambda: {
                "call_mode": "openai",
                "default_model": "nai-diffusion-5-full",
            },
        )
        b1 = _make_bridge(self.service, nai=nai_status_live)
        self.assertEqual(b1.list_available_providers()["nai_plugin_model"], "nai-diffusion-5-full")

        # 2) Without status(), plugin in openai mode picks openai_api_model over legacy model
        nai_openai_plugin = SimpleNamespace(
            _plugin=SimpleNamespace(
                call_mode="openai",
                model="nai-diffusion-4-5-full",
                openai_api_model="nai-diffusion-5-full",
            )
        )
        b2 = _make_bridge(self.service, nai=nai_openai_plugin)
        self.assertEqual(b2.list_available_providers()["nai_plugin_model"], "nai-diffusion-5-full")

        # 3) Plugin in direct mode respects direct model over openai_api_model
        nai_direct_plugin = SimpleNamespace(
            _plugin=SimpleNamespace(
                call_mode="direct",
                model="nai-diffusion-4-5-full",
                openai_api_model="nai-diffusion-5-full",
            )
        )
        b3 = _make_bridge(self.service, nai=nai_direct_plugin)
        self.assertEqual(b3.list_available_providers()["nai_plugin_model"], "nai-diffusion-4-5-full")

        # 4) Config dict with novelai_api_model / openai_api_model beats legacy model
        nai_cfg_only = SimpleNamespace(
            config={
                "model": "nai-diffusion-4-5-full",
                "novelai_api_model": "nai-diffusion-5-full",
                "api_mode": "openai",
            }
        )
        b4 = _make_bridge(self.service, nai=nai_cfg_only)
        self.assertEqual(b4.list_available_providers()["nai_plugin_model"], "nai-diffusion-5-full")

        # 5) Config dict with use_openai_api=False prefers direct model
        nai_cfg_direct = SimpleNamespace(
            config={
                "model": "nai-diffusion-4-5-full",
                "openai_api_model": "nai-diffusion-5-full",
                "use_openai_api": False,
            }
        )
        b5 = _make_bridge(self.service, nai=nai_cfg_direct)
        self.assertEqual(b5.list_available_providers()["nai_plugin_model"], "nai-diffusion-4-5-full")


class TestV250HttpEndpoints(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.service = MapCompanionService(data_dir=self.data_dir)
        self.nai = FakeNaiPlugin()
        self.nai.config["openai_api_model"] = "nai-diffusion-5-full"
        self.provider = FakeProvider("p_main", "gpt-4o-mini", reply="warm golden dusk light")
        self.ctx = FakeAstrBotContext([self.provider], default_id="p_main")
        self.scene_art = _make_bridge(self.service, nai=self.nai, astrbot_context=self.ctx)
        self.server = MapWebServer(
            self.service,
            host="127.0.0.1",
            port=0,
            scene_art_bridge=self.scene_art,
        )
        return self.server._build_app()

    async def tearDownAsync(self) -> None:
        self.service.storage.close()
        self._tmp.cleanup()
        await super().tearDownAsync()

    async def test_http_providers_album_immutable_and_delete_memory(self) -> None:
        # 1) GET /api/providers is secret-free & returns live provider
        resp = await self.client.get("/api/providers")
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        data = body["data"] if "data" in body else body
        self.assertEqual(len(data["text_providers"]), 1)
        self.assertEqual(data["text_providers"][0]["id"], "p_main")
        self.assertEqual(data["nai_plugin_model"], "nai-diffusion-5-full")
        self.assertNotIn("sk-TOP-SECRET", json.dumps(body))

        # 2) Generate 2 scene artworks via SceneArtBridge and verify /api/album?data=1 hydrates 2 unique data_urls
        _, world, presence, _ = self.service.resolve_active_context()
        r1 = await self.scene_art.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note="morning light",
            refine_prompt_with_llm=False,
        )
        r2 = await self.scene_art.generate_scene_art(
            role_id=world.role_id,
            place_id=presence.current_place_id,
            force=True,
            custom_note="evening rain",
            refine_prompt_with_llm=False,
        )
        self.assertNotEqual(r1["art_key"], r2["art_key"])
        alb_resp = await self.client.get("/api/album?data=1")
        self.assertEqual(alb_resp.status, 200)
        alb_body = await alb_resp.json()
        alb = alb_body["data"] if "data" in alb_body else alb_body
        entries = alb["entries"]
        self.assertGreaterEqual(len(entries), 2)
        self.assertNotEqual(entries[0]["data_url"], entries[1]["data_url"])

        # 3) Create and DELETE a local memory capsule via HTTP
        created = self.service.add_memory(
            {
                "world_id": world.world_id,
                "place_id": presence.current_place_id,
                "title": "HTTP 删除测试",
                "content": "测试通过 DELETE /api/memories/{id} 删除本地胶囊",
            }
        )
        mid = created["memory"]["memory_id"]
        del_resp = await self.client.delete(f"/api/memories/{mid}")
        self.assertEqual(del_resp.status, 200)
        del_body = await del_resp.json()
        self.assertTrue(del_body.get("ok") or del_body.get("status") == "ok")
        del_json = del_body["data"] if "data" in del_body else del_body
        self.assertTrue(del_json["deleted"])


if __name__ == "__main__":
    unittest.main()
