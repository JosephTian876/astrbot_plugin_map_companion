"""Regression tests for v3.3.0 Real-GPU + Live-QQ QA R1 fixes.

Covers:
1. All 6 canonical UI themes accepted & persisted via ``/api/settings/update`` + legacy compatibility.
2. Untouched legacy ``cafe`` (``layout_rev=1``, ``origin_kind="archetype"``, empty palette/wall_materials)
   auto-upgraded in-place to v3.3.0 ``viennese_cafe`` while ``layout_rev=2`` user-edited & non-archetype
   spaces stay 100% untouched.
3. ``CompanionBridge`` short-TTL caches (``get_companion_snapshot`` & ``get_connected_role_profile``),
   immediate push-callback invalidation, ``resolve_active_context`` hot-path skip, legacy orphan
   ``presence_state`` role aliasing without breaking 2-role isolation, and ``daily_outfit`` repr sanitization.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.web_server import MapWebServer
from core.indoor_archetypes import VENUE_STYLE_PRESETS
from core.map_service import MapCompanionService
from core.room_sync import is_garbled_repr_text, normalize_wardrobe_preview, sanitize_daily_outfit
from core.world_models import (
    CANONICAL_UI_THEMES,
    FloorSpec,
    IndoorSpace,
    PlaceNode,
    PresenceState,
    RoomSpec,
    World,
    normalize_ui_theme,
    resolve_tile_theme_id,
)


class _CountingHostApi:
    """Minimal mock private_companion host API with call counters & mutable snapshot."""

    api_version = "2.5.0"

    def __init__(self, *, role_id: str = "role-1000000001-0000000000000001", role_name: str = "林小满") -> None:
        self.role_id = role_id
        self.role_name = role_name
        self.snapshot_calls = 0
        self.tz_calls = 0
        self.snapshot_payload: dict = {
            "user_id": "100001",
            "role_id": role_id,
            "role_name": role_name,
            "active_schedule": "上午热身与书桌阅读",
            "timezone_mode": "follow_user",
            "effective_role_timezone": "Asia/Shanghai",
            "daily_outfit": {
                "outfit_id": "outfit_2026_12_04",
                "label": "{'negative': 'lowres, artistic error', 'positive': '1girl, knit sweater'}",
                "summary": "{'negative': 'lowres, artistic error', 'positive': '1girl, knit sweater'}",
                "generation_prompt": {"negative": "lowres", "positive": "1girl"},
                "local_date": "2026-12-04",
            },
            "today_outfit": "米白高领针织衫与格纹长裙",
        }

    def register_world_provider(self, plugin_id: str, **callbacks) -> str:
        return f"reg:{plugin_id}"

    def unregister_world_provider(self, reg_id: str) -> bool:
        return True

    def get_timezone_policy(self, user_id: str = "") -> dict:
        self.tz_calls += 1
        return {"timezone_mode": "follow_user", "effective_role_timezone": "Asia/Shanghai"}

    def get_companion_snapshot(self, user_id: str = "", role_id: str = "") -> dict:
        self.snapshot_calls += 1
        return dict(self.snapshot_payload)


class TestV330QaR1Fixes(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config={
                "default_role_id": "role_primary",
                "default_role_name": "林小满",
                "ui_theme": "dawn",
                "enable_online_routing": False,
            },
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    # ----------------------------------------------------- P0 #1: Canonical UI Themes
    async def test_p0_1_all_six_canonical_themes_persisted_via_settings_update(self) -> None:
        web = MapWebServer(self.svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(web.app)) as cli:
            for theme in CANONICAL_UI_THEMES:
                async with cli.post("/api/settings/update", json={"ui_theme": theme}) as resp:
                    self.assertEqual(resp.status, 200)
                    raw = await resp.json()
                    body = raw.get("data", raw) if isinstance(raw, dict) else raw
                    self.assertEqual(body["config"]["ui_theme"], theme)
                    self.assertEqual(self.svc.config["ui_theme"], theme)
                    self.assertEqual(self.svc.storage.get_setting("ui_theme"), theme)
                async with cli.get("/api/bootstrap") as b_resp:
                    self.assertEqual(b_resp.status, 200)
                    b_raw = await b_resp.json()
                    b_body = b_raw.get("data", b_raw) if isinstance(b_raw, dict) else b_raw
                    self.assertEqual(b_body["config"]["ui_theme"], theme)
                    self.assertEqual(b_body["world"]["theme_id"], theme)

            # Backward-compatible legacy themes still persist verbatim
            for legacy in ("muji_paper", "courtyard_sage", "dusk_amber", "classical_copper", "starlight_blueprint"):
                async with cli.post("/api/settings/update", json={"ui_theme": legacy}) as resp:
                    self.assertEqual(resp.status, 200)
                    raw = await resp.json()
                    body = raw.get("data", raw) if isinstance(raw, dict) else raw
                    self.assertEqual(body["config"]["ui_theme"], legacy)

        # Alias mapping & tile theme resolution
        self.assertEqual(normalize_ui_theme("midnight_ink"), "night")
        self.assertEqual(normalize_ui_theme("walnut_study"), "walnut")
        self.assertEqual(normalize_ui_theme("high_contrast"), "contrast")
        self.assertEqual(resolve_tile_theme_id("night"), "starlight_blueprint")
        self.assertEqual(resolve_tile_theme_id("walnut"), "starlight_blueprint")
        self.assertEqual(resolve_tile_theme_id("courtyard"), "courtyard_sage")
        self.assertEqual(resolve_tile_theme_id("dusk"), "dusk_amber")
        self.assertEqual(resolve_tile_theme_id("contrast"), "muji_paper")
        style_night = self.svc.geo_gateway.build_maplibre_style(theme_id="night", tile_base_url="/api")
        self.assertEqual(style_night["projection"], {"type": "globe"})

    # ---------------------------------------- P0 #3: Legacy Café Central Auto-Upgrade
    async def test_p0_3_legacy_cafe_auto_upgrades_while_user_edited_row_stays_untouched(self) -> None:
        _, world, _, _ = self.svc.resolve_active_context()

        cafe_place = PlaceNode(
            place_id="city:central_cafe",
            world_id=world.world_id,
            name="海滨老街咖啡馆",
            kind="cafe",
            city="苏黎世",
            lat=47.3712,
            lng=8.5425,
            indoor_or_outdoor="indoor",
            indoor_space_id="indoor:city_central_cafe",
        )
        self.svc.storage.upsert_place(cafe_place)

        # Seed a pre-v3.3.0 bare white-box legacy cafe row (layout_rev=1, origin_kind='archetype', empty palette/walls)
        legacy_room = RoomSpec(
            room_id="main_hall",
            name="大厅",
            kind="dining",
            flooring="oak_plank",
            x=40,
            y=40,
            w=400,
            h=260,
            furniture=[{"type": "sofa", "label": "旧粉色沙发", "x": 100, "y": 100, "w": 80, "h": 40}],
        )
        legacy_cafe = IndoorSpace(
            space_id="indoor:city_central_cafe",
            place_id=cafe_place.place_id,
            world_id=world.world_id,
            name="海滨老街咖啡馆",
            theme="muji_paper",
            floors=[FloorSpec(floor_id="F1", label="1层", level=1, rooms=[legacy_room])],
            layout_rev=1,
            palette={},
            wall_materials={},
            lighting={},
        )
        self.svc.storage.upsert_indoor_space(legacy_cafe, origin_kind="archetype", archetype="cafe", designed_by="system")

        # Also seed a user-customized cafe (layout_rev=2) that MUST NOT be overwritten!
        edited_place = PlaceNode(
            place_id="city:user_cafe",
            world_id=world.world_id,
            name="我的手作咖啡馆",
            kind="cafe",
            city="苏黎世",
            lat=47.372,
            lng=8.543,
            indoor_or_outdoor="indoor",
            indoor_space_id="indoor:city_user_cafe",
        )
        self.svc.storage.upsert_place(edited_place)
        user_edited_cafe = IndoorSpace(
            space_id="indoor:city_user_cafe",
            place_id=edited_place.place_id,
            world_id=world.world_id,
            name="我的手作咖啡馆",
            theme="muji_paper",
            floors=[FloorSpec(floor_id="F1", label="1层", level=1, rooms=[legacy_room])],
            layout_rev=2,
            palette={},
            wall_materials={},
            lighting={},
        )
        self.svc.storage.upsert_indoor_space(user_edited_cafe, origin_kind="archetype", archetype="cafe", designed_by="system")

        # Trigger upgrade via get_state / ensure_place_indoor_space
        ensured = self.svc.ensure_place_indoor_space(cafe_place.place_id, world_id=world.world_id)
        upgraded = ensured["indoor_space"]
        self.assertEqual(upgraded["space_id"], "indoor:city_central_cafe")
        self.assertEqual(upgraded["place_id"], "city:central_cafe")
        self.assertEqual(upgraded["name"], "海滨老街咖啡馆")
        self.assertEqual(upgraded["palette"]["style_preset"], "viennese_cafe")
        self.assertEqual(upgraded["wall_materials"]["default"], "walnut_wainscot")
        self.assertEqual(upgraded["lighting"]["preset"], "viennese_cafe")
        all_items = [it for rm in upgraded["rooms"] for it in rm.get("furniture", [])]
        self.assertGreaterEqual(len(all_items), 30)
        types = {it["type"] for it in all_items}
        self.assertTrue({"bar_counter", "espresso_machine", "velvet_banquette", "pendant_lamp", "arched_window"} <= types)

        # Persisted in DB with full v3.3.0 preset
        persisted = self.svc.storage.get_indoor_space("indoor:city_central_cafe")
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.palette.get("style_preset"), "viennese_cafe")
        self.assertEqual(persisted.wall_materials.get("default"), VENUE_STYLE_PRESETS["viennese_cafe"]["wall_materials"]["default"])

        # User-edited layout_rev=2 row MUST stay 100% untouched!
        ensured_edited = self.svc.ensure_place_indoor_space(edited_place.place_id, world_id=world.world_id)
        edited_out = ensured_edited["indoor_space"]
        self.assertEqual(edited_out["layout_rev"], 2)
        self.assertEqual(edited_out["palette"], {})
        self.assertEqual(len(edited_out["rooms"]), 1)
        self.assertEqual(edited_out["rooms"][0]["furniture"][0]["label"], "旧粉色沙发")

    # ------------- P0/P1 Performance + Legacy Aliasing + Outfit Repr Sanitization
    async def test_bridge_ttl_cache_invalidation_and_outfit_sanitization(self) -> None:
        host = _CountingHostApi()
        bridge = CompanionBridge(self.svc)
        self.assertTrue(bridge.try_register(host_api=host))
        self.svc.attach_hooks(
            companion_snapshot_fn=bridge.get_companion_snapshot,
            role_profile_fn=bridge.get_connected_role_profile,
            companion_connected_fn=lambda: bridge.is_connected,
        )

        # Reset counters after initial registration sync
        bridge.clear_caches()
        host.snapshot_calls = 0
        host.tz_calls = 0

        # 1. Rapid repeat calls to get_companion_snapshot hit TTL cache
        s1 = bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
        s2 = bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
        self.assertEqual(host.snapshot_calls, 1)
        self.assertEqual(s1["active_schedule"], s2["active_schedule"])

        # Verify daily_outfit repr was sanitized cleanly & fell back to today_outfit
        self.assertNotIn("negative", str(s1["daily_outfit"]))
        self.assertEqual(s1["daily_outfit"]["summary"], "米白高领针织衫与格纹长裙")
        self.assertEqual(s1["daily_outfit"]["label"], "米白高领针织衫与格纹长裙")

        # 2. Push callbacks invalidate snapshot cache immediately (fresh host read + repopulates cache)
        host.snapshot_payload["active_schedule"] = "午后咖啡馆看书"
        before = host.snapshot_calls
        bridge.on_sleep_state_changed({"status": "awake", "is_sleeping": False})
        s3 = bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
        self.assertGreater(host.snapshot_calls, before)
        self.assertEqual(s3["active_schedule"], "午后咖啡馆看书")
        after_s3 = host.snapshot_calls
        bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
        self.assertEqual(host.snapshot_calls, after_s3)

        # Also test invalidation via on_room_hint, on_user_device_context, on_room_sync, on_presence_interaction
        for trigger_fn in (
            lambda: bridge.on_room_hint({"room": "study", "mood": "calm"}),
            lambda: bridge.on_user_device_context({"available": False}),
            lambda: bridge.on_presence_interaction({"action": "observe"}),
        ):
            before = host.snapshot_calls
            trigger_fn()
            bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
            self.assertGreater(host.snapshot_calls, before)

        before = host.snapshot_calls
        await bridge.on_room_sync({"schema": "companion.room-sync.v1", "origin": "private_companion", "decor_style": "classic"})
        bridge.get_companion_snapshot(user_id="100001", role_id="role_primary")
        self.assertGreater(host.snapshot_calls, before)

        # 3. get_connected_role_profile hits 45s TTL cache (and supports explicit invalidation)
        bridge.invalidate_role_profile_cache()
        before_snap = host.snapshot_calls
        p1 = bridge.get_connected_role_profile()
        p2 = bridge.get_connected_role_profile()
        self.assertEqual(p1["role_name"], "林小满")
        self.assertEqual(p2["role_name"], "林小满")
        self.assertEqual(host.snapshot_calls, before_snap + 1)

        # 4. resolve_active_context skips _connected_role_profile when world.role_name is already populated
        profile_calls = 0
        orig_profile = bridge.get_connected_role_profile

        def _counting_profile() -> dict:
            nonlocal profile_calls
            profile_calls += 1
            return orig_profile()

        self.svc.attach_hooks(role_profile_fn=_counting_profile)
        _, world, _, _ = self.svc.resolve_active_context()
        self.assertEqual(world.role_name, "林小满")
        self.assertEqual(profile_calls, 0)

        # 5. /api/state never leaks stringified dict repr in daily_outfit
        state = await self.svc.get_state(scope="private")
        self.assertIsNotNone(state["daily_outfit"])
        self.assertFalse(is_garbled_repr_text(state["daily_outfit"].get("summary")))
        self.assertEqual(state["daily_outfit"].get("summary"), "米白高领针织衫与格纹长裙")

    def test_daily_outfit_sanitization_discards_garbled_reprs(self) -> None:
        garbled = "{'negative': 'lowres, artistic error, bad anatomy', 'positive': '1girl, solo'}"
        self.assertTrue(is_garbled_repr_text(garbled))
        self.assertTrue(is_garbled_repr_text('{"negative": "lowres"}'))
        self.assertFalse(is_garbled_repr_text("米白色羊绒毛衣与黑色百褶裙"))

        # normalize_wardrobe_preview strips garbled label/summary
        w_empty = normalize_wardrobe_preview({"label": garbled, "summary": garbled})
        self.assertEqual(w_empty, {})

        w_clean = normalize_wardrobe_preview({"outfit_id": "o1", "label": garbled, "summary": "暖灰羊毛大衣"})
        self.assertEqual(w_clean["summary"], "暖灰羊毛大衣")
        self.assertEqual(w_clean["label"], "暖灰羊毛大衣")

        # sanitize_daily_outfit drops generation_prompt & garbled strings
        cleaned = sanitize_daily_outfit(
            {"outfit_id": "o2", "summary": garbled, "generation_prompt": {"negative": "lowres"}},
            fallback_text="深蓝学院风外套",
        )
        self.assertIsNotNone(cleaned)
        self.assertNotIn("generation_prompt", cleaned)
        self.assertEqual(cleaned["summary"], "深蓝学院风外套")

    def test_legacy_orphan_presence_aliases_to_sole_world_without_breaking_two_role_isolation(self) -> None:
        _, world, pres, _ = self.svc.resolve_active_context()
        self.assertEqual(world.role_id, "role_primary")

        # Simulate stale orphan presence_state row for host role_id with NO owned world
        orphan_rid = "role-1000000001-0000000000000001"
        self.svc.storage.upsert_presence(
            PresenceState(
                role_id=orphan_rid,
                world_id=world.world_id,
                current_place_id=pres.current_place_id,
                room_id=pres.room_id,
            )
        )
        # Single-world legacy migration resolves cleanly to role_primary
        resolved = self.svc.resolve_canonical_role_id(orphan_rid)
        self.assertEqual(resolved, "role_primary")

        # Second distinct role MUST remain 100% isolated (never collapses onto role_primary!)
        rid_b, world_b, _, _ = self.svc.resolve_active_context(role_id="role-999999-abcdef123456")
        self.assertEqual(rid_b, "role-999999-abcdef123456")
        self.assertNotEqual(world_b.world_id, world.world_id)
        self.assertEqual(world_b.role_id, "role-999999-abcdef123456")


if __name__ == "__main__":
    unittest.main()
