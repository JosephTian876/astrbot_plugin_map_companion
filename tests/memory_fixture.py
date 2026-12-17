"""Synthetic host-authorized memory target for isolated bridge tests."""


def private_target(user_id: str = "fixture_owner"):
    def lookup(*, role_id: str = "") -> dict[str, str]:
        return {
            "user_id": user_id,
            "role_id": role_id,
            "owner_bot_id": "fixture_bot",
            "persona_id": "fixture_persona",
            "platform": "qq",
            "session_id": f"qq:FriendMessage:{user_id}",
            "scope": "private",
        }

    return lookup
