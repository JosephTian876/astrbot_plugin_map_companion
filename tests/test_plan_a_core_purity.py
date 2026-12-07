"""Plan-A M3: ``core/**`` must stay pure (stdlib + core-only).

AST-scans EVERY ``core/**/*.py`` and asserts zero imports of ``astrbot``, ``aiohttp``,
``quart``, ``httpx`` or ``bridges`` -- including relative ``..bridges`` escapes and
``importlib.import_module(...)`` / ``__import__(...)`` / ``find_spec(...)`` string tricks.
Also verifies the pure-stdlib HTTP fallback and that ``bridges`` installs the pooled
aiohttp transport so runtime behaviour is unchanged.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FORBIDDEN_ROOTS: frozenset[str] = frozenset({"astrbot", "aiohttp", "quart", "httpx", "bridges"})
_DYNAMIC_IMPORT_FUNCS: frozenset[str] = frozenset({"import_module", "__import__", "find_spec", "spec_from_file_location"})


def _resolve_relative(pkg_parts: tuple[str, ...], level: int, module: str | None) -> list[str] | None:
    """Resolve ``from <dots><module>`` against the file's package (relative to plugin root).

    Returns absolute dotted parts relative to the plugin root, or ``None`` when the import
    escapes above the plugin root entirely (also treated as a violation).
    """
    if level <= 0:
        return (module or "").split(".") if module else []
    keep = len(pkg_parts) - (level - 1)
    if keep < 0:
        return None
    base = list(pkg_parts[:keep])
    if module:
        base.extend(module.split("."))
    return base


def _violations_in_source(source: str, rel_path: str) -> list[str]:
    tree = ast.parse(source, filename=rel_path)
    parts = Path(rel_path).with_suffix("").parts
    pkg_parts = tuple(parts[:-1]) if parts[-1] != "__init__" else tuple(parts[:-1])
    out: list[str] = []

    def _check_abs(dotted: list[str], lineno: int, what: str) -> None:
        if dotted and dotted[0] in FORBIDDEN_ROOTS:
            out.append(f"{rel_path}:{lineno}: {what}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _check_abs(alias.name.split("."), node.lineno, f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                _check_abs((node.module or "").split("."), node.lineno, f"from {node.module} import ...")
                continue
            resolved = _resolve_relative(pkg_parts, node.level, node.module)
            dots = "." * node.level
            if resolved is None:
                out.append(f"{rel_path}:{node.lineno}: relative import escapes plugin root: from {dots}{node.module or ''}")
                continue
            if resolved:
                _check_abs(resolved, node.lineno, f"from {dots}{node.module or ''} import ...")
            else:
                # ``from .. import bridges`` at plugin root level
                for alias in node.names:
                    _check_abs([alias.name], node.lineno, f"from {dots} import {alias.name}")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
            if name not in _DYNAMIC_IMPORT_FUNCS or not node.args:
                continue
            arg0 = node.args[0]
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                target = arg0.value.strip()
                if target.startswith("."):
                    level = len(target) - len(target.lstrip("."))
                    resolved = _resolve_relative(pkg_parts, level, target.lstrip(".") or None)
                    if resolved is None:
                        out.append(f"{rel_path}:{node.lineno}: dynamic relative import escapes root: {target!r}")
                    else:
                        _check_abs(resolved, node.lineno, f"{name}({target!r})")
                else:
                    _check_abs(target.split("."), node.lineno, f"{name}({target!r})")
            elif name in {"import_module", "__import__"}:
                out.append(f"{rel_path}:{node.lineno}: non-literal dynamic {name}(...) is not allowed in core/")
    return out


def _core_files() -> list[Path]:
    files = sorted(p for p in CORE.rglob("*.py") if "__pycache__" not in p.parts)
    assert len(files) >= 30, f"core/ scan found suspiciously few files: {len(files)}"
    return files


def test_core_has_zero_forbidden_imports() -> None:
    violations: list[str] = []
    for path in _core_files():
        rel = path.relative_to(ROOT).as_posix()
        violations.extend(_violations_in_source(path.read_text(encoding="utf-8"), rel))
    assert violations == [], "core/ must stay pure:\n" + "\n".join(violations)


def test_scanner_catches_every_trick() -> None:
    cases = {
        "import aiohttp": 1,
        "import httpx as hx": 1,
        "import quart.app": 1,
        "from astrbot.api import star": 1,
        "from bridges.http_transport import install_default_http_transport": 1,
        "from ..bridges import web_server": 1,
        "from .. import bridges": 1,
        "from ...bridges import x": 1,  # from core/services/ -> root/bridges
        "import importlib\nimportlib.import_module('aiohttp')": 1,
        "from importlib import import_module\nimport_module('..bridges.tunnel', __package__)": 1,
        "__import__('httpx')": 1,
        "import importlib.util\nimportlib.util.find_spec('astrbot')": 1,
        "import importlib\nname = 'aio' + 'http'\nimportlib.import_module(name)": 1,
        "from . import storage\nfrom .world_models import World\nimport json, sqlite3": 0,
        "from ..core import proxy_config": 0,
        "import importlib\nimportlib.import_module('json')": 0,
    }
    for src, expected in cases.items():
        rel = "core/services/demo.py" if "..." in src else "core/demo.py"
        got = _violations_in_source(src, rel)
        assert len(got) == expected, f"{src!r} -> {got}"
    # ``from ..`` from core/demo.py resolves to the plugin root; ``from ...`` escapes it.
    assert _violations_in_source("from ...x import y", "core/demo.py")


def test_importing_every_core_module_loads_no_forbidden_package() -> None:
    mods = []
    for path in _core_files():
        rel = path.relative_to(ROOT).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        mods.append(".".join(parts))
    script = (
        "import importlib, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        f"for m in {mods!r}:\n"
        "    importlib.import_module(m)\n"
        f"bad = sorted(k for k in sys.modules if k.split('.')[0] in {sorted(FORBIDDEN_ROOTS)!r})\n"
        "print('BAD=' + ','.join(bad))\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=180, cwd=str(ROOT))
    assert proc.returncode == 0, proc.stderr[-4000:]
    assert "BAD=\n" in proc.stdout or proc.stdout.strip().endswith("BAD="), proc.stdout[-2000:]


def test_proxy_config_keeps_user_agent_and_has_no_third_party_http() -> None:
    text = (CORE / "proxy_config.py").read_text(encoding="utf-8")
    assert "AstrBotMapCompanion/" in text
    from core import proxy_config

    assert not hasattr(proxy_config, "aiohttp")
    assert not hasattr(proxy_config, "httpx")
    assert callable(proxy_config.set_http_transport)
    assert callable(proxy_config.reset_shared_http_clients)
    assert callable(proxy_config.close_shared_http_clients)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:  # silence
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/redir"):
            self.send_response(302)
            self.send_header("Location", "https://tiles.openfreemap.org/planet")
            self.end_headers()
            return
        if self.path.startswith("/missing"):
            body = b"nope"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = f"UA={self.headers.get('User-Agent')};path={self.path}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/x-test")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def local_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_stdlib_urllib_fallback_when_no_transport_installed(local_server: str) -> None:
    from core import proxy_config

    previous = proxy_config.set_http_transport(None)
    try:
        assert isinstance(proxy_config.get_http_transport(), proxy_config.StdlibHttpTransport)

        async def _run():
            ok = await proxy_config.http_get_bytes(f"{local_server}/hello", params={"a": "1"}, timeout_seconds=3.0)
            missing = await proxy_config.http_get_bytes(f"{local_server}/missing", timeout_seconds=3.0)
            redir = await proxy_config.http_get_bytes(f"{local_server}/redir", timeout_seconds=3.0)
            with pytest.raises(RuntimeError):
                await proxy_config.http_get_bytes(f"{local_server}/hello", max_bytes=4, timeout_seconds=3.0)
            with pytest.raises(RuntimeError, match="SOCKS5"):
                await proxy_config.StdlibHttpTransport().fetch(
                    "https://example.org/", params=None, headers={}, proxy="socks5://127.0.0.1:1080",
                    timeout_seconds=1.0, max_bytes=10, auto_decompress=True,
                )
            await proxy_config.reset_shared_http_clients()
            return ok, missing, redir

        ok, missing, redir = asyncio.run(_run())
        status, body, ctype = ok
        assert status == 200
        assert ctype == "text/x-test"
        assert body.startswith(f"UA={proxy_config.DEFAULT_USER_AGENT};".encode())
        assert b"path=/hello?a=1" in body
        assert missing[0] == 404 and missing[1] == b"nope"
        # Redirects are never auto-followed by the transport (policy decides; disabled by default)
        assert redir[0] == 302
    finally:
        proxy_config.set_http_transport(previous)


def test_bridges_install_pooled_aiohttp_transport() -> None:
    from core import proxy_config
    import bridges  # noqa: F401  (package import installs the transport)
    from bridges import http_transport

    assert isinstance(proxy_config.get_installed_http_transport(), http_transport.AiohttpHttpTransport)
    previous = proxy_config.set_http_transport(None)
    try:
        assert http_transport.install_default_http_transport() is proxy_config.get_installed_http_transport()
    finally:
        proxy_config.set_http_transport(previous)
    with pytest.raises(TypeError):
        proxy_config.set_http_transport(object())
