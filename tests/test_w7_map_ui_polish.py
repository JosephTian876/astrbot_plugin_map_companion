"""Wave 7 Desktop + Mobile 3D & Motion VQA Polish Regression Suite (Backend)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.geo_gateway import (
    OPENFREEMAP_DARK_STYLE_URL,
    OPENFREEMAP_LIBERTY_STYLE_URL,
    GeoGateway,
)
from core.map_service import MapCompanionService


def _make_sample_ofm_style() -> dict:
    return {
        "version": 8,
        "sources": {
            "openmaptiles": {
                "type": "vector",
                "tiles": ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"],
            }
        },
        "layers": [
            {"id": "background", "type": "background", "paint": {"background-color": "#0d1626"}},
            {
                "id": "railway_transit",
                "type": "line",
                "source": "openmaptiles",
                "source-layer": "transportation",
                "filter": ["==", ["get", "class"], "rail"],
                "paint": {"line-color": "#ffffff", "line-dasharray": [4, 4]},
            },
            {
                "id": "building",
                "type": "fill",
                "source": "openmaptiles",
                "source-layer": "building",
                "paint": {"fill-color": "#ccc"},
            },
            {
                "id": "building-3d",
                "type": "fill-extrusion",
                "source": "openmaptiles",
                "source-layer": "building",
                "minzoom": 13,
                "paint": {},
            },
            {
                "id": "highway_name_minor",
                "type": "symbol",
                "source": "openmaptiles",
                "source-layer": "transportation_name",
                "layout": {
                    "text-field": "{name}",
                    "text-size": ["interpolate", ["linear"], ["zoom"], 13, 10, 16, 12, 18, 15],
                },
                "paint": {},
            },
            {
                "id": "poi_r1",
                "type": "symbol",
                "source": "openmaptiles",
                "source-layer": "poi",
                "filter": ["all", [">=", ["get", "rank"], 1], ["<", ["get", "rank"], 7]],
                "layout": {"text-field": "{name}"},
                "paint": {},
            },
        ],
    }


def test_w7_vector3d_max_zoom_to_number_dark_railway_and_crisp_labels() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            gw: GeoGateway = svc.geo_gateway
            raw = _make_sample_ofm_style()

            # Light vector3d
            light = gw._enhance_openfreemap_style(
                raw, theme_id="dawn", tile_base_url="/api", style_mode="vector3d"
            )
            assert light["metadata"]["mc_max_zoom"] == 18.2
            b3d = next(l for l in light["layers"] if l["id"] == "building-3d")
            assert b3d["paint"]["fill-extrusion-opacity"] == 1.0
            assert b3d["paint"]["fill-extrusion-height"][6] == [
                "to-number", ["get", "render_height"], ["get", "height"], 12
            ]
            assert b3d["paint"]["fill-extrusion-base"][6] == [
                "to-number", ["get", "render_min_height"], ["get", "min_height"], 0
            ]
            assert "world-hillshade-dem" in light["sources"]
            hs = next(l for l in light["layers"] if l["id"] == "world-terrain-hillshade")
            assert hs["source"] == "world-hillshade-dem"
            poi = next(l for l in light["layers"] if l["id"] == "poi_r1")
            assert poi["filter"] == [
                "all",
                ["all", ["==", ["typeof", ["get", "rank"]], "number"], [">=", ["get", "rank"], 1]],
                ["all", ["==", ["typeof", ["get", "rank"]], "number"], ["<", ["get", "rank"], 7]],
            ]

            # Dark vector3d (starlight_blueprint / night)
            dark = gw._enhance_openfreemap_style(
                raw, theme_id="night", tile_base_url="/api", style_mode="vector3d"
            )
            assert dark["metadata"]["mc_max_zoom"] == 18.2
            rail = next(l for l in dark["layers"] if l["id"] == "railway_transit")
            assert rail["paint"]["line-color"] == "#4e668a"
            assert rail["paint"]["line-opacity"] == 0.55

            lbl = next(l for l in dark["layers"] if l["id"] == "highway_name_minor")
            assert lbl["paint"]["text-color"] == "#edf3ff"
            assert lbl["paint"]["text-halo-color"] == "#0a1222"
            assert lbl["paint"]["text-halo-width"] == 1.35
            assert lbl["paint"]["text-halo-blur"] == 0.35
            ts = lbl["layout"]["text-size"]
            assert isinstance(ts, list) and ts[0] == "interpolate"
            # Every zoom stop output value must be >= 13
            for k in range(4, len(ts), 2):
                assert ts[k] >= 13, f"Road label stop {ts[k]} must be >= 13"
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_w7_vector3d_night_theme_resolves_openfreemap_dark_style() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )
        try:
            gw: GeoGateway = svc.geo_gateway
            captured_urls: list[tuple[str, str]] = []

            async def fake_resolve(style_url: str, *, theme_id: str, tile_base_url: str, style_mode: str) -> dict:
                captured_urls.append((theme_id, style_url))
                return {"version": 8, "sources": {}, "layers": [], "metadata": {"mc_style_mode": style_mode}}

            with patch.object(gw, "_resolve_openfreemap_variant", side_effect=fake_resolve):
                night_style = await gw.build_maplibre_style_resolved(
                    theme_id="night", tile_base_url="/api", map_layer_mode="vector3d"
                )
                dawn_style = await gw.build_maplibre_style_resolved(
                    theme_id="dawn", tile_base_url="/api", map_layer_mode="vector3d"
                )

            assert night_style["metadata"]["mc_style_mode"] == "vector3d"
            assert dawn_style["metadata"]["mc_style_mode"] == "vector3d"
            assert captured_urls == [
                ("night", OPENFREEMAP_DARK_STYLE_URL),
                ("dawn", OPENFREEMAP_LIBERTY_STYLE_URL),
            ]
        finally:
            svc.close()
