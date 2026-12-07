"""Stage II spatial interaction hooks & bidirectional cottage room-sync mixin.

Mixed into :class:`core.services.indoor_cobuild.IndoorCobuildService`.
Handles:
- ``on_presence_interaction(event)`` for structured native extension events
  (``together`` / ``game`` / ``live`` / ``reality`` — zero keyword word-lists).
- ``companion.room-sync.v1`` bidirectional sync between «陪伴地图» and «陪伴小屋».

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ..coord_transform import haversine_km
from ..indoor_3d_schema import normalize_house_style
from ..presence_fsm import DEFAULT_CO_PRESENT_TTL_MINUTES, compute_co_present_expires_at
from ..room_sync import (
    ROOM_SYNC_SCHEMA,
    build_room_sync_payload as codec_build_room_sync_payload,
    normalize_room_sync_payload,
)
from ..spatial_interaction import (
    build_match_capsule,
    build_spatial_activity,
    compute_weather_delta_care,
    normalize_presence_interaction,
    resolve_spatial_room,
)
from ..world_models import IndoorSpace, PlaceMemory, PlaceNode, new_id, utc_now_iso
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped

logger = logging.getLogger(__name__)


def _finite_coord(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if (-180.0 <= val <= 180.0) else None


class SpatialHooksMixin(MapServiceBase):
    """Structured native-extension spatial hooks & ``companion.room-sync.v1`` orchestration."""

    def _find_home_indoor_space(self, world_id: str, fallback_place: PlaceNode) -> tuple[IndoorSpace | None, PlaceNode]:
        """Resolve the primary home indoor space (falling back to the current place's space)."""
        places = self.storage.list_places(world_id)
        spaces = self.storage.list_indoor_spaces(world_id)
        by_id = {s.space_id: s for s in spaces}
        by_place = {s.place_id: s for s in spaces}
        home_place = next((p for p in places if str(p.kind or "").lower() == "home"), fallback_place)
        for p in (home_place, fallback_place):
            sp = by_id.get(p.indoor_space_id or "") or by_place.get(p.place_id)
            if sp is not None:
                return sp, p
        return (spaces[0], home_place) if spaces else (None, home_place)

    def _active_spatial_activity(self, role_id: str | None = None) -> dict[str, Any] | None:
        """Return active structured ``spatial_activity`` for the bound scope (or None)."""
        key = current_scope()
        act = self._spatial_activities.get(key)
        if act is None and role_id:
            act = self._spatial_activities.get(("", self.scope_role_key(role_id)))
        return dict(act) if isinstance(act, Mapping) and act.get("active", True) else None

    def _active_reality_care(self, role_id: str | None = None) -> dict[str, Any] | None:
        key = current_scope()
        care = self._reality_care_by_scope.get(key)
        if care is None and role_id:
            care = self._reality_care_by_scope.get(("", self.scope_role_key(role_id)))
        return dict(care) if isinstance(care, Mapping) else None

    @role_scoped
    async def on_presence_interaction(self, event: Mapping[str, Any] | None) -> dict[str, Any]:
        """Handle structured spatial events from companion native extensions (0 word-lists).

        Supported ``source`` values:
        - ``together``: move/hint living-room sofa + cozy screening lighting + ``co_present``
        - ``game``: move/hint tea/game table + emit mini memory capsule on match ``end``
        - ``live``: sync room ambient lighting & mood cue
        - ``reality``: compute user-vs-role weather delta care & trigger ``co_present`` when co-located
        """
        interaction = normalize_presence_interaction(event)
        if interaction is None:
            return {"ok": False, "accepted": False, "reason": "unsupported_event"}

        rid, world, presence, current_place = await asyncio.to_thread(
            self.resolve_active_context,
            role_id=interaction.role_id or None,
        )
        scope_key = current_scope()
        spaces = await asyncio.to_thread(self.storage.list_indoor_spaces, world.world_id)
        matched = resolve_spatial_room(interaction.profile, spaces)
        target_space = matched[0] if matched else None
        target_room = matched[1] if matched else None
        anchor = matched[2] if matched else ""

        weather_care: dict[str, Any] | None = None
        co_present_target: bool | None = interaction.profile.co_present if interaction.is_active else False
        mood_updated = False
        capsule_result: dict[str, Any] | None = None

        if interaction.source == "reality":
            loc = interaction.location
            u_lat = _finite_coord(loc.get("lat", loc.get("latitude")))
            u_lng = _finite_coord(loc.get("lng", loc.get("longitude")))
            u_city = str(loc.get("city") or loc.get("district") or "").strip()
            if not u_city and isinstance(self._live_user_context, Mapping):
                u_loc = self._live_user_context.get("location")
                if isinstance(u_loc, Mapping):
                    u_city = str(u_loc.get("city") or "").strip()
                    if u_lat is None:
                        u_lat = _finite_coord(u_loc.get("lat"))
                    if u_lng is None:
                        u_lng = _finite_coord(u_loc.get("lng"))
            dist_km: float | None = None
            if u_lat is not None and u_lng is not None and (current_place.lat or current_place.lng):
                dist_km = haversine_km(u_lat, u_lng, current_place.lat, current_place.lng)
            role_tz = self._resolve_role_display_timezone(current_place)
            role_weather = self.weather_service.get_weather_sync(
                lat=current_place.lat,
                lng=current_place.lng,
                tz_name=role_tz,
                city=current_place.city or current_place.name,
                world_mode=world.mode,
            )
            weather_care = compute_weather_delta_care(
                user_weather=interaction.weather,
                role_weather=role_weather.to_dict(),
                user_city=u_city,
                role_city=current_place.city or current_place.name,
                distance_km=dist_km,
            )
            self._reality_care_by_scope[scope_key] = dict(weather_care)
            co_present_target = bool(weather_care["same_city"]) if interaction.is_active else False

        elif interaction.source == "live":
            co_present_target = None  # live interaction never overrides existing co_present flag
            mood_in = interaction.mood
            if mood_in:
                m_key = str(mood_in.get("mood") or presence.mood or "calm").strip()[:32]
                m_label = str(mood_in.get("mood_label") or mood_in.get("label") or presence.mood_label or m_key).strip()[:24]
                mood_doc = {
                    "synced": True,
                    "source": "companion_live_extension",
                    "mood": m_key,
                    "mood_label": m_label,
                    "mood_summary": str(mood_in.get("summary") or "")[:120],
                    "mood_axes": dict(mood_in.get("axes") or mood_in.get("mood_axes") or {})
                    if isinstance(mood_in.get("axes") or mood_in.get("mood_axes"), Mapping)
                    else {},
                    "updated_at": interaction.occurred_at,
                    "manual_override": False,
                }
                self._pushed_mood_hints[rid] = (mood_doc, time.monotonic())
                mood_updated = True
                self.publish_sse_event("mood_updated", {"role_id": rid, **mood_doc})

        elif interaction.source == "game" and interaction.phase == "end":
            cap = build_match_capsule(interaction)
            if cap is not None:
                title, content, meta = cap
                mem = PlaceMemory(
                    memory_id=new_id("mem"),
                    role_id=rid,
                    world_id=world.world_id,
                    place_id=current_place.place_id,
                    title=title,
                    content=content,
                    visibility="private_pair",
                    created_at=interaction.occurred_at,
                    metadata={**meta, "mood": presence.mood, "tags": ["game", interaction.activity or "match"]},
                )
                await asyncio.to_thread(self.storage.add_place_memory, mem)
                capsule_result = self.emit_memory_capsule(
                    role_id=rid,
                    world_id=world.world_id,
                    place=current_place,
                    event_kind="game_match_end",
                    title=title,
                    content=content,
                    co_present=True,
                    user_id=str(event.get("user_id") or current_scope()[0] or "").strip()[:64],
                    scope="private",
                    visibility="private_pair",
                    extra_meta=meta,
                )
                capsule_result["memory_id"] = mem.memory_id

        activity_doc = build_spatial_activity(
            interaction,
            room=target_room,
            place_id=current_place.place_id,
            anchor=anchor,
            co_present=co_present_target if co_present_target is not None else presence.co_present,
            weather_care=weather_care,
        )

        # Update indoor space lighting cue non-destructively when active lighting preset applies
        lighting_applied = False
        if interaction.is_active and interaction.profile.lighting:
            space_for_light = target_space or self._find_home_indoor_space(world.world_id, current_place)[0]
            if space_for_light is not None:
                merged_light = dict(space_for_light.lighting or {})
                merged_light.update(dict(interaction.profile.lighting))
                updated_space = replace(space_for_light, lighting=merged_light)
                await asyncio.to_thread(self.storage.upsert_indoor_space, updated_space)
                lighting_applied = True

        # Update presence room & co_present state (with heartbeat TTL + explicit session-end release!)
        next_room_id = presence.room_id
        if interaction.is_active and target_room is not None and presence.state != "commuting":
            next_room_id = target_room.room_id

        ttl_min = (
            self._co_present_ttl_minutes()
            if callable(getattr(self, "_co_present_ttl_minutes", None))
            else DEFAULT_CO_PRESENT_TTL_MINUTES
        )
        next_state = presence.state
        if interaction.is_active:
            self._spatial_activities[scope_key] = activity_doc
            next_co_present = presence.co_present if co_present_target is None else bool(co_present_target)
            next_mode = "co_present" if next_co_present else presence.presence_mode
            next_expires = (
                compute_co_present_expires_at(ttl_minutes=ttl_min)
                if next_co_present
                else ""
            )
            next_activity = activity_doc["chip_label"][:80] or presence.activity
        else:
            prev_act = self._spatial_activities.get(scope_key)
            prev_chip = str(prev_act.get("chip_label") or "") if isinstance(prev_act, Mapping) else ""
            if isinstance(prev_act, Mapping) and prev_act.get("source") == interaction.source:
                self._spatial_activities.pop(scope_key, None)
            next_co_present = False if interaction.source in ("together", "game", "reality") else presence.co_present
            next_mode = "observing" if not next_co_present else presence.presence_mode
            if not next_co_present and next_state == "co_present":
                next_state = "staying"
            next_expires = "" if not next_co_present else getattr(presence, "co_present_expires_at", "")
            # Clear stale session activity text (e.g. "正在shared_watch · 客厅沙发") on explicit session end
            cur_act = str(presence.activity or "")
            if not next_co_present and (
                (prev_chip and cur_act == prev_chip)
                or (interaction.activity and interaction.activity in cur_act)
                or cur_act.startswith("正在shared_watch")
            ):
                next_activity = f"在{current_place.name}安静休整"[:80]
            else:
                next_activity = presence.activity

        updated_presence = await asyncio.to_thread(
            self.storage.upsert_presence,
            replace(
                presence,
                state=next_state,
                room_id=next_room_id,
                co_present=next_co_present,
                co_present_expires_at=next_expires,
                presence_mode=next_mode,
                activity=next_activity,
                updated_at=utc_now_iso(),
            ),
        )
        snap = await asyncio.to_thread(
            self._build_snapshot_sync,
            world=world,
            presence=updated_presence,
            place=current_place,
            scope_kind="private",
        )
        sse_payload: dict[str, Any] = {
            "role_id": rid,
            "world_id": world.world_id,
            "spatial_activity": activity_doc if interaction.is_active else None,
            "presence": updated_presence.to_dict(),
            "scene_snapshot": snap.to_dict(),
        }
        if weather_care is not None:
            sse_payload["reality_care"] = dict(weather_care)
        self.publish_sse_event("spatial_activity", sse_payload)
        ws_payload: dict[str, Any] = {
            "presence": updated_presence.to_dict(),
            "spatial_activity": activity_doc if interaction.is_active else None,
            "scene_snapshot": snap.to_dict(),
        }
        if weather_care is not None:
            ws_payload["reality_care"] = dict(weather_care)
        self._schedule_broadcast("scene_update", ws_payload)
        return {
            "ok": True,
            "accepted": True,
            "role_id": rid,
            "source": interaction.source,
            "phase": interaction.phase,
            "co_present": updated_presence.co_present,
            "room_id": updated_presence.room_id,
            "anchor_furniture": anchor,
            "lighting_applied": lighting_applied,
            "mood_updated": mood_updated,
            "weather_care": weather_care,
            "capsule": capsule_result,
            "spatial_activity": activity_doc,
        }

    # ---------------------------------------------- companion.room-sync.v1
    @role_scoped
    def build_room_sync_payload(
        self,
        *,
        role_id: str | None = None,
        user_id: str = "",
        origin: str = "map_companion",
        decor_style: str = "",
        companion_snapshot: Mapping[str, Any] | None = None,
        weather_override: Any = None,
    ) -> dict[str, Any]:
        """Construct the canonical ``companion.room-sync.v1`` state for this role."""
        rid, world, presence, current_place = self.resolve_active_context(role_id=role_id)
        space, home_place = self._find_home_indoor_space(world.world_id, current_place)
        comp_snap = (
            dict(companion_snapshot)
            if isinstance(companion_snapshot, Mapping)
            else (self._get_companion_snapshot_safe(role_id=rid) or {})
        )
        role_tz = self._resolve_role_display_timezone(current_place, snapshot=comp_snap)

        if weather_override is not None:
            weather: Any = weather_override
        else:
            host_resolver = getattr(self, "_resolve_host_weather_if_fresh", None)
            host_w = (
                host_resolver(
                    world=world,
                    place=current_place,
                    eff_tz=role_tz,
                    companion_snapshot=comp_snap,
                )
                if callable(host_resolver)
                else None
            )
            weather = host_w or self.weather_service.get_weather_sync(
                lat=current_place.lat,
                lng=current_place.lng,
                tz_name=role_tz,
                city=current_place.city or current_place.name,
                world_mode=world.mode,
                cache_key=f"{world.world_id}:{current_place.city or current_place.place_id}:{role_tz}",
            )
        solar_phase = (
            str(weather.get("solar_phase") or "")
            if isinstance(weather, Mapping)
            else str(getattr(weather, "solar_phase", "") or "")
        )
        cached = self._room_sync_by_role.get(rid) or {}

        wardrobe = comp_snap.get("daily_outfit") or cached.get("wardrobe") or {}
        travel_frame: dict[str, Any] = {}
        try:
            album_entries, _ = self.storage.list_travel_album(
                world_id=world.world_id,
                limit=1,
                offset=0,
                role_id=rid,
            )
            if album_entries:
                top = album_entries[0]
                travel_frame = {
                    "photo_url": str(top.get("image_url") or ""),
                    "place_id": str(top.get("place_id") or ""),
                    "place_name": str(top.get("place_name") or top.get("city") or ""),
                    "captured_at": str(top.get("created_at") or ""),
                }
        except Exception:
            pass
        if not travel_frame:
            pins = self.storage.list_photo_pins(world.world_id, include_private=True)
            if pins:
                latest_pin = pins[0]
                travel_frame = {
                    "photo_url": str(latest_pin.thumb_ref or ""),
                    "place_id": str(latest_pin.place_id or ""),
                    "place_name": current_place.name if latest_pin.place_id == current_place.place_id else "",
                    "captured_at": str(latest_pin.created_at or ""),
                }
        if not travel_frame and isinstance(cached.get("travel_frame"), Mapping):
            travel_frame = dict(cached["travel_frame"])

        eff_uid = str(user_id or current_scope()[0] or "").strip()
        payload = codec_build_room_sync_payload(
            role_id=rid,
            user_id=eff_uid,
            origin=origin,
            space=space,
            decor_style=decor_style or str(cached.get("decor_style") or ""),
            weather=weather,
            solar_phase=solar_phase,
            wardrobe=wardrobe if isinstance(wardrobe, Mapping) else {},
            travel_frame=travel_frame,
            place=home_place,
        )
        # Refresh cached window weather so stale weather (e.g. offline snow_light) never lingers!
        if isinstance(cached, dict) and cached and isinstance(payload.get("window"), Mapping):
            self._room_sync_by_role[rid] = {**cached, "window": dict(payload["window"])}
        return payload

    @role_scoped
    async def apply_room_sync(
        self,
        payload: Mapping[str, Any] | None,
        *,
        skip_self_origin: bool = True,
    ) -> dict[str, Any]:
        """Apply an inbound ``companion.room-sync.v1`` sync document non-destructively."""
        doc = normalize_room_sync_payload(payload)
        if doc is None:
            return {"ok": False, "applied": False, "reason": "invalid_schema"}
        if skip_self_origin and doc.get("origin") == "map_companion":
            return {"ok": True, "applied": False, "reason": "self_origin_skipped", "room_sync": doc}

        rid, world, presence, current_place = self.resolve_active_context(
            role_id=doc.get("role_id") or None,
        )
        space, _ = self._find_home_indoor_space(world.world_id, current_place)
        style_changed = False
        lighting_changed = False

        if space is not None:
            updates: dict[str, Any] = {}
            if doc.get("decor_style"):
                clean_style = normalize_house_style(doc["decor_style"])
                if clean_style and clean_style != space.house_style:
                    updates["house_style"] = clean_style
                    style_changed = True
            win_light = (doc.get("window") or {}).get("lighting")
            if isinstance(win_light, Mapping) and win_light:
                merged_light = dict(space.lighting or {})
                merged_light.update(dict(win_light))
                updates["lighting"] = merged_light
                lighting_changed = True
            if updates:
                self.storage.upsert_indoor_space(replace(space, **updates))

        merged_cache = dict(self._room_sync_by_role.get(rid) or {})
        for k in ("decor_style", "window", "wardrobe", "travel_frame", "updated_at", "origin"):
            if doc.get(k):
                merged_cache[k] = doc[k]
        merged_cache["schema"] = ROOM_SYNC_SCHEMA
        merged_cache["role_id"] = rid
        self._room_sync_by_role[rid] = merged_cache

        self.publish_sse_event("room_sync_updated", {"role_id": rid, "room_sync": merged_cache})
        return {
            "ok": True,
            "applied": True,
            "role_id": rid,
            "style_changed": style_changed,
            "lighting_changed": lighting_changed,
            "room_sync": merged_cache,
        }

    @role_scoped
    async def push_room_sync(
        self,
        *,
        role_id: str | None = None,
        user_id: str = "",
        decor_style: str = "",
    ) -> dict[str, Any]:
        """Build ``companion.room-sync.v1`` and push it outbound to «陪伴小屋»."""
        payload = self.build_room_sync_payload(
            role_id=role_id,
            user_id=user_id,
            origin="map_companion",
            decor_style=decor_style,
        )
        rid = payload["role_id"]
        self._room_sync_by_role[rid] = dict(payload)

        pushed = False
        hook = getattr(self, "_room_sync_fn", None)
        if callable(hook):
            try:
                res = hook(payload)
                if inspect.isawaitable(res):
                    res = await res
                pushed = bool(res)
            except Exception as exc:
                logger.debug("Outbound room_sync hook skipped: %s", exc)
        elif payload.get("decor_style") and callable(getattr(self, "_cottage_style_sync_fn", None)):
            try:
                res = self._cottage_style_sync_fn(payload["decor_style"])
                if inspect.isawaitable(res):
                    res = await res
                pushed = bool(res)
            except Exception as exc:
                logger.debug("Legacy cottage_style_sync fallback skipped: %s", exc)

        return {"ok": True, "pushed": pushed, "room_sync": payload}
