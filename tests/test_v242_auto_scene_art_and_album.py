"""v2.4.2 Opt-In Auto Scene Artwork & private_companion External Album Registration tests.

Covers:
1. Settings schema, defaults, range clamping (cooldown 5..720, daily limit 1..50),
   legacy alias sync, SQLite persistence & v2.4.2 version metadata.
2. Opt-in auto-generate trigger on opening 「此刻场景」 (GET /api/scene) and meaningful
   location / room / mood transitions via detached non-blocking /api/art/jobs.
3. Strict default-off, private-scope-only guard, cached signature skip,
   cooldown & daily cap enforcement (plus next-day reset), and manual override freedom.
4. Single in-flight deduplication under concurrent bursts (never fires 2 jobs at once!).
5. Best-effort zero-import `record_external_album_image` bridge call on BOTH manual
   and auto scene artwork, SHA-256/cache_key dedup, strict private-scope guard,
   and crash-free standalone / older-host / error fallbacks.
"""

from __future__ import annotations

import asyncio
import io
import json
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
from bridges.scene_art_bridge import SceneArtBridge, build_scene_signature  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
import main as plugin_main  # noqa: E402


def _make_png(color: tuple[int, int, int] = (96, 150, 210), size: tuple[int, int] = (320, 256)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeCompanionAlbumHostAPI:
    """Mock UnifiedCompanionExtensionAPI exposing record_external_album_image + snapshot."""

    def __init__(self, *, user_id: str = "u_demo_owner", fail_album: bool = False) -> None:
        self.user_id = user_id
        self.fail_album = fail_album
        self.album_calls: list[dict[str, Any]] = []
        self.registered: dict[str, Any] = {}

    def register_world_provider(self, provider_id: str, **kwargs: Any) -> str:
        self.registered[provider_id] = kwargs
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
        user_id: str = "",
        role_id: str = "",
        created_at: str | None = None,
        tool_name: str = "world_map.scene_artwork",
        prompt: str = "",
        model: str = "",
        size: str = "",
        source_plugin: str = "",
    ) -> dict[str, Any]:
        if self.fail_album:
            raise RuntimeError("simulated host album outage")
        rec = {
            "plugin": plugin,
            "content": content,
            "image_path": image_path,
            "user_id": user_id,
            "role_id": role_id,
            "created_at": created_at,
            "tool_name": tool_name,
            "prompt": prompt,
            "model": model,
            "size": size,
            "source_plugin": source_plugin,
        }
        self.album_calls.append(rec)
        return {"ok": True, "recorded": True, "image_id": f"external-image:demo:{len(self.album_calls):016x}"}


class TestV242AutoSceneArtAndAlbum(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.now_ts = 1_800_000_000.0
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
            clock_fn=lambda: self.now_ts,
        )
        self.service.attach_hooks(
            scene_art_info_fn=self.art_bridge.get_scene_art_info,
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

    # ------------------------------------------------------------ 1. Settings & Version
    async def test_settings_schema_defaults_clamping_and_version_242(self) -> None:
        raw_schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        schema = {}
        for k, v in raw_schema.items():
            if isinstance(v, dict) and v.get("type") == "object" and isinstance(v.get("items"), dict):
                schema.update(v["items"])
            else:
                schema[k] = v
        self.assertIs(schema["scene_auto_generate"]["default"], False)
        self.assertIn("自动绘制此刻场景", schema["scene_auto_generate"]["description"])
        self.assertEqual(schema["scene_auto_generate_cooldown_minutes"]["default"], 30)
        self.assertIn("自动绘景最短间隔", schema["scene_auto_generate_cooldown_minutes"]["description"])
        self.assertEqual(schema["scene_auto_generate_daily_limit"]["default"], 8)
        self.assertIn("每日自动绘景上限", schema["scene_auto_generate_daily_limit"]["description"])
        self.assertNotIn("auto_generate_scene_art", schema)

        # Version metadata check (semantic >= 1.0.0, including prereleases)
        p_ver = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?", str(plugin_main.PLUGIN_VERSION))
        self.assertIsNotNone(p_ver)
        ver_tuple = tuple(int(g) for g in p_ver.groups())
        self.assertGreaterEqual(ver_tuple, (1, 0, 0))
        meta_text = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        m_ver = re.search(r'^version:\s*"?(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?"?\s*$', meta_text, re.M)
        self.assertIsNotNone(m_ver)
        self.assertGreaterEqual(tuple(int(g) for g in m_ver.groups()), (1, 0, 0))

        # Default config values
        cfg0 = self.service._public_config()
        self.assertIs(cfg0["scene_auto_generate"], False)
        self.assertIs(cfg0["auto_generate_scene_art"], False)
        self.assertEqual(cfg0["scene_auto_generate_cooldown_minutes"], 30)
        self.assertEqual(cfg0["scene_auto_generate_daily_limit"], 8)

        # Range clamping + legacy alias sync + persistence across reload
        res = await self.service.update_settings(
            {
                "scene_auto_generate": True,
                "scene_auto_generate_cooldown_minutes": 1,   # clamped up to 5
                "scene_auto_generate_daily_limit": 999,       # clamped down to 50
            }
        )
        self.assertIs(res["config"]["scene_auto_generate"], True)
        self.assertIs(res["config"]["auto_generate_scene_art"], True)
        self.assertEqual(res["config"]["scene_auto_generate_cooldown_minutes"], 5)
        self.assertEqual(res["config"]["scene_auto_generate_daily_limit"], 50)

        res2 = await self.service.update_settings(
            {
                "scene_auto_generate_cooldown_minutes": 9999,  # clamped down to 720
                "scene_auto_generate_daily_limit": 0,          # clamped up to 1
            }
        )
        self.assertEqual(res2["config"]["scene_auto_generate_cooldown_minutes"], 720)
        self.assertEqual(res2["config"]["scene_auto_generate_daily_limit"], 1)

        # Reload fresh service on same SQLite DB -> settings survive restart
        svc_reload = MapCompanionService(
            data_dir=self.data_dir,
            plugin_root=ROOT,
            offline_weather_only=True,
        )
        try:
            rcfg = svc_reload._public_config()
            self.assertIs(rcfg["scene_auto_generate"], True)
            self.assertEqual(rcfg["scene_auto_generate_cooldown_minutes"], 720)
            self.assertEqual(rcfg["scene_auto_generate_daily_limit"], 1)
        finally:
            svc_reload.close()

    # ------------------------------------------------------------ 2. Trigger, Cache & Private Guard
    async def test_opt_in_auto_trigger_private_only_and_cache_skip(self) -> None:
        calls: list[dict[str, Any]] = []

        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            calls.append({"prompt": prompt, **kwargs})
            return _make_png((110 + len(calls) * 20, 140, 190)), "fake_backend"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            # 1. Default OFF -> opening scene does NOT fire any job
            scene0 = await self.service.get_scene(scope="private")
            self.assertEqual(scene0["auto_scene_art"]["triggered"], False)
            self.assertEqual(scene0["auto_scene_art"]["reason"], "disabled")
            self.assertEqual(len(calls), 0)

            # 2. Enable opt-in auto-generate
            await self.service.update_settings(
                {
                    "scene_auto_generate": True,
                    "scene_auto_generate_cooldown_minutes": 10,
                    "scene_auto_generate_daily_limit": 5,
                }
            )

            # 3. Group scope is strictly blocked (NEVER fires!)
            grp_scene = await self.service.get_scene(scope="group")
            self.assertNotIn("auto_scene_art", grp_scene)
            grp_direct = await self.art_bridge.maybe_auto_generate_scene_art(scope="group")
            self.assertFalse(grp_direct["triggered"])
            self.assertEqual(grp_direct["reason"], "group_scope_disallowed")
            self.assertEqual(len(calls), 0)

            # 4. Private scope open with no cache -> non-blocking detached job triggered!
            priv_scene = await self.service.get_scene(scope="private")
            auto_info = priv_scene["auto_scene_art"]
            self.assertTrue(auto_info["triggered"])
            self.assertTrue(auto_info["async"])
            self.assertEqual(auto_info["reason"], "scene_opened")
            job = await self._wait_for_job(auto_info["job_id"])
            self.assertEqual(job["status"], "completed")
            self.assertEqual(len(calls), 1)

            # 5. Re-opening same (place_id, room_id, mood_label, time_period) hits cache -> ZERO new job!
            self.now_ts += 3600.0  # even well past cooldown
            priv_scene2 = await self.service.get_scene(scope="private")
            self.assertTrue(priv_scene2["scene_art"]["has_art"])
            self.assertNotIn("auto_scene_art", priv_scene2)
            direct_cached = await self.art_bridge.maybe_auto_generate_scene_art(scope="private")
            self.assertFalse(direct_cached["triggered"])
            self.assertEqual(direct_cached["reason"], "already_cached")
            self.assertEqual(len(calls), 1)

            # 6. Meaningful mood transition changes signature -> triggers new auto job!
            mood_res = await self.service.presence_action(
                {"action": "set_mood", "mood": "smile", "scope": "private"}
            )
            self.assertTrue(mood_res["auto_scene_art"]["triggered"])
            self.assertEqual(mood_res["auto_scene_art"]["reason"], "mood_transition")
            job2 = await self._wait_for_job(mood_res["auto_scene_art"]["job_id"])
            self.assertEqual(job2["status"], "completed")
            self.assertEqual(len(calls), 2)

            # 7. Meaningful room transition after cooldown changes signature -> triggers new auto job!
            self.now_ts += 15 * 60.0
            _, world, presence, place = self.service.resolve_active_context()
            indoor = self.service.storage.get_indoor_space(place.indoor_space_id)
            other_room = next(r for r in indoor.rooms if r.room_id != presence.room_id)
            room_res = await self.service.presence_action(
                {
                    "action": "enter_room",
                    "place_id": place.place_id,
                    "room_id": other_room.room_id,
                    "scope": "private",
                }
            )
            self.assertTrue(room_res["auto_scene_art"]["triggered"])
            self.assertEqual(room_res["auto_scene_art"]["reason"], "room_transition")
            job3 = await self._wait_for_job(room_res["auto_scene_art"]["job_id"])
            self.assertEqual(job3["status"], "completed")
            self.assertEqual(len(calls), 3)

    # ------------------------------------------------------------ 3. Cooldown & Daily Cap
    async def test_photo_reservations_survive_late_rollback_and_cached_unpin(self) -> None:
        from core.photo_autonomy import AutonomousPhotoBudgetLedger

        storage = self.service.storage
        ledger = AutonomousPhotoBudgetLedger(storage)
        rid, world, _, place = self.service.resolve_active_context()
        start = 1767261600.0
        for kind in ("scene", "moment"):
            options = dict(cooldown_minutes=10, daily_limit=3)
            attempts = await asyncio.gather(*(
                asyncio.to_thread(storage.reserve_photo, kind, rid, now_ts=start, **options) for _ in range(8)
            ))
            accepted = [result for result in attempts if result[0]]
            assert len(accepted) == 1
            newer = storage.reserve_photo(kind, rid, now_ts=start + 900, **options)
            assert newer[0]
            storage.settle_photo(kind, rid, newer[3], submitted=True)
            for reservation in (accepted[0][3], accepted[0][3], newer[3]):
                storage.settle_photo(kind, rid, reservation, submitted=False)
            status = storage.photo_budget_status(kind, rid, now_ts=start+901, **options)
            assert status["daily_count"] == 1 and status["last_triggered_ts"] == start + 900
            assert storage.photo_budget_status(kind, rid, now_ts=start+86400, **options)["daily_count"] == 0

        calls = []
        async def draw(*args, **kwargs):
            calls.append("draw")
            return _make_png((120, 40, 90)), "fixture"

        self.service.attach_hooks(memory_capsule_emitter=lambda **kw: calls.append("memory") or {})
        self.service.config["autonomous_photo_share_mode"] = "pin_only"
        self.service.config["scene_auto_generate"] = True
        self.art_bridge._invoke_image_backend = draw
        image = await self.art_bridge.generate_scene_art(
            role_id=rid, trigger_source="auto:autonomous_photo_pin_only", force=True,
        )
        assert image["pinned"] and not image["companion_album_recorded"]
        assert not image["private_chat_requested"] and calls == ["draw"]
        pin_id = image["pin"]["pin_id"]
        cached = await self.art_bridge.maybe_auto_generate_scene_art(role_id=rid, reason="autonomous_photo_pin_only")
        assert cached["pinned"] and cached["pin_id"] == pin_id and not cached["triggered"]
        self.service.delete_photo_pin(pin_id, role_id=rid, world_id=world.world_id)
        after = await self.art_bridge.maybe_auto_generate_scene_art(role_id=rid, reason="autonomous_photo_pin_only")
        assert after["cached"] and after["pin_removed"] and not after["pinned"]
        assert not storage.list_photo_pins(world.world_id, place_id=place.place_id)
        assert calls == ["draw"]
        assert ledger.get_status(rid, now_ts=start+901)["daily_count"] == 1

    async def test_cooldown_and_daily_limit_enforcement_and_next_day_reset(self) -> None:
        await self.service.update_settings(
            {
                "scene_auto_generate": True,
                "scene_auto_generate_cooldown_minutes": 30,
                "scene_auto_generate_daily_limit": 2,
            }
        )
        call_count = 0

        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            nonlocal call_count
            call_count += 1
            return _make_png((50 + call_count * 30, 120, 180)), "fake_backend"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            # Trigger #1 at t0
            r1 = await self.art_bridge.maybe_auto_generate_scene_art(reason="scene_opened")
            self.assertTrue(r1["triggered"])
            self.assertEqual(r1["status"]["daily_count"], 1)
            await self._wait_for_job(r1["job_id"])

            # Move to another place, but only +10 min (< 30m cooldown) -> BLOCKED by cooldown!
            self.now_ts += 10 * 60.0
            _, world, _, cur = self.service.resolve_active_context()
            other_places = [p for p in self.service.storage.list_places(world.world_id) if p.place_id != cur.place_id]
            r_cd = await self.art_bridge.maybe_auto_generate_scene_art(
                place_id=other_places[0].place_id, reason="location_transition"
            )
            self.assertFalse(r_cd["triggered"])
            self.assertEqual(r_cd["reason"], "cooldown_active")
            self.assertEqual(call_count, 1)

            # Advance +21 min (total 31 min >= 30m) -> Trigger #2 SUCCEEDS (hits daily cap 2/2)
            self.now_ts += 21 * 60.0
            r2 = await self.art_bridge.maybe_auto_generate_scene_art(
                place_id=other_places[0].place_id, reason="location_transition"
            )
            self.assertTrue(r2["triggered"])
            self.assertEqual(r2["status"]["daily_count"], 2)
            self.assertEqual(r2["status"]["remaining_today"], 0)
            await self._wait_for_job(r2["job_id"])
            self.assertEqual(call_count, 2)

            # Advance +40 min, another place -> BLOCKED by daily_limit_reached!
            self.now_ts += 40 * 60.0
            r3 = await self.art_bridge.maybe_auto_generate_scene_art(
                place_id=other_places[1].place_id, reason="location_transition"
            )
            self.assertFalse(r3["triggered"])
            self.assertEqual(r3["reason"], "daily_limit_reached")
            self.assertEqual(call_count, 2)

            # Manual generation STILL works even when daily auto limit is exhausted!
            manual = await self.art_bridge.generate_scene_art(
                place_id=other_places[1].place_id, force=True, trigger_source="manual"
            )
            self.assertTrue(manual["ok"])
            self.assertEqual(call_count, 3)

            # Next UTC day (+24h) -> daily count resets to 0 -> auto-generate works again!
            self.now_ts += 86400.0
            r4 = await self.art_bridge.maybe_auto_generate_scene_art(
                place_id=other_places[2].place_id, reason="location_transition"
            )
            self.assertTrue(r4["triggered"])
            self.assertEqual(r4["status"]["daily_count"], 1)
            await self._wait_for_job(r4["job_id"])
            self.assertEqual(call_count, 4)

    # ------------------------------------------------------------ 4. Single In-Flight Dedup
    async def test_single_inflight_dedup_never_fires_two_concurrent_jobs(self) -> None:
        await self.service.update_settings(
            {
                "scene_auto_generate": True,
                "scene_auto_generate_cooldown_minutes": 5,
                "scene_auto_generate_daily_limit": 10,
            }
        )
        gate = asyncio.Event()
        started = asyncio.Event()
        backend_calls = 0

        async def _slow_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            nonlocal backend_calls
            backend_calls += 1
            started.set()
            await gate.wait()
            return _make_png((80, 170, 140)), "slow_backend"

        _, world, _, cur = self.service.resolve_active_context()
        other_places = [p for p in self.service.storage.list_places(world.world_id) if p.place_id != cur.place_id]

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_slow_backend):
            # Blast 5 concurrent auto triggers across different places simultaneously!
            results = await asyncio.gather(
                self.art_bridge.maybe_auto_generate_scene_art(place_id=cur.place_id, reason="scene_opened"),
                self.art_bridge.maybe_auto_generate_scene_art(place_id=cur.place_id, reason="scene_opened"),
                self.art_bridge.maybe_auto_generate_scene_art(place_id=other_places[0].place_id, reason="location_transition"),
                self.art_bridge.maybe_auto_generate_scene_art(place_id=other_places[1].place_id, reason="location_transition"),
                self.art_bridge.maybe_auto_generate_scene_art(place_id=cur.place_id, reason="mood_transition"),
            )
            triggered = [r for r in results if r.get("triggered")]
            deduped = [r for r in results if r.get("deduplicated") and r.get("reason") == "in_flight"]
            self.assertEqual(len(triggered), 1, f"Expected strictly 1 triggered job, got {results}")
            self.assertEqual(len(deduped), 4, f"Expected 4 deduplicated calls, got {results}")

            await asyncio.wait_for(started.wait(), timeout=2.0)

            # Even a direct submit_art_job(kind="scene_art") for a different place while running deduplicates!
            extra = await self.art_bridge.submit_art_job(
                kind="scene_art",
                role_id="companion",
                world_id=world.world_id,
                place_id=other_places[0].place_id,
                target="scene",
                wait_for_completion=False,
                coro_factory=lambda: self.art_bridge.generate_scene_art(place_id=other_places[0].place_id),
            )
            self.assertTrue(extra.get("deduplicated"))
            self.assertEqual(extra["job_id"], triggered[0]["job_id"])

            gate.set()
            done = await self._wait_for_job(triggered[0]["job_id"])
            self.assertEqual(done["status"], "completed")
            self.assertEqual(backend_calls, 1)
            # Only 1 daily quota slot consumed despite 6 concurrent attempts!
            st = self.service.storage.get_scene_auto_art_status("companion", now_ts=self.now_ts)
            self.assertEqual(st["daily_count"], 1)

    # ------------------------------------------------------------ 5. Companion Album Bridge
    async def test_companion_external_album_registration_manual_auto_dedup_and_fallbacks(self) -> None:
        host = _FakeCompanionAlbumHostAPI(user_id="owner_alpha")
        self.assertTrue(self.companion_bridge.try_register(host_api=host))

        png_manual = _make_png((210, 120, 90), size=(400, 300))
        png_auto = _make_png((90, 160, 220), size=(400, 300))
        png_redraw = _make_png((120, 200, 120), size=(400, 300))
        queue = [png_manual, png_auto, png_manual, png_redraw]

        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            return queue.pop(0), "陪伴插件原生生图"

        await self.service.update_settings({"scene_auto_generate": True, "scene_auto_generate_cooldown_minutes": 5})

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            # 1. Manual generation registers into private_companion 「产出图库」
            res_manual = await self.art_bridge.generate_scene_art(force=True, caption="海边午后")
            self.assertTrue(res_manual["ok"])
            self.assertTrue(res_manual["companion_album"]["recorded"])
            self.assertEqual(len(host.album_calls), 1)
            call1 = host.album_calls[0]
            self.assertIs(call1["plugin"], self.fake_plugin)
            self.assertTrue(Path(call1["image_path"]).is_file())
            self.assertEqual(call1["user_id"], "owner_alpha")
            self.assertEqual(call1["role_id"], "companion")
            self.assertEqual(call1["tool_name"], "map_companion.scene_artwork")
            self.assertEqual(call1["source_plugin"], "astrbot_plugin_map_companion")
            self.assertTrue(len(call1["prompt"]) > 20)
            self.assertEqual(call1["model"], "陪伴插件原生生图")
            self.assertEqual(call1["size"], "400x300")

            # 2. Direct duplicate call with same cache_key/SHA-256 is deduplicated cleanly
            dup = await self.companion_bridge.record_external_album_image(
                image_path=call1["image_path"],
                cache_key=res_manual["scene_art"]["cache_key"],
                role_id="companion",
                prompt=call1["prompt"],
                model=call1["model"],
            )
            self.assertFalse(dup["recorded"])
            self.assertTrue(dup["deduplicated"])
            self.assertEqual(len(host.album_calls), 1)

            # 3. Auto-generated scene artwork ALSO registers into private_companion 「产出图库」!
            _, world, _, cur = self.service.resolve_active_context()
            other_place = next(p for p in self.service.storage.list_places(world.world_id) if p.place_id != cur.place_id)
            auto_res = await self.art_bridge.maybe_auto_generate_scene_art(
                place_id=other_place.place_id, reason="location_transition"
            )
            self.assertTrue(auto_res["triggered"])
            job = await self._wait_for_job(auto_res["job_id"])
            self.assertEqual(job["status"], "completed")
            self.assertEqual(len(host.album_calls), 2)
            self.assertEqual(host.album_calls[1]["tool_name"], "map_companion.scene_artwork")
            self.assertEqual(host.album_calls[1]["source_plugin"], "astrbot_plugin_map_companion")

            # 4. SHA-256 dedup blocks identical image bytes even on forced redraw
            res_same_bytes = await self.art_bridge.generate_scene_art(force=True)
            self.assertTrue(res_same_bytes["ok"])
            self.assertFalse(res_same_bytes["companion_album"]["recorded"])
            self.assertTrue(res_same_bytes["companion_album"]["deduplicated"])
            self.assertEqual(res_same_bytes["companion_album"]["reason"], "duplicate_sha256")
            self.assertEqual(len(host.album_calls), 2)

            # 5. Forced redraw with NEW bytes (different SHA-256) registers the new artwork!
            res_new_bytes = await self.art_bridge.generate_scene_art(force=True)
            self.assertTrue(res_new_bytes["ok"])
            self.assertTrue(res_new_bytes["companion_album"]["recorded"])
            self.assertEqual(len(host.album_calls), 3)

            # 6. Group scope strictly skips external album registration
            grp_skip = await self.companion_bridge.record_external_album_image(
                image_path=call1["image_path"],
                content=_make_png((10, 20, 30)),
                cache_key="sc_group_test",
                role_id="companion",
                scope_kind="group",
            )
            self.assertFalse(grp_skip["recorded"])
            self.assertEqual(grp_skip["reason"], "non_private_scope")
            self.assertEqual(len(host.album_calls), 3)

    async def test_companion_album_graceful_standalone_older_host_and_error_fallbacks(self) -> None:
        async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
            return _make_png((140, 120, 200)), "standalone_backend"

        # 1. Completely standalone (private_companion absent) -> zero crash!
        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
            res_absent = await self.art_bridge.generate_scene_art(force=True)
            self.assertTrue(res_absent["ok"])
            self.assertFalse(res_absent["companion_album"]["recorded"])
            self.assertEqual(res_absent["companion_album"]["reason"], "companion_absent")

            # 2. Older private_companion without record_external_album_image -> zero crash!
            older_host = types.SimpleNamespace(
                register_world_provider=lambda pid, **kw: "reg_old",
                unregister_world_provider=lambda rid: True,
            )
            self.companion_bridge.try_register(host_api=older_host)
            res_old = await self.art_bridge.generate_scene_art(force=True)
            self.assertTrue(res_old["ok"])
            self.assertFalse(res_old["companion_album"]["recorded"])
            self.assertEqual(res_old["companion_album"]["reason"], "api_method_absent")

            # 3. Host raises runtime error -> best-effort swallowed, generation still succeeds!
            self.companion_bridge.unregister()
            failing_host = _FakeCompanionAlbumHostAPI(fail_album=True)
            self.companion_bridge.try_register(host_api=failing_host)
            res_err = await self.art_bridge.generate_scene_art(force=True)
            self.assertTrue(res_err["ok"])
            self.assertFalse(res_err["companion_album"]["recorded"])
            self.assertEqual(res_err["companion_album"]["reason"], "error")

    # ------------------------------------------------------------ 6. End-to-End HTTP API
    async def test_http_api_auto_generate_settings_and_art_jobs_roundtrip(self) -> None:
        web = MapWebServer(
            self.service,
            host="127.0.0.1",
            port=18942,
            scene_art_bridge=self.art_bridge,
        )
        port = await web.start()
        base = f"http://127.0.0.1:{port}"
        try:
            async def _fake_backend(prompt: str, **kwargs: Any) -> tuple[bytes, str]:
                return _make_png((75, 135, 195)), "http_fake_backend"

            with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_backend):
                async with aiohttp.ClientSession() as client:
                    # Update settings via HTTP
                    async with client.post(
                        f"{base}/api/settings/update",
                        json={
                            "scene_auto_generate": True,
                            "scene_auto_generate_cooldown_minutes": 15,
                            "scene_auto_generate_daily_limit": 4,
                        },
                    ) as r:
                        self.assertEqual(r.status, 200)
                        body = await r.json()
                        self.assertIs(body["data"]["config"]["scene_auto_generate"], True)
                        self.assertEqual(body["data"]["config"]["scene_auto_generate_cooldown_minutes"], 15)
                        self.assertEqual(body["data"]["config"]["scene_auto_generate_daily_limit"], 4)

                    # Opening GET /api/scene triggers non-blocking job in /api/art/jobs
                    async with client.get(f"{base}/api/scene?scope=private") as r:
                        self.assertEqual(r.status, 200)
                        sc = (await r.json())["data"]
                        self.assertTrue(sc["auto_scene_art"]["triggered"])
                        job_id = sc["auto_scene_art"]["job_id"]

                    job = await self._wait_for_job(job_id)
                    self.assertEqual(job["status"], "completed")

                    async with client.get(f"{base}/api/art/jobs/{job_id}") as r:
                        self.assertEqual(r.status, 200)
                        jdoc = (await r.json())["data"]["job"]
                        self.assertEqual(jdoc["status"], "completed")
                        self.assertTrue(jdoc["result"]["scene_art"]["has_art"])

                    # Explicit POST /api/scene/generate-art with auto=True in group scope refuses cleanly
                    async with client.post(
                        f"{base}/api/scene/generate-art",
                        json={"auto": True, "scope": "group"},
                    ) as r:
                        self.assertEqual(r.status, 200)
                        gres = (await r.json())["data"]
                        self.assertFalse(gres["triggered"])
                        self.assertEqual(gres["reason"], "group_scope_disallowed")
        finally:
            await web.stop()


if __name__ == "__main__":
    unittest.main()
