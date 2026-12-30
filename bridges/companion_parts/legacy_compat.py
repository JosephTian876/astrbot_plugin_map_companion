"""Host registration/unregistration lifecycle and legacy WorldProvider callback compatibility mixin."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from .. import diagnostics
try:
    from ...core.services.role_scope import bind_scope, current_memory_target, current_scope
except ImportError:
    from core.services.role_scope import bind_scope, current_memory_target, current_scope
from .helpers import (
    PLUGIN_ID,
    ROOM_SYNC_SCHEMA,
    _OPTIONAL_PROVIDER_CALLBACKS,
    ExtensionWindow,
    PeerCapabilities,
    PresenceFSM,
    RoleReader,
    discard_awaitable,
    normalize_spatial_interaction,
    probe_callable,
    settle_awaitable,
)


class LegacyCompatMixin:
    """Host registration/unregistration, schedule commits, proactive polling, presence/device/sleep callbacks."""

    _CALENDAR_FIELDS = (
        "calendar_date",
        "calendar_timezone",
        "calendar_revision",
        "calendar_complete",
        "calendar_source",
    )

    # -------------------------------------------------- Host Registration & Teardown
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
                self._host_api is host_api
                or (isinstance(self._host_api, ExtensionWindow) and self._host_api.matches(host_api))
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
                    generation == self._host_generation
                    and self._is_enabled_fn()
                    and self._is_ready_fn()
                    and self.service.config.get("enable_companion_bridge", True)
                    and self._is_host_api_alive(raw_api)
                    and (host_api is not None or self._discover_host() is raw_api)
                )

            def _default_user_id() -> str:
                mem_t = current_memory_target() or {}
                if mem_t.get("scope") == "group":
                    return ""
                uid = str(mem_t.get("user_id") or "").strip()
                if uid:
                    return uid
                scoped_uid, _ = current_scope()
                if scoped_uid:
                    return str(scoped_uid).strip()
                raw_owners = self.service.config.get("owner_user_ids")
                if isinstance(raw_owners, (list, tuple)):
                    clean_owners = [str(u or "").strip() for u in raw_owners if str(u or "").strip()]
                    if len(clean_owners) == 1:
                        return clean_owners[0]
                return ""

            api = ExtensionWindow(
                raw_api,
                plugin=plugin_obj,
                primary_role=self.service._primary_role_id(),
                active=active,
                default_user_id_fn=_default_user_id,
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
                        self._accepted_callbacks = frozenset(
                            k for k in _OPTIONAL_PROVIDER_CALLBACKS if k in accepted_kwargs
                        )
                        legacy_ok = True
                    except Exception as exc:
                        diagnostics.logger.warning(
                            "Failed to register WorldProvider with private_companion: %s", type(exc).__name__
                        )
                else:
                    diagnostics.logger.debug("register_world_provider requires unsupported params %s", sorted(missing))

        # Tier-0 upstream vanilla private_companion readonly-snapshot fallback bridge:
        # Connects out-of-the-box for ordinary AstrBot Marketplace users running vanilla private_companion
        # without CEP hooks or legacy WorldProvider, while keeping standalone context injection active.
        tier0_ok = False
        if not cep_ok and not legacy_ok:
            has_tier0 = (
                caps.first(
                    (
                        "get_companion_snapshot",
                        "get_role_context_snapshot",
                        "get_role_profile",
                        "get_active_role_profile",
                        "get_companion_mood",
                        "get_live_mood",
                    )
                )
                is not None
            )
            if has_tier0:
                self._tier0_readonly_mode = True
                tier0_ok = True

        if isinstance(api, ExtensionWindow):
            self._cep_mode = True
            cep_ok = True
        if not cep_ok and not legacy_ok and not tier0_ok:
            diagnostics.logger.debug(
                "private_companion detected without CEP/WorldProvider/readonly snapshot; running standalone"
            )
            return False

        self._host_api = api
        if isinstance(api, ExtensionWindow):
            self.service.attach_hooks(
                memory_target_fn=lambda role_id="": self._window_target(
                    role_id=role_id,
                    user_id=current_scope()[0],
                )
            )
        self._explicit_host_api = host_api is not None
        self.clear_caches()
        if tier0_ok:
            generation = self._host_generation
            self._reader = RoleReader(
                api,
                primary=self.service._primary_role_id(),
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

    def unregister(self, *, _close_mount: bool = True, _defer_device_io: bool = False) -> bool:
        with self._connection_lock:
            return self._unregister_host(_close_mount=_close_mount, _defer_device_io=_defer_device_io)

    def _unregister_host(self, *, _close_mount: bool = True, _defer_device_io: bool = False) -> bool:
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

        # Advance host generation FIRST so any in-flight refresh or listener immediately
        # sees the disconnect and cannot re-populate cleared caches.
        self._host_generation += 1

        def _cancel_task_safe(task_obj: Any) -> None:
            try:
                if task_obj is None or task_obj.done():
                    return
                t_loop = task_obj.get_loop() if callable(getattr(task_obj, "get_loop", None)) else None
                try:
                    cur_loop = asyncio.get_running_loop()
                except RuntimeError:
                    cur_loop = None
                if (
                    t_loop is not None
                    and t_loop is not cur_loop
                    and not t_loop.is_closed()
                    and t_loop.is_running()
                ):
                    t_loop.call_soon_threadsafe(task_obj.cancel)
                else:
                    task_obj.cancel()
            except Exception:
                pass

        globe_tasks_to_cancel: list[Any] = []
        with self._cache_lock:
            globe_tasks = getattr(self, "_globe_refresh_tasks", None)
            if isinstance(globe_tasks, dict) and globe_tasks:
                globe_tasks_to_cancel = list(globe_tasks.values())
                globe_tasks.clear()
        for t in globe_tasks_to_cancel:
            _cancel_task_safe(t)

        bg_tasks = getattr(self, "_cep_bg_tasks", None)
        if isinstance(bg_tasks, set) and bg_tasks:
            for t in list(bg_tasks):
                _cancel_task_safe(t)
            bg_tasks.clear()

        self.service.update_user_device_context(None, defer_io=_defer_device_io)
        self.clear_caches()
        with self._cache_lock:
            self._window_keys.clear()
            self._state_leases.clear()
            self._activity_summaries.clear()
            self._room_sync_receipts.clear()
            self._reconciled_role_alias_pairs.clear()
        with self._connection_lock:
            self._last_granted_capabilities = frozenset()
            self._last_permission_version = ""
            self._avatar_synced_grant_version = ""
            self._avatar_heal_fail_streak = 0
            self._avatar_heal_backoff_until = 0.0
        self._reader = None
        self._resolved_user_id = ""
        self._resolved_role_id = ""
        self._pc_to_map_role_id.clear()
        self._map_to_pc_role_id.clear()
        self._last_reconcile_mono = 0.0
        api = self._host_api
        if isinstance(api, ExtensionWindow):
            self.service.attach_hooks(memory_target_fn=None)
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
        res = self.unregister(_close_mount=False, _defer_device_io=True)
        flush_fn = getattr(self.service, "flush_pending_device_io", None)
        if callable(flush_fn):
            await asyncio.to_thread(flush_fn)
        if mount is not None:
            await mount.aclose()
        return res

    # ------------------------------------------ Task Model Route & Outbound Events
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
                role_id=str(data.get("role_id") or ""),
                user_id=user_id or str(data.get("scope_user_id") or ""),
            )
            if not target or "external_state.write" not in target["capabilities"]:
                return 0
            world_id = str(data.get("world_id") or "")
            if not world_id:
                return 0
            kind = {
                "photo_pinned": "album",
                "memory_added": "memory",
                "presence_changed": "presence",
                "itinerary_updated": "schedule",
                "world_updated": "world",
            }.get(ev, "layout")
            notice = {
                "event_id": str(data.get("event_id") or uuid4().hex),
                "revision": int(data.get("revision") or self.service.current_state_revision()),
                "world_id": world_id,
                "role_id": target["role_id"],
                "scope": "private",
                "kind": kind,
            }
            result = callback(
                event_type="ext.map.map_changed",
                payload=notice,
                role_id=target["role_id"],
                authorization_version=target["authorization_version"],
            )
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
            k: data[k]
            for k in (
                "event_id",
                "revision",
                "world_id",
                "role_id",
                "place_id",
                "space_id",
                "layout_rev",
                "pin_id",
                "photo_id",
                "memory_id",
                "proposal_id",
                "kind",
                "decision",
            )
            if k in data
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

    def _record_arrival_afterglow_sync(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Emit an idempotent CEP v2 afterglow for private travel arrivals (capability-gated)."""
        scope = str(event.get("scope") or "private").strip().lower() or "private"
        action = str(event.get("action") or "").strip().lower()
        if scope != "private" or action not in ("travel_arrived", "itinerary_arrived"):
            return {"ok": False, "reason": "not_arrival"}
        place_id = str(event.get("place_id") or event.get("to_place_id") or "").strip()
        place_name = str(event.get("place_name") or event.get("to_place_name") or "").strip()
        if not place_id and not place_name:
            return {"ok": False, "reason": "missing_place"}
        log_id = str(event.get("log_id") or "").strip()
        journey_id = str(event.get("journey_id") or "").strip()
        world_id = str(event.get("world_id") or "").strip()
        role_id = str(event.get("role_id") or "").strip()
        if log_id:
            event_id = f"map_arrival:{log_id}"
        elif journey_id:
            event_id = f"map_arrival:{journey_id}:{place_id or place_name}"
        else:
            event_id = f"map_arrival:{world_id}:{role_id}:{place_id or place_name}"
        base_summary = str(event.get("summary") or "").strip() or f"刚抵达{place_name or place_id}"
        slice_text = str(event.get("slice_text") or "").strip()
        activity = str(event.get("activity") or "").strip()
        if slice_text and slice_text not in base_summary:
            summary = f"{base_summary}：{slice_text}"
        elif activity and activity not in base_summary and not activity.startswith("抵达"):
            summary = f"{base_summary}（{activity}）"
        else:
            summary = base_summary
        return self.record_cep_v2_afterglow(
            event_id=event_id,
            kind="map_arrival",
            summary=summary,
            mood_cue=str(event.get("mood") or ""),
            metadata={
                "world_id": world_id,
                "place_id": place_id,
                "place_name": place_name,
                "journey_id": journey_id,
                "log_id": log_id,
                "transit_mode": str(event.get("transit_mode") or ""),
                "co_present": bool(event.get("co_present")),
            },
            user_id=str(event.get("user_id") or ""),
            role_id=role_id,
            scope=scope,
        )

    async def notify_host_presence_interaction(self, **event: Any) -> bool:
        """One-way presence notification to ``private_companion`` via CEP v1/v2.

        Strictly emits ``world.presence_changed`` / ``put_external_state`` (and
        idempotent ``record_external_afterglow`` on private travel arrivals).
        NEVER writes back to ``push_role_state`` so ``private_companion`` remains
        the single authoritative owner of ``role_state`` (zero dual-brain loops).
        """
        api = self._available_api()
        if api is None:
            return False
        scope = str(event.get("scope") or "private").strip().lower() or "private"
        action = str(event.get("action") or "").strip().lower()
        if isinstance(api, ExtensionWindow):
            res = await self.sync_cep_v2_external_state_async(
                role_id=str(event.get("role_id") or ""),
                user_id=str(event.get("user_id") or ""),
                scope=scope,
            )
            afterglow_ok = False
            if scope == "private" and action in ("travel_arrived", "itinerary_arrived"):
                ag_res = await asyncio.to_thread(self._record_arrival_afterglow_sync, event)
                afterglow_ok = bool(isinstance(ag_res, Mapping) and ag_res.get("ok") is True)
            return res.get("ok") is True or afterglow_ok
        payload = {
            "plugin_id": PLUGIN_ID,
            **{k: v for k, v in event.items() if v is not None},
        }
        if "status" not in payload:
            act = str(payload.get("action") or "").strip().lower()
            if act in ("itinerary_departed", "routine_departed", "departed"):
                payload["status"] = "departed"
            elif act in ("itinerary_arrived", "travel_arrived", "arrived"):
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

        notified = False
        # Priority 1: CEP v1 generic extension bus event (zero custom host methods, zero write-back loop!)
        for emitter in caps.available(("emit_event", "emit_event_nowait")):
            if emitter.can_call("world.presence_changed", payload):
                try:
                    await settle_awaitable(emitter.call("world.presence_changed", payload), timeout=2.0)
                    notified = True
                    break
                except Exception as exc:
                    diagnostics.logger.debug(
                        "Host extension_bus %s('world.presence_changed') skipped: %s",
                        emitter.name,
                        type(exc).__name__,
                    )

        # Fallback: legacy read-only presence notification callbacks (NEVER push_role_state!)
        if not notified:
            for pc in caps.available(("on_map_presence_changed", "notify_world_presence", "record_world_presence_event")):
                if not pc.can_call_with_payload(payload):
                    diagnostics.logger.debug("Host presence notify %s declares incompatible params; skipped", pc.name)
                    continue
                try:
                    await settle_awaitable(pc.call_with_payload(payload), timeout=2.0)
                    notified = True
                    break
                except Exception as exc:
                    diagnostics.logger.debug("Host presence notify %s skipped: %s", pc.name, type(exc).__name__)

        if scope == "private" and action in ("travel_arrived", "itinerary_arrived"):
            ag_res = await asyncio.to_thread(self._record_arrival_afterglow_sync, event)
            if isinstance(ag_res, Mapping) and ag_res.get("ok") is True:
                notified = True

        return notified

    # --------------------------------------- Callback (C): Schedule Committed
    @staticmethod
    def _calendar_binding(grant: Mapping[str, Any]) -> str:
        parts = [grant[key] for key in ("role_id", "window_id", "account_id", "authorization_version")]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    def _commit_calendar(self, event: Mapping[str, Any], *, role_id: str, from_snapshot: bool = False):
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

    # -------------------------------------- Callback (F): Proactive Candidates
    def poll_proactive_candidates(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Poll high-resonance ``map.journey`` candidates for host proactive pool."""
        if not self._is_enabled_fn():
            return []
        req = dict(request) if isinstance(request, Mapping) else {}
        scope_kind, extracted_role_id = self._extract_scope_and_role(
            request, scope=scope, role_id=role_id
        )
        if scope_kind != "private":
            return []
        api = self._available_api()
        grant = None
        if isinstance(api, ExtensionWindow):
            grant = api.callback_target(request, "proactive.signal")
            if not grant:
                return []
            primary = api.target()
            eff_role_id = (
                primary["map_role_id"]
                if primary.get("window_id") == grant["window_id"]
                else self.resolve_map_role_id(grant["role_id"])
            )
        elif isinstance(self._host_api, ExtensionWindow):
            return []
        else:
            eff_role_id = self._resolve_read_role_id(extracted_role_id, is_group=False)
        raw_since = req.get("since") if req else getattr(request, "since", None)
        since = str(raw_since or "").strip() or None
        raw_limit = req.get("limit") if req else getattr(request, "limit", None)
        try:
            parsed_limit = int(raw_limit) if raw_limit not in (None, "", False) else 5
        except (TypeError, ValueError):
            parsed_limit = 5
        if parsed_limit <= 0:
            parsed_limit = 5
        limit = max(1, min(10, parsed_limit))
        # Read first without pre-consuming; only mark consumed after verifying the live grant is still valid!
        with self._location_scope_context(
            is_group=False,
            eff_role_id=eff_role_id,
            user_id=str(grant["user_id"]) if grant else None,
        ):
            candidates = self.service.storage.poll_proactive_candidates(
                eff_role_id,
                since=since,
                limit=limit,
                mark_consumed=False,
            )
            if grant and not api.current(grant):
                return []
            eligible = [item for item in candidates if item.expires_at or not grant]
            raw_mark = req.get("mark_consumed") if req else getattr(request, "mark_consumed", None)
            raw_confirm = req.get("confirm_consume") if req else getattr(request, "confirm_consume", None)
            should_consume = raw_mark is True or (grant is not None and raw_mark is not False and raw_confirm is True)
            if should_consume and eligible:
                if not grant or api.current(grant):
                    self.service.storage.mark_proactive_candidates_consumed(
                        [item.candidate_id for item in eligible],
                        role_id=eff_role_id,
                    )
        return [
            {
                **item.to_dict(),
                "signal_id": item.candidate_id,
                "idempotency_key": f"map_proactive:{item.candidate_id}",
                "summary": " · ".join(v for v in (item.title, item.detail) if v)[:500],
                "role_id": grant["role_id"] if grant else eff_role_id,
                **({"window_id": grant["window_id"], "user_id": grant["user_id"]} if grant else {}),
            }
            for item in eligible
        ]

    # ------------------------------------- Callback (G): Presence Interaction
    def on_presence_interaction(self, event: Mapping[str, Any] | None = None) -> Any:
        """Synchronize ``join`` / ``observe`` / ``leave`` presence interactions from host.

        Structural routing (zero keyword lists):
        - ``schema == companion.room-sync.v1``  -> :meth:`on_room_sync` (awaitable)
        - ``schema == companion.spatial-interaction.v1`` / ``extension`` set -> :meth:`on_spatial_interaction` (awaitable)
        - everything else -> legacy synchronous presence FSM path (returns a dict)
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
                return {
                    "ok": True,
                    "mode": presence.presence_mode,
                    "recent_room_change": summary,
                    "snapshot": snap.to_dict(),
                }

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
        with bind_scope(user_id=grant["user_id"], role_key=self.service.scope_role_key(rid)):
            binding = self.service.client_scope(rid)
        if not binding or not api.current(grant):
            return {"accepted": False, "reason": "authorization_changed"}
        return self.service.update_user_device_context(
            snapshot,
            user_id=grant["user_id"],
            role_id=rid,
            defer_io=True,
            verified_grant=binding,
        )

    # ---------------------------------- Callback (J): Real-Time Sleep State Push
    def on_sleep_state_changed(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Receive immediate sleep start/finish/interrupt notifications from ``private_companion``."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"accepted": False, "reason": "disabled_or_empty"}
        self.invalidate_snapshot_cache()
        return self.service.apply_sleep_state_change(payload)
