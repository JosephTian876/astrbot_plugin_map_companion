"""Customizable Top-Left Plugin Brand Icon Manager for ``astrbot_plugin_map_companion``.

Strictly lives in ``bridges/`` (outside ``core/``).
- Built-in default icon: ``logo.png`` (exact ``基米看得见视频`` icon)
- Custom uploaded icon: ``data/avatars/brand_icon.{png,jpg,webp}`` + ``brand_icon.meta.json``
- Strict magic-byte verification (PNG / JPEG / WebP ONLY, <= 5 MiB, zero SVG/HTML/path traversal)
- Optional Pillow EXIF strip & crisp 256×256 retina downscale
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import logging
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageOps
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

try:
    from ..core.map_service import MapCompanionService
    from ..core.world_models import utc_now_iso
except ImportError:
    from core.map_service import MapCompanionService
    from core.world_models import utc_now_iso

from .avatar_bridge import (
    MAX_AVATAR_UPLOAD_BYTES,
    detect_avatar_image_format,
    validate_avatar_filename,
)

logger = logging.getLogger(__name__)

_BRAND_BASE = "brand_icon"
_BRAND_META = "brand_icon.meta.json"
_EXTS: tuple[tuple[str, str], ...] = (
    ("png", "image/png"),
    ("jpg", "image/jpeg"),
    ("webp", "image/webp"),
)
_FORBIDDEN_HEAD_TOKENS = (b"<svg", b"<!doctype", b"<html", b"<script", b"javascript:")


def _detect_safe_brand_icon(data: bytes) -> tuple[str, str] | None:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12 or len(data) > MAX_AVATAR_UPLOAD_BYTES:
        return None
    head_low = bytes(data[:512]).lstrip().lower()
    if head_low.startswith((b"<", b"<?xml")) or any(tok in head_low for tok in _FORBIDDEN_HEAD_TOKENS):
        return None
    return detect_avatar_image_format(bytes(data))


def _process_brand_icon_bytes(data: bytes, mime_type: str, ext: str) -> tuple[bytes, str, str]:
    if Image is None:
        return data, mime_type, ext
    try:
        with Image.open(io.BytesIO(data)) as img:
            if ImageOps is not None:
                img = ImageOps.exif_transpose(img)
            if max(img.size) > 256:
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
                img.thumbnail((256, 256), resample)
            out = io.BytesIO()
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            if ext == "webp":
                img.convert("RGBA" if has_alpha else "RGB").save(out, format="WEBP", quality=90, method=4)
                return out.getvalue(), "image/webp", "webp"
            if has_alpha or ext == "png":
                img.convert("RGBA").save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png", "png"
            img.convert("RGB").save(out, format="JPEG", quality=90, optimize=True)
            return out.getvalue(), "image/jpeg", "jpg"
    except Exception:
        return data, mime_type, ext


class BrandIconBridge:
    """Manages custom top-left brand icon upload, reset, ETag binary serving, and inline data URLs."""

    def __init__(self, service: MapCompanionService) -> None:
        self.service = service
        self.avatars_dir = (self.service.data_dir / "avatars").resolve()
        self.avatars_dir.mkdir(parents=True, exist_ok=True)
        self._default_icon_path = (self.service.plugin_root / "logo.png").resolve()
        self._fallback_asset_path = (
            self.service.plugin_root / "pages" / "陪伴地图" / "assets" / "plugin-icon.png"
        ).resolve()

    def _safe_path(self, filename: str) -> Path:
        if ".." in filename or "/" in filename or "\\" in filename or "\x00" in filename:
            raise ValueError("非法图标存储路径")
        candidate = (self.avatars_dir / filename).resolve()
        candidate.relative_to(self.avatars_dir)
        return candidate

    def _find_custom_file(self) -> tuple[Path, str] | None:
        for ext, mime in _EXTS:
            path = self._safe_path(f"{_BRAND_BASE}.{ext}")
            if path.is_file() and not path.is_symlink():
                return path, mime
        return None

    def _default_bytes(self) -> tuple[bytes, str, str] | None:
        for candidate in (self._default_icon_path, self._fallback_asset_path):
            if candidate.is_file():
                try:
                    raw = candidate.read_bytes()
                    detected = _detect_safe_brand_icon(raw)
                    if detected is not None:
                        etag = hashlib.sha256(raw).hexdigest()[:16]
                        return raw, detected[0], etag
                except OSError:
                    continue
        return None

    def get_icon_bytes(self) -> tuple[bytes, str, str, bool] | None:
        """Return ``(bytes, mime_type, etag, is_custom)`` for custom or built-in default icon."""
        found = self._find_custom_file()
        if found is not None:
            path, fallback_mime = found
            try:
                raw = path.read_bytes()
                detected = _detect_safe_brand_icon(raw)
                if detected is not None:
                    etag = hashlib.sha256(raw).hexdigest()[:16]
                    return raw, detected[0] or fallback_mime, etag, True
            except OSError:
                pass
        default = self._default_bytes()
        if default is not None:
            return default[0], default[1], default[2], False
        return None

    def get_icon_info(self, *, include_data_url: bool = False) -> dict[str, Any]:
        found = self._find_custom_file()
        if found is not None:
            path, fallback_mime = found
            try:
                raw = path.read_bytes()
                detected = _detect_safe_brand_icon(raw)
                if detected is not None:
                    mime = detected[0] or fallback_mime
                    etag = hashlib.sha256(raw).hexdigest()[:16]
                    updated_at = ""
                    try:
                        meta_doc = json.loads(self._safe_path(_BRAND_META).read_text(encoding="utf-8"))
                        updated_at = str(meta_doc.get("updated_at") or "")
                    except Exception:
                        updated_at = ""
                    info: dict[str, Any] = {
                        "custom": True,
                        "etag": etag,
                        "mime_type": mime,
                        "size_bytes": len(raw),
                        "image_url": f"./api/brand-icon/image?v={etag}",
                        "updated_at": updated_at,
                    }
                    if include_data_url:
                        info["data_url"] = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
                    return info
            except OSError:
                pass

        default = self._default_bytes()
        info = {
            "custom": False,
            "etag": default[2] if default else "",
            "mime_type": default[1] if default else "image/png",
            "size_bytes": len(default[0]) if default else 0,
            "image_url": "./assets/plugin-icon.png",
            "updated_at": "",
        }
        if include_data_url:
            info["data_url"] = ""
        return info

    def save_uploaded_icon(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        validate_avatar_filename(filename)
        payload = raw_bytes
        if payload is None:
            raw_b64 = ""
            if data_url:
                text = str(data_url).strip()
                if "," not in text or ";base64," not in text.lower():
                    raise ValueError("图标数据格式无效，请上传 PNG / JPEG / WebP 图片。")
                raw_b64 = text.split(",", 1)[1].strip()
            elif base64_str:
                raw_b64 = str(base64_str).strip()
            if not raw_b64:
                raise ValueError("未收到图标内容，请选择一张本地图片后重试。")
            max_b64_len = ((MAX_AVATAR_UPLOAD_BYTES + 2) // 3) * 4 + 1024
            if len(raw_b64) > max_b64_len:
                raise ValueError("插件图标超过 5 MB 大小上限，请压缩后再上传。")
            try:
                payload = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError("图标 Base64 数据无效，请重新选择图片。") from exc

        if not payload or len(payload) > MAX_AVATAR_UPLOAD_BYTES:
            raise ValueError("插件图标为空或超过 5 MB 大小上限。")

        detected = _detect_safe_brand_icon(payload)
        if detected is None:
            raise ValueError("仅支持真实 PNG、JPEG 或 WebP 格式的图片文件（已校验文件头魔数）。")

        processed, out_mime, out_ext = _process_brand_icon_bytes(payload, detected[0], detected[1])
        for old_ext, _ in _EXTS:
            old_path = self._safe_path(f"{_BRAND_BASE}.{old_ext}")
            if old_ext != out_ext and old_path.exists():
                try:
                    old_path.unlink()
                except OSError:
                    pass

        target = self._safe_path(f"{_BRAND_BASE}.{out_ext}")
        tmp = self._safe_path(f"{_BRAND_BASE}.{out_ext}.tmp")
        tmp.write_bytes(processed)
        tmp.replace(target)

        etag = hashlib.sha256(processed).hexdigest()[:16]
        meta = {
            "etag": etag,
            "mime_type": out_mime,
            "ext": out_ext,
            "size_bytes": len(processed),
            "updated_at": utc_now_iso(),
        }
        self._safe_path(_BRAND_META).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

        info = self.get_icon_info(include_data_url=True)
        return {
            "ok": True,
            "brand_icon": info,
            "message": "自定义插件图标已保存并生效。",
        }

    def reset_to_default(self) -> dict[str, Any]:
        for ext, _ in _EXTS:
            path = self._safe_path(f"{_BRAND_BASE}.{ext}")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            self._safe_path(_BRAND_META).unlink(missing_ok=True)
        except OSError:
            pass
        info = self.get_icon_info(include_data_url=False)
        return {
            "ok": True,
            "brand_icon": info,
            "message": "已恢复默认插件图标。",
        }
