"""Validate untrusted WorldPacks and prepare an isolated, portable installation."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from .world_models import DEFAULT_ROLE_NAME, new_id
from .world_sharing import ImageCleaner
from .worldpack import MAX_JSON_BYTES, MAX_ZIP_BYTES, WorldBundle, WorldPackManager


def parse_import(
    payload: Mapping[str, Any], role_id: str, *, zipped: bool
) -> tuple[WorldBundle, str]:
    """Fingerprint the original document so retries never depend on generated IDs."""
    if zipped:
        raw = payload.get("raw_bytes")
        if isinstance(raw, (bytes, bytearray)):
            data = bytes(raw)
            bundle = WorldPackManager.import_worldpack_bytes(
                data, override_role_id=role_id
            )
        else:
            encoded = str(payload.get("base64") or "").strip()
            if len(encoded) > MAX_ZIP_BYTES * 4 // 3 + 128:
                raise ValueError("世界包超过 20 MB 上限。")
            bundle = WorldPackManager.import_worldpack_base64(
                encoded, override_role_id=role_id
            )
            data = encoded.encode("ascii")
    else:
        raw = payload.get("worldpack", payload.get("json_text", payload.get("data")))
        if raw is None and (
            "places" in payload or "world" in payload or "world_id" in payload
        ):
            raw = dict(payload)
        if isinstance(raw, Mapping):
            data = json.dumps(
                raw, ensure_ascii=False, sort_keys=True, allow_nan=False
            ).encode()
        elif isinstance(raw, (str, bytes)):
            data = raw.encode() if isinstance(raw, str) else raw
        else:
            raise ValueError("请提供有效的世界配置文件内容。")
        if len(data) > MAX_JSON_BYTES:
            raise ValueError("世界文件超过 4 MB 安全大小上限。")
        bundle = WorldPackManager.import_world_json(data, override_role_id=role_id)
    return bundle, hashlib.sha256(data).hexdigest()


def validate_topology(bundle: WorldBundle) -> None:
    places = {place.place_id: place for place in bundle.places}
    spaces = {space.space_id: space for space in bundle.indoor_spaces}
    edges = {edge.edge_id for edge in bundle.edges}
    if (
        not places
        or len(places) != len(bundle.places)
        or len(spaces) != len(bundle.indoor_spaces)
        or len(edges) != len(bundle.edges)
    ):
        raise ValueError("世界中的地点、室内空间或路线编号无效或重复。")
    for place in places.values():
        if place.indoor_space_id:
            room = spaces.get(place.indoor_space_id)
            if not room or room.place_id != place.place_id:
                raise ValueError("地点与室内空间的关联不一致。")
    for space in spaces.values():
        host = places.get(space.place_id)
        if not host or host.indoor_space_id != space.space_id:
            raise ValueError("室内空间没有匹配的地点。")
    for edge in bundle.edges:
        if (
            edge.from_place_id not in places
            or edge.to_place_id not in places
            or edge.from_place_id == edge.to_place_id
        ):
            raise ValueError("路线起点或终点无效。")


def prepare_copy(bundle: WorldBundle, cleaner: ImageCleaner | None) -> WorldBundle:
    """Keep only package-owned artwork and allocate new globally unique identities."""
    validate_topology(bundle)
    world_id = new_id("world")
    space_ids = {s.space_id: new_id("indoor") for s in bundle.indoor_spaces}
    assets: dict[str, bytes] = {}
    keys: dict[str, str] = {}
    for name, content in bundle.embedded_assets.items():
        if cleaner is None:
            raise ValueError("导入图片前需要图片校验服务。")
        clean, _, ext = cleaner(content)
        if not clean or len(clean) > 8 * 1024 * 1024:
            raise ValueError("底图过大或为空。")
        key = "wp_" + hashlib.sha256(world_id.encode() + clean).hexdigest()[:32]
        old_key = Path(name).stem.removeprefix("world_map_").removeprefix("indoor_")
        if not old_key or old_key in keys and keys[old_key] != key:
            raise ValueError("世界包存在冲突的底图编号。")
        keys[old_key] = key
        assets[f"{key}.{ext}"] = clean

    used: set[str] = set()

    def bind_art(source: Mapping[str, Any]) -> dict[str, str]:
        refs = {}
        for prefix in ("ai", "custom"):
            old = str(source.get(prefix + "_backdrop_key") or "")
            if (
                not old
                and source.get("backdrop_mode")
                == {"ai": "ai_art", "custom": "custom_image"}[prefix]
            ):
                old = str(source.get("backdrop_cache_key") or "")
            key = keys.get(old, "")
            if key:
                used.add(key)
            refs[prefix + "_backdrop_key"] = key
            refs[prefix + "_backdrop_url"] = f"./api/world/art/{key}" if key else ""
        mode = str(source.get("backdrop_mode") or "vector")
        active = {"ai_art": "ai", "custom_image": "custom"}.get(mode, "")
        key = refs.get(active + "_backdrop_key", "")
        refs["backdrop_mode"] = mode if key else "vector"
        refs["backdrop_cache_key"] = key
        refs["backdrop_image_url"] = f"./api/world/art/{key}" if key else ""
        return refs

    vector = {**bundle.world.vector_map, **bind_art(bundle.world.vector_map)}
    world = replace(
        bundle.world, world_id=world_id, role_name=DEFAULT_ROLE_NAME, vector_map=vector
    )
    spaces = []
    for space in bundle.indoor_spaces:
        for room in space.rooms:
            for item in room.furniture:
                item.pop("photo_ref", None)
                item.pop("glb_url", None)
        spaces.append(
            replace(
                space,
                world_id=world_id,
                space_id=space_ids[space.space_id],
                layout_rev=1,
                **bind_art(space.to_dict()),
            )
        )
    places = [
        replace(
            p,
            world_id=world_id,
            indoor_space_id=space_ids.get(p.indoor_space_id or ""),
            backdrop_url="",
        )
        for p in bundle.places
    ]
    edges = [replace(e, world_id=world_id, origin="imported") for e in bundle.edges]
    start = str(bundle.initial_presence.get("current_place_id") or places[0].place_id)
    if start not in {p.place_id for p in places}:
        raise ValueError("初始位置引用了不存在的地点。")
    shared = dict(world_id=world_id, role_id=world.role_id, visibility="private_pair")
    return WorldBundle(
        world,
        places,
        spaces,
        edges,
        {"current_place_id": start},
        [replace(log, log_id=new_id("log"), **shared) for log in bundle.sample_logs],
        [
            replace(pin, pin_id=new_id("pin"), artifact_id="", thumb_ref="", **shared)
            for pin in bundle.sample_photos
        ],
        [
            replace(memory, memory_id=new_id("mem"), metadata={}, **shared)
            for memory in bundle.sample_memories
        ],
        {name: data for name, data in assets.items() if Path(name).stem in used},
    )


@contextmanager
def stage_files(root: Path, bundle: WorldBundle) -> Iterator[Callable[[], None]]:
    """Publish immutable files on the same volume. Only undo links created by this attempt."""
    files = {
        Path("map_art") / name: data for name, data in bundle.embedded_assets.items()
    }
    doc = WorldPackManager.bundle_to_worldpack_v2_dict(bundle)
    files[Path("worlds") / f"{bundle.world.world_id}.json"] = json.dumps(
        doc, ensure_ascii=False, allow_nan=False, indent=2
    ).encode()
    with tempfile.TemporaryDirectory(dir=root, prefix=".world-import-") as tmp:
        for rel, data in files.items():
            (Path(tmp) / rel.name).write_bytes(data)
        created: list[tuple[Path, os.stat_result]] = []

        def publish() -> None:
            for rel, data in files.items():
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if (
                    not dest.resolve().is_relative_to(root.resolve())
                    or dest.is_symlink()
                ):
                    raise ValueError("无效的世界资料路径。")
                try:
                    source = Path(tmp) / rel.name
                    original = source.stat()
                    if os.name == "nt":
                        source.rename(dest)
                    else:
                        os.link(source, dest)
                except FileExistsError:
                    if dest.stat().st_size != len(data) or dest.read_bytes() != data:
                        raise ValueError("目标文件与导入内容冲突，原件已保留。")
                else:
                    created.append((dest, original))

        try:
            yield publish
        except BaseException:
            for dest, original in created:
                if dest.exists() and os.path.samestat(dest.stat(), original):
                    dest.unlink()
            raise
