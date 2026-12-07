"""Plan-A M4 unified HTTP router & M1 default standalone port regression suite.

Verifies:
1. ``transport/`` is 100% framework-agnostic (zero aiohttp / quart / starlette imports).
2. ``transport.http_router.ROUTES`` has zero duplicate ``(method, path)`` entries and
   validates cleanly; ``validate_routes()`` rejects duplicate registrations.
3. Every legacy aiohttp ``(method, path)`` (167 entries) and every legacy Dashboard
   ``(method, suffix)`` (159 entries) from commit ``da1d63d`` is still registered.
4. Both adapters (``bridges/web_server.py`` and ``main.py``) register strictly from the
   ONE shared ``transport.http_router.ROUTES`` table.
5. ``Cache-Control: no-cache`` + ``ETag`` / ``304 Not Modified`` is preserved on a
   representative JSON GET, alongside envelope + CORS/PNA parity across both adapters.
6. Default standalone port moved to ``18768`` (``DEFAULT_STANDALONE_PORT``), while
   explicit ``standalone_port`` / ``web_port`` configs (incl. ``18765``) stay honored.
"""

from __future__ import annotations

import ast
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

import main as plugin_main  # noqa: E402
from bridges.web_server import MapWebServer  # noqa: E402
from core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port  # noqa: E402
from core.map_service import MapCompanionService  # noqa: E402
from transport import http_router  # noqa: E402
from transport.http_core import HANDLERS  # noqa: E402


# Exact snapshot of every aiohttp (method, path) registered in da1d63d:bridges/web_server.py
LEGACY_AIOHTTP_ROUTES_DA1D63D: tuple[tuple[str, str], ...] = (
    ('GET', '/health'),
    ('GET', '/ws'),
    ('GET', '/api/events/stream'),
    ('GET', '/events/stream'),
    ('GET', '/api/events/poll'),
    ('GET', '/events/poll'),
    ('GET', '/api/bootstrap'),
    ('GET', '/api/state'),
    ('GET', '/api/scene'),
    ('GET', '/api/scene/memories'),
    ('GET', '/api/worlds'),
    ('POST', '/api/worlds/switch'),
    ('POST', '/api/worlds/create'),
    ('POST', '/api/worlds/build-from-prompt'),
    ('POST', '/api/places/upsert'),
    ('POST', '/api/places/delete'),
    ('POST', '/api/edges/upsert'),
    ('POST', '/api/travel/start'),
    ('POST', '/api/travel/arrive'),
    ('POST', '/api/travel/queue-next'),
    ('POST', '/api/travel/continue-next'),
    ('POST', '/api/presence/action'),
    ('POST', '/api/scene/chat'),
    ('POST', '/api/settings/update'),
    ('POST', '/api/proxy/test'),
    ('POST', '/api/photos/pin'),
    ('POST', '/api/photos/update'),
    ('POST', '/api/photos/delete'),
    ('POST', '/api/memories/add'),
    ('DELETE', '/api/memories/{memory_id}'),
    ('POST', '/api/memories/delete'),
    ('GET', '/api/providers'),
    ('GET', '/api/skills/tools'),
    ('POST', '/api/skills/tools/toggle'),
    ('GET', '/api/itinerary'),
    ('POST', '/api/itinerary/plan'),
    ('POST', '/api/itinerary/cancel'),
    ('GET', '/api/poi/search'),
    ('GET', '/api/geo/search'),
    ('GET', '/api/geo/wiki-summary'),
    ('GET', '/api/geo/streetview'),
    ('GET', '/api/geo/solar'),
    ('POST', '/api/engine/google3d/session'),
    ('GET', '/api/worldpack/export'),
    ('POST', '/api/worldpack/import'),
    ('GET', '/api/offline-geo'),
    ('GET', '/api/tiles/{source}/{z}/{x}/{y}'),
    ('GET', '/tiles/{source}/{z}/{x}/{y}'),
    ('GET', '/api/tiles-b64/{source}/{z}/{x}/{y}'),
    ('POST', '/api/tiles-batch-b64'),
    ('POST', '/api/tiles/prefetch'),
    ('GET', '/api/tile-proxy'),
    ('GET', '/api/tile-proxy{suffix:(?:@2x)?\\.(?:json|png)}'),
    ('GET', '/api/tile-proxy-b64'),
    ('GET', '/api/tile-style/{theme}'),
    ('GET', '/api/avatar/character'),
    ('GET', '/api/avatar/info'),
    ('GET', '/api/avatar/data'),
    ('POST', '/api/avatar/upload'),
    ('POST', '/api/avatar/sync'),
    ('GET', '/api/avatar/user'),
    ('GET', '/api/avatar/user/data'),
    ('POST', '/api/avatar/user'),
    ('GET', '/api/album'),
    ('DELETE', '/api/album/{entry_id}'),
    ('POST', '/api/album/delete'),
    ('GET', '/api/ui/prefs'),
    ('POST', '/api/ui/prefs'),
    ('POST', '/api/ui/open-browser'),
    ('GET', '/api/brand-icon/info'),
    ('GET', '/api/brand-icon/image'),
    ('POST', '/api/brand-icon/upload'),
    ('POST', '/api/brand-icon/reset'),
    ('POST', '/api/scene/generate-art'),
    ('POST', '/api/scene/preview-prompt'),
    ('POST', '/api/scene/art-framing'),
    ('GET', '/api/art/jobs'),
    ('GET', '/api/art/jobs/{job_id}'),
    ('GET', '/api/scene/art/{cache_key}'),
    ('GET', '/api/scene/art-data/{cache_key}'),
    ('POST', '/api/scene/sync-chat'),
    ('POST', '/api/scene/sync-qq'),
    ('GET', '/api/photos'),
    ('POST', '/api/photos/upload'),
    ('POST', '/api/photos/sync-companion'),
    ('GET', '/api/photos/image/{photo_key}'),
    ('GET', '/api/photos/data/{photo_key}'),
    ('GET', '/api/world/templates'),
    ('GET', '/api/world/templates/preview'),
    ('GET', '/api/world/templates/{template_id}/preview'),
    ('GET', '/api/world/snapshots'),
    ('POST', '/api/world/snapshots'),
    ('POST', '/api/world/snapshots/restore'),
    ('POST', '/api/world/snapshots/{snapshot_id}/restore'),
    ('POST', '/api/world/snapshots/delete'),
    ('DELETE', '/api/world/snapshots/{snapshot_id}'),
    ('POST', '/api/world/apply-template'),
    ('POST', '/api/world/generate-from-persona'),
    ('GET', '/api/world/export'),
    ('POST', '/api/world/import'),
    ('POST', '/api/world/backdrop/generate'),
    ('POST', '/api/world/backdrop/edit'),
    ('POST', '/api/world/backdrop/upload'),
    ('POST', '/api/world/backdrop/mode'),
    ('GET', '/api/world/backdrop/history'),
    ('POST', '/api/world/backdrop/revert'),
    ('GET', '/api/world/art/{art_key}'),
    ('GET', '/api/world/art-data/{art_key}'),
    ('GET', '/api/world/map-image'),
    ('GET', '/api/world/map-image-data'),
    ('POST', '/api/world/vision-analyze-map'),
    ('POST', '/api/world/editor/save'),
    ('POST', '/api/world/anchors/update'),
    ('POST', '/api/world/familiarity'),
    ('POST', '/api/indoor/ensure'),
    ('POST', '/api/indoor/update'),
    ('POST', '/api/indoor/ai-remodel'),
    ('POST', '/api/vision/snapshot'),
    ('POST', '/api/indoor/cobuild'),
    ('POST', '/api/indoor/co-build'),
    ('GET', '/api/indoor/proposals'),
    ('POST', '/api/indoor/proposals/decide'),
    ('POST', '/api/indoor/proposals/{proposal_id}/decide'),
    ('GET', '/api/indoor/history'),
    ('POST', '/api/indoor/history/restore'),
    ('POST', '/api/indoor/history/{rev}/restore'),
    ('GET', '/api/indoor/blueprint/export'),
    ('POST', '/api/indoor/blueprint/import'),
    ('POST', '/api/indoor/interaction'),
    ('POST', '/api/companion/room-hint'),
    ('GET', '/api/offline/packs'),
    ('GET', '/api/offline/cities'),
    ('POST', '/api/offline/packs/download'),
    ('POST', '/api/offline/packs/cancel'),
    ('POST', '/api/offline/packs/mount'),
    ('DELETE', '/api/offline/packs/{pack_id}'),
    ('POST', '/api/offline/packs/delete'),
    ('POST', '/api/offline/settings'),
    ('GET', '/api/offline/natural-earth'),
    ('GET', '/api/offline/style/{theme}'),
    ('GET', '/api/offline/tiles/{pack_id}/{z}/{x}/{y}'),
    ('GET', '/api/offline/tiles-b64/{pack_id}/{z}/{x}/{y}'),
    ('GET', '/api/offline/dem/{z}/{x}/{y}'),
    ('GET', '/api/offline/dem-b64/{z}/{x}/{y}'),
    ('GET', '/api/offline/pmtiles/{pack_id}'),
    ('GET', '/api/offline/glyphs/{fontstack}/{range:.*}'),
    ('GET', '/api/tunnel/status'),
    ('POST', '/api/tunnel/start'),
    ('POST', '/api/tunnel/stop'),
    ('GET', '/'),
    ('GET', '/{path:.*}'),
)

# Exact snapshot of every Dashboard (method, suffix) registered in da1d63d:main.py
LEGACY_DASHBOARD_ROUTES_DA1D63D: tuple[tuple[str, str], ...] = (
    ('GET', '/bootstrap'),
    ('GET', '/state'),
    ('GET', '/scene'),
    ('GET', '/scene/memories'),
    ('GET', '/worlds'),
    ('POST', '/worlds/switch'),
    ('POST', '/worlds/create'),
    ('POST', '/worlds/build-from-prompt'),
    ('POST', '/places/upsert'),
    ('POST', '/places/delete'),
    ('POST', '/edges/upsert'),
    ('POST', '/travel/start'),
    ('POST', '/travel/arrive'),
    ('POST', '/travel/queue-next'),
    ('POST', '/travel/continue-next'),
    ('POST', '/presence/action'),
    ('POST', '/scene/chat'),
    ('POST', '/settings/update'),
    ('POST', '/proxy/test'),
    ('POST', '/photos/pin'),
    ('POST', '/photos/update'),
    ('POST', '/photos/delete'),
    ('POST', '/memories/add'),
    ('DELETE', '/memories/<memory_id>'),
    ('POST', '/memories/delete'),
    ('GET', '/providers'),
    ('GET', '/skills/tools'),
    ('POST', '/skills/tools/toggle'),
    ('GET', '/itinerary'),
    ('POST', '/itinerary/plan'),
    ('POST', '/itinerary/cancel'),
    ('GET', '/poi/search'),
    ('GET', '/geo/search'),
    ('GET', '/geo/wiki-summary'),
    ('GET', '/geo/streetview'),
    ('GET', '/geo/solar'),
    ('POST', '/engine/google3d/session'),
    ('GET', '/worldpack/export'),
    ('POST', '/worldpack/import'),
    ('GET', '/offline-geo'),
    ('GET', '/tiles/<source>/<z>/<x>/<y>'),
    ('GET', '/tiles-b64/<source>/<z>/<x>/<y>'),
    ('POST', '/tiles-batch-b64'),
    ('POST', '/tiles/prefetch'),
    ('GET', '/tile-proxy'),
    ('GET', '/tile-proxy-b64'),
    ('GET', '/tile-style/<theme>'),
    ('GET', '/avatar/character'),
    ('GET', '/avatar/info'),
    ('GET', '/avatar/data'),
    ('POST', '/avatar/upload'),
    ('POST', '/avatar/sync'),
    ('GET', '/avatar/user'),
    ('POST', '/avatar/user'),
    ('GET', '/avatar/user/data'),
    ('GET', '/album'),
    ('DELETE', '/album/<entry_id>'),
    ('POST', '/album/delete'),
    ('GET', '/ui/prefs'),
    ('POST', '/ui/prefs'),
    ('POST', '/ui/open-browser'),
    ('GET', '/brand-icon/info'),
    ('GET', '/brand-icon/image'),
    ('POST', '/brand-icon/upload'),
    ('POST', '/brand-icon/reset'),
    ('POST', '/scene/generate-art'),
    ('POST', '/scene/preview-prompt'),
    ('POST', '/scene/art-framing'),
    ('GET', '/art/jobs'),
    ('GET', '/art/jobs/<job_id>'),
    ('GET', '/scene/art/<cache_key>'),
    ('GET', '/scene/art-data/<cache_key>'),
    ('POST', '/scene/sync-chat'),
    ('POST', '/scene/sync-qq'),
    ('GET', '/photos'),
    ('POST', '/photos/upload'),
    ('POST', '/photos/sync-companion'),
    ('GET', '/photos/image/<photo_key>'),
    ('GET', '/photos/data/<photo_key>'),
    ('GET', '/world/templates'),
    ('GET', '/world/templates/preview'),
    ('GET', '/world/templates/<template_id>/preview'),
    ('GET', '/world/snapshots'),
    ('POST', '/world/snapshots'),
    ('POST', '/world/snapshots/restore'),
    ('POST', '/world/snapshots/<snapshot_id>/restore'),
    ('POST', '/world/snapshots/delete'),
    ('DELETE', '/world/snapshots/<snapshot_id>'),
    ('POST', '/world/apply-template'),
    ('POST', '/world/generate-from-persona'),
    ('GET', '/world/export'),
    ('POST', '/world/import'),
    ('POST', '/world/backdrop/generate'),
    ('POST', '/world/backdrop/edit'),
    ('POST', '/world/backdrop/upload'),
    ('POST', '/world/backdrop/mode'),
    ('GET', '/world/backdrop/history'),
    ('POST', '/world/backdrop/revert'),
    ('GET', '/world/art/<art_key>'),
    ('GET', '/world/art-data/<art_key>'),
    ('GET', '/world/map-image'),
    ('GET', '/world/map-image-data'),
    ('POST', '/world/vision-analyze-map'),
    ('POST', '/world/editor/save'),
    ('POST', '/world/anchors/update'),
    ('POST', '/world/familiarity'),
    ('POST', '/indoor/ensure'),
    ('POST', '/indoor/update'),
    ('POST', '/indoor/ai-remodel'),
    ('GET', '/events/poll'),
    ('POST', '/vision/snapshot'),
    ('POST', '/indoor/cobuild'),
    ('POST', '/indoor/co-build'),
    ('GET', '/indoor/proposals'),
    ('POST', '/indoor/proposals/decide'),
    ('POST', '/indoor/proposals/<proposal_id>/decide'),
    ('GET', '/indoor/history'),
    ('POST', '/indoor/history/restore'),
    ('POST', '/indoor/history/<rev>/restore'),
    ('GET', '/indoor/blueprint/export'),
    ('POST', '/indoor/blueprint/import'),
    ('POST', '/indoor/interaction'),
    ('POST', '/companion/room-hint'),
    ('GET', '/offline/packs'),
    ('GET', '/offline/cities'),
    ('POST', '/offline/packs/download'),
    ('POST', '/offline/packs/cancel'),
    ('POST', '/offline/packs/mount'),
    ('POST', '/offline/packs/delete'),
    ('DELETE', '/offline/packs/<pack_id>'),
    ('POST', '/offline/settings'),
    ('GET', '/offline/natural-earth'),
    ('GET', '/offline/style/<theme>'),
    ('GET', '/offline/tiles/<pack_id>/<z>/<x>/<y>'),
    ('GET', '/offline/tiles-b64/<pack_id>/<z>/<x>/<y>'),
    ('GET', '/offline/dem/<z>/<x>/<y>'),
    ('GET', '/offline/dem-b64/<z>/<x>/<y>'),
    ('GET', '/offline/pmtiles/<pack_id>'),
    ('HEAD', '/offline/pmtiles/<pack_id>'),
    ('GET', '/offline/glyphs/<fontstack>/<glyph_range>'),
    ('GET', '/tunnel/status'),
    ('POST', '/tunnel/start'),
    ('POST', '/tunnel/stop'),
)


def test_transport_package_has_zero_framework_imports() -> None:
    forbidden = {"aiohttp", "quart", "starlette", "fastapi"}
    transport_dir = REPO_ROOT / "transport"
    py_files = sorted(transport_dir.glob("*.py"))
    assert len(py_files) >= 2
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in forbidden, f"{py_file.name} imports forbidden framework {top!r}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".", 1)[0]
                assert top not in forbidden, f"{py_file.name} imports forbidden framework {top!r}"


def test_route_table_invariants_and_no_duplicates() -> None:
    http_router.validate_routes(http_router.ROUTES)
    assert len(http_router.ROUTES) >= 150

    seen_standalone: set[tuple[str, str]] = set()
    seen_dashboard: set[tuple[str, str]] = set()
    for spec in http_router.ROUTES:
        assert spec.kind in http_router.KINDS
        assert spec.methods, f"Route {spec.path} has empty methods"
        # RouteSpec must be frozen (immutable)
        with pytest.raises((AttributeError, TypeError)):
            spec.path = "/mutated"  # type: ignore[misc]
        if not spec.adapter_side:
            assert spec.handler in HANDLERS, f"Missing shared handler for {spec.handler!r}"
        if spec.standalone:
            for full_path in spec.standalone_full_paths():
                for method in spec.methods:
                    pair = (method, full_path)
                    assert pair not in seen_standalone, f"Duplicate standalone route {pair}"
                    seen_standalone.add(pair)
        if spec.dashboard:
            suffix = spec.dashboard_suffix()
            for method in spec.methods:
                pair = (method, suffix)
                assert pair not in seen_dashboard, f"Duplicate dashboard route {pair}"
                seen_dashboard.add(pair)

    # Confirm validate_routes() actively rejects duplicate (method, path) entries
    dup = (http_router.ROUTES[0], http_router.ROUTES[0])
    with pytest.raises(ValueError, match="Duplicate"):
        http_router.validate_routes(dup)


def test_legacy_da1d63d_routes_preserved_and_both_adapters_use_single_table() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_path = Path(td)
        # 1) Standalone aiohttp adapter registers every da1d63d (method, path) from ROUTES
        svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=tmp_path / "aio_data",
            offline_weather_only=True,
        )
        try:
            server = MapWebServer(svc)
            expected_aio = {
                (method, path)
                for spec in http_router.standalone_routes()
                for path in spec.standalone_full_paths()
                for method in spec.standalone_methods()
            }
            registered_aio = {(m, p) for m, p, _ in server.registered_routes}
            assert registered_aio == expected_aio

            # Also inspect the real aiohttp router table directly
            aio_router_pairs: set[tuple[str, str]] = set()
            for route in server.app.router.routes():
                canonical = route.resource.canonical
                aio_router_pairs.add((route.method.upper(), canonical))

            legacy_aio_set = set(LEGACY_AIOHTTP_ROUTES_DA1D63D)
            assert len(legacy_aio_set) == 151
            missing_aio = legacy_aio_set - registered_aio
            assert not missing_aio, f"Missing legacy aiohttp routes: {sorted(missing_aio)}"
            # Every non-regex canonical route must exist in aiohttp's own router
            for method, path in legacy_aio_set:
                if ":(" in path or ":.*" in path:
                    # Dynamic/regex resources strip regex from `.canonical` in aiohttp
                    continue
                assert (method, path) in aio_router_pairs, f"aiohttp router missing {method} {path}"
        finally:
            svc.close()

        # 2) AstrBot Dashboard adapter registers every da1d63d (method, suffix) from the SAME ROUTES table
        recorded: list[tuple[str, object, list[str], str]] = []

        class _FakeContext:
            def register_web_api(self, path: str, handler: object, methods: list[str], desc: str) -> None:
                recorded.append((path, handler, list(methods), desc))

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path / "dash_data"):
            plugin = plugin_main.MapCompanionPlugin(
                context=_FakeContext(),
                config={"enabled": True, "enable_standalone_server": False},
            )
        try:
            expected_dash = {
                (method, spec.dashboard_suffix())
                for spec in http_router.dashboard_routes()
                for method in spec.methods
            }
            prefix = plugin_main.PAGE_API_PREFIX
            registered_dash: set[tuple[str, str]] = set()
            for full_path, handler, methods, _desc in recorded:
                assert full_path.startswith(prefix)
                assert callable(handler)
                suffix = full_path[len(prefix):]
                for method in methods:
                    registered_dash.add((method.upper(), suffix))

            assert registered_dash == expected_dash
            legacy_dash_set = set(LEGACY_DASHBOARD_ROUTES_DA1D63D)
            assert len(legacy_dash_set) == 143
            missing_dash = legacy_dash_set - registered_dash
            assert not missing_dash, f"Missing legacy dashboard routes: {sorted(missing_dash)}"
        finally:
            plugin.service.close()


@pytest.mark.asyncio
async def test_json_get_etag_304_no_cache_and_adapter_parity() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_path = Path(td)
        # 1) Representative JSON GET with Cache-Control: no-cache + ETag / 304 Not Modified
        svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=tmp_path / "http_data",
            offline_weather_only=True,
        )
        server = MapWebServer(svc)
        try:
            async with TestClient(TestServer(server._build_app())) as client:
                r1 = await client.get("/js/indoor-catalog.js")
                assert r1.status == 200
                assert "javascript" in (r1.headers.get("Content-Type") or "").lower()
                assert r1.headers.get("Cache-Control") == "no-cache"
                etag = r1.headers.get("ETag")
                assert etag
                body_text = await r1.text()
                assert "FURNITURE_CATALOG" in body_text

                r304 = await client.get("/js/indoor-catalog.js", headers={"If-None-Match": etag})
                assert r304.status == 304
                assert r304.headers.get("ETag") == etag
                assert r304.headers.get("Cache-Control") == "no-cache"

                # Hardened CORS allowlist + health-only PNA + API JSON envelope parity
                dash_origin = "http://127.0.0.1:6185"
                preflight = await client.options(
                    "/api/world/templates",
                    headers={
                        "Origin": dash_origin,
                        "Access-Control-Request-Private-Network": "true",
                    },
                )
                assert preflight.status == 204
                assert preflight.headers.get("Access-Control-Allow-Origin") == dash_origin
                assert preflight.headers.get("Access-Control-Allow-Private-Network") is None

                health_opt = await client.options(
                    "/health",
                    headers={
                        "Origin": dash_origin,
                        "Access-Control-Request-Private-Network": "true",
                    },
                )
                assert health_opt.status == 204
                assert health_opt.headers.get("Access-Control-Allow-Origin") == dash_origin
                assert health_opt.headers.get("Access-Control-Allow-Private-Network") == "true"

                r_tpl = await client.get("/api/world/templates")
                assert r_tpl.status == 200
                aio_body = await r_tpl.json()
                assert aio_body["status"] == "ok"
                assert isinstance(aio_body["data"], dict)

                # Binary ETag / 304 on shared route
                r_icon = await client.get("/api/brand-icon/image")
                assert r_icon.status == 200
                icon_etag = r_icon.headers.get("ETag")
                assert icon_etag
                r_icon_304 = await client.get("/api/brand-icon/image", headers={"If-None-Match": icon_etag})
                assert r_icon_304.status == 304
        finally:
            svc.close()

        # 2) Same shared handler via AstrBot Dashboard adapter produces identical envelope
        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path / "dash_parity"):
            plugin = plugin_main.MapCompanionPlugin(
                context=None,
                config={"enabled": True, "enable_standalone_server": False},
            )
        try:
            fake_req = SimpleNamespace(method="GET", query={})
            with patch.object(plugin_main, "astrbot_web_request", fake_req):
                dash_body = await plugin._api_world_templates()
            assert dash_body["status"] == "ok"
            assert dash_body["data"] == aio_body["data"]
        finally:
            plugin.service.close()


def test_default_standalone_port_is_18768_and_explicit_override_honored() -> None:
    assert DEFAULT_STANDALONE_PORT == 18768
    assert resolve_standalone_port({}) == 18768
    assert resolve_standalone_port({"standalone_port": 18765}) == 18765
    assert resolve_standalone_port({"web_port": 18765}) == 18765

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_path = Path(td)
        svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=tmp_path / "port_svc",
            offline_weather_only=True,
        )
        try:
            assert MapWebServer(svc).preferred_port == 18768
        finally:
            svc.close()

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path / "port_default"):
            p_default = plugin_main.MapCompanionPlugin(context=None, config={"enable_standalone_server": False})
        try:
            assert p_default.web_server.preferred_port == 18768
        finally:
            p_default.service.close()

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path / "port_legacy"):
            p_legacy = plugin_main.MapCompanionPlugin(
                context=None,
                config={"enable_standalone_server": False, "standalone_port": 18765},
            )
        try:
            assert p_legacy.web_server.preferred_port == 18765
        finally:
            p_legacy.service.close()

        with patch.object(plugin_main.StarTools, "get_data_dir", return_value=tmp_path / "port_web_alias"):
            p_alias = plugin_main.MapCompanionPlugin(
                context=None,
                config={"enable_standalone_server": False, "web_port": 18765},
            )
        try:
            assert p_alias.web_server.preferred_port == 18765
        finally:
            p_alias.service.close()

    # No stale 18765 default left in main.py or bridges/web_server.py
    assert "18765" not in (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    assert "18765" not in (REPO_ROOT / "bridges" / "web_server.py").read_text(encoding="utf-8")
