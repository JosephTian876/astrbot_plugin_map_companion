"""Thread-safe SQLite (WAL mode) persistence for astrbot_plugin_map_companion.

Tables:
  - worlds
  - places
  - indoor_spaces
  - transit_edges
  - presence_state
  - journey_logs
  - photo_pins
  - place_memories
  - quota_ledger
  - proactive_candidates
  - scene_messages
  - runtime_settings
  - ui_prefs (role-scoped: PRIMARY KEY (role_id, pref_key))
  - art_jobs, travel_album (role-scoped), scene_auto_art_state, itinerary_legs
  - indoor_revisions / indoor_proposals, town_layouts / town_revisions, world_snapshots

Durable vs disposable split (Plan-A M3):

  - ``<data_dir>/world.sqlite3``        durable world state (everything above; WAL; ``backup_to``)
  - ``<data_dir>/cache/tiles.sqlite3``  regenerable caches (``CACHE_TABLES``: tile_cache with LRU
    eviction respecting ``tile_cache_max_mb``, route_cache with TTL)

``MapStorage.for_data_dir(data_dir)`` opens the split layout and migrates a legacy single-file
``map_companion.sqlite3`` zero-loss (row counts verified; original kept as
``map_companion.sqlite3.pre_split.bak``). ``MapStorage(db_path)`` stays 100% backward compatible:
without ``cache_db_path`` the caches live in the same file as before.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config_defaults import DEFAULT_TILE_CACHE_MAX_MB
from . import diagnostics
from .photo_autonomy import clean_photo_metadata
from .world_models import (
    IndoorSpace,
    JourneyLog,
    PhotoPin,
    PlaceMemory,
    PlaceNode,
    PresenceState,
    ProactiveCandidate,
    SceneMessage,
    TransitEdge,
    World,
    new_id,
    utc_now_iso,
)

WORLD_DB_FILENAME = "world.sqlite3"
CACHE_DIRNAME = "cache"
TILE_CACHE_DB_FILENAME = "tiles.sqlite3"
LEGACY_DB_FILENAME = "map_companion.sqlite3"
PRE_SPLIT_BACKUP_SUFFIX = ".pre_split.bak"

# Disposable, regenerable tables that live in ``cache/tiles.sqlite3`` (never in ``world.sqlite3``).
CACHE_TABLES: tuple[str, ...] = ("tile_cache", "route_cache")
# Per-role state tables that gained a ``role_id TEXT NOT NULL DEFAULT ''`` column in Plan-A M2.
ROLE_SCOPED_MIGRATED_TABLES: tuple[str, ...] = ("travel_album", "ui_prefs")
PRIVATE_TABLES = ("photo_pins", "place_memories", "scene_messages", "art_jobs", "travel_album", "proactive_candidates", "indoor_proposals", "itinerary_legs")

# Legacy commute postcard caption pattern (v3.4.0 idempotent backfill)
_LEGACY_COMMUTE_CAPTION_RE = re.compile(r"^(.+?)前往(.+?)(?:\s*·\s*.*)?$")
_COMMUTE_PREFIX_MODES: tuple[str, ...] = (
    "步行",
    "骑行",
    "有轨电车",
    "公交",
    "地铁",
    "打车",
    "乘车",
    "城际铁路",
    "高铁",
    "轮渡",
    "直飞航班",
    "航班",
    "飞机",
    "火车",
    "旅途",
    "林间小径",
    "航空走廊",
    "高铁走廊",
    "城际铁路走廊",
    "城际干线走廊",
)


def _strip_bilingual_paren(text: str) -> str:
    return re.sub(r"\s*[\(（][^)）]*[\)）]\s*", "", str(text or "")).strip()

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS client_scope_key (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    salt BLOB NOT NULL
);
INSERT OR IGNORE INTO client_scope_key(singleton,salt) VALUES(1,randomblob(32));

CREATE TABLE IF NOT EXISTS world_presence_history (
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    presence_json TEXT NOT NULL,
    PRIMARY KEY (role_id, world_id)
);

CREATE TABLE IF NOT EXISTS place_request_receipts (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    record_id TEXT NOT NULL,
    PRIMARY KEY(owner_key,role_id,request_id)
);

CREATE TABLE IF NOT EXISTS indoor_request_receipts (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    intent TEXT NOT NULL,
    world_id TEXT NOT NULL,
    space_id TEXT NOT NULL,
    layout_rev INTEGER NOT NULL,
    PRIMARY KEY(owner_key,role_id,request_id)
);

CREATE TABLE IF NOT EXISTS transfer_receipts (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    intent TEXT NOT NULL,
    preview_hash TEXT NOT NULL,
    world_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (owner_key,role_id,request_id)
);

CREATE TABLE IF NOT EXISTS world_imports (
    role_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    world_id TEXT NOT NULL,
    rollback_snapshot_id TEXT NOT NULL,
    PRIMARY KEY (role_id, request_id)
);

CREATE TABLE IF NOT EXISTS worlds (
    world_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    role_name TEXT NOT NULL,
    name TEXT NOT NULL,
    tagline TEXT NOT NULL DEFAULT '',
    aesthetic_hint TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'real',
    active_renderer TEXT NOT NULL DEFAULT 'auto',
    realism_level INTEGER NOT NULL DEFAULT 1,
    theme_id TEXT NOT NULL DEFAULT 'muji_paper',
    default_center_json TEXT NOT NULL DEFAULT '{}',
    default_city_json TEXT NOT NULL DEFAULT '{}',
    vector_map_json TEXT NOT NULL DEFAULT '{}',
    world_familiarity TEXT NOT NULL DEFAULT 'mostly_known',
    discovered_place_ids_json TEXT NOT NULL DEFAULT '[]',
    schema_version INTEGER NOT NULL DEFAULT 2,
    template_id TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    canon_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS places (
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

CREATE INDEX IF NOT EXISTS idx_places_world_id ON places(world_id);

CREATE TABLE IF NOT EXISTS indoor_spaces (
    space_id TEXT PRIMARY KEY,
    place_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    name TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    theme TEXT NOT NULL DEFAULT 'muji_paper',
    viewbox TEXT NOT NULL DEFAULT '0 0 640 440',
    exterior_label TEXT NOT NULL DEFAULT '',
    backdrop_mode TEXT NOT NULL DEFAULT 'vector',
    backdrop_image_url TEXT NOT NULL DEFAULT '',
    backdrop_cache_key TEXT NOT NULL DEFAULT '',
    ai_backdrop_url TEXT NOT NULL DEFAULT '',
    ai_backdrop_key TEXT NOT NULL DEFAULT '',
    custom_backdrop_url TEXT NOT NULL DEFAULT '',
    custom_backdrop_key TEXT NOT NULL DEFAULT '',
    rooms_json TEXT NOT NULL DEFAULT '[]',
    floors_json TEXT NOT NULL DEFAULT '[]',
    is_mobile_base INTEGER NOT NULL DEFAULT 0,
    mobile_base_kind TEXT NOT NULL DEFAULT '',
    mobile_base_label TEXT NOT NULL DEFAULT '',
    origin_kind TEXT NOT NULL DEFAULT '',
    archetype TEXT NOT NULL DEFAULT '',
    designed_by TEXT NOT NULL DEFAULT '',
    vision_review_json TEXT NOT NULL DEFAULT '',
    render_mode TEXT NOT NULL DEFAULT '3d',
    layout_rev INTEGER NOT NULL DEFAULT 1,
    house_style TEXT NOT NULL DEFAULT '',
    palette_json TEXT NOT NULL DEFAULT '{}',
    lighting_json TEXT NOT NULL DEFAULT '{}',
    voxels_json TEXT NOT NULL DEFAULT '{}',
    wall_materials_json TEXT NOT NULL DEFAULT '{}',
    floor_materials_json TEXT NOT NULL DEFAULT '{}',
    wall_display_mode TEXT NOT NULL DEFAULT 'cutaway',
    floor_stack_mode TEXT NOT NULL DEFAULT 'single',
    roof_style TEXT NOT NULL DEFAULT 'none',
    pets_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_indoor_spaces_world_id ON indoor_spaces(world_id);

CREATE TABLE IF NOT EXISTS transit_edges (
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
    origin TEXT NOT NULL DEFAULT 'unknown',
    PRIMARY KEY (world_id, edge_id)
);

CREATE INDEX IF NOT EXISTS idx_transit_edges_world_id ON transit_edges(world_id);

CREATE TABLE IF NOT EXISTS spatial_sessions (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    revision INTEGER NOT NULL,
    observed REAL NOT NULL,
    expires_at TEXT NOT NULL,
    controlling INTEGER NOT NULL,
    ended INTEGER NOT NULL,
    PRIMARY KEY(owner_key,role_id,world_id,session_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_active_spatial_control
    ON spatial_sessions(role_id,world_id) WHERE controlling=1;
CREATE INDEX IF NOT EXISTS idx_spatial_latest ON spatial_sessions(role_id,world_id,observed);

CREATE TABLE IF NOT EXISTS presence_state (
    role_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    current_place_id TEXT NOT NULL,
    room_id TEXT,
    state TEXT NOT NULL DEFAULT 'staying',
    presence_mode TEXT NOT NULL DEFAULT 'observing',
    co_present INTEGER NOT NULL DEFAULT 0,
    co_present_expires_at TEXT NOT NULL DEFAULT '',
    mood TEXT NOT NULL DEFAULT 'focused',
    mood_label TEXT NOT NULL DEFAULT '专注',
    custom_mood_note TEXT NOT NULL DEFAULT '',
    activity TEXT NOT NULL DEFAULT '',
    status_line TEXT NOT NULL DEFAULT '',
    current_lat REAL NOT NULL DEFAULT 0.0,
    current_lng REAL NOT NULL DEFAULT 0.0,
    transit_json TEXT,
    queue_revision TEXT NOT NULL DEFAULT '',
    queued_next_place_id TEXT,
    pending_arrival_prompt_json TEXT,
    last_slice_text TEXT NOT NULL DEFAULT '',
    last_slice_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journey_logs (
    log_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL,
    place_name TEXT NOT NULL DEFAULT '',
    arrived_at TEXT NOT NULL,
    day_offset INTEGER NOT NULL DEFAULT 0,
    time_label TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    weather_summary TEXT NOT NULL DEFAULT '',
    slice_text TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'stay',
    visibility TEXT NOT NULL DEFAULT 'public'
);
CREATE INDEX IF NOT EXISTS idx_journey_logs_world_place ON journey_logs(world_id, place_id, arrived_at DESC);

CREATE TABLE IF NOT EXISTS photo_pins (
    capture_json TEXT NOT NULL DEFAULT '{}',
    owner_key TEXT NOT NULL DEFAULT '',
    pin_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    taken_at TEXT NOT NULL,
    thumb_ref TEXT NOT NULL DEFAULT '',
    artifact_id TEXT NOT NULL DEFAULT '',
    palette_json TEXT NOT NULL DEFAULT '[]',
    visibility TEXT NOT NULL DEFAULT 'private_pair'
);
CREATE INDEX IF NOT EXISTS idx_photo_pins_world_place ON photo_pins(world_id, place_id, taken_at DESC);

CREATE TABLE IF NOT EXISTS private_media_files (
    kind TEXT NOT NULL,
    media_key TEXT NOT NULL,
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    pin_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (kind, media_key)
);
CREATE INDEX IF NOT EXISTS idx_media_files_pin ON private_media_files(pin_id);

CREATE TABLE IF NOT EXISTS place_memories (
    owner_key TEXT NOT NULL DEFAULT '',
    memory_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    visibility TEXT NOT NULL DEFAULT 'private_pair',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_place_memories_world_place ON place_memories(world_id, place_id, created_at DESC);

CREATE TABLE IF NOT EXISTS quota_ledger (
    provider TEXT NOT NULL,
    month_key TEXT NOT NULL,
    used_count INTEGER NOT NULL DEFAULT 0,
    hard_cap INTEGER NOT NULL DEFAULT 800,
    session_token TEXT NOT NULL DEFAULT '',
    session_expires_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, month_key)
);

CREATE TABLE IF NOT EXISTS proactive_candidates (
    owner_key TEXT NOT NULL DEFAULT '',
    world_id TEXT NOT NULL DEFAULT '',
    candidate_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    source_owner TEXT NOT NULL DEFAULT 'map.journey',
    thought_origin TEXT NOT NULL DEFAULT 'map_journey_event',
    event_type TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    place_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    resonance_score REAL NOT NULL DEFAULT 0.8,
    consumed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_proactive_role ON proactive_candidates(role_id, consumed, occurred_at DESC);

CREATE TABLE IF NOT EXISTS scene_messages (
    owner_key TEXT NOT NULL DEFAULT '',
    id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    created_at TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'scene',
    visibility TEXT NOT NULL DEFAULT 'private_pair'
);
CREATE INDEX IF NOT EXISTS idx_scene_messages_world ON scene_messages(world_id, created_at ASC);

CREATE TABLE IF NOT EXISTS scene_chat_receipts (
    owner_key TEXT NOT NULL,
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    user_message_id TEXT NOT NULL DEFAULT '',
    reply_id TEXT NOT NULL DEFAULT '',
    status_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (owner_key, request_id)
);

CREATE TABLE IF NOT EXISTS journey_receipts (
    journey_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    authority TEXT NOT NULL,
    log_id TEXT UNIQUE,
    memory_id TEXT NOT NULL DEFAULT '',
    memory_status TEXT NOT NULL DEFAULT 'unknown',
    art_key TEXT NOT NULL DEFAULT '',
    photo_status TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_prefs (
    role_id TEXT NOT NULL DEFAULT '',
    pref_key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (role_id, pref_key)
);

CREATE TABLE IF NOT EXISTS art_jobs (
    owner_key TEXT NOT NULL DEFAULT '',
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    role_id TEXT NOT NULL DEFAULT '',
    world_id TEXT NOT NULL DEFAULT '',
    place_id TEXT NOT NULL DEFAULT '',
    space_id TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_art_jobs_status ON art_jobs(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_art_jobs_role_updated ON art_jobs(role_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS travel_album (
    capture_json TEXT NOT NULL DEFAULT '{}',
    owner_key TEXT NOT NULL DEFAULT '',
    entry_id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL DEFAULT '',
    place_name TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    room_name TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    cache_key TEXT NOT NULL DEFAULT '',
    art_key TEXT NOT NULL DEFAULT '',
    legacy_commute INTEGER NOT NULL DEFAULT 0,
    legacy_location_json TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    weather_label TEXT NOT NULL DEFAULT '',
    mood_label TEXT NOT NULL DEFAULT '',
    mood_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    role_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_travel_album_world_created ON travel_album(world_id, created_at DESC);

CREATE TABLE IF NOT EXISTS photo_reservations (
    reservation_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    day_key TEXT NOT NULL,
    triggered_at REAL NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_photo_reservations_scope
    ON photo_reservations(kind, owner_key, role_id, triggered_at DESC);

CREATE TABLE IF NOT EXISTS removed_photo_art (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    art_key TEXT NOT NULL,
    PRIMARY KEY(owner_key,role_id,world_id,art_key)
);

CREATE TABLE IF NOT EXISTS scene_auto_art_state (
    role_id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL DEFAULT '',
    daily_count INTEGER NOT NULL DEFAULT 0,
    last_triggered_ts REAL NOT NULL DEFAULT 0.0,
    last_signature TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_plans (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    local_day TEXT NOT NULL,
    zone TEXT NOT NULL,
    plan_revision TEXT NOT NULL DEFAULT '',
    retry_after REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(owner_key,role_id,world_id,local_day,zone)
);

CREATE TABLE IF NOT EXISTS calendar_receipts (
    owner_key TEXT NOT NULL,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    local_day TEXT NOT NULL,
    zone TEXT NOT NULL,
    revision INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY(owner_key,role_id,world_id,local_day,zone)
);

CREATE TABLE IF NOT EXISTS itinerary_legs (
    id TEXT PRIMARY KEY,
    world_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    place_id TEXT NOT NULL,
    room_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    transit_mode TEXT NOT NULL DEFAULT 'walk',
    planned_depart_at TEXT NOT NULL,
    planned_arrive_at TEXT NOT NULL DEFAULT '',
    dwell_minutes INTEGER NOT NULL DEFAULT 45,
    status TEXT NOT NULL DEFAULT 'planned',
    source TEXT NOT NULL DEFAULT 'autonomous_daily',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_itinerary_legs_world_role
    ON itinerary_legs(world_id, role_id, seq ASC, planned_depart_at ASC);

CREATE TABLE IF NOT EXISTS indoor_revisions (
    rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id TEXT NOT NULL,
    layout_rev INTEGER NOT NULL,
    actor TEXT NOT NULL DEFAULT 'user',
    summary TEXT NOT NULL DEFAULT '',
    narration TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    thumbnail_b64 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_indoor_revisions_space ON indoor_revisions(space_id, layout_rev DESC, rev_id DESC);

CREATE TABLE IF NOT EXISTS indoor_proposals (
    owner_key TEXT NOT NULL DEFAULT '',
    proposal_id TEXT PRIMARY KEY,
    space_id TEXT NOT NULL,
    place_id TEXT NOT NULL DEFAULT '',
    world_id TEXT NOT NULL DEFAULT '',
    room_id TEXT NOT NULL DEFAULT '',
    base_rev INTEGER NOT NULL DEFAULT 1,
    actor TEXT NOT NULL DEFAULT 'bot',
    narration TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    diff_summary_json TEXT NOT NULL DEFAULT '[]',
    ops_json TEXT NOT NULL DEFAULT '[]',
    preview_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_indoor_proposals_space_status ON indoor_proposals(space_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS town_layouts (
    world_id TEXT PRIMARY KEY,
    town_rev INTEGER NOT NULL DEFAULT 1,
    grid_size INTEGER NOT NULL DEFAULT 16,
    style_theme TEXT NOT NULL DEFAULT 'classic',
    render_mode TEXT NOT NULL DEFAULT '3d',
    tiles_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS town_revisions (
    rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
    world_id TEXT NOT NULL,
    town_rev INTEGER NOT NULL,
    actor TEXT NOT NULL DEFAULT 'user',
    summary TEXT NOT NULL DEFAULT '',
    narration TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_town_revisions_world ON town_revisions(world_id, town_rev DESC, rev_id DESC);

CREATE TABLE IF NOT EXISTS world_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    slot_kind TEXT NOT NULL DEFAULT 'manual',
    name TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    bundle_json TEXT NOT NULL,
    presence_json TEXT NOT NULL DEFAULT '{}',
    ui_theme TEXT NOT NULL DEFAULT 'muji_paper',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_world_snapshots_role_kind
    ON world_snapshots(role_id, slot_kind, created_at DESC);

CREATE TABLE IF NOT EXISTS wishlist_pins (
    wishlist_id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL,
    world_id TEXT NOT NULL,
    place_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    city TEXT NOT NULL DEFAULT '',
    region_name TEXT NOT NULL DEFAULT '',
    lat REAL NOT NULL DEFAULT 0.0,
    lng REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'want',
    note TEXT NOT NULL DEFAULT '',
    added_by TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    visited_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wishlist_pins_world_role
    ON wishlist_pins(world_id, role_id, status, updated_at DESC);
"""

# Regenerable caches (``cache/tiles.sqlite3`` in the split layout).
CACHE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tile_cache (
    cache_key TEXT PRIMARY KEY,
    source_key TEXT NOT NULL,
    z INTEGER NOT NULL,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    content_type TEXT NOT NULL,
    payload BLOB NOT NULL,
    size_bytes INTEGER NOT NULL,
    last_accessed REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tile_cache_lru ON tile_cache(last_accessed ASC);

CREATE TABLE IF NOT EXISTS route_cache (
    cache_key TEXT PRIMARY KEY,
    mode TEXT NOT NULL DEFAULT 'walk',
    waypoints_json TEXT NOT NULL DEFAULT '[]',
    distance_km REAL NOT NULL DEFAULT 0.0,
    duration_min REAL NOT NULL DEFAULT 0.0,
    source TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_route_cache_expires ON route_cache(expires_at ASC);
"""


def _count_rows(conn: sqlite3.Connection, table: str) -> int:
    row = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
    return int(row[0]) if row else 0


def _user_tables(conn: sqlite3.Connection) -> list[str]:
    return [
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def migrate_legacy_single_file_db(
    legacy_path: str | Path,
    world_path: str | Path,
) -> dict[str, int]:
    """Zero-loss split of a legacy single-file DB into a durable ``world.sqlite3``.

    Copies EVERY page via the SQLite online backup API (so unknown/future tables and
    columns survive), drops only the disposable ``CACHE_TABLES``, verifies that every
    durable table's row count matches the legacy source, then atomically publishes
    ``world_path``. The legacy file is preserved byte-for-byte as
    ``<legacy>.pre_split.bak`` (renamed; falls back to an online-backup copy when the
    legacy file is still held open). Returns ``{table: row_count}`` of migrated tables.
    Raises ``RuntimeError`` (leaving ``world_path`` absent) on any count mismatch.
    """
    legacy = Path(legacy_path)
    world = Path(world_path)
    world.parent.mkdir(parents=True, exist_ok=True)
    tmp = world.with_name(world.name + ".migrating")
    for stale in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm"), Path(str(tmp) + "-journal")):
        _unlink_quiet(stale)

    src = sqlite3.connect(str(legacy), timeout=30.0)
    try:
        durable = [t for t in _user_tables(src) if t not in CACHE_TABLES]
        expected = {t: _count_rows(src, t) for t in durable}
        dst = sqlite3.connect(str(tmp), timeout=30.0)
        try:
            src.backup(dst)
            for table in CACHE_TABLES:
                dst.execute(f'DROP TABLE IF EXISTS "{table}"')
            dst.commit()
            got = {t: _count_rows(dst, t) for t in _user_tables(dst)}
            if got != expected:
                raise RuntimeError(
                    f"legacy split migration row-count mismatch: expected={expected} got={got}"
                )
            dst.execute("VACUUM")
        finally:
            dst.close()
    except BaseException:
        for stale in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            _unlink_quiet(stale)
        raise
    finally:
        src.close()

    os.replace(tmp, world)
    _preserve_legacy_db(legacy)
    diagnostics.logger.info(
        "Migrated legacy %s -> %s (%d durable tables, %d rows; caches dropped)",
        legacy.name,
        world.name,
        len(expected),
        sum(expected.values()),
    )
    return expected


def _preserve_legacy_db(legacy: Path) -> Path | None:
    """Keep the legacy DB untouched as ``<legacy>.pre_split.bak`` (rename, else online-backup copy)."""
    bak = legacy.with_name(legacy.name + PRE_SPLIT_BACKUP_SUFFIX)
    if bak.exists():
        return bak
    try:
        os.replace(legacy, bak)
        for side in ("-wal", "-shm"):
            side_src = Path(str(legacy) + side)
            if side_src.exists():
                try:
                    os.replace(side_src, Path(str(bak) + side))
                except OSError:
                    pass
        return bak
    except OSError:
        pass
    # Still held open elsewhere (Windows): take a consistent standalone copy instead.
    try:
        src = sqlite3.connect(str(legacy), timeout=30.0)
        try:
            dst = sqlite3.connect(str(bak))
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return bak
    except Exception:
        try:
            shutil.copy2(legacy, bak)
            return bak
        except OSError:
            diagnostics.logger.warning("Could not preserve legacy DB %s as %s", legacy, bak, exc_info=True)
            return None


def _relocate_legacy_disk_tile_cache(data_dir: Path, cache_dir: Path) -> None:
    """Move the legacy ``<data_dir>/tile_cache/`` disk cache under ``<data_dir>/cache/`` (best effort)."""
    old = data_dir / "tile_cache"
    new = cache_dir / "tile_cache"
    if old.is_dir() and not new.exists():
        try:
            os.replace(old, new)
        except OSError:
            diagnostics.logger.debug("Disk tile cache relocation skipped", exc_info=True)


def _clean_role(role_id: str | None) -> str:
    return str(role_id or "").strip()


MAX_REVISION_THUMBNAIL_BYTES: int = 96 * 1024  # 96 KiB safety ceiling per revision snapshot
_ALLOWED_THUMB_DATA_PREFIXES: tuple[str, ...] = (
    "data:image/jpeg;base64,",
    "data:image/jpg;base64,",
    "data:image/png;base64,",
    "data:image/webp;base64,",
)


def normalize_revision_thumbnail_b64(raw: Any) -> str:
    """Validate and bound an optional indoor revision thumbnail to ``<= 96 KB``.

    Rejects unsafe MIME types (e.g. SVG/HTML) and oversized payloads cleanly
    by returning ``""`` so room edits never fail or store corrupted base64.
    """
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in ("<", ">", "\x00", "\r", "\n", "\t")):
        return ""
    low = cleaned.lower()
    if low.startswith("data:"):
        if not any(low.startswith(prefix) for prefix in _ALLOWED_THUMB_DATA_PREFIXES):
            return ""
    elif ":" in cleaned[:24]:
        # Reject javascript:, http:, file:, etc.
        return ""
    if len(cleaned.encode("utf-8")) > MAX_REVISION_THUMBNAIL_BYTES:
        return ""
    return cleaned


def _loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


class MapStorage:
    """Thread-safe SQLite WAL persistence layer."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        tile_cache_max_mb: int = DEFAULT_TILE_CACHE_MAX_MB,
        cache_db_path: str | Path | None = None,
    ) -> None:
        """Open the durable DB at ``db_path``.

        ``cache_db_path=None`` (legacy/back-compat) keeps the regenerable cache tables in the
        SAME file and connection. A distinct ``cache_db_path`` opens a second WAL connection
        for ``CACHE_TABLES`` and guarantees they are absent from the durable DB.
        """
        self.private_owner: Callable[[str | None], str | None] = lambda _: "standalone"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.tile_cache_max_mb = max(8, int(tile_cache_max_mb))
        self._lock = threading.RLock()
        self._tx_depth: int = 0
        self._commit_listeners: list[Callable[[], None]] = []
        self.on_world_switched: Callable[[str, str], None] | None = None
        self._write_revision: int = 1
        self._last_maintenance_ts: float = time.monotonic()
        self._tile_cache_bytes: int | None = None
        self._conn = self._open_wal_connection(self.db_path)
        split = cache_db_path is not None and (
            Path(cache_db_path).resolve() != self.db_path.resolve()
        )
        self.cache_db_path: Path = Path(cache_db_path) if split else self.db_path
        self.cache_dir: Path = self.cache_db_path.parent
        self.data_dir: Path = self.db_path.parent
        if split:
            self.cache_db_path.parent.mkdir(parents=True, exist_ok=True)
            self._cache_conn = self._open_wal_connection(self.cache_db_path)
            self._cache_lock = threading.RLock()
        else:
            self._cache_conn = self._conn
            self._cache_lock = self._lock
        self.is_split = bool(split)
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._migrate_private_owners()
            self._conn.executescript(SCHEMA_SQL)
            self.client_scope_salt = self._conn.execute("SELECT salt FROM client_scope_key WHERE singleton=1").fetchone()[0]
            self._migrate_v2_columns()
            self._migrate_role_scoping()
            self._migrate_legacy_commute_album_titles_locked()
            if split:
                for table in CACHE_TABLES:
                    self._conn.execute(f'DROP TABLE IF EXISTS "{table}"')
            self._mark_stale_art_jobs_interrupted_locked()
        with self._cache_lock:
            self._cache_conn.executescript(CACHE_SCHEMA_SQL)
            self._init_tile_cache_bytes_locked()

    @staticmethod
    def _open_wal_connection(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(path),
            check_same_thread=False,
            isolation_level=None,  # explicit transactions for atomic ops
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA cache_size=-32000;")
        try:
            conn.execute("PRAGMA mmap_size=67108864;")
        except sqlite3.OperationalError:
            pass
        conn.execute("PRAGMA wal_autocheckpoint=500;")
        conn.execute("PRAGMA journal_size_limit=8388608;")
        return conn

    @property
    def write_revision(self) -> int:
        """Monotonic revision advancing on every durable SQLite mutation or manual bump."""
        with self._lock:
            try:
                total = int(self._conn.total_changes)
            except Exception:
                total = 0
            return self._write_revision + total

    def bump_revision(self) -> int:
        with self._lock:
            self._write_revision += 1
            return self.write_revision

    @contextlib.contextmanager
    def transaction(self):
        """Wrap multi-row writes atomically inside ``BEGIN IMMEDIATE ... COMMIT`` (re-entrant)."""
        with self._lock:
            outer = self._tx_depth == 0
            if outer:
                self._conn.execute("BEGIN IMMEDIATE;")
            checkpoint = len(self._commit_listeners)
            self._tx_depth += 1
            try:
                yield self._conn
                if outer:
                    self._conn.execute("COMMIT;")
                    listeners, self._commit_listeners = self._commit_listeners, []
            except BaseException:
                del self._commit_listeners[checkpoint:]
                if outer:
                    try:
                        self._conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                raise
            finally:
                self._tx_depth -= 1
        if outer:
            for notify in listeners:
                try:
                    notify()
                except Exception as exc:
                    diagnostics.logger.warning("Map notification unavailable: %s", type(exc).__name__)

    def after_commit(self, notify: Callable[[], None]) -> None:
        """Only notify observers after the surrounding durable change is visible."""
        with self._lock:
            if self._tx_depth:
                self._commit_listeners.append(notify)
                return
        notify()

    def _tuning_connections(self):
        yield "sqlite_conn", self._conn, self._lock
        if self._cache_conn is not self._conn:
            yield "sqlite_cache_conn", self._cache_conn, self._cache_lock

    def database_tuning(self) -> dict[str, tuple[int, int]]:
        values = {}
        for name, conn, lock in self._tuning_connections():
            with lock:
                values[name] = (
                    int(conn.execute("PRAGMA cache_size").fetchone()[0]),
                    int(conn.execute("PRAGMA synchronous").fetchone()[0]),
                )
        return values

    def restore_database_tuning(self, values: dict[str, tuple[int, int]]) -> None:
        for name, conn, lock in self._tuning_connections():
            with lock:
                size, sync = values[name]
                conn.execute(f"PRAGMA cache_size = {int(size)}")
                conn.execute(f"PRAGMA synchronous = {int(sync)}")

    def apply_database_tuning(self, cache_mb: int, sync: str) -> dict[str, Any]:
        if sync not in ("NORMAL", "FULL") or int(cache_mb) <= 0:
            raise ValueError("数据库缓存或同步级别无效。")
        previous = self.database_tuning()
        applied = {}
        try:
            for name, conn, lock in self._tuning_connections():
                with lock:
                    conn.execute(f"PRAGMA cache_size = -{int(cache_mb) * 1024}")
                    conn.execute(f"PRAGMA synchronous = {sync}")
                applied[name] = {"cache_mb": cache_mb, "synchronous": sync}
        except BaseException:
            self.restore_database_tuning(previous)
            raise
        return applied

    def maintenance_checkpoint(self, *, truncate: bool = True, optimize: bool = True) -> dict[str, Any]:
        """Run WAL checkpoint (TRUNCATE by default) and ``PRAGMA optimize`` on durable & cache DBs."""
        mode = "TRUNCATE" if truncate else "PASSIVE"
        result: dict[str, Any] = {"mode": mode, "durable": None, "cache": None, "optimized": False}
        with self._lock:
            try:
                row = self._conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
                if row is not None:
                    result["durable"] = tuple(row)
                if optimize:
                    self._conn.execute("PRAGMA optimize;")
                    result["optimized"] = True
            except Exception as exc:
                diagnostics.logger.debug("Durable SQLite maintenance checkpoint skipped: %s", type(exc).__name__)
            self._last_maintenance_ts = time.monotonic()
        if self._cache_conn is not self._conn:
            with self._cache_lock:
                try:
                    row = self._cache_conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
                    if row is not None:
                        result["cache"] = tuple(row)
                    if optimize:
                        self._cache_conn.execute("PRAGMA optimize;")
                except Exception as exc:
                    diagnostics.logger.debug("Cache SQLite maintenance checkpoint skipped: %s", type(exc).__name__)
        return result

    def maybe_run_idle_maintenance(self, *, interval_seconds: float = 900.0) -> dict[str, Any] | None:
        """Run periodic idle WAL checkpoint + ``PRAGMA optimize`` when ``interval_seconds`` have elapsed."""
        if (time.monotonic() - self._last_maintenance_ts) < max(30.0, float(interval_seconds)):
            return None
        return self.maintenance_checkpoint(truncate=True, optimize=True)

    @classmethod
    def for_data_dir(
        cls,
        data_dir: str | Path,
        *,
        tile_cache_max_mb: int = DEFAULT_TILE_CACHE_MAX_MB,
    ) -> MapStorage:
        """Open the durable/disposable split layout under ``data_dir``.

        - durable: ``<data_dir>/world.sqlite3``
        - disposable: ``<data_dir>/cache/tiles.sqlite3`` (+ disk tiles in ``<data_dir>/cache/tile_cache/``)

        When a legacy ``<data_dir>/map_companion.sqlite3`` exists and ``world.sqlite3`` does
        not, every durable row is migrated zero-loss (row counts verified) and the legacy
        file is preserved as ``map_companion.sqlite3.pre_split.bak``. Idempotent on re-run.
        """
        root = Path(data_dir)
        root.mkdir(parents=True, exist_ok=True)
        cache_dir = root / CACHE_DIRNAME
        cache_dir.mkdir(parents=True, exist_ok=True)
        world = root / WORLD_DB_FILENAME
        legacy = root / LEGACY_DB_FILENAME
        if legacy.exists() and not world.exists():
            migrate_legacy_single_file_db(legacy, world)
        _relocate_legacy_disk_tile_cache(root, cache_dir)
        storage = cls(
            world,
            tile_cache_max_mb=tile_cache_max_mb,
            cache_db_path=cache_dir / TILE_CACHE_DB_FILENAME,
        )
        storage.data_dir = root
        return storage

    def backup_to(self, dest_path: str | Path) -> Path:
        """Write a consistent standalone snapshot of the durable DB via the SQLite online backup API.

        Safe while the plugin is live (WAL readers/writers keep working). The snapshot is written to a
        temp file and atomically renamed onto ``dest_path``. Caches are never included in split mode.
        """
        dest = Path(dest_path)
        if dest.resolve() == self.db_path.resolve():
            raise ValueError("backup destination must differ from the live durable database")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        _unlink_quiet(tmp)
        try:
            target = sqlite3.connect(str(tmp))
            try:
                with self._lock:
                    self._conn.backup(target)
            finally:
                target.close()
            os.replace(tmp, dest)
        except BaseException:
            _unlink_quiet(tmp)
            raise
        return dest

    def _migrate_private_owners(self) -> None:
        missing = []
        for table in PRIVATE_TABLES:
            columns = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if columns and "owner_key" not in columns:
                missing.append(table)
        if not missing:
            return
        if any(self._conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in missing):
            snapshot = self.db_path.with_name(f"{self.db_path.name}.{uuid.uuid4().hex}.pre_owners.bak")
            self.backup_to(snapshot)
            with contextlib.closing(sqlite3.connect(str(snapshot))) as check:
                if check.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("旧版地图快照校验失败，已停止迁移。")
        with self.transaction():
            for table in missing:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_key TEXT NOT NULL DEFAULT ''")
                if table == "proactive_candidates":
                    self._conn.execute("ALTER TABLE proactive_candidates ADD COLUMN world_id TEXT NOT NULL DEFAULT ''")

    def _require_owner(self, role_id: str | None) -> str:
        key = self.private_owner(role_id)
        if not key:
            raise ValueError("当前窗口身份不可用，请重新连接后再操作。")
        return key

    def _private_rows(
        self, role_id: str | None, *, include_private: bool = True, allow_public: bool = False,
    ) -> tuple[list[str], list[Any]]:
        owner = self.private_owner(role_id) if include_private else None
        if allow_public:
            clauses = ["(visibility='public' OR owner_key=?)"]
        else:
            clauses = ["owner_key=?"]
        params: list[Any] = [owner]
        if role_id is not None:
            clauses.append("role_id IN ('', ?)" if owner == "standalone" else "role_id=?")
            params.append(_clean_role(role_id))
        return clauses, params

    def _migrate_role_scoping(self) -> None:
        """Plan-A M2: idempotent zero-loss ``role_id`` scoping for per-role tables.

        - ``travel_album``: ``ADD COLUMN role_id TEXT NOT NULL DEFAULT ''`` + index.
        - ``ui_prefs``: rebuilt (transactionally, row count verified) from
          ``PRIMARY KEY (pref_key)`` to ``PRIMARY KEY (role_id, pref_key)``; legacy rows get ``''``.
        Tables already scoped (photo_pins, place_memories, art_jobs, scene_auto_art_state,
        journey_logs, scene_messages, itinerary_legs, world_snapshots, ...) are untouched.
        """
        for table in ("photo_pins", "travel_album"):
            names = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            if "capture_json" not in names:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN capture_json TEXT NOT NULL DEFAULT '{{}}'")
        edge_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(transit_edges)")}
        if "origin" not in edge_cols:
            self._conn.execute("ALTER TABLE transit_edges ADD COLUMN origin TEXT NOT NULL DEFAULT 'unknown'")

        album_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(travel_album)").fetchall()}
        if "role_id" not in album_cols:
            self._conn.execute("ALTER TABLE travel_album ADD COLUMN role_id TEXT NOT NULL DEFAULT ''")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_travel_album_role_created ON travel_album(role_id, created_at DESC)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_album_page ON travel_album(owner_key,role_id,world_id,created_at)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_art_jobs_role_updated ON art_jobs(role_id, updated_at DESC)"
        )

        pref_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(ui_prefs)").fetchall()}
        if "role_id" not in pref_cols:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                before = _count_rows(self._conn, "ui_prefs")
                self._conn.execute("DROP TABLE IF EXISTS ui_prefs__role_scoped")
                self._conn.execute(
                    """
                    CREATE TABLE ui_prefs__role_scoped (
                        role_id TEXT NOT NULL DEFAULT '',
                        pref_key TEXT NOT NULL,
                        value_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (role_id, pref_key)
                    )
                    """
                )
                self._conn.execute(
                    """
                    INSERT INTO ui_prefs__role_scoped (role_id, pref_key, value_json, updated_at)
                    SELECT '', pref_key, value_json, updated_at FROM ui_prefs
                    """
                )
                after = _count_rows(self._conn, "ui_prefs__role_scoped")
                if after != before:
                    raise RuntimeError(f"ui_prefs role-scoping migration lost rows: {before} -> {after}")
                self._conn.execute("DROP TABLE ui_prefs")
                self._conn.execute("ALTER TABLE ui_prefs__role_scoped RENAME TO ui_prefs")
                self._conn.execute("COMMIT;")
            except BaseException:
                self._conn.execute("ROLLBACK;")
                raise

    def _migrate_v2_columns(self) -> None:
        """Idempotently add WorldPack v2 & v2.2 columns when upgrading an existing SQLite DB."""
        world_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(worlds)").fetchall()}
        for col, ddl in (
            ("tagline", "TEXT NOT NULL DEFAULT ''"),
            ("aesthetic_hint", "TEXT NOT NULL DEFAULT ''"),
            ("default_city_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("vector_map_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("world_familiarity", "TEXT NOT NULL DEFAULT 'mostly_known'"),
            ("discovered_place_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("schema_version", "INTEGER NOT NULL DEFAULT 2"),
            ("template_id", "TEXT NOT NULL DEFAULT ''"),
            ("canon_json", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if col not in world_cols:
                self._conn.execute(f"ALTER TABLE worlds ADD COLUMN {col} {ddl}")

        indoor_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(indoor_spaces)").fetchall()}
        for col, ddl in (
            ("backdrop_mode", "TEXT NOT NULL DEFAULT 'vector'"),
            ("backdrop_image_url", "TEXT NOT NULL DEFAULT ''"),
            ("backdrop_cache_key", "TEXT NOT NULL DEFAULT ''"),
            ("ai_backdrop_url", "TEXT NOT NULL DEFAULT ''"),
            ("ai_backdrop_key", "TEXT NOT NULL DEFAULT ''"),
            ("custom_backdrop_url", "TEXT NOT NULL DEFAULT ''"),
            ("custom_backdrop_key", "TEXT NOT NULL DEFAULT ''"),
            ("floors_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("is_mobile_base", "INTEGER NOT NULL DEFAULT 0"),
            ("mobile_base_kind", "TEXT NOT NULL DEFAULT ''"),
            ("mobile_base_label", "TEXT NOT NULL DEFAULT ''"),
            ("origin_kind", "TEXT NOT NULL DEFAULT ''"),
            ("archetype", "TEXT NOT NULL DEFAULT ''"),
            ("designed_by", "TEXT NOT NULL DEFAULT ''"),
            ("vision_review_json", "TEXT NOT NULL DEFAULT ''"),
            ("render_mode", "TEXT NOT NULL DEFAULT '3d'"),
            ("layout_rev", "INTEGER NOT NULL DEFAULT 1"),
            ("house_style", "TEXT NOT NULL DEFAULT ''"),
            ("palette_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("lighting_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("voxels_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("wall_materials_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("floor_materials_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("wall_display_mode", "TEXT NOT NULL DEFAULT 'cutaway'"),
            ("floor_stack_mode", "TEXT NOT NULL DEFAULT 'single'"),
            ("roof_style", "TEXT NOT NULL DEFAULT 'none'"),
            ("pets_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col not in indoor_cols:
                self._conn.execute(f"ALTER TABLE indoor_spaces ADD COLUMN {col} {ddl}")

        presence_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(presence_state)").fetchall()}
        for col, ddl in (
            ("queue_revision", "TEXT NOT NULL DEFAULT ''"),
            ("queued_next_place_id", "TEXT"),
            ("pending_arrival_prompt_json", "TEXT"),
            ("custom_mood_note", "TEXT NOT NULL DEFAULT ''"),
            ("co_present_expires_at", "TEXT NOT NULL DEFAULT ''"),
        ):
            if col not in presence_cols:
                self._conn.execute(f"ALTER TABLE presence_state ADD COLUMN {col} {ddl}")

        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_places_world_id ON places(world_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_indoor_spaces_world_id ON indoor_spaces(world_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_transit_edges_world_id ON transit_edges(world_id)")

        album_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(travel_album)").fetchall()}
        if "legacy_commute" not in album_cols:
            self._conn.execute("ALTER TABLE travel_album ADD COLUMN legacy_commute INTEGER NOT NULL DEFAULT 0")
            if "art_key" not in album_cols:
                # Only a pre-art-key schema proves this row predates the modern caption writer.
                self._conn.execute("UPDATE travel_album SET legacy_commute=1")
        if "legacy_location_json" not in album_cols:
            self._conn.execute("ALTER TABLE travel_album ADD COLUMN legacy_location_json TEXT NOT NULL DEFAULT ''")
        if "art_key" not in album_cols:
            self._conn.execute("ALTER TABLE travel_album ADD COLUMN art_key TEXT NOT NULL DEFAULT ''")

        # Idempotently ensure v2.6.0 itinerary_legs table and index exist on upgraded DBs
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS itinerary_legs (
                id TEXT PRIMARY KEY,
                world_id TEXT NOT NULL,
                role_id TEXT NOT NULL,
                seq INTEGER NOT NULL DEFAULT 0,
                place_id TEXT NOT NULL,
                room_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                transit_mode TEXT NOT NULL DEFAULT 'walk',
                planned_depart_at TEXT NOT NULL,
                planned_arrive_at TEXT NOT NULL DEFAULT '',
                dwell_minutes INTEGER NOT NULL DEFAULT 45,
                status TEXT NOT NULL DEFAULT 'planned',
                source TEXT NOT NULL DEFAULT 'autonomous_daily',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_itinerary_legs_world_role
                ON itinerary_legs(world_id, role_id, seq ASC, planned_depart_at ASC)
            """
        )

        leg_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(itinerary_legs)")}
        for name in ("owner_key", "calendar_date", "calendar_timezone", "source_event", "activity_ends_at", "arrived_at"):
            if name not in leg_columns:
                self._conn.execute(f"ALTER TABLE itinerary_legs ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scoped_itinerary "
            "ON itinerary_legs(owner_key,world_id,role_id,source,calendar_date,calendar_timezone,status)"
        )

        # v2.7.0 route_cache now lives in CACHE_SCHEMA_SQL (cache connection; see __init__).

        # Idempotently ensure v2.8.0 indoor_revisions & indoor_proposals tables exist on upgraded DBs
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS indoor_revisions (
                rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
                space_id TEXT NOT NULL,
                layout_rev INTEGER NOT NULL,
                actor TEXT NOT NULL DEFAULT 'user',
                summary TEXT NOT NULL DEFAULT '',
                narration TEXT NOT NULL DEFAULT '',
                snapshot_json TEXT NOT NULL,
                thumbnail_b64 TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        rev_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(indoor_revisions)").fetchall()}
        if "thumbnail_b64" not in rev_cols:
            self._conn.execute("ALTER TABLE indoor_revisions ADD COLUMN thumbnail_b64 TEXT NOT NULL DEFAULT ''")
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_indoor_revisions_space
                ON indoor_revisions(space_id, layout_rev DESC, rev_id DESC)
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS indoor_proposals (
                proposal_id TEXT PRIMARY KEY,
                space_id TEXT NOT NULL,
                place_id TEXT NOT NULL DEFAULT '',
                world_id TEXT NOT NULL DEFAULT '',
                room_id TEXT NOT NULL DEFAULT '',
                base_rev INTEGER NOT NULL DEFAULT 1,
                actor TEXT NOT NULL DEFAULT 'bot',
                narration TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                diff_summary_json TEXT NOT NULL DEFAULT '[]',
                ops_json TEXT NOT NULL DEFAULT '[]',
                preview_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                decided_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_indoor_proposals_space_status
                ON indoor_proposals(space_id, status, created_at DESC)
            """
        )

        # Idempotently ensure v3.1.0 town_layouts & town_revisions tables exist on upgraded DBs
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS town_layouts (
                world_id TEXT PRIMARY KEY,
                town_rev INTEGER NOT NULL DEFAULT 1,
                grid_size INTEGER NOT NULL DEFAULT 16,
                style_theme TEXT NOT NULL DEFAULT 'classic',
                render_mode TEXT NOT NULL DEFAULT '3d',
                tiles_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS town_revisions (
                rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
                world_id TEXT NOT NULL,
                town_rev INTEGER NOT NULL,
                actor TEXT NOT NULL DEFAULT 'user',
                summary TEXT NOT NULL DEFAULT '',
                narration TEXT NOT NULL DEFAULT '',
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_town_revisions_world
                ON town_revisions(world_id, town_rev DESC, rev_id DESC)
            """
        )

        # Idempotently ensure v3.3.0 world_snapshots table & index exist on upgraded DBs
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS world_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                role_id TEXT NOT NULL,
                world_id TEXT NOT NULL,
                slot_kind TEXT NOT NULL DEFAULT 'manual',
                name TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                bundle_json TEXT NOT NULL,
                presence_json TEXT NOT NULL DEFAULT '{}',
                ui_theme TEXT NOT NULL DEFAULT 'muji_paper',
                created_at REAL NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_world_snapshots_role_kind
                ON world_snapshots(role_id, slot_kind, created_at DESC)
            """
        )

        snapshot_columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(world_snapshots)")}
        if "summary_json" not in snapshot_columns:
            self._conn.execute("ALTER TABLE world_snapshots ADD COLUMN summary_json TEXT")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshot_cursor ON world_snapshots(role_id,created_at DESC,snapshot_id DESC)"
        )
        # Backfill gradually; older snapshots outside this batch remain readable on demand.
        pending = self._conn.execute(
            "SELECT snapshot_id, bundle_json, presence_json FROM world_snapshots WHERE summary_json IS NULL LIMIT 32"
        ).fetchall()
        self._conn.executemany(
            "UPDATE world_snapshots SET summary_json=? WHERE snapshot_id=?",
            [(json.dumps(self._snapshot_summary(row["bundle_json"], row["presence_json"]), ensure_ascii=False),
              row["snapshot_id"]) for row in pending],
        )

    def _migrate_legacy_commute_album_titles_locked(self) -> int:
        """v3.4.0 idempotent, zero-loss backfill for legacy commute rows in ``travel_album``.

        Legacy commute postcards saved the departure origin as ``place_name`` / ``place_id``
        while storing ``"{mode_or_origin}前往{destination}[ · phase]"`` in ``caption`` with
        ``room_name == ''``. This migration rewrites ``place_name`` to ``"在途 · 前往 {destination}"``
        and retargets ``place_id`` (and ``city``) to the matching destination place when known.
        """
        rows = self._conn.execute(
            """
            SELECT entry_id, world_id, place_id, place_name, city, room_name, caption
            FROM travel_album
            WHERE legacy_commute=1
            """
        ).fetchall()
        if not rows:
            return 0

        # Fetch each affected world's places only once.
        world_places_cache: dict[str, list[dict[str, str]]] = {}

        def _get_world_places(wid: str) -> list[dict[str, str]]:
            if wid not in world_places_cache:
                p_rows = self._conn.execute(
                    "SELECT place_id, name, city FROM places WHERE world_id=?",
                    (wid,),
                ).fetchall()
                world_places_cache[wid] = [
                    {
                        "place_id": str(r["place_id"] or ""),
                        "name": str(r["name"] or "").strip(),
                        "short_name": _strip_bilingual_paren(str(r["name"] or "")),
                        "city": str(r["city"] or "").strip(),
                    }
                    for r in p_rows
                ]
            return world_places_cache[wid]

        def _match_dest_place(wid: str, dest_name: str) -> dict[str, str] | None:
            clean_dest = dest_name.strip()
            short_dest = _strip_bilingual_paren(clean_dest)
            if not clean_dest:
                return None
            places = _get_world_places(wid)
            exact = [p for p in places if p["name"] == clean_dest]
            matches = exact or [p for p in places if short_dest and p["short_name"] == short_dest]
            return matches[0] if len(matches) == 1 else None

        updates: list[tuple[str, str, str, str, str]] = []
        for r in rows:
            if r["room_name"]:
                continue
            place_name = str(r["place_name"] or "").strip()
            caption = str(r["caption"] or "").strip()
            if not caption or place_name.startswith("在途 · 前往"):
                continue
            m = _LEGACY_COMMUTE_CAPTION_RE.match(caption)
            if not m:
                continue
            prefix = m.group(1).strip()
            dest = m.group(2).strip()
            if not dest:
                continue
            short_place = _strip_bilingual_paren(place_name)
            short_dest = _strip_bilingual_paren(dest)
            if place_name == dest or (short_place and short_place == short_dest):
                continue

            wid = str(r["world_id"] or "").strip()
            cur_pid = str(r["place_id"] or "").strip()
            cur_city = str(r["city"] or "").strip()
            dest_place = _match_dest_place(wid, dest) if wid else None

            prefix_clean = prefix.lstrip("从由自").strip()
            short_prefix = _strip_bilingual_paren(prefix_clean)
            place_matches_origin = bool(
                place_name
                and (
                    place_name == prefix
                    or place_name == prefix_clean
                    or (short_place and short_place == short_prefix)
                )
            )
            prefix_is_transit = any(
                prefix.startswith(mp) or prefix.endswith(mp)
                for mp in _COMMUTE_PREFIX_MODES
            )
            if not dest_place or dest_place["place_id"] == cur_pid:
                continue
            if not place_matches_origin and not (prefix_is_transit and place_name):
                continue

            original = json.dumps(
                {"place_name": place_name, "place_id": cur_pid, "city": cur_city}, ensure_ascii=False
            )
            updates.append((
                f"在途 · 前往 {dest}"[:120], dest_place["place_id"],
                dest_place["city"] or cur_city, original, str(r["entry_id"]),
            ))

        with self.transaction() as conn:
            conn.executemany(
                "UPDATE travel_album SET place_name=?, place_id=?, city=?, legacy_location_json=? "
                "WHERE entry_id=? AND legacy_commute=1", updates,
            )
            # Ambiguous rows stay as they were. A future place rename cannot make them eligible.
            conn.execute("UPDATE travel_album SET legacy_commute=0 WHERE legacy_commute=1")
        diagnostics.logger.info("Backfilled %d legacy commute travel_album titles", len(updates))
        return len(updates)

    def migrate_legacy_commute_album_titles(self) -> int:
        """Public idempotent trigger for the legacy commute travel_album backfill."""
        with self._lock:
            return self._migrate_legacy_commute_album_titles_locked()

    def close(self) -> None:
        with self._lock:
            if self._cache_conn is not self._conn:
                with self._cache_lock:
                    try:
                        self._cache_conn.execute("PRAGMA optimize;")
                    except Exception:
                        pass
                    try:
                        self._cache_conn.close()
                    except Exception:
                        pass
            try:
                self._conn.execute("PRAGMA optimize;")
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ Worlds
    def upsert_world(self, world: World) -> World:
        now = utc_now_iso()
        world.updated_at = now
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO worlds (
                    world_id, role_id, role_name, name, tagline, aesthetic_hint, description, mode,
                    active_renderer, realism_level, theme_id,
                    default_center_json, default_city_json, vector_map_json,
                    world_familiarity, discovered_place_ids_json,
                    schema_version, template_id, tags_json, canon_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id) DO UPDATE SET
                    role_id=excluded.role_id,
                    role_name=excluded.role_name,
                    name=excluded.name,
                    tagline=excluded.tagline,
                    aesthetic_hint=excluded.aesthetic_hint,
                    description=excluded.description,
                    mode=excluded.mode,
                    active_renderer=excluded.active_renderer,
                    realism_level=excluded.realism_level,
                    theme_id=excluded.theme_id,
                    default_center_json=excluded.default_center_json,
                    default_city_json=excluded.default_city_json,
                    vector_map_json=excluded.vector_map_json,
                    world_familiarity=excluded.world_familiarity,
                    discovered_place_ids_json=excluded.discovered_place_ids_json,
                    schema_version=excluded.schema_version,
                    template_id=excluded.template_id,
                    tags_json=excluded.tags_json,
                    canon_json=excluded.canon_json,
                    updated_at=excluded.updated_at
                WHERE worlds.role_id=excluded.role_id
                """,
                (
                    world.world_id,
                    world.role_id,
                    world.role_name,
                    world.name,
                    world.tagline,
                    world.aesthetic_hint,
                    world.description,
                    world.mode,
                    world.active_renderer,
                    int(world.realism_level),
                    world.theme_id,
                    json.dumps(world.default_center, ensure_ascii=False),
                    json.dumps(world.default_city, ensure_ascii=False),
                    json.dumps(world.vector_map, ensure_ascii=False),
                    str(world.world_familiarity or "mostly_known"),
                    json.dumps(list(world.discovered_place_ids), ensure_ascii=False),
                    int(world.schema_version or 2),
                    world.template_id,
                    json.dumps(world.tags, ensure_ascii=False),
                    json.dumps(world.to_dict().get("world_canon") or {}, ensure_ascii=False),
                    world.created_at,
                    world.updated_at,
                ),
            )
            if not cursor.rowcount:
                raise ValueError("世界编号已属于其他角色。")
        return world

    def get_world(self, world_id: str) -> World | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM worlds WHERE world_id=?", (world_id,)).fetchone()
        return self._row_to_world(row) if row else None

    def list_worlds(self, role_id: str | None = None) -> list[World]:
        with self._lock:
            if role_id:
                rows = self._conn.execute(
                    "SELECT * FROM worlds WHERE role_id=? ORDER BY updated_at DESC",
                    (role_id,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM worlds ORDER BY updated_at DESC").fetchall()
        return [self._row_to_world(r) for r in rows]

    @staticmethod
    def _row_to_world(row: sqlite3.Row) -> World:
        keys = set(row.keys())
        return World.from_dict(
            {
                "world_id": row["world_id"],
                "role_id": row["role_id"],
                "role_name": row["role_name"],
                "name": row["name"],
                "tagline": row["tagline"] if "tagline" in keys else "",
                "aesthetic_hint": row["aesthetic_hint"] if "aesthetic_hint" in keys else "",
                "description": row["description"],
                "mode": row["mode"],
                "active_renderer": row["active_renderer"],
                "realism_level": int(row["realism_level"]),
                "theme_id": row["theme_id"],
                "default_center": _loads(row["default_center_json"], {"lat": 36.0671, "lng": 120.3826, "zoom": 13.0}),
                "default_city": _loads(row["default_city_json"], {}) if "default_city_json" in keys else {},
                "vector_map": _loads(row["vector_map_json"], {}) if "vector_map_json" in keys else {},
                "world_familiarity": row["world_familiarity"] if "world_familiarity" in keys else "mostly_known",
                "discovered_place_ids": (
                    _loads(row["discovered_place_ids_json"], [])
                    if "discovered_place_ids_json" in keys
                    else []
                ),
                "schema_version": int(row["schema_version"]) if "schema_version" in keys else 2,
                "template_id": row["template_id"] if "template_id" in keys else "",
                "tags": _loads(row["tags_json"], []),
                "world_canon": _loads(row["canon_json"], {}) if "canon_json" in keys else {},
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    # ------------------------------------------------------------------ Places
    def upsert_place(self, place: PlaceNode) -> PlaceNode:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO places (
                    place_id, world_id, region_name, city, name, subtitle, kind,
                    indoor_or_outdoor, lat, lng, canvas_x, canvas_y, timezone,
                    familiarity_score, visit_count, fog_state, indoor_space_id,
                    backdrop_key, backdrop_url, visual_brief, summary, tags_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id, place_id) DO UPDATE SET
                    region_name=excluded.region_name,
                    city=excluded.city,
                    name=excluded.name,
                    subtitle=excluded.subtitle,
                    kind=excluded.kind,
                    indoor_or_outdoor=excluded.indoor_or_outdoor,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    canvas_x=excluded.canvas_x,
                    canvas_y=excluded.canvas_y,
                    timezone=excluded.timezone,
                    familiarity_score=excluded.familiarity_score,
                    visit_count=excluded.visit_count,
                    fog_state=excluded.fog_state,
                    indoor_space_id=excluded.indoor_space_id,
                    backdrop_key=excluded.backdrop_key,
                    backdrop_url=excluded.backdrop_url,
                    visual_brief=excluded.visual_brief,
                    summary=excluded.summary,
                    tags_json=excluded.tags_json
                """,
                (
                    place.place_id,
                    place.world_id,
                    place.region_name,
                    place.city,
                    place.name,
                    place.subtitle,
                    place.kind,
                    place.indoor_or_outdoor,
                    float(place.lat),
                    float(place.lng),
                    float(place.canvas_x),
                    float(place.canvas_y),
                    place.timezone,
                    float(place.familiarity_score),
                    int(place.visit_count),
                    place.fog_state,
                    place.indoor_space_id,
                    place.backdrop_key,
                    place.backdrop_url,
                    place.visual_brief,
                    place.summary,
                    json.dumps(place.tags, ensure_ascii=False),
                ),
            )
        return place

    def get_place(self, world_id: str, place_id: str) -> PlaceNode | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM places WHERE world_id=? AND place_id=?",
                (world_id, place_id),
            ).fetchone()
        return self._row_to_place(row) if row else None

    def list_places(self, world_id: str) -> list[PlaceNode]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM places WHERE world_id=? ORDER BY visit_count DESC, name ASC",
                (world_id,),
            ).fetchall()
        return [self._row_to_place(r) for r in rows]

    def delete_place(self, world_id: str, place_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM places WHERE world_id=? AND place_id=?",
                (world_id, place_id),
            )
            self._conn.execute(
                "DELETE FROM transit_edges WHERE world_id=? AND (from_place_id=? OR to_place_id=?)",
                (world_id, place_id, place_id),
            )
        return cur.rowcount > 0

    @staticmethod
    def _row_to_place(row: sqlite3.Row) -> PlaceNode:
        return PlaceNode(
            place_id=row["place_id"],
            world_id=row["world_id"],
            region_name=row["region_name"],
            city=row["city"],
            name=row["name"],
            subtitle=row["subtitle"],
            kind=row["kind"],
            indoor_or_outdoor=row["indoor_or_outdoor"],
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            canvas_x=float(row["canvas_x"]),
            canvas_y=float(row["canvas_y"]),
            timezone=row["timezone"],
            familiarity_score=float(row["familiarity_score"]),
            visit_count=int(row["visit_count"]),
            fog_state=row["fog_state"],
            indoor_space_id=row["indoor_space_id"],
            backdrop_key=row["backdrop_key"],
            backdrop_url=row["backdrop_url"],
            visual_brief=row["visual_brief"],
            summary=row["summary"],
            tags=_loads(row["tags_json"], []),
        )

    # ----------------------------------------------------------- Indoor Spaces
    def upsert_indoor_space(
        self,
        space: IndoorSpace,
        *,
        origin_kind: str | None = None,
        archetype: str | None = None,
        designed_by: str | None = None,
        vision_review_json: str | dict[str, Any] | None = None,
    ) -> IndoorSpace:
        space_dict = space.to_dict()
        eff_origin = str(origin_kind if origin_kind is not None else getattr(space, "origin_kind", "") or "").strip()[:32]
        eff_arch = str(archetype if archetype is not None else getattr(space, "archetype", "") or "").strip()[:48]
        eff_designer = str(designed_by if designed_by is not None else getattr(space, "designed_by", "") or "").strip()[:32]
        raw_vr = vision_review_json if vision_review_json is not None else getattr(space, "vision_review_json", "")
        if isinstance(raw_vr, dict):
            eff_vr = json.dumps(raw_vr, ensure_ascii=False)
        else:
            eff_vr = str(raw_vr or "").strip()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO indoor_spaces (
                    space_id, place_id, world_id, name, subtitle,
                    theme, viewbox, exterior_label,
                    backdrop_mode, backdrop_image_url, backdrop_cache_key,
                    ai_backdrop_url, ai_backdrop_key,
                    custom_backdrop_url, custom_backdrop_key,
                    rooms_json, floors_json, is_mobile_base, mobile_base_kind, mobile_base_label,
                    origin_kind, archetype, designed_by, vision_review_json,
                    render_mode, layout_rev, house_style, palette_json, lighting_json, voxels_json,
                    wall_materials_json, floor_materials_json, wall_display_mode, floor_stack_mode, roof_style,
                    pets_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(space_id) DO UPDATE SET
                    place_id=excluded.place_id,
                    world_id=excluded.world_id,
                    name=excluded.name,
                    subtitle=excluded.subtitle,
                    theme=excluded.theme,
                    viewbox=excluded.viewbox,
                    exterior_label=excluded.exterior_label,
                    backdrop_mode=excluded.backdrop_mode,
                    backdrop_image_url=excluded.backdrop_image_url,
                    backdrop_cache_key=excluded.backdrop_cache_key,
                    ai_backdrop_url=excluded.ai_backdrop_url,
                    ai_backdrop_key=excluded.ai_backdrop_key,
                    custom_backdrop_url=excluded.custom_backdrop_url,
                    custom_backdrop_key=excluded.custom_backdrop_key,
                    rooms_json=excluded.rooms_json,
                    floors_json=excluded.floors_json,
                    is_mobile_base=excluded.is_mobile_base,
                    mobile_base_kind=excluded.mobile_base_kind,
                    mobile_base_label=excluded.mobile_base_label,
                    origin_kind=CASE WHEN excluded.origin_kind != '' THEN excluded.origin_kind ELSE indoor_spaces.origin_kind END,
                    archetype=CASE WHEN excluded.archetype != '' THEN excluded.archetype ELSE indoor_spaces.archetype END,
                    designed_by=CASE WHEN excluded.designed_by != '' THEN excluded.designed_by ELSE indoor_spaces.designed_by END,
                    vision_review_json=CASE WHEN excluded.vision_review_json != '' THEN excluded.vision_review_json ELSE indoor_spaces.vision_review_json END,
                    render_mode=excluded.render_mode,
                    layout_rev=excluded.layout_rev,
                    house_style=excluded.house_style,
                    palette_json=excluded.palette_json,
                    lighting_json=excluded.lighting_json,
                    voxels_json=excluded.voxels_json,
                    wall_materials_json=excluded.wall_materials_json,
                    floor_materials_json=excluded.floor_materials_json,
                    wall_display_mode=excluded.wall_display_mode,
                    floor_stack_mode=excluded.floor_stack_mode,
                    roof_style=excluded.roof_style,
                    pets_json=excluded.pets_json
                WHERE indoor_spaces.world_id=excluded.world_id AND indoor_spaces.place_id=excluded.place_id
                """,
                (
                    space.space_id,
                    space.place_id,
                    space.world_id,
                    space.name,
                    space.subtitle,
                    space.theme,
                    space.viewbox,
                    space.exterior_label,
                    space.backdrop_mode,
                    space.backdrop_image_url,
                    space.backdrop_cache_key,
                    space.ai_backdrop_url,
                    space.ai_backdrop_key,
                    space.custom_backdrop_url,
                    space.custom_backdrop_key,
                    json.dumps(space_dict["rooms"], ensure_ascii=False),
                    json.dumps(space_dict["floors"], ensure_ascii=False),
                    1 if space.is_mobile_base else 0,
                    space.mobile_base_kind,
                    space.mobile_base_label,
                    eff_origin,
                    eff_arch,
                    eff_designer,
                    eff_vr,
                    space_dict["render_mode"],
                    int(space_dict["layout_rev"]),
                    space_dict["house_style"],
                    json.dumps(space_dict["palette"], ensure_ascii=False),
                    json.dumps(space_dict["lighting"], ensure_ascii=False),
                    json.dumps(space_dict["voxels"], ensure_ascii=False),
                    json.dumps(space_dict.get("wall_materials") or {}, ensure_ascii=False),
                    json.dumps(space_dict.get("floor_materials") or {}, ensure_ascii=False),
                    str(space_dict.get("wall_display_mode") or "cutaway"),
                    str(space_dict.get("floor_stack_mode") or "single"),
                    str(space_dict.get("roof_style") or "none"),
                    json.dumps(space_dict.get("pets") or [], ensure_ascii=False),
                ),
            )
        if eff_origin:
            setattr(space, "origin_kind", eff_origin)
        if eff_arch:
            setattr(space, "archetype", eff_arch)
        if eff_designer:
            setattr(space, "designed_by", eff_designer)
        if eff_vr:
            setattr(space, "vision_review_json", eff_vr)
        if not cursor.rowcount:
            raise ValueError("室内空间已属于其他世界或地标。")
        return space

    def update_indoor_space_meta(
        self,
        space_id: str,
        *,
        origin_kind: str | None = None,
        archetype: str | None = None,
        designed_by: str | None = None,
        vision_review_json: str | dict[str, Any] | None = None,
    ) -> bool:
        sid = str(space_id or "").strip()
        if not sid:
            return False
        sets: list[str] = []
        vals: list[Any] = []
        if origin_kind is not None:
            sets.append("origin_kind=?")
            vals.append(str(origin_kind).strip()[:32])
        if archetype is not None:
            sets.append("archetype=?")
            vals.append(str(archetype).strip()[:48])
        if designed_by is not None:
            sets.append("designed_by=?")
            vals.append(str(designed_by).strip()[:32])
        if vision_review_json is not None:
            vr_str = json.dumps(vision_review_json, ensure_ascii=False) if isinstance(vision_review_json, dict) else str(vision_review_json)
            sets.append("vision_review_json=?")
            vals.append(vr_str)
        if not sets:
            return False
        vals.append(sid)
        with self._lock:
            cur = self._conn.execute(f"UPDATE indoor_spaces SET {', '.join(sets)} WHERE space_id=?", vals)
            return bool(cur.rowcount)

    @staticmethod
    def _row_to_indoor_space(r: sqlite3.Row) -> IndoorSpace:
        keys = set(r.keys())
        space = IndoorSpace.from_dict(
            {
                "space_id": r["space_id"],
                "place_id": r["place_id"],
                "world_id": r["world_id"],
                "name": r["name"],
                "subtitle": r["subtitle"],
                "theme": r["theme"],
                "viewbox": r["viewbox"],
                "exterior_label": r["exterior_label"],
                "backdrop_mode": r["backdrop_mode"] if "backdrop_mode" in keys else "vector",
                "backdrop_image_url": r["backdrop_image_url"] if "backdrop_image_url" in keys else "",
                "backdrop_cache_key": r["backdrop_cache_key"] if "backdrop_cache_key" in keys else "",
                "ai_backdrop_url": r["ai_backdrop_url"] if "ai_backdrop_url" in keys else "",
                "ai_backdrop_key": r["ai_backdrop_key"] if "ai_backdrop_key" in keys else "",
                "custom_backdrop_url": r["custom_backdrop_url"] if "custom_backdrop_url" in keys else "",
                "custom_backdrop_key": r["custom_backdrop_key"] if "custom_backdrop_key" in keys else "",
                "rooms": _loads(r["rooms_json"], []),
                "floors": _loads(r["floors_json"], []) if "floors_json" in keys else [],
                "is_mobile_base": bool(r["is_mobile_base"]) if "is_mobile_base" in keys else False,
                "mobile_base_kind": r["mobile_base_kind"] if "mobile_base_kind" in keys else "",
                "mobile_base_label": r["mobile_base_label"] if "mobile_base_label" in keys else "",
                "render_mode": r["render_mode"] if "render_mode" in keys else "3d",
                "layout_rev": int(r["layout_rev"]) if "layout_rev" in keys and r["layout_rev"] is not None else 1,
                "house_style": r["house_style"] if "house_style" in keys else "",
                "palette": _loads(r["palette_json"], {}) if "palette_json" in keys else {},
                "lighting": _loads(r["lighting_json"], {}) if "lighting_json" in keys else {},
                "voxels": _loads(r["voxels_json"], {}) if "voxels_json" in keys else {},
                "wall_materials": _loads(r["wall_materials_json"], {}) if "wall_materials_json" in keys else {},
                "floor_materials": _loads(r["floor_materials_json"], {}) if "floor_materials_json" in keys else {},
                "wall_display_mode": r["wall_display_mode"] if "wall_display_mode" in keys else "cutaway",
                "floor_stack_mode": r["floor_stack_mode"] if "floor_stack_mode" in keys else "single",
                "roof_style": r["roof_style"] if "roof_style" in keys else "none",
                "pets": _loads(r["pets_json"], []) if "pets_json" in keys else [],
            }
        )
        setattr(space, "origin_kind", str(r["origin_kind"] or "") if "origin_kind" in keys else "")
        space.assign_legacy_item_ids()
        setattr(space, "archetype", str(r["archetype"] or "") if "archetype" in keys else "")
        setattr(space, "designed_by", str(r["designed_by"] or "") if "designed_by" in keys else "")
        setattr(space, "vision_review_json", str(r["vision_review_json"] or "") if "vision_review_json" in keys else "")
        return space

    def list_indoor_spaces(self, world_id: str) -> list[IndoorSpace]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM indoor_spaces WHERE world_id=?",
                (world_id,),
            ).fetchall()
        return [self._row_to_indoor_space(r) for r in rows]

    def rebind_indoor_space(self, space: IndoorSpace, place_id: str) -> None:
        """Move a known space only when the destination already points back to it."""
        with self._lock:
            changed = self._conn.execute(
                """UPDATE indoor_spaces SET place_id=?,layout_rev=layout_rev+1
                WHERE world_id=? AND place_id=? AND space_id=? AND layout_rev=?
                AND EXISTS (SELECT 1 FROM places p WHERE p.world_id=indoor_spaces.world_id
                    AND p.place_id=? AND p.indoor_space_id=indoor_spaces.space_id)""",
                (place_id, space.world_id, space.place_id, space.space_id, space.layout_rev, place_id),
            )
            if not changed.rowcount:
                raise ValueError("房屋归属已变化，请重新确认。")

    def require_indoor_space(self, space_id: str, world_id: str, place_id: str | None = None) -> IndoorSpace:
        space = self.get_indoor_space(space_id)
        if not space or space.world_id != world_id or (place_id and place_id != space.place_id):
            raise ValueError("室内空间与当前世界或地标不匹配，请重新选择。")
        return space

    def get_indoor_space(self, space_id: str | None) -> IndoorSpace | None:
        if not space_id:
            return None
        with self._lock:
            r = self._conn.execute("SELECT * FROM indoor_spaces WHERE space_id=?", (space_id,)).fetchone()
        if not r:
            return None
        return self._row_to_indoor_space(r)

    # ----------------------------------------------------------- Transit Edges
    def upsert_edge(self, edge: TransitEdge) -> TransitEdge:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO transit_edges (
                    edge_id, world_id, from_place_id, to_place_id, mode,
                    label, duration_min, distance_km, waypoints_json, bidirectional, origin
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id, edge_id) DO UPDATE SET
                    from_place_id=excluded.from_place_id,
                    to_place_id=excluded.to_place_id,
                    mode=excluded.mode,
                    label=excluded.label,
                    duration_min=excluded.duration_min,
                    distance_km=excluded.distance_km,
                    waypoints_json=excluded.waypoints_json,
                    bidirectional=excluded.bidirectional,
                    origin=excluded.origin
                """,
                (
                    edge.edge_id,
                    edge.world_id,
                    edge.from_place_id,
                    edge.to_place_id,
                    edge.mode,
                    edge.label,
                    float(edge.duration_min),
                    float(edge.distance_km),
                    json.dumps(edge.waypoints, ensure_ascii=False),
                    1 if edge.bidirectional else 0,
                    edge.origin,
                ),
            )
        return edge

    def delete_edge(self, world_id: str, edge_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM transit_edges WHERE world_id=? AND edge_id=?",
                (world_id, edge_id),
            )

    def list_edges(self, world_id: str) -> list[TransitEdge]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM transit_edges WHERE world_id=?",
                (world_id,),
            ).fetchall()
        return [
            TransitEdge(
                edge_id=r["edge_id"],
                world_id=r["world_id"],
                from_place_id=r["from_place_id"],
                to_place_id=r["to_place_id"],
                mode=r["mode"],
                label=r["label"],
                duration_min=float(r["duration_min"]),
                distance_km=float(r["distance_km"]),
                waypoints=_loads(r["waypoints_json"], []),
                bidirectional=bool(r["bidirectional"]),
                origin=r["origin"],
            )
            for r in rows
        ]

    def find_edge(self, world_id: str, from_id: str, to_id: str, mode: str | None = None) -> TransitEdge | None:
        edges = self.list_edges(world_id)
        exact_match = None
        fallback_match = None
        for edge in edges:
            forward = edge.from_place_id == from_id and edge.to_place_id == to_id
            reverse = edge.bidirectional and edge.from_place_id == to_id and edge.to_place_id == from_id
            if not (forward or reverse):
                continue
            if mode and edge.mode == mode:
                exact_match = edge
                break
            if fallback_match is None:
                fallback_match = edge
        return exact_match or fallback_match

    # ---------------------------------------------------------- Presence State
    def archived_presence(self, role_id: str, world_id: str) -> PresenceState | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT presence_json FROM world_presence_history WHERE role_id=? AND world_id=?",
                (role_id, world_id),
            ).fetchone()
        return PresenceState.from_dict(json.loads(row[0])) if row else None

    def activate_presence(self, presence: PresenceState) -> PresenceState:
        """Explicitly switch worlds, preserving the previous world's position and journey."""
        with self.transaction() as conn:
            current = self.get_presence(presence.role_id)
            if current and current.world_id != presence.world_id:
                conn.execute(
                    "INSERT OR REPLACE INTO world_presence_history VALUES (?,?,?)",
                    (current.role_id, current.world_id, json.dumps(current.to_dict(), ensure_ascii=False)),
                )
                notify = self.on_world_switched
                if notify:
                    self.after_commit(lambda: notify(current.role_id, current.world_id))
            return self.upsert_presence(presence, activate=True)

    def upsert_presence(self, presence: PresenceState, *, activate: bool = False) -> PresenceState:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO presence_state (
                    role_id, world_id, current_place_id, room_id, state,
                    presence_mode, co_present, co_present_expires_at, mood, mood_label, custom_mood_note, activity,
                    status_line, current_lat, current_lng, transit_json,
                    queue_revision, queued_next_place_id, pending_arrival_prompt_json,
                    last_slice_text, last_slice_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(role_id) DO UPDATE SET
                    world_id=excluded.world_id,
                    current_place_id=excluded.current_place_id,
                    room_id=excluded.room_id,
                    state=excluded.state,
                    presence_mode=excluded.presence_mode,
                    co_present=excluded.co_present,
                    co_present_expires_at=excluded.co_present_expires_at,
                    mood=excluded.mood,
                    mood_label=excluded.mood_label,
                    custom_mood_note=excluded.custom_mood_note,
                    activity=excluded.activity,
                    status_line=excluded.status_line,
                    current_lat=excluded.current_lat,
                    current_lng=excluded.current_lng,
                    transit_json=excluded.transit_json,
                    queue_revision=excluded.queue_revision,
                    queued_next_place_id=excluded.queued_next_place_id,
                    pending_arrival_prompt_json=excluded.pending_arrival_prompt_json,
                    last_slice_text=excluded.last_slice_text,
                    last_slice_at=excluded.last_slice_at,
                    updated_at=excluded.updated_at
                WHERE presence_state.world_id=excluded.world_id OR ?
                """,
                (
                    presence.role_id,
                    presence.world_id,
                    presence.current_place_id,
                    presence.room_id,
                    presence.state,
                    presence.presence_mode,
                    1 if presence.co_present else 0,
                    str(getattr(presence, "co_present_expires_at", "") or ""),
                    presence.mood,
                    presence.mood_label,
                    str(getattr(presence, "custom_mood_note", "") or "")[:80],
                    presence.activity,
                    presence.status_line,
                    float(presence.current_lat),
                    float(presence.current_lng),
                    json.dumps(presence.transit, ensure_ascii=False) if presence.transit is not None else None,
                    presence.queue_revision,
                    presence.queued_next_place_id,
                    (
                        json.dumps(presence.pending_arrival_prompt, ensure_ascii=False)
                        if presence.pending_arrival_prompt is not None
                        else None
                    ),
                    presence.last_slice_text,
                    presence.last_slice_at,
                    presence.updated_at,
                    activate,
                ),
            )
            if not cursor.rowcount:
                raise ValueError("当前世界已切换，请刷新后重试。")
        return presence

    @staticmethod
    def _row_to_presence(r: sqlite3.Row) -> PresenceState:
        keys = set(r.keys())
        return PresenceState(
            role_id=r["role_id"],
            world_id=r["world_id"],
            current_place_id=r["current_place_id"],
            room_id=r["room_id"],
            state=r["state"],
            presence_mode=r["presence_mode"],
            co_present=bool(r["co_present"]),
            co_present_expires_at=(
                str(r["co_present_expires_at"] or "") if "co_present_expires_at" in keys else ""
            ),
            mood=r["mood"],
            mood_label=r["mood_label"],
            custom_mood_note=r["custom_mood_note"] if "custom_mood_note" in keys and r["custom_mood_note"] else "",
            activity=r["activity"],
            status_line=r["status_line"],
            current_lat=float(r["current_lat"]),
            current_lng=float(r["current_lng"]),
            transit=_loads(r["transit_json"], None),
            queue_revision=str(r["queue_revision"] or ""),
            queued_next_place_id=r["queued_next_place_id"] if "queued_next_place_id" in keys else None,
            pending_arrival_prompt=(
                _loads(r["pending_arrival_prompt_json"], None)
                if "pending_arrival_prompt_json" in keys
                else None
            ),
            last_slice_text=r["last_slice_text"],
            last_slice_at=r["last_slice_at"],
            updated_at=r["updated_at"],
        )

    def get_presence(self, role_id: str) -> PresenceState | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM presence_state WHERE role_id=?", (role_id,)).fetchone()
        if not r:
            return None
        return self._row_to_presence(r)

    def list_presences(self) -> list[PresenceState]:
        """List active positions only. Keep unowned legacy rows available for review."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT p.* FROM presence_state p JOIN worlds w "
                "ON w.world_id=p.world_id AND w.role_id=p.role_id"
            ).fetchall()
        return [self._row_to_presence(r) for r in rows]

    def delete_presence(self, role_id: str) -> bool:
        """Delete a single ``presence_state`` row (used to retire stale orphan alias rows)."""
        rid = str(role_id or "").strip()
        if not rid:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM presence_state WHERE role_id=?", (rid,))
            return int(cur.rowcount or 0) > 0

    # ------------------------------------------------------------ Journey Logs
    def add_journey_log(self, log: JourneyLog) -> JourneyLog:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO journey_logs (
                    log_id, role_id, world_id, place_id, place_name, arrived_at,
                    day_offset, time_label, summary, weather_summary, slice_text,
                    mode, visibility
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log.log_id,
                    log.role_id,
                    log.world_id,
                    log.place_id,
                    log.place_name,
                    log.arrived_at,
                    int(log.day_offset),
                    log.time_label,
                    log.summary,
                    log.weather_summary,
                    log.slice_text,
                    log.mode,
                    log.visibility,
                ),
            )
        return log

    def list_journey_logs(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        limit: int = 40,
        include_private: bool = True,
        role_id: str | None = None,
    ) -> list[JourneyLog]:
        clauses = ["world_id=?"]
        params: list[Any] = [world_id]
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        if not include_private:
            clauses.append("visibility = 'public'")
        if role_id is not None:
            clauses.append("role_id IN ('', ?)")
            params.append(_clean_role(role_id))
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM journey_logs WHERE {' AND '.join(clauses)} ORDER BY day_offset DESC, arrived_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            JourneyLog(
                log_id=r["log_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                place_name=r["place_name"],
                arrived_at=r["arrived_at"],
                day_offset=int(r["day_offset"]),
                time_label=r["time_label"],
                summary=r["summary"],
                weather_summary=r["weather_summary"],
                slice_text=r["slice_text"],
                mode=r["mode"],
                visibility=r["visibility"],
            )
            for r in rows
        ]

    def media_file(self, kind: str, key: str) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM private_media_files WHERE kind=? AND media_key=?", (kind, key),
            ).fetchone()

    def register_media_file(self, kind: str, key: str, target: Any, digest: str, *, pin_id: str = "") -> None:
        with self._lock:
            if self.private_owner(target.role_id) != target.owner:
                raise ValueError("当前窗口身份已变更。")
            cur = self._conn.execute(
                """INSERT INTO private_media_files(kind, media_key, owner_key, role_id, world_id, digest, pin_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind,media_key) DO UPDATE SET digest=excluded.digest, pin_id=excluded.pin_id
                WHERE private_media_files.owner_key=excluded.owner_key AND private_media_files.role_id=excluded.role_id
                    AND private_media_files.world_id=excluded.world_id""",
                (kind, key, target.owner, target.role_id, target.world_id, digest, pin_id),
            )
            if not cur.rowcount:
                raise ValueError("无法替换其他窗口的作品。")

    def authorize_media_file(
        self, kind: str, key: str, *, role_id: str = "", world_id: str = "", public: bool = False,
    ) -> str | None:
        """Return the expected content hash only for an authorized live link."""
        with self._lock:
            row = self.media_file(kind, key)
            if not row or (role_id and row["role_id"] != role_id) or (world_id and row["world_id"] != world_id):
                return None
            world = self.get_world(row["world_id"])
            if not world or world.role_id != row["role_id"]:
                return None
            owner = self.private_owner(row["role_id"])
            if row["pin_id"]:
                pin = self._conn.execute(
                    """SELECT visibility FROM photo_pins
                    WHERE pin_id=? AND role_id=? AND world_id=? AND owner_key=?""",
                    (row["pin_id"], row["role_id"], row["world_id"], row["owner_key"]),
                ).fetchone()
                if not pin:
                    return None
                if pin["visibility"] == "public":
                    return row["digest"]
            return row["digest"] if not public and row["owner_key"] == owner else None

    # -------------------------------------------------------------- Photo Pins
    def add_photo_pin(self, pin: PhotoPin) -> PhotoPin:
        owner = self._require_owner(pin.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO photo_pins (
                    owner_key,
                    pin_id, role_id, world_id, place_id, caption, taken_at,
                    thumb_ref, artifact_id, palette_json, visibility, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pin_id) DO UPDATE SET
                    caption=excluded.caption,
                    taken_at=excluded.taken_at,
                    thumb_ref=excluded.thumb_ref,
                    artifact_id=excluded.artifact_id,
                    palette_json=excluded.palette_json,
                    visibility=excluded.visibility
                WHERE photo_pins.owner_key=excluded.owner_key AND photo_pins.role_id=excluded.role_id
                  AND photo_pins.world_id=excluded.world_id AND photo_pins.place_id=excluded.place_id
                """,
                (
                    owner,
                    pin.pin_id,
                    pin.role_id,
                    pin.world_id,
                    pin.place_id,
                    pin.caption,
                    pin.taken_at,
                    pin.thumb_ref,
                    pin.artifact_id,
                    json.dumps(pin.palette, ensure_ascii=False),
                    pin.visibility,
                    json.dumps(clean_photo_metadata(pin.capture), ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return pin

    def list_photo_pins(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        include_private: bool = True,
        owned: bool = False,
        pin_id: str | None = None,
        source: tuple[str, str, str] | None = None,
        limit: int = 50,
        role_id: str | None = None,
    ) -> list[PhotoPin]:
        clauses, params = self._private_rows(role_id, include_private=include_private, allow_public=not owned)
        if pin_id:
            clauses.append("pin_id=?")
            params.append(pin_id)
        if source:
            art_key, sha256, artifact_id = source
            terms = []
            if art_key:
                terms.append("(artifact_id=? OR json_extract(capture_json,'$.art_key')=?)")
                params.extend(("scene_art:" + art_key, art_key))
            if sha256:
                terms.append("json_extract(capture_json,'$.sha256')=?")
                params.append(sha256.lower())
            if artifact_id:
                terms.append("artifact_id=?")
                params.append(artifact_id)
            if not terms:
                return []
            clauses.append("(" + " OR ".join(terms) + ")")
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM photo_pins WHERE {' AND '.join(clauses)} ORDER BY taken_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            PhotoPin(
                capture=_loads(r["capture_json"], {}),
                pin_id=r["pin_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                caption=r["caption"],
                taken_at=r["taken_at"],
                thumb_ref=r["thumb_ref"],
                artifact_id=r["artifact_id"],
                palette=_loads(r["palette_json"], ["#2d3b55", "#d9a96a", "#f4efe6"]),
                visibility=r["visibility"],
            )
            for r in rows
        ]

    def delete_photo_pin(self, pin_id: str, *, role_id: str, world_id: str) -> bool:
        with self.transaction():
            owner = self.private_owner(role_id)
            self._conn.execute(
                """INSERT OR IGNORE INTO removed_photo_art(owner_key,role_id,world_id,art_key)
                SELECT owner_key,role_id,world_id,json_extract(capture_json,'$.art_key') FROM photo_pins
                WHERE pin_id=? AND owner_key=? AND role_id=? AND world_id=?
                AND COALESCE(json_extract(capture_json,'$.art_key'),'')<>''""",
                (pin_id, owner, role_id, world_id),
            )
            result = self._conn.execute(
                "DELETE FROM photo_pins WHERE pin_id=? AND owner_key=? AND role_id=? AND world_id=?",
                (pin_id, owner, role_id, world_id),
            )
            if result.rowcount:
                self._conn.execute("DELETE FROM private_media_files WHERE pin_id=?", (pin_id,))
        return bool(result.rowcount)

    def removed_photo_art(self, role_id: str, world_id: str, art_key: str) -> bool:
        with self._lock:
            return self._conn.execute(
                """SELECT 1 FROM removed_photo_art WHERE owner_key=? AND role_id=? AND world_id=? AND art_key=?""",
                (self.private_owner(role_id), role_id, world_id, art_key),
            ).fetchone() is not None

    # ---------------------------------------------------------- Place Memories
    def add_place_memory(self, mem: PlaceMemory) -> PlaceMemory:
        owner = self._require_owner(mem.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO place_memories (
                    owner_key,
                    memory_id, role_id, world_id, place_id, title, content,
                    created_at, visibility, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    title=excluded.title,
                    content=excluded.content,
                    created_at=excluded.created_at,
                    visibility=excluded.visibility,
                    metadata_json=excluded.metadata_json
                WHERE place_memories.owner_key=excluded.owner_key AND place_memories.role_id=excluded.role_id
                  AND place_memories.world_id=excluded.world_id AND place_memories.place_id=excluded.place_id
                """,
                (
                    owner,
                    mem.memory_id,
                    mem.role_id,
                    mem.world_id,
                    mem.place_id,
                    mem.title,
                    mem.content,
                    mem.created_at,
                    mem.visibility,
                    json.dumps(mem.metadata, ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return mem

    def list_place_memories(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        include_private: bool = True,
        limit: int = 50,
        role_id: str | None = None,
        room_id: str = "",
        room_name: str = "",
        furniture_id: str = "",
        furniture: str = "",
    ) -> list[PlaceMemory]:
        clauses, params = self._private_rows(role_id, include_private=include_private, allow_public=True)
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        order = "created_at DESC, memory_id"
        if room_id or room_name:
            # Prioritize verified room/item metadata before limiting a busy place's history.
            order = """CASE WHEN json_valid(metadata_json) THEN
                CASE WHEN
                    CASE WHEN ? <> '' AND COALESCE(json_extract(metadata_json, '$.geo_room_id'), '') <> ''
                    THEN json_extract(metadata_json, '$.geo_room_id') = ?
                    ELSE ? <> '' AND coalesce(json_extract(metadata_json, '$.geo_room_name'),
                                              json_extract(metadata_json, '$.room_name')) = ? END
                THEN CASE WHEN ? <> '' AND COALESCE(json_extract(metadata_json, '$.furniture_id'), '') <> ''
                    THEN CASE WHEN json_extract(metadata_json, '$.furniture_id') = ? THEN 2 ELSE 1 END
                    WHEN ? <> '' AND coalesce(json_extract(metadata_json, '$.furniture'),
                                              json_extract(metadata_json, '$.geo_anchor_item')) = ? THEN 2
                    ELSE 1 END
                ELSE 0 END ELSE 0 END DESC, """ + order
            params.extend((room_id, room_id, room_name, room_name, furniture_id, furniture_id, furniture, furniture))
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM place_memories WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            PlaceMemory(
                memory_id=r["memory_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                title=r["title"],
                content=r["content"],
                created_at=r["created_at"],
                visibility=r["visibility"],
                metadata=_loads(r["metadata_json"], {}),
            )
            for r in rows
        ]

    def delete_place_memory(self, memory_id: str, *, role_id: str | None = None, world_id: str | None = None) -> bool:
        mid = str(memory_id or "").strip()
        if not mid:
            return False
        clauses, params = self._private_rows(role_id)
        clauses.append("memory_id=?")
        params.append(mid)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        with self._lock:
            cur = self._conn.execute(f"DELETE FROM place_memories WHERE {' AND '.join(clauses)}", params)
        return cur.rowcount > 0

    def get_place_memory(self, memory_id: str, *, role_id: str | None = None, world_id: str | None = None) -> PlaceMemory | None:
        mid = str(memory_id or "").strip()
        if not mid:
            return None
        clauses, params = self._private_rows(role_id)
        clauses.append("memory_id=?")
        params.append(mid)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        with self._lock:
            r = self._conn.execute(f"SELECT * FROM place_memories WHERE {' AND '.join(clauses)}", params).fetchone()
        if r is None:
            return None
        return PlaceMemory(
            memory_id=r["memory_id"],
            role_id=r["role_id"],
            world_id=r["world_id"],
            place_id=r["place_id"],
            title=r["title"],
            content=r["content"],
            created_at=r["created_at"],
            visibility=r["visibility"],
            metadata=_loads(r["metadata_json"], {}),
        )

    # ---------------------------------------------------------- Scene Messages
    def add_scene_message(self, msg: SceneMessage) -> SceneMessage:
        owner = self._require_owner(msg.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO scene_messages (
                    owner_key,
                    id, role_id, world_id, place_id, sender, name,
                    text, timestamp, created_at, mode, visibility
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    sender=excluded.sender,
                    name=excluded.name,
                    text=excluded.text,
                    timestamp=excluded.timestamp,
                    created_at=excluded.created_at,
                    mode=excluded.mode,
                    visibility=excluded.visibility
                WHERE scene_messages.owner_key=excluded.owner_key AND scene_messages.role_id=excluded.role_id
                  AND scene_messages.world_id=excluded.world_id AND scene_messages.place_id=excluded.place_id
                """,
                (
                    owner,
                    msg.id,
                    msg.role_id,
                    msg.world_id,
                    msg.place_id,
                    msg.sender,
                    msg.name,
                    msg.text,
                    msg.timestamp,
                    msg.created_at,
                    msg.mode,
                    msg.visibility,
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return msg

    def list_scene_messages(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        limit: int = 50,
        role_id: str | None = None,
    ) -> list[SceneMessage]:
        clauses, params = self._private_rows(role_id)
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        params.append(max(1, int(limit)))
        sql = (
            f"SELECT * FROM (SELECT *, rowid AS _rid FROM scene_messages WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?) ORDER BY created_at ASC, _rid ASC"
        )
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            SceneMessage(
                id=r["id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                sender=r["sender"],
                name=r["name"],
                text=r["text"],
                timestamp=r["timestamp"],
                created_at=r["created_at"],
                mode=r["mode"],
                visibility=r["visibility"],
            )
            for r in rows
        ]

    # ---------------------------------------------------- Proactive Candidates
    def add_proactive_candidate(self, cand: ProactiveCandidate, *, world_id: str = "") -> ProactiveCandidate:
        with self._lock:
            owner = self.private_owner(cand.role_id)
            presence = self.get_presence(cand.role_id)
            if not owner or not presence:
                return cand
            self._conn.execute(
                """
                INSERT OR IGNORE INTO proactive_candidates (
                    candidate_id, role_id, source_owner, thought_origin, event_type,
                    title, detail, note, place_id, occurred_at, expires_at,
                    resonance_score, consumed, owner_key, world_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cand.candidate_id,
                    cand.role_id,
                    cand.source_owner,
                    cand.thought_origin,
                    cand.event_type,
                    cand.title,
                    cand.detail,
                    cand.note,
                    cand.place_id,
                    cand.occurred_at,
                    cand.expires_at,
                    float(cand.resonance_score),
                    1 if cand.consumed else 0,
                    owner,
                    world_id or presence.world_id,
                ),
            )
        return cand

    def poll_proactive_candidates(
        self,
        role_id: str,
        *,
        since: str | None = None,
        limit: int = 5,
        mark_consumed: bool = False,
    ) -> list[ProactiveCandidate]:
        now_iso = utc_now_iso()
        presence = self.get_presence(role_id)
        if not presence:
            return []
        clauses = ["role_id=?", "owner_key=?", "world_id=?", "consumed=0", "(expires_at='' OR expires_at > ?)"]
        params: list[Any] = [role_id, self.private_owner(role_id), presence.world_id, now_iso]
        if since:
            clauses.append("occurred_at >= ?")
            params.append(since)
        params.append(max(1, min(20, int(limit))))
        sql = f"SELECT * FROM proactive_candidates WHERE {' AND '.join(clauses)} ORDER BY resonance_score DESC, occurred_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            items = [
                ProactiveCandidate(
                    candidate_id=r["candidate_id"],
                    role_id=r["role_id"],
                    source_owner=r["source_owner"],
                    thought_origin=r["thought_origin"],
                    event_type=r["event_type"],
                    title=r["title"],
                    detail=r["detail"],
                    note=r["note"],
                    place_id=r["place_id"],
                    occurred_at=r["occurred_at"],
                    expires_at=r["expires_at"],
                    resonance_score=float(r["resonance_score"]),
                    consumed=bool(r["consumed"]),
                )
                for r in rows
            ]
            if mark_consumed and items:
                ids = [c.candidate_id for c in items]
                placeholders = ",".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE proactive_candidates SET consumed=1 WHERE candidate_id IN ({placeholders})",
                    ids,
                )
        return items

    # ------------------------------------------------------------ Quota Ledger
    def get_quota_record(
        self,
        provider: str,
        month_key: str,
        *,
        default_hard_cap: int = 800,
    ) -> dict[str, Any]:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM quota_ledger WHERE provider=? AND month_key=?",
                (provider, month_key),
            ).fetchone()
            if r is None:
                return {
                    "provider": provider,
                    "month_key": month_key,
                    "used_count": 0,
                    "hard_cap": int(default_hard_cap),
                    "remaining": int(default_hard_cap),
                    "session_token": "",
                    "session_expires_at": "",
                    "updated_at": "",
                }
            cap = int(default_hard_cap)
            used = int(r["used_count"])
            return {
                "provider": r["provider"],
                "month_key": r["month_key"],
                "used_count": used,
                "hard_cap": cap,
                "remaining": max(0, cap - used),
                "session_token": r["session_token"],
                "session_expires_at": r["session_expires_at"],
                "updated_at": r["updated_at"],
            }

    def increment_quota_atomic(
        self,
        *,
        provider: str,
        month_key: str,
        hard_cap: int,
        session_token: str,
        session_expires_at: str,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically check ``used_count < hard_cap`` and increment by 1.

        Returns ``(allowed, quota_record)``. Guarantees strict hard-fuse enforcement
        under concurrent HTTP/WS requests.
        """
        cap = max(0, int(hard_cap))
        now = utc_now_iso()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                r = self._conn.execute(
                    "SELECT used_count, session_token, session_expires_at FROM quota_ledger WHERE provider=? AND month_key=?",
                    (provider, month_key),
                ).fetchone()
                used = int(r["used_count"]) if r else 0
                if used >= cap:
                    self._conn.execute("ROLLBACK;")
                    return False, {
                        "provider": provider,
                        "month_key": month_key,
                        "used_count": used,
                        "hard_cap": cap,
                        "remaining": 0,
                        "session_token": "",
                        "session_expires_at": "",
                        "updated_at": now,
                    }
                new_used = used + 1
                self._conn.execute(
                    """
                    INSERT INTO quota_ledger (
                        provider, month_key, used_count, hard_cap,
                        session_token, session_expires_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(provider, month_key) DO UPDATE SET
                        used_count=excluded.used_count,
                        hard_cap=excluded.hard_cap,
                        session_token=excluded.session_token,
                        session_expires_at=excluded.session_expires_at,
                        updated_at=excluded.updated_at
                    """,
                    (provider, month_key, new_used, cap, session_token, session_expires_at, now),
                )
                self._conn.execute("COMMIT;")
                return True, {
                    "provider": provider,
                    "month_key": month_key,
                    "used_count": new_used,
                    "hard_cap": cap,
                    "remaining": max(0, cap - new_used),
                    "session_token": session_token,
                    "session_expires_at": session_expires_at,
                    "updated_at": now,
                }
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    # -------------------------------------------------------- Tile Cache (LRU)
    def _init_tile_cache_bytes_locked(self) -> int:
        row = self._cache_conn.execute("SELECT COALESCE(SUM(size_bytes), 0) AS total FROM tile_cache").fetchone()
        self._tile_cache_bytes = int(row["total"]) if row else 0
        return self._tile_cache_bytes

    def get_cached_tile(self, cache_key: str) -> tuple[bytes, str] | None:
        now = time.time()
        with self._cache_lock:
            r = self._cache_conn.execute(
                "SELECT payload, content_type FROM tile_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            if not r:
                return None
            self._cache_conn.execute(
                "UPDATE tile_cache SET last_accessed=? WHERE cache_key=?",
                (now, cache_key),
            )
            return bytes(r["payload"]), str(r["content_type"])

    def put_cached_tile(
        self,
        *,
        cache_key: str,
        source_key: str,
        z: int,
        x: int,
        y: int,
        content_type: str,
        payload: bytes,
    ) -> None:
        now = time.time()
        size = len(payload)
        with self._cache_lock:
            if self._tile_cache_bytes is None:
                self._init_tile_cache_bytes_locked()
            prev_row = self._cache_conn.execute(
                "SELECT size_bytes FROM tile_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            prev_size = int(prev_row["size_bytes"]) if prev_row else 0
            self._cache_conn.execute(
                """
                INSERT INTO tile_cache (
                    cache_key, source_key, z, x, y, content_type,
                    payload, size_bytes, last_accessed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    content_type=excluded.content_type,
                    payload=excluded.payload,
                    size_bytes=excluded.size_bytes,
                    last_accessed=excluded.last_accessed
                """,
                (cache_key, source_key, int(z), int(x), int(y), content_type, sqlite3.Binary(payload), size, now, now),
            )
            self._tile_cache_bytes = max(0, int(self._tile_cache_bytes or 0) - prev_size + size)
            if self._tile_cache_bytes > self.tile_cache_max_mb * 1024 * 1024:
                self._evict_tile_cache_lru()

    def _evict_tile_cache_lru(self) -> int:
        max_bytes = self.tile_cache_max_mb * 1024 * 1024
        if self._tile_cache_bytes is None:
            self._init_tile_cache_bytes_locked()
        total = int(self._tile_cache_bytes or 0)
        if total <= max_bytes:
            return 0
        target = int(max_bytes * 0.85)
        evicted = 0
        rows = self._cache_conn.execute(
            "SELECT cache_key, size_bytes FROM tile_cache ORDER BY last_accessed ASC"
        ).fetchall()
        keys_to_delete: list[str] = []
        for r in rows:
            if total <= target:
                break
            keys_to_delete.append(r["cache_key"])
            total -= int(r["size_bytes"])
            evicted += 1
        if keys_to_delete:
            placeholders = ",".join("?" for _ in keys_to_delete)
            self._cache_conn.execute(f"DELETE FROM tile_cache WHERE cache_key IN ({placeholders})", keys_to_delete)
        self._tile_cache_bytes = max(0, total)
        return evicted

    # -------------------------------------------------------- Route Cache (30d TTL)
    def get_cached_route(
        self,
        cache_key: str,
        *,
        now_ts: float | None = None,
    ) -> dict[str, Any] | None:
        key = str(cache_key or "").strip()
        if not key:
            return None
        now = float(now_ts if now_ts is not None else time.time())
        with self._cache_lock:
            row = self._cache_conn.execute(
                "SELECT * FROM route_cache WHERE cache_key=?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) <= now:
                self._cache_conn.execute("DELETE FROM route_cache WHERE cache_key=?", (key,))
                return None
            wps = _loads(row["waypoints_json"], [])
            if not isinstance(wps, list) or len(wps) < 2:
                return None
            return {
                "cache_key": row["cache_key"],
                "mode": str(row["mode"] or "walk"),
                "waypoints": wps,
                "distance_km": float(row["distance_km"] or 0.0),
                "duration_min": float(row["duration_min"] or 0.0),
                "source": str(row["source"] or "route_cache"),
                "created_at": float(row["created_at"] or 0.0),
                "expires_at": float(row["expires_at"] or 0.0),
            }

    def repair_cached_duration(self, key: str, previous: float, corrected: float) -> bool:
        """Repair only the matching legacy route. Preserve its original expiry."""
        with self._cache_lock:
            result = self._cache_conn.execute(
                "UPDATE route_cache SET duration_min=? WHERE cache_key=? AND source='brouter' "
                "AND duration_min=? AND expires_at>?",
                (corrected, key, previous, time.time()),
            )
            return bool(result.rowcount)

    def put_cached_route(
        self,
        *,
        cache_key: str,
        mode: str,
        waypoints: list[list[float]],
        distance_km: float,
        duration_min: float,
        source: str,
        ttl_seconds: float = 30.0 * 86400.0,
        now_ts: float | None = None,
    ) -> None:
        key = str(cache_key or "").strip()
        if not key or not waypoints or len(waypoints) < 2:
            return
        now = float(now_ts if now_ts is not None else time.time())
        exp = now + max(60.0, float(ttl_seconds))
        with self._cache_lock:
            self._cache_conn.execute(
                """
                INSERT INTO route_cache (
                    cache_key, mode, waypoints_json, distance_km, duration_min,
                    source, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    mode=excluded.mode,
                    waypoints_json=excluded.waypoints_json,
                    distance_km=excluded.distance_km,
                    duration_min=excluded.duration_min,
                    source=excluded.source,
                    created_at=excluded.created_at,
                    expires_at=excluded.expires_at
                """,
                (
                    key,
                    str(mode or "walk")[:24],
                    json.dumps(waypoints, ensure_ascii=False),
                    round(float(distance_km or 0.0), 3),
                    round(float(duration_min or 0.0), 2),
                    str(source or "online")[:48],
                    now,
                    exp,
                ),
            )

    def prune_expired_routes(self, *, now_ts: float | None = None) -> int:
        now = float(now_ts if now_ts is not None else time.time())
        with self._cache_lock:
            cur = self._cache_conn.execute("DELETE FROM route_cache WHERE expires_at <= ?", (now,))
            return int(cur.rowcount or 0)

    def list_cached_routes(
        self,
        *,
        limit: int = 256,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """List non-expired cached SQLite routes for bundling into regional offline packs."""
        now = float(now_ts if now_ts is not None else time.time())
        cap = max(1, min(1000, int(limit)))
        with self._cache_lock:
            rows = self._cache_conn.execute(
                "SELECT * FROM route_cache WHERE expires_at > ? ORDER BY created_at DESC LIMIT ?",
                (now, cap),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            wps = _loads(row["waypoints_json"], [])
            if not isinstance(wps, list) or len(wps) < 2:
                continue
            out.append({
                "cache_key": str(row["cache_key"]),
                "mode": str(row["mode"] or "walk"),
                "waypoints": wps,
                "distance_km": float(row["distance_km"] or 0.0),
                "duration_min": float(row["duration_min"] or 0.0),
                "source": str(row["source"] or "route_cache"),
                "created_at": float(row["created_at"] or 0.0),
                "expires_at": float(row["expires_at"] or 0.0),
            })
        return out

    def get_tile_cache_stats(self) -> dict[str, Any]:
        with self._cache_lock:
            r = self._cache_conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total FROM tile_cache"
            ).fetchone()
        total_bytes = int(r["total"]) if r else 0
        return {
            "tile_count": int(r["cnt"]) if r else 0,
            "size_mb": round(total_bytes / (1024 * 1024), 3),
            "max_mb": self.tile_cache_max_mb,
        }

    # -------------------------------------------------------- Runtime Settings
    def save_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runtime_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
            )

    def load_all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM runtime_settings").fetchall()
        return {r["key"]: _loads(r["value_json"], None) for r in rows}

    def list_settings_by_prefix(self, prefix: str) -> dict[str, Any]:
        """Return ``{key: value}`` for every runtime setting whose key starts with ``prefix``."""
        clean = str(prefix or "")
        if not clean:
            return {}
        pattern = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value_json FROM runtime_settings WHERE key LIKE ? ESCAPE '\\'",
                (pattern,),
            ).fetchall()
        return {r["key"]: _loads(r["value_json"], None) for r in rows if str(r["key"]).startswith(clean)}

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM runtime_settings WHERE key=?", (key,)
            ).fetchone()
        if not row:
            return default
        return _loads(row["value_json"], default)

    def delete_setting(self, key: str) -> bool:
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM runtime_settings WHERE key=?", (clean_key,)
            )
        return cur.rowcount > 0

    # ------------------------------------------------------- UI Preferences
    # ``role_id=None`` -> exact legacy behaviour (global ``''`` scope). A role value writes
    # role-scoped rows and reads the exact role first, falling back to legacy ``''`` rows.
    def save_ui_pref(self, key: str, value: Any, *, role_id: str | None = None) -> None:
        clean_key = str(key or "").strip()
        if not clean_key:
            return
        role = _clean_role(role_id)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ui_prefs (role_id, pref_key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(role_id, pref_key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (role, clean_key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
            )

    def load_all_ui_prefs(self, *, role_id: str | None = None) -> dict[str, Any]:
        role = _clean_role(role_id)
        with self._lock:
            if not role:
                rows = self._conn.execute(
                    "SELECT pref_key, value_json FROM ui_prefs WHERE role_id=''"
                ).fetchall()
            else:
                # Legacy '' rows first, then the exact role overlays them.
                rows = self._conn.execute(
                    """
                    SELECT pref_key, value_json FROM ui_prefs
                    WHERE role_id IN ('', ?)
                    ORDER BY CASE WHEN role_id='' THEN 0 ELSE 1 END
                    """,
                    (role,),
                ).fetchall()
        out: dict[str, Any] = {}
        for r in rows:
            out[r["pref_key"]] = _loads(r["value_json"], None)
        return out

    def get_ui_pref(self, key: str, default: Any = None, *, role_id: str | None = None) -> Any:
        clean_key = str(key or "").strip()
        if not clean_key:
            return default
        role = _clean_role(role_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT value_json FROM ui_prefs
                WHERE pref_key=? AND role_id IN ('', ?)
                ORDER BY CASE WHEN role_id=? THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (clean_key, role, role),
            ).fetchone()
        if not row:
            return default
        return _loads(row["value_json"], default)

    # ------------------------------------------------------- Background Art Jobs
    def _mark_stale_art_jobs_interrupted_locked(self) -> None:
        now = utc_now_iso()
        self._conn.execute(
            """
            UPDATE art_jobs
            SET status='failed',
                error='服务重启导致后台绘制中断，请重新发起生成',
                message='服务重启导致后台绘制中断，请重新发起生成',
                updated_at=?,
                completed_at=?
            WHERE status IN ('queued', 'running')
            """,
            (now, now),
        )

    @staticmethod
    def _row_to_art_job(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "kind": row["kind"],
            "status": row["status"],
            "role_id": row["role_id"],
            "world_id": row["world_id"],
            "place_id": row["place_id"],
            "space_id": row["space_id"],
            "target": row["target"],
            "message": row["message"],
            "result": _loads(row["result_json"], {}) or {},
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def upsert_art_job(self, job: dict[str, Any], *, role_id: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        created = str(job.get("created_at") or now)
        updated = str(job.get("updated_at") or now)
        completed = str(job.get("completed_at") or "")
        result_obj = job.get("result") if isinstance(job.get("result"), dict) else {}
        effective_role = _clean_role(role_id if role_id is not None else job.get("role_id"))
        rec = {
            "job_id": str(job["job_id"]),
            "kind": str(job.get("kind") or "scene_art"),
            "status": str(job.get("status") or "running"),
            "role_id": effective_role,
            "world_id": str(job.get("world_id") or ""),
            "place_id": str(job.get("place_id") or ""),
            "space_id": str(job.get("space_id") or ""),
            "target": str(job.get("target") or ""),
            "message": str(job.get("message") or ""),
            "result": result_obj,
            "error": str(job.get("error") or ""),
            "created_at": created,
            "updated_at": updated,
            "completed_at": completed,
        }
        owner = self._require_owner(rec["role_id"])
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO art_jobs (
                    owner_key,
                    job_id, kind, status, role_id, world_id, place_id, space_id, target,
                    message, result_json, error, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    message=excluded.message,
                    result_json=excluded.result_json,
                    error=excluded.error,
                    updated_at=excluded.updated_at,
                    completed_at=excluded.completed_at
                WHERE art_jobs.owner_key=excluded.owner_key AND art_jobs.role_id=excluded.role_id
                  AND art_jobs.world_id=excluded.world_id AND art_jobs.place_id=excluded.place_id
                """,
                (
                    owner,
                    rec["job_id"],
                    rec["kind"],
                    rec["status"],
                    rec["role_id"],
                    rec["world_id"],
                    rec["place_id"],
                    rec["space_id"],
                    rec["target"],
                    rec["message"],
                    json.dumps(rec["result"], ensure_ascii=False),
                    rec["error"],
                    rec["created_at"],
                    rec["updated_at"],
                    rec["completed_at"],
                ),
            )
            if not cur.rowcount:
                raise ValueError("当前窗口无权修改该任务。")
            # Prune oldest completed/failed jobs beyond 40 rows to keep SQLite crisp
            self._conn.execute(
                """
                DELETE FROM art_jobs
                WHERE owner_key=? AND role_id=? AND status IN ('completed', 'failed')
                  AND job_id NOT IN (
                      SELECT job_id FROM art_jobs WHERE owner_key=? AND role_id=?
                      ORDER BY updated_at DESC
                      LIMIT 40
                  )
                """, (owner, effective_role, owner, effective_role),
            )
        return rec

    def get_art_job(self, job_id: str, *, role_id: str | None = None) -> dict[str, Any] | None:
        clauses, params = self._private_rows(role_id)
        clauses.append("job_id=?")
        params.append(str(job_id or ""))
        with self._lock:
            row = self._conn.execute(
                f"SELECT * FROM art_jobs WHERE {' AND '.join(clauses)}", params
            ).fetchone()
        return self._row_to_art_job(row) if row else None

    def list_art_jobs(
        self,
        *,
        limit: int = 12,
        world_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
        role_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses, params = self._private_rows(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM art_jobs {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(50, int(limit))))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_art_job(r) for r in rows]

    # ------------------------------------------------------- Travel Journal Album
    @staticmethod
    def _row_to_travel_album(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        art_key = str(row["art_key"] or "") if "art_key" in keys else ""
        return {
            "capture": _loads(row["capture_json"], {}),
            "entry_id": row["entry_id"],
            "role_id": str(row["role_id"] or "") if "role_id" in keys else "",
            "world_id": row["world_id"],
            "place_id": row["place_id"],
            "place_name": row["place_name"],
            "city": row["city"],
            "room_name": row["room_name"],
            "image_url": row["image_url"],
            "cache_key": row["cache_key"],
            "art_key": art_key or str(row["cache_key"] or ""),
            "caption": row["caption"],
            "weather_label": row["weather_label"],
            "mood_label": row["mood_label"],
            "mood_summary": row["mood_summary"],
            "created_at": row["created_at"],
        }

    def add_travel_album_entry(
        self,
        entry: dict[str, Any],
        *,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a Travel Journal Album entry in SQLite.

        ``role_id=None`` keeps legacy behaviour (unscoped ``''`` row); a value scopes the new row.
        An existing entry's owner role is never rewritten on update.
        """
        rec = {
            "capture": clean_photo_metadata(entry["capture"]) if isinstance(entry.get("capture"), dict) else {},
            "entry_id": str(entry.get("entry_id") or "").strip(),
            "role_id": _clean_role(role_id if role_id is not None else entry.get("role_id")),
            "world_id": str(entry.get("world_id") or "").strip(),
            "place_id": str(entry.get("place_id") or "").strip(),
            "place_name": str(entry.get("place_name") or "").strip()[:120],
            "city": str(entry.get("city") or "").strip()[:80],
            "room_name": str(entry.get("room_name") or "").strip()[:80],
            "image_url": str(entry.get("image_url") or "").strip()[:512],
            "cache_key": str(entry.get("cache_key") or "").strip()[:120],
            "art_key": str(entry.get("art_key") or entry.get("cache_key") or "").strip()[:120],
            "caption": str(entry.get("caption") or "").strip()[:280],
            "weather_label": str(entry.get("weather_label") or "").strip()[:80],
            "mood_label": str(entry.get("mood_label") or "").strip()[:40],
            "mood_summary": str(entry.get("mood_summary") or "").strip()[:280],
            "created_at": str(entry.get("created_at") or utc_now_iso()),
        }
        if not rec["entry_id"]:
            rec["entry_id"] = new_id("alb")
        owner = self._require_owner(rec["role_id"])
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO travel_album (
                    owner_key,
                    entry_id, world_id, place_id, place_name, city, room_name,
                    image_url, cache_key, art_key, caption, weather_label, mood_label,
                    mood_summary, created_at, role_id, legacy_commute, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(entry_id) DO UPDATE SET
                    place_name=excluded.place_name,
                    city=excluded.city,
                    room_name=excluded.room_name,
                    image_url=excluded.image_url,
                    cache_key=excluded.cache_key,
                    art_key=excluded.art_key,
                    caption=excluded.caption,
                    weather_label=excluded.weather_label,
                    mood_label=excluded.mood_label,
                    mood_summary=excluded.mood_summary
                WHERE travel_album.owner_key=excluded.owner_key AND travel_album.role_id=excluded.role_id
                  AND travel_album.world_id=excluded.world_id AND travel_album.place_id=excluded.place_id
                """,
                (
                    owner,
                    rec["entry_id"],
                    rec["world_id"],
                    rec["place_id"],
                    rec["place_name"],
                    rec["city"],
                    rec["room_name"],
                    rec["image_url"],
                    rec["cache_key"],
                    rec["art_key"],
                    rec["caption"],
                    rec["weather_label"],
                    rec["mood_label"],
                    rec["mood_summary"],
                    rec["created_at"],
                    rec["role_id"],
                    int(entry.get("legacy_commute") is True),
                    json.dumps(rec["capture"], ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该相册记录不属于当前窗口或地点。")
        return rec

    def get_travel_album_entry(self, entry_id: str, *, role_id: str | None = None) -> dict[str, Any] | None:
        clauses, params = self._private_rows(role_id)
        clauses.append("entry_id=?")
        params.append(str(entry_id or "").strip())
        sql = f"SELECT * FROM travel_album WHERE {' AND '.join(clauses)}"
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return self._row_to_travel_album(row) if row else None

    def list_travel_album(
        self, *, world_id: str | None = None, place_id: str | None = None,
        limit: int = 60, offset: int = 0, role_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        entries, total, _ = self.album_page(
            world_id=world_id, place_id=place_id, limit=limit, offset=offset, role_id=role_id,
        )
        return entries, total

    def album_page(
        self, *, world_id: str | None = None, place_id: str | None = None,
        limit: int = 60, offset: int = 0, role_id: str | None = None,
        cursor: str = "", entry_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int, str]:
        """Seek within the authorized album using the previous page's final record."""
        lim = max(1, min(200, int(limit)))
        off = max(0, int(offset))
        if (cursor and off) or (entry_id is not None and (cursor or off)):
            raise ValueError("请只指定一种手账定位方式。")
        clauses, params = self._private_rows(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        if entry_id is not None:
            clauses.append("entry_id=?")
            params.append(entry_id.strip())
        where = " AND ".join(clauses)
        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM travel_album WHERE {where}", params,
            ).fetchone()[0]
            if cursor:
                anchor = self._conn.execute(
                    f"SELECT created_at, rowid FROM travel_album WHERE {where} AND entry_id=?",
                    [*params, cursor],
                ).fetchone()
                if not anchor:
                    raise ValueError("手账列表已变化，请刷新后重试。")
                where += " AND (created_at, rowid)<(?,?)"
                params.extend(anchor)
            rows = self._conn.execute(
                f"SELECT * FROM travel_album WHERE {where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*params, lim + 1, off],
            ).fetchall()
        next_cursor = rows[lim-1]["entry_id"] if len(rows) > lim else ""
        return [self._row_to_travel_album(r) for r in rows[:lim]], int(total), next_cursor

    def delete_travel_album_entry(self, entry_id: str, *, role_id: str | None = None) -> bool:
        """Delete a Travel Journal Album entry by ID; returns True if deleted.

        With ``role_id`` only that role's rows (or legacy ``''`` rows) can be deleted.
        """
        eid = str(entry_id or "").strip()
        if not eid:
            return False
        clauses, params = self._private_rows(role_id)
        clauses.append("entry_id=?")
        params.append(eid)
        sql = f"DELETE FROM travel_album WHERE {' AND '.join(clauses)}"
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.rowcount > 0

    # ---------------------------------------- Scene Auto-Generate Art Ledger
    @staticmethod
    def _day_key_from_ts(ts: float) -> str:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")

    def photo_budget_status(
        self, kind: str, role_id: str, *, cooldown_minutes: int, daily_limit: int, now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Combine immutable legacy totals with individually identifiable dispatches."""
        rid = str(role_id or "companion").strip() or "companion"
        now = float(now_ts if now_ts is not None else time.time())
        day = self._day_key_from_ts(now)
        owner = self.private_owner(rid)
        with self._lock:
            if kind == "scene":
                row = self._conn.execute("SELECT * FROM scene_auto_art_state WHERE role_id=?", (rid,)).fetchone()
                legacy = dict(row) if row else {}
            else:
                old = self.get_setting("autonomous_photo_ledger_v1", {})
                legacy = old.get(rid) if isinstance(old, dict) else None
                legacy = legacy if isinstance(legacy, dict) else {}
            rows = self._conn.execute(
                """SELECT triggered_at,day_key,signature FROM photo_reservations
                WHERE kind=? AND owner_key=? AND role_id=? AND triggered_at>=?
                ORDER BY triggered_at DESC""",
                (kind, owner, rid, now - 172800),
            ).fetchall()
        used = int(legacy.get("daily_count") or 0) if legacy.get("day_key") == day else 0
        used += sum(row["day_key"] == day for row in rows)
        last = float(rows[0]["triggered_at"] if rows else legacy.get("last_triggered_ts") or 0)
        seconds = cooldown_minutes * 60
        return {
            "role_id": rid, "day_key": day, "daily_count": used, "daily_limit": daily_limit,
            "remaining_today": max(0, daily_limit - used), "last_triggered_ts": last,
            "cooldown_seconds": seconds,
            "cooldown_remaining_seconds": max(0, int(round(seconds - (now - last)))) if last else 0,
            "last_signature": str(rows[0]["signature"] if rows else legacy.get("last_signature") or ""),
        }

    def reserve_photo(
        self, kind: str, role_id: str, *, cooldown_minutes: int, daily_limit: int,
        now_ts: float | None = None, signature: str = "",
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any] | None]:
        now = float(now_ts if now_ts is not None else time.time())
        with self.transaction() as conn:
            state = self.photo_budget_status(
                kind, role_id, cooldown_minutes=cooldown_minutes, daily_limit=daily_limit, now_ts=now,
            )
            rid = state["role_id"]
            owner = self.private_owner(rid)
            if not owner:
                return False, "authorization_changed", state, None
            if not state["remaining_today"]:
                return False, "daily_limit_reached", state, None
            if state["last_triggered_ts"] and now - state["last_triggered_ts"] < state["cooldown_seconds"]:
                return False, "cooldown_active", state, None
            token = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO photo_reservations(
                  reservation_id,kind,owner_key,role_id,day_key,triggered_at,signature
                ) VALUES(?,?,?,?,?,?,?)""",
                (token, kind, owner, rid, state["day_key"], now, signature[:240]),
            )
            conn.execute(
                "DELETE FROM photo_reservations WHERE kind=? AND owner_key=? AND role_id=? AND triggered_at<?",
                (kind, owner, rid, now - 172800),
            )
            state.update(
                daily_count=state["daily_count"] + 1, remaining_today=state["remaining_today"] - 1,
                last_triggered_ts=now, cooldown_remaining_seconds=state["cooldown_seconds"],
                last_signature=signature[:240],
            )
            return True, "reserved", state, {"reservation_id": token}

    def settle_photo(
        self, kind: str, role_id: str, reservation: dict[str, Any] | None, *, submitted: bool,
    ) -> None:
        token = (reservation or {}).get("reservation_id")
        if not token:
            return
        sql = "UPDATE photo_reservations SET confirmed=1" if submitted else "DELETE FROM photo_reservations"
        with self._lock:
            self._conn.execute(
                sql + " WHERE reservation_id=? AND kind=? AND role_id=? AND confirmed=0",
                (token, kind, str(role_id or "companion").strip() or "companion"),
            )

    def get_scene_auto_art_status(
        self, role_id: str, *, cooldown_minutes: int = 30, daily_limit: int = 8, now_ts: float | None = None,
    ) -> dict[str, Any]:
        return self.photo_budget_status(
            "scene", role_id, cooldown_minutes=max(5, min(720, int(cooldown_minutes))),
            daily_limit=max(1, min(50, int(daily_limit))), now_ts=now_ts,
        )

    def try_reserve_scene_auto_art(
        self, role_id: str, *, signature: str, cooldown_minutes: int = 30,
        daily_limit: int = 8, now_ts: float | None = None,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any] | None]:
        return self.reserve_photo(
            "scene", role_id, signature=signature, cooldown_minutes=max(5, min(720, int(cooldown_minutes))),
            daily_limit=max(1, min(50, int(daily_limit))), now_ts=now_ts,
        )

    def rollback_scene_auto_art_reservation(self, role_id: str, prev_snapshot: dict[str, Any] | None) -> None:
        self.settle_photo("scene", role_id, prev_snapshot, submitted=False)

    # ---------------------------------------------------- Autonomous Itinerary Legs
    @staticmethod
    def _row_to_itinerary_leg(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "world_id": str(row["world_id"]),
            "role_id": str(row["role_id"]),
            "seq": int(row["seq"] or 0),
            "place_id": str(row["place_id"]),
            "room_id": str(row["room_id"] or ""),
            "title": str(row["title"] or ""),
            "detail": str(row["detail"] or ""),
            "transit_mode": str(row["transit_mode"] or "walk"),
            "planned_depart_at": str(row["planned_depart_at"] or ""),
            "planned_arrive_at": str(row["planned_arrive_at"] or ""),
            "dwell_minutes": int(row["dwell_minutes"] or 45),
            "status": str(row["status"] or "planned"),
            "source": str(row["source"] or "autonomous_daily"),
            "activity_ends_at": row["activity_ends_at"],
            "arrived_at": row["arrived_at"],
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_itinerary_leg(self, leg: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        leg_id = str(leg.get("id") or new_id("leg")).strip()
        valid_statuses = ("planned", "departed", "arrived", "completed", "skipped", "cancelled")
        raw_status = str(leg.get("status") or "planned").strip().lower()
        status = raw_status if raw_status in valid_statuses else "planned"
        valid_sources = ("companion_schedule", "autonomous_daily", "llm_tool", "user_queue")
        raw_source = str(leg.get("source") or "autonomous_daily").strip().lower()
        source = raw_source if raw_source in valid_sources else "autonomous_daily"
        rec = {
            "id": leg_id,
            "world_id": str(leg.get("world_id") or "").strip(),
            "role_id": str(leg.get("role_id") or "companion").strip() or "companion",
            "seq": int(leg.get("seq") or 0),
            "place_id": str(leg.get("place_id") or "").strip(),
            "room_id": str(leg.get("room_id") or "").strip(),
            "title": str(leg.get("title") or "").strip()[:160],
            "detail": str(leg.get("detail") or "").strip()[:400],
            "transit_mode": str(leg.get("transit_mode") or "walk").strip().lower() or "walk",
            "planned_depart_at": str(leg.get("planned_depart_at") or now).strip(),
            "planned_arrive_at": str(leg.get("planned_arrive_at") or "").strip(),
            "dwell_minutes": max(1, min(1440, int(leg.get("dwell_minutes") or 45))),
            "status": status,
            "source": source,
            "activity_ends_at": str(leg.get("activity_ends_at") or ""),
            "arrived_at": str(leg.get("arrived_at") or ""),
            "created_at": str(leg.get("created_at") or now).strip(),
            "updated_at": now,
        }
        with self._lock:
            owner = self._require_owner(rec["role_id"])
            cursor = self._conn.execute(
                """
                INSERT INTO itinerary_legs (
                    id, world_id, role_id, seq, place_id, room_id, title, detail,
                    transit_mode, planned_depart_at, planned_arrive_at, dwell_minutes,
                    status, source, created_at, updated_at, owner_key, calendar_date,
                    calendar_timezone, source_event, activity_ends_at, arrived_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    seq=excluded.seq,
                    place_id=excluded.place_id,
                    room_id=excluded.room_id,
                    title=excluded.title,
                    detail=excluded.detail,
                    transit_mode=excluded.transit_mode,
                    planned_depart_at=excluded.planned_depart_at,
                    planned_arrive_at=excluded.planned_arrive_at,
                    dwell_minutes=excluded.dwell_minutes,
                    status=excluded.status,
                    source=excluded.source,
                    updated_at=excluded.updated_at,
                    calendar_date=excluded.calendar_date,
                    calendar_timezone=excluded.calendar_timezone,
                    source_event=excluded.source_event,
                    activity_ends_at=excluded.activity_ends_at,
                    arrived_at=excluded.arrived_at
                WHERE itinerary_legs.world_id=excluded.world_id AND itinerary_legs.role_id=excluded.role_id
                  AND itinerary_legs.owner_key=excluded.owner_key AND itinerary_legs.source=excluded.source
                """,
                (
                    rec["id"],
                    rec["world_id"],
                    rec["role_id"],
                    rec["seq"],
                    rec["place_id"],
                    rec["room_id"],
                    rec["title"],
                    rec["detail"],
                    rec["transit_mode"],
                    rec["planned_depart_at"],
                    rec["planned_arrive_at"],
                    rec["dwell_minutes"],
                    rec["status"],
                    rec["source"],
                    rec["created_at"],
                    rec["updated_at"], owner, str(leg.get("calendar_date") or ""),
                    str(leg.get("calendar_timezone") or ""), str(leg.get("source_event") or ""),
                    rec["activity_ends_at"], rec["arrived_at"],
                ),
            )
            if not cursor.rowcount:
                raise ValueError("行程编号已被其他目标占用。")
        return rec

    def replace_planned_itinerary_legs(
        self, world_id: str, role_id: str, legs: list[dict[str, Any]], *,
        source: str | None = None, since_iso: str = "", until_iso: str = "",
    ) -> list[dict[str, Any]]:
        """Replace only the submitted sources and date range in the current window."""
        sources = {source} if source else {item.get("source") or "autonomous_daily" for item in legs}
        with self.transaction() as conn:
            owner = self._require_owner(role_id)
            for origin in sources:
                conn.execute(
                    """UPDATE itinerary_legs SET status='cancelled', updated_at=?
                    WHERE world_id=? AND role_id=? AND owner_key=? AND status='planned' AND source=?
                      AND (?='' OR planned_depart_at>=?) AND (?='' OR planned_depart_at<?)""",
                    (utc_now_iso(), world_id, role_id, owner, origin, since_iso, since_iso, until_iso, until_iso),
                )
            return [self.upsert_itinerary_leg({
                **item, "world_id": world_id, "role_id": role_id, "seq": item.get("seq", idx),
                "source": source or item.get("source") or "autonomous_daily",
            }) for idx, item in enumerate(legs, 1)]

    def list_itinerary_legs(
        self, world_id: str, role_id: str, *, statuses: list[str] | tuple[str, ...] | None = None,
        limit: int = 30, since_iso: str | None = None, until_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        where = ["world_id=?", "role_id=?", "owner_key=?"]
        params: list[Any] = [world_id, role_id, self.private_owner(role_id)]
        if statuses:
            where.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        else:
            where.append("status<>'cancelled'")
        if since_iso:
            where.append("(planned_depart_at>=? OR (status IN ('departed','arrived') AND "
                         "(status='departed' OR MAX(activity_ends_at,planned_arrive_at)>?)))")
            params.extend((since_iso, since_iso))
        if until_iso:
            where.append("planned_depart_at<?")
            params.append(until_iso)
        order = "planned_depart_at,seq,id"
        if not statuses:
            order = (
                "CASE WHEN status IN ('departed','arrived','planned') THEN 0 ELSE 1 END,"
                "CASE WHEN status IN ('departed','arrived','planned') THEN planned_depart_at END,"
                "planned_depart_at DESC,seq,id"
            )
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM (SELECT * FROM itinerary_legs WHERE {' AND '.join(where)} "
                f"ORDER BY {order} LIMIT ?) ORDER BY planned_depart_at,seq,id",
                [*params, max(1, min(200, int(limit)))],
            ).fetchall()
        return [self._row_to_itinerary_leg(row) for row in rows]

    def get_itinerary_leg(self, leg_id: str) -> dict[str, Any] | None:
        lid = str(leg_id or "").strip()
        if not lid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM itinerary_legs WHERE id=?", (lid,)).fetchone()
        if row is None or row["owner_key"] != self.private_owner(row["role_id"]):
            return None
        return self._row_to_itinerary_leg(row)

    def update_itinerary_leg_status(
        self,
        leg_id: str,
        status: str,
        *,
        extra_fields: dict[str, Any] | None = None,
        expected: str = "",
    ) -> dict[str, Any] | None:
        lid = str(leg_id or "").strip()
        if not lid:
            return None
        valid_statuses = ("planned", "departed", "arrived", "completed", "skipped", "cancelled")
        st = str(status or "").strip().lower()
        if st not in valid_statuses:
            return None
        now = utc_now_iso()
        extra = dict(extra_fields or {})
        allowed_extra = {"arrived_at", "planned_arrive_at", "room_id", "title", "detail", "transit_mode", "dwell_minutes"}
        if st == "arrived":
            extra.setdefault("arrived_at", now)
        sets = ["status=?", "updated_at=?"]
        vals: list[Any] = [st, now]
        for k, v in extra.items():
            if k in allowed_extra and v is not None:
                sets.append(f"{k}=?")
                vals.append(v)
        with self.transaction() as conn:
            current = self.get_itinerary_leg(lid)
            if not current or (expected and current["status"] != expected):
                return None
            if current["status"] in ("cancelled", "skipped", "completed") and current["status"] != st:
                return None
            conn.execute(f"UPDATE itinerary_legs SET {', '.join(sets)} WHERE id=?", [*vals, lid])
            return self.get_itinerary_leg(lid)

    def daily_plan_state(self, key: tuple[str, ...]) -> tuple[str, float]:
        with self._lock:
            row = self._conn.execute(
                "SELECT plan_revision,retry_after FROM daily_plans "
                "WHERE owner_key=? AND role_id=? AND world_id=? AND local_day=? AND zone=?", key,
            ).fetchone()
        return (row["plan_revision"], row["retry_after"]) if row else ("", 0.0)

    def save_daily_plan_state(self, key: tuple[str, ...], *, revision: str = "", retry_after: float = 0.0) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO daily_plans(owner_key,role_id,world_id,local_day,zone,plan_revision,retry_after)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner_key,role_id,world_id,local_day,zone) DO UPDATE SET
                plan_revision=CASE WHEN excluded.plan_revision<>'' THEN excluded.plan_revision ELSE plan_revision END,
                retry_after=excluded.retry_after""", (*key, revision, retry_after),
            )

    def itinerary_revision(self, world_id: str, role_id: str) -> tuple[str, int]:
        """A cancellation claim describes the entire active plan, including rows outside the first page."""
        import hashlib

        digest = hashlib.sha256()
        owner = self.private_owner(role_id)
        digest.update(json.dumps((world_id, role_id, owner)).encode())
        with self._lock:
            rows = self._conn.execute(
                """SELECT * FROM itinerary_legs WHERE world_id=? AND role_id=?
                AND owner_key=? AND status IN ('planned','departed') ORDER BY id""", (world_id, role_id, owner),
            )
            count = 0
            for row in rows:
                digest.update(json.dumps(dict(row), sort_keys=True, separators=(",", ":")).encode())
                count += 1
        return digest.hexdigest()[:24], count

    def cancel_itinerary_legs(
        self,
        world_id: str,
        role_id: str,
        *,
        leg_id: str | None = None,
    ) -> int:
        now = utc_now_iso()
        wid = str(world_id or "").strip()
        rid = str(role_id or "companion").strip() or "companion"
        lid = str(leg_id or "").strip()
        with self._lock:
            if lid:
                cur = self._conn.execute(
                    """
                    UPDATE itinerary_legs
                    SET status='cancelled', updated_at=?
                    WHERE id=? AND world_id=? AND role_id=? AND owner_key=? AND status IN ('planned', 'departed')
                    """,
                    (now, lid, wid, rid, self.private_owner(rid)),
                )
            else:
                cur = self._conn.execute(
                    """
                    UPDATE itinerary_legs
                    SET status='cancelled', updated_at=?
                    WHERE world_id=? AND role_id=? AND owner_key=? AND status IN ('planned', 'departed')
                    """,
                    (now, wid, rid, self.private_owner(rid)),
                )
            return int(cur.rowcount or 0)

    def cancel_unfinished_autonomous_legs(
        self,
        world_id: str,
        role_id: str,
        *, since_iso: str = "", until_iso: str = "",
    ) -> int:
        """Cancel unfinished ``autonomous_daily`` legs when an authoritative host schedule arrives."""
        now = utc_now_iso()
        wid = str(world_id or "").strip()
        rid = str(role_id or "companion").strip() or "companion"
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE itinerary_legs
                SET status='cancelled', updated_at=?
                WHERE world_id=? AND role_id=?
                  AND source='autonomous_daily' AND owner_key=? AND status='planned'
                  AND (?='' OR planned_depart_at>=?) AND (?='' OR planned_depart_at<?)
                """,
                (now, wid, rid, self.private_owner(rid), since_iso, since_iso, until_iso, until_iso),
            )
            return int(cur.rowcount or 0)

    # ------------------------------------------ Indoor Timeline & Proposals (v2.8 / v3.0)
    def indoor_request(
        self, role_id: str, request_id: str, intent: str, *, committed: IndoorSpace | None = None,
    ) -> dict[str, Any] | None:
        """Reserve no space until commit. Reuse a completed response only for the same intent."""
        if not request_id:
            return None
        if len(request_id) > 128:
            raise ValueError("请求编号无效。")
        owner = self._require_owner(role_id)
        with self._lock:
            if committed is not None:
                self._conn.execute(
                    """INSERT INTO indoor_request_receipts
                    (owner_key,role_id,request_id,intent,world_id,space_id,layout_rev)
                    VALUES(?,?,?,?,?,?,?)""",
                    (owner, role_id, request_id, intent, committed.world_id, committed.space_id, committed.layout_rev),
                )
                return None
            row = self._conn.execute(
                """SELECT * FROM indoor_request_receipts WHERE owner_key=? AND role_id=? AND request_id=?""",
                (owner, role_id, request_id),
            ).fetchone()
        if not row:
            return None
        if row["intent"] != intent:
            raise ValueError("同一请求编号已经用于其他操作，请重新确认。")
        return {"world_id": row["world_id"], "space_id": row["space_id"], "layout_rev": row["layout_rev"]}

    def save_indoor_revision(
        self,
        *,
        space_id: str,
        layout_rev: int,
        snapshot: dict[str, Any],
        actor: str = "user",
        summary: str = "",
        narration: str = "",
        thumbnail_b64: str = "",
        max_keep: int = 20,
    ) -> dict[str, Any]:
        """Persist a bounded room timeline snapshot ('装修进化史', auto-pruned to last 20)."""
        sid = str(space_id or "").strip()
        now = utc_now_iso()
        snap_json = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        clean_thumb = normalize_revision_thumbnail_b64(thumbnail_b64)
        with self._lock:
            existing = self.get_indoor_revision(sid, layout_rev)
            if existing:
                if existing["snapshot"] != snapshot:
                    raise ValueError("同一布局版本已保存不同内容，请重新读取。")
                if clean_thumb and not existing.get("thumbnail_b64"):
                    self._conn.execute("UPDATE indoor_revisions SET thumbnail_b64=? WHERE rev_id=?",
                                       (clean_thumb, existing["rev_id"]))
                    existing["thumbnail_b64"] = clean_thumb
                return {k: v for k, v in existing.items() if k != "snapshot"}
            cur = self._conn.execute(
                """
                INSERT INTO indoor_revisions (
                    space_id, layout_rev, actor, summary, narration, snapshot_json, thumbnail_b64, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    int(layout_rev),
                    str(actor or "user")[:16],
                    str(summary or "")[:180],
                    str(narration or "")[:240],
                    snap_json,
                    clean_thumb,
                    now,
                ),
            )
            rev_id = int(cur.lastrowid or 0)
            keep = max(2, min(50, int(max_keep)))
            self._conn.execute(
                """
                DELETE FROM indoor_revisions
                WHERE space_id=? AND rev_id NOT IN (
                    SELECT rev_id FROM indoor_revisions
                    WHERE space_id=?
                    ORDER BY layout_rev DESC, rev_id DESC
                    LIMIT ?
                )
                """,
                (sid, sid, keep),
            )
        return {
            "rev_id": rev_id,
            "space_id": sid,
            "layout_rev": int(layout_rev),
            "actor": str(actor or "user")[:16],
            "summary": str(summary or "")[:180],
            "narration": str(narration or "")[:240],
            "thumbnail_b64": clean_thumb,
            "created_at": now,
        }

    def list_indoor_revisions(
        self,
        space_id: str,
        *,
        limit: int = 20,
        include_snapshot: bool = False,
    ) -> list[dict[str, Any]]:
        sid = str(space_id or "").strip()
        lim = max(1, min(50, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM indoor_revisions
                WHERE space_id=?
                ORDER BY layout_rev DESC, rev_id DESC
                LIMIT ?
                """,
                (sid, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            thumb_val = str(r["thumbnail_b64"] or "") if "thumbnail_b64" in r.keys() else ""
            item: dict[str, Any] = {
                "rev_id": int(r["rev_id"]),
                "revision_id": int(r["rev_id"]),
                "space_id": r["space_id"],
                "layout_rev": int(r["layout_rev"]),
                "actor": r["actor"],
                "summary": r["summary"],
                "narration": r["narration"],
                "thumbnail_b64": thumb_val,
                "created_at": r["created_at"],
            }
            if include_snapshot:
                item["snapshot"] = _loads(r["snapshot_json"], {})
            out.append(item)
        return out

    def get_indoor_revision(
        self, space_id: str, layout_rev: int, *, revision_id: int | None = None, unique: bool = False,
    ) -> dict[str, Any] | None:
        sid = str(space_id or "").strip()
        sql = "SELECT * FROM indoor_revisions WHERE space_id=? AND layout_rev=?"
        params: list[Any] = [sid, int(layout_rev)]
        if revision_id is not None:
            sql += " AND rev_id=?"
            params.append(revision_id)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY rev_id DESC LIMIT 2", params).fetchall()
        if len(rows) > 1 and unique:
            raise ValueError("该版本存在多份历史记录，请按记录编号重新选择。")
        row = rows[0] if rows else None
        if row is None:
            return None
        thumb_val = str(row["thumbnail_b64"] or "") if "thumbnail_b64" in row.keys() else ""
        return {
            "rev_id": int(row["rev_id"]),
            "space_id": row["space_id"],
            "layout_rev": int(row["layout_rev"]),
            "actor": row["actor"],
            "summary": row["summary"],
            "narration": row["narration"],
            "thumbnail_b64": thumb_val,
            "snapshot": _loads(row["snapshot_json"], {}),
            "created_at": row["created_at"],
        }

    def create_indoor_proposal(self, proposal: dict[str, Any]) -> dict[str, Any]:
        now = str(proposal.get("created_at") or utc_now_iso())
        pid = str(proposal.get("proposal_id") or "").strip()
        world = self.get_world(proposal.get("world_id"))
        if not world:
            raise ValueError("当前世界已经变化。")
        owner = self._require_owner(world.role_id)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO indoor_proposals (
                    owner_key, proposal_id, space_id, place_id, world_id, room_id, base_rev,
                    actor, narration, summary, diff_summary_json, ops_json,
                    preview_json, status, created_at, decided_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    owner,
                    pid,
                    str(proposal.get("space_id") or ""),
                    str(proposal.get("place_id") or ""),
                    str(proposal.get("world_id") or ""),
                    str(proposal.get("room_id") or ""),
                    int(proposal.get("base_rev", 1)),
                    str(proposal.get("actor") or "bot")[:16],
                    str(proposal.get("narration") or "")[:300],
                    str(proposal.get("summary") or "")[:240],
                    json.dumps(proposal.get("diff_summary") or [], ensure_ascii=False),
                    json.dumps(proposal.get("ops") or [], ensure_ascii=False),
                    json.dumps(proposal.get("preview_space") or {}, ensure_ascii=False),
                    str(proposal.get("status") or "pending")[:16],
                    now,
                    str(proposal.get("decided_at") or ""),
                ),
            )
        return self.get_indoor_proposal(pid) or dict(proposal)

    @staticmethod
    def _row_to_indoor_proposal(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "proposal_id": row["proposal_id"],
            "space_id": row["space_id"],
            "place_id": row["place_id"],
            "world_id": row["world_id"],
            "room_id": row["room_id"],
            "base_rev": int(row["base_rev"]),
            "actor": row["actor"],
            "narration": row["narration"],
            "summary": row["summary"],
            "diff_summary": _loads(row["diff_summary_json"], []),
            "ops": _loads(row["ops_json"], []),
            "preview_space": _loads(row["preview_json"], {}),
            "status": row["status"],
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    def get_indoor_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM indoor_proposals WHERE proposal_id=?",
                (pid,),
            ).fetchone()
        world = self.get_world(row["world_id"]) if row else None
        if not world or not row["owner_key"] or self.private_owner(world.role_id) != row["owner_key"]:
            return None
        return self._row_to_indoor_proposal(row)

    def list_indoor_proposals(
        self,
        *,
        space_id: str | None = None,
        status: str | None = "pending",
        limit: int = 20,
        role_id: str | None = None, proposal_id: str = "",
    ) -> list[dict[str, Any]]:
        lim = max(1, min(50, int(limit)))
        where: list[str] = ["owner_key=?"]
        args: list[Any] = [self.private_owner(role_id)]
        if proposal_id:
            where.append("proposal_id=?")
            args.append(proposal_id)
            status = None
        if space_id:
            where.append("space_id=?")
            args.append(str(space_id).strip())
        if status and status != "all":
            where.append("status=?")
            args.append(str(status).strip().lower())
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        args.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM indoor_proposals {clause} ORDER BY created_at DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._row_to_indoor_proposal(r) for r in rows]

    def update_indoor_proposal_status(self, proposal_id: str, status: str) -> dict[str, Any] | None:
        pid = str(proposal_id or "").strip()
        st = str(status or "").strip().lower()
        if not pid or st not in ("pending", "approved", "rejected"):
            return None
        now = utc_now_iso()
        with self.transaction():
            existing = self.get_indoor_proposal(pid)
            if not existing or existing["status"] != "pending":
                return existing
            self._conn.execute(
                "UPDATE indoor_proposals SET status=?, decided_at=? WHERE proposal_id=? AND status='pending'",
                (st, now, pid),
            )
        return self.get_indoor_proposal(pid)

    # ------------------------------------------ Legacy Town Table Compatibility
    def upsert_town_layout(self, layout: Any) -> Any:
        """Persist a legacy town layout mapping or object (preserves SQLite schema compatibility)."""
        now = utc_now_iso()
        is_map = isinstance(layout, dict)
        world_id = str(layout.get("world_id") if is_map else getattr(layout, "world_id", ""))
        town_rev = max(1, int((layout.get("town_rev") if is_map else getattr(layout, "town_rev", 1)) or 1))
        grid_size = int((layout.get("grid_size") if is_map else getattr(layout, "grid_size", 16)) or 16)
        style_theme = str((layout.get("style_theme") if is_map else getattr(layout, "style_theme", "classic")) or "classic")
        render_mode = str((layout.get("render_mode") if is_map else getattr(layout, "render_mode", "2d")) or "2d")
        tiles = (layout.get("tiles") if is_map else getattr(layout, "tiles", {})) or {}
        created_at = str((layout.get("created_at") if is_map else getattr(layout, "created_at", "")) or now)
        if is_map:
            layout["updated_at"] = now
        else:
            setattr(layout, "updated_at", now)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO town_layouts (
                    world_id, town_rev, grid_size, style_theme, render_mode,
                    tiles_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(world_id) DO UPDATE SET
                    town_rev=excluded.town_rev,
                    grid_size=excluded.grid_size,
                    style_theme=excluded.style_theme,
                    render_mode=excluded.render_mode,
                    tiles_json=excluded.tiles_json,
                    updated_at=excluded.updated_at
                """,
                (
                    world_id,
                    town_rev,
                    grid_size,
                    style_theme,
                    render_mode,
                    json.dumps(tiles, ensure_ascii=False, separators=(",", ":")),
                    created_at,
                    now,
                ),
            )
        return layout

    def get_town_layout(self, world_id: str) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        if not wid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM town_layouts WHERE world_id=?", (wid,)).fetchone()
        if row is None:
            return None
        return {
            "world_id": row["world_id"],
            "town_rev": int(row["town_rev"]),
            "grid_size": int(row["grid_size"]),
            "style_theme": row["style_theme"],
            "render_mode": row["render_mode"],
            "tiles": _loads(row["tiles_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_town_revision(
        self,
        *,
        world_id: str,
        town_rev: int,
        snapshot: dict[str, Any],
        actor: str = "user",
        summary: str = "",
        narration: str = "",
        max_keep: int = 20,
    ) -> dict[str, Any]:
        """Persist a bounded town undo snapshot (auto-pruned to last ``max_keep``)."""
        wid = str(world_id or "").strip()
        now = utc_now_iso()
        snap_json = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO town_revisions (
                    world_id, town_rev, actor, summary, narration, snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    int(town_rev),
                    str(actor or "user")[:16],
                    str(summary or "")[:180],
                    str(narration or "")[:240],
                    snap_json,
                    now,
                ),
            )
            rev_id = int(cur.lastrowid or 0)
            keep = max(2, min(50, int(max_keep)))
            self._conn.execute(
                """
                DELETE FROM town_revisions
                WHERE world_id=? AND rev_id NOT IN (
                    SELECT rev_id FROM town_revisions
                    WHERE world_id=?
                    ORDER BY town_rev DESC, rev_id DESC
                    LIMIT ?
                )
                """,
                (wid, wid, keep),
            )
        return {
            "rev_id": rev_id,
            "world_id": wid,
            "town_rev": int(town_rev),
            "actor": str(actor or "user")[:16],
            "summary": str(summary or "")[:180],
            "narration": str(narration or "")[:240],
            "created_at": now,
        }

    def list_town_revisions(
        self,
        world_id: str,
        *,
        limit: int = 20,
        include_snapshot: bool = False,
    ) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        lim = max(1, min(50, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM town_revisions
                WHERE world_id=?
                ORDER BY town_rev DESC, rev_id DESC
                LIMIT ?
                """,
                (wid, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item: dict[str, Any] = {
                "rev_id": int(r["rev_id"]),
                "world_id": r["world_id"],
                "town_rev": int(r["town_rev"]),
                "actor": r["actor"],
                "summary": r["summary"],
                "narration": r["narration"],
                "created_at": r["created_at"],
            }
            if include_snapshot:
                item["snapshot"] = _loads(r["snapshot_json"], {})
            out.append(item)
        return out

    def get_town_revision(self, world_id: str, town_rev: int) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM town_revisions
                WHERE world_id=? AND town_rev=?
                ORDER BY rev_id DESC
                LIMIT 1
                """,
                (wid, int(town_rev)),
            ).fetchone()
        if row is None:
            return None
        return {
            "rev_id": int(row["rev_id"]),
            "world_id": row["world_id"],
            "town_rev": int(row["town_rev"]),
            "actor": row["actor"],
            "summary": row["summary"],
            "narration": row["narration"],
            "snapshot": _loads(row["snapshot_json"], {}),
            "created_at": row["created_at"],
        }

    # ---------------------------------------------- v3.3.0 World Snapshots
    @staticmethod
    def _snapshot_summary(bundle_json: str, presence_json: str) -> dict[str, Any]:
        bundle, position = _loads(bundle_json, {}), _loads(presence_json, {})
        if not isinstance(bundle, dict) or not isinstance(position, dict):
            return {"damaged": True}
        world, places, spaces = (bundle.get(key) for key in ("world", "places", "indoor_spaces"))
        if (not isinstance(world, dict) or not isinstance(places, list) or not isinstance(spaces, list)
                or any(not isinstance(p, dict) for p in places)
                or any(not isinstance(s, dict) or not isinstance(s.get("rooms"), list) for s in spaces)):
            return {"damaged": True}
        current = position.get("current_place_id", "")
        return {
            "world_name": world.get("name", ""), "world_mode": world.get("mode", "real"),
            "place_count": len(places), "indoor_space_count": len(spaces),
            "room_count": sum(len(s["rooms"]) for s in spaces), "current_place_id": current,
            "current_place_name": next((p.get("name", "") for p in places if p.get("place_id") == current), ""),
            "damaged": False,
        }

    def insert_world_snapshot(
        self,
        *,
        snapshot_id: str,
        role_id: str,
        world_id: str,
        slot_kind: str,
        name: str,
        note: str,
        bundle_json: str,
        presence_json: str,
        ui_theme: str,
        created_at: float | None = None,
    ) -> dict[str, Any]:
        ts = float(created_at if created_at is not None else time.time())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO world_snapshots (
                    snapshot_id, role_id, world_id, slot_kind, name, note,
                    bundle_json, presence_json, ui_theme, created_at, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(snapshot_id),
                    str(role_id),
                    str(world_id),
                    str(slot_kind or "manual")[:40],
                    str(name or "")[:120],
                    str(note or "")[:400],
                    str(bundle_json),
                    str(presence_json or "{}"),
                    str(ui_theme or "muji_paper")[:48],
                    ts,
                    json.dumps(self._snapshot_summary(bundle_json, presence_json), ensure_ascii=False),
                ),
            )
        return {
            "snapshot_id": str(snapshot_id),
            "role_id": str(role_id),
            "world_id": str(world_id),
            "slot_kind": str(slot_kind or "manual")[:40],
            "name": str(name or "")[:120],
            "note": str(note or "")[:400],
            "ui_theme": str(ui_theme or "muji_paper")[:48],
            "created_at": ts,
        }

    def snapshot_page(
        self, role_id: str | None = None, *, slot_kind: str | None = None,
        limit: int = 60, cursor: str = "", include_payload: bool = False,
    ) -> tuple[list[dict[str, Any]], int, str]:
        limit = max(1, min(120, int(limit)))
        clauses, params = [], []
        if role_id:
            clauses.append("role_id=?")
            params.append(str(role_id))
        if slot_kind == "auto":
            clauses.append("slot_kind LIKE 'auto_pre_%'")
        elif slot_kind:
            clauses.append("slot_kind=?")
            params.append(slot_kind)
        where = " AND ".join(clauses) or "1"
        fields = "snapshot_id,role_id,world_id,slot_kind,name,note,ui_theme,created_at,summary_json"
        if include_payload:
            fields += ",bundle_json,presence_json"
        else:
            fields += ",CASE WHEN summary_json IS NULL THEN bundle_json END AS bundle_json"
            fields += ",CASE WHEN summary_json IS NULL THEN presence_json END AS presence_json"
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM world_snapshots WHERE {where}", params).fetchone()[0]
            if cursor:
                anchor = self._conn.execute(
                    f"SELECT created_at FROM world_snapshots WHERE {where} AND snapshot_id=?", (*params, cursor),
                ).fetchone()
                if not anchor:
                    raise ValueError("存档列表已变更，请重新加载。")
                where += " AND (created_at,snapshot_id)<(?,?)"
                params.extend((anchor[0], cursor))
            rows = self._conn.execute(
                f"SELECT {fields} FROM world_snapshots WHERE {where} ORDER BY created_at DESC,snapshot_id DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        out = []
        for row in rows[:limit]:
            item = dict(row)
            summary = item.pop("summary_json")
            info = self._snapshot_summary(item["bundle_json"], item["presence_json"]) if summary is None else _loads(summary, None)
            if not include_payload:
                item.pop("bundle_json")
                item.pop("presence_json")
            item.update(info if isinstance(info, dict) else {"damaged": True})
            out.append(item)
        return out, int(total), out[-1]["snapshot_id"] if len(rows) > limit else ""

    def list_world_snapshots(
        self, role_id: str | None = None, *, slot_kind: str | None = None,
        limit: int = 60, include_payload: bool = False,
    ) -> list[dict[str, Any]]:
        return self.snapshot_page(role_id, slot_kind=slot_kind, limit=limit, include_payload=include_payload)[0]

    def get_world_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        sid = str(snapshot_id or "").strip()
        if not sid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM world_snapshots WHERE snapshot_id=?",
                (sid,),
            ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "role_id": row["role_id"],
            "world_id": row["world_id"],
            "slot_kind": row["slot_kind"],
            "name": row["name"],
            "note": row["note"],
            "bundle_json": row["bundle_json"],
            "presence_json": row["presence_json"],
            "ui_theme": row["ui_theme"],
            "created_at": float(row["created_at"]),
        }

    def delete_world_snapshot(self, snapshot_id: str) -> bool:
        sid = str(snapshot_id or "").strip()
        if not sid:
            return False
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM world_snapshots WHERE snapshot_id=?",
                (sid,),
            )
            return cur.rowcount > 0

    def prune_auto_world_snapshots(self, role_id: str, *, keep: int = 20) -> int:
        rid = str(role_id or "").strip()
        cap = max(1, min(100, int(keep)))
        with self._lock:
            cur = self._conn.execute(
                """
                DELETE FROM world_snapshots
                WHERE role_id=? AND slot_kind LIKE 'auto_pre_%'
                  AND snapshot_id NOT IN (
                      SELECT snapshot_id FROM world_snapshots
                      WHERE role_id=? AND slot_kind LIKE 'auto_pre_%'
                      ORDER BY created_at DESC
                      LIMIT ?
                  )
                """,
                (rid, rid, cap),
            )
            return int(cur.rowcount or 0)

    def clear_world_topology(self, world_id: str) -> None:
        """Remove places, indoor_spaces, and transit_edges for ``world_id`` prior to exact snapshot restore."""
        wid = str(world_id or "").strip()
        if not wid:
            return
        with self.transaction():
            self._conn.execute("DELETE FROM places WHERE world_id=?", (wid,))
            self._conn.execute("DELETE FROM indoor_spaces WHERE world_id=?", (wid,))
            self._conn.execute("DELETE FROM transit_edges WHERE world_id=?", (wid,))

    # --------------------------------------------------------- Wishlist Pins
    @staticmethod
    def _row_to_wishlist_pin(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "wishlist_id": str(row["wishlist_id"]),
            "role_id": str(row["role_id"]),
            "world_id": str(row["world_id"]),
            "place_id": str(row["place_id"] or ""),
            "name": str(row["name"] or ""),
            "city": str(row["city"] or ""),
            "region_name": str(row["region_name"] or ""),
            "location_pending": not bool(row["place_id"]),
            "lat": float(row["lat"]) if row["place_id"] else None,
            "lng": float(row["lng"]) if row["place_id"] else None,
            "status": "visited" if str(row["status"] or "") == "visited" else "want",
            "note": str(row["note"] or ""),
            "added_by": str(row["added_by"] or "user"),
            "created_at": str(row["created_at"] or ""),
            "visited_at": str(row["visited_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_wishlist_pin(self, pin: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        wid = str(pin.get("wishlist_id") or "").strip()
        if not wid:
            raise ValueError("wishlist_id is required")
        status = "visited" if str(pin.get("status") or "").strip().lower() == "visited" else "want"
        row_data = {
            "wishlist_id": wid,
            "role_id": _clean_role(pin.get("role_id")),
            "world_id": str(pin.get("world_id") or "").strip(),
            "place_id": str(pin.get("place_id") or "").strip(),
            "name": str(pin.get("name") or "").strip()[:80],
            "city": str(pin.get("city") or "").strip()[:60],
            "region_name": str(pin.get("region_name") or "").strip()[:80],
            "lat": float(pin.get("lat") or 0.0),
            "lng": float(pin.get("lng") or 0.0),
            "status": status,
            "note": str(pin.get("note") or "").strip()[:240],
            "added_by": str(pin.get("added_by") or "user").strip()[:32] or "user",
            "created_at": str(pin.get("created_at") or now),
            "visited_at": str(pin.get("visited_at") or (now if status == "visited" else "")),
            "updated_at": str(pin.get("updated_at") or now),
        }
        with self.transaction():
            saved = self._conn.execute(
                """
                INSERT INTO wishlist_pins (
                    wishlist_id, role_id, world_id, place_id, name, city, region_name,
                    lat, lng, status, note, added_by, created_at, visited_at, updated_at
                ) VALUES (
                    :wishlist_id, :role_id, :world_id, :place_id, :name, :city, :region_name,
                    :lat, :lng, :status, :note, :added_by, :created_at, :visited_at, :updated_at
                )
                ON CONFLICT(wishlist_id) DO UPDATE SET
                    place_id=excluded.place_id,
                    name=excluded.name,
                    city=excluded.city,
                    region_name=excluded.region_name,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    status=excluded.status,
                    note=excluded.note,
                    visited_at=excluded.visited_at,
                    updated_at=excluded.updated_at
                WHERE wishlist_pins.role_id=excluded.role_id AND wishlist_pins.world_id=excluded.world_id
                """,
                row_data,
            )
            if not saved.rowcount:
                raise ValueError("愿望已属于其他世界或角色。")
        return row_data

    def list_wishlist_pins(
        self,
        world_id: str,
        role_id: str = "",
        *,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        wid = str(world_id or "").strip()
        rid = _clean_role(role_id)
        clauses = ["world_id=?"]
        params: list[Any] = [wid]
        if rid:
            clauses.append("role_id=?")
            params.append(rid)
        if status in ("want", "visited"):
            clauses.append("status=?")
            params.append(status)
        sql = f"SELECT * FROM wishlist_pins WHERE {' AND '.join(clauses)} ORDER BY CASE status WHEN 'want' THEN 0 ELSE 1 END, updated_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_wishlist_pin(r) for r in rows]

    def get_wishlist_pin(self, wishlist_id: str) -> dict[str, Any] | None:
        wid = str(wishlist_id or "").strip()
        if not wid:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM wishlist_pins WHERE wishlist_id=?",
                (wid,),
            ).fetchone()
        return self._row_to_wishlist_pin(row) if row is not None else None

    def find_wishlist_pin(
        self,
        world_id: str,
        role_id: str = "",
        *,
        place_id: str = "",
        name: str = "",
    ) -> dict[str, Any] | None:
        wid = str(world_id or "").strip()
        rid = _clean_role(role_id)
        pid = str(place_id or "").strip()
        pname = str(name or "").strip().lower()
        with self._lock:
            if pid:
                row = self._conn.execute(
                    "SELECT * FROM wishlist_pins WHERE world_id=? AND role_id=? AND place_id=? LIMIT 1",
                    (wid, rid, pid),
                ).fetchone()
                if row is not None:
                    return self._row_to_wishlist_pin(row)
            if pname:
                rows = self._conn.execute(
                    "SELECT * FROM wishlist_pins WHERE world_id=? AND role_id=?",
                    (wid, rid),
                ).fetchall()
                for r in rows:
                    if str(r["name"] or "").strip().lower() == pname:
                        return self._row_to_wishlist_pin(r)
        return None

    def delete_wishlist_pin(self, wishlist_id: str) -> bool:
        wid = str(wishlist_id or "").strip()
        if not wid:
            return False
        with self.transaction():
            cur = self._conn.execute(
                "DELETE FROM wishlist_pins WHERE wishlist_id=?",
                (wid,),
            )
            return bool(cur.rowcount and cur.rowcount > 0)
