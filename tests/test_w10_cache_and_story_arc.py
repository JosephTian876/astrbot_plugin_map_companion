"""Wave 10 Backend Unit Tests:
1. `_mobile_bundle()` exposes top-level `story_arc` in both full and lite modes.
2. `static_file` emits `public, max-age=31536000, immutable` ONLY for content-hashed chunks
   (`dist/chunks/*-<8 chars>.js`) or build-hashed query tags (`?v=<ver>-<8 hex>`), and serves
   plain / bare-semver entrypoints (`dist/boot.js`, `dist/app.css`, `?v=1.3.0`) with
   `Cache-Control: no-cache` + `ETag` + `304 Not Modified` on `If-None-Match`.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from transport.handlers_core import _mobile_bundle, static_file
from transport.http_core import NeutralRequest, RouterContext

REPO_ROOT = Path(__file__).resolve().parent.parent
PAGES_DIR = REPO_ROOT / "pages" / "陪伴地图"


def test_mobile_bundle_exposes_top_level_story_arc_full_and_lite() -> None:
    arc = {
        "active": True,
        "arc_id": "arc_zurich_kyoto_01",
        "title": "苏黎世至京都的琴音之旅",
        "badge_label": "第 1/4 幕",
        "current_chapter_index": 0,
        "chapter_count": 4,
    }
    state_data = {
        "scene_snapshot": {
            "role_name": "林海晴",
            "place_id": "zurich_apt",
            "place_name": "湖畔公寓",
            "city": "苏黎世",
            "room_name": "卧室",
            "status": "idle",
            "weather": {"condition": "晴", "temperature_c": 6},
        },
        "story_arc": arc,
        "memory_capsules": [],
    }

    full_bundle = _mobile_bundle(state_data, lite=False, include_bootstrap=False)
    assert full_bundle["story_arc"] == arc

    lite_bundle = _mobile_bundle(state_data, lite=True, include_bootstrap=False)
    assert lite_bundle["story_arc"] == arc

    empty_bundle = _mobile_bundle({"scene_snapshot": {}}, lite=False, include_bootstrap=False)
    assert "story_arc" in empty_bundle
    assert empty_bundle["story_arc"] is None


@pytest.mark.asyncio
async def test_mobile_bundle_route_populates_story_arc_from_get_mobile_projection(tmp_path: Path) -> None:
    """End-to-end route test: GET /api/mobile-bundle (full & lite) must expose real story_arc without include_bootstrap."""
    from core.map_service import MapCompanionService
    from transport.handlers_core import mobile_bundle

    svc = MapCompanionService(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path,
        config={"enable_online_routing": False},
        offline_weather_only=True,
    )
    try:
        ctx = RouterContext(SimpleNamespace(service=svc, pages_dir=PAGES_DIR, bound_port=18768, preferred_port=18768))

        # Full mobile-bundle (lite=0, include_bootstrap=0) MUST expose active story_arc
        res_full = await mobile_bundle(
            ctx,
            NeutralRequest(
                transport="standalone",
                method="GET",
                query={"scope": "private", "lite": "0"},
            ),
        )
        assert res_full.status == 200
        payload = res_full.body if isinstance(res_full.body, dict) else json.loads(res_full.body.decode("utf-8"))
        data = payload.get("data", payload)
        arc = data.get("story_arc")
        assert isinstance(arc, dict) and arc.get("active") is True, f"full mobile-bundle missing active story_arc: {arc}"
        assert len(arc.get("chapters") or []) >= 1, "full mobile-bundle expected >= 1 chapter"

        # Glance widget lite=1 stays compact (< 2048 bytes) by omitting heavy chapters in get_mobile_projection
        res_lite = await mobile_bundle(
            ctx,
            NeutralRequest(
                transport="standalone",
                method="GET",
                query={"scope": "private", "lite": "1"},
            ),
        )
        assert res_lite.status == 200
        lite_raw = res_lite.body if isinstance(res_lite.body, (bytes, bytearray)) else json.dumps(res_lite.body, ensure_ascii=False).encode("utf-8")
        assert len(lite_raw) < 2048, f"lite=1 payload must stay < 2048 bytes, got {len(lite_raw)}"

        # Group scope must NOT leak private story_arc
        res_group = await mobile_bundle(
            ctx,
            NeutralRequest(transport="standalone", method="GET", query={"scope": "group"}),
        )
        assert res_group.status == 200
        g_payload = res_group.body if isinstance(res_group.body, dict) else json.loads(res_group.body.decode("utf-8"))
        assert (g_payload.get("data", g_payload)).get("story_arc") is None
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_static_file_immutable_only_for_hashed_chunks_and_build_hash_tags() -> None:
    ctx = RouterContext(SimpleNamespace(pages_dir=PAGES_DIR))
    manifest = json.loads((PAGES_DIR / "dist" / "bundle-manifest.json").read_text(encoding="utf-8"))
    entry_ver = manifest["entry_version_tag"]
    chunk_rel = next(
        (c["file"] for c in manifest["all_js_outputs"] if c["file"].startswith("dist/chunks/")),
        None,
    )
    assert chunk_rel, "Expected at least one content-hashed chunk under dist/chunks/"

    # 1. Plain unhashed dist/boot.js & dist/app.css -> no-cache + ETag + 304 on If-None-Match
    for rel in ("dist/boot.js", "dist/app.css"):
        res_plain = await static_file(
            ctx,
            NeutralRequest(transport="standalone", method="GET", query={}, path_params={"path": rel}),
        )
        assert res_plain.status == 200
        assert res_plain.headers.get("Cache-Control") == "no-cache"
        etag = res_plain.headers.get("ETag")
        assert etag

        res_304 = await static_file(
            ctx,
            NeutralRequest(
                transport="standalone",
                method="GET",
                query={},
                headers={"If-None-Match": etag},
                path_params={"path": rel},
            ),
        )
        assert res_304.status == 304
        assert res_304.headers.get("Cache-Control") == "no-cache"
        assert res_304.headers.get("ETag") == etag

        # Bare semver (?v=1.3.0 without 8-hex build hash) MUST NOT be served immutable!
        res_bare = await static_file(
            ctx,
            NeutralRequest(
                transport="standalone",
                method="GET",
                query={"v": manifest["asset_version"]},
                path_params={"path": rel},
            ),
        )
        assert res_bare.status == 200
        assert res_bare.headers.get("Cache-Control") == "no-cache"
        assert res_bare.headers.get("ETag") == etag

        # Build-hashed entrypoint (?v=1.3.0-<8hex>) IS immutable
        res_hashed = await static_file(
            ctx,
            NeutralRequest(
                transport="standalone",
                method="GET",
                query={"v": entry_ver},
                path_params={"path": rel},
            ),
        )
        assert res_hashed.status == 200
        assert res_hashed.headers.get("Cache-Control") == "public, max-age=31536000, immutable"

    # 2. Content-hashed dist/chunks/*-<8chars>.js -> immutable even without build-hash query
    res_chunk_plain = await static_file(
        ctx,
        NeutralRequest(
            transport="standalone",
            method="GET",
            query={"v": manifest["asset_version"]},
            path_params={"path": chunk_rel},
        ),
    )
    assert res_chunk_plain.status == 200
    assert res_chunk_plain.headers.get("Cache-Control") == "public, max-age=31536000, immutable"
    assert res_chunk_plain.headers.get("ETag")
