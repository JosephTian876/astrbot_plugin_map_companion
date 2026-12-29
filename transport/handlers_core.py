"""Shared route handlers: bootstrap/state, worlds, travel, settings, memories, POI/geo, tiles, tunnel & static.

Merged from the legacy ``MapWebServer._handle_*`` (aiohttp) and ``MapCompanionPlugin._api_*``
(AstrBot Dashboard) twins. Transport-specific behaviour is preserved with ``req.is_dashboard``
branches; error *texts* follow the standalone wording, error *status codes* are emitted only by
the standalone adapter (the Dashboard keeps returning the bare envelope dict).
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import inspect
import json
import mimetypes
import re
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from .pack_upload import MAX_IMPORT_ZIP_BYTES, upload_io
from .http_core import (
    DASHBOARD_TILE_BASE,
    HttpResult,
    NeutralRequest,
    RouterContext,
    binary,
    body_call,
    effective_request_scope,
    empty,
    err,
    file_result,
    internal_error,
    json_result,
    ok,
    ok_envelope,
    route_handler,
    safe_handler_error,
    sanitize_user_error,
    standalone_tile_base,
    text_result,
)

try:
    from ..bridges.scene_art.common import sanitize_and_strip_exif
    from ..core import diagnostics
    from ..core.config_defaults import resolve_standalone_port
    from ..core.coord_transform import checked_lat_lng
    from ..core.proxy_config import MAX_PROXY_DECOMPRESSED_BYTES, decompress_gzip_bounded
except ImportError:  # pragma: no cover - flat sys.path layout (tests / standalone)
    from bridges.scene_art.common import sanitize_and_strip_exif
    from core import diagnostics
    from core.config_defaults import resolve_standalone_port
    from core.coord_transform import checked_lat_lng
    from core.proxy_config import MAX_PROXY_DECOMPRESSED_BYTES, decompress_gzip_bounded


def _solar_fns() -> tuple[Any, Any]:
    try:
        from ..core.geo_gateway import compute_solar_elevation, compute_subsolar_point
    except ImportError:  # pragma: no cover
        from core.geo_gateway import compute_solar_elevation, compute_subsolar_point
    return compute_solar_elevation, compute_subsolar_point


# --------------------------------------------------------------- Plain JSON-body service calls
_BODY_CALLS: dict[str, tuple[str, str]] = {
    "worlds_switch": ("switch_world", ""),
    "worlds_create": ("create_world", ""),
    "worlds_build_prompt": ("build_world_from_prompt", ""),
    "places_upsert": ("upsert_place", ""),
    "places_delete": ("delete_place", ""),
    "places_calibrate": ("calibrate_world_places", "校准地标坐标失败："),
    "edges_upsert": ("upsert_edge", ""),
    "travel_start": ("start_travel", ""),
    "travel_arrive": ("arrive_travel", ""),
    "travel_queue_next": ("queue_next_stop", ""),
    "travel_continue_next": ("respond_arrival_prompt", ""),
    "presence_action": ("presence_action", ""),
    "scene_chat": ("scene_chat", ""),
    "settings_update": ("update_settings", ""),
    "proxy_test": ("test_proxy", ""),
    "photos_pin": ("pin_photo", ""),
    "photos_update": ("update_photo_pin", ""),
    "memories_add": ("add_memory", ""),
    "wishlist_manage": ("manage_wishlist", "愿望清单更新失败："),
    "skills_tools_toggle": ("toggle_skill_tools", "切换地图技能工具状态失败："),
    "itinerary_plan": ("plan_itinerary", "规划自主行程失败："),
    "itinerary_cancel": ("cancel_itinerary", "取消行程失败："),
}
for _key, (_method, _prefix) in _BODY_CALLS.items():
    route_handler(_key)(body_call(_method, prefix=_prefix))


def _scope(req: NeutralRequest) -> str:
    return effective_request_scope(req)


def _user_id(req: NeutralRequest) -> str | None:
    """Explicit owner ``user_id`` query param (``None`` = default owner view fallback)."""
    return str(req.q("user_id") or "").strip() or None


# --------------------------------------------------------------- Health & events
@route_handler("health")
async def health(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return json_result(
        {
            "status": "ok",
            "plugin": "astrbot_plugin_map_companion",
        }
    )


@route_handler("events_poll")
async def events_poll(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        since_seq = int(req.q("since_seq") or 0)
    except (TypeError, ValueError):
        since_seq = 0
    try:
        limit = int(req.q("limit") or 64)
    except (TypeError, ValueError):
        limit = 64
    scope = effective_request_scope(req)
    try:
        return ok(await asyncio.to_thread(
            ctx.service.poll_sse_events, since_seq=since_seq, scope=scope, limit=limit,
            role_id=req.q("role_id"), world_id=req.q("world_id"), server_boot_id=req.qs("server_boot_id"),
        ))
    except ValueError as exc:
        return err(str(exc), 400)


# --------------------------------------------------------------- Core state (ETag + gzip)
class _ViewVersion(NamedTuple):
    owner: str | None
    authorization: str
    role_id: str
    boot_id: str
    world_id: str
    sequence: int
    revision: int
    weather: int
    context: tuple[Any, ...]


_STATE_ETAG_CACHE_MAX_ENTRIES = 128
_STATIC_GZIP_CACHE_MAX_ENTRIES = 128
_STATIC_GZIP_CACHE_MAX_BYTES = 16 * 1024 * 1024
_STATE_ETAG_CACHE: OrderedDict[tuple[Any, ...], tuple[_ViewVersion, str, float]] = OrderedDict()
_STATIC_GZIP_CACHE: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
_STATIC_GZIP_CACHE_BYTES: int = 0


def _etag_cache_get(key: tuple[Any, ...]) -> tuple[_ViewVersion, str, float] | None:
    hit = _STATE_ETAG_CACHE.get(key)
    if hit is not None:
        _STATE_ETAG_CACHE.move_to_end(key)
    return hit


def _etag_cache_put(key: tuple[Any, ...], value: tuple[_ViewVersion, str, float]) -> None:
    _STATE_ETAG_CACHE[key] = value
    _STATE_ETAG_CACHE.move_to_end(key)
    while len(_STATE_ETAG_CACHE) > _STATE_ETAG_CACHE_MAX_ENTRIES:
        _STATE_ETAG_CACHE.popitem(last=False)


def _static_gzip_cache_get(key: tuple[str, int, int]) -> bytes | None:
    hit = _STATIC_GZIP_CACHE.get(key)
    if hit is not None:
        _STATIC_GZIP_CACHE.move_to_end(key)
    return hit


def _static_gzip_cache_put(key: tuple[str, int, int], data: bytes) -> None:
    global _STATIC_GZIP_CACHE_BYTES
    size = len(data)
    if size > _STATIC_GZIP_CACHE_MAX_BYTES:
        return
    prev = _STATIC_GZIP_CACHE.pop(key, None)
    if prev is not None:
        _STATIC_GZIP_CACHE_BYTES = max(0, _STATIC_GZIP_CACHE_BYTES - len(prev))
    _STATIC_GZIP_CACHE[key] = data
    _STATIC_GZIP_CACHE.move_to_end(key)
    _STATIC_GZIP_CACHE_BYTES += size
    while (
        len(_STATIC_GZIP_CACHE) > _STATIC_GZIP_CACHE_MAX_ENTRIES
        or _STATIC_GZIP_CACHE_BYTES > _STATIC_GZIP_CACHE_MAX_BYTES
    ) and _STATIC_GZIP_CACHE:
        _, evicted = _STATIC_GZIP_CACHE.popitem(last=False)
        _STATIC_GZIP_CACHE_BYTES = max(0, _STATIC_GZIP_CACHE_BYTES - len(evicted))
_IMMUTABLE_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}$")
_CONTENT_HASHED_CHUNK_RE = re.compile(r"^dist/chunks/[^/]+-[A-Za-z0-9_-]{8}\.(?:js|mjs|css)$")
_BUILD_HASH_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+-[0-9a-fA-F]{8}$")
_COMPRESSIBLE_STATIC_EXTS: frozenset[str] = frozenset({".html", ".js", ".mjs", ".css", ".json", ".svg"})
_VERSIONABLE_STATIC_EXTS: frozenset[str] = frozenset(
    {".js", ".mjs", ".css", ".json", ".svg", ".woff2", ".png", ".jpg", ".jpeg", ".webp", ".ico"}
)
_GZIP_MIN_BYTES = 512


def _state_revision_signature(
    ctx: RouterContext,
    *,
    role_id: str | None,
    world_id: str | None,
    scope: str,
    user_id: str | None,
    eff_port: int,
) -> tuple[int, _ViewVersion]:
    svc = ctx.service
    rev_fn = getattr(svc, "current_state_revision", None)
    rev_num = int(rev_fn()) if callable(rev_fn) else int(getattr(getattr(svc, "storage", None), "write_revision", 0) or 0)
    rid = svc.resolve_canonical_role_id(role_id)
    pres = svc.storage.get_presence(rid)
    wid = world_id or (pres.world_id if pres else "")
    owner = svc.private_owner(rid) if scope == "private" else "group"
    target = svc.memory_target(rid) if scope == "private" else None
    if target and user_id and str(target.get("user_id") or "") != user_id:
        owner = None
    authorization = str((target or {}).get("authorization_version") or "")
    presence_updated = pres.updated_at if pres else ""
    commute_bucket = int(time.time() // (1 if pres and pres.state == "commuting" else 60))
    tunnel_url = ""
    try:
        tm = getattr(ctx, "tunnel_manager", None)
        t_stat = tm.status() if tm is not None else None
        if isinstance(t_stat, dict):
            tunnel_url = str(t_stat.get("public_url") or t_stat.get("status") or "")
    except Exception:
        pass
    cb = getattr(ctx, "companion_bridge", None)
    mood_epoch = int(getattr(cb, "_mood_cache_epoch", 0) or 0) if cb is not None else 0
    snap_epoch = int(getattr(cb, "_snapshot_cache_epoch", 0) or 0) if cb is not None else 0
    cb_conn = bool(getattr(cb, "is_connected", False)) if cb is not None else False
    live_dev_rev = int(getattr(svc, "_live_device_revision", 0) or 0)
    live_ctx = getattr(svc, "_live_user_context", None)
    live_ts = (
        str(live_ctx.get("observed_at") or live_ctx.get("updated_at") or "")
        if isinstance(live_ctx, dict)
        else ""
    )
    live_ts = f"{live_dev_rev}:{live_ts}"
    sse_seq = int(getattr(getattr(svc, "sse_hub", None), "latest_seq", 0) or 0)
    art_sig = ""
    try:
        art_jobs = getattr(svc, "_art_jobs", None)
        if isinstance(art_jobs, dict) and art_jobs:
            latest_job = max(
                art_jobs.values(),
                key=lambda j: str(j.get("updated_at") or j.get("created_at") or "") if isinstance(j, dict) else "",
            )
            if isinstance(latest_job, dict):
                art_sig = f"{len(art_jobs)}:{latest_job.get('status', '')}:{latest_job.get('updated_at', '')}"
    except Exception:
        pass
    wx_sig = int(getattr(getattr(svc, "weather_service", None), "revision", 0))
    sig = _ViewVersion(
        owner, authorization, rid, str(getattr(svc.sse_hub, "server_boot_id", "")), wid, sse_seq,
        rev_num, wx_sig,
        (presence_updated, commute_bucket, tunnel_url, cb_conn, mood_epoch, snap_epoch, live_ts, art_sig, eff_port),
    )
    return rev_num, sig


async def _encode_cached_json(
    req: NeutralRequest,
    data: dict[str, Any],
    *,
    endpoint: str,
    cache_key: tuple[Any, ...],
    rev_num: int,
    rev_sig: _ViewVersion,
) -> HttpResult:
    if req.is_dashboard:
        return ok(data)
    envelope = ok_envelope(data)
    raw = await asyncio.to_thread(_json_bytes, envelope)
    digest = hashlib.sha256(repr(rev_sig[:4]).encode() + raw).hexdigest()[:20]
    etag = f'"mc-{endpoint}-r{rev_num}-{digest}"'
    lifetime = 15.0
    snap = data.get("scene_snapshot") or data.get("snapshot") or {}
    for weather in (snap.get("weather"), snap.get("user_weather")):
        if isinstance(weather, dict) and weather.get("valid_until"):
            try:
                expiry = datetime.fromisoformat(weather["valid_until"])
                lifetime = min(lifetime, (expiry - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError):
                lifetime = 0.0
    if data.get("refresh_required"):
        _STATE_ETAG_CACHE.pop(cache_key, None)
        lifetime = 0.0
    else:
        _etag_cache_put(cache_key, (rev_sig, etag, time.monotonic() + lifetime))
    base_headers: dict[str, str] = {
        "ETag": etag,
        "Cache-Control": "no-cache",
        "Vary": "Accept-Encoding",
    }
    if data.get("refresh_required"):
        base_headers.pop("ETag")
        base_headers["Cache-Control"] = "private, no-store"
    if lifetime > 0 and req.if_none_match(etag):
        return empty(304, headers=base_headers)
    if req.accepts_gzip() and len(raw) >= _GZIP_MIN_BYTES:
        gz = await asyncio.to_thread(gzip.compress, raw, 6) if len(raw) >= 16384 else gzip.compress(raw, compresslevel=6)
        return binary(
            gz,
            "application/json",
            headers={**base_headers, "Content-Encoding": "gzip"},
        )
    return json_result(envelope, headers=base_headers)


def _json_bytes(envelope: dict[str, Any]) -> bytes:
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


async def _read_view(ctx: RouterContext, req: NeutralRequest, endpoint: str) -> HttpResult:
    """Read an optimistic snapshot, retry once on change and never publish a stale validator."""
    args = {
        "role_id": req.q("role_id") or None, "world_id": req.q("world_id") or None,
        "scope": _scope(req), "user_id": _user_id(req),
    }
    lite = req.q_flag("lite") if endpoint == "mobile-bundle" else False
    include_boot = endpoint == "bootstrap" or (endpoint == "mobile-bundle" and not lite and req.q_flag("include_bootstrap"))
    bound = getattr(ctx, "bound_port", None)
    port = int(bound or getattr(ctx, "preferred_port", 18768) or 18768)
    if req.is_dashboard and endpoint == "bootstrap":
        config = getattr(getattr(ctx, "plugin", None), "config", None)
        port = int(bound or resolve_standalone_port(config, default=resolve_standalone_port(ctx.service.config)))
    available = bool(bound) or req.is_standalone
    cache_key = (id(ctx.service), endpoint, *args.values(), lite, include_boot, port, available, req.transport)

    async def version():
        return await asyncio.to_thread(_state_revision_signature, ctx, **args, eff_port=port)

    try:
        rev, initial = await version()
        if not initial.owner:
            return err("窗口授权已失效，请重新连接。", 403, strict=True)
        cached = _etag_cache_get(cache_key)
        if cached and cached[0] == initial and time.monotonic() < cached[2] and req.if_none_match(cached[1]):
            return empty(304, headers={"ETag": cached[1], "Cache-Control": "no-cache", "Vary": "Accept-Encoding"})
        refresh_required = False
        for attempt in range(2):
            if include_boot:
                data = await ctx.service.get_bootstrap(**args)
            elif endpoint == "mobile-bundle":
                data = await ctx.service.get_mobile_projection(**args, lite=lite)
            else:
                data = await ctx.service.get_state(**args)
            rev, final = await version()
            if final[:4] != initial[:4]:
                return err("当前窗口已切换，请重新读取。", 409, strict=True)
            if data.get("weather_revision") == final.weather:
                initial = initial._replace(weather=final.weather)
            if initial == final:
                break
            if attempt:
                if initial.world_id != final.world_id:
                    return err("当前世界已切换，请重新读取。", 409, headers={"Cache-Control": "no-store"})
                # During continuous movement, keep the original event cursor and omit the fast validator.
                refresh_required = True
                final, rev = initial, initial.revision
                break
            initial = final

        if endpoint == "mobile-bundle":
            data = _mobile_bundle(data, lite=lite, include_bootstrap=include_boot)
        elif endpoint == "bootstrap":
            enabled = bool(bound is not None or ctx.service.config.get("enable_standalone_server", True)) if req.is_dashboard else True
            origin = str(ctx.service.config.get("companion_dashboard_url") or ctx.service.config.get("dashboard_url") or "").strip().rstrip("/")
            ports = dict(standalone_port=port, standalone_enabled=enabled, standalone_available=available)
            data.update(**ports, dashboard_origin=origin)
            if isinstance(data.get("config"), dict):
                data["config"].update(ports)
                if origin:
                    data["config"]["dashboard_origin"] = origin
        data.update(revision=rev, latest_sse_seq=final.sequence, server_boot_id=final.boot_id, weather_revision=final.weather)
        if refresh_required:
            data["refresh_required"] = True
        return await _encode_cached_json(
            req, data, endpoint=endpoint, cache_key=cache_key, rev_num=rev, rev_sig=final,
        )
    except ValueError:
        return err("目标角色或世界不可用，请重新选择。", 400)
    except Exception:
        return err("地图状态暂时不可用，请稍后重试。", 503)


@route_handler("bootstrap")
async def bootstrap(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _read_view(ctx, req, "bootstrap")


@route_handler("state")
async def state(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _read_view(ctx, req, "state")


@route_handler("auth_ping")
async def auth_ping(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Lightweight authenticated session liveness probe (Contract C: 401 triggers Android refresh)."""
    scope = _scope(req)

    def current_namespace():
        rid = ctx.service.resolve_canonical_role_id(req.qs("role_id") or None)
        if not ctx.service.storage.get_presence(rid):
            return ""
        return ctx.service.client_scope(rid)

    response = ok(
        {
            "ok": True,
            "authenticated": True,
            "scope": scope,
            "client_scope": await asyncio.to_thread(current_namespace) if scope == "private" else "",
            "latest_sse_seq": int(getattr(getattr(ctx.service, "sse_hub", None), "latest_seq", 0) or 0),
        }
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@route_handler("mobile_bundle")
async def mobile_bundle(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _read_view(ctx, req, "mobile-bundle")


def _mobile_bundle(state_data: dict[str, Any], *, lite: bool, include_bootstrap: bool) -> dict[str, Any]:
    snap = state_data.get("scene_snapshot") if isinstance(state_data.get("scene_snapshot"), dict) else {}
    weather = snap.get("weather") if isinstance(snap.get("weather"), dict) else {}
    indoor_raw = state_data.get("indoor_space") if isinstance(state_data.get("indoor_space"), dict) else None
    indoor_summary: dict[str, Any] | None = None
    if not indoor_raw and snap.get("indoor_space_id"):
        indoor_raw = next((item for item in state_data.get("indoor_spaces") or []
                           if item["space_id"] == snap["indoor_space_id"]), None)
    if indoor_raw:
        rooms_brief = [
            {
                "room_id": r.get("room_id", ""),
                "name": r.get("name", ""),
                "kind": r.get("kind", ""),
                "floor_id": r.get("floor_id", "F1"),
                "furniture_count": r.get("furniture_count", len(r.get("furniture") or [])),
            }
            for r in (indoor_raw.get("rooms") or [])[:16]
            if isinstance(r, dict)
        ]
        indoor_summary = {
            "space_id": indoor_raw.get("space_id", ""),
            "name": indoor_raw.get("name", ""),
            "active_room_id": snap.get("room_id") or "",
            "active_room_name": snap.get("room_name") or "",
            "room_count": indoor_raw.get("room_count", len(indoor_raw.get("rooms") or [])),
            "rooms": rooms_brief,
        }

    recent_memories_pins = [
        {
            "id": m.get("id") or m.get("memory_id") or "",
            "anchor_item": m.get("anchor_item") or m.get("furniture") or "",
            "match_scope": m.get("match_scope") or "place",
            **{k: m.get(k) or "" for k in ("title", "summary", "place_id", "place_name", "room_name", "created_at")},
        }
        for m in (state_data.get("memory_capsules") or [])[:6] if isinstance(m, dict)
    ]

    if lite:
        lite_snap = {
            "role_name": snap.get("role_name", ""),
            "place_id": snap.get("place_id", ""),
            "place_name": snap.get("place_name", ""),
            "city": snap.get("city", ""),
            "room_name": snap.get("room_name", ""),
            "status": snap.get("status", "idle"),
            "activity": snap.get("activity", ""),
            "status_line": snap.get("status_line", ""),
            "solar_phase": snap.get("solar_phase", "day"),
            "local_time_label": snap.get("local_time_label", ""),
            "co_present": bool(snap.get("co_present", False)),
            "distance_arc": snap.get("distance_arc"),
        }
        bundle: dict[str, Any] = {
            "snapshot": lite_snap,
            "weather": weather,
            "indoor_summary": (
                {
                    "active_room_id": indoor_summary["active_room_id"],
                    "active_room_name": indoor_summary["active_room_name"],
                    "room_count": indoor_summary["room_count"],
                }
                if indoor_summary
                else None
            ),
            "recent_memories_pins": [],
            "story_arc": state_data.get("story_arc"),
        }
    else:
        bundle = {
            "snapshot": snap,
            "weather": weather,
            "indoor_summary": indoor_summary,
            "recent_memories_pins": recent_memories_pins,
            "story_arc": state_data.get("story_arc"),
        }
        if include_bootstrap:
            bundle["bootstrap"] = state_data
    return bundle


@route_handler("scene")
async def scene(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(
            await ctx.service.get_scene(
                role_id=req.q("role_id") or None,
                place_id=req.q("place_id") or None,
                scope=_scope(req),
                user_id=_user_id(req),
            )
        )
    except Exception as exc:
        return internal_error("route:scene", exc, "读取此刻场景失败，请稍后重试。")


@route_handler("companion_text_summary")
async def companion_text_summary(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(
            await ctx.service.build_text_summary(
                scope=_scope(req),
                role_id=req.q("role_id") or None,
                world_id=req.q("world_id") or None,
                user_id=_user_id(req),
            )
        )
    except Exception as exc:
        return internal_error("route:companion_text_summary", exc, "生成纯文字陪伴摘要失败，请稍后重试。")


@route_handler("scene_memories")
async def scene_memories(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        raw_limit = req.q("limit")
        try:
            limit = int(raw_limit) if raw_limit else 8
        except (TypeError, ValueError):
            limit = 8
        data = await ctx.service.get_scene_memories(
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            place_id=req.q("place_id") or None,
            room_id=req.q("room_id") or None,
            furniture=req.q("furniture") or "",
            furniture_id=req.q("furniture_id") or "",
            limit=limit,
            scope=_scope(req),
            user_id=_user_id(req),
        )
        return ok(data)
    except ValueError:
        return err("目标地点已变更，请刷新后重新选择。", 400)
    except Exception:
        return err("暂时无法读取地点记忆，请稍后重试。", 503)


_SCHEMA_SEARCH_CACHE: tuple[str, int, dict[str, Any]] | None = None


def _build_settings_search_catalog(schema_path: Path) -> dict[str, Any]:
    """Build a secret-free, value-free global settings search catalog directly from ``_conf_schema.json``."""
    global _SCHEMA_SEARCH_CACHE
    try:
        st = schema_path.stat()
        cache_key = (str(schema_path), int(st.st_mtime_ns))
    except OSError:
        return {"plugin_id": "astrbot_plugin_map_companion", "config_view": "陪伴地图", "sections": [], "entries": [], "count": 0}
    if _SCHEMA_SEARCH_CACHE is not None and _SCHEMA_SEARCH_CACHE[:2] == cache_key:
        return _SCHEMA_SEARCH_CACHE[2]

    raw = json.loads(schema_path.read_text(encoding="utf-8"))
    sections: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    for sec_key, sec_meta in raw.items():
        if not isinstance(sec_meta, dict) or sec_meta.get("type") != "object":
            continue
        sec_title = str(sec_meta.get("description") or sec_key)
        sec_view = str(sec_meta.get("config_view") or "陪伴地图")
        sections.append({
            "key": sec_key,
            "title": sec_title,
            "hint": str(sec_meta.get("hint") or ""),
            "config_view": sec_view,
        })
        items = sec_meta.get("items")
        if not isinstance(items, dict):
            continue
        for leaf_key, meta in items.items():
            if not isinstance(meta, dict):
                continue
            schema_key = f"{sec_key}.{leaf_key}"
            aliases = [
                str(a).strip()
                for a in (meta.get("search_aliases") or [])
                if isinstance(a, str) and a.strip()
            ]
            entries.append({
                "section": sec_key,
                "section_title": sec_title,
                "key": leaf_key,
                "schema_key": schema_key,
                "path": schema_key,
                "description": str(meta.get("description") or leaf_key),
                "hint": str(meta.get("hint") or ""),
                "type": str(meta.get("type") or "string"),
                "options": list(meta.get("options") or []),
                "labels": [str(lb) for lb in (meta.get("labels") or [])],
                "config_view": str(meta.get("config_view") or sec_view),
                "deep_link": f"?config_path={schema_key}",
                "search_aliases": aliases,
            })
    catalog = {
        "plugin_id": "astrbot_plugin_map_companion",
        "config_view": "陪伴地图",
        "sections": sections,
        "entries": entries,
        "count": len(entries),
    }
    _SCHEMA_SEARCH_CACHE = (cache_key[0], cache_key[1], catalog)
    return catalog


@route_handler("settings_search_catalog")
async def settings_search_catalog(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Return full schema-derived settings search catalog (declarations & aliases only, zero secrets/values)."""
    plugin_root = Path(getattr(ctx.service, "plugin_root", Path(__file__).resolve().parent.parent))
    schema_path = plugin_root / "_conf_schema.json"
    try:
        catalog = await asyncio.to_thread(_build_settings_search_catalog, schema_path)
        return ok(catalog)
    except Exception as exc:
        diagnostics.logger.warning("Settings search catalog unavailable: %s", type(exc).__name__)
        return err("设置搜索索引暂时不可用，请稍后重试。", 500)


@route_handler("companion_sync")
async def companion_sync(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Manual trigger from linkage diagnostics popover to hot-sync avatar, schedule, weather & permissions."""
    if _scope(req) != "private":
        return err("群聊视图不支持同步私聊联动状态。", 403, strict=True)
    cb = getattr(ctx, "companion_bridge", None)
    heal_res: dict[str, Any] = {"ok": False, "changed": False, "reason": "standalone"}
    if cb is not None and callable(getattr(cb, "reconcile_permissions_change_async", None)):
        try:
            heal_res = await cb.reconcile_permissions_change_async(force=True, reason="manual_sync")
        except Exception as exc:
            diagnostics.logger.warning("Manual companion sync failed: %s", type(exc).__name__)
            return err("联动同步暂时不可用，请稍后重试。", 500)
    clear_wx = getattr(ctx.service, "clear_host_weather_cache", None)
    if callable(clear_wx):
        clear_wx()
    state = await ctx.service.get_state(
        role_id=req.q("role_id") or None,
        world_id=req.q("world_id") or None,
        scope="private",
        user_id=_user_id(req),
    )
    return ok(
        {
            **heal_res,
            "companion_connected": state.get("companion_connected", False),
            "bridge_tier": state.get("bridge_tier", "standalone"),
            "linkage_status": state.get("linkage_status", "standalone"),
            "linkage_diagnostics": state.get("linkage_diagnostics"),
            "weather_diagnostics": state.get("weather_diagnostics"),
            "scene_snapshot": state.get("scene_snapshot"),
            "companion_permissions": state.get("companion_permissions"),
            "avatar": state.get("avatar"),
        }
    )


@route_handler("weather_status")
async def weather_status(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Return current weather source & plain-Chinese sync diagnostics."""
    try:
        diag = await asyncio.to_thread(
            ctx.service.get_weather_sync_diagnostics,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
            user_id=_user_id(req),
        )
        return ok({"ok": True, "weather_diagnostics": diag, **diag})
    except Exception as exc:
        return internal_error("route:weather_status", exc, "读取天气同步状态失败，请稍后重试。")


@route_handler("weather_sync")
async def weather_sync(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Force-refresh bidirectional weather sync & optionally switch weather_sync_mode."""
    if effective_request_scope(req) != "private":
        return err("群聊模式下禁止手动同步与调整天气。", 403, strict=True)
    try:
        payload = await req.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if effective_request_scope(req, payload=payload) != "private":
        return err("群聊模式下禁止手动同步与调整天气。", 403, strict=True)

    cb = getattr(ctx, "companion_bridge", None)
    if cb is not None:
        inv_fn = getattr(cb, "invalidate_snapshot_cache", None)
        if callable(inv_fn):
            inv_fn()
    try:
        if getattr(ctx.service, "_main_event_loop", None) is None:
            ctx.service.set_main_event_loop(asyncio.get_running_loop())
        eff_uid = str(payload.get("user_id") or _user_id(req) or "").strip() or None
        res = await ctx.service.sync_weather_now(
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            scope="private",
            mode=payload.get("mode") if "mode" in payload else payload.get("weather_sync_mode"),
            force_open_meteo=bool(payload.get("force_open_meteo", False)),
            user_id=eff_uid,
        )
        # Also refresh Map -> Companion external state slot so both sides carry latest weather facts
        if cb is not None:
            snap_obj = res.get("scene_snapshot") if isinstance(res, dict) else None
            target_rid = str(
                payload.get("role_id")
                or req.q("role_id")
                or (snap_obj.get("role_id") if isinstance(snap_obj, dict) else "")
                or ""
            ).strip()
            async_sync = getattr(cb, "sync_cep_v2_external_state_async", None)
            sync_fn = getattr(cb, "sync_cep_v2_external_state", None)
            try:
                if callable(async_sync):
                    await async_sync(scope="private", role_id=target_rid, user_id=eff_uid or "")
                elif callable(sync_fn):
                    await asyncio.to_thread(sync_fn, scope="private", role_id=target_rid, user_id=eff_uid or "")
            except Exception:
                pass
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, fallback="仅私聊窗口可以同步天气。"), 403, strict=True)
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:weather_sync", exc, "手动同步天气失败，请稍后重试。")


@route_handler("companion_linkage_preset")
async def companion_linkage_preset(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Apply or guide a one-click companion linkage preset (basic / standard / full)."""
    if _scope(req) != "private":
        return err("群聊视图不支持修改私聊联动预设。", 403)
    from core.services.state_snapshot import LINKAGE_PRESETS

    try:
        payload = await req.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    preset_id = str(payload.get("preset") or "standard").strip().lower()
    if preset_id not in LINKAGE_PRESETS:
        return err(f"未知的联动预设：{preset_id!r}（可选 basic / standard / full）。", 400, strict=True)
    preset_spec = LINKAGE_PRESETS[preset_id]
    desired_caps = list(preset_spec["capabilities"])

    cb = getattr(ctx, "companion_bridge", None)
    if cb is not None and callable(getattr(cb, "reconcile_permissions_change_async", None)):
        try:
            await cb.reconcile_permissions_change_async(force=True, reason=f"preset_{preset_id}")
        except Exception as exc:
            diagnostics.logger.debug("Preset pre-sync skipped: %s", type(exc).__name__)

    state = await ctx.service.get_state(
        role_id=req.q("role_id") or None,
        world_id=req.q("world_id") or None,
        scope="private",
        user_id=_user_id(req),
    )
    diag = state.get("linkage_diagnostics") or {}
    perms = state.get("companion_permissions") or {}
    granted = {str(c).strip() for c in (perms.get("granted") or ()) if str(c).strip()}
    unavailable = {str(c).strip() for c in (perms.get("unavailable") or ()) if str(c).strip()}
    missing = [c for c in desired_caps if c not in granted and c not in unavailable]
    connected = bool(state.get("companion_connected", False))
    already_satisfied = connected and bool(diag.get("authorized")) and not missing

    if not connected:
        msg = "当前尚未检测到运行中的「我会永远陪着你」陪伴小屋插件，安装并启用后即可一键开启联动。"
    elif already_satisfied:
        msg = f"「{preset_spec['label']}」所需能力已全部就绪！"
    else:
        msg = (
            f"已为你整理「{preset_spec['label']}」所需权限清单（尚缺 {len(missing)} 项）。"
            "出于隐私安全边界，请在陪伴小屋的扩展授权面板中一键确认放行。"
        )
    return ok(
        {
            "ok": True,
            "preset": preset_id,
            "preset_label": preset_spec["label"],
            "preset_description": preset_spec["description"],
            "requested_capabilities": desired_caps,
            "missing_capabilities": missing,
            "unavailable_capabilities": [c for c in desired_caps if c in unavailable],
            "already_satisfied": already_satisfied,
            "requires_cottage_confirm": bool(connected and not already_satisfied),
            "message": msg,
            "companion_connected": connected,
            "linkage_status": state.get("linkage_status", "standalone"),
            "linkage_diagnostics": diag,
            "companion_permissions": perms,
        }
    )


@route_handler("memory_atlas_jump")
async def memory_atlas_jump(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            payload = {}
        jump_fn = None
        mb = getattr(ctx, "memory_bridge", None)
        if mb is not None and callable(getattr(mb, "stage_atlas_jump", None)):
            jump_fn = mb.stage_atlas_jump
        elif callable(getattr(ctx.service, "_memory_atlas_jump_fn", None)):
            jump_fn = ctx.service._memory_atlas_jump_fn
        raw_ttl = payload.get("ttl_seconds", 120.0)
        try:
            ttl_val = float(raw_ttl)
        except (TypeError, ValueError):
            ttl_val = 120.0
        kwargs = {
            "geo_place_id": str(payload.get("geo_place_id") or payload.get("place_id") or "").strip()[:96],
            "place_name": str(payload.get("place_name") or "").strip()[:80],
            "memory_id": str(payload.get("memory_id") or "").strip()[:96],
            "world_id": str(payload.get("world_id") or "").strip()[:96],
            "view": str(payload.get("view") or "atlas").strip()[:24] or "atlas",
            "tab": str(payload.get("tab") or "vector").strip()[:24] or "vector",
            "dim": str(payload.get("dim") or "3d").strip()[:16] or "3d",
            "ttl_seconds": ttl_val,
            "scope": effective_request_scope(req, payload=payload),
            "user_id": _user_id(req) or "",
        }
        if callable(jump_fn):
            if inspect.iscoroutinefunction(jump_fn):
                res = await jump_fn(**kwargs)
            else:
                res = await asyncio.to_thread(jump_fn, **kwargs)
                if inspect.isawaitable(res):
                    res = await res
            return ok(res if isinstance(res, dict) else {"ok": True})
        query = {"view": kwargs["view"], "tab": kwargs["tab"], "dim": kwargs["dim"]}
        for k in ("geo_place_id", "place_name", "memory_id", "world_id"):
            if kwargs[k]:
                query[k] = kwargs[k]
        connected_fn = getattr(ctx.service, "_memory_connected_fn", None)
        installed = bool(connected_fn()) if callable(connected_fn) else False
        return ok({
            "ok": True,
            "installed": installed,
            "intent_staged": False,
            "matched_count": 0 if not installed else None,
            "target_plugin": "astrbot_plugin_memory_companion",
            "target_page": "记忆面板",
            "query": query,
        })
    except Exception as exc:
        return safe_handler_error("route:memory_atlas_jump", exc, "准备记忆星图跳转失败，请稍后重试。", prefix="准备记忆星图跳转失败：")


@route_handler("worlds")
async def worlds(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return ok(
        await asyncio.to_thread(
            ctx.service.list_worlds,
            role_id=req.q("role_id") or None,
            scope=effective_request_scope(req),
        )
    )


# --------------------------------------------------------------- Photos & memories
@route_handler("photos_delete")
async def photos_delete(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅限私聊窗口操作。", 403)
        pin_id = str(payload.get("pin_id") or payload.get("photo_id") or "").strip()
        res = await asyncio.to_thread(
            ctx.service.delete_photo_pin,
            pin_id,
            role_id=payload.get("role_id"),
            world_id=payload.get("world_id"),
        )
        if not res.get("deleted"):
            return err("未找到该地点照片钉", 404)
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:photos_delete", exc, "删除地点照片钉失败，请稍后重试。")


@route_handler("memories_delete")
async def memories_delete(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if _scope(req) != "private":
        return err("仅限私聊窗口操作。", 403)
    try:
        res = await asyncio.to_thread(
            ctx.service.delete_memory, req.param("memory_id").strip(),
            role_id=req.q("role_id") or None, world_id=req.q("world_id") or None,
        )
    except ValueError:
        return err("未找到该本地记忆胶囊", 404)
    except Exception:
        return err("删除失败，请稍后重试。", 503)
    if not res.get("deleted"):
        return err("未找到该本地记忆胶囊", 404)
    return ok(res)


@route_handler("memories_delete_post")
async def memories_delete_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅限私聊窗口操作。", 403)
        memory_id = str(payload.get("memory_id") or payload.get("id") or "").strip()
        res = await asyncio.to_thread(
            ctx.service.delete_memory, memory_id,
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
        )
    except ValueError:
        return err("未找到该本地记忆胶囊", 404)
    except Exception:
        return err("删除失败，请稍后重试。", 503)
    if not res.get("deleted"):
        return err("未找到该本地记忆胶囊", 404)
    return ok(res)


# --------------------------------------------------------------- Providers, skills, itinerary
@route_handler("providers")
async def providers(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.scene_art_bridge.list_available_providers))
    except Exception as exc:
        return safe_handler_error("route:providers", exc, "查询可用模型列表失败，请稍后重试。", prefix="查询可用模型列表失败：")


@route_handler("skills_tools")
async def skills_tools(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.service.get_skill_tools_status))
    except Exception as exc:
        return safe_handler_error("route:skills_tools", exc, "查询内置技能工具列表失败，请稍后重试。", prefix="查询内置技能工具列表失败：")


@route_handler("itinerary_get")
async def itinerary_get(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("请在私人窗口查看行程。", 403, strict=True)
    try:
        result = ok(
            await asyncio.to_thread(
                ctx.service.get_itinerary,
                role_id=req.q("role_id") or None,
                world_id=req.q("world_id") or None,
            )
        )
        result.headers["Cache-Control"] = "private, no-store"
        return result
    except ValueError:
        return err("目标行程不可用，请重新选择。", 400)
    except Exception:
        return err("当前无法读取行程，请稍后重试。", 503)


# --------------------------------------------------------------- POI / Geo
@route_handler("poi_search")
async def poi_search(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        lat = float(req.q("lat")) if req.q("lat") else None
        lng = float(req.q("lng")) if req.q("lng") else None
        mode = str(req.q("mode") or "all").strip().lower()
        return ok(
            await ctx.service.search_poi(
                q=str(req.q("q") or ""),
                world_id=req.q("world_id") or None,
                lat=lat,
                lng=lng,
                mode=mode,
                purpose=req.qs("purpose", "suggest"),
            )
        )
    except Exception as exc:
        return safe_handler_error("route:poi_search", exc, "地理搜索暂不可用，请稍后重试。")


def _lat_lng(req: NeutralRequest) -> tuple[float, float]:
    return checked_lat_lng(req.q("lat"), req.q("lng"))


@route_handler("geo_wiki_summary")
async def geo_wiki_summary(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        lat, lng = _lat_lng(req)
    except ValueError:
        return err("经纬度参数格式无效", 400)
    query = str(req.q("q") or req.q("query") or "").strip()
    wiki_title = str(req.q("wiki_title") or "").strip()
    wiki_en_title = str(req.q("wiki_en_title") or "").strip()
    try:
        radius = int(req.q("radius", 10000))
    except (TypeError, ValueError, OverflowError):
        return err("搜索半径必须为整数。", 400)
    try:
        wiki_kwargs: dict[str, Any] = {"query": query, "radius_m": radius}
        if wiki_title:
            wiki_kwargs["wiki_title"] = wiki_title
        if wiki_en_title:
            wiki_kwargs["wiki_en_title"] = wiki_en_title
        data = await ctx.service.geo_gateway.fetch_wiki_knowledge_card(lat, lng, **wiki_kwargs)
        return ok(data)
    except Exception:
        return err("百科知识卡片暂不可用，请稍后重试。", 502)


@route_handler("geo_streetview")
async def geo_streetview(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        lat, lng = _lat_lng(req)
    except ValueError:
        return err("经纬度参数格式无效", 400)
    try:
        radius = int(req.q("radius", 400))
    except (TypeError, ValueError, OverflowError):
        return err("搜索半径必须为整数。", 400)
    try:
        return ok(await ctx.service.geo_gateway.fetch_streetview_nearby(lat, lng, radius_m=radius))
    except Exception:
        return err("开源街景查询暂不可用，请稍后重试。", 502)


@route_handler("geo_solar")
async def geo_solar(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    compute_solar_elevation, compute_subsolar_point = _solar_fns()
    lat_raw = req.q("lat")
    lng_raw = req.q("lng")
    if lat_raw is not None and lng_raw is not None:
        try:
            return ok(compute_solar_elevation(float(lat_raw), float(lng_raw)))
        except ValueError:
            return err("经纬度参数格式无效", 400)
        except Exception as exc:
            if not req.is_dashboard:
                raise
            return safe_handler_error("route:geo_solar", exc, "计算太阳高度角失败，请稍后重试。")
    return ok(compute_subsolar_point())


@route_handler("google3d_session")
async def google3d_session(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        res = await asyncio.to_thread(
            ctx.service.request_google3d_session,
            force_new=bool(payload.get("force_new", False)),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:google3d_session", exc, "获取 3D 地图会话失败，请稍后重试。")


# --------------------------------------------------------------- WorldPack & offline GeoJSON
@route_handler("worldpack_export")
async def worldpack_export(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if _scope(req) != "private":
            return err("仅私人窗口可以导出世界模板。", 403)
        fmt = str(req.q("format") or "base64").strip().lower()
        binary_zip = fmt == "zip" and not req.is_dashboard
        res = await asyncio.to_thread(
            ctx.service.export_worldpack,
            world_id=req.q("world_id") or None,
            role_id=req.q("role_id") or ctx.service._primary_role_id(),
            fmt="bytes" if binary_zip else ("preview" if fmt == "preview" else "base64"),
            names=req.q_flag("include_names"),
            place_ids=req.q_ids("place_ids"),
            selected_art=req.q_ids("assets") or frozenset(),
            cleaner=sanitize_and_strip_exif,
        )
        if req.q("preview_hash") is not None and req.q("preview_hash") != res["preview_hash"]:
            return err("分享内容已有变化，请重新预览。", 409)
        if binary_zip:
            return binary(
                res["bytes"],
                "application/zip",
                headers={"Content-Disposition": f'attachment; filename="{res["filename"]}"',
                         "Cache-Control": "private, no-store", "X-Preview-Hash": res["preview_hash"]},
            )
        return json_result(ok_envelope(res), headers={"Cache-Control": "private, no-store"})
    except Exception as exc:
        return safe_handler_error("route:worldpack_export", exc, "导出世界包失败，请稍后重试。")


@route_handler("worldpack_import")
async def worldpack_import(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        ctype = req.content_type
        if not req.is_dashboard and ("zip" in ctype or "octet-stream" in ctype):
            raw_bytes = await req.read()
            payload = {
                "raw_bytes": raw_bytes, "role_id": req.q("role_id") or None,
                "request_id": req.q("request_id"), "preview": req.q_flag("preview"),
                "preview_hash": req.q("preview_hash"),
                "expected_world_id": req.q("expected_world_id"),
            }
        else:
            payload = await req.json()
        if _scope(req) != "private":
            return err("仅私人窗口可以导入世界。", 403)
        return ok(await asyncio.to_thread(ctx.service.import_worldpack, payload, cleaner=sanitize_and_strip_exif))
    except Exception as exc:
        return safe_handler_error("route:worldpack_import", exc, "导入世界包失败，请稍后重试。")


@route_handler("wishlist_list")
async def wishlist_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await asyncio.to_thread(
            ctx.service.list_wishlist,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
            status=req.q("status") or None,
        )
        return ok(res)
    except Exception:
        return err("暂时无法读取愿望清单，请稍后重试。", 503)


@route_handler("offline_geo")
async def offline_geo(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    detail = str(req.q("detail") or "").strip().lower()
    prefer_hd = detail in ("hd", "10m", "high", "1", "true")
    return json_result(await asyncio.to_thread(ctx.service.get_offline_geo, prefer_hd=prefer_hd))


@route_handler("user_return_home")
async def user_return_home(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if _scope(req) == "group":
        return err("群聊视图禁止操作个人旅途定位状态。", 403)
    payload = await req.json()
    try:
        res = await asyncio.to_thread(
            ctx.service.confirm_user_returned_home,
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:user_return_home", exc, "确认回到主城失败，请稍后重试。")


# --------------------------------------------------------------- Tiles & proxies
def _tile_coords(req: NeutralRequest) -> tuple[int, int, int]:
    return int(req.param("z")), int(req.param("x")), int(req.param("y"))


def _tile_source(req: NeutralRequest) -> str:
    raw_source = req.param("source")
    return "aws_terrarium" if raw_source == "terrain" else raw_source


def _etag_of(payload: bytes) -> str:
    return f'"{hashlib.blake2b(payload, digest_size=12).hexdigest()}"'


def _is_gzip(payload: bytes) -> bool:
    return len(payload) >= 2 and payload[:2] == b"\x1f\x8b"


def _is_immutable_proxy_asset(target_url: str) -> bool:
    low = (target_url or "").lower()
    if "/elevation-tiles-prod/terrarium/" in low:
        return True
    if "tiles.openfreemap.org/" in low:
        if low.endswith(".pbf") and ("/planet/20" in low or "/backup_planet/20" in low):
            return True
        if "/sprites/" in low and low.endswith((".json", ".png")):
            return True
    return False


@route_handler("tile")
async def tile(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    source = _tile_source(req)
    try:
        z, x, y = _tile_coords(req)
    except ValueError:
        return err("Invalid tile coordinates", 400)
    try:
        payload, content_type = await ctx.service.geo_gateway.fetch_tile(source, z, x, y)
        clean_ctype = content_type.split(";")[0].strip()
        if req.is_dashboard:
            return binary(
                payload,
                clean_ctype or "application/octet-stream",
                headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
            )
        etag = ctx.service.geo_gateway.get_cached_etag_for_tile(source, z, x, y) or _etag_of(payload)
        if source.startswith("esri_"):
            cache_ctrl = "public, max-age=3600"
        elif source == "aws_terrarium":
            cache_ctrl = "public, max-age=604800, immutable"
        else:
            cache_ctrl = "public, max-age=86400"
        if req.if_none_match(etag):
            return empty(304, headers={"ETag": etag, "Cache-Control": cache_ctrl})
        return binary(
            payload,
            clean_ctype,
            headers={"ETag": etag, "Cache-Control": cache_ctrl, "X-Content-Type-Options": "nosniff"},
        )
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止代理目标瓦片地址"), 403)
    except FileNotFoundError:
        return err("未找到目标瓦片资源", 404)
    except Exception as exc:
        if getattr(exc, "status_code", None) in (204, 404) and getattr(exc, "category", "") == "not_found":
            return empty(
                204,
                headers={
                    "Cache-Control": "public, max-age=3600",
                    "X-Content-Type-Options": "nosniff",
                    "X-MC-Tile-Status": "empty-404",
                },
            )
        src_lbl = getattr(exc, "source", "")
        st_code = getattr(exc, "status_code", 0)
        cat_lbl = getattr(exc, "category", "")
        if src_lbl and st_code:
            diagnostics.logger.warning(
                "route:tile upstream unavailable (source=%s status=%s category=%s)",
                src_lbl,
                st_code,
                cat_lbl or "error",
            )
            http_st = 429 if st_code == 429 else (503 if st_code == 503 else 502)
            return err(f"上游瓦片服务暂不可用（{src_lbl}:{st_code}），请稍后重试。", http_st)
        return internal_error("route:tile", exc, "上游瓦片服务暂不可用，请稍后重试。", status=502)


@route_handler("tile_b64")
async def tile_b64(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    source = _tile_source(req)
    try:
        z, x, y = _tile_coords(req)
    except ValueError:
        return err("Invalid tile coordinates", 400)
    try:
        payload, content_type = await ctx.service.geo_gateway.fetch_tile(source, z, x, y)
        return ok(
            {
                "content_type": content_type.split(";")[0].strip(),
                "base64": base64.b64encode(payload).decode("ascii"),
            }
        )
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止代理目标瓦片地址"), 403)
    except FileNotFoundError:
        return err("未找到目标瓦片资源", 404)
    except Exception as exc:
        if getattr(exc, "status_code", None) in (204, 404) and getattr(exc, "category", "") == "not_found":
            return ok({"content_type": "image/png", "base64": "", "empty": True, "status": 204})
        src_lbl = getattr(exc, "source", "")
        st_code = getattr(exc, "status_code", 0)
        cat_lbl = getattr(exc, "category", "")
        if src_lbl and st_code:
            diagnostics.logger.warning(
                "route:tile_b64 upstream unavailable (source=%s status=%s category=%s)",
                src_lbl,
                st_code,
                cat_lbl or "error",
            )
            http_st = 429 if st_code == 429 else (503 if st_code == 503 else 502)
            return err(f"上游瓦片服务暂不可用（{src_lbl}:{st_code}），请稍后重试。", http_st)
        return internal_error("route:tile_b64", exc, "上游瓦片服务暂不可用，请稍后重试。", status=502)


@route_handler("tiles_batch_b64")
async def tiles_batch_b64(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Concurrently fetch up to 16 strictly allowlisted tile/proxy paths as Base64."""
    try:
        body = await req.json()
        return ok(await ctx.service.geo_gateway.fetch_tiles_batch_b64(body.get("requests")))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止代理目标瓦片地址"), 403)
    except Exception as exc:
        return internal_error("route:tiles_batch_b64", exc, "批量瓦片拉取暂不可用，请稍后重试。", status=502)


@route_handler("tiles_prefetch")
async def tiles_prefetch(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Smart rate-limited neighborhood tile prefetch (<= 8 neighbors, memory-only for Esri/AMap)."""
    try:
        payload = await req.json()
        provider = str(payload.get("provider") or payload.get("source") or "").strip()
        if not provider:
            return err("缺少瓦片源参数 provider", 400)
        try:
            z = int(payload["z"])
            x = int(payload["x"])
            y = int(payload["y"])
        except (KeyError, TypeError, ValueError):
            return err("瓦片坐标参数 z/x/y 无效", 400)
        loop = asyncio.get_running_loop()
        return ok(
            await asyncio.to_thread(
                ctx.service.geo_gateway.schedule_neighbor_prefetch,
                provider,
                z,
                x,
                y,
                loop=loop,
            )
        )
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止预热目标瓦片源"), 403)
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:tiles_prefetch", exc, "瓦片预热调度失败，请稍后重试。")


_EMPTY_SPRITE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


@route_handler("tile_proxy")
async def tile_proxy(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    target_url = str(req.q("url") or "").strip()
    if not target_url:
        return err("缺少目标地址参数 url", 400)
    # MapLibre appends sprite suffixes (.json / @2x.png) BEFORE `?url=...`; re-attach cleanly!
    suffix = req.param("suffix")
    if suffix and not target_url.lower().endswith(suffix.lower()):
        target_url = f"{target_url}{suffix}"
    try:
        payload, content_type = await ctx.service.geo_gateway.fetch_allowlisted_proxy_url(target_url)
        clean_ctype = content_type.split(";")[0].strip()
        tile_base = "mcbridge://" if req.is_dashboard else standalone_tile_base(req)
        tilejson_rewritten = False
        if ctx.service.geo_gateway.is_tilejson_rewrite_candidate(clean_ctype, target_url):
            if _is_gzip(payload) or len(payload) > 32768:
                payload, tilejson_rewritten = await asyncio.to_thread(
                    ctx.service.geo_gateway.rewrite_tilejson_payload_urls,
                    payload,
                    clean_ctype,
                    tile_base,
                    target_url,
                )
            else:
                payload, tilejson_rewritten = ctx.service.geo_gateway.rewrite_tilejson_payload_urls(
                    payload,
                    clean_ctype,
                    tile_base,
                    source_url=target_url,
                )
        if tilejson_rewritten:
            clean_ctype = "application/json"
        if req.is_dashboard:
            hdrs = {"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"}
            if _is_gzip(payload):
                hdrs["Content-Encoding"] = "gzip"
                hdrs["Vary"] = "Accept-Encoding"
            return binary(payload, clean_ctype or "application/octet-stream", headers=hdrs)
        etag = (
            _etag_of(payload)
            if tilejson_rewritten
            else (ctx.service.geo_gateway.get_cached_etag_for_proxy_url(target_url) or _etag_of(payload))
        )
        if tilejson_rewritten:
            cache_ctrl = "public, max-age=1800"
        elif "arcgisonline.com" in target_url.lower():
            cache_ctrl = "public, max-age=3600"
        elif _is_immutable_proxy_asset(target_url):
            cache_ctrl = "public, max-age=604800, immutable"
        else:
            cache_ctrl = "public, max-age=86400"
        vary_hdr = (
            "Accept-Encoding, X-Forwarded-Prefix, X-Forwarded-Host, X-Forwarded-Proto"
            if tilejson_rewritten
            else "Accept-Encoding" if _is_gzip(payload) or (len(payload) > 8192 and not clean_ctype.startswith("image/")) else None
        )
        if req.if_none_match(etag):
            hdrs_304 = {"ETag": etag, "Cache-Control": cache_ctrl}
            if vary_hdr:
                hdrs_304["Vary"] = vary_hdr
            return empty(304, headers=hdrs_304)
        headers = {"ETag": etag, "Cache-Control": cache_ctrl, "X-Content-Type-Options": "nosniff"}
        if vary_hdr:
            headers["Vary"] = vary_hdr
        body = payload
        accepts_gzip = req.accepts_gzip()
        if _is_gzip(payload):
            if accepts_gzip:
                headers["Content-Encoding"] = "gzip"
            else:
                body = await asyncio.to_thread(
                    decompress_gzip_bounded, payload, MAX_PROXY_DECOMPRESSED_BYTES
                )
        elif accepts_gzip and len(payload) > 8192 and not clean_ctype.startswith("image/"):
            body = await asyncio.to_thread(gzip.compress, payload, 4)
            headers["Content-Encoding"] = "gzip"
        return binary(body, clean_ctype, headers=headers)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止代理目标地址"), 403)
    except Exception as exc:
        low_url = target_url.lower()
        # Graceful empty sprite fallback so transient sprite CDN blips never flood MapLibre
        # with 502 + 25+ missing-icon console warnings (SSRF violations already returned 403 above!).
        if "/sprites/" in low_url and low_url.endswith(".json"):
            return binary(
                b"{}",
                "application/json",
                headers={
                    "Cache-Control": "public, max-age=60",
                    "X-Content-Type-Options": "nosniff",
                    "X-MC-Fallback": "empty-sprite",
                },
            )
        if "/sprites/" in low_url and low_url.endswith(".png"):
            return binary(
                _EMPTY_SPRITE_PNG,
                "image/png",
                headers={
                    "Cache-Control": "public, max-age=60",
                    "X-Content-Type-Options": "nosniff",
                    "X-MC-Fallback": "empty-sprite",
                },
            )
        if getattr(exc, "status_code", None) in (204, 404) and getattr(exc, "category", "") == "not_found":
            if low_url.endswith((".pbf", ".png", ".jpg", ".jpeg", ".webp", ".mvt")):
                return empty(
                    204,
                    headers={
                        "Cache-Control": "public, max-age=3600",
                        "X-Content-Type-Options": "nosniff",
                        "X-MC-Tile-Status": "empty-404",
                    },
                )
        src_lbl = getattr(exc, "source", "")
        st_code = getattr(exc, "status_code", 0)
        cat_lbl = getattr(exc, "category", "")
        if src_lbl and st_code:
            diagnostics.logger.warning(
                "route:tile_proxy upstream unavailable (source=%s status=%s category=%s)",
                src_lbl,
                st_code,
                cat_lbl or "error",
            )
            http_st = 429 if st_code == 429 else (503 if st_code == 503 else 502)
            return err(f"瓦片或样式代理暂不可用（{src_lbl}:{st_code}），请稍后重试。", http_st)
        return internal_error("route:tile_proxy", exc, "瓦片或样式代理暂不可用，请稍后重试。", status=502)


@route_handler("tile_proxy_b64")
async def tile_proxy_b64(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    target_url = str(req.q("url") or "").strip()
    if not target_url:
        return err("缺少目标地址参数 url", 400)
    try:
        payload, content_type = await ctx.service.geo_gateway.fetch_allowlisted_proxy_url(target_url)
        if _is_gzip(payload):
            payload = await asyncio.to_thread(
                decompress_gzip_bounded, payload, MAX_PROXY_DECOMPRESSED_BYTES
            )
        tile_base = "mcbridge://" if req.is_dashboard else standalone_tile_base(req)
        if ctx.service.geo_gateway.is_tilejson_rewrite_candidate(content_type, target_url):
            payload, _rewritten = ctx.service.geo_gateway.rewrite_tilejson_payload_urls(
                payload, content_type, tile_base, source_url=target_url
            )
        return ok(
            {
                "content_type": content_type.split(";")[0].strip(),
                "base64": base64.b64encode(payload).decode("ascii"),
            }
        )
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "禁止代理目标地址"), 403)
    except Exception as exc:
        low_url = target_url.lower()
        if getattr(exc, "status_code", None) in (204, 404) and getattr(exc, "category", "") == "not_found":
            if low_url.endswith((".pbf", ".png", ".jpg", ".jpeg", ".webp", ".mvt")):
                return ok({"content_type": "image/png", "base64": "", "empty": True, "status": 204})
        src_lbl = getattr(exc, "source", "")
        st_code = getattr(exc, "status_code", 0)
        cat_lbl = getattr(exc, "category", "")
        if src_lbl and st_code:
            diagnostics.logger.warning(
                "route:tile_proxy_b64 upstream unavailable (source=%s status=%s category=%s)",
                src_lbl,
                st_code,
                cat_lbl or "error",
            )
            http_st = 429 if st_code == 429 else (503 if st_code == 503 else 502)
            return err(f"瓦片或样式代理暂不可用（{src_lbl}:{st_code}），请稍后重试。", http_st)
        return internal_error("route:tile_proxy_b64", exc, "瓦片或样式代理暂不可用，请稍后重试。", status=502)


@route_handler("tile_style")
async def tile_style(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    theme = req.param("theme") or "muji_paper"
    if req.is_dashboard:
        bridge = str(req.q("bridge") or "").strip() in ("1", "true", "yes")
        tile_base = "mcbridge://" if bridge else DASHBOARD_TILE_BASE
    else:
        tile_base = standalone_tile_base(req)
    mode = str(req.q("mode") or "").strip().lower()
    if mode in ("offline", "offline_globe", "tier0_offline"):
        style = await asyncio.to_thread(
            ctx.service.offline_packs.build_offline_maplibre_style, theme_id=theme, tile_base_url=tile_base
        )
    elif mode in ("3d_buildings", "vector3d", "satellite", "sentinel2", "classic", "night", "raster"):
        style = await ctx.service.geo_gateway.build_maplibre_style_resolved(
            theme_id=theme,
            tile_base_url=tile_base,
            map_layer_mode=mode,
        )
        if mode in ("vector3d", "3d_buildings"):
            if not (style.get("metadata") or {}).get("mc_has_3d_buildings"):
                local = await asyncio.to_thread(ctx.service.offline_packs.building_sources, tile_base)
                ctx.service.geo_gateway.add_local_buildings(style, local, theme)
    else:
        style = ctx.service.geo_gateway.build_maplibre_style(theme_id=theme, tile_base_url=tile_base)
    return json_result(style)


# --------------------------------------------------------------- v3.4.0 Performance Tuner, Expansion Hub & Custom 3D Avatars
def _decode_b64_payload(payload: dict[str, Any]) -> bytes:
    raw_b64 = str(payload.get("base64") or payload.get("data_base64") or payload.get("data_url") or "").strip()
    if not raw_b64:
        return b""
    if raw_b64.startswith("data:") and "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]
    return base64.b64decode(raw_b64, validate=False)


def _client_hw_from_query(req: NeutralRequest) -> dict[str, Any] | None:
    keys = (
        "gpu_renderer",
        "gpu_vendor",
        "gpu_tier",
        "device_memory_gb",
        "hardware_concurrency",
        "device_pixel_ratio",
        "refresh_rate_hz",
        "webgl2_supported",
        "webgl1_supported",
        "save_data",
        "embed_mode",
        "render_tier_probe",
    )
    out: dict[str, Any] = {}
    for k in keys:
        val = req.q(k)
        if val is not None and str(val).strip() != "":
            if k in ("webgl2_supported", "webgl1_supported", "save_data"):
                out[k] = str(val).strip().lower() not in ("0", "false", "no")
            else:
                out[k] = val
    return out or None


@route_handler("performance_tuning_get")
async def performance_tuning_get(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.service.get_performance_tuning, client_hardware=_client_hw_from_query(req)))
    except Exception as exc:
        return internal_error("route:performance_tuning_get", exc, "读取性能调优配置失败，请稍后重试。")


@route_handler("performance_tuning_update")
async def performance_tuning_update(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        result = await asyncio.to_thread(ctx.service.update_performance_tuning, payload)
        tool_warnings = await ctx.service.sync_tool_availability()
        result["sync_warnings"] = [*(result.get("sync_warnings") or []), *(tool_warnings or [])]
        return ok(result)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:performance_tuning_update", exc, "保存性能调优配置失败，请稍后重试。")


@route_handler("performance_tuning_reset")
async def performance_tuning_reset(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        result = await asyncio.to_thread(
            ctx.service.reset_performance_tuning,
            field_key=str(payload.get("field") or payload.get("key") or "").strip(),
            client_hardware=payload.get("client_hardware"),
        )
        tool_warnings = await ctx.service.sync_tool_availability()
        result["sync_warnings"] = [*(result.get("sync_warnings") or []), *(tool_warnings or [])]
        return ok(result)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:performance_tuning_reset", exc, "恢复性能默认配置失败，请稍后重试。")


@route_handler("packs_list")
async def packs_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.service.list_expansion_packs))
    except Exception as exc:
        return internal_error("route:packs_list", exc, "读取拓展包目录失败，请稍后重试。")


@route_handler("packs_capabilities")
async def packs_capabilities(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.service.get_expansion_capabilities))
    except Exception as exc:
        return internal_error("route:packs_capabilities", exc, "读取拓展包能力状态失败，请稍后重试。")


@route_handler("packs_download")
async def packs_download(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.start_expansion_pack_download(payload))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:packs_download", exc, "启动拓展包下载失败，请稍后重试。")


@route_handler("packs_pause")
async def packs_pause(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await asyncio.to_thread(ctx.service.pause_expansion_pack_download, payload))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:packs_pause", exc, "暂停拓展包下载失败，请稍后重试。")


@route_handler("packs_cancel")
async def packs_cancel(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await asyncio.to_thread(ctx.service.cancel_expansion_pack_download, payload))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:packs_cancel", exc, "取消拓展包下载失败，请稍后重试。")


@route_handler("packs_import")
async def packs_import(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    spool_path: Path | None = None
    try:
        if req.is_multipart:
            spool_dir = getattr(ctx.service.expansion_hub, "downloads_dir", None)
            upload = await req.multipart(("file", "pack"), MAX_IMPORT_ZIP_BYTES, spool_dir=spool_dir)
            spool_path = upload.spool_path
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("群聊模式下禁止导入拓展包。", 403, strict=True)
            if upload.too_large:
                return err("拓展包压缩文件超过 512 MiB 上限或表单过大", 413)
            if not upload.found or (spool_path is None and not upload.data):
                return err("未找到上传的拓展包 .zip 文件", 400)
            pack_id = str(upload.fields.get("pack_id") or req.q("pack_id") or "").strip()
            expected_sha = str(upload.fields.get("sha256") or req.q("sha256") or "").strip()
            filename = upload.filename or f"{pack_id}.zip"
            if spool_path is not None:
                res = await upload_io(
                    ctx.service.import_expansion_pack_file,
                    pack_id=pack_id,
                    zip_path=spool_path,
                    filename=filename,
                    expected_sha256=expected_sha,
                )
                return ok(res)
            raw_bytes = upload.data or b""
        else:
            payload = await req.json()
            pack_id = str(payload.get("pack_id") or req.q("pack_id") or "").strip()
            expected_sha = str(payload.get("sha256") or payload.get("expected_sha256") or "").strip()
            filename = str(payload.get("filename") or f"{pack_id}.zip")
            raw_bytes = _decode_b64_payload(payload)
        res = await asyncio.to_thread(
            ctx.service.import_expansion_pack_zip,
            pack_id=pack_id,
            zip_bytes=raw_bytes,
            filename=filename,
            expected_sha256=expected_sha,
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "群聊模式下禁止导入拓展包。"), 403, strict=True)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("离线导入拓展包失败，请检查文件和可用磁盘空间。", 400)
    finally:
        if spool_path is not None:
            await upload_io(spool_path.unlink, missing_ok=True)


@route_handler("packs_uninstall")
async def packs_uninstall(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        pack_id = req.param("pack_id").strip()
        return ok(await asyncio.to_thread(ctx.service.uninstall_expansion_pack, pack_id))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:packs_uninstall", exc, "卸载拓展包失败，请稍后重试。")


@route_handler("packs_uninstall_post")
async def packs_uninstall_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        pack_id = str(payload.get("pack_id") or "").strip()
        return ok(await asyncio.to_thread(ctx.service.uninstall_expansion_pack, pack_id))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:packs_uninstall_post", exc, "卸载拓展包失败，请稍后重试。")


@route_handler("packs_file_get")
async def packs_file_get(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        pack_id = req.param("pack_id").strip()
        relpath = req.param("relpath")
        fpath, ctype, etag = await asyncio.to_thread(ctx.service.expansion_hub.resolve_pack_file, pack_id, relpath)
        headers = {
            "ETag": etag,
            "Cache-Control": "public, max-age=3600",
            "Content-Type": ctype,
            "X-Content-Type-Options": "nosniff",
        }
        if req.if_none_match(etag):
            return empty(304, headers=headers)
        return file_result(fpath, headers=headers)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "无权访问该拓展包文件"), 403)
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except FileNotFoundError:
        return err("未找到请求的拓展包文件", 404)
    except Exception as exc:
        return internal_error("route:packs_file_get", exc, "读取拓展包文件失败，请稍后重试。")


# --------------------------------------------------------------- Quick Tunnel
@route_handler("tunnel_status")
async def tunnel_status(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return ok(
            {
                "enabled": False,
                "binary_available": False,
                "running": False,
                "local_url": "",
                "public_url": "",
                "last_error": "",
            }
        )
    return ok(ctx.tunnel_manager.status())


@route_handler("tunnel_start")
async def tunnel_start(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    local_url = ctx.server.ready_base_url
    if not local_url:
        return err("独立地图服务尚未启动", status=503, strict=True)
    return ok(await ctx.tunnel_manager.start(local_url))


@route_handler("tunnel_stop")
async def tunnel_stop(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return ok(await ctx.tunnel_manager.stop())


# --------------------------------------------------------------- Static frontend (standalone only)
_NO_CACHE_EXTS: tuple[str, ...] = (".html", ".js", ".mjs", ".css", ".json")


def static_etag(path: Path) -> str:
    st = path.stat()
    return f'"{st.st_size:x}-{int(st.st_mtime_ns):x}"'


def _stat_static_index_sync(index_path: Path) -> str | None:
    if not index_path.exists():
        return None
    return static_etag(index_path)


def _probe_static_file_sync(pages_dir: Path, rel: str) -> tuple[str, Path | None, str, int, int]:
    """Resolve and stat a static frontend file off the event loop in one syscall."""
    root_resolved = pages_dir.resolve()
    candidate = (root_resolved / rel).resolve()
    if root_resolved != candidate and root_resolved not in candidate.parents:
        return "forbidden", None, "", 0, 0
    if not candidate.exists() or not candidate.is_file():
        return "not_found", None, "", 0, 0
    st = candidate.stat()
    etag = f'"{st.st_size:x}-{int(st.st_mtime_ns):x}"'
    return "ok", candidate, etag, int(st.st_size), int(st.st_mtime_ns)


@route_handler("static_index")
async def static_index(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    index_path = ctx.pages_dir / "index.html"
    etag = await asyncio.to_thread(_stat_static_index_sync, index_path)
    if etag is None:
        return text_result(
            "MapCompanion backend is running. Place frontend files under pages/陪伴地图/index.html.",
            "text/plain",
        )
    headers = {"Cache-Control": "no-cache", "ETag": etag}
    if req.if_none_match(etag):
        return empty(304, headers=headers)
    return file_result(index_path, headers=headers)


@route_handler("static_file")
async def static_file(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    rel = req.param("path").lstrip("/")
    if not rel:
        return await static_index(ctx, req)
    if ".." in Path(rel).parts:
        return err("Forbidden path", 403)
    status_kind, candidate, etag, file_size, file_mtime_ns = await asyncio.to_thread(
        _probe_static_file_sync, ctx.pages_dir, rel
    )
    if status_kind == "forbidden":
        return err("Forbidden path", 403)
    if status_kind != "ok" or candidate is None:
        return err("Not found", 404)
    ext = candidate.suffix.lower()
    if ext == ".glb":
        ctype: str | None = "model/gltf-binary"
    elif ext == ".vox":
        ctype = "application/octet-stream"
    else:
        ctype, _ = mimetypes.guess_type(str(candidate))
    headers: dict[str, str] = {"ETag": etag}
    v_tag = str(req.q("v") or "").strip()
    rel_posix = rel.replace("\\", "/")
    is_hashed_chunk = bool(_CONTENT_HASHED_CHUNK_RE.match(rel_posix))
    has_build_hash_tag = bool(
        v_tag and _BUILD_HASH_VERSION_RE.match(v_tag) and ext in _VERSIONABLE_STATIC_EXTS
    )
    if is_hashed_chunk or has_build_hash_tag:
        headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        headers["Cache-Control"] = "no-cache" if ext in _NO_CACHE_EXTS else "public, max-age=86400"
    if ext in _COMPRESSIBLE_STATIC_EXTS:
        headers["Vary"] = "Accept-Encoding"
    if req.if_none_match(etag):
        return empty(304, headers=headers)
    if req.accepts_gzip() and ext in _COMPRESSIBLE_STATIC_EXTS:
        if 1024 <= file_size <= 2_500_000:
            gz_key = (str(candidate), file_size, file_mtime_ns)
            gz_bytes = _static_gzip_cache_get(gz_key)
            if gz_bytes is None:
                raw_bytes = await asyncio.to_thread(candidate.read_bytes)
                gz_bytes = await asyncio.to_thread(gzip.compress, raw_bytes, 6)
                _static_gzip_cache_put(gz_key, gz_bytes)
            headers["Content-Encoding"] = "gzip"
            return binary(gz_bytes, ctype or "application/octet-stream", headers=headers)
    if ctype:
        headers["Content-Type"] = ctype
    return file_result(candidate, headers=headers)
