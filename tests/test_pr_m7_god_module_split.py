"""PR-M7: God-module split (companion_bridge & storage), PRAGMA user_version migrations, purity & zero-logging guards."""

from __future__ import annotations

import ast
import asyncio
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bridges.companion_bridge as companion_bridge_mod  # noqa: E402
from bridges.companion_bridge import (  # noqa: E402
    CEP_ACTIVITY_SCHEMA,
    CEP_V1_EVENT_TOPICS,
    DEFAULT_SYNC_CAPABILITIES,
    EXTENSION_PERMISSIONS_CHANGED_TOPIC,
    EXTERNAL_PROACTIVE_SCHEMA,
    EXTERNAL_STATE_SCHEMA,
    HOST_FEATURE_METHODS,
    LOCATION_SCHEMA,
    PLUGIN_ID,
    ROOM_HINT_SCHEMA,
    ROOM_SYNC_ORIGINS,
    ROOM_SYNC_SCHEMA,
    SPATIAL_INTERACTION_SCHEMA,
    STATUS_SCHEMA,
    VISUAL_BRIEF_SCHEMA,
    CompanionBridge,
    compact_prompt_context,
    discover_private_companion_api,
    estimate_compact_tokens,
    invoke_external_album_image_registration,
    normalize_room_sync_payload,
    normalize_spatial_interaction,
)
import core.storage as storage_mod  # noqa: E402
from core.storage import (  # noqa: E402
    CACHE_DIRNAME,
    CACHE_SCHEMA_SQL,
    CACHE_TABLES,
    LEGACY_DB_FILENAME,
    MIGRATIONS,
    PRE_SPLIT_BACKUP_SUFFIX,
    PRIVATE_TABLES,
    ROLE_SCOPED_MIGRATED_TABLES,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    TILE_CACHE_DB_FILENAME,
    WORLD_DB_FILENAME,
    MapStorage,
    SchemaMigration,
    migrate_legacy_single_file_db,
    normalize_revision_thumbnail_b64,
)
from core.world_models import PlaceNode, PresenceState, World  # noqa: E402

FORBIDDEN_CORE_ROOTS: frozenset[str] = frozenset(
    {"astrbot", "private_companion", "aiohttp", "httpx", "quart", "bridges"}
)
_DYNAMIC_IMPORT_FUNCS: frozenset[str] = frozenset(
    {"import_module", "__import__", "find_spec", "spec_from_file_location"}
)


def _line_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def _resolve_relative(pkg_parts: tuple[str, ...], level: int, module: str | None) -> list[str] | None:
    if level <= 0:
        return (module or "").split(".") if module else []
    keep = len(pkg_parts) - (level - 1)
    if keep < 0:
        return None
    base = list(pkg_parts[:keep])
    if module:
        base.extend(module.split("."))
    return base


# ------------------------------------------------------------------ Line budgets
def test_facade_and_subpackage_line_budgets() -> None:
    companion_facade = ROOT / "bridges" / "companion_bridge.py"
    storage_facade = ROOT / "core" / "storage.py"
    assert _line_count(companion_facade) < 1200, f"companion_bridge.py too large: {_line_count(companion_facade)}"
    assert _line_count(storage_facade) < 1200, f"storage.py too large: {_line_count(storage_facade)}"

    companion_parts = sorted((ROOT / "bridges" / "companion_parts").glob("*.py"))
    storage_parts = sorted((ROOT / "core" / "storage_parts").glob("*.py"))
    assert {p.name for p in companion_parts} >= {
        "__init__.py",
        "helpers.py",
        "cep_v2_adapter.py",
        "snapshot_mapper.py",
        "location_context.py",
        "room_sync_bridge.py",
        "media_bridge.py",
        "legacy_compat.py",
    }
    assert {p.name for p in storage_parts} >= {
        "__init__.py",
        "common.py",
        "schema.py",
        "worlds.py",
        "indoor.py",
        "itinerary.py",
        "presence.py",
        "media.py",
        "settings.py",
    }

    for path in [*companion_parts, *storage_parts]:
        lines = _line_count(path)
        assert 0 < lines < 1500, f"{path.relative_to(ROOT).as_posix()} exceeds 1500 lines: {lines}"


# ------------------------------------------------------------------ Facade compatibility
def test_companion_bridge_facade_exports_and_monkeypatch_compat(tmp_path: Path) -> None:
    assert PLUGIN_ID == "astrbot_plugin_map_companion"
    assert STATUS_SCHEMA == "companion.provider-status.v1"
    assert LOCATION_SCHEMA == "companion.world-location.v1"
    assert VISUAL_BRIEF_SCHEMA == "companion.world-visual-brief.v1"
    assert ROOM_SYNC_SCHEMA == "companion.room-sync.v1"
    assert ROOM_HINT_SCHEMA == "companion.room-hint.v1"
    assert SPATIAL_INTERACTION_SCHEMA == "companion.spatial-interaction.v1"
    assert CEP_ACTIVITY_SCHEMA == "cep.activity.v1"
    assert EXTERNAL_STATE_SCHEMA == "companion.external-state.v1"
    assert EXTERNAL_PROACTIVE_SCHEMA == "companion.external-proactive.v1"
    assert EXTENSION_PERMISSIONS_CHANGED_TOPIC == "extension.permissions_changed"
    assert "role_identity.read" in DEFAULT_SYNC_CAPABILITIES
    assert "map_companion" in ROOM_SYNC_ORIGINS
    assert "register_world_provider" in HOST_FEATURE_METHODS
    assert "role.state_changed" in CEP_V1_EVENT_TOPICS
    assert callable(discover_private_companion_api)
    assert callable(invoke_external_album_image_registration)

    # Pure helper compatibility
    assert estimate_compact_tokens({"place": "书屋", "city": "青岛"}) > 0
    compacted = compact_prompt_context({"place": "青岛海滨书店", "scenery": "海风" * 120}, max_tokens=120)
    assert estimate_compact_tokens(compacted) <= 120
    assert normalize_room_sync_payload({"decor_style": "cabin"}) is not None
    assert normalize_spatial_interaction({"extension": "together", "kind": "together_room_created"}) is not None

    # Static methods & class constants preserved on CompanionBridge
    assert CompanionBridge.SNAPSHOT_CACHE_TTL_S == 3.0
    assert CompanionBridge.MOOD_CACHE_TTL_S == 5.0
    assert CompanionBridge.ROLE_PROFILE_CACHE_TTL_S == 45.0
    assert "calendar_date" in CompanionBridge._CALENDAR_FIELDS
    assert CompanionBridge._is_host_api_alive(None) is False
    assert CompanionBridge._extract_scope_and_role({"scope_kind": "group"}) == ("group", None)
    assert CompanionBridge._looks_like_image_bytes(b"\x89PNG\r\n\x1a\n123456") is True

    # Monkeypatching bridges.companion_bridge.discover_private_companion_api must intercept BOTH
    # CompanionBridge._discover_host and invoke_external_album_image_registration!
    fake_api = SimpleNamespace(
        record_external_album_image=lambda payload, **kw: {"ok": True, "recorded": True},
    )
    st = MapStorage(tmp_path / "m7_monkeypatch.sqlite3")
    try:
        fake_service = SimpleNamespace(config={"enabled": True, "enable_companion_bridge": True}, storage=st)
        cb = CompanionBridge(fake_service)
        with patch("bridges.companion_bridge.discover_private_companion_api", return_value=fake_api):
            assert cb._discover_host() is fake_api
            res = asyncio.run(
                invoke_external_album_image_registration(
                    service=fake_service,
                    host_api=None,
                    plugin=cb,
                    image_path=tmp_path / "demo.png",
                    content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
                    cache_key="m7_test_key",
                )
            )
            assert res["recorded"] is True
    finally:
        st.close()

    # Static guard: neither facade nor companion_parts may touch os.walk or native_image.sqlite3
    for path in [ROOT / "bridges" / "companion_bridge.py", *(ROOT / "bridges" / "companion_parts").glob("*.py")]:
        src = path.read_text(encoding="utf-8")
        assert "os.walk(" not in src, f"os.walk forbidden in {path.name}"
        assert "native_image.sqlite3" not in src, f"native_image.sqlite3 forbidden in {path.name}"


def test_storage_facade_exports_lock_and_write_revision(tmp_path: Path) -> None:
    assert WORLD_DB_FILENAME == "world.sqlite3"
    assert CACHE_DIRNAME == "cache"
    assert TILE_CACHE_DB_FILENAME == "tiles.sqlite3"
    assert LEGACY_DB_FILENAME == "map_companion.sqlite3"
    assert PRE_SPLIT_BACKUP_SUFFIX == ".pre_split.bak"
    assert CACHE_TABLES == ("tile_cache", "route_cache")
    assert "ui_prefs" in ROLE_SCOPED_MIGRATED_TABLES
    assert "place_memories" in PRIVATE_TABLES
    assert "CREATE TABLE IF NOT EXISTS worlds" in SCHEMA_SQL
    assert "CREATE TABLE IF NOT EXISTS tile_cache" in CACHE_SCHEMA_SQL
    assert callable(migrate_legacy_single_file_db)
    assert normalize_revision_thumbnail_b64("data:image/png;base64,AAAA") == "data:image/png;base64,AAAA"
    assert normalize_revision_thumbnail_b64("javascript:alert(1)") == ""
    assert storage_mod.MapStorage is MapStorage

    st = MapStorage.for_data_dir(tmp_path / "data")
    try:
        rev0 = st.write_revision
        world = st.upsert_world(World(world_id="w_m7", role_id="role_m7", role_name="小伴", name="M7 World"))
        assert st.get_world("w_m7").name == "M7 World"
        assert st.write_revision > rev0
        rev1 = st.bump_revision()
        assert rev1 > rev0
        st.upsert_place(PlaceNode(place_id="p_home", world_id=world.world_id, name="书屋", lat=36.06, lng=120.38))
        st.upsert_presence(PresenceState(role_id="role_m7", world_id=world.world_id, current_place_id="p_home"))
        st.save_setting("m7_probe", {"ok": True})
        assert st.get_setting("m7_probe") == {"ok": True}
        st.save_ui_pref("theme_pref", "dark", role_id="role_m7")
        assert st.get_ui_pref("theme_pref", role_id="role_m7") == "dark"
        st.upsert_itinerary_leg({"id": "leg_1", "world_id": "w_m7", "role_id": "role_m7", "place_id": "p_home", "title": "读书"})
        assert len(st.list_itinerary_legs("w_m7", "role_m7")) == 1
        st.upsert_wishlist_pin({"wishlist_id": "wl_1", "role_id": "role_m7", "world_id": "w_m7", "name": "海边灯塔"})
        assert len(st.list_wishlist_pins("w_m7", "role_m7")) == 1
    finally:
        st.close()


# ------------------------------------------------------------------ PRAGMA user_version migrations
def test_declarative_migration_table_invariants_and_fresh_db_user_version(tmp_path: Path) -> None:
    assert isinstance(SCHEMA_VERSION, int) and SCHEMA_VERSION >= 4
    assert isinstance(MIGRATIONS, tuple) and len(MIGRATIONS) == SCHEMA_VERSION
    assert all(isinstance(m, SchemaMigration) for m in MIGRATIONS)
    assert [m.version for m in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    assert len({m.name for m in MIGRATIONS}) == len(MIGRATIONS)

    # Fresh single-file DB
    single_path = tmp_path / "fresh_single.sqlite3"
    st_single = MapStorage(single_path)
    try:
        assert st_single.schema_version == SCHEMA_VERSION
        assert st_single.get_schema_version() == SCHEMA_VERSION
    finally:
        st_single.close()
    with sqlite3.connect(str(single_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION

    # Fresh split data_dir DB
    split_dir = tmp_path / "fresh_split"
    st_split = MapStorage.for_data_dir(split_dir)
    try:
        assert st_split.schema_version == SCHEMA_VERSION
    finally:
        st_split.close()
    with sqlite3.connect(str(split_dir / WORLD_DB_FILENAME)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_legacy_user_version_zero_db_lossless_idempotent_upgrade(tmp_path: Path) -> None:
    """A genuine legacy pre-M7 DB (PRAGMA user_version == 0) upgrades losslessly and idempotently."""
    db_path = tmp_path / "legacy_v0.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            PRAGMA user_version = 0;

            CREATE TABLE worlds (
                world_id TEXT PRIMARY KEY,
                role_id TEXT NOT NULL,
                role_name TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'real',
                active_renderer TEXT NOT NULL DEFAULT 'auto',
                realism_level INTEGER NOT NULL DEFAULT 1,
                theme_id TEXT NOT NULL DEFAULT 'muji_paper',
                default_center_json TEXT NOT NULL DEFAULT '{}',
                tags_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO worlds VALUES (
                'w_old', 'role_old', '小伴', 'Old World', 'desc', 'real', 'auto', 1,
                'muji_paper', '{"lat":36.06,"lng":120.38}', '[]', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'
            );

            CREATE TABLE places (
                place_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                region_name TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'landmark',
                indoor_or_outdoor TEXT NOT NULL DEFAULT 'outdoor',
                lat REAL NOT NULL DEFAULT 0.0,
                lng REAL NOT NULL DEFAULT 0.0,
                canvas_x REAL NOT NULL DEFAULT 0.5,
                canvas_y REAL NOT NULL DEFAULT 0.5,
                timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                familiarity_score REAL NOT NULL DEFAULT 0.15,
                visit_count INTEGER NOT NULL DEFAULT 0,
                fog_state TEXT NOT NULL DEFAULT 'heard',
                indoor_space_id TEXT,
                backdrop_key TEXT NOT NULL DEFAULT 'warm_apartment',
                backdrop_url TEXT NOT NULL DEFAULT '',
                visual_brief TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (world_id, place_id)
            );
            INSERT INTO places (place_id, world_id, city, name, lat, lng)
            VALUES ('p_origin', 'w_old', '青岛', '老书屋', 36.06, 120.38);
            INSERT INTO places (place_id, world_id, city, name, lat, lng)
            VALUES ('p_dest', 'w_old', '青岛', '海滨栈桥', 36.07, 120.39);

            CREATE TABLE indoor_spaces (
                space_id TEXT PRIMARY KEY,
                place_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                name TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                theme TEXT NOT NULL DEFAULT 'muji_paper',
                viewbox TEXT NOT NULL DEFAULT '0 0 640 440',
                exterior_label TEXT NOT NULL DEFAULT '',
                rooms_json TEXT NOT NULL DEFAULT '[]'
            );
            INSERT INTO indoor_spaces VALUES ('sp_1', 'p_origin', 'w_old', '书屋室内', '', 'muji_paper', '0 0 640 440', '', '[]');

            CREATE TABLE transit_edges (
                edge_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                from_place_id TEXT NOT NULL,
                to_place_id TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'walk',
                label TEXT NOT NULL DEFAULT '',
                duration_min REAL NOT NULL DEFAULT 10.0,
                distance_km REAL NOT NULL DEFAULT 0.0,
                waypoints_json TEXT NOT NULL DEFAULT '[]',
                bidirectional INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (world_id, edge_id)
            );
            INSERT INTO transit_edges VALUES ('e1', 'w_old', 'p_origin', 'p_dest', 'walk', '步行', 12.0, 0.9, '[]', 1);

            CREATE TABLE presence_state (
                role_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                current_place_id TEXT NOT NULL,
                room_id TEXT,
                state TEXT NOT NULL DEFAULT 'staying',
                presence_mode TEXT NOT NULL DEFAULT 'observing',
                co_present INTEGER NOT NULL DEFAULT 0,
                mood TEXT NOT NULL DEFAULT 'focused',
                mood_label TEXT NOT NULL DEFAULT '专注',
                activity TEXT NOT NULL DEFAULT '',
                status_line TEXT NOT NULL DEFAULT '',
                current_lat REAL NOT NULL DEFAULT 0.0,
                current_lng REAL NOT NULL DEFAULT 0.0,
                transit_json TEXT,
                last_slice_text TEXT NOT NULL DEFAULT '',
                last_slice_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            INSERT INTO presence_state VALUES (
                'role_old', 'w_old', 'p_origin', NULL, 'staying', 'observing', 0,
                'focused', '专注', '', '', 36.06, 120.38, NULL, '', '', '2025-01-01T00:00:00Z'
            );

            CREATE TABLE place_memories (
                memory_id TEXT PRIMARY KEY,
                role_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                place_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                visibility TEXT NOT NULL DEFAULT 'public',
                metadata_json TEXT NOT NULL DEFAULT '{}'
            );
            INSERT INTO place_memories VALUES (
                'mem_old', 'role_old', 'w_old', 'p_origin', '旧记忆', '永不丢失', '2025-01-01T00:00:00Z', 'public', '{}'
            );

            CREATE TABLE ui_prefs (
                pref_key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO ui_prefs VALUES ('route_line_mode', '"ground_xray"', '2025-01-01T00:00:00Z');
            INSERT INTO ui_prefs VALUES ('dismissed_hints', '["tip_a"]', '2025-01-01T00:00:00Z');

            CREATE TABLE travel_album (
                entry_id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                place_id TEXT NOT NULL DEFAULT '',
                place_name TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                room_name TEXT NOT NULL DEFAULT '',
                image_url TEXT NOT NULL DEFAULT '',
                cache_key TEXT NOT NULL DEFAULT '',
                caption TEXT NOT NULL DEFAULT '',
                weather_label TEXT NOT NULL DEFAULT '',
                mood_label TEXT NOT NULL DEFAULT '',
                mood_summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            INSERT INTO travel_album VALUES (
                'alb_legacy', 'w_old', 'p_origin', '老书屋', '青岛', '', '/img/1.png', 'ck1',
                '步行前往海滨栈桥 · 途中', '晴', '平静', '', '2025-01-01T01:00:00Z'
            );
            """
        )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0

    # First open upgrades 0 -> SCHEMA_VERSION losslessly
    st = MapStorage(db_path)
    try:
        assert st.schema_version == SCHEMA_VERSION
        world = st.get_world("w_old")
        assert world is not None and world.name == "Old World"
        assert len(st.list_places("w_old")) == 2
        assert st.get_indoor_space("sp_1") is not None
        assert len(st.list_edges("w_old")) == 1
        assert st.list_edges("w_old")[0].origin == "unknown"
        assert st.get_presence("role_old").current_place_id == "p_origin"
        assert [m.memory_id for m in st.list_place_memories("w_old")] == ["mem_old"]
        assert st.get_ui_pref("route_line_mode") == "ground_xray"
        assert st.get_ui_pref("dismissed_hints") == ["tip_a"]

        # Legacy commute row preserved and backfilled to destination place
        with sqlite3.connect(str(db_path)) as chk:
            assert chk.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
            row = chk.execute(
                "SELECT place_id, place_name, legacy_commute, owner_key, role_id FROM travel_album WHERE entry_id='alb_legacy'"
            ).fetchone()
            assert row is not None
            assert row[0] == "p_dest"
            assert row[1] == "在途 · 前往 海滨栈桥"
            assert row[2] == 0
            assert row[3] == ""
            assert row[4] == ""

            # Verify migrated columns exist across upgraded tables
            for tbl, expected_col in (
                ("worlds", "canon_json"),
                ("indoor_spaces", "pets_json"),
                ("presence_state", "co_present_expires_at"),
                ("transit_edges", "origin"),
                ("place_memories", "owner_key"),
                ("travel_album", "role_id"),
                ("travel_album", "capture_json"),
                ("ui_prefs", "role_id"),
                ("itinerary_legs", "calendar_date"),
                ("world_snapshots", "summary_json"),
            ):
                cols = {r[1] for r in chk.execute(f"PRAGMA table_info({tbl})").fetchall()}
                assert expected_col in cols, f"missing migrated column {tbl}.{expected_col}"
            pk_cols = [
                c
                for _, c in sorted(
                    (r[5], r[1]) for r in chk.execute("PRAGMA table_info(ui_prefs)").fetchall() if r[5]
                )
            ]
            assert pk_cols == ["role_id", "pref_key"]
    finally:
        st.close()

    pre_owner_baks = list(tmp_path.glob("legacy_v0.sqlite3.*.pre_owners.bak"))
    assert len(pre_owner_baks) == 1

    # Second open is 100% idempotent (no second backup, version stays SCHEMA_VERSION, zero data loss)
    st2 = MapStorage(db_path)
    try:
        assert st2.schema_version == SCHEMA_VERSION
        assert st2.get_world("w_old").name == "Old World"
        assert st2.get_ui_pref("route_line_mode") == "ground_xray"
        assert len(st2.list_places("w_old")) == 2
    finally:
        st2.close()
    assert len(list(tmp_path.glob("legacy_v0.sqlite3.*.pre_owners.bak"))) == 1


# ------------------------------------------------------------------ Purity & Zero-Logging AST guards
def test_core_and_storage_parts_purity_ast_guard() -> None:
    core_files = sorted(p for p in (ROOT / "core").rglob("*.py") if "__pycache__" not in p.parts)
    storage_part_files = [p for p in core_files if "storage_parts" in p.parts]
    assert len(storage_part_files) >= 8

    violations: list[str] = []
    for path in core_files:
        rel = path.relative_to(ROOT).as_posix()
        parts = Path(rel).with_suffix("").parts
        pkg_parts = tuple(parts[:-1])
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in FORBIDDEN_CORE_ROOTS:
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    root_mod = (node.module or "").split(".")[0]
                    if root_mod in FORBIDDEN_CORE_ROOTS:
                        violations.append(f"{rel}:{node.lineno}: from {node.module} import ...")
                else:
                    resolved = _resolve_relative(pkg_parts, node.level, node.module)
                    if resolved is None:
                        violations.append(f"{rel}:{node.lineno}: relative import escapes root")
                    elif resolved and resolved[0] in FORBIDDEN_CORE_ROOTS:
                        violations.append(f"{rel}:{node.lineno}: relative forbidden {resolved[0]}")
                    elif not resolved:
                        for alias in node.names:
                            if alias.name in FORBIDDEN_CORE_ROOTS:
                                violations.append(f"{rel}:{node.lineno}: relative forbidden {alias.name}")
            elif isinstance(node, ast.Call):
                func = node.func
                fname = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
                if fname in _DYNAMIC_IMPORT_FUNCS and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        target = arg0.value.strip()
                        if target.startswith("."):
                            lvl = len(target) - len(target.lstrip("."))
                            resolved = _resolve_relative(pkg_parts, lvl, target.lstrip(".") or None)
                            if resolved is None or (resolved and resolved[0] in FORBIDDEN_CORE_ROOTS):
                                violations.append(f"{rel}:{node.lineno}: dynamic {fname}({target!r})")
                        elif target.split(".")[0] in FORBIDDEN_CORE_ROOTS:
                            violations.append(f"{rel}:{node.lineno}: dynamic {fname}({target!r})")
                    elif fname in {"import_module", "__import__"}:
                        violations.append(f"{rel}:{node.lineno}: non-literal dynamic {fname}(...)")

    assert violations == [], "Core purity violations:\n" + "\n".join(violations)


def test_zero_stdlib_logging_across_all_python_files() -> None:
    violations: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "logging" or alias.name.startswith("logging."):
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.module and (node.module == "logging" or node.module.startswith("logging.")):
                    violations.append(f"{rel}:{node.lineno}: from {node.module} import ...")
            elif isinstance(node, ast.Attribute) and node.attr in ("getLogger", "basicConfig"):
                violations.append(f"{rel}:{node.lineno}: .{node.attr}")
    assert violations == [], "Native stdlib logging is forbidden (use core.diagnostics):\n" + "\n".join(violations)
