"""Route handlers for living companionship features (M3, Laya hook, and Upgrades #1-#5).

Zero aiohttp / quart imports — pure NeutralRequest -> HttpResult handlers using ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .http_core import (
    HttpResult,
    NeutralRequest,
    RouterContext,
    effective_request_scope,
    empty,
    err,
    ok,
    route_handler,
    safe_handler_error,
    sanitize_user_error,
)


def _scope(req: NeutralRequest) -> str:
    return effective_request_scope(req)


def _user_id(req: NeutralRequest) -> str | None:
    uid = str(req.q("user_id") or "").strip()
    return uid or None


# --------------------------------------------------------------- M3: Legacy Footprint Recovery
@route_handler("legacy_footprints_status")
async def legacy_footprints_status(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await asyncio.to_thread(
            ctx.service.get_legacy_footprints_status,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:legacy_footprints_status", exc, "读取历史足迹状态失败，请稍后重试。")


@route_handler("legacy_footprints_claim")
async def legacy_footprints_claim(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            payload = {}
        eff_scope = effective_request_scope(req, payload=payload)
        if eff_scope != "private":
            return err("仅限私聊主人窗口认领历史足迹。", 403)
        res = await asyncio.to_thread(
            ctx.service.claim_legacy_footprints,
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            scope="private",
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "当前窗口无权认领历史足迹。"), 403)
    except Exception as exc:
        return safe_handler_error("route:legacy_footprints_claim", exc, "认领历史足迹失败，请稍后重试。")


# --------------------------------------------------------------- Laya Control Center Hook
@route_handler("laya_gate_status")
async def laya_gate_status(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        if effective_request_scope(req) != "private":
            return err("仅私聊窗口可读取绘景门控与配额状态。", 403, strict=True)
        res = await asyncio.to_thread(
            ctx.service.laya_gate_status_snapshot,
            role_id=req.q("role_id") or None,
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:laya_gate_status", exc, "读取绘景门控状态失败，请稍后重试。")


@route_handler("laya_gate_update")
async def laya_gate_update(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            return err("请求体必须为 JSON 对象。", 400)
        if effective_request_scope(req, payload=payload) != "private":
            return err("仅私聊窗口可修改绘景门控配置。", 403)
        res = await ctx.service.update_laya_gate_settings(payload)
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:laya_gate_update", exc, "更新绘景门控配置失败，请稍后重试。")


# --------------------------------------------------------------- #1: Atmospheric Window & 3 Micro-Interactions
@route_handler("window_now")
async def window_now(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await ctx.service.get_atmospheric_window(
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
            user_id=_user_id(req),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:window_now", exc, "读取此刻氛围小窗失败，请稍后重试。")


@route_handler("window_interact")
async def window_interact(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            return err("请求体必须为 JSON 对象。", 400)
        eff_scope = effective_request_scope(req, payload=payload)
        if eff_scope != "private":
            return err("仅私聊窗口可以进行小窗微互动。", 403)
        res = await ctx.service.perform_window_interaction(
            action=str(payload.get("action") or "").strip(),
            note=str(payload.get("note") or ""),
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            scope="private",
            user_id=str(payload.get("user_id") or _user_id(req) or "").strip() or None,
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "仅私聊窗口可以进行小窗微互动。"), 403)
    except Exception as exc:
        return safe_handler_error("route:window_interact", exc, "发送小窗微互动失败，请稍后重试。")


# --------------------------------------------------------------- #2: Step-Unlocked Tour Fog
@route_handler("steps_fog_progress")
async def steps_fog_progress(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await asyncio.to_thread(
            ctx.service.get_step_fog_progress,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:steps_fog_progress", exc, "读取步数迷雾进度失败，请稍后重试。")


@route_handler("steps_sync")
async def steps_sync(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            return err("请求体必须为 JSON 对象。", 400)
        eff_scope = effective_request_scope(req, payload=payload)
        if eff_scope != "private":
            return err("仅私聊主人窗口可以同步步数。", 403)
        raw_daily = payload.get("daily_steps", payload.get("steps"))
        raw_cum = payload.get("cumulative_steps")
        if raw_daily is None and raw_cum is None:
            return err("请提供 daily_steps 或 cumulative_steps。", 400)
        try:
            daily_val = int(round(float(raw_daily))) if raw_daily is not None else None
            cum_val = int(round(float(raw_cum))) if raw_cum is not None else None
        except (TypeError, ValueError):
            return err("步数参数格式无效。", 400)
        res = await asyncio.to_thread(
            ctx.service.sync_health_steps,
            daily_steps=daily_val,
            cumulative_steps=cum_val,
            date_key=str(payload.get("date") or payload.get("date_key") or "").strip(),
            source=str(payload.get("source") or "health_connect").strip(),
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            scope="private",
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "仅私聊主人窗口可以同步步数。"), 403)
    except Exception as exc:
        return safe_handler_error("route:steps_sync", exc, "同步步数进度失败，请稍后重试。")


# --------------------------------------------------------------- #3: Dual-City Real Resonance
@route_handler("dual_city_resonance")
async def dual_city_resonance(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await asyncio.to_thread(
            ctx.service.get_dual_city_resonance,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:dual_city_resonance", exc, "读取双城共鸣状态失败，请稍后重试。")


# --------------------------------------------------------------- #4: Audio Postcard Wall & 4x2 Polaroid Widget API
@route_handler("postcards_feed")
async def postcards_feed(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        try:
            limit = int(req.q("limit") or 24)
            offset = int(req.q("offset") or 0)
        except (TypeError, ValueError):
            return err("分页参数无效。", 400)
        widget = str(req.q("widget") or "").strip().lower() in ("1", "true", "yes")
        res = await asyncio.to_thread(
            ctx.service.get_postcard_feed,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
            limit=limit,
            offset=offset,
            widget=widget,
        )
        etag = str(res.get("etag") or "")
        if etag and not req.is_dashboard and req.if_none_match(etag):
            return empty(304, headers={"ETag": etag, "Cache-Control": "private, no-cache"})
        result = ok(res)
        if etag:
            result.headers["ETag"] = etag
            result.headers["Cache-Control"] = "private, no-cache"
        return result
    except Exception as exc:
        return safe_handler_error("route:postcards_feed", exc, "读取明信片墙失败，请稍后重试。")


@route_handler("postcards_widget")
async def postcards_widget(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    """Compact ETag-cached 4x2 Polaroid widget endpoint for Android & desktop widgets."""
    try:
        res = await asyncio.to_thread(
            ctx.service.get_postcard_feed,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
            limit=3,
            offset=0,
            widget=True,
        )
        etag = str(res.get("etag") or "")
        if etag and not req.is_dashboard and req.if_none_match(etag):
            return empty(304, headers={"ETag": etag, "Cache-Control": "private, no-cache"})
        payload: dict[str, Any] = {
            "role_id": res.get("role_id", ""),
            "role_name": res.get("role_name", ""),
            "world_id": res.get("world_id", ""),
            "world_name": res.get("world_name", ""),
            "card": res.get("featured_widget_card"),
            "recent_cards": res.get("items", []),
            "total": res.get("total", 0),
            "unclaimed_legacy_count": res.get("unclaimed_legacy_count", 0),
            "etag": etag,
        }
        result = ok(payload)
        if etag:
            result.headers["ETag"] = etag
            result.headers["Cache-Control"] = "private, no-cache"
        return result
    except Exception as exc:
        return safe_handler_error("route:postcards_widget", exc, "读取拍立得微件数据失败，请稍后重试。")


@route_handler("postcards_voice_note")
async def postcards_voice_note(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            return err("请求体必须为 JSON 对象。", 400)
        eff_scope = effective_request_scope(req, payload=payload)
        if eff_scope != "private":
            return err("仅私聊窗口可以给明信片添加语音便签。", 403)
        res = await asyncio.to_thread(
            ctx.service.attach_postcard_voice_note,
            postcard_id=str(payload.get("postcard_id") or "").strip(),
            voice_text=str(payload.get("voice_text") or ""),
            voice_note_url=str(payload.get("voice_note_url") or ""),
            voice_duration_sec=float(payload.get("voice_duration_sec") or 0.0),
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            scope="private",
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "仅私聊窗口可以给明信片添加语音便签。"), 403)
    except Exception as exc:
        return safe_handler_error("route:postcards_voice_note", exc, "保存语音便签失败，请稍后重试。")


# --------------------------------------------------------------- #5: 3-5 Day Micro-Story Arcs
@route_handler("story_arc_get")
async def story_arc_get(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        res = await asyncio.to_thread(
            ctx.service.get_story_arc,
            role_id=req.q("role_id") or None,
            world_id=req.q("world_id") or None,
            scope=_scope(req),
        )
        return ok(res)
    except Exception as exc:
        return safe_handler_error("route:story_arc_get", exc, "读取微剧情弧失败，请稍后重试。")


@route_handler("story_arc_advance")
async def story_arc_advance(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    try:
        payload = await req.json()
        if not isinstance(payload, dict):
            payload = {}
        eff_scope = effective_request_scope(req, payload=payload)
        if eff_scope != "private":
            return err("仅私聊窗口可以推进微剧情弧。", 403)
        res = await ctx.service.advance_story_arc(
            role_id=payload.get("role_id") or req.q("role_id") or None,
            world_id=payload.get("world_id") or req.q("world_id") or None,
            start_new=bool(payload.get("start_new", False)),
            scope="private",
        )
        return ok(res)
    except PermissionError as exc:
        return err(sanitize_user_error(exc, "仅私聊窗口可以推进微剧情弧。"), 403)
    except Exception as exc:
        return safe_handler_error("route:story_arc_advance", exc, "推进微剧情弧失败，请稍后重试。")
