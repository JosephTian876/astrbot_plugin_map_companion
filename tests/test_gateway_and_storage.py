"""Unit tests for SQLite WAL storage, GeoGateway TOS/Budget Guards, and WorldPack zip."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.geo_gateway import GeoGateway
from core.storage import MapStorage
from core.worldpack import WorldPackManager


class TestStorageAndGeoGateway(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_map.sqlite3"
        self.storage = MapStorage(self.db_path, tile_cache_max_mb=1)
        self.gateway = GeoGateway(
            self.storage,
            {
                "map_engine_tier": "auto",
                "http_proxy": "http://127.0.0.1:12450",
                "google_3d_api_key": "FAKE_TEST_KEY_NOT_REAL",
                "google_3d_monthly_cap": 3,
            },
        )

    def tearDown(self) -> None:
        self.storage.close()
        self._tmp.cleanup()

    def test_sqlite_wal_mode_enabled(self) -> None:
        with self.storage._lock:
            row = self.storage._conn.execute("PRAGMA journal_mode;").fetchone()
        self.assertEqual(str(row[0]).lower(), "wal")

    def test_open_tile_lru_cache_and_hard_tos_guard(self) -> None:
        # Allowed open source caches cleanly
        self.gateway.cache_tile("osm", 12, 2234, 1420, b"\x89PNG\r\n\x1a\nfake", "image/png")
        hit = self.storage.get_cached_tile("osm:12:2234:1420")
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], b"\x89PNG\r\n\x1a\nfake")

        # HARD TOS COMPLIANCE GUARD: NEVER cache Google / Photorealistic / StreetView / Cesium mesh
        for forbidden in ("google", "google_3d", "photorealistic_tiles", "streetview", "cesium_mesh", "googleapis"):
            with self.assertRaises(PermissionError, msg=f"Must refuse caching {forbidden}"):
                self.gateway.cache_tile(forbidden, 10, 1, 1, b"mesh", "application/octet-stream")

    def test_maplibre_style_uses_globe_projection_and_local_proxy(self) -> None:
        for theme in ("muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"):
            style = self.gateway.build_maplibre_style(theme, tile_base_url="http://127.0.0.1:18765/api")
            self.assertEqual(style["version"], 8)
            self.assertEqual(style["projection"]["type"], "globe")
            tiles = style["sources"]["companion-basemap"]["tiles"]
            self.assertEqual(len(tiles), 1)
            self.assertEqual(tiles[0], "http://127.0.0.1:18765/api/tiles/osm/{z}/{x}/{y}")

    def test_scene_messages_preserve_same_second_insertion_order(self) -> None:
        from core.world_models import SceneMessage

        ts = "2026-12-02T14:40:00+00:00"
        self.storage.add_scene_message(
            SceneMessage(id="m_u1", role_id="companion", world_id="w1", place_id="p1", sender="user", name="你", text="第一句", created_at=ts)
        )
        self.storage.add_scene_message(
            SceneMessage(id="m_r1", role_id="companion", world_id="w1", place_id="p1", sender="role", name="你的伙伴", text="第二句", created_at=ts)
        )
        msgs = self.storage.list_scene_messages("w1", place_id="p1", limit=10)
        self.assertEqual([m.id for m in msgs], ["m_u1", "m_r1"])

    def test_google_3d_three_hour_session_reuse_and_hard_budget_fuse(self) -> None:
        t0 = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)

        # 1st call issues session (used_count = 1)
        s1 = self.gateway.request_google_3d_session(now_utc=t0)
        self.assertTrue(s1["allowed"])
        self.assertFalse(s1["reused"])
        self.assertEqual(s1["used_count"], 1)
        self.assertEqual(s1["remaining"], 2)

        # 2nd call 1 hour later REUSES active 3-hour session (used_count STILL 1!)
        s2 = self.gateway.request_google_3d_session(now_utc=t0 + timedelta(hours=1))
        self.assertTrue(s2["allowed"])
        self.assertTrue(s2["reused"])
        self.assertEqual(s2["session_token"], s1["session_token"])
        self.assertEqual(s2["used_count"], 1)

        # Force 2 more sessions -> reaches hard_cap = 3
        s3 = self.gateway.request_google_3d_session(force_new=True, now_utc=t0 + timedelta(hours=4))
        s4 = self.gateway.request_google_3d_session(force_new=True, now_utc=t0 + timedelta(hours=8))
        self.assertTrue(s3["allowed"])
        self.assertTrue(s4["allowed"])
        self.assertEqual(s4["used_count"], 3)
        self.assertEqual(s4["remaining"], 0)

        # Next new session trips HARD FUSE -> denied + fallback to tier1_maplibre!
        s5 = self.gateway.request_google_3d_session(force_new=True, now_utc=t0 + timedelta(hours=12))
        self.assertFalse(s5["allowed"])
        self.assertEqual(s5["fallback_tier"], "tier1_maplibre")
        self.assertEqual(s5["used_count"], 3)


class TestWorldPackAndBuilder(unittest.TestCase):
    def setUp(self) -> None:
        self.mgr = WorldPackManager(ROOT / "assets" / "presets")

    def test_builtin_presets_and_zip_roundtrip(self) -> None:
        presets = self.mgr.list_presets()
        preset_ids = {p["preset_id"] for p in presets}
        self.assertEqual(
            preset_ids,
            {
                "modern_apartment",
                "urban_loft",
                "jiangnan_courtyard",
                "campus_town",
                "coastal_cottage",
                "fantasy_tower",
                "mobile_ark",
            },
        )

        bundle = self.mgr.load_preset("modern_apartment")
        self.assertEqual(bundle.world.mode, "real")
        self.assertGreaterEqual(len(bundle.places), 6)
        self.assertGreaterEqual(len(bundle.indoor_spaces), 1)

        filename, zip_bytes = self.mgr.export_worldpack_bytes(bundle)
        self.assertTrue(filename.endswith(".worldpack.zip"))
        imported = self.mgr.import_worldpack_bytes(zip_bytes)
        self.assertEqual(imported.world.name, bundle.world.name)
        self.assertEqual(len(imported.places), len(bundle.places))
        self.assertEqual(len(imported.indoor_spaces), len(bundle.indoor_spaces))

    def test_zipslip_path_traversal_rejected(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../evil.txt", "pwned")
            zf.writestr("worldpack.json", "{}")
        with self.assertRaises(ValueError):
            self.mgr.import_worldpack_bytes(buf.getvalue())

    def test_conversational_nl_world_builder(self) -> None:
        bundle, summary = self.mgr.build_world_from_prompt(
            "海边安静的蓝白小镇，有画廊、老书店、咖啡馆、港口灯塔和我们的海景木屋",
            mode="custom",
            theme_id="muji_paper",
            role_id="companion",
            role_name="你的伙伴",
        )
        self.assertEqual(bundle.world.mode, "custom")
        self.assertTrue(bool(summary))
        self.assertGreaterEqual(len(bundle.places), 5)
        self.assertGreaterEqual(len(bundle.indoor_spaces), 1)
        self.assertGreaterEqual(len(bundle.edges), 4)


if __name__ == "__main__":
    unittest.main()
