"""Canonical shared routine/outing constants for ``core/``.

Pure stdlib module shared by :mod:`core.living_routine` and :mod:`core.sleep_sync`
so structured outing-to-place mappings have a single source of truth.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .prototype_router import SemanticPrototypeRouter

OUTING_KIND_TO_PLACE_KINDS: dict[str, tuple[str, ...]] = {
    "cafe": ("cafe", "teahouse", "bakery"),
    "dining": ("cafe", "restaurant", "dining", "teahouse", "market"),
    "walk": ("park", "beach", "harbor", "plaza", "landmark"),
    "outing": ("park", "cafe", "plaza", "landmark"),
    "errand": ("market", "bookstore", "shop", "plaza"),
    "social": ("cafe", "plaza", "park", "teahouse", "museum"),
    "transit": ("station", "airport", "harbor", "landmark", "plaza"),
    "commute": ("station", "airport", "harbor", "landmark", "plaza"),
    "travel": ("airport", "station", "harbor", "landmark", "beach"),
    "bookstore": ("bookstore", "library"),
    "library": ("library", "bookstore"),
    "park": ("park", "garden", "beach"),
    "teahouse": ("teahouse", "cafe"),
    "beach": ("beach", "harbor", "coast"),
    "museum": ("museum", "gallery"),
    "market": ("market", "shop", "plaza"),
    "studio": ("studio", "gallery"),
}

# Authoritative 12-item room_category vocabulary emitted by private_companion.
AUTHORITATIVE_ROOM_CATEGORIES: frozenset[str] = frozenset({
    "bedroom",
    "living_room",
    "kitchen",
    "study",
    "balcony",
    "bathroom",
    "music",
    "yard",
    "cafe",
    "outing",
    "commute",
    "other",
})

# Canonical room kind/id aliases (shared across indoor room resolution & schedule mapping).
SPATIAL_ROOM_ALIASES: dict[str, str] = {
    "living_room": "living",
    "lounge": "living",
    "salon": "living",
    "piano_room": "music",
    "music_room": "music",
    "practice_room": "music",
    "dining_room": "kitchen",
    "dining": "kitchen",
    "tea_room": "kitchen",
    "terrace": "balcony",
    "courtyard": "balcony",
    "yard": "balcony",
    "garden": "balcony",
    "atelier": "studio",
    "office": "study",
    "library": "study",
    "bath": "bathroom",
    "washroom": "bathroom",
    "outing": "outdoor",
    "commute": "transit",
}

CANONICAL_INDOOR_CATEGORIES: frozenset[str] = frozenset({
    "bedroom",
    "living",
    "kitchen",
    "study",
    "balcony",
    "bathroom",
    "music",
    "studio",
})

CANONICAL_OUTDOOR_CATEGORIES: frozenset[str] = frozenset({
    "cafe",
    "outdoor",
    "transit",
})

# Authoritative private_companion activity_kind -> (category, prefer_outdoor, outing_kind).
ACTIVITY_KIND_TO_ROUTINE: dict[str, tuple[str, bool, str]] = {
    "sleep": ("bedroom", False, ""),
    "nap": ("bedroom", False, ""),
    "rest_sleep": ("bedroom", False, ""),
    "wake": ("bedroom", False, "stay_in"),
    "meal": ("kitchen", False, "stay_in"),
    "post_meal": ("living", False, "stay_in"),
    "reading": ("study", False, "stay_in"),
    "writing": ("study", False, "stay_in"),
    "focus": ("study", False, "stay_in"),
    "study": ("study", False, "stay_in"),
    "work": ("study", False, "stay_in"),
    "music": ("music", False, "stay_in"),
    "practice": ("music", False, "stay_in"),
    "studio": ("studio", False, "stay_in"),
    "art": ("studio", False, "stay_in"),
    "craft": ("studio", False, "stay_in"),
    "bath": ("bathroom", False, "stay_in"),
    "grooming": ("bathroom", False, "stay_in"),
    "skincare": ("bathroom", False, "stay_in"),
    "leisure": ("living", False, "stay_in"),
    "relax": ("living", False, "stay_in"),
    "chore": ("living", False, "stay_in"),
    "home": ("living", False, "stay_in"),
    "stay_in": ("living", False, "stay_in"),
    "stay_home": ("living", False, "stay_in"),
    "outing": ("outing", True, "walk"),
    "walk": ("outing", True, "walk"),
    "stroll": ("outing", True, "walk"),
    "cafe": ("outing", True, "cafe"),
    "dining": ("outing", True, "dining"),
    "errand": ("outing", True, "errand"),
    "social": ("outing", True, "social"),
    "commute": ("outing", True, "transit"),
    "transit": ("outing", True, "transit"),
    "travel": ("outing", True, "travel"),
}

SPATIAL_ROOM_FURNITURE: dict[str, tuple[str, ...]] = {
    "bedroom": ("bed",),
    "music": ("piano",),
    "studio": ("easel", "alchemy_desk"),
    "study": ("desk", "bookshelf"),
    "kitchen": ("kitchen_counter", "dining_table", "tea_table"),
    "living": ("sofa", "armchair", "rug"),
    "balcony": ("telescope", "plant"),
    "bathroom": ("bathtub", "sink"),
}


def normalize_room_category(raw: Any) -> str:
    """Normalize a canonical companion / map ``room_category`` enum into canonical map category."""
    token = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not token:
        return ""
    mapped = SPATIAL_ROOM_ALIASES.get(token, token)
    if mapped in CANONICAL_INDOOR_CATEGORIES or mapped in CANONICAL_OUTDOOR_CATEGORIES or mapped == "other":
        return mapped
    return ""


_ROOM_NAME_SPLIT_RE = re.compile(r"[\s/·•\-—|()（）]+")


def infer_indoor_category_from_text(
    *texts: str,
    prototype_router: SemanticPrototypeRouter | None = None,
    query_vector: Sequence[float] | None = None,
) -> str:
    """Resolve canonical indoor category strictly via exact enum token or prototype router.

    ZERO free-text substring keyword lexicons: arbitrary phrases like
    ``"French restaurant"`` or ``"forest walk"`` strictly Fail Open (return ``""``).
    """
    for raw in texts:
        token = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
        if not token:
            continue
        norm = normalize_room_category(token)
        if norm in CANONICAL_INDOOR_CATEGORIES:
            return norm
    if prototype_router is not None:
        match = (
            prototype_router.match_vector(query_vector)
            if query_vector is not None
            else prototype_router.match_text(" ".join(str(t or "").strip() for t in texts if str(t or "").strip()))
        )
        if match is not None:
            norm = normalize_room_category(match.route)
            if norm in CANONICAL_INDOOR_CATEGORIES:
                return norm
    return ""


def infer_outdoor_kind_from_text(
    *texts: str,
    prototype_router: SemanticPrototypeRouter | None = None,
    query_vector: Sequence[float] | None = None,
) -> str:
    """Resolve canonical outdoor kind strictly via exact enum token or prototype router (Fail-Open)."""
    for raw in texts:
        token = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
        if not token:
            continue
        if token in OUTING_KIND_TO_PLACE_KINDS:
            return "walk" if token == "outing" else ("transit" if token == "commute" else token)
        norm = normalize_room_category(token)
        if norm in CANONICAL_OUTDOOR_CATEGORIES:
            return "walk" if norm == "outdoor" else norm
    if prototype_router is not None:
        match = (
            prototype_router.match_vector(query_vector)
            if query_vector is not None
            else prototype_router.match_text(" ".join(str(t or "").strip() for t in texts if str(t or "").strip()))
        )
        if match is not None and match.route in OUTING_KIND_TO_PLACE_KINDS:
            return match.route
    return ""


def infer_routine_categories(
    title: str, *context: str,
    prototype_router: SemanticPrototypeRouter | None = None,
    query_vector: Sequence[float] | None = None,
) -> tuple[str, str]:
    """Check exact local signals first. Only the title may leave this scope."""
    indoor = infer_indoor_category_from_text(title, *context)
    outdoor = "" if indoor else infer_outdoor_kind_from_text(title, *context)
    if indoor or outdoor or prototype_router is None:
        return indoor, outdoor
    if query_vector is not None:
        match = prototype_router.match_vector(query_vector)
    elif title:
        match = prototype_router.match_text(title[:120])
    else:
        return "", ""
    if not match:
        return "", ""
    return infer_indoor_category_from_text(match.route), infer_outdoor_kind_from_text(match.route)


def _room_name_tokens(room: Any) -> list[str]:
    """Return lowercase matching tokens for a ``RoomSpec`` (full name + slash-delimited segments + id)."""
    tokens: list[str] = []
    name = str(getattr(room, "name", "") or "").strip().lower()
    if len(name) >= 2:
        tokens.append(name)
    for part in _ROOM_NAME_SPLIT_RE.split(name):
        part_clean = part.strip()
        if len(part_clean) >= 2 and part_clean not in tokens:
            tokens.append(part_clean)
    rid = str(getattr(room, "room_id", "") or "").strip().lower()
    if len(rid) >= 2 and rid not in tokens:
        tokens.append(rid)
    tokens.sort(key=len, reverse=True)
    return tokens


def resolve_room_in_space(
    space: Any | None,
    *,
    location_text: str = "",
    title_text: str = "",
    detail_text: str = "",
    busy_text: str = "",
    category: str = "",
) -> Any | None:
    """Match an indoor room inside ``space`` using direct room-name match, then semantic category + furniture.

    Zero hardcoded world/city/character lore: inspects ``space.rooms[].name``, ``room_id``, ``kind``,
    and ``furniture`` dynamically.
    """
    rooms: Sequence[Any] = getattr(space, "rooms", None) or ()
    if not rooms:
        return None

    ordered_texts = [
        str(t or "").strip().lower()
        for t in (location_text, title_text, detail_text, busy_text)
        if str(t or "").strip()
    ]

    # 1. Direct match against room names / segments / room_id (location_text has top priority!)
    for txt in ordered_texts:
        best_direct: tuple[int, int, Any] | None = None
        for idx, rm in enumerate(rooms):
            for tok in _room_name_tokens(rm):
                if tok in txt:
                    cand = (len(tok), -idx, rm)
                    if best_direct is None or cand > best_direct:
                        best_direct = cand
                    break
        if best_direct is not None:
            return best_direct[2]

    # 2. Structured category match against room.kind / room_id / furniture (zero keyword tables)
    eff_cat = normalize_room_category(category)
    if not eff_cat:
        eff_cat = infer_indoor_category_from_text(location_text, title_text, detail_text, busy_text)
    if not eff_cat or eff_cat not in CANONICAL_INDOOR_CATEGORIES:
        return None

    best_scored: tuple[int, int, Any] | None = None
    preferred_furn = SPATIAL_ROOM_FURNITURE.get(eff_cat, ())
    for idx, rm in enumerate(rooms):
        r_kind = str(getattr(rm, "kind", "") or "").strip().lower()
        r_id = str(getattr(rm, "room_id", "") or "").strip().lower()
        canon_kind = SPATIAL_ROOM_ALIASES.get(r_kind, r_kind)
        canon_id = SPATIAL_ROOM_ALIASES.get(r_id, r_id)
        score = 0
        if canon_kind == eff_cat:
            score += 60
        elif canon_id == eff_cat:
            score += 50
        elif eff_cat in r_id:
            score += 40
        furn_types = {
            str(item.get("type") or "").strip().lower()
            for item in (getattr(rm, "furniture", None) or ())
            if isinstance(item, Mapping)
        }
        if preferred_furn and furn_types.intersection(preferred_furn):
            score += 30
        if score > 0:
            cand = (score, -idx, rm)
            if best_scored is None or cand > best_scored:
                best_scored = cand
    return best_scored[2] if best_scored is not None else None
