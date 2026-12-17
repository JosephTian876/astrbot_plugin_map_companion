"""Shared constants, SQLite helpers, and legacy single-file migration utilities.

Pure ``core/`` submodule (stdlib + core-only; never imports third-party or bridge modules).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from .. import diagnostics

WORLD_DB_FILENAME = "world.sqlite3"
CACHE_DIRNAME = "cache"
TILE_CACHE_DB_FILENAME = "tiles.sqlite3"
LEGACY_DB_FILENAME = "map_companion.sqlite3"
PRE_SPLIT_BACKUP_SUFFIX = ".pre_split.bak"

# Disposable, regenerable tables that live in ``cache/tiles.sqlite3`` (never in ``world.sqlite3``).
CACHE_TABLES: tuple[str, ...] = ("tile_cache", "route_cache")
# Per-role state tables that gained a ``role_id TEXT NOT NULL DEFAULT ''`` column in Plan-A M2.
ROLE_SCOPED_MIGRATED_TABLES: tuple[str, ...] = ("travel_album", "ui_prefs")
PRIVATE_TABLES: tuple[str, ...] = (
    "photo_pins",
    "place_memories",
    "scene_messages",
    "art_jobs",
    "travel_album",
    "proactive_candidates",
    "indoor_proposals",
    "itinerary_legs",
)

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

MAX_REVISION_THUMBNAIL_BYTES: int = 96 * 1024  # 96 KiB safety ceiling per revision snapshot
_ALLOWED_THUMB_DATA_PREFIXES: tuple[str, ...] = (
    "data:image/jpeg;base64,",
    "data:image/jpg;base64,",
    "data:image/png;base64,",
    "data:image/webp;base64,",
)


def _strip_bilingual_paren(text: str) -> str:
    return re.sub(r"\s*[\(（][^)）]*[\)）]\s*", "", str(text or "")).strip()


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
