"""Public WorldPack projection. Build an allowlist instead of redacting a private save."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .indoor_3d_schema import (
    normalize_furniture_item,
    normalize_house_style,
    normalize_lighting,
    normalize_palette,
    normalize_render_mode,
    normalize_voxels,
)
from .world_models import (
    DEFAULT_FLOORING_BY_KIND,
    VALID_FLOORING_MATERIALS,
    VALID_TERRAIN_STYLES,
    IndoorSpace,
    normalize_ui_theme,
    utc_now_iso,
)
from .worldpack import MAX_UNZIPPED_BYTES, WORLDPACK_SCHEMA_VERSION, WorldBundle

ImageCleaner = Callable[[bytes], tuple[bytes, str, str]]


def _opening(item: Mapping[str, Any], room_ids: Mapping[str, str]) -> dict[str, Any]:
    result = {
        key: v
        for key in ("x", "y", "w", "h", "radius")
        if isinstance(v := item.get(key), (int, float)) and math.isfinite(v)
    }
    for key in ("side", "orientation"):
        if item.get(key) in ("top", "bottom", "left", "right"):
            result[key] = item[key]
    dest = room_ids.get(str(item.get("to_room_id") or ""))
    if dest:
        result["to_room_id"] = dest
    return result


def _lighting(value: Mapping[str, Any]) -> dict[str, Any]:
    result = normalize_lighting(value)
    result.pop("window_view", None)
    return result


def public_indoor(
    space: IndoorSpace, *, names: bool = False, room_ids: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Keep geometry and material choices, never private notes, actors, media or identifiers."""
    chosen = [room for room in space.rooms if room_ids is None or room.room_id in room_ids]
    if room_ids is not None and (not chosen or len(chosen) != len(room_ids)):
        raise ValueError("所选房间已发生变化，请重新选择。")
    mapped = {room.room_id: f"room_{i}" for i, room in enumerate(chosen, 1)}
    floors: dict[str, str] = {}
    rooms = []
    for i, room in enumerate(chosen, 1):
        furniture = []
        for j, raw in enumerate(room.furniture, 1):
            item = normalize_furniture_item(raw, room=room)
            clean = {
                key: item[key]
                for key in (
                    "type",
                    "x",
                    "y",
                    "w",
                    "h",
                    "rotation",
                    "z",
                    "elevation",
                    "surface",
                )
            }
            clean["item_id"] = f"item_{i}_{j}"
            if names:
                clean["label"] = str(raw.get("label") or "")
            furniture.append(clean)
        rooms.append(
            {
                "room_id": mapped[room.room_id],
                "name": room.name if names else f"房间 {i}",
                "kind": room.kind
                if room.kind in DEFAULT_FLOORING_BY_KIND
                else "living",
                "floor_id": floors.setdefault(room.floor_id, f"F{len(floors) + 1}"),
                "flooring": room.flooring
                if room.flooring in VALID_FLOORING_MATERIALS
                else "oak_plank",
                "bounds": [room.x, room.y, room.w, room.h],
                "door": _opening(room.door, mapped),
                "doorways": [_opening(entry, mapped) for entry in room.doorways if not entry.get("to_room_id") or entry["to_room_id"] in mapped],
                "windows": [_opening(entry, {}) for entry in room.windows],
                "furniture": furniture,
                "palette": normalize_palette(room.palette),
                "lighting": _lighting(room.lighting),
            }
        )
    return {
        "name": space.name if names else "室内空间",
        "theme": normalize_ui_theme(space.theme),
        "render_mode": normalize_render_mode(space.render_mode),
        "house_style": normalize_house_style(space.house_style),
        "palette": normalize_palette(space.palette, house_style=space.house_style),
        "lighting": _lighting(space.lighting),
        "voxels": normalize_voxels(space.voxels if len(chosen) == len(space.rooms) else {}),
        "rooms": rooms,
    }


def _attach_art(
    target: dict[str, Any],
    source: Mapping[str, Any],
    art_dir: Path,
    assets: dict[str, bytes],
    cleaner: ImageCleaner | None,
) -> None:
    if cleaner is None:
        raise ValueError("请使用带图片验证的 ZIP 导出。")
    key = str(source.get("backdrop_cache_key") or "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
        raise ValueError("没有可用的当前底图，请重新选择。")
    for folder in (art_dir, art_dir / "history"):
        for extension in (".png", ".jpg", ".jpeg", ".webp"):
            image = folder / (key + extension)
            if not image.is_file():
                continue
            if (
                not image.resolve().is_relative_to(art_dir.resolve())
                or image.is_symlink()
            ):
                raise ValueError("底图位置无效。")
            with image.open("rb") as stream:
                clean, _, ext = cleaner(stream.read(8 * 1024 * 1024 + 1))
            if len(clean) > 8 * 1024 * 1024:
                raise ValueError("底图过大，无法导入。")
            new_key = "asset_" + hashlib.sha256(clean).hexdigest()[:32]
            assets[f"{new_key}.{ext}"] = clean
            if sum(map(len, assets.values())) > MAX_UNZIPPED_BYTES:
                raise ValueError("所选底图过大，请减少图片。")
            target.update(
                backdrop_mode="custom_image",
                backdrop_cache_key=new_key,
                custom_backdrop_key=new_key,
            )
            return
    raise ValueError("所选底图文件不存在，请刷新后重试。")


def review_digest(doc: Mapping[str, Any], assets: Mapping[str, bytes] | None = None) -> str:
    material = {
        "document": {key: value for key, value in doc.items() if key != "exported_at"},
        "assets": {key: hashlib.sha256(raw).hexdigest() for key, raw in (assets or {}).items()},
    }
    encoded = json.dumps(material, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def public_template(
    bundle: WorldBundle,
    *,
    art_dir: Path,
    names: bool = False,
    place_ids: frozenset[str] | None = None,
    selected_art: frozenset[str] = frozenset(),
    cleaner: ImageCleaner | None = None,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Return the exact document and images to preview, download or archive."""
    world = bundle.world
    chosen = [p for p in bundle.places if p.kind != "wishlist" and (place_ids is None or p.place_id in place_ids)]
    if not chosen or place_ids is not None and len(chosen) != len(place_ids):
        raise ValueError("所选地点已变更，请重新选择。")
    ids = {p.place_id: f"place_{i}" for i, p in enumerate(chosen, 1)}
    terrain = world.vector_map.get("terrain_style")
    vector = {
        "terrain_style": terrain if terrain in VALID_TERRAIN_STYLES else "coastal"
    }
    home = ids.get(world.vector_map.get("home_place_id"))
    if home:
        vector["home_place_id"] = home
    assets: dict[str, bytes] = {}
    pending = set(selected_art)
    if "world" in pending:
        _attach_art(vector, world.vector_map, art_dir, assets, cleaner)
        pending.remove("world")
    spaces = {sp.space_id: sp for sp in bundle.indoor_spaces}
    places, interiors = [], []
    for i, place in enumerate(chosen, 1):
        place_id = ids[place.place_id]
        entry = {
            "place_id": place_id,
            "name": place.name if names else f"地点 {i}",
            "canvas_x": place.canvas_x,
            "canvas_y": place.canvas_y,
            "indoor_or_outdoor": "indoor"
            if place.indoor_or_outdoor == "indoor"
            else "outdoor",
        }
        space = spaces.get(place.indoor_space_id or "")
        if (
            space
            and space.place_id == place.place_id
            and space.world_id == world.world_id
        ):
            interior = public_indoor(space, names=names)
            entry["indoor_space_id"] = f"space_{i}"
            interior.update(space_id=entry["indoor_space_id"], place_id=place_id)
            selector = f"indoor:{space.space_id}"
            if selector in pending:
                _attach_art(interior, space.to_dict(), art_dir, assets, cleaner)
                pending.remove(selector)
            interiors.append(interior)
        places.append(entry)
    if pending:
        raise ValueError("底图与所选地点不匹配，请重新选择。")
    edges = [
        {
            "edge_id": f"route_{i}",
            "from_place_id": ids[edge.from_place_id],
            "to_place_id": ids[edge.to_place_id],
            "bidirectional": edge.bidirectional,
            "mode": edge.mode
            if edge.mode in ("walk", "tram", "subway", "rail", "flight", "car")
            else "custom",
            "duration_min": edge.duration_min,
        }
        for i, edge in enumerate(bundle.edges, 1)
        if edge.from_place_id in ids and edge.to_place_id in ids
    ]
    title = world.name if names else "共享世界模板"
    return {
        "schema_version": WORLDPACK_SCHEMA_VERSION,
        "exported_at": utc_now_iso(),
        "world_id": "shared_world",
        "name": title,
        "world": {
            "world_id": "shared_world",
            "name": title,
            "mode": "custom",
            "theme_id": normalize_ui_theme(world.theme_id),
            "vector_map": vector,
        },
        "places": places,
        "indoor_spaces": interiors,
        "transit_edges": edges,
        "initial_presence": {},
        "sample_logs": [],
        "sample_photos": [],
        "sample_memories": [],
    }, assets
