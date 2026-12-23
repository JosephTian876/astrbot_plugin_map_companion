"""Shared schema constants, normalization helpers, and pure utilities for ``CompanionBridge``."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from typing import Any

from ..approved_artifacts import ApprovedArtifacts, ArtifactError
from ..extension_window import COMPANION_ID, ExtensionWindow, active_star
from ..gateway_mount import MAP_PROXY_PREFIX, MapGatewayMount
from ..peer_probe import (
    PeerCallable,
    PeerCapabilities,
    discard_awaitable,
    probe_callable,
    settle_awaitable,
)
from ..readonly_role import RoleReader
from ..scene_whisper import MapSceneWhisperRouter

try:
    from ...core.fog_of_war import (
        WORLD_FAMILIARITY_LABELS,
        build_anti_spoiler_hint,
        is_place_discovered,
        resolve_discovered_place_ids,
    )
    from ...core.indoor_3d_schema import HOUSE_STYLE_PRESETS, normalize_house_style
    from ...core.map_service import MapCompanionService
    from ...core.media_access import MediaTarget
    from ...core.photo_autonomy import format_photo_pin_caption, resolve_photo_pin_coords
    from ...core.presence_fsm import PresenceFSM
    from ...core.room_sync import (
        normalize_room_sync_payload as normalize_room_document,
        sanitize_daily_outfit,
        sanitize_outfit_text,
    )
    from ...core.services.role_scope import current_memory_target
    from ...core.sleep_sync import extract_sleep_state, is_ambient_slice_fresh
    from ...core.weather_service import get_local_time_info
    from ...core.world_context_writer import (
        build_scene_visual_brief_text,
        build_world_live_context,
    )
    from ...core.world_models import DEFAULT_ROLE_NAME, utc_now_iso
except ImportError:
    from core.fog_of_war import (
        WORLD_FAMILIARITY_LABELS,
        build_anti_spoiler_hint,
        is_place_discovered,
        resolve_discovered_place_ids,
    )
    from core.indoor_3d_schema import HOUSE_STYLE_PRESETS, normalize_house_style
    from core.map_service import MapCompanionService
    from core.media_access import MediaTarget
    from core.photo_autonomy import format_photo_pin_caption, resolve_photo_pin_coords
    from core.presence_fsm import PresenceFSM
    from core.room_sync import (
        normalize_room_sync_payload as normalize_room_document,
        sanitize_daily_outfit,
        sanitize_outfit_text,
    )
    from core.services.role_scope import current_memory_target
    from core.sleep_sync import extract_sleep_state, is_ambient_slice_fresh
    from core.weather_service import get_local_time_info
    from core.world_context_writer import (
        build_scene_visual_brief_text,
        build_world_live_context,
    )
    from core.world_models import DEFAULT_ROLE_NAME, utc_now_iso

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
DEFAULT_SYNC_CAPABILITIES: frozenset[str] = frozenset(
    {
        "role_identity.read",
        "role_context.read",
        "external_state.write",
        "room_state.sync",
        "device_context.read",
    }
)
ROOM_SYNC_ORIGINS: frozenset[str] = frozenset({"map_companion", "private_companion"})

# Image/visual-brief actions that must NEVER receive indoor furniture/room background cues
# (prevents living-room sofa contamination in Cosplay / reference-edit / outfit-swap prompts).
_VISUAL_BRIEF_EXCLUDED_INTENTS: frozenset[str] = frozenset(
    {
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
    }
)

_GROUP_FORBIDDEN_CONTEXT_KEYS: frozenset[str] = frozenset(
    {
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
    }
)

_GROUP_ALLOWED_PROMPT_KEYS: frozenset[str] = frozenset(
    {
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
    }
)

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

_ALBUM_DEDUP_SETTING_KEY = "companion_external_album_dedup_v1"
_ALBUM_DEDUP_MAX_ENTRIES = 200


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


def normalize_room_sync_payload(raw: Mapping[str, Any] | None, *, default_origin: str = "private_companion"):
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
        ("activity_label", 48),
        ("game_label", 48),
        ("game_title", 48),
    ):
        val = _clean_text(raw.get(opt_key), lim)
        if val:
            out[opt_key] = val
    if not out.get("activity_label"):
        fallback_lbl = out.get("game_label") or out.get("game_title") or ""
        if fallback_lbl:
            out["activity_label"] = fallback_lbl
    raw_ttl = raw.get("ttl_seconds")
    if isinstance(raw_ttl, (int, float)) and not isinstance(raw_ttl, bool) and raw_ttl > 0:
        out["ttl_seconds"] = float(raw_ttl)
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


def _resolve_companion_api_dynamic(context: Any | None = None) -> Any | None:
    """Resolve host API while honoring monkeypatches on ``bridges.companion_bridge.discover_private_companion_api``."""
    parent_pkg = __package__.rsplit(".", 1)[0] if __package__ and "." in __package__ else "bridges"
    for mod_name in (f"{parent_pkg}.companion_bridge", "bridges.companion_bridge"):
        mod = sys.modules.get(mod_name)
        fn = getattr(mod, "discover_private_companion_api", None) if mod is not None else None
        if callable(fn):
            return fn() if context is None else fn(context)
    return getattr(active_star(context, COMPANION_ID), "extension_api", None)
