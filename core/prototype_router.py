"""Zero-LLM <0.3ms Embedding Semantic Prototype Router for Map Companion.

Pure ``core/`` module: ZERO AstrBot imports, ZERO extra pip dependencies
(uses ``numpy`` when available and falls back gracefully to pure Python math).

Architecture (original clean-room implementation inspired by centroid
prototype routing and MIT semantic-router / Apache-2.0 SetFit concepts):
- Each semantic route defines 3-4 complete natural-language exemplar sentences
  describing the concept (never brittle short keyword tables).
- Exemplars are embedded once via a caller-provided embedding provider and
  averaged into an L2-normalized centroid matrix ``C`` of shape ``(K, D)``.
- Runtime classification computes ``C @ q`` in ``<0.3ms`` and strictly
  Fails Open (returns ``None``) whenever the best cosine similarity is below
  the safety threshold ``tau`` (default ``0.62``) or no vector/embedder is
  available.
"""

from __future__ import annotations

import math
import threading
import time
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

try:  # Optional acceleration; pure-Python fallback keeps zero new deps.
    import numpy as _np
except Exception:  # pragma: no cover - stdlib fallback
    _np = None  # type: ignore[assignment]

DEFAULT_PROTOTYPE_THRESHOLD: float = 0.62

EmbedCallable = Callable[[Sequence[str]], Sequence[Sequence[float]]]


@dataclass(frozen=True)
class PrototypeRoute:
    """Declarative semantic route defined by natural-language exemplar sentences."""

    name: str
    utterances: tuple[str, ...]
    threshold: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PrototypeMatch:
    """Result of matching a query vector against a prototype router."""

    route: str
    score: float
    margin: float
    latency_ms: float
    metadata: Mapping[str, Any] = field(default_factory=dict)


def _normalize_py_vector(raw: Sequence[float]) -> tuple[float, ...]:
    vals = [float(x) for x in raw]
    norm = math.sqrt(sum(v * v for v in vals))
    if not math.isfinite(norm) or norm <= 1e-12:
        return tuple(0.0 for _ in vals)
    inv = 1.0 / norm
    return tuple(v * inv for v in vals)


def _mean_normalized_py(vectors: Sequence[Sequence[float]]) -> tuple[float, ...]:
    normed = [_normalize_py_vector(v) for v in vectors]
    dim = len(normed[0])
    accum = [0.0] * dim
    for vec in normed:
        if len(vec) != dim:
            raise ValueError(f"Inconsistent embedding dimension: expected {dim}, got {len(vec)}")
        for i, val in enumerate(vec):
            accum[i] += val
    return _normalize_py_vector(accum)


class SemanticPrototypeRouter:
    """Sub-millisecond L2-normalized centroid cosine router with Fail-Open gating."""

    def __init__(
        self,
        routes: Sequence[PrototypeRoute],
        centroids: Mapping[str, Sequence[float]],
        *,
        default_threshold: float = DEFAULT_PROTOTYPE_THRESHOLD,
        embed_fn: EmbedCallable | None = None,
    ) -> None:
        if not routes:
            raise ValueError("SemanticPrototypeRouter requires at least one route")
        self.default_threshold = float(default_threshold)
        self._embed_fn = embed_fn

        ordered_routes: list[PrototypeRoute] = []
        centroid_rows: list[tuple[float, ...]] = []
        dim: int | None = None

        for route in routes:
            raw_centroid = centroids.get(route.name)
            if raw_centroid is None or len(raw_centroid) == 0:
                raise ValueError(f"Missing centroid vector for route {route.name!r}")
            vec = _normalize_py_vector(raw_centroid)
            if dim is None:
                dim = len(vec)
            elif len(vec) != dim:
                raise ValueError(
                    f"Centroid dimension mismatch for route {route.name!r}: expected {dim}, got {len(vec)}"
                )
            ordered_routes.append(route)
            centroid_rows.append(vec)

        self._routes: tuple[PrototypeRoute, ...] = tuple(ordered_routes)
        self._route_names: tuple[str, ...] = tuple(r.name for r in ordered_routes)
        self._thresholds: tuple[float, ...] = tuple(
            float(r.threshold) if r.threshold is not None else self.default_threshold
            for r in ordered_routes
        )
        self._dim: int = int(dim or 0)
        self._py_centroids: tuple[tuple[float, ...], ...] = tuple(centroid_rows)
        if _np is not None:
            mat = _np.asarray(centroid_rows, dtype=_np.float32)
            norms = _np.linalg.norm(mat, axis=1, keepdims=True)
            safe_norms = _np.where(norms > 1e-12, norms, 1.0)
            self._np_centroids = mat / safe_norms
        else:
            self._np_centroids = None

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def route_names(self) -> tuple[str, ...]:
        return self._route_names

    @classmethod
    def from_embedder(
        cls,
        routes: Sequence[PrototypeRoute],
        embed_fn: EmbedCallable,
        *,
        default_threshold: float = DEFAULT_PROTOTYPE_THRESHOLD,
    ) -> SemanticPrototypeRouter:
        """Build a centroid router by embedding all route exemplars in a single batch."""
        flat_texts: list[str] = []
        slices: list[tuple[str, int, int]] = []
        for route in routes:
            if not route.utterances:
                raise ValueError(f"Route {route.name!r} must provide at least one exemplar sentence")
            start = len(flat_texts)
            flat_texts.extend(route.utterances)
            slices.append((route.name, start, len(flat_texts)))

        vectors = list(embed_fn(flat_texts))
        if len(vectors) != len(flat_texts):
            raise ValueError(
                f"Embedder returned {len(vectors)} vectors for {len(flat_texts)} exemplar sentences"
            )

        centroids: dict[str, Sequence[float]] = {}
        for name, start, end in slices:
            group = vectors[start:end]
            if _np is not None:
                arr = _np.asarray(group, dtype=_np.float32)
                norms = _np.linalg.norm(arr, axis=1, keepdims=True)
                arr = arr / _np.where(norms > 1e-12, norms, 1.0)
                mean_vec = arr.mean(axis=0)
                m_norm = float(_np.linalg.norm(mean_vec))
                centroids[name] = (mean_vec / m_norm).tolist() if m_norm > 1e-12 else mean_vec.tolist()
            else:
                centroids[name] = _mean_normalized_py(group)

        return cls(
            routes,
            centroids,
            default_threshold=default_threshold,
            embed_fn=embed_fn,
        )

    def score_vector(self, query_vector: Sequence[float]) -> list[tuple[str, float]]:
        """Return cosine similarity scores for every route sorted descending."""
        if len(query_vector) != self._dim or self._dim <= 0:
            return []
        if self._np_centroids is not None and _np is not None:
            q = _np.asarray(query_vector, dtype=_np.float32)
            q_norm = float(_np.linalg.norm(q))
            if not math.isfinite(q_norm) or q_norm <= 1e-12:
                return []
            scores_arr = self._np_centroids @ (q / q_norm)
            pairs = [
                (self._route_names[idx], float(scores_arr[idx]))
                for idx in range(len(self._route_names))
            ]
        else:
            q_vec = _normalize_py_vector(query_vector)
            if not any(q_vec):
                return []
            pairs = [
                (
                    self._route_names[idx],
                    sum(a * b for a, b in zip(self._py_centroids[idx], q_vec)),
                )
                for idx in range(len(self._route_names))
            ]
        pairs.sort(key=lambda item: item[1], reverse=True)
        return pairs

    def match_vector(
        self,
        query_vector: Sequence[float] | None,
        *,
        threshold: float | None = None,
        min_margin: float = 0.0,
    ) -> PrototypeMatch | None:
        """Match an already-embedded vector in <0.3ms; strictly Fail-Open below threshold."""
        if query_vector is None:
            return None
        t0 = time.perf_counter()
        if len(query_vector) != self._dim or self._dim <= 0:
            return None

        best_idx = -1
        best_score = -2.0
        second_score = -2.0

        if self._np_centroids is not None and _np is not None:
            q = _np.asarray(query_vector, dtype=_np.float32)
            q_norm = float(_np.linalg.norm(q))
            if not math.isfinite(q_norm) or q_norm <= 1e-12:
                return None
            scores = self._np_centroids @ (q / q_norm)
            n = int(scores.shape[0])
            best_idx = int(_np.argmax(scores))
            best_score = float(scores[best_idx])
            if n > 1:
                # Avoid full sort on hot path
                second_score = float(
                    max(
                        (float(scores[i]) for i in range(n) if i != best_idx),
                        default=-1.0,
                    )
                )
            else:
                second_score = 0.0
        else:
            q_vec = _normalize_py_vector(query_vector)
            if not any(q_vec):
                return None
            for idx, c_vec in enumerate(self._py_centroids):
                sc = sum(a * b for a, b in zip(c_vec, q_vec))
                if sc > best_score:
                    second_score = best_score
                    best_score = sc
                    best_idx = idx
                elif sc > second_score:
                    second_score = sc
            if len(self._py_centroids) == 1:
                second_score = 0.0

        latency_ms = (time.perf_counter() - t0) * 1000.0
        if best_idx < 0 or not math.isfinite(best_score):
            return None

        eff_threshold = float(threshold) if threshold is not None else self._thresholds[best_idx]
        margin = best_score - max(0.0, second_score) if len(self._routes) > 1 else best_score
        if best_score < eff_threshold or (min_margin > 0.0 and margin < min_margin):
            return None

        route = self._routes[best_idx]
        return PrototypeMatch(
            route=route.name,
            score=round(best_score, 6),
            margin=round(margin, 6),
            latency_ms=round(latency_ms, 4),
            metadata=route.metadata,
        )

    def match_text(
        self,
        text: str,
        *,
        embed_fn: EmbedCallable | None = None,
        threshold: float | None = None,
        min_margin: float = 0.0,
    ) -> PrototypeMatch | None:
        """Embed a single query string and match against centroids (Fail-Open if no embedder)."""
        cleaned = str(text or "").strip()
        fn = embed_fn or self._embed_fn
        if not cleaned or fn is None:
            return None
        try:
            vectors = list(fn([cleaned]))
        except Exception:
            return None
        if not vectors:
            return None
        return self.match_vector(vectors[0], threshold=threshold, min_margin=min_margin)


# ---------------------------------------------------------------------------
# Built-in natural-sentence prototype banks (zero brittle keyword tables)
# ---------------------------------------------------------------------------

INDOOR_ARCHETYPE_PROTOTYPE_ROUTES: tuple[PrototypeRoute, ...] = (
    PrototypeRoute(
        name="cafe",
        utterances=(
            "A neighborhood coffee shop with espresso bar, pour-over counter, pastry display case, and cozy window tables.",
            "街角精品手冲咖啡馆和烘焙甜品店，有吧台咖啡机、法式面包甜点和靠窗休闲座位。",
            "A relaxed bistro or bakery cafe serving lattes, desserts, brunch, and afternoon coffee.",
        ),
    ),
    PrototypeRoute(
        name="concert_hall",
        utterances=(
            "A symphonic concert hall or theater auditorium with grand stage, acoustic paneling, backstage dressing room, and tiered seating.",
            "交响音乐厅、大剧院与歌剧演出场馆，包含主舞台、观众席、大厅门厅和后台演奏准备区。",
            "A live performance venue for orchestral concerts, piano recitals, and stage operas.",
        ),
    ),
    PrototypeRoute(
        name="hotel",
        utterances=(
            "A boutique hotel or traveler inn featuring a reception lobby, quiet guest bedroom suite, and terrace view.",
            "精品酒店、度假旅馆和温泉旅宿，提供接待大堂、安静客房套间与景观露台。",
            "An overnight accommodation lodge or guesthouse with check-in desk and private rooms.",
        ),
    ),
    PrototypeRoute(
        name="bookstore",
        utterances=(
            "An independent bookshop with wooden bookshelves, curated paperbacks, vintage vinyl corner, and reading bench.",
            "独立实体书店与旧书铺，摆满木质书架、文学画册、唱片选品区和静谧阅读角落。",
            "A literary retail bookstore selling printed novels, stationery, and art magazines.",
        ),
    ),
    PrototypeRoute(
        name="library",
        utterances=(
            "A public or university library with soaring archive stacks, quiet study tables, reading lamps, and reference desk.",
            "安静宽敞的图书馆与阅览室，拥有藏书大厅、公共自习桌、台灯与古籍文献查阅区。",
            "An academic reading archive designed for silent study and scholarly research.",
        ),
    ),
    PrototypeRoute(
        name="airport",
        utterances=(
            "An international airport terminal building with boarding gates, departure lounge, flight boards, and runway panorama windows.",
            "航空机场航站楼，设有值机大厅、候机登机口、休息贵宾室与俯瞰跑道停机坪的落地玻璃幕墙。",
            "An aviation transit terminal for boarding flights and waiting between air journeys.",
        ),
    ),
    PrototypeRoute(
        name="station",
        utterances=(
            "A railway train station, metro concourse, or ferry terminal pier with ticket hall, tracks, and passenger platforms.",
            "火车高铁站、地铁轻轨站台或渡轮码头候船厅，包含售票候车大厅、检票闸机和发车月台。",
            "A ground or maritime passenger transit hub connecting regional rail and harbor routes.",
        ),
    ),
    PrototypeRoute(
        name="park",
        utterances=(
            "An outdoor city park, botanical garden, seaside promenade, or open lakeside green space with benches and tree paths.",
            "城市绿荫公园、植物园、湖畔步道与观景长廊，拥有林荫小径、草坪亭台和户外休憩座椅。",
            "A scenic public garden or open square surrounded by trees, flowers, and walking trails.",
        ),
    ),
    PrototypeRoute(
        name="teahouse",
        utterances=(
            "A traditional East Asian teahouse with tatami courtyard pavilion, ceramic tea ceremony table, and bamboo garden view.",
            "雅致古风茶馆与临水茶楼，设有木质茶席、功夫茶具、屏风包间与庭院竹影景观。",
            "A quiet tea pavilion serving oolong, matcha, and handmade traditional tea pastries.",
        ),
    ),
    PrototypeRoute(
        name="studio",
        utterances=(
            "A creative art studio, museum gallery, or workshop loft with painting easels, exhibition lighting, and drafting workbench.",
            "艺术画室、美术展览馆、音乐排练房或手作工坊，摆有画架、展览作品、乐器与创作工作台。",
            "A sunlit atelier or exhibition space dedicated to visual arts, photography, and design craft.",
        ),
    ),
    PrototypeRoute(
        name="home",
        utterances=(
            "A warm residential apartment or private home interior with bedroom, living sofa, kitchen counter, study desk, and balcony.",
            "温馨日常居家公寓与私人住宅，包含卧室、沙发客厅、餐厨区、书房与采光阳台。",
            "A cozy everyday domestic residence where someone lives, cooks, reads, and sleeps.",
        ),
    ),
)

WORLD_STYLE_PROTOTYPE_ROUTES: tuple[PrototypeRoute, ...] = (
    PrototypeRoute(
        name="coastal",
        utterances=(
            "A sunlit coastal seaside town with white lighthouse cliff, harbor pier, sea breeze cafe, and sandy stargazing beach.",
            "临海潮汐灯塔海滨小镇，推窗可见海浪礁石、栈桥渔港、白沙海岸与海风木屋。",
            "An island harbor village overlooking turquoise ocean waves and coastal docks.",
        ),
    ),
    PrototypeRoute(
        name="courtyard",
        utterances=(
            "A classical Jiangnan water-town with stone arch bridges, black-tiled courtyards, willow canals, bamboo groves, and riverside tea pavilion.",
            "江南烟雨青瓦古风雅镇，有小桥流水、修竹庭院、宣纸旧书铺与临河茶楼。",
            "An East Asian heritage courtyard town surrounded by misty canals and traditional pavilions.",
        ),
    ),
    PrototypeRoute(
        name="campus",
        utterances=(
            "A lively university campus town with domed library, sycamore avenues, athletic field, student apartments, and club buildings.",
            "梧桐树荫环绕的青春大学校园街区，包含穹顶图书馆、绿茵操场、学生公寓和社团创意楼。",
            "An academic college neighborhood with lecture halls, study cafes, and student dormitories.",
        ),
    ),
    PrototypeRoute(
        name="fantasy",
        utterances=(
            "A floating celestial fantasy realm or neon sci-fi sky island with starlight observatory tower, alchemy conservatory, and airship port.",
            "云端星象奇幻秘境与魔法浮空岛，拥有星象观测塔楼、炼金温室、晶石飞艇港与赛博星海景观。",
            "An imaginative arcane wizard sanctuary or futuristic floating archipelago above the clouds.",
        ),
    ),
    PrototypeRoute(
        name="alpine",
        utterances=(
            "A snowy alpine mountain valley with pine hot-spring inn, steaming outdoor onsen, fireplace chalet, and winter mountain railway.",
            "雪山松林温泉山谷，拥有地暖松木旅宿、雪见露天汤池、暖炉木屋与冬日山谷小火车。",
            "A serene winter highland resort surrounded by snow-covered evergreens and thermal springs.",
        ),
    ),
)

HOME_STUDY_STYLE_PROTOTYPE_ROUTES: tuple[PrototypeRoute, ...] = (
    PrototypeRoute(
        name="alchemy",
        utterances=(
            "A magical starlight observatory and alchemy study filled with brass telescopes, crystal vials, and arcane grimoires.",
            "星象魔法观测与奇幻炼金工坊，摆放水晶炼金台、黄铜望远镜和古籍卷轴。",
            "An enchanted fantasy tower chamber for stargazing and potion brewing.",
        ),
    ),
    PrototypeRoute(
        name="atelier",
        utterances=(
            "A sunlit fine-art painting atelier and photography studio with wooden easels, palettes, canvases, and creative tools.",
            "采光充足的艺术画室与摄影创作工作室，摆有原木画架、调色台和画册作品集。",
            "An artist craft studio designed for sketching, watercolor illustration, and handmade design.",
        ),
    ),
    PrototypeRoute(
        name="study",
        utterances=(
            "A quiet everyday reading study with wooden desk, floor-to-ceiling bookshelves, warm lamp, and calm neighborhood view.",
            "安静温馨的日常采光书房，配原木书桌、落地书架和柔和暖光台灯。",
            "A comfortable home study room for reading books, journaling, and quiet work.",
        ),
    ),
)

PERSONA_TEMPLATE_PROTOTYPE_ROUTES: tuple[PrototypeRoute, ...] = (
    PrototypeRoute(
        name="jiangnan_courtyard",
        utterances=(
            "A classical Chinese heritage persona who wears traditional attire, brews tea in a bamboo courtyard, and strolls beside Jiangnan canals.",
            "偏好江南水乡、古风茶室、汉服书斋与竹影庭院的国风生活设定。",
            "An East Asian scholarly courtyard lifestyle immersed in calligraphy, tea, and misty stone bridges.",
        ),
    ),
    PrototypeRoute(
        name="fantasy_tower",
        utterances=(
            "A mage, astrologer, alchemist, or elf living inside a celestial magic tower studying constellations and arcane lore.",
            "生活在星象塔楼中的魔法师、占卜师、炼金术士或精灵奇幻世界观设定。",
            "An imaginative fantasy character devoted to stargazing, spells, and mystical realms.",
        ),
    ),
    PrototypeRoute(
        name="campus_town",
        utterances=(
            "A university or high-school student enjoying campus club activities, library study sessions, and walks down sycamore avenues.",
            "在大学校园或高中读书的学生角色，日常穿梭于图书馆、社团教室与校园操场。",
            "A youthful academic student persona living in a lively college neighborhood.",
        ),
    ),
    PrototypeRoute(
        name="coastal_cottage",
        utterances=(
            "A painter or musician living in a serene seaside cottage near a coastal lighthouse, practicing piano and sketching ocean views.",
            "居住在海边灯塔木屋的画师或音乐人，日常弹奏钢琴大提琴、在画室写生与海岛度假。",
            "A tranquil coastal creative lifestyle surrounded by sea breezes, music instruments, and art studios.",
        ),
    ),
    PrototypeRoute(
        name="urban_loft",
        utterances=(
            "A modern city designer, photographer, or creative living in an industrial loft apartment amid vibrant urban nightlife and galleries.",
            "居住在现代都市工业风阁楼的摄影师、设计师或创意工作者，偏爱城市夜景与艺术街区。",
            "A metropolitan creative persona thriving in a stylish downtown studio district.",
        ),
    ),
    PrototypeRoute(
        name="mobile_ark",
        utterances=(
            "A sci-fi captain, operator, pilot, or wanderer traveling across frontier wastelands aboard a mobile landship, starship, airship, or touring ark.",
            "乘坐移动陆行舰、星际飞船、巡航舰桥或房车方舟穿越边境荒原与星海的科幻舰长、干员或旅人设定。",
            "A futuristic nomad crew member operating from a mobile command deck, hangar bay, and traveling ark.",
        ),
    ),
)

ROUTINE_INTENT_PROTOTYPE_ROUTES: tuple[PrototypeRoute, ...] = (
    PrototypeRoute(
        name="bedroom",
        utterances=(
            "Resting quietly on the bed, taking an afternoon nap, preparing to sleep, or waking up softly in the bedroom.",
            "回到卧室休息小憩、睡前放松看会儿天花板、赖床醒来或准备入睡。",
            "Unwinding in bed under warm blankets for quiet rest and sleep recovery.",
        ),
    ),
    PrototypeRoute(
        name="living",
        utterances=(
            "Relaxing on the living room sofa, chatting casually, tidying the lounge, or watching a movie at home.",
            "在客厅沙发上放松歇息、追剧看电影、喝茶聊天或简单整理家务。",
            "Spending comfortable leisure time indoors in the main living room.",
        ),
    ),
    PrototypeRoute(
        name="kitchen",
        utterances=(
            "Cooking dinner, preparing breakfast, brewing hot tea or coffee, and enjoying a home-cooked meal at the dining table.",
            "在厨房准备早饭或做晚饭、煮热茶冲咖啡、烘焙点心或在餐桌边用餐。",
            "Making homemade food, warming soup, and dining comfortably in the kitchen.",
        ),
    ),
    PrototypeRoute(
        name="study",
        utterances=(
            "Sitting at the desk to read books, write a diary, review notes, study focused subjects, or handle quiet work.",
            "回到书房坐在书桌前看书学习、写日记笔记、整理资料或专注处理工作。",
            "Focused reading, journaling, research, and quiet desk study indoors.",
        ),
    ),
    PrototypeRoute(
        name="balcony",
        utterances=(
            "Stepping onto the balcony or terrace to enjoy the breeze, water potted plants, watch sunset clouds, or stargaze.",
            "去阳台露台吹风透气、给绿植浇水、看傍晚晚霞或在夜空下仰望星星。",
            "Standing out on the apartment terrace taking in fresh air and open sky views.",
        ),
    ),
    PrototypeRoute(
        name="bathroom",
        utterances=(
            "Taking a warm bath or shower, washing up in the morning, doing skincare, and freshening up in the bathroom.",
            "去浴室泡热水澡、洗漱刷牙、护肤吹头发并换上舒适居家服。",
            "Grooming, bathing, and evening wash-up routine inside the bathroom.",
        ),
    ),
    PrototypeRoute(
        name="music",
        utterances=(
            "Practicing classical piano repertoire, rehearsing musical pieces, tuning an instrument, or composing melodies in the music room.",
            "回琴房练钢琴、分段精练曲目、弹奏乐器或沉浸在音乐排练中。",
            "Dedicated instrumental rehearsal, piano practice, and musical performance study.",
        ),
    ),
    PrototypeRoute(
        name="studio",
        utterances=(
            "Sketching illustrations, watercolor painting at an easel, crafting handmade projects, or working on creative design in the studio.",
            "在画室或创作工作室里画画写生、水彩创作、做手工或构思设计作品。",
            "Artistic painting, drawing, and hands-on creative craft inside a home atelier.",
        ),
    ),
    PrototypeRoute(
        name="cafe",
        utterances=(
            "Heading out to a neighborhood coffee shop or bakery cafe for pour-over coffee, latte, pastries, and reading by the window.",
            "出门去楼下或街角的精品咖啡馆喝手冲拿铁、吃甜点并靠窗看书小憩。",
            "Visiting a cozy cafe outside for afternoon coffee and desserts.",
        ),
    ),
    PrototypeRoute(
        name="dining",
        utterances=(
            "Going out to a local restaurant, bistro, or teahouse for lunch, dinner, or specialty street food.",
            "出门去附近的餐厅、小馆子或茶楼吃午饭晚饭、品尝特色美食。",
            "Dining out at a neighborhood eatery or restaurant away from home.",
        ),
    ),
    PrototypeRoute(
        name="walk",
        utterances=(
            "Going outside for a refreshing stroll through a city park, lakeside promenade, harbor pier, or quiet tree-lined street.",
            "出门去公园、湖畔步道、海边或林荫街道散步遛弯、晒太阳透气。",
            "Taking a leisurely outdoor walk around scenic parks and public plazas.",
        ),
    ),
    PrototypeRoute(
        name="bookstore",
        utterances=(
            "Visiting an independent bookstore or public library to browse novels, art books, vinyl records, and quiet reading tables.",
            "出门去独立书店或城市图书馆挑书翻画册、安静阅读并挑选文具唱片。",
            "Browsing shelves and reading quietly at a nearby bookshop or library.",
        ),
    ),
    PrototypeRoute(
        name="errand",
        utterances=(
            "Stepping out to buy fresh groceries at a market, pick up daily necessities, or run quick shopping errands downtown.",
            "出门去市集超市采购生鲜食材、买日用品或顺路逛街办点杂事。",
            "Running practical local errands and shopping for everyday supplies.",
        ),
    ),
    PrototypeRoute(
        name="museum",
        utterances=(
            "Visiting an art museum, gallery exhibition, or concert hall performance venue in the city.",
            "出门去美术馆看展览、逛艺术画廊或前往音乐厅剧院欣赏演出。",
            "Exploring cultural exhibitions, museums, galleries, and live concerts.",
        ),
    ),
    PrototypeRoute(
        name="transit",
        utterances=(
            "Commuting by metro, train station, bus, or airport terminal while traveling across districts or cities.",
            "乘坐地铁、公交、火车高铁或在车站机场换乘通勤出行。",
            "In transit via rail, subway, or public transport between destinations.",
        ),
    ),
)


class PrototypeRouterCache:
    """Share explicitly injected synchronous routers without retaining their owners."""

    def __init__(self) -> None:
        self._cache: weakref.WeakValueDictionary[tuple, SemanticPrototypeRouter] = weakref.WeakValueDictionary()
        self._lock = threading.RLock()

    def get_or_build(
        self,
        bank_key: str,
        routes: Sequence[PrototypeRoute],
        embed_fn: EmbedCallable,
        *,
        default_threshold: float = DEFAULT_PROTOTYPE_THRESHOLD,
    ) -> SemanticPrototypeRouter:
        key = (str(bank_key), id(embed_fn), repr(routes), float(default_threshold))
        with self._lock:
            existing = self._cache.get(key)
            if existing is not None:
                return existing
            built = SemanticPrototypeRouter.from_embedder(
                routes, embed_fn, default_threshold=default_threshold,
            )
            self._cache[key] = built
            return built

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


_ROUTER_CACHE = PrototypeRouterCache()


def get_cached_prototype_router(
    bank_key: str,
    routes: Sequence[PrototypeRoute],
    embed_fn: EmbedCallable,
    *,
    default_threshold: float = DEFAULT_PROTOTYPE_THRESHOLD,
) -> SemanticPrototypeRouter:
    """Build or retrieve a cached centroid router for a given route bank and embedder."""
    return _ROUTER_CACHE.get_or_build(
        bank_key,
        routes,
        embed_fn,
        default_threshold=default_threshold,
    )
