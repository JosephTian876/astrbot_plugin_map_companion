"""Centralized proxy configuration, domestic bypass matching, SSRF-safe allowlisted
HTTP fetching, and connectivity probing for ``astrbot_plugin_map_companion``.

Pure ``core/`` module: ZERO AstrBot host imports and ZERO third-party HTTP clients.
The actual bytes-on-the-wire are delegated to an injectable async transport
(:func:`set_http_transport`). ``bridges/http_transport.py`` installs the pooled
aiohttp/httpx transport at runtime; when none is installed, a pure-stdlib
``urllib`` fallback (run via ``asyncio.to_thread``) is used.
"""

from __future__ import annotations

import asyncio
import contextvars
import gzip
import io
import ipaddress
import os
import posixpath
import socket
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Protocol, runtime_checkable
from urllib.parse import unquote, urlencode, urlparse, urlsplit, urlunsplit

from . import diagnostics

MAX_TILEJSON_DECOMPRESSED_BYTES: int = 1 * 1024 * 1024
MAX_PROXY_DECOMPRESSED_BYTES: int = 8 * 1024 * 1024

_HTTP_REQUEST_SCOPE: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "mc_http_request_scope",
    default=None,
)


def get_active_http_request_scope() -> dict[str, Any] | None:
    """Return the active per-request scope dict for timeout attribution, if inside ``http_get_bytes``."""
    return _HTTP_REQUEST_SCOPE.get()


class GzipSizeLimitError(ValueError):
    """Raised when a compressed gzip/deflate stream exceeds its safe output byte limit."""


def decompress_gzip_bounded(
    data: bytes,
    max_bytes: int = MAX_PROXY_DECOMPRESSED_BYTES,
) -> bytes:
    """Stream-decompress gzip bytes with a strict output-size cap (anti-gzip-bomb)."""
    limit = max(1, int(max_bytes))
    chunks: list[bytes] = []
    total = 0
    with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gz:
        while True:
            to_read = min(65536, limit + 1 - total)
            chunk = gz.read(to_read)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise GzipSizeLimitError(f"Gzip payload exceeds bounded limit ({limit} bytes)")
            chunks.append(chunk)
    return b"".join(chunks)


def decompress_deflate_bounded(
    data: bytes,
    max_bytes: int = MAX_PROXY_DECOMPRESSED_BYTES,
) -> bytes:
    """Stream-decompress zlib/raw-deflate bytes with a strict output-size cap."""
    limit = max(1, int(max_bytes))
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            decomp = zlib.decompressobj(wbits)
            out = decomp.decompress(data, limit + 1)
            if len(out) > limit or decomp.unconsumed_tail:
                raise GzipSizeLimitError(f"Deflate payload exceeds bounded limit ({limit} bytes)")
            tail = decomp.flush(max(1, limit + 1 - len(out)))
            if len(out) + len(tail) > limit or decomp.unconsumed_tail:
                raise GzipSizeLimitError(f"Deflate payload exceeds bounded limit ({limit} bytes)")
            return out + tail
        except zlib.error:
            if wbits == -zlib.MAX_WBITS:
                raise
    raise ValueError("Invalid deflate stream")

DEFAULT_PROXY_BYPASS_DOMAINS: tuple[str, ...] = (
    "localhost",
    "127.0.0.1",
    "::1",
    ".amap.com",
    "restapi.amap.com",
)

ALLOWED_PROXY_SCHEMES: frozenset[str] = frozenset({
    "http",
    "https",
    "socks5",
    "socks5h",
})

# Strict SSRF-safe allowlist for Tier-1 MapLibre / OSM / OpenFreeMap (live viewport vector 3D only,
# zero bulk offline scraping) / Esri Satellite, Dark Gray & Labels / AWS Open Terrarium DEM /
# NASA GIBS / EOX Sentinel-2 / Tianditu / Wikipedia / Panoramax / KartaView.
# NEVER includes CARTO (requires API key) or Google commercial 3D / Photorealistic / StreetView / Cesium commercial mesh endpoints.
ALLOWED_TILE_STYLE_PROXY_HOSTS: frozenset[str] = frozenset({
    "tile.openstreetmap.org",
    "a.tile.openstreetmap.org",
    "b.tile.openstreetmap.org",
    "c.tile.openstreetmap.org",
    "tiles.openfreemap.org",
    "server.arcgisonline.com",
    "services.arcgisonline.com",
    "s3.amazonaws.com",
    "gibs.earthdata.nasa.gov",
    "tiles.maps.eox.at",
    "t0.tianditu.gov.cn",
    "t1.tianditu.gov.cn",
    "t2.tianditu.gov.cn",
    "t3.tianditu.gov.cn",
    "t4.tianditu.gov.cn",
    "t5.tianditu.gov.cn",
    "t6.tianditu.gov.cn",
    "t7.tianditu.gov.cn",
    "zh.wikipedia.org",
    "en.wikipedia.org",
    "upload.wikimedia.org",
    "thumb.wikimedia.org",
    "api.panoramax.xyz",
    "panoramax.ign.fr",
    "panoramax.openstreetmap.fr",
    "panoramax.mapcomplete.org",
    "images.panoramax.basi.re",
    "panoramax.liswu.fr",
    "panoramax.fabmob.io",
    "panoramax.osm.ch",
    "panoramax.geo.data.gouv.fr",
    "api.kartaview.org",
})

_PANORAMAX_MEDIA_PREFIXES: tuple[str, ...] = (
    "/api/",
    "/images/",
    "/derivates/",
    "/permanent/",
    "/pictures/",
    "/main-pictures/",
)

# Path-prefix restrictions for multi-tenant cloud & public API hosts so SSRF cannot reach unrelated endpoints.
ALLOWED_PROXY_HOST_PATH_PREFIXES: dict[str, tuple[str, ...]] = {
    "tiles.openfreemap.org": (
        "/styles/",
        "/planet",
        "/backup_planet",
        "/sprites/",
        "/fonts/",
        "/natural_earth/",
        "/media/",
    ),
    "s3.amazonaws.com": ("/elevation-tiles-prod/terrarium/",),
    "services.arcgisonline.com": (
        "/arcgis/rest/services/reference/",
        "/arcgis/rest/services/world_imagery/",
        "/arcgis/rest/services/canvas/",
        "/arcgis/rest/services/world_street_map/",
    ),
    "server.arcgisonline.com": (
        "/arcgis/rest/services/reference/",
        "/arcgis/rest/services/world_imagery/",
        "/arcgis/rest/services/canvas/",
        "/arcgis/rest/services/world_street_map/",
    ),
    "gibs.earthdata.nasa.gov": ("/wmts/epsg3857/best/",),
    "tiles.maps.eox.at": ("/wmts/1.0.0/",),
    "zh.wikipedia.org": ("/w/api.php", "/api/rest_v1/page/summary/"),
    "en.wikipedia.org": ("/w/api.php", "/api/rest_v1/page/summary/"),
    "upload.wikimedia.org": ("/wikipedia/",),
    "thumb.wikimedia.org": ("/wikipedia/",),
    "api.panoramax.xyz": ("/api/",),
    "panoramax.ign.fr": _PANORAMAX_MEDIA_PREFIXES,
    "panoramax.openstreetmap.fr": _PANORAMAX_MEDIA_PREFIXES,
    "panoramax.mapcomplete.org": _PANORAMAX_MEDIA_PREFIXES,
    "images.panoramax.basi.re": ("/derivates/", "/permanent/"),
    "panoramax.liswu.fr": _PANORAMAX_MEDIA_PREFIXES,
    "panoramax.fabmob.io": _PANORAMAX_MEDIA_PREFIXES,
    "panoramax.osm.ch": _PANORAMAX_MEDIA_PREFIXES,
    "panoramax.geo.data.gouv.fr": _PANORAMAX_MEDIA_PREFIXES,
    "api.kartaview.org": ("/2.0/photo/",),
}

_WMTS_OPEN_GRID_HOSTS: frozenset[str] = frozenset({
    "gibs.earthdata.nasa.gov",
    "tiles.maps.eox.at",
})

_FORBIDDEN_PROXY_SUBSTRINGS: tuple[str, ...] = (
    "google",
    "googleapis",
    "photorealistic",
    "streetview",
    "cesium_mesh",
)

DEFAULT_USER_AGENT = "AstrBot-MapCompanion/1.1.1"
WIKIMEDIA_USER_AGENT = (
    "AstrBotMapCompanion/1.1.1 "
    "(https://github.com/JosephTian876/astrbot_plugin_map_companion; map-companion@astrbot.app)"
)
HOST_CONCURRENCY_LIMITS: dict[str, int] = {
    "s3.amazonaws.com": 6,
}

_HOST_SEMAPHORES: dict[tuple[int, str], asyncio.Semaphore] = {}


class HttpTransportResponse(NamedTuple):
    """Raw transport result: ``(status, body, content_type, location)``."""

    status: int
    body: bytes
    content_type: str
    location: str = ""


@runtime_checkable
class HttpTransport(Protocol):
    """Injectable async HTTP GET transport (policy-free: no bypass/SSRF/UA decisions)."""

    async def fetch(
        self,
        url: str,
        *,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        proxy: str | None,
        timeout_seconds: float,
        max_bytes: int,
        auto_decompress: bool,
    ) -> HttpTransportResponse: ...


_SOCKS_UNAVAILABLE_MSG = "当前运行环境缺少 httpx/socksio，无法使用 SOCKS5 代理，请改用 HTTP 代理。"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def _urllib_get_sync(
    url: str,
    params: Mapping[str, Any] | None,
    headers: Mapping[str, str],
    proxy: str | None,
    timeout_seconds: float,
    max_bytes: int,
    auto_decompress: bool,
) -> HttpTransportResponse:
    full_url = url
    if params:
        parts = urlsplit(url)
        extra = urlencode([(str(k), str(v)) for k, v in params.items()])
        full_url = urlunsplit(parts._replace(query=f"{parts.query}&{extra}" if parts.query else extra))
    proxies = {"http": proxy, "https": proxy} if proxy else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _NoRedirectHandler())
    req = urllib.request.Request(full_url, headers=dict(headers), method="GET")
    try:
        resp: Any = opener.open(req, timeout=max(0.25, float(timeout_seconds)))
    except urllib.error.HTTPError as err:
        resp = err
    try:
        status = int(getattr(resp, "status", None) or resp.getcode() or 0)
        hdrs = resp.headers
        chunks: list[bytes] = []
        total = 0
        if getattr(resp, "fp", True) is not None:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise RuntimeError("响应体积超出安全上限")
                chunks.append(chunk)
    finally:
        try:
            resp.close()
        except Exception:
            pass
    body = b"".join(chunks)
    encoding = str(hdrs.get("Content-Encoding") or "").lower() if hdrs is not None else ""
    if auto_decompress and body and encoding:
        try:
            if "gzip" in encoding:
                body = decompress_gzip_bounded(body, max_bytes)
            elif "deflate" in encoding:
                body = decompress_deflate_bounded(body, max_bytes)
        except GzipSizeLimitError as exc:
            raise RuntimeError("响应体积超出安全上限") from exc
        if len(body) > max_bytes:
            raise RuntimeError("响应体积超出安全上限")
    ctype = (hdrs.get("Content-Type") if hdrs is not None else None) or "application/octet-stream"
    location = str((hdrs.get("Location") if hdrs is not None else None) or "").strip()
    return HttpTransportResponse(status, body, ctype, location)


class StdlibHttpTransport:
    """Pure-stdlib ``urllib`` fallback transport (direct / HTTP(S) proxies; no SOCKS5)."""

    name = "urllib"

    async def fetch(
        self,
        url: str,
        *,
        params: dict[str, Any] | None,
        headers: dict[str, str],
        proxy: str | None,
        timeout_seconds: float,
        max_bytes: int,
        auto_decompress: bool,
    ) -> HttpTransportResponse:
        if proxy and proxy.lower().startswith(("socks5://", "socks5h://")):
            raise RuntimeError(_SOCKS_UNAVAILABLE_MSG)
        return await asyncio.to_thread(
            _urllib_get_sync, url, params, headers, proxy, timeout_seconds, max_bytes, auto_decompress
        )

    async def note_timeout(self, proxy: str | None) -> None:
        return None

    async def reset(self) -> None:
        return None


_STDLIB_TRANSPORT = StdlibHttpTransport()
_HTTP_TRANSPORT: Any | None = None


def set_http_transport(transport: Any | None) -> Any | None:
    """Install (or clear with ``None``) the async HTTP transport; returns the previous one."""
    global _HTTP_TRANSPORT
    if transport is not None and not callable(getattr(transport, "fetch", None)):
        raise TypeError("HTTP transport must provide an async fetch(url, **kwargs) method")
    previous = _HTTP_TRANSPORT
    _HTTP_TRANSPORT = transport
    return previous


def get_installed_http_transport() -> Any | None:
    """Return the explicitly installed transport (``None`` when only the stdlib fallback is active)."""
    return _HTTP_TRANSPORT


def get_http_transport() -> Any:
    """Return the active transport: the installed one, else the pure-stdlib ``urllib`` fallback."""
    return _HTTP_TRANSPORT if _HTTP_TRANSPORT is not None else _STDLIB_TRANSPORT


def is_wikimedia_host(host: str | None) -> bool:
    """Return True for Wikimedia/Wikipedia hosts requiring a Robot-Policy compliant User-Agent."""
    clean = str(host or "").strip().lower().rstrip(".")
    return (
        clean == "wikipedia.org"
        or clean == "wikimedia.org"
        or clean.endswith(".wikipedia.org")
        or clean.endswith(".wikimedia.org")
    )


def _get_host_semaphore(host: str | None) -> asyncio.Semaphore | None:
    """Return a per-event-loop concurrency semaphore for throttled upstream hosts (e.g. AWS S3 DEMs)."""
    clean = str(host or "").strip().lower().rstrip(".")
    limit = HOST_CONCURRENCY_LIMITS.get(clean)
    if not limit:
        return None
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        return None
    key = (loop_id, clean)
    sem = _HOST_SEMAPHORES.get(key)
    if sem is None:
        if len(_HOST_SEMAPHORES) >= 32:
            for stale_key in list(_HOST_SEMAPHORES.keys()):
                if stale_key[0] != loop_id:
                    _HOST_SEMAPHORES.pop(stale_key, None)
        sem = asyncio.Semaphore(int(limit))
        _HOST_SEMAPHORES[key] = sem
    return sem


async def reset_shared_http_clients() -> None:
    """Clear per-host semaphores and evict/close every pooled client of the installed transport."""
    _HOST_SEMAPHORES.clear()
    transport = _HTTP_TRANSPORT
    reset = getattr(transport, "reset", None) if transport is not None else None
    if reset is not None:
        try:
            await reset()
        except Exception:
            diagnostics.logger.debug("HTTP transport reset failed", exc_info=True)


async def close_shared_http_clients() -> None:
    """Gracefully close all pooled HTTP clients (alias for ``reset_shared_http_clients``)."""
    await reset_shared_http_clients()


def validate_proxy_url(raw: Any) -> str:
    """Validate and normalize ``proxy_url``.

    Allowed:
    - Empty string ``""`` / ``None`` -> auto-detect system proxy or direct connection
    - ``http://...``, ``https://...``, ``socks5://...``, ``socks5h://...`` with valid host & port

    Raises ``ValueError`` with a clear Chinese error message for malformed inputs.
    """
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("代理地址格式无效：请填写字符串形式的代理地址（例如 http://127.0.0.1:7890），留空则自动检测。")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("代理地址格式无效：不能包含空格、换行或控制字符（例如 http://127.0.0.1:7890）。")
    if "://" not in cleaned:
        raise ValueError(
            "代理地址缺少协议前缀：仅支持 http://、https://、socks5:// 或 socks5h://（例如 http://127.0.0.1:7890）。"
        )
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValueError(
            f"不支持的代理协议「{parsed.scheme}」：仅支持 http://、https://、socks5:// 或 socks5h://。"
        )
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("代理地址缺少主机名：请填写完整地址（例如 http://127.0.0.1:7890）。")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("代理端口格式无效：端口必须为 1~65535 之间的整数。") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("代理端口超出范围：端口必须为 1~65535 之间的整数。")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("代理地址不应包含路径、查询参数或锚点（例如 http://127.0.0.1:7890）。")
    return cleaned.rstrip("/")


def normalize_bypass_domains(raw: Any, *, fallback_default: bool = True) -> list[str]:
    """Normalize ``proxy_bypass_domains`` from list/tuple or comma/newline string."""
    if raw is None:
        return list(DEFAULT_PROXY_BYPASS_DOMAINS) if fallback_default else []
    items: list[str] = []
    if isinstance(raw, str):
        parts = raw.replace("，", ",").replace(";", ",").replace("；", ",").replace("\n", ",").split(",")
        items = [p.strip().lower() for p in parts if p.strip()]
    elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        for entry in raw:
            text = str(entry or "").strip().lower()
            if text:
                items.append(text)
    else:
        return list(DEFAULT_PROXY_BYPASS_DOMAINS) if fallback_default else []

    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if any(ch.isspace() or ord(ch) < 32 for ch in item):
            continue
        if item.startswith("*."):
            item = "." + item[2:]
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _is_non_public_ip(host: str) -> bool:
    raw = host.strip().strip("[]").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_http_url(
    url: str,
    *,
    label: str = "URL",
    allow_private: bool = False,
) -> str:
    """Validate an HTTP(S) URL against SSRF (blocks loopback, private, link-local & metadata IPs)."""
    clean = str(url or "").strip()
    if not clean:
        raise ValueError(f"{label}不能为空")
    if len(clean) > 2048 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in clean):
        raise ValueError(f"{label}格式无效：不能包含空格、换行或控制字符")
    parsed = urlparse(clean)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if scheme not in ("http", "https") or not host:
        raise ValueError(f"{label}仅支持合法的 http:// 或 https:// 地址")
    if allow_private:
        return clean
    if host in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback") or host.endswith(".localhost"):
        raise ValueError(f"安全拦截：{label}不允许指向本机回环地址 ({host})")
    if host == "metadata.google.internal" or host.endswith(".internal"):
        raise ValueError(f"安全拦截：{label}不允许指向内网/云元数据地址 ({host})")
    if _is_non_public_ip(host):
        raise ValueError(f"安全拦截：{label}不允许指向私网或保留 IP 地址 ({host})")
    # Block obfuscated integer/hex/octal IPv4 literals (e.g. 0x7f000001, 2130706433, 0177.0.0.1)
    if host.isdigit() or host.startswith("0x"):
        raise ValueError(f"安全拦截：{label}不允许使用数字或十六进制 IP 字面量 ({host})")
    # Resolve DNS when hostname is not already a literal public IP to prevent DNS-to-private SSRF
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            if not infos:
                raise ValueError(f"{label}域名没有可用地址，请检查网络或域名。")
            for _fam, _type, _proto, _canon, sockaddr in infos:
                resolved_ip = str(sockaddr[0]).split("%", 1)[0]
                if _is_non_public_ip(resolved_ip):
                    raise ValueError(f"安全拦截：{label}域名 {host} 解析到私网/回环地址 ({resolved_ip})")
        except ValueError:
            raise
        except OSError as exc:
            raise ValueError(f"{label}域名解析失败，请检查网络或域名。") from exc
    return clean


def _host_matches_bypass_rule(hostname: str, rule: str) -> bool:
    host = hostname.strip().lower().strip("[]")
    pat = rule.strip().lower().strip("[]")
    if not host or not pat:
        return False
    if pat == "*":
        return True
    if pat.startswith("*."):
        pat = "." + pat[2:]
    if pat.startswith("."):
        base = pat[1:]
        return host == base or host.endswith(pat)
    return host == pat or host.endswith("." + pat)


def should_bypass_proxy(
    target_url: str,
    bypass_domains: Sequence[str] | None = None,
) -> bool:
    """Return True when ``target_url`` should bypass the configured proxy and connect directly."""
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return True
    if host in ("localhost", "127.0.0.1", "::1") or _is_non_public_ip(host):
        return True

    rules = (
        normalize_bypass_domains(bypass_domains, fallback_default=False)
        if bypass_domains is not None
        else list(DEFAULT_PROXY_BYPASS_DOMAINS)
    )
    for rule in rules:
        if _host_matches_bypass_rule(host, rule):
            return True
    return False


def get_configured_proxy(config: Mapping[str, Any] | None) -> str:
    """Read effective configured proxy from ``proxy_url`` (falling back to legacy ``http_proxy``)."""
    if not isinstance(config, Mapping):
        return ""
    primary = str(config.get("proxy_url") or "").strip()
    if primary:
        return primary
    return str(config.get("http_proxy") or "").strip()


def _detect_env_proxy(target_url: str) -> str | None:
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").strip().lower()
    env_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if env_no_proxy and host:
        for rule in normalize_bypass_domains(env_no_proxy, fallback_default=False):
            if _host_matches_bypass_rule(host, rule):
                return None

    scheme = (parsed.scheme or "https").lower()
    candidates = (
        ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")
        if scheme == "https"
        else ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
    )
    for env_key in candidates:
        val = (os.environ.get(env_key) or "").strip()
        if not val:
            continue
        try:
            return validate_proxy_url(val)
        except ValueError:
            continue
    return None


def resolve_effective_proxy(
    target_url: str,
    *,
    proxy_url: str = "",
    legacy_http_proxy: str = "",
    bypass_domains: Sequence[str] | None = None,
) -> tuple[str | None, str]:
    """Resolve ``(effective_proxy_or_none, mode)`` for ``target_url``.

    ``mode`` is one of ``"bypass"``, ``"proxy"``, ``"env"``, ``"direct"``.
    """
    if should_bypass_proxy(target_url, bypass_domains):
        return None, "bypass"

    explicit = (proxy_url or "").strip() or (legacy_http_proxy or "").strip()
    if explicit:
        try:
            validated = validate_proxy_url(explicit)
            if validated:
                return validated, "proxy"
        except ValueError:
            return None, "direct"

    env_proxy = _detect_env_proxy(target_url)
    if env_proxy:
        return env_proxy, "env"
    return None, "direct"


def is_ssrf_safe_proxy_target(
    target_url: str,
    *,
    allowed_hosts: frozenset[str] = ALLOWED_TILE_STYLE_PROXY_HOSTS,
) -> tuple[bool, str]:
    """Validate an upstream tile/style proxy target against SSRF & commercial TOS guards."""
    raw = (target_url or "").strip()
    if not raw or len(raw) > 2048:
        return False, "目标 URL 为空或超出长度限制"
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return False, "目标 URL 包含非法控制字符"

    parsed = urlparse(raw)
    if (parsed.scheme or "").lower() != "https":
        return False, "仅允许代理 HTTPS 开源地图样式与瓦片地址"
    if parsed.username or parsed.password:
        return False, "禁止代理包含认证凭据的地址"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "目标 URL 缺少有效主机名"
    if parsed.port not in (None, 443):
        return False, "仅允许代理标准 443 端口的开源地图服务"

    # Reject literal IP addresses (loopback, private, link-local, metadata 169.254.169.254, etc.)
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False, "SSRF 安全策略禁止代理直接 IP 地址"
    except ValueError:
        pass

    lower_full = raw.lower()
    if host in _WMTS_OPEN_GRID_HOSTS:
        lower_full = lower_full.replace("/googlemapscompatible", "/wmts_epsg3857")
    for forbidden in _FORBIDDEN_PROXY_SUBSTRINGS:
        if forbidden in lower_full:
            return False, "TOS 合规保护：禁止代理或缓存商业 3D 瓦片地址"

    if host not in allowed_hosts:
        return False, f"域名「{host}」不在开源地图瓦片/样式安全白名单内"

    raw_path = parsed.path or ""
    if "\\" in raw_path or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        return False, "SSRF 安全策略禁止代理包含非法路径字符的地址"
    decoded_path = raw_path
    for _ in range(5):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    if "\\" in decoded_path or any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded_path):
        return False, "SSRF 安全策略禁止代理包含非法路径字符的地址"
    raw_segments = raw_path.split("/")
    decoded_segments = decoded_path.split("/")
    if any(seg in (".", "..") for seg in raw_segments) or any(seg in (".", "..") for seg in decoded_segments):
        return False, "SSRF 安全策略禁止代理包含路径遍历的地址"
    norm_path = posixpath.normpath(decoded_path or "/")
    if decoded_path.endswith("/") and not norm_path.endswith("/"):
        norm_path += "/"
    required_prefixes = ALLOWED_PROXY_HOST_PATH_PREFIXES.get(host)
    if required_prefixes:
        low_raw = raw_path.lower()
        low_decoded = decoded_path.lower()
        low_norm = norm_path.lower()
        if not any(
            low_raw.startswith(prefix) and low_decoded.startswith(prefix) and low_norm.startswith(prefix)
            for prefix in required_prefixes
        ):
            return False, f"域名「{host}」仅允许代理公开地图高程/注记路径，已拦截越界请求"
    return True, ""


def validate_photorealistic_3d_config(
    *,
    google_3d_api_key: Any = "",
    cesium_ion_token: Any = "",
) -> dict[str, Any]:
    """Validate optional Google Photorealistic 3D / Cesium Ion credentials without leaking secrets."""
    raw_google = str(google_3d_api_key or "").strip()
    raw_cesium = str(cesium_ion_token or "").strip()

    def _is_clean_secret(val: str, min_len: int) -> bool:
        if not val or len(val) < min_len or len(val) > 2048:
            return False
        return not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in val)

    google_configured = bool(raw_google)
    google_valid = _is_clean_secret(raw_google, 12)
    cesium_configured = bool(raw_cesium)
    cesium_valid = _is_clean_secret(raw_cesium, 16)

    if google_configured and google_valid:
        provider_mode = "google_photorealistic"
    elif cesium_configured and cesium_valid:
        provider_mode = "cesium_ion"
    else:
        provider_mode = "unconfigured"

    warnings: list[str] = []
    if google_configured and not google_valid:
        warnings.append("Google 3D 地图密钥格式无效（不能包含空格或控制字符，长度需不少于 12 位）。")
    if cesium_configured and not cesium_valid:
        warnings.append("Cesium Ion 访问密钥格式无效（不能包含空格或控制字符，长度需不少于 16 位）。")

    return {
        "google_key_configured": google_configured,
        "google_key_valid": google_valid,
        "cesium_ion_configured": cesium_configured,
        "cesium_ion_valid": cesium_valid,
        "provider_mode": provider_mode,
        "tos_cache_disabled": True,
        "warnings": warnings,
    }


def probe_proxy_tcp_sync(proxy_url: str, *, timeout: float = 0.4) -> bool:
    """Fast TCP reachability probe for a configured proxy endpoint."""
    cleaned = (proxy_url or "").strip()
    if not cleaned:
        return False
    try:
        validated = validate_proxy_url(cleaned)
    except ValueError:
        return False
    if not validated:
        return False
    parsed = urlparse(validated)
    host = parsed.hostname or "127.0.0.1"
    scheme = (parsed.scheme or "http").lower()
    default_port = 1080 if scheme.startswith("socks5") else (443 if scheme == "https" else 80)
    port = parsed.port or default_port
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def http_get_bytes(
    url: str,
    *,
    proxy_url: str = "",
    legacy_http_proxy: str = "",
    bypass_domains: Sequence[str] | None = None,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    timeout_seconds: float = 8.0,
    max_bytes: int = 10 * 1024 * 1024,
    allow_allowlisted_redirects: bool = False,
    auto_decompress: bool = True,
) -> tuple[int, bytes, str]:
    """Proxy-aware & bypass-aware async HTTP GET.

    Policy lives here; bytes-on-the-wire go through the injectable transport
    (:func:`set_http_transport`, pooled aiohttp/httpx installed by ``bridges``):

    - Direct connections and ``http://`` / ``https://`` proxies route through pooled
      ``aiohttp.ClientSession``; ``httpx.AsyncClient(http2=False)`` is reserved strictly for
      ``socks5://`` / ``socks5h://`` (see ``bridges/http_transport.py``).
    - Wikimedia/Wikipedia hosts automatically send a Robot-Policy compliant ``WIKIMEDIA_USER_AGENT``
      (preventing HTTP 403 on Wikipedia API and Wikimedia thumbnail fetches).
    - Per-host concurrency semaphores (e.g. ``s3.amazonaws.com <= 6``) protect proxies from TLS resets.
    - Every call is guarded by an outer ``asyncio.wait_for(..., timeout=timeout_seconds + 2.0)``
      hard ceiling; the transport is notified so it can evict degraded pools.
    - Redirects are only followed (<= 3 hops) to SSRF-allowlisted targets.
    """
    from contextlib import AsyncExitStack
    from urllib.parse import urljoin

    req_timeout = max(0.25, float(timeout_seconds))
    outer_timeout = req_timeout + 2.0
    base_headers: dict[str, str] = {"User-Agent": DEFAULT_USER_AGENT}
    caller_explicit_ua = False
    if headers:
        for hk, hv in headers.items():
            if hk.lower() == "user-agent" and str(hv).strip() and str(hv).strip() != DEFAULT_USER_AGENT:
                caller_explicit_ua = True
        base_headers.update(headers)

    transport = get_http_transport()
    last_proxy_ref: list[str | None] = []
    req_scope: dict[str, Any] = {
        "entered_network": False,
        "client": None,
        "pool_kind": "",
        "pool_key": None,
        "host": "",
    }
    scope_token = _HTTP_REQUEST_SCOPE.set(req_scope)

    async def _execute_get() -> tuple[int, bytes, str]:
        current_url = url
        req_params = dict(params) if params else None

        for _hop in range(3 if allow_allowlisted_redirects else 1):
            parsed_hop = urlparse(current_url)
            hop_host = (parsed_hop.hostname or "").lower()
            hop_headers = dict(base_headers)
            if is_wikimedia_host(hop_host) and not caller_explicit_ua:
                hop_headers["User-Agent"] = WIKIMEDIA_USER_AGENT
            if not auto_decompress and not any(k.lower() == "accept-encoding" for k in hop_headers):
                hop_headers["Accept-Encoding"] = "gzip"

            effective_proxy, _mode = resolve_effective_proxy(
                current_url,
                proxy_url=proxy_url,
                legacy_http_proxy=legacy_http_proxy,
                bypass_domains=bypass_domains,
            )
            host_sem = _get_host_semaphore(hop_host)

            async with AsyncExitStack() as stack:
                if host_sem is not None:
                    await stack.enter_async_context(host_sem)
                last_proxy_ref[:] = [effective_proxy]
                resp = await transport.fetch(
                    current_url,
                    params=req_params,
                    headers=hop_headers,
                    proxy=effective_proxy,
                    timeout_seconds=req_timeout,
                    max_bytes=max_bytes,
                    auto_decompress=auto_decompress,
                )

            status_code = int(resp.status)
            if allow_allowlisted_redirects and status_code in (301, 302, 303, 307, 308):
                loc = str(resp.location or "").strip()
                if loc:
                    next_url = urljoin(current_url, loc)
                    ok, _reason = is_ssrf_safe_proxy_target(next_url)
                    if ok:
                        current_url = next_url
                        req_params = None
                        continue
            return status_code, bytes(resp.body), str(resp.content_type or "application/octet-stream")

        raise RuntimeError("重定向次数超过安全上限")

    try:
        return await asyncio.wait_for(_execute_get(), timeout=outer_timeout)
    except asyncio.TimeoutError:
        note = getattr(transport, "note_timeout", None)
        if last_proxy_ref and note is not None:
            try:
                await note(last_proxy_ref[0])
            except Exception:
                diagnostics.logger.debug("HTTP transport note_timeout failed", exc_info=True)
        raise
    finally:
        _HTTP_REQUEST_SCOPE.reset(scope_token)


async def test_proxy_connectivity(
    proxy_url: str = "",
    *,
    bypass_domains: Sequence[str] | None = None,
    timeout_seconds: float = 4.5,
) -> dict[str, Any]:
    """Validate and probe proxy connectivity with a lightweight overseas endpoint."""
    try:
        validated = validate_proxy_url(proxy_url)
    except ValueError:
        return {
            "ok": False,
            "reachable": False,
            "proxy_url": "",
            "proxy_configured": False,
            "mode": "invalid",
            "latency_ms": 0,
            "message": "代理地址格式无效，请检查协议、主机名和端口。",
        }

    probe_url = (
        "https://api.open-meteo.com/v1/forecast"
        "?latitude=47.3769&longitude=8.5417&current=temperature_2m"
    )
    effective_proxy, mode = resolve_effective_proxy(
        probe_url,
        proxy_url=validated,
        bypass_domains=bypass_domains,
    )

    started = time.monotonic()
    if effective_proxy:
        tcp_ok = await asyncio.to_thread(probe_proxy_tcp_sync, effective_proxy, timeout=min(1.5, timeout_seconds))
        if not tcp_ok:
            elapsed = int(round((time.monotonic() - started) * 1000))
            return {
                "ok": False,
                "reachable": False,
                "proxy_url": "",
                "proxy_configured": True,
                "mode": mode,
                "latency_ms": elapsed,
                "message": "无法连接到代理端口，请确认本地代理客户端已启动且端口一致。",
            }

    try:
        status, _, _ = await http_get_bytes(
            probe_url,
            proxy_url=validated,
            bypass_domains=bypass_domains,
            timeout_seconds=timeout_seconds,
            max_bytes=256 * 1024,
        )
        elapsed = int(round((time.monotonic() - started) * 1000))
        if 200 <= status < 400:
            via = {"proxy": "指定代理", "env": "系统环境代理"}.get(mode, "直连网络")
            return {
                "ok": True,
                "reachable": True,
                "proxy_url": "", "proxy_configured": bool(effective_proxy),
                "mode": mode,
                "latency_ms": elapsed,
                "message": f"连通正常（经由{via}，耗时 {elapsed} ms，国内白名单域名自动直连）。",
            }
        return {
            "ok": False,
            "reachable": False,
            "proxy_url": "", "proxy_configured": bool(effective_proxy),
            "mode": mode,
            "latency_ms": elapsed,
            "message": f"连通测试返回异常状态码 HTTP {status}，请检查代理节点状态。",
        }
    except Exception:
        elapsed = int(round((time.monotonic() - started) * 1000))
        return {
            "ok": False,
            "reachable": False,
            "proxy_url": "", "proxy_configured": bool(effective_proxy),
            "mode": mode,
            "latency_ms": elapsed,
            "message": f"代理连通测试失败（{elapsed} ms），请检查网络后重试。",
        }
