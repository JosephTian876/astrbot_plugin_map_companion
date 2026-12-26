"""Self-contained CEP v1 mobile-gateway mount for ``astrbot_plugin_map_companion``.

100% map-owned reverse-proxy adapter for ``/map`` and ``/map/*`` (HTTP, SSE,
Range-206, and WebSocket ``/map/ws``), registered into an optional host gateway
via ``register_gateway_extension(namespace="map", prefix="/map", ...)`` and
cleanly unregistered on ``terminate()``.

Security & isolation invariants:
- Zero host-plugin imports; host gateway never needs any map-specific code.
- Strict traversal-hardened ``/map/*`` allowlist (rejects ``..``, multi-encoded
  percent escapes, backslashes, dotfiles, control chars, scheme injections).
- Loopback-only upstream enforcement (zero SSRF).
- Scoped ``mc_map_sid`` HMAC-SHA256 cookie minting & constant-time verification
  strictly bound to ``/map`` and ``/map/*``.
- Never forwards client ``Cookie``, ``Authorization``, or mobile gateway tokens
  upstream; injects local ``X-Map-Companion-Token`` from the live server.
- Tracks and cleanly closes pooled HTTP sessions and proxied WebSockets on
  plugin termination (zero residual handles).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import inspect
import ipaddress
import posixpath
import secrets
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from . import diagnostics

try:
    from ..transport.pack_upload import MAX_IMPORT_BODY_BYTES
except ImportError:
    from transport.pack_upload import MAX_IMPORT_BODY_BYTES

try:
    import aiohttp
    from aiohttp import web
except Exception:  # pragma: no cover - pure-python fallback
    aiohttp = None  # type: ignore[assignment]
    web = None  # type: ignore[assignment]

MAP_COMPANION_AUTH_TOKEN_HEADER = "X-Map-Companion-Token"
MAP_COMPANION_AUTH_TOKEN_FILENAME = ".standalone_auth_token"
MAP_PROXY_PREFIX = "/map"
MAP_PROXY_COOKIE_NAME = "mc_map_sid"
MAP_PROXY_COOKIE_PATH = "/map"
MAP_PROXY_COOKIE_TTL_SECONDS = 24 * 60 * 60
MAP_PROXY_COOKIE_VERSION = "v1"
MAP_PROXY_STREAM_CHUNK_BYTES = 64 * 1024
MAP_PROXY_MAX_BODY_BYTES = 24 * 1024 * 1024
MAP_PROXY_PACK_IMPORT_MAX_BODY_BYTES = MAX_IMPORT_BODY_BYTES

MAP_PROXY_ALLOWED_EXACT: frozenset[str] = frozenset({
    "/",
    "/index.html",
    "/health",
    "/ws",
    "/events/stream",
})

MAP_PROXY_ROOT_STATIC_EXTS: frozenset[str] = frozenset({
    ".js",
    ".mjs",
    ".css",
    ".html",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".ico",
    ".json",
    ".wasm",
    ".woff2",
    ".pmtiles",
    ".pbf",
})

MAP_PROXY_ALLOWED_PREFIXES: tuple[str, ...] = (
    "/api/",
    "/tiles/",
    "/dist/",
    "/assets/",
    "/styles/",
    "/css/",
    "/js/",
    "/vendor/",
    "/data/",
    "/static/",
    "/svg/",
    "/img/",
    "/fonts/",
)

MAP_PROXY_UPSTREAM_REQUEST_HEADERS: tuple[str, ...] = (
    "Range",
    "If-None-Match",
    "If-Modified-Since",
    "Accept",
    "Accept-Encoding",
    "Content-Type",
    "User-Agent",
    "Last-Event-ID",
)

MAP_PROXY_DOWNSTREAM_RESPONSE_HEADERS: tuple[str, ...] = (
    "Content-Type",
    "Content-Range",
    "Accept-Ranges",
    "ETag",
    "Cache-Control",
    "Last-Modified",
    "Content-Disposition",
    "Content-Encoding",
    "Vary",
    "X-Accel-Buffering",
)

_RAW_FORBIDDEN_TOKENS: tuple[str, ...] = (
    "..",
    "%2e",
    "%2f",
    "\\",
    "%5c",
    "%00",
    "%23",
    "//",
    "http:",
    "https:",
    "file:",
    "javascript:",
    "data:",
)

_DECODED_FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "..",
    "\\",
    "\x00",
    "#",
    "//",
    "http:",
    "https:",
    "file:",
    "javascript:",
    "data:",
)

_DECODED_FORBIDDEN_ENCODED: tuple[str, ...] = (
    "%2e",
    "%2f",
    "%5c",
    "%00",
    "%23",
)

_HEX_CHARS: frozenset[str] = frozenset("0123456789abcdef")
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _sanitize_header_value(value: Any, limit: int = 512) -> str:
    raw = str(value or "")
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return ""
    return raw.strip()[:limit]


def _sanitize_auth_token(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = _sanitize_header_value(value, 256)
    if not cleaned or _has_control_chars(cleaned):
        return ""
    return cleaned


def strip_token_query(raw_query: str) -> str:
    """Remove sensitive ``token`` query parameters while preserving all others."""
    if not raw_query:
        return ""
    pairs = [
        (k, v)
        for k, v in parse_qsl(raw_query, keep_blank_values=True)
        if k.lower() != "token"
    ]
    return urlencode(pairs, doseq=True)


def is_loopback_map_url(url: str) -> bool:
    """Return True strictly for safe loopback HTTP URLs (no credentials, query, or SSRF)."""
    raw = str(url or "").strip().rstrip("/")
    if not raw or len(raw) > 256 or any(ch in raw for ch in ("\r", "\n", "\x00", " ", "\t")):
        return False
    try:
        parsed = urlsplit(raw)
        if parsed.scheme.lower() != "http":
            return False
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            return False
        if parsed.path not in ("", "/"):
            return False
        host = (parsed.hostname or "").strip().lower()
        if host not in _LOOPBACK_HOSTS:
            return False
        port = parsed.port
        return port is not None and 1 <= port <= 65535
    except ValueError:
        return False


def is_map_proxy_request_path(raw_path: str) -> bool:
    """Return True strictly for ``/map`` and ``/map/*`` paths (never ``/map2``)."""
    path_only = str(raw_path or "").partition("?")[0]
    return path_only == "/map" or path_only.startswith("/map/")


def validate_map_proxy_path(
    raw_target: str,
    *,
    prefix: str = MAP_PROXY_PREFIX,
    already_stripped: bool = False,
) -> tuple[str | None, str | None, int]:
    """Strip ``/map`` prefix (unless already stripped), reject traversal with 403, enforce allowlist.

    Returns ``(sub_raw, clean_query, reject_status)`` where ``reject_status == 0`` means accepted.
    """
    if not isinstance(raw_target, str) or not raw_target.startswith("/") or raw_target.startswith("//"):
        return None, None, 403
    if any(bad in raw_target for bad in ("\x00", "\r", "\n", "#")):
        return None, None, 403

    raw_path_only, _, raw_query = raw_target.partition("?")
    if _has_control_chars(raw_path_only) or _has_control_chars(raw_query):
        return None, None, 403

    clean_prefix = "/" + str(prefix or MAP_PROXY_PREFIX).strip("/")
    if already_stripped:
        sub_raw = raw_path_only or "/"
    elif raw_path_only == clean_prefix or raw_path_only == f"{clean_prefix}/":
        sub_raw = "/"
    elif raw_path_only.startswith(f"{clean_prefix}/"):
        sub_raw = raw_path_only[len(clean_prefix):]
    else:
        return None, None, 403

    lowered_raw = sub_raw.lower()
    if any(tok in lowered_raw for tok in _RAW_FORBIDDEN_TOKENS):
        return None, None, 403

    decoded = sub_raw
    for _ in range(3):
        next_decoded = unquote(decoded)
        if not next_decoded.startswith("/") or next_decoded.startswith("//"):
            return None, None, 403
        if _has_control_chars(next_decoded):
            return None, None, 403
        lowered_dec = next_decoded.lower()
        if any(bad in lowered_dec for bad in _DECODED_FORBIDDEN_SUBSTRINGS):
            return None, None, 403
        if any(tok in lowered_dec for tok in _DECODED_FORBIDDEN_ENCODED):
            return None, None, 403
        if next_decoded == decoded:
            break
        decoded = next_decoded
    else:
        return None, None, 403

    raw_segments = decoded.split("/")[1:]
    for idx, seg in enumerate(raw_segments):
        if seg == "":
            if idx != len(raw_segments) - 1:
                return None, None, 403
            continue
        if seg in (".", "..") or seg.startswith("."):
            return None, None, 403

    normalized = posixpath.normpath(decoded)
    if not normalized.startswith("/") or normalized.startswith("//"):
        return None, None, 403
    expected_norm = decoded.rstrip("/") or "/"
    if normalized != expected_norm:
        return None, None, 403

    allowed = normalized in MAP_PROXY_ALLOWED_EXACT
    if not allowed:
        norm_slash = f"{normalized}/" if decoded.endswith("/") and normalized != "/" else normalized
        allowed = any(
            norm_slash.startswith(pfx) and len(norm_slash) > len(pfx)
            for pfx in MAP_PROXY_ALLOWED_PREFIXES
        )
    if not allowed and normalized.count("/") == 1 and normalized != "/" and not decoded.endswith("/"):
        filename = normalized[1:]
        ext = posixpath.splitext(filename)[1].lower()
        if ext in MAP_PROXY_ROOT_STATIC_EXTS and len(filename) > len(ext):
            allowed = True

    if not allowed:
        return None, None, 403
    return sub_raw, strip_token_query(raw_query), 0


def _sanitize_forwarded_host(raw: Any) -> str:
    candidate = str(raw or "").split(",", 1)[0].strip()
    if not candidate or len(candidate) > 255:
        return ""
    if any(ch in candidate for ch in ("/", "\\", "@", " ", "\t", "\r", "\n", "?", "#")):
        return ""
    if _has_control_chars(candidate):
        return ""
    try:
        parsed = urlsplit(f"//{candidate}")
        if parsed.username or parsed.password or not parsed.hostname:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return candidate


def detect_external_scheme(aio_request: Any) -> str:
    headers = getattr(aio_request, "headers", None) or {}
    raw_proto = str(headers.get("X-Forwarded-Proto") or headers.get("x-forwarded-proto") or "")
    first_proto = raw_proto.split(",", 1)[0].strip().lower()
    if first_proto in ("http", "https"):
        return first_proto
    if bool(getattr(aio_request, "secure", False)):
        return "https"
    req_scheme = str(getattr(aio_request, "scheme", "") or "").strip().lower()
    return req_scheme if req_scheme in ("http", "https") else "http"


def detect_external_host(aio_request: Any) -> str:
    headers = getattr(aio_request, "headers", None) or {}
    fwd_host = _sanitize_forwarded_host(headers.get("X-Forwarded-Host") or headers.get("x-forwarded-host") or "")
    if fwd_host:
        return fwd_host
    return _sanitize_forwarded_host(
        getattr(aio_request, "host", "") or headers.get("Host") or headers.get("host") or ""
    )


def _build_forwarded_for(aio_request: Any) -> str:
    headers = getattr(aio_request, "headers", None) or {}
    existing = _sanitize_header_value(headers.get("X-Forwarded-For") or headers.get("x-forwarded-for") or "", 256)
    remote = _sanitize_header_value(getattr(aio_request, "remote", "") or "", 96)
    if remote:
        try:
            ipaddress.ip_address(remote.split("%", 1)[0])
        except ValueError:
            remote = ""
    if existing and remote:
        return f"{existing}, {remote}"[:360]
    return existing or remote


def build_map_proxy_upstream_headers(
    aio_request: Any,
    upstream_origin: str,
    *,
    include_http_headers: bool = True,
    upstream_auth_token: str = "",
    prefix: str = MAP_PROXY_PREFIX,
) -> tuple[dict[str, str], str]:
    """Build sanitized upstream headers; strips client Cookie/Authorization/mobile token."""
    headers: dict[str, str] = {}
    req_headers = getattr(aio_request, "headers", None) or {}

    if include_http_headers:
        for key in MAP_PROXY_UPSTREAM_REQUEST_HEADERS:
            val = _sanitize_header_value(req_headers.get(key))
            if val:
                headers[key] = val
        # The proxy streams encoded bytes unchanged. Do not negotiate on the client's behalf.
        headers.setdefault("Accept-Encoding", "identity")

    external_scheme = detect_external_scheme(aio_request)
    external_host = detect_external_host(aio_request)
    headers["X-Forwarded-Proto"] = external_scheme
    if external_host:
        headers["X-Forwarded-Host"] = external_host
    headers["X-Forwarded-Prefix"] = "/" + str(prefix or MAP_PROXY_PREFIX).strip("/")

    fwd_for = _build_forwarded_for(aio_request)
    if fwd_for:
        headers["X-Forwarded-For"] = fwd_for

    headers["Origin"] = upstream_origin
    clean_tok = _sanitize_auth_token(upstream_auth_token)
    if clean_tok:
        headers[MAP_COMPANION_AUTH_TOKEN_HEADER] = clean_tok
    return headers, external_scheme


def build_map_proxy_downstream_headers(
    upstream_headers: Any,
    *,
    status: int,
    method: str,
    fallback_content_type: str = "",
) -> tuple[dict[str, str], bool, bool]:
    """Project safe downstream headers for streaming HTTP / SSE / Range-206 responses."""
    raw_ct = _sanitize_header_value(upstream_headers.get("Content-Type"))
    media_type = raw_ct.split(";", 1)[0].strip().lower()
    is_sse = media_type == "text/event-stream"
    is_chunked = "chunked" in str(upstream_headers.get("Transfer-Encoding") or "").lower()
    is_nobody = (method.upper() == "HEAD") or (status in (204, 304)) or (100 <= status < 200)

    resp_headers: dict[str, str] = {
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    for key in MAP_PROXY_DOWNSTREAM_RESPONSE_HEADERS:
        val = _sanitize_header_value(upstream_headers.get(key), 1024)
        if val:
            resp_headers[key] = val

    if "Content-Type" not in resp_headers and not is_nobody:
        resp_headers["Content-Type"] = _sanitize_header_value(fallback_content_type, 256) or "application/octet-stream"

    if is_sse:
        resp_headers.setdefault("Cache-Control", "no-cache, no-transform")
        resp_headers["X-Accel-Buffering"] = "no"

    if not is_sse and not is_chunked and status not in (204, 304) and not (100 <= status < 200):
        content_length = _sanitize_header_value(upstream_headers.get("Content-Length"), 32)
        if content_length.isdigit():
            resp_headers["Content-Length"] = content_length

    return resp_headers, is_sse, is_nobody


def extract_map_session_cookie(aio_request: Any) -> str:
    cookies = getattr(aio_request, "cookies", None)
    if cookies is not None:
        try:
            val = cookies.get(MAP_PROXY_COOKIE_NAME)
            if isinstance(val, str) and val.strip():
                return val.strip()[:256]
        except Exception:
            pass
    headers = getattr(aio_request, "headers", None) or {}
    raw_cookie = str(headers.get("Cookie") or headers.get("cookie") or "")
    for part in raw_cookie.split(";"):
        name, sep, val = part.strip().partition("=")
        if sep and name.strip() == MAP_PROXY_COOKIE_NAME:
            cleaned = val.strip().strip('"')
            if cleaned:
                return cleaned[:256]
    return ""


def derive_map_cookie_hmac_key(secret_seed: str, fallback_secret: bytes) -> bytes:
    clean_seed = str(secret_seed or "")
    if clean_seed:
        return hashlib.sha256(f"mobile-map-cookie-hmac-v1:{clean_seed}".encode("utf-8", errors="ignore")).digest()
    return bytes(fallback_secret)


def sign_map_session_cookie(hmac_key: bytes, token_hash: str, *, expires_at: int) -> str:
    clean_hash = str(token_hash or "").strip().lower()
    exp_int = int(expires_at)
    if len(clean_hash) != 64 or not all(ch in _HEX_CHARS for ch in clean_hash) or exp_int <= 0:
        raise ValueError("Invalid token_hash or expires_at for map session cookie")
    payload = f"{MAP_PROXY_COOKIE_VERSION}.{clean_hash}.{exp_int}"
    digest = hmac.new(hmac_key, f"{MAP_PROXY_COOKIE_NAME}:{payload}".encode("ascii"), hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"{payload}.{sig}"


def verify_map_session_cookie_signature(
    hmac_key: bytes,
    cookie_value: str,
    *,
    now: float | None = None,
) -> tuple[str, int] | None:
    raw = str(cookie_value or "").strip()
    if not raw or len(raw) > 256:
        return None
    parts = raw.split(".")
    if len(parts) != 4:
        return None
    ver, token_hash, exp_str, sig = parts
    if ver != MAP_PROXY_COOKIE_VERSION:
        return None
    if len(token_hash) != 64 or not all(ch in _HEX_CHARS for ch in token_hash):
        return None
    if not exp_str.isdigit() or len(exp_str) > 16 or not sig:
        return None
    exp_int = int(exp_str)
    payload = f"{ver}.{token_hash}.{exp_int}"
    expected_digest = hmac.new(hmac_key, f"{MAP_PROXY_COOKIE_NAME}:{payload}".encode("ascii"), hashlib.sha256).digest()
    expected_sig = base64.urlsafe_b64encode(expected_digest).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig, expected_sig):
        return None
    current_ts = time.time() if now is None else float(now)
    if exp_int <= current_ts:
        return None
    return token_hash, exp_int


def _json_error(message: str, status: int, *, code: str, extra: Mapping[str, Any] | None = None) -> Any:
    body: dict[str, Any] = {"ok": False, "error": message, "code": code}
    if isinstance(extra, Mapping):
        body.update(extra)
    if web is not None:
        return web.json_response(body, status=status)
    return {"status": status, "body": body}


class MapGatewayMount:
    """Self-contained ``/map`` CEP v1 gateway extension owned by ``map_companion``."""

    def __init__(
        self,
        *,
        plugin: Any = None,
        web_server_fn: Callable[[], Any] | None = None,
        is_enabled_fn: Callable[[], bool] | None = None,
        is_ready_fn: Callable[[], bool] | None = None,
        prefix: str = MAP_PROXY_PREFIX,
    ) -> None:
        self._plugin = plugin
        self._web_server_fn = web_server_fn or (lambda: getattr(self._plugin, "web_server", None))
        self._is_enabled_fn = is_enabled_fn or (lambda: True)
        self._is_ready_fn = is_ready_fn or (lambda: True)
        self.prefix = "/" + str(prefix or MAP_PROXY_PREFIX).strip("/")
        self._cookie_secret: bytes = secrets.token_bytes(32)
        self._client_session: Any | None = None
        self._active_websockets: set[Any] = set()
        self._closed: bool = False

    def _resolve_upstream(self) -> tuple[str, str, bool]:
        """Resolve local loopback ``(upstream_url, auth_token, running)`` directly from own web_server."""
        if self._closed or not self._is_enabled_fn() or not self._is_ready_fn():
            return "", "", False
        ws = self._web_server_fn()
        if ws is None:
            return "", "", False
        bound_port = getattr(ws, "bound_port", None)
        if not isinstance(bound_port, int) or isinstance(bound_port, bool) or not (1 <= bound_port <= 65535):
            return "", "", False
        base_url = str(getattr(ws, "base_url", "") or "").strip().rstrip("/")
        upstream = base_url if is_loopback_map_url(base_url) else f"http://127.0.0.1:{bound_port}"
        if not is_loopback_map_url(upstream):
            return "", "", False
        auth_token = _sanitize_auth_token(getattr(ws, "auth_token", None))
        if not auth_token:
            svc = getattr(self._plugin, "service", None)
            data_dir = getattr(svc, "data_dir", None) if svc is not None else None
            if data_dir:
                tok_file = Path(data_dir) / MAP_COMPANION_AUTH_TOKEN_FILENAME
                try:
                    if tok_file.is_file():
                        auth_token = _sanitize_auth_token(tok_file.read_text(encoding="utf-8").strip())
                except OSError:
                    auth_token = ""
        return upstream, auth_token, True

    def status(self, auth_ctx: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Public CEP v1 extension status merged into gateway ``/status`` (never leaks secrets)."""
        _ = auth_ctx
        upstream, _tok, running = self._resolve_upstream()
        available = bool(running and upstream)
        out: dict[str, Any] = {
            "available": available,
            "installed": not self._closed,
            "running": running,
            "proxy_base": self.prefix,
        }
        if not available:
            out["reason"] = "map_plugin_unmounted" if self._closed else "map_plugin_not_running"
        return out

    @staticmethod
    def _extract_query_token(aio_request: Any) -> str:
        query = getattr(aio_request, "query", None)
        if isinstance(query, Mapping):
            tok = str(query.get("token") or "").strip()
            if tok:
                return tok
        raw_q = str(getattr(aio_request, "query_string", "") or "")
        if not raw_q:
            raw_path = str(getattr(aio_request, "raw_path", "") or "")
            if "?" in raw_path:
                raw_q = raw_path.partition("?")[2]
        if raw_q:
            for k, v in parse_qsl(raw_q, keep_blank_values=True):
                if k.lower() == "token" and str(v or "").strip():
                    return str(v).strip()
        return ""

    @staticmethod
    def _call_is_session_active(
        cb: Callable[..., Any],
        *,
        token_hash: str = "",
        session_id: str = "",
        user_id: str = "",
    ) -> bool:
        try:
            sig = inspect.signature(cb)
            params = list(sig.parameters.values())
            accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            pos_params = [
                p for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            kw_names = {
                p.name for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            }
            if not params:
                return bool(cb())
            eff_sid = session_id or token_hash
            kwargs: dict[str, Any] = {}
            if "session_id" in kw_names:
                kwargs["session_id"] = eff_sid
            if "token_hash" in kw_names:
                kwargs["token_hash"] = token_hash or session_id
            elif "session_key" in kw_names:
                kwargs["session_key"] = eff_sid
            if "user_id" in kw_names:
                kwargs["user_id"] = user_id
            if kwargs:
                return bool(cb(**kwargs))
            if accepts_varkw:
                return bool(cb(session_id=eff_sid, token_hash=token_hash or session_id, user_id=user_id))
            if pos_params:
                return bool(cb(eff_sid or user_id))
            return bool(cb())
        except Exception:
            return False

    def _verify_cookie_value(self, cookie_val: str, ctx: Mapping[str, Any]) -> bool:
        if not cookie_val:
            return False
        if ctx.get("revoked") is True or ctx.get("session_active") is False:
            return False
        active_cb = ctx.get("is_session_active")
        user_id = str(ctx.get("user_id") or "").strip()
        verify_cb = ctx.get("verify_cookie")
        if callable(verify_cb):
            try:
                res = verify_cb(cookie_val)
            except Exception:
                return False
            if isinstance(res, Mapping):
                if res.get("revoked") is True or res.get("session_active") is False:
                    return False
                if any(k in res for k in ("valid", "ok", "authenticated")):
                    valid = bool(res.get("valid", res.get("ok", res.get("authenticated", False))))
                else:
                    valid = bool(res)
                res_uid = str(res.get("user_id") or user_id).strip()
                res_sid = str(
                    res.get("session_id") or res.get("session_key") or res.get("sk") or res.get("token_hash") or ""
                ).strip()
            else:
                valid = bool(res)
                res_uid = user_id
                res_sid = ""
            if not valid:
                return False
            if callable(active_cb) and not self._call_is_session_active(
                active_cb, token_hash=res_sid, session_id=res_sid, user_id=res_uid
            ):
                return False
            return True

        hmac_key = derive_map_cookie_hmac_key(str(ctx.get("cookie_secret") or ""), self._cookie_secret)
        verified = verify_map_session_cookie_signature(hmac_key, cookie_val)
        if verified is None:
            return False
        token_hash, _exp = verified
        if callable(active_cb) and not self._call_is_session_active(
            active_cb, token_hash=token_hash, session_id=token_hash, user_id=user_id
        ):
            return False
        return True

    @staticmethod
    def _call_mint_cookie(
        mint_cb: Callable[..., Any],
        *,
        user_id: str,
        ttl_seconds: int,
        session_token: str = "",
    ) -> tuple[str, int] | None:
        try:
            sig = inspect.signature(mint_cb)
            params = list(sig.parameters.values())
            accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
            pos_params = [
                p for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            kw_names = {
                p.name for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            }
        except (TypeError, ValueError):
            accepts_varkw = True
            pos_params = []
            kw_names = set()

        try:
            if accepts_varkw or "user_id" in kw_names or "ttl_seconds" in kw_names:
                call_kw: dict[str, Any] = {}
                if accepts_varkw or "user_id" in kw_names:
                    call_kw["user_id"] = user_id
                if accepts_varkw or "ttl_seconds" in kw_names:
                    call_kw["ttl_seconds"] = ttl_seconds
                if "session_token" in kw_names and session_token:
                    call_kw["session_token"] = session_token
                minted = mint_cb(**call_kw)
            elif len(pos_params) == 0:
                minted = mint_cb()
            elif len(pos_params) == 1:
                p0_name = pos_params[0].name
                if p0_name == "session_token" and session_token:
                    minted = mint_cb(session_token)
                else:
                    minted = mint_cb(user_id)
            else:
                minted = mint_cb(user_id, ttl_seconds)
        except Exception:
            return None

        if isinstance(minted, str):
            clean = minted.strip()
            return (clean, max(1, int(ttl_seconds))) if clean else None
        if isinstance(minted, tuple) and len(minted) == 2 and minted[0]:
            try:
                return (str(minted[0]).strip(), max(1, int(minted[1])))
            except (TypeError, ValueError):
                return (str(minted[0]).strip(), max(1, int(ttl_seconds)))
        if isinstance(minted, Mapping) and minted.get("cookie"):
            val = str(minted["cookie"]).strip()
            raw_ttl = minted.get("max_age") or minted.get("ttl_seconds") or ttl_seconds
            try:
                ttl_val = max(1, int(raw_ttl))
            except (TypeError, ValueError):
                ttl_val = max(1, int(ttl_seconds))
            return (val, ttl_val) if val else None
        return None

    def _check_auth(self, aio_request: Any, auth_ctx: Mapping[str, Any] | None) -> tuple[bool, tuple[str, int] | None]:
        """Validate CEP v1 ``auth_ctx``, ``?token=`` bootstrap, or scoped ``mc_map_sid`` cookie and optionally mint cookie."""
        ctx = auth_ctx if isinstance(auth_ctx, Mapping) else {}
        authenticated = bool(ctx.get("authenticated", False))
        session_token = str(ctx.get("session_token") or "").strip()
        user_id = str(ctx.get("user_id") or "").strip()

        incoming_cookie = extract_map_session_cookie(aio_request)
        has_valid_cookie = self._verify_cookie_value(incoming_cookie, ctx) if incoming_cookie else False

        if not authenticated and has_valid_cookie:
            authenticated = True

        if not authenticated:
            q_tok = self._extract_query_token(aio_request)
            if q_tok:
                verify_tok_cb = ctx.get("verify_token")
                if callable(verify_tok_cb):
                    try:
                        vres = verify_tok_cb(q_tok)
                        if isinstance(vres, Mapping):
                            if vres.get("revoked") is True or vres.get("session_active") is False:
                                tok_ok = False
                            elif any(k in vres for k in ("valid", "ok", "authenticated")):
                                tok_ok = bool(vres.get("valid", vres.get("ok", vres.get("authenticated", False))))
                            else:
                                tok_ok = bool(vres)
                            if tok_ok:
                                v_uid = str(vres.get("user_id") or user_id).strip()
                                v_sid = str(
                                    vres.get("session_id") or vres.get("session_key") or vres.get("token_hash") or ""
                                ).strip()
                                active_cb = ctx.get("is_session_active")
                                if callable(active_cb) and not self._call_is_session_active(
                                    active_cb, token_hash=v_sid, session_id=v_sid, user_id=v_uid
                                ):
                                    tok_ok = False
                            if tok_ok:
                                authenticated = True
                                session_token = q_tok
                                if not user_id and vres.get("user_id"):
                                    user_id = str(vres.get("user_id")).strip()
                        elif bool(vres):
                            authenticated = True
                            session_token = q_tok
                    except Exception:
                        authenticated = False
                elif session_token and hmac.compare_digest(q_tok, session_token):
                    authenticated = True

        if not authenticated:
            return False, None

        cookie_to_set: tuple[str, int] | None = None
        if not has_valid_cookie:
            mint_cb = ctx.get("mint_cookie")
            if callable(mint_cb):
                cookie_to_set = self._call_mint_cookie(
                    mint_cb,
                    user_id=user_id,
                    ttl_seconds=MAP_PROXY_COOKIE_TTL_SECONDS,
                    session_token=session_token,
                )
            elif session_token:
                token_hash = hashlib.sha256(session_token.encode("utf-8", errors="ignore")).hexdigest()
                exp = int(time.time()) + MAP_PROXY_COOKIE_TTL_SECONDS
                hmac_key = derive_map_cookie_hmac_key(str(ctx.get("cookie_secret") or ""), self._cookie_secret)
                cookie_to_set = (
                    sign_map_session_cookie(hmac_key, token_hash, expires_at=exp),
                    MAP_PROXY_COOKIE_TTL_SECONDS,
                )

        return True, cookie_to_set

    def _ensure_session(self) -> Any:
        if aiohttp is None:
            return None
        if self._client_session is None or getattr(self._client_session, "closed", False):
            self._client_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=10.0))
        return self._client_session

    def _resolve_validated_subpath(self, aio_request: Any, subpath: str | None) -> tuple[str | None, str | None, int]:
        raw_req_path = getattr(aio_request, "raw_path", None)
        if isinstance(raw_req_path, str) and raw_req_path and is_map_proxy_request_path(raw_req_path):
            return validate_map_proxy_path(raw_req_path, prefix=self.prefix, already_stripped=False)
        raw_sub = str(subpath or "/")
        if not raw_sub.startswith("/"):
            raw_sub = "/" + raw_sub
        q = str(getattr(aio_request, "query_string", "") or "")
        target = f"{raw_sub}?{q}" if (q and "?" not in raw_sub) else raw_sub
        return validate_map_proxy_path(target, prefix=self.prefix, already_stripped=True)

    async def handle_http(
        self,
        request: Any,
        subpath: str = "/",
        auth_ctx: Mapping[str, Any] | None = None,
    ) -> Any:
        """CEP v1 ``http_handler(request, subpath, auth_ctx)`` for streaming HTTP/SSE/Range-206."""
        if web is None or aiohttp is None:
            return _json_error("aiohttp 不可用", 503, code="aiohttp_unavailable")
        ok_auth, cookie_to_set = self._check_auth(request, auth_ctx)
        if not ok_auth:
            return _json_error("未授权的移动端请求", 401, code="unauthorized")

        # Canonicalize bare prefix ``/map`` (no trailing slash) -> 302 ``/map/`` so relative assets resolve properly.
        req_path_exact = str(getattr(request, "path", "") or "")
        if not req_path_exact:
            req_path_exact = str(getattr(request, "raw_path", "") or "").partition("?")[0]
        if req_path_exact == self.prefix:
            raw_q = str(getattr(request, "query_string", "") or "")
            if not raw_q:
                raw_q = str(getattr(request, "raw_path", "") or "").partition("?")[2]
            clean_q = strip_token_query(raw_q)
            redirect_loc = f"{self.prefix}/" + (f"?{clean_q}" if clean_q else "")
            ext_scheme = detect_external_scheme(request)
            redir_resp = web.Response(
                status=302,
                headers={
                    "Location": redirect_loc,
                    "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff",
                },
            )
            if cookie_to_set is not None:
                cookie_val, cookie_max_age = cookie_to_set
                redir_resp.set_cookie(
                    MAP_PROXY_COOKIE_NAME,
                    cookie_val,
                    path=self.prefix,
                    max_age=cookie_max_age,
                    httponly=True,
                    samesite="Lax",
                    secure=(ext_scheme == "https"),
                )
            return redir_resp

        sub_raw, clean_query, reject_status = self._resolve_validated_subpath(request, subpath)
        if reject_status or sub_raw is None:
            return _json_error("不允许访问该地图代理路径", 403, code="map_proxy_path_forbidden")

        upstream, auth_token, running = await asyncio.to_thread(self._resolve_upstream)
        if not running or not upstream:
            return _json_error(
                "陪伴地图服务未启动",
                503,
                code="map_companion_unavailable",
                extra={"installed": not self._closed, "running": False},
            )

        target = f"{upstream}{sub_raw}" + (f"?{clean_query}" if clean_query else "")
        parsed_up = urlsplit(upstream)
        parsed_tgt = urlsplit(target)
        if parsed_tgt.scheme != parsed_up.scheme or parsed_tgt.netloc != parsed_up.netloc:
            return _json_error("非法地图代理目标", 403, code="map_proxy_path_forbidden")

        upstream_origin = f"{parsed_up.scheme}://{parsed_up.netloc}"
        forward_headers, external_scheme = build_map_proxy_upstream_headers(
            request,
            upstream_origin,
            include_http_headers=True,
            upstream_auth_token=auth_token,
            prefix=self.prefix,
        )

        is_pack_import = sub_raw in ("/api/packs/import", "/packs/import")
        body_cap = MAP_PROXY_PACK_IMPORT_MAX_BODY_BYTES if is_pack_import else MAP_PROXY_MAX_BODY_BYTES
        is_sse_path = sub_raw in ("/events/stream", "/api/events/stream")

        body: Any = None
        too_large = False
        if getattr(request, "can_read_body", False):
            cl = getattr(request, "content_length", None)
            if cl is not None and cl > body_cap:
                return _json_error("请求体过大", 413, code="payload_too_large")
            if is_pack_import and getattr(request, "content", None) is not None:
                # Stream large offline pack uploads chunk-by-chunk to upstream without buffering in RAM
                async def _bounded_body_stream():
                    nonlocal too_large
                    seen = 0
                    async for chunk in request.content.iter_chunked(MAP_PROXY_STREAM_CHUNK_BYTES):
                        if not chunk:
                            continue
                        seen += len(chunk)
                        if seen > body_cap:
                            too_large = True
                            raise ValueError("payload_too_large")
                        yield chunk

                body = _bounded_body_stream()
            else:
                body = await request.read()
                if body is not None and len(body) > body_cap:
                    return _json_error("请求体过大", 413, code="payload_too_large")

        session = self._ensure_session()
        stream = None
        prepared = False
        try:
            async with session.request(
                request.method,
                target,
                headers=forward_headers,
                data=body,
                allow_redirects=False,
                auto_decompress=False,
                timeout=aiohttp.ClientTimeout(
                    total=None,
                    connect=10.0,
                    sock_connect=10.0,
                    sock_read=None if is_sse_path else 90.0,
                ),
            ) as response:
                resp_headers, is_sse, is_nobody = build_map_proxy_downstream_headers(
                    response.headers,
                    status=response.status,
                    method=request.method,
                    fallback_content_type=response.content_type or "",
                )
                stream = web.StreamResponse(status=response.status, reason=response.reason, headers=resp_headers)
                if cookie_to_set is not None and 200 <= response.status < 300:
                    cookie_val, cookie_max_age = cookie_to_set
                    stream.set_cookie(
                        MAP_PROXY_COOKIE_NAME,
                        cookie_val,
                        path=self.prefix,
                        max_age=cookie_max_age,
                        httponly=True,
                        samesite="Lax",
                        secure=(external_scheme == "https"),
                    )
                await stream.prepare(request)
                prepared = True

                if not is_nobody:
                    chunk_iter = (
                        response.content.iter_any()
                        if is_sse
                        else response.content.iter_chunked(MAP_PROXY_STREAM_CHUNK_BYTES)
                    )
                    async for chunk in chunk_iter:
                        if chunk:
                            await stream.write(chunk)
                await stream.write_eof()
                return stream
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if too_large and not prepared:
                return _json_error("请求体过大", 413, code="payload_too_large")
            if prepared and stream is not None:
                diagnostics.logger.debug("Map gateway proxy stream closed early (%s)", type(exc).__name__)
                try:
                    await stream.write_eof()
                except Exception:
                    pass
                return stream
            diagnostics.logger.debug("Map gateway HTTP proxy failed: %s", type(exc).__name__)
            return _json_error("陪伴地图服务连接失败", 503, code="map_companion_unavailable")

    async def handle_ws(
        self,
        request: Any,
        subpath: str = "/ws",
        auth_ctx: Mapping[str, Any] | None = None,
    ) -> Any:
        """CEP v1 ``ws_handler(request, subpath, auth_ctx)`` for bidirectional ``/map/ws``."""
        if web is None or aiohttp is None:
            return _json_error("aiohttp 不可用", 503, code="aiohttp_unavailable")
        ok_auth, _cookie = self._check_auth(request, auth_ctx)
        if not ok_auth:
            return _json_error("未授权的移动端请求", 401, code="unauthorized")

        sub_raw, clean_query, reject_status = self._resolve_validated_subpath(request, subpath or "/ws")
        if reject_status or sub_raw not in ("/ws", "/"):
            return _json_error("不允许访问该地图 WebSocket 路径", 403, code="map_proxy_path_forbidden")

        upstream, auth_token, running = await asyncio.to_thread(self._resolve_upstream)
        if not running or not upstream:
            return _json_error("陪伴地图服务未启动", 503, code="map_companion_unavailable")

        ws_target = f"{upstream}/ws" + (f"?{clean_query}" if clean_query else "")
        parsed_up = urlsplit(upstream)
        upstream_origin = f"{parsed_up.scheme}://{parsed_up.netloc}"
        ws_headers, _scheme = build_map_proxy_upstream_headers(
            request,
            upstream_origin,
            include_http_headers=False,
            upstream_auth_token=auth_token,
            prefix=self.prefix,
        )

        session = self._ensure_session()
        upstream_ws = None
        server_ws = None
        try:
            upstream_ws = await session.ws_connect(
                ws_target,
                headers=ws_headers,
                heartbeat=25.0,
                max_msg_size=4 * 1024 * 1024,
            )
        except Exception as exc:
            diagnostics.logger.debug("Map gateway WS upstream connect failed: %s", type(exc).__name__)
            return _json_error("陪伴地图 WebSocket 连接失败", 503, code="map_companion_unavailable")

        server_ws = web.WebSocketResponse(heartbeat=25.0, autoping=True, max_msg_size=4 * 1024 * 1024)
        try:
            await server_ws.prepare(request)
        except BaseException:
            await upstream_ws.close()
            raise
        self._active_websockets.add(server_ws)

        async def _pump(src: Any, dst: Any) -> None:
            async for msg in src:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    await dst.send_str(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    await dst.send_bytes(msg.data)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                    break

        t_up = asyncio.create_task(_pump(server_ws, upstream_ws))
        t_down = asyncio.create_task(_pump(upstream_ws, server_ws))
        try:
            await asyncio.wait({t_up, t_down}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (t_up, t_down):
                task.cancel()
            await asyncio.gather(t_up, t_down, return_exceptions=True)
            self._active_websockets.discard(server_ws)
            for ws_obj in (upstream_ws, server_ws):
                if ws_obj is not None and not getattr(ws_obj, "closed", True):
                    try:
                        await ws_obj.close()
                    except Exception:
                        pass
        return server_ws

    async def aclose(self) -> None:
        """Close all proxied WebSockets and HTTP client session cleanly."""
        self._closed = True
        for ws_obj in list(self._active_websockets):
            try:
                if not getattr(ws_obj, "closed", True):
                    await ws_obj.close()
            except Exception:
                pass
        self._active_websockets.clear()
        sess = self._client_session
        self._client_session = None
        if sess is not None and not getattr(sess, "closed", True):
            try:
                await sess.close()
            except Exception:
                pass

    def close(self) -> None:
        """Synchronous close hook (schedules async teardown when a loop is running)."""
        self._closed = True
        try:
            loop = asyncio.get_running_loop()
            if not loop.is_closed():
                loop.create_task(self.aclose())
        except RuntimeError:
            self._active_websockets.clear()


__all__ = [
    "MAP_COMPANION_AUTH_TOKEN_FILENAME",
    "MAP_COMPANION_AUTH_TOKEN_HEADER",
    "MAP_PROXY_ALLOWED_EXACT",
    "MAP_PROXY_ALLOWED_PREFIXES",
    "MAP_PROXY_COOKIE_NAME",
    "MAP_PROXY_COOKIE_PATH",
    "MAP_PROXY_PREFIX",
    "MAP_PROXY_ROOT_STATIC_EXTS",
    "MapGatewayMount",
    "build_map_proxy_downstream_headers",
    "build_map_proxy_upstream_headers",
    "derive_map_cookie_hmac_key",
    "detect_external_host",
    "detect_external_scheme",
    "extract_map_session_cookie",
    "is_loopback_map_url",
    "is_map_proxy_request_path",
    "sign_map_session_cookie",
    "strip_token_query",
    "validate_map_proxy_path",
    "verify_map_session_cookie_signature",
]
