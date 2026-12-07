"""Core domain modules for astrbot_plugin_map_companion.

STRICT ARCHITECTURAL BOUNDARY:
Modules inside ``core/`` MUST have ZERO AstrBot SDK imports so they remain
100% standalone, testable, and reusable across CLI, standalone web server,
and AstrBot plugin runtimes.
"""

from .world_models import (
    IndoorSpace,
    JourneyLog,
    PhotoPin,
    PlaceMemory,
    PlaceNode,
    PresenceState,
    ProactiveCandidate,
    RoomSpec,
    SceneMessage,
    SceneSnapshot,
    TransitEdge,
    WeatherInfo,
    World,
)

__all__ = [
    "World",
    "PlaceNode",
    "IndoorSpace",
    "RoomSpec",
    "TransitEdge",
    "PresenceState",
    "WeatherInfo",
    "SceneSnapshot",
    "JourneyLog",
    "PhotoPin",
    "PlaceMemory",
    "ProactiveCandidate",
    "SceneMessage",
]
