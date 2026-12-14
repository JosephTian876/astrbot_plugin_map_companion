"""Synthetic versioned artifact host with an individually revocable private window."""

import hashlib

from bridges.extension_window import ExtensionWindow


class ArtifactHost:
    def __init__(self, role_id, photos):
        self.photos = photos
        self.read = []
        self.target = dict(
            ok=True,
            user_id="fixture-user",
            account_id="fixture-account",
            role_id=role_id,
            window_id="fixture-window",
            owner_bot_id="fixture-owner",
            persona_id="fixture-persona",
            platform="qq",
            session_id="qq:FriendMessage:fixture-user",
            authorization_version="one",
            capabilities=["artifacts.read"],
        )
        self.items = [self.describe(key) for key in photos]
        self.window = ExtensionWindow(
            self, plugin=object(), primary_role=role_id, active=lambda: True
        )

    def capabilities(self):
        return {
            "cep_v2_primitives": [
                "get_extension_target",
                "register_extension",
                "list_extension_artifacts",
                "read_extension_artifact",
            ]
        }

    def register_extension(self, *args, **kwargs):
        return "test-in-memory"

    def get_extension_target(self, **kwargs):
        return dict(self.target)

    def describe(self, key):
        payload = self.photos[key]
        return {
            "kind": "image",
            "origin": "generated",
            "status": "completed",
            "artifact_id": key,
            "content_type": "image/png",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size_bytes": len(payload),
            "created_at": "2026-12-01T14:00:00Z",
            **{k: self.target[k] for k in ("role_id", "window_id", "user_id")},
        }

    def list_extension_artifacts(self, limit=6, **auth):
        assert auth["authorization_version"] == self.target["authorization_version"]
        return {"ok": True, "artifacts": self.items[:limit]}

    def read_extension_artifact(self, key, **auth):
        self.read.append(key)
        assert auth["authorization_version"] == self.target["authorization_version"]
        if key not in self.photos:
            return {"ok": False, "reason": "artifact_not_found"}
        return {"ok": True, **self.describe(key), "content": self.photos[key]}
