"""Unified high-level facade integrating all pure ``core/`` modules.

Exposes every logical operation defined in ``docs/API_CONTRACT.md``, manages
WebSocket subscribers, runs periodic zero-token presence ticks, and never
imports any AstrBot SDK module.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import threading
import weakref
from uuid import uuid4
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import diagnostics
from .public_scope import public_event, public_presence, public_snapshot
from .encounter_engine import EncounterEngine
from .geo_gateway import GeoGateway
from .spatial_renderer import VisionSnapshotCache
from .config_defaults import (
    DEFAULT_TILE_CACHE_MAX_MB,
    standalone_data_dir,
    normalize_auto_photo_on_arrival,
    normalize_autonomous_photo_cooldown_minutes,
    normalize_autonomous_photo_daily_limit,
    normalize_autonomous_photo_share_mode,
)
from .living_routine import LivingRoutineEngine
from .presence_fsm import PresenceFSM
from .proxy_config import (
    close_shared_http_clients,
    get_configured_proxy,
    normalize_bypass_domains,
    validate_proxy_url,
)
from .routing_engine import RoutingEngine
from .sse_hub import SSEEventHub
from .storage import MapStorage
from .weather_service import WeatherService
from .world_models import DEFAULT_ROLE_ID, DEFAULT_ROLE_NAME, PlaceNode, PresenceState, World
from .worldpack import WorldPackManager
from .offline_packs import OfflinePackManager
from .performance_tuner import TUNING_SETTING_KEY, apply_server_tuning_hot, resolve_performance_plan
from .expansion_hub import ExpansionPackHub
from .services.world_lifecycle import WorldLifecycleService
from .services.presence_travel import PresenceTravelService
from .services.user_device_sync import UserDeviceSyncService
from .services.indoor_cobuild import IndoorCobuildService
from .services.scene_media import SceneMediaService
from .services.memory_chat import MemoryChatService
from .services.runtime_config import RuntimeConfigService
from .services.wishlist import WishlistService
from .services.cocreate_service import CoCreateServiceMixin
from .services.living_experience import LivingExperienceMixin
from .private_identity import record_owner
from .journey_receipts import JourneyReceipts
from .services.role_scope import ScopeKey, UserDeviceState, current_memory_target, current_scope, has_bound_scope
from .services.common import (  # noqa: F401  (backward-compatible re-exports)
    ACTIVITY_CATEGORY_BADGES,
    AI_INDOOR_REMODEL_LLM_TIMEOUT_S,
    BASIC_SKILL_TOOL_NAMES,
    COMPANION_CORE_TOOL_NAMES,
    CONFIG_SECTION_KEYS,
    DEFAULT_CONFIG,
    DEFAULT_UNSET_CITY_LABEL,
    flatten_plugin_config,
    LEGACY_FAKE_SEED_PHOTO_IDS,
    LEGACY_LLM_TOOL_TO_DOMAIN,
    MAP_SKILL_TOOLS,
    MAP_SKILL_TOOL_NAMES,
    normalize_disabled_llm_tools,
    resolve_canonical_llm_tool_name,
    MOTION_STATE_BADGES,
    PRECISION_LABELS_ZH,
    UPDATABLE_SETTING_KEYS,
    VALID_ROUTE_LINE_MODES,
    _PHOTO_KEY_URL_RE,
    _SCENE_ART_KEY_URL_RE,
    _UNSET,
    _extract_photo_key,
    _extract_scene_art_cache_key,
    normalize_route_line_mode,
    normalize_scene_auto_cooldown,
    normalize_scene_auto_daily_limit,
)

__all__ = [
    "MapCompanionService",
    "ACTIVITY_CATEGORY_BADGES",
    "AI_INDOOR_REMODEL_LLM_TIMEOUT_S",
    "BASIC_SKILL_TOOL_NAMES",
    "COMPANION_CORE_TOOL_NAMES",
    "CONFIG_SECTION_KEYS",
    "DEFAULT_CONFIG",
    "DEFAULT_UNSET_CITY_LABEL",
    "flatten_plugin_config",
    "LEGACY_FAKE_SEED_PHOTO_IDS",
    "LEGACY_LLM_TOOL_TO_DOMAIN",
    "MAP_SKILL_TOOLS",
    "MAP_SKILL_TOOL_NAMES",
    "normalize_disabled_llm_tools",
    "resolve_canonical_llm_tool_name",
    "MOTION_STATE_BADGES",
    "PRECISION_LABELS_ZH",
    "UPDATABLE_SETTING_KEYS",
    "VALID_ROUTE_LINE_MODES",
    "_PHOTO_KEY_URL_RE",
    "_SCENE_ART_KEY_URL_RE",
    "_UNSET",
    "_extract_photo_key",
    "_extract_scene_art_cache_key",
    "normalize_route_line_mode",
    "normalize_scene_auto_cooldown",
    "normalize_scene_auto_daily_limit",
]


class MapCompanionService(
    WorldLifecycleService,
    PresenceTravelService,
    UserDeviceSyncService,
    IndoorCobuildService,
    SceneMediaService,
    MemoryChatService,
    WishlistService,
    CoCreateServiceMixin,
    LivingExperienceMixin,
    RuntimeConfigService,
):
    """Thin facade composing the 7 cohesive domain services (see ``core/services/``).

    Owns construction, outer-layer hook injection, scope sanitization, WS/SSE fan-out,
    the background tick loop and role/context resolution; every domain operation lives
    in its service module and is exposed here under its historical name.
    """

    def __init__(
        self,
        *,
        plugin_root: str | Path | None = None,
        data_dir: str | Path | None = None,
        config: Mapping[str, Any] | None = None,
        offline_weather_only: bool = False,
    ) -> None:
        self.plugin_root = Path(plugin_root) if plugin_root else Path(__file__).resolve().parent.parent
        self.data_dir = Path(data_dir) if data_dir else standalone_data_dir(self.plugin_root)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir = self.plugin_root / "assets"
        self.presets_dir = self.assets_dir / "presets"

        merged_cfg = dict(DEFAULT_CONFIG)
        if config:
            for k, v in flatten_plugin_config(config).items():
                if v is not None:
                    merged_cfg[k] = v
        # Normalize proxy_url with backward-compatible http_proxy fallback
        effective_proxy = get_configured_proxy(merged_cfg)
        if effective_proxy:
            try:
                effective_proxy = validate_proxy_url(effective_proxy)
            except ValueError:
                diagnostics.logger.warning("Ignoring invalid initial proxy_url configuration")
                effective_proxy = ""
        merged_cfg["proxy_url"] = effective_proxy
        merged_cfg["http_proxy"] = effective_proxy
        merged_cfg["proxy_bypass_domains"] = normalize_bypass_domains(
            merged_cfg.get("proxy_bypass_domains")
        )
        merged_cfg["character_avatar_mode"] = (
            "custom"
            if str(merged_cfg.get("character_avatar_mode") or "").strip().lower() == "custom"
            else "auto_sync"
        )
        merged_cfg["character_avatar_url"] = str(merged_cfg.get("character_avatar_url") or "").strip()
        self.config: dict[str, Any] = merged_cfg

        self.storage = MapStorage.for_data_dir(
            self.data_dir,
            tile_cache_max_mb=int(self.config.get("tile_cache_max_mb", DEFAULT_TILE_CACHE_MAX_MB)),
        )
        # Overlay persisted runtime preferences on top of initial config while letting
        # explicit host config.json edits override stale runtime_settings values.
        raw_flat_config = flatten_plugin_config(config) if config else {}
        host_cfg_snapshot = {k: self.config.get(k) for k in UPDATABLE_SETTING_KEYS}
        saved_settings = self.storage.load_all_settings()
        prev_host_snapshot = saved_settings.get("last_host_config_snapshot")
        has_prev_snapshot = isinstance(prev_host_snapshot, Mapping)
        host_overridden_keys: set[str] = set()
        for k in UPDATABLE_SETTING_KEYS:
            host_val = host_cfg_snapshot.get(k)
            if has_prev_snapshot and k in prev_host_snapshot:
                if host_val != prev_host_snapshot.get(k):
                    host_overridden_keys.add(k)
            elif (
                not has_prev_snapshot
                and k in raw_flat_config
                and host_val is not None
                and host_val != DEFAULT_CONFIG.get(k)
                and (k == "ui_theme" or (k in saved_settings and host_val != saved_settings.get(k)))
            ):
                host_overridden_keys.add(k)
        for k, v in saved_settings.items():
            if k not in UPDATABLE_SETTING_KEYS or v is None or k in host_overridden_keys:
                continue
            self.config[k] = v
        if host_overridden_keys:
            for k in host_overridden_keys:
                self.storage.save_setting(k, self.config.get(k))
            if "ui_theme" in host_overridden_keys:
                # Clear stale world-level theme lock on the primary role's active world when host config changes ui_theme
                primary_pres = self.storage.get_presence(self._primary_role_id())
                if primary_pres and primary_pres.world_id:
                    ws_key = f"world_settings:{primary_pres.world_id}"
                    ws_val = saved_settings.get(ws_key)
                    if isinstance(ws_val, Mapping) and ws_val.get("ui_theme"):
                        cleaned_ws = {fk: fv for fk, fv in ws_val.items() if fk != "ui_theme" and fv}
                        self.storage.save_setting(ws_key, cleaned_ws)
                    elif ws_val is True:
                        self.storage.save_setting(
                            ws_key, {"commute_realism_level": True, "world_familiarity": True}
                        )
        if not has_prev_snapshot or host_overridden_keys or prev_host_snapshot != host_cfg_snapshot:
            self.storage.save_setting("last_host_config_snapshot", host_cfg_snapshot)
        if "proxy_url" not in host_overridden_keys:
            if "proxy_url" in saved_settings and saved_settings["proxy_url"] is not None:
                self.config["http_proxy"] = str(self.config.get("proxy_url") or "")
            elif "http_proxy" in saved_settings and not str(self.config.get("proxy_url") or ""):
                self.config["proxy_url"] = str(self.config.get("http_proxy") or "")
        else:
            self.config["http_proxy"] = str(self.config.get("proxy_url") or "")
        self.config["proxy_bypass_domains"] = normalize_bypass_domains(
            self.config.get("proxy_bypass_domains")
        )
        saved_ui_route_mode = self.storage.get_ui_pref("route_line_mode")
        if "route_line_mode" in host_overridden_keys:
            norm_route = normalize_route_line_mode(self.config.get("route_line_mode", "arc_3d"))
            self.config["route_line_mode"] = norm_route
            self.storage.save_ui_pref("route_line_mode", norm_route)
        elif saved_ui_route_mode is not None:
            self.config["route_line_mode"] = normalize_route_line_mode(saved_ui_route_mode)
        else:
            self.config["route_line_mode"] = normalize_route_line_mode(
                self.config.get("route_line_mode", "arc_3d")
            )
        # Synchronize canonical scene_auto_generate with legacy auto_generate_scene_art & clamp bounds
        if "scene_auto_generate" in saved_settings and saved_settings["scene_auto_generate"] is not None:
            eff_auto = bool(saved_settings["scene_auto_generate"])
        elif "auto_generate_scene_art" in saved_settings and saved_settings["auto_generate_scene_art"] is not None:
            eff_auto = bool(saved_settings["auto_generate_scene_art"])
        elif config and "scene_auto_generate" in config and config["scene_auto_generate"] is not None:
            eff_auto = bool(config["scene_auto_generate"])
        else:
            eff_auto = bool(self.config.get("scene_auto_generate") or self.config.get("auto_generate_scene_art"))
        self.config["scene_auto_generate"] = eff_auto
        self.config["auto_generate_scene_art"] = eff_auto
        self.config["scene_auto_generate_cooldown_minutes"] = normalize_scene_auto_cooldown(
            self.config.get("scene_auto_generate_cooldown_minutes", 30)
        )
        self.config["scene_auto_generate_daily_limit"] = normalize_scene_auto_daily_limit(
            self.config.get("scene_auto_generate_daily_limit", 8)
        )
        self.config["auto_photo_on_arrival"] = normalize_auto_photo_on_arrival(
            self.config.get("auto_photo_on_arrival", False)
        )
        self.config["autonomous_photo_share_mode"] = normalize_autonomous_photo_share_mode(
            self.config.get("autonomous_photo_share_mode", "proactive_budget")
        )
        self.config["autonomous_photo_daily_limit"] = normalize_autonomous_photo_daily_limit(
            self.config.get("autonomous_photo_daily_limit", 2)
        )
        self.config["autonomous_photo_cooldown_minutes"] = normalize_autonomous_photo_cooldown_minutes(
            self.config.get("autonomous_photo_cooldown_minutes", 120)
        )
        self._active_sleep_by_role: dict[str, dict[str, Any]] = {}
        self._state_revision: int = 0
        self._autonomous_photo_moment_fn: Callable[..., Any] | None = None
        self._memory_atlas_jump_fn: Callable[..., Any] | None = None

        self.weather_service = WeatherService(
            proxy_url=str(self.config.get("proxy_url") or ""),
            proxy_bypass_domains=self.config.get("proxy_bypass_domains"),
            offline_only=offline_weather_only,
        )
        self.routing_engine = RoutingEngine(
            proxy_url=str(self.config.get("proxy_url") or ""),
            proxy_bypass_domains=self.config.get("proxy_bypass_domains"),
            amap_key=str(self.config.get("amap_js_key") or ""),
            amap_security_code=str(self.config.get("amap_security_code") or ""),
            enable_online_routing=bool(self.config.get("enable_online_routing", True)),
            storage=self.storage,
            assets_dir=self.assets_dir,
        )
        self.encounter_engine = EncounterEngine(cooldown_hours=4.0)
        self.geo_gateway = GeoGateway(self.storage, self.config)
        self.geo_gateway.set_packs_dir(self.data_dir / "packs")
        self.worldpack_mgr = WorldPackManager(self.presets_dir)
        self.offline_packs = OfflinePackManager(
            plugin_root=self.plugin_root,
            data_dir=self.data_dir,
            storage=self.storage,
            config=self.config,
        )
        self.expansion_hub = ExpansionPackHub(
            data_dir=self.data_dir,
            geocoder=self.geo_gateway.offline_geocoder,
            config=self.config,
            offline_packs=self.offline_packs,
        )
        try:
            saved_tuning = saved_settings.get(TUNING_SETTING_KEY)
            if isinstance(saved_tuning, Mapping):
                boot_plan = resolve_performance_plan(saved_tuning)
                apply_server_tuning_hot(
                    boot_plan,
                    storage=self.storage,
                    geo_gateway=self.geo_gateway,
                    config=self.config,
                )
        except Exception as exc:
            diagnostics.logger.debug("Boot performance tuning apply skipped: %s", type(exc).__name__)
        self.geo_gateway.set_offline_dem_provider(self.offline_packs.get_dem_tile)
        self.routing_engine.set_offline_route_provider(self.offline_packs.lookup_cached_route)

        # Optional outer-layer hooks (injected by bridges / main.py — zero coupling in core/)
        self._memory_recorder: Callable[..., Any] | None = None
        self._memory_updater: Callable[..., Any] | None = None
        self._memory_deleter: Callable[..., Any] | None = None
        self._memory_querier: Callable[..., list[dict[str, Any]]] | None = None
        self._memory_target_fn: Callable[..., Mapping[str, str] | None] | None = None
        self._chat_operations: weakref.WeakValueDictionary[tuple[Any, ...], asyncio.Lock] = weakref.WeakValueDictionary()
        self._daily_plan_locks = weakref.WeakValueDictionary()
        self.storage.private_owner = self.private_owner
        self.journey_receipts = JourneyReceipts(self)
        self._location_memory_querier: Callable[..., Any] | None = None
        self._story_grounding_fn: Callable[..., Any] | None = None
        self._story_arc_llm_inflight: set[str] = set()
        self._story_arc_llm_attempted: set[str] = set()
        self._memory_connected_fn: Callable[[], bool] = lambda: False
        self._memory_cache_invalidator: Callable[[], None] | None = None
        self._companion_connected_fn: Callable[[], bool] = lambda: False
        self._tunnel_status_fn: Callable[[], dict[str, Any]] = lambda: {
            "enabled": bool(self.config.get("enable_quick_tunnel", False)),
            "running": False,
            "public_url": "",
        }
        self._avatar_info_fn: Callable[..., dict[str, Any]] | None = None
        self._user_avatar_info_fn: Callable[..., dict[str, Any]] | None = None
        self._brand_icon_info_fn: Callable[..., dict[str, Any]] | None = None
        self._scene_art_info_fn: Callable[..., dict[str, Any] | None] | None = None
        self._scene_art_capabilities_fn: Callable[..., dict[str, Any] | None] | None = None
        self._scene_auto_art_trigger_fn: Callable[..., Any] | None = None
        self._role_profile_fn: Callable[[], dict[str, Any]] | None = None
        self._live_mood_fn: Callable[[], dict[str, Any] | None] | None = None
        self._companion_snapshot_fn: Callable[[], dict[str, Any] | None] | None = None
        self._memory_capsule_emitter: Callable[..., Any] | None = None
        self._art_jobs_fn: Callable[..., list[dict[str, Any]]] | None = None
        # Owner-private live state (phone GPS, trails, flight arc, trip plan, manual mood override)
        # strictly isolated per ``(user_id, role_id)`` scope — see ``core/services/role_scope.py``.
        self._user_device_states: dict[ScopeKey, UserDeviceState] = {}
        self._device_update_lock = threading.RLock()
        self._pending_device_io_lock = threading.Lock()
        self._last_mood_signature: dict[str, tuple[str, str]] = {}
        self._private_chat_binding_fn: Callable[[], dict[str, Any]] = lambda: {
            "bound": False,
            "platform": "",
            "platform_label": "私聊会话",
            "target_summary": "",
            "badge_label": "",
        }
        self._llm_callable: Callable[..., Awaitable[str]] | None = None
        self._vision_llm_callable: Callable[..., Awaitable[str]] | None = None
        self._scene_chat_handler: Callable[..., Awaitable[Any]] | None = None
        self._cep_scene_chat_handler: Callable[..., Awaitable[Any]] | None = None
        self._scene_chat_qq_sync_fn: Callable[..., Any] | None = None
        self._amap_proxy: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self._amap_proxy_available_fn: Callable[[], bool] = lambda: False
        self._presence_notify_fn: Callable[..., Any] | None = None
        self._cep_afterglow_fn: Callable[..., Any] | None = None
        self._proactive_dispatch_fn: Callable[..., Any] | None = None
        self._config_persist_fn: Callable[[dict[str, Any]], bool | None] | None = None
        try:
            self.run_data_hygiene_pass()
        except Exception as exc:
            diagnostics.logger.debug("Initial data hygiene pass skipped: %s", type(exc).__name__)
        self._llm_tool_sync_fn: Callable[[str, bool], Any] | None = None
        self._last_weather_codes: dict[tuple[str, str, str], tuple[str, str]] = {}
        self._cached_host_weather_by_place: dict[tuple[Any, ...], Any] = {}
        self._weather_observation_lock = threading.RLock()
        self._weather_candidate_lock = threading.Lock()
        self._arrival_locks: dict[str, asyncio.Lock] = {}
        self._arrival_sync_lock = threading.RLock()
        self._settings_lock = threading.RLock()

        # Real-time SSE hub, RAM-only vision cache & Zero-token Living Routine Engine
        self.sse_hub = SSEEventHub()
        self._init_cocreate_engine()
        self.living_routine = LivingRoutineEngine()
        self.vision_cache = VisionSnapshotCache()
        self._recent_room_changes: dict[tuple[str, str], tuple[str, float]] = {}
        self._ambient_soundscape: dict[tuple[str, str], dict[str, Any]] = {}
        self._pushed_room_hints: dict[str, tuple[dict[str, Any], float]] = {}
        self._pushed_mood_hints: dict[str, tuple[dict[str, Any], float]] = {}
        self._active_cobuild_sessions: dict[tuple[str, str, str], float] = {}
        self._cottage_style_sync_fn: Callable[..., Any] | None = None
        self._room_sync_fn: Callable[..., Any] | None = None
        self._room_sync_status_fn: Callable[..., dict[str, Any]] | None = None
        self._mobile_event_pusher: Callable[..., Any] | None = None
        self._routine_semantics = None
        self._routine_prototype_router: Any | None = None
        self._routine_embed_fn: Callable[..., Any] | None = None
        self._spatial_lock = threading.Lock()
        self._spatial_activities: dict[tuple[str, str, str], dict[str, Any]] = {}

        # WebSocket subscribers: set of async callbacks ``(event_type, data) -> Awaitable[None]``
        self._ws_subscribers: set[Callable[[str, dict[str, Any]], Awaitable[None]]] = set()
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._bg_task: asyncio.Task[Any] | None = None
        self._main_event_loop: asyncio.AbstractEventLoop | None = None
        self._stopped = False
        self._past_visit_hints: dict[tuple[str, str, str, str], tuple[str, float]] = {}

        # Preserve unknown and user-authored entries during versioned data repairs.
        self.storage.on_world_switched = self._notify_previous_world
        self._ensure_bootstrapped_default()
        self._sanitize_bogus_flight_edges()
        try:
            healed = self.routing_engine.heal_brouter_dirty_caches(self.storage)
            if healed.get("route_cache_healed") or healed.get("edges_healed"):
                diagnostics.logger.info(
                    "Self-healed BRouter transit durations (route_cache=%d, transit_edges=%d)",
                    healed.get("route_cache_healed", 0),
                    healed.get("edges_healed", 0),
                )
        except Exception as exc:
            diagnostics.logger.debug("Startup BRouter cache self-heal skipped: %s", type(exc).__name__)

    # ----------------------------------------------------- Lifecycle & Hooks
    def memory_target(self, role_id: str | None = None) -> Mapping[str, str] | None:
        """A bound host event supersedes the authorized private extension window."""
        target = current_memory_target()
        if target is not None or self._memory_target_fn is None:
            return target
        try:
            result = self._memory_target_fn(role_id=role_id or self._primary_role_id())
        except Exception as exc:
            diagnostics.logger.debug("Private window unavailable: %s", type(exc).__name__)
            return {}
        return result if result is None or isinstance(result, Mapping) else {}

    def private_owner(self, role_id: str | None = None) -> str | None:
        role = role_id or current_scope()[1] or self._primary_role_id()
        return record_owner(self.memory_target(role), role)

    def client_scope(self, role_id: str) -> str:
        """Opaque browser storage namespace independent of the selected world."""
        target = self.memory_target(role_id)
        return self._window_scope(role_id, target, record_owner(target, role_id))

    def _window_scope(self, role_id, target, owner) -> str:
        if not owner or not target or target.get("scope") == "group":
            return ""
        fields = [owner, role_id, target.get("authorization_version") or ""]
        return hmac.digest(self.storage.client_scope_salt, json.dumps(fields).encode(), "sha256").hex()

    def attach_hooks(
        self,
        *,
        memory_recorder: Callable[..., Any] | None = None,
        memory_updater: Any = _UNSET,
        memory_deleter: Any = _UNSET,
        memory_querier: Callable[..., list[dict[str, Any]]] | None = None,
        memory_target_fn: Any = _UNSET,
        location_memory_querier: Any = _UNSET,
        story_grounding_fn: Any = _UNSET,
        memory_connected_fn: Any = _UNSET,
        memory_atlas_jump_fn: Any = _UNSET,
        memory_cache_invalidator: Any = _UNSET,
        companion_connected_fn: Callable[[], bool] | None = None,
        tunnel_status_fn: Callable[[], dict[str, Any]] | None = None,
        amap_proxy: Any = _UNSET,
        amap_proxy_available_fn: Any = _UNSET,
        avatar_info_fn: Any = _UNSET,
        user_avatar_info_fn: Any = _UNSET,
        brand_icon_info_fn: Any = _UNSET,
        scene_art_info_fn: Any = _UNSET,
        scene_art_capabilities_fn: Any = _UNSET,
        scene_auto_art_trigger_fn: Any = _UNSET,
        role_profile_fn: Any = _UNSET,
        live_mood_fn: Any = _UNSET,
        companion_snapshot_fn: Any = _UNSET,
        memory_capsule_emitter: Any = _UNSET,
        art_jobs_fn: Any = _UNSET,
        private_chat_binding_fn: Any = _UNSET,
        llm_callable: Any = _UNSET,
        vision_llm_callable: Any = _UNSET,
        scene_chat_handler: Any = _UNSET,
        scene_chat_qq_sync_fn: Any = _UNSET,
        presence_notify_fn: Any = _UNSET,
        cep_afterglow_fn: Any = _UNSET,
        proactive_dispatch_fn: Any = _UNSET,
        config_persist_fn: Any = _UNSET,
        llm_tool_sync_fn: Any = _UNSET,
        cottage_style_sync_fn: Any = _UNSET,
        room_sync_fn: Any = _UNSET,
        room_sync_status_fn: Any = _UNSET,
        autonomous_photo_moment_fn: Any = _UNSET,
        mobile_event_pusher: Any = _UNSET,
        prototype_router: Any = _UNSET,
        routine_provider: Any = _UNSET,
        embed_fn: Any = _UNSET,
    ) -> None:
        if memory_recorder is not None:
            self._memory_recorder = memory_recorder
        if memory_updater is not _UNSET:
            self._memory_updater = memory_updater
        if memory_deleter is not _UNSET:
            self._memory_deleter = memory_deleter
        if memory_querier is not None:
            self._memory_querier = memory_querier
        if memory_target_fn is not _UNSET:
            self._memory_target_fn = memory_target_fn
        if location_memory_querier is not _UNSET:
            self._location_memory_querier = location_memory_querier
        if story_grounding_fn is not _UNSET:
            self._story_grounding_fn = story_grounding_fn
        if memory_connected_fn is not _UNSET:
            self._memory_connected_fn = memory_connected_fn or (lambda: False)
        if memory_atlas_jump_fn is not _UNSET:
            self._memory_atlas_jump_fn = memory_atlas_jump_fn
        if memory_cache_invalidator is not _UNSET:
            self._memory_cache_invalidator = memory_cache_invalidator
        if companion_connected_fn is not None:
            self._companion_connected_fn = companion_connected_fn
        if tunnel_status_fn is not None:
            self._tunnel_status_fn = tunnel_status_fn
        if avatar_info_fn is not _UNSET:
            self._avatar_info_fn = avatar_info_fn
        if user_avatar_info_fn is not _UNSET:
            self._user_avatar_info_fn = user_avatar_info_fn
        if brand_icon_info_fn is not _UNSET:
            self._brand_icon_info_fn = brand_icon_info_fn
        if scene_art_info_fn is not _UNSET:
            self._scene_art_info_fn = scene_art_info_fn
        if scene_art_capabilities_fn is not _UNSET:
            self._scene_art_capabilities_fn = scene_art_capabilities_fn
        if scene_auto_art_trigger_fn is not _UNSET:
            self._scene_auto_art_trigger_fn = scene_auto_art_trigger_fn
        if role_profile_fn is not _UNSET:
            self._role_profile_fn = role_profile_fn
        if live_mood_fn is not _UNSET:
            self._live_mood_fn = live_mood_fn
        if companion_snapshot_fn is not _UNSET:
            self._companion_snapshot_fn = companion_snapshot_fn
        if memory_capsule_emitter is not _UNSET:
            self._memory_capsule_emitter = memory_capsule_emitter
        if art_jobs_fn is not _UNSET:
            self._art_jobs_fn = art_jobs_fn
        if private_chat_binding_fn is not _UNSET and private_chat_binding_fn is not None:
            self._private_chat_binding_fn = private_chat_binding_fn
        if llm_callable is not _UNSET:
            self._llm_callable = llm_callable
        if vision_llm_callable is not _UNSET:
            self._vision_llm_callable = vision_llm_callable
        if scene_chat_handler is not _UNSET:
            self.register_scene_chat_handler(scene_chat_handler)
        if scene_chat_qq_sync_fn is not _UNSET:
            self._scene_chat_qq_sync_fn = scene_chat_qq_sync_fn
        if presence_notify_fn is not _UNSET:
            self._presence_notify_fn = presence_notify_fn
        if cep_afterglow_fn is not _UNSET:
            self._cep_afterglow_fn = cep_afterglow_fn
        if proactive_dispatch_fn is not _UNSET:
            self._proactive_dispatch_fn = proactive_dispatch_fn
        if config_persist_fn is not _UNSET:
            self._config_persist_fn = config_persist_fn
        if llm_tool_sync_fn is not _UNSET:
            self._llm_tool_sync_fn = llm_tool_sync_fn
        if cottage_style_sync_fn is not _UNSET:
            self._cottage_style_sync_fn = cottage_style_sync_fn
        if room_sync_fn is not _UNSET:
            self._room_sync_fn = room_sync_fn
        if room_sync_status_fn is not _UNSET:
            self._room_sync_status_fn = room_sync_status_fn
        if autonomous_photo_moment_fn is not _UNSET:
            self._autonomous_photo_moment_fn = autonomous_photo_moment_fn
        if mobile_event_pusher is not _UNSET:
            self._mobile_event_pusher = mobile_event_pusher
        if routine_provider is not _UNSET:
            from .routine_semantics import RoutineSemantics

            if self._routine_semantics:
                self._routine_semantics.close()
            self._routine_semantics = RoutineSemantics(routine_provider) if routine_provider else None
        if prototype_router is not _UNSET:
            self._routine_prototype_router = prototype_router
        if embed_fn is not _UNSET:
            self._routine_embed_fn = embed_fn
        if amap_proxy is not _UNSET or amap_proxy_available_fn is not _UNSET:
            proxy_cb = self._amap_proxy if amap_proxy is _UNSET else amap_proxy
            avail_cb = (
                self._amap_proxy_available_fn
                if amap_proxy_available_fn is _UNSET
                else (amap_proxy_available_fn or (lambda: False))
            )
            self._amap_proxy = proxy_cb
            self._amap_proxy_available_fn = avail_cb
            self.geo_gateway.attach_amap_proxy(
                amap_proxy=proxy_cb,
                amap_proxy_available_fn=avail_cb,
            )
            self.routing_engine.attach_amap_proxy(
                amap_proxy=proxy_cb,
                amap_proxy_available_fn=avail_cb,
            )

    def _title_scope(self, role_id: str) -> str:
        lookup = self._memory_target_fn
        if not lookup or self._stopped or self.config.get("enable_companion_bridge") is not True:
            return ""
        try:
            fresh = lookup(role_id=role_id)
            if (not fresh or fresh.get("authorized") is not True or fresh.get("scope") != "private"
                    or not all(fresh.get(k) for k in ("authorization_version", "account_id", "window_id"))
                    or "role_context.read" not in (fresh.get("capabilities") or ())):
                return ""
            scope = self._window_scope(role_id, fresh, record_owner(fresh, role_id))
            bound = current_memory_target()
            if bound and self._window_scope(role_id, bound, record_owner(bound, role_id)) != scope:
                return ""
            return scope
        except Exception as exc:
            diagnostics.logger.debug("Routine window not available: %s", type(exc).__name__)
            return ""

    def uses_title_semantics(self) -> bool:
        return bool(self._routine_semantics and str(
            self.config.get("routine_title_embedding_provider") or ""
        ).strip())

    def _resolve_routine_prototype_router(self, role_id="", *, still_current=None) -> Any | None:
        """Return optional embedding prototype router for zero-lexicon routine intent routing (Fail-Open)."""
        if self._routine_prototype_router is not None:
            return self._routine_prototype_router
        if self._routine_embed_fn is None:
            if not role_id or not self.uses_title_semantics():
                return None
            from .routine_semantics import CalendarTitleRouter

            scope = self._title_scope(role_id)
            if not scope:
                return None

            def allowed():
                return ((not still_current or still_current())
                        and self._title_scope(role_id) == scope)

            return CalendarTitleRouter(self._routine_semantics, self._main_event_loop, scope, allowed)
        try:
            from .prototype_router import (
                ROUTINE_INTENT_PROTOTYPE_ROUTES,
                get_cached_prototype_router,
            )

            return get_cached_prototype_router(
                "routine_intent",
                ROUTINE_INTENT_PROTOTYPE_ROUTES,
                self._routine_embed_fn,
            )
        except Exception as exc:
            diagnostics.logger.debug("Routine prototype router unavailable; failing open: %s", type(exc).__name__)
            return None

    def register_cep_scene_chat_handler(self, handler: Callable[..., Awaitable[Any]] | None) -> None:
        """Install the CEP v1 map-owned whisper router (protected from legacy ``together`` overwrites)."""
        self._cep_scene_chat_handler = handler
        self._scene_chat_handler = handler

    def unregister_cep_scene_chat_handler(self, handler: Callable[..., Awaitable[Any]] | None = None) -> None:
        """Remove the CEP v1 whisper router cleanly during bridge teardown."""
        current_cep = self._cep_scene_chat_handler
        if handler is None or current_cep is handler:
            self._cep_scene_chat_handler = None
            if handler is None or self._scene_chat_handler is handler or self._scene_chat_handler is current_cep:
                self._scene_chat_handler = None

    def register_scene_chat_handler(
        self,
        handler: Callable[..., Awaitable[Any]] | None,
        *,
        force: bool = False,
    ) -> bool:
        """Register an optional unified persona chat handler (protected while CEP v1 router is active)."""
        if self._cep_scene_chat_handler is not None and not force:
            if handler is self._cep_scene_chat_handler:
                return True
            diagnostics.logger.debug("Ignoring external register_scene_chat_handler while CEP v1 whisper router is active")
            return False
        self._scene_chat_handler = handler
        return True

    @staticmethod
    def _normalize_scope(payload: Mapping[str, Any] | None = None, default: str = "private") -> str:
        raw = ""
        if isinstance(payload, Mapping):
            raw = str(payload.get("scope") or payload.get("scope_kind") or "")
        val = (raw or default or "private").strip().lower()
        return "group" if val == "group" else "private"

    def bump_state_revision(self) -> int:
        self._state_revision += 1
        return self.current_state_revision()

    def current_state_revision(self) -> int:
        """Monotonic revision combining durable SQLite writes, SSE seq, and in-memory bumps."""
        db_rev = int(getattr(self.storage, "write_revision", 0) or 0)
        sse_seq = int(getattr(self.sse_hub, "latest_seq", 0) or 0)
        return db_rev + sse_seq + self._state_revision

    _sanitize_presence_for_group = staticmethod(public_presence)
    _sanitize_snapshot_for_group = staticmethod(public_snapshot)

    def _event_presence_is_wishlist(self, data: Mapping[str, Any]) -> bool:
        if data.get("_is_wishlist_place"):
            return True
        pres = data.get("presence") if isinstance(data.get("presence"), Mapping) else None
        snap = data.get("scene_snapshot") if isinstance(data.get("scene_snapshot"), Mapping) else None
        pin = data.get("pin") if isinstance(data.get("pin"), Mapping) else None
        mem = data.get("memory") if isinstance(data.get("memory"), Mapping) else None
        if pres is not None and pres.get("_is_wishlist_place"):
            return True
        if snap is not None and str(snap.get("place_kind") or "").strip().lower() == "wishlist":
            return True
        wid = str(
            (pres.get("world_id") if pres else "")
            or (snap.get("world_id") if snap else "")
            or (pin.get("world_id") if pin else "")
            or (mem.get("world_id") if mem else "")
            or data.get("world_id")
            or ""
        ).strip()
        if not wid:
            return False
        candidate_pids: list[str] = []
        if pres is not None:
            candidate_pids.append(str(pres.get("current_place_id") or "").strip())
            tr = pres.get("transit") if isinstance(pres.get("transit"), Mapping) else None
            if tr is not None:
                candidate_pids.append(str(tr.get("from_place_id") or "").strip())
                candidate_pids.append(str(tr.get("to_place_id") or "").strip())
        tp = data.get("transit_progress") if isinstance(data.get("transit_progress"), Mapping) else None
        if tp is not None:
            candidate_pids.append(str(tp.get("from_place_id") or "").strip())
            candidate_pids.append(str(tp.get("to_place_id") or "").strip())
        if snap is not None:
            candidate_pids.append(str(snap.get("place_id") or "").strip())
            str_tr = snap.get("transit") if isinstance(snap.get("transit"), Mapping) else None
            if str_tr is not None:
                candidate_pids.append(str(str_tr.get("from_place_id") or "").strip())
                candidate_pids.append(str(str_tr.get("to_place_id") or "").strip())
        if pin is not None:
            candidate_pids.append(str(pin.get("place_id") or "").strip())
        if mem is not None:
            candidate_pids.append(str(mem.get("place_id") or "").strip())
        if data.get("place_id"):
            candidate_pids.append(str(data.get("place_id") or "").strip())
        # Pure-memory O(1) lookup against MapStorage's wishlist index (0 SQLite I/O on the event loop).
        lookup = getattr(self.storage, "is_wishlist_place_cached", None)
        if callable(lookup):
            for pid in dict.fromkeys(p for p in candidate_pids if p):
                if lookup(wid, pid):
                    return True
        return False

    def sanitize_event_for_scope(
        self, event_type: str, data: Mapping[str, Any], *, scope_kind: str = "private",
    ) -> dict[str, Any] | None:
        if not isinstance(data, Mapping):
            return None
        if str(scope_kind).strip().lower() == "private":
            return {
                k: v
                for k, v in data.items()
                if k not in ("_record_owner", "_window_scope", "_is_wishlist_place", "scope_user_id")
            }
        ev_data = data
        if "_is_wishlist_place" not in data and self._event_presence_is_wishlist(data):
            ev_data = {**data, "_is_wishlist_place": True}
        return public_event(event_type, ev_data)

    def event_filter(
        self, *, role_id: str | None = None, world_id: str | None = None,
    ) -> Callable[[Mapping[str, Any]], bool]:
        """Bind an event stream to one verified owner context and one active world."""
        primary = self._primary_role_id()
        uid, bound_role = current_scope()
        rid = str(role_id or bound_role or primary).strip()
        position = self.storage.get_presence(rid)
        wid = str(world_id or (position.world_id if position else "")).strip()
        world = self.storage.get_world(wid) if wid else None
        if not world or world.role_id != rid or (bound_role and bound_role != rid):
            raise ValueError("当前角色或世界不可用，请刷新。")
        primary_view = rid == primary and not uid and position and position.world_id == wid
        binding = self.memory_target(rid)
        bound_uid = str((binding or {}).get("user_id") or "").strip()
        viewer = record_owner(binding, rid)
        window = self._window_scope(rid, binding, viewer)
        bound_window = current_memory_target() is not None
        lookup = self._memory_target_fn

        def accepts(payload: Mapping[str, Any]) -> bool:
            if lookup is not self._memory_target_fn:
                return False
            if not bound_window and lookup is not None:
                try:
                    fresh = lookup(role_id=rid)
                except Exception:
                    return False
                if (not fresh or record_owner(fresh, rid) != viewer
                        or self._window_scope(rid, fresh, viewer) != window):
                    return False
            if "_window_scope" in payload and payload["_window_scope"] != window:
                return False
            if "_record_owner" in payload and (not viewer or payload["_record_owner"] != viewer):
                return False
            owner = str(payload.get("scope_user_id") or "").strip()
            if owner and owner != uid and not (primary_view and bound_uid and owner == bound_uid):
                return False
            roles = {str(payload.get(key)) for key in ("scope_role_id", "role_id") if payload.get(key)}
            worlds = {str(payload["world_id"])} if payload.get("world_id") else set()
            for key in ("scene_snapshot", "presence", "world", "pin", "memory", "proposal", "indoor_space"):
                item = payload.get(key)
                if isinstance(item, Mapping):
                    if item.get("role_id"):
                        roles.add(str(item["role_id"]))
                    if item.get("world_id"):
                        worlds.add(str(item["world_id"]))
            if (roles and roles != {rid}) or (worlds and worlds != {wid}):
                return False
            if uid and not owner:
                return False
            return bool(worlds or (roles and position and position.world_id == wid) or primary_view)

        return accepts

    def subscribe_ws(self, callback: Callable[[str, dict[str, Any]], Awaitable[None]]) -> None:
        self._ws_subscribers.add(callback)
        if self._main_event_loop is None or self._main_event_loop.is_closed():
            try:
                self._main_event_loop = asyncio.get_running_loop()
            except RuntimeError:
                pass

    def unsubscribe_ws(self, callback: Callable[[str, dict[str, Any]], Awaitable[None]]) -> None:
        self._ws_subscribers.discard(callback)

    def publish_sse_event(self, event_type: str, data: Mapping[str, Any]) -> int:
        """Publish an event immediately to all connected SSE subscribers (non-blocking, bounded)."""
        return self.sse_hub.publish(
            event_type,
            self._event_payload(event_type, dict(data)),
            sanitizer=lambda ev, payload, sc: self.sanitize_event_for_scope(ev, payload, scope_kind=sc),
        )

    def _notify_previous_world(self, role_id: str, world_id: str) -> None:
        self._schedule_broadcast("sync_required", {
            "role_id": role_id, "world_id": world_id, "sync_required": True,
            "reason": "active_world_changed",
        })

    def _record_broadcast(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        """Stamp a single record for websocket delivery, SSE and later polling."""
        kind = {"scene_update": "presence_updated", "art_job_update": "art_job_updated"}.get(event_type, event_type)
        payload = self._event_payload(kind, data)
        payload["seq"] = self.sse_hub.publish(
            kind, payload, return_sequence=True,
            sanitizer=lambda ev, item, scope: self.sanitize_event_for_scope(ev, item, scope_kind=scope),
        )
        self._forward_mobile_event(event_type, payload)
        return payload

    _PRIVATE_EVENTS = {
        "photo_pinned": "pin", "photo_pin_updated": "pin", "photo_pin_deleted": "pin",
        "memory_added": "memory", "memory_deleted": "memory", "album_updated": "entry",
        "art_job_update": "job", "art_job_updated": "job",
    }

    def _event_payload(self, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        """Keep private bytes, captions and prompts out of event queues and replay history."""
        if event_type == "user_device_update":
            # Replay carries only a refresh signal. Coordinates can be revoked before delivery.
            scene = data.get("scene_snapshot") or {}
            data = {"role_id": scene.get("role_id") or self._scoped_role_id() or self._primary_role_id(),
                    "world_id": scene.get("world_id"), "sync_required": True}
        field = self._PRIVATE_EVENTS.get(event_type)
        if field:
            record = data.get(field)
            row = record if isinstance(record, Mapping) else data
            if field in ("entry", "job") or row.get("visibility") != "public":
                notice = {
                    k: row.get(k) or data.get(k) for k in
                    ("pin_id", "photo_id", "memory_id", "entry_id", "job_id", "role_id", "world_id",
                     "place_id", "scope_user_id", "scope_role_id")
                    if row.get(k) or data.get(k)
                }
                if field == "job":
                    job_kind = row.get("kind") or data.get("kind")
                    job_status = row.get("status") or data.get("status")
                    if job_kind:
                        notice["kind"] = job_kind
                    if job_status:
                        notice["status"] = job_status
                data = {
                    **notice, "event_id": data.get("event_id") or uuid4().hex,
                    "revision": data.get("revision") or self.current_state_revision(),
                    "action": data.get("action") or row.get("status") or event_type,
                }
        data = {**data, "_is_wishlist_place": bool(self._event_presence_is_wishlist(data))}
        return self._tag_event_scope({
            **data, "event_id": data.get("event_id") or uuid4().hex, "event_kind": event_type,
        })

    def _tag_event_scope(self, data: dict[str, Any]) -> dict[str, Any]:
        """Tag events emitted inside a non-primary `(user_id, role_id)` scope so clients can filter."""
        user_id, role_key = current_scope()
        rid = str(data.get("role_id") or role_key or self._primary_role_id())
        target = self.memory_target(rid)
        owner = record_owner(target, rid)
        data = {**data, "_record_owner": owner, "_window_scope": self._window_scope(rid, target, owner)}
        if not (user_id or role_key) or not isinstance(data, dict):
            return data
        return {**data, "scope_user_id": user_id, "scope_role_id": role_key}

    _MOBILE_WS_FORWARD_EVENTS: frozenset[str] = frozenset({
        "room_cobuild_delta",
        "room_proposal_created",
        "room_proposal_decided",
        "indoor_layout_updated",
        "photo_pinned",
        "memory_added",
        "presence_changed",
    })

    def _forward_mobile_event(self, event_type: str, data: dict[str, Any]) -> None:
        if event_type not in self._MOBILE_WS_FORWARD_EVENTS:
            return
        pusher = self._mobile_event_pusher
        if not callable(pusher):
            return
        try:
            pusher(
                event_type,
                {k: v for k, v in data.items() if k not in ("_record_owner", "_window_scope", "_is_wishlist_place")},
            )
        except Exception as exc:
            diagnostics.logger.debug("Mobile WS event forward '%s' skipped: %s", event_type, type(exc).__name__)

    async def broadcast_event(self, event_type: str, data: dict[str, Any]) -> None:
        data = self._record_broadcast(event_type, data)
        await self._broadcast_ws_only(event_type, data)

    def set_main_event_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        """Register the main asyncio event loop for worker-thread coroutine scheduling."""
        self._main_event_loop = loop

    def _track_bg_task(self, task: asyncio.Task[Any]) -> asyncio.Task[Any]:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _schedule_broadcast(self, event_type: str, data: dict[str, Any]) -> None:
        data = self._record_broadcast(event_type, data)
        if not self._ws_subscribers:
            return
        try:
            loop = asyncio.get_running_loop()
            self._track_bg_task(loop.create_task(self._broadcast_ws_only(event_type, data)))
            return
        except RuntimeError:
            pass
        main_loop = self._main_event_loop
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._broadcast_ws_only(event_type, data), main_loop)
            except Exception:
                pass

    async def _broadcast_ws_only(self, event_type: str, data: dict[str, Any]) -> None:
        if not self._ws_subscribers:
            return
        subs = list(self._ws_subscribers)
        dead: list[Callable[[str, dict[str, Any]], Awaitable[None]]] = []

        async def _send_one(cb: Callable[[str, dict[str, Any]], Awaitable[None]]) -> None:
            try:
                await asyncio.wait_for(cb(event_type, data), timeout=3.0)
            except Exception:
                dead.append(cb)

        await asyncio.gather(*(_send_one(cb) for cb in subs), return_exceptions=True)
        for cb in dead:
            self._ws_subscribers.discard(cb)

    async def start_background_loop(self, interval_seconds: float = 5.0) -> None:
        try:
            self._main_event_loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        if self._bg_task is not None and not self._bg_task.done():
            return
        self._stopped = False
        self.expansion_hub.resume()
        self.geo_gateway.resume_probes()

        async def _runner() -> None:
            while not self._stopped:
                try:
                    await asyncio.sleep(max(1.0, float(interval_seconds)))
                    await self.tick()
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    diagnostics.logger.debug("Background map tick warning: %s", type(exc).__name__)

        self._bg_task = asyncio.create_task(_runner(), name="map_companion_tick")

    async def stop_background_loop(self) -> None:
        self._stopped = True
        if self._bg_task is not None:
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
            self._bg_task = None
        pending = list(self._bg_tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        flush_fn = getattr(self, "flush_pending_device_io", None)
        if callable(flush_fn):
            try:
                await asyncio.to_thread(flush_fn)
            except Exception:
                pass
        self.sse_hub.close_all()
        await self.expansion_hub.close()
        await self.geo_gateway.shutdown_probes()
        self.geo_gateway.offline_geocoder.close()
        await self.geo_gateway.shutdown_prefetch()
        await self.offline_packs.close()
        await close_shared_http_clients()

    def close(self) -> None:
        self._stopped = True
        if self._routine_semantics:
            self._routine_semantics.close()
        self._routine_embed_fn = self._routine_prototype_router = None
        flush_fn = getattr(self, "flush_pending_device_io", None)
        if callable(flush_fn):
            try:
                flush_fn()
            except Exception:
                pass
        self.geo_gateway.offline_geocoder.close()
        self.storage.close()

    # ---------------------------------------------------- Default Boot Helper
    def _connected_role_profile(self) -> dict[str, Any]:
        """Pull live character profile from private_companion, or fall back to AstrBot native Persona."""
        fallback_id = str(self.config.get("default_role_id") or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        fallback_name = str(self.config.get("default_role_name") or DEFAULT_ROLE_NAME).strip() or DEFAULT_ROLE_NAME
        if callable(self._role_profile_fn):
            try:
                info = self._role_profile_fn()
                if isinstance(info, Mapping) and (
                    info.get("connected")
                    or info.get("native_persona_available")
                    or str(info.get("persona_text") or info.get("persona") or "").strip()
                    or str(info.get("role_name") or "").strip()
                ):
                    persona_val = str(info.get("persona") or info.get("persona_text") or "").strip()
                    return {
                        "connected": bool(info.get("connected")),
                        "native_persona_available": bool(info.get("native_persona_available")),
                        "persona_source": str(
                            info.get("persona_source")
                            or ("private_companion" if info.get("connected") else "astrbot_native_persona")
                        ),
                        "role_id": str(info.get("role_id") or fallback_id).strip() or fallback_id,
                        "role_name": str(info.get("role_name") or fallback_name).strip() or fallback_name,
                        "persona": persona_val,
                        "persona_text": persona_val,
                        "appearance_hint": str(
                            info.get("appearance_hint")
                            or info.get("image_identity_hint")
                            or info.get("appearance")
                            or ""
                        ).strip(),
                        "city": str(info.get("city") or "").strip(),
                        "world_hint": str(info.get("world_hint") or "").strip(),
                        "timezone_mode": str(info.get("timezone_mode") or "").strip().lower(),
                        "effective_role_timezone": str(info.get("effective_role_timezone") or "").strip(),
                    }
            except Exception as exc:
                diagnostics.logger.debug("Role profile hook fallback: %s", type(exc).__name__)
        return {
            "connected": False,
            "native_persona_available": False,
            "persona_source": "default",
            "role_id": fallback_id,
            "role_name": fallback_name,
            "persona": "",
            "persona_text": "",
            "city": "",
            "world_hint": "",
            "timezone_mode": "",
            "effective_role_timezone": "",
        }

    def _private_chat_binding_info(self) -> dict[str, Any]:
        if callable(self._private_chat_binding_fn):
            try:
                info = self._private_chat_binding_fn()
                if isinstance(info, Mapping):
                    return dict(info)
            except Exception as exc:
                diagnostics.logger.debug("Private chat binding hook fallback: %s", type(exc).__name__)
        return {
            "bound": False,
            "platform": "",
            "platform_label": "私聊会话",
            "target_summary": "",
            "badge_label": "",
        }

    # ------------------------------------------------- Role / Scope Resolution
    _ROLE_ALIASES_SETTING_KEY = "role_aliases"
    _OPAQUE_COMPANION_ROLE_RE = re.compile(r"^role-(?:[0-9a-zA-Z]+-)?[0-9a-f]{6,}$")

    def _primary_role_id(self) -> str:
        configured = str(self.config.get("default_role_id") or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        storage = getattr(self, "storage", None)
        if storage is not None:
            try:
                if not storage.list_worlds(configured):
                    owners = {w.role_id for w in storage.list_worlds() if w.role_id}
                    if len(owners) == 1:
                        return next(iter(owners))
            except Exception:
                pass
        return configured

    def _role_aliases(self) -> dict[str, str]:
        raw = self.storage.get_setting(self._ROLE_ALIASES_SETTING_KEY, {})
        return {str(k): str(v) for k, v in raw.items() if k and v} if isinstance(raw, Mapping) else {}

    def _remember_role_alias(self, alias_rid: str, canonical_rid: str) -> None:
        alias_clean = str(alias_rid or "").strip()
        canon_clean = str(canonical_rid or "").strip()
        if not alias_clean or not canon_clean or alias_clean == canon_clean:
            return
        aliases = self._role_aliases()
        if aliases.get(alias_clean) != canon_clean:
            aliases[alias_clean] = canon_clean
            self.storage.save_setting(self._ROLE_ALIASES_SETTING_KEY, aliases)
        # Orphaned legacy positions remain available for owner review.

    def resolve_alias_for_canonical_role(self, canonical_rid: str | None) -> str:
        """Reverse-lookup persisted ``role_aliases``: map world ``role_id`` -> host PC ``role_id``."""
        target = str(canonical_rid or "").strip()
        if not target:
            target = self._primary_role_id()
        aliases = self._role_aliases()
        for alias_rid, mapped_canon in aliases.items():
            if mapped_canon == target and alias_rid != target:
                return alias_rid
        return ""

    def resolve_canonical_role_id(
        self,
        role_id: str | None = None,
        *,
        world_id: str | None = None,
    ) -> str:
        """Resolve a requested ``role_id`` onto its canonical presence row.

        * empty / WebUI default role -> primary role;
        * the connected companion's own ``role-<hash>`` (or a single-owner opaque
          ``role-<hex>`` alias before any second role exists) -> primary role,
          bound once in ``role_aliases`` so subsequent distinct roles never collapse;
        * every other distinct role keeps its own identity (zero single-owner
          collapsing onto ``"companion"``) and gets an isolated world on first use.
        """
        default_rid = self._primary_role_id()
        req_rid = str(role_id or "").strip()
        if not req_rid or req_rid == default_rid:
            return default_rid

        # Dedicated worlds keep independent multi-role presence isolation
        if self.storage.list_worlds(req_rid):
            return req_rid

        aliases = self._role_aliases()
        alias_target = aliases.get(req_rid)
        if alias_target:
            return alias_target

        profile = self._connected_role_profile()
        conn_rid = str(profile.get("role_id") or "").strip()
        if profile.get("connected") and conn_rid and req_rid == conn_rid:
            world_owners = {w.role_id for w in self.storage.list_worlds() if w.role_id}
            target_rid = (
                default_rid
                if (not world_owners or default_rid in world_owners)
                else (next(iter(world_owners)) if len(world_owners) == 1 else default_rid)
            )
            self._remember_role_alias(req_rid, target_rid)
            return target_rid

        # Backward-compat single-alias binding ONLY for the first opaque companion hash
        # ``role-<hex>`` / ``role-<account>-<hex>`` when only one world owner exists (including
        # single-world legacy migrations with a stale orphan ``presence_state`` row for ``req_rid``
        # that owns no world). Multi-world / multi-role setups stay 100% isolated.
        if self._OPAQUE_COMPANION_ROLE_RE.match(req_rid):
            world_owners = {w.role_id for w in self.storage.list_worlds() if w.role_id}
            presence_owners = {p.role_id for p in self.storage.list_presences() if p.role_id}
            sole_target = (
                default_rid
                if world_owners <= {default_rid}
                else (next(iter(world_owners)) if len(world_owners) == 1 else "")
            )
            if (
                sole_target
                and sole_target not in aliases.values()
                and self.storage.get_presence(sole_target) is not None
                and presence_owners <= {sole_target, req_rid}
            ):
                self._remember_role_alias(req_rid, sole_target)
                return sole_target

        return req_rid

    def scope_role_key(self, role_id: str | None) -> str:
        """Canonical per-role scope key: ``""`` for the primary role, else the canonical id."""
        rid = self.resolve_canonical_role_id(role_id)
        return "" if rid == self._primary_role_id() else rid

    def _scoped_role_id(self) -> str | None:
        """Canonical role bound by the active :func:`role_scoped` entry point (``None`` = unbound)."""
        if not has_bound_scope():
            return None
        role_key = current_scope()[1]
        return role_key or self._primary_role_id()

    def _scoped_device_state(self) -> UserDeviceState:
        """Owner-private live state of the active ``(user_id, role_id)`` scope."""
        key = current_scope()
        state = self._user_device_states.get(key)
        if state is None:
            state = self._user_device_states[key] = UserDeviceState()
        return state

    def resolve_active_context(
        self,
        role_id: str | None = None,
        world_id: str | None = None,
        *,
        auto_advance_commute: bool = True,
        skip_host_reentry: bool = False,
    ) -> tuple[str, World, PresenceState, PlaceNode]:
        """Resolve ``(role_id, world, presence, current_place)`` safely with zero None crashes."""
        if not role_id:
            role_id = self._scoped_role_id()
        rid = self.resolve_canonical_role_id(role_id, world_id=world_id)
        is_primary = rid == self._primary_role_id()
        presence = self.storage.get_presence(rid)
        world: World | None = None
        if world_id:
            world = self.storage.get_world(world_id)
            if world is None or world.role_id != rid:
                raise ValueError("目标世界已变更，请刷新后重新选择。")
        elif presence is not None:
            world = self.storage.get_world(presence.world_id)
            if world and world.role_id != rid:
                world = None
        if world is None:
            worlds = self.storage.list_worlds(rid)
            world = worlds[0] if worlds else self._bootstrap_world_for_role(rid)
        preview = bool(world_id and (presence is None or presence.world_id != world.world_id))

        # Dynamically reflect the connected companion's real name on the primary role's placeholder world
        if (
            not skip_host_reentry
            and is_primary
            and (not world.role_name or world.role_name == DEFAULT_ROLE_NAME)
        ):
            profile = self._connected_role_profile()
            if profile["connected"] and profile["role_name"]:
                world = replace(world, role_name=profile["role_name"])

        presence = self._ensure_presence_for_world(rid, world, preview=preview)
        if preview:
            place = self.storage.get_place(world.world_id, presence.current_place_id)
            if place is None:
                raise ValueError("预览世界中没有可用的地点。")
            return rid, world, presence, place
        # Advance live commute if needed (serialized across threads to prevent duplicate arrivals)
        if auto_advance_commute and presence.state == "commuting":
            with self._arrival_sync_lock:
                fresh_p = self.storage.get_presence(rid) or presence
                if fresh_p.world_id != world.world_id:
                    raise ValueError("当前世界已切换，请刷新后重试。")
                if fresh_p.state == "commuting" and fresh_p.transit:
                    updated, arrived = PresenceFSM.advance_commute(fresh_p)
                    if arrived:
                        presence, _, _ = self._complete_arrival_sync(world, updated)
                    elif updated.updated_at != fresh_p.updated_at:
                        presence = self.storage.upsert_presence(updated)
                    else:
                        presence = fresh_p
                else:
                    presence = fresh_p

        place = self.storage.get_place(world.world_id, presence.current_place_id)
        if place is None:
            places = self.storage.list_places(world.world_id)
            place = places[0]
            presence = self.storage.upsert_presence(
                replace(presence, current_place_id=place.place_id, current_lat=place.lat, current_lng=place.lng)
            )
        return rid, world, presence, place

    def poll_sse_events(
        self,
        *,
        since_seq: int = 0,
        scope: str = "private",
        limit: int = 64,
        role_id: str | None = None,
        world_id: str | None = None,
        server_boot_id: str = "",
    ) -> dict[str, Any]:
        """Poll bounded SSE ring buffer for Dashboard iframe near-real-time co-build updates."""
        eff_scope = "private" if str(scope).strip().lower() == "private" else "group"
        return self.sse_hub.poll_events(
            since_seq=since_seq, server_boot_id=server_boot_id,
            accepts=self.event_filter(role_id=role_id, world_id=world_id),
            scope_kind=eff_scope,
            sanitizer=lambda ev, payload, sc: self.sanitize_event_for_scope(ev, payload, scope_kind=sc),
            limit=limit,
        )
