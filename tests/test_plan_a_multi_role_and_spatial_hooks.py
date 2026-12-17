"""Plan-A M2 (multi-role/multi-user isolation) & Stage II (spatial hooks + room-sync.v1) tests."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port
from core.map_service import MapCompanionService
from core.room_sync import ROOM_SYNC_SCHEMA


class TestPlanAMultiRoleAndSpatialHooks(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config={"enable_online_routing": False},
            offline_weather_only=True,
        )

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    # -------------------------------------------------------- M1 default port
    def test_m1_default_standalone_port_is_18768_and_honors_web_port(self) -> None:
        self.assertEqual(DEFAULT_STANDALONE_PORT, 18768)
        self.assertEqual(resolve_standalone_port({}), 18768)
        self.assertEqual(resolve_standalone_port({"web_port": 19901}), 19901)
        self.assertEqual(resolve_standalone_port({"standalone_port": 19902}), 19902)
        self.assertEqual(self.svc.config["standalone_port"], 18768)

    # ---------------------------------------- M2 complete multi-role isolation
    async def test_inactive_world_preview_cannot_switch_roles_and_positions_survive_restart(self) -> None:
        from dataclasses import replace
        from core.indoor_archetypes import indoor_id

        rid, original, first, _ = self.svc.resolve_active_context()
        first = self.svc.storage.upsert_presence(replace(first, custom_mood_note="owner-only"))
        profile = await self.svc.apply_world_template({"template_id": "campus_town", "mode": "new_profile"})
        target = profile["profile_world"]["world_id"]
        _, _, preview, _ = self.svc.resolve_active_context(rid, target)
        self.assertEqual(preview.world_id, target)
        self.assertEqual(self.svc.storage.get_presence(rid), first)
        with self.assertRaises(ValueError):
            self.svc.storage.upsert_presence(preview)
        with self.assertRaises(ValueError):
            self.svc.resolve_active_context("different-owner", target)
        with self.assertRaises(ValueError):
            self.svc.resolve_active_context(rid, "removed-world")
        with self.assertRaises(ValueError):
            self.svc.storage.upsert_world(replace(original, role_id="different-owner"))
        space = self.svc.storage.list_indoor_spaces(original.world_id)[0]
        with self.assertRaises(ValueError):
            await self.svc.update_indoor_space({"world_id": target, "space_id": space.space_id, "action": "add_floor"})
        with self.assertRaises(ValueError):
            self.svc.storage.upsert_indoor_space(replace(space, world_id=target))
        self.assertEqual(len({indoor_id(w, p) for w in ("一", "二") for p in ("图书馆", "咖啡馆")}), 4)
        await self.svc.switch_world({"world_id": target})
        self.svc.close()
        self.svc = MapCompanionService(data_dir=self.data_dir, offline_weather_only=True)
        self.assertEqual(self.svc.resolve_active_context()[1].world_id, target)
        await self.svc.switch_world({"world_id": original.world_id})
        self.assertEqual(self.svc.storage.get_presence(rid).custom_mood_note, "owner-only")

    async def test_m2_parallel_roles_a_and_b_zero_cross_contamination(self) -> None:
        # 1. Worlds & canonical role resolution: zero single-owner collapsing onto "companion"
        rid_a, world_a, pres_a, place_a = self.svc.resolve_active_context(role_id="role_alpha")
        rid_b, world_b, pres_b, place_b = self.svc.resolve_active_context(role_id="role_beta")
        self.assertEqual(rid_a, "role_alpha")
        self.assertEqual(rid_b, "role_beta")
        self.assertNotEqual(world_a.world_id, world_b.world_id)
        self.assertEqual(world_a.role_id, "role_alpha")
        self.assertEqual(world_b.role_id, "role_beta")

        # 2. Travel albums: strict per-role isolation (read + cross-role delete blocked)
        alb_a = self.svc.record_album_entry(
            {
                "entry_id": "alb_alpha_1",
                "world_id": world_a.world_id,
                "place_id": place_a.place_id,
                "place_name": "阿尔法海湾",
                "city": "大阪",
                "image_url": "/api/scene/art/a1",
                "caption": "角色A的旅途",
            }
        )
        alb_b = self.svc.record_album_entry(
            {
                "entry_id": "alb_beta_1",
                "world_id": world_b.world_id,
                "place_id": place_b.place_id,
                "place_name": "贝塔书房",
                "city": "苏黎世",
                "image_url": "/api/scene/art/b1",
                "caption": "角色B的旅途",
            }
        )
        self.assertEqual(alb_a["role_id"], "role_alpha")
        self.assertEqual(alb_b["role_id"], "role_beta")

        list_a = self.svc.list_album(all_worlds=True, role_id="role_alpha")
        list_b = self.svc.list_album(all_worlds=True, role_id="role_beta")
        self.assertEqual([e["entry_id"] for e in list_a["entries"]], ["alb_alpha_1"])
        self.assertEqual([e["entry_id"] for e in list_b["entries"]], ["alb_beta_1"])

        # Role A cannot delete Role B's album entry
        cross_del = self.svc.delete_album_entry("alb_beta_1", role_id="role_alpha")
        self.assertFalse(cross_del["deleted"])
        self.assertEqual(len(self.svc.list_album(all_worlds=True, role_id="role_beta")["entries"]), 1)

        # 3. User mobile GPS & travel trails: strict per-(user_id, role_id) isolation
        now = time.time()
        self.svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {"available": True, "lat": 34.6937, "lng": 135.5023, "city": "大阪"},
                "user_trail": [{"lat": 34.69, "lng": 135.50, "ts": now - 60}],
            },
            user_id="user_1",
            role_id="role_alpha",
        )
        self.svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {"available": True, "lat": 47.3769, "lng": 8.5417, "city": "苏黎世"},
                "user_trail": [
                    {"lat": 47.37, "lng": 8.54, "ts": now - 120},
                    {"lat": 47.38, "lng": 8.55, "ts": now - 60},
                ],
            },
            user_id="user_2",
            role_id="role_beta",
        )
        # Also test same user_id with two different roles
        self.svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {"available": True, "lat": 35.6762, "lng": 139.6503, "city": "东京"},
                "user_trail": [{"lat": 35.67, "lng": 139.65, "ts": now - 30}],
            },
            role_id="role_alpha",
        )
        self.svc.update_user_device_context(
            {
                "available": True,
                "observed_at": now,
                "location": {"available": True, "lat": 48.1351, "lng": 11.5820, "city": "慕尼黑"},
                "user_trail": [
                    {"lat": 48.13, "lng": 11.58, "ts": now - 90},
                    {"lat": 48.14, "lng": 11.59, "ts": now - 30},
                ],
            },
            role_id="role_beta",
        )
        state_a = await self.svc.get_state(role_id="role_alpha", scope="private")
        state_b = await self.svc.get_state(role_id="role_beta", scope="private")
        self.assertEqual(state_a["user_live_context"]["location"]["city"], "东京")
        self.assertEqual(state_b["user_live_context"]["location"]["city"], "慕尼黑")
        trail_a = state_a["user_live_context"]["user_trail"]
        trail_b = state_b["user_live_context"]["user_trail"]
        self.assertEqual(len(trail_a), 2)
        self.assertEqual(len(trail_b), 3)
        self.assertTrue(all(35.0 <= p["lat"] <= 36.0 for p in trail_a))
        self.assertTrue(all(48.0 <= p["lat"] <= 49.0 for p in trail_b))
        # Also verify (user_id, role_id) 2D isolation: user_1/role_alpha stays in Osaka!
        from core.services.role_scope import bind_scope
        with bind_scope("user_1", "role_alpha"):
            ctx_u1 = self.svc._active_user_live_context()
            self.assertEqual(ctx_u1["location"]["city"], "大阪")
        with bind_scope("user_2", "role_beta"):
            ctx_u2 = self.svc._active_user_live_context()
            self.assertEqual(ctx_u2["location"]["city"], "苏黎世")

        # Revoking role_alpha's GPS does NOT touch role_beta's GPS or trail!
        self.svc.update_user_device_context({"available": False, "reason": "revoked"}, role_id="role_alpha")
        state_a2 = await self.svc.get_state(role_id="role_alpha", scope="private")
        state_b2 = await self.svc.get_state(role_id="role_beta", scope="private")
        self.assertIsNone(state_a2["user_live_context"])
        self.assertEqual(state_b2["user_live_context"]["location"]["city"], "慕尼黑")
        self.assertEqual(len(state_b2["user_live_context"]["user_trail"]), 3)

        # 4. Manual mood overrides: strict per-role isolation
        await self.svc.presence_action(
            {"role_id": "role_alpha", "action": "set_mood", "mood": "smile", "mood_label": "雀跃"}
        )
        await self.svc.presence_action(
            {"role_id": "role_beta", "action": "set_mood", "mood": "tired", "mood_label": "微倦"}
        )
        mood_a = await self.svc.get_state(role_id="role_alpha", scope="private")
        mood_b = await self.svc.get_state(role_id="role_beta", scope="private")
        self.assertEqual(mood_a["presence"]["mood"], "smile")
        self.assertEqual(mood_b["presence"]["mood"], "tired")
        self.assertTrue(mood_a["live_mood"]["manual_override"])
        self.assertTrue(mood_b["live_mood"]["manual_override"])

        # Clearing role_alpha's manual mood does NOT clear role_beta's manual mood!
        await self.svc.presence_action({"role_id": "role_alpha", "action": "set_mood", "mood": "auto"})
        mood_a_after = await self.svc.get_state(role_id="role_alpha", scope="private")
        mood_b_after = await self.svc.get_state(role_id="role_beta", scope="private")
        self.assertFalse(mood_a_after["live_mood"]["manual_override"])
        self.assertTrue(mood_b_after["live_mood"]["manual_override"])
        self.assertEqual(mood_b_after["presence"]["mood"], "tired")

        # 5. UI prefs: strict per-role isolation
        self.svc.update_ui_prefs({"dismissed_hints": ["hint_alpha"], "route_line_mode": "ground_xray"}, role_id="role_alpha")
        self.svc.update_ui_prefs({"dismissed_hints": ["hint_beta"], "route_line_mode": "hover_only"}, role_id="role_beta")
        prefs_a = self.svc.get_ui_prefs(role_id="role_alpha")
        prefs_b = self.svc.get_ui_prefs(role_id="role_beta")
        self.assertIn("hint_alpha", prefs_a["dismissed_hints"])
        self.assertNotIn("hint_beta", prefs_a["dismissed_hints"])
        self.assertEqual(prefs_a["route_line_mode"], "ground_xray")
        self.assertIn("hint_beta", prefs_b["dismissed_hints"])
        self.assertNotIn("hint_alpha", prefs_b["dismissed_hints"])
        self.assertEqual(prefs_b["route_line_mode"], "hover_only")

    # ---------------------------------------- Stage II spatial interaction hooks
    async def test_ordered_session_end_is_atomic_and_replay_safe(self) -> None:
        import asyncio
        from bridges.companion_bridge import CompanionBridge, CEP_ACTIVITY_SCHEMA

        svc = self.svc
        bridge = CompanionBridge(svc)
        rid, world, _, _ = svc.resolve_active_context("role_alpha")
        _, other, original, _ = svc.resolve_active_context("role_beta")
        other_rooms = svc.storage.list_indoor_spaces(other.world_id)
        old = {"schema": CEP_ACTIVITY_SCHEMA, "source": "together", "user_id": "u", "mode": "call",
               "event": "together_room_created", "role_id": rid, "revision": 1, "session_id": "old"}
        first = await bridge.on_spatial_interaction(old)
        self.assertEqual(first["spatial_activity"]["kind"], "voice_call")
        self.assertEqual(first["spatial_activity"]["label"], "语音通话中")
        game = {"schema": CEP_ACTIVITY_SCHEMA, "source": "game", "role_id": rid, "user_id": "u",
                "event": "game_room_created", "game_type": "gomoku", "match_id": "new", "revision": 1}
        started = await bridge.on_spatial_interaction(game)
        self.assertEqual(started["spatial_activity"]["game_name"], "五子棋")
        current = svc.storage.get_presence(rid)
        for bad in (
            {**old, "phase": "end", "revision": 2}, {**old, "phase": "update", "revision": 3},
            {**game, "phase": "unexpected", "revision": 2}, {**game, "active": "false"},
            {**game, "phase": "end", "revision": 1}, {**game, "phase": "end", "revision": -1},
            {**game, "phase": "end", "revision": 2, "user_id": "other"},
            {**game, "role_id": ""}, {**game, "user_id": ""}, {**game, "scope": "group"},
            {**game, "world_id": other.world_id}, {**game, "match_id": ""},
            {**game, "role_id": "unknown"}, {**game, "revision": 2},
        ):
            self.assertFalse((await bridge.on_spatial_interaction(bad))["accepted"], bad)
            self.assertEqual(current, svc.storage.get_presence(rid))
        self.assertIsNone(svc.storage.get_presence("unknown"))
        self.assertEqual(svc.storage.get_presence(other.role_id), original)
        self.assertEqual(svc.storage.list_indoor_spaces(other.world_id), other_rooms)
        self.assertIsNone((await svc.get_state(role_id=rid, user_id="other"))["spatial_activity"])
        held = await svc.get_state(role_id=rid, user_id="u")
        self.assertEqual(held["spatial_activity"]["session_id"], "new")
        self.assertEqual(held["scene_snapshot"]["spatial_activity"], held["spatial_activity"])
        finish = {**game, "active": False, "revision": 2, "result": {"moves": 7}}
        with patch.object(svc.storage, "add_place_memory", side_effect=OSError("disk")):
            self.assertFalse((await bridge.on_spatial_interaction(finish))["accepted"])
        self.assertEqual(svc.storage.get_presence(rid), current)
        replies = await asyncio.gather(*(bridge.on_spatial_interaction(finish) for _ in range(8)))
        self.assertEqual(sum(x["accepted"] for x in replies), 1)
        self.assertFalse(svc.storage.get_presence(rid).co_present)
        self.assertIsNone((await svc.get_state(role_id=rid, user_id="u"))["spatial_activity"])
        svc.close()
        self.svc = MapCompanionService(plugin_root=ROOT, data_dir=self.data_dir,
                                       config={"enable_online_routing": False}, offline_weather_only=True)
        reopened = CompanionBridge(self.svc)
        for replay in (game, finish):
            self.assertFalse((await reopened.on_spatial_interaction(replay))["accepted"])
        matches = [m for m in self.svc.storage.list_place_memories(world.world_id, role_id=rid)
                   if m.metadata.get("source") == "game"]
        self.assertEqual(len(matches), 1)
        self.assertNotIn("session_id", matches[0].metadata)

    async def test_activity_only_lights_the_linked_room_until_redecorated(self) -> None:
        from dataclasses import replace

        svc = self.svc
        rid, world, original, home = svc.resolve_active_context()
        space = svc.storage.get_indoor_space(home.indoor_space_id)
        start = {"source": "together", "role_id": rid, "activity": "watch_party", "session_id": "home"}
        self.assertTrue((await svc.on_presence_interaction(start))["lighting_applied"])
        self.assertEqual(space, svc.storage.get_indoor_space(space.space_id))
        state = await svc.get_state(role_id=rid)
        rendered = next(s for s in state["indoor_spaces"] if s["space_id"] == space.space_id)
        self.assertEqual(rendered["effective_lighting"]["preset"], "screening")
        self.assertEqual(rendered["lighting"], space.lighting)
        manual = replace(space, lighting={"brightness": 0.81}, layout_rev=space.layout_rev + 1)
        svc.storage.upsert_indoor_space(manual)
        state = await svc.get_state(role_id=rid)
        self.assertEqual(state["spatial_activity"]["lighting"], {})
        self.assertFalse(any(s.get("effective_lighting") for s in state["indoor_spaces"]))
        self.assertTrue((await svc.on_presence_interaction({**start, "active": False}))["ok"])
        self.assertEqual(manual, svc.storage.get_indoor_space(space.space_id))
        outdoor = next(p for p in svc.storage.list_places(world.world_id) if not p.indoor_space_id)
        for index, before in enumerate((
            replace(original, current_place_id=outdoor.place_id, room_id=None),
            replace(original, state="commuting", transit={"from_place_id": home.place_id}, room_id=None),
            replace(original, room_id=None),
        )):
            if index == 2:
                svc.storage.upsert_place(replace(home, indoor_space_id=""))
            svc.storage.upsert_presence(before)
            event = {**start, "session_id": f"away-{index}"}
            result = await svc.on_presence_interaction(event)
            self.assertTrue(result["accepted"])
            self.assertFalse(result["lighting_applied"])
            self.assertFalse(result["spatial_activity"]["room_id"])
            self.assertFalse(result["spatial_activity"]["furniture_label"])
            updated = svc.storage.get_presence(rid)
            for field in ("room_id", "current_place_id", "state", "transit", "activity"):
                self.assertEqual(getattr(before, field), getattr(updated, field))
            self.assertTrue((await svc.on_presence_interaction({**event, "phase": "end"}))["ok"])
        self.assertEqual(manual, svc.storage.get_indoor_space(space.space_id))

    async def test_sleep_push_cannot_be_overwritten_by_projection_or_an_incomplete_snapshot(self):
        from datetime import datetime, timedelta, timezone

        svc = self.svc
        rid, _, _, _ = svc.resolve_active_context()
        wake = datetime.now(timezone.utc) + timedelta(hours=2)
        svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": True, "planned_wake_at": wake.isoformat()})
        state = dict(svc._active_sleep_by_role[rid])
        self.assertEqual(state["source"], "push_on_sleep_state_changed")
        await svc.get_state(role_id=rid)
        self.assertEqual(state, svc._active_sleep_by_role[rid])
        self.assertTrue(svc._resolve_sleep_state(rid, snapshot={"mood": "calm"})["is_sleeping"])
        self.assertTrue(svc._resolve_sleep_state(
            rid, snapshot={"is_sleeping": False, "sleep_confirmed": False},
        )["is_sleeping"])
        before = svc.storage.get_presence(rid)
        self.assertFalse(svc.apply_room_hint({"role_id": rid, "room": "study"})["accepted"])
        self.assertEqual(before, svc.storage.get_presence(rid))
        late = wake + timedelta(seconds=10)
        pending = await svc.sync_living_routine(role_id=rid, force=True, now_utc=late, snapshot_override={})
        self.assertEqual(pending["reason"], "sleep_sync_pending")
        self.assertEqual(before, svc.storage.get_presence(rid))
        self.assertTrue(svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": False})["accepted"])
        self.assertFalse(svc._resolve_sleep_state(rid)["is_sleeping"])

    async def test_sleep_cannot_borrow_another_places_room(self) -> None:
        from dataclasses import replace
        from core.sleep_sync import resolve_authoritative_home_bedroom

        svc = self.svc
        rid, world, state, home = svc.resolve_active_context()
        space = svc.storage.get_indoor_space(home.indoor_space_id)
        other = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != home.place_id)
        misplaced = replace(space, place_id=other.place_id)
        for invalid in (misplaced, replace(space, world_id="elsewhere")):
            self.assertEqual(resolve_authoritative_home_bedroom(world, [invalid], [home]), (home, None))
        svc.storage.upsert_place(replace(home, indoor_space_id=""))
        svc.storage.upsert_presence(replace(state, current_place_id=other.place_id, room_id="old"))
        changed = svc.apply_sleep_state_change({"role_id": rid, "is_sleeping": True})
        self.assertEqual(changed["place_id"], home.place_id)
        self.assertFalse(changed["room_id"])
        self.assertFalse(svc.storage.get_presence(rid).room_id)

    async def test_expiry_checks_exact_latest_session_across_users_and_roles(self) -> None:
        from datetime import datetime, timedelta, timezone
        from core.services.role_scope import bind_scope

        svc = self.svc
        rid, world, _, _ = svc.resolve_active_context()
        beta, second, _, _ = svc.resolve_active_context("role_beta")
        one = {"source": "game", "role_id": rid, "user_id": "one", "session_id": "g", "revision": 1}
        two = {**one, "user_id": "two"}
        other = {**one, "role_id": beta}
        for event in (one, other):
            self.assertTrue((await svc.on_presence_interaction(event))["accepted"])
        old = svc.storage.get_presence(rid)
        other_before = svc.storage.get_presence(beta)
        self.assertTrue((await svc.on_presence_interaction({**one, "revision": 2, "phase": "update"}))["accepted"])
        future = datetime.now(timezone.utc) + timedelta(hours=13)
        renewed, expired = svc._maybe_expire_stale_co_present(old, now_utc=future)
        self.assertFalse(expired)
        self.assertNotEqual(old.updated_at, renewed.updated_at)
        self.assertTrue((await svc.on_presence_interaction(two))["accepted"])
        self.assertFalse(svc._maybe_expire_stale_co_present(renewed, now_utc=future)[1])
        latest = svc.storage.get_presence(rid)
        with patch.object(svc.storage, "upsert_presence", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                svc._maybe_expire_stale_co_present(latest, now_utc=future)
        self.assertTrue(svc._maybe_expire_stale_co_present(latest, now_utc=future)[1])
        with bind_scope("two", ""):
            self.assertIsNone(svc._active_spatial_activity(rid, world.world_id))
        with bind_scope("one", ""):
            self.assertIsNotNone(svc._active_spatial_activity(rid, world.world_id))
            self.assertIsNotNone(svc._active_spatial_activity(beta, second.world_id))
        self.assertEqual(svc.storage.get_presence(beta), other_before)
        self.assertTrue(svc._maybe_expire_stale_co_present(other_before, now_utc=future)[1])
        with bind_scope("one", ""):
            self.assertIsNone(svc._active_spatial_activity(beta, second.world_id))
            self.assertIsNotNone(svc._active_spatial_activity(rid, world.world_id))

    async def test_stage2_on_presence_interaction_all_four_sources(self) -> None:
        emitted_capsules: list[dict] = []
        self.svc.attach_hooks(
            memory_capsule_emitter=lambda **kw: (emitted_capsules.append(kw) or {"emitted": True}),
            companion_connected_fn=lambda: True,
        )

        # 1. together (watch_party) -> living room sofa + cozy screening lighting + co_present
        res_tog = await self.svc.on_presence_interaction(
            {
                "schema": "companion.spatial-interaction.v1",
                "source": "together",
                "extension": "together",
                "phase": "start",
                "activity": "watch_party",
                "session_id": "wp_1",
            }
        )
        self.assertTrue(res_tog["ok"])
        self.assertTrue(res_tog["co_present"])
        self.assertTrue(res_tog["lighting_applied"])
        self.assertEqual(res_tog["spatial_activity"]["lighting"]["preset"], "screening")
        st_priv = await self.svc.get_state(scope="private")
        self.assertEqual(st_priv["spatial_activity"]["source"], "together")
        self.assertTrue(st_priv["presence"]["co_present"])
        # Group scope MUST strip private spatial_activity!
        st_grp = await self.svc.get_state(scope="group")
        self.assertIsNone(st_grp["spatial_activity"])

        # End together -> clears spatial_activity & co_present
        res_tog_end = await self.svc.on_presence_interaction(
            {"source": "together", "phase": "end", "activity": "watch_party", "session_id": "wp_1"}
        )
        self.assertFalse(res_tog_end["co_present"])
        self.assertIsNone((await self.svc.get_state(scope="private"))["spatial_activity"])

        # 2. game (gomoku start -> end) -> moves to tea/game table & emits mini memory capsule on end
        res_g1 = await self.svc.on_presence_interaction(
            {"source": "game", "phase": "start", "activity": "gomoku", "session_id": "g_42"}
        )
        self.assertTrue(res_g1["ok"])
        self.assertTrue(res_g1["co_present"])
        res_g2 = await self.svc.on_presence_interaction(
            {
                "source": "game",
                "phase": "end",
                "activity": "gomoku",
                "session_id": "g_42",
                "result": {"winner": "user", "moves": 37},
            }
        )
        self.assertTrue(res_g2["ok"])
        self.assertIsNotNone(res_g2["capsule"])
        self.assertTrue(res_g2["capsule"]["emitted"])
        self.assertEqual(len(emitted_capsules), 1)
        self.assertEqual(emitted_capsules[0]["event_kind"], "game_match_end")
        self.assertIn("五子棋", emitted_capsules[0]["title"])

        # 3. live (Live2D interaction) -> room lighting + mood cue
        res_live = await self.svc.on_presence_interaction(
            {
                "source": "live",
                "phase": "update",
                "activity": "live2d",
                "mood": {"mood": "warm", "mood_label": "暖意", "axes": {"valence": 0.8}},
            }
        )
        self.assertTrue(res_live["ok"])
        self.assertTrue(res_live["mood_updated"])
        self.assertTrue(res_live["lighting_applied"])

        # 4. reality (same city + notable temperature delta) -> weather care + co_present
        _, _, _, cur_place = self.svc.resolve_active_context()
        res_real = await self.svc.on_presence_interaction(
            {
                "source": "reality",
                "phase": "update",
                "activity": "gps",
                "location": {
                    "lat": cur_place.lat + 0.01,
                    "lng": cur_place.lng + 0.01,
                    "city": cur_place.city or cur_place.name,
                },
                "weather": {"temperature_c": 34.0, "code": "clear", "condition": "晴热"},
            }
        )
        self.assertTrue(res_real["ok"])
        self.assertTrue(res_real["weather_care"]["same_city"])
        self.assertTrue(res_real["co_present"])
        self.assertIsNotNone(res_real["weather_care"]["delta_temperature_c"])
        self.assertTrue(res_real["weather_care"]["delta_label"])
        self.assertTrue(res_real["weather_care"]["care_tip"])

        # Cross-stack contract: both /api/state & /api/bootstrap return all 6 Stage II fields + default port 18768
        boot_priv = await self.svc.get_bootstrap(scope="private")
        self.assertEqual(boot_priv["standalone_port"], 18768)
        for key in ("daily_outfit", "last_dream", "body_clock", "cottage_room_sync", "spatial_activity", "reality_care"):
            self.assertIn(key, boot_priv)
        self.assertEqual(boot_priv["spatial_activity"]["source"], "reality")
        self.assertTrue(boot_priv["reality_care"]["same_city"])
        self.assertTrue(boot_priv["reality_care"]["delta_label"])

        # Unsupported event fails cleanly without raising
        bad = await self.svc.on_presence_interaction({"source": "unknown_ext"})
        self.assertFalse(bad["ok"])

    # ---------------------------------------- Stage II room-sync.v1 & state fields
    async def test_stage2_room_sync_bidirectional_and_structured_state_fields(self) -> None:
        pushed_docs: list[dict] = []
        fake_snap = {
            "daily_outfit": {
                "outfit_id": "outfit_2026_12_04",
                "label": "米白针织开衫",
                "summary": "米白色针织开衫配浅灰百褶裙",
                "image_url": "/api/outfit/1.png",
                "local_date": "2026-12-04",
            },
            "last_dream": {
                "title": "玻璃温室里的星河",
                "summary": "梦见在一座飘着茶香的玻璃花房里看流星雨。",
                "mood": "柔和",
                "local_date": "2026-12-04",
            },
            "body_clock": {
                "state": "awake",
                "sleep_pressure": 0.22,
                "awake_minutes": 180,
            },
        }
        self.svc.attach_hooks(
            companion_connected_fn=lambda: True,
            companion_snapshot_fn=lambda: fake_snap,
            room_sync_fn=lambda doc: (pushed_docs.append(doc) or True),
        )

        # Outbound push builds canonical companion.room-sync.v1
        push_res = await self.svc.push_room_sync(decor_style="cabin")
        self.assertTrue(push_res["ok"])
        self.assertTrue(push_res["pushed"])
        self.assertEqual(len(pushed_docs), 1)
        doc = pushed_docs[0]
        self.assertEqual(doc["schema"], ROOM_SYNC_SCHEMA)
        self.assertEqual(doc["origin"], "map_companion")
        self.assertEqual(doc["decor_style"], "cabin")
        self.assertIn("window", push_res["room_sync"])
        self.assertEqual(push_res["room_sync"]["wardrobe"]["outfit_id"], "outfit_2026_12_04")
        self.assertFalse({"window", "wardrobe", "travel_frame", "furniture", "room_layout"}.intersection(doc))

        # Inbound echo from map_companion is skipped cleanly
        echo = await self.svc.apply_room_sync(doc)
        self.assertTrue(echo["ok"])
        self.assertFalse(echo["applied"])
        self.assertEqual(echo["reason"], "self_origin_skipped")

        # Inbound sync from private_companion updates home house_style preserving rooms!
        _, world, _, place = self.svc.resolve_active_context()
        home_sp_before = self.svc.storage.list_indoor_spaces(world.world_id)[0]
        room_count_before = len(home_sp_before.rooms)

        inbound = await self.svc.apply_room_sync(
            {
                "schema": ROOM_SYNC_SCHEMA,
                "origin": "private_companion",
                "revision": 1,
                "decor_style": "loft",
                "window": {
                    "weather_code": "rain",
                    "weather_label": "细雨",
                    "solar_phase": "dusk",
                    "lighting": {"preset": "golden_dusk", "brightness": 0.4},
                },
                "wardrobe": fake_snap["daily_outfit"],
                "travel_frame": {
                    "photo_url": "/api/photos/image/p1",
                    "place_id": place.place_id,
                    "place_name": place.name,
                },
            }
        )
        self.assertTrue(inbound["ok"])
        self.assertTrue(inbound["applied"])
        self.assertTrue(inbound["style_changed"])
        home_sp_after = self.svc.storage.get_indoor_space(home_sp_before.space_id)
        self.assertEqual(home_sp_after.house_style, "loft")
        self.assertEqual(home_sp_after.lighting, home_sp_before.lighting)
        self.assertEqual(home_sp_after.layout_rev, home_sp_before.layout_rev + 1)
        self.assertEqual(len(home_sp_after.rooms), room_count_before)

        # /api/state surfaces daily_outfit, last_dream, body_clock, cottage_room_sync in private scope
        state_priv = await self.svc.get_state(scope="private")
        self.assertEqual(state_priv["daily_outfit"]["outfit_id"], "outfit_2026_12_04")
        self.assertEqual(state_priv["last_dream"]["title"], "玻璃温室里的星河")
        self.assertEqual(state_priv["body_clock"]["state"], "awake")
        self.assertEqual(state_priv["cottage_room_sync"]["schema"], ROOM_SYNC_SCHEMA)
        self.assertEqual(state_priv["cottage_room_sync"]["decor_style"], "loft")
        self.assertEqual(state_priv["scene_snapshot"]["last_dream"]["title"], "玻璃温室里的星河")

        # Group scope strictly suppresses private last_dream
        state_grp = await self.svc.get_state(scope="group")
        self.assertIsNone(state_grp["last_dream"])
        self.assertNotIn("last_dream", state_grp["scene_snapshot"])

    async def test_public_views_never_lookup_private_album_or_reuse_frame_after_removal(self) -> None:
        import json
        from core.world_models import PhotoPin

        rid, world, _, current = self.svc.resolve_active_context()
        place = next(p for p in self.svc.storage.list_places(world.world_id) if p.place_id != current.place_id)
        pin = PhotoPin("private_pin", rid, world.world_id, place.place_id, "owner-only-caption",
                       thumb_ref="./api/photos/image/owner-only", taken_at="2026-03-01T01:02:03+00:00")
        self.svc.storage.add_photo_pin(pin)
        frame = self.svc.build_room_sync_payload(role_id=rid)["travel_frame"]
        self.assertEqual(frame["captured_at"], pin.taken_at)
        self.assertEqual(frame["place_name"], place.name)
        self.svc._room_sync_by_role = {rid: {"travel_frame": frame}}
        with patch.object(self.svc.storage, "list_travel_album", side_effect=AssertionError) as album:
            for public in (
                await self.svc.get_bootstrap(scope="group"), await self.svc.get_state(scope="group"),
                await self.svc.check_world(mode="album", scope="group"),
                await self.svc.get_scene(scope="group"),
            ):
                self.assertNotIn("owner-only", json.dumps(public))
            album.assert_not_called()
        self.svc.delete_photo_pin(pin.pin_id, role_id=rid, world_id=world.world_id)
        self.assertNotIn("owner-only", json.dumps(self.svc.build_room_sync_payload(role_id=rid)))

    async def test_cottage_needs_new_revision_ignores_echo_and_sends_style_only(self) -> None:
        from bridges.companion_bridge import CompanionBridge, normalize_room_sync_payload

        svc = self.svc
        bridge = CompanionBridge(svc)
        rid, world, _, place = svc.resolve_active_context()
        stored = svc.storage.get_indoor_space(place.indoor_space_id)
        received = []
        svc.attach_hooks(room_sync_fn=lambda item: received.append(item) or {"synced": False})
        request = {"schema": ROOM_SYNC_SCHEMA, "role_id": rid, "world_id": world.world_id,
                   "space_id": stored.space_id, "origin": "private_companion", "decor_style": "cabin",
                   "revision": 8, "window": {"lighting": {"brightness": 0.27, "lamps_on": False}},
                   "travel_frame": {}, "wardrobe": {}}
        doc = normalize_room_sync_payload(request)
        self.assertEqual(doc["window"]["lighting"]["brightness"], 0.27)
        self.assertFalse(doc["window"]["lighting"]["lamps_on"])
        self.assertEqual(doc["travel_frame"], {})
        self.assertEqual(doc["revision"], 8)
        svc.config["sync_cottage_house_style"] = False
        self.assertFalse((await bridge.on_room_sync(request))["accepted"])
        self.assertFalse((await svc.apply_room_sync(request))["applied"])
        self.assertEqual((await svc.push_room_sync(decor_style="cabin"))["sync_status"], "local")
        self.assertEqual(received, [])
        self.assertEqual(svc.storage.get_indoor_space(stored.space_id).layout_rev, stored.layout_rev)
        svc.config["sync_cottage_house_style"] = True
        self.assertTrue((await bridge.on_room_sync(request))["applied"])
        for patch in ({"revision": 7}, {"revision": 8}, {"revision": None}, {"origin": "map_companion"},
                      {"space_id": "gone", "revision": 9}):
            self.assertFalse((await bridge.on_room_sync({**request, **patch}))["applied"])
        after = svc.storage.get_indoor_space(stored.space_id)
        self.assertEqual(after.layout_rev, stored.layout_rev + 1)
        self.assertEqual(after.lighting, stored.lighting)
        self.assertTrue(svc.storage.get_indoor_revision(stored.space_id, after.layout_rev))
        self.assertEqual((await svc.push_room_sync(decor_style="loft"))["sync_status"], "pending")
        self.assertEqual(len(received), 1)
        self.assertFalse({"wardrobe", "travel_frame", "lighting", "window", "room_layout"}.intersection(received[0]))

    async def test_stage2_bridge_to_service_spatial_and_room_sync_roundtrip(self) -> None:
        from bridges.companion_bridge import CompanionBridge
        from main import MapCompanionExtensionAPI

        bridge = CompanionBridge(self.svc)
        self.svc.attach_hooks(room_sync_fn=bridge.push_room_sync)

        class _FakePlugin:
            companion_bridge = bridge

        ext_api = MapCompanionExtensionAPI(_FakePlugin())  # type: ignore[arg-type]

        # 1. Spatial interaction via ExtensionAPI -> CompanionBridge -> MapCompanionService
        res = await ext_api.on_presence_interaction(
            {
                "schema": "companion.spatial-interaction.v1",
                "source": "together",
                "extension": "together",
                "phase": "start",
                "activity": "voice_call",
                "session_id": "vc_99",
            }
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["co_present"])
        st = await self.svc.get_state(scope="private")
        self.assertEqual(st["spatial_activity"]["source"], "together")
        self.assertEqual(st["spatial_activity"]["activity"], "voice_call")

        # 2. Inbound companion.room-sync.v1 via ExtensionAPI -> CompanionBridge -> MapCompanionService
        rs = await ext_api.on_room_sync(
            {
                "schema": ROOM_SYNC_SCHEMA,
                "origin": "private_companion",
                "revision": 1,
                "decor_style": "washitsu",
                "window": {"weather_code": "snow", "weather_label": "细雪", "solar_phase": "evening"},
            }
        )
        self.assertTrue(rs["ok"])
        self.assertTrue(rs["applied"])
        st2 = await self.svc.get_state(scope="private")
        self.assertEqual(st2["cottage_room_sync"]["decor_style"], "washitsu")


if __name__ == "__main__":
    unittest.main()
