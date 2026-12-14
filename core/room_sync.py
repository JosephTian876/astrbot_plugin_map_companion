"""Bidirectional ``companion.room-sync.v1`` codec & state projection (Plan-A Stage II).

Synchronizes four structured spatial dimensions between «陪伴小屋» (``private_companion``)
and «陪伴地图» (``astrbot_plugin_map_companion``):

1. ``decor_style`` — house / interior style (mapped cleanly to ``houseStyle`` / ``house_style``)
2. ``window`` — live weather code, weather label, solar phase, and window lighting cue
3. ``wardrobe`` — structured ``daily_outfit`` preview (outfit id, label, summary, image)
4. ``travel_frame`` — latest travel photo pin / travel album frame (url, place, timestamp)

Zero free-text keyword matching; strictly typed schema validation and pure stdlib.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .indoor_3d_schema import normalize_house_style
from .weather_service import (
    normalize_wmo_weather_code,
    wmo_adverse_level,
    wmo_code_to_meta,
)
from .world_models import IndoorSpace, PlaceNode, WeatherInfo, utc_now_iso

ROOM_SYNC_SCHEMA = "companion.room-sync.v1"
VALID_ORIGINS: frozenset[str] = frozenset({"map_companion", "private_companion"})

# Solar-phase / weather-code -> structured window lighting cue (protocol enum, zero text scan).
_SOLAR_WINDOW_LIGHTING: dict[str, dict[str, Any]] = {
    "dawn": {"preset": "dawn_mist", "brightness": 0.62, "color_temp_k": 3600},
    "morning": {"preset": "morning_sun", "brightness": 0.88, "color_temp_k": 5200},
    "noon": {"preset": "daylight", "brightness": 1.0, "color_temp_k": 5600},
    "afternoon": {"preset": "warm_afternoon", "brightness": 0.85, "color_temp_k": 4600},
    "dusk": {"preset": "golden_dusk", "brightness": 0.52, "color_temp_k": 2900},
    "blue_hour": {"preset": "blue_hour_twilight", "brightness": 0.34, "color_temp_k": 2800},
    "evening": {"preset": "cozy_evening", "brightness": 0.36, "color_temp_k": 2600},
    "night": {"preset": "starlight_lamp", "brightness": 0.24, "color_temp_k": 2400},
}

_WEATHER_DIM_FACTOR: dict[str, float] = {
    "rain_light": 0.84,
    "drizzle": 0.84,
    "light_rain": 0.84,
    "rain": 0.78,
    "showers": 0.78,
    "rain_heavy": 0.66,
    "heavy_rain": 0.66,
    "sleet": 0.74,
    "storm": 0.64,
    "thunderstorm": 0.64,
    "snow_light": 0.88,
    "light_snow": 0.88,
    "snow": 0.85,
    "snow_heavy": 0.76,
    "heavy_snow": 0.76,
    "fog": 0.80,
    "overcast": 0.86,
}


def _clean_str(raw: Any, limit: int = 120) -> str:
    return str(raw if raw is not None else "").strip()[:limit]


def is_garbled_repr_text(raw: Any) -> bool:
    """Return True when ``raw`` is a mapping/container or accidental stringified dict/list repr."""
    if isinstance(raw, (Mapping, list, tuple, set)):
        return True
    text = str(raw or "").strip()
    if not text:
        return False
    if text.startswith(("{", "[")):
        if text.startswith(("{'", '{"', "['", '["', "{ '", '{ "')):
            return True
        if "':" in text or '":' in text or "': " in text or '": ' in text:
            return True
    return False


def sanitize_outfit_text(raw: Any, limit: int = 180) -> str:
    """Return clean human-readable outfit text, discarding stringified dict/list reprs."""
    if raw is None or is_garbled_repr_text(raw):
        return ""
    return _clean_str(raw, limit)


def sanitize_daily_outfit(
    raw: Mapping[str, Any] | None,
    *,
    fallback_text: Any = "",
) -> dict[str, Any] | None:
    """Sanitize a structured ``daily_outfit`` mapping so garbled reprs never reach API or UI."""
    if not isinstance(raw, Mapping) or not raw:
        return None
    clean: dict[str, Any] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or key in ("generation_prompt", "negative", "negative_prompt"):
            continue
        if key in ("label", "title", "name"):
            txt = sanitize_outfit_text(val, 80)
            if txt:
                clean[key] = txt
        elif key in ("summary", "description", "caption", "outfit", "text"):
            txt = sanitize_outfit_text(val, 180)
            if txt:
                clean[key] = txt
        elif key in ("outfit_id", "item_id", "image_id"):
            txt = sanitize_outfit_text(val, 96)
            if txt:
                clean[key] = txt
        else:
            clean[key] = val

    fb = sanitize_outfit_text(fallback_text, 180)
    if not clean.get("summary"):
        best_summary = (
            clean.get("description")
            or clean.get("caption")
            or clean.get("label")
            or clean.get("title")
            or clean.get("name")
            or fb
        )
        if best_summary:
            clean["summary"] = str(best_summary)[:180]
    if not clean.get("label"):
        best_label = clean.get("title") or clean.get("name") or (str(clean.get("summary") or "")[:32])
        if best_label:
            clean["label"] = str(best_label)[:80]

    meaningful = (
        "outfit_id",
        "item_id",
        "image_id",
        "image_url",
        "url",
        "label",
        "summary",
        "local_date",
        "room_category",
        "outing_kind",
        "indoor_or_outdoor",
        "activities",
    )
    if not any(clean.get(k) for k in meaningful):
        return None
    return clean


def _mapping(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, Mapping) else {}


def build_window_lighting_state(
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    *,
    solar_phase: str = "",
) -> dict[str, Any]:
    """Derive a structured window weather & lighting payload from live weather + solar phase."""
    wmo_code: int | None = None
    adv_level = 0
    if isinstance(weather, WeatherInfo):
        wmo_code = normalize_wmo_weather_code(weather.weather_code)
        w_code = _clean_str(weather.code, 24).lower()
        if not w_code and wmo_code is not None:
            w_code = wmo_code_to_meta(wmo_code)[0]
        w_code = w_code or "clear"
        w_label = _clean_str(weather.condition, 32) or (
            wmo_code_to_meta(wmo_code)[1] if wmo_code is not None else "晴朗"
        )
        phase = _clean_str(solar_phase or weather.solar_phase, 24).lower() or "afternoon"
        adv_level = max(0, min(3, int(weather.adverse_level or 0)))
        if adv_level == 0 and wmo_code is not None:
            adv_level = wmo_adverse_level(wmo_code)
    elif isinstance(weather, Mapping):
        wmo_code = normalize_wmo_weather_code(
            weather.get("wmo_code")
            if weather.get("wmo_code") is not None
            else weather.get("weather_code")
        )
        raw_code_str = _clean_str(
            weather.get("code")
            or weather.get("condition_group")
            or (weather.get("weather_code") if not isinstance(weather.get("weather_code"), (int, float)) else ""),
            24,
        ).lower()
        if wmo_code is not None and (not raw_code_str or raw_code_str.isdigit() or raw_code_str == "unknown"):
            w_code = wmo_code_to_meta(wmo_code)[0]
        else:
            w_code = raw_code_str or "clear"
        w_label = _clean_str(weather.get("condition") or weather.get("weather_label"), 32) or (
            wmo_code_to_meta(wmo_code)[1] if wmo_code is not None else "晴朗"
        )
        phase = _clean_str(solar_phase or weather.get("solar_phase"), 24).lower() or "afternoon"
        raw_adv = weather.get("adverse_level")
        if isinstance(raw_adv, (int, float)) and not isinstance(raw_adv, bool):
            adv_level = max(0, min(3, int(raw_adv)))
        elif wmo_code is not None:
            adv_level = wmo_adverse_level(wmo_code)
    else:
        w_code = "clear"
        w_label = "晴朗"
        phase = _clean_str(solar_phase, 24).lower() or "afternoon"

    base = dict(_SOLAR_WINDOW_LIGHTING.get(phase, _SOLAR_WINDOW_LIGHTING["afternoon"]))
    dim = _WEATHER_DIM_FACTOR.get(w_code, 1.0)
    if adv_level >= 3:
        dim = min(dim, 0.66)
    elif adv_level == 2:
        dim = min(dim, 0.78)
    elif adv_level == 1:
        dim = min(dim, 0.86)
    base["brightness"] = round(max(0.15, min(1.0, float(base["brightness"]) * dim)), 2)
    out: dict[str, Any] = {
        "weather_code": w_code,
        "weather_label": w_label,
        "solar_phase": phase,
        "adverse_level": adv_level,
        "lighting": base,
    }
    if wmo_code is not None:
        out["wmo_code"] = wmo_code
    return out


def normalize_wardrobe_preview(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize structured ``daily_outfit`` / ``wardrobe`` dict (empty when absent or garbled)."""
    src = _mapping(raw)
    if not src:
        return {}
    outfit_id = sanitize_outfit_text(src.get("outfit_id") or src.get("item_id") or src.get("image_id"), 96)
    label = (
        sanitize_outfit_text(src.get("label"), 80)
        or sanitize_outfit_text(src.get("title"), 80)
        or sanitize_outfit_text(src.get("name"), 80)
    )
    summary = (
        sanitize_outfit_text(src.get("summary"), 180)
        or sanitize_outfit_text(src.get("description"), 180)
        or sanitize_outfit_text(src.get("caption"), 180)
        or label
    )
    image_url = _clean_str(src.get("image_url") or src.get("url"), 512)
    if not (outfit_id or label or summary or image_url):
        return {}
    out: dict[str, Any] = {
        "outfit_id": outfit_id,
        "label": label or summary[:32],
        "summary": summary,
        "image_url": image_url,
    }
    if src.get("local_date"):
        out["local_date"] = _clean_str(src.get("local_date"), 24)
    return out


def normalize_travel_frame(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize latest travel photo frame payload (empty when absent)."""
    src = _mapping(raw)
    if not src:
        return {}
    photo_url = _clean_str(src.get("photo_url") or src.get("image_url") or src.get("thumb_ref"), 512)
    place_id = _clean_str(src.get("place_id"), 96)
    place_name = _clean_str(src.get("place_name") or src.get("city"), 80)
    captured_at = _clean_str(src.get("captured_at") or src.get("created_at"), 40)
    if not (photo_url or place_id or place_name):
        return {}
    return {
        "photo_url": photo_url,
        "place_id": place_id,
        "place_name": place_name,
        "captured_at": captured_at,
    }


def build_room_sync_payload(
    *,
    role_id: str,
    user_id: str = "",
    origin: str = "map_companion",
    space: IndoorSpace | None = None,
    decor_style: str = "",
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    solar_phase: str = "",
    wardrobe: Mapping[str, Any] | None = None,
    travel_frame: Mapping[str, Any] | None = None,
    place: PlaceNode | None = None,
    updated_at: str = "",
) -> dict[str, Any]:
    """Build a canonical ``companion.room-sync.v1`` envelope."""
    eff_origin = origin if origin in VALID_ORIGINS else "map_companion"
    raw_style = _clean_str(decor_style or (space.house_style if space is not None else ""), 40)
    clean_style = normalize_house_style(raw_style) if raw_style else ""
    frame = normalize_travel_frame(travel_frame)
    return {
        "schema": ROOM_SYNC_SCHEMA,
        "role_id": _clean_str(role_id, 128),
        "user_id": _clean_str(user_id, 128),
        "origin": eff_origin,
        "decor_style": clean_style,
        "window": build_window_lighting_state(weather, solar_phase=solar_phase),
        "wardrobe": normalize_wardrobe_preview(wardrobe),
        "travel_frame": frame,
        "updated_at": _clean_str(updated_at, 40) or utc_now_iso(),
    }


def normalize_room_sync_payload(raw: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Validate & normalize an inbound ``companion.room-sync.v1`` document."""
    if not isinstance(raw, Mapping):
        return None
    schema = _clean_str(raw.get("schema") or ROOM_SYNC_SCHEMA, 64)
    if schema != ROOM_SYNC_SCHEMA:
        return None
    raw_origin = _clean_str(raw.get("origin"), 32)
    origin = raw_origin if raw_origin in VALID_ORIGINS else "private_companion"
    raw_style = _clean_str(raw.get("decor_style") or raw.get("houseStyle") or raw.get("house_style"), 40)
    decor_style = normalize_house_style(raw_style) if raw_style else ""
    if raw_style and not decor_style:
        return None
    revision = raw.get("revision")
    if revision is not None and (type(revision) is not int or revision < 0):
        return None

    window_raw = _mapping(raw.get("window"))
    window = (
        build_window_lighting_state(
            window_raw,
            solar_phase=_clean_str(window_raw.get("solar_phase"), 24),
        )
        if window_raw
        else {}
    )
    if isinstance(window_raw.get("lighting"), Mapping) and window:
        merged_lighting = dict(window.get("lighting") or {})
        merged_lighting.update(dict(window_raw["lighting"]))
        window["lighting"] = merged_lighting

    wardrobe = normalize_wardrobe_preview(raw.get("wardrobe") or raw.get("daily_outfit"))
    travel_frame = normalize_travel_frame(raw.get("travel_frame"))
    return {
        "schema": ROOM_SYNC_SCHEMA,
        "role_id": _clean_str(raw.get("role_id"), 128),
        "user_id": _clean_str(raw.get("user_id"), 128),
        "origin": origin,
        "revision": revision,
        **{key: _clean_str(raw[key], 180) for key in ("source_plugin", "window_id", "world_id", "space_id")
           if key in raw},
        "decor_style": decor_style,
        "window": window,
        "wardrobe": wardrobe,
        "travel_frame": travel_frame,
        "updated_at": _clean_str(raw.get("updated_at"), 40) or utc_now_iso(),
    }
