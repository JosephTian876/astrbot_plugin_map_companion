"""Universal 3-5 day serialized micro-story arc engine (1-shot low-token LLM + bilingual dedup fallback).

Generates coherent multi-day daily life arcs grounded in:
- Role persona & Soul profile (``role_name``, ``persona_text``, ``bot_profile``)
- Recent shared memories & geo capsules (from ``memory_companion`` / local ``place_memories``)
- World canon & strictly deduplicated real ``PlaceNode`` entries (``Day 1 != Day 2``!)
- Today's real companion schedule, last dream, mood & time-of-day (``night_whisper`` late-night reflection)

Budget discipline:
- Generates a complete 3-5 day arc in **1 single compact JSON LLM call** (~600 in / ~350 out tokens)
  cached in SQLite for the full arc duration (0 tokens on refreshes / SSE ticks / chapter switches).
- Degrades gracefully to a bilingual, cross-chapter POI-deduplicated offline template engine whenever
  offline, unconfigured, or timed out. Zero personal lore hardcoded anywhere.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .world_models import PlaceNode, WeatherInfo, World, new_id, utc_now_iso


@dataclass(frozen=True)
class StoryChapterSpec:
    day_index: int
    title: str
    beat_summary: str
    preferred_kinds: tuple[str, ...]
    scene_art_cue: str
    ambient_templates: tuple[str, ...]
    night_whisper: str = ""


@dataclass(frozen=True)
class StoryArcTemplate:
    template_id: str
    theme: str
    theme_tag: str
    title: str
    total_days: int
    match_tags: frozenset[str]
    match_kinds: frozenset[str]
    match_keywords: tuple[str, ...]
    chapters: tuple[StoryChapterSpec, ...]


STORY_ARC_TEMPLATES: tuple[StoryArcTemplate, ...] = (
    StoryArcTemplate(
        template_id="chamber_concert_prep",
        theme="music",
        theme_tag="练琴与演出筹备",
        title="室内乐演出筹备周",
        total_days=4,
        match_tags=frozenset({"music", "concert", "piano", "violin", "classical", "orchestra", "opera", "recital"}),
        match_kinds=frozenset({"concert_hall", "studio"}),
        match_keywords=("音乐", "钢琴", "肖邦", "乐谱", "歌剧", "交响", "琴房", "演奏", "排练", "小提琴", "大提琴", "室内乐", "音乐厅", "巡演", "concert", "piano", "opera", "symphony", "recital"),
        chapters=(
            StoryChapterSpec(
                day_index=1,
                title="寻谱与选曲",
                beat_summary="在旧乐谱店和常去角落翻找室内乐分谱，敲定这周要细磨的乐章。",
                preferred_kinds=("bookstore", "cafe", "library", "home"),
                scene_art_cue="sheet music notebook on warm wooden desk, quiet afternoon light",
                ambient_templates=(
                    "在{place}翻开刚抄好的总谱，铅笔在弱起小节旁落下几道轻痕，{weather_cue}。",
                    "{place}安静得能听见纸页翻动声，刚把这周要练的乐句重新标了一遍，{weather_cue}。",
                ),
                night_whisper="夜深了，刚勾完记号的乐谱还摊在桌灯下，等天亮再从第一段慢板顺起。",
            ),
            StoryChapterSpec(
                day_index=2,
                title="调音与慢练",
                beat_summary="仔细校准音准与触键呼吸，把最容易赶拍的过渡段拆开反复慢练。",
                preferred_kinds=("home", "studio", "concert_hall"),
                scene_art_cue="quiet rehearsal room with instrument stand, warm lamp glow",
                ambient_templates=(
                    "{place}的琴凳边放着节拍器，刚刚把慢板呼吸顺过三遍，指尖还留着微温，{weather_cue}。",
                    "在{place}反复校准那段连音的强弱起伏，屋里回声柔和而干净，{weather_cue}。",
                ),
                night_whisper="凌晨屋里很静，琴键盖已经轻轻合上，心里还在默数刚才那段连音的呼吸。",
            ),
            StoryChapterSpec(
                day_index=3,
                title="厅堂联排",
                beat_summary="来到音乐厅试音彩排，感受穹顶混响与灯光落下来的节奏。",
                preferred_kinds=("concert_hall", "landmark", "studio"),
                scene_art_cue="warm concert hall rehearsal stage, soft golden acoustic lights",
                ambient_templates=(
                    "走进{place}试完第一轮声场，空旷坐席间的余韵比想象里更温柔，{weather_cue}。",
                    "刚在{place}和伙伴对完终乐章的气口，舞台顶灯暖得像薄暮，{weather_cue}。",
                ),
                night_whisper="今晚把排练记下的声场细节收进笔记本，歇够了明天再上台把尾声收圆。",
            ),
            StoryChapterSpec(
                day_index=4,
                title="夜场安可与散场",
                beat_summary="演出圆满落幕，走回熟悉街角喝一杯温热的饮品写下这一周的散场手记。",
                preferred_kinds=("cafe", "park", "home", "concert_hall"),
                scene_art_cue="post-concert quiet evening table with warm cup and programme booklet",
                ambient_templates=(
                    "演出余韵还轻轻停在耳畔，在{place}翻着节目单歇一口气，心里松快又满足，{weather_cue}。",
                    "把安可曲的尾音收进今晚的记事本里，{place}的灯色正柔和，{weather_cue}。",
                ),
                night_whisper="节目单夹进书签里了，这一周紧绷的弦总算松下来，安稳睡个好觉。",
            ),
        ),
    ),
    StoryArcTemplate(
        template_id="atelier_seasonal_sketch",
        theme="atelier",
        theme_tag="画室季候速写",
        title="画室季候速写辑",
        total_days=4,
        match_tags=frozenset({"art", "atelier", "painting", "sketch", "gallery", "creative"}),
        match_kinds=frozenset({"atelier", "gallery", "museum", "studio"}),
        match_keywords=("画室", "速写", "水彩", "油画", "美术馆", "画廊", "插画", "颜料", "素描", "atelier", "gallery", "painting", "sketch"),
        chapters=(
            StoryChapterSpec(
                day_index=1,
                title="街角采风",
                beat_summary="带着巴掌大的水彩本出门收集这一季屋檐与树影的颜色。",
                preferred_kinds=("park", "landmark", "cafe", "coastal"),
                scene_art_cue="open watercolor sketchbook beside coffee cup, natural window daylight",
                ambient_templates=(
                    "在{place}支起小速写本记下此刻天色，颜料盒里刚调出喜欢的灰蓝，{weather_cue}。",
                    "沿着{place}边走边画下几笔建筑剪影，纸页还带着微凉的空气，{weather_cue}。",
                ),
                night_whisper="睡前把白天挑出的几张色卡夹进本子，明早顺着窗光再试一遍底色。",
            ),
            StoryChapterSpec(
                day_index=2,
                title="试色与构图",
                beat_summary="回到画案前比对冷暖色调，为这一周的主题画铺开底色。",
                preferred_kinds=("studio", "atelier", "home"),
                scene_art_cue="warm sunlit art desk with brushes, ceramic palette and framed drafts",
                ambient_templates=(
                    "在{place}把草图重新铺开定好远近光影，笔洗里的水泛着淡淡暖色，{weather_cue}。",
                    "{place}的桌面上摊着几张试色卡，刚挑出最贴近今天天光的那一格，{weather_cue}。",
                ),
                night_whisper="画架盖上防尘布了，夜色下颜料干得慢，刚好留给明天清晨添高光。",
            ),
            StoryChapterSpec(
                day_index=3,
                title="细笔收尾",
                beat_summary="添上窗框高光与人物背影，画面终于有了安静呼吸的质感。",
                preferred_kinds=("gallery", "museum", "atelier", "home"),
                scene_art_cue="finished botanical illustration drying on wooden easel in soft glow",
                ambient_templates=(
                    "替画纸角落落上最后一笔亮色，{place}里安静得只剩画笔轻擦纸面，{weather_cue}。",
                    "在{place}退后两步端详刚干透的画面，光影层次比预想的更柔和，{weather_cue}。",
                ),
                night_whisper="桌灯映着刚干透的画边，心里已经想好明天配哪一只浅木框。",
            ),
            StoryChapterSpec(
                day_index=4,
                title="装裱与留念",
                beat_summary="挑一只温润木框装好作品，把这张季候明信片收进旅途画册。",
                preferred_kinds=("cafe", "bookstore", "home", "gallery"),
                scene_art_cue="framed postcard illustration on cozy wooden table with wax seal",
                ambient_templates=(
                    "把这周画好的小幅水彩装进浅木框，在{place}配上一行日期签注，{weather_cue}。",
                    "这一辑速写终于收官，坐在{place}慢慢翻看前几天的草稿，{weather_cue}。",
                ),
                night_whisper="装好框的画立在床头柜旁，今晚安心休息，下周再收集新的季节颜色。",
            ),
        ),
    ),
    StoryArcTemplate(
        template_id="coastal_tide_letters",
        theme="coastal",
        theme_tag="水岸听潮手记",
        title="海风与灯塔四日手记",
        total_days=4,
        match_tags=frozenset({"coastal", "sea", "ocean", "harbor", "cottage", "lakeside"}),
        match_kinds=frozenset({"coastal", "cottage", "park"}),
        match_keywords=("海风", "海边", "灯塔", "海港", "海岸", "湖畔", "潮汐", "码头", "coastal", "harbor", "lighthouse", "lakeside"),
        chapters=(
            StoryChapterSpec(
                day_index=1,
                title="清晨听潮",
                beat_summary="趁游人未多沿着水岸慢慢走一圈，记下潮水与风向。",
                preferred_kinds=("coastal", "park", "landmark"),
                scene_art_cue="calm waterfront promenade in soft morning mist",
                ambient_templates=(
                    "在{place}听见潮声一下一下轻拍岸阶，风里带着清润的盐汽，{weather_cue}。",
                    "沿着{place}的水岸慢慢散步，远处的白帆在淡光里轻轻晃动，{weather_cue}。",
                ),
                night_whisper="夜里远处潮声隔着窗玻璃显得很轻，明早再趁微凉去水边走走。",
            ),
            StoryChapterSpec(
                day_index=2,
                title="旧书与海图",
                beat_summary="在暖意融融的小店挑几张复古海图明信片，打算挑最喜欢的一张寄出去。",
                preferred_kinds=("bookstore", "cafe", "teahouse", "home"),
                scene_art_cue="cozy seaside bookstore table with vintage maps and fountain pen",
                ambient_templates=(
                    "在{place}挑到几张压纹很细的明信片，落笔写下今天见到的海色，{weather_cue}。",
                    "{place}的木桌边摆着一杯热饮，翻到一册旧航海日志舍不得合上，{weather_cue}。",
                ),
                night_whisper="刚写好半张明信片压在镇纸下，留着明天日落时把最后一句补齐。",
            ),
            StoryChapterSpec(
                day_index=3,
                title="落日茶会",
                beat_summary="赶在黄昏前找一处高窗或露台看光线缓缓沉入水面。",
                preferred_kinds=("cottage", "cafe", "coastal", "home"),
                scene_art_cue="warm dusk window overlooking water with teacup steam",
                ambient_templates=(
                    "坐在{place}窗边看天际线一点点染成暖橘，杯中热气轻袅，{weather_cue}。",
                    "{place}这一刻光线刚好斜落在桌布上，静静看着远天变暗也很惬意，{weather_cue}。",
                ),
                night_whisper="暮色早就沉下去了，茶杯温热散尽前刚好把今晚的晚风记下来。",
            ),
            StoryChapterSpec(
                day_index=4,
                title="寄出这一周",
                beat_summary="把四天拾到的贝壳色记忆整理好，封存成这一季的旅途折页。",
                preferred_kinds=("home", "landmark", "cafe"),
                scene_art_cue="handwritten travel journal with pressed leaf and warm desk lamp",
                ambient_templates=(
                    "在{place}把这几天的所见所想写完最后一页，心绪像退潮后的水面一样澄明，{weather_cue}。",
                    "合上这周的手记本，{place}窗外光影安稳，准备开启下一段小旅程，{weather_cue}。",
                ),
                night_whisper="这四天的手记都封进信封里了，夜风正好，安心睡一觉。",
            ),
        ),
    ),
    StoryArcTemplate(
        template_id="campus_reading_notes",
        theme="campus",
        theme_tag="旧馆觅卷笔记",
        title="旧馆觅卷三日笔记",
        total_days=3,
        match_tags=frozenset({"campus", "study", "reading", "library", "university", "academy"}),
        match_kinds=frozenset({"library", "bookstore", "campus"}),
        match_keywords=("图书馆", "学院", "大学", "书院", "校园", "读书", "旧书", "书店", "library", "campus", "university", "academy"),
        chapters=(
            StoryChapterSpec(
                day_index=1,
                title="书架拾遗",
                beat_summary="在安静的木质长桌旁找到几册心仪已久的旧版读物。",
                preferred_kinds=("library", "bookstore", "campus"),
                scene_art_cue="quiet library wooden desk with stack of books and soft lamp",
                ambient_templates=(
                    "在{place}靠窗的木桌坐下，刚翻到一页写满批注的旧章节，{weather_cue}。",
                    "{place}里只听见轻缓的翻页声，阳光或灯光落在书脊上格外安静，{weather_cue}。",
                ),
                night_whisper="书签夹在刚读完的那一页，夜深了先合卷休息，明天再接着翻。",
            ),
            StoryChapterSpec(
                day_index=2,
                title="午后摘录",
                beat_summary="换到常去的温暖角落整理读书卡片，顺手记下想分享给你的句子。",
                preferred_kinds=("cafe", "teahouse", "home", "library"),
                scene_art_cue="warm cafe corner with notebook, fountain pen and latte",
                ambient_templates=(
                    "在{place}把昨天读到的好句子抄进随身卡片，字迹慢悠悠铺开，{weather_cue}。",
                    "点了一杯温热的饮品坐在{place}整理笔记，思绪清晰又松弛，{weather_cue}。",
                ),
                night_whisper="夜里把挑出来的几张读书卡片码齐在桌角，回头见面时念给你听。",
            ),
            StoryChapterSpec(
                day_index=3,
                title="庭院合卷",
                beat_summary="读完最后一章出门散步透透气，把这份平静带回住处。",
                preferred_kinds=("park", "courtyard", "home", "campus"),
                scene_art_cue="peaceful courtyard bench with closed hardcover book at golden hour",
                ambient_templates=(
                    "终于合上这周的最后一章，在{place}慢慢散了会儿步觉得神清气爽，{weather_cue}。",
                    "带着满页摘录回到{place}，心里装着不少想回头跟你慢慢聊的小发现，{weather_cue}。",
                ),
                night_whisper="整本书终于读完合上了，灯下很静，把余韵留进今晚的梦里。",
            ),
        ),
    ),
    StoryArcTemplate(
        template_id="neighborhood_slow_days",
        theme="daily",
        theme_tag="街角日常拾光",
        title="城市慢生活四日拾光",
        total_days=4,
        match_tags=frozenset({"cozy", "modern", "urban", "quiet", "courtyard"}),
        match_kinds=frozenset({"home", "cafe", "bookstore", "park", "teahouse"}),
        match_keywords=("街角", "慢生活", "日常", "社区", "散步", "咖啡", "neighborhood", "cozy", "urban"),
        chapters=(
            StoryChapterSpec(
                day_index=1,
                title="换一种路线出门",
                beat_summary="特意绕过平时最熟的路口，去看看街角小店换上的新季橱窗。",
                preferred_kinds=("bookstore", "park", "landmark", "cafe"),
                scene_art_cue="quiet neighborhood corner storefront in soft natural daylight",
                ambient_templates=(
                    "今天特意绕路经过{place}，街景细节比平时留心看时更耐人寻味，{weather_cue}。",
                    "在{place}短暂停留了一会儿，顺手记下沿途偶遇的暖色光影，{weather_cue}。",
                ),
                night_whisper="夜色沉下来了，记在心里的新路线等天亮精神足了再慢慢去逛。",
            ),
            StoryChapterSpec(
                day_index=2,
                title="慢煮一杯热饮",
                beat_summary="挑一个安静靠窗位歇手放空，听着室内低语整理这周的小计划。",
                preferred_kinds=("cafe", "teahouse", "home"),
                scene_art_cue="cozy window seat with steaming ceramic mug and quiet notebook",
                ambient_templates=(
                    "在{place}选了最安静的靠窗位置，手心捧着温热杯壁慢慢放空，{weather_cue}。",
                    "{place}里浮动着柔和的烘焙与木头香气，正好适合写几行近况随笔，{weather_cue}。",
                ),
                night_whisper="夜里屋里暖烘烘的，泡过的杯子已经洗好倒扣，早点歇下吧。",
            ),
            StoryChapterSpec(
                day_index=3,
                title="寻一处新风景",
                beat_summary="去拜访地图上惦记着的地标，拍下一张属于此刻光线的小留影。",
                preferred_kinds=("landmark", "park", "museum", "gallery", "studio"),
                scene_art_cue="scenic city landmark overlook with gentle atmospheric depth",
                ambient_templates=(
                    "特地来{place}走了一遭，这里的天光和轮廓很值得存进画册，{weather_cue}。",
                    "站在{place}把眼前的景色细细看了一遍，想着回头也能给你指指这个角落，{weather_cue}。",
                ),
                night_whisper="地图上圈出来的那个角落记着呢，等明天光线合适再好好留张影。",
            ),
            StoryChapterSpec(
                day_index=4,
                title="灯火归途",
                beat_summary="带着一周积攒的小确幸回到住处，点亮桌灯把回忆妥帖收好。",
                preferred_kinds=("home", "cottage", "hotel", "dorm"),
                scene_art_cue="warm cozy apartment interior with desk lamp lit at evening",
                ambient_templates=(
                    "回到{place}点亮熟悉的暖灯，把这几天的见闻一一收进小本子，{weather_cue}。",
                    "这一周的小故事在{place}画上温柔句点，屋里暖意融融，{weather_cue}。",
                ),
                night_whisper="桌灯调暗了，这一周的小确幸都妥帖收进本子里，晚安。",
            ),
        ),
    ),
)

_TEMPLATES_BY_ID: dict[str, StoryArcTemplate] = {t.template_id: t for t in STORY_ARC_TEMPLATES}


def _clean_text(value: Any, limit: int = 120) -> str:
    return " ".join(str(value or "").replace("\x00", " ").split()).strip()[:limit]


def _select_template(
    world: World,
    places: Sequence[PlaceNode],
    *,
    exclude_template_id: str = "",
    persona_text: str = "",
    schedule_titles: Sequence[str] = (),
) -> StoryArcTemplate:
    tags = {str(t).strip().lower() for t in (world.tags or []) if str(t).strip()}
    canon = world.world_canon if isinstance(world.world_canon, Mapping) else {}
    for k in ("setting_genre", "era", "aesthetic"):
        v = str(canon.get(k) or "").strip().lower()
        if v:
            tags.add(v)
    place_kinds = {str(p.kind or "").strip().lower() for p in places if p.kind}

    # Bilingual grounding corpus (world name, tags, canon, places, persona & schedule titles)
    corpus_parts = [
        str(getattr(world, "name", "") or ""),
        str(getattr(world, "description", "") or getattr(world, "summary", "") or getattr(world, "subtitle", "") or ""),
        " ".join(str(t) for t in (world.tags or [])),
        " ".join(str(v) for v in canon.values() if isinstance(v, str)),
        " ".join(f"{getattr(p, 'name', '')} {getattr(p, 'summary', '')}" for p in places[:16]),
        str(persona_text or "")[:400],
        " ".join(str(s) for s in schedule_titles[:8]),
    ]
    corpus = " ".join(corpus_parts).lower()

    scored: list[tuple[int, int, StoryArcTemplate]] = []
    for idx, tpl in enumerate(STORY_ARC_TEMPLATES):
        kw_hits = sum(1 for kw in tpl.match_keywords if kw in corpus)
        if tpl.template_id == "neighborhood_slow_days":
            # Generic urban/daily fallback: modest score so any domain-specific persona/place/schedule wins cleanly
            score = min(len(tags & tpl.match_tags), 2) + min(len(place_kinds & tpl.match_kinds), 2) + min(kw_hits, 2)
        else:
            score = (
                len(tags & tpl.match_tags) * 5
                + len(place_kinds & tpl.match_kinds) * 4
                + min(kw_hits, 6) * 6
            )
        if exclude_template_id and tpl.template_id == exclude_template_id:
            score -= 8
        scored.append((score, -idx, tpl))
    scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    return scored[0][2]


def _pick_place_for_chapter(
    spec: StoryChapterSpec,
    places: Sequence[PlaceNode],
    *,
    fallback_place: PlaceNode | None = None,
    used_place_ids: set[str] | None = None,
    prev_place_id: str = "",
) -> PlaceNode | None:
    """Pick a real place for a chapter while strictly deduplicating POIs across chapters."""
    if not places:
        return fallback_place
    used = used_place_ids if used_place_ids is not None else set()

    # Pass 1: preferred kind AND not yet used in this arc
    for kind in spec.preferred_kinds:
        for p in places:
            if str(p.kind or "").strip().lower() == kind and p.place_id not in used:
                return p

    # Pass 2: ANY unused real place in the world (guarantees Day 1 != Day 2 when >= 2 places exist!)
    for p in places:
        if p.place_id not in used:
            return p

    # Pass 3: all places exhausted (len(places) < len(chapters)): prefer preferred kind != prev_place_id
    for kind in spec.preferred_kinds:
        for p in places:
            if str(p.kind or "").strip().lower() == kind and p.place_id != prev_place_id:
                return p
    for p in places:
        if p.place_id != prev_place_id:
            return p

    return fallback_place or places[0]


def _weather_phrase(weather: WeatherInfo | Mapping[str, Any] | None, *, indoor: bool) -> str:
    if weather is None:
        return "四周一片安稳"
    if isinstance(weather, Mapping):
        cond = str(weather.get("condition") or "").strip()
        solar = str(weather.get("solar_phase") or "").strip().lower()
        temp = weather.get("temperature_c")
    else:
        cond = str(weather.condition or "").strip()
        solar = str(weather.solar_phase or "").strip().lower()
        temp = weather.temperature_c
    temp_str = f" {round(float(temp))}°C" if isinstance(temp, (int, float)) else ""
    if indoor:
        if solar in ("night", "dusk", "blue_hour"):
            return f"窗外夜色沉静（{cond}{temp_str}）" if cond else "窗外夜色沉静"
        return f"窗外此刻{cond}{temp_str}" if cond else "窗外天光柔和"
    if solar in ("night", "dusk", "blue_hour"):
        return f"晚风轻拂，此刻{cond}{temp_str}" if cond else "晚风轻拂"
    return f"此刻{cond}{temp_str}" if cond else "微风和煦"


def create_story_arc_state(
    world: World,
    places: Sequence[PlaceNode],
    *,
    now_utc: datetime | None = None,
    previous_template_id: str = "",
    persona_text: str = "",
    schedule_titles: Sequence[str] = (),
) -> dict[str, Any]:
    """Instantiate a new 3-5 day micro-story arc bound to strictly deduplicated real places."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tpl = _select_template(
        world,
        places,
        exclude_template_id=previous_template_id,
        persona_text=persona_text,
        schedule_titles=schedule_titles,
    )
    home_place = next((p for p in places if p.kind == "home" or p.fog_state == "home"), places[0] if places else None)
    chapters_out: list[dict[str, Any]] = []
    used_place_ids: set[str] = set()
    prev_place_id = ""
    for idx, ch in enumerate(tpl.chapters):
        target = _pick_place_for_chapter(
            ch,
            places,
            fallback_place=home_place,
            used_place_ids=used_place_ids,
            prev_place_id=prev_place_id,
        )
        if target is not None:
            used_place_ids.add(target.place_id)
            prev_place_id = target.place_id
        chapters_out.append(
            {
                "chapter_index": idx,
                "day_index": ch.day_index,
                "title": ch.title,
                "beat_summary": ch.beat_summary,
                "night_whisper": ch.night_whisper or ch.beat_summary,
                "place_id": target.place_id if target else "",
                "place_name": target.name if target else "",
                "scene_art_cue": ch.scene_art_cue,
                "completed": False,
            }
        )
    today = now.strftime("%Y-%m-%d")
    return {
        "arc_id": new_id("arc"),
        "template_id": tpl.template_id,
        "theme": tpl.theme,
        "theme_tag": tpl.theme_tag,
        "title": tpl.title,
        "grounding_source": "template_fallback",
        "world_id": world.world_id,
        "role_id": world.role_id,
        "started_at": now.isoformat(timespec="seconds"),
        "started_day": today,
        "last_advanced_day": today,
        "total_days": tpl.total_days,
        "current_chapter_index": 0,
        "chapters": chapters_out,
        "completed": False,
        "updated_at": now.isoformat(timespec="seconds"),
    }


# --------------------------------------------------------- 1-Shot Low-Token LLM Story Arc Engine
_STORY_ARC_SYSTEM_PROMPT = (
    "你是陪伴地图的日常微剧情策划器。请结合给定角色人设、近期记忆、世界观、今日真实日程与真实地点，"
    "一次性构思一段连贯温柔的 4 天生活微故事弧（每幕自然贴合角色性格与当下生活，严禁捏造未提供的宠物/人物/设定）。\n"
    "硬性约束：\n"
    "1. 严格仅输出 1 个合法 JSON 对象，不要 Markdown 解释文字。\n"
    "2. chapters 长度 3~4 幕，day_index 从 1 递增。\n"
    "3. 每幕 place_id 必须严格从给定地点清单的 id 中选择，且不同天必须尽量选择不同地点（相邻两天严禁重复同一 place_id）。\n"
    "4. title 4~9字，beat_summary 20~46字（自然白昼日常），night_whisper 18~38字（深夜/睡前轻声书签，不写大白天出门逛街），"
    "scene_art_cue 为 <=14 词的英文画面提示。\n"
    'JSON 格式：{"title":"总标题(6~12字)","theme_tag":"主题(2~6字)","chapters":[{"day_index":1,"title":"...","beat_summary":"...","place_id":"...","night_whisper":"...","scene_art_cue":"..."}]}'
)


def build_story_arc_llm_prompts(
    *,
    world: World,
    places: Sequence[PlaceNode],
    role_name: str = "",
    persona_text: str = "",
    bot_profile: str = "",
    memory_snippets: Sequence[str] = (),
    today_schedule: Sequence[Mapping[str, Any]] = (),
    last_dream: Mapping[str, Any] | None = None,
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    role_mood: str = "",
    previous_title: str = "",
) -> tuple[str, str]:
    """Build a compact (~600 input tokens) 1-shot grounding prompt for LLM story arc generation."""
    canon = world.world_canon if isinstance(world.world_canon, Mapping) else {}
    lines: list[str] = []
    eff_role = _clean_text(role_name or world.role_name or "伙伴", 32)
    lines.append(f"角色：{eff_role}")
    clean_persona = _clean_text(persona_text, 200)
    if clean_persona:
        lines.append(f"人设：{clean_persona}")
    clean_bp = _clean_text(bot_profile, 110)
    if clean_bp:
        lines.append(f"角色近况画像：{clean_bp}")

    canon_bits = [
        f"{k}={_clean_text(v, 36)}"
        for k, v in canon.items()
        if k in ("setting_genre", "era", "aesthetic", "ambient_tone", "world_notes") and isinstance(v, str) and v.strip()
    ]
    pets = canon.get("pets") if isinstance(canon.get("pets"), list) else []
    if not pets:
        canon_bits.append("无宠物")
    world_tags = "、".join(_clean_text(t, 20) for t in (world.tags or [])[:6] if str(t).strip())
    lines.append(
        f"世界：{_clean_text(world.name, 48)}"
        + (f"（标签：{world_tags}）" if world_tags else "")
        + (f"；设定：{', '.join(canon_bits)}" if canon_bits else "")
    )

    if weather is not None:
        cond = weather.get("condition", "") if isinstance(weather, Mapping) else getattr(weather, "condition", "")
        temp = weather.get("temperature_c") if isinstance(weather, Mapping) else getattr(weather, "temperature_c", None)
        w_str = f"{_clean_text(cond, 24)} {round(float(temp))}°C" if isinstance(temp, (int, float)) else _clean_text(cond, 24)
        if w_str:
            lines.append(f"当前天气：{w_str}" + (f"；心情：{_clean_text(role_mood, 20)}" if role_mood else ""))

    sched_bits: list[str] = []
    for it in list(today_schedule)[:6]:
        if not isinstance(it, Mapping):
            continue
        t_str = _clean_text(it.get("title") or it.get("summary") or "", 24)
        tm = _clean_text(it.get("start_local") or it.get("start_time") or "", 10)
        if t_str:
            sched_bits.append(f"{tm} {t_str}".strip())
    if sched_bits:
        lines.append("今日真实日程：" + " / ".join(sched_bits)[:140])

    if isinstance(last_dream, Mapping):
        d_title = _clean_text(last_dream.get("title") or "", 28)
        d_sum = _clean_text(last_dream.get("summary") or "", 56)
        if d_title or d_sum:
            lines.append(f"昨夜梦境：{d_title} {d_sum}".strip()[:84])

    mem_bits = [_clean_text(m, 64) for m in memory_snippets if _clean_text(m, 64)][:5]
    if mem_bits:
        lines.append("近期共享记忆：" + "；".join(mem_bits)[:220])

    if previous_title:
        lines.append(f"请换一个新视角，勿重复上期主题：{_clean_text(previous_title, 32)}")

    lines.append("可用真实地点（必须用 id）：")
    for p in list(places)[:10]:
        city_tag = f"/{p.city}" if p.city else ""
        lines.append(f"- {p.place_id} | {_clean_text(p.name, 36)} | {p.kind}{city_tag}")

    return _STORY_ARC_SYSTEM_PROMPT, "\n".join(lines)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    # Strip markdown code fences if present
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_llm_story_arc_response(
    raw_text: str,
    *,
    world: World,
    places: Sequence[PlaceNode],
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Strictly validate & normalize 1-shot LLM JSON output, enforcing real deduplicated POIs."""
    doc = _extract_json_object(raw_text)
    if not doc:
        return None
    raw_chapters = doc.get("chapters")
    if not isinstance(raw_chapters, list) or len(raw_chapters) < 3:
        return None

    title = _clean_text(doc.get("title"), 32)
    if len(title) < 2:
        return None
    theme_tag = _clean_text(doc.get("theme_tag") or doc.get("theme") or "定制微剧情", 20) or "定制微剧情"

    places_by_id = {p.place_id: p for p in places}
    places_by_name = {p.name.strip().lower(): p for p in places if p.name}
    home_place = next((p for p in places if p.kind == "home" or p.fog_state == "home"), places[0] if places else None)

    chapters_out: list[dict[str, Any]] = []
    used_place_ids: set[str] = set()
    prev_place_id = ""

    for idx, item in enumerate(raw_chapters[:5]):
        if not isinstance(item, Mapping):
            continue
        ch_title = _clean_text(item.get("title"), 24)
        beat = _clean_text(item.get("beat_summary") or item.get("summary") or item.get("beat"), 110)
        if not ch_title or not beat:
            continue
        night_w = _clean_text(item.get("night_whisper") or item.get("night_line") or "", 100)
        if not night_w:
            night_w = f"夜深了，把「{ch_title}」的念头先轻轻夹进书签，天亮再慢慢续上。"
        art_cue = _clean_text(item.get("scene_art_cue") or "", 120)

        # Resolve place strictly against world.places and enforce cross-chapter POI deduplication
        raw_pid = str(item.get("place_id") or "").strip()
        raw_pname = str(item.get("place_name") or "").strip().lower()
        target = places_by_id.get(raw_pid) or places_by_name.get(raw_pname)

        # Deduplicate: if LLM repeated an already-used place when unused real places still exist, pick a fresh one!
        if target is None or (target.place_id in used_place_ids and len(used_place_ids) < len(places)):
            unused = [p for p in places if p.place_id not in used_place_ids]
            if unused:
                # Prefer same kind if target existed, else first unused distinct from prev
                same_kind = [p for p in unused if target and p.kind == target.kind] if target else []
                target = same_kind[0] if same_kind else unused[0]
        if target is not None and target.place_id == prev_place_id and len(places) >= 2:
            alt = next((p for p in places if p.place_id != prev_place_id), None)
            if alt is not None:
                target = alt
        if target is None:
            target = home_place

        if target is not None:
            used_place_ids.add(target.place_id)
            prev_place_id = target.place_id

        chapters_out.append(
            {
                "chapter_index": len(chapters_out),
                "day_index": len(chapters_out) + 1,
                "title": ch_title,
                "beat_summary": beat,
                "night_whisper": night_w,
                "place_id": target.place_id if target else "",
                "place_name": target.name if target else "",
                "scene_art_cue": art_cue,
                "completed": False,
            }
        )

    if len(chapters_out) < 3:
        return None

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.strftime("%Y-%m-%d")
    return {
        "arc_id": new_id("arc"),
        "template_id": "llm_grounded_v2",
        "theme": "grounded",
        "theme_tag": theme_tag,
        "title": title,
        "grounding_source": "llm_persona_memory",
        "world_id": world.world_id,
        "role_id": world.role_id,
        "started_at": now.isoformat(timespec="seconds"),
        "started_day": today,
        "last_advanced_day": today,
        "total_days": len(chapters_out),
        "current_chapter_index": 0,
        "chapters": chapters_out,
        "completed": False,
        "updated_at": now.isoformat(timespec="seconds"),
    }


async def generate_llm_story_arc(
    llm_callable: Callable[..., Awaitable[str]] | None,
    *,
    world: World,
    places: Sequence[PlaceNode],
    role_name: str = "",
    persona_text: str = "",
    bot_profile: str = "",
    memory_snippets: Sequence[str] = (),
    today_schedule: Sequence[Mapping[str, Any]] = (),
    last_dream: Mapping[str, Any] | None = None,
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    role_mood: str = "",
    previous_title: str = "",
    now_utc: datetime | None = None,
    timeout_seconds: float = 12.0,
) -> dict[str, Any] | None:
    """Invoke a single compact JSON LLM call to synthesize a persona+memory+schedule grounded story arc."""
    if not callable(llm_callable) or not places:
        return None
    sys_prompt, user_prompt = build_story_arc_llm_prompts(
        world=world,
        places=places,
        role_name=role_name,
        persona_text=persona_text,
        bot_profile=bot_profile,
        memory_snippets=memory_snippets,
        today_schedule=today_schedule,
        last_dream=last_dream,
        weather=weather,
        role_mood=role_mood,
        previous_title=previous_title,
    )
    try:
        res = llm_callable(sys_prompt, user_prompt)
        if inspect.isawaitable(res):
            raw_text = await asyncio.wait_for(res, timeout=max(2.0, float(timeout_seconds)))
        else:
            raw_text = res
    except Exception:
        return None
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    return parse_llm_story_arc_response(raw_text, world=world, places=places, now_utc=now_utc)


def sync_story_arc_for_time(
    arc_state: Mapping[str, Any] | None,
    *,
    world: World,
    places: Sequence[PlaceNode],
    now_utc: datetime | None = None,
    persona_text: str = "",
    schedule_titles: Sequence[str] = (),
) -> tuple[dict[str, Any], bool]:
    """Ensure an active story arc exists and gently advance its chapter across calendar days.

    Returns ``(arc_state, chapter_changed)``.
    """
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if not isinstance(arc_state, Mapping) or arc_state.get("world_id") != world.world_id or not arc_state.get("chapters"):
        return create_story_arc_state(
            world,
            places,
            now_utc=now,
            persona_text=persona_text,
            schedule_titles=schedule_titles,
        ), True

    arc = {
        **dict(arc_state),
        "chapters": [dict(c) for c in (arc_state.get("chapters") or []) if isinstance(c, Mapping)],
    }
    if not arc["chapters"]:
        return create_story_arc_state(
            world,
            places,
            now_utc=now,
            persona_text=persona_text,
            schedule_titles=schedule_titles,
        ), True

    today = now.strftime("%Y-%m-%d")
    try:
        start_dt = datetime.strptime(str(arc.get("started_day") or today), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        elapsed_days = max(0, (now.date() - start_dt.date()).days)
    except ValueError:
        elapsed_days = 0

    total_ch = len(arc["chapters"])
    # After the final day completes + 1 rest day, seamlessly rotate to a fresh story arc
    if elapsed_days >= max(total_ch, int(arc.get("total_days") or total_ch)) + 1:
        fresh = create_story_arc_state(
            world,
            places,
            now_utc=now,
            previous_template_id=str(arc.get("template_id") or ""),
            persona_text=persona_text,
            schedule_titles=schedule_titles,
        )
        return fresh, True

    desired_idx = min(total_ch - 1, elapsed_days)
    prev_idx = max(0, min(total_ch - 1, int(arc.get("current_chapter_index") or 0)))
    changed = False
    if desired_idx > prev_idx:
        for i in range(desired_idx):
            arc["chapters"][i]["completed"] = True
        arc["current_chapter_index"] = desired_idx
        arc["last_advanced_day"] = today
        arc["updated_at"] = now.isoformat(timespec="seconds")
        changed = True
    return arc, changed


def advance_story_arc_chapter(
    arc_state: Mapping[str, Any] | None,
    *,
    world: World,
    places: Sequence[PlaceNode],
    start_new: bool = False,
    now_utc: datetime | None = None,
    persona_text: str = "",
    schedule_titles: Sequence[str] = (),
) -> dict[str, Any]:
    """Explicitly advance to the next chapter (or rotate into a fresh 3-5 day arc)."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if start_new or not isinstance(arc_state, Mapping) or not arc_state.get("chapters"):
        prev_tpl = str((arc_state or {}).get("template_id") or "")
        return create_story_arc_state(
            world,
            places,
            now_utc=now,
            previous_template_id=prev_tpl,
            persona_text=persona_text,
            schedule_titles=schedule_titles,
        )

    arc = {
        **dict(arc_state),
        "chapters": [dict(c) for c in (arc_state.get("chapters") or []) if isinstance(c, Mapping)],
    }
    cur_idx = max(0, min(len(arc["chapters"]) - 1, int(arc.get("current_chapter_index") or 0)))
    arc["chapters"][cur_idx]["completed"] = True
    if cur_idx + 1 >= len(arc["chapters"]):
        return create_story_arc_state(
            world,
            places,
            now_utc=now,
            previous_template_id=str(arc.get("template_id") or ""),
            persona_text=persona_text,
            schedule_titles=schedule_titles,
        )
    arc["current_chapter_index"] = cur_idx + 1
    arc["last_advanced_day"] = now.strftime("%Y-%m-%d")
    arc["updated_at"] = now.isoformat(timespec="seconds")
    return arc


def render_story_arc_line(
    arc_state: Mapping[str, Any] | None,
    *,
    place: PlaceNode,
    weather: WeatherInfo | Mapping[str, Any] | None = None,
    schedule_title: str = "",
    recent_slices: Sequence[str] = (),
    now_utc: datetime | None = None,
    is_night_or_sleep: bool = False,
) -> str:
    """Compose a fresh, non-repetitive contextual ambient line anchored to the active story chapter."""
    if not isinstance(arc_state, Mapping):
        return ""
    chapters = arc_state.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        return ""
    idx = max(0, min(len(chapters) - 1, int(arc_state.get("current_chapter_index") or 0)))
    ch = chapters[idx] if isinstance(chapters[idx], Mapping) else {}
    tpl = _TEMPLATES_BY_ID.get(str(arc_state.get("template_id") or ""))
    spec = tpl.chapters[idx] if (tpl and idx < len(tpl.chapters)) else None

    indoor = str(place.indoor_or_outdoor or "indoor").lower() == "indoor"
    w_cue = _weather_phrase(weather, indoor=indoor)
    clean_schedule = str(schedule_title or "").strip()[:32]
    now = now_utc or datetime.now(timezone.utc)
    recent_set = {str(s or "").strip() for s in recent_slices if str(s or "").strip()}

    if is_night_or_sleep:
        nw = str(ch.get("night_whisper") or (spec.night_whisper if spec else "") or "").strip()
        if nw:
            return nw

    candidates: list[str] = []
    if spec:
        for raw_tpl in spec.ambient_templates:
            line = raw_tpl.format(place=place.name, weather_cue=w_cue)
            if clean_schedule and clean_schedule not in line:
                line = f"{clean_schedule}间隙，{line}"
            candidates.append(line)
    beat = str(ch.get("beat_summary") or "").strip()
    ch_title = str(ch.get("title") or "").strip()
    if beat:
        candidates.append(f"「{ch_title}」{beat}")
        candidates.append(f"「{ch_title}」{place.name}里正按着这周的节奏推进，{w_cue}。")

    fresh = [c for c in candidates if c not in recent_set]
    pool = fresh or candidates
    if not pool:
        return ""
    seed = f"{arc_state.get('arc_id', '')}:{idx}:{place.place_id}:{now.strftime('%Y-%m-%d-%H')}"
    pick = int(hashlib.md5(seed.encode("utf-8")).hexdigest()[:8], 16) % len(pool)
    return pool[pick]


def serialize_story_arc_summary(
    arc_state: Mapping[str, Any] | None,
    *,
    is_night_or_sleep: bool = False,
) -> dict[str, Any]:
    """Return a clean UI/Android-ready story arc payload with late-night ``night_whisper`` support."""
    if not isinstance(arc_state, Mapping) or not arc_state.get("chapters"):
        return {
            "active": False,
            "arc_id": "",
            "theme": "",
            "theme_tag": "",
            "grounding_source": "",
            "title": "",
            "current_day": 0,
            "total_days": 0,
            "current_chapter_index": 0,
            "chapter_count": 0,
            "progress_pct": 0,
            "current_chapter": None,
            "chapters": [],
            "badge_label": "",
            "display_beat": "",
            "is_night_whisper": False,
        }
    chapters = [dict(c) for c in (arc_state.get("chapters") or []) if isinstance(c, Mapping)]
    idx = max(0, min(len(chapters) - 1, int(arc_state.get("current_chapter_index") or 0)))
    cur = chapters[idx]
    total = len(chapters)
    pct = int(round(((idx + 1) / max(1, total)) * 100))
    beat_summary = str(cur.get("beat_summary") or "").strip()
    night_whisper = str(cur.get("night_whisper") or "").strip()
    use_night = bool(is_night_or_sleep and night_whisper)
    return {
        "active": True,
        "arc_id": str(arc_state.get("arc_id") or ""),
        "template_id": str(arc_state.get("template_id") or ""),
        "theme": str(arc_state.get("theme") or "daily"),
        "theme_tag": str(arc_state.get("theme_tag") or ""),
        "grounding_source": str(arc_state.get("grounding_source") or "template_fallback"),
        "title": str(arc_state.get("title") or "日常微故事"),
        "current_day": int(cur.get("day_index") or (idx + 1)),
        "total_days": int(arc_state.get("total_days") or total),
        "current_chapter_index": idx,
        "chapter_count": total,
        "progress_pct": pct,
        "current_chapter": cur,
        "chapters": chapters,
        "badge_label": f"第 {idx + 1}/{total} 幕 · {cur.get('title') or ''}".strip(),
        "display_beat": night_whisper if use_night else beat_summary,
        "is_night_whisper": use_night,
        "scene_art_cue": str(cur.get("scene_art_cue") or ""),
        "updated_at": str(arc_state.get("updated_at") or utc_now_iso()),
    }
