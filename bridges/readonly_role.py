"""Bounded projection of the host's public read-only role interface."""

from __future__ import annotations

import asyncio
import copy
import inspect
import time
from collections.abc import Callable, Mapping
from typing import Any

from .peer_probe import PeerCapabilities, discard_awaitable


def project_role(
    raw: Any, *, user_id: str, role_id: str, window_id: str, primary: str
) -> dict[str, Any]:
    if (
        not isinstance(raw, Mapping)
        or raw.get("ok") is False
        or raw.get("available") is False
    ):
        return {}
    profile = (
        raw.get("role_profile") if isinstance(raw.get("role_profile"), Mapping) else {}
    )
    name = raw.get("role_name") or profile.get("name") or raw.get("name")
    role = str(raw.get("role_id") or profile.get("role_id") or "").strip()
    if not name and not role:
        return {}
    if role_id and role_id != primary and role_id != role:
        return {}
    if user_id and raw.get("user_id") and raw["user_id"] != user_id:
        return {}
    if window_id and raw.get("window_id") and raw["window_id"] != window_id:
        return {}
    if raw.get("schema") not in (
        None,
        "",
        "companion.role-context-snapshot.v1",
        "companion.snapshot.v1",
        "companion.readonly-context.v1",
    ):
        return {}
    out: dict[str, Any] = {
        "role_id": role or role_id or primary,
        "role_name": str(name or "").strip()[:80],
        "user_id": user_id or str(raw.get("user_id") or "")[:120],
        "effective_timezone": str(
            raw.get("effective_timezone") or raw.get("timezone") or ""
        )[:64],
    }
    for key in (
        "timezone_mode",
        "sleep_status",
        "planned_wake_at",
        "current_activity",
        "city",
        "schedule_title",
    ):
        if isinstance(raw.get(key), str):
            out[key] = raw[key].strip()[:160]
    if type(raw.get("is_sleeping")) is bool:
        out["is_sleeping"] = raw["is_sleeping"]
    for target, source, keys in (
        (
            "role_state",
            "role_state",
            ("state", "busy", "location", "activity", "mood_summary"),
        ),
        ("mood", "mood", ("mood", "label", "mood_label", "energy", "mood_summary")),
        (
            "active_sleep_execution",
            "sleep_execution",
            ("state", "status", "planned_wake_at", "resting", "wake_at"),
        ),
        (
            "life_lease",
            "life_lease",
            ("state", "kind", "title", "expires_at", "ends_at"),
        ),
    ):
        value = raw.get(target) or raw.get(source)
        if isinstance(value, Mapping):
            out[target] = {
                k: value[k]
                for k in keys
                if isinstance(value.get(k), (str, int, float, bool))
            }
    entries = raw.get("today_calendar_items") or raw.get("calendar_items")
    if isinstance(entries, list):
        out["today_calendar_items"] = [
            {
                k: item[k]
                for k in (
                    "id",
                    "title",
                    "start_at",
                    "end_at",
                    "status",
                    "location",
                    "place_id",
                )
                if isinstance(item.get(k), str)
            }
            for item in entries[:64]
            if isinstance(item, Mapping)
        ]
    return out


class RoleReader:
    """One host generation. Synchronous consumers never wait for an async getter."""

    def __init__(self, api: Any, *, primary: str, active: Callable[[], bool]) -> None:
        self.primary = primary
        self.active = active
        self._reader = PeerCapabilities(api).first(
            ("get_companion_snapshot", "get_role_context_snapshot", "get_role_profile")
        )
        self._cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
        self._pending: dict[tuple[Any, ...], asyncio.Task] = {}
        self._epoch = 0
        self.timeout = 2.0

    def clear(self) -> None:
        self._epoch += 1
        self._cache.clear()

    @property
    def connected(self) -> bool:
        return self.active() and any(
            fresh > time.monotonic() for fresh, _ in list(self._cache.values())
        )

    def _arguments(self, key: tuple[str, str, str]) -> dict[str, str] | None:
        user_id, role_id, window_id = key
        if self._reader is None or not self.active():
            return None
        requested = {"user_id": user_id, "role_id": role_id, "window_id": window_id}
        params = self._reader.filter_kwargs({k: v for k, v in requested.items() if v})
        if self._reader.missing_required(0, params):
            return None
        return params

    def _store(self, key: tuple[str, str, str], raw: Any, epoch: int) -> dict[str, Any]:
        if not self.active() or epoch != self._epoch:
            return {}
        result = project_role(
            raw, user_id=key[0], role_id=key[1], window_id=key[2], primary=self.primary
        )
        self._cache.pop(key, None)
        if result:
            if len(self._cache) >= 32:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic() + 30.0, result)
        return copy.deepcopy(result)

    def read(self, user_id: str, role_id: str, window_id: str) -> dict[str, Any]:
        key = (user_id, role_id or self.primary, window_id)
        cached = self._cache.get(key)
        if cached and time.monotonic() < cached[0] and self.active():
            return copy.deepcopy(cached[1])
        params = self._arguments(key)
        if params is None or self._reader.is_coroutine_function:
            return {}
        epoch = self._epoch
        try:
            raw = self._reader.call(**params)
        except Exception:
            raw = None
        return self._store(key, None if discard_awaitable(raw) else raw, epoch)

    async def refresh(
        self, user_id: str, role_id: str, window_id: str
    ) -> dict[str, Any]:
        key = (user_id, role_id or self.primary, window_id)
        params = self._arguments(key)
        if params is None:
            return {}
        epoch = self._epoch
        slot = (asyncio.get_running_loop(), epoch, key)

        async def fetch():
            if self._reader.is_coroutine_function:
                return await self._reader.fn(**params)
            value = await asyncio.to_thread(self._reader.fn, **params)
            return await value if inspect.isawaitable(value) else value

        async def update():
            try:
                raw = await asyncio.wait_for(fetch(), self.timeout)
            except Exception:
                raw = None
            return self._store(key, raw, epoch)

        task = self._pending.get(slot)
        if not task:
            task = asyncio.create_task(update())
            self._pending[slot] = task
            task.add_done_callback(lambda _: self._pending.pop(slot, None))
        return copy.deepcopy(await asyncio.shield(task))
