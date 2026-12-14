"""Autonomous Photo Pinning, Factual Captions, Coordinate Binding & Proactive Moment Guards.

Pure ``core/`` module (ZERO AstrBot/host imports, ZERO keyword/regex word-lists!).

Strictly implements:
1. Factual photo-pin captioning for BOTH stationary shots (``{place_name}{ · room_name} · {HH:MM} · {weather}``)
   and en-route commuting shots (``前往{to_place_name}的{mode_label}途中 · {HH:MM} · {weather}``) —
   NEVER mislabeling an en-route shot with the origin place!
2. Real coordinate resolution (including interpolated en-route ``(lat, lng)`` during commutes)
   and clean ``art_key``/``sha256`` deduplication metadata stored with each photograph.
3. Objective state guards for:
   - ``auto_photo_on_arrival`` (opt-in arrival photography, default ``False``)
   - ``autonomous_photo_share_mode`` (default ``"proactive_budget"``, delegating the
     subjective decision to ``private_companion``'s LLM proactive pipeline — ZERO word-lists!).
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from .config_defaults import (
    normalize_auto_photo_on_arrival,
    normalize_autonomous_photo_cooldown_minutes,
    normalize_autonomous_photo_daily_limit,
    normalize_autonomous_photo_share_mode,
)
from .coord_transform import interpolate_polyline
from .sleep_sync import is_companion_sleeping
from .world_models import PlaceNode, PresenceState

PHOTO_PIN_META_SETTING_KEY = "photo_pin_meta_v1"
AUTONOMOUS_PHOTO_LEDGER_SETTING_KEY = "autonomous_photo_ledger_v1"

TRANSIT_MODE_LABELS_ZH: dict[str, str] = {
    "walk": "步行",
    "bike": "骑行",
    "bus": "公交",
    "tram": "电车",
    "subway": "地铁",
    "rail": "列车",
    "train": "列车",
    "transit": "公共交通",
    "car": "乘车",
    "taxi": "乘车",
    "ferry": "渡轮",
    "flight": "航班",
    "custom": "出行",
}


def strip_bilingual_paren(text: str) -> str:
    """Remove trailing bilingual parenthetical suffix without regex word-lists."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    for open_ch, close_ch in (("(", ")"), ("（", "）")):
        while open_ch in raw and close_ch in raw:
            start = raw.find(open_ch)
            end = raw.find(close_ch, start + 1)
            if end < 0:
                break
            raw = (raw[:start].rstrip() + " " + raw[end + 1 :].lstrip()).strip()
    return " ".join(raw.split())


def _is_valid_coord(lat: Any, lng: Any) -> bool:
    try:
        la = float(lat)
        ln = float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(ln)):
        return False
    if abs(la) > 90.0 or abs(ln) > 180.0:
        return False
    return not (la == 0.0 and ln == 0.0)


def resolve_photo_pin_coords(
    *,
    presence: PresenceState | None,
    target_place: PlaceNode | None,
    explicit_place_id: str = "",
    explicit_lat: Any = None,
    explicit_lng: Any = None,
) -> tuple[float | None, float | None, bool]:
    """Resolve exact ``(lat, lng, is_en_route)`` for a photo pin.

    - If explicit coordinates are given, honor them.
    - If ``presence.state == "commuting"`` and no explicit ``place_id`` override was supplied,
      bind the actual interpolated en-route ``(lat, lng)``!
    - Otherwise bind ``target_place``'s coordinates.
    """
    is_commuting = bool(
        presence is not None
        and presence.state == "commuting"
        and not str(explicit_place_id or "").strip()
    )
    if _is_valid_coord(explicit_lat, explicit_lng):
        return round(float(explicit_lat), 6), round(float(explicit_lng), 6), is_commuting

    if is_commuting and presence is not None:
        transit = presence.transit if isinstance(presence.transit, Mapping) else {}
        if _is_valid_coord(transit.get("current_lat"), transit.get("current_lng")):
            return (
                round(float(transit["current_lat"]), 6),
                round(float(transit["current_lng"]), 6),
                True,
            )
        if _is_valid_coord(presence.current_lat, presence.current_lng):
            return round(float(presence.current_lat), 6), round(float(presence.current_lng), 6), True
        waypoints = transit.get("waypoints")
        if isinstance(waypoints, list) and waypoints:
            try:
                progress = max(0.0, min(1.0, float(transit.get("progress", 0.0) or 0.0)))
                la, ln = interpolate_polyline(waypoints, progress)
                if _is_valid_coord(la, ln):
                    return round(float(la), 6), round(float(ln), 6), True
            except Exception:
                pass

        return None, None, True

    if target_place is not None and _is_valid_coord(target_place.lat, target_place.lng):
        return round(float(target_place.lat), 6), round(float(target_place.lng), 6), False
    return None, None, is_commuting


def format_photo_pin_caption(
    *,
    place_name: str = "",
    room_name: str = "",
    local_time_hhmm: str = "",
    weather_condition: str = "",
    presence_state: str = "staying",
    transit: Mapping[str, Any] | None = None,
    explicit_place_override: bool = False,
) -> str:
    """Build a crisp, accurate factual caption for stationary OR en-route commuting photos.

    - En-route commuting (no explicit place override):
      ``前往{to_place_name}的{mode_label}途中 · {local_HH:MM} · {weather}``
    - Stationary:
      ``{place_name}{ · room_name} · {local_HH:MM} · {weather}``
    """
    hhmm = str(local_time_hhmm or "").strip()[:8]
    weather = str(weather_condition or "").strip()[:24]

    is_commuting = (
        str(presence_state or "").strip().lower() == "commuting"
        and not explicit_place_override
        and isinstance(transit, Mapping)
        and bool(transit)
    )
    parts: list[str] = []
    if is_commuting and isinstance(transit, Mapping):
        to_name = strip_bilingual_paren(str(transit.get("to_place_name") or ""))
        mode_key = str(transit.get("mode") or "walk").strip().lower()
        mode_label = str(transit.get("mode_label") or TRANSIT_MODE_LABELS_ZH.get(mode_key, "出行")).strip()
        if to_name:
            parts.append(f"前往{to_name}的{mode_label}途中")
        else:
            parts.append(f"{mode_label}途中")
    else:
        clean_place = strip_bilingual_paren(place_name) or str(place_name or "").strip() or "旅途地点"
        clean_room = str(room_name or "").strip()
        if clean_room and clean_room != clean_place:
            parts.append(f"{clean_place} · {clean_room}")
        else:
            parts.append(clean_place)

    if hhmm:
        parts.append(hhmm)
    if weather:
        parts.append(weather)
    return " · ".join(parts)[:160]


# ============================================== Photo Pin Metadata & Dedup Store
def photo_capture(
    presence: PresenceState, place: PlaceNode, *, taken_at: str, selected: bool = False,
) -> dict[str, Any]:
    """Capture one origin, destination and real position before any asynchronous work."""
    lat, lng, moving = resolve_photo_pin_coords(
        presence=presence, target_place=place, explicit_place_id=place.place_id if selected else "",
    )
    tr = presence.transit if moving and isinstance(presence.transit, Mapping) else {}
    return clean_photo_metadata({
        "lat": lat, "lng": lng, "en_route": moving, "taken_at": taken_at,
        "position_source": "journey" if moving else "selected" if selected else "place",
        "journey_id": tr.get("journey_id"), "from_place_id": tr.get("from_place_id"),
        "to_place_id": tr.get("to_place_id"), "to_place_name": tr.get("to_place_name"),
        "transit_mode": tr.get("mode"),
    })


def clean_photo_metadata(meta: Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if _is_valid_coord(meta.get("lat"), meta.get("lng")):
        clean["lat"] = round(float(meta["lat"]), 6)
        clean["lng"] = round(float(meta["lng"]), 6)
    if "en_route" in meta:
        clean["en_route"] = bool(meta["en_route"])
    for key in (
        "art_key", "sha256", "to_place_name", "transit_mode", "source_tag", "taken_at",
        "from_place_id", "to_place_id", "journey_id", "position_source", "arrival_log_id",
    ):
        val = str(meta.get(key) or "").strip()
        if val:
            clean[key] = val[:128]
    return clean


def load_photo_pin_meta_map(storage: Any, pins: list[Any]) -> dict[str, dict[str, Any]]:
    """Only project already-authorized records. Read legacy metadata without rewriting it."""
    result = {pin.pin_id: pin.capture for pin in pins if pin.capture}
    if len(result) < len(pins):
        legacy = storage.get_setting(PHOTO_PIN_META_SETTING_KEY, {})
        if isinstance(legacy, Mapping):
            for pin in pins:
                if pin.pin_id not in result and isinstance(legacy.get(pin.pin_id), Mapping):
                    result[pin.pin_id] = clean_photo_metadata(legacy[pin.pin_id])
    return result


def enrich_photo_pin_dict(
    pin_dict: Mapping[str, Any],
    *,
    meta_map: Mapping[str, Mapping[str, Any]] | None = None,
    places_by_id: Mapping[str, PlaceNode] | None = None,
) -> dict[str, Any]:
    """Attach exact persisted ``lat``/``lng`` (incl. en-route coords), ``en_route``, ``art_key`` & ``sha256``."""
    out = dict(pin_dict)
    pid = str(out.get("pin_id") or "").strip()
    meta = (meta_map or {}).get(pid) if pid else None
    if isinstance(meta, Mapping):
        if _is_valid_coord(meta.get("lat"), meta.get("lng")):
            out["lat"] = round(float(meta["lat"]), 6)
            out["lng"] = round(float(meta["lng"]), 6)
        if "en_route" in meta:
            out["en_route"] = bool(meta["en_route"])
        for str_key in ("art_key", "sha256", "to_place_name", "transit_mode", "position_source",
                        "journey_id", "from_place_id", "to_place_id", "arrival_log_id"):
            if meta.get(str_key):
                out[str_key] = str(meta[str_key])
    if not out.get("en_route") and not _is_valid_coord(out.get("lat"), out.get("lng")) and places_by_id:
        place = places_by_id.get(str(out.get("place_id") or "").strip())
        if place is not None and _is_valid_coord(place.lat, place.lng):
            out["lat"] = round(float(place.lat), 6)
            out["lng"] = round(float(place.lng), 6)
            out["position_source"] = "nearby"
    out.setdefault("en_route", False)
    return out


def find_duplicate_photo_pin(
    existing_pins: list[Any],
    *,
    meta_map: Mapping[str, Mapping[str, Any]],
    art_key: str = "",
    sha256: str = "",
    artifact_id: str = "",
) -> Any | None:
    """Locate an existing pin matching ``art_key``, ``sha256``, or ``artifact_id`` cleanly."""
    clean_art = str(art_key or "").strip()
    clean_sha = str(sha256 or "").strip().lower()
    clean_aid = str(artifact_id or "").strip()
    if not (clean_art or clean_sha or clean_aid):
        return None
    for pin in existing_pins:
        pid = getattr(pin, "pin_id", "")
        p_aid = str(getattr(pin, "artifact_id", "") or "").strip()
        p_thumb = str(getattr(pin, "thumb_ref", "") or "").strip()
        meta = meta_map.get(pid) or {}
        if clean_art:
            if str(meta.get("art_key") or "").strip() == clean_art:
                return pin
            if p_aid == f"scene_art:{clean_art}" or clean_art in p_thumb:
                return pin
        if clean_sha and str(meta.get("sha256") or "").strip().lower() == clean_sha:
            return pin
        if clean_aid and clean_aid.startswith("scene_art:") and p_aid == clean_aid:
            return pin
    return None


# ============================================== Objective Arrival & Autonomy Guards
def evaluate_arrival_photo_policy(
    *,
    config: Mapping[str, Any],
    scope_kind: str = "private",
    origin_place_id: str = "",
    dest_place_id: str = "",
    companion_snapshot: Mapping[str, Any] | None = None,
    now_ts: float | None = None,
) -> tuple[bool, str]:
    """Pure objective gate for ``auto_photo_on_arrival`` (opt-in, default ``False``).

    Triggers ONLY on real cross-place arrival in private scope while awake.
    NEVER triggers while sleeping or on indoor room hops.
    """
    if not normalize_auto_photo_on_arrival(config.get("auto_photo_on_arrival", False)):
        return False, "disabled"
    if str(scope_kind or "private").strip().lower() != "private":
        return False, "group_scope_disallowed"
    if not dest_place_id or (origin_place_id and origin_place_id == dest_place_id):
        return False, "not_cross_place_arrival"
    if is_companion_sleeping(companion_snapshot, now_ts=now_ts):
        return False, "sleeping"
    return True, "allowed"


def _day_key_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")


class AutonomousPhotoBudgetLedger:
    """Daily-cap & cooldown ledger for autonomous character photo moments (zero word-lists)."""

    def __init__(self, storage: Any) -> None:
        self._storage = storage

    def _load(self) -> dict[str, dict[str, Any]]:
        raw = self._storage.get_setting(AUTONOMOUS_PHOTO_LEDGER_SETTING_KEY, {})
        if not isinstance(raw, Mapping):
            return {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}

    def _save(self, data: Mapping[str, Any]) -> None:
        self._storage.save_setting(AUTONOMOUS_PHOTO_LEDGER_SETTING_KEY, dict(data))

    def get_status(
        self,
        role_id: str,
        *,
        daily_limit: int = 2,
        cooldown_minutes: int = 120,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        rid = str(role_id or "companion").strip() or "companion"
        now = float(now_ts if now_ts is not None else time.time())
        day_key = _day_key_from_ts(now)
        cap = normalize_autonomous_photo_daily_limit(daily_limit)
        cd_sec = normalize_autonomous_photo_cooldown_minutes(cooldown_minutes) * 60
        rec = self._load().get(rid, {})
        used_today = int(rec.get("daily_count") or 0) if rec.get("day_key") == day_key else 0
        last_ts = float(rec.get("last_triggered_ts") or 0.0)
        elapsed = (now - last_ts) if last_ts > 0.0 else float(cd_sec)
        cd_rem = max(0, int(round(cd_sec - elapsed))) if (last_ts > 0.0 and elapsed < cd_sec) else 0
        return {
            "role_id": rid,
            "day_key": day_key,
            "daily_count": used_today,
            "daily_limit": cap,
            "remaining_today": max(0, cap - used_today),
            "last_triggered_ts": last_ts,
            "cooldown_seconds": cd_sec,
            "cooldown_remaining_seconds": cd_rem,
        }

    def try_reserve(
        self,
        role_id: str,
        *,
        daily_limit: int = 2,
        cooldown_minutes: int = 120,
        now_ts: float | None = None,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any] | None]:
        rid = str(role_id or "companion").strip() or "companion"
        now = float(now_ts if now_ts is not None else time.time())
        day_key = _day_key_from_ts(now)
        cap = normalize_autonomous_photo_daily_limit(daily_limit)
        cd_sec = normalize_autonomous_photo_cooldown_minutes(cooldown_minutes) * 60

        all_data = self._load()
        prev_rec = dict(all_data[rid]) if rid in all_data else None
        used_today = int(prev_rec.get("daily_count") or 0) if (prev_rec and prev_rec.get("day_key") == day_key) else 0
        last_ts = float(prev_rec.get("last_triggered_ts") or 0.0) if prev_rec else 0.0
        elapsed = (now - last_ts) if last_ts > 0.0 else float(cd_sec)
        cd_rem = max(0, int(round(cd_sec - elapsed))) if (last_ts > 0.0 and elapsed < cd_sec) else 0

        status = {
            "role_id": rid,
            "day_key": day_key,
            "daily_count": used_today,
            "daily_limit": cap,
            "remaining_today": max(0, cap - used_today),
            "last_triggered_ts": last_ts,
            "cooldown_seconds": cd_sec,
            "cooldown_remaining_seconds": cd_rem,
        }
        if used_today >= cap:
            return False, "daily_limit_reached", status, None
        if last_ts > 0.0 and elapsed < cd_sec:
            return False, "cooldown_active", status, None

        next_count = used_today + 1
        all_data[rid] = {
            "day_key": day_key,
            "daily_count": next_count,
            "last_triggered_ts": now,
        }
        self._save(all_data)
        next_status = {
            **status,
            "daily_count": next_count,
            "remaining_today": max(0, cap - next_count),
            "last_triggered_ts": now,
            "cooldown_remaining_seconds": cd_sec,
        }
        return True, "reserved", next_status, prev_rec

    def rollback(self, role_id: str, prev_rec: dict[str, Any] | None) -> None:
        rid = str(role_id or "companion").strip() or "companion"
        all_data = self._load()
        if prev_rec is None:
            all_data.pop(rid, None)
        else:
            all_data[rid] = dict(prev_rec)
        self._save(all_data)


def evaluate_autonomous_photo_moment(
    *,
    config: Mapping[str, Any],
    storage: Any,
    role_id: str,
    scope_kind: str = "private",
    origin_place_id: str = "",
    dest_place_id: str = "",
    companion_snapshot: Mapping[str, Any] | None = None,
    private_scope_bound: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Objective-only pre-flight gate for proactive autonomous photo moments.

    Checks ONLY structured/objective state (ZERO keyword/regex text heuristics):
    - ``share_mode != "off"``
    - ``scope_kind == "private"``
    - Real cross-place arrival (``origin_place_id != dest_place_id``)
    - ``not is_companion_sleeping(companion_snapshot, now_ts)``
    - ``daily_count < daily_limit`` and ``elapsed >= cooldown_minutes * 60``
    - Effective dispatch mode: ``"proactive_budget"`` if private_companion is bound,
      else graceful fallback to ``"pin_only"``.
    """
    share_mode = normalize_autonomous_photo_share_mode(config.get("autonomous_photo_share_mode"))
    if share_mode == "off":
        return {"allowed": False, "reason": "disabled", "share_mode": "off"}
    if str(scope_kind or "private").strip().lower() != "private":
        return {"allowed": False, "reason": "group_scope_disallowed", "share_mode": share_mode}
    if not dest_place_id or (origin_place_id and origin_place_id == dest_place_id):
        return {"allowed": False, "reason": "not_cross_place_arrival", "share_mode": share_mode}
    if is_companion_sleeping(companion_snapshot, now_ts=now_ts):
        return {"allowed": False, "reason": "sleeping", "share_mode": share_mode}

    daily_limit = normalize_autonomous_photo_daily_limit(config.get("autonomous_photo_daily_limit"))
    cooldown_min = normalize_autonomous_photo_cooldown_minutes(config.get("autonomous_photo_cooldown_minutes"))
    ledger = AutonomousPhotoBudgetLedger(storage)
    status = ledger.get_status(
        role_id,
        daily_limit=daily_limit,
        cooldown_minutes=cooldown_min,
        now_ts=now_ts,
    )
    if status["daily_count"] >= status["daily_limit"]:
        return {
            "allowed": False,
            "reason": "daily_limit_reached",
            "share_mode": share_mode,
            "status": status,
        }
    if status["cooldown_remaining_seconds"] > 0:
        return {
            "allowed": False,
            "reason": "cooldown_active",
            "share_mode": share_mode,
            "status": status,
        }

    effective_mode = "proactive_budget" if (share_mode == "proactive_budget" and private_scope_bound) else "pin_only"
    return {
        "allowed": True,
        "reason": "ready",
        "share_mode": share_mode,
        "effective_mode": effective_mode,
        "status": status,
    }


def build_autonomous_photo_moment_payload(
    *,
    role_id: str,
    world_id: str,
    place: PlaceNode,
    weather_summary: str,
    local_time: str,
    solar_phase: str = "",
    mood: str = "",
    energy: Any = None,
    outfit: str = "",
    recent_photos_today: int = 0,
    share_mode: str = "proactive_budget",
    user_id: str = "",
    caption: str = "",
    image_path: str = "",
    art_key: str = "",
    pin_id: str = "",
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, Any]:
    """Assemble crisp structured factual context for ``private_companion``'s LLM proactive pipeline."""
    payload: dict[str, Any] = {
        "event_type": "arrival_photo_moment",
        "role_id": str(role_id or ""),
        "world_id": str(world_id or ""),
        "place_id": place.place_id,
        "place_name": strip_bilingual_paren(place.name) or place.name,
        "place_kind": place.kind,
        "city": place.city,
        "visit_count": int(place.visit_count or 0),
        "weather": str(weather_summary or ""),
        "local_time": str(local_time or ""),
        "solar_phase": str(solar_phase or ""),
        "mood": str(mood or ""),
        "energy": energy,
        "outfit": str(outfit or ""),
        "recent_photos_today": max(0, int(recent_photos_today or 0)),
        "share_mode": normalize_autonomous_photo_share_mode(share_mode),
        "scope_kind": "private",
    }
    if user_id:
        payload["user_id"] = str(user_id).strip()
    if caption:
        payload["caption"] = str(caption).strip()[:160]
    if image_path:
        payload["image_path"] = str(image_path).strip()
    if art_key:
        payload["art_key"] = str(art_key).strip()
    if pin_id:
        payload["pin_id"] = str(pin_id).strip()
    if _is_valid_coord(lat, lng):
        payload["lat"] = round(float(lat), 6)
        payload["lng"] = round(float(lng), 6)
    elif _is_valid_coord(place.lat, place.lng):
        payload["lat"] = round(float(place.lat), 6)
        payload["lng"] = round(float(place.lng), 6)
    return payload
