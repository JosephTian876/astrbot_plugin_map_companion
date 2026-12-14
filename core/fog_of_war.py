"""Epistemic fog-of-war progression and Chinese familiarity badges.

Progression ladder:
    ``hidden`` -> ``heard`` -> ``visited`` -> ``home``
Familiarity score grows monotonically inside ``[0.0, 1.0]``.
"""

from __future__ import annotations

import math
from dataclasses import replace

from .coord_transform import haversine_km

from .world_models import PlaceNode

FOG_ORDER: dict[str, int] = {
    "hidden": 0,
    "heard": 1,
    "visited": 2,
    "home": 3,
}

WORLD_FAMILIARITY_LABELS: dict[str, str] = {
    "all_known": "全部熟知",
    "mostly_known": "大致熟知",
    "fog_explore": "未知探索",
}


def normalize_world_familiarity(raw: str | None) -> str:
    val = str(raw or "mostly_known").strip().lower()
    return val if val in WORLD_FAMILIARITY_LABELS else "mostly_known"


def resolve_discovered_place_ids(
    places: list[PlaceNode],
    *,
    existing_ids: list[str] | tuple[str, ...] | None = None,
    current_place_id: str | None = None,
) -> list[str]:
    """Compute canonical deduplicated list of discovered place IDs for a world."""
    seen: list[str] = []
    seen_set: set[str] = set()
    valid_ids = {p.place_id for p in places}

    def _add(pid: str | None) -> None:
        clean = str(pid or "").strip()
        if not clean or clean in seen_set:
            return
        if valid_ids and clean not in valid_ids:
            return
        seen_set.add(clean)
        seen.append(clean)

    for pid in existing_ids or ():
        _add(pid)
    if current_place_id:
        _add(current_place_id)
    for place in places:
        if place.fog_state == "home":
            _add(place.place_id)
    if not seen and places:
        for place in places:
            if place.fog_state in ("home", "visited") or place.visit_count > 0:
                _add(place.place_id)
        if not seen:
            _add(places[0].place_id)
    return seen


def is_place_discovered(
    place: PlaceNode,
    *,
    world_familiarity: str = "mostly_known",
    discovered_place_ids: set[str] | list[str] | tuple[str, ...] | None = None,
) -> bool:
    """Return whether ``place`` is currently revealed/clear under the world's familiarity mode."""
    mode = normalize_world_familiarity(world_familiarity)
    if mode == "all_known":
        return True
    disc_set = discovered_place_ids if isinstance(discovered_place_ids, set) else set(discovered_place_ids or ())
    if mode == "fog_explore":
        return place.fog_state == "home" or place.place_id in disc_set
    # Default: mostly_known — home/visited/discovered are clear; heard/hidden remain misted
    if place.fog_state in ("home", "visited") or place.place_id in disc_set:
        return True
    return False


def visible_by_distance(
    places: list[PlaceNode], current: PlaceNode, *, world_mode: str, familiarity: str,
    discovered_place_ids, public: bool = False,
) -> list[PlaceNode]:
    """One visibility filter for nearby hints, scene tools and suggested routes."""
    revealed = set(discovered_place_ids or ())
    revealed.add(current.place_id)
    known = [
        p for p in places if not (public and p.kind == "wishlist")
        and is_place_discovered(p, world_familiarity=familiarity, discovered_place_ids=revealed)
    ]

    def distance(p):
        if world_mode == "real":
            return haversine_km(current.lat, current.lng, p.lat, p.lng)
        return math.hypot(current.canvas_x - p.canvas_x, current.canvas_y - p.canvas_y)

    return sorted(known, key=lambda p: (distance(p), p.place_id))


def build_anti_spoiler_hint(
    world_familiarity: str,
    *,
    undiscovered_count: int = 0,
) -> str:
    """Return a concise Chinese anti-spoiler instruction for companion chat bridges."""
    mode = normalize_world_familiarity(world_familiarity)
    if mode == "all_known":
        return ""
    if mode == "fog_explore":
        if undiscovered_count > 0:
            return (
                f"当前世界处于「未知探索」模式（尚有 {undiscovered_count} 处未踏足迷雾地点）："
                "严禁提前剧透未抵达地点的内部细节、隐藏剧情或未点亮地标，仅依据已亲访点亮区域自然对话。"
            )
        return "当前世界处于「未知探索」模式：仅围绕已点亮探索过的区域自然对话，严禁剧透未知地点。"
    if undiscovered_count > 0:
        return "对尚未亲访的地点仅保留模糊传闻印象，切勿细述未到访过的场景细节。"
    return ""


def discover_place(place: PlaceNode) -> PlaceNode:
    """Promote a ``hidden`` place to ``heard`` without erasing higher states."""
    if FOG_ORDER.get(place.fog_state, 0) < FOG_ORDER["heard"]:
        return replace(
            place,
            fog_state="heard",
            familiarity_score=max(place.familiarity_score, 0.12),
        )
    return place


def promote_to_home(place: PlaceNode) -> PlaceNode:
    """Mark a place as the character's permanent home base."""
    return replace(
        place,
        fog_state="home",
        familiarity_score=max(place.familiarity_score, 0.96),
        visit_count=max(place.visit_count, 1),
    )


def compute_next_familiarity(current_score: float, visit_count_after: int, fog_state: str) -> float:
    """Compute smooth asymptotic familiarity growth in [0.0, 1.0]."""
    if fog_state == "home":
        return 1.0
    score = max(0.0, min(1.0, float(current_score)))
    if visit_count_after <= 1:
        return round(max(score, 0.28), 4)
    gain = (1.0 - score) * 0.22 + 0.03
    return round(min(1.0, score + gain), 4)


def record_visit(place: PlaceNode, increment: int = 1) -> tuple[PlaceNode, bool]:
    """Record a visit to ``place`` and return ``(updated_place, is_first_visit)``.

    ``is_first_visit`` is True when the place transitioned out of ``hidden`` or
    ``heard`` (or had ``visit_count == 0``) into ``visited``/``home``.
    """
    steps = max(1, int(increment))
    was_unvisited = place.fog_state in ("hidden", "heard") or place.visit_count <= 0
    new_visits = place.visit_count + steps
    new_fog = "home" if place.fog_state == "home" or place.kind == "home" else "visited"
    new_score = place.familiarity_score
    for i in range(steps):
        new_score = compute_next_familiarity(new_score, place.visit_count + i + 1, new_fog)

    updated = replace(
        place,
        fog_state=new_fog,
        visit_count=new_visits,
        familiarity_score=new_score,
    )
    return updated, was_unvisited


def format_familiarity_label(
    fog_state: str,
    familiarity_score: float,
    visit_count: int,
) -> str:
    """Return a concise Chinese familiarity badge matching the UI contract."""
    state = (fog_state or "heard").lower()
    score = max(0.0, min(1.0, float(familiarity_score)))
    visits = max(0, int(visit_count))

    if state == "home":
        return "常驻小家"
    if state == "hidden":
        return "未知迷雾"
    if state == "heard" or visits == 0:
        return "未曾踏足 · 迷雾探索中"
    if visits == 1 or score < 0.30:
        return "初次踏足"
    if score < 0.55:
        return "初有印象"
    if score < 0.80:
        return "渐趋熟悉"
    return f"熟知地标 · 第 {visits} 次到访"
