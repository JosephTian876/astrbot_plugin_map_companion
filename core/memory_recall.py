"""Shape and rank authorized map memories without borrowing a query's room or item."""

from __future__ import annotations

import hashlib
from typing import Any


DISPLAY_FIELDS = frozenset(
    {
        "title",
        "summary",
        "room_name",
        "room_id",
        "anchor_item",
        "furniture",
        "furniture_id",
        "furniture_name",
        "emotion",
        "mood",
        "mood_label",
        "image_url",
        "photo_url",
        "art_key",
        "cache_key",
        "album_entry_id",
        "pin_id",
        "log_id",
        "source_surface",
        "capsule_kind",
    }
)


def _clean_str(value: Any, max_len: int = 240) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) <= max_len:
        return text
    return text[: max(1, max_len - 1)].rstrip() + "…"


def capsule_key(source_id: str) -> str:
    """Keep published identifiers stable across record, lookup, edit and delete."""
    if not source_id:
        return ""
    if source_id.startswith("cap_"):
        return source_id[:64]
    return "cap_" + hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:16]


def normalize_capsule(
    raw: Any,
    *,
    source: str,
    fallback_place_name: str = "",
    fallback_city: str = "",
    match_scope: str = "place",
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    raw_scope = str(raw.get("scope") or "").strip().lower()
    raw_vis = str(raw.get("visibility") or "").strip().lower()
    if source == "memory_companion":
        if raw_scope not in ("", "private") or raw_vis not in (
            "",
            "private",
            "private_pair",
            "public",
        ):
            return None

    eff_match_scope = str(match_scope or "place").strip().lower()
    if eff_match_scope not in ("place", "city", "search"):
        eff_match_scope = "place"

    meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    geo = raw.get("geo") if isinstance(raw.get("geo"), dict) else {}

    content = _clean_str(
        raw.get("content")
        or raw.get("evidence_preview")
        or raw.get("canonical_summary")
        or "",
        2000,
    )
    if not content:
        return None

    key_facts = raw.get("key_facts") if isinstance(raw.get("key_facts"), list) else []
    first_fact = _clean_str(key_facts[0], 120) if key_facts else ""
    canonical_summary = _clean_str(
        raw.get("canonical_summary") or raw.get("summary") or "", 160
    )

    # Never fabricate place_name/room_name/furniture for non-exact (city/search) fallback results!
    allow_place_fallback = eff_match_scope == "place"
    place_name = _clean_str(
        geo.get("geo_place_name")
        or meta.get("geo_place_name")
        or raw.get("place_name")
        or (fallback_place_name if allow_place_fallback else ""),
        80,
    )
    city = _clean_str(
        geo.get("geo_city")
        or meta.get("geo_city")
        or raw.get("city")
        or (fallback_city if eff_match_scope != "search" else ""),
        60,
    )
    room_name = _clean_str(
        geo.get("geo_room_name")
        or meta.get("geo_room_name")
        or meta.get("room_name")
        or raw.get("room_name")
        or "",
        60,
    )
    furniture = _clean_str(
        meta.get("furniture")
        or geo.get("geo_anchor_item")
        or meta.get("geo_anchor_item")
        or meta.get("anchor_item")
        or meta.get("furniture_name")
        or raw.get("furniture")
        or "",
        60,
    )
    anchor_item = _clean_str(
        geo.get("geo_anchor_item")
        or meta.get("geo_anchor_item")
        or meta.get("anchor_item")
        or meta.get("furniture_id")
        or raw.get("anchor_item")
        or furniture,
        60,
    )
    emotion = _clean_str(
        raw.get("emotion")
        or raw.get("mood")
        or meta.get("emotion")
        or meta.get("mood_label")
        or raw.get("mood_label")
        or meta.get("mood")
        or "",
        40,
    )
    title = _clean_str(
        raw.get("title")
        or meta.get("title")
        or (first_fact[:36] if first_fact else "")
        or (canonical_summary[:36] if canonical_summary else "")
        or (
            f"{place_name} · 记忆胶囊"
            if place_name
            else (f"{city} · 记忆胶囊" if city else "共同记忆")
        ),
        80,
    )
    summary = canonical_summary or first_fact or _clean_str(content, 120)
    created_at = str(
        raw.get("occurred_at") or raw.get("created_at") or raw.get("updated_at") or ""
    ).strip()[:64]
    mem_id = str(
        raw.get("id") or raw.get("memory_id") or raw.get("memory_ref") or ""
    ).strip()[:120]
    if not mem_id:
        digest = hashlib.sha256(
            repr((source, title, raw.get("content"), created_at, place_name)).encode()
        ).hexdigest()
        mem_id = f"{source}:{digest[:24]}"

    preserved_meta = {
        k: v
        for k, v in meta.items()
        if k in DISPLAY_FIELDS and isinstance(v, (str, int, float, bool))
    }
    for gk in (
        "geo_world_id",
        "geo_place_id",
        "geo_place_name",
        "geo_city",
        "geo_coords",
        "geo_room_id",
        "geo_room_name",
        "geo_anchor_item",
        "geo_event_kind",
        "geo_lat",
        "geo_lng",
    ):
        value = geo.get(gk, meta.get(gk))
        if isinstance(value, (str, float, int)):
            preserved_meta[gk] = value
        elif (
            gk == "geo_coords"
            and isinstance(value, (list, tuple))
            and len(value) == 2
            and all(isinstance(n, (int, float)) for n in value)
        ):
            preserved_meta[gk] = list(value)
    if anchor_item and "geo_anchor_item" not in preserved_meta:
        preserved_meta["geo_anchor_item"] = anchor_item
    place_id = str(
        geo.get("geo_place_id")
        or preserved_meta.get("geo_place_id")
        or raw.get("place_id")
        or ""
    ).strip()[:120]
    world_id = str(
        geo.get("geo_world_id")
        or preserved_meta.get("geo_world_id")
        or raw.get("world_id")
        or ""
    ).strip()[:120]
    image_url = str(
        preserved_meta.get("image_url")
        or preserved_meta.get("photo_url")
        or raw.get("image_url")
        or raw.get("photo_url")
        or ""
    ).strip()[:512]
    art_key = str(preserved_meta.get("art_key") or raw.get("art_key") or "").strip()[
        :120
    ]
    cache_key = str(
        preserved_meta.get("cache_key") or raw.get("cache_key") or ""
    ).strip()[:120]
    album_entry_id = str(
        preserved_meta.get("album_entry_id") or raw.get("album_entry_id") or ""
    ).strip()[:120]
    visibility = raw_vis or "private_pair"
    event_id = str(raw.get("external_event_id") or "")

    return {
        "id": mem_id,
        "memory_id": mem_id,
        "title": title,
        "summary": summary,
        "content": content,
        "place_id": place_id,
        "world_id": world_id,
        "place_name": place_name,
        "city": city,
        "room_id": str(
            meta.get("geo_room_id")
            or geo.get("geo_room_id")
            or raw.get("room_id")
            or ""
        )[:120],
        "room_name": room_name,
        "furniture_id": str(meta.get("furniture_id") or raw.get("furniture_id") or "")[
            :120
        ],
        "furniture": furniture,
        "anchor_item": anchor_item,
        "match_scope": eff_match_scope,
        "emotion": emotion,
        "created_at": created_at,
        "visibility": visibility,
        "source": source,
        "can_delete": bool(source == "local"),
        "external_event_id": event_id[:64]
        if source == "memory_companion" and event_id.startswith("cap_")
        else "",
        "image_url": image_url,
        "art_key": art_key,
        "cache_key": cache_key,
        "album_entry_id": album_entry_id,
        "metadata": preserved_meta,
    }


def rank_capsules(
    items: list[dict[str, Any]],
    *,
    room_id: str = "",
    room_name: str = "",
    furniture_id: str = "",
    furniture_name: str = "",
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Use durable ids when present and match older names only inside a known room."""
    buckets = {"item": [], "room": [], "place": [], "city": [], "search": []}
    local_ids = {capsule_key(row["id"]) for row in items if row["source"] == "local"}
    seen: set[tuple[str, str]] = set()
    for row in items:
        if row.get("external_event_id") in local_ids:
            continue
        identity = (row["source"], row["id"])
        if identity in seen:
            continue
        seen.add(identity)
        section = row.get("match_scope") or "place"
        if section == "place":
            in_room = (
                room_id == row["room_id"]
                if room_id and row["room_id"]
                else bool(
                    room_name and room_name.casefold() == row["room_name"].casefold()
                )
            )
            if in_room:
                item = (
                    furniture_id == row["furniture_id"]
                    if furniture_id and row["furniture_id"]
                    else bool(
                        furniture_name
                        and furniture_name.casefold() == row["furniture"].casefold()
                    )
                )
                section = "item" if item else "room"
        row["match_scope"] = section
        buckets[section].append(row)
    return [item for group in buckets.values() for item in group][:limit]
