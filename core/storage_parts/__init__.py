"""Domain repository mixins and declarative SQLite migrations for ``core.storage``."""

from __future__ import annotations

from .common import (
    CACHE_DIRNAME,
    CACHE_TABLES,
    LEGACY_DB_FILENAME,
    MAX_REVISION_THUMBNAIL_BYTES,
    PRE_SPLIT_BACKUP_SUFFIX,
    PRIVATE_TABLES,
    ROLE_SCOPED_MIGRATED_TABLES,
    TILE_CACHE_DB_FILENAME,
    WORLD_DB_FILENAME,
    migrate_legacy_single_file_db,
    normalize_revision_thumbnail_b64,
)
from .indoor import IndoorStorageMixin
from .itinerary import ItineraryStorageMixin
from .media import MediaStorageMixin
from .presence import PresenceStorageMixin
from .schema import (
    CACHE_SCHEMA_SQL,
    MIGRATIONS,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    SchemaMigration,
    StorageSchemaMixin,
)
from .settings import SettingsStorageMixin
from .worlds import WorldsStorageMixin

__all__ = [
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
    "StorageSchemaMixin",
    "WorldsStorageMixin",
    "IndoorStorageMixin",
    "PresenceStorageMixin",
    "MediaStorageMixin",
    "ItineraryStorageMixin",
    "SettingsStorageMixin",
]
