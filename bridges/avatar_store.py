"""Validated display images with an atomic SQLite pointer and immutable files."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from . import diagnostics

try:
    from PIL import Image, ImageOps
except ImportError:  # optional on installations without uploads
    Image = ImageOps = None

try:
    from ..core.world_models import utc_now_iso
except ImportError:
    from core.world_models import utc_now_iso

_FORMATS = {
    "PNG": ("image/png", "png"),
    "JPEG": ("image/jpeg", "jpg"),
    "WEBP": ("image/webp", "webp"),
}
_DECODE_SLOTS = threading.BoundedSemaphore(2)
_MAX_PIXELS = 12_000_000


def decode_upload(raw_bytes, base64_str, data_url, *, limit: int) -> bytes:
    if raw_bytes is None:
        b64 = str(base64_str or "").strip()
        if data_url:
            head, _, b64 = str(data_url).strip().partition(",")
            if not head.lower().endswith(";base64"):
                raise ValueError("图片数据格式无效。")
        if len(b64) > ((limit + 2) // 3) * 4:
            raise ValueError(f"图片超过 {limit // (1024 * 1024)} MB 大小上限。")
        try:
            raw_bytes = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("图片编码无效，请重新选择。") from exc
    if not raw_bytes or len(raw_bytes) > limit:
        raise ValueError(f"图片为空或超过 {limit // (1024 * 1024)} MB 大小上限。")
    return bytes(raw_bytes)


@dataclass(frozen=True)
class DisplayImage:
    data: bytes
    mime: str
    ext: str

    @property
    def etag(self) -> str:
        return hashlib.sha256(self.data).hexdigest()[:16]

    def inline(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"

    def binary(self) -> tuple[bytes, str, str]:
        return self.data, self.mime, self.etag


def render_image(data: bytes, *, limit: int, size: int) -> DisplayImage:
    if Image is None:
        raise ValueError("当前环境缺少图片处理组件，原图未修改。")
    if not data or len(data) > limit:
        raise ValueError(f"图片为空或超过 {limit // (1024 * 1024)} MB 大小上限。")
    try:
        with (
            _DECODE_SLOTS,
            Image.open(io.BytesIO(data), formats=tuple(_FORMATS)) as src,
        ):
            fmt = src.format
            if src.width * src.height > _MAX_PIXELS or getattr(
                src, "is_animated", False
            ):
                raise ValueError("请使用不超过 1200 万像素的静态图片。")
            src.thumbnail((size, size), Image.Resampling.LANCZOS)
            display = ImageOps.exif_transpose(src)
            alpha = display.mode in ("RGBA", "LA") or "transparency" in display.info
            clean = display.convert("RGBA" if alpha else "RGB")
            clean.info.clear()
            out = io.BytesIO()
            clean.save(out, format=fmt, quality=90)
            if not 0 < out.tell() <= limit:
                raise ValueError("图片转换后超过大小上限。")
            return DisplayImage(out.getvalue(), *_FORMATS[fmt])
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法解码图片，请选择有效的 PNG、JPEG 或 WebP。") from exc


class ImageStore:
    """Commit file references and retirements together. Never sweep unknown files."""

    def __init__(self, service, *, limit: int, size: int) -> None:
        self.service = service
        self.root = service.data_dir / "avatars"
        self.root.mkdir(exist_ok=True)
        self.limit, self.size = limit, size
        self.storage = service.storage
        with service._settings_lock:
            for key, record in self.storage.list_settings_by_prefix(
                "display_cleanup:"
            ).items():
                self._retire(key, record)

    def digest(self, *parts) -> str:
        value = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
        return hmac.digest(self.storage.client_scope_salt, value, "sha256").hex()

    def render(self, data: bytes) -> DisplayImage:
        return render_image(data, limit=self.limit, size=self.size)

    def _path(self, name: str) -> Path:
        path = self.root / name
        if (
            path.parent != self.root
            or path.is_symlink()
            or self.root.resolve().parent != self.service.data_dir.resolve()
        ):
            raise ValueError("图片目录异常，已停止操作。")
        return path

    def meta(self, slot: str) -> dict[str, Any]:
        value = self.storage.get_setting("display_image:" + slot)
        return value if isinstance(value, dict) else {}

    def _file(self, slot: str, meta: dict) -> Path | None:
        name = str(meta.get("file") or "")
        if re.fullmatch(re.escape(slot) + r"-[0-9a-f]{32}\.(png|jpg|webp)", name):
            return self._path(name)
        return None

    def read(
        self, slot: str, *, owner: str, legacy: str = ""
    ) -> tuple[DisplayImage | None, dict]:
        if not owner:
            return None, {}
        meta = self.meta(slot)
        try:
            if not meta and legacy:
                # Preserve verified, explicitly selected legacy uploads. Never
                # infer ownership of an old automatically extracted picture.
                manifest = self._path(legacy + ".meta.json")
                if not manifest.is_file() or manifest.stat().st_size > 4096:
                    return None, {}
                value = json.loads(manifest.read_text(encoding="utf-8"))
                if not isinstance(value, dict):
                    return None, {}
                for mime, ext in _FORMATS.values():
                    path = self._path(f"{legacy}.{ext}")
                    if not path.is_file() or path.stat().st_size > self.limit:
                        continue
                    data = path.read_bytes()
                    if hashlib.sha256(data).hexdigest()[:16] == value.get("etag"):
                        return self.render(data), {
                            "updated_at": value.get("updated_at", "")
                        }
                return None, {}
            if meta.get("owner") != owner:
                return None, {}
            path = self._file(slot, meta)
            if not path or not path.is_file() or path.stat().st_size > self.limit:
                return None, {}
            data = path.read_bytes()
            if not data or hashlib.sha256(data).hexdigest() != meta.get("sha256"):
                return None, {}
            mime, ext = next(
                pair for pair in _FORMATS.values() if path.suffix == "." + pair[1]
            )
            return DisplayImage(data, mime, ext), meta
        except (OSError, ValueError):
            return None, {}

    def _retire(self, key: str, record: dict, *, allow_empty: bool = False) -> bool:
        """Drop a retired file only while its identity and sole ownership are proven."""
        if not isinstance(record, dict):
            return False
        try:
            with self.service._settings_lock:
                slot = str(record.get("slot", ""))
                path = self._file(slot, record)
                if not path or key != "display_cleanup:" + path.name:
                    return False
                if path.exists():
                    live = self.storage.list_settings_by_prefix("display_image:")
                    if any(
                        not isinstance(item, dict) or item.get("file") == path.name
                        for item in live.values()
                    ):
                        return False
                    info = path.stat()
                    if (
                        not path.is_file()
                        or info.st_size > 5 * 1024 * 1024
                        or record.get("identity") != [info.st_dev, info.st_ino]
                        or (
                            not (allow_empty and info.st_size == 0)
                            and hashlib.sha256(path.read_bytes()).hexdigest()
                            != record.get("sha256")
                        )
                    ):
                        return False
                    path.unlink()
                self.storage.delete_setting(key)
                return True
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            diagnostics.logger.warning(
                "Display image cleanup pending: %s", type(exc).__name__
            )
            return False

    def commit(
        self,
        slot: str,
        image: DisplayImage | None,
        *,
        owner: str,
        mode: tuple[str, str] | None = None,
        check: Callable[[], bool] | None = None,
        source_version: str = "",
    ) -> bool:
        if not owner:
            raise ValueError("无法确认头像归属，请刷新后重试。")
        meta = {
            "owner": owner,
            "updated_at": utc_now_iso(),
            "source_version": source_version,
        }
        staged = None
        retired = None
        with self.service._settings_lock:
            try:
                if image:
                    path = self._path(f"{slot}-{uuid4().hex}.{image.ext}")
                    with path.open("xb") as output:
                        info = os.fstat(output.fileno())
                        meta.update(
                            file=path.name,
                            identity=[info.st_dev, info.st_ino],
                            sha256=hashlib.sha256(image.data).hexdigest(),
                            fetched_at=time.time(),
                        )
                        staged = (
                            "display_cleanup:" + path.name,
                            {"slot": slot, **meta},
                        )
                        self.storage.save_setting(*staged)
                        output.write(image.data)
                        output.flush()
                        os.fsync(output.fileno())
                    if path.read_bytes() != image.data:
                        raise OSError("Incomplete display image")
                if check and not check():
                    raise ValueError("头像来源或选择已变化，请刷新后重试。")
                with self.storage.transaction():
                    previous = self.meta(slot)
                    old = self._file(slot, previous)
                    if old and old.exists():
                        if "identity" not in previous:
                            info = old.stat()
                            previous["identity"] = [info.st_dev, info.st_ino]
                        retired = (
                            "display_cleanup:" + old.name,
                            {"slot": slot, **previous},
                        )
                        self.storage.save_setting(*retired)
                    self.storage.save_setting("display_image:" + slot, meta)
                    if mode:
                        key, value = mode
                        revision = int(self.storage.get_setting("settings_revision", 0))
                        self.storage.save_setting(key, value)
                        self.storage.save_setting("settings_revision", revision + 1)
                    if staged:
                        self.storage.delete_setting(staged[0])
            except BaseException:
                if staged:
                    # A failed reservation may leave our exclusively created empty file.
                    self._retire(*staged, allow_empty=True)
                raise
            if mode:
                self.service.config[key] = value
        return not retired or self._retire(*retired)
