"""AstrBot plugin entry & standalone runner for ``astrbot_plugin_map_companion``.

Supports:
- Native AstrBot Star lifecycle (``initialize`` / ``terminate``)
- Synchronous ``self.extension_api.companion_v2_status()`` (``companion.provider-status.v1``)
- Dashboard ``register_web_api`` routes (``/astrbot_plugin_map_companion/page/...`` mirroring ``/api/...``)
- Standalone ``aiohttp`` HTTP + WebSocket mobile server with +10 port fallback
- ``/地图`` & ``/map`` chat commands
- Zero-crash isolated imports outside AstrBot (for unit tests & standalone dev server)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import functools
import inspect
import json
import re
import sys
import types
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

_PLUGIN_ROOT = Path(__file__).resolve().parent
if __package__:
    from .core import diagnostics
    from .core.services.role_scope import bind_memory_target
    from .core.config_defaults import standalone_data_dir
else:
    from core import diagnostics
    from core.services.role_scope import bind_memory_target
    from core.config_defaults import standalone_data_dir

# Graceful fallback stubs when AstrBot runtime is absent (e.g., standalone / pytest).
try:
    from astrbot.api import logger
    from astrbot.api.event import AstrMessageEvent, filter
    from astrbot.api.star import Context, Star, StarTools, register

    diagnostics.logger = logger
    _HAS_ASTRBOT = True
except ModuleNotFoundError as exc:
    if exc.name != "astrbot":
        raise
    _HAS_ASTRBOT = False
    logger = diagnostics.logger

    class Context:  # type: ignore[no-redef]
        pass

    class Star:  # type: ignore[no-redef]
        def __init__(self, context: Any = None, config: Any = None) -> None:
            self.context = context
            self.config = config or {}

    class StarTools:  # type: ignore[no-redef]
        @staticmethod
        def get_data_dir(plugin_name: str) -> Path:
            return standalone_data_dir(_PLUGIN_ROOT)

    class AstrMessageEvent:  # type: ignore[no-redef]
        message_str: str = ""

        def plain_result(self, text: str) -> str:
            return text

    class _FilterStub:
        @staticmethod
        def command(name: str, **kwargs: Any):
            def _decorator(fn: Any) -> Any:
                return fn

            return _decorator

        @staticmethod
        def llm_tool(name: str | None = None, **kwargs: Any):
            def _decorator(fn: Any) -> Any:
                return fn

            return _decorator

        @staticmethod
        def on_llm_request(**kwargs: Any):
            def _decorator(fn: Any) -> Any:
                return fn

            return _decorator

        @staticmethod
        def ui_action(action_id: str | None = None, **kwargs: Any):
            def _decorator(fn: Any) -> Any:
                return fn

            return _decorator

    filter = _FilterStub()  # type: ignore[assignment]

    def register(*args: Any, **kwargs: Any):  # type: ignore[no-redef]
        def _decorator(cls: Any) -> Any:
            return cls

        return _decorator


try:
    from mcp.types import CallToolResult as MCPCallToolResult
    from mcp.types import ImageContent as MCPImageContent
    from mcp.types import TextContent as MCPTextContent
except Exception:  # pragma: no cover - fallback when mcp package is absent outside AstrBot
    from dataclasses import dataclass as _mcp_dc

    @_mcp_dc
    class MCPTextContent:  # type: ignore[no-redef]
        type: str = "text"
        text: str = ""

    @_mcp_dc
    class MCPImageContent:  # type: ignore[no-redef]
        type: str = "image"
        data: str = ""
        mimeType: str = "image/jpeg"

    @_mcp_dc
    class MCPCallToolResult:  # type: ignore[no-redef]
        content: list[Any]
        isError: bool = False


try:
    from astrbot.core.agent.message import TextPart as AstrBotTextPart
except Exception:  # pragma: no cover - standalone / pure-python fallback
    AstrBotTextPart = None  # type: ignore[assignment]

try:
    from astrbot.core.message.interactive_ui import ViewResult as AstrBotViewResult
except Exception:  # pragma: no cover - AstrBot <4.30 / standalone fallback
    AstrBotViewResult = None  # type: ignore[assignment]

try:
    from astrbot.api.web import request as astrbot_web_request
except Exception:  # pragma: no cover
    astrbot_web_request = None

try:
    from starlette.responses import Response as StarletteResponse
except Exception:  # pragma: no cover
    StarletteResponse = None

try:
    from quart import Response as QuartResponse
    from quart import request as quart_request
except Exception:  # pragma: no cover
    QuartResponse = None
    quart_request = None

if __package__:
    from .bridges.avatar_bridge import CharacterAvatarBridge, UserAvatarBridge
    from .bridges.brand_icon_bridge import BrandIconBridge
    from .bridges.companion_bridge import CompanionBridge, discover_private_companion_api
    from .bridges.memory_bridge import MemoryBridge
    from .bridges.scene_art_bridge import SceneArtBridge
    from .bridges.tunnel import QuickTunnelManager
    from .bridges.web_server import (
        MapWebServer,
        is_strict_loopback_request,
        open_local_url_safely,
    )
    from .core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port
    from .core.map_service import (
        CONFIG_SECTION_KEYS,
        LEGACY_LLM_TOOL_TO_DOMAIN,
        MAP_SKILL_TOOL_NAMES,
        MapCompanionService,
        flatten_plugin_config,
        resolve_canonical_llm_tool_name,
    )
    from .core.performance_tuner import normalize_render_tier_id
    from .transport import http_router
    from .transport.pack_upload import dashboard_parts, is_upload_file, spool_pack
    from .transport.http_core import (
        DASHBOARD,
        HttpResult,
        NeutralRequest,
        RouterContext,
        Upload,
        err_envelope as _err_envelope,
        ok_envelope as _ok_envelope,
    )
else:
    from bridges.avatar_bridge import CharacterAvatarBridge, UserAvatarBridge
    from bridges.brand_icon_bridge import BrandIconBridge
    from bridges.companion_bridge import CompanionBridge, discover_private_companion_api
    from bridges.memory_bridge import MemoryBridge
    from bridges.scene_art_bridge import SceneArtBridge
    from bridges.tunnel import QuickTunnelManager
    from bridges.web_server import (
        MapWebServer,
        is_strict_loopback_request,
        open_local_url_safely,
    )
    from core.config_defaults import DEFAULT_STANDALONE_PORT, resolve_standalone_port
    from core.map_service import (
        CONFIG_SECTION_KEYS,
        LEGACY_LLM_TOOL_TO_DOMAIN,
        MAP_SKILL_TOOL_NAMES,
        MapCompanionService,
        flatten_plugin_config,
        resolve_canonical_llm_tool_name,
    )
    from core.performance_tuner import normalize_render_tier_id
    from transport import http_router
    from transport.pack_upload import dashboard_parts, is_upload_file, spool_pack
    from transport.http_core import (
        DASHBOARD,
        HttpResult,
        NeutralRequest,
        RouterContext,
        Upload,
        err_envelope as _err_envelope,
        ok_envelope as _ok_envelope,
    )

PLUGIN_NAME = "astrbot_plugin_map_companion"
PLUGIN_VERSION = "1.3.2"
PAGE_API_PREFIX = f"/{PLUGIN_NAME}/page"

_CONFIG_KEY_TO_SECTION_CACHE: dict[str, str] | None = None


def _get_config_key_to_section() -> dict[str, str]:
    """Lazily map flat config keys to their grouped ``_conf_schema.json`` section name."""
    global _CONFIG_KEY_TO_SECTION_CACHE
    if _CONFIG_KEY_TO_SECTION_CACHE is not None:
        return _CONFIG_KEY_TO_SECTION_CACHE
    mapping: dict[str, str] = {}
    try:
        schema_path = _PLUGIN_ROOT / "_conf_schema.json"
        raw_schema = json.loads(schema_path.read_text(encoding="utf-8"))
        if isinstance(raw_schema, dict):
            for sec_name, sec_def in raw_schema.items():
                if (
                    isinstance(sec_def, dict)
                    and sec_def.get("type") == "object"
                    and isinstance(sec_def.get("items"), dict)
                ):
                    for field_key in sec_def["items"]:
                        mapping[str(field_key)] = str(sec_name)
    except Exception:
        mapping = {}
    _CONFIG_KEY_TO_SECTION_CACHE = mapping
    return mapping

_ACTIVE_EXTENSION_API: MapCompanionExtensionAPI | None = None


def get_map_companion_api() -> MapCompanionExtensionAPI | None:
    """Return active plugin extension API while running."""
    api = _ACTIVE_EXTENSION_API
    if api is None or not api.plugin.runtime_ready:
        return None
    return api


class MapCompanionExtensionAPI:
    """Public low-coupling extension API exposed on ``star_instance.extension_api``."""

    def __init__(self, plugin: MapCompanionPlugin) -> None:
        self.plugin = plugin

    def companion_v2_status(self) -> dict[str, Any]:
        """Synchronous provider status contract (``companion.provider-status.v1``)."""
        return self.plugin.companion_bridge.companion_v2_status()

    @property
    def service(self) -> MapCompanionService:
        return self.plugin.service

    @property
    def companion_bridge(self) -> CompanionBridge:
        return self.plugin.companion_bridge

    @property
    def memory_bridge(self) -> MemoryBridge:
        return self.plugin.memory_bridge

    def get_live_location(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self.plugin.companion_bridge.get_live_location(
            request, scope=scope, role_id=role_id, user_id=user_id
        )

    def get_planning_places(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.plugin.companion_bridge.get_planning_places(
            request, scope=scope, role_id=role_id
        )

    def get_scene_visual_brief(
        self,
        request: Any = None,
        *,
        scope: str | None = None,
        role_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self.plugin.companion_bridge.get_scene_visual_brief(
            request, scope=scope, role_id=role_id, user_id=user_id
        )

    def register_scene_chat_handler(self, handler: Any) -> None:
        """Allow legacy hosts to register a scene-chat handler (refused when CEP v1 whisper router is active)."""
        if not self.plugin.service.config.get("enable_companion_bridge", True) or self.plugin.companion_bridge.cep_v1_active:
            return
        self.plugin.service.register_scene_chat_handler(handler)

    def on_room_hint(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Accept structured ``<pc_meta>`` ``room_hint`` pushed from ``private_companion``."""
        return self.plugin.companion_bridge.on_room_hint(event)

    def on_sleep_state_changed(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Accept real-time sleep start/finish/interrupt events pushed from ``private_companion``."""
        return self.plugin.companion_bridge.on_sleep_state_changed(payload)

    def on_presence_interaction(self, event: Mapping[str, Any] | None = None) -> Any:
        """Accept structured native-extension spatial events (together/game/live/reality)."""
        return self.plugin.companion_bridge.on_presence_interaction(event)

    async def on_room_sync(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Accept bidirectional ``companion.room-sync.v1`` state updates from «陪伴小屋»."""
        return await self.plugin.companion_bridge.on_room_sync(payload)


def _active_dashboard_request() -> Any:
    if astrbot_web_request is not None:
        try:
            _ = astrbot_web_request.method
            return astrbot_web_request
        except Exception:
            pass
    if quart_request is not None:
        try:
            _ = quart_request.method
            return quart_request
        except Exception:
            return None
    return None


def _dashboard_query(req: Any) -> Any:
    if req is None:
        return {}
    # AstrBot v4.29+ PluginRequest exposes `.query` (PluginMultiDict); keep legacy fallbacks too.
    for attr in ("query", "query_params", "args"):
        try:
            val = getattr(req, attr, None)
        except Exception:
            val = None
        if val is not None:
            return val
    return {}


def _binary_dashboard_response(
    payload: bytes,
    content_type: str,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> Any:
    mime = content_type.split(";")[0].strip() or "application/octet-stream"
    if StarletteResponse is not None:
        return StarletteResponse(
            content=payload,
            media_type=mime,
            status_code=status_code,
            headers=headers or {},
        )
    if QuartResponse is not None:
        resp = QuartResponse(payload, status=status_code, mimetype=mime)
        for k, v in (headers or {}).items():
            resp.headers[k] = v
        return resp
    return payload


def _dashboard_content_type(req: Any) -> str:
    if req is None:
        return ""
    try:
        ct = str(getattr(req, "content_type", "") or "").strip()
        if ct:
            return ct.lower()
    except Exception:
        pass
    try:
        hdrs = getattr(req, "headers", None)
        if hdrs is not None:
            for k in ("content-type", "Content-Type"):
                val = hdrs.get(k)
                if val:
                    return str(val).strip().lower()
            for k, v in hdrs.items():
                if str(k).lower() == "content-type" and v:
                    return str(v).strip().lower()
    except Exception:
        pass
    return ""


async def _dashboard_json(req: Any) -> dict[str, Any] | None:
    if req is None:
        return None
    if _dashboard_content_type(req).startswith("multipart/"):
        return None
    for attr in ("get_json", "json"):
        fn = getattr(req, attr, None)
        if callable(fn):
            try:
                res = fn(silent=True) if attr == "get_json" else fn()
                if asyncio.iscoroutine(res):
                    res = await res
                if isinstance(res, dict):
                    return res
            except TypeError:
                try:
                    res = fn()
                    if asyncio.iscoroutine(res):
                        res = await res
                    if isinstance(res, dict):
                        return res
                except Exception:
                    pass
            except Exception:
                pass
    return None


async def _dashboard_read_multipart(
    raw_req: Any,
    file_fields: tuple[str, ...],
    max_bytes: int | None,
    *,
    spool_dir: Path | None = None,
) -> Upload:
    """Extract uploaded file + form fields from AstrBot/Quart request into a neutral ``Upload``."""
    upload = Upload()
    if raw_req is None:
        return upload
    if spool_dir is not None:
        return await spool_pack(dashboard_parts(raw_req), file_fields, max_bytes, Path(spool_dir))
    form_attr = getattr(raw_req, "form", None)
    if form_attr is not None:
        try:
            form_val = form_attr() if callable(form_attr) else form_attr
            if inspect.isawaitable(form_val):
                form_val = await form_val
            if form_val is not None:
                pairs: list[tuple[Any, Any]] = []
                if callable(getattr(form_val, "lists", None)):
                    for fk, fvals in form_val.lists():
                        for fv in fvals:
                            pairs.append((fk, fv))
                elif callable(getattr(form_val, "multi_items", None)):
                    pairs.extend(form_val.multi_items())
                else:
                    if callable(getattr(form_val, "items", None)):
                        pairs.extend(form_val.items())
                    for sk in ("scope", "scope_kind"):
                        sv = None
                        for m_attr in ("getall", "getlist"):
                            m_fn = getattr(form_val, m_attr, None)
                            if callable(m_fn):
                                try:
                                    sv = m_fn(sk)
                                    break
                                except KeyError:
                                    sv = []
                                    break
                                except Exception:
                                    pass
                        if isinstance(sv, (list, tuple)):
                            for item_v in sv:
                                pairs.append((sk, item_v))
                        elif not pairs:
                            g_fn = getattr(form_val, "get", None)
                            if callable(g_fn):
                                g_val = g_fn(sk)
                                if g_val is not None:
                                    pairs.append((sk, g_val))
                for fk, fv in pairs:
                    if fk is None or fv is None:
                        continue
                    k_str = str(fk)
                    if is_upload_file(fv):
                        if k_str in ("scope", "scope_kind"):
                            upload.fields[k_str] = "group"
                        elif k_str in file_fields and not upload.found:
                            read_fn = getattr(fv, "read", None)
                            if callable(read_fn):
                                upload.found = True
                                upload.filename = getattr(fv, "filename", None)
                                raw_res = read_fn(max_bytes + 1) if max_bytes is not None else read_fn()
                                raw = await raw_res if inspect.isawaitable(raw_res) else raw_res
                                upload.data = raw if isinstance(raw, (bytes, bytearray)) else bytes(raw or b"")
                                if max_bytes is not None and len(upload.data) > max_bytes:
                                    upload.too_large = True
                        continue
                    v_str = str(fv).strip()
                    if k_str in ("scope", "scope_kind"):
                        prev = str(upload.fields.get(k_str) or "").strip().lower()
                        if (prev and prev != "private") or (v_str and v_str.lower() != "private"):
                            upload.fields[k_str] = "group"
                        else:
                            upload.fields[k_str] = v_str
                    else:
                        upload.fields[k_str] = str(fv)
        except Exception:
            upload.fields["scope"] = "group"
    if upload.found or not hasattr(raw_req, "files"):
        return upload
    files_attr = getattr(raw_req, "files", None)
    files = files_attr() if callable(files_attr) else files_attr
    if inspect.isawaitable(files):
        files = await files
    if files is None:
        return upload
    item = None
    for field in file_fields:
        item = files.get(field)
        if item is not None:
            break
    if item is None:
        return upload
    upload.found = True
    upload.filename = getattr(item, "filename", None)
    read_fn = getattr(item, "read", None)
    if not callable(read_fn):
        return upload
    raw_res = read_fn(max_bytes + 1) if max_bytes is not None else read_fn()
    raw = await raw_res if inspect.isawaitable(raw_res) else raw_res
    upload.data = raw if isinstance(raw, (bytes, bytearray)) else bytes(raw or b"")
    if max_bytes is not None and len(upload.data) > max_bytes:
        upload.too_large = True
    return upload


async def _to_dashboard_response_async(result: HttpResult) -> Any:
    """Async variant of :func:`_to_dashboard_response` that offloads blocking file reads off the event loop."""
    if result.kind == "file":
        fpath = Path(result.body)
        data = await asyncio.to_thread(fpath.read_bytes)
        return _binary_dashboard_response(
            data,
            result.content_type or "application/octet-stream",
            status_code=result.status,
            headers=result.headers or None,
        )
    return _to_dashboard_response(result)


def _to_dashboard_response(result: HttpResult) -> Any:
    """Convert a neutral :class:`HttpResult` into an AstrBot Dashboard API response."""
    if result.kind == "json":
        if result.strict_status:
            return _binary_dashboard_response(
                json.dumps(result.body, ensure_ascii=False).encode("utf-8"),
                "application/json",
                status_code=result.status,
                headers=result.headers or None,
            )
        return result.body
    if result.kind == "bytes":
        payload = result.body if isinstance(result.body, (bytes, bytearray)) else b""
        return _binary_dashboard_response(
            bytes(payload),
            result.content_type or "application/octet-stream",
            status_code=result.status,
            headers=result.headers or None,
        )
    if result.kind == "text":
        return _binary_dashboard_response(
            str(result.body or "").encode("utf-8"),
            result.content_type or "text/plain",
            status_code=result.status,
            headers=result.headers or None,
        )
    if result.kind == "file":
        fpath = Path(result.body)
        return _binary_dashboard_response(
            fpath.read_bytes(),
            result.content_type or "application/octet-stream",
            status_code=result.status,
            headers=result.headers or None,
        )
    raise ValueError(f"Unsupported neutral result kind: {result.kind!r}")


# Sanity-checked Dashboard route suffixes that must remain registered via ``transport.http_router.ROUTES``.
_REQUIRED_DASHBOARD_SUFFIXES: tuple[str, ...] = (
    "/tiles-batch-b64",
    "/offline/dem/<z>/<x>/<y>",
    "/offline/dem-b64/<z>/<x>/<y>",
    "/world/templates/preview",
    "/world/snapshots",
    "/world/snapshots/restore",
    "/world/snapshots/delete",
)


def _with_memory_target(handler):
    """Bind one real AstrBot window across nested calls and worker threads."""
    @functools.wraps(handler)
    async def wrapped(self, event, *args, **kwargs):
        target = {}
        if getattr(self, "enabled", True) and getattr(self, "service", None):
            scope = self._resolve_access_scope(event)
            if scope != "public_dm" and self.service.config.get("enable_companion_bridge", True):
                try:
                    session = str(event.unified_msg_origin or "").strip()
                    platform = str(event.get_platform_name() or "").strip()
                    manager = getattr(getattr(self, "context", None), "persona_manager", None)
                    resolver = getattr(manager, "resolve_selected_persona", None)
                    if session and platform and callable(resolver):
                        persona_id, _, _ = await resolver(umo=session, platform_name=platform)
                        target = {
                            "user_id": str(event.get_sender_id() or "").strip(),
                            "owner_bot_id": str(event.get_self_id() or "").strip(),
                            "platform": platform, "session_id": session, "persona_id": str(persona_id or ""),
                            "group_id": str(event.get_group_id() or "") if scope == "group" else "",
                            "scope": scope,
                        }
                except (AttributeError, TypeError, ValueError, RuntimeError):
                    target = {}
        with bind_memory_target(target):
            bridge = getattr(self, "companion_bridge", None)
            if target.get("scope") == "private" and getattr(bridge, "has_readonly_host", False):
                await bridge.refresh_readonly_role(user_id=target["user_id"], window_id=target["session_id"])
            return await handler(self, event, *args, **kwargs)
    return wrapped


@register(
    PLUGIN_NAME,
    "JosephTian876",
    "陪伴地图 · 通用世界引擎（7 套通用模板、一键人设生成、AI 精绘与场景绘景、3D 卫星地球、3 域精简对话工具与跨插件协同）",
    PLUGIN_VERSION,
    "https://github.com/JosephTian876/astrbot_plugin_map_companion",
)
class MapCompanionPlugin(Star):
    """AstrBot Star plugin entry for astrbot_plugin_map_companion."""

    def __init__(self, context: Context | None = None, config: Mapping[str, Any] | None = None) -> None:
        super().__init__(context)
        self._astrbot_config = config
        raw_cfg = flatten_plugin_config(config) if isinstance(config, Mapping) else {}
        self.config = raw_cfg
        self.enabled: bool = bool(raw_cfg.get("enabled", True))
        self.runtime_ready: bool = False
        if not self.enabled:
            self.extension_api = None
            return

        data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        if not data_dir:
            raise RuntimeError("无法获取插件数据目录，请检查 AstrBot 的插件存储配置。")

        self.service = MapCompanionService(
            plugin_root=_PLUGIN_ROOT,
            data_dir=data_dir,
            config=raw_cfg,
        )
        self.tunnel_manager = QuickTunnelManager(
            enabled=bool(self.service.config.get("enable_quick_tunnel", False))
        )
        self.companion_bridge = CompanionBridge(
            self.service,
            plugin=self,
            astrbot_context=self.context,
            is_enabled_fn=lambda: bool(self.enabled and self.service.config.get("enabled", True) and self.service.config.get("enable_companion_bridge", True)),
            is_ready_fn=lambda: bool(self.runtime_ready),
        )
        bridge_enabled = self.service.config.get("enable_companion_bridge", True) is True
        self.memory_bridge = MemoryBridge(self.service, context=context)
        self.avatar_bridge = CharacterAvatarBridge(
            self.service,
            host_api_fn=self._available_host_api,
            companion_connected_fn=lambda: self.companion_bridge.is_connected,
        )
        self.companion_bridge.set_avatar_sync_fn(self.avatar_bridge.sync_from_companion)
        self.user_avatar_bridge = UserAvatarBridge(
            self.service,
            companion_snapshot_fn=self.companion_bridge.get_companion_snapshot if bridge_enabled else None,
        )
        self.brand_icon_bridge = BrandIconBridge(self.service)
        self.scene_art_bridge = SceneArtBridge(
            self.service,
            host_api_fn=self._available_host_api,
            astrbot_context=self.context,
            companion_bridge=self.companion_bridge,
            plugin=self,
        )
        self.service.attach_hooks(
            memory_recorder=self.memory_bridge.record_memory,
            memory_updater=self.memory_bridge.update_capsule_sync,
            memory_deleter=self.memory_bridge.delete_capsule_sync,
            memory_querier=self.memory_bridge.query_place_memories,
            location_memory_querier=self.memory_bridge.query_location_memories,
            story_grounding_fn=self.memory_bridge.get_story_grounding_snippets,
            memory_connected_fn=lambda: self.memory_bridge.is_connected,
            memory_atlas_jump_fn=self.memory_bridge.stage_atlas_jump,
            memory_cache_invalidator=self.memory_bridge.invalidate_location_cache,
            memory_capsule_emitter=self.memory_bridge.emit_capsule,
            companion_connected_fn=lambda: self.companion_bridge.is_connected,
            tunnel_status_fn=self.tunnel_manager.status,
            avatar_info_fn=self.avatar_bridge.get_avatar_info,
            user_avatar_info_fn=self.user_avatar_bridge.get_user_avatar_info,
            brand_icon_info_fn=self.brand_icon_bridge.get_icon_info,
            scene_art_info_fn=self.scene_art_bridge.get_scene_art_info,
            scene_art_capabilities_fn=self.scene_art_bridge.get_scene_art_capabilities,
            scene_auto_art_trigger_fn=self.scene_art_bridge.maybe_auto_generate_scene_art,
            role_profile_fn=self.companion_bridge.get_connected_role_profile,
            live_mood_fn=self.companion_bridge.get_live_mood if bridge_enabled else None,
            companion_snapshot_fn=self.companion_bridge.get_companion_snapshot if bridge_enabled else None,
            art_jobs_fn=self.scene_art_bridge.list_art_jobs,
            private_chat_binding_fn=self.companion_bridge.get_private_chat_binding if bridge_enabled else None,
            llm_callable=self._invoke_astrbot_llm,
            vision_llm_callable=self._invoke_astrbot_vision_llm,
            scene_chat_qq_sync_fn=self.scene_art_bridge.sync_scene_to_chat,
            config_persist_fn=self._persist_plugin_config,
            llm_tool_sync_fn=self._sync_single_llm_tool,
            cottage_style_sync_fn=self.companion_bridge.sync_cottage_house_style if bridge_enabled else None,
            room_sync_fn=self.companion_bridge.push_room_sync if bridge_enabled else None,
            room_sync_status_fn=self.companion_bridge.get_room_sync_status if bridge_enabled else None,
            autonomous_photo_moment_fn=self.companion_bridge.submit_autonomous_photo_moment if bridge_enabled else None,
            cep_afterglow_fn=self.companion_bridge.record_cep_v2_afterglow if bridge_enabled else None,
            proactive_dispatch_fn=self.companion_bridge.dispatch_proactive_candidate_async if bridge_enabled else None,
            mobile_event_pusher=self.companion_bridge.push_mobile_event if bridge_enabled else None,
            routine_provider=self._routine_title_provider,
        )
        self.web_server = MapWebServer(
            self.service,
            host=str(self.service.config.get("standalone_host") or "127.0.0.1"),
            port=resolve_standalone_port(raw_cfg, default=resolve_standalone_port(self.service.config)),
            pages_dir=_PLUGIN_ROOT / "pages" / "陪伴地图",
            tunnel_manager=self.tunnel_manager,
            avatar_bridge=self.avatar_bridge,
            user_avatar_bridge=self.user_avatar_bridge,
            brand_icon_bridge=self.brand_icon_bridge,
            scene_art_bridge=self.scene_art_bridge,
            memory_bridge=self.memory_bridge,
        )

        self.extension_api = MapCompanionExtensionAPI(self)
        self._router_ctx = RouterContext(self.web_server, plugin=self)
        self._dashboard_views: dict[str, Any] = {}
        self._registered_dashboard_routes: list[str] = []
        self._companion_retry_task: asyncio.Task[Any] | None = None
        self._companion_backfill_task: asyncio.Task[Any] | None = None
        self._hd_geo_prewarm_task: asyncio.Task[Any] | None = None
        self._companion_rebind_inflight: bool = False
        self._companion_retry_interval: float = 2.0
        self._companion_retry_max_attempts: int = 30
        self._register_dashboard_routes()

    def _routine_title_provider(self) -> tuple[str, Any] | None:
        name = str(self.service.config.get("routine_title_embedding_provider") or "").strip()
        if not name or self.service.config.get("enable_companion_bridge") is not True:
            return None
        return name, self.context.get_provider_by_id(name)

    # --------------------------------- Plugin-level Companion Callback Forwarders
    def on_presence_interaction(self, event: Mapping[str, Any] | None = None) -> Any:
        """Forward native-extension spatial events when host calls ``entry.plugin`` directly."""
        return self.companion_bridge.on_presence_interaction(event)

    async def on_room_sync(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Forward ``companion.room-sync.v1`` updates when host calls ``entry.plugin`` directly."""
        return await self.companion_bridge.on_room_sync(payload)

    def on_room_hint(self, event: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Forward ``companion.room-hint.v1`` updates when host calls ``entry.plugin`` directly."""
        return self.companion_bridge.on_room_hint(event)

    def on_sleep_state_changed(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Forward sleep state events when host calls ``entry.plugin`` directly."""
        return self.companion_bridge.on_sleep_state_changed(payload)

    # ------------------------------------------------- Dashboard Web API Routes
    def _build_dashboard_request(self, path_params: Mapping[str, Any] | None = None) -> NeutralRequest:
        raw_req = _active_dashboard_request()
        method = "GET"
        ctype = ""
        hdrs: dict[str, str] = {}
        remote = ""
        if raw_req is not None:
            try:
                method = str(getattr(raw_req, "method", "GET") or "GET").upper()
            except Exception:
                method = "GET"
            ctype = _dashboard_content_type(raw_req)
            try:
                client = getattr(raw_req, "client", None)
                remote = str(
                    getattr(raw_req, "remote_addr", None)
                    or getattr(raw_req, "remote", None)
                    or (getattr(client, "host", None) if client is not None else None)
                    or ""
                )
            except Exception:
                remote = ""
            try:
                raw_headers = getattr(raw_req, "headers", None)
                if raw_headers is not None:
                    hdrs = {str(k): str(v) for k, v in raw_headers.items()}
            except Exception:
                hdrs = {}
        host_hdr = hdrs.get("Host") or hdrs.get("host") or ""
        return NeutralRequest(
            transport=DASHBOARD,
            method=method,
            query=_dashboard_query(raw_req),
            path_params=path_params,
            headers=hdrs,
            content_type=ctype,
            is_multipart=ctype.startswith("multipart/"),
            json_loader=lambda: _dashboard_json(raw_req),
            multipart_loader=lambda fields, max_bytes, spool_dir=None: _dashboard_read_multipart(
                raw_req, fields, max_bytes, spool_dir=spool_dir
            ),
            remote=remote,
            host=host_hdr,
            raw=raw_req,
        )

    def _make_dashboard_view(self, spec: http_router.RouteSpec) -> Any:
        http_router.shared_handler(spec)
        param_names = spec.param_names()

        async def _bound_view(plugin_self: MapCompanionPlugin, *args: Any, **kwargs: Any) -> Any:
            path_params: dict[str, Any] = {}
            for name, val in zip(param_names, args):
                path_params[name] = val
            path_params.update(kwargs)
            req = plugin_self._build_dashboard_request(path_params)
            result = await http_router.dispatch_route(spec, plugin_self._router_ctx, req)
            return await _to_dashboard_response_async(result)

        _bound_view.__name__ = f"_api_{spec.handler}"
        _bound_view.__qualname__ = f"{type(self).__name__}._api_{spec.handler}"
        _bound_view.__module__ = type(self).__module__
        return types.MethodType(_bound_view, self)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_api_"):
            key = name[5:]
            view = self._dashboard_views.get(key)
            if view is None:
                alias = http_router.LEGACY_DASHBOARD_ALIASES.get(key)
                if alias:
                    view = self._dashboard_views.get(alias)
            if view is None:
                spec = http_router.spec_for_handler(key, dashboard=True)
                if spec is not None:
                    view = self._make_dashboard_view(spec)
                    self._dashboard_views[spec.handler] = view
            if view is not None:
                return view
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def _register_dashboard_routes(self) -> None:
        """Register EVERY AstrBot Dashboard bridge route from ``transport.http_router.ROUTES``."""
        specs = http_router.dashboard_routes()
        for spec in specs:
            if spec.handler not in self._dashboard_views:
                self._dashboard_views[spec.handler] = self._make_dashboard_view(spec)

        register_api = getattr(self.context, "register_web_api", None)
        if not callable(register_api):
            return

        seen_suffixes: set[str] = set()
        for spec in specs:
            suffix = spec.dashboard_suffix()
            seen_suffixes.add(suffix)
            full_path = f"{PAGE_API_PREFIX}{suffix}"
            view = self._dashboard_views[spec.handler]
            register_api(full_path, view, list(spec.methods), spec.description)
            self._registered_dashboard_routes.append(full_path)

        missing = [s for s in _REQUIRED_DASHBOARD_SUFFIXES if s not in seen_suffixes]
        if missing:  # pragma: no cover - defensive drift guard
            raise RuntimeError(f"Unified router table missing required Dashboard routes: {missing}")

    def _resolve_candidate_provider_ids(
        self,
        config_key: str,
        route_kinds: tuple[str, ...],
    ) -> list[str]:
        """Resolve explicit config provider ID first, then zero-config host task model routes."""
        candidates: list[str] = []
        seen: set[str] = set()

        def _add(pid: Any) -> None:
            clean = str(pid or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                candidates.append(clean)

        _add(self.service.config.get(config_key))
        bridge = getattr(self, "companion_bridge", None)
        get_route = getattr(bridge, "get_task_model_route", None) if bridge is not None else None
        if callable(get_route):
            for kind in route_kinds:
                try:
                    route = get_route(kind)
                except Exception:
                    route = None
                if isinstance(route, Mapping):
                    _add(route.get("provider"))
                    _add(route.get("fallback"))
        return candidates

    async def _invoke_astrbot_vision_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        image_urls: list[str],
    ) -> str:
        """Call configured Vision LLM provider (explicit config -> host task route -> default)."""
        ctx = self.context
        if ctx is None or not image_urls:
            return ""
        candidate_pids = self._resolve_candidate_provider_ids(
            "vision_provider_map_analyze",
            ("screen.interpretation", "image.review"),
        )
        for configured_pid in candidate_pids:
            get_by_id = getattr(ctx, "get_provider_by_id", None)
            if callable(get_by_id):
                try:
                    provider = get_by_id(configured_pid)
                    if provider is not None and callable(getattr(provider, "text_chat", None)):
                        resp = await provider.text_chat(
                            prompt=user_prompt,
                            system_prompt=system_prompt,
                            image_urls=list(image_urls),
                        )
                        text = getattr(resp, "completion_text", None)
                        if isinstance(text, str) and text.strip():
                            return text
                        if isinstance(resp, str) and resp.strip():
                            return resp
                except Exception as exc:
                    logger.debug("AstrBot configured vision provider %s fallback: %s", configured_pid, type(exc).__name__)
            llm_gen = getattr(ctx, "llm_generate", None)
            if callable(llm_gen):
                try:
                    resp = await llm_gen(
                        chat_provider_id=configured_pid,
                        prompt=user_prompt,
                        system_prompt=system_prompt,
                        image_urls=list(image_urls),
                    )
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text
                except Exception as exc:
                    logger.debug("AstrBot configured vision llm_generate %s fallback: %s", configured_pid, type(exc).__name__)
        get_prov = getattr(ctx, "get_using_provider", None)
        if callable(get_prov):
            try:
                provider = get_prov()
                if provider is not None and callable(getattr(provider, "text_chat", None)):
                    resp = await provider.text_chat(
                        prompt=user_prompt,
                        system_prompt=system_prompt,
                        image_urls=list(image_urls),
                    )
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text
                    if isinstance(resp, str) and resp.strip():
                        return resp
            except Exception as exc:
                logger.debug("AstrBot vision provider.text_chat fallback: %s", type(exc).__name__)
        llm_gen = getattr(ctx, "llm_generate", None)
        if callable(llm_gen):
            try:
                get_pid = getattr(ctx, "get_current_chat_provider_id", None)
                pid = await get_pid(umo="") if callable(get_pid) else ""
                resp = await llm_gen(
                    chat_provider_id=pid,
                    prompt=user_prompt,
                    system_prompt=system_prompt,
                    image_urls=list(image_urls),
                )
                text = getattr(resp, "completion_text", None)
                if isinstance(text, str) and text.strip():
                    return text
            except Exception as exc:
                logger.debug("AstrBot vision context.llm_generate fallback: %s", type(exc).__name__)
        return ""

    async def _invoke_astrbot_llm(self, system_prompt: str, user_prompt: str) -> str:
        """Call configured World-Gen LLM provider (explicit config -> host task route -> default)."""
        ctx = self.context
        if ctx is None:
            return ""
        candidate_pids = self._resolve_candidate_provider_ids(
            "llm_provider_world_gen",
            ("life.planning", "world.generation"),
        )
        for configured_pid in candidate_pids:
            get_by_id = getattr(ctx, "get_provider_by_id", None)
            if callable(get_by_id):
                try:
                    provider = get_by_id(configured_pid)
                    if provider is not None and callable(getattr(provider, "text_chat", None)):
                        resp = await provider.text_chat(prompt=user_prompt, system_prompt=system_prompt)
                        text = getattr(resp, "completion_text", None)
                        if isinstance(text, str) and text.strip():
                            return text
                        if isinstance(resp, str) and resp.strip():
                            return resp
                except Exception as exc:
                    logger.debug("AstrBot configured world_gen provider %s fallback: %s", configured_pid, type(exc).__name__)
            llm_gen = getattr(ctx, "llm_generate", None)
            if callable(llm_gen):
                try:
                    resp = await llm_gen(
                        chat_provider_id=configured_pid,
                        prompt=user_prompt,
                        system_prompt=system_prompt,
                    )
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text
                except Exception as exc:
                    logger.debug("AstrBot configured world_gen llm_generate %s fallback: %s", configured_pid, type(exc).__name__)
        # Preferred: AstrBot v4 provider.text_chat
        get_prov = getattr(ctx, "get_using_provider", None)
        if callable(get_prov):
            try:
                provider = get_prov()
                if provider is not None and callable(getattr(provider, "text_chat", None)):
                    resp = await provider.text_chat(prompt=user_prompt, system_prompt=system_prompt)
                    text = getattr(resp, "completion_text", None)
                    if isinstance(text, str) and text.strip():
                        return text
                    if isinstance(resp, str) and resp.strip():
                        return resp
            except Exception as exc:
                logger.debug("AstrBot provider.text_chat fallback: %s", type(exc).__name__)
        # Fallback: AstrBot context.llm_generate
        llm_gen = getattr(ctx, "llm_generate", None)
        if callable(llm_gen):
            try:
                get_pid = getattr(ctx, "get_current_chat_provider_id", None)
                pid = await get_pid(umo="") if callable(get_pid) else ""
                resp = await llm_gen(
                    chat_provider_id=pid,
                    prompt=user_prompt,
                    system_prompt=system_prompt,
                )
                text = getattr(resp, "completion_text", None)
                if isinstance(text, str) and text.strip():
                    return text
            except Exception as exc:
                logger.debug("AstrBot context.llm_generate fallback: %s", type(exc).__name__)
        return ""

    async def _post_connect_sync_async(self) -> None:
        if str(self.service.config.get("character_avatar_mode") or "auto_sync") == "auto_sync":
            try:
                res = await self.avatar_bridge.sync_from_companion()
                res_reason = str(res.get("reason") or "").strip().lower() if isinstance(res, Mapping) else ""
                if isinstance(res, Mapping) and (
                    res.get("synced") or res_reason in ("avatar_unavailable", "avatar_removed", "no_avatar")
                ):
                    _bound, _ver, _caps = await asyncio.to_thread(
                        self.companion_bridge._probe_permission_state_sync
                    )
                    if _bound:
                        with self.companion_bridge._connection_lock:
                            self.companion_bridge._avatar_synced_grant_version = _ver or "synced"
            except Exception as exc:
                logger.debug("Post-connect avatar auto-sync skipped: %s", type(exc).__name__)

    async def _retry_companion_bridge_loop(self) -> None:
        """Exponential-backoff sentinel (2s->5s->15s->30s) handling late load & PC hot-reload self-healing."""
        base_interval = max(0.01, float(self._companion_retry_interval))
        backoff_schedule = (
            (base_interval, base_interval, base_interval, base_interval)
            if base_interval < 1.0
            else (2.0, 5.0, 15.0, 30.0)
        )
        miss_streak = 0
        while True:
            is_conn = self.companion_bridge.is_connected
            sleep_s = (
                (max(0.2, base_interval * 4.0) if base_interval < 1.0 else 30.0)
                if is_conn
                else backoff_schedule[min(miss_streak, len(backoff_schedule) - 1)]
            )
            try:
                await asyncio.sleep(sleep_s)
            except asyncio.CancelledError:
                return
            if not self.enabled or not self.runtime_ready:
                return
            if not bool(self.service.config.get("enable_companion_bridge", True)):
                miss_streak = len(backoff_schedule) - 1
                continue
            if self.companion_bridge.is_connected:
                miss_streak = 0
                if self.companion_bridge.cep_v1_active:
                    try:
                        await self.companion_bridge.watchdog_sync_permissions_async()
                        await asyncio.to_thread(self.companion_bridge.refresh_authorized_window)
                        await asyncio.to_thread(
                            self.companion_bridge.reconcile_from_host_snapshot,
                            force=False,
                            min_interval_seconds=60.0,
                        )
                    except asyncio.CancelledError:
                        return
                    except Exception as exc:
                        logger.debug("Periodic CEP v1 snapshot reconcile skipped: %s", type(exc).__name__)
                continue
            miss_streak += 1
            try:
                rebound = await asyncio.to_thread(self.companion_bridge.try_register)
                if rebound:
                    miss_streak = 0
                    logger.info(
                        "MapCompanion connected/rebound to private_companion via background sentinel"
                    )
                    await self._post_connect_sync_async()
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("CompanionBridge sentinel probe failed: %s", type(exc).__name__)

    def _persist_plugin_config(self, changed: Mapping[str, Any]) -> bool:
        """Sync runtime setting updates back to AstrBot plugin config so restarts never drift."""
        if not changed:
            return True
        for k, v in changed.items():
            self.config[k] = v
        host_cfg = self._astrbot_config
        if host_cfg is None or not hasattr(host_cfg, "__setitem__"):
            return False
        try:
            key_to_section = _get_config_key_to_section()
            uses_sections = any(
                isinstance(host_cfg.get(sec), MutableMapping)
                for sec in CONFIG_SECTION_KEYS
            ) if hasattr(host_cfg, "get") else False
            for k, v in changed.items():
                written_section = False
                if uses_sections:
                    sec = key_to_section.get(k)
                    if sec and isinstance(host_cfg.get(sec), MutableMapping):
                        host_cfg[sec][k] = v
                        written_section = True
                        for other_sec in CONFIG_SECTION_KEYS:
                            if other_sec == sec:
                                continue
                            other_obj = host_cfg.get(other_sec)
                            if isinstance(other_obj, MutableMapping) and k in other_obj:
                                del other_obj[k]
                    else:
                        for cand_sec in CONFIG_SECTION_KEYS:
                            sec_obj = host_cfg.get(cand_sec)
                            if isinstance(sec_obj, MutableMapping) and k in sec_obj:
                                sec_obj[k] = v
                                written_section = True
                                break
                if not written_section or (hasattr(host_cfg, "__contains__") and k in host_cfg):
                    host_cfg[k] = v
            save_fn = getattr(host_cfg, "save_config", None)
            if callable(save_fn):
                return save_fn() is not False
            return False
        except Exception as exc:
            logger.warning("Plugin config save pending: %s", type(exc).__name__)
            return False

    def _available_host_api(self):
        if not self.enabled or not self.service.config.get("enable_companion_bridge", True):
            return None
        return self.companion_bridge._host_api

    async def _sync_single_llm_tool(self, tool_name: str, enabled: bool) -> bool:
        """Live activate/deactivate an AstrBot LLM tool without restart."""
        ctx = self.context
        if ctx is None:
            return False
        method = "activate_llm_tool_async" if enabled else "deactivate_llm_tool_async"
        fn = getattr(ctx, method, None)
        if not callable(fn):
            alt = "activate_llm_tool" if enabled else "deactivate_llm_tool"
            fn = getattr(ctx, alt, None)
        if not callable(fn):
            return False
        try:
            res = fn(tool_name)
            if inspect.isawaitable(res):
                res = await res
            return res is not False
        except Exception as exc:
            logger.debug("LLM tool %s(%s) skipped: %s", method, tool_name, type(exc).__name__)
            return False

    async def _sync_all_llm_tools(self) -> None:
        disabled = set(self.service.get_disabled_llm_tools())
        for name in sorted(MAP_SKILL_TOOL_NAMES):
            await self._sync_single_llm_tool(name, name not in disabled)

    #: Core world-authoring domain tools ALWAYS omitted from group chat LLM tool schemas.
    GROUP_GATED_CORE_TOOLS: tuple[str, ...] = (
        "map_world_edit",
    )
    #: Write / paid-quota domain tools gated in group chat by default (opt-in via ``allow_group_world_mutations=True``).
    GROUP_GATED_WORLD_MUTATION_TOOLS: tuple[str, ...] = (
        "map_room_studio",
    )
    #: Full default group-gated domain tool set (ONLY ``map_observe`` remains open in group chat).
    GROUP_GATED_AUTHORING_TOOLS: tuple[str, ...] = tuple(
        sorted((*GROUP_GATED_CORE_TOOLS, *GROUP_GATED_WORLD_MUTATION_TOOLS))
    )
    #: Legacy 16-tool names still honored when internal helper methods are called directly.
    _LEGACY_GROUP_GATED_CORE_TOOLS: frozenset[str] = frozenset({
        "map_apply_world_template",
        "map_cobuild_room",
        "map_cocreate_draft",
        "map_create_world",
        "map_design_floorplan",
        "map_edit_indoor_layout",
        "map_generate_illustrated_map",
        "map_manage_wishlist",
    })
    _LEGACY_GROUP_GATED_MUTATION_TOOLS: frozenset[str] = frozenset({
        "map_add_landmark",
        "map_generate_scene_art",
        "map_manage_place_or_route",
        "map_move_to_place",
        "map_pin_memory",
        "map_plan_itinerary",
    })
    _GROUP_GATED_CORE_TOOL_SET: frozenset[str] = frozenset(GROUP_GATED_CORE_TOOLS)
    _GROUP_GATED_AUTHORING_TOOL_SET: frozenset[str] = frozenset(GROUP_GATED_AUTHORING_TOOLS)

    _GROUP_ACTION_ALIASES: dict[str, str] = {
        "map_move_to_place": "map_move_to_place",
        "move": "map_move_to_place",
        "移动": "map_move_to_place",
        "前往地标": "map_move_to_place",
        "移动与切换地点": "map_move_to_place",
        "map_plan_itinerary": "map_plan_itinerary",
        "plan_itinerary": "map_plan_itinerary",
        "规划行程": "map_plan_itinerary",
        "规划日常行程": "map_plan_itinerary",
        "map_generate_scene_art": "map_generate_scene_art",
        "generate_scene_art": "map_generate_scene_art",
        "绘景": "map_generate_scene_art",
        "绘图": "map_generate_scene_art",
        "绘制此刻场景": "map_generate_scene_art",
    }

    def _allowed_group_actions(self, event: Any) -> frozenset[str]:
        cfg = self.service.config
        if cfg.get("allow_group_world_mutations") is not True or event is None:
            return frozenset()
        group = getattr(event, "get_group_id", None)
        try:
            group_id = str((group() if callable(group) else getattr(event, "group_id", "")) or "").strip()
        except Exception:
            return frozenset()
        allowed = cfg.get("group_mutation_ids")
        actions = cfg.get("group_mutation_actions")
        if not group_id or not isinstance(allowed, (list, tuple, set)) or not isinstance(actions, (list, tuple, set)):
            return frozenset()
        if group_id not in {str(item).strip() for item in allowed}:
            return frozenset()
        normalized: set[str] = set()
        for raw_item in actions:
            token = str(raw_item or "").strip()
            if not token:
                continue
            head = token.split("（", 1)[0].split("(", 1)[0].strip()
            canonical = self._GROUP_ACTION_ALIASES.get(token) or self._GROUP_ACTION_ALIASES.get(head)
            if canonical:
                normalized.add(canonical)
        return frozenset(name for name in ("map_move_to_place", "map_plan_itinerary", "map_generate_scene_art")
                         if name in normalized and not self.service.is_llm_tool_disabled(name))

    def _disabled_tool_message(self, tool_name: str) -> str | None:
        if not getattr(self, "enabled", True) or not self.service.config.get("enabled", True):
            return "陪伴地图已停用。"
        if self.service.is_llm_tool_disabled(tool_name):
            canonical = resolve_canonical_llm_tool_name(tool_name)
            return f"地图工具「{canonical}」目前已被用户关闭，请先在地图技能设置中确认。"
        return None

    def _group_scope_blocked_message(self, event: Any, tool_name: str) -> str | None:
        access = self._resolve_access_scope(event)
        if access == "private":
            return None
        if access == "group":
            allowed = self._allowed_group_actions(event)
            if tool_name in allowed or (tool_name == "map_room_studio" and allowed):
                return None
        return (
            f"地图写入工具「{tool_name}」仅在私聊的主人或管理员窗口及明确授权的群操作中开放，"
            "当前会话可查看公开摘要。"
        )

    def _apply_scope_tool_gating(self, req: Any, *, scope: str, event: Any = None) -> None:
        """Expose only domain tools with at least one authorized action in this window."""
        if scope == "disabled":
            group_blocked = MAP_SKILL_TOOL_NAMES
        elif scope == "private":
            group_blocked = frozenset()
        elif scope == "group" and self._allowed_group_actions(event):
            group_blocked = self._GROUP_GATED_CORE_TOOL_SET
        else:
            group_blocked = self._GROUP_GATED_AUTHORING_TOOL_SET
        disabled_tools: frozenset[str] = frozenset()
        svc = getattr(self, "service", None)
        get_disabled = getattr(svc, "get_disabled_llm_tools", None) if svc is not None else None
        if callable(get_disabled):
            try:
                disabled_tools = frozenset(get_disabled() or ())
            except Exception:
                disabled_tools = frozenset()
        blocked_set = group_blocked | disabled_tools

        func_tool = getattr(req, "func_tool", None)
        if func_tool is not None:
            raw_tools = getattr(func_tool, "tools", None)
            if isinstance(raw_tools, list):
                kept: list[Any] = []
                map_indices: list[int] = []
                map_items: list[Any] = []
                changed = False
                for tool in raw_tools:
                    tname = str(getattr(tool, "name", "") or "")
                    if tname in blocked_set:
                        changed = True
                        continue
                    if tname in MAP_SKILL_TOOL_NAMES:
                        map_indices.append(len(kept))
                        map_items.append(tool)
                    kept.append(tool)
                if len(map_items) > 1:
                    sorted_map_items = sorted(map_items, key=lambda t: str(getattr(t, "name", "") or ""))
                    if [getattr(t, "name", "") for t in sorted_map_items] != [getattr(t, "name", "") for t in map_items]:
                        changed = True
                        for pos, item in zip(map_indices, sorted_map_items):
                            kept[pos] = item
                if changed:
                    try:
                        cloned = copy.copy(func_tool)
                        cloned.tools = kept
                        req.func_tool = cloned
                    except Exception:
                        func_tool.tools = kept
            elif blocked_set and callable(getattr(func_tool, "remove_tool", None)):
                for tname in sorted(blocked_set):
                    try:
                        func_tool.remove_tool(tname)
                    except Exception:
                        pass

        raw_req_tools = getattr(req, "tools", None)
        if isinstance(raw_req_tools, list):
            def _tool_item_name(item: Any) -> str:
                if isinstance(item, Mapping):
                    fn = item.get("function")
                    if isinstance(fn, Mapping) and fn.get("name"):
                        return str(fn["name"])
                    return str(item.get("name") or "")
                return str(getattr(item, "name", "") or "")

            kept_list: list[Any] = []
            map_pos: list[int] = []
            map_objs: list[Any] = []
            list_changed = False
            for item in raw_req_tools:
                tname = _tool_item_name(item)
                if tname in blocked_set:
                    list_changed = True
                    continue
                if tname in MAP_SKILL_TOOL_NAMES:
                    map_pos.append(len(kept_list))
                    map_objs.append(item)
                kept_list.append(item)
            if len(map_objs) > 1:
                sorted_objs = sorted(map_objs, key=_tool_item_name)
                if [_tool_item_name(t) for t in sorted_objs] != [_tool_item_name(t) for t in map_objs]:
                    list_changed = True
                    for pos, item in zip(map_pos, sorted_objs):
                        kept_list[pos] = item
            if list_changed:
                req.tools = kept_list

    # ---------------------------------------------------- Lifecycle Hooks
    async def initialize(self) -> None:
        global _ACTIVE_EXTENSION_API
        if not self.enabled:
            self.runtime_ready = False
            return

        try:
            self.service.set_main_event_loop(asyncio.get_running_loop())
        except RuntimeError:
            pass

        configured_tier = normalize_render_tier_id(self.service.config.get("render_tier", "auto"))
        pure_text_boot = configured_tier == "text"
        bg_interval = 45.0 if pure_text_boot else 5.0

        await self._sync_all_llm_tools()
        await self.service.start_background_loop(interval_seconds=bg_interval)

        # M1: Prewarm Natural Earth HD 1:10m lightweight (mtime, size) metadata off the event loop!
        async def _bg_prewarm_hd_geo() -> None:
            try:
                await asyncio.to_thread(self.service.offline_packs.prewarm_hd_geo_cache)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("Background HD GeoJSON metadata prewarm skipped: %s", type(exc).__name__)

        hd_task = getattr(self, "_hd_geo_prewarm_task", None)
        if hd_task is None or hd_task.done():
            self._hd_geo_prewarm_task = asyncio.create_task(_bg_prewarm_hd_geo())
        if not pure_text_boot and bool(self.service.config.get("enable_standalone_server", True)):
            try:
                await self.web_server.start()
            except Exception as exc:
                logger.warning("MapCompanion standalone web server failed to start: %s", type(exc).__name__)
        elif pure_text_boot:
            logger.info(
                "MapCompanion running in pure-text render tier: skipped standalone web server, "
                "tick=%ss, chat-first tools active",
                int(bg_interval),
            )

        if not pure_text_boot and bool(self.service.config.get("enable_quick_tunnel", False)) and self.web_server.ready_base_url:
            try:
                await self.tunnel_manager.start(self.web_server.ready_base_url)
            except Exception as exc:
                logger.debug("Quick tunnel autostart skipped: %s", type(exc).__name__)

        self.runtime_ready = True
        _ACTIVE_EXTENSION_API = self.extension_api
        if bool(self.service.config.get("enable_companion_bridge", True)):
            connected = await asyncio.to_thread(self.companion_bridge.try_register)
            if connected:
                await self._post_connect_sync_async()
            # Offload foreign photo pin backfill to a non-blocking background worker thread.
            async def _bg_backfill() -> None:
                try:
                    await asyncio.to_thread(self.companion_bridge._backfill_foreign_photo_pins)
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.debug("Background photo pin backfill skipped: %s", type(exc).__name__)

            if self._companion_backfill_task is None or self._companion_backfill_task.done():
                self._companion_backfill_task = asyncio.create_task(_bg_backfill())
            # Always keep exponential-backoff sentinel active to handle late load & PC hot-reload self-healing.
            if self._companion_retry_task is None or self._companion_retry_task.done():
                self._companion_retry_task = asyncio.create_task(self._retry_companion_bridge_loop())

        logger.info(
            "MapCompanion initialized (standalone=%s, companion_connected=%s)",
            self.web_server.base_url if self.web_server.bound_port else "disabled",
            self.companion_bridge.is_connected,
        )

    async def terminate(self) -> None:
        global _ACTIVE_EXTENSION_API
        self.runtime_ready = False
        if not hasattr(self, "service"):
            return
        if _ACTIVE_EXTENSION_API is self.extension_api:
            _ACTIVE_EXTENSION_API = None
        retry_task = getattr(self, "_companion_retry_task", None)
        self._companion_retry_task = None
        backfill_task = getattr(self, "_companion_backfill_task", None)
        self._companion_backfill_task = None
        prewarm_task = getattr(self, "_hd_geo_prewarm_task", None)
        self._hd_geo_prewarm_task = None
        for bg_task in (prewarm_task, retry_task, backfill_task):
            if bg_task is not None and not bg_task.done():
                bg_task.cancel()
                try:
                    await bg_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
        await self.companion_bridge.aclose()
        await self.memory_bridge.drain_pending_tasks()
        shutdown_art = getattr(self.scene_art_bridge, "shutdown_art_jobs", None)
        if callable(shutdown_art):
            try:
                await shutdown_art()
            except Exception as exc:
                logger.debug("shutdown_art_jobs warning: %s", type(exc).__name__)
        await self.service.stop_background_loop()
        await self.web_server.stop()
        self.service.close()

    # ---------------------------------------- Cross-Plugin Laya Control Center Hook
    def laya_gate_status_snapshot(self) -> dict[str, Any]:
        """Read-only duck-typed snapshot consumed by ``private_companion`` Laya Control Center."""
        return self.service.laya_gate_status_snapshot()

    async def update_laya_gate_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Update map_companion Laya decision gate settings cleanly."""
        return await self.service.update_laya_gate_settings(updates)

    # ------------------------------------------------------ Chat Commands
    @staticmethod
    def _group_command_blocked_message(sub_label: str, *, access_scope: str = "group") -> str:
        if access_scope == "public_dm":
            return (
                f"「/地图 {sub_label}」会修改主人的世界状态或同行位置，仅限主人或 AstrBot 管理员使用。"
                "你仍可使用 `/地图`、`/地图 行程`、`/地图 房间` 查看公开概览。"
            )
        return (
            f"「/地图 {sub_label}」会修改主人的世界状态或同行位置，默认仅在私聊模式开放。"
            "群聊下可使用 `/地图`、`/地图 行程`、`/地图 房间` 查看公开概览。"
        )

    @staticmethod
    def _format_album_footprint_line(ph: dict[str, Any]) -> str:
        place = str(ph.get("place_name") or "").strip()
        city = str(ph.get("city") or "").strip()
        label = place or city or "留影"
        cap = str(ph.get("caption") or "").strip()
        # Deduplicate repeated leading place/city prefixes (e.g. "晨光公寓 · 晨光公寓 · 晴 -2°C")
        prefixes = [p for p in (label, city) if p]
        changed = True
        while cap and changed:
            changed = False
            low_cap = cap.casefold()
            for pref in prefixes:
                low_pref = pref.casefold()
                if low_cap == low_pref:
                    cap = ""
                    changed = True
                    break
                if low_cap.startswith(low_pref):
                    tail = cap[len(pref):]
                    stripped = tail.lstrip(" ·•-—:：/，, ")
                    if len(stripped) < len(tail):
                        cap = stripped
                        changed = True
                        break
        cap = cap[:36].strip()
        return f"  · {label}{(' · ' + cap) if cap else ''}"

    @_with_memory_target
    async def _handle_map_command(self, event: AstrMessageEvent) -> str:
        if not getattr(self, "enabled", True) or not self.service.config.get("enabled", True):
            return "陪伴地图已停用。"
        raw = str(getattr(event, "message_str", "") or "").strip()
        parts = raw.split()
        sub = parts[1].strip().lower() if len(parts) > 1 else ""
        arg = " ".join(parts[2:]).strip() if len(parts) > 2 else ""
        access_scope = self._resolve_access_scope(event)
        scope = self._effective_data_scope(access_scope)

        if sub in ("claim", "认领", "认领历史足迹", "恢复足迹"):
            if access_scope != "private":
                return self._group_command_blocked_message("认领历史足迹", access_scope=access_scope)
            try:
                res = await asyncio.to_thread(self.service.claim_legacy_footprints, scope="private")
                if res.get("already_claimed"):
                    return "当前世界没有待认领的历史足迹，所有照片钉与手账均已归属完成。"
                c = res.get("claimed") or {}
                return (
                    f"已安全认领 {res.get('claimed_total', 0)} 条历史地图足迹"
                    f"（照片钉 {c.get('photo_pins', 0)} · 旅行手账 {c.get('travel_album', 0)} · "
                    f"地点记忆 {c.get('place_memories', 0)} · 绘景记录 {c.get('art_jobs', 0)}）。"
                )
            except (ValueError, PermissionError, RuntimeError) as exc:
                return f"认领历史足迹失败：{exc}"

        if sub in ("join", "陪她", "过来", "同行"):
            if access_scope != "private":
                return self._group_command_blocked_message("同行", access_scope=access_scope)
            try:
                res = await self.service.presence_action({"action": "join", "scope": scope})
                snap = res["scene_snapshot"]
                return f"已走到{snap['role_name']}身旁（{snap['place_name']}）：{snap['status_line']}"
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"切换同行模式失败：{exc}"

        if sub in ("observe", "旁观", "看看"):
            if access_scope != "private":
                return self._group_command_blocked_message("旁观", access_scope=access_scope)
            try:
                res = await self.service.presence_action({"action": "observe", "scope": scope})
                snap = res["scene_snapshot"]
                return f"已切换为安静旁观模式 · {snap['role_name']}当前在{snap['place_name']}。"
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"切换旁观模式失败：{exc}"

        if sub in ("arrive", "抵达", "到达"):
            if access_scope != "private":
                return self._group_command_blocked_message("抵达", access_scope=access_scope)
            try:
                res = await self.service.arrive_travel({"scope": scope})
                snap = res["scene_snapshot"]
                return f"{snap['role_name']}已抵达{snap['place_name']}（{snap['weather']['condition']} {round(snap['weather']['temperature_c'])}°C）。"
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"当前暂无法执行抵达：{exc}"

        if sub in ("switch", "切换"):
            if access_scope != "private":
                return self._group_command_blocked_message("切换", access_scope=access_scope)
            if not arg:
                return "请指定要切换的世界名称或预设 ID，例如：/地图 切换 晨光海滨城"
            try:
                res = await self.service.switch_world({"preset_id": arg, "world_id": arg})
                return f"已切换世界至「{res['world']['name']}」。"
            except (ValueError, KeyError, RuntimeError, FileNotFoundError) as exc:
                return f"未找到可切换的世界「{arg}」：{exc}"

        if sub in ("行程", "itinerary", "trip", "日程"):
            summary = await self.service.build_text_summary(scope=scope)
            lines = [f"🗓️ 陪伴行程 · {summary['role_name']}（{summary['world_name']}）"]
            transit = summary.get("transit")
            if isinstance(transit, Mapping):
                pct = max(0, min(100, int(round(float(transit.get("progress", 0.0) or 0.0) * 100.0))))
                lines.append(
                    f"🚆 当前在途：{transit.get('from_place_name', '')} → {transit.get('to_place_name', '')}"
                    f"（{transit.get('mode_label', '通勤')} · {pct}% · 预计 {transit.get('eta_minutes', 1)} 分钟）"
                )
            else:
                lines.append(f"📍 当前驻留：{summary['place_name']}（{summary['activity']}）")
            items = summary.get("itinerary") or []
            if items:
                for idx, it in enumerate(items, start=1):
                    raw_t = str(it.get("planned_depart_at") or it.get("scheduled_time") or "").strip()
                    if raw_t:
                        m_hm = re.search(r"T(\d{2}:\d{2})", raw_t)
                        hhmm = m_hm.group(1) if m_hm else raw_t[:16]
                        t_label = f" · {hhmm}"
                    else:
                        t_label = ""
                    title_seg = f"（{it['title']}）" if it.get("title") else ""
                    lines.append(f"{idx}. {it['place_name']}{title_seg}{t_label} [{it.get('status') or 'planned'}]")
            else:
                lines.append("暂无待执行行程，可用 `/地图 出发 <地点名>` 随时启程。")
            return "\n".join(lines)

        if sub in ("房间", "room", "rooms", "室内"):
            summary = await self.service.build_text_summary(scope=scope)
            rooms = summary.get("rooms") or []
            space_name = summary.get("indoor_space_name") or summary.get("place_name") or "当前居所"
            lines = [f"🏡 房间动态 · {summary['role_name']} · {space_name}"]
            if summary.get("room_name") and summary.get("status") != "commuting":
                lines.append(f"📍 当前房间：{summary['room_name']}")
            elif summary.get("status") == "commuting":
                lines.append("🚆 伙伴正在外出通勤途中，暂不在室内房间。")
            if summary.get("room_atmosphere"):
                lines.append(f"🕯️ 房间氛围：{summary['room_atmosphere']}")
            if summary.get("recent_room_change"):
                lines.append(f"🪄 最近改动：{summary['recent_room_change']}")
            if rooms:
                lines.append("🚪 房间清单：")
                for rm in rooms[:10]:
                    mark = "●" if rm.get("is_current") else "○"
                    fl_seg = f" · {rm['floor_label']}" if rm.get("floor_label") else ""
                    lines.append(f"  {mark} {rm['name']}{fl_seg}（摆件 {rm.get('furniture_count', 0)} 件）")
            else:
                lines.append("当前地点为户外场景，暂无室内平面房间。")
            return "\n".join(lines)

        if sub in ("足迹", "diary", "album", "footprints", "相册"):
            summary = await self.service.build_text_summary(scope=scope)
            lines = [f"📓 旅行足迹 · {summary['role_name']}（{summary['world_name']}）"]
            if summary.get("past_visit_hint"):
                lines.append(f"🫧 此地旧忆：{summary['past_visit_hint']}")
            diary = summary.get("recent_diary") or []
            if diary:
                lines.append("✍️ 最近日记：")
                for entry in diary[:5]:
                    place_label = str(entry.get("place_name") or "").strip()
                    summary_label = str(entry.get("summary") or "").strip()
                    title = str(entry.get("title") or "").strip() or place_label or summary_label or "旅途小记"
                    raw_body = str(entry.get("slice_text") or entry.get("text") or "").strip()
                    if not raw_body and summary_label and summary_label != title:
                        raw_body = summary_label
                    text_seg = raw_body[:60]
                    lines.append(f"  · {title}：{text_seg}" if text_seg else f"  · {title}")
            album = summary.get("recent_album") or []
            if album:
                lines.append("📷 最近留影：")
                for ph in album[:4]:
                    lines.append(self._format_album_footprint_line(ph))
            if not diary and not album:
                lines.append("还没有记录下足迹，快去新地点走走吧。")
            return "\n".join(lines)

        if sub in ("出发", "go", "travel", "前往"):
            if access_scope != "private":
                return self._group_command_blocked_message("出发", access_scope=access_scope)
            if not arg:
                summary = await self.service.build_text_summary(scope=scope)
                names = [p["name"] for p in (summary.get("places") or []) if not p.get("is_current")][:6]
                hint = " / ".join(names) if names else "目标地点名"
                return f"请指定目的地，例如：/地图 出发 {hint}"
            try:
                summary = await self.service.build_text_summary(scope=scope)
                target_low = arg.lower()
                matched_place = None
                for p in summary.get("places") or []:
                    pid = str(p.get("place_id") or "")
                    pname = str(p.get("name") or "")
                    if pid.lower() == target_low or pname.lower() == target_low:
                        matched_place = p
                        break
                if matched_place is None:
                    for p in summary.get("places") or []:
                        pname = str(p.get("name") or "")
                        pcity = str(p.get("city") or "")
                        if target_low in pname.lower() or (pcity and target_low in pcity.lower()):
                            matched_place = p
                            break
                if matched_place is not None:
                    res = await self.service.start_travel({"to_place_id": matched_place["place_id"], "scope": scope})
                    snap = res["scene_snapshot"]
                    transit = snap.get("transit") if isinstance(snap.get("transit"), Mapping) else None
                    if transit:
                        return (
                            f"🚆 {snap['role_name']}已启程前往「{matched_place['name']}」"
                            f"（{transit.get('mode_label', '通勤')} · 预计 {transit.get('eta_minutes', 1)} 分钟）。"
                        )
                    return f"📍 {snap['role_name']}已在「{matched_place['name']}」。"
                matched_room = None
                for rm in summary.get("rooms") or []:
                    rname = str(rm.get("name") or "")
                    rid_val = str(rm.get("room_id") or "")
                    if rid_val.lower() == target_low or target_low in rname.lower():
                        matched_room = rm
                        break
                if matched_room is not None:
                    res = await self.service.presence_action(
                        {"action": "enter_room", "room_id": matched_room["room_id"], "scope": scope}
                    )
                    snap = res["scene_snapshot"]
                    return f"🏡 {snap['role_name']}已走进「{matched_room['name']}」：{snap['status_line']}"
                avail = "、".join(p["name"] for p in (summary.get("places") or [])[:6])
                return f"未找到名为「{arg}」的地点或房间。可选地点：{avail or '暂无'}"
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"出发操作失败：{exc}"

        summary = await self.service.build_text_summary(scope=scope)
        lines = [summary["text_card"]]
        if access_scope == "private":
            if self.web_server.bound_port:
                entry_url = self.web_server.issue_one_time_entry_url()
                lines.append(f"🌐 独立网页端（5 分钟单次安全链接）：{entry_url}")
            tunnel = self.tunnel_manager.status()
            if tunnel.get("public_url"):
                public_entry = self.web_server.issue_one_time_entry_url(str(tunnel["public_url"]))
                lines.append(f"📱 公网访问（5 分钟单次安全链接）：{public_entry}")
            lines.append(
                "💡 可用子指令：/地图 行程 | /地图 房间 | /地图 足迹 | /地图 出发 <地点> | /地图 同行 | /地图 旁观 | /地图 抵达"
            )
        elif access_scope == "public_dm":
            lines.append("💡 仅主人或管理员可打开管理端链接与修改世界；当前可用只读子指令：/地图 行程 | /地图 房间 | /地图 足迹")
        else:
            lines.append("💡 群聊可用只读子指令：/地图 行程 | /地图 房间 | /地图 足迹")
        return "\n".join(lines)

    def _build_map_command_result(self, event: AstrMessageEvent, text: str) -> Any:
        """Keep clickable map links in plain text even when AstrBot ``t2i_word_threshold`` is low (e.g. 150)."""
        res = event.plain_result(text)
        if ("http://" in text or "https://" in text) and callable(getattr(res, "use_t2i", None)):
            res.use_t2i(False)
        return res

    @filter.command("地图")
    async def cmd_map_zh(self, event: AstrMessageEvent):
        yield self._build_map_command_result(event, await self._handle_map_command(event))

    @filter.command("map")
    async def cmd_map_en(self, event: AstrMessageEvent):
        yield self._build_map_command_result(event, await self._handle_map_command(event))

    # ------------------------- Standalone Ambient Spatial Context Hook (v2.8)
    @staticmethod
    def _detect_event_scope(event: Any) -> str:
        """Detect ``group`` vs ``private`` strictly so group chats never leak private user context."""
        if event is None:
            return "public_dm"
        try:
            group = getattr(event, "get_group_id", None)
            gid = group() if callable(group) else getattr(event, "group_id", None)
            if gid and str(gid).strip() not in ("", "0", "None"):
                return "group"
            explicit = str(getattr(event, "scope_kind", "") or getattr(event, "scope", "")).strip().lower()
            if explicit == "group":
                return "group"
            private = getattr(event, "is_private_chat", None)
            if callable(private):
                return "private" if private() is True else "group"
            return "private" if explicit == "private" else "public_dm"
        except Exception:
            return "public_dm"

    def _is_owner_or_admin(self, event: Any) -> bool:
        """Fail-closed owner/admin verification for private-chat privileges & entry links."""
        if event is None:
            return False
        is_admin_fn = getattr(event, "is_admin", None)
        if callable(is_admin_fn):
            try:
                if is_admin_fn() is True:
                    return True
            except Exception:
                pass
        elif isinstance(is_admin_fn, bool) and is_admin_fn:
            return True

        sender_id = ""
        get_sid = getattr(event, "get_sender_id", None)
        if callable(get_sid):
            try:
                sender_id = str(get_sid() or "").strip()
            except Exception:
                sender_id = ""
        if not sender_id:
            sender_id = str(getattr(event, "sender_id", "") or getattr(event, "user_id", "") or "").strip()
        if not sender_id:
            return False

        svc_obj = getattr(self, "service", None)
        cfg = getattr(svc_obj, "config", None) if svc_obj is not None else getattr(self, "config", None)
        if isinstance(cfg, Mapping):
            owners_val = cfg.get("owner_user_ids")
            if isinstance(owners_val, (list, tuple, set)):
                if any(str(x).strip() == sender_id for x in owners_val if str(x).strip()):
                    return True
            elif isinstance(owners_val, str) and owners_val.strip():
                if any(x.strip() == sender_id for x in owners_val.split(",") if x.strip()):
                    return True

        ctx = getattr(self, "context", None)
        get_cfg = getattr(ctx, "get_config", None) if ctx is not None else None
        if callable(get_cfg):
            try:
                host_cfg = get_cfg()
                if isinstance(host_cfg, Mapping):
                    admins = host_cfg.get("admins_id") or host_cfg.get("admin_ids") or []
                    if isinstance(admins, (list, tuple, set)):
                        if any(str(a).strip() == sender_id for a in admins if str(a).strip()):
                            return True
            except Exception:
                pass

        cb = getattr(self, "companion_bridge", None)
        bind_fn = getattr(cb, "get_private_chat_binding", None) if cb is not None else None
        if callable(bind_fn):
            try:
                binding = bind_fn()
                if isinstance(binding, Mapping) and binding.get("bound") is True:
                    identities = {str(binding[key]).strip() for key in ("user_id", "target_id", "owner_user_id")
                                  if binding.get(key)}
                    umo = str(binding.get("umo") or "").strip()
                    actual_umo = str(getattr(event, "unified_msg_origin", "") or "").strip()
                    if umo and actual_umo != umo:
                        return False
                    if identities:
                        return identities == {sender_id}
                    return bool(umo and actual_umo == umo)
            except Exception:
                pass
        return False

    def _resolve_access_scope(self, event: Any) -> str:
        """Return ``'private'`` (verified owner/admin DM), ``'public_dm'`` (unprivileged DM), or ``'group'``."""
        raw_scope = self._detect_event_scope(event)
        if raw_scope != "private":
            return raw_scope
        return "private" if self._is_owner_or_admin(event) else "public_dm"

    @staticmethod
    def _effective_data_scope(access_scope: str) -> str:
        """Map ``public_dm`` onto strict read-only redacted ``group`` data scope."""
        return "private" if access_scope == "private" else "group"

    def _is_computer_use_none(self, event: Any, sys_prompt: str) -> bool:
        """Detect AstrBot 4.30 default ``computer_use_runtime == 'none'`` deterministically."""
        if (
            "User has not enabled the Computer Use feature." in sys_prompt
            or "ask the user to enable Computer Use" in sys_prompt
        ):
            return True
        ctx = getattr(self, "context", None)
        get_cfg = getattr(ctx, "get_config", None) if ctx is not None else None
        if callable(get_cfg):
            try:
                umo = getattr(event, "unified_msg_origin", None)
                cfg = get_cfg(umo=umo) if umo else get_cfg()
                if isinstance(cfg, Mapping):
                    ps = cfg.get("provider_settings")
                    if isinstance(ps, Mapping) and "computer_use_runtime" in ps:
                        return str(ps.get("computer_use_runtime") or "none").strip().lower() == "none"
                    if "computer_use_runtime" in cfg:
                        return str(cfg.get("computer_use_runtime") or "none").strip().lower() == "none"
            except Exception:
                pass
        return False

    def _strip_redundant_map_skill_prompt(self, event: Any, req: Any) -> None:
        """De-toxify auto-injected ``world-architect`` SKILL.md block when Computer Use is ``none``.

        In AstrBot 4.30 default ``computer_use_runtime == 'none'``, the LLM has no FileReadTool
        and cannot read ``SKILL.md``; keeping the injected index wastes ~784 tokens/turn AND
        creates a prompt contradiction ("MUST read SKILL.md first" vs "ask user to enable Computer Use").
        Stripping only our own skill entry deterministically preserves 100% KV-Cache stability
        while keeping ``skills/world-architect/SKILL.md`` available for Computer Use / Coding Agents.
        """
        raw_sys = str(getattr(req, "system_prompt", "") or "")
        if not raw_sys or "world-architect" not in raw_sys:
            return
        if not self._is_computer_use_none(event, raw_sys):
            return

        # 1) Markdown bullet form: `- **world-architect**: ...\n  File: ...`
        entry_re = re.compile(
            r"(?m)^- \*\*world-architect(?:\s*\([^)]*\))?\*\*:[^\n]*(?:\n[ \t]+File:[^\n]*)?\n?"
        )
        cleaned = entry_re.sub("", raw_sys)
        # 2) XML <skill> form: `<skill>\n  <name>world-architect</name>...\n</skill>`
        xml_re = re.compile(
            r"[ \t]*<skill>\s*<name>\s*world-architect\s*</name>[\s\S]*?</skill>\s*\n?",
            flags=re.IGNORECASE,
        )
        cleaned = xml_re.sub("", cleaned)
        if cleaned == raw_sys:
            return

        # Remove contradictory sandbox/Computer Use notice line that causes models to refuse map tools
        cleaned = re.sub(
            r"(?mi)^[^\n]*(?:ask the user to enable Computer Use|User has not enabled the Computer Use feature)[^\n]*\n?",
            "",
            cleaned,
        )

        # If no other skills remain inside <skills_instructions>, drop the empty wrapper
        def _prune_empty_skills_tag(match: re.Match[str]) -> str:
            block = match.group(0)
            if re.search(r"(?m)^- \*\*[^*]+\*\*:", block) or "<skill>" in block:
                return block
            return ""

        cleaned = re.sub(
            r"\n?<skills_instructions>[\s\S]*?</skills_instructions>\n?",
            _prune_empty_skills_tag,
            cleaned,
        )
        # Legacy astr_main_agent path without <skills_instructions> wrapper
        if "## Skills\n" in cleaned and not re.search(r"(?m)^- \*\*[^*]+\*\*:", cleaned):
            cleaned = re.sub(r"\n?## Skills\n[\s\S]*?\n(?=\n|$)", "\n", cleaned)
        req.system_prompt = cleaned.strip()

    def _build_proposal_tool_response(self, event: Any, res: Mapping[str, Any]) -> Any:
        """Return AstrBot 4.30 native ViewResult card on UI-capable hosts, or crisp text+deeplink on QQ."""
        if self._resolve_access_scope(event) != "private":
            return "请在已授权的私人窗口查看共创提案。"
        prop = res.get("proposal") if isinstance(res.get("proposal"), Mapping) else None
        if not prop:
            return str(res.get("message") or json.dumps(res, ensure_ascii=False, separators=(",", ":")))

        prop_id = str(prop.get("proposal_id") or "")
        role_id = str(res.get("role_id") or "")
        world_id = str(prop.get("world_id") or "")
        if not role_id or not world_id or world_id != res.get("world_id"):
            return "提案所属角色或世界已变化，请重新打开地图查看。"
        base_rev = int(prop.get("base_rev") or 1)
        title = str(prop.get("title") or "地图共创试穿提案")
        summary = str(prop.get("summary") or "")
        base_url = ""
        ws = getattr(self, "web_server", None)
        if ws is not None and getattr(ws, "bound_port", None):
            try:
                base_url = ws.issue_one_time_entry_url()
            except Exception:
                base_url = str(getattr(ws, "base_url", "") or "")
        fragment = urlencode({"cocreate-proposal": prop_id, "role_id": role_id, "world_id": world_id})
        preview_link = f"{base_url}#{fragment}"
        fallback_text = (
            f"已生成共创试穿提案「{title}」（proposal_id={prop_id}，base_rev={base_rev}）：{summary}。"
            f"点开陪伴地图即可实时试穿预览并一键采纳、再柔和点或取消：{preview_link}"
        )

        # Emit native AstrBot 4.30 ViewResult ONLY when platform supports interactive UI and view is registered
        platform_meta = getattr(event, "platform_meta", None)
        supports_ui = bool(getattr(platform_meta, "support_ui_interaction", False))
        if supports_ui and AstrBotViewResult is not None and self._is_chat_view_registered("cocreate_proposal_card"):
            try:
                return AstrBotViewResult(
                    name="cocreate_proposal_card",
                    title=f"✨ 共创试穿提案 · {title}",
                    text=fallback_text,
                    data={
                        "proposal_id": prop_id,
                        "role_id": role_id,
                        "world_id": world_id,
                        "expected_revision": max(1, base_rev),
                        "domain": str(prop.get("domain") or ""),
                        "title": title,
                        "summary": summary,
                        "narration": str(prop.get("narration") or ""),
                        "wcag": dict(prop.get("wcag") or {}),
                        "preview_url": preview_link,
                        "actions": ["approve", "soften", "reject"],
                    },
                )
            except Exception as exc:
                logger.debug("ViewResult fallback to plain text: %s", type(exc).__name__)
        return fallback_text

    def _is_chat_view_registered(self, view_name: str) -> bool:
        try:
            from astrbot.core.star.star import star_map
            plugin = star_map.get(self.__class__.__module__)
            if not plugin:
                return False
            return any(getattr(v, "name", "") == view_name for v in (getattr(plugin, "views", None) or ()))
        except Exception:
            return False

    @(getattr(filter, "ui_action", None) or (lambda *a, **k: (lambda fn: fn)))()
    async def on_cocreate_ui_action(self, event: AstrMessageEvent):
        """Handle AstrBot 4.30 ChatUI ViewResult proposal actions (approve / soften / reject)."""
        if not getattr(self, "enabled", True):
            return
        interaction_fn = getattr(event, "get_ui_interaction", None)
        interaction = interaction_fn() if callable(interaction_fn) else None
        if interaction is None:
            return
        act = str(getattr(interaction, "action_id", "") or "").strip().lower()
        if act not in ("approve", "soften", "reject"):
            return
        access_scope = self._resolve_access_scope(event)
        scope = self._effective_data_scope(access_scope)
        if access_scope != "private":
            if access_scope == "group":
                yield event.plain_result("群聊视角不可操作共创提案，请在主人私聊中确认。")
            else:
                yield event.plain_result("仅限主人或管理员私聊操作共创提案。")
            return

        raw_data = getattr(interaction, "data", None)
        data = dict(raw_data) if isinstance(raw_data, Mapping) else {}
        pid = str(data.get("proposal_id") or "").strip()
        exp_rev_raw = data.get("expected_revision", getattr(interaction, "expected_revision", None))
        exp_rev: int | None = None
        if exp_rev_raw not in (None, ""):
            try:
                exp_rev = int(exp_rev_raw)
            except (TypeError, ValueError):
                exp_rev = None

        if not pid:
            yield event.plain_result("缺少提案编号（proposal_id），请在地图共创工作室中查看。")
            return

        if act == "soften":
            try:
                ov = await asyncio.to_thread(self.service.get_cocreate_overview, scope=scope)
                hit = next((p for p in (ov.get("proposals") or []) if p.get("proposal_id") == pid), None)
                if not hit:
                    yield event.plain_result("该共创提案已处理或不存在。")
                    return
                base_ov = (hit.get("preview_state") or {}).get("theme_overlay") or hit.get("patch") or {}
                soft_res = await asyncio.to_thread(
                    self.service.preview_cocreate_ephemeral,
                    domain="theme",
                    patch={**dict(base_ov), "soften": True},
                )
                wcag_ratio = ((soft_res.get("wcag") or {}).get("wcag_min_ratio")) or 4.5
                yield event.plain_result(
                    f"已为你生成柔化版试穿预览（WCAG 最低对比度 {wcag_ratio}:1，未写库），可在陪伴地图顶部试穿预览条一键采纳。"
                )
            except Exception as exc:
                diagnostics.logger.warning("Co-create soften preview failed (%s)", type(exc).__name__)
                yield event.plain_result("柔化预览暂不可用，请稍后重试。")
            return

        try:
            res = await asyncio.to_thread(
                self.service.decide_cocreate_proposal,
                proposal_id=pid,
                decision=act,
                expected_rev=exp_rev,
                scope=scope,
            )
        except ValueError as exc:
            yield event.plain_result(f"提案操作未通过：{exc}")
            return
        if res.get("conflict"):
            yield event.plain_result(str(res.get("message") or "版本冲突，请刷新最新共创状态后再试。"))
            return
        if not res.get("ok"):
            yield event.plain_result(str(res.get("message") or "提案操作失败。"))
            return
        if act == "approve":
            yield event.plain_result(f"已采纳共创提案并写入时光机账本（rev={res.get('rev', '')}）。")
        else:
            yield event.plain_result("已取消本次试穿提案，原世界零改动。")

    @filter.on_llm_request()
    @_with_memory_target
    async def on_llm_request_ambient_world(self, event: AstrMessageEvent, req: Any) -> None:
        """Apply scope-aware map tool gating & inject standalone ambient context when bridge is inactive.

        Guarantees:
        - Deterministic map tool order & group-scope gating of heavy authoring tools on EVERY turn
          (even when ``private_companion`` is connected).
        - Deterministic ``SKILL.md`` de-toxification when ``computer_use_runtime == 'none'``.
        - ZERO double-injection when ``private_companion`` is connected.
        - Standalone dynamic world snapshots are marked temporary (``.mark_as_temp()``) so they
          never accumulate permanently in conversation history.
        """
        if req is None:
            return
        if not self.enabled or not bool(self.service.config.get("enabled", True)):
            self._apply_scope_tool_gating(req, scope="disabled", event=event)
            return
        access_scope = self._resolve_access_scope(event)
        scope = self._effective_data_scope(access_scope)
        try:
            self._apply_scope_tool_gating(req, scope=access_scope, event=event)
        except Exception as exc:
            logger.debug("Scope map tool gating skipped: %s", type(exc).__name__)
        try:
            self._strip_redundant_map_skill_prompt(event, req)
        except Exception as exc:
            logger.debug("Redundant skill prompt strip skipped: %s", type(exc).__name__)
        if getattr(self.companion_bridge, "host_handles_context_injection", self.companion_bridge.is_connected):
            return
        # Self-heal after PC hot-reload: if a new live PC instance is discovered, rebind asynchronously!
        if (
            not self.companion_bridge.is_connected
            and bool(self.service.config.get("enable_companion_bridge", True))
            and not getattr(self, "_companion_rebind_inflight", False)
            and hasattr(self.companion_bridge, "try_register")
        ):
            live_pc = self.companion_bridge._discover_host()
            alive_check = getattr(self.companion_bridge, "_is_host_api_alive", lambda _a: True)
            if live_pc is not None and alive_check(live_pc):
                self._companion_rebind_inflight = True
                try:
                    rebound = await asyncio.to_thread(self.companion_bridge.try_register)
                    if rebound and self.companion_bridge.is_connected:
                        post_sync = getattr(self, "_post_connect_sync_async", None)
                        if callable(post_sync):
                            asyncio.create_task(post_sync())
                        if getattr(self.companion_bridge, "host_handles_context_injection", True):
                            return
                except Exception as exc:
                    logger.debug("Self-heal companion bridge rebind skipped: %s", type(exc).__name__)
                finally:
                    self._companion_rebind_inflight = False
        try:
            bundle = await asyncio.to_thread(self.service.build_standalone_ambient_context, scope_kind=scope)
            guidance = str(bundle.get("guidance") or "").strip()
            live_block = str(bundle.get("live_block") or "").strip()
            block = str(bundle.get("formatted") or "").strip()
            if not live_block and not block:
                return
            existing_sys = str(getattr(req, "system_prompt", "") or "")
            if (
                "<map_world_live_context>" in existing_sys
                or "<companion_v2_context>" in existing_sys
                or "<companion_scene>" in existing_sys
            ):
                return
            extra_parts = getattr(req, "extra_user_content_parts", None)
            if isinstance(extra_parts, list) and live_block and AstrBotTextPart is not None:
                # Preserve prompt KV-cache prefix: static guidance stays in system_prompt once;
                # dynamic per-turn world state goes into trailing extra_user_content_parts as a temporary TextPart.
                for part in extra_parts:
                    part_text = (
                        str(part.get("text") or "")
                        if isinstance(part, Mapping)
                        else str(getattr(part, "text", "") or "")
                    )
                    if (
                        "<map_world_live_context>" in part_text
                        or "<companion_v2_context>" in part_text
                        or "<companion_scene>" in part_text
                    ):
                        return
                if guidance and guidance not in existing_sys:
                    req.system_prompt = f"{existing_sys}\n\n{guidance}" if existing_sys else guidance
                live_part = AstrBotTextPart(text=live_block)
                mark_temp = getattr(live_part, "mark_as_temp", None)
                if callable(mark_temp):
                    live_part = mark_temp()
                extra_parts.append(live_part)
                return
            req.system_prompt = f"{existing_sys}\n\n{block}" if existing_sys else block
        except Exception as exc:
            logger.debug("Standalone ambient world context injection skipped: %s", type(exc).__name__)

    # ---------------- AstrBot LLM Tools (3 consolidated high-cohesion domain tools)
    @staticmethod
    def _parse_tool_params_json(raw: str) -> tuple[dict[str, Any] | None, str | None]:
        text = str(raw or "").strip()
        if not text:
            return {}, None
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed, None
            if isinstance(parsed, list):
                return {"operations": parsed}, None
            return None, "params_json 必须是 JSON 对象或数组。"
        except Exception as exc:
            return None, f"params_json 解析失败：{exc}"

    @filter.llm_tool(name="map_observe")
    @_with_memory_target
    async def map_observe(
        self,
        event: AstrMessageEvent,
        action: str = "look",
        query: str = "",
        target: str = "auto",
        include_image: bool = False,
        place_id: str = "",
        room_id: str = "",
    ) -> Any:
        """只读观察陪伴地图与室内空间：环顾实景(look)、查周边/路线/天气(check)、查行程(itinerary)或回忆相册(memories|album)。

        Args:
            action(string): look|check|itinerary|memories|album。
            query(string): 可选搜索词或 check 模式（nearby|route|weather|memories|album）。
            target(string): look 目标：auto|room|map|both。
            include_image(boolean): look 是否附带 JPEG 画面（默认 false 以节省视觉 Token 并兼容纯文本模型；需要看画面时传 true）。
            place_id(string): 指定地标 ID（留空当前）。
            room_id(string): 指定房间 ID（留空当前）。
        """
        blocked = self._disabled_tool_message("map_observe")
        if blocked:
            return blocked
        act = str(action or "look").strip().lower()
        if act in ("look", "look_around"):
            return await self.map_look_around(
                event,
                target=target,
                include_image=include_image,
                place_id=place_id,
                room_id=room_id,
            )
        if act == "itinerary":
            scope = self._effective_data_scope(self._resolve_access_scope(event))
            summary = await self.service.build_text_summary(scope=scope)
            out = {
                "world_name": summary.get("world_name", ""),
                "place_name": summary.get("place_name", ""),
                "activity": summary.get("activity", ""),
                "transit": summary.get("transit"),
                "itinerary": summary.get("itinerary") or [],
            }
            return json.dumps(out, ensure_ascii=False, separators=(",", ":"))
        if act in ("memories", "album", "nearby", "route", "weather"):
            return await self.map_check_world(event, query=query, mode=act)
        if act == "check":
            q_raw = str(query or "").strip()
            q_low = q_raw.lower()
            if q_low in ("nearby", "route", "weather", "memories", "album"):
                return await self.map_check_world(event, query="", mode=q_low)
            return await self.map_check_world(event, query=q_raw, mode="nearby")
        return f"不支持的 map_observe 动作：{action}（可选 look | check | itinerary | memories | album）。"

    @filter.llm_tool(name="map_room_studio")
    @_with_memory_target
    async def map_room_studio(
        self,
        event: AstrMessageEvent,
        action: str = "move",
        params_json: str = "{}",
        place_id: str = "",
        room_id: str = "",
        narration: str = "",
        user_approved: bool = False,
    ) -> Any:
        """伙伴出行、室内共创、户型改造、L1-L3共创提案与此刻场景绘图的统一工作室（仅私聊）。

        Args:
            action(string): move|plan_itinerary|cobuild|edit_indoor|design_floorplan|cocreate_draft|generate_scene_art。
            params_json(string): 动作 JSON 参数（move:place_name/room_name/transit_mode；cobuild:operations/style_mode；design_floorplan:mode/rooms/space_id/base_rev；cocreate_draft:sub_action/domain/patch_json/topic/base_rev/title；generate_scene_art:custom_note/prompt_mode/send_to_user）。
            place_id(string): 目标地标 ID（留空当前）。
            room_id(string): 目标房间 ID（留空当前）。
            narration(string): 温馨旁白（可选）。
            user_approved(boolean): 私聊中主人明确要求或同意大改房间时传 true（自动生成可一键撤回快照）；群聊与未授权窗口始终忽略。
        """
        blocked = self._disabled_tool_message("map_room_studio") or self._group_scope_blocked_message(
            event, "map_room_studio"
        )
        if blocked:
            return blocked
        params, err = self._parse_tool_params_json(params_json)
        if err is not None or params is None:
            return err or "params_json 解析失败。"
        act = str(action or "move").strip().lower()
        eff_place_id = str(place_id or params.get("place_id") or "").strip()
        eff_room_id = str(room_id or params.get("room_id") or "").strip()
        eff_narration = str(narration or params.get("narration") or "").strip()
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        raw_approved = user_approved is True or params.get("user_approved") is True
        eff_approved = bool(scope == "private" and raw_approved)

        if act == "move":
            return await self.map_move_to_place(
                event,
                place_name=str(params.get("place_name") or ""),
                place_id=eff_place_id,
                room_id=eff_room_id,
                room_name=str(params.get("room_name") or ""),
                transit_mode=str(params.get("transit_mode") or params.get("mode") or ""),
                activity=str(params.get("activity") or ""),
            )
        if act == "plan_itinerary":
            if "clear_only" in params and type(params["clear_only"]) is not bool:
                return "请明确确认是否清空计划。"
            legs_raw = params.get("legs_json", params.get("legs", "[]"))
            legs_str = legs_raw if isinstance(legs_raw, str) else json.dumps(legs_raw, ensure_ascii=False)
            return await self.map_plan_itinerary(
                event,
                legs_json=legs_str,
                clear_only=params.get("clear_only") is True,
                cancel_target=params if params.get("clear_only") is True or "leg_id" in params else None,
            )
        if act == "cobuild":
            ops_raw = params.get("operations_json", params.get("operations", "[]"))
            ops_str = ops_raw if isinstance(ops_raw, str) else json.dumps(ops_raw, ensure_ascii=False)
            return await self.map_cobuild_room(
                event,
                operations_json=ops_str,
                room_id=eff_room_id,
                place_id=eff_place_id,
                style_mode=str(params.get("style_mode") or ""),
                narration=eff_narration,
                user_approved=eff_approved,
            )
        if act == "edit_indoor":
            sub_action = str(params.get("sub_action") or params.get("op") or params.get("action") or "").strip()
            inner = {k: v for k, v in params.items() if k not in ("sub_action", "op", "action", "space_id", "place_id", "place_name")}
            return await self.map_edit_indoor_layout(
                event,
                action=sub_action,
                params_json=json.dumps(inner, ensure_ascii=False),
                space_id=str(params.get("space_id") or ""),
                place_id=eff_place_id,
                place_name=str(params.get("place_name") or ""),
            )
        if act == "design_floorplan":
            rooms_raw = params.get("rooms_json", params.get("rooms", "[]"))
            rooms_str = rooms_raw if isinstance(rooms_raw, str) else json.dumps(rooms_raw, ensure_ascii=False)
            return await self.map_design_floorplan(
                event,
                space_name=str(params.get("space_name") or params.get("name") or ""),
                mode=str(params.get("mode") or "append"),
                space_id=str(params.get("space_id") or ""),
                world_id=str(params.get("world_id") or ""),
                base_rev=params.get("base_rev"),
                rooms_json=rooms_str,
                description=str(params.get("description") or ""),
                place_id=eff_place_id,
                place_name=str(params.get("place_name") or ""),
            )
        if act == "cocreate_draft":
            sub_action = str(params.get("sub_action") or params.get("action") or "help").strip()
            patch_raw = params.get("patch_json", params.get("patch", "{}"))
            patch_str = patch_raw if isinstance(patch_raw, str) else json.dumps(patch_raw, ensure_ascii=False)
            return await self.map_cocreate_draft(
                event,
                action=sub_action,
                domain=str(params.get("domain") or ""),
                patch_json=patch_str,
                topic=str(params.get("topic") or "overview"),
                base_rev=int(params.get("base_rev") or 0),
                title=str(params.get("title") or ""),
                narration=eff_narration,
                user_approved=False,
            )
        if act == "generate_scene_art":
            return await self.map_generate_scene_art(
                event,
                custom_note=str(params.get("custom_note") or ""),
                prompt_mode=str(params.get("prompt_mode") or "blend_scene"),
                negative_prompt=str(params.get("negative_prompt") or ""),
                pin_to_place=bool(params.get("pin_to_place", True)),
                send_to_user=params.get("send_to_user") is True,
                caption=str(params.get("caption") or ""),
            )
        return (
            f"不支持的 map_room_studio 动作：{action}"
            "（可选 move | plan_itinerary | cobuild | edit_indoor | design_floorplan | cocreate_draft | generate_scene_art）。"
        )

    @filter.llm_tool(name="map_world_edit")
    @_with_memory_target
    async def map_world_edit(
        self,
        event: AstrMessageEvent,
        action: str = "pin_memory",
        params_json: str = "{}",
        place_id: str = "",
        room_id: str = "",
    ) -> str:
        """世界构筑、模板切换、地标路网、共同愿望清单、回忆封存与精绘底图编辑（仅私聊）。

        Args:
            action(string): create_world|apply_template|add_landmark|manage_place_or_route|manage_wishlist|pin_memory|generate_illustrated_map。
            params_json(string): 动作 JSON 参数（pin_memory:kind/title/content/image_ref；add_landmark:name/city/lat/lng/category；apply_template:template_id；create_world:prompt/mode/theme_id；manage_wishlist:sub_action/place_name/note）。
            place_id(string): 目标地标 ID（留空当前）。
            room_id(string): 目标房间 ID（留空当前）。
        """
        blocked = self._disabled_tool_message("map_world_edit") or self._group_scope_blocked_message(
            event, "map_world_edit"
        )
        if blocked:
            return blocked
        params, err = self._parse_tool_params_json(params_json)
        if err is not None or params is None:
            return err or "params_json 解析失败。"
        act = str(action or "pin_memory").strip().lower()
        eff_place_id = str(place_id or params.get("place_id") or "").strip()
        eff_room_id = str(room_id or params.get("room_id") or "").strip()

        if act == "create_world":
            return await self.map_create_world(
                event,
                prompt=str(params.get("prompt") or ""),
                mode=str(params.get("mode") or "auto"),
                theme_id=str(params.get("theme_id") or "muji_paper"),
            )
        if act == "apply_template":
            return await self.map_apply_world_template(
                event,
                template_id=str(params.get("template_id") or ""),
            )
        if act == "add_landmark":
            return await self.map_add_landmark(
                event,
                name=str(params.get("name") or ""),
                city=str(params.get("city") or ""),
                lat=float(params.get("lat") or 0.0),
                lng=float(params.get("lng") or 0.0),
                category=str(params.get("category") or "landmark"),
                description=str(params.get("description") or ""),
            )
        if act == "manage_place_or_route":
            sub_act = str(params.get("sub_action") or params.get("op") or params.get("action") or "update_place").strip()
            inner = {k: v for k, v in params.items() if k not in ("sub_action", "op", "action")}
            if eff_place_id and "place_id" not in inner:
                inner["place_id"] = eff_place_id
            return await self.map_manage_place_or_route(
                event,
                action=sub_act,
                params_json=json.dumps(inner, ensure_ascii=False),
            )
        if act == "manage_wishlist":
            sub_act = str(params.get("sub_action") or params.get("op") or params.get("action") or "add").strip()
            return await self.map_manage_wishlist(
                event,
                action=sub_act,
                place_name=str(params.get("place_name") or params.get("name") or ""),
                place_id=eff_place_id,
                city=str(params.get("city") or ""),
                note=str(params.get("note") or ""),
            )
        if act == "pin_memory":
            return await self.map_pin_memory(
                event,
                kind=str(params.get("kind") or "memory"),
                title=str(params.get("title") or ""),
                content=str(params.get("content") or ""),
                place_id=eff_place_id,
                room_id=eff_room_id,
                image_ref=str(params.get("image_ref") or ""),
                visibility=str(params.get("visibility") or "private_pair"),
            )
        if act == "generate_illustrated_map":
            return await self.map_generate_illustrated_map(
                event,
                target=str(params.get("target") or "indoor"),
                style_hint=str(params.get("style_hint") or ""),
            )
        return (
            f"不支持的 map_world_edit 动作：{action}"
            "（可选 create_world | apply_template | add_landmark | manage_place_or_route | manage_wishlist | pin_memory | generate_illustrated_map）。"
        )

    # ---------------- Internal domain implementations (backed by the 3 tools above)
    async def map_look_around(
        self,
        event: AstrMessageEvent,
        target: str = "auto",
        include_image: bool = False,
        place_id: str = "",
        room_id: str = "",
    ) -> Any:
        """环顾当前房间摆设/灯光/墙地材质、周边地标、天气与可选实时画面快照。

        Args:
            target(string): auto|room|map|both。
            include_image(boolean): 是否附带实时 JPEG 画面（默认 true）。
            place_id(string): 指定地标 ID（留空当前）。
            room_id(string): 指定房间 ID（留空当前）。
        """
        blocked = self._disabled_tool_message("map_look_around")
        if blocked:
            return blocked
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        res = await self.service.look_around(
            target=str(target or "auto").strip().lower(),
            include_image=scope == "private" and include_image is True,
            place_id=str(place_id or "").strip(),
            room_id=str(room_id or "").strip(),
            scope=scope,
        )
        text_payload = json.dumps(res["sight"], ensure_ascii=False, separators=(",", ":"))
        contents: list[Any] = [MCPTextContent(type="text", text=text_payload)]
        jpeg_bytes = res.get("jpeg_bytes")
        if bool(include_image) and isinstance(jpeg_bytes, (bytes, bytearray)) and len(jpeg_bytes) > 0:
            contents.append(
                MCPImageContent(
                    type="image",
                    data=base64.b64encode(bytes(jpeg_bytes)).decode("ascii"),
                    mimeType="image/jpeg",
                )
            )
        return MCPCallToolResult(content=contents)

    async def map_cobuild_room(
        self,
        event: AstrMessageEvent,
        operations_json: str,
        room_id: str = "",
        place_id: str = "",
        style_mode: str = "",
        narration: str = "",
        user_approved: bool = False,
    ) -> str:
        """原子共创室内房间（增移转删家具/墙地材质/灯光/风格，自动防覆盖与审批门控）。

        Args:
            operations_json(string): 操作数组 JSON（place_item|move_item|rotate_item|remove_item|set_lighting|paint_surface）。
            room_id(string): 目标房间 ID（留空当前）。
            place_id(string): 目标地标 ID（留空当前）。
            style_mode(string): 可选屋舍风格（classic|cabin|coastal|french|loft|washitsu）。
            narration(string): 温馨旁白（可选）。
            user_approved(boolean): 用户已明确同意大改时传 true。
        """
        blocked = self._disabled_tool_message("map_cobuild_room") or self._group_scope_blocked_message(
            event, "map_cobuild_room"
        )
        if blocked:
            return blocked
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        res = await self.service.cobuild_indoor_room(
            {
                "operations_json": str(operations_json or "[]"),
                "room_id": str(room_id or "").strip(),
                "place_id": str(place_id or "").strip(),
                "style_mode": str(style_mode or "").strip(),
                "narration": str(narration or "").strip(),
                "user_approved": bool(scope == "private" and user_approved is True),
                "actor": "bot",
                "scope": scope,
            }
        )
        if not res.get("ok"):
            return str(res.get("message") or '房间共创编辑未执行，请先用 map_observe(action="look") 确认最新房间状态。')
        if res.get("pending_proposal"):
            prop = res["pending_proposal"]
            return (
                f"已生成待确认装修提案（proposal_id={prop['proposal_id']}）：{prop.get('summary', '')}。"
                f"用户可在房间面板一键同意或拒绝，不会直接覆盖用户的布置。"
            )
        diff_txt = "；".join(res.get("diff_summary") or []) or "已更新布置"
        return f"已完成房间共创（rev={res.get('layout_rev', 1)}，{res.get('gate', 'applied')}）：{diff_txt}。前端室内平面图已即时同步更新。"

    async def map_pin_memory(
        self,
        event: AstrMessageEvent,
        kind: str = "memory",
        title: str = "",
        content: str = "",
        place_id: str = "",
        room_id: str = "",
        image_ref: str = "",
        visibility: str = "private_pair",
    ) -> str:
        """在当前地点或房间封存回忆胶囊或钉上照片墙图钉。

        Args:
            kind(string): memory|photo_pin。
            title(string): 标题或配文。
            content(string): 回忆正文（memory 必填）。
            place_id(string): 地标 ID（留空当前）。
            room_id(string): 房间 ID（可选）。
            image_ref(string): 图片或场景引用（photo_pin 可选）。
            visibility(string): private_pair|public。
        """
        blocked = self._disabled_tool_message("map_pin_memory") or self._group_scope_blocked_message(
            event, "map_pin_memory"
        )
        if blocked:
            return blocked
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        eff_vis = "public" if scope == "group" else (
            "public" if str(visibility or "").strip().lower() == "public" else "private_pair"
        )
        eff_kind = str(kind or "memory").strip().lower()
        sender_id = ""
        get_sender = getattr(event, "get_sender_id", None)
        if callable(get_sender):
            try:
                sender_id = str(get_sender() or "").strip()
            except Exception:
                sender_id = ""
        group_id = ""
        get_group = getattr(event, "get_group_id", None)
        if callable(get_group):
            try:
                group_id = str(get_group() or "").strip()
            except Exception:
                group_id = ""

        def _pin_memory_sync() -> str:
            rid, world, presence, current_place = self.service.resolve_active_context()
            explicit_pid = str(place_id or "").strip()
            target_place = current_place
            if explicit_pid and explicit_pid != current_place.place_id:
                found_place = self.service.storage.get_place(world.world_id, explicit_pid)
                if found_place is not None:
                    target_place = found_place
            target_place_id = target_place.place_id if target_place is not None else (explicit_pid or current_place.place_id)
            same_place = target_place.place_id == current_place.place_id
            # Only inherit current presence.room_id when pinning to the CURRENT place; never corrupt another place!
            target_room_id = str(room_id or "").strip() or (presence.room_id or "" if same_place else "")
            room_name = ""
            if target_room_id:
                sp = self.service._resolve_indoor_for_place(world.world_id, target_place)
                rm = sp.find_room(target_room_id) if sp else None
                if rm is not None:
                    room_name = rm.name
                elif not same_place:
                    # Explicit room_id does not belong to target_place's indoor space -> avoid cross-place corruption
                    target_room_id = ""

            if eff_kind == "photo_pin":
                caption = str(title or content or f"在{target_place.name}留下的瞬间").strip()[:160]
                res = self.service.pin_photo(
                    {
                        "role_id": rid,
                        "place_id": target_place_id,
                        "caption": caption,
                        "thumb_ref": str(image_ref or "").strip(),
                        "visibility": eff_vis,
                        "scope": scope,
                        **({"user_id": sender_id} if sender_id else {}),
                        **({"group_id": group_id} if group_id else {}),
                    }
                )
                pin = res["pin"]
                return f"已将照片图钉「{pin['caption']}」钉在「{target_place.name}」（pin_id={pin['pin_id']}），照片墙已实时刷新。"

            body_text = str(content or title or "").strip()
            if not body_text:
                return "请提供要封存的回忆内容 content。"
            res = self.service.add_memory(
                {
                    "role_id": rid,
                    "place_id": target_place_id,
                    "room_id": target_room_id,
                    "room_name": room_name,
                    "geo_event_kind": "co_build_milestone" if target_room_id else "footprint",
                    "title": str(title or "").strip(),
                    "content": body_text,
                    "visibility": eff_vis,
                    "scope": scope,
                    **({"user_id": sender_id} if sender_id else {}),
                    **({"group_id": group_id} if group_id else {}),
                }
            )
            mem = res["memory"]
            return f"已封存地点回忆胶囊「{mem['title']}」（memory_id={mem['memory_id']}），已同步写入回忆档案。"

        try:
            return await asyncio.to_thread(_pin_memory_sync)
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"封存地图回忆失败：{exc}"

    async def map_check_world(
        self,
        event: AstrMessageEvent,
        query: str = "",
        mode: str = "nearby",
    ) -> str:
        """零冗余查询当前世界周边地标、到用户城市的距离/路线/预计耗时、当地与用户天气，或此地回忆与相册。

        Args:
            query(string): 可选搜索关键词（如地标名、目的地名），留空返回当前概览。
            mode(string): 查询模式，可选 nearby（周边地标）、route（路线与距离）、weather（天气与时差）、memories（回忆胶囊）、album（旅途相册与照片墙）。
        """
        blocked = self._disabled_tool_message("map_check_world")
        if blocked:
            return blocked
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        res = await self.service.check_world(
            query=str(query or "").strip(),
            mode=str(mode or "nearby").strip().lower(),
            scope=scope,
        )
        return json.dumps(res, ensure_ascii=False, separators=(",", ":"))

    async def map_apply_world_template(self, event: AstrMessageEvent, template_id: str) -> str:
        """切换陪伴地图的世界模板（7 套零成本通用模板：现代暖光公寓、都市复式 Loft、江南古风雅院、青春校园与街区、海滨度假小屋、奇幻星象塔楼、移动陆行舰 · 大陆巡航）。

        Args:
            template_id(string): 模板标识，可选值：modern_apartment、urban_loft、jiangnan_courtyard、campus_town、coastal_cottage、fantasy_tower、mobile_ark。
        """
        blocked = self._disabled_tool_message("map_apply_world_template") or self._group_scope_blocked_message(
            event, "map_apply_world_template"
        )
        if blocked:
            return blocked
        try:
            res = await self.service.apply_world_template({"template_id": template_id, "mode": "new_profile", "move_character": True})
        except (ValueError, KeyError, RuntimeError, FileNotFoundError) as exc:
            return f"应用世界模板失败：{exc}"
        world = res["world"]
        return (
            f"已将陪伴地图切换至模板「{world['name']}」（共 {res['places_created']} 处地标、"
            f"{res['rooms_created']} 间室内房间），前端地图与室内平面图已即时刷新。"
        )

    async def map_edit_indoor_layout(
        self,
        event: AstrMessageEvent,
        action: str,
        params_json: str = "{}",
        space_id: str = "",
        place_id: str = "",
        place_name: str = "",
    ) -> str:
        """对当前所在地点或指定地标的室内空间执行精细户型与软装改造（若目标地标尚无平面图将自动展开原型后再改造；支持增删改房间、增删重排楼层、跨楼层移动房间、更换 6 种地板材质、摆放或调整 41 种可旋转家具、开启移动基地）。

        Args:
            action(string): 操作类型，可选值：add_room、update_room、delete_room、add_floor、rename_floor、delete_floor、reorder_floors、move_room_floor、set_room_flooring、update_room_furniture、set_mobile_base。
            params_json(string): JSON 字符串参数，例如 {"name":"静谧琴房","kind":"music","floor_id":"F2","flooring":"herringbone"} 或 {"room_id":"study_room","x":44,"y":52,"w":240,"h":168} 或 {"floor_id":"F2","label":"二层·星空阁楼"}。
            space_id(string): 目标室内空间 ID，留空则结合 place_id/place_name 或伙伴当前所在地点解析。
            place_id(string): 目标地标 ID（可选，留空默认伙伴当前所在地点，例如咖啡馆、音乐厅或公寓）。
            place_name(string): 目标地标名称（可选，未传 place_id 时按名称模糊匹配，尚无平面图时自动展开）。
        """
        blocked = self._disabled_tool_message("map_edit_indoor_layout") or self._group_scope_blocked_message(
            event, "map_edit_indoor_layout"
        )
        if blocked:
            return blocked
        extra: dict[str, Any] = {}
        raw_params = str(params_json or "").strip()
        if raw_params:
            try:
                parsed = json.loads(raw_params)
                if isinstance(parsed, dict):
                    extra = parsed
            except Exception as exc:
                return f"参数 params_json 解析失败，请提供合法 JSON 对象：{exc}"
        payload: dict[str, Any] = {**extra, "action": str(action or "").strip().lower()}
        if space_id and str(space_id).strip():
            payload["space_id"] = str(space_id).strip()
        if place_id and str(place_id).strip():
            payload["place_id"] = str(place_id).strip()
        if place_name and str(place_name).strip():
            payload["place_name"] = str(place_name).strip()
        try:
            res = await self.service.update_indoor_space(payload, _tool=True)
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"室内户型改造失败：{exc}"
        if res.get("preview_only"):
            return res["message"]
        sp = res.get("indoor_space") or {}
        floors = sp.get("floors") or []
        rooms = sp.get("rooms") or []
        return (
            f"已完成「{sp.get('name', '室内空间')}」户型改造（action={payload['action']}），"
            f"当前共 {len(floors)} 个楼层、{len(rooms)} 间房间，前端室内平面图已即时同步。"
        )

    async def map_design_floorplan(
        self,
        event: AstrMessageEvent,
        space_name: str,
        rooms_json: str,
        description: str = "",
        place_id: str = "",
        place_name: str = "",
        mode: str = "append",
        space_id: str = "",
        world_id: str = "",
        base_rev: int | None = None,
    ) -> str:
        """为伙伴当前所在地点或指定地标设计/改建室内户型与房间布局（如公寓、咖啡馆、音乐厅、书店或酒店套房），自动排版不重叠并生成模块化家具。

        Args:
            mode(string): append 新增，update 按 room_id 修改，rebuild 重建。已有户型须在房间面板批准。
            space_id(string): 已选户型编号。
            world_id(string): 已选世界编号。
            base_rev(integer): 已选户型版本。
            space_name(string): 室内空间名称，例如「京都木屋一户建」或「街角咖啡馆 · 靠窗雅座」。
            rooms_json(string): 房间列表配置字符串，每项包含 name、kind、icon、furniture（支持全部 41 种规范家具，如 sofa/bed/desk/bookshelf/dining_table/kitchen_counter/armchair/plant/rug/piano/easel/tea_table/alchemy_desk/telescope/lamp/window/coffee_bar/round_table/stage/display_shelf/bench/coat_rack/arched_window/bar_counter/bar_stool/cafe_table/cake_stand/curtains/espresso_machine/floor_lamp/flower_vase/hot_drink/menu_chalkboard/mirror/monstera/pastry_case/pendant_lamp/photo_frame/potted_plant/velvet_banquette/wall_clock）及可选 bounds 与 doorways。
            description(string): 空间副标题或氛围描述，可选。
            place_id(string): 目标地标 ID（可选，留空默认作用于伙伴当前所在地点，绝不误覆盖居家公寓）。
            place_name(string): 目标地标名称（可选，未传 place_id 时按名称匹配对应地标）。
        """
        blocked = self._disabled_tool_message("map_design_floorplan") or self._group_scope_blocked_message(
            event, "map_design_floorplan"
        )
        if blocked:
            return blocked
        try:
            res = await self.service.design_indoor_floorplan(
                space_name=space_name,
                rooms_spec=rooms_json,
                mode=mode,
                space_id=space_id,
                world_id=world_id,
                base_rev=base_rev,
                description=description,
                place_id=str(place_id or "").strip() or None,
                place_name=str(place_name or "").strip() or None,
                designed_by="character",
            )
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"设计室内平面图失败：{exc}"
        if res.get("preview_only"):
            return res["message"]
        return (
            f"已完成「{res['indoor_space']['name']}」室内平面图设计，共包含 {res['room_count']} 个房间，"
            f"已绑定至地标「{res['place_name']}」并同步展示在室内平面图页面。"
        )

    async def map_add_landmark(
        self,
        event: AstrMessageEvent,
        name: str,
        city: str = "",
        lat: float = 0.0,
        lng: float = 0.0,
        category: str = "landmark",
        description: str = "",
    ) -> str:
        """在当前陪伴地图世界中新增一处地标并自动连接通行路线。

        Args:
            name(string): 新地标名称，例如「街角旧书店」或「海湾观星台」。
            city(string): 所在城市或片区名称，留空则沿用当前城市。
            lat(number): 地标纬度，可选（留 0 则自动落在当前地点附近）。
            lng(number): 地标经度，可选（留 0 则自动落在当前地点附近）。
            category(string): 地标类型，如 home、cafe、bookstore、park、studio、library、teahouse、landmark。
            description(string): 地标简介与氛围说明，可选。
        """
        blocked = self._disabled_tool_message("map_add_landmark") or self._group_scope_blocked_message(
            event, "map_add_landmark"
        )
        if blocked:
            return blocked
        try:
            res = await self.service.add_landmark(
                name=name,
                city=city,
                lat=lat,
                lng=lng,
                category=category,
                description=description,
            )
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"新增地标失败：{exc}"
        p = res["place"]
        return f"已在当前世界新增地标「{p['name']}」（{p['city']} · {p['kind']}），并已自动规划通行路线。"

    async def map_generate_illustrated_map(
        self,
        event: AstrMessageEvent,
        target: str = "indoor",
        style_hint: str = "",
    ) -> str:
        """调用已配置的生图服务为当前室内平面图或手绘矢量地图绘制 AI 精绘底图并永久缓存在本地磁盘。

        Args:
            target(string): 绘制目标，indoor 表示室内俯视户型底图，vector 表示手绘风格地图底图。
            style_hint(string): 画风提示词（如「温暖水彩手绘」「吉卜力清新风」「江南水墨工笔」），可选。
        """
        blocked = self._disabled_tool_message("map_generate_illustrated_map") or self._group_scope_blocked_message(
            event, "map_generate_illustrated_map"
        )
        if blocked:
            return blocked
        tgt = (target or "indoor").strip().lower()
        if tgt == "vector":
            res = await self.scene_art_bridge.generate_illustrated_vector_map(style_hint=style_hint)
        else:
            res = await self.scene_art_bridge.generate_illustrated_floorplan(style_hint=style_hint)
        if not res.get("ok"):
            return str(res.get("message") or "当前暂未检测到已启用的生图后端，请先配置生图服务或使用矢量手绘模式。")
        return str(res.get("message") or "已生成并切换为 AI 精绘底图。")

    async def map_create_world(
        self,
        event: AstrMessageEvent,
        prompt: str,
        mode: str = "auto",
        theme_id: str = "muji_paper",
    ) -> str:
        """按自然语言描述从零创建一座全新的真实城市世界或手绘架空世界（含地标、路网与居所）。

        Args:
            prompt(string): 世界风貌与核心地标的自然语言描述，例如「建一座松林环绕的雾海时钟小镇，含钟楼工坊、烘焙店和观景台」。
            mode(string): 地图模式，可选 auto、real（真实地球）、custom（手绘架空）。
            theme_id(string): 视觉主题，可选 muji_paper、courtyard_sage、dusk_amber、classical_copper、starlight_blueprint。
        """
        blocked = self._disabled_tool_message("map_create_world") or self._group_scope_blocked_message(
            event, "map_create_world"
        )
        if blocked:
            return blocked
        try:
            res = await self.service.build_world_from_prompt(
                {"prompt": str(prompt or "").strip(), "mode": mode, "theme_id": theme_id}
            )
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"创建新世界失败：{exc}"
        world = res.get("world") or {}
        return str(
            res.get("summary")
            or f"已根据描述创建并进入新世界「{world.get('name', '新世界')}」（模式：{world.get('mode', mode)}）。"
        )

    async def map_plan_itinerary(
        self,
        event: AstrMessageEvent,
        legs_json: str = "[]",
        clear_only: bool = False,
        cancel_target: Mapping[str, Any] | None = None,
    ) -> str:
        """为伙伴规划多站自主日程与出行计划（到点自动调用真实通勤前往，零瞬移）；留空 legs_json 将按天气与时间自动规划今天 2~4 站行程。

        Args:
            legs_json(string): 行程数组 JSON，每项支持 place_id 或 place_name、room_id、transit_mode、depart_at 或 depart_in_minutes、dwell_minutes、title、detail；留空自动规划今日行程。
            clear_only(boolean): 设为 true 时清空当前所有待执行的计划行程。
        """
        blocked = self._disabled_tool_message("map_plan_itinerary") or self._group_scope_blocked_message(
            event, "map_plan_itinerary"
        )
        if blocked:
            return blocked
        try:
            if clear_only is True or cancel_target is not None:
                target = dict(cancel_target or {})
                if legs_json.strip() not in ("", "[]") or (clear_only and "leg_id" in target):
                    return "不能同时提交新计划和取消操作，请先确认范围。"
                target["action"] = "all" if clear_only else "single"
                if clear_only and not target.get("plan_revision"):
                    return "请先在行程页核对待取消的全部站点和计划版本。"
                res = await asyncio.to_thread(self.service.cancel_itinerary, target)
                return f"已取消 {res.get('cancelled', 0)} 站行程。"
            automatic = legs_json.strip() in ("", "[]")
            res = await self.service.plan_itinerary({} if automatic else {"legs": legs_json, "source": "llm_tool"})
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"行程规划失败：{exc}"
        legs = res.get("created_legs") if res.get("planned") else []
        if res.get("reason") == "already_planned":
            return "已有行程仍保留。请在行程页核对后再规划。"
        if not legs:
            return "当前时段暂未安排新的外出行程（如正值深夜休息或世界地标不足）。"
        summary = " → ".join(f"{l.get('place_name', l.get('place_id'))}({l.get('transit_mode', 'walk')})" for l in legs)
        return f"已为伙伴排好共 {len(legs)} 站自主行程：{summary}。到点后将自动发起真实通勤。"

    async def map_move_to_place(
        self,
        event: AstrMessageEvent,
        place_name: str = "",
        place_id: str = "",
        room_id: str = "",
        room_name: str = "",
        transit_mode: str = "",
        activity: str = "",
    ) -> str:
        """前往指定地标（真实通勤）或步入当前居所的室内房间。

        Args:
            place_name(string): 目的地标名。
            place_id(string): 目的地标 ID。
            room_id(string): 目标房间 ID。
            room_name(string): 目标房间名。
            transit_mode(string): walk|bike|transit|drive|train|flight。
            activity(string): 出行或室内活动文案。
        """
        blocked = self._disabled_tool_message("map_move_to_place") or self._group_scope_blocked_message(
            event, "map_move_to_place"
        )
        if blocked:
            return blocked
        def _resolve_move_target_sync():
            r_id, w, _, cur_pl = self.service.resolve_active_context(auto_advance_commute=False)
            destination = self.service._resolve_place_by_id_or_name(
                w.world_id, place_id=place_id, place_name=place_name, fallback=cur_pl
            )
            return r_id, w, cur_pl, destination

        try:
            rid, world, current_place, target = await asyncio.to_thread(_resolve_move_target_sync)
        except ValueError as exc:
            return str(exc)

        if target is not None and target.place_id != current_place.place_id:
            resolved_target_room_id = str(room_id or "").strip()
            if not resolved_target_room_id and room_name and room_name.strip():
                dest_indoor = await asyncio.to_thread(
                    self.service._resolve_indoor_for_place, world.world_id, target
                )
                if dest_indoor and dest_indoor.rooms:
                    rlow = room_name.strip().lower()
                    dest_rm = next((rm for rm in dest_indoor.rooms if rm.name.strip().lower() == rlow), None) or next(
                        (rm for rm in dest_indoor.rooms if rlow in rm.name.strip().lower()), None
                    )
                    if dest_rm is not None:
                        resolved_target_room_id = dest_rm.room_id
            try:
                res = await self.service.start_travel(
                    {
                        "role_id": rid,
                        "world_id": world.world_id,
                        "to_place_id": target.place_id,
                        "mode": transit_mode,
                        "activity": activity or f"正前往{target.name}",
                        "target_room_id": resolved_target_room_id,
                    }
                )
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"启程前往「{target.name}」失败：{exc}"
            snap = res.get("scene_snapshot") or {}
            return f"已出发前往「{target.name}」：{snap.get('status_line') or '真实通勤已启动。'}"

        # Same place or room-only request -> step into indoor room
        indoor = await asyncio.to_thread(
            self.service._resolve_indoor_for_place, world.world_id, target or current_place
        )
        desired_room = None
        if indoor and indoor.rooms:
            if room_id and room_id.strip():
                desired_room = next((rm for rm in indoor.rooms if rm.room_id == room_id.strip()), None)
            if not room_id and room_name and room_name.strip():
                rlow = room_name.strip().lower()
                desired_room = next((rm for rm in indoor.rooms if rm.name.strip().lower() == rlow), None) or next(
                    (rm for rm in indoor.rooms if rlow in rm.name.strip().lower()), None
                )
        if desired_room is not None:
            try:
                await self.service.presence_action(
                    {
                        "role_id": rid,
                        "world_id": world.world_id,
                        "action": "enter_room",
                        "room_id": desired_room.room_id,
                        **({"activity": activity} if activity else {}),
                    }
                )
            except (ValueError, KeyError, RuntimeError) as exc:
                return f"步入「{desired_room.name}」失败：{exc}"
            return f"已自然步入「{desired_room.name}」（{(target or current_place).name}）。"
        if target is not None:
            return f"伙伴目前已经在「{target.name}」了。"
        return '未能匹配到当前世界的地标或室内房间，请确认名称或先使用 map_world_edit(action="add_landmark") 新增地标。'

    async def map_manage_place_or_route(
        self,
        event: AstrMessageEvent,
        action: str,
        params_json: str = "{}",
    ) -> str:
        """编辑或删除当前世界的已有地标，或在两处地标之间建立/修改交通路线。

        Args:
            action(string): 操作类型，可选 update_place、delete_place、upsert_edge。
            params_json(string): JSON 参数对象，例如 {"from_place_id":"p1","to_place_id":"p2","mode":"bike","duration_min":12,"label":"河畔骑行道"} 或 {"place_id":"p2","name":"深夜茶室","kind":"teahouse"}。
        """
        blocked = self._disabled_tool_message("map_manage_place_or_route") or self._group_scope_blocked_message(
            event, "map_manage_place_or_route"
        )
        if blocked:
            return blocked
        try:
            params = json.loads(params_json) if str(params_json or "").strip() else {}
            if not isinstance(params, dict):
                return "params_json 必须是 JSON 对象。"
        except Exception as exc:
            return f"params_json 解析失败：{exc}"
        act = str(action or "").strip().lower()
        try:
            if act == "delete_place":
                res = await asyncio.to_thread(self.service.delete_place, params)
                return f"已删除地标 {res.get('place_id')}。" if res.get("deleted") else "未找到可删除的目标地标。"
            if act == "upsert_edge":
                res = await asyncio.to_thread(self.service.upsert_edge, params)
                edge = res.get("edge") or {}
                return (
                    f"已连通路线 {edge.get('from_place_id')} ↔ {edge.get('to_place_id')}"
                    f"（{edge.get('mode', 'walk')}，约 {edge.get('duration_min', 10)} 分钟）。"
                )
            if act in ("update_place", "upsert_place"):
                res = await asyncio.to_thread(self.service.upsert_place, params)
                p = res.get("place") or {}
                return f"已更新地标「{p.get('name', '')}」（{p.get('kind', 'landmark')}）。"
        except (ValueError, KeyError, RuntimeError) as exc:
            return f"执行地标/路线操作失败：{exc}"
        return f"不支持的操作类型：{action}（可选 update_place / delete_place / upsert_edge）。"

    async def map_generate_scene_art(
        self,
        event: AstrMessageEvent,
        custom_note: str = "",
        prompt_mode: str = "blend_scene",
        negative_prompt: str = "",
        pin_to_place: bool = True,
        send_to_user: bool = False,
        caption: str = "",
    ) -> str:
        """为伙伴当前所在地点、天气与心境即时绘制「此刻场景」插画，默认自动钉入地点照片钉，并可按需发送给用户。

        Args:
            custom_note(string): 额外画面愿望或氛围补充（可选），例如「雨夜窗边捧着热茶看远处的霓虹」。
            prompt_mode(string): 重绘模式，可选 blend_scene（智能融合）、custom_priority（指令优先）。
            negative_prompt(string): 负向提示词 UC（可选）。
            pin_to_place(boolean): 是否自动钉入地点照片钉（默认 true）。
            send_to_user(boolean): 是否将本次拍摄的场景留影通过陪伴主插件的发图与审核通道发送给用户（默认 false）。
            caption(string): 可选的照片说明/附言（留空时自动生成准确的地点/通勤实景说明）。
        """
        group_guard = getattr(self, "_group_scope_blocked_message", None)
        blocked = self._disabled_tool_message("map_generate_scene_art") or (
            group_guard(event, "map_generate_scene_art") if callable(group_guard) else None
        )
        if blocked:
            return blocked
        eff_scope = self._detect_event_scope(event)
        rid, world, presence, place = await asyncio.to_thread(self.service.resolve_active_context)
        res = await self.scene_art_bridge.generate_scene_art(
            role_id=rid,
            place_id=place.place_id,
            selected_place=False,
            force=True,
            pin_to_place=bool(pin_to_place),
            custom_note=custom_note,
            caption=caption,
            prompt_mode=prompt_mode,
            negative_prompt=negative_prompt,
            scope_kind=eff_scope,
        )
        if not res.get("ok"):
            return str(res.get("message") or "当前暂未检测到可用的生图后端，请先在设置中配置生图通道。")

        base_msg = str(res.get("message") or f"已为「{place.name}」绘制完成新的此刻场景插画并收入旅途手账。")
        if send_to_user is True:
            art_info = res.get("scene_art") if isinstance(res.get("scene_art"), Mapping) else {}
            pin_info = res.get("pin") if isinstance(res.get("pin"), Mapping) else {}
            art_key = str(res.get("art_key") or art_info.get("art_key") or art_info.get("cache_key") or "")
            image_path = str(art_info.get("file_path") or "")
            if not image_path and art_key:
                def _find_scene_art_path(base_dir: Path, key: str) -> str:
                    for ext in ("png", "jpg", "jpeg", "webp"):
                        cand_p = base_dir / f"{key}.{ext}"
                        if cand_p.is_file():
                            return str(cand_p)
                    return ""

                image_path = await asyncio.to_thread(
                    _find_scene_art_path, self.scene_art_bridge.scene_art_dir, art_key
                )
            sender_id = ""
            get_sender = getattr(event, "get_sender_id", None)
            if callable(get_sender):
                try:
                    sender_id = str(get_sender() or "").strip()
                except Exception:
                    sender_id = ""
            group_id = ""
            get_group = getattr(event, "get_group_id", None)
            if callable(get_group):
                try:
                    group_id = str(get_group() or "").strip()
                except Exception:
                    group_id = ""
            delivery_res = await self.companion_bridge.deliver_world_photo_to_user(
                {
                    "role_id": rid,
                    "world_id": world.world_id,
                    "user_id": sender_id,
                    "group_id": group_id,
                    "scope_kind": eff_scope,
                    "place_id": place.place_id,
                    "place_name": place.name,
                    "art_key": art_key,
                    "pin_id": str(pin_info.get("pin_id") or ""),
                    "image_path": image_path,
                    "caption": str(caption or pin_info.get("caption") or "").strip(),
                    "event": event,
                }
            )
            if delivery_res.get("delivered"):
                return f"{base_msg} 已通过陪伴发图通道发送给用户。"
            if delivery_res.get("blocked"):
                return f"{base_msg}（发图审核门控已拦截，仅保留在地点照片钉与手账中。）"
            return f"{base_msg}（已保存在地点照片钉与手账中，当前未能直发聊天：{delivery_res.get('reason') or '未连接发图通道'}。）"
        return base_msg

    async def map_manage_wishlist(
        self,
        event: AstrMessageEvent,
        action: str = "add",
        place_name: str = "",
        place_id: str = "",
        city: str = "",
        note: str = "",
    ) -> str:
        """管理私聊专属的共同愿望清单地标（添加「想去」、完成「已打卡」、移出或查看列表）。

        Args:
            action(string): 操作类型，可选 add（加入想去）、checkin（标记已打卡）、remove（移出清单）、list（查看愿望清单）。
            place_name(string): 地标名称（如「京都清水寺」「海边旧书店」）。
            place_id(string): 已有地标 ID（可选，优先按 ID 精确匹配）。
            city(string): 所属城市名（可选，新增未收录愿望地标时补充）。
            note(string): 愿望附注或打卡心愿（可选，最多 240 字）。
        """
        blocked = self._disabled_tool_message("map_manage_wishlist")
        if blocked:
            return blocked
        scope_blocked = self._group_scope_blocked_message(event, "map_manage_wishlist")
        if scope_blocked:
            return scope_blocked
        eff_scope = self._detect_event_scope(event)
        res = await asyncio.to_thread(
            self.service.manage_wishlist,
            {
                "action": action,
                "name": place_name,
                "place_id": place_id,
                "city": city,
                "note": note,
                "added_by": "role",
                "scope": eff_scope,
            },
        )
        if res.get("refused") or not res.get("ok"):
            return str(res.get("message") or "无法更新愿望清单。")
        if res.get("action") == "list":
            items = res.get("items") or []
            if not items:
                return "共同愿望清单目前还是空的，可以把想一起去的地方记下来。"
            lines = [
                f"- {'[已打卡]' if item.get('status') == 'visited' else '[想去]'} {item.get('name', '')}"
                + (f"（{item['city']}）" if item.get("city") else "")
                + (f"：{item['note']}" if item.get("note") else "")
                for item in items[:15]
            ]
            return f"共同愿望清单（共 {len(items)} 处，想去 {res.get('want_count', 0)} · 已打卡 {res.get('visited_count', 0)}）：\n" + "\n".join(lines)
        return str(res.get("message") or "已更新共同愿望清单。")

    async def map_cocreate_draft(
        self,
        event: AstrMessageEvent,
        action: str = "help",
        domain: str = "",
        patch_json: str = "{}",
        topic: str = "overview",
        base_rev: int = 0,
        title: str = "",
        narration: str = "",
        user_approved: bool = False,
    ) -> Any:
        """统一共创入口：查配方(help)、提交便签/主题/氛围/小组件/小机关/造景提案与回滚。

        Args:
            action(string): help|state|propose|rollback|list_proposals|export_blueprint|import_blueprint|world_studio。
            domain(string): sticky_note|story_route|theme|atmosphere|widget|rule|bundle|world_studio子域。
            patch_json(string): JSON补丁（不熟格式先调 action=help 传 topic）。
            topic(string): help专题名（theme|atmosphere|widget|rule|sticky|story|world|itinerary）。
            base_rev(number): 乐观锁版本号（0忽略）。
            title(string): 提案标题。
            narration(string): 共创说明。
            user_approved(boolean): 保留兼容字段（始终按安全策略生成待用户前端确认的提案，不可由模型自签跳过确认）。
        """
        blocked = self._disabled_tool_message("map_cocreate_draft") or self._group_scope_blocked_message(
            event, "map_cocreate_draft"
        )
        if blocked:
            return blocked
        scope = self._effective_data_scope(self._resolve_access_scope(event))
        params: dict[str, Any] = {
            "action": action,
            "domain": domain,
            "patch_json": patch_json,
            "topic": topic,
            "title": title,
            "narration": narration,
            "user_approved": False,
        }
        if int(base_rev or 0) > 0:
            params["base_rev"] = int(base_rev)
        try:
            res = await self.service.execute_cocreate_action(
                params,
                actor="bot",
                scope=scope,
                scene_art_bridge=self.scene_art_bridge,
            )
        except ValueError as exc:
            return f"共创参数校验未通过：{exc}"
        if not res.get("ok", True):
            return str(res.get("message") or "共创操作未能执行。")
        if res.get("guide"):
            return str(res["guide"])
        if res.get("proposal"):
            return self._build_proposal_tool_response(event, res)
        if res.get("message"):
            return str(res["message"])
        return json.dumps(res, ensure_ascii=False, separators=(",", ":"))


async def _run_standalone_cli(host: str, port: int, offline: bool, data_dir: str | None = None) -> None:
    resolved_data_dir = standalone_data_dir(_PLUGIN_ROOT, data_dir)
    service = MapCompanionService(
        plugin_root=_PLUGIN_ROOT,
        data_dir=resolved_data_dir,
        config={"standalone_host": host, "standalone_port": port},
        offline_weather_only=offline,
    )
    tunnel = QuickTunnelManager(enabled=False)
    service.attach_hooks(tunnel_status_fn=tunnel.status)
    server = MapWebServer(service, host=host, port=port, tunnel_manager=tunnel)
    await service.start_background_loop(interval_seconds=5.0)
    bound_port = await server.start()
    sys.stdout.write(f"MapCompanion standalone server running at http://{host}:{bound_port} (Ctrl+C to stop)\n")
    sys.stdout.flush()
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await service.stop_background_loop()
        await server.stop()
        service.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run astrbot_plugin_map_companion standalone dev server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_STANDALONE_PORT,
        help=f"Preferred port (default: {DEFAULT_STANDALONE_PORT})",
    )
    parser.add_argument("--offline", action="store_true", help="Force deterministic offline weather")
    parser.add_argument("--data-dir", default="", help="Optional isolated data directory")
    args = parser.parse_args()
    asyncio.run(_run_standalone_cli(args.host, args.port, args.offline, args.data_dir or None))
