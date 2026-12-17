"""Domain repository mixin for runtime settings, UI preferences, quota ledger, tile cache, and route cache."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from ..world_models import utc_now_iso
from .common import _clean_role, _loads


class SettingsStorageMixin:
    """Runtime settings, role-scoped UI prefs, atomic quota ledger, and disposable tile/route caches."""

    # ------------------------------------------------------------ Quota Ledger
    def get_quota_record(
        self,
        provider: str,
        month_key: str,
        *,
        default_hard_cap: int = 800,
    ) -> dict[str, Any]:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM quota_ledger WHERE provider=? AND month_key=?",
                (provider, month_key),
            ).fetchone()
            if r is None:
                return {
                    "provider": provider,
                    "month_key": month_key,
                    "used_count": 0,
                    "hard_cap": int(default_hard_cap),
                    "remaining": int(default_hard_cap),
                    "session_token": "",
                    "session_expires_at": "",
                    "updated_at": "",
                }
            cap = int(default_hard_cap)
            used = int(r["used_count"])
            return {
                "provider": r["provider"],
                "month_key": r["month_key"],
                "used_count": used,
                "hard_cap": cap,
                "remaining": max(0, cap - used),
                "session_token": r["session_token"],
                "session_expires_at": r["session_expires_at"],
                "updated_at": r["updated_at"],
            }

    def increment_quota_atomic(
        self,
        *,
        provider: str,
        month_key: str,
        hard_cap: int,
        session_token: str,
        session_expires_at: str,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically check ``used_count < hard_cap`` and increment by 1.

        Returns ``(allowed, quota_record)``. Guarantees strict hard-fuse enforcement
        under concurrent HTTP/WS requests.
        """
        cap = max(0, int(hard_cap))
        now = utc_now_iso()
        with self.transaction() as conn:
            r = conn.execute(
                "SELECT used_count, session_token, session_expires_at FROM quota_ledger WHERE provider=? AND month_key=?",
                (provider, month_key),
            ).fetchone()
            used = int(r["used_count"]) if r else 0
            if used >= cap:
                return False, {
                    "provider": provider,
                    "month_key": month_key,
                    "used_count": used,
                    "hard_cap": cap,
                    "remaining": 0,
                    "session_token": "",
                    "session_expires_at": "",
                    "updated_at": now,
                }
            new_used = used + 1
            conn.execute(
                """
                INSERT INTO quota_ledger (
                    provider, month_key, used_count, hard_cap,
                    session_token, session_expires_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, month_key) DO UPDATE SET
                    used_count=excluded.used_count,
                    hard_cap=excluded.hard_cap,
                    session_token=excluded.session_token,
                    session_expires_at=excluded.session_expires_at,
                    updated_at=excluded.updated_at
                """,
                (provider, month_key, new_used, cap, session_token, session_expires_at, now),
            )
            return True, {
                "provider": provider,
                "month_key": month_key,
                "used_count": new_used,
                "hard_cap": cap,
                "remaining": max(0, cap - new_used),
                "session_token": session_token,
                "session_expires_at": session_expires_at,
                "updated_at": now,
            }

    # -------------------------------------------------------- Tile Cache (LRU)
    def _init_tile_cache_bytes_locked(self) -> int:
        row = self._cache_conn.execute("SELECT COALESCE(SUM(size_bytes), 0) AS total FROM tile_cache").fetchone()
        self._tile_cache_bytes = int(row["total"]) if row else 0
        return self._tile_cache_bytes

    def get_cached_tile(self, cache_key: str) -> tuple[bytes, str] | None:
        now = time.time()
        with self._cache_lock:
            r = self._cache_conn.execute(
                "SELECT payload, content_type FROM tile_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            if not r:
                return None
            self._cache_conn.execute(
                "UPDATE tile_cache SET last_accessed=? WHERE cache_key=?",
                (now, cache_key),
            )
            return bytes(r["payload"]), str(r["content_type"])

    def put_cached_tile(
        self,
        *,
        cache_key: str,
        source_key: str,
        z: int,
        x: int,
        y: int,
        content_type: str,
        payload: bytes,
    ) -> None:
        now = time.time()
        size = len(payload)
        with self._cache_lock:
            if self._tile_cache_bytes is None:
                self._init_tile_cache_bytes_locked()
            prev_row = self._cache_conn.execute(
                "SELECT size_bytes FROM tile_cache WHERE cache_key=?",
                (cache_key,),
            ).fetchone()
            prev_size = int(prev_row["size_bytes"]) if prev_row else 0
            self._cache_conn.execute(
                """
                INSERT INTO tile_cache (
                    cache_key, source_key, z, x, y, content_type,
                    payload, size_bytes, last_accessed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    content_type=excluded.content_type,
                    payload=excluded.payload,
                    size_bytes=excluded.size_bytes,
                    last_accessed=excluded.last_accessed
                """,
                (cache_key, source_key, int(z), int(x), int(y), content_type, sqlite3.Binary(payload), size, now, now),
            )
            self._tile_cache_bytes = max(0, int(self._tile_cache_bytes or 0) - prev_size + size)
            if self._tile_cache_bytes > self.tile_cache_max_mb * 1024 * 1024:
                self._evict_tile_cache_lru()

    def _evict_tile_cache_lru(self) -> int:
        max_bytes = self.tile_cache_max_mb * 1024 * 1024
        if self._tile_cache_bytes is None:
            self._init_tile_cache_bytes_locked()
        total = int(self._tile_cache_bytes or 0)
        if total <= max_bytes:
            return 0
        target = int(max_bytes * 0.85)
        evicted = 0
        rows = self._cache_conn.execute(
            "SELECT cache_key, size_bytes FROM tile_cache ORDER BY last_accessed ASC"
        ).fetchall()
        keys_to_delete: list[str] = []
        for r in rows:
            if total <= target:
                break
            keys_to_delete.append(r["cache_key"])
            total -= int(r["size_bytes"])
            evicted += 1
        if keys_to_delete:
            chunk_size = 500
            for start in range(0, len(keys_to_delete), chunk_size):
                chunk = keys_to_delete[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                self._cache_conn.execute(
                    f"DELETE FROM tile_cache WHERE cache_key IN ({placeholders})", chunk
                )
        self._tile_cache_bytes = max(0, total)
        return evicted

    # -------------------------------------------------------- Route Cache (30d TTL)
    def get_cached_route(
        self,
        cache_key: str,
        *,
        now_ts: float | None = None,
    ) -> dict[str, Any] | None:
        key = str(cache_key or "").strip()
        if not key:
            return None
        now = float(now_ts if now_ts is not None else time.time())
        with self._cache_lock:
            row = self._cache_conn.execute(
                "SELECT * FROM route_cache WHERE cache_key=?",
                (key,),
            ).fetchone()
            if not row:
                return None
            if float(row["expires_at"]) <= now:
                self._cache_conn.execute("DELETE FROM route_cache WHERE cache_key=?", (key,))
                return None
            wps = _loads(row["waypoints_json"], [])
            if not isinstance(wps, list) or len(wps) < 2:
                return None
            return {
                "cache_key": row["cache_key"],
                "mode": str(row["mode"] or "walk"),
                "waypoints": wps,
                "distance_km": float(row["distance_km"] or 0.0),
                "duration_min": float(row["duration_min"] or 0.0),
                "source": str(row["source"] or "route_cache"),
                "created_at": float(row["created_at"] or 0.0),
                "expires_at": float(row["expires_at"] or 0.0),
            }

    def repair_cached_duration(self, key: str, previous: float, corrected: float) -> bool:
        """Repair only the matching legacy route. Preserve its original expiry."""
        with self._cache_lock:
            result = self._cache_conn.execute(
                "UPDATE route_cache SET duration_min=? WHERE cache_key=? AND source='brouter' "
                "AND duration_min=? AND expires_at>?",
                (corrected, key, previous, time.time()),
            )
            return bool(result.rowcount)

    def put_cached_route(
        self,
        *,
        cache_key: str,
        mode: str,
        waypoints: list[list[float]],
        distance_km: float,
        duration_min: float,
        source: str,
        ttl_seconds: float = 30.0 * 86400.0,
        now_ts: float | None = None,
    ) -> None:
        key = str(cache_key or "").strip()
        if not key or not waypoints or len(waypoints) < 2:
            return
        now = float(now_ts if now_ts is not None else time.time())
        exp = now + max(60.0, float(ttl_seconds))
        with self._cache_lock:
            self._cache_conn.execute(
                """
                INSERT INTO route_cache (
                    cache_key, mode, waypoints_json, distance_km, duration_min,
                    source, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    mode=excluded.mode,
                    waypoints_json=excluded.waypoints_json,
                    distance_km=excluded.distance_km,
                    duration_min=excluded.duration_min,
                    source=excluded.source,
                    created_at=excluded.created_at,
                    expires_at=excluded.expires_at
                """,
                (
                    key,
                    str(mode or "walk")[:24],
                    json.dumps(waypoints, ensure_ascii=False),
                    round(float(distance_km or 0.0), 3),
                    round(float(duration_min or 0.0), 2),
                    str(source or "online")[:48],
                    now,
                    exp,
                ),
            )

    def prune_expired_routes(self, *, now_ts: float | None = None) -> int:
        now = float(now_ts if now_ts is not None else time.time())
        with self._cache_lock:
            cur = self._cache_conn.execute("DELETE FROM route_cache WHERE expires_at <= ?", (now,))
            return int(cur.rowcount or 0)

    def list_cached_routes(
        self,
        *,
        limit: int = 256,
        now_ts: float | None = None,
    ) -> list[dict[str, Any]]:
        """List non-expired cached SQLite routes for bundling into regional offline packs."""
        now = float(now_ts if now_ts is not None else time.time())
        cap = max(1, min(1000, int(limit)))
        with self._cache_lock:
            rows = self._cache_conn.execute(
                "SELECT * FROM route_cache WHERE expires_at > ? ORDER BY created_at DESC LIMIT ?",
                (now, cap),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            wps = _loads(row["waypoints_json"], [])
            if not isinstance(wps, list) or len(wps) < 2:
                continue
            out.append(
                {
                    "cache_key": str(row["cache_key"]),
                    "mode": str(row["mode"] or "walk"),
                    "waypoints": wps,
                    "distance_km": float(row["distance_km"] or 0.0),
                    "duration_min": float(row["duration_min"] or 0.0),
                    "source": str(row["source"] or "route_cache"),
                    "created_at": float(row["created_at"] or 0.0),
                    "expires_at": float(row["expires_at"] or 0.0),
                }
            )
        return out

    def get_tile_cache_stats(self) -> dict[str, Any]:
        with self._cache_lock:
            r = self._cache_conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total FROM tile_cache"
            ).fetchone()
        total_bytes = int(r["total"]) if r else 0
        return {
            "tile_count": int(r["cnt"]) if r else 0,
            "size_mb": round(total_bytes / (1024 * 1024), 3),
            "max_mb": self.tile_cache_max_mb,
        }

    # -------------------------------------------------------- Runtime Settings
    def save_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runtime_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
            )

    def load_all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM runtime_settings").fetchall()
        return {r["key"]: _loads(r["value_json"], None) for r in rows}

    def list_settings_by_prefix(self, prefix: str) -> dict[str, Any]:
        """Return ``{key: value}`` for every runtime setting whose key starts with ``prefix``."""
        clean = str(prefix or "")
        if not clean:
            return {}
        pattern = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value_json FROM runtime_settings WHERE key LIKE ? ESCAPE '\\'",
                (pattern,),
            ).fetchall()
        return {r["key"]: _loads(r["value_json"], None) for r in rows if str(r["key"]).startswith(clean)}

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM runtime_settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        return _loads(row["value_json"], default)

    def delete_setting(self, key: str) -> bool:
        clean_key = str(key or "").strip()
        if not clean_key:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM runtime_settings WHERE key=?", (clean_key,))
        return cur.rowcount > 0

    # ------------------------------------------------------- UI Preferences
    # ``role_id=None`` -> exact legacy behaviour (global ``''`` scope). A role value writes
    # role-scoped rows and reads the exact role first, falling back to legacy ``''`` rows.
    def save_ui_pref(self, key: str, value: Any, *, role_id: str | None = None) -> None:
        clean_key = str(key or "").strip()
        if not clean_key:
            return
        role = _clean_role(role_id)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ui_prefs (role_id, pref_key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(role_id, pref_key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (role, clean_key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
            )

    def load_all_ui_prefs(self, *, role_id: str | None = None) -> dict[str, Any]:
        role = _clean_role(role_id)
        with self._lock:
            if not role:
                rows = self._conn.execute(
                    "SELECT pref_key, value_json FROM ui_prefs WHERE role_id=''"
                ).fetchall()
            else:
                # Legacy '' rows first, then the exact role overlays them.
                rows = self._conn.execute(
                    """
                    SELECT pref_key, value_json FROM ui_prefs
                    WHERE role_id IN ('', ?)
                    ORDER BY CASE WHEN role_id='' THEN 0 ELSE 1 END
                    """,
                    (role,),
                ).fetchall()
        out: dict[str, Any] = {}
        for r in rows:
            out[r["pref_key"]] = _loads(r["value_json"], None)
        return out

    def get_ui_pref(self, key: str, default: Any = None, *, role_id: str | None = None) -> Any:
        clean_key = str(key or "").strip()
        if not clean_key:
            return default
        role = _clean_role(role_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT value_json FROM ui_prefs
                WHERE pref_key=? AND role_id IN ('', ?)
                ORDER BY CASE WHEN role_id=? THEN 0 ELSE 1 END
                LIMIT 1
                """,
                (clean_key, role, role),
            ).fetchone()
        if not row:
            return default
        return _loads(row["value_json"], default)
