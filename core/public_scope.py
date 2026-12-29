"""Shared public projections for map snapshots, tool calls, live events and replay."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _pick(record: Mapping[str, Any], fields: str) -> dict[str, Any]:
    return {key: record[key] for key in fields.split() if key in record}


def public_world(world: Mapping[str, Any]) -> dict[str, Any]:
    return _pick(world, "world_id name mode theme_id schema_version template_id world_familiarity active_renderer")


def public_place(place: Mapping[str, Any]) -> dict[str, Any]:
    if place.get("kind") == "wishlist":
        return {}
    return _pick(place, "id place_id world_id name city kind category indoor_or_outdoor canvas_x canvas_y canvas_pos fog_state")


def public_presence(presence: Mapping[str, Any]) -> dict[str, Any]:
    result = _pick(presence, "role_id world_id current_place_id state updated_at")
    if result.get("state") == "co_present":
        result["state"] = "staying"
    activity = "正在路上" if result.get("state") == "commuting" else "停留中"
    result.update(
        co_present=False, co_present_expires_at="", presence_mode="observing",
        activity=activity, status_line=activity, custom_mood_note="", last_slice_text="",
    )
    return result


def public_snapshot(scene: Mapping[str, Any], *, is_wishlist_override: bool = False) -> dict[str, Any]:
    result = _pick(
        scene,
        "snapshot_id captured_at role_id role_name world_id world_mode place_id place_name place_kind "
        "city region indoor_or_outdoor has_indoor_floorplan indoor_space_id floor_id room_id room_name "
        "timezone local_time_label local_hour solar_phase status world_familiarity",
    )
    if result.get("status") == "co_present":
        result["status"] = "staying"
    is_wishlist = (
        bool(is_wishlist_override)
        or str(result.get("place_kind") or "").strip().lower() == "wishlist"
        or result.get("place_id") == ""
    )
    if is_wishlist:
        result.update(
            place_id="",
            place_name="旅途中",
            place_kind="",
            city="",
            region="",
            indoor_or_outdoor="outdoor",
            has_indoor_floorplan=False,
            indoor_space_id=None,
            floor_id=None,
            room_name="",
            room_id=None,
            timezone="",
            local_time_label="",
            local_hour=None,
            transit=None,
        )
    activity = "正在路上" if result.get("status") == "commuting" else "停留中"
    weather = scene.get("weather")
    result.update(
        status_line=activity, activity=activity, custom_mood_note="", live_mood={"mood_summary": "", "mood_axes": {}, "synced": False},
        co_present=False, presence_mode="observing", distance_arc=None, user_live_context=None,
        weather={} if is_wishlist else (_pick(weather, "condition weather_code temperature_c solar_phase") if isinstance(weather, Mapping) else {}),
        recent_messages=[],
        place_logs=[dict(row) for row in scene.get("place_logs") or []
                    if isinstance(row, Mapping) and row.get("visibility") == "public"],
    )
    return result


def public_event(event_type: str, data: Mapping[str, Any]) -> dict[str, Any] | None:
    """An unfamiliar payload never gains access to a public channel by default."""
    if event_type in ("photo_pinned", "photo_pin_updated", "photo_pin_deleted", "memory_added", "memory_deleted"):
        if data.get("_is_wishlist_place"):
            return None
        key = "pin" if event_type.startswith("photo_") else "memory"
        row = data.get(key, data)
        if not isinstance(row, Mapping) or row.get("visibility") != "public":
            return None
        allowed = "pin_id photo_id memory_id world_id place_id caption title content visibility taken_at created_at"
        clean = _pick(row, allowed)
        meta = _pick(data, "event_id event_kind seq")
        return {**meta, **clean, key: clean} if key in data else {**meta, **clean}
    if event_type not in (
        "presence_updated", "presence_changed", "scene_update", "presence_tick", "mood_updated",
        "routine_moved", "indoor_layout_updated", "world_updated", "settings_updated", "weather_updated",
        "avatar_updated", "map_changed", "resync_required", "sync_required",
    ):
        return None
    if event_type == "avatar_updated" and data.get("target") != "character":
        return None
    result = _pick(data, "event_id event_kind revision world_id role_id server_boot_id layout_rev seq reason sync_required")
    raw_snap = data.get("scene_snapshot")
    raw_pres = data.get("presence")
    is_wishlist_ev = bool(
        data.get("_is_wishlist_place")
        or (isinstance(raw_pres, Mapping) and raw_pres.get("_is_wishlist_place"))
        or (
            isinstance(raw_snap, Mapping)
            and (
                str(raw_snap.get("place_kind") or "").strip().lower() == "wishlist"
                or raw_snap.get("place_id") == ""
            )
        )
    )
    if isinstance(raw_pres, Mapping):
        result["presence"] = public_presence(raw_pres)
    if isinstance(raw_snap, Mapping):
        result["scene_snapshot"] = public_snapshot(raw_snap, is_wishlist_override=is_wishlist_ev)
    if isinstance(data.get("world"), Mapping):
        result["world"] = public_world(data["world"])
    if is_wishlist_ev and isinstance(result.get("presence"), dict):
        result["presence"]["current_place_id"] = ""
    if isinstance(data.get("places"), list):
        result["places"] = [public_place(place) for place in data["places"]
                            if isinstance(place, Mapping) and place.get("kind") != "wishlist"]
    return result
