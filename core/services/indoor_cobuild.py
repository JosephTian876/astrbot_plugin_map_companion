"""Indoor co-build domain: atomic room co-build, proposals, history, blueprints, interactions & room hints.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..indoor_3d_schema import (
    MAX_HISTORY_REVISIONS_PER_SPACE,
    apply_cobuild_operations,
    classify_cobuild_autonomy,
    compact_space_snapshot,
    ensure_space_v28_fields,
    export_room_blueprint as codec_export_room_blueprint,
    import_room_blueprint as codec_import_room_blueprint,
    normalize_lighting,
)
from ..living_routine import classify_routine_intent, resolve_routine_target
from ..storage import normalize_revision_thumbnail_b64
from ..world_models import IndoorSpace, PlaceNode, World, new_id, utc_now_iso
from .indoor_editing import IndoorEditingMixin
from .role_scope import role_scoped
from .spatial_hooks import SpatialHooksMixin


class IndoorCobuildService(IndoorEditingMixin, SpatialHooksMixin):
    """Indoor co-build domain: atomic room co-build, proposals, history, blueprints, interactions & room hints."""

    def get_ambient_soundscape(
        self,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id)
        cur = self._ambient_soundscape.get((rid, world.world_id))
        if isinstance(cur, Mapping):
            return dict(cur)
        return {"playing": False, "track": "mute", "track_label": "静音", "updated_at": ""}

    def record_room_interaction(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        kind: str = "room_edit",
        room_name: str = "",
        item_label: str = "",
        detail: str = "",
        actor: str = "user",
    ) -> str:
        """Record a recent room interaction so the Bot notices naturally in ambient context."""
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id)
        actor_zh = "用户" if str(actor or "user").strip().lower() != "bot" else world.role_name
        rm_seg = f"在{room_name}" if room_name else "在房间里"
        clean_kind = str(kind or "room_edit").strip().lower()
        if detail:
            msg = str(detail).strip()[:64]
        elif clean_kind == "lamp_toggle":
            msg = f"{actor_zh}刚{rm_seg}切换了{item_label or '书桌台灯'}开关"
        elif clean_kind == "vinyl_toggle":
            msg = f"{actor_zh}刚{rm_seg}摆弄了黑胶唱片机"
        elif clean_kind == "photo_frame_open":
            msg = f"{actor_zh}刚{rm_seg}翻看了墙上的记忆相框"
        elif item_label:
            msg = f"{actor_zh}刚{rm_seg}摆弄了{item_label}"
        else:
            msg = f"{actor_zh}刚{rm_seg}整理了布置"
        self._recent_room_changes[(rid, world.world_id)] = (msg, time.monotonic())
        return msg

    @role_scoped
    async def handle_indoor_interaction(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Handle interactive 3D Easter egg actions (``lamp_toggle``, ``vinyl_toggle``, ``photo_frame_open``)."""
        data = dict(payload or {})
        kind = str(data.get("kind") or data.get("action") or "room_interact").strip().lower()
        actor = "bot" if str(data.get("actor") or "user").strip().lower() == "bot" else "user"
        def _resolve_interaction_target_sync():
            r_id, w, pres, cur_pl = self.resolve_active_context(
                data.get("role_id"), data.get("world_id")
            )
            sp, tgt_pl = self._resolve_target_indoor_space(
                world_id=w.world_id,
                role_id=r_id,
                current_place=cur_pl,
                space_id=str(data.get("space_id") or "").strip() or None,
                place_id=str(data.get("place_id") or "").strip() or None,
                place_name=str(data.get("place_name") or "").strip() or None,
            )
            return r_id, w, pres, cur_pl, sp, tgt_pl

        rid, world, presence, current_place, space, target_place = await asyncio.to_thread(
            _resolve_interaction_target_sync
        )
        room_id = str(data.get("room_id") or presence.room_id or (space.rooms[0].room_id if space.rooms else "")).strip()
        target_room = space.find_room(room_id) or (space.rooms[0] if space.rooms else None)
        room_name = str(data.get("room_name") or (target_room.name if target_room is not None else "")).strip()
        item_label = str(data.get("item_label") or data.get("label") or "").strip()[:32]
        actor_zh = "用户" if actor != "bot" else world.role_name

        lighting_out: dict[str, Any] | None = None
        soundscape_out: dict[str, Any] | None = None
        detail_msg = str(data.get("detail") or "").strip()[:64]

        if kind == "lamp_toggle":
            cur_lighting = normalize_lighting(
                (target_room.lighting if target_room is not None and target_room.lighting else None)
                or space.lighting
            )
            cur_on = bool(cur_lighting.get("lamps_on", True))
            if "lamps_on" in data and data["lamps_on"] is not None:
                next_on = bool(data["lamps_on"])
            elif "on" in data and data["on"] is not None:
                next_on = bool(data["on"])
            elif isinstance(data.get("state"), bool):
                next_on = bool(data["state"])
            else:
                next_on = not cur_on

            updated_lighting = dict(normalize_lighting(space.lighting))
            updated_lighting["lamps_on"] = next_on
            if isinstance(data.get("ambient_preset"), str) and data["ambient_preset"].strip():
                updated_lighting["ambient_preset"] = normalize_lighting(
                    {"ambient_preset": data["ambient_preset"]}
                )["ambient_preset"]
            space.lighting = updated_lighting
            if target_room is not None:
                rm_light = dict(normalize_lighting(target_room.lighting or updated_lighting))
                rm_light["lamps_on"] = next_on
                target_room.lighting = rm_light
            await asyncio.to_thread(self.storage.upsert_indoor_space, space)
            lighting_out = dict(updated_lighting)

            lamp_name = item_label or "书桌台灯"
            if not detail_msg:
                detail_msg = f"{actor_zh}刚把{lamp_name}{'打开了' if next_on else '关掉了'}"
            self._schedule_broadcast(
                "indoor_layout_updated",
                {
                    "space_id": space.space_id,
                    "layout_rev": space.layout_rev,
                    "lighting": lighting_out,
                    "indoor_space": space.to_dict(),
                },
            )

        elif kind == "vinyl_toggle":
            track_labels = {
                "rain": "细雨白噪音",
                "rain_window": "细雨白噪音",
                "fireplace": "壁炉柴火白噪音",
                "fire": "壁炉柴火白噪音",
                "cafe": "午后咖啡馆白噪音",
                "coffee": "午后咖啡馆白噪音",
                "lofi": "黑胶轻音乐",
                "vinyl": "黑胶唱片",
                "mute": "静音",
                "off": "静音",
            }
            prev = self.get_ambient_soundscape(role_id=rid, world_id=world.world_id)
            raw_track = str(data.get("track") or data.get("soundscape") or data.get("mode") or "").strip().lower()
            if "playing" in data and data["playing"] is not None:
                playing = bool(data["playing"])
            elif raw_track in ("mute", "off", "stop"):
                playing = False
            elif raw_track:
                playing = True
            else:
                playing = not bool(prev.get("playing", False))

            eff_track = raw_track if (playing and raw_track and raw_track not in ("mute", "off", "stop")) else (
                str(prev.get("track") or "rain") if playing and str(prev.get("track") or "") not in ("", "mute", "off") else ("rain" if playing else "mute")
            )
            eff_track_label = str(data.get("track_label") or track_labels.get(eff_track, eff_track or "细雨白噪音")).strip()[:24]
            if not playing:
                eff_track = "mute"
                eff_track_label = "静音"
            soundscape_out = {
                "playing": playing,
                "track": eff_track,
                "track_label": eff_track_label,
                "updated_at": utc_now_iso(),
            }
            self._ambient_soundscape[(rid, world.world_id)] = soundscape_out
            if not detail_msg:
                detail_msg = (
                    f"{actor_zh}打开了黑胶唱片机听{eff_track_label}"
                    if playing
                    else f"{actor_zh}关掉了黑胶唱片机"
                )

        elif kind == "photo_frame_open":
            caption = str(data.get("caption") or item_label or "").strip()[:24]
            if not detail_msg:
                detail_msg = (
                    f"{actor_zh}正在翻看相框里的「{caption}」"
                    if caption
                    else f"{actor_zh}正在翻看墙上的记忆相框"
                )

        change_msg = self.record_room_interaction(
            role_id=rid,
            world_id=world.world_id,
            kind=kind,
            room_name=room_name,
            item_label=item_label,
            detail=detail_msg,
            actor=actor,
        )

        event_payload: dict[str, Any] = {
            "kind": kind,
            "actor": actor,
            "space_id": space.space_id,
            "place_id": target_place.place_id,
            "place_name": target_place.name,
            "room_id": target_room.room_id if target_room is not None else room_id,
            "room_name": room_name,
            "item_label": item_label,
            "recent_room_change": change_msg,
        }
        if lighting_out is not None:
            event_payload["lighting"] = lighting_out
        if soundscape_out is not None:
            event_payload["soundscape"] = soundscape_out

        self.publish_sse_event("room_interaction", event_payload)
        self._schedule_host_presence_notify(
            action=kind,
            kind=kind,
            role_id=rid,
            world_id=world.world_id,
            place_id=target_place.place_id,
            place_name=target_place.name,
            room_id=event_payload["room_id"],
            room_name=room_name,
            item_label=item_label,
            activity=change_msg,
            detail=change_msg,
            recent_room_change=change_msg,
            co_present=bool(presence.co_present),
            **({"lamps_on": lighting_out["lamps_on"]} if lighting_out is not None else {}),
            **({"soundscape": soundscape_out} if soundscape_out is not None else {}),
        )
        return {
            "ok": True,
            **event_payload,
            "indoor_space": space.to_dict(),
        }

    @role_scoped
    def apply_room_hint(
        self,
        payload: Mapping[str, Any] | None,
        *,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Accept structured ``room_hint`` (from ``private_companion`` ``<pc_meta>``) cleanly."""
        raw = dict(payload or {})
        nested = raw.get("room_hint") if isinstance(raw.get("room_hint"), Mapping) else raw
        rid, world, presence, current_place = self.resolve_active_context(
            role_id=str(raw.get("role_id") or role_id or "") or None,
            world_id=str(raw.get("world_id") or "") or None,
        )
        hint_room = str(nested.get("room") or nested.get("room_id") or "").strip()[:64]
        hint_mood = str(nested.get("mood") or "").strip()[:32]
        hint_surprise = str(nested.get("surprise") or "").strip()[:80]
        room_category = str(raw.get("room_category") or nested.get("room_category") or "").strip().lower()
        outing_kind = str(raw.get("outing_kind") or nested.get("outing_kind") or "").strip().lower()

        if hint_room or room_category or outing_kind:
            sleep = self._resolve_sleep_state(rid, observe_only=True)
            if (sleep.get("pending") or sleep["is_sleeping"] or presence.activity == "安静睡眠中"
                    or presence.state == "commuting" or presence.transit or presence.co_present
                    or self.living_routine.is_manual_override_active(rid)):
                return {"accepted": False, "moved": False, "reason": "movement_guarded"}

        clean_hint = {
            "room": hint_room,
            "mood": hint_mood,
            "surprise": hint_surprise,
            "room_category": room_category,
            "outing_kind": outing_kind,
            "updated_at": utc_now_iso(),
        }
        self._pushed_room_hints[rid] = (clean_hint, time.monotonic())

        mood_updated = False
        if hint_mood:
            mood_alias = {
                "happy": ("happy", "开心"),
                "joy": ("happy", "开心"),
                "开心": ("happy", "开心"),
                "愉快": ("happy", "愉快"),
                "warm": ("warm", "暖意"),
                "温暖": ("warm", "暖意"),
                "calm": ("calm", "平静"),
                "平静": ("calm", "平静"),
                "relaxed": ("calm", "放松"),
                "放松": ("calm", "放松"),
                "sad": ("sad", "低落"),
                "低落": ("sad", "低落"),
                "难过": ("sad", "难过"),
                "anxious": ("anxious", "微紧"),
                "紧张": ("anxious", "微紧"),
                "focused": ("focused", "专注"),
                "专注": ("focused", "专注"),
                "shy": ("shy", "轻赧"),
                "害羞": ("shy", "轻赧"),
                "thinking": ("thinking", "沉思"),
                "沉思": ("thinking", "沉思"),
                "playful": ("smile", "轻快"),
                "调皮": ("smile", "轻快"),
                "tired": ("calm", "微倦"),
                "困": ("calm", "微倦"),
            }
            m_low = hint_mood.lower()
            m_key, m_label = mood_alias.get(m_low, mood_alias.get(hint_mood, ("calm", hint_mood[:16])))
            mood_doc = {
                "synced": True,
                "source": "companion_room_hint",
                "mood": m_key,
                "mood_label": m_label,
                "mood_summary": hint_surprise[:120],
                "mood_axes": {},
                "updated_at": utc_now_iso(),
                "manual_override": False,
            }
            self._pushed_mood_hints[rid] = (mood_doc, time.monotonic())
            mood_updated = True
            self.publish_sse_event("mood_updated", {"role_id": rid, **mood_doc})

        if hint_surprise:
            self.record_room_interaction(
                role_id=rid,
                world_id=world.world_id,
                kind="room_hint_surprise",
                detail=f"{world.role_name}：{hint_surprise}"[:64],
                actor="bot",
            )

        moved = False
        target_room_id: str | None = presence.room_id
        target_place_id: str = current_place.place_id
        if (hint_room or room_category or outing_kind) and presence.state != "commuting":
            synth_snap: dict[str, Any] = {}
            if hint_room:
                synth_snap["room_hint"] = {"room": hint_room, "mood": hint_mood, "surprise": hint_surprise}
            if room_category:
                synth_snap["room_category"] = room_category
            if outing_kind:
                synth_snap["outing_kind"] = outing_kind
            intent = classify_routine_intent(synth_snap)
            if intent is not None:
                places = self.storage.list_places(world.world_id)
                indoor_spaces = self.storage.list_indoor_spaces(world.world_id)
                target = resolve_routine_target(
                    intent,
                    places=places,
                    indoor_spaces=indoor_spaces,
                    current_place=current_place,
                    current_room_id=presence.room_id,
                )
                if target is not None and target.place.place_id == current_place.place_id:
                    next_rid = target.room.room_id if target.room is not None else presence.room_id
                    if next_rid and next_rid != presence.room_id:
                        next_rname = target.room.name if target.room is not None else ""
                        updated_p = replace(
                            presence,
                            room_id=next_rid,
                            activity=(hint_surprise or f"在{next_rname}" or presence.activity)[:80],
                            updated_at=utc_now_iso(),
                        )
                        self.storage.upsert_presence(updated_p)
                        snap = self._build_snapshot_sync(
                            world=world, presence=updated_p, place=current_place, scope_kind="private"
                        )
                        self.publish_sse_event(
                            "routine_moved",
                            {
                                "role_id": rid,
                                "world_id": world.world_id,
                                "from_place_id": current_place.place_id,
                                "to_place_id": current_place.place_id,
                                "from_room_id": presence.room_id,
                                "to_room_id": next_rid,
                                "place_name": current_place.name,
                                "room_name": next_rname,
                                "reason": f"room_hint:{intent.category}",
                                "presence": updated_p.to_dict(),
                                "scene_snapshot": snap.to_dict(),
                            },
                        )
                        self._schedule_broadcast(
                            "scene_update",
                            {"presence": updated_p.to_dict(), "scene_snapshot": snap.to_dict()},
                        )
                        moved = True
                        target_room_id = next_rid
                        target_place_id = current_place.place_id

        return {
            "ok": True,
            "accepted": True,
            "role_id": rid,
            "room_hint": clean_hint,
            "moved": moved,
            "mood_updated": mood_updated,
            "place_id": target_place_id,
            "room_id": target_room_id,
        }

    def mark_cobuild_session_active(
        self,
        role_id: str | None = None,
        world_id: str | None = None,
        *,
        active: bool = True,
        ttl_seconds: float = 300.0,
    ) -> bool:
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id)
        owner = self.private_owner(rid)
        if not owner:
            raise ValueError("窗口身份不可用。")
        key = (owner, rid, world.world_id)
        if active is True:
            seconds = float(ttl_seconds)
            if not 10.0 <= seconds <= 3600.0:
                raise ValueError("共创会话有效期必须在 10 至 3600 秒之间。")
            self._active_cobuild_sessions[key] = time.monotonic() + seconds
        else:
            self._active_cobuild_sessions.pop(key, None)
        return True

    def get_recent_room_change(
        self,
        role_id: str | None = None,
        world_id: str | None = None,
        *,
        max_age_seconds: float = 1800.0,
    ) -> str:
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        entry = self._recent_room_changes.get((rid, world.world_id))
        if not entry:
            return ""
        msg, ts = entry
        if (time.monotonic() - ts) > max_age_seconds:
            self._recent_room_changes.pop((rid, world.world_id), None)
            return ""
        return msg

    def is_cobuild_session_active(self, role_id: str, world_id: str) -> bool:
        expires = self._active_cobuild_sessions.get((self.private_owner(role_id), role_id, world_id), 0.0)
        return expires > time.monotonic()

    def _resolve_target_indoor_space(
        self,
        *,
        world_id: str,
        role_id: str,
        current_place: PlaceNode,
        space_id: str | None = None,
        place_id: str | None = None,
        place_name: str | None = None,
    ) -> tuple[IndoorSpace, PlaceNode]:
        sid = str(space_id or "").strip()
        space = self.storage.require_indoor_space(sid, world_id, place_id) if sid else None
        target_place = current_place
        if space is not None:
            target_place = self.storage.get_place(world_id, space.place_id)
            if target_place is None:
                raise ValueError("该室内空间的地标已不存在。")
            space = self._maybe_upgrade_legacy_archetype_space(space, place=target_place) or space
        if space is None and (place_id or place_name):
            found_p = self._resolve_place_by_id_or_name(
                world_id,
                place_id=str(place_id or "").strip() or None,
                place_name=str(place_name or "").strip() or None,
                fallback=current_place,
            )
            if found_p is not None:
                target_place = found_p
                ensured = self.ensure_place_indoor_space(target_place.place_id, world_id=world_id, role_id=role_id)
                space = self.storage.get_indoor_space(ensured["indoor_space"]["space_id"])
        if space is None:
            space = self._resolve_indoor_for_place(world_id, target_place)
        if space is None:
            ensured = self.ensure_place_indoor_space(target_place.place_id, world_id=world_id, role_id=role_id)
            space = self.storage.get_indoor_space(ensured["indoor_space"]["space_id"])
        if space is None:
            raise ValueError("当前地点尚未配置室内空间。")
        ensure_space_v28_fields(space)
        return space, target_place

    @role_scoped
    async def cobuild_indoor_room(
        self, payload: Mapping[str, Any], *, _proposal: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomic non-destructive co-build endpoint & LLM tool backend with autonomy gate & history."""
        def _resolve_cobuild_target_sync():
            r_id, w, pres, cur_pl = self.resolve_active_context(
                payload.get("role_id"), payload.get("world_id")
            )
            sp, tgt_pl = self._resolve_target_indoor_space(
                world_id=w.world_id,
                role_id=r_id,
                current_place=cur_pl,
                space_id=str(payload.get("space_id") or "").strip() or None,
                place_id=str(payload.get("place_id") or "").strip() or None,
                place_name=str(payload.get("place_name") or "").strip() or None,
            )
            return r_id, w, pres, cur_pl, sp, tgt_pl

        rid, world, presence, current_place, space, target_place = await asyncio.to_thread(
            _resolve_cobuild_target_sync
        )

        raw_ops = payload.get("operations")
        if raw_ops is None and isinstance(payload.get("operations_json"), str):
            try:
                raw_ops = json.loads(payload["operations_json"])
            except Exception as exc:
                raise ValueError(f"operations_json 解析失败：{exc}") from exc
        if isinstance(raw_ops, Mapping):
            raw_ops = [dict(raw_ops)]
        if not isinstance(raw_ops, list) or not raw_ops or not all(isinstance(op, Mapping) for op in raw_ops):
            raise ValueError("operations 必须是非空操作对象数组。")
        ops: list[dict[str, Any]] = [dict(o) for o in raw_ops if isinstance(o, Mapping)]

        # Optional shorthand style_mode -> append set_room_style op
        style_mode = str(payload.get("style_mode") or "").strip().lower()
        if style_mode:
            if style_mode == "2d":
                ops.append({"op": "set_room_style", "render_mode": "2d"})
            elif style_mode in ("classic", "cabin", "coastal", "french", "loft", "washitsu"):
                ops.append({"op": "set_room_style", "house_style": style_mode})

        actor = "bot" if str(payload.get("actor") or "user").strip().lower() == "bot" else "user"
        here = presence.room_id if presence.current_place_id == target_place.place_id else None
        room_id = str(payload.get("room_id") or here or (space.rooms[0].room_id if space.rooms else "")).strip()
        target_room = space.find_room(room_id)
        if target_room is None:
            raise ValueError("目标房间已变更，请重新选择。")
        narration = str(payload.get("narration") or "").strip()[:240]
        base_rev = int(payload["base_rev"]) if payload.get("base_rev") not in (None, "") else None
        req_scope = str(payload.get("scope") or "private").strip().lower()
        user_approved = (_proposal is not None) or (req_scope == "private" and payload.get("user_approved") is True)
        if _proposal is not None:
            if int(_proposal["base_rev"]) != space.layout_rev:
                return {"ok": False, "applied": False, "conflict": True, "current_rev": space.layout_rev,
                        "message": "提案基于旧版布局，请重新预览。"}
            new_space = IndoorSpace.from_dict(_proposal["preview_space"])
            if ((new_space.space_id, new_space.world_id, new_space.place_id, new_space.layout_rev)
                    != (space.space_id, space.world_id, space.place_id, space.layout_rev + 1)):
                raise ValueError("提案预览与目标不一致，请重新提交。")
            applied = {
                "room_id": room_id, "room_name": target_room.name, "space": new_space,
                "applied_ops": ops, "diff_summary": _proposal["diff_summary"],
                "highlight_item_ids": [op["item"]["item_id"] for op in ops
                                       if isinstance(op.get("item"), Mapping) and op["item"].get("item_id")],
            }
        else:
            applied = apply_cobuild_operations(space, ops, room_id=room_id, actor=actor, base_rev=base_rev)
            if not applied.get("ok"):
                return applied
            new_space = applied["space"]

        session = self.is_cobuild_session_active(rid, world.world_id)
        decision = classify_cobuild_autonomy(
            applied["applied_ops"], actor=actor, user_approved=user_approved,
            active_cobuild_session=session,
            allow_bot_micro_surprises=self.config.get("allow_bot_micro_surprises", True) is True,
            require_approval_for_major_room_edits=self.config.get("require_approval_for_major_room_edits", True) is not False,
            target_room=target_room,
        )
        if decision.requires_proposal:
            prop_id = new_id("prop")
            summary_txt = "；".join(applied["diff_summary"][:4]) or "房间结构/大件改造提案"
            proposal = await asyncio.to_thread(
                self.storage.create_indoor_proposal,
                {
                    "proposal_id": prop_id,
                    "space_id": space.space_id,
                    "place_id": target_place.place_id,
                    "world_id": world.world_id,
                    "room_id": applied["room_id"],
                    "base_rev": space.layout_rev,
                    "actor": actor,
                    "narration": narration or decision.reason,
                    "summary": summary_txt,
                    "diff_summary": applied["diff_summary"],
                    "ops": applied["applied_ops"],
                    "preview_space": new_space.to_dict(),
                    "status": "pending",
                },
            )
            self._schedule_broadcast(
                "room_proposal_created",
                {
                    "proposal": proposal,
                    "space_id": space.space_id,
                    "room_id": applied["room_id"],
                    "actor": actor,
                    "narration": proposal["narration"],
                },
            )
            return {
                "ok": True,
                "applied": False,
                "pending_proposal": proposal,
                "gate": decision.gate,
                "message": decision.reason,
                "layout_rev": space.layout_rev,
            }

        # Save pre-edit undo snapshot into Room Timeline ("装修进化史", bounded to 20 revisions)
        prev_rev = max(1, int(space.layout_rev or 1))
        summary_str = "；".join(applied["diff_summary"][:4]) or "更新房间布置"
        thumb_b64 = normalize_revision_thumbnail_b64(
            payload.get("thumbnail_b64")
            or payload.get("thumbnail")
            or payload.get("snapshot_thumbnail_b64")
            or ""
        )

        def _commit_cobuild_sync():
            with self.storage.transaction():
                active = self.storage.get_presence(rid)
                current = self.storage.require_indoor_space(space.space_id, world.world_id, target_place.place_id)
                if not active or active.world_id != world.world_id or current.layout_rev != prev_rev:
                    return {"ok": False, "applied": False, "conflict": True, "current_rev": current.layout_rev,
                            "message": "世界或房间已更新，请重新确认。"}
                if _proposal:
                    latest = self.storage.get_indoor_proposal(_proposal["proposal_id"])
                    if not latest or latest["status"] != "pending" or latest["preview_space"] != _proposal["preview_space"]:
                        return {"ok": False, "applied": False, "conflict": True, "message": "提案已变化，请刷新。"}
                if actor == "bot" and session and not user_approved and not self.is_cobuild_session_active(rid, world.world_id):
                    return {"ok": False, "applied": False, "conflict": True, "message": "共创会话已结束，请重新确认。"}
                if not self.storage.get_indoor_revision(space.space_id, prev_rev):
                    self.storage.save_indoor_revision(
                        space_id=space.space_id,
                        layout_rev=prev_rev,
                        snapshot=compact_space_snapshot(space),
                        actor="user",
                        summary="初始布局快照",
                        max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                    )
                self.storage.upsert_indoor_space(new_space)
                self.storage.save_indoor_revision(
                    space_id=new_space.space_id,
                    layout_rev=new_space.layout_rev,
                    snapshot=compact_space_snapshot(new_space),
                    actor=actor,
                    summary=summary_str,
                    narration=narration,
                    thumbnail_b64=thumb_b64,
                    max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                )

                if _proposal:
                    decided = self.storage.update_indoor_proposal_status(_proposal["proposal_id"], "approved")
                    if not decided or decided["status"] != "approved":
                        raise ValueError("提案状态已变化，未更新布局。")
            return None

        conflict = await asyncio.to_thread(_commit_cobuild_sync)
        if conflict:
            return conflict

        # Record recent room change so Bot/User notice naturally
        self.record_room_interaction(
            role_id=rid,
            world_id=world.world_id,
            kind="cobuild",
            room_name=applied["room_name"],
            detail=f"{'用户' if actor == 'user' else world.role_name}刚{summary_str}",
            actor=actor,
        )

        cottage_sync_res = None
        if new_space.house_style and new_space.house_style != space.house_style:
            home, _ = await asyncio.to_thread(self._find_home_indoor_space, world.world_id, current_place)
            if home and home.space_id == new_space.space_id:
                cottage_sync_res = await self.push_room_sync(role_id=rid, decor_style=new_space.house_style)
                cottage_sync_res.pop("room_sync", None)

        delta_payload = {
            "space_id": new_space.space_id,
            "place_id": target_place.place_id,
            "room_id": applied["room_id"],
            "room_name": applied["room_name"],
            "layout_rev": new_space.layout_rev,
            "actor": actor,
            "gate": decision.gate,
            "narration": narration or summary_str,
            "diff_summary": applied["diff_summary"],
            "ops": applied["applied_ops"],
            "highlight_item_ids": applied["highlight_item_ids"],
            "indoor_space": new_space.to_dict(),
        }
        self._schedule_broadcast("room_cobuild_delta", delta_payload)
        self._schedule_broadcast(
            "indoor_layout_updated",
            {"space_id": new_space.space_id, "layout_rev": new_space.layout_rev, "indoor_space": new_space.to_dict()},
        )

        return {
            "ok": True,
            "applied": True,
            "gate": decision.gate,
            "layout_rev": new_space.layout_rev,
            "room_id": applied["room_id"],
            "room_name": applied["room_name"],
            "diff_summary": applied["diff_summary"],
            "highlight_item_ids": applied["highlight_item_ids"],
            "applied_ops": applied["applied_ops"],
            "indoor_space": new_space.to_dict(),
            "message": narration or f"已生效（rev={new_space.layout_rev}）：{summary_str}",
            **({"cottage_sync": cottage_sync_res} if cottage_sync_res is not None else {}),
        }

    def _existing_room_space(self, role_id: str | None, space_id: str | None, world_id: str | None = None) -> IndoorSpace | None:
        """Resolve existing state only. History and sharing never synthesize a new room."""
        rid = self.resolve_canonical_role_id(role_id or self._scoped_role_id())
        position = self.storage.get_presence(rid)
        world = self.storage.get_world(position.world_id) if position else None
        if world_id and (not world or world.world_id != world_id):
            raise ValueError("当前世界已切换，请刷新后重新选择。")
        if not world or world.role_id != rid or not self.private_owner(rid):
            return None
        if space_id:
            return self.storage.require_indoor_space(space_id, world.world_id)
        place = self.storage.get_place(world.world_id, position.current_place_id)
        if place and place.indoor_space_id:
            return self.storage.require_indoor_space(place.indoor_space_id, world.world_id, place.place_id)
        return next((sp for sp in self.storage.list_indoor_spaces(world.world_id) if sp.is_mobile_base), None)

    def list_room_proposals(
        self, *, space_id: str | None = None, status: str = "pending",
        role_id: str | None = None, scope: str = "private", world_id: str | None = None, proposal_id: str = "",
    ) -> dict[str, Any]:
        space = self._existing_room_space(role_id, space_id, world_id) if scope == "private" else None
        proposals = self.storage.list_indoor_proposals(
            space_id=space.space_id, status=status, role_id=role_id, proposal_id=proposal_id,
        ) if space else []
        return {"space_id": space.space_id if space else "", "world_id": space.world_id if space else "", "status": status,
                "proposals": proposals, "count": len(proposals)}

    async def decide_room_proposal(
        self, proposal_id: str, decision: str, *, role_id: str | None = None, scope: str = "private",
        world_id: str | None = None, place_id: str | None = None, space_id: str | None = None,
        base_rev: int | None = None,
    ) -> dict[str, Any]:
        dec = str(decision or "").strip().lower()
        if dec not in ("approve", "approved", "reject", "rejected") or scope != "private":
            raise ValueError("请在私人窗口选择批准或拒绝。")

        def load_and_reject():
            with self.storage.transaction():
                prop = self.storage.get_indoor_proposal(proposal_id)
                if not prop:
                    raise ValueError("未找到装修提案。")
                if ((space_id and space_id != prop["space_id"]) or (place_id and place_id != prop["place_id"])
                        or (base_rev is not None and (type(base_rev) is not int or prop["base_rev"] != base_rev))):
                    raise ValueError("提案与当前目标或版本不一致。")
                space = self._existing_room_space(role_id, prop["space_id"], world_id)
                if not space or space.world_id != prop["world_id"] or space.place_id != prop["place_id"]:
                    raise ValueError("当前世界或空间已切换，请重新选择。")
                if prop["status"] != "pending":
                    return prop, True
                if dec in ("reject", "rejected"):
                    return self.storage.update_indoor_proposal_status(proposal_id, "rejected"), False
                return prop, False

        prop, already = await asyncio.to_thread(load_and_reject)
        if already:
            return {"ok": True, "already_decided": True, "decision": prop["status"], "proposal": prop}
        result = None
        if prop["status"] == "pending":
            if prop["ops"] and prop["ops"][0].get("op") == "design_floorplan":
                result = await self.update_indoor_space({
                    "action": "design_floorplan", "role_id": role_id, "world_id": prop["world_id"],
                    "space_id": prop["space_id"], "place_id": prop["place_id"],
                }, _proposal=prop)
            else:
                result = await self.cobuild_indoor_room({
                    "role_id": role_id, "world_id": prop["world_id"], "space_id": prop["space_id"],
                    "room_id": prop["room_id"], "operations": prop["ops"], "actor": prop["actor"],
                    "narration": prop["narration"],
                }, _proposal=prop)
            if not result.get("applied"):
                return {**result, "decision": "pending", "proposal_id": proposal_id}
            prop = await asyncio.to_thread(self.storage.get_indoor_proposal, proposal_id)
        self._schedule_broadcast("room_proposal_decided", {
            "world_id": prop["world_id"], "space_id": prop["space_id"], "proposal_id": proposal_id,
            "decision": prop["status"], "proposal": prop,
        })
        return {"ok": True, "decision": prop["status"], "proposal": prop, "result": result}

    def list_room_history(
        self,
        *,
        space_id: str | None = None,
        role_id: str | None = None, world_id: str | None = None,
        limit: int = MAX_HISTORY_REVISIONS_PER_SPACE,
    ) -> dict[str, Any]:
        space = self._existing_room_space(role_id, space_id, world_id)
        if not space:
            return {"space_id": "", "current_rev": 0, "revisions": [], "count": 0}
        revs = self.storage.list_indoor_revisions(space.space_id, limit=limit, include_snapshot=False)
        return {
            "space_id": space.space_id, "world_id": space.world_id, "place_id": space.place_id,
            "current_rev": max(1, int(space.layout_rev or 1)),
            "revisions": revs,
            "count": len(revs),
        }

    async def restore_room_history(
        self,
        target_rev: int,
        *,
        space_id: str | None = None,
        role_id: str | None = None, world_id: str | None = None,
        revision_id: int | None = None, base_rev: int | None = None,
    ) -> dict[str, Any]:
        def _restore_sync() -> tuple[IndoorSpace, int]:
            space = self._existing_room_space(role_id, space_id, world_id)
            if not space:
                raise ValueError("没有可还原的室内空间。")
            if base_rev is not None and (type(base_rev) is not int or base_rev != space.layout_rev):
                raise ValueError("户型已更新，请重新选择恢复目标。")
            if revision_id is not None and (type(revision_id) is not int or revision_id < 1 or base_rev is None):
                raise ValueError("请确认历史记录编号及当前布局版本。")
            rev_doc = self.storage.get_indoor_revision(
                space.space_id, int(target_rev), revision_id=revision_id, unique=True,
            )
            if rev_doc is None or not isinstance(rev_doc.get("snapshot"), Mapping):
                raise ValueError(f"未找到版本号为 rev={target_rev} 的历史快照。")
            snap = rev_doc["snapshot"]
            if any(snap.get(k) and snap[k] != getattr(space, k) for k in ("world_id", "space_id", "place_id")):
                raise ValueError("历史记录不属于目标空间。")

            restored_sp = IndoorSpace.from_dict(rev_doc["snapshot"], default_world_id=space.world_id)
            restored_sp.space_id = space.space_id
            restored_sp.place_id = space.place_id
            restored_sp.world_id = space.world_id
            restored_sp.layout_rev = max(1, int(space.layout_rev or 1)) + 1
            ensure_space_v28_fields(restored_sp)
            with self.storage.transaction():
                current = self._existing_room_space(role_id, space.space_id)
                if not current or current.layout_rev != space.layout_rev:
                    raise ValueError("户型已更新，请重新选择恢复目标。")
                exact = self.storage.get_indoor_revision(
                    space.space_id, target_rev, revision_id=rev_doc["rev_id"], unique=True,
                )
                if exact != rev_doc:
                    raise ValueError("历史记录已更新，请刷新。")
                if not self.storage.get_indoor_revision(space.space_id, space.layout_rev):
                    self.storage.save_indoor_revision(
                        space_id=space.space_id, layout_rev=space.layout_rev,
                        snapshot=compact_space_snapshot(space), actor="user",
                        summary=f"恢复到 rev={target_rev} 前自动备份", max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                    )
                self.storage.upsert_indoor_space(restored_sp)
                world = self.storage.get_world(restored_sp.world_id)
                active = self.storage.get_presence(world.role_id) if world else None
                if (active and active.world_id == restored_sp.world_id
                        and active.current_place_id == restored_sp.place_id
                        and active.room_id and not restored_sp.find_room(active.room_id)):
                    self.storage.upsert_presence(replace(
                        active, room_id=restored_sp.rooms[0].room_id if restored_sp.rooms else None,
                    ))
                self.storage.save_indoor_revision(
                    space_id=restored_sp.space_id,
                    layout_rev=restored_sp.layout_rev,
                    snapshot=compact_space_snapshot(restored_sp),
                    actor="user",
                    summary=f"已恢复至历史版本 rev={target_rev}",
                    max_keep=MAX_HISTORY_REVISIONS_PER_SPACE,
                )
            return restored_sp, rev_doc["rev_id"]

        restored, source_id = await asyncio.to_thread(_restore_sync)
        self._schedule_broadcast(
            "indoor_layout_updated",
            {"space_id": restored.space_id, "layout_rev": restored.layout_rev, "restored_from_rev": int(target_rev), "indoor_space": restored.to_dict()},
        )
        return {
            "ok": True,
            "restored_from_rev": int(target_rev), "revision_id": source_id,
            "world_id": restored.world_id, "space_id": restored.space_id,
            "layout_rev": restored.layout_rev,
            "indoor_space": restored.to_dict(),
        }

    def export_room_blueprint(
        self, *, space_id: str | None = None, role_id: str | None = None,
        world_id: str | None = None, base_rev: int | None = None,
        room_ids: frozenset[str] | None = None, entire_space: bool = False, include_names: bool = False,
    ) -> dict[str, Any]:
        space = self._existing_room_space(role_id, space_id, world_id)
        if not space:
            raise ValueError("当前地点没有可分享的户型。")
        if base_rev is not None and (type(base_rev) is not int or base_rev != space.layout_rev):
            raise ValueError("户型已更新，请重新选择要分享的房间。")
        if room_ids is None and not entire_space:
            rid = self.resolve_canonical_role_id(role_id or self._scoped_role_id())
            active = self.storage.get_presence(rid)
            if not active or active.current_place_id != space.place_id or not active.room_id:
                raise ValueError("请先选择要分享的房间。")
            room_ids = frozenset({active.room_id})
        return {
            **codec_export_room_blueprint(space, room_ids=room_ids, include_names=include_names),
            "world_id": space.world_id, "space_id": space.space_id, "base_rev": space.layout_rev,
        }

    async def import_room_blueprint(self, payload: Mapping[str, Any] | str) -> dict[str, Any]:
        request = payload if isinstance(payload, Mapping) else {}
        if self._normalize_scope(request) != "private":
            raise ValueError("仅私人窗口可以导入蓝图。")
        mode = str(request.get("mode") or "copy")
        if mode not in ("copy", "replace"):
            raise ValueError("请选择导入副本或替换当前空间。")

        def install() -> dict[str, Any]:
            rid = self.resolve_canonical_role_id(request.get("role_id") or self._scoped_role_id())
            owner = self.private_owner(rid)
            request_id = str(request.get("request_id") or "").strip() if request.get("confirm") is True else ""
            source = request.get("compact_code") or request.get("blueprint") or payload
            intent = hashlib.sha256(json.dumps(
                ["blueprint", mode, rid, request.get("world_id"), request.get("space_id"),
                 request.get("base_rev"), request.get("preview_hash"), source], sort_keys=True,
            ).encode()).hexdigest()

            def replay():
                receipt = self.storage.indoor_request(rid, request_id, intent)
                if not receipt:
                    return None
                original = self.storage.require_indoor_space(receipt["space_id"], receipt["world_id"])
                return {
                    **receipt, "ok": True, "preview": False, "mode": mode, "role_id": rid,
                    "deduplicated": True, "indoor_space": original.to_dict(),
                }

            existing = replay()
            if existing:
                return existing
            space = self._existing_room_space(rid, request.get("space_id"), request.get("world_id"))
            if not space or (request.get("world_id") and request["world_id"] != space.world_id):
                raise ValueError("当前世界或空间已变更，请重新选择。")
            base = space if mode == "replace" else IndoorSpace(space_id="", place_id="")
            imported = codec_import_room_blueprint(payload, target_space=base)
            fingerprint = hashlib.sha256(json.dumps(
                [mode, owner, rid, space.world_id, space.space_id, space.layout_rev, source],
                sort_keys=True, ensure_ascii=False,
            ).encode()).hexdigest()
            preview = {
                "ok": True, "preview": True, "mode": mode, "world_id": space.world_id, "space_id": space.space_id,
                "preview_hash": fingerprint,
                "base_rev": space.layout_rev, "room_count": len(imported.rooms), "floor_count": len(imported.floors),
                "replaced_rooms": len(space.rooms) if mode == "replace" else 0,
            }
            if request.get("confirm") is not True:
                return preview
            if (request.get("space_id") != space.space_id or request.get("world_id") != space.world_id
                    or request.get("base_rev") != space.layout_rev or request.get("preview_hash") != fingerprint):
                raise ValueError("请先重新预览当前版本。")
            with self.storage.transaction():
                existing = replay()
                if existing:
                    return existing
                if not owner or owner != self.private_owner(rid):
                    raise ValueError("窗口已切换。")
                current = self._existing_room_space(rid, space.space_id, space.world_id)
                if not current or current.layout_rev != space.layout_rev:
                    raise ValueError("装修已变更，请重新预览。")
                if mode == "copy":
                    world_id = new_id("world")
                    imported.world_id = world_id
                    imported.space_id = new_id("indoor")
                    imported.place_id = new_id("home")
                    imported.layout_rev = 1
                    self.storage.upsert_world(World(world_id=world_id, role_id=rid, mode="custom", name=imported.name))
                    self.storage.upsert_place(PlaceNode(
                        place_id=imported.place_id, world_id=world_id, name=imported.name,
                        indoor_space_id=imported.space_id, kind="home", indoor_or_outdoor="indoor",
                    ))
                else:
                    if not self.storage.get_indoor_revision(space.space_id, space.layout_rev):
                        self.storage.save_indoor_revision(
                            space_id=space.space_id, layout_rev=space.layout_rev,
                            snapshot=compact_space_snapshot(space), actor="user", summary="导入蓝图前备份",
                        )
                    active = self.storage.get_presence(rid)
                    if active.current_place_id == space.place_id and not imported.find_room(active.room_id):
                        self.storage.upsert_presence(replace(active, room_id=imported.rooms[0].room_id))
                self.storage.upsert_indoor_space(imported)
                self.storage.save_indoor_revision(
                    space_id=imported.space_id, layout_rev=imported.layout_rev,
                    snapshot=compact_space_snapshot(imported), actor="user", summary="导入户型蓝图",
                )
                self.storage.indoor_request(rid, request_id, intent, committed=imported)
            return {
                "ok": True, "preview": False, "mode": mode, "role_id": rid,
                "world_id": imported.world_id, "space_id": imported.space_id,
                "layout_rev": imported.layout_rev, "indoor_space": imported.to_dict(),
            }

        result = await asyncio.to_thread(install)
        if not result["preview"] and not result.get("deduplicated"):
            self._schedule_broadcast("indoor_layout_updated" if mode == "replace" else "world_updated", result)
        return result
