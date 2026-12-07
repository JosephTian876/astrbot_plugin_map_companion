"""Backend Regression Suite: 3D Atlas Jump Relay & CEP v1 Room Telemetry.
1. ``POST /api/memory/atlas-jump`` (standalone aiohttp) and Dashboard ``/memory/atlas-jump``:
   - Installed ``memory_companion`` with ``set_pending_atlas_intent`` -> stages intent & returns ``matched_count``;
   - Legacy ``memory_companion`` without ``set_pending_atlas_intent`` -> zero-error graceful degradation;
   - Uninstalled ``memory_companion`` -> returns ``installed=False`` with zero error;
   - Group scope -> privacy-isolated (``intent_staged=False, matched_count=0``).
2. ``CompanionBridge`` UI extension card subtitle eliminates ambiguous ``绘本室内`` wording.
3. ``CompanionBridge._get_cep_globe_telemetry()`` emits neutral ``sub_label``, 12-item enum
   ``space_category``, and safe ``action_route`` with strict group-scope stripping.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridges.companion_bridge import CompanionBridge  # noqa: E402
from bridges.memory_bridge import MemoryBridge  # noqa: E402
from bridges.peer_probe import PeerCapabilities  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from transport.http_core import DASHBOARD, HANDLERS, NeutralRequest, RouterContext  # noqa: E402
from transport.http_router import ROUTES  # noqa: E402

ALLOWED_CEP_SPACE_CATEGORIES = frozenset({
    "bedroom",
    "living_room",
    "kitchen",
    "study",
    "balcony",
    "bathroom",
    "music",
    "yard",
    "cafe",
    "outing",
    "commute",
    "other",
})


def _make_service(tmp_dir: Path) -> MapCompanionService:
    return MapCompanionService(
        data_dir=tmp_dir,
        plugin_root=REPO_ROOT,
        config={"offline_weather_only": True, "enable_online_routing": False},
    )


@pytest.mark.asyncio
async def test_memory_atlas_jump_endpoint_full_matrix() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        svc = _make_service(Path(td))
        try:
            mb = MemoryBridge(svc)
            svc.attach_hooks(
                memory_connected_fn=lambda: mb.is_connected,
                memory_atlas_jump_fn=mb.stage_atlas_jump,
            )
            ws = MapWebServer(svc, host="127.0.0.1", port=0, memory_bridge=mb, auth_token="test-tok")
            headers = {"X-Map-Companion-Token": "test-tok"}

            async with TestClient(TestServer(ws.app)) as client:
                # 1. Installed modern MC with set_pending_atlas_intent
                staged_calls: list[tuple[dict, float]] = []

                class ModernMcBridge:
                    _active = True

                    def set_pending_atlas_intent(self, payload: dict, ttl_seconds: float = 120.0) -> dict:
                        staged_calls.append((dict(payload), ttl_seconds))
                        return {"ok": True, "installed": True, "matched_count": 5, "intent_id": "int_1"}

                with patch.object(mb, "get_external_bridge", return_value=ModernMcBridge()):
                    resp = await client.post(
                        "/api/memory/atlas-jump",
                        json={"geo_place_id": "pl_harbor_apt", "place_name": "晨光公寓", "world_id": "w1"},
                        headers=headers,
                    )
                    assert resp.status == 200
                    body = await resp.json()
                    data = body["data"]
                    assert data["ok"] is True
                    assert data["installed"] is True
                    assert data["intent_staged"] is True
                    assert data["matched_count"] == 5
                    assert data["target_plugin"] == "astrbot_plugin_memory_companion"
                    assert data["target_page"] == "记忆面板"
                    assert data["query"]["view"] == "atlas"
                    assert data["query"]["tab"] == "vector"
                    assert data["query"]["dim"] == "3d"
                    assert data["query"]["geo_place_id"] == "pl_harbor_apt"
                    assert data["query"]["place_name"] == "晨光公寓"
                    assert len(staged_calls) == 1
                    assert staged_calls[0][1] == 120.0

                    # 1b. Group scope privacy isolation
                    grp_resp = await client.post(
                        "/api/memory/atlas-jump",
                        json={"geo_place_id": "pl_harbor_apt", "place_name": "晨光公寓", "scope": "group"},
                        headers=headers,
                    )
                    assert grp_resp.status == 200
                    grp_data = (await grp_resp.json())["data"]
                    assert grp_data["installed"] is True
                    assert grp_data["intent_staged"] is False
                    assert grp_data["matched_count"] == 0
                    assert len(staged_calls) == 1  # Not staged in group scope!

                # 2. Legacy MC without set_pending_atlas_intent -> zero-error graceful degradation
                class LegacyMcBridge:
                    _active = True

                with patch.object(mb, "get_external_bridge", return_value=LegacyMcBridge()):
                    leg_resp = await client.post(
                        "/api/memory/atlas-jump",
                        json={"geo_place_id": "pl_harbor_apt", "place_name": "晨光公寓"},
                        headers=headers,
                    )
                    assert leg_resp.status == 200
                    leg_data = (await leg_resp.json())["data"]
                    assert leg_data["installed"] is True
                    assert leg_data["intent_staged"] is False
                    assert leg_data["matched_count"] is None

                # 3. Uninstalled MC -> installed=False, zero crash
                with patch.object(mb, "get_external_bridge", return_value=None):
                    none_resp = await client.post(
                        "/api/memory/atlas-jump",
                        json={"geo_place_id": "pl_harbor_apt", "place_name": "晨光公寓"},
                        headers=headers,
                    )
                    assert none_resp.status == 200
                    none_data = (await none_resp.json())["data"]
                    assert none_data["installed"] is False
                    assert none_data["intent_staged"] is False
                    assert none_data["matched_count"] == 0

                # 4. Dashboard adapter unified route parity
                route_spec = next((r for r in ROUTES if r.handler == "memory_atlas_jump"), None)
                assert route_spec is not None and route_spec.dashboard is True
                ctx = RouterContext(ws, plugin=SimpleNamespace(service=svc, memory_bridge=mb))

                async def _load_json() -> dict:
                    return {"geo_place_id": "pl_dash", "place_name": "星港公寓"}

                with patch.object(mb, "get_external_bridge", return_value=ModernMcBridge()):
                    req = NeutralRequest(transport=DASHBOARD, method="POST", json_loader=_load_json)
                    res = await HANDLERS[route_spec.handler](ctx, req)
                    assert res.status == 200
                    assert res.body["data"]["intent_staged"] is True
                    assert res.body["data"]["matched_count"] == 5
        finally:
            svc.storage.close()


def test_companion_bridge_subtitle_and_cep_room_telemetry() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        svc = _make_service(Path(td))
        try:
            cb = CompanionBridge(svc, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)

            # 1. Verify UI extension card subtitle eliminates ambiguous "绘本室内"
            captured_cards: list[dict] = []

            class FakeHostBus:
                def register_ui_extension_card(self, card: dict) -> str:
                    captured_cards.append(dict(card))
                    return "tok_card"

            cb._register_cep_v1_hooks(PeerCapabilities(FakeHostBus()), SimpleNamespace())
            assert len(captured_cards) == 1
            assert captured_cards[0]["subtitle"] == "实时世界地图 · 室内空间 · 此刻场景"
            assert "绘本室内" not in captured_cards[0]["subtitle"]

            # 2. Verify private indoor music room telemetry
            fake_room = SimpleNamespace(room_id="music_room", name="音乐室", kind="music")
            fake_space = SimpleNamespace(space_id="sp_1", rooms=[fake_room])
            fake_snap = SimpleNamespace(
                place_name="晨光公寓",
                city="晨光海滨城",
                region="海滨湾区",
                timezone="Asia/Shanghai",
                weather={"code": "clear", "condition": "晴", "temperature_c": 18},
                local_time_label="17:49",
                solar_phase="dusk",
                activity="练琴",
                status_line="在音乐室练琴",
                status="staying",
                indoor_or_outdoor="indoor",
                has_indoor_floorplan=True,
                room_id="music_room",
                room_name="音乐室",
                place_kind="home",
                co_present=False,
                distance_arc=None,
                transit=None,
            )
            fake_place = SimpleNamespace(lat=36.0671, lng=120.3826, kind="home", name="晨光公寓", city="晨光海滨城")
            fake_world = SimpleNamespace(world_id="w_test", name="测试世界")

            with (
                patch.object(svc, "resolve_active_context", return_value=("r1", fake_world, None, fake_place)),
                patch.object(svc, "_build_snapshot_sync", return_value=fake_snap),
                patch.object(svc, "_resolve_indoor_for_place", return_value=fake_space),
            ):
                priv = cb._get_cep_globe_telemetry(scope="private")
                assert priv is not None
                assert priv["primary"]["label"] == "晨光公寓"
                assert priv["primary"]["sub_label"] == "音乐室"
                assert priv["primary"]["space_category"] == "music"
                assert priv["primary"]["space_category"] in ALLOWED_CEP_SPACE_CATEGORIES
                assert priv["primary"]["action_route"] == "view=indoor"

                # 3. Group scope strips sub_label & space_category and avoids private indoor jump
                grp = cb._get_cep_globe_telemetry(scope="group")
                assert grp is not None
                assert grp["primary"]["sub_label"] == ""
                assert grp["primary"]["space_category"] == ""
                assert grp["primary"]["action_route"] == "view=map"

            # 4. Commuting state maps strictly to space_category="commute", sub_label="", action_route="view=map"
            commute_snap = SimpleNamespace(**{**fake_snap.__dict__, "status": "commuting", "indoor_or_outdoor": "outdoor", "room_id": None, "room_name": None})
            with (
                patch.object(svc, "resolve_active_context", return_value=("r1", fake_world, None, fake_place)),
                patch.object(svc, "_build_snapshot_sync", return_value=commute_snap),
            ):
                com = cb._get_cep_globe_telemetry(scope="private")
                assert com is not None
                assert com["primary"]["sub_label"] == ""
                assert com["primary"]["space_category"] == "commute"
                assert com["primary"]["action_route"] == "view=map"
        finally:
            svc.storage.close()
