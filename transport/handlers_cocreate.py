"""Framework-neutral HTTP handlers for L1/L2/L3 Co-Creation Studio (ZERO aiohttp / quart imports)."""

from __future__ import annotations

import asyncio
from typing import Any

from .http_core import HttpResult, NeutralRequest, RouterContext, err, ok, route_handler


def _req_scope(req: NeutralRequest, body: dict[str, Any] | None = None) -> str:
    values = (req.q("scope"), (body or {}).get("scope"), (body or {}).get("scope_kind"))
    return "private" if all(str(item or "private").strip().lower() == "private" for item in values) else "group"


@route_handler("cocreate_state")
async def _h_cocreate_state(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = _req_scope(req)
    data = await asyncio.to_thread(ctx.service.get_cocreate_overview, scope=scope)
    return ok(data)


@route_handler("cocreate_session")
async def _h_cocreate_session(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下不可开启共创协作会话。", 403)
    try:
        data = await asyncio.to_thread(
            ctx.service.set_cocreate_session_active, active=body.get("active"),
            ttl_seconds=float(body.get("ttl_seconds", 300.0)), role_id=body.get("role_id"),
        )
        return ok(data)
    except (TypeError, ValueError):
        return err("请确认会话开关及有效期。", 400)


@route_handler("cocreate_preview")
async def _h_cocreate_preview(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下不可预览共创改动。", 403)
    domain = str(body.get("domain") or "").strip().lower()
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else body
    try:
        data = await asyncio.to_thread(
            ctx.service.preview_cocreate_ephemeral,
            domain=domain,
            patch=patch,
            actor=str(body.get("actor") or "user"),
        )
        return ok(data)
    except ValueError as exc:
        return err(str(exc), 400)


@route_handler("cocreate_draft")
async def _h_cocreate_draft(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下已拦截所有共创写入与提案。", 403)
    domain = str(body.get("domain") or "").strip().lower()
    patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
    base_rev = body.get("base_rev")
    try:
        data = await asyncio.to_thread(
            ctx.service.submit_cocreate_draft,
            domain=domain,
            patch=patch,
            actor=str(body.get("actor") or "user"),
            base_rev=int(base_rev) if base_rev not in (None, "") else None,
            title=str(body.get("title") or ""),
            narration=str(body.get("narration") or ""),
            user_approved=body.get("user_approved") is True,
            scope=scope,
        )
        if data.get("conflict"):
            return err(str(data.get("message") or "版本冲突"), 409)
        if data.get("blocked"):
            return err(str(data.get("message") or "已拦截"), 403)
        return ok(data)
    except ValueError as exc:
        return err(str(exc), 400)


@route_handler("cocreate_proposals_list")
async def _h_cocreate_proposals_list(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = _req_scope(req)
    status = str(req.query.get("status") or "pending").strip().lower()
    data = await asyncio.to_thread(ctx.service.list_cocreate_proposals, status=status, scope=scope)
    return ok(data)


async def _decide_impl(ctx: RouterContext, req: NeutralRequest, pid: str) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下不可审批共创提案。", 403)
    proposal_id = str(pid or body.get("proposal_id") or "").strip()
    decision = str(body.get("decision") or "").strip().lower()
    exp_rev = body.get("expected_rev")
    try:
        data = await asyncio.to_thread(
            ctx.service.decide_cocreate_proposal,
            proposal_id=proposal_id,
            decision=decision,
            expected_rev=int(exp_rev) if exp_rev not in (None, "") else None,
            role_id=body.get("role_id"), scope=scope,
        )
        if data.get("conflict"):
            return err(str(data.get("message") or "版本冲突"), 409)
        return ok(data)
    except ValueError as exc:
        return err(str(exc), 400)


@route_handler("cocreate_proposal_decide_post")
async def _h_cocreate_proposal_decide_post(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _decide_impl(ctx, req, "")


@route_handler("cocreate_proposal_decide")
async def _h_cocreate_proposal_decide(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    return await _decide_impl(ctx, req, str(req.path_params.get("proposal_id") or ""))


@route_handler("cocreate_ledger")
async def _h_cocreate_ledger(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = _req_scope(req)
    if scope == "group":
        return ok({"ledger": [], "count": 0})
    data = await asyncio.to_thread(ctx.service.list_cocreate_ledger)
    return ok(data)


@route_handler("cocreate_rollback")
async def _h_cocreate_rollback(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下不可回滚共创状态。", 403)
    try:
        target_rev = int(body.get("target_rev") or body.get("rev"))
        data = await asyncio.to_thread(ctx.service.rollback_cocreate_revision, target_rev=target_rev, scope=scope)
        return ok(data)
    except (TypeError, ValueError) as exc:
        return err(str(exc), 400)


@route_handler("cocreate_blueprint_export")
async def _h_cocreate_blueprint_export(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    scope = _req_scope(req)
    if scope == "group":
        return err("群聊模式下不可导出共创蓝图。", 403)
    title = str(req.query.get("title") or "").strip()
    try:
        data = await asyncio.to_thread(
            ctx.service.export_mcbp2_blueprint, title=title, scope=scope, role_id=req.q("role_id"),
            selected=req.q_ids("include") or frozenset(), base_rev=int(req.q("base_rev") or 0),
        )
    except ValueError as exc:
        return err(str(exc), 400)
    if data.get("blocked"):
        return err(str(data.get("message") or "群聊模式下不可导出共创蓝图。"), 403)
    return ok(data)


@route_handler("cocreate_blueprint_import")
async def _h_cocreate_blueprint_import(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return err("群聊模式下不可导入蓝图。", 403)
    code = str(body.get("blueprint") or body.get("code") or "").strip()
    try:
        data = await asyncio.to_thread(
            ctx.service.import_mcbp2_blueprint, code=code, scope=scope,
            role_id=body.get("role_id"), world_id=body.get("world_id"), base_rev=body.get("base_rev"),
            mode=body.get("mode", "copy"), preview=body.get("preview", True),
            preview_hash=body.get("preview_hash", ""), request_id=body.get("request_id", ""),
            profile_name=body.get("profile_name", ""),
        )
        return ok(data)
    except ValueError as exc:
        return err(str(exc), 400)


@route_handler("cocreate_rules_evaluate")
async def _h_cocreate_rules_evaluate(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    body = await req.json()
    scope = _req_scope(req, body)
    if scope == "group":
        return ok({"fired": [], "dry_run": True})
    event_ctx = body.get("event_ctx") if isinstance(body.get("event_ctx"), dict) else {}
    dry_run = bool(body.get("dry_run", True))
    data = await asyncio.to_thread(ctx.service.evaluate_cocreate_rules, event_ctx=event_ctx, dry_run=dry_run)
    return ok(data)


@route_handler("cocreate_guide")
async def _h_cocreate_guide(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
    topic = str(req.query.get("topic") or "overview").strip()
    return ok(ctx.service.get_cocreate_guide(topic))
