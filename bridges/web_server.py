"""Standalone ``aiohttp`` HTTP + WebSocket server for astrbot_plugin_map_companion.

Serves (every route is declared ONCE in ``transport/http_router.py::ROUTES``):
- Static frontend pages from ``pages/陪伴地图/`` (including ``vendor/``, ``styles/``, ``js/``)
- ``GET /health``
- ``WS  /ws`` real-time push (``presence_tick``, ``scene_update``, ``photo_pinned``, ``memory_added``, ``quota_update``)
- Full REST API ``/api/*`` matching ``docs/API_CONTRACT.md`` 100%
- Local open-tile LRU proxy ``/api/tiles/{source}/{z}/{x}/{y}`` (+ ``/tiles/...`` alias)
- MapLibre GL v5 Style JSON ``/api/tile-style/{theme}``
- Offline GeoJSON ``/api/offline-geo``
- Port auto-fallback across ``port .. port + 10`` on ``EADDRINUSE``

This module is only the aiohttp ADAPTER: it translates ``aiohttp.web.Request`` into a
framework-neutral :class:`transport.http_core.NeutralRequest`, dispatches to the shared handler
and converts the neutral :class:`HttpResult` back. WebSocket + SSE streaming stay adapter-side.
"""

from __future__ import annotations

import asyncio
import errno
import hmac
import json
import os
import secrets
import sys  # noqa: F401 - tests patch ``bridges.web_server.sys.platform`` for the headless opener
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp
from aiohttp import WSMsgType, web

from . import diagnostics

try:
    from ..core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port
    from ..core.map_service import MapCompanionService
    from ..core.sse_hub import DEFAULT_HEARTBEAT_SECONDS, extract_sse_frame_seq, format_sse_comment, format_sse_frame
    from ..transport.http_core import (
        STANDALONE,
        HttpResult,
        NeutralRequest,
        RouterContext,
        Upload,
        effective_request_scope,
    )
    from ..transport.pack_upload import MAX_IMPORT_BODY_BYTES, spool_pack
    from ..transport.loopback import is_strict_loopback_request, open_local_url_safely
except ImportError:
    from core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port
    from core.map_service import MapCompanionService
    from core.sse_hub import DEFAULT_HEARTBEAT_SECONDS, extract_sse_frame_seq, format_sse_comment, format_sse_frame
    from transport.http_core import (
        STANDALONE,
        HttpResult,
        NeutralRequest,
        RouterContext,
        Upload,
        effective_request_scope,
    )
    from transport.pack_upload import MAX_IMPORT_BODY_BYTES, spool_pack
    from transport.loopback import is_strict_loopback_request, open_local_url_safely

from .avatar_bridge import CharacterAvatarBridge, UserAvatarBridge
from .brand_icon_bridge import BrandIconBridge
from .scene_art_bridge import SceneArtBridge
from .tunnel import QuickTunnelManager

__all__ = [
    "AUTH_COOKIE_NAME",
    "AUTH_TOKEN_FILENAME",
    "AUTH_TOKEN_HEADER",
    "DEFAULT_STANDALONE_PORT",
    "MapWebServer",
    "extract_auth_token_from_request",
    "is_loopback_origin",
    "is_strict_loopback_request",
    "load_or_create_auth_token",
    "normalize_origin",
    "open_local_url_safely",
    "resolve_standalone_port",
    "to_aiohttp_response",
]

AUTH_COOKIE_NAME = "mc_standalone_session"
AUTH_TOKEN_HEADER = "X-Map-Companion-Token"
AUTH_TOKEN_FILENAME = ".standalone_auth_token"

_HEALTH_PATHS: frozenset[str] = frozenset({"/health", "/api/health"})
_PAGE_ENTRY_PATHS: frozenset[str] = frozenset({"/", "/index.html"})
_LOOPBACK_ORIGIN_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_CORS_ALLOW_METHODS = "GET, HEAD, POST, PUT, DELETE, OPTIONS"
_CORS_ALLOW_HEADERS = "Content-Type, Accept, Authorization, X-Requested-With, X-Map-Companion-Token, Range, If-None-Match"
_CORS_EXPOSE_HEADERS = "Content-Range, Accept-Ranges, Content-Length, ETag, Content-Encoding"
_SSE_DISCONNECT_ERRORS: tuple[type[BaseException], ...] = (
    asyncio.CancelledError,
    ConnectionResetError,
    BrokenPipeError,
    getattr(aiohttp, "ClientConnectionResetError", ConnectionResetError),
    getattr(aiohttp, "ClientConnectionError", ConnectionError),
    RuntimeError,
    OSError,
)


def normalize_origin(raw: str | None) -> str:
    """Normalize an HTTP(S) Origin/URL to canonical ``scheme://host[:port]`` (empty if invalid)."""
    text = str(raw or "").strip()
    if not text or text.lower() == "null":
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return ""
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    default_port = 80 if scheme == "http" else 443
    formatted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    if port is not None and port != default_port:
        return f"{scheme}://{formatted_host}:{port}"
    return f"{scheme}://{formatted_host}"


def is_loopback_origin(origin: str | None) -> bool:
    """Return True iff ``origin`` is an HTTP(S) loopback origin (127.0.0.1 / localhost / ::1)."""
    norm = normalize_origin(origin)
    if not norm:
        return False
    host = (urlsplit(norm).hostname or "").strip().lower()
    if host in _LOOPBACK_ORIGIN_HOSTS:
        return True
    if host.startswith("127."):
        parts = host.split(".")
        return len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts)
    return False


def load_or_create_auth_token(data_dir: Path, configured_token: str | None = None) -> str:
    """Load an existing per-install standalone auth token or persist a fresh 256-bit token."""
    explicit = str(configured_token or "").strip()
    if explicit:
        return explicit
    token_path = Path(data_dir) / AUTH_TOKEN_FILENAME
    try:
        if token_path.is_file():
            saved = token_path.read_text(encoding="utf-8").strip()
            if len(saved) >= 16:
                return saved
    except OSError:
        diagnostics.logger.debug("Could not read persisted standalone auth token at %s", token_path)
    token = secrets.token_urlsafe(32)
    try:
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(token, encoding="utf-8")
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    except OSError:
        diagnostics.logger.warning("Could not persist standalone auth token at %s; using ephemeral token", token_path)
    return token


def extract_auth_token_from_request(request: web.Request) -> tuple[str | None, str]:
    """Extract an auth token from Bearer header, custom token header, query string, or cookie."""
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok, "bearer"
    hdr_tok = (request.headers.get(AUTH_TOKEN_HEADER) or "").strip()
    if hdr_tok:
        return hdr_tok, "header"
    query_tok = (request.query.get("token") or "").strip()
    if query_tok:
        return query_tok, "query"
    cookie_tok = (request.cookies.get(AUTH_COOKIE_NAME) or "").strip()
    if cookie_tok:
        return cookie_tok, "cookie"
    return None, ""


def _append_vary_origin(resp: web.StreamResponse) -> None:
    existing = resp.headers.get("Vary", "")
    parts = [p.strip() for p in existing.split(",") if p.strip()]
    if not any(p.lower() == "origin" for p in parts):
        parts.append("Origin")
        resp.headers["Vary"] = ", ".join(parts)


def _router_module() -> Any:
    """Lazy import: ``transport.http_router`` imports bridge constants (avoids an import cycle)."""
    try:
        from ..transport import http_router
    except ImportError:
        from transport import http_router  # type: ignore[no-redef]
    return http_router


def to_aiohttp_response(result: HttpResult) -> web.StreamResponse:
    """Convert a neutral :class:`HttpResult` into the equivalent legacy aiohttp response."""
    headers = result.headers or None
    if result.kind == "json":
        return web.json_response(result.body, status=result.status, headers=headers)
    if result.kind == "bytes":
        if result.content_type is None:
            return web.Response(status=result.status, headers=headers, body=result.body)
        return web.Response(
            body=result.body,
            status=result.status,
            content_type=result.content_type,
            headers=headers,
        )
    if result.kind == "file":
        return web.FileResponse(Path(result.body), headers=headers)
    if result.kind == "text":
        return web.Response(text=str(result.body), status=result.status, content_type=result.content_type or "text/plain")
    raise ValueError(f"Unsupported neutral result kind: {result.kind!r}")


async def _read_multipart(
    request: web.Request,
    file_fields: tuple[str, ...],
    max_bytes: int | None,
    *,
    spool_dir: Path | None = None,
) -> Upload:
    """Stream multipart parts: text parts -> ``fields``; file part chunk-capped (spooled to disk when ``spool_dir`` set)."""
    if spool_dir is not None and (getattr(request, "content_length", None) or 0) > MAX_IMPORT_BODY_BYTES:
        return Upload(too_large=True)
    reader = await request.multipart()
    if spool_dir is not None:
        async def parts():
            async for part in reader:
                if not callable(getattr(part, "read_chunk", None)):
                    raise ValueError("拓展包不接受嵌套表单")
                yield part.name, part.filename, part.read_chunk

        return await spool_pack(parts(), file_fields, max_bytes, Path(spool_dir))
    upload = Upload()
    async for part in reader:
        if part.name in file_fields:
            upload.found = True
            upload.filename = part.filename
            if max_bytes is None:
                upload.data = await part.read(decode=False)
                continue
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    upload.too_large = True
                    upload.data = None
                    return upload
                chunks.append(chunk)
            upload.data = b"".join(chunks)
        elif part.name:
            try:
                text_val = (await part.text()).strip()
            except Exception:
                if part.name in ("scope", "scope_kind"):
                    upload.fields[part.name] = "group"
                continue
            if part.name in ("scope", "scope_kind"):
                prev = str(upload.fields.get(part.name) or "").strip().lower()
                if (prev and prev != "private") or (text_val and text_val.lower() != "private"):
                    upload.fields[part.name] = "group"
                else:
                    upload.fields[part.name] = text_val
            else:
                upload.fields[part.name] = text_val
    return upload


def _resolve_forwarded_prefix(request: Any) -> str:
    """Extract a safe leading-slash reverse-proxy mount prefix (e.g. ``/map``) from ``X-Forwarded-Prefix``."""
    raw = str((getattr(request, "headers", None) or {}).get("X-Forwarded-Prefix") or "").strip()
    if not raw or not raw.startswith("/") or "://" in raw or ".." in raw or "\\" in raw:
        return ""
    clean = "/" + raw.strip("/")
    return "" if clean == "/" else clean


class MapWebServer:
    """Standalone HTTP + WebSocket server with automatic port fallback (+10 ports)."""

    def __init__(
        self,
        service: MapCompanionService,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_STANDALONE_PORT,
        pages_dir: str | Path | None = None,
        tunnel_manager: QuickTunnelManager | None = None,
        avatar_bridge: CharacterAvatarBridge | None = None,
        user_avatar_bridge: UserAvatarBridge | None = None,
        brand_icon_bridge: BrandIconBridge | None = None,
        scene_art_bridge: SceneArtBridge | None = None,
        memory_bridge: Any = None,
        sse_heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        browser_opener: Callable[[str], bool] | None = None,
        auth_token: str | None = None,
    ) -> None:
        self.service = service
        self.host = (host or "127.0.0.1").strip()
        self.preferred_port = int(port)
        self.bound_port: int | None = None
        self.sse_heartbeat_seconds = max(0.05, float(sse_heartbeat_seconds))
        self._browser_opener = browser_opener
        self.auth_token: str = load_or_create_auth_token(
            service.data_dir,
            auth_token if auth_token is not None else service.config.get("standalone_auth_token"),
        )
        # Single-use short-lived (5 min default) bootstrap codes for chat `/地图` entry links
        self._one_time_codes: dict[str, float] = {}
        self.pages_dir = (
            Path(pages_dir)
            if pages_dir
            else (service.plugin_root / "pages" / "陪伴地图")
        )
        self.tunnel_manager = tunnel_manager or QuickTunnelManager(
            enabled=bool(service.config.get("enable_quick_tunnel", False))
        )
        self.avatar_bridge = avatar_bridge or CharacterAvatarBridge(service)
        self.user_avatar_bridge = user_avatar_bridge or UserAvatarBridge(service)
        self.brand_icon_bridge = brand_icon_bridge or BrandIconBridge(service)
        self.scene_art_bridge = scene_art_bridge or SceneArtBridge(service)
        self.memory_bridge = memory_bridge
        hook_kwargs: dict[str, Any] = {}
        if getattr(self.service, "_avatar_info_fn", None) is None:
            hook_kwargs["avatar_info_fn"] = self.avatar_bridge.get_avatar_info
        if getattr(self.service, "_user_avatar_info_fn", None) is None:
            hook_kwargs["user_avatar_info_fn"] = self.user_avatar_bridge.get_user_avatar_info
        if getattr(self.service, "_brand_icon_info_fn", None) is None:
            hook_kwargs["brand_icon_info_fn"] = self.brand_icon_bridge.get_icon_info
        if getattr(self.service, "_scene_art_info_fn", None) is None:
            hook_kwargs["scene_art_info_fn"] = self.scene_art_bridge.get_scene_art_info
        if getattr(self.service, "_scene_art_capabilities_fn", None) is None:
            hook_kwargs["scene_art_capabilities_fn"] = self.scene_art_bridge.get_scene_art_capabilities
        if getattr(self.service, "_scene_auto_art_trigger_fn", None) is None:
            hook_kwargs["scene_auto_art_trigger_fn"] = self.scene_art_bridge.maybe_auto_generate_scene_art
        if getattr(self.service, "_art_jobs_fn", None) is None:
            hook_kwargs["art_jobs_fn"] = self.scene_art_bridge.list_art_jobs
        if hook_kwargs:
            self.service.attach_hooks(**hook_kwargs)
        self._router_ctx = RouterContext(self)
        self.registered_routes: list[tuple[str, str, str]] = []
        self.app = self._build_app()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    @property
    def base_url(self) -> str:
        display_host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        port = self.bound_port or self.preferred_port
        return f"http://{display_host}:{port}"

    @property
    def ready_base_url(self) -> str:
        return self.base_url if self._site is not None and self.bound_port else ""

    def authenticated_url(self, target_url: str | None = None) -> str:
        """Return a shareable RFC 3986 URL containing the standalone auth token query parameter."""
        raw = str(target_url or self.base_url).strip()
        parsed = urlsplit(raw)
        path = parsed.path or "/"
        query_items = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != "token"]
        query_items.append(("token", self.auth_token))
        return urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(query_items), parsed.fragment))

    def _prune_expired_one_time_codes(self, now_m: float | None = None) -> None:
        now = time.monotonic() if now_m is None else now_m
        expired = [k for k, exp in self._one_time_codes.items() if exp <= now]
        for k in expired:
            self._one_time_codes.pop(k, None)
        if len(self._one_time_codes) > 256:
            oldest = sorted(self._one_time_codes.items(), key=lambda kv: kv[1])[: len(self._one_time_codes) - 256]
            for k, _ in oldest:
                self._one_time_codes.pop(k, None)

    def issue_one_time_entry_url(
        self,
        target_url: str | None = None,
        *,
        ttl_seconds: float = 300.0,
    ) -> str:
        """Issue a single-use short-lived ``?code=`` URL that exchanges into an HttpOnly cookie via 302."""
        now = time.monotonic()
        self._prune_expired_one_time_codes(now)
        code = secrets.token_urlsafe(24)
        self._one_time_codes[code] = now + max(10.0, float(ttl_seconds))
        raw = str(target_url or self.base_url).strip()
        parsed = urlsplit(raw)
        path = parsed.path or "/"
        query_items = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k not in ("token", "code")
        ]
        query_items.append(("code", code))
        return urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(query_items), parsed.fragment))

    def consume_one_time_code(self, code: str) -> bool:
        """Atomically verify and burn a single-use bootstrap code (constant-time comparison)."""
        clean = str(code or "").strip()
        if not clean:
            return False
        now = time.monotonic()
        self._prune_expired_one_time_codes(now)
        matched_key: str | None = None
        for stored_key in list(self._one_time_codes.keys()):
            if hmac.compare_digest(stored_key, clean):
                matched_key = stored_key
        if matched_key is None:
            return False
        exp = self._one_time_codes.pop(matched_key, 0.0)
        return exp > now

    # ------------------------------------------------------------ Security & CORS helpers
    def _allowed_origins_for_request(self, request: web.Request) -> set[str]:
        allowed: set[str] = set()
        if request.host:
            same = normalize_origin(f"{request.scheme}://{request.host}")
            if same:
                allowed.add(same)
            fwd_proto = (request.headers.get("X-Forwarded-Proto") or "").strip().lower()
            if fwd_proto in ("http", "https"):
                same_fwd = normalize_origin(f"{fwd_proto}://{request.host}")
                if same_fwd:
                    allowed.add(same_fwd)
        cfg = getattr(self.service, "config", None) or {}
        for key in ("companion_dashboard_url", "dashboard_url"):
            norm = normalize_origin(cfg.get(key))
            if norm:
                allowed.add(norm)
        raw_extra = cfg.get("standalone_allowed_origins")
        if isinstance(raw_extra, str):
            extras = [item.strip() for item in raw_extra.split(",") if item.strip()]
        elif isinstance(raw_extra, (list, tuple, set)):
            extras = [str(item).strip() for item in raw_extra if str(item).strip()]
        else:
            extras = []
        for item in extras:
            norm = normalize_origin(item)
            if norm:
                allowed.add(norm)
        tunnel_url = getattr(self.tunnel_manager, "public_url", None)
        if tunnel_url:
            norm_tunnel = normalize_origin(tunnel_url)
            if norm_tunnel:
                allowed.add(norm_tunnel)
        return allowed

    def _resolve_allowed_origin(self, request: web.Request, *, is_loopback: bool) -> str | None:
        raw_origin = (request.headers.get("Origin") or "").strip()
        if not raw_origin:
            return None
        norm = normalize_origin(raw_origin)
        if not norm:
            return None
        if norm in self._allowed_origins_for_request(request):
            return raw_origin
        if is_loopback and is_loopback_origin(norm):
            return raw_origin
        return None

    def _is_referer_origin_allowed(self, request: web.Request, *, is_loopback: bool) -> bool:
        raw_ref = (request.headers.get("Referer") or "").strip()
        if not raw_ref:
            return True
        norm = normalize_origin(raw_ref)
        if not norm:
            return False
        if norm in self._allowed_origins_for_request(request):
            return True
        if is_loopback and is_loopback_origin(norm):
            return True
        return False

    def _apply_cors_headers(
        self,
        request: web.Request,
        resp: web.StreamResponse,
        *,
        allowed_origin: str | None,
    ) -> None:
        if resp.prepared:
            return
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        raw_origin = (request.headers.get("Origin") or "").strip()
        is_health = request.path in _HEALTH_PATHS
        if allowed_origin:
            resp.headers["Access-Control-Allow-Origin"] = allowed_origin
            resp.headers["Access-Control-Allow-Credentials"] = "true"
            _append_vary_origin(resp)
            resp.headers["Access-Control-Allow-Methods"] = _CORS_ALLOW_METHODS
            resp.headers["Access-Control-Allow-Headers"] = _CORS_ALLOW_HEADERS
            resp.headers["Access-Control-Expose-Headers"] = _CORS_EXPOSE_HEADERS
        elif request.method == "OPTIONS" and not raw_origin:
            resp.headers["Access-Control-Allow-Methods"] = _CORS_ALLOW_METHODS
            resp.headers["Access-Control-Allow-Headers"] = _CORS_ALLOW_HEADERS
            resp.headers["Access-Control-Expose-Headers"] = _CORS_EXPOSE_HEADERS
        if is_health and (not raw_origin or allowed_origin is not None):
            if request.method == "OPTIONS" or request.headers.get("Access-Control-Request-Private-Network"):
                resp.headers["Access-Control-Allow-Private-Network"] = "true"

    def _set_auth_cookie(self, request: web.Request, resp: web.StreamResponse) -> None:
        if resp.prepared:
            return
        fwd_proto = (request.headers.get("X-Forwarded-Proto") or "").strip().lower()
        is_https = request.scheme == "https" or fwd_proto == "https"
        resp.set_cookie(
            AUTH_COOKIE_NAME,
            self.auth_token,
            httponly=True,
            samesite="Strict",
            max_age=86400,
            path="/",
            secure=is_https,
        )

    def _make_security_middleware(self) -> Any:
        @web.middleware
        async def _middleware(request: web.Request, handler: Any) -> web.StreamResponse:
            is_loopback = is_strict_loopback_request(request.remote, request.host, request.headers)
            raw_origin = (request.headers.get("Origin") or "").strip()
            allowed_origin = self._resolve_allowed_origin(request, is_loopback=is_loopback)
            is_health = request.path in _HEALTH_PATHS
            is_page_entry = request.path in _PAGE_ENTRY_PATHS

            # 1. Strict CORS preflight
            if request.method == "OPTIONS":
                if raw_origin and allowed_origin is None:
                    return web.Response(status=403, text="Forbidden origin")
                resp_opt: web.StreamResponse = web.Response(status=204)
                self._apply_cors_headers(request, resp_opt, allowed_origin=allowed_origin)
                return resp_opt

            # 2. Health endpoint: unauthenticated liveness check, PNA strictly scoped here
            if is_health:
                try:
                    resp_h = await handler(request)
                except web.HTTPException as exc:
                    resp_h = exc
                self._apply_cors_headers(request, resp_h, allowed_origin=allowed_origin)
                return resp_h

            # 2b. Optional Stateless MCP Streamable HTTP endpoint:
            # Always delegates directly to _handle_mcp so disabled mode returns 404 (0 MB)
            # and enabled mode strictly enforces Bearer/Header 401 EVEN on loopback!
            if request.path == "/mcp":
                try:
                    resp_mcp = await handler(request)
                except web.HTTPException as exc:
                    resp_mcp = exc
                self._apply_cors_headers(request, resp_mcp, allowed_origin=allowed_origin)
                return resp_mcp

            # 2c. Single-use short-lived bootstrap code exchange (?code=... -> 302 + HttpOnly SameSite=Strict cookie)
            raw_code = (request.query.get("code") or "").strip()
            if raw_code and request.method in ("GET", "HEAD"):
                if not self.consume_one_time_code(raw_code):
                    resp_code_err = web.json_response(
                        {
                            "status": "error",
                            "error": "invalid_or_expired_code",
                            "message": "一次性登录链接已失效或已使用，请重新发送 /地图 获取新链接。",
                        },
                        status=401,
                        headers={"WWW-Authenticate": 'Bearer realm="map_companion"'},
                    )
                    self._apply_cors_headers(request, resp_code_err, allowed_origin=allowed_origin)
                    return resp_code_err
                kept_qs = [
                    (k, v)
                    for k, v in parse_qsl(request.query_string, keep_blank_values=True)
                    if k not in ("code", "token")
                ]
                safe_path = "/" + (request.path or "").lstrip("/")
                clean_prefix = _resolve_forwarded_prefix(request)
                if clean_prefix and not (safe_path == clean_prefix or safe_path.startswith(clean_prefix + "/")):
                    safe_path = clean_prefix + safe_path
                clean_target = safe_path + (f"?{urlencode(kept_qs)}" if kept_qs else "")
                resp_redir = web.Response(
                    status=302,
                    headers={"Location": clean_target, "Cache-Control": "no-store"},
                )
                self._set_auth_cookie(request, resp_redir)
                self._apply_cors_headers(request, resp_redir, allowed_origin=allowed_origin)
                return resp_redir

            # 3. Token verification & cross-site request protection
            candidate_tok, tok_source = extract_auth_token_from_request(request)
            token_valid = bool(candidate_tok and hmac.compare_digest(candidate_tok, self.auth_token))
            explicit_bad = bool(candidate_tok and not token_valid and tok_source in ("bearer", "header", "query"))
            if explicit_bad:
                resp_bad = web.json_response(
                    {"status": "error", "error": "unauthorized", "message": "Invalid authentication token"},
                    status=401,
                    headers={"WWW-Authenticate": 'Bearer realm="map_companion"'},
                )
                self._apply_cors_headers(request, resp_bad, allowed_origin=allowed_origin)
                return resp_bad

            # Block cross-origin / cross-site browser requests (stops malicious websites from accessing 127.0.0.1!)
            if raw_origin and allowed_origin is None:
                return web.json_response(
                    {"status": "error", "error": "forbidden_origin", "message": "Cross-origin access denied"},
                    status=403,
                )

            sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
            sec_fetch_mode = (request.headers.get("Sec-Fetch-Mode") or "").strip().lower()
            raw_ref = (request.headers.get("Referer") or "").strip()
            referer_explicitly_allowed = bool(raw_ref) and self._is_referer_origin_allowed(request, is_loopback=is_loopback)
            header_authed = token_valid and tok_source in ("bearer", "header")
            if sec_fetch_site == "cross-site" and not (
                header_authed
                or allowed_origin is not None
                or referer_explicitly_allowed
                or (is_page_entry and sec_fetch_mode == "navigate")
            ):
                return web.json_response(
                    {"status": "error", "error": "cross_site_blocked", "message": "Cross-site request blocked"},
                    status=403,
                )

            is_protected_endpoint = (
                request.path.startswith("/api/")
                or request.path.startswith("/events/")
                or request.path.startswith("/tiles/")
                or request.path == "/ws"
            )
            if is_protected_endpoint and not header_authed and not self._is_referer_origin_allowed(request, is_loopback=is_loopback):
                return web.json_response(
                    {"status": "error", "error": "forbidden_referer", "message": "Cross-origin referer denied"},
                    status=403,
                )

            # Non-loopback (LAN / Cloudflare Tunnel / reverse-proxied) requests strictly require valid auth token
            if not is_loopback and not token_valid:
                resp_unauth = web.json_response(
                    {
                        "status": "error",
                        "error": "unauthorized",
                        "message": "Authentication token required for remote standalone access",
                    },
                    status=401,
                    headers={"WWW-Authenticate": 'Bearer realm="map_companion"'},
                )
                self._apply_cors_headers(request, resp_unauth, allowed_origin=allowed_origin)
                return resp_unauth

            try:
                resp = await handler(request)
            except web.HTTPException as exc:
                resp = exc

            # Seamless loopback auto-cookie bootstrap on / (and remote cookie bootstrap when ?token= verified)
            if is_page_entry and (is_loopback or token_valid) and resp.status < 400:
                self._set_auth_cookie(request, resp)
            elif token_valid and tok_source == "query" and request.method == "GET" and resp.status < 400:
                self._set_auth_cookie(request, resp)

            self._apply_cors_headers(request, resp, allowed_origin=allowed_origin)
            return resp

        return _middleware

    # ------------------------------------------------------------ Route table adapter
    def _build_app(self) -> web.Application:
        """Register EVERY standalone route from the single declarative ``ROUTES`` table."""
        router_mod = _router_module()
        app = web.Application(middlewares=[self._make_security_middleware()], client_max_size=64 * 1024 * 1024)
        registered: list[tuple[str, str, str]] = []
        for spec in router_mod.standalone_routes():
            view = self._view_for(spec, router_mod)
            for path in spec.standalone_full_paths():
                for method in spec.standalone_methods():
                    if method == "GET":
                        app.router.add_get(path, view)  # aiohttp folds HEAD into GET routes
                    else:
                        app.router.add_route(method, path, view)
                    registered.append((method, path, spec.handler))
        self.registered_routes = registered
        return app

    def _view_for(self, spec: Any, router_mod: Any) -> Callable[[web.Request], Awaitable[web.StreamResponse]]:
        if spec.adapter_side:
            native = {
                "ws": self._handle_ws,
                "events_stream": self._handle_events_stream,
                "mcp_endpoint": self._handle_mcp,
            }
            return native[spec.handler]
        router_mod.shared_handler(spec)

        async def _view(request: web.Request) -> web.StreamResponse:
            result = await router_mod.dispatch_route(spec, self._router_ctx, self._neutral_request(request))
            return to_aiohttp_response(result)

        _view.__name__ = f"_handle_{spec.handler}"
        return _view

    def _neutral_request(self, request: web.Request) -> NeutralRequest:
        ctype = (request.content_type or "").lower()
        return NeutralRequest(
            transport=STANDALONE,
            method=request.method,
            query=request.query,
            path_params=dict(request.match_info),
            headers=request.headers,
            content_type=ctype,
            is_multipart=ctype.startswith("multipart/"),
            json_loader=lambda: self._read_json(request),
            body_loader=request.read,
            multipart_loader=lambda fields, max_bytes, spool_dir=None: _read_multipart(
                request, fields, max_bytes, spool_dir=spool_dir
            ),
            remote=request.remote or "",
            scheme=request.scheme,
            host=request.host,
            query_string=request.query_string,
            raw_path=request.raw_path,
            raw=request,
        )

    @staticmethod
    async def _read_json(request: web.Request) -> dict[str, Any] | None:
        if (request.content_type or "").lower().startswith("multipart/"):
            return None
        try:
            data = await request.json()
            if not isinstance(data, dict):
                return None
            out = data
        except (ValueError, TypeError, UnicodeError):
            return None
        if effective_request_scope(request) != "private":
            out["scope"] = "group"
        else:
            query_scope = (request.query.get("scope") or "").strip().lower()
            if query_scope and "scope" not in out and "scope_kind" not in out:
                out["scope"] = query_scope
        return out

    def _resolve_active_world_map_art_key(self, world_id: str | None = None, role_id: str | None = None) -> str:
        try:
            from ..transport.handlers_media import resolve_active_world_map_art_key
        except ImportError:
            from transport.handlers_media import resolve_active_world_map_art_key  # type: ignore[no-redef]
        return resolve_active_world_map_art_key(self.service, world_id=world_id, role_id=role_id)

    async def _handle_mcp(self, request: web.Request) -> web.StreamResponse:
        """Lazy zero-dep Stateless MCP Streamable HTTP adapter (404 & 0 MB when disabled)."""
        if not bool(self.service.config.get("enable_mcp_server", False)):
            return web.json_response(
                {"status": "error", "error": "mcp_server_disabled", "message": "MCP endpoint is disabled."},
                status=404,
            )
        try:
            from .mcp_http import handle_mcp_http_request
        except ImportError:
            from bridges.mcp_http import handle_mcp_http_request  # type: ignore[no-redef]
        raw_body = await request.read()
        status, body, extra_headers = await handle_mcp_http_request(
            service=self.service,
            auth_token=self.auth_token,
            method=request.method,
            headers=request.headers,
            raw_body=raw_body,
        )
        if body is None:
            return web.Response(status=status, headers=extra_headers or None)
        return web.json_response(body, status=status, headers=extra_headers or None)

    # ------------------------------------------------------------ Lifecycle
    async def start(self) -> int:
        """Start listening on ``preferred_port`` with automatic +10 port fallback."""
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()

        last_exc: Exception | None = None
        for offset in range(11):
            candidate_port = self.preferred_port + offset
            site = web.TCPSite(self._runner, self.host, candidate_port)
            try:
                await site.start()
                self._site = site
                actual_port = candidate_port
                if actual_port == 0:
                    server = getattr(site, "_server", None)
                    sockets = getattr(server, "sockets", None) or ()
                    if sockets:
                        actual_port = int(sockets[0].getsockname()[1])
                self.bound_port = actual_port
                diagnostics.logger.info("MapCompanion standalone server listening at %s", self.base_url)
                return actual_port
            except OSError as exc:
                last_exc = exc
                if exc.errno in (errno.EADDRINUSE, 10048, 98):
                    diagnostics.logger.debug("Port %s busy, trying next fallback port...", candidate_port)
                    continue
                raise

        raise RuntimeError(
            f"Unable to bind MapWebServer on {self.host}:{self.preferred_port}..{self.preferred_port + 10}: {last_exc}"
        )

    async def stop(self) -> None:
        self.bound_port = None
        await self.tunnel_manager.stop()
        self.service.sse_hub.close_all()
        await self.service.geo_gateway.shutdown_prefetch()
        await self.service.offline_packs.close()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None

    # ------------------------------------------------------------ Adapter-side: WS & SSE
    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws_scope = effective_request_scope(self._neutral_request(request))
        try:
            accepts = await asyncio.to_thread(
                self.service.event_filter, role_id=request.query.get("role_id"), world_id=request.query.get("world_id"),
            )
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)

        async def _push(event_type: str, data: dict[str, Any]) -> None:
            if ws.closed or not accepts(data):
                return
            visible = self.service.sanitize_event_for_scope(event_type, data, scope_kind=ws_scope)
            if visible is None:
                return
            try:
                await ws.send_json({
                    "type": event_type, "data": visible, "kind": data.get("event_kind", event_type),
                    "event_id": data.get("event_id"), "seq": data.get("seq"),
                })
            except (asyncio.CancelledError, Exception):
                await ws.close(code=1013, message=b"resync required")
                raise

        self.service.subscribe_ws(_push)
        try:
            await ws.send_json(
                {
                    "type": "connected",
                    "data": {
                        "plugin": "astrbot_plugin_map_companion",
                        "url": self.base_url,
                        "scope": ws_scope,
                        "server_boot_id": getattr(self.service.sse_hub, "server_boot_id", ""),
                        "latest_seq": self.service.sse_hub.latest_seq,
                    },
                }
            )
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    raw_text = msg.data.strip()
                    if raw_text.lower() == "ping":
                        await ws.send_json({"type": "pong", "data": {}})
                    elif raw_text.startswith("{"):
                        try:
                            parsed_ws = json.loads(raw_text)
                            if isinstance(parsed_ws, dict) and str(parsed_ws.get("type") or "").lower() == "ping":
                                await ws.send_json({"type": "pong", "data": {"ts": parsed_ws.get("ts")}})
                        except Exception:
                            pass
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.service.unsubscribe_ws(_push)
        return ws

    async def _handle_events_stream(self, request: web.Request) -> web.StreamResponse:
        """Real-time SSE stream with Last-Event-ID ring-buffer replay, 25s heartbeats, and leak-free cleanup."""
        sse_scope = effective_request_scope(self._neutral_request(request))
        try:
            accepts = await asyncio.to_thread(
                self.service.event_filter, role_id=request.query.get("role_id"), world_id=request.query.get("world_id"),
            )
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc

        raw_last_id = (
            request.headers.get("Last-Event-ID")
            or request.query.get("last_event_id")
            or request.query.get("since_seq")
            or ""
        ).strip()
        last_event_id = 0
        if raw_last_id:
            try:
                last_event_id = max(0, int(raw_last_id))
            except (TypeError, ValueError):
                last_event_id = 0

        is_loopback = is_strict_loopback_request(request.remote, request.host, request.headers)
        allowed_origin = self._resolve_allowed_origin(request, is_loopback=is_loopback)
        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )
        self._apply_cors_headers(request, resp, allowed_origin=allowed_origin)
        sub = None
        prepared = False
        try:
            await resp.prepare(request)
            prepared = True

            def sanitizer(event: str, payload: dict[str, Any], scope: str):
                return self.service.sanitize_event_for_scope(event, payload, scope_kind=scope)

            # Subscribe BEFORE replaying so live frames published during replay are never lost.
            sub = self.service.sse_hub.subscribe(scope_kind=sse_scope, accepts=accepts)
            replay_frames, needs_sync, replayed_max_seq = self.service.sse_hub.replay_frames_with_max_seq(
                last_event_id,
                scope_kind=sse_scope,
                sanitizer=sanitizer,
                accepts=accepts,
                server_boot_id=request.query.get("server_boot_id", ""),
            )
            latest_seq = replayed_max_seq
            boot_id = getattr(self.service.sse_hub, "server_boot_id", "")
            await resp.write(
                format_sse_frame(
                    "connected",
                    {
                        "ok": True,
                        "plugin": "astrbot_plugin_map_companion",
                        "scope": sse_scope,
                        "server_boot_id": boot_id,
                        "latest_seq": latest_seq,
                        "replayed": len(replay_frames),
                    },
                    event_id=latest_seq if last_event_id == 0 else 0,
                )
            )
            if needs_sync:
                await resp.write(
                    format_sse_frame(
                        "sync_required",
                        {
                            "reason": "ring_buffer_overflow",
                            "server_boot_id": boot_id,
                            "since_seq": last_event_id,
                            "latest_seq": latest_seq,
                        },
                        event_id=latest_seq,
                    )
                )
            for rframe in replay_frames:
                await resp.write(rframe)
            while not sub.closed:
                try:
                    frame = await asyncio.wait_for(sub.queue.get(), timeout=self.sse_heartbeat_seconds)
                except asyncio.TimeoutError:
                    await resp.write(format_sse_comment("ping"))
                    continue
                if frame is None:
                    break
                if sub.needs_sync:
                    sub.needs_sync = False
                    replayed_max_seq = self.service.sse_hub.latest_seq
                    await resp.write(format_sse_frame(
                        "sync_required",
                        {"reason": "subscriber_overflow", "server_boot_id": boot_id, "latest_seq": replayed_max_seq},
                        event_id=replayed_max_seq,
                    ))
                if replayed_max_seq > 0:
                    ev_seq = extract_sse_frame_seq(frame)
                    if 0 < ev_seq <= replayed_max_seq:
                        continue
                await resp.write(frame)
        except _SSE_DISCONNECT_ERRORS:
            pass
        finally:
            if sub is not None:
                self.service.sse_hub.unsubscribe(sub)
        if prepared:
            try:
                await resp.write_eof()
            except Exception:
                pass
        return resp
