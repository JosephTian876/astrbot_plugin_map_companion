"""Co-Creation service mixin bridging CoCreateEngine into MapCompanionService.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any

from ..cocreate_engine import CoCreateEngine, get_topic_guide
from ..cocreate_themes import ALLOWED_PARTICLE_KINDS, ALLOWED_SOUNDSCAPE_TRACKS, ALLOWED_THEME_TOKENS
from ..cocreate_widgets_rules import (
    ALLOWED_ACTIONS,
    ALLOWED_TRIGGERS,
    MAX_RULES_PER_WORLD,
    MAX_WIDGETS_PER_WORLD,
    MIN_RULE_COOLDOWN_MINUTES,
    WIDGET_CATALOG,
)
from ..world_transfer import reviewed_transfer
from .role_scope import role_scoped


class CoCreateServiceMixin:
    """High-level L1/L2/L3 Co-Creation API & unified ``map_room_studio(action="cocreate_draft")`` dispatcher."""

    cocreate: CoCreateEngine

    def _init_cocreate_engine(self) -> None:
        self._blueprint_reviews: dict[str, tuple[str, dict[str, Any]]] = {}
        self.cocreate = CoCreateEngine(
            self.storage,
            broadcast_fn=self._schedule_broadcast,
            record_change_fn=lambda world_id, actor, detail: self.record_room_interaction(
                world_id=world_id,
                kind="cocreate",
                detail=detail,
                actor=actor,
            ),
            config_getter=lambda: self.config,
        )

    def get_cocreate_guide(self, topic: str = "overview") -> dict[str, Any]:
        return get_topic_guide(topic)

    @contextmanager
    def _cocreate_world(self, role_id: str | None, world_id: str | None, *, private: bool = True):
        """Resolve a single active world under the same lock as the revision check and commit."""
        rid = self.resolve_canonical_role_id(role_id or self._scoped_role_id())
        owner = self.private_owner(rid) if private else None
        with self.storage.transaction():
            pos = self.storage.get_presence(rid)
            world = self.storage.get_world(pos.world_id) if pos else None
            if not world or world.role_id != rid or (world_id and world.world_id != world_id):
                raise ValueError("当前角色或世界已切换，请刷新后重试。")
            if private and (not owner or self.private_owner(rid) != owner):
                raise ValueError("窗口身份已变化，请重新确认。")
            yield rid, world

    @role_scoped
    def get_cocreate_overview(
        self,
        *,
        scope: str = "private",
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id, private=scope == "private") as (rid, world):
            is_group = str(scope or "private").strip().lower() == "group"
            cur = self.cocreate.get_state(world.world_id)
            if is_group:
                # Group scope sees only safe public theme/atmosphere; zero private sticky notes/proposals/ledger
                return {
                    "world_id": world.world_id,
                    "rev": cur["rev"],
                    "scope": "group",
                    "session_active": False,
                    "state": {
                        "theme_overlay": cur["state"].get("theme_overlay") or {},
                        "atmosphere": cur["state"].get("atmosphere") or {},
                        "sticky_notes": [],
                        "story_routes": [],
                        "widgets": [],
                        "rules": [],
                    },
                    "proposals": [],
                    "ledger": [],
                    "mcp_enabled": False,
                }
            return {
                "world_id": world.world_id,
                "world_name": world.name,
                "rev": cur["rev"],
                "scope": "private",
                "session_active": self.is_cobuild_session_active(rid, world.world_id),
                "state": cur["state"],
                "proposals": self.cocreate.list_proposals(world.world_id, status="pending"),
                "ledger": self.cocreate.list_ledger(world.world_id, limit=20),
                "widget_catalog": WIDGET_CATALOG,
                "limits": {
                    "max_widgets": MAX_WIDGETS_PER_WORLD,
                    "max_rules": MAX_RULES_PER_WORLD,
                    "min_rule_cooldown_minutes": MIN_RULE_COOLDOWN_MINUTES,
                },
                "allowed_theme_tokens": sorted(ALLOWED_THEME_TOKENS),
                "allowed_particles": sorted(ALLOWED_PARTICLE_KINDS),
                "allowed_soundscape_tracks": sorted(ALLOWED_SOUNDSCAPE_TRACKS),
                "allowed_triggers": sorted(ALLOWED_TRIGGERS),
                "allowed_actions": sorted(ALLOWED_ACTIONS),
                "mcp_enabled": bool(self.config.get("enable_mcp_server", False)),
            }

    @role_scoped
    def set_cocreate_session_active(
        self,
        *,
        active: bool = True,
        ttl_seconds: float = 300.0,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            if type(active) is not bool:
                raise ValueError("请明确开启或结束一起布置。")
            ok_flag = self.mark_cobuild_session_active(
                role_id=rid,
                world_id=world.world_id,
                active=active,
                ttl_seconds=ttl_seconds,
            )
            self.record_room_interaction(
                role_id=rid,
                world_id=world.world_id,
                kind="cobuild_session_start" if active else "cobuild_session_end",
                detail="用户开启了「一起布置」双人实时共创模式" if active else "用户结束了双人实时共创模式",
                actor="user",
            )
            payload = {
                "world_id": world.world_id,
                "active": bool(active),
                "ttl_seconds": float(ttl_seconds) if active else 0.0,
            }
            self._schedule_broadcast("cocreate_session_changed", payload)
            return {"ok": ok_flag, **payload}

    @role_scoped
    def preview_cocreate_ephemeral(
        self,
        *,
        domain: str,
        patch: Mapping[str, Any],
        actor: str = "user",
        role_id: str | None = None,
        world_id: str | None = None,
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            if base_rev is not None and base_rev != self.cocreate.get_state(world.world_id)["rev"]:
                raise ValueError("共创版本已变化，请重新预览。")
            return self.cocreate.preview_ephemeral(world.world_id, domain, patch, actor=actor)

    @role_scoped
    def submit_cocreate_draft(
        self,
        *,
        domain: str,
        patch: Mapping[str, Any],
        actor: str = "bot",
        base_rev: int | None = None,
        title: str = "",
        narration: str = "",
        user_approved: bool = False,
        scope: str = "private",
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            result = self.cocreate.submit_draft(
                world.world_id,
                domain,
                patch,
                actor=actor,
                base_rev=base_rev,
                title=title,
                narration=narration,
                user_approved=actor == "user" and user_approved is True,
                scope=scope,
                active_session=self.is_cobuild_session_active(rid, world.world_id),
            )
            return {**result, "role_id": rid, "world_id": world.world_id}

    @role_scoped
    def list_cocreate_proposals(
        self,
        *,
        proposal_id: str = "",
        status: str = "pending",
        scope: str = "private",
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id, private=scope == "private") as (rid, world):
            if str(scope or "private").strip().lower() == "group":
                return {"proposals": [], "count": 0}
            items = self.cocreate.list_proposals(world.world_id, status=status, proposal_id=proposal_id)
            return {"world_id": world.world_id, "status": status, "proposals": items, "count": len(items)}

    def decide_cocreate_proposal(
        self,
        *,
        proposal_id: str,
        decision: str,
        expected_rev: int | None = None,
        scope: str = "private",
        role_id: str | None = None,
        world_id: str | None = None,
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            if base_rev is not None and expected_rev is not None and base_rev != expected_rev:
                raise ValueError("提案版本不一致。")
            expected_rev = expected_rev if expected_rev is not None else base_rev
            return self.cocreate.decide_proposal(
                proposal_id,
                decision,
                expected_rev=expected_rev,
                scope=scope,
                world_id=world.world_id,
            )

    @role_scoped
    def list_cocreate_ledger(
        self, *, limit: int = 25, role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            items = self.cocreate.list_ledger(world.world_id, limit=limit)
            cur = self.cocreate.get_state(world.world_id)
            return {"world_id": world.world_id, "rev": cur["rev"], "ledger": items, "count": len(items)}

    @role_scoped
    def rollback_cocreate_revision(
        self,
        *,
        target_rev: int,
        scope: str = "private",
        role_id: str | None = None,
        world_id: str | None = None,
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            return self.cocreate.rollback_to_revision(world.world_id, target_rev, scope=scope, base_rev=base_rev)

    @role_scoped
    def export_mcbp2_blueprint(
        self,
        *,
        title: str = "",
        scope: str = "private",
        role_id: str | None = None,
        selected: frozenset[str] = frozenset(),
        base_rev: int | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() == "group":
            return {
                "ok": False,
                "blocked": True,
                "code": "group_scope_blocked",
                "message": "群聊模式下不可导出共创蓝图。",
            }
        with self._cocreate_world(role_id, world_id) as (_, world):
            return self.cocreate.export_mcbp2(
                world.world_id, title=title, selected=selected, base_rev=base_rev,
            )

    @role_scoped
    def import_mcbp2_blueprint(
        self, *, code: str, actor: str = "user", scope: str = "private",
        role_id: str | None = None, world_id: str | None = None, base_rev: int | None = None,
        mode: str = "copy", preview: bool = True, preview_hash: str = "", request_id: str = "",
        profile_name: str = "",
    ) -> dict[str, Any]:
        if actor != "user" and preview is not True:
            raise ValueError("请在地图中预览并确认导入。")
        rid = self._scoped_role_id() or self._primary_role_id()
        presence = self.storage.get_presence(rid)
        wid = world_id or (presence.world_id if presence else "")
        if preview is True and base_rev is None:
            base_rev = self.cocreate.get_state(wid)["rev"]
        return reviewed_transfer(self, {
            "role_id": rid, "world_id": wid, "base_rev": base_rev, "mode": mode, "scope": scope,
            "preview": preview, "preview_hash": preview_hash, "request_id": request_id, "profile_name": profile_name,
        }, blueprint=code)

    @role_scoped
    def evaluate_cocreate_rules(
        self,
        *,
        event_ctx: Mapping[str, Any],
        dry_run: bool = True,
        from_rule_engine: bool = False,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        with self._cocreate_world(role_id, world_id) as (rid, world):
            return self.cocreate.evaluate_world_rules(
                world.world_id,
                event_ctx,
                dry_run=dry_run,
                from_rule_engine=from_rule_engine,
            )

    async def execute_cocreate_action(
        self,
        params: Mapping[str, Any],
        *,
        actor: str = "bot",
        scope: str = "private",
        scene_art_bridge: Any = None,
    ) -> dict[str, Any]:
        """Unified dispatcher backing ``map_room_studio(action="cocreate_draft")`` across AstrBot & external MCP."""
        act = str(params.get("action") or "help").strip().lower()
        dom = str(params.get("domain") or "").strip().lower()
        topic = str(params.get("topic") or dom or "overview").strip().lower()

        if act == "help":
            return self.get_cocreate_guide(topic)

        if act == "state":
            return await asyncio.to_thread(self.get_cocreate_overview, scope=scope)

        if str(scope or "private").strip().lower() == "group":
            return {
                "ok": False,
                "blocked": True,
                "code": "group_scope_blocked",
                "message": "群聊模式下已拦截地图共创/建世界写操作，仅在私聊/主人模式下开放。",
            }

        raw_patch = params.get("patch")
        if raw_patch is None:
            raw_json = str(params.get("patch_json") or "").strip()
            if raw_json:
                try:
                    parsed = json.loads(raw_json)
                    if not isinstance(parsed, dict):
                        return {"ok": False, "message": "patch_json 必须是 JSON 对象。"}
                    raw_patch = parsed
                except Exception as exc:
                    return {"ok": False, "message": f"patch_json 解析失败：{exc}"}
            else:
                raw_patch = {}
        patch = dict(raw_patch) if isinstance(raw_patch, Mapping) else {}

        if act == "list_proposals":
            return await asyncio.to_thread(self.list_cocreate_proposals, status=str(patch.get("status") or "pending"), scope=scope)

        if act == "rollback":
            t_rev = patch.get("target_rev") or patch.get("rev") or params.get("base_rev")
            if t_rev in (None, ""):
                return {"ok": False, "message": "请提供要回滚的 target_rev 版本号。"}
            return await asyncio.to_thread(self.rollback_cocreate_revision, target_rev=int(t_rev), scope=scope)

        if act == "export_blueprint":
            return await asyncio.to_thread(self.export_mcbp2_blueprint, title=str(params.get("title") or patch.get("title") or ""))

        if act == "import_blueprint":
            code = str(patch.get("blueprint") or patch.get("code") or "").strip()
            if not code:
                return {"ok": False, "message": "请提供 MCBP2: 蓝图码。"}
            return await asyncio.to_thread(self.import_mcbp2_blueprint, code=code, actor=actor, scope=scope)

        if act in ("propose", "apply"):
            base_rev = params.get("base_rev")
            return await asyncio.to_thread(
                self.submit_cocreate_draft,
                domain=dom,
                patch=patch,
                actor=actor,
                base_rev=int(base_rev) if base_rev not in (None, "") else None,
                title=str(params.get("title") or ""),
                narration=str(params.get("narration") or ""),
                user_approved=False,
                scope=scope,
            )

        if act == "world_studio":
            # Unified gateway to the 10 low-frequency architect actions without bloating static tool schemas!
            if dom in ("apply_template", "template"):
                res = await self.apply_world_template(
                    {**dict(patch), "template_id": str(patch.get("template_id") or "")}
                )
                return {
                    "ok": True,
                    "world": (res.get("world") or {}).get("name", ""),
                    "places_created": res.get("places_created", 0),
                    "rooms_created": res.get("rooms_created", 0),
                }
            if dom == "create_world":
                res = await self.build_world_from_prompt(patch)
                return {"ok": True, "summary": res.get("summary") or f"已创建新世界「{(res.get('world') or {}).get('name', '')}」"}
            if dom == "indoor_layout":
                res = await self.update_indoor_space(patch, _tool=True)
            elif dom == "design_floorplan":
                res = await self.design_indoor_floorplan(
                    space_name=str(patch.get("space_name") or ""),
                    mode=str(patch.get("mode") or "append"),
                    space_id=patch.get("space_id"),
                    world_id=patch.get("world_id"),
                    base_rev=patch.get("base_rev", params.get("base_rev")),
                    rooms_spec=patch.get("rooms_json") or patch.get("rooms") or "[]",
                    description=str(patch.get("description") or ""),
                    place_id=str(patch.get("place_id") or "").strip() or None,
                    place_name=str(patch.get("place_name") or "").strip() or None,
                    designed_by="character",
                )
            if dom in {"indoor_layout", "design_floorplan"}:
                return {
                    "ok": True, "space_name": res["indoor_space"]["name"], "room_count": res["room_count"],
                    "applied": res["applied"], "preview_only": res["preview_only"], "message": res.get("message", ""),
                    "proposal_id": (res.get("pending_proposal") or {}).get("proposal_id", ""),
                }
            if dom == "add_landmark":
                res = await self.add_landmark(
                    name=str(patch.get("name") or ""),
                    city=str(patch.get("city") or ""),
                    lat=float(patch.get("lat") or 0.0),
                    lng=float(patch.get("lng") or 0.0),
                    category=str(patch.get("category") or "landmark"),
                    description=str(patch.get("description") or ""),
                )
                return {"ok": True, "place": res["place"]}
            if dom == "manage_place_or_route":
                sub_act = str(patch.get("action") or "").strip().lower()
                if sub_act == "delete_place":
                    return {"ok": True, **(await asyncio.to_thread(self.delete_place, patch))}
                if sub_act == "upsert_edge":
                    return {"ok": True, **(await asyncio.to_thread(self.upsert_edge, patch))}
                return {"ok": True, **(await asyncio.to_thread(self.upsert_place, patch))}
            if dom == "plan_itinerary":
                if bool(patch.get("clear_only", False)):
                    return {"ok": True, **(await asyncio.to_thread(self.cancel_itinerary, {}))}
                legs = patch.get("legs_json", patch.get("legs", "[]"))
                target = {k: patch[k] for k in ("role_id", "world_id", "request_id", "plan_revision") if k in patch}
                body = {"action": "suggest"} if legs in (None, "", "[]", []) else {"legs": legs, "source": "llm_tool"}
                return {"ok": True, **(await self.plan_itinerary({**target, **body}))}
            if dom == "wishlist":
                return await asyncio.to_thread(self.manage_wishlist, {**patch, "added_by": "role", "scope": scope})
            if dom == "illustrated_map" and scene_art_bridge is not None:
                tgt = str(patch.get("target") or "indoor").strip().lower()
                if tgt == "vector":
                    return await scene_art_bridge.generate_illustrated_vector_map(style_hint=str(patch.get("style_hint") or ""))
                return await scene_art_bridge.generate_illustrated_floorplan(style_hint=str(patch.get("style_hint") or ""))
            if dom == "scene_art" and scene_art_bridge is not None:
                rid, _, _, place = await asyncio.to_thread(self.resolve_active_context)
                return await scene_art_bridge.generate_scene_art(
                    role_id=rid,
                    place_id=place.place_id,
                    force=True,
                    pin_to_place=bool(patch.get("pin_to_place", True)),
                    custom_note=str(patch.get("custom_note") or ""),
                    caption=str(patch.get("caption") or ""),
                    prompt_mode=str(patch.get("prompt_mode") or "blend_scene"),
                    negative_prompt=str(patch.get("negative_prompt") or ""),
                    nai_model_override=str(patch.get("nai_model_override") or ""),
                    scope_kind=scope,
                )
            return {"ok": False, "message": f"未知的 world_studio 领域：{dom}，请先调 action='help' 查看配方。"}

        return {"ok": False, "message": f"不支持的 action：{act}（可选 help/state/propose/rollback/list_proposals/export_blueprint/import_blueprint/world_studio）"}
