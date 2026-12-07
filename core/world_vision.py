"""AI Vision auto-enrichment for uploaded custom/virtual world maps.

Pure ``core/`` module (ZERO AstrBot hard imports):
- Builds a strict JSON-only prompt for any vision-capable LLM callable to analyze
  an uploaded custom world map image (fantasy continent, sci-fi ark routes, RPG map,
  campus map, etc.) and propose normalized ``(x_pct, y_pct)`` landmarks, regions,
  non-spoiler summaries, transit routes, and recommended home/mobile-base dock.
- Validates and clamps every returned coordinate/enum so results can be safely
  loaded into **Draft Preview Mode** (never blindly overwriting persisted data).
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping
from typing import Any

from .world_generator import extract_json_object
from .world_models import new_id

logger = logging.getLogger(__name__)

VALID_LANDMARK_KINDS: frozenset[str] = frozenset({
    "home",
    "landmark",
    "studio",
    "cafe",
    "teahouse",
    "park",
    "bookstore",
    "library",
    "station",
    "airport",
    "hotel",
    "tower",
})

VALID_TRANSIT_MODES: frozenset[str] = frozenset({
    "walk",
    "tram",
    "subway",
    "rail",
    "flight",
    "car",
    "ferry",
})

VALID_FOG_STATES: frozenset[str] = frozenset({"home", "visited", "heard"})

VISION_MAP_SYSTEM_PROMPT = """你是一位世界级的奇幻/科幻/游戏地图制图师与互动空间架构师。
请仔细观察用户上传的世界地图图片，结合提供的世界名称或背景简介，识别图中的主要区域、城邦、港口、地形地标与潜在交通航线，并输出一个严格合法的纯 JSON 对象（严禁任何 Markdown 解释文字或注释）。

JSON 必须严格遵循以下结构：
{
  "world_title": "识别或提炼出的世界名称（简短优美）",
  "tagline": "一句氛围副标题",
  "recommended_home_id": "p_1",
  "places": [
    {
      "place_id": "p_1",
      "name": "地标或城邦名称",
      "city": "所属区域或地区名",
      "kind": "home | landmark | station | park | cafe | tower | hotel | studio | bookstore | airport",
      "x_pct": 0.42,
      "y_pct": 0.51,
      "fog_state": "home | visited | heard",
      "weather_vibe": "晴朗微风 / 海岸薄雾 / 高原清冷 等短语",
      "summary": "一句无剧透的环境与氛围简介（12-36字）"
    }
  ],
  "routes": [
    {
      "from_place_id": "p_1",
      "to_place_id": "p_2",
      "mode": "rail | walk | tram | car | ferry | flight",
      "duration_min": 35,
      "label": "路线名称（如：东线陆行舰航道 / 海岸栈道）"
    }
  ]
}

硬性规范：
1. 识别 5–10 个分布在画面不同区域的关键地点，x_pct 和 y_pct 为归一化坐标（0.05–0.95，原点在图片左上角），必须精准落在图片对应的地标/城邦/地形位置上！
2. 至少指定 1 个推荐常驻居所/基地（kind="home", fog_state="home"），并保留 1–2 个远方待探索地点（fog_state="heard"，简介绝不剧透）。
3. 生成 4–10 条连接相邻地标的合理路线（from_place_id 与 to_place_id 必须来自 places）。
4. 只返回合法 JSON，禁止输出多余说明。"""


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def normalize_vision_map_proposal(
    raw: Mapping[str, Any],
    *,
    world_id: str,
    fallback_world_name: str = "",
) -> dict[str, Any]:
    """Validate and normalize an AI Vision map analysis payload into a clean draft."""
    raw_places = raw.get("places")
    if not isinstance(raw_places, list) or not raw_places:
        raise ValueError("视觉模型未返回可识别的地标列表。")

    places: list[dict[str, Any]] = []
    id_remap: dict[str, str] = {}
    seen_ids: set[str] = set()

    for idx, item in enumerate(raw_places[:16], 1):
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()[:36]
        if not name:
            continue
        raw_id = str(item.get("place_id") or item.get("id") or f"p_{idx}").strip()
        pid = f"{world_id}:vis_{idx}_{new_id('p')[-5:]}"
        while pid in seen_ids:
            pid = f"{world_id}:vis_{new_id('p')[-6:]}"
        seen_ids.add(pid)
        id_remap[raw_id] = pid
        id_remap[name] = pid

        try:
            x_raw = float(item.get("x_pct", item.get("canvas_x", item.get("x", 0.5))))
            y_raw = float(item.get("y_pct", item.get("canvas_y", item.get("y", 0.5))))
        except (TypeError, ValueError):
            x_raw, y_raw = 0.5, 0.5
        # Handle percentage 0..100 gracefully
        if x_raw > 1.0:
            x_raw = x_raw / 100.0
        if y_raw > 1.0:
            y_raw = y_raw / 100.0
        x_pct = round(_clamp(x_raw, 0.05, 0.95), 4)
        y_pct = round(_clamp(y_raw, 0.06, 0.94), 4)

        kind = str(item.get("kind") or item.get("category") or "landmark").strip().lower()
        if kind not in VALID_LANDMARK_KINDS:
            kind = "landmark"
        fog_state = str(item.get("fog_state") or ("home" if kind == "home" else "visited")).strip().lower()
        if fog_state not in VALID_FOG_STATES:
            fog_state = "visited"

        city = str(item.get("city") or item.get("region") or "").strip()[:28]
        weather_vibe = str(item.get("weather_vibe") or "").strip()[:28]
        summary = str(item.get("summary") or item.get("description") or "").strip()[:120]
        if not summary:
            summary = f"{city or '地图区域'}内的关键停靠地标。"

        places.append({
            "place_id": pid,
            "name": name,
            "city": city,
            "region_name": city,
            "kind": kind,
            "x_pct": x_pct,
            "y_pct": y_pct,
            "canvas_x": x_pct,
            "canvas_y": y_pct,
            "fog_state": fog_state,
            "weather_vibe": weather_vibe,
            "summary": summary,
            "subtitle": weather_vibe or city,
            "indoor_or_outdoor": "indoor" if kind in ("home", "cafe", "bookstore", "library", "hotel", "studio") else "outdoor",
            "is_home": kind == "home" or fog_state == "home",
        })

    if not places:
        raise ValueError("视觉模型返回的地标缺少有效名称。")

    # Ensure at least one recommended home / base dock
    rec_raw = str(raw.get("recommended_home_id") or "").strip()
    rec_home_id = id_remap.get(rec_raw, "")
    if not rec_home_id:
        home_entry = next((p for p in places if p["is_home"]), None)
        if home_entry is None:
            places[0]["is_home"] = True
            places[0]["kind"] = "home"
            places[0]["fog_state"] = "home"
            rec_home_id = places[0]["place_id"]
        else:
            rec_home_id = home_entry["place_id"]
    else:
        for p in places:
            if p["place_id"] == rec_home_id:
                p["is_home"] = True
                p["fog_state"] = "home"

    routes: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    raw_routes = raw.get("routes") if isinstance(raw.get("routes"), list) else []
    for r in raw_routes[:24]:
        if not isinstance(r, Mapping):
            continue
        src = id_remap.get(str(r.get("from_place_id") or r.get("from") or "").strip(), "")
        dst = id_remap.get(str(r.get("to_place_id") or r.get("to") or "").strip(), "")
        if not src or not dst or src == dst:
            continue
        pair = (min(src, dst), max(src, dst))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        mode = str(r.get("mode") or "rail").strip().lower()
        if mode not in VALID_TRANSIT_MODES:
            mode = "rail"
        try:
            dur = float(r.get("duration_min", r.get("duration_minutes", 30)))
        except (TypeError, ValueError):
            dur = 30.0
        dur = round(_clamp(dur, 3.0, 480.0), 1)
        label = str(r.get("label") or "").strip()[:32] or "星图航线"
        routes.append({
            "edge_id": f"edge:{src}->{dst}",
            "from_place_id": src,
            "to_place_id": dst,
            "mode": mode,
            "duration_min": dur,
            "duration_minutes": dur,
            "label": label,
        })

    # If vision returned places without routes, connect home to nearest neighbors cleanly
    if not routes and len(places) > 1:
        home_p = next((p for p in places if p["place_id"] == rec_home_id), places[0])
        for other in places:
            if other["place_id"] == home_p["place_id"]:
                continue
            routes.append({
                "edge_id": f"edge:{home_p['place_id']}->{other['place_id']}",
                "from_place_id": home_p["place_id"],
                "to_place_id": other["place_id"],
                "mode": "rail",
                "duration_min": 35.0,
                "duration_minutes": 35.0,
                "label": f"前往{other['name']}",
            })

    return {
        "world_title": str(raw.get("world_title") or fallback_world_name or "自设异界地图").strip()[:40],
        "tagline": str(raw.get("tagline") or "").strip()[:72],
        "recommended_home_id": rec_home_id,
        "places": places,
        "routes": routes,
    }


async def analyze_world_map_with_vision(
    *,
    image_ref: str,
    world_id: str,
    world_name: str = "",
    user_context: str = "",
    persona_hint: str = "",
    vision_llm_callable: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Invoke host Vision LLM safely and return a validated draft proposal (never crashes)."""
    if not image_ref:
        return {
            "ok": False,
            "vision_available": False,
            "message": "请先上传一张自定义世界地图底图，再使用 AI 识图自动标注。",
        }
    if not callable(vision_llm_callable):
        return {
            "ok": False,
            "vision_available": False,
            "message": "当前未检测到支持视觉识图的大模型提供方；你可以直接点击「编辑世界地图」手动标点连线，或在 AstrBot 配置多模态对话模型后再试。",
        }

    prompt_parts = [f"当前世界名称：{world_name or '未命名自设世界'}"]
    if user_context:
        prompt_parts.append(f"用户补充说明：{user_context[:600]}")
    if persona_hint:
        prompt_parts.append(f"同伴人设背景参考：{persona_hint[:600]}")
    prompt_parts.append("请严格识别图中的真实地理位置与文字标注，输出纯 JSON 草案。")
    user_prompt = "\n".join(prompt_parts)

    try:
        res = vision_llm_callable(VISION_MAP_SYSTEM_PROMPT, user_prompt, [image_ref])
        if inspect.isawaitable(res):
            res = await res
        raw_text = str(res or "").strip()
        if not raw_text:
            return {
                "ok": False,
                "vision_available": False,
                "message": "当前对话模型暂未返回识图结果（可能不支持多模态图片输入）；你仍可使用「编辑世界地图」自由手动标点与连线。",
            }
        parsed = extract_json_object(raw_text)
        proposal = normalize_vision_map_proposal(
            parsed,
            world_id=world_id,
            fallback_world_name=world_name,
        )
        return {
            "ok": True,
            "vision_available": True,
            "draft": proposal,
            "message": f"AI 已识别 {len(proposal['places'])} 处地标与 {len(proposal['routes'])} 条路线，已载入预览草案，微调后点击「保存世界修改」生效。",
        }
    except Exception as exc:
        logger.debug("Vision map analysis graceful fallback: %s", exc)
        return {
            "ok": False,
            "vision_available": False,
            "message": f"AI 识图暂不可用（{exc}），你可以直接使用「编辑世界地图」手动添加地标与路线。",
        }
