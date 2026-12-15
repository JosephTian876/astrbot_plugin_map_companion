"""Validated custom brand icon with an atomic reset to the bundled logo."""

from __future__ import annotations

import threading
from typing import Any

from .avatar_bridge import (
    MAX_AVATAR_UPLOAD_BYTES,
    _binding,
    _role_id,
    validate_avatar_filename,
)
from .avatar_store import DisplayImage, ImageStore, decode_upload


class BrandIconBridge:
    def __init__(self, service) -> None:
        self.service = service
        self.store = ImageStore(service, limit=MAX_AVATAR_UPLOAD_BYTES, size=256)
        self.avatars_dir = self.store.root
        self._lock = threading.RLock()
        self._default = None

    def _image(self) -> tuple[DisplayImage | None, dict]:
        image, meta = self.store.read("brand_icon", owner="brand", legacy="brand_icon")
        if image:
            return image, meta
        return self._default_image(), {}

    def _default_image(self):
        if not self._default:
            root = self.service.plugin_root
            for path in (
                root / "logo.png",
                root / "pages" / "陪伴地图" / "assets" / "plugin-icon.png",
            ):
                if path.is_file():
                    self._default = DisplayImage(path.read_bytes(), "image/png", "png")
                    break
        return self._default

    def _check(self, target):
        target = target or {}
        rid = _role_id(self.service, target.get("role_id"))
        world = target.get("world_id")
        scope = _binding(self.service, rid, world, target.get("client_scope"))
        return lambda: _binding(self.service, rid, world, scope) == scope

    def get_icon_bytes(self) -> tuple[bytes, str, str, bool] | None:
        with self._lock:
            image, meta = self._image()
            return (*image.binary(), bool(meta)) if image else None

    def get_icon_info(self, *, include_data_url: bool = False) -> dict[str, Any]:
        with self._lock:
            image, meta = self._image()
        info = {
            "custom": bool(meta),
            "etag": image.etag if image else "",
            "mime_type": image.mime if image else "image/png",
            "size_bytes": len(image.data) if image else 0,
            "image_url": f"./api/brand-icon/image?v={image.etag}"
            if meta
            else "./assets/plugin-icon.png",
            "updated_at": meta.get("updated_at", ""),
        }
        if include_data_url:
            info["data_url"] = image.inline() if meta else ""
        return info

    def save_uploaded_icon(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
        target=None,
    ) -> dict[str, Any]:
        check = self._check(target)
        validate_avatar_filename(filename)
        payload = decode_upload(raw_bytes, base64_str, data_url, limit=self.store.limit)
        with self._lock:
            image = self.store.render(payload)
            clean = self.store.commit("brand_icon", image, owner="brand", check=check)
            info = self.get_icon_info(include_data_url=True)
            if not info["custom"] or info["etag"] != image.etag:
                raise ValueError("无法确认新图标，请刷新后检查。")
            return {
                "ok": True,
                "brand_icon": info,
                "cleanup_pending": not clean,
                "message": "自定义插件图标已保存并生效。"
                if clean
                else "图标已更新，旧文件暂时无法清理。",
            }

    def reset_to_default(self, *, target=None) -> dict[str, Any]:
        check = self._check(target)
        with self._lock:
            if not self._default_image():
                raise ValueError("默认图标不可用，保留当前图标。")
            clean = self.store.commit("brand_icon", None, owner="brand", check=check)
            info = self.get_icon_info()
            if info["custom"] or not info["etag"]:
                raise ValueError("未能确认默认图标，请刷新后检查。")
            return {
                "ok": True,
                "brand_icon": info,
                "cleanup_pending": not clean,
                "message": "已恢复默认插件图标。"
                if clean
                else "已恢复默认图标，旧文件暂时无法清理。",
            }
