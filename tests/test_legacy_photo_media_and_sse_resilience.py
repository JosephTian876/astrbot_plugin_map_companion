"""Legacy photo media self-healing, SSE disconnect resilience & UI empty-bar regression suite.

Covers all three live-verified defects:
1. [P1/M1] Legacy ``photo_pins`` idempotent self-healing into ``private_media_files``
   (HTTP 200 on ``/api/photos/image/*`` & ``/api/photos/data/*``, startup backfill,
   ETag/304, window/group isolation, post-delete revocation, and strict anti-traversal
   / symlink / orphan-file rejection).
2. [P2] SSE ``/api/events/stream`` graceful disconnect handling when ``resp.prepare(request)``
   or ``resp.write(...)`` raises ``ClientConnectionResetError`` / ``ConnectionResetError``
   / ``asyncio.CancelledError`` (0 uncaught tracebacks, 0 leaked subscribers).
3. [P3/M3] Settings modal ``#settings-offline-packs-section:empty { display: none; }``
   present in both source CSS and esbuild ``dist/app.css`` with an empty HTML mount node.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, make_mocked_request
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.scene_art_bridge import SceneArtBridge  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from core.storage import MapStorage  # noqa: E402
from core.world_models import PhotoPin, PlaceNode, World  # noqa: E402
from memory_fixture import private_target  # noqa: E402


def _make_png(rgb: tuple[int, int, int] = (72, 136, 210), size: tuple[int, int] = (48, 36)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg(rgb: tuple[int, int, int] = (210, 140, 90), size: tuple[int, int] = (48, 36)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, rgb).save(buf, format="JPEG")
    return buf.getvalue()


class TestLegacyPhotoMediaAndSseResilience(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.svc = MapCompanionService(
            data_dir=self.data_dir,
            config={"enabled": True, "enable_companion_bridge": False, "auto_open_browser": False},
        )
        self.art_bridge = SceneArtBridge(self.svc)
        self.web = MapWebServer(
            self.svc,
            host="127.0.0.1",
            port=0,
            scene_art_bridge=self.art_bridge,
            sse_heartbeat_seconds=1.0,
        )
        return self.web._build_app()

    async def tearDownAsync(self) -> None:
        await self.svc.geo_gateway.shutdown_prefetch()
        await super().tearDownAsync()
        self.svc.close()
        self._tmp.cleanup()

    # ---------------------------------------- [P1 / M1] Legacy photo_pins self-heal
    async def test_legacy_photo_pins_empty_private_media_files_returns_200_and_self_heals(self) -> None:
        role, world, _, place = self.svc.resolve_active_context()
        self.svc.attach_hooks(memory_target_fn=private_target("window_a"))
        owner_a = self.svc.private_owner(role)
        assert owner_a

        private_png = _make_png((40, 120, 200))
        public_jpg = _make_jpeg((220, 140, 70))
        priv_key = "ph_legacy_priv01"
        pub_key = "ph_legacy_pub02"
        (self.art_bridge.photo_pins_dir / f"{priv_key}.png").write_bytes(private_png)
        (self.art_bridge.photo_pins_dir / f"{pub_key}.jpg").write_bytes(public_jpg)

        # Insert pre-private_media_files legacy rows directly into photo_pins (0 rows in private_media_files).
        with self.svc.storage._lock:
            self.svc.storage._conn.execute("DELETE FROM private_media_files")
            self.svc.storage._conn.execute(
                """INSERT INTO photo_pins (
                    owner_key, pin_id, role_id, world_id, place_id, caption, taken_at,
                    thumb_ref, artifact_id, palette_json, visibility, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, '{}')""",
                (
                    owner_a,
                    "pin_legacy_priv01",
                    role,
                    world.world_id,
                    place.place_id,
                    "历史私密照片钉",
                    "2026-10-01T08:00:00Z",
                    f"./api/photos/image/{priv_key}?v=oldhash",
                    f"local:{priv_key}",
                    "private_pair",
                ),
            )
            self.svc.storage._conn.execute(
                """INSERT INTO photo_pins (
                    owner_key, pin_id, role_id, world_id, place_id, caption, taken_at,
                    thumb_ref, artifact_id, palette_json, visibility, capture_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, '{}')""",
                (
                    "",
                    "pin_legacy_pub02",
                    role,
                    world.world_id,
                    place.place_id,
                    "历史公开照片钉",
                    "2026-10-01T08:05:00Z",
                    f"./api/photos/image/{pub_key}",
                    f"local:{pub_key}",
                    "public",
                ),
            )
        assert self.svc.storage.media_file("photo", priv_key) is None
        assert self.svc.storage.media_file("photo", pub_key) is None

        # 1) Cross-window / group access to unhealed legacy private pin MUST stay 404 (no leak, no backfill).
        r_grp_priv = await self.client.get(f"/api/photos/image/{priv_key}?scope=group")
        assert r_grp_priv.status == 404
        assert self.svc.storage.media_file("photo", priv_key) is None

        self.svc.attach_hooks(memory_target_fn=private_target("window_b"))
        r_other_win = await self.client.get(f"/api/photos/image/{priv_key}")
        assert r_other_win.status == 404
        assert self.svc.storage.media_file("photo", priv_key) is None

        # 2) Authorized owner fetches legacy private pin -> 200, bytes match, self-healed into private_media_files.
        self.svc.attach_hooks(memory_target_fn=private_target("window_a"))
        r_img = await self.client.get(f"/api/photos/image/{priv_key}")
        assert r_img.status == 200
        assert await r_img.read() == private_png
        etag = r_img.headers.get("ETag")
        assert etag
        healed_priv = self.svc.storage.media_file("photo", priv_key)
        assert healed_priv is not None
        assert healed_priv["pin_id"] == "pin_legacy_priv01"
        assert healed_priv["digest"] == hashlib.sha256(private_png).hexdigest()

        # Conditional ETag 304 and /api/photos/data/* also return cleanly after self-heal.
        r_304 = await self.client.get(f"/api/photos/image/{priv_key}", headers={"If-None-Match": etag})
        assert r_304.status == 304
        r_data = await self.client.get(f"/api/photos/data/{priv_key}")
        assert r_data.status == 200
        j_data = await r_data.json()
        assert j_data["data"]["photo_key"] == priv_key
        assert str(j_data["data"]["data_url"]).startswith("data:image/")

        # 3) Legacy public pin (even with legacy owner_key='') heals cleanly for both private and group views.
        r_pub_grp = await self.client.get(f"/api/photos/image/{pub_key}?scope=group")
        assert r_pub_grp.status == 200
        assert await r_pub_grp.read() == public_jpg
        healed_pub = self.svc.storage.media_file("photo", pub_key)
        assert healed_pub is not None and healed_pub["pin_id"] == "pin_legacy_pub02"

        # 4) Deleting the healed pin revokes access immediately (404 even while file remains on disk).
        r_del = await self.client.post("/api/photos/delete", json={"pin_id": "pin_legacy_priv01"})
        assert r_del.status == 200
        assert (await self.client.get(f"/api/photos/image/{priv_key}")).status == 404
        assert (await self.client.get(f"/api/photos/data/{priv_key}")).status == 404

    async def test_legacy_photo_pins_traversal_symlink_and_orphan_strictly_blocked(self) -> None:
        role, world, _, place = self.svc.resolve_active_context()
        self.svc.attach_hooks(memory_target_fn=private_target("window_a"))
        owner_a = self.svc.private_owner(role)
        assert owner_a

        # Put a real image OUTSIDE photo_pins/ and an unregistered orphan INSIDE photo_pins/.
        outside_img = self.data_dir / "outside_secret.png"
        outside_img.write_bytes(_make_png((255, 0, 0)))
        orphan_key = "ph_orphan_not_in_db"
        (self.art_bridge.photo_pins_dir / f"{orphan_key}.png").write_bytes(_make_png((0, 255, 0)))

        # Seed malicious traversal rows into photo_pins (none may ever be indexed or served).
        with self.svc.storage._lock:
            for idx, (bad_ref, bad_aid) in enumerate(
                (
                    ("./api/photos/image/../../outside_secret", "local:../../outside_secret"),
                    ("./api/photos/image/ph_valid/../../outside_secret", ""),
                    ("./api/photos/image/..%2Foutside_secret", "local:../outside_secret"),
                    ("./api/photos/image/..\\outside_secret", "local:..\\outside_secret"),
                )
            ):
                self.svc.storage._conn.execute(
                    """INSERT INTO photo_pins (
                        owner_key, pin_id, role_id, world_id, place_id, caption, taken_at,
                        thumb_ref, artifact_id, palette_json, visibility, capture_json
                    ) VALUES (?, ?, ?, ?, ?, 'bad', '2026-10-01T00:00:00Z', ?, ?, '[]', 'public', '{}')""",
                    (owner_a, f"pin_bad_{idx}", role, world.world_id, place.place_id, bad_ref, bad_aid),
                )

        # Startup backfill must ignore all traversal rows and orphan files completely.
        healed = self.svc.storage.backfill_legacy_photo_pin_media(self.art_bridge.photo_pins_dir)
        assert healed == 0
        assert self.svc.storage.media_file("photo", orphan_key) is None

        # HTTP traversal samples & orphan file must ALL be blocked (400/403/404).
        for bad_path in (
            f"/api/photos/image/{orphan_key}",
            f"/api/photos/data/{orphan_key}",
            "/api/photos/image/..%2Foutside_secret",
            "/api/photos/image/..%5Coutside_secret",
            "/api/photos/image/../../world.sqlite3",
            "/api/photos/data/..%2Foutside_secret",
            "/api/photos/image/outside_secret",
        ):
            reply = await self.client.get(bad_path)
            assert reply.status in (400, 403, 404), f"{bad_path} unexpectedly returned {reply.status}"

        # Direct helper calls must enforce strict key & resolve().is_relative_to(...) containment.
        assert self.svc.storage.resolve_legacy_photo_pin_for_media("../outside_secret") is None
        assert self.art_bridge._find_image_by_key(self.art_bridge.photo_pins_dir, "../outside_secret") is None
        with self.assertRaises(ValueError):
            self.art_bridge._safe_file(self.art_bridge.photo_pins_dir, "../outside_secret.png")

        # Symlink inside photo_pins/ pointing elsewhere must be rejected even if registered in photo_pins.
        sym_key = "ph_symlink_attack"
        sym_file = self.art_bridge.photo_pins_dir / f"{sym_key}.png"
        sym_file.write_bytes(_make_png((10, 20, 30)))
        self.svc.storage.add_photo_pin(
            PhotoPin(
                pin_id="pin_symlink_attack",
                role_id=role,
                world_id=world.world_id,
                place_id=place.place_id,
                caption="symlink probe",
                thumb_ref=f"./api/photos/image/{sym_key}",
                artifact_id=f"local:{sym_key}",
                visibility="private_pair",
            )
        )
        orig_is_symlink = Path.is_symlink

        def _fake_is_symlink(p: Path) -> bool:
            if p.name == f"{sym_key}.png":
                return True
            return orig_is_symlink(p)

        with patch.object(Path, "is_symlink", _fake_is_symlink):
            assert self.svc.storage.backfill_legacy_photo_pin_media(self.art_bridge.photo_pins_dir) == 0
            assert (await self.client.get(f"/api/photos/image/{sym_key}")).status == 404
            assert self.svc.storage.media_file("photo", sym_key) is None

    async def test_storage_startup_backfill_heals_legacy_photo_pins_idempotently(self) -> None:
        tmp_data = Path(self._tmp.name) / "legacy_boot"
        photo_dir = tmp_data / "photo_pins"
        photo_dir.mkdir(parents=True, exist_ok=True)
        img_bytes = _make_png((90, 150, 110))
        key = "ph_boot_legacy01"
        (photo_dir / f"{key}.png").write_bytes(img_bytes)

        db_path = tmp_data / "world.sqlite3"
        st1 = MapStorage(db_path)
        try:
            st1.upsert_world(World(world_id="w_boot", role_id="companion", role_name="小伴", name="Boot World"))
            st1.upsert_place(PlaceNode(place_id="p_boot", world_id="w_boot", name="老码头", lat=36.06, lng=120.38))
            st1.add_photo_pin(
                PhotoPin(
                    pin_id="pin_boot_01",
                    role_id="companion",
                    world_id="w_boot",
                    place_id="p_boot",
                    caption="启动前老照片",
                    thumb_ref=f"./api/photos/image/{key}",
                    artifact_id=f"local:{key}",
                    visibility="private_pair",
                )
            )
            with st1._lock:
                st1._conn.execute("DELETE FROM private_media_files")
        finally:
            st1.close()

        # Re-opening MapStorage runs idempotent startup backfill cleanly.
        st2 = MapStorage(db_path)
        try:
            row = st2.media_file("photo", key)
            assert row is not None
            assert row["pin_id"] == "pin_boot_01"
            assert row["digest"] == hashlib.sha256(img_bytes).hexdigest()
            assert st2.authorize_media_file("photo", key, role_id="companion", world_id="w_boot") == row["digest"]
            # Second backfill run is a no-op (0 rows inserted).
            assert st2.backfill_legacy_photo_pin_media(photo_dir) == 0
        finally:
            st2.close()

        with contextlib.closing(sqlite3.connect(str(db_path))) as chk:
            cnt = chk.execute("SELECT COUNT(*) FROM private_media_files WHERE kind='photo' AND media_key=?", (key,)).fetchone()[0]
            assert cnt == 1

    # ---------------------------------------- [P2] SSE resp.prepare disconnect
    async def test_sse_prepare_client_connection_reset_returns_gracefully_with_zero_leaks(self) -> None:
        reset_cls = getattr(aiohttp, "ClientConnectionResetError", ConnectionResetError)
        assert self.svc.sse_hub.subscriber_count == 0

        for exc_factory in (
            lambda: reset_cls("Cannot write to closing transport"),
            lambda: ConnectionResetError("peer reset during prepare"),
            lambda: asyncio.CancelledError(),
        ):
            write_eof_called = False

            async def _failing_prepare(self_resp, request):
                raise exc_factory()

            async def _track_eof(self_resp):
                nonlocal write_eof_called
                write_eof_called = True

            req = make_mocked_request("GET", "/api/events/stream?scope=private")
            with (
                patch.object(web.StreamResponse, "prepare", _failing_prepare),
                patch.object(web.StreamResponse, "write_eof", _track_eof),
            ):
                resp = await self.web._handle_events_stream(req)
            assert isinstance(resp, web.StreamResponse)
            assert not write_eof_called, "write_eof must not run when prepare() failed"
            assert self.svc.sse_hub.subscriber_count == 0

    async def test_sse_write_client_connection_reset_unsubscribes_subscriber(self) -> None:
        reset_cls = getattr(aiohttp, "ClientConnectionResetError", ConnectionResetError)
        assert self.svc.sse_hub.subscriber_count == 0

        async def _ok_prepare(self_resp, request):
            return None

        async def _failing_write(self_resp, data):
            raise reset_cls("Cannot write to closing transport")

        async def _ok_eof(self_resp):
            return None

        req = make_mocked_request("GET", "/api/events/stream?scope=private")
        with (
            patch.object(web.StreamResponse, "prepare", _ok_prepare),
            patch.object(web.StreamResponse, "write", _failing_write),
            patch.object(web.StreamResponse, "write_eof", _ok_eof),
        ):
            resp = await self.web._handle_events_stream(req)
        assert isinstance(resp, web.StreamResponse)
        assert self.svc.sse_hub.subscriber_count == 0

    async def test_sse_http_endpoint_prepare_reset_logs_zero_aiohttp_exceptions(self) -> None:
        from aiohttp.web_protocol import RequestHandler

        reset_cls = getattr(aiohttp, "ClientConnectionResetError", ConnectionResetError)
        orig_prepare = web.StreamResponse.prepare
        logged_errors: list[tuple] = []

        async def _reset_on_sse_prepare(self_resp, request):
            if request.path == "/api/events/stream":
                raise reset_cls("Cannot write to closing transport")
            return await orig_prepare(self_resp, request)

        def _capture_log_exception(self_proto, *args, **kwargs):
            logged_errors.append((args, kwargs))

        with (
            patch.object(web.StreamResponse, "prepare", _reset_on_sse_prepare),
            patch.object(RequestHandler, "log_exception", _capture_log_exception),
        ):
            try:
                async with self.client.get("/api/events/stream?scope=private") as r:
                    await r.read()
            except aiohttp.ClientError:
                pass
        assert logged_errors == [], f"Unexpected aiohttp server exceptions: {logged_errors}"
        assert self.svc.sse_hub.subscriber_count == 0

    # ---------------------------------------- [P3 / M3] Settings blank bar CSS
    async def test_settings_offline_packs_section_empty_css_in_source_and_dist(self) -> None:
        page_dir = ROOT / "pages" / "陪伴地图"
        settings_markup = (page_dir / "js" / "lazy-settings-markup.js").read_text(encoding="utf-8").replace('\\"', '"')
        layout_css = (page_dir / "styles" / "layout.css").read_text(encoding="utf-8")
        dist_css = (page_dir / "dist" / "app.css").read_text(encoding="utf-8")

        assert '<div class="mc-fuse-card" id="settings-offline-packs-section"></div>' in settings_markup
        assert "#settings-offline-packs-section:empty" in layout_css
        assert "#settings-offline-packs-section:empty{display:none}" in dist_css
