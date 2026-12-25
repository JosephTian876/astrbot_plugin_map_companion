"""Real AI Scene Art Generation, Hybrid AI Map/Floorplan Art Studio, Mask Inpainting,
Companion Life-Photo Auto-Sync & Photo Pin Storage Bridge.

Strictly lives in ``bridges/`` (outside ``core/``) so ``core/`` stays 100%
free of host/sibling plugin coupling.

Capabilities:
1. On-demand AI Scene Art Generation (``POST /api/scene/generate-art``):
   - Integrates with ``astrbot_plugin_private_companion`` (``qzone_life_images`` /
     native ``image`` extension) or standalone
     OpenAI-compatible image APIs (Image2 / Imagen / GPT-Image / Flux / Seedream).
   - Disk-caches generated high-res illustrations under ``data/scene_art/``.
2. Hybrid AI Illustrated Floorplan & Vector Atlas Studio:
   - Generates top-down architectural floorplans & pictorial vector maps with
     strict spatial-quadrant prompts (``NO text labels``), permanently cached
     under ``data/map_art/``.
   - Supports Reference-Image Generation (1–3 user refs + optional SVG structure
     reference + adjustable strength ``0.25–0.90``).
   - Supports Interactive Mask Inpainting (``POST /api/world/backdrop/edit``)
     via native mask-edit API OR reference-edit + Pillow Gaussian-feathered
     compositing (guaranteeing 100% pixel preservation in unmasked zones).
   - Supports Custom DIY Backdrop Upload (PNG/JPEG/WebP <= 8 MiB, magic-byte
     verified, SVG/XSS rejected, EXIF stripped) and 8-version History & Revert.
3. Zero-Cost Companion Life-Photo Auto-Sync & Local Photo Pins.
4. Platform-Agnostic Private Chat Scene Sync (``POST /api/scene/sync-chat`` +
   backward-compatible ``/api/scene/sync-qq`` alias).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextvars
import hashlib
import inspect
import io
import json
import os
import re
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

try:
    from PIL import Image, ImageFilter, ImageOps
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

try:
    from ...core.art_review_gate import ArtVisionReviewGate
    from ...core.media_access import MediaTarget
    from ...core.place_requests import PlaceRequest
    from ...core.map_service import (
        MapCompanionService,
        normalize_scene_auto_cooldown,
        normalize_scene_auto_daily_limit,
    )
    from ...core.photo_autonomy import (
        find_duplicate_photo_pin,
        format_photo_pin_caption,
        load_photo_pin_meta_map,
        photo_capture,
        resolve_photo_pin_coords,
    )
    from ...core.proxy_config import get_configured_proxy, http_get_bytes, normalize_bypass_domains, resolve_effective_proxy
    from ...core.sleep_sync import is_companion_sleeping
    from ...core.world_models import DEFAULT_ROLE_ID, IndoorSpace, PlaceNode, SceneSnapshot, World, utc_now_iso
except ImportError:
    from core.art_review_gate import ArtVisionReviewGate
    from core.media_access import MediaTarget
    from core.place_requests import PlaceRequest
    from core.map_service import (
        MapCompanionService,
        normalize_scene_auto_cooldown,
        normalize_scene_auto_daily_limit,
    )
    from core.photo_autonomy import (
        find_duplicate_photo_pin,
        format_photo_pin_caption,
        load_photo_pin_meta_map,
        photo_capture,
        resolve_photo_pin_coords,
    )
    from core.proxy_config import get_configured_proxy, http_get_bytes, normalize_bypass_domains, resolve_effective_proxy
    from core.sleep_sync import is_companion_sleeping
    from core.world_models import DEFAULT_ROLE_ID, IndoorSpace, PlaceNode, SceneSnapshot, World, utc_now_iso

from ..avatar_bridge import detect_avatar_image_format, sanitize_role_slug, validate_avatar_filename
from ..companion_bridge import (
    PLUGIN_ID,
    discover_private_companion_api,
    invoke_external_album_image_registration,
)

MAX_PHOTO_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_BACKDROP_UPLOAD_BYTES = MAX_PHOTO_UPLOAD_BYTES
MAX_GENERATED_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_BACKDROP_HISTORY = 8
MAX_REFERENCE_IMAGES = 3
SUPPORTED_REFERENCE_MIME_TYPES: tuple[str, ...] = ("image/png", "image/jpeg", "image/webp")
_CEP_V2_ERROR_GUIDANCE_ZH: dict[str, str] = {
    "backend_result_unconfirmed": "生图服务暂时未返回确认结果，请稍后重试或检查陪伴插件中的生图线路状态。",
    "backend_rate_limited": "生图服务当前触发频率限制，请稍等片刻后再试，或在陪伴插件中配置备用生图线路。",
    "native_endpoint_rejected": "生图接口拒绝了本次请求，请检查陪伴插件的生图接口密钥、余额或模型配置。",
    "native_endpoints_rejected": "已配置的生图线路均未能受理本次请求，请检查陪伴插件中的生图线路配置与服务状态。",
    "image_generation_timeout": "生图等待时间较长已超时，请稍后重试或切换到响应更快的生图线路。",
    "artifact_read_failed": "画作已生成但读取结果失败，请稍后重试或检查陪伴插件的图库读取授权。",
    "gateway_unavailable": "生图服务网关暂时不可用，请稍后重试或检查备用生图线路。",
    "connect_error": "无法连接到生图服务，请检查网络连接、代理设置或生图接口地址。",
    "image_backend_unavailable": "当前未检测到可用的生图后端，请先在陪伴插件或插件设置中启用生图服务。",
}


def format_image_generation_error(subject: str, reason: str = "") -> str:
    """Translate known CEP v2 / image-backend error codes into helpful Chinese user guidance."""
    clean_subject = str(subject or "场景画作绘制").strip() or "场景画作绘制"
    clean_reason = str(reason or "").strip()
    guide = _CEP_V2_ERROR_GUIDANCE_ZH.get(clean_reason)
    if guide:
        return f"{clean_subject}未能完成：{guide}"
    if clean_reason:
        return f"{clean_subject}未能完成（{clean_reason}），请稍后重试或检查陪伴生图配置。"
    return f"{clean_subject}未能完成，请稍后重试或检查陪伴生图配置。"
_IMAGE_TASK_RECEIPT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "mc_image_task_receipt",
    default=None,
)
MAX_CUSTOM_NOTE_CHARS = 500
MAX_PROMPT_OVERRIDE_CHARS = 2200
MAX_NEGATIVE_PROMPT_CHARS = 1200
SCENE_PROMPT_LLM_TIMEOUT_S = 90.0
SUPPORTED_SCENE_ASPECT_RATIOS: tuple[str, ...] = ("16:9", "3:2", "4:3", "1:1", "3:4")
SCENE_ASPECT_RATIO_DIMENSIONS: dict[str, tuple[int, int]] = {
    "16:9": (1344, 768),
    "3:2": (1216, 832),
    "4:3": (1152, 896),
    "1:1": (1024, 1024),
    "3:4": (896, 1152),
}


def resolve_aspect_ratio_dimensions(aspect_ratio: str) -> tuple[str, int, int]:
    """Normalize scene aspect ratio to canonical tag and exact 64px-aligned 1MP (width, height)."""
    clean = str(aspect_ratio or "").strip()
    if clean not in SCENE_ASPECT_RATIO_DIMENSIONS:
        clean = "16:9"
    w, h = SCENE_ASPECT_RATIO_DIMENSIONS[clean]
    return clean, w, h


def infer_aspect_ratio_from_size(width: int, height: int) -> str:
    """Infer nearest supported aspect ratio label from image pixel dimensions."""
    if not width or not height or width <= 0 or height <= 0:
        return ""
    target = width / height
    best_key = "16:9"
    best_err = float("inf")
    for key, (rw, rh) in SCENE_ASPECT_RATIO_DIMENSIONS.items():
        err = abs(target - (rw / rh))
        if err < best_err:
            best_err = err
            best_key = key
    return best_key
SUPPORTED_PROMPT_MODES: tuple[str, ...] = ("blend_scene", "custom_priority")
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{4,96}$")
_MARKER_NAME_RE = re.compile(r"^[0-9a-f]{64}\.(?:png|jpg|webp|gif|bin)$")
_UNSAFE_MARKUP_RE = re.compile(rb"<\s*(?:svg|html|script|!doctype|\?xml)\b", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]{2,}")
# lexicon-guard: allow(safety_nsfw_curated_model_guardrail)
_NSFW_TAG_RE = re.compile(
    r"(?:\b(?:nsfw|explicit|rating\s*:\s*(?:explicit|questionable)|nude|naked|nipples|pussy|penis|"
    r"sex|hentai|ecchi|uncensored|lewd|topless|lingerie|erotic|r-?18)\b|色情|裸体|裸露|露点|无遮挡|涩图|成人向|情色)",
    re.IGNORECASE,
)


def _normalize_prompt_mode(raw: Any) -> str:
    val = str(raw or "blend_scene").strip().lower()
    return val if val in SUPPORTED_PROMPT_MODES else "blend_scene"


def _normalize_negative_prompt(text: Any, *, max_chars: int = MAX_NEGATIVE_PROMPT_CHARS) -> str:
    raw = str(text or "")
    cleaned = re.sub(r"[\r\n\t]+", " ", raw)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned[:max_chars]


def _extract_concise_en_appearance(raw_hint: Any, *, max_chars: int = 200) -> str:
    """Extract ONLY concise English visual appearance tags (never dump a long Chinese bio!)."""
    text = str(raw_hint or "").strip()
    if not text:
        return ""
    tokens = re.split(r"[,，;；\n。|]+", text)
    picked: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        part = tok.strip()
        if not part:
            continue
        # Strip parenthetical CJK notes inside mixed tags
        part = re.sub(r"[（(][^()（）]*[\u3400-\u9fff][^()（）]*[)）]", "", part).strip()
        if not part or _CJK_RE.search(part):
            continue
        if not _ASCII_LETTER_RE.search(part):
            continue
        key = part.lower()
        if key not in seen:
            seen.add(key)
            picked.append(part)
    return ", ".join(picked)[:max_chars].strip(" ,;")


def _normalize_custom_note(text: Any, *, max_chars: int = MAX_CUSTOM_NOTE_CHARS) -> str:
    raw = str(text or "")
    cleaned = re.sub(r"[\r\n\t]+", " ", raw)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned[:max_chars]


def _parse_structured_refine_json(raw: Any) -> dict[str, Any] | None:
    """Parse Strict JSON refine output ``{prompt_en, overrides_weather, overrides_lighting, overrides_framing, refused}``."""
    text = str(raw or "").strip()
    if not text:
        return None
    text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
    except Exception:
        return None
    if not isinstance(parsed, Mapping):
        return None
    if not any(k in parsed for k in ("prompt_en", "refused", "overrides_weather", "overrides_lighting", "overrides_framing")):
        return None
    return {
        "prompt_en": str(parsed.get("prompt_en") or "").strip(),
        "overrides_weather": bool(parsed.get("overrides_weather", False)),
        "overrides_lighting": bool(parsed.get("overrides_lighting", False)),
        "overrides_framing": bool(parsed.get("overrides_framing", False)),
        "refused": bool(parsed.get("refused", False)),
    }


def _sanitize_llm_visual_cues(raw: Any, *, max_chars: int = 460) -> str:
    """Clean LLM output into pure comma-separated visual cues without regex refusal/prefix tables."""
    structured = _parse_structured_refine_json(raw)
    if structured is not None:
        if structured["refused"]:
            return ""
        text = structured["prompt_en"]
    else:
        text = str(raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    lines = [ln.strip().lstrip("-*•·0123456789.) ").strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    cleaned_lines = []
    for ln in lines:
        stripped = re.sub(r"^(?:prompt|output|result)\s*:\s*", "", ln, flags=re.IGNORECASE).strip('"\'“”` ')
        if stripped:
            cleaned_lines.append(stripped)
    if not cleaned_lines:
        return ""
    merged = ", ".join(cleaned_lines)
    merged = re.sub(r"\s*,\s*,+\s*", ", ", merged)
    merged = re.sub(r"\s{2,}", " ", merged).strip(" ,;.")
    if len(merged) < 3:
        return ""
    return merged[:max_chars]
_IMAGE_EXTS: tuple[tuple[str, str], ...] = (
    ("png", "image/png"),
    ("jpg", "image/jpeg"),
    ("webp", "image/webp"),
)

_FURNITURE_EN: dict[str, str] = {
    "sofa": "cozy fabric sofa",
    "bed": "comfortable bed with soft bedding",
    "desk": "wooden study desk with chair",
    "bookshelf": "tall wooden bookshelf",
    "dining_table": "wooden dining table with chairs",
    "kitchen_counter": "kitchen counter with sink and stove",
    "armchair": "reading armchair",
    "plant": "potted indoor greenery plant",
    "rug": "woven area rug",
    "piano": "upright acoustic piano",
    "easel": "wooden painting easel",
    "tea_table": "low wooden tea table with cushions",
    "alchemy_desk": "arcane alchemy workbench with glass vials",
    "telescope": "brass astronomical telescope",
    "lamp": "warm floor lamp",
    "window": "wide sunlit window",
}

_TERRAIN_PROMPT_HINTS: dict[str, str] = {
    "coastal": "sunlit coastal harbor bay with turquoise shoreline, gentle waves, sandy promenade and warm seaside district",
    "courtyard": "serene traditional East Asian water-town with stone canals, willow trees, bamboo groves and tiled courtyards",
    "urban": "refined modern riverside city blocks with tree-lined avenues, parks, bridges and art districts",
    "campus": "bright university campus town with tree-lined walkways, sports field, gardens and cozy cafe street",
    "fantasy": "floating celestial islands above soft clouds with stone bridges, glowing starlight paths and ancient gardens",
    "atelier": "pastoral hilltop town with winding garden paths, cypress trees, stone plazas and art studios",
}


def _weather_bucket(code: str) -> str:
    c = str(code or "clear").strip().lower()
    if "snow" in c:
        return "snow"
    if "storm" in c or "thunder" in c:
        return "storm"
    if "rain" in c or "drizzle" in c:
        return "rain"
    if "fog" in c or "mist" in c:
        return "fog"
    if "cloud" in c or "overcast" in c:
        return "cloudy"
    return "clear"


def _time_bucket(solar_phase: str) -> str:
    s = str(solar_phase or "afternoon").strip().lower()
    if s in ("dawn", "morning"):
        return "morning"
    if s in ("dusk", "blue_hour"):
        return "dusk"
    if s == "night":
        return "night"
    return "afternoon"


def _derive_transit_phase(transit: Mapping[str, Any] | None) -> str:
    if not isinstance(transit, Mapping):
        return ""
    explicit = str(transit.get("transit_phase") or "").strip().lower()
    if explicit in ("boarding", "cruise", "landing", "en_route"):
        return explicit
    mode = str(transit.get("mode") or "walk").strip().lower()
    if mode == "flight":
        try:
            prog = float(transit.get("progress", 0.0) or 0.0)
        except Exception:
            prog = 0.5
        if prog < 0.12:
            return "boarding"
        if prog > 0.88:
            return "landing"
        return "cruise"
    return "en_route"


def _extract_scene_signature_parts(snapshot: SceneSnapshot | Mapping[str, Any]) -> dict[str, str]:
    """Extract canonical ``(place_id, room_id, mood_label, time_period, transit_bucket)`` parts from snapshot."""
    if isinstance(snapshot, SceneSnapshot):
        world_id = str(snapshot.world_id or "")
        role_id = str(snapshot.role_id or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        place_id = str(snapshot.place_id or "").strip()
        room_id = str(snapshot.room_id or "").strip()
        live_mood = snapshot.live_mood if isinstance(snapshot.live_mood, Mapping) else {}
        mood_label = str(live_mood.get("mood_label") or snapshot.mood_label or snapshot.mood or "").strip()
        solar = str(snapshot.solar_phase or "afternoon").strip()
        weather_code = str((snapshot.weather or {}).get("code") or "clear").strip()
        indoor_or_outdoor = str(snapshot.indoor_or_outdoor or "").strip().lower()
        status = str(snapshot.status or "staying").strip().lower()
        transit = snapshot.transit if isinstance(snapshot.transit, Mapping) else None
    else:
        world_id = str(snapshot.get("world_id") or "")
        role_id = str(snapshot.get("role_id") or DEFAULT_ROLE_ID).strip() or DEFAULT_ROLE_ID
        place_id = str(snapshot.get("place_id") or "").strip()
        room_id = str(snapshot.get("room_id") or "").strip()
        live_mood = snapshot.get("live_mood") if isinstance(snapshot.get("live_mood"), Mapping) else {}
        mood_label = str(
            live_mood.get("mood_label")
            or snapshot.get("mood_label")
            or snapshot.get("mood")
            or ""
        ).strip()
        solar = str(snapshot.get("solar_phase") or "afternoon").strip()
        weather_code = str(((snapshot.get("weather") or {}).get("code")) or "clear").strip()
        indoor_or_outdoor = str(snapshot.get("indoor_or_outdoor") or "").strip().lower()
        status = str(snapshot.get("status") or "staying").strip().lower()
        transit = snapshot.get("transit") if isinstance(snapshot.get("transit"), Mapping) else None

    time_period = _time_bucket(solar)
    transit_mode = ""
    to_place_id = ""
    transit_phase = ""
    transit_bucket = ""
    if status == "commuting" and isinstance(transit, Mapping):
        transit_mode = str(transit.get("mode") or "walk").strip().lower()
        to_place_id = str(transit.get("to_place_id") or "").strip()
        transit_phase = _derive_transit_phase(transit)
        transit_bucket = f"transit:{transit_mode}:{transit_phase}:{to_place_id}"
        signature = f"{place_id}|{room_id}|{mood_label}|{time_period}|{transit_bucket}"
    else:
        signature = f"{place_id}|{room_id}|{mood_label}|{time_period}"
    return {
        "world_id": world_id,
        "role_id": role_id,
        "place_id": place_id,
        "room_id": room_id,
        "mood_label": mood_label,
        "solar_phase": solar,
        "time_period": time_period,
        "weather_code": weather_code,
        "indoor_or_outdoor": indoor_or_outdoor,
        "status": status,
        "transit_mode": transit_mode,
        "to_place_id": to_place_id,
        "transit_phase": transit_phase,
        "transit_bucket": transit_bucket,
        "signature": signature,
    }


def build_scene_signature(snapshot: SceneSnapshot | Mapping[str, Any]) -> str:
    """Return canonical scene signature (transit-aware when commuting)."""
    return _extract_scene_signature_parts(snapshot)["signature"]


def _scene_cache_key(
    role_id: str,
    place_id: str,
    solar_phase: str,
    weather_code: str,
    *,
    room_id: str = "",
    mood_label: str = "",
    transit_bucket: str = "",
    indoor_or_outdoor: str = "",
) -> str:
    tb = str(transit_bucket or "").strip()
    is_indoor = str(indoor_or_outdoor or "").strip().lower() == "indoor" and not tb
    weather_part = "indoor" if is_indoor else _weather_bucket(weather_code)
    if tb:
        raw = (
            f"{role_id}|{place_id}|{str(room_id or '').strip()}|"
            f"{str(mood_label or '').strip()}|{_time_bucket(solar_phase)}|{weather_part}|{tb}"
        )
    else:
        raw = (
            f"{role_id}|{place_id}|{str(room_id or '').strip()}|"
            f"{str(mood_label or '').strip()}|{_time_bucket(solar_phase)}|{weather_part}"
        )
    digest = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:20]
    return f"sc_{sanitize_role_slug(role_id)[:16]}_{digest}"


def _quadrant_label(nx: float, ny: float) -> str:
    """Convert normalized [0..1, 0..1] coordinates into spatial quadrant phrasing."""
    horiz = "left" if nx < 0.36 else ("right" if nx > 0.64 else "center")
    vert = "top" if ny < 0.36 else ("bottom" if ny > 0.64 else "middle")
    if vert == "middle" and horiz == "center":
        return "center"
    if vert == "middle":
        return f"middle-{horiz}"
    if horiz == "center":
        return f"{vert}-center"
    return f"{vert}-{horiz}"


DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES = 550 * 1024
DEFAULT_INLINE_PREVIEW_QUALITY = 86
DEFAULT_INLINE_PREVIEW_MAX_ENTRIES = 64
DEFAULT_INLINE_PREVIEW_MAX_BYTES = 16 * 1024 * 1024


class InlinePreviewCache:
    """Thread-safe bounded LRU cache for transcoded inline preview bytes.

    Enforces both an entry-count cap and a total-byte cap so RAM usage remains
    strictly bounded under heavy scene-art / photo-wall traffic.
    """

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_INLINE_PREVIEW_MAX_ENTRIES,
        max_bytes: int = DEFAULT_INLINE_PREVIEW_MAX_BYTES,
    ) -> None:
        self.max_entries = max(0, int(max_entries))
        self.max_bytes = max(0, int(max_bytes))
        self._lock = threading.RLock()
        self._entries: OrderedDict[tuple[str, str, int, int], tuple[bytes, str]] = OrderedDict()
        self._total_bytes = 0
        self._hits = 0
        self._misses = 0

    def get(self, key: tuple[str, str, int, int]) -> tuple[bytes, str] | None:
        with self._lock:
            hit = self._entries.get(key)
            if hit is not None:
                self._entries.move_to_end(key)
                self._hits += 1
                return hit
            self._misses += 1
            return None

    def put(self, key: tuple[str, str, int, int], value: tuple[bytes, str]) -> None:
        payload_size = len(value[0])
        if self.max_entries <= 0 or self.max_bytes <= 0 or payload_size > self.max_bytes:
            return
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                self._total_bytes = max(0, self._total_bytes - len(existing[0]))
                self._entries[key] = value
                self._entries.move_to_end(key)
            else:
                self._entries[key] = value
            self._total_bytes += payload_size
            while len(self._entries) > self.max_entries or self._total_bytes > self.max_bytes:
                _evicted_key, evicted_val = self._entries.popitem(last=False)
                self._total_bytes = max(0, self._total_bytes - len(evicted_val[0]))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "total_bytes": self._total_bytes,
                "max_entries": self.max_entries,
                "max_bytes": self.max_bytes,
                "hits": self._hits,
                "misses": self._misses,
            }


_INLINE_PREVIEW_CACHE = InlinePreviewCache()


def _build_inline_preview_cache_key(
    data: bytes,
    *,
    max_dim: int = 1280,
    quality: int = DEFAULT_INLINE_PREVIEW_QUALITY,
    cache_key: str | None = None,
    etag: str | None = None,
) -> tuple[str, str, int, int]:
    eff_max_dim = max(1, int(max_dim))
    eff_quality = max(1, min(95, int(quality)))
    ck = str(cache_key or "").strip()
    et = str(etag or "").strip()
    if ck and et:
        return (ck, et, eff_max_dim, eff_quality)
    digest = hashlib.blake2b(data, digest_size=16).hexdigest()
    return (ck or f"bytes:{len(data)}", f"{digest}:{len(data)}", eff_max_dim, eff_quality)


def _make_inline_preview(
    data: bytes,
    mime_type: str,
    *,
    max_dim: int = 1280,
    quality: int = DEFAULT_INLINE_PREVIEW_QUALITY,
    cache_key: str | None = None,
    etag: str | None = None,
    cache: InlinePreviewCache | None = None,
) -> tuple[bytes, str]:
    if len(data) <= DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES or Image is None:
        return data, mime_type
    preview_cache = cache if cache is not None else _INLINE_PREVIEW_CACHE
    lru_key = _build_inline_preview_cache_key(
        data,
        max_dim=max_dim,
        quality=quality,
        cache_key=cache_key,
        etag=etag,
    )
    cached = preview_cache.get(lru_key)
    if cached is not None:
        return cached
    eff_max_dim, eff_quality = lru_key[2], lru_key[3]
    try:
        with Image.open(io.BytesIO(data)) as img:
            if ImageOps is not None:
                img = ImageOps.exif_transpose(img)
            img.thumbnail((eff_max_dim, eff_max_dim))
            out = io.BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=eff_quality, optimize=True)
            result = (out.getvalue(), "image/jpeg")
            preview_cache.put(lru_key, result)
            return result
    except Exception:
        return data, mime_type


async def _make_inline_preview_async(
    data: bytes,
    mime_type: str,
    *,
    max_dim: int = 1280,
    quality: int = DEFAULT_INLINE_PREVIEW_QUALITY,
    cache_key: str | None = None,
    etag: str | None = None,
    cache: InlinePreviewCache | None = None,
) -> tuple[bytes, str]:
    """Non-blocking variant of :func:`_make_inline_preview` for async routes/bridges."""
    if len(data) <= DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES or Image is None:
        return data, mime_type
    preview_cache = cache if cache is not None else _INLINE_PREVIEW_CACHE
    if cache_key and etag:
        lru_key = _build_inline_preview_cache_key(
            data,
            max_dim=max_dim,
            quality=quality,
            cache_key=cache_key,
            etag=etag,
        )
        cached = preview_cache.get(lru_key)
        if cached is not None:
            return cached
    return await asyncio.to_thread(
        _make_inline_preview,
        data,
        mime_type,
        max_dim=max_dim,
        quality=quality,
        cache_key=cache_key,
        etag=etag,
        cache=preview_cache,
    )


def _safe_marker_name(value: Any) -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) > 96:
            return ""
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            return ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        return ""
    return text if _MARKER_NAME_RE.fullmatch(text) else ""


def decode_image_input(
    *,
    raw_bytes: bytes | None = None,
    base64_str: str | None = None,
    data_url: str | None = None,
    filename: str | None = None,
    max_bytes: int = MAX_PHOTO_UPLOAD_BYTES,
) -> bytes:
    """Decode image bytes from raw bytes, base64 string, or data URL with strict size guard."""
    if filename:
        validate_avatar_filename(filename)
    if raw_bytes is not None:
        payload = bytes(raw_bytes)
        if not payload or len(payload) > max_bytes:
            raise ValueError("图片为空或超过 8 MB 大小上限，请压缩后再试。")
        return payload

    raw_b64 = ""
    if data_url:
        text = str(data_url).strip()
        if "," not in text or ";base64," not in text.lower():
            raise ValueError("图片数据格式无效，仅支持 PNG / JPEG / WebP 图片。")
        header = text.split(",", 1)[0].lower()
        if "svg" in header or "html" in header or "javascript" in header:
            raise ValueError("出于安全限制，不支持上传 SVG 或脚本类图片，请选择 PNG / JPEG / WebP。")
        raw_b64 = text.split(",", 1)[1].strip()
    elif base64_str:
        raw_b64 = str(base64_str).strip()

    if not raw_b64:
        raise ValueError("未收到图片内容，请重新选择图片。")
    max_b64 = ((max_bytes + 2) // 3) * 4 + 2048
    if len(raw_b64) > max_b64:
        raise ValueError("图片超过 8 MB 大小上限，请压缩后再上传。")
    try:
        payload = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("图片数据解码失败，请重新选择图片。") from exc
    if not payload or len(payload) > max_bytes:
        limit_mb = max(1, max_bytes // (1024 * 1024))
        raise ValueError(f"图片为空或超过 {limit_mb} MB 大小上限。")
    return payload


def _strip_jpeg_metadata_pure_python(data: bytes) -> bytes:
    """Pure-Python JPEG metadata stripper removing APP1 (EXIF/XMP), APP13 (IPTC) & COM segments."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            out.extend(data[i:])
            break
        # Skip fill 0xFF bytes
        j = i
        while j < n and data[j] == 0xFF:
            j += 1
        if j >= n:
            break
        marker = data[j]
        # EOI or standalone markers (RST0..RST7, TEM, SOI)
        if marker == 0xD9:
            out.extend(b"\xff\xd9")
            break
        if marker in (0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8):
            out.extend(bytes((0xFF, marker)))
            i = j + 1
            continue
        # Start of Scan (SOS) — copy SOS header + compressed entropy stream through EOI verbatim
        if marker == 0xDA:
            out.extend(data[i:])
            break
        if j + 2 >= n:
            break
        seg_len = (data[j + 1] << 8) | data[j + 2]
        if seg_len < 2 or j + 1 + seg_len > n:
            # Malformed segment length; preserve rest safely
            out.extend(data[i:])
            break
        seg_end = j + 1 + seg_len
        # Strip APP1 (0xE1 EXIF/XMP), APP2 ICC/FPXR kept unless APP1/APP12/APP13/APP14/COM:
        # Specifically drop APP1 (EXIF/XMP), APP13 (IPTC/Photoshop), and COM (0xFE) comments.
        if marker not in (0xE1, 0xED, 0xFE):
            out.extend(b"\xff")
            out.append(marker)
            out.extend(data[j + 1 : seg_end])
        i = seg_end
    return bytes(out) if len(out) >= 4 else data


def _strip_png_metadata_pure_python(data: bytes) -> bytes:
    """Pure-Python PNG metadata stripper removing eXIf, tEXt, zTXt, iTXt, and tIME chunks."""
    sig = b"\x89PNG\r\n\x1a\n"
    if len(data) < 24 or not data.startswith(sig):
        return data
    drop_types = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}
    out = bytearray(sig)
    i = 8
    n = len(data)
    while i + 12 <= n:
        length = int.from_bytes(data[i : i + 4], "big")
        ctype = data[i + 4 : i + 8]
        chunk_end = i + 12 + length
        if chunk_end > n:
            return data
        if ctype not in drop_types:
            out.extend(data[i:chunk_end])
        i = chunk_end
        if ctype == b"IEND":
            break
    return bytes(out) if len(out) >= 24 else data


def sanitize_and_strip_exif(
    payload: bytes,
    *,
    filename: str | None = None,
    max_bytes: int = MAX_PHOTO_UPLOAD_BYTES,
) -> tuple[bytes, str, str]:
    """Validate magic bytes, reject SVG/HTML/XSS payloads, normalize orientation & strip EXIF."""
    if filename:
        validate_avatar_filename(filename)
    if not payload or len(payload) > max_bytes:
        limit_mb = max(1, max_bytes // (1024 * 1024))
        raise ValueError(f"图片为空或超过 {limit_mb} MB 大小上限。")
    head = payload[:512].lstrip()
    if _UNSAFE_MARKUP_RE.search(head):
        raise ValueError("出于安全限制，不支持 SVG / HTML / XML 等含脚本风险的文件。")
    detected = detect_avatar_image_format(payload)
    if detected is None:
        raise ValueError("仅支持 PNG、JPEG 或 WebP 格式图片（已校验文件头魔数）。")
    mime, ext = detected

    if Image is None:
        if ext == "jpg":
            return _strip_jpeg_metadata_pure_python(payload), mime, ext
        if ext == "png":
            return _strip_png_metadata_pure_python(payload), mime, ext
        return payload, mime, ext

    try:
        with Image.open(io.BytesIO(payload)) as img:
            img.load()
            if ImageOps is not None:
                img = ImageOps.exif_transpose(img)
            # Rebuild a clean image without EXIF / ICC / text chunks
            out = io.BytesIO()
            if ext == "jpg":
                clean = img.convert("RGB")
                clean.save(out, format="JPEG", quality=92, optimize=True)
                return out.getvalue(), "image/jpeg", "jpg"
            if ext == "webp":
                clean = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                clean.save(out, format="WEBP", quality=90, method=4)
                return out.getvalue(), "image/webp", "webp"
            clean = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            clean.save(out, format="PNG", optimize=True)
            return out.getvalue(), "image/png", "png"
    except Exception as exc:
        raise ValueError(f"图片文件已损坏或无法解析：{exc}") from exc


def describe_mask_region(mask_bytes: bytes) -> str:
    """Describe the white painted mask region spatially for reference-edit prompts."""
    if Image is None:
        return "the marked region"
    try:
        with Image.open(io.BytesIO(mask_bytes)) as raw_mask:
            gray = raw_mask.convert("L")
            w, h = gray.size
            if w <= 0 or h <= 0:
                return "the marked region"
            binary = gray.point(lambda p: 255 if p >= 128 else 0)
            bbox = binary.getbbox()
            if bbox is None:
                return "the marked region"
            x0, y0, x1, y1 = bbox
            cx = (x0 + x1) / (2.0 * w)
            cy = (y0 + y1) / (2.0 * h)
            quad = _quadrant_label(cx, cy)
            area_pct = int(round(((x1 - x0) * (y1 - y0)) / max(1.0, float(w * h)) * 100.0))
            return f"the {quad} area (roughly {max(1, min(100, area_pct))}% of the canvas)"
    except Exception:
        return "the marked region"


def _binary_selection(raw, size):
    """Use the visible white region. Transparent white cannot authorize an edit."""
    rgba = raw.convert("RGBA")
    gray = rgba.convert("L")
    mask = Image.composite(gray, Image.new("L", gray.size), rgba.getchannel("A"))
    if mask.size != size:
        mask = mask.resize(size, resample=getattr(Image, "Resampling", Image).NEAREST)
    selected = mask.point(lambda pixel: 255 if pixel >= 128 else 0)
    if selected.getbbox() is None:
        raise ValueError("蒙版没有有效选区，请先涂抹要修改的区域。")
    return selected


def composite_masked_edit(
    base_bytes: bytes,
    edited_bytes: bytes,
    mask_bytes: bytes,
    *,
    feather_px: int = 10,
) -> bytes:
    """Blend ``edited_bytes`` into ``base_bytes`` ONLY inside the white mask region.

    Uses a feathered boundary inside the painted mask while keeping pixels outside
    the painted mask strictly identical to ``base_bytes`` (100% pixel-preserved
    unmasked regions).
    """
    if Image is None:
        raise ValueError("缺少图片处理组件，无法验证选区。原图已保留。")
    with Image.open(io.BytesIO(base_bytes)) as base_raw, Image.open(
        io.BytesIO(edited_bytes)
    ) as edited_raw, Image.open(io.BytesIO(mask_bytes)) as mask_raw:
        if ImageOps is not None:
            base_raw = ImageOps.exif_transpose(base_raw)
            edited_raw = ImageOps.exif_transpose(edited_raw)
        mode = "RGBA" if "A" in base_raw.getbands() or "transparency" in base_raw.info else "RGB"
        base_img = base_raw.convert(mode)
        target_size = base_img.size
        edited_img = edited_raw.convert(mode)
        if edited_img.size != target_size:
            resample = getattr(Image, "Resampling", Image).LANCZOS
            edited_img = edited_img.resize(target_size, resample=resample)

        raw_binary = _binary_selection(mask_raw, target_size)
        eff_feather = 0 if min(target_size) < 32 else min(int(feather_px), max(1, min(target_size) // 24))
        if eff_feather > 0 and ImageFilter is not None:
            blurred = raw_binary.filter(ImageFilter.GaussianBlur(radius=eff_feather))
            alpha_mask = Image.composite(blurred, Image.new("L", target_size), raw_binary)
        else:
            alpha_mask = raw_binary

        blended = Image.composite(edited_img, base_img, alpha_mask)
        out = io.BytesIO()
        blended.save(out, format="PNG", optimize=True)
        return out.getvalue()


def normalize_mask_pair(base_bytes: bytes, mask_bytes: bytes) -> tuple[bytes, bytes, tuple[int, int]]:
    """Decode once to the original oriented pixels and a binary, matching-size selection."""
    if Image is None:
        raise ValueError("缺少图片处理组件，无法验证选区。原图已保留。")
    for raw in (base_bytes, mask_bytes):
        if len(raw) > MAX_PHOTO_UPLOAD_BYTES or not detect_avatar_image_format(raw):
            raise ValueError("原图或蒙版文件过大或格式无效。")
    try:
        with Image.open(io.BytesIO(base_bytes)) as base_raw, Image.open(io.BytesIO(mask_bytes)) as mask_raw:
            if ImageOps is not None:
                base_raw = ImageOps.exif_transpose(base_raw)
                mask_raw = ImageOps.exif_transpose(mask_raw)
            mode = "RGBA" if "A" in base_raw.getbands() or "transparency" in base_raw.info else "RGB"
            base = base_raw.convert(mode)
            base.info.clear()
            mask = _binary_selection(mask_raw, base.size)
            b_out, m_out = io.BytesIO(), io.BytesIO()
            base.save(b_out, format="PNG")
            mask.save(m_out, format="PNG")
            if max(b_out.tell(), m_out.tell()) > MAX_PHOTO_UPLOAD_BYTES:
                raise ValueError("转换后的原图或蒙版超过 8 MB，请缩小图片。")
            return b_out.getvalue(), m_out.getvalue(), base.size
    except OSError as exc:
        raise ValueError("无法读取原图或蒙版，请检查文件。") from exc


def _parse_viewbox_dims(viewbox: Any) -> tuple[float, float]:
    """Parse SVG viewBox whether stored as '0 0 640 440' string or [0, 0, 640, 440] sequence."""
    if isinstance(viewbox, str):
        parts = viewbox.strip().split()
    elif isinstance(viewbox, (list, tuple)):
        parts = list(viewbox)
    else:
        parts = []
    try:
        vb_w = max(100.0, float(parts[2])) if len(parts) >= 4 else 640.0
        vb_h = max(100.0, float(parts[3])) if len(parts) >= 4 else 440.0
        return vb_w, vb_h
    except (TypeError, ValueError):
        return 640.0, 440.0


def format_world_canon_art_cues(world_canon: Mapping[str, Any] | None) -> tuple[str, str]:
    """Return ``(positive_cues, negative_constraints)`` derived declaratively from ``WorldCanon``."""
    if not isinstance(world_canon, Mapping):
        return "", "NO unowned pets, NO stray cats or dogs"
    era = str(world_canon.get("era") or "").strip().lower()
    genre = str(world_canon.get("setting_genre") or "").strip().lower()
    pets_raw = world_canon.get("pets") if world_canon.get("pets") is not None else world_canon.get("household_pets")
    pets = [p for p in (pets_raw or []) if isinstance(p, Mapping)] if isinstance(pets_raw, list) else []
    forbid = [str(x).strip() for x in (world_canon.get("forbid_visual_elements") or []) if str(x or "").strip()]
    constraints = [str(x).strip() for x in (world_canon.get("constraints") or []) if str(x or "").strip()]

    pos_parts: list[str] = []
    neg_parts: list[str] = []
    era_cues = {
        "ancient": "historically consistent ancient/traditional architecture and props",
        "historical": "period-accurate classical/historical interior details",
        "fantasy": "cohesive arcane/fantasy setting consistency",
        "futuristic": "cohesive sci-fi/futuristic architectural design",
    }
    if era in era_cues:
        pos_parts.append(era_cues[era])
    elif genre in ("scifi", "fantasy", "ancient", "historical"):
        pos_parts.append(era_cues.get("futuristic" if genre == "scifi" else genre, ""))

    if era in ("ancient", "historical"):
        neg_parts.append("NO modern electronics, NO modern smartphones, NO modern round wall clocks")
    elif era == "fantasy":
        neg_parts.append("NO anachronistic modern smartphones or office electronics")

    if pets:
        pet_descs: list[str] = []
        for p in pets[:3]:
            sp = str(p.get("species") or "pet").strip()
            nm = str(p.get("name") or "").strip()
            pet_descs.append(f"{sp} ({nm})" if nm else sp)
        if pet_descs:
            pos_parts.append(f"declared companion pet present: {', '.join(pet_descs)}")
    else:
        neg_parts.append("NO pets, NO cats, NO dogs, NO stray animals")

    if forbid:
        neg_parts.append("NO " + ", NO ".join(forbid[:6]))
    if constraints:
        pos_parts.append("; ".join(constraints[:4]))

    return ", ".join(p for p in pos_parts if p), ", ".join(n for n in neg_parts if n)


def compose_floorplan_prompt(
    space: IndoorSpace,
    *,
    style_hint: str = "",
    aesthetic_hint: str = "",
    world_canon: Mapping[str, Any] | None = None,
) -> str:
    """Build a strict spatial-grid top-down illustrated floorplan prompt (ZERO text labels)."""
    vb_w, vb_h = _parse_viewbox_dims(space.viewbox)

    room_clauses: list[str] = []
    for room in space.rooms:
        if room.anchor and len(room.anchor) >= 2:
            nx, ny = float(room.anchor[0]), float(room.anchor[1])
        else:
            nx = (float(room.x) + float(room.w) * 0.5) / vb_w
            ny = (float(room.y) + float(room.h) * 0.5) / vb_h
        quad = _quadrant_label(nx, ny)
        furn_labels: list[str] = []
        for f in room.furniture or []:
            ftype = str(f.get("type") or "").strip().lower()
            desc = _FURNITURE_EN.get(ftype)
            if desc and desc not in furn_labels:
                furn_labels.append(desc)
        furn_str = f" furnished with {', '.join(furn_labels[:5])}" if furn_labels else ""
        room_clauses.append(f"{quad}: {room.name} ({room.kind}){furn_str}")

    rooms_desc = "; ".join(room_clauses) if room_clauses else "cozy living room, study, bedroom and balcony"
    style_desc = (style_hint or "").strip() or (aesthetic_hint or "").strip() or (
        "warm editorial architectural watercolor and fine ink illustration, cozy sunlit wood grain, soft ambient shadows"
    )
    eff_canon = dict(world_canon) if isinstance(world_canon, Mapping) else {}
    if getattr(space, "pets", None) and not eff_canon.get("pets"):
        eff_canon["pets"] = list(space.pets)
    canon_pos, canon_neg = format_world_canon_art_cues(eff_canon)
    parts = [
        "Clean architectural top-down 2D illustrated floorplan view, strictly orthographic 90-degree overhead bird's-eye cutaway",
        "NO text labels, NO letters, NO numbers, NO annotations, NO compass text, NO watermarks, NO UI icons",
        canon_neg,
        f"style: {style_desc}",
        canon_pos,
        f"residence: {space.name}" + (f" ({space.subtitle})" if space.subtitle else ""),
        f"spatial room layout: {rooms_desc}",
        "crisp architectural walls with open doorways connecting rooms, cohesive flooring materials, gentle warm window light",
    ]
    return ", ".join(p for p in parts if p)[:1500]


def compose_vector_map_prompt(
    world: World,
    places: Sequence[PlaceNode],
    *,
    style_hint: str = "",
) -> str:
    """Build a strict spatial-grid pictorial watercolor atlas prompt (ZERO text labels)."""
    terrain_key = str((world.vector_map or {}).get("terrain_style") or "coastal").strip().lower()
    terrain_desc = _TERRAIN_PROMPT_HINTS.get(terrain_key, _TERRAIN_PROMPT_HINTS["coastal"])

    pin_clauses: list[str] = []
    for place in list(places)[:10]:
        quad = _quadrant_label(float(place.canvas_x), float(place.canvas_y))
        pin_clauses.append(f"{quad}: {place.name} ({place.kind})")
    landmarks_desc = "; ".join(pin_clauses) if pin_clauses else "cozy harbor town landmarks connected by scenic walkways"

    style_desc = (style_hint or "").strip() or (world.aesthetic_hint or "").strip() or (
        "hand-painted botanical watercolor pictorial atlas map, warm stationery paper texture, crisp ink contours"
    )
    parts = [
        "Clean top-down 2D illustrated pictorial map backdrop",
        "NO text labels, NO letters, NO numbers, NO street names, NO map legend text, NO watermarks, NO UI pins",
        f"style: {style_desc}",
        f"world terrain: {terrain_desc}",
        f"spatial landmark placement: {landmarks_desc}",
        "scenic winding paths and roads gracefully linking all landmark zones, balanced editorial composition",
    ]
    return ", ".join(p for p in parts if p)[:1500]
