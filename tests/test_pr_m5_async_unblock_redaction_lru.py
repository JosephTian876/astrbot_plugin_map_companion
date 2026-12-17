"""PR-M5 Backend Regression Suite: 0 sync SQLite calls in async def, lock-contention event-loop responsiveness,
500 error redaction (zero path/SQL leak), OrderedDict LRU caches, and 0 native logging guard."""

from __future__ import annotations

import ast
import asyncio
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from core import diagnostics
from core.map_service import MapCompanionService
from transport import handlers_core
from transport.http_core import HANDLERS, NeutralRequest, RouterContext

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _scan_direct_storage_calls_in_async(root: Path) -> list[str]:
    """Return every direct (or inline-lambda) ``self.storage.*`` call inside an ``async def``."""
    violations: list[str] = []

    def _walk_body(node: ast.AST, fn_name: str, rel: str) -> None:
        for child in ast.iter_child_nodes(node):
            # Nested named `def` helpers passed to `asyncio.to_thread` run off-loop.
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Call):
                func = child.func
                if isinstance(func, ast.Attribute) and func.attr == "to_thread":
                    # `asyncio.to_thread(self.storage.method, ...)` passes a method ref, not a direct call.
                    for arg in child.args[1:]:
                        _walk_body(arg, fn_name, rel)
                    for kw in child.keywords:
                        _walk_body(kw.value, fn_name, rel)
                    continue
                if (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Attribute)
                    and func.value.attr == "storage"
                ):
                    violations.append(f"{rel}:{child.lineno} ({fn_name}) -> storage.{func.attr}")
            _walk_body(child, fn_name, rel)

    for py_file in sorted((root / "core" / "services").glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                _walk_body(node, node.name, rel)
    return violations


def test_zero_sync_storage_calls_inside_async_service_methods() -> None:
    violations = _scan_direct_storage_calls_in_async(PLUGIN_ROOT)
    assert violations == [], f"Sync SQLite calls still present inside async def: {violations}"


@pytest.mark.asyncio
async def test_event_loop_stays_unblocked_under_storage_lock_contention(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        rid, world, _, place = svc.resolve_active_context()
        lock_acquired = threading.Event()
        release_lock = threading.Event()

        def _hold_lock() -> None:
            with svc.storage._lock:
                lock_acquired.set()
                release_lock.wait(timeout=1.5)

        holder = threading.Thread(target=_hold_lock, daemon=True)
        holder.start()
        assert lock_acquired.wait(timeout=1.0)

        # Schedule async operations that touch storage while storage lock is held
        t_look = asyncio.create_task(svc.look_around(include_image=False, role_id=rid))
        t_check = asyncio.create_task(svc.check_world(mode="route", role_id=rid))
        t_anchor = asyncio.create_task(
            svc.update_world_anchors(
                {"target": "vector", "world_id": world.world_id, "role_id": rid, "anchors": {place.place_id: [0.4, 0.6]}}
            )
        )

        # Event loop heartbeat MUST continue ticking rapidly while tasks wait in worker threads!
        ticks = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 0.14:
            await asyncio.sleep(0.01)
            ticks += 1
        assert ticks >= 3, f"Event loop blocked under storage lock contention (only {ticks} ticks)"

        release_lock.set()
        holder.join(timeout=1.0)
        look_res, check_res, anchor_res = await asyncio.gather(t_look, t_check, t_anchor)
        assert look_res["sight"]["world_name"] == world.name
        assert check_res["mode"] == "route"
        assert anchor_res["target"] == "vector" and anchor_res["updated_count"] == 1

        # Also verify add_landmark and build_world_from_prompt complete cleanly off-loop
        lm = await svc.add_landmark(name="湖畔亭", lat=30.25, lng=120.15, world_id=world.world_id)
        assert lm["place"]["name"] == "湖畔亭"
        built = await svc.build_world_from_prompt({"prompt": "海边灯塔与静谧小书店"})
        assert built["world"]["world_id"] and built["places_created"] >= 1
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_500_responses_are_redacted_and_logged_via_diagnostics(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        ctx = RouterContext(SimpleNamespace(service=svc, plugin_root=PLUGIN_ROOT))
        secret_err = sqlite3.OperationalError("SQLITE_BUSY: C:/private_secret_dir/world.sqlite3 SELECT * FROM runtime_settings")

        warnings_logged: list[tuple[Any, ...]] = []
        with patch.object(diagnostics.logger, "warning", side_effect=lambda *a, **kw: warnings_logged.append(a)):
            with patch.object(svc, "get_scene", AsyncMock(side_effect=secret_err)):
                r_scene = await HANDLERS["scene"](ctx, NeutralRequest(transport="standalone"))
            with patch.object(svc, "build_text_summary", AsyncMock(side_effect=secret_err)):
                r_summary = await HANDLERS["companion_text_summary"](ctx, NeutralRequest(transport="standalone"))
            with patch.object(svc, "get_performance_tuning", side_effect=secret_err):
                r_perf = await HANDLERS["performance_tuning_get"](ctx, NeutralRequest(transport="standalone"))
            with patch.object(svc, "list_expansion_packs", side_effect=secret_err):
                r_packs = await HANDLERS["packs_list"](ctx, NeutralRequest(transport="standalone"))
            with patch.object(svc.offline_packs, "get_tile", side_effect=secret_err):
                r_tile = await HANDLERS["offline_tile"](
                    ctx,
                    NeutralRequest(transport="standalone", path_params={"pack_id": "p1", "z": "1", "x": "0", "y": "0"}),
                )

        for res in (r_scene, r_summary, r_perf, r_packs, r_tile):
            assert res.status == 500
            msg = str((res.body or {}).get("message") or "")
            assert "private_secret_dir" not in msg
            assert "world.sqlite3" not in msg
            assert "SELECT" not in msg
            assert "SQLITE_BUSY" not in msg
        assert len(warnings_logged) >= 5
    finally:
        svc.close()


def test_etag_and_static_gzip_caches_use_bounded_ordered_dict_lru() -> None:
    assert isinstance(handlers_core._STATE_ETAG_CACHE, OrderedDict)
    assert isinstance(handlers_core._STATIC_GZIP_CACHE, OrderedDict)

    # 1. ETag LRU: touch key 0, insert up to max+1 -> key 1 evicted, key 0 survives (NO full clear!)
    handlers_core._STATE_ETAG_CACHE.clear()
    ver = handlers_core._ViewVersion("o", "a", "r", "b", "w", 1, 1, 1, ())
    max_e = handlers_core._STATE_ETAG_CACHE_MAX_ENTRIES
    for i in range(max_e):
        handlers_core._etag_cache_put((i,), (ver, f'"e{i}"', 999999.0))
    # Touch key 0 so it becomes MRU
    assert handlers_core._etag_cache_get((0,)) is not None
    # Insert one more -> evicts LRU key (1,), keeps (0,) and all other 126 entries!
    handlers_core._etag_cache_put((max_e,), (ver, f'"e{max_e}"', 999999.0))
    assert len(handlers_core._STATE_ETAG_CACHE) == max_e
    assert (0,) in handlers_core._STATE_ETAG_CACHE
    assert (1,) not in handlers_core._STATE_ETAG_CACHE
    assert (max_e,) in handlers_core._STATE_ETAG_CACHE

    # 2. Static gzip LRU: enforces BOTH entry cap AND byte cap with per-entry LRU eviction
    handlers_core._STATIC_GZIP_CACHE.clear()
    handlers_core._STATIC_GZIP_CACHE_BYTES = 0
    orig_max_bytes = handlers_core._STATIC_GZIP_CACHE_MAX_BYTES
    try:
        handlers_core._STATIC_GZIP_CACHE_MAX_BYTES = 100
        handlers_core._static_gzip_cache_put(("a.js", 40, 1), b"a" * 40)
        handlers_core._static_gzip_cache_put(("b.js", 40, 1), b"b" * 40)
        assert handlers_core._static_gzip_cache_get(("a.js", 40, 1)) == b"a" * 40
        # Adding 40 more bytes exceeds 100-byte cap -> evicts LRU ("b.js"), keeps MRU ("a.js")!
        handlers_core._static_gzip_cache_put(("c.js", 40, 1), b"c" * 40)
        assert ("a.js", 40, 1) in handlers_core._STATIC_GZIP_CACHE
        assert ("b.js", 40, 1) not in handlers_core._STATIC_GZIP_CACHE
        assert ("c.js", 40, 1) in handlers_core._STATIC_GZIP_CACHE
        assert handlers_core._STATIC_GZIP_CACHE_BYTES == 80
    finally:
        handlers_core._STATIC_GZIP_CACHE_MAX_BYTES = orig_max_bytes
        handlers_core._STATIC_GZIP_CACHE.clear()
        handlers_core._STATIC_GZIP_CACHE_BYTES = 0


def test_zero_native_logging_across_all_runtime_python_modules() -> None:
    hits: list[str] = []
    for path in sorted(PLUGIN_ROOT.rglob("*.py")):
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        if rel.startswith(("tests/", ".git/", "__pycache__/")):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "logging":
                        hits.append(f"{rel}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "logging":
                    hits.append(f"{rel}:{node.lineno} from {node.module}")
            elif isinstance(node, ast.Call):
                if getattr(node.func, "attr", "") in {"getLogger", "basicConfig"}:
                    hits.append(f"{rel}:{node.lineno} .{node.func.attr}()")
    assert hits == [], f"Direct native logging usage found: {hits}"
