"""3-tier client rendering definitions & hardware resolver.

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.
"""

from __future__ import annotations

from typing import Any

RENDER_TIER_IDS: tuple[str, ...] = ("auto", "full", "flat", "text")
CONCRETE_RENDER_TIER_IDS: tuple[str, ...] = ("full", "flat", "text")
DEFAULT_RENDER_TIER = "auto"

RENDER_TIER_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "auto",
        "label": "自动匹配",
        "badge": "推荐",
        "summary": "按设备 WebGL2、内存、核心数与帧率自动选择最佳档位，低帧率自动平滑降级。",
    },
    {
        "id": "full",
        "label": "完整 3D 地球",
        "badge": "全特效",
        "summary": "启用 WebGL2 立体地球、建筑挤出、高程地形与实时大气晨昏光影。",
    },
    {
        "id": "flat",
        "label": "轻量平面地图",
        "badge": "省电流畅",
        "summary": "平面 2D 矢量/画布地图，关闭 3D 地形与重着色器，核显与移动端更省电。",
    },
    {
        "id": "text",
        "label": "纯文字陪伴模式",
        "badge": "零引擎",
        "summary": "跳过全部地图引擎，以极速排版卡片查看实时位置、天气、行程、日记与房间状态。",
    },
)
RENDER_TIER_META_BY_ID: dict[str, dict[str, str]] = {item["id"]: item for item in RENDER_TIER_CATALOG}


def normalize_render_tier_id(raw: Any, default: str = DEFAULT_RENDER_TIER) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        return default
    if val in ("text_only", "text-only", "pure_text", "chat_only"):
        return "text"
    if val in ("2d", "lite", "canvas"):
        return "flat"
    if val in ("3d", "globe", "high"):
        return "full"
    return val if val in RENDER_TIER_META_BY_ID else default


def resolve_render_tier(
    selected_tier: str,
    hw: Any,
    *,
    lite_performance_mode: bool = False,
) -> str:
    """Resolve ``auto | full | flat | text`` onto a concrete client tier (``full | flat | text``)."""
    clean = normalize_render_tier_id(selected_tier, default=DEFAULT_RENDER_TIER)
    if clean in CONCRETE_RENDER_TIER_IDS:
        return clean
    cli = hw.client
    if cli.render_tier_probe in CONCRETE_RENDER_TIER_IDS:
        return cli.render_tier_probe
    if cli.save_data or cli.embed_mode == "text":
        return "text"
    no_webgl = (not cli.webgl2_supported) and (cli.webgl1_supported is False)
    if no_webgl and (
        (cli.device_memory_gb is not None and cli.device_memory_gb <= 1.0)
        or (cli.hardware_concurrency is not None and cli.hardware_concurrency <= 2)
    ):
        return "text"
    if (
        lite_performance_mode
        or not cli.webgl2_supported
        or cli.gpu_tier == "software"
        or (cli.device_memory_gb is not None and cli.device_memory_gb <= 4.0)
        or (cli.hardware_concurrency is not None and cli.hardware_concurrency <= 4)
    ):
        return "flat"
    return "full"
