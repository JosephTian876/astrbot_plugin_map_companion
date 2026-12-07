"""Adaptive Performance Tuner for astrbot_plugin_map_companion (v3.4.0 · Item #14).

Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / httpx / bridges imports.

Mirrors the refined 5-tier preset + sparse override + Anti-OOM/VRAM guardrail
architecture of ``陪伴小屋``:

* Server hardware probe: host RAM (Windows/Linux/macOS), Linux container cgroup
  v1/v2 memory cap, CPU count, and 32-bit address-space detection.
* Client WebGL2 hardware ingestion: renderer GPU tier (``software`` /
  ``integrated`` / ``discrete``), ``deviceMemory``, ``hardwareConcurrency``,
  ``devicePixelRatio``, and measured rAF refresh rate (60/120/144 Hz).
* 5 presets: ``auto`` / ``eco`` / ``balanced`` / ``turbo`` / ``compat``.
* 3 groups × 14 fine-grained knobs (hot-applied without page reload) + optional
  live FPS overlay HUD toggle.
* Safety clamps produce structured :class:`ClampedFieldNotice` entries so users
  always see *why* an unsafe OOM/VRAM knob was bounded.
"""

from __future__ import annotations

import ctypes
import logging
import os
import platform
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .render_tier import (  # noqa: F401
    CONCRETE_RENDER_TIER_IDS,
    DEFAULT_RENDER_TIER,
    RENDER_TIER_CATALOG,
    RENDER_TIER_IDS,
    RENDER_TIER_META_BY_ID,
    normalize_render_tier_id,
    resolve_render_tier,
)

logger = logging.getLogger(__name__)

_MIB = 1024 * 1024
_GIB = 1024 * 1024 * 1024

LOW_MEMORY_THRESHOLD_BYTES = 3 * _GIB
HIGH_MEMORY_THRESHOLD_BYTES = 12 * _GIB

PROFILE_IDS: tuple[str, ...] = ("auto", "eco", "balanced", "turbo", "compat")
CONCRETE_PROFILE_IDS: tuple[str, ...] = ("eco", "balanced", "turbo", "compat")
DEFAULT_PROFILE = "auto"

TUNING_SETTING_KEY = "performance_tuning_v1"

_SHADOW_RANK: dict[str, int] = {"off": 0, "512": 1, "1024": 2, "2048": 3}
_PARTICLE_RANK: dict[str, int] = {"off": 0, "low": 1, "medium": 2, "high": 3}
_SOFTWARE_GPU_RE = re.compile(
    r"(swiftshader|llvmpipe|softpipe|lavapipe|microsoft basic render|software rasterizer|mesa offscreen|angle.*swiftshader)",
    re.IGNORECASE,
)
_DISCRETE_GPU_RE = re.compile(
    r"(nvidia|geforce|rtx|gtx|quadro|radeon\s*rx|radeon\s*pro|rx\s*\d{3,4}|arc(?:\s*\(tm\))?\s*[ab]\d{3}|arc(?:\s*\(tm\))?\s*pro|apple\s*m\d+\s*(pro|max|ultra))",
    re.IGNORECASE,
)
_INTEGRATED_GPU_RE = re.compile(
    r"(intel.*(arc|uhd|hd|iris|xe)|arc\s*\d{3}[tv]|arc\s*graphics|amd\s*radeon\(tm\)\s*graphics|radeon\s*[678]\d{2}m|vega\s*\d+|apple\s*m\d+|apple\s*gpu|adreno|mali|powervr)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TuningProfileMeta:
    id: str
    label: str
    badge: str
    summary: str
    recommended_for: str
    preview_render: str
    preview_indoor: str
    preview_cache: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "label": self.label,
            "badge": self.badge,
            "summary": self.summary,
            "recommended_for": self.recommended_for,
            "preview_render": self.preview_render,
            "preview_indoor": self.preview_indoor,
            "preview_cache": self.preview_cache,
            # Compatibility aliases matching 陪伴小屋 metric card layout
            "preview_cache_label": self.preview_cache,
        }


PROFILE_CATALOG: tuple[TuningProfileMeta, ...] = (
    TuningProfileMeta(
        id="auto",
        label="自动推荐",
        badge="默认",
        summary="综合识别本机内存、CPU 与浏览器 GPU 算力，自动匹配最舒适的 3D 流畅度。",
        recommended_for="绝大多数设备，省心免折腾",
        preview_render="DPR 与帧率自适应",
        preview_indoor="阴影与体素按显卡分级",
        preview_cache="瓦片与主库智能限幅",
    ),
    TuningProfileMeta(
        id="eco",
        label="省内存轻量化",
        badge="低配友好",
        summary="严控 WebGL 显存与后端缓存占用，关闭重型阴影与粒子，专治低配核显和手机卡顿。",
        recommended_for="1–2 GB 云主机 / 手机端 / 轻薄本核显 / 软渲染",
        preview_render="1.0x DPR · 30 FPS · 省电光弧",
        preview_indoor="关阴影 · 1.2 万面体素预算",
        preview_cache="64 MB 瓦片 · 8 MB 主库",
    ),
    TuningProfileMeta(
        id="balanced",
        label="平衡推荐",
        badge="日常主力",
        summary="画质、光影与显存占用黄金折中，3D 地球建筑、室内漫游与多窗口浏览稳定顺滑。",
        recommended_for="4–12 GB 日常笔记本 / 主流核显与入门独显",
        preview_render="1.5x DPR · 60 FPS · 3D 建筑",
        preview_indoor="1024 柔和阴影 · 抗锯齿开",
        preview_cache="200 MB 瓦片 · 32 MB 主库",
    ),
    TuningProfileMeta(
        id="turbo",
        label="高性能流畅",
        badge="极速响应",
        summary="释放高刷屏与独立显卡潜能，开启 2K 阴影、高密度天气粒子与大缓存零卡顿漫游。",
        recommended_for="16 GB+ 内存 + 独立显卡 / 高刷新率显示器",
        preview_render="2.0x DPR · 120 FPS · 全特效",
        preview_indoor="2048 精锐阴影 · 4.8 万面预算",
        preview_cache="384 MB 瓦片 · 96 MB 主库",
    ),
    TuningProfileMeta(
        id="compat",
        label="兼容稳妥",
        badge="护盘防卡",
        summary="关闭高危 WebGL 抗锯齿与复杂地形，采用 FULL 断电保护写盘，专治老驱动与机械盘。",
        recommended_for="老旧显卡驱动 / 虚拟机软渲染 / 机械硬盘与 NAS",
        preview_render="1.0x DPR · 30 FPS · 静态路线",
        preview_indoor="关阴影 · 关抗锯齿 · 零粒子",
        preview_cache="96 MB 瓦片 · FULL 稳妥写盘",
    ),
)
PROFILE_META_BY_ID: dict[str, TuningProfileMeta] = {p.id: p for p in PROFILE_CATALOG}


@dataclass(frozen=True, slots=True)
class TuningGroupMeta:
    id: str
    title: str
    description: str

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "description": self.description}


TUNING_GROUPS: tuple[TuningGroupMeta, ...] = (
    TuningGroupMeta(
        id="globe_render",
        title="3D 地球与渲染",
        description="控制像素比、帧率上限、3D 建筑、地形起伏、大气散射与光弧动画（立即热生效）。",
    ),
    TuningGroupMeta(
        id="indoor_3d",
        title="室内 3D / 体素",
        description="控制室内阴影贴图精度、抗锯齿、体素网格预算与天气粒子密度。",
    ),
    TuningGroupMeta(
        id="cache_db",
        title="缓存与数据库",
        description="控制本地瓦片 LRU 磁盘上限、桥接并发通道与 SQLite 主库缓存及写盘安全级别。",
    ),
)


@dataclass(frozen=True, slots=True)
class TuningFieldSpec:
    key: str
    group: str
    label: str
    kind: str  # "float" | "int" | "enum" | "bool"
    unit: str = ""
    minimum: float | int | None = None
    maximum: float | int | None = None
    step: float | int = 1
    options: tuple[tuple[str, str], ...] = ()
    hot_reload: bool = True
    effect_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "group": self.group,
            "label": self.label,
            "kind": self.kind,
            "unit": self.unit,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "step": self.step,
            "options": [{"value": v, "label": lbl} for v, lbl in self.options],
            "hot_reload": self.hot_reload,
            "apply_mode": "立即热生效" if self.hot_reload else "重建画布生效",
            "effect_hint": self.effect_hint,
        }


TUNING_FIELDS: tuple[TuningFieldSpec, ...] = (
    # Group 1: 3D 地球与渲染 (6 knobs)
    TuningFieldSpec(
        key="max_dpr",
        group="globe_render",
        label="最大渲染像素比 (DPR)",
        kind="float",
        unit="x",
        minimum=1.0,
        maximum=2.0,
        step=0.25,
        hot_reload=True,
        effect_hint="限制高分屏 3D 画布倍采样率。调高：边缘更锐利；调低至 1.0x：显存与 GPU 负载最高立降 75%。",
    ),
    TuningFieldSpec(
        key="target_fps",
        group="globe_render",
        label="目标帧率上限",
        kind="enum",
        options=(
            ("30", "30 FPS（省电安静）"),
            ("60", "60 FPS（日常流畅）"),
            ("120", "120 FPS（高刷丝滑）"),
            ("0", "不限（跟随显示器）"),
        ),
        hot_reload=True,
        effect_hint="控制 3D 渲染与动画帧率节拍。设为 30 FPS 可显著降低笔记本风扇噪音与发热。",
    ),
    TuningFieldSpec(
        key="enable_3d_buildings",
        group="globe_render",
        label="城市 3D 立体建筑",
        kind="bool",
        hot_reload=True,
        effect_hint="开启后在街道缩放下挤出真实 3D 建筑体块；关闭可大幅减少顶点数与绘制调用。",
    ),
    TuningFieldSpec(
        key="enable_terrain_3d",
        group="globe_render",
        label="3D 山脉与高程地形",
        kind="bool",
        hot_reload=True,
        effect_hint="开启后加载高程 DEM 呈现真实山谷起伏；低配核显关闭可省去地形瓦片解码开销。",
    ),
    TuningFieldSpec(
        key="enable_atmosphere_gl",
        group="globe_render",
        label="大气散射与晨昏光晕",
        kind="bool",
        hot_reload=True,
        effect_hint="渲染地球边缘瑞利大气层与实时晨昏线着色器；软渲染环境下建议关闭。",
    ),
    TuningFieldSpec(
        key="arc_animation_mode",
        group="globe_render",
        label="航线与光弧动画模式",
        kind="enum",
        options=(
            ("smooth", "丝滑流光（完整动画）"),
            ("reduced", "低频省电（降频脉冲）"),
            ("static", "静态清晰（零帧开销）"),
        ),
        hot_reload=True,
        effect_hint="控制跨城航线与距离连线的流光动画频率；静态模式下空闲几乎零 GPU 占用。",
    ),
    # Group 2: 室内 3D / 体素 (4 knobs)
    TuningFieldSpec(
        key="indoor_shadow_quality",
        group="indoor_3d",
        label="室内 3D 阴影精度",
        kind="enum",
        options=(
            ("off", "关闭（最省显存）"),
            ("512", "512 · 轻量"),
            ("1024", "1024 · 推荐"),
            ("2048", "2048 · 精锐"),
        ),
        hot_reload=True,
        effect_hint="控制室内家具与角色投影的 ShadowMap 分辨率。2048 阴影最细腻但更吃独显显存。",
    ),
    TuningFieldSpec(
        key="indoor_antialias",
        group="indoor_3d",
        label="室内 3D 抗锯齿 (MSAA)",
        kind="bool",
        hot_reload=False,
        effect_hint="平滑家具与体素边缘锯齿；老旧核显或兼容性模式下关闭可避免上下文丢失。",
    ),
    TuningFieldSpec(
        key="max_voxel_mesh_budget",
        group="indoor_3d",
        label="体素网格面数预算",
        kind="int",
        unit="面",
        minimum=2000,
        maximum=60000,
        step=1000,
        hot_reload=True,
        effect_hint="限制室内微体素与自定义积木一次合批渲染的三角面预算，防止复杂房间撑爆显存。",
    ),
    TuningFieldSpec(
        key="weather_particle_density",
        group="indoor_3d",
        label="天气与氛围粒子密度",
        kind="enum",
        options=(
            ("off", "关闭"),
            ("low", "轻盈（30%）"),
            ("medium", "适中（65%）"),
            ("high", "丰盈（100%）"),
        ),
        hot_reload=True,
        effect_hint="控制窗外雨雪、落叶、微尘与星火粒子数量；降低密度可稳住室内 3D 帧率。",
    ),
    # Group 3: 缓存与数据库 (4 knobs)
    TuningFieldSpec(
        key="tile_cache_mb",
        group="cache_db",
        label="地图瓦片磁盘缓存上限",
        kind="int",
        unit="MB",
        minimum=16,
        maximum=512,
        step=16,
        hot_reload=True,
        effect_hint="控制本地地图瓦片 LRU 磁盘容量。调大可减少重复缩放拉图；调小可节省小硬盘空间。",
    ),
    TuningFieldSpec(
        key="tile_bridge_concurrency",
        group="cache_db",
        label="瓦片桥接并发通道",
        kind="int",
        unit="路",
        minimum=1,
        maximum=8,
        step=1,
        hot_reload=True,
        effect_hint="限制 Dashboard 桥接同时拉取瓦片的并发数。调大载图更快；调小防止弱网或代理拥堵。",
    ),
    TuningFieldSpec(
        key="sqlite_cache_mb",
        group="cache_db",
        label="SQLite 主库内存缓存",
        kind="int",
        unit="MB",
        minimum=4,
        maximum=256,
        step=4,
        hot_reload=True,
        effect_hint="控制 world.sqlite3 的内存页缓存（PRAGMA cache_size）。调大翻阅手账与世界切换更快。",
    ),
    TuningFieldSpec(
        key="sqlite_synchronous",
        group="cache_db",
        label="数据库写盘安全级别",
        kind="enum",
        options=(
            ("NORMAL", "NORMAL（推荐 · 流畅且日常安全）"),
            ("FULL", "FULL（最高安全 · 断电防丢）"),
        ),
        hot_reload=True,
        effect_hint="NORMAL 在 WAL 模式下兼顾速度与安全；机械硬盘或易断电环境可切至 FULL。",
    ),
)

TUNING_FIELD_BY_KEY: dict[str, TuningFieldSpec] = {f.key: f for f in TUNING_FIELDS}

_CONCRETE_BASELINES: dict[str, dict[str, Any]] = {
    "eco": {
        "max_dpr": 1.0,
        "target_fps": "30",
        "enable_3d_buildings": False,
        "enable_terrain_3d": False,
        "enable_atmosphere_gl": False,
        "arc_animation_mode": "reduced",
        "indoor_shadow_quality": "off",
        "indoor_antialias": False,
        "max_voxel_mesh_budget": 12000,
        "weather_particle_density": "low",
        "tile_cache_mb": 64,
        "tile_bridge_concurrency": 2,
        "sqlite_cache_mb": 8,
        "sqlite_synchronous": "NORMAL",
    },
    "balanced": {
        "max_dpr": 1.5,
        "target_fps": "60",
        "enable_3d_buildings": True,
        "enable_terrain_3d": True,
        "enable_atmosphere_gl": True,
        "arc_animation_mode": "smooth",
        "indoor_shadow_quality": "1024",
        "indoor_antialias": True,
        "max_voxel_mesh_budget": 28000,
        "weather_particle_density": "medium",
        "tile_cache_mb": 200,
        "tile_bridge_concurrency": 4,
        "sqlite_cache_mb": 32,
        "sqlite_synchronous": "NORMAL",
    },
    "turbo": {
        "max_dpr": 2.0,
        "target_fps": "120",
        "enable_3d_buildings": True,
        "enable_terrain_3d": True,
        "enable_atmosphere_gl": True,
        "arc_animation_mode": "smooth",
        "indoor_shadow_quality": "2048",
        "indoor_antialias": True,
        "max_voxel_mesh_budget": 48000,
        "weather_particle_density": "high",
        "tile_cache_mb": 384,
        "tile_bridge_concurrency": 6,
        "sqlite_cache_mb": 96,
        "sqlite_synchronous": "NORMAL",
    },
    "compat": {
        "max_dpr": 1.0,
        "target_fps": "30",
        "enable_3d_buildings": False,
        "enable_terrain_3d": False,
        "enable_atmosphere_gl": False,
        "arc_animation_mode": "static",
        "indoor_shadow_quality": "off",
        "indoor_antialias": False,
        "max_voxel_mesh_budget": 8000,
        "weather_particle_density": "off",
        "tile_cache_mb": 96,
        "tile_bridge_concurrency": 2,
        "sqlite_cache_mb": 16,
        "sqlite_synchronous": "FULL",
    },
}


# ---------------------------------------------------------------------------
# Server & Client Hardware Detection (100% pure stdlib)
# ---------------------------------------------------------------------------

def detect_cpu_count() -> int:
    try:
        return max(1, int(os.cpu_count() or 1))
    except Exception:
        return 1


def detect_host_memory_bytes() -> int | None:
    """Detect physical host RAM across Windows, Linux, and macOS using stdlib only."""
    try:
        if os.name == "nt":
            class _MemStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemStatusEx()
            stat.dwLength = ctypes.sizeof(_MemStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                val = int(stat.ullTotalPhys)
                return val if val > 0 else None
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        kb = int(parts[1])
                        return kb * 1024 if kb > 0 else None
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(page_size, int) and pages > 0 and page_size > 0:
                return pages * page_size
    except Exception:
        pass
    return None


def detect_cgroup_memory_limit_bytes() -> int | None:
    """Detect Linux container cgroup v2 or v1 memory ceiling if present."""
    if os.name == "nt":
        return None
    candidates = (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    )
    for path in candidates:
        try:
            if not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8", errors="ignore").strip()
            if not raw or raw == "max":
                continue
            val = int(raw)
            # Ignore kernel "unlimited" sentinel (~1<<60+)
            if 64 * _MIB <= val < (1 << 50):
                return val
        except Exception:
            continue
    return None


def classify_gpu_tier(renderer: str = "", explicit_tier: str = "") -> str:
    """Classify client WebGL GPU renderer into software / integrated / discrete / unknown."""
    tier = str(explicit_tier or "").strip().lower()
    if tier in ("software", "integrated", "discrete"):
        return tier
    text = str(renderer or "").strip()
    if not text:
        return "unknown"
    if _SOFTWARE_GPU_RE.search(text):
        return "software"
    if _DISCRETE_GPU_RE.search(text):
        return "discrete"
    if _INTEGRATED_GPU_RE.search(text):
        return "integrated"
    return "unknown"


@dataclass(frozen=True, slots=True)
class ClientHardwareReport:
    gpu_renderer: str = ""
    gpu_vendor: str = ""
    gpu_tier: str = "unknown"
    device_memory_gb: float | None = None
    hardware_concurrency: int | None = None
    device_pixel_ratio: float | None = None
    refresh_rate_hz: int | None = None
    webgl2_supported: bool = True
    webgl1_supported: bool | None = None
    save_data: bool = False
    embed_mode: str = ""
    render_tier_probe: str = ""

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> ClientHardwareReport:
        if not isinstance(raw, Mapping):
            return cls()
        renderer = str(raw.get("gpu_renderer") or raw.get("renderer") or "")[:180].strip()
        vendor = str(raw.get("gpu_vendor") or raw.get("vendor") or "")[:120].strip()
        gpu_tier = classify_gpu_tier(renderer, str(raw.get("gpu_tier") or ""))

        def _opt_float(key: str, lo: float, hi: float) -> float | None:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                f = float(v)
                return round(max(lo, min(hi, f)), 2) if f > 0 else None
            except (TypeError, ValueError):
                return None

        def _opt_int(key: str, lo: int, hi: int) -> int | None:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                n = int(round(float(v)))
                return max(lo, min(hi, n)) if n > 0 else None
            except (TypeError, ValueError):
                return None

        def _opt_bool(key: str) -> bool | None:
            v = raw.get(key)
            if v is None or v == "":
                return None
            if isinstance(v, bool):
                return v
            if isinstance(v, (int, float)):
                return bool(v)
            low = str(v).strip().lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
            return None

        webgl2_opt = _opt_bool("webgl2_supported")
        webgl2 = True if webgl2_opt is None else webgl2_opt
        webgl1_opt = _opt_bool("webgl1_supported")
        save_data = bool(_opt_bool("save_data") or False)
        embed_mode = str(raw.get("embed_mode") or raw.get("embed") or "").strip().lower()[:24]
        probe_raw = str(raw.get("render_tier_probe") or "").strip().lower()
        probe = normalize_render_tier_id(probe_raw, default="") if probe_raw else ""
        if probe == "auto":
            probe = ""
        if not webgl2 and gpu_tier == "unknown":
            gpu_tier = "software"
        return cls(
            gpu_renderer=renderer,
            gpu_vendor=vendor,
            gpu_tier=gpu_tier,
            device_memory_gb=_opt_float("device_memory_gb", 0.25, 256.0),
            hardware_concurrency=_opt_int("hardware_concurrency", 1, 256),
            device_pixel_ratio=_opt_float("device_pixel_ratio", 0.5, 4.0),
            refresh_rate_hz=_opt_int("refresh_rate_hz", 24, 360),
            webgl2_supported=webgl2,
            webgl1_supported=webgl1_opt,
            save_data=save_data,
            embed_mode=embed_mode,
            render_tier_probe=probe,
        )

    def to_dict(self) -> dict[str, Any]:
        tier_labels = {
            "software": "软件渲染 / 低算力",
            "integrated": "集成核显",
            "discrete": "独立显卡",
            "unknown": "待浏览器上报",
        }
        return {
            "gpu_renderer": self.gpu_renderer,
            "gpu_vendor": self.gpu_vendor,
            "gpu_tier": self.gpu_tier,
            "gpu_tier_label": tier_labels.get(self.gpu_tier, "待浏览器上报"),
            "device_memory_gb": self.device_memory_gb,
            "hardware_concurrency": self.hardware_concurrency,
            "device_pixel_ratio": self.device_pixel_ratio,
            "refresh_rate_hz": self.refresh_rate_hz,
            "webgl2_supported": self.webgl2_supported,
            "webgl1_supported": self.webgl1_supported,
            "save_data": self.save_data,
            "embed_mode": self.embed_mode,
            "render_tier_probe": self.render_tier_probe,
        }


@dataclass(frozen=True, slots=True)
class HardwareProfile:
    effective_memory_bytes: int | None
    host_memory_bytes: int | None
    cgroup_limit_bytes: int | None
    cpu_count: int
    is_32bit: bool
    platform_name: str
    client: ClientHardwareReport
    recommended_profile: str
    recommendation_reason: str

    @property
    def cgroup_limited(self) -> bool:
        return self.cgroup_limit_bytes is not None and (
            self.host_memory_bytes is None or self.cgroup_limit_bytes < self.host_memory_bytes
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "effective_memory_bytes": self.effective_memory_bytes,
            "effective_memory_gib": (
                round(self.effective_memory_bytes / _GIB, 1)
                if self.effective_memory_bytes is not None
                else None
            ),
            "host_memory_bytes": self.host_memory_bytes,
            "cgroup_limit_bytes": self.cgroup_limit_bytes,
            "cgroup_limited": self.cgroup_limited,
            "cpu_count": self.cpu_count,
            "is_32bit": self.is_32bit,
            "platform": self.platform_name,
            "client": self.client.to_dict(),
            "recommended_profile": self.recommended_profile,
            "recommended_profile_label": PROFILE_META_BY_ID[self.recommended_profile].label,
            "recommendation_reason": self.recommendation_reason,
        }


@dataclass(frozen=True, slots=True)
class ClampedFieldNotice:
    field: str
    label: str
    requested: Any
    effective: Any
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "label": self.label,
            "requested": self.requested,
            "effective": self.effective,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class PerformancePlan:
    selected_profile: str
    resolved_profile: str
    hardware: HardwareProfile
    baseline: dict[str, Any]
    overrides: dict[str, Any]
    values: dict[str, Any]
    clamped_fields: tuple[ClampedFieldNotice, ...]
    show_fps_overlay: bool = False
    render_tier: str = DEFAULT_RENDER_TIER
    resolved_render_tier: str = "full"

    @property
    def override_count(self) -> int:
        return len(self.overrides)

    def to_payload(self) -> dict[str, Any]:
        selected_meta = PROFILE_META_BY_ID[self.selected_profile]
        resolved_meta = PROFILE_META_BY_ID[self.resolved_profile]
        tier_meta = RENDER_TIER_META_BY_ID.get(self.render_tier, RENDER_TIER_META_BY_ID[DEFAULT_RENDER_TIER])
        resolved_tier_meta = RENDER_TIER_META_BY_ID.get(
            self.resolved_render_tier, RENDER_TIER_META_BY_ID["full"]
        )
        baselines = {
            pid: dict(_baseline_for_profile(pid, self.hardware)[1]) for pid in PROFILE_IDS
        }
        return {
            "profile": self.selected_profile,
            "profile_label": selected_meta.label,
            "resolved_profile": self.resolved_profile,
            "resolved_profile_label": resolved_meta.label,
            "render_tier": self.render_tier,
            "render_tier_label": tier_meta["label"],
            "resolved_render_tier": self.resolved_render_tier,
            "resolved_render_tier_label": resolved_tier_meta["label"],
            "render_tiers": [dict(item) for item in RENDER_TIER_CATALOG],
            "overrides": dict(self.overrides),
            "override_count": self.override_count,
            "baseline": dict(self.baseline),
            "baselines": baselines,
            "values": dict(self.values),
            "clamped_fields": [item.to_dict() for item in self.clamped_fields],
            "hardware": self.hardware.to_dict(),
            "profiles": [item.to_dict() for item in PROFILE_CATALOG],
            "groups": [item.to_dict() for item in TUNING_GROUPS],
            "fields": [spec.to_dict() for spec in TUNING_FIELDS],
            "show_fps_overlay": bool(self.show_fps_overlay),
        }


def detect_hardware_profile(
    *,
    total_memory_bytes: int | None = None,
    host_memory_bytes: int | None = None,
    cgroup_limit_bytes: int | None = None,
    cpu_count: int | None = None,
    is_32bit: bool | None = None,
    client_hardware: Mapping[str, Any] | ClientHardwareReport | None = None,
) -> HardwareProfile:
    """Detect server RAM/CPU/cgroup combined with client WebGL2 GPU & display capabilities."""
    if total_memory_bytes is not None:
        effective_mem: int | None = int(total_memory_bytes) if total_memory_bytes > 0 else None
        host_mem = int(host_memory_bytes) if host_memory_bytes and host_memory_bytes > 0 else effective_mem
        cg_mem = int(cgroup_limit_bytes) if cgroup_limit_bytes and cgroup_limit_bytes > 0 else None
        if cg_mem is not None and effective_mem is not None:
            effective_mem = min(effective_mem, cg_mem)
    else:
        host_mem = int(host_memory_bytes) if host_memory_bytes is not None else detect_host_memory_bytes()
        cg_mem = int(cgroup_limit_bytes) if cgroup_limit_bytes is not None else detect_cgroup_memory_limit_bytes()
        if host_mem is not None and cg_mem is not None:
            effective_mem = min(host_mem, cg_mem)
        elif cg_mem is not None:
            effective_mem = cg_mem
        else:
            effective_mem = host_mem

    cpus = detect_cpu_count() if cpu_count is None else max(1, int(cpu_count))
    bit32 = (sys.maxsize <= 2**32) if is_32bit is None else bool(is_32bit)
    client = (
        client_hardware
        if isinstance(client_hardware, ClientHardwareReport)
        else ClientHardwareReport.from_mapping(client_hardware)
    )

    reasons: list[str] = []
    # Server memory tier
    if effective_mem is None:
        srv_tier = "eco"
        reasons.append(f"服务端未能识别内存上限（{cpus} 核）")
    else:
        gib = effective_mem / _GIB
        cg_note = "（已按容器 cgroup 内存上限折算）" if (cg_mem is not None and (host_mem is None or cg_mem < host_mem)) else ""
        if effective_mem < LOW_MEMORY_THRESHOLD_BYTES:
            srv_tier = "eco"
        elif effective_mem < HIGH_MEMORY_THRESHOLD_BYTES:
            srv_tier = "balanced"
        else:
            srv_tier = "turbo"
        reasons.append(f"服务端可用内存约 {gib:.1f} GB{cg_note} · {cpus} 核")

    # Combine with client WebGL2 GPU / memory / refresh rate
    recommended = srv_tier
    if not client.webgl2_supported or client.gpu_tier == "software":
        recommended = "compat" if not client.webgl2_supported else "eco"
        gpu_desc = client.gpu_renderer or "软渲染/无 WebGL2"
        reasons.append(f"浏览器端检测到 {gpu_desc}，自动降档以防卡顿")
    elif client.device_memory_gb is not None and client.device_memory_gb <= 2.0:
        recommended = "eco"
        reasons.append(f"客户端内存仅 {client.device_memory_gb:g} GB，优先保护显存稳定")
    elif client.gpu_tier == "discrete":
        hz_note = f" · {client.refresh_rate_hz} Hz 高刷屏" if (client.refresh_rate_hz or 0) >= 90 else ""
        reasons.append(f"客户端独立显卡（{client.gpu_renderer or 'Discrete GPU'}{hz_note}）")
        if srv_tier == "turbo" and (client.device_memory_gb is None or client.device_memory_gb >= 8.0):
            recommended = "turbo"
        elif srv_tier == "balanced":
            recommended = "balanced"
    elif client.gpu_tier == "integrated":
        reasons.append(f"客户端集成核显（{client.gpu_renderer or 'Integrated GPU'}）")
        if recommended == "turbo":
            recommended = "balanced"

    if bit32 and recommended == "turbo":
        recommended = "balanced"
        reasons.append("32 位运行环境已自动收紧缓存上限")

    if client.render_tier_probe == "text":
        recommended = "compat"
        reasons.append("客户端处于纯文字陪伴档位，切换为轻量兼容基线")
    elif client.render_tier_probe == "flat" and recommended in ("balanced", "turbo"):
        recommended = "eco"
        reasons.append("客户端处于轻量平面档位，自动收紧显存与渲染开销")

    rec_label = PROFILE_META_BY_ID[recommended].label
    recommendation_reason = f"{'；'.join(reasons)} → 自动推荐「{rec_label}」。"
    return HardwareProfile(
        effective_memory_bytes=effective_mem,
        host_memory_bytes=host_mem,
        cgroup_limit_bytes=cg_mem,
        cpu_count=cpus,
        is_32bit=bit32,
        platform_name=platform.system() or sys.platform,
        client=client,
        recommended_profile=recommended,
        recommendation_reason=recommendation_reason,
    )


def _baseline_for_profile(profile_id: str, hw: HardwareProfile) -> tuple[str, dict[str, Any]]:
    clean = str(profile_id or DEFAULT_PROFILE).strip().lower()
    if clean not in PROFILE_META_BY_ID:
        clean = DEFAULT_PROFILE
    resolved = hw.recommended_profile if clean == "auto" else clean
    base = dict(_CONCRETE_BASELINES[resolved])
    # Adapt auto turbo target_fps gently to detected display refresh rate if known
    if resolved == "turbo" and hw.client.refresh_rate_hz is not None:
        if hw.client.refresh_rate_hz <= 65:
            base["target_fps"] = "60"
        elif hw.client.refresh_rate_hz >= 140:
            base["target_fps"] = "0"
    return resolved, base


def _coerce_field_value(spec: TuningFieldSpec, raw: Any) -> Any:
    if spec.kind == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, (int, float)) and raw in (0, 1):
            return bool(raw)
        if isinstance(raw, str):
            low = raw.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off"):
                return False
        raise ValueError(f"参数 {spec.key} 必须为布尔值")
    if spec.kind == "enum":
        val = str(raw).strip()
        allowed = [opt[0] for opt in spec.options]
        for a in allowed:
            if val.lower() == a.lower():
                return a
        raise ValueError(f"参数 {spec.key} 仅允许 {allowed}，收到 {raw!r}")
    if spec.kind == "float":
        if isinstance(raw, bool):
            raise ValueError(f"参数 {spec.key} 不能为布尔值")
        val = float(raw)
        lo = float(spec.minimum if spec.minimum is not None else 0.0)
        hi = float(spec.maximum if spec.maximum is not None else 10.0)
        val = max(lo, min(hi, val))
        step = float(spec.step or 0.25)
        snapped = round(round((val - lo) / step) * step + lo, 2)
        return max(lo, min(hi, snapped))
    if spec.kind == "int":
        if isinstance(raw, bool):
            raise ValueError(f"参数 {spec.key} 不能为布尔值")
        val = int(round(float(raw)))
        lo = int(spec.minimum if spec.minimum is not None else 0)
        hi = int(spec.maximum if spec.maximum is not None else 1000000)
        return max(lo, min(hi, val))
    raise ValueError(f"未知参数类型: {spec.kind}")


def normalize_tuning_config(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize persisted or incoming tuning payload into sparse ``{profile, overrides, show_fps_overlay, render_tier}``."""
    data = dict(raw or {}) if isinstance(raw, Mapping) else {}
    profile = str(data.get("profile") or DEFAULT_PROFILE).strip().lower()
    if profile not in PROFILE_META_BY_ID:
        profile = DEFAULT_PROFILE
    raw_overrides = data.get("overrides")
    overrides: dict[str, Any] = {}
    if isinstance(raw_overrides, Mapping):
        for k, v in raw_overrides.items():
            if v is None:
                continue
            spec = TUNING_FIELD_BY_KEY.get(str(k).strip())
            if spec is None:
                continue
            try:
                overrides[spec.key] = _coerce_field_value(spec, v)
            except ValueError:
                continue
    show_fps = bool(data.get("show_fps_overlay", False))
    raw_tier = data.get("render_tier")
    if raw_tier in (None, "") and bool(data.get("lite_performance_mode", False)):
        render_tier = "flat"
    else:
        render_tier = normalize_render_tier_id(raw_tier, default=DEFAULT_RENDER_TIER)
    return {
        "profile": profile,
        "overrides": overrides,
        "show_fps_overlay": show_fps,
        "render_tier": render_tier,
    }


def _apply_safety_clamps(
    values: dict[str, Any], hw: HardwareProfile
) -> tuple[dict[str, Any], tuple[ClampedFieldNotice, ...]]:
    """Enforce Anti-OOM / Anti-VRAM guardrails with transparent user-facing notices."""
    eff = dict(values)
    notices: list[ClampedFieldNotice] = []

    def _clamp_max(key: str, cap: int | float, reason: str) -> None:
        cur = eff[key]
        if cur > cap:
            notices.append(
                ClampedFieldNotice(
                    field=key,
                    label=TUNING_FIELD_BY_KEY[key].label,
                    requested=cur,
                    effective=cap,
                    reason=reason,
                )
            )
            eff[key] = cap

    def _clamp_bool_false(key: str, reason: str) -> None:
        if eff[key] is True:
            notices.append(
                ClampedFieldNotice(
                    field=key,
                    label=TUNING_FIELD_BY_KEY[key].label,
                    requested=True,
                    effective=False,
                    reason=reason,
                )
            )
            eff[key] = False

    def _clamp_rank(key: str, cap_val: str, rank_map: dict[str, int], reason: str) -> None:
        cur = str(eff[key])
        if rank_map.get(cur, 0) > rank_map.get(cap_val, 0):
            notices.append(
                ClampedFieldNotice(
                    field=key,
                    label=TUNING_FIELD_BY_KEY[key].label,
                    requested=cur,
                    effective=cap_val,
                    reason=reason,
                )
            )
            eff[key] = cap_val

    # 1. Server RAM / cgroup Anti-OOM guardrails
    mem = hw.effective_memory_bytes
    if mem is not None and mem < 2 * _GIB:
        gib = mem / _GIB
        reason = f"本机可用内存仅 {gib:.1f} GB，为防止后端 OOM 已自动限幅"
        _clamp_max("sqlite_cache_mb", 16, reason)
        _clamp_max("tile_cache_mb", 64, reason)
        _clamp_max("tile_bridge_concurrency", 2, reason)
    elif mem is not None and mem < 4 * _GIB:
        gib = mem / _GIB
        reason = f"本机可用内存约 {gib:.1f} GB，已限制单库缓存防内存飙升"
        _clamp_max("sqlite_cache_mb", 32, reason)
        _clamp_max("tile_cache_mb", 128, reason)

    if hw.is_32bit:
        reason32 = "32 位进程地址空间受限，已自动收紧缓存上限"
        _clamp_max("sqlite_cache_mb", 16, reason32)
        _clamp_max("tile_cache_mb", 128, reason32)

    # 2. Client WebGL2 / GPU VRAM guardrails
    cli = hw.client
    if not cli.webgl2_supported or cli.gpu_tier == "software":
        gpu_reason = "检测到软件渲染或 WebGL2 不可用，已保护性关闭高负载着色器防卡死"
        _clamp_max("max_dpr", 1.0, gpu_reason)
        _clamp_rank("indoor_shadow_quality", "off", _SHADOW_RANK, gpu_reason)
        _clamp_max("max_voxel_mesh_budget", 8000, gpu_reason)
        _clamp_bool_false("enable_atmosphere_gl", gpu_reason)
        _clamp_rank("weather_particle_density", "low", _PARTICLE_RANK, gpu_reason)
    elif cli.device_memory_gb is not None and cli.device_memory_gb <= 2.0:
        mem_reason = f"浏览器可用内存仅 {cli.device_memory_gb:g} GB，防显存溢出已自动限幅"
        _clamp_max("max_dpr", 1.25, mem_reason)
        _clamp_rank("indoor_shadow_quality", "512", _SHADOW_RANK, mem_reason)
        _clamp_max("max_voxel_mesh_budget", 12000, mem_reason)
    elif cli.gpu_tier == "integrated":
        igpu_reason = "集成核显共享系统内存，已将 2048 级阴影稳妥限幅至 1024"
        _clamp_rank("indoor_shadow_quality", "1024", _SHADOW_RANK, igpu_reason)

    return eff, tuple(notices)


def resolve_performance_plan(
    raw_config: Mapping[str, Any] | None = None,
    *,
    hardware: HardwareProfile | None = None,
    client_hardware: Mapping[str, Any] | None = None,
    lite_performance_mode: bool = False,
) -> PerformancePlan:
    """Resolve effective tuning values, render tier, compact sparse overrides, and safety clamps."""
    hw = hardware or detect_hardware_profile(client_hardware=client_hardware)
    cfg = normalize_tuning_config(raw_config)
    selected = cfg["profile"]
    resolved, baseline = _baseline_for_profile(selected, hw)
    selected_tier = str(cfg.get("render_tier") or DEFAULT_RENDER_TIER)
    resolved_tier = resolve_render_tier(
        selected_tier,
        hw,
        lite_performance_mode=bool(lite_performance_mode),
    )

    # Compact sparse overrides: drop any override equal to the resolved baseline
    compact_overrides: dict[str, Any] = {}
    requested_values = dict(baseline)
    for k, v in cfg["overrides"].items():
        if k in baseline and v != baseline[k]:
            compact_overrides[k] = v
            requested_values[k] = v

    effective_values, clamped = _apply_safety_clamps(requested_values, hw)
    return PerformancePlan(
        selected_profile=selected,
        resolved_profile=resolved,
        hardware=hw,
        baseline=baseline,
        overrides=compact_overrides,
        values=effective_values,
        clamped_fields=clamped,
        show_fps_overlay=bool(cfg.get("show_fps_overlay", False)),
        render_tier=selected_tier,
        resolved_render_tier=resolved_tier,
    )


def validate_tuning_update(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Strictly validate an incoming ``POST /api/performance/tuning`` body."""
    if not isinstance(payload, Mapping):
        raise ValueError("性能调优请求体必须为 JSON 对象")
    profile = str(payload.get("profile") or DEFAULT_PROFILE).strip().lower()
    if profile not in PROFILE_META_BY_ID:
        raise ValueError(f"未知性能档位：{profile!r}（仅允许 {', '.join(PROFILE_IDS)}）")

    overrides_out: dict[str, Any] = {}
    raw_overrides = payload.get("overrides")
    if raw_overrides is not None:
        if not isinstance(raw_overrides, Mapping):
            raise ValueError("overrides 字段必须为键值对象")
        for key, val in raw_overrides.items():
            if val is None:
                continue
            spec = TUNING_FIELD_BY_KEY.get(str(key).strip())
            if spec is None:
                raise ValueError(f"未知的性能微调项：{key!r}")
            overrides_out[spec.key] = _coerce_field_value(spec, val)

    out: dict[str, Any] = {
        "profile": profile,
        "overrides": overrides_out,
    }
    if "show_fps_overlay" in payload:
        out["show_fps_overlay"] = bool(payload.get("show_fps_overlay"))
    if "render_tier" in payload and payload.get("render_tier") not in (None, ""):
        raw_tier = str(payload.get("render_tier") or "").strip().lower()
        tier_norm = normalize_render_tier_id(raw_tier, default="")
        if tier_norm not in RENDER_TIER_META_BY_ID:
            raise ValueError(f"未知渲染档位：{raw_tier!r}（仅允许 {', '.join(RENDER_TIER_IDS)}）")
        out["render_tier"] = tier_norm
    if isinstance(payload.get("client_hardware"), Mapping):
        out["client_hardware"] = dict(payload["client_hardware"])
    return out


def apply_server_tuning_hot(
    plan: PerformancePlan,
    *,
    storage: Any = None,
    geo_gateway: Any = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hot-apply backend SQLite PRAGMAs and tile LRU cache limits without restart."""
    applied: dict[str, Any] = {}
    vals = plan.values

    # 1. SQLite cache_size & synchronous PRAGMA on live storage connections
    sqlite_mb = int(vals.get("sqlite_cache_mb", 32))
    sqlite_sync = str(vals.get("sqlite_synchronous", "NORMAL")).upper()
    if sqlite_sync not in ("NORMAL", "FULL"):
        sqlite_sync = "NORMAL"

    if storage is not None:
        for conn_attr in ("_conn", "_cache_conn"):
            conn = getattr(storage, conn_attr, None)
            if conn is None:
                continue
            try:
                lock = getattr(storage, "_lock", None)
                if lock is not None:
                    with lock:
                        conn.execute(f"PRAGMA cache_size = -{sqlite_mb * 1024}")
                        conn.execute(f"PRAGMA synchronous = {sqlite_sync}")
                else:
                    conn.execute(f"PRAGMA cache_size = -{sqlite_mb * 1024}")
                    conn.execute(f"PRAGMA synchronous = {sqlite_sync}")
                applied[f"sqlite_{conn_attr.strip('_')}"] = {
                    "cache_mb": sqlite_mb,
                    "synchronous": sqlite_sync,
                }
            except Exception as exc:
                logger.debug("Hot-apply SQLite PRAGMA skipped on %s: %s", conn_attr, exc)

    # 2. Disk/SQLite tile cache max MB
    tile_mb = int(vals.get("tile_cache_mb", 200))
    if storage is not None and hasattr(storage, "tile_cache_max_mb"):
        try:
            storage.tile_cache_max_mb = tile_mb
            applied["storage_tile_cache_mb"] = tile_mb
        except Exception:
            pass
    if geo_gateway is not None:
        tcache = getattr(geo_gateway, "disk_cache", None) or getattr(geo_gateway, "tile_cache", None)
        if tcache is not None and hasattr(tcache, "set_max_disk_mb"):
            try:
                tcache.set_max_disk_mb(tile_mb)
                applied["disk_tile_cache_mb"] = tcache.max_disk_mb
            except Exception as exc:
                logger.debug("Hot-apply disk_cache.set_max_disk_mb skipped: %s", exc)

    if isinstance(config, dict):
        config["tile_cache_max_mb"] = tile_mb
        config["render_tier"] = plan.render_tier
        config["lite_performance_mode"] = bool(
            plan.resolved_render_tier in ("flat", "text")
            or plan.resolved_profile in ("eco", "compat")
        )
    return applied
