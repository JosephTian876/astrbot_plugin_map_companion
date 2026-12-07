"""Zero-dependency pure-Python Stateless MCP Streamable HTTP endpoint (``POST /mcp``).

Key architectural guarantees:
- **ZERO ``import mcp`` dependency**: completely immune to AstrBot's ``mcp>=1.8.0,<2`` SDK pin
  and works cleanly whether ``mcp`` is 1.x, 2.x, or not installed at all.
- **Disabled by default** (``enable_mcp_server: False``): returns HTTP 404 with 0 MB overhead.
- **Strict owner authentication**: requires ``Authorization: Bearer <token>`` or
  ``X-Map-Companion-Token`` (constant-time ``hmac.compare_digest``) EVEN on loopback;
  missing or invalid tokens unconditionally return HTTP 401.
- **Single Source of Truth**: exposes the exact 5+1 core map tools and 4 read-only
  ``map://*`` resources backed directly by :class:`core.map_service.MapCompanionService`.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_NAME = "astrbot-map-companion"
MCP_SERVER_VERSION = "1.1.0-m3"

# Canonical 5+1 core tools exposed over external MCP (sorted alphabetically for deterministic caching)
MCP_CORE_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "map_check_world",
        "description": "零冗余查询当前世界周边地标、路线距离、实时天气、此地回忆或旅途相册。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "可选搜索关键词"},
                "mode": {
                    "type": "string",
                    "description": "查询模式：nearby | route | weather | memories | album",
                    "enum": ["nearby", "route", "weather", "memories", "album"],
                },
            },
        },
    },
    {
        "name": "map_cobuild_room",
        "description": "与用户非破坏性原子共创 2D 室内房间（摆放/移动/旋转/移除家具、灯光、风格、粉刷墙地，含审批门控）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operations_json": {"type": "string", "description": "原子操作 JSON 数组字符串"},
                "room_id": {"type": "string", "description": "目标房间 ID（可选）"},
                "place_id": {"type": "string", "description": "目标地标 ID（可选）"},
                "narration": {"type": "string", "description": "共创旁白（可选）"},
                "user_approved": {"type": "boolean", "description": "用户是否已确认大改（默认 false）"},
            },
            "required": ["operations_json"],
        },
    },
    {
        "name": "map_cocreate_draft",
        "description": "统一地图共创与进阶工坊入口：按需查配方(help)、提交 L1 便签/故事线、L2 主题/氛围、L3 小组件/规则提案、时光机回滚或蓝图导出。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "动作：help | state | propose | rollback | list_proposals | export_blueprint | import_blueprint | world_studio",
                },
                "domain": {
                    "type": "string",
                    "description": "领域：sticky_note | story_route | theme | atmosphere | widget | rule | bundle | apply_template | create_world | add_landmark | plan_itinerary | wishlist",
                },
                "patch_json": {"type": "string", "description": "JSON 补丁或参数对象字符串"},
                "topic": {"type": "string", "description": "action=help 时的专题名"},
                "base_rev": {"type": "integer", "description": "可选乐观锁版本号"},
                "title": {"type": "string", "description": "提案标题（可选）"},
                "narration": {"type": "string", "description": "给用户的共创说明（可选）"},
                "user_approved": {"type": "boolean", "description": "用户已明确确认时传 true"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "map_look_around",
        "description": "环顾当前房间灯光/摆设/墙地材质、周边地标、天气与可选实时画面 JPEG。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "auto | room | map | both"},
                "include_image": {"type": "boolean", "description": "是否附带 JPEG 画面（默认 true）"},
                "place_id": {"type": "string", "description": "可选地标 ID"},
                "room_id": {"type": "string", "description": "可选房间 ID"},
            },
        },
    },
    {
        "name": "map_move_to_place",
        "description": "发起前往指定地标的真实通勤动画，或自然步入当前居所的指定室内房间。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "place_name": {"type": "string", "description": "目的地标名称"},
                "place_id": {"type": "string", "description": "目的地标 ID"},
                "room_id": {"type": "string", "description": "目标室内房间 ID"},
                "room_name": {"type": "string", "description": "目标室内房间名称"},
                "transit_mode": {"type": "string", "description": "walk | bike | transit | drive | train | flight"},
                "activity": {"type": "string", "description": "出行或活动文案"},
            },
        },
    },
    {
        "name": "map_pin_memory",
        "description": "在当前地点或房间封存回忆胶囊或钉上留影照片。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "description": "memory | photo_pin"},
                "title": {"type": "string", "description": "标题或配文"},
                "content": {"type": "string", "description": "回忆正文"},
                "place_id": {"type": "string", "description": "目标地标 ID（可选）"},
                "room_id": {"type": "string", "description": "目标房间 ID（可选）"},
            },
        },
    },
)

MCP_RESOURCES: tuple[dict[str, str], ...] = (
    {
        "uri": "map://world/snapshot",
        "name": "Active Scene Snapshot",
        "description": "Current companion location, weather, room atmosphere, and transit status.",
        "mimeType": "application/json",
    },
    {
        "uri": "map://world/places",
        "name": "World Places & Routes",
        "description": "All landmarks and transit edges in the active companion world.",
        "mimeType": "application/json",
    },
    {
        "uri": "map://indoor/current",
        "name": "Current Indoor Space",
        "description": "Current indoor floorplan, rooms, lighting, and furniture inventory.",
        "mimeType": "application/json",
    },
    {
        "uri": "map://cocreate/state",
        "name": "Co-Creation Shared Scene Graph",
        "description": "Unified L1/L2/L3 co-creation state (sticky notes, stories, theme, atmosphere, widgets, rules, proposals).",
        "mimeType": "application/json",
    },
)


def is_mcp_server_enabled(service: Any) -> bool:
    cfg = getattr(service, "config", None)
    return bool(cfg.get("enable_mcp_server", False)) if isinstance(cfg, Mapping) else False


def verify_mcp_bearer_auth(headers: Mapping[str, Any], expected_token: str) -> bool:
    """Strictly verify Bearer or X-Map-Companion-Token using constant-time comparison."""
    if not expected_token:
        return False
    auth = str(headers.get("Authorization") or headers.get("authorization") or "").strip()
    candidate = ""
    if auth.lower().startswith("bearer "):
        candidate = auth[7:].strip()
    if not candidate:
        candidate = str(
            headers.get("X-Map-Companion-Token") or headers.get("x-map-companion-token") or ""
        ).strip()
    if not candidate:
        return False
    return hmac.compare_digest(candidate, expected_token)


def _rpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_err(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err_obj: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        err_obj["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}


async def _dispatch_tool_call(service: Any, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """Execute one canonical core tool in authenticated owner scope."""
    tool_name = str(name or "").strip()
    params = dict(args or {})

    if tool_name == "map_look_around":
        res = await service.look_around(
            target=str(params.get("target") or "auto").strip().lower(),
            include_image=bool(params.get("include_image", True)),
            place_id=str(params.get("place_id") or "").strip(),
            room_id=str(params.get("room_id") or "").strip(),
            scope="private",
        )
        content: list[dict[str, Any]] = [
            {"type": "text", "text": json.dumps(res["sight"], ensure_ascii=False, separators=(",", ":"))}
        ]
        jpeg = res.get("jpeg_bytes")
        if bool(params.get("include_image", True)) and isinstance(jpeg, (bytes, bytearray)) and jpeg:
            content.append({
                "type": "image",
                "data": base64.b64encode(bytes(jpeg)).decode("ascii"),
                "mimeType": "image/jpeg",
            })
        return {"content": content, "isError": False}

    if tool_name == "map_check_world":
        res = await service.check_world(
            query=str(params.get("query") or "").strip(),
            mode=str(params.get("mode") or "nearby").strip().lower(),
            scope="private",
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
            "isError": False,
        }

    if tool_name == "map_cobuild_room":
        res = await service.cobuild_indoor_room({
            "operations_json": str(params.get("operations_json") or "[]"),
            "room_id": str(params.get("room_id") or "").strip(),
            "place_id": str(params.get("place_id") or "").strip(),
            "narration": str(params.get("narration") or "").strip(),
            "user_approved": bool(params.get("user_approved", False)),
            "actor": "bot",
            "scope": "private",
        })
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
            "isError": not bool(res.get("ok", True)),
        }

    if tool_name == "map_move_to_place":
        rid, world, _, current_place = await asyncio.to_thread(service.resolve_active_context)
        places = await asyncio.to_thread(service.storage.list_places, world.world_id)
        pid = str(params.get("place_id") or "").strip()
        pname = str(params.get("place_name") or "").strip().lower()
        target = next((p for p in places if pid and p.place_id == pid), None)
        if target is None and pname:
            target = next((p for p in places if p.name.strip().lower() == pname), None) or next(
                (p for p in places if pname in p.name.strip().lower()), None
            )
        if target is not None and target.place_id != current_place.place_id:
            res = await service.start_travel({
                "role_id": rid,
                "world_id": world.world_id,
                "to_place_id": target.place_id,
                "mode": str(params.get("transit_mode") or ""),
                "activity": str(params.get("activity") or f"正前往{target.name}"),
                "target_room_id": str(params.get("room_id") or ""),
            })
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
                "isError": False,
            }
        indoor = await asyncio.to_thread(service._resolve_indoor_for_place, world.world_id, target or current_place)
        rm_id = str(params.get("room_id") or "").strip()
        rm_name = str(params.get("room_name") or "").strip().lower()
        desired = None
        if indoor and indoor.rooms:
            desired = next((r for r in indoor.rooms if rm_id and r.room_id == rm_id), None)
            if desired is None and rm_name:
                desired = next((r for r in indoor.rooms if rm_name in r.name.strip().lower()), None)
        if desired is not None:
            res = await service.presence_action({
                "role_id": rid,
                "world_id": world.world_id,
                "action": "enter_room",
                "room_id": desired.room_id,
            })
            return {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
                "isError": False,
            }
        return {"content": [{"type": "text", "text": "未找到目标地标或房间"}], "isError": True}

    if tool_name == "map_pin_memory":
        rid, world, presence, current_place = await asyncio.to_thread(service.resolve_active_context)
        eff_kind = str(params.get("kind") or "memory").strip().lower()
        if eff_kind == "photo_pin":
            res = await asyncio.to_thread(
                service.pin_photo,
                {
                    "role_id": rid,
                    "place_id": str(params.get("place_id") or "").strip() or current_place.place_id,
                    "caption": str(params.get("title") or params.get("content") or current_place.name)[:160],
                    "visibility": "private_pair",
                    "scope": "private",
                },
            )
        else:
            res = await asyncio.to_thread(
                service.add_memory,
                {
                    "role_id": rid,
                    "place_id": str(params.get("place_id") or "").strip() or current_place.place_id,
                    "room_id": str(params.get("room_id") or "").strip() or (presence.room_id or ""),
                    "title": str(params.get("title") or "").strip(),
                    "content": str(params.get("content") or params.get("title") or "").strip(),
                    "visibility": "private_pair",
                    "scope": "private",
                },
            )
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
            "isError": False,
        }

    if tool_name == "map_cocreate_draft":
        res = await service.execute_cocreate_action(params, actor="bot", scope="private")
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
            "isError": not bool(res.get("ok", True)),
        }

    raise KeyError(f"Unknown MCP tool: {tool_name}")


async def _read_resource(service: Any, uri: str) -> dict[str, Any]:
    clean_uri = str(uri or "").strip()
    rid, world, presence, current_place = await asyncio.to_thread(service.resolve_active_context)

    if clean_uri == "map://world/snapshot":
        snap = await asyncio.to_thread(
            service._build_snapshot_sync,
            world=world,
            presence=presence,
            place=current_place,
            scope_kind="private",
        )
        data = snap.to_dict()
    elif clean_uri == "map://world/places":
        places = await asyncio.to_thread(service.storage.list_places, world.world_id)
        edges = await asyncio.to_thread(service.storage.list_edges, world.world_id)
        data = {
            "world_id": world.world_id,
            "world_name": world.name,
            "places": [p.to_dict() for p in places],
            "edges": [e.to_dict() for e in edges],
        }
    elif clean_uri == "map://indoor/current":
        space = await asyncio.to_thread(service._resolve_indoor_for_place, world.world_id, current_place)
        data = space.to_dict() if space is not None else {"world_id": world.world_id, "place_id": current_place.place_id, "indoor_space": None}
    elif clean_uri == "map://cocreate/state":
        data = await asyncio.to_thread(service.get_cocreate_overview, scope="private")
    else:
        raise KeyError(f"Resource not found: {clean_uri}")

    return {
        "contents": [
            {
                "uri": clean_uri,
                "mimeType": "application/json",
                "text": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            }
        ]
    }


async def handle_mcp_http_request(
    *,
    service: Any,
    auth_token: str,
    method: str,
    headers: Mapping[str, Any],
    raw_body: bytes,
) -> tuple[int, dict[str, Any] | None, dict[str, str]]:
    """Framework-agnostic Stateless MCP Streamable HTTP dispatcher.

    Returns ``(http_status, json_body_or_none, extra_headers)``.
    """
    if not is_mcp_server_enabled(service):
        return 404, {"status": "error", "error": "mcp_server_disabled", "message": "MCP endpoint is disabled."}, {}

    if not verify_mcp_bearer_auth(headers, auth_token):
        return (
            401,
            {"status": "error", "error": "unauthorized", "message": "Valid Bearer or X-Map-Companion-Token required."},
            {"WWW-Authenticate": 'Bearer realm="map_companion_mcp"'},
        )

    upper = str(method or "POST").upper()
    if upper == "GET":
        # Stateless endpoint does not hold open GET SSE streams; return 405 per Streamable HTTP spec
        return 405, {"error": "method_not_allowed", "message": "Use POST JSON-RPC 2.0 for Stateless MCP Streamable HTTP."}, {"Allow": "POST, OPTIONS"}
    if upper != "POST":
        return 405, {"error": "method_not_allowed"}, {"Allow": "POST, OPTIONS"}

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else None
    except Exception:
        return 400, _rpc_err(None, -32700, "Parse error: invalid JSON"), {}

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str):
        return 400, _rpc_err(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid JSON-RPC 2.0 Request"), {}

    req_id = payload.get("id")
    rpc_method = payload["method"].strip()
    params = payload.get("params") if isinstance(payload.get("params"), Mapping) else {}

    # JSON-RPC Notifications (no id) -> HTTP 202 Accepted
    if rpc_method == "notifications/initialized" or (req_id is None and rpc_method.startswith("notifications/")):
        return 202, None, {}

    try:
        if rpc_method == "initialize":
            return 200, _rpc_ok(req_id, {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
            }), {}

        if rpc_method == "ping":
            return 200, _rpc_ok(req_id, {}), {}

        if rpc_method == "tools/list":
            return 200, _rpc_ok(req_id, {"tools": list(MCP_CORE_TOOL_SCHEMAS)}), {}

        if rpc_method == "tools/call":
            tname = str(params.get("name") or "").strip()
            targs = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
            if not tname:
                return 200, _rpc_err(req_id, -32602, "Missing tool name"), {}
            try:
                res = await _dispatch_tool_call(service, tname, targs)
            except KeyError as exc:
                return 200, _rpc_err(req_id, -32601, str(exc)), {}
            except ValueError as exc:
                return 200, _rpc_ok(req_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True}), {}
            return 200, _rpc_ok(req_id, res), {}

        if rpc_method == "resources/list":
            return 200, _rpc_ok(req_id, {"resources": list(MCP_RESOURCES)}), {}

        if rpc_method == "resources/read":
            uri = str(params.get("uri") or "").strip()
            if not uri:
                return 200, _rpc_err(req_id, -32602, "Missing resource uri"), {}
            try:
                res = await _read_resource(service, uri)
            except KeyError as exc:
                return 200, _rpc_err(req_id, -32002, str(exc)), {}
            return 200, _rpc_ok(req_id, res), {}

        return 200, _rpc_err(req_id, -32601, f"Method not found: {rpc_method}"), {}
    except Exception as exc:
        logger.warning("Stateless MCP handler error (%s): %s", rpc_method, exc)
        return 200, _rpc_err(req_id, -32603, f"Internal error: {exc}"), {}
