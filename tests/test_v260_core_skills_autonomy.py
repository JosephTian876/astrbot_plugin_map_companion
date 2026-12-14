"""v2.6.0 Core Data, Settings, Skills & Autonomous Itinerary Verification Suite.

Covers:
- #22 (Python): atmosphere-blend == 0 across all MapLibre sky configs in GeoGateway
- #7: All 6 canonical NAI curated+full models + rich GET /api/providers metadata
- #8: Dual persistence (SQLite + host config sync) + mode="city" clean geocoding filter
- #9: 10 individually toggleable world-architect LLM tools + live activate/deactivate sync + runtime guard
- #10 & #12: itinerary_legs SQLite table, schedule commitment without fake past logs,
  autonomous 2-4 stop daily planner, real-commute tick() execution (no teleport!),
  companion presence notifications, itinerary REST APIs, and non-blocking on_user_device_context
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from bridges.scene_art_bridge import SUPPORTED_NAI_MODELS, SceneArtBridge  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.geo_gateway import GeoGateway  # noqa: E402
from core.living_routine import synthesize_autonomous_daily_itinerary  # noqa: E402
from core.map_service import BASIC_SKILL_TOOL_NAMES, COMPANION_CORE_TOOL_NAMES, MAP_SKILL_TOOLS, MapCompanionService  # noqa: E402
from core.storage import MapStorage  # noqa: E402
from core.world_models import WeatherInfo  # noqa: E402


class TestV260CoreBackendHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.persisted_cfg: dict[str, Any] = {}
        self.synced_tools: list[tuple[str, bool]] = []
        self.presence_notifications: list[dict[str, Any]] = []

        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={
                "user_home_city": "上海",
                "user_home_lat": 31.2304,
                "user_home_lng": 121.4737,
                "custom_image_model": "gpt-image-1",
                "autonomous_itinerary_enabled": True,
            },
            offline_weather_only=True,
        )
        self.svc.attach_hooks(
            config_persist_fn=lambda changed: self.persisted_cfg.update(changed),
            llm_tool_sync_fn=self._record_tool_sync,
            presence_notify_fn=self._record_presence_notify,
        )
        self.web_server = MapWebServer(self.svc, host="127.0.0.1", port=18960)
        return self.web_server.app

    async def _record_tool_sync(self, name: str, enabled: bool) -> None:
        self.synced_tools.append((name, enabled))

    async def _record_presence_notify(self, **payload: Any) -> bool:
        self.presence_notifications.append(dict(payload))
        return True

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    async def test_item22_sky_atmosphere_blend_is_zero_across_all_modes(self) -> None:
        gw = self.svc.geo_gateway
        for sat, night in ((False, False), (True, False), (False, True)):
            sky = gw._build_sky_config("muji_paper", satellite=sat, night=night)
            self.assertEqual(sky["atmosphere-blend"], 0)
        for mode in ("vector3d", "satellite", "night", "classic"):
            style = gw.build_maplibre_style(theme_id="muji_paper", map_layer_mode=mode)
            self.assertEqual(style["sky"]["atmosphere-blend"], 0)

    async def test_item7_all_6_nai_models_and_rich_providers_metadata(self) -> None:
        expected_ids = {
            "nai-diffusion-5-curated",
            "nai-diffusion-5-full",
            "nai-diffusion-4-5-curated",
            "nai-diffusion-4-5-full",
            "nai-diffusion-4-curated",
            "nai-diffusion-4-full",
        }
        actual_ids = {m["id"] for m in SUPPORTED_NAI_MODELS if m["id"]}
        self.assertEqual(actual_ids, expected_ids)
        curated_ids = {m["id"] for m in SUPPORTED_NAI_MODELS if m.get("curated")}
        self.assertEqual(
            curated_ids,
            {"nai-diffusion-5-curated", "nai-diffusion-4-5-curated", "nai-diffusion-4-curated"},
        )

        # Mock NAI plugin & companion native image extension using NAI underneath
        class _FakeNaiApi:
            def status(self) -> dict[str, Any]:
                return {"default_model": "nai-diffusion-5-curated"}

        class _FakeImageExt:
            config = {"output": {"backend": "nai"}, "operation_routes": {"generate": ["nai"]}}

        class _FakeNativeExt:
            def service(self, name: str) -> Any:
                return _FakeImageExt() if name == "image" else None

        class _FakeController:
            native_extensions = _FakeNativeExt()

        class _FakeHostApi:
            controller = _FakeController()

        self.web_server.scene_art_bridge._host_api_fn = lambda: _FakeHostApi()
        with patch.object(self.web_server.scene_art_bridge, "_discover_nai_api", return_value=_FakeNaiApi()):
            resp = await self.client.get("/api/providers")
            self.assertEqual(resp.status, 200)
            body = (await resp.json())["data"]
            self.assertEqual(body["nai_default_model"], "nai-diffusion-5-curated")
            self.assertEqual(len(body["nai_models"]), 6)
            self.assertEqual(body["companion_image_backend"], "nai")
            self.assertEqual(body["companion_image_model"], "nai-diffusion-5-curated")
            self.assertEqual(body["custom_image_model"], "gpt-image-1")
            self.assertEqual(body["active_resolved_backend"], "private_companion")
            self.assertEqual(body["active_resolved_model"], "nai-diffusion-5-curated")

    async def test_item8_settings_dual_persistence_and_city_only_geocoding(self) -> None:
        # 1. Updating user_home_city persists in both SQLite runtime_settings AND host config hook
        resp = await self.client.post(
            "/api/settings/update",
            json={
                "user_home_city": "成都市",
                "user_home_lat": 30.5728,
                "user_home_lng": 104.0668,
                "user_home_timezone": "Asia/Shanghai",
            },
        )
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.svc.storage.load_all_settings().get("user_home_city"), "成都市")
        self.assertEqual(self.persisted_cfg.get("user_home_city"), "成都市")
        self.assertAlmostEqual(float(self.persisted_cfg.get("user_home_lat")), 30.5728, places=4)

        # 2. mode="city" strictly filters out Japanese "北京料理" restaurants (Kawasaki/Ugo/Hiroshima/Osaki)
        captured_urls: list[tuple[str, dict[str, Any]]] = []

        async def _fake_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            captured_urls.append((url, dict(kwargs.get("params") or {})))
            if "nominatim" in url:
                rows = [
                    {
                        "name": "北京料理 川崎店",
                        "class": "amenity",
                        "type": "restaurant",
                        "lat": "35.5308",
                        "lon": "139.7029",
                        "address": {"city": "Kawasaki", "country": "Japan"},
                    },
                    {
                        "name": "北京市",
                        "class": "boundary",
                        "type": "administrative",
                        "lat": "39.9042",
                        "lon": "116.4074",
                        "address": {"city": "北京市", "country": "中国"},
                    },
                ]
                return 200, json.dumps(rows).encode("utf-8"), "application/json"
            if "photon" in url:
                feats = {
                    "features": [
                        {
                            "geometry": {"coordinates": [132.4553, 34.3853]},
                            "properties": {
                                "name": "北京飯店",
                                "city": "Hiroshima",
                                "country": "Japan",
                                "osm_key": "amenity",
                                "osm_value": "restaurant",
                            },
                        },
                        {
                            "geometry": {"coordinates": [140.955, 38.577]},
                            "properties": {
                                "name": "北京町",
                                "city": "Osaki",
                                "country": "Japan",
                                "osm_key": "highway",
                                "osm_value": "residential",
                            },
                        },
                    ]
                }
                return 200, json.dumps(feats).encode("utf-8"), "application/json"
            return 404, b"", "text/plain"

        with patch.object(self.svc.geo_gateway, "probe_proxy", return_value=True), patch(
            "core.geo_gateway.http_get_bytes", side_effect=_fake_http_get
        ):
            r_city = await self.client.get("/api/geo/search?q=北京&mode=city&purpose=search")
            self.assertEqual(r_city.status, 200)
            results = (await r_city.json())["data"]["results"]
            self.assertGreaterEqual(len(results), 1)
            self.assertEqual(results[0]["name"].replace("市", ""), "北京")
            for item in results:
                self.assertNotIn(item.get("city"), ("Kawasaki", "Hiroshima", "Osaki", "Ugo"))
                self.assertNotEqual(item.get("kind"), "restaurant")

            # Verify nominatim received featureType=city and photon received osm_tag=place:city
            nom_calls = [p for u, p in captured_urls if "nominatim" in u]
            pho_calls = [p for u, p in captured_urls if "photon" in u]
            if nom_calls:
                self.assertEqual(nom_calls[0].get("featureType"), "city")
            if pho_calls:
                self.assertEqual(pho_calls[0].get("osm_tag"), "place:city")

    async def test_item9_skill_tool_toggles_api_persistence_and_runtime_guard(self) -> None:
        expected_total = len(MAP_SKILL_TOOLS)
        expected_basic = len(BASIC_SKILL_TOOL_NAMES)
        expected_companion = len(COMPANION_CORE_TOOL_NAMES)
        self.assertEqual(expected_total, 3)
        self.assertEqual(expected_companion, 3)

        # 1. GET /api/skills/tools returns 3 consolidated domain tools
        r_list = await self.client.get("/api/skills/tools")
        self.assertEqual(r_list.status, 200)
        d_list = (await r_list.json())["data"]
        self.assertEqual(d_list["total"], expected_total)
        self.assertEqual(d_list["enabled_count"], expected_companion)
        self.assertEqual(d_list["preset"], "companion")

        # 1b. Switch to 'all' preset -> all 3 domain tools enabled
        r_unlock = await self.client.post("/api/skills/tools/toggle", json={"preset": "all"})
        self.assertEqual(r_unlock.status, 200)
        self.assertEqual((await r_unlock.json())["data"]["enabled_count"], expected_total)

        # 2. Disable a single tool via POST /api/skills/tools/toggle (legacy alias maps cleanly to domain tool)
        r_off = await self.client.post(
            "/api/skills/tools/toggle",
            json={"tool_name": "map_world_edit", "enabled": False},
        )
        self.assertEqual(r_off.status, 200)
        d_off = (await r_off.json())["data"]
        self.assertEqual(d_off["enabled_count"], expected_total - 1)
        self.assertIn("map_world_edit", d_off["disabled_llm_tools"])
        self.assertIn(("map_world_edit", False), self.synced_tools)
        self.assertIn("map_world_edit", self.persisted_cfg.get("disabled_llm_tools", []))

        # 3. Apply 'basic' preset -> only basic tools enabled
        r_basic = await self.client.post("/api/skills/tools/toggle", json={"preset": "basic"})
        self.assertEqual(r_basic.status, 200)
        d_basic = (await r_basic.json())["data"]
        self.assertEqual(d_basic["enabled_count"], expected_basic)

        # 3b. Apply 'companion' preset -> back to 3 core domain tools
        r_comp = await self.client.post("/api/skills/tools/toggle", json={"preset": "companion"})
        self.assertEqual(r_comp.status, 200)
        self.assertEqual((await r_comp.json())["data"]["enabled_count"], expected_companion)

        # 4. Apply 'all' preset -> all tools enabled again
        r_all = await self.client.post("/api/skills/tools/toggle", json={"preset": "all"})
        self.assertEqual(r_all.status, 200)
        d_all = (await r_all.json())["data"]
        self.assertEqual(d_all["enabled_count"], expected_total)
        self.assertEqual(d_all["disabled_llm_tools"], [])

        # 5. Verify MapCompanionPlugin live context sync + runtime guard
        import main as plugin_main

        ctx_events: list[tuple[str, str]] = []

        class _FakeCtx:
            def register_web_api(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def activate_llm_tool_async(self, name: str) -> None:
                ctx_events.append(("activate", name))

            async def deactivate_llm_tool_async(self, name: str) -> None:
                ctx_events.append(("deactivate", name))

        fake_host_cfg: dict[str, Any] = {"disabled_llm_tools": ["map_world_edit"]}
        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=str(self.tmp_dir / "p_data")):
            plugin = plugin_main.MapCompanionPlugin(context=_FakeCtx(), config=fake_host_cfg)
        try:
            await plugin._sync_all_llm_tools()
            self.assertIn(("deactivate", "map_world_edit"), ctx_events)
            self.assertIn(("activate", "map_room_studio"), ctx_events)

            from types import SimpleNamespace
            dummy_ev = SimpleNamespace(message_str="", plain_result=lambda text: text, is_private_chat=lambda: True, is_admin=lambda: True)
            # Disabled tool returns clear disabled message instead of executing
            blocked_msg = await plugin.map_create_world(dummy_ev, "建一座山谷小镇")
            self.assertIn("已", blocked_msg)
            self.assertIn("关闭", blocked_msg)

            # Re-enable and invoke new wish-fulfillment tools cleanly
            await plugin.service.toggle_skill_tools({"tool_name": "map_world_edit", "enabled": True})
            out_itin = await plugin.map_plan_itinerary(dummy_ev, "[]")
            self.assertTrue("行程" in out_itin or "站" in out_itin)
            out_move = await plugin.map_move_to_place(dummy_ev, place_name="咖啡")
            self.assertTrue("出发" in out_move or "已" in out_move)
        finally:
            plugin.service.close()

    async def test_itinerary_cancel_rejects_malformed_stale_and_ambiguous_targets(self) -> None:
        from types import SimpleNamespace
        import main
        from bridges.mcp_http import _dispatch_tool_call
        from transport.http_core import RouterContext
        from transport.http_router import shared_handler, spec_for_handler

        rid, world, _, place = self.svc.resolve_active_context()
        storage = self.svc.storage
        storage.replace_planned_itinerary_legs(world.world_id, rid, [
            {"id": f"leg{i}", "place_id": place.place_id, "title": f"stop{i}"} for i in range(3)
        ])
        target = {"role_id": rid, "world_id": world.world_id}
        original = self.svc.get_itinerary(**target)
        clear = {**target, "action": "all", "plan_revision": original["plan_revision"]}
        path = "/api/itinerary/cancel"

        async def dashboard(raw):
            request = SimpleNamespace(method="POST", get_json=lambda **kw: json.loads(raw))
            with patch("main._active_dashboard_request", return_value=request):
                req = main.MapCompanionPlugin._build_dashboard_request(None)
                handler = shared_handler(spec_for_handler("itinerary_cancel", dashboard=True))
                result = await handler(RouterContext(self.web_server), req)
                return main._to_dashboard_response(result)

        async def mcp(raw):
            return await _dispatch_tool_call(self.svc, "map_room_studio", {
                "action": "plan_itinerary", "params_json": raw,
            })

        before = storage.write_revision, self.svc.sse_hub.latest_seq
        for raw in ("", " ", "{", "[]", "null", "false", '{"leg_id":', "{}", json.dumps(target),
                    json.dumps({**clear, "leg_id": "leg0"}), json.dumps({**clear, "all": "true"}),
                    json.dumps({**clear, "role_id": "other"}), json.dumps({**clear, "plan_revision": "stale"}),
                    json.dumps({**target, "leg_id": "leg0", "id": "leg1"})):
            assert (await self.client.post(path, data=raw, headers={"Content-Type": "application/json"})).status == 400
            assert (await dashboard(raw))["status"] == "error"
        for raw in ("[]", "{", '{"clear_only":"true"}', '{"clear_only":true}', '{"clear_only":true,"leg_id":"leg0"}'):
            assert (await mcp(raw))["isError"]
        assert before == (storage.write_revision, self.svc.sse_hub.latest_seq)
        assert self.svc.get_itinerary(**target)["plan_revision"] == original["plan_revision"]
        one = await dashboard(json.dumps({**target, "leg_id": "leg0"}))
        assert one["data"]["cancelled"] == 1
        after = storage.write_revision, self.svc.sse_hub.latest_seq
        assert (await dashboard(json.dumps({**target, "leg_id": "leg0"})))["data"]["cancelled"] == 0
        assert (await self.client.post(path, json=clear)).status == 400
        assert after == (storage.write_revision, self.svc.sse_hub.latest_seq)
        assert not (await mcp(json.dumps({**target, "leg_id": "leg1"})))["isError"]
        current = self.svc.get_itinerary(**target)
        assert current["cancelable_count"] == 1
        clear["plan_revision"] = current["plan_revision"]
        assert (await dashboard(json.dumps(clear)))["data"]["cancelled"] == 1
        assert self.svc.get_itinerary(**target)["cancelable_count"] == 0

    async def test_daily_plan_keeps_manual_host_and_other_dates_and_retries_after_quiet_hours(self) -> None:
        svc = self.svc
        rid, world, _, here = svc.resolve_active_context()
        target = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != here.place_id)
        quiet = datetime(2026, 12, 15, 17, 10, tzinfo=timezone.utc)
        daytime = quiet + timedelta(hours=9)
        scope = {"role_id": rid, "world_id": world.world_id}
        plan = svc.plan_autonomous_itinerary
        with patch.object(svc, "_resolve_role_display_timezone", return_value="Asia/Shanghai"):
            early = await plan(**scope, now_utc=quiet, snapshot_override={})
            self.assertFalse(early["planned"])
            again = await plan(**scope, now_utc=quiet+timedelta(seconds=1), snapshot_override={})
            self.assertEqual(again["reason"], "retry_later")
            with patch.object(svc, "_generate_plan", wraps=svc._generate_plan) as generate:
                results = await asyncio.gather(*(plan(**scope, now_utc=daytime, snapshot_override={}) for _ in range(6)))
                self.assertEqual(generate.await_count, 1)
                self.assertEqual(sum(r["planned"] for r in results), 1)
            for kind, day, lid in (("user_queue", 0, "manual"), ("companion_schedule", 0, "host"),
                                   ("autonomous_daily", 1, "tomorrow"), ("user_queue", -3, "old")):
                svc.storage.upsert_itinerary_leg({
                    **scope, "id": lid, "place_id": target.place_id, "source": kind,
                    "planned_depart_at": (daytime + timedelta(days=day)).isoformat(),
                    "status": "completed" if day < 0 else "planned",
                })
            before = svc.get_itinerary(**scope, now_utc=daytime)
            self.assertEqual(before["local_date"], "2026-12-16")
            self.assertEqual([x["id"] for x in before["tomorrow"]], ["tomorrow"])
            self.assertNotIn("old", [x["id"] for x in before["legs"]])
            self.assertEqual(before["timezone"], "Asia/Shanghai")
            for bad in ([], "invalid", [{"place_id": here.place_id}, {"place_id": "gone"}]):
                with self.assertRaises(ValueError):
                    await svc.plan_itinerary({**scope, "legs": bad})
            previous = before["plan_revision"]
            with patch.object(svc.storage, "save_daily_plan_state", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    await plan(**scope, now_utc=daytime, snapshot_override={}, force=True, plan_revision=previous)
            self.assertEqual(svc.get_itinerary(**scope, now_utc=daytime)["plan_revision"], previous)
            result = await plan(**scope, now_utc=daytime, snapshot_override={}, force=True, plan_revision=previous)
            self.assertTrue(result["planned"])
            self.assertEqual(result["preserved"], 3)
            with self.assertRaises(ValueError):
                await plan(**scope, now_utc=daytime, snapshot_override={}, force=True, plan_revision=previous)
            for leg_id in ("manual", "host", "tomorrow"):
                self.assertEqual(svc.storage.get_itinerary_leg(leg_id)["status"], "planned")
            after = await plan(**scope, now_utc=daytime, snapshot_override={}, force=True)
            self.assertFalse(after["planned"])
            self.assertEqual(after["added"], 0)
            overnight = await plan(**scope, now_utc=quiet-timedelta(hours=2), snapshot_override={}, force=True, preview=True)
            self.assertTrue(overnight["suggestions"][0]["planned_depart_at"].startswith("2026-12-16T01:00:00"))
            folder = self.tmp_dir / "daily-restart"
            svc.storage.backup_to(folder / "world.sqlite3")
            restored = MapCompanionService(data_dir=folder, config={"enable_online_routing": False},
                                           offline_weather_only=True)
            try:
                with patch.object(restored, "_resolve_role_display_timezone", return_value="Asia/Shanghai"):
                    restored.storage.cancel_itinerary_legs(world.world_id, rid)
                    res = await restored.plan_autonomous_itinerary(**scope, now_utc=daytime, snapshot_override={})
                    self.assertFalse(res["planned"])
                    self.assertEqual(res["reason"], "already_planned")
                    await restored.plan_itinerary({**scope, "legs": [{"place_id": here.place_id}], "source": "user_queue"})
                    initial = restored.get_itinerary(**scope, now_utc=daytime)["plan_revision"]
                    original = restored._generate_plan

                    async def concurrent_edit(*args, **kwargs):
                        batch = await original(*args, **kwargs)
                        await restored.plan_itinerary({**scope, "legs": [{"place_id": target.place_id}]})
                        return batch

                    with patch.object(restored, "_generate_plan", side_effect=concurrent_edit):
                        with self.assertRaises(ValueError):
                            await restored.plan_autonomous_itinerary(
                                **scope, now_utc=daytime, force=True, plan_revision=initial, snapshot_override={},
                            )
                    self.assertEqual(restored.get_itinerary(**scope)["cancelable_count"], 2)
            finally:
                restored.close()

    async def test_suggestions_and_append_confirmations_never_replace_other_plans(self) -> None:
        rid, world, _, here = self.svc.resolve_active_context()
        plan = self.svc.plan_itinerary
        target = {"role_id": rid, "world_id": world.world_id}
        first = self.svc.get_itinerary(**target)
        request = {**target, "action": "append", "plan_revision": first["plan_revision"], "request_id": "add",
                   "legs": [{"place_id": here.place_id, "title": "manual"}], "source": "user_queue"}
        inserted = await plan(request)
        self.assertEqual(inserted["added"], 1)
        replay = await plan(request)
        self.assertTrue(replay["deduplicated"])
        self.assertFalse(replay["planned"])
        self.assertEqual(replay["added"], 0)
        proposal = await plan({**target, "action": "suggest"})
        self.assertEqual(proposal["plan_revision"], replay["plan_revision"])
        self.assertFalse(proposal["planned"])
        with self.assertRaises(ValueError):
            await plan({**target, "action": "plan_today", "plan_revision": first["plan_revision"]})
        with self.assertRaises(ValueError):
            await plan({**request, "request_id": "new"})
        self.assertEqual(self.svc.get_itinerary(**target)["cancelable_count"], 1)
        self.assertEqual((await self.client.post("/api/itinerary/plan", data=b"{")).status, 400)
        self.assertEqual((await self.client.get("/api/itinerary?scope=group")).status, 403)

    async def test_exact_departure_and_cancelled_or_expired_schedule_never_resurrects(self) -> None:
        svc = self.svc
        svc.config["enable_online_routing"] = False
        rid, world, _, here = svc.resolve_active_context()
        target = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != here.place_id)
        now = datetime.now(timezone.utc)
        item = dict(id="outing", title="短时活动", place_id=target.place_id, outing_kind="cafe",
                    start_at=(now - timedelta(minutes=1)).isoformat(), duration_minutes=5)
        receipt = svc.commit_schedule_items(rid, [item], now_utc=now)
        self.assertTrue(receipt["accepted"])
        leg = receipt["legs"][0]
        count = len(svc.storage.list_journey_logs(world.world_id))
        ticket = {"action": "start_leg", "role_id": rid, "world_id": world.world_id, "leg_id": leg["id"],
                  "plan_revision": svc.get_itinerary()["plan_revision"]}
        for stale in (dict(leg_id="gone"), dict(plan_revision="old"), dict(to_place_id=here.place_id)):
            self.assertEqual((await self.client.post("/api/travel/start", json={**ticket, **stale})).status, 400)
        with patch.object(svc.storage, "upsert_presence", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                await svc.start_travel(ticket)
        self.assertEqual(svc.storage.get_itinerary_leg(leg["id"])["status"], "planned")
        self.assertFalse(svc.storage.get_presence(rid).transit)
        expired = await svc.advance_itinerary(
            now_utc=now + timedelta(minutes=10), auto_plan_if_empty=False, snapshot_override={},
        )
        self.assertFalse(expired["advanced"])
        self.assertEqual(svc.storage.get_itinerary_leg(leg["id"])["status"], "skipped")
        self.assertEqual(len(svc.storage.list_journey_logs(world.world_id)), count)

        item["id"] = "next"
        svc.commit_schedule_items(rid, [item], now_utc=now)
        ticket.update(leg_id="next", plan_revision=svc.get_itinerary()["plan_revision"])
        reply = await self.client.post("/api/travel/start", json=ticket)
        self.assertEqual(reply.status, 200)
        data = (await reply.json())["data"]
        self.assertEqual(data["leg_id"], "next")
        self.assertEqual(data["presence"]["transit"]["itinerary_leg_id"], "next")
        moving = svc.storage.get_presence(rid)
        self.assertTrue(moving.transit["journey_id"])
        self.assertEqual(svc.storage.get_itinerary_leg("next")["status"], "departed")
        svc.cancel_itinerary({"leg_id": "next", "world_id": world.world_id, "role_id": rid})
        svc._complete_arrival_sync(world, moving)
        self.assertEqual(svc.storage.get_itinerary_leg("next")["status"], "cancelled")
        self.assertEqual(svc.storage.get_presence(rid).current_place_id, here.place_id)
        self.assertEqual(len(svc.storage.list_journey_logs(world.world_id)), count)

    async def test_active_host_event_links_one_journey_and_arrives_after_reopening(self) -> None:
        svc = self.svc
        rid, world, _, here = svc.resolve_active_context()
        target = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != here.place_id)
        now = datetime.now(timezone.utc)
        item = dict(id="event-A", title="安静阅读", place_id=target.place_id, outing_kind="cafe",
                    start_at=(now - timedelta(minutes=1)).isoformat(), duration_minutes=180)
        metadata = dict(calendar_date=now.date().isoformat(), calendar_timezone="UTC", calendar_complete=True,
                        calendar_revision=1, calendar_source="companion")
        receipt = svc.commit_schedule_items(rid, [item], calendar=metadata, now_utc=now)
        leg_id = receipt["legs"][0]["id"]
        state = {"active_calendar_item": item, **metadata}
        outcome = svc.reconcile_authoritative_host_presence(role_id=rid, snapshot=state, now_utc=now)
        self.assertTrue(outcome.get("commuting"), outcome)
        first = svc.storage.get_presence(rid).transit
        self.assertEqual(first["itinerary_leg_id"], leg_id)
        self.assertEqual(first["to_place_id"], target.place_id)
        self.assertEqual(svc.storage.get_itinerary_leg(leg_id)["status"], "departed")
        svc.reconcile_authoritative_host_presence(role_id=rid, snapshot=state, now_utc=now)
        self.assertEqual(svc.storage.get_presence(rid).transit["journey_id"], first["journey_id"])
        folder = self.tmp_dir / "copy"
        svc.storage.backup_to(folder / "world.sqlite3")
        restored = MapCompanionService(data_dir=folder, config={"enable_online_routing": False}, offline_weather_only=True)
        try:
            await restored.arrive_travel({"role_id": rid, "world_id": world.world_id})
            arrived = restored.storage.get_itinerary_leg(leg_id)
            self.assertEqual(arrived["status"], "arrived")
            self.assertTrue(arrived["arrived_at"])
            self.assertEqual(arrived["activity_ends_at"], receipt["legs"][0]["activity_ends_at"])
        finally:
            restored.close()
        stale = svc.storage.get_presence(rid)
        cancelled = svc.commit_schedule_items(rid, [], calendar={**metadata, "calendar_revision": 2})
        self.assertEqual(cancelled["cancelled"], 1)
        svc._complete_arrival_sync(world, stale)
        self.assertFalse(svc.storage.get_presence(rid).transit)
        self.assertEqual(svc.storage.get_itinerary_leg(leg_id)["status"], "cancelled")
        self.assertFalse(svc.reconcile_authoritative_host_presence(role_id=rid, snapshot=state, now_utc=now)["updated"])

    async def test_item10_12_itinerary_planning_real_commute_tick_and_nonblocking_gps(self) -> None:
        # 1. commit_schedule_items persists executable itinerary_legs, NOT false past JourneyLogs!
        _, world, _, _ = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        self.assertGreaterEqual(len(places), 3)
        non_home = [p for p in places if p.place_id != places[0].place_id]
        logs_before = len(self.svc.storage.list_journey_logs(world.world_id))

        future_iso = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
        commit_res = self.svc.commit_schedule_items(
            world.role_id,
            [
                {"title": "咖啡馆看书", "place_id": non_home[0].place_id, "start": future_iso, "minutes": 40, "transit_mode": "walk"},
                {"title": "咖啡馆看书", "place_id": non_home[0].place_id, "start": future_iso, "minutes": 40, "transit_mode": "walk"},
            ],
        )
        self.assertTrue(commit_res["accepted"])
        self.assertEqual(commit_res["deduplicated"], 1)
        self.assertEqual(commit_res["planned_legs"], 1)
        self.assertEqual(len(self.svc.storage.list_journey_logs(world.world_id)), logs_before)

        # 2. Autonomous daily planner synthesizes 2-4 natural stops & respects adverse weather/sleep
        rainy = WeatherInfo(
            code="rain",
            condition="中雨",
            temperature_c=14.0,
            humidity_pct=88,
            wind_kph=22.0,
        )
        auto_legs = synthesize_autonomous_daily_itinerary(
            world_id=world.world_id,
            role_id=world.role_id,
            places=places,
            indoor_spaces=self.svc.storage.list_indoor_spaces(world.world_id),
            current_place=places[0],
            local_hour=10,
            weather=rainy,
            mood={"mood": "happy", "mood_label": "轻快"},
            companion_snapshot={"is_sleeping": False},
        )
        self.assertGreaterEqual(len(auto_legs), 2)
        self.assertLessEqual(len(auto_legs), 4)

        sleep_legs = synthesize_autonomous_daily_itinerary(
            world_id=world.world_id,
            role_id=world.role_id,
            places=places,
            indoor_spaces=self.svc.storage.list_indoor_spaces(world.world_id),
            current_place=places[0],
            local_hour=1,
            companion_snapshot={"is_sleeping": True},
        )
        self.assertEqual(sleep_legs, [])

        # 3. Itinerary REST APIs: plan -> get -> cancel
        r_plan = await self.client.post("/api/itinerary/plan", json={})
        self.assertEqual(r_plan.status, 200)
        d_plan = (await r_plan.json())["data"]
        self.assertTrue(d_plan["planned"])
        self.assertGreaterEqual(len(d_plan["legs"]), 2)

        r_get = await self.client.get("/api/itinerary")
        self.assertEqual(r_get.status, 200)
        current = (await r_get.json())["data"]
        self.assertGreaterEqual(len(current["legs"]), 2)

        r_cancel = await self.client.post("/api/itinerary/cancel", json={})
        self.assertEqual(r_cancel.status, 400)
        r_cancel = await self.client.post("/api/itinerary/cancel", json={
            "role_id": current["role_id"], "world_id": current["world_id"],
            "plan_revision": current["plan_revision"], "action": "all",
        })
        self.assertEqual(r_cancel.status, 200)
        self.assertGreaterEqual((await r_cancel.json())["data"]["cancelled"], 1)

        # 4. Due itinerary leg executed by tick() starts REAL commute (state=="commuting", NO teleport!)
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
        self.svc.storage.replace_planned_itinerary_legs(
            world.world_id,
            world.role_id,
            [
                {
                    "id": "leg_due_1",
                    "place_id": non_home[0].place_id,
                    "title": "去下一站逛逛",
                    "transit_mode": "walk",
                    "planned_depart_at": past_iso,
                    "dwell_minutes": 40,
                    "source": "autonomous_daily",
                }
            ],
        )
        progressed = await self.svc.tick()
        self.assertGreaterEqual(progressed, 1)
        pres = self.svc.storage.get_presence(world.role_id)
        self.assertIsNotNone(pres)
        self.assertEqual(pres.state, "commuting", "tick() MUST start a real commute, never teleport!")
        self.assertIsNotNone(pres.transit)
        self.assertEqual(pres.transit.get("to_place_id"), non_home[0].place_id)
        self.assertEqual(pres.transit.get("itinerary_leg_id"), "leg_due_1")
        leg_after = self.svc.storage.get_itinerary_leg("leg_due_1")
        self.assertEqual(leg_after["status"], "departed")
        await asyncio.sleep(0)
        self.assertTrue(any(n.get("action") == "itinerary_departed" for n in self.presence_notifications))

        # Complete arrival -> leg becomes arrived + proactive candidate emitted!
        await self.svc.arrive_travel({"role_id": world.role_id, "world_id": world.world_id})
        leg_arrived = self.svc.storage.get_itinerary_leg("leg_due_1")
        self.assertEqual(leg_arrived["status"], "arrived")
        cands = self.svc.storage.poll_proactive_candidates(world.role_id)
        self.assertTrue(any(c.event_type in ("itinerary_departed", "itinerary_arrived", "first_visit") for c in cands))

        # 5. Non-blocking update_user_device_context: NEVER calls blocking probe_proxy_sync()!
        def _slow_probe(*args: Any, **kwargs: Any) -> bool:
            time.sleep(5.0)
            return False

        with patch.object(self.svc.geo_gateway, "probe_proxy_sync", side_effect=_slow_probe):
            t0 = time.monotonic()
            gps_res = self.svc.update_user_device_context(
                {
                    "available": True,
                    "location": {
                        "available": True,
                        "lat": 31.2304,
                        "lng": 121.4737,
                        "city": "上海",
                        "address_precision": "district",
                    },
                }
            )
            elapsed = time.monotonic() - t0
            self.assertTrue(gps_res["accepted"])
            self.assertLess(elapsed, 0.5, f"update_user_device_context blocked for {elapsed:.2f}s!")


if __name__ == "__main__":
    unittest.main()
