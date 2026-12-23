"""Pure domain engines for living companionship features (Creative Upgrades #1-#4).

Zero AstrBot/aiohttp/bridges imports, zero personal lore, zero keyword-list slop:
  1. Atmospheric Window & 3 Micro-Interactions -> structured CEP v2 ``afterglow.record`` specs
  2. Real Health Connect Steps -> world-agnostic progressive tour fog milestones
  3. Dual-City Real Resonance -> objective co-rain, co-snow, homecoming light, temp-gap detection
  4. Unified Audio Postcard Wall & 4x2 Polaroid Widget Feed builder
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .coord_transform import haversine_km
from .fog_of_war import FOG_ORDER, is_place_discovered
from .world_models import PlaceNode, SceneSnapshot, WeatherInfo, World, new_id, utc_now_iso

# =====================================================================
# #1 Atmospheric Window & 3 Micro-Interactions
# =====================================================================


@dataclass(frozen=True)
class WindowInteractionSpec:
    action_id: str
    label: str
    short_label: str
    icon: str
    mood_cue: str
    ttl_seconds: int
    afterglow_kind: str
    summary_template: str
    reaction_template: str


WINDOW_MICRO_INTERACTIONS: tuple[WindowInteractionSpec, ...] = (
    WindowInteractionSpec(
        action_id="warm_drink",
        label="递一杯热饮",
        short_label="递热饮",
        icon="☕",
        mood_cue="warm",
        ttl_seconds=7200,
        afterglow_kind="map_window_warm_drink",
        summary_template="你在陪伴地图小窗里给{role_name}递了一杯热饮（{place_name} · {weather_short}）。",
        reaction_template="杯口升起淡淡热气，{role_name}在{place_name}接过这杯热饮，眉眼柔和了下来。",
    ),
    WindowInteractionSpec(
        action_id="gentle_nudge",
        label="轻轻碰她一下",
        short_label="轻轻碰TA",
        icon="✨",
        mood_cue="shy",
        ttl_seconds=7200,
        afterglow_kind="map_window_gentle_nudge",
        summary_template="你在陪伴地图小窗里轻轻碰了碰正在{place_name}的{role_name}，隔空打了个招呼。",
        reaction_template="{role_name}微微一怔，随即弯起嘴角回应了你隔着窗口的轻碰。",
    ),
    WindowInteractionSpec(
        action_id="send_moment",
        label="寄一张此刻",
        short_label="寄此刻",
        icon="📮",
        mood_cue="smile",
        ttl_seconds=10800,
        afterglow_kind="map_window_send_moment",
        summary_template="你从陪伴地图小窗给{role_name}寄去了一张此刻的心情便签（{place_name} · {weather_short}）。",
        reaction_template="一张带着此刻天色的轻便签飘落到{place_name}的桌角，{role_name}收好放进了口袋。",
    ),
)

WINDOW_INTERACTIONS_BY_ID: dict[str, WindowInteractionSpec] = {
    spec.action_id: spec for spec in WINDOW_MICRO_INTERACTIONS
}


def build_window_interaction_payload(
    action_id: str,
    *,
    snap: SceneSnapshot,
    note: str = "",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Validate and construct structured response + CEP v2 ``afterglow.record`` payload."""
    clean_action = str(action_id or "").strip().lower()
    spec = WINDOW_INTERACTIONS_BY_ID.get(clean_action)
    if spec is None:
        raise ValueError(f"不支持的小窗微互动类型：{action_id!r}")
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    clean_note = str(note or "").strip()[:120]
    w = snap.weather if isinstance(snap.weather, Mapping) else {}
    w_cond = str(w.get("condition") or "晴朗")
    w_temp = w.get("temperature_c")
    w_short = f"{w_cond} {round(float(w_temp))}°C" if isinstance(w_temp, (int, float)) else w_cond
    role_name = str(snap.role_name or "伙伴").strip() or "伙伴"
    place_name = str(snap.place_name or "当前地点").strip() or "当前地点"

    summary = spec.summary_template.format(
        role_name=role_name,
        place_name=place_name,
        weather_short=w_short,
    )
    if clean_note:
        summary = f"{summary} 附言：「{clean_note}」"
    reaction = spec.reaction_template.format(role_name=role_name, place_name=place_name)
    # 5-minute idempotency bucket prevents accidental double-tap duplicates while allowing fresh repeats later
    bucket = int(now.timestamp() // 300)
    event_id = f"map_win:{clean_action}:{snap.world_id}:{snap.place_id}:{bucket}"
    return {
        "action": spec.action_id,
        "label": spec.label,
        "short_label": spec.short_label,
        "icon": spec.icon,
        "event_id": event_id,
        "afterglow_kind": spec.afterglow_kind,
        "mood_cue": spec.mood_cue,
        "ttl_seconds": spec.ttl_seconds,
        "summary": summary[:300],
        "reaction_line": reaction,
        "note": clean_note,
        "occurred_at": now.isoformat(timespec="seconds"),
        "metadata": {
            "source": "atmospheric_window",
            "action": spec.action_id,
            "world_id": snap.world_id,
            "place_id": snap.place_id,
            "place_name": place_name,
            "city": snap.city,
            "room_id": snap.room_id or "",
            "weather": w_short,
            "note": clean_note,
        },
    }


def list_window_interaction_descriptors(recent_map: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    rec = recent_map if isinstance(recent_map, Mapping) else {}
    return [
        {
            "action": spec.action_id,
            "label": spec.label,
            "short_label": spec.short_label,
            "icon": spec.icon,
            "mood_cue": spec.mood_cue,
            "last_triggered_at": str(rec.get(spec.action_id) or ""),
        }
        for spec in WINDOW_MICRO_INTERACTIONS
    ]


# =====================================================================
# #2 Real Steps Illuminate Tour Fog (Health Connect -> Fog Milestones)
# =====================================================================

DEFAULT_STEP_MILESTONES: tuple[int, ...] = (
    3000,
    8000,
    15000,
    25000,
    40000,
    60000,
    85000,
    115000,
    150000,
    200000,
)

_TOUR_PRIORITY_KINDS: dict[str, int] = {
    "concert_hall": 0,
    "landmark": 1,
    "museum": 2,
    "gallery": 2,
    "atelier": 3,
    "studio": 3,
    "park": 4,
    "bookstore": 5,
    "library": 5,
    "cafe": 6,
    "teahouse": 6,
    "coastal": 6,
}


def compute_step_fog_milestones(
    world: World,
    places: Sequence[PlaceNode],
    *,
    current_place: PlaceNode | None = None,
    ledger: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build deterministic step-unlocked fog milestones for any world's places."""
    led = ledger if isinstance(ledger, Mapping) else {}
    daily_log = dict(led.get("daily_steps") or {}) if isinstance(led.get("daily_steps"), Mapping) else {}
    unlocked_meta = dict(led.get("unlocked_stops") or {}) if isinstance(led.get("unlocked_stops"), Mapping) else {}
    cumulative_steps = max(
        int(led.get("cumulative_steps") or 0),
        sum(max(0, int(v or 0)) for v in daily_log.values()),
    )
    today_key = str(led.get("last_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    today_steps = max(0, int(daily_log.get(today_key) or 0))

    anchor = current_place or next((p for p in places if p.fog_state == "home" or p.kind == "home"), None)
    # Candidate tour stops: non-home places (either currently fogged OR previously unlocked by steps)
    candidates: list[PlaceNode] = []
    for p in places:
        if p.kind == "home" or p.fog_state == "home":
            continue
        discovered = is_place_discovered(
            p,
            world_familiarity=world.world_familiarity,
            discovered_place_ids=world.discovered_place_ids,
        )
        if (not discovered) or (p.place_id in unlocked_meta) or FOG_ORDER.get(p.fog_state, 0) < FOG_ORDER["visited"]:
            candidates.append(p)

    # If every place in a small world is already discovered, still showcase landmark tour stops smoothly
    if not candidates:
        candidates = [p for p in places if p.kind != "home" and p.fog_state != "home"][: len(DEFAULT_STEP_MILESTONES)]

    def _sort_key(p: PlaceNode) -> tuple[int, float, str]:
        prio = _TOUR_PRIORITY_KINDS.get(str(p.kind or "").lower(), 8)
        dist = 0.0
        if anchor is not None and world.mode == "real":
            dist = round(haversine_km(anchor.lat, anchor.lng, p.lat, p.lng), 2)
        return (prio, dist, p.place_id)

    ordered = sorted(candidates, key=_sort_key)[: len(DEFAULT_STEP_MILESTONES)]

    milestones: list[dict[str, Any]] = []
    next_milestone: dict[str, Any] | None = None
    unlocked_count = 0
    for idx, p in enumerate(ordered):
        target_steps = DEFAULT_STEP_MILESTONES[idx]
        u_info = unlocked_meta.get(p.place_id) if isinstance(unlocked_meta.get(p.place_id), Mapping) else None
        is_unlocked = bool(u_info or cumulative_steps >= target_steps)
        if is_unlocked:
            unlocked_count += 1
        prev_target = DEFAULT_STEP_MILESTONES[idx - 1] if idx > 0 else 0
        span = max(1, target_steps - prev_target)
        seg_pct = 100 if is_unlocked else max(0, min(99, int(round(((cumulative_steps - prev_target) / span) * 100))))
        overall_pct = 100 if is_unlocked else max(0, min(99, int(round((cumulative_steps / max(1, target_steps)) * 100))))
        item = {
            "index": idx,
            "place_id": p.place_id,
            "place_name": p.name,
            "city": p.city or p.region_name or "",
            "kind": p.kind,
            "target_steps": target_steps,
            "remaining_steps": max(0, target_steps - cumulative_steps),
            "progress_pct": overall_pct,
            "segment_pct": seg_pct,
            "unlocked": is_unlocked,
            "unlocked_at": str((u_info or {}).get("unlocked_at") or ""),
            "postcard_id": str((u_info or {}).get("postcard_id") or ""),
            "voice_note_hint": str((u_info or {}).get("voice_note_hint") or ""),
        }
        milestones.append(item)
        if not is_unlocked and next_milestone is None:
            next_milestone = item

    return {
        "today_steps": today_steps,
        "cumulative_steps": cumulative_steps,
        "last_date": today_key,
        "total_stops": len(milestones),
        "unlocked_count": unlocked_count,
        "next_milestone": next_milestone,
        "milestones": milestones,
    }


def apply_step_sync_to_ledger(
    ledger: Mapping[str, Any] | None,
    *,
    daily_steps: int | None = None,
    cumulative_steps: int | None = None,
    date_key: str = "",
    source: str = "health_connect",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Monotonically merge incoming daily/cumulative step counts into the persisted ledger."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = str(date_key or now.strftime("%Y-%m-%d")).strip()[:10] or now.strftime("%Y-%m-%d")

    prev = dict(ledger) if isinstance(ledger, Mapping) else {}
    daily_map: dict[str, int] = {}
    if isinstance(prev.get("daily_steps"), Mapping):
        for k, v in prev["daily_steps"].items():
            try:
                iv = max(0, int(v))
                if k:
                    daily_map[str(k)[:10]] = iv
            except (TypeError, ValueError):
                continue

    if daily_steps is not None:
        clean_daily = max(0, min(250_000, int(daily_steps)))
        # Keep the higher reading for the same calendar day (Health Connect reports monotonic daily totals)
        daily_map[day] = max(daily_map.get(day, 0), clean_daily)

    # Retain up to 180 recent days in daily_steps while preserving historic cumulative total
    if len(daily_map) > 180:
        keep_keys = sorted(daily_map.keys())[-180:]
        archived_extra = sum(v for k, v in daily_map.items() if k not in keep_keys)
        daily_map = {k: daily_map[k] for k in keep_keys}
        base_archived = int(prev.get("archived_steps") or 0) + archived_extra
    else:
        base_archived = int(prev.get("archived_steps") or 0)

    summed = base_archived + sum(daily_map.values())
    prev_cum = int(prev.get("cumulative_steps") or 0)
    req_cum = max(0, int(cumulative_steps)) if cumulative_steps is not None else 0
    eff_cum = max(prev_cum, summed, req_cum)

    unlocked_stops = dict(prev.get("unlocked_stops") or {}) if isinstance(prev.get("unlocked_stops"), Mapping) else {}
    return {
        "daily_steps": daily_map,
        "archived_steps": base_archived,
        "cumulative_steps": eff_cum,
        "last_date": day,
        "source": str(source or "health_connect").strip()[:32],
        "unlocked_stops": unlocked_stops,
        "updated_at": now.isoformat(timespec="seconds"),
    }


# =====================================================================
# #3 Dual-City Real Resonance (Co-Rain / Co-Snow / Homecoming Light)
# =====================================================================

_RAIN_CODES: frozenset[str] = frozenset({"rain_light", "rain", "rain_heavy", "sleet", "thunderstorm", "storm"})
_SNOW_CODES: frozenset[str] = frozenset({"snow_light", "snow", "snow_heavy", "blizzard"})


def _norm_weather_bucket(weather: WeatherInfo | Mapping[str, Any] | None) -> tuple[str, str, float | None]:
    if weather is None:
        return "", "", None
    if isinstance(weather, Mapping):
        code = str(weather.get("code") or "").strip().lower()
        cond = str(weather.get("condition") or "").strip()
        temp = weather.get("temperature_c")
    else:
        code = str(weather.code or "").strip().lower()
        cond = str(weather.condition or "").strip()
        temp = weather.temperature_c
    temp_f = float(temp) if isinstance(temp, (int, float)) else None
    return code, cond, temp_f


def evaluate_dual_city_resonance(
    *,
    role_name: str,
    role_city: str,
    role_weather: WeatherInfo | Mapping[str, Any] | None,
    user_city: str = "",
    user_weather: WeatherInfo | Mapping[str, Any] | None = None,
    user_live_context: Mapping[str, Any] | None = None,
    user_home: Mapping[str, Any] | None = None,
    user_local_hour: int | None = None,
    scope: str = "private",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Detect objective dual-city weather & homecoming resonance (strictly stripped in group scope)."""
    if str(scope or "private").strip().lower() != "private":
        return {"active": False, "primary": None, "events": [], "porch_light_on": False}

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now_iso = now.isoformat(timespec="seconds")

    u_ctx = user_live_context if isinstance(user_live_context, Mapping) else {}
    u_home = user_home if isinstance(user_home, Mapping) else {}
    u_loc = u_ctx.get("location") if isinstance(u_ctx.get("location"), Mapping) else {}
    u_travel = u_ctx.get("travel") if isinstance(u_ctx.get("travel"), Mapping) else {}
    u_wifi = u_ctx.get("wifi_anchor") if isinstance(u_ctx.get("wifi_anchor"), Mapping) else {}

    eff_user_city = (
        str(user_city or u_loc.get("city") or u_home.get("city") or "").strip()
        or "你的城市"
    )
    eff_role_city = str(role_city or "").strip() or "TA的城市"
    eff_role_name = str(role_name or "伙伴").strip() or "伙伴"

    r_code, r_cond, r_temp = _norm_weather_bucket(role_weather)
    u_code, u_cond, u_temp = _norm_weather_bucket(user_weather or (u_ctx.get("weather") if isinstance(u_ctx.get("weather"), Mapping) else None))

    events: list[dict[str, Any]] = []
    porch_light_on = False

    # 1. Co-rain / Co-snow simultaneous precipitation across both cities
    if r_code in _SNOW_CODES and u_code in _SNOW_CODES:
        events.append(
            {
                "kind": "co_snow",
                "icon": "❄️",
                "badge": "两城共雪 · 隔空看雪",
                "title": f"{eff_user_city}与{eff_role_city}此刻都在落雪",
                "detail": f"两座城市隔着山海落着同一场雪（你：{u_cond or '雪'} · {eff_role_name}：{r_cond or '雪'}）。",
                "user_city": eff_user_city,
                "role_city": eff_role_city,
                "porch_light_on": False,
                "occurred_at": now_iso,
                "event_key": f"co_snow:{now.strftime('%Y-%m-%d')}",
            }
        )
    elif r_code in _RAIN_CODES and u_code in _RAIN_CODES:
        events.append(
            {
                "kind": "co_rain",
                "icon": "🌧️",
                "badge": "两城共雨 · 同撑一伞",
                "title": f"{eff_user_city}与{eff_role_city}此刻都在下雨",
                "detail": f"两地窗外同时响起雨声（你：{u_cond or '雨'} · {eff_role_name}：{r_cond or '雨'}），像是同撑一把伞。",
                "user_city": eff_user_city,
                "role_city": eff_role_city,
                "porch_light_on": False,
                "occurred_at": now_iso,
                "event_key": f"co_rain:{now.strftime('%Y-%m-%d')}",
            }
        )

    # 2. Homecoming light: evening/late-night return or home Wi-Fi arrival
    is_evening_or_night = user_local_hour is not None and (user_local_hour >= 19 or user_local_hour <= 5)
    travel_phase = str(u_travel.get("current_phase") or u_loc.get("travel_phase") or "").strip().lower()
    wifi_kind = str(u_wifi.get("kind") or "").strip().lower()
    wifi_anchored = bool(u_wifi.get("anchored"))
    stay_mode = str(u_home.get("stay_mode") or u_loc.get("stay_mode") or "").strip().lower()
    returning_home = bool(
        travel_phase in ("arriving", "arrived", "returning_home")
        or (is_evening_or_night and wifi_anchored and wifi_kind in ("home", "residence", "dorm"))
        or (is_evening_or_night and stay_mode == "traveling_away" and bool(u_travel.get("active")))
    )
    if returning_home:
        porch_light_on = True
        arrived_home = wifi_anchored and wifi_kind in ("home", "residence", "dorm")
        events.append(
            {
                "kind": "homecoming_light",
                "icon": "🕯️",
                "badge": "玄关暖灯已亮 · 欢迎回家" if arrived_home else "归途亮灯 · 等你到家",
                "title": "归途留灯" if not arrived_home else "夜归已到家",
                "detail": (
                    f"检测到你已安稳回到家中，{eff_role_name}小窗里的客厅暖灯也正亮着。"
                    if arrived_home
                    else f"夜色已深，{eff_role_name}在窗口为你留了一盏玄关暖灯，一路平安。"
                ),
                "user_city": eff_user_city,
                "role_city": eff_role_city,
                "porch_light_on": True,
                "occurred_at": now_iso,
                "event_key": f"homecoming_light:{now.strftime('%Y-%m-%d')}",
            }
        )

    # 3. Notable temperature gap (>= 15°C)
    if r_temp is not None and u_temp is not None:
        gap = abs(round(u_temp) - round(r_temp))
        if gap >= 15:
            events.append(
                {
                    "kind": "temp_gap",
                    "icon": "🧣",
                    "badge": f"两城温差 {gap}°C",
                    "title": f"{eff_user_city}与{eff_role_city}温差达 {gap}°C",
                    "detail": f"你那边 {round(u_temp)}°C，{eff_role_name}那边 {round(r_temp)}°C，记得互道一声添减衣物。",
                    "user_city": eff_user_city,
                    "role_city": eff_role_city,
                    "porch_light_on": porch_light_on,
                    "occurred_at": now_iso,
                    "event_key": f"temp_gap:{now.strftime('%Y-%m-%d')}",
                }
            )

    return {
        "active": bool(events),
        "primary": events[0] if events else None,
        "events": events,
        "porch_light_on": porch_light_on,
        "user_city": eff_user_city,
        "role_city": eff_role_city,
    }


# =====================================================================
# #4 Unified Audio Postcard Feed & 4x2 Polaroid Widget API Builder
# =====================================================================


def build_unified_postcard_feed(
    *,
    photo_pins: Sequence[Mapping[str, Any]],
    album_entries: Sequence[Mapping[str, Any]],
    places_by_id: Mapping[str, PlaceNode],
    voice_notes_map: Mapping[str, Mapping[str, Any]] | None = None,
    limit: int = 24,
    offset: int = 0,
    unclaimed_legacy_count: int = 0,
) -> dict[str, Any]:
    """Unify claimed photo pins, travel album art, and step milestone postcards into one sorted feed."""
    vmap = voice_notes_map if isinstance(voice_notes_map, Mapping) else {}
    cards: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _voice_fields(card_id: str, extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
        vn = vmap.get(card_id) if isinstance(vmap.get(card_id), Mapping) else {}
        ext = extra if isinstance(extra, Mapping) else {}
        v_url = str(vn.get("voice_note_url") or ext.get("voice_note_url") or "").strip()
        v_text = str(vn.get("voice_text") or ext.get("voice_note_hint") or ext.get("voice_text") or "").strip()
        v_dur = float(vn.get("voice_duration_sec") or ext.get("voice_duration_sec") or 0.0)
        return {
            "has_voice_note": bool(v_url or v_text),
            "voice_note_url": v_url,
            "voice_duration_sec": round(v_dur, 1) if v_dur > 0 else (3.5 if v_text else 0.0),
            "voice_text": v_text[:200],
        }

    for entry in album_entries:
        if not isinstance(entry, Mapping):
            continue
        eid = str(entry.get("entry_id") or "").strip()
        if not eid:
            continue
        card_id = f"album:{eid}"
        if card_id in seen_keys:
            continue
        seen_keys.add(card_id)
        pid = str(entry.get("place_id") or "")
        pl = places_by_id.get(pid)
        capture = entry.get("capture") if isinstance(entry.get("capture"), Mapping) else {}
        created_at = str(entry.get("created_at") or "")
        image_url = str(entry.get("image_url") or "").strip()
        cards.append(
            {
                "postcard_id": card_id,
                "kind": str(capture.get("postcard_kind") or ("step_milestone" if eid.startswith("alb_step") else "scene_art")),
                "source": "travel_album",
                "entry_id": eid,
                "pin_id": "",
                "place_id": pid,
                "place_name": str(entry.get("place_name") or (pl.name if pl else "")),
                "city": str(entry.get("city") or (pl.city if pl else "")),
                "caption": str(entry.get("caption") or entry.get("mood_summary") or ""),
                "image_url": image_url,
                "thumb_ref": image_url,
                "weather_label": str(entry.get("weather_label") or ""),
                "mood_label": str(entry.get("mood_label") or ""),
                "postmark_date": created_at[:10],
                "created_at": created_at,
                "lat": float(pl.lat) if pl is not None else None,
                "lng": float(pl.lng) if pl is not None else None,
                **_voice_fields(card_id, capture),
            }
        )

    for pin in photo_pins:
        if not isinstance(pin, Mapping):
            continue
        pin_id = str(pin.get("pin_id") or "").strip()
        if not pin_id:
            continue
        card_id = f"pin:{pin_id}"
        if card_id in seen_keys:
            continue
        seen_keys.add(card_id)
        pid = str(pin.get("place_id") or "")
        pl = places_by_id.get(pid)
        capture = pin.get("capture") if isinstance(pin.get("capture"), Mapping) else {}
        taken_at = str(pin.get("taken_at") or "")
        thumb = str(pin.get("thumb_ref") or "").strip()
        cards.append(
            {
                "postcard_id": card_id,
                "kind": "photo_pin",
                "source": "photo_pins",
                "entry_id": "",
                "pin_id": pin_id,
                "place_id": pid,
                "place_name": str(pin.get("place_name") or (pl.name if pl else "")),
                "city": str(pin.get("city") or (pl.city if pl else "")),
                "caption": str(pin.get("caption") or ""),
                "image_url": thumb,
                "thumb_ref": thumb,
                "weather_label": str(capture.get("weather_label") or ""),
                "mood_label": str(capture.get("mood_label") or ""),
                "postmark_date": taken_at[:10],
                "created_at": taken_at,
                "lat": pin.get("lat") if pin.get("lat") is not None else (float(pl.lat) if pl is not None else None),
                "lng": pin.get("lng") if pin.get("lng") is not None else (float(pl.lng) if pl is not None else None),
                **_voice_fields(card_id, capture),
            }
        )

    cards.sort(key=lambda c: str(c.get("created_at") or ""), reverse=True)
    total = len(cards)
    eff_off = max(0, int(offset))
    eff_lim = max(1, min(100, int(limit)))
    page = cards[eff_off : eff_off + eff_lim]
    next_offset = eff_off + len(page) if (eff_off + len(page)) < total else None
    featured = next((c for c in cards if c.get("image_url")), cards[0] if cards else None)
    etag_seed = f"{total}:{eff_off}:{eff_lim}:{unclaimed_legacy_count}:{(featured or {}).get('postcard_id', '')}:{(featured or {}).get('created_at', '')}"
    etag = f'"{hashlib.blake2s(etag_seed.encode("utf-8"), digest_size=10).hexdigest()}"'
    return {
        "items": page,
        "total": total,
        "offset": eff_off,
        "limit": eff_lim,
        "next_offset": next_offset,
        "unclaimed_legacy_count": max(0, int(unclaimed_legacy_count)),
        "featured_widget_card": featured,
        "etag": etag,
    }
