"""Shared media / art / world-engine route handlers (avatars, album, UI prefs, brand icon,
scene art + jobs, photo wall, world templates / snapshots / backdrops / vision).

Each handler merges the legacy aiohttp ``MapWebServer._handle_*`` (standalone) and the
AstrBot Dashboard ``MapCompanionPlugin._api_*`` implementations. Where the two transports
differed in LOGIC (service args, multipart support, download modes, missing-file errors,
binary error bodies) the difference is preserved with explicit ``req.is_dashboard`` branches.
ZERO aiohttp / quart / starlette imports.
"""

from __future__ import annotations

import asyncio
import functools
import json
from typing import Any

from .http_core import (
    HttpResult,
    NeutralRequest,
    RouterContext,
    Upload,
    binary,
    cached_binary,
    effective_request_scope,
    err,
    json_result,
    ok,
    route_handler,
    safe_handler_error,
    sanitize_user_error,
)
from .loopback import is_strict_loopback_request, open_local_url_safely

try:
    from ..bridges.avatar_bridge import (
        MAX_AVATAR_UPLOAD_BYTES,
        MAX_USER_AVATAR_UPLOAD_BYTES,
        USER_INITIALS_SVG,
    )
except ImportError:  # pragma: no cover - flat import layout
    from bridges.avatar_bridge import (  # type: ignore[no-redef]
        MAX_AVATAR_UPLOAD_BYTES,
        MAX_USER_AVATAR_UPLOAD_BYTES,
        USER_INITIALS_SVG,
    )

try:
    from ..bridges.scene_art_bridge import MAX_PHOTO_UPLOAD_BYTES
except ImportError:  # pragma: no cover - flat import layout
    from bridges.scene_art_bridge import MAX_PHOTO_UPLOAD_BYTES  # type: ignore[no-redef]

_MISSING_FILE_MSG = "未找到上传文件字段 file"
_DASHBOARD_USER_AVATAR_404 = b'{"status":"error","message":"user avatar unavailable"}'


# --------------------------------------------------------------------------- helpers
_NO_STORE = "private, no-store"


def _req_q(req: Any, key: str, default: Any = None) -> Any:
    q_fn = getattr(req, "q", None)
    return q_fn(key, default) if callable(q_fn) else default


def _private_media(handler):
    """Deny group views before accessing private storage or rendering a preview."""
    @functools.wraps(handler)
    async def guarded(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
        if effective_request_scope(req) != "private":
            return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
        method = str(getattr(req, "method", "POST") or "POST").upper()
        is_multipart = bool(getattr(req, "is_multipart", False))
        if method not in ("GET", "HEAD") and not is_multipart:
            payload = await req.json()
            if effective_request_scope(req, payload=payload if isinstance(payload, dict) else None) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
        result = await handler(ctx, req)
        result.headers["Cache-Control"] = _NO_STORE
        return result

    return guarded


def _image_result(req: NeutralRequest, loaded: Any, cache_control: str) -> HttpResult:
    raw, mime_type, etag = loaded[0], loaded[1], loaded[2]
    result = cached_binary(req, raw, mime_type, f'"{etag}"', cache_control=cache_control)
    result.headers["Cache-Control"] = cache_control
    return result


def _image_scope(ctx: RouterContext, req: NeutralRequest) -> dict[str, Any]:
    rid = ctx.service.resolve_canonical_role_id(req.q("role_id") or None)
    presence = ctx.service.storage.get_presence(rid)
    return {
        "role_id": rid,
        "world_id": req.q("world_id") or (presence.world_id if presence else ""),
        "public": effective_request_scope(req) != "private",
    }


async def _image_scope_async(ctx: RouterContext, req: NeutralRequest) -> dict[str, Any]:
    return await asyncio.to_thread(_image_scope, ctx, req)


def _upload_filename(req: NeutralRequest, upload: Upload, default: str) -> Any:
    """aiohttp: ``part.filename or default``; dashboard: ``getattr(upload, "filename", default)``."""
    if req.is_dashboard:
        return upload.filename if upload.filename is not None else default
    return upload.filename or default


def _field(upload: Upload, name: str, fallback: Any) -> Any:
    """aiohttp text part: ``(await part.text()).strip() or fallback`` (dashboard has no fields)."""
    if name in upload.fields:
        return str(upload.fields.get(name) or "").strip() or fallback
    return fallback


def resolve_active_world_map_art_key(service: Any, world_id: str | None = None, role_id: str | None = None) -> str:
    rid = service.resolve_canonical_role_id(role_id)
    active = service.storage.get_presence(rid)
    world = service.storage.get_world(world_id or (active.world_id if active else ""))
    if not world or world.role_id != rid:
        return ""
    vec = world.vector_map if isinstance(world.vector_map, dict) else {}
    if str(vec.get("backdrop_mode") or "vector").strip().lower() == "vector":
        return ""
    return str(
        vec.get("backdrop_cache_key")
        or vec.get("custom_backdrop_key")
        or vec.get("ai_backdrop_key")
        or ""
    ).strip()


# --------------------------------------------------------------------------- Character avatar
def _avatar_read(handler):
    @_private_media
    @functools.wraps(handler)
    async def guarded(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
        role = req.q("role_id")
        scope, world = req.q("client_scope"), req.q("world_id")
        if scope is None and not world:
            return await handler(ctx, req)

        def current():
            rid = role or ctx.service._primary_role_id()
            if scope is not None and scope != ctx.service.client_scope(rid):
                return False
            presence = ctx.service.storage.get_presence(rid) if world else None
            return not world or (presence and presence.world_id == world)

        if await asyncio.to_thread(current):
            result = await handler(ctx, req)
            if await asyncio.to_thread(current):
                return result
        return err("授权或世界已变化，请刷新后重试。", 409, strict=True)

    return guarded


def _avatar_conflict(req: NeutralRequest, etag: str) -> HttpResult | None:
    if req.q("v") and req.q("v") != etag:
        return err("头像已更新，请刷新后重试。", 409, strict=True)
    return None


@route_handler("avatar_character")
@_avatar_read
async def h_avatar_character(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    role_id = req.q("role_id") or None
    loaded = await asyncio.to_thread(ctx.avatar_bridge.get_avatar_bytes, role_id=role_id)
    if loaded is None:
        return err("当前未配置本地或已同步的角色头像", 404)
    return _avatar_conflict(req, loaded[2]) or _image_result(req, loaded, _NO_STORE)


async def _character_info(ctx: RouterContext, req: NeutralRequest, *, inline: bool) -> HttpResult:
    info = await asyncio.to_thread(
        ctx.avatar_bridge.get_avatar_info, role_id=req.q("role_id") or None, include_data_url=inline
    )
    return _avatar_conflict(req, info.get("etag", "")) or ok(info)


@route_handler("avatar_info")
@_avatar_read
async def h_avatar_info(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _character_info(ctx, req, inline=False)


@route_handler("avatar_data")
@_avatar_read
async def h_avatar_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _character_info(ctx, req, inline=True)


@route_handler("avatar_upload")
@_private_media
async def h_avatar_upload(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_multipart:
            upload = await req.multipart(("file",), MAX_AVATAR_UPLOAD_BYTES)
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
            if upload.too_large:
                return err("头像图片超过 5 MB 大小上限，请压缩后再上传。", 400)
            if req.is_dashboard and not upload.found:
                return err(_MISSING_FILE_MSG, 400)
            role_id = _field(upload, "role_id", req.q("role_id") or None)
            return ok(
                await asyncio.to_thread(
                    ctx.avatar_bridge.save_uploaded_avatar,
                    raw_bytes=upload.data if upload.found else None,
                    filename=_upload_filename(req, upload, "avatar"),
                    role_id=role_id,
                    world_id=_field(upload, "world_id", req.q("world_id") or ""),
                    client_scope=_field(upload, "client_scope", req.q("client_scope")),
                    switch_to_custom=True,
                )
            )
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.avatar_bridge.save_uploaded_avatar,
                base64_str=payload.get("base64"),
                data_url=payload.get("data_url"),
                filename=payload.get("filename"),
                role_id=payload.get("role_id"),
                world_id=payload.get("world_id", ""),
                client_scope=payload.get("client_scope"),
                switch_to_custom=bool(payload.get("switch_to_custom", True)),
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("上传头像失败，请刷新后检查。", 400)


@route_handler("avatar_sync")
@_private_media
async def h_avatar_sync(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        res = await ctx.avatar_bridge.sync_from_companion(
            role_id=payload.get("role_id"),
            world_id=payload.get("world_id", ""),
            client_scope=payload.get("client_scope"),
            switch_to_auto_sync=bool(payload.get("switch_to_auto_sync", False)),
        )
        return ok(res)
    except Exception:
        return err("同步角色头像失败，请刷新后检查。", 400)


# --------------------------------------------------------------------------- User avatar
async def _avatar_user_upload(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_multipart:
            upload = await req.multipart(("file", "avatar"), MAX_USER_AVATAR_UPLOAD_BYTES)
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
            if upload.too_large:
                return err("用户头像超过 4 MB 大小上限，请压缩后再上传。", 400)
            if req.is_dashboard and not upload.found:
                return err(_MISSING_FILE_MSG, 400)
            if req.is_dashboard:
                filename = _upload_filename(req, upload, "user_avatar")
            else:
                # aiohttp: a ``filename`` text part sets the default; a file part's filename wins.
                filename = _field(upload, "filename", "user_avatar")
                if upload.found:
                    filename = upload.filename or filename
            return ok(
                await asyncio.to_thread(
                    ctx.user_avatar_bridge.save_uploaded_user_avatar,
                    role_id=_field(upload, "role_id", req.q("role_id") or None),
                    world_id=_field(upload, "world_id", req.q("world_id") or ""),
                    client_scope=_field(upload, "client_scope", req.q("client_scope")),
                    raw_bytes=upload.data if upload.found else None,
                    filename=filename,
                )
            )
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.user_avatar_bridge.save_uploaded_user_avatar,
                role_id=payload.get("role_id"),
                world_id=payload.get("world_id", ""),
                client_scope=payload.get("client_scope"),
                base64_str=payload.get("base64"),
                data_url=payload.get("data_url"),
                filename=payload.get("filename"),
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("上传用户头像失败，请刷新后检查。", 400)


@route_handler("avatar_user")
@_avatar_read
async def h_avatar_user(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if req.method == "POST":
        return await _avatar_user_upload(ctx, req)
    if req.q_flag("data"):
        return await _user_data(ctx, req)
    loaded = await ctx.user_avatar_bridge.ensure_user_avatar_bytes(**_user_params(req))
    if loaded is None:
        if str(req.q("fallback") or "").strip().lower() == "svg":
            return binary(
                USER_INITIALS_SVG,
                "image/svg+xml",
                headers={"Cache-Control": "public, max-age=60", "X-Content-Type-Options": "nosniff"},
            )
        if req.is_dashboard:
            return binary(_DASHBOARD_USER_AVATAR_404, "application/json", 404)
        return err("当前未配置用户头像或已设为文字徽标模式", 404)
    return _avatar_conflict(req, loaded[2]) or _image_result(req, loaded, _NO_STORE)


def _user_params(req: NeutralRequest) -> dict[str, Any]:
    return {
        "role_id": req.q("role_id") or None,
        "force_refresh": req.q_flag("refresh"),
        "expected_source": req.q("source_version") or "",
    }


async def _user_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    info = await ctx.user_avatar_bridge.get_user_avatar_info_async(**_user_params(req))
    return _avatar_conflict(req, info.get("etag", "")) or ok(info)


@route_handler("avatar_user_data")
@_avatar_read
async def h_avatar_user_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _user_data(ctx, req)


# --------------------------------------------------------------------------- Album
@route_handler("album_list")
@_private_media
async def h_album_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        world_id = req.q("world_id") or None
        all_worlds = req.q_flag("all")
        if world_id and all_worlds:
            raise ValueError("请选择一个世界或全部世界。")
        entry_id = req.qs("entry_id") if "entry_id" in req.query else None
        cursor = req.qs("cursor")
        limit = int(req.q("limit") or 60)
        offset = int(req.q("offset") or 0)
        include_data = req.q_flag("data")
        res = await asyncio.to_thread(
            ctx.service.list_album, world_id=world_id, role_id=req.q("role_id") or None,
            all_worlds=all_worlds, limit=limit, offset=offset,
            **({"entry_id": entry_id} if entry_id is not None else {}),
            **({"cursor": cursor} if cursor else {}),
        )
        if include_data:
            entries = res.get("entries", [])
            if entries:
                bridge = ctx.scene_art_bridge

                def _hydrate_album() -> None:
                    for entry in entries:
                        ck = str(entry.get("art_key") or entry.get("cache_key") or "").strip()
                        if ck:
                            loaded = bridge.get_scene_art_data_url(
                                ck, role_id=entry.get("role_id", ""), world_id=entry.get("world_id", ""),
                            )
                            if isinstance(loaded, dict) and loaded.get("data_url"):
                                entry["data_url"] = loaded["data_url"]

                await asyncio.to_thread(_hydrate_album)
        return ok(res)
    except Exception:
        return err("旅途手账暂时不可用，请刷新后重试。", 400)


@route_handler("album_delete")
@_private_media
async def h_album_delete(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    entry_id = req.param("entry_id")
    if not req.is_dashboard:
        entry_id = entry_id.strip()
    res = await asyncio.to_thread(
        ctx.service.delete_album_entry, entry_id, role_id=req.q("role_id") or None,
        world_id=req.q("world_id") or None,
    )
    if not res.get("deleted"):
        return err("未找到该旅途手账记录", 404)
    return ok(res)


@route_handler("album_delete_post")
@_private_media
async def h_album_delete_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    payload = await req.json()
    entry_id = str(payload.get("entry_id") or "").strip()
    res = await asyncio.to_thread(
        ctx.service.delete_album_entry, entry_id,
        role_id=payload.get("role_id") or req.q("role_id") or None,
        world_id=payload.get("world_id") or req.q("world_id") or None,
    )
    if not res.get("deleted"):
        return err("未找到该旅途手账记录", 404)
    return ok(res)


# --------------------------------------------------------------------------- UI prefs / browser
@route_handler("ui_prefs")
async def h_ui_prefs(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if req.method == "POST":
        try:
            payload = await req.json()
            return ok(await asyncio.to_thread(ctx.service.update_ui_prefs, payload))
        except Exception as exc:
            return safe_handler_error("route:ui_prefs_post", exc, "保存界面偏好失败，请稍后重试。", prefix="保存界面偏好失败：")
    if effective_request_scope(req) != "private":
        return ok({})
    try:
        return ok(await asyncio.to_thread(ctx.service.get_ui_prefs))
    except Exception as exc:
        return safe_handler_error("route:ui_prefs_get", exc, "读取界面偏好失败，请稍后重试。", prefix="读取界面偏好失败：")


@route_handler("ui_open_browser")
@_private_media
async def h_ui_open_browser(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Strictly loopback-only desktop browser opener (zero user-supplied URL, remote & headless safe)."""
    hdrs: Any = req.headers
    if req.is_dashboard:
        try:
            hdrs = {str(k): str(v) for k, v in req.headers.items()}
        except Exception:
            hdrs = {}
    host_hdr = req.header("Host") or ""
    if not is_strict_loopback_request(req.remote, host_hdr, hdrs):
        res = {"ok": False, "opened": False, "reason": "remote_client"}
        return json_result({"status": "ok", **res, "data": res}, 200)
    port = ctx.bound_port
    if not port or getattr(ctx.server, "host", "") not in ("127.0.0.1", "localhost", "0.0.0.0"):
        res = {"ok": False, "opened": False, "reason": "standalone_unavailable"}
        return json_result({"status": "ok", **res, "data": res}, 200)
    target_url = f"http://127.0.0.1:{port}/"
    # Dashboard legacy never passed the server's injected opener.
    opener = None if req.is_dashboard else getattr(ctx.server, "_browser_opener", None)
    res = await asyncio.to_thread(open_local_url_safely, target_url, opener=opener)
    return json_result({"status": "ok", **res, "data": res}, 200)


# --------------------------------------------------------------------------- Brand icon
@route_handler("brand_icon_info")
async def h_brand_icon_info(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return ok(await asyncio.to_thread(ctx.brand_icon_bridge.get_icon_info, include_data_url=req.q_flag("data")))


@route_handler("brand_icon_image")
async def h_brand_icon_image(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    loaded = await asyncio.to_thread(ctx.brand_icon_bridge.get_icon_bytes)
    if loaded is None:
        return err("插件图标资源不可用", 404)
    return _avatar_conflict(req, loaded[2]) or _image_result(req, loaded, "public, max-age=60")


@route_handler("brand_icon_upload")
@_private_media
async def h_brand_icon_upload(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_multipart:
            upload = await req.multipart(("file",), MAX_AVATAR_UPLOAD_BYTES)
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
            if upload.too_large:
                return err("插件图标超过 5 MB 大小上限，请压缩后再上传。", 400)
            if req.is_dashboard and not upload.found:
                return err(_MISSING_FILE_MSG, 400)
            return ok(
                await asyncio.to_thread(
                    ctx.brand_icon_bridge.save_uploaded_icon,
                    target=upload.fields,
                    raw_bytes=upload.data if upload.found else None,
                    filename=_upload_filename(req, upload, "brand_icon"),
                )
            )
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.brand_icon_bridge.save_uploaded_icon,
                target=payload,
                base64_str=payload.get("base64"),
                data_url=payload.get("data_url"),
                filename=payload.get("filename"),
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("上传插件图标失败，请刷新后检查。", 400)


@route_handler("brand_icon_reset")
@_private_media
async def h_brand_icon_reset(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        return ok(await asyncio.to_thread(ctx.brand_icon_bridge.reset_to_default, target=await req.json()))
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("恢复默认图标失败，请刷新后检查。", 400)


# --------------------------------------------------------------------------- Scene art
@route_handler("scene_preview_prompt")
async def h_scene_preview_prompt(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        scope = effective_request_scope(req, payload=payload)
        refine_raw = payload.get("refine_prompt_with_llm")
        refine_flag = None if refine_raw is None else bool(refine_raw)
        res = await ctx.scene_art_bridge.preview_scene_prompt(
            role_id=payload.get("role_id"),
            place_id=payload.get("place_id"),
            custom_note=str(payload.get("custom_note") or ""),
            mode=str(payload.get("mode") or "generate"),
            prompt_mode=str(payload.get("prompt_mode") or "blend_scene"),
            negative_prompt=str(payload.get("negative_prompt") or payload.get("uc") or ""),
            llm_provider_id=str(payload.get("llm_provider_id") or ""),
            refine_prompt_with_llm=refine_flag,
            scope_kind=scope,
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:scene_preview_prompt", exc, "预览场景提示词失败，请稍后重试。", prefix="预览场景提示词失败：")


@route_handler("scene_generate_art")
async def h_scene_generate_art(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        bridge = ctx.scene_art_bridge
        scope = effective_request_scope(req, payload=payload)
        aspect_ratio = str(payload.get("aspect_ratio") or "").strip()
        if bool(payload.get("auto")):
            res = await bridge.maybe_auto_generate_scene_art(
                role_id=payload.get("role_id"),
                place_id=payload.get("place_id"),
                reason=str(payload.get("reason") or "scene_opened"),
                scope=scope,
                aspect_ratio=aspect_ratio,
            )
            return ok(res)
        if scope != "private":
            return err("群聊模式下禁止手动绘制场景。", 403, strict=True)

        mode = str(payload.get("mode") or "generate").strip().lower()
        prompt_mode = str(payload.get("prompt_mode") or "blend_scene").strip().lower()
        custom_note = str(payload.get("custom_note") or "")
        negative_prompt = str(payload.get("negative_prompt") or payload.get("uc") or "")
        llm_provider_id = str(payload.get("llm_provider_id") or "")
        companion_image_route = str(
            payload.get("companion_image_route") or payload.get("preferred_route") or ""
        ).strip()[:120]
        prompt_override = str(payload.get("prompt_override") or "")
        base_cache_key = str(payload.get("base_cache_key") or "")
        refine_raw = payload.get("refine_prompt_with_llm")
        refine_flag = None if refine_raw is None else bool(refine_raw)
        save_album_raw = payload.get("save_to_companion_album")
        save_to_companion_album = True if save_album_raw is None else bool(save_album_raw)
        trigger_source = str(payload.get("trigger_source") or "manual")

        validation_err = await bridge.validate_scene_art_request(
            role_id=payload.get("role_id"),
            place_id=payload.get("place_id"),
            mode=mode,
            custom_note=custom_note,
            prompt_override=prompt_override,
            base_cache_key=base_cache_key,
            scope_kind=scope,
        )
        if validation_err is not None:
            return ok(validation_err)

        async_mode = bool(payload.get("async_mode") or payload.get("background"))
        rid, world, _presence, cur_place = await asyncio.to_thread(
            ctx.service.resolve_active_context, role_id=payload.get("role_id")
        )
        pid = str(payload.get("place_id") or cur_place.place_id)
        job_msg = (
            "后台基于当前图微调重绘此刻场景中…"
            if mode == "edit"
            else ("后台按定制需求绘制此刻场景中…" if (custom_note.strip() or prompt_override.strip()) else "后台绘制此刻场景插画中…")
        )
        res = await bridge.submit_art_job(
            kind="scene_art",
            role_id=rid,
            world_id=world.world_id,
            place_id=pid,
            target="scene",
            message=job_msg,
            wait_for_completion=not async_mode,
            coro_factory=lambda: bridge.generate_scene_art(
                role_id=rid, place_id=pid,
                selected_place=payload.get("selected_place") if isinstance(payload.get("selected_place"), bool) else None,
                force=bool(payload.get("force", False)),
                pin_to_place=bool(payload.get("pin_to_place", True)),
                custom_note=custom_note,
                caption=str(payload.get("caption") or ""),
                aspect_ratio=aspect_ratio,
                scope_kind=scope,
                trigger_source=trigger_source,
                mode=mode,
                prompt_mode=prompt_mode,
                negative_prompt=negative_prompt,
                llm_provider_id=llm_provider_id,
                refine_prompt_with_llm=refine_flag,
                save_to_companion_album=save_to_companion_album,
                prompt_override=prompt_override,
                base_cache_key=base_cache_key,
                companion_image_route=companion_image_route,
            ),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:scene_generate_art", exc, "场景插画生成失败，请稍后重试。", prefix="场景插画生成失败：")


@route_handler("scene_art_framing")
@_private_media
async def h_scene_art_framing(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await asyncio.to_thread(ctx.service.save_scene_art_framing, payload))
    except Exception as exc:
        return safe_handler_error("route:scene_art_framing", exc, "保存构图设置失败，请稍后重试。", prefix="保存构图设置失败：")


@route_handler("art_jobs_list")
@_private_media
async def h_art_jobs_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        world_id = req.q("world_id") or None
        limit = int(req.q("limit") or 12)
        inc_data = req.q_flag("data")
        jobs = await asyncio.to_thread(
            ctx.scene_art_bridge.list_art_jobs,
            world_id=world_id, role_id=req.q("role_id") or None,
            limit=limit,
            include_data_url=inc_data,
        )
        return ok({"jobs": jobs})
    except Exception as exc:
        return safe_handler_error("route:art_jobs_list", exc, "查询绘制任务列表失败，请稍后重试。", prefix="查询绘制任务列表失败：")


@route_handler("art_job_get")
@_private_media
async def h_art_job_get(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    job_id = req.param("job_id")
    job = await asyncio.to_thread(
        ctx.scene_art_bridge.get_art_job,
        job_id, role_id=req.q("role_id") or None, world_id=req.q("world_id") or None,
        include_data_url=req.q_flag("data"),
    )
    if job is None:
        return err("未找到该后台绘制任务", 404)
    return ok({"job": job})


@route_handler("scene_art_image")
@_private_media
async def h_scene_art_image(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    loaded = await asyncio.to_thread(ctx.scene_art_bridge.get_scene_art_bytes, req.param("cache_key"), **scope)
    if loaded is None:
        return err("未找到该场景画作缓存", 404)
    return _image_result(req, loaded, _NO_STORE)


@route_handler("scene_art_data")
@_private_media
async def h_scene_art_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    data = await asyncio.to_thread(ctx.scene_art_bridge.get_scene_art_data_url, req.param("cache_key"), **scope)
    if data is None:
        return err("未找到该场景画作缓存", 404)
    return ok(data)


@route_handler("scene_sync_chat")
@_private_media
async def h_scene_sync_chat(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        res = await ctx.scene_art_bridge.sync_scene_to_chat(
            role_id=payload.get("role_id"),
            note=str(payload.get("note") or ""),
            **{key: payload[key] for key in ("world_id", "place_id", "room_id", "request_id") if key in payload},
        )
        return ok(res)
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("私聊上下文暂不可用。", 503)


# --------------------------------------------------------------------------- Photo wall
@route_handler("photos_list")
async def h_photos_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        raw_limit = req.q("limit")
        try:
            limit = int(raw_limit) if raw_limit else 80
        except (TypeError, ValueError):
            limit = 80
        include_data = req.q_flag("data")
        eff_scope = effective_request_scope(req)
        res = await asyncio.to_thread(
            ctx.service.list_unified_photos,
            world_id=req.q("world_id") or None,
            place_id=req.q("place_id") or None,
            role_id=req.q("role_id") or None,
            scope=eff_scope,
            limit=limit,
        )
        if include_data:
            photos = res.get("photos", [])
            if photos:
                bridge = ctx.scene_art_bridge

                def _hydrate_photos() -> None:
                    for item in photos:
                        pk = str(item.get("photo_key") or "").strip()
                        ck = str(item.get("art_key") or item.get("cache_key") or "").strip()
                        loaded = None
                        scope = {
                            "role_id": item.get("role_id") or req.q("role_id") or "",
                            "world_id": res.get("world_id") or "",
                            "public": eff_scope != "private",
                        }
                        if pk:
                            loaded = bridge.get_photo_pin_data_url(pk, **scope)
                        elif ck:
                            loaded = bridge.get_scene_art_data_url(ck, **scope)
                        if isinstance(loaded, dict) and loaded.get("data_url"):
                            item["data_url"] = loaded["data_url"]

                await asyncio.to_thread(_hydrate_photos)
        result = ok(res)
        result.headers["Cache-Control"] = _NO_STORE
        return result
    except Exception as exc:
        return safe_handler_error("route:photos_list", exc, "查询地点照片墙失败，请稍后重试。", prefix="查询地点照片墙失败：")


@route_handler("photos_upload")
@_private_media
async def h_photos_upload(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        # Dashboard legacy handler was JSON-only (never parsed multipart).
        if req.is_multipart and req.is_dashboard:
            return err("该接口不支持 multipart 请求。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
        if req.is_multipart and not req.is_dashboard:
            upload = await req.multipart(("file",), MAX_PHOTO_UPLOAD_BYTES)
            if upload.too_large:
                return err("照片超过 8 MB 大小上限，请压缩后再上传。", 400)
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
            caption = str(upload.fields.get("caption") or "").strip() if "caption" in upload.fields else ""
            return ok(
                await asyncio.to_thread(
                    ctx.scene_art_bridge.save_uploaded_photo_pin,
                    raw_bytes=upload.data if upload.found else None,
                    filename=upload.filename or "photo",
                    role_id=_field(upload, "role_id", req.q("role_id") or None),
                    place_id=_field(upload, "place_id", req.q("place_id") or None),
                    world_id=_field(upload, "world_id", req.q("world_id") or None),
                    request_id=_field(upload, "request_id", req.q("request_id") or ""),
                    caption=caption,
                )
            )
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.scene_art_bridge.save_uploaded_photo_pin,
                base64_str=payload.get("base64"),
                data_url=payload.get("data_url"),
                filename=payload.get("filename"),
                role_id=payload.get("role_id"),
                place_id=payload.get("place_id"), world_id=payload.get("world_id"),
                request_id=str(payload.get("request_id") or ""),
                caption=str(payload.get("caption") or ""),
            )
        )
    except ValueError as exc:
        return err(str(exc), 400)
    except Exception:
        return err("暂时无法保存照片，请稍后重试。", 503)


@route_handler("photos_sync_companion")
@_private_media
async def h_photos_sync_companion(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        res = await ctx.scene_art_bridge.sync_companion_photos(
            role_id=payload.get("role_id"), world_id=payload.get("world_id"),
            place_id=payload.get("place_id"),
            limit=int(payload.get("limit") or 6),
        )
        return ok(res)
    except (ValueError, TypeError):
        return err("地点或同步数量无效。", 400)
    except Exception:
        return err("图库暂时无法访问，请稍后重试。", 503)


@route_handler("photo_pin_image")
async def h_photo_pin_image(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    loaded = await asyncio.to_thread(ctx.scene_art_bridge.get_photo_pin_bytes, req.param("photo_key"), **scope)
    if loaded is None:
        return err("未找到该地点照片", 404, headers={"Cache-Control": _NO_STORE})
    return _image_result(req, loaded, _NO_STORE)


@route_handler("photo_pin_data")
async def h_photo_pin_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    data = await asyncio.to_thread(ctx.scene_art_bridge.get_photo_pin_data_url, req.param("photo_key"), **scope)
    if data is None:
        return err("未找到该地点照片", 404, headers={"Cache-Control": _NO_STORE})
    return json_result({"status": "ok", "data": data}, headers={"Cache-Control": _NO_STORE})


# --------------------------------------------------------------------------- World templates / snapshots
@route_handler("world_templates")
async def h_world_templates(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return ok(ctx.service.list_world_templates())


@route_handler("world_template_preview_query", "world_template_preview")
async def h_world_template_preview(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if req.is_dashboard:
            # Dashboard: path route uses only the path param, query route only the query (no strip).
            if "template_id" in req.path_params:
                tid = str(req.param("template_id") or "")
            else:
                tid = str(req.q("template_id") or "")
        else:
            tid = str(req.param("template_id") or req.q("template_id") or "").strip()
        return ok(ctx.service.preview_world_template(tid))
    except FileNotFoundError:
        return err("未找到指定的世界模板。", 400)
    except Exception as exc:
        return safe_handler_error("route:world_template_preview", exc, "预览世界模板失败，请稍后重试。")


@route_handler("world_snapshots_list")
async def h_world_snapshots_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        try:
            limit = int(req.q("limit") or 60)
        except (TypeError, ValueError):
            limit = 60
        return ok(
            await asyncio.to_thread(ctx.service.list_world_snapshots,
                role_id=req.q("role_id") or None,
                slot_kind=req.q("slot_kind") or None,
                limit=limit, cursor=req.qs("cursor"),
            )
        )
    except Exception as exc:
        return safe_handler_error("route:world_snapshots_list", exc, "读取世界存档列表失败，请稍后重试。")


@route_handler("world_snapshots_create")
async def h_world_snapshots_create(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可操作存档。", 403, strict=True)
        return ok(await asyncio.to_thread(ctx.service.create_world_snapshot, payload))
    except Exception as exc:
        return safe_handler_error("route:world_snapshots_create", exc, "创建世界存档失败，请稍后重试。")


def _path_snapshot_id(req: NeutralRequest) -> str:
    sid = req.param("snapshot_id")
    return sid if req.is_dashboard else str(sid or "").strip()


@route_handler("world_snapshot_restore")
async def h_world_snapshot_restore(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        sid = _path_snapshot_id(req)
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可操作存档。", 403, strict=True)
        return ok(await ctx.service.restore_world_snapshot(sid, payload=payload))
    except Exception as exc:
        return safe_handler_error("route:world_snapshot_restore", exc, "恢复世界存档失败，请稍后重试。")


@route_handler("world_snapshot_restore_post")
async def h_world_snapshot_restore_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可操作存档。", 403, strict=True)
        sid = str(payload.get("snapshot_id") or "").strip()
        return ok(await ctx.service.restore_world_snapshot(sid, payload=payload))
    except Exception as exc:
        return safe_handler_error("route:world_snapshot_restore_post", exc, "恢复世界存档失败，请稍后重试。")


@route_handler("world_snapshot_delete")
async def h_world_snapshot_delete(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        return ok(await asyncio.to_thread(ctx.service.delete_world_snapshot, _path_snapshot_id(req), role_id=req.q("role_id")))
    except Exception as exc:
        return safe_handler_error("route:world_snapshot_delete", exc, "删除世界存档失败，请稍后重试。")


@route_handler("world_snapshot_delete_post")
async def h_world_snapshot_delete_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    if effective_request_scope(req) != "private":
        return err("仅私人窗口可操作存档。", 403, strict=True)
    try:
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可操作存档。", 403, strict=True)
        sid = str(payload.get("snapshot_id") or "").strip()
        return ok(await asyncio.to_thread(ctx.service.delete_world_snapshot, sid, role_id=payload.get("role_id") or req.q("role_id")))
    except Exception as exc:
        return safe_handler_error("route:world_snapshot_delete_post", exc, "删除世界存档失败，请稍后重试。")


@route_handler("world_apply_template")
async def h_world_apply_template(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.apply_world_template(payload))
    except Exception as exc:
        return safe_handler_error("route:world_apply_template", exc, "应用世界模板失败，请稍后重试。")


@route_handler("world_generate_from_persona")
async def h_world_generate_from_persona(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.generate_world_from_persona(payload))
    except Exception as exc:
        return safe_handler_error("route:world_generate_from_persona", exc, "根据人设生成世界失败，请稍后重试。")


@route_handler("world_export")
async def h_world_export(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if effective_request_scope(req) != "private":
            return err("仅私人窗口可以导出世界模板。", 403, strict=True)
        exported = await asyncio.to_thread(
            ctx.service.export_world_json,
            world_id=req.q("world_id") or None,
            role_id=req.q("role_id") or ctx.service._primary_role_id(),
            names=req.q_flag("include_names"),
            place_ids=req.q_ids("place_ids"),
        )
        # Dashboard legacy handler had no ``download`` attachment mode.
        if not req.is_dashboard and req.q_flag("download"):
            body = json.dumps(exported["worldpack"], ensure_ascii=False, indent=2).encode("utf-8")
            return binary(
                body,
                "application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="{exported["filename"]}"',
                    "X-Content-Type-Options": "nosniff",
                },
            )
        return ok(exported)
    except Exception as exc:
        return safe_handler_error("route:world_export", exc, "导出世界数据失败，请稍后重试。")


@route_handler("world_import")
async def h_world_import(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if effective_request_scope(req) != "private":
            return err("仅私人窗口可以导入世界。", 403, strict=True)
        payload = await req.json()
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私人窗口可以导入世界。", 403, strict=True)
        return ok(await ctx.service.import_world_json(payload))
    except Exception as exc:
        return safe_handler_error("route:world_import", exc, "导入世界数据失败，请稍后重试。")


# --------------------------------------------------------------------------- World backdrops
def _backdrop_options(payload, **aliases):
    """Normalize legacy field names before creating an asynchronous job."""
    data = dict(payload)
    for name, alias in aliases.items():
        if alias not in data:
            continue
        if name in data and data[name] != data[alias]:
            raise ValueError(f"{name} 与 {alias} 冲突，请只填写其中一项。")
        data[name] = data.pop(alias)
    return data


@route_handler("world_backdrop_generate")
@_private_media
async def h_world_backdrop_generate(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = _backdrop_options(await req.json(), reference_images="ref_images", strength="ref_strength")
        bridge = ctx.scene_art_bridge
        target = str(payload.get("target") or "indoor").strip().lower()
        refs = payload.get("reference_images") or []
        struct_ref = str(payload.get("structure_ref_data_url") or "")
        strength = float(payload.get("strength", 0.65))
        ref_mode = str(payload.get("reference_mode") or "img2img")
        style_hint = str(payload.get("style_hint") or "")
        force = bool(payload.get("force", False))
        provider = str(payload.get("provider") or "")
        async_mode = bool(payload.get("async_mode") or payload.get("background"))
        req_role_id = payload.get("role_id") or _req_q(req, "role_id") or None
        rid, world, _presence, _cur = await asyncio.to_thread(
            ctx.service.resolve_active_context,
            role_id=req_role_id,
            world_id=payload.get("world_id"),
        )
        if target == "vector":
            def coro_fn() -> Any:
                return bridge.generate_illustrated_vector_map(
                    world_id=world.world_id,
                    role_id=rid,
                    style_hint=style_hint,
                    reference_images=refs,
                    structure_ref_data_url=struct_ref,
                    strength=strength,
                    reference_mode=ref_mode,
                    force=force,
                    provider=provider,
                )
        else:
            def coro_fn() -> Any:
                return bridge.generate_illustrated_floorplan(
                    space_id=payload.get("space_id"),
                    world_id=world.world_id,
                    role_id=rid,
                    style_hint=style_hint,
                    reference_images=refs,
                    structure_ref_data_url=struct_ref,
                    strength=strength,
                    reference_mode=ref_mode,
                    force=force,
                    provider=provider,
                )
        res = await bridge.submit_art_job(
            kind=f"backdrop_{target}",
            role_id=rid,
            world_id=world.world_id,
            space_id=str(payload.get("space_id") or ""),
            target=target,
            message="后台精绘室内平面图底图中…" if target != "vector" else "后台精绘手绘世界底图中…",
            wait_for_completion=not async_mode,
            coro_factory=coro_fn,
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_generate", exc, "生成 AI 底图失败，请稍后重试。", prefix="生成 AI 底图失败：")


@route_handler("world_backdrop_edit")
@_private_media
async def h_world_backdrop_edit(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = _backdrop_options(await req.json(), reference_images="ref_images", strength="edit_strength")
        bridge = ctx.scene_art_bridge
        target = str(payload.get("target") or "indoor").strip().lower()
        async_mode = bool(payload.get("async_mode") or payload.get("background"))
        req_role_id = payload.get("role_id") or _req_q(req, "role_id") or None
        rid, world, _presence, _cur = await asyncio.to_thread(
            ctx.service.resolve_active_context,
            role_id=req_role_id,
            world_id=payload.get("world_id"),
        )
        res = await bridge.submit_art_job(
            kind="backdrop_edit",
            role_id=rid,
            world_id=world.world_id,
            space_id=str(payload.get("space_id") or ""),
            target=target,
            message="后台局部蒙版改图中…",
            wait_for_completion=not async_mode,
            coro_factory=lambda: bridge.edit_backdrop_with_mask(
                target=target,
                edit_prompt=str(payload.get("edit_prompt") or ""),
                base_image_data_url=str(payload.get("base_image_data_url") or ""),
                mask_data_url=str(payload.get("mask_data_url") or ""),
                reference_images=payload.get("reference_images") or [],
                strength=float(payload.get("strength", 0.72)),
                space_id=payload.get("space_id"),
                world_id=world.world_id,
                role_id=rid,
                provider=str(payload.get("provider") or ""),
            ),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_edit", exc, "局部蒙版改图失败，请稍后重试。", prefix="局部蒙版改图失败：")


@route_handler("world_backdrop_upload")
@_private_media
async def h_world_backdrop_upload(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        # Dashboard legacy handler was JSON-only (never parsed multipart).
        if req.is_multipart and req.is_dashboard:
            return err("该接口不支持 multipart 请求。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
        if req.is_multipart and not req.is_dashboard:
            upload = await req.multipart(("file",), MAX_PHOTO_UPLOAD_BYTES)
            if upload.too_large:
                return err("底图图片超过 8 MB 大小上限，请压缩后再上传。", 400)
            if effective_request_scope(req, fields=upload.fields) != "private":
                return err("仅限私聊窗口操作。", 403, strict=True, headers={"Cache-Control": _NO_STORE})
            return ok(
                await asyncio.to_thread(
                    ctx.scene_art_bridge.save_uploaded_backdrop,
                    target=_field(upload, "target", req.q("target") or "indoor"),
                    raw_bytes=upload.data if upload.found else None,
                    filename=upload.filename or "backdrop",
                    space_id=_field(upload, "space_id", req.q("space_id") or None),
                    world_id=_field(upload, "world_id", req.q("world_id") or None),
                    role_id=_field(upload, "role_id", req.q("role_id") or None),
                )
            )
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.scene_art_bridge.save_uploaded_backdrop,
                target=str(payload.get("target") or "indoor"),
                base64_str=payload.get("base64"),
                data_url=payload.get("data_url"),
                filename=str(payload.get("filename") or ""),
                space_id=payload.get("space_id"),
                world_id=payload.get("world_id"),
                role_id=payload.get("role_id") or _req_q(req, "role_id") or None,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_upload", exc, "上传自定义底图失败，请稍后重试。", prefix="上传自定义底图失败：")


@route_handler("world_backdrop_mode")
@_private_media
async def h_world_backdrop_mode(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = _backdrop_options(await req.json(), backdrop_mode="mode")
        return ok(
            await asyncio.to_thread(
                ctx.service.update_backdrop_state,
                target=str(payload.get("target") or "indoor"),
                backdrop_mode=str(payload.get("backdrop_mode") or "vector"),
                space_id=payload.get("space_id"),
                world_id=payload.get("world_id"),
                role_id=payload.get("role_id") or _req_q(req, "role_id") or None,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_mode", exc, "切换底图模式失败，请稍后重试。")


@route_handler("world_backdrop_history")
@_private_media
async def h_world_backdrop_history(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        include_thumbs = str(_req_q(req, "thumbs") or "1").strip().lower() not in ("0", "false", "no")
        target = _req_q(req, "target") or "indoor"
        return ok(
            await asyncio.to_thread(
                ctx.scene_art_bridge.list_backdrop_history,
                target=str(target) if getattr(req, "is_dashboard", False) else target,
                space_id=_req_q(req, "space_id") or None,
                world_id=_req_q(req, "world_id") or None,
                role_id=_req_q(req, "role_id") or None,
                include_thumbs=include_thumbs,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_history", exc, "读取底图历史失败，请稍后重试。")


@route_handler("world_backdrop_revert")
@_private_media
async def h_world_backdrop_revert(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(
            await asyncio.to_thread(
                ctx.scene_art_bridge.revert_backdrop_version,
                version_id=str(payload.get("version_id") or ""),
                target=str(payload.get("target") or "indoor"),
                space_id=payload.get("space_id"),
                world_id=payload.get("world_id"),
                role_id=payload.get("role_id") or _req_q(req, "role_id") or None,
            )
        )
    except Exception as exc:
        return safe_handler_error("route:world_backdrop_revert", exc, "回退底图历史版本失败，请稍后重试。")


# --------------------------------------------------------------------------- World art / map image
@route_handler("world_art_image")
@_private_media
async def h_world_art_image(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    loaded = await asyncio.to_thread(ctx.scene_art_bridge.get_map_art_bytes, req.param("art_key"), **scope)
    if loaded is None:
        return err("未找到该地图底图缓存", 404)
    return _image_result(req, loaded, _NO_STORE)


@route_handler("world_art_data")
@_private_media
async def h_world_art_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    data = await asyncio.to_thread(ctx.scene_art_bridge.get_map_art_data_url, req.param("art_key"), **scope)
    if data is None:
        return err("未找到该地图底图缓存", 404)
    return ok(data)


@route_handler("world_map_image")
@_private_media
async def h_world_map_image(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    art_key = await asyncio.to_thread(
        resolve_active_world_map_art_key,
        ctx.service,
        world_id=req.q("world_id") or None,
        role_id=req.q("role_id") or None,
    )
    if not art_key:
        return err("当前世界未配置自定义或 AI 世界地图底图", 404)
    loaded = await asyncio.to_thread(ctx.scene_art_bridge.get_map_art_bytes, art_key, **scope)
    if loaded is None:
        return err("未找到世界地图底图文件", 404)
    return _image_result(req, loaded, _NO_STORE)


@route_handler("world_map_image_data")
@_private_media
async def h_world_map_image_data(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = await _image_scope_async(ctx, req)
    art_key = await asyncio.to_thread(
        resolve_active_world_map_art_key,
        ctx.service,
        world_id=req.q("world_id") or None,
        role_id=req.q("role_id") or None,
    )
    if not art_key:
        return ok({"has_image": False, "data_url": ""})
    data = await asyncio.to_thread(ctx.scene_art_bridge.get_map_art_data_url, art_key, **scope)
    if data is None:
        return ok({"has_image": False, "data_url": ""})
    return ok({"has_image": True, **data})


@route_handler("world_vision_analyze")
@_private_media
async def h_world_vision_analyze(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        target = await asyncio.to_thread(ctx.service.world_edit_target, payload)
        payload = {**target, **payload}
        image_ref = str(payload.get("data_url") or "").strip()
        if not image_ref:
            art_key = await asyncio.to_thread(
                resolve_active_world_map_art_key, ctx.service, world_id=payload.get("world_id"), role_id=payload.get("role_id")
            )
            if art_key:
                art_data = await asyncio.to_thread(
                    ctx.scene_art_bridge.get_map_art_data_url,
                    art_key,
                    role_id=str(payload.get("role_id") or ""),
                    world_id=str(payload.get("world_id") or ""),
                )
                if isinstance(art_data, dict):
                    image_ref = str(art_data.get("data_url") or "")
        return ok(await ctx.service.analyze_world_map_vision(payload, image_ref=image_ref))
    except ValueError as exc:
        return err(sanitize_user_error(exc), 400)
    except Exception:
        return err("暂时无法识别当前地图。", 503)


@route_handler("world_editor_save")
@_private_media
async def h_world_editor_save(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.save_world_editor_draft(payload))
    except Exception as exc:
        return safe_handler_error("route:world_editor_save", exc, "保存世界草稿失败，请稍后重试。")


@route_handler("world_anchors_update")
async def h_world_anchors_update(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.update_world_anchors(payload))
    except Exception as exc:
        return safe_handler_error("route:world_anchors_update", exc, "更新锚点失败，请稍后重试。")


@route_handler("world_familiarity")
async def h_world_familiarity(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        return ok(await ctx.service.update_world_familiarity(payload))
    except Exception as exc:
        return safe_handler_error("route:world_familiarity", exc, "更新地点熟悉度失败，请稍后重试。")
