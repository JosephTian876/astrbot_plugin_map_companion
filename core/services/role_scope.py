"""Per ``(user_id, role_id)`` scoping for owner-private live state (Plan-A M2).

The map companion used to keep the phone GPS context, travel trail, flight arc,
trip plan and manual mood override as single process-global attributes, so two
companion roles (or two users) silently overwrote each other. This module gives
every domain service one tiny, explicit seam:

* :class:`UserDeviceState` — the complete owner-private live state of ONE scope.
* :func:`role_scoped` — decorator for public entry points; binds the caller's
  ``(user_id, role_id)`` for the duration of the call (nested calls inherit it,
  explicit arguments rebind it, and it is always reset afterwards).
* :func:`current_scope` — the bound scope (``("", "")`` = primary owner / default
  role, i.e. 100% legacy behaviour when callers omit both ids).
* :func:`namespace_bundle_for_role` — clones a WorldPack bundle under per-role ids
  so a newly seen role gets its own world instead of borrowing another role's.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import inspect
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, TypeVar

from ..worldpack import WorldBundle

ScopeKey = tuple[str, str]
PRIMARY_SCOPE: ScopeKey = ("", "")

_ACTIVE_SCOPE: ContextVar[ScopeKey | None] = ContextVar("map_companion_active_scope", default=None)
_MEMORY_TARGET: ContextVar[Mapping[str, str] | None] = ContextVar("map_memory_target", default=None)
_SLUG_UNSAFE_RE = re.compile(r"[^a-z0-9_-]+")

F = TypeVar("F", bound=Callable[..., Any])


@dataclass
class UserDeviceState:
    """Owner-private live state of exactly one ``(user_id, role_id)`` scope."""

    live_user_context: dict[str, Any] | None = None
    last_known_user_location: dict[str, Any] | None = None
    last_location_revoked: bool = False
    location_reset_at: float = 0
    location_generation: int = 0
    location_grant: str = ""
    cleanup_pending: bool = False
    user_travel_trail: list[dict[str, Any]] = field(default_factory=list)
    user_flight_arc: dict[str, Any] | None = None
    user_trip_plan: dict[str, Any] | None = None
    user_travel_state: dict[str, Any] | None = None
    manual_mood_override: dict[str, str] | None = None


def normalize_scope_id(raw: Any) -> str:
    """Normalize a user/role identifier to a trimmed string (``None`` -> ``""``)."""
    return str(raw if raw is not None else "").strip()


def current_scope() -> ScopeKey:
    """Return the bound ``(user_id, role_key)`` scope, or :data:`PRIMARY_SCOPE`."""
    return _ACTIVE_SCOPE.get() or PRIMARY_SCOPE


def current_memory_target() -> Mapping[str, str] | None:
    """Host-verified window for this invocation. Never sourced from a tool payload."""
    return _MEMORY_TARGET.get()


@contextmanager
def bind_memory_target(target: Mapping[str, str]) -> Iterator[None]:
    token = _MEMORY_TARGET.set(dict(target))
    try:
        yield
    finally:
        _MEMORY_TARGET.reset(token)


def has_bound_scope() -> bool:
    return _ACTIVE_SCOPE.get() is not None


@contextmanager
def bind_scope(user_id: Any = None, role_key: Any = None) -> Iterator[ScopeKey]:
    """Bind ``(user_id, role_key)``; ``None`` parts inherit the enclosing scope."""
    outer = current_scope()
    key: ScopeKey = (
        outer[0] if user_id is None else normalize_scope_id(user_id),
        outer[1] if role_key is None else normalize_scope_id(role_key),
    )
    token = _ACTIVE_SCOPE.set(key)
    try:
        yield key
    finally:
        _ACTIVE_SCOPE.reset(token)


def _extract_ids(sig: inspect.Signature, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, Any]:
    try:
        bound = sig.bind_partial(*args, **kwargs)
    except TypeError:
        return None, None
    params = bound.arguments
    user_id = params.get("user_id")
    role_id = params.get("role_id")
    for name in ("payload", "snapshot", "event"):
        carrier = params.get(name)
        if isinstance(carrier, Mapping):
            if user_id is None and carrier.get("user_id") not in (None, ""):
                user_id = carrier.get("user_id")
            if role_id is None and carrier.get("role_id") not in (None, ""):
                role_id = carrier.get("role_id")
    return user_id, role_id


def role_scoped(func: F) -> F:
    """Bind the caller's ``(user_id, role_id)`` scope around a service entry point.

    Ids are read from ``user_id`` / ``role_id`` parameters or from a ``payload`` /
    ``snapshot`` / ``event`` mapping. The role is canonicalised through the host's
    ``scope_role_key(role_id)`` so the WebUI default role and the connected primary
    companion role always share the primary scope.
    """
    sig = inspect.signature(func)

    def _scope_args(self: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[Any, Any]:
        user_id, role_id = _extract_ids(sig, (self, *args), kwargs)
        role_key = None if role_id in (None, "") else self.scope_role_key(role_id)
        return (None if user_id in (None, "") else user_id), role_key

    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def _async_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            user_id, role_id = _extract_ids(sig, (self, *args), kwargs)
            if role_id in (None, ""):
                role_key = None
            else:
                role_key = await asyncio.to_thread(self.scope_role_key, role_id)
            with bind_scope(None if user_id in (None, "") else user_id, role_key):
                return await func(self, *args, **kwargs)

        return _async_wrapper  # type: ignore[return-value]

    @functools.wraps(func)
    def _sync_wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        user_id, role_key = _scope_args(self, args, kwargs)
        with bind_scope(user_id, role_key):
            return func(self, *args, **kwargs)

    return _sync_wrapper  # type: ignore[return-value]


def scoped_state_property(attr: str) -> property:
    """Expose one :class:`UserDeviceState` field under its historical attribute name."""

    def _get(self: Any) -> Any:
        return getattr(self._scoped_device_state(), attr)

    def _set(self: Any, value: Any) -> None:
        setattr(self._scoped_device_state(), attr, value)

    return property(_get, _set, doc=f"Per-(user_id, role_id) scoped ``{attr}``.")


def role_slug(role_id: Any) -> str:
    """Stable, id-safe slug for namespacing per-role world ids."""
    raw = normalize_scope_id(role_id)
    slug = _SLUG_UNSAFE_RE.sub("-", raw.lower()).strip("-")[:32]
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}" if slug else digest


def namespace_bundle_for_role(bundle: WorldBundle, role_id: str, *, role_name: str = "") -> WorldBundle:
    """Clone ``bundle`` under per-role world/indoor-space ids (zero shared rows)."""
    suffix = f"@{role_slug(role_id)}"
    world_id = f"{bundle.world.world_id}{suffix}"
    space_ids = {s.space_id: f"{s.space_id}{suffix}" for s in bundle.indoor_spaces}
    world = replace(bundle.world, world_id=world_id, role_id=role_id, role_name=role_name or bundle.world.role_name)
    places = [
        replace(
            p,
            world_id=world_id,
            indoor_space_id=space_ids.get(p.indoor_space_id or "", p.indoor_space_id),
        )
        for p in bundle.places
    ]
    spaces = [replace(s, space_id=space_ids[s.space_id], world_id=world_id) for s in bundle.indoor_spaces]
    edges = [replace(e, world_id=world_id) for e in bundle.edges]
    return replace(
        bundle,
        world=world,
        places=places,
        indoor_spaces=spaces,
        edges=edges,
        initial_presence={**dict(bundle.initial_presence or {}), "role_id": role_id, "world_id": world_id},
        sample_logs=[],
        sample_photos=[],
        sample_memories=[],
    )
