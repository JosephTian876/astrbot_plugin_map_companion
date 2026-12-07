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
