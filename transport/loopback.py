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
_OPEN_LOCK = threading.Lock()
_OPENING: dict[str, tuple[threading.Event, dict[str, Any]]] = {}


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

    open_fn = opener or webbrowser.open_new_tab

    def _worker() -> None:
        try:
            result_box["opened"] = open_fn(target_url)
        except Exception:
            result_box["opened"] = False
        finally:
            with _OPEN_LOCK:
                _OPENING.pop(target_url, None)
                done.set()

    with _OPEN_LOCK:
        pending = _OPENING.get(target_url)
        if pending is None:
            done, result_box = threading.Event(), {}
            _OPENING[target_url] = done, result_box
            try:
                threading.Thread(target=_worker, name="map_open_local_browser", daemon=True).start()
            except RuntimeError:
                _OPENING.pop(target_url, None)
                return {"ok": False, "opened": False, "reason": "headless"}
        else:
            done, result_box = pending
    if not done.wait(max(0.05, float(wait_seconds))) or result_box.get("opened") is None:
        return {"ok": False, "opened": False, "reason": "unconfirmed", "url": target_url}
    if not result_box["opened"]:
        return {"ok": False, "opened": False, "reason": "headless"}
    return {"ok": True, "opened": True, "reason": "opened", "url": target_url}
