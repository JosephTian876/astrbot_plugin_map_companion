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
from collections.abc import Mapping
from typing import Any

from . import diagnostics

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_SERVER_NAME = "astrbot-map-companion"
MCP_SERVER_VERSION = "1.1.0-m3"

# Canonical 3 high-cohesion domain tools exposed over external MCP (sorted alphabetically for deterministic caching)
MCP_CORE_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "map_observe",
        "description": "只读观察陪伴地图与室内空间：环顾实景与可选 JPEG 画面(look)、查周边地标/路线/天气(check)、查行程(itinerary)与回忆相册(memories|album)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "look | check | itinerary | memories | album",
                    "enum": ["look", "check", "itinerary", "memories", "album"],
                },
                "query": {"type": "string", "description": "可选关键词或 check 模式(nearby|route|weather|memories|album)"},
                "target": {"type": "string", "description": "look 目标：auto | room | map | both"},
                "include_image": {"type": "boolean", "description": "look 模式是否附带 JPEG 画面（默认 true）"},
                "place_id": {"type": "string", "description": "可选地标 ID"},
                "room_id": {"type": "string", "description": "可选房间 ID"},
            },
        },
    },
    {
        "name": "map_room_studio",
        "description": "伙伴通勤/进房、多站行程、原子房间共创、户型改造与 L1-L3 共创提案/回滚的统一工作室工具。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "move | plan_itinerary | cobuild | edit_indoor | design_floorplan | cocreate_draft",
                    "enum": ["move", "plan_itinerary", "cobuild", "edit_indoor", "design_floorplan", "cocreate_draft"],
                },
                "params_json": {"type": "string", "description": "对应动作的 JSON 参数对象字符串"},
                "place_id": {"type": "string", "description": "目标地标 ID（可选）"},
                "room_id": {"type": "string", "description": "目标房间 ID（可选）"},
                "narration": {"type": "string", "description": "共创旁白（可选）"},
                "user_approved": {"type": "boolean", "description": "用户是否已确认大改（默认 false）"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "map_world_edit",
        "description": "世界构建、模板切换、地标路网编辑、共同愿望清单与回忆/照片钉封存工具。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "description": "create_world | apply_template | add_landmark | manage_place_or_route | manage_wishlist | pin_memory",
                    "enum": [
                        "create_world",
                        "apply_template",
                        "add_landmark",
                        "manage_place_or_route",
                        "manage_wishlist",
                        "pin_memory",
                    ],
                },
                "params_json": {"type": "string", "description": "对应动作的 JSON 参数对象字符串"},
                "place_id": {"type": "string", "description": "目标地标 ID（可选）"},
                "room_id": {"type": "string", "description": "目标房间 ID（可选）"},
            },
            "required": ["action"],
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
    """Execute one canonical 3-domain tool (or backward-compatible legacy alias) in owner scope."""
    tool_name = str(name or "").strip()
    params = dict(args or {})
    act = str(params.get("action") or "").strip().lower()
    action_tool = tool_name
    if tool_name == "map_observe":
        action_tool = "map_look_around" if act in ("", "look", "look_around") else "map_check_world"
    elif tool_name == "map_room_studio":
        action_tool = {"move": "map_move_to_place", "cobuild": "map_cobuild_room",
                       "edit_indoor": "map_edit_indoor_layout"}.get(act, "map_" + act)
    elif tool_name == "map_world_edit":
        action_tool = "map_apply_world_template" if act == "apply_template" else "map_" + (act or "pin_memory")
    if service.is_llm_tool_disabled(tool_name) or service.is_llm_tool_disabled(action_tool):
        return {"isError": True, "content": [{"type": "text", "text": "此地图操作已关闭。"}]}

    def _parse_params_json(raw: Any) -> dict[str, Any]:
        if isinstance(raw, Mapping):
            return dict(raw)
        text = str(raw or "").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list):
                return {"operations": parsed}
        except Exception:
            pass
        return {}

    if tool_name == "map_observe":
        act = str(params.get("action") or "look").strip().lower()
        if act in ("look", "look_around"):
            return await _dispatch_tool_call(service, "map_look_around", params)
        if act == "itinerary":
            summary = await service.build_text_summary(scope="private")
            out = {
                "world_name": summary.get("world_name", ""),
                "place_name": summary.get("place_name", ""),
                "activity": summary.get("activity", ""),
                "transit": summary.get("transit"),
                "itinerary": summary.get("itinerary") or [],
            }
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act in ("memories", "album", "nearby", "route", "weather"):
            return await _dispatch_tool_call(service, "map_check_world", {"query": params.get("query", ""), "mode": act})
        q_raw = str(params.get("query") or "").strip()
        q_low = q_raw.lower()
        mode = q_low if q_low in ("nearby", "route", "weather", "memories", "album") else "nearby"
        eff_q = "" if q_low == mode else q_raw
        return await _dispatch_tool_call(service, "map_check_world", {"query": eff_q, "mode": mode})

    if tool_name == "map_room_studio":
        act = str(params.get("action") or "move").strip().lower()
        sub = _parse_params_json(params.get("params_json"))
        if act == "plan_itinerary" and "params_json" in params:
            raw = params.get("params_json")
            try:
                parsed = raw if isinstance(raw, Mapping) else json.loads(raw)
            except (ValueError, TypeError):
                parsed = None
            if not isinstance(parsed, Mapping):
                return {"isError": True, "content": [{"type": "text", "text": "行程参数必须是对象。"}]}
        merged = {**sub}
        for k in ("place_id", "place_name", "room_id", "room_name", "narration", "user_approved"):
            if params.get(k) not in (None, ""):
                merged.setdefault(k, params[k])
        if act == "move":
            return await _dispatch_tool_call(service, "map_move_to_place", merged)
        if act == "cobuild":
            ops = merged.get("operations_json")
            if ops is None and "operations" in merged:
                ops = json.dumps(merged["operations"], ensure_ascii=False)
            merged["operations_json"] = str(ops or "[]")
            return await _dispatch_tool_call(service, "map_cobuild_room", merged)
        if act == "cocreate_draft":
            draft_params = dict(merged)
            if "sub_action" in draft_params and "action" not in draft_params:
                draft_params["action"] = draft_params.pop("sub_action")
            draft_params.setdefault("action", "help")
            return await _dispatch_tool_call(service, "map_cocreate_draft", draft_params)
        if act == "plan_itinerary":
            if "clear_only" in merged and type(merged["clear_only"]) is not bool:
                return {"isError": True, "content": [{"type": "text", "text": "请明确确认是否清空计划。"}]}
            if merged.get("clear_only") is True or "leg_id" in merged:
                clear = merged.get("clear_only") is True
                if (clear and "leg_id" in merged) or merged.get("legs_json", merged.get("legs")) not in (None, "", "[]", []):
                    return {"isError": True, "content": [{"type": "text", "text": "请单独指定取消范围。"}]}
                try:
                    res = await asyncio.to_thread(service.cancel_itinerary, {
                        **merged, "action": "all" if clear else "single",
                    })
                except ValueError as exc:
                    return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
            else:
                legs = merged.get("legs_json", merged.get("legs", "[]"))
                target = {k: merged[k] for k in ("role_id", "world_id", "request_id", "plan_revision") if k in merged}
                if legs in (None, "", "[]", []):
                    res = await service.plan_itinerary({**target, "action": "suggest"})
                else:
                    res = await service.plan_itinerary({**target, "legs": legs, "source": "mcp"})
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "edit_indoor":
            res = await service.update_indoor_space(merged, _tool=True)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "design_floorplan":
            res = await service.design_indoor_floorplan(
                space_name=str(merged.get("space_name") or merged.get("name") or ""),
                mode=str(merged.get("mode") or "append"),
                world_id=merged.get("world_id"),
                space_id=merged.get("space_id"),
                base_rev=merged.get("base_rev"),
                rooms_spec=merged.get("rooms_json", merged.get("rooms", "[]")),
                description=str(merged.get("description") or ""),
                place_id=str(merged.get("place_id") or "").strip() or None,
                place_name=str(merged.get("place_name") or "").strip() or None,
                designed_by="character",
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        return {"content": [{"type": "text", "text": f"Unsupported map_room_studio action: {act}"}], "isError": True}

    if tool_name == "map_world_edit":
        act = str(params.get("action") or "pin_memory").strip().lower()
        sub = _parse_params_json(params.get("params_json"))
        merged = {**sub}
        for k in ("place_id", "room_id"):
            if params.get(k) not in (None, ""):
                merged.setdefault(k, params[k])
        if act == "pin_memory":
            return await _dispatch_tool_call(service, "map_pin_memory", merged)
        if act == "apply_template":
            res = await service.apply_world_template({"template_id": str(merged.get("template_id") or ""), "mode": "new_profile", "move_character": True})
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "create_world":
            res = await service.build_world_from_prompt(merged)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "add_landmark":
            res = await service.add_landmark(
                name=str(merged.get("name") or ""),
                city=str(merged.get("city") or ""),
                lat=float(merged.get("lat") or 0.0),
                lng=float(merged.get("lng") or 0.0),
                category=str(merged.get("category") or "landmark"),
                description=str(merged.get("description") or ""),
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "manage_place_or_route":
            sub_act = str(merged.get("sub_action") or merged.get("op") or merged.get("action") or "update_place").strip().lower()
            if sub_act == "delete_place":
                res = await asyncio.to_thread(service.delete_place, merged)
            elif sub_act == "upsert_edge":
                res = await asyncio.to_thread(service.upsert_edge, merged)
            else:
                res = await asyncio.to_thread(service.upsert_place, merged)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": False}
        if act == "manage_wishlist":
            sub_act = str(merged.get("sub_action") or merged.get("op") or merged.get("action") or "list").strip().lower()
            res = await asyncio.to_thread(
                service.manage_wishlist,
                {
                    "action": sub_act,
                    "name": str(merged.get("place_name") or merged.get("name") or ""),
                    "place_id": str(merged.get("place_id") or ""),
                    "city": str(merged.get("city") or ""),
                    "note": str(merged.get("note") or ""),
                    "added_by": "role",
                    "scope": "private",
                },
            )
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}], "isError": not bool(res.get("ok", True))}
        return {"content": [{"type": "text", "text": f"Unsupported map_world_edit action: {act}"}], "isError": True}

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
            "user_approved": False,
            "actor": "bot",
            "scope": "private",
        })
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, separators=(",", ":"))}],
            "isError": not bool(res.get("ok", True)),
        }

    if tool_name == "map_move_to_place":
        rid, world, _, current_place = await asyncio.to_thread(service.resolve_active_context, auto_advance_commute=False)
        try:
            target = await asyncio.to_thread(
                service._resolve_place_by_id_or_name, world.world_id,
                place_id=params.get("place_id"), place_name=params.get("place_name"), fallback=current_place,
            )
        except ValueError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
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
            if not rm_id and rm_name:
                matches = [r for r in indoor.rooms if rm_name in r.name.strip().lower()]
                desired = matches[0] if len(matches) == 1 else None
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
        diagnostics.logger.warning("Stateless MCP handler error (%s): %s", rpc_method, type(exc).__name__)
        return 200, _rpc_err(req_id, -32603, f"Internal error: {exc}"), {}
