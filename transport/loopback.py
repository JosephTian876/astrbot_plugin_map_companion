"""Loopback-only safety helpers shared by both transports (moved verbatim from ``bridges/web_server.py``).

``bridges.web_server`` re-exports :func:`is_strict_loopback_request` and
:func:`open_local_url_safely` for backward compatibility.
"""

from __future__ import annotations

import os
import sys
import threading
import webbrowser
from collections.abc import Callable, Mapping
from typing import Any

_LOOPBACK_REMOTES: frozenset[str] = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def _extract_host_without_port(host_header: str | None) -> str:
    """Safely parse hostname from HTTP Host header (supporting IPv6 ``[::1]:port``)."""
    raw = str(host_header or "").strip()
    if not raw or any(ch in raw for ch in (" ", "\t", "\r", "\n", "/", "\\", "@", ",")):
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        if end < 0:
            return ""
        inner = raw[1:end].strip().lower()
        rest = raw[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return ""
        return inner
    if raw.count(":") == 1:
        h, p = raw.split(":", 1)
        if not p.isdigit():
            return ""
        return h.strip().lower()
    if ":" in raw:
        return ""
    return raw.lower()


def is_strict_loopback_request(
    remote: str | None,
    host_header: str | None,
    headers: Mapping[str, str] | None = None,
) -> bool:
    """Return True ONLY when client remote, Host header, and proxy headers are strictly loopback."""
    rem = str(remote or "").strip().lower()
    if "%" in rem:
        rem = rem.split("%", 1)[0]
    if rem not in _LOOPBACK_REMOTES:
        return False

    hdrs = headers or {}
    # Reject ANY remote reverse-proxy forwarding header (Tailscale, Nginx, Caddy, Cloudflare, LAN proxy)
    for proxy_hdr in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "CF-Connecting-IP", "True-Client-IP"):
        val = hdrs.get(proxy_hdr) or hdrs.get(proxy_hdr.lower())
        if val is not None and str(val).strip():
            return False

    hostname = _extract_host_without_port(host_header)
    return hostname in _LOOPBACK_HOSTS


def open_local_url_safely(
    target_url: str,
    *,
    opener: Callable[[str], bool] | None = None,
    wait_seconds: float = 0.25,
) -> dict[str, Any]:
    """Open ONLY the server's own local loopback URL in a daemon thread (headless-safe)."""
    if opener is None and sys.platform.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return {"ok": False, "opened": False, "reason": "headless"}

    result_box: dict[str, Any] = {"done": False, "opened": True, "error": None}
    open_fn = opener or webbrowser.open_new_tab

    def _worker() -> None:
        try:
            res = open_fn(target_url)
            result_box["opened"] = bool(res) if res is not None else True
        except Exception as exc:
            result_box["opened"] = False
            result_box["error"] = str(exc)
        finally:
            result_box["done"] = True

    t = threading.Thread(target=_worker, name="map_open_local_browser", daemon=True)
    t.start()
    t.join(timeout=max(0.05, float(wait_seconds)))

    if result_box["done"] and (result_box["error"] is not None or not result_box["opened"]):
        return {"ok": False, "opened": False, "reason": "headless"}
    return {"ok": True, "opened": True, "reason": "opened", "url": target_url}
