"""Low-coupling WorldProvider bridge to ``astrbot_plugin_private_companion`` V2.

Implements ``pc_hook_contract.md`` 100%:
- Synchronous ``companion_v2_status()`` (``companion.provider-status.v1``)
- Exact discovery through the active AstrBot Star registry
- ``register_world_provider()`` with all 7 callbacks (A–G)
- Strict ``<= 120``-token ``prompt_context`` compaction
- Strict ``<= 80``-char ``visual_brief`` compaction
- Strict ``scope_kind == "group"`` privacy stripping
- 100% crash-free standalone degradation when ``private_companion`` is absent
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import inspect
import functools
import json
import re
import time
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from . import diagnostics
from .extension_window import COMPANION_ID, ExtensionWindow, active_star
from .readonly_role import RoleReader
from .approved_artifacts import ApprovedArtifacts, ArtifactError

try:
    from ..core.fog_of_war import (
        WORLD_FAMILIARITY_LABELS,
        build_anti_spoiler_hint,
        is_place_discovered,
        resolve_discovered_place_ids,
    )
    from ..core.indoor_3d_schema import HOUSE_STYLE_PRESETS, normalize_house_style
    from ..core.map_service import MapCompanionService
    from ..core.photo_autonomy import format_photo_pin_caption, resolve_photo_pin_coords
    from ..core.presence_fsm import PresenceFSM
    from ..core.room_sync import normalize_room_sync_payload as normalize_room_document, sanitize_daily_outfit, sanitize_outfit_text
    from ..core.sleep_sync import extract_sleep_state, is_ambient_slice_fresh
    from ..core.weather_service import get_local_time_info
    from ..core.world_context_writer import (
        build_scene_visual_brief_text,
        build_world_live_context,
    )
    from ..core.media_access import MediaTarget
    from ..core.services.role_scope import current_memory_target
    from ..core.world_models import DEFAULT_ROLE_NAME, utc_now_iso
    from .gateway_mount import MAP_PROXY_PREFIX, MapGatewayMount
    from .peer_probe import (
        PeerCallable,
        PeerCapabilities,
        discard_awaitable,
        probe_callable,
        settle_awaitable,
    )
    from .scene_whisper import MapSceneWhisperRouter
except ImportError:
    from core.fog_of_war import (
        WORLD_FAMILIARITY_LABELS,
        build_anti_spoiler_hint,
        is_place_discovered,
        resolve_discovered_place_ids,
    )
    from core.indoor_3d_schema import HOUSE_STYLE_PRESETS, normalize_house_style
    from core.map_service import MapCompanionService
    from core.photo_autonomy import format_photo_pin_caption, resolve_photo_pin_coords
    from core.presence_fsm import PresenceFSM
    from core.room_sync import normalize_room_sync_payload as normalize_room_document, sanitize_daily_outfit, sanitize_outfit_text
    from core.sleep_sync import extract_sleep_state, is_ambient_slice_fresh
    from core.weather_service import get_local_time_info
    from core.world_context_writer import (
        build_scene_visual_brief_text,
        build_world_live_context,
    )
    from core.media_access import MediaTarget
    from core.services.role_scope import current_memory_target
    from core.world_models import DEFAULT_ROLE_NAME, utc_now_iso
    from bridges.gateway_mount import MAP_PROXY_PREFIX, MapGatewayMount
    from bridges.peer_probe import (
        PeerCallable,
        PeerCapabilities,
        discard_awaitable,
        probe_callable,
        settle_awaitable,
    )
    from bridges.scene_whisper import MapSceneWhisperRouter

PLUGIN_ID = "astrbot_plugin_map_companion"
STATUS_SCHEMA = "companion.provider-status.v1"
LOCATION_SCHEMA = "companion.world-location.v1"
VISUAL_BRIEF_SCHEMA = "companion.world-visual-brief.v1"
ROOM_SYNC_SCHEMA = "companion.room-sync.v1"
ROOM_HINT_SCHEMA = "companion.room-hint.v1"
SPATIAL_INTERACTION_SCHEMA = "companion.spatial-interaction.v1"
CEP_ACTIVITY_SCHEMA = "cep.activity.v1"
EXTERNAL_STATE_SCHEMA = "companion.external-state.v1"
EXTERNAL_PROACTIVE_SCHEMA = "companion.external-proactive.v1"
EXTENSION_PERMISSIONS_CHANGED_TOPIC = "extension.permissions_changed"
DEFAULT_SYNC_CAPABILITIES: frozenset[str] = frozenset({
    "role_identity.read",
    "role_context.read",
    "external_state.write",
    "room_state.sync",
    "device_context.read",
})
ROOM_SYNC_ORIGINS: frozenset[str] = frozenset({"map_companion", "private_companion"})

# Image/visual-brief actions that must NEVER receive indoor furniture/room background cues
# (prevents living-room sofa contamination in Cosplay / reference-edit / outfit-swap prompts).
_VISUAL_BRIEF_EXCLUDED_INTENTS: frozenset[str] = frozenset({
    "image.edit",
    "image_edit",
    "edit",
    "inpaint",
    "inpainting",
    "cosplay",
    "reference_edit",
    "outfit_swap",
    "character_edit",
    "portrait_edit",
    "virtual_tryon",
    "avatar_edit",
})

_GROUP_FORBIDDEN_CONTEXT_KEYS: frozenset[str] = frozenset({
    "distance_to_user_km",
    "distance_km",
    "user_city",
    "user_home_city",
    "user_stay_mode",
    "stay_mode",
    "home_base",
    "current_presence",
    "co_present",
    "timezone_diff_hours",
    "tz_diff_h",
    "user_weather",
    "past_visit",
    "user_home",
    "user_live_context",
    "recent_messages",
    "user_trail",
    "flight_arc",
    "trip_plan",
    "wifi_anchor",
})

_GROUP_ALLOWED_PROMPT_KEYS: frozenset[str] = frozenset({
    "place",
    "city",
    "local_time",
    "weather",
    "status",
    "activity",
    "familiarity",
    "timezone_mode",
    "transit",
    "room",
    "room_atmosphere",
    "recent_room_change",
    "scenery",
    "recent_slice",
    "nearby",
    "pets",
    "anti_spoiler",
})

# Optional WorldProvider callbacks, offered only when the host's ``register_world_provider`` declares them.
_OPTIONAL_PROVIDER_CALLBACKS: tuple[str, ...] = (
    "on_user_device_context",
    "on_room_hint",
    "on_sleep_state_changed",
    "on_room_sync",
)

# Public ``private_companion`` extension-API methods this bridge knows how to use (diagnostics only).
HOST_FEATURE_METHODS: tuple[str, ...] = (
    # CEP v1 generic pure opt-in microkernel hooks + minimal 3 primitives
    "capabilities",
    "register_context_provider",
    "unregister_context_provider",
    "subscribe_event",
    "unsubscribe_event",
    "emit_event",
    "emit_event_nowait",
    "register_gateway_extension",
    "unregister_gateway_extension",
    "companion_whisper",
    "register_ui_extension_card",
    "unregister_ui_extension_card",
    "record_external_album_image",
    "submit_extension_media_moment",
    "sync_room_state",
    # Legacy WorldProvider / companion hooks (backward compatible; push_role_state removed)
    "register_world_provider",
    "unregister_world_provider",
    "register_sleep_state_listener",
    "register_room_hint_listener",
    "register_world_hint_listener",
    "register_presence_interaction_listener",
    "get_companion_snapshot",
    "get_companion_mood",
    "get_timezone_policy",
    "get_world_map_user_device_context",
    "world_map_amap_request",
    "on_map_presence_changed",
    "get_cottage_room_layout",
    "patch_cottage_room_layout",
    "apply_room_sync",
    "get_room_sync_state",
    "submit_autonomous_photo_moment",
    "deliver_world_photo_to_user",
    "task_model_route",
)

CEP_V1_EVENT_TOPICS: tuple[str, ...] = (
    "device.context_updated",
    "moment.created",
    "role.state_changed",
    "activity.interaction",
    "media.generated",
)

# Snapshot keys of the ``companion.timezone-policy.v1`` document that Plan-A spreads into snapshots.
_TIMEZONE_POLICY_KEYS: tuple[str, ...] = (
    "timezone_mode",
    "configured_mode",
    "mode_explicit",
    "user_timezone",
    "configured_role_timezone",
    "effective_role_timezone",
    "role_timezone",
    "is_cross_timezone",
    "effective_timezone",
    "planning_timezone",
)


def _json_safe_mapping(raw: Any, *, max_items: int = 40, max_depth: int = 3) -> dict[str, Any]:
    """Shallow JSON-safe copy of a structured peer mapping (bounded size, no objects/bytes)."""
    if not isinstance(raw, Mapping) or max_depth <= 0:
        return {}
    out: dict[str, Any] = {}
    for key, val in list(raw.items())[:max_items]:
        if not isinstance(key, str):
            continue
        if val is None or isinstance(val, (bool, int, float)):
            out[key] = val
        elif isinstance(val, str):
            out[key] = val[:600]
        elif isinstance(val, Mapping):
            out[key] = _json_safe_mapping(val, max_items=max_items, max_depth=max_depth - 1)
        elif isinstance(val, (list, tuple)):
            out[key] = [
                v if (v is None or isinstance(v, (bool, int, float, str))) else _json_safe_mapping(v, max_depth=max_depth - 1)
                for v in list(val)[:16]
            ]
    return out


def _clean_text(value: Any, max_len: int) -> str:
    return " ".join(str(value or "").split())[:max_len]


def normalize_room_sync_payload(raw: Mapping[str, Any] | None, *, default_origin="private_companion"):
    """Use the shared schema without converting nested lighting into a string."""
    if not isinstance(raw, Mapping):
        return None
    return normalize_room_document({"origin": default_origin, **raw})


def _infer_spatial_extension(raw: Mapping[str, Any]) -> str:
    """Infer neutral native-extension source (``game|together|live|reality``) from schema/fields/kind."""
    ext_field = _clean_text(raw.get("extension") or raw.get("extension_id"), 32).lower()
    if ext_field in ("together", "game", "live", "reality"):
        return ext_field
    src_field = _clean_text(raw.get("source"), 32).lower()
    if src_field in ("together", "game", "live", "reality"):
        return src_field
    if raw.get("game_type") or raw.get("game") or raw.get("match_id"):
        return "game"
    kind_val = _clean_text(
        raw.get("kind") or raw.get("activity") or raw.get("event") or raw.get("activity_type"),
        48,
    ).lower()
    if kind_val.startswith("game_") or kind_val in ("game", "match", "gomoku", "chess", "xiangqi", "go", "turtle_soup", "draw_guess"):
        return "game"
    if kind_val.startswith("together_") or kind_val in ("together", "watch_party", "listen_together", "voice_call", "video_call", "screening"):
        return "together"
    if kind_val.startswith("live_") or kind_val in ("live", "live2d", "avatar"):
        return "live"
    if kind_val.startswith("reality_") or kind_val in ("reality", "gps", "weather_care"):
        return "reality"
    return ext_field


def normalize_spatial_interaction(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Normalize a native-extension (together/game/live/reality) spatial interaction event.

    Supports ``schema == companion.spatial-interaction.v1``, neutral ``schema == cep.activity.v1``,
    explicit ``extension`` / ``source`` ∈ ``together|game|live|reality``, and raw activity kinds
    such as ``game_room_created`` / ``together_room_created``. Returns ``None`` for legacy
    presence actions (join/observe/leave/room_interact/room_hint).
    """
    if not isinstance(raw, Mapping):
        return None
    schema = str(raw.get("schema") or "").strip()
    src_field = _clean_text(raw.get("source"), 32).lower()
    extension = _infer_spatial_extension(raw)
    if schema not in (SPATIAL_INTERACTION_SCHEMA, CEP_ACTIVITY_SCHEMA) and not extension:
        return None
    raw_detail = raw.get("detail")
    detail_text = _clean_text(raw_detail, 240) if isinstance(raw_detail, str) else ""
    detail_map = _json_safe_mapping(raw_detail) if isinstance(raw_detail, Mapping) else {}
    observed_at = _clean_text(raw.get("occurred_at") or raw.get("observed_at") or raw.get("at"), 64)
    activity = _clean_text(
        raw.get("game_type") or raw.get("activity") or raw.get("kind") or raw.get("game") or raw.get("event") or raw.get("action"),
        48,
    ).lower()
    if ":" in activity and activity.startswith("native_v2:"):
        activity = activity.split(":", 1)[1]
    phase = _clean_text(raw.get("phase") or raw.get("state"), 24).lower()
    raw_kind = _clean_text(raw.get("kind") or raw.get("event"), 48).lower()
    if extension == "together" and (not raw.get("activity") or activity.startswith("together_")):
        mode = str(raw.get("mode") or "").strip().lower()
        activity = {"call": "voice_call", "video_call": "video_call", "watch": "watch_party"}.get(
            mode, "watch_party" if raw_kind.startswith("together_") else activity
        )
    if not phase and raw.get("active") is False:
        phase = "end"
    if not phase and raw_kind:
        if raw_kind.endswith(("_created", "_started", "_joined", "_opened")):
            phase = "start"
        elif raw_kind.endswith(("_ended", "_closed", "_finished", "_left")):
            phase = "end"
        elif raw_kind.endswith(("_updated", "_progress", "_heartbeat")):
            phase = "update"
    out: dict[str, Any] = {
        "schema": SPATIAL_INTERACTION_SCHEMA,
        "source": extension or src_field,
        "extension": extension or src_field,
        "action": _clean_text(raw.get("action"), 48).lower(),
        "kind": raw_kind or activity,
        "activity": activity,
        "user_id": _clean_text(raw.get("user_id"), 160),
        "role_id": _clean_text(raw.get("role_id"), 160),
        "scope_kind": _clean_text(raw.get("scope_kind") or raw.get("scope") or "private", 16).lower(),
        "at": observed_at,
        "observed_at": observed_at,
        "label": _clean_text(raw.get("label") or raw.get("title") or detail_text, 120),
        "detail": detail_map if detail_map else detail_text,
    }
    if phase:
        out["phase"] = phase
    if "active" in raw or phase in ("start", "update", "end"):
        out["active"] = raw.get("active", phase != "end")
    if "revision" in raw:
        out["revision"] = raw["revision"]
    if "world_id" in raw:
        out["world_id"] = raw["world_id"]
    if "co_present" in raw:
        out["co_present"] = bool(raw.get("co_present"))
    elif out["source"] in ("together", "game") and out.get("active", True):
        out["co_present"] = True
    for opt_key, lim in (
        ("mode", 32),
        ("room_id", 120),
        ("room_hint", 64),
        ("tag", 64),
        ("hotkey_id", 64),
        ("session_id", 161),
        ("match_id", 161),
        ("game", 48),
        ("game_type", 64),
    ):
        val = _clean_text(raw.get(opt_key), lim)
        if val:
            out[opt_key] = val
    if extension == "game" and not (out.get("session_id") or out.get("match_id")) and schema == CEP_ACTIVITY_SCHEMA:
        out["session_id"] = _clean_text(raw.get("room_id"), 161)
    for map_key in ("weather", "mood", "result", "location"):
        if isinstance(raw.get(map_key), Mapping):
            out[map_key] = _json_safe_mapping(raw[map_key])
    return out


def _room_confirmed(value: Any) -> bool:
    if isinstance(value, Mapping):
        flags = [value[k] for k in ("ok", "accepted", "synced", "applied", "saved") if k in value]
        return bool(flags) and not value.get("scheduled") and all(flag is True for flag in flags)
    return value is True


def _peer_result_ok(res: Any) -> bool:
    """Interpret a peer write result: explicit ok/accepted/synced flags win, ``None`` means no error."""
    if isinstance(res, Mapping):
        for key in ("ok", "accepted", "synced", "applied", "saved"):
            if key in res:
                return bool(res.get(key))
        return True
    if res is None:
        return True
    return bool(res)


def _truncate_chars(text: str, max_chars: int) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(1, max_chars - 1)].rstrip() + "…"


def estimate_compact_tokens(payload: Mapping[str, Any]) -> int:
    """Conservative token estimator (~1.3 chars/token for CJK-heavy JSON)."""
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    cjk_count = sum(1 for ch in serialized if "\u4e00" <= ch <= "\u9fff")
    ascii_count = len(serialized) - cjk_count
    return int(cjk_count * 0.85 + ascii_count * 0.30) + 2


def compact_prompt_context(raw: dict[str, Any], *, max_tokens: int = 120) -> dict[str, Any]:
    """Ensure ``prompt_context`` strictly fits within ``<= 120`` tokens while protecting ``transit``."""
    ctx = {k: v for k, v in raw.items() if v is not None and v != ""}
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    # Progressive compaction preserving highest-signal spatial & active transit fields first.
    if "scenery" in ctx:
        ctx["scenery"] = _truncate_chars(str(ctx["scenery"]), 24)
    if "recent_slice" in ctx:
        ctx["recent_slice"] = _truncate_chars(str(ctx["recent_slice"]), 24)
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    if "activity" in ctx:
        ctx["activity"] = _truncate_chars(str(ctx["activity"]), 20)
    if "familiarity" in ctx:
        ctx["familiarity"] = _truncate_chars(str(ctx["familiarity"]), 14)
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    ctx.pop("recent_slice", None)
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    ctx.pop("familiarity", None)
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    ctx.pop("scenery", None)
    if estimate_compact_tokens(ctx) <= max_tokens:
        return ctx

    for low_key in ("user_weather", "tz_diff_h", "user_city", "nearby", "room_3d"):
        if low_key in ctx:
            ctx.pop(low_key, None)
            if estimate_compact_tokens(ctx) <= max_tokens:
                return ctx

    if "place" in ctx:
        ctx["place"] = _truncate_chars(str(ctx["place"]), 18)
    if "activity" in ctx and estimate_compact_tokens(ctx) > max_tokens:
        ctx.pop("activity", None)
    if isinstance(ctx.get("transit"), dict) and estimate_compact_tokens(ctx) > max_tokens:
        tr = dict(ctx["transit"])
        tr.pop("from_place_name", None)
        if "to_place_name" in tr:
            tr["to_place_name"] = _truncate_chars(str(tr["to_place_name"]), 16)
        ctx["transit"] = tr
        if estimate_compact_tokens(ctx) > max_tokens:
            tr = dict(ctx["transit"])
            tr.pop("phase_label", None)
            ctx["transit"] = tr
    return ctx


def discover_private_companion_api(context: Any | None = None) -> Any | None:
    """Resolve the public API of the exact active host plugin."""
    return getattr(active_star(context, COMPANION_ID), "extension_api", None)


class CompanionBridge:
    """Bridge connecting ``MapCompanionService`` to ``private_companion`` V2."""

    SNAPSHOT_CACHE_TTL_S: float = 3.0
    MOOD_CACHE_TTL_S: float = 5.0
    ROLE_PROFILE_CACHE_TTL_S: float = 45.0

    def __init__(
        self,
        service: MapCompanionService,
        *,
        plugin: object | None = None,
        astrbot_context: Any | None = None,
        is_enabled_fn: Callable[[], bool] | None = None,
        is_ready_fn: Callable[[], bool] | None = None,
        scene_art_bridge: Any | None = None,
        avatar_sync_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.service = service
        self._plugin = plugin
        self._astrbot_context: Any | None = astrbot_context or getattr(plugin, "context", None)
        self._is_enabled_fn = is_enabled_fn or (lambda: bool(service.config.get("enabled", True)))
        self._is_ready_fn = is_ready_fn or (lambda: True)
        self._avatar_sync_fn: Callable[..., Any] | None = avatar_sync_fn
        if scene_art_bridge is None:
            # A standalone server may already own this service's image store.
            server_bridge = getattr(getattr(plugin, "web_server", None), "scene_art_bridge", None)
            if getattr(server_bridge, "service", None) is service:
                scene_art_bridge = server_bridge
        self._scene_art_bridge: Any | None = scene_art_bridge
        self._host_api: Any | None = None
        self._registration_id: str | None = None
        self._resolved_user_id: str = ""
        self._resolved_role_id: str = ""
        self._pc_to_map_role_id: dict[str, str] = {}
        self._map_to_pc_role_id: dict[str, str] = {}
        self._last_reconcile_mono: float = 0.0
        self._caps: PeerCapabilities | None = None
        self._accepted_callbacks: frozenset[str] = frozenset()
        self._sleep_listener_token: str = ""
        self._room_hint_listener_token: str = ""
        self._room_hint_unreg_name: str = ""
        # CEP v1 / v2 & Tier-0 vanilla readonly registration handles
        self._cep_mode: bool = False
        self._cep_v2_state_active: bool = False
        self._cep_v2_proactive_active: bool = False
        self._cep_v2_state_token: str = ""
        self._tier0_readonly_mode: bool = False
        self._cep_context_token: str = ""
        self._cep_event_tokens: list[tuple[str, str]] = []
        self._cep_gateway_token: str = ""
        self._cep_ui_card_token: str = ""
        self._gateway_mount: MapGatewayMount | None = None
        self._whisper_router: MapSceneWhisperRouter | None = None
        self._snapshot_cache_ttl_s: float = self.SNAPSHOT_CACHE_TTL_S
        self._mood_cache_ttl_s: float = self.MOOD_CACHE_TTL_S
        self._role_profile_cache_ttl_s: float = self.ROLE_PROFILE_CACHE_TTL_S
        self._snapshot_cache: dict[tuple[int, str, str], tuple[float, dict[str, Any]]] = {}
        self._snapshot_cache_epoch: int = 0
        self._mood_cache: dict[tuple[int, str, str, bool, int], tuple[float, dict[str, Any] | None]] = {}
        self._mood_cache_epoch: int = 0
        self._role_profile_cache: tuple[int, bool, float, dict[str, Any]] | None = None
        self._explicit_host_api: bool = False
        self._host_generation = 0
        self._reader: RoleReader | None = None
        self._connection_lock = threading.RLock()
        self._window_keys: dict[str, tuple[Any, ...]] = {}
        self._state_leases: dict[str, tuple[str, float, str]] = {}
        self._activity_summaries: dict[str, tuple[str, list[dict[str, Any]]]] = {}
        self._globe_telemetry_cache: dict[tuple[str, str], tuple[float, int, dict[str, Any]]] = {}
        self._globe_telemetry_ttl_s: float = 20.0
        self._globe_refresh_tasks: dict[tuple[str, str], asyncio.Task[Any]] = {}
        self._last_granted_capabilities: frozenset[str] = frozenset()
        self._last_permission_version: str = ""
        self._avatar_synced_grant_version: str = ""
        self._perm_heal_in_progress: bool = False
        self._perm_heal_rerun: bool = False

    def set_avatar_sync_fn(self, fn: Callable[..., Any] | None) -> None:
        """Bind async avatar sync callback invoked when ``role_identity.read`` becomes available."""
        self._avatar_sync_fn = fn

    def _resolve_avatar_sync_fn(self) -> Callable[..., Any] | None:
        if callable(self._avatar_sync_fn):
            return self._avatar_sync_fn
        bridge = getattr(self._plugin, "avatar_bridge", None)
        fn = getattr(bridge, "sync_from_companion", None)
        return fn if callable(fn) else None

    def invalidate_snapshot_cache(
        self,
        *,
        user_id: str | None = None,
        role_id: str | None = None,
    ) -> None:
        """Bump snapshot epoch and invalidate cached ``get_companion_snapshot`` entries."""
        self._snapshot_cache_epoch += 1
        if user_id is None and role_id is None:
            self._snapshot_cache.clear()
            return
        uid = str(user_id or "").strip()
        rid = str(role_id or "").strip()
        drop = [
            key
            for key in self._snapshot_cache
            if (key[1] == "" and key[2] == "")
            or (uid and key[1] in ("", uid))
            or (rid and key[2] in ("", rid))
        ]
        for key in drop:
            self._snapshot_cache.pop(key, None)

    def invalidate_mood_cache(self) -> None:
        """Bump write-epoch and clear cached ``get_live_mood`` entries."""
        self._mood_cache_epoch += 1
        self._mood_cache.clear()

    def invalidate_role_profile_cache(self) -> None:
        """Invalidate cached ``get_connected_role_profile`` entry."""
        self._role_profile_cache = None

    def clear_caches(self) -> None:
        """Clear all short-TTL bridge caches (useful on reconnect, unregister, and tests)."""
        self._snapshot_cache_epoch += 1
        if self._reader is not None:
            self._reader.clear()
        self._snapshot_cache.clear()
        self.invalidate_mood_cache()
        self._role_profile_cache = None
        self._globe_telemetry_cache.clear()

    def bind_role_id_mapping(self, pc_role_id: str, map_role_id: str = "") -> tuple[str, str]:
        """Maintain a stable bidirectional mapping ``canonical PC role_id <-> map world role_id``."""
        pc_rid = str(pc_role_id or "").strip()[:64]
        if not pc_rid:
            return "", ""
        explicit_map = str(map_role_id or "").strip()[:64]
        if explicit_map and explicit_map != pc_rid:
            # Verify explicit_map is a canonical map role (or resolve it)
            map_rid = self.service.resolve_canonical_role_id(explicit_map)
        else:
            map_rid = self.service.resolve_canonical_role_id(pc_rid)
        if not map_rid:
            map_rid = pc_rid
        self._pc_to_map_role_id[pc_rid] = map_rid
        self._map_to_pc_role_id[map_rid] = pc_rid
        if pc_rid != map_rid:
            remember = getattr(self.service, "_remember_role_alias", None)
            if callable(remember):
                try:
                    # Only persist alias when pc_rid does not own its own dedicated world
                    if not self.service.storage.list_worlds(pc_rid):
                        remember(pc_rid, map_rid)
                except Exception as exc:
                    diagnostics.logger.debug("Persisting role_id alias %s -> %s skipped: %s", pc_rid, map_rid, type(exc).__name__)
        if not self._resolved_role_id or self._resolved_role_id == map_rid:
            self._resolved_role_id = pc_rid
        return pc_rid, map_rid

    def resolve_host_role_id(self, role_id: str = "") -> str:
        """Translate a map world ``role_id`` (e.g. ``companion``) into the bound canonical PC ``role_id``."""
        req = str(role_id or "").strip()
        if req:
            if req in self._pc_to_map_role_id:
                return req
            mapped = self._map_to_pc_role_id.get(req)
            if mapped:
                return mapped
            rev_fn = getattr(self.service, "resolve_alias_for_canonical_role", None)
            if callable(rev_fn):
                try:
                    persisted = str(rev_fn(req) or "").strip()
                    if persisted:
                        self._pc_to_map_role_id[persisted] = req
                        self._map_to_pc_role_id[req] = persisted
                        return persisted
                except Exception:
                    pass
            return req
        if self._resolved_role_id:
            return self._resolved_role_id
        try:
            canon = str(self.service.resolve_canonical_role_id(None) or "").strip()
            if canon:
                if canon in self._map_to_pc_role_id:
                    return self._map_to_pc_role_id[canon]
                rev_fn = getattr(self.service, "resolve_alias_for_canonical_role", None)
                if callable(rev_fn):
                    persisted = str(rev_fn(canon) or "").strip()
                    if persisted:
                        self._pc_to_map_role_id[persisted] = canon
                        self._map_to_pc_role_id[canon] = persisted
                        return persisted
        except Exception:
            pass
        return ""

    def resolve_map_role_id(self, role_id: str = "") -> str:
        """Translate a canonical PC ``role_id`` (e.g. ``role-3884...``) into the map world ``role_id``."""
        req = str(role_id or "").strip()
        if req and req in self._pc_to_map_role_id:
            return self._pc_to_map_role_id[req]
        return self.service.resolve_canonical_role_id(req or None)

    def attach_scene_art_bridge(self, scene_art_bridge: Any | None) -> None:
        self._scene_art_bridge = scene_art_bridge

    @staticmethod
    def _is_host_api_alive(api: Any | None) -> bool:
        """Liveness probe for connected ``private_companion`` API (detects hot-reload & termination)."""
        if api is None:
            return False
        bus = getattr(api, "extension_bus", None)
        if bus is not None:
            if bool(getattr(bus, "closed", False)):
                return False
            is_live_fn = getattr(bus, "is_live", None)
            if callable(is_live_fn):
                try:
                    if not bool(is_live_fn()):
                        return False
                except Exception:
                    return False
        if getattr(api, "_terminated", False) is True:
            return False
        return True

    def _discover_host(self) -> Any | None:
        if self._astrbot_context is None:
            return discover_private_companion_api()
        return discover_private_companion_api(self._astrbot_context)

    def _window_target(self, *, role_id: str = "", user_id: str = "") -> dict[str, Any] | None:
        api = self._host_api
        if not isinstance(api, ExtensionWindow):
            return None
        grant = api.target(role_id=role_id, user_id=user_id)
        key = tuple(grant.get(k) for k in ("authorization_version", "account_id", "role_id", "window_id"))
        slot = grant.get("role_id") or role_id or ""
        if self._window_keys.get(slot) != key:
            self._window_keys[slot] = key
            self.clear_caches()
            self._resolved_user_id = ""
            self._resolved_role_id = ""
            self._state_leases.clear()
            self._activity_summaries.clear()
            self._last_reconcile_mono = 0.0
            invalidator = getattr(self.service, "_memory_cache_invalidator", None)
            if callable(invalidator):
                invalidator()
        return grant if grant["ok"] else None

    def _available_api(self, explicit: Any = None) -> Any | None:
        if not self._is_enabled_fn() or self.service.config.get("enable_companion_bridge", True) is not True:
            return None
        if explicit is not None:
            return explicit
        if isinstance(self._host_api, ExtensionWindow):
            return self._host_api if self._host_api.is_active() else None
        if self._host_api is not None:
            if not self._explicit_host_api and self._astrbot_context is not None and self._discover_host() is not self._host_api:
                return None
            return self._host_api if self._is_host_api_alive(self._host_api) else None
        return None

    @property
    def is_connected(self) -> bool:
        if not self._is_enabled_fn() or self.service.config.get("enable_companion_bridge", True) is not True:
            return False
        if isinstance(self._host_api, ExtensionWindow):
            return self._host_api.registered and self._host_api.is_active()
        if self._reader is not None:
            return self._reader.connected
        has_binding = bool(
            self._host_api is not None
            and (
                self._registration_id
                or self._cep_context_token
                or self._cep_v2_state_active
                or self._cep_v2_proactive_active
                or self._cep_gateway_token
                or self._cep_event_tokens
                or self._cep_ui_card_token
                or self._tier0_readonly_mode
            )
        )
        if not has_binding:
            return False
        if not self._is_host_api_alive(self._host_api):
            return False
        if not self._explicit_host_api:
            live_api = self._discover_host()
            if live_api is not self._host_api:
                return False
        return True

    @property
    def is_authorized(self) -> bool:
        """True only when connected AND (for CEP v2 ExtensionWindow) bound with >= 1 granted capability."""
        if not self.is_connected:
            return False
        if isinstance(self._host_api, ExtensionWindow):
            target = self._window_target()
            return bool(target and target.get("capabilities"))
        return True

    @property
    def host_handles_context_injection(self) -> bool:
        """True ONLY when the connected host injects map context (False in Tier-0 vanilla readonly mode)."""
        if isinstance(self._host_api, ExtensionWindow):
            grant = self._window_target()
            return bool(
                grant and "external_state.write" in grant["capabilities"]
                and (self._state_current(grant) or self._cep_context_token)
            )
        return bool(
            self.is_connected
            and (self._cep_context_token or self._cep_v2_state_active or self._registration_id)
        )

    @property
    def cep_v2_active(self) -> bool:
        """True when connected with CEP v2 external-state or external-proactive primitives."""
        return bool(self.is_connected and (self._cep_v2_state_active or self._cep_v2_proactive_active))

    @property
    def tier0_readonly_active(self) -> bool:
        """True when linked to upstream vanilla private_companion via readonly snapshot fallback."""
        return bool(self.is_connected and self._tier0_readonly_mode)

    @property
    def bridge_tier(self) -> str:
        """Return active companion bridge tier: cep_v2 | cep_v1 | legacy_world_provider | tier0_readonly | standalone."""
        if not self.is_connected:
            return "standalone"
        if self._cep_v2_state_active or self._cep_v2_proactive_active:
            return "cep_v2"
        if self._cep_mode:
            return "cep_v1"
        if self._registration_id:
            return "legacy_world_provider"
        if self._tier0_readonly_mode:
            return "tier0_readonly"
        return "standalone"

    @property
    def gateway_mount(self) -> MapGatewayMount | None:
        """Return active map-owned CEP v1 ``/map`` gateway mount when registered."""
        return self._gateway_mount

    @property
    def cep_v1_active(self) -> bool:
        """True when connected through CEP v1 generic pure opt-in hooks."""
        return bool(self._cep_mode and self.is_connected)

    # ------------------------------------------------ Capability probing
    def _peer(self, api: Any | None = None) -> PeerCapabilities | None:
        """Resolve (and cache per host object) the probed capabilities of ``private_companion``."""
        target = self._available_api(api)
        if target is None:
            return None
        if self._caps is None or self._caps.owner is not target:
            self._caps = PeerCapabilities(target)
        return self._caps

    def _host_declared_capabilities(self, api: Any | None = None) -> dict[str, Any]:
        """Safely read ``api.capabilities()`` metadata (e.g. ``cep_primitives``, ``amap_proxy``)."""
        caps = self._peer(api)
        if caps is None:
            return {}
        cap_fn = caps.get("capabilities")
        if cap_fn is None or not cap_fn.can_call():
            return {}
        try:
            raw = cap_fn.call()
            if discard_awaitable(raw) or not isinstance(raw, Mapping):
                return {}
            return _json_safe_mapping(raw)
        except Exception as exc:
            diagnostics.logger.debug("Host capabilities() probe skipped: %s", type(exc).__name__)
            return {}

    def host_capabilities(self) -> dict[str, Any]:
        """Secret-free diagnostics of which Plan-A seams & CEP v1 primitives the connected host exposes."""
        caps = self._peer()
        if caps is None:
            return {
                "connected": False,
                "api_version": "",
                "features": {},
                "accepted_callbacks": [],
                "cep_primitives": [],
                "amap_proxy": False,
            }
        declared = self._host_declared_capabilities(caps.owner)
        declared_prims = declared.get("cep_primitives")
        cep_primitives = (
            [str(p) for p in declared_prims if isinstance(p, str)]
            if isinstance(declared_prims, list)
            else [
                name
                for name in ("record_external_album_image", "submit_extension_media_moment", "sync_room_state")
                if caps.has(name)
            ]
        )
        amap_proxy_ready = bool(declared.get("amap_proxy")) if "amap_proxy" in declared else caps.has("world_map_amap_request")
        return {
            "connected": bool(self.is_connected),
            "authorized": self.is_authorized,
            "bridge_tier": self.bridge_tier,
            "cep_v2_active": self.cep_v2_active,
            "tier0_readonly": self.tier0_readonly_active,
            "host_handles_context_injection": self.host_handles_context_injection,
            "api_version": caps.api_version or str(declared.get("api_version") or ""),
            "features": caps.features(HOST_FEATURE_METHODS),
            "accepted_callbacks": sorted(self._accepted_callbacks),
            "cep_primitives": cep_primitives,
            "amap_proxy": amap_proxy_ready,
        }

    def _identity_kwargs(self, api: Any, *, user_id: str = "", role_id: str = "") -> dict[str, str]:
        uid, rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        out: dict[str, str] = {}
        if uid:
            out["user_id"] = uid
        if rid:
            out["role_id"] = rid
        return out

    # ---------------------------------------------------- Hook 1: Sync Status
    def companion_v2_status(self) -> dict[str, Any]:
        """STRICTLY synchronous status contract (``companion.provider-status.v1``).

        Never returns raw config, paths, API keys, or user data.
        """
        return {
            "schema": STATUS_SCHEMA,
            "plugin_id": PLUGIN_ID,
            "enabled": bool(self._is_enabled_fn()),
            "runtime_ready": bool(self._is_ready_fn()),
        }

    # -------------------------------------------------- Hook 2: Registration
    def _guard_listener(self, api: Any, fn: Callable[..., Any], capability: str) -> Callable[..., Any]:
        """An old subscription cannot become active again just because a new host is live."""
        generation = self._host_generation

        @functools.wraps(fn)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            if generation != self._host_generation or self._host_api is not api or not self.is_connected:
                return None
            if isinstance(api, ExtensionWindow):
                request = args[0] if args else kwargs.get("request") or kwargs.get("payload")
                if kwargs.get("scope") == "group" and fn in (self._get_cep_context, self._get_cep_visual_brief):
                    return fn(*args, **kwargs)
                grant = api.callback_target(request, capability)
                if not grant:
                    return None
                if fn == self._get_cep_context and self._state_current(grant):
                    return None
            return fn(*args, **kwargs)

        return guarded

    def _guard_bus_signal(self, api: Any, fn: Callable[..., Any]) -> Callable[..., Any]:
        """Generation/connection guard for windowless bus signals such as ``extension.permissions_changed``."""
        generation = self._host_generation

        @functools.wraps(fn)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            if generation != self._host_generation or self._host_api is not api or not self.is_connected:
                return None
            return fn(*args, **kwargs)

        return guarded

    def _state_current(self, grant: Mapping[str, Any], *, renew_in: float = 0.0) -> bool:
        lease = self._state_leases.get(grant["window_id"])
        return bool(
            lease and lease[0] == grant["authorization_version"]
            and lease[1] > time.monotonic() + renew_in
        )

    def refresh_authorized_window(self, *, role_id: str = "") -> None:
        """Renew only an authorized state slot and refresh metadata without replaying events."""
        api = self._available_api()
        if not isinstance(api, ExtensionWindow):
            return
        grant = self._window_target(role_id=role_id)
        if not grant:
            return
        if "external_state.write" in grant["capabilities"] and not self._state_current(grant, renew_in=120):
            self.sync_cep_v2_external_state(role_id=role_id)
        if "role_activities.read" in grant["capabilities"]:
            try:
                rows = api.activities(role_id)
                if api is self._host_api and api.current(grant):
                    self._activity_summaries[grant["window_id"]] = (grant["authorization_version"], rows)
            except Exception as exc:
                diagnostics.logger.debug("Role activities unavailable: %s", type(exc).__name__)

    def _register_cep_v1_hooks(self, caps: PeerCapabilities, plugin_obj: Any) -> bool:
        """Register 100% map-owned extensions via CEP v1 generic microkernel hooks.

        Hooks (all optional & cleanly unregistered on ``unregister()`` / ``terminate()``):
        1. ``register_context_provider`` -> spatial context, visual brief, proactive candidates
        2. ``subscribe_event`` -> 5 neutral topics (device/moment/role/activity/media)
        3. ``register_gateway_extension`` -> map-owned ``/map/*`` & ``/map/ws`` reverse proxy
        4. ``companion_whisper`` -> map-owned scene/streetview/capsule whisper router
        5. ``register_ui_extension_card`` -> cottage extension entry card
        """
        generation = self._host_generation

        def is_active():
            return generation == self._host_generation and self._is_enabled_fn() and self._is_ready_fn()

        registered_any = False

        # Hook 1: ContextProviderRegistry
        reg_ctx = caps.get("register_context_provider")
        if reg_ctx is not None:
            ctx_offered: dict[str, Any] = {
                "display_name": "陪伴地图 · 世界伴侣",
                "get_context": self._guard_listener(caps.owner, self._get_cep_context, "external_state.write"),
                "get_visual_brief": self._guard_listener(caps.owner, self._get_cep_visual_brief, "external_state.write"),
                "poll_proactive": self._guard_listener(caps.owner, self.poll_proactive_candidates, "proactive.signal"),
                "priority": 50,
                "is_active": is_active,
                "timeout_seconds": 3.0,
                "plugin": plugin_obj,
            }
            ctx_kwargs = reg_ctx.filter_kwargs(ctx_offered)
            if not reg_ctx.missing_required(1, ctx_kwargs):
                try:
                    tok = reg_ctx.call(PLUGIN_ID, **ctx_kwargs)
                    self._cep_context_token = str(tok or PLUGIN_ID)
                    registered_any = True
                except Exception as exc:
                    diagnostics.logger.warning("CEP v1 register_context_provider failed: %s", type(exc).__name__)

        # Hook 2: ExtensionEventBus (6 private topics + 1 windowless permission hot-heal topic)
        sub_ev = caps.get("subscribe_event")
        if sub_ev is not None:
            topic_handlers: tuple[tuple[str, Callable[[Any], Any]], ...] = (
                ("device.context_updated", self._on_cep_device_context_updated),
                ("moment.created", self._on_cep_moment_created),
                ("role.state_changed", self._on_cep_role_state_changed),
                ("activity.interaction", self._on_cep_activity_interaction),
                ("media.generated", self._on_cep_media_generated),
                ("room.state_synced", self._on_cep_room_state_synced),
            )
            permissions = {
                "device.context_updated": "device_context.read", "moment.created": "artifacts.read",
                "role.state_changed": "role_context.read", "activity.interaction": "role_activities.read",
                "media.generated": "artifacts.read", "room.state_synced": "room_state.sync",
            }
            for topic, handler in topic_handlers:
                handler = self._guard_listener(caps.owner, handler, permissions[topic])
                sub_kwargs = sub_ev.filter_kwargs({"subscriber_id": PLUGIN_ID, "is_active": is_active})
                if not sub_ev.missing_required(2, sub_kwargs):
                    try:
                        sub_tok = sub_ev.call(topic, handler, **sub_kwargs)
                        self._cep_event_tokens.append((topic, str(sub_tok or f"{PLUGIN_ID}:{topic}")))
                        registered_any = True
                    except Exception as exc:
                        diagnostics.logger.debug("CEP v1 subscribe_event(%s) failed: %s", topic, type(exc).__name__)
            perm_handler = self._guard_bus_signal(caps.owner, self._on_cep_permissions_changed)
            perm_kwargs = sub_ev.filter_kwargs({"subscriber_id": PLUGIN_ID, "is_active": is_active})
            if not sub_ev.missing_required(2, perm_kwargs):
                try:
                    sub_tok = sub_ev.call(EXTENSION_PERMISSIONS_CHANGED_TOPIC, perm_handler, **perm_kwargs)
                    self._cep_event_tokens.append(
                        (EXTENSION_PERMISSIONS_CHANGED_TOPIC, str(sub_tok or f"{PLUGIN_ID}:{EXTENSION_PERMISSIONS_CHANGED_TOPIC}"))
                    )
                    registered_any = True
                except Exception as exc:
                    diagnostics.logger.debug(
                        "CEP v1 subscribe_event(%s) failed: %s",
                        EXTENSION_PERMISSIONS_CHANGED_TOPIC,
                        type(exc).__name__,
                    )

        # Hook 3: GatewayExtensionMount (/map/* & /map/ws reverse proxy owned by map_companion)
        reg_gw = caps.get("register_gateway_extension")
        if reg_gw is not None:
            if self._gateway_mount is None or getattr(self._gateway_mount, "_closed", False):
                self._gateway_mount = MapGatewayMount(
                    plugin=self._plugin,
                    is_enabled_fn=self._is_enabled_fn,
                    is_ready_fn=self._is_ready_fn,
                    prefix=MAP_PROXY_PREFIX,
                )
            gw_offered: dict[str, Any] = {
                "prefix": MAP_PROXY_PREFIX,
                "http_handler": self._gateway_mount.handle_http,
                "ws_handler": self._gateway_mount.handle_ws,
                "status_fn": self._gateway_mount.status,
                "plugin_id": PLUGIN_ID,
                "plugin": self._plugin,
                "capabilities_key": "map",
                "feature_key": "map_proxy",
                "is_active": is_active,
            }
            gw_kwargs = reg_gw.filter_kwargs(gw_offered)
            if not reg_gw.missing_required(1, gw_kwargs):
                try:
                    gw_tok = reg_gw.call("map", **gw_kwargs)
                    self._cep_gateway_token = str(gw_tok or "map")
                    registered_any = True
                except Exception as exc:
                    diagnostics.logger.warning("CEP v1 register_gateway_extension failed: %s", type(exc).__name__)

        # Hook 4: companion_whisper() -> map-owned scene/streetview/capsule whisper router
        whisper = caps.get("companion_whisper")
        if whisper is not None:
            self._whisper_router = MapSceneWhisperRouter(
                whisper_fn=whisper.fn,
                resolve_user_id_fn=lambda: self._resolved_user_id,
                resolve_role_id_fn=lambda: self._resolved_role_id,
                default_sync_to_chat_fn=lambda: bool(self.service.config.get("scene_chat_sync_to_qq", False)),
            )
            reg_cep_sc = getattr(self.service, "register_cep_scene_chat_handler", None)
            if callable(reg_cep_sc):
                reg_cep_sc(self._whisper_router)
            else:
                reg_sc = getattr(self.service, "register_scene_chat_handler", None)
                if callable(reg_sc):
                    reg_sc(self._whisper_router)
            registered_any = True

        # Hook 5: UIExtensionCard -> cottage dynamic extension card + Contract B 3D Voxel Globe furniture
        reg_card = caps.get("register_ui_extension_card")
        if reg_card is not None:
            card_spec: dict[str, Any] = {
                "id": "map_companion",
                "plugin_id": PLUGIN_ID,
                "title": "陪伴地图",
                "subtitle": "实时世界地图 · 室内空间 · 此刻场景",
                "route": f"/#/plugin-page/{PLUGIN_ID}/{quote('陪伴地图', safe='')}",
                "icon": "globe",
                "supports_theme_sync": True,
                "priority": 70,
                "order": 30,
                "is_active": is_active,
                "furniture": {
                    "kind": "world_globe",
                    "model": "globe",
                    "label": "陪伴地图 · 世界地球仪",
                    "accent": "#4e8da8",
                    "station_seed": "world_globe",
                    "action_label": "前往漫游",
                    "supports_theme_sync": True,
                },
                "get_telemetry": self._guard_listener(caps.owner, self._get_cep_globe_telemetry, "external_state.write"),
            }
            try:
                if reg_card.can_call(card_spec):
                    card_tok = reg_card.call(card_spec)
                    self._cep_ui_card_token = str(card_tok or "map_companion")
                    registered_any = True
                else:
                    card_kwargs = reg_card.filter_kwargs(card_spec)
                    if not reg_card.missing_required(0, card_kwargs):
                        card_tok = reg_card.call(**card_kwargs)
                        self._cep_ui_card_token = str(card_tok or "map_companion")
                        registered_any = True
            except Exception as exc:
                diagnostics.logger.debug("CEP v1 register_ui_extension_card failed: %s", type(exc).__name__)

        # Hook 6 (CEP v2): companion.external-state.v1 & companion.external-proactive.v1
        if caps.get("put_external_state") is not None:
            self._cep_v2_state_active = True
            registered_any = True
        if caps.get("submit_proactive_signal") is not None:
            self._cep_v2_proactive_active = True
            registered_any = True

        if registered_any:
            self._cep_mode = True
        return registered_any

    # ------------------------------------------------ CEP v1 Event Handlers
    def _on_cep_device_context_updated(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """CEP v1 ``device.context_updated`` subscriber consuming fused travel ETA & wifi_anchor."""
        if not self._is_enabled_fn():
            return {"accepted": False, "reason": "map_companion_disabled"}
        if payload is None:
            return self.on_user_device_context(None)
        if not isinstance(payload, Mapping):
            return {"accepted": False, "reason": "invalid_payload"}
        normalized = dict(payload)
        if "available" not in normalized:
            has_signal = any(
                isinstance(normalized.get(k), Mapping) and bool(normalized.get(k))
                for k in ("location", "travel", "activity", "health", "device", "wifi_anchor")
            )
            if has_signal and not normalized.get("reason"):
                normalized["available"] = True
        return self.on_user_device_context(normalized)

    def _on_cep_moment_created(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """CEP v1 ``moment.created`` subscriber: in-process auto-pin without loopback HTTP."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"pinned": False, "pin_id": "", "pinned_to_map": False, "map_pin_id": "", "reason": "disabled_or_empty"}
        inner = payload.get("payload") if isinstance(payload.get("payload"), Mapping) else {}
        merged: dict[str, Any] = {
            **dict(inner),
            **{k: v for k, v in payload.items() if k != "payload" and v is not None},
        }
        inner_extras = inner.get("extras") if isinstance(inner.get("extras"), Mapping) else {}
        top_extras = payload.get("extras") if isinstance(payload.get("extras"), Mapping) else {}
        extras = {**dict(inner_extras), **dict(top_extras)}

        pin_requested = merged.get("pin_to_map")
        if pin_requested is None and "pin_to_map" in extras:
            pin_requested = extras.get("pin_to_map")
        if isinstance(self._host_api, ExtensionWindow):
            pin_requested = payload.get("pin_to_map")
            if any(inner.get(key) and inner[key] != payload.get(key)
                   for key in ("window_id", "account_id", "role_id", "user_id")):
                return {"pinned": False, "pinned_to_map": False, "reason": "identity_conflict"}
        elif pin_requested is None:
            pin_requested = bool(self.service.config.get("auto_pin_mobile_moments", False))
        if pin_requested is not True:
            return {"pinned": False, "pin_id": "", "pinned_to_map": False, "map_pin_id": "", "skipped": True}

        loc = merged.get("location") if isinstance(merged.get("location"), Mapping) else {}
        lat = merged.get("lat") if merged.get("lat") is not None else loc.get("latitude", loc.get("lat"))
        lng = merged.get("lng") if merged.get("lng") is not None else loc.get("longitude", loc.get("lng"))
        event: dict[str, Any] = {
            "scope_kind": str(merged.get("scope_kind") or merged.get("scope") or "private").strip().lower(),
            "role_id": str(merged.get("role_id") or "").strip(),
            "user_id": str(merged.get("user_id") or "").strip(),
            "place_id": str(merged.get("place_id") or extras.get("place_id") or "").strip(),
            "caption": str(merged.get("caption") or "").strip(),
            "artifact_id": str(merged.get("moment_id") or merged.get("artifact_id") or "").strip(),
            "taken_at": str(merged.get("taken_at") or "").strip(),
            "thumb_ref": str(merged.get("thumb_ref") or merged.get("photo_url") or "").strip(),
            "window_id": merged.get("window_id"), "account_id": merged.get("account_id"),
            "world_id": merged.get("world_id") or extras.get("world_id"),
        }
        if lat is not None and lng is not None:
            event["lat"] = lat
            event["lng"] = lng
        for media_key in (
            "image_bytes",
            "bytes",
            "media_base64",
            "image_base64",
            "base64",
            "data_url",
        ):
            if merged.get(media_key) not in (None, ""):
                event[media_key] = merged[media_key]
        res = self.on_photo_generated(event, _confirmed_moment=True)
        out = dict(res) if isinstance(res, Mapping) else {"pinned": False}
        pinned = bool(out.get("pinned", False))
        pin_id = str(out.get("pin_id") or "")
        out["pinned"] = pinned
        out["pin_id"] = pin_id
        out["pinned_to_map"] = pinned
        out["map_pin_id"] = pin_id
        return out

    def _dispatch_cep_result(self, result: Any) -> Any:
        """Prevent silent coroutine drops when sync CEP ``emit_nowait`` runs off the main event loop."""
        if not inspect.isawaitable(result):
            return result
        try:
            asyncio.get_running_loop()
            return result
        except RuntimeError:
            pass
        main_loop = getattr(self.service, "_main_event_loop", None)
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(result, main_loop)
                return {"accepted": True, "dispatched": "main_loop"}
            except Exception as exc:
                diagnostics.logger.debug("CEP coroutine dispatch onto main_loop skipped: %s", type(exc).__name__)
        return result

    def _needs_calendar_worker(self) -> bool:
        enabled = getattr(self.service, "uses_title_semantics", None)
        if not callable(enabled) or not enabled():
            return False
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        return True

    def _on_cep_role_state_changed(self, payload: Mapping[str, Any] | None = None) -> Any:
        """CEP v1 ``role.state_changed`` subscriber (sleep, room_hint, room_sync, schedule, role_state, mood)."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"accepted": False}
        if self._needs_calendar_worker() and not (
            payload.get("kind") in ("sleep", "room_hint", "room_sync", "mood")
            or payload.get("schema") == ROOM_SYNC_SCHEMA
        ):
            return asyncio.to_thread(self._on_cep_role_state_changed, dict(payload))
        self.invalidate_snapshot_cache()
        raw_rid = str(payload.get("role_id") or "").strip()
        map_rid = ""
        if raw_rid:
            _, map_rid = self.bind_role_id_mapping(raw_rid)
        kind = str(payload.get("kind") or payload.get("state_kind") or "").strip().lower()
        action = str(payload.get("action") or "").strip().lower()
        if (
            kind in ("mood", "role_state", "state")
            or action in ("state.write", "state.maintain")
            or "mood" in payload
            or (isinstance(payload.get("state"), Mapping) and bool(payload.get("state")))
            or (isinstance(payload.get("role_state"), Mapping) and bool(payload.get("role_state")))
        ):
            self.invalidate_mood_cache()
        if kind == "sleep" or "asleep" in payload or "is_sleeping" in payload:
            return self.on_sleep_state_changed(payload)
        if kind == "room_sync" or str(payload.get("schema") or "").strip() == ROOM_SYNC_SCHEMA:
            return self._dispatch_cep_result(self.on_room_sync(payload))
        if kind == "room_hint" or isinstance(payload.get("room_hint"), Mapping):
            return self.on_room_hint(payload)
        if kind == "schedule" or isinstance(payload.get("schedule"), Mapping):
            nested_sched = payload.get("schedule") if isinstance(payload.get("schedule"), Mapping) else {}
            sched_ev: dict[str, Any] = {
                **dict(nested_sched),
                **{k: v for k, v in payload.items() if k != "schedule" and v is not None},
            }
            if raw_rid and not sched_ev.get("role_id"):
                sched_ev["role_id"] = raw_rid
            snap: dict[str, Any] | None = None
            if "items" not in sched_ev:
                snap = self.get_companion_snapshot(role_id=raw_rid or map_rid)
                sched_ev = {**snap, "items": snap.get("today_calendar_items")}
            commit_res = (
                self._commit_calendar(sched_ev, role_id=map_rid or self.resolve_map_role_id(raw_rid), from_snapshot=True)
                if snap is not None else self.on_schedule_committed(sched_ev)
            )
            if not commit_res.get("accepted") or not sched_ev.get("items") or commit_res.get("skipped"):
                return commit_res
            try:
                reconcile_snap = dict(snap) if isinstance(snap, Mapping) else self.get_companion_snapshot(role_id=raw_rid or map_rid)
                if isinstance(payload.get("active_calendar_item"), Mapping) and payload["active_calendar_item"]:
                    reconcile_snap["active_calendar_item"] = _json_safe_mapping(payload["active_calendar_item"])
                reconciler = getattr(self.service, "reconcile_authoritative_host_presence", None)
                if callable(reconciler) and isinstance(reconcile_snap, Mapping):
                    reconciler(role_id=map_rid or None, snapshot=reconcile_snap)
            except Exception as exc:
                diagnostics.logger.debug("Post-schedule authoritative presence reconcile skipped: %s", type(exc).__name__)
            return {"accepted": True, **commit_res}
        is_role_state_ev = (
            kind in ("role_state", "state", "location", "busy")
            or action in ("state.write", "state.maintain", "maintain", "cycle.align", "role.state.maintain")
            or isinstance(payload.get("role_state"), Mapping)
            or bool(str(payload.get("location") or "").strip())
            or bool(str(payload.get("busy") or "").strip())
            or bool(str(payload.get("room_category") or "").strip())
            or bool(str(payload.get("outing_kind") or "").strip())
        )
        if is_role_state_ev:
            try:
                snap = self.get_companion_snapshot(role_id=raw_rid or map_rid)
                merged = dict(snap) if isinstance(snap, Mapping) else {}
                # Overlay fresher fields carried directly in the CEP v1 event payload
                ev_rs = payload.get("role_state") if isinstance(payload.get("role_state"), Mapping) else {}
                ev_loc = str(ev_rs.get("location") or payload.get("location") or "").strip()
                ev_busy = str(ev_rs.get("busy") or payload.get("busy") or "").strip()
                ev_mood_sum = str(ev_rs.get("mood_summary") or payload.get("mood_summary") or "").strip()
                ev_room_cat = str(ev_rs.get("room_category") or payload.get("room_category") or "").strip().lower()
                ev_outing_kind = str(ev_rs.get("outing_kind") or payload.get("outing_kind") or "").strip().lower()
                if ev_loc or ev_busy or ev_mood_sum or ev_room_cat or ev_outing_kind or ev_rs:
                    rs_doc = dict(merged.get("role_state") or {}) if isinstance(merged.get("role_state"), Mapping) else {}
                    rs_doc.update(_json_safe_mapping(ev_rs))
                    if ev_loc:
                        rs_doc["location"] = ev_loc[:120]
                        merged["role_state_location"] = ev_loc[:120]
                    if ev_busy:
                        rs_doc["busy"] = ev_busy[:240]
                        merged["role_state_busy"] = ev_busy[:240]
                    if ev_mood_sum:
                        rs_doc["mood_summary"] = ev_mood_sum[:240]
                    if ev_room_cat:
                        rs_doc["room_category"] = ev_room_cat[:32]
                        merged["room_category"] = ev_room_cat[:32]
                    if ev_outing_kind:
                        rs_doc["outing_kind"] = ev_outing_kind[:32]
                        merged["outing_kind"] = ev_outing_kind[:32]
                    if payload.get("revision") is not None:
                        rs_doc["revision"] = payload["revision"]
                    merged["role_state"] = rs_doc
                if isinstance(payload.get("active_calendar_item"), Mapping) and payload["active_calendar_item"]:
                    merged["active_calendar_item"] = _json_safe_mapping(payload["active_calendar_item"])
                if isinstance(payload.get("mood"), Mapping) and payload["mood"]:
                    merged["mood"] = _json_safe_mapping(payload["mood"])
                reconciler = getattr(self.service, "reconcile_authoritative_host_presence", None)
                if callable(reconciler):
                    reconciler(role_id=map_rid or None, snapshot=merged)
            except Exception as exc:
                diagnostics.logger.debug("CEP v1 role_state reconcile skipped: %s", type(exc).__name__)
            return {"accepted": True}
        if kind == "mood":
            return {"accepted": True}
        return {"accepted": True}

    def _on_cep_activity_interaction(self, payload: Mapping[str, Any] | None = None) -> Any:
        """CEP v1 ``activity.interaction`` subscriber for neutral companion activities."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return None
        if not payload.get("window_id") and not (payload.get("role_id") and payload.get("user_id")):
            return {"accepted": False, "reason": "missing_attribution"}
        self.invalidate_snapshot_cache()
        return self._dispatch_cep_result(self.on_spatial_interaction(payload))

    def _on_cep_media_generated(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """CEP v1 ``media.generated`` subscriber for generated scene/companion images."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return None
        media_kind = str(payload.get("kind") or payload.get("media_kind") or "image").strip().lower()
        if media_kind not in ("", "image", "photo", "illustration", "scene_art"):
            return {"pinned": False, "skipped": True}
        return self.on_photo_generated(payload)

    def _on_cep_room_state_synced(self, payload: Mapping[str, Any] | None = None) -> Any:
        """CEP v1/v2 ``room.state_synced`` subscriber forwarding cottage room sync updates."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"synced": False, "reason": "disabled_or_empty"}
        self.invalidate_snapshot_cache()
        return self._dispatch_cep_result(self.on_room_sync(payload))

    def _on_cep_permissions_changed(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """CEP v2 ``extension.permissions_changed`` subscriber triggering <1s hot-heal."""
        if not self._is_enabled_fn():
            return {"accepted": False, "reason": "disabled"}
        if isinstance(payload, Mapping):
            ext_id = str(payload.get("extension_id") or "").strip()
            if ext_id and ext_id != PLUGIN_ID:
                return {"accepted": False, "reason": "other_extension"}
        coro = self.reconcile_permissions_change_async(force=True, reason="permissions_changed")
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(coro, name="map_companion_perm_hot_heal")
            tracker = getattr(self.service, "_track_bg_task", None)
            if callable(tracker):
                tracker(task)
            return {"accepted": True, "scheduled": True}
        except RuntimeError:
            pass
        main_loop = getattr(self.service, "_main_event_loop", None)
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(coro, main_loop)
                return {"accepted": True, "scheduled": True, "dispatched": "main_loop"}
            except Exception as exc:
                coro.close()
                diagnostics.logger.debug("Permissions hot-heal dispatch skipped: %s", type(exc).__name__)
                return {"accepted": False, "reason": "dispatch_failed"}
        coro.close()
        # Pure synchronous fallback (no active event loop)
        self.clear_caches()
        self._last_reconcile_mono = 0.0
        self.refresh_authorized_window()
        self.reconcile_from_host_snapshot(force=True)
        return {"accepted": True, "scheduled": False, "synced_sync": True}

    def _probe_permission_state_sync(self) -> tuple[bool, str, frozenset[str]]:
        api = self._available_api()
        if not isinstance(api, ExtensionWindow):
            return bool(self.is_connected), "", DEFAULT_SYNC_CAPABILITIES if self.is_connected else frozenset()
        grant = self._window_target()
        if not grant:
            return False, "", frozenset()
        return (
            True,
            str(grant.get("authorization_version") or ""),
            frozenset(grant.get("capabilities") or ()),
        )

    async def reconcile_permissions_change_async(
        self,
        *,
        force: bool = False,
        reason: str = "permissions_changed",
    ) -> dict[str, Any]:
        """Hot-heal avatar, schedule, weather, device context & UI state after CEP v2 permission changes."""
        if not self._is_enabled_fn() or not self.is_connected:
            return {"ok": False, "reason": "disconnected", "changed": False}
        if self._perm_heal_in_progress:
            self._perm_heal_rerun = True
            return {"ok": True, "coalesced": True, "reason": reason}

        self._perm_heal_in_progress = True
        last_result: dict[str, Any] = {"ok": True, "changed": False, "reason": reason}
        try:
            while True:
                self._perm_heal_rerun = False
                last_result = await self._run_permissions_heal_pass(force=force, reason=reason)
                force = False
                if not self._perm_heal_rerun:
                    break
        finally:
            self._perm_heal_in_progress = False
        return last_result

    async def _run_permissions_heal_pass(self, *, force: bool, reason: str) -> dict[str, Any]:
        bound, cur_ver, cur_caps = await asyncio.to_thread(self._probe_permission_state_sync)
        with self._connection_lock:
            prev_ver = self._last_permission_version
            prev_caps = self._last_granted_capabilities
            avatar_synced_ver = self._avatar_synced_grant_version
            newly_granted = cur_caps - prev_caps
            revoked_caps = prev_caps - cur_caps
            version_changed = cur_ver != prev_ver
            avatar_mode = str(self.service.config.get("character_avatar_mode") or "auto_sync").strip().lower()
            avatar_needs_heal = bool(
                bound
                and "role_identity.read" in cur_caps
                and avatar_mode != "custom"
                and (
                    force
                    or "role_identity.read" in newly_granted
                    or version_changed
                    or (cur_ver and avatar_synced_ver != cur_ver)
                    or (not cur_ver and not avatar_synced_ver)
                )
            )
            context_needs_heal = bool(
                bound
                and "role_context.read" in cur_caps
                and (force or "role_context.read" in newly_granted or version_changed)
            )
            device_needs_heal = bool(
                bound
                and "device_context.read" in cur_caps
                and (force or "device_context.read" in newly_granted or version_changed)
            )
            changed = bool(force or version_changed or newly_granted or revoked_caps or avatar_needs_heal)
            self._last_permission_version = cur_ver
            self._last_granted_capabilities = cur_caps
            if "role_identity.read" in revoked_caps or not bound:
                self._avatar_synced_grant_version = ""

        if not changed:
            return {"ok": True, "changed": False, "reason": "unchanged"}

        self.clear_caches()
        self._last_reconcile_mono = 0.0
        await asyncio.to_thread(self.refresh_authorized_window)

        avatar_synced = False
        if avatar_needs_heal:
            sync_fn = self._resolve_avatar_sync_fn()
            if callable(sync_fn):
                try:
                    raw_res = sync_fn()
                    avatar_res = await raw_res if inspect.isawaitable(raw_res) else raw_res
                    avatar_synced = bool(isinstance(avatar_res, Mapping) and avatar_res.get("synced"))
                    if avatar_synced:
                        with self._connection_lock:
                            self._avatar_synced_grant_version = cur_ver or "synced"
                except Exception as exc:
                    diagnostics.logger.debug("Permission hot-heal avatar sync skipped: %s", type(exc).__name__)
        elif "role_identity.read" in revoked_caps:
            rid = self.service._primary_role_id()
            self.service.publish_sse_event(
                "avatar_updated",
                {
                    "target": "character",
                    "role_id": rid,
                    "mode": str(self.service.config.get("character_avatar_mode") or "auto_sync"),
                    "etag": "",
                    "has_image": False,
                    "sync_required": True,
                },
            )

        reconciled = False
        reconcile_res: dict[str, Any] = {}
        if context_needs_heal:
            try:
                reconcile_res = await asyncio.to_thread(self.reconcile_from_host_snapshot, force=True)
                reconciled = bool(reconcile_res.get("reconciled"))
            except Exception as exc:
                diagnostics.logger.debug("Permission hot-heal snapshot reconcile skipped: %s", type(exc).__name__)

        if device_needs_heal:
            def _pull_device() -> None:
                caps = self._peer()
                getter = caps.first(("get_device_context", "get_world_map_user_device_context")) if caps else None
                if getter is not None and getter.can_call():
                    try:
                        ctx = getter.call()
                        if isinstance(ctx, Mapping) and ctx.get("available"):
                            self.on_user_device_context(ctx)
                    except Exception:
                        pass

            await asyncio.to_thread(_pull_device)

        # Broadcast fresh scene_update + itinerary_updated so UI reflects permissions/weather/schedule in <1s
        try:
            def _load_broadcast_payload() -> tuple[dict[str, Any], dict[str, Any]]:
                rid, world, presence, place = self.service.resolve_active_context()
                comp_snap = self.get_companion_snapshot(role_id=rid) if "role_context.read" in cur_caps else {}
                snap = self.service._build_snapshot_sync(
                    world=world,
                    presence=presence,
                    place=place,
                    scope_kind="private",
                    companion_snapshot=comp_snap,
                )
                itin = self.service.get_itinerary(role_id=rid, world_id=world.world_id)
                return (
                    {
                        "role_id": rid,
                        "world_id": world.world_id,
                        "presence": presence.to_dict(),
                        "scene_snapshot": snap.to_dict(),
                        "sync_required": True,
                        "reason": reason,
                    },
                    itin,
                )

            scene_payload, itin_payload = await asyncio.to_thread(_load_broadcast_payload)
            self.service._schedule_broadcast("scene_update", scene_payload)
            if context_needs_heal or "role_context.read" in revoked_caps:
                self.service.publish_sse_event("itinerary_updated", itin_payload)
        except Exception as exc:
            diagnostics.logger.debug("Permission hot-heal broadcast skipped: %s", type(exc).__name__)

        return {
            "ok": True,
            "changed": True,
            "reason": reason,
            "bound": bound,
            "granted": sorted(cur_caps),
            "newly_granted": sorted(newly_granted),
            "revoked": sorted(revoked_caps),
            "avatar_synced": avatar_synced,
            "reconciled": reconciled,
            "schedule_committed": int(reconcile_res.get("schedule_committed") or 0),
        }

    async def watchdog_sync_permissions_async(self) -> dict[str, Any]:
        """30-second watchdog fallback ensuring missed bus events still hot-heal avatar & schedule."""
        return await self.reconcile_permissions_change_async(force=False, reason="watchdog")

    def sync_cep_v2_external_state(
        self,
        *,
        scope: str = "private",
        user_id: str = "",
        role_id: str = "",
        ttl_seconds: int = 900,
        host_api: Any | None = None,
        expected_scene: tuple[str, str, str, str, str] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Push declarative map/room location into CEP v2 ``companion.external-state.v1``."""
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"ok": False, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        caps = self._peer(api)
        put_fn = caps.get("put_external_state") if caps is not None else None
        if put_fn is None:
            return {"ok": False, "reason": "cep_v2_external_state_absent"}

        eff_scope = "private" if scope == "private" else "group"
        grant = None
        token = self._cep_v2_state_token or None
        if isinstance(api, ExtensionWindow):
            grant = api.target(role_id=role_id, user_id=user_id)
            if not grant["ok"]:
                return grant
            if eff_scope != "private" or "external_state.write" not in grant["capabilities"]:
                return {"ok": False, "reason": "capability_denied"}
            prior = self._state_leases.get(grant["window_id"])
            token = prior[2] if prior and prior[0] == grant["authorization_version"] else None
            eff_uid, eff_rid = grant["user_id"], grant["role_id"]
        else:
            eff_uid, eff_rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        state = self._compute_location_state({"role_id": role_id} if role_id else None, scope=eff_scope, prompt_max_tokens=95)
        snap = state["snap"]
        place = state["place"]
        world = state["world"]
        if expected_scene and expected_scene != (
            world.role_id, world.world_id, place.place_id, snap.room_id or "", self.service.private_owner(world.role_id),
        ):
            return {"ok": False, "reason": "scene_changed"}
        active_room = None
        if not state["is_group"] and snap.room_id and snap.status not in ("commuting", "in_transit"):
            try:
                sp = self.service._resolve_indoor_for_place(world.world_id, place)
                active_room = sp.find_room(snap.room_id) if sp is not None else None
            except Exception:
                active_room = None

        payload: dict[str, Any] = {
            "schema": EXTERNAL_STATE_SCHEMA,
            "source_plugin": PLUGIN_ID,
            "summary": _truncate_chars(str(state.get("summary") or snap.place_name or ""), 160),
            "facts": dict(state.get("prompt_ctx") or {}),
            "room_category": "" if state["is_group"] else self._resolve_cep_space_category(snap, active_room, place),
            "busy_hint": "soft" if snap.status in ("commuting", "in_transit") else "none",
            "usage_hints": ["chat_ambient", "daily_selfie"],
            "exclude_actions": ["image.edit", "cosplay"],
            "revision": self.service.current_state_revision(),
            "updated_at": utc_now_iso(),
        }
        if note and not state["is_group"]:
            payload["facts"]["scene_note"] = note.strip()[:160]
        offered_kwargs: dict[str, Any] = {
            "user_id": eff_uid,
            "role_id": eff_rid,
            "scope": eff_scope,
            "ttl_seconds": max(60, min(3600, int(ttl_seconds or 900))),
            "priority": 50,
            "token": token,
            **({"authorization_version": grant["authorization_version"]} if grant else {}),
        }
        call_kwargs = put_fn.filter_kwargs(offered_kwargs)
        if put_fn.missing_required(3, call_kwargs):
            return {"ok": False, "reason": "api_signature_incompatible"}
        try:
            res = put_fn.call("map", "location", payload, **call_kwargs)
            if inspect.isawaitable(res):
                try:
                    task = asyncio.get_running_loop().create_task(res)
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    return {"ok": False, "scheduled": True, "reason": "pending"}
                except RuntimeError:
                    discard_awaitable(res)
                    return {"ok": False, "reason": "async_requires_loop"}
            if isinstance(res, Mapping):
                tok = str(res.get("token") or "")
                if grant:
                    if not _peer_result_ok(res):
                        return {"ok": False, "reason": res.get("reason") or res.get("error") or "rejected"}
                    if api is not self._host_api or not api.current(grant):
                        return {"ok": False, "reason": "authorization_changed"}
                    self._state_leases[grant["window_id"]] = (
                        grant["authorization_version"], time.monotonic() + offered_kwargs["ttl_seconds"], tok,
                    )
                    return {"ok": True, "ttl_seconds": offered_kwargs["ttl_seconds"]}
                if tok:
                    self._cep_v2_state_token = tok
                return {"ok": _peer_result_ok(res), "result": dict(res), "payload": payload}
            if isinstance(res, str) and res.strip():
                self._cep_v2_state_token = res.strip()
                return {"ok": True, "token": self._cep_v2_state_token, "payload": payload}
            return {"ok": res is True, "payload": payload}
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 put_external_state failed: %s", type(exc).__name__)
            return {"ok": False, "reason": "host_unavailable"}

    def record_cep_v2_afterglow(
        self,
        *,
        event_id: str,
        kind: str,
        summary: str,
        mood_cue: str = "",
        ttl_seconds: int = 7200,
        metadata: Mapping[str, Any] | None = None,
        user_id: str = "",
        role_id: str = "",
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Push an idempotent map experience afterglow via CEP v2 ``record_external_afterglow``."""
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"ok": False, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        caps = self._peer(api)
        rec_fn = caps.get("record_external_afterglow") if caps is not None else None
        if rec_fn is None:
            return {"ok": False, "reason": "cep_v2_afterglow_absent"}
        eff_uid, eff_rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        offered = {
            "user_id": eff_uid,
            "role_id": eff_rid,
            "source_plugin": PLUGIN_ID,
            "kind": str(kind or "map_moment").strip()[:48],
            "summary": _truncate_chars(summary, 300),
            "mood_cue": _truncate_chars(mood_cue, 80),
            "ttl_seconds": max(60, min(86400, int(ttl_seconds or 7200))),
            "metadata": dict(metadata or {}),
        }
        call_kwargs = rec_fn.filter_kwargs(offered)
        if rec_fn.missing_required(1, call_kwargs):
            return {"ok": False, "reason": "api_signature_incompatible"}
        try:
            res = rec_fn.call(str(event_id or uuid4().hex), **call_kwargs)
            if inspect.isawaitable(res):
                try:
                    task = asyncio.get_running_loop().create_task(res)
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    return {"ok": True, "scheduled": True}
                except RuntimeError:
                    discard_awaitable(res)
                    return {"ok": False, "reason": "async_requires_loop"}
            return {"ok": _peer_result_ok(res), "result": dict(res) if isinstance(res, Mapping) else res}
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 record_external_afterglow failed: %s", type(exc).__name__)
            return {"ok": False, "reason": str(exc)}

    def try_register(self, host_api: Any | None = None) -> bool:
        with self._connection_lock:
            return self._register_active_host(host_api)

    def _register_active_host(self, host_api: Any | None = None) -> bool:
        """Register with ``private_companion`` via CEP v1 pure opt-in hooks (with legacy fallback)."""
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return False
        if self._reader and self._reader.active() and (host_api is None or host_api is self._host_api):
            return self._reader.connected
        if host_api is not None:
            if self.is_connected and (
                self._host_api is host_api or isinstance(self._host_api, ExtensionWindow) and self._host_api.matches(host_api)
            ):
                return True
            if self._host_api is not None:
                self.unregister(_close_mount=True)
        else:
            if self.is_connected:
                return True
            if self._host_api is not None:
                self.unregister(_close_mount=True)

        api = host_api or self._discover_host()
        if api is None or not self._is_host_api_alive(api):
            return False
        plugin_obj = self._plugin or self
        if callable(getattr(api, "get_extension_target", None)):
            raw_api = api
            generation = self._host_generation

            def active() -> bool:
                return bool(
                    generation == self._host_generation and self._is_enabled_fn() and self._is_ready_fn()
                    and self.service.config.get("enable_companion_bridge", True)
                    and self._is_host_api_alive(raw_api)
                    and (host_api is not None or self._discover_host() is raw_api)
                )

            api = ExtensionWindow(
                raw_api, plugin=plugin_obj, primary_role=self.service._primary_role_id(), active=active,
            )
            if not api.registered:
                return False
        caps = self._peer(api)
        if caps is None:
            return False

        has_cep_v1 = any(
            caps.get(m) is not None
            for m in (
                "register_context_provider",
                "subscribe_event",
                "register_gateway_extension",
                "companion_whisper",
                "register_ui_extension_card",
                "put_external_state",
                "submit_proactive_signal",
            )
        )
        cep_ok = self._register_cep_v1_hooks(caps, plugin_obj) if has_cep_v1 else False

        legacy_ok = False
        # Only register legacy WorldProvider when host does not expose CEP v1 ContextProviderRegistry
        # or CEP v2 external-state slot (prevents duplicate context injection while keeping legacy parity).
        if not self._cep_context_token and not self._cep_v2_state_active:
            register = caps.get("register_world_provider")
            if register is not None:
                offered: dict[str, Any] = {
                    "plugin": plugin_obj,
                    "get_live_location": self.get_live_location,
                    "get_planning_places": self.get_planning_places,
                    "on_schedule_committed": self.on_schedule_committed,
                    "get_scene_visual_brief": self.get_scene_visual_brief,
                    "on_photo_generated": self.on_photo_generated,
                    "poll_proactive_candidates": self.poll_proactive_candidates,
                    "on_presence_interaction": self.on_presence_interaction,
                    "on_user_device_context": self.on_user_device_context,
                    "on_room_hint": self.on_room_hint,
                    "on_sleep_state_changed": self.on_sleep_state_changed,
                    "on_room_sync": self.on_room_sync,
                    "display_name": "陪伴地图 · 世界伴侣",
                    "priority": 50,
                    "is_active": lambda: bool(self._is_enabled_fn() and self._is_ready_fn()),
                    "timeout_seconds": 3.0,
                }
                accepted_kwargs = register.filter_kwargs(offered)
                missing = register.missing_required(1, accepted_kwargs)
                if not missing:
                    try:
                        reg_id = register.call(PLUGIN_ID, **accepted_kwargs)
                        self._registration_id = str(reg_id)
                        self._accepted_callbacks = frozenset(k for k in _OPTIONAL_PROVIDER_CALLBACKS if k in accepted_kwargs)
                        legacy_ok = True
                    except Exception as exc:
                        diagnostics.logger.warning("Failed to register WorldProvider with private_companion: %s", type(exc).__name__)
                else:
                    diagnostics.logger.debug("register_world_provider requires unsupported params %s", sorted(missing))

        # Tier-0 upstream vanilla private_companion readonly-snapshot fallback bridge:
        # Connects out-of-the-box for ordinary AstrBot Marketplace users running vanilla private_companion
        # without CEP hooks or legacy WorldProvider, while keeping standalone context injection active.
        tier0_ok = False
        if not cep_ok and not legacy_ok:
            has_tier0 = caps.first((
                "get_companion_snapshot",
                "get_role_context_snapshot",
                "get_role_profile",
                "get_active_role_profile",
                "get_companion_mood",
                "get_live_mood",
            )) is not None
            if has_tier0:
                self._tier0_readonly_mode = True
                tier0_ok = True

        if isinstance(api, ExtensionWindow):
            self._cep_mode = True
            cep_ok = True
        if not cep_ok and not legacy_ok and not tier0_ok:
            diagnostics.logger.debug("private_companion detected without CEP/WorldProvider/readonly snapshot; running standalone")
            return False

        self._host_api = api
        if isinstance(api, ExtensionWindow):
            self.service.attach_hooks(memory_target_fn=self._window_target)
        self._explicit_host_api = host_api is not None
        self.clear_caches()
        if tier0_ok:
            generation = self._host_generation
            self._reader = RoleReader(
                api, primary=self.service._primary_role_id(),
                active=lambda: self._host_generation == generation and self._available_api() is api,
            )
            self._reader.read("", "", "")
            return self._reader.connected
        if legacy_ok:
            self._bind_secondary_listeners(caps, plugin_obj)

        try:
            # Bind optional server-side AMap proxy (NEVER reads or stores raw secrets!), presence & photo autonomy hooks.
            amap_req = caps.get("world_map_amap_request")
            amap_avail = caps.get("world_map_amap_proxy_available")
            hook_kwargs: dict[str, Any] = {
                "presence_notify_fn": self.notify_host_presence_interaction,
                "autonomous_photo_moment_fn": self.submit_autonomous_photo_moment,
            }
            if amap_req is not None:
                hook_kwargs["amap_proxy"] = amap_req.fn
                if amap_avail is not None:
                    hook_kwargs["amap_proxy_available_fn"] = amap_avail.fn
                else:
                    hook_kwargs["amap_proxy_available_fn"] = lambda _api=api: bool(
                        self._host_declared_capabilities(_api).get("amap_proxy", True)
                    )
            attach = probe_callable(self.service, "attach_hooks")
            if attach is not None:
                # Stage II outbound cottage room-sync hook (only when the service declares it).
                attach.call(**hook_kwargs, room_sync_fn=self.push_room_sync)
        except Exception as exc:
            diagnostics.logger.debug("Companion service hook binding skipped: %s", type(exc).__name__)

        # Pull initial live phone device context if phone already reported before map booted.
        initial_getter = caps.first(("get_device_context", "get_world_map_user_device_context"))
        if initial_getter is not None and initial_getter.can_call():
            try:
                initial_ctx = initial_getter.call()
                if isinstance(initial_ctx, Mapping) and initial_ctx.get("available"):
                    self.on_user_device_context(initial_ctx)
            except Exception as exc:
                diagnostics.logger.debug("Initial user device context pull skipped: %s", type(exc).__name__)

        # Dynamically pull connected character's real name & profile (zero hardcoded lore!).
        try:
            self.sync_role_profile_from_host()
        except Exception as exc:
            diagnostics.logger.debug("Initial companion role profile sync skipped: %s", type(exc).__name__)

        # On CEP v1/v2 or Tier-0 connections, immediately pull authoritative snapshot & reconcile
        # schedule + current indoor room/activity so restarts never miss events!
        if self._cep_mode or self._tier0_readonly_mode:
            try:
                self.reconcile_from_host_snapshot(force=True)
            except Exception as exc:
                diagnostics.logger.debug("Initial host snapshot reconciliation skipped: %s", type(exc).__name__)
        if isinstance(api, ExtensionWindow):
            self.refresh_authorized_window()
            _bound, _ver, _caps = self._probe_permission_state_sync()
            self._last_permission_version = _ver
            self._last_granted_capabilities = _caps
            self._avatar_synced_grant_version = ""
        elif self._cep_v2_state_active:
            try:
                self.sync_cep_v2_external_state(scope="private")
            except Exception as exc:
                diagnostics.logger.debug("Initial CEP v2 external state push skipped: %s", type(exc).__name__)

        diagnostics.logger.info(
            "Connected to private_companion (tier=%s, cep_v1=%s, cep_v2=%s, tier0=%s, legacy_reg=%s, events=%d, gateway_mount=%s, ui_card=%s)",
            self.bridge_tier,
            self._cep_mode,
            self.cep_v2_active,
            self._tier0_readonly_mode,
            bool(self._registration_id),
            len(self._cep_event_tokens),
            bool(self._cep_gateway_token),
            bool(self._cep_ui_card_token),
        )
        return True

    def _bind_secondary_listeners(self, caps: PeerCapabilities, plugin_obj: Any) -> None:
        """Use dedicated host listener registries for callbacks ``register_world_provider`` did not accept."""
        if "on_sleep_state_changed" not in self._accepted_callbacks:
            listen = caps.get("register_sleep_state_listener")
            if listen is not None and listen.can_call(PLUGIN_ID, self.on_sleep_state_changed, plugin=plugin_obj):
                try:
                    self._sleep_listener_token = str(
                        listen.call(PLUGIN_ID, self.on_sleep_state_changed, plugin=plugin_obj) or ""
                    )
                except Exception as exc:
                    diagnostics.logger.debug("register_sleep_state_listener skipped: %s", type(exc).__name__)
        if "on_room_hint" not in self._accepted_callbacks:
            listen_hint = caps.first(("register_room_hint_listener", "register_world_hint_listener"))
            is_active = lambda: bool(self._is_enabled_fn() and self._is_ready_fn())  # noqa: E731
            if listen_hint is not None and listen_hint.can_call(
                PLUGIN_ID, self.on_room_hint, plugin=plugin_obj, is_active=is_active
            ):
                try:
                    self._room_hint_listener_token = str(
                        listen_hint.call(PLUGIN_ID, self.on_room_hint, plugin=plugin_obj, is_active=is_active) or ""
                    )
                    self._room_hint_unreg_name = (
                        "unregister_room_hint_listener"
                        if listen_hint.name == "register_room_hint_listener"
                        else "unregister_world_hint_listener"
                    )
                except Exception as exc:
                    diagnostics.logger.debug("%s skipped: %s", listen_hint.name, type(exc).__name__)

    def _probe_astrbot_native_persona(self) -> tuple[str, str]:
        """Read-only synchronous probe of AstrBot's native ``context.persona_mgr`` for standalone mode."""
        ctx = self._astrbot_context or getattr(self._plugin, "context", None)
        if ctx is None:
            return "", ""
        pmgr = getattr(ctx, "persona_mgr", None)
        if pmgr is None:
            return "", ""

        def _extract_entry(entry: Any) -> tuple[str, str]:
            if entry is None:
                return "", ""
            if isinstance(entry, Mapping):
                nm = str(entry.get("name") or entry.get("persona_id") or "").strip()
                pr = str(entry.get("prompt") or entry.get("system_prompt") or "").strip()
                return nm, pr
            nm = str(getattr(entry, "persona_id", "") or getattr(entry, "name", "") or "").strip()
            pr = str(getattr(entry, "system_prompt", "") or getattr(entry, "prompt", "") or "").strip()
            return nm, pr

        candidates: list[Any] = []
        default_id = str(getattr(pmgr, "default_persona", "") or "").strip()
        getter = getattr(pmgr, "get_persona_v3_by_id", None)
        if default_id and callable(getter):
            try:
                candidates.append(getter(default_id))
            except Exception:
                pass
        for attr in ("selected_default_persona_v3", "selected_default_persona"):
            val = getattr(pmgr, attr, None)
            if val is not None:
                candidates.append(val)
        for list_attr in ("personas_v3", "personas"):
            items = getattr(pmgr, list_attr, None)
            if isinstance(items, (list, tuple)):
                if default_id:
                    for it in items:
                        nm, _ = _extract_entry(it)
                        if nm == default_id:
                            candidates.append(it)
                for it in items:
                    nm, _ = _extract_entry(it)
                    if nm and nm.lower() != "default":
                        candidates.append(it)
                candidates.extend(items[:2])

        best_name, best_prompt = "", ""
        generic_default_prompt = "you are a helpful and friendly assistant."
        for cand in candidates:
            nm, pr = _extract_entry(cand)
            if not nm and not pr:
                continue
            is_generic_name = nm.lower() in ("", "default")
            is_generic_prompt = pr.lower().strip() == generic_default_prompt
            if not is_generic_name and pr and not is_generic_prompt:
                return nm[:48], pr[:4000]
            if not best_prompt and pr and not is_generic_prompt:
                best_name = "" if is_generic_name else nm[:48]
                best_prompt = pr[:4000]
            elif not best_name and not is_generic_name:
                best_name = nm[:48]
        return best_name, best_prompt

    @property
    def has_readonly_host(self) -> bool:
        return self._reader is not None and self._reader.active()

    async def refresh_readonly_role(
        self, *, user_id: str = "", role_id: str = "", window_id: str = "",
    ) -> dict[str, Any]:
        """A role response is meaningful only while its originating host is still current."""
        reader = self._reader
        if reader is None:
            return {}
        result = await reader.refresh(user_id, role_id, window_id)
        if reader is not self._reader or not result:
            return {}
        return result

    def _readonly_projection(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
        reader = self._reader
        target = current_memory_target() or {}
        if not reader or target.get("scope") == "group":
            return {}
        return reader.read(
            user_id or str(target.get("user_id") or ""), role_id,
            str(target.get("window_id") or target.get("session_id") or ""),
        )

    def get_connected_role_profile(self) -> dict[str, Any]:
        """Dynamically pull connected character's name, persona, city & private-chat binding."""
        api = self._available_api()
        if isinstance(api, ExtensionWindow):
            self._window_target()
        if api is not None and not self._reader and self._role_profile_cache_ttl_s > 0:
            cached = self._role_profile_cache
            if (
                cached is not None
                and cached[0] == id(api)
                and cached[1] == bool(self.is_connected)
                and (time.monotonic() - cached[2]) < self._role_profile_cache_ttl_s
            ):
                return copy.deepcopy(cached[3])
        profile: dict[str, Any] = {
            "connected": bool(self.is_connected or api is not None),
            "native_persona_available": False,
            "persona_source": "private_companion" if (self.is_connected or api is not None) else "default",
            "role_id": "",
            "role_name": "",
            "persona_text": "",
            "city": "",
            "world_hint": "",
            "timezone_mode": "",
            "effective_role_timezone": "",
            "private_chat_binding": {
                "bound": bool(self.is_connected),
                "platform_label": "私聊会话",
                "badge_label": "已自动绑定私聊会话" if self.is_connected else "",
            },
        }
        if self._reader:
            projected = self._readonly_projection()
            profile.update(
                connected=bool(projected), role_name=projected.get("role_name", ""),
                role_id=projected.get("role_id", ""), city=projected.get("city", ""),
                effective_role_timezone=projected.get("effective_timezone", ""),
                timezone_mode=projected.get("timezone_mode", ""),
                private_chat_binding={"bound": False, "platform_label": "只读", "badge_label": ""},
            )
            return profile
        if isinstance(api, ExtensionWindow) and not self._window_target():
            profile.update(connected=False, private_chat_binding={"bound": False})
            return profile
        if api is None:
            native_name, native_prompt = self._probe_astrbot_native_persona()
            if native_name or native_prompt:
                profile["role_name"] = native_name
                profile["persona_text"] = native_prompt
                profile["persona"] = native_prompt
                profile["native_persona_available"] = True
                profile["persona_source"] = "astrbot_native_persona"
            return profile

        def _norm_tz_mode(raw: Any) -> str:
            val = str(raw or "").strip().lower()
            return val if val in ("follow_user", "role_city") else ""

        caps = self._peer(api)
        ids = self._identity_kwargs(api)

        def _probe_call(pc: PeerCallable | None, **kwargs: Any) -> Any:
            if pc is None:
                return None
            filtered = pc.filter_kwargs({k: v for k, v in kwargs.items() if v})
            if pc.missing_required(0, filtered):
                return None
            try:
                res = pc.call(**filtered)
            except Exception as exc:
                diagnostics.logger.debug("Role profile probe %s skipped: %s", pc.name, type(exc).__name__)
                return None
            return None if discard_awaitable(res) else res

        # 1. Explicit helper methods if exposed by host API (legacy hosts)
        res = _probe_call(caps.first(("get_role_profile", "get_active_role_profile", "get_persona_profile")), **ids)
        if isinstance(res, Mapping):
            profile["role_name"] = str(res.get("name") or res.get("role_name") or res.get("display_name") or "").strip()
            profile["persona_text"] = str(res.get("persona") or res.get("persona_text") or res.get("bio") or res.get("description") or "").strip()
            profile["city"] = str(res.get("city") or res.get("location") or "").strip()
            profile["world_hint"] = str(res.get("world") or res.get("setting") or "").strip()
            profile["timezone_mode"] = _norm_tz_mode(res.get("timezone_mode") or res.get("role_timezone_mode"))
            profile["effective_role_timezone"] = str(res.get("effective_role_timezone") or res.get("role_timezone") or "").strip()
            if res.get("platform_label"):
                profile["private_chat_binding"]["platform_label"] = str(res["platform_label"]).strip()
            binding = res.get("private_chat_binding")
            if isinstance(binding, Mapping):
                profile["private_chat_binding"] = {
                    "bound": binding.get("bound") is True,
                    "platform": str(binding.get("platform") or "")[:40],
                    "platform_label": str(binding.get("platform_label") or "私聊会话")[:60],
                    "badge_label": str(binding.get("badge_label") or "")[:80],
                }

        # 2. Plan-A single-source timezone policy (``companion.timezone-policy.v1``) + snapshot identity
        if not profile["timezone_mode"]:
            tz_res = _probe_call(caps.first(("get_timezone_policy", "get_role_timezone_policy")), user_id=ids.get("user_id", ""))
            if isinstance(tz_res, Mapping):
                profile["timezone_mode"] = _norm_tz_mode(tz_res.get("timezone_mode") or tz_res.get("role_timezone_mode"))
                if not profile["effective_role_timezone"]:
                    profile["effective_role_timezone"] = str(tz_res.get("effective_role_timezone") or tz_res.get("role_timezone") or "").strip()
        if not profile["role_name"] or not profile["timezone_mode"] or not profile["role_id"]:
            snap_res = _probe_call(caps.get("get_companion_snapshot"), **ids)
            if isinstance(snap_res, Mapping):
                host_rid = str(snap_res.get("role_id") or "").strip()
                if host_rid:
                    profile["role_id"] = host_rid[:64]
                    try:
                        self.bind_role_id_mapping(host_rid)
                    except Exception:
                        pass
                if not profile["role_name"]:
                    profile["role_name"] = str(snap_res.get("role_name") or "").strip()
                if not profile["timezone_mode"]:
                    nested_tz = snap_res.get("timezone_policy") if isinstance(snap_res.get("timezone_policy"), Mapping) else {}
                    profile["timezone_mode"] = _norm_tz_mode(
                        snap_res.get("timezone_mode") or snap_res.get("role_timezone_mode") or nested_tz.get("timezone_mode")
                    )
                if not profile["effective_role_timezone"]:
                    profile["effective_role_timezone"] = str(snap_res.get("effective_role_timezone") or snap_res.get("role_timezone") or "").strip()

        if self._role_profile_cache_ttl_s > 0:
            self._role_profile_cache = (id(api), bool(self.is_connected), time.monotonic(), copy.deepcopy(profile))
        return profile

    def get_live_mood(
        self,
        user_id: str = "",
        role_id: str = "",
        *,
        _skip_snapshot_probe: bool = False,
    ) -> dict[str, Any] | None:
        """Pull secret-free live companion mood from ``private_companion`` (zero hard dependency)."""
        api = self._available_api()
        if api is None:
            return None

        if self._reader:
            return self._readonly_projection(user_id, role_id).get("mood")
        if isinstance(api, ExtensionWindow):
            target = self._window_target(role_id=role_id, user_id=user_id)
            if not target or "role_context.read" not in target["capabilities"]:
                return None
        req_uid = str(user_id or "").strip()
        req_rid = str(role_id or "").strip()
        mood_cache_key = (id(api), req_uid, req_rid, bool(_skip_snapshot_probe), self._mood_cache_epoch)
        if self._mood_cache_ttl_s > 0:
            hit = self._mood_cache.get(mood_cache_key)
            if hit is not None and (time.monotonic() - hit[0]) < self._mood_cache_ttl_s:
                return copy.deepcopy(hit[1])

        def _store_mood(res: dict[str, Any] | None) -> dict[str, Any] | None:
            if self._mood_cache_ttl_s > 0:
                if len(self._mood_cache) > 64:
                    self._mood_cache.clear()
                self._mood_cache[mood_cache_key] = (time.monotonic(), copy.deepcopy(res))
            return res

        def _normalize_axes(raw_axes: Any) -> dict[str, float]:
            if not isinstance(raw_axes, Mapping):
                return {}
            out: dict[str, float] = {}
            alias_pairs = (
                ("joy", ("joy", "happy", "happiness", "喜")),
                ("anger", ("anger", "annoyed", "怒")),
                ("sadness", ("sadness", "sorrow", "sad", "哀")),
                ("fear", ("fear", "anxious", "anxiety", "惧")),
            )
            for canonical, keys in alias_pairs:
                for k in keys:
                    if k in raw_axes and raw_axes[k] is not None:
                        try:
                            val = float(raw_axes[k])
                            if val == val:  # finite check
                                out[canonical] = round(val, 2)
                                break
                        except (TypeError, ValueError):
                            pass
            return out

        def _extract_mood(payload: Any) -> dict[str, Any] | None:
            if not isinstance(payload, Mapping):
                return None
            nested = payload.get("mood")
            src: Mapping[str, Any] = nested if isinstance(nested, Mapping) else payload
            label = str(
                src.get("mood_label")
                or src.get("label")
                or payload.get("mood_label")
                or ""
            ).strip()
            summary = str(
                src.get("mood_summary")
                or src.get("summary")
                or payload.get("mood_summary")
                or ""
            ).strip()
            axes = _normalize_axes(
                src.get("mood_axes")
                or src.get("axes")
                or payload.get("mood_axes")
            )
            mood_key = str(
                (src.get("mood") if isinstance(src.get("mood"), str) else "")
                or src.get("mood_key")
                or src.get("dominant_axis")
                or ""
            ).strip().lower()
            intensity = src.get("intensity")
            if intensity is None:
                intensity = payload.get("intensity")
            baseline = src.get("baseline")
            if baseline is None:
                baseline = payload.get("baseline")
            updated_at = str(src.get("updated_at") or payload.get("updated_at") or "").strip() or None
            if not (label or summary or axes or mood_key):
                return None
            if not mood_key and axes:
                top_axis = max(axes.items(), key=lambda kv: kv[1])[0]
                mood_key = {
                    "joy": "happy",
                    "anger": "annoyed",
                    "sadness": "sad",
                    "fear": "anxious",
                }.get(top_axis, "calm")
            if not label:
                label = {
                    "happy": "开心",
                    "warm": "暖意",
                    "calm": "平静",
                    "sad": "低落",
                    "anxious": "轻颤",
                    "annoyed": "微烦",
                    "focused": "专注",
                    "smile": "微甜",
                    "shy": "轻赧",
                    "thinking": "沉思",
                }.get(mood_key, "平静")
            return {
                "synced": True,
                "source": "companion_live",
                "mood": mood_key or "calm",
                "mood_label": label[:24],
                "mood_summary": summary[:280],
                "mood_axes": axes,
                "baseline": baseline,
                "intensity": intensity,
                "updated_at": updated_at,
                "manual_override": False,
            }

        caps = self._peer(api)
        ids = self._identity_kwargs(api, user_id=user_id, role_id=role_id)
        mood_method_names = (
            ("get_companion_mood", "get_live_mood", "get_role_profile")
            if _skip_snapshot_probe
            else ("get_companion_mood", "get_live_mood", "get_companion_snapshot", "get_role_profile")
        )
        public_mood_sources = caps.available(mood_method_names)
        for pc in public_mood_sources:
            if pc.name == "get_companion_snapshot":
                raw = self.get_companion_snapshot(user_id=ids.get("user_id", ""), role_id=ids.get("role_id", ""))
                parsed = _extract_mood(raw)
                if parsed is not None:
                    return _store_mood(parsed)
                continue
            filtered = pc.filter_kwargs(ids)
            if pc.missing_required(0, filtered):
                continue
            try:
                raw = pc.call(**filtered)
            except Exception as exc:
                diagnostics.logger.debug("Live mood probe %s skipped: %s", pc.name, type(exc).__name__)
                continue
            if discard_awaitable(raw):
                continue
            parsed = _extract_mood(raw)
            if parsed is not None:
                return _store_mood(parsed)
        return _store_mood(None)

    def _resolve_bound_identity(self, api: Any, *, user_id: str = "", role_id: str = "") -> tuple[str, str]:
        """Deterministically resolve ``(user_id, role_id)`` so host snapshots never fall back on blank args."""
        if isinstance(api, ExtensionWindow):
            target = self._window_target(role_id=role_id, user_id=user_id)
            return (target["user_id"], target["role_id"]) if target else ("", "")
        event = current_memory_target() or {}
        eff_uid = str(user_id or event.get("user_id") or self._resolved_user_id or "").strip()
        req_rid = str(role_id or "").strip()
        eff_rid = self.resolve_host_role_id(req_rid) if req_rid else self.resolve_host_role_id("")
        if not eff_rid:
            eff_rid = str(self._resolved_role_id or "").strip()
        if not eff_rid:
            try:
                eff_rid = str(self.service.resolve_canonical_role_id(None) or "").strip()
            except Exception:
                eff_rid = ""

        return eff_uid, eff_rid

    @staticmethod
    def _invoke_with_identity(fn: Callable[..., Any] | PeerCallable, *, user_id: str, role_id: str) -> Any:
        """Invoke a host snapshot getter passing ``user_id`` / ``role_id`` exactly when its signature declares them."""
        pc = fn if isinstance(fn, PeerCallable) else PeerCallable.from_callable(getattr(fn, "__name__", "getter"), fn)
        wanted: dict[str, Any] = {}
        if user_id:
            wanted["user_id"] = user_id
        if role_id:
            wanted["role_id"] = role_id
        filtered = pc.filter_kwargs(wanted)
        if pc.missing_required(0, filtered):
            diagnostics.logger.debug("Host getter %s requires unsupported params; skipped", pc.name)
            return None
        res = pc.call(**filtered)
        return None if discard_awaitable(res) else res

    def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict[str, Any]:
        """Dynamically pull a secret-free companion snapshot (owner identity, schedule, sleep, timezone, mood).

        ZERO hardcoded QQ IDs, ZERO hard imports, 100% standalone-safe when
        ``astrbot_plugin_private_companion`` is absent.
        """
        api = self._available_api()
        snap: dict[str, Any] = {
            "connected": bool(self.is_connected or api is not None),
            "user_id": "",
            "role_id": "",
            "host_role_id": "",
            "map_role_id": "",
            "role_name": "",
            "user_avatar_url": "",
            "active_schedule": "",
            "schedule_title": "",
            "current_activity": "",
            "schedule_location": "",
            "schedule_slot_id": "",
            "sleep_status": "",
            "is_sleeping": False,
            "sleep_confirmed": False,
            "active_sleep_execution": None,
            "life_lease": None,
            "active_episode": None,
            "planned_wake_at": "",
            "effective_timezone": "",
            "timezone_mode": "",
            "active_calendar_item": None,
            "today_calendar_items": [],
            "role_state": {},
            "role_state_location": "",
            "role_state_busy": "",
            "weather": None,
            "mood": None,
            "today_outfit": "",
            "room_category": "",
            "outing_kind": "",
            "activity_kind": "",
            "room_hint": None,
            # Plan-A structured life signals (empty dicts when the host does not expose them)
            "daily_outfit": {},
            "last_dream": {},
            "body_clock": {},
            "timezone_policy": {},
            "mood_axes": {},
            "ui_theme": "",
        }
        if api is None:
            return snap

        if self._reader:
            projected = self._readonly_projection(user_id, role_id)
            if not projected:
                return {**snap, "connected": False, "available": False}
            snap.update(projected, connected=True, available=True)
            snap["host_role_id"] = snap["role_id"]
            snap["map_role_id"] = role_id or self._reader.primary
            snap["is_sleeping"] = bool(extract_sleep_state(snap)["is_sleeping"])
            return snap
        grant = self._window_target(role_id=role_id, user_id=user_id) if isinstance(api, ExtensionWindow) else None
        if isinstance(api, ExtensionWindow) and (not grant or "role_context.read" not in grant["capabilities"]):
            return {**snap, "connected": False, "available": False}
        generation = self._host_generation
        epoch = self._snapshot_cache_epoch
        req_uid = str(user_id or "").strip()
        req_rid = str(role_id or "").strip()
        cache_key = (id(api), req_uid, req_rid)
        if self._snapshot_cache_ttl_s > 0:
            hit = self._snapshot_cache.get(cache_key)
            if hit is not None and (time.monotonic() - hit[0]) < self._snapshot_cache_ttl_s:
                return copy.deepcopy(hit[1])

        eff_user_id, eff_role_id = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        eff_key = (id(api), eff_user_id, eff_role_id)
        if self._snapshot_cache_ttl_s > 0 and eff_key != cache_key:
            hit = self._snapshot_cache.get(eff_key)
            if hit is not None and (time.monotonic() - hit[0]) < self._snapshot_cache_ttl_s:
                return copy.deepcopy(hit[1])
        if eff_user_id:
            snap["user_id"] = eff_user_id

        def _merge_structured(raw: Mapping[str, Any]) -> None:
            for key in ("daily_outfit", "last_dream", "body_clock"):
                if not snap[key] and isinstance(raw.get(key), Mapping):
                    snap[key] = _json_safe_mapping(raw[key])
            # Plan-A ``today_outfit`` may already be the structured daily-outfit record ({local_date, summary, image_id})
            if not snap["daily_outfit"] and isinstance(raw.get("today_outfit"), Mapping):
                snap["daily_outfit"] = _json_safe_mapping(raw["today_outfit"])
            if not snap["timezone_policy"]:
                nested_tz = raw.get("timezone_policy")
                if isinstance(nested_tz, Mapping) and nested_tz:
                    tz_copy = _json_safe_mapping(nested_tz)
                    eff_tz = str(tz_copy.get("effective_role_timezone") or tz_copy.get("effective_timezone") or "").strip()
                    if eff_tz:
                        tz_copy.setdefault("effective_role_timezone", eff_tz)
                        tz_copy.setdefault("effective_timezone", eff_tz)
                    tz_mode = str(tz_copy.get("timezone_mode") or tz_copy.get("mode") or "").strip().lower()
                    if tz_mode:
                        tz_copy.setdefault("timezone_mode", tz_mode)
                        tz_copy.setdefault("mode", tz_mode)
                    snap["timezone_policy"] = tz_copy
                else:
                    spread = {k: raw[k] for k in _TIMEZONE_POLICY_KEYS if k in raw and raw[k] not in (None, "")}
                    if (
                        spread.get("timezone_mode")
                        or spread.get("effective_role_timezone")
                        or spread.get("effective_timezone")
                    ):
                        tz_copy = _json_safe_mapping(spread)
                        eff_tz = str(tz_copy.get("effective_role_timezone") or tz_copy.get("effective_timezone") or "").strip()
                        if eff_tz:
                            tz_copy.setdefault("effective_role_timezone", eff_tz)
                            tz_copy.setdefault("effective_timezone", eff_tz)
                        tz_mode = str(tz_copy.get("timezone_mode") or tz_copy.get("mode") or "").strip().lower()
                        if tz_mode:
                            tz_copy.setdefault("timezone_mode", tz_mode)
                            tz_copy.setdefault("mode", tz_mode)
                        snap["timezone_policy"] = tz_copy
            if not snap["mood_axes"]:
                mood_obj = raw.get("mood") if isinstance(raw.get("mood"), Mapping) else {}
                axes_src = raw.get("mood_axes") if isinstance(raw.get("mood_axes"), Mapping) else mood_obj.get("mood_axes")
                if isinstance(axes_src, Mapping):
                    axes: dict[str, float] = {}
                    for k, v in axes_src.items():
                        if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
                            axes[k] = float(v)
                    snap["mood_axes"] = axes

        def _merge_mapping(raw: Any) -> None:
            if not isinstance(raw, Mapping) or raw.get("ok") is False or raw.get("available") is False:
                return
            if grant:
                for key in ("user_id", "role_id", "window_id", "account_id"):
                    if raw.get(key) and grant[key] != raw[key]:
                        return
                for key in self._CALENDAR_FIELDS:
                    if key in raw:
                        snap[key] = raw[key]
                items = raw.get("today_calendar_items")
                if "calendar_complete" in raw and (
                    not isinstance(items, list) or len(items) > 48 or not all(isinstance(i, Mapping) for i in items)
                ):
                    snap["calendar_complete"] = False
                snap["_calendar_binding"] = self._calendar_binding(grant)
            _merge_structured(raw)
            if not snap["user_id"]:
                for key in ("user_id", "owner_user_id", "owner_qq", "qq_id", "owner_id", "target_user_id"):
                    val = str(raw.get(key) or "").strip()
                    if val:
                        snap["user_id"] = val[:64]
                        break
            if not snap["role_id"]:
                val_r = str(raw.get("role_id") or "").strip()
                if val_r:
                    snap["role_id"] = val_r[:64]
            if not snap["role_name"]:
                val_rn = str(raw.get("role_name") or "").strip()
                if val_rn:
                    snap["role_name"] = val_rn[:80]
            if not snap["ui_theme"]:
                app_obj = raw.get("appearance") if isinstance(raw.get("appearance"), Mapping) else {}
                raw_theme = str(
                    raw.get("ui_theme") or raw.get("theme") or app_obj.get("theme") or ""
                ).strip().lower()
                if raw_theme:
                    snap["ui_theme"] = raw_theme[:40]
            if not snap["user_avatar_url"]:
                for key in ("user_avatar_url", "owner_avatar_url"):
                    val = str(raw.get(key) or "").strip()
                    if val:
                        snap["user_avatar_url"] = val[:1024]
                        break
            if snap["active_sleep_execution"] is None and isinstance(raw.get("active_sleep_execution"), Mapping):
                snap["active_sleep_execution"] = dict(raw["active_sleep_execution"])
                if not snap["planned_wake_at"]:
                    snap["planned_wake_at"] = str(
                        snap["active_sleep_execution"].get("planned_wake_at")
                        or snap["active_sleep_execution"].get("wake_at")
                        or ""
                    ).strip()
            if snap["life_lease"] is None and isinstance(raw.get("life_lease"), Mapping) and raw["life_lease"]:
                snap["life_lease"] = _json_safe_mapping(raw["life_lease"])
            if snap["active_episode"] is None:
                raw_ep = raw.get("active_episode") or raw.get("life_episode")
                if isinstance(raw_ep, Mapping) and raw_ep:
                    snap["active_episode"] = _json_safe_mapping(raw_ep)
            if not snap["effective_timezone"]:
                tz_pol = raw.get("timezone_policy") if isinstance(raw.get("timezone_policy"), Mapping) else {}
                tz_val = str(
                    raw.get("effective_timezone")
                    or raw.get("effective_role_timezone")
                    or tz_pol.get("effective_timezone")
                    or tz_pol.get("effective_role_timezone")
                    or ""
                ).strip()
                if tz_val:
                    snap["effective_timezone"] = tz_val[:64]
            if not snap["timezone_mode"]:
                tz_pol = raw.get("timezone_policy") if isinstance(raw.get("timezone_policy"), Mapping) else {}
                tm_val = str(
                    raw.get("timezone_mode")
                    or raw.get("role_timezone_mode")
                    or tz_pol.get("timezone_mode")
                    or tz_pol.get("mode")
                    or ""
                ).strip().lower()
                if tm_val in ("follow_user", "role_city"):
                    snap["timezone_mode"] = tm_val
            if snap["active_calendar_item"] is None and isinstance(raw.get("active_calendar_item"), Mapping) and raw["active_calendar_item"]:
                act_cal = _json_safe_mapping(raw["active_calendar_item"])
                snap["active_calendar_item"] = act_cal
                cal_title = str(act_cal.get("title") or "").strip()
                if cal_title:
                    if not snap["schedule_title"]:
                        snap["schedule_title"] = cal_title[:160]
                    if not snap["active_schedule"]:
                        snap["active_schedule"] = cal_title[:160]
                if not snap["schedule_slot_id"]:
                    cal_id = str(act_cal.get("id") or act_cal.get("slot_id") or "").strip()
                    if cal_id:
                        snap["schedule_slot_id"] = cal_id[:64]
                if not snap["schedule_location"]:
                    cal_loc = str(act_cal.get("location") or act_cal.get("place_hint") or "").strip()
                    if cal_loc:
                        snap["schedule_location"] = cal_loc[:120]
                if not snap["room_category"] and act_cal.get("room_category"):
                    snap["room_category"] = str(act_cal.get("room_category") or "").strip().lower()[:32]
                if not snap["outing_kind"] and act_cal.get("outing_kind"):
                    snap["outing_kind"] = str(act_cal.get("outing_kind") or "").strip().lower()[:32]
                if not snap["activity_kind"] and act_cal.get("activity_kind"):
                    snap["activity_kind"] = str(act_cal.get("activity_kind") or "").strip().lower()[:32]
            if not snap["today_calendar_items"] and isinstance(raw.get("today_calendar_items"), (list, tuple)):
                snap["today_calendar_items"] = [
                    _json_safe_mapping(x) for x in raw["today_calendar_items"] if isinstance(x, Mapping)
                ][:48]
            raw_rs = raw.get("role_state") if isinstance(raw.get("role_state"), Mapping) else None
            if raw_rs:
                if not snap["role_state"]:
                    snap["role_state"] = _json_safe_mapping(raw_rs)
                if not snap["role_state_location"]:
                    rs_loc = str(raw_rs.get("location") or "").strip()
                    if rs_loc:
                        snap["role_state_location"] = rs_loc[:120]
                if not snap["role_state_busy"]:
                    rs_busy = str(raw_rs.get("busy") or "").strip()
                    if rs_busy:
                        snap["role_state_busy"] = rs_busy[:240]
                if not snap["room_category"] and raw_rs.get("room_category"):
                    snap["room_category"] = str(raw_rs.get("room_category") or "").strip().lower()[:32]
                if not snap["outing_kind"] and raw_rs.get("outing_kind"):
                    snap["outing_kind"] = str(raw_rs.get("outing_kind") or "").strip().lower()[:32]
                if not snap["activity_kind"] and raw_rs.get("activity_kind"):
                    snap["activity_kind"] = str(raw_rs.get("activity_kind") or "").strip().lower()[:32]
                if "energy" not in snap and raw_rs.get("energy") is not None:
                    snap["energy"] = raw_rs["energy"]
            if not snap["role_state_location"]:
                loc_val = str(raw.get("role_state_location") or raw.get("location") or "").strip()
                if loc_val:
                    snap["role_state_location"] = loc_val[:120]
            if not snap["role_state_busy"]:
                busy_val = str(raw.get("role_state_busy") or raw.get("busy") or "").strip()
                if busy_val:
                    snap["role_state_busy"] = busy_val[:240]
            if snap["weather"] is None and isinstance(raw.get("weather"), Mapping) and raw["weather"]:
                snap["weather"] = _json_safe_mapping(raw["weather"])
            if not snap["active_schedule"]:
                sched = raw.get("active_schedule") or raw.get("current_schedule") or raw.get("schedule")
                if isinstance(sched, Mapping):
                    snap["active_schedule"] = str(
                        sched.get("title") or sched.get("label") or sched.get("name") or sched.get("activity") or ""
                    ).strip()[:160]
                    if not snap["schedule_location"]:
                        snap["schedule_location"] = str(sched.get("location") or sched.get("place") or "").strip()[:120]
                    if not snap["schedule_slot_id"]:
                        snap["schedule_slot_id"] = str(sched.get("slot_id") or sched.get("id") or "").strip()[:64]
                    if not snap["room_category"] and sched.get("room_category"):
                        snap["room_category"] = str(sched.get("room_category") or "").strip().lower()[:32]
                    if not snap["outing_kind"] and sched.get("outing_kind"):
                        snap["outing_kind"] = str(sched.get("outing_kind") or "").strip().lower()[:32]
                elif isinstance(sched, str) and sched.strip():
                    snap["active_schedule"] = sched.strip()[:160]
            if not snap["schedule_title"]:
                val = str(raw.get("schedule_title") or "").strip()
                if val:
                    snap["schedule_title"] = val[:160]
            if not snap["current_activity"]:
                raw_act = raw.get("current_activity") or raw.get("activity")
                if isinstance(raw_act, Mapping):
                    snap["current_activity"] = str(
                        raw_act.get("title") or raw_act.get("label") or raw_act.get("activity") or raw_act.get("detail") or ""
                    ).strip()[:160]
                    if not snap["active_schedule"] and snap["current_activity"]:
                        snap["active_schedule"] = snap["current_activity"]
                    if not snap["schedule_location"]:
                        snap["schedule_location"] = str(
                            raw_act.get("location") or raw_act.get("place_name") or raw_act.get("place_id") or ""
                        ).strip()[:120]
                    if not snap["room_category"] and raw_act.get("room_category"):
                        snap["room_category"] = str(raw_act.get("room_category") or "").strip().lower()[:32]
                    if not snap["outing_kind"] and raw_act.get("outing_kind"):
                        snap["outing_kind"] = str(raw_act.get("outing_kind") or "").strip().lower()[:32]
                else:
                    val = str(raw_act or "").strip()
                    if val:
                        snap["current_activity"] = val[:160]
            if not snap["room_category"] and raw.get("room_category"):
                snap["room_category"] = str(raw.get("room_category") or "").strip().lower()[:32]
            if not snap["outing_kind"] and raw.get("outing_kind"):
                snap["outing_kind"] = str(raw.get("outing_kind") or "").strip().lower()[:32]
            if snap["room_hint"] is None and raw.get("room_hint") is not None:
                rh = raw.get("room_hint")
                if isinstance(rh, Mapping):
                    snap["room_hint"] = {
                        "room": str(rh.get("room") or rh.get("room_id") or "").strip()[:64],
                        "mood": str(rh.get("mood") or "").strip()[:32],
                        "surprise": str(rh.get("surprise") or "").strip()[:80],
                    }
                elif isinstance(rh, str) and rh.strip():
                    snap["room_hint"] = {"room": rh.strip()[:64], "mood": "", "surprise": ""}
            if not snap["schedule_location"]:
                val = str(raw.get("schedule_location") or "").strip()
                if val:
                    snap["schedule_location"] = val[:120]
            if not snap["schedule_slot_id"]:
                val = str(raw.get("schedule_slot_id") or "").strip()
                if val:
                    snap["schedule_slot_id"] = val[:64]
            raw_sleep = raw.get("sleep") if isinstance(raw.get("sleep"), Mapping) else None
            if not snap["sleep_status"]:
                val = str(
                    (raw_sleep.get("status") if raw_sleep else "")
                    or raw.get("sleep_status")
                    or raw.get("sleep_state")
                    or ""
                ).strip()
                if val:
                    snap["sleep_status"] = val[:48]
            if not snap["planned_wake_at"]:
                pw = str(
                    (raw_sleep.get("planned_wake_at") if raw_sleep else "")
                    or raw.get("planned_wake_at")
                    or ""
                ).strip()
                if pw:
                    snap["planned_wake_at"] = pw
            if any(type(source.get(field)) is bool for source in (raw_sleep or {}, raw)
                   for field in ("is_sleeping", "sleeping")):
                snap["sleep_confirmed"] = True
            if not snap["is_sleeping"] and bool(
                (raw_sleep.get("is_sleeping") if raw_sleep else False)
                or raw.get("is_sleeping")
                or raw.get("sleeping")
            ):
                snap["is_sleeping"] = True
            if snap["mood"] is None and isinstance(raw.get("mood"), Mapping):
                snap["mood"] = dict(raw["mood"])
                if "energy" not in snap and raw["mood"].get("energy") is not None:
                    snap["energy"] = raw["mood"]["energy"]
            if "energy" not in snap and raw.get("energy") is not None:
                snap["energy"] = raw.get("energy")
            if "upcoming_schedule" not in snap and isinstance(raw.get("upcoming_schedule"), list):
                snap["upcoming_schedule"] = [dict(x) for x in raw["upcoming_schedule"] if isinstance(x, Mapping)][:12]
            if not snap["today_outfit"]:
                raw_outfit = raw.get("today_outfit") or raw.get("daily_outfit") or raw.get("outfit")
                if isinstance(raw_outfit, Mapping):
                    outfit_parts = [
                        sanitize_outfit_text(raw_outfit.get(k), 180)
                        for k in ("name", "label", "summary", "description", "outfit", "top", "bottom", "outerwear", "accessories", "style")
                    ]
                    joined = "，".join(p for p in outfit_parts if p)
                    if joined:
                        snap["today_outfit"] = joined[:220]
                elif isinstance(raw_outfit, str) and raw_outfit.strip():
                    clean_today = sanitize_outfit_text(raw_outfit, 220)
                    if clean_today:
                        snap["today_outfit"] = clean_today

        # 1. Explicit public methods on host API (incl. vanilla upstream companion.readonly-context.v1!)
        caps = self._peer(api)
        snapshot_sources = caps.available((
            "get_companion_snapshot",
            "get_role_context_snapshot",
            "get_active_schedule",
            "get_live_schedule",
            "get_owner_identity",
            "get_user_profile",
            "get_today_outfit",
        ))
        has_public_snapshot = any(
            pc.name in ("get_companion_snapshot", "get_role_context_snapshot") for pc in snapshot_sources
        )
        for pc in snapshot_sources:
            try:
                res = self._invoke_with_identity(pc, user_id=eff_user_id, role_id=eff_role_id)
                # If host rejected a map-local default alias (e.g. "companion" -> available=False / lease_ctx=None),
                # retry once with blank role_id so single-target hosts return their canonical subject_id cleanly.
                if (
                    pc.name == "get_companion_snapshot"
                    and eff_role_id
                    and isinstance(res, Mapping)
                    and res.get("available") is False
                    and not str(res.get("role_id") or "").strip()
                ):
                    try:
                        primary_map_rid = str(self.service.resolve_canonical_role_id(None) or "").strip()
                    except Exception:
                        primary_map_rid = ""
                    if eff_role_id == primary_map_rid and eff_role_id not in self._pc_to_map_role_id:
                        retry_res = self._invoke_with_identity(pc, user_id=eff_user_id, role_id="")
                        if isinstance(retry_res, Mapping) and (
                            retry_res.get("available") is not False or retry_res.get("role_id")
                        ):
                            res = retry_res
                _merge_mapping(res)
            except Exception as exc:
                diagnostics.logger.debug("Companion snapshot probe %s skipped: %s", pc.name, type(exc).__name__)

        if snap["mood"] is None:
            snap["mood"] = self.get_live_mood(
                user_id=user_id or snap["user_id"],
                role_id=role_id,
                _skip_snapshot_probe=has_public_snapshot,
            )

        # 3a. Public timezone policy fallback (works even when controller/app is not exposed!)
        if not snap["timezone_policy"] and caps is not None:
            tz_getter = caps.first(("get_timezone_policy", "get_role_timezone_policy"))
            if tz_getter is not None:
                try:
                    tz_res = self._invoke_with_identity(tz_getter, user_id=eff_user_id, role_id=eff_role_id)
                    if isinstance(tz_res, Mapping) and tz_res:
                        _merge_mapping({"timezone_policy": tz_res})
                except Exception as exc:
                    diagnostics.logger.debug("Public timezone_policy probe skipped: %s", type(exc).__name__)

        # Defensive sanitization: discard accidental stringified dict/list reprs in outfit fields
        snap["today_outfit"] = sanitize_outfit_text(snap.get("today_outfit"), 220)
        if isinstance(snap.get("daily_outfit"), Mapping) and snap["daily_outfit"]:
            snap["daily_outfit"] = (
                sanitize_daily_outfit(snap["daily_outfit"], fallback_text=snap["today_outfit"]) or {}
            )

        # Derive authoritative sleep boolean & wake time from structured fields
        sleep_info = extract_sleep_state(snap)
        snap["is_sleeping"] = bool(sleep_info["is_sleeping"])
        if sleep_info["planned_wake_at"] and not snap["planned_wake_at"]:
            snap["planned_wake_at"] = sleep_info["planned_wake_at"]
        if generation != self._host_generation or api is not self._host_api or epoch != self._snapshot_cache_epoch:
            return {"connected": False, "available": False, "reason": "host_changed"}
        if grant and (not api.current(grant) or not snap.get("role_id")):
            return {"connected": False, "available": False, "reason": "authorization_changed"}
        if snap["user_id"]:
            self._resolved_user_id = snap["user_id"]
        host_returned_rid = str(snap.get("role_id") or "").strip()
        if host_returned_rid:
            # Bind host canonical role_id <-> map world role_id cleanly (eliminates dual-row presence splits)
            hint_map_rid = req_rid if (req_rid and req_rid != host_returned_rid and self.service.storage.list_worlds(req_rid)) else ""
            pc_rid, mapped_rid = self.bind_role_id_mapping(host_returned_rid, map_role_id=hint_map_rid)
            snap["host_role_id"] = pc_rid
            snap["map_role_id"] = mapped_rid
            self._resolved_role_id = pc_rid
        elif eff_role_id:
            snap["role_id"] = eff_role_id
            snap["host_role_id"] = eff_role_id
            snap["map_role_id"] = self.resolve_map_role_id(eff_role_id)
            self._resolved_role_id = eff_role_id
        # Enrich mood summary from role_state.mood_summary if live mood missed it
        rs_mood_sum = str((snap.get("role_state") or {}).get("mood_summary") or "").strip()
        if rs_mood_sum:
            if isinstance(snap.get("mood"), dict) and not str(snap["mood"].get("mood_summary") or "").strip():
                snap["mood"]["mood_summary"] = rs_mood_sum[:240]

        if self._snapshot_cache_ttl_s > 0:
            ts = time.monotonic()
            frozen = copy.deepcopy(snap)
            self._snapshot_cache[cache_key] = (ts, frozen)
            for alt_key in (
                eff_key,
                (id(api), str(snap.get("user_id") or "").strip(), str(snap.get("role_id") or "").strip()),
                (id(api), str(snap.get("user_id") or "").strip(), str(snap.get("map_role_id") or "").strip()),
            ):
                if alt_key != cache_key:
                    self._snapshot_cache[alt_key] = (ts, copy.deepcopy(frozen))
            while len(self._snapshot_cache) > 64:
                self._snapshot_cache.pop(next(iter(self._snapshot_cache)), None)

        return snap

    def reconcile_from_host_snapshot(
        self,
        *,
        force: bool = False,
        min_interval_seconds: float = 60.0,
        snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Pull full CEP v1 companion snapshot and idempotently reconcile today's schedule & live presence."""
        if not self._is_enabled_fn():
            return {"reconciled": False, "reason": "disabled"}
        now_m = time.monotonic()
        if not force and snapshot is None and (now_m - self._last_reconcile_mono) < max(5.0, float(min_interval_seconds)):
            return {"reconciled": False, "reason": "throttled"}
        self._last_reconcile_mono = now_m

        if snapshot is not None:
            snap = dict(snapshot)
        else:
            self.invalidate_snapshot_cache()
            snap = self.get_companion_snapshot()
        if not snap or not snap.get("connected"):
            return {"reconciled": False, "reason": "disconnected"}

        host_rid = str(snap.get("host_role_id") or snap.get("role_id") or "").strip()
        map_rid = str(snap.get("map_role_id") or "").strip()
        if host_rid:
            _, bound_map = self.bind_role_id_mapping(host_rid, map_role_id=map_rid)
            map_rid = bound_map or map_rid
        if not map_rid:
            map_rid = self.resolve_map_role_id(host_rid)

        schedule_committed = 0
        raw_items = snap.get("today_calendar_items")
        if isinstance(raw_items, list) and (raw_items or "calendar_complete" in snap):
            result = self._commit_calendar({**snap, "items": raw_items}, role_id=map_rid, from_snapshot=True)
            if not result.get("accepted"):
                return {"reconciled": False, "reason": result.get("reason", "invalid_calendar")}
            schedule_committed = result["planned_legs"]

        presence_res: dict[str, Any] = {}
        reconciler = getattr(self.service, "reconcile_authoritative_host_presence", None)
        if callable(reconciler):
            try:
                reconciler_pc = probe_callable(self.service, "reconcile_authoritative_host_presence")
                if reconciler_pc is not None and reconciler_pc.accepts("allow_commute"):
                    presence_res = reconciler(role_id=map_rid, snapshot=snap, allow_commute=not force) or {}
                else:
                    presence_res = reconciler(role_id=map_rid, snapshot=snap) or {}
            except Exception as exc:
                diagnostics.logger.debug("Authoritative host presence reconcile skipped: %s", type(exc).__name__)

        return {
            "reconciled": True,
            "host_role_id": host_rid,
            "map_role_id": map_rid,
            "schedule_committed": schedule_committed,
            "presence_updated": bool(presence_res.get("updated")),
            "room_id": presence_res.get("room_id", ""),
            "place_id": presence_res.get("place_id", ""),
        }

    def get_private_chat_binding(self) -> dict[str, Any]:
        """Return platform-agnostic private-chat binding metadata for UI badges."""
        if isinstance(self._host_api, ExtensionWindow):
            target = self._window_target()
            permissions = self._host_api.permissions()
            granted = set(permissions.get("granted") or ())
            unavailable = set(permissions.get("unavailable") or ())
            required_defaults = DEFAULT_SYNC_CAPABILITIES - unavailable
            authorized = bool(target and granted)
            if not authorized:
                badge_label = "尚未授权私聊窗口"
            elif required_defaults and not required_defaults.issubset(granted):
                badge_label = "已部分授权私聊窗口"
            else:
                badge_label = "已授权的私聊窗口"
            activities = self._activity_summaries.get(target["window_id"]) if target else None
            rows = activities[1] if activities and target and activities[0] == target["authorization_version"] else []
            return {
                "permissions": permissions,
                "activities": copy.deepcopy(rows),
                "bound": bool(target),
                "authorized": authorized,
                "host_connected": bool(self.is_connected),
                "bridge_tier": self.bridge_tier,
                "platform_label": "私聊会话",
                "badge_label": badge_label,
            }
        info = self.get_connected_role_profile()
        out = dict(info.get("private_chat_binding") or {
            "bound": bool(self.is_connected),
            "platform_label": "私聊会话",
            "badge_label": "已自动绑定私聊会话" if self.is_connected else "",
        })
        out.setdefault("bridge_tier", self.bridge_tier)
        out.setdefault("host_connected", bool(self.is_connected))
        out.setdefault("authorized", bool(self.is_connected))
        return out

    def sync_role_profile_from_host(self) -> dict[str, Any]:
        """Apply connected companion's real name onto generic default worlds automatically."""
        profile = self.get_connected_role_profile()
        if isinstance(self._host_api, ExtensionWindow):
            return profile
        real_name = str(profile.get("role_name") or "").strip()
        if real_name and real_name != DEFAULT_ROLE_NAME:
            cur_default = str(self.service.config.get("default_role_name") or "").strip()
            if not cur_default or cur_default == DEFAULT_ROLE_NAME:
                self.service.config["default_role_name"] = real_name
            try:
                _, world, _, _ = self.service.resolve_active_context()
                if not world.role_name or world.role_name == DEFAULT_ROLE_NAME:
                    from dataclasses import replace as _dc_replace
                    self.service.storage.upsert_world(_dc_replace(world, role_name=real_name))
            except Exception:
                pass
        return profile

    def unregister(self, *, _close_mount: bool = True) -> bool:
        with self._connection_lock:
            return self._unregister_host(_close_mount=_close_mount)

    def _unregister_host(self, *, _close_mount: bool = True) -> bool:
        """Cleanly unregister all CEP v1 and legacy hooks during plugin termination (zero residuals)."""
        # Always detach server-side AMap proxy, presence notify hook, whisper router, and live phone overlay.
        detach = probe_callable(self.service, "attach_hooks")
        if detach is not None:
            detach.call(
                amap_proxy=None,
                amap_proxy_available_fn=lambda: False,
                presence_notify_fn=None,
                room_sync_fn=None,
            )
        if self._whisper_router is not None:
            unreg_cep_sc = getattr(self.service, "unregister_cep_scene_chat_handler", None)
            if callable(unreg_cep_sc):
                unreg_cep_sc(self._whisper_router)
            elif getattr(self.service, "_scene_chat_handler", None) is self._whisper_router:
                reg_sc = getattr(self.service, "register_scene_chat_handler", None)
                if callable(reg_sc):
                    reg_sc(None)
            self._whisper_router = None

        mount = self._gateway_mount
        self._gateway_mount = None
        if mount is not None and _close_mount:
            mount.close()

        self.service.update_user_device_context(None)
        self.clear_caches()
        self._window_keys.clear()
        self._state_leases.clear()
        self._activity_summaries.clear()
        self._last_granted_capabilities = frozenset()
        self._last_permission_version = ""
        self._avatar_synced_grant_version = ""
        self._reader = None
        self._resolved_user_id = ""
        self._resolved_role_id = ""
        self._pc_to_map_role_id.clear()
        self._map_to_pc_role_id.clear()
        self._last_reconcile_mono = 0.0
        api = self._host_api
        if isinstance(api, ExtensionWindow):
            self.service.attach_hooks(memory_target_fn=None)
        self._host_generation += 1
        reg_id = self._registration_id
        cep_ctx_tok = self._cep_context_token
        cep_ev_tokens = list(self._cep_event_tokens)
        cep_gw_tok = self._cep_gateway_token
        cep_card_tok = self._cep_ui_card_token
        cep_v2_state_active = self._cep_v2_state_active
        cep_v2_state_tok = self._cep_v2_state_token
        was_tier0 = self._tier0_readonly_mode

        has_any_reg = bool(
            reg_id
            or cep_ctx_tok
            or cep_ev_tokens
            or cep_gw_tok
            or cep_card_tok
            or cep_v2_state_active
            or self._cep_v2_proactive_active
            or was_tier0
            or isinstance(api, ExtensionWindow)
        )
        if api is None or not has_any_reg:
            self._host_api = None
            self._caps = None
            self._cep_mode = False
            self._cep_v2_state_active = False
            self._cep_v2_proactive_active = False
            self._cep_v2_state_token = ""
            self._tier0_readonly_mode = False
            self._cep_context_token = ""
            self._cep_event_tokens.clear()
            self._cep_gateway_token = ""
            self._cep_ui_card_token = ""
            return False

        caps = self._peer(api)
        self._registration_id = None
        self._host_api = None
        self._explicit_host_api = False
        self._accepted_callbacks = frozenset()
        self._cep_mode = False
        self._cep_v2_state_active = False
        self._cep_v2_proactive_active = False
        self._cep_v2_state_token = ""
        self._tier0_readonly_mode = False
        self._cep_context_token = ""
        self._cep_event_tokens.clear()
        self._cep_gateway_token = ""
        self._cep_ui_card_token = ""
        room_hint_unreg = self._room_hint_unreg_name or "unregister_room_hint_listener"
        self._room_hint_unreg_name = ""

        unregistered_any = was_tier0

        # 1. Cleanly unregister CEP v1/v2 hooks (zero residual state on host)
        if caps is not None:
            if cep_v2_state_active:
                clr_state = caps.get("clear_external_state")
                if clr_state is not None:
                    clr_kwargs = clr_state.filter_kwargs({"token": cep_v2_state_tok} if cep_v2_state_tok else {})
                    if not clr_state.missing_required(2, clr_kwargs):
                        try:
                            res_clr = clr_state.call("map", "location", **clr_kwargs)
                            discard_awaitable(res_clr)
                            unregistered_any = True
                        except Exception as exc:
                            diagnostics.logger.debug("clear_external_state error ignored: %s", type(exc).__name__)
            if cep_ctx_tok:
                unreg_ctx = caps.get("unregister_context_provider")
                if unreg_ctx is not None and unreg_ctx.can_call(cep_ctx_tok):
                    try:
                        unregistered_any = bool(unreg_ctx.call(cep_ctx_tok)) or unregistered_any
                    except Exception as exc:
                        diagnostics.logger.debug("unregister_context_provider error ignored: %s", type(exc).__name__)
            if cep_ev_tokens:
                unsub_ev = caps.get("unsubscribe_event")
                if unsub_ev is not None:
                    for _topic, ev_tok in cep_ev_tokens:
                        if unsub_ev.can_call(ev_tok):
                            try:
                                unregistered_any = bool(unsub_ev.call(ev_tok)) or unregistered_any
                            except Exception as exc:
                                diagnostics.logger.debug("unsubscribe_event error ignored: %s", type(exc).__name__)
            if cep_gw_tok:
                unreg_gw = caps.get("unregister_gateway_extension")
                if unreg_gw is not None and unreg_gw.can_call(cep_gw_tok):
                    try:
                        unregistered_any = bool(unreg_gw.call(cep_gw_tok)) or unregistered_any
                    except Exception as exc:
                        diagnostics.logger.debug("unregister_gateway_extension error ignored: %s", type(exc).__name__)
            if cep_card_tok:
                unreg_card = caps.get("unregister_ui_extension_card")
                if unreg_card is not None and unreg_card.can_call(cep_card_tok):
                    try:
                        unregistered_any = bool(unreg_card.call(cep_card_tok)) or unregistered_any
                    except Exception as exc:
                        diagnostics.logger.debug("unregister_ui_extension_card error ignored: %s", type(exc).__name__)

        # 2. Cleanly unregister legacy secondary listeners & WorldProvider
        for token_attr, unreg_name in (
            ("_sleep_listener_token", "unregister_sleep_state_listener"),
            ("_room_hint_listener_token", room_hint_unreg),
        ):
            token = getattr(self, token_attr, "")
            setattr(self, token_attr, "")
            unreg_listener = caps.get(unreg_name) if (caps is not None and token) else None
            if unreg_listener is not None and unreg_listener.can_call(token):
                try:
                    unreg_listener.call(token)
                except Exception as exc:
                    diagnostics.logger.debug("%s error ignored: %s", unreg_name, type(exc).__name__)
        unreg = caps.get("unregister_world_provider") if (caps is not None and reg_id) else None
        self._caps = None
        if unreg is not None and unreg.can_call(reg_id):
            try:
                unregistered_any = bool(unreg.call(reg_id)) or unregistered_any
            except Exception as exc:
                diagnostics.logger.debug("unregister_world_provider error ignored: %s", type(exc).__name__)
        if isinstance(api, ExtensionWindow):
            unregistered_any = api.close() or unregistered_any
        return unregistered_any

    async def aclose(self) -> bool:
        """Async teardown for ``terminate()``: unregisters all hooks and closes proxy sessions."""
        mount = self._gateway_mount
        res = self.unregister(_close_mount=False)
        if mount is not None:
            await mount.aclose()
        return res

    # ------------------------------------------------- Callback (A): Location
    @staticmethod
    def _extract_scope_and_role(
        request: Any = None,
        *,
        scope: str | None = None,
    ) -> tuple[str, str | None]:
        """Extract ``(scope_kind, role_id)`` across CEP v1 kwargs, flat dicts, and V2 context objects."""
        req: dict[str, Any] = dict(request) if isinstance(request, Mapping) else {}

        def _unwrap_scope(val: Any) -> str:
            if val is None:
                return ""
            inner = getattr(val, "value", val)
            text = str(inner or "").strip().lower()
            if not text:
                return ""
            if "group" in text:
                return "group"
            if "private" in text or "direct" in text or "friend" in text:
                return "private"
            return text

        resolved_scope = _unwrap_scope(scope)
        if not resolved_scope:
            resolved_scope = _unwrap_scope(req.get("scope_kind")) or _unwrap_scope(req.get("scope"))
        if not resolved_scope:
            ctx_obj = req.get("context") if req else request
            if ctx_obj is not None and not isinstance(ctx_obj, Mapping):
                ctx_scope = getattr(ctx_obj, "scope", None)
                resolved_scope = (
                    _unwrap_scope(getattr(ctx_scope, "kind", None))
                    or _unwrap_scope(ctx_scope)
                    or _unwrap_scope(getattr(ctx_obj, "scope_kind", None))
                )
        if not resolved_scope:
            ck = str(req.get("context_key") or "").strip().lower()
            if ck.startswith("group:"):
                resolved_scope = "group"
        scope_kind = "group" if resolved_scope == "group" else "private"

        role_id_str = str(req.get("role_id") or "").strip()
        if not role_id_str:
            ctx_obj = req.get("context") if req else request
            if ctx_obj is not None and not isinstance(ctx_obj, Mapping):
                rb = getattr(ctx_obj, "role_binding", None)
                role_ref = getattr(rb, "role", None) if rb is not None else None
                cand = (
                    getattr(role_ref, "subject_id", None)
                    or getattr(role_ref, "role_id", None)
                    or getattr(role_ref, "id", None)
                    or ""
                )
                role_id_str = str(cand or "").strip()
        return scope_kind, (role_id_str or None)

    @staticmethod
    def _filter_prompt_context_for_scope(prompt_ctx: Mapping[str, Any], *, is_group: bool) -> dict[str, Any]:
        if not is_group:
            return dict(prompt_ctx)
        return {
            k: v
            for k, v in prompt_ctx.items()
            if k in _GROUP_ALLOWED_PROMPT_KEYS and k not in _GROUP_FORBIDDEN_CONTEXT_KEYS
        }

    @staticmethod
    def _build_compact_location_summary(
        *,
        snap: Any,
        local_time_paren: str,
        w_cond: str,
        w_temp: float,
        transit_out: Mapping[str, Any] | None,
        is_group: bool,
    ) -> str:
        """Build a concise one-line Chinese spatial summary (strictly group-safe)."""
        temp_s = f"{int(round(w_temp))}°C"
        loc_parts = [p for p in (snap.city, snap.place_name) if p]
        loc_str = "·".join(dict.fromkeys(loc_parts)) if loc_parts else (snap.place_name or "当前世界")
        if transit_out is not None:
            from_n = str(transit_out.get("from_place_name") or snap.place_name or "").strip()
            to_n = str(transit_out.get("to_place_name") or "").strip()
            m_lbl = str(transit_out.get("mode_label") or "出行").strip()
            eta = transit_out.get("eta_minutes")
            prog = transit_out.get("progress_pct")
            eta_s = f"约{eta}分钟" if eta is not None else ""
            prog_s = f"{prog}%" if prog is not None else ""
            detail = " ".join(x for x in (eta_s, prog_s) if x)
            base = f"正从{from_n}{m_lbl}前往{to_n}" + (f"（{detail}）" if detail else "")
            line = f"{base}，{w_cond} {temp_s}"
        else:
            room_part = f"（{snap.room_name}）" if snap.room_name else ""
            act_part = f"，{_truncate_chars(snap.activity, 18)}" if snap.activity else ""
            time_part = f"，{local_time_paren}" if local_time_paren else ""
            line = f"在{loc_str}{room_part}{time_part}，{w_cond} {temp_s}{act_part}"
        if not is_group:
            priv_bits: list[str] = []
            if bool(snap.co_present):
                priv_bits.append("与你同在")
            if isinstance(snap.distance_arc, Mapping):
                dk = snap.distance_arc.get("distance_km")
                if isinstance(dk, (int, float)):
                    priv_bits.append(f"相距{round(float(dk), 1)}km")
            if priv_bits:
                line = f"{line}（{'，'.join(priv_bits)}）"
        return _truncate_chars(line, 110)

    def _compute_location_state(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        prompt_max_tokens: int = 120,
    ) -> dict[str, Any]:
        scope_kind, role_id = self._extract_scope_and_role(request, scope=scope)
        is_group = scope_kind == "group"

        _, world, presence, place = self.service.resolve_active_context(role_id=role_id)
        snap = self.service._build_snapshot_sync(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope_kind,
        )
        time_info = get_local_time_info(snap.timezone)
        local_time_paren = str(time_info["local_time_paren"])

        w_cond = str(snap.weather.get("condition") or "晴朗")
        w_temp = round(float(snap.weather.get("temperature_c", 15.0)), 1)
        fresh_presence_slice = (
            presence.last_slice_text
            if (
                presence.last_slice_text
                and is_ambient_slice_fresh(
                    presence.last_slice_at,
                    effective_tz=snap.timezone,
                    current_solar_phase=snap.solar_phase,
                )
            )
            else ""
        )
        fresh_log_slice = ""
        if not fresh_presence_slice and snap.place_logs:
            top_log = snap.place_logs[0]
            if top_log.get("slice_text") and is_ambient_slice_fresh(
                top_log.get("arrived_at"),
                effective_tz=snap.timezone,
                current_solar_phase=snap.solar_phase,
            ):
                fresh_log_slice = str(top_log.get("slice_text") or "")
        recent_slice = fresh_presence_slice or fresh_log_slice

        transit_out: dict[str, Any] | None = None
        if snap.status == "commuting" and isinstance(snap.transit, dict):
            raw_prog = float(snap.transit.get("progress", 0.0) or 0.0)
            prog_pct = max(0, min(100, int(round(raw_prog * 100.0))))
            from_name = str(snap.transit.get("from_place_name") or snap.place_name or "")
            phase_label = str(snap.transit.get("phase_label") or "")
            if not phase_label:
                t_m = str(snap.transit.get("mode") or "walk").lower()
                if t_m == "flight":
                    phase_label = "登机起飞" if raw_prog < 0.12 else ("准备降落" if raw_prog > 0.88 else "巡航中")
                else:
                    phase_label = "行进中"
            transit_out = {
                "mode": snap.transit.get("mode", "walk"),
                "mode_label": snap.transit.get("mode_label", "步行"),
                "from_place_id": snap.transit.get("from_place_id", ""),
                "from_place_name": from_name,
                "to_place_id": snap.transit.get("to_place_id", ""),
                "to_place_name": snap.transit.get("to_place_name", ""),
                "progress": raw_prog,
                "progress_pct": prog_pct,
                "eta_minutes": snap.transit.get("eta_minutes", 1),
                "eta_at": snap.transit.get("eta_at", ""),
                "transit_phase": str(snap.transit.get("transit_phase") or ("cruise" if snap.transit.get("mode") == "flight" else "en_route")),
                "phase_label": phase_label,
                "realism_level": snap.transit.get("realism_level", 1),
                "is_multi_day": bool(snap.transit.get("is_multi_day", False)),
                "current_day": int(snap.transit.get("current_day", 1) or 1),
                "total_days": int(snap.transit.get("total_days", 1) or 1),
                "journey_progress_label": str(snap.transit.get("journey_progress_label") or ""),
            }

        all_places = self.service.storage.list_places(world.world_id)
        discovered_ids = resolve_discovered_place_ids(
            all_places,
            existing_ids=world.discovered_place_ids,
            current_place_id=place.place_id,
        )
        undiscovered_count = sum(
            1
            for p in all_places
            if not is_place_discovered(
                p,
                world_familiarity=world.world_familiarity,
                discovered_place_ids=discovered_ids,
            )
        )
        anti_spoiler_hint = build_anti_spoiler_hint(
            world.world_familiarity,
            undiscovered_count=undiscovered_count,
        )

        indoor_space = (
            self.service.storage.get_indoor_space(place.indoor_space_id)
            if place.indoor_space_id
            else None
        )
        active_room = (
            indoor_space.find_room(snap.room_id)
            if indoor_space is not None and snap.room_id
            else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
        )
        recent_change_getter = getattr(self.service, "get_recent_room_change", None)
        recent_room_change = (
            str(recent_change_getter(world.role_id, world.world_id) or "")
            if callable(recent_change_getter)
            else ""
        )

        tz_mode = self.service._effective_timezone_mode()
        past_visit_getter = getattr(self.service, "get_cached_past_visit_hint", None)
        past_visit_hint = (
            ""
            if is_group
            else (
                str(
                    past_visit_getter(
                        role_id=world.role_id,
                        world_id=world.world_id,
                        place_id=place.place_id,
                        scope_kind=scope_kind,
                    )
                    or ""
                )
                if callable(past_visit_getter)
                else ""
            )
        )
        prompt_raw = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label=local_time_paren,
            indoor_space=indoor_space if transit_out is None else None,
            active_room=active_room if transit_out is None else None,
            nearby_places=all_places,
            recent_room_change=recent_room_change,
            recent_slice=recent_slice,
            transit_out=transit_out,
            world_familiarity=world.world_familiarity,
            scope_kind=scope_kind,
            timezone_mode=tz_mode,
            past_visit=past_visit_hint,
            world_canon=getattr(world, "world_canon", None),
            user_home=None if is_group else self.service._user_home_dict(),
            max_tokens=prompt_max_tokens,
        )
        prompt_ctx = self._filter_prompt_context_for_scope(
            compact_prompt_context(prompt_raw, max_tokens=prompt_max_tokens),
            is_group=is_group,
        )
        compact_summary = self._build_compact_location_summary(
            snap=snap,
            local_time_paren=local_time_paren,
            w_cond=w_cond,
            w_temp=w_temp,
            transit_out=transit_out,
            is_group=is_group,
        )
        visual_brief = build_scene_visual_brief_text(
            snap=snap,
            place=place,
            indoor_space=indoor_space,
            active_room=active_room,
            max_chars=80,
        ) or _truncate_chars(f"{snap.city}{snap.place_name}，{w_cond}", 80)

        return {
            "scope_kind": scope_kind,
            "is_group": is_group,
            "world": world,
            "snap": snap,
            "place": place,
            "local_time_paren": local_time_paren,
            "w_cond": w_cond,
            "w_temp": w_temp,
            "recent_slice": recent_slice,
            "transit_out": transit_out,
            "discovered_ids": discovered_ids,
            "anti_spoiler_hint": anti_spoiler_hint,
            "prompt_ctx": prompt_ctx,
            "summary": compact_summary,
            "visual_brief": visual_brief,
        }

    @staticmethod
    def _quantize_light_bucket(solar_phase: str, local_time_paren: str = "") -> str:
        """Quantize minute-level time into 6 stable light buckets (prevents per-minute KV-Cache churn)."""
        sp = str(solar_phase or "").strip().lower()
        if sp in ("dawn", "sunrise"):
            return "dawn"
        if sp in ("dusk", "sunset", "golden_hour", "twilight"):
            return "dusk"
        if sp in ("night", "midnight"):
            return "night"
        m = re.search(r"(\d{1,2}):\d{2}", str(local_time_paren or ""))
        if m:
            try:
                hr = int(m.group(1))
                if 5 <= hr < 8:
                    return "dawn"
                if 8 <= hr < 11:
                    return "morning"
                if 11 <= hr < 14:
                    return "noon"
                if 14 <= hr < 17:
                    return "afternoon"
                if 17 <= hr < 20:
                    return "dusk"
                return "night"
            except ValueError:
                pass
        return "day" if sp else "afternoon"

    def _collect_room_anchor_note(self, world_id: str, place_id: str, room_name: str, role_id: str) -> str:
        """TOP 1: Return a compact <=12-token passive room-object memory cue (0 LLM calls, private-only)."""
        if not world_id or not place_id:
            return ""
        try:
            mems = self.service.storage.list_place_memories(
                world_id,
                place_id=place_id,
                include_private=True,
                limit=8,
                role_id=role_id or None,
            )
        except Exception:
            return ""
        rlow = str(room_name or "").strip().lower()
        for mem in mems or []:
            md = mem.metadata if isinstance(mem.metadata, dict) else {}
            anchor = str(md.get("geo_anchor_item") or md.get("anchor_item") or md.get("furniture") or "").strip()
            if not anchor:
                continue
            m_room = str(md.get("geo_room_name") or md.get("room_name") or "").strip().lower()
            if rlow and m_room and m_room != rlow:
                continue
            label = str(mem.title or mem.content or "").strip()
            label = " ".join(label.split())
            if label:
                return _truncate_chars(f"{anchor}:{label}", 20)
        return ""

    def _get_cep_context(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        """TOP 2: Compact CEP v1 Resonance ContextProvider (strictly <= 95 tokens, KV-Cache safe, strict group privacy)."""
        if not self._is_enabled_fn():
            return None
        state = self._compute_location_state(request, scope=scope, prompt_max_tokens=68)
        is_group = bool(state.get("is_group", False))
        snap = state["snap"]
        world = state["world"]
        place = state["place"]
        light_bucket = self._quantize_light_bucket(snap.solar_phase, state.get("local_time_paren", ""))

        # Quantize summary & prompt_ctx to remove minute-level HH:MM jitter while preserving rich spatial cues.
        raw_summary = str(state["summary"] or "")
        quantized_summary = re.sub(
            r"\b\d{1,2}:\d{2}(?:\s*[（(][^）)]{1,16}[）)])?",
            light_bucket,
            raw_summary,
        )
        quantized_summary = re.sub(
            r"\s*[（(][^）)]*\d{1,2}:\d{2}[^）)]*[）)]",
            f"({light_bucket})",
            quantized_summary,
        )
        summary = _truncate_chars(quantized_summary, 54)
        prompt_ctx = dict(state["prompt_ctx"])
        prompt_ctx.pop("local_time", None)
        prompt_ctx["light"] = light_bucket

        # Event-driven TTL delta slot (omitted completely when idle -> 0 extra tokens)
        if not is_group:
            delta_text = ""
            act_fn = getattr(self.service, "_active_spatial_activity", None)
            active_act = act_fn(world.role_id, world.world_id) if callable(act_fn) else None
            recent_rc = str(prompt_ctx.pop("recent_room_change", "") or "").strip()
            if recent_rc:
                delta_text = _truncate_chars(recent_rc, 24)
            else:
                if isinstance(active_act, Mapping) and active_act.get("active"):
                    src_tag = str(active_act.get("source") or "").strip()
                    act_lbl = str(active_act.get("label") or active_act.get("activity") or src_tag).strip()
                    if act_lbl:
                        delta_text = _truncate_chars(act_lbl, 24)
            if delta_text:
                prompt_ctx["delta"] = delta_text

            # Dual-city weather contrast cue when |ΔT| >= 8°C (private-only)
            care = (active_act or {}).get("weather_care")
            if isinstance(care, Mapping):
                t_delta = care.get("delta_temperature_c")
                if isinstance(t_delta, (int, float)) and abs(float(t_delta)) >= 8.0:
                    u_cond = str(care.get("user_weather_label") or "").strip()
                    u_temp = care.get("user_temperature_c")
                    if u_cond and isinstance(u_temp, (int, float)):
                        prompt_ctx["wx_gap"] = _truncate_chars(f"{u_cond} {int(round(float(u_temp)))}°C", 14)

            # TOP 1 passive furniture-anchored episodic memory hint (private-only, <=12 tok)
            if state.get("transit_out") is None:
                anchor_note = self._collect_room_anchor_note(
                    world.world_id, place.place_id, str(prompt_ctx.get("room") or snap.room_name or ""), world.role_id
                )
                if anchor_note:
                    prompt_ctx["anchor_note"] = anchor_note
        else:
            for priv_k in ("delta", "wx_gap", "anchor_note", "recent_room_change", "past_visit"):
                prompt_ctx.pop(priv_k, None)

        out = {"summary": summary, "prompt_context": prompt_ctx}
        budget = 95
        if estimate_compact_tokens(out) > budget:
            drop_order = (
                "nearby",
                "rooms",
                "furniture",
                "familiarity",
                "timezone_mode",
                "scenery",
                "room_atmosphere",
                "recent_slice",
                "anchor_note",
                "past_visit",
                "wx_gap",
                "user_weather",
                "user_city",
                "user_live_context",
                "user_home",
                "distance_km",
                "distance_to_user_km",
                "timezone_diff_hours",
                "tz_diff_h",
                "delta",
                "co_present",
                "activity",
                "status",
                "weather",
                "light",
                "room",
            )
            for drop_k in drop_order:
                if estimate_compact_tokens(out) <= budget:
                    break
                if drop_k in prompt_ctx:
                    prompt_ctx.pop(drop_k, None)
            if estimate_compact_tokens(out) > budget:
                for lim in (42, 32, 24, 18):
                    out["summary"] = _truncate_chars(summary, lim)
                    if estimate_compact_tokens(out) <= budget:
                        break
            if estimate_compact_tokens(out) > budget:
                for k in list(prompt_ctx.keys()):
                    if k not in ("place", "city"):
                        prompt_ctx.pop(k, None)
                    if estimate_compact_tokens(out) <= budget:
                        break
        return out

    def _build_cep_globe_telemetry_projection(
        self,
        *,
        scope_kind: str,
        role_id: str,
        skip_host_reentry: bool = True,
    ) -> dict[str, Any]:
        is_group = scope_kind == "group"
        rid, world, presence, place = self.service.resolve_active_context(role_id=role_id)
        snap = self.service._build_snapshot_sync(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope_kind,
            skip_host_reentry=skip_host_reentry,
        )
        time_info = get_local_time_info(snap.timezone)
        w = snap.weather if isinstance(snap.weather, Mapping) else {}
        w_code = str(w.get("code") or "clear")[:24]
        w_cond = str(w.get("condition") or "晴朗")[:24]
        w_temp = w.get("temperature_c")
        w_label = (
            f"{w_cond} {int(round(float(w_temp)))}°C"
            if isinstance(w_temp, (int, float))
            else w_cond
        )
        active_room = None
        if not is_group and snap.room_id and snap.status not in ("commuting", "in_transit"):
            try:
                in_sp = self.service._resolve_indoor_for_place(world.world_id, place)
                if in_sp is not None:
                    for rm in getattr(in_sp, "rooms", ()) or ():
                        if getattr(rm, "room_id", None) == snap.room_id:
                            active_room = rm
                            break
            except Exception:
                active_room = None

        sub_label = (
            ""
            if (is_group or snap.status in ("commuting", "in_transit"))
            else _truncate_chars(snap.room_name or "", 32)
        )
        space_category = "" if is_group else self._resolve_cep_space_category(snap, active_room, place)
        action_route = (
            "view=indoor"
            if (
                not is_group
                and snap.status not in ("commuting", "in_transit")
                and snap.indoor_or_outdoor == "indoor"
                and snap.has_indoor_floorplan
            )
            else "view=map"
        )
        primary: dict[str, Any] = {
            "label": _truncate_chars(snap.place_name or snap.city or world.name, 48),
            "sub_label": sub_label,
            "space_category": space_category,
            "action_route": action_route,
            "city": _truncate_chars(snap.city or "", 48),
            "region": _truncate_chars(snap.region or snap.city or world.name, 48),
            "lat": round(float(place.lat or 0.0), 4),
            "lon": round(float(place.lng or 0.0), 4),
            "tz": str(snap.timezone or "UTC")[:48],
            "weather": w_label,
            "weather_code": w_code,
            "weather_label": w_label,
            "weather_condition": w_cond,
            "temperature_c": round(float(w_temp), 1) if isinstance(w_temp, (int, float)) else None,
            "weather_source": str(w.get("source") or "")[:32],
            "local_time": str(time_info.get("hhmm") or snap.local_time_label or "")[:16],
            "solar_phase": str(snap.solar_phase or "day")[:16],
            "status_label": _truncate_chars(snap.activity or snap.status_line or "", 48),
        }

        companion_peer: dict[str, Any] | None = None
        arc_doc: dict[str, Any] = {"distance_km": None, "same_city": False, "active": False, "progress": None, "mode_label": ""}
        if not is_group and isinstance(snap.distance_arc, Mapping):
            arc = snap.distance_arc
            dist_km = arc.get("distance_km")
            tz_diff = arc.get("timezone_diff_hours")
            u_lat = arc.get("user_lat")
            u_lng = arc.get("user_lng")
            u_city = str(arc.get("user_city") or "").strip()
            u_wx = arc.get("user_weather") if isinstance(arc.get("user_weather"), Mapping) else {}
            same_city = bool(
                snap.co_present
                or (isinstance(dist_km, (int, float)) and float(dist_km) <= 25.0)
                or (u_city and snap.city and u_city.lower() == snap.city.lower())
            )
            if isinstance(u_lat, (int, float)) and isinstance(u_lng, (int, float)):
                u_tz = str(arc.get("user_timezone") or "")
                u_time = str(get_local_time_info(u_tz).get("hhmm") or "") if u_tz else ""
                companion_peer = {
                    "label": "你",
                    "region": _truncate_chars(u_city or "你的城市", 48),
                    "lat": round(float(u_lat), 4),
                    "lon": round(float(u_lng), 4),
                    "local_time": u_time[:16],
                    "weather_code": str(u_wx.get("code") or "")[:24],
                    "co_present": bool(snap.co_present),
                    "distance_km": round(float(dist_km), 1) if isinstance(dist_km, (int, float)) else None,
                    "tz_diff_hours": round(float(tz_diff), 1) if isinstance(tz_diff, (int, float)) else None,
                }
            arc_doc = {
                "distance_km": round(float(dist_km), 1) if isinstance(dist_km, (int, float)) else None,
                "same_city": same_city,
                "active": bool(companion_peer is not None or snap.status == "commuting"),
                "progress": (
                    round(float(snap.transit.get("progress", 0.0) or 0.0), 3)
                    if snap.status == "commuting" and isinstance(snap.transit, Mapping)
                    else None
                ),
                "mode_label": (
                    _truncate_chars(str(snap.transit.get("mode_label") or ""), 24)
                    if snap.status == "commuting" and isinstance(snap.transit, Mapping)
                    else ""
                ),
            }

        waypoints: list[dict[str, Any]] = []
        seen_wp: set[tuple[float, float]] = {(primary["lat"], primary["lon"])}
        try:
            for p in self.service.storage.list_places(world.world_id):
                plat = round(float(p.lat or 0.0), 4)
                plon = round(float(p.lng or 0.0), 4)
                if (plat == 0.0 and plon == 0.0) or (plat, plon) in seen_wp:
                    continue
                seen_wp.add((plat, plon))
                waypoints.append({"lat": plat, "lon": plon, "label": _truncate_chars(p.name or p.city or "", 48)})
                if len(waypoints) >= 6:
                    break
        except Exception:
            pass

        return {
            "provider_id": PLUGIN_ID,
            "updated_at": utc_now_iso(),
            "primary": primary,
            "companion_peer": companion_peer,
            "arc": arc_doc,
            "waypoints": waypoints,
        }

    def _schedule_globe_telemetry_refresh(self, scope_kind: str, role_id: str) -> None:
        """Refresh cached globe telemetry asynchronously off the 1.5s CEP hot path."""
        key = (scope_kind, role_id)
        existing = self._globe_refresh_tasks.get(key)
        if existing is not None and not existing.done():
            return

        async def _refresh() -> None:
            try:
                proj = await asyncio.to_thread(
                    self._build_cep_globe_telemetry_projection,
                    scope_kind=scope_kind,
                    role_id=role_id,
                    skip_host_reentry=True,
                )
                cur_rev = int(getattr(self.service, "_state_revision", 0) or 0)
                self._globe_telemetry_cache[key] = (time.monotonic(), cur_rev, proj)
            except Exception as exc:
                diagnostics.logger.debug("Async globe telemetry cache refresh skipped: %s", type(exc).__name__)
            finally:
                self._globe_refresh_tasks.pop(key, None)

        loop = getattr(self.service, "_main_event_loop", None)
        try:
            running = asyncio.get_running_loop()
            task = running.create_task(_refresh())
            self._globe_refresh_tasks[key] = task
        except RuntimeError:
            if loop is not None and not loop.is_closed() and loop.is_running():
                def _spawn() -> None:
                    if key not in self._globe_refresh_tasks:
                        self._globe_refresh_tasks[key] = loop.create_task(_refresh())
                try:
                    loop.call_soon_threadsafe(_spawn)
                except RuntimeError:
                    pass

    def _get_cep_globe_telemetry(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        """Contract B: O(1) non-blocking telemetry projection for 3D Voxel Globe (0 host SQLite re-entry)."""
        if not self._is_enabled_fn():
            return None
        scope_kind, role_id = self._extract_scope_and_role(request, scope=scope)
        key = (scope_kind, role_id)
        now = time.monotonic()
        main_loop = getattr(self.service, "_main_event_loop", None)
        has_live_loop = bool(main_loop is not None and not main_loop.is_closed() and main_loop.is_running())
        if not has_live_loop:
            try:
                asyncio.get_running_loop()
                has_live_loop = True
            except RuntimeError:
                has_live_loop = False
        cur_rev = int(getattr(self.service, "_state_revision", 0) or 0)
        cached = self._globe_telemetry_cache.get(key)
        if has_live_loop and cached is not None:
            cached_at, cached_rev, payload = cached
            if (now - cached_at) > self._globe_telemetry_ttl_s or cached_rev != cur_rev:
                self._schedule_globe_telemetry_refresh(scope_kind, role_id)
            return copy.deepcopy(payload)
        # Cold miss (or sync unit test without running loop): build fast projection with skip_host_reentry=True
        proj = self._build_cep_globe_telemetry_projection(
            scope_kind=scope_kind,
            role_id=role_id,
            skip_host_reentry=True,
        )
        if has_live_loop:
            self._globe_telemetry_cache[key] = (now, cur_rev, proj)
        return copy.deepcopy(proj)

    @staticmethod
    def _resolve_cep_space_category(snap: Any, active_room: Any, place: Any) -> str:
        """Map live snapshot/room/place onto the 12-item neutral CEP v1 ``space_category`` enum."""
        status = str(getattr(snap, "status", "") or "").strip().lower()
        if status in ("commuting", "in_transit"):
            return "commute"

        room_kind_map = {
            "bedroom": "bedroom",
            "master_bedroom": "bedroom",
            "guest_bedroom": "bedroom",
            "sleep": "bedroom",
            "living": "living_room",
            "living_room": "living_room",
            "lounge": "living_room",
            "tea": "living_room",
            "hallway": "living_room",
            "parlor": "living_room",
            "kitchen": "kitchen",
            "dining": "kitchen",
            "dining_room": "kitchen",
            "pantry": "kitchen",
            "study": "study",
            "office": "study",
            "library": "study",
            "atelier": "study",
            "alchemy": "study",
            "observatory": "study",
            "studio": "study",
            "balcony": "balcony",
            "terrace": "balcony",
            "veranda": "balcony",
            "rooftop": "balcony",
            "bathroom": "bathroom",
            "bath": "bathroom",
            "washroom": "bathroom",
            "music": "music",
            "piano": "music",
            "piano_room": "music",
            "music_room": "music",
            "rehearsal": "music",
            "courtyard": "yard",
            "garden": "yard",
            "yard": "yard",
            "patio": "yard",
            "cafe": "cafe",
            "teahouse": "cafe",
            "coffee": "cafe",
        }
        if active_room is not None or getattr(snap, "room_id", None):
            rk = str(getattr(active_room, "kind", "") or "").strip().lower()
            if rk in room_kind_map:
                return room_kind_map[rk]
            rid_tok = str(getattr(snap, "room_id", "") or getattr(active_room, "room_id", "") or "").strip().lower()
            if rid_tok in room_kind_map:
                return room_kind_map[rid_tok]
            for key, cat in (
                ("piano", "music"),
                ("music", "music"),
                ("bed", "bedroom"),
                ("living", "living_room"),
                ("kitchen", "kitchen"),
                ("dining", "kitchen"),
                ("study", "study"),
                ("library", "study"),
                ("office", "study"),
                ("balcony", "balcony"),
                ("bath", "bathroom"),
                ("yard", "yard"),
                ("garden", "yard"),
                ("courtyard", "yard"),
                ("cafe", "cafe"),
            ):
                if key in rid_tok:
                    return cat
            if getattr(snap, "indoor_or_outdoor", "") == "indoor":
                return "other"

        place_kind = str(getattr(place, "kind", "") or getattr(snap, "place_kind", "") or "").strip().lower()
        place_kind_map = {
            "cafe": "cafe",
            "coffee": "cafe",
            "teahouse": "cafe",
            "bakery": "cafe",
            "restaurant": "cafe",
            "bistro": "cafe",
            "concert": "music",
            "music": "music",
            "opera": "music",
            "theater": "music",
            "conservatory": "music",
            "park": "yard",
            "garden": "yard",
            "yard": "yard",
            "courtyard": "yard",
            "plaza": "yard",
            "library": "study",
            "school": "study",
            "campus": "study",
            "university": "study",
            "museum": "study",
            "bookstore": "study",
            "office": "study",
            "studio": "study",
            "home": "living_room",
            "apartment": "living_room",
            "residence": "living_room",
            "cottage": "living_room",
            "house": "living_room",
        }
        if place_kind in place_kind_map:
            return place_kind_map[place_kind]
        return "outing"

    @staticmethod
    def _should_suppress_visual_brief(request: Any) -> bool:
        """Return True for image.edit / cosplay / reference-edit intents so indoor furniture never pollutes them."""
        if request is None:
            return False
        values: list[str] = []
        fields = ("action", "purpose", "intent", "task_kind", "mode", "operation", "kind", "tool_name", "scene_kind")
        if isinstance(request, Mapping):
            for key in fields:
                v = request.get(key)
                if v is not None:
                    values.append(str(v))
            tags = request.get("tags") or request.get("exclude_actions")
            if isinstance(tags, (list, tuple, set)):
                values.extend(str(t) for t in tags)
            if request.get("skip_location_background") or request.get("is_cosplay") or request.get("is_image_edit"):
                return True
        else:
            for key in fields:
                v = getattr(request, key, None)
                if v is not None:
                    values.append(str(v))
            if (
                getattr(request, "skip_location_background", False)
                or getattr(request, "is_cosplay", False)
                or getattr(request, "is_image_edit", False)
            ):
                return True
        for raw in values:
            tok = raw.strip().lower()
            if not tok:
                continue
            if tok in _VISUAL_BRIEF_EXCLUDED_INTENTS:
                return True
            if "cosplay" in tok or "image.edit" in tok or "image_edit" in tok or "outfit_swap" in tok:
                return True
        return False

    def _get_cep_visual_brief(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        """Compact CEP v1/v2 ``get_visual_brief`` callback (strictly skipped for image.edit & cosplay)."""
        if not self._is_enabled_fn():
            return None
        if self._should_suppress_visual_brief(request):
            return None
        res = self.get_scene_visual_brief(request, scope=scope)
        if not isinstance(res, Mapping):
            return None
        brief = _truncate_chars(str(res.get("brief") or res.get("summary") or "").strip(), 80)
        if not brief:
            brief = _truncate_chars(str(res.get("place_name") or "当前场景"), 80)
        return {
            "summary": brief,
            "usage_hints": ["daily_selfie", "chat_ambient"],
            "exclude_actions": ["image.edit", "cosplay"],
        }

    def get_live_location(
        self,
        request: Mapping[str, Any] | None = None,
        *,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        """Return ``companion.world-location.v1`` Single-Source-of-Truth location snapshot."""
        if not self._is_enabled_fn():
            return None
        state = self._compute_location_state(request, scope=scope, prompt_max_tokens=120)
        is_group = state["is_group"]
        world = state["world"]
        snap = state["snap"]
        w_cond = state["w_cond"]
        w_temp = state["w_temp"]

        payload: dict[str, Any] = {
            "schema": LOCATION_SCHEMA,
            "summary": state["summary"],
            "visual_brief": state["visual_brief"],
            "world_id": snap.world_id,
            "world_mode": snap.world_mode,
            "place_id": snap.place_id,
            "place_name": snap.place_name,
            "place_kind": snap.place_kind,
            "indoor_or_outdoor": snap.indoor_or_outdoor,
            "floor_id": snap.floor_id,
            "floor_label": snap.floor_label,
            "room_id": snap.room_id,
            "room_name": snap.room_name,
            "city": snap.city,
            "region": snap.region,
            "latitude": snap.latitude,
            "longitude": snap.longitude,
            "timezone": snap.timezone,
            "timezone_mode": self.service._effective_timezone_mode(),
            "local_time": state["local_time_paren"],
            "weather": {
                "condition": w_cond,
                "code": str(snap.weather.get("code") or "clear"),
                "temperature_c": w_temp,
                "humidity_pct": int(snap.weather.get("humidity_pct", 60)),
                "solar_phase": snap.solar_phase,
            },
            "status": snap.status,
            "activity": snap.activity,
            "transit": state["transit_out"],
            "queued_next_place_id": snap.queued_next_place_id,
            "queued_next_place_name": snap.queued_next_place_name,
            "familiarity_label": snap.familiarity_label,
            "world_familiarity": world.world_familiarity,
            "world_familiarity_label": WORLD_FAMILIARITY_LABELS.get(world.world_familiarity, "大致熟知"),
            "discovered_place_ids": state["discovered_ids"],
            "anti_spoiler_hint": state["anti_spoiler_hint"],
            "recent_slice": state["recent_slice"],
            "prompt_context": state["prompt_ctx"],
        }

        # PRIVACY RED LINE: strip private user-relative fields in group scope!
        if not is_group:
            payload["co_present"] = bool(snap.co_present)
            if isinstance(snap.distance_arc, dict):
                payload["distance_to_user_km"] = snap.distance_arc.get("distance_km")
                payload["timezone_diff_hours"] = snap.distance_arc.get("timezone_diff_hours")
        else:
            for forbidden_k in _GROUP_FORBIDDEN_CONTEXT_KEYS:
                payload.pop(forbidden_k, None)

        return payload

    # ------------------------------------------ Callback (B): Planning Places
    def get_planning_places(self, request: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Return at most 15 places for ``companion_v2/agenda`` schedule planning."""
        if not self._is_enabled_fn():
            return []
        req = dict(request or {})
        role_id = str(req.get("role_id") or "") or None
        limit = max(1, min(15, int(req.get("limit") or 15)))
        _, world, _, _ = self.service.resolve_active_context(role_id=role_id)
        places = self.service.storage.list_places(world.world_id)
        return [
            {
                "place_id": p.place_id,
                "name": p.name,
                "city": p.city,
                "kind": p.kind,
                "summary": _truncate_chars(p.summary or p.subtitle, 60),
                "fog_state": p.fog_state,
            }
            for p in places[:limit]
        ]

    def get_task_model_route(
        self,
        kind: str = "image.prompt_authoring",
        *,
        user_id: str = "",
    ) -> dict[str, Any]:
        """Safely read private_companion's configured task model route (secret-free)."""
        api = self._available_api()
        route_kind = str(kind or "image.prompt_authoring").strip()
        if api is None:
            return {"connected": False, "kind": route_kind, "provider": "", "fallback": ""}
        resolver = probe_callable(api, "task_model_route")
        if resolver is None:
            return {"connected": bool(self.is_connected), "kind": route_kind, "provider": "", "fallback": ""}
        uid = str(user_id or "").strip()
        if not uid:
            try:
                snap = self.get_companion_snapshot()
                uid = str((snap or {}).get("user_id") or "").strip()
            except Exception:
                uid = ""
        if not resolver.can_call(uid, route_kind):
            return {"connected": bool(self.is_connected), "kind": route_kind, "provider": "", "fallback": ""}
        try:
            res = resolver.call(uid, route_kind)
            if isinstance(res, Mapping):
                return {
                    "connected": True,
                    "kind": route_kind,
                    "provider": str(res.get("provider") or "").strip(),
                    "fallback": str(res.get("fallback") or "").strip(),
                }
        except Exception as exc:
            diagnostics.logger.debug("private_companion task_model_route(%s) skipped: %s", route_kind, type(exc).__name__)
        return {"connected": bool(self.is_connected), "kind": route_kind, "provider": "", "fallback": ""}

    def push_mobile_event(
        self,
        event_type: str,
        data: Mapping[str, Any],
        *,
        user_id: str = "",
        namespace: str = "map",
    ) -> int:
        """Push live map state updates onto ``private_companion`` mobile ``/events/ws`` as ``ext.map.<event>``."""
        api = self._available_api()
        if api is None:
            return 0
        ev = str(event_type or "").strip().lower()
        if not ev or not isinstance(data, Mapping):
            return 0
        if isinstance(api, ExtensionWindow):
            callback = getattr(api, "push_extension_mobile_event", None)
            if not callable(callback):
                return 0
            target = self._window_target(
                role_id=str(data.get("role_id") or ""), user_id=user_id or str(data.get("scope_user_id") or ""),
            )
            if not target or "external_state.write" not in target["capabilities"]:
                return 0
            world_id = str(data.get("world_id") or "")
            if not world_id:
                return 0
            kind = {"photo_pinned": "album", "memory_added": "memory", "presence_changed": "presence",
                    "itinerary_updated": "schedule", "world_updated": "world"}.get(ev, "layout")
            notice = {
                "event_id": str(data.get("event_id") or uuid4().hex),
                "revision": int(data.get("revision") or self.service.current_state_revision()),
                "world_id": world_id, "role_id": target["role_id"], "scope": "private", "kind": kind,
            }
            result = callback(event_type="ext.map.map_changed", payload=notice,
                              role_id=target["role_id"], authorization_version=target["authorization_version"])
            return int(result.get("scheduled") or 0) if isinstance(result, Mapping) and result.get("ok") else 0
        caps = self._peer(api)
        pusher = caps.get("push_mobile_event") if caps is not None else None
        if pusher is None:
            raw_fn = getattr(api, "push_mobile_event", None)
            if not callable(raw_fn):
                return 0
        uid = str(user_id or data.get("scope_user_id") or "").strip()
        if not uid or uid == "*" or (user_id and data.get("scope_user_id") not in (None, "", user_id)):
            return 0
        payload = {
            k: data[k] for k in (
                "event_id", "revision", "world_id", "role_id", "place_id", "space_id", "layout_rev",
                "pin_id", "photo_id", "memory_id", "proposal_id", "kind", "decision",
            ) if k in data
        }
        try:
            if pusher is not None and pusher.can_call(uid, namespace, ev, payload):
                res = pusher.call(uid, namespace, ev, payload)
                return int(res or 0) if not inspect.isawaitable(res) else 0
            raw_fn = getattr(api, "push_mobile_event", None)
            if callable(raw_fn):
                res = raw_fn(uid, namespace, ev, payload)
                return int(res or 0) if not inspect.isawaitable(res) else 0
        except Exception as exc:
            diagnostics.logger.debug("push_mobile_event(%s, %s) skipped: %s", namespace, ev, type(exc).__name__)
        return 0

    async def notify_host_presence_interaction(self, **event: Any) -> bool:
        """One-way presence notification to ``private_companion`` via CEP v1 event bus.

        Strictly emits ``world.presence_changed`` (with legacy read-only callback
        fallback). NEVER writes back to ``push_role_state`` so ``private_companion``
        remains the single authoritative owner of ``role_state`` (zero dual-brain
        ping-pong loops!).
        """
        api = self._available_api()
        if api is None:
            return False
        if isinstance(api, ExtensionWindow):
            res = await asyncio.to_thread(
                self.sync_cep_v2_external_state, role_id=str(event.get("role_id") or ""),
                user_id=str(event.get("user_id") or ""), scope=str(event.get("scope") or "private"),
            )
            return res.get("ok") is True
        payload = {
            "plugin_id": PLUGIN_ID,
            **{k: v for k, v in event.items() if v is not None},
        }
        if "status" not in payload:
            act = str(payload.get("action") or "").strip().lower()
            if act in ("itinerary_departed", "routine_departed", "departed"):
                payload["status"] = "departed"
            elif act in ("itinerary_arrived", "arrived"):
                payload["status"] = "arrived"
            elif act in ("join", "co_present") or payload.get("co_present") is True:
                payload["status"] = "co_present"
            elif act in ("observe", "leave", "alone"):
                payload["status"] = "alone"
            else:
                payload["status"] = "idle"
        caps = self._peer(api)
        if caps is None:
            return False

        # Priority 1: CEP v1 generic extension bus event (zero custom host methods, zero write-back loop!)
        for emitter in caps.available(("emit_event", "emit_event_nowait")):
            if emitter.can_call("world.presence_changed", payload):
                try:
                    await settle_awaitable(emitter.call("world.presence_changed", payload), timeout=2.0)
                    return True
                except Exception as exc:
                    diagnostics.logger.debug("Host extension_bus %s('world.presence_changed') skipped: %s", emitter.name, type(exc).__name__)

        # Fallback: legacy read-only presence notification callbacks (NEVER push_role_state!)
        for pc in caps.available(("on_map_presence_changed", "notify_world_presence", "record_world_presence_event")):
            if not pc.can_call_with_payload(payload):
                diagnostics.logger.debug("Host presence notify %s declares incompatible params; skipped", pc.name)
                continue
            try:
                await settle_awaitable(pc.call_with_payload(payload), timeout=2.0)
                return True
            except Exception as exc:
                diagnostics.logger.debug("Host presence notify %s skipped: %s", pc.name, type(exc).__name__)

        return False

    # --------------------------------------- Callback (C): Schedule Committed
    _CALENDAR_FIELDS = ("calendar_date", "calendar_timezone", "calendar_revision",
                        "calendar_complete", "calendar_source")

    @staticmethod
    def _calendar_binding(grant: Mapping[str, Any]) -> str:
        parts = [grant[key] for key in ("role_id", "window_id", "account_id", "authorization_version")]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def _commit_calendar(self, event: Mapping[str, Any], *, role_id: str, from_snapshot=False):
        api = self._host_api
        items = event.get("items")
        refused = {"accepted": False, "planned_legs": 0, "deduplicated": 0}
        if not self._is_enabled_fn() or not isinstance(items, list):
            return {**refused, "reason": "missing_calendar"}
        fields = {key: event[key] for key in self._CALENDAR_FIELDS if key in event}
        current = None
        if isinstance(api, ExtensionWindow):
            if from_snapshot:
                grant = self._window_target(role_id=role_id)
                if not grant or self._calendar_binding(grant) != event.get("_calendar_binding"):
                    return {**refused, "reason": "authorization_changed"}
            else:
                grant = api.callback_target(event, "role_context.read")
            if not grant or not fields or "role_context.read" not in grant["capabilities"]:
                return {**refused, "reason": "calendar_not_authorized"}

            def current():
                return self._host_api is api and api.current(grant)

        return self.service.commit_schedule_items(role_id, items, calendar=fields, still_current=current)

    def on_schedule_committed(self, event: Mapping[str, Any] | None = None) -> Any:
        """Apply only changes from the authorized window, including explicit empty days."""
        if self._needs_calendar_worker():
            return asyncio.to_thread(self.on_schedule_committed, dict(event or {}))
        self.invalidate_snapshot_cache()
        ev = dict(event or {})
        role_id = self.resolve_map_role_id(str(ev.get("role_id") or ""))
        return self._commit_calendar(ev, role_id=role_id)

    # --------------------------------------- Callback (D): Scene Visual Brief
    def get_scene_visual_brief(
        self,
        request: Mapping[str, Any] | None = None,
        *,
        scope: str | None = None,
    ) -> dict[str, Any] | None:
        """Return ``companion.world-visual-brief.v1`` with ``brief`` strictly <= 80 chars (suppressed for image.edit/cosplay)."""
        if not self._is_enabled_fn():
            return None
        if self._should_suppress_visual_brief(request):
            return None
        scope_kind, role_id = self._extract_scope_and_role(request, scope=scope)
        _, world, presence, place = self.service.resolve_active_context(role_id=role_id)
        snap = self.service._build_snapshot_sync(
            world=world, presence=presence, place=place, scope_kind=scope_kind
        )
        w_code = str(snap.weather.get("code") or "clear")
        w_cond = str(snap.weather.get("condition") or "晴朗")
        indoor_space = (
            self.service.storage.get_indoor_space(place.indoor_space_id)
            if place.indoor_space_id
            else None
        )
        active_room = (
            indoor_space.find_room(snap.room_id)
            if indoor_space is not None and snap.room_id
            else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
        )
        brief = build_scene_visual_brief_text(
            snap=snap,
            place=place,
            indoor_space=indoor_space,
            active_room=active_room,
            max_chars=80,
        ) or _truncate_chars(f"{snap.city}{snap.place_name}，{w_cond}", 80)

        lighting_tags = [snap.solar_phase, w_code, snap.indoor_or_outdoor]
        if snap.city:
            lighting_tags.append(snap.city)
        if indoor_space is not None and getattr(indoor_space, "house_style", ""):
            lighting_tags.append(str(indoor_space.house_style))

        return {
            "schema": VISUAL_BRIEF_SCHEMA,
            "place_id": snap.place_id,
            "place_name": snap.place_name,
            "indoor_or_outdoor": snap.indoor_or_outdoor,
            "solar_phase": snap.solar_phase,
            "weather_code": w_code,
            "brief": brief,
            "summary": brief,
            "lighting_tags": lighting_tags,
        }

    # ------------------------------------------ Callback (E): Photo Generated
    @staticmethod
    def _extract_imgart_id(thumb_ref: str, artifact_id: str) -> str:
        aid = str(artifact_id or "").strip()
        if aid and not aid.startswith(("local:", "scene_art:", "companion_sha256:", "unresolvable:")):
            return aid
        m = re.search(r"/artifacts/([A-Za-z0-9_.-]+?)(?:\.(?:webp|png|jpe?g))?(?:\?|$)", str(thumb_ref or ""))
        if m:
            return m.group(1)
        return ""

    @staticmethod
    def _looks_like_image_bytes(raw: bytes) -> bool:
        if not raw or len(raw) < 12:
            return False
        return (
            raw.startswith(b"\x89PNG\r\n\x1a\n")
            or raw.startswith(b"\xff\xd8\xff")
            or (raw.startswith(b"RIFF") and b"WEBP" in raw[:16])
            or raw.startswith((b"GIF87a", b"GIF89a"))
        )

    def _resolve_foreign_artifact_bytes(
        self, *, artifact_id: str = "", thumb_ref: str = "",
        event: Mapping[str, Any] | None = None, confirmed_moment: bool = False,
    ) -> bytes | None:
        """An artifact identifier or file path cannot independently grant media access."""
        ev = event if isinstance(event, Mapping) else {}
        api = self._available_api()
        if isinstance(api, ExtensionWindow) and not confirmed_moment:
            aid = self._extract_imgart_id(thumb_ref, artifact_id)
            if not aid:
                return None
            try:
                return ApprovedArtifacts(api, ev.get("role_id") or "", ev.get("user_id") or "").read(aid)
            except ArtifactError:
                return None
        if isinstance(self._host_api, ExtensionWindow) and not api:
            return None
        raw_direct = ev.get("image_bytes") or ev.get("bytes") or ev.get("content")
        if (isinstance(raw_direct, (bytes, bytearray, memoryview)) and len(raw_direct) <= 8 * 1024 * 1024
                and self._looks_like_image_bytes(bytes(raw_direct))):
            return bytes(raw_direct)

        b64_val = str(
            ev.get("media_base64")
            or ev.get("image_base64")
            or ev.get("base64")
            or ev.get("data_url")
            or ""
        ).strip()
        if b64_val and len(b64_val) <= 12 * 1024 * 1024:
            try:
                if b64_val.startswith("data:") and "," in b64_val:
                    b64_val = b64_val.split(",", 1)[1]
                decoded = base64.b64decode(b64_val, validate=True)
                if self._looks_like_image_bytes(decoded):
                    return decoded
            except Exception:
                pass

        return None

    def _backfill_foreign_photo_pins(self) -> dict[str, int]:
        """Upgrade proven legacy references for the selected window, never scan another plugin's storage."""
        stats = {"repaired": 0, "marked_unresolvable": 0}
        bridge = self._scene_art_bridge
        if bridge is None:
            return stats
        try:
            session = ApprovedArtifacts(self._available_api())
            rid = session.grant["map_role_id"]
            target = MediaTarget.resolve(self.service, rid)
            pins = self.service.storage.list_photo_pins(target.world_id, role_id=rid, owned=True, limit=200)
            for pin in pins:
                if pin.thumb_ref.startswith("./api/photos/image/"):
                    continue
                aid = self._extract_imgart_id(pin.thumb_ref, pin.artifact_id.removeprefix("unresolvable:"))
                if not aid:
                    continue
                try:
                    data = session.read(aid)
                except ArtifactError as exc:
                    if exc.reason != "artifact_not_found":
                        raise
                    if not pin.artifact_id.startswith("unresolvable:"):
                        session.check()
                        self.service.storage.add_photo_pin(replace(pin, thumb_ref="", artifact_id=f"unresolvable:{aid}"))
                        stats["marked_unresolvable"] += 1
                    continue
                key = f"ph_{uuid4().hex[:14]}"
                session.check()
                _, _, etag = bridge._write_image_by_key(
                    bridge.photo_pins_dir, key, data, media_target=target, pin_id=pin.pin_id,
                    meta={"source": "companion_backfill", "place_id": pin.place_id},
                )
                with self.service.storage.transaction():
                    latest = self.service.storage.list_photo_pins(
                        target.world_id, role_id=rid, owned=True, pin_id=pin.pin_id, limit=1,
                    )
                    if latest != [pin]:
                        continue
                    self.service.storage.add_photo_pin(replace(
                        pin, thumb_ref=target.link(f"./api/photos/image/{key}", etag), artifact_id=f"local:{key}",
                    ))
                    stats["repaired"] += 1
        except (ArtifactError, OSError, ValueError) as exc:
            diagnostics.logger.debug("Photo migration skipped: %s", type(exc).__name__)
        return stats

    def on_photo_generated(
        self, event: Mapping[str, Any] | None = None, *, _confirmed_moment: bool = False,
    ) -> dict[str, Any] | None:
        """Auto-pin generated photos onto the real place or en-route coordinates with accurate factual captions."""
        if not self._is_enabled_fn() or not event:
            return None
        ev = dict(event)
        scope_kind, role_id = self._extract_scope_and_role(ev)
        user_id = str(ev.get("user_id") or "").strip()
        current = self._available_api()
        grant = None
        if isinstance(self._host_api, ExtensionWindow):
            grant = current.callback_target(ev, "artifacts.read") if current else None
            if not grant or scope_kind != "private":
                return {"pinned": False, "reason": "capability_denied"}
            primary = current.target()
            role_id = primary["map_role_id"] if primary.get("window_id") == grant["window_id"] else grant["map_role_id"]
        rid, world, presence, place = self.service.resolve_active_context(role_id=role_id)
        if ev.get("world_id") and ev["world_id"] != world.world_id:
            return {"pinned": False, "reason": "target_changed"}
        if ev.get("origin") in ("received", "attachment") or ev.get("status") in ("failed", "deleted", "pending"):
            return {"pinned": False, "reason": "not_generated"}
        visibility = "private_pair" if scope_kind == "private" else "public"

        explicit_place_id = str(ev.get("place_id") or "").strip()
        target_place = (
            self.service.storage.get_place(world.world_id, explicit_place_id)
            if explicit_place_id
            else place
        )
        if target_place is None:
            return {"pinned": False, "reason": "target_changed"}
        target_place_id = target_place.place_id

        pin_lat, pin_lng, is_en_route = resolve_photo_pin_coords(
            presence=presence,
            target_place=target_place,
            explicit_place_id=explicit_place_id,
            explicit_lat=ev.get("lat"),
            explicit_lng=ev.get("lng"),
        )

        raw_caption = str(ev.get("caption") or "").strip()
        if raw_caption:
            caption = raw_caption[:160]
        else:
            eff_tz = self.service._resolve_role_display_timezone(target_place)
            time_info = get_local_time_info(eff_tz)
            hhmm = time_info["local_dt"].strftime("%H:%M")
            weather_cond = ""
            try:
                w = self.service.weather_service.get_weather_sync(
                    lat=pin_lat if pin_lat is not None else target_place.lat,
                    lng=pin_lng if pin_lng is not None else target_place.lng,
                    tz_name=eff_tz,
                    city=target_place.city,
                    world_mode=world.mode,
                    cache_key=f"{world.world_id}:{target_place.city or target_place.place_id}",
                )
                weather_cond = str(getattr(w, "condition", "") or "").strip()
            except Exception:
                weather_cond = ""
            room_name = ""
            if not is_en_route and presence.room_id and target_place.place_id == presence.current_place_id:
                indoor = self.service._resolve_indoor_for_place(world.world_id, target_place)
                rm = indoor.find_room(presence.room_id) if indoor is not None else None
                room_name = rm.name if rm is not None else ""
            caption = format_photo_pin_caption(
                place_name=target_place.name,
                room_name=room_name,
                local_time_hhmm=hhmm,
                weather_condition=weather_cond,
                presence_state=presence.state,
                transit=presence.transit if isinstance(presence.transit, Mapping) else None,
                explicit_place_override=bool(explicit_place_id),
            )

        taken_at = str(ev.get("taken_at") or utc_now_iso())
        raw_thumb = str(ev.get("thumb_ref") or "").strip()
        raw_aid = str(ev.get("artifact_id") or "").strip()
        transit_info = presence.transit if (is_en_route and isinstance(presence.transit, Mapping)) else {}
        extra_pin_meta = {
            "lat": pin_lat,
            "lng": pin_lng,
            "en_route": is_en_route,
            "to_place_name": str(transit_info.get("to_place_name") or ""),
            "transit_mode": str(transit_info.get("mode") or ""),
        }

        # Resolve & persist local image bytes whenever thumb_ref is a foreign /artifacts/* path,
        # raw bytes/base64/path exist, or thumb_ref is missing while an artifact_id is present.
        has_inline_media = any(
            ev.get(k)
            for k in (
                "image_bytes",
                "bytes",
                "content",
                "media_base64",
                "image_base64",
                "base64",
                "data_url",
                "file_path",
                "image_path",
            )
        )
        needs_local_copy = (
            raw_thumb.startswith("/artifacts/")
            or (raw_aid.startswith("imgart_") and not raw_thumb.startswith("./api/photos/image/"))
            or (not raw_thumb and bool(raw_aid))
            or has_inline_media
        )
        if needs_local_copy:
            resolved_bytes = self._resolve_foreign_artifact_bytes(
                artifact_id=raw_aid,
                thumb_ref=raw_thumb,
                event=ev, confirmed_moment=_confirmed_moment,
            )
            if grant and not current.current(grant):
                return {"pinned": False, "reason": "authorization_changed"}
            if resolved_bytes:
                sha256_hex = hashlib.sha256(resolved_bytes).hexdigest()
                bridge = self._scene_art_bridge
                if bridge is not None and callable(getattr(bridge, "_create_photo_pin_from_bytes", None)):
                    create_kwargs: dict[str, Any] = {
                        "raw": resolved_bytes,
                        "role_id": rid,
                        "media_target": MediaTarget.resolve(self.service, rid, world.world_id),
                        "artifact_id": raw_aid,
                        "place_id": target_place_id,
                        "caption": caption,
                        "source_tag": "companion_photo_generated",
                        "taken_at": taken_at,
                        "visibility": visibility,
                        "lat": pin_lat,
                        "lng": pin_lng,
                        "en_route": is_en_route,
                        "sha256": sha256_hex,
                        "to_place_name": extra_pin_meta["to_place_name"],
                        "transit_mode": extra_pin_meta["transit_mode"],
                    }
                    if user_id:
                        create_pc = probe_callable(bridge, "_create_photo_pin_from_bytes")
                        if create_pc is not None and create_pc.accepts("user_id"):
                            create_kwargs["user_id"] = user_id
                    pin_dict = bridge._create_photo_pin_from_bytes(**create_kwargs)
                    return {
                        "pinned": True,
                        "pin_id": pin_dict["pin_id"],
                        "place_id": pin_dict["place_id"],
                        "caption": pin_dict.get("caption", caption),
                        "lat": pin_dict.get("lat", pin_lat),
                        "lng": pin_dict.get("lng", pin_lng),
                        "en_route": bool(pin_dict.get("en_route", is_en_route)),
                        "thumb_ref": pin_dict.get("thumb_ref", ""),
                        "copied_local": True,
                    }
                return {"pinned": False, "reason": "local_storage_unavailable"}
            # Unresolvable foreign /artifacts/* path -> never persist a guaranteed-404 thumb_ref!
            if raw_thumb.startswith("/artifacts/"):
                return {
                    "pinned": False,
                    "reason": "foreign_artifact_unresolvable",
                    "place_id": target_place_id,
                }
            if not raw_thumb:
                return {
                    "pinned": False,
                    "reason": "no_resolvable_media",
                    "place_id": target_place_id,
                }

        if not raw_thumb.startswith("./api/photos/image/") or grant:
            return {
                "pinned": False,
                "reason": "no_resolvable_media",
                "place_id": target_place_id,
            }

        fallback_pin_payload: dict[str, Any] = {
            "role_id": role_id,
            "place_id": target_place_id,
            "caption": caption,
            "thumb_ref": raw_thumb,
            "artifact_id": raw_aid,
            "taken_at": taken_at,
            "visibility": visibility,
            **extra_pin_meta,
        }
        if user_id:
            fallback_pin_payload["user_id"] = user_id
        res = self.service.pin_photo(fallback_pin_payload)
        pin = res["pin"]
        return {
            "pinned": True,
            "pin_id": pin["pin_id"],
            "place_id": pin["place_id"],
            "caption": pin.get("caption", caption),
            "lat": pin.get("lat", pin_lat),
            "lng": pin.get("lng", pin_lng),
            "en_route": bool(pin.get("en_route", is_en_route)),
            "thumb_ref": pin.get("thumb_ref", ""),
        }

    # -------------------------------------- Callback (F): Proactive Candidates
    def poll_proactive_candidates(self, request: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Poll high-resonance ``map.journey`` candidates for host proactive pool."""
        if not self._is_enabled_fn():
            return []
        req = dict(request) if isinstance(request, Mapping) else {}
        if req.get("scope", "private") != "private" or req.get("scope_kind", "private") != "private":
            return []
        api = self._available_api()
        grant = None
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(request, "proactive.signal")
            if not grant:
                return []
            primary = api.target()
            role_id = (
                primary["map_role_id"] if primary.get("window_id") == grant["window_id"]
                else self.resolve_map_role_id(grant["role_id"])
            )
        elif isinstance(self._host_api, ExtensionWindow):
            return []
        else:
            role_id = self.service.resolve_canonical_role_id(str(req.get("role_id") or "") or None)
        since = str(req.get("since") or "").strip() or None
        limit = max(1, min(10, int(req.get("limit") or 5)))
        candidates = self.service.storage.poll_proactive_candidates(
            role_id, since=since, limit=limit,
            mark_consumed=not grant and req.get("mark_consumed") is True,
        )
        if grant and not api.current(grant):
            return []
        return [
            {
                **item.to_dict(), "signal_id": item.candidate_id,
                "summary": " · ".join(v for v in (item.title, item.detail) if v)[:500],
                "role_id": grant["role_id"] if grant else role_id,
                **({"window_id": grant["window_id"], "user_id": grant["user_id"]} if grant else {}),
            } for item in candidates if item.expires_at or not grant
        ]

    # ------------------------------------- Callback (G): Presence Interaction
    def on_presence_interaction(self, event: Mapping[str, Any] | None = None) -> Any:
        """Synchronize ``join`` / ``observe`` / ``leave`` presence interactions from host.

        Structural routing (zero keyword lists):
        - ``schema == companion.room-sync.v1``  -> :meth:`on_room_sync` (awaitable)
        - ``schema == companion.spatial-interaction.v1`` / ``extension`` set -> :meth:`on_spatial_interaction` (awaitable)
        - everything else -> legacy synchronous presence FSM path (returns a dict)

        The host's WorldProvider registry awaits awaitable callback results, so the async
        Stage II paths need no extra wiring on the ``private_companion`` side.
        """
        if not self._is_enabled_fn() or not event:
            return None
        self.invalidate_snapshot_cache()
        if isinstance(event, Mapping) and str(event.get("schema") or "").strip() == ROOM_SYNC_SCHEMA:
            return self.on_room_sync(event)
        if normalize_spatial_interaction(event) is not None:
            return self.on_spatial_interaction(event)
        ev = dict(event)
        role_id = str(ev.get("role_id") or "") or None
        action = str(ev.get("action") or "").strip().lower()

        # Accept structured <pc_meta> room_hint pushed from private_companion
        if action == "room_hint" or isinstance(ev.get("room_hint"), Mapping):
            return self.on_room_hint(ev)

        # NEVER silently degrade unknown / actionless activity events into "observe" (which kicks co_present!).
        if not action:
            return {"accepted": False, "reason": "unknown_activity"}

        _, world, presence, current_place = self.service.resolve_active_context(role_id=role_id)

        # React naturally to user room interactions (lamp toggle / vinyl / photo frame / furniture / decor)
        if action in (
            "room_interact",
            "lamp_toggle",
            "vinyl_toggle",
            "photo_frame_open",
            "furniture_placed",
            "room_edit",
        ):
            rec_fn = getattr(self.service, "record_room_interaction", None)
            if callable(rec_fn):
                summary = rec_fn(
                    role_id=world.role_id,
                    world_id=world.world_id,
                    kind=str(ev.get("kind") or action),
                    room_name=str(ev.get("room_name") or ""),
                    item_label=str(ev.get("item_label") or ev.get("label") or ""),
                    detail=str(ev.get("detail") or ev.get("summary") or ""),
                    actor=str(ev.get("actor") or "user"),
                )
                snap = self.service._build_snapshot_sync(world=world, presence=presence, place=current_place)
                return {"ok": True, "mode": presence.presence_mode, "recent_room_change": summary, "snapshot": snap.to_dict()}

        target_place = current_place
        if ev.get("place_id"):
            found = self.service.storage.get_place(world.world_id, str(ev["place_id"]))
            if found is not None:
                target_place = found
        indoor = self.service.storage.get_indoor_space(target_place.indoor_space_id)
        room_id = str(ev["room_id"]) if ev.get("room_id") not in (None, "") else None

        updated = PresenceFSM.apply_action(
            presence,
            action=action,
            place=target_place,
            indoor_space=indoor,
            room_id=room_id,
        )
        self.service.storage.upsert_presence(updated)
        self.service.living_routine.mark_manual_override(world.role_id)
        snap = self.service._build_snapshot_sync(world=world, presence=updated, place=target_place)
        self.service._schedule_broadcast(
            "scene_update",
            {"presence": updated.to_dict(), "scene_snapshot": snap.to_dict()},
        )
        return {
            "ok": True,
            "mode": updated.presence_mode,
            "snapshot": snap.to_dict(),
        }

    # ---------------------------------- Callback (H): Live User Device Context
    def on_user_device_context(self, snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Receive owner-private Reality Touch phone GPS, address, activity & health telemetry.

        Strictly owner-private: ``MapCompanionService`` and ``CompanionBridge`` ensure
        all user phone fields are 100% stripped whenever ``scope_kind == "group"``.
        Offloads SQLite persistence and snapshot broadcast off the synchronous callback path
        so burst updates stay well under the host 3.0s provider timeout.
        """
        if not self._is_enabled_fn():
            return {"accepted": False, "reason": "map_companion_disabled"}
        self.invalidate_snapshot_cache()
        api = self._host_api
        if not isinstance(api, ExtensionWindow):
            return self.service.update_user_device_context(snapshot, defer_io=True)
        if not isinstance(snapshot, Mapping):
            return {"accepted": False, "reason": "missing_attribution"}
        request = dict(snapshot)
        if not request.get("window_id") and request.get("ok") is True:
            active = api.target(user_id=str(request.get("user_id") or ""))
            if active.get("ok"):
                request["window_id"] = active["window_id"]
        grant = api.callback_target(request, "device_context.read")
        if not grant:
            return {"accepted": False, "reason": "authorization_changed"}
        rid = self.resolve_map_role_id(grant["map_role_id"])
        binding = self.service.client_scope(rid)
        if not binding or not api.current(grant):
            return {"accepted": False, "reason": "authorization_changed"}
        return self.service.update_user_device_context(
            snapshot, user_id=grant["user_id"], role_id=rid, defer_io=True, verified_grant=binding,
        )

    # ---------------------------------- Callback (I): Structured <pc_meta> Room Hint
    def on_room_hint(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Accept structured ``room_hint`` pushed from ``private_companion``.

        Accepts both the flat ``{room, mood, surprise}`` form and Plan-A's
        ``companion.room-hint.v1`` envelope (``{"schema", "room_hint": {...}, "role_id", ...}``).
        """
        if not self._is_enabled_fn() or not isinstance(event, Mapping):
            return {"accepted": False, "reason": "disabled_or_empty"}
        self.invalidate_snapshot_cache()
        return self.service.apply_room_hint(event)

    # ---------------------------------- Stage II: native-extension spatial interactions
    async def on_spatial_interaction(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Route together/game/live/reality spatial events into ``service.on_presence_interaction``."""
        if not self._is_enabled_fn():
            return {"accepted": False, "reason": "map_companion_disabled"}
        normalized = normalize_spatial_interaction(event)
        if normalized is None:
            return {"accepted": False, "reason": "not_spatial_interaction"}
        if (normalized["scope_kind"] != "private" or event.get("group_id")
                or event.get("scope", "private") != "private"):
            return {"accepted": False, "reason": "private_scope_required"}
        api = self._host_api
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(event, "role_activities.read")
            if not grant or event.get("authorization_version", grant["authorization_version"]) != grant["authorization_version"]:
                return {"accepted": False, "reason": "authorization_changed"}
            normalized.update(role_id=self.resolve_map_role_id(grant["map_role_id"]), user_id=grant["user_id"])
            return await self.service.on_presence_interaction(
                normalized, still_current=lambda: self._host_api is api and api.current(grant),
            )
        if event.get("schema") == CEP_ACTIVITY_SCHEMA and not (normalized["user_id"] and normalized["role_id"]):
            return {"accepted": False, "reason": "missing_attribution"}
        handler = probe_callable(self.service, "on_presence_interaction")
        if handler is None or not handler.can_call_with_payload(normalized):
            return {"accepted": False, "reason": "service_handler_absent"}
        try:
            res = await settle_awaitable(handler.call_with_payload(normalized), timeout=3.0)
        except Exception as exc:
            diagnostics.logger.debug("Spatial interaction handling skipped: %s", type(exc).__name__)
            return {"accepted": False, "reason": f"error:{type(exc).__name__}"}
        return dict(res) if isinstance(res, Mapping) else {"accepted": bool(res)}

    # ---------------------------------- Stage II: cottage <-> map room sync (companion.room-sync.v1)
    def _room_enabled(self) -> bool:
        return bool(self._is_enabled_fn() and self.service.config.get("enable_companion_bridge", True)
                    and self.service.config.get("sync_cottage_house_style", True) is True)

    def _read_window_room(self, api, grant):
        if (not self._room_enabled() or not grant or "room_state.sync" not in grant["capabilities"]
                or not callable(getattr(api, "sync_room_state", None))):
            return None
        result = api.sync_room_state(
            "get", role_id=grant["map_role_id"], user_id=grant["user_id"],
            authorization_version=grant["authorization_version"],
        )
        if not isinstance(result, Mapping) or result.get("ok") is not True or not api.current(grant):
            return None
        state = result.get("state")
        if (not isinstance(state, Mapping) or state.get("role_id") != grant["role_id"]
                or type(state.get("revision")) is not int):
            return None
        return state

    def _update_window_style(self, api, grant, style, expected=None):
        unavailable = {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "room_state_unavailable"}
        current = self._read_window_room(api, grant)
        if not current or not style or not self._room_enabled():
            return unavailable
        revision = current["revision"]
        if expected is not None and (type(expected) is not int or expected != revision):
            return {**unavailable, "reason": "revision_conflict"}
        if current.get("house_style") != style:
            result = api.sync_room_state(
                "apply", {"house_style": style, "source_plugin": PLUGIN_ID, "expected_revision": revision},
                role_id=grant["map_role_id"], user_id=grant["user_id"],
                authorization_version=grant["authorization_version"],
            )
            if not isinstance(result, Mapping) or result.get("ok") is not True:
                return {**unavailable, "reason": "host_rejected"}
            current = result.get("state")
            if (not isinstance(current, Mapping) or current.get("house_style") != style
                    or current.get("revision") != revision + 1 or current.get("role_id") != grant["role_id"]):
                return unavailable
        if self._host_api is not api or not api.current(grant):
            return {**unavailable, "reason": "authorization_changed"}
        return {"schema": ROOM_SYNC_SCHEMA, "synced": True, "direction": "push",
                "house_style": style, "revision": current["revision"]}

    async def on_room_sync(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The bus carries a revision hint. Re-read the authorized document before applying it."""
        no = {"schema": ROOM_SYNC_SCHEMA, "accepted": False, "applied": False}
        if not self._room_enabled():
            return {**no, "reason": "room_sync_disabled"}
        if not isinstance(payload, Mapping) or payload.get("schema", ROOM_SYNC_SCHEMA) != ROOM_SYNC_SCHEMA:
            return {**no, "reason": "invalid_room_sync"}
        if payload.get("origin") == "map_companion" or payload.get("source_plugin") == PLUGIN_ID:
            return {**no, "reason": "echo_suppressed"}
        self.invalidate_snapshot_cache()
        api = self._available_api()
        grant = None
        role = self.resolve_map_role_id(str(payload.get("role_id") or ""))
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(payload, "room_state.sync")
            if not grant:
                return {**no, "reason": "authorization_changed"}
            role = self.resolve_map_role_id(grant["map_role_id"])
            position = await asyncio.to_thread(self.service.storage.get_presence, role)
            if not position:
                return {**no, "reason": "missing_position"}
            state = await asyncio.to_thread(self._read_window_room, api, grant)
            revision = payload.get("revision")
            if not state or (revision is not None and revision != state.get("revision")):
                return {**no, "reason": "stale_revision"}
            if state.get("source_plugin") == PLUGIN_ID:
                return {**no, "reason": "echo_suppressed"}
            payload = {**state, "role_id": role, "world_id": position.world_id, "origin": "private_companion"}
        elif payload.get("revision") is None:
            payload = await asyncio.to_thread(self.pull_room_sync, role_id=role)
            if not payload or payload.get("revision") is None:
                return {**no, "reason": "revision_required"}
        if not any(key in payload for key in ("house_style", "houseStyle", "decor_style")):
            return {**no, "reason": "style_unavailable"}
        if not self._room_enabled() or (grant and (self._host_api is not api or not api.current(grant))):
            return {**no, "reason": "authorization_changed"}
        apply = probe_callable(self.service, "apply_room_sync")
        if apply is None:
            return {**no, "reason": "service_handler_absent"}
        try:
            extra = {}
            if grant:
                extra["still_current"] = lambda: self._host_api is api and api.current(grant)
            result = await settle_awaitable(apply.call_with_payload(payload, **extra), timeout=3.0)
        except Exception as exc:
            diagnostics.logger.debug("Inbound room sync skipped: %s", type(exc).__name__)
            return {**no, "reason": "apply_failed"}
        return {"schema": ROOM_SYNC_SCHEMA, **dict(result)}

    async def push_room_sync(self, payload: Mapping[str, Any] | None) -> bool:
        """Outbound map -> cottage ``companion.room-sync.v1`` push (capability-probed, never raises).

        Prefers a native host room-sync endpoint (``apply_room_sync``); otherwise degrades to the
        lossless ``patch_cottage_room_layout({"houseStyle": ...})`` decor patch (stations preserved).
        Returns ``True`` only when the host acknowledged the sync.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return False
        if not bool(self.service.config.get("sync_cottage_house_style", True)):
            return False
        doc = normalize_room_sync_payload(payload, default_origin="map_companion")
        if doc is None or doc["origin"] != "map_companion":
            return False  # never bounce cottage-originated documents back to the cottage
        api = self._available_api()
        caps = self._peer(api)
        if caps is None:
            return False
        style = doc["decor_style"]
        if not style:
            return False
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(role_id=doc["role_id"], user_id=doc["user_id"])
            result = await asyncio.to_thread(
                self._update_window_style, api, grant, style, payload.get("expected_revision"),
            )
            return bool(result["synced"])
        ids = self._identity_kwargs(api, user_id=doc["user_id"], role_id=doc["role_id"])
        doc = {key: doc[key] for key in ("schema", "origin", "role_id", "user_id", "decor_style", "updated_at")}
        try:
            sync_prim = caps.get("sync_room_state")
            if sync_prim is not None:
                prim_payload = {"source_plugin": PLUGIN_ID, "house_style": style}
                if type(payload.get("expected_revision")) is int:
                    prim_payload["expected_revision"] = payload["expected_revision"]
                if sync_prim.can_call("apply", prim_payload, **ids):
                    res = await settle_awaitable(sync_prim.call("apply", prim_payload, **ids), timeout=3.0)
                    return _room_confirmed(res)

            # Legacy fallback: apply_room_sync / patch_cottage_room_layout
            native = caps.first(("apply_room_sync", "push_room_sync", "on_room_sync"))
            if native is not None and native.can_call_with_payload(doc, **ids):
                return _room_confirmed(await settle_awaitable(native.call_with_payload(doc, **ids), timeout=3.0))
            style = normalize_house_style(doc["decor_style"]) if doc["decor_style"] else ""
            patcher = caps.get("patch_cottage_room_layout")
            if patcher is None or not style:
                return False
            patch = {
                "schema": ROOM_SYNC_SCHEMA,
                "houseStyle": style,
                "preserve_stations": True,
                "source_plugin": PLUGIN_ID,
                "updated_at": doc["updated_at"],
            }
            if not patcher.can_call_with_payload(patch, **ids):
                return False
            return _room_confirmed(await settle_awaitable(patcher.call_with_payload(patch, **ids), timeout=3.0))
        except Exception as exc:
            diagnostics.logger.debug("Outbound cottage room sync skipped: %s", type(exc).__name__)
            return False

    def pull_room_sync(self, *, user_id: str = "", role_id: str = "", host_api: Any | None = None) -> dict[str, Any] | None:
        """Read the latest cottage ``companion.room-sync.v1`` envelope (prefers CEP v1 ``sync_room_state('get')``)."""
        if not self._room_enabled():
            return None
        api = self._available_api(host_api)
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(user_id=user_id, role_id=role_id)
            state = self._read_window_room(api, grant)
            if not state:
                return None
            return normalize_room_sync_payload({
                "role_id": self.resolve_map_role_id(grant["map_role_id"]), "origin": "private_companion",
                "revision": state["revision"], "source_plugin": state.get("source_plugin") or "",
                "house_style": state.get("house_style"),
            })
        caps = self._peer(api)
        if caps is None:
            return None
        ids = self._identity_kwargs(api, user_id=user_id, role_id=role_id)

        # Priority 1: CEP v1 minimal primitive #3 — sync_room_state("get", **ids)
        sync_prim = caps.get("sync_room_state")
        if sync_prim is not None and sync_prim.can_call("get", **ids):
            try:
                raw = sync_prim.call("get", **ids)
                if not discard_awaitable(raw) and isinstance(raw, Mapping) and raw.get("ok") is not False:
                    st = raw.get("state") if isinstance(raw.get("state"), Mapping) else raw
                    meta = st.get("metadata") if isinstance(st.get("metadata"), Mapping) else {}
                    style = normalize_house_style(st.get("house_style") or st.get("houseStyle") or meta.get("decor_style"))
                    envelope: dict[str, Any] = {
                        "schema": ROOM_SYNC_SCHEMA,
                        "revision": st.get("revision"), "source_plugin": st.get("source_plugin") or "",
                        "role_id": str(st.get("role_id") or ids.get("role_id") or ""),
                        "user_id": str(ids.get("user_id") or ""),
                        "origin": "private_companion",
                        "decor_style": style,
                        "window": meta.get("window") if isinstance(meta.get("window"), Mapping) else {},
                        "wardrobe": meta.get("wardrobe") if isinstance(meta.get("wardrobe"), Mapping) else {},
                        "travel_frame": meta.get("travel_frame") if isinstance(meta.get("travel_frame"), Mapping) else {},
                        "updated_at": str(st.get("updated_at") or meta.get("updated_at") or ""),
                    }
                    if style or envelope["window"] or envelope["wardrobe"] or envelope["travel_frame"] or st.get("revision"):
                        norm = normalize_room_sync_payload(envelope, default_origin="private_companion")
                        if norm is not None:
                            return norm
            except Exception as exc:
                diagnostics.logger.debug("sync_room_state('get') skipped: %s", type(exc).__name__)

        reader = caps.get("get_room_sync_state")
        if reader is not None and reader.can_call(**ids):
            try:
                raw = reader.call(**ids)
                if not discard_awaitable(raw) and isinstance(raw, Mapping) and raw:
                    norm = normalize_room_sync_payload(raw, default_origin="private_companion")
                    if norm is not None:
                        return norm
            except Exception as exc:
                diagnostics.logger.debug("get_room_sync_state skipped: %s", type(exc).__name__)
        getter = caps.get("get_cottage_room_layout")
        if getter is not None and getter.can_call(**ids):
            try:
                layout = getter.call(**ids)
                if not discard_awaitable(layout) and isinstance(layout, Mapping):
                    inner = layout.get("layout") if isinstance(layout.get("layout"), Mapping) else layout
                    style = normalize_house_style(inner.get("houseStyle") or inner.get("house_style"))
                    if style:
                        return normalize_room_sync_payload(
                            {
                                "schema": ROOM_SYNC_SCHEMA,
                                "role_id": ids.get("role_id", ""),
                                "user_id": ids.get("user_id", ""),
                                "origin": "private_companion",
                                "decor_style": style,
                            },
                            default_origin="private_companion",
                        )
            except Exception as exc:
                diagnostics.logger.debug("get_cottage_room_layout pull_room_sync skipped: %s", type(exc).__name__)
        return None

    # ---------------------------------- Callback (J): Real-Time Sleep State Push
    def on_sleep_state_changed(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Receive immediate sleep start/finish/interrupt notifications from ``private_companion``."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"accepted": False, "reason": "disabled_or_empty"}
        self.invalidate_snapshot_cache()
        return self.service.apply_sleep_state_change(payload)

    # ---------------- Active-Chat & Proactive Autonomous Photo Delivery Bridges (CEP v1 Primitive #2)
    async def deliver_world_photo_to_user(
        self,
        payload: Mapping[str, Any],
        *,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Route active-chat ``map_room_studio(action="generate_scene_art", send_to_user=True)`` through ``private_companion``'s delivery & review gate.

        Prefers CEP v1 minimal primitive ``submit_extension_media_moment(payload, mode="active_chat")``
        and falls back cleanly to legacy ``deliver_world_photo_to_user``.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"delivered": False, "blocked": False, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        if api is None:
            return {"delivered": False, "blocked": False, "reason": "companion_absent"}

        eff_uid, eff_rid = self._resolve_bound_identity(
            api,
            user_id=str(payload.get("user_id") or ""),
            role_id=str(payload.get("role_id") or ""),
        )
        req = dict(payload)
        if eff_uid and not req.get("user_id"):
            req["user_id"] = eff_uid
        if eff_rid and not req.get("role_id"):
            req["role_id"] = eff_rid
        req.setdefault("source_plugin", PLUGIN_ID)

        # Priority 1: CEP v1 minimal primitive #2 — submit_extension_media_moment(payload, mode="active_chat")
        prim = probe_callable(api, "submit_extension_media_moment")
        if prim is not None and prim.can_call_with_payload(req, mode="active_chat", user_id=eff_uid, role_id=eff_rid):
            try:
                res = await settle_awaitable(
                    prim.call_with_payload(req, mode="active_chat", user_id=eff_uid, role_id=eff_rid),
                    timeout=20.0,
                )
                if isinstance(res, Mapping):
                    out = dict(res)
                    is_blocked = bool(out.get("blocked") or out.get("review_blocked"))
                    if "delivered" in out:
                        is_delivered = bool(out.get("delivered"))
                    elif "sent" in out:
                        is_delivered = bool(out.get("sent"))
                    elif is_blocked:
                        is_delivered = False
                    elif str(out.get("mode") or "").strip().lower() == "active_chat" and bool(out.get("ok")):
                        is_delivered = True
                    elif "queued" in out:
                        is_delivered = bool(out.get("queued"))
                    else:
                        is_delivered = bool(out.get("ok"))
                    out["delivered"] = is_delivered
                    out.setdefault("blocked", is_blocked)
                    return out
                return {"delivered": bool(res), "blocked": False, "reason": "ok" if res else "not_delivered"}
            except Exception as exc:
                diagnostics.logger.debug("submit_extension_media_moment(active_chat) bridge call failed: %s", type(exc).__name__)
                return {"delivered": False, "blocked": False, "reason": f"error:{exc}"}

        # Legacy fallback: deliver_world_photo_to_user
        deliver = probe_callable(api, "deliver_world_photo_to_user")
        if deliver is None:
            return {"delivered": False, "blocked": False, "reason": "api_method_absent"}
        if not deliver.can_call_with_payload(req):
            return {"delivered": False, "blocked": False, "reason": "api_signature_incompatible"}

        try:
            res = await settle_awaitable(deliver.call_with_payload(req), timeout=20.0)
            if isinstance(res, Mapping):
                out = dict(res)
                if "delivered" in out:
                    is_delivered = bool(out.get("delivered"))
                elif "sent" in out:
                    is_delivered = bool(out.get("sent"))
                elif "queued" in out:
                    is_delivered = bool(out.get("queued"))
                else:
                    is_delivered = bool(out.get("ok"))
                out["delivered"] = is_delivered
                out.setdefault("blocked", bool(out.get("blocked") or out.get("review_blocked")))
                return out
            return {"delivered": bool(res), "blocked": False, "reason": "ok" if res else "not_delivered"}
        except Exception as exc:
            diagnostics.logger.debug("deliver_world_photo_to_user bridge call failed: %s", type(exc).__name__)
            return {"delivered": False, "blocked": False, "reason": f"error:{exc}"}

    async def submit_autonomous_photo_moment(
        self,
        payload: Mapping[str, Any],
        *,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Submit structured factual arrival context to ``private_companion``'s proactive pipeline.

        Priority 0: CEP v2 ``submit_proactive_signal`` (``companion.external-proactive.v1``).
        Priority 1: CEP v1 ``submit_extension_media_moment(payload, mode="proactive")``.
        Legacy fallback: ``submit_autonomous_photo_moment``.
        Never falsely claims ``submitted=True`` when the host returns ``queued=False`` / ``delivered=False``.
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"submitted": False, "fallback_pin_only": True, "reason": "bridge_disabled"}
        api = self._available_api(host_api)
        if api is None:
            return {"submitted": False, "fallback_pin_only": True, "reason": "companion_absent"}

        eff_uid, eff_rid = self._resolve_bound_identity(
            api,
            user_id=str(payload.get("user_id") or ""),
            role_id=str(payload.get("role_id") or ""),
        )
        req = dict(payload)
        if eff_uid and not req.get("user_id"):
            req["user_id"] = eff_uid
        if eff_rid and not req.get("role_id"):
            req["role_id"] = eff_rid
        req.setdefault("source_plugin", PLUGIN_ID)

        def _normalize_proactive_response(raw_res: Any) -> dict[str, Any]:
            if isinstance(raw_res, Mapping):
                out = dict(raw_res)
                explicit_keys = [k for k in ("submitted", "accepted", "queued", "delivered") if k in out]
                if explicit_keys:
                    accepted = any(bool(out.get(k)) for k in explicit_keys)
                else:
                    accepted = bool(out.get("ok"))
                out["submitted"] = accepted
                out["fallback_pin_only"] = (not accepted) or bool(out.get("fallback_pin_only", False))
                return out
            return {"submitted": bool(raw_res), "fallback_pin_only": not bool(raw_res), "reason": "ok" if raw_res else "rejected"}

        # Priority 0: CEP v2 companion.external-proactive.v1 — submit_proactive_signal
        pro_sig = probe_callable(api, "submit_proactive_signal")
        if pro_sig is not None:
            place_name = str(req.get("place_name") or req.get("place_id") or "新地点").strip()
            summary = _truncate_chars(
                str(req.get("caption") or req.get("summary") or f"刚抵达{place_name}并拍下留影"),
                240,
            )
            sig_id = str(req.get("signal_id") or req.get("pin_id") or f"map_photo_{uuid4().hex[:10]}")
            offered_sig: dict[str, Any] = {
                "user_id": eff_uid,
                "role_id": eff_rid,
                "source_plugin": PLUGIN_ID,
                "purpose": str(req.get("purpose") or "map_arrival_photo"),
                "summary": summary,
                "facts": {
                    "schema": EXTERNAL_PROACTIVE_SCHEMA,
                    "place_id": str(req.get("place_id") or ""),
                    "place_name": place_name,
                    "city": str(req.get("city") or ""),
                    "weather": str(req.get("weather_label") or req.get("weather") or ""),
                    "pin_id": str(req.get("pin_id") or ""),
                },
                "urgency": str(req.get("urgency") or "ambient"),
                "media_ref": str(req.get("image_path") or req.get("thumb_ref") or req.get("art_key") or ""),
                "ttl_seconds": 1800,
                "idempotency_key": str(req.get("idempotency_key") or sig_id),
            }
            sig_kwargs = pro_sig.filter_kwargs(offered_sig)
            if not pro_sig.missing_required(1, sig_kwargs):
                try:
                    res = await settle_awaitable(pro_sig.call(sig_id, **sig_kwargs), timeout=15.0)
                    return _normalize_proactive_response(res)
                except Exception as exc:
                    diagnostics.logger.debug("CEP v2 submit_proactive_signal failed: %s", type(exc).__name__)
                    return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

        # Priority 1: CEP v1 minimal primitive #2 — submit_extension_media_moment(payload, mode="proactive")
        prim = probe_callable(api, "submit_extension_media_moment")
        if prim is not None and prim.can_call_with_payload(req, mode="proactive", user_id=eff_uid, role_id=eff_rid):
            try:
                res = await settle_awaitable(
                    prim.call_with_payload(req, mode="proactive", user_id=eff_uid, role_id=eff_rid),
                    timeout=15.0,
                )
                return _normalize_proactive_response(res)
            except Exception as exc:
                diagnostics.logger.debug("submit_extension_media_moment(proactive) bridge call failed: %s", type(exc).__name__)
                return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

        # Legacy fallback: submit_autonomous_photo_moment
        submit = probe_callable(api, "submit_autonomous_photo_moment")
        if submit is None:
            return {"submitted": False, "fallback_pin_only": True, "reason": "api_method_absent"}
        if not submit.can_call_with_payload(req):
            return {"submitted": False, "fallback_pin_only": True, "reason": "api_signature_incompatible"}

        try:
            res = await settle_awaitable(submit.call_with_payload(req), timeout=15.0)
            return _normalize_proactive_response(res)
        except Exception as exc:
            diagnostics.logger.debug("submit_autonomous_photo_moment bridge call failed: %s", type(exc).__name__)
            return {"submitted": False, "fallback_pin_only": True, "reason": f"error:{exc}"}

    # ---------------------- Opt-In Cottage House Style Sync (companion.room-sync.v1)
    def sync_cottage_house_style(
        self,
        house_style: str = "",
        *,
        direction: str = "push",
        user_id: str = "",
        host_api: Any | None = None,
        role_id: str = "", expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Opt-in ``companion.room-sync.v1`` sync for ``houseStyle`` with ``private_companion`` Cottage.

        Prefers CEP v1 minimal primitive ``sync_room_state("get"|"apply", ...)`` and falls back to
        legacy ``get_cottage_room_layout`` / ``patch_cottage_room_layout``.
        Strictly syncs ONLY ``houseStyle`` (``classic|cabin|coastal|french|loft|washitsu``)
        and NEVER overwrites Cottage's 10 functional capability stations!
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "bridge_disabled"}
        if not bool(self.service.config.get("sync_cottage_house_style", True)):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "room_sync_disabled"}

        api = self._available_api(host_api)
        if api is None:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "companion_absent"}

        norm_style = normalize_house_style(house_style)
        dir_norm = "pull" if str(direction or "").strip().lower() == "pull" else "push"
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(user_id=user_id, role_id=role_id)
            if dir_norm == "push":
                return self._update_window_style(api, grant, norm_style, expected_revision)
            state = self._read_window_room(api, grant)
            style = normalize_house_style(state.get("house_style")) if state else ""
            return {"schema": ROOM_SYNC_SCHEMA, "synced": bool(style), "direction": "pull",
                    "house_style": style, "revision": state.get("revision") if state else None}
        uid = str(user_id or "").strip()
        if not uid:
            try:
                uid = str(self.get_companion_snapshot().get("user_id") or "").strip()
            except Exception:
                uid = ""

        caps = self._peer(api)
        ids: dict[str, str] = {"user_id": uid} if uid else {}
        if self._resolved_role_id:
            ids["role_id"] = self._resolved_role_id

        sync_prim = caps.get("sync_room_state") if caps is not None else None
        if dir_norm == "pull":
            if sync_prim is not None and sync_prim.can_call("get", **ids):
                try:
                    raw_res = sync_prim.call("get", **ids)
                except Exception as exc:
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
                if discard_awaitable(raw_res):
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_layout_requires_await"}
                if isinstance(raw_res, Mapping) and raw_res.get("ok") is not False:
                    st = raw_res.get("state") if isinstance(raw_res.get("state"), Mapping) else raw_res
                    pulled = normalize_house_style(st.get("house_style") or st.get("houseStyle"))
                    if pulled:
                        return {
                            "schema": ROOM_SYNC_SCHEMA,
                            "synced": True,
                            "direction": "pull",
                            "house_style": pulled,
                            "preset": HOUSE_STYLE_PRESETS.get(pulled, {}),
                        }
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "no_house_style"}
            getter = caps.get("get_cottage_room_layout") if caps is not None else None
            if getter is None:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_method_absent"}
            if not getter.can_call(**ids):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_signature_incompatible"}
            try:
                layout = getter.call(**ids)
            except Exception as exc:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
            if discard_awaitable(layout):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_layout_requires_await"}
            if not isinstance(layout, Mapping):
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "empty_layout"}
            inner = layout.get("layout") if isinstance(layout.get("layout"), Mapping) else layout
            pulled = normalize_house_style(inner.get("houseStyle") or inner.get("house_style"))
            if not pulled:
                return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "no_house_style"}
            return {
                "schema": ROOM_SYNC_SCHEMA,
                "synced": True,
                "direction": "pull",
                "house_style": pulled,
                "preset": HOUSE_STYLE_PRESETS.get(pulled, {}),
            }

        # Push ONLY houseStyle (never send/overwrite Cottage functional items!)
        if not norm_style:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "invalid_house_style"}
        if sync_prim is not None:
            prim_payload = {
                "house_style": norm_style,
                "source_plugin": PLUGIN_ID,
                "metadata": {
                    "schema": ROOM_SYNC_SCHEMA,
                    "preserve_stations": True,
                    "updated_at": utc_now_iso(),
                },
            }
            if sync_prim.can_call("apply", prim_payload, **ids):
                try:
                    res = sync_prim.call("apply", prim_payload, **ids)
                    if inspect.isawaitable(res):
                        try:
                            task = asyncio.get_running_loop().create_task(res)
                            task.add_done_callback(lambda t: t.cancelled() or t.exception())
                            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "scheduled": True, "reason": "pending"}
                        except RuntimeError:
                            discard_awaitable(res)
                            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_patch_requires_loop"}
                    if not _room_confirmed(res):
                        return {
                            "schema": ROOM_SYNC_SCHEMA,
                            "synced": False,
                            "reason": str((res or {}).get("reason") or (res or {}).get("error") or "host_rejected")
                            if isinstance(res, Mapping)
                            else "host_rejected",
                        }
                    return {
                        "schema": ROOM_SYNC_SCHEMA,
                        "synced": True,
                        "direction": "push",
                        "house_style": norm_style,
                        "host_result": dict(res) if isinstance(res, Mapping) else {"ok": True},
                    }
                except Exception as exc:
                    diagnostics.logger.debug("Cottage sync_room_state houseStyle push skipped: %s", type(exc).__name__)
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}
        patcher = caps.get("patch_cottage_room_layout") if caps is not None else None
        if patcher is None:
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_method_absent"}
        patch_payload = {
            "schema": ROOM_SYNC_SCHEMA,
            "houseStyle": norm_style,
            "preserve_stations": True,
            "source_plugin": PLUGIN_ID,
            "updated_at": utc_now_iso(),
        }
        if not patcher.can_call_with_payload(patch_payload, **ids):
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "api_signature_incompatible"}
        try:
            res = patcher.call_with_payload(patch_payload, **ids)
            if inspect.isawaitable(res):
                # Sync call site: schedule the async host write without blocking (never leak the coroutine).
                try:
                    task = asyncio.get_running_loop().create_task(res)
                    task.add_done_callback(lambda t: t.cancelled() or t.exception())
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "scheduled": True, "reason": "pending"}
                except RuntimeError:
                    discard_awaitable(res)
                    return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "async_patch_requires_loop"}
            if not _room_confirmed(res):
                return {
                    "schema": ROOM_SYNC_SCHEMA,
                    "synced": False,
                    "reason": str((res or {}).get("reason") or "host_rejected") if isinstance(res, Mapping) else "host_rejected",
                }
            return {
                "schema": ROOM_SYNC_SCHEMA,
                "synced": True,
                "direction": "push",
                "house_style": norm_style,
                "host_result": dict(res) if isinstance(res, Mapping) else {"ok": bool(res) if res is not None else True},
            }
        except Exception as exc:
            diagnostics.logger.debug("Cottage houseStyle sync skipped: %s", type(exc).__name__)
            return {"schema": ROOM_SYNC_SCHEMA, "synced": False, "reason": "host_unavailable"}

    # ---------------------- Best-Effort External Album Registration (v2.4.2+)
    async def record_external_album_image(
        self,
        *,
        image_path: str | Path,
        content: bytes | None = None,
        cache_key: str = "",
        user_id: str = "",
        role_id: str = "",
        prompt: str = "",
        caption: str = "",
        source_label: str = "",
        model: str = "",
        size: str = "",
        created_at: str | None = None,
        scope_kind: str = "private",
        tool_name: str = "map_companion.scene_artwork",
        source_plugin: str = PLUGIN_ID,
        allow_replace_cache_key: bool = False,
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Register a generated scene artwork into ``private_companion``'s 「产出图库」.

        - Zero hard import (discovers ``UnifiedCompanionExtensionAPI`` dynamically)
        - Strictly private scope only (refuses ``scope_kind != "private"``)
        - Deduplicated by ``cache_key`` and content SHA-256 (persisted in SQLite)
        - 100% crash-free fallback when ``private_companion`` is absent or older
        """
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"recorded": False, "skipped": True, "reason": "bridge_disabled"}
        if str(scope_kind or "private").strip().lower() != "private":
            return {"recorded": False, "skipped": True, "reason": "non_private_scope"}

        resolved_user_id = str(user_id or "").strip()
        if not resolved_user_id:
            try:
                snap = self.get_companion_snapshot()
                resolved_user_id = str(snap.get("user_id") or "").strip()
            except Exception:
                resolved_user_id = ""

        api = self._available_api(host_api)
        return await invoke_external_album_image_registration(
            service=self.service,
            host_api=api,
            plugin=self._plugin or self,
            image_path=image_path,
            content=content,
            cache_key=cache_key,
            user_id=resolved_user_id,
            role_id=role_id,
            prompt=prompt,
            caption=caption,
            source_label=source_label,
            model=model,
            size=size,
            created_at=created_at,
            scope_kind=scope_kind,
            tool_name=tool_name,
            source_plugin=source_plugin,
            allow_replace_cache_key=allow_replace_cache_key,
        )


_ALBUM_DEDUP_SETTING_KEY = "companion_external_album_dedup_v1"
_ALBUM_DEDUP_MAX_ENTRIES = 200


async def invoke_external_album_image_registration(
    *,
    service: MapCompanionService,
    host_api: Any | None,
    plugin: object,
    image_path: str | Path,
    content: bytes | None = None,
    cache_key: str = "",
    user_id: str = "",
    role_id: str = "",
    prompt: str = "",
    caption: str = "",
    source_label: str = "",
    model: str = "",
    size: str = "",
    created_at: str | None = None,
    scope_kind: str = "private",
    tool_name: str = "map_companion.scene_artwork",
    source_plugin: str = PLUGIN_ID,
    allow_replace_cache_key: bool = False,
) -> dict[str, Any]:
    """Zero-import, private-only, SHA-256/cache_key-deduped album registration helper."""
    if not bool(service.config.get("enable_companion_bridge", True)):
        return {"recorded": False, "skipped": True, "reason": "bridge_disabled"}
    if str(scope_kind or "private").strip().lower() != "private":
        return {"recorded": False, "skipped": True, "reason": "non_private_scope"}

    api = host_api if host_api is not None else discover_private_companion_api()
    if api is None:
        return {"recorded": False, "skipped": True, "reason": "companion_absent"}

    record_pc = probe_callable(api, "record_external_album_image")
    if record_pc is None:
        return {"recorded": False, "skipped": True, "reason": "api_method_absent"}

    path_obj = Path(image_path) if image_path else None
    path_str = str(path_obj) if path_obj is not None else ""
    raw_bytes: bytes | None = bytes(content) if isinstance(content, (bytes, bytearray, memoryview)) else None
    if raw_bytes is None and path_obj is not None and path_obj.is_file():
        try:
            raw_bytes = await asyncio.to_thread(path_obj.read_bytes)
        except OSError:
            raw_bytes = None

    sha256_hex = hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else ""
    clean_cache_key = str(cache_key or "").strip()[:120]

    # Deduplicate by SHA-256 and/or cache_key persisted in SQLite runtime_settings
    stored = await asyncio.to_thread(service.storage.get_setting, _ALBUM_DEDUP_SETTING_KEY, {})
    dedup_doc = dict(stored) if isinstance(stored, Mapping) else {}
    seen_hashes = [str(h) for h in (dedup_doc.get("hashes") or []) if isinstance(h, str)]
    seen_keys = [str(k) for k in (dedup_doc.get("cache_keys") or []) if isinstance(k, str)]
    if sha256_hex and sha256_hex in seen_hashes:
        return {
            "recorded": False,
            "deduplicated": True,
            "reason": "duplicate_sha256",
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }
    if clean_cache_key and not allow_replace_cache_key and clean_cache_key in seen_keys:
        return {
            "recorded": False,
            "deduplicated": True,
            "reason": "duplicate_cache_key",
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }

    call_kwargs: dict[str, Any] = {
        "plugin": plugin,
        "image_path": path_str,
        "user_id": str(user_id or "").strip(),
        "role_id": str(role_id or "").strip(),
        "prompt": str(prompt or "")[:1800],
        "model": str(model or "")[:120],
        "tool_name": str(tool_name or "map_companion.scene_artwork")[:80],
        "source_plugin": str(source_plugin or PLUGIN_ID)[:80],
    }
    if raw_bytes is not None:
        call_kwargs["content"] = raw_bytes
    if clean_cache_key:
        call_kwargs["cache_key"] = clean_cache_key
    if caption and str(caption).strip():
        call_kwargs["caption"] = str(caption).strip()[:240]
    if source_label and str(source_label).strip():
        call_kwargs["source_label"] = str(source_label).strip()[:80]
    if size:
        call_kwargs["size"] = str(size)[:32]
    if created_at:
        call_kwargs["created_at"] = str(created_at)

    # Priority 1: CEP v1 minimal primitive #1 signature: record_external_album_image(payload, *, user_id="", role_id="")
    album_payload = {k: v for k, v in call_kwargs.items() if k != "plugin"}
    id_kwargs = {
        k: v
        for k, v in (("user_id", call_kwargs["user_id"]), ("role_id", call_kwargs["role_id"]))
        if v
    }
    use_payload_primitive = record_pc.accepts_positional(1) and record_pc.can_call(album_payload, **id_kwargs)
    if not use_payload_primitive:
        filtered_kwargs = record_pc.filter_kwargs(call_kwargs)
        if record_pc.missing_required(0, filtered_kwargs):
            return {"recorded": False, "skipped": True, "reason": "api_signature_incompatible"}
    try:
        raw_res = (
            record_pc.call(album_payload, **id_kwargs)
            if use_payload_primitive
            else record_pc.call(**filtered_kwargs)
        )
        res = await settle_awaitable(raw_res, timeout=15.0)
    except Exception as exc:
        diagnostics.logger.debug("private_companion record_external_album_image best-effort call skipped: %s", type(exc).__name__)
        return {
            "recorded": False,
            "skipped": True,
            "reason": "error",
            "error": str(exc),
            "sha256": sha256_hex,
            "cache_key": clean_cache_key,
        }

    recorded_ok = True
    if isinstance(res, Mapping) and "ok" in res and not bool(res.get("ok")):
        recorded_ok = False
    if isinstance(res, Mapping) and "recorded" in res and not bool(res.get("recorded")) and not bool(res.get("deduplicated")):
        recorded_ok = False

    if recorded_ok:
        if sha256_hex and sha256_hex not in seen_hashes:
            seen_hashes.append(sha256_hex)
        if clean_cache_key:
            if clean_cache_key in seen_keys:
                seen_keys.remove(clean_cache_key)
            seen_keys.append(clean_cache_key)
        await asyncio.to_thread(
            service.storage.save_setting,
            _ALBUM_DEDUP_SETTING_KEY,
            {
                "hashes": seen_hashes[-_ALBUM_DEDUP_MAX_ENTRIES:],
                "cache_keys": seen_keys[-_ALBUM_DEDUP_MAX_ENTRIES:],
            },
        )

    out: dict[str, Any] = {
        "recorded": recorded_ok,
        "deduplicated": bool(isinstance(res, Mapping) and res.get("deduplicated")),
        "sha256": sha256_hex,
        "cache_key": clean_cache_key,
    }
    if isinstance(res, Mapping):
        out["host_result"] = dict(res)
    return out
