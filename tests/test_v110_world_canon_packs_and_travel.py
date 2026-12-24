"""v1.1.0 Comprehensive Verification Suite:
1. Item 17: Declarative WorldCanon SSOT, zero phantom pets, scene art & VLM review constraints, era-gated slices.
2. Item 12 & 13 + Choice 2A: Real offline geocoder & HD 1:10m Natural Earth packs, China day-1 3D globe, standalone AstrBot native persona, mobile_ark prototype routing.
3. Item 4: Immutable home_base vs current_presence traveling_away + 7-day stale_travel + 1-click return-home + Android WS push + hygiene & version parity.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

import main as map_main
from bridges.companion_bridge import CompanionBridge
from bridges.scene_art.backends import SceneArtBackendsMixin
from bridges.scene_art.common import compose_floorplan_prompt
from core.art_review_gate import build_review_prompt
from core.cocreate_engine import TOPIC_GUIDES
from core.encounter_engine import EncounterEngine
from core.map_service import MapCompanionService
from core.proxy_config import DEFAULT_USER_AGENT
from core.world_context_writer import build_world_live_context
from core.world_generator import (
    _PERSONA_TEMPLATE_IDS,
    _synthesize_fallback_persona_world,
    generate_world_from_persona,
)
from core.world_models import IndoorSpace, PlaceNode, RoomSpec, SceneSnapshot, WeatherInfo, World

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_service(tmp_path: Path, config: dict | None = None) -> MapCompanionService:
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={
            "enable_online_routing": False,
            "enable_companion_bridge": False,
            **(config or {}),
        },
    )


def _create_mini_geocoder_db(packs_dir: Path) -> Path:
    db_path = packs_dir / "pack_offline_geocoder_routing_v1" / "geocoder" / "geocoder.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE countries (iso TEXT PRIMARY KEY, country TEXT NOT NULL);
        CREATE TABLE places (
            geonameid INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            asciiname TEXT NOT NULL,
            zh_name TEXT NOT NULL DEFAULT '',
            ja_name TEXT NOT NULL DEFAULT '',
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            feature_code TEXT NOT NULL DEFAULT 'PPL',
            country_code TEXT NOT NULL DEFAULT '',
            population INTEGER NOT NULL DEFAULT 0,
            timezone TEXT NOT NULL DEFAULT 'UTC'
        );
        CREATE VIRTUAL TABLE places_fts USING fts5(name, asciiname, zh_name, ja_name, content='places', content_rowid='geonameid');
        CREATE VIRTUAL TABLE places_rtree USING rtree(id, min_lat, max_lat, min_lon, max_lon);
        INSERT INTO countries VALUES ('CH', 'Switzerland'), ('CN', 'China');
        INSERT INTO places VALUES (2657896, 'Zurich', 'Zurich', '苏黎世', 'チューリッヒ', 47.36667, 8.55, 'PPLA', 'CH', 421878, 'Europe/Zurich');
        INSERT INTO places VALUES (1799962, 'Nanjing', 'Nanjing', '南京', '南京', 32.0603, 118.7969, 'PPLA', 'CN', 9314685, 'Asia/Shanghai');
        INSERT INTO places_fts(rowid, name, asciiname, zh_name, ja_name)
            SELECT geonameid, name, asciiname, zh_name, ja_name FROM places;
        INSERT INTO places_rtree SELECT geonameid, lat, lat, lon, lon FROM places;
        """
    )
    con.commit()
    con.close()
    return db_path


# =====================================================================
# 1. Item 17: WorldCanon SSOT, Scene Art, Review Gate & Encounter Engine
# =====================================================================


def test_world_canon_persistence_and_context_writer_zero_phantom_pets(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        _, world, _, place = svc.resolve_active_context()
        # Default world has ZERO declared pets
        assert world.world_canon["pets"] == []
        space = svc.storage.list_indoor_spaces(world.world_id)[0]
        assert space.pets == []

        snap = svc._build_snapshot_sync(world=world, presence=svc.storage.get_presence(world.role_id), place=place, scope_kind="private")
        ctx_no_pets = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label="14:30",
            indoor_space=space,
            world_canon=world.world_canon,
            scope_kind="private",
        )
        assert "pets" not in ctx_no_pets, "Unowned pets must emit 0 tokens"

        # Explicitly declare a cat in WorldCanon & persist through SQLite roundtrip
        world.world_canon["pets"] = [{"id": "pet_tuanzi", "species": "cat", "name": "团子", "room_id": space.rooms[0].room_id}]
        world.world_canon["era"] = "modern"
        svc.storage.upsert_world(world)
        reloaded = svc.storage.get_world(world.world_id)
        assert reloaded is not None
        assert len(reloaded.world_canon["pets"]) == 1
        assert reloaded.world_canon["pets"][0]["name"] == "团子"

        ctx_with_pet = build_world_live_context(
            snap=snap,
            place=place,
            local_time_label="14:30",
            indoor_space=space,
            world_canon=reloaded.world_canon,
            scope_kind="private",
        )
        assert ctx_with_pet.get("pets") == ["团子(cat)"]
    finally:
        svc.close()


def test_scene_art_floorplan_and_review_gate_inject_world_canon(tmp_path: Path) -> None:
    space = IndoorSpace(
        space_id="indoor:zurich_apt",
        place_id="p_zurich",
        name="苏黎世公寓 · 3F",
        rooms=[RoomSpec(room_id="living", name="客厅", kind="living", x=40, y=50, w=240, h=180)],
    )
    canon_no_pets = {"era": "ancient", "setting_genre": "ancient", "pets": [], "forbid_visual_elements": ["smartphones"]}
    fp_prompt = compose_floorplan_prompt(space, world_canon=canon_no_pets)
    assert "NO pets, NO cats" in fp_prompt
    assert "NO modern electronics" in fp_prompt
    assert "NO smartphones" in fp_prompt

    # Scene prompt mixin test with real SceneSnapshot
    svc = _make_service(tmp_path)
    try:
        _, world, presence, place = svc.resolve_active_context()
        snap = svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="private")
    finally:
        svc.close()
    mixin = SceneArtBackendsMixin()
    scene_prompt = mixin._compose_scene_prompt(snap, world_canon=canon_no_pets)
    assert "NO pets, NO cats" in scene_prompt
    assert "NO smartphones" in scene_prompt

    # Review gate prompt checks world canon constraints
    fp_review = build_review_prompt("floorplan", {"space_name": "苏黎世公寓", "room_count": 3, "room_names": ["客厅"], "world_canon": canon_no_pets})
    assert "No unowned pets" in fp_review
    assert "ancient" in fp_review
    sc_review = build_review_prompt("scene", {"place_name": "书斋", "world_canon": canon_no_pets})
    assert "No unowned pets" in sc_review


def test_encounter_engine_respects_sleep_and_world_canon_genre() -> None:
    eng = EncounterEngine()
    place = PlaceNode(place_id="p_bridge", world_id="w_ark", name="舰桥休息舱", kind="home", indoor_or_outdoor="indoor")
    weather = WeatherInfo(code="clear", condition="晴", temperature_c=18.0, solar_phase="afternoon")

    # Sleeping status MUST return None (no awake slices!)
    assert eng.generate_slice(place=place, weather=weather, force=True, status="sleeping") is None

    # Sci-fi world gets sci-fi slice, NOT modern tea/umbrella
    scifi_slice = eng.generate_slice(
        place=place,
        weather=weather,
        force=True,
        world_canon={"setting_genre": "scifi", "era": "futuristic"},
    )
    assert scifi_slice is not None
    assert "舷窗" in scifi_slice or "舱室" in scifi_slice
    assert "热茶" not in scifi_slice and "透明伞" not in scifi_slice


# =====================================================================
# 2. Item 12 & 13 + Choice 2A: Offline Packs, China Globe, Native Persona
# =====================================================================


@pytest.mark.asyncio
async def test_choice_2a_offline_geocoder_and_hd_geo_packs_truly_wired(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        packs_dir = svc.data_dir / "packs"
        # 1) Wire offline bilingual geocoder pack
        _create_mini_geocoder_db(packs_dir)
        assert svc.geo_gateway.offline_geocoder.is_available() is True

        t0 = time.perf_counter()
        hits = await svc.geo_gateway.search_poi("苏黎世", mode="city", limit=5)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        pack_hits = [h for h in hits if h.get("source") == "offline_geocoder_pack"]
        assert pack_hits, f"Expected offline_geocoder_pack hit in {hits}"
        assert pack_hits[0]["country_code"] == "CH"
        assert elapsed_ms < 200.0

        rev = svc.geo_gateway.offline_geocoder.reverse_geocode(32.06, 118.80)
        assert rev and rev[0]["zh_name"] == "南京"

        # 2) Wire offline HD 1:10m Natural Earth GeoJSON pack
        hd_geo_dir = packs_dir / "pack_offline_geo_hd_v1" / "geo"
        hd_geo_dir.mkdir(parents=True, exist_ok=True)
        sample_hd = {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"NAME": "Austria"}, "geometry": {"type": "Polygon", "coordinates": [[[16.0, 48.0], [17.0, 48.0], [16.5, 48.5], [16.0, 48.0]]]}}],
        }
        (hd_geo_dir / "ne_10m_admin_0_countries.geojson").write_text(json.dumps(sample_hd), encoding="utf-8")
        (hd_geo_dir / "layers_index.json").write_text(
            json.dumps({"layers": {"countries": {"path": "geo/ne_10m_admin_0_countries.geojson", "scale": "1:10m", "feature_count": 1}}}),
            encoding="utf-8",
        )
        base_geo = svc.get_offline_geo(prefer_hd=False)
        assert base_geo["hd_pack"]["installed"] is True
        assert base_geo["hd_pack"]["scale"] == "1:10m"
        assert "countries" in base_geo["hd_pack"]["layers"]

        hd_geo = svc.get_offline_geo(prefer_hd=True)
        assert hd_geo["metadata"]["scale"] == "1:10m"
        assert len(hd_geo["features"]) == 1
        assert hd_geo["features"][0]["properties"]["NAME"] == "Austria"
        assert svc.get_expansion_capabilities()["capabilities"]["offline_hd_vectors"]
        version = base_geo["hd_pack"]["content_version"]
        layer = hd_geo_dir / "ne_10m_admin_0_countries.geojson"
        sample_hd["features"][0]["properties"]["NAME"] = "Changed"
        layer.write_text(json.dumps(sample_hd), encoding="utf8")
        replacement = svc.get_offline_geo(prefer_hd=True)
        assert version != replacement["hd_pack"]["content_version"]
        assert replacement["features"][0]["properties"]["NAME"] == "Changed"
        layer.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf8")
        assert not svc.get_expansion_capabilities()["capabilities"]["offline_hd_vectors"]
        layer.write_bytes(b"broken")
        assert not svc.get_offline_geo(prefer_hd=True)["hd_pack"]["installed"]
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_geocoder_capabilities_and_multilingual_results_follow_database(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        root = svc.data_dir / "packs"
        db = _create_mini_geocoder_db(root)
        for indexed in (True, False):
            if not indexed:
                svc.geo_gateway.offline_geocoder.close()
                conn = sqlite3.connect(db)
                conn.execute("DROP TABLE places_fts")
                conn.commit()
                conn.close()
            caps = svc.get_expansion_capabilities()["capabilities"]
            assert caps["offline_bilingual_geocoder"]
            assert not caps["offline_regional_routing"]
            for query in ("Zurich", "苏黎世", "チューリッヒ", "苏黎世市"):
                hits = await svc.geo_gateway.search_poi(query, mode="city", purpose="suggest")
                hit = next(row for row in hits if row.get("geonameid") == 2657896)
                assert hit["name"] == "苏黎世" and hit["matched_alias"] == query.removesuffix("市")
                assert hit["timezone"] == "Europe/Zurich" and hit["timezone_known"]
        svc.geo_gateway.offline_geocoder.close()
        db.write_bytes(b"broken")
        assert not svc.geo_gateway.offline_geocoder.is_available()
        assert not svc.get_expansion_capabilities()["capabilities"]["offline_bilingual_geocoder"]
        assert not await svc.geo_gateway.search_poi("チューリッヒ", mode="city", purpose="suggest")
    finally:
        svc.close()


def test_capabilities_and_zoom_depend_on_real_layers(tmp_path: Path, monkeypatch) -> None:
    svc = _make_service(tmp_path)
    try:
        packs = [{"pack_id": "image", "kind": "mbtiles", "status": "ready", "is_vector": False,
                  "max_zoom": 16, "min_zoom": 0, "tile_count": 1}]
        monkeypatch.setattr(svc.offline_packs, "list_installed_packs", lambda: packs)
        monkeypatch.setattr(svc.offline_packs, "list_status", lambda: {"packs": packs})
        caps = svc.get_expansion_capabilities()["capabilities"]
        assert not caps["offline_geo_hd_terrain"] and not caps["pmtiles_v3_streaming"]
        style = svc.offline_packs.build_offline_maplibre_style()
        assert style["metadata"]["mc_max_zoom"] >= 16
        packs[0].update(max_zoom=0, has_dem=True, dem_min_zoom=0, dem_max_zoom=0, dem_tile_count=1)
        style = svc.offline_packs.build_offline_maplibre_style()
        assert style["sources"]["offline-pack-0"]["maxzoom"] == 0
        dem = style["sources"]["world-terrain-dem"]
        assert dem["minzoom"] == dem["maxzoom"] == 0
        assert svc.get_expansion_capabilities()["capabilities"]["offline_geo_hd_terrain"]
    finally:
        svc.close()


def test_china_day1_3d_globe_auto_tier_and_explicit_offline_respected(tmp_path: Path) -> None:
    svc = _make_service(tmp_path, config={"map_engine_tier": "auto", "proxy_url": "", "amap_js_key": "", "tianditu_token": ""})
    try:
        gw = svc.geo_gateway
        with patch.object(gw, "is_amap_proxy_available", return_value=False), patch.object(gw, "_effective_proxy_url", return_value=""):
            # Fresh China user in auto mode MUST NOT be condemned to tier0_offline!
            st_auto = gw.get_engine_status(role_lat=36.0671, role_lng=120.3826, allow_probe=False)
            assert st_auto["resolved_tier"] == "tier1_maplibre"
            assert st_auto["china_no_key_hint"] is True

            # Principle of Least Surprise: explicit tier0_offline is ALWAYS honored!
            gw.update_config({"map_engine_tier": "tier0_offline"})
            st_explicit = gw.get_engine_status(role_lat=36.0671, role_lng=120.3826, allow_probe=False)
            assert st_explicit["resolved_tier"] == "tier0_offline"

            # Explicit AMap key in China still resolves tier2_china_direct in auto mode
            gw.update_config({"map_engine_tier": "auto", "amap_js_key": "demo_key_123"})
            st_amap = gw.get_engine_status(role_lat=36.0671, role_lng=120.3826, allow_probe=False)
            assert st_amap["resolved_tier"] == "tier2_china_direct"
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_standalone_astrbot_native_persona_and_mobile_ark_fallback(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        fake_pmgr = SimpleNamespace(
            default_persona="星海舰长",
            selected_default_persona_v3={
                "name": "星海舰长",
                "prompt": "你是乘坐移动陆行舰穿越边境荒原与星海的科幻舰长，常驻巡航舰桥与机库方舟。",
            },
            personas_v3=[],
        )
        fake_ctx = SimpleNamespace(persona_mgr=fake_pmgr)
        bridge = CompanionBridge(svc, astrbot_context=fake_ctx)
        with patch("bridges.companion_bridge.discover_private_companion_api", return_value=None):
            prof = bridge.get_connected_role_profile()
        assert prof["connected"] is False
        assert prof["native_persona_available"] is True
        assert prof["persona_source"] == "astrbot_native_persona"
        assert prof["role_name"] == "星海舰长"
        assert "移动陆行舰" in prof["persona_text"]

        # mobile_ark is in _PERSONA_TEMPLATE_IDS and fallback routes accurately (not stuck on modern_apartment!)
        assert "mobile_ark" in _PERSONA_TEMPLATE_IDS
        bundle_ark = _synthesize_fallback_persona_world(
            prof["persona_text"],
            prof["role_name"],
            "captain",
            PLUGIN_ROOT / "assets" / "presets",
        )
        assert bundle_ark.world.template_id == "mobile_ark"

        bundle_jn = _synthesize_fallback_persona_world(
            "偏好江南水乡、古风茶室、汉服书斋与竹影庭院的国风生活设定。",
            "清音",
            "qingyin",
            PLUGIN_ROOT / "assets" / "presets",
        )
        assert bundle_jn.world.template_id == "jiangnan_courtyard"

        gen = await generate_world_from_persona(
            "生活在星象塔楼中的魔法师与占卜师奇幻世界观设定",
            role_name="星语",
            llm_callable=None,
            presets_dir=PLUGIN_ROOT / "assets" / "presets",
        )
        assert gen["bundle"].world.template_id == "fantasy_tower"
    finally:
        svc.close()


# =====================================================================
# 3. Item 4: Home = 南京市 vs Traveling in 成都 + Android WS + Hygiene
# =====================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize("finish", ["manual", "tick"])
async def test_private_arrival_checks_original_window_across_restart(tmp_path: Path, finish: str) -> None:
    from dataclasses import replace
    from memory_fixture import private_target

    events = []
    for case in ("private", "group", "revoked", "rebound", "old", "changed_grant"):
        path = tmp_path / case
        svc = _make_service(path, {"enable_companion_bridge": True})
        try:
            rid, world, _, place = svc.resolve_active_context()
            target = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != place.place_id)
            svc.attach_hooks(memory_target_fn=private_target("one"))
            await svc.start_travel({"to_place_id": target.place_id, "scope": "group" if case == "group" else "private"})
            presence = svc.storage.get_presence(rid)
            transit = dict(presence.transit)
            assert transit.get("journey_id")
            if case == "old":
                transit.pop("journey_id")
            if finish == "tick":
                transit["eta_at"] = "2001-01-01T00:00:00+00:00"
            svc.storage.upsert_presence(replace(presence, transit=transit))
            svc.close()
            svc = _make_service(path, {
                "scene_auto_generate": True, "auto_photo_on_arrival": True, "enable_companion_bridge": True,
            })
            window = private_target("two" if case == "rebound" else "one")(role_id=rid)
            if case == "revoked":
                window = {}
            if case == "changed_grant":
                window["authorization_version"] = "changed"
            svc.attach_hooks(
                memory_target_fn=lambda **kw: window,
                memory_capsule_emitter=lambda **kw: events.append(("memory", kw)) or {"emitted": True, "memory_id": "saved"},
                scene_auto_art_trigger_fn=lambda **kw: events.append(("image", kw)) or {"triggered": True},
                autonomous_photo_moment_fn=lambda **kw: events.append(("share", kw)) or {"ok": True},
            )
            events.clear()
            if finish == "tick":
                await svc.tick()
            else:
                await svc.arrive_travel({})
            final = svc.storage.get_presence(rid)
            assert final.current_place_id == target.place_id and not final.transit, case
            if case != "private":
                assert events == [], case
                continue
            log_id = next(data["extra_meta"]["arrival_log_id"] for kind, data in events if kind == "memory")
            assert any(kind == "image" and data["arrival_log_id"] == log_id for kind, data in events)
            saved = svc.journey_receipts.resolve(log_id, rid, world.world_id, target.place_id)
            assert saved["memory_id"] == "saved"
            first = saved["journey_id"]
            for stop in (place, target):
                await svc.start_travel({"to_place_id": stop.place_id})
                await svc.arrive_travel({})
            next_log = [data["extra_meta"]["arrival_log_id"] for kind, data in events if kind == "memory"][-1]
            assert log_id != next_log
            svc.close()
            svc = _make_service(path, {"enable_companion_bridge": True})
            svc.attach_hooks(memory_target_fn=private_target("one"))
            assert svc.journey_receipts.arrival_log(first, rid, world.world_id, target.place_id) == log_id
            updates = []
            svc.attach_hooks(memory_updater=lambda **kw: updates.append(kw) or {"updated": True})
            photo = dict(log_id=log_id, role_id=rid, world_id=world.world_id, place=target, art_key="photo",
                         cache_key="cache", photo_url="./api/photos/image/photo", album_entry_id="entry")
            with patch("core.services.presence_travel.time", SimpleNamespace(monotonic=lambda: 89.0)):
                assert await svc.attach_arrival_photo(**photo) == "updated"
            with patch("core.services.presence_travel.time", SimpleNamespace(monotonic=lambda: 91.0)):
                assert await svc.attach_arrival_photo(**photo) == "updated"
            assert len(updates) == 1 and "content" not in updates[0] and "title" not in updates[0]
            assert updates[0]["extra_meta"]["arrival_log_id"] == log_id
            assert not svc.journey_receipts.resolve(next_log, rid, world.world_id, target.place_id)["art_key"]
            assert await svc.attach_arrival_photo(**{**photo, "place": place}) == "unavailable"
            assert await svc.attach_arrival_photo(**{**photo, "art_key": "another"}) == "already_linked"
            assert len(updates) == 1
        finally:
            svc.close()


def test_home_base_vs_traveling_away_stale_travel_and_return_home(tmp_path: Path) -> None:
    svc = _make_service(
        tmp_path,
        config={
            "user_home_city": "南京市",
            "user_home_lat": 32.0603,
            "user_home_lng": 118.7969,
            "user_home_timezone": "Asia/Shanghai",
        },
    )
    try:
        now = time.time()
        # Report phone GPS in Chengdu (~1,415 km from Nanjing)
        svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {
                    "available": True,
                    "lat": 30.650249,
                    "lng": 103.977702,
                    "city": "成都市",
                    "display_label": "四川省·成都市·武侯区",
                    "captured_at": now,
                    "received_at": now,
                    "ttl_seconds": 1800,
                },
            }
        )
        uh = svc._user_home_dict()
        # Immutable home_base MUST stay 南京市!
        assert uh["home_base"]["city"] == "南京市"
        assert uh["city"] == "成都"
        assert uh["stay_mode"] == "traveling_away"
        assert 1350.0 <= uh["distance_from_home_km"] <= 1480.0
        assert uh["can_confirm_returned_home"] is True

        # Private LLM context gets compact +2 fields; group chat strips ALL user location/home/stay fields!
        _, world, presence, place = svc.resolve_active_context()
        snap_priv = svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="private")
        ctx_priv = build_world_live_context(
            snap=snap_priv, place=place, local_time_label="14:44", scope_kind="private", user_home=uh
        )
        assert ctx_priv.get("user_city") == "成都"
        assert ctx_priv.get("user_home_city") == "南京市"
        assert ctx_priv.get("user_stay_mode") == "traveling_away"

        snap_grp = svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="group")
        ctx_grp = build_world_live_context(
            snap=snap_grp, place=place, local_time_label="14:44", scope_kind="group", user_home=uh
        )
        for secret_k in ("user_city", "user_home_city", "user_stay_mode", "distance_km", "co_present"):
            assert secret_k not in ctx_grp

        # Simulate 36 hours offline (>24h, <=7d): MUST enter stale_travel and NEVER silently teleport back to 南京市!
        with svc._owner_view_scope():
            old_loc = dict(svc._last_known_user_location)
            old_loc["captured_at"] = now - (36 * 3600)
            old_loc["received_at"] = now - (36 * 3600)
            old_loc["expires_at"] = now - (35 * 3600)
            svc._last_known_user_location = old_loc
            svc._live_user_context = None

        uh_36h = svc._user_home_dict()
        assert uh_36h["home_base"]["city"] == "南京市"
        assert uh_36h["city"] == "成都"
        assert uh_36h["freshness"] == "stale_travel"
        assert uh_36h["stay_mode"] == "traveling_away"
        assert "南京市" in uh_36h["stale_hint"]

        # 1-click "我已回到南京" returns cleanly to at_home (0 extra LLM tokens!)
        ret = svc.confirm_user_returned_home()
        assert ret["returned_home"] is True
        assert ret["home_city"] == "南京市"
        uh_home = svc._user_home_dict()
        assert uh_home["stay_mode"] == "at_home"
        assert uh_home["city"] == "南京市"
        assert uh_home["can_confirm_returned_home"] is False

        ctx_home = build_world_live_context(
            snap=svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="private"),
            place=place,
            local_time_label="18:00",
            scope_kind="private",
            user_home=uh_home,
        )
        assert "user_home_city" not in ctx_home
        assert "user_stay_mode" not in ctx_home
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_http_return_home_endpoint_and_sleeping_snapshot(tmp_path: Path) -> None:
    import aiohttp
    from aiohttp import web
    from bridges.web_server import MapWebServer

    svc = _make_service(
        tmp_path,
        config={
            "user_home_city": "南京市",
            "user_home_lat": 32.0603,
            "user_home_lng": 118.7969,
            "user_home_timezone": "Asia/Shanghai",
        },
    )
    server = MapWebServer(svc, host="127.0.0.1", port=0, auth_token="tok_v110_test")
    runner = web.AppRunner(server.app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        now = time.time()
        svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {
                    "available": True,
                    "lat": 30.650249,
                    "lng": 103.977702,
                    "city": "成都市",
                    "captured_at": now,
                    "received_at": now,
                    "ttl_seconds": 1800,
                },
            }
        )
        # Verify sleeping presence status propagates into SceneSnapshot even without external sleep_state
        _, world, pres, place = svc.resolve_active_context()
        pres.state = "sleeping"
        pres.activity = "安静睡眠中"
        svc.storage.upsert_presence(pres)
        snap = svc._build_snapshot_sync(world=world, presence=pres, place=place, scope_kind="private")
        assert snap.status == "sleeping"

        headers = {"Authorization": "Bearer tok_v110_test"}
        async with aiohttp.ClientSession(headers=headers) as cli:
            async with cli.post(f"http://127.0.0.1:{port}/api/user/location/return-home", json={}) as resp:
                assert resp.status == 200
                body = (await resp.json())["data"]
                assert body["returned_home"] is True
                assert body["home_city"] == "南京市"
                assert body["user_home"]["stay_mode"] == "at_home"
            # Group scope must reject return-home with 403
            async with cli.post(
                f"http://127.0.0.1:{port}/api/user/location/return-home?scope=group", json={}
            ) as grp_resp:
                assert grp_resp.status == 403
    finally:
        await runner.cleanup()
        svc.close()


def test_android_ws_push_mobile_event_forwarding(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        pushed: list[tuple[str, str, str, dict]] = []

        class _FakeHost:
            def push_mobile_event(self, user_id: str, namespace: str, event_type: str, data: dict) -> int:
                pushed.append((user_id, namespace, event_type, dict(data)))
                return 1

        bridge = CompanionBridge(svc)
        bridge._host_api = _FakeHost()
        svc.attach_hooks(mobile_event_pusher=bridge.push_mobile_event)

        svc._schedule_broadcast("photo_pinned", {"pin_id": "disabled", "scope_user_id": "fixture-owner"})
        assert not pushed
        svc.config["enable_companion_bridge"] = True
        svc._schedule_broadcast("photo_pinned", {"pin_id": "unknown"})
        assert not pushed
        svc._schedule_broadcast("indoor_layout_updated", {"space_id": "indoor:1", "scope_user_id": "1000010001"})
        svc._schedule_broadcast("photo_pinned", {"pin_id": "pin_1", "scope_user_id": "1000010001"})
        svc._schedule_broadcast("unrelated_ping", {"ok": True})

        assert len(pushed) == 2
        assert pushed[0][:3] == ("1000010001", "map", "indoor_layout_updated")
        assert pushed[1][:3] == ("1000010001", "map", "photo_pinned")
    finally:
        svc.close()


def test_hygiene_no_legacy_tools_version_parity_and_startools_no_repo_pollution(tmp_path: Path) -> None:
    # 1. Version parity across metadata.yaml, pyproject.toml, main.py, proxy_config.py, index.html
    meta = yaml.safe_load((PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8"))
    ver = str(meta["version"])
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", ver)
    assert tuple(map(int, ver.split("."))) >= (1, 1, 0)
    assert f'version = "{ver}"' in (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert map_main.PLUGIN_VERSION == ver
    assert ver in DEFAULT_USER_AGENT
    html = (PLUGIN_ROOT / "pages" / "陪伴地图" / "index.html").read_text(encoding="utf-8")
    m_fe_ver = re.search(r'<meta name="mc-asset-version" content="([0-9]+\.[0-9]+\.[0-9]+)" />', html)
    assert m_fe_ver is not None, "Missing mc-asset-version meta tag in index.html"
    fe_ver = m_fe_ver.group(1)
    assert tuple(map(int, fe_ver.split("."))) >= (1, 1, 0)
    assert f"?v={fe_ver}" in html
    if os.environ.get("CI") or os.environ.get("MAP_ENFORCE_FE_VERSION_PARITY"):
        assert fe_ver == ver, f"Frontend asset version {fe_ver!r} != manifest version {ver!r}"
    page = PLUGIN_ROOT / "pages" / "陪伴地图"
    for file in page.rglob("*"):
        if file.suffix not in {".html", ".js", ".css", ".mjs"} or "vendor" in file.parts:
            continue
        versions = re.findall(r"\?v=([0-9]+\.[0-9]+\.[0-9]+)", file.read_text(encoding="utf-8"))
        assert all(value == fe_ver for value in versions), file.relative_to(page)

    # 2. Zero deleted legacy tool names in TOPIC_GUIDES & SKILL.md
    legacy_deleted = (
        "map_cocreate_draft",
        "map_look_around",
        "map_cobuild_room",
        "map_check_world",
        "map_pin_memory",
        "map_apply_world_template",
        "map_edit_indoor_layout",
        "map_design_floorplan",
        "map_add_landmark",
        "map_generate_illustrated_map",
        "map_create_world",
        "map_plan_itinerary",
        "map_move_to_place",
        "map_manage_place_or_route",
        "map_generate_scene_art",
        "map_manage_wishlist",
    )
    for topic, text in TOPIC_GUIDES.items():
        for old_tool in legacy_deleted:
            assert old_tool not in text, f"TOPIC_GUIDES[{topic!r}] still references deleted tool {old_tool}"
    skill_md = (PLUGIN_ROOT / "skills" / "world-architect" / "SKILL.md").read_text(encoding="utf-8")
    assert len(skill_md.encode("utf-8")) <= 6000
    for old_tool in legacy_deleted:
        assert old_tool not in skill_md, f"SKILL.md still references deleted tool {old_tool}"
    for active_tool in ("map_observe", "map_room_studio", "map_world_edit"):
        assert active_tool in skill_md

    # 3. Standalone StarTools fallback must NOT pollute PLUGIN_ROOT / "data"
    if not map_main._HAS_ASTRBOT:
        custom_dir = tmp_path / "env_isolated_data"
        with patch.dict(os.environ, {"MAP_COMPANION_DATA_DIR": str(custom_dir)}):
            p = map_main.StarTools.get_data_dir("astrbot_plugin_map_companion")
            assert p.resolve() == custom_dir.resolve()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAP_COMPANION_DATA_DIR", None)
            p2 = map_main.StarTools.get_data_dir("astrbot_plugin_map_companion")
            assert p2.resolve() != (PLUGIN_ROOT / "data").resolve()


def test_data_dir_failure_never_writes_to_plugin_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(map_main, "_PLUGIN_ROOT", tmp_path)
    with patch.object(map_main.StarTools, "get_data_dir", side_effect=PermissionError):
        with pytest.raises(PermissionError):
            map_main.MapCompanionPlugin()
    assert not (tmp_path / "data").exists()

    monkeypatch.delenv("MAP_COMPANION_DATA_DIR", raising=False)
    (tmp_path / "data").mkdir()
    legacy = tmp_path / "data" / "world.sqlite3"
    legacy.write_bytes(b"original")
    with pytest.raises(RuntimeError, match="--data-dir"):
        map_main.standalone_data_dir(tmp_path)
    monkeypatch.setenv("MAP_COMPANION_DATA_DIR", str(tmp_path / "env"))
    assert map_main.standalone_data_dir(tmp_path, tmp_path / "cli") == tmp_path / "cli"
    assert legacy.read_bytes() == b"original"
