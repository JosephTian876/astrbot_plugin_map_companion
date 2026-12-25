"""Read only completed generated images explicitly granted to this private map window."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from .extension_window import ExtensionWindow

_IMAGE_LIMIT = 32 * 1024 * 1024
_HASH = re.compile("[a-f0-9]{64}")


class ArtifactError(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ApprovedArtifacts:
    def __init__(self, api: Any, role_id: str = "", user_id: str = "") -> None:
        if not isinstance(api, ExtensionWindow):
            raise ArtifactError("not_connected" if api is None else "unsupported_host")
        self.api = api
        self.grant = api.target(role_id=role_id, user_id=user_id)
        if not self.grant["ok"]:
            raise ArtifactError(self.grant["reason"])
        if "artifacts.read" not in self.grant["capabilities"]:
            raise ArtifactError("capability_denied")
        self._target = {
            k: self.grant[k]
            for k in ("user_id", "role_id", "window_id", "authorization_version")
        }

    def check(self) -> None:
        if not self.api.current(self.grant):
            raise ArtifactError("authorization_changed")

    def eligible(self, item: Any) -> bool:
        if not isinstance(item, Mapping) or any(
            item.get(k) != self.grant[k] for k in ("user_id", "role_id", "window_id")
        ):
            return False
        if (
            item.get("kind") != "image"
            or item.get("origin") != "generated"
            or item.get("status") != "completed"
        ):
            return False
        aid = item.get("artifact_id")
        return bool(
            isinstance(aid, str)
            and 0 < len(aid) <= 160
            and aid.strip() == aid
            and not any(c in aid for c in ("/", "\\", "..", "\x00"))
            and _HASH.fullmatch(str(item.get("sha256") or ""))
            and item.get("content_type") in ("image/png", "image/jpeg", "image/webp")
        )

    def _request(self, name: str, *args: Any, **params: Any) -> Mapping[str, Any]:
        call = getattr(self.api, name, None)
        if not callable(call):
            raise ArtifactError("unsupported_host")
        self.check()
        try:
            doc = call(*args, **params, **self._target)
        except Exception as exc:
            raise ArtifactError("artifact_store_unavailable") from exc
        if not isinstance(doc, Mapping) or doc.get("ok") is not True:
            reason = doc.get("reason") if isinstance(doc, Mapping) else ""
            if reason not in (
                "artifact_not_found",
                "capability_denied",
                "authorization_changed",
                "account_not_authorized",
                "artifact_receipt_invalid",
            ):
                reason = "artifact_store_unavailable"
            raise ArtifactError(reason)
        return doc

    def list(self, limit: int) -> list[Mapping[str, Any]]:
        items = self._request("list_extension_artifacts", limit=limit).get("artifacts")
        if not isinstance(items, list):
            raise ArtifactError("artifact_receipt_invalid")
        return items[:limit]

    def read(self, artifact_id: str, *, sha256: str = "") -> bytes:
        item = self._request("read_extension_artifact", artifact_id)
        if not self.eligible(item) or item["artifact_id"] != artifact_id:
            raise ArtifactError("artifact_receipt_invalid")
        data = item.get("content")
        if not isinstance(data, bytes) or not 0 < len(data) <= _IMAGE_LIMIT:
            raise ArtifactError("artifact_receipt_invalid")
        if item.get("size_bytes") != len(data) or (sha256 and item["sha256"] != sha256):
            raise ArtifactError("artifact_receipt_invalid")
        if item["sha256"] != hashlib.sha256(data).hexdigest():
            raise ArtifactError("artifact_receipt_invalid")
        mime = item["content_type"]
        if not (
            mime == "image/png"
            and data.startswith(b"\x89PNG\r\n\x1a\n")
            or mime == "image/jpeg"
            and data.startswith(b"\xff\xd8\xff")
            or mime == "image/webp"
            and data.startswith(b"RIFF")
            and data[8:12] == b"WEBP"
        ):
            raise ArtifactError("artifact_receipt_invalid")
        self.check()
        return data
