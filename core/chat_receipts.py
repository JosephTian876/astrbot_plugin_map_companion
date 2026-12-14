"""Private quick-chat receipts. The original message rows remain the sole copy of text."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .storage import MapStorage
from .world_models import SceneMessage


@dataclass(frozen=True)
class ChatOperation:
    owner: str
    role_id: str
    world_id: str
    place_id: str
    request_id: str
    fingerprint: str

    @classmethod
    def create(
        cls,
        owner: str,
        role_id: str,
        world_id: str,
        place_id: str,
        request_id: str,
        content: Any,
    ) -> ChatOperation:
        if not owner or not request_id or len(request_id) > 128:
            raise ValueError("缺少窗口身份或请求编号无效。")
        raw = json.dumps(
            [role_id, world_id, place_id, content],
            sort_keys=True,
            separators=(",", ":"),
        )
        return cls(
            owner,
            role_id,
            world_id,
            place_id,
            request_id,
            hashlib.sha256(raw.encode()).hexdigest(),
        )

    def reserve(self, storage: MapStorage) -> dict[str, Any] | None:
        with storage.transaction() as conn:
            if storage.private_owner(self.role_id) != self.owner:
                raise ValueError("会话已切换，请刷新后再操作。")
            cursor = conn.execute(
                """INSERT INTO scene_chat_receipts(owner_key,request_id,fingerprint) VALUES(?,?,?)
                ON CONFLICT(owner_key,request_id) DO NOTHING""",
                (self.owner, self.request_id, self.fingerprint),
            )
            if cursor.rowcount:
                return None
            existing = conn.execute(
                "SELECT * FROM scene_chat_receipts WHERE owner_key=? AND request_id=?",
                (self.owner, self.request_id),
            ).fetchone()
            if existing["fingerprint"] != self.fingerprint:
                raise ValueError("该请求编号已用于其他内容，请重新提交。")
            result: dict[str, Any] = {
                "ok": False,
                "status": "unknown",
                "request_id": self.request_id,
                "deduplicated": True,
                "active_scene": False,
                "memory_synced": False,
                "history_recorded": False,
                "delivered": False,
                "synced_to_qq": False,
                "delivery_status": "unknown",
                "message": "这次随聊已经提交，尚未确认结果。请勿重复发送。",
            }
            if not existing["reply_id"]:
                return result
            rows = conn.execute(
                """SELECT * FROM scene_messages WHERE owner_key=? AND role_id=? AND world_id=? AND place_id=?
                AND id IN (?,?)""",
                (
                    self.owner,
                    self.role_id,
                    self.world_id,
                    self.place_id,
                    existing["user_message_id"],
                    existing["reply_id"],
                ),
            )
            messages = {
                row["id"]: SceneMessage.from_dict(dict(row)).to_dict() for row in rows
            }
            if len(messages) != 2:
                return result
            result.pop("message")
            result.update(
                ok=True,
                status="ok",
                user_message=messages[existing["user_message_id"]],
                reply_message=messages[existing["reply_id"]],
                **json.loads(existing["status_json"]),
            )
            result["memory_synced"] = result.get("memory_status") in (
                "recorded",
                "deduplicated",
            )
            return result

    def memory_status(self, storage: MapStorage, status: str) -> None:
        with storage.transaction() as conn:
            conn.execute(
                """UPDATE scene_chat_receipts SET status_json=json_set(status_json, '$.memory_status', ?)
                WHERE owner_key=? AND request_id=? AND fingerprint=? AND reply_id<>''""",
                (status, self.owner, self.request_id, self.fingerprint),
            )

    def finish(
        self, storage: MapStorage, user_id: str, reply_id: str, **status: Any
    ) -> None:
        """Commit together with both original messages."""
        with storage.transaction() as conn:
            cursor = conn.execute(
                """UPDATE scene_chat_receipts SET user_message_id=?,reply_id=?,status_json=?
                WHERE owner_key=? AND request_id=? AND fingerprint=? AND reply_id=''""",
                (
                    user_id,
                    reply_id,
                    json.dumps(status),
                    self.owner,
                    self.request_id,
                    self.fingerprint,
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError("无法确认随聊请求，已停止保存。")
