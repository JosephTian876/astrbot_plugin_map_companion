"""CEP v1/v2 adapter mixin: hook registration, bus subscribers, permission hot-heal, and external state/afterglow."""

from __future__ import annotations

import asyncio
import functools
import inspect
import re
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from .. import diagnostics
from ..extension_window import inspect_cep_request_scope
from .helpers import (
    DEFAULT_SYNC_CAPABILITIES,
    EXTENSION_PERMISSIONS_CHANGED_TOPIC,
    EXTERNAL_STATE_SCHEMA,
    MAP_PROXY_PREFIX,
    PLUGIN_ID,
    ROOM_SYNC_SCHEMA,
    ExtensionWindow,
    MapGatewayMount,
    MapSceneWhisperRouter,
    PeerCallable,
    PeerCapabilities,
    _json_safe_mapping,
    _peer_result_ok,
    _truncate_chars,
    discard_awaitable,
    utc_now_iso,
)


class CepV2AdapterMixin:
    """CEP v1/v2 microkernel registration, event handlers, permission hot-heal, and state push."""

    _PAYLOAD_ALIAS_KEYS: tuple[str, ...] = ("request", "payload", "context", "event")

    @staticmethod
    def _filter_bound_kwargs(
        target_sig: PeerCallable,
        raw_kw: Mapping[str, Any],
        pos_count: int,
    ) -> dict[str, Any]:
        filtered = target_sig.filter_kwargs(raw_kw)
        if pos_count > 0 and target_sig.positional_names:
            for bound_pos in target_sig.positional_names[:pos_count]:
                filtered.pop(bound_pos, None)
        return filtered

    @classmethod
    def _extract_aliased_payload(
        cls,
        args: tuple[Any, ...],
        kwargs: Mapping[str, Any],
    ) -> Any:
        if args:
            return args[0]
        for key in cls._PAYLOAD_ALIAS_KEYS:
            if key in kwargs and kwargs[key] is not None:
                return kwargs[key]
        return None

    @classmethod
    def _invoke_guarded_callable(
        cls,
        fn: Callable[..., Any],
        target_sig: PeerCallable,
        args: tuple[Any, ...],
        kwargs: Mapping[str, Any],
        *,
        aliased_payload: Any = None,
    ) -> Any:
        if args:
            return fn(*args, **cls._filter_bound_kwargs(target_sig, kwargs, len(args)))
        if aliased_payload is not None and target_sig.positional_names:
            first_param = target_sig.positional_names[0]
            if first_param not in kwargs or kwargs[first_param] is None:
                return fn(aliased_payload, **cls._filter_bound_kwargs(target_sig, kwargs, 1))
        return fn(**cls._filter_bound_kwargs(target_sig, kwargs, 0))

    def _guard_listener(self, api: Any, fn: Callable[..., Any], capability: str) -> Callable[..., Any]:
        """An old subscription cannot become active again just because a new host is live."""
        generation = self._host_generation
        target_sig = PeerCallable.from_callable(getattr(fn, "__name__", "listener"), fn)

        @functools.wraps(fn)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            if generation != self._host_generation or self._host_api is not api or not self.is_connected:
                return None

            request = self._extract_aliased_payload(args, kwargs)
            scope_info = inspect_cep_request_scope(request, extra=kwargs)
            is_scoped_read = fn in (
                self._get_cep_context,
                self._get_cep_visual_brief,
                self._get_cep_globe_telemetry,
            )

            def _invoke_scoped(
                *,
                bound_scope: str | None = None,
                bound_role: str | None = None,
                bound_user: str | None = None,
            ) -> Any:
                safe_kw: dict[str, Any] = {}
                if bound_scope is not None:
                    safe_kw["scope"] = bound_scope
                elif kwargs.get("scope") is not None:
                    safe_kw["scope"] = kwargs["scope"]
                if bound_role is not None:
                    safe_kw["role_id"] = bound_role
                elif kwargs.get("role_id") is not None:
                    safe_kw["role_id"] = kwargs["role_id"]
                if bound_scope != "group":
                    if bound_user is not None:
                        safe_kw["user_id"] = bound_user
                    elif kwargs.get("user_id") is not None:
                        safe_kw["user_id"] = kwargs["user_id"]
                if args:
                    return fn(args[0], **self._filter_bound_kwargs(target_sig, safe_kw, 1))
                if request is not None:
                    return fn(request, **self._filter_bound_kwargs(target_sig, safe_kw, 1))
                return fn(**self._filter_bound_kwargs(target_sig, safe_kw, 0))

            # Unified non-private fail-closed boundary shared by both CEP v1 and CEP v2 hosts.
            if scope_info["is_non_private"]:
                if is_scoped_read:
                    return _invoke_scoped(
                        bound_scope="group",
                        bound_role=scope_info["role_id"] or None,
                    )
                return None

            if isinstance(api, ExtensionWindow):
                grant = api.callback_target(request, capability)
                if not grant and fn == self._get_cep_globe_telemetry:
                    # Read-only Cottage 3D Voxel Globe telemetry (page_api.py) invokes
                    # get_telemetry(scope="private", role_id=...) without an envelope.
                    # Fail closed if ANY explicit envelope/context appears anywhere in request or kwargs.
                    if not scope_info["has_explicit_envelope"]:
                        tgt = api.target(
                            role_id=scope_info["role_id"],
                            user_id=scope_info["user_id"],
                        )
                        if tgt.get("ok") and capability in (tgt.get("capabilities") or ()):
                            grant = tgt
                if not grant:
                    return None
                if fn == self._get_cep_context and self._state_current(grant):
                    return None
                if is_scoped_read:
                    return _invoke_scoped(
                        bound_scope="private",
                        bound_role=str(grant.get("map_role_id") or "") or scope_info["role_id"] or None,
                        bound_user=str(grant.get("user_id") or "") or None,
                    )
            elif is_scoped_read:
                return _invoke_scoped(
                    bound_scope="private",
                    bound_role=scope_info["role_id"] or None,
                    bound_user=scope_info["user_id"] or None,
                )

            return self._invoke_guarded_callable(
                fn,
                target_sig,
                args,
                kwargs,
                aliased_payload=request,
            )

        return guarded

    def _guard_bus_signal(self, api: Any, fn: Callable[..., Any]) -> Callable[..., Any]:
        """Generation/connection guard for windowless bus signals such as ``extension.permissions_changed``."""
        generation = self._host_generation
        target_sig = PeerCallable.from_callable(getattr(fn, "__name__", "signal"), fn)

        @functools.wraps(fn)
        def guarded(*args: Any, **kwargs: Any) -> Any:
            if generation != self._host_generation or self._host_api is not api or not self.is_connected:
                return None
            return self._invoke_guarded_callable(
                fn,
                target_sig,
                args,
                kwargs,
                aliased_payload=self._extract_aliased_payload(args, kwargs),
            )

        return guarded

    def _state_current(self, grant: Mapping[str, Any], *, renew_in: float = 0.0) -> bool:
        with self._cache_lock:
            lease = self._state_leases.get(grant["window_id"])
        return bool(
            lease
            and lease[0] == grant["authorization_version"]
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
        2. ``subscribe_event`` -> 5 neutral topics (device/moment/role/activity/media) + room/permissions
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
                "device.context_updated": "device_context.read",
                "moment.created": "artifacts.read",
                "role.state_changed": "role_context.read",
                "activity.interaction": "role_activities.read",
                "media.generated": "artifacts.read",
                "room.state_synced": "room_state.sync",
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
                        (
                            EXTENSION_PERMISSIONS_CHANGED_TOPIC,
                            str(sub_tok or f"{PLUGIN_ID}:{EXTENSION_PERMISSIONS_CHANGED_TOPIC}"),
                        )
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
                "route": f"/#/plugin-view/{PLUGIN_ID}/{quote('陪伴地图', safe='')}",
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
        revoked_reasons = getattr(
            self.service,
            "_LOCATION_REVOKED_REASONS",
            frozenset({"revoked", "permission_denied", "disabled", "share_off", "unregistered", "cleared"}),
        )
        reason = str(normalized.get("reason") or "").strip().lower()
        kind = str(normalized.get("kind") or "").strip().lower()
        is_explicit_revocation = (normalized.get("revoked") is True) or (reason in revoked_reasons)
        has_signal = any(
            isinstance(normalized.get(k), Mapping) and bool(normalized.get(k))
            for k in ("location", "travel", "activity", "health", "telemetry", "device", "wifi_anchor")
        )
        if "available" not in normalized:
            if has_signal and not is_explicit_revocation:
                normalized["available"] = True
            elif is_explicit_revocation:
                normalized["available"] = False
            elif kind == "health_snapshot" or not has_signal:
                # Partial or metadata-only notifications lacking both `available` and any
                # domain payload (e.g. legacy `health_snapshot`) must never revoke location.
                return {
                    "accepted": False,
                    "ignored": True,
                    "reason": "partial_non_revocation_event",
                }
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
            if any(
                inner.get(key) and inner[key] != payload.get(key)
                for key in ("window_id", "account_id", "role_id", "user_id")
            ):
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
            "window_id": merged.get("window_id"),
            "account_id": merged.get("account_id"),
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
        """Schedule awaitable CEP results cleanly so sync ``emit_nowait`` callers never leak coroutines."""
        if not inspect.isawaitable(result):
            return result
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is not None:
            task = asyncio.ensure_future(result, loop=running_loop)
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            bg_tasks = getattr(self, "_cep_bg_tasks", None)
            if not isinstance(bg_tasks, set):
                bg_tasks = set()
                self._cep_bg_tasks = bg_tasks
            bg_tasks.add(task)
            task.add_done_callback(bg_tasks.discard)
            return task
        main_loop = getattr(self.service, "_main_event_loop", None)
        if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
            try:
                fut = asyncio.run_coroutine_threadsafe(result, main_loop)
                fut.add_done_callback(lambda f: None if f.cancelled() else f.exception())
                return {"accepted": True, "dispatched": "main_loop"}
            except Exception as exc:
                diagnostics.logger.debug("CEP coroutine dispatch onto main_loop skipped: %s", type(exc).__name__)
        return result

    def _has_running_event_loop(self) -> bool:
        try:
            asyncio.get_running_loop()
            return True
        except RuntimeError:
            return False

    def _needs_calendar_worker(self) -> bool:
        enabled = getattr(self.service, "uses_title_semantics", None)
        if not callable(enabled) or not enabled():
            return False
        return self._has_running_event_loop()

    def _schedule_thread_offload(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Schedule blocking sync work onto a worker thread via an awaitable Task.

        Returning a tracked ``asyncio.Task`` (instead of a raw unscheduled coroutine)
        ensures async CEP hosts can ``await`` the exact return value while fire-and-forget
        sync callers never leak ``RuntimeWarning: coroutine was never awaited``.
        """
        loop = asyncio.get_running_loop()
        task = loop.create_task(asyncio.to_thread(fn, *args))
        pending = getattr(self, "_cep_bg_tasks", None)
        if not isinstance(pending, set):
            pending = set()
            self._cep_bg_tasks = pending
        pending.add(task)

        def _on_done(t: asyncio.Task[Any]) -> None:
            pending.discard(t)
            if t.cancelled():
                return
            try:
                exc = t.exception()
            except Exception:
                exc = None
            if exc is not None:
                diagnostics.logger.debug("Background CEP worker task failed: %s", type(exc).__name__)

        task.add_done_callback(_on_done)
        return task

    def _on_cep_role_state_changed(self, payload: Mapping[str, Any] | None = None) -> Any:
        """CEP v1 ``role.state_changed`` subscriber (sleep, room_hint, room_sync, schedule, role_state, mood)."""
        if not self._is_enabled_fn() or not isinstance(payload, Mapping):
            return {"accepted": False}
        kind = str(payload.get("kind") or payload.get("state_kind") or "").strip().lower()
        action = str(payload.get("action") or "").strip().lower()
        self.invalidate_snapshot_cache()
        if (
            kind in ("mood", "role_state", "state")
            or action in ("state.write", "state.maintain")
            or "mood" in payload
            or (isinstance(payload.get("state"), Mapping) and bool(payload.get("state")))
            or (isinstance(payload.get("role_state"), Mapping) and bool(payload.get("role_state")))
        ):
            self.invalidate_mood_cache()
        if kind == "room_sync" or str(payload.get("schema") or "").strip() == ROOM_SYNC_SCHEMA:
            return self._dispatch_cep_result(self.on_room_sync(payload))
        if self._has_running_event_loop() and (
            self._cep_mode or isinstance(self._host_api, ExtensionWindow) or self._needs_calendar_worker()
        ):
            return self._schedule_thread_offload(self._handle_cep_role_state_changed_sync, dict(payload))
        return self._handle_cep_role_state_changed_sync(payload)

    def _handle_cep_role_state_changed_sync(self, payload: Mapping[str, Any]) -> Any:
        """Worker-thread safe body for ``role.state_changed`` (offloaded off the event loop)."""
        raw_rid = str(payload.get("role_id") or "").strip()
        map_rid = ""
        if raw_rid:
            _, map_rid = self.bind_role_id_mapping(raw_rid)
        kind = str(payload.get("kind") or payload.get("state_kind") or "").strip().lower()
        action = str(payload.get("action") or "").strip().lower()
        if kind == "sleep" or "asleep" in payload or "is_sleeping" in payload:
            return self.on_sleep_state_changed(payload)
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
                if snap is not None
                else self.on_schedule_committed(sched_ev)
            )
            if not commit_res.get("accepted") or not sched_ev.get("items") or commit_res.get("skipped"):
                return commit_res
            try:
                reconcile_snap = (
                    dict(snap)
                    if isinstance(snap, Mapping)
                    else self.get_companion_snapshot(role_id=raw_rid or map_rid)
                )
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

    # ------------------------------------------------ Permission Hot-Heal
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
        now_mono = time.monotonic()
        with self._connection_lock:
            prev_ver = self._last_permission_version
            prev_caps = self._last_granted_capabilities
            avatar_synced_ver = self._avatar_synced_grant_version
            newly_granted = cur_caps - prev_caps
            revoked_caps = prev_caps - cur_caps
            version_changed = cur_ver != prev_ver
            perm_changed = bool(force or version_changed or newly_granted or revoked_caps)
            if perm_changed:
                self._avatar_heal_fail_streak = 0
                self._avatar_heal_backoff_until = 0.0
            avatar_mode = str(self.service.config.get("character_avatar_mode") or "auto_sync").strip().lower()
            target_avatar_ver = cur_ver or "synced"
            avatar_backoff_elapsed = now_mono >= float(getattr(self, "_avatar_heal_backoff_until", 0.0) or 0.0)
            avatar_needs_heal = bool(
                bound
                and "role_identity.read" in cur_caps
                and avatar_mode != "custom"
                and (
                    force
                    or "role_identity.read" in newly_granted
                    or version_changed
                    or (avatar_synced_ver != target_avatar_ver and avatar_backoff_elapsed)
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
            self._last_permission_version = cur_ver
            self._last_granted_capabilities = cur_caps
            if "role_identity.read" in revoked_caps or not bound:
                self._avatar_synced_grant_version = ""
                self._avatar_heal_fail_streak = 0
                self._avatar_heal_backoff_until = 0.0

        if not perm_changed and not avatar_needs_heal:
            return {"ok": True, "changed": False, "reason": "unchanged"}

        _TERMINAL_AVATAR_REASONS = ("avatar_unavailable", "avatar_removed", "no_avatar", "missing_avatar")
        _BACKOFF_SCHEDULE_S = (60.0, 300.0, 900.0, 3600.0)

        async def _attempt_avatar_heal() -> tuple[bool, str]:
            sync_fn = self._resolve_avatar_sync_fn()
            if not callable(sync_fn):
                return False, "no_sync_fn"
            try:
                raw_res = sync_fn()
                avatar_res = await raw_res if inspect.isawaitable(raw_res) else raw_res
                synced = bool(isinstance(avatar_res, Mapping) and avatar_res.get("synced"))
                res_reason = (
                    str(avatar_res.get("reason") or "").strip().lower()
                    if isinstance(avatar_res, Mapping)
                    else ""
                )
                with self._connection_lock:
                    if synced:
                        self._avatar_synced_grant_version = target_avatar_ver
                        self._avatar_heal_fail_streak = 0
                        self._avatar_heal_backoff_until = 0.0
                    elif res_reason in _TERMINAL_AVATAR_REASONS:
                        # Host character has no avatar configured: mark this grant version handled
                        # so the 30s watchdog does not enter an infinite cache-clear/SSE storm.
                        self._avatar_synced_grant_version = target_avatar_ver
                        self._avatar_heal_fail_streak = 0
                        self._avatar_heal_backoff_until = 0.0
                    else:
                        streak = int(getattr(self, "_avatar_heal_fail_streak", 0) or 0) + 1
                        self._avatar_heal_fail_streak = streak
                        delay = _BACKOFF_SCHEDULE_S[min(streak - 1, len(_BACKOFF_SCHEDULE_S) - 1)]
                        self._avatar_heal_backoff_until = time.monotonic() + delay
                return synced, res_reason
            except Exception as exc:
                diagnostics.logger.debug("Permission hot-heal avatar sync skipped: %s", type(exc).__name__)
                with self._connection_lock:
                    streak = int(getattr(self, "_avatar_heal_fail_streak", 0) or 0) + 1
                    self._avatar_heal_fail_streak = streak
                    delay = _BACKOFF_SCHEDULE_S[min(streak - 1, len(_BACKOFF_SCHEDULE_S) - 1)]
                    self._avatar_heal_backoff_until = time.monotonic() + delay
                return False, "sync_exception"

        # Avatar-only retry pass (no permission change): never flush all caches or broadcast scene_update
        # unless the avatar actually synced.
        if not perm_changed and avatar_needs_heal:
            avatar_synced, avatar_reason = await _attempt_avatar_heal()
            return {
                "ok": True,
                "changed": avatar_synced,
                "reason": reason if avatar_synced else (avatar_reason or "avatar_backoff"),
                "bound": bound,
                "granted": sorted(cur_caps),
                "newly_granted": [],
                "revoked": [],
                "avatar_synced": avatar_synced,
                "reconciled": False,
                "schedule_committed": 0,
            }

        self.clear_caches()
        clear_wx_fn = getattr(self.service, "clear_host_weather_cache", None)
        if callable(clear_wx_fn):
            clear_wx_fn()
        self._last_reconcile_mono = 0.0
        await asyncio.to_thread(self.refresh_authorized_window)
        if bound and "room_state.sync" in cur_caps:
            try:
                await asyncio.to_thread(self.pull_room_sync)
            except Exception as exc:
                diagnostics.logger.debug("Permission hot-heal room_sync probe skipped: %s", type(exc).__name__)

        avatar_synced = False
        if avatar_needs_heal:
            avatar_synced, _ = await _attempt_avatar_heal()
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

    # ------------------------------------------------ CEP v2 External State & Afterglow
    def _prepare_cep_v2_external_state(
        self,
        *,
        scope: str = "private",
        user_id: str = "",
        role_id: str = "",
        ttl_seconds: int = 900,
        host_api: Any | None = None,
        expected_scene: tuple[str, str, str, str, str] | None = None,
        note: str = "",
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Synchronous preparation for ``put_external_state`` (shared by sync & async entrypoints)."""
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"ok": False, "reason": "bridge_disabled"}, None
        api = self._available_api(host_api)
        caps = self._peer(api)
        put_fn = caps.get("put_external_state") if caps is not None else None
        if put_fn is None:
            return {"ok": False, "reason": "cep_v2_external_state_absent"}, None

        eff_scope = "private" if scope == "private" else "group"
        grant = None
        token = self._cep_v2_state_token or None
        if isinstance(api, ExtensionWindow):
            grant = api.target(role_id=role_id, user_id=user_id)
            if not grant["ok"]:
                return grant, None
            if eff_scope != "private" or "external_state.write" not in grant["capabilities"]:
                return {"ok": False, "reason": "capability_denied"}, None
            with self._cache_lock:
                prior = self._state_leases.get(grant["window_id"])
            token = prior[2] if prior and prior[0] == grant["authorization_version"] else None
            eff_uid, eff_rid = grant["user_id"], grant["role_id"]
        else:
            eff_uid, eff_rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        state_role_id = str((grant.get("map_role_id") if grant else "") or role_id or "").strip() or None
        state_user_id = (str(eff_uid or "").strip() or None) if eff_scope == "private" else None
        state_req: dict[str, Any] = {}
        if state_role_id:
            state_req["role_id"] = state_role_id
        if state_user_id:
            state_req["user_id"] = state_user_id
        state = self._compute_location_state(
            state_req or None,
            scope=eff_scope,
            role_id=state_role_id,
            user_id=state_user_id,
            prompt_max_tokens=95,
        )
        snap = state["snap"]
        place = state["place"]
        world = state["world"]
        if expected_scene:
            with self._location_scope_context(
                is_group=(eff_scope != "private"),
                eff_role_id=world.role_id,
                user_id=state_user_id,
            ):
                cur_owner = self.service.private_owner(world.role_id)
            if expected_scene != (
                world.role_id,
                world.world_id,
                place.place_id,
                snap.room_id or "",
                cur_owner,
            ):
                return {"ok": False, "reason": "scene_changed"}, None
        active_room = None
        if not state["is_group"] and snap.room_id and snap.status not in ("commuting", "in_transit"):
            try:
                sp = self.service._resolve_indoor_for_place(world.world_id, place)
                active_room = sp.find_room(snap.room_id) if sp is not None else None
            except Exception:
                active_room = None

        light_bucket = self._quantize_light_bucket(snap.solar_phase, state.get("local_time_paren", ""))
        raw_summary = str(state.get("summary") or snap.place_name or "")
        # Strip minute-level HH:MM timestamps (collapse parenthesized timestamps first,
        # then any remaining bare HH:MM tokens) so main chat prompt KV-Cache prefix stays stable.
        kv_safe_summary = re.sub(
            r"\s*[（(][^）)]*(?<!\d)\d{1,2}:\d{2}(?!\d)[^）)]*[）)]",
            f"({light_bucket})",
            raw_summary,
        )
        kv_safe_summary = re.sub(
            r"(?<!\d)\d{1,2}:\d{2}(?!\d)(?:\s*[（(][^）)]{1,16}[）)])?",
            light_bucket,
            kv_safe_summary,
        )
        facts = dict(state.get("prompt_ctx") or {})
        facts.pop("local_time", None)
        facts["light"] = light_bucket
        if isinstance(snap.weather, Mapping) and snap.weather:
            if snap.weather.get("condition"):
                facts["weather_condition"] = str(snap.weather["condition"])[:32]
            if snap.weather.get("code"):
                facts["weather_code"] = str(snap.weather["code"])[:32]
            raw_temp = snap.weather.get("temperature_c")
            if isinstance(raw_temp, (int, float)) and not isinstance(raw_temp, bool):
                facts["temperature_c"] = round(float(raw_temp), 1)
            if snap.weather.get("source"):
                facts["weather_source"] = str(snap.weather["source"])[:32]

        payload: dict[str, Any] = {
            "schema": EXTERNAL_STATE_SCHEMA,
            "source_plugin": PLUGIN_ID,
            "summary": _truncate_chars(kv_safe_summary, 160),
            "facts": facts,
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
            return {"ok": False, "reason": "api_signature_incompatible"}, None

        def _finalize_put_result(res_obj: Any, *, prechecked_current: bool = False) -> dict[str, Any]:
            if isinstance(res_obj, Mapping):
                tok = str(res_obj.get("token") or "")
                if grant:
                    if not _peer_result_ok(res_obj):
                        return {"ok": False, "reason": res_obj.get("reason") or res_obj.get("error") or "rejected"}
                    if api is not self._host_api or (not prechecked_current and not api.current(grant)):
                        return {"ok": False, "reason": "authorization_changed"}
                    with self._cache_lock:
                        self._state_leases[grant["window_id"]] = (
                            grant["authorization_version"],
                            time.monotonic() + offered_kwargs["ttl_seconds"],
                            tok,
                        )
                    return {"ok": True, "ttl_seconds": offered_kwargs["ttl_seconds"]}
                if tok:
                    self._cep_v2_state_token = tok
                return {"ok": _peer_result_ok(res_obj), "result": dict(res_obj), "payload": payload}
            if isinstance(res_obj, str) and res_obj.strip():
                self._cep_v2_state_token = res_obj.strip()
                return {"ok": True, "token": self._cep_v2_state_token, "payload": payload}
            return {"ok": res_obj is True, "payload": payload}

        return None, {
            "api": api,
            "put_fn": put_fn,
            "grant": grant,
            "payload": payload,
            "call_kwargs": call_kwargs,
            "finalize": _finalize_put_result,
        }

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
        err_res, prep = self._prepare_cep_v2_external_state(
            scope=scope,
            user_id=user_id,
            role_id=role_id,
            ttl_seconds=ttl_seconds,
            host_api=host_api,
            expected_scene=expected_scene,
            note=note,
        )
        if err_res is not None or prep is None:
            return err_res or {"ok": False, "reason": "host_unavailable"}
        api = prep["api"]
        put_fn = prep["put_fn"]
        grant = prep["grant"]
        payload = prep["payload"]
        call_kwargs = prep["call_kwargs"]
        _finalize_put_result = prep["finalize"]
        try:
            res = put_fn.call("map", "location", payload, **call_kwargs)
            if inspect.isawaitable(res):
                async def _await_put_and_update_lease() -> dict[str, Any]:
                    try:
                        awaited = await res
                    except Exception as async_exc:
                        diagnostics.logger.debug(
                            "CEP v2 async put_external_state failed: %s", type(async_exc).__name__
                        )
                        return {"ok": False, "reason": "host_unavailable"}
                    if grant:
                        if api is not self._host_api:
                            return {"ok": False, "reason": "authorization_changed"}
                        try:
                            still_current = await asyncio.to_thread(api.current, grant)
                        except Exception:
                            return {"ok": False, "reason": "authorization_changed"}
                        if not still_current:
                            return {"ok": False, "reason": "authorization_changed"}
                    return _finalize_put_result(awaited, prechecked_current=bool(grant))

                running_loop: asyncio.AbstractEventLoop | None = None
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None

                if running_loop is not None:
                    task = running_loop.create_task(_await_put_and_update_lease())
                    task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
                    bg_tasks = getattr(self, "_cep_bg_tasks", None)
                    if not isinstance(bg_tasks, set):
                        bg_tasks = set()
                        self._cep_bg_tasks = bg_tasks
                    bg_tasks.add(task)
                    task.add_done_callback(bg_tasks.discard)
                    return {"ok": True, "scheduled": True, "reason": "pending"}

                main_loop = getattr(self.service, "_main_event_loop", None)
                if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(_await_put_and_update_lease(), main_loop)
                    fut.add_done_callback(lambda f: None if f.cancelled() else f.exception())
                    return {"ok": True, "scheduled": True, "reason": "pending"}

                discard_awaitable(res)
                return {"ok": False, "reason": "async_requires_loop"}
            return _finalize_put_result(res)
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 put_external_state failed: %s", type(exc).__name__)
            return {"ok": False, "reason": "host_unavailable"}

    async def sync_cep_v2_external_state_async(
        self,
        *,
        user_id: str = "",
        role_id: str = "",
        scope: str = "private",
        note: str = "",
        ttl_seconds: int = 900,
        host_api: Any | None = None,
        expected_scene: tuple[str, str, str, str, str] | None = None,
    ) -> dict[str, Any]:
        """Async entrypoint that truly awaits async CEP v2 hosts and reports their real result."""
        loop = asyncio.get_running_loop()
        if getattr(self.service, "_main_event_loop", None) is None:
            self.service.set_main_event_loop(loop)
        err_res, prep = await asyncio.to_thread(
            self._prepare_cep_v2_external_state,
            scope=scope,
            user_id=user_id,
            role_id=role_id,
            ttl_seconds=ttl_seconds,
            host_api=host_api,
            expected_scene=expected_scene,
            note=note,
        )
        if err_res is not None or prep is None:
            return err_res or {"ok": False, "reason": "host_unavailable"}
        api = prep["api"]
        put_fn = prep["put_fn"]
        grant = prep["grant"]
        payload = prep["payload"]
        call_kwargs = prep["call_kwargs"]
        _finalize_put_result = prep["finalize"]
        try:
            raw_callable = getattr(put_fn, "fn", None)
            is_coro = inspect.iscoroutinefunction(raw_callable) or inspect.iscoroutinefunction(
                getattr(raw_callable, "__call__", None)
            )
            if is_coro:
                res = put_fn.call("map", "location", payload, **call_kwargs)
            else:
                res = await asyncio.to_thread(put_fn.call, "map", "location", payload, **call_kwargs)
            if inspect.isawaitable(res):
                res = await res
            if grant:
                if api is not self._host_api:
                    return {"ok": False, "reason": "authorization_changed"}
                still_current = await asyncio.to_thread(api.current, grant)
                if not still_current:
                    return {"ok": False, "reason": "authorization_changed"}
            return _finalize_put_result(res, prechecked_current=bool(grant))
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 async put_external_state failed: %s", type(exc).__name__)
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
        scope: str = "private",
        host_api: Any | None = None,
    ) -> dict[str, Any]:
        """Push an idempotent map experience afterglow via CEP v2 ``record_external_afterglow``."""
        if not self._is_enabled_fn() or not bool(self.service.config.get("enable_companion_bridge", True)):
            return {"ok": False, "reason": "bridge_disabled"}
        clean_scope = str(scope or "private").strip().lower() or "private"
        if clean_scope != "private":
            return {"ok": False, "reason": "group_scope_blocked"}
        api = self._available_api(host_api)
        grant = None
        if isinstance(api, ExtensionWindow):
            grant = self._window_target(user_id=user_id, role_id=role_id)
            if not grant:
                out = {"ok": False, "reason": "window_unbound"}
                self._last_afterglow_diag = out
                return out
            if "afterglow.record" not in grant.get("capabilities", ()):
                perms = api.permissions(role_id=role_id)
                unavailable = set(perms.get("unavailable") or ())
                reason = "host_capability_missing" if "afterglow.record" in unavailable else "capability_denied"
                out = {
                    "ok": False,
                    "reason": reason,
                    "missing_capability": "afterglow.record",
                    "host_offered": "afterglow.record" not in unavailable,
                }
                self._last_afterglow_diag = out
                return out
        caps = self._peer(api)
        rec_fn = caps.get("record_external_afterglow") if caps is not None else None
        if rec_fn is None:
            out = {"ok": False, "reason": "cep_v2_afterglow_absent", "host_offered": False}
            self._last_afterglow_diag = out
            return out
        if grant:
            eff_uid, eff_rid = grant["user_id"], grant["role_id"]
        else:
            eff_uid, eff_rid = self._resolve_bound_identity(api, user_id=user_id, role_id=role_id)
        eff_event_id = str(event_id or uuid4().hex).strip()[:96]
        offered = {
            "user_id": eff_uid,
            "role_id": eff_rid,
            "source_plugin": PLUGIN_ID,
            "kind": str(kind or "map_moment").strip()[:48],
            "summary": _truncate_chars(summary, 300),
            "mood_cue": _truncate_chars(mood_cue, 80),
            "ttl_seconds": max(60, min(86400, int(ttl_seconds or 7200))),
            "metadata": dict(metadata or {}),
            "idempotency_key": eff_event_id,
            **({"authorization_version": grant["authorization_version"]} if grant else {}),
        }
        call_kwargs = rec_fn.filter_kwargs(offered)
        if rec_fn.missing_required(1, call_kwargs):
            out = {"ok": False, "reason": "api_signature_incompatible"}
            self._last_afterglow_diag = out
            return out
        try:
            res = rec_fn.call(eff_event_id, **call_kwargs)
            if inspect.isawaitable(res):
                async def _await_afterglow() -> Any:
                    try:
                        return await res
                    except Exception as async_exc:
                        diagnostics.logger.debug(
                            "CEP v2 async record_external_afterglow failed: %s", type(async_exc).__name__
                        )
                        return {"ok": False, "reason": "host_unavailable"}

                running_loop: asyncio.AbstractEventLoop | None = None
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None

                if running_loop is not None:
                    task = running_loop.create_task(_await_afterglow())
                    task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
                    bg_tasks = getattr(self, "_cep_bg_tasks", None)
                    if not isinstance(bg_tasks, set):
                        bg_tasks = set()
                        self._cep_bg_tasks = bg_tasks
                    bg_tasks.add(task)
                    task.add_done_callback(bg_tasks.discard)
                    out = {"ok": True, "scheduled": True, "event_id": eff_event_id, "ttl_seconds": offered["ttl_seconds"]}
                    self._last_afterglow_diag = out
                    return out

                main_loop = getattr(self.service, "_main_event_loop", None)
                if main_loop is not None and not main_loop.is_closed() and main_loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(_await_afterglow(), main_loop)
                    fut.add_done_callback(lambda f: None if f.cancelled() else f.exception())
                    out = {"ok": True, "scheduled": True, "event_id": eff_event_id, "ttl_seconds": offered["ttl_seconds"]}
                    self._last_afterglow_diag = out
                    return out

                discard_awaitable(res)
                out = {"ok": False, "reason": "async_requires_loop"}
                self._last_afterglow_diag = out
                return out
            ok_flag = _peer_result_ok(res)
            out = {
                "ok": ok_flag,
                "event_id": eff_event_id,
                "ttl_seconds": offered["ttl_seconds"],
                "result": dict(res) if isinstance(res, Mapping) else res,
            }
            if not ok_flag and isinstance(res, Mapping):
                out["reason"] = str(res.get("reason") or res.get("error") or "rejected")
            self._last_afterglow_diag = out
            return out
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 record_external_afterglow failed: %s", type(exc).__name__)
            out = {"ok": False, "reason": str(exc)}
            self._last_afterglow_diag = out
            return out

    def get_afterglow_diagnostics(self) -> dict[str, Any]:
        """Return diagnostic status of ``afterglow.record`` capability and last push attempt."""
        api = self._available_api()
        offered = False
        granted = False
        if isinstance(api, ExtensionWindow):
            perms = api.permissions()
            unavailable = set(perms.get("unavailable") or ())
            granted_set = set(perms.get("granted") or ())
            offered = "afterglow.record" not in unavailable
            granted = bool(perms.get("bound") and "afterglow.record" in granted_set)
        elif api is not None:
            caps = self._peer(api)
            offered = bool(caps is not None and caps.get("record_external_afterglow") is not None)
            granted = offered
        return {
            "capability": "afterglow.record",
            "host_offered": offered,
            "granted": granted,
            "last_result": dict(getattr(self, "_last_afterglow_diag", {}) or {}),
        }
