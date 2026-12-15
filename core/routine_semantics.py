"""Opt-in semantic fallback for authorized private calendar titles."""

from __future__ import annotations

import asyncio
import hashlib
import math
import time
from collections import Counter, OrderedDict
from collections.abc import Callable
from typing import Any

from . import diagnostics
from .prototype_router import (
    ROUTINE_INTENT_PROTOTYPE_ROUTES,
    PrototypeMatch,
    SemanticPrototypeRouter,
)

_ROUTES = ROUTINE_INTENT_PROTOTYPE_ROUTES
_EXAMPLES = tuple(text for route in _ROUTES for text in route.utterances)
_VERSION = hashlib.sha256(repr(_ROUTES).encode()).digest()


class RoutineSemantics:
    """Owned by one plugin instance, used only on its host event loop."""

    def __init__(self, resolve: Callable[[], tuple[str, Any] | None], *, timeout: float = 4.0):
        self._resolve = resolve
        self.timeout = timeout
        self._provider = None
        self._signature = None
        self._router = None
        self._gate = asyncio.Lock()
        self._pending: dict[tuple, asyncio.Task] = {}
        self._cache: OrderedDict[tuple, PrototypeMatch | None] = OrderedDict()
        self._generation = 0
        self._waiters = Counter()

    def _reset(self):
        self._generation += 1
        self._provider = self._signature = self._router = None
        self._cache.clear()
        self._gate = asyncio.Lock()
        for task in self._pending.values():
            task.cancel()
        self._pending.clear()

    def close(self):
        self._resolve = lambda: None
        self._reset()

    def _selection(self):
        try:
            selected = self._resolve()
            if not selected:
                return None
            name, provider = selected
            cfg = getattr(provider, "provider_config", {}) or {}
            if not name or cfg.get("id") != name or not callable(getattr(provider, "get_embeddings", None)):
                return None
            model = provider.get_model() or getattr(provider, "model", "") or cfg.get("embedding_model")
            if not isinstance(model, str) or not model.strip():
                return None
            return provider, (name, model, int(provider.get_dim() or 0), _VERSION)
        except Exception as exc:  # noqa: BLE001 - isolate third-party provider failures
            diagnostics.logger.debug("Title provider unavailable: %s", type(exc).__name__)
            return None

    def _current(self, generation, allowed):
        if generation != self._generation or not allowed():
            return False
        selected = self._selection()
        return bool(selected and selected[0] is self._provider and selected[1] == self._signature)

    @staticmethod
    def _bank(vectors, dim):
        if any((dim and len(v) != dim) or not all(map(math.isfinite, v)) for v in vectors):
            raise ValueError("Invalid prototype vectors")
        router = SemanticPrototypeRouter.from_embedder(_ROUTES, lambda _: vectors)
        router._embed_fn = None
        return router

    async def _compute(self, generation, title, allowed):
        async with self._gate:
            if not self._current(generation, allowed):
                return None
            if self._router is None:
                dimension = self._signature[2]
                vectors = await self._provider.get_embeddings(list(_EXAMPLES))
                router = await asyncio.to_thread(self._bank, vectors, dimension)
                if not self._current(generation, allowed) or asyncio.current_task().cancelling():
                    return None
                self._router = router
        if not self._current(generation, allowed):
            return None
        router = self._router
        [vector] = await self._provider.get_embeddings([title])
        if len(vector) != router.dim:
            if self._router is router and self._current(generation, allowed):
                self._signature = None  # Force a clean bank even if the provider declares an unknown dimension.
            raise ValueError("Changed title vector dimension")
        if not all(map(math.isfinite, vector)):
            raise ValueError("Invalid title vector")
        return router.match_vector(vector)

    async def match(
        self, title: str, scope: str, allowed: Callable[[], bool],
    ) -> PrototypeMatch | None:
        text = title.strip()[:120] if isinstance(title, str) else ""
        if not text or not scope or not allowed():
            return None
        selected = self._selection()
        if not selected:
            self._reset()
            return None
        provider, signature = selected
        if provider is not self._provider or signature != self._signature:
            self._reset()
            self._provider, self._signature = selected

        generation = self._generation
        key = (generation, scope, hashlib.sha256(text.encode()).digest())
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        task = self._pending.get(key)
        if not task:
            task = asyncio.create_task(self._compute(generation, text, allowed))
            self._pending[key] = task
            task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        self._waiters[task] += 1
        try:
            done, _ = await asyncio.wait({task}, timeout=self.timeout)
            if not done:
                task.cancel()
                return None
            if task.cancelled() or task.cancelling() or not self._current(generation, allowed):
                return None
            result = task.result()
            self._cache[key] = result
            if len(self._cache) > 256:
                self._cache.popitem(last=False)
            return result
        except Exception as exc:  # noqa: BLE001 - isolate third-party provider failures
            diagnostics.logger.debug("Routine title fallback: %s", type(exc).__name__)
            return None
        finally:
            self._waiters[task] -= 1
            if not self._waiters[task]:
                del self._waiters[task]
                if self._pending.get(key) is task:
                    self._pending.pop(key)
                    if not task.done() and not task.cancelling():
                        task.cancel()


class CalendarTitleRouter:
    """Bridge synchronous calendar reconciliation workers to the host loop."""

    def __init__(self, service, loop, scope, allowed):
        self.service = service
        self.loop = loop
        self.scope = scope
        self.allowed = allowed
        self.queried = False
        self._deadline = None
        self._misses: set[str] = set()

    def match_text(self, title):
        if not self.loop or not self.loop.is_running():
            return None
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            return None
        self.queried = True
        # One reconciliation budget, including retries of duplicate calendar items.
        if self._deadline is None:
            self._deadline = time.monotonic() + self.service.timeout + 0.1
        remaining = self._deadline - time.monotonic()
        if remaining <= 0 or title in self._misses:
            return None
        request = self.service.match(title, self.scope, self.allowed)
        try:
            result = asyncio.run_coroutine_threadsafe(request, self.loop)
        except RuntimeError:
            request.close()
            return None
        try:
            match = result.result(timeout=remaining)
            if match is None:
                self._misses.add(title)
            return match
        except Exception as exc:  # noqa: BLE001 - isolate third-party provider failures
            result.cancel()
            diagnostics.logger.debug("Unable to classify calendar title: %s", type(exc).__name__)
            return None
