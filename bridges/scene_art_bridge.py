"""Real AI Scene Art Generation, Hybrid AI Map/Floorplan Art Studio, Mask Inpainting,
Companion Life-Photo Auto-Sync and Photo Pin Storage Bridge.

Clean backward-compatible facade composing cohesive submodules under
``bridges/scene_art/`` while re-exporting every public and tested symbol.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from .scene_art.backends import SceneArtBackendsMixin
from .scene_art.common import (  # noqa: F401
    ArtVisionReviewGate,
    DEFAULT_INLINE_PREVIEW_MAX_BYTES,
    DEFAULT_INLINE_PREVIEW_MAX_ENTRIES,
    DEFAULT_INLINE_PREVIEW_QUALITY,
    DEFAULT_INLINE_PREVIEW_THRESHOLD_BYTES,
    Image,
    ImageFilter,
    ImageOps,
    InlinePreviewCache,
    MapCompanionService,
    discover_private_companion_api,
    MAX_BACKDROP_HISTORY,
    MAX_BACKDROP_UPLOAD_BYTES,
    MAX_CUSTOM_NOTE_CHARS,
    MAX_GENERATED_ARTIFACT_BYTES,
    MAX_NEGATIVE_PROMPT_CHARS,
    MAX_PHOTO_UPLOAD_BYTES,
    MAX_PROMPT_OVERRIDE_CHARS,
    MAX_REFERENCE_IMAGES,
    SCENE_ASPECT_RATIO_DIMENSIONS,
    SCENE_PROMPT_LLM_TIMEOUT_S,
    SUPPORTED_PROMPT_MODES,
    SUPPORTED_SCENE_ASPECT_RATIOS,
    _ASCII_LETTER_RE,
    _CJK_RE,
    _FURNITURE_EN,
    _IMAGE_EXTS,
    _INLINE_PREVIEW_CACHE,
    _MARKER_NAME_RE,
    _SAFE_KEY_RE,
    _TERRAIN_PROMPT_HINTS,
    _UNSAFE_MARKUP_RE,
    _build_inline_preview_cache_key,
    _derive_transit_phase,
    _extract_concise_en_appearance,
    _extract_scene_signature_parts,
    _make_inline_preview,
    _make_inline_preview_async,
    _normalize_custom_note,
    _normalize_negative_prompt,
    _normalize_prompt_mode,
    _parse_structured_refine_json,
    _parse_viewbox_dims,
    _quadrant_label,
    _safe_marker_name,
    _sanitize_llm_visual_cues,
    _scene_cache_key,
    _time_bucket,
    _weather_bucket,
    build_scene_signature,
    compose_floorplan_prompt,
    compose_vector_map_prompt,
    composite_masked_edit,
    decode_image_input,
    describe_mask_region,
    format_image_generation_error,
    infer_aspect_ratio_from_size,
    normalize_mask_pair,
    resolve_aspect_ratio_dimensions,
    sanitize_and_strip_exif,
)
from .scene_art.generation import SceneArtGenerationMixin
from .scene_art.media_jobs import SceneArtMediaJobsMixin
from .scene_art.providers import SceneArtProvidersMixin


class SceneArtBridge(SceneArtProvidersMixin, SceneArtBackendsMixin, SceneArtGenerationMixin, SceneArtMediaJobsMixin):
    """Real AI scene art generator, Hybrid AI Map Art Studio, companion photo sync & photo pins."""

    def __init__(
        self,
        service: MapCompanionService,
        *,
        host_api_fn: Callable[[], Any | None] | None = None,
        astrbot_context: Any | None = None,
        companion_bridge: Any | None = None,
        plugin: object | None = None,
        clock_fn: Callable[[], float] | None = None,
        llm_callable: Callable[[str, str], Any] | None = None,
    ) -> None:
        self.service = service
        self._host_api_fn = host_api_fn or discover_private_companion_api
        self._astrbot_context = astrbot_context
        self._companion_bridge = companion_bridge
        self._plugin = plugin
        self._clock_fn = clock_fn or time.time
        self._llm_callable = llm_callable

        self.scene_art_dir = (self.service.data_dir / "scene_art").resolve()
        self.scene_art_dir.mkdir(parents=True, exist_ok=True)
        self.photo_pins_dir = (self.service.data_dir / "photo_pins").resolve()
        self.photo_pins_dir.mkdir(parents=True, exist_ok=True)
        self.service.storage.backfill_legacy_photo_pin_media(self.photo_pins_dir)
        self.map_art_dir = (self.service.data_dir / "map_art").resolve()
        self.map_art_dir.mkdir(parents=True, exist_ok=True)
        self.map_art_history_dir = (self.map_art_dir / "history").resolve()
        self.map_art_history_dir.mkdir(parents=True, exist_ok=True)
        self._art_job_tasks: dict[str, asyncio.Task[Any]] = {}
        self._art_job_keys: dict[str, str] = {}
        self._inflight_scene_art_by_role: dict[str, str] = {}
        self._auto_scene_art_pending_roles: set[str] = set()
        self.art_review_gate = ArtVisionReviewGate(
            config_getter=lambda: self.service.config,
            astrbot_context_getter=self._effective_astrbot_context,
            decision_service_getter=self._resolve_multimodal_decision_service,
            task_model_route_getter=(
                companion_bridge.get_task_model_route
                if companion_bridge is not None and callable(getattr(companion_bridge, "get_task_model_route", None))
                else None
            ),
        )
        if companion_bridge is not None and callable(getattr(companion_bridge, "attach_scene_art_bridge", None)):
            companion_bridge.attach_scene_art_bridge(self)
