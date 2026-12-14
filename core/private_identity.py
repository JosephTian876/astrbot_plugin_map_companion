"""Validated map owner attribution. Client-supplied identifiers can only narrow access."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .services.role_scope import current_scope


_PLACEHOLDER_IDS: frozenset[str] = frozenset(
    {
        "",
        "default",
        "self",
        "bot",
        "bot_self",
        "unknown",
        "role",
        "none",
        "null",
    }
)


def _clean_identity_id(raw: Any, max_len: int = 120) -> str:
    val = str(raw or "").strip()
    if len(val) > max_len:
        return ""
    if val.casefold() in _PLACEHOLDER_IDS:
        return ""
    return val


def verified_identity(
    target: Mapping[str, Any] | None,
    *,
    explicit_user_id: str = "",
    role_id: str = "",
    scope: str = "private",
    group_id: str = "",
) -> dict[str, str]:
    """Resolve real user/bot/persona/platform/session identity (NEVER substitute role_id as user_id/persona_id)."""
    eff_scope = "group" if str(scope or "").strip().lower() == "group" else "private"
    scoped_uid, scoped_rid = current_scope()
    clean_rid = str(role_id or scoped_rid or "").strip()
    clean_gid = _clean_identity_id(group_id, 120)

    doc = dict(target) if isinstance(target, Mapping) else {}
    clean = _clean_identity_id
    uid = clean(doc.get("user_id"))
    bot = clean(doc.get("owner_bot_id") or doc.get("bot_id"))
    session = str(doc.get("session_id") or doc.get("unified_msg_origin") or "").strip()
    persona = clean(doc.get("persona_id"))
    platform = clean(doc.get("platform"))
    target_role = clean(doc.get("map_role_id") or doc.get("role_id"))
    explicit = clean(explicit_user_id)
    expected = clean_gid if eff_scope == "group" else uid
    kind = "GroupMessage" if eff_scope == "group" else "FriendMessage"
    parts = session.split(":", 2)
    mismatch = (
        len(clean_rid) > 120
        or bool(explicit_user_id and not explicit)
        or any(user and user != uid for user in (explicit, scoped_uid))
        or (doc.get("scope") and doc["scope"] != eff_scope)
        or (target_role and target_role != clean_rid)
        or (clean(doc.get("bot_id")) and clean(doc.get("bot_id")) != bot)
        or clean(doc.get("group_id")) != clean_gid
        or (doc.get("scope") and doc.get("scope") not in ("private", "group"))
        or doc.get("authorized") is False
        or doc.get("available") is False
    )
    valid = (
        not mismatch
        and all((platform, bot, persona, uid, clean_rid, expected))
        and len(parts) == 3
        and parts[1] == kind
        and bool(parts[2])
        and (
            parts[2] == expected
            or (
                eff_scope == "private"
                and doc.get("extension_id") == "astrbot_plugin_map_companion"
                and doc.get("authorized") is True
                and doc.get("authorization_version")
                and doc.get("account_id")
                and doc.get("window_id")
            )
        )
        and parts[0].lower()
        not in ("", "map", "map_companion", "external", "cron", "private_companion")
    )
    return {
        "user_id": uid,
        "role_id": clean_rid,
        "bot_id": bot,
        "owner_bot_id": bot,
        "platform": platform,
        "persona_id": persona,
        "session_id": session,
        "group_id": clean_gid,
        "scope": eff_scope,
        "identity_error": ""
        if valid
        else "identity_conflict"
        if mismatch
        else "missing_attribution",
    }


def record_owner(target: Mapping[str, Any] | None, role_id: str) -> str | None:
    """The standalone data directory and every verified account/window have disjoint keys."""
    if target is None:
        return "standalone"
    env = verified_identity(
        target,
        role_id=role_id,
        scope=str(target.get("scope") or "private"),
        group_id=str(target.get("group_id") or ""),
    )
    if env["identity_error"]:
        return None
    owner = [
        env[k]
        for k in ("platform", "owner_bot_id", "session_id", "user_id", "persona_id")
    ]
    owner.extend(str(target.get(k) or "") for k in ("account_id", "window_id"))
    return hashlib.sha256(json.dumps(owner, separators=(",", ":")).encode()).hexdigest()
