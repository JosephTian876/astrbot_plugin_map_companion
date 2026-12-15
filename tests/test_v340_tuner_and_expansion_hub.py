"""v3.4.0 Track D backend test suite:
1. Adaptive Performance Tuner: Server+Client hardware detection, 5 presets,
   3 groups × 14 knobs, Anti-OOM/VRAM safety clamps, sparse overrides, SQLite/tile hot-apply.
2. Unified Expansion Pack Hub: offline geo/routing packs catalog, offline_packs bridge, HTTP Range
   pause/resume on .zip.part, SHA-256 tamper rejection, Zip-Slip & symlink rejection,
   100% air-gapped .zip import, ETag/304 serving, 1-click uninstall preserving world.sqlite3.
3. Full live aiohttp HTTP router round-trip + pure-core AST purity verification.
"""

from __future__ import annotations

import ast
import base64
import io
import sqlite3
import stat
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bridges.web_server import MapWebServer  # noqa: E402
from core.expansion_hub import (  # noqa: E402
    EXPANSION_PACK_CATALOG,
    ExpansionPackHub,
    compute_sha256_bytes,
)
from core.map_service import MapCompanionService  # noqa: E402
from core.performance_tuner import (  # noqa: E402
    PROFILE_CATALOG,
    TUNING_FIELDS,
    TUNING_GROUPS,
    classify_gpu_tier,
    detect_hardware_profile,
    resolve_performance_plan,
)


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


# =====================================================================
# 1. Pure-Core AST Purity Check
# =====================================================================

def test_new_core_modules_have_zero_forbidden_imports() -> None:
    forbidden = {"astrbot", "aiohttp", "quart", "httpx", "bridges"}
    for fname in ("performance_tuner.py", "expansion_hub.py"):
        fpath = REPO_ROOT / "core" / fname
        src = fpath.read_text(encoding="utf-8")
        assert len(src.splitlines()) <= 1200, f"{fname} exceeds 1200L"
        tree = ast.parse(src, filename=fname)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{fname} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[0]
                assert mod not in forbidden, f"{fname} imports from {node.module}"


# =====================================================================
# 2. Adaptive Performance Tuner (Item #14)
# =====================================================================

def test_performance_tuner_hardware_profiles_presets_and_anti_oom_clamps() -> None:
    assert [p.id for p in PROFILE_CATALOG] == ["auto", "eco", "balanced", "turbo", "compat"]
    assert [g.id for g in TUNING_GROUPS] == ["globe_render", "indoor_3d", "cache_db"]
    assert len(TUNING_FIELDS) >= 12

    # 1. High-spec server + discrete 144Hz GPU -> turbo
    hw_turbo = detect_hardware_profile(
        total_memory_bytes=32 * 1024**3,
        cpu_count=16,
        is_32bit=False,
        client_hardware={
            "gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4070 Direct3D11)",
            "device_memory_gb": 16,
            "refresh_rate_hz": 144,
            "device_pixel_ratio": 2.0,
            "webgl2_supported": True,
        },
    )
    assert hw_turbo.recommended_profile == "turbo"
    assert hw_turbo.client.gpu_tier == "discrete"
    assert "高性能流畅" in hw_turbo.recommendation_reason
    plan_turbo = resolve_performance_plan({"profile": "auto"}, hardware=hw_turbo)
    assert plan_turbo.resolved_profile == "turbo"
    assert plan_turbo.values["target_fps"] == "0"  # 144Hz adapts to uncapped
    assert plan_turbo.clamped_fields == ()

    # 2. Low-memory container (1.5 GB cgroup) + Software GPU (SwiftShader) -> Anti-OOM & VRAM clamps!
    hw_low = detect_hardware_profile(
        host_memory_bytes=16 * 1024**3,
        cgroup_limit_bytes=int(1.5 * 1024**3),
        cpu_count=2,
        is_32bit=False,
        client_hardware={
            "gpu_renderer": "Google SwiftShader",
            "device_memory_gb": 2,
            "webgl2_supported": True,
        },
    )
    assert hw_low.cgroup_limited is True
    assert hw_low.recommended_profile == "eco"
    assert hw_low.client.gpu_tier == "software"

    # Force turbo + aggressive overrides on weak hardware -> safety clamps MUST engage!
    plan_clamped = resolve_performance_plan(
        {
            "profile": "turbo",
            "overrides": {
                "max_dpr": 2.0,
                "indoor_shadow_quality": "2048",
                "max_voxel_mesh_budget": 50000,
                "sqlite_cache_mb": 128,
                "tile_cache_mb": 384,
                "tile_bridge_concurrency": 6,
            },
        },
        hardware=hw_low,
    )
    clamped_keys = {c.field for c in plan_clamped.clamped_fields}
    assert {"sqlite_cache_mb", "tile_cache_mb", "max_dpr", "indoor_shadow_quality", "max_voxel_mesh_budget"} <= clamped_keys
    assert plan_clamped.values["sqlite_cache_mb"] <= 16
    assert plan_clamped.values["tile_cache_mb"] <= 64
    assert plan_clamped.values["max_dpr"] <= 1.0
    assert plan_clamped.values["indoor_shadow_quality"] == "off"
    assert plan_clamped.values["max_voxel_mesh_budget"] <= 8000

    # 3. Integrated GPU clamps 2048 shadows -> 1024
    hw_igpu = detect_hardware_profile(
        total_memory_bytes=16 * 1024**3,
        cpu_count=8,
        client_hardware={"gpu_renderer": "Intel(R) Iris(R) Xe Graphics", "device_memory_gb": 8},
    )
    assert hw_igpu.client.gpu_tier == "integrated"
    assert hw_igpu.recommended_profile == "balanced"
    plan_igpu = resolve_performance_plan(
        {"profile": "balanced", "overrides": {"indoor_shadow_quality": "2048"}},
        hardware=hw_igpu,
    )
    assert plan_igpu.values["indoor_shadow_quality"] == "1024"
    assert any(c.field == "indoor_shadow_quality" for c in plan_igpu.clamped_fields)


def test_performance_tuner_service_persistence_and_hot_apply() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=td, offline_weather_only=True)
        try:
            initial = svc.get_performance_tuning(
                client_hardware={"gpu_renderer": "NVIDIA GeForce RTX 4060", "device_memory_gb": 16}
            )
            assert initial["profile"] == "auto"
            assert len(initial["profiles"]) == 5
            assert len(initial["groups"]) == 3

            updated = svc.update_performance_tuning(
                {
                    "profile": "compat",
                    "overrides": {"max_dpr": 1.25, "sqlite_cache_mb": 20, "tile_cache_mb": 80},
                    "show_fps_overlay": True,
                }
            )
            assert updated["profile"] == "compat"
            assert updated["resolved_profile"] == "compat"
            assert updated["show_fps_overlay"] is True
            assert updated["values"]["sqlite_synchronous"] == "FULL"
            assert updated["values"]["max_dpr"] == 1.25
            assert svc.geo_gateway.disk_cache.max_disk_mb == 80

            # Single-field reset removes only that override
            after_one = svc.reset_performance_tuning(field_key="max_dpr")
            assert "max_dpr" not in after_one["overrides"]
            assert after_one["overrides"].get("sqlite_cache_mb") == 20

            # Full reset returns to auto with 0 overrides
            svc.get_performance_tuning(client_hardware={"gpu_tier": "software"})
            after_all = svc.reset_performance_tuning(profile="compat", client_hardware={"gpu_tier": "discrete"})
            assert after_all["hardware"]["client"]["gpu_tier"] == "discrete"
            assert after_all["profile"] == "auto"
            assert after_all["overrides"] == {}
            previous = svc.storage.database_tuning()
            assert set(previous) == {"sqlite_conn", "sqlite_cache_conn"}
            old_limit = svc.geo_gateway.disk_cache.max_disk_mb
            old_config = svc.storage.load_all_settings()
            from unittest.mock import patch
            with patch.object(svc.storage, "save_setting", side_effect=OSError("disk full")):
                with pytest.raises(OSError):
                    svc.update_performance_tuning({"profile": "compat", "render_tier": "text"})
            assert svc.storage.database_tuning() == previous
            assert svc.geo_gateway.disk_cache.max_disk_mb == old_limit
            assert svc.storage.load_all_settings() == old_config
            from core.storage import MapStorage
            single = MapStorage(Path(td) / "single.sqlite3")
            try:
                assert set(single.apply_database_tuning(16, "FULL")) == {"sqlite_conn"}
            finally:
                single.close()
        finally:
            svc.storage.close()


# =====================================================================
# 3. Unified Expansion Pack Hub (SHA-256, Zip-Slip, Range Resume, Safe Uninstall)
# =====================================================================

def _mini_geocoder_bytes() -> bytes:
    import sqlite3

    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE countries (iso TEXT, country TEXT);
            CREATE TABLE places (geonameid INTEGER, name TEXT, zh_name TEXT, ja_name TEXT, asciiname TEXT,
                                 lat REAL, lon REAL, feature_code TEXT, country_code TEXT, population INTEGER,
                                 timezone TEXT);
            INSERT INTO places VALUES (1, 'Test', '测试', 'テスト', 'Test', 0, 0, 'PPL', '', 1, 'UTC');
        """)
        return db.serialize()
    finally:
        db.close()


def test_expansion_hub_security_tamper_zipslip_symlink_and_safe_uninstall() -> None:
    with tempfile.TemporaryDirectory() as td:
        data_dir = Path(td)
        # Create sentinel world.sqlite3 to prove 100% isolation!
        world_db = data_dir / "world.sqlite3"
        conn = sqlite3.connect(world_db)
        conn.execute("CREATE TABLE keep_me (id INTEGER PRIMARY KEY, note TEXT)")
        conn.execute("INSERT INTO keep_me VALUES (1, 'precious-world')")
        conn.commit()
        conn.close()

        hub = ExpansionPackHub(data_dir=data_dir)
        cat = hub.list_catalog()
        assert len(EXPANSION_PACK_CATALOG) == 2
        assert cat["total_count"] == 2
        assert {p["pack_id"] for p in cat["packs"]} == {
            "pack_offline_geo_hd_v1",
            "pack_offline_geocoder_routing_v1",
        }

        doc_only = _make_zip_bytes({"geocoder/places.json": b'{"version":1}', "routing/readme.txt": b"MIT"})
        installed = hub.import_pack_zip("pack_offline_geocoder_routing_v1", doc_only)
        assert not installed["capabilities"]["capabilities"]["offline_bilingual_geocoder"]
        item = next(p for p in hub.list_catalog()["packs"] if p["pack_id"] == "pack_offline_geocoder_routing_v1")
        assert item["installed"] and not item["usable"] and item["unavailable_reason"]
        hub.uninstall_pack("pack_offline_geocoder_routing_v1")

        good_zip = _make_zip_bytes(
            {
                "geocoder/geocoder.sqlite3": _mini_geocoder_bytes(),
                "geocoder/places.json": b'{"version":1}',
                "routing/readme.txt": b"MIT/CC0",
            }
        )
        good_sha = compute_sha256_bytes(good_zip)

        # 1. Tampered SHA-256 MUST be rejected before touching disk
        with pytest.raises(ValueError, match="SHA-256"):
            hub.import_pack_zip(
                "pack_offline_geocoder_routing_v1",
                good_zip,
                expected_sha256="0" * 64,
            )
        assert not (data_dir / "packs" / "pack_offline_geocoder_routing_v1").exists()

        # 2. Zip-Slip traversal MUST be rejected
        slip_zip = _make_zip_bytes({"../../evil.txt": b"pwned"})
        with pytest.raises(ValueError, match="Zip-Slip"):
            hub.import_pack_zip("pack_offline_geocoder_routing_v1", slip_zip)
        assert not (data_dir / "evil.txt").exists()

        # 3. Absolute path MUST be rejected
        abs_zip = _make_zip_bytes({"/etc/passwd": b"root:x:0:0"})
        with pytest.raises(ValueError, match="绝对路径"):
            hub.import_pack_zip("pack_offline_geocoder_routing_v1", abs_zip)

        # 4. Unix symlink inside zip MUST be rejected
        sym_buf = io.BytesIO()
        with zipfile.ZipFile(sym_buf, "w") as zf:
            info = zipfile.ZipInfo("evil_link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/hosts")
        with pytest.raises(ValueError, match="符号链接"):
            hub.import_pack_zip("pack_offline_geocoder_routing_v1", sym_buf.getvalue())

        # 5. Valid offline .zip import succeeds atomically with SHA-256 check
        res = hub.import_pack_zip(
            "pack_offline_geocoder_routing_v1",
            good_zip,
            filename="pack_offline_geocoder_routing_v1.zip",
            expected_sha256=good_sha,
        )
        assert res["ok"] is True
        assert res["pack"]["sha256"] == good_sha
        assert res["capabilities"]["capabilities"]["offline_bilingual_geocoder"] is True
        fpath, ctype, etag = hub.resolve_pack_file("pack_offline_geocoder_routing_v1", "geocoder/places.json")
        assert fpath.read_bytes() == b'{"version":1}'
        assert "json" in ctype
        assert etag.startswith('"pack-pack_offline_geocoder_routing_v1-')

        # Traversal on file serving MUST fail
        with pytest.raises((ValueError, PermissionError)):
            hub.resolve_pack_file("pack_offline_geocoder_routing_v1", "../world.sqlite3")

        # 6. 1-click uninstall reclaims disk space & preserves world.sqlite3
        un = hub.uninstall_pack("pack_offline_geocoder_routing_v1")
        assert un["uninstalled"] is True
        assert un["reclaimed_bytes"] > 0
        assert not (data_dir / "packs" / "pack_offline_geocoder_routing_v1").exists()
        conn2 = sqlite3.connect(world_db)
        row = conn2.execute("SELECT note FROM keep_me WHERE id = 1").fetchone()
        conn2.close()
        assert row == ("precious-world",)


def test_expansion_hub_http_range_resume_on_part_file() -> None:
    payload = _make_zip_bytes({"geocoder/index.bin": b"GEOX" + b"A" * 8192})
    expected_sha = compute_sha256_bytes(payload)
    seen_ranges: list[str] = []

    class _RangeHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            rng = self.headers.get("Range")
            if rng:
                seen_ranges.append(rng)
                start = int(rng.replace("bytes=", "").split("-")[0])
                chunk = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with tempfile.TemporaryDirectory() as td:
            hub = ExpansionPackHub(data_dir=td)
            # Pre-seed half-downloaded .zip.part to test RFC 7233 HTTP 206 Range resume!
            half = len(payload) // 2
            part_file = Path(td) / "packs" / ".downloads" / "pack_offline_geocoder_routing_v1.zip.part"
            part_file.write_bytes(payload[:half])

            url = f"http://127.0.0.1:{srv.server_address[1]}/pack_offline_geocoder_routing_v1.zip"
            out = hub.download_pack_sync(
                "pack_offline_geocoder_routing_v1",
                source_url=url,
                expected_sha256=expected_sha,
                allow_private_urls=True,
            )
            assert out["ok"] is True
            assert out["resumed_from_bytes"] == half
            assert seen_ranges == [f"bytes={half}-"]
            assert not part_file.exists()
            fpath, _, _ = hub.resolve_pack_file("pack_offline_geocoder_routing_v1", "geocoder/index.bin")
            assert fpath.read_bytes() == b"GEOX" + b"A" * 8192
    finally:
        srv.shutdown()
        srv.server_close()


# =====================================================================
# 4. Full Live aiohttp HTTP Router Round-Trip
# =====================================================================

@pytest.mark.asyncio
async def test_v340_http_routes_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=td, offline_weather_only=True)
        server = MapWebServer(svc)
        try:
            async with TestClient(TestServer(server.app)) as client:
                # 1. Performance Tuning GET / POST / reset
                r_get = await client.get("/api/performance/tuning?gpu_renderer=SwiftShader&device_memory_gb=2")
                assert r_get.status == 200
                j_get = await r_get.json()
                assert j_get["status"] == "ok"
                assert j_get["data"]["hardware"]["client"]["gpu_tier"] == "software"

                r_post = await client.post(
                    "/api/performance/tuning",
                    json={"profile": "balanced", "overrides": {"max_dpr": 1.5}, "show_fps_overlay": True,
                          "client_hardware": {"gpu_tier": "software"}},
                )
                assert r_post.status == 200
                j_post = await r_post.json()
                assert j_post["data"]["show_fps_overlay"] is True
                # Software GPU clamp active on max_dpr
                assert j_post["data"]["values"]["max_dpr"] == 1.0

                r_reset = await client.post("/api/performance/tuning/reset", json={})
                assert r_reset.status == 200
                assert (await r_reset.json())["data"]["profile"] == "auto"

                # 2. Expansion Hub GET / import / files (with ETag 304) / capabilities / uninstall
                r_packs = await client.get("/api/packs")
                assert r_packs.status == 200
                assert len((await r_packs.json())["data"]["packs"]) == 2

                pack_zip = _make_zip_bytes({
                    "geocoder/cities.json": b'{"ok":true}',
                    "geocoder/geocoder.sqlite3": _mini_geocoder_bytes(),
                })
                r_imp = await client.post(
                    "/api/packs/import",
                    json={
                        "pack_id": "pack_offline_geocoder_routing_v1",
                        "filename": "geocoder.zip",
                        "base64": base64.b64encode(pack_zip).decode("ascii"),
                    },
                )
                assert r_imp.status == 200
                r_cap = await client.get("/api/packs/capabilities")
                assert (await r_cap.json())["data"]["capabilities"]["offline_bilingual_geocoder"] is True

                r_file = await client.get("/api/packs/pack_offline_geocoder_routing_v1/files/geocoder/cities.json")
                assert r_file.status == 200
                etag = r_file.headers.get("ETag")
                assert etag
                r_304 = await client.get(
                    "/api/packs/pack_offline_geocoder_routing_v1/files/geocoder/cities.json",
                    headers={"If-None-Match": etag},
                )
                assert r_304.status == 304

                r_un = await client.delete("/api/packs/pack_offline_geocoder_routing_v1")
                assert r_un.status == 200
                assert (await r_un.json())["data"]["uninstalled"] is True
        finally:
            svc.storage.close()


def test_classify_gpu_tier_recognizes_intel_arc_140t_and_modern_gpus():
    assert classify_gpu_tier("ANGLE (Intel, Intel(R) Arc(TM) 140T GPU (16GB) Direct3D11 vs_5_0 ps_5_0, D3D11)") == "integrated"
    assert classify_gpu_tier("ANGLE (Intel, Intel(R) Arc(TM) B580 Graphics Direct3D11, D3D11)") == "discrete"
    assert classify_gpu_tier("AMD Radeon 780M Graphics") == "integrated"
    assert classify_gpu_tier("Google SwiftShader") == "software"
