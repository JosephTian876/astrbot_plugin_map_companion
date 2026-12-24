"""Owner live-location view: ``/api/state`` scoping by ``user_id`` + default owner fallback.

Covers the phone-GPS visibility regression where a device sync persisted under
``last_known_user_location_v1:<user_id>:`` but ``GET /api/state`` (no ``user_id``) and
``GET /api/state?user_id=<id>`` both returned ``user_live_context: null``:

(a) explicit ``user_id`` reads exactly that user's live context;
(b) the default view (no ``user_id``) resolves the stored owner location when the
    primary ``("", "")`` scope holds nothing of its own (also across a restart);
(c) an explicit, different ``user_id`` NEVER sees another user's location;
(d) the shared HTTP handlers forward ``user_id`` to the service.

Synthetic ids only.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.map_service import MapCompanionService  # noqa: E402
from transport import handlers_core  # noqa: E402
from transport.http_core import NeutralRequest  # noqa: E402

OWNER_UID = "1000000001"
OTHER_UID = "1000000002"
CONFIG = {
    "enable_online_routing": False,
    "enable_art_vision_review": False,
    "user_home_city": "上海",
    "user_home_lat": 31.2304,
    "user_home_lng": 121.4737,
}


def _phone_snapshot(lat: float, lng: float, city: str, *, ts: float | None = None) -> dict:
    now = time.time() if ts is None else ts
    return {
        "available": True,
        "observed_at": now,
        "location": {
            "available": True,
            "lat": lat,
            "lng": lng,
            "coord_system": "wgs84",
            "city": city,
            "display_label": city,
            "accuracy_m": 32.0,
            "received_at": now,
            "expires_at": now + 1800,
        },
    }


class TestOwnerLiveLocationView(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.svc = self._make_service()

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def _make_service(self) -> MapCompanionService:
        return MapCompanionService(
            plugin_root=ROOT, data_dir=self.data_dir, config=dict(CONFIG), offline_weather_only=True
        )

    def _sync_owner(self, svc: MapCompanionService | None = None, *, ts: float | None = None) -> None:
        (svc or self.svc).update_user_device_context(
            {**_phone_snapshot(34.6937, 135.5023, "大阪", ts=ts), "user_id": OWNER_UID}
        )

    @staticmethod
    def _city(state: dict) -> str | None:
        live = state.get("user_live_context") or {}
        return (live.get("location") or {}).get("city")

    async def test_reset_rejects_delayed_write_and_drops_all_trip_fields(self) -> None:
        from core.services.role_scope import bind_scope

        svc = self.svc
        fix = {**_phone_snapshot(42.0, 128.0, "Away"), "user_id": OWNER_UID}
        fix["wifi_anchor"] = {"kind": "office", "label": "away"}
        svc.update_user_device_context(fix, defer_io=True)
        scope = (OWNER_UID, "")
        queued = svc._pending_device_io_map().pop(scope)
        with bind_scope(*scope):
            returned = svc.confirm_user_returned_home()
            self.assertTrue(returned["returned_home"])
            for row in (returned, returned["scene_snapshot"]):
                for field in ("travel", "trip_plan", "user_trail", "flight_arc", "wifi_anchor", "hud_badges"):
                    self.assertFalse((row.get("user_live_context") or {}).get(field), field)
            svc._execute_device_io_for_scope(scope, queued)
            self.assertIsNone(svc.storage.get_setting(svc._last_known_location_setting_key()))
            svc.update_user_device_context(fix)
            self.assertIsNone(svc.storage.get_setting(svc._last_known_location_setting_key()))
        svc.close()
        self.svc = self._make_service()
        self.assertIsNone(self._city(await self.svc.get_state(user_id=OWNER_UID)))

    async def test_per_role_revocation_survives_shared_location_and_restart(self) -> None:
        self._sync_owner()
        svc = self.svc
        role = "secondary"
        svc.resolve_active_context(role)
        args = {"user_id": OWNER_UID, "role_id": role}
        old = _phone_snapshot(44, 128, "old")
        svc.update_user_device_context({"available": False, "reason": "revoked"}, **args)
        self.assertIsNone(self._city(await svc.get_state(**args)))
        svc.close()
        self.svc = svc = self._make_service()
        self.assertIsNone(self._city(await svc.get_state(**args)))
        svc.update_user_device_context(old, **args)
        self.assertIsNone(self._city(await svc.get_state(**args)))
        self.assertEqual(self._city(await svc.get_state(user_id=OWNER_UID)), "大阪")

    async def test_late_sample_cannot_move_position_or_trigger_weather(self) -> None:
        from unittest.mock import patch

        svc = self.svc
        now = time.time()
        old = _phone_snapshot(43.001234, 128.002345, "old", ts=now)
        old["location"]["captured_at"] = now - 3600
        with patch.object(svc.weather_service, "get_weather", wraps=svc.weather_service.get_weather) as weather:
            svc.update_user_device_context(old, user_id=OWNER_UID)
            stale = await svc.get_state(user_id=OWNER_UID)
            self.assertTrue(stale["user_live_context"]["location"]["stale"])
            self.assertFalse(any("user_live" in c.kwargs.get("cache_key", "") for c in weather.call_args_list))
        self._sync_owner()
        svc.update_user_device_context(old, user_id=OWNER_UID)
        self.assertEqual(self._city(await svc.get_state(user_id=OWNER_UID)), "大阪")

    async def test_failed_clear_is_hidden_until_retry_and_never_replayed(self) -> None:
        from unittest.mock import patch

        svc = self.svc
        svc.update_user_device_context(_phone_snapshot(34, 128, "private-fix"))
        with patch.object(svc.storage, "delete_setting", side_effect=OSError("disk")):
            with self.assertRaisesRegex(RuntimeError, "清理未完成"):
                svc.confirm_user_returned_home()
        self.assertIsNone(self._city(await svc.get_state()))
        self.assertNotIn("private-fix", str(svc.poll_sse_events()))
        svc.close()
        self.svc = svc = self._make_service()
        self.assertIsNone(self._city(await svc.get_state()))
        self.assertFalse(svc.update_user_device_context(_phone_snapshot(35, 128, "new"))["accepted"])
        self.assertTrue(svc.confirm_user_returned_home()["returned_home"])
        self.assertIsNone(svc.storage.get_setting(svc._last_known_location_setting_key()))
        self.assertTrue(svc.update_user_device_context(_phone_snapshot(35, 128, "new"))["accepted"])

    async def test_only_reauthorized_target_can_resume_after_revocation(self) -> None:
        svc = self.svc
        rid, world, _, _ = svc.resolve_active_context()
        target = dict(user_id=OWNER_UID, bot_id="bot-x", platform="local",
                      session_id=f"local:FriendMessage:{OWNER_UID}", persona_id="persona-x",
                      map_role_id=rid, authorization_version="one", account_id="alpha", window_id="A",
                      capabilities=["device_context.read"])
        svc.attach_hooks(memory_target_fn=lambda **_: target)

        def send(payload):
            return svc.update_user_device_context(payload, user_id=OWNER_UID, role_id=rid,
                                                  verified_grant=svc.client_scope(rid))

        self.assertTrue(svc.client_scope(rid))
        self.assertTrue(send(_phone_snapshot(31, 130, "first"))["accepted"])
        self.assertEqual(self._city(await svc.get_state()), "first")
        target["capabilities"] = []
        self.assertIsNone(self._city(await svc.get_state()))
        target["capabilities"] = ["device_context.read"]
        pre_revoke_ts = time.time() - 5.0
        self.assertTrue(send({"available": False, "reason": "revoked"})["accepted"])
        # Pre-revocation stale replay & unverified upload MUST remain blocked
        self.assertFalse(send(_phone_snapshot(32, 130, "old", ts=pre_revoke_ts))["accepted"])
        self.assertFalse(
            svc.update_user_device_context(
                _phone_snapshot(32, 130, "unverified", ts=time.time() + 1.0),
                user_id=OWNER_UID,
                role_id=rid,
                verified_grant="",
            )["accepted"]
        )
        # Fresh upload (sampled > location_reset_at) under the SAME verified CEP grant recovers cleanly
        self.assertTrue(send(_phone_snapshot(32.5, 130.5, "same-grant-fresh", ts=time.time() + 1.0))["accepted"])
        self.assertEqual(self._city(await svc.get_state()), "same-grant-fresh")
        # Explicit revocation followed by re-authorized grant also recovers cleanly, while window switch hides state
        self.assertTrue(send({"available": False, "reason": "revoked"})["accepted"])
        target["authorization_version"] = "two"
        self.assertTrue(send(_phone_snapshot(33, 130, "new", ts=time.time() + 2.0))["accepted"])
        self.assertEqual(self._city(await svc.get_state()), "new")
        target["window_id"] = "B"
        self.assertIsNone(self._city(await svc.get_state()))

    # (a) explicit user_id -> that user's scope
    async def test_explicit_user_id_returns_that_users_live_context(self) -> None:
        self._sync_owner()
        self.assertIsNotNone(self.svc.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))
        state = await self.svc.get_state(scope="private", user_id=OWNER_UID)
        self.assertEqual(self._city(state), "大阪")
        self.assertEqual(state["user_home"]["source"], "reality_phone")
        self.assertAlmostEqual(float(state["user_home"]["lat"]), 34.6937, places=3)
        self.assertEqual(state["scene_snapshot"]["user_live_context"]["location"]["city"], "大阪")

    # (b) default view resolves the owner's stored location (in-memory and after restart)
    async def test_default_state_resolves_owner_location_when_primary_scope_empty(self) -> None:
        self._sync_owner()
        state = await self.svc.get_state(scope="private")
        self.assertEqual(self._city(state), "大阪")
        self.assertEqual(state["user_home"]["source"], "reality_phone")
        boot = await self.svc.get_bootstrap(scope="private")
        self.assertEqual(self._city(boot), "大阪")

        restarted = self._make_service()
        try:
            state_r = await restarted.get_state(scope="private")
            self.assertEqual(self._city(state_r), "大阪", "Stored owner location must hydrate after restart")
            self.assertAlmostEqual(float(state_r["user_home"]["lat"]), 34.6937, places=3)
        finally:
            restarted.close()

    async def test_default_view_prefers_freshest_user_and_keeps_primary_scope_data(self) -> None:
        now = time.time()
        self.svc.update_user_device_context(
            {**_phone_snapshot(30.2741, 120.1551, "杭州", ts=now - 600), "user_id": OTHER_UID}
        )
        self._sync_owner(ts=now)
        self.assertEqual(self._city(await self.svc.get_state(scope="private")), "大阪")

        # Legacy single-owner pushes (no user_id) own the primary scope and win outright.
        self.svc.update_user_device_context(_phone_snapshot(39.9042, 116.4074, "北京"))
        self.assertEqual(self._city(await self.svc.get_state(scope="private")), "北京")

    async def test_default_view_stays_static_with_no_stored_location_and_group_strips(self) -> None:
        state = await self.svc.get_state(scope="private")
        self.assertIsNone(state["user_live_context"])
        self.assertEqual(state["user_home"]["source"], "static")

        self._sync_owner()
        group = await self.svc.get_state(scope="group")
        self.assertIsNone(group["user_live_context"])
        self.assertIsNone(group["user_home"])

    async def test_revoked_owner_is_not_resurrected_by_default_view(self) -> None:
        self._sync_owner()
        self.svc.update_user_device_context({"available": False, "reason": "revoked", "user_id": OWNER_UID})
        self.assertIsNone(self.svc.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))
        self.assertIsNone((await self.svc.get_state(scope="private"))["user_live_context"])

    # (c) explicit different user_id never leaks
    async def test_explicit_other_user_id_never_leaks_owner_location(self) -> None:
        self._sync_owner()
        state = await self.svc.get_state(scope="private", user_id=OTHER_UID)
        self.assertIsNone(state["user_live_context"])
        self.assertIsNone(state["scene_snapshot"]["user_live_context"])
        self.assertEqual(state["user_home"]["source"], "static")
        self.assertAlmostEqual(float(state["user_home"]["lat"]), 31.2304, places=3)

        restarted = self._make_service()
        try:
            st = await restarted.get_state(scope="private", user_id=OTHER_UID)
            self.assertIsNone(st["user_live_context"])
            boot = await restarted.get_bootstrap(scope="private", user_id=OTHER_UID)
            self.assertIsNone(boot["user_live_context"])
            self.assertEqual(boot["user_home"]["source"], "static")
        finally:
            restarted.close()

    # (d) shared HTTP handlers forward user_id
    async def test_http_state_handler_forwards_user_id(self) -> None:
        self._sync_owner()
        ctx = SimpleNamespace(service=self.svc)

        async def _call(handler, query: dict) -> dict:
            res = await handler(ctx, NeutralRequest(transport="standalone", query=query))
            self.assertEqual(res.status, 200, res.body)
            return res.body["data"]

        self.assertEqual(self._city(await _call(handlers_core.state, {"user_id": OWNER_UID})), "大阪")
        self.assertEqual(self._city(await _call(handlers_core.state, {})), "大阪")
        self.assertIsNone((await _call(handlers_core.state, {"user_id": OTHER_UID}))["user_live_context"])
        scene_other = await _call(handlers_core.scene, {"user_id": OTHER_UID})
        self.assertIsNone(scene_other["scene_snapshot"]["user_live_context"])


if __name__ == "__main__":
    unittest.main()
