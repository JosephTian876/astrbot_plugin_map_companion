"""Private user pictures and role-scoped, authorized character avatars."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import ipaddress
import re
import time
import threading
from dataclasses import dataclass
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urlparse

from . import diagnostics

from .avatar_store import ImageStore, decode_upload
from .extension_window import ExtensionWindow

try:
    from ..core.map_service import MapCompanionService
    from ..core.proxy_config import (
        get_configured_proxy,
        http_get_bytes,
        normalize_bypass_domains,
        validate_public_http_url,
    )
    from ..core.world_models import DEFAULT_ROLE_NAME
except ImportError:
    from core.map_service import MapCompanionService
    from core.proxy_config import (
        get_configured_proxy,
        http_get_bytes,
        normalize_bypass_domains,
        validate_public_http_url,
    )
    from core.world_models import DEFAULT_ROLE_NAME

from .companion_bridge import discover_private_companion_api

MAX_AVATAR_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MiB strict cap (character avatar)
MAX_USER_AVATAR_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MiB strict cap (user avatar)
USER_AVATAR_CACHE_TTL_SECONDS = 3600.0  # 1 hour TTL for cached QQ avatar
_SAFE_ROLE_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
_QQ_DIGITS_RE = re.compile(r"^[1-9][0-9]{4,14}$")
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
    if len(text) > 1024 or any(
        ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text
    ):
        raise ValueError("自定义头像链接格式无效：不能包含空格或控制字符。")
    parsed = urlparse(text)
    if (parsed.scheme or "").lower() not in ("http", "https") or not (
        parsed.hostname or ""
    ).strip():
        raise ValueError("自定义头像链接仅支持 http:// 或 https:// 地址。")
    return text


def sanitize_role_slug(role_id: str | None) -> str:
    """Produce a guaranteed traversal-proof slug for avatar storage filenames."""
    raw = str(role_id or "default").strip()
    if _SAFE_ROLE_RE.fullmatch(raw):
        return raw
    return (
        "role_" + hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]
    )


def _role_id(service, role_id: str | None) -> str:
    # Looking up a picture must never register an alias, create a world or settle a trip.
    rid = (
        str(role_id or "").strip()
        or service._scoped_role_id()
        or service._primary_role_id()
    )
    if not service.storage.get_presence(rid):
        rid = service._role_aliases().get(rid, rid)
    return rid


def _binding(service, rid, world_id="", client_scope=None):
    current = service.client_scope(rid)
    if client_scope is not None and current != client_scope:
        raise ValueError("授权窗口已变化，请刷新后重试。")
    if world_id:
        presence = service.storage.get_presence(rid)
        if not presence or presence.world_id != world_id:
            raise ValueError("世界已切换，请刷新后重试。")
    return current


def _source_key(store, grant) -> str:
    return store.digest(
        *(
            grant.get(k)
            for k in (
                "platform",
                "owner_bot_id",
                "account_id",
                "role_id",
                "user_id",
                "window_id",
                "authorization_version",
            )
        )
    )


async def _download(service, fetch, url, limit):
    clean = validate_safe_public_avatar_url(url)
    if not clean:
        return None
    if fetch is http_get_bytes:
        await asyncio.to_thread(validate_public_http_url, clean)
    status, data, _ = await fetch(
        clean,
        proxy_url=get_configured_proxy(service.config),
        bypass_domains=normalize_bypass_domains(
            service.config.get("proxy_bypass_domains"), fallback_default=False
        ),
        timeout_seconds=6.0,
        max_bytes=limit,
        allow_allowlisted_redirects=False,
    )
    return data if status == 200 else None


class CharacterAvatarBridge:
    """Only a live, authorized public identity can supply a synchronized avatar."""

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
        self.store = ImageStore(service, limit=MAX_AVATAR_UPLOAD_BYTES, size=384)
        self.avatars_dir = self.store.root
        self._lock = threading.RLock()
        self._generation = {}

    def _avatar_mode(self) -> str:
        raw = (
            str(self.service.config.get("character_avatar_mode") or "").strip().lower()
        )
        return "custom" if raw == "custom" else "auto_sync"

    def _custom_url(self) -> str:
        try:
            return validate_custom_avatar_url(
                self.service.config.get("character_avatar_url")
            )
        except ValueError:
            return ""

    def _grant(self, rid, api):
        if not isinstance(api, ExtensionWindow) or not self.service.config.get(
            "enable_companion_bridge", True
        ):
            return None
        grant = api.target(role_id=rid)
        if (
            grant.get("ok")
            and grant.get("map_role_id") == rid
            and "role_identity.read" in grant["capabilities"]
        ):
            return grant
        return None

    def _read(self, rid: str, mode: str):
        slot = self.store.digest("character", rid)
        if mode == "custom":
            scope = self.service.client_scope(rid)
            key = self.store.digest(slot, scope)
            legacy = "" if scope else "custom_" + sanitize_role_slug(rid)
            return self.store.read("custom-" + key, owner=key, legacy=legacy)
        grant = self._grant(rid, self._host_api_fn())
        if grant is None:
            return None, {}
        return self.store.read("synced-" + slot, owner=_source_key(self.store, grant))

    def get_avatar_info(
        self,
        *,
        role_id: str | None = None,
        role_name: str | None = None,
        include_data_url: bool = False,
    ) -> dict[str, Any]:
        rid = _role_id(self.service, role_id)
        if not role_name:
            presence = self.service.storage.get_presence(rid)
            world = (
                self.service.storage.get_world(presence.world_id) if presence else None
            )
            role_name = world.role_name if world and world.role_id == rid else ""
        scope = self.service.client_scope(rid)
        mode = self._avatar_mode()
        url = self._custom_url()
        api = self._host_api_fn()
        avatar_perm_granted = bool(self._companion_connected_fn())
        perm_reason = ""
        if isinstance(api, ExtensionWindow):
            if not self.service.config.get("enable_companion_bridge", True):
                avatar_perm_granted = False
                perm_reason = "bridge_disabled"
            else:
                grant = api.target(role_id=rid)
                if not grant.get("ok"):
                    avatar_perm_granted = False
                    perm_reason = str(grant.get("reason") or "account_not_authorized")
                elif "role_identity.read" not in grant.get("capabilities", ()):
                    avatar_perm_granted = False
                    perm_reason = "capability_denied"
                else:
                    avatar_perm_granted = True
                    perm_reason = ""
        image, meta = self._read(rid, mode)
        info = {
            "role_id": rid,
            "client_scope": scope,
            "role_name": role_name
            or str(self.service.config.get("default_role_name") or DEFAULT_ROLE_NAME),
            "mode": mode,
            "mode_scope": "global",
            "source": "monogram",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "source_version": "",
            "custom_url": url,
            "companion_connected": bool(self._companion_connected_fn()),
            "avatar_permission_granted": avatar_perm_granted,
            "permission_reason": perm_reason,
            "custom_upload_exists": bool(image)
            if mode == "custom"
            else bool(self._read(rid, "custom")[0]),
            "synced_available": bool(image)
            if mode == "auto_sync"
            else bool(self._read(rid, "auto_sync")[0]),
        }
        if include_data_url:
            info["data_url"] = image.inline() if image else ""
        if image:
            info.update(
                source="custom_upload" if mode == "custom" else "companion_sync",
                source_detail="本地上传"
                if mode == "custom"
                else "陪伴小屋公开角色档案",
                has_image=True,
                etag=image.etag,
                mime_type=image.mime,
                source_version=meta.get("source_version")
                or self.store.digest(rid, mode, image.etag),
                image_url="./api/avatar/character?"
                + urlencode({"role_id": rid, "v": image.etag}),
            )
        elif mode == "custom" and url:
            info.update(
                source="custom_url",
                has_image=True,
                image_url=url,
                etag=hashlib.sha256(url.encode()).hexdigest()[:16],
                source_version=self.store.digest(rid, url),
            )
        return info

    def get_avatar_bytes(
        self, *, role_id: str | None = None
    ) -> tuple[bytes, str, str] | None:
        rid = _role_id(self.service, role_id)
        scope = self.service.client_scope(rid)
        image, _ = self._read(rid, self._avatar_mode())
        return (
            image.binary()
            if image and scope == self.service.client_scope(rid)
            else None
        )

    def _notify(self, info):
        self.service.publish_sse_event(
            "avatar_updated",
            {
                "target": "character",
                "role_id": info["role_id"],
                "mode": info["mode"],
                "etag": info["etag"],
                "has_image": info["has_image"],
                "sync_required": True,
            },
        )

    def save_uploaded_avatar(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
        role_id: str | None = None,
        switch_to_custom: bool = True,
        world_id: str = "",
        client_scope: str | None = None,
    ) -> dict[str, Any]:
        rid = _role_id(self.service, role_id)
        scope = _binding(self.service, rid, world_id, client_scope)
        validate_avatar_filename(filename)
        payload = decode_upload(raw_bytes, base64_str, data_url, limit=self.store.limit)
        with self._lock:
            image = self.store.render(payload)
            key = self.store.digest(self.store.digest("character", rid), scope)
            clean = self.store.commit(
                "custom-" + key,
                image,
                owner=key,
                check=lambda: _binding(self.service, rid, world_id, scope) == scope,
                mode=("character_avatar_mode", "custom") if switch_to_custom else None,
            )
            self._generation.pop(rid, None)
            info = self.get_avatar_info(role_id=rid, include_data_url=True)
            if info["mode"] == "custom":
                if info["etag"] != image.etag:
                    raise ValueError("角色头像已变化，请刷新后重试。")
                self._notify(info)
            return {
                "ok": True,
                "avatar": info,
                "config": self.service._public_config(),
                "cleanup_pending": not clean,
                "message": "已保存角色头像并切换全局头像模式。"
                if switch_to_custom
                else "已保存角色头像，保持当前模式。",
            }

    async def sync_from_companion(
        self,
        *,
        role_id: str | None = None,
        host_api: Any | None = None,
        switch_to_auto_sync: bool = False,
        world_id: str = "",
        client_scope: str | None = None,
    ) -> dict[str, Any]:
        api = host_api or self._host_api_fn()
        rid = await asyncio.to_thread(_role_id, self.service, role_id)
        scope = await asyncio.to_thread(
            _binding, self.service, rid, world_id, client_scope
        )
        nonce = object()

        def begin():
            grant = self._grant(rid, api)
            if not grant:
                return None
            with self._lock:
                self._generation[rid] = nonce
                return (
                    grant,
                    self._avatar_mode(),
                    self.service.storage.get_setting("settings_revision", 0),
                )

        def failed(reason):
            return {
                "ok": False,
                "synced": False,
                "reason": reason,
                "avatar": self.get_avatar_info(role_id=rid, include_data_url=True),
                "config": self.service._public_config(),
                "message": "未获得当前角色的公开头像，已保持原有选择。",
            }

        start = await asyncio.to_thread(begin)
        if not start:
            return await asyncio.to_thread(failed, "identity_unavailable")
        grant, original_mode, revision = start
        owner = _source_key(self.store, grant)

        def current():
            return (
                self._generation.get(rid) is nonce
                and self._avatar_mode() == original_mode
                and _binding(self.service, rid, world_id, scope) == scope
                and self.service.storage.get_setting("settings_revision", 0) == revision
                and self._host_api_fn() is api
                and self._grant(rid, api) == grant
            )

        def save(raw, removed, version):
            image = self.store.render(raw) if raw and not removed else None
            if not image and not removed:
                return failed("avatar_unavailable")
            slot = "synced-" + self.store.digest("character", rid)
            with self._lock:
                clean = self.store.commit(
                    slot,
                    image,
                    owner=owner,
                    check=current,
                    mode=("character_avatar_mode", "auto_sync")
                    if switch_to_auto_sync and image
                    else None,
                    source_version=self.store.digest(
                        owner, version, image.etag if image else ""
                    ),
                )
                info = self.get_avatar_info(role_id=rid, include_data_url=True)
                if info["mode"] == "auto_sync":
                    if info["etag"] != (image.etag if image else ""):
                        return failed("identity_changed")
                    self._notify(info)
                if removed:
                    return {
                        **failed("avatar_removed"),
                        "removed": True,
                        "cleanup_pending": not clean,
                    }
                return {
                    "ok": True,
                    "synced": True,
                    "source_detail": "陪伴小屋公开角色档案",
                    "avatar": info,
                    "cleanup_pending": not clean,
                    "config": self.service._public_config(),
                    "message": "已同步当前角色公开头像。"
                    if info["mode"] == "auto_sync"
                    else "已同步角色头像，当前仍使用自定义图。",
                }

        try:
            result = await api.get_role_public_identity(
                role_id=rid,
                account_id=grant["account_id"],
                window_id=grant["window_id"],
                user_id=grant["user_id"],
                authorization_version=grant["authorization_version"],
            )
            if (
                not isinstance(result, dict)
                or result.get("ok") is not True
                or result.get("available") is not True
                or result.get("role_id") != grant["role_id"]
                or any(
                    result.get(k) and result[k] != grant[k]
                    for k in (
                        "account_id",
                        "window_id",
                        "user_id",
                        "authorization_version",
                    )
                )
            ):
                return await asyncio.to_thread(failed, "identity_changed")
            removed = result.get("avatar_removed") is True
            raw = None
            if result.get("avatar_data_url") and not removed:
                raw = await asyncio.to_thread(
                    decode_upload,
                    None,
                    None,
                    result["avatar_data_url"],
                    limit=1024 * 1024,
                )
                version = str(result.get("avatar_version") or "")
                if len(version) == 64 and hashlib.sha256(raw).hexdigest() != version:
                    return await asyncio.to_thread(failed, "avatar_version_changed")
            elif (
                not removed
                and result.get("avatar_url")
                and all(
                    result.get(k) == grant[k]
                    for k in ("account_id", "window_id", "authorization_version")
                )
            ):
                # Older hosts may return a URL keyed only by role. Never assume
                # that address is also bound to the currently authorized account.
                raw = await _download(
                    self.service, http_get_bytes, result["avatar_url"], self.store.limit
                )
            return await asyncio.to_thread(
                save, raw, removed, str(result.get("avatar_version") or "")
            )
        except Exception as exc:
            diagnostics.logger.debug("Avatar sync unavailable: %s", type(exc).__name__)
            return await asyncio.to_thread(failed, "sync_failed")
        finally:
            if self._generation.get(rid) is nonce:
                self._generation.pop(rid, None)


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
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("头像地址不能包含凭据。")
    if (
        not host
        or host in ("localhost", "localhost.localdomain")
        or host.endswith(".local")
        or host.endswith(".internal")
    ):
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


@dataclass(frozen=True)
class UserSource:
    role_id: str
    mode: str
    owner: str
    version: str
    url: str = ""
    inline: bytes | None = None


class UserAvatarBridge:
    """Keep the account, authorized window, source and mode together through publication."""

    def __init__(
        self,
        service: MapCompanionService,
        *,
        companion_snapshot_fn: Callable[..., dict[str, Any] | None] | None = None,
        http_fetcher: Callable[..., Any] | None = None,
        cache_ttl_seconds: float = USER_AVATAR_CACHE_TTL_SECONDS,
    ) -> None:
        self.service = service
        self._companion_snapshot_fn = companion_snapshot_fn
        self._http_fetcher = http_fetcher or http_get_bytes
        self.cache_ttl_seconds = max(30.0, float(cache_ttl_seconds))
        self.store = ImageStore(service, limit=MAX_USER_AVATAR_UPLOAD_BYTES, size=256)
        self.avatars_dir = self.store.root
        self._fetch_lock = asyncio.Lock()
        self._write_lock = threading.RLock()
        self._last_refresh: tuple[str, int, str] | None = None
        self._refresh_count = 0

    def get_mode(self) -> str:
        return normalize_user_avatar_mode(
            self.service.config.get("user_avatar_mode", "auto_qq")
        )

    def _snapshot(self, rid):
        fn = self._companion_snapshot_fn or getattr(
            self.service, "_companion_snapshot_fn", None
        )
        if not callable(fn):
            return {}
        try:
            params = inspect.signature(fn).parameters
            if "role_id" in params:
                snap = fn(role_id=rid)
            elif rid == self.service._primary_role_id():
                snap = fn()
            else:
                return {}
            return snap if isinstance(snap, dict) else {}
        except Exception as exc:
            diagnostics.logger.debug(
                "Avatar identity unavailable: %s", type(exc).__name__
            )
            return {}

    def _source(self, role_id=None):
        rid = _role_id(self.service, role_id)
        mode = self.get_mode()
        missing = UserSource(rid, mode, "", "")
        target = self.service.memory_target(rid)
        snap = self._snapshot(rid)
        uid = str(snap.get("user_id") or "").strip()
        if target is not None:
            if (
                not target
                or target.get("scope") == "group"
                or not target.get("user_id")
                or target.get("map_role_id", rid) != rid
                or any(
                    snap.get(k) and snap[k] != target.get(k)
                    for k in ("user_id", "account_id", "window_id")
                )
                or snap.get("map_role_id")
                and snap["map_role_id"] != rid
            ):
                return missing
            owner = self.store.digest(rid, _source_key(self.store, target))
        elif uid:
            owner = self.store.digest(rid, _source_key(self.store, snap))
        else:
            owner = self.store.digest(rid, "standalone", self.service.client_scope(rid))
        if (
            not uid
            or snap.get("connected") is False
            or snap.get("available") is False
            or snap.get("scope") == "group"
            or snap.get("group_id")
        ):
            return UserSource(rid, mode, owner, "")
        try:
            inline = None
            url = ""
            if snap.get("user_avatar_bytes") or snap.get("user_avatar_data_url"):
                inline = decode_upload(
                    snap.get("user_avatar_bytes"),
                    None,
                    snap.get("user_avatar_data_url"),
                    limit=self.store.limit,
                )
            elif snap.get("user_avatar_url"):
                url = validate_safe_public_avatar_url(snap["user_avatar_url"])
            elif _QQ_DIGITS_RE.fullmatch(uid):
                url = f"https://q1.qlogo.cn/g?b=qq&nk={uid}&s=640"
            if url or inline:
                source = url or hashlib.sha256(inline).hexdigest()
                version = self.store.digest(
                    owner, source, snap.get("user_avatar_version") or ""
                )
                return UserSource(rid, mode, owner, version, url, inline)
        except (ValueError, TypeError):
            pass
        return UserSource(rid, mode, owner, "")

    def _cached(self, source):
        if not source.owner:
            return None, {}
        if source.mode == "custom":
            return self.store.read("user-custom-" + source.owner, owner=source.owner)
        if source.mode == "auto_qq" and source.version:
            return self.store.read("user-cache-" + source.owner, owner=source.version)
        return None, {}

    def _info(self, source, image, *, inline):
        mode = source.mode
        custom = mode == "custom"
        version = (
            self.store.digest(source.owner, "custom")
            if custom and source.owner
            else source.version
        )
        info = {
            "mode": mode,
            "mode_scope": "global",
            "source": "initials",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "user_avatar_mode": mode,
            "user_avatar_url": "",
            "qq_available": bool(source.version),
            "role_id": source.role_id,
            "client_scope": self.service.client_scope(source.role_id),
            "source_version": version if mode != "initials" else "",
            "custom_upload_exists": bool(image)
            if custom
            else bool(
                source.owner
                and self.store.meta("user-custom-" + source.owner).get("file")
            ),
        }
        if inline:
            info["data_url"] = image.inline() if image else ""
        if image or (mode == "auto_qq" and source.version):
            args = {"v": image.etag} if image else {}
            args.update(role_id=source.role_id, source_version=version)
            url = "./api/avatar/user?" + urlencode(args)
            info.update(
                image_url=url,
                user_avatar_url=url,
                source="auto_qq_pending",
                has_image=True,
            )
            if image:
                info.update(
                    source="custom_upload" if custom else "auto_qq",
                    etag=image.etag,
                    mime_type=image.mime,
                )
        return info

    def get_user_avatar_info(
        self, *, include_data_url: bool = False, role_id=None
    ) -> dict[str, Any]:
        source = self._source(role_id)
        image, _ = self._cached(source)
        return self._info(source, image, inline=include_data_url)

    async def _resolve(self, *, force_refresh=False, role_id=None, expected_source=""):
        started = self._refresh_count
        source = await asyncio.to_thread(self._source, role_id)
        if expected_source:
            current = (
                self.store.digest(source.owner, "custom")
                if source.mode == "custom"
                else source.version
            )
            if expected_source != current:
                return source, None, "unavailable"
        async with self._fetch_lock:
            if source != await asyncio.to_thread(self._source, role_id):
                return source, None, "unavailable"
            cached, meta = await asyncio.to_thread(self._cached, source)
            if source.mode != "auto_qq" or not source.version:
                return source, cached, "unchanged" if cached else "unavailable"
            recent = self._last_refresh
            if recent and recent[0] == source.version and recent[1] > started:
                return source, cached, recent[2]
            if (
                cached
                and not force_refresh
                and 0
                <= time.time() - meta.get("fetched_at", 0)
                < self.cache_ttl_seconds
            ):
                return source, cached, "unchanged"

            def publish(data):
                image = self.store.render(data)
                self.store.commit(
                    "user-cache-" + source.owner,
                    image,
                    owner=source.version,
                    check=lambda: source == self._source(role_id),
                )
                return image

            try:
                raw = source.inline or await _download(
                    self.service, self._http_fetcher, source.url, self.store.limit
                )
                image = await asyncio.to_thread(publish, raw) if raw else None
            except Exception as exc:
                diagnostics.logger.debug(
                    "Avatar refresh unavailable: %s", type(exc).__name__
                )
                image = None
            if source != await asyncio.to_thread(self._source, role_id):
                return source, None, "unavailable"
            if image:
                status = (
                    "unchanged" if cached and cached.etag == image.etag else "updated"
                )
            else:
                status = "stale" if cached else "failed"
            self._refresh_count += 1
            self._last_refresh = (source.version, self._refresh_count, status)
            return source, image or cached, status

    async def ensure_user_avatar_bytes(
        self, *, force_refresh=False, role_id=None, expected_source=""
    ):
        source, image, _ = await self._resolve(
            force_refresh=force_refresh,
            role_id=role_id,
            expected_source=expected_source,
        )
        if image and source == await asyncio.to_thread(self._source, role_id):
            return image.binary()
        return None

    async def get_user_avatar_info_async(
        self,
        *,
        include_data_url=True,
        force_refresh=False,
        role_id=None,
        expected_source="",
    ):
        source, image, status = await self._resolve(
            force_refresh=force_refresh,
            role_id=role_id,
            expected_source=expected_source,
        )
        info = await asyncio.to_thread(
            self._info, source, image, inline=include_data_url
        )
        if status == "unavailable" or source != await asyncio.to_thread(
            self._source, role_id
        ):
            status = "unavailable"
            info.update(
                source="initials",
                has_image=False,
                etag="",
                data_url="",
                mime_type="",
                image_url="",
                user_avatar_url="",
                source_version="",
            )
        if status == "failed":
            info.update(has_image=False, image_url="", user_avatar_url="")
        return {
            "ok": status not in ("failed", "unavailable"),
            "refresh_status": status,
            **info,
        }

    def save_uploaded_user_avatar(
        self,
        *,
        raw_bytes: bytes | None = None,
        base64_str: str | None = None,
        data_url: str | None = None,
        filename: str | None = None,
        role_id: str | None = None,
        world_id: str = "",
        client_scope: str | None = None,
    ) -> dict[str, Any]:
        validate_avatar_filename(filename)
        source = self._source(role_id)
        scope = _binding(self.service, source.role_id, world_id, client_scope)
        payload = decode_upload(raw_bytes, base64_str, data_url, limit=self.store.limit)
        with self._write_lock:
            image = self.store.render(payload)
            clean = self.store.commit(
                "user-custom-" + source.owner,
                image,
                owner=source.owner,
                mode=("user_avatar_mode", "custom"),
                check=lambda: (
                    source == self._source(role_id)
                    and _binding(self.service, source.role_id, world_id, scope) == scope
                ),
            )
            info = self.get_user_avatar_info(
                include_data_url=True, role_id=source.role_id
            )
            if info["etag"] != image.etag or info["mode"] != "custom":
                raise ValueError("用户头像已变化，请刷新后重试。")
            self.service.publish_sse_event(
                "avatar_updated",
                {
                    "target": "user",
                    "role_id": source.role_id,
                    "user_avatar_mode": "custom",
                    "etag": info["etag"],
                    "has_image": True,
                    "sync_required": True,
                },
            )
            return {
                "ok": True,
                "user_avatar": info,
                "cleanup_pending": not clean,
                **{
                    k: info[k]
                    for k in (
                        "role_id",
                        "client_scope",
                        "user_avatar_mode",
                        "user_avatar_url",
                        "etag",
                        "mime_type",
                        "source_version",
                        "has_image",
                        "data_url",
                    )
                },
                "config": self.service._public_config(),
                "message": "已保存用户头像并切换全局头像模式。",
            }
