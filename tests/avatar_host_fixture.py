"""A real map authorization boundary backed by an isolated companion fixture."""

import base64

from bridges.extension_window import ExtensionWindow


class AvatarHost:
    def __init__(self, image=None):
        self.image = image
        self.allowed = True
        self.account = "one"
        self.version = "1"
        self.removed = False
        self.wrong_role = False
        self.on_read = None
        self.window = ExtensionWindow(
            self, plugin=object(), primary_role="companion", active=lambda: self.allowed
        )

    def capabilities(self):
        return {
            "cep_v2_primitives": [
                "register_extension",
                "get_extension_target",
                "get_role_public_identity",
            ],
            "extension_data_capabilities": ["role_identity.read"],
        }

    def register_extension(self, *args, **kwargs):
        return "fixture"

    def get_extension_target(self, *, role_id, **kwargs):
        return {
            "ok": True,
            "account_id": self.account,
            "role_id": role_id or "角色甲",
            "authorization_version": self.version,
            "user_id": "member",
            "platform": "demo",
            "window_id": "window-" + self.account,
            "session_id": "session",
            "owner_bot_id": "bot",
            "persona_id": "persona",
            "capabilities": ["role_identity.read"],
        }

    async def get_role_public_identity(self, **kwargs):
        if self.on_read:
            await self.on_read()
        return {
            "ok": True,
            "available": True,
            "role_id": "other" if self.wrong_role else kwargs["role_id"],
            "avatar_data_url": "data:image/png;base64,"
            + base64.b64encode(self.image).decode()
            if self.image
            else "",
            "avatar_removed": self.removed,
            "avatar_version": self.version,
        }
