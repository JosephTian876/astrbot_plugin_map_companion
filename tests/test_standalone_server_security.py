"""Security regression suite for MapWebServer standalone authentication, loopback cookie, CORS, and PNA."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.web_server import (  # noqa: E402
    AUTH_COOKIE_NAME,
    AUTH_TOKEN_FILENAME,
    MapWebServer,
    is_loopback_origin,
    load_or_create_auth_token,
    normalize_origin,
)
from core.map_service import MapCompanionService  # noqa: E402


def test_per_install_auth_token_persists_across_restarts(tmp_path: Path) -> None:
    tok1 = load_or_create_auth_token(tmp_path)
    assert len(tok1) >= 32
    token_file = tmp_path / AUTH_TOKEN_FILENAME
    assert token_file.is_file()
    assert token_file.read_text(encoding="utf-8").strip() == tok1

    tok2 = load_or_create_auth_token(tmp_path)
    assert tok2 == tok1

    explicit = load_or_create_auth_token(tmp_path, configured_token="custom-configured-token-value")
    assert explicit == "custom-configured-token-value"


def test_origin_normalization_and_loopback_classification() -> None:
    assert normalize_origin("http://127.0.0.1:6185/") == "http://127.0.0.1:6185"
    assert normalize_origin("https://Dash.Example.com:443/app") == "https://dash.example.com"
    assert normalize_origin("null") == ""
    assert normalize_origin("javascript:alert(1)") == ""

    assert is_loopback_origin("http://127.0.0.1:6185") is True
    assert is_loopback_origin("http://localhost:18768") is True
    assert is_loopback_origin("http://[::1]:6185") is True
    assert is_loopback_origin("https://evil.example.com") is False
    assert is_loopback_origin("http://192.168.1.20:18768") is False


@pytest.mark.asyncio
async def test_loopback_auto_cookie_bootstrap_and_cross_site_isolation() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        data_dir = Path(td)
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=data_dir,
            offline_weather_only=True,
            config={"companion_dashboard_url": "https://dashboard.example.net/cottage"},
        )
        server = MapWebServer(svc, host="127.0.0.1", port=18768)
        try:
            async with TestClient(TestServer(server.app)) as client:
                # 1. Local user visits / -> seamless HttpOnly SameSite=Strict cookie bootstrap (zero password prompt)
                r_index = await client.get("/")
                assert r_index.status == 200
                cookie = r_index.cookies.get(AUTH_COOKIE_NAME)
                assert cookie is not None
                assert cookie.value == server.auth_token
                assert cookie["httponly"]
                assert cookie["samesite"] == "Strict"

                # Subsequent same-origin API call works smoothly with cookie
                r_boot = await client.get("/api/bootstrap")
                assert r_boot.status == 200
                assert r_boot.headers.get("Access-Control-Allow-Origin") != "*"

                # 2. Third-party website attempting to read/write 127.0.0.1 APIs is blocked (403)
                evil_origin = "https://evil.example.com"
                r_opt_evil = await client.options(
                    "/api/bootstrap",
                    headers={
                        "Origin": evil_origin,
                        "Access-Control-Request-Private-Network": "true",
                    },
                )
                assert r_opt_evil.status == 403
                assert r_opt_evil.headers.get("Access-Control-Allow-Origin") is None
                assert r_opt_evil.headers.get("Access-Control-Allow-Private-Network") is None

                r_get_evil = await client.get("/api/bootstrap", headers={"Origin": evil_origin})
                assert r_get_evil.status == 403
                assert r_get_evil.headers.get("Access-Control-Allow-Origin") is None

                r_post_evil = await client.post(
                    "/api/presence/action",
                    json={"action": "join"},
                    headers={"Origin": evil_origin, "Sec-Fetch-Site": "cross-site"},
                )
                assert r_post_evil.status == 403

                r_sec_fetch = await client.get(
                    "/api/bootstrap",
                    headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"},
                )
                assert r_sec_fetch.status == 403

                r_ref_evil = await client.get(
                    "/api/bootstrap",
                    headers={"Referer": "https://evil.example.com/attack.html"},
                )
                assert r_ref_evil.status == 403

                r_sse_evil = await client.get("/api/events/stream", headers={"Origin": evil_origin})
                assert r_sse_evil.status == 403
                assert r_sse_evil.headers.get("Access-Control-Allow-Origin") is None

                # Opaque sandbox Origin: null MUST remain strictly untrusted (prevents sandboxed-iframe localhost bypass)
                r_opt_null = await client.options("/health", headers={"Origin": "null"})
                assert r_opt_null.status == 403
                assert r_opt_null.headers.get("Access-Control-Allow-Origin") is None
                r_health_null = await client.get("/health", headers={"Origin": "null"})
                assert r_health_null.status == 200
                assert r_health_null.headers.get("Access-Control-Allow-Origin") is None
                r_api_null = await client.get("/api/bootstrap", headers={"Origin": "null"})
                assert r_api_null.status == 403
                assert r_api_null.headers.get("Access-Control-Allow-Origin") is None

                # 3. Configured Dashboard origin & loopback Dashboard origin are allowlisted (incl. Sec-Fetch-Site: cross-site); PNA ONLY on /health
                dash_origin = "https://dashboard.example.net"
                r_opt_dash = await client.options(
                    "/api/bootstrap",
                    headers={"Origin": dash_origin, "Access-Control-Request-Private-Network": "true"},
                )
                assert r_opt_dash.status == 204
                assert r_opt_dash.headers.get("Access-Control-Allow-Origin") == dash_origin
                assert "Origin" in (r_opt_dash.headers.get("Vary") or "")
                assert r_opt_dash.headers.get("Access-Control-Allow-Private-Network") is None

                # Real browser GET /api/bootstrap from localhost:6185 & configured Dashboard carries Sec-Fetch-Site: cross-site
                for allowed_dash_origin in ("http://localhost:6185", dash_origin):
                    r_dash_get = await client.get(
                        "/api/bootstrap",
                        headers={"Origin": allowed_dash_origin, "Sec-Fetch-Site": "cross-site"},
                    )
                    assert r_dash_get.status == 200
                    assert r_dash_get.headers.get("Access-Control-Allow-Origin") == allowed_dash_origin

                # Embedded iframe subresource under localhost:6185 carries Sec-Fetch-Site: cross-site + Referer: http://127.0.0.1:18768/
                r_iframe_js = await client.get(
                    "/js/app.js",
                    headers={"Sec-Fetch-Site": "cross-site", "Referer": "http://127.0.0.1:18768/"},
                )
                assert r_iframe_js.status == 200
                r_iframe_api = await client.get(
                    "/api/bootstrap",
                    headers={"Sec-Fetch-Site": "cross-site", "Referer": "http://127.0.0.1:18768/"},
                )
                assert r_iframe_api.status == 200

                # Evil Referer with Sec-Fetch-Site: cross-site STILL rejected (403)
                r_evil_ref_sfs = await client.get(
                    "/api/bootstrap",
                    headers={"Sec-Fetch-Site": "cross-site", "Referer": "https://evil.example.com/"},
                )
                assert r_evil_ref_sfs.status == 403

                for health_path in ("/health", "/api/health"):
                    r_h_opt = await client.options(
                        health_path,
                        headers={"Origin": dash_origin, "Access-Control-Request-Private-Network": "true"},
                    )
                    assert r_h_opt.status == 204
                    assert r_h_opt.headers.get("Access-Control-Allow-Origin") == dash_origin
                    assert r_h_opt.headers.get("Access-Control-Allow-Private-Network") == "true"

                # 4. Explicit wrong Bearer token rejected even on loopback
                r_bad_tok = await client.get(
                    "/api/bootstrap",
                    headers={"Authorization": "Bearer wrong-token-value"},
                )
                assert r_bad_tok.status == 401
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_remote_lan_and_tunnel_require_token_with_cookie_and_bearer_support() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=Path(td),
            offline_weather_only=True,
        )
        server = MapWebServer(svc, host="0.0.0.0", port=18768)
        try:
            async with TestClient(TestServer(server.app)) as client:
                # Simulate Cloudflare Tunnel / reverse-proxied request
                tunnel_hdrs = {
                    "Host": "cozy-map.trycloudflare.com",
                    "CF-Connecting-IP": "198.51.100.24",
                    "X-Forwarded-Proto": "https",
                }
                # /health stays open for liveness checks
                r_health = await client.get("/health", headers=tunnel_hdrs)
                assert r_health.status == 200

                # Unauthenticated remote requests to / and /api/* and /ws are rejected with 401
                assert (await client.get("/", headers=tunnel_hdrs)).status == 401
                assert (await client.get("/api/bootstrap", headers=tunnel_hdrs)).status == 401
                assert (await client.get("/api/events/stream", headers=tunnel_hdrs)).status == 401

                # LAN Host header without token is also rejected with 401
                lan_hdrs = {"Host": "192.168.1.50:18768"}
                assert (await client.get("/api/bootstrap", headers=lan_hdrs)).status == 401

                # Valid Authorization: Bearer succeeds on remote LAN & tunnel
                r_bearer = await client.get(
                    "/api/bootstrap",
                    headers={**tunnel_hdrs, "Authorization": f"Bearer {server.auth_token}"},
                )
                assert r_bearer.status == 200

                # Valid ?token= on / sets Secure HttpOnly cookie over HTTPS tunnel and unlocks subsequent requests
                r_query = await client.get(f"/?token={server.auth_token}", headers=tunnel_hdrs)
                assert r_query.status == 200
                sess_cookie = r_query.cookies.get(AUTH_COOKIE_NAME)
                assert sess_cookie is not None
                assert sess_cookie.value == server.auth_token
                assert sess_cookie["httponly"]
                assert sess_cookie["secure"]

                r_cookie_api = await client.get(
                    "/api/bootstrap",
                    headers={**tunnel_hdrs, "Cookie": f"{AUTH_COOKIE_NAME}={server.auth_token}"},
                )
                assert r_cookie_api.status == 200

                # SSE on allowed tunnel origin does NOT send wildcard *
                r_sse_ok = await client.get(
                    "/api/events/stream",
                    headers={
                        **tunnel_hdrs,
                        "Origin": "https://cozy-map.trycloudflare.com",
                        "Authorization": f"Bearer {server.auth_token}",
                    },
                )
                try:
                    assert r_sse_ok.status == 200
                    assert r_sse_ok.headers.get("Access-Control-Allow-Origin") == "https://cozy-map.trycloudflare.com"
                    assert r_sse_ok.headers.get("Access-Control-Allow-Private-Network") is None
                finally:
                    r_sse_ok.close()
        finally:
            svc.close()
