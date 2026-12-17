"""Regression tests for P0 3D city building restoration (OpenFreeMap live vector 3D + proxy routing + fair-use no-scraping)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from core.geo_gateway import GeoGateway, OPENFREEMAP_LIBERTY_STYLE_URL
from core.offline_packs import ALLOWED_OFFLINE_TILE_HOSTS, assert_offline_source_allowed
from core.proxy_config import (
    ALLOWED_PROXY_HOST_PATH_PREFIXES,
    ALLOWED_TILE_STYLE_PROXY_HOSTS,
    DEFAULT_PROXY_BYPASS_DOMAINS,
    is_ssrf_safe_proxy_target,
    resolve_effective_proxy,
)
from core.storage import MapStorage
from transport.handlers_core import _is_immutable_proxy_asset


def test_openfreemap_live_allowlist_and_proxy_routing_without_bulk_offline_scraping() -> None:
    assert "tiles.openfreemap.org" in ALLOWED_TILE_STYLE_PROXY_HOSTS
    assert "tiles.openfreemap.org" in ALLOWED_PROXY_HOST_PATH_PREFIXES
    # Bulk offline scraping stays strictly forbidden
    assert "tiles.openfreemap.org" not in ALLOWED_OFFLINE_TILE_HOSTS
    with pytest.raises(PermissionError):
        assert_offline_source_allowed("https://tiles.openfreemap.org/planet/20260101/{z}/{x}/{y}.pbf")

    # Live viewport style/tile/font/sprite paths are allowlisted; arbitrary paths blocked
    for good in (
        OPENFREEMAP_LIBERTY_STYLE_URL,
        "https://tiles.openfreemap.org/styles/dark",
        "https://tiles.openfreemap.org/styles/bright",
        "https://tiles.openfreemap.org/planet",
        "https://tiles.openfreemap.org/planet/20260101/14/8936/5681.pbf",
        "https://tiles.openfreemap.org/sprites/ofm_f384/ofm.json",
        "https://tiles.openfreemap.org/fonts/Noto%20Sans/0-255.pbf",
    ):
        ok, reason = is_ssrf_safe_proxy_target(good)
        assert ok, f"Expected live OpenFreeMap URL allowed: {good} ({reason})"

    ok_bad, _ = is_ssrf_safe_proxy_target("https://tiles.openfreemap.org/admin/internal")
    assert ok_bad is False

    # Configured local proxy (e.g. 127.0.0.1:7890) MUST route tiles.openfreemap.org through proxy
    eff, mode = resolve_effective_proxy(
        OPENFREEMAP_LIBERTY_STYLE_URL,
        proxy_url="http://127.0.0.1:7890",
        bypass_domains=DEFAULT_PROXY_BYPASS_DOMAINS,
    )
    assert eff == "http://127.0.0.1:7890"
    assert mode == "proxy"

    # Immutable versioned OpenFreeMap .pbf & sprites get immutable cache headers
    assert _is_immutable_proxy_asset("https://tiles.openfreemap.org/planet/20260101/14/8936/5681.pbf") is True
    assert _is_immutable_proxy_asset("https://tiles.openfreemap.org/sprites/ofm_f384/ofm.json") is True
    assert _is_immutable_proxy_asset("https://tiles.openfreemap.org/planet") is False


@pytest.mark.asyncio
async def test_vector3d_restores_citywide_fill_extrusion_buildings_and_graceful_fallback() -> None:
    fake_liberty = {
        "version": 8,
        "name": "Liberty",
        "sprite": "https://tiles.openfreemap.org/sprites/ofm_f384/ofm",
        "glyphs": "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
        "sources": {"openmaptiles": {"type": "vector", "url": "https://tiles.openfreemap.org/planet"}},
        "layers": [
            {"id": "background", "type": "background", "paint": {"background-color": "#f8f4f0"}},
            {"id": "water", "type": "fill", "source": "openmaptiles", "source-layer": "water", "paint": {"fill-color": "#a0c8f0"}},
            {"id": "building", "type": "fill", "source": "openmaptiles", "source-layer": "building"},
            {"id": "place_city", "type": "symbol", "source": "openmaptiles", "source-layer": "place", "layout": {"text-field": "{name}"}},
        ],
    }
    fake_tilejson = {
        "tilejson": "3.0.0",
        "tiles": ["https://tiles.openfreemap.org/planet/20260101/{z}/{x}/{y}.pbf"],
        "minzoom": 0,
        "maxzoom": 14,
    }

    async def fake_fetch(url: str):
        if "/styles/" in url:
            return json.dumps(fake_liberty).encode("utf-8"), "application/json"
        if url.endswith("/planet"):
            return json.dumps(fake_tilejson).encode("utf-8"), "application/json"
        raise AssertionError(f"Unexpected URL: {url}")

    with tempfile.TemporaryDirectory() as tmp:
        storage = MapStorage(Path(tmp) / "map.sqlite3")
        gw = GeoGateway(storage, {"tile_cache_max_mb": 32, "http_proxy": "http://127.0.0.1:7890"})
        try:
            with patch.object(gw, "fetch_allowlisted_proxy_url", new=AsyncMock(side_effect=fake_fetch)):
                style = await gw.build_maplibre_style_resolved("courtyard", tile_base_url="/api", map_layer_mode="vector3d")
            assert style["metadata"]["mc_style_mode"] == "vector3d"
            assert style["metadata"]["mc_has_3d_buildings"] is True
            assert style["projection"]["type"] == "globe"
            assert style["sources"]["openmaptiles"]["tiles"][0].startswith("/api/tile-proxy?url=")
            extrusions = [lyr for lyr in style["layers"] if lyr.get("type") == "fill-extrusion"]
            assert len(extrusions) == 1
            bldg = extrusions[0]
            assert bldg["source-layer"] == "building"
            assert bldg["minzoom"] == 13.5
            assert bldg["paint"]["fill-extrusion-vertical-gradient"] is True

            # Polite fair-use: no batch prefetch for vector3d
            assert gw.schedule_neighbor_prefetch("vector3d", 14, 8936, 5681)["scheduled"] == 0

            # When genuinely offline, gracefully falls back to raster_fallback
            with patch.object(gw, "fetch_allowlisted_proxy_url", new=AsyncMock(side_effect=RuntimeError("offline"))):
                fb = await gw.build_maplibre_style_resolved("courtyard", tile_base_url="/api", map_layer_mode="vector3d")
            assert fb["metadata"]["mc_style_mode"] == "raster_fallback"
            assert fb["metadata"]["mc_has_3d_buildings"] is False
        finally:
            await gw.shutdown_prefetch()
            storage.close()
