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
    "decision_infer": "decision.infer",
    "lookup_vision_caption": "media.vision.read",
    "publish_vision_caption": "media.vision.write",
}
_OPTIONAL_CEP_V25_CAPS = frozenset({"decision.infer", "media.vision.read", "media.vision.write"})
_REQUESTED = (frozenset(_PERMISSIONS.values()) - _OPTIONAL_CEP_V25_CAPS) | {"scene_chat.deliver", "memory.sync"}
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
_PRIVATE_SCOPES: frozenset[str] = frozenset({"private", "direct", "friend"})
_CEP_ENVELOPE_MAPPING_KEYS: tuple[str, ...] = (
    "window_id",
    "account_id",
    "authorization_version",
    "group_id",
    "context_key",
    "key",
    "role_binding",
)
_CEP_ENVELOPE_ATTRS: tuple[str, ...] = (*_CEP_ENVELOPE_MAPPING_KEYS, "scope", "scope_kind", "role")


def _unwrap_cep_scope_token(val: Any) -> str:
    """Normalize a CEP scope value (str, Enum, Mapping, or Scope object with ``.kind``).

    Fail-closed whitelist: returns ``""`` when absent, ``"private"`` ONLY for whitelisted private
    scopes, or a non-private token (``"invalid_scope"`` for unexpected truthy non-strings).
    """
    if val is None:
        return ""
    if isinstance(val, Mapping):
        if str(val.get("group_id") or "").strip():
            return "group"
        seen_private = False
        for key in ("kind", "scope_kind", "scope"):
            tok = _unwrap_cep_scope_token(val.get(key))
            if not tok:
                continue
            if tok != "private":
                return tok
            seen_private = True
        return "private" if seen_private else ""
    if isinstance(val, str):
        text = val.strip().lower()
        if not text:
            return ""
        return "private" if text in _PRIVATE_SCOPES else text
    enum_val = getattr(val, "value", None)
    if isinstance(enum_val, str):
        text = enum_val.strip().lower()
        if not text:
            return ""
        return "private" if text in _PRIVATE_SCOPES else text
    if str(getattr(val, "group_id", None) or "").strip():
        return "group"
    kind_attr = getattr(val, "kind", None)
    if kind_attr is not None and kind_attr is not val:
        return _unwrap_cep_scope_token(kind_attr)
    if hasattr(val, "native_scope_id") or hasattr(val, "account_id"):
        return ""
    return "invalid_scope" if bool(val) else ""


def inspect_cep_request_scope(
    request: Any = None,
    *,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Single source of truth for CEP v1/v2 scope classification and envelope detection.

    Whitelist-only: ONLY ``{"", "private", "direct", "friend"}`` (case-insensitive) count as private.
    Handles flat dicts, nested ``payload``/``context`` mappings, ``kwargs["context"]``, and attribute objects uniformly.
    """
    raw = request if isinstance(request, Mapping) else {}
    nested = raw.get("payload") if isinstance(raw.get("payload"), Mapping) else {}
    ext = extra if isinstance(extra, Mapping) else {}
    ext_payload = ext.get("payload") if isinstance(ext.get("payload"), Mapping) else {}

    ctx_raw = raw.get("context") if "context" in raw else (None if isinstance(request, Mapping) else request)
    nested_ctx_raw = nested.get("context") if "context" in nested else None
    ext_ctx_raw = ext.get("context") if "context" in ext else None
    ext_payload_ctx_raw = ext_payload.get("context") if "context" in ext_payload else None

    ctx_candidates = (ctx_raw, nested_ctx_raw, ext_ctx_raw, ext_payload_ctx_raw)
    ctx_maps: list[Mapping[str, Any]] = [c for c in ctx_candidates if isinstance(c, Mapping)]
    mapping_sources: list[Mapping[str, Any]] = [
        m for m in (ext, ext_payload, raw, nested, *ctx_maps) if isinstance(m, Mapping)
    ]
    obj_sources: list[Any] = [
        o for o in ctx_candidates if o is not None and not isinstance(o, Mapping)
    ]

    is_non_private = False
    for m in mapping_sources:
        for key in ("scope", "scope_kind"):
            tok = _unwrap_cep_scope_token(m.get(key))
            if tok and tok != "private":
                is_non_private = True
                break
        if is_non_private:
            break
    if not is_non_private:
        for o in obj_sources:
            for cand in (getattr(o, "scope", None), getattr(o, "scope_kind", None)):
                tok = _unwrap_cep_scope_token(cand)
                if tok and tok != "private":
                    is_non_private = True
                    break
            if is_non_private:
                break
    if not is_non_private:
        ctx_keys: list[Any] = [m.get("context_key") for m in mapping_sources] + [
            getattr(o, "context_key", None) for o in obj_sources
        ]
        for ck_raw in ctx_keys:
            ck = str(ck_raw or "").strip().lower()
            if ck and not ck.startswith(("private:", "direct:", "friend:")):
                is_non_private = True
                break
    if not is_non_private:
        group_ids: list[Any] = []
        for m in mapping_sources:
            group_ids.append(m.get("group_id"))
            sc = m.get("scope")
            if isinstance(sc, Mapping):
                group_ids.append(sc.get("group_id"))
            elif sc is not None and not isinstance(sc, str):
                group_ids.append(getattr(sc, "group_id", None))
        for o in obj_sources:
            group_ids.append(getattr(o, "group_id", None))
            sc = getattr(o, "scope", None)
            if isinstance(sc, Mapping):
                group_ids.append(sc.get("group_id"))
            elif sc is not None and not isinstance(sc, str):
                group_ids.append(getattr(sc, "group_id", None))
        if any(str(gid or "").strip() for gid in group_ids):
            is_non_private = True

    def _has_ctx(container: Mapping[str, Any]) -> bool:
        if "context" not in container:
            return False
        val = container.get("context")
        if val is None:
            return False
        return bool(val) if isinstance(val, Mapping) else True

    has_non_empty_context = any(_has_ctx(c) for c in (raw, nested, ext, ext_payload))
    has_explicit_envelope = bool(
        has_non_empty_context
        or any(m.get(k) for m in mapping_sources for k in _CEP_ENVELOPE_MAPPING_KEYS)
        or any(getattr(o, attr, None) is not None for o in obj_sources for attr in _CEP_ENVELOPE_ATTRS)
    )

    role_id = ""
    for m in mapping_sources:
        cand = str(m.get("role_id") or "").strip()
        if cand:
            role_id = cand
            break
    if not role_id:
        for m in ctx_maps:
            rb = m.get("role_binding") if isinstance(m.get("role_binding"), Mapping) else {}
            role_ref = rb.get("role") if isinstance(rb.get("role"), Mapping) else {}
            cand = str(role_ref.get("subject_id") or role_ref.get("role_id") or role_ref.get("id") or "").strip()
            if cand:
                role_id = cand
                break
    if not role_id:
        for o in obj_sources:
            rb = getattr(o, "role_binding", None)
            role_ref = getattr(rb, "role", None) if rb is not None else None
            cand = (
                getattr(o, "role_id", None)
                or getattr(role_ref, "subject_id", None)
                or getattr(role_ref, "role_id", None)
                or getattr(role_ref, "id", None)
                or ""
            )
            role_id = str(cand or "").strip()
            if role_id:
                break

    user_id = ""
    for m in mapping_sources:
        cand = str(m.get("user_id") or "").strip()
        if cand:
            user_id = cand
            break
    if not user_id:
        for o in obj_sources:
            scope_attr = getattr(o, "scope", None)
            cand = getattr(o, "user_id", None) or getattr(scope_attr, "native_scope_id", None) or ""
            user_id = str(cand or "").strip()
            if user_id:
                break

    return {
        "is_non_private": is_non_private,
        "scope_kind": "group" if is_non_private else "private",
        "has_explicit_envelope": has_explicit_envelope,
        "role_id": role_id,
        "user_id": user_id,
    }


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
            all_supported = _REQUESTED | _OPTIONAL_CEP_V25_CAPS
            self._requested = all_supported & offered if offered else _REQUESTED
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
        core_requested = self._requested - _OPTIONAL_CEP_V25_CAPS
        return {
            "bound": grant["ok"],
            "reason": grant.get("reason", ""),
            "granted": sorted(allowed),
            "pending": sorted(core_requested - allowed),
            "unavailable": sorted(_REQUESTED - core_requested),
        }

    def callback_target(self, request: Any, capability: str) -> dict[str, Any] | None:
        """Correlate the event with its origin. A default role is never proof of a user."""
        if inspect_cep_request_scope(request)["is_non_private"]:
            return None
        raw = request if isinstance(request, Mapping) else {}
        nested = raw.get("payload")
        event = nested if isinstance(nested, Mapping) else {}
        context = raw.get("context") if "context" in raw else request
        if isinstance(context, Mapping):
            ctx_scope_m = context.get("scope") if isinstance(context.get("scope"), Mapping) else {}
            ctx_rb_m = context.get("role_binding") if isinstance(context.get("role_binding"), Mapping) else {}
            ctx_role_m = ctx_rb_m.get("role") if isinstance(ctx_rb_m.get("role"), Mapping) else {}
            actual = {
                "window_id": context.get("window_id") or context.get("key"),
                "role_id": context.get("role_id") or ctx_role_m.get("subject_id") or ctx_role_m.get("role_id"),
                "user_id": context.get("user_id") or ctx_scope_m.get("native_scope_id"),
                "account_id": context.get("account_id") or ctx_scope_m.get("account_id"),
                "authorization_version": context.get("authorization_version"),
            }
        else:
            scope = getattr(context, "scope", None)
            role = getattr(getattr(context, "role_binding", None), "role", None)
            actual = {
                "window_id": getattr(context, "key", None) or getattr(context, "window_id", None),
                "role_id": getattr(role, "subject_id", None) or getattr(context, "role_id", None),
                "user_id": getattr(scope, "native_scope_id", None) or getattr(context, "user_id", None),
                "account_id": getattr(scope, "account_id", None) or getattr(context, "account_id", None),
                "authorization_version": getattr(context, "authorization_version", None),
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
        host_role = "" if requested in (self._primary_role, "default", "companion") else requested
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
            clean_uid and clean_uid != raw["user_id"]
        ):
            return _rejected("identity_conflict")
        if inspect_cep_request_scope(raw)["is_non_private"]:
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
        if inspect_cep_request_scope(request)["is_non_private"]:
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
        current = self.target(
            role_id=grant["map_role_id"],
            user_id=str(grant.get("user_id") or ""),
        )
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
