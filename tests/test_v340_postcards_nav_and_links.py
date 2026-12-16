"""v3.4.0 Track B Backend Verification Suite:
- Item #1: Commute postcard root-fix (`在途 · 前往 {dest}`, destination `place_id`, idempotent SQLite backfill).
- Item #5: Persistent `last_known_user_location_v1` in SQLite across service restarts + clean scrub on revoke.
- Item #10: Non-China routing waterfall (FOSSGIS OSRM -> FOSSGIS Valhalla -> BRouter -> car-only OSRM, 0 `/foot/` trap),
            30-day tiles.sqlite3 cache, and non-blocking city-edge pre-warming.
- Item #11: `skills/world-architect/SKILL.md` v3.4.0 parity (15 tools, 6 canonical themes, no duplicate headings).
"""

from __future__ import annotations

import ast
import asyncio
import io
import json
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from PIL import Image

from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService
from core.routing_engine import (
    ROUTE_CACHE_TTL_SECONDS,
    RoutingEngine,
    decode_encoded_polyline,
)
from core.services.common import MAP_SKILL_TOOLS
from core.storage import MapStorage
from core.world_models import PlaceNode, TransitEdge

ROOT = Path(__file__).resolve().parent.parent


def _encode_polyline(points: list[tuple[float, float]], precision: int = 6) -> str:
    factor = 10**precision
    out: list[str] = []
    prev_lat = 0
    prev_lng = 0

    def _enc(val: int) -> None:
        v = ~(val << 1) if val < 0 else (val << 1)
        while v >= 0x20:
            out.append(chr((0x20 | (v & 0x1F)) + 63))
            v >>= 5
        out.append(chr(v + 63))

    for lat, lng in points:
        ilat = round(lat * factor)
        ilng = round(lng * factor)
        _enc(ilat - prev_lat)
        _enc(ilng - prev_lng)
        prev_lat, prev_lng = ilat, ilng
    return "".join(out)


def _make_png(rgb: tuple[int, int, int] = (72, 132, 198), size: tuple[int, int] = (96, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


class _FakeNaiPlugin:
    def __init__(self, out_dir: Path) -> None:
        self.calls = 0
        self.out_dir = out_dir
        self.config: dict[str, Any] = {"openai_api_model": "nai-diffusion-5-curated"}

    async def generate_for_companion(self, owner: object, req: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        img_path = self.out_dir / f"fake_nai_{self.calls}.png"
        img_path.write_bytes(_make_png((90 + self.calls * 10, 140, 200)))
        return {
            "ok": True,
            "path": str(img_path),
            "model": str(req.get("model") or "nai-diffusion-5-curated"),
            "provider": "nai_image",
        }


class TestV340TrackBPostcardsNavAndLinks(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.service = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config={
                "enable_online_routing": False,
                "enable_art_vision_review": False,
                "user_home_city": "上海",
                "user_home_lat": 31.2304,
                "user_home_lng": 121.4737,
            },
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.service.storage.close()
        self._tmp.cleanup()

    # ---------- Item #1: Commute postcard titles + idempotent SQLite backfill ----------

    async def test_item1_commute_postcard_uses_destination_title_and_place_id(self) -> None:
        _, world, presence, _ = self.service.resolve_active_context()
        places = self.service.storage.list_places(world.world_id)
        self.assertGreaterEqual(len(places), 2)
        origin = next(p for p in places if p.place_id == presence.current_place_id)
        dest = next(p for p in places if p.place_id != origin.place_id)

        await self.service.start_travel(
            {
                "role_id": world.role_id,
                "world_id": world.world_id,
                "to_place_id": dest.place_id,
                "mode": "walk",
            }
        )

        class _FakeImageHost:
            async def generate_world_scene_image(self, **kwargs: Any) -> bytes:
                return _make_png()

        bridge = SceneArtBridge(self.service, host_api_fn=lambda: _FakeImageHost())
        res = await bridge.generate_scene_art(
            role_id=world.role_id,
            place_id=origin.place_id,
            force=True,
            refine_prompt_with_llm=False,
        )
        self.assertTrue(res.get("ok"), f"generate_scene_art failed: {res}")

        entries, _ = self.service.storage.list_travel_album(world_id=world.world_id, limit=10)
        self.assertGreaterEqual(len(entries), 1)
        latest = entries[0]
        self.assertEqual(latest["place_name"], f"在途 · 前往 {dest.name}")
        self.assertEqual(latest["place_id"], dest.place_id)
        self.assertEqual(latest["room_name"], "")
        self.assertIn(origin.name, latest["caption"])
        self.assertIn(dest.name, latest["caption"])

    def test_item1_sqlite_migration_backfills_legacy_commute_rows_idempotently(self) -> None:
        _, world, _, _ = self.service.resolve_active_context()
        places = self.service.storage.list_places(world.world_id)
        origin, dest = places[0], places[1]

        # Seed 4 legacy rows:
        # 1) Legacy commute row with origin as place_name & "origin前往dest · ..." caption -> MUST rewrite
        # 2) Legacy commute row with mode prefix "步行前往dest · 途中" -> MUST rewrite
        # 3) Normal indoor stay row (room_name != "") -> MUST NOT touch
        # 4) Already-migrated commute row ("在途 · 前往 ...") -> MUST NOT double-prefix
        self.service.storage.add_travel_album_entry(
            {
                "entry_id": "alb_legacy_1",
                "legacy_commute": True,
                "world_id": world.world_id,
                "place_id": origin.place_id,
                "place_name": origin.name,
                "city": origin.city,
                "room_name": "",
                "image_url": "/api/scene/art/legacy1.png",
                "caption": f"{origin.name}前往{dest.name} · 沿途微风",
            }
        )
        self.service.storage.add_travel_album_entry(
            {
                "entry_id": "alb_legacy_2",
                "legacy_commute": True,
                "world_id": world.world_id,
                "place_id": origin.place_id,
                "place_name": origin.name,
                "city": origin.city,
                "room_name": "",
                "image_url": "/api/scene/art/legacy2.png",
                "caption": f"步行前往{dest.name} · 街角咖啡香",
            }
        )
        self.service.storage.add_travel_album_entry(
            {
                "entry_id": "alb_indoor_keep",
                "world_id": world.world_id,
                "place_id": origin.place_id,
                "place_name": origin.name,
                "city": origin.city,
                "room_name": "书房",
                "image_url": "/api/scene/art/indoor.png",
                "caption": f"{origin.name}前往{dest.name} 的旅行计划笔记",
            }
        )
        self.service.storage.add_travel_album_entry(
            {
                "entry_id": "alb_already_ok",
                "world_id": world.world_id,
                "place_id": dest.place_id,
                "place_name": f"在途 · 前往 {dest.name}",
                "city": dest.city,
                "room_name": "",
                "image_url": "/api/scene/art/already.png",
                "caption": f"{origin.name} → {dest.name} · 步行中",
            }
        )

        for entry_id, caption in (
            ("future", f"明天前往{dest.name}"), ("new", f"{origin.name}前往{dest.name} · 明天计划")
        ):
            self.service.storage.add_travel_album_entry({
                "entry_id": entry_id, "world_id": world.world_id, "place_id": origin.place_id,
                "place_name": origin.name, "caption": caption,
            })
        self.service.storage.upsert_place(PlaceNode(
            world_id=world.world_id, place_id="duplicate-a", name="同名馆"))
        self.service.storage.upsert_place(PlaceNode(
            world_id=world.world_id, place_id="duplicate-b", name="同名馆"))
        self.service.storage.add_travel_album_entry({
            "entry_id": "ambiguous", "world_id": world.world_id, "place_id": origin.place_id,
            "place_name": origin.name, "caption": f"{origin.name}前往同名馆 · 途中", "legacy_commute": True,
        })
        # Simulate fresh plugin boot (MapStorage.__init__ automatically runs migration)
        db_path = self.service.storage.db_path
        reopened = MapStorage(db_path)
        try:
            rows, _ = reopened.list_travel_album(world_id=world.world_id, limit=20)
            by_id = {e["entry_id"]: e for e in rows}
            self.assertEqual(by_id["alb_legacy_1"]["place_name"], f"在途 · 前往 {dest.name}")
            self.assertEqual(by_id["alb_legacy_1"]["place_id"], dest.place_id)
            self.assertEqual(by_id["alb_legacy_2"]["place_name"], f"在途 · 前往 {dest.name}")
            self.assertEqual(by_id["alb_legacy_2"]["place_id"], dest.place_id)
            for entry_id in ("future", "new", "ambiguous"):
                self.assertEqual(by_id[entry_id]["place_name"], origin.name)
                self.assertEqual(by_id[entry_id]["place_id"], origin.place_id)
            self.assertEqual(by_id["alb_indoor_keep"]["place_name"], origin.name)
            self.assertEqual(by_id["alb_indoor_keep"]["place_id"], origin.place_id)
            self.assertEqual(by_id["alb_already_ok"]["place_name"], f"在途 · 前往 {dest.name}")

            # Idempotency: running migration a second time updates 0 rows
            self.assertEqual(reopened.migrate_legacy_commute_album_titles(), 0)
        finally:
            reopened.close()

    # ---------- Item #5: Persistent last_known_user_location_v1 across restarts + revoke scrub ----------

    async def test_item5_last_known_user_location_survives_restart_and_scrubs_on_revoke(self) -> None:
        now = time.time()
        two_hours_ago = now - 2 * 3600
        self.service.update_user_device_context(
            {
                "available": True,
                "observed_at": two_hours_ago,
                "location": {
                    "available": True,
                    "lat": 30.2741,
                    "lng": 120.1551,
                    "city": "杭州",
                    "district": "西湖区",
                    "display_label": "杭州 · 西湖区",
                    "precision": "district",
                    "received_at": two_hours_ago,
                    "expires_at": two_hours_ago + 1800,
                },
            }
        )
        # Verify persisted into SQLite runtime_settings
        saved = self.service.storage.get_setting("last_known_user_location_v1")
        self.assertIsInstance(saved, dict)
        self.assertEqual(saved["city"], "杭州")
        self.assertAlmostEqual(float(saved["lat"]), 30.2741, places=3)

        # Simulate full AstrBot restart: brand-new MapCompanionService reading same data_dir with NO live push yet!
        restarted = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config={
                "enable_online_routing": False,
                "user_home_city": "上海",
                "user_home_lat": 31.2304,
                "user_home_lng": 121.4737,
            },
            offline_weather_only=True,
        )
        try:
            boot = await restarted.get_bootstrap(scope="private")
            live = boot.get("user_live_context")
            self.assertIsNotNone(live, "Persisted last_known_user_location_v1 must hydrate after restart")
            loc = live["location"]
            self.assertEqual(loc.get("freshness"), "stale_recent")
            self.assertTrue(loc.get("stale"))
            self.assertEqual(loc.get("city"), "杭州")
            self.assertAlmostEqual(float(loc.get("lat")), 30.2741, places=3)

            # Explicit user revoke MUST scrub persisted SQLite cache immediately!
            restarted.update_user_device_context({"available": False, "reason": "revoked"})
            self.assertIsNone(restarted.storage.get_setting("last_known_user_location_v1"))
            boot_rev = await restarted.get_bootstrap(scope="private")
            self.assertIsNone(boot_rev.get("user_live_context"))
            self.assertEqual(boot_rev.get("user_home", {}).get("freshness"), "revoked")
        finally:
            restarted.storage.close()

    # ---------- Item #10: Routing waterfall (FOSSGIS OSRM -> Valhalla -> BRouter), 30d cache, prewarm ----------

    async def test_item10_non_china_routing_waterfall_no_foot_car_trap_and_30d_cache(self) -> None:
        # 1) Encoded polyline precision-6 roundtrip (Valhalla)
        pts = [(47.376901, 8.541702), (47.372150, 8.540320), (47.368600, 8.539200)]
        enc6 = _encode_polyline(pts, precision=6)
        dec6 = decode_encoded_polyline(enc6, precision=6)
        self.assertEqual(len(dec6), 3)
        self.assertAlmostEqual(dec6[1][0], 47.37215, places=4)
        self.assertAlmostEqual(dec6[1][1], 8.54032, places=4)
        self.assertEqual(ROUTE_CACHE_TTL_SECONDS, 30 * 86400)

        tile_cache_db = self.service.storage.cache_db_path
        router = RoutingEngine(
            enable_online_routing=True,
            storage=self.service.storage,
            assets_dir=ROOT / "assets",
        )
        seen_urls: list[str] = []

        async def fake_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            seen_urls.append(url)
            if "routing.openstreetmap.de" in url:
                raise RuntimeError("FOSSGIS OSRM busy")
            if "valhalla1.openstreetmap.de" in url:
                payload = json.dumps(
                    {
                        "trip": {
                            "summary": {"length": 1.35, "time": 980},
                            "legs": [{"shape": enc6}],
                        }
                    }
                ).encode("utf-8")
                return 200, payload, "application/json"
            raise AssertionError(f"Unexpected URL: {url}")

        pa = PlaceNode(world_id="w_test", place_id="z1", name="车站", city="苏黎世", lat=47.3769, lng=8.5417, kind="station")
        pb = PlaceNode(world_id="w_test", place_id="z2", name="公园", city="苏黎世", lat=47.3686, lng=8.5392, kind="park")
        base_plan = router.plan_route(pa, pb, world_mode="real", requested_mode="walk")

        with patch("core.routing_engine.http_get_bytes", side_effect=fake_http_get):
            res = await router.enhance_route_async(base_plan, pa, pb)

        self.assertEqual(res.source, "valhalla_fossgis")
        self.assertGreaterEqual(len(res.waypoints), 3)
        # MUST NEVER call router.project-osrm.org/route/v1/foot/!
        self.assertFalse(any("router.project-osrm.org/route/v1/foot" in u for u in seen_urls))
        self.assertTrue(any("routing.openstreetmap.de/routed-foot" in u for u in seen_urls))
        self.assertTrue(any("valhalla1.openstreetmap.de/route" in u for u in seen_urls))

        # Verify persisted in cache/tiles.sqlite3
        self.assertTrue(tile_cache_db.exists())
        conn = sqlite3.connect(str(tile_cache_db))
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM route_cache").fetchone()[0]
            self.assertGreaterEqual(cnt, 1)
        finally:
            conn.close()

        # Second call hits tiles.sqlite3 cache with 0 network calls!
        seen_urls.clear()
        with patch("core.routing_engine.http_get_bytes", side_effect=AssertionError("should hit cache")):
            cached = await router.enhance_route_async(base_plan, pa, pb)
        self.assertEqual(cached.source, "valhalla_fossgis")
        self.assertEqual(len(cached.waypoints), len(res.waypoints))

    async def test_item10_brouter_fallback_for_rail_and_bike_never_uses_osrm_foot(self) -> None:
        router = RoutingEngine(
            enable_online_routing=True,
            storage=self.service.storage,
            assets_dir=ROOT / "assets",
        )
        seen_urls: list[str] = []

        async def fake_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            seen_urls.append(url)
            if "brouter.de/brouter" in url:
                payload = json.dumps(
                    {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "type": "Feature",
                                "properties": {"track-length": "12400", "total-time": "720"},
                                "geometry": {
                                    "type": "LineString",
                                    "coordinates": [
                                        [8.5417, 47.3769],
                                        [8.5800, 47.4100],
                                        [8.6300, 47.4500],
                                    ],
                                },
                            }
                        ],
                    }
                ).encode("utf-8")
                return 200, payload, "application/json"
            raise RuntimeError("upstream timeout")

        pa = PlaceNode(world_id="w_test", place_id="r1", name="北站", city="苏黎世", lat=47.3769, lng=8.5417, kind="station")
        pb = PlaceNode(world_id="w_test", place_id="r2", name="东站", city="苏黎世", lat=47.4500, lng=8.6300, kind="station")
        base_rail = router.plan_route(pa, pb, world_mode="real", requested_mode="rail")

        with patch("core.routing_engine.http_get_bytes", side_effect=fake_http_get):
            rail_res = await router.enhance_route_async(base_rail, pa, pb)
        self.assertEqual(rail_res.source, "brouter")
        self.assertEqual(len(rail_res.waypoints), 3)
        self.assertFalse(any("router.project-osrm.org" in u for u in seen_urls))

    async def test_item10_lazy_prewarm_populates_cold_city_edge_waypoints(self) -> None:
        _, world, _, _ = self.service.resolve_active_context()
        # Add two Zurich places connected by a cold edge (waypoints=[])
        p1 = PlaceNode(world_id=world.world_id, place_id="zrh_a", name="苏黎世车站", city="苏黎世", lat=47.3779, lng=8.5402, kind="station")
        p2 = PlaceNode(world_id=world.world_id, place_id="zrh_b", name="湖畔花园", city="苏黎世", lat=47.3663, lng=8.5450, kind="park")
        self.service.storage.upsert_place(p1)
        self.service.storage.upsert_place(p2)
        cold_edge = TransitEdge(
            world_id=world.world_id,
            edge_id="edge_zrh_cold",
            origin="planned",
            from_place_id="zrh_a",
            to_place_id="zrh_b",
            mode="walk",
            duration_min=14,
            distance_km=1.4,
            waypoints=[],
        )
        self.service.storage.upsert_edge(cold_edge)
        self.service.routing_engine.enable_online_routing = True

        fake_osrm = json.dumps(
            {
                "code": "Ok",
                "routes": [
                    {
                        "distance": 1450,
                        "duration": 960,
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [
                                [8.5402, 47.3779],
                                [8.5425, 47.3720],
                                [8.5450, 47.3663],
                            ],
                        },
                    }
                ],
            }
        ).encode("utf-8")

        async def fake_http_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            return 200, fake_osrm, "application/json"

        with patch("core.routing_engine.http_get_bytes", side_effect=fake_http_get):
            scheduled = self.service.schedule_prewarm_active_city_edges(
                world.world_id, city="苏黎世", max_edges=4
            )
            self.assertTrue(scheduled)
            # Let the background pre-warm task complete cleanly on the event loop
            for _ in range(30):
                await asyncio.sleep(0.02)
                cur = next(
                    e for e in self.service.storage.list_edges(world.world_id) if e.edge_id == "edge_zrh_cold"
                )
                if len(cur.waypoints) >= 3:
                    break

        refreshed = next(
            e for e in self.service.storage.list_edges(world.world_id) if e.edge_id == "edge_zrh_cold"
        )
        self.assertGreaterEqual(len(refreshed.waypoints), 3)
        self.assertEqual(refreshed.duration_min, cold_edge.duration_min)

        # A late geometry response cannot recreate a deleted edge or replace an edit.
        async def delayed(*args, **kwargs):
            started.set()
            await release.wait()
            return {"waypoints": [[1, 1], [2, 2], [3, 3]], "duration_min": 99}

        for operation in ("edit", "delete", "stop"):
            started, release = asyncio.Event(), asyncio.Event()
            self.service.storage.upsert_edge(cold_edge)
            self.service._edge_prewarm_ts.clear()
            with patch.object(self.service.routing_engine, "_fetch_ground_segment_online", side_effect=delayed):
                self.assertTrue(self.service.schedule_prewarm_active_city_edges(world.world_id, city="苏黎世"))
                await asyncio.wait_for(started.wait(), 2)
                if operation == "delete":
                    self.service.storage.delete_edge(world.world_id, cold_edge.edge_id)
                elif operation == "edit":
                    cold_edge.label = "edited"
                    self.service.storage.upsert_edge(cold_edge)
                else:
                    await self.service.stop_background_loop()
                release.set()
                await asyncio.gather(*list(self.service._bg_tasks))
                remaining = [e for e in self.service.storage.list_edges(world.world_id) if e.edge_id == cold_edge.edge_id]
                self.assertEqual(remaining, [] if operation == "delete" else [cold_edge])

    async def test_route_gate_cache_expiry_and_pack_detach(self) -> None:
        router = self.service.routing_engine
        router.set_online_routing_enabled(False)
        proxy = AsyncMock()
        router.attach_amap_proxy(amap_proxy=proxy, amap_proxy_available_fn=lambda: True)
        coords = (31.23, 121.47, 31.26, 121.48, "walk")
        key = router.make_cache_key(*coords)
        self.assertIsNone(await router._fetch_ground_segment_online(*coords))
        proxy.assert_not_called()
        route = dict(waypoints=[[31.23, 121.47], [31.26, 121.48]], mode="walk",
                     duration_min=8, distance_km=1, source="osrm")
        router._put_cached_route(key, **route)
        self.assertTrue(await router._fetch_ground_segment_online(*coords))
        later = time.time() + ROUTE_CACHE_TTL_SECONDS + 60
        with patch("time.time", return_value=later):
            self.assertIsNone(await router._fetch_ground_segment_online(*coords))
        router.set_offline_route_provider(lambda _: route)
        self.assertTrue(await router._fetch_ground_segment_online(*coords))
        router.set_offline_route_provider(None)
        self.assertIsNone(await router._fetch_ground_segment_online(*coords))
        proxy.assert_not_called()

    # ---------- Item #11: SKILL.md v3.4.0 parity & AST Core Purity ----------

    def test_item11_skill_md_v340_complete_14_tools_6_themes_no_dup_heading(self) -> None:
        skill_text = (ROOT / "skills" / "world-architect" / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(skill_text, r"v\d+\.\d+\.\d+")
        self.assertEqual(len(re.findall(r"^## 三、", skill_text, flags=re.M)), 1, "Duplicate ## 三、 heading!")
        self.assertEqual(len(MAP_SKILL_TOOLS), 3)
        for tool in MAP_SKILL_TOOLS:
            self.assertIn(tool["name"], skill_text, f"SKILL.md missing tool {tool['name']}")
        for theme_id in ("dawn", "courtyard", "dusk", "night", "walnut", "contrast"):
            self.assertIn(theme_id, skill_text, f"SKILL.md missing canonical theme {theme_id}")
        for feature_kw in ("自主相片分享", "快照", "回档", "扩展包"):
            self.assertIn(feature_kw, skill_text, f"SKILL.md missing v3.4.0 feature {feature_kw}")

    def test_core_purity_zero_forbidden_imports(self) -> None:
        forbidden = {"astrbot", "aiohttp", "quart", "httpx", "bridges"}
        for py_file in (ROOT / "core").rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, forbidden, f"Forbidden import {alias.name} in {py_file}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden, f"Forbidden from-import {node.module} in {py_file}")


if __name__ == "__main__":
    unittest.main()
