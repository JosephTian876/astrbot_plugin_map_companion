"""Sub-millisecond Read-Only Offline Bilingual Geocoder Pack Reader.

Pure ``core/`` module (ZERO AstrBot / aiohttp imports).

Reads the extracted ``pack_offline_geocoder_routing_v1/geocoder/geocoder.sqlite3``
database (GeoNames cities1000 + countryInfo + FTS5 + R-Tree + routing_hubs) when
installed by :class:`core.expansion_hub.ExpansionPackHub`.
"""

from __future__ import annotations

import math
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from . import diagnostics
from .weather_service import is_valid_timezone

GEOCODER_PACK_ID = "pack_offline_geocoder_routing_v1"
GEOCODER_REL_PATH = Path("geocoder") / "geocoder.sqlite3"
_QUERY_SPLIT_RE = re.compile(r"[\s'\"`\-/\\.,，。、·()（）\[\]【】]+")
_CITY_FEATURE_PREFIXES = ("PPL", "ADM")


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, a))))


class OfflineGeocoderPack:
    """Thread-safe, read-only SQLite FTS5 + R-Tree reader for the offline geocoder pack."""

    def __init__(self, packs_root: str | Path | None = None) -> None:
        self._packs_root: Path | None = Path(packs_root).resolve() if packs_root else None
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._conn_key: tuple[str, int, int, int] | None = None

    def set_packs_root(self, packs_root: str | Path | None) -> None:
        with self._lock:
            self._close_locked()
            self._packs_root = Path(packs_root).resolve() if packs_root else None

    def db_path(self) -> Path | None:
        if self._packs_root is None:
            return None
        candidate = self._packs_root / GEOCODER_PACK_ID / GEOCODER_REL_PATH
        return candidate if candidate.is_file() else None

    def is_available(self) -> bool:
        with self._lock:
            return self._get_conn_locked() is not None

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._conn_key = None

    def _get_conn_locked(self) -> sqlite3.Connection | None:
        path = self.db_path()
        if path is None:
            self._close_locked()
            return None
        try:
            st = path.stat()
            key = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            self._close_locked()
            return None
        if self._conn is not None and self._conn_key == key:
            return self._conn
        self._close_locked()
        try:
            uri = f"{path.as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=2.0)
            self._conn = conn
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            # Probe the actual fallback query shape once per database revision.
            first = conn.execute("""
                SELECT p.geonameid, p.name, p.zh_name, p.ja_name, p.asciiname,
                       p.lat, p.lon, p.feature_code, p.country_code, p.population,
                       p.timezone, c.country
                FROM places p LEFT JOIN countries c ON c.iso = p.country_code
                WHERE p.lat BETWEEN -90 AND 90 AND p.lon BETWEEN -180 AND 180
                LIMIT 1
            """).fetchone()
            if not first:
                self._close_locked()
                return None
            self._conn_key = key
            return conn
        except Exception as exc:
            diagnostics.logger.debug("OfflineGeocoderPack failed to open %s: %s", path, type(exc).__name__)
            self._close_locked()
            return None

    @staticmethod
    def _build_fts_query(raw_query: str) -> str:
        terms = [t for t in _QUERY_SPLIT_RE.split(raw_query.strip()) if t]
        if not terms:
            return ""
        safe_terms = [t.replace('"', "") for t in terms if t.replace('"', "")]
        if not safe_terms:
            return ""
        return " AND ".join(f'"{t}"' for t in safe_terms[:6])

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
        zh_name = str(row["zh_name"] or "").strip()
        en_name = str(row["name"] or "").strip()
        ja_name = str(row["ja_name"] or "").strip() if "ja_name" in row.keys() else ""
        display_name = zh_name or en_name or ja_name
        country_name = str(row["country_name"] or "").strip() if "country_name" in row.keys() else ""
        cc = str(row["country_code"] or "").strip().upper()
        region = country_name or cc
        fcode = str(row["feature_code"] or "").strip().upper()
        kind = "city" if fcode.startswith(_CITY_FEATURE_PREFIXES) else "landmark"
        tz = str(row["timezone"] or "").strip()
        if tz and not is_valid_timezone(tz):
            tz = ""
        return {
            "source": "offline_geocoder_pack",
            "geonameid": int(row["geonameid"]),
            "name": display_name,
            "en_name": en_name,
            "ja_name": ja_name,
            "asciiname": str(row["asciiname"] or "") if "asciiname" in row.keys() else "",
            "zh_name": zh_name,
            "city": display_name,
            "region": region,
            "country_code": cc,
            "kind": kind,
            "lat": round(float(row["lat"]), 6),
            "lng": round(float(row["lon"]), 6),
            "timezone": tz,
            "timezone_known": bool(tz),
            "timezone_source": "geocoder" if tz else "unknown",
            "population": int(row["population"] or 0),
            "indoor_or_outdoor": "outdoor",
        }

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        city_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Run sub-millisecond bilingual FTS5 search (with LIKE fallback) on installed geocoder pack."""
        clean = str(query or "").strip()
        if not clean:
            return []
        if city_only and len(clean) > 2:
            clean = clean.removesuffix("市")
        cap = max(1, min(30, int(limit or 10)))
        fts_q = self._build_fts_query(clean)

        with self._lock:
            conn = self._get_conn_locked()
            if conn is None:
                return []
            rows: list[sqlite3.Row] = []
            if fts_q:
                try:
                    rows = list(
                        conn.execute(
                            """
                            SELECT p.geonameid, p.name, p.zh_name, p.ja_name, p.asciiname, p.lat, p.lon,
                                   p.feature_code, p.country_code, p.population, p.timezone,
                                   COALESCE(c.country, '') AS country_name
                            FROM places_fts f
                            JOIN places p ON p.geonameid = f.rowid
                            LEFT JOIN countries c ON c.iso = p.country_code
                            WHERE places_fts MATCH ?
                              AND (? = 0 OR p.feature_code LIKE 'PPL%' OR p.feature_code LIKE 'ADM%')
                            ORDER BY p.population DESC
                            LIMIT ?
                            """,
                            (fts_q, int(city_only), cap * 2),
                        ).fetchall()
                    )
                except sqlite3.Error as exc:
                    diagnostics.logger.debug("OfflineGeocoderPack FTS5 query skipped: %s", type(exc).__name__)
                    rows = []

            if not rows:
                like_pat = f"{clean}%"
                try:
                    rows = list(
                        conn.execute(
                            """
                            SELECT p.geonameid, p.name, p.zh_name, p.ja_name, p.asciiname, p.lat, p.lon,
                                   p.feature_code, p.country_code, p.population, p.timezone,
                                   COALESCE(c.country, '') AS country_name
                            FROM places p
                            LEFT JOIN countries c ON c.iso = p.country_code
                            WHERE (p.zh_name LIKE ? OR p.asciiname LIKE ? OR p.name LIKE ? OR p.ja_name LIKE ?)
                              AND (? = 0 OR p.feature_code LIKE 'PPL%' OR p.feature_code LIKE 'ADM%')
                            ORDER BY p.population DESC
                            LIMIT ?
                            """,
                            (like_pat, like_pat, like_pat, like_pat, int(city_only), cap * 2),
                        ).fetchall()
                    )
                except sqlite3.Error:
                    rows = []

        results: list[dict[str, Any]] = []
        for r in rows:
            item = self._row_to_item(r)
            if city_only and item["kind"] != "city":
                continue
            item["matched_alias"] = next(
                (item[field] for field in ("zh_name", "en_name", "ja_name", "asciiname")
                 if clean.casefold() in item[field].casefold()), ""
            )
            results.append(item)
            if len(results) >= cap:
                break
        return results

    def reverse_geocode(
        self,
        lat: float,
        lng: float,
        *,
        radius_deg: float = 0.5,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Find nearest populated places via SQLite R-Tree spatial index (<1ms)."""
        if not (-90.0 <= float(lat) <= 90.0 and -180.0 <= float(lng) <= 180.0):
            return []
        d = max(0.05, min(5.0, float(radius_deg)))
        cap = max(1, min(20, int(limit or 5)))
        with self._lock:
            conn = self._get_conn_locked()
            if conn is None:
                return []
            try:
                rows = conn.execute(
                    """
                    SELECT p.geonameid, p.name, p.zh_name, p.ja_name, p.asciiname, p.lat, p.lon,
                           p.feature_code, p.country_code, p.population, p.timezone,
                           COALESCE(c.country, '') AS country_name
                    FROM places_rtree r
                    JOIN places p ON p.geonameid = r.id
                    LEFT JOIN countries c ON c.iso = p.country_code
                    WHERE r.min_lat >= ? AND r.max_lat <= ?
                      AND r.min_lon >= ? AND r.max_lon <= ?
                    ORDER BY p.population DESC
                    LIMIT ?
                    """,
                    (lat - d, lat + d, lng - d, lng + d, cap * 4),
                ).fetchall()
            except sqlite3.Error:
                return []

        items: list[dict[str, Any]] = []
        for r in rows:
            item = self._row_to_item(r)
            item["distance_km"] = round(_haversine_km(lat, lng, item["lat"], item["lng"]), 2)
            items.append(item)
        items.sort(key=lambda x: (x["distance_km"], -x["population"]))
        return items[:cap]
