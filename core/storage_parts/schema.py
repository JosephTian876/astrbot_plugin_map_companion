"""SQLite DDL definitions and declarative ``PRAGMA user_version`` migration table.

Introduces:
  - ``SCHEMA_VERSION``: authoritative integer target for ``PRAGMA user_version``.
  - ``SchemaMigration`` & ``MIGRATIONS``: ordered, idempotent migration table.
  - ``StorageSchemaMixin``: applies pending migrations in strict version order while
    staying 100% lossless and idempotent for pre-versioned ``user_version == 0`` DBs
    and repairing any schema drift safely.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .. import diagnostics
from .common import (
    PRIVATE_TABLES,
    _COMMUTE_PREFIX_MODES,
    _LEGACY_COMMUTE_CAPTION_RE,
    _count_rows,
    _strip_bilingual_paren,
)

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


# Column specs for WorldPack v2/v2.2+ schema checks and upgrades.
_WORLDS_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tagline", "TEXT NOT NULL DEFAULT ''"),
    ("aesthetic_hint", "TEXT NOT NULL DEFAULT ''"),
    ("default_city_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("vector_map_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("world_familiarity", "TEXT NOT NULL DEFAULT 'mostly_known'"),
    ("discovered_place_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("schema_version", "INTEGER NOT NULL DEFAULT 2"),
    ("template_id", "TEXT NOT NULL DEFAULT ''"),
    ("canon_json", "TEXT NOT NULL DEFAULT '{}'"),
)

_INDOOR_SPACES_V2_COLUMNS: tuple[tuple[str, str], ...] = (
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
)

_PRESENCE_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("queue_revision", "TEXT NOT NULL DEFAULT ''"),
    ("queued_next_place_id", "TEXT"),
    ("pending_arrival_prompt_json", "TEXT"),
    ("custom_mood_note", "TEXT NOT NULL DEFAULT ''"),
    ("co_present_expires_at", "TEXT NOT NULL DEFAULT ''"),
)

_ITINERARY_EXTRA_COLUMNS: tuple[str, ...] = (
    "owner_key",
    "calendar_date",
    "calendar_timezone",
    "source_event",
    "activity_ends_at",
    "arrived_at",
)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _table_indexes(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA index_list({table})").fetchall()}


def _needs_private_owners_heal(conn: sqlite3.Connection) -> bool:
    for table in PRIVATE_TABLES:
        cols = _table_columns(conn, table)
        if cols and "owner_key" not in cols:
            return True
    return False


def _needs_v2_columns_heal(conn: sqlite3.Connection) -> bool:
    world_cols = _table_columns(conn, "worlds")
    if any(col not in world_cols for col, _ in _WORLDS_V2_COLUMNS):
        return True
    indoor_cols = _table_columns(conn, "indoor_spaces")
    if any(col not in indoor_cols for col, _ in _INDOOR_SPACES_V2_COLUMNS):
        return True
    presence_cols = _table_columns(conn, "presence_state")
    if any(col not in presence_cols for col, _ in _PRESENCE_V2_COLUMNS):
        return True
    album_cols = _table_columns(conn, "travel_album")
    if not {"legacy_commute", "legacy_location_json", "art_key"} <= album_cols:
        return True
    leg_cols = _table_columns(conn, "itinerary_legs")
    if any(col not in leg_cols for col in _ITINERARY_EXTRA_COLUMNS):
        return True
    if "thumbnail_b64" not in _table_columns(conn, "indoor_revisions"):
        return True
    snap_cols = _table_columns(conn, "world_snapshots")
    if "summary_json" not in snap_cols:
        return True
    if conn.execute("SELECT 1 FROM world_snapshots WHERE summary_json IS NULL LIMIT 1").fetchone() is not None:
        return True
    return False


def _needs_role_scoping_heal(conn: sqlite3.Connection) -> bool:
    if "capture_json" not in _table_columns(conn, "photo_pins"):
        return True
    album_cols = _table_columns(conn, "travel_album")
    if "capture_json" not in album_cols or "role_id" not in album_cols:
        return True
    album_indexes = _table_indexes(conn, "travel_album")
    if not {"idx_travel_album_role_created", "idx_album_page"} <= album_indexes:
        return True
    if "origin" not in _table_columns(conn, "transit_edges"):
        return True
    if "role_id" not in _table_columns(conn, "ui_prefs"):
        return True
    return False


def _needs_legacy_commute_heal(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT 1 FROM travel_album WHERE legacy_commute=1 LIMIT 1").fetchone()
    return row is not None


@dataclass(frozen=True)
class SchemaMigration:
    """One declarative, idempotent SQLite schema migration step."""

    version: int
    name: str
    description: str
    apply: Callable[[Any], Any]
    needs_heal: Callable[[sqlite3.Connection], bool] | None = None
    run_before_ddl: bool = False


SCHEMA_VERSION: int = 4

MIGRATIONS: tuple[SchemaMigration, ...] = (
    SchemaMigration(
        version=1,
        name="private_owner_scoping",
        description="Add owner_key to private tables (plus proactive_candidates.world_id) with verified backup.",
        apply=lambda storage: storage._migrate_private_owners(),
        needs_heal=_needs_private_owners_heal,
        run_before_ddl=True,
    ),
    SchemaMigration(
        version=2,
        name="worldpack_v2_columns_and_tables",
        description="Ensure WorldPack v2/v2.2+ columns, itinerary/indoor/town/snapshot tables, and summary_json backfill.",
        apply=lambda storage: storage._migrate_v2_columns(),
        needs_heal=_needs_v2_columns_heal,
    ),
    SchemaMigration(
        version=3,
        name="role_scoping_plan_a_m2",
        description="Add capture_json/origin, travel_album.role_id, and rebuild ui_prefs with PK (role_id, pref_key).",
        apply=lambda storage: storage._migrate_role_scoping(),
        needs_heal=_needs_role_scoping_heal,
    ),
    SchemaMigration(
        version=4,
        name="legacy_commute_album_titles",
        description="v3.4.0 idempotent zero-loss backfill for legacy commute travel_album titles.",
        apply=lambda storage: storage._migrate_legacy_commute_album_titles_locked(),
        needs_heal=_needs_legacy_commute_heal,
    ),
)


class StorageSchemaMixin:
    """Schema initialization, ``PRAGMA user_version`` tracking, and idempotent migrations."""

    def get_schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row else 0

    @property
    def schema_version(self) -> int:
        return self.get_schema_version()

    def _apply_schema_migrations_locked(self) -> int:
        """Apply declarative ``MIGRATIONS`` in ascending order and advance ``PRAGMA user_version``.

        - Legacy unversioned DBs (``user_version == 0``) run every migration 1..SCHEMA_VERSION
          idempotently without losing any columns or rows.
        - Fresh DBs initialize ``SCHEMA_SQL`` and advance cleanly to ``SCHEMA_VERSION``.
        - Already-versioned DBs skip unnecessary DDL unless a lightweight drift probe
          detects missing columns/indexes or pending row backfills.
        """
        row = self._conn.execute("PRAGMA user_version").fetchone()
        current_version = int(row[0]) if row else 0

        for migration in MIGRATIONS:
            if not migration.run_before_ddl:
                continue
            should_run = current_version < migration.version or (
                migration.needs_heal is not None and migration.needs_heal(self._conn)
            )
            if should_run:
                migration.apply(self)
                if migration.version > current_version:
                    self._conn.execute(f"PRAGMA user_version = {int(migration.version)}")
                    current_version = int(migration.version)

        self._conn.executescript(SCHEMA_SQL)
        self.client_scope_salt = self._conn.execute(
            "SELECT salt FROM client_scope_key WHERE singleton=1"
        ).fetchone()[0]

        for migration in MIGRATIONS:
            if migration.run_before_ddl:
                continue
            should_run = current_version < migration.version or (
                migration.needs_heal is not None and migration.needs_heal(self._conn)
            )
            if should_run:
                migration.apply(self)
                if migration.version > current_version:
                    self._conn.execute(f"PRAGMA user_version = {int(migration.version)}")
                    current_version = int(migration.version)

        if current_version < SCHEMA_VERSION:
            self._conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            current_version = int(SCHEMA_VERSION)
        return current_version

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
                    cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(proactive_candidates)")}
                    if "world_id" not in cols:
                        self._conn.execute(
                            "ALTER TABLE proactive_candidates ADD COLUMN world_id TEXT NOT NULL DEFAULT ''"
                        )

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
        for col, ddl in _WORLDS_V2_COLUMNS:
            if col not in world_cols:
                self._conn.execute(f"ALTER TABLE worlds ADD COLUMN {col} {ddl}")

        indoor_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(indoor_spaces)").fetchall()}
        for col, ddl in _INDOOR_SPACES_V2_COLUMNS:
            if col not in indoor_cols:
                self._conn.execute(f"ALTER TABLE indoor_spaces ADD COLUMN {col} {ddl}")

        presence_cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(presence_state)").fetchall()}
        for col, ddl in _PRESENCE_V2_COLUMNS:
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
        for name in _ITINERARY_EXTRA_COLUMNS:
            if name not in leg_columns:
                self._conn.execute(f"ALTER TABLE itinerary_legs ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scoped_itinerary "
            "ON itinerary_legs(owner_key,world_id,role_id,source,calendar_date,calendar_timezone,status)"
        )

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
            [
                (
                    json.dumps(self._snapshot_summary(row["bundle_json"], row["presence_json"]), ensure_ascii=False),
                    row["snapshot_id"],
                )
                for row in pending
            ],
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
            updates.append(
                (
                    f"在途 · 前往 {dest}"[:120],
                    dest_place["place_id"],
                    dest_place["city"] or cur_city,
                    original,
                    str(r["entry_id"]),
                )
            )

        with self.transaction() as conn:
            conn.executemany(
                "UPDATE travel_album SET place_name=?, place_id=?, city=?, legacy_location_json=? "
                "WHERE entry_id=? AND legacy_commute=1",
                updates,
            )
            # Ambiguous rows stay as they were. A future place rename cannot make them eligible.
            conn.execute("UPDATE travel_album SET legacy_commute=0 WHERE legacy_commute=1")
        diagnostics.logger.info("Backfilled %d legacy commute travel_album titles", len(updates))
        return len(updates)

    def migrate_legacy_commute_album_titles(self) -> int:
        """Public idempotent trigger for the legacy commute travel_album backfill."""
        with self._lock:
            return self._migrate_legacy_commute_album_titles_locked()
