"""v2.4.0 Living Backend Architecture tests for astrbot_plugin_map_companion.

Covers all 6 v2.4.0 backend deliverables:
1. Lightweight Real-Time SSE Event Stream (GET /api/events/stream) — headers, all 6 events,
   heartbeat pings, bounded queue overflow protection, group-scope privacy, leak-free cleanup.
2. User Avatar Auto-Sync (QQ) & Custom Upload — _conf_schema.json, /api/bootstrap & /api/state,
   GET /api/avatar/user (auto_qq w/ dynamic CompanionBridge snapshot, ETag/304, TTL cache, proxy,
   initials 404 & ?fallback=svg), POST /api/avatar/user (JSON + multipart, 4 MiB cap, magic bytes,
   avatar_updated SSE, SSRF block).
3. Cross-Platform Safe POST /api/ui/open-browser — strict loopback-only check (remote IP, non-loopback
   Host, X-Forwarded-For -> remote_client), zero user URL injection, headless detection.
4. Travel Journal Album API (GET /api/album, DELETE /api/album/{entry_id}, POST /api/album/delete) —
   auto-persistence on scene art generation, newest-first sorting, grouping, album_updated SSE.
5. Smart Neighborhood Tile Prefetch (POST /api/tiles/prefetch) — <= 8 neighbors, rate limit,
   strict Esri/AMap persist_disk=False memory-only compliance, forbidden Google 403 guard.
6. Low-Coupling Memory Companion Capsule Hook (landmark visit + scene art, metadata-only geo_*,
   zero crashes when standalone) & Zero-Token Schedule-Driven Living Routine Engine (sleep/practice/
   study/meal/outing -> rooms/landmarks, manual override cooldown & co-presence/commuting guards).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
from aiohttp.test_utils import AioHTTPTestCase
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.avatar_bridge import (  # noqa: E402
    MAX_USER_AVATAR_UPLOAD_BYTES,
    UserAvatarBridge,
    validate_safe_public_avatar_url,
)
from bridges.companion_bridge import CompanionBridge  # noqa: E402
from memory_fixture import private_target  # noqa: E402
from bridges.memory_bridge import MemoryBridge  # noqa: E402
from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from bridges.web_server import (  # noqa: E402
    MapWebServer,
    is_strict_loopback_request,
    open_local_url_safely,
)
from core.living_routine import LivingRoutineEngine, classify_routine_intent  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.sse_hub import SSEEventHub  # noqa: E402


def _make_png(rgb: tuple[int, int, int] = (64, 148, 224), size: tuple[int, int] = (48, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


def _make_webp(rgb: tuple[int, int, int] = (210, 120, 80), size: tuple[int, int] = (32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="WEBP")
    return buf.getvalue()


async def _read_sse_events(
    resp: aiohttp.ClientResponse,
    *,
    count: int,
    timeout: float = 4.0,
) -> list[dict[str, Any]]:
    """Parse ``count`` SSE frames (events or comments) from an open aiohttp streaming response."""
    frames: list[dict[str, Any]] = []
    cur_event = ""
    cur_id = ""
    cur_data_lines: list[str] = []

    async def _loop() -> None:
        nonlocal cur_event, cur_id, cur_data_lines
        while len(frames) < count:
            raw_line = await resp.content.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith(":"):
                frames.append({"comment": line[1:].strip()})
                continue
            if line == "":
                if cur_event or cur_data_lines:
                    raw_data = "\n".join(cur_data_lines)
                    try:
                        parsed_data = json.loads(raw_data) if raw_data else {}
                    except Exception:
                        parsed_data = raw_data
                    frames.append({"event": cur_event or "message", "id": cur_id, "data": parsed_data})
                    cur_event = ""
                    cur_id = ""
                    cur_data_lines = []
                continue
            if line.startswith("event:"):
                cur_event = line[6:].strip()
            elif line.startswith("id:"):
                cur_id = line[3:].strip()
            elif line.startswith("data:"):
                cur_data_lines.append(line[5:].lstrip(" "))

    await asyncio.wait_for(_loop(), timeout=timeout)
    return frames


class TestV24LivingBackendHttp(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.opened_urls: list[str] = []
        self.opener_behavior: dict[str, Any] = {"mode": "ok"}
        self.fake_snapshot: dict[str, Any] = {
            "connected": True,
            "user_id": "100008888",
            "user_avatar_url": "",
            "active_schedule": "",
            "current_activity": "",
            "sleep_status": "awake",
            "is_sleeping": False,
        }
        self.qq_fetch_calls: list[dict[str, Any]] = []
        self.qq_avatar_bytes = _make_png((55, 130, 210), size=(64, 64))

        async def _fake_http_fetcher(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            self.qq_fetch_calls.append({"url": url, "kwargs": kwargs})
            if self.qq_avatar_bytes:
                return 200, self.qq_avatar_bytes, "image/png"
            return 404, b"", "text/plain"

        def _fake_browser_opener(url: str) -> bool:
            self.opened_urls.append(url)
            if self.opener_behavior["mode"] == "error":
                raise RuntimeError("no display available")
            if self.opener_behavior["mode"] == "false":
                return False
            return True

        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            config={"standalone_port": 18765, "proxy_url": "http://127.0.0.1:17890"},
            offline_weather_only=True,
        )
        self.svc.living_routine.check_interval_seconds = 0.0
        self.user_avatar_bridge = UserAvatarBridge(
            self.svc,
            companion_snapshot_fn=lambda: dict(self.fake_snapshot),
            http_fetcher=_fake_http_fetcher,
            cache_ttl_seconds=3600.0,
        )
        self.art_bridge = SceneArtBridge(self.svc)
        self.svc.attach_hooks(
            user_avatar_info_fn=self.user_avatar_bridge.get_user_avatar_info,
            companion_snapshot_fn=lambda: dict(self.fake_snapshot),
        )
        self.web = MapWebServer(
            self.svc,
            port=18765,
            user_avatar_bridge=self.user_avatar_bridge,
            scene_art_bridge=self.art_bridge,
            sse_heartbeat_seconds=0.15,
            browser_opener=_fake_browser_opener,
        )
        return self.web.app

    async def tearDownAsync(self):
        self.svc.sse_hub.close_all()
        await self.svc.geo_gateway.shutdown_prefetch()
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    # ---------------------------------------- Deliverable 1: SSE Event Stream
    async def test_sse_stream_headers_live_events_heartbeat_and_cleanup(self) -> None:
        self.assertEqual(self.svc.sse_hub.subscriber_count, 0)

        async with self.client.get("/api/events/stream") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.content_type, "text/event-stream")
            self.assertEqual(resp.headers.get("Cache-Control"), "no-cache, no-transform")
            self.assertEqual(resp.headers.get("X-Accel-Buffering"), "no")

            first = await _read_sse_events(resp, count=1)
            self.assertEqual(first[0]["event"], "connected")
            self.assertTrue(first[0]["data"]["ok"])
            self.assertEqual(self.svc.sse_hub.subscriber_count, 1)

            # 1) Trigger presence_updated + mood_updated via presence_action(set_mood)
            r_mood = await self.client.post(
                "/api/presence/action",
                json={"action": "set_mood", "mood": "happy"},
            )
            self.assertEqual(r_mood.status, 200)

            # 2) Trigger avatar_updated via settings update
            r_set = await self.client.post(
                "/api/settings/update",
                json={"user_avatar_mode": "initials"},
            )
            self.assertEqual(r_set.status, 200)

            # 3) Trigger album_updated via record_album_entry
            entry = self.svc.record_album_entry(
                {
                    "world_id": self.svc.resolve_active_context()[1].world_id,
                    "place_id": "p_test",
                    "place_name": "海风长廊",
                    "city": "青岛",
                    "image_url": "./api/scene/art/sample",
                    "caption": "午后晴空",
                    "weather_label": "晴朗 22°C",
                    "mood_label": "开心",
                }
            )
            self.assertTrue(entry["entry_id"])

            # 4) Trigger art_job_updated via submit_art_job
            async def _fake_art() -> dict[str, Any]:
                return {"ok": True, "message": "完成"}

            await self.art_bridge.submit_art_job(
                kind="scene_art",
                world_id=self.svc.resolve_active_context()[1].world_id,
                place_id="p_test",
                wait_for_completion=True,
                coro_factory=_fake_art,
            )

            # 5) Trigger routine_moved via LivingRoutineEngine
            self.svc.living_routine._manual_override_until.clear()
            await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"is_sleeping": True, "sleep_status": "sleeping", "active_schedule": "夜晚休息"},
            )

            # Collect events & verify a heartbeat ping also arrives when idle
            frames = await _read_sse_events(resp, count=9, timeout=4.0)
            event_names = {f.get("event") for f in frames if "event" in f}
            self.assertIn("presence_updated", event_names)
            self.assertIn("mood_updated", event_names)
            self.assertIn("avatar_updated", event_names)
            self.assertIn("album_updated", event_names)
            self.assertIn("art_job_updated", event_names)
            self.assertIn("routine_moved", event_names)

            # Wait briefly for a heartbeat comment ping (configured to 0.15s in test)
            hb_frames = await _read_sse_events(resp, count=1, timeout=2.0)
            self.assertEqual(hb_frames[0].get("comment"), "ping")

        # Give server a tiny tick to process client disconnect and clean up subscriber
        await asyncio.sleep(0.05)
        self.assertEqual(self.svc.sse_hub.subscriber_count, 0)

    async def test_sse_group_scope_filters_private_user_avatar_events(self) -> None:
        async with self.client.get("/api/events/stream?scope=group") as resp:
            init = await _read_sse_events(resp, count=1)
            self.assertEqual(init[0]["data"]["scope"], "group")

            # Private user avatar event MUST be dropped for group scope!
            self.svc.publish_sse_event("avatar_updated", {"target": "user", "user_avatar_url": "./api/avatar/user"})
            # Public mood event MUST still arrive
            self.svc.publish_sse_event("mood_updated", {"mood": "calm", "mood_label": "平静"})

            frames = await _read_sse_events(resp, count=1, timeout=2.0)
            self.assertEqual(frames[0]["event"], "mood_updated")

    # ---------------------------------------- Deliverable 2: User Avatar APIs
    async def test_user_avatar_schema_auto_qq_cache_etag_proxy_and_custom_upload(self) -> None:
        # 1. Verify _conf_schema.json declares user_avatar_mode cleanly
        raw_schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        schema = {}
        for k, v in raw_schema.items():
            if isinstance(v, dict) and v.get("type") == "object" and isinstance(v.get("items"), dict):
                schema.update(v["items"])
            else:
                schema[k] = v
        self.assertIn("user_avatar_mode", schema)
        self.assertEqual(schema["user_avatar_mode"]["default"], "auto_qq")
        self.assertEqual(schema["user_avatar_mode"]["options"], ["auto_qq", "custom", "initials"])

        # 2. Verify /api/bootstrap & /api/state expose user_avatar_mode + user_avatar_url (private vs group)
        boot = (await (await self.client.get("/api/bootstrap")).json())["data"]
        self.assertEqual(boot["config"]["user_avatar_mode"], "auto_qq")
        self.assertEqual(boot["user_avatar_mode"], "auto_qq")
        self.assertIn("/api/avatar/user", boot["user_avatar_url"])

        st_group = (await (await self.client.get("/api/state?scope=group")).json())["data"]
        self.assertEqual(st_group["user_avatar_url"], "")
        self.assertIsNone(st_group["user_avatar"])

        # 3. GET /api/avatar/user dynamically fetches QQ avatar via configured proxy & caches locally
        r1 = await self.client.get("/api/avatar/user")
        self.assertEqual(r1.status, 200)
        self.assertEqual(r1.content_type, "image/png")
        etag1 = r1.headers.get("ETag")
        self.assertTrue(etag1)
        self.assertEqual(len(self.qq_fetch_calls), 1)
        self.assertIn("nk=100008888", self.qq_fetch_calls[0]["url"])
        self.assertEqual(self.qq_fetch_calls[0]["kwargs"].get("proxy_url"), "http://127.0.0.1:17890")

        # Second fetch hits local cache (0 extra network calls) + 304 Not Modified on ETag match!
        r2 = await self.client.get("/api/avatar/user", headers={"If-None-Match": etag1})
        self.assertEqual(r2.status, 304)
        self.assertEqual(len(self.qq_fetch_calls), 1)

        # ?data=1 returns inline data_url for Dashboard iframe bridge
        r_data = await self.client.get("/api/avatar/user?data=1")
        self.assertEqual(r_data.status, 200)
        data_doc = (await r_data.json())["data"]
        self.assertTrue(data_doc["has_image"])
        self.assertTrue(data_doc["data_url"].startswith("data:image/"))

        # 4. Switch to initials mode -> 404 by default, SVG initials with ?fallback=svg
        r_init = await self.client.post("/api/settings/update", json={"user_avatar_mode": "initials"})
        self.assertEqual(r_init.status, 200)
        self.assertEqual((await r_init.json())["data"]["user_avatar_mode"], "initials")
        r_404 = await self.client.get("/api/avatar/user")
        self.assertEqual(r_404.status, 404)
        r_svg = await self.client.get("/api/avatar/user?fallback=svg")
        self.assertEqual(r_svg.status, 200)
        self.assertEqual(r_svg.content_type, "image/svg+xml")
        self.assertIn("你", await r_svg.text())

        # 5. Reject invalid magic bytes (fake PNG / HTML / SVG) on POST /api/avatar/user
        r_bad = await self.client.post(
            "/api/avatar/user",
            json={"base64": base64.b64encode(b"<svg><script>alert(1)</script></svg>").decode("ascii"), "filename": "x.png"},
        )
        self.assertEqual(r_bad.status, 400)

        # 6. Reject oversized > 4 MiB upload cleanly
        oversized = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (MAX_USER_AVATAR_UPLOAD_BYTES + 16))
        r_big = await self.client.post(
            "/api/avatar/user",
            json={"base64": base64.b64encode(oversized).decode("ascii"), "filename": "huge.png"},
        )
        self.assertEqual(r_big.status, 400)

        # 7. Upload valid WebP via JSON -> sets user_avatar_mode="custom" and serves custom bytes
        webp_bytes = _make_webp((190, 110, 75))
        r_up = await self.client.post(
            "/api/avatar/user",
            json={"base64": base64.b64encode(webp_bytes).decode("ascii"), "filename": "me.webp"},
        )
        self.assertEqual(r_up.status, 200)
        up_data = (await r_up.json())["data"]
        self.assertTrue(up_data["ok"])
        self.assertEqual(up_data["user_avatar_mode"], "custom")
        self.assertIn("/api/avatar/user?v=", up_data["user_avatar_url"])

        r_custom = await self.client.get("/api/avatar/user")
        self.assertEqual(r_custom.status, 200)
        self.assertEqual(r_custom.content_type, "image/webp")
        display = await r_custom.read()
        self.assertEqual(display, self.user_avatar_bridge.store.render(webp_bytes).data)
        self.assertEqual(display, base64.b64decode(up_data["data_url"].split(",", 1)[1]))

        # 8. Upload valid PNG via multipart/form-data
        png_bytes = _make_png((30, 180, 120))
        form = aiohttp.FormData()
        form.add_field("file", png_bytes, filename="me2.png", content_type="image/png")
        r_mp = await self.client.post("/api/avatar/user", data=form)
        self.assertEqual(r_mp.status, 200)
        r_mp_get = await self.client.get("/api/avatar/user")
        self.assertEqual(r_mp_get.status, 200)
        self.assertEqual(r_mp_get.content_type, "image/png")

    # ------------------------------- Deliverable 3: Safe Loopback Browser Open
    async def test_open_browser_loopback_only_remote_and_headless_safe(self) -> None:
        # 1a. Unauthenticated remote proxy X-Forwarded-For -> 401 unauthorized, ZERO browser launch!
        r_xff_unauth = await self.client.post(
            "/api/ui/open-browser",
            json={"url": "https://evil.example/"},
            headers={"X-Forwarded-For": "203.0.113.42"},
        )
        self.assertEqual(r_xff_unauth.status, 401)
        self.assertEqual(self.opened_urls, [])

        # 1b. Authenticated remote proxy X-Forwarded-For -> HTTP 200 remote_client, ZERO browser launch!
        auth_hdr = {"Authorization": f"Bearer {self.web.auth_token}"}
        r_xff = await self.client.post(
            "/api/ui/open-browser",
            json={"url": "https://evil.example/"},
            headers={**auth_hdr, "X-Forwarded-For": "203.0.113.42"},
        )
        self.assertEqual(r_xff.status, 200)
        j_xff = await r_xff.json()
        self.assertFalse(j_xff["ok"])
        self.assertFalse(j_xff["opened"])
        self.assertEqual(j_xff["reason"], "remote_client")
        self.assertEqual(j_xff["data"]["reason"], "remote_client")
        self.assertEqual(self.opened_urls, [])

        # 2. Remote LAN / Tailscale Host header -> 401 without token; remote_client with token, ZERO browser launch!
        for remote_host in ("192.168.1.50:18768", "100.64.10.2:18768", "my-phone.ts.net"):
            r_lan_unauth = await self.client.post(
                "/api/ui/open-browser",
                json={},
                headers={"Host": remote_host},
            )
            self.assertEqual(r_lan_unauth.status, 401)
            r_lan = await self.client.post(
                "/api/ui/open-browser",
                json={},
                headers={**auth_hdr, "Host": remote_host},
            )
            self.assertEqual(r_lan.status, 200)
            j_lan = await r_lan.json()
            self.assertEqual(j_lan["reason"], "remote_client")
        self.assertEqual(self.opened_urls, [])

        # Dashboard can outlive the listener. Never use a preferred port in this case.
        from transport.handlers_core import bootstrap
        from transport.http_core import DASHBOARD, NeutralRequest, RouterContext

        req = NeutralRequest(transport=DASHBOARD)
        ctx = RouterContext(self.web)
        state = (await bootstrap(ctx, req)).body["data"]
        self.assertTrue(state["standalone_enabled"])
        self.assertFalse(state["standalone_available"])
        unbound = await self.client.post("/api/ui/open-browser", json={})
        self.assertEqual((await unbound.json())["reason"], "standalone_unavailable")
        self.web.bound_port = self.client.server.port
        state = (await bootstrap(ctx, req)).body["data"]
        self.assertTrue(state["standalone_available"])
        self.assertEqual(state["standalone_port"], self.client.server.port)
        for suffix in ("?scope=group", ""):
            reply = await self.client.post("/api/ui/open-browser" + suffix, json={} if suffix else {"scope": "group"})
            self.assertEqual(reply.status, 403)
        self.assertEqual(self.opened_urls, [])

        # 3. Strict loopback opens ONLY server's own http://127.0.0.1:<port>/ (ignores user URL!)
        r_ok = await self.client.post(
            "/api/ui/open-browser",
            json={"url": "file:///C:/Windows/System32/calc.exe"},
        )
        self.assertEqual(r_ok.status, 200)
        j_ok = await r_ok.json()
        self.assertTrue(j_ok["ok"])
        self.assertTrue(j_ok["opened"])
        self.assertEqual(j_ok["reason"], "opened")
        self.assertEqual(self.opened_urls, [f"http://127.0.0.1:{self.client.server.port}/"])

        # 4. Headless / browser error returns clean reason="headless"
        self.opener_behavior["mode"] = "error"
        r_hl = await self.client.post("/api/ui/open-browser", json={})
        self.assertEqual(r_hl.status, 200)
        j_hl = await r_hl.json()
        self.assertFalse(j_hl["ok"])
        self.assertFalse(j_hl["opened"])
        self.assertEqual(j_hl["reason"], "headless")

    # ------------------------------------ Deliverable 4: Travel Journal Album
    async def test_private_photo_and_scene_bytes_require_a_current_link_before_cache_validation(self) -> None:
        svc = self.svc
        role, world, _, place = svc.resolve_active_context()
        _, other_world, _, _ = svc.resolve_active_context("another_role")
        svc.attach_hooks(memory_target_fn=private_target("window_a"))
        png = _make_png((70, 110, 200), size=(96, 64))
        created = self.art_bridge.save_uploaded_photo_pin(
            raw_bytes=png, filename="test.png", role_id=role, place_id=place.place_id,
        )
        pin = created["pin"]
        photo_url = pin["thumb_ref"].removeprefix(".")
        photo_data = photo_url.replace("/photos/image/", "/photos/data/")
        self.art_bridge._write_image_by_key(self.art_bridge.scene_art_dir, "scene_test", png)
        scene_url = "/api/scene/art/scene_test"
        scene_data = "/api/scene/art-data/scene_test"
        etags = {}
        for url in (photo_url, photo_data, scene_url, scene_data):
            reply = await self.client.get(url)
            assert reply.status == 200, url
            assert "no-store" in reply.headers["Cache-Control"]
            await reply.read()
            etag = reply.headers.get("ETag")
            if etag:
                etags[url] = etag
                hit = await self.client.get(url, headers={"If-None-Match": etag})
                assert hit.status == 304 and "no-store" in hit.headers["Cache-Control"]
            sep = "&" if "?" in url else "?"
            assert (await self.client.get(url + sep + "scope=group")).status in (403, 404)
        assert len(etags) == 2
        wrong_photo = photo_url.split("?")[0] + "?role_id=another_role&world_id=" + other_world.world_id
        assert (await self.client.get(wrong_photo)).status == 404
        for target in (private_target("window_b"), lambda **kw: {}):
            svc.attach_hooks(memory_target_fn=target)
            for url in (photo_url, photo_data, scene_url, scene_data):
                reply = await self.client.get(url, headers={"If-None-Match": etags.get(url, "*")})
                assert reply.status == 404 and "no-store" in reply.headers["Cache-Control"]
        svc.attach_hooks(memory_target_fn=private_target("window_a"))
        result = await self.client.post("/api/photos/delete", json={"pin_id": pin["pin_id"]})
        assert result.status == 200
        assert (await self.client.get(photo_url, headers={"If-None-Match": etags[photo_url]})).status == 404
        assert (await self.client.get(photo_data)).status == 404

    async def test_client_scope_is_stable_only_for_the_same_grant_and_role(self) -> None:
        role, _, _, _ = self.svc.resolve_active_context()
        values = {"authorization_version": "generation-one", "account_id": "synthetic-account", "window_id": "a"}
        self.svc.attach_hooks(memory_target_fn=lambda **kw: {**private_target("first")(**kw), **values})
        first = (await (await self.client.get("/api/bootstrap")).json())["data"]["client_scope"]
        self.assertRegex(first, r"^[a-f0-9]{64}$")
        for expected, params in ((first, {"role_id": role}), ("", {"scope": "group"}), ("", {"role_id": "gone"})):
            ping = await self.client.get("/api/auth/ping", params=params)
            self.assertIn("no-store", ping.headers["Cache-Control"])
            self.assertEqual((await ping.json())["data"]["client_scope"], expected)
        self.assertEqual(first, (await (await self.client.get("/api/state")).json())["data"]["client_scope"])
        self.assertEqual((await self.svc.get_state(scope="group"))["client_scope"], "")
        self.assertNotEqual(self.svc.client_scope("another"), first)
        values["window_id"] = "b"
        self.assertNotEqual(self.svc.client_scope(role), first)
        values.update(window_id="a", authorization_version="generation-two")
        self.assertNotEqual(self.svc.client_scope(role), first)
        values["authorization_version"] = "generation-one"
        self.assertEqual(self.svc.client_scope(role), first)
        self.svc.attach_hooks(memory_target_fn=lambda **kw: {})
        self.assertEqual(self.svc.client_scope(role), "")

    async def test_context_sync_checks_the_confirmed_room_and_never_claims_delivery(self) -> None:
        from types import SimpleNamespace
        rid, world, position, place = self.svc.resolve_active_context()
        calls = []
        self.art_bridge._companion_bridge = SimpleNamespace(
            is_connected=True, sync_cep_v2_external_state=lambda **kw: calls.append(kw) or {"ok": True},
        )
        payload = dict(role_id=rid, world_id=world.world_id, place_id=place.place_id, room_id=position.room_id,
                       request_id="sync-1", note="test context")
        path = "/api/scene/sync-chat"
        for wrong in (dict(world_id="other"), dict(place_id="missing"), dict(room_id="missing"), dict(scope="group")):
            self.assertIn((await self.client.post(path, json={**payload, **wrong})).status, (400, 403))
        self.assertEqual(calls, [])
        first = (await (await self.client.post(path, json=payload)).json())["data"]
        replay = (await (await self.client.post(path, json=payload)).json())["data"]
        self.assertTrue(first["context_synced"])
        self.assertTrue(replay["deduplicated"])
        self.assertFalse(first["delivered"] or replay["history_recorded"])
        self.assertEqual(first["delivery_status"], "not_requested")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["expected_scene"][:3], (rid, world.world_id, place.place_id))

    async def test_user_photo_confirmation_replays_without_a_second_image_or_caption_change(self) -> None:
        role, world, _, place = self.svc.resolve_active_context()
        self.svc.attach_hooks(memory_target_fn=private_target("window_a"))
        payload = {"role_id": role, "world_id": world.world_id, "place_id": place.place_id,
                   "request_id": "upload-once", "scope": "private", "filename": "lamp.png",
                   "base64": base64.b64encode(_make_png((100, 101, 102))).decode(), "caption": "before"}
        directory = self.art_bridge.photo_pins_dir
        initial = set(directory.iterdir())
        with patch.object(self.svc.storage, "add_photo_pin", side_effect=OSError("interrupted")):
            self.assertEqual((await self.client.post("/api/photos/upload", json=payload)).status, 503)
        self.assertEqual(initial, set(directory.iterdir()))
        for bad in (dict(world_id="wrong"), dict(place_id="gone"), dict(scope="group")):
            reply = await self.client.post("/api/photos/upload", json={**payload, **bad})
            self.assertIn(reply.status, (400, 403))
        self.assertEqual(initial, set(directory.iterdir()))

        async def upload():
            reply = await self.client.post("/api/photos/upload", json=payload)
            self.assertEqual(reply.status, 200)
            self.assertIn("no-store", reply.headers["Cache-Control"])
            return (await reply.json())["data"]

        responses = await asyncio.gather(*(upload() for _ in range(6)))
        self.assertEqual(len({r["pin"]["pin_id"] for r in responses}), 1)
        self.assertEqual(sum(r["deduplicated"] for r in responses), 5)
        self.assertEqual(len(set(directory.iterdir()) - initial), 2)
        pin_id = responses[0]["pin"]["pin_id"]
        self.svc.update_photo_pin({"pin_id": pin_id, "caption": "after"})
        self.assertEqual((await upload())["pin"]["caption"], "after")
        changed = await self.client.post("/api/photos/upload", json={**payload, "caption": "overwrite"})
        self.assertEqual(changed.status, 400)
        self.svc.delete_photo_pin(pin_id)
        self.assertEqual((await self.client.post("/api/photos/upload", json=payload)).status, 400)
        link = {key: payload[key] for key in ("world_id", "role_id", "place_id", "scope")}
        link.update(request_id="link-once", thumb_ref="https://example.invalid/image.png")
        results = [await (await self.client.post("/api/photos/pin", json=link)).json() for _ in range(2)]
        self.assertTrue(results[1]["data"]["deduplicated"])
        self.assertEqual(results[0]["data"]["pin"]["pin_id"], results[1]["data"]["pin"]["pin_id"])

    async def test_open_timeout_is_unconfirmed_and_gzip_quality_is_honored(self) -> None:
        import gzip
        import threading
        from transport.http_core import DASHBOARD, STANDALONE, NeutralRequest

        assert not NeutralRequest(transport=STANDALONE).accepts_gzip()
        assert not NeutralRequest(transport=DASHBOARD, headers={"Accept-Encoding": "gzip"}).accepts_gzip()

        release = threading.Event()
        calls = []
        def slow_open(url):
            calls.append(url)
            release.wait(3)
            return True

        self.web._browser_opener = slow_open
        self.web.bound_port = self.client.server.port
        requests = [asyncio.create_task(self.client.post("/api/ui/open-browser")) for _ in range(2)]
        try:
            await asyncio.sleep(0.04)
            assert not any(task.done() for task in requests)
            responses = await asyncio.gather(*requests)
            for response in responses:
                state = await response.json()
                assert not state["opened"] and state["reason"] == "unconfirmed"
            assert len(calls) == 1
        finally:
            release.set()
        # A change of the minute is a legitimate cache miss. Test both phases explicitly.
        import time
        with patch("transport.handlers_core.time", wraps=time) as clock:
            clock.time.return_value = 1_800_000_000
            for path in ("/api/state", "/js/indoor-catalog.js"):
                for header, compressed in (("gzip;q=0,*;q=1", False), ("x-gzip-test", False),
                                           ("gzip; q=0.2, identity;q=1", False), ("gzip;q=1", True), ("*", True)):
                    reply = await self.client.get(path, headers={"Accept-Encoding": header}, auto_decompress=False)
                    body = await reply.read()
                    assert reply.status == 200 and ("gzip" == reply.headers.get("Content-Encoding")) == compressed
                    assert "Accept-Encoding" in reply.headers.get("Vary", "")
                    raw = gzip.decompress(body) if compressed else body
                    if path == "/api/state":
                        assert json.loads(raw)["status"] == "ok"
                    else:
                        assert raw.decode("utf-8")
                    validate = await self.client.get(path, headers={
                        "Accept-Encoding": header, "If-None-Match": reply.headers["ETag"],
                    })
                    assert validate.status == 304
                    assert "Accept-Encoding" in validate.headers.get("Vary", "")

            current = await self.client.get("/api/state")
            clock.time.return_value += 60
            next_minute = await self.client.get("/api/state", headers={"If-None-Match": current.headers["ETag"]})
            self.assertEqual(next_minute.status, 200)

    async def test_slow_ws_closes_and_prompt_subscriber_receives_single_notice(self) -> None:
        from aiohttp import web
        original = web.WebSocketResponse.send_json
        sockets = []

        async def send_one(ws, data, *args, **kwargs):
            if data["type"] == "connected":
                sockets.append(ws)
            if sockets and ws is sockets[0] and data["type"] == "world_updated":
                await asyncio.Event().wait()
            return await original(ws, data, *args, **kwargs)

        with patch.object(web.WebSocketResponse, "send_json", send_one):
            async with self.client.ws_connect("/ws") as slow, self.client.ws_connect("/ws") as quick:
                await slow.receive_json()
                await quick.receive_json()
                await slow.send_str("ping")
                self.assertEqual((await slow.receive_json())["type"], "pong")
                push = asyncio.create_task(self.svc.broadcast_event("world_updated", {"revision": 42}))
                notice = await quick.receive_json(timeout=1.5)
                self.assertEqual(notice["data"]["revision"], 42)
                self.assertFalse(push.done())
                closed = await slow.receive(timeout=5)
                self.assertEqual(closed.type, aiohttp.WSMsgType.CLOSE)
                self.assertEqual(closed.data, 1013)
                await asyncio.wait_for(push, timeout=2)
                self.assertEqual(len(self.svc._ws_subscribers), 1)
                await quick.send_str("ping")
                self.assertEqual((await quick.receive_json())["type"], "pong")

    async def test_ws_and_sse_share_one_event_id_and_resync_the_previous_world(self) -> None:
        svc = self.svc
        rid, world, _, _ = svc.resolve_active_context()
        auth = {"authorization_version": "first"}
        svc.attach_hooks(memory_target_fn=lambda **kw: {**private_target("owner")(**kw), **auth})
        original = dict(role_id=rid, world_id=world.world_id)
        initial = svc.event_filter(**original)
        async with self.client.ws_connect("/ws", params=original) as ws:
            greeting = await ws.receive_json(timeout=3)
            start = greeting["data"]["latest_seq"]
            self.assertEqual(start, svc.sse_hub.latest_seq)
            svc.add_memory({**original, "content": "private note"})
            frame = await ws.receive_json(timeout=3)
            events = svc.poll_sse_events(**original, since_seq=start)["events"]
            self.assertEqual(len(events), 1)
            self.assertEqual(frame["event_id"], events[0]["data"]["event_id"])
            self.assertEqual(frame["seq"], events[0]["seq"])
            self.assertEqual(frame["kind"], events[0]["type"])
            self.assertNotIn("private note", str(frame))
            self.assertNotIn("_window_scope", str(frame))
            result = await svc.switch_world({"role_id": rid, "preset_id": "mobile_ark"})
            resync = await ws.receive_json(timeout=3)
            self.assertEqual(resync["type"], "sync_required")
            self.assertEqual(resync["data"]["reason"], "active_world_changed")
            self.assertEqual(resync["data"]["world_id"], world.world_id)
            self.assertNotIn(result["world"]["world_id"], str(resync))
            auth["authorization_version"] = "second"
            self.assertFalse(initial({"role_id": rid, "world_id": world.world_id}))
            self.assertEqual(svc.poll_sse_events(**original, since_seq=start)["events"], [])

    async def test_private_media_events_replay_and_album_mutations_are_scoped(self) -> None:
        svc = self.svc
        role, world, _, place = svc.resolve_active_context()
        other, other_world, _, _ = svc.resolve_active_context("other_role")
        svc.attach_hooks(memory_target_fn=private_target("owner"))
        accepts = svc.event_filter(role_id=role, world_id=world.world_id)
        marker = "synthetic private text"
        start = svc.sse_hub.latest_seq
        entry = svc.record_album_entry({"world_id": world.world_id, "place_id": place.place_id, "caption": marker})
        pin = svc.pin_photo({"role_id": role, "caption": marker, "artifact_id": "synthetic"})["pin"]
        svc.update_photo_pin({"pin_id": pin["pin_id"], "caption": marker + " edited"})
        svc.publish_sse_event("art_job_updated", {"job": {
            "job_id": "job_one", "role_id": role, "world_id": world.world_id, "result": {"prompt": marker},
        }})
        notices = svc.poll_sse_events(since_seq=start)
        assert notices["count"] == 4
        assert marker not in str(notices) and "_record_owner" not in str(notices)
        assert "job_one" in str(notices) and entry["entry_id"] in str(notices)
        assert not svc.poll_sse_events(since_seq=start, scope="group")["count"]
        assert not svc.poll_sse_events(since_seq=start, role_id=other, world_id=other_world.world_id)["count"]
        assert (await self.client.get("/api/album?scope=group&data=1")).status == 403
        assert (await self.client.get("/api/art/jobs?scope=group&data=1")).status == 403
        wrong = await self.client.post("/api/album/delete", json={"entry_id": entry["entry_id"], "world_id": other_world.world_id})
        assert wrong.status == 404
        svc.attach_hooks(memory_target_fn=private_target("another"))
        assert not svc.poll_sse_events(since_seq=start)["count"]
        assert not svc.sse_hub.replay_frames_with_max_seq(start, accepts=accepts)[0]
        assert (await self.client.delete("/api/album/" + entry["entry_id"])).status == 404
        assert (await (await self.client.get("/api/album")).json())["data"]["total"] == 0
        svc.attach_hooks(memory_target_fn=private_target("owner"))
        right = await self.client.post("/api/album/delete", json={"entry_id": entry["entry_id"], "role_id": role, "world_id": world.world_id})
        assert right.status == 200 and "no-store" in right.headers["Cache-Control"]

    async def test_album_seek_uses_the_selected_window_and_tiebreaks_equal_times(self) -> None:
        svc = self.svc
        role, world, _, place = svc.resolve_active_context()
        svc.attach_hooks(memory_target_fn=private_target("owner"))
        common = {"world_id": world.world_id, "place_id": place.place_id, "created_at": "2025-10-15T12:00:00Z"}
        with svc.storage.transaction():
            for index in range(103):
                svc.storage.add_travel_album_entry({**common, "entry_id": f"image{index}"}, role_id=role)
        path = f"/api/album?role_id={role}&world_id={world.world_id}"
        async def get_page(params):
            response = await self.client.get(path + params)
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            return (await response.json())["data"]

        first = await get_page("&limit=80")
        self.assertEqual(first["total"], 103)
        self.assertEqual(len(first["entries"]), 80)
        svc.storage.add_travel_album_entry({**common, "entry_id": "later"}, role_id=role)
        following = await get_page("&limit=80&cursor=" + first["next_cursor"])
        self.assertEqual(following["next_cursor"], "")
        self.assertEqual([row["entry_id"] for row in first["entries"] + following["entries"]],
                         [f"image{i}" for i in reversed(range(103))])
        self.assertEqual((await get_page("&entry_id=image0"))["entries"], following["entries"][-1:])
        self.assertEqual((await get_page("&entry_id=gone"))["entries"], [])
        self.assertEqual((await get_page("&entry_id="))["entries"], [])
        svc.attach_hooks(memory_target_fn=private_target("another"))
        self.assertEqual((await get_page("&entry_id=image0"))["entries"], [])
        self.assertEqual((await self.client.get(path + "&cursor=" + first["next_cursor"])).status, 400)

    async def test_travel_album_auto_saves_generated_scene_art_and_supports_delete(self) -> None:
        png1 = _make_png((220, 140, 80), size=(96, 64))
        png2 = _make_png((70, 110, 200), size=(96, 64))
        images = [png1, png2]

        async def _fake_invoke_image_backend(*args: Any, **kwargs: Any) -> tuple[bytes, str]:
            return images.pop(0), "test_mock_backend"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_invoke_image_backend):
            res1 = await self.art_bridge.generate_scene_art(force=True, caption="清晨窗边第一缕阳光")
            self.assertTrue(res1["ok"])
            self.assertIn("album_entry", res1)
            await asyncio.sleep(0.02)
            res2 = await self.art_bridge.generate_scene_art(force=True, caption="黄昏海风与晚霞")
            self.assertTrue(res2["ok"])

        # GET /api/album sorted newest-first
        r_list = await self.client.get("/api/album?data=1")
        self.assertEqual(r_list.status, 200)
        album = (await r_list.json())["data"]
        self.assertEqual(album["total"], 2)
        entries = album["entries"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["caption"], "黄昏海风与晚霞")
        self.assertEqual(entries[1]["caption"], "清晨窗边第一缕阳光")
        self.assertTrue(entries[0]["image_url"].startswith("./api/scene/art/"))
        self.assertTrue(entries[0]["data_url"].startswith("data:image/"))
        self.assertTrue(entries[0]["weather_label"])
        self.assertTrue(entries[0]["created_at"])
        self.assertGreaterEqual(len(album["groups"]), 1)

        # DELETE /api/album/{entry_id}
        eid1 = entries[0]["entry_id"]
        r_del = await self.client.delete(f"/api/album/{eid1}")
        self.assertEqual(r_del.status, 200)
        self.assertTrue((await r_del.json())["data"]["deleted"])

        # Deleting again returns 404
        r_del_404 = await self.client.delete(f"/api/album/{eid1}")
        self.assertEqual(r_del_404.status, 404)

        # POST /api/album/delete (Dashboard bridge compatibility)
        eid2 = entries[1]["entry_id"]
        r_del_post = await self.client.post("/api/album/delete", json={"entry_id": eid2})
        self.assertEqual(r_del_post.status, 200)
        self.assertTrue((await r_del_post.json())["data"]["deleted"])

        r_empty = await self.client.get("/api/album")
        self.assertEqual((await r_empty.json())["data"]["total"], 0)

    # ------------------------------ Deliverable 5: Smart Neighborhood Prefetch
    async def test_tile_prefetch_esri_memory_only_cap_rate_limit_and_tos_guard(self) -> None:
        # 1. Forbidden commercial providers MUST return HTTP 403
        for bad_provider in ("google", "google_3d_tiles", "photorealistic", "cesium_mesh", "streetview"):
            r_bad = await self.client.post(
                "/api/tiles/prefetch",
                json={"provider": bad_provider, "z": 5, "x": 10, "y": 10},
            )
            self.assertEqual(r_bad.status, 403, f"Expected 403 for {bad_provider}")

        # 2. Esri & AMap MUST strictly keep persist_disk=False!
        self.assertFalse(self.svc.geo_gateway._should_persist_source_to_disk("esri_satellite"))
        self.assertFalse(self.svc.geo_gateway._should_persist_source_to_disk("esri_dark_gray"))
        self.assertFalse(self.svc.geo_gateway._should_persist_source_to_disk("amap"))
        self.assertFalse(self.svc.geo_gateway._should_persist_source_to_disk("amap_satellite"))

        # 3. Prefetch esri_satellite warms <= 8 neighbors into memory LRU with ZERO disk/SQLite writes!
        fetched_urls: list[str] = []
        fake_tile_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 64

        async def _fake_tile_get(url: str, **kwargs: Any) -> tuple[int, bytes, str]:
            fetched_urls.append(url)
            return 200, fake_tile_jpg, "image/jpeg"

        with patch("core.geo_gateway.http_get_bytes", side_effect=_fake_tile_get):
            r_pf = await self.client.post(
                "/api/tiles/prefetch",
                json={"provider": "esri_satellite", "z": 4, "x": 5, "y": 6},
            )
            self.assertEqual(r_pf.status, 200)
            pf = (await r_pf.json())["data"]
            self.assertTrue(pf["ok"])
            self.assertFalse(pf["rate_limited"])
            self.assertFalse(pf["persist_disk"])
            self.assertEqual(pf["scheduled"], 8)
            # Wait for background warm batch to finish
            if self.svc.geo_gateway._prefetch_tasks:
                await asyncio.gather(*list(self.svc.geo_gateway._prefetch_tasks))

        self.assertEqual(len(fetched_urls), 8)
        # Verify ALL 8 neighbors are now in memory LRU
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)):
            cached = self.svc.geo_gateway.disk_cache.get(f"esri_satellite:4:{5 + dx}:{6 + dy}")
            self.assertIsNotNone(cached)
        # Verify ZERO disk files and ZERO SQLite tile_cache rows written for Esri!
        bin_files = list(self.svc.geo_gateway.disk_cache.cache_dir.rglob("*.bin"))
        self.assertEqual(bin_files, [])
        sql_stats = self.svc.storage.get_tile_cache_stats()
        self.assertEqual(sql_stats["tile_count"], 0)

        # 4. Immediate repeat prefetch hits strict rate limit!
        r_rl = await self.client.post(
            "/api/tiles/prefetch",
            json={"provider": "esri_satellite", "z": 4, "x": 5, "y": 6},
        )
        self.assertEqual(r_rl.status, 200)
        rl_data = (await r_rl.json())["data"]
        self.assertTrue(rl_data["rate_limited"])
        self.assertEqual(rl_data["scheduled"], 0)

    async def test_end_to_end_memory_capsules_on_landmark_visit_and_scene_artwork(self) -> None:
        captured: list[dict[str, Any]] = []

        class _FakeExternalMem:
            def record_capsule(self, **kwargs: Any) -> str:
                captured.append(kwargs)
                return f"cap_{len(captured)}"

        mem_bridge = MemoryBridge(self.svc)
        self.svc.attach_hooks(
            memory_target_fn=private_target(),
            memory_capsule_emitter=lambda **kw: mem_bridge.emit_capsule(
                external_bridge=_FakeExternalMem(), **kw
            )
        )

        # 1. Travel & arrive at an unvisited landmark -> emits landmark_visit capsule
        _, world, presence, _ = self.svc.resolve_active_context()
        places = self.svc.storage.list_places(world.world_id)
        target = next(p for p in places if p.place_id != presence.current_place_id and p.visit_count == 0)
        await self.svc.start_travel({"to_place_id": target.place_id})
        await self.svc.arrive_travel({})

        # 2. Generate scene artwork -> emits scene_artwork capsule
        png = _make_png((100, 160, 220), size=(64, 48))

        async def _fake_img(*args: Any, **kwargs: Any) -> tuple[bytes, str]:
            return png, "mock_art"

        with patch.object(self.art_bridge, "_invoke_image_backend", side_effect=_fake_img):
            art_res = await self.art_bridge.generate_scene_art(force=True, caption="抵达后的第一张明信片")
            self.assertTrue(art_res["ok"])

        kinds = [c["metadata"]["capsule_kind"] for c in captured]
        self.assertIn("landmark_visit", kinds)
        self.assertIn("scene_artwork", kinds)
        for cap in captured:
            self.assertNotIn("tags", cap)
            self.assertTrue(cap["metadata"]["geo_place_id"])
            self.assertTrue(cap["metadata"]["geo_world_id"])

    async def test_live_mood_change_emits_mood_updated_sse_during_routine_tick(self) -> None:
        current_mood = {"mood": "calm", "mood_label": "平静", "mood_summary": "微风轻拂"}
        self.svc.attach_hooks(live_mood_fn=lambda: dict(current_mood))
        # Seed baseline signature
        await self.svc.sync_living_routine(force=True)

        async with self.client.get("/api/events/stream") as resp:
            await _read_sse_events(resp, count=1)  # connected
            current_mood.update(mood="happy", mood_label="开心", mood_summary="收到好消息")
            await self.svc.sync_living_routine(force=True)
            frames = await _read_sse_events(resp, count=1, timeout=2.0)
            self.assertEqual(frames[0]["event"], "mood_updated")
            self.assertEqual(frames[0]["data"]["mood"], "happy")
            self.assertEqual(frames[0]["data"]["mood_label"], "开心")

    async def test_user_avatar_ttl_expiry_and_stale_cache_fallback(self) -> None:
        # Warm initial QQ avatar cache
        r1 = await self.client.get("/api/avatar/user")
        self.assertEqual(r1.status, 200)
        self.assertEqual(len(self.qq_fetch_calls), 1)

        # Expire TTL manually & simulate upstream outage -> graceful stale cache fallback!
        slot = "user-cache-" + self.user_avatar_bridge._source().owner
        meta = self.user_avatar_bridge.store.meta(slot)
        meta["fetched_at"] = 0.0
        self.svc.storage.save_setting("display_image:" + slot, meta)

        self.qq_avatar_bytes = b""  # upstream returns 404
        r2 = await self.client.get("/api/avatar/user")
        self.assertEqual(r2.status, 200)
        self.assertEqual(len(self.qq_fetch_calls), 2)
        self.assertEqual(r2.content_type, "image/png")


class TestV24CapsuleRoutineAndSecurityUnits(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.svc = MapCompanionService(
            plugin_root=ROOT,
            data_dir=self.tmp_dir / "data",
            offline_weather_only=True,
        )
        self.svc.living_routine.check_interval_seconds = 0.0

    def tearDown(self) -> None:
        self.svc.close()
        self._tmp.cleanup()

    def test_loopback_and_ssrf_and_headless_validators(self) -> None:
        self.assertTrue(is_strict_loopback_request("127.0.0.1", "127.0.0.1:18765", {}))
        self.assertTrue(is_strict_loopback_request("127.0.0.1", "localhost:18765", {}))
        self.assertTrue(is_strict_loopback_request("::1", "[::1]:18765", {}))
        self.assertFalse(is_strict_loopback_request("192.168.1.9", "127.0.0.1:18765", {}))
        self.assertFalse(is_strict_loopback_request("100.64.0.2", "100.64.0.2:18765", {}))
        self.assertFalse(is_strict_loopback_request("127.0.0.1", "127.0.0.1:18765", {"X-Forwarded-For": "1.2.3.4"}))
        self.assertFalse(is_strict_loopback_request("127.0.0.1", "example.com", {}))

        # SSRF avatar URL guard blocks private/loopback IPs
        for bad_url in ("http://127.0.0.1/a.png", "http://localhost/a.png", "http://192.168.1.1/a.png", "http://169.254.169.254/latest"):
            with self.assertRaises(ValueError):
                validate_safe_public_avatar_url(bad_url)
        self.assertEqual(
            validate_safe_public_avatar_url("https://q1.qlogo.cn/g?b=qq&nk=100001&s=640"),
            "https://q1.qlogo.cn/g?b=qq&nk=100001&s=640",
        )

        # Headless Linux check without DISPLAY / WAYLAND_DISPLAY
        with patch("bridges.web_server.sys.platform", "linux"), patch.dict("os.environ", {}, clear=True):
            res = open_local_url_safely("http://127.0.0.1:18765/")
            self.assertFalse(res["ok"])
            self.assertFalse(res["opened"])
            self.assertEqual(res["reason"], "headless")

    def test_sse_hub_bounded_queue_overflow_never_blocks(self) -> None:
        hub = SSEEventHub(max_subscribers=4, queue_size=8)
        sub = hub.subscribe(scope_kind="private")
        for i in range(40):
            hub.publish("presence_updated", {"seq": i})
        self.assertEqual(sub.queue.qsize(), 8)
        self.assertTrue(sub.needs_sync)
        # Oldest items dropped, newest item retained!
        items = [sub.queue.get_nowait() for _ in range(8)]
        self.assertIn(b'"seq":39', items[-1])
        hub.unsubscribe(sub)
        self.assertEqual(hub.subscriber_count, 0)

    def test_memory_capsule_hook_standalone_and_connected(self) -> None:
        mem_bridge = MemoryBridge(self.svc)
        _, world, _, place = self.svc.resolve_active_context()

        # 1. Standalone (memory_companion absent): 0 crashes, returns emitted=False
        res_standalone = mem_bridge.emit_capsule(
            role_id=world.role_id,
            world_id=world.world_id,
            place=place,
            event_kind="landmark_visit",
            title="抵达海滨灯塔",
            content="第一次来到这里",
            external_bridge=None,
        )
        self.assertFalse(res_standalone["emitted"])
        self.assertEqual(res_standalone["reason"], "standalone")

        # 2. Connected fake memory_companion bridge: receives metadata.geo_* with ZERO tags pollution!
        captured: list[dict[str, Any]] = []

        class _FakeMemBridge:
            def record_capsule(self, **kwargs: Any) -> str:
                captured.append(kwargs)
                return "cap_1"

        self.svc.attach_hooks(memory_target_fn=private_target())
        res_ok = mem_bridge.emit_capsule(
            role_id=world.role_id,
            world_id=world.world_id,
            place=place,
            event_kind="scene_artwork",
            title="海滨灯塔 · 此刻场景留影",
            content="晴朗微风",
            extra_meta={"album_entry_id": "alb_01"},
            external_bridge=_FakeMemBridge(),
        )
        self.assertTrue(res_ok["emitted"])
        self.assertEqual(len(captured), 1)
        self.assertNotIn("tags", captured[0])
        meta = captured[0]["metadata"]
        self.assertEqual(meta["geo_place_id"], place.place_id)
        self.assertEqual(meta["geo_world_id"], world.world_id)
        self.assertEqual(meta["capsule_kind"], "scene_artwork")
        self.assertEqual(meta["album_entry_id"], "alb_01")

        # 3. Respects enable_companion_bridge=False
        self.svc.config["enable_companion_bridge"] = False
        res_off = mem_bridge.emit_capsule(
            role_id=world.role_id,
            world_id=world.world_id,
            place=place,
            event_kind="landmark_visit",
            title="t",
            content="c",
            external_bridge=_FakeMemBridge(),
        )
        self.assertFalse(res_off["emitted"])
        self.assertEqual(res_off["reason"], "bridge_disabled")

    def test_companion_bridge_snapshot_zero_hardcoded_ids_and_standalone_safe(self) -> None:
        bridge = CompanionBridge(self.svc)
        # Standalone: returns safe empty defaults
        snap_off = bridge.get_companion_snapshot()
        self.assertFalse(snap_off["connected"])
        self.assertEqual(snap_off["user_id"], "")
        self.assertEqual(snap_off["active_schedule"], "")

        # Connected mock host API
        class _FakeHost:
            def get_companion_snapshot(self) -> dict[str, Any]:
                return {
                    "user_id": "200009999",
                    "active_schedule": {"title": "午后书房阅读", "slot_id": "slot_pm1"},
                    "sleep_status": "awake",
                    "mood": {"mood": "warm", "mood_label": "暖意", "mood_summary": "阳光刚好"},
                }

        bridge._host_api = _FakeHost()
        bridge._registration_id = "reg_mock"
        snap_on = bridge.get_companion_snapshot()
        self.assertTrue(snap_on["connected"])
        self.assertEqual(snap_on["user_id"], "200009999")
        self.assertEqual(snap_on["active_schedule"], "午后书房阅读")
        self.assertEqual(snap_on["schedule_slot_id"], "slot_pm1")
        self.assertEqual(snap_on["mood"]["mood_label"], "暖意")

    def test_zero_token_living_routine_maps_schedules_and_respects_manual_override(self) -> None:
        async def _run() -> None:
            # Verify sleep/study/meal/outing intent classification via structured enums (0 LLM calls)
            self.assertEqual(classify_routine_intent({"is_sleeping": True}).category, "bedroom")
            self.assertEqual(classify_routine_intent({"room_category": "music", "active_schedule": "练琴两小时"}).category, "music")
            self.assertEqual(classify_routine_intent({"activity_kind": "reading", "active_schedule": "书房写笔记工作"}).category, "study")
            self.assertEqual(classify_routine_intent({"activity_kind": "meal", "active_schedule": "做晚餐与泡茶"}).category, "kitchen")
            self.assertEqual(classify_routine_intent({"room_category": "outing", "outing_kind": "cafe", "active_schedule": "去咖啡馆散步"}).category, "outing")

            # 1. Sleep schedule -> moves into bedroom
            r_sleep = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"is_sleeping": True, "sleep_status": "sleeping", "schedule_slot_id": "s1"},
            )
            self.assertTrue(r_sleep["moved"])
            self.assertIn("卧", r_sleep["room_name"])

            # 2. Same schedule fingerprint -> idempotent (no duplicate move)
            r_dup = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"is_sleeping": True, "sleep_status": "sleeping", "schedule_slot_id": "s1"},
            )
            self.assertFalse(r_dup["moved"])

            # 3. A schedule alone cannot confirm waking. The same schedule must
            # move into the study once the companion confirms that sleep ended.
            study = {"room_category": "study", "active_schedule": "看书学习写日记", "schedule_slot_id": "s2"}
            unconfirmed = await self.svc.sync_living_routine(force=True, snapshot_override=study)
            self.assertFalse(unconfirmed["moved"])
            self.assertEqual(unconfirmed["status"], "sleeping")
            r_study = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={**study, "is_sleeping": False, "sleep_confirmed": True},
            )
            self.assertTrue(r_study["moved"])
            self.assertIn("书", r_study["room_name"])

            # 4. Meal/tea schedule -> moves into kitchen/dining
            r_meal = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"activity_kind": "meal", "active_schedule": "准备晚餐喝茶", "schedule_slot_id": "s3"},
            )
            self.assertTrue(r_meal["moved"])
            self.assertTrue("厨" in r_meal["room_name"] or "餐" in r_meal["room_name"] or "茶" in r_meal["room_name"])

            # 5. Outing schedule -> moves to matching non-home landmark!
            r_out = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"room_category": "cafe", "active_schedule": "出门去咖啡馆散步", "schedule_slot_id": "s4"},
            )
            self.assertTrue(r_out["moved"])
            self.assertNotEqual(r_out["to_place_id"], r_meal["to_place_id"])

            # 6. Manual user action triggers cooldown -> awake routine MUST NOT override user,
            # while Hard Sleep Lock ALWAYS supersedes manual override!
            await self.svc.presence_action({"action": "observe"})
            r_guarded = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"room_category": "study", "active_schedule": "去书房看书整理笔记", "schedule_slot_id": "s5"},
            )
            self.assertFalse(r_guarded["moved"])
            self.assertEqual(r_guarded["reason"], "no_change_or_guarded")

            r_sleep_override = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"is_sleeping": True, "sleep_status": "sleeping", "schedule_slot_id": "s5_sleep"},
            )
            self.assertTrue(r_sleep_override["moved"])
            self.assertEqual(r_sleep_override["status"], "sleeping")

            # 7. Co-present guard -> even after cooldown clears, awake routine NEVER moves away from user!
            self.svc.living_routine._manual_override_until.clear()
            await self.svc.presence_action({"action": "join"})
            self.svc.living_routine._manual_override_until.clear()
            r_cop = await self.svc.sync_living_routine(
                force=True,
                snapshot_override={"room_category": "kitchen", "active_schedule": "去厨房做饭", "schedule_slot_id": "s6",
                                   "is_sleeping": False, "sleep_confirmed": True},
            )
            self.assertFalse(r_cop["moved"])

        asyncio.run(_run())

    def test_core_modules_have_zero_astrbot_imports(self) -> None:
        for py_file in (ROOT / "core").glob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            self.assertNotIn("import astrbot", content, f"{py_file.name} must not import astrbot")
            self.assertNotIn("from astrbot", content, f"{py_file.name} must not import astrbot")

    def test_plugin_registers_all_v24_dashboard_routes_and_hooks(self) -> None:
        import main as plugin_main

        registered: dict[str, list[str]] = {}

        class _FakeContext:
            def register_web_api(self, path: str, handler: Any, methods: list[str], desc: str) -> None:
                registered[path] = list(methods)

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=str(self.tmp_dir / "plugin_data")):
            plugin = plugin_main.MapCompanionPlugin(context=_FakeContext(), config={})
        try:
            prefix = plugin_main.PAGE_API_PREFIX
            for suffix in (
                "/avatar/user",
                "/avatar/user/data",
                "/album",
                "/album/<entry_id>",
                "/album/delete",
                "/tiles/prefetch",
                "/ui/open-browser",
            ):
                self.assertIn(f"{prefix}{suffix}", registered, f"Missing dashboard route {suffix}")
            self.assertIsNotNone(plugin.service._user_avatar_info_fn)
            self.assertIsNotNone(plugin.service._companion_snapshot_fn)
            self.assertIsNotNone(plugin.service._memory_capsule_emitter)
        finally:
            plugin.service.close()


if __name__ == "__main__":
    unittest.main()
