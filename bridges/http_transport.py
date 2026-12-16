"""Pooled aiohttp / httpx HTTP transport for ``astrbot_plugin_map_companion``.

``core/proxy_config.py`` is pure stdlib: it owns the *policy* (proxy resolution,
domestic bypass, SSRF allowlists, User-Agent headers, per-host semaphores,
redirect hops and the outer ``asyncio.wait_for`` wall) and delegates the actual
bytes-on-the-wire to an injectable async transport. This bridge module owns the
third-party *mechanism*:

- Direct connections and ``http://`` / ``https://`` proxies ALWAYS route through a
  pooled ``aiohttp.ClientSession`` (eliminating ``httpcore`` tunnel zombie leaks).
- ``httpx.AsyncClient(http2=False)`` is reserved strictly for ``socks5://`` /
  ``socks5h://`` proxies.
- Automatic pool eviction on ``httpx.PoolTimeout`` or ``>= 5`` consecutive errors.

Importing ``bridges`` installs :class:`AiohttpHttpTransport` via
:func:`install_default_http_transport`, so runtime behaviour is unchanged.
"""

from __future__ import annotations

import asyncio
import time
import weakref
from typing import Any
from urllib.parse import urlparse

from . import diagnostics

import aiohttp

try:
    import httpx
except Exception:  # pragma: no cover - optional fallback when httpx absent
    httpx = None  # type: ignore[assignment]

try:
    from ..core import proxy_config
    from ..core.proxy_config import DEFAULT_USER_AGENT, HttpTransportResponse
except ImportError:  # pragma: no cover - flat test/standalone import layout
    from core import proxy_config  # type: ignore[no-redef]
    from core.proxy_config import DEFAULT_USER_AGENT, HttpTransportResponse  # type: ignore[no-redef]

# Shared persistent aiohttp.ClientSession pool (direct + http/https proxies) and
# httpx.AsyncClient pool (strictly SOCKS5/SOCKS5h only, http2=False to eliminate
# httpcore AsyncTunnelHTTPConnection zombie leaks and h2 lock deadlocks).
_HTTPX_POOL: dict[tuple[int, str], Any] = {}
_AIOHTTP_POOL: dict[tuple[int, str], aiohttp.ClientSession] = {}
_CLIENT_ERROR_STREAKS: dict[tuple[str, tuple[int, str]], int] = {}
_LAST_EVICT_AT: dict[tuple[str, tuple[int, str]], float] = {}
_EVICT_LOCKS: dict[tuple[str, tuple[int, str]], asyncio.Lock] = {}
_INFLIGHT_COUNTS: dict[int, int] = {}
_PENDING_GRACE_TASKS: set[asyncio.Task[Any]] = set()
_POOL_GENERATION = 0
_POOL_GENERATIONS: dict[int, int] = {}
_LOOP_REFS: dict[int, weakref.ref[asyncio.AbstractEventLoop]] = {}
_MAX_CONSECUTIVE_POOL_ERRORS = 5
_EVICTION_COOLDOWN_SECONDS = 5.0
_GRACE_CLOSE_TIMEOUT_SECONDS = 2.0
_GRACE_CLOSE_POLL_SECONDS = 0.05
_PROXY_CONCURRENCY_LIMIT = 16
_PROXY_PER_HOST_CONCURRENCY_LIMIT = 8
_PROXY_CIRCUIT_FAILURE_THRESHOLD = 5
_PROXY_CIRCUIT_COOLDOWN_SECONDS = 10.0
_PROXY_SEMAPHORES: dict[tuple[int, str], asyncio.Semaphore] = {}
_PROXY_HOST_SEMAPHORES: dict[tuple[int, str, str], asyncio.Semaphore] = {}
_PROXY_CONN_FAIL_STREAKS: dict[tuple[int, str], int] = {}
_PROXY_CIRCUIT_OPEN_UNTIL: dict[tuple[int, str], float] = {}
_PROXY_CIRCUIT_HALF_OPEN_PROBE: set[tuple[int, str]] = set()


def _register_current_loop() -> int:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0
    lid = id(loop)
    _LOOP_REFS[lid] = weakref.ref(loop)
    return lid


def _loop_generation(loop_id: int) -> int:
    return _POOL_GENERATIONS.get(loop_id, 0)


def _get_proxy_semaphores(loop_id: int, proxy: str, host: str) -> tuple[asyncio.Semaphore, asyncio.Semaphore]:
    _register_current_loop()
    pkey = (loop_id, proxy)
    psem = _PROXY_SEMAPHORES.get(pkey)
    if psem is None:
        psem = asyncio.Semaphore(_PROXY_CONCURRENCY_LIMIT)
        _PROXY_SEMAPHORES[pkey] = psem
    hkey = (loop_id, proxy, host or "")
    hsem = _PROXY_HOST_SEMAPHORES.get(hkey)
    if hsem is None:
        hsem = asyncio.Semaphore(_PROXY_PER_HOST_CONCURRENCY_LIMIT)
        _PROXY_HOST_SEMAPHORES[hkey] = hsem
    return psem, hsem


def _is_proxy_connect_failure(exc: BaseException) -> bool:
    if isinstance(exc, (aiohttp.ClientProxyConnectionError, aiohttp.ClientConnectorError, ConnectionRefusedError)):
        return True
    if httpx is not None and isinstance(exc, getattr(httpx, "ProxyError", ())):
        return True
    return False


def _check_proxy_circuit(pool_key: tuple[int, str]) -> bool:
    """Return True if this call is a half-open probe; raise fast when circuit is open."""
    open_until = _PROXY_CIRCUIT_OPEN_UNTIL.get(pool_key, 0.0)
    if open_until <= 0.0:
        return False
    now = time.monotonic()
    if now < open_until:
        raise RuntimeError("Proxy circuit open during cooldown")
    # Cooldown elapsed: allow a single half-open probe
    if pool_key in _PROXY_CIRCUIT_HALF_OPEN_PROBE:
        raise RuntimeError("Proxy circuit half-open probe in progress")
    _PROXY_CIRCUIT_HALF_OPEN_PROBE.add(pool_key)
    return True


def _record_proxy_circuit_success(pool_key: tuple[int, str]) -> None:
    _PROXY_CONN_FAIL_STREAKS.pop(pool_key, None)
    _PROXY_CIRCUIT_OPEN_UNTIL.pop(pool_key, None)
    _PROXY_CIRCUIT_HALF_OPEN_PROBE.discard(pool_key)


def _record_proxy_circuit_failure(pool_key: tuple[int, str], exc: BaseException) -> None:
    _PROXY_CIRCUIT_HALF_OPEN_PROBE.discard(pool_key)
    if not _is_proxy_connect_failure(exc):
        return
    streak = _PROXY_CONN_FAIL_STREAKS.get(pool_key, 0) + 1
    _PROXY_CONN_FAIL_STREAKS[pool_key] = streak
    if streak >= _PROXY_CIRCUIT_FAILURE_THRESHOLD:
        _PROXY_CIRCUIT_OPEN_UNTIL[pool_key] = time.monotonic() + _PROXY_CIRCUIT_COOLDOWN_SECONDS


def _get_evict_lock(pool_kind: str, key: tuple[int, str]) -> asyncio.Lock:
    _register_current_loop()
    lock_key = (pool_kind, key)
    lock = _EVICT_LOCKS.get(lock_key)
    if lock is None:
        lock = asyncio.Lock()
        _EVICT_LOCKS[lock_key] = lock
    return lock


def _extract_host(url: str) -> str:
    try:
        return (urlparse(str(url or "")).hostname or "").strip()[:120]
    except Exception:
        return ""


def _inc_inflight(client_obj: Any) -> int:
    cid = id(client_obj)
    val = _INFLIGHT_COUNTS.get(cid, 0) + 1
    _INFLIGHT_COUNTS[cid] = val
    return cid


def _dec_inflight(cid: int) -> None:
    rem = _INFLIGHT_COUNTS.get(cid, 0) - 1
    if rem <= 0:
        _INFLIGHT_COUNTS.pop(cid, None)
    else:
        _INFLIGHT_COUNTS[cid] = rem


async def _close_client_safely(pool_kind: str, client_obj: Any) -> None:
    if client_obj is None:
        return
    try:
        if pool_kind == "httpx":
            if not getattr(client_obj, "is_closed", False):
                await asyncio.wait_for(client_obj.aclose(), _GRACE_CLOSE_TIMEOUT_SECONDS)
        elif not getattr(client_obj, "closed", False):
            await asyncio.wait_for(client_obj.close(), _GRACE_CLOSE_TIMEOUT_SECONDS)
    except Exception as exc:
        diagnostics.logger.warning("Failed to close %s client (%s)", pool_kind, type(exc).__name__)


async def _grace_close_client(pool_kind: str, client_obj: Any) -> None:
    """Wait briefly for sibling in-flight requests to drain before closing an evicted client."""
    cid = id(client_obj)
    deadline = time.monotonic() + _GRACE_CLOSE_TIMEOUT_SECONDS
    try:
        while _INFLIGHT_COUNTS.get(cid, 0) > 0 and time.monotonic() < deadline:
            await asyncio.sleep(_GRACE_CLOSE_POLL_SECONDS)
    finally:
        await _close_client_safely(pool_kind, client_obj)


def _retire_client(pool_kind: str, client_obj: Any) -> asyncio.Task[None]:
    """Transfer ownership before yielding, including when the caller is cancelled."""
    task = asyncio.create_task(_grace_close_client(pool_kind, client_obj))
    _PENDING_GRACE_TASKS.add(task)
    task.add_done_callback(_PENDING_GRACE_TASKS.discard)
    return task


def _is_socks(proxy: str | None) -> bool:
    return bool(proxy and proxy.lower().startswith(("socks5://", "socks5h://")))


def _loop_id() -> int:
    return _register_current_loop()


def _get_shared_httpx_client(effective_proxy: str | None) -> Any | None:
    """Return a pooled ``httpx.AsyncClient(http2=False)`` reserved for SOCKS5 proxies."""
    if httpx is None:
        return None
    loop_id = _register_current_loop()
    if not loop_id:
        return None
    key = (loop_id, str(effective_proxy or ""))
    client = _HTTPX_POOL.get(key)
    if client is not None and not getattr(client, "is_closed", False):
        return client

    # A different event loop can still have active requests.
    if len(_HTTPX_POOL) >= 16:
        for stale_key in list(_HTTPX_POOL.keys()):
            stale = _HTTPX_POOL.get(stale_key)
            if stale is None or getattr(stale, "is_closed", False):
                _HTTPX_POOL.pop(stale_key, None)
                _CLIENT_ERROR_STREAKS.pop(("httpx", stale_key), None)

    kwargs: dict[str, Any] = {
        "headers": {"User-Agent": DEFAULT_USER_AGENT},
        "limits": httpx.Limits(
            max_connections=64,
            max_keepalive_connections=32,
            keepalive_expiry=60.0,
        ),
        "follow_redirects": False,
        "trust_env": False,
        "http2": False,
    }
    if effective_proxy:
        kwargs["proxy"] = effective_proxy
    client = httpx.AsyncClient(**kwargs)
    _HTTPX_POOL[key] = client
    return client


def _get_shared_aiohttp_session(effective_proxy: str | None = None) -> aiohttp.ClientSession | None:
    """Return a persistent pooled ``aiohttp.ClientSession`` for direct & HTTP/HTTPS proxy traffic."""
    loop_id = _register_current_loop()
    if not loop_id:
        return None
    key = (loop_id, str(effective_proxy or ""))
    session = _AIOHTTP_POOL.get(key)
    if session is not None and not session.closed:
        return session
    if len(_AIOHTTP_POOL) >= 16:
        for stale_key in list(_AIOHTTP_POOL.keys()):
            stale = _AIOHTTP_POOL.get(stale_key)
            if stale is None or stale.closed:
                _AIOHTTP_POOL.pop(stale_key, None)
                _CLIENT_ERROR_STREAKS.pop(("aiohttp", stale_key), None)
    is_proxied = bool(effective_proxy)
    connector = aiohttp.TCPConnector(
        limit=24 if is_proxied else 96,
        limit_per_host=8 if is_proxied else 16,
        ttl_dns_cache=300,
        keepalive_timeout=60,
        enable_cleanup_closed=True,
    )
    session = aiohttp.ClientSession(
        connector=connector,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        trust_env=False,
    )
    _AIOHTTP_POOL[key] = session
    return session


async def _evict_pooled_client(
    pool_kind: str,
    key: tuple[int, str],
    *,
    expected_client: Any = None,
) -> bool:
    """Evict and grace-close a degraded pooled client/session atomically per identity."""
    pool: dict[tuple[int, str], Any] = _HTTPX_POOL if pool_kind == "httpx" else _AIOHTTP_POOL
    current = pool.get(key)
    if current is None:
        _CLIENT_ERROR_STREAKS.pop((pool_kind, key), None)
        return False
    if expected_client is not None and current is not expected_client:
        return False
    evicted = pool.pop(key, None)
    _CLIENT_ERROR_STREAKS.pop((pool_kind, key), None)
    _LAST_EVICT_AT[(pool_kind, key)] = time.monotonic()
    if evicted is None:
        return False
    closing = _retire_client(pool_kind, evicted)
    if _INFLIGHT_COUNTS.get(id(evicted), 0) <= 0:
        await asyncio.shield(closing)
    return True


async def _record_pool_error(
    pool_kind: str,
    key: tuple[int, str],
    *,
    force_evict: bool = False,
    client_obj: Any = None,
    host: str = "",
    exc: BaseException | None = None,
) -> None:
    streak_key = (pool_kind, key)
    pool: dict[tuple[int, str], Any] = _HTTPX_POOL if pool_kind == "httpx" else _AIOHTTP_POOL
    exc_name = type(exc).__name__ if exc is not None else "unknown"
    host_label = str(host or "").strip() or "<unknown>"
    async with _get_evict_lock(pool_kind, key):
        current = pool.get(key)
        if client_obj is not None and current is not client_obj:
            # Sibling request already evicted & replaced this degraded client; skip cascade.
            return
        count = _CLIENT_ERROR_STREAKS.get(streak_key, 0) + 1
        _CLIENT_ERROR_STREAKS[streak_key] = count
        if not (force_evict or count >= _MAX_CONSECUTIVE_POOL_ERRORS):
            return
        now_m = time.monotonic()
        last_evict = _LAST_EVICT_AT.get(streak_key)
        if (
            not force_evict
            and last_evict is not None
            and (now_m - last_evict) < _EVICTION_COOLDOWN_SECONDS
        ):
            diagnostics.logger.debug(
                "Skipping pooled %s eviction during %.1fs cooldown for proxied=%s host=%r exc=%s (errors=%d)",
                pool_kind,
                _EVICTION_COOLDOWN_SECONDS,
                bool(key[1]),
                host_label,
                exc_name,
                count,
            )
            return
        diagnostics.logger.warning(
            "Evicting pooled %s client for proxied=%s host=%r exc=%s after %d consecutive error(s) (force=%s, inflight=%d)",
            pool_kind,
            bool(key[1]),
            host_label,
            exc_name,
            count,
            force_evict,
            _INFLIGHT_COUNTS.get(id(current), 0) if current is not None else 0,
        )
        await _evict_pooled_client(pool_kind, key, expected_client=current)


def _record_pool_success(pool_kind: str, key: tuple[int, str]) -> None:
    _CLIENT_ERROR_STREAKS.pop((pool_kind, key), None)


async def reset_pools() -> None:
    """Evict and gracefully close current-loop pools and purge dead-loop entries without touching other live loops."""
    global _POOL_GENERATION
    loop = asyncio.get_running_loop()
    cur_id = id(loop)
    _LOOP_REFS[cur_id] = weakref.ref(loop)
    _POOL_GENERATION += 1
    _POOL_GENERATIONS[cur_id] = _POOL_GENERATIONS.get(cur_id, 0) + 1

    dead_ids = {
        lid
        for lid, ref in list(_LOOP_REFS.items())
        if lid != cur_id and (ref() is None or ref().is_closed())
    }
    target_ids = dead_ids | {cur_id}

    for kind, pool in (("httpx", _HTTPX_POOL), ("aiohttp", _AIOHTTP_POOL)):
        for key, client in list(pool.items()):
            lid = key[0]
            if lid not in target_ids:
                continue
            if pool.get(key) is client:
                del pool[key]
                if lid == cur_id:
                    _retire_client(kind, client)

    for mapping in (_CLIENT_ERROR_STREAKS, _LAST_EVICT_AT, _EVICT_LOCKS):
        for mkey in list(mapping.keys()):
            if mkey[1][0] in target_ids:
                mapping.pop(mkey, None)

    for mapping in (
        _PROXY_SEMAPHORES,
        _PROXY_HOST_SEMAPHORES,
        _PROXY_CONN_FAIL_STREAKS,
        _PROXY_CIRCUIT_OPEN_UNTIL,
    ):
        for mkey in list(mapping.keys()):
            if mkey[0] in target_ids:
                mapping.pop(mkey, None)

    for mkey in list(_PROXY_CIRCUIT_HALF_OPEN_PROBE):
        if mkey[0] in target_ids:
            _PROXY_CIRCUIT_HALF_OPEN_PROBE.discard(mkey)

    for lid in dead_ids:
        _LOOP_REFS.pop(lid, None)
        _POOL_GENERATIONS.pop(lid, None)

    for task in list(_PENDING_GRACE_TASKS):
        if task.done() or task.get_loop().is_closed():
            _PENDING_GRACE_TASKS.discard(task)

    # A previous eviction may have detached a client that still has requests.
    # Snapshot before yielding so later generations never join this reset.
    pending = [task for task in _PENDING_GRACE_TASKS.copy() if task.get_loop() is loop]
    if pending:
        await asyncio.shield(asyncio.gather(*pending, return_exceptions=True))


async def _read_aiohttp(resp: Any, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in resp.content.iter_chunked(65536):
        total += len(chunk)
        if total > max_bytes:
            raise RuntimeError("响应体积超出安全上限")
        chunks.append(chunk)
    return b"".join(chunks)


class AiohttpHttpTransport:
    """Pooled aiohttp (direct/HTTP proxies) + httpx (SOCKS5-only) transport for ``proxy_config``."""

    name = "aiohttp"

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
        req_timeout = max(0.25, float(timeout_seconds))
        cur_loop_id = _loop_id()
        pool_key = (cur_loop_id, str(proxy or ""))
        host = _extract_host(url)
        generation = _loop_generation(cur_loop_id)
        req_scope = proxy_config.get_active_http_request_scope()

        if _is_socks(proxy):
            try:
                client = _get_shared_httpx_client(proxy)
            except Exception as exc:
                raise RuntimeError(f"SOCKS5 代理连接不可用 ({type(exc).__name__})") from None
            if client is None:
                raise RuntimeError("当前运行环境缺少 httpx/socksio，无法使用 SOCKS5 代理，请改用 HTTP 代理。")
            client_timeout = httpx.Timeout(req_timeout, connect=min(req_timeout, 5.0))
            cid = _inc_inflight(client)
            if req_scope is not None:
                req_scope.update(
                    entered_network=True,
                    client=client,
                    pool_kind="httpx",
                    pool_key=pool_key,
                    host=host,
                )
            try:
                async with client.stream(
                    "GET",
                    url,
                    params=params,
                    headers=headers,
                    timeout=client_timeout,
                ) as resp:
                    status_code = int(resp.status_code)
                    location = str(resp.headers.get("location") or "").strip()
                    chunks: list[bytes] = []
                    total = 0
                    stream_iter = resp.aiter_raw(65536) if not auto_decompress else resp.aiter_bytes(65536)
                    async for chunk in stream_iter:
                        total += len(chunk)
                        if total > max_bytes:
                            raise RuntimeError("响应体积超出安全上限")
                        chunks.append(chunk)
                    ctype = resp.headers.get("content-type") or "application/octet-stream"
                    if _HTTPX_POOL.get(pool_key) is client:
                        _record_pool_success("httpx", pool_key)
                    return HttpTransportResponse(status_code, b"".join(chunks), ctype, location)
            except BaseException as exc:
                _dec_inflight(cid)
                cid = 0
                if httpx is not None and isinstance(exc, httpx.PoolTimeout):
                    await _record_pool_error(
                        "httpx", pool_key, force_evict=True, client_obj=client, host=host, exc=exc
                    )
                elif isinstance(exc, (asyncio.TimeoutError, OSError)) or (
                    httpx is not None and isinstance(exc, httpx.HTTPError)
                ):
                    await _record_pool_error(
                        "httpx", pool_key, client_obj=client, host=host, exc=exc
                    )
                raise
            finally:
                if cid:
                    _dec_inflight(cid)

        aio_timeout = aiohttp.ClientTimeout(
            total=req_timeout,
            sock_connect=min(5.0, req_timeout),
            sock_read=req_timeout,
        )
        is_proxied = bool(proxy)
        expected_before_wait = _AIOHTTP_POOL.get(pool_key)

        def _acquire_aio_session() -> aiohttp.ClientSession:
            try:
                sess = _get_shared_aiohttp_session(proxy)
            except Exception as exc:
                raise RuntimeError(f"HTTP 连接不可用 ({type(exc).__name__})") from None
            if sess is None:
                raise RuntimeError("HTTP 连接不可用")
            return sess

        async def _do_aio_fetch(shared_aio: aiohttp.ClientSession) -> HttpTransportResponse:
            cid = _inc_inflight(shared_aio)
            if req_scope is not None:
                req_scope.update(
                    entered_network=True,
                    client=shared_aio,
                    pool_kind="aiohttp",
                    pool_key=pool_key,
                    host=host,
                )
            try:
                async with shared_aio.get(
                    url,
                    params=params,
                    headers=headers,
                    proxy=proxy,
                    allow_redirects=False,
                    auto_decompress=auto_decompress,
                    timeout=aio_timeout,
                ) as resp:
                    status_code = int(resp.status)
                    location = str(resp.headers.get("Location") or "").strip()
                    body = await _read_aiohttp(resp, max_bytes)
                    ctype = resp.headers.get("Content-Type") or "application/octet-stream"
                    if _AIOHTTP_POOL.get(pool_key) is shared_aio:
                        _record_pool_success("aiohttp", pool_key)
                        if is_proxied:
                            _record_proxy_circuit_success(pool_key)
                    return HttpTransportResponse(status_code, body, ctype, location)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                _dec_inflight(cid)
                cid = 0
                if is_proxied and _AIOHTTP_POOL.get(pool_key) is shared_aio:
                    _record_proxy_circuit_failure(pool_key, exc)
                await _record_pool_error(
                    "aiohttp", pool_key, client_obj=shared_aio, host=host, exc=exc
                )
                raise
            finally:
                if cid:
                    _dec_inflight(cid)

        if is_proxied:
            psem, hsem = _get_proxy_semaphores(cur_loop_id, str(proxy or ""), host)
            async with psem, hsem:
                if generation != _loop_generation(cur_loop_id) or (
                    expected_before_wait is not None and _AIOHTTP_POOL.get(pool_key) is not expected_before_wait
                ):
                    raise RuntimeError("HTTP pool reset while waiting for a connection")
                probe = _check_proxy_circuit(pool_key)
                try:
                    shared_aio = _acquire_aio_session()
                    return await _do_aio_fetch(shared_aio)
                finally:
                    if probe and generation == _loop_generation(cur_loop_id):
                        _PROXY_CIRCUIT_HALF_OPEN_PROBE.discard(pool_key)
        return await _do_aio_fetch(_acquire_aio_session())

    async def note_timeout(self, proxy: str | None) -> None:
        """Record an outer ``wait_for`` timeout strictly against the client that actually entered network I/O."""
        req_scope = proxy_config.get_active_http_request_scope()
        if req_scope is not None:
            if not req_scope.get("entered_network"):
                return
            client_obj = req_scope.get("client")
            pool_kind = str(req_scope.get("pool_kind") or "")
            key = req_scope.get("pool_key")
            host = str(req_scope.get("host") or "") or "outer_wait_for"
            if client_obj is not None and pool_kind and isinstance(key, tuple):
                await _record_pool_error(
                    pool_kind, key, client_obj=client_obj, host=host, exc=asyncio.TimeoutError()
                )
            return
        pool_kind = "httpx" if _is_socks(proxy) else "aiohttp"
        key = (_loop_id(), str(proxy or ""))
        pool = _HTTPX_POOL if pool_kind == "httpx" else _AIOHTTP_POOL
        current = pool.get(key)
        if current is not None:
            await _record_pool_error(
                pool_kind, key, client_obj=current, host="outer_wait_for", exc=asyncio.TimeoutError()
            )

    async def reset(self) -> None:
        await reset_pools()


_DEFAULT_TRANSPORT = AiohttpHttpTransport()


def install_default_http_transport() -> AiohttpHttpTransport:
    """Install the pooled aiohttp/httpx transport into ``core.proxy_config`` (idempotent)."""
    current = proxy_config.get_installed_http_transport()
    if not isinstance(current, AiohttpHttpTransport):
        proxy_config.set_http_transport(_DEFAULT_TRANSPORT)
        return _DEFAULT_TRANSPORT
    return current


install_default_http_transport()

__all__ = [
    "AiohttpHttpTransport",
    "install_default_http_transport",
    "reset_pools",
]
