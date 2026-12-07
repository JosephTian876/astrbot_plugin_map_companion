"""Canonical neutral global city seed catalog for ``astrbot_plugin_map_companion``.

Single source of truth unifying the city coordinate & metadata tables previously
duplicated across :mod:`core.geo_gateway`, :mod:`core.offline_packs`,
:mod:`core.worldpack`, and offline geo catalogs. Pure stdlib, zero personal lore.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CitySeed:
    id: str
    name: str
    en: str
    country: str
    region: str
    lat: float
    lng: float
    timezone: str
    airport: str = ""
    # Projection memberships & optional per-projection metadata preserving 100% parity
    in_curated: bool = False
    in_offline: bool = False
    offline_lat: float | None = None
    offline_lng: float | None = None
    worldpack_tz: str = ""
    worldpack_theme: str = ""
    worldpack_backdrop: str = ""
    worldpack_aliases: tuple[str, ...] = ()
    in_offline_geo: bool = False


CANONICAL_CITY_SEEDS: tuple[CitySeed, ...] = (
    # China Mainland, Hong Kong, Macau, Taiwan
    CitySeed("beijing", "北京", "Beijing", "中国", "中国 · 北京", 39.9042, 116.4074, "Asia/Shanghai", "PEK",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="waterside_park", in_offline_geo=True),
    CitySeed("shanghai", "上海", "Shanghai", "中国", "中国 · 上海", 31.2304, 121.4737, "Asia/Shanghai", "PVG",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="urban_terrace", in_offline_geo=True),
    CitySeed("hangzhou", "杭州", "Hangzhou", "中国", "中国 · 浙江", 30.2741, 120.1551, "Asia/Shanghai", "",
             in_curated=True, in_offline=True, worldpack_theme="courtyard_sage", worldpack_backdrop="courtyard_pavilion"),
    CitySeed("shenzhen", "深圳", "Shenzhen", "中国", "中国 · 广东", 22.5431, 114.0579, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("guangzhou", "广州", "Guangzhou", "中国", "中国 · 广东", 23.1291, 113.2644, "Asia/Shanghai", "CAN",
             in_curated=True, in_offline=True, in_offline_geo=True),
    CitySeed("chengdu", "成都", "Chengdu", "中国", "中国 · 四川", 30.5728, 104.0668, "Asia/Shanghai", "TFU",
             in_curated=True, in_offline=True, worldpack_theme="courtyard_sage", worldpack_backdrop="corner_cafe", in_offline_geo=True),
    CitySeed("chongqing", "重庆", "Chongqing", "中国", "中国 · 重庆", 29.5630, 106.5516, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("nanjing", "南京", "Nanjing", "中国", "中国 · 江苏", 32.0603, 118.7969, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("wuhan", "武汉", "Wuhan", "中国", "中国 · 湖北", 30.5928, 114.3055, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("suzhou", "苏州", "Suzhou", "中国", "中国 · 江苏", 31.2989, 120.5853, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("tianjin", "天津", "Tianjin", "中国", "中国 · 天津", 39.0842, 117.2009, "Asia/Shanghai", "",
             in_curated=True, in_offline=True, offline_lat=39.3434, offline_lng=117.3616),
    CitySeed("qingdao", "青岛", "Qingdao", "中国", "中国 · 山东", 36.0671, 120.3826, "Asia/Shanghai", "",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="coastal_pier"),
    CitySeed("changsha", "长沙", "Changsha", "中国", "中国 · 湖南", 28.2282, 112.9388, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("xiamen", "厦门", "Xiamen", "中国", "中国 · 福建", 24.4798, 118.0894, "Asia/Shanghai", "",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="coastal_pier"),
    CitySeed("harbin", "哈尔滨", "Harbin", "中国", "中国 · 黑龙江", 45.8038, 126.5349, "Asia/Shanghai", "",
             in_curated=True, in_offline=True, offline_lng=126.5350),
    CitySeed("lhasa", "拉萨", "Lhasa", "中国", "中国 · 西藏", 29.6525, 91.1721, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("kunming", "昆明", "Kunming", "中国", "中国 · 云南", 25.0389, 102.7183, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("dali", "大理", "Dali", "中国", "中国 · 云南", 25.6980, 100.1670, "Asia/Shanghai", "",
             worldpack_theme="courtyard_sage", worldpack_backdrop="coastal_pier"),
    CitySeed("dalian", "大连", "Dalian", "中国", "中国 · 辽宁", 38.9140, 121.6147, "Asia/Shanghai", "",
             in_curated=True, in_offline=True),
    CitySeed("ningbo", "宁波", "Ningbo", "中国", "中国 · 浙江", 29.8683, 121.5440, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("zhengzhou", "郑州", "Zhengzhou", "中国", "中国 · 河南", 34.7466, 113.6253, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("jinan", "济南", "Jinan", "中国", "中国 · 山东", 36.6512, 117.1201, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("shenyang", "沈阳", "Shenyang", "中国", "中国 · 辽宁", 41.8057, 123.4315, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("fuzhou", "福州", "Fuzhou", "中国", "中国 · 福建", 26.0745, 119.2965, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("hefei", "合肥", "Hefei", "中国", "中国 · 安徽", 31.8206, 117.2272, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("guiyang", "贵阳", "Guiyang", "中国", "中国 · 贵州", 26.6470, 106.6302, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("nanning", "南宁", "Nanning", "中国", "中国 · 广西", 22.8170, 108.3665, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("urumqi", "乌鲁木齐", "Urumqi", "中国", "中国 · 新疆", 43.8256, 87.6168, "Asia/Shanghai", "",
             in_curated=True),
    CitySeed("hong_kong", "香港", "Hong Kong", "中国", "中国 · 香港", 22.3193, 114.1694, "Asia/Hong_Kong", "HKG",
             in_curated=True, in_offline=True, in_offline_geo=True),
    CitySeed("macau", "澳门", "Macau", "中国", "中国 · 澳门", 22.1987, 113.5439, "Asia/Macau", "",
             in_offline=True),
    CitySeed("taipei", "台北", "Taipei", "中国", "中国 · 台湾", 25.0330, 121.5654, "Asia/Taipei", "TPE",
             in_curated=True, in_offline=True, in_offline_geo=True),
    # East & Southeast Asia, Middle East
    CitySeed("tokyo", "东京", "Tokyo", "日本", "日本 · 关东", 35.6762, 139.6503, "Asia/Tokyo", "HND",
             in_curated=True, in_offline=True),
    CitySeed("kyoto", "京都", "Kyoto", "日本", "日本 · 关西", 35.0116, 135.7681, "Asia/Tokyo", "",
             in_curated=True, in_offline=True, worldpack_tz="Etc/GMT-9", worldpack_theme="dusk_amber",
             worldpack_backdrop="courtyard_pavilion", worldpack_aliases=("kyoto",)),
    CitySeed("osaka", "大阪", "Osaka", "日本", "日本 · 关西", 34.6937, 135.5023, "Asia/Tokyo", "KIX",
             in_curated=True, in_offline=True, worldpack_tz="Etc/GMT-9", worldpack_theme="muji_paper",
             worldpack_backdrop="urban_terrace", worldpack_aliases=("osaka",)),
    CitySeed("sapporo", "札幌", "Sapporo", "日本", "日本 · 北海道", 43.0618, 141.3545, "Asia/Tokyo", "CTS",
             in_offline=True, worldpack_tz="Etc/GMT-9", worldpack_theme="dusk_amber", worldpack_backdrop="warm_apartment"),
    CitySeed("fukuoka", "福冈", "Fukuoka", "日本", "日本 · 九州", 33.5902, 130.4017, "Asia/Tokyo", "FUK",
             in_offline=True),
    CitySeed("seoul", "首尔", "Seoul", "韩国", "韩国", 37.5665, 126.9780, "Asia/Seoul", "ICN",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="corner_cafe", in_offline_geo=True),
    CitySeed("busan", "釜山", "Busan", "韩国", "韩国", 35.1796, 129.0756, "Asia/Seoul", "PUS",
             in_offline=True),
    CitySeed("singapore", "新加坡", "Singapore", "新加坡", "新加坡", 1.3521, 103.8198, "Asia/Singapore", "SIN",
             in_curated=True, in_offline=True, worldpack_theme="courtyard_sage", worldpack_backdrop="urban_terrace",
             worldpack_aliases=("singapore",), in_offline_geo=True),
    CitySeed("bangkok", "曼谷", "Bangkok", "泰国", "泰国", 13.7563, 100.5018, "Asia/Bangkok", "BKK",
             in_offline=True),
    CitySeed("kuala_lumpur", "吉隆坡", "Kuala Lumpur", "马来西亚", "马来西亚", 3.1390, 101.6869, "Asia/Kuala_Lumpur", "KUL",
             in_offline=True),
    CitySeed("dubai", "迪拜", "Dubai", "阿联酋", "阿联酋", 25.2048, 55.2708, "Asia/Dubai", "DXB",
             in_offline=True),
    # Europe
    CitySeed("zurich", "苏黎世", "Zurich", "瑞士", "瑞士", 47.3769, 8.5417, "Europe/Zurich", "ZRH",
             in_curated=True, in_offline=True, worldpack_theme="classical_copper", worldpack_backdrop="waterside_park",
             worldpack_aliases=("zurich",), in_offline_geo=True),
    CitySeed("geneva", "日内瓦", "Geneva", "瑞士", "瑞士", 46.2044, 6.1432, "Europe/Zurich", "GVA",
             in_offline=True),
    CitySeed("paris", "巴黎", "Paris", "法国", "法国", 48.8566, 2.3522, "Europe/Paris", "CDG",
             in_curated=True, in_offline=True, worldpack_theme="classical_copper", worldpack_backdrop="corner_cafe",
             worldpack_aliases=("paris",), in_offline_geo=True),
    CitySeed("london", "伦敦", "London", "英国", "英国", 51.5074, -0.1278, "Europe/London", "LHR",
             in_curated=True, in_offline=True, worldpack_theme="classical_copper", worldpack_backdrop="corner_cafe",
             worldpack_aliases=("london",), in_offline_geo=True),
    CitySeed("edinburgh", "爱丁堡", "Edinburgh", "英国", "英国", 55.9533, -3.1883, "Europe/London", "EDI",
             in_offline=True),
    CitySeed("dublin", "都柏林", "Dublin", "爱尔兰", "爱尔兰", 53.3498, -6.2603, "Europe/Dublin", "DUB",
             in_offline=True),
    CitySeed("berlin", "柏林", "Berlin", "德国", "德国", 52.5200, 13.4050, "Europe/Berlin", "BER",
             in_offline=True, in_offline_geo=True),
    CitySeed("munich", "慕尼黑", "Munich", "德国", "德国", 48.1351, 11.5820, "Europe/Berlin", "MUC",
             in_offline=True, in_offline_geo=True),
    CitySeed("prague", "布拉格", "Prague", "捷克", "捷克", 50.0755, 14.4378, "Europe/Prague", "PRG",
             in_offline=True, worldpack_theme="dusk_amber", worldpack_backdrop="classical_copper", in_offline_geo=True),
    CitySeed("budapest", "布达佩斯", "Budapest", "匈牙利", "匈牙利", 47.4979, 19.0402, "Europe/Budapest", "BUD",
             in_offline=True),
    CitySeed("warsaw", "华沙", "Warsaw", "波兰", "波兰", 52.2297, 21.0122, "Europe/Warsaw", "WAW",
             in_offline=True),
    CitySeed("rome", "罗马", "Rome", "意大利", "意大利", 41.9028, 12.4964, "Europe/Rome", "FCO",
             in_offline=True),
    CitySeed("milan", "米兰", "Milan", "意大利", "意大利", 45.4642, 9.1900, "Europe/Rome", "MXP",
             in_offline=True),
    CitySeed("venice", "威尼斯", "Venice", "意大利", "意大利", 45.4408, 12.3155, "Europe/Rome", "VCE",
             in_offline=True),
    CitySeed("florence", "佛罗伦萨", "Florence", "意大利", "意大利", 43.7696, 11.2558, "Europe/Rome", "FLR",
             in_offline=True),
    CitySeed("barcelona", "巴塞罗那", "Barcelona", "西班牙", "西班牙", 41.3874, 2.1686, "Europe/Madrid", "BCN",
             in_offline=True),
    CitySeed("madrid", "马德里", "Madrid", "西班牙", "西班牙", 40.4168, -3.7038, "Europe/Madrid", "MAD",
             in_offline=True),
    CitySeed("lisbon", "里斯本", "Lisbon", "葡萄牙", "葡萄牙", 38.7223, -9.1393, "Europe/Lisbon", "LIS",
             in_offline=True),
    CitySeed("amsterdam", "阿姆斯特丹", "Amsterdam", "荷兰", "荷兰", 52.3676, 4.9041, "Europe/Amsterdam", "AMS",
             in_offline=True),
    CitySeed("brussels", "布鲁塞尔", "Brussels", "比利时", "比利时", 50.8503, 4.3517, "Europe/Brussels", "BRU",
             in_offline=True),
    CitySeed("stockholm", "斯德哥尔摩", "Stockholm", "瑞典", "瑞典", 59.3293, 18.0686, "Europe/Stockholm", "ARN",
             in_offline=True),
    CitySeed("copenhagen", "哥本哈根", "Copenhagen", "丹麦", "丹麦", 55.6761, 12.5683, "Europe/Copenhagen", "CPH",
             in_offline=True),
    CitySeed("oslo", "奥斯陆", "Oslo", "挪威", "挪威", 59.9139, 10.7522, "Europe/Oslo", "OSL",
             in_offline=True),
    CitySeed("helsinki", "赫尔辛基", "Helsinki", "芬兰", "芬兰", 60.1699, 24.9384, "Europe/Helsinki", "HEL",
             in_offline=True),
    CitySeed("athens", "雅典", "Athens", "希腊", "希腊", 37.9838, 23.7275, "Europe/Athens", "ATH",
             in_offline=True),
    CitySeed("istanbul", "伊斯坦布尔", "Istanbul", "土耳其", "土耳其", 41.0082, 28.9784, "Europe/Istanbul", "IST",
             in_offline=True),
    CitySeed("reykjavik", "雷克雅未克", "Reykjavik", "冰岛", "冰岛", 64.1466, -21.9426, "Atlantic/Reykjavik", "KEF",
             in_offline=True),
    # Americas, Oceania, Africa
    CitySeed("new_york", "纽约", "New York", "美国", "美国 · 纽约", 40.7128, -74.0060, "America/New_York", "JFK",
             in_curated=True, in_offline=True, in_offline_geo=True),
    CitySeed("san_francisco", "旧金山", "San Francisco", "美国", "美国 · 加州", 37.7749, -122.4194, "America/Los_Angeles", "SFO",
             in_curated=True, in_offline=True, worldpack_theme="dusk_amber", worldpack_backdrop="coastal_pier", in_offline_geo=True),
    CitySeed("los_angeles", "洛杉矶", "Los Angeles", "美国", "美国 · 加州", 34.0522, -118.2437, "America/Los_Angeles", "LAX",
             in_offline=True),
    CitySeed("chicago", "芝加哥", "Chicago", "美国", "美国 · 伊利诺伊", 41.8781, -87.6298, "America/Chicago", "ORD",
             in_offline=True),
    CitySeed("seattle", "西雅图", "Seattle", "美国", "美国 · 华盛顿", 47.6062, -122.3321, "America/Los_Angeles", "SEA",
             in_offline=True),
    CitySeed("boston", "波士顿", "Boston", "美国", "美国 · 马萨诸塞", 42.3601, -71.0589, "America/New_York", "BOS",
             in_offline=True),
    CitySeed("toronto", "多伦多", "Toronto", "加拿大", "加拿大", 43.6532, -79.3832, "America/Toronto", "YYZ",
             in_offline=True),
    CitySeed("vancouver", "温哥华", "Vancouver", "加拿大", "加拿大", 49.2827, -123.1207, "America/Vancouver", "YVR",
             in_curated=True, in_offline=True),
    CitySeed("sydney", "悉尼", "Sydney", "澳大利亚", "澳大利亚", -33.8688, 151.2093, "Australia/Sydney", "SYD",
             in_curated=True, in_offline=True, worldpack_theme="muji_paper", worldpack_backdrop="coastal_pier", in_offline_geo=True),
    CitySeed("melbourne", "墨尔本", "Melbourne", "澳大利亚", "澳大利亚", -37.8136, 144.9631, "Australia/Melbourne", "MEL",
             in_offline=True),
    CitySeed("auckland", "奥克兰", "Auckland", "新西兰", "新西兰", -36.8509, 174.7645, "Pacific/Auckland", "AKL",
             in_offline=True, in_offline_geo=True),
    CitySeed("cairo", "开罗", "Cairo", "埃及", "埃及", 30.0444, 31.2357, "Africa/Cairo", "CAI",
             in_offline=True),
    CitySeed("cape_town", "开普敦", "Cape Town", "南非", "南非", -33.9249, 18.4241, "Africa/Johannesburg", "CPT",
             in_offline=True),
    CitySeed("buenos_aires", "布宜诺斯艾利斯", "Buenos Aires", "阿根廷", "阿根廷", -34.6037, -58.3816, "America/Argentina/Buenos_Aires", "EZE",
             in_offline=True),
)

_BY_ID: dict[str, CitySeed] = {c.id: c for c in CANONICAL_CITY_SEEDS}

# Preserve exact legacy ordering for each consumer view
_CURATED_ORDER: tuple[str, ...] = (
    "beijing", "shanghai", "hangzhou", "shenzhen", "guangzhou", "chengdu", "chongqing", "nanjing", "wuhan", "suzhou",
    "tianjin", "qingdao", "changsha", "xiamen", "harbin", "lhasa", "kunming", "dalian", "ningbo", "zhengzhou",
    "jinan", "shenyang", "fuzhou", "hefei", "guiyang", "nanning", "urumqi", "hong_kong", "taipei", "tokyo",
    "kyoto", "osaka", "seoul", "singapore", "london", "paris", "zurich", "new_york", "san_francisco", "vancouver",
    "sydney",
)

_OFFLINE_PACK_ORDER: tuple[str, ...] = (
    "shanghai", "beijing", "chengdu", "chongqing", "guangzhou", "shenzhen", "hangzhou", "nanjing", "suzhou", "wuhan",
    "xiamen", "qingdao", "tianjin", "changsha", "kunming", "harbin", "dalian", "hong_kong", "macau", "taipei",
    "tokyo", "kyoto", "osaka", "sapporo", "fukuoka", "seoul", "busan", "singapore", "bangkok", "kuala_lumpur",
    "dubai", "zurich", "geneva", "paris", "london", "edinburgh", "dublin", "berlin", "munich", "prague",
    "budapest", "warsaw", "rome", "milan", "venice", "florence", "barcelona", "madrid", "lisbon", "amsterdam",
    "brussels", "stockholm", "copenhagen", "oslo", "helsinki", "athens", "istanbul", "new_york", "san_francisco",
    "los_angeles", "chicago", "seattle", "boston", "toronto", "vancouver", "sydney", "melbourne", "auckland",
    "reykjavik", "cairo", "cape_town", "buenos_aires",
)

_WORLDPACK_ORDER: tuple[str, ...] = (
    "kyoto", "osaka", "sapporo", "paris", "zurich", "prague", "shanghai", "beijing", "hangzhou", "qingdao",
    "xiamen", "dali", "chengdu", "singapore", "london", "seoul", "san_francisco", "sydney",
)


def build_curated_cities() -> tuple[dict[str, Any], ...]:
    """Projection for :attr:`core.geo_gateway.GeoGateway._CURATED_CITIES`."""
    return tuple(
        {
            "name": _BY_ID[cid].name,
            "city": _BY_ID[cid].name,
            "region": _BY_ID[cid].region,
            "lat": _BY_ID[cid].lat,
            "lng": _BY_ID[cid].lng,
            "timezone": _BY_ID[cid].timezone,
        }
        for cid in _CURATED_ORDER
    )


def build_offline_pack_cities() -> tuple[dict[str, Any], ...]:
    """Projection for :data:`core.offline_packs.CURATED_OFFLINE_CITIES`."""
    out: list[dict[str, Any]] = []
    for cid in _OFFLINE_PACK_ORDER:
        c = _BY_ID[cid]
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "en": c.en,
                "country": c.country,
                "lat": c.offline_lat if c.offline_lat is not None else c.lat,
                "lng": c.offline_lng if c.offline_lng is not None else c.lng,
            }
        )
    return tuple(out)


def build_worldpack_city_seeds() -> dict[str, dict[str, Any]]:
    """Projection for :data:`core.worldpack._REAL_CITY_SEEDS`."""
    seeds: dict[str, dict[str, Any]] = {}
    for cid in _WORLDPACK_ORDER:
        c = _BY_ID[cid]
        entry = {
            "city": c.name,
            "region": c.country,
            "lat": c.lat,
            "lng": c.lng,
            "tz": c.worldpack_tz or c.timezone,
            "theme": c.worldpack_theme or "muji_paper",
            "backdrop": c.worldpack_backdrop or "urban_terrace",
        }
        seeds[c.name] = dict(entry)
        for alias in c.worldpack_aliases:
            seeds[alias] = dict(entry)
    return seeds


def build_offline_world_geo_cities() -> list[dict[str, Any]]:
    """Projection matching the canonical ``cities`` array in offline world geo payloads."""
    return [
        {
            "id": c.id,
            "name": c.name,
            "en": c.en,
            "lat": c.lat,
            "lng": c.lng,
            "tz": c.timezone,
            "airport": c.airport,
        }
        for c in CANONICAL_CITY_SEEDS
        if c.in_offline_geo
    ]


def lookup_city_seed(query: str) -> CitySeed | None:
    """Lookup a city by Chinese name, English name, or slug id (case-insensitive)."""
    q = str(query or "").strip().lower()
    if not q:
        return None
    if len(q) > 2 and q.endswith("市"):
        q = q[:-1]
    for c in CANONICAL_CITY_SEEDS:
        if q in (c.id, c.name.lower(), c.en.lower()):
            return c
    return None


CURATED_CITIES: tuple[dict[str, Any], ...] = build_curated_cities()
CURATED_OFFLINE_CITIES: tuple[dict[str, Any], ...] = build_offline_pack_cities()
REAL_CITY_SEEDS: dict[str, dict[str, Any]] = build_worldpack_city_seeds()
