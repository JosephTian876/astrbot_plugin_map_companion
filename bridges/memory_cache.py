"""Bounded in-process recall cache. An invalidation also retires unfinished reads."""

from __future__ import annotations

import asyncio
import copy
import threading
import time
import weakref
from collections.abc import Awaitable, Callable
from typing import Any

Rows = list[dict[str, Any]]
Key = tuple[Any, ...]


class RecallCache:
    def __init__(self, *, limit: int, ttl: float) -> None:
        self.rows: dict[Key, tuple[float, Rows]] = {}
        self._limit = limit
        self._ttl = ttl
        self._lock = threading.RLock()
        self._epoch = 0
        self._peer: weakref.ReferenceType[Any] | None = None
        self._pending: dict[Key, asyncio.Task[Rows]] = {}

    def clear(self) -> None:
        with self._lock:
            self._epoch += 1
            self.rows.clear()

    def observe(self, peer: Any) -> int:
        """Pin no external plugin objects after the read completes."""
        with self._lock:
            if self._peer is None or self._peer() is not peer or peer is None:
                self.clear()
                try:
                    self._peer = weakref.ref(peer)
                except TypeError:
                    self._peer = None
            return self._epoch

    def get(self, key: Key, epoch: int) -> Rows | None:
        with self._lock:
            cached = self.rows.get(key)
            if not cached or self._epoch != epoch:
                return None
            when, items = cached
            if time.monotonic() - when > self._ttl:
                self.rows.pop(key, None)
                return None
            return copy.deepcopy(items)

    def put(self, key: Key, epoch: int, items: Rows) -> None:
        with self._lock:
            if self._epoch != epoch:
                return
            self.rows.pop(key, None)
            while len(self.rows) >= self._limit:
                self.rows.pop(next(iter(self.rows)))
            self.rows[key] = (time.monotonic(), copy.deepcopy(items))

    async def read(
        self, key: Key, epoch: int, load: Callable[[], Awaitable[Rows]]
    ) -> Rows:
        loop = asyncio.get_running_loop()
        flight = (loop, epoch, key)
        with self._lock:
            if self._epoch != epoch:
                return []
            task = self._pending.get(flight)
            if task is None:
                task = loop.create_task(load())
                self._pending[flight] = task
                task.add_done_callback(lambda done: self._retire(flight, done))
        result = await asyncio.shield(task)
        with self._lock:
            return copy.deepcopy(result) if self._epoch == epoch else []

    def _retire(self, key: Key, task: asyncio.Task[Rows]) -> None:
        with self._lock:
            self._pending.pop(key, None)
        if not task.cancelled():
            task.exception()

    async def close(self) -> None:
        self.clear()
        loop = asyncio.get_running_loop()
        with self._lock:
            tasks = [task for task in self._pending.values() if task.get_loop() is loop]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
