"""Domain repository mixin for private media files, photo pins, art jobs, travel album, and photo budgets."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import diagnostics
from ..photo_autonomy import clean_photo_metadata
from ..world_models import PhotoPin, new_id, utc_now_iso
from .common import _clean_role, _loads

_SAFE_MEDIA_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,96}$")
_LEGACY_PHOTO_KEY_RE = re.compile(r"(?:^|/)api/photos/image/([A-Za-z0-9_.-]+)(?:[?#]|$)")
_LEGACY_PHOTO_EXTS: tuple[str, ...] = ("png", "jpg", "jpeg", "webp")
_MAX_LEGACY_MEDIA_BYTES = 8 * 1024 * 1024
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _extract_legacy_photo_key(thumb_ref: str, artifact_id: str = "") -> str:
    """Extract a strict local photo key from a legacy ``photo_pins`` row (empty if unsafe/foreign)."""
    raw_ref = str(thumb_ref or "").strip()
    match = _LEGACY_PHOTO_KEY_RE.search(raw_ref)
    candidate = match.group(1) if match else ""
    if not candidate:
        aid = str(artifact_id or "").strip()
        if aid.startswith("local:"):
            candidate = aid.split(":", 1)[1].strip()
    return candidate if _SAFE_MEDIA_KEY_RE.fullmatch(candidate) else ""


def _is_valid_image_magic(raw: bytes) -> bool:
    if len(raw) < 12:
        return False
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if raw.startswith(b"\xff\xd8\xff"):
        return True
    return raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"


def _safe_resolve_legacy_photo_file(base_dir: Path, key: str) -> Path | None:
    """Resolve a regular non-symlink image strictly inside ``base_dir`` (anti-traversal)."""
    if not _SAFE_MEDIA_KEY_RE.fullmatch(str(key or "")):
        return None
    try:
        base_resolved = base_dir.resolve()
    except OSError:
        return None
    for ext in _LEGACY_PHOTO_EXTS:
        raw_path = base_resolved / f"{key}.{ext}"
        try:
            if raw_path.is_symlink():
                continue
            resolved = raw_path.resolve()
            if not resolved.is_relative_to(base_resolved):
                continue
            if resolved.is_file() and not resolved.is_symlink():
                return resolved
        except OSError:
            continue
    return None


class MediaStorageMixin:
    """Private media authorization, photo pins, background art jobs, travel album, and photo budgets."""

    # ----------------------------------------------------- Private Media Files
    def media_file(self, kind: str, key: str) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM private_media_files WHERE kind=? AND media_key=?",
                (kind, key),
            ).fetchone()

    def register_media_file(self, kind: str, key: str, target: Any, digest: str, *, pin_id: str = "") -> None:
        with self._lock:
            if self.private_owner(target.role_id) != target.owner:
                raise ValueError("当前窗口身份已变更。")
            cur = self._conn.execute(
                """INSERT INTO private_media_files(kind, media_key, owner_key, role_id, world_id, digest, pin_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind,media_key) DO UPDATE SET digest=excluded.digest, pin_id=excluded.pin_id
                WHERE private_media_files.owner_key=excluded.owner_key AND private_media_files.role_id=excluded.role_id
                    AND private_media_files.world_id=excluded.world_id""",
                (kind, key, target.owner, target.role_id, target.world_id, digest, pin_id),
            )
            if not cur.rowcount:
                raise ValueError("无法替换其他窗口的作品。")

    def _place_is_public_visible_locked(self, world_id: str, place_id: str) -> bool:
        """Return True only when ``(world_id, place_id)`` exists in ``places`` and is not ``wishlist``."""
        wid = str(world_id or "").strip()
        pid = str(place_id or "").strip()
        if not wid or not pid:
            return False
        pl = self._conn.execute(
            "SELECT kind FROM places WHERE world_id=? AND place_id=?",
            (wid, pid),
        ).fetchone()
        if not pl:
            return False
        return str(pl["kind"] or "").strip().lower() != "wishlist"

    def authorize_media_file(
        self,
        kind: str,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> str | None:
        """Return the expected content hash only for an authorized live link."""
        with self._lock:
            row = self.media_file(kind, key)
            if not row or (role_id and row["role_id"] != role_id) or (world_id and row["world_id"] != world_id):
                return None
            world = self.get_world(row["world_id"])
            if not world or world.role_id != row["role_id"]:
                return None
            owner = self.private_owner(row["role_id"])
            if row["pin_id"]:
                pin = self._conn.execute(
                    """SELECT visibility, place_id FROM photo_pins
                    WHERE pin_id=? AND role_id=? AND world_id=? AND owner_key=?""",
                    (row["pin_id"], row["role_id"], row["world_id"], row["owner_key"]),
                ).fetchone()
                if not pin:
                    return None
                if pin["visibility"] == "public":
                    if self._place_is_public_visible_locked(row["world_id"], pin["place_id"]):
                        return row["digest"]
                    return row["digest"] if (not public and row["owner_key"] == owner) else None
            return row["digest"] if not public and row["owner_key"] == owner else None

    def list_authorized_media_keys(
        self,
        kind: str,
        *,
        role_id: str,
        world_id: str,
        limit: int = 200,
    ) -> list[str]:
        """Return authorized ``private_media_files`` keys for ``(role_id, world_id)``, newest first."""
        rid = str(role_id or "").strip()
        wid = str(world_id or "").strip()
        if not rid or not wid:
            return []
        owner = self.private_owner(rid)
        if not owner:
            return []
        lim = max(1, min(500, int(limit)))
        with self._lock:
            world = self.get_world(wid)
            if not world or world.role_id != rid:
                return []
            rows = self._conn.execute(
                """SELECT media_key FROM private_media_files
                WHERE kind=? AND owner_key=? AND role_id=? AND world_id=?
                ORDER BY rowid DESC LIMIT ?""",
                (kind, owner, rid, wid, lim),
            ).fetchall()
        return [str(r["media_key"]) for r in rows]

    def resolve_legacy_photo_pin_for_media(
        self,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> dict[str, str] | None:
        """Find an authorized legacy ``photo_pins`` row not yet indexed in ``private_media_files``."""
        clean_key = str(key or "").strip()
        if not _SAFE_MEDIA_KEY_RE.fullmatch(clean_key):
            return None
        escaped = clean_key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        clauses = ["(thumb_ref LIKE ? ESCAPE '!' OR artifact_id=?)"]
        params: list[Any] = [f"%api/photos/image/{escaped}%", f"local:{clean_key}"]
        if role_id:
            clauses.append("role_id=?")
            params.append(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        sql = (
            "SELECT pin_id, owner_key, role_id, world_id, place_id, thumb_ref, artifact_id, visibility "
            f"FROM photo_pins WHERE {' AND '.join(clauses)} ORDER BY taken_at DESC, rowid DESC"
        )
        with self._lock:
            if self.media_file("photo", clean_key) is not None:
                return None
            rows = self._conn.execute(sql, params).fetchall()
            for row in rows:
                if _extract_legacy_photo_key(row["thumb_ref"], row["artifact_id"]) != clean_key:
                    continue
                world = self.get_world(row["world_id"])
                if not world or world.role_id != row["role_id"]:
                    continue
                owner = self.private_owner(row["role_id"])
                is_public_pin = (
                    row["visibility"] == "public"
                    and self._place_is_public_visible_locked(row["world_id"], row["place_id"])
                )
                if not is_public_pin and (public or not owner or row["owner_key"] != owner):
                    continue
                return {
                    "pin_id": str(row["pin_id"]),
                    "owner_key": str(row["owner_key"]),
                    "role_id": str(row["role_id"]),
                    "world_id": str(row["world_id"]),
                    "visibility": str(row["visibility"]),
                }
        return None

    def resolve_legacy_scene_art_for_media(
        self,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> dict[str, str] | None:
        """Find an authorized legacy ``travel_album`` scene art row not yet indexed in ``private_media_files``."""
        if public:
            return None
        clean_key = str(key or "").strip()
        if not _SAFE_MEDIA_KEY_RE.fullmatch(clean_key):
            return None
        escaped = clean_key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        clauses = ["(art_key=? OR cache_key=? OR image_url LIKE ? ESCAPE '!')"]
        params: list[Any] = [clean_key, clean_key, f"%api/scene/art/{escaped}%"]
        if role_id:
            clauses.append("role_id=?")
            params.append(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        sql = (
            "SELECT owner_key, role_id, world_id, art_key, cache_key, image_url "
            f"FROM travel_album WHERE {' AND '.join(clauses)} ORDER BY created_at DESC, rowid DESC"
        )
        with self._lock:
            if self.media_file("scene", clean_key) is not None:
                return None
            rows = self._conn.execute(sql, params).fetchall()
            for row in rows:
                world = self.get_world(row["world_id"])
                if not world or world.role_id != row["role_id"]:
                    continue
                owner = self.private_owner(row["role_id"])
                if not owner or row["owner_key"] != owner:
                    continue
                return {
                    "owner_key": str(row["owner_key"]),
                    "role_id": str(row["role_id"]),
                    "world_id": str(row["world_id"]),
                }
        return None

    def backfill_legacy_media_file(
        self,
        kind: str,
        key: str,
        *,
        owner_key: str,
        role_id: str,
        world_id: str,
        digest: str,
        pin_id: str = "",
    ) -> bool:
        """Idempotently insert a verified legacy media row into ``private_media_files``."""
        clean_key = str(key or "").strip()
        clean_digest = str(digest or "").strip().lower()
        if kind not in ("photo", "scene", "map_art", "map_art_history") or not _SAFE_MEDIA_KEY_RE.fullmatch(clean_key):
            return False
        if not _SHA256_HEX_RE.fullmatch(clean_digest):
            return False
        with self._lock:
            world = self.get_world(world_id)
            if not world or world.role_id != role_id:
                return False
            if pin_id:
                pin = self._conn.execute(
                    """SELECT 1 FROM photo_pins
                    WHERE pin_id=? AND role_id=? AND world_id=? AND owner_key=?""",
                    (pin_id, role_id, world_id, owner_key),
                ).fetchone()
                if not pin:
                    return False
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO private_media_files(
                    kind, media_key, owner_key, role_id, world_id, digest, pin_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (kind, clean_key, owner_key, role_id, world_id, clean_digest, pin_id),
            )
            return bool(cur.rowcount)

    def backfill_legacy_photo_pin_media(self, photo_pins_dir: Path | None = None) -> int:
        """Idempotently backfill ``private_media_files`` for valid legacy ``photo_pins`` on disk."""
        target_dir = (photo_pins_dir or (self.data_dir / "photo_pins")).resolve()
        if not target_dir.is_dir():
            return 0
        with self._lock:
            rows = self._conn.execute(
                """SELECT p.pin_id, p.owner_key, p.role_id, p.world_id, p.thumb_ref, p.artifact_id
                FROM photo_pins p
                INNER JOIN worlds w ON w.world_id = p.world_id AND w.role_id = p.role_id
                WHERE NOT EXISTS (
                    SELECT 1 FROM private_media_files m
                    WHERE m.kind = 'photo' AND m.pin_id = p.pin_id
                )
                ORDER BY p.taken_at DESC, p.rowid DESC"""
            ).fetchall()
        if not rows:
            return 0

        healed = 0
        seen_keys: set[str] = set()
        for row in rows:
            key = _extract_legacy_photo_key(row["thumb_ref"], row["artifact_id"])
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            file_path = _safe_resolve_legacy_photo_file(target_dir, key)
            if file_path is None:
                continue
            try:
                raw = file_path.read_bytes()
            except OSError:
                continue
            if not raw or len(raw) > _MAX_LEGACY_MEDIA_BYTES or not _is_valid_image_magic(raw):
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if self.backfill_legacy_media_file(
                "photo",
                key,
                owner_key=str(row["owner_key"]),
                role_id=str(row["role_id"]),
                world_id=str(row["world_id"]),
                digest=digest,
                pin_id=str(row["pin_id"]),
            ):
                healed += 1
        if healed:
            diagnostics.logger.info("Backfilled %d legacy photo_pins into private_media_files", healed)
        return healed

    # ---------------------------------------------- M3: Legacy Footprint Claim
    _LEGACY_CLAIM_TABLES: tuple[tuple[str, str], ...] = (
        ("photo_pins", "photo_pins"),
        ("travel_album", "travel_album"),
        ("place_memories", "place_memories"),
        ("art_jobs", "art_jobs"),
        ("scene_messages", "scene_messages"),
    )

    def inspect_unclaimed_legacy_footprints(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Count legacy rows with ``owner_key=''`` belonging to valid worlds of ``role_id``."""
        clean_rid = _clean_role(role_id)
        clean_wid = str(world_id or "").strip()
        counts: dict[str, int] = {name: 0 for _, name in self._LEGACY_CLAIM_TABLES}
        with self._lock:
            if clean_wid:
                world_rows = self._conn.execute(
                    "SELECT world_id, role_id FROM worlds WHERE world_id=?",
                    (clean_wid,),
                ).fetchall()
            elif clean_rid:
                world_rows = self._conn.execute(
                    "SELECT world_id, role_id FROM worlds WHERE role_id=?",
                    (clean_rid,),
                ).fetchall()
            else:
                world_rows = self._conn.execute("SELECT world_id, role_id FROM worlds").fetchall()
            world_ids = [str(r["world_id"]) for r in world_rows]
            if not world_ids:
                return {"total": 0, "world_ids": [], "counts": counts}
            ph = ",".join("?" for _ in world_ids)
            for table, key in self._LEGACY_CLAIM_TABLES:
                try:
                    row = self._conn.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE owner_key = \'\' AND world_id IN ({ph})',
                        world_ids,
                    ).fetchone()
                    counts[key] = int(row[0]) if row else 0
                except sqlite3.OperationalError:
                    counts[key] = 0
        total = sum(counts.values())
        return {
            "total": total,
            "world_ids": world_ids,
            "counts": counts,
            "photo_pins": counts["photo_pins"],
            "travel_album": counts["travel_album"],
            "place_memories": counts["place_memories"],
            "art_jobs": counts["art_jobs"],
            "scene_messages": counts["scene_messages"],
        }

    def claim_legacy_footprints(
        self,
        *,
        role_id: str,
        owner_key: str,
        world_id: str | None = None,
        photo_pins_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Atomically and idempotently bind legacy ``owner_key=''`` records to a verified private owner."""
        clean_rid = _clean_role(role_id)
        clean_owner = str(owner_key or "").strip()
        clean_wid = str(world_id or "").strip()
        if not clean_rid or not clean_owner:
            raise ValueError("需要已验证的私聊主人身份才能认领历史足迹。")
        live_owner = self.private_owner(clean_rid)
        if not live_owner or live_owner != clean_owner:
            raise ValueError("当前窗口身份核验未通过，已取消历史足迹认领。")

        claimed: dict[str, int] = {name: 0 for _, name in self._LEGACY_CLAIM_TABLES}
        with self.transaction() as conn:
            if clean_wid:
                world_rows = conn.execute(
                    "SELECT world_id, role_id FROM worlds WHERE world_id=? AND role_id=?",
                    (clean_wid, clean_rid),
                ).fetchall()
            else:
                world_rows = conn.execute(
                    "SELECT world_id, role_id FROM worlds WHERE role_id=?",
                    (clean_rid,),
                ).fetchall()
            world_ids = [str(r["world_id"]) for r in world_rows]
            if not world_ids:
                return {
                    "ok": True,
                    "role_id": clean_rid,
                    "claimed_total": 0,
                    "already_claimed": True,
                    "claimed": claimed,
                    "backfilled_media": 0,
                }
            ph = ",".join("?" for _ in world_ids)
            for table, key in self._LEGACY_CLAIM_TABLES:
                try:
                    cur = conn.execute(
                        f'UPDATE "{table}" '
                        f"SET owner_key = ?, role_id = CASE WHEN role_id = '' THEN ? ELSE role_id END "
                        f"WHERE owner_key = '' AND world_id IN ({ph}) AND (role_id = '' OR role_id = ?)",
                        (clean_owner, clean_rid, *world_ids, clean_rid),
                    )
                    claimed[key] = int(cur.rowcount or 0)
                except sqlite3.OperationalError:
                    claimed[key] = 0
            # Also repair any legacy private_media_files entries tied to those claimed photo pins
            try:
                conn.execute(
                    f"UPDATE private_media_files SET owner_key = ?, "
                    f"role_id = CASE WHEN role_id = '' THEN ? ELSE role_id END "
                    f"WHERE owner_key = '' AND world_id IN ({ph}) AND (role_id = '' OR role_id = ?)",
                    (clean_owner, clean_rid, *world_ids, clean_rid),
                )
            except sqlite3.OperationalError:
                pass
            if sum(claimed.values()) > 0:
                self._write_revision += 1

        backfilled_media = 0
        if claimed["photo_pins"] > 0:
            backfilled_media = self.backfill_legacy_photo_pin_media(photo_pins_dir=photo_pins_dir)
        total = sum(claimed.values())
        return {
            "ok": True,
            "role_id": clean_rid,
            "world_ids": world_ids,
            "claimed_total": total,
            "already_claimed": total == 0,
            "claimed": claimed,
            "backfilled_media": backfilled_media,
        }

    # -------------------------------------------------------------- Photo Pins
    def add_photo_pin(self, pin: PhotoPin) -> PhotoPin:
        owner = self._require_owner(pin.role_id)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO photo_pins (
                    owner_key,
                    pin_id, role_id, world_id, place_id, caption, taken_at,
                    thumb_ref, artifact_id, palette_json, visibility, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pin_id) DO UPDATE SET
                    caption=excluded.caption,
                    taken_at=excluded.taken_at,
                    thumb_ref=excluded.thumb_ref,
                    artifact_id=excluded.artifact_id,
                    palette_json=excluded.palette_json,
                    visibility=excluded.visibility
                WHERE photo_pins.owner_key=excluded.owner_key AND photo_pins.role_id=excluded.role_id
                  AND photo_pins.world_id=excluded.world_id AND photo_pins.place_id=excluded.place_id
                """,
                (
                    owner,
                    pin.pin_id,
                    pin.role_id,
                    pin.world_id,
                    pin.place_id,
                    pin.caption,
                    pin.taken_at,
                    pin.thumb_ref,
                    pin.artifact_id,
                    json.dumps(pin.palette, ensure_ascii=False),
                    pin.visibility,
                    json.dumps(clean_photo_metadata(pin.capture), ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该记录不属于当前窗口或地点。")
        return pin

    def list_photo_pins(
        self,
        world_id: str,
        *,
        place_id: str | None = None,
        include_private: bool = True,
        owned: bool = False,
        pin_id: str | None = None,
        source: tuple[str, str, str] | None = None,
        limit: int = 50,
        role_id: str | None = None,
    ) -> list[PhotoPin]:
        clauses, params = self._private_rows(role_id, include_private=include_private, allow_public=not owned)
        if pin_id:
            clauses.append("pin_id=?")
            params.append(pin_id)
        if source:
            art_key, sha256, artifact_id = source
            terms = []
            if art_key:
                terms.append("(artifact_id=? OR json_extract(capture_json,'$.art_key')=?)")
                params.extend(("scene_art:" + art_key, art_key))
            if sha256:
                terms.append("json_extract(capture_json,'$.sha256')=?")
                params.append(sha256.lower())
            if artifact_id:
                terms.append("artifact_id=?")
                params.append(artifact_id)
            if not terms:
                return []
            clauses.append("(" + " OR ".join(terms) + ")")
        clauses.append("world_id=?")
        params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        params.append(max(1, int(limit)))
        sql = f"SELECT * FROM photo_pins WHERE {' AND '.join(clauses)} ORDER BY taken_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            PhotoPin(
                capture=_loads(r["capture_json"], {}),
                pin_id=r["pin_id"],
                role_id=r["role_id"],
                world_id=r["world_id"],
                place_id=r["place_id"],
                caption=r["caption"],
                taken_at=r["taken_at"],
                thumb_ref=r["thumb_ref"],
                artifact_id=r["artifact_id"],
                palette=_loads(r["palette_json"], ["#2d3b55", "#d9a96a", "#f4efe6"]),
                visibility=r["visibility"],
            )
            for r in rows
        ]

    def delete_photo_pin(self, pin_id: str, *, role_id: str, world_id: str) -> bool:
        with self.transaction():
            owner = self.private_owner(role_id)
            self._conn.execute(
                """INSERT OR IGNORE INTO removed_photo_art(owner_key,role_id,world_id,art_key)
                SELECT owner_key,role_id,world_id,json_extract(capture_json,'$.art_key') FROM photo_pins
                WHERE pin_id=? AND owner_key=? AND role_id=? AND world_id=?
                AND COALESCE(json_extract(capture_json,'$.art_key'),'')<>''""",
                (pin_id, owner, role_id, world_id),
            )
            result = self._conn.execute(
                "DELETE FROM photo_pins WHERE pin_id=? AND owner_key=? AND role_id=? AND world_id=?",
                (pin_id, owner, role_id, world_id),
            )
            if result.rowcount:
                self._conn.execute("DELETE FROM private_media_files WHERE pin_id=?", (pin_id,))
        return bool(result.rowcount)

    def removed_photo_art(self, role_id: str, world_id: str, art_key: str) -> bool:
        with self._lock:
            return (
                self._conn.execute(
                    """SELECT 1 FROM removed_photo_art WHERE owner_key=? AND role_id=? AND world_id=? AND art_key=?""",
                    (self.private_owner(role_id), role_id, world_id, art_key),
                ).fetchone()
                is not None
            )

    # ------------------------------------------------------- Background Art Jobs
    def _mark_stale_art_jobs_interrupted_locked(self) -> None:
        now = utc_now_iso()
        self._conn.execute(
            """
            UPDATE art_jobs
            SET status='failed',
                error='服务重启导致后台绘制中断，请重新发起生成',
                message='服务重启导致后台绘制中断，请重新发起生成',
                updated_at=?,
                completed_at=?
            WHERE status IN ('queued', 'running')
            """,
            (now, now),
        )

    @staticmethod
    def _row_to_art_job(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "kind": row["kind"],
            "status": row["status"],
            "role_id": row["role_id"],
            "world_id": row["world_id"],
            "place_id": row["place_id"],
            "space_id": row["space_id"],
            "target": row["target"],
            "message": row["message"],
            "result": _loads(row["result_json"], {}) or {},
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def upsert_art_job(self, job: dict[str, Any], *, role_id: str | None = None) -> dict[str, Any]:
        now = utc_now_iso()
        created = str(job.get("created_at") or now)
        updated = str(job.get("updated_at") or now)
        completed = str(job.get("completed_at") or "")
        result_obj = job.get("result") if isinstance(job.get("result"), dict) else {}
        effective_role = _clean_role(role_id if role_id is not None else job.get("role_id"))
        rec = {
            "job_id": str(job["job_id"]),
            "kind": str(job.get("kind") or "scene_art"),
            "status": str(job.get("status") or "running"),
            "role_id": effective_role,
            "world_id": str(job.get("world_id") or ""),
            "place_id": str(job.get("place_id") or ""),
            "space_id": str(job.get("space_id") or ""),
            "target": str(job.get("target") or ""),
            "message": str(job.get("message") or ""),
            "result": result_obj,
            "error": str(job.get("error") or ""),
            "created_at": created,
            "updated_at": updated,
            "completed_at": completed,
        }
        owner = self._require_owner(rec["role_id"])
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO art_jobs (
                    owner_key,
                    job_id, kind, status, role_id, world_id, place_id, space_id, target,
                    message, result_json, error, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status=excluded.status,
                    message=excluded.message,
                    result_json=excluded.result_json,
                    error=excluded.error,
                    updated_at=excluded.updated_at,
                    completed_at=excluded.completed_at
                WHERE art_jobs.owner_key=excluded.owner_key AND art_jobs.role_id=excluded.role_id
                  AND art_jobs.world_id=excluded.world_id AND art_jobs.place_id=excluded.place_id
                """,
                (
                    owner,
                    rec["job_id"],
                    rec["kind"],
                    rec["status"],
                    rec["role_id"],
                    rec["world_id"],
                    rec["place_id"],
                    rec["space_id"],
                    rec["target"],
                    rec["message"],
                    json.dumps(rec["result"], ensure_ascii=False),
                    rec["error"],
                    rec["created_at"],
                    rec["updated_at"],
                    rec["completed_at"],
                ),
            )
            if not cur.rowcount:
                raise ValueError("当前窗口无权修改该任务。")
            # Prune oldest completed/failed jobs beyond 40 rows to keep SQLite crisp
            self._conn.execute(
                """
                DELETE FROM art_jobs
                WHERE owner_key=? AND role_id=? AND status IN ('completed', 'failed')
                  AND job_id NOT IN (
                      SELECT job_id FROM art_jobs WHERE owner_key=? AND role_id=?
                      ORDER BY updated_at DESC
                      LIMIT 40
                  )
                """,
                (owner, effective_role, owner, effective_role),
            )
        return rec

    def get_art_job(self, job_id: str, *, role_id: str | None = None) -> dict[str, Any] | None:
        clauses, params = self._private_rows(role_id)
        clauses.append("job_id=?")
        params.append(str(job_id or ""))
        with self._lock:
            row = self._conn.execute(f"SELECT * FROM art_jobs WHERE {' AND '.join(clauses)}", params).fetchone()
        return self._row_to_art_job(row) if row else None

    def list_art_jobs(
        self,
        *,
        limit: int = 12,
        world_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
        role_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses, params = self._private_rows(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM art_jobs {where} ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(50, int(limit))))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_art_job(r) for r in rows]

    # ------------------------------------------------------- Travel Journal Album
    @staticmethod
    def _row_to_travel_album(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        art_key = str(row["art_key"] or "") if "art_key" in keys else ""
        return {
            "capture": _loads(row["capture_json"], {}),
            "entry_id": row["entry_id"],
            "role_id": str(row["role_id"] or "") if "role_id" in keys else "",
            "world_id": row["world_id"],
            "place_id": row["place_id"],
            "place_name": row["place_name"],
            "city": row["city"],
            "room_name": row["room_name"],
            "image_url": row["image_url"],
            "cache_key": row["cache_key"],
            "art_key": art_key or str(row["cache_key"] or ""),
            "caption": row["caption"],
            "weather_label": row["weather_label"],
            "mood_label": row["mood_label"],
            "mood_summary": row["mood_summary"],
            "created_at": row["created_at"],
        }

    def add_travel_album_entry(
        self,
        entry: dict[str, Any],
        *,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a Travel Journal Album entry in SQLite.

        ``role_id=None`` keeps legacy behaviour (unscoped ``''`` row); a value scopes the new row.
        An existing entry's owner role is never rewritten on update.
        """
        rec = {
            "capture": clean_photo_metadata(entry["capture"]) if isinstance(entry.get("capture"), dict) else {},
            "entry_id": str(entry.get("entry_id") or "").strip(),
            "role_id": _clean_role(role_id if role_id is not None else entry.get("role_id")),
            "world_id": str(entry.get("world_id") or "").strip(),
            "place_id": str(entry.get("place_id") or "").strip(),
            "place_name": str(entry.get("place_name") or "").strip()[:120],
            "city": str(entry.get("city") or "").strip()[:80],
            "room_name": str(entry.get("room_name") or "").strip()[:80],
            "image_url": str(entry.get("image_url") or "").strip()[:512],
            "cache_key": str(entry.get("cache_key") or "").strip()[:120],
            "art_key": str(entry.get("art_key") or entry.get("cache_key") or "").strip()[:120],
            "caption": str(entry.get("caption") or "").strip()[:280],
            "weather_label": str(entry.get("weather_label") or "").strip()[:80],
            "mood_label": str(entry.get("mood_label") or "").strip()[:40],
            "mood_summary": str(entry.get("mood_summary") or "").strip()[:280],
            "created_at": str(entry.get("created_at") or utc_now_iso()),
        }
        if not rec["entry_id"]:
            rec["entry_id"] = new_id("alb")
        owner = self._require_owner(rec["role_id"])
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO travel_album (
                    owner_key,
                    entry_id, world_id, place_id, place_name, city, room_name,
                    image_url, cache_key, art_key, caption, weather_label, mood_label,
                    mood_summary, created_at, role_id, legacy_commute, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(entry_id) DO UPDATE SET
                    place_name=excluded.place_name,
                    city=excluded.city,
                    room_name=excluded.room_name,
                    image_url=excluded.image_url,
                    cache_key=excluded.cache_key,
                    art_key=excluded.art_key,
                    caption=excluded.caption,
                    weather_label=excluded.weather_label,
                    mood_label=excluded.mood_label,
                    mood_summary=excluded.mood_summary
                WHERE travel_album.owner_key=excluded.owner_key AND travel_album.role_id=excluded.role_id
                  AND travel_album.world_id=excluded.world_id AND travel_album.place_id=excluded.place_id
                """,
                (
                    owner,
                    rec["entry_id"],
                    rec["world_id"],
                    rec["place_id"],
                    rec["place_name"],
                    rec["city"],
                    rec["room_name"],
                    rec["image_url"],
                    rec["cache_key"],
                    rec["art_key"],
                    rec["caption"],
                    rec["weather_label"],
                    rec["mood_label"],
                    rec["mood_summary"],
                    rec["created_at"],
                    rec["role_id"],
                    int(entry.get("legacy_commute") is True),
                    json.dumps(rec["capture"], ensure_ascii=False),
                ),
            )
            if not cur.rowcount:
                raise ValueError("该相册记录不属于当前窗口或地点。")
        return rec

    def get_travel_album_entry(self, entry_id: str, *, role_id: str | None = None) -> dict[str, Any] | None:
        clauses, params = self._private_rows(role_id)
        clauses.append("entry_id=?")
        params.append(str(entry_id or "").strip())
        sql = f"SELECT * FROM travel_album WHERE {' AND '.join(clauses)}"
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return self._row_to_travel_album(row) if row else None

    def list_travel_album(
        self,
        *,
        world_id: str | None = None,
        place_id: str | None = None,
        limit: int = 60,
        offset: int = 0,
        role_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        entries, total, _ = self.album_page(
            world_id=world_id,
            place_id=place_id,
            limit=limit,
            offset=offset,
            role_id=role_id,
        )
        return entries, total

    def album_page(
        self,
        *,
        world_id: str | None = None,
        place_id: str | None = None,
        limit: int = 60,
        offset: int = 0,
        role_id: str | None = None,
        cursor: str = "",
        entry_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int, str]:
        """Seek within the authorized album using the previous page's final record."""
        lim = max(1, min(200, int(limit)))
        off = max(0, int(offset))
        if (cursor and off) or (entry_id is not None and (cursor or off)):
            raise ValueError("请只指定一种手账定位方式。")
        clauses, params = self._private_rows(role_id)
        if world_id:
            clauses.append("world_id=?")
            params.append(world_id)
        if place_id:
            clauses.append("place_id=?")
            params.append(place_id)
        if entry_id is not None:
            clauses.append("entry_id=?")
            params.append(entry_id.strip())
        where = " AND ".join(clauses)
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM travel_album WHERE {where}", params).fetchone()[0]
            if cursor:
                anchor = self._conn.execute(
                    f"SELECT created_at, rowid FROM travel_album WHERE {where} AND entry_id=?",
                    [*params, cursor],
                ).fetchone()
                if not anchor:
                    raise ValueError("手账列表已变化，请刷新后重试。")
                where += " AND (created_at, rowid)<(?,?)"
                params.extend(anchor)
            rows = self._conn.execute(
                f"SELECT * FROM travel_album WHERE {where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*params, lim + 1, off],
            ).fetchall()
        next_cursor = rows[lim - 1]["entry_id"] if len(rows) > lim else ""
        return [self._row_to_travel_album(r) for r in rows[:lim]], int(total), next_cursor

    def delete_travel_album_entry(self, entry_id: str, *, role_id: str | None = None) -> bool:
        """Delete a Travel Journal Album entry by ID; returns True if deleted.

        With ``role_id`` only that role's rows (or legacy ``''`` rows) can be deleted.
        """
        eid = str(entry_id or "").strip()
        if not eid:
            return False
        clauses, params = self._private_rows(role_id)
        clauses.append("entry_id=?")
        params.append(eid)
        sql = f"DELETE FROM travel_album WHERE {' AND '.join(clauses)}"
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.rowcount > 0

    # ---------------------------------------- Scene Auto-Generate Art Ledger
    @staticmethod
    def _day_key_from_ts(ts: float) -> str:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")

    def photo_budget_status(
        self,
        kind: str,
        role_id: str,
        *,
        cooldown_minutes: int,
        daily_limit: int,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Combine immutable legacy totals with individually identifiable dispatches."""
        rid = str(role_id or "companion").strip() or "companion"
        now = float(now_ts if now_ts is not None else time.time())
        day = self._day_key_from_ts(now)
        owner = self.private_owner(rid)
        with self._lock:
            if kind == "scene":
                row = self._conn.execute("SELECT * FROM scene_auto_art_state WHERE role_id=?", (rid,)).fetchone()
                legacy = dict(row) if row else {}
            else:
                old = self.get_setting("autonomous_photo_ledger_v1", {})
                legacy = old.get(rid) if isinstance(old, dict) else None
                legacy = legacy if isinstance(legacy, dict) else {}
            rows = self._conn.execute(
                """SELECT triggered_at,day_key,signature FROM photo_reservations
                WHERE kind=? AND owner_key=? AND role_id=? AND triggered_at>=?
                ORDER BY triggered_at DESC""",
                (kind, owner, rid, now - 172800),
            ).fetchall()
        used = int(legacy.get("daily_count") or 0) if legacy.get("day_key") == day else 0
        used += sum(row["day_key"] == day for row in rows)
        last = float(rows[0]["triggered_at"] if rows else legacy.get("last_triggered_ts") or 0)
        seconds = cooldown_minutes * 60
        return {
            "role_id": rid,
            "day_key": day,
            "daily_count": used,
            "daily_limit": daily_limit,
            "remaining_today": max(0, daily_limit - used),
            "last_triggered_ts": last,
            "cooldown_seconds": seconds,
            "cooldown_remaining_seconds": max(0, int(round(seconds - (now - last)))) if last else 0,
            "last_signature": str(rows[0]["signature"] if rows else legacy.get("last_signature") or ""),
        }

    def reserve_photo(
        self,
        kind: str,
        role_id: str,
        *,
        cooldown_minutes: int,
        daily_limit: int,
        now_ts: float | None = None,
        signature: str = "",
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any] | None]:
        now = float(now_ts if now_ts is not None else time.time())
        with self.transaction() as conn:
            state = self.photo_budget_status(
                kind, role_id, cooldown_minutes=cooldown_minutes, daily_limit=daily_limit, now_ts=now
            )
            rid = state["role_id"]
            owner = self.private_owner(rid)
            if not owner:
                return False, "authorization_changed", state, None
            if not state["remaining_today"]:
                return False, "daily_limit_reached", state, None
            if state["last_triggered_ts"] and now - state["last_triggered_ts"] < state["cooldown_seconds"]:
                return False, "cooldown_active", state, None
            token = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO photo_reservations(
                  reservation_id,kind,owner_key,role_id,day_key,triggered_at,signature
                ) VALUES(?,?,?,?,?,?,?)""",
                (token, kind, owner, rid, state["day_key"], now, signature[:240]),
            )
            conn.execute(
                "DELETE FROM photo_reservations WHERE kind=? AND owner_key=? AND role_id=? AND triggered_at<?",
                (kind, owner, rid, now - 172800),
            )
            state.update(
                daily_count=state["daily_count"] + 1,
                remaining_today=state["remaining_today"] - 1,
                last_triggered_ts=now,
                cooldown_remaining_seconds=state["cooldown_seconds"],
                last_signature=signature[:240],
            )
            return True, "reserved", state, {"reservation_id": token}

    def settle_photo(
        self,
        kind: str,
        role_id: str,
        reservation: dict[str, Any] | None,
        *,
        submitted: bool,
    ) -> None:
        token = (reservation or {}).get("reservation_id")
        if not token:
            return
        sql = "UPDATE photo_reservations SET confirmed=1" if submitted else "DELETE FROM photo_reservations"
        with self._lock:
            self._conn.execute(
                sql + " WHERE reservation_id=? AND kind=? AND role_id=? AND confirmed=0",
                (token, kind, str(role_id or "companion").strip() or "companion"),
            )

    _SCENE_AUTO_REASON_ZH: dict[str, str] = {
        "disabled": "自动绘景开关未开启",
        "group_scope_disallowed": "群聊视角不触发自动绘景",
        "sleeping": "伙伴正在休息中，暂不打扰",
        "target_changed": "目标地点已变化",
        "in_flight": "已有绘景任务正在后台进行中",
        "already_cached": "当前场景、时段与天气已有缓存画作，无需重复消耗额度",
        "image_backend_unavailable": "尚未配置可用的生图服务",
        "visual_shift_not_worthy": "智能省流判定本次变化细微，已跳过节省生图额度",
        "cooldown_active": "距离上次绘景间隔未满，冷却保护中",
        "daily_limit_reached": "已达到今日自动绘景次数上限",
        "authorization_changed": "窗口身份状态变化，已跳过",
        "scene_opened": "打开此刻场景自动绘景",
        "weather_shift": "天气显著转折自动绘景",
        "mood_shift": "心境变化自动绘景",
        "story_arc_transition": "连载微剧情新章节自动绘景",
        "arrival_auto_photo": "抵达新地点自动留影",
    }

    def _scene_auto_diag_key(self, role_id: str) -> str:
        rid = str(role_id or "companion").strip() or "companion"
        owner = self.private_owner(rid) or "standalone"
        return f"scene_auto_art_diag_v1:{owner}:{rid}"

    def record_scene_auto_art_outcome(
        self,
        role_id: str,
        *,
        triggered: bool,
        reason: str,
        trigger_source: str = "",
        decision_gate: str = "",
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Persist lightweight last-run / skip diagnostic metadata for clear UI status."""
        now_iso = (
            datetime.fromtimestamp(float(now_ts), tz=timezone.utc).isoformat(timespec="seconds")
            if now_ts is not None
            else utc_now_iso()
        )
        key = self._scene_auto_diag_key(role_id)
        prev = self.get_setting(key, {})
        rec = dict(prev) if isinstance(prev, dict) else {}
        clean_reason = str(reason or "").strip()[:64]
        rec["last_checked_at"] = now_iso
        rec["last_outcome"] = "triggered" if triggered else "skipped"
        if triggered:
            rec["last_triggered_at"] = now_iso
            rec["last_trigger_reason"] = clean_reason or str(trigger_source or "scene_opened")
            rec["last_skip_reason"] = ""
            rec["last_skip_reason_zh"] = ""
        else:
            rec["last_skip_at"] = now_iso
            rec["last_skip_reason"] = clean_reason
            rec["last_skip_reason_zh"] = self._SCENE_AUTO_REASON_ZH.get(clean_reason, clean_reason or "已跳过")
        if decision_gate:
            rec["last_decision_gate"] = str(decision_gate).strip()[:40]
        try:
            self.save_setting(key, rec)
        except Exception:
            pass
        return rec

    def get_scene_auto_art_status(
        self,
        role_id: str,
        *,
        cooldown_minutes: int = 30,
        daily_limit: int = 8,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        base = self.photo_budget_status(
            "scene",
            role_id,
            cooldown_minutes=max(5, min(720, int(cooldown_minutes))),
            daily_limit=max(1, min(50, int(daily_limit))),
            now_ts=now_ts,
        )
        diag = self.get_setting(self._scene_auto_diag_key(role_id), {})
        diag_map = dict(diag) if isinstance(diag, dict) else {}
        last_ts = float(base.get("last_triggered_ts") or 0.0)
        last_iso = str(diag_map.get("last_triggered_at") or "")
        if not last_iso and last_ts > 0:
            last_iso = datetime.fromtimestamp(last_ts, tz=timezone.utc).isoformat(timespec="seconds")
        skip_reason = str(diag_map.get("last_skip_reason") or "")
        skip_zh = str(diag_map.get("last_skip_reason_zh") or "")
        if not skip_zh and skip_reason:
            skip_zh = self._SCENE_AUTO_REASON_ZH.get(skip_reason, skip_reason)
        base.update(
            {
                "last_triggered_at": last_iso,
                "last_checked_at": str(diag_map.get("last_checked_at") or ""),
                "last_outcome": str(diag_map.get("last_outcome") or ("triggered" if last_iso else "idle")),
                "last_trigger_reason": str(diag_map.get("last_trigger_reason") or ""),
                "last_skip_at": str(diag_map.get("last_skip_at") or ""),
                "last_skip_reason": skip_reason,
                "last_skip_reason_zh": skip_zh,
                "last_decision_gate": str(diag_map.get("last_decision_gate") or ""),
            }
        )
        return base

    def try_reserve_scene_auto_art(
        self,
        role_id: str,
        *,
        signature: str,
        cooldown_minutes: int = 30,
        daily_limit: int = 8,
        now_ts: float | None = None,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any] | None]:
        return self.reserve_photo(
            "scene",
            role_id,
            signature=signature,
            cooldown_minutes=max(5, min(720, int(cooldown_minutes))),
            daily_limit=max(1, min(50, int(daily_limit))),
            now_ts=now_ts,
        )

    def rollback_scene_auto_art_reservation(self, role_id: str, prev_snapshot: dict[str, Any] | None) -> None:
        self.settle_photo("scene", role_id, prev_snapshot, submitted=False)

    # ---------------------------------------------- Aliased Role Footprint Reconcile
    _ALIAS_FOOTPRINT_WORLD_TABLES: tuple[str, ...] = (
        "itinerary_legs",
        "journey_logs",
        "photo_pins",
        "place_memories",
        "travel_album",
        "scene_messages",
        "wishlist_pins",
        "art_jobs",
        "private_media_files",
        "proactive_candidates",
    )

    def reconcile_aliased_role_footprints(
        self,
        alias_role_id: str,
        canonical_role_id: str,
    ) -> dict[str, Any]:
        """Idempotently migrate early orphaned ``alias_role_id`` footprints to ``canonical_role_id``.

        Safety guard: ONLY migrates rows whose ``world_id`` belongs to ``canonical_role_id`` AND
        ONLY when ``alias_role_id`` does NOT own any world of its own (so distinct multi-role
        worlds are never merged).
        """
        alias = str(alias_role_id or "").strip()
        canon = str(canonical_role_id or "").strip()
        if not alias or not canon or alias == canon:
            return {"ok": True, "migrated": {}, "total": 0}

        migrated: dict[str, int] = {}
        with self._lock:
            own_worlds = self._conn.execute(
                "SELECT 1 FROM worlds WHERE role_id=? LIMIT 1",
                (alias,),
            ).fetchone()
            if own_worlds is not None:
                return {"ok": True, "migrated": {}, "total": 0, "skipped": "alias_owns_world"}

            canon_world_rows = self._conn.execute(
                "SELECT world_id FROM worlds WHERE role_id=?",
                (canon,),
            ).fetchall()
            canon_world_ids = [str(r["world_id"]) for r in canon_world_rows if r["world_id"]]
            if not canon_world_ids:
                return {"ok": True, "migrated": {}, "total": 0}

            placeholders = ",".join("?" for _ in canon_world_ids)
            with self.transaction():
                for table in self._ALIAS_FOOTPRINT_WORLD_TABLES:
                    try:
                        cols = {
                            str(c["name"])
                            for c in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
                        }
                    except Exception:
                        continue
                    if "role_id" not in cols or "world_id" not in cols:
                        continue
                    cur = self._conn.execute(
                        f"UPDATE {table} SET role_id=? WHERE role_id=? AND world_id IN ({placeholders})",
                        [canon, alias, *canon_world_ids],
                    )
                    if cur.rowcount and cur.rowcount > 0:
                        migrated[table] = int(cur.rowcount)

        total = sum(migrated.values())
        if total > 0:
            diagnostics.logger.info(
                "Reconciled %d orphaned aliased footprints (%s -> %s)",
                total,
                alias,
                canon,
            )
        return {"ok": True, "migrated": migrated, "total": total}
