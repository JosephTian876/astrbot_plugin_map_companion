"""Typed configuration defaults and normalizers for photo autonomy & arrival photography.

Pure ``core/`` module (ZERO AstrBot hard imports, ZERO keyword word-lists).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

VALID_AUTONOMOUS_PHOTO_SHARE_MODES: frozenset[str] = frozenset({
    "off",
    "pin_only",
    "proactive_budget",
})

DEFAULT_AUTO_PHOTO_ON_ARRIVAL: bool = False
DEFAULT_AUTONOMOUS_PHOTO_SHARE_MODE: str = "proactive_budget"
DEFAULT_AUTONOMOUS_PHOTO_DAILY_LIMIT: int = 2
DEFAULT_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES: int = 120

MIN_AUTONOMOUS_PHOTO_DAILY_LIMIT: int = 1
MAX_AUTONOMOUS_PHOTO_DAILY_LIMIT: int = 20
MIN_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES: int = 10
MAX_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES: int = 1440

AUTONOMOUS_PHOTO_SHARE_MODE_LABELS: dict[str, str] = {
    "off": "关闭自主留影",
    "pin_only": "仅静默留影并钉入地图",
    "proactive_budget": "自主留影并择机发给用户",
}

PHOTO_AUTONOMY_CONFIG_DEFAULTS: dict[str, Any] = {
    "auto_photo_on_arrival": DEFAULT_AUTO_PHOTO_ON_ARRIVAL,
    "autonomous_photo_share_mode": DEFAULT_AUTONOMOUS_PHOTO_SHARE_MODE,
    "autonomous_photo_daily_limit": DEFAULT_AUTONOMOUS_PHOTO_DAILY_LIMIT,
    "autonomous_photo_cooldown_minutes": DEFAULT_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES,
}


def standalone_data_dir(plugin_root: Path, override: str | Path | None = None) -> Path:
    """Resolve the writable preview directory without silently moving older worlds."""
    configured = override or os.getenv("MAP_COMPANION_DATA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    old = plugin_root / "data"
    if any((old / name).is_file() for name in ("world.sqlite3", "map_companion.sqlite3")):
        raise RuntimeError("发现旧版地图数据。请先备份 data 目录，再通过 --data-dir 指定独立数据目录。")
    return Path.home() / ".map-companion"


# --------------------------------------------------------------------------- Standalone port
# ``18765`` is owned by ``astrbot_plugin_memory_companion``; the map companion moved to
# ``18768`` so both standalone servers (and their loopback fast-path probes) never collide.
DEFAULT_STANDALONE_PORT: int = 18768
LEGACY_STANDALONE_PORT: int = 18765
STANDALONE_PORT_CONFIG_KEYS: tuple[str, ...] = ("standalone_port", "web_port")

# Single-source-of-truth defaults shared across schema, runtime_config, storage and geo_gateway.
DEFAULT_TILE_CACHE_MAX_MB: int = 512
DEFAULT_UI_THEME: str = "auto_follow_cottage"
DEFAULT_USER_HOME_LAT: float = 0.0
DEFAULT_USER_HOME_LNG: float = 0.0


def resolve_standalone_port(config: Any = None, *, default: int = DEFAULT_STANDALONE_PORT) -> int:
    """Resolve the effective standalone listen port from a config mapping.

    * Honors any user-configured ``standalone_port`` (or ``web_port`` alias) in ``1..65535``
      verbatim — including an explicitly pinned legacy ``18765``.
    * Falls back to ``default`` (``18768``) for missing / malformed values; bind-time
      collisions are still absorbed by the web server's +10 port auto-increment.
    """
    getter = getattr(config, "get", None)
    if callable(getter):
        for key in STANDALONE_PORT_CONFIG_KEYS:
            raw = getter(key)
            if raw is None or raw == "" or isinstance(raw, bool):
                continue
            try:
                port = int(raw)
            except (TypeError, ValueError):
                continue
            if 0 < port < 65536:
                return port
    try:
        port = int(default)
    except (TypeError, ValueError):
        return DEFAULT_STANDALONE_PORT
    return port if 0 < port < 65536 else DEFAULT_STANDALONE_PORT


def normalize_auto_photo_on_arrival(raw: Any) -> bool:
    """Normalize ``auto_photo_on_arrival`` strictly to boolean (default ``False``)."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return raw == 1
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in ("1", "true", "yes", "on"):
            return True
        if val in ("0", "false", "no", "off", ""):
            return False
    return DEFAULT_AUTO_PHOTO_ON_ARRIVAL


def normalize_autonomous_photo_share_mode(raw: Any) -> str:
    """Normalize ``autonomous_photo_share_mode`` strictly to ``off | pin_only | proactive_budget``."""
    val = str(raw or "").strip().lower()
    if val in VALID_AUTONOMOUS_PHOTO_SHARE_MODES:
        return val
    # A missing setting on a new install is initialized by PHOTO_AUTONOMY_CONFIG_DEFAULTS.
    return "off"


def normalize_autonomous_photo_daily_limit(raw: Any) -> int:
    """Normalize ``autonomous_photo_daily_limit`` strictly to ``1..20`` (default ``2``)."""
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = DEFAULT_AUTONOMOUS_PHOTO_DAILY_LIMIT
    return max(MIN_AUTONOMOUS_PHOTO_DAILY_LIMIT, min(MAX_AUTONOMOUS_PHOTO_DAILY_LIMIT, val))


def normalize_autonomous_photo_cooldown_minutes(raw: Any) -> int:
    """Normalize ``autonomous_photo_cooldown_minutes`` strictly to ``10..1440`` (default ``120``)."""
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = DEFAULT_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES
    return max(
        MIN_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES,
        min(MAX_AUTONOMOUS_PHOTO_COOLDOWN_MINUTES, val),
    )
