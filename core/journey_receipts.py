"""Durable private journey ownership and exact arrival-to-memory associations."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .map_service import MapCompanionService


class JourneyReceipts:
    def __init__(self, service: MapCompanionService) -> None:
        self.service = service
        self.storage = service.storage

    def authority(self, role_id: str) -> str:
        owner = self.service.private_owner(role_id)
        if not owner:
            return ""
        window = self.service.memory_target(role_id) or {}
        version = (
            window.get("authorization_version") or window.get("grant_version") or ""
        )
        return hashlib.sha256(json.dumps([owner, version]).encode()).hexdigest()

    def start(
        self,
        journey_id: str,
        role_id: str,
        world_id: str,
        place_id: str,
        scope: str,
        authority: str,
    ) -> None:
        with self.storage.transaction() as conn:
            conn.execute(
                """INSERT INTO journey_receipts(journey_id, role_id, world_id, place_id, scope, authority)
                VALUES(?,?,?,?,?,?)""",
                (journey_id, role_id, world_id, place_id, scope, authority),
            )

    def arrive(
        self, journey_id: str, role_id: str, world_id: str, place_id: str, log_id: str
    ) -> bool:
        authority = self.authority(role_id)
        if not authority or not journey_id:
            return False
        with self.storage.transaction() as conn:
            result = conn.execute(
                """UPDATE journey_receipts SET log_id=? WHERE journey_id=? AND scope='private'
                AND role_id=? AND world_id=? AND place_id=? AND authority=? AND log_id IS NULL""",
                (log_id, journey_id, role_id, world_id, place_id, authority),
            )
            return bool(result.rowcount)

    def resolve(
        self, log_id: str, role_id: str, world_id: str, place_id: str
    ) -> dict[str, Any] | None:
        authority = self.authority(role_id)
        if not log_id or not authority:
            return None
        with self.storage.transaction() as conn:
            row = conn.execute(
                """SELECT * FROM journey_receipts WHERE log_id=? AND scope='private'
                AND role_id=? AND world_id=? AND place_id=? AND authority=?""",
                (log_id, role_id, world_id, place_id, authority),
            ).fetchone()
        return dict(row) if row else None

    def record_memory(self, log_id: str, receipt: Mapping[str, Any]) -> None:
        status = self.service._memory_status(receipt)
        mid = receipt.get("memory_id") if status in ("recorded", "deduplicated") else ""
        with self.storage.transaction() as conn:
            conn.execute(
                """UPDATE journey_receipts SET memory_status=?, memory_id=?
                WHERE log_id=? AND memory_id=''""",
                (status, mid, log_id),
            )

    def arrival_log(self, journey_id: str, role_id: str, world_id: str, place_id: str) -> str:
        """An authorized arrival can still trigger a photo without a diary entry."""
        authority = self.authority(role_id)
        if not journey_id or not authority:
            return ""
        with self.storage.transaction() as conn:
            row = conn.execute(
                """SELECT log_id FROM journey_receipts WHERE journey_id=? AND role_id=? AND world_id=?
                AND place_id=? AND authority=? AND scope='private'""",
                (journey_id, role_id, world_id, place_id, authority),
            ).fetchone()
        return str(row["log_id"] or "") if row else ""

    def claim_image(self, receipt: Mapping[str, Any], art_key: str) -> bool:
        if not receipt["memory_id"] or not art_key:
            return False
        with self.storage.transaction() as conn:
            result = conn.execute(
                """UPDATE journey_receipts SET art_key=?, photo_status='pending'
                WHERE log_id=? AND memory_id=? AND authority=? AND art_key=''""",
                (
                    art_key,
                    receipt["log_id"],
                    receipt["memory_id"],
                    receipt["authority"],
                ),
            )
            return bool(result.rowcount)

    def record_image(self, log_id: str, art_key: str, status: str) -> None:
        with self.storage.transaction() as conn:
            conn.execute(
                "UPDATE journey_receipts SET photo_status=? WHERE log_id=? AND art_key=? AND photo_status='pending'",
                (status, log_id, art_key),
            )
