"""Plan-A M3 (+ storage half of M2): durable/disposable SQLite split & role scoping.

- ``MapStorage.for_data_dir``: ``world.sqlite3`` (durable) + ``cache/tiles.sqlite3`` (disposable)
- Legacy ``map_companion.sqlite3`` migration: zero-loss (every table's row count), idempotent,
  legacy preserved as ``map_companion.sqlite3.pre_split.bak``
- Cache tables never in the world DB; ``backup_to`` online snapshot
- Role A/B isolation for ``travel_album`` and ``ui_prefs`` at storage level (legacy '' fallback)
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.storage import (  # noqa: E402
    CACHE_TABLES,
    LEGACY_DB_FILENAME,
    PRE_SPLIT_BACKUP_SUFFIX,
    MapStorage,
)
from core.world_models import (  # noqa: E402
    JourneyLog,
    PhotoPin,
    PlaceMemory,
    PlaceNode,
    PresenceState,
    SceneMessage,
    World,
)


def _tables(path: Path) -> set[str]:
    conn = sqlite3.connect(str(path))
    try:
        return {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
    finally:
        conn.close()


def _counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(path))
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        return {n: int(conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0]) for n in names}
    finally:
        conn.close()


def _make_world(world_id: str = "w_split", role_id: str = "role_a") -> World:
    return World(world_id=world_id, role_id=role_id, role_name="小伴", name="Split World")


def _build_legacy_db(path: Path) -> dict[str, int]:
    """Create a realistic pre-split, pre-M2 single-file DB and return its per-table row counts."""
    st = MapStorage(path)  # legacy constructor: caches in the same file
    try:
        world = st.upsert_world(_make_world())
        for i in range(3):
            st.upsert_place(PlaceNode(place_id=f"p{i}", world_id=world.world_id, name=f"Place {i}", lat=30.0 + i, lng=120.0))
        st.upsert_presence(PresenceState(role_id="role_a", world_id=world.world_id, current_place_id="p0"))
        for i in range(4):
            st.add_travel_album_entry({"entry_id": f"alb_{i}", "world_id": world.world_id, "place_id": "p1", "caption": f"c{i}"})
        st.save_ui_pref("route_line_mode", "ground_xray")
        st.save_ui_pref("dismissed_hints", ["fog_tip"])
        st.save_setting("ui_theme", "muji_paper")
        st.put_cached_tile(cache_key="osm:1:0:0", source_key="osm", z=1, x=0, y=0, content_type="image/png", payload=b"\x89PNG" * 10)
        st.put_cached_route(cache_key="r1", mode="walk", waypoints=[[120.0, 30.0], [120.1, 30.1]], distance_km=1.0, duration_min=12.0, source="osrm")
        st._conn.execute("CREATE TABLE future_feature (k TEXT PRIMARY KEY, v BLOB)")
        st._conn.executemany("INSERT INTO future_feature VALUES (?, ?)", [(f"k{i}", bytes([i])) for i in range(7)])
    finally:
        st.close()

    # Downgrade to the genuine pre-M2 shapes (ui_prefs PK(pref_key), travel_album without role_id).
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            BEGIN;
            CREATE TABLE ui_prefs_old (pref_key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO ui_prefs_old SELECT pref_key, value_json, updated_at FROM ui_prefs;
            DROP TABLE ui_prefs;
            ALTER TABLE ui_prefs_old RENAME TO ui_prefs;
            DROP INDEX IF EXISTS idx_travel_album_role_created;
            DROP INDEX IF EXISTS idx_album_page;
            ALTER TABLE travel_album DROP COLUMN role_id;
            COMMIT;
            """
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(travel_album)").fetchall()}
        assert "role_id" not in cols
    finally:
        conn.close()
    return _counts(path)


class TestLegacySplitMigration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mc_split_")
        self.data_dir = Path(self._tmp.name) / "map_data"
        self.data_dir.mkdir(parents=True)
        self.legacy = self.data_dir / LEGACY_DB_FILENAME

    def tearDown(self) -> None:
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_zero_loss_migration_bak_and_cache_split(self) -> None:
        legacy_counts = _build_legacy_db(self.legacy)
        self.assertEqual(legacy_counts["tile_cache"], 1)
        self.assertEqual(legacy_counts["route_cache"], 1)
        legacy_bytes = self.legacy.read_bytes()

        st = MapStorage.for_data_dir(self.data_dir, tile_cache_max_mb=64)
        try:
            self.assertTrue(st.is_split)
            self.assertEqual(st.db_path, self.data_dir / "world.sqlite3")
            self.assertEqual(st.cache_db_path, self.data_dir / "cache" / "tiles.sqlite3")
            self.assertEqual(st.cache_dir, self.data_dir / "cache")
            self.assertEqual(st.data_dir, self.data_dir)
            # Durable data readable through the API (legacy '' scope)
            self.assertEqual(st.get_world("w_split").name, "Split World")
            self.assertEqual(len(st.list_places("w_split")), 3)
            self.assertEqual(st.get_presence("role_a").current_place_id, "p0")
            self.assertEqual(st.get_ui_pref("route_line_mode"), "ground_xray")
            self.assertEqual(st.load_all_ui_prefs(), {"route_line_mode": "ground_xray", "dismissed_hints": ["fog_tip"]})
            entries, total = st.list_travel_album(world_id="w_split")
            self.assertEqual(total, 4)
            self.assertTrue(all(e["role_id"] == "" for e in entries))
            self.assertEqual(st.get_setting("ui_theme"), "muji_paper")
            # Caches are regenerable: not migrated, but fully functional in the cache DB
            self.assertIsNone(st.get_cached_tile("osm:1:0:0"))
            st.put_cached_tile(cache_key="osm:2:1:1", source_key="osm", z=2, x=1, y=1, content_type="image/png", payload=b"t")
            self.assertEqual(st.get_cached_tile("osm:2:1:1"), (b"t", "image/png"))
            self.assertEqual(st.get_tile_cache_stats()["tile_count"], 1)
        finally:
            st.close()

        world_counts = _counts(self.data_dir / "world.sqlite3")
        for table, n in legacy_counts.items():
            if table in CACHE_TABLES:
                self.assertNotIn(table, world_counts, f"cache table {table} leaked into world.sqlite3")
            else:
                self.assertEqual(world_counts.get(table), n, f"row loss in {table}")
        self.assertEqual(world_counts["future_feature"], 7)
        self.assertTrue(set(CACHE_TABLES) <= _tables(self.data_dir / "cache" / "tiles.sqlite3"))
        self.assertFalse(set(CACHE_TABLES) & _tables(self.data_dir / "world.sqlite3"))

        # Legacy preserved byte-for-byte as .pre_split.bak and moved out of the way
        bak = self.data_dir / (LEGACY_DB_FILENAME + PRE_SPLIT_BACKUP_SUFFIX)
        self.assertTrue(bak.exists())
        self.assertFalse(self.legacy.exists())
        self.assertEqual(bak.read_bytes(), legacy_bytes)
        self.assertEqual(_counts(bak), legacy_counts)

        # Migrated ui_prefs now has PK (role_id, pref_key); album has role_id
        conn = sqlite3.connect(str(self.data_dir / "world.sqlite3"))
        try:
            pk = sorted((r[5], r[1]) for r in conn.execute("PRAGMA table_info(ui_prefs)").fetchall() if r[5])
            self.assertEqual([c for _, c in pk], ["role_id", "pref_key"])
            album_cols = {r[1] for r in conn.execute("PRAGMA table_info(travel_album)").fetchall()}
            self.assertIn("role_id", album_cols)
            idx = {r[1] for r in conn.execute("PRAGMA index_list(travel_album)").fetchall()}
            self.assertIn("idx_travel_album_role_created", idx)
            self.assertIn("idx_album_page", idx)
        finally:
            conn.close()

    def test_idempotent_rerun_never_remigrates(self) -> None:
        _build_legacy_db(self.legacy)
        st = MapStorage.for_data_dir(self.data_dir)
        st.save_ui_pref("route_line_mode", "hover_only", role_id="role_b")
        st.close()
        after_first = _counts(self.data_dir / "world.sqlite3")
        bak = self.data_dir / (LEGACY_DB_FILENAME + PRE_SPLIT_BACKUP_SUFFIX)
        bak_bytes = bak.read_bytes()

        # Re-run twice; even a resurrected legacy file must NOT clobber world.sqlite3
        st2 = MapStorage.for_data_dir(self.data_dir)
        st2.close()
        self.legacy.write_bytes(bak_bytes)
        st3 = MapStorage.for_data_dir(self.data_dir)
        try:
            self.assertEqual(st3.get_ui_pref("route_line_mode", role_id="role_b"), "hover_only")
        finally:
            st3.close()
        self.assertEqual(_counts(self.data_dir / "world.sqlite3"), after_first)
        self.assertEqual(bak.read_bytes(), bak_bytes)
        self.assertTrue(self.legacy.exists())  # untouched, not re-migrated

    def test_fresh_data_dir_and_disk_tile_cache_relocation(self) -> None:
        old_tiles = self.data_dir / "tile_cache" / "ab"
        old_tiles.mkdir(parents=True)
        (old_tiles / "abcd.bin").write_bytes(b"tile")
        st = MapStorage.for_data_dir(self.data_dir)
        try:
            self.assertFalse(self.legacy.exists())
            self.assertFalse((self.data_dir / (LEGACY_DB_FILENAME + PRE_SPLIT_BACKUP_SUFFIX)).exists())
            self.assertTrue((self.data_dir / "cache" / "tile_cache" / "ab" / "abcd.bin").exists())
            self.assertFalse((self.data_dir / "tile_cache").exists())
            st.put_cached_route(cache_key="r", mode="walk", waypoints=[[0.0, 0.0], [1.0, 1.0]], distance_km=1, duration_min=1, source="x")
            self.assertIsNotNone(st.get_cached_route("r"))
            self.assertEqual(len(st.list_cached_routes()), 1)
        finally:
            st.close()
        self.assertFalse(set(CACHE_TABLES) & _tables(self.data_dir / "world.sqlite3"))
        jm = sqlite3.connect(str(self.data_dir / "world.sqlite3")).execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(jm).lower(), "wal")

    def test_legacy_constructor_stays_single_file(self) -> None:
        path = Path(self._tmp.name) / "explicit.sqlite3"
        st = MapStorage(path, tile_cache_max_mb=8)
        try:
            self.assertFalse(st.is_split)
            self.assertEqual(st.cache_db_path, path)
            self.assertEqual(st.cache_dir, path.parent)
            st.put_cached_tile(cache_key="k", source_key="osm", z=0, x=0, y=0, content_type="image/png", payload=b"x")
            row = st._conn.execute("SELECT COUNT(*) FROM tile_cache").fetchone()
            self.assertEqual(row[0], 1)
        finally:
            st.close()
        self.assertTrue(set(CACHE_TABLES) <= _tables(path))

    def test_backup_to_online_snapshot(self) -> None:
        st = MapStorage.for_data_dir(self.data_dir)
        try:
            st.upsert_world(_make_world())
            st.add_travel_album_entry({"entry_id": "a1", "world_id": "w_split"}, role_id="role_a")
            st.put_cached_tile(cache_key="k", source_key="osm", z=0, x=0, y=0, content_type="image/png", payload=b"x")
            dest = st.backup_to(Path(self._tmp.name) / "backups" / "world-backup.sqlite3")
            # live DB keeps working after the backup
            st.add_travel_album_entry({"entry_id": "a2", "world_id": "w_split"}, role_id="role_a")
            with self.assertRaises(ValueError):
                st.backup_to(st.db_path)
        finally:
            st.close()
        self.assertTrue(dest.exists())
        counts = _counts(dest)
        self.assertEqual(counts["worlds"], 1)
        self.assertEqual(counts["travel_album"], 1)
        self.assertFalse(set(CACHE_TABLES) & set(counts))
        reopened = MapStorage(dest)
        try:
            self.assertEqual(reopened.get_world("w_split").name, "Split World")
            self.assertEqual(reopened.get_travel_album_entry("a1")["role_id"], "role_a")
        finally:
            reopened.close()


class TestRoleScopedStorage(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mc_roles_")
        self.st = MapStorage.for_data_dir(Path(self._tmp.name) / "data")

    def tearDown(self) -> None:
        self.st.close()
        try:
            self._tmp.cleanup()
        except OSError:
            pass

    def test_travel_album_role_isolation(self) -> None:
        st = self.st
        st.add_travel_album_entry({"entry_id": "legacy", "world_id": "w", "caption": "shared"})
        st.add_travel_album_entry({"entry_id": "a1", "world_id": "w", "caption": "A"}, role_id="role_a")
        st.add_travel_album_entry({"entry_id": "a2", "world_id": "w", "caption": "A2"}, role_id="role_a")
        st.add_travel_album_entry({"entry_id": "b1", "world_id": "w", "caption": "B"}, role_id="role_b")

        ids = lambda rows: sorted(r["entry_id"] for r in rows)  # noqa: E731
        rows_a, total_a = st.list_travel_album(world_id="w", role_id="role_a")
        rows_b, total_b = st.list_travel_album(world_id="w", role_id="role_b")
        rows_all, total_all = st.list_travel_album(world_id="w")
        self.assertEqual((ids(rows_a), total_a), (["a1", "a2", "legacy"], 3))
        self.assertEqual((ids(rows_b), total_b), (["b1", "legacy"], 2))
        self.assertEqual((ids(rows_all), total_all), (["a1", "a2", "b1", "legacy"], 4))

        self.assertIsNone(st.get_travel_album_entry("b1", role_id="role_a"))
        self.assertEqual(st.get_travel_album_entry("b1", role_id="role_b")["role_id"], "role_b")
        self.assertEqual(st.get_travel_album_entry("legacy", role_id="role_a")["caption"], "shared")
        self.assertEqual(st.get_travel_album_entry("b1")["caption"], "B")

        # Upsert never re-owns an entry; cross-role delete is refused
        with self.assertRaises(ValueError):
            st.add_travel_album_entry({"entry_id": "b1", "world_id": "w", "caption": "B-edit"}, role_id="role_a")
        self.assertEqual(st.get_travel_album_entry("b1")["caption"], "B")
        self.assertEqual(st.get_travel_album_entry("b1")["role_id"], "role_b")
        self.assertFalse(st.delete_travel_album_entry("b1", role_id="role_a"))
        self.assertTrue(st.delete_travel_album_entry("b1", role_id="role_b"))
        self.assertTrue(st.delete_travel_album_entry("a2"))
        self.assertEqual(st.list_travel_album(world_id="w", role_id="role_a")[1], 2)

    def test_ui_prefs_role_isolation_with_legacy_fallback(self) -> None:
        st = self.st
        st.save_ui_pref("route_line_mode", "ground_xray")  # legacy/global
        st.save_ui_pref("scene_art_aspect_ratio", "16:9")  # legacy/global
        st.save_ui_pref("route_line_mode", "hover_only", role_id="role_a")
        st.save_ui_pref("route_line_mode", "always", role_id="role_b")
        st.save_ui_pref("onboarding_completed", True, role_id="role_b")

        self.assertEqual(st.get_ui_pref("route_line_mode"), "ground_xray")
        self.assertEqual(st.get_ui_pref("route_line_mode", role_id="role_a"), "hover_only")
        self.assertEqual(st.get_ui_pref("route_line_mode", role_id="role_b"), "always")
        self.assertEqual(st.get_ui_pref("route_line_mode", role_id="role_c"), "ground_xray")
        self.assertEqual(st.get_ui_pref("scene_art_aspect_ratio", role_id="role_a"), "16:9")
        self.assertIsNone(st.get_ui_pref("onboarding_completed", role_id="role_a"))
        self.assertEqual(st.get_ui_pref("onboarding_completed", "dflt"), "dflt")

        self.assertEqual(st.load_all_ui_prefs(), {"route_line_mode": "ground_xray", "scene_art_aspect_ratio": "16:9"})
        self.assertEqual(
            st.load_all_ui_prefs(role_id="role_a"),
            {"route_line_mode": "hover_only", "scene_art_aspect_ratio": "16:9"},
        )
        self.assertEqual(
            st.load_all_ui_prefs(role_id="role_b"),
            {"route_line_mode": "always", "scene_art_aspect_ratio": "16:9", "onboarding_completed": True},
        )
        # Distinct role rows never collapse; updates stay within their scope
        st.save_ui_pref("route_line_mode", "ground_xray_v2", role_id="role_a")
        self.assertEqual(st.get_ui_pref("route_line_mode", role_id="role_b"), "always")
        n = st._conn.execute("SELECT COUNT(*) FROM ui_prefs WHERE pref_key='route_line_mode'").fetchone()[0]
        self.assertEqual(n, 3)

    def test_role_scoping_migration_is_idempotent_on_legacy_constructor(self) -> None:
        path = Path(self._tmp.name) / "old.sqlite3"
        _build_legacy_db(path)
        before = _counts(path)
        for _ in range(2):
            st = MapStorage(path)
            try:
                self.assertEqual(st.get_ui_pref("route_line_mode"), "ground_xray")
                self.assertEqual(st.list_travel_album()[1], 4)
            finally:
                st.close()
        after = _counts(path)
        self.assertEqual(after, before)
        self.assertNotIn("ui_prefs__role_scoped", after)

    def test_owner_migration_preserves_unknown_private_rows_and_one_verified_snapshot(self) -> None:
        path = Path(self._tmp.name) / "legacy_owners.sqlite3"
        old = MapStorage(path)
        old.add_place_memory(PlaceMemory("secret", "role_a", "w", "p", "hidden", "private marker"))
        old.add_place_memory(PlaceMemory("open", "role_a", "w", "p", "open", "public", visibility="public"))
        old.close()
        with sqlite3.connect(path) as conn:
            conn.execute("ALTER TABLE place_memories DROP COLUMN owner_key")
        for _ in range(2):
            migrated = MapStorage(path)
            try:
                self.assertEqual([m.memory_id for m in migrated.list_place_memories("w")], ["open"])
                self.assertFalse(migrated.delete_place_memory("secret"))
                self.assertIsNone(migrated.get_place_memory("secret"))
            finally:
                migrated.close()
        backups = list(path.parent.glob("legacy_owners.sqlite3.*.pre_owners.bak"))
        self.assertEqual(len(backups), 1)
        for db in (path, backups[0]):
            with sqlite3.connect(db) as conn:
                self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
                self.assertEqual(conn.execute("SELECT content FROM place_memories WHERE memory_id='secret'").fetchone()[0], "private marker")
                fields = {row[1] for row in conn.execute("PRAGMA table_info(place_memories)")}
                self.assertEqual("owner_key" in fields, db == path)

    def test_role_filtering_across_other_per_role_tables(self) -> None:
        st = self.st
        st.upsert_art_job({"job_id": "j_legacy", "world_id": "w", "status": "completed"})
        st.upsert_art_job({"job_id": "j_a", "world_id": "w", "status": "completed"}, role_id="role_a")
        st.upsert_art_job({"job_id": "j_b", "world_id": "w", "status": "completed", "role_id": "role_b"})
        self.assertEqual(sorted(j["job_id"] for j in st.list_art_jobs(world_id="w")), ["j_a", "j_b", "j_legacy"])
        self.assertEqual(sorted(j["job_id"] for j in st.list_art_jobs(world_id="w", role_id="role_a")), ["j_a", "j_legacy"])
        self.assertEqual(sorted(j["job_id"] for j in st.list_art_jobs(world_id="w", role_id="role_b")), ["j_b", "j_legacy"])

        for rid, suf in (("", "l"), ("role_a", "a"), ("role_b", "b")):
            st.add_journey_log(JourneyLog(log_id=f"jl_{suf}", role_id=rid, world_id="w", place_id="p1", arrived_at="2026-01-01T00:00:00Z", summary="s"))
            st.add_photo_pin(PhotoPin(pin_id=f"pp_{suf}", role_id=rid, world_id="w", place_id="p1", caption="c", taken_at="2026-01-01T00:00:00Z"))
            st.add_place_memory(PlaceMemory(memory_id=f"pm_{suf}", role_id=rid, world_id="w", place_id="p1", title="t", content="c", created_at="2026-01-01T00:00:00Z"))
            st.add_scene_message(SceneMessage(id=f"sm_{suf}", role_id=rid, world_id="w", place_id="p1", sender="bot", name="n", text="t", timestamp="00:00", created_at="2026-01-01T00:00:00Z"))

        self.assertEqual(sorted(r.log_id for r in st.list_journey_logs("w", role_id="role_a")), ["jl_a", "jl_l"])
        self.assertEqual(len(st.list_journey_logs("w")), 3)
        self.assertEqual(sorted(r.pin_id for r in st.list_photo_pins("w", role_id="role_b")), ["pp_b", "pp_l"])
        self.assertEqual(len(st.list_photo_pins("w")), 3)
        self.assertEqual(sorted(r.memory_id for r in st.list_place_memories("w", role_id="role_a")), ["pm_a", "pm_l"])
        self.assertEqual(len(st.list_place_memories("w")), 3)
        self.assertEqual(sorted(r.id for r in st.list_scene_messages("w", role_id="role_b")), ["sm_b", "sm_l"])
        self.assertEqual(len(st.list_scene_messages("w")), 3)

        # add_travel_album_entry honors entry["role_id"] when role_id kwarg is omitted
        st.add_travel_album_entry({"entry_id": "alb_from_dict", "world_id": "w", "role_id": "role_b"})
        self.assertEqual(st.get_travel_album_entry("alb_from_dict")["role_id"], "role_b")
        self.assertIsNone(st.get_travel_album_entry("alb_from_dict", role_id="role_a"))


if __name__ == "__main__":
    unittest.main()
