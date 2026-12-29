"""Permanent AST + runtime event-loop & cloud.astrbot.app compliance guardrails.

Enforces across EVERY non-test Python file in the repository:
1. ``cloud.astrbot.app`` compliance:
   - ZERO ``import logging`` / ``from logging`` / ``*.getLogger()`` / ``*.basicConfig()``
   - ZERO ``print(...)`` calls
   - ZERO ``__del__`` finalizers
2. Event-loop non-blocking hygiene:
   - ZERO direct blocking I/O calls inside any ``async def`` (not offloaded via
     ``asyncio.to_thread`` / ``run_in_executor``): ``probe_proxy_sync``,
     ``probe_proxy_tcp_sync``, ``socket.create_connection``, ``socket.socket``,
     ``socket.getaddrinfo``, ``socket.gethostbyname``, ``urllib.request.urlopen``,
     ``urllib.request.urlretrieve``, ``urllib.request.build_opener``, ``requests.*``,
     sync ``httpx.get/post/put/delete/head/patch/request/stream/Client``,
     ``time.sleep``, ``subprocess.run/Popen/check_output/check_call/call``,
     ``os.system/popen``, ``read_file_byte_range``, ``open_local_url_safely``,
     ``validate_public_http_url``, ``download_pack_sync``, ``_urllib_get_sync``.
   - ZERO calls to ``get_engine_status(...)`` inside any ``async def`` (directly or in
     nested closures) — async code MUST use ``await aget_engine_status(...)``.
   - ``GeoGateway.get_engine_status`` MUST default ``allow_probe=False`` and MUST NOT
     directly invoke ``probe_proxy_sync`` / ``probe_proxy_tcp_sync`` / ``socket.create_connection``.
   - ZERO sync call sites anywhere passing ``get_engine_status(..., allow_probe=True)``.
3. Runtime verification:
   - ``get_engine_status()`` and ``get_engine_status(allow_probe=True)`` NEVER block
     synchronously on ``probe_proxy_sync()``.
   - ``aget_engine_status(allow_probe=True)``, ``get_bootstrap()``, and ``get_state()``
     offload proxy probing to worker threads so the asyncio event loop keeps ticking smoothly.
   - ``update_user_device_context()`` (both ``defer_io=True`` and ``defer_io=False``) NEVER
     invokes ``probe_proxy_sync()``.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.geo_gateway import GeoGateway
from core.map_service import MapCompanionService
from transport.handlers_indoor import h_offline_pmtiles
from transport.http_core import NeutralRequest, RouterContext

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_SKIP_DIR_PARTS = frozenset({".git", "__pycache__", ".pytest_cache", "node_modules", "web", ".venv", "venv"})

_BLOCKING_CALL_TAILS = frozenset(
    {
        "probe_proxy_sync",
        "probe_proxy_tcp_sync",
        "create_connection",
        "getaddrinfo",
        "gethostbyname",
        "urlopen",
        "urlretrieve",
        "read_file_byte_range",
        "open_local_url_safely",
        "validate_public_http_url",
        "download_pack_sync",
        "_urllib_get_sync",
    }
)

_BLOCKING_FULL_NAMES = frozenset(
    {
        "socket.create_connection",
        "socket.socket",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "urllib.request.urlopen",
        "urllib.request.urlretrieve",
        "urllib.request.build_opener",
        "time.sleep",
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.check_output",
        "subprocess.check_call",
        "subprocess.call",
        "os.system",
        "os.popen",
        "httpx.get",
        "httpx.post",
        "httpx.put",
        "httpx.delete",
        "httpx.head",
        "httpx.patch",
        "httpx.request",
        "httpx.stream",
        "httpx.Client",
    }
)

_BLOCKING_PREFIXES = ("requests.", "http.client.")

# Direct synchronous filesystem / SQLite primitives forbidden inside non-test async def
_DIRECT_FS_SQLITE_TAILS = frozenset(
    {
        "read_bytes",
        "write_bytes",
        "read_text",
        "write_text",
        "exists",
        "is_file",
        "is_dir",
        "stat",
        "lstat",
        "iterdir",
        "glob",
        "rglob",
        "mkdir",
        "unlink",
        "rmdir",
        "rename",
        "touch",
        "chmod",
        "listdir",
        "makedirs",
        "scandir",
        "walk",
        "copy2",
        "copyfile",
        "rmtree",
    }
)

_DIRECT_FS_SQLITE_FULL = frozenset(
    {
        "open",
        "sqlite3.connect",
        "os.path.exists",
        "os.path.isfile",
        "os.path.isdir",
        "os.path.getsize",
        "os.stat",
        "os.listdir",
        "os.makedirs",
        "os.remove",
        "os.unlink",
        "os.replace",
        "os.rename",
        "shutil.copy",
        "shutil.copy2",
        "shutil.copyfile",
        "shutil.rmtree",
        "shutil.move",
        "Path.open",
    }
)

# Known synchronous file / SQLite / heavy-IO helper functions across the codebase
_SYNC_IO_HELPER_TAILS = frozenset(
    {
        "_read_image_by_key",
        "_write_image_by_key",
        "_load_scene_edit_base_bytes",
        "_coerce_image_bytes",
        "_resolve_scene_art_entry",
        "get_scene_art_info",
        "get_scene_art_capabilities",
        "get_studio_capabilities",
        "_record_backdrop_version",
        "update_backdrop_state",
        "_read_role_appearance_hints",
        "_read_today_outfit",
        "_read_current_room_visual_details",
        "_read_scene_meta",
        "_find_image_by_key",
        "_load_history_index",
        "get_map_art_bytes",
        "resolve_active_context",
        "_resolve_target_indoor_space",
        "_resolve_indoor_for_place",
        "get_art_job",
        "get_ui_prefs",
        "get_scene_art_framing",
        "record_album_entry",
        "static_etag",
        "_partial_size",
        "search_cities",
        "get_weather_sync",
        "claim_image",
        "arrival_log",
        "_resolve_upstream",
        "_public_config",
        "get_laya_decision_port",
        "_resolve_laya_decision_port",
        "_window_target",
    }
)

_SYNC_IO_HELPER_SUFFIXES = (
    "MediaTarget.resolve",
    "journey_receipts.resolve",
    "offline_packs.update_settings",
)


def _iter_all_python_files() -> list[Path]:
    files: list[Path] = []
    for path in sorted(PLUGIN_ROOT.rglob("*.py")):
        rel_parts = path.relative_to(PLUGIN_ROOT).parts
        if any(part in _SKIP_DIR_PARTS for part in rel_parts):
            continue
        files.append(path)
    return files


def _iter_prod_python_files() -> list[Path]:
    files: list[Path] = []
    for path in _iter_all_python_files():
        rel_parts = path.relative_to(PLUGIN_ROOT).parts
        if "tests" in rel_parts or path.name.startswith("test_"):
            continue
        files.append(path)
    return files


def _call_dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _call_dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _is_offload_wrapper(dotted: str) -> bool:
    return (
        dotted in {"asyncio.to_thread", "loop.run_in_executor", "_stage_io"}
        or dotted.endswith(".run_in_executor")
    )


def _is_forbidden_blocking_call(dotted: str) -> bool:
    if not dotted:
        return False
    tail = dotted.split(".")[-1]
    if dotted in _BLOCKING_FULL_NAMES or dotted in _DIRECT_FS_SQLITE_FULL:
        return True
    if any(dotted.startswith(prefix) for prefix in _BLOCKING_PREFIXES):
        return True
    if tail in _BLOCKING_CALL_TAILS or tail in _DIRECT_FS_SQLITE_TAILS or tail in _SYNC_IO_HELPER_TAILS:
        return True
    if ".storage." in dotted:
        return True
    if any(dotted == suf or dotted.endswith("." + suf) for suf in _SYNC_IO_HELPER_SUFFIXES):
        return True
    return False


# ---------------------------------------------------------------------------
# 1. cloud.astrbot.app Static Compliance Guardrails (FULL REPO incl. tests/)
# ---------------------------------------------------------------------------
def test_cloud_astrbot_app_zero_logging_print_dunder_del() -> None:
    all_files = _iter_all_python_files()
    prod_files = _iter_prod_python_files()
    assert len(prod_files) >= 50, f"Expected full repo Python scan, got only {len(prod_files)} prod files"
    assert len(all_files) > len(prod_files), "Expected tests/ Python files to be included in compliance scan"

    logging_hits: list[str] = []
    print_hits: list[str] = []
    del_hits: list[str] = []

    for path in all_files:
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "logging":
                        logging_hits.append(f"{rel}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "logging":
                    logging_hits.append(f"{rel}:{node.lineno} from {node.module}")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id == "print":
                    print_hits.append(f"{rel}:{node.lineno} print()")
                elif isinstance(node.func, ast.Attribute) and node.func.attr in {"getLogger", "basicConfig"}:
                    logging_hits.append(f"{rel}:{node.lineno} .{node.func.attr}()")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__del__":
                del_hits.append(f"{rel}:{node.lineno} def __del__")

    assert logging_hits == [], f"Forbidden stdlib logging usage found across repo: {logging_hits}"
    assert print_hits == [], f"Forbidden print() calls found across repo (including tests/): {print_hits}"
    assert del_hits == [], f"Forbidden __del__ finalizers found across repo: {del_hits}"


# ---------------------------------------------------------------------------
# 2. Event-Loop Blocking-I/O AST Guardrails
# ---------------------------------------------------------------------------
def test_zero_direct_blocking_io_calls_inside_async_defs() -> None:
    violations: list[str] = []

    for path in _iter_prod_python_files():
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)

        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue

            def _scan_direct(cur: ast.AST, fn_name: str = node.name) -> None:
                for child in ast.iter_child_nodes(cur):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(child, ast.Call):
                        dotted = _call_dotted_name(child.func)
                        if _is_offload_wrapper(dotted):
                            # First positional arg is a callable reference passed to worker thread;
                            # still scan remaining arguments for inline blocking calls.
                            for arg in child.args[1:]:
                                _scan_direct(arg, fn_name)
                            for kw in child.keywords:
                                _scan_direct(kw.value, fn_name)
                            continue
                        if _is_forbidden_blocking_call(dotted):
                            violations.append(f"{rel}:{child.lineno} ({fn_name}) -> {dotted}")
                        elif dotted == "get_engine_status" or dotted.endswith(".get_engine_status"):
                            violations.append(f"{rel}:{child.lineno} ({fn_name}) -> {dotted} (use aget_engine_status)")
                    _scan_direct(child, fn_name)

            _scan_direct(node)

            # Also disallow calling sync get_engine_status inside nested closures of an async def
            for nested in ast.walk(node):
                if isinstance(nested, ast.FunctionDef):
                    for sub in ast.walk(nested):
                        if isinstance(sub, ast.Call):
                            dotted = _call_dotted_name(sub.func)
                            if dotted == "get_engine_status" or dotted.endswith(".get_engine_status"):
                                violations.append(
                                    f"{rel}:{sub.lineno} ({node.name} > {nested.name}) -> {dotted} (use aget_engine_status)"
                                )

    assert violations == [], f"Blocking I/O or sync get_engine_status inside async def: {violations}"


# Narrow allowlist for sync helpers that either never touch disk on the async call path
# (e.g. _to_dashboard_response after kind=='file' is handled in _to_dashboard_response_async),
# schedule async work on the running loop (emit_memory_capsule / schedule_prewarm_active_city_edges),
# or run once during standalone CLI bootstrap before the server starts (standalone_data_dir).
_TRANSITIVE_ASYNC_SAFE_ALLOWLIST = frozenset(
    {
        "get", "set", "pop", "update", "clear", "close", "open", "keys", "values", "items",
        "start", "stop", "run", "read", "write", "flush", "send", "put", "delete", "list",
        "add", "remove", "append", "extend", "copy", "format", "join", "split", "strip",
        "replace", "match", "search", "sub", "encode", "decode", "loads", "dumps",
        "info", "debug", "warning", "error", "exception", "cancel", "done", "result",
        "to_dict", "from_dict", "to_json", "as_posix", "resolve", "relative_to",
        "current", "_retire",
        "publish_sse_event", "_schedule_broadcast", "emit_memory_capsule", "_emit_arrival_capsule_payload",
        "schedule_prewarm_active_city_edges", "resolve_canonical_role_id", "private_owner",
        "is_connected", "get_backend_availability", "_is_llm_refine_available",
        "_is_image_backend_patched", "_resolve_role_display_timezone", "_user_home_dict",
        "_to_dashboard_response", "standalone_data_dir",
        # Async methods whose name collides with a sync helper on a different class:
        "on_presence_interaction", "update_settings",
    }
)


def test_zero_transitive_sync_file_or_sqlite_helpers_inside_async_defs() -> None:
    """Dynamically discover all sync helpers performing FS/SQLite I/O and forbid direct async calls."""
    prod_files = _iter_prod_python_files()
    parsed: list[tuple[str, ast.AST]] = []
    direct_io_sync_funcs: set[str] = set()

    for path in prod_files:
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        parsed.append((rel, tree))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    dotted = _call_dotted_name(sub.func)
                    tail = dotted.split(".")[-1] if dotted else ""
                    if (
                        dotted in _DIRECT_FS_SQLITE_FULL
                        or tail in _DIRECT_FS_SQLITE_TAILS
                        or ".storage." in dotted
                    ):
                        direct_io_sync_funcs.add(node.name)
                        break

    assert len(direct_io_sync_funcs) >= 30, "Expected transitive scanner to discover sync I/O helpers"

    violations: list[str] = []
    for rel, tree in parsed:
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue

            def _scan_transitive(cur: ast.AST, fn_name: str = node.name) -> None:
                for child in ast.iter_child_nodes(cur):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        continue
                    if isinstance(child, ast.Call):
                        dotted = _call_dotted_name(child.func)
                        if _is_offload_wrapper(dotted):
                            for arg in child.args[1:]:
                                _scan_transitive(arg, fn_name)
                            for kw in child.keywords:
                                _scan_transitive(kw.value, fn_name)
                            continue
                        tail = dotted.split(".")[-1] if dotted else ""
                        if tail in direct_io_sync_funcs and tail not in _TRANSITIVE_ASYNC_SAFE_ALLOWLIST:
                            violations.append(f"{rel}:{child.lineno} ({fn_name}) -> {dotted}")
                    _scan_transitive(child, fn_name)

            _scan_transitive(node)

    assert violations == [], f"Transitive sync file/SQLite helper called inside async def: {violations}"


def test_get_engine_status_defaults_safe_and_never_calls_sync_probe() -> None:
    # 1) Runtime signature check: allow_probe MUST default to False
    sig = inspect.signature(GeoGateway.get_engine_status)
    assert "allow_probe" in sig.parameters
    assert sig.parameters["allow_probe"].default is False

    # 2) AST body check: get_engine_status & _build_engine_status_sync NEVER call probe_proxy_sync
    geo_path = PLUGIN_ROOT / "core" / "geo_gateway.py"
    tree = ast.parse(geo_path.read_text(encoding="utf-8"), filename=str(geo_path))
    target_methods = {"get_engine_status", "_build_engine_status_sync"}
    found_methods: set[str] = set()
    forbidden_hits: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in target_methods:
            found_methods.add(node.name)
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    dotted = _call_dotted_name(sub.func)
                    if _is_offload_wrapper(dotted):
                        continue
                    tail = dotted.split(".")[-1] if dotted else ""
                    if tail in {"probe_proxy_sync", "probe_proxy_tcp_sync", "create_connection"}:
                        forbidden_hits.append(f"core/geo_gateway.py:{sub.lineno} ({node.name}) -> {dotted}")

    assert found_methods == target_methods
    assert forbidden_hits == [], f"Sync proxy probe call found in get_engine_status path: {forbidden_hits}"

    # 3) Every production call site of get_engine_status NEVER passes allow_probe=True
    sync_probe_callers: list[str] = []
    for path in _iter_prod_python_files():
        rel = path.relative_to(PLUGIN_ROOT).as_posix()
        ptree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(ptree):
            if isinstance(node, ast.Call):
                dotted = _call_dotted_name(node.func)
                if dotted == "get_engine_status" or dotted.endswith(".get_engine_status"):
                    for kw in node.keywords:
                        if kw.arg == "allow_probe":
                            if not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                                sync_probe_callers.append(f"{rel}:{node.lineno} allow_probe={ast.unparse(kw.value)}")
    assert sync_probe_callers == [], f"Production get_engine_status call enables sync probing: {sync_probe_callers}"


# ---------------------------------------------------------------------------
# 3. Runtime Non-Blocking Verification
# ---------------------------------------------------------------------------
def test_runtime_engine_status_bootstrap_state_and_device_sync_never_block_loop(tmp_path: Path) -> None:
    async def _run() -> None:
        svc = MapCompanionService(
            plugin_root=PLUGIN_ROOT,
            data_dir=tmp_path / "map_data",
            offline_weather_only=True,
            config={"enable_online_routing": False, "proxy_url": "http://127.0.0.1:17890"},
        )
        try:
            main_thread = threading.current_thread()
            probe_threads: list[threading.Thread] = []

            def _slow_tcp_probe(proxy_url: str, *, timeout: float = 0.4) -> bool:
                probe_threads.append(threading.current_thread())
                time.sleep(0.16)
                return True

            # (a) Sync get_engine_status(allow_probe=False and allow_probe=True) NEVER blocks synchronously
            with patch("core.geo_gateway.probe_proxy_tcp_sync", side_effect=_slow_tcp_probe):
                t0 = time.monotonic()
                st_default = svc.geo_gateway.get_engine_status()
                st_bg = svc.geo_gateway.get_engine_status(allow_probe=True)
                elapsed_sync = time.monotonic() - t0
                assert elapsed_sync < 0.08, f"Sync get_engine_status blocked for {elapsed_sync:.3f}s"
                assert st_default["proxy_configured"] is True
                assert st_bg["proxy_configured"] is True

            # Reset probe cache so aget_engine_status / get_bootstrap / get_state actually run the slow probe
            await svc.geo_gateway.shutdown_probes()
            svc.geo_gateway.resume_probes()
            probe_threads.clear()

            # (b) aget_engine_status(allow_probe=True) runs probe off-loop while event-loop heartbeat ticks!
            with patch("core.geo_gateway.probe_proxy_tcp_sync", side_effect=_slow_tcp_probe):
                ticks = 0
                stop_ticks = False

                async def _heartbeat() -> None:
                    nonlocal ticks
                    while not stop_ticks:
                        await asyncio.sleep(0.015)
                        ticks += 1

                hb = asyncio.create_task(_heartbeat())
                try:
                    status = await svc.geo_gateway.aget_engine_status(allow_probe=True)
                finally:
                    stop_ticks = True
                    await hb

                assert status["proxy_reachable"] is True
                assert ticks >= 3, f"Event loop blocked during aget_engine_status (only {ticks} heartbeat ticks)"
                assert probe_threads and all(t is not main_thread for t in probe_threads)

            # (c) get_bootstrap() & get_state() offload proxy probe cleanly without blocking the event loop
            await svc.geo_gateway.shutdown_probes()
            svc.geo_gateway.resume_probes()
            probe_threads.clear()

            with patch("core.geo_gateway.probe_proxy_tcp_sync", side_effect=_slow_tcp_probe):
                ticks = 0
                stop_ticks = False

                async def _hb_boot() -> None:
                    nonlocal ticks
                    while not stop_ticks:
                        await asyncio.sleep(0.015)
                        ticks += 1

                hb = asyncio.create_task(_hb_boot())
                try:
                    boot = await svc.get_bootstrap()
                    state = await svc.get_state()
                finally:
                    stop_ticks = True
                    await hb

                assert boot["engine_status"]["proxy_reachable"] is True
                assert state["engine_status"]["proxy_reachable"] is True
                assert ticks >= 3, f"Event loop blocked during get_bootstrap/get_state (only {ticks} ticks)"
                assert probe_threads and all(t is not main_thread for t in probe_threads)

            # (d) update_user_device_context (defer_io=True and defer_io=False) NEVER invokes probe_proxy_sync
            def _forbid_probe(*args, **kwargs) -> bool:
                raise AssertionError("probe_proxy_sync must NEVER be invoked from user_device_sync")

            with patch.object(svc.geo_gateway, "probe_proxy_sync", side_effect=_forbid_probe):
                r1 = svc.update_user_device_context(
                    {
                        "available": True,
                        "location": {"available": True, "lat": 31.2304, "lng": 121.4737, "city": "上海"},
                    },
                    defer_io=False,
                )
                r2 = svc.update_user_device_context(None, defer_io=True)
                await asyncio.to_thread(svc.flush_pending_device_io)
                assert r1["accepted"] is True
                assert r2["accepted"] is True
        finally:
            await svc.stop_background_loop()
            svc.close()

    asyncio.run(_run())


def test_h_offline_pmtiles_offloads_byte_range_read_off_event_loop(tmp_path: Path) -> None:
    async def _run() -> None:
        pmtiles_file = tmp_path / "sample.pmtiles"
        pmtiles_file.write_bytes(b"PMTiles" + b"\x00" * 1024)
        main_thread = threading.current_thread()
        read_threads: list[threading.Thread] = []

        from core.offline_packs import read_file_byte_range as real_read

        def _tracked_read(file_path, start, end):
            read_threads.append(threading.current_thread())
            return real_read(file_path, start, end)

        fake_ctx = RouterContext(
            SimpleNamespace(
                service=SimpleNamespace(
                    offline_packs=SimpleNamespace(get_pmtiles_file=lambda pack_id, ver="": pmtiles_file)
                ),
                plugin_root=PLUGIN_ROOT,
            )
        )
        req = NeutralRequest(
            transport="standalone",
            method="GET",
            path_params={"pack_id": "sample_pack"},
            headers={"Range": "bytes=0-6"},
        )
        with patch("transport.handlers_indoor.read_file_byte_range", side_effect=_tracked_read):
            res = await h_offline_pmtiles(fake_ctx, req)

        assert res.status == 206
        assert res.body == b"PMTiles"
        assert read_threads and all(t is not main_thread for t in read_threads)

    asyncio.run(_run())


def test_dark_style_strips_wood_pattern_and_sets_road_label_spacing(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        upstream_style = {
            "version": 8,
            "sources": {"openmaptiles": {"type": "vector", "url": "https://tiles.openfreemap.org/planet"}},
            "layers": [
                {
                    "id": "landcover_wood",
                    "type": "fill",
                    "source": "openmaptiles",
                    "source-layer": "landcover",
                    "paint": {"fill-pattern": "wood-pattern", "fill-opacity": 0.4},
                },
                {
                    "id": "landcover_wood_expr",
                    "type": "fill",
                    "source": "openmaptiles",
                    "source-layer": "landcover",
                    "paint": {"fill-pattern": ["step", ["zoom"], "wood-pattern", 12, "wood-pattern"]},
                },
                {
                    "id": "road_name_minor",
                    "type": "symbol",
                    "source": "openmaptiles",
                    "source-layer": "transportation_name",
                    "layout": {"text-field": "{name}", "text-size": 10},
                    "paint": {"text-color": "#333333"},
                },
                {
                    "id": "road_name_custom_spacing",
                    "type": "symbol",
                    "source": "openmaptiles",
                    "source-layer": "transportation_name",
                    "layout": {
                        "text-field": "{name}",
                        "text-size": 11,
                        "symbol-spacing": 500,
                        "text-padding": 8,
                    },
                    "paint": {"text-color": "#333333"},
                },
            ],
        }
        dark_out = svc.geo_gateway._enhance_openfreemap_style(
            upstream_style,
            theme_id="starlight_blueprint",
            tile_base_url="/api",
            style_mode="night",
        )
        by_id = {lyr["id"]: lyr for lyr in dark_out["layers"] if isinstance(lyr, dict) and "id" in lyr}
        assert "fill-pattern" not in by_id["landcover_wood"]["paint"]
        assert by_id["landcover_wood"]["paint"].get("fill-color")
        assert "fill-pattern" not in by_id["landcover_wood_expr"]["paint"]
        assert by_id["landcover_wood_expr"]["paint"].get("fill-color")

        minor_layout = by_id["road_name_minor"]["layout"]
        assert minor_layout["text-size"] == 13
        assert minor_layout["symbol-spacing"] == 340
        assert minor_layout["text-padding"] == 4

        # Existing explicit values must be preserved via setdefault
        custom_layout = by_id["road_name_custom_spacing"]["layout"]
        assert custom_layout["symbol-spacing"] == 500
        assert custom_layout["text-padding"] == 8
    finally:
        svc.close()


def test_event_broadcast_and_sanitize_zero_sync_sqlite_on_event_loop(tmp_path: Path) -> None:
    """Event emission, weather sync broadcast, and group sanitization must NEVER execute SQLite get_place on the asyncio loop."""
    import threading
    from unittest.mock import AsyncMock, patch
    from core.world_models import PlaceNode

    async def _run() -> None:
        svc = MapCompanionService(
            plugin_root=PLUGIN_ROOT,
            data_dir=tmp_path / "loop_sqlite_guard",
            offline_weather_only=True,
            config={"enable_online_routing": False},
        )
        try:
            rid, world, _, place = svc.resolve_active_context()
            wish = PlaceNode(
                place_id="p_wish_loop_guard",
                world_id=world.world_id,
                name="秘密花园",
                city="秘密城",
                kind="wishlist",
                lat=35.68,
                lng=139.76,
            )
            svc.storage.upsert_place(wish)

            loop_tid = threading.get_ident()
            hits: list[tuple[str, str]] = []
            orig_get_place = svc.storage.get_place

            def _guarded_get_place(wid: str, pid: str):
                if threading.get_ident() == loop_tid:
                    hits.append((wid, pid))
                return orig_get_place(wid, pid)

            with (
                patch.object(svc.storage, "get_place", side_effect=_guarded_get_place),
                patch.object(svc.weather_service, "_fetch_open_meteo_coalesced", AsyncMock(return_value=(None, 0.0))),
            ):
                await svc.sync_weather_now(role_id=rid, scope="private")
                await svc.broadcast_event(
                    "scene_update",
                    {"world_id": world.world_id, "role_id": rid, "presence": {"world_id": world.world_id, "current_place_id": place.place_id}},
                )
                svc._schedule_broadcast(
                    "presence_tick",
                    {"world_id": world.world_id, "role_id": rid, "presence": {"world_id": world.world_id, "current_place_id": wish.place_id}},
                )
                svc.publish_sse_event(
                    "presence_updated",
                    {"world_id": world.world_id, "role_id": rid, "presence": {"world_id": world.world_id, "current_place_id": place.place_id}},
                )
                sanitized = svc.sanitize_event_for_scope(
                    "presence_updated",
                    {"world_id": world.world_id, "presence": {"world_id": world.world_id, "current_place_id": wish.place_id}},
                    scope_kind="group",
                )
                assert sanitized is not None and sanitized["presence"]["current_place_id"] == ""
                await asyncio.sleep(0)

            assert hits == [], f"Sync storage.get_place executed on asyncio event loop: {hits}"
        finally:
            svc.close()

    asyncio.run(_run())
