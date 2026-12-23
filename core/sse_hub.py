"""Lightweight bounded-queue Server-Sent Events (SSE) hub.

Pure ``core/`` module: ZERO AstrBot host imports.
Provides:
- Clean subscriber registry with bounded ``asyncio.Queue`` per client (drops oldest on backpressure)
- Max-subscriber safety cap to protect RAM
- Scope-aware privacy sanitization (``private`` vs ``group``)
- Monotonic event IDs and canonical SSE wire formatting
- Graceful ``close_all()`` on server shutdown so open streams exit cleanly
"""

from __future__ import annotations

import asyncio
import copy
import threading
import json
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .public_scope import public_event

DEFAULT_SSE_QUEUE_SIZE = 64
DEFAULT_MAX_SUBSCRIBERS = 128
DEFAULT_HEARTBEAT_SECONDS = 25.0
DEFAULT_EVENT_RING_SIZE = 64

CANONICAL_SSE_EVENTS: frozenset[str] = frozenset(
    {
        "connected",
        "presence_updated",
        "presence_tick",
        "mood_updated",
        "art_job_updated",
        "avatar_updated",
        "album_updated",
        "routine_moved",
        "room_cobuild_delta",
        "room_interaction",
        "room_proposal_created",
        "room_proposal_decided",
        "indoor_layout_updated",
        "world_updated",
        "photo_pinned",
        "photo_pin_updated",
        "photo_pin_deleted",
        "sleep_state_changed",
        "memory_added",
        "memory_deleted",
        "itinerary_updated",
        "user_device_update",
        "spatial_activity",
        "story_arc_updated",
        "room_sync_updated",
        "ui_prefs_updated",
        "cocreate_proposal_created",
        "cocreate_proposal_decided",
        "cocreate_scene_delta",
        "cocreate_session_changed",
        "cocreate_rule_fired",
    }
)


def format_sse_frame(
    event_type: str,
    data: Mapping[str, Any] | dict[str, Any],
    *,
    event_id: int | str | None = None,
) -> bytes:
    """Format one canonical Server-Sent Event frame as UTF-8 bytes."""
    clean_event = "".join(
        ch for ch in str(event_type or "message") if ch not in ("\r", "\n")
    )
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    if clean_event:
        lines.append(f"event: {clean_event}")
    for line in payload.splitlines() or ["{}"]:
        lines.append(f"data: {line}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def format_sse_comment(comment: str = "ping") -> bytes:
    """Format an SSE comment heartbeat ping frame."""
    clean = "".join(ch for ch in str(comment or "ping") if ch not in ("\r", "\n"))
    return f": {clean}\n\n".encode("utf-8")


def extract_sse_frame_seq(frame: bytes) -> int:
    """Extract the leading numeric ``id: <N>`` sequence number from a formatted SSE frame."""
    if not isinstance(frame, (bytes, bytearray)) or not frame.startswith(b"id: "):
        return 0
    nl = frame.find(b"\n")
    raw = frame[4:nl] if nl > 4 else frame[4:]
    try:
        return max(0, int(raw.strip()))
    except (TypeError, ValueError):
        return 0


@dataclass(eq=False)
class SSESubscriber:
    """Represents one connected SSE client with a bounded delivery queue."""

    scope_kind: str = "private"
    queue: asyncio.Queue[bytes | None] = field(
        default_factory=lambda: asyncio.Queue(maxsize=DEFAULT_SSE_QUEUE_SIZE)
    )
    created_at: float = field(default_factory=time.monotonic)
    closed: bool = False
    needs_sync: bool = False
    loop: asyncio.AbstractEventLoop | None = None
    accepts: Callable[[Mapping[str, Any]], bool] | None = None

    def dispatch(self, frame: bytes | None) -> bool:
        """Only touch an asyncio queue on its owning event loop."""
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if self.loop is None or current is self.loop:
            return self.push_nowait(frame)
        try:
            self.loop.call_soon_threadsafe(self.push_nowait, frame)
        except RuntimeError:
            self.closed = True
            return False
        return True

    def push_nowait(self, frame: bytes | None) -> bool:
        """Enqueue a frame without blocking; drops oldest item when full."""
        if self.closed and frame is not None:
            return False
        try:
            self.queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
            self.needs_sync = True
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                self.queue.put_nowait(frame)
                return True
            except asyncio.QueueFull:
                return False


class SSEEventHub:
    """In-memory multi-subscriber SSE event broadcaster with leak-free lifecycle."""

    def __init__(
        self,
        *,
        max_subscribers: int = DEFAULT_MAX_SUBSCRIBERS,
        queue_size: int = DEFAULT_SSE_QUEUE_SIZE,
        ring_size: int = DEFAULT_EVENT_RING_SIZE,
    ) -> None:
        self._max_subscribers = max(4, int(max_subscribers))
        self._queue_size = max(8, int(queue_size))
        self._lock = threading.RLock()
        self._subscribers: set[SSESubscriber] = set()
        self._seq: int = 0
        self.server_boot_id: str = secrets.token_hex(8)
        self._history: deque[tuple[int, str, dict[str, Any], float]] = deque(
            maxlen=max(16, int(ring_size))
        )

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @property
    def latest_seq(self) -> int:
        return self._seq

    def subscribe(
        self,
        *,
        scope_kind: str = "private",
        accepts: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> SSESubscriber:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        sub = SSESubscriber(
            scope_kind="private" if scope_kind == "private" else "group",
            queue=asyncio.Queue(maxsize=self._queue_size),
            loop=loop,
            accepts=accepts,
        )
        with self._lock:
            if len(self._subscribers) >= self._max_subscribers:
                self.unsubscribe(
                    min(self._subscribers, key=lambda item: item.created_at)
                )
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: SSESubscriber) -> None:
        with self._lock:
            self._subscribers.discard(sub)
            if not sub.closed:
                sub.dispatch(None)
                sub.closed = True

    def _snapshot(self):
        with self._lock:
            return list(self._history), self._seq

    @staticmethod
    def _visible(event_type, data, scope, sanitizer):
        if scope == "private":
            return {k: v for k, v in data.items() if k not in ("_record_owner", "_window_scope", "scope_user_id")}
        return (
            sanitizer(event_type, data, "group")
            if sanitizer
            else public_event(event_type, data)
        )

    def publish(
        self,
        event_type: str,
        data: Mapping[str, Any] | dict[str, Any],
        *,
        return_sequence: bool = False,
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None]
        | None = None,
    ) -> int:
        """Record into bounded ring buffer and broadcast an event frame to all active subscribers."""
        payload = copy.deepcopy(dict(data))
        with self._lock:
            self._seq += 1
            seq = self._seq
            if return_sequence:
                payload["seq"] = seq
            self._history.append(
                (seq, str(event_type or "message"), payload, time.time())
            )
            frames: dict[str, bytes | None] = {}
            delivered = 0
            for sub in tuple(self._subscribers):
                if sub.closed:
                    self._subscribers.discard(sub)
                    continue
                if sub.accepts and not sub.accepts(payload):
                    continue
                if sub.scope_kind not in frames:
                    visible = self._visible(
                        event_type, payload, sub.scope_kind, sanitizer
                    )
                    frames[sub.scope_kind] = (
                        format_sse_frame(event_type, visible, event_id=seq)
                        if visible is not None
                        else None
                    )
                frame = frames[sub.scope_kind]
                if frame is not None and sub.dispatch(frame):
                    delivered += 1
            return seq if return_sequence else delivered

    def poll_events(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None]
        | None = None,
        limit: int = DEFAULT_EVENT_RING_SIZE,
        server_boot_id: str = "",
        accepts: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """Return buffered events with ``seq > since_seq`` (scope-sanitized for Dashboard poll)."""
        cursor = max(0, int(since_seq or 0))
        history, head = self._snapshot()
        limit = max(
            1, min(DEFAULT_EVENT_RING_SIZE, int(limit or DEFAULT_EVENT_RING_SIZE))
        )
        needs_sync = bool(
            server_boot_id
            and server_boot_id != self.server_boot_id
            or cursor > head
            or cursor
            and history
            and cursor < history[0][0] - 1
        )
        events = []
        next_seq = head
        if not needs_sync:
            for seq, ev_type, payload, ts in history:
                if seq <= cursor or (accepts and not accepts(payload)):
                    continue
                visible = self._visible(ev_type, payload, scope_kind, sanitizer)
                if visible is None:
                    continue
                events.append(
                    {"seq": seq, "type": ev_type, "data": visible, "ts": round(ts, 3)}
                )
                if len(events) >= limit:
                    next_seq = seq
                    break
        return {
            "server_boot_id": self.server_boot_id,
            "latest_seq": next_seq,
            "head_seq": head,
            "since_seq": cursor,
            "next_seq": next_seq,
            "has_more": next_seq < head,
            "sync_required": needs_sync,
            "events": events,
            "count": len(events),
        }

    def replay_frames_with_max_seq(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None]
        | None = None,
        server_boot_id: str = "",
        accepts: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> tuple[list[bytes], bool, int]:
        """Return ``(frames, needs_sync, replayed_max_seq)`` so live SSE queues can deduplicate cleanly."""
        cursor = max(0, int(since_seq or 0))
        snapshot, head = self._snapshot()
        if (server_boot_id and server_boot_id != self.server_boot_id) or cursor > head:
            return [], True, head
        if not cursor:
            return [], False, head
        if not snapshot or cursor < snapshot[0][0] - 1:
            return [], True, head
        frames: list[bytes] = []
        for seq, ev_type, payload, _ts in snapshot:
            if seq <= cursor or (accepts and not accepts(payload)):
                continue
            visible = self._visible(ev_type, payload, scope_kind, sanitizer)
            if visible is not None:
                frames.append(format_sse_frame(ev_type, visible, event_id=seq))
        return frames, False, head

    def replay_frames_since(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None]
        | None = None,
    ) -> tuple[list[bytes], bool]:
        frames, needs_sync, _max_seq = self.replay_frames_with_max_seq(
            since_seq,
            scope_kind=scope_kind,
            sanitizer=sanitizer,
        )
        return frames, needs_sync

    def close_all(self) -> None:
        """Close all connected SSE streams cleanly during shutdown."""
        with self._lock:
            for sub in tuple(self._subscribers):
                self.unsubscribe(sub)
