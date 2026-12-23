"""Structured spatial events from companion native extensions (Plan-A Stage II).

``private_companion`` native extensions emit *structured* presence interactions:

==========  ===============================================  =============================
source      examples                                          spatial effect
==========  ===============================================  =============================
together    watch party, voice call                           living-room sofa, screening
                                                              lighting, ``co_present``
game        gomoku, chess, turtle soup, draw & guess          tea / game table, memory
                                                              capsule on match end
live        Live2D / avatar interaction                       room lighting & mood cue
reality     phone GPS, weather delta, same-city detection     weather-delta care payload,
                                                              ``co_present`` when co-located
==========  ===============================================  =============================

Everything here is driven by enumerated fields (``source`` / ``phase`` / ``activity`` /
numeric weather & coordinates). There is ZERO free-text keyword matching.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .world_models import IndoorSpace, RoomSpec

SPATIAL_SOURCES: frozenset[str] = frozenset({"together", "game", "live", "reality"})
SPATIAL_PHASES: frozenset[str] = frozenset({"start", "update", "end"})

# Phase synonyms emitted by different extension versions (enumerated protocol values).
_PHASE_ALIASES: dict[str, str] = {
    "start": "start",
    "started": "start",
    "begin": "start",
    "join": "start",
    "update": "update",
    "progress": "update",
    "tick": "update",
    "heartbeat": "update",
    "end": "end",
    "ended": "end",
    "finish": "end",
    "finished": "end",
    "stop": "end",
    "stopped": "end",
    "cancel": "end",
    "cancelled": "end",
    "canceled": "end",
    "close": "end",
    "closed": "end",
    "leave": "end",
}

# Enumerated activity ids -> authoritative Chinese display labels
# Covers all 94 WebUI games (62 core + 32 v20) + 13 chat games + together/live/reality enums.
ACTIVITY_LABELS: dict[str, str] = {
    # Native companion extensions
    "watch_party": "一起看",
    "voice_call": "语音通话",
    "video_call": "视频通话",
    "listen_together": "一起听",
    "live2d": "桌面互动",
    "avatar": "桌面互动",
    "gps": "同城共处",
    "weather": "天气关怀",
    # 62 Core WebUI games
    "gomoku": "五子棋",
    "xiangqi": "中国象棋",
    "tictactoe": "井字棋",
    "othello": "黑白棋",
    "connect4": "四子棋",
    "liars_dice": "大话骰",
    "battleship": "海战棋",
    "mastermind": "珠玑妙算",
    "twenty_questions": "20问",
    "fate_roulette": "命运轮盘",
    "ludo": "飞行棋",
    "liars_bar": "骗子酒馆",
    "old_maid": "抽鬼牌",
    "custom_board": "自定义冒险棋",
    "truth_or_dare": "真心话大冒险",
    "hanabi": "烟花协奏",
    "bomb_defusal": "双人拆弹",
    "boss_raid": "秘境共斗",
    "coop_minesweeper": "协力扫雷",
    "codenames_duet": "双人代号",
    "the_mind": "心灵感应",
    "laser_chess": "星镜折射",
    "azul": "琉璃花窗",
    "chain_reaction": "量子链爆",
    "tsuro": "星河航道",
    "peggle": "星辉弹珠",
    "turtle_soup": "海龟汤",
    "pig_dice": "贪心骰子",
    "draw_guess": "你画我猜",
    "blackjack": "二十一点",
    "werewolf": "月影狼人杀",
    "avalon": "阿瓦隆",
    "undercover": "谁是卧底",
    "uno": "霓虹UNO",
    "draw_relay": "灵魂画手传声筒",
    "texas_holdem": "星曜德州扑克",
    "chess": "国际象棋",
    "go": "迷你围棋",
    "hive": "昆虫棋",
    "game_2048": "星穹2048",
    "doudizhu": "斗地主",
    "mahjong": "星穹麻将",
    "splendor": "璀璨宝石",
    "love_letter": "星穹密信",
    "da_vinci_code": "达芬奇密码",
    "exploding_kittens": "超新星炸弹猫",
    "wavelength": "星盘波长",
    "micro_mystery": "迷你搜证推理",
    "planet_merge": "行星大合成",
    "word_connections": "星穹连词",
    "starlight_echo": "星盘回响",
    "starlight_rhythm": "星轨节拍",
    "spire_climb": "星穹爬塔",
    "starlight_auction": "星穹拍卖行",
    "mini_monopoly": "迷你星际大富翁",
    "starlight_settlers": "星海拓荒",
    "auto_battler": "星穹迷你自走棋",
    "starlight_chase": "星海追凶",
    "blokus": "星界拼砖",
    "carcassonne": "星界卡卡颂",
    "starlight_court": "星穹荒诞法庭",
    "mini_trpg": "10回合微跑团",
    # 32 v0.20.0 WebUI games
    "jungle_chess": "斗兽棋",
    "dark_xiangqi": "象棋翻翻棋",
    "luzhanqi": "军棋",
    "chinese_checkers": "中国跳棋",
    "quoridor": "步步为营",
    "mancala": "播棋",
    "dots_boxes": "点格棋",
    "rummikub": "拉密",
    "jaipur": "斋浦尔",
    "lost_cities": "失落的城市",
    "hanamikoji": "花见小路",
    "yahtzee": "快艇骰子",
    "starlight_duel": "星穹双城对决",
    "paodekuai": "跑得快",
    "hearts": "红心大战",
    "sevens": "憋七",
    "six_nimmt": "谁是牛头王",
    "coup": "政变",
    "skull": "骷髅玫瑰",
    "diamant": "星窟探险",
    "tetris_vs": "星穹俄罗斯方块对战",
    "air_hockey": "霓虹空气曲棍球",
    "bubble_bobble": "星晶泡泡龙对决",
    "match3_duel": "星穹三消对战",
    "neon_snake": "光轮贪吃蛇",
    "starlight_zuma": "星轨祖玛",
    "memory_duel": "技能记忆翻牌",
    "handle_idiom": "汉兜成语",
    "nonogram": "星图数织",
    "mirror_escape": "星穹镜像密室",
    "fake_artist": "伪装画家",
    "starlight_dixit": "星穹画语",
    # 13 Chat-native games (7 core + 6 v20)
    "coupon_pouch": "心动扭蛋券包",
    "daily_fortune": "每日奇遇签",
    "fate_dice": "命运骰与剧情卡",
    "secret_capsule": "暗号惊喜胶囊",
    "surprise_box": "双向惊喜盲盒",
    "taboo_trap": "禁词地雷",
    "telepathy_sync": "心灵感应盲答",
    "number_bomb": "数字炸弹",
    "would_you_rather": "灵魂二选一",
    "idiom_relay": "成语接龙/飞花令",
    "story_relay": "一句故事接龙",
    "emoji_charades": "Emoji猜词大作战",
    "daily_quest": "日常心动悬赏",
}

FURNITURE_LABELS: dict[str, str] = {
    "sofa": "客厅沙发",
    "armchair": "单人扶手椅",
    "tv_stand": "客厅影音区",
    "tea_table": "茶几棋桌",
    "coffee_table": "茶几棋桌",
    "game_table": "棋桌",
    "dining_table": "餐桌",
    "desk": "书桌",
}

SAME_CITY_RADIUS_KM = 30.0
NOTABLE_TEMP_DELTA_C = 8.0
MILD_TEMP_DELTA_C = 4.0


@dataclass(frozen=True)
class SpatialProfile:
    """Static spatial intent for one interaction source."""

    room_kinds: tuple[str, ...]
    anchor_furniture: tuple[str, ...]
    lighting: Mapping[str, Any]
    co_present: bool
    chip_prefix: str


SOURCE_PROFILES: dict[str, SpatialProfile] = {
    "together": SpatialProfile(
        room_kinds=("living",),
        anchor_furniture=("sofa", "armchair", "tv_stand", "rug"),
        lighting={"preset": "screening", "brightness": 0.32, "color_temp_k": 2700},
        co_present=True,
        chip_prefix="正在",
    ),
    "game": SpatialProfile(
        room_kinds=("living", "kitchen", "study"),
        anchor_furniture=("tea_table", "coffee_table", "game_table", "dining_table", "desk"),
        lighting={"preset": "focus_warm", "brightness": 0.7, "color_temp_k": 3200},
        co_present=True,
        chip_prefix="对弈中",
    ),
    "live": SpatialProfile(
        room_kinds=(),
        anchor_furniture=(),
        lighting={"preset": "ambient_mood", "brightness": 0.55, "color_temp_k": 3000},
        co_present=False,
        chip_prefix="互动中",
    ),
    "reality": SpatialProfile(
        room_kinds=(),
        anchor_furniture=(),
        lighting={},
        co_present=False,
        chip_prefix="同城共处中",
    ),
}


@dataclass(frozen=True)
class SpatialInteraction:
    """Normalized structured presence interaction."""

    source: str
    phase: str
    activity: str
    display_label: str = ""
    role_id: str = ""
    user_id: str = ""
    session_id: str = ""
    mood: Mapping[str, Any] = field(default_factory=dict)
    result: Mapping[str, Any] = field(default_factory=dict)
    location: Mapping[str, Any] = field(default_factory=dict)
    weather: Mapping[str, Any] = field(default_factory=dict)
    occurred_at: str = ""

    @property
    def profile(self) -> SpatialProfile:
        return SOURCE_PROFILES[self.source]

    @property
    def activity_label(self) -> str:
        # Prefer explicit authoritative Chinese display label when it isn't just echoing the raw slug
        if self.display_label and self.display_label.lower() != self.activity:
            return self.display_label
        return ACTIVITY_LABELS.get(self.activity, self.display_label or self.activity or self.source)

    @property
    def is_active(self) -> bool:
        return self.phase != "end"


def _clean_str(raw: Any, limit: int = 64) -> str:
    return str(raw if raw is not None else "").strip()[:limit]


def _finite(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _mapping(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, Mapping) else {}


def normalize_presence_interaction(event: Mapping[str, Any] | None) -> SpatialInteraction | None:
    """Validate a raw extension event; returns ``None`` for unknown sources/phases."""
    if not isinstance(event, Mapping):
        return None
    source = _clean_str(event.get("source") or event.get("extension"), 16).lower()
    if source not in SPATIAL_SOURCES:
        return None
    if event.get("group_id") or any(event.get(k, "private") != "private" for k in ("scope", "scope_kind")):
        return None
    active = event.get("active")
    if "active" in event and type(active) is not bool:
        return None
    raw_phase = event.get("phase") or event.get("state") or event.get("action")
    phase = _PHASE_ALIASES.get(str(raw_phase or ("end" if active is False else "start")).strip().lower())
    if not phase or (active is not None and active == (phase == "end")):
        return None
    session = str(event.get("session_id") or event.get("match_id") or "").strip()
    if len(session) > 160 or any(len(str(event.get(k) or "")) > 120 for k in ("role_id", "user_id")):
        return None
    activity = _clean_str(
        event.get("activity") or event.get("game_type") or event.get("kind") or event.get("game") or event.get("activity_type") or "",
        32,
    ).lower()
    raw_display = event.get("activity_label") or event.get("game_label") or event.get("game_title") or ""
    display_label = " ".join(
        "".join(ch for ch in str(raw_display) if ch >= " " and ch != "\x7f").split()
    )[:32]
    return SpatialInteraction(
        source=source,
        phase=phase,
        activity=activity,
        display_label=display_label,
        role_id=_clean_str(event.get("role_id"), 128),
        user_id=_clean_str(event.get("user_id"), 128),
        session_id=session,
        mood=_mapping(event.get("mood")),
        result=_mapping(event.get("result")),
        location=_mapping(event.get("location")),
        weather=_mapping(event.get("weather")),
        occurred_at=str(event.get("occurred_at") or event.get("observed_at") or event.get("at") or "").strip()
        or datetime.now(timezone.utc).isoformat(),
    )


def _room_furniture_types(room: RoomSpec) -> set[str]:
    return {str(f.get("type") or f.get("kind") or "").strip().lower() for f in room.furniture if isinstance(f, Mapping)}


def resolve_spatial_room(
    profile: SpatialProfile,
    spaces: Sequence[IndoorSpace],
) -> tuple[IndoorSpace, RoomSpec, str] | None:
    """Pick the room (and anchor furniture type) best matching a source profile.

    Ranking: rooms holding a preferred anchor furniture (earlier = better), then rooms
    whose structured ``kind`` is a preferred room kind.
    """
    if not profile.room_kinds and not profile.anchor_furniture:
        return None
    best: tuple[int, IndoorSpace, RoomSpec, str] | None = None
    for space in spaces:
        for room in space.rooms:
            ftypes = _room_furniture_types(room)
            score = 0
            anchor = ""
            for rank, ftype in enumerate(profile.anchor_furniture):
                if ftype in ftypes:
                    score = 100 - rank * 10
                    anchor = ftype
                    break
            kind = str(room.kind or "").strip().lower()
            if kind in profile.room_kinds:
                score += 40 - profile.room_kinds.index(kind) * 10
            if score and (best is None or score > best[0]):
                best = (score, space, room, anchor)
    if best is None:
        return None
    return best[1], best[2], best[3]


def compute_weather_delta_care(
    *,
    user_weather: Mapping[str, Any] | None,
    role_weather: Mapping[str, Any] | None,
    user_city: str = "",
    role_city: str = "",
    distance_km: float | None = None,
) -> dict[str, Any]:
    """Structured user-vs-role weather delta care payload (numeric thresholds only)."""
    uw = _mapping(user_weather)
    rw = _mapping(role_weather)
    u_temp = _finite(uw.get("temperature_c", uw.get("temp_c")))
    r_temp = _finite(rw.get("temperature_c", rw.get("temp_c")))
    delta = round(u_temp - r_temp, 1) if u_temp is not None and r_temp is not None else None
    same_city = bool(
        (distance_km is not None and distance_km <= SAME_CITY_RADIUS_KM)
        or (user_city and role_city and user_city.strip().lower() == role_city.strip().lower())
    )
    u_code = _clean_str(uw.get("code"), 24).lower()
    r_code = _clean_str(rw.get("code"), 24).lower()
    abs_delta = abs(delta) if delta is not None else 0.0
    if abs_delta >= NOTABLE_TEMP_DELTA_C:
        level = "notable"
    elif abs_delta >= MILD_TEMP_DELTA_C or (u_code and r_code and u_code != r_code):
        level = "mild"
    else:
        level = "none"
    u_label = _clean_str(uw.get("condition") or uw.get("label"), 24)
    r_label = _clean_str(rw.get("condition") or rw.get("label"), 24)
    clean_u_city = _clean_str(user_city, 40)
    clean_r_city = _clean_str(role_city, 40)
    if delta is not None and abs_delta >= 0.5:
        sign = "+" if delta > 0 else ""
        delta_label = f"温差 {sign}{delta:.1f}°C"
    elif same_city and u_label:
        delta_label = u_label
    elif same_city and (clean_u_city or clean_r_city):
        delta_label = f"同在{clean_u_city or clean_r_city}"
    else:
        delta_label = ""
    if level == "notable" and delta is not None:
        care_tip = f"两地温差 {abs_delta:.1f}°C，注意增减衣物"
    elif same_city and delta_label:
        care_tip = f"同城共处中 · {delta_label}"
    elif same_city:
        care_tip = "同城共处中"
    else:
        care_tip = delta_label
    return {
        "same_city": same_city,
        "distance_km": round(distance_km, 1) if distance_km is not None else None,
        "user_city": clean_u_city,
        "role_city": clean_r_city,
        "user_temperature_c": u_temp,
        "role_temperature_c": r_temp,
        "delta_temperature_c": delta,
        "user_weather_code": u_code,
        "role_weather_code": r_code,
        "user_weather_label": u_label,
        "role_weather_label": r_label,
        "care_level": level,
        "warmer_side": ("user" if delta > 0 else "role" if delta < 0 else "") if delta is not None else "",
        "delta_label": delta_label,
        "care_tip": care_tip,
    }


def build_spatial_activity(
    interaction: SpatialInteraction,
    *,
    room: RoomSpec | None = None,
    place_id: str = "",
    anchor: str = "",
    co_present: bool | None = None,
    weather_care: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Frontend-facing ``spatial_activity`` payload (structured chip, zero text parsing)."""
    profile = interaction.profile
    eff_co_present = profile.co_present if co_present is None else bool(co_present)
    room_name = room.name if room is not None else ""
    furniture_label = FURNITURE_LABELS.get(anchor, "")
    if interaction.source == "together":
        head = "语音通话中" if interaction.activity in ("voice_call", "call") else f"正在{interaction.activity_label}"
    elif interaction.source == "game":
        head = f"对弈中 · {interaction.activity_label}" if interaction.activity else profile.chip_prefix
    elif interaction.source == "reality":
        head = profile.chip_prefix if eff_co_present else "天气关怀"
    else:
        head = profile.chip_prefix
    spot = furniture_label or room_name
    chip = f"{head} · {spot}" if (spot and spot not in head) else head

    delta_label = ""
    if weather_care:
        dt = weather_care.get("delta_temperature_c")
        if isinstance(dt, (int, float)) and abs(dt) >= 0.5:
            sign = "+" if dt > 0 else ""
            delta_label = f"温差 {sign}{dt:.1f}°C"
        elif weather_care.get("same_city"):
            city = str(weather_care.get("user_city") or weather_care.get("role_city") or "").strip()
            delta_label = f"同在{city}" if city else "同城"

    return {
        "active": interaction.is_active,
        "source": interaction.source,
        "extension": interaction.source,
        "phase": interaction.phase,
        "kind": interaction.activity,
        "activity": interaction.activity,
        "activity_label": interaction.activity_label,
        "game_name": interaction.activity_label if interaction.source == "game" else "",
        "label": head,
        "session_id": interaction.session_id,
        "co_present": eff_co_present,
        "place_id": _clean_str(place_id, 96),
        "room_id": room.room_id if room is not None else "",
        "room_name": room_name,
        "anchor_furniture": anchor,
        "furniture_label": furniture_label,
        "lighting": dict(profile.lighting) if room and interaction.is_active else {},
        "chip_label": chip,
        "weather_delta_label": delta_label,
        "weather_care": dict(weather_care) if weather_care else None,
        "updated_at": interaction.occurred_at,
    }


def build_match_capsule(interaction: SpatialInteraction) -> tuple[str, str, dict[str, Any]] | None:
    """Title/content/meta of a mini memory capsule for a finished ``game`` match."""
    if interaction.source != "game" or interaction.phase != "end":
        return None
    result = interaction.result
    outcome = _clean_str(result.get("outcome") or result.get("winner"), 16).lower()
    outcome_label = {"user": "你赢了", "role": "我赢了", "draw": "握手言和", "win": "赢了", "lose": "输了"}.get(outcome, "")
    moves = _finite(result.get("moves") or result.get("rounds"))
    title = f"{interaction.activity_label}对局"
    parts = [title]
    if outcome_label:
        parts.append(outcome_label)
    if moves is not None and moves > 0:
        parts.append(f"共 {int(moves)} 手")
    content = "，".join(parts)
    meta = {
        "source": "game",
        "activity": interaction.activity,
        "outcome": outcome,
        "moves": int(moves) if moves is not None else None,
    }
    return title, content, meta
