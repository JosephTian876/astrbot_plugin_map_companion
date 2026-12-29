"""Living companionship experience service mixin (M3, M5, M7, Laya hook & Creative Upgrades #1-#5).

Pure ``core/`` mixin of :class:`core.map_service.MapCompanionService` — ZERO AstrBot /
aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from .. import diagnostics
from ..public_scope import public_snapshot
from ..fog_of_war import record_visit, resolve_discovered_place_ids
from ..living_moments import (
    apply_step_sync_to_ledger,
    build_unified_postcard_feed,
    build_window_interaction_payload,
    compute_step_fog_milestones,
    evaluate_dual_city_resonance,
    list_window_interaction_descriptors,
)
from ..story_arc_engine import (
    advance_story_arc_chapter,
    generate_llm_story_arc,
    render_story_arc_line,
    serialize_story_arc_summary,
    sync_story_arc_for_time,
)
from ..weather_service import (
    get_local_time_info,
    infer_physical_timezone,
    is_timezone_physically_consistent,
)
from ..world_models import PlaceNode, ProactiveCandidate, World, new_id, utc_now_iso
from .base import MapServiceBase
from .common import normalize_scene_auto_cooldown, normalize_scene_auto_daily_limit
from .role_scope import role_scoped


class LivingExperienceMixin(MapServiceBase):
    """M3 legacy footprint claim, M7 data hygiene, Laya hook, and Upgrades #1-#5."""

    # ------------------------------------------------- M7: Data Hygiene & TZ Separation
    def run_data_hygiene_pass(self) -> dict[str, Any]:
        """Idempotently clean orphaned ``presence_state`` rows & repair drifted city physical timezones."""
        removed_orphans = self.storage.cleanup_orphan_presence_rows()
        repaired_worlds: list[dict[str, str]] = []
        repaired_places = 0

        for world in self.storage.list_worlds():
            if world.mode != "real":
                continue
            places_in_world = self.storage.list_places(world.world_id)
            home_pl = next((p for p in places_in_world if p.kind == "home" or p.fog_state == "home"), places_in_world[0] if places_in_world else None)
            def_city = dict(world.default_city or {})
            c_name = str(def_city.get("name") or (home_pl.city if home_pl else "") or "").strip()
            c_lat = def_city.get("lat") if def_city.get("lat") is not None else (home_pl.lat if home_pl else (world.default_center or {}).get("lat"))
            c_lng = def_city.get("lng") if def_city.get("lng") is not None else (home_pl.lng if home_pl else (world.default_center or {}).get("lng"))
            cur_tz = str(def_city.get("timezone") or "").strip()
            inferred_by_city = infer_physical_timezone(city=c_name, lat=None, lng=None, fallback="") if c_name else ""
            city_drift = bool(inferred_by_city and cur_tz and inferred_by_city != cur_tz)
            coord_drift = bool(
                c_lat is not None and c_lng is not None and not is_timezone_physically_consistent(cur_tz, lat=c_lat, lng=c_lng)
            )
            if city_drift or coord_drift:
                fixed_tz = inferred_by_city or infer_physical_timezone(city=c_name, lat=c_lat, lng=c_lng, fallback=cur_tz or "UTC")
                if fixed_tz and fixed_tz != cur_tz:
                    def_city["timezone"] = fixed_tz
                    self.storage.upsert_world(replace(world, default_city=def_city))
                    repaired_worlds.append({"world_id": world.world_id, "from": cur_tz, "to": fixed_tz})

            for place in places_in_world:
                if not is_timezone_physically_consistent(place.timezone, lat=place.lat, lng=place.lng):
                    fixed_ptz = infer_physical_timezone(
                        city=place.city or place.name,
                        lat=place.lat,
                        lng=place.lng,
                        fallback=place.timezone or "UTC",
                    )
                    if fixed_ptz and fixed_ptz != place.timezone:
                        self.storage.upsert_place(replace(place, timezone=fixed_ptz))
                        repaired_places += 1

        reconciled_aliases: dict[str, int] = {}
        try:
            aliases_map = self._role_aliases()
            reconcile_fn = getattr(self.storage, "reconcile_aliased_role_footprints", None)
            if callable(reconcile_fn) and isinstance(aliases_map, Mapping):
                for alias_rid, canon_rid in aliases_map.items():
                    if alias_rid and canon_rid and alias_rid != canon_rid:
                        migrated = reconcile_fn(str(alias_rid), str(canon_rid))
                        if migrated.get("total", 0) > 0:
                            reconciled_aliases[f"{alias_rid}->{canon_rid}"] = int(migrated["total"])
        except Exception as exc:
            diagnostics.logger.debug("Aliased role footprint reconcile skipped: %s", type(exc).__name__)

        if removed_orphans or repaired_worlds or repaired_places or reconciled_aliases:
            diagnostics.logger.info(
                "Map data hygiene complete (orphans=%d worlds_tz=%d places_tz=%d aliased_rows=%d)",
                len(removed_orphans),
                len(repaired_worlds),
                repaired_places,
                sum(reconciled_aliases.values()),
            )
        return {
            "removed_orphan_presences": removed_orphans,
            "repaired_world_timezones": repaired_worlds,
            "repaired_place_timezones": repaired_places,
            "reconciled_aliased_footprints": reconciled_aliases,
        }

    # ------------------------------------------------- Laya Control Center Cross-Plugin Hook
    def laya_gate_status_snapshot(self, *, role_id: str | None = None) -> dict[str, Any]:
        """Read-only duck-typed snapshot for ``private_companion`` Laya Control Center."""
        rid = self.resolve_canonical_role_id(role_id)
        gate_val = (
            "off"
            if str(self.config.get("scene_auto_decision_gate") or "auto_jev").strip().lower() == "off"
            else "auto_jev"
        )
        cooldown_min = normalize_scene_auto_cooldown(self.config.get("scene_auto_generate_cooldown_minutes", 30))
        daily_limit = normalize_scene_auto_daily_limit(self.config.get("scene_auto_generate_daily_limit", 8))
        auto_status = self.storage.get_scene_auto_art_status(
            rid,
            cooldown_minutes=cooldown_min,
            daily_limit=daily_limit,
        )
        return {
            "detected": True,
            "plugin_id": "astrbot_plugin_map_companion",
            "source": "live_snapshot",
            "scene_auto_decision_gate": gate_val,
            "scene_auto_decision_gate_enabled": gate_val != "off",
            "scene_auto_generate": bool(
                self.config.get("scene_auto_generate", self.config.get("auto_generate_scene_art", False))
            ),
            "scene_auto_generate_cooldown_minutes": cooldown_min,
            "scene_auto_generate_daily_limit": daily_limit,
            "auto_art_status": auto_status,
            "config_path": "autonomy.scene_auto_decision_gate",
            "deep_link": "?config_path=autonomy.scene_auto_decision_gate",
        }

    async def update_laya_gate_settings(self, updates: Mapping[str, Any]) -> dict[str, Any]:
        """Safely update Laya decision gate settings via ``update_settings``."""
        req = dict(updates or {})
        allowed_patch: dict[str, Any] = {}
        if "scene_auto_decision_gate" in req:
            allowed_patch["scene_auto_decision_gate"] = req["scene_auto_decision_gate"]
        elif "scene_auto_decision_gate_enabled" in req:
            allowed_patch["scene_auto_decision_gate"] = "auto_jev" if bool(req["scene_auto_decision_gate_enabled"]) else "off"
        if "scene_auto_generate" in req:
            allowed_patch["scene_auto_generate"] = bool(req["scene_auto_generate"])
        if "scene_auto_generate_cooldown_minutes" in req:
            allowed_patch["scene_auto_generate_cooldown_minutes"] = req["scene_auto_generate_cooldown_minutes"]
        if "scene_auto_generate_daily_limit" in req:
            allowed_patch["scene_auto_generate_daily_limit"] = req["scene_auto_generate_daily_limit"]
        if allowed_patch:
            await self.update_settings({**allowed_patch, "scope": "private"})
        return await asyncio.to_thread(self.laya_gate_status_snapshot)

    def get_scene_auto_art_diagnostics(self, *, role_id: str | None = None) -> dict[str, Any]:
        rid = self.resolve_canonical_role_id(role_id)
        enabled = bool(self.config.get("scene_auto_generate", self.config.get("auto_generate_scene_art", False)))
        gate = (
            "off"
            if str(self.config.get("scene_auto_decision_gate") or "auto_jev").strip().lower() == "off"
            else "auto_jev"
        )
        cooldown_min = normalize_scene_auto_cooldown(self.config.get("scene_auto_generate_cooldown_minutes", 30))
        daily_limit = normalize_scene_auto_daily_limit(self.config.get("scene_auto_generate_daily_limit", 8))
        st = self.storage.get_scene_auto_art_status(
            rid,
            cooldown_minutes=cooldown_min,
            daily_limit=daily_limit,
        )
        return {
            **st,
            "enabled": enabled,
            "decision_gate": gate,
            "cooldown_minutes": cooldown_min,
            "status_label": (
                "未开启自动绘景"
                if not enabled
                else (st.get("last_skip_reason_zh") or ("已就绪" if st.get("remaining_today", 0) > 0 else "今日额度已用完"))
            ),
        }

    # ------------------------------------------------- M3: Legacy Footprint Recovery
    def get_legacy_footprints_status(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() != "private":
            return {"total": 0, "counts": {}, "can_claim": False}
        rid = self.resolve_canonical_role_id(role_id)
        info = self.storage.inspect_unclaimed_legacy_footprints(role_id=rid, world_id=world_id)
        owner = self.private_owner(rid)
        can_claim = bool(owner and info.get("total", 0) > 0 and self._is_single_bound_private_owner(rid))
        return {
            **info,
            "role_id": rid,
            "can_claim": can_claim,
        }

    def _is_single_bound_private_owner(self, role_id: str) -> bool:
        """Strictly verify single-bound private owner guard before claiming ownerless legacy rows."""
        owner = self.private_owner(role_id)
        if not owner:
            return False
        binding = self._private_chat_binding_info()
        if not isinstance(binding, Mapping) or not binding.get("host_connected"):
            # Standalone single-owner local DB: require exactly one world owner in SQLite
            world_owners = {w.role_id for w in self.storage.list_worlds() if w.role_id}
            return len(world_owners) <= 1 or role_id in world_owners
        perms = binding.get("permissions")
        if isinstance(perms, Mapping):
            reason = str(perms.get("reason") or "").strip().lower()
            if reason == "ambiguous_target":
                return False
            if perms.get("bound") is False:
                return False
        return bool(binding.get("bound", True))

    def claim_legacy_footprints(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Idempotently claim legacy ``owner_key=''`` footprints for the verified private owner."""
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊主人窗口可以认领历史足迹。")
        rid = self.resolve_canonical_role_id(role_id)
        if not self._is_single_bound_private_owner(rid):
            raise PermissionError("当前存在未绑定或多目标窗口，请先确认唯一私聊主人身份后再认领历史足迹。")
        owner = self.private_owner(rid)
        if not owner:
            raise ValueError("当前窗口主人身份不可用，请刷新后重试。")
        res = self.storage.claim_legacy_footprints(
            role_id=rid,
            owner_key=owner,
            world_id=world_id,
            photo_pins_dir=self.data_dir / "photo_pins",
        )
        if res.get("claimed_total", 0) > 0:
            self.publish_sse_event("album_updated", {"action": "legacy_claimed", "claimed": res["claimed"]})
            self.publish_sse_event(
                "legacy_claimed",
                {"claimed_total": res["claimed_total"], "claimed": res["claimed"], "role_id": rid},
            )
            self._schedule_broadcast("scene_update", {"legacy_claimed": res["claimed_total"], "role_id": rid})
        return res

    # ------------------------------------------------- #5: 3-5 Day Micro-Story Arcs (1-Shot LLM + Cached Fallback)
    def _story_arc_setting_key(self, role_id: str, world_id: str) -> str:
        owner = self.private_owner(role_id) or "standalone"
        return f"story_arc_v2:{owner}:{role_id}:{world_id}"

    def _legacy_story_arc_setting_key(self, role_id: str, world_id: str) -> str:
        owner = self.private_owner(role_id) or "standalone"
        return f"story_arc_v1:{owner}:{role_id}:{world_id}"

    def _is_story_arc_night_or_sleep(
        self,
        *,
        role_id: str,
        place: PlaceNode | None = None,
        comp_snap: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
    ) -> bool:
        try:
            sleep_st = self._resolve_sleep_state(role_id, snapshot=comp_snap, observe_only=True)
            if sleep_st.get("is_sleeping"):
                return True
        except Exception:
            pass
        if place is not None:
            try:
                eff_tz = self._resolve_role_display_timezone(place, snapshot=comp_snap)
                local_dt = get_local_time_info(eff_tz, now_utc).get("local_dt")
                if local_dt is not None and (local_dt.hour >= 23 or local_dt.hour < 6):
                    return True
            except Exception:
                pass
        return False

    def _collect_story_grounding_sync(
        self,
        world: World,
        *,
        comp_snap: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        snap = dict(comp_snap) if isinstance(comp_snap, Mapping) else (self._get_companion_snapshot_safe(role_id=world.role_id) or {})
        prof = self._connected_role_profile()
        persona_text = str(
            prof.get("persona_text")
            or prof.get("persona")
            or snap.get("persona_brief")
            or snap.get("persona_summary")
            or ""
        ).strip()
        role_name = str(prof.get("role_name") or snap.get("role_name") or world.role_name or "").strip()
        today_cal = snap.get("today_calendar_items")
        schedule_items = [dict(x) for x in today_cal if isinstance(x, Mapping)] if isinstance(today_cal, (list, tuple)) else []
        schedule_titles = [
            str(it.get("title") or it.get("summary") or "").strip()
            for it in schedule_items
            if str(it.get("title") or it.get("summary") or "").strip()
        ]
        last_dream = dict(snap["last_dream"]) if isinstance(snap.get("last_dream"), Mapping) else None
        role_state = snap.get("role_state") if isinstance(snap.get("role_state"), Mapping) else {}
        role_mood = str(role_state.get("mood_summary") or snap.get("mood_label") or "").strip()
        local_mems = self.storage.list_place_memories(world.world_id, include_private=True, limit=5, role_id=world.role_id)
        local_snippets = [
            f"{m.title}：{m.content}" if (m.title and m.title not in m.content) else (m.content or m.title)
            for m in local_mems
            if (m.content or m.title)
        ]
        return {
            "role_name": role_name,
            "persona_text": persona_text,
            "today_schedule": schedule_items,
            "schedule_titles": schedule_titles,
            "last_dream": last_dream,
            "role_mood": role_mood,
            "local_memories": local_snippets,
            "comp_snap": snap,
        }

    async def _generate_and_save_llm_story_arc(
        self,
        *,
        world: World,
        places: list[PlaceNode],
        place: PlaceNode | None = None,
        previous_title: str = "",
        now_utc: datetime | None = None,
    ) -> dict[str, Any] | None:
        llm_fn = getattr(self, "_llm_callable", None)
        if not callable(llm_fn) or not places:
            return None
        ground = await asyncio.to_thread(self._collect_story_grounding_sync, world)
        memories: list[str] = list(ground["local_memories"])
        bot_profile = ""
        grounding_fn = getattr(self, "_story_grounding_fn", None)
        if callable(grounding_fn):
            try:
                ext = grounding_fn(
                    role_id=world.role_id,
                    world_id=world.world_id,
                    city=str((place.city if place else "") or (world.default_city or {}).get("name") or ""),
                    scope="private",
                    limit=5,
                )
                if inspect.isawaitable(ext):
                    ext = await asyncio.wait_for(ext, timeout=2.5)
                if isinstance(ext, Mapping):
                    ext_mems = [str(m).strip() for m in (ext.get("memories") or []) if str(m).strip()]
                    if ext_mems:
                        memories = list(dict.fromkeys([*ext_mems, *memories]))[:5]
                    bot_profile = str(ext.get("bot_profile") or "").strip()
            except Exception as exc:
                diagnostics.logger.debug("Story grounding bridge read skipped: %s", type(exc).__name__)
        def _resolve_story_weather_and_tz() -> tuple[Any, str]:
            default_tz = str((world.default_city or {}).get("timezone") or "Asia/Shanghai")
            if place is None:
                return None, default_tz
            eff_tz = self._resolve_role_display_timezone(place, snapshot=ground["comp_snap"])
            try:
                w_obj = self._resolve_host_weather_if_fresh(
                    world=world,
                    place=place,
                    eff_tz=eff_tz,
                    companion_snapshot=ground["comp_snap"],
                ) or self.weather_service.get_weather_sync(
                    lat=place.lat,
                    lng=place.lng,
                    tz_name=eff_tz,
                    city=place.city or place.name,
                    world_mode=world.mode,
                    cache_key=self._weather_cache_key(world, place, eff_tz),
                )
            except Exception:
                w_obj = None
            return w_obj, eff_tz

        weather_obj, eff_arc_tz = await asyncio.to_thread(_resolve_story_weather_and_tz)
        llm_arc = await generate_llm_story_arc(
            llm_fn,
            world=world,
            places=places,
            role_name=ground["role_name"],
            persona_text=ground["persona_text"],
            bot_profile=bot_profile,
            memory_snippets=memories,
            today_schedule=ground["today_schedule"],
            last_dream=ground["last_dream"],
            weather=weather_obj,
            role_mood=ground["role_mood"],
            previous_title=previous_title,
            now_utc=now_utc,
            tz_name=eff_arc_tz,
        )
        if llm_arc is None:
            return None
        key = self._story_arc_setting_key(world.role_id, world.world_id)
        await asyncio.to_thread(self.storage.save_setting, key, llm_arc)
        return llm_arc

    def _schedule_llm_story_arc_upgrade(self, world: World, places: list[PlaceNode], place: PlaceNode | None, arc_id: str) -> None:
        """Fire at most ONE background 1-shot LLM upgrade for a fallback template arc (zero boot latency)."""
        if not callable(getattr(self, "_llm_callable", None)) or not places:
            return
        dedup_key = f"{world.role_id}:{world.world_id}:{arc_id}"
        inflight = getattr(self, "_story_arc_llm_inflight", None)
        attempted = getattr(self, "_story_arc_llm_attempted", None)
        if inflight is None or attempted is None or dedup_key in inflight or dedup_key in attempted:
            return
        loop = getattr(self, "_main_event_loop", None)
        if loop is None or loop.is_closed() or not loop.is_running():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
        inflight.add(dedup_key)
        attempted.add(dedup_key)

        async def _run_upgrade() -> None:
            try:
                llm_arc = await self._generate_and_save_llm_story_arc(world=world, places=places, place=place)
                if llm_arc is not None:
                    is_night = self._is_story_arc_night_or_sleep(role_id=world.role_id, place=place)
                    self.publish_sse_event("story_arc_updated", serialize_story_arc_summary(llm_arc, is_night_or_sleep=is_night))
            except Exception as exc:
                diagnostics.logger.debug("Background LLM story arc upgrade skipped: %s", type(exc).__name__)
            finally:
                inflight.discard(dedup_key)

        try:
            asyncio.run_coroutine_threadsafe(_run_upgrade(), loop)
        except RuntimeError:
            inflight.discard(dedup_key)

    def _load_story_arc_setting_sync(
        self, role_id: str, world_id: str, *, require_grounded_legacy: bool = False
    ) -> tuple[str, str, Any, bool]:
        """Load active story arc setting with transparent :standalone: orphan adoption."""
        key = self._story_arc_setting_key(role_id, world_id)
        standalone_key = f"story_arc_v2:standalone:{role_id}:{world_id}"
        raw = self.storage.get_setting(key)
        adopted_standalone = False
        if not isinstance(raw, Mapping) and key != standalone_key:
            orphan = self.storage.get_setting(standalone_key)
            if isinstance(orphan, Mapping) and orphan.get("world_id") == world_id:
                raw = orphan
                adopted_standalone = True
        if not isinstance(raw, Mapping):
            raw = self.storage.get_setting(self._legacy_story_arc_setting_key(role_id, world_id))
            if require_grounded_legacy and isinstance(raw, Mapping) and raw.get("grounding_source") != "llm_persona_memory":
                raw = None
        return key, standalone_key, raw, adopted_standalone

    def _retire_standalone_story_arc_sync(self, key: str, standalone_key: str) -> None:
        if key != standalone_key and self.storage.get_setting(standalone_key) is not None:
            del_fn = getattr(self.storage, "delete_setting", None)
            if callable(del_fn):
                del_fn(standalone_key)
            else:
                self.storage.save_setting(standalone_key, None)

    def _ensure_story_arc_sync(
        self,
        world: World,
        places: list[PlaceNode] | None = None,
        *,
        now_utc: datetime | None = None,
        place: PlaceNode | None = None,
        schedule_llm_upgrade: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        pl = places if places is not None else self.storage.list_places(world.world_id)
        key, standalone_key, raw, adopted_standalone = self._load_story_arc_setting_sync(
            world.role_id, world.world_id, require_grounded_legacy=True
        )
        ground = self._collect_story_grounding_sync(world)
        ref_place = place or (pl[0] if pl else None)
        eff_tz = (
            self._resolve_role_display_timezone(ref_place, snapshot=ground["comp_snap"])
            if ref_place is not None
            else str((world.default_city or {}).get("timezone") or "Asia/Shanghai")
        )
        arc, changed = sync_story_arc_for_time(
            raw,
            world=world,
            places=pl,
            now_utc=now_utc,
            persona_text=ground["persona_text"],
            schedule_titles=ground["schedule_titles"],
            tz_name=eff_tz,
        )
        if changed or adopted_standalone or not isinstance(raw, Mapping):
            self.storage.save_setting(key, arc)
        # Cleanly retire any lingering :standalone: orphan key once owner-scoped key is active
        self._retire_standalone_story_arc_sync(key, standalone_key)
        if schedule_llm_upgrade and arc.get("grounding_source") != "llm_persona_memory":
            self._schedule_llm_story_arc_upgrade(world, pl, place, str(arc.get("arc_id") or ""))
        return arc, changed

    def get_story_arc(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() == "group":
            return serialize_story_arc_summary(None)
        rid, world, _, place = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        arc, _ = self._ensure_story_arc_sync(world, place=place)
        is_night = self._is_story_arc_night_or_sleep(role_id=rid, place=place)
        return serialize_story_arc_summary(arc, is_night_or_sleep=is_night)

    async def advance_story_arc(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        start_new: bool = False,
        scope: str = "private",
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊窗口可以推进微剧情弧。")

        def _load_ctx():
            rid, world, pres, place = self.resolve_active_context(
                role_id=role_id, world_id=world_id, auto_advance_commute=False
            )
            places = self.storage.list_places(world.world_id)
            key, standalone_key, prev, _ = self._load_story_arc_setting_sync(rid, world.world_id)
            return rid, world, pres, place, places, key, standalone_key, prev

        rid, world, pres, place, places, key, standalone_key, prev = await asyncio.to_thread(_load_ctx)
        prev_chapters = prev.get("chapters") if isinstance(prev, Mapping) else None
        cur_idx = int((prev or {}).get("current_chapter_index") or 0) if isinstance(prev, Mapping) else 0
        rotating_to_new = bool(
            start_new
            or not isinstance(prev_chapters, list)
            or not prev_chapters
            or (cur_idx + 1 >= len(prev_chapters))
        )

        nxt: dict[str, Any] | None = None
        if rotating_to_new and callable(getattr(self, "_llm_callable", None)):
            nxt = await self._generate_and_save_llm_story_arc(
                world=world,
                places=places,
                place=place,
                previous_title=str((prev or {}).get("title") or ""),
            )

        if nxt is None:
            def _adv_fallback():
                ground = self._collect_story_grounding_sync(world)
                eff_tz = (
                    self._resolve_role_display_timezone(place, snapshot=ground["comp_snap"])
                    if place is not None
                    else str((world.default_city or {}).get("timezone") or "Asia/Shanghai")
                )
                out = advance_story_arc_chapter(
                    prev,
                    world=world,
                    places=places,
                    start_new=start_new,
                    persona_text=ground["persona_text"],
                    schedule_titles=ground["schedule_titles"],
                    tz_name=eff_tz,
                )
                self.storage.save_setting(key, out)
                self._retire_standalone_story_arc_sync(key, standalone_key)
                return out

            nxt = await asyncio.to_thread(_adv_fallback)
        else:
            await asyncio.to_thread(self._retire_standalone_story_arc_sync, key, standalone_key)

        is_night = await asyncio.to_thread(self._is_story_arc_night_or_sleep, role_id=rid, place=place)
        summary = serialize_story_arc_summary(nxt, is_night_or_sleep=is_night)
        self.publish_sse_event("story_arc_updated", summary)
        # Smart M5 wake-up on story arc chapter transition (non-blocking, respects toggle/cooldown/budget)
        snap = await self._build_snapshot_async(world=world, presence=pres, place=place, scope_kind="private")
        await self._maybe_trigger_auto_scene_art(
            role_id=rid,
            place_id=place.place_id,
            snapshot=snap,
            reason="story_arc_transition",
            scope="private",
        )
        return summary

    # ------------------------------------------------- #2: Real Steps Illuminate Tour Fog
    def _step_ledger_key(self, role_id: str, world_id: str) -> str:
        owner = self.private_owner(role_id) or "standalone"
        return f"step_fog_ledger_v1:{owner}:{role_id}:{world_id}"

    def get_step_fog_progress(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() != "private":
            return {"today_steps": 0, "cumulative_steps": 0, "total_stops": 0, "unlocked_count": 0, "next_milestone": None, "milestones": []}
        rid, world, _, place = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        places = self.storage.list_places(world.world_id)
        ledger = self.storage.get_setting(self._step_ledger_key(rid, world.world_id), {})
        return compute_step_fog_milestones(world, places, current_place=place, ledger=ledger)

    def sync_health_steps(
        self,
        *,
        daily_steps: int | None = None,
        cumulative_steps: int | None = None,
        date_key: str = "",
        source: str = "health_connect",
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Ingest Android Health Connect steps & illuminate newly reached tour fog milestones."""
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊主人窗口可以同步步数点亮迷雾。")
        rid, world, _, place = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        places = self.storage.list_places(world.world_id)
        places_by_id = {p.place_id: p for p in places}
        key = self._step_ledger_key(rid, world.world_id)
        prev_ledger = self.storage.get_setting(key, {})
        updated_ledger = apply_step_sync_to_ledger(
            prev_ledger,
            daily_steps=daily_steps,
            cumulative_steps=cumulative_steps,
            date_key=date_key,
            source=source,
        )
        progress = compute_step_fog_milestones(world, places, current_place=place, ledger=updated_ledger)
        unlocked_map = dict(updated_ledger.get("unlocked_stops") or {})
        newly_unlocked: list[dict[str, Any]] = []
        now_iso = utc_now_iso()
        new_discovered = list(world.discovered_place_ids)

        for ms in progress["milestones"]:
            pid = ms["place_id"]
            if ms["unlocked"] and pid not in unlocked_map:
                target_place = places_by_id.get(pid)
                if target_place is None:
                    continue
                # Clear fog on the milestone place!
                promoted, _ = record_visit(target_place, increment=1)
                self.storage.upsert_place(promoted)
                if pid not in new_discovered:
                    new_discovered.append(pid)

                voice_hint = f"和你并肩走满 {ms['target_steps']:,} 步，{promoted.name}的迷雾终于散开了。"
                postcard_id = ""
                try:
                    alb = self.storage.add_travel_album_entry(
                        {
                            "entry_id": new_id("alb_step"),
                            "world_id": world.world_id,
                            "place_id": promoted.place_id,
                            "place_name": promoted.name,
                            "city": promoted.city or promoted.region_name or "",
                            "caption": voice_hint,
                            "mood_label": "欣喜",
                            "mood_summary": f"同行步数解锁 · {ms['target_steps']:,} 步纪念明信片",
                            "created_at": now_iso,
                            "capture": {
                                "postcard_kind": "step_milestone",
                                "milestone_steps": ms["target_steps"],
                                "voice_note_hint": voice_hint,
                            },
                        },
                        role_id=rid,
                    )
                    postcard_id = str(alb.get("entry_id") or "")
                    if postcard_id:
                        vkey = self._voice_notes_setting_key(rid, world.world_id)
                        vprev = self.storage.get_setting(vkey, {})
                        vmap = dict(vprev) if isinstance(vprev, Mapping) else {}
                        vmap[f"album:{postcard_id}"] = {
                            "voice_text": voice_hint,
                            "voice_note_url": "",
                            "voice_duration_sec": 3.5,
                            "updated_at": now_iso,
                        }
                        self.storage.save_setting(vkey, vmap)
                except Exception as exc:
                    diagnostics.logger.debug("Step milestone album entry skipped: %s", type(exc).__name__)

                stop_rec = {
                    "place_id": pid,
                    "place_name": promoted.name,
                    "city": promoted.city or promoted.region_name or "",
                    "target_steps": ms["target_steps"],
                    "steps_at_unlock": updated_ledger["cumulative_steps"],
                    "unlocked_at": now_iso,
                    "postcard_id": postcard_id,
                    "voice_note_hint": voice_hint,
                }
                unlocked_map[pid] = stop_rec
                newly_unlocked.append(stop_rec)

        updated_ledger["unlocked_stops"] = unlocked_map
        self.storage.save_setting(key, updated_ledger)

        if newly_unlocked:
            next_disc = resolve_discovered_place_ids(
                self.storage.list_places(world.world_id),
                existing_ids=new_discovered,
                current_place_id=place.place_id,
            )
            world = replace(world, discovered_place_ids=next_disc)
            self.storage.upsert_world(world)
            self.publish_sse_event("step_fog_unlocked", {"newly_unlocked": newly_unlocked, "role_id": rid})
            self.publish_sse_event("album_updated", {"action": "step_milestone", "count": len(newly_unlocked)})

        final_progress = compute_step_fog_milestones(
            world, self.storage.list_places(world.world_id), current_place=place, ledger=updated_ledger
        )
        return {
            "ok": True,
            "today_steps": final_progress["today_steps"],
            "cumulative_steps": final_progress["cumulative_steps"],
            "newly_unlocked": newly_unlocked,
            "fog_progress": final_progress,
        }

    # ------------------------------------------------- #3: Dual-City Real Resonance
    def get_dual_city_resonance(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        snapshot: Any | None = None,
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() != "private":
            return {"active": False, "primary": None, "events": [], "porch_light_on": False}
        rid, world, pres, place = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        snap = snapshot if snapshot is not None else self._build_snapshot_sync(
            world=world, presence=pres, place=place, scope_kind="private", skip_host_reentry=True
        )
        live_ctx = self._active_user_live_context()
        user_home = self._user_home_dict()
        user_tz = str((user_home or {}).get("timezone") or self.config.get("user_home_timezone") or "Asia/Shanghai")
        user_local = get_local_time_info(user_tz)
        user_hour = int(user_local["local_dt"].hour) if user_local and user_local.get("local_dt") else None
        user_weather = None
        if isinstance(snap.distance_arc, Mapping):
            user_weather = snap.distance_arc.get("user_weather")
        if not user_weather and isinstance(live_ctx, Mapping):
            user_weather = live_ctx.get("weather")
        return evaluate_dual_city_resonance(
            role_name=snap.role_name,
            role_city=snap.city or str((world.default_city or {}).get("name") or ""),
            role_weather=snap.weather,
            user_city=str((user_home or {}).get("city") or ""),
            user_weather=user_weather,
            user_live_context=live_ctx,
            user_home=user_home,
            user_local_hour=user_hour,
            scope="private",
        )

    def _emit_dual_city_resonance_signals(
        self,
        resonance: Mapping[str, Any],
        *,
        role_id: str,
        world_id: str,
        place_id: str,
    ) -> list[dict[str, Any]]:
        """Emit deduplicated daily afterglow/proactive seeds for active dual-city resonance events."""
        if not resonance.get("active"):
            return []
        emitted: list[dict[str, Any]] = []
        dedup_key = f"dual_city_res_dedup_v1:{self.private_owner(role_id) or 'standalone'}:{role_id}"
        seen = self.storage.get_setting(dedup_key, {})
        seen_map = dict(seen) if isinstance(seen, Mapping) else {}
        afterglow_fn = getattr(self, "_cep_afterglow_fn", None)
        changed = False
        for ev in resonance.get("events") or []:
            ek = str(ev.get("event_key") or "")
            if not ek or ek in seen_map:
                continue
            seen_map[ek] = utc_now_iso()
            changed = True
            cand = ProactiveCandidate(
                candidate_id=new_id("map_res"),
                role_id=role_id,
                source_owner="map.resonance",
                thought_origin="dual_city_resonance",
                event_type=str(ev.get("kind") or "dual_city_resonance"),
                title=str(ev.get("badge") or ev.get("title") or "双城同频"),
                detail=str(ev.get("detail") or ""),
                note="基于真实双城天气或晚归状态触发，可轻声问候。",
                place_id=place_id,
                occurred_at=utc_now_iso(),
                expires_at="",
                resonance_score=0.86,
            )
            self.storage.add_proactive_candidate(cand, world_id=world_id)
            if callable(afterglow_fn):
                try:
                    afterglow_fn(
                        event_id=f"map_res:{ek}:{world_id}",
                        kind=f"dual_city_{ev.get('kind', 'resonance')}",
                        summary=str(ev.get("detail") or ev.get("title") or ""),
                        mood_cue="warm",
                        ttl_seconds=10800,
                        metadata={"kind": ev.get("kind"), "user_city": ev.get("user_city"), "role_city": ev.get("role_city")},
                        role_id=role_id,
                        scope="private",
                    )
                except Exception:
                    pass
            emitted.append(dict(ev))
        if changed:
            # Keep last 30 dedup entries only
            if len(seen_map) > 30:
                keep = sorted(seen_map.keys())[-30:]
                seen_map = {k: seen_map[k] for k in keep}
            self.storage.save_setting(dedup_key, seen_map)
        return emitted

    # ------------------------------------------------- #1: Atmospheric Window & 3 Micro-Interactions
    def _window_recent_key(self, role_id: str) -> str:
        owner = self.private_owner(role_id) or "standalone"
        return f"window_interactions_v1:{owner}:{role_id}"

    @role_scoped
    async def get_atmospheric_window(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Light-first atmospheric window payload (zero heavy 3D/WebGL data required!)."""
        eff_scope = "group" if str(scope or "private").strip().lower() == "group" else "private"
        is_group = eff_scope == "group"

        def _load_ctx():
            r_id, w, pres, pl = self.resolve_active_context(role_id=role_id, world_id=world_id)
            if is_group:
                pres, pl, _ = self._sanitize_group_context(w, pres, pl)
                return r_id, w, pres, pl, {}
            return r_id, w, pres, pl, self._get_companion_snapshot_safe(role_id=r_id)

        rid, world, presence, place, comp_snap = await asyncio.to_thread(_load_ctx)
        snap = await self._build_snapshot_async(
            world=world,
            presence=presence,
            place=place,
            scope_kind=eff_scope,
            companion_snapshot=comp_snap,
            compact=True,
        )

        def _assemble():
            snap_dict = public_snapshot(snap.to_dict()) if is_group else snap.to_dict()
            places = self.storage.list_places(world.world_id)
            arc_summary = serialize_story_arc_summary(None)
            contextual_line = (
                str(snap_dict.get("status_line") or snap_dict.get("activity") or "")
                if is_group
                else (snap.status_line or snap.activity or "")
            )
            if not is_group:
                arc_state, _ = self._ensure_story_arc_sync(world, places, place=place)
                is_night_story = self._is_story_arc_night_or_sleep(role_id=rid, place=place, comp_snap=comp_snap)
                arc_summary = serialize_story_arc_summary(arc_state, is_night_or_sleep=is_night_story)
                recent_logs = self.storage.list_journey_logs(world.world_id, limit=5, include_private=True)
                recent_slices = [lg.slice_text for lg in recent_logs if lg.slice_text]
                sched_title = str((comp_snap.get("active_calendar_item") or {}).get("title") or "") if isinstance(comp_snap.get("active_calendar_item"), Mapping) else ""
                arc_line = render_story_arc_line(
                    arc_state,
                    place=place,
                    weather=snap.weather,
                    schedule_title=sched_title,
                    recent_slices=recent_slices,
                    is_night_or_sleep=is_night_story,
                    places_by_id={p.place_id: p for p in places},
                )
                if arc_line and (not contextual_line or contextual_line in recent_slices):
                    contextual_line = arc_line

            recent_inter = {} if is_group else (self.storage.get_setting(self._window_recent_key(rid), {}) or {})
            resonance = (
                {"active": False, "primary": None, "events": [], "porch_light_on": False}
                if is_group
                else self.get_dual_city_resonance(role_id=rid, world_id=world.world_id, scope="private", snapshot=snap)
            )
            step_fog = (
                {"today_steps": 0, "cumulative_steps": 0, "total_stops": 0, "unlocked_count": 0, "next_milestone": None}
                if is_group
                else self.get_step_fog_progress(role_id=rid, world_id=world.world_id, scope="private")
            )
            legacy_info = (
                {"total": 0, "can_claim": False}
                if is_group
                else self.get_legacy_footprints_status(role_id=rid, world_id=world.world_id, scope="private")
            )
            auto_art = None if is_group else self.get_scene_auto_art_diagnostics(role_id=rid)
            scene_art = None if is_group else self._scene_art_meta(snap)
            av = None if is_group else self._avatar_meta(role_id=world.role_id, role_name=world.role_name)
            return {
                "scope": eff_scope,
                "role_id": rid,
                "role_name": str(snap_dict.get("role_name") or snap.role_name),
                "world_id": world.world_id,
                "world_name": world.name,
                "place_id": str(snap_dict.get("place_id") or "") if is_group else snap.place_id,
                "place_name": str(snap_dict.get("place_name") or "") if is_group else snap.place_name,
                "city": str(snap_dict.get("city") or "") if is_group else snap.city,
                "room_id": None if is_group else snap.room_id,
                "room_name": "" if is_group else snap.room_name,
                "indoor_or_outdoor": str(snap_dict.get("indoor_or_outdoor") or snap.indoor_or_outdoor),
                "solar_phase": str(snap_dict.get("solar_phase") or snap.solar_phase),
                "local_time_label": str(snap_dict.get("local_time_label") or snap.local_time_label),
                "timezone": str(snap_dict.get("timezone") or snap.timezone),
                "weather": (
                    dict(snap_dict.get("weather") or {})
                    if is_group
                    else (dict(snap.weather) if isinstance(snap.weather, Mapping) else {})
                ),
                "mood": "" if is_group else snap.mood,
                "mood_label": "" if is_group else snap.mood_label,
                "co_present": False if is_group else bool(snap.co_present),
                "contextual_line": contextual_line,
                "porch_light_on": bool(resonance.get("porch_light_on")),
                "ambient_soundscape": (
                    {"playing": False, "track": "mute", "track_label": "静音", "updated_at": ""}
                    if is_group
                    else self.get_ambient_soundscape(role_id=rid, world_id=world.world_id)
                ),
                "avatar": av,
                "scene_art": scene_art,
                "auto_art_status": auto_art,
                "interactions": [] if is_group else list_window_interaction_descriptors(recent_inter),
                "story_arc": arc_summary,
                "dual_city_resonance": resonance,
                "step_fog": {
                    "today_steps": step_fog.get("today_steps", 0),
                    "cumulative_steps": step_fog.get("cumulative_steps", 0),
                    "unlocked_count": step_fog.get("unlocked_count", 0),
                    "total_stops": step_fog.get("total_stops", 0),
                    "next_milestone": step_fog.get("next_milestone"),
                },
                "unclaimed_legacy_footprints": legacy_info,
            }

        return await asyncio.to_thread(_assemble)

    @role_scoped
    async def perform_window_interaction(
        self,
        *,
        action: str,
        note: str = "",
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute one of the 3 Atmospheric Window micro-interactions & write CEP v2 ``afterglow.record``."""
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊窗口可以进行小窗微互动。")

        rid, world, presence, place = await asyncio.to_thread(
            self.resolve_active_context, role_id, world_id, auto_advance_commute=False
        )
        snap = await self._build_snapshot_async(
            world=world, presence=presence, place=place, scope_kind="private", compact=True
        )
        spec_payload = build_window_interaction_payload(action, snap=snap, note=note)

        # Persist recent interaction timestamp
        def _record_local():
            key = self._window_recent_key(rid)
            prev = self.storage.get_setting(key, {})
            rec = dict(prev) if isinstance(prev, Mapping) else {}
            rec[spec_payload["action"]] = spec_payload["occurred_at"]
            self.storage.save_setting(key, rec)
            updated_pres = replace(
                presence,
                mood=spec_payload["mood_cue"],
                status_line=spec_payload["reaction_line"],
                updated_at=utc_now_iso(),
            )
            self.storage.upsert_presence(updated_pres)
            return updated_pres

        updated_pres = await asyncio.to_thread(_record_local)

        # Write real CEP v2 afterglow.record so companion mentions it naturally in chat!
        afterglow_res: dict[str, Any] = {"ok": False, "reason": "afterglow_hook_unwired"}
        afterglow_fn = getattr(self, "_cep_afterglow_fn", None)
        if callable(afterglow_fn):
            try:
                raw_ag = await asyncio.to_thread(
                    afterglow_fn,
                    event_id=spec_payload["event_id"],
                    kind=spec_payload["afterglow_kind"],
                    summary=spec_payload["summary"],
                    mood_cue=spec_payload["mood_cue"],
                    ttl_seconds=spec_payload["ttl_seconds"],
                    metadata=spec_payload["metadata"],
                    user_id=str(user_id or ""),
                    role_id=rid,
                    scope="private",
                )
                if inspect.isawaitable(raw_ag):
                    raw_ag = await raw_ag
                afterglow_res = dict(raw_ag) if isinstance(raw_ag, Mapping) else {"ok": bool(raw_ag)}
            except Exception as exc:
                afterglow_res = {"ok": False, "reason": type(exc).__name__}

        next_snap = await self._build_snapshot_async(
            world=world, presence=updated_pres, place=place, scope_kind="private", compact=True
        )
        self._schedule_broadcast(
            "window_interaction",
            {
                "action": spec_payload["action"],
                "label": spec_payload["label"],
                "icon": spec_payload["icon"],
                "reaction_line": spec_payload["reaction_line"],
                "afterglow_ok": bool(afterglow_res.get("ok")),
                "scene_snapshot": next_snap.to_dict(),
            },
        )
        return {
            "ok": True,
            "action": spec_payload["action"],
            "label": spec_payload["label"],
            "icon": spec_payload["icon"],
            "reaction_line": spec_payload["reaction_line"],
            "summary": spec_payload["summary"],
            "event_id": spec_payload["event_id"],
            "afterglow": afterglow_res,
            "scene_snapshot": next_snap.to_dict(),
        }

    # ------------------------------------------------- #4: Audio Postcard Wall & 4x2 Polaroid Widget API
    def _voice_notes_setting_key(self, role_id: str, world_id: str) -> str:
        owner = self.private_owner(role_id) or "standalone"
        return f"postcard_voice_notes_v1:{owner}:{role_id}:{world_id}"

    def get_postcard_feed(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        limit: int = 24,
        offset: int = 0,
        widget: bool = False,
    ) -> dict[str, Any]:
        is_group = str(scope or "private").strip().lower() == "group"
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        places = self._visible_places(world.world_id, is_group=is_group)
        places_by_id = {p.place_id: p for p in places}
        allowed_place_ids = set(places_by_id) if is_group else None
        photo_pins = [
            p.to_dict()
            for p in self._filter_real_photo_pins(
                self.storage.list_photo_pins(world.world_id, role_id=rid, include_private=not is_group, limit=120)
            )
            if allowed_place_ids is None or p.place_id in allowed_place_ids
        ]
        album_entries: list[dict[str, Any]] = []
        if not is_group:
            rows, _ = self.storage.list_travel_album(
                world_id=world.world_id,
                limit=120,
                offset=0,
                role_id=self._album_role_id(world.world_id, explicit_role_id=rid),
            )
            album_entries = rows
        vmap = {} if is_group else (self.storage.get_setting(self._voice_notes_setting_key(rid, world.world_id), {}) or {})
        unclaimed = (
            0
            if is_group
            else int(self.storage.inspect_unclaimed_legacy_footprints(role_id=rid, world_id=world.world_id).get("total") or 0)
        )
        feed = build_unified_postcard_feed(
            photo_pins=photo_pins,
            album_entries=album_entries,
            places_by_id=places_by_id,
            voice_notes_map=vmap,
            limit=3 if widget else limit,
            offset=0 if widget else offset,
            unclaimed_legacy_count=unclaimed,
        )
        feed["role_id"] = rid
        feed["role_name"] = world.role_name
        feed["world_id"] = world.world_id
        feed["world_name"] = world.name
        return feed

    def attach_postcard_voice_note(
        self,
        *,
        postcard_id: str,
        voice_text: str = "",
        voice_note_url: str = "",
        voice_duration_sec: float = 0.0,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊窗口可以给明信片添加语音便签。")
        clean_id = str(postcard_id or "").strip()[:120]
        if not clean_id or not clean_id.startswith(("album:", "pin:")):
            raise ValueError("明信片编号格式无效。")
        rid, world, _, _ = self.resolve_active_context(role_id=role_id, world_id=world_id, auto_advance_commute=False)
        key = self._voice_notes_setting_key(rid, world.world_id)
        prev = self.storage.get_setting(key, {})
        vmap = dict(prev) if isinstance(prev, Mapping) else {}
        clean_url = str(voice_note_url or "").strip()[:512]
        if clean_url and not clean_url.startswith(("./", "/", "https://", "http://")):
            raise ValueError("语音链接格式不受支持。")
        entry = {
            "voice_text": str(voice_text or "").strip()[:200],
            "voice_note_url": clean_url,
            "voice_duration_sec": round(max(0.0, min(60.0, float(voice_duration_sec or 0.0))), 1),
            "updated_at": utc_now_iso(),
        }
        vmap[clean_id] = entry
        self.storage.save_setting(key, vmap)
        self.publish_sse_event("album_updated", {"action": "voice_note_attached", "postcard_id": clean_id})
        return {"ok": True, "postcard_id": clean_id, **entry}
