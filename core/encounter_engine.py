"""4-gate ambient spatial slice generator and high-resonance proactive candidate builder.

4 Gates:
  1. ``place_kind`` + ``indoor_or_outdoor`` alignment
  2. ``weather.code`` + ``solar_phase`` alignment
  3. ``personality_tags`` affinity
  4. ``cooldown_hours >= 4.0`` anti-spam gate

STRICT INVARIANT:
  Never emits outdoor sunshine / street-sunlight slices indoors or at night/dusk/blue_hour,
  and never emits outdoor rain/snow-on-coat immersion slices contradicting indoor clear weather.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from .world_models import (
    PlaceNode,
    ProactiveCandidate,
    WeatherInfo,
    new_id,
)

DEFAULT_COOLDOWN_HOURS = 4.0

SUNSHINE_SOLAR_PHASES = frozenset({"dawn", "morning", "afternoon"})
SUNSHINE_WEATHER_CODES = frozenset({"clear", "mostly_clear", "partly_cloudy"})
PRECIP_SNOW_CODES = frozenset({"snow_light", "snow", "snow_heavy", "blizzard"})
PRECIP_RAIN_CODES = frozenset({"rain_light", "rain", "rain_heavy", "sleet", "thunderstorm", "storm"})
NIGHT_PHASES = frozenset({"dusk", "blue_hour", "night"})


@dataclass(frozen=True)
class SliceTemplate:
    template_id: str
    text: str
    place_kinds: frozenset[str]
    allowed_io: frozenset[str]  # {"indoor"}, {"outdoor"}, or both
    allowed_solar: frozenset[str]
    allowed_weather: frozenset[str]  # empty => any weather compatible with tags
    personality_tags: frozenset[str]
    is_outdoor_sunshine: bool = False
    excluded_genres: frozenset[str] = frozenset()
    preferred_genres: frozenset[str] = frozenset()


_ALL_SOLAR = frozenset({"dawn", "morning", "afternoon", "dusk", "blue_hour", "night"})
_DAY_SOLAR = frozenset({"dawn", "morning", "afternoon"})
_EVENING_SOLAR = frozenset({"dusk", "blue_hour", "night"})
_NON_MODERN_GENRES = frozenset({"ancient", "historical", "fantasy", "scifi"})

SLICE_CATALOG: tuple[SliceTemplate, ...] = (
    # --- Indoor + snow ---
    SliceTemplate(
        template_id="indoor_studio_snow",
        text="室内暖意融融，落地窗外正飘着细雪，远处街角的路灯在雪雾里泛起淡淡光晕。",
        place_kinds=frozenset({"concert_hall", "studio", "landmark", "atelier", "tower"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_SNOW_CODES,
        personality_tags=frozenset({"music", "art", "creative", "atelier", "cozy", "urban"}),
    ),
    SliceTemplate(
        template_id="indoor_home_snow",
        text="窗玻璃上凝了一层薄薄的冬雾，屋里暖灯安静亮着，室内温润而平静。",
        place_kinds=frozenset({"home", "hotel", "cottage", "dorm"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_SNOW_CODES,
        personality_tags=frozenset({"cozy", "quiet", "modern", "coastal", "courtyard"}),
        excluded_genres=frozenset({"scifi", "ancient"}),
    ),
    SliceTemplate(
        template_id="indoor_cafe_snow",
        text="窗外街巷安静落着细雪，玻璃窗内暖光融融，空气里浮动着淡淡烘焙与咖啡香。",
        place_kinds=frozenset({"cafe", "bookstore", "teahouse", "library"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_SNOW_CODES,
        personality_tags=frozenset({"quiet", "cozy", "reading", "campus", "urban"}),
        excluded_genres=frozenset({"scifi", "ancient", "fantasy"}),
    ),
    # --- Indoor + rain ---
    SliceTemplate(
        template_id="indoor_rain_cozy",
        text="细雨轻轻敲在窗棂上，室内的木质气息显得比平时更安静。",
        place_kinds=frozenset({"home", "cafe", "bookstore", "hotel", "studio", "library", "teahouse", "concert_hall"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_RAIN_CODES,
        personality_tags=frozenset({"quiet", "cozy", "courtyard", "reading", "coastal"}),
        excluded_genres=frozenset({"scifi"}),
    ),
    # --- Indoor + night / dusk / blue_hour ---
    SliceTemplate(
        template_id="indoor_night_lamp",
        text="夜色已经完全落下来了，室内暖灯把桌角照得柔和，四周一片安宁。",
        place_kinds=frozenset({"home", "studio", "hotel", "library", "dorm", "tower", "concert_hall"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_EVENING_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"quiet", "cozy", "study", "fantasy", "modern"}),
        excluded_genres=frozenset({"scifi"}),
    ),
    SliceTemplate(
        template_id="indoor_night_cafe",
        text="窗外街灯一盏盏亮起来，琥珀色吊灯把室内映得温润安静。",
        place_kinds=frozenset({"cafe", "bookstore", "airport", "hotel", "teahouse"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_EVENING_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"quiet", "cozy", "urban", "campus"}),
        excluded_genres=_NON_MODERN_GENRES,
    ),
    # --- Indoor + daytime (non-outdoor-sunshine wording!) ---
    SliceTemplate(
        template_id="indoor_day_quiet",
        text="透过高窗落进屋里的天光很淡，四周摆设井然安静，时间仿佛放慢了几拍。",
        place_kinds=frozenset({"home", "studio", "cafe", "bookstore", "hotel", "airport", "library", "teahouse", "concert_hall"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_DAY_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"quiet", "cozy", "modern", "courtyard", "campus"}),
        excluded_genres=frozenset({"scifi"}),
    ),
    # --- Era-authentic sci-fi / fantasy / historical indoor slices ---
    SliceTemplate(
        template_id="indoor_scifi_calm",
        text="舷窗外掠过遥远地平线的微光，舱室内仪器低声运转，指示灯柔和闪烁。",
        place_kinds=frozenset({"home", "studio", "landmark", "station", "airport", "tower"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"scifi", "travel", "modern", "quiet"}),
        preferred_genres=frozenset({"scifi"}),
    ),
    SliceTemplate(
        template_id="indoor_fantasy_calm",
        text="高窗外云气缓缓流转，室内星图与古老器皿在柔和光影中静静映照。",
        place_kinds=frozenset({"home", "tower", "library", "studio", "atelier", "landmark"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"fantasy", "quiet", "study"}),
        preferred_genres=frozenset({"fantasy"}),
    ),
    SliceTemplate(
        template_id="indoor_historical_calm",
        text="雕花窗格筛进柔和天色，屋檐风影轻晃，廊下与室内皆是一片清静。",
        place_kinds=frozenset({"home", "courtyard", "teahouse", "studio", "library", "landmark"}),
        allowed_io=frozenset({"indoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"courtyard", "quiet", "reading"}),
        preferred_genres=frozenset({"ancient", "historical"}),
    ),
    # --- Outdoor + daytime sunshine ONLY (strictly gated!) ---
    SliceTemplate(
        template_id="outdoor_day_sunshine_park",
        text="清朗阳光斜穿过林荫枝叶，在石板步道上晃出细碎的亮斑，风里带着草木气息。",
        place_kinds=frozenset({"park", "landmark", "station", "coastal", "campus", "courtyard"}),
        allowed_io=frozenset({"outdoor"}),
        allowed_solar=_DAY_SOLAR,
        allowed_weather=SUNSHINE_WEATHER_CODES,
        personality_tags=frozenset({"quiet", "cozy", "forest", "lakeside", "coastal", "campus", "courtyard"}),
        is_outdoor_sunshine=True,
        excluded_genres=frozenset({"scifi"}),
    ),
    # --- Outdoor + snow ---
    SliceTemplate(
        template_id="outdoor_snow_walk",
        text="微风卷起几片细雪，衣领沾了一点雪沫，远处的城市声响在雪色里变得很轻。",
        place_kinds=frozenset({"park", "landmark", "station", "coastal", "campus"}),
        allowed_io=frozenset({"outdoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_SNOW_CODES,
        personality_tags=frozenset({"winter", "quiet", "urban", "cozy"}),
        excluded_genres=frozenset({"scifi"}),
    ),
    # --- Outdoor + rain ---
    SliceTemplate(
        template_id="outdoor_rain_walk",
        text="细密雨点落在湿润的石板路上，倒映出沿途柔和的微光与雾气。",
        place_kinds=frozenset({"park", "landmark", "station", "courtyard", "campus"}),
        allowed_io=frozenset({"outdoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=PRECIP_RAIN_CODES,
        personality_tags=frozenset({"quiet", "cozy", "forest", "lakeside", "courtyard"}),
        excluded_genres=frozenset({"scifi"}),
    ),
    # --- Outdoor + dusk / blue_hour / night ---
    SliceTemplate(
        template_id="outdoor_evening_glow",
        text="暮色缓缓铺开，晚风清冽，沿路走过时四周安静得能听见清晰的脚步声。",
        place_kinds=frozenset({"park", "landmark", "station", "coastal", "campus", "courtyard"}),
        allowed_io=frozenset({"outdoor"}),
        allowed_solar=_EVENING_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"quiet", "urban", "coastal", "lakeside", "fantasy"}),
    ),
    # --- Airport specific ---
    SliceTemplate(
        template_id="airport_glass_lounge",
        text="大片玻璃幕墙外能看见停机坪上的翼尖灯闪烁，广播声远远飘过候机廊桥。",
        place_kinds=frozenset({"airport"}),
        allowed_io=frozenset({"indoor", "outdoor"}),
        allowed_solar=_ALL_SOLAR,
        allowed_weather=frozenset(),
        personality_tags=frozenset({"travel", "urban", "coastal", "modern"}),
        excluded_genres=frozenset({"ancient", "historical", "fantasy"}),
    ),
)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _is_template_valid(
    tpl: SliceTemplate,
    *,
    place_kind: str,
    indoor_or_outdoor: str,
    weather_code: str,
    solar_phase: str,
    setting_genre: str = "",
) -> bool:
    """Enforce hard physical consistency invariants for a candidate slice."""
    # HARD INVARIANT: never emit outdoor sunshine indoors or at night/dusk/blue_hour.
    if tpl.is_outdoor_sunshine:
        if indoor_or_outdoor != "outdoor":
            return False
        if solar_phase not in SUNSHINE_SOLAR_PHASES:
            return False
        if weather_code not in SUNSHINE_WEATHER_CODES:
            return False

    if setting_genre and tpl.excluded_genres and setting_genre in tpl.excluded_genres:
        return False
    if tpl.preferred_genres and setting_genre not in tpl.preferred_genres:
        return False
    if indoor_or_outdoor not in tpl.allowed_io:
        return False
    if solar_phase not in tpl.allowed_solar:
        return False
    if tpl.allowed_weather and weather_code not in tpl.allowed_weather:
        return False
    if tpl.place_kinds and place_kind not in tpl.place_kinds:
        return False
    return True


class EncounterEngine:
    """4-gate ambient spatial slice selector & proactive journey event generator."""

    def __init__(self, cooldown_hours: float = DEFAULT_COOLDOWN_HOURS) -> None:
        self.cooldown_hours = max(4.0, float(cooldown_hours))

    def generate_slice(
        self,
        *,
        place: PlaceNode,
        weather: WeatherInfo,
        personality_tags: Iterable[str] = (),
        last_slice_at: str | None = None,
        now_utc: datetime | None = None,
        force: bool = False,
        setting_genre: str = "",
        status: str = "",
        world_canon: dict | None = None,
        story_arc_line: str = "",
        schedule_title: str = "",
        recent_slices: Iterable[str] = (),
    ) -> str | None:
        """Evaluate all 4 gates + WorldCanon era/status gate and return a spatially consistent slice or None."""
        # Never fabricate awake tea/stroll slices while the companion is sleeping!
        if str(status or "").strip().lower() == "sleeping":
            return None
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        # Gate 4: Cooldown >= 4 hours unless explicitly forced (e.g., on arrival)
        if not force and last_slice_at:
            prev_dt = _parse_iso(last_slice_at)
            if prev_dt is not None:
                elapsed_hours = (now - prev_dt).total_seconds() / 3600.0
                if elapsed_hours < self.cooldown_hours:
                    return None

        recent_set = {str(s or "").strip() for s in recent_slices if str(s or "").strip()}
        clean_arc_line = str(story_arc_line or "").strip()
        if clean_arc_line and clean_arc_line not in recent_set:
            # Physical consistency sanity: never mention outdoor sunshine indoors or at night
            io_check = (place.indoor_or_outdoor or "outdoor").lower()
            solar_check = (weather.solar_phase or "afternoon").lower()
            if not ((io_check == "indoor" or solar_check in NIGHT_PHASES) and "阳光" in clean_arc_line):
                return clean_arc_line

        io = (place.indoor_or_outdoor or "outdoor").lower()
        solar = (weather.solar_phase or "afternoon").lower()
        w_code = (weather.code or "clear").lower()
        kind = (place.kind or "landmark").lower()
        p_tags = {str(t).strip().lower() for t in personality_tags if str(t).strip()}
        eff_genre = str(
            setting_genre
            or (world_canon.get("setting_genre") if isinstance(world_canon, dict) else "")
            or (world_canon.get("era") if isinstance(world_canon, dict) else "")
            or ""
        ).strip().lower()
        if eff_genre == "futuristic":
            eff_genre = "scifi"

        # Gates 1 & 2: strict place_kind + indoor/outdoor + weather + solar_phase + WorldCanon genre filter
        candidates: list[tuple[int, SliceTemplate]] = []
        for tpl in SLICE_CATALOG:
            if not _is_template_valid(
                tpl,
                place_kind=kind,
                indoor_or_outdoor=io,
                weather_code=w_code,
                solar_phase=solar,
                setting_genre=eff_genre,
            ):
                continue
            # Gate 3: personality_tags & genre affinity scoring
            overlap = len(p_tags & tpl.personality_tags)
            genre_bonus = 6 if (eff_genre and eff_genre in tpl.preferred_genres) else 0
            specificity = 2 if tpl.allowed_weather else 1
            candidates.append((overlap * 3 + genre_bonus + specificity, tpl))

        clean_sched = str(schedule_title or "").strip()[:28]

        def _contextualize(text: str) -> str:
            if clean_sched and clean_sched not in text:
                return f"{clean_sched}间隙，{text}"
            return text

        if not candidates:
            # Safe indoor/outdoor/time-consistent fallback (never mentions outdoor sunshine)
            if io == "indoor":
                if solar in NIGHT_PHASES:
                    return _contextualize(f"{place.name}里灯光柔和，窗外夜色沉静，当地{weather.short_summary()}。")
                return _contextualize(f"{place.name}内安静舒适，透过窗子能感到外面{weather.short_summary()}的气息。")
            if solar in NIGHT_PHASES:
                return _contextualize(f"{place.name}一带晚风轻拂，夜色下街灯安静亮着（{weather.short_summary()}）。")
            return _contextualize(f"漫步在{place.name}附近，此刻当地{weather.short_summary()}。")

        candidates.sort(key=lambda pair: pair[0], reverse=True)
        # Prefer candidates not recently emitted verbatim across consecutive days
        fresh_candidates = [tpl for _, tpl in candidates if _contextualize(tpl.text) not in recent_set and tpl.text not in recent_set]
        if fresh_candidates:
            pool = fresh_candidates[:3]
        else:
            top_score = candidates[0][0]
            pool = [tpl for score, tpl in candidates if score == top_score]
        seed = f"{place.place_id}:{w_code}:{solar}:{now.strftime('%Y-%m-%d-%H')}"
        idx = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:8], 16) % len(pool)
        picked = _contextualize(pool[idx].text)
        if picked in recent_set:
            if io == "indoor":
                return f"在{place.name}安静停驻片刻，当地此刻{weather.short_summary()}。"
            return f"经过{place.name}附近，当地此刻{weather.short_summary()}。"
        return picked

    @staticmethod
    def build_proactive_candidate(
        *,
        role_id: str,
        event_type: str,
        place: PlaceNode,
        weather: WeatherInfo,
        local_time_label: str = "",
        origin_place: PlaceNode | None = None,
        duration_label: str = "",
        now_utc: datetime | None = None,
    ) -> ProactiveCandidate | None:
        """Create a high-resonance ``map.journey`` proactive candidate for rare milestones."""
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expires = now + timedelta(hours=4)
        city = place.city or place.name

        if event_type == "flight_landed":
            from_city = (origin_place.city or origin_place.name) if origin_place else "上一站"
            dur = duration_label or "长途飞行"
            time_part = f"当地 {local_time_label}，" if local_time_label else ""
            return ProactiveCandidate(
                candidate_id=new_id("map_cand"),
                role_id=role_id,
                source_owner="map.journey",
                thought_origin="map_journey_event",
                event_type="flight_landed",
                title=f"跨城抵达 · {place.name}",
                detail=f"从{from_city}直飞{dur}后落地{place.name}，{time_part}{weather.short_summary()}。",
                note="可按角色性格决定是否简短报平安。",
                place_id=place.place_id,
                occurred_at=now.isoformat(timespec="seconds"),
                expires_at=expires.isoformat(timespec="seconds"),
                resonance_score=0.88,
            )

        if event_type == "first_visit":
            return ProactiveCandidate(
                candidate_id=new_id("map_cand"),
                role_id=role_id,
                source_owner="map.journey",
                thought_origin="map_journey_event",
                event_type="first_visit",
                title=f"初次踏足 · {place.name}",
                detail=f"第一次来到{city}的{place.name}，迷雾已点亮，此刻{weather.short_summary()}。",
                note="新地点初见印象，适合自然聊起一句新鲜感。",
                place_id=place.place_id,
                occurred_at=now.isoformat(timespec="seconds"),
                expires_at=expires.isoformat(timespec="seconds"),
                resonance_score=0.82,
            )

        if event_type == "weather_shift":
            return ProactiveCandidate(
                candidate_id=new_id("map_cand"),
                role_id=role_id,
                source_owner="map.journey",
                thought_origin="map_journey_event",
                event_type="weather_shift",
                title=f"天气变化 · {city}转为{weather.condition}",
                detail=f"{place.name}一带刚转为{weather.short_summary()}，氛围一下安静下来。",
                note="仅在天气明显转折时触发，可温和问候。",
                place_id=place.place_id,
                occurred_at=now.isoformat(timespec="seconds"),
                expires_at=expires.isoformat(timespec="seconds"),
                resonance_score=0.76,
            )

        if event_type == "itinerary_departed":
            from_name = origin_place.name if origin_place else "住处"
            return ProactiveCandidate(
                candidate_id=new_id("map_cand"),
                role_id=role_id,
                source_owner="map.journey",
                thought_origin="map_journey_event",
                event_type="itinerary_departed",
                title=f"自主出发 · 前往{place.name}",
                detail=f"刚从{from_name}出发去{place.name}，外面此刻{weather.short_summary()}。",
                note="日常行程自然出发，可按对话节奏决定是否顺口提及。",
                place_id=place.place_id,
                occurred_at=now.isoformat(timespec="seconds"),
                expires_at=expires.isoformat(timespec="seconds"),
                resonance_score=0.74,
            )

        if event_type == "itinerary_arrived":
            time_part = f"当地 {local_time_label}，" if local_time_label else ""
            return ProactiveCandidate(
                candidate_id=new_id("map_cand"),
                role_id=role_id,
                source_owner="map.journey",
                thought_origin="map_journey_event",
                event_type="itinerary_arrived",
                title=f"抵达行程一站 · {place.name}",
                detail=f"顺利来到{place.name}，{time_part}{weather.short_summary()}，准备在这里小坐一会儿。",
                note="自主行程自然到站，适合作为后续闲聊背景或轻声分享。",
                place_id=place.place_id,
                occurred_at=now.isoformat(timespec="seconds"),
                expires_at=expires.isoformat(timespec="seconds"),
                resonance_score=0.78,
            )

        return None
