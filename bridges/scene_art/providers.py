"""Provider discovery, task routing, LLM note refinement and capability reporting mixin."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import inspect
import io
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import diagnostics
from ..extension_window import ExtensionWindow
from .common import *  # noqa: F401,F403
from .common import (
    ArtVisionReviewGate,
    DEFAULT_ROLE_ID,
    Image,
    ImageFilter,
    ImageOps,
    IndoorSpace,
    MapCompanionService,
    MediaTarget,
    PLUGIN_ID,
    PlaceNode,
    SceneSnapshot,
    SUPPORTED_REFERENCE_MIME_TYPES,
    World,
    _ASCII_LETTER_RE,
    _CJK_RE,
    _FURNITURE_EN,
    _INLINE_PREVIEW_CACHE,
    _IMAGE_EXTS,
    _MARKER_NAME_RE,
    _SAFE_KEY_RE,
    _TERRAIN_PROMPT_HINTS,
    _UNSAFE_MARKUP_RE,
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
    detect_avatar_image_format,
    discover_private_companion_api,
    find_duplicate_photo_pin,
    format_photo_pin_caption,
    get_configured_proxy,
    http_get_bytes,
    invoke_external_album_image_registration,
    is_companion_sleeping,
    load_photo_pin_meta_map,
    normalize_bypass_domains,
    normalize_scene_auto_cooldown,
    normalize_scene_auto_daily_limit,
    resolve_effective_proxy,
    resolve_photo_pin_coords,
    sanitize_role_slug,
    utc_now_iso,
    validate_avatar_filename,
)


class _AstrBotMultimodalDecisionAdapter:
    """Thin bridge adapter converting pure-dict choice specs into AstrBot DecisionChoiceQuestion."""

    def __init__(self, decision_service: Any) -> None:
        self._svc = decision_service

    @property
    def supports_multimodal(self) -> bool | None:
        return getattr(self._svc, "supports_multimodal", None)

    async def ask(
        self,
        questions: Mapping[str, Any],
        state: Any = None,
        *,
        images: Sequence[Any] | None = None,
    ) -> Any:
        adapted: dict[str, Any] = {}
        try:
            from astrbot.core.provider.entities import DecisionChoiceQuestion
        except Exception:
            DecisionChoiceQuestion = None  # type: ignore[assignment]
        for qid, spec in questions.items():
            if (
                DecisionChoiceQuestion is not None
                and isinstance(spec, Mapping)
                and str(spec.get("type") or "choice").strip().lower() == "choice"
                and isinstance(spec.get("criteria"), Mapping)
            ):
                adapted[qid] = DecisionChoiceQuestion(
                    instructions=str(spec.get("instructions") or ""),
                    criteria={str(k): str(v) for k, v in spec["criteria"].items()},
                )
            else:
                adapted[qid] = spec
        return await self._svc.ask(adapted, state=state, images=images)


class SceneArtProvidersMixin:
    def _resolve_laya_decision_port(self) -> Any | None:
        """Resolve optional ``LayaDecisionPort`` from ``companion_bridge``, context, or host API."""
        cb = getattr(self, "_companion_bridge", None)
        if cb is not None:
            getter = getattr(cb, "get_laya_decision_port", None)
            if callable(getter):
                try:
                    port = getter()
                    if port is not None:
                        return port
                except Exception:
                    pass
            for attr in ("laya_decision_port", "decision_port", "decision_service"):
                port = getattr(cb, attr, None)
                if port is not None:
                    return port
        ctx = self._effective_astrbot_context()
        if ctx is not None:
            port = getattr(ctx, "_companion_v2_laya_decision_port", None)
            if port is not None:
                return port
        api = self._host_api_fn()
        if api is not None:
            raw_api = getattr(api, "_api", api)
            for candidate in (api, raw_api):
                for attr in ("laya_decision_port", "decision_port", "decision_service"):
                    port = getattr(candidate, attr, None)
                    if port is not None:
                        return port
                controller = getattr(candidate, "controller", None)
                if controller is not None:
                    for attr in (
                        "laya_decision_port",
                        "decision_port",
                        "decision_service",
                        "decision",
                        "laya_decision_resolver",
                    ):
                        svc = getattr(controller, attr, None)
                        if svc is not None:
                            return svc
        port_mod = sys.modules.get("companion_v2.decision.port")
        if port_mod is not None:
            getter = getattr(port_mod, "get_registered_laya_decision_port", None)
            if callable(getter):
                try:
                    port = getter(ctx) if ctx is not None else getter()
                    if port is not None:
                        return port
                except TypeError:
                    try:
                        port = getter()
                        if port is not None:
                            return port
                    except Exception:
                        pass
                except Exception:
                    pass
        return None

    def _resolve_multimodal_decision_service(self) -> Any | None:
        ctx = self._effective_astrbot_context()
        ctx_decision = getattr(ctx, "decision", None) if ctx is not None else None
        if ctx_decision is not None:
            supports_mm = getattr(ctx_decision, "supports_multimodal", None)
            ask_fn = getattr(ctx_decision, "ask", None)
            has_images_param = False
            if callable(ask_fn):
                try:
                    has_images_param = "images" in inspect.signature(ask_fn).parameters
                except (TypeError, ValueError):
                    has_images_param = False
            if supports_mm is not False and (
                has_images_param or callable(getattr(ctx_decision, "classify_questions", None))
            ):
                if has_images_param and hasattr(ctx_decision, "provider_manager"):
                    return _AstrBotMultimodalDecisionAdapter(ctx_decision)
                return ctx_decision
        port = self._resolve_laya_decision_port()
        if port is not None:
            return port
        return ctx_decision

    # ---------------------------------------------------- Safe Disk Helpers
    def _safe_file(self, base_dir: Path, filename: str) -> Path:
        if ".." in filename or "/" in filename or "\\" in filename or "\x00" in filename:
            raise ValueError("非法图片文件路径")
        base_resolved = base_dir.resolve()
        candidate = (base_resolved / filename).resolve()
        if not candidate.is_relative_to(base_resolved):
            raise ValueError("非法图片文件路径")
        return candidate

    def _find_image_by_key(self, base_dir: Path, key: str) -> tuple[Path, str] | None:
        if not _SAFE_KEY_RE.fullmatch(str(key or "")):
            return None
        base_resolved = base_dir.resolve()
        for ext, mime in _IMAGE_EXTS:
            raw_path = base_resolved / f"{key}.{ext}"
            try:
                if raw_path.is_symlink():
                    continue
                path = self._safe_file(base_resolved, f"{key}.{ext}")
            except (ValueError, OSError):
                continue
            if path.is_file() and not path.is_symlink():
                return path, mime
        return None

    def _scene_file_key(self, parts: Mapping[str, str]) -> str:
        base = _scene_cache_key(
            parts["role_id"], parts["place_id"], parts["solar_phase"], parts["weather_code"],
            room_id=parts["room_id"], mood_label=parts["mood_label"], transit_bucket=parts["transit_bucket"],
            indoor_or_outdoor=parts.get("indoor_or_outdoor", ""),
        )
        owner = self.service.private_owner(parts["role_id"])
        tag = hashlib.sha256(f'{owner}|{parts["world_id"]}'.encode()).hexdigest()[:16]
        return f"{base}_{tag}"

    def _media_kind(self, base_dir: Path) -> str:
        if base_dir == self.scene_art_dir:
            return "scene"
        if base_dir == self.photo_pins_dir:
            return "photo"
        if base_dir == self.map_art_dir:
            return "map_art"
        if base_dir == self.map_art_history_dir:
            return "map_art_history"
        return ""

    def _write_image_by_key(
        self,
        base_dir: Path,
        key: str,
        payload: bytes,
        *,
        meta: dict[str, Any] | None = None,
        media_target: MediaTarget | None = None,
        pin_id: str = "",
        max_bytes: int = MAX_PHOTO_UPLOAD_BYTES,
    ) -> tuple[str, str, str]:
        if not _SAFE_KEY_RE.fullmatch(str(key or "")):
            raise ValueError("非法图片标识")
        if not payload or len(payload) > max_bytes:
            limit_mb = max(1, max_bytes // (1024 * 1024))
            raise ValueError(f"图片为空或超过 {limit_mb} MB 大小上限。")
        detected = detect_avatar_image_format(payload)
        if detected is None:
            raise ValueError("仅支持 PNG、JPEG 或 WebP 格式图片（已校验文件头魔数）。")
        mime, ext = detected
        kind = self._media_kind(base_dir)
        digest = hashlib.sha256(payload).hexdigest()
        if kind:
            audience = media_target or MediaTarget.resolve(self.service)
            self.service.storage.register_media_file(kind, key, audience, digest, pin_id=pin_id)
        for old_ext, _ in _IMAGE_EXTS:
            old_path = self._safe_file(base_dir, f"{key}.{old_ext}")
            if old_ext != ext and old_path.exists():
                try:
                    old_path.unlink()
                except OSError:
                    pass
        target = self._safe_file(base_dir, f"{key}.{ext}")
        tmp = self._safe_file(base_dir, f"{key}.{uuid4().hex}.tmp")
        try:
            tmp.write_bytes(payload)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
        etag = digest[:16]
        if meta is not None:
            doc = {**meta, "etag": etag, "mime_type": mime, "size_bytes": len(payload), "updated_at": utc_now_iso()}
            self._safe_file(base_dir, f"{key}.meta.json").write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8"
            )
        return mime, ext, etag

    def _heal_legacy_photo_media(
        self,
        base_dir: Path,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> str | None:
        """Idempotently self-heal ``private_media_files`` for an authorized legacy ``photo_pins`` file."""
        legacy = self.service.storage.resolve_legacy_photo_pin_for_media(
            key, role_id=role_id, world_id=world_id, public=public,
        )
        if not legacy:
            return None
        found = self._find_image_by_key(base_dir, key)
        if found is None:
            return None
        path, _ = found
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_GENERATED_ARTIFACT_BYTES:
            return None
        if detect_avatar_image_format(raw) is None:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        self.service.storage.backfill_legacy_media_file(
            "photo",
            key,
            owner_key=legacy["owner_key"],
            role_id=legacy["role_id"],
            world_id=legacy["world_id"],
            digest=digest,
            pin_id=legacy["pin_id"],
        )
        return self.service.storage.authorize_media_file(
            "photo", key, role_id=role_id, world_id=world_id, public=public,
        )

    def _heal_legacy_scene_art_media(
        self,
        base_dir: Path,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> str | None:
        """Idempotently self-heal ``private_media_files`` for an authorized legacy ``travel_album`` scene art file."""
        legacy = self.service.storage.resolve_legacy_scene_art_for_media(
            key, role_id=role_id, world_id=world_id, public=public,
        )
        if not legacy:
            return None
        found = self._find_image_by_key(base_dir, key)
        if found is None:
            return None
        path, _ = found
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_GENERATED_ARTIFACT_BYTES:
            return None
        if detect_avatar_image_format(raw) is None:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        self.service.storage.backfill_legacy_media_file(
            "scene",
            key,
            owner_key=legacy["owner_key"],
            role_id=legacy["role_id"],
            world_id=legacy["world_id"],
            digest=digest,
        )
        return self.service.storage.authorize_media_file(
            "scene", key, role_id=role_id, world_id=world_id, public=public,
        )

    def _heal_legacy_map_art_media(
        self,
        base_dir: Path,
        kind: str,
        key: str,
        *,
        role_id: str = "",
        world_id: str = "",
        public: bool = False,
    ) -> str | None:
        """Self-heal legacy unindexed ``map_art`` / ``map_art_history`` ONLY for its verified owner world."""
        if public:
            return None
        if self.service.storage.media_file(kind, key) is not None:
            return None
        found = self._find_image_by_key(base_dir, key)
        if found is None:
            return None
        path, _ = found
        # Locate candidate world(s) owned by role_id/world_id that actively reference this key
        worlds: list[Any] = []
        if world_id:
            w = self.service.storage.get_world(world_id)
            if w and (not role_id or w.role_id == role_id):
                worlds.append(w)
        elif role_id:
            worlds.extend(self.service.storage.list_worlds(role_id))
        else:
            worlds.extend(self.service.storage.list_worlds())

        matched_world = None
        for w in worlds:
            if role_id and w.role_id != role_id:
                continue
            vec = w.vector_map if isinstance(w.vector_map, dict) else {}
            vec_keys = {
                str(vec.get("backdrop_cache_key") or "").strip(),
                str(vec.get("ai_backdrop_key") or "").strip(),
                str(vec.get("custom_backdrop_key") or "").strip(),
            }
            if key in vec_keys:
                matched_world = w
                break
            spaces = self.service.storage.list_indoor_spaces(w.world_id)
            for sp in spaces:
                sp_keys = {
                    str(sp.backdrop_cache_key or "").strip(),
                    str(sp.ai_backdrop_key or "").strip(),
                    str(sp.custom_backdrop_key or "").strip(),
                }
                if key in sp_keys:
                    matched_world = w
                    break
            if matched_world is not None:
                break
            if kind == "map_art_history":
                loader = getattr(self, "_load_history_index", None)
                if callable(loader):
                    if any(str(e.get("version_id") or "") == key for e in loader("vector", w.world_id)):
                        matched_world = w
                        break
                    for sp in spaces:
                        if any(str(e.get("version_id") or "") == key for e in loader("indoor", sp.space_id)):
                            matched_world = w
                            break
                    if matched_world is not None:
                        break
        if matched_world is None:
            return None
        owner = self.service.storage.private_owner(matched_world.role_id)
        if not owner:
            return None
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_GENERATED_ARTIFACT_BYTES or detect_avatar_image_format(raw) is None:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        self.service.storage.backfill_legacy_media_file(
            kind,
            key,
            owner_key=owner,
            role_id=matched_world.role_id,
            world_id=matched_world.world_id,
            digest=digest,
        )
        return self.service.storage.authorize_media_file(
            kind, key, role_id=role_id, world_id=world_id, public=public,
        )

    def _read_image_by_key(
        self, base_dir: Path, key: str, *, role_id: str = "", world_id: str = "", public: bool = False,
    ) -> tuple[bytes, str, str] | None:
        kind = self._media_kind(base_dir)
        expected: str | None = ""
        if kind:
            expected = self.service.storage.authorize_media_file(
                kind, key, role_id=role_id, world_id=world_id, public=public,
            )
            if not expected and kind == "photo":
                expected = self._heal_legacy_photo_media(
                    base_dir, key, role_id=role_id, world_id=world_id, public=public,
                )
            elif not expected and kind == "scene":
                expected = self._heal_legacy_scene_art_media(
                    base_dir, key, role_id=role_id, world_id=world_id, public=public,
                )
            elif not expected and kind in ("map_art", "map_art_history"):
                expected = self._heal_legacy_map_art_media(
                    base_dir, kind, key, role_id=role_id, world_id=world_id, public=public,
                )
            if not expected:
                return None
        found = self._find_image_by_key(base_dir, key)
        if found is None:
            return None
        path, fallback_mime = found
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_GENERATED_ARTIFACT_BYTES:
            return None
        detected = detect_avatar_image_format(raw)
        if detected is None:
            return None
        digest = hashlib.sha256(raw).hexdigest()
        if expected and digest != expected:
            return None
        return raw, (detected[0] or fallback_mime), digest[:16]

    # ---------------------------------------------- Backend Discovery & Status
    def _has_custom_openai_image_api(self) -> bool:
        url = str(self.service.config.get("custom_image_api_url") or "").strip()
        key = str(self.service.config.get("custom_image_api_key") or "").strip()
        return bool(url and key)

    @staticmethod
    def _callable_supports_multi_refs(fn: Any) -> bool:
        if not callable(fn):
            return False
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return True
        return "reference_images" in sig.parameters

    @staticmethod
    def _callable_supports_edit_kwargs(fn: Any) -> bool:
        if not callable(fn):
            return False
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return True
        return any(
            k in sig.parameters
            for k in ("base_image", "reference_image_bytes", "reference_images", "operation")
        )

    @staticmethod
    def _context_has_text_llm(ctx: Any | None) -> bool:
        if ctx is None:
            return False
        get_prov = getattr(ctx, "get_using_provider", None)
        if callable(get_prov):
            try:
                prov = get_prov()
                if prov is not None and callable(getattr(prov, "text_chat", None)):
                    return True
            except Exception:
                pass
        if callable(getattr(ctx, "llm_generate", None)):
            return True
        return False

    def _effective_astrbot_context(self) -> Any | None:
        if self._astrbot_context is not None:
            return self._astrbot_context
        api = self._host_api_fn()
        return getattr(getattr(api, "controller", None), "context", None) if api is not None else None

    @staticmethod
    def _extract_provider_entry(prov: Any, *, default_id: str = "") -> dict[str, Any] | None:
        if prov is None:
            return None
        pid = ""
        model = ""
        provider_type = ""
        meta_fn = getattr(prov, "meta", None)
        if callable(meta_fn):
            try:
                m = meta_fn()
                pid = str(getattr(m, "id", "") or "").strip()
                model = str(getattr(m, "model", "") or "").strip()
                provider_type = str(getattr(m, "type", "") or "").strip()
            except Exception:
                pass
        cfg = getattr(prov, "provider_config", None)
        if isinstance(cfg, Mapping):
            if not pid:
                pid = str(cfg.get("id") or "").strip()
            if not model:
                model = str(cfg.get("model") or cfg.get("model_config", {}).get("model") or "").strip() if isinstance(cfg.get("model_config"), Mapping) else str(cfg.get("model") or "").strip()
            if not provider_type:
                provider_type = str(cfg.get("type") or "").strip()
        if not pid:
            pid = str(getattr(prov, "id", "") or "").strip()
        get_model = getattr(prov, "get_model", None)
        if not model and callable(get_model):
            try:
                model = str(get_model() or "").strip()
            except Exception:
                pass
        if not model:
            model = str(getattr(prov, "model_name", "") or getattr(prov, "model", "") or "").strip()
        if not pid:
            return None
        label = f"{pid} · {model}" if (model and model != pid) else pid
        return {
            "id": pid,
            "model": model,
            "label": label,
            "type": provider_type or "chat_completion",
            "is_default": bool(default_id and pid == default_id),
        }

    def get_companion_task_model_route(self, kind: str = "image.prompt_authoring") -> dict[str, Any]:
        """Read private_companion's task_model_route when connected (100% secret-free)."""
        if self._companion_bridge is not None and callable(getattr(self._companion_bridge, "get_task_model_route", None)):
            try:
                res = self._companion_bridge.get_task_model_route(kind)
                if isinstance(res, Mapping):
                    return {
                        "connected": bool(res.get("connected")),
                        "kind": str(res.get("kind") or kind),
                        "provider": str(res.get("provider") or "").strip(),
                        "fallback": str(res.get("fallback") or "").strip(),
                    }
            except Exception:
                pass
        api = self._host_api_fn()
        resolver = getattr(api, "task_model_route", None) if api is not None else None
        if callable(resolver):
            try:
                res = resolver("", kind)
                if isinstance(res, Mapping):
                    return {
                        "connected": True,
                        "kind": kind,
                        "provider": str(res.get("provider") or "").strip(),
                        "fallback": str(res.get("fallback") or "").strip(),
                    }
            except Exception:
                pass
        return {"connected": False, "kind": kind, "provider": "", "fallback": ""}

    def resolve_scene_prompt_provider(self, override_provider_id: str = "") -> tuple[str, str]:
        """Resolve T2I prompt LLM provider with strict precedence:
        1. per-request override
        2. map saved ``llm_provider_scene_prompt``
        3. companion ``task_model_route("image.prompt_authoring")``
        4. AstrBot default provider
        """
        req_pid = str(override_provider_id or "").strip()
        if req_pid:
            return req_pid, "per_request"
        cfg_pid = str(self.service.config.get("llm_provider_scene_prompt") or "").strip()
        if cfg_pid:
            return cfg_pid, "map_setting"
        route = self.get_companion_task_model_route("image.prompt_authoring")
        route_pid = str(route.get("provider") or route.get("fallback") or "").strip()
        if route_pid:
            return route_pid, "companion_task_route"
        ctx = self._effective_astrbot_context()
        if ctx is not None and callable(getattr(ctx, "get_using_provider", None)):
            try:
                def_prov = ctx.get_using_provider()
                entry = self._extract_provider_entry(def_prov)
                if entry and entry["id"]:
                    return entry["id"], "astrbot_default"
            except Exception:
                pass
        return "", "astrbot_default"

    def list_companion_image_routes(self, *, role_id: str = "") -> dict[str, Any]:
        """Gracefully query private_companion's redacted CEP v2 image route catalog.

        Degrades cleanly on older private_companion versions or standalone installs.
        """
        api = self._host_api_fn()
        if api is None:
            return {
                "supported": False,
                "connected": False,
                "default_route": "",
                "routes": [],
                "reason": "standalone",
            }
        has_grant = self._cep_v2_image_grant(api, role_id=role_id) is not None
        list_fn = getattr(api, "list_extension_image_routes", None)
        if not callable(list_fn):
            return {
                "supported": False,
                "connected": bool(has_grant or not isinstance(api, ExtensionWindow)),
                "default_route": "",
                "routes": [],
                "reason": "legacy_host",
            }
        try:
            if isinstance(api, ExtensionWindow):
                raw = list_fn(role_id=str(role_id or "").strip())
            else:
                try:
                    sig = inspect.signature(list_fn)
                    params = sig.parameters
                    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                    kwargs: dict[str, Any] = {}
                    if role_id and (has_varkw or "role_id" in params):
                        kwargs["role_id"] = str(role_id).strip()
                    raw = list_fn(**kwargs)
                except (TypeError, ValueError):
                    raw = list_fn()
            if inspect.isawaitable(raw):
                close = getattr(raw, "close", None)
                if callable(close):
                    close()
                raw = None
        except Exception as exc:
            diagnostics.logger.debug("CEP v2 list_extension_image_routes skipped: %s", type(exc).__name__)
            return {
                "supported": False,
                "connected": bool(has_grant),
                "default_route": "",
                "routes": [],
                "reason": "host_error",
            }
        if not isinstance(raw, Mapping) or raw.get("ok") is False:
            return {
                "supported": False,
                "connected": bool(has_grant),
                "default_route": "",
                "routes": [],
                "reason": str((raw or {}).get("reason") or (raw or {}).get("error") or "unavailable") if isinstance(raw, Mapping) else "unavailable",
            }
        clean_routes: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in raw.get("routes") or ():
            if not isinstance(item, Mapping):
                continue
            rid = str(item.get("route_id") or "").strip()
            if not rid or rid in seen_ids or len(rid) > 120:
                continue
            seen_ids.add(rid)
            kind = str(item.get("kind") or ("online" if rid.startswith("online:") else rid)).strip().lower()[:32]
            label = str(item.get("label") or rid).strip()[:160]
            ops = [str(op).strip().lower() for op in (item.get("operations") or ()) if str(op).strip()]
            prompt_mode = str(item.get("prompt_mode") or ("tags" if kind in ("nai", "comfyui", "sd_webui") else "natural")).strip().lower()
            clean_routes.append(
                {
                    "route_id": rid,
                    "kind": kind,
                    "label": label,
                    "operations": ops,
                    "supports_edit": bool(item.get("supports_edit", "edit" in ops)),
                    "prompt_mode": "tags" if prompt_mode == "tags" else "natural",
                }
            )
        default_route = str(raw.get("default_route") or "").strip()
        if not default_route and clean_routes:
            default_route = clean_routes[0]["route_id"]
        return {
            "supported": True,
            "connected": True,
            "default_route": default_route,
            "routes": clean_routes,
            "reason": "",
        }

    def _get_companion_image_backend_info(self) -> tuple[str, str]:
        """Secret-free inspection of private_companion's active image backend & model."""
        api = self._host_api_fn()
        if api is None:
            return "", ""
        cep_v2_grant = self._cep_v2_image_grant(api)

        def _clean(val: Any) -> str:
            s = str(val or "").strip()
            return "" if not s or s == "未配置" else s

        def _extract_from_mapping(raw: Any) -> tuple[str, str]:
            if not isinstance(raw, Mapping):
                return "", ""
            backend = ""
            model = ""
            for container in (raw, raw.get("output"), raw.get("native_v2"), raw.get("image")):
                if not isinstance(container, Mapping):
                    continue
                if not backend:
                    for bk in ("backend", "image_backend", "provider", "active_backend", "default_backend"):
                        cand = _clean(container.get(bk)).lower()
                        if cand:
                            backend = cand
                            break
                if not model:
                    for mk in ("model", "default_model", "active_model", "image_model", "effective_model"):
                        cand = _clean(container.get(mk))
                        if cand:
                            model = cand
                            break
            if not backend:
                op_routes = raw.get("operation_routes")
                if isinstance(op_routes, Mapping):
                    gen = op_routes.get("generate")
                    if isinstance(gen, (list, tuple)) and gen:
                        backend = _clean(gen[0]).lower()
            return backend, model

        backend = ""
        model = ""
        # 1. Explicit status/info method on host API if exposed
        for mname in ("get_image_backend_info", "get_image_status", "image_status"):
            fn = getattr(api, mname, None)
            if callable(fn):
                try:
                    b, m = _extract_from_mapping(fn())
                    backend = backend or b
                    model = model or m
                except Exception:
                    pass

        # 2. Native image extension service config (secret-free keys only!)
        controller = None if isinstance(api, ExtensionWindow) else getattr(api, "controller", None)
        if controller is not None and (not backend or not model):
            native_ext = getattr(controller, "native_extensions", None)
            svc_getter = getattr(native_ext, "service", None) if native_ext is not None else None
            if callable(svc_getter):
                try:
                    img_ext = svc_getter("image")
                    if img_ext is not None:
                        for attr in ("config", "_config", "settings", "status"):
                            val = getattr(img_ext, attr, None)
                            if callable(val):
                                try:
                                    val = val()
                                except Exception:
                                    val = None
                            b, m = _extract_from_mapping(val)
                            backend = backend or b
                            model = model or m
                        provider = (
                            img_ext.companion_v2_native()
                            if callable(getattr(img_ext, "companion_v2_native", None))
                            else None
                        )
                        owner = getattr(provider, "owner", None) if provider is not None else None
                        for attr in ("config", "_config", "backend", "active_backend", "model", "default_model"):
                            if owner is None:
                                break
                            val = getattr(owner, attr, None)
                            if isinstance(val, Mapping):
                                b, m = _extract_from_mapping(val)
                                backend = backend or b
                                model = model or m
                            elif attr in ("backend", "active_backend") and not backend:
                                backend = _clean(val).lower()
                            elif attr in ("model", "default_model") and not model:
                                model = _clean(val)
                except Exception:
                    pass

        if not backend and cep_v2_grant is not None:
            route_cat = self.list_companion_image_routes()
            if route_cat.get("supported") and route_cat.get("routes"):
                saved_route = str(self.service.config.get("companion_image_route") or "").strip()
                target_rid = saved_route or str(route_cat.get("default_route") or "").strip()
                matched = next(
                    (r for r in route_cat["routes"] if r.get("route_id") == target_rid),
                    route_cat["routes"][0],
                )
                backend = str(matched.get("kind") or matched.get("route_id") or "cep_v2").strip().lower()
                model = str(matched.get("label") or "").strip()
            else:
                backend = "cep_v2"

        return backend, model

    def _is_chinese_capable_image_target(self, *, role_id: str = "", preferred_route: str = "") -> bool:
        """Return True when the effective image backend/route understands natural Chinese prompts natively.

        Tag-only models (NAI / SD WebUI / ComfyUI) return False so raw CJK is never sent blindly.
        Online multimodal image endpoints (online:* / OpenAI-compatible) return True so a small
        prompt-polisher refusal/timeout gracefully falls back to direct prompt + reference images.
        """
        cfg_pref = str(self.service.config.get("image_backend_preference") or "auto").strip().lower()
        caps = self.get_studio_capabilities(role_id=role_id)
        avail_ids = [str(p.get("id") or "") for p in (caps.get("providers") or ()) if p.get("id")]
        if cfg_pref == "openai_compatible":
            return True
        resolved_backend = cfg_pref if (cfg_pref and cfg_pref != "auto") else (avail_ids[0] if avail_ids else "")
        if resolved_backend == "openai_compatible":
            return True
        if resolved_backend != "private_companion":
            return False

        eff_route = str(preferred_route or self.service.config.get("companion_image_route") or "").strip()
        low_route = eff_route.lower()
        if low_route.startswith("online:"):
            return True
        if low_route in ("nai", "comfyui", "sd_webui"):
            return False

        route_cat = self.list_companion_image_routes(role_id=role_id)
        if route_cat.get("supported") and route_cat.get("routes"):
            target_rid = eff_route or str(route_cat.get("default_route") or "").strip()
            matched = next(
                (r for r in route_cat["routes"] if r.get("route_id") == target_rid),
                route_cat["routes"][0],
            )
            kind = str(matched.get("kind") or "").strip().lower()
            pmode = str(matched.get("prompt_mode") or "").strip().lower()
            if pmode == "tags" or kind in ("nai", "comfyui", "sd_webui"):
                return False
            if kind == "online" or pmode == "natural":
                return True

        comp_backend, comp_model = self._get_companion_image_backend_info()
        low_b = comp_backend.lower()
        low_m = comp_model.lower()
        if low_b in ("nai", "novelai", "sd_webui", "comfyui", "a1111") or "nai-" in low_m or "novelai" in low_m:
            return False
        online_markers = (
            "online", "openai", "gpt", "gemini", "imagen", "seedream",
            "doubao", "qwen", "wanx", "volc", "starbridge", "siliconflow", "flux",
        )
        return any(tok in low_b or tok in low_m for tok in online_markers)

    def list_available_providers(self) -> dict[str, Any]:
        """Secret-free ``GET /api/providers`` catalog of AstrBot LLMs, image backends & companion routes."""
        ctx = self._effective_astrbot_context()
        default_id = ""
        if ctx is not None and callable(getattr(ctx, "get_using_provider", None)):
            try:
                def_entry = self._extract_provider_entry(ctx.get_using_provider())
                if def_entry:
                    default_id = def_entry["id"]
            except Exception:
                pass

        text_providers: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        if ctx is not None and callable(getattr(ctx, "get_all_providers", None)):
            try:
                for prov in ctx.get_all_providers() or ():
                    entry = self._extract_provider_entry(prov, default_id=default_id)
                    if entry and entry["id"] not in seen_ids:
                        seen_ids.add(entry["id"])
                        text_providers.append(entry)
            except Exception as exc:
                diagnostics.logger.debug("AstrBot get_all_providers skipped: %s", type(exc).__name__)
        if default_id and default_id not in seen_ids and ctx is not None:
            try:
                def_entry = self._extract_provider_entry(ctx.get_using_provider(), default_id=default_id)
                if def_entry:
                    text_providers.insert(0, def_entry)
            except Exception:
                pass

        caps = self.get_studio_capabilities()
        image_backends = list(caps.get("providers") or [])
        available_ids = [str(p.get("id") or "") for p in image_backends if p.get("id")]
        companion_route = self.get_companion_task_model_route("image.prompt_authoring")
        eff_pid, eff_source = self.resolve_scene_prompt_provider()
        comp_img_backend, comp_img_model = self._get_companion_image_backend_info()
        comp_route_catalog = self.list_companion_image_routes()
        comp_routes = list(comp_route_catalog.get("routes") or [])
        comp_default_route = str(comp_route_catalog.get("default_route") or "").strip()
        saved_comp_route = str(self.service.config.get("companion_image_route") or "").strip()
        eff_comp_route = saved_comp_route or comp_default_route
        custom_img_model = str(self.service.config.get("custom_image_model") or "").strip()
        pref = str(self.service.config.get("image_backend_preference") or "auto").strip().lower()

        # Compute live active_resolved_backend & active_resolved_model
        if pref and pref != "auto":
            resolved_backend = pref if pref in available_ids else ""
        elif available_ids:
            resolved_backend = available_ids[0]
        else:
            resolved_backend = ""

        if resolved_backend == "private_companion":
            resolved_model = comp_img_model
        elif resolved_backend == "openai_compatible":
            resolved_model = custom_img_model
        else:
            resolved_model = ""

        return {
            "ok": True,
            "text_providers": text_providers,
            "default_text_provider_id": default_id,
            "image_backends": image_backends,
            "image_backend_available": bool(caps.get("available")),
            "companion_image_backend": comp_img_backend,
            "companion_image_model": comp_img_model,
            "companion_image_routes_supported": bool(comp_route_catalog.get("supported")),
            "companion_image_routes": comp_routes,
            "companion_image_default_route": comp_default_route,
            "companion_image_route": saved_comp_route,
            "effective_companion_image_route": eff_comp_route,
            "custom_image_model": custom_img_model,
            "active_resolved_backend": resolved_backend,
            "active_resolved_model": resolved_model,
            "companion_task_route": companion_route,
            "resolved_scene_prompt": {
                "provider_id": eff_pid,
                "source": eff_source,
            },
            "configured": {
                "llm_provider_scene_prompt": str(self.service.config.get("llm_provider_scene_prompt") or "").strip(),
                "llm_provider_world_gen": str(self.service.config.get("llm_provider_world_gen") or "").strip(),
                "vision_provider_map_analyze": str(self.service.config.get("vision_provider_map_analyze") or "").strip(),
                "image_backend_preference": pref,
                "companion_image_route": saved_comp_route,
                "custom_image_model": custom_img_model,
            },
        }

    def _is_llm_refine_available(self) -> bool:
        if callable(self._llm_callable):
            return True
        svc_llm = getattr(self.service, "_llm_callable", None)
        if callable(svc_llm):
            owner = getattr(svc_llm, "__self__", None)
            if owner is not None and hasattr(owner, "context"):
                ctx = getattr(owner, "context", None)
                return self._context_has_text_llm(ctx)
            return True
        return self._context_has_text_llm(self._effective_astrbot_context())

    def _resolve_scene_prompt_llm_timeout_s(self, timeout_seconds: float | None = None) -> float:
        """Resolve scene-prompt crafting LLM timeout (default 90.0s so thinking models finish cleanly)."""
        if timeout_seconds is not None:
            try:
                val = float(timeout_seconds)
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
        cfg = getattr(self.service, "config", None)
        if isinstance(cfg, Mapping):
            raw = cfg.get("scene_prompt_llm_timeout_seconds")
            if raw is not None and str(raw).strip() != "":
                try:
                    val = float(raw)
                    if val > 0:
                        return max(5.0, min(300.0, val))
                except (TypeError, ValueError):
                    pass
        return float(SCENE_PROMPT_LLM_TIMEOUT_S)

    async def _call_text_llm_detailed(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        provider_id: str = "",
        timeout_seconds: float | None = None,
    ) -> tuple[str, str, str]:
        """Call text LLM honoring explicit ``provider_id``; returns ``(raw_text, used_pid, err_kind)``."""
        target_pid = str(provider_id or "").strip()
        llm_timeout = self._resolve_scene_prompt_llm_timeout_s(timeout_seconds)
        ctx = self._effective_astrbot_context()

        # 1. Explicit provider_id via AstrBot Context (get_provider_by_id -> llm_generate)
        if target_pid and ctx is not None:
            get_by_id = getattr(ctx, "get_provider_by_id", None)
            if callable(get_by_id):
                try:
                    provider = get_by_id(target_pid)
                    if provider is not None and callable(getattr(provider, "text_chat", None)):
                        resp = await asyncio.wait_for(
                            provider.text_chat(prompt=user_prompt, system_prompt=system_prompt),
                            timeout=llm_timeout,
                        )
                        text = getattr(resp, "completion_text", None)
                        if isinstance(text, str) and text.strip():
                            return text.strip(), target_pid, ""
                        if isinstance(resp, str) and resp.strip():
                            return resp.strip(), target_pid, ""
                        return "", target_pid, "empty"
                except Exception as exc:
                    diagnostics.logger.debug("Scene prompt explicit provider %s text_chat failed: %s", target_pid, type(exc).__name__)
                    return "", target_pid, "error"
            llm_gen = getattr(ctx, "llm_generate", None)
            if callable(llm_gen):
                try:
                    resp = await asyncio.wait_for(
                        llm_gen(
                            chat_provider_id=target_pid,
                            prompt=user_prompt,
                            system_prompt=system_prompt,
                        ),
                        timeout=llm_timeout,
                    )
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text.strip(), target_pid, ""
                    return "", target_pid, "empty"
                except Exception as exc:
                    diagnostics.logger.debug("Scene prompt explicit llm_generate(%s) failed: %s", target_pid, type(exc).__name__)
                    return "", target_pid, "error"

        # 2. Injected callable (unit tests or host-wired helper)
        for candidate in (self._llm_callable, getattr(self.service, "_llm_callable", None)):
            if callable(candidate):
                try:
                    sig = inspect.signature(candidate)
                    if "provider_id" in sig.parameters:
                        res = candidate(system_prompt, user_prompt, provider_id=target_pid)
                    else:
                        res = candidate(system_prompt, user_prompt)
                    if inspect.isawaitable(res):
                        res = await asyncio.wait_for(res, timeout=llm_timeout)
                    if isinstance(res, str) and res.strip():
                        return res.strip(), target_pid, ""
                    text = getattr(res, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text.strip(), target_pid, ""
                    return "", target_pid, "empty"
                except Exception as exc:
                    diagnostics.logger.debug("Scene prompt LLM callable failed: %s", type(exc).__name__)
                    return "", target_pid, "error"

        if ctx is None:
            return "", target_pid, "unavailable"

        get_prov = getattr(ctx, "get_using_provider", None)
        if callable(get_prov):
            try:
                provider = get_prov()
                if provider is not None and callable(getattr(provider, "text_chat", None)):
                    entry = self._extract_provider_entry(provider)
                    used_id = target_pid or (entry["id"] if entry else "")
                    resp = await asyncio.wait_for(
                        provider.text_chat(prompt=user_prompt, system_prompt=system_prompt),
                        timeout=llm_timeout,
                    )
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text.strip(), used_id, ""
                    if isinstance(resp, str) and resp.strip():
                        return resp.strip(), used_id, ""
                    return "", used_id, "empty"
            except Exception as exc:
                diagnostics.logger.debug("Scene prompt AstrBot provider.text_chat failed: %s", type(exc).__name__)
                return "", target_pid, "error"
        llm_gen = getattr(ctx, "llm_generate", None)
        if callable(llm_gen):
            try:
                get_pid = getattr(ctx, "get_current_chat_provider_id", None)
                pid = target_pid or (await get_pid(umo="") if callable(get_pid) else "")
                resp = await asyncio.wait_for(
                    llm_gen(
                        chat_provider_id=pid,
                        prompt=user_prompt,
                        system_prompt=system_prompt,
                    ),
                    timeout=llm_timeout,
                )
                text = getattr(resp, "completion_text", None)
                if isinstance(text, str) and text.strip():
                    return text.strip(), str(pid or ""), ""
                return "", str(pid or ""), "empty"
            except Exception as exc:
                diagnostics.logger.debug("Scene prompt AstrBot llm_generate failed: %s", type(exc).__name__)
                return "", target_pid, "error"
        return "", target_pid, "unavailable"

    async def _call_text_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        provider_id: str = "",
        timeout_seconds: float | None = None,
    ) -> str:
        """Best-effort single call to available text LLM (default 90s timeout, zero crashes)."""
        text, _pid, _err = await self._call_text_llm_detailed(
            system_prompt,
            user_prompt,
            provider_id=provider_id,
            timeout_seconds=timeout_seconds,
        )
        return text

    async def _refine_custom_note_detailed(
        self,
        snap: SceneSnapshot,
        custom_note: str,
        *,
        mode: str = "generate",
        prompt_mode: str = "blend_scene",
        provider_id: str = "",
    ) -> dict[str, Any]:
        """Translate/elevate user's natural-language requirement with explicit refusal/failure reporting."""
        clean = _normalize_custom_note(custom_note)
        eff_pm = _normalize_prompt_mode(prompt_mode)
        resolved_pid, pid_source = self.resolve_scene_prompt_provider(provider_id)
        if not clean:
            return {
                "refined": "",
                "used_llm": False,
                "status": "not_needed",
                "warning": "",
                "provider_id": resolved_pid,
                "provider_source": pid_source,
            }
        if not self._is_llm_refine_available() and not resolved_pid:
            return {
                "refined": "",
                "used_llm": False,
                "status": "unavailable",
                "warning": (
                    "未检测到可用的提示词润色模型。请在下方选择 AstrBot 文本模型。"
                ),
                "provider_id": "",
                "provider_source": "none",
            }

        if eff_pm == "custom_priority":
            system_prompt = (
                "You translate a user's illustration directive into Strict JSON for an anime image generator.\n"
                "Return ONLY one JSON object with keys:\n"
                '{"prompt_en":"concise comma-separated English visual tags (<420 chars)",'
                '"overrides_weather":bool,"overrides_lighting":bool,"overrides_framing":bool,"refused":bool}\n'
                "Rules:\n"
                "- Faithfully translate EVERY detail of the user's request into English tags without unrequested boilerplate.\n"
                "- Set overrides_weather/overrides_lighting/overrides_framing=true ONLY if the user explicitly requested changing weather, lighting/time, or camera framing.\n"
                "- Set refused=true with empty prompt_en ONLY if you must decline the request.\n"
                "- Output raw JSON ONLY (no markdown, no explanations)."
            )
            user_prompt = f"User illustration directive to translate faithfully:\n{clean}"
        else:
            system_prompt = (
                "You translate and refine a user's scene illustration instruction into Strict JSON for an anime slice-of-life image generator.\n"
                "Return ONLY one JSON object with keys:\n"
                '{"prompt_en":"concise comma-separated English visual cues (<360 chars)",'
                '"overrides_weather":bool,"overrides_lighting":bool,"overrides_framing":bool,"refused":bool}\n'
                "Rules:\n"
                "- Put pure English visual cues (lighting, weather, camera framing, mood, props, composition) in prompt_en.\n"
                "- Set overrides_weather/overrides_lighting/overrides_framing=true ONLY when the user explicitly overrides default weather, lighting/time, or shot framing.\n"
                "- Set refused=true with empty prompt_en ONLY if you must decline the request.\n"
                "- Output raw JSON ONLY (no markdown, no explanations)."
            )
            action_hint = (
                "Image editing adjustments on existing scene artwork"
                if mode == "edit"
                else "New scene illustration directive"
            )
            room_ctx = f", room={snap.room_name}" if snap.room_name else ""
            user_prompt = (
                f"Mode: {action_hint}\n"
                f"Scene context: {snap.city} {snap.place_name}{room_ctx} ({snap.indoor_or_outdoor})\n"
                f"User request: {clean}"
            )

        raw_out, used_pid, err_kind = await self._call_text_llm_detailed(
            system_prompt,
            user_prompt,
            provider_id=resolved_pid if pid_source in ("per_request", "map_setting", "companion_task_route") else "",
        )
        effective_pid = used_pid or resolved_pid
        structured_out = _parse_structured_refine_json(raw_out)
        override_weather = bool(structured_out.get("overrides_weather")) if structured_out else False
        override_lighting = bool(structured_out.get("overrides_lighting")) if structured_out else False
        override_framing = bool(structured_out.get("overrides_framing")) if structured_out else False

        if structured_out is not None and structured_out.get("refused"):
            return {
                "refined": "",
                "used_llm": False,
                "status": "refused",
                "overrides_weather": False,
                "overrides_lighting": False,
                "overrides_framing": False,
                "warning": (
                    "当前提示词润色模型拒绝了该中文描述，已拦截本次生图（未发送原始中文，也未复用旧缓存图）。"
                ),
                "provider_id": effective_pid,
                "provider_source": pid_source,
            }
        sanitized = _sanitize_llm_visual_cues(raw_out)
        if not sanitized or (err_kind and not raw_out):
            return {
                "refined": "",
                "used_llm": False,
                "status": "failed",
                "overrides_weather": False,
                "overrides_lighting": False,
                "overrides_framing": False,
                "warning": (
                    "提示词润色模型调用失败或未能产出有效英文视觉提示词，已拦截本次生图（未发送原始中文，也未复用旧缓存图）。"
                ),
                "provider_id": effective_pid,
                "provider_source": pid_source,
            }
        # If input was CJK and model echoed back pure CJK without translating to English cues -> treat as failed
        if _CJK_RE.search(clean) and _CJK_RE.search(sanitized) and not _ASCII_LETTER_RE.search(sanitized):
            return {
                "refined": "",
                "used_llm": False,
                "status": "failed",
                "overrides_weather": False,
                "overrides_lighting": False,
                "overrides_framing": False,
                "warning": (
                    "提示词润色模型未返回有效的英文视觉提示词，已停止本次生图。"
                ),
                "provider_id": effective_pid,
                "provider_source": pid_source,
            }
        return {
            "refined": sanitized,
            "used_llm": True,
            "status": "ok",
            "overrides_weather": override_weather,
            "overrides_lighting": override_lighting,
            "overrides_framing": override_framing,
            "warning": "",
            "provider_id": effective_pid,
            "provider_source": pid_source,
        }

    async def _refine_custom_note_with_llm(
        self,
        snap: SceneSnapshot,
        custom_note: str,
        *,
        mode: str = "generate",
        prompt_mode: str = "blend_scene",
        provider_id: str = "",
    ) -> tuple[str, bool]:
        """Translate/elevate user's natural-language scene requirement into clean visual cues."""
        res = await self._refine_custom_note_detailed(
            snap,
            custom_note,
            mode=mode,
            prompt_mode=prompt_mode,
            provider_id=provider_id,
        )
        return str(res.get("refined") or ""), bool(res.get("used_llm"))

    def _cep_v2_image_grant(self, api: Any, *, role_id: str = "") -> dict[str, Any] | None:
        """Return the active CEP v2 grant when ``api`` exposes image generation + artifact reading."""
        if api is None:
            return None
        has_image_methods = (
            callable(getattr(api, "submit_extension_image", None))
            and callable(getattr(api, "get_extension_image_status", None))
            and callable(getattr(api, "read_extension_artifact", None))
        )
        if not has_image_methods:
            return None
        if isinstance(api, ExtensionWindow):
            if not api.registered or not api.is_active():
                return None
            grant = api.target(role_id=str(role_id or "").strip())
            if not isinstance(grant, Mapping) or grant.get("ok") is not True:
                return None
            caps = set(grant.get("capabilities") or ())
            if not {"image.generate", "artifacts.read"} <= caps:
                return None
            return dict(grant)
        return {"ok": True, "capabilities": ("artifacts.read", "image.generate"), "duck_typed": True}

    def get_studio_capabilities(self, *, role_id: str = "") -> dict[str, Any]:
        """Return the available image services and their advertised capabilities."""
        providers: list[dict[str, Any]] = []
        api = self._host_api_fn()
        has_cep_v2_image = self._cep_v2_image_grant(api, role_id=role_id) is not None
        controller = None if isinstance(api, ExtensionWindow) else (getattr(api, "controller", None) if api is not None else None)
        session = (
            (getattr(controller, "session", None) or getattr(controller, "last_session", None))
            if controller is not None
            else None
        )
        app = getattr(session, "application", None) if session is not None else None
        has_native_image = False
        native_ext = getattr(controller, "native_extensions", None) if controller is not None else None
        svc_getter = getattr(native_ext, "service", None) if native_ext is not None else None
        if callable(svc_getter):
            try:
                if svc_getter("image") is not None:
                    has_native_image = True
            except Exception:
                pass
        has_life_images = bool(app is not None and callable(getattr(getattr(app, "qzone_life_images", None), "generate", None)))
        has_host_hook = bool(
            api is not None
            and not isinstance(api, ExtensionWindow)
            and any(
                callable(getattr(api, m, None))
                for m in ("generate_world_scene_image", "generate_scene_image", "edit_world_image")
            )
        )
        has_host_edit_hook = bool(
            api is not None
            and not isinstance(api, ExtensionWindow)
            and (
                callable(getattr(api, "edit_world_image", None))
                or any(
                    self._callable_supports_edit_kwargs(getattr(api, m, None))
                    for m in ("generate_world_scene_image", "generate_scene_image")
                )
            )
        )
        has_host_multi_ref_hook = bool(
            api is not None
            and not isinstance(api, ExtensionWindow)
            and any(
                self._callable_supports_multi_refs(getattr(api, m, None))
                for m in ("edit_world_image", "generate_world_scene_image", "generate_scene_image")
            )
        )
        if has_cep_v2_image or has_native_image or has_life_images or has_host_hook:
            pc_supports_edit = bool(has_cep_v2_image or has_native_image or has_host_edit_hook)
            pc_multi_refs = bool(has_cep_v2_image or has_native_image or has_host_multi_ref_hook)
            pc_max_refs = MAX_REFERENCE_IMAGES if pc_multi_refs else (1 if pc_supports_edit else 0)
            pc_max_style_with_base = MAX_REFERENCE_IMAGES if pc_multi_refs else 0
            providers.append(
                {
                    "id": "private_companion",
                    "label": "陪伴插件原生生图",
                    "supports_edit": pc_supports_edit,
                    "supports_reference": pc_max_refs > 0,
                    "supports_mask_edit": pc_supports_edit,
                    "max_reference_images": pc_max_refs,
                    "max_style_references_with_base": pc_max_style_with_base,
                    "supported_reference_types": list(SUPPORTED_REFERENCE_MIME_TYPES) if pc_max_refs > 0 else [],
                }
            )
        if self._has_custom_openai_image_api():
            providers.append(
                {
                    "id": "openai_compatible",
                    "label": "自定义生图服务",
                    "supports_edit": True,
                    "supports_reference": True,
                    "supports_mask_edit": True,
                    "max_reference_images": 1,
                    "max_style_references_with_base": 0,
                    "supported_reference_types": list(SUPPORTED_REFERENCE_MIME_TYPES),
                }
            )
        top_max_refs = (
            max((int(p.get("max_reference_images") or 0) for p in providers), default=0)
            if providers
            else MAX_REFERENCE_IMAGES
        )
        return {
            "available": bool(providers),
            "providers": providers,
            "default_label": providers[0]["label"] if providers else "未检测到已启用的生图服务",
            "max_reference_images": top_max_refs,
            "supported_reference_types": list(SUPPORTED_REFERENCE_MIME_TYPES),
            "max_history": MAX_BACKDROP_HISTORY,
        }

    def get_scene_art_capabilities(
        self,
        snapshot: SceneSnapshot | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Expose scene artwork generation, edit-mode & LLM prompt refinement capabilities."""
        snap_role_id = ""
        if snapshot is not None:
            snap_role_id = str(
                snapshot.role_id if isinstance(snapshot, SceneSnapshot) else snapshot.get("role_id") or ""
            ).strip()
        caps = self.get_studio_capabilities(role_id=snap_role_id)
        providers = list(caps.get("providers") or [])
        edit_providers = [p for p in providers if p.get("supports_edit")]
        edit_supported = bool(edit_providers)

        has_base_art: bool | None = None
        if snapshot is not None:
            sig_parts = _extract_scene_signature_parts(snapshot)
            has_base_art = self._resolve_scene_art_entry(sig_parts, allow_fallback=True) is not None

        if not providers:
            edit_reason = "当前未检测到已启用的生图后端，请先配置陪伴生图或自定义生图接口。"
        elif not edit_supported:
            edit_reason = "当前生图后端仅支持文生图，暂不支持基于当前图微调（请启用陪伴原生图像扩展或自定义生图服务）。"
        elif snapshot is not None and not has_base_art:
            edit_reason = "当前地点尚未生成场景底图，请先生成一幅场景图后再基于当前图微调。"
        else:
            labels = " / ".join(str(p.get("label") or p.get("id")) for p in edit_providers)
            edit_reason = f"已就绪 · 支持基于当前图微调（{labels}）"

        return {
            "scene_art_available": bool(providers),
            "scene_art_backend_label": str(caps.get("default_label") or ""),
            "scene_art_edit_supported": bool(edit_supported),
            "scene_art_edit_has_base_art": has_base_art,
            "scene_art_edit_ready": bool(edit_supported and (has_base_art if snapshot is not None else True)),
            "scene_art_edit_reason": edit_reason,
            "scene_art_edit_providers": [str(p.get("id") or "") for p in edit_providers],
            "scene_art_llm_refine_available": self._is_llm_refine_available(),
            "custom_note_max_length": MAX_CUSTOM_NOTE_CHARS,
            "negative_prompt_max_length": MAX_NEGATIVE_PROMPT_CHARS,
            "supported_aspect_ratios": list(SUPPORTED_SCENE_ASPECT_RATIOS),
            "supported_prompt_modes": list(SUPPORTED_PROMPT_MODES),
        }

    def get_backend_availability(self, *, role_id: str = "") -> tuple[bool, str]:
        """Inspect whether a real image generation backend is currently available."""
        caps = self.get_studio_capabilities(role_id=role_id)
        return bool(caps["available"]), str(caps["default_label"])

    def _read_scene_meta(self, key: str) -> dict[str, Any]:
        if not _SAFE_KEY_RE.fullmatch(str(key or "")):
            return {}
        try:
            meta_path = self._safe_file(self.scene_art_dir, f"{key}.meta.json")
            if meta_path.is_file():
                doc = json.loads(meta_path.read_text(encoding="utf-8"))
                return doc if isinstance(doc, dict) else {}
        except Exception:
            pass
        return {}

    def _resolve_scene_art_entry(
        self,
        sig_parts: Mapping[str, str],
        *,
        allow_fallback: bool = True,
    ) -> tuple[str, tuple[bytes, str, str], dict[str, Any], str] | None:
        """Resolve exact scene art or fall back cleanly to newest valid room/place art."""
        role_id = str(sig_parts.get("role_id") or "").strip()
        world_id = str(sig_parts.get("world_id") or "").strip()
        place_id = str(sig_parts.get("place_id") or "").strip()
        room_id = str(sig_parts.get("room_id") or "").strip()
        transit_bucket = str(sig_parts.get("transit_bucket") or "").strip()
        cache_key = self._scene_file_key(sig_parts)

        loaded = self._read_image_by_key(self.scene_art_dir, cache_key, role_id=role_id, world_id=world_id)
        if loaded is not None:
            return cache_key, loaded, self._read_scene_meta(cache_key), "exact"

        if not allow_fallback or not place_id or not role_id or not world_id:
            return None

        # Collect authorized scene art keys for (role_id, world_id), plus recent travel_album keys for legacy healing
        seen_keys: set[str] = {cache_key}
        candidate_keys: list[str] = []
        list_keys = getattr(self.service.storage, "list_authorized_media_keys", None)
        if callable(list_keys):
            for k in list_keys("scene", role_id=role_id, world_id=world_id, limit=200):
                if k and k not in seen_keys:
                    seen_keys.add(k)
                    candidate_keys.append(k)
        try:
            album_entries, _ = self.service.storage.list_travel_album(
                world_id=world_id, place_id=place_id, role_id=role_id, limit=24
            )
            for entry in album_entries:
                for cand in (str(entry.get("art_key") or "").strip(), str(entry.get("cache_key") or "").strip()):
                    if cand and cand not in seen_keys:
                        seen_keys.add(cand)
                        candidate_keys.append(cand)
        except Exception:
            pass

        room_matches: list[tuple[tuple[str, int, int], str, dict[str, Any]]] = []
        place_matches: list[tuple[tuple[str, int, int], str, dict[str, Any]]] = []
        transit_prefix = ""
        if transit_bucket:
            tb_parts = transit_bucket.split(":", 3)
            if len(tb_parts) >= 4:
                transit_prefix = f"{tb_parts[0]}:{tb_parts[1]}:"
                transit_dest = tb_parts[3]
            else:
                transit_dest = ""
        else:
            transit_dest = ""

        for key in candidate_keys:
            found = self._find_image_by_key(self.scene_art_dir, key)
            if found is None:
                continue
            img_path, _ = found
            meta = self._read_scene_meta(key)
            if not meta:
                continue
            meta_place = str(meta.get("place_id") or "").strip()
            if meta_place != place_id:
                continue
            meta_role = str(meta.get("role_id") or "").strip()
            if meta_role and meta_role != role_id:
                continue
            meta_transit = str(meta.get("transit_bucket") or "").strip()
            meta_en_route = bool((meta.get("capture") or {}).get("en_route")) if isinstance(meta.get("capture"), Mapping) else False
            if not transit_bucket:
                if meta_transit or meta_en_route:
                    continue
            else:
                if not meta_transit:
                    continue
                if transit_prefix and not meta_transit.startswith(transit_prefix):
                    continue
                if transit_dest and not meta_transit.endswith(f":{transit_dest}"):
                    continue
            try:
                mtime_ns = int(img_path.stat().st_mtime_ns)
            except OSError:
                mtime_ns = 0
            # Prefer immutable art_* keys slightly on identical timestamps so art_key is canonical
            is_immutable = 1 if key.startswith("art_") else 0
            rank = (str(meta.get("updated_at") or ""), mtime_ns, is_immutable)
            meta_room = str(meta.get("room_id") or "").strip()
            if room_id and meta_room == room_id:
                room_matches.append((rank, key, meta))
            else:
                place_matches.append((rank, key, meta))

        for bucket, reason in ((room_matches, "room_fallback"), (place_matches, "place_fallback")):
            if not bucket:
                continue
            bucket.sort(key=lambda item: item[0], reverse=True)
            for _rank, key, meta in bucket:
                cand_loaded = self._read_image_by_key(self.scene_art_dir, key, role_id=role_id, world_id=world_id)
                if cand_loaded is not None:
                    return key, cand_loaded, meta, reason
        return None

    def get_scene_art_info(
        self,
        snapshot: SceneSnapshot | Mapping[str, Any],
        *,
        include_data_url: bool = False,
        allow_fallback: bool = True,
    ) -> dict[str, Any]:
        sig_parts = _extract_scene_signature_parts(snapshot)
        cache_key = self._scene_file_key(sig_parts)
        backend_avail, backend_label = self.get_backend_availability(role_id=sig_parts["role_id"])
        resolved = self._resolve_scene_art_entry(sig_parts, allow_fallback=allow_fallback)
        if resolved is None:
            return {
                "has_art": False,
                "cache_key": cache_key,
                "signature": sig_parts["signature"],
                "room_id": sig_parts["room_id"],
                "mood_label": sig_parts["mood_label"],
                "time_period": sig_parts["time_period"],
                "etag": "",
                "mime_type": "",
                "image_url": "",
                "backend_available": backend_avail,
                "backend_label": backend_label,
                "generated_at": "",
                "prompt_preview": "",
                "matched_reason": "miss",
            }

        serving_key, loaded, meta, matched_reason = resolved
        raw, mime, etag = loaded
        media_target = MediaTarget.resolve(self.service, sig_parts["role_id"], sig_parts["world_id"])
        meta_art_key = str(meta.get("art_key") or "").strip()
        meta_cache_key = str(meta.get("cache_key") or "").strip()
        if matched_reason == "exact":
            eff_cache_key = cache_key
            eff_art_key = meta_art_key or cache_key
            eff_url_key = cache_key
        else:
            eff_art_key = meta_art_key or serving_key
            if meta_cache_key and not meta_cache_key.startswith("art_"):
                eff_cache_key = meta_cache_key
            else:
                eff_cache_key = serving_key
            eff_url_key = serving_key
        img_w = 0
        img_h = 0
        if Image is not None and raw:
            try:
                with Image.open(io.BytesIO(raw)) as _im:
                    img_w, img_h = int(_im.width), int(_im.height)
            except Exception:
                img_w, img_h = 0, 0
        raw_meta_ratio = str(meta.get("aspect_ratio") or "").strip()
        eff_art_ratio = (
            raw_meta_ratio
            if raw_meta_ratio in SUPPORTED_SCENE_ASPECT_RATIOS
            else infer_aspect_ratio_from_size(img_w, img_h)
        )
        info: dict[str, Any] = {
            "has_art": True,
            "matched_reason": matched_reason,
            "capture": dict(meta["capture"]) if isinstance(meta.get("capture"), Mapping) else {},
            "cache_key": eff_cache_key,
            "art_key": eff_art_key,
            "place_id": sig_parts["place_id"],
            "signature": sig_parts["signature"],
            "room_id": sig_parts["room_id"],
            "mood_label": sig_parts["mood_label"],
            "time_period": sig_parts["time_period"],
            "aspect_ratio": eff_art_ratio,
            "width": img_w,
            "height": img_h,
            "etag": etag,
            "mime_type": mime,
            "image_url": media_target.link(f"./api/scene/art/{eff_url_key}", etag),
            "immutable_image_url": media_target.link(f"./api/scene/art/{eff_art_key}", etag),
            "backend_available": backend_avail,
            "backend_label": str(meta.get("backend") or backend_label),
            "generated_at": str(meta.get("updated_at") or ""),
            "prompt_preview": str(meta.get("prompt_preview") or ""),
        }
        if include_data_url:
            p_bytes, p_mime = _make_inline_preview(
                raw,
                mime,
                cache_key=f"scene_art:{eff_cache_key}",
                etag=f"{etag}:{len(raw)}",
            )
            info["data_url"] = f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}"
        return info

    async def get_scene_art_info_async(
        self,
        snapshot: SceneSnapshot,
        *,
        include_data_url: bool = False,
        allow_fallback: bool = True,
    ) -> dict[str, Any]:
        """Offload scene art disk read + optional PIL inline preview transcode off the event loop."""
        return await asyncio.to_thread(
            self.get_scene_art_info,
            snapshot,
            include_data_url=include_data_url,
            allow_fallback=allow_fallback,
        )

    def get_scene_art_bytes(self, cache_key: str, **scope: Any) -> tuple[bytes, str, str] | None:
        return self._read_image_by_key(self.scene_art_dir, cache_key, **scope)

    def get_scene_art_data_url(self, cache_key: str, **scope: Any) -> dict[str, Any] | None:
        loaded = self._read_image_by_key(self.scene_art_dir, cache_key, **scope)
        if loaded is None:
            return None
        raw, mime, etag = loaded
        meta = self._read_scene_meta(cache_key)
        meta_cache_key = str(meta.get("cache_key") or "").strip()
        meta_art_key = str(meta.get("art_key") or "").strip()
        is_art_lookup = str(cache_key or "").startswith("art_")
        # NEVER overwrite canonical cache_key with art_key when queried by art_key!
        canonical_cache_key = meta_cache_key if meta_cache_key else ("" if is_art_lookup else cache_key)
        canonical_art_key = meta_art_key if meta_art_key else (cache_key if is_art_lookup else "")
        preview_key = canonical_cache_key or cache_key
        p_bytes, p_mime = _make_inline_preview(
            raw,
            mime,
            cache_key=f"scene_art:{preview_key}",
            etag=f"{etag}:{len(raw)}",
        )
        return {
            "requested_key": cache_key,
            "cache_key": canonical_cache_key,
            "art_key": canonical_art_key,
            "etag": etag,
            "mime_type": p_mime,
            "data_url": f"data:{p_mime};base64,{base64.b64encode(p_bytes).decode('ascii')}",
        }

    async def get_scene_art_data_url_async(self, cache_key: str, **scope: Any) -> dict[str, Any] | None:
        """Non-blocking scene art inline data-URL loader (thread-pool + bounded LRU preview cache)."""
        return await asyncio.to_thread(self.get_scene_art_data_url, cache_key, **scope)
