"""Regression tests:
1. Bounded thread-safe LRU cache & non-blocking async offload for scene-art inline previews
   (bridges/scene_art/common.py, bridges/scene_art/providers.py, transport/handlers_media.py).
2. Clear-night weather qualification (``晴夜``) in ``core/world_context_writer.py``.
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridges.scene_art import common as scene_common  # noqa: E402
from bridges.scene_art.common import (  # noqa: E402
    DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES,
    InlinePreviewCache,
    _INLINE_PREVIEW_CACHE,
    _make_inline_preview,
    _make_inline_preview_async,
)
from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.world_context_writer import (  # noqa: E402
    MAX_WORLD_CONTEXT_TOKENS,
    build_scene_visual_brief_text,
    build_world_live_context,
    estimate_context_tokens,
    format_weather_condition_for_solar_phase,
)
from core.world_models import PlaceNode, SceneSnapshot  # noqa: E402
from transport.handlers_media import (  # noqa: E402
    h_album_list,
    h_photo_pin_data,
    h_photos_list,
    h_scene_art_data,
    h_world_art_data,
)
from transport.http_core import NeutralRequest, RouterContext, STANDALONE  # noqa: E402


def _make_large_png_bytes(width: int = 1360, height: int = 920) -> bytes:
    """Create a deterministic high-entropy PNG guaranteed to exceed the 550 KiB preview threshold."""
    # Random-looking RGB pixels prevent zlib from shrinking the PNG below 550 KiB.
    raw_pixels = os.urandom(width * height * 3)
    img = Image.frombytes("RGB", (width, height), raw_pixels)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    data = buf.getvalue()
    assert len(data) > DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES, f"PNG too small: {len(data)}"
    return data


def _make_small_png_bytes(width: int = 96, height: int = 64) -> bytes:
    img = Image.new("RGB", (width, height), (90, 140, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    assert len(data) <= DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES
    return data


def test_inline_preview_cache_lru_count_bytes_and_thread_safety() -> None:
    cache = InlinePreviewCache(max_entries=3, max_bytes=100)
    cache.put(("k1", "e1", 1280, 86), (b"a" * 30, "image/jpeg"))
    cache.put(("k2", "e1", 1280, 86), (b"b" * 30, "image/jpeg"))
    cache.put(("k3", "e1", 1280, 86), (b"c" * 30, "image/jpeg"))
    assert cache.stats()["entries"] == 3
    assert cache.stats()["total_bytes"] == 90

    # Promote k1 so k2 becomes least-recently-used.
    assert cache.get(("k1", "e1", 1280, 86)) == (b"a" * 30, "image/jpeg")
    cache.put(("k4", "e1", 1280, 86), (b"d" * 30, "image/jpeg"))
    assert cache.get(("k2", "e1", 1280, 86)) is None
    assert cache.get(("k1", "e1", 1280, 86)) is not None
    assert cache.stats()["entries"] == 3
    assert cache.stats()["total_bytes"] == 90

    # Byte-cap eviction: adding an 80-byte entry must evict oldest entries until total <= 100.
    cache.put(("k5", "e1", 1280, 86), (b"e" * 80, "image/jpeg"))
    assert cache.stats()["entries"] == 1
    assert cache.stats()["total_bytes"] == 80
    assert cache.get(("k5", "e1", 1280, 86)) is not None

    # Oversized single entry (> max_bytes) must not flush valid entries or exceed cap.
    cache.put(("huge", "e1", 1280, 86), (b"x" * 120, "image/jpeg"))
    assert cache.get(("huge", "e1", 1280, 86)) is None
    assert cache.get(("k5", "e1", 1280, 86)) is not None
    assert cache.stats()["total_bytes"] == 80

    # Concurrent reads/writes stay consistent under multi-threaded load.
    mt_cache = InlinePreviewCache(max_entries=16, max_bytes=2048)

    def _worker(idx: int) -> None:
        for step in range(40):
            key = (f"k{(idx + step) % 24}", "v1", 1280, 86)
            mt_cache.put(key, (bytes([idx % 256]) * 48, "image/jpeg"))
            _ = mt_cache.get(key)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_worker, range(6)))

    st = mt_cache.stats()
    assert st["entries"] <= 16
    assert st["total_bytes"] <= 2048


def test_make_inline_preview_cache_hit_avoids_redecode_and_honors_dimensions() -> None:
    isolated = InlinePreviewCache(max_entries=8, max_bytes=4 * 1024 * 1024)
    big_png = _make_large_png_bytes()
    small_png = _make_small_png_bytes()

    real_open = Image.open
    decode_calls = 0

    def _counting_open(*args, **kwargs):
        nonlocal decode_calls
        decode_calls += 1
        return real_open(*args, **kwargs)

    with patch.object(scene_common.Image, "open", side_effect=_counting_open):
        # Small payload bypasses PIL and cache completely.
        out_small, mime_small = _make_inline_preview(
            small_png, "image/png", cache_key="scene_art:small", etag="s1", cache=isolated
        )
        assert out_small == small_png and mime_small == "image/png"
        assert decode_calls == 0

        # First transcode decodes once and returns JPEG resized within max_dim.
        p1, m1 = _make_inline_preview(
            big_png, "image/png", max_dim=1280, quality=86, cache_key="scene_art:k1", etag="e1", cache=isolated
        )
        assert m1 == "image/jpeg"
        assert decode_calls == 1
        with real_open(io.BytesIO(p1)) as im:
            assert max(im.width, im.height) <= 1280

        # Second call with identical key/etag/dim/quality hits LRU cache with ZERO PIL decode.
        p2, m2 = _make_inline_preview(
            big_png, "image/png", max_dim=1280, quality=86, cache_key="scene_art:k1", etag="e1", cache=isolated
        )
        assert (p2, m2) == (p1, m1)
        assert decode_calls == 1
        assert isolated.stats()["hits"] >= 1

        # Changing etag, max_dim, or quality produces a distinct cache key and re-transcodes.
        _make_inline_preview(
            big_png, "image/png", max_dim=1280, quality=86, cache_key="scene_art:k1", etag="e2", cache=isolated
        )
        assert decode_calls == 2
        _make_inline_preview(
            big_png, "image/png", max_dim=720, quality=86, cache_key="scene_art:k1", etag="e1", cache=isolated
        )
        assert decode_calls == 3
        _make_inline_preview(
            big_png, "image/png", max_dim=1280, quality=75, cache_key="scene_art:k1", etag="e1", cache=isolated
        )
        assert decode_calls == 4

        # Direct call without explicit cache_key/etag still caches by content digest.
        _make_inline_preview(big_png, "image/png", max_dim=900, cache=isolated)
        assert decode_calls == 5
        _make_inline_preview(big_png, "image/png", max_dim=900, cache=isolated)
        assert decode_calls == 5


@pytest.mark.asyncio
async def test_async_preview_and_media_routes_offload_pil_off_event_loop(tmp_path: Path) -> None:
    _INLINE_PREVIEW_CACHE.clear()
    big_png = _make_large_png_bytes()
    main_tid = threading.get_ident()
    pil_tids: list[int] = []
    real_open = Image.open

    def _slow_tracking_open(*args, **kwargs):
        pil_tids.append(threading.get_ident())
        time.sleep(0.08)
        return real_open(*args, **kwargs)

    # 1. Direct _make_inline_preview_async runs on a worker thread while event loop keeps ticking.
    isolated = InlinePreviewCache(max_entries=8, max_bytes=4 * 1024 * 1024)
    ticks = 0

    async def _heartbeat(stop: asyncio.Event) -> None:
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            await asyncio.sleep(0.01)

    with patch.object(scene_common.Image, "open", side_effect=_slow_tracking_open):
        stop = asyncio.Event()
        hb = asyncio.create_task(_heartbeat(stop))
        try:
            p_bytes, p_mime = await _make_inline_preview_async(
                big_png, "image/png", max_dim=1280, cache_key="scene_art:async1", etag="et1", cache=isolated
            )
        finally:
            stop.set()
            await hb

        assert p_mime == "image/jpeg"
        assert len(p_bytes) > 0
        assert len(pil_tids) == 1
        assert pil_tids[0] != main_tid, "PIL transcode must run off MainThread event loop"
        assert ticks >= 3, f"Event loop should stay responsive during PIL transcode (ticks={ticks})"

        # Cached second async call returns immediately with zero additional PIL decode.
        p2_bytes, p2_mime = await _make_inline_preview_async(
            big_png, "image/png", max_dim=1280, cache_key="scene_art:async1", etag="et1", cache=isolated
        )
        assert (p2_bytes, p2_mime) == (p_bytes, p_mime)
        assert len(pil_tids) == 1

    # 2. SceneArtBridge + transport.handlers_media routes offload PIL & share cache cleanly.
    svc = MapCompanionService(data_dir=tmp_path, config={}, offline_weather_only=True)
    try:
        bridge = SceneArtBridge(svc)
        bridge._write_image_by_key(bridge.scene_art_dir, "sc_perf_1", big_png, meta={"backend": "test"})
        bridge._write_image_by_key(bridge.photo_pins_dir, "ph_perf_1", big_png, meta={"source": "test"})
        bridge._write_image_by_key(bridge.map_art_dir, "ma_perf_1", big_png, meta={"target": "indoor"})

        ctx = RouterContext(SimpleNamespace(service=svc, scene_art_bridge=bridge))
        pil_tids.clear()

        with patch.object(scene_common.Image, "open", side_effect=_slow_tracking_open):
            # Route: GET /api/scene/art-data/{cache_key}
            res1 = await h_scene_art_data(
                ctx, NeutralRequest(transport=STANDALONE, path_params={"cache_key": "sc_perf_1"})
            )
            assert res1.status == 200
            data_url_1 = res1.body["data"]["data_url"]
            assert data_url_1.startswith("data:image/jpeg;base64,")
            assert len(pil_tids) == 1
            assert pil_tids[0] != main_tid

            # Second request hits LRU cache (zero extra PIL decode) and returns identical data_url.
            res2 = await h_scene_art_data(
                ctx, NeutralRequest(transport=STANDALONE, path_params={"cache_key": "sc_perf_1"})
            )
            assert res2.status == 200
            assert res2.body["data"]["data_url"] == data_url_1
            assert len(pil_tids) == 1

            # Bridge async helper also hits the exact same cache entry.
            res3 = await bridge.get_scene_art_data_url_async("sc_perf_1")
            assert res3 is not None and res3["data_url"] == data_url_1
            assert len(pil_tids) == 1

            # get_scene_art_info_async(include_data_url=True) offloads PIL & shares LRU cache with get_scene_art_data_url.
            snap_art, _ = _make_snapshot(solar_phase="night", condition="晴", temp_c=5.0)
            info_cache_key = scene_common._scene_cache_key(
                snap_art.role_id,
                snap_art.place_id,
                snap_art.solar_phase,
                "clear",
                room_id="",
                mood_label=snap_art.mood_label,
                transit_bucket="",
            )
            bridge._write_image_by_key(bridge.scene_art_dir, info_cache_key, big_png, meta={"backend": "test"})
            tids_before_info = len(pil_tids)
            info_out = await bridge.get_scene_art_info_async(snap_art, include_data_url=True)
            assert info_out["has_art"] is True
            assert info_out["data_url"].startswith("data:image/jpeg;base64,")
            assert all(tid != main_tid for tid in pil_tids[tids_before_info:])
            # Subsequent get_scene_art_data_url_async reuses the cached preview without re-decoding via PIL.
            tids_after_info = len(pil_tids)
            data_after_info = await bridge.get_scene_art_data_url_async(info_cache_key)
            assert data_after_info is not None and data_after_info["data_url"] == info_out["data_url"]
            assert len(pil_tids) == tids_after_info

            # Photo pin & world art data routes also offload off MainThread.
            res_ph = await h_photo_pin_data(
                ctx, NeutralRequest(transport=STANDALONE, path_params={"photo_key": "ph_perf_1"})
            )
            assert res_ph.status == 200
            assert res_ph.body["data"]["data_url"].startswith("data:image/jpeg;base64,")
            assert pil_tids[-1] != main_tid

            res_ma = await h_world_art_data(
                ctx, NeutralRequest(transport=STANDALONE, path_params={"art_key": "ma_perf_1"})
            )
            assert res_ma.status == 200
            assert res_ma.body["data"]["data_url"].startswith("data:image/jpeg;base64,")
            assert pil_tids[-1] != main_tid

            # Album & photo-wall batch hydration run on worker threads as well.
            bridge._write_image_by_key(bridge.scene_art_dir, "sc_perf_2", big_png, meta={"backend": "test"})
            fake_svc = SimpleNamespace(
                list_album=lambda **kw: {"entries": [{"art_key": "sc_perf_2"}]},
                list_unified_photos=lambda **kw: {"photos": [{"photo_key": "ph_perf_1"}, {"art_key": "sc_perf_1"}]},
            )
            batch_ctx = RouterContext(SimpleNamespace(service=fake_svc, scene_art_bridge=bridge))
            before_count = len(pil_tids)
            res_alb = await h_album_list(batch_ctx, NeutralRequest(transport=STANDALONE, query={"data": "1"}))
            assert res_alb.status == 200
            assert res_alb.body["data"]["entries"][0]["data_url"].startswith("data:image/jpeg;base64,")
            assert len(pil_tids) == before_count + 1
            assert pil_tids[-1] != main_tid

            res_wall = await h_photos_list(batch_ctx, NeutralRequest(transport=STANDALONE, query={"data": "1"}))
            assert res_wall.status == 200
            assert len(res_wall.body["data"]["photos"]) == 2
            assert all(p["data_url"].startswith("data:image/jpeg;base64,") for p in res_wall.body["data"]["photos"])
            # Both photo_key and art_key were already cached above -> zero extra PIL decode!
            assert len(pil_tids) == before_count + 1

            # Verify JPEG bytes inside data_url are valid.
            decoded_jpeg = base64.b64decode(data_url_1.split(",", 1)[1])
            assert decoded_jpeg[:2] == b"\xff\xd8"
    finally:
        close_fn = getattr(svc.storage, "close", None)
        if callable(close_fn):
            close_fn()


def _make_snapshot(*, solar_phase: str, condition: str, temp_c: float = 5.0) -> tuple[SceneSnapshot, PlaceNode]:
    place = PlaceNode(
        place_id="p_study",
        world_id="w_demo",
        name="书房",
        city="巴黎",
        kind="home",
        lat=48.8566,
        lng=2.3522,
        visual_brief="靠窗的木质书桌与暖光台灯",
    )
    snap = SceneSnapshot(
        snapshot_id="snap_demo",
        captured_at="2026-12-11T13:30:00Z",
        role_id="default",
        role_name="星屿伙伴",
        world_id="w_demo",
        world_mode="real",
        place_id="p_study",
        place_name="书房",
        place_kind="home",
        city="巴黎",
        region="法兰西岛",
        indoor_or_outdoor="indoor",
        has_indoor_floorplan=False,
        indoor_space_id=None,
        room_id=None,
        room_name=None,
        latitude=48.8566,
        longitude=2.3522,
        timezone="Asia/Shanghai",
        local_time_label="21:30 夜晚",
        local_hour=21,
        solar_phase=solar_phase,
        weather={"condition": condition, "temperature_c": temp_c, "code": "clear"},
        status="staying",
        presence_mode="solo",
        co_present=False,
        mood="calm",
        mood_label="平静",
        activity="读书",
        status_line="窗外一片静谧",
        familiarity_score=0.9,
        visit_count=12,
        familiarity_label="常去之地",
        backdrop_key="home_night",
        backdrop_url="",
        character_layer={},
    )
    return snap, place


def test_world_context_writer_qualifies_clear_weather_as_clear_night() -> None:
    assert format_weather_condition_for_solar_phase("晴", "night") == "晴夜"
    assert format_weather_condition_for_solar_phase("晴朗", "night") == "晴夜"
    assert format_weather_condition_for_solar_phase("晴", "blue_hour") == "晴夜"
    assert format_weather_condition_for_solar_phase("晴朗", "blue_hour") == "晴夜"
    assert format_weather_condition_for_solar_phase("晴", "afternoon") == "晴"
    assert format_weather_condition_for_solar_phase("晴朗", "morning") == "晴朗"
    assert format_weather_condition_for_solar_phase("多云", "night") == "多云"
    assert format_weather_condition_for_solar_phase("小雨", "night") == "小雨"
    assert format_weather_condition_for_solar_phase("晴间多云", "night") == "晴间多云"

    for phase, raw_cond in (("night", "晴"), ("night", "晴朗"), ("blue_hour", "晴"), ("blue_hour", "晴朗")):
        snap, place = _make_snapshot(solar_phase=phase, condition=raw_cond, temp_c=5.0)
        ctx = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label="21:30 (CST)",
            timezone_mode="follow_user",
        )
        assert ctx["weather"] == "晴夜 5°C"
        assert estimate_context_tokens(ctx) <= MAX_WORLD_CONTEXT_TOKENS
        brief = build_scene_visual_brief_text(snap=snap, place=place)
        assert "晴夜" in brief
        assert not brief.endswith("，晴") and not brief.endswith("，晴朗")

    # Daytime clear weather & nighttime non-clear weather stay unmodified.
    day_snap, day_place = _make_snapshot(solar_phase="afternoon", condition="晴", temp_c=18.0)
    day_ctx = build_world_live_context(snap=day_snap, place=day_place, local_time_label="14:30 (CST)")
    assert day_ctx["weather"] == "晴 18°C"

    rain_night_snap, rain_night_place = _make_snapshot(solar_phase="night", condition="小雨", temp_c=6.0)
    rain_night_ctx = build_world_live_context(
        snap=rain_night_snap, place=rain_night_place, local_time_label="22:00 (CST)"
    )
    assert rain_night_ctx["weather"] == "小雨 6°C"
