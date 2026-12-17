"""Validate and project the editable topology without losing visits or active travel."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .coord_transform import haversine_km
from .fog_of_war import WORLD_FAMILIARITY_LABELS, resolve_discovered_place_ids
from .world_models import (
    IndoorSpace,
    PlaceNode,
    PresenceState,
    TransitEdge,
    World,
    new_id,
    utc_now_iso,
)


def _digest(value: Any) -> str:
    data = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()[:32]


def primary_home(world: World, places: Sequence[PlaceNode]) -> str:
    selected = world.vector_map.get("home_place_id")
    if selected and any(p.place_id == selected for p in places):
        return selected
    return next(
        (p.place_id for p in places if p.kind == "home" or p.fog_state == "home"), ""
    )


def backdrop_revision(world: World) -> str:
    return _digest({k: v for k, v in world.to_dict()["vector_map"].items() if "backdrop" in k})


def world_revision(
    world: World, places: Sequence[PlaceNode], edges: Sequence[TransitEdge]
) -> str:
    """Visits, ambient progress, automatic routes and the current position are not edits."""
    nodes = []
    for p in sorted(places, key=lambda place: place.place_id):
        raw = p.to_dict()
        for k in ("visit_count", "familiarity_score", "fog_state"):
            raw.pop(k, None)
        nodes.append(raw)
    routes = [
        e.to_dict()
        for e in sorted(edges, key=lambda edge: edge.edge_id)
        if e.origin != "planned"
    ]
    return _digest(
        [
            world.role_id,
            world.world_id,
            world.name,
            world.tagline,
            world.mode,
            world.world_familiarity,
            primary_home(world, places),
            backdrop_revision(world),
            world.vector_map.get("fog_revision") or "",
            nodes,
            routes,
        ]
    )


def _number(value: Any, lower: float, upper: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("地点或路线的数值无效。") from None
    if (
        not math.isfinite(number)
        or not lower <= number <= upper
        or isinstance(value, bool)
    ):
        raise ValueError("地点或路线的数值超出范围。")
    return number


def _list(raw, name, limit):
    if not isinstance(raw, list) or not all(isinstance(item, Mapping) for item in raw):
        raise ValueError(f"{name}数据格式无效。")
    if len(raw) > limit:
        raise ValueError(f"{name}超过 {limit} 项，请精简后保存。")
    return raw


def place_from_patch(raw, world: World, existing: PlaceNode | None) -> PlaceNode:
    if raw.get("world_id") and raw["world_id"] != world.world_id:
        raise ValueError("地标与目标世界不匹配。")
    if existing and set(raw) == {"place_id"}:
        return existing
    data = existing.to_dict() if existing else {}
    for key in (
        "place_id",
        "name",
        "city",
        "kind",
        "subtitle",
        "summary",
        "region_name",
        "timezone",
        "indoor_or_outdoor",
        "visual_brief",
        "backdrop_key",
        "tags",
    ):
        if key in raw:
            data[key] = raw[key]
    if "name" in raw and not str(raw["name"] or "").strip():
        raise ValueError("请填写地标名称。")
    if not existing:
        data["place_id"] = raw.get("place_id") or raw.get("id") or new_id("place")
        data["fog_state"] = raw.get("fog_state") or (
            "home" if raw.get("kind") == "home" else "heard"
        )
        data["visit_count"] = 0
        data["lat"] = world.default_center.get("lat", 0)
        data["lng"] = world.default_center.get("lng", 0)
    for key, alt in (("canvas_x", "x_pct"), ("canvas_y", "y_pct")):
        if key in raw or alt in raw:
            data[key] = _number(raw.get(alt, raw.get(key)), 0, 1)
    if ("lat" in raw) != ("lng" in raw):
        raise ValueError("经纬度必须一起填写。")
    if "lat" in raw:
        data["lat"] = _number(raw["lat"], -85, 85)
        data["lng"] = _number(raw["lng"], -180, 180)
    result = PlaceNode.from_dict(data, default_world_id=world.world_id)
    if existing:
        basis = existing.to_dict()
        for name in ("lat", "lng", "canvas_x", "canvas_y", "familiarity_score"):
            if data.get(name) == basis[name]:
                setattr(result, name, getattr(existing, name))
        result.visit_count = existing.visit_count
    if existing and (result.lat, result.lng) != (existing.lat, existing.lng):
        result.tags = [item for item in result.tags if item != "approx_coord"]
    return result


def edge_from_patch(
    raw, world: World, nodes, existing: TransitEdge | None = None, *, routing=None
):
    if raw.get("world_id") and raw["world_id"] != world.world_id:
        raise ValueError("路线与目标世界不匹配。")
    src = str(raw.get("from_place_id") or raw.get("from") or "").strip()
    dst = str(raw.get("to_place_id") or raw.get("to") or "").strip()
    if not src or not dst or src == dst or src not in nodes or dst not in nodes:
        raise ValueError("路线端点失效或重复，请重新选择。")
    if existing and (existing.from_place_id, existing.to_place_id) != (src, dst):
        raise ValueError("同一条路线的端点已变化，请重新确认。")
    origin, dest = nodes[src], nodes[dst]
    distance = haversine_km(origin.lat, origin.lng, dest.lat, dest.lng)
    mode = str(
        raw.get("mode")
        or (
            existing.mode
            if existing
            else routing.infer_mode(distance)
            if routing
            else "rail"
        )
    )
    duration = raw.get("duration_min", raw.get("duration_minutes"))
    if duration is None:
        duration = (
            existing.duration_min
            if existing
            else routing.estimate_duration_min(distance, mode)
            if routing
            else 25
        )
    if "bidirectional" in raw and not isinstance(raw["bidirectional"], bool):
        raise ValueError("请明确路线方向。")
    if "waypoints" in raw:
        points = raw["waypoints"]
        if not isinstance(points, list) or not all(
            isinstance(pt, list) and len(pt) == 2 for pt in points
        ):
            raise ValueError("路线途经点格式无效。")
        for lat, lng in points:
            _number(lat, -90, 90)
            _number(lng, -180, 180)
    edge = TransitEdge.from_dict(
        {
            **(existing.to_dict() if existing else {}),
            **raw,
            "from_place_id": src,
            "to_place_id": dst,
            "world_id": world.world_id,
            "mode": mode,
            "duration_min": _number(duration, 1, 1e6),
            "distance_km": existing.distance_km if existing else round(distance, 2),
            "origin": "manual",
        }
    )
    if (
        existing
        and replace(edge, origin=existing.origin).to_dict() == existing.to_dict()
    ):
        return existing
    return edge


@dataclass
class WorldEdit:
    world: World
    presence: PresenceState
    places: dict[str, PlaceNode]
    edges: dict[str, TransitEdge]
    spaces: dict[str, IndoorSpace]

    @classmethod
    def open(cls, service, payload):
        rid = service.resolve_canonical_role_id(
            payload.get("role_id") or service._scoped_role_id()
        )
        active = service.storage.get_presence(rid)
        world = service.storage.get_world(active.world_id) if active else None
        if (
            not world
            or world.role_id != rid
            or (payload.get("world_id") and payload["world_id"] != world.world_id)
        ):
            raise ValueError("当前角色或世界已经变化，请重新确认。")
        if service._normalize_scope(payload) != "private":
            raise ValueError("请在私人窗口编辑地图。")
        wid = world.world_id
        editor = cls(
            world,
            active,
            {p.place_id: p for p in service.storage.list_places(wid)},
            {e.edge_id: e for e in service.storage.list_edges(wid)},
            {sp.space_id: sp for sp in service.storage.list_indoor_spaces(wid)},
        )
        if (
            "base_world_revision" in payload
            and payload["base_world_revision"] != editor.revision
        ):
            raise ValueError("世界内容已更新，请保留草稿并对照新版本。")
        if "backdrop_revision" in payload and payload[
            "backdrop_revision"
        ] != backdrop_revision(world):
            raise ValueError("地图底图已变化，请重新确认。")
        if (
            "expected_current_place_id" in payload
            and payload["expected_current_place_id"] != active.current_place_id
        ):
            raise ValueError("当前位置已变化，请重新确认。")
        return editor

    @property
    def revision(self):
        return world_revision(
            self.world, list(self.places.values()), list(self.edges.values())
        )

    def prepare(self, payload):
        raw_places = _list(payload.get("places"), "地标", max(len(self.places), 60))
        if not raw_places:
            raise ValueError("请至少保留一个世界地标。")
        nodes = {}
        if not isinstance(payload.get("space_links", {}), Mapping) or not isinstance(
            payload.get("fog_changes", {}), Mapping
        ):
            raise ValueError("请逐项指定房屋归属和探索状态。")
        links = dict(payload.get("space_links") or {})
        fog = dict(payload.get("fog_changes") or {})
        for raw in raw_places:
            pid = str(raw.get("place_id") or raw.get("id") or "").strip()
            item = place_from_patch(raw, self.world, self.places.get(pid))
            if item.place_id in nodes:
                raise ValueError("地标编号重复。")
            nodes[item.place_id] = item
            sid = str(raw.get("indoor_space_id") or "")
            if sid and sid != item.indoor_space_id:
                if sid in links and links[sid] != item.place_id:
                    raise ValueError("同一房屋只能绑定到一个地点。")
                links[sid] = item.place_id
        old_home = primary_home(self.world, list(self.places.values()))
        home = str(
            payload.get("home_place_id")
            or (old_home if old_home in nodes else "")
            or next(
                (
                    p.place_id
                    for p in nodes.values()
                    if p.kind == "home" or p.fog_state == "home"
                ),
                "",
            )
        )
        if home and home not in nodes:
            raise ValueError("新基地不在当前地图中。")
        if home and home != old_home:
            nodes[home] = replace(nodes[home], fog_state="home")
            old = self.places.get(old_home)
            if (
                old
                and old.indoor_space_id
                and not nodes[home].indoor_space_id
                and old_home not in nodes
            ):
                links.setdefault(old.indoor_space_id, home)
        if any(
            sid not in self.spaces or pid not in nodes for sid, pid in links.items()
        ):
            raise ValueError("房屋或关联地点已失效。")
        attachments = {}
        for sid, sp in self.spaces.items():
            pid = links.get(sid, sp.place_id)
            if pid not in nodes or pid in attachments:
                raise ValueError("请先为保留的房屋指定独立地点。")
            attachments[pid] = sid
        for pid, node in nodes.items():
            sid = attachments.get(pid)
            if sid != node.indoor_space_id:
                nodes[pid] = replace(
                    node,
                    indoor_space_id=sid,
                    indoor_or_outdoor="indoor" if sid else "outdoor",
                )
        current = str(payload.get("current_place_id") or self.presence.current_place_id)
        if current not in nodes:
            if payload.get("current_place_id") or "base_world_revision" in payload:
                raise ValueError("请明确选择删除地点后的新位置。")
            current = home or next(iter(nodes))
        active = self.presence
        if active.transit:
            ends = {active.current_place_id, active.transit.get("to_place_id")}
            if current != active.current_place_id or any(
                nodes.get(pid) != self.places.get(pid) for pid in ends
            ):
                raise ValueError("该地点正在行程中，请抵达后再修改。")
        if active.queued_next_place_id and active.queued_next_place_id not in nodes:
            raise ValueError("请先取消对应的下一站预约。")
        discovered = set(self.world.discovered_place_ids)
        for pid, state in fog.items():
            if pid not in nodes or state not in {"heard", "hidden", "visited", "home"}:
                raise ValueError("探索状态无效。")
            if state in ("hidden", "heard"):
                if pid in (current, home):
                    raise ValueError("无法隐藏当前地点或基地。")
                discovered.discard(pid)
            else:
                discovered.add(pid)
            nodes[pid] = replace(nodes[pid], fog_state=state)
        for pid, node in nodes.items():
            if pid not in self.places and node.fog_state in ("home", "visited"):
                discovered.add(pid)
        vector = dict(self.world.vector_map)
        vector["home_place_id"] = home
        if fog:
            vector["fog_revision"] = new_id("fog")
        vector["anchors"] = {
            pid: [node.canvas_x, node.canvas_y] for pid, node in nodes.items()
        }
        mode = str(payload.get("world_familiarity") or self.world.world_familiarity)
        if mode not in WORLD_FAMILIARITY_LABELS:
            raise ValueError("世界探索模式无效。")
        world = replace(
            self.world,
            name=str(payload.get("world_name") or self.world.name).strip(),
            tagline=str(payload.get("tagline", self.world.tagline) or "").strip(),
            vector_map=vector,
            world_familiarity=mode,
            updated_at=utc_now_iso(),
            discovered_place_ids=resolve_discovered_place_ids(
                list(nodes.values()),
                existing_ids=[pid for pid in nodes if pid in discovered],
                current_place_id=current,
            ),
        )
        if not active.transit:
            dest = nodes[current]
            space = self.spaces.get(dest.indoor_space_id)
            room = (
                active.room_id
                if current == active.current_place_id
                and space
                and space.find_room(active.room_id)
                else None
            )
            if (
                current != active.current_place_id
                or (active.current_lat, active.current_lng) != (dest.lat, dest.lng)
                or room != active.room_id
            ):
                active = replace(
                    active,
                    current_place_id=current,
                    room_id=room,
                    current_lat=dest.lat,
                    current_lng=dest.lng,
                    pending_arrival_prompt=None,
                    updated_at=utc_now_iso(),
                )
        routes = payload.get("routes", payload.get("edges"))
        if ("routes" in payload or "edges" in payload) and not isinstance(routes, list):
            raise ValueError("路线数据格式无效。")
        edges = {
            eid: e
            for eid, e in self.edges.items()
            if e.from_place_id in nodes
            and e.to_place_id in nodes
            and (routes is None or e.origin == "planned")
        }
        if routes is not None:
            submitted = set()
            for raw in _list(routes, "路线", max(len(self.edges), 80)):
                previous = self.edges.get(raw.get("edge_id"))
                route = edge_from_patch(raw, world, nodes, previous)
                if route.edge_id in submitted:
                    raise ValueError("路线编号重复。")
                submitted.add(route.edge_id)
                edges[route.edge_id] = route
        return world, active, nodes, edges, links
