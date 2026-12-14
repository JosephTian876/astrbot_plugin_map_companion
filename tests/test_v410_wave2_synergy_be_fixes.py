"""Wave 2C backend synergy regression suite covering S1 (Map x PC CEP v1), S2 (Map x MC), and S4 (Gateway/Device/Moments)."""

from __future__ import annotations

import asyncio
import base64
import gc
import inspect
import sys
import tempfile
import threading
import time
import types
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import (  # noqa: E402
    CEP_ACTIVITY_SCHEMA,
    CompanionBridge,
    estimate_compact_tokens,
    normalize_spatial_interaction,
)
from bridges.gateway_mount import MAP_PROXY_COOKIE_NAME, MapGatewayMount  # noqa: E402
from memory_fixture import private_target  # noqa: E402
from bridges.memory_bridge import MemoryBridge  # noqa: E402
from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from bridges.scene_whisper import MapSceneWhisperRouter  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.world_models import PlaceMemory  # noqa: E402


# Minimal valid 1x1 PNG (67 bytes)
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
_TINY_PNG_B64 = base64.b64encode(_TINY_PNG).decode("ascii")


def _make_service(tmp_path: Path, *, config: dict[str, Any] | None = None) -> MapCompanionService:
    cfg = {
        "enabled": True,
        "default_role_id": "companion",
        "default_preset": "modern_apartment",
        "enable_companion_bridge": True,
        **(config or {}),
    }
    return MapCompanionService(
        data_dir=tmp_path,
        plugin_root=ROOT,
        offline_weather_only=True,
        config=cfg,
    )


# ---------------------------------------------------------------------------
# 1. S1 P0-1: CEP context.provide / visual_brief / <=120 tokens / group 0-leak
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s1_p0_1_cep_context_and_visual_brief_token_budget_and_group_zero_leak(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # Populate owner-private GPS, co_present, and past visit hint
        svc.update_user_device_context(
            {
                "available": True,
                "user_id": "u_owner",
                "location": {
                    "lat": 31.2304,
                    "lng": 121.4737,
                    "city": "上海",
                    "address": "南京西路123号",
                    "available": True,
                },
            }
        )
        await svc.presence_action({"role_id": "companion", "action": "join"})
        _, world, _, place = svc.resolve_active_context("companion")
        svc._past_visit_hints = {
            (svc.private_owner("companion"), "companion", world.world_id, place.place_id):
                ("上次一起喝了桂花拿铁", time.monotonic())
        }

        cbridge = CompanionBridge(svc)

        # Private CEP context: compact <= 120 tokens, summary + prompt_context present
        priv_ctx = cbridge._get_cep_context({"role_id": "companion"}, scope="private")
        assert isinstance(priv_ctx.get("summary"), str) and priv_ctx["summary"].strip()
        assert isinstance(priv_ctx.get("prompt_context"), dict)
        assert estimate_compact_tokens(priv_ctx) <= 120

        # Group CEP context via kwarg, flat dict, V2 context object, and context_key
        fake_v2_ctx = SimpleNamespace(
            scope=SimpleNamespace(kind=SimpleNamespace(value="group")),
            role_binding=SimpleNamespace(role=SimpleNamespace(subject_id="companion")),
        )
        forbidden = {
            "distance_to_user_km",
            "user_city",
            "co_present",
            "timezone_diff_hours",
            "tz_diff_h",
            "user_weather",
            "past_visit",
            "user_home",
            "user_live_context",
            "user_location",
            "user_live_location",
        }
        for call_res in (
            cbridge._get_cep_context({"role_id": "companion"}, scope="group"),
            cbridge._get_cep_context({"role_id": "companion", "scope": "group"}),
            cbridge._get_cep_context({"context": fake_v2_ctx}),
            cbridge._get_cep_context({"context_key": "group:998877"}),
            cbridge.get_live_location({"context": fake_v2_ctx}),
        ):
            assert estimate_compact_tokens(call_res) <= 120 or "schema" in call_res
            prompt_ctx = call_res.get("prompt_context") if isinstance(call_res.get("prompt_context"), dict) else call_res
            for bad_k in forbidden:
                assert bad_k not in prompt_ctx, f"group scope leaked forbidden key {bad_k!r}"
                assert bad_k not in call_res, f"group scope leaked forbidden top key {bad_k!r}"
            assert "上海" not in str(call_res)
            assert "南京西路" not in str(call_res)
            assert "桂花拿铁" not in str(call_res)

        # Visual brief non-empty <= 80 chars
        vb = cbridge._get_cep_visual_brief({"role_id": "companion"}, scope="group")
        assert isinstance(vb.get("summary"), str) and 1 <= len(vb["summary"]) <= 80
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 2. S1 P0-2 / S4 F-01 / P1-2 / P2-3: Gateway mount auth, cookie, 302, revoke
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s1_p0_2_gateway_mount_cookie_mint_redirect_samesite_and_session_revocation() -> None:
    received_paths: list[str] = []

    async def _upstream_handler(request: web.Request) -> web.Response:
        received_paths.append(request.path_qs)
        return web.json_response({"ok": True, "path_qs": request.path_qs})

    upstream_app = web.Application()
    upstream_app.router.add_route("*", "/{tail:.*}", _upstream_handler)
    upstream_server = TestServer(upstream_app)
    await upstream_server.start_server()

    try:
        upstream_url = f"http://{upstream_server.host}:{upstream_server.port}"
        mint_calls: list[dict[str, Any]] = []
        active_sessions: set[str] = {"sess_1"}
        revoked_cookies: set[str] = set()

        def _verify_token(tok: str) -> dict[str, Any] | None:
            if tok == "tok_secret_xyz":
                return {"user_id": "u_alice", "session_id": "sess_1"}
            return None

        def _mint_cookie(*, user_id: str, ttl_seconds: int = 3600) -> tuple[str, int]:
            mint_calls.append({"user_id": user_id, "ttl_seconds": ttl_seconds})
            return (f"pc_ck_{user_id}_1", ttl_seconds)

        def _verify_cookie(cookie_val: str) -> dict[str, Any]:
            if cookie_val in revoked_cookies:
                return {"valid": False, "revoked": True}
            if cookie_val == "pc_ck_u_alice_1":
                return {"valid": "sess_1" in active_sessions, "user_id": "u_alice", "session_id": "sess_1"}
            return {"valid": False}

        def _is_session_active(session_id: str) -> bool:
            return session_id in active_sessions

        auth_ctx: dict[str, Any] = {
            "verify_token": _verify_token,
            "mint_cookie": _mint_cookie,
            "verify_cookie": _verify_cookie,
            "is_session_active": _is_session_active,
        }
        mount = MapGatewayMount(
            web_server_fn=lambda: SimpleNamespace(bound_port=upstream_server.port, base_url=upstream_url),
            prefix="/map",
        )
        gw_app = web.Application()

        async def _gw_bare(req: web.Request) -> web.StreamResponse:
            return await mount.handle_http(req, "/", auth_ctx)

        async def _gw_sub(req: web.Request) -> web.StreamResponse:
            return await mount.handle_http(req, "/" + req.match_info.get("tail", ""), auth_ctx)

        gw_app.router.add_route("*", "/map", _gw_bare)
        gw_app.router.add_route("*", "/map/{tail:.*}", _gw_sub)

        async with TestClient(TestServer(gw_app)) as client:
            # (a) Bare /map?token=...&tab=album -> 302 to /map/?tab=album (token stripped!) + SameSite=Lax cookie
            r_bare = await client.get("/map?token=tok_secret_xyz&tab=album", allow_redirects=False)
            assert r_bare.status == 302
            assert r_bare.headers["Location"] == "/map/?tab=album"
            assert "tok_secret_xyz" not in r_bare.headers["Location"]
            sc_hdr = r_bare.headers.get("Set-Cookie", "")
            assert f"{MAP_PROXY_COOKIE_NAME}=pc_ck_u_alice_1" in sc_hdr
            assert "SameSite=Lax" in sc_hdr
            # Must pass real user_id, NEVER raw token!
            assert mint_calls and mint_calls[-1]["user_id"] == "u_alice"

            # (b) Proxied request via ?token=... strips token before upstream
            r_tok = await client.get("/map/api/state?token=tok_secret_xyz&scope=private")
            assert r_tok.status == 200
            body = await r_tok.json()
            assert "token=" not in body["path_qs"]
            assert "scope=private" in body["path_qs"]

            # (c) Subsequent request with valid cookie does NOT mint duplicate Set-Cookie
            mint_count_before = len(mint_calls)
            r_ck = await client.get("/map/api/state", headers={"Cookie": f"{MAP_PROXY_COOKIE_NAME}=pc_ck_u_alice_1"})
            assert r_ck.status == 200
            assert "Set-Cookie" not in r_ck.headers
            assert len(mint_calls) == mint_count_before

            # (d) /session/close revokes session -> previously valid cookie immediately gets 401!
            active_sessions.discard("sess_1")
            r_revoked = await client.get(
                "/map/api/state", headers={"Cookie": f"{MAP_PROXY_COOKIE_NAME}=pc_ck_u_alice_1"}
            )
            assert r_revoked.status == 401
        await mount.aclose()
    finally:
        await upstream_server.close()


# ---------------------------------------------------------------------------
# 3. S1 P0-3 / P1-4 / F-06b: moment.created nested payload, base64, user_id, reject empty pin
# ---------------------------------------------------------------------------
def test_s1_p0_3_and_p1_4_cep_moment_nested_payload_base64_and_empty_pin_rejection(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        art_bridge = SceneArtBridge(svc)
        captured_caps: list[dict[str, Any]] = []
        svc.attach_hooks(
            memory_capsule_emitter=lambda **kw: captured_caps.append(dict(kw)) or {"emitted": True},
        )
        cbridge = CompanionBridge(svc, scene_art_bridge=art_bridge)

        # Nested CEP moment.created without pin_to_map stays opt-in skipped
        skipped = cbridge._on_cep_moment_created(
            {
                "type": "moment.created",
                "payload": {
                    "role_id": "companion",
                    "artifact_id": "mom_skip_01",
                    "media_base64": _TINY_PNG_B64,
                },
            }
        )
        assert skipped["pinned"] is False and skipped["pinned_to_map"] is False and skipped.get("skipped") is True

        # Nested CEP moment.created with pin_to_map=True, media_base64 + user_id
        res = cbridge._on_cep_moment_created(
            {
                "type": "moment.created",
                "payload": {
                    "role_id": "companion",
                    "scope_kind": "private",
                    "pin_to_map": True,
                    "artifact_id": "mom_b64_01",
                    "media_base64": _TINY_PNG_B64,
                    "caption": "海边晚霞",
                    "user_id": "u_mom_88",
                },
            }
        )
        assert res["pinned"] is True
        assert res["pinned_to_map"] is True
        assert res["pin_id"] and res["map_pin_id"] == res["pin_id"]
        assert captured_caps and captured_caps[-1]["user_id"] == "u_mom_88"

        # Unresolvable bare artifact_id must NOT persist an empty pin
        _, world, _, _ = svc.resolve_active_context("companion")
        before_cnt = len(svc.storage.list_photo_pins(world.world_id, include_private=True))
        bad = cbridge.on_photo_generated(
            {"role_id": "companion", "scope_kind": "private", "artifact_id": "art_generic_001", "caption": "空图"}
        )
        after_cnt = len(svc.storage.list_photo_pins(world.world_id, include_private=True))
        assert bad["pinned"] is False
        assert bad["reason"] == "no_resolvable_media"
        assert after_cnt == before_cnt

        # Group context_key forces public visibility
        grp = cbridge.on_photo_generated(
            {
                "role_id": "companion",
                "context_key": "group:g_100",
                "artifact_id": "mom_grp_01",
                "thumb_ref": "./api/photos/image/mom_grp_01",
                "caption": "群聊风景",
            }
        )
        assert grp["pinned"] is True
        pins = svc.storage.list_photo_pins(world.world_id, include_private=True)
        grp_pin = next(p for p in pins if p.pin_id == grp["pin_id"])
        assert grp_pin.visibility == "public"
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 4. S1 P0-5 & P1-8: Whisper default role_id, group isolation, CEP overwrite guard
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s1_p0_5_and_p1_8_scene_whisper_default_role_group_and_cep_guard(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        recorded_req: list[dict[str, Any]] = []

        async def _fake_whisper(**req: Any) -> dict[str, Any]:
            recorded_req.append(dict(req))
            return {"ok": True, "reply": "晚风很温柔呢。", "synced_to_chat": bool(req.get("sync_to_chat"))}

        router = MapSceneWhisperRouter(
            whisper_fn=_fake_whisper,
            resolve_role_id_fn=lambda: "role_real_01",
        )
        # "default" maps to resolved role_id
        r_priv = await router(
            payload={"role_id": "default", "user_id": "u_42", "text": "你好", "scope": "private", "sync_to_qq": True},
            scene_snapshot={"place_name": "客厅"},
        )
        assert r_priv["ok"] is True
        assert recorded_req[-1]["role_id"] == "role_real_01"
        assert recorded_req[-1]["user_id"] == "u_42"
        assert recorded_req[-1]["sync_to_chat"] is True

        # Unresolved "default" falls back to "" so PC resolves active role
        router_unres = MapSceneWhisperRouter(whisper_fn=_fake_whisper, resolve_role_id_fn=lambda: "default")
        await router_unres(
            payload={"role_id": "default", "user_id": "u_42", "text": "在吗", "scope": "private"},
            scene_snapshot={"place_name": "客厅"},
        )
        assert recorded_req[-1]["role_id"] == ""

        # Group scope strips user_id, forces sync_to_chat=False & allow_private_fallback=False
        await router(
            payload={"role_id": "role_real_01", "user_id": "u_42", "text": "大家好", "scope": "group", "sync_to_qq": True},
            scene_snapshot={"place_name": "海边"},
        )
        assert recorded_req[-1]["scope"] == "group"
        assert recorded_req[-1]["user_id"] == ""
        assert recorded_req[-1]["sync_to_chat"] is False
        assert recorded_req[-1]["extra"]["allow_private_fallback"] is False
        assert recorded_req[-1]["extra"]["group_public_only"] is True

        # CEP whisper router cannot be overwritten or wiped by external legacy callers
        cep_handler = router
        together_handler = lambda **kw: {"reply": "together"}
        svc.register_cep_scene_chat_handler(cep_handler)
        assert svc.register_scene_chat_handler(together_handler) is False
        assert svc._scene_chat_handler is cep_handler
        assert svc.register_scene_chat_handler(None) is False
        assert svc._scene_chat_handler is cep_handler
        svc.unregister_cep_scene_chat_handler()
        assert svc.register_scene_chat_handler(together_handler) is True
        assert svc._scene_chat_handler is together_handler
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 5. S1 P0-6 / S4 F-03 / F-09: Device sync wifi/nav/transit/trip/revoke wipe
# ---------------------------------------------------------------------------
def test_s1_p0_6_f03_f09_device_sync_wifi_nav_transit_trip_and_revoke_wipe(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # (a) anchor_type="home" accepted; anchor_type="other" treated as non-anchored
        r1 = svc.update_user_device_context(
            {
                "available": True,
                "location": {
                    "lat": 39.9042,
                    "lng": 116.4074,
                    "address_precision": "precise",
                    "place": {
                        "matched": True,
                        "name": "国贸大厦",
                        "kind": "work",
                        "amap": {"city": "北京市", "district": "朝阳区", "formatted_address": "建国门外大街1号"},
                    },
                    "available": True,
                },
                "wifi_anchor": {"anchor_type": "home", "label": "温暖小家"},
                "travel": {
                    "phase": "en_route",
                    "mode": "rail",
                    "source": "amap",
                    "speed_mps": 0.0,  # stopped at red light / station — live nav MUST keep ETA!
                    "eta_minutes": 18,
                    "progress_percent": 45,
                    "destination": "上海虹桥",
                },
                "trip_plan": {"dest_city": "上海", "status": "in_transit"},
            }
        )
        assert r1.get("accepted") is True and r1.get("location_available") is True
        live = dict(svc._live_user_context or {})
        assert live["wifi_anchor"] == {"anchored": True, "kind": "home", "label": "温暖小家"}
        assert live["location"]["address"]["formatted_address"] == "建国门外大街1号"
        assert live["location"]["city"] == "北京"
        assert live["location"]["place_name"] == "国贸大厦"
        assert live["travel"]["current_phase"] == "en_route"
        assert live["travel"]["mode"] == "rail"
        assert live["travel"]["eta_minutes"] == 18
        assert live["travel"]["progress_pct"] == 45
        assert live["trip_plan"]["dest_city"] == "上海"
        assert live["trip_plan"]["status"] == "in_transit"
        # SQLite persisted last known location
        assert svc.storage.get_setting("last_known_user_location_v1") is not None

        # (b) anchor_type="other" is ignored (None)
        svc.update_user_device_context(
            {
                "available": True,
                "location": {"lat": 39.9042, "lng": 116.4074, "city": "北京", "available": True},
                "wifi_anchor": {"anchor_type": "other", "label": "随便"},
            }
        )
        live2 = dict(svc._live_user_context or {})
        assert live2.get("wifi_anchor") is None

        # (c) Revoke immediately wipes SQLite persisted location even with defer_io=True
        svc.update_user_device_context({"available": False, "reason": "revoked"}, defer_io=True)
        assert svc.storage.get_setting("last_known_user_location_v1") is None
        assert svc._live_user_context is None
        assert not svc._user_travel_trail
        assert svc._user_travel_state is None
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 6. S1 P0-7 / P1-3 / P1-5 / P2-1 / P2-2: Activity, Sleep, Mood, Snapshot, Hooks
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s1_p0_7_p1_3_p1_5_p2_1_p2_2_cep_activity_sleep_mood_snapshot_and_hooks(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        cbridge = CompanionBridge(svc)

        # (a) activity.interaction with game_room_created + cep.activity.v1 -> game & co_present
        norm = normalize_spatial_interaction(
            {"schema": CEP_ACTIVITY_SCHEMA, "event": "game_room_created", "game_type": "gomoku", "room_id": "g_1"}
        )
        assert norm is not None
        assert norm["source"] == "game"
        assert norm["co_present"] is True

        # Unknown / missing action in on_presence_interaction NEVER defaults to observe or clobbers co_present!
        await svc.presence_action({"role_id": "companion", "action": "join"})
        unk = cbridge.on_presence_interaction({"role_id": "companion", "foo": "bar"})
        assert unk["accepted"] is False
        assert unk["reason"] == "unknown_activity"
        _, _, pres, _ = svc.resolve_active_context("companion")
        assert pres.co_present is True

        # (b) apply_sleep_state_change handles PC's `asleep: True`
        sleep_res = svc.apply_sleep_state_change({"role_id": "companion", "asleep": True, "phase": "asleep"})
        assert sleep_res.get("is_sleeping") is True or sleep_res.get("sleeping") is True

        # (c) role.state_changed with state.write / mood bumps mood cache epoch
        epoch0 = cbridge._mood_cache_epoch
        cbridge._on_cep_role_state_changed({"action": "state.write", "mood": "happy"})
        assert cbridge._mood_cache_epoch > epoch0

        # (d) Only an authorized public projection may fill missing schedule/outfit fields.
        class _FakeController:
            def __init__(self) -> None:
                self._terminated = False
                app = SimpleNamespace(
                    role_state=SimpleNamespace(
                        snapshot=lambda: {
                            "mood": "warm",
                            "daily_outfit": {"summary": "白衬衫牛仔裤", "top": "白衬衫"},
                        }
                    ),
                    calendar=SimpleNamespace(occurrences=lambda: pytest.fail("private calendar probe")),
                )
                self.session = SimpleNamespace(
                    profile=SimpleNamespace(target=SimpleNamespace(platform="aiocqhttp", user_id="u_9")),
                    application=app,
                )

        class _PartialPublicAPI:
            def __init__(self) -> None:
                self.controller = _FakeController()
                self.registered: dict[str, Any] = {}
                self.extension_bus = SimpleNamespace(is_live=lambda: True, closed=False)

            def register_context_provider(self, *a: Any, **kw: Any) -> str:
                self.registered["ctx"] = (a, kw)
                return "t_ctx"

            def subscribe_event(self, *a: Any, **kw: Any) -> str:
                self.registered.setdefault("subs", []).append((a, kw))
                return "t_sub"

            def register_gateway_extension(self, *a: Any, **kw: Any) -> str:
                self.registered["gw"] = (a, kw)
                return "t_gw"

            async def companion_whisper(self, **kw: Any) -> dict[str, Any]:
                return {"ok": True, "reply": "hi"}

            def register_ui_extension_card(self, *a: Any, **kw: Any) -> str:
                self.registered["ui"] = (a, kw)
                return "t_ui"

            def unregister(self, tok: str) -> bool:
                return True

            def get_companion_snapshot(self, **kw: Any) -> dict[str, Any]:
                return {"user_id": "u_9", "role_id": "companion"}  # streamlined snapshot missing schedule/mood

            def get_active_schedule(self, **kw: Any) -> dict[str, Any]:
                return {"active_schedule": "午后阅读"}

            def get_today_outfit(self, **kw: Any) -> dict[str, Any]:
                return {"daily_outfit": {"summary": "白衬衫牛仔裤", "top": "白衬衫"}}

        api = _PartialPublicAPI()
        assert cbridge.try_register(host_api=api) is True
        snap = cbridge.get_companion_snapshot(role_id="companion")
        assert snap["user_id"] == "u_9"
        assert snap["active_schedule"] == "午后阅读"
        assert snap["daily_outfit"].get("top") == "白衬衫" or snap["today_outfit"] == "白衬衫牛仔裤"

        # (e) Hook 3 has is_active; Hook 5 has priority=70, order=30, URL-encoded 陪伴地图
        gw_args, gw_kw = api.registered["gw"]
        gw_spec = gw_kw if gw_kw else (gw_args[0] if gw_args else {})
        assert "is_active" in gw_spec
        ui_args, ui_kw = api.registered["ui"]
        ui_spec = ui_kw if ui_kw else (ui_args[0] if ui_args else {})
        ui_route = str(getattr(ui_spec, "route", None) or (ui_spec.get("route") if isinstance(ui_spec, dict) else ""))
        ui_prio = getattr(ui_spec, "priority", None) if not isinstance(ui_spec, dict) else ui_spec.get("priority")
        ui_order = getattr(ui_spec, "order", None) if not isinstance(ui_spec, dict) else ui_spec.get("order")
        assert ui_prio == 70
        assert ui_order == 30
        assert quote("陪伴地图", safe="") in ui_route
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 7. S1 P0-8: PC hot-reload liveness detection & clean rebind
# ---------------------------------------------------------------------------
def test_s1_p0_8_pc_hot_reload_liveness_and_rebind(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        def _make_pc_api(tag: str) -> Any:
            state = {"live": True}
            bus = SimpleNamespace(is_live=lambda: state["live"], closed=False)
            ctrl = SimpleNamespace(_terminated=False)
            return SimpleNamespace(
                extension_bus=bus,
                controller=ctrl,
                _state=state,
                register_context_provider=lambda *a, **kw: f"{tag}_ctx",
                subscribe_event=lambda *a, **kw: f"{tag}_sub",
                register_gateway_extension=lambda *a, **kw: f"{tag}_gw",
                register_ui_extension_card=lambda *a, **kw: f"{tag}_ui",
                unregister=lambda tok: True,
            )

        api1 = _make_pc_api("v1")
        cbridge = CompanionBridge(svc)
        assert cbridge.try_register(host_api=api1) is True
        assert cbridge.is_connected is True

        # Simulate PC hot-unload / bus close
        api1._state["live"] = False
        api1.extension_bus.closed = True
        assert cbridge.is_connected is False

        # Rebind against fresh PC instance
        api2 = _make_pc_api("v2")
        assert cbridge.try_register(host_api=api2) is True
        assert cbridge.is_connected is True
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 8. S1 P1-6 & P1-7: render_tier tool sync, toggle isolation & group mutation gate
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s1_p1_6_and_p1_7_render_tier_tool_sync_toggle_and_group_mutation_gate(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        sync_calls: dict[str, bool] = {}
        svc.attach_hooks(llm_tool_sync_fn=lambda name, enabled: sync_calls.__setitem__(name, bool(enabled)))

        # Switching to text tier triggers _llm_tool_sync_fn for all 3 consolidated domain tools
        await svc.update_settings({"render_tier": "text"})
        assert len(sync_calls) == 3
        assert sync_calls["map_observe"] is True
        assert sync_calls["map_room_studio"] is True  # chat-first tool stays enabled
        assert sync_calls["map_world_edit"] is False  # world-edit narrowed off in text tier

        # Toggling another tool while in text tier MUST NOT persist text-tier disabled tools!
        await svc.toggle_skill_tools({"tool_name": "map_observe", "enabled": False})
        await svc.update_settings({"render_tier": "full"})
        disabled_after_full = set(svc.get_disabled_llm_tools())
        assert "map_observe" in disabled_after_full
        assert "map_world_edit" not in disabled_after_full

        # Group mutation gate default False blocks map_room_studio & map_world_edit; True unlocks map_room_studio
        import main as map_main

        assert svc.config.get("allow_group_world_mutations") is False
        for tool_name in ("map_room_studio", "map_world_edit"):
            assert tool_name in map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS

        fake_plugin = map_main.MapCompanionPlugin.__new__(map_main.MapCompanionPlugin)
        fake_plugin.service = svc
        await svc.toggle_skill_tools({"tool_name": "map_observe", "enabled": True})
        fake_req = SimpleNamespace(
            func_tool=SimpleNamespace(
                tools=[
                    SimpleNamespace(name="map_world_edit"),
                    SimpleNamespace(name="map_room_studio"),
                    SimpleNamespace(name="map_observe"),
                ]
            )
        )
        fake_plugin._apply_scope_tool_gating(fake_req, scope="group")
        kept = {t.name for t in fake_req.func_tool.tools}
        assert kept == {"map_observe"}

        # Enabling allow_group_world_mutations unlocks map_room_studio in group while keeping map_world_edit core-gated
        await svc.update_settings({"allow_group_world_mutations": True})
        fake_req2 = SimpleNamespace(
            func_tool=SimpleNamespace(
                tools=[
                    SimpleNamespace(name="map_world_edit"),
                    SimpleNamespace(name="map_room_studio"),
                    SimpleNamespace(name="map_observe"),
                ]
            )
        )
        svc.config.update(group_mutation_ids=["allowed"], group_mutation_actions=["map_move_to_place"])
        fake_plugin._apply_scope_tool_gating(fake_req2, scope="group", event=SimpleNamespace(get_group_id=lambda: "allowed"))
        kept2 = {t.name for t in fake_req2.func_tool.tools}
        assert kept2 == {"map_observe", "map_room_studio"}
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 9. S2 P0-1 & P0-2: IdentityEnvelope, #173 record_capsule, record_event, fail-closed
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s2_p0_1_p0_2_mc_identity_envelope_capsule_event_and_fail_closed(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        svc.attach_hooks(
            memory_target_fn=lambda role_id="": {
                "user_id": "u_real_77",
                "bot_id": "bot_main_1",
                "owner_bot_id": "bot_main_1",
                "platform": "aiocqhttp",
                "persona_id": "persona_real_01",
                "session_id": "aiocqhttp:FriendMessage:u_real_77",
            }
        )
        mbridge = MemoryBridge(svc)
        _, world, _, place = svc.resolve_active_context("role_alpha")

        # (a) Exact #173 MC record_capsule (NO **kwargs!) + query_geo_memories + search
        cap_calls: list[dict[str, Any]] = []
        search_ctxs: list[dict[str, Any]] = []

        class _MC173Peer:
            _active = True

            async def record_capsule(
                self,
                *,
                role_id: str = "",
                user_id: str = "",
                bot_id: str = "",
                owner_bot_id: str = "",
                platform: str = "",
                persona_id: str = "",
                session_id: str = "",
                group_id: str = "",
                scope: str = "private",
                visibility: str = "",
                title: str = "",
                content: str = "",
                capsule_kind: str = "footprint",
                metadata: dict[str, Any] | None = None,
                source_plugin: str = "",
                source_surface: str = "",
                durability: str = "",
                importance: float | None = None,
                idempotency_key: str = "",
                geo_place_id: str = "",
                geo_place_name: str = "",
                geo_world_id: str = "",
                geo_city: str = "",
                geo_room_id: str = "",
                geo_room_name: str = "",
                geo_event_kind: str = "",
                lat: float | None = None,
                lng: float | None = None,
                mood: str = "",
                photo_url: str = "",
            ) -> dict[str, Any]:
                cap_calls.append(dict(locals()))
                return {"ok": True, "memory_id": "mc_1"}

            async def search(self, query: str, *, session_context: dict[str, Any] | None = None, top_k: int = 8) -> list[dict[str, Any]]:
                search_ctxs.append(dict(session_context or {}))
                return []

        peer_173 = _MC173Peer()
        res_173 = mbridge.emit_capsule(
            role_id="role_alpha",
            world_id=world.world_id,
            place=place,
            event_kind="journey_milestone",
            title="海边初遇",
            content="第一次一起看海",
            co_present=True,
            external_bridge=peer_173,
        )
        await mbridge.drain_pending_tasks()
        assert res_173["emitted"] is True and res_173["method"] == "record_capsule"
        assert cap_calls[0]["user_id"] == "u_real_77"
        assert cap_calls[0]["owner_bot_id"] == "bot_main_1"
        assert cap_calls[0]["persona_id"] == "persona_real_01"
        assert cap_calls[0]["visibility"] == "private_pair"
        assert cap_calls[0]["durability"] == "durable"
        assert cap_calls[0]["importance"] == 0.8
        assert "tags" not in cap_calls[0]

        # MC.search receives real persona_id, NEVER role_id impersonation!
        await mbridge.query_location_memories(
            place_name=place.name,
            city=place.city,
            role_id="role_alpha",
            world_id=world.world_id,
            place_id=place.place_id,
            external_bridge=peer_173,
            include_local=False,
        )
        assert search_ctxs
        assert search_ctxs[-1]["user_id"] == "u_real_77"
        assert search_ctxs[-1]["persona_id"] == "persona_real_01"
        assert search_ctxs[-1]["persona_id"] != "role_alpha"

        # (b) Older MC without record_capsule but with record_event -> uses explicit visibility="private_pair"
        ev_calls: list[dict[str, Any]] = []
        life_calls: list[dict[str, Any]] = []

        class _OlderMCPeer:
            _active = True

            async def record_event(
                self,
                *,
                content: str,
                memory_type: str = "external_event",
                scope: str = "unknown",
                session_id: str = "",
                platform: str = "",
                group_id: str = "",
                subject: dict[str, Any] | None = None,
                object: dict[str, Any] | None = None,
                visibility: str = "bot_self",
                tags: list[str] | None = None,
                metadata: dict[str, Any] | None = None,
                source_plugin: str = "",
                memory_id: str = "",
                importance: float = 0.5,
            ) -> str:
                ev_calls.append(dict(locals()))
                return "mc_ev_1"

            async def record_persona_life(self, *, content: str, **kw: Any) -> str:
                life_calls.append(dict(kw))
                return "mc_life_leak"

        res_old = mbridge.emit_capsule(
            role_id="role_alpha",
            world_id=world.world_id,
            place=place,
            event_kind="footprint",
            title="海风散步",
            content="私密散步",
            co_present=False,
            visibility="private_pair",
            external_bridge=_OlderMCPeer(),
        )
        await mbridge.drain_pending_tasks()
        assert res_old["emitted"] is True and res_old["method"] == "record_event"
        assert ev_calls and ev_calls[0]["visibility"] == "private_pair"
        assert ev_calls[0]["scope"] == "private"
        assert ev_calls[0]["object"]["kind"] == "user" and ev_calls[0]["object"]["id"] == "u_real_77"
        assert ev_calls[0]["tags"] == []
        assert not life_calls

        # (c) Broken legacy peer lacking record_capsule & record_event -> FAIL-CLOSED for private memory!
        broken_life_calls: list[dict[str, Any]] = []

        class _BrokenBotSelfPeer:
            def record_shared_experience(self, *, content: str, experience_type: str, user_id: str = "", scope: str = "private", metadata: dict[str, Any] | None = None) -> str:
                broken_life_calls.append({"fn": "shared"})
                return "leak"

            def record_persona_life(self, *, content: str, metadata: dict[str, Any] | None = None) -> str:
                broken_life_calls.append({"fn": "life"})
                return "leak"

        res_fail = mbridge.emit_capsule(
            role_id="role_alpha",
            world_id=world.world_id,
            place=place,
            event_kind="photo_pin",
            title="私密合照",
            content="绝不可泄露到群聊",
            co_present=True,
            visibility="private_pair",
            external_bridge=_BrokenBotSelfPeer(),
        )
        assert res_fail["emitted"] is False
        assert res_fail["forwarded"] is False
        assert res_fail["reason"] == "no_private_channel"
        assert not broken_life_calls

        # (d) Group scope without group_id -> FAIL-CLOSED
        res_grp_no_id = mbridge.emit_capsule(
            role_id="role_alpha",
            world_id=world.world_id,
            place=place,
            event_kind="footprint",
            title="群聊游记",
            content="缺少群号",
            scope="group",
            visibility="public",
            external_bridge=peer_173,
        )
        assert res_grp_no_id["emitted"] is False
        assert res_grp_no_id["reason"] == "group_id_required"
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_memory_requires_verified_target_and_persistent_receipt(tmp_path: Path) -> None:
    from core.services.role_scope import bind_memory_target

    class Peer:
        calls = 0
        fallbacks = 0
        result: Any = ""

        async def record_capsule(self, **kw: Any) -> Any:
            self.calls += 1
            assert kw["return_receipt"] and kw["external_event_id"] == kw["idempotency_key"]
            return self.result

        def record_event(self, **kw: Any) -> str:
            self.fallbacks += 1
            return "duplicate"

    svc = _make_service(tmp_path)
    try:
        bridge = MemoryBridge(svc)
        peer = Peer()
        rid, world, _, place = svc.resolve_active_context()
        payload = dict(role_id=rid, world_id=world.world_id, place=place, event_kind="photo_pin",
                       title="fixture", content="same operation", external_bridge=peer)
        svc.attach_hooks(companion_snapshot_fn=private_target())
        assert bridge.emit_capsule(**payload)["reason"] == "missing_attribution"
        target = private_target()(role_id=rid)
        for diff in ({"user_id": "another"}, {"persona_id": ""}, {"role_id": "other"},
                     {"owner_bot_id": ""}, {"session_id": "map:FriendMessage:fixture_owner"}):
            with bind_memory_target({**target, **diff}):
                assert bridge.emit_capsule(**payload)["status"] == "rejected"
        with bind_memory_target(target):
            assert bridge.emit_capsule(**payload, user_id="foreign")["status"] == "rejected"
            assert peer.calls == 0
            for result in ("", {"ok": True}, {"ok": False, "memory_id": "old"}, {"memory_id": True}):
                peer.result = result
                receipt = bridge.emit_capsule(**payload)
                assert receipt["queued"] and not receipt["emitted"]
                await bridge.drain_pending_tasks()
                assert not receipt["emitted"] and receipt["status"] == "rejected"
            peer.result = {"ok": True, "memory_id": "saved", "status": "deduplicated"}
            receipt = bridge.emit_capsule(**payload, extra_meta={"user_id": target["user_id"]})
            await bridge.drain_pending_tasks()
            assert receipt["status"] == "deduplicated" and receipt["memory_id"] == "saved"
            assert "user_id" not in receipt["metadata"]
            assert peer.calls == 5 and peer.fallbacks == 0
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 10. S2 P0-3 / P0-4 / P1-1 / P1-4 / P1-5 / P2-3: Settle, Cache, CRUD, Weakref, Dedup
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_s2_p0_3_p0_4_p1_1_p1_4_p1_5_p2_3_settle_cache_crud_weakref_and_dedup(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        svc._main_event_loop = asyncio.get_running_loop()
        mbridge = MemoryBridge(svc)
        _, world, _, place = svc.resolve_active_context("role_a")

        svc.attach_hooks(memory_target_fn=private_target("u_1"))
        # (a) Worker thread (asyncio.to_thread) async write delivers via run_coroutine_threadsafe!
        delivered: list[str] = []
        release_write = asyncio.Event()

        class _AsyncPeer:
            _active = True

            async def record_capsule(self, *, title: str = "", idempotency_key: str = "", **kw: Any) -> dict[str, Any]:
                await release_write.wait()
                delivered.append(f"{title}:{idempotency_key}")
                return {"ok": True, "memory_id": "thread_1"}

        peer = _AsyncPeer()
        worker_res = await asyncio.to_thread(
            mbridge.emit_capsule,
            role_id="role_a",
            world_id=world.world_id,
            place=place,
            event_kind="footprint",
            title="线程抵达",
            content="跨线程写入必达",
            user_id="u_1",
            external_bridge=peer,
        )
        assert worker_res["queued"] and not worker_res["emitted"], worker_res
        release_write.set()
        await mbridge.drain_pending_tasks()
        assert worker_res["emitted"] is True and worker_res["forwarded"] is True
        assert len(delivered) == 1

        # (b) Inactive peer (_active=False) returns honest forwarded=False
        peer._active = False
        inactive_res = mbridge.emit_capsule(
            role_id="role_a",
            world_id=world.world_id,
            place=place,
            event_kind="footprint",
            title="停机写入",
            content="应诚实拒绝",
            user_id="u_1",
            external_bridge=peer,
        )
        assert inactive_res["forwarded"] is False
        assert inactive_res["reason"] == "peer_inactive"

        # (c) No running loop returns honest forwarded=False, reason="no_event_loop" (zero RuntimeWarning)
        def _sync_no_loop_check() -> dict[str, Any]:
            svc_tmp = _make_service(tmp_path / "sub_noloop")
            try:
                svc_tmp.attach_hooks(memory_target_fn=private_target("u_1"))
                mb_tmp = MemoryBridge(svc_tmp)
                peer2 = _AsyncPeer()
                return mb_tmp.emit_capsule(
                    role_id="role_a",
                    world_id=world.world_id,
                    place=place,
                    event_kind="footprint",
                    title="无环写入",
                    content="无事件循环",
                    user_id="u_1",
                    external_bridge=peer2,
                )
            finally:
                svc_tmp.close()

        no_loop_res = await asyncio.to_thread(_sync_no_loop_check)
        assert no_loop_res["forwarded"] is False
        assert no_loop_res["reason"] == "no_event_loop"

        # (d) Multi-user _location_cache isolation + skip degraded error caching
        query_state = {"fail": False}

        class _MultiUserMCPeer:
            _active = True

            async def query_geo_memories(self, *, user_id: str = "", geo_place_id: str = "", **kw: Any) -> list[dict[str, Any]]:
                if query_state["fail"]:
                    raise RuntimeError("mc_ro_barrier")
                return [{"id": f"m_{user_id}", "content": f"用户{user_id}的专属记忆", "visibility": "private_pair"}]

        mu_peer = _MultiUserMCPeer()
        mbridge.get_external_bridge = lambda: mu_peer  # type: ignore[method-assign]
        svc.attach_hooks(memory_target_fn=private_target("user_A"))
        res_a = await mbridge.query_location_memories(
            place_name=place.name, role_id="role_a", world_id=world.world_id, place_id=place.place_id, user_id="user_A", include_local=False
        )
        svc.attach_hooks(memory_target_fn=private_target("user_B"))
        res_b = await mbridge.query_location_memories(
            place_name=place.name, role_id="role_a", world_id=world.world_id, place_id=place.place_id, user_id="user_B", include_local=False
        )
        assert res_a and res_a[0]["id"] == "m_user_A"
        assert res_b and res_b[0]["id"] == "m_user_B"

        # Error during query MUST NOT pollute cache for user_C!
        query_state["fail"] = True
        svc.attach_hooks(memory_target_fn=private_target("user_C"))
        res_c_err = await mbridge.query_location_memories(
            place_name=place.name, role_id="role_a", world_id=world.world_id, place_id=place.place_id, user_id="user_C", include_local=False
        )
        assert res_c_err == []
        query_state["fail"] = False
        res_c_ok = await mbridge.query_location_memories(
            place_name=place.name, role_id="role_a", world_id=world.world_id, place_id=place.place_id, user_id="user_C", include_local=False
        )
        assert res_c_ok and res_c_ok[0]["id"] == "m_user_C"

        # (e) P1-1: update_capsule_sync does NOT fall back to emit_capsule when update missing; delete probes soft_delete_capsule
        emitted_on_upd: list[Any] = []
        soft_deleted: list[dict[str, Any]] = []

        class _NoUpdateOnlySoftDeletePeer:
            _active = True

            def record_capsule(self, **kw: Any) -> dict[str, Any]:
                emitted_on_upd.append(kw)
                return {"ok": True}

            def soft_delete_capsule(self, *, memory_id: str = "", idempotency_key: str = "", **kw: Any) -> dict[str, Any]:
                soft_deleted.append({"memory_id": memory_id, "idempotency_key": idempotency_key})
                return {"ok": True}

        svc.attach_hooks(memory_target_fn=private_target("u_1"))
        nu_peer = _NoUpdateOnlySoftDeletePeer()
        upd_res = mbridge.update_capsule_sync(
            role_id="role_a",
            world_id=world.world_id,
            place=place,
            pin_id="pin_99",
            title="改标题",
            content="改正文",
            external_bridge=nu_peer,
        )
        assert upd_res["updated"] is False
        assert upd_res["reason"] == "method_unavailable"
        assert not emitted_on_upd

        del_res = mbridge.delete_capsule_sync(
            memory_id="cap_arr_log123", role_id="role_a", world_id=world.world_id, external_bridge=nu_peer
        )
        assert del_res["deleted"] is True and del_res["method"] == "soft_delete_capsule"
        assert soft_deleted[-1]["idempotency_key"] == "cap_arr_log123"

        # (f) P1-4: storage.list_place_memories fail-closed public whitelist + role_id isolation
        svc.storage.add_place_memory(
            PlaceMemory(memory_id="pm_pub", role_id="role_a", world_id=world.world_id, place_id=place.place_id, title="公开", content="公开内容", visibility="public")
        )
        svc.storage.add_place_memory(
            PlaceMemory(memory_id="pm_sec", role_id="role_a", world_id=world.world_id, place_id=place.place_id, title="秘密", content="机密内容", visibility="private_secret")
        )
        svc.storage.add_place_memory(
            PlaceMemory(memory_id="pm_bot", role_id="role_a", world_id=world.world_id, place_id=place.place_id, title="自省", content="角色自省", visibility="bot_self")
        )
        svc.storage.add_place_memory(
            PlaceMemory(memory_id="pm_other", role_id="role_b", world_id=world.world_id, place_id=place.place_id, title="他角", content="B角色记忆", visibility="public")
        )
        grp_only = svc.storage.list_place_memories(world.world_id, include_private=False, role_id="role_a")
        assert [m.memory_id for m in grp_only] == ["pm_pub"]

        # (g) P1-5: Weakref peer cleanup — MemoryBridge NEVER pins unloaded MC peer in RAM
        class _DisposablePeer:
            _active = True

            def record_capsule(self, **kw: Any) -> dict[str, Any]:
                return {"ok": True}

        mb_weak = MemoryBridge(svc)
        disp = _DisposablePeer()
        wref = weakref.ref(disp)
        mb_weak.emit_capsule(
            role_id="role_a", world_id=world.world_id, place=place, event_kind="footprint", title="t", content="c", user_id="u_1", external_bridge=disp
        )
        del disp
        gc.collect()
        assert wref() is None

        # (h) P2-3: get_scene queries MC only ONCE (no redundant sync _memory_querier call!)
        sync_q_calls = 0
        async_q_calls = 0

        def _count_sync_q(**kw: Any) -> list[dict[str, Any]]:
            nonlocal sync_q_calls
            sync_q_calls += 1
            return []

        async def _count_async_q(*args: Any, **kw: Any) -> list[dict[str, Any]]:
            nonlocal async_q_calls
            async_q_calls += 1
            return [{"id": "mc_once", "content": "单次查询", "source": "memory_companion"}]

        svc.attach_hooks(memory_querier=_count_sync_q, location_memory_querier=_count_async_q)
        scene_out = await svc.get_scene(role_id="role_a", place_id=place.place_id, scope="private", user_id="u_1")
        assert async_q_calls == 1
        assert sync_q_calls == 0
        assert any(m.get("id") == "mc_once" for m in scene_out["place_memories"])

        # (i) P2-3: arrive_travel emits arrival capsule on main loop + arrival auto-photo avoids double capsule
        arrival_caps: list[dict[str, Any]] = []
        arrival_updates: list[dict[str, Any]] = []
        svc.attach_hooks(
            memory_target_fn=private_target("u_arr_1"),
            memory_capsule_emitter=lambda **kw: arrival_caps.append(dict(kw)) or {"emitted": True, "memory_id": "durable_arrival"},
            memory_updater=lambda **kw: arrival_updates.append(dict(kw)) or {"updated": True},
        )
        places = svc.storage.list_places(world.world_id)
        dest_p = next(p for p in places if p.place_id != place.place_id)
        await svc.start_travel({"role_id": "role_a", "to_place_id": dest_p.place_id, "mode": "walk"})
        await svc.arrive_travel({"role_id": "role_a", "user_id": "u_arr_1"})
        assert arrival_caps, "arrive_travel must emit arrival capsule on main loop"
        assert arrival_caps[-1]["user_id"] == "u_arr_1"
        arr_log_id = arrival_caps[-1]["extra_meta"]["arrival_log_id"]
        assert arr_log_id
        receipt = svc.journey_receipts.resolve(arr_log_id, "role_a", world.world_id, dest_p.place_id)
        assert receipt and receipt["memory_id"] == "durable_arrival"
        assert receipt["journey_id"] and receipt["log_id"] == arr_log_id
    finally:
        svc.close()
