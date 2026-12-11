"""Regression tests for live mobile GPS -> map WebUI sync, role-scope visibility,
cross-city transitions, non-revoking no_recent_location, sleep SSOT vs stale calendar,
and CEP globe telemetry city/weather parity.

Synthetic ids and generic cities only.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.sleep_sync import extract_sleep_state, is_companion_sleeping  # noqa: E402
from core.world_models import PlaceNode, PresenceState, World, utc_now_iso  # noqa: E402
from transport import handlers_core  # noqa: E402

OWNER_UID = "2000000001"
OTHER_UID = "2000000002"


def _make_district_payload(
    *,
    user_id: str,
    lat: float,
    lng: float,
    province: str = "",
    city: str = "",
    district: str = "",
    precision: str = "district",
    ts: float | None = None,
) -> dict:
    now = time.time() if ts is None else ts
    addr: dict = {}
    if province:
        addr["province"] = province
    if city:
        addr["city"] = city
    if district:
        addr["district"] = district
    parts = [p for p in (province, city, district) if p]
    if parts:
        addr["area_label"] = "·".join(parts)
    loc: dict = {
        "available": True,
        "lat": lat,
        "lng": lng,
        "coord_system": "wgs84",
        "accuracy_m": 4.2,
        "address_precision": precision,
        "received_at": now,
        "captured_at": now,
        "ttl_seconds": 1800,
    }
    if addr:
        loc["place"] = {"matched": False, "amap": addr}
    return {
        "user_id": user_id,
        "available": True,
        "observed_at": now,
        "location": loc,
        "device": {"available": True, "battery_pct": 85, "charging": False},
    }


class TestMobileLocationSyncAndSleepSsot(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="map-loc-sync-")
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.base_config = {
            "enable_online_routing": False,
            "enable_art_vision_review": False,
            "default_role_id": "companion",
            "user_home_city": "上海",
            "user_home_lat": 31.2304,
            "user_home_lng": 121.4737,
            "user_home_timezone": "Asia/Shanghai",
        }

    def _make_service(self, config_override: dict | None = None) -> MapCompanionService:
        cfg = {**self.base_config, **(config_override or {})}
        return MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.data_dir,
            config=cfg,
            offline_weather_only=True,
        )

    async def test_migrated_legacy_world_role_id_sees_role_agnostic_phone_gps(self) -> None:
        """Migrated world (role_id != default_role_id) polling /api/state?role_id=<world_role>
        must keep displaying live phone GPS instead of snapping back to static user_home."""
        # Seed a legacy DB containing ONLY one world owned by "legacy_role"
        seed_svc = self._make_service({"default_role_id": "legacy_role"})
        legacy_world = seed_svc.storage.list_worlds()[0]
        self.assertEqual(legacy_world.role_id, "legacy_role")
        seed_svc.close()

        # Upgrade to v1.0.0 default_role_id="companion"
        svc = self._make_service({"default_role_id": "companion"})
        self.addCleanup(svc.close)

        # Phone push from CEP device.context_updated carries user_id and NO role_id
        bridge = CompanionBridge(svc)
        bridge._on_cep_device_context_updated(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=35.0116,
                lng=135.7681,
                province="京都府",
                city="京都市",
                district="中京区",
                precision="district",
            )
        )
        svc.flush_pending_device_io()

        # Primary bootstrap AND subsequent frontend poll with role_id="legacy_role" MUST BOTH return live GPS!
        boot = await svc.get_bootstrap(scope="private")
        self.assertEqual(boot["presence"]["role_id"], "legacy_role")
        self.assertEqual(boot["user_home"]["source"], "reality_phone")
        self.assertEqual(boot["user_home"]["city"], "京都")
        self.assertEqual(boot["user_home"]["display_label"], "京都府·京都市·中京区")

        polled = await svc.get_state(
            role_id="legacy_role",
            world_id=legacy_world.world_id,
            scope="private",
        )
        self.assertEqual(polled["user_home"]["source"], "reality_phone")
        self.assertEqual(polled["user_home"]["city"], "京都")
        self.assertTrue(polled["user_live_context"]["location"]["available"])
        self.assertEqual(polled["user_live_context"]["location"]["address_precision"], "district")
        self.assertEqual(polled["scene_snapshot"]["distance_arc"]["source"], "reality_phone")

        # Group scope unconditionally strips all live phone location
        grp = await svc.get_state(role_id="legacy_role", world_id=legacy_world.world_id, scope="group")
        self.assertIsNone(grp["user_live_context"])
        self.assertIsNone(grp["user_home"])

    async def test_secondary_role_inherits_role_agnostic_phone_gps_without_cross_user_leak(self) -> None:
        """In multi-role setups, a secondary role without its own override reads the user's
        role-agnostic phone GPS, while different explicit user_ids remain strictly isolated."""
        svc = self._make_service()
        self.addCleanup(svc.close)
        # Create a secondary role world
        rid_b, world_b, _, _ = svc.resolve_active_context(role_id="role_beta")
        self.assertEqual(rid_b, "role_beta")

        svc.update_user_device_context(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=34.6937,
                lng=135.5023,
                province="大阪府",
                city="大阪市",
                district="北区",
            )
        )

        # Default view & explicit owner_uid on role_beta BOTH see Osaka live GPS
        st_default_b = await svc.get_state(role_id="role_beta", world_id=world_b.world_id, scope="private")
        self.assertEqual(st_default_b["user_home"]["source"], "reality_phone")
        self.assertEqual(st_default_b["user_home"]["city"], "大阪")

        st_owner_b = await svc.get_state(
            role_id="role_beta", world_id=world_b.world_id, scope="private", user_id=OWNER_UID
        )
        self.assertEqual(st_owner_b["user_home"]["source"], "reality_phone")
        self.assertEqual(st_owner_b["user_home"]["city"], "大阪")

        # Explicit OTHER_UID MUST NEVER see OWNER_UID's location!
        st_other_b = await svc.get_state(
            role_id="role_beta", world_id=world_b.world_id, scope="private", user_id=OTHER_UID
        )
        self.assertIsNone(st_other_b["user_live_context"])
        self.assertEqual(st_other_b["user_home"]["source"], "static")

        # Explicit per-role revocation on role_beta still suppresses GPS for role_beta only
        svc.update_user_device_context({"available": False, "reason": "revoked"}, role_id="role_beta")
        st_revoked_b = await svc.get_state(role_id="role_beta", world_id=world_b.world_id, scope="private")
        self.assertIsNone(st_revoked_b["user_live_context"])

    async def test_travel_across_three_cities_and_pre_enrichment_anti_home_pollution(self) -> None:
        """Traveling A -> B (un-enriched) -> B (enriched) -> C updates cleanly without stamping home city."""
        svc = self._make_service()
        self.addCleanup(svc.close)
        ctx_stub = SimpleNamespace(service=svc, tunnel_manager=None, companion_bridge=None)

        # City A: Nanjing (32.0603, 118.7969)
        svc.update_user_device_context(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=32.0603,
                lng=118.7969,
                province="江苏省",
                city="南京市",
                district="玄武区",
            )
        )
        _, sig_a = handlers_core._state_revision_signature(
            ctx_stub, role_id=None, world_id=None, scope="private", user_id=None, eff_port=18768
        )
        st_a = await svc.get_state(scope="private")
        self.assertEqual(st_a["user_home"]["city"], "南京")

        # City B: Hangzhou (30.2741, 120.1551) BEFORE reverse-geocoding finishes (empty address)
        # Distance from static home (Shanghai ~165 km) & from Nanjing (~240 km) -> MUST NOT stamp "上海" or "南京"!
        svc.update_user_device_context(
            _make_district_payload(user_id=OWNER_UID, lat=30.2741, lng=120.1551)
        )
        _, sig_b_raw = handlers_core._state_revision_signature(
            ctx_stub, role_id=None, world_id=None, scope="private", user_id=None, eff_port=18768
        )
        self.assertNotEqual(sig_a, sig_b_raw, "ETag signature must invalidate on live location update")
        st_b_raw = await svc.get_state(scope="private")
        self.assertEqual(st_b_raw["user_home"]["source"], "reality_phone")
        self.assertNotEqual(st_b_raw["user_home"]["city"], "上海")
        self.assertNotEqual(st_b_raw["user_home"]["city"], "南京")

        # City B enrichment arrives -> updates cleanly to Hangzhou
        svc.update_user_device_context(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=30.2741,
                lng=120.1551,
                province="浙江省",
                city="杭州市",
                district="西湖区",
            )
        )
        st_b = await svc.get_state(scope="private")
        self.assertEqual(st_b["user_home"]["city"], "杭州")
        self.assertEqual(st_b["user_home"]["display_label"], "浙江省·杭州市·西湖区")

        # City C: Suzhou -> switches seamlessly
        svc.update_user_device_context(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=31.2989,
                lng=120.5853,
                province="江苏省",
                city="苏州市",
                district="姑苏区",
            )
        )
        st_c = await svc.get_state(scope="private")
        self.assertEqual(st_c["user_home"]["city"], "苏州")

    async def test_no_recent_location_preserves_stale_recent_while_revoke_scrubs_sqlite(self) -> None:
        """Incidental device_status/activity carrying location.reason='no_recent_location' must keep
        persisted last-known location in stale_recent; explicit revoke must scrub SQLite immediately."""
        svc = self._make_service()
        svc.update_user_device_context(
            _make_district_payload(
                user_id=OWNER_UID,
                lat=30.2741,
                lng=120.1551,
                province="浙江省",
                city="杭州市",
                district="西湖区",
            )
        )
        svc.close()

        restarted = self._make_service()
        self.addCleanup(restarted.close)
        # Incidental mobile_device_status arrives before phone sends fresh GPS after restart
        restarted.update_user_device_context(
            {
                "user_id": OWNER_UID,
                "available": True,
                "location": {"available": False, "reason": "no_recent_location"},
                "device": {"available": True, "battery_pct": 88, "charging": False},
            }
        )
        st = await restarted.get_state(scope="private")
        self.assertIsNotNone(st["user_live_context"])
        self.assertEqual(st["user_live_context"]["location"]["city"], "杭州")
        self.assertEqual(st["user_live_context"]["location"]["freshness"], "stale_recent")
        self.assertIsNotNone(restarted.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))

        # Explicit revocation MUST scrub SQLite immediately
        restarted.update_user_device_context(
            {
                "user_id": OWNER_UID,
                "available": True,
                "location": {"available": False, "reason": "revoked"},
                "device": {"available": True, "battery_pct": 88, "charging": False},
            }
        )
        self.assertIsNone(restarted.storage.get_setting(f"last_known_user_location_v1:{OWNER_UID}:"))
        st_after_owner = await restarted.get_state(scope="private", user_id=OWNER_UID)
        self.assertEqual(st_after_owner["user_home"]["source"], "static")
        self.assertEqual(st_after_owner["user_home"]["freshness"], "revoked")
        st_after_default = await restarted.get_state(scope="private")
        self.assertIsNone(st_after_default["user_live_context"])
        self.assertEqual(st_after_default["user_home"]["source"], "static")

    async def test_biological_awake_overrides_stale_planned_sleep_calendar_item(self) -> None:
        """When body_clock / role_state explicitly says awake, a stale/shifted planned sleep calendar
        block must NOT force status='sleeping' or keep presence stuck at '安静睡眠中'."""
        now_utc = datetime(2026, 12, 11, 2, 25, 0, tzinfo=timezone.utc)
        snap = {
            "connected": True,
            "effective_timezone": "Asia/Shanghai",
            "timezone_mode": "follow_user",
            "body_clock": {
                "state": "awake",
                "is_sleeping": False,
                "started_at": "2026-12-10T16:29:00+00:00",
                "planned_wake_at": "2026-12-11T00:30:00+00:00",
                "ended_at": "2026-12-11T00:30:01+00:00",
            },
            "role_state": {
                "location": "晨光公寓",
                "room_category": "kitchen",
                "busy": "刚醒来准备吃早饭",
                "presence": "准备吃早饭",
                "sleep_level": "awake",
            },
            "active_calendar_item": {
                "id": "cal_shifted_sleep",
                "title": "夜间睡眠",
                "activity_kind": "sleep",
                "start_at": "2026-12-10T23:20:00+00:00",
                "end_at": "2026-12-11T03:30:00+00:00",
                "status": "active",
            },
            "today_calendar_items": [
                {
                    "id": "cal_shifted_sleep",
                    "title": "夜间睡眠",
                    "activity_kind": "sleep",
                    "start_at": "2026-12-10T23:20:00+00:00",
                    "end_at": "2026-12-11T03:30:00+00:00",
                    "status": "active",
                }
            ],
        }
        sleep_state = extract_sleep_state(snap, now_ts=now_utc.timestamp())
        self.assertFalse(sleep_state["is_sleeping"])
        self.assertFalse(is_companion_sleeping(snap, now_ts=now_utc.timestamp()))

        # Even if presence was previously stuck on "安静睡眠中", reconcile releases it cleanly
        svc = self._make_service()
        self.addCleanup(svc.close)
        rid, world, pres, place = svc.resolve_active_context()
        stuck_pres = PresenceState(
            role_id=pres.role_id,
            world_id=world.world_id,
            current_place_id=place.place_id,
            room_id="bedroom",
            state="staying",
            presence_mode="observing",
            co_present=False,
            mood="calm",
            mood_label="平静",
            activity="安静睡眠中",
            status_line="正在公寓 · 卧室安静睡眠中（预计 11:30 醒来）。",
            current_lat=place.lat,
            current_lng=place.lng,
            updated_at=utc_now_iso(),
        )
        svc.storage.upsert_presence(stuck_pres)
        svc.reconcile_authoritative_host_presence(role_id=rid, snapshot=snap, now_utc=now_utc)
        fixed_pres = svc.storage.get_presence(rid)
        self.assertIsNotNone(fixed_pres)
        self.assertNotEqual(fixed_pres.activity, "安静睡眠中")
        self.assertNotIn("11:30", fixed_pres.status_line)

    async def test_globe_telemetry_emits_city_and_reuses_cached_host_weather(self) -> None:
        """CEP globe telemetry includes primary.city and reuses fresh host weather with skip_host_reentry=True."""
        svc = self._make_service()
        self.addCleanup(svc.close)
        rid, world, pres, place = svc.resolve_active_context()
        now_utc = datetime.now(timezone.utc)
        host_snap = {
            "connected": True,
            "effective_timezone": "Asia/Shanghai",
            "weather": {
                "provider": "qweather",
                "condition": "阵雨",
                "temperature_c": 6.0,
                "humidity_pct": 95.0,
                "wind_kph": 22.0,
                "observed_at": now_utc.isoformat(),
                "location_name": place.city or world.default_city.get("name", ""),
                "weather_code": 80,
                "code": "rain_light",
            },
        }
        # Prime fresh host weather via normal snapshot build
        snap1 = svc._build_snapshot_sync(
            world=world, presence=pres, place=place, companion_snapshot=host_snap, now_utc=now_utc
        )
        self.assertEqual(snap1.weather["temperature_c"], 6.0)
        self.assertEqual(snap1.weather["source"], "host:qweather")

        # Now build CEP globe telemetry with skip_host_reentry=True (0 host SQLite re-entry)
        bridge = CompanionBridge(svc)
        proj = bridge._build_cep_globe_telemetry_projection(
            scope_kind="private", role_id=rid, skip_host_reentry=True
        )
        primary = proj["primary"]
        self.assertEqual(primary["city"], place.city)
        self.assertEqual(primary["temperature_c"], 6.0)
        self.assertEqual(primary["weather_source"], "host:qweather")
        self.assertIn("6°C", primary["weather"])


if __name__ == "__main__":
    unittest.main()
