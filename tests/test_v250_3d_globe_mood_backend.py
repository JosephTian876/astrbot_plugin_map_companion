"""v2.5.0 Backend Verification: Google-Earth Vector3D Palette/Atmosphere + Live Mood Sync & Custom Mood."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from bridges.scene_art_bridge import SceneArtBridge
from core.geo_gateway import GeoGateway
from core.map_service import MapCompanionService
from core.presence_fsm import build_scene_snapshot
from core.storage import MapStorage
from core.world_models import MOOD_LABELS, PlaceNode, SceneSnapshot, WeatherInfo, World


def test_vector3d_google_earth_palette_hillshade_and_atmosphere() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        storage = MapStorage(tmp_path / "geo.db")
        try:
            gw = GeoGateway(config={}, storage=storage)

            sky = gw._build_sky_config("muji_paper", satellite=False, night=False)
            assert sky["atmosphere-blend"] == 0
            assert gw._build_sky_config("muji_paper", satellite=True, night=False)["atmosphere-blend"] == 0
            assert gw._build_sky_config("muji_paper", satellite=False, night=True)["atmosphere-blend"] == 0

            mock_ofm_style = {
                "version": 8,
                "sources": {"openmaptiles": {"type": "vector", "url": "https://tiles.openfreemap.org/planet"}},
                "layers": [
                    {"id": "background", "type": "background", "paint": {"background-color": "#ffffff"}},
                    {"id": "water", "type": "fill", "source": "openmaptiles", "source-layer": "water", "paint": {"fill-color": "#a0c8f0"}},
                    {"id": "natural_earth", "type": "raster", "source": "ne2_shaded"},
                    {"id": "place_label", "type": "symbol", "source": "openmaptiles", "layout": {"text-field": "{name}"}},
                ],
            }
            styled = gw._enhance_openfreemap_style(
                mock_ofm_style,
                theme_id="muji_paper",
                tile_base_url="/api",
                style_mode="vector3d",
            )

            bg_layer = next(l for l in styled["layers"] if l.get("type") == "background")
            assert bg_layer["paint"]["background-color"] == "#ebe6da"

            water_layer = next(l for l in styled["layers"] if l.get("id") == "water")
            water_color = water_layer["paint"]["fill-color"]
            assert isinstance(water_color, list) and water_color[0] == "interpolate"
            assert "#2b6cb0" in water_color and "#3b82c4" in water_color and "#6ca6d6" in water_color

            hs_layer = next(l for l in styled["layers"] if l.get("id") == "world-terrain-hillshade")
            assert hs_layer["minzoom"] == 6
            assert hs_layer["maxzoom"] == 12
            assert pytest.approx(hs_layer["paint"]["hillshade-exaggeration"], abs=1e-6) == 0.15
        finally:
            storage.close()


def test_live_mood_manual_override_preserves_synced_and_restores_cleanly() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        svc = MapCompanionService(data_dir=tmp_path)
        try:
            live_payload = {
                "mood": "smile",
                "mood_label": "舒心",
                "mood_summary": "微风拂过阳台，心里暖暖的。",
                "mood_axes": {"joy": 8.2, "anger": 0.4, "sadness": 0.6, "fear": 0.5},
                "intensity": "moderate",
                "baseline": 6.5,
                "source": "companion_live",
            }
            svc.attach_hooks(live_mood_fn=lambda: dict(live_payload))

            sse_events: list[tuple[str, dict]] = []
            orig_pub = svc.publish_sse_event

            def capture_sse(event_type: str, data: dict) -> None:
                sse_events.append((event_type, dict(data)))
                orig_pub(event_type, data)

            svc.publish_sse_event = capture_sse  # type: ignore[method-assign]

            # 1. Manual override to preset "shy" MUST keep live_mood.synced == True and set manual_override == True!
            res_manual = asyncio.run(svc.presence_action({"action": "set_mood", "mood": "shy"}))
            snap_manual = res_manual["scene_snapshot"]
            assert snap_manual["mood"] == "shy"
            assert snap_manual["mood_label"] == MOOD_LABELS["shy"]
            assert snap_manual["live_mood"]["synced"] is True
            assert snap_manual["live_mood"]["manual_override"] is True

            mood_ev_manual = [d for t, d in sse_events if t == "mood_updated"][-1]
            assert mood_ev_manual["synced"] is True, "SSE mood_updated must NEVER overwrite synced to False on manual override"
            assert mood_ev_manual["manual_override"] is True

            # 2. Restoring "auto" MUST clear manual_override and restore exact live mood label "舒心"
            res_auto = asyncio.run(svc.presence_action({"action": "set_mood", "mood": "auto"}))
            snap_auto = res_auto["scene_snapshot"]
            assert snap_auto["mood"] == "smile"
            assert snap_auto["mood_label"] == "舒心"
            assert snap_auto["live_mood"]["synced"] is True
            assert snap_auto["live_mood"]["manual_override"] is False
            assert snap_auto["custom_mood_note"] == ""

            mood_ev_auto = [d for t, d in sse_events if t == "mood_updated"][-1]
            assert mood_ev_auto["synced"] is True
            assert mood_ev_auto["manual_override"] is False
        finally:
            svc.storage.close()


def test_custom_mood_label_and_note_persist_and_wire_into_art_prompt() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        svc = MapCompanionService(data_dir=tmp_path)
        try:
            svc.attach_hooks(
                live_mood_fn=lambda: {
                    "mood": "calm",
                    "mood_label": "静谧",
                    "mood_summary": "听着黑胶唱片。",
                    "mood_axes": {"joy": 6.0},
                    "source": "companion_live",
                }
            )

            note_text = "托腮望着窗外细雨，眼底带着温柔笑意"
            res = asyncio.run(
                svc.presence_action(
                    {
                        "action": "set_mood",
                        "mood": "custom",
                        "mood_label": "微醺惬意",
                        "mood_note": note_text,
                    }
                )
            )
            snap_dict = res["scene_snapshot"]
            assert snap_dict["mood"] == "custom"
            assert snap_dict["mood_label"] == "微醺惬意"
            assert snap_dict["custom_mood_note"] == note_text
            assert note_text in snap_dict["status_line"]
            assert snap_dict["live_mood"]["synced"] is True
            assert snap_dict["live_mood"]["manual_override"] is True

            # Verify SQLite persistence across reload
            role_id = snap_dict["role_id"]
            reloaded = svc.storage.get_presence(role_id)
            assert reloaded is not None
            assert reloaded.mood == "custom"
            assert reloaded.mood_label == "微醺惬意"
            assert reloaded.custom_mood_note == note_text

            # Verify SceneArtBridge wires custom_mood_note straight into T2I prompt
            snap_obj = SceneSnapshot.from_dict(snap_dict)
            bridge = SceneArtBridge(service=svc)
            prompt = bridge._compose_scene_prompt(snap_obj, appearance_hint="dark hair, calm eyes")
            assert "微醺惬意" in prompt
            assert f"custom expression nuance: {note_text}" in prompt

            # Verify group scope strictly strips private custom_mood_note
            place = PlaceNode(place_id="p1", world_id="w1", name="湖畔书屋", city="港口", lat=35.0, lng=139.0)
            world = World(world_id="w1", name="测试世界", role_id=role_id, role_name="伙伴")
            group_snap = build_scene_snapshot(
                world=world,
                place=place,
                presence=reloaded,
                weather=WeatherInfo(),
                logs=[],
                messages=[],
                scope_kind="group",
            )
            assert group_snap.custom_mood_note == ""
            assert note_text not in group_snap.status_line
        finally:
            svc.storage.close()
