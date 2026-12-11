"""Shared typing surface for the map companion domain-service mixins.

Every domain service in ``core/services/`` is a mixin composed by the thin
:class:`core.map_service.MapCompanionService` facade. They all operate on the
same facade-owned state, declared here (annotations only, zero runtime cost) so
each module type-checks in isolation without importing the facade.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..encounter_engine import EncounterEngine
from ..geo_gateway import GeoGateway
from ..living_routine import LivingRoutineEngine
from ..offline_packs import OfflinePackManager
from ..routing_engine import RoutingEngine
from ..spatial_renderer import VisionSnapshotCache
from ..sse_hub import SSEEventHub
from ..storage import MapStorage
from ..weather_service import WeatherService
from ..worldpack import WorldPackManager


class MapServiceBase:
    """Annotation-only declaration of the facade state shared by every domain mixin."""

    plugin_root: Path
    data_dir: Path
    assets_dir: Path
    presets_dir: Path
    config: dict[str, Any]

    storage: MapStorage
    weather_service: WeatherService
    routing_engine: RoutingEngine
    encounter_engine: EncounterEngine
    geo_gateway: GeoGateway
    worldpack_mgr: WorldPackManager
    offline_packs: OfflinePackManager
    sse_hub: SSEEventHub
    living_routine: LivingRoutineEngine
    vision_cache: VisionSnapshotCache

    _arrival_locks: dict[str, asyncio.Lock]
    _arrival_sync_lock: threading.RLock
    _ws_subscribers: set[Callable[[str, dict[str, Any]], Awaitable[None]]]
    _bg_task: asyncio.Task[Any] | None
    _main_event_loop: asyncio.AbstractEventLoop | None
    _stopped: bool
