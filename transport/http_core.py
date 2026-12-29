"""Framework-neutral request / result primitives + handler registry (ZERO aiohttp / quart imports).

Every shared route handler has the signature::

    async def handler(ctx: RouterContext, req: NeutralRequest) -> HttpResult

and is registered by key with :func:`route_handler`. Adapters translate their native request
into a :class:`NeutralRequest` and the returned :class:`HttpResult` into a native response:

* ``bridges/web_server.py`` (aiohttp standalone)  -> ``transport == "standalone"``
* ``main.py`` (AstrBot Dashboard ``register_web_api``) -> ``transport == "dashboard"``

Envelope contract (unchanged from the legacy per-adapter handlers):

* ``ok(data)``  -> ``{"status": "ok", "data": data}`` with HTTP 200.
* ``err(msg, status)`` -> ``{"status": "error", "message": msg}``; the standalone adapter emits
  ``status`` as the real HTTP code, the Dashboard adapter returns the bare dict (AstrBot wraps
  it with HTTP 200) unless ``strict_status=True``.
* Conditional ``If-None-Match`` -> ``304`` is honoured only where ``req.conditional`` is true
  (standalone), exactly like the legacy handlers.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from ..core import diagnostics
except ImportError:  # pragma: no cover - flat sys.path layout
    from core import diagnostics

PLUGIN_NAME = "astrbot_plugin_map_companion"
STANDALONE = "standalone"
DASHBOARD = "dashboard"
TRUTHY: tuple[str, ...] = ("1", "true", "yes")
#: Tile base the Dashboard iframe uses for relative MapLibre sources (legacy ``main.py`` constant).
DASHBOARD_TILE_BASE = f"/api/v1/plugins/extensions/{PLUGIN_NAME}/page"


def ok_envelope(data: Any) -> dict[str, Any]:
    return {"status": "ok", "data": data}


def err_envelope(message: str) -> dict[str, Any]:
    return {"status": "error", "message": message}


# --------------------------------------------------------------------------- Results
@dataclass
class HttpResult:
    """Neutral response.

    ``kind``:
      * ``json``  - ``body`` is JSON-serialisable (envelope or raw document).
      * ``bytes`` - ``body`` is ``bytes``; ``content_type`` may be ``None`` (e.g. 204/304/416).
      * ``file``  - ``body`` is a :class:`pathlib.Path` streamed by the adapter.
      * ``text``  - ``body`` is ``str``.
    """

    kind: str
    body: Any = None
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    content_type: str | None = None
    strict_status: bool = False


def ok(data: Any) -> HttpResult:
    return HttpResult("json", ok_envelope(data))


def err(message: str, status: int = 400, *, strict: bool = False, headers: dict[str, str] | None = None) -> HttpResult:
    return HttpResult("json", err_envelope(message), status=status, headers=dict(headers or {}), strict_status=strict)


_CREDENTIAL_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")
_WIN_PATH_RE = re.compile(r"(?i)\b[a-z]:\\[^\s'\",;)}\]]+")
_UNIX_PATH_RE = re.compile(r"(?<![a-zA-Z0-9_:])/(?:Users|home|var|etc|tmp|opt|srv|root|proc|app|data)/[^\s'\",;)}\]]+")
_INTERNAL_EXC_RE = re.compile(r"(?i)\b(?:traceback|sqlite3|operationalerror|integrityerror|errno\s+\d+|file\s+\"[^\"]+\", line \d+)\b")


def sanitize_user_error(exc: Exception | str, fallback: str = "请求参数无效，请检查后重试。") -> str:
    """Clean a user-facing validation error string so filesystem paths/credentials/SQL never leak."""
    raw = str(exc or "").strip()
    if not raw:
        return fallback
    if _INTERNAL_EXC_RE.search(raw):
        return fallback
    cleaned = _CREDENTIAL_URL_RE.sub(r"\1***:***@", raw)
    cleaned = _WIN_PATH_RE.sub("[路径已脱敏]", cleaned)
    cleaned = _UNIX_PATH_RE.sub("[路径已脱敏]", cleaned)
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > 280:
        cleaned = cleaned[:277] + "..."
    return cleaned or fallback


def internal_error(
    context: str,
    exc: Exception,
    message: str = "服务暂时不可用，请稍后重试。",
    *,
    status: int = 500,
    headers: dict[str, str] | None = None,
) -> HttpResult:
    """Log detailed failure server-side and return a redacted error message (never echo paths/SQL)."""
    diagnostics.logger.warning("%s failed (%s)", context, type(exc).__name__)
    return err(message, status, headers=headers)


def safe_handler_error(
    context: str,
    exc: Exception,
    fallback: str = "操作暂时不可用，请稍后重试。",
    *,
    prefix: str = "",
    status: int = 500,
    value_error_status: int = 400,
    headers: dict[str, str] | None = None,
) -> HttpResult:
    """Expose sanitized ``ValueError`` messages; redact every unexpected exception via ``internal_error``."""
    if isinstance(exc, ValueError):
        msg = sanitize_user_error(exc, fallback=fallback)
        if prefix and not msg.startswith(prefix):
            msg = f"{prefix}{msg}"
        return err(msg, value_error_status, headers=headers)
    safe_msg = fallback
    if prefix and not safe_msg.startswith(prefix):
        safe_msg = f"{prefix}{safe_msg}"
    return internal_error(context, exc, safe_msg, status=status, headers=headers)


def json_result(
    body: Any,
    status: int = 200,
    *,
    headers: dict[str, str] | None = None,
    strict: bool = False,
) -> HttpResult:
    return HttpResult("json", body, status=status, headers=dict(headers or {}), strict_status=strict)


def binary(
    body: bytes,
    content_type: str | None,
    status: int = 200,
    *,
    headers: dict[str, str] | None = None,
) -> HttpResult:
    return HttpResult("bytes", body, status=status, headers=dict(headers or {}), content_type=content_type)


def empty(status: int, *, headers: dict[str, str] | None = None) -> HttpResult:
    """Body-less response (``204`` / ``304`` / ``416``) without an explicit content type."""
    return HttpResult("bytes", None, status=status, headers=dict(headers or {}), content_type=None)


def file_result(path: Path, *, headers: dict[str, str] | None = None) -> HttpResult:
    return HttpResult("file", Path(path), headers=dict(headers or {}))


def text_result(text: str, content_type: str = "text/plain") -> HttpResult:
    return HttpResult("text", text, content_type=content_type)


def json_error_bytes(message: str, status: int, *, headers: dict[str, str] | None = None) -> HttpResult:
    """Error envelope serialised as ``application/json`` bytes with a REAL status on every adapter."""
    raw = json.dumps(err_envelope(message), ensure_ascii=False).encode("utf-8")
    return binary(raw, "application/json", status, headers=headers)


# --------------------------------------------------------------------------- Uploads
@dataclass
class Upload:
    """Neutral multipart upload result."""

    found: bool = False
    data: bytes | None = None
    filename: str | None = None
    fields: dict[str, str] = field(default_factory=dict)
    too_large: bool = False
    spool_path: Path | None = None


MultipartLoader = Callable[..., Awaitable[Upload]]


# --------------------------------------------------------------------------- Request
class NeutralRequest:
    """Tiny framework-neutral view of an inbound HTTP request."""

    def __init__(
        self,
        *,
        transport: str,
        method: str = "GET",
        query: Mapping[str, Any] | None = None,
        path_params: Mapping[str, Any] | None = None,
        headers: Mapping[str, Any] | None = None,
        content_type: str = "",
        is_multipart: bool = False,
        json_loader: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
        body_loader: Callable[[], Awaitable[bytes]] | None = None,
        multipart_loader: MultipartLoader | None = None,
        remote: str = "",
        scheme: str = "http",
        host: str = "",
        query_string: str = "",
        raw_path: str = "",
        raw: Any = None,
    ) -> None:
        self.transport = transport
        self.method = str(method or "GET").upper()
        self.query: Mapping[str, Any] = query if query is not None else {}
        self.path_params: dict[str, str] = {str(k): str(v) for k, v in dict(path_params or {}).items()}
        self.headers: Mapping[str, Any] = headers if headers is not None else {}
        self.content_type = str(content_type or "").lower()
        self.is_multipart = bool(is_multipart)
        self._json_loader = json_loader
        self._body_loader = body_loader
        self._multipart_loader = multipart_loader
        self._json_cache: dict[str, Any] | None = None
        self.remote = str(remote or "")
        self.scheme = str(scheme or "http")
        self.host = str(host or "")
        self.query_string = str(query_string or "")
        self.raw_path = str(raw_path or "")
        self.raw = raw

    # ------------------------------------------------------------ Flags
    @property
    def is_dashboard(self) -> bool:
        return self.transport == DASHBOARD

    @property
    def is_standalone(self) -> bool:
        return self.transport == STANDALONE

    @property
    def conditional(self) -> bool:
        """Whether ``If-None-Match`` revalidation (``304``) is honoured on this transport."""
        return self.transport == STANDALONE

    # ------------------------------------------------------------ Accessors
    def q(self, name: str, default: Any = None) -> Any:
        try:
            val = self.query.get(name)
        except Exception:
            val = None
        return default if val is None else val

    def qs(self, name: str, default: str = "") -> str:
        """Query value as stripped-free ``str`` (``""`` when absent/empty)."""
        return str(self.q(name) or default)

    def q_ids(self, name: str) -> frozenset[str] | None:
        """A missing selection differs from an explicit empty selection."""
        if self.q(name) is None:
            return None
        return frozenset(item.strip() for item in self.qs(name).split(",") if item.strip())

    def q_flag(self, name: str) -> bool:
        return str(self.q(name) or "").strip().lower() in TRUTHY

    def param(self, name: str, default: str = "") -> str:
        val = self.path_params.get(name)
        return default if val is None else val

    def header(self, name: str) -> str | None:
        hdrs = self.headers
        try:
            val = hdrs.get(name)
            if val is None:
                val = hdrs.get(name.lower())
        except Exception:
            val = None
        return None if val is None else str(val)

    def if_none_match(self, etag: str) -> bool:
        if not self.conditional or not etag:
            return False
        raw = self.header("If-None-Match")
        if not raw:
            return False
        target = etag.strip()
        target_bare = target[2:] if target.startswith("W/") else target
        for token in raw.split(","):
            cand = token.strip()
            if not cand:
                continue
            if cand == "*":
                return True
            cand_bare = cand[2:] if cand.startswith("W/") else cand
            if cand == target or cand_bare == target_bare:
                return True
        return False

    def accepts_gzip(self) -> bool:
        if not self.is_standalone:
            return False
        weights: dict[str, float] = {}
        for part in (self.header("Accept-Encoding") or "").lower().split(","):
            name, *parameters = (item.strip() for item in part.split(";"))
            if name not in ("gzip", "identity", "*"):
                continue
            weight = 1.0
            for parameter in parameters:
                key, sep, raw = parameter.partition("=")
                if key.strip() != "q":
                    continue
                try:
                    q = float(raw) if sep else 0.0
                except ValueError:
                    q = 0.0
                weight = min(weight, q if 0 <= q <= 1 else 0.0)
            weights[name] = min(weights.get(name, 1.0), weight)
        gzip_weight = weights.get("gzip", weights.get("*", 0.0))
        return gzip_weight > 0 and gzip_weight >= weights.get("identity", 0.0)

    # ------------------------------------------------------------ Bodies
    async def json(self, *, require_object: bool = False) -> dict[str, Any]:
        if self.is_multipart:
            self._json_object = False
            self._json_cache = {}
            if require_object:
                raise ValueError("请求正文必须是有效的 JSON 对象。")
            return self._json_cache
        if self._json_cache is None:
            data: Any = {}
            if self._json_loader is not None:
                data = await self._json_loader()
            self._json_object = isinstance(data, dict)
            self._json_cache = data if self._json_object else {}
        if require_object and not getattr(self, "_json_object", False):
            raise ValueError("请求正文必须是有效的 JSON 对象。")
        return self._json_cache

    async def read(self) -> bytes:
        if self._body_loader is None:
            return b""
        return await self._body_loader()

    async def multipart(
        self,
        file_fields: tuple[str, ...],
        max_bytes: int | None = None,
        *,
        spool_dir: Path | None = None,
    ) -> Upload:
        if self._multipart_loader is None:
            return Upload()
        if spool_dir is not None:
            try:
                sig = inspect.signature(self._multipart_loader)
            except (TypeError, ValueError):
                sig = None
            if sig is not None and "spool_dir" in sig.parameters:
                return await self._multipart_loader(tuple(file_fields), max_bytes, spool_dir=spool_dir)
        return await self._multipart_loader(tuple(file_fields), max_bytes)


# --------------------------------------------------------------------------- Context
class RouterContext:
    """Service + bridge handles shared by both adapters.

    ``server`` is the :class:`bridges.web_server.MapWebServer` (ports, pages dir, bridges);
    ``plugin`` is the AstrBot Star (Dashboard adapter only) whose attributes take precedence.
    """

    def __init__(self, server: Any, plugin: Any = None) -> None:
        self.server = server
        self.plugin = plugin

    def _pick(self, name: str) -> Any:
        if self.plugin is not None:
            val = getattr(self.plugin, name, None)
            if val is not None:
                return val
        return getattr(self.server, name, None)

    @property
    def service(self) -> Any:
        return self._pick("service")

    @property
    def scene_art_bridge(self) -> Any:
        return self._pick("scene_art_bridge")

    @property
    def memory_bridge(self) -> Any:
        return self._pick("memory_bridge")

    @property
    def avatar_bridge(self) -> Any:
        return self._pick("avatar_bridge")

    @property
    def user_avatar_bridge(self) -> Any:
        return self._pick("user_avatar_bridge")

    @property
    def brand_icon_bridge(self) -> Any:
        return self._pick("brand_icon_bridge")

    @property
    def tunnel_manager(self) -> Any:
        return self._pick("tunnel_manager")

    @property
    def companion_bridge(self) -> Any:
        cb = self._pick("companion_bridge")
        if cb is not None:
            return cb
        return getattr(self.scene_art_bridge, "_companion_bridge", None)

    @property
    def pages_dir(self) -> Path:
        return Path(getattr(self.server, "pages_dir"))

    @property
    def bound_port(self) -> int | None:
        return getattr(self.server, "bound_port", None)

    @property
    def preferred_port(self) -> int:
        return int(getattr(self.server, "preferred_port", 0) or 0)

    @property
    def base_url(self) -> str:
        return str(getattr(self.server, "base_url", ""))


Handler = Callable[[RouterContext, NeutralRequest], Awaitable[HttpResult]]
HANDLERS: dict[str, Handler] = {}


def route_handler(*keys: str) -> Callable[[Handler], Handler]:
    """Register a shared handler under one or more route-table keys."""

    def _decorator(fn: Handler) -> Handler:
        for key in keys:
            if key in HANDLERS and HANDLERS[key] is not fn:
                raise RuntimeError(f"Duplicate shared route handler key: {key}")
            HANDLERS[key] = fn
        return fn

    return _decorator


def effective_request_scope(
    req: NeutralRequest | Any,
    payload: Mapping[str, Any] | None = None,
    fields: Mapping[str, Any] | None = None,
) -> str:
    """Fail-closed effective scope across all query values (HPP-safe), JSON body, and multipart fields.

    If ANY source or duplicate query/field value carries a non-empty ``scope`` or ``scope_kind``
    other than ``"private"``, returns ``"group"`` so later/body fields can never override a group scope.
    """
    def _iter_values(mapping: Any, key: str) -> list[Any]:
        if mapping is None:
            return []
        for multi_attr in ("getall", "getlist"):
            fn = getattr(mapping, multi_attr, None)
            if callable(fn):
                try:
                    vals = fn(key)
                    if isinstance(vals, (list, tuple)):
                        return list(vals)
                except KeyError:
                    return []
                except Exception:
                    pass
        multi_items_fn = getattr(mapping, "multi_items", None)
        if callable(multi_items_fn):
            try:
                return [v for k, v in multi_items_fn() if k == key]
            except Exception:
                pass
        lists_fn = getattr(mapping, "lists", None)
        if callable(lists_fn):
            try:
                for k, vals in lists_fn():
                    if k == key:
                        return list(vals)
                return []
            except Exception:
                pass
        get_fn = getattr(mapping, "get", None)
        if callable(get_fn):
            try:
                v = get_fn(key)
            except Exception:
                v = None
            if isinstance(v, (list, tuple)):
                return list(v)
            return [] if v is None else [v]
        return []

    query_obj = getattr(req, "query", None)
    checked_query = False
    if query_obj is not None:
        checked_query = True
        for key in ("scope", "scope_kind"):
            for raw_val in _iter_values(query_obj, key):
                val = str(raw_val or "").strip().lower()
                if val and val != "private":
                    return "group"
    qs_fn = getattr(req, "qs", None)
    if not checked_query and callable(qs_fn):
        for key in ("scope", "scope_kind"):
            val = str(qs_fn(key) or "").strip().lower()
            if val and val != "private":
                return "group"
    for mapping in (payload, fields):
        if mapping is not None:
            for key in ("scope", "scope_kind"):
                for raw_val in _iter_values(mapping, key):
                    val = str(raw_val or "").strip().lower()
                    if val and val != "private":
                        return "group"
    return "private"


def body_call(
    method: str,
    *,
    prefix: str = "",
    status: int = 400,
    value_error_status: int | None = None,
) -> Handler:
    """Descriptor-style handler: ``ctx.service.<method>(json_body)`` -> ``ok`` / ``err``.

    ``value_error_status`` (when set) maps ``ValueError`` to ``err(str(exc), value_error_status)``;
    every other exception becomes ``err(f"{prefix}{exc}", status)``.
    """

    async def _handler(ctx: RouterContext, req: NeutralRequest) -> HttpResult:
        try:
            payload = await req.json(require_object=method in ("cancel_itinerary", "plan_itinerary", "respond_arrival_prompt", "queue_next_stop"))
            if method == "cancel_itinerary" and not payload:
                return err("请指定要取消的行程。", 400)
            eff_scope = effective_request_scope(req, payload=payload)
            if eff_scope != "private":
                payload = {**payload, "scope": "group", "scope_kind": "group"}
            if method in ("pin_photo", "update_photo_pin", "add_memory", "cancel_itinerary", "plan_itinerary") and eff_scope != "private":
                return err("仅限私聊窗口操作。", 403, strict=True)
            fn = getattr(ctx.service, method)
            if inspect.iscoroutinefunction(fn):
                res = await fn(payload)
            else:
                res = await asyncio.to_thread(fn, payload)
                if inspect.isawaitable(res):
                    res = await res
            return ok(res)
        except PermissionError as exc:
            msg = sanitize_user_error(exc, fallback="群聊模式下禁止执行私密修改或敏感操作。")
            return err(msg, 403, strict=True)
        except ValueError as exc:
            ve_status = value_error_status if value_error_status is not None else status
            msg = sanitize_user_error(exc)
            if prefix and not msg.startswith(prefix):
                msg = f"{prefix}{msg}"
            return err(msg, ve_status)
        except Exception as exc:
            safe_msg = f"{prefix}服务暂时不可用，请稍后重试。" if prefix else "操作暂时不可用，请稍后重试。"
            return internal_error(f"body_call:{method}", exc, safe_msg, status=status if status >= 500 else 500)

    _handler.__name__ = f"body_call_{method}"
    return _handler


_UNSAFE_HOST_CHARS: tuple[str, ...] = ("/", "\\", "@", " ", "\t", "\r", "\n")


def standalone_tile_base(req: NeutralRequest) -> str:
    """Absolute ``{scheme}://{host}{prefix}/api`` base honouring sanitised ``X-Forwarded-*`` headers."""
    fwd_proto = (req.header("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    scheme = fwd_proto if fwd_proto in ("http", "https") else req.scheme
    fwd_host = (req.header("X-Forwarded-Host") or "").split(",")[0].strip()
    host = fwd_host if (fwd_host and not any(ch in fwd_host for ch in _UNSAFE_HOST_CHARS)) else req.host
    raw_prefix = (req.header("X-Forwarded-Prefix") or "").split(",")[0].strip().rstrip("/")
    prefix = raw_prefix if (raw_prefix.startswith("/") and "://" not in raw_prefix and ".." not in raw_prefix) else ""
    return f"{scheme}://{host}{prefix}/api"


def cached_binary(
    req: NeutralRequest,
    raw: bytes,
    content_type: str,
    etag: str,
    *,
    cache_control: str,
    extra: dict[str, str] | None = None,
    not_modified_headers: dict[str, str] | None = None,
) -> HttpResult:
    """Binary payload with quoted ``etag`` + ``Cache-Control`` and standalone-only ``304``.

    ``not_modified_headers`` defaults to ``{"ETag": etag}`` (legacy image endpoints); pass the
    full header dict to mirror endpoints that echoed every header on ``304``.
    """
    headers = {"ETag": etag, "Cache-Control": cache_control, "X-Content-Type-Options": "nosniff"}
    if extra:
        headers.update(extra)
    if req.if_none_match(etag):
        return empty(304, headers=not_modified_headers if not_modified_headers is not None else {"ETag": etag})
    return binary(raw, content_type, headers=headers)
