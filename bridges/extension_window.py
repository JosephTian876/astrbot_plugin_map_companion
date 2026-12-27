"""Process-local access to one authenticated private companion window."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping
from typing import Any

from . import diagnostics
from .peer_probe import discard_awaitable

MAP_ID = "astrbot_plugin_map_companion"
MAP_DISPLAY_NAME = "陪伴地图"
COMPANION_ID = "astrbot_plugin_private_companion"
MEMORY_ID = "astrbot_plugin_memory_companion"

# The host verifies the actual Star instance and grants each data capability independently.
_PERMISSIONS = {
    "put_external_state": "external_state.write",
    "push_extension_mobile_event": "external_state.write",
    "clear_external_state": "external_state.write",
    "list_external_states": "external_state.read",
    "get_role_public_identity": "role_identity.read",
    "get_extension_role_snapshot": "role_context.read",
    "list_role_activities": "role_activities.read",
    "sync_room_state": "room_state.sync",
    "submit_extension_media_moment": "media_moment.submit",
    "dispatch_extension_media_moment": "media_moment.submit",
    "submit_proactive_signal": "proactive.signal",
    "list_extension_artifacts": "artifacts.read",
    "read_extension_artifact": "artifacts.read",
    "record_external_album_image": "album.write",
    "record_external_afterglow": "afterglow.record",
    "get_device_context": "device_context.read",
    "extension_scene_whisper": "scene_chat.reply",
    "submit_extension_image": "image.generate",
    "get_extension_image_status": "image.generate",
    "list_extension_image_routes": "image.generate",
}
_REQUESTED = frozenset(_PERMISSIONS.values()) | {"scene_chat.deliver", "memory.sync"}
_REGISTRATION = frozenset(
    {
        "capabilities",
        "register_context_provider",
        "unregister_context_provider",
        "subscribe_event",
        "unsubscribe_event",
        "register_gateway_extension",
        "unregister_gateway_extension",
        "register_ui_extension_card",
        "unregister_ui_extension_card",
    }
)
_ALIAS = {
    "companion_whisper": "extension_scene_whisper",
    "get_companion_snapshot": "get_extension_role_snapshot",
}
_TARGET = ("user_id", "role_id", "account_id", "window_id", "authorization_version")
_IDENTITY = (*_TARGET, "platform", "session_id", "owner_bot_id", "persona_id")


def active_star(context: Any, name: str) -> Any | None:
    """Only resolve the exact installed and enabled Star in this host."""
    lookup = getattr(context, "get_registered_star", None)
    if not callable(lookup):
        return None
    try:
        meta = lookup(name)
    except Exception as exc:
        diagnostics.logger.debug("Map host lookup unavailable: %s", type(exc).__name__)
        return None
    if (
        getattr(meta, "name", "") != name
        or getattr(meta, "activated", False) is not True
    ):
        return None
    return getattr(meta, "star_cls", None)


def _rejected(reason: str) -> dict[str, Any]:
    return {"ok": False, "reason": reason, "error": reason}


class ExtensionWindow:
    """Capability-limited host API. No controller, filesystem or legacy data fallbacks."""

    def __init__(
        self,
        api: Any,
        *,
        plugin: Any,
        primary_role: str,
        active: Callable[[], bool],
        default_user_id_fn: Callable[[], str] | None = None,
    ) -> None:
        self._api = api
        self._active = active
        self._primary_role = primary_role
        self._default_user_id_fn = default_user_id_fn
        self._token = ""
        self._closed = False
        self._methods: frozenset[str] = frozenset()
        self._requested: frozenset[str] = frozenset()
        self._register(plugin)

    def _register(self, plugin: Any) -> None:
        try:
            declared = self._api.capabilities()
            self._methods = frozenset(declared.get("cep_v2_primitives") or ())
            offered = frozenset(declared.get("extension_data_capabilities") or ())
            self._requested = _REQUESTED & offered if offered else _REQUESTED
            if self._methods and "record_external_afterglow" not in self._methods:
                self._requested = self._requested - {"afterglow.record"}
            if not {"register_extension", "get_extension_target"} <= self._methods:
                return
            reg_fn = self._api.register_extension
            reg_kwargs: dict[str, Any] = {
                "plugin_id": MAP_ID,
                "plugin": plugin,
                "capabilities": tuple(sorted(self._requested)),
                "is_active": self.is_active,
            }
            try:
                reg_params = inspect.signature(reg_fn).parameters
                if "display_name" in reg_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in reg_params.values()
                ):
                    reg_kwargs["display_name"] = MAP_DISPLAY_NAME
            except (TypeError, ValueError):
                reg_kwargs["display_name"] = MAP_DISPLAY_NAME
            token = reg_fn(MAP_ID, **reg_kwargs)
            if isinstance(token, str):
                self._token = token.strip()
            else:
                discard_awaitable(token)
        except Exception as exc:
            diagnostics.logger.warning(
                "Map window registration unavailable: %s", type(exc).__name__
            )

    def is_active(self) -> bool:
        return not self._closed and self._active()

    def matches(self, api: Any) -> bool:
        return self._api is api

    def permissions(self, role_id: str = "") -> dict[str, Any]:
        grant = self.target(role_id=role_id)
        allowed = set(grant.get("capabilities") or ())
        return {
            "bound": grant["ok"],
            "reason": grant.get("reason", ""),
            "granted": sorted(allowed),
            "pending": sorted(self._requested - allowed),
            "unavailable": sorted(_REQUESTED - self._requested),
        }

    def callback_target(self, request: Any, capability: str) -> dict[str, Any] | None:
        """Correlate the event with its origin. A default role is never proof of a user."""
        raw = request if isinstance(request, Mapping) else {}
        nested = raw.get("payload")
        event = nested if isinstance(nested, Mapping) else {}
        context = raw.get("context") or request
        scope = getattr(context, "scope", None)
        kind = getattr(getattr(scope, "kind", None), "value", None)
        role = getattr(getattr(context, "role_binding", None), "role", None)
        if kind == "group" or any(
            source.get("scope_kind") == "group"
            or source.get("scope") == "group"
            or source.get("group_id")
            for source in (raw, event)
        ):
            return None
        actual = {
            "window_id": getattr(context, "key", None),
            "role_id": getattr(role, "subject_id", None),
            "user_id": getattr(scope, "native_scope_id", None),
            "account_id": getattr(scope, "account_id", None),
        }
        values = {k: raw.get(k) or event.get(k) or actual.get(k) for k in _TARGET}
        if not values["window_id"] and not all(
            values[k] for k in ("role_id", "user_id", "account_id")
        ):
            return None
        grant = self.target(
            role_id=values["role_id"] or "", user_id=values["user_id"] or ""
        )
        if not grant.get("ok") or capability not in grant["capabilities"]:
            return None
        if any(
            source.get(k) and source[k] != grant[k]
            for k in _TARGET
            for source in (actual, raw, event)
        ):
            return None
        # A host callback may carry its canonical role even for the default map
        # world. Only translate it after matching every field of the live grant.
        if grant["map_role_id"] != self._primary_role:
            primary = self.target()
            if primary.get("ok") and all(primary[k] == grant[k] for k in (*_IDENTITY, "capabilities")):
                return primary
        return grant

    def activities(self, role_id: str = "") -> list[dict[str, Any]]:
        grant = self.target(role_id=role_id)
        if not grant["ok"] or "role_activities.read" not in grant["capabilities"]:
            return []
        if "list_role_activities" not in self._methods:
            return []
        result = self.list_role_activities(
            limit=32,
            role_id=role_id,
            authorization_version=grant["authorization_version"],
        )
        if (
            not isinstance(result, Mapping)
            or not result.get("ok")
            or any(result.get(k) != grant[k] for k in ("window_id", "role_id"))
            or not isinstance(result.get("activities"), list)
        ):
            return []
        fields = (
            "activity_id",
            "revision",
            "started_at",
            "updated_at",
            "kind",
            "state",
            "withdrawn",
        )
        return [
            {k: item[k] for k in fields if isinstance(item.get(k), (str, int, bool))}
            for item in result["activities"][:32]
            if isinstance(item, Mapping) and item.get("activity_id")
        ]

    @property
    def registered(self) -> bool:
        return not self._closed and bool(self._token)

    def close(self) -> bool:
        token, self._token = self._token, ""
        self._closed = True
        if not token:
            return False
        try:
            result = self._api.unregister_extension(MAP_ID, extension_token=token)
            return not discard_awaitable(result) and result is True
        except Exception as exc:
            diagnostics.logger.debug(
                "Map window unregister unavailable: %s", type(exc).__name__
            )
            return False

    def _call_get_extension_target(self, *, role_id: str = "", user_id: str = "") -> Any:
        fn = self._api.get_extension_target
        kwargs: dict[str, Any] = {
            "extension_id": MAP_ID,
            "extension_token": self._token,
            "role_id": role_id,
        }
        clean_uid = str(user_id or "").strip()
        if clean_uid:
            try:
                params = inspect.signature(fn).parameters
                if "user_id" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                    kwargs["user_id"] = clean_uid
            except (TypeError, ValueError):
                kwargs["user_id"] = clean_uid
        return fn(**kwargs)

    def _resolve_fallback_user_id(self) -> str:
        if callable(self._default_user_id_fn):
            try:
                uid = str(self._default_user_id_fn() or "").strip()
                if uid:
                    return uid
            except Exception:
                pass
        return ""

    def target(self, *, role_id: str = "", user_id: str = "") -> dict[str, Any]:
        if not self.registered or not self.is_active():
            return _rejected("unregistered_extension")
        requested = str(role_id or "").strip()
        host_role = "" if requested in (self._primary_role, "default") else requested
        clean_uid = str(user_id or "").strip()
        try:
            raw = self._call_get_extension_target(role_id=host_role, user_id=clean_uid)
            # Multi-target / multi-role disambiguation: if host reports ambiguous_target and we
            # know an unambiguous owner/session user_id, retry once with explicit user_id so
            # multi-channel users (e.g. QQ + Android) don't silently drop to 0/5 auto-grant.
            if (
                not clean_uid
                and not discard_awaitable(raw)
                and isinstance(raw, Mapping)
                and raw.get("ok") is not True
                and (raw.get("reason") or raw.get("error")) in ("ambiguous_target", "account_not_authorized")
            ):
                fallback_uid = self._resolve_fallback_user_id()
                if fallback_uid:
                    retry_raw = self._call_get_extension_target(role_id=host_role, user_id=fallback_uid)
                    if not discard_awaitable(retry_raw) and isinstance(retry_raw, Mapping) and retry_raw.get("ok") is True:
                        raw = retry_raw
                        clean_uid = fallback_uid
        except Exception as exc:
            diagnostics.logger.debug(
                "Private window unavailable: %s", type(exc).__name__
            )
            return _rejected("target_unavailable")
        if (
            discard_awaitable(raw)
            or not isinstance(raw, Mapping)
            or not self.is_active()
        ):
            return _rejected("authorization_changed")
        if raw.get("ok") is not True:
            reason = raw.get("reason") or raw.get("error")
            if reason not in (
                "unregistered_extension",
                "account_not_authorized",
                "ambiguous_target",
                "authorization_changed",
                "target_not_found",
                "capability_denied",
            ):
                reason = "target_unavailable"
            return _rejected(reason)
        if any(
            not isinstance(raw.get(k), str) or not raw[k].strip() for k in _IDENTITY
        ):
            return _rejected("missing_attribution")
        if (host_role and raw["role_id"] != host_role) or (
            user_id and user_id != raw["user_id"]
        ):
            return _rejected("identity_conflict")
        if raw.get("scope", "private") != "private" or raw.get("group_id"):
            return _rejected("private_target_required")
        permissions = raw.get("capabilities")
        if not isinstance(permissions, (tuple, list, set, frozenset)):
            return _rejected("capability_denied")
        return {
            **{k: raw[k] for k in _IDENTITY},
            "ok": True,
            "authorized": True,
            "scope": "private",
            "extension_id": MAP_ID,
            "map_role_id": self._primary_role if not host_role else host_role,
            "capabilities": tuple(sorted(self._requested.intersection(permissions))),
        }

    @staticmethod
    def _arguments(method: Any, kwargs: dict[str, Any], *, name: str = "") -> dict[str, Any]:
        params = inspect.signature(method).parameters
        if any(item.kind == inspect.Parameter.VAR_KEYWORD for item in params.values()):
            return kwargs
        required_keys = {*_TARGET, "extension_id", "extension_token"}
        if name == "record_external_afterglow" and "authorization_version" not in params:
            required_keys.discard("authorization_version")
        if not required_keys <= params.keys():
            raise ValueError("incompatible_authorization")
        return {key: value for key, value in kwargs.items() if key in params}

    def _prepare(
        self, name: str, request: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if (
            request.get("scope") not in (None, "", "private")
            or request.get("scope_kind") == "group"
        ):
            return _rejected("private_target_required"), {}
        grant = self.target(
            role_id=request.get("role_id") or "", user_id=request.get("user_id") or ""
        )
        if not grant["ok"]:
            return grant, {}
        if any(
            request.get(k) and request[k] != grant[k]
            for k in ("account_id", "window_id", "authorization_version")
        ):
            return _rejected("authorization_changed"), {}
        required = {_PERMISSIONS[name]}
        if name == "extension_scene_whisper" and request.get("sync_to_chat"):
            required.add("scene_chat.deliver")
        if not required.issubset(grant["capabilities"]):
            return _rejected("capability_denied"), {}
        params = {
            **request,
            **{k: grant[k] for k in _TARGET},
            "extension_id": MAP_ID,
            "extension_token": self._token,
        }
        return grant, self._arguments(getattr(self._api, name), params, name=name)

    def current(self, grant: Mapping[str, Any]) -> bool:
        if not grant.get("ok"):
            return False
        current = self.target(role_id=grant["map_role_id"])
        return current.get("ok") is True and all(
            current[k] == grant[k] for k in (*_IDENTITY, "capabilities")
        )

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        grant, params = self._prepare(name, kwargs)
        if not grant["ok"]:
            return grant
        result = getattr(self._api, name)(*args, **params)
        if discard_awaitable(result):
            return _rejected("incompatible_signature")
        return result if self.current(grant) else _rejected("authorization_changed")

    async def _call_async(self, name: str, *args: Any, **kwargs: Any) -> Any:
        grant, params = await asyncio.to_thread(self._prepare, name, kwargs)
        if not grant["ok"]:
            return grant
        result = await getattr(self._api, name)(*args, **params)
        if not await asyncio.to_thread(self.current, grant):
            return _rejected("authorization_changed")
        return result

    def __getattr__(self, key: str) -> Callable[..., Any]:
        if key in _REGISTRATION:
            return getattr(self._api, key)
        name = _ALIAS.get(key, key)
        if name not in _PERMISSIONS:
            raise AttributeError(key)
        if name not in self._methods:
            if not (
                name == "list_extension_image_routes"
                and "submit_extension_image" in self._methods
                and callable(getattr(self._api, name, None))
            ):
                raise AttributeError(key)
        method = getattr(self._api, name)
        if inspect.iscoroutinefunction(method):

            async def async_call(*args: Any, **kwargs: Any) -> Any:
                return await self._call_async(name, *args, **kwargs)

            return async_call

        def call(*args: Any, **kwargs: Any) -> Any:
            return self._call(name, *args, **kwargs)

        return call
