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
import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from .. import diagnostics
from ..coord_transform import haversine_km
from ..spatial_sessions import SessionEvent, activity_scope, is_session_controlling_or_ended
from ..room_sync import (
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
from ..world_editor import primary_home
from ..world_models import IndoorSpace, PlaceMemory, PlaceNode, new_id
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped


def _finite_coord(raw: Any) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if (-180.0 <= val <= 180.0) else None


class SpatialHooksMixin(MapServiceBase):
    """Structured native-extension spatial hooks & ``companion.room-sync.v1`` orchestration."""

    def _find_home_indoor_space(self, world_id: str, fallback_place: PlaceNode) -> tuple[IndoorSpace | None, PlaceNode]:
        """Only the home linked in both directions may receive a cottage style."""
        world = self.storage.get_world(world_id)
        places = self.storage.list_places(world_id)
        selected = primary_home(world, places) if world else ""
        home = next((p for p in places if p.place_id == selected), None)
        if not home or not home.indoor_space_id:
            return None, home or fallback_place
        space = self.storage.get_indoor_space(home.indoor_space_id)
        if not space or space.world_id != world_id or space.place_id != home.place_id:
            return None, home
        return space, home

    def _spatial_interaction_ttl_minutes(self, event, raw: Mapping[str, Any] | None = None) -> float:
        """Bound game activity TTL cleanly (<= 20 min without heartbeat instead of 90m)."""
        base_ttl = self._co_present_ttl_minutes()
        raw_ttl = raw.get("ttl_seconds") if isinstance(raw, Mapping) else None
        if isinstance(raw_ttl, (int, float)) and not isinstance(raw_ttl, bool) and raw_ttl > 0:
            clamped_min = max(1.0, min(30.0, float(raw_ttl) / 60.0))
            return min(clamped_min, 20.0) if event.source == "game" else clamped_min
        if event.source == "game":
            return min(base_ttl, 20.0)
        return base_ttl

    def _active_spatial_activity(self, role_id: str, world_id: str | None):
        """Project the session onto the *current* room, never onto a stale layout or split-brain co_present."""
        if not self._spatial_activities:
            return None
        presence = self.storage.get_presence(role_id)
        if not presence or (world_id and world_id != presence.world_id):
            return None
        key = activity_scope(self, role_id, presence.world_id)
        if not key:
            return None
        doc = self._spatial_activities.get(key)
        if not doc:
            return None
        if datetime.fromisoformat(doc["expires_at"]) <= datetime.now(timezone.utc):
            self._spatial_activities.pop(key, None)
            return None
        # Prevent split-brain: if this co_present activity's session was ended or left controlling=1
        # after presence.co_present flipped to False (e.g. observe/leave), evict it immediately.
        if doc.get("co_present") and not presence.co_present:
            with self.storage._lock:
                stale = is_session_controlling_or_ended(self.storage._conn, key)
            if stale:
                self._spatial_activities.pop(key, None)
                return None
        if doc["space_id"]:
            space = self.storage.get_indoor_space(doc["space_id"])
            if (presence.state == "commuting" or presence.transit
                    or doc["place_id"] != presence.current_place_id
                    or doc["room_id"] != presence.room_id or not space
                    or space.world_id != presence.world_id or space.layout_rev != doc["layout_rev"]
                    or not space.find_room(doc["room_id"])):
                return dict(doc, lighting={}, space_id="", room_id="", room_name="",
                            anchor_furniture="", furniture_label="", chip_label=doc["label"])
        return dict(doc)

    def _weather_care_for_interaction(self, event, world, place):
        location = event.location
        live = self._active_user_live_context() or {}
        fallback = live.get("location") or {} if not location else {}
        lat = _finite_coord(location.get("lat", location.get("latitude", fallback.get("lat"))))
        lng = _finite_coord(location.get("lng", location.get("longitude", fallback.get("lng"))))
        distance = None
        if lat is not None and abs(lat) <= 90 and lng is not None and world.mode == "real":
            distance = haversine_km(lat, lng, place.lat, place.lng)
        tz = self._resolve_role_display_timezone(place)
        weather = self._resolve_place_weather_sync(
            world=world,
            place=place,
            eff_tz=tz,
        )
        return compute_weather_delta_care(
            user_weather=event.weather, role_weather=weather.to_dict(),
            user_city=str(location.get("city") or location.get("district") or fallback.get("city") or ""),
            role_city=place.city or place.name, distance_km=distance,
        )

    def _spatial_room(self, interaction, presence, place):
        if not interaction.is_active or presence.state == "commuting" or presence.transit:
            return None, None, ""
        space = self._resolve_indoor_for_place(presence.world_id, place)
        if space:
            if interaction.source == "live":
                room = space.find_room(presence.room_id) if presence.room_id else None
                if room:
                    return space, room, ""
            matched = resolve_spatial_room(interaction.profile, (space,))
            if matched:
                return matched
        return None, None, ""

    @role_scoped
    async def on_presence_interaction(self, event: Mapping[str, Any] | None, *, still_current=None) -> dict[str, Any]:
        interaction = normalize_presence_interaction(event)
        if interaction is None:
            return {"ok": False, "accepted": False, "reason": "unsupported_event"}
        result, match = await asyncio.to_thread(self._apply_interaction, interaction, event, still_current)
        if match:
            mem, place = match
            receipt = {"emitted": False, "reason": "authorization_changed"}
            if not still_current or still_current():
                receipt = self.emit_memory_capsule(
                    role_id=mem.role_id, world_id=mem.world_id, place=place, event_kind="game_match_end",
                    title=mem.title, content=mem.content, co_present=True, user_id=interaction.user_id,
                    scope="private", visibility=mem.visibility, extra_meta={**mem.metadata, "memory_id": mem.memory_id},
                )
            result["capsule"] = {**receipt, "memory_id": mem.memory_id}
        return result

    def _apply_interaction(self, event, raw, still_current):
        def reject(reason):
            return {"ok": False, "accepted": False, "reason": reason}, None

        if not event.role_id and (self._memory_target_fn or len(self.storage.list_presences()) != 1):
            return reject("missing_attribution")
        rid = self._scoped_role_id() or self._primary_role_id()
        match = None
        with self._spatial_lock:
            with self.storage.transaction() as conn:
                presence = self.storage.get_presence(rid)
                if not presence or (raw.get("world_id") and raw["world_id"] != presence.world_id):
                    return reject("target_unavailable")
                wid = presence.world_id
                world = self.storage.get_world(wid)
                place = self.storage.get_place(wid, presence.current_place_id)
                if not world or world.role_id != rid or not place:
                    return reject("target_unavailable")
                key = activity_scope(self, rid, wid)
                session = SessionEvent.parse(key, event, raw)
                if not session or (still_current and not still_current()):
                    return reject("invalid_session")
                old = self._spatial_activities.get(key)
                if (event.source in ("live", "reality") and presence.co_present
                        and (not old or old["source"] != event.source)):
                    return reject("activity_in_progress")
                now = datetime.now(timezone.utc)
                ttl_min = self._spatial_interaction_ttl_minutes(event, raw)
                expires = (now + timedelta(minutes=ttl_min)).isoformat()
                if not session.claim(conn, expires):
                    return reject("stale_session")
                space, room, anchor = self._spatial_room(event, presence, place)
                weather = None
                together = event.is_active and event.profile.co_present
                if event.source == "reality" and event.is_active:
                    weather = self._weather_care_for_interaction(event, world, place)
                    together = weather["same_city"]
                if not event.activity and old and old["source"] == event.source:
                    event = replace(event, activity=old["activity"])
                if not event.display_label and old and old["source"] == event.source and old.get("activity_label"):
                    prev_lbl = str(old.get("activity_label") or "")
                    if prev_lbl and prev_lbl.lower() != event.activity:
                        event = replace(event, display_label=prev_lbl)
                activity = build_spatial_activity(
                    event, room=room, place_id=place.place_id, anchor=anchor,
                    co_present=together, weather_care=weather,
                )
                activity.update(
                    role_id=rid, world_id=wid, space_id=space.space_id if space else "",
                    layout_rev=space.layout_rev if space else 0, revision=session.revision, expires_at=expires,
                )
                updated = self.storage.upsert_presence(replace(
                    presence, state="staying" if not together and presence.state == "co_present" else presence.state,
                    room_id=room.room_id if room else presence.room_id, co_present=together,
                    co_present_expires_at=expires if together else "",
                    presence_mode="co_present" if together else "observing" if presence.co_present else presence.presence_mode,
                    updated_at=now.isoformat(),
                ))
                cap = build_match_capsule(event)
                if cap:
                    title, content, meta = cap
                    memory = PlaceMemory(
                        memory_id=new_id("mem"), role_id=rid, world_id=wid, place_id=place.place_id,
                        title=title, content=content, visibility="private_pair", created_at=event.occurred_at,
                        metadata={**meta, "mood": presence.mood, "tags": ["game", event.activity or "match"]},
                    )
                    self.storage.add_place_memory(memory)
                    match = (memory, place)
            if event.is_active:
                self._spatial_activities[key] = activity
            else:
                self._spatial_activities.pop(key, None)
            mood_updated = event.is_active and event.source == "live" and bool(event.mood)
            if mood_updated:
                self._update_live_mood(rid, event, presence)
            self._schedule_broadcast("spatial_activity", {
                "role_id": rid, "world_id": wid, "presence": updated.to_dict(),
                "spatial_activity": activity if event.is_active else None, "reality_care": weather,
            })
            return {
                "ok": True, "accepted": True, "role_id": rid, "world_id": wid,
                "source": event.source, "phase": event.phase, "co_present": updated.co_present,
                "room_id": updated.room_id, "anchor_furniture": anchor,
                "lighting_applied": bool(activity["lighting"]), "mood_updated": mood_updated,
                "weather_care": weather, "capsule": None, "spatial_activity": activity,
            }, match

    def _update_live_mood(self, rid, event, presence):
        mood = event.mood
        key = str(mood.get("mood") or presence.mood or "calm").strip()[:32]
        axes = mood.get("axes") or mood.get("mood_axes")
        doc = {
            "synced": True, "source": "companion_live_extension", "mood": key,
            "mood_label": str(mood.get("mood_label") or mood.get("label") or presence.mood_label or key).strip()[:24],
            "mood_summary": str(mood.get("summary") or "")[:120],
            "mood_axes": dict(axes) if isinstance(axes, Mapping) else {},
            "updated_at": event.occurred_at, "manual_override": False,
        }
        self._pushed_mood_hints[rid] = (doc, time.monotonic())
        self.publish_sse_event("mood_updated", {"role_id": rid, "world_id": presence.world_id, **doc})

    # ---------------------------------------------- companion.room-sync.v1
    @role_scoped
    def build_room_sync_payload(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        user_id: str = "",
        origin: str = "map_companion",
        decor_style: str = "",
        companion_snapshot: Mapping[str, Any] | None = None,
        weather_override: Any = None,
    ) -> dict[str, Any]:
        """Construct the canonical ``companion.room-sync.v1`` state for this role."""
        rid, world, presence, current_place = self.resolve_active_context(
            role_id=role_id, world_id=world_id, auto_advance_commute=False,
        )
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
            weather_key = (
                self._weather_cache_key(world, current_place, role_tz)
                if callable(getattr(self, "_weather_cache_key", None))
                else f"{world.role_id}:{world.world_id}:{current_place.place_id}:{role_tz}"
            )
            weather = host_w or self.weather_service.get_weather_sync(
                lat=current_place.lat,
                lng=current_place.lng,
                tz_name=role_tz,
                city=current_place.city or current_place.name,
                world_mode=world.mode,
                cache_key=weather_key,
            )
        solar_phase = (
            str(weather.get("solar_phase") or "")
            if isinstance(weather, Mapping)
            else str(getattr(weather, "solar_phase", "") or "")
        )
        wardrobe = comp_snap.get("daily_outfit") or {}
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
            pins = self.storage.list_photo_pins(world.world_id, role_id=rid, include_private=True, limit=1)
            if pins:
                latest_pin = pins[0]
                photo_place = self.storage.get_place(world.world_id, latest_pin.place_id)
                travel_frame = {
                    "photo_url": str(latest_pin.thumb_ref or ""),
                    "place_id": str(latest_pin.place_id or ""),
                    "place_name": photo_place.name if photo_place else "",
                    "captured_at": str(latest_pin.taken_at or ""),
                }

        eff_uid = str(user_id or current_scope()[0] or "").strip()
        payload = codec_build_room_sync_payload(
            role_id=rid,
            user_id=eff_uid,
            origin=origin,
            space=space,
            decor_style=decor_style,
            weather=weather,
            solar_phase=solar_phase,
            wardrobe=wardrobe if isinstance(wardrobe, Mapping) else {},
            travel_frame=travel_frame,
            place=home_place,
        )
        payload.update(world_id=world.world_id, space_id=space.space_id if space else "")
        # Honest confirmed receipt tracking: never claim synced=True when disabled, revoked, or revision <= 0!
        confirmed_rev = 0
        cottage_enabled = self._cottage_enabled()
        status_fn = getattr(self, "_room_sync_status_fn", None)
        live_status: Mapping[str, Any] | None = None
        if callable(status_fn):
            cap_granted = False
            try:
                st = status_fn(rid)
                if isinstance(st, Mapping):
                    live_status = st
                    if st.get("capability_granted") is not False and st.get("enabled") is not False:
                        cap_granted = True
            except Exception:
                cap_granted = False
        else:
            conn_fn = getattr(self, "_companion_connected_fn", None)
            cap_granted = bool(conn_fn()) if callable(conn_fn) else False
        if cottage_enabled and cap_granted:
            owner = self.private_owner(rid)
            if owner and space is not None:
                try:
                    confirmed_rev = int(
                        self.storage.get_setting(f"cottage_revision:{owner}:{rid}:{world.world_id}:{space.space_id}", 0)
                        or 0
                    )
                except (TypeError, ValueError):
                    confirmed_rev = 0
            if live_status is not None:
                confirmed_rev = max(confirmed_rev, int(live_status.get("revision") or 0))
        payload["confirmed_revision"] = confirmed_rev
        payload["revision"] = confirmed_rev
        payload["confirmed"] = bool(cottage_enabled and cap_granted and confirmed_rev > 0)
        payload["synced"] = payload["confirmed"]
        payload["capability_granted"] = bool(cap_granted)
        payload["sync_scope"] = "house_style_only"
        return payload

    def _cottage_enabled(self) -> bool:
        return bool(self.config.get("sync_cottage_house_style") is True
                    and self.config.get("enable_companion_bridge") is True)

    @role_scoped
    async def apply_room_sync(
        self, payload: Mapping[str, Any] | None, *, skip_self_origin: bool = True, still_current=None,
    ) -> dict[str, Any]:
        """An authorized style update never imports album, wardrobe, lighting or station content."""
        denied = {"ok": False, "accepted": False, "applied": False}
        if not self._cottage_enabled():
            return {**denied, "reason": "room_sync_disabled"}
        if self._normalize_scope(payload) != "private":
            return {**denied, "reason": "private_scope_required"}
        doc = normalize_room_sync_payload(payload)
        if doc is None:
            return {**denied, "reason": "invalid_schema"}
        if skip_self_origin and (doc.get("origin") == "map_companion"
                                 or doc.get("source_plugin") == "astrbot_plugin_map_companion"):
            return {"ok": True, "applied": False, "reason": "self_origin_skipped"}
        if not doc["revision"] or not any(key in payload for key in ("house_style", "houseStyle", "decor_style")):
            return {**denied, "reason": "revision_required"}

        def commit():
            rid = self.resolve_canonical_role_id(doc.get("role_id") or self._scoped_role_id())
            owner = self.private_owner(rid)
            if not owner or (still_current and not still_current()):
                return {**denied, "reason": "authorization_changed"}
            with self.storage.transaction():
                active = self.storage.get_presence(rid)
                if not active or (doc.get("world_id") and active.world_id != doc["world_id"]):
                    return {**denied, "reason": "world_changed"}
                current = self.storage.get_place(active.world_id, active.current_place_id)
                space, _ = self._find_home_indoor_space(active.world_id, current)
                if not space or (doc.get("space_id") and space.space_id != doc["space_id"]):
                    return {**denied, "reason": "home_unavailable"}
                key = f"cottage_revision:{owner}:{rid}:{active.world_id}:{space.space_id}"
                prior = int(self.storage.get_setting(key, 0))
                if doc["revision"] <= prior:
                    return {**denied, "reason": "stale_revision"}
                style = doc["decor_style"]
                changed = style != space.house_style
                if changed:
                    if not self.storage.get_indoor_revision(space.space_id, space.layout_rev):
                        self.storage.save_indoor_revision(
                            space_id=space.space_id, layout_rev=space.layout_rev,
                            snapshot=space.to_dict(), summary="小屋同步前布局",
                        )
                    space.house_style = style
                    space.layout_rev += 1
                    self.storage.upsert_indoor_space(space)
                    self.storage.save_indoor_revision(
                        space_id=space.space_id, layout_rev=space.layout_rev,
                        snapshot=space.to_dict(), summary="同步小屋外观",
                    )
                self.storage.save_setting(key, doc["revision"])
                if not self._cottage_enabled() or self.private_owner(rid) != owner or (still_current and not still_current()):
                    raise ValueError("小屋同步权限已变化。")
                notice = {"role_id": rid, "world_id": active.world_id, "space_id": space.space_id,
                          "revision": doc["revision"], "layout_rev": space.layout_rev}
                if changed:
                    self.storage.after_commit(lambda: self._schedule_broadcast("indoor_layout_updated", notice))
                return {"ok": True, "accepted": True, "applied": changed, "style_changed": changed,
                        "lighting_changed": False, "sync_status": "confirmed", **notice}

        return await asyncio.to_thread(commit)

    @role_scoped
    async def push_room_sync(
        self, *, role_id: str | None = None, user_id: str = "", decor_style: str = "",
    ) -> dict[str, Any]:
        if not self._cottage_enabled():
            return {"ok": True, "pushed": False, "sync_status": "local", "reason": "room_sync_disabled"}
        payload = await asyncio.to_thread(
            self.build_room_sync_payload, role_id=role_id, user_id=user_id, origin="map_companion",
            decor_style=decor_style,
        )
        style = {k: payload[k] for k in ("schema", "role_id", "user_id", "origin", "decor_style", "updated_at")}
        hook = getattr(self, "_room_sync_fn", None)
        fallback = getattr(self, "_cottage_style_sync_fn", None)
        state = "local"
        if style["decor_style"] and self._cottage_enabled() and (callable(hook) or callable(fallback)):
            state = "pending"
            try:
                if callable(hook):
                    receipt = hook(style)
                else:
                    receipt = await asyncio.to_thread(fallback, style["decor_style"], direction="push")
                if inspect.isawaitable(receipt):
                    receipt = await receipt
                if receipt is True or (isinstance(receipt, Mapping) and receipt.get("synced") is True):
                    rec_rev = (
                        int(receipt.get("revision") or 0)
                        if isinstance(receipt, Mapping) and type(receipt.get("revision")) is int
                        else 0
                    )
                    status_fn = getattr(self, "_room_sync_status_fn", None)
                    if rec_rev <= 0 and callable(status_fn):
                        try:
                            live_st = await asyncio.to_thread(status_fn, str(payload.get("role_id") or ""))
                            if isinstance(live_st, Mapping) and type(live_st.get("revision")) is int:
                                rec_rev = int(live_st["revision"])
                        except Exception:
                            pass
                    if rec_rev > 0:
                        owner = self.private_owner(payload.get("role_id") or "")
                        wid = str(payload.get("world_id") or "")
                        sp_id = str(payload.get("space_id") or "")
                        if owner and wid and sp_id:
                            await asyncio.to_thread(
                                self.storage.save_setting,
                                f"cottage_revision:{owner}:{payload.get('role_id')}:{wid}:{sp_id}",
                                rec_rev,
                            )
                        payload["confirmed_revision"] = rec_rev
                        payload["revision"] = rec_rev
                        payload["confirmed"] = True
                        payload["synced"] = True
                        state = "confirmed"
                    elif not callable(status_fn):
                        # Pure legacy bool-only hook without revision status channel
                        state = "confirmed"
                    else:
                        state = "pending"
            except Exception as exc:
                diagnostics.logger.debug("Cottage style not confirmed: %s", type(exc).__name__)
        return {"ok": True, "pushed": state=="confirmed", "synced": state=="confirmed",
                "sync_status": state, "room_sync": payload}
