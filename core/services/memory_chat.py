"""Memory & chat domain: memory capsules, geo memory bridge, scene chat & ambient context writer.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .. import diagnostics
from ..chat_receipts import ChatOperation
from ..place_requests import PlaceRequest
from ..memory_recall import normalize_capsule, rank_capsules
from ..public_scope import public_world, public_place, public_snapshot
from ..world_context_writer import (
    STANDALONE_SPATIAL_GUIDANCE,
    build_world_live_context,
    format_standalone_live_block,
    format_standalone_llm_context,
)
from ..sleep_sync import is_ambient_slice_fresh
from ..weather_service import get_local_time_info
from ..world_models import (
    MOOD_LABELS,
    PlaceMemory,
    PlaceNode,
    SceneMessage,
    SceneSnapshot,
    WeatherInfo,
    World,
    new_id,
    utc_now_iso,
)
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped


class MemoryChatService(MapServiceBase):
    """Memory & chat domain: memory capsules, geo memory bridge, scene chat & ambient context writer."""

    # --------------------------------------- Live Location Memory Capsules (v2.4.1)
    @role_scoped
    async def get_scene_memories(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        place_id: str | None = None,
        room_id: str | None = None,
        furniture: str = "",
        furniture_id: str = "",
        limit: int = 8,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Query live bidirectional location memory capsules (strictly private scope only)."""
        norm_scope = (scope or "private").strip().lower() or "private"
        if norm_scope != "private":
            return {
                "memories": [],
                "total": 0,
                "connected": False,
                "place_id": "",
                "place_name": "",
                "city": "",
                "room_name": "",
                "furniture": "",
            }

        eff_uid = str(user_id or current_scope()[0] or "").strip()[:64]

        def _resolve_mem_target_sync():
            r_id, w, pres, cur_pl = self.resolve_active_context(role_id, world_id, auto_advance_commute=False)
            t_place = cur_pl
            if place_id:
                found = self.storage.get_place(w.world_id, str(place_id).strip())
                if found is None:
                    raise ValueError("目标地点已变更，请刷新后重新选择。")
                t_place = found
            in_sp = self._resolve_indoor_for_place(w.world_id, t_place)
            return r_id, w, pres, cur_pl, t_place, in_sp

        rid, world, presence, current_place, target_place, indoor_space = await asyncio.to_thread(_resolve_mem_target_sync)

        resolved_city = str(
            target_place.city
            or (world.default_city.get("name") if isinstance(world.default_city, dict) else "")
            or ""
        ).strip()

        resolved_room_name = ""
        clean_room_id = str(room_id or "").strip()
        if not clean_room_id and target_place.place_id == current_place.place_id:
            clean_room_id = str(presence.room_id or "").strip()
        if indoor_space is not None and clean_room_id:
            for rm in indoor_space.rooms:
                if rm.room_id == clean_room_id or rm.name == clean_room_id:
                    resolved_room_name = rm.name
                    clean_room_id = rm.room_id
                    break
        if not resolved_room_name:
            clean_room_id = ""

        clean_furniture = str(furniture or "").strip()[:60]
        bounded_limit = max(1, min(30, int(limit or 8)))

        target = {
            "room_id": clean_room_id,
            "room_name": resolved_room_name,
            "furniture_id": str(furniture_id or "").strip()[:120],
            "furniture_name": clean_furniture,
            "limit": bounded_limit,
        }
        capsules: list[dict[str, Any]] = []
        querier = self._location_memory_querier
        if callable(querier):
            try:
                result = self._call_memory_hook(querier, {
                    "place_name": target_place.name, "city": resolved_city, **target,
                    "role_id": rid, "world_id": world.world_id, "place_id": target_place.place_id,
                    "scope_kind": norm_scope, "user_id": eff_uid,
                })
                res = await result if inspect.isawaitable(result) else result
                if isinstance(res, list):
                    capsules = [dict(item) for item in res if isinstance(item, Mapping)]
            except Exception as exc:
                diagnostics.logger.debug("Location memory querier fallback: %s", type(exc).__name__)
        if not capsules:
            memories = await asyncio.to_thread(
                self.storage.list_place_memories, world.world_id, place_id=target_place.place_id,
                include_private=True, limit=max(16, bounded_limit * 2), role_id=rid,
                room_id=clean_room_id, room_name=resolved_room_name,
                furniture_id=target["furniture_id"], furniture=clean_furniture,
            )
            for memory in memories:
                row = normalize_capsule(
                    memory.to_dict(), source="local", fallback_place_name=target_place.name,
                    fallback_city=resolved_city,
                )
                if row:
                    capsules.append(row)
            capsules = rank_capsules(capsules, **target)

        return {
            "memories": capsules[:bounded_limit],
            "total": len(capsules[:bounded_limit]),
            "connected": bool(self._memory_connected_fn()),
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "city": resolved_city,
            "room_name": resolved_room_name,
            "room_id": clean_room_id,
            "furniture": clean_furniture,
            "furniture_id": target["furniture_id"],
        }

    @staticmethod
    def _normalize_quick_chat_context(payload: Mapping[str, Any], *, place: PlaceNode) -> dict[str, Any]:
        """Extract clean structured context for landmark / streetview / memory-capsule quick chat."""
        raw_ctx = payload.get("context")
        ctx: dict[str, Any] = dict(raw_ctx) if isinstance(raw_ctx, Mapping) else {}
        surface = str(ctx.get("surface") or payload.get("surface") or "").strip().lower()[:32]
        if surface not in ("landmark", "streetview", "memory_capsule", "scene"):
            surface = "scene"
        out: dict[str, Any] = {"surface": surface}
        landmark_id = str(ctx.get("landmark_id") or payload.get("landmark_id") or payload.get("place_id") or place.place_id).strip()[:120]
        landmark_name = str(ctx.get("landmark_name") or ctx.get("place_name") or place.name).strip()[:80]
        if landmark_id:
            out["landmark_id"] = landmark_id
        if landmark_name:
            out["landmark_name"] = landmark_name
        city = str(ctx.get("city") or place.city or "").strip()[:60]
        if city:
            out["city"] = city
        for num_key in ("lat", "lng", "heading", "pitch", "fov"):
            val = ctx.get(num_key)
            if val is not None and val != "":
                try:
                    fval = float(val)
                    if fval == fval:
                        out[num_key] = round(fval, 5 if num_key in ("lat", "lng") else 1)
                except (TypeError, ValueError):
                    pass
        for str_key, limit in (
            ("capsule_id", 120),
            ("title", 80),
            ("snippet", 240),
            ("room_name", 60),
            ("provider", 48),
            ("summary", 180),
        ):
            sval = str(ctx.get(str_key) or "").strip()
            if sval:
                out[str_key] = sval[:limit]
        return out

    @staticmethod
    def _build_scene_chat_llm_prompts(
        *,
        world: World,
        place: PlaceNode,
        snapshot: SceneSnapshot,
        user_text: str,
        context: Mapping[str, Any],
        is_group: bool,
    ) -> tuple[str, str]:
        loc = f"{place.name}（{snapshot.room_name}）" if snapshot.room_name else place.name
        w_cond = str(snapshot.weather.get("condition") or "")
        w_temp = snapshot.weather.get("temperature_c")
        weather_desc = f"{w_cond} {round(float(w_temp))}°C" if (w_cond and isinstance(w_temp, (int, float))) else w_cond
        surface = str(context.get("surface") or "scene")
        ctx_bits: list[str] = []
        if surface == "streetview":
            heading = context.get("heading")
            pitch = context.get("pitch")
            sv_loc = context.get("landmark_name") or place.name
            angle = f"朝向 {heading}°" if heading is not None else ""
            if pitch is not None:
                angle = f"{angle}、俯仰 {pitch}°" if angle else f"俯仰 {pitch}°"
            ctx_bits.append(f"互动位置：360° 街景（{sv_loc}{'，' + angle if angle else ''}）")
        elif surface == "memory_capsule":
            cap_title = context.get("title") or "回忆胶囊"
            cap_snip = context.get("snippet") or ""
            ctx_bits.append(f"互动回忆胶囊：{cap_title}{(' — ' + cap_snip) if cap_snip else ''}")
        elif surface == "landmark":
            lm_name = context.get("landmark_name") or place.name
            lm_sum = context.get("summary") or place.summary
            ctx_bits.append(f"互动地标：{lm_name}{('（' + lm_sum[:80] + '）') if lm_sum else ''}")
        scope_note = "当前为群聊公开模式，严禁提及任何私密定位或个人隐私。" if is_group else "当前为私聊陪伴模式。"
        sys_prompt = (
            f"你是陪伴地图中的角色「{world.role_name}」。请以自然、真诚的口吻简短回复（1-3句），"
            f"紧密结合当前场景与互动焦点，不要复读提示词。{scope_note}\n"
            f"当前地点：{place.city or ''}{loc}；当地时刻：{snapshot.local_time_label[:5] or '此刻'}；"
            f"天气：{weather_desc or '舒适'}；当前状态：{snapshot.activity or snapshot.status}。\n"
            + ("\n".join(ctx_bits) if ctx_bits else "")
        ).strip()
        return sys_prompt, user_text

    @role_scoped
    async def scene_chat(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request_id = str(payload.get("request_id") or "").strip()
        owner = self.private_owner(payload.get("role_id"))
        if not request_id or self._normalize_scope(payload) != "private":
            return await self._scene_chat(payload, "", owner)
        if len(request_id) > 128:
            raise ValueError("请求编号过长。")
        # Serialize only retries of this operation, never unrelated chats or different windows.
        key = (asyncio.get_running_loop(), owner, request_id)
        lock = self._chat_operations.setdefault(key, asyncio.Lock())
        async with lock:
            return await self._scene_chat(payload, request_id, owner)

    async def _scene_chat(self, payload: Mapping[str, Any], request_id: str, owner: str | None) -> dict[str, Any]:
        scope = self._normalize_scope(payload)
        is_group = scope == "group"
        text = str(payload.get("text") or "").strip()
        if not text:
            raise ValueError("text is required")

        def _resolve_chat_target_sync():
            _, w, pres, cur_pl = self.resolve_active_context(
                payload.get("role_id"), payload.get("world_id"), auto_advance_commute=False,
            )
            pl = cur_pl
            req_place_id = payload.get("place_id") or payload.get("landmark_id")
            if not req_place_id and isinstance(payload.get("context"), Mapping):
                req_place_id = payload["context"].get("landmark_id") or payload["context"].get("place_id")
            if req_place_id:
                found = self.storage.get_place(w.world_id, str(req_place_id))
                if found is None or (is_group and found.kind == "wishlist"):
                    raise ValueError("该地标不可用，请重新选择。")
                pl = found
            if is_group:
                pres, pl, _ = self._sanitize_group_context(w, pres, pl)
            return w, pres, pl

        world, presence, place = await asyncio.to_thread(_resolve_chat_target_sync)

        mode = str(payload.get("mode") or "scene").strip()[:32] or "scene"
        sync_to_qq = payload.get("sync_to_qq") is True and not is_group
        norm_context = {"surface": "scene"} if is_group else self._normalize_quick_chat_context(payload, place=place)
        snapshot_before = await self._build_snapshot_async(
            world=world, presence=presence, place=place, scope_kind=scope
        )
        local_hhmm = snapshot_before.local_time_label[:5] if snapshot_before.local_time_label else utc_now_iso()[11:16]
        visibility = "public" if is_group else "private_pair"
        if not is_group and (not owner or self.private_owner(world.role_id) != owner):
            raise ValueError("会话不可用，请重新连接。")
        operation = None
        if request_id:
            operation = ChatOperation.create(
                owner, world.role_id, world.world_id, place.place_id, request_id,
                [text, mode, sync_to_qq, norm_context, payload.get("reply_text_override"), payload.get("mood_override")],
            )
            earlier = await asyncio.to_thread(operation.reserve, self.storage)
            if earlier is not None:
                return {**earlier, "context": norm_context, "scene_snapshot": snapshot_before.to_dict()}

        user_msg = SceneMessage(
            id=new_id("msg"),
            role_id=world.role_id,
            world_id=world.world_id,
            place_id=place.place_id,
            sender="user",
            name="群友" if is_group else "你",
            text=text,
            timestamp=local_hhmm,
            mode=mode,
            visibility=visibility,
        )

        request_id = request_id or user_msg.id
        reply_text = ""
        next_mood = ""
        reply_source = ""
        synced_to_qq = False
        history_recorded = False
        delivery_status = "not_requested" if not sync_to_qq else "unknown"
        refused = False

        if not is_group:
            override_raw = str(payload.get("reply_text_override") or "").strip()
            if override_raw:
                reply_text = override_raw
                next_mood = str(payload.get("mood_override") or "").strip()
                reply_source = "override"

        # Uniformly route BOTH private and group scopes through scene_chat_handler
        # (group snapshot_dict is already privacy-sanitized and sync_to_qq is forced False).
        if not reply_text and callable(self._scene_chat_handler):
            try:
                handler_payload = {} if is_group else dict(payload)
                handler_payload.setdefault("role_id", world.role_id)
                handler_payload.setdefault("world_id", world.world_id)
                handler_payload["place_id"] = place.place_id
                handler_payload["request_id"] = request_id
                handler_payload["text"] = text
                handler_payload["mode"] = mode
                handler_payload["scope"] = scope
                handler_payload["sync_to_qq"] = sync_to_qq
                handler_payload["context"] = norm_context
                if norm_context.get("landmark_name"):
                    handler_payload["landmark_name"] = norm_context["landmark_name"]
                if norm_context.get("room_name"):
                    handler_payload["room_name"] = norm_context["room_name"]
                if norm_context.get("surface") == "streetview":
                    sv_payload = {
                        k: v
                        for k, v in (
                            ("location", norm_context.get("landmark_name") or place.name),
                            ("heading", norm_context.get("heading")),
                            ("pitch", norm_context.get("pitch")),
                            ("fov", norm_context.get("fov")),
                        )
                        if v is not None and v != ""
                    }
                    if sv_payload:
                        handler_payload["streetview"] = sv_payload
                elif norm_context.get("surface") == "memory_capsule":
                    if norm_context.get("snippet"):
                        handler_payload["memory_snippet"] = norm_context["snippet"]
                    if norm_context.get("title"):
                        handler_payload["capsule_title"] = norm_context["title"]
                    if norm_context.get("capsule_id"):
                        handler_payload["capsule_id"] = norm_context["capsule_id"]
                if is_group:
                    handler_payload.pop("reply_text_override", None)
                    handler_payload.pop("mood_override", None)
                snapshot_dict = public_snapshot(snapshot_before.to_dict()) if is_group else snapshot_before.to_dict()
                sig = inspect.signature(self._scene_chat_handler)
                params = list(sig.parameters.values())
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
                pos_params = [
                    p for p in params
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if not accepts_var_kw and len(pos_params) == 2:
                    ext_res = self._scene_chat_handler(handler_payload, snapshot_dict)
                else:
                    ext_res = self._scene_chat_handler(
                        payload=handler_payload,
                        scene_snapshot=snapshot_dict,
                        role_id=world.role_id,
                        world=public_world(world.to_dict()) if is_group else world.to_dict(),
                        place=public_place(place.to_dict()) if is_group else place.to_dict(),
                        presence=(
                            self._sanitize_presence_for_group(presence.to_dict())
                            if is_group
                            else presence.to_dict()
                        ),
                        user_text=text,
                        mode=mode,
                        scope=scope,
                        sync_to_qq=sync_to_qq,
                        context=norm_context,
                    )
                if asyncio.iscoroutine(ext_res) or hasattr(ext_res, "__await__"):
                    ext_res = await ext_res
                if isinstance(ext_res, Mapping):
                    refused = ext_res.get("ok") is False
                    if not refused:
                        reply_text = str(ext_res.get("reply") or ext_res.get("text") or "").strip()
                        next_mood = str(ext_res.get("mood") or "").strip()
                        if reply_text:
                            reply_source = "scene_chat_bridge"
                            history_recorded = ext_res.get("history_recorded") is True and not is_group
                            synced_to_qq = sync_to_qq and (ext_res.get("delivered") is True or ext_res.get("synced_to_qq") is True)
                            if sync_to_qq:
                                delivery_status = "delivered" if synced_to_qq else str(ext_res.get("delivery_status") or "unknown")
                elif isinstance(ext_res, str) and ext_res.strip():
                    reply_text = ext_res.strip()
                    reply_source = "scene_chat_bridge"
            except Exception as exc:
                diagnostics.logger.debug("Optional scene_chat_handler unavailable: %s", type(exc).__name__)

        # Fallback to real configured AstrBot LLM when scene_chat_handler did not answer.
        if not reply_text and not refused and callable(self._llm_callable):
            try:
                sys_p, usr_p = self._build_scene_chat_llm_prompts(
                    world=world,
                    place=place,
                    snapshot=snapshot_before,
                    user_text=text,
                    context=norm_context,
                    is_group=is_group,
                )
                llm_raw = await asyncio.wait_for(self._llm_callable(sys_p, usr_p), timeout=45.0)
                cleaned = str(llm_raw or "").strip()
                if cleaned:
                    reply_text = cleaned[:600]
                    reply_source = "llm"
            except Exception as exc:
                diagnostics.logger.debug("Optional scene_chat LLM call failed: %s", type(exc).__name__)

        # Honest unavailable state: NEVER fabricate keyword canned persona dialogue!
        if not reply_text:
            return {
                "request_id": request_id,
                "ok": False,
                "status": "unavailable",
                "reason": "chat_bridge_rejected" if refused else "chat_bridge_unavailable",
                "message": "当前会话未获授权或对话未完成。" if refused else "当前未连接角色对话通道，请检查对话模型或陪伴插件。",
                "sync_to_qq": False,
                "synced_to_qq": False,
                "memory_synced": False,
                "context": norm_context,
                "user_message": user_msg.to_dict(),
                "reply_message": None,
                "scene_snapshot": public_snapshot(snapshot_before.to_dict()) if is_group else snapshot_before.to_dict(),
            }

        reply_msg = SceneMessage(
            id=new_id("msg"),
            role_id=world.role_id,
            world_id=world.world_id,
            place_id=place.place_id,
            sender="role",
            name=world.role_name,
            text=reply_text,
            timestamp=local_hhmm,
            mode=mode,
            visibility=visibility,
        )

        def _commit_chat_reply_sync():
            with self.storage.transaction():
                if not is_group and self.private_owner(world.role_id) != owner:
                    raise ValueError("会话已切换，请刷新。")
                current = self.storage.get_presence(world.role_id)
                same_place = bool(
                    current and current.world_id == world.world_id and current.current_place_id == place.place_id
                )
                if not is_group and self.storage.get_place(world.world_id, place.place_id):
                    self.storage.add_scene_message(user_msg)
                    self.storage.add_scene_message(reply_msg)
                    if operation:
                        operation.finish(
                            self.storage, user_msg.id, reply_msg.id,
                            source=reply_source, history_recorded=history_recorded,
                            delivery_status=delivery_status, delivered=synced_to_qq,
                            synced_to_qq=synced_to_qq, sync_to_qq=sync_to_qq,
                        )
                    # A reply belongs to this conversation, never to the global status line.
                    if same_place and next_mood and current == presence and next_mood != current.mood:
                        current = self.storage.upsert_presence(replace(
                            current, mood=next_mood, mood_label=MOOD_LABELS.get(next_mood, "平静"),
                            updated_at=utc_now_iso(),
                        ))
            if not same_place:
                return snapshot_before, False
            return self._build_snapshot_sync(
                world=world, presence=current, place=place,
                weather=WeatherInfo.from_dict(snapshot_before.weather), scope_kind=scope,
            ), True

        snapshot_after, still_here = await asyncio.to_thread(_commit_chat_reply_sync)
        if not is_group and self.private_owner(world.role_id) != owner:
            raise ValueError("会话已切换，请刷新。")

        memory_status = "not_requested"
        if not is_group and (mode == "quick_chat" or norm_context.get("surface") != "scene"):
            try:
                cap_title = f"{norm_context.get('landmark_name') or place.name} · 地图随聊"
                cap_body = f"你：{text[:240]}\n{world.role_name}：{reply_text[:360]}"
                emit_res = self.emit_memory_capsule(
                    role_id=world.role_id,
                    world_id=world.world_id,
                    place=place,
                    event_kind="quick_chat",
                    title=cap_title,
                    content=cap_body,
                    co_present=bool(snapshot_after.co_present),
                    user_id=str(payload.get("user_id") or current_scope()[0] or "").strip()[:64],
                    scope=scope,
                    visibility="private_pair",
                    extra_meta={
                        "quick_chat_surface": norm_context.get("surface", "scene"),
                        "event_id": reply_msg.id,
                        "idempotency_key": f"map_chat:{world.world_id}:{request_id if operation else reply_msg.id}",
                        "sync_to_qq": sync_to_qq,
                        **{
                            k: v
                            for k, v in norm_context.items()
                            if k in ("landmark_id", "capsule_id", "heading", "pitch")
                        },
                    },
                )
                memory_status = self._memory_status(emit_res)
                if operation:
                    pending = getattr(emit_res, "completion", None)
                    if pending is not None and not pending.done():
                        async def save_receipt():
                            try:
                                await asyncio.shield(pending)
                                await asyncio.to_thread(operation.memory_status, self.storage, self._memory_status(emit_res))
                            except Exception as exc:
                                diagnostics.logger.warning("Memory receipt unavailable: %s", type(exc).__name__)

                        self._track_bg_task(asyncio.create_task(save_receipt()))
                    else:
                        await asyncio.to_thread(operation.memory_status, self.storage, memory_status)
            except Exception as exc:
                memory_status = "unknown"
                diagnostics.logger.debug("Silent quick-chat memory sync skipped: %s", type(exc).__name__)

        # Never resubmit an ambiguous delivery through a second adapter.
        if not is_group and still_here:
            self._schedule_broadcast(
                "scene_update",
                {"scene_snapshot": snapshot_after.to_dict(), "reply_message": reply_msg.to_dict(),
                 "world_id": world.world_id, "role_id": world.role_id},
            )
        return {
            "ok": True,
            "status": "ok",
            "request_id": request_id,
            "deduplicated": False,
            "source": reply_source,
            "sync_to_qq": sync_to_qq,
            "synced_to_qq": synced_to_qq,
            "delivered": synced_to_qq,
            "delivery_status": delivery_status,
            "history_recorded": history_recorded,
            "active_scene": still_here,
            "memory_synced": memory_status in ("recorded", "deduplicated"),
            "memory_status": memory_status,
            "context": norm_context,
            "user_message": user_msg.to_dict(),
            "reply_message": reply_msg.to_dict(),
            "scene_snapshot": public_snapshot(snapshot_after.to_dict()) if is_group else snapshot_after.to_dict(),
        }

    @staticmethod
    def _memory_status(receipt: Mapping[str, Any]) -> str:
        if receipt.get("queued"):
            return "queued"
        if receipt.get("memory_id") and receipt.get("emitted") is True:
            return "deduplicated" if receipt.get("status") == "deduplicated" else "recorded"
        if receipt.get("reason") in ("standalone", "bridge_disabled"):
            return "local"
        return "rejected" if receipt.get("status") == "rejected" else "unknown"

    async def attach_arrival_photo(
        self, *, log_id: str, role_id: str, world_id: str, place: PlaceNode,
        art_key: str, cache_key: str, photo_url: str, album_entry_id: str,
    ) -> str:
        """Attach immutable artwork to exactly one confirmed arrival without changing its prose."""
        receipts = self.journey_receipts
        updater = self._memory_updater
        receipt = await asyncio.to_thread(receipts.resolve, log_id, role_id, world_id, place.place_id)
        if not receipt or not callable(updater) or not self.config.get("enable_companion_bridge", True):
            return "unavailable"
        if not receipt["memory_id"]:
            return receipt["memory_status"]
        if receipt["art_key"] == art_key:
            return receipt["photo_status"]
        if not await asyncio.to_thread(receipts.claim_image, receipt, art_key):
            return "already_linked"
        status = "unknown"
        try:
            if receipts.authority(role_id) == receipt["authority"]:
                result = self._call_memory_hook(updater, {
                    "memory_id": receipt["memory_id"], "idempotency_key": f"cap_arr_{log_id}",
                    "role_id": role_id, "world_id": world_id, "place": place,
                    "extra_meta": {
                        "arrival_log_id": log_id, "album_entry_id": album_entry_id, "art_key": art_key,
                        "cache_key": cache_key, "image_url": photo_url, "photo_url": photo_url,
                    },
                })
                if inspect.isawaitable(result):
                    result = await result
                completion = getattr(result, "completion", None)
                if completion is not None:
                    await asyncio.shield(completion)
                if isinstance(result, Mapping):
                    if result.get("updated") is True:
                        status = "updated"
                    elif result.get("status") == "rejected":
                        status = "rejected"
            else:
                status = "authorization_changed"
        except Exception as exc:
            diagnostics.logger.warning("Arrival image link unconfirmed: %s", type(exc).__name__)
        finally:
            await asyncio.to_thread(receipts.record_image, log_id, art_key, status)
        return status

    def _room_memory_target(self, payload, world, place) -> dict[str, Any]:
        """Resolve both the room and the exact object from the persisted floor plan."""
        fields = dict(payload)
        room_id = str(payload.get("room_id") or payload.get("geo_room_id") or "").strip()
        item_id = str(payload.get("furniture_id") or payload.get("item_id") or "").strip()
        if payload.get("item_id") and payload["item_id"] != item_id:
            raise ValueError("家具编号不一致。")
        if payload.get("geo_room_id") and payload["geo_room_id"] != room_id:
            raise ValueError("房间编号不一致。")
        if not (room_id or item_id or payload.get("space_id") or "base_rev" in payload):
            return fields
        _, _, _, _, space, revision = self._room_target({
            **payload, "role_id": world.role_id, "world_id": world.world_id, "place_id": place.place_id,
        })
        room = space.find_room(room_id)
        if not room:
            raise ValueError("目标房间不存在，请先保存并重新选择。")
        fields.update(room_id=room.room_id, room_name=room.name, space_id=space.space_id, base_rev=revision)
        if item_id:
            items = [item for item in room.furniture if item.get("item_id") == item_id]
            if len(items) != 1:
                raise ValueError("家具已变化，请重新选择具体物件。")
            item = items[0]
            fields.update(furniture_id=item_id, furniture=item.get("label") or item.get("type") or "",
                          geo_anchor_item=item_id, anchor_item=item_id)
        return fields

    @role_scoped
    def add_memory(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        rid = self.resolve_canonical_role_id(payload.get("role_id") or self._scoped_role_id())
        request = PlaceRequest.prepare(self.storage, rid, "memory", payload)
        with self.storage.transaction() as conn:
            prior = request.previous(conn)
            if prior:
                saved = self.storage.get_place_memory(prior, role_id=rid)
                if not saved:
                    raise ValueError("本次封存已处理，原记录已移除。")
                return {"memory": saved.to_dict(), "deduplicated": True, "request_id": request.request_id}
            active = self.storage.get_presence(rid)
            world = self.storage.get_world(active.world_id) if active else None
            if not world or world.role_id != rid or (payload.get("world_id") and payload["world_id"] != world.world_id):
                raise ValueError("当前世界已切换，请刷新后重试。")
            place = self.storage.get_place(world.world_id, str(payload.get("place_id") or active.current_place_id))
            if not place:
                raise ValueError("目标地点已变更，请刷新后重新选择。")
            payload = self._room_memory_target(payload, world, place)
            mem = self._place_memory_record(payload, world, place)
            self.storage.add_place_memory(mem)
            request.commit(conn, self.storage, mem.memory_id)
        if self.private_owner(rid) != request.owner:
            raise ValueError("窗口身份已变化，请重新确认。")
        self._publish_place_memory(payload, world, place, mem)
        return {"memory": mem.to_dict(), "deduplicated": False, "request_id": request.request_id}

    @staticmethod
    def _place_memory_record(payload, world, place) -> PlaceMemory:
        content = str(payload.get("content") or "").strip()
        if not content:
            raise ValueError("content is required")
        title = str(payload.get("title") or "").strip() or f"{place.name} · 回忆胶囊"
        visibility = str(payload.get("visibility") or "private_pair")

        if visibility not in {"private_pair", "public"}:
            raise ValueError("回忆的可见范围无效。")
        if (place.kind or "").strip().lower() == "wishlist":
            visibility = "private_pair"
        # Strict metadata.geo_* schema (never tags!)
        geo_meta: dict[str, Any] = {
            "source_surface": "map_companion",
            "geo_world_id": world.world_id,
            "geo_place_id": place.place_id,
            "geo_place_name": place.name,
            "geo_city": place.city,
            "geo_coords": [round(place.lat, 6), round(place.lng, 6)],
        }
        room_id_val = str(payload.get("room_id") or payload.get("geo_room_id") or "").strip()[:64]
        room_name_val = str(payload.get("room_name") or payload.get("geo_room_name") or "").strip()[:64]
        geo_event_kind = str(payload.get("geo_event_kind") or payload.get("event_kind") or "").strip().lower()[:32]
        if room_id_val:
            geo_meta["geo_room_id"] = room_id_val
            geo_meta["geo_space_id"] = payload["space_id"]
            geo_meta["geo_layout_rev"] = payload["base_rev"]
        if room_name_val:
            geo_meta["geo_room_name"] = room_name_val
            geo_meta["room_name"] = room_name_val
        if geo_event_kind in ("footprint", "room_build", "photo_pin", "co_build_milestone", "wishlist"):
            geo_meta["geo_event_kind"] = geo_event_kind
        for opt_key in ("furniture", "furniture_id", "emotion", "anchor_item"):
            opt_val = str(payload.get(opt_key) or "").strip()[:60]
            if opt_val:
                geo_meta[opt_key] = opt_val
        anchor_val = str(
            payload.get("geo_anchor_item")
            or payload.get("anchor_item")
            or payload.get("furniture_id")
            or payload.get("furniture")
            or ""
        ).strip()[:60]
        if anchor_val:
            geo_meta["geo_anchor_item"] = anchor_val
            geo_meta.setdefault("anchor_item", anchor_val)
            geo_meta.setdefault("furniture", anchor_val)
        return PlaceMemory(
            memory_id=new_id("mem"),
            role_id=world.role_id,
            world_id=world.world_id,
            place_id=place.place_id,
            title=title,
            content=content,
            visibility=visibility,
            metadata=geo_meta,
        )

    def _publish_place_memory(self, payload, world, place, mem: PlaceMemory) -> None:
        rid = world.role_id
        visibility, title, content = mem.visibility, mem.title, mem.content
        room_id_val = mem.metadata.get("geo_room_id", "")
        room_name_val = mem.metadata.get("geo_room_name", "")
        geo_event_kind = mem.metadata.get("geo_event_kind", "")
        anchor_val = mem.metadata.get("geo_anchor_item", "")
        past_cache = getattr(self, "_past_visit_hints", None)
        if isinstance(past_cache, dict):
            past_cache.pop((self.private_owner(rid), rid, world.world_id, place.place_id), None)
        if callable(self._memory_cache_invalidator):
            try:
                self._memory_cache_invalidator()
            except Exception:
                pass

        # Unify sealed place memories onto record_capsule (Hook 6: geo_* strictly in metadata, never tags!)
        eff_uid = str(payload.get("user_id") or current_scope()[0] or "").strip()[:64]
        eff_scope = str(payload.get("scope") or ("group" if visibility == "public" else "private")).strip().lower()
        eff_group_id = str(payload.get("group_id") or "").strip()[:120]
        if self._memory_capsule_emitter is not None:
            extra_cap_meta: dict[str, Any] = {
                "memory_id": mem.memory_id,
                "geo_event_kind": geo_event_kind or "footprint",
                "manual_seal": True,
            }
            if room_id_val:
                extra_cap_meta["geo_room_id"] = room_id_val
                extra_cap_meta["geo_space_id"] = mem.metadata["geo_space_id"]
                extra_cap_meta["geo_layout_rev"] = mem.metadata["geo_layout_rev"]
            if room_name_val:
                extra_cap_meta["geo_room_name"] = room_name_val
            if anchor_val:
                extra_cap_meta["geo_anchor_item"] = anchor_val
                extra_cap_meta["anchor_item"] = anchor_val
            for opt_k in ("furniture", "furniture_id", "emotion", "mood", "photo_url"):
                opt_v = str(payload.get(opt_k) or "").strip()
                if opt_v:
                    extra_cap_meta[opt_k] = opt_v[:256]
            self.emit_memory_capsule(
                role_id=rid,
                world_id=world.world_id,
                place=place,
                event_kind=geo_event_kind or "footprint",
                title=title,
                content=content,
                co_present=(visibility == "private_pair"),
                user_id=eff_uid,
                scope=eff_scope,
                visibility=visibility,
                group_id=eff_group_id,
                durability="durable",
                extra_meta=extra_cap_meta,
            )
        elif self._memory_recorder is not None:
            try:
                rec_kwargs: dict[str, Any] = {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "place": place,
                    "title": title,
                    "content": content,
                    "co_present": (visibility == "private_pair"),
                    "user_id": eff_uid,
                    "room_id": room_id_val,
                    "room_name": room_name_val,
                    "geo_event_kind": geo_event_kind,
                    "scope": eff_scope,
                    "visibility": visibility,
                    "group_id": eff_group_id,
                }
                self._call_memory_hook(self._memory_recorder, rec_kwargs)
            except Exception as exc:
                diagnostics.logger.debug("External memory bridge write skipped: %s", type(exc).__name__)

        self._schedule_broadcast("memory_added", {"memory": mem.to_dict()})

    @role_scoped
    def delete_memory(
        self, memory_id: str, *, role_id: str | None = None, world_id: str | None = None,
    ) -> dict[str, Any]:
        """Delete a locally sealed place memory capsule and propagate deletion to memory bridge."""
        mid = str(memory_id or "").strip()
        if not mid:
            return {"deleted": False, "memory_id": "", "reason": "missing_id"}
        rid, world, _, _ = self.resolve_active_context(role_id, world_id, auto_advance_commute=False)
        with self.storage.transaction():
            existing = self.storage.get_place_memory(mid, role_id=rid, world_id=world.world_id)
            deleted = bool(existing and self.storage.delete_place_memory(mid, role_id=rid, world_id=world.world_id))
        if deleted:
            past_cache = getattr(self, "_past_visit_hints", None)
            if isinstance(past_cache, dict) and existing is not None:
                past_cache.pop(
                    (self.private_owner(rid), rid, world.world_id, existing.place_id),
                    None,
                )
            if callable(self._memory_cache_invalidator):
                try:
                    self._memory_cache_invalidator()
                except Exception:
                    pass
            deleter = getattr(self, "_memory_deleter", None)
            if callable(deleter):
                try:
                    self._call_memory_hook(
                        deleter,
                        {
                            "memory_id": mid,
                            "role_id": existing.role_id if existing else "",
                            "world_id": existing.world_id if existing else "",
                            "place_id": existing.place_id if existing else "",
                            "user_id": current_scope()[0],
                        },
                    )
                except Exception as exc:
                    diagnostics.logger.debug("External memory bridge delete sync skipped: %s", type(exc).__name__)
            self._schedule_broadcast(
                "memory_deleted",
                {
                    "memory_id": mid,
                    "place_id": existing.place_id if existing else "",
                    "world_id": existing.world_id if existing else "",
                },
            )
        return {"deleted": deleted, "memory_id": mid}

    @staticmethod
    def _call_memory_hook(fn: Any, kwargs: Mapping[str, Any]) -> Any:
        """Invoke an optional memory bridge hook passing only kwargs declared by its signature."""
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if accepts_var_kw:
                filtered = dict(kwargs)
            else:
                filtered = {k: v for k, v in kwargs.items() if k in params}
        except (TypeError, ValueError):
            filtered = dict(kwargs)
        return fn(**filtered)

    # --------------------------------------- Memory Capsule & Travel Album APIs
    def emit_memory_capsule(
        self,
        *,
        role_id: str,
        world_id: str,
        place: PlaceNode,
        event_kind: str,
        title: str,
        content: str,
        co_present: bool = False,
        user_id: str = "",
        scope: str = "private",
        visibility: str = "",
        group_id: str = "",
        durability: str = "",
        importance: float | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Emit an optional low-coupling spatial memory capsule without hard plugin deps."""
        if not bool(self.config.get("enable_companion_bridge", True)):
            return {"emitted": False, "reason": "bridge_disabled"}
        eff_uid = str(user_id or current_scope()[0] or "").strip()[:64]
        eff_scope = "group" if str(scope or "").strip().lower() == "group" else "private"
        eff_vis = str(visibility or "").strip().lower() or ("public" if eff_scope == "group" else "private_pair")
        emitter = self._memory_capsule_emitter
        if callable(emitter):
            try:
                call_kw: dict[str, Any] = {
                    "role_id": role_id,
                    "world_id": world_id,
                    "place": place,
                    "event_kind": event_kind,
                    "title": title,
                    "content": content,
                    "co_present": co_present,
                    "user_id": eff_uid,
                    "scope": eff_scope,
                    "visibility": eff_vis,
                    "group_id": str(group_id or "").strip()[:120],
                    "durability": str(durability or "").strip().lower(),
                    "extra_meta": extra_meta,
                }
                if importance is not None:
                    call_kw["importance"] = float(importance)
                res = self._call_memory_hook(emitter, call_kw)
                if isinstance(res, dict):
                    return res
                return dict(res) if isinstance(res, Mapping) else {"emitted": bool(res)}
            except Exception as exc:
                diagnostics.logger.debug("Optional memory capsule emitter skipped: %s", type(exc).__name__)
                return {"emitted": False, "reason": "error"}
        if callable(self._memory_recorder):
            try:
                res = self._call_memory_hook(
                    self._memory_recorder,
                    {
                        "role_id": role_id,
                        "world_id": world_id,
                        "place": place,
                        "title": title,
                        "content": content,
                        "co_present": co_present,
                        "user_id": eff_uid,
                        "scope": eff_scope,
                        "visibility": eff_vis,
                        "group_id": str(group_id or "").strip()[:120],
                    },
                )
                return dict(res) if isinstance(res, Mapping) else {"emitted": bool(res)}
            except Exception as exc:
                diagnostics.logger.debug("Optional memory recorder fallback skipped: %s", type(exc).__name__)
        return {"emitted": False, "reason": "standalone"}

    @role_scoped
    def build_standalone_ambient_context(
        self,
        *,
        scope_kind: str = "private",
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Build unified ambient spatial context for standalone ``@filter.on_llm_request``."""
        eff_scope = "group" if str(scope_kind or "").strip().lower() == "group" else "private"
        rid, world, presence, place = self.resolve_active_context(role_id=role_id)
        snap = self._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind=eff_scope)
        time_info = get_local_time_info(snap.timezone)
        indoor_space = self.storage.get_indoor_space(place.indoor_space_id) if place.indoor_space_id else None
        active_room = (
            indoor_space.find_room(snap.room_id)
            if indoor_space is not None and snap.room_id
            else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
        )
        all_places = self.storage.list_places(world.world_id)
        transit_out = snap.transit if snap.status == "commuting" and isinstance(snap.transit, Mapping) else None
        fresh_slice = (
            presence.last_slice_text
            if (
                presence.last_slice_text
                and is_ambient_slice_fresh(
                    presence.last_slice_at,
                    effective_tz=snap.timezone,
                    current_solar_phase=snap.solar_phase,
                )
            )
            else ""
        )
        past_visit = self.get_cached_past_visit_hint(
            role_id=rid,
            world_id=world.world_id,
            place_id=place.place_id,
            scope_kind=eff_scope,
        )
        ctx = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label=str(time_info["local_time_paren"]),
            indoor_space=indoor_space if transit_out is None else None,
            active_room=active_room if transit_out is None else None,
            nearby_places=all_places,
            recent_room_change=self.get_recent_room_change(rid, world.world_id),
            recent_slice=fresh_slice,
            transit_out=transit_out,
            world_familiarity=world.world_familiarity,
            scope_kind=eff_scope,
            timezone_mode=self._effective_timezone_mode(),
            past_visit=past_visit,
            world_canon=getattr(world, "world_canon", None),
            user_home=None if eff_scope == "group" else self._user_home_dict(),
            max_tokens=135,
        )
        return {
            "context": ctx,
            "guidance": STANDALONE_SPATIAL_GUIDANCE,
            "live_block": format_standalone_live_block(ctx),
            "formatted": format_standalone_llm_context(ctx),
            "scope": eff_scope,
        }
