"""Order spatial interactions without storing platform identifiers or activity text."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .services.role_scope import current_scope


def activity_scope(service, role: str, world: str):
    owner = service.private_owner(role)
    if not owner:
        return None
    standalone = current_scope()[0] if owner == "standalone" else ""
    version = "" if owner == "standalone" else service.client_scope(role)
    scope = hashlib.sha256(json.dumps([owner, standalone, version]).encode()).hexdigest()
    return scope, role, world


@dataclass(frozen=True)
class SessionEvent:
    scope: tuple[str, str, str]
    source: str
    session: str
    phase: str
    revision: int
    observed: float

    @classmethod
    def parse(cls, scope, interaction, raw):
        source = interaction.source
        session = interaction.session_id
        if not scope or (source in ("together", "game") and not session):
            return None
        revision = raw.get("revision", -1)
        if type(revision) is not int or ("revision" in raw and not 0 <= revision < 2**63):
            return None
        try:
            stamp = datetime.fromisoformat(interaction.occurred_at)
            if stamp.tzinfo is None:
                return None
            observed = stamp.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        key = hashlib.sha256(json.dumps([source, session]).encode()).hexdigest()
        return cls(scope, source, key, interaction.phase, revision, observed)

    def claim(self, conn: Any, expires_at: str) -> bool:
        """Called under the same transaction as the position and any match memory."""
        scope = self.scope
        identity = (*scope, self.session)
        old = conn.execute(
            """SELECT * FROM spatial_sessions
               WHERE owner_key=? AND role_id=? AND world_id=? AND session_key=?""",
            identity,
        ).fetchone()
        if old and (
            self.observed < old["observed"] or (old["revision"] >= 0 and self.revision <= old["revision"])
        ):
            return False
        if self.phase == "end":
            if not old or not old["controlling"]:
                return False
            conn.execute(
                """UPDATE spatial_sessions SET controlling=0, ended=1, revision=?, observed=?
                   WHERE owner_key=? AND role_id=? AND world_id=? AND session_key=?""",
                (self.revision, self.observed, *identity),
            )
            return True
        if self.source in ("game", "together"):
            if old and (old["ended"] or not old["controlling"] or self.phase == "start"):
                return False
            if not old and self.phase != "start":
                return False
        current = conn.execute(
            "SELECT max(observed) AS observed FROM spatial_sessions WHERE role_id=? AND world_id=?",
            scope[1:],
        ).fetchone()
        if current["observed"] is not None and current["observed"] > self.observed:
            return False
        conn.execute(
            "UPDATE spatial_sessions SET controlling=0 WHERE role_id=? AND world_id=? AND controlling=1",
            scope[1:],
        )
        conn.execute(
            """INSERT INTO spatial_sessions
                (owner_key,role_id,world_id,session_key,revision,observed,expires_at,controlling,ended)
                VALUES(?,?,?,?,?,?,?,1,0)
                ON CONFLICT(owner_key,role_id,world_id,session_key) DO UPDATE SET
                    controlling=1,ended=0,revision=excluded.revision,observed=excluded.observed,
                    expires_at=excluded.expires_at""",
            (*identity, self.revision, self.observed, expires_at),
        )
        return True


def release_expired(conn, presence, *, now_iso: str = ""):
    row = conn.execute(
        """SELECT owner_key FROM spatial_sessions WHERE role_id=? AND world_id=?
           AND controlling=1 AND (expires_at=? OR (?<>'' AND expires_at<=?))""",
        (presence.role_id, presence.world_id, presence.co_present_expires_at, now_iso, now_iso),
    ).fetchone()
    if not row:
        return None
    key = (row["owner_key"], presence.role_id, presence.world_id)
    conn.execute(
        """UPDATE spatial_sessions SET controlling=0, ended=1
           WHERE owner_key=? AND role_id=? AND world_id=? AND controlling=1""",
        key,
    )
    return key


def release_active_sessions(conn, role_id: str, world_id: str) -> list[tuple[str, str, str]]:
    """Release all controlling spatial sessions for ``(role_id, world_id)`` on manual observe/leave."""
    rows = conn.execute(
        """SELECT DISTINCT owner_key FROM spatial_sessions
           WHERE role_id=? AND world_id=? AND controlling=1""",
        (role_id, world_id),
    ).fetchall()
    if not rows:
        return []
    conn.execute(
        """UPDATE spatial_sessions SET controlling=0, ended=1
           WHERE role_id=? AND world_id=? AND controlling=1""",
        (role_id, world_id),
    )
    return [(row["owner_key"], role_id, world_id) for row in rows]


def is_session_controlling_or_ended(conn, key: tuple[str, str, str]) -> bool:
    """Return True when the latest session row for ``key`` is controlling (split-brain) or ended."""
    row = conn.execute(
        """SELECT controlling, ended FROM spatial_sessions
           WHERE owner_key=? AND role_id=? AND world_id=?
           ORDER BY observed DESC LIMIT 1""",
        key,
    ).fetchone()
    if row is None:
        return True
    return bool(row["controlling"] or row["ended"])
