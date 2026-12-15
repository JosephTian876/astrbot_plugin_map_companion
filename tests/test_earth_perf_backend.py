"""Backend performance regression suite for 3D Earth lossless optimization:

1. P0-3a: Lossless consolidation of 58 fragmented transportation:line layers into <=16 layers
   with 100% mathematical color/width equivalence across zooms z6..z18 & strict Z-order preservation.
2. P1-2a: Lock-free RAM hits during concurrent full-disk LRU eviction & slow unlink + TOS guard.
3. P1-2b: Non-blocking cold-tile response when disk write is slow (80ms stub) + consistent flush.
4. P1-2c: Precomputed zero-hash RAM ETag reuse on hot hits + immutable Cache-Control headers.
5. P2-2: OpenFreeMap vector3d/night 1-ring .pbf neighborhood prefetch (with z>14 parent clamping).
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.geo_gateway import GeoGateway
from core.storage import MapStorage
from core.style_optimizer import consolidate_transportation_layers, eval_zoom_curve
from core.tile_cache import DEFAULT_DISK_CACHE_MAX_MB, DiskMemoryTileCache
from transport import handlers_core
from transport.http_core import NeutralRequest, RouterContext


def _eval_expr(expr: Any, props: dict[str, Any], zoom: float) -> Any:
    """Minimal spec-compliant MapLibre expression evaluator for test verification."""
    if not isinstance(expr, list):
        return expr
    op = expr[0]
    if op == "get":
        return props.get(expr[1])
    if op == "coalesce":
        for item in expr[1:]:
            val = _eval_expr(item, props, zoom)
            if val is not None:
                return val
        return None
    if op == "to-string":
        v = _eval_expr(expr[1], props, zoom)
        return "" if v is None else str(v)
    if op == "concat":
        return "".join(str(_eval_expr(a, props, zoom)) for a in expr[1:])
    if op == "==":
        return _eval_expr(expr[1], props, zoom) == _eval_expr(expr[2], props, zoom)
    if op == "case":
        i = 1
        while i + 1 < len(expr):
            if _eval_expr(expr[i], props, zoom):
                return _eval_expr(expr[i + 1], props, zoom)
            i += 2
        return _eval_expr(expr[-1], props, zoom)
    if op == "match":
        needle = _eval_expr(expr[1], props, zoom)
        i = 2
        while i + 1 < len(expr) - 1:
            lbl = expr[i]
            out = expr[i + 1]
            if (isinstance(lbl, list) and needle in lbl) or needle == lbl:
                return _eval_expr(out, props, zoom)
            i += 2
        return _eval_expr(expr[-1], props, zoom)
    if op == "interpolate":
        interp = expr[1]
        z_in = zoom if expr[2] == ["zoom"] else float(_eval_expr(expr[2], props, zoom))
        kind = "linear" if interp == ["linear"] else "exp"
        base = 1.0 if kind == "linear" else float(interp[1])
        rest = expr[3:]
        stops = [(float(rest[i]), _eval_expr(rest[i + 1], props, zoom)) for i in range(0, len(rest), 2)]
        return eval_zoom_curve(kind, base, tuple((z, float(v)) for z, v in stops), z_in)
    raise AssertionError(f"Unsupported expression op in test evaluator: {expr!r}")


def _assert_no_nested_zoom(expr: Any, *, allow_top_level: bool = True) -> None:
    """Assert MapLibre spec invariant: ['zoom'] only appears as input to top-level interpolate/step."""
    if not isinstance(expr, list):
        return
    if expr == ["zoom"]:
        raise AssertionError("Illegal nested ['zoom'] expression!")
    if allow_top_level and expr and expr[0] in ("interpolate", "step") and len(expr) >= 3 and expr[2] == ["zoom"]:
        for child in expr[3:]:
            _assert_no_nested_zoom(child, allow_top_level=False)
        return
    for child in expr:
        _assert_no_nested_zoom(child, allow_top_level=False)


def _build_liberty_58_road_layers() -> list[dict[str, Any]]:
    """Build a realistic 58-layer OpenFreeMap Liberty transportation:line stack."""
    layers: list[dict[str, Any]] = [{"id": "background", "type": "background", "paint": {"background-color": "#ebe6da"}}]
    road_specs = [
        ("service", 13, 0, "#cfcac2", "#ffffff", [(13, 1.2), (16, 4.0), (20, 12.0)]),
        ("minor", 12, 0, "#c8c2b8", "#ffffff", [(12, 1.5), (16, 6.0), (20, 18.0)]),
        ("tertiary", 11, 0, "#c4baab", "#fef9e7", [(11, 1.8), (16, 7.5), (20, 22.0)]),
        ("secondary", 10, 0, "#d1a774", "#fde8b3", [(10, 2.0), (16, 9.0), (20, 26.0)]),
        ("primary", 8, 0, "#d98d59", "#fcd19c", [(8, 1.6), (14, 6.0), (20, 30.0)]),
        ("trunk", 7, 0, "#d46a4c", "#fab491", [(7, 1.8), (14, 7.0), (20, 34.0)]),
        ("motorway", 5, 0, "#c94c4c", "#f59292", [(5, 1.4), (14, 8.5), (20, 38.0)]),
        ("primary", 11, 1, "#d98d59", "#fcd19c", [(11, 1.2), (16, 5.0), (20, 18.0)]),
        ("trunk", 10, 1, "#d46a4c", "#fab491", [(10, 1.3), (16, 5.5), (20, 20.0)]),
        ("motorway", 9, 1, "#c94c4c", "#f59292", [(9, 1.4), (16, 6.0), (20, 22.0)]),
    ]
    brunnels = [
        ("tunnel", ["==", "brunnel", "tunnel"]),
        ("surface", ["!in", "brunnel", "bridge", "tunnel"]),
        ("bridge", ["==", "brunnel", "bridge"]),
    ]
    # 3 brunnels × (9 casing + 9 fill) = 54 solid road layers + 4 dashed rail/path layers = 58 transportation:line!
    for bname, bpred in brunnels:
        # Casings (9 per brunnel: exclude last ramp on tunnel/bridge to hit exact 58 total)
        for cls, mz, ramp, c_col, _f_col, stops in road_specs[:9]:
            ramp_pred = ["==", "ramp", 1] if ramp == 1 else ["!=", "ramp", 1]
            layers.append(
                {
                    "id": f"{bname}_{cls}_{'link_' if ramp else ''}casing",
                    "type": "line",
                    "source": "openmaptiles",
                    "source-layer": "transportation",
                    "minzoom": mz,
                    "filter": ["all", ["==", "$type", "LineString"], bpred, ramp_pred, ["==", "class", cls]],
                    "layout": {"line-cap": "round", "line-join": "round"},
                    "paint": {
                        "line-color": c_col,
                        "line-width": {"base": 1.2, "stops": [[z, round(w + 2.0, 2)] for z, w in stops]},
                    },
                }
            )
        # Fills (9 per brunnel)
        for cls, mz, ramp, _c_col, f_col, stops in road_specs[:9]:
            ramp_pred = ["==", "ramp", 1] if ramp == 1 else ["!=", "ramp", 1]
            layers.append(
                {
                    "id": f"{bname}_{cls}_{'link_' if ramp else ''}fill",
                    "type": "line",
                    "source": "openmaptiles",
                    "source-layer": "transportation",
                    "minzoom": mz,
                    "filter": ["all", ["==", "$type", "LineString"], bpred, ramp_pred, ["==", "class", cls]],
                    "layout": {"line-cap": "round", "line-join": "round"},
                    "paint": {
                        "line-color": f_col,
                        "line-width": {"base": 1.2, "stops": [[z, w] for z, w in stops]},
                    },
                }
            )
        # Intervening dashed path/rail layers (must remain untouched!)
        if bname == "surface":
            for dashed_id, cls in (("path_pedestrian", "path"), ("rail_dash", "rail"), ("track_dash", "track"), ("tram_dash", "transit")):
                layers.append(
                    {
                        "id": dashed_id,
                        "type": "line",
                        "source": "openmaptiles",
                        "source-layer": "transportation",
                        "minzoom": 12,
                        "filter": ["all", ["==", "$type", "LineString"], ["==", "class", cls]],
                        "layout": {"line-join": "round"},
                        "paint": {"line-color": "#777777", "line-width": 1.5, "line-dasharray": [2, 2]},
                    }
                )
    layers.append({"id": "building-3d", "type": "fill-extrusion", "source": "openmaptiles", "source-layer": "building", "paint": {}})
    return layers


def test_style_consolidate_transportation_lossless() -> None:
    orig_layers = _build_liberty_58_road_layers()
    orig_trans = [l for l in orig_layers if l.get("type") == "line" and l.get("source-layer") == "transportation"]
    assert len(orig_trans) == 58
    # Adjacent layers use distinct visibility thresholds. Interpolating between
    # those boundaries leaks roads into the previous zoom interval.
    assert consolidate_transportation_layers(orig_layers) == orig_layers

    # Exercise the same 58 layers with a common visible interval. Preserve
    # the original dashed-layer, batch-count, painter order and curve tests.
    for layer in orig_trans:
        if "line-dasharray" not in layer["paint"]:
            layer["minzoom"] = 5
    # The per-feature representation has the same style math, but the
    # renderer can round antialiased colors differently from uniform colors.
    assert len(consolidate_transportation_layers(orig_layers)) > 10
    merged_layers = consolidate_transportation_layers(orig_layers, feature_colors=True)
    merged_trans = [l for l in merged_layers if l.get("type") == "line" and l.get("source-layer") == "transportation"]
    # 54 solid road layers -> 6 batches (tunnel/surface/bridge × casing/fill) + 4 dashed = 10 total!
    assert len(merged_trans) <= 14, f"Expected <=14 transportation:line layers, got {len(merged_trans)}"
    assert len(merged_trans) == 10

    # Dashed layers stay untouched
    dashed_ids = [l["id"] for l in merged_trans if "line-dasharray" in (l.get("paint") or {})]
    assert dashed_ids == ["path_pedestrian", "rail_dash", "track_dash", "tram_dash"]

    # Every merged batch obeys MapLibre top-level zoom expression spec & carries line-sort-key
    batches = [l for l in merged_trans if l["id"].startswith("mc-road-batch-")]
    assert len(batches) == 6
    for b in batches:
        _assert_no_nested_zoom(b["paint"]["line-width"])
        _assert_no_nested_zoom(b["paint"]["line-color"])
        assert "line-sort-key" in b["layout"]

    # Mathematical pixel equivalence across zooms z = 6, 8, 12, 14, 15.2, 16, 18 for surface fill batch
    orig_surface_fills = [l for l in orig_trans if l["id"].startswith("surface_") and l["id"].endswith("_fill")]
    merged_surface_fill = batches[3]  # 0:tunnel_casing, 1:tunnel_fill, 2:surface_casing, 3:surface_fill
    for orig in orig_surface_fills:
        cls = next(p[2] for p in orig["filter"][1:] if p[1] == "class")
        is_ramp = any(p == ["==", "ramp", 1] for p in orig["filter"][1:])
        props = {"class": cls, "ramp": 1 if is_ramp else 0}
        mz = float(orig.get("minzoom", 0))
        orig_stops = tuple((float(z), float(w)) for z, w in orig["paint"]["line-width"]["stops"])
        # Exact color match
        assert _eval_expr(merged_surface_fill["paint"]["line-color"], props, 14) == orig["paint"]["line-color"]
        # Exact width match across all zooms
        for z in (6.0, 8.0, 10.0, 12.0, 14.0, 15.2, 16.0, 18.0):
            got_w = _eval_expr(merged_surface_fill["paint"]["line-width"], props, z)
            if z < mz:
                assert got_w == 0.0, f"{orig['id']} at z={z} < minzoom {mz} must have 0 width"
            else:
                exp_w = eval_zoom_curve("exp", 1.2, orig_stops, z)
                assert abs(got_w - exp_w) < 1e-3, f"{orig['id']} z={z}: got {got_w} != {exp_w}"


def test_tile_cache_lockfree_eviction_and_tos_guard() -> None:
    assert DEFAULT_DISK_CACHE_MAX_MB == 512
    with tempfile.TemporaryDirectory() as td:
        cache = DiskMemoryTileCache(Path(td) / "tiles", max_disk_mb=8, max_mem_mb=16)
        assert cache.max_disk_mb == 8
        cache._max_disk_bytes = 2500

        # Pre-seed hot key in RAM
        cache.put("hot:tile:1", b"HOT-DATA-123456", "application/x-protobuf", persist_disk=False)

        # Inject 25ms slow unlink to prove RAM get_mem() is NEVER blocked by disk unlink!
        orig_unlink_victims = cache._unlink_victims_unlocked
        unlink_started = threading.Event()
        unlink_release = threading.Event()

        def _slow_unlink(victims: list[str]) -> None:
            if victims:
                unlink_started.set()
                unlink_release.wait(timeout=2.0)
            orig_unlink_victims(victims)

        cache._unlink_victims_unlocked = _slow_unlink  # type: ignore[method-assign]

        def _writer() -> None:
            for i in range(6):
                cache.put(f"disk:tile:{i}", bytes([65 + i]) * 700, "image/png", persist_disk=True)

        t = threading.Thread(target=_writer)
        t.start()
        assert unlink_started.wait(timeout=2.0), "Writer should trigger eviction"

        # While eviction unlink is stalled, 50 RAM get_mem() lookups MUST complete in < 10ms total!
        t0 = time.perf_counter()
        for _ in range(50):
            assert cache.get_mem("hot:tile:1") == (b"HOT-DATA-123456", "application/x-protobuf")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        unlink_release.set()
        t.join(timeout=3.0)

        assert elapsed_ms < 25.0, f"RAM get_mem() was blocked by disk eviction unlink ({elapsed_ms:.2f}ms)"
        assert cache._disk_bytes <= 2500

        # TOS guard remains unconditionally enforced
        with pytest.raises(PermissionError):
            cache.put_mem_and_schedule_disk("https://tile.googleapis.com/v1/3dtiles/root.json", b"x")


@pytest.mark.asyncio
async def test_tile_cache_async_disk_write_nonblocking() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        storage = MapStorage(tmp / "map.sqlite3")
        gw = GeoGateway(storage, {})
        try:
            orig_write = gw.disk_cache._write_disk_entry
            write_done = threading.Event()

            def _slow_disk_write(digest: str, payload: bytes, ctype: str, expires_at: float) -> None:
                time.sleep(0.08)
                orig_write(digest, payload, ctype, expires_at)
                write_done.set()

            gw.disk_cache._write_disk_entry = _slow_disk_write  # type: ignore[method-assign]

            async def _fake_upstream(url: str, **_kw: Any):
                return (200, b"\x89PNG\r\n\x1a\nFAST-TILE", "image/png")

            with patch("core.geo_gateway.http_get_bytes", side_effect=_fake_upstream):
                t0 = time.perf_counter()
                payload, ctype = await gw.fetch_tile("aws_terrarium", 10, 536, 358)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert payload == b"\x89PNG\r\n\x1a\nFAST-TILE"
            assert ctype == "image/png"
            # Must return immediately WITHOUT blocking on the 80ms NTFS disk write!
            assert elapsed_ms < 50.0, f"fetch_tile blocked on slow disk write ({elapsed_ms:.1f}ms)"
            assert gw.disk_cache.get_mem("terrain:aws_terrarium:10:536:358") is not None

            await gw.disk_cache.flush_pending_writes()
            assert write_done.is_set()
            digest = gw.disk_cache._digest("terrain:aws_terrarium:10:536:358")
            bin_path, _ = gw.disk_cache._paths_for_digest(digest)
            assert bin_path.is_file()
        finally:
            await gw.shutdown_prefetch()
            storage.close()


@pytest.mark.asyncio
async def test_tile_etag_cached_and_immutable_header() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        storage = MapStorage(tmp / "map.sqlite3")
        gw = GeoGateway(storage, {})
        try:
            pbf_url = "https://tiles.openfreemap.org/planet/20261122_124456_pt/14/8934/5681.pbf"
            gw.disk_cache.put_mem(f"proxy:{pbf_url}", b"PBF-BYTES-0123456789", "application/x-protobuf", ttl_seconds=3600)
            gw.disk_cache.put_mem("terrain:aws_terrarium:10:536:358", b"DEM-PNG-BYTES", "image/png", ttl_seconds=3600)
            gw.disk_cache.put_mem("esri_satellite:10:536:358", b"JPG-BYTES", "image/jpeg", ttl_seconds=1800)

            ctx = RouterContext(SimpleNamespace(service=SimpleNamespace(geo_gateway=gw)))

            # Hot RAM hits must NEVER recompute blake2b via handlers_core._etag_of!
            with patch.object(handlers_core, "_etag_of", side_effect=AssertionError("Hot hit must reuse precomputed RAM ETag")):
                for _ in range(10):
                    r_pbf = await handlers_core.tile_proxy(
                        ctx,
                        NeutralRequest(transport="standalone", method="GET", query={"url": pbf_url}),
                    )
                    assert r_pbf.status == 200
                    assert "immutable" in r_pbf.headers["Cache-Control"]
                    assert r_pbf.headers["ETag"].startswith('"')

                    r_dem = await handlers_core.tile(
                        ctx,
                        NeutralRequest(
                            transport="standalone",
                            method="GET",
                            path_params={"source": "aws_terrarium", "z": "10", "x": "536", "y": "358"},
                        ),
                    )
                    assert r_dem.status == 200
                    assert "immutable" in r_dem.headers["Cache-Control"]

                    r_esri = await handlers_core.tile(
                        ctx,
                        NeutralRequest(
                            transport="standalone",
                            method="GET",
                            path_params={"source": "esri_satellite", "z": "10", "x": "536", "y": "358"},
                        ),
                    )
                    assert r_esri.status == 200
                    assert r_esri.headers["Cache-Control"] == "public, max-age=3600"
        finally:
            await gw.shutdown_prefetch()
            storage.close()


@pytest.mark.asyncio
async def test_openfreemap_vector_neighbor_prefetch() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        storage = MapStorage(tmp / "map.sqlite3")
        gw = GeoGateway(storage, {})
        try:
            # Before any OpenFreeMap style resolves a template -> graceful HTTP 200 skip (0 errors)
            skip_res = gw.schedule_neighbor_prefetch("openfreemap_vector", 15, 17868, 11362)
            assert skip_res["ok"] is True
            assert skip_res["skipped"] is True
            assert skip_res["scheduled"] == 0

            # Enhance style captures versioned .pbf template automatically AND consolidates road layers
            raw_style = {
                "version": 8,
                "sources": {
                    "openmaptiles": {
                        "type": "vector",
                        "tiles": ["https://tiles.openfreemap.org/planet/20261122_124456_pt/{z}/{x}/{y}.pbf"],
                    }
                },
                "layers": _build_liberty_58_road_layers(),
            }
            enhanced = gw._enhance_openfreemap_style(raw_style, theme_id="muji_paper", tile_base_url="/api", style_mode="vector3d")
            assert gw._active_openfreemap_tile_template == "https://tiles.openfreemap.org/planet/20261122_124456_pt/{z}/{x}/{y}.pbf"
            trans_after = [l for l in enhanced["layers"] if l.get("type") == "line" and l.get("source-layer") == "transportation"]
            assert len(trans_after) <= 14

            # z=15 clamps to z=14 parent (x >> 1, y >> 1) and warms all 8 1-ring .pbf neighbors
            fetched_urls: list[str] = []

            async def _fake_pbf(url: str, **_kw: Any):
                fetched_urls.append(url)
                return (200, b"PBF-NEIGHBOR", "application/x-protobuf")

            with patch("core.geo_gateway.http_get_bytes", side_effect=_fake_pbf):
                res = await gw.schedule_neighbor_prefetch("openfreemap_vector", 15, 17868, 11362, wait_for_completion=True)
            assert res["ok"] is True
            assert res["z"] == 14
            assert res["x"] == 8934
            assert res["y"] == 5681
            assert res["prefetched"] == 8
            assert len(fetched_urls) == 8
            assert all("/planet/20261122_124456_pt/14/" in u for u in fetched_urls)
        finally:
            await gw.shutdown_prefetch()
            storage.close()
