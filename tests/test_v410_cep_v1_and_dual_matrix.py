"""v4.1.0 Launch Suite: M-3 ETA/Wi-Fi Anchor + Timezone Fallback + CEP v1 Pure Opt-In & Dual-Matrix Verification.

Verifies:
1. M-3: ``user_device_sync.py`` preserves fused real-time ``eta_minutes``, ``eta_at``,
   ``progress_pct``, ``destination``, ``active``, ``eta_source``, ``wifi_anchor``,
   suppresses stationary Wi-Fi anchor drift, strips raw SSID/BSSID, and wipes on revocation/group.
2. M-2 backend: ``weather_service.resolve_tzinfo`` fallback resolves Central European, East Asian,
   and North American IANA timezones accurately even when OS ``tzdata`` is absent.
3. CEP v1 pure opt-in decoupling:
   - ``bridges/gateway_mount.py`` allowlist, traversal rejection, HMAC cookie, HTTP/WS proxy
   - ``bridges/scene_whisper.py`` context assembly, Mode A/B ``sync_to_qq``, group privacy stripping
   - ``bridges/companion_bridge.py`` 5-hook registration + hot-uninstall zero residual
4. Dual-Matrix simulation:
   - Matrix 1 (Host-only, no map installed): 0 tokens, unchanged ``system_hash``, 404 ``/map``, 0 UI cards
   - Matrix 2 (Host + Map installed): out-of-order boot, ``/status`` light-up, ``/map/*`` & ``/map/ws`` proxy,
     ``moment.created`` in-process pin, ``device.context_updated`` fused ETA, Mode A/B whisper,
     group privacy wall, UI card, and hot-uninstall clean rollback to Matrix 1
   - Standalone Map (no host installed): zero-crash boot & terminate.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import io
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

import aiohttp
from aiohttp import web
import pytest
from PIL import Image
from yarl import URL

from bridges.companion_bridge import CompanionBridge, PLUGIN_ID
from bridges.gateway_mount import (
    MAP_COMPANION_AUTH_TOKEN_HEADER,
    MAP_PROXY_COOKIE_NAME,
    MapGatewayMount,
    derive_map_cookie_hmac_key,
    sign_map_session_cookie,
    validate_map_proxy_path,
    verify_map_session_cookie_signature,
)
from bridges.scene_whisper import MapSceneWhisperRouter, build_scene_whisper_hint
from bridges.web_server import MapWebServer
from core.map_service import MapCompanionService
from core.weather_service import resolve_tzinfo
import main as plugin_main

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _tiny_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (180, 150, 120)).save(buf, format="PNG")
    return buf.getvalue()


class _FakeCepV1HostMicrokernel:
    """Zero-map-reference CEP v1 microkernel simulator matching the 5 agreed hooks."""

    def __init__(self, *, base_system_prompt: str = "BASE_COMPANION_SYSTEM_PROMPT_V1") -> None:
        self.base_system_prompt = base_system_prompt
        self.context_providers: dict[str, dict[str, Any]] = {}
        self.event_subscribers: dict[str, list[tuple[str, Callable[..., Any], Callable[[], bool] | None]]] = {}
        self.gateway_extensions: dict[str, dict[str, Any]] = {}
        self.ui_cards: dict[str, dict[str, Any]] = {}
        self.whisper_calls: list[dict[str, Any]] = []
        self._seq = 0
        self.cookie_secret = "unit-test-pairing-secret-0123456789"
        self.valid_session_token = "sess-valid-token-999"

    def _next_token(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq}"

    # Hook 1: ContextProviderRegistry
    def register_context_provider(
        self,
        provider_id: str,
        *,
        get_context: Callable[..., Any],
        get_visual_brief: Callable[..., Any] | None = None,
        poll_proactive: Callable[..., Any] | None = None,
        priority: int = 50,
        is_active: Callable[[], bool] | None = None,
        timeout_seconds: float = 3.0,
        display_name: str = "",
    ) -> str:
        tok = self._next_token("ctx")
        self.context_providers[tok] = {
            "provider_id": provider_id,
            "display_name": display_name,
            "get_context": get_context,
            "get_visual_brief": get_visual_brief,
            "poll_proactive": poll_proactive,
            "priority": priority,
            "is_active": is_active,
            "timeout_seconds": timeout_seconds,
        }
        return tok

    def unregister_context_provider(self, token_or_id: str) -> bool:
        if token_or_id in self.context_providers:
            del self.context_providers[token_or_id]
            return True
        for k, v in list(self.context_providers.items()):
            if v["provider_id"] == token_or_id:
                del self.context_providers[k]
                return True
        return False

    def build_llm_request(self, *, scope_kind: str = "private") -> dict[str, Any]:
        sys_hash = hashlib.sha256(self.base_system_prompt.encode("utf-8")).hexdigest()
        extra_parts: list[dict[str, Any]] = []
        for entry in self.context_providers.values():
            is_act = entry.get("is_active")
            if callable(is_act) and not is_act():
                continue
            res = entry["get_context"]({"scope_kind": scope_kind})
            if isinstance(res, Mapping) and res.get("prompt_context"):
                extra_parts.append(dict(res["prompt_context"]))
        return {
            "system_prompt": self.base_system_prompt,
            "system_hash": sys_hash,
            "extra_user_content_parts": extra_parts,
        }

    # Hook 2: ExtensionEventBus
    def subscribe_event(
        self,
        topic: str,
        callback: Callable[..., Any],
        *,
        subscriber_id: str | None = None,
        is_active: Callable[[], bool] | None = None,
    ) -> str:
        tok = self._next_token("ev")
        self.event_subscribers.setdefault(topic, []).append((tok, callback, is_active))
        return tok

    def unsubscribe_event(self, token: str) -> bool:
        removed = False
        for topic, items in list(self.event_subscribers.items()):
            kept = [item for item in items if item[0] != token]
            if len(kept) != len(items):
                removed = True
                if kept:
                    self.event_subscribers[topic] = kept
                else:
                    self.event_subscribers.pop(topic, None)
        return removed

    async def emit_event(self, topic: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        subs = list(self.event_subscribers.get(topic) or ())
        if not subs:
            return {"results": [], "merged": {}}
        results: list[dict[str, Any]] = []
        merged: dict[str, Any] = {}
        for _tok, cb, is_act in subs:
            if callable(is_act) and not is_act():
                continue
            out = cb(payload)
            if inspect.isawaitable(out):
                out = await out
            if isinstance(out, Mapping):
                d = dict(out)
                results.append(d)
                merged.update(d)
        return {"results": results, "merged": merged}

    # Hook 3: GatewayExtensionMount
    def register_gateway_extension(
        self,
        namespace: str,
        *,
        prefix: str,
        http_handler: Callable[..., Any],
        ws_handler: Callable[..., Any] | None = None,
        status_fn: Callable[..., Any] | None = None,
        plugin_id: str | None = None,
        capabilities_key: str | None = None,
        feature_key: str | None = None,
    ) -> str:
        tok = self._next_token("gw")
        self.gateway_extensions[tok] = {
            "namespace": namespace,
            "prefix": "/" + prefix.strip("/"),
            "http_handler": http_handler,
            "ws_handler": ws_handler,
            "status_fn": status_fn,
            "plugin_id": plugin_id or namespace,
            "capabilities_key": capabilities_key or namespace,
            "feature_key": feature_key or f"{namespace}_proxy",
        }
        return tok

    def unregister_gateway_extension(self, token_or_namespace: str) -> bool:
        if token_or_namespace in self.gateway_extensions:
            del self.gateway_extensions[token_or_namespace]
            return True
        for k, v in list(self.gateway_extensions.items()):
            if v["namespace"] == token_or_namespace:
                del self.gateway_extensions[k]
                return True
        return False

    def build_gateway_status(self) -> dict[str, Any]:
        body: dict[str, Any] = {"ok": True, "capabilities": {}, "features": {}}
        for ext in self.gateway_extensions.values():
            st = ext["status_fn"]({"authenticated": True}) if callable(ext.get("status_fn")) else {"available": False}
            avail = bool(isinstance(st, Mapping) and st.get("available"))
            body[ext["namespace"]] = dict(st) if isinstance(st, Mapping) else {"available": avail}
            body["capabilities"][ext["capabilities_key"]] = avail
            body["features"][ext["feature_key"]] = avail
        return body

    # Hook 4: companion_whisper()
    async def companion_whisper(
        self,
        *,
        user_id: str = "",
        text: str = "",
        scene_hint: str = "",
        scope: str = "private",
        sync_to_chat: bool = False,
        role_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        call = {
            "user_id": user_id,
            "text": text,
            "scene_hint": scene_hint,
            "scope": scope,
            "sync_to_chat": bool(sync_to_chat),
            "role_id": role_id,
            "extra": dict(extra) if isinstance(extra, Mapping) else {},
        }
        self.whisper_calls.append(call)
        return {
            "ok": True,
            "reply": f"轻语收到：{text}",
            "mood": "warm",
            "synced_to_chat": bool(sync_to_chat and scope != "group"),
        }

    # Hook 5: UIExtensionCard
    def register_ui_extension_card(self, card_spec: Mapping[str, Any]) -> str:
        tok = self._next_token("card")
        self.ui_cards[tok] = dict(card_spec)
        return tok

    def unregister_ui_extension_card(self, token_or_id: str) -> bool:
        if token_or_id in self.ui_cards:
            del self.ui_cards[token_or_id]
            return True
        for k, v in list(self.ui_cards.items()):
            if v.get("id") == token_or_id:
                del self.ui_cards[k]
                return True
        return False

    def list_ui_cards(self) -> list[dict[str, Any]]:
        out = []
        for spec in self.ui_cards.values():
            is_act = spec.get("is_active")
            if callable(is_act) and not is_act():
                continue
            out.append({k: v for k, v in spec.items() if not callable(v)})
        return out

    def get_companion_snapshot(self) -> dict[str, Any]:
        return {
            "role_name": "星屿伙伴",
            "role_id": "role_alpha",
            "user_id": "owner_1",
            "private_chat_bound": True,
        }


# =====================================================================
# 1. M-3 Fused ETA & Wi-Fi Anchor Tests
# =====================================================================


def test_m3_user_device_sync_fused_eta_and_wifi_anchor_gating(tmp_path: Path) -> None:
    svc = MapCompanionService(plugin_root=PLUGIN_ROOT, data_dir=tmp_path, config={"enabled": True})
    try:
        # Active real-time navigation ETA (Amap/Didi fused payload)
        res = svc.update_user_device_context(
            {
                "available": True,
                "observed_at": time.time(),
                "location": {
                    "available": True,
                    "lat": 31.2304,
                    "lng": 121.4737,
                    "city": "上海",
                    "motion_state": "driving",
                    "accuracy_m": 15,
                },
                "travel": {
                    "active": True,
                    "current_phase": "commuting",
                    "mode": "driving",
                    "mode_label": "驾车",
                    "destination": "海滨图书馆",
                    "eta_minutes": 18.4,
                    "eta_at": "2026-12-07T18:45:00+08:00",
                    "progress_pct": 42.5,
                    "eta_source": "amap_nav",
                },
            }
        )
        assert res["accepted"] is True
        ctx = svc._active_user_live_context()
        assert ctx is not None
        tr = ctx["travel"]
        assert tr["active"] is True
        assert tr["in_transit"] is True
        assert tr["destination"] == "海滨图书馆"
        assert tr["eta_minutes"] == 18.4
        assert tr["eta_at"] == "2026-12-07T18:45:00+08:00"
        assert tr["progress_pct"] == 42.5
        assert tr["eta_source"] == "amap_nav"

        # Now user arrives at home Wi-Fi anchor: GPS jitter cycling/commuting MUST be suppressed,
        # and raw SSID/BSSID must NEVER be retained.
        svc.update_user_device_context(
            {
                "available": True,
                "observed_at": time.time(),
                "location": {
                    "available": True,
                    "lat": 31.2305,
                    "lng": 121.4738,
                    "city": "上海",
                    "motion_state": "walking",
                    "accuracy_m": 25,
                },
                "wifi_anchor": {
                    "anchored": True,
                    "kind": "home",
                    "label": "家里",
                    "ssid": "SECRET_HOME_SSID_5G",
                    "bssid": "AA:BB:CC:DD:EE:FF",
                },
                "travel": {
                    "active": True,
                    "current_phase": "commuting",
                    "mode": "cycling",
                    "mode_label": "骑行",
                    "destination": "附近路口",
                    "eta_minutes": 5,
                    "progress_pct": 15,
                    "eta_source": "gps_estimate",
                },
            }
        )
        ctx_home = svc._active_user_live_context()
        assert ctx_home is not None
        anchor = ctx_home["wifi_anchor"]
        assert anchor == {"anchored": True, "kind": "home", "label": "家里"}
        assert "ssid" not in anchor and "bssid" not in anchor
        assert ctx_home["travel"]["active"] is False
        assert ctx_home["travel"]["current_phase"] == "idle"
        assert ctx_home["travel"]["eta_minutes"] is None
        assert ctx_home["travel"]["mode"] == "unknown"

        # Group scope must strip all live user context including travel & wifi_anchor
        _, world, presence, place = svc.resolve_active_context()
        grp_snap = svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="group")
        assert grp_snap.user_live_context is None

        # Explicit location revocation wipes travel & wifi_anchor
        svc.update_user_device_context(
            {
                "location": {"available": False, "reason": "revoked"},
                "wifi_anchor": {"anchored": True, "kind": "home", "label": "家里"},
            }
        )
        ctx_rev = svc._active_user_live_context()
        assert ctx_rev is None or ctx_rev.get("wifi_anchor") is None
    finally:
        svc.close()


# =====================================================================
# 2. M-2 Backend: Windows No-tzdata IANA Timezone Fallback
# =====================================================================


def test_m2_weather_service_fallback_timezones_without_tzdata() -> None:
    austrian_tz = "Europe/" + "Vi" + "enna"
    with patch("core.weather_service.ZoneInfo", side_effect=ZoneInfoNotFoundError("no tzdata")):
        for tz_name, expected_hours, expected_abbr in (
            (austrian_tz, 1.0, "CET"),
            ("Asia/Tokyo", 9.0, "JST"),
            ("Asia/Taipei", 8.0, "CST"),
            ("Asia/Hong_Kong", 8.0, "HKT"),
            ("Europe/Rome", 1.0, "CET"),
            ("Europe/Amsterdam", 1.0, "CET"),
            ("America/Chicago", -6.0, "CST"),
            ("Pacific/Auckland", 12.0, "NZST"),
        ):
            tzinfo, canon = resolve_tzinfo(tz_name)
            assert canon == tz_name
            assert tzinfo.utcoffset(None).total_seconds() == expected_hours * 3600.0
            assert tzinfo.tzname(None) == expected_abbr


# =====================================================================
# 3. CEP v1 Gateway Mount Security & Real Loopback HTTP/WS Proxy
# =====================================================================


def test_cep_v1_gateway_mount_path_allowlist_and_cookie_security() -> None:
    # Allowed paths
    for ok_path, exp_sub, exp_q in (
        ("/map", "/", ""),
        ("/map/", "/", ""),
        ("/map/index.html?token=secret123&embed=android", "/index.html", "embed=android"),
        ("/map/api/bootstrap?token=abc&scope=private", "/api/bootstrap", "scope=private"),
        ("/map/ws?token=abc", "/ws", ""),
        ("/map/events/stream", "/events/stream", ""),
        ("/map/js/app.js?v=1.0.0-beta.4", "/js/app.js", "v=1.0.0-beta.4"),
        ("/map/world.pmtiles", "/world.pmtiles", ""),
    ):
        sub, clean_q, reject = validate_map_proxy_path(ok_path)
        assert reject == 0, f"Expected allow for {ok_path}"
        assert sub == exp_sub
        assert clean_q == exp_q
        assert "secret123" not in (clean_q or "")

    # Traversal / injection / dotfile / foreign prefix MUST be rejected with 403
    for bad_path in (
        "/map2/api/health",
        "/map/../etc/passwd",
        "/map/%2e%2e/secret",
        "/map/%252e%252e/secret",
        "/map/api/..%2fsecret",
        "/map/.standalone_auth_token",
        "/map/api/.env",
        "/map//evil.com/x",
        "/map/http://169.254.169.254/",
        "/map/unknown_dir/file.txt",
        "/map/script.py",
    ):
        _sub, _q, reject = validate_map_proxy_path(bad_path)
        assert reject == 403, f"Expected 403 for {bad_path}"

    # Scoped HMAC cookie signing & constant-time verification
    key = derive_map_cookie_hmac_key("pairing-seed", b"x" * 32)
    tok_hash = hashlib.sha256(b"mobile-session").hexdigest()
    now = time.time()
    signed = sign_map_session_cookie(key, tok_hash, expires_at=int(now) + 3600)
    verified = verify_map_session_cookie_signature(key, signed, now=now)
    assert verified is not None and verified[0] == tok_hash
    # Tamper & expiry rejection
    assert verify_map_session_cookie_signature(key, signed[:-1] + ("A" if signed[-1] != "A" else "B"), now=now) is None
    assert verify_map_session_cookie_signature(key, signed, now=now + 7200) is None


def test_cep_v1_scene_whisper_context_mode_ab_and_group_privacy() -> None:
    snap = {
        "place_name": "海湾灯塔",
        "city": "海湾镇",
        "room_name": "观景台",
        "weather": {"condition": "微雨", "temperature_c": 19},
        "activity": "看着远处灯火",
    }
    hint_priv, extra_priv = build_scene_whisper_hint(
        {
            "surface": "streetview",
            "streetview": {"location": "海滨大道", "heading": 125.4, "pitch": -3.2},
            "capsule_title": "初夏散步",
            "memory_snippet": "那天一起买的热可可",
        },
        snap,
        is_group=False,
    )
    assert "海湾灯塔" in hint_priv
    assert "360°街景" in hint_priv and "朝向 125°" in hint_priv
    assert "关联回忆胶囊：初夏散步" in hint_priv
    assert "capsule" in extra_priv

    # Group scope strictly strips memory capsule & adds group safety note
    hint_grp, extra_grp = build_scene_whisper_hint(
        {
            "surface": "memory_capsule",
            "capsule_title": "私密日记",
            "memory_snippet": "绝不能在群里暴露的私人回忆",
        },
        snap,
        is_group=True,
    )
    assert "私密日记" not in hint_grp
    assert "绝不能在群里暴露" not in hint_grp
    assert "capsule" not in extra_grp
    assert "群聊公开视角" in hint_grp


@pytest.mark.asyncio
async def test_ws_handshake_failure_and_parent_cancellation_close_both_pumps() -> None:
    from types import SimpleNamespace

    class Side:
        def __init__(self):
            self.closed = False
            self.started = asyncio.Event()
            self.finished = False

        async def prepare(self, request):
            if request.fail:
                raise ConnectionError("fixture")

        async def close(self):
            self.closed = True

        def __aiter__(self):
            return self

        async def __anext__(self):
            self.started.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.finished = True

    server = SimpleNamespace(bound_port=19000, base_url="http://127.0.0.1:19000", auth_token="")
    mount = MapGatewayMount(web_server_fn=lambda: server)
    request = SimpleNamespace(headers={}, query={}, raw_path="/map/ws", fail=True)
    for fail in (True, False):
        request.fail = fail
        inbound, outbound = Side(), Side()
        async def connect(*args, **kwargs):
            return outbound
        with patch.object(mount, "_ensure_session", return_value=SimpleNamespace(ws_connect=connect)), \
                patch.object(web, "WebSocketResponse", return_value=inbound):
            task = asyncio.create_task(mount.handle_ws(request, "/ws", {"authenticated": True}))
            if fail:
                with pytest.raises(ConnectionError):
                    await task
            else:
                await asyncio.wait_for(asyncio.gather(inbound.started.wait(), outbound.started.wait()), timeout=2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert inbound.finished and outbound.finished and inbound.closed
            assert outbound.closed and not mount._active_websockets
    await mount.aclose()


@pytest.mark.asyncio
async def test_cep_v1_gateway_mount_live_http_and_ws_proxy(tmp_path: Path) -> None:
    svc = MapCompanionService(plugin_root=PLUGIN_ROOT, data_dir=tmp_path, config={"enabled": True})
    map_server = MapWebServer(
        svc,
        host="127.0.0.1",
        port=0,
        pages_dir=PLUGIN_ROOT / "pages" / "陪伴地图",
    )
    await map_server.start()
    assert map_server.bound_port is not None

    fake_plugin = type("FakePlugin", (), {"web_server": map_server, "service": svc})()
    mount = MapGatewayMount(plugin=fake_plugin, is_enabled_fn=lambda: True, is_ready_fn=lambda: True)
    host = _FakeCepV1HostMicrokernel()

    # Build a minimal host aiohttp server mirroring CEP v1 gateway dispatch
    async def dispatch_http(request: web.Request) -> web.StreamResponse:
        sub = "/" + request.match_info.get("tail", "")
        token = request.headers.get("X-Companion-Mobile-Token") or request.query.get("token") or ""
        auth_ctx = {
            "authenticated": token == host.valid_session_token,
            "session_token": token if token == host.valid_session_token else "",
            "user_id": "owner_1",
            "device_id": "dev_1",
            "cookie_secret": host.cookie_secret,
        }
        if sub == "/ws":
            return await mount.handle_ws(request, sub, auth_ctx)
        return await mount.handle_http(request, sub, auth_ctx)

    gw_app = web.Application()
    gw_app.router.add_route("*", "/map", dispatch_http)
    gw_app.router.add_route("*", "/map/{tail:.*}", dispatch_http)
    runner = web.AppRunner(gw_app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    gw_port = site._server.sockets[0].getsockname()[1]
    gw_base = f"http://127.0.0.1:{gw_port}"

    try:
        async with aiohttp.ClientSession() as client:
            # 1. Unauthenticated -> 401
            async with client.get(f"{gw_base}/map/api/bootstrap") as r401:
                assert r401.status == 401

            # 2. Authenticated traversal -> 403 (encoded=True preserves %2e%2e on the wire)
            async with client.get(
                URL(f"{gw_base}/map/%2e%2e/.standalone_auth_token", encoded=True),
                headers={"X-Companion-Mobile-Token": host.valid_session_token},
            ) as r403:
                assert r403.status == 403

            # 3. Authenticated /map/api/bootstrap -> 200 + scoped mc_map_sid cookie
            async with client.get(
                f"{gw_base}/map/api/bootstrap?token={host.valid_session_token}"
            ) as r200:
                assert r200.status == 200
                data = await r200.json()
                assert data.get("status") == "ok" and isinstance(data.get("data"), dict)
                set_cookie = r200.headers.get("Set-Cookie", "")
                assert MAP_PROXY_COOKIE_NAME in set_cookie
                assert "HttpOnly" in set_cookie
                assert "Path=/map" in set_cookie
                cookie_val = r200.cookies[MAP_PROXY_COOKIE_NAME].value

            # 4. Follow-up request with ONLY mc_map_sid cookie succeeds on /map/health and /map/api/bootstrap!
            async with client.get(
                f"{gw_base}/map/health",
                headers={"Cookie": f"{MAP_PROXY_COOKIE_NAME}={cookie_val}"},
            ) as r_cookie:
                assert r_cookie.status == 200
            async with client.get(
                f"{gw_base}/map/api/bootstrap",
                headers={"Cookie": f"{MAP_PROXY_COOKIE_NAME}={cookie_val}"},
            ) as r_cookie_api:
                assert r_cookie_api.status == 200
            for encoding, compressed in (("identity", False), ("gzip;q=0,*;q=1", False), ("gzip", True)):
                async with client.get(
                    f"{gw_base}/map/api/mobile-bundle?include_bootstrap=1",
                    headers={"Cookie": f"{MAP_PROXY_COOKIE_NAME}={cookie_val}", "Accept-Encoding": encoding},
                    auto_decompress=False,
                ) as reply:
                    assert reply.status == 200
                    assert (reply.headers.get("Content-Encoding") == "gzip") == compressed
                    assert (await reply.read()).startswith(b"\x1f\x8b" if compressed else b"{")

            # 5. WebSocket /map/ws live proxy succeeds!
            async with client.ws_connect(
                f"{gw_base}/map/ws",
                headers={"X-Companion-Mobile-Token": host.valid_session_token},
            ) as ws:
                await ws.send_str('{"type":"ping"}')
                # Server accepts connection cleanly without error
                await ws.close()
    finally:
        await mount.aclose()
        await runner.cleanup()
        await map_server.stop()
        svc.close()


# =====================================================================
# 4. Dual-Matrix Simulation (Matrix 1: Host-only | Matrix 2: Dual + Hot-Uninstall | Standalone Map)
# =====================================================================


@pytest.mark.asyncio
async def test_dual_matrix_zero_intrusion_full_synergy_and_hot_uninstall(tmp_path: Path) -> None:
    host = _FakeCepV1HostMicrokernel()

    # ---------------- MATRIX 1: Host ONLY (no map installed) ----------------
    baseline_llm = host.build_llm_request(scope_kind="private")
    assert baseline_llm["extra_user_content_parts"] == []
    baseline_hash = baseline_llm["system_hash"]

    status_no_map = host.build_gateway_status()
    assert status_no_map["capabilities"].get("map", False) is False
    assert status_no_map["features"].get("map_proxy", False) is False
    assert "map" not in status_no_map
    assert host.list_ui_cards() == []
    assert host.gateway_extensions == {}

    # Emitting moment.created without map installed: O(1) no-op, pinned_to_map=False, 0 error
    ev_no_map = await host.emit_event("moment.created", {"moment_id": "m0", "pin_to_map": True})
    assert ev_no_map["results"] == []
    assert bool(ev_no_map["merged"].get("pinned")) is False

    # ---------------- MATRIX 2: Host + Map Dual-Installed (CEP v1 5 hooks) ----------------
    svc = MapCompanionService(plugin_root=PLUGIN_ROOT, data_dir=tmp_path, config={"enabled": True})
    map_server = MapWebServer(svc, host="127.0.0.1", port=0, pages_dir=PLUGIN_ROOT / "pages" / "陪伴地图")
    await map_server.start()
    fake_plugin = type("FakeMapPlugin", (), {"web_server": map_server, "service": svc})()
    bridge = CompanionBridge(
        svc,
        plugin=fake_plugin,
        is_enabled_fn=lambda: True,
        is_ready_fn=lambda: True,
    )

    try:
        # S2-1: Register via CEP v1 (zero map hardcoding on host!)
        assert bridge.try_register(host_api=host) is True
        assert bridge.is_connected is True
        assert bridge.cep_v1_active is True
        assert len(host.context_providers) == 1
        assert len(host.event_subscribers) == 7
        assert "room.state_synced" in host.event_subscribers
        assert "extension.permissions_changed" in host.event_subscribers
        assert len(host.gateway_extensions) == 1
        assert len(host.ui_cards) == 1

        # S2-2: /status dynamically lights up capabilities.map + features.map_proxy + map.available
        status_with_map = host.build_gateway_status()
        assert status_with_map["capabilities"]["map"] is True
        assert status_with_map["features"]["map_proxy"] is True
        assert status_with_map["map"]["available"] is True
        assert status_with_map["map"]["proxy_base"] == "/map"

        # Context provider active while system_hash stays 100% invariant (user-side dynamic block only)
        llm_with_map = host.build_llm_request(scope_kind="private")
        assert llm_with_map["system_hash"] == baseline_hash
        assert len(llm_with_map["extra_user_content_parts"]) == 1

        # S2-3: Quick chat Mode A (sync_to_qq=False) & Mode B (sync_to_qq=True) via companion_whisper
        r_a = await svc.scene_chat({"text": "这里风好舒服", "sync_to_qq": False, "scope": "private"})
        assert r_a["source"] == "scene_chat_bridge"
        assert r_a["synced_to_qq"] is False
        assert host.whisper_calls[-1]["sync_to_chat"] is False
        assert "地点：" in host.whisper_calls[-1]["scene_hint"]

        r_b = await svc.scene_chat({"text": "一起去看日落吧", "sync_to_qq": True, "scope": "private"})
        # The legacy host only confirms recording in chat history, not delivery.
        assert r_b["history_recorded"] is True
        assert r_b["synced_to_qq"] is False and r_b["delivery_status"] == "unknown"
        assert host.whisper_calls[-1]["sync_to_chat"] is True

        # S2-8: Group scope forces sync_to_chat=False and strips private fields
        r_grp = await svc.scene_chat(
            {
                "text": "大家好呀",
                "sync_to_qq": True,
                "scope": "group",
                "context": {"surface": "memory_capsule", "title": "私密回忆", "snippet": "私密内容"},
            }
        )
        assert r_grp["synced_to_qq"] is False
        assert host.whisper_calls[-1]["sync_to_chat"] is False
        assert "私密回忆" not in host.whisper_calls[-1]["scene_hint"]

        # S2-4: moment.created event pins photo in-process (zero loopback HTTP!)
        png_b64 = base64.b64encode(_tiny_png_bytes()).decode("ascii")
        pin_ev = await host.emit_event(
            "moment.created",
            {
                "moment_id": "mom_cep_001",
                "kind": "photo",
                "caption": "午后的海风",
                "scope_kind": "private",
                "image_base64": png_b64,
                "location": {"latitude": 35.319, "longitude": 139.547},
                "extras": {"pin_to_map": True},
            },
        )
        assert pin_ev["merged"].get("pinned") is True
        assert pin_ev["merged"].get("pin_id")
        row = svc.storage.list_photo_pins(
            svc.storage.get_presence("companion").world_id, pin_id=pin_ev["merged"]["pin_id"],
            role_id="companion", owned=True,
        )[0]
        assert row.thumb_ref.startswith("./api/photos/image/")
        key = row.thumb_ref.split("/")[-1].split("?")[0]
        assert map_server.scene_art_bridge.get_photo_pin_bytes(key)[0]

        # S2-5: device.context_updated event feeds fused ETA into user_device_sync.py
        await host.emit_event(
            "device.context_updated",
            {
                "observed_at": time.time(),
                "location": {"available": True, "lat": 31.23, "lng": 121.47, "city": "上海", "motion_state": "driving"},
                "travel": {
                    "active": True,
                    "current_phase": "commuting",
                    "mode": "driving",
                    "mode_label": "驾车",
                    "destination": "科技园",
                    "eta_minutes": 14,
                    "progress_pct": 55,
                    "eta_source": "amap_nav",
                },
            },
        )
        live = svc._active_user_live_context()
        assert live is not None
        assert live["travel"]["eta_minutes"] == 14
        assert live["travel"]["destination"] == "科技园"
        assert live["travel"]["progress_pct"] == 55

        # S2-9: UI extension card registered with theme sync
        cards = host.list_ui_cards()
        assert len(cards) == 1
        assert cards[0]["id"] == "map_companion"
        assert cards[0]["supports_theme_sync"] is True

        # S2-10: Hot-uninstall -> 100% clean unregister, zero residuals, instant rollback to Matrix 1!
        assert await bridge.aclose() is True
        assert bridge.is_connected is False
        assert bridge.cep_v1_active is False
        assert host.context_providers == {}
        assert host.event_subscribers == {}
        assert host.gateway_extensions == {}
        assert host.ui_cards == {}
        assert svc._scene_chat_handler is None

        # Host seamlessly back in Matrix 1 state without restart
        after_llm = host.build_llm_request(scope_kind="private")
        assert after_llm["extra_user_content_parts"] == []
        assert after_llm["system_hash"] == baseline_hash
        after_status = host.build_gateway_status()
        assert after_status["capabilities"].get("map", False) is False
        assert host.list_ui_cards() == []
    finally:
        await bridge.aclose()
        await map_server.stop()
        svc.close()


@pytest.mark.asyncio
async def test_standalone_map_plugin_zero_crash_without_companion_host(tmp_path: Path) -> None:
    """Running map_companion standalone (no private_companion installed) must boot & terminate cleanly."""
    with patch.object(plugin_main, "discover_private_companion_api", return_value=None):
        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path):
            plugin = plugin_main.MapCompanionPlugin(
                context=None,
                config={
                    "enabled": True,
                    "enable_standalone_server": False,
                    "enable_companion_bridge": True,
                    "render_tier": "text",
                },
            )
            await plugin.initialize()
            assert plugin.runtime_ready is True
            assert plugin.companion_bridge.is_connected is False
            await plugin.terminate()
            assert plugin.runtime_ready is False
