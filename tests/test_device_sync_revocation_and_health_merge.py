"""Regression tests for Item 1 device-sync fixes in astrbot_plugin_map_companion.

Covers:
1. Exact 60ms sequence: GPS upload -> bare `kind="health_snapshot"` (missing `available`
   and `location`) MUST NOT revoke location, delete `last_known_user_location_v1`, or
   poison `location_reset_v1` / static home fallback.
2. Direct `update_user_device_context()` with empty `reason=""` or partial/non-revocation
   payloads MUST require explicit `revoked=True` or `reason in _LOCATION_REVOKED_REASONS`.
3. Same-grant fresh-location recovery: even when `location_reset_v1` has `revoked=True`
   for the active verified CEP grant, a fresh location (`sampled > location_reset_at`)
   under the SAME verified grant clears `last_location_revoked` and persists `revoked=False`,
   while stale replays (`sampled <= location_reset_at`), `cleanup_pending`, and unverified
   uploads remain strictly blocked.
4. Nested `_mobile_telemetry_snapshot()` schema (`measurements: [{type, value, unit}]` +
   nested `activity: {state, label, duration_minutes}`) drives `health` projection, HUD
   badges, AND `sync_health_steps()` fog progression.
5. `activity.now_playing` (`{title, artist, album, app, is_playing}`) is preserved alongside
   `music` while raw `app_id` remains stripped.
6. Partial-domain updates (location-only, health-only, activity-only, device-only) merge
   into existing fresh `_live_user_context` instead of blanking omitted domains.

Synthetic IDs and generic cities only.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402

OWNER_UID = "3000000001"


def _gps_payload(
    *,
    user_id: str = OWNER_UID,
    lat: float = 31.2304,
    lng: float = 121.4737,
    city: str = "上海市",
    district: str = "黄浦区",
    ts: float | None = None,
) -> dict:
    now = time.time() if ts is None else ts
    return {
        "user_id": user_id,
        "available": True,
        "observed_at": now,
        "location": {
            "available": True,
            "lat": lat,
            "lng": lng,
            "coord_system": "wgs84",
            "accuracy_m": 15.0,
            "address_precision": "district",
            "captured_at": now,
            "received_at": now,
            "ttl_seconds": 1800,
            "place": {
                "matched": False,
                "amap": {
                    "province": "上海市",
                    "city": city,
                    "district": district,
                    "area_label": f"{city}·{district}",
                },
            },
        },
        "device": {"available": True, "battery_percent": 78, "charging": True, "timezone": "Asia/Shanghai"},
    }


class TestDeviceSyncRevocationAndHealthMerge(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="map-sync-item1-")
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.config = {
            "enable_online_routing": False,
            "enable_art_vision_review": False,
            "default_role_id": "companion",
            "user_home_city": "苏州",
            "user_home_lat": 31.2989,
            "user_home_lng": 120.5853,
            "user_home_timezone": "Asia/Shanghai",
        }

    def _make_service(self) -> MapCompanionService:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config=dict(self.config),
            offline_weather_only=True,
        )
        return svc

    async def test_60ms_bare_health_snapshot_never_revokes_gps_or_static_home(self) -> None:
        """GPS upload followed immediately by bare kind='health_snapshot' MUST NOT revoke GPS."""
        svc = self._make_service()
        self.addCleanup(svc.close)
        bridge = CompanionBridge(svc)

        # 1. Static home before any GPS: bare health_snapshot must NOT mark static home as revoked
        bare_health = {
            "kind": "health_snapshot",
            "user_id": OWNER_UID,
            "source": "health_connect",
            "days_written": 1,
            "captured_at": time.time(),
        }
        res_empty = bridge._on_cep_device_context_updated(bare_health)
        self.assertTrue(res_empty.get("ignored"))
        st_static = await svc.get_state(scope="private", user_id=OWNER_UID)
        self.assertEqual(st_static["user_home"]["source"], "static")
        self.assertEqual(st_static["user_home"]["freshness"], "static")
        self.assertNotEqual(st_static["user_home"]["freshness"], "revoked")

        # 2. Fresh GPS upload via CEP
        t0 = time.time()
        ack_gps = bridge._on_cep_device_context_updated(_gps_payload(ts=t0))
        self.assertTrue(ack_gps["accepted"])
        self.assertTrue(ack_gps["location_available"])
        svc.flush_pending_device_io()
        self.assertIsNotNone(svc.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))

        # 3. 60ms later: bare health_snapshot (both via CEP adapter AND directly into update_user_device_context)
        res_cep = bridge._on_cep_device_context_updated({**bare_health, "captured_at": t0 + 0.06})
        self.assertTrue(res_cep.get("ignored"))
        res_direct = svc.update_user_device_context({**bare_health, "captured_at": t0 + 0.07})
        self.assertTrue(res_direct["accepted"])
        self.assertTrue(res_direct["location_available"])
        self.assertEqual(res_direct["freshness"], "fresh")

        # 4. Also verify explicit available=False with empty reason="" NEVER revokes!
        res_no_reason = svc.update_user_device_context({"user_id": OWNER_UID, "available": False, "reason": ""})
        self.assertTrue(res_no_reason["location_available"])
        self.assertNotEqual(res_no_reason["freshness"], "revoked")

        # 5. Also verify partial update with location={"available": False} (no reason) NEVER revokes!
        res_loc_blank = svc.update_user_device_context({
            "user_id": OWNER_UID,
            "available": True,
            "location": {"available": False},
            "health": {"available": True, "steps": 39},
        })
        self.assertTrue(res_loc_blank["location_available"])

        # Verify GPS remained LIVE, persisted in SQLite, with NO revoked barrier
        st = await svc.get_state(scope="private", user_id=OWNER_UID)
        self.assertEqual(st["user_home"]["source"], "reality_phone")
        self.assertEqual(st["user_home"]["freshness"], "fresh")
        self.assertEqual(st["user_live_context"]["location"]["city"], "上海")
        self.assertFalse(st["user_live_context"]["location"]["stale"])
        self.assertIsNotNone(svc.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))
        self.assertIsNone(svc.storage.get_setting(f"location_reset_v1:last_known_user_location_v1:{OWNER_UID}:"))

        # 6. Explicit revocation (reason="revoked" OR revoked=True) MUST STILL wipe immediately!
        rev = svc.update_user_device_context({"user_id": OWNER_UID, "available": False, "revoked": True})
        self.assertEqual(rev["freshness"], "revoked")
        self.assertIsNone(svc.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))
        st_rev = await svc.get_state(scope="private", user_id=OWNER_UID)
        self.assertIsNone(st_rev["user_live_context"])
        self.assertEqual(st_rev["user_home"]["freshness"], "revoked")

    async def test_same_grant_fresh_upload_recovers_from_persisted_revocation_barrier(self) -> None:
        """A fresh upload (sampled > location_reset_at) under the SAME verified CEP grant
        clears a previously persisted `revoked: True` barrier and survives restart."""
        svc = self._make_service()
        rid, _, _, _ = svc.resolve_active_context()
        target = {
            "user_id": OWNER_UID,
            "bot_id": "bot-sync",
            "platform": "local",
            "session_id": f"local:FriendMessage:{OWNER_UID}",
            "persona_id": "persona-sync",
            "map_role_id": rid,
            "authorization_version": "grant-v1",
            "account_id": "acct-1",
            "window_id": "win-1",
            "capabilities": ["device_context.read"],
        }
        svc.attach_hooks(memory_target_fn=lambda **_: target)
        grant = svc.client_scope(rid)
        self.assertTrue(grant)

        # Simulate poisoned / previously revoked barrier persisted in SQLite under the active grant
        revoke_ts = time.time() - 30.0
        barrier_key = f"location_reset_v1:last_known_user_location_v1:{OWNER_UID}:"
        svc.storage.save_setting(barrier_key, {"at": revoke_ts, "revoked": True, "grant": grant})
        svc.close()

        restarted = self._make_service()
        self.addCleanup(restarted.close)
        restarted.attach_hooks(memory_target_fn=lambda **_: target)

        # 1. Pre-revocation stale replay MUST be rejected
        stale_res = restarted.update_user_device_context(
            _gps_payload(city="南京市", district="玄武区", ts=revoke_ts - 10.0),
            user_id=OWNER_UID,
            role_id=rid,
            verified_grant=grant,
        )
        self.assertFalse(stale_res["accepted"])
        self.assertEqual(stale_res["reason"], "stale_location")

        # 2. Unverified upload MUST be rejected
        unverified_res = restarted.update_user_device_context(
            _gps_payload(city="南京市", district="玄武区", ts=time.time()),
            user_id=OWNER_UID,
            role_id=rid,
            verified_grant="",
        )
        self.assertFalse(unverified_res["accepted"])
        self.assertEqual(unverified_res["reason"], "location_revoked")

        # 3. Fresh upload under the SAME verified grant MUST recover & persist revoked=False!
        fresh_ts = time.time()
        ok_res = restarted.update_user_device_context(
            _gps_payload(lat=30.2741, lng=120.1551, city="杭州市", district="西湖区", ts=fresh_ts),
            user_id=OWNER_UID,
            role_id=rid,
            verified_grant=grant,
        )
        self.assertTrue(ok_res["accepted"])
        self.assertTrue(ok_res["location_available"])
        barrier_after = restarted.storage.get_setting(barrier_key)
        self.assertIsInstance(barrier_after, dict)
        self.assertFalse(barrier_after["revoked"])
        self.assertEqual(barrier_after["grant"], grant)

        st = await restarted.get_state(scope="private", user_id=OWNER_UID, role_id=rid)
        self.assertEqual(st["user_home"]["source"], "reality_phone")
        self.assertEqual(st["user_live_context"]["location"]["city"], "杭州")

        # 4. Recovered location persists cleanly across another restart
        restarted.close()
        third = self._make_service()
        self.addCleanup(third.close)
        third.attach_hooks(memory_target_fn=lambda **_: target)
        st_third = await third.get_state(scope="private", user_id=OWNER_UID, role_id=rid)
        self.assertIsNotNone(st_third["user_live_context"])
        self.assertEqual(st_third["user_live_context"]["location"]["city"], "杭州")

    async def test_nested_telemetry_measurements_drive_health_and_step_fog_sync(self) -> None:
        """Nested _mobile_telemetry_snapshot() measurements[] + activity{} populate health,
        HUD badges, AND sync_health_steps() fog progression."""
        svc = self._make_service()
        self.addCleanup(svc.close)

        res = svc.update_user_device_context(
            {
                "user_id": OWNER_UID,
                "available": True,
                "observed_at": time.time(),
                "health": {
                    "available": True,
                    "source": "external_telemetry",
                    "date": "2026-12-25",
                    "measurements": [
                        {"type": "steps", "value": 3650.0, "unit": "steps"},
                        {"type": "heart_rate", "value": 74.0, "unit": "bpm"},
                        {"type": "sleep_duration", "value": 450, "unit": "min"},
                        {"type": "active_calories", "value": 245.5, "unit": "kcal"},
                    ],
                    "activity": {
                        "type": "walking",
                        "state": "walking",
                        "label": "晚间散步",
                        "duration_minutes": 28.0,
                    },
                    "summary": "步数 3650 steps；心率 74 bpm",
                },
            }
        )
        self.assertTrue(res["accepted"])
        st = await svc.get_state(scope="private", user_id=OWNER_UID)
        health = st["user_live_context"]["health"]
        self.assertTrue(health["available"])
        self.assertEqual(health["steps"], 3650)
        self.assertEqual(health["heart_rate"], 74)
        self.assertEqual(health["sleep_duration"], 450)
        self.assertEqual(health["sleep_unit"], "min")
        self.assertEqual(health["active_calories"], 245.5)
        self.assertEqual(health["activity_state"], "walking")
        self.assertEqual(health["activity_label"], "晚间散步")
        self.assertEqual(health["activity_duration_minutes"], 28.0)

        badge_kinds = {b["kind"] for b in st["user_live_context"]["hud_badges"]}
        self.assertIn("steps", badge_kinds)
        self.assertIn("heart_rate", badge_kinds)
        self.assertIn("motion", badge_kinds)

        # Verify sync_health_steps() fog ledger received the 3650 steps!
        fog = svc.get_step_fog_progress(scope="private")
        self.assertGreaterEqual(fog["today_steps"], 3650)
        self.assertGreaterEqual(fog["cumulative_steps"], 3650)

    async def test_now_playing_preserved_and_partial_domain_updates_merge_cleanly(self) -> None:
        """activity.now_playing is preserved without leaking app_id, and sequential partial
        events (location -> activity -> health -> location) merge instead of blanking domains."""
        svc = self._make_service()
        self.addCleanup(svc.close)
        bridge = CompanionBridge(svc)
        t0 = time.time()

        # 1. Location + Device push
        bridge._on_cep_device_context_updated(_gps_payload(ts=t0))
        # 2. Activity-only push with now_playing (omits location, health, device)
        bridge._on_cep_device_context_updated(
            {
                "user_id": OWNER_UID,
                "observed_at": t0 + 5.0,
                "activity": {
                    "available": True,
                    "category": "music",
                    "app_label": "网易云音乐",
                    "app_id": "com.netease.cloudmusic",
                    "display_title": "网易云音乐",
                    "music": {"playing": True, "source": "网易云音乐"},
                    "now_playing": {
                        "title": "夜曲",
                        "artist": "周杰伦",
                        "album": "十一月的萧邦",
                        "app": "网易云音乐",
                        "is_playing": True,
                    },
                },
            }
        )
        # 3. Health-only push (omits location, activity, device)
        bridge._on_cep_device_context_updated(
            {
                "user_id": OWNER_UID,
                "observed_at": t0 + 10.0,
                "health": {
                    "available": True,
                    "steps": 1280,
                    "resting_hr": 61,
                    "sleep_asleep_min": 430,
                },
            }
        )
        # 4. Subsequent location-only push (omits activity, health, device)
        bridge._on_cep_device_context_updated(
            {
                "user_id": OWNER_UID,
                "observed_at": t0 + 20.0,
                "location": {
                    "available": True,
                    "lat": 31.2310,
                    "lng": 121.4742,
                    "coord_system": "wgs84",
                    "accuracy_m": 12.0,
                    "captured_at": t0 + 20.0,
                    "received_at": t0 + 20.0,
                    "city": "上海市",
                },
            }
        )
        svc.flush_pending_device_io()

        st = await svc.get_state(scope="private", user_id=OWNER_UID)
        live = st["user_live_context"]
        self.assertIsNotNone(live)
        # Location updated and still fresh
        self.assertTrue(live["location"]["available"])
        self.assertFalse(live["location"]["stale"])
        self.assertAlmostEqual(live["location"]["lat"], 31.2310, places=4)
        # Activity + now_playing preserved across health & location updates (and app_id stripped!)
        self.assertTrue(live["activity"]["available"])
        self.assertEqual(live["activity"]["music"], {"playing": True, "source": "网易云音乐"})
        self.assertEqual(
            live["activity"]["now_playing"],
            {
                "title": "夜曲",
                "artist": "周杰伦",
                "album": "十一月的萧邦",
                "app": "网易云音乐",
                "is_playing": True,
            },
        )
        self.assertNotIn("com.netease.cloudmusic", json.dumps(live, ensure_ascii=False))
        # Health preserved across subsequent location-only update
        self.assertTrue(live["health"]["available"])
        self.assertEqual(live["health"]["steps"], 1280)
        self.assertEqual(live["health"]["heart_rate"], 61)
        self.assertEqual(live["health"]["sleep_duration"], 430)
        self.assertEqual(live["health"]["sleep_unit"], "min")
        # Device status preserved across activity/health/location-only updates
        self.assertTrue(live["device"]["available"])
        self.assertEqual(live["device"]["battery_pct"], 78)
        self.assertTrue(live["device"]["charging"])
        self.assertEqual(live["device"]["timezone"], "Asia/Shanghai")


if __name__ == "__main__":
    unittest.main()
