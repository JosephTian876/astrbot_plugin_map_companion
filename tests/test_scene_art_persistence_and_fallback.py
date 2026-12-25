"""Regression tests for Scene Art Persistence, Canonical Cache Keys & Room/Place Fallback (RC1, RC3, Sibling #4).

Verifies:
1. RC1: ``get_scene_art_data_url(art_key)`` reads ``.meta.json`` and returns canonical ``cache_key``,
   ``art_key``, and ``requested_key`` (NEVER overwrites ``cache_key`` with ``art_key``!).
2. RC3a: ``_scene_cache_key`` / ``_scene_file_key`` ignores weather flips (``partly_cloudy`` -> ``rain_light``)
   for ``indoor_or_outdoor == "indoor"``, while preserving weather sensitivity for outdoor & commuting scenes.
3. RC3b: In-flight mood/weather drift during 25-110s scene generation aliases/writes the live ``current_cache_key``
   at save time so ``get_scene_art_info(live_snap)`` returns an immediate ``exact`` hit.
4. RC3c: ``get_scene_art_info`` falls back cleanly to newest valid ``room_fallback`` then ``place_fallback``
   (strictly isolated by ``role_id``, ``world_id``, ``place_id``, and staying-vs-commuting), while
   ``allow_fallback=False`` still reports a miss for auto-art transition detection.
5. Sibling #4: ``_hydrate_job_result`` forwards ``role_id`` & ``world_id`` into ``get_scene_art_data_url``
   and ``get_map_art_data_url``.
"""

from __future__ import annotations

import asyncio
import io
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

from bridges.scene_art.common import _extract_scene_signature_parts, _scene_cache_key
from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_png(color: tuple[int, int, int] = (92, 148, 204), size: tuple[int, int] = (256, 192)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_service_and_bridge(tmp_path: Path) -> tuple[MapCompanionService, SceneArtBridge]:
    svc = MapCompanionService(
        data_dir=tmp_path,
        plugin_root=PLUGIN_ROOT,
        offline_weather_only=True,
        config={
            "enabled": True,
            "default_preset": "modern_apartment",
            "default_role_id": "companion_a",
            "default_role_name": "林海晴",
        },
    )
    bridge = SceneArtBridge(svc, plugin=SimpleNamespace(name="astrbot_plugin_map_companion"))
    svc.attach_hooks(
        scene_art_info_fn=bridge.get_scene_art_info,
        scene_art_capabilities_fn=bridge.get_scene_art_capabilities,
        art_jobs_fn=bridge.list_art_jobs,
    )
    return svc, bridge


# ---------------------------------------------------------------------------
# 1. RC1: get_scene_art_data_url(art_key) preserves canonical cache_key
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_get_scene_art_data_url_by_art_key_preserves_canonical_cache_key(tmp_path: Path) -> None:
    svc, bridge = _make_service_and_bridge(tmp_path)
    try:
        async def _fake_gen(prompt: str, **kwargs):
            return _make_png((80, 140, 210)), "fake_backend"

        with patch.object(bridge, "_invoke_image_backend", side_effect=_fake_gen):
            res = await bridge.generate_scene_art(role_id="companion_a", force=True)

        assert res["ok"] is True
        art = res["scene_art"]
        art_key = art["art_key"]
        canonical_cache_key = art["cache_key"]
        assert art_key.startswith("art_")
        assert canonical_cache_key.startswith("sc_")
        assert art_key != canonical_cache_key

        rid, world, _, _ = svc.resolve_active_context("companion_a")
        loaded_by_art = bridge.get_scene_art_data_url(art_key, role_id=rid, world_id=world.world_id)
        assert loaded_by_art is not None
        assert loaded_by_art["requested_key"] == art_key
        assert loaded_by_art["art_key"] == art_key
        assert loaded_by_art["cache_key"] == canonical_cache_key, (
            "Querying by art_key MUST return canonical cache_key from .meta.json, NEVER overwrite with art_key!"
        )
        assert loaded_by_art["data_url"].startswith("data:image/")

        loaded_by_cache = bridge.get_scene_art_data_url(canonical_cache_key, role_id=rid, world_id=world.world_id)
        assert loaded_by_cache is not None
        assert loaded_by_cache["requested_key"] == canonical_cache_key
        assert loaded_by_cache["cache_key"] == canonical_cache_key
        assert loaded_by_cache["art_key"] == art_key
    finally:
        await bridge.shutdown_art_jobs()
        svc.close()


# ---------------------------------------------------------------------------
# 2. RC3a: Indoor cache key ignores weather flips; outdoor & transit keep weather
# ---------------------------------------------------------------------------
def test_indoor_cache_key_ignores_weather_flip_while_outdoor_and_transit_preserve_it() -> None:
    k_in_cloudy = _scene_cache_key(
        "companion_a", "harbor:apartment", "morning", "partly_cloudy",
        room_id="bedroom", mood_label="暖意", indoor_or_outdoor="indoor",
    )
    k_in_rain = _scene_cache_key(
        "companion_a", "harbor:apartment", "morning", "rain_light",
        room_id="bedroom", mood_label="暖意", indoor_or_outdoor="indoor",
    )
    k_in_clear = _scene_cache_key(
        "companion_a", "harbor:apartment", "morning", "clear",
        room_id="bedroom", mood_label="暖意", indoor_or_outdoor="indoor",
    )
    assert k_in_cloudy == k_in_rain == k_in_clear, "Indoor room cache key must ignore exterior weather flip"

    k_out_cloudy = _scene_cache_key(
        "companion_a", "harbor:park", "morning", "partly_cloudy",
        mood_label="暖意", indoor_or_outdoor="outdoor",
    )
    k_out_rain = _scene_cache_key(
        "companion_a", "harbor:park", "morning", "rain_light",
        mood_label="暖意", indoor_or_outdoor="outdoor",
    )
    assert k_out_cloudy != k_out_rain, "Outdoor scene cache key must still reflect weather change"

    k_tr_cloudy = _scene_cache_key(
        "companion_a", "harbor:apartment", "morning", "partly_cloudy",
        transit_bucket="transit:walk:en_route:harbor:park", indoor_or_outdoor="indoor",
    )
    k_tr_rain = _scene_cache_key(
        "companion_a", "harbor:apartment", "morning", "rain_light",
        transit_bucket="transit:walk:en_route:harbor:park", indoor_or_outdoor="indoor",
    )
    assert k_tr_cloudy != k_tr_rain, "Commuting scene cache key must remain weather-sensitive"


# ---------------------------------------------------------------------------
# 3. RC3b: In-flight mood drift during generation aliases live current_cache_key
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_inflight_mood_drift_aliases_live_cache_key_at_save_time(tmp_path: Path) -> None:
    svc, bridge = _make_service_and_bridge(tmp_path)
    try:
        rid, world, presence, place = svc.resolve_active_context("companion_a")
        initial_snap = await svc._build_snapshot_async(world=world, presence=presence, place=place)
        start_key = bridge._scene_file_key(_extract_scene_signature_parts(initial_snap))

        async def _slow_gen_with_drift(prompt: str, **kwargs):
            # Simulate mood shifting while image generation is in flight (same place & room!)
            await svc.presence_action({"action": "set_mood", "mood": "smile", "scope": "private", "role_id": rid})
            return _make_png((200, 145, 95)), "fake_backend"

        with patch.object(bridge, "_invoke_image_backend", side_effect=_slow_gen_with_drift):
            res = await bridge.generate_scene_art(role_id=rid, force=True)

        assert res["ok"] is True
        _, live_world, live_pres, live_place = svc.resolve_active_context(rid)
        live_snap = await svc._build_snapshot_async(world=live_world, presence=live_pres, place=live_place)
        live_key = bridge._scene_file_key(_extract_scene_signature_parts(live_snap))
        assert live_key != start_key, "Mood drift during generation must have changed live_cache_key"

        # Exact lookup on the live drifted snapshot MUST succeed immediately (zero flash-then-vanish!)
        info_exact = bridge.get_scene_art_info(live_snap, allow_fallback=False)
        assert info_exact["has_art"] is True
        assert info_exact["matched_reason"] == "exact"
        assert info_exact["art_key"] == res["scene_art"]["art_key"]
        assert info_exact["cache_key"] == live_key
        assert res["scene_art"]["cache_key"] == live_key
    finally:
        await bridge.shutdown_art_jobs()
        svc.close()


# ---------------------------------------------------------------------------
# 4. RC3c: get_scene_art_info clean room_fallback -> place_fallback + isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_get_scene_art_info_room_and_place_fallback_with_strict_isolation(tmp_path: Path) -> None:
    svc, bridge = _make_service_and_bridge(tmp_path)
    try:
        rid, world, presence, place = svc.resolve_active_context("companion_a")
        indoor = svc.storage.get_indoor_space(place.indoor_space_id)
        assert indoor is not None and len(indoor.rooms) >= 2
        room_a = indoor.rooms[0].room_id
        room_b = indoor.rooms[1].room_id
        places = svc.storage.list_places(world.world_id)
        other_place = next(p for p in places if p.place_id != place.place_id)

        # Enter room_a and generate two paintings sequentially so we verify NEWEST wins
        await svc.presence_action({"action": "enter_room", "place_id": place.place_id, "room_id": room_a, "scope": "private", "role_id": rid})
        colors = iter([(60, 100, 160), (210, 120, 80)])

        async def _fake_gen(prompt: str, **kwargs):
            return _make_png(next(colors)), "fake_backend"

        with patch.object(bridge, "_invoke_image_backend", side_effect=_fake_gen):
            res1 = await bridge.generate_scene_art(role_id=rid, force=True)
            await asyncio.sleep(0.02)
            res2 = await bridge.generate_scene_art(role_id=rid, force=True)

        newest_art_key = res2["scene_art"]["art_key"]
        assert newest_art_key != res1["scene_art"]["art_key"]

        _, w_now, p_now, pl_now = svc.resolve_active_context(rid)
        snap_now = await svc._build_snapshot_async(world=w_now, presence=p_now, place=pl_now)

        # (a) Exact match returns matched_reason="exact"
        exact_info = bridge.get_scene_art_info(snap_now)
        assert exact_info["has_art"] is True
        assert exact_info["matched_reason"] == "exact"
        assert exact_info["art_key"] == newest_art_key

        # (b) Mood + time tick in SAME room_a -> room_fallback returns newest room_a art!
        drifted_same_room = replace(snap_now, mood="tired", mood_label="微倦", live_mood={"mood_label": "微倦"}, solar_phase="night")
        assert bridge.get_scene_art_info(drifted_same_room, allow_fallback=False)["has_art"] is False
        fb_room = bridge.get_scene_art_info(drifted_same_room)
        assert fb_room["has_art"] is True
        assert fb_room["matched_reason"] == "room_fallback"
        assert fb_room["art_key"] == newest_art_key

        # (c) Switching to room_b in SAME place (no room_b art yet) -> place_fallback returns newest place art!
        drifted_other_room = replace(snap_now, room_id=room_b, mood="thinking", mood_label="思索", live_mood={"mood_label": "思索"})
        fb_place = bridge.get_scene_art_info(drifted_other_room)
        assert fb_place["has_art"] is True
        assert fb_place["matched_reason"] == "place_fallback"
        assert fb_place["art_key"] == newest_art_key

        # (d) Different place_id MUST NOT borrow room_a's art!
        other_place_snap = replace(snap_now, place_id=other_place.place_id, room_id="")
        miss_place = bridge.get_scene_art_info(other_place_snap)
        assert miss_place["has_art"] is False
        assert miss_place["matched_reason"] == "miss"

        # (e) Commuting snapshot MUST NOT borrow stationary bedroom art!
        commute_snap = replace(
            snap_now,
            status="commuting",
            transit={"mode": "flight", "to_place_id": other_place.place_id, "transit_phase": "cruise", "progress": 0.5},
        )
        miss_commute = bridge.get_scene_art_info(commute_snap)
        assert miss_commute["has_art"] is False
        assert miss_commute["matched_reason"] == "miss"

        # (f) Different role_id MUST NOT see companion_a's art!
        other_role_snap = replace(snap_now, role_id="other_role")
        miss_role = bridge.get_scene_art_info(other_role_snap)
        assert miss_role["has_art"] is False
    finally:
        await bridge.shutdown_art_jobs()
        svc.close()


# ---------------------------------------------------------------------------
# 5. Sibling #4: _hydrate_job_result forwards role_id & world_id scope
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hydrate_job_result_forwards_role_and_world_scope(tmp_path: Path) -> None:
    svc, bridge = _make_service_and_bridge(tmp_path)
    try:
        scene_calls: list[tuple[str, dict]] = []
        map_calls: list[tuple[str, dict]] = []

        def _fake_scene_data(key: str, **kw):
            scene_calls.append((key, kw))
            return {"data_url": "data:image/png;base64,SCENE_OK"}

        def _fake_map_data(key: str, **kw):
            map_calls.append((key, kw))
            return {"data_url": "data:image/png;base64,MAP_OK"}

        with patch.object(bridge, "get_scene_art_data_url", side_effect=_fake_scene_data), \
             patch.object(bridge, "get_map_art_data_url", side_effect=_fake_map_data):
            out_scene = bridge._hydrate_job_result(
                {
                    "job_id": "j1",
                    "kind": "scene_art",
                    "status": "completed",
                    "role_id": "companion_a",
                    "world_id": "w_harbor",
                    "result": {"scene_art": {"has_art": True, "art_key": "art_1", "cache_key": "sc_1"}},
                },
                include_data_url=True,
            )
            out_map = bridge._hydrate_job_result(
                {
                    "job_id": "j2",
                    "kind": "backdrop_indoor",
                    "status": "completed",
                    "role_id": "companion_a",
                    "world_id": "w_harbor",
                    "result": {"art_key": "ma_1"},
                },
                include_data_url=True,
            )

        assert out_scene["result"]["scene_art"]["data_url"] == "data:image/png;base64,SCENE_OK"
        assert out_map["result"]["data_url"] == "data:image/png;base64,MAP_OK"
        assert scene_calls == [("art_1", {"role_id": "companion_a", "world_id": "w_harbor"})]
        assert map_calls == [("ma_1", {"role_id": "companion_a", "world_id": "w_harbor"})]
    finally:
        await bridge.shutdown_art_jobs()
        svc.close()
