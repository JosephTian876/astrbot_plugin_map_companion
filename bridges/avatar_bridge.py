"""Safe Character Avatar Manager & Auto-Sync Bridge for ``astrbot_plugin_map_companion``.

Strictly lives in ``bridges/`` (outside ``core/``) so ``core/`` remains 100%
free of host/sibling plugin coupling.

Precedence order:
1. ``character_avatar_mode == "custom"`` -> user's uploaded local avatar first,
   then configured ``character_avatar_url`` (validated ``http://`` / ``https://``).
2. ``character_avatar_mode == "auto_sync"`` (default) -> auto-synced avatar from
   ``astrbot_plugin_private_companion`` in strict priority:
   (a) ``role.profile.avatar_data_url`` (陪伴小屋 → 自我 → 角色档案头像 — FIRST priority!),
   (b) companion ``panel_brand_icon`` / native ``together`` cached Bot avatar,
   (c) ``reference_assets`` portrait ONLY as last fallback!
3. Graceful fallback -> ``source = "monogram"`` (frontend renders stylized monogram).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import inspect
import io
import ipaddress
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover - optional thumbnail resize
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

try:
    from ..core.map_service import MapCompanionService
    from ..core.proxy_config import (
        get_configured_proxy,
        http_get_bytes,
        normalize_bypass_domains,
    )
    from ..core.world_models import DEFAULT_ROLE_ID, DEFAULT_ROLE_NAME, utc_now_iso
except ImportError:
    from core.map_service import MapCompanionService
    from core.proxy_config import (
        get_configured_proxy,
        http_get_bytes,
        normalize_bypass_domains,
    )
    from core.world_models import DEFAULT_ROLE_ID, DEFAULT_ROLE_NAME, utc_now_iso

from .companion_bridge import discover_private_companion_api

logger = logging.getLogger(__name__)

MAX_AVATAR_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB strict cap (character avatar)
MAX_USER_AVATAR_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MiB strict cap (user avatar)
USER_AVATAR_CACHE_TTL_SECONDS = 3600.0  # 1 hour TTL for cached QQ avatar
_SAFE_ROLE_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
_QQ_DIGITS_RE = re.compile(r"^[1-9][0-9]{4,14}$")
_DATA_URL_RE = re.compile(r"^data:([^;,]+);base64,(.+)$", re.DOTALL | re.IGNORECASE)
_IMAGE_EXTS: tuple[tuple[str, str], ...] = (
    ("png", "image/png"),
    ("jpg", "image/jpeg"),
    ("webp", "image/webp"),
)
USER_INITIALS_SVG: bytes = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">'
    b'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    b'<stop offset="0%" stop-color="#3b82f6"/><stop offset="100%" stop-color="#1d4ed8"/>'
    b"</linearGradient></defs>"
    b'<circle cx="64" cy="64" r="62" fill="url(#g)" stroke="#ffffff" stroke-width="4"/>'
    b'<text x="64" y="81" text-anchor="middle" fill="#ffffff" '
    b'font-family="system-ui,-apple-system,Segoe UI,PingFang SC,Microsoft YaHei,sans-serif" '
    b'font-size="54" font-weight="600">\xe4\xbd\xa0</text></svg>'
)


def detect_avatar_image_format(data: bytes) -> tuple[str, str] | None:
    """Strictly inspect magic bytes; allow ONLY PNG, JPEG, or WebP."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        return None
    head = bytes(data[:12])
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def validate_avatar_filename(filename: str | None) -> str:
    """Reject path traversal or control characters in uploaded filenames."""
    raw = str(filename or "").strip()
    if not raw:
        return "avatar"
    if (
        ".." in raw
        or "/" in raw
        or "\\" in raw
        or "\x00" in raw
        or any(ord(ch) < 32 for ch in raw)
    ):
        raise ValueError("文件名包含非法路径字符，已拒绝上传。")
    return raw[:120]


def validate_custom_avatar_url(raw: str | None) -> str:
    """Validate optional custom avatar URL (empty or http/https only)."""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    if len(text) > 1024 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("自定义头像链接格式无效：不能包含空格或控制字符。")
    parsed = urlparse(text)
    if (parsed.scheme or "").lower() not in ("http", "https") or not (parsed.hostname or "").strip():
        raise ValueError("自定义头像链接仅支持 http:// 或 https:// 地址。")
    return text


def sanitize_role_slug(role_id: str | None) -> str:
    """Produce a guaranteed traversal-proof slug for avatar storage filenames."""
    raw = str(role_id or "default").strip()
    if _SAFE_ROLE_RE.fullmatch(raw):
        return raw
    return "role_" + hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _make_inline_thumbnail(data: bytes, mime_type: str, *, max_dim: int = 384) -> tuple[bytes, str]:
    """Downscale very large avatars for fast iframe bridge data URLs while keeping crisp retina quality."""
    if len(data) <= 220 * 1024 or Image is None:
        return data, mime_type
    try:
        with Image.open(io.BytesIO(data)) as img:
            if ImageOps is not None:
                img = ImageOps.exif_transpose(img)
            img.thumbnail((max_dim, max_dim))
            out = io.BytesIO()
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            if has_alpha:
                img.convert("RGBA").save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png"
            img.convert("RGB").save(out, format="JPEG", quality=86, optimize=True)
            return out.getvalue(), "image/jpeg"
    except Exception:
        return data, mime_type


class CharacterAvatarBridge:
    """Manages custom uploads, custom URLs, and safe auto-sync from ``private_companion``."""

    def __init__(
        self,
        service: MapCompanionService,
        *,
        host_api_fn: Callable[[], Any | None] | None = None,
        companion_connected_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.service = service
        self._host_api_fn = host_api_fn or discover_private_companion_api
        self._companion_connected_fn = companion_connected_fn or (lambda: False)
        self.avatars_dir = (self.service.data_dir / "avatars").resolve()
        self.avatars_dir.mkdir(parents=True, exist_ok=True)
        self._inline_cache: dict[str, tuple[str, str]] = {}  # etag -> (mime, data_url)

    def _safe_avatar_path(self, name: str) -> Path:
        if ".." in name or "/" in name or "\\" in name or "\x00" in name:
            raise ValueError("非法头像文件路径")
        candidate = (self.avatars_dir / name).resolve()
        candidate.relative_to(self.avatars_dir)
        return candidate

    def _active_role(self, role_id: str | None = None, role_name: str | None = None) -> tuple[str, str]:
        try:
            rid, world, _, _ = self.service.resolve_active_context(role_id=role_id)
            return rid, (role_name or world.role_name or str(self.service.config.get("default_role_name") or DEFAULT_ROLE_NAME))
        except Exception:
            rid = str(role_id or self.service.config.get("default_role_id") or DEFAULT_ROLE_ID)
            rname = str(role_name or self.service.config.get("default_role_name") or DEFAULT_ROLE_NAME)
            return rid, rname

    def _find_stored_file(self, prefix: str, role_id: str) -> tuple[Path, str] | None:
        slug = sanitize_role_slug(role_id)
        for ext, mime in _IMAGE_EXTS:
            path = self._safe_avatar_path(f"{prefix}_{slug}.{ext}")
            if path.is_file():
                return path, mime
        return None

    def _write_stored_file(
        self,
        prefix: str,
        role_id: str,
        data: bytes,
        *,
        source_detail: str = "",
    ) -> dict[str, Any]:
        if not data or len(data) > MAX_AVATAR_UPLOAD_BYTES:
            raise ValueError(
                f"头像文件为空或超过 {MAX_AVATAR_UPLOAD_BYTES // (1024 * 1024)} MB 大小上限。"
            )
        detected = detect_avatar_image_format(data)
        if detected is None:
            raise ValueError("仅支持 PNG、JPEG 或 WebP 格式的图片文件（已校验文件头魔数）。")
        mime_type, ext = detected
        slug = sanitize_role_slug(role_id)

        # Clean old extensions for the same prefix/role
        for old_ext, _ in _IMAGE_EXTS:
            old_path = self._safe_avatar_path(f"{prefix}_{slug}.{old_ext}")
            if old_ext != ext and old_path.exists():
                try:
                    old_path.unlink()
                except OSError:
                    pass

        target = self._safe_avatar_path(f"{prefix}_{slug}.{ext}")
        tmp = self._safe_avatar_path(f"{prefix}_{slug}.{ext}.tmp")
        tmp.write_bytes(data)
        tmp.replace(target)

        etag = hashlib.sha256(data).hexdigest()[:16]
        meta_path = self._safe_avatar_path(f"{prefix}_{slug}.meta.json")
        meta = {
            "etag": etag,
            "mime_type": mime_type,
            "size_bytes": len(data),
            "source_detail": source_detail,
            "updated_at": utc_now_iso(),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        self._inline_cache.pop(etag, None)
        return meta

    def _read_file_and_etag(self, path: Path, fallback_mime: str) -> tuple[bytes, str, str] | None:
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_AVATAR_UPLOAD_BYTES:
            return None
        detected = detect_avatar_image_format(raw)
        if detected is None:
            return None
        mime_type = detected[0] or fallback_mime
        etag = hashlib.sha256(raw).hexdigest()[:16]
        return raw, mime_type, etag

    def _avatar_mode(self) -> str:
        raw = str(self.service.config.get("character_avatar_mode") or "auto_sync").strip().lower()
        return "custom" if raw == "custom" else "auto_sync"

    def _custom_url(self) -> str:
        raw = str(self.service.config.get("character_avatar_url") or "").strip()
        try:
            return validate_custom_avatar_url(raw)
        except ValueError:
            return ""

    def _to_data_url(self, raw: bytes, mime_type: str, etag: str) -> str:
        cached = self._inline_cache.get(etag)
        if cached is not None:
            return cached[1]
        thumb_bytes, thumb_mime = _make_inline_thumbnail(raw, mime_type)
        b64 = base64.b64encode(thumb_bytes).decode("ascii")
        data_url = f"data:{thumb_mime};base64,{b64}"
        if len(self._inline_cache) > 16:
            self._inline_cache.clear()
        self._inline_cache[etag] = (thumb_mime, data_url)
        return data_url

    # ------------------------------------------------- Read & Resolve Chain
    def get_avatar_info(
        self,
        *,
        role_id: str | None = None,
        role_name: str | None = None,
        include_data_url: bool = False,
    ) -> dict[str, Any]:
        """Resolve current character avatar metadata following the strict precedence chain."""
        rid, rname = self._active_role(role_id, role_name)
        mode = self._avatar_mode()
        custom_url = self._custom_url()
        custom_file = self._find_stored_file("custom", rid)
        synced_file = self._find_stored_file("synced", rid)

        info: dict[str, Any] = {
            "role_id": rid,
            "role_name": rname,
            "mode": mode,
            "source": "monogram",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "custom_url": custom_url,
            "custom_upload_exists": custom_file is not None,
            "synced_available": synced_file is not None,
            "companion_connected": bool(self._companion_connected_fn()),
        }
        if include_data_url:
            info["data_url"] = ""

        # Precedence 1: custom mode -> uploaded local file, then validated custom URL
        if mode == "custom":
            if custom_file is not None:
                loaded = self._read_file_and_etag(custom_file[0], custom_file[1])
                if loaded is not None:
                    raw, mime, etag = loaded
                    info.update(
                        source="custom_upload",
                        has_image=True,
                        etag=etag,
                        mime_type=mime,
                        image_url=f"./api/avatar/character?v={etag}",
                    )
                    if include_data_url:
                        info["data_url"] = self._to_data_url(raw, mime, etag)
                    return info
            if custom_url:
                etag = hashlib.sha256(custom_url.encode("utf-8")).hexdigest()[:16]
                info.update(
                    source="custom_url",
                    has_image=True,
                    etag=etag,
                    mime_type="",
                    image_url=custom_url,
                )
                return info
            return info

        # Precedence 2: auto_sync mode (default) -> synced avatar from private_companion
        if synced_file is not None:
            loaded = self._read_file_and_etag(synced_file[0], synced_file[1])
            if loaded is not None:
                raw, mime, etag = loaded
                source_detail = ""
                try:
                    meta_path = self._safe_avatar_path(f"synced_{sanitize_role_slug(rid)}.meta.json")
                    if meta_path.is_file():
                        meta_doc = json.loads(meta_path.read_text(encoding="utf-8"))
                        source_detail = str(meta_doc.get("source_detail") or "")
                except Exception:
                    source_detail = ""
                info.update(
                    source="companion_sync",
                    source_detail=source_detail,
                    has_image=True,
                    etag=etag,
                    mime_type=mime,
                    image_url=f"./api/avatar/character?v={etag}",
                )
                if include_data_url:
                    info["data_url"] = self._to_data_url(raw, mime, etag)
                return info

        # Precedence 3: graceful stylized monogram fallback
        return info

    def get_avatar_bytes(self, *, role_id: str | None = None) -> tuple[bytes, str, str] | None:
        """Return ``(bytes, mime_type, etag)`` for the currently active local avatar, or None."""
        rid, _ = self._active_role(role_id)
        mode = self._avatar_mode()
        target_file = (
            self._find_stored_file("custom", rid)
            if mode == "custom"
            else self._find_stored_file("synced", rid)
        )
        if target_file is None:
            return None
        return self._read_file_and_etag(target_file[0], target_file[1])

    # ------------------------------------------------------- Custom Upload
    def save_uploaded_avatar(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
        role_id: str | None = None,
        switch_to_custom: bool = True,
    ) -> dict[str, Any]:
        """Validate and save a user-uploaded avatar (PNG/JPEG/WebP, <= 5 MB, 0 path traversal)."""
        validate_avatar_filename(filename)
        payload = raw_bytes
        if payload is None:
            raw_b64 = ""
            if data_url:
                m = _DATA_URL_RE.match(str(data_url).strip())
                if not m:
                    raise ValueError("上传图片数据格式无效，请重新选择 PNG / JPEG / WebP 图片。")
                raw_b64 = m.group(2)
            elif base64_str:
                raw_b64 = str(base64_str).strip()
            if not raw_b64:
                raise ValueError("未收到图片内容，请选择一张本地图片后重试。")
            # Guard memory BEFORE decoding base64
            max_b64_len = ((MAX_AVATAR_UPLOAD_BYTES + 2) // 3) * 4 + 1024
            if len(raw_b64) > max_b64_len:
                raise ValueError("头像图片超过 5 MB 大小上限，请压缩后再上传。")
            try:
                payload = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("图片 Base64 编码无效，请重新选择图片。") from exc

        rid, rname = self._active_role(role_id)
        self._write_stored_file("custom", rid, payload, source_detail="user_upload")

        if switch_to_custom:
            self.service.config["character_avatar_mode"] = "custom"
            self.service.storage.save_setting("character_avatar_mode", "custom")

        info = self.get_avatar_info(role_id=rid, role_name=rname, include_data_url=True)
        self.service.publish_sse_event(
            "avatar_updated",
            {
                "target": "character",
                "role_id": rid,
                "mode": info.get("mode", "custom"),
                "etag": info.get("etag", ""),
                "has_image": bool(info.get("has_image")),
                "avatar": {k: v for k, v in info.items() if k != "data_url"},
            },
        )
        return {
            "ok": True,
            "avatar": info,
            "config": self.service._public_config(),
            "message": "自定义角色头像已保存并生效。",
        }

    # --------------------------------- Auto-Sync from private_companion V2
    async def sync_from_companion(
        self,
        *,
        role_id: str | None = None,
        host_api: Any | None = None,
        switch_to_auto_sync: bool = False,
    ) -> dict[str, Any]:
        """Pull and cache the character avatar from ``astrbot_plugin_private_companion``."""
        rid, rname = self._active_role(role_id)
        if switch_to_auto_sync:
            self.service.config["character_avatar_mode"] = "auto_sync"
            self.service.storage.save_setting("character_avatar_mode", "auto_sync")

        api = host_api or self._host_api_fn()
        if api is None:
            info = self.get_avatar_info(role_id=rid, role_name=rname, include_data_url=True)
            return {
                "ok": False,
                "synced": False,
                "avatar": info,
                "config": self.service._public_config(),
                "message": "尚未检测到运行中的「我会永远陪着你 V2」插件，当前保持默认首字徽章或本地缓存。",
            }

        extracted = await self._extract_avatar_from_host(api, role_id=rid)
        if extracted is None:
            info = self.get_avatar_info(role_id=rid, role_name=rname, include_data_url=True)
            return {
                "ok": False,
                "synced": False,
                "avatar": info,
                "config": self.service._public_config(),
                "message": "已连接陪伴插件，但尚未检测到可用的角色参考图或 Bot 头像（可先在陪伴小屋上传形象参考图，或在此上传自定义头像）。",
            }

        raw_bytes, source_detail = extracted
        self._write_stored_file("synced", rid, raw_bytes, source_detail=source_detail)
        info = self.get_avatar_info(role_id=rid, role_name=rname, include_data_url=True)
        self.service.publish_sse_event(
            "avatar_updated",
            {
                "target": "character",
                "role_id": rid,
                "mode": info.get("mode", "auto_sync"),
                "etag": info.get("etag", ""),
                "has_image": bool(info.get("has_image")),
                "avatar": {k: v for k, v in info.items() if k != "data_url"},
            },
        )
        return {
            "ok": True,
            "synced": True,
            "source_detail": source_detail,
            "avatar": info,
            "config": self.service._public_config(),
            "message": f"已从陪伴插件同步最新角色头像（{source_detail}）。",
        }

    async def _extract_avatar_from_host(self, api: Any, *, role_id: str) -> tuple[bytes, str] | None:
        """Safely probe ``private_companion`` for character avatar bytes in strict priority:

        1. ``role.profile.avatar_data_url`` (陪伴小屋 → 自我 → 角色档案头像 — FIRST priority!)
        2. Companion ``panel_brand_icon`` / native ``together`` cached Bot avatar
        3. ``reference_assets`` portrait ONLY as last fallback!
        """
        # 0. Explicit helper method if host API exposes one
        for method_name in ("get_character_avatar", "get_role_avatar"):
            fn = getattr(api, method_name, None)
            if callable(fn):
                try:
                    res = fn(role_id=role_id)
                    if inspect.isawaitable(res):
                        res = await res
                    parsed = self._coerce_avatar_payload(res)
                    if parsed is not None:
                        return parsed, "陪伴插件角色接口"
                except TypeError:
                    try:
                        res = fn()
                        if inspect.isawaitable(res):
                            res = await res
                        parsed = self._coerce_avatar_payload(res)
                        if parsed is not None:
                            return parsed, "陪伴插件角色接口"
                    except Exception:
                        pass
                except Exception as exc:
                    logger.debug("Host avatar method %s skipped: %s", method_name, exc)

        controller = getattr(api, "controller", None)
        if controller is None:
            return None

        # 1. FIRST PRIORITY: 陪伴小屋「自我 → 角色档案」真实头像 (role.profile.avatar_data_url)
        try:
            profile_bytes = await asyncio.to_thread(
                self._read_v2_role_profile_avatar_sync, controller, role_id
            )
        except Exception:
            profile_bytes = self._read_v2_role_profile_avatar_sync(controller, role_id)
        if profile_bytes is not None:
            return profile_bytes, "陪伴小屋角色档案头像"

        # 2a. SECOND PRIORITY: Companion panel_brand_icon (if customized)
        try:
            brand_bytes = await asyncio.to_thread(self._read_companion_brand_icon_sync, controller)
        except Exception:
            brand_bytes = None
        if brand_bytes is not None:
            return brand_bytes, "陪伴小屋面板图标"

        # 2b. SECOND PRIORITY: Native ``together`` extension cached/resolved Bot avatar
        together_bytes = await self._read_together_avatar(controller)
        if together_bytes is not None:
            return together_bytes, "陪伴插件 Bot 头像"

        # 3. LAST FALLBACK: V2 SQLite reference_assets portrait
        try:
            ref_bytes = await asyncio.to_thread(self._read_v2_reference_portrait_sync, controller)
        except Exception:
            ref_bytes = self._read_v2_reference_portrait_sync(controller)
        if ref_bytes is not None:
            return ref_bytes, "陪伴小屋形象参考图"

        return None

    @staticmethod
    def _decode_avatar_data_url(raw_val: Any) -> bytes | None:
        if not isinstance(raw_val, str):
            return None
        text = raw_val.strip()
        if not text:
            return None
        # Unwrap JSON-encoded string if value_json was stored as '"data:image/..."'
        if text.startswith('"') and text.endswith('"'):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, str):
                    text = parsed.strip()
            except Exception:
                pass
        m = _DATA_URL_RE.match(text)
        if not m:
            return None
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except Exception:
            return None
        if not (12 <= len(raw) <= MAX_AVATAR_UPLOAD_BYTES):
            return None
        return raw if detect_avatar_image_format(raw) is not None else None

    @classmethod
    def _query_role_profile_avatar_from_reader(
        cls,
        read_all_fn: Callable[[str, tuple[Any, ...]], Any],
        role_id: str,
    ) -> bytes | None:
        sql = (
            "SELECT target_key, value_json, revision "
            "FROM configuration_values "
            "WHERE field_id IN ('role.profile.avatar_data_url', 'role_profile.settings.avatar_data_url') "
            "  AND value_json IS NOT NULL "
            "  AND value_json != '' "
            "  AND value_json != '\"\"' "
            "ORDER BY revision DESC "
            "LIMIT 16"
        )
        try:
            rows = read_all_fn(sql, ())
        except Exception:
            return None
        if not rows:
            return None

        role_needle = str(role_id or "").strip().lower()
        fallback_bytes: bytes | None = None
        for row in rows:
            try:
                target_key = str(row["target_key"] or "").lower()
                val_json = row["value_json"]
            except Exception:
                target_key = str(row.get("target_key") or "").lower() if isinstance(row, dict) else ""
                val_json = row.get("value_json") if isinstance(row, dict) else None
            decoded = cls._decode_avatar_data_url(val_json)
            if decoded is None:
                continue
            if role_needle and role_needle in target_key:
                return decoded
            if fallback_bytes is None:
                fallback_bytes = decoded
        return fallback_bytes

    @classmethod
    def _read_v2_role_profile_avatar_sync(cls, controller: Any, role_id: str = "") -> bytes | None:
        """Read ``role.profile.avatar_data_url`` from V2 side configuration store or main SQLite DB."""
        runtime = getattr(controller, "runtime", None)
        if runtime is None:
            session = getattr(controller, "session", None) or getattr(controller, "last_session", None)
            runtime = getattr(getattr(session, "application", None), "runtime", None)

        # 1. Check live runtime.configuration_store FIRST (V2 side store configuration/companion-v2.sqlite3),
        #    then live main runtime store (legacy/unmigrated installations).
        stores: list[Any] = []
        if runtime is not None:
            cfg_store = getattr(runtime, "configuration_store", None)
            if cfg_store is not None:
                stores.append(cfg_store)
            if runtime not in stores:
                stores.append(runtime)
        for store in stores:
            read_all = getattr(store, "read_all", None)
            if callable(read_all):
                found = cls._query_role_profile_avatar_from_reader(read_all, role_id)
                if found is not None:
                    return found

        # 2. Direct read-only SQLite fallback if controller/runtime exposes data_root
        raw_root = getattr(controller, "data_root", None) or getattr(runtime, "data_root", None)
        if isinstance(raw_root, (str, Path)):
            root = Path(raw_root)
            db_candidates = (
                root / "configuration" / "companion-v2.sqlite3",
                root / "companion-v2.sqlite3",
            )
            for db_path in db_candidates:
                if not db_path.is_file():
                    continue
                conn = None
                try:
                    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.5)
                    conn.row_factory = sqlite3.Row
                    found = cls._query_role_profile_avatar_from_reader(
                        lambda sql, params: conn.execute(sql, params).fetchall(),
                        role_id,
                    )
                    if found is not None:
                        return found
                except Exception:
                    continue
                finally:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
        return None

    @staticmethod
    def _read_companion_brand_icon_sync(controller: Any) -> bytes | None:
        """Read customized companion ``panel_brand_icon.*`` from ``private_companion`` data_root."""
        runtime = getattr(controller, "runtime", None)
        raw_root = getattr(controller, "data_root", None) or getattr(runtime, "data_root", None)
        if not isinstance(raw_root, (str, Path)):
            return None
        root = Path(raw_root)
        if not root.is_dir():
            return None
        for ext in ("png", "jpg", "webp"):
            candidate = root / f"panel_brand_icon.{ext}"
            try:
                if candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size <= MAX_AVATAR_UPLOAD_BYTES:
                    raw = candidate.read_bytes()
                    if detect_avatar_image_format(raw) is not None:
                        return raw
            except OSError:
                continue
        return None

    @staticmethod
    def _coerce_avatar_payload(res: Any) -> bytes | None:
        if isinstance(res, (bytes, bytearray)):
            raw = bytes(res)
            return raw if (len(raw) <= MAX_AVATAR_UPLOAD_BYTES and detect_avatar_image_format(raw)) else None
        if isinstance(res, Path):
            if res.is_file() and res.stat().st_size <= MAX_AVATAR_UPLOAD_BYTES:
                raw = res.read_bytes()
                return raw if detect_avatar_image_format(raw) else None
            return None
        if isinstance(res, dict):
            if isinstance(res.get("bytes"), (bytes, bytearray)):
                return CharacterAvatarBridge._coerce_avatar_payload(res["bytes"])
            if isinstance(res.get("path"), (str, Path)):
                p = Path(res["path"])
                return CharacterAvatarBridge._coerce_avatar_payload(p)
            if isinstance(res.get("data_url"), str):
                m = _DATA_URL_RE.match(res["data_url"].strip())
                if m:
                    try:
                        raw = base64.b64decode(m.group(2), validate=True)
                        return CharacterAvatarBridge._coerce_avatar_payload(raw)
                    except Exception:
                        return None
        return None

    @staticmethod
    def _read_v2_reference_portrait_sync(controller: Any) -> bytes | None:
        """Read the highest-priority active identity/character reference portrait from V2 runtime."""
        runtime = getattr(controller, "runtime", None)
        if runtime is None:
            session = getattr(controller, "session", None) or getattr(controller, "last_session", None)
            runtime = getattr(getattr(session, "application", None), "runtime", None)
        if runtime is None:
            return None
        read_all = getattr(runtime, "read_all", None)
        if not callable(read_all):
            return None
        try:
            rows = read_all(
                """
                SELECT a.owner_key, a.asset_id, a.role, a.media_ref, a.content_hash,
                       p.content AS payload_bytes
                FROM reference_assets a
                LEFT JOIN reference_asset_payloads p
                  ON p.owner_key = a.owner_key AND p.asset_id = a.asset_id
                WHERE a.state = 'active' AND a.kind = 'reference_image'
                ORDER BY CASE WHEN a.role = 'identity' THEN 0 ELSE 1 END,
                         a.position ASC, a.created_at ASC
                LIMIT 8
                """,
                (),
            )
        except Exception:
            return None

        for row in rows or ():
            try:
                payload = row["payload_bytes"]
            except Exception:
                payload = row.get("payload_bytes") if isinstance(row, dict) else None
            if isinstance(payload, memoryview):
                payload = payload.tobytes()
            if isinstance(payload, (bytes, bytearray)) and 12 <= len(payload) <= MAX_AVATAR_UPLOAD_BYTES:
                raw = bytes(payload)
                if detect_avatar_image_format(raw) is not None:
                    return raw
            # Fallback: check local media_ref path if present and readable
            try:
                media_ref = row["media_ref"]
            except Exception:
                media_ref = row.get("media_ref") if isinstance(row, dict) else ""
            if isinstance(media_ref, str) and media_ref.strip():
                p = Path(media_ref.strip())
                if p.is_file():
                    try:
                        if p.stat().st_size <= MAX_AVATAR_UPLOAD_BYTES:
                            raw = p.read_bytes()
                            if detect_avatar_image_format(raw) is not None:
                                return raw
                    except OSError:
                        pass
        return None

    @staticmethod
    async def _read_together_avatar(controller: Any) -> bytes | None:
        """Read the synced Bot QQ avatar from ``private_companion``'s ``together`` extension."""
        native_extensions = getattr(controller, "native_extensions", None)
        getter = getattr(native_extensions, "service", None) if native_extensions is not None else None
        if not callable(getter):
            return None
        try:
            together = getter("together")
        except Exception:
            return None
        if together is None:
            return None

        # Prefer already-cached QQ raster avatars first (instant, zero network wait)
        cache_dir = getattr(together, "_avatar_cache_dir", None)
        if isinstance(cache_dir, (str, Path)):
            cdir = Path(cache_dir)
            if cdir.is_dir():
                for candidate in sorted(cdir.glob("qq-*"), key=lambda p: p.stat().st_mtime, reverse=True):
                    if candidate.is_file() and candidate.stat().st_size <= MAX_AVATAR_UPLOAD_BYTES:
                        raw = candidate.read_bytes()
                        if detect_avatar_image_format(raw) is not None:
                            return raw

        resolver = getattr(together, "resolve_avatar_path", None)
        if callable(resolver):
            try:
                resolved = resolver()
                if inspect.isawaitable(resolved):
                    resolved = await asyncio.wait_for(resolved, timeout=4.0)
                if isinstance(resolved, (str, Path)):
                    p = Path(resolved)
                    if (
                        p.is_file()
                        and p.name != "default-avatar.svg"
                        and p.stat().st_size <= MAX_AVATAR_UPLOAD_BYTES
                    ):
                        raw = p.read_bytes()
                        if detect_avatar_image_format(raw) is not None:
                            return raw
            except Exception as exc:
                logger.debug("together.resolve_avatar_path skipped: %s", exc)
        return None


def normalize_user_avatar_mode(raw: Any) -> str:
    """Normalize ``user_avatar_mode`` strictly to ``auto_qq`` | ``custom`` | ``initials``."""
    val = str(raw or "auto_qq").strip().lower()
    if val in ("auto_qq", "custom", "initials"):
        return val
    return "auto_qq"


def validate_safe_public_avatar_url(raw: str | None) -> str:
    """Validate remote user avatar URL while blocking loopback/private SSRF targets."""
    cleaned = validate_custom_avatar_url(raw)
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("拒绝访问本地或内网地址作为用户头像。")
    try:
        ip_obj = ipaddress.ip_address(host.strip("[]"))
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
        ):
            raise ValueError("拒绝访问私网或环回 IP 作为用户头像。")
    except ValueError as exc:
        if "拒绝访问" in str(exc):
            raise
    return cleaned


class UserAvatarBridge:
    """Manages User ("你") avatar: Auto-Sync QQ (via CompanionBridge snapshot) / Custom Upload / Initials.

    ZERO hardcoded QQ IDs, strict 4 MiB + PNG/JPEG/WebP magic-byte validation,
    local ETag/TTL caching, proxy-aware remote fetch, and SSE ``avatar_updated`` emission.
    """

    def __init__(
        self,
        service: MapCompanionService,
        *,
        companion_snapshot_fn: Callable[[], dict[str, Any] | None] | None = None,
        http_fetcher: Callable[..., Any] | None = None,
        cache_ttl_seconds: float = USER_AVATAR_CACHE_TTL_SECONDS,
    ) -> None:
        self.service = service
        self._companion_snapshot_fn = companion_snapshot_fn
        self._http_fetcher = http_fetcher or http_get_bytes
        self.cache_ttl_seconds = max(30.0, float(cache_ttl_seconds))
        self.avatars_dir = (self.service.data_dir / "avatars").resolve()
        self.avatars_dir.mkdir(parents=True, exist_ok=True)
        self._inline_cache: dict[str, tuple[str, str]] = {}
        self._fetch_lock = asyncio.Lock()

    def _safe_path(self, name: str) -> Path:
        if ".." in name or "/" in name or "\\" in name or "\x00" in name:
            raise ValueError("非法用户头像文件路径")
        candidate = (self.avatars_dir / name).resolve()
        candidate.relative_to(self.avatars_dir)
        return candidate

    def get_mode(self) -> str:
        return normalize_user_avatar_mode(self.service.config.get("user_avatar_mode", "auto_qq"))

    def _find_file(self, prefix: str) -> tuple[Path, str] | None:
        for ext, mime in _IMAGE_EXTS:
            path = self._safe_path(f"{prefix}.{ext}")
            if path.is_file():
                return path, mime
        return None

    def _read_meta(self, prefix: str) -> dict[str, Any]:
        meta_path = self._safe_path(f"{prefix}.meta.json")
        if not meta_path.is_file():
            return {}
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return dict(data) if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_file(
        self,
        prefix: str,
        data: bytes,
        *,
        source_url: str = "",
        source_detail: str = "",
    ) -> dict[str, Any]:
        if not data or len(data) > MAX_USER_AVATAR_UPLOAD_BYTES:
            raise ValueError(
                f"用户头像为空或超过 {MAX_USER_AVATAR_UPLOAD_BYTES // (1024 * 1024)} MB 大小上限。"
            )
        detected = detect_avatar_image_format(data)
        if detected is None:
            raise ValueError("仅支持 PNG、JPEG 或 WebP 格式的图片文件（已校验文件头魔数）。")
        mime_type, ext = detected
        for old_ext, _ in _IMAGE_EXTS:
            old_path = self._safe_path(f"{prefix}.{old_ext}")
            if old_ext != ext and old_path.exists():
                try:
                    old_path.unlink()
                except OSError:
                    pass
        target = self._safe_path(f"{prefix}.{ext}")
        tmp = self._safe_path(f"{prefix}.{ext}.tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        etag = hashlib.sha256(data).hexdigest()[:16]
        meta = {
            "etag": etag,
            "mime_type": mime_type,
            "size_bytes": len(data),
            "source_url": source_url,
            "source_detail": source_detail,
            "fetched_at": time.time(),
            "updated_at": utc_now_iso(),
        }
        self._safe_path(f"{prefix}.meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
        self._inline_cache.pop(etag, None)
        return meta

    def _read_file_and_etag(self, path: Path, fallback_mime: str) -> tuple[bytes, str, str] | None:
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > MAX_USER_AVATAR_UPLOAD_BYTES:
            return None
        detected = detect_avatar_image_format(raw)
        if detected is None:
            return None
        mime_type = detected[0] or fallback_mime
        etag = hashlib.sha256(raw).hexdigest()[:16]
        return raw, mime_type, etag

    def _to_data_url(self, raw: bytes, mime_type: str, etag: str) -> str:
        cached = self._inline_cache.get(etag)
        if cached is not None:
            return cached[1]
        thumb_bytes, thumb_mime = _make_inline_thumbnail(raw, mime_type, max_dim=256)
        b64 = base64.b64encode(thumb_bytes).decode("ascii")
        data_url = f"data:{thumb_mime};base64,{b64}"
        if len(self._inline_cache) > 8:
            self._inline_cache.clear()
        self._inline_cache[etag] = (thumb_mime, data_url)
        return data_url

    def _resolve_companion_snapshot(self) -> dict[str, Any]:
        fn = self._companion_snapshot_fn or getattr(self.service, "_companion_snapshot_fn", None)
        if callable(fn):
            try:
                res = fn()
                if isinstance(res, dict):
                    return res
            except Exception as exc:
                logger.debug("User avatar companion snapshot probe skipped: %s", exc)
        return {}

    def _resolve_qq_source_url(self) -> tuple[str, bytes | None]:
        """Dynamically resolve user's QQ avatar URL or inline bytes from CompanionBridge (0 hardcoded IDs!)."""
        snap = self._resolve_companion_snapshot()
        if not snap:
            return "", None

        # Check optional inline data_url / bytes first
        raw_inline = snap.get("user_avatar_bytes")
        if isinstance(raw_inline, (bytes, bytearray)) and 12 <= len(raw_inline) <= MAX_USER_AVATAR_UPLOAD_BYTES:
            if detect_avatar_image_format(bytes(raw_inline)) is not None:
                return "inline:snapshot", bytes(raw_inline)
        inline_data_url = str(snap.get("user_avatar_data_url") or "").strip()
        if inline_data_url:
            decoded = CharacterAvatarBridge._decode_avatar_data_url(inline_data_url)
            if decoded is not None and len(decoded) <= MAX_USER_AVATAR_UPLOAD_BYTES:
                return "inline:snapshot", decoded

        direct_url = str(snap.get("user_avatar_url") or "").strip()
        if direct_url:
            try:
                return validate_safe_public_avatar_url(direct_url), None
            except ValueError:
                pass

        raw_uid = str(snap.get("user_id") or "").strip()
        if _QQ_DIGITS_RE.fullmatch(raw_uid):
            return f"https://q1.qlogo.cn/g?b=qq&nk={raw_uid}&s=640", None
        return "", None

    def get_user_avatar_info(self, *, include_data_url: bool = False) -> dict[str, Any]:
        """Synchronous metadata resolution for ``/api/bootstrap`` and ``/api/state``."""
        mode = self.get_mode()
        custom_file = self._find_file("user_custom")
        qq_file = self._find_file("user_qq_cache")
        qq_url, qq_inline = self._resolve_qq_source_url()
        qq_available = bool(qq_file is not None or qq_url or qq_inline is not None)

        info: dict[str, Any] = {
            "mode": mode,
            "source": "initials",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "user_avatar_mode": mode,
            "user_avatar_url": "",
            "custom_upload_exists": custom_file is not None,
            "qq_available": qq_available,
        }
        if include_data_url:
            info["data_url"] = ""

        if mode == "initials":
            return info

        if mode == "custom":
            if custom_file is not None:
                loaded = self._read_file_and_etag(custom_file[0], custom_file[1])
                if loaded is not None:
                    raw, mime, etag = loaded
                    url = f"./api/avatar/user?v={etag}"
                    info.update(
                        source="custom_upload",
                        has_image=True,
                        etag=etag,
                        mime_type=mime,
                        image_url=url,
                        user_avatar_url=url,
                    )
                    if include_data_url:
                        info["data_url"] = self._to_data_url(raw, mime, etag)
                    return info
            return info

        # mode == "auto_qq"
        if qq_file is not None:
            loaded = self._read_file_and_etag(qq_file[0], qq_file[1])
            if loaded is not None:
                raw, mime, etag = loaded
                url = f"./api/avatar/user?v={etag}"
                info.update(
                    source="auto_qq",
                    has_image=True,
                    etag=etag,
                    mime_type=mime,
                    image_url=url,
                    user_avatar_url=url,
                )
                if include_data_url:
                    info["data_url"] = self._to_data_url(raw, mime, etag)
                return info

        if qq_url or qq_inline is not None:
            # Lazily fetched on first GET /api/avatar/user
            info.update(
                source="auto_qq_pending",
                has_image=True,
                image_url="./api/avatar/user",
                user_avatar_url="./api/avatar/user",
            )
            return info

        return info

    async def ensure_user_avatar_bytes(
        self,
        *,
        force_refresh: bool = False,
    ) -> tuple[bytes, str, str] | None:
        """Resolve & (if auto_qq) fetch/cache user avatar bytes with ETag/TTL."""
        mode = self.get_mode()
        if mode == "initials":
            return None

        if mode == "custom":
            custom_file = self._find_file("user_custom")
            if custom_file is None:
                return None
            return self._read_file_and_etag(custom_file[0], custom_file[1])

        # mode == "auto_qq"
        source_url, inline_bytes = self._resolve_qq_source_url()
        cached_file = self._find_file("user_qq_cache")
        cached_meta = self._read_meta("user_qq_cache")

        if inline_bytes is not None:
            self._write_file("user_qq_cache", inline_bytes, source_url=source_url, source_detail="companion_snapshot")
            refreshed = self._find_file("user_qq_cache")
            return self._read_file_and_etag(refreshed[0], refreshed[1]) if refreshed else None

        # Serve warm cache if fresh and matching source_url
        if not force_refresh and cached_file is not None:
            fetched_at = float(cached_meta.get("fetched_at") or 0.0)
            cached_src = str(cached_meta.get("source_url") or "")
            is_fresh = (time.time() - fetched_at) < self.cache_ttl_seconds
            if is_fresh and (not source_url or cached_src == source_url):
                loaded = self._read_file_and_etag(cached_file[0], cached_file[1])
                if loaded is not None:
                    return loaded

        if not source_url:
            if cached_file is not None:
                return self._read_file_and_etag(cached_file[0], cached_file[1])
            return None

        async with self._fetch_lock:
            # Re-check cache after acquiring lock
            cached_file = self._find_file("user_qq_cache")
            cached_meta = self._read_meta("user_qq_cache")
            if not force_refresh and cached_file is not None:
                fetched_at = float(cached_meta.get("fetched_at") or 0.0)
                if (time.time() - fetched_at) < self.cache_ttl_seconds and str(cached_meta.get("source_url") or "") == source_url:
                    loaded = self._read_file_and_etag(cached_file[0], cached_file[1])
                    if loaded is not None:
                        return loaded

            proxy_url = get_configured_proxy(self.service.config)
            bypass = normalize_bypass_domains(
                self.service.config.get("proxy_bypass_domains"),
                fallback_default=False,
            )
            try:
                status, payload, _ctype = await self._http_fetcher(
                    source_url,
                    proxy_url=proxy_url,
                    bypass_domains=bypass,
                    timeout_seconds=6.0,
                    max_bytes=MAX_USER_AVATAR_UPLOAD_BYTES,
                    allow_allowlisted_redirects=False,
                )
                if status == 200 and payload and detect_avatar_image_format(payload) is not None:
                    self._write_file(
                        "user_qq_cache",
                        payload,
                        source_url=source_url,
                        source_detail="qq_auto_sync",
                    )
                    fresh_file = self._find_file("user_qq_cache")
                    if fresh_file is not None:
                        return self._read_file_and_etag(fresh_file[0], fresh_file[1])
            except Exception as exc:
                logger.debug("User QQ avatar fetch fallback (%s): %s", source_url, exc)

            # Graceful stale-cache fallback if network temporarily failed
            if cached_file is not None:
                return self._read_file_and_etag(cached_file[0], cached_file[1])
            return None

    async def get_user_avatar_info_async(self, *, include_data_url: bool = True) -> dict[str, Any]:
        """Async metadata + optional data_url resolution (warms QQ cache if auto_qq)."""
        mode = self.get_mode()
        if mode == "auto_qq":
            await self.ensure_user_avatar_bytes()
        info = self.get_user_avatar_info(include_data_url=include_data_url)
        return {"ok": True, **info}

    def save_uploaded_user_avatar(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Validate & save custom user avatar (PNG/JPEG/WebP, <= 4 MiB), switch mode to custom, emit SSE."""
        validate_avatar_filename(filename)
        payload = raw_bytes
        if payload is None:
            raw_b64 = ""
            if data_url:
                m = _DATA_URL_RE.match(str(data_url).strip())
                if not m:
                    raise ValueError("上传图片数据格式无效，请重新选择 PNG / JPEG / WebP 图片。")
                raw_b64 = m.group(2)
            elif base64_str:
                raw_b64 = str(base64_str).strip()
            if not raw_b64:
                raise ValueError("未收到图片内容，请选择一张本地图片后重试。")
            max_b64_len = ((MAX_USER_AVATAR_UPLOAD_BYTES + 2) // 3) * 4 + 1024
            if len(raw_b64) > max_b64_len:
                raise ValueError("用户头像超过 4 MB 大小上限，请压缩后再上传。")
            try:
                payload = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("图片 Base64 编码无效，请重新选择图片。") from exc

        self._write_file("user_custom", payload, source_detail="user_upload")
        self.service.config["user_avatar_mode"] = "custom"
        self.service.storage.save_setting("user_avatar_mode", "custom")

        info = self.get_user_avatar_info(include_data_url=True)
        self.service.publish_sse_event(
            "avatar_updated",
            {
                "target": "user",
                "user_avatar_mode": "custom",
                "user_avatar_url": info["user_avatar_url"],
                "etag": info["etag"],
                "has_image": bool(info["has_image"]),
            },
        )
        return {
            "ok": True,
            "user_avatar_mode": "custom",
            "user_avatar_url": info["user_avatar_url"],
            "etag": info["etag"],
            "mime_type": info["mime_type"],
            "has_image": bool(info["has_image"]),
            "data_url": info.get("data_url", ""),
            "user_avatar": info,
            "config": self.service._public_config(),
            "message": "自定义用户头像已保存并生效。",
        }
