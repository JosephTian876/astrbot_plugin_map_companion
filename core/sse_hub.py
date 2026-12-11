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
import json
import secrets
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

DEFAULT_SSE_QUEUE_SIZE = 64
DEFAULT_MAX_SUBSCRIBERS = 128
DEFAULT_HEARTBEAT_SECONDS = 25.0
DEFAULT_EVENT_RING_SIZE = 64

CANONICAL_SSE_EVENTS: frozenset[str] = frozenset({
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
    "cocreate_proposal_created",
    "cocreate_proposal_decided",
    "cocreate_scene_delta",
    "cocreate_session_changed",
    "cocreate_rule_fired",
})


def format_sse_frame(
    event_type: str,
    data: Mapping[str, Any] | dict[str, Any],
    *,
    event_id: int | str | None = None,
) -> bytes:
    """Format one canonical Server-Sent Event frame as UTF-8 bytes."""
    clean_event = "".join(ch for ch in str(event_type or "message") if ch not in ("\r", "\n"))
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

    def push_nowait(self, frame: bytes | None) -> bool:
        """Enqueue a frame without blocking; drops oldest item when full."""
        if self.closed:
            return False
        try:
            self.queue.put_nowait(frame)
            return True
        except asyncio.QueueFull:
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

    def subscribe(self, *, scope_kind: str = "private") -> SSESubscriber:
        """Register a new SSE subscriber (evicts oldest if max cap reached)."""
        scope = "group" if str(scope_kind or "").strip().lower() == "group" else "private"
        if len(self._subscribers) >= self._max_subscribers:
            oldest = min(self._subscribers, key=lambda s: s.created_at)
            self.unsubscribe(oldest)
        sub = SSESubscriber(
            scope_kind=scope,
            queue=asyncio.Queue(maxsize=self._queue_size),
        )
        self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: SSESubscriber) -> None:
        """Remove a subscriber and wake any pending consumer cleanly."""
        if not sub.closed:
            sub.closed = True
            try:
                sub.queue.put_nowait(None)
            except asyncio.QueueFull:
                try:
                    sub.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    sub.queue.put_nowait(None)
                except asyncio.QueueFull:
                    pass
        self._subscribers.discard(sub)

    def publish(
        self,
        event_type: str,
        data: Mapping[str, Any] | dict[str, Any],
        *,
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None] | None = None,
    ) -> int:
        """Record into bounded ring buffer and broadcast an event frame to all active subscribers."""
        self._seq += 1
        seq = self._seq
        payload_dict = dict(data) if isinstance(data, Mapping) else {}
        self._history.append((seq, str(event_type or "message"), payload_dict, time.time()))
        if not self._subscribers:
            return 0
        private_frame: bytes | None = None
        group_frame: bytes | None = None
        group_computed = False
        delivered = 0

        for sub in list(self._subscribers):
            if sub.closed:
                self._subscribers.discard(sub)
                continue
            if sub.scope_kind == "group":
                if not group_computed:
                    group_computed = True
                    if sanitizer is not None:
                        sanitized = sanitizer(event_type, payload_dict, "group")
                        group_frame = (
                            format_sse_frame(event_type, sanitized, event_id=seq)
                            if sanitized is not None
                            else None
                        )
                    else:
                        group_frame = format_sse_frame(event_type, payload_dict, event_id=seq)
                if group_frame is None:
                    continue
                if sub.push_nowait(group_frame):
                    delivered += 1
            else:
                if private_frame is None:
                    private_frame = format_sse_frame(event_type, payload_dict, event_id=seq)
                if sub.push_nowait(private_frame):
                    delivered += 1
        return delivered

    def poll_events(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None] | None = None,
        limit: int = DEFAULT_EVENT_RING_SIZE,
    ) -> dict[str, Any]:
        """Return buffered events with ``seq > since_seq`` (scope-sanitized for Dashboard poll)."""
        cursor = max(0, int(since_seq or 0))
        eff_scope = "group" if str(scope_kind or "").strip().lower() == "group" else "private"
        lim = max(1, min(DEFAULT_EVENT_RING_SIZE, int(limit or DEFAULT_EVENT_RING_SIZE)))
        events: list[dict[str, Any]] = []
        for seq, ev_type, payload, ts in list(self._history):
            if seq <= cursor:
                continue
            if eff_scope == "group" and sanitizer is not None:
                sanitized = sanitizer(ev_type, payload, "group")
                if sanitized is None:
                    continue
                ev_data = sanitized
            else:
                ev_data = dict(payload)
            events.append({"seq": seq, "type": ev_type, "data": ev_data, "ts": round(ts, 3)})
            if len(events) >= lim:
                break
        return {
            "server_boot_id": self.server_boot_id,
            "latest_seq": self._seq,
            "since_seq": cursor,
            "events": events,
            "count": len(events),
        }

    def replay_frames_with_max_seq(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None] | None = None,
    ) -> tuple[list[bytes], bool, int]:
        """Return ``(frames, needs_sync, replayed_max_seq)`` so live SSE queues can deduplicate cleanly."""
        cursor = max(0, int(since_seq or 0))
        if cursor <= 0 or not self._history:
            return [], False, 0
        eff_scope = "group" if str(scope_kind or "").strip().lower() == "group" else "private"
        snapshot = list(self._history)
        oldest_seq = snapshot[0][0]
        needs_sync = cursor < (oldest_seq - 1) or cursor > self._seq
        frames: list[bytes] = []
        max_seq = cursor
        for seq, ev_type, payload, _ts in snapshot:
            if seq <= cursor:
                continue
            max_seq = max(max_seq, seq)
            if eff_scope == "group" and sanitizer is not None:
                sanitized = sanitizer(ev_type, payload, "group")
                if sanitized is None:
                    continue
                frames.append(format_sse_frame(ev_type, sanitized, event_id=seq))
            else:
                frames.append(format_sse_frame(ev_type, payload, event_id=seq))
        return frames, needs_sync, max_seq

    def replay_frames_since(
        self,
        since_seq: int = 0,
        *,
        scope_kind: str = "private",
        sanitizer: Callable[[str, Mapping[str, Any], str], dict[str, Any] | None] | None = None,
    ) -> tuple[list[bytes], bool]:
        frames, needs_sync, _max_seq = self.replay_frames_with_max_seq(
            since_seq,
            scope_kind=scope_kind,
            sanitizer=sanitizer,
        )
        return frames, needs_sync

    def close_all(self) -> None:
        """Close all connected SSE streams cleanly during shutdown."""
        for sub in list(self._subscribers):
            self.unsubscribe(sub)
