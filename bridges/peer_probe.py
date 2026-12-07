"""Signature-aware capability probing for optional cross-plugin peers.

``map_companion`` talks to ``private_companion`` and ``memory_companion`` through
weakly-discovered extension objects whose method sets evolve independently.
Instead of calling blindly and swallowing ``AttributeError`` / ``TypeError``
(which also hides genuine bugs inside a connected peer), every peer method is
resolved ONCE into a :class:`PeerCallable` describing what it accepts:

- keyword parameters (or ``**kwargs``) -> unknown keys are filtered out before the call,
- required parameters -> a call that cannot satisfy them is skipped *before* it happens,
- positional slots -> a single mapping payload is passed positionally only when accepted,
- coroutine functions -> callers can ``await`` deterministically.

Pure stdlib, zero AstrBot imports.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_POSITIONAL_KINDS = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)
_KEYWORD_KINDS = (
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
    inspect.Parameter.KEYWORD_ONLY,
)


@dataclass(frozen=True)
class PeerCallable:
    """Resolved, introspected peer method (bound or plain callable)."""

    name: str
    fn: Callable[..., Any]
    keyword_names: frozenset[str]
    required_names: frozenset[str]
    positional_names: tuple[str, ...]
    accepts_var_keyword: bool
    accepts_var_positional: bool
    is_coroutine_function: bool
    signature_known: bool

    @classmethod
    def from_callable(cls, name: str, fn: Callable[..., Any]) -> PeerCallable:
        is_coro = bool(
            inspect.iscoroutinefunction(fn)
            or inspect.iscoroutinefunction(getattr(fn, "__call__", None))
            or inspect.iscoroutinefunction(getattr(fn, "func", None))
        )
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            # C-implemented / exotic callables: behave permissively but stay explicit about it.
            return cls(
                name=name,
                fn=fn,
                keyword_names=frozenset(),
                required_names=frozenset(),
                positional_names=(),
                accepts_var_keyword=True,
                accepts_var_positional=True,
                is_coroutine_function=is_coro,
                signature_known=False,
            )
        params = list(sig.parameters.values())
        keyword_names = frozenset(p.name for p in params if p.kind in _KEYWORD_KINDS)
        required = frozenset(
            p.name
            for p in params
            if p.default is inspect.Parameter.empty
            and p.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        )
        return cls(
            name=name,
            fn=fn,
            keyword_names=keyword_names,
            required_names=required,
            positional_names=tuple(p.name for p in params if p.kind in _POSITIONAL_KINDS),
            accepts_var_keyword=any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params),
            accepts_var_positional=any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params),
            is_coroutine_function=is_coro,
            signature_known=True,
        )

    # ------------------------------------------------------------ introspection
    def accepts(self, keyword: str) -> bool:
        return self.accepts_var_keyword or keyword in self.keyword_names

    def accepts_positional(self, count: int = 1) -> bool:
        return self.accepts_var_positional or len(self.positional_names) >= count

    def filter_kwargs(self, kwargs: Mapping[str, Any]) -> dict[str, Any]:
        if self.accepts_var_keyword:
            return {str(k): v for k, v in kwargs.items()}
        return {str(k): v for k, v in kwargs.items() if k in self.keyword_names}

    def missing_required(self, args_count: int, kwargs: Mapping[str, Any]) -> frozenset[str]:
        """Return required parameter names a call with ``args_count`` positionals + ``kwargs`` leaves unbound."""
        if not self.signature_known:
            return frozenset()
        bound_positionally = set(self.positional_names[: max(0, int(args_count))])
        return frozenset(n for n in self.required_names if n not in bound_positionally and n not in kwargs)

    def can_call(self, *args: Any, **kwargs: Any) -> bool:
        if len(args) > len(self.positional_names) and not self.accepts_var_positional:
            return False
        return not self.missing_required(len(args), self.filter_kwargs(kwargs))

    # ------------------------------------------------------------------- calls
    def call(self, *args: Any, **kwargs: Any) -> Any:
        """Invoke with signature-filtered kwargs. Never retries, never masks peer-internal errors."""
        return self.fn(*args, **self.filter_kwargs(kwargs))

    def call_with_payload(self, payload: Mapping[str, Any], **extra_kwargs: Any) -> Any:
        """Deliver one mapping payload in the shape the peer declares.

        - ``fn(payload, ...)`` when the first positional slot exists,
        - ``fn(**payload)`` (signature-filtered) for kwargs-only legacy peers.
        """
        if self.accepts_positional(1):
            return self.call(dict(payload), **extra_kwargs)
        merged = {**dict(payload), **extra_kwargs}
        return self.call(**merged)

    def can_call_with_payload(self, payload: Mapping[str, Any], **extra_kwargs: Any) -> bool:
        if self.accepts_positional(1):
            return self.can_call(dict(payload), **extra_kwargs)
        return self.can_call(**{**dict(payload), **extra_kwargs})


def probe_callable(owner: Any, name: str) -> PeerCallable | None:
    """Resolve ``owner.<name>`` into a :class:`PeerCallable` (``None`` when absent / not callable)."""
    if owner is None or not name:
        return None
    try:
        fn = getattr(owner, name, None)
    except Exception as exc:  # property raising on a half-initialised peer
        logger.debug("peer attribute %s probe skipped: %s", name, exc)
        return None
    if not callable(fn):
        return None
    return PeerCallable.from_callable(name, fn)


class PeerCapabilities:
    """Per-peer cache of resolved methods (resolve once, call many times)."""

    def __init__(self, owner: Any) -> None:
        self.owner = owner
        self._cache: dict[str, PeerCallable | None] = {}

    def get(self, name: str) -> PeerCallable | None:
        if name not in self._cache:
            self._cache[name] = probe_callable(self.owner, name)
        return self._cache[name]

    def has(self, name: str) -> bool:
        return self.get(name) is not None

    def first(self, names: Iterable[str]) -> PeerCallable | None:
        for name in names:
            found = self.get(name)
            if found is not None:
                return found
        return None

    def available(self, names: Iterable[str]) -> list[PeerCallable]:
        return [pc for pc in (self.get(n) for n in names) if pc is not None]

    def features(self, names: Iterable[str]) -> dict[str, bool]:
        return {n: self.has(n) for n in names}

    @property
    def api_version(self) -> str:
        try:
            return str(getattr(self.owner, "api_version", "") or "")
        except Exception:
            return ""


async def settle_awaitable(result: Any, *, timeout: float) -> Any:
    """Await ``result`` (bounded) when the peer returned an awaitable; pass through otherwise."""
    if inspect.isawaitable(result):
        return await asyncio.wait_for(result, timeout=max(0.1, float(timeout)))
    return result


def discard_awaitable(result: Any) -> bool:
    """Close an un-awaitable coroutine result from a sync call site; returns ``True`` if one was discarded."""
    if inspect.isawaitable(result):
        if inspect.iscoroutine(result):
            result.close()
        return True
    return False


__all__ = [
    "PeerCallable",
    "PeerCapabilities",
    "discard_awaitable",
    "probe_callable",
    "settle_awaitable",
]
