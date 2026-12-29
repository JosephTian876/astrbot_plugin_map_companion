"""Shared indoor / offline-pack route handlers.

Each handler merges the legacy aiohttp ``MapWebServer._handle_*`` (standalone) and the
AstrBot Dashboard ``MapCompanionPlugin._api_*`` implementations. Where the two transports
differed in LOGIC (multipart payload sources, traversal guards, binary error bodies, 204 /
416 bodies, PMTiles streaming, conflict envelopes) the difference is preserved with explicit
``req.is_dashboard`` branches. ZERO aiohttp / quart / starlette imports.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from .http_core import (
    DASHBOARD_TILE_BASE,
    TRUTHY,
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
    route_handler,
    safe_handler_error,
    sanitize_user_error,
    standalone_tile_base,
)

try:
    from ..core.offline_packs import EMPTY_GLYPH_PBF, parse_byte_range, read_file_byte_range
except ImportError:  # pragma: no cover - flat import layout
    from core.offline_packs import (  # type: ignore[no-redef]
        EMPTY_GLYPH_PBF,
        parse_byte_range,
        read_file_byte_range,
    )

_ACAO = {"Access-Control-Allow-Origin": "*"}
_PMTILES_CTYPE = "application/vnd.pmtiles"
_DASHBOARD_PMTILES_FULL_CAP = 16 * 1024 * 1024
_DASHBOARD_VISION_CAP = 4 * 1024 * 1024


# --------------------------------------------------------------------------- Indoor basics
@route_handler("indoor_ensure")
async def h_indoor_ensure(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.service.ensure_place_indoor_space,
                place_id=payload.get("place_id"),
                world_id=payload.get("world_id"),
                role_id=payload.get("role_id"),
                place_name=payload.get("place_name"),
                use_llm=bool(payload.get("use_llm", False)),
                scope=effective_request_scope(req, payload=payload),
            )
        )
    except Exception as exc:
        return safe_handler_error("route:indoor_ensure", exc, "准备室内空间失败，请稍后重试。")


route_handler("indoor_update")(body_call("update_indoor_space"))
route_handler("indoor_ai_remodel")(body_call("ai_remodel_indoor_space"))


# --------------------------------------------------------------------------- Vision / reconstruct (multipart)
@route_handler("vision_snapshot")
async def h_vision_snapshot(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        upload_fields: dict[str, str] | None = None
        if req.is_multipart:
            if req.is_dashboard:
                # Dashboard: bytes read with a 4 MiB+1 cap (no rejection); metadata from QUERY only.
                upload = await req.multipart(("file", "image", "snapshot"), _DASHBOARD_VISION_CAP)
                upload_fields = upload.fields
                raw = (
                    upload.data
                    if upload.data is not None
                    else (b"\x00" * (_DASHBOARD_VISION_CAP + 1) if upload.too_large else b"")
                )
                payload: dict[str, Any] = {
                    "target": req.q("target") or "room",
                    "kind": req.q("kind") or "",
                    "room_id": req.q("room_id") or "",
                    "place_id": req.q("place_id") or "",
                    "raw_bytes": raw if upload.found else b"",
                }
            else:
                upload = await req.multipart(("file", "image", "snapshot"), None)
                upload_fields = upload.fields
                meta = {str(k): str(v).strip() for k, v in upload.fields.items() if k}
                payload = {**meta, "raw_bytes": upload.data if upload.found else None}
        else:
            payload = await req.json()
        if effective_request_scope(req, payload=payload, fields=upload_fields) != "private":
            return err("实时画面仅限私人窗口。", 403, strict=True)
        for key in ("role_id", "world_id", "layout_rev"):
            if req.q(key) is not None:
                payload.setdefault(key, req.q(key))
        return ok(await asyncio.to_thread(ctx.service.put_vision_snapshot, payload))
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:vision_snapshot", exc, "缓存实时画面快照失败，请稍后重试。")


# --------------------------------------------------------------------------- Co-build (indoor)
def _cobuild_result(req: NeutralRequest, res: dict[str, Any], conflict_msg: str, fail_msg: str) -> HttpResult:
    if req.is_dashboard:
        # Dashboard: every non-ok (incl. conflicts) -> error envelope carrying ``data``.
        if not res.get("ok"):
            return json_result({"status": "error", "message": str(res.get("message") or fail_msg), "data": res})
        return ok(res)
    if res.get("conflict"):
        return json_result({"status": "error", "message": res.get("message", conflict_msg), "data": res}, 409)
    if not res.get("ok"):
        return err(str(res.get("message") or fail_msg), 400)
    return ok(res)


@route_handler("indoor_cobuild")
async def h_indoor_cobuild(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        res = await ctx.service.cobuild_indoor_room(payload)
        return _cobuild_result(req, res, "版本冲突", "共创编辑失败")
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:indoor_cobuild", exc, "原子共创房间失败，请稍后重试。")


# --------------------------------------------------------------------------- Proposals / history / blueprints
@route_handler("indoor_proposals_list")
async def h_indoor_proposals_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(
            await asyncio.to_thread(
                ctx.service.list_room_proposals,
                scope=effective_request_scope(req),
                space_id=req.q("space_id") or None,
                status=req.q("status") or "pending",
                role_id=req.q("role_id") or None,
                world_id=req.q("world_id") or None,
                proposal_id=req.q("proposal_id") or "",
            )
        )
    except Exception as exc:
        return safe_handler_error("route:indoor_proposals_list", exc, "读取装修提案失败，请稍后重试。")


async def _decide(ctx: RouterContext, proposal_id: str, payload: dict[str, Any]) -> HttpResult:
    decision = str(payload.get("decision") or payload.get("action") or "").strip()
    if payload.get("proposal_id") and proposal_id != payload["proposal_id"]:
        return err("提案编号不一致。", 400)
    if payload.get("scope_kind") not in (None, "private"):
        return err("仅私人窗口可以操作装修提案。", 403)
    return ok(await ctx.service.decide_room_proposal(
        proposal_id, decision, role_id=payload.get("role_id"), world_id=payload.get("world_id"),
        place_id=payload.get("place_id"), space_id=payload.get("space_id"),
        base_rev=payload.get("base_rev"), scope=payload.get("scope") or "private",
    ))


@route_handler("indoor_proposal_decide")
async def h_indoor_proposal_decide(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        proposal_id = req.param("proposal_id")
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可以操作装修提案。", 403)
        return await _decide(ctx, proposal_id, payload)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:indoor_proposal_decide", exc, "处理装修提案失败，请稍后重试。")


@route_handler("indoor_proposal_decide_post")
async def h_indoor_proposal_decide_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        proposal_id = str(payload.get("proposal_id") or "").strip()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可以操作装修提案。", 403)
        return await _decide(ctx, proposal_id, payload)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:indoor_proposal_decide_post", exc, "处理装修提案失败，请稍后重试。")


def _limit(req: NeutralRequest, default: int) -> int:
    try:
        return int(req.q("limit") or default)
    except (TypeError, ValueError):
        return default


@route_handler("indoor_history_list")
async def h_indoor_history_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可以查看装修历史。", 403)
    limit = _limit(req, 20)
    try:
        return ok(
            await asyncio.to_thread(
                ctx.service.list_room_history,
                world_id=req.q("world_id") or None,
                space_id=req.q("space_id") or None,
                role_id=req.q("role_id") or None,
                limit=limit,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:indoor_history_list", exc, "读取装修历史失败，请稍后重试。")


@route_handler("indoor_history_restore")
async def h_indoor_history_restore(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        rev = int(req.param("rev"))
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可以恢复装修历史。", 403)
        if "rev" in payload and payload["rev"] != rev:
            return err("目标布局版本不一致。", 400)
        return ok(
            await ctx.service.restore_room_history(
                rev,
                world_id=payload.get("world_id") or req.q("world_id") or None,
                revision_id=payload.get("revision_id", payload.get("rev_id")), base_rev=payload.get("base_rev"),
                space_id=payload.get("space_id") or req.q("space_id") or None,
                role_id=payload.get("role_id") or req.q("role_id") or None,
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:indoor_history_restore", exc, "恢复装修历史失败，请稍后重试。")


@route_handler("indoor_history_restore_post")
async def h_indoor_history_restore_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可以恢复装修历史。", 403)
        rev = int(payload.get("rev", payload.get("layout_rev", 0)))
        return ok(
            await ctx.service.restore_room_history(
                rev,
                world_id=payload.get("world_id") or req.q("world_id") or None,
                revision_id=payload.get("revision_id", payload.get("rev_id")), base_rev=payload.get("base_rev"),
                space_id=payload.get("space_id") or None,
                role_id=payload.get("role_id") or None,
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:indoor_history_restore_post", exc, "恢复装修历史失败，请稍后重试。")


@route_handler("indoor_blueprint_export")
async def h_indoor_blueprint_export(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可以导出户型。", 403)
    try:
        return ok(
            await asyncio.to_thread(
                ctx.service.export_room_blueprint,
                world_id=req.q("world_id") or None,
                base_rev=int(req.q("base_rev")) if req.q("base_rev") is not None else None,
                room_ids=req.q_ids("room_ids") or req.q_ids("room_id"),
                entire_space=req.q_flag("entire_space"), include_names=req.q_flag("include_names"),
                space_id=req.q("space_id") or None,
                role_id=req.q("role_id") or None,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:indoor_blueprint_export", exc, "导出户型蓝图失败，请稍后重试。")


route_handler("indoor_blueprint_import")(body_call("import_room_blueprint", status=500, value_error_status=400))

route_handler("indoor_interaction")(
    body_call("handle_indoor_interaction", prefix="处理室内互动失败：", status=500, value_error_status=400)
)
route_handler("companion_room_hint")(
    body_call("apply_room_hint", prefix="同步伙伴房间提示失败：", status=500, value_error_status=400)
)


# --------------------------------------------------------------------------- Offline packs
@route_handler("offline_packs_list")
async def h_offline_packs_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(
            await asyncio.to_thread(
                ctx.service.get_offline_packs_status,
                role_id=req.q("role_id") or None,
                world_id=req.q("world_id") or None,
            )
        )
    except Exception as exc:
        return internal_error("route:offline_packs_list", exc, "读取离线地图包状态失败，请稍后重试。")


@route_handler("offline_cities_search")
async def h_offline_cities_search(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    query = str(req.q("q") or "").strip()
    if req.is_dashboard:
        role_id = str(req.q("role_id") or "").strip() or None
        world_id = str(req.q("world_id") or "").strip() or None
    else:
        role_id = req.q("role_id") or None
        world_id = req.q("world_id") or None
    svc = ctx.service
    world_cities = await asyncio.to_thread(svc._collect_active_world_cities, role_id=role_id, world_id=world_id)
    cities = await svc.offline_packs.search_cities_async(query, geo_gateway=svc.geo_gateway, world_cities=world_cities)
    return ok({"cities": cities})


@route_handler("offline_packs_download")
async def h_offline_packs_download(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        allow_routes = payload.get("include_cached_routes") is True
        scope = effective_request_scope(req, payload=payload)
        if allow_routes and (scope != "private" or not payload.get("role_id") or not payload.get("world_id")):
            raise ValueError("附带路线前请在私有地图中选定角色和世界。")
        return ok(ctx.service.offline_packs.start_download(payload))
    except PermissionError as exc:
        return err(str(exc), 403)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:offline_packs_download", exc, "启动离线包下载失败，请稍后重试。")


@route_handler("offline_packs_copy_without_routes")
async def h_offline_packs_copy_without_routes(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await asyncio.to_thread(
            ctx.service.offline_packs.copy_without_routes,
            str(payload.get("pack_id") or "").strip(),
            str(payload.get("content_version") or "").strip(),
        ))
    except FileNotFoundError:
        return err("原地图包或目录已变更，请刷新后重试。", 409, strict=True)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("无法生成无路线副本，请检查原地图及存储空间。原件已保留。", 500)


@route_handler("offline_packs_cancel")
async def h_offline_packs_cancel(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        job_id = str(payload.get("job_id") or payload.get("pack_id") or "").strip()
        return ok(await ctx.service.offline_packs.cancel_download(job_id))
    except FileNotFoundError:
        return err("未找到该离线下载任务。", 404)
    except Exception as exc:
        return safe_handler_error("route:offline_packs_cancel", exc, "取消离线地图下载失败，请稍后重试。")


@route_handler("offline_packs_mount")
async def h_offline_packs_mount(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_standalone:
            from .loopback import is_strict_loopback_request

            if not is_strict_loopback_request(req.remote, req.host, req.headers):
                return err("安全限制：仅允许从本机回环地址挂载服务器本地离线地图文件。", 403)
        payload = await req.json()
        file_path = str(payload.get("path") or payload.get("file_path") or "").strip()
        return ok(await asyncio.to_thread(ctx.service.offline_packs.mount_local_pack, file_path, name=payload.get("name")))
    except FileNotFoundError:
        return err("未找到指定的本地离线地图文件。", 404)
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception as exc:
        return internal_error("route:offline_packs_mount", exc, "挂载本地离线地图失败，请稍后重试。")


@route_handler("offline_packs_delete", "offline_packs_delete_post")
async def h_offline_packs_delete(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_dashboard:
            # Dashboard: path route uses the raw path param, POST route the raw body field (no strip).
            if "pack_id" in req.path_params:
                pack_id = req.param("pack_id")
            else:
                pack_id = str((await req.json()).get("pack_id") or "")
        else:
            pack_id = req.param("pack_id").strip()
            if not pack_id:
                payload = await req.json()
                pack_id = str(payload.get("pack_id") or "").strip()
        return ok(await asyncio.to_thread(ctx.service.offline_packs.delete_or_unmount_pack, pack_id))
    except FileNotFoundError:
        return err("未找到指定的离线地图包。", 404)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "无权删除该离线地图包。"), 403)
    except Exception as exc:
        return safe_handler_error("route:offline_packs_delete", exc, "删除离线地图包失败，请稍后重试。")


@route_handler("offline_settings")
async def h_offline_settings(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_standalone:
            from .loopback import is_strict_loopback_request

            if not is_strict_loopback_request(req.remote, req.host, req.headers):
                return err("安全限制：仅允许从本机回环地址修改离线地图目录设置。", 403)
        payload = await req.json()
        return ok(await asyncio.to_thread(ctx.service.offline_packs.update_settings, payload))
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception as exc:
        return internal_error("route:offline_packs_settings", exc, "保存离线地图设置失败，请稍后重试。")


@route_handler("offline_natural_earth")
async def h_offline_natural_earth(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return json_result(
        await asyncio.to_thread(ctx.service.offline_packs.get_natural_earth),
        headers={"Cache-Control": "public, max-age=604800"},
    )


@route_handler("offline_style")
async def h_offline_style(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    theme = req.param("theme") or "muji_paper"
    if req.is_dashboard:
        bridge = str(req.q("bridge") or "").strip() in TRUTHY
        tile_base = "mcbridge://" if bridge else DASHBOARD_TILE_BASE
    else:
        bridge = (req.q("bridge") or "") in TRUTHY
        tile_base = "mcbridge://" if bridge else standalone_tile_base(req)
    return json_result(await asyncio.to_thread(
        ctx.service.offline_packs.build_offline_maplibre_style, theme_id=theme, tile_base_url=tile_base,
    ))


def _tile_xyz(req: NeutralRequest) -> tuple[int, int, int]:
    return int(req.param("z")), int(req.param("x")), int(req.param("y"))


@route_handler("offline_tile")
async def h_offline_tile(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    pack_id = req.param("pack_id")
    try:
        z, x, y = _tile_xyz(req)
    except ValueError:
        return err("Invalid tile coordinates", 400)
    try:
        payload, content_type, is_gzip = await asyncio.to_thread(ctx.service.offline_packs.get_tile, pack_id, z, x, y, req.q("v") or "")
        versioned = req.q("v")
        policy = "private, max-age=604800" if versioned else "private, no-cache"
        headers = {"Cache-Control": policy, "X-Content-Type-Options": "nosniff"}
        if is_gzip:
            headers["Content-Encoding"] = "gzip"
        return binary(payload, content_type, headers=headers)
    except FileNotFoundError:
        if req.is_dashboard:
            return binary(b"", "application/x-protobuf", 204, headers={"Cache-Control": "no-store"})
        return empty(204, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        return internal_error("route:offline_tile", exc, "读取离线瓦片失败，请稍后重试。")


@route_handler("offline_tile_b64")
async def h_offline_tile_b64(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    pack_id = req.param("pack_id")
    try:
        z, x, y = _tile_xyz(req)
    except ValueError:
        return err("Invalid tile coordinates", 400)
    try:
        payload, content_type, is_gzip = await asyncio.to_thread(ctx.service.offline_packs.get_tile, pack_id, z, x, y, req.q("v") or "")
        return ok(
            {
                "content_type": content_type,
                "is_gzip": is_gzip,
                "base64": base64.b64encode(payload).decode("ascii"),
            }
        )
    except FileNotFoundError:
        return ok({"empty": True, "content_type": "application/x-protobuf", "base64": ""})
    except Exception as exc:
        return internal_error("route:offline_tile_b64", exc, "读取离线瓦片失败，请稍后重试。")


@route_handler("offline_dem_tile")
async def h_offline_dem_tile(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        z, x, y = _tile_xyz(req)
    except ValueError:
        return err("Invalid DEM tile coordinates", 400)
    try:
        hit = await asyncio.to_thread(ctx.service.offline_packs.get_dem_tile, z, x, y, version=req.q("v") or "")
    except Exception as exc:
        if not req.is_dashboard:
            raise  # legacy standalone did not catch lookup failures
        return internal_error("route:offline_dem_tile", exc, "读取离线地形瓦片失败，请稍后重试。")
    if hit is None:
        if req.is_dashboard:
            return binary(b"", "image/png", 204, headers={"Cache-Control": "no-store"})
        return empty(204, headers={"Cache-Control": "no-store"})
    payload, ctype = hit
    return binary(payload, ctype, headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})


@route_handler("offline_dem_tile_b64")
async def h_offline_dem_tile_b64(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        z, x, y = _tile_xyz(req)
    except ValueError:
        return err("Invalid DEM tile coordinates", 400)
    try:
        hit = await asyncio.to_thread(ctx.service.offline_packs.get_dem_tile, z, x, y, version=req.q("v") or "")
    except Exception as exc:
        if not req.is_dashboard:
            raise  # legacy standalone did not catch lookup failures
        return internal_error("route:offline_dem_tile_b64", exc, "读取离线地形瓦片失败，请稍后重试。")
    if hit is None:
        return ok({"empty": True, "content_type": "image/png", "base64": ""})
    payload, ctype = hit
    return ok({"content_type": ctype, "base64": base64.b64encode(payload).decode("ascii")})


@route_handler("offline_pmtiles")
async def h_offline_pmtiles(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    version = req.q("v") or ""
    try:
        fpath = await asyncio.to_thread(ctx.service.offline_packs.get_pmtiles_file, req.param("pack_id"), version)
    except FileNotFoundError:
        return err("未找到指定的离线地图包文件。", 404, headers={"Cache-Control": "no-store"})
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        if not req.is_dashboard:
            raise  # legacy standalone did not catch other failures
        return internal_error("route:offline_pmtiles", exc, "读取离线地图包文件失败，请稍后重试。")

    st = await asyncio.to_thread(fpath.stat)
    file_size = st.st_size
    etag = f'"{file_size:x}-{int(st.st_mtime_ns):x}"'
    cache_policy = "private, max-age=604800" if version else "private, no-cache"
    base_headers = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Cache-Control": cache_policy,
        "X-Content-Type-Options": "nosniff",
    }
    if req.method == "HEAD":
        return binary(
            b"" if req.is_dashboard else None,  # type: ignore[arg-type]
            _PMTILES_CTYPE,
            200,
            headers={**base_headers, "Content-Length": str(file_size)},
        )

    range_hdr = req.header("Range")
    if range_hdr:
        try:
            start, end = parse_byte_range(str(range_hdr), file_size)
        except ValueError:
            headers_416 = {**base_headers, "Content-Range": f"bytes */{file_size}"}
            if req.is_dashboard:
                return binary(b"", _PMTILES_CTYPE, 416, headers=headers_416)
            return empty(416, headers=headers_416)
        chunk = await asyncio.to_thread(read_file_byte_range, fpath, start, end)
        return binary(
            chunk,
            _PMTILES_CTYPE,
            206,
            headers={
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(len(chunk)),
            },
        )

    if req.is_dashboard:
        # Dashboard legacy: no file streaming, first 16 MiB chunk with 200.
        chunk = (
            await asyncio.to_thread(read_file_byte_range, fpath, 0, min(file_size - 1, _DASHBOARD_PMTILES_FULL_CAP - 1))
            if file_size > 0
            else b""
        )
        return binary(chunk, _PMTILES_CTYPE, 200, headers={**base_headers, "Content-Length": str(len(chunk))})
    return file_result(fpath, headers={**base_headers, "Content-Type": _PMTILES_CTYPE})


@route_handler("offline_glyphs")
async def h_offline_glyphs(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return binary(EMPTY_GLYPH_PBF, "application/x-protobuf", headers={"Cache-Control": "public, max-age=604800"})
