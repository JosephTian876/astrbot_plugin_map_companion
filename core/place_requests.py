"""Receipts for a memory or pin, committed in the transaction that stores the record."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PlaceRequest:
    owner: str
    role_id: str
    request_id: str
    fingerprint: str

    @classmethod
    def prepare(
        cls,
        storage: Any,
        role_id: str,
        kind: str,
        payload: Mapping[str, Any],
    ) -> PlaceRequest:
        request_id = str(payload.get("request_id") or "").strip()
        if len(request_id) > 128:
            raise ValueError("请求编号无效。")
        owner = storage.private_owner(role_id)
        if not owner:
            raise ValueError("当前窗口身份不可用，请重新连接后再操作。")
        fingerprint = ""
        if request_id:
            raw = json.dumps(
                [kind, payload],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            fingerprint = hashlib.sha256(raw.encode()).hexdigest()
        return cls(owner, role_id, request_id, fingerprint)

    def previous(self, conn: Any) -> str:
        if not self.request_id:
            return ""
        row = conn.execute(
            "SELECT fingerprint,record_id FROM place_request_receipts "
            "WHERE owner_key=? AND role_id=? AND request_id=?",
            (self.owner, self.role_id, self.request_id),
        ).fetchone()
        if not row:
            return ""
        if row["fingerprint"] != self.fingerprint:
            raise ValueError("请求编号已用于其他操作，请确认当前内容。")
        return row["record_id"]

    def commit(self, conn: Any, storage: Any, record_id: str) -> None:
        if storage.private_owner(self.role_id) != self.owner:
            raise ValueError("窗口身份已变化，请重新确认。")
        if self.request_id:
            conn.execute(
                "INSERT INTO place_request_receipts "
                "(owner_key,role_id,request_id,fingerprint,record_id) VALUES(?,?,?,?,?)",
                (
                    self.owner,
                    self.role_id,
                    self.request_id,
                    self.fingerprint,
                    record_id,
                ),
            )

    def finish_pending(self, storage: Any, status: str) -> None:
        """A lost confirmation remains unknown and is never submitted a second time."""
        if not self.request_id:
            return
        with storage.transaction() as conn:
            conn.execute(
                "UPDATE place_request_receipts SET record_id=? WHERE owner_key=? AND role_id=? "
                "AND request_id=? AND fingerprint=? AND record_id='pending'",
                (status, self.owner, self.role_id, self.request_id, self.fingerprint),
            )
