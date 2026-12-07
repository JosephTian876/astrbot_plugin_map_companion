"""Cohesive domain services composed by :class:`core.map_service.MapCompanionService`.

The historical ~10k-line ``map_service.py`` god-object was decomposed (Strangler
Fig) into seven domain services, each a mixin over the shared facade state:

==========================  ==========================================================
``world_lifecycle``         worlds, places, templates, snapshots & rollback
``presence_travel``         presence FSM, commute, itinerary, sleep lock, arrival
``user_device_sync``        user GPS, phone status, trails, co-presence (per user/role)
``indoor_cobuild``          indoor spaces, furniture, blueprints, cottage room-sync
``scene_media``             scene art, album, photo pins, autonomous photo share
``memory_chat``             capsules, geo memory bridge, chat / ambient context
``runtime_config``          settings, prefs, themes, health, diagnostics, snapshots
==========================  ==========================================================

Sub-helper mixins (``world_editing``, ``presence_routine``, ``presence_itinerary``,
``indoor_editing``, ``scene_sight``, ``state_snapshot``) keep every module well
under the 1,200-line budget. All modules are pure Python (no framework imports).
"""

from __future__ import annotations

from .indoor_cobuild import IndoorCobuildService
from .memory_chat import MemoryChatService
from .presence_travel import PresenceTravelService
from .runtime_config import RuntimeConfigService
from .scene_media import SceneMediaService
from .user_device_sync import UserDeviceSyncService
from .world_lifecycle import WorldLifecycleService

DOMAIN_SERVICES: tuple[type, ...] = (
    WorldLifecycleService,
    PresenceTravelService,
    UserDeviceSyncService,
    IndoorCobuildService,
    SceneMediaService,
    MemoryChatService,
    RuntimeConfigService,
)

__all__ = [
    "DOMAIN_SERVICES",
    "IndoorCobuildService",
    "MemoryChatService",
    "PresenceTravelService",
    "RuntimeConfigService",
    "SceneMediaService",
    "UserDeviceSyncService",
    "WorldLifecycleService",
]
