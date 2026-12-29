"""Thread-safe SQLite (WAL mode) persistence facade for astrbot_plugin_map_companion.

Composes domain repository mixins under ``core/storage_parts/`` while re-exporting
every public and legacy symbol for 100% backward compatibility:

  - ``core.storage_parts.schema``: DDL + declarative ``PRAGMA user_version`` migration table
  - ``core.storage_parts.worlds``: worlds, places, transit edges, town layouts, world snapshots
  - ``core.storage_parts.indoor``: indoor spaces, timeline revisions, receipts, cobuild proposals
  - ``core.storage_parts.presence``: presence state, journey logs, place memories, scene chat, proactive
  - ``core.storage_parts.media``: private media auth, photo pins, art jobs, travel album, photo budgets
  - ``core.storage_parts.itinerary``: autonomous itinerary legs, daily plans, wishlist pins
  - ``core.storage_parts.settings``: runtime settings, role-scoped UI prefs, quota ledger, tile/route caches

Durable vs disposable split (Plan-A M3):

  - ``<data_dir>/world.sqlite3``        durable world state (WAL; ``backup_to``)
  - ``<data_dir>/cache/tiles.sqlite3``  regenerable caches (``CACHE_TABLES``: tile_cache LRU, route_cache TTL)
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import diagnostics
from .config_defaults import DEFAULT_TILE_CACHE_MAX_MB
from .storage_parts.common import (  # noqa: F401
    CACHE_DIRNAME,
    CACHE_TABLES,
    LEGACY_DB_FILENAME,
    MAX_REVISION_THUMBNAIL_BYTES,
    PRE_SPLIT_BACKUP_SUFFIX,
    PRIVATE_TABLES,
    ROLE_SCOPED_MIGRATED_TABLES,
    TILE_CACHE_DB_FILENAME,
    WORLD_DB_FILENAME,
    _ALLOWED_THUMB_DATA_PREFIXES,
    _COMMUTE_PREFIX_MODES,
    _LEGACY_COMMUTE_CAPTION_RE,
    _clean_role,
    _count_rows,
    _loads,
    _preserve_legacy_db,
    _relocate_legacy_disk_tile_cache,
    _strip_bilingual_paren,
    _unlink_quiet,
    _user_tables,
    migrate_legacy_single_file_db,
    normalize_revision_thumbnail_b64,
)
from .storage_parts.indoor import IndoorStorageMixin
from .storage_parts.itinerary import ItineraryStorageMixin
from .storage_parts.media import MediaStorageMixin
from .storage_parts.presence import PresenceStorageMixin
from .storage_parts.schema import (  # noqa: F401
    CACHE_SCHEMA_SQL,
    MIGRATIONS,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    SchemaMigration,
    StorageSchemaMixin,
)
from .storage_parts.settings import SettingsStorageMixin
from .storage_parts.worlds import WorldsStorageMixin

__all__ = [
    "MapStorage",
    "WORLD_DB_FILENAME",
    "CACHE_DIRNAME",
    "TILE_CACHE_DB_FILENAME",
    "LEGACY_DB_FILENAME",
    "PRE_SPLIT_BACKUP_SUFFIX",
    "CACHE_TABLES",
    "ROLE_SCOPED_MIGRATED_TABLES",
    "PRIVATE_TABLES",
    "MAX_REVISION_THUMBNAIL_BYTES",
    "SCHEMA_VERSION",
    "SchemaMigration",
    "MIGRATIONS",
    "SCHEMA_SQL",
    "CACHE_SCHEMA_SQL",
    "migrate_legacy_single_file_db",
    "normalize_revision_thumbnail_b64",
]


class MapStorage(
    StorageSchemaMixin,
    WorldsStorageMixin,
    IndoorStorageMixin,
    PresenceStorageMixin,
    MediaStorageMixin,
    ItineraryStorageMixin,
    SettingsStorageMixin,
):
    """Thread-safe SQLite WAL persistence layer composed from domain repository mixins."""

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
        self._wishlist_index_lock = threading.Lock()
        self._wishlist_place_ids_by_world: dict[str, set[str]] = {}
        self._known_worlds_wishlist_index: set[str] = set()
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
            self._apply_schema_migrations_locked()
            if split:
                for table in CACHE_TABLES:
                    self._conn.execute(f'DROP TABLE IF EXISTS "{table}"')
            self._mark_stale_art_jobs_interrupted_locked()
            self._refresh_wishlist_index_locked()
        self.backfill_legacy_photo_pin_media()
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

    def _refresh_wishlist_index_locked(self) -> None:
        """Rebuild the pure-memory wishlist place index from SQLite while holding ``self._lock``."""
        try:
            world_rows = self._conn.execute("SELECT world_id FROM worlds").fetchall()
            wish_rows = self._conn.execute(
                "SELECT world_id, place_id FROM places WHERE LOWER(COALESCE(kind, ''))='wishlist'"
            ).fetchall()
        except Exception:
            return
        known = {str(r["world_id"] or "").strip() for r in world_rows if str(r["world_id"] or "").strip()}
        by_world: dict[str, set[str]] = {}
        for r in wish_rows:
            wid = str(r["world_id"] or "").strip()
            pid = str(r["place_id"] or "").strip()
            if wid and pid:
                known.add(wid)
                by_world.setdefault(wid, set()).add(pid)
        with self._wishlist_index_lock:
            self._known_worlds_wishlist_index = known
            self._wishlist_place_ids_by_world = by_world

    def is_wishlist_place_cached(self, world_id: str, place_id: str) -> bool:
        """O(1) pure-memory wishlist lookup (zero SQLite I/O; safe on the asyncio event loop)."""
        wid = str(world_id or "").strip()
        pid = str(place_id or "").strip()
        if not wid or not pid:
            return False
        with self._wishlist_index_lock:
            bucket = self._wishlist_place_ids_by_world.get(wid)
            return bool(bucket is not None and pid in bucket)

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
        """Wrap multi-row writes atomically inside ``BEGIN IMMEDIATE ... COMMIT`` (with nested ``SAVEPOINT``)."""
        listeners: list[Callable[[], None]] = []
        with self._lock:
            outer = self._tx_depth == 0
            sp_name = ""
            if outer:
                self._conn.execute("BEGIN IMMEDIATE;")
            else:
                sp_name = f"mc_sp_{self._tx_depth}"
                self._conn.execute(f"SAVEPOINT {sp_name};")
            checkpoint = len(self._commit_listeners)
            self._tx_depth += 1
            try:
                yield self._conn
                if outer:
                    self._conn.execute("COMMIT;")
                    listeners, self._commit_listeners = self._commit_listeners, []
                else:
                    self._conn.execute(f"RELEASE SAVEPOINT {sp_name};")
            except BaseException:
                del self._commit_listeners[checkpoint:]
                if outer:
                    try:
                        self._conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                else:
                    try:
                        self._conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
                        self._conn.execute(f"RELEASE SAVEPOINT {sp_name};")
                    except Exception:
                        pass
                self._refresh_wishlist_index_locked()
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

    def _require_owner(self, role_id: str | None) -> str:
        key = self.private_owner(role_id)
        if not key:
            raise ValueError("当前窗口身份不可用，请重新连接后再操作。")
        return key

    def _private_rows(
        self,
        role_id: str | None,
        *,
        include_private: bool = True,
        allow_public: bool = False,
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
