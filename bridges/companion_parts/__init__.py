"""Cohesive submodules composing ``bridges.companion_bridge.CompanionBridge``."""

from __future__ import annotations

from .cep_v2_adapter import CepV2AdapterMixin
from .helpers import (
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
    compact_prompt_context,
    estimate_compact_tokens,
    normalize_room_sync_payload,
    normalize_spatial_interaction,
)
from .legacy_compat import LegacyCompatMixin
from .location_context import LocationContextMixin
from .media_bridge import MediaBridgeMixin, invoke_external_album_image_registration
from .room_sync_bridge import RoomSyncBridgeMixin
from .snapshot_mapper import SnapshotMapperMixin

__all__ = [
    "PLUGIN_ID",
    "STATUS_SCHEMA",
    "LOCATION_SCHEMA",
    "VISUAL_BRIEF_SCHEMA",
    "ROOM_SYNC_SCHEMA",
    "ROOM_HINT_SCHEMA",
    "SPATIAL_INTERACTION_SCHEMA",
    "CEP_ACTIVITY_SCHEMA",
    "EXTERNAL_STATE_SCHEMA",
    "EXTERNAL_PROACTIVE_SCHEMA",
    "EXTENSION_PERMISSIONS_CHANGED_TOPIC",
    "DEFAULT_SYNC_CAPABILITIES",
    "ROOM_SYNC_ORIGINS",
    "HOST_FEATURE_METHODS",
    "CEP_V1_EVENT_TOPICS",
    "normalize_room_sync_payload",
    "normalize_spatial_interaction",
    "estimate_compact_tokens",
    "compact_prompt_context",
    "invoke_external_album_image_registration",
    "CepV2AdapterMixin",
    "SnapshotMapperMixin",
    "LocationContextMixin",
    "RoomSyncBridgeMixin",
    "MediaBridgeMixin",
    "LegacyCompatMixin",
]
