"""v2 Flagship Overhaul regression & integration tests for astrbot_plugin_map_companion.

Covers:
1. Only an authorized public profile supplies a role avatar. Private SQLite rows, brand icons
   and reference assets cannot override the host response or fill a missing image.
2. `BrandIconBridge` custom top-left icon upload, magic-byte validation,
   SVG/oversize rejection, reset to built-in `logo.png`, and HTTP routes + 304 ETag.
3. `DiskMemoryTileCache` persistence, LRU eviction, HARD TOS guard blocking Google 3D,
   Esri Satellite tile URL resolution, OpenFreeMap 3D vector style rewriting (`maxzoom: 14`,
   `building-3d` `fill-extrusion`, `globe` projection, `sky` atmosphere, `mcbridge://proxy`),
   and graceful OSM `maxzoom: 18` raster fallback.
4. `SceneArtBridge` real AI scene generation & disk caching, zero-cost companion life-photo
   auto-sync with deduplication, local photo pin upload, and platform-agnostic private chat sync.
5. `MapCompanionService` legacy gradient-only seed photo stripping & `build_distance_arc` compact_label.
6. Pure `core/` zero-AstrBot-import isolation guard.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

from avatar_host_fixture import AvatarHost
from bridges.avatar_bridge import CharacterAvatarBridge
from bridges.brand_icon_bridge import BrandIconBridge
from bridges.scene_art_bridge import SceneArtBridge
from bridges.web_server import MapWebServer
from core.geo_gateway import ALLOWED_OPEN_TILE_SOURCES, GeoGateway
from core.map_service import MapCompanionService
from core.presence_fsm import build_distance_arc
from core.proxy_config import ALLOWED_TILE_STYLE_PROXY_HOSTS, is_ssrf_safe_proxy_target
from core.storage import MapStorage
from core.tile_cache import DiskMemoryTileCache, assert_tos_cacheable
from core.world_models import PhotoPin, PlaceNode

REPO_ROOT = Path(__file__).resolve().parent.parent


def _png_bytes(rgb: tuple[int, int, int], size: tuple[int, int] = (8, 8)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


PNG_RED = _png_bytes((255, 0, 0))
PNG_BLUE = _png_bytes((0, 0, 255))
PNG_GREEN = _png_bytes((0, 180, 0))


def _create_companion_v2_sqlite(
    db_path: Path, avatar_data_url: str | None = None, metadata: dict | None = None
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS configuration_values ("
            "target_key TEXT, field_id TEXT, value_json TEXT, revision INTEGER)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS runtime_metadata ("
            "key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT)"
        )
        if avatar_data_url:
            conn.execute(
                "INSERT INTO configuration_values VALUES (?, ?, ?, ?)",
                ("role:companion", "role.profile.avatar_data_url", json.dumps(avatar_data_url), 42),
            )
        for k, v in (metadata or {}).items():
            conn.execute(
                "INSERT OR REPLACE INTO runtime_metadata VALUES (?, ?, ?)",
                (k, json.dumps(v, ensure_ascii=False), "2026-12-01T12:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()


class TestRoleProfileAvatarPriority(unittest.IsolatedAsyncioTestCase):
    async def test_role_profile_avatar_beats_brand_icon_and_reference_assets_via_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "map_data"
            pc_data = root / "pc_data"

            red_b64 = "data:image/png;base64," + base64.b64encode(PNG_RED).decode("ascii")
            _create_companion_v2_sqlite(pc_data / "configuration" / "companion-v2.sqlite3", avatar_data_url=red_b64)
            (pc_data / "panel_brand_icon.png").write_bytes(PNG_BLUE)
            ref_dir = pc_data / "reference_assets"
            ref_dir.mkdir(parents=True, exist_ok=True)
            (ref_dir / "portrait.png").write_bytes(PNG_GREEN)

            svc = MapCompanionService(
                plugin_root=REPO_ROOT,
                data_dir=data_dir,
                config={"character_avatar_mode": "auto_sync"},
                offline_weather_only=True,
            )
            try:
                fake_controller = SimpleNamespace(
                    data_root=pc_data,
                    runtime=SimpleNamespace(data_root=pc_data),
                )
                host = AvatarHost(PNG_RED)
                host.controller = fake_controller
                fake_host = host.window
                ab = CharacterAvatarBridge(
                    svc,
                    host_api_fn=lambda: fake_host,
                    companion_connected_fn=lambda: True,
                )

                res = await ab.sync_from_companion(role_id="companion", switch_to_auto_sync=True)
                self.assertTrue(res["synced"])
                self.assertIn("角色档案", res["avatar"]["source_detail"])
                info = ab.get_avatar_info(role_id="companion")
                self.assertEqual(info["source"], "companion_sync")
                self.assertIn("角色档案", info["source_detail"])
                raw_tuple = ab.get_avatar_bytes(role_id="companion")
                self.assertIsNotNone(raw_tuple)
                raw, mime, _ = raw_tuple
                self.assertEqual(mime, "image/png")
                px = Image.open(io.BytesIO(raw)).convert("RGB").getpixel((0, 0))
                self.assertEqual(px, (255, 0, 0), "Must resolve role_profile RED avatar first!")
            finally:
                svc.storage.close()

    async def test_reject_unscoped_brand_icon_and_reference_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "map_data"
            pc_data = root / "pc_data"
            pc_data.mkdir(parents=True, exist_ok=True)
            (pc_data / "panel_brand_icon.png").write_bytes(PNG_BLUE)
            ref_dir = pc_data / "reference_assets"
            ref_dir.mkdir(parents=True, exist_ok=True)
            (ref_dir / "portrait.png").write_bytes(PNG_GREEN)

            svc = MapCompanionService(
                plugin_root=REPO_ROOT,
                data_dir=data_dir,
                config={"character_avatar_mode": "auto_sync"},
                offline_weather_only=True,
            )
            try:
                fake_host = SimpleNamespace(controller=SimpleNamespace(data_root=pc_data))
                ab = CharacterAvatarBridge(
                    svc,
                    host_api_fn=lambda: fake_host,
                    companion_connected_fn=lambda: True,
                )

                res = await ab.sync_from_companion(role_id="companion")
                self.assertFalse(res["synced"])
                self.assertEqual(res["avatar"]["source"], "monogram")
                self.assertIsNone(ab.get_avatar_bytes())
            finally:
                svc.storage.close()


class TestBrandIconBridge(unittest.TestCase):
    def test_default_upload_validation_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = MapCompanionService(
                plugin_root=REPO_ROOT,
                data_dir=Path(tmp) / "data",
                config={},
                offline_weather_only=True,
            )
            try:
                bridge = BrandIconBridge(svc)

                info0 = bridge.get_icon_info()
                self.assertFalse(info0["custom"])
                raw_tuple = bridge.get_icon_bytes()
                self.assertIsNotNone(raw_tuple)
                raw0, mime0, _, is_custom = raw_tuple
                self.assertFalse(is_custom)
                self.assertEqual(mime0, "image/png")
                self.assertTrue(raw0.startswith(b"\x89PNG\r\n\x1a\n"))

                # Reject SVG / XSS payloads
                with self.assertRaises(ValueError):
                    bridge.save_uploaded_icon(raw_bytes=b"<svg><script>alert(1)</script></svg>", filename="evil.svg")

                # Reject oversize (> 5 MiB)
                with self.assertRaises(ValueError):
                    bridge.save_uploaded_icon(
                        raw_bytes=PNG_RED + b"\x00" * (5 * 1024 * 1024 + 10), filename="huge.png"
                    )

                # Valid PNG upload
                saved = bridge.save_uploaded_icon(raw_bytes=PNG_BLUE, filename="custom.png")
                self.assertTrue(saved["ok"])
                self.assertTrue(saved["brand_icon"]["custom"])
                self.assertTrue(saved["brand_icon"]["data_url"].startswith("data:image/png;base64,"))
                raw_tuple1 = bridge.get_icon_bytes()
                self.assertIsNotNone(raw_tuple1)
                self.assertTrue(raw_tuple1[3])

                # Reset back to built-in default
                reset_info = bridge.reset_to_default()
                self.assertTrue(reset_info["ok"])
                self.assertFalse(reset_info["brand_icon"]["custom"])
                self.assertFalse(list((svc.data_dir / "avatars").glob("brand_icon.*")))
            finally:
                svc.storage.close()


class TestTileCacheAnd3DGeoGateway(unittest.IsolatedAsyncioTestCase):
    def test_disk_memory_cache_persistence_eviction_and_tos_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "tile_cache"
            cache = DiskMemoryTileCache(cache_dir=cache_dir, max_disk_mb=8, max_mem_mb=4)
            cache._max_disk_bytes = 1200
            cache._max_mem_bytes = 1200

            for bad in ("google", "google_3d", "photorealistic", "streetview", "cesium_mesh"):
                with self.assertRaises(PermissionError):
                    assert_tos_cacheable(bad)
                with self.assertRaises(PermissionError):
                    cache.put(f"{bad}/1/0/0", b"abc", "image/png")

            cache.put("osm/2/1/1", b"A" * 500, "image/png")
            hit = cache.get("osm/2/1/1")
            self.assertIsNotNone(hit)
            self.assertEqual(hit[0], b"A" * 500)

            restarted = DiskMemoryTileCache(cache_dir=cache_dir, max_disk_mb=8, max_mem_mb=4)
            restarted._max_disk_bytes = 1200
            restarted._max_mem_bytes = 1200
            disk_hit = restarted.get("osm/2/1/1")
            self.assertIsNotNone(disk_hit)
            self.assertEqual(disk_hit[0], b"A" * 500)

            restarted.put("esri_satellite/2/1/2", b"B" * 500, "image/jpeg")
            restarted.put("esri_satellite/2/1/3", b"C" * 500, "image/jpeg")
            stats = restarted.stats()
            self.assertLessEqual(restarted._disk_bytes, 1200)
            self.assertLessEqual(stats["disk_entries"], 2)

    def test_esri_satellite_allowlist_and_source(self):
        self.assertIn("server.arcgisonline.com", ALLOWED_TILE_STYLE_PROXY_HOSTS)
        self.assertIn("esri_satellite", ALLOWED_OPEN_TILE_SOURCES)
        self.assertEqual(ALLOWED_OPEN_TILE_SOURCES["esri_satellite"]["maxzoom"], 18)
        ok, _ = is_ssrf_safe_proxy_target(
            "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/4/6/8"
        )
        self.assertTrue(ok)

    async def test_openfreemap_vector3d_style_rewrite_satellite_and_osm_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = MapStorage(Path(tmp) / "map.sqlite3")
            try:
                gw = GeoGateway(storage, {"tile_cache_max_mb": 32})
                fake_liberty = {
                    "version": 8,
                    "name": "Liberty",
                    "sprite": "https://tiles.openfreemap.org/sprites/ofm_f384/ofm",
                    "glyphs": "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
                    "sources": {
                        "openmaptiles": {
                            "type": "vector",
                            "url": "https://tiles.openfreemap.org/planet",
                        }
                    },
                    "layers": [
                        {"id": "background", "type": "background", "paint": {"background-color": "#f8f4f0"}},
                        {"id": "building", "type": "fill", "source": "openmaptiles", "source-layer": "building"},
                    ],
                }
                fake_tilejson = {
                    "tilejson": "3.0.0",
                    "tiles": ["https://tiles.openfreemap.org/planet/20260101/{z}/{x}/{y}.pbf"],
                    "minzoom": 0,
                    "maxzoom": 14,
                }

                async def fake_fetch(url: str):
                    if url.endswith("/styles/liberty"):
                        return (json.dumps(fake_liberty).encode("utf-8"), "application/json")
                    if url.endswith("/planet"):
                        return (json.dumps(fake_tilejson).encode("utf-8"), "application/json")
                    raise RuntimeError("unexpected")

                with patch.object(gw, "fetch_allowlisted_proxy_url", side_effect=fake_fetch):
                    style = await gw.build_maplibre_style_resolved(
                        "muji_paper",
                        tile_base_url="mcbridge://tiles",
                        map_layer_mode="vector3d",
                    )
                self.assertEqual(style["metadata"]["mc_style_mode"], "vector3d")
                self.assertEqual(style["projection"]["type"], "globe")
                self.assertIn("sky", style)
                src = style["sources"]["openmaptiles"]
                self.assertEqual(src["maxzoom"], 14)
                self.assertTrue(src["tiles"][0].startswith("mcbridge://proxy?url="))
                self.assertTrue(style["glyphs"].startswith("mcbridge://proxy?url="))
                self.assertTrue(
                    any(l.get("id") == "building-3d" and l.get("type") == "fill-extrusion" for l in style["layers"])
                )

                sat = await gw.build_maplibre_style_resolved(
                    "starlight_blueprint",
                    tile_base_url="./api",
                    map_layer_mode="satellite",
                )
                self.assertEqual(sat["metadata"]["mc_style_mode"], "satellite")
                sat_src = sat["sources"]["companion-basemap"]
                self.assertEqual(sat_src["maxzoom"], 18)
                self.assertIn("esri_satellite", sat_src["tiles"][0])
                self.assertEqual(sat["projection"]["type"], "globe")

                with patch.object(
                    gw, "fetch_allowlisted_proxy_url", new=AsyncMock(side_effect=RuntimeError("offline"))
                ):
                    fb = await gw.build_maplibre_style_resolved(
                        "muji_paper",
                        tile_base_url="./api",
                        map_layer_mode="vector3d",
                    )
                self.assertEqual(fb["metadata"]["mc_style_mode"], "raster_fallback")
                self.assertEqual(fb["sources"]["companion-basemap"]["maxzoom"], 18)
            finally:
                storage.close()

    async def test_fetch_tile_uses_persistent_cache_on_repeat_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = MapStorage(Path(tmp) / "map.sqlite3")
            try:
                gw = GeoGateway(storage, {"tile_cache_max_mb": 32})
                calls = []

                async def fake_http_get(url, **kwargs):
                    calls.append(url)
                    return (200, PNG_RED, "image/png")

                with patch("core.geo_gateway.http_get_bytes", side_effect=fake_http_get):
                    first = await gw.fetch_tile("osm", 4, 8, 5)
                    second = await gw.fetch_tile("osm", 4, 8, 5)

                self.assertEqual(first, (PNG_RED, "image/png"))
                self.assertEqual(second, (PNG_RED, "image/png"))
                self.assertEqual(len(calls), 1, "Second tile request MUST hit disk+memory cache")
            finally:
                storage.close()


class TestSceneArtBridgeAndServicePolish(unittest.IsolatedAsyncioTestCase):
    async def test_gallery_authorization_cannot_fall_back_to_files_or_another_window(self):
        from approved_artifact_fixture import ArtifactHost
        with tempfile.TemporaryDirectory() as td:
            svc = MapCompanionService(data_dir=Path(td), offline_weather_only=True)
            try:
                rid, world, _, place = svc.resolve_active_context()
                host = ArtifactHost(rid, {"approved": PNG_BLUE, "second": PNG_GREEN})
                svc.attach_hooks(memory_target_fn=lambda **kw: host.window.target(**kw))
                sab = SceneArtBridge(svc, host_api_fn=lambda: host.window)
                original = host.items[0]
                target = dict(role_id=rid, world_id=world.world_id, place_id=place.place_id)
                host.items = [
                    {**original, "user_id": "other"}, {**original, "window_id": "other"},
                    {**original, "role_id": "other"}, {**original, "origin": "received"},
                    {**original, "status": "failed"}, {**original, "artifact_id": "../file"},
                ]
                denied = await sab.sync_companion_photos(**target)
                assert not denied["ok"] and denied["reason"] == "unverified_artifacts"
                assert not host.read and not svc.storage.list_photo_pins(world.world_id)
                host.items = [original]
                host.target["capabilities"] = []
                denied = await sab.sync_companion_photos(**target)
                assert denied["reason"] == "capability_denied" and not host.read
                host.target["capabilities"] = ["artifacts.read"]
                bad = await sab.sync_companion_photos(**{**target, "place_id": "missing"})
                assert bad["reason"] == "target_changed" and not host.read
                read = host.read_extension_artifact
                def revoked(key, **auth):
                    raw = read(key, **auth)
                    host.target["authorization_version"] = "two"
                    return raw
                host.read_extension_artifact = revoked
                rejected = await sab.sync_companion_photos(**target)
                assert rejected["reason"] == "authorization_changed"
                assert not svc.storage.list_photo_pins(world.world_id)
                host.read_extension_artifact = read
                confirmed = await sab.sync_companion_photos(**target)
                assert confirmed["ok"] and confirmed["synced_count"] == 1
                assert confirmed["pins"][0]["place_id"] == place.place_id
                host.items = []
                assert (await sab.sync_companion_photos(**target))["reason"] == "no_new_photos"
                from bridges.companion_bridge import CompanionBridge
                cb = CompanionBridge(svc, scene_art_bridge=sab)
                cb._host_api = host.window
                fields = {k:host.target[k] for k in ("role_id", "user_id", "window_id", "account_id")}
                event = {**fields, "place_id": place.place_id, "moment_id": "m1", "image_bytes": PNG_GREEN}
                for invalid in (None, False, "true", 1):
                    assert not cb._on_cep_moment_created({**event, "pin_to_map": invalid})["pinned"]
                conflict = {**event, "pin_to_map": True, "payload": {"user_id": "foreign"}}
                assert not cb._on_cep_moment_created(conflict)["pinned"]
                posted = cb._on_cep_moment_created({**event, "pin_to_map": True})
                assert posted["pinned_to_map"] and posted["map_pin_id"]
                host.target["window_id"] = "new-window"
                assert not svc.storage.list_photo_pins(world.world_id)
                assert not svc.storage.list_place_memories(world.world_id)
            finally:
                svc.close()

    async def test_scene_art_generate_cache_companion_photo_sync_and_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "map_data"
            pc_data = root / "pc_data"
            media_dir = pc_data / "media" / "images"
            media_dir.mkdir(parents=True, exist_ok=True)
            marker_name = f"{hashlib.sha256(PNG_BLUE).hexdigest()}.png"
            life_img = media_dir / marker_name
            life_img.write_bytes(PNG_BLUE)

            _create_companion_v2_sqlite(
                pc_data / "companion-v2.sqlite3",
                metadata={},
            )
            # Populate exact V2 StorageRuntime `runtime_metadata(key, value)` schema
            v2_db = pc_data / "companion-v2.sqlite3"
            conn = sqlite3.connect(str(v2_db))
            try:
                conn.execute("DROP TABLE IF EXISTS runtime_metadata")
                conn.execute("CREATE TABLE runtime_metadata (key TEXT PRIMARY KEY, value TEXT)")
                conn.execute(
                    "INSERT INTO runtime_metadata VALUES (?, ?)",
                    (
                        "daily-outfit-photo.v1:companion",
                        json.dumps(
                            {
                                "marker": marker_name,
                                "caption": "海滨街角的午后大衣",
                                "created_at": "2026-12-01T14:00:00Z",
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            def _fake_read_all(sql: str, params=()):
                raise AssertionError("A gallery sync cannot read another plugin's database")

            gen_calls = []

            class FakeQzoneGen:
                async def generate(self, context, prompt: str, **kwargs):
                    gen_calls.append(prompt)
                    out_file = root / f"gen_{len(gen_calls)}.png"
                    out_file.write_bytes(PNG_RED)
                    return SimpleNamespace(image_path=str(out_file))

            fake_host = SimpleNamespace(
                controller=SimpleNamespace(
                    data_root=pc_data,
                    runtime=SimpleNamespace(data_root=pc_data, read_all=_fake_read_all),
                    session=SimpleNamespace(
                        profile=SimpleNamespace(target="companion_target"),
                        application=SimpleNamespace(qzone_life_images=FakeQzoneGen()),
                    ),
                )
            )

            svc = MapCompanionService(
                plugin_root=REPO_ROOT,
                data_dir=data_dir,
                config={},
                offline_weather_only=True,
            )
            try:
                sab = SceneArtBridge(svc, host_api_fn=lambda: fake_host)

                # 1. Generate scene art -> calls provider once & caches to disk
                res1 = await sab.generate_scene_art(role_id="companion", pin_to_place=True)
                self.assertTrue(res1["ok"])
                self.assertTrue(res1["scene_art"]["has_art"])
                self.assertFalse(res1["cached"])
                self.assertTrue(res1["scene_art"]["data_url"].startswith("data:image/png;base64,"))
                self.assertIsNotNone(res1["pin"])
                self.assertEqual(len(gen_calls), 1)

                # 2. Second call hits disk cache (0 extra provider calls)
                res2 = await sab.generate_scene_art(role_id="companion")
                self.assertTrue(res2["ok"])
                self.assertTrue(res2["cached"])
                self.assertEqual(len(gen_calls), 1)

                # 3. Companion life-photo auto-sync + deduplication
                unsupported = await sab.sync_companion_photos(role_id="companion")
                self.assertFalse(unsupported["ok"])
                self.assertEqual(unsupported["reason"], "unsupported_host")
                from approved_artifact_fixture import ArtifactHost
                host = ArtifactHost("companion", {"approved": PNG_BLUE})
                sab._host_api_fn = lambda: host.window
                sync1 = await sab.sync_companion_photos(role_id="companion")
                self.assertTrue(sync1["ok"])
                self.assertEqual(sync1["synced_count"], 1)
                sync2 = await sab.sync_companion_photos(role_id="companion")
                self.assertEqual(sync2["synced_count"], 0, "Repeated sync must deduplicate already-synced photos")
                self.assertEqual(host.read, ["approved"])
                sab._host_api_fn = lambda: fake_host

                # 4. Local photo upload (valid PNG & reject SVG)
                up = sab.save_uploaded_photo_pin(
                    raw_bytes=PNG_GREEN, filename="coffee.png", role_id="companion", caption="海边手冲咖啡"
                )
                self.assertTrue(up["ok"])
                self.assertTrue(up["pin"]["thumb_ref"].startswith("./api/photos/image/"))
                with self.assertRaises(ValueError):
                    sab.save_uploaded_photo_pin(raw_bytes=b"<svg></svg>", filename="bad.svg", role_id="companion")

                # 5. Legacy fake gradient-only seed photos are stripped by MapCompanionService
                svc.storage.add_photo_pin(
                    PhotoPin(
                        pin_id="pin_fake_grad_1",
                        world_id="modern_apartment",
                        role_id="companion",
                        place_id="apt:home",
                        caption="Fake gradient",
                        thumb_ref="",
                    )
                )
                boot = await svc.get_bootstrap(role_id="companion")
                self.assertFalse(any(p["pin_id"] == "pin_fake_grad_1" for p in boot["photo_pins"]))
                self.assertTrue(all(p.get("thumb_ref") for p in boot["photo_pins"]))

                # 6. Platform-agnostic private chat scene context sync (+ backward-compat alias)
                chat_res = await sab.sync_scene_to_chat(role_id="companion")
                self.assertFalse(chat_res["ok"])
                self.assertEqual(chat_res["context_status"], "unavailable")
                self.assertIn("私聊", chat_res["message"])
                qq_res = await sab.sync_scene_to_qq(role_id="companion")
                self.assertFalse(qq_res["context_synced"])
            finally:
                svc.storage.close()

    def test_compact_distance_arc_label_and_core_zero_astrbot_imports(self):
        zurich = PlaceNode(
            place_id="zurich:gallery",
            world_id="modern_apartment",
            name="湖畔现代艺术馆",
            city="苏黎世",
            lat=47.3769,
            lng=8.5417,
            timezone="Europe/Zurich",
        )
        arc = build_distance_arc(
            user_city="杭州",
            user_lat=30.2741,
            user_lng=120.1551,
            user_timezone="Asia/Shanghai",
            target_place=zurich,
            current_lat=47.3769,
            current_lng=8.5417,
            user_label="杭州市西湖区文三路中心 B 座 18 层",
        )
        self.assertIn("文三路", arc["label"])
        self.assertTrue(arc["compact_label"].startswith("杭州 ↔ 苏黎世"))
        self.assertLess(len(arc["compact_label"]), len(arc["label"]))

        bad = []
        for py in (REPO_ROOT / "core").rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if "astrbot" in alias.name.lower():
                            bad.append((str(py), alias.name))
                elif isinstance(node, ast.ImportFrom) and node.module and "astrbot" in node.module.lower():
                    bad.append((str(py), node.module))
        self.assertEqual(bad, [], f"core/ must have ZERO AstrBot imports, found: {bad}")


class TestV2WebServerEndpoints(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        data_dir = Path(self._tmp.name) / "data"
        self.svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=data_dir,
            config={},
            offline_weather_only=True,
        )
        self.web = MapWebServer(self.svc)
        return self.web.app

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.svc.storage.close()
        self._tmp.cleanup()

    async def test_brand_icon_photo_upload_and_chat_sync_http_routes(self):
        # 1. Brand icon info -> upload -> binary fetch + 304 -> reset
        r = await self.client.get("/api/brand-icon/info")
        self.assertEqual(r.status, 200)
        self.assertFalse((await r.json())["data"]["custom"])

        r = await self.client.post(
            "/api/brand-icon/upload",
            json={"base64": base64.b64encode(PNG_BLUE).decode("ascii"), "filename": "myicon.png"},
        )
        self.assertEqual(r.status, 200)
        up = (await r.json())["data"]
        self.assertTrue(up["ok"])
        self.assertTrue(up["brand_icon"]["custom"])
        etag = up["brand_icon"]["etag"]

        r = await self.client.get("/api/brand-icon/image")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers.get("ETag"), f'"{etag}"')

        r304 = await self.client.get("/api/brand-icon/image", headers={"If-None-Match": f'"{etag}"'})
        self.assertEqual(r304.status, 304)

        r = await self.client.post("/api/brand-icon/reset", json={})
        self.assertEqual(r.status, 200)
        self.assertFalse((await r.json())["data"]["brand_icon"]["custom"])

        # 2. Local photo pin upload + serve binary & base64 data
        r = await self.client.post(
            "/api/photos/upload",
            json={
                "base64": base64.b64encode(PNG_RED).decode("ascii"),
                "filename": "sunset.png",
                "caption": "海滨公寓暖灯",
            },
        )
        self.assertEqual(r.status, 200)
        pin_res = (await r.json())["data"]
        self.assertTrue(pin_res["ok"])
        thumb_ref = pin_res["pin"]["thumb_ref"]
        photo_key = thumb_ref.split("/api/photos/image/", 1)[1].split("?", 1)[0]

        r_img = await self.client.get(f"/api/photos/image/{photo_key}")
        self.assertEqual(r_img.status, 200)
        self.assertTrue((await r_img.read()).startswith(b"\x89PNG"))

        r_data = await self.client.get(f"/api/photos/data/{photo_key}")
        self.assertEqual(r_data.status, 200)
        self.assertTrue((await r_data.json())["data"]["data_url"].startswith("data:image/png;base64,"))

        # 3. Private chat scene sync endpoint + legacy alias
        r_chat = await self.client.post("/api/scene/sync-chat", json={"role_id": "companion"})
        self.assertEqual(r_chat.status, 200)
        self.assertEqual((await r_chat.json())["data"]["context_status"], "unavailable")
        r_qq = await self.client.post("/api/scene/sync-qq", json={"role_id": "companion"})
        self.assertEqual(r_qq.status, 200)
        self.assertFalse((await r_qq.json())["data"]["delivered"])

        # 4. Tile style satellite mode via HTTP
        r_sat = await self.client.get("/api/tile-style/muji_paper?mode=satellite")
        self.assertEqual(r_sat.status, 200)
        sat_style = await r_sat.json()
        self.assertEqual(sat_style["metadata"]["mc_style_mode"], "satellite")
        self.assertEqual(sat_style["sources"]["companion-basemap"]["maxzoom"], 18)


if __name__ == "__main__":
    unittest.main()
