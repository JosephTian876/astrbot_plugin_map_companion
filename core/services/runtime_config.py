"""Runtime config domain: public config, settings, UI prefs/themes, avatars, skill tools, offline & health.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .. import diagnostics
from .. import proxy_config
from ..fog_of_war import normalize_world_familiarity
from ..config_defaults import (
    DEFAULT_TILE_CACHE_MAX_MB,
    DEFAULT_UI_THEME,
    DEFAULT_USER_HOME_LAT,
    DEFAULT_USER_HOME_LNG,
    VALID_AUTONOMOUS_PHOTO_SHARE_MODES,
    normalize_auto_photo_on_arrival,
    normalize_autonomous_photo_cooldown_minutes,
    normalize_autonomous_photo_daily_limit,
    normalize_autonomous_photo_share_mode,
    resolve_standalone_port,
)
from ..proxy_config import (
    get_configured_proxy,
    normalize_bypass_domains,
    test_proxy_connectivity,
    validate_proxy_url,
    validate_public_http_url,
)
from ..weather_service import normalize_weather_sync_mode
from ..world_models import AUTO_FOLLOW_COTTAGE_THEME, DEFAULT_ROLE_ID, DEFAULT_ROLE_NAME, normalize_ui_theme
from ..performance_tuner import (
    DEFAULT_PROFILE,
    DEFAULT_RENDER_TIER,
    TUNING_SETTING_KEY,
    apply_server_tuning_hot,
    normalize_tuning_config,
    resolve_performance_plan,
    validate_tuning_update,
)
from .common import (
    DEFAULT_UNSET_CITY_LABEL,
    VALID_MAP_LAYER_MODES,
    normalize_map_layer_mode,
    normalize_render_tier,
    normalize_route_line_mode,
    normalize_scene_auto_cooldown,
    normalize_scene_auto_daily_limit,
    MAP_SKILL_TOOLS,
    MAP_SKILL_TOOL_NAMES,
    BASIC_SKILL_TOOL_NAMES,
    CHAT_FIRST_SKILL_TOOL_NAMES,
    COMPANION_CORE_TOOL_NAMES,
    DEFAULT_COMPANION_DISABLED_TOOLS,
    LEGACY_LLM_TOOL_TO_DOMAIN,
    UPDATABLE_SETTING_KEYS,
    disabled_actions,
    persisted_tool_restrictions,
    normalize_disabled_llm_tools,
    resolve_canonical_llm_tool_name,
)
from .state_snapshot import StateSnapshotMixin
from .role_scope import role_scoped


class RuntimeConfigService(StateSnapshotMixin):
    """Runtime config domain: public config, settings, UI prefs/themes, avatars, skill tools, offline & health."""

    @staticmethod
    def _mask_secret(raw: Any) -> str:
        """Return a non-reversible masked hint (e.g. ``sk-••••1234``) or empty string."""
        s = str(raw or "").strip()
        if not s:
            return ""
        if len(s) < 4:
            return "••••"
        if len(s) < 8:
            return f"••••{s[-2:]}"
        tail = s[-4:]
        for prefix in ("sk-proj-", "sk-ant-", "sk-or-", "sk-", "nap_", "AIza", "ghp_", "key-"):
            if s.startswith(prefix) and len(s) >= len(prefix) + 4:
                return f"{prefix}••••{tail}"
        return f"••••{tail}"

    @staticmethod
    def _normalize_secret_input(raw: Any) -> str:
        """Trim surrounding whitespace and accidental leading ``Bearer `` from pasted API keys."""
        s = str(raw or "").strip()
        if s.lower().startswith("bearer "):
            s = s[7:].strip()
        return s

    @staticmethod
    def _normalize_companion_image_route(value: Any, *, strict: bool = False) -> str:
        """Normalize optional companion image route ('' = follow global queue, or nai/comfyui/sd_webui/online:<id>)."""
        if value is None:
            return ""
        if strict and not isinstance(value, str):
            raise ValueError("陪伴生图路线偏好必须为字符串。")
        raw = str(value or "").strip()
        if not raw:
            return ""
        if len(raw) > 120 or any(ch in raw for ch in ("\x00", "\r", "\n")):
            if strict:
                raise ValueError("陪伴生图路线偏好格式无效。")
            return ""
        low = raw.lower()
        if low in ("auto", "default", "global", "follow_global"):
            return ""
        if low in ("nai", "comfyui", "sd_webui"):
            return low
        if low.startswith("online:"):
            ep_id = raw[7:].strip()
            if not ep_id:
                if strict:
                    raise ValueError("在线生图路线缺少端点标识。")
                return ""
            return f"online:{ep_id}"
        if strict:
            import re as _re
            if not _re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", raw):
                raise ValueError("陪伴生图路线偏好包含不支持的字符。")
        return raw

    def _resolve_effective_ui_theme(self, configured_override: str | None = None) -> tuple[str, str]:
        """Resolve UI theme inheriting Cottage's active theme when ``auto_follow_cottage`` is active."""
        raw_cfg = self.config.get("ui_theme", DEFAULT_UI_THEME) if configured_override is None else configured_override
        configured = normalize_ui_theme(raw_cfg, default=DEFAULT_UI_THEME)
        cottage_theme = ""
        try:
            snap = self._get_companion_snapshot_safe()
            raw_ct = str((snap or {}).get("ui_theme") or "").strip()
            if raw_ct:
                norm_ct = normalize_ui_theme(raw_ct, default="")
                if norm_ct and norm_ct != AUTO_FOLLOW_COTTAGE_THEME:
                    cottage_theme = norm_ct
        except Exception:
            cottage_theme = ""
        if configured == AUTO_FOLLOW_COTTAGE_THEME:
            return (cottage_theme or "dawn"), cottage_theme
        return configured, cottage_theme

    def _public_config(self, *, scope: str = "private") -> dict[str, Any]:
        is_group = str(scope or "private").strip().lower() == "group"
        configured_proxy = get_configured_proxy(self.config)
        proxy_url = "" if is_group or "@" in configured_proxy else configured_proxy
        bypass_domains = (
            []
            if is_group
            else normalize_bypass_domains(
                self.config.get("proxy_bypass_domains"),
                fallback_default=False,
            )
        )
        raw_theme, cottage_theme = self._resolve_effective_ui_theme()
        profile = self._connected_role_profile()
        return {
            "enabled": bool(self.config.get("enabled", True)),
            "settings_revision": int(self.storage.get_setting("settings_revision", 0)) if not is_group else 0,
            "default_preset": str(self.config.get("default_preset", "modern_apartment")),
            "default_role_id": str(self.config.get("default_role_id", DEFAULT_ROLE_ID)),
            "default_role_name": (
                profile["role_name"]
                if profile["connected"]
                and str(self.config.get("default_role_name") or DEFAULT_ROLE_NAME) == DEFAULT_ROLE_NAME
                else str(self.config.get("default_role_name", DEFAULT_ROLE_NAME))
            ),
            "map_engine_tier": str(self.config.get("map_engine_tier", "auto")),
            "offline_auto_fallback": self.offline_packs.offline_auto_fallback,
            "default_map_style": (
                str(self.config.get("default_map_style") or "3d_buildings").strip().lower()
                if str(self.config.get("default_map_style") or "3d_buildings").strip().lower()
                in ("3d_buildings", "satellite", "night", "vector")
                else "3d_buildings"
            ),
            "route_line_mode": normalize_route_line_mode(
                self.config.get("route_line_mode", "arc_3d")
            ),
            "commute_realism_level": int(self.config.get("commute_realism_level", 1)),
            "world_familiarity": normalize_world_familiarity(self.config.get("world_familiarity", "mostly_known")),
            "ui_theme": raw_theme,
            "ui_theme_configured": normalize_ui_theme(self.config.get("ui_theme", DEFAULT_UI_THEME), default=DEFAULT_UI_THEME),
            "cottage_ui_theme": cottage_theme,
            "companion_dashboard_url": "" if is_group else str(self.config.get("companion_dashboard_url") or "").strip(),
            "user_home_city": "" if is_group else str(self.config.get("user_home_city") or ""),
            "user_home_city_display": (
                ""
                if is_group
                else (str(self.config.get("user_home_city") or "").strip() or DEFAULT_UNSET_CITY_LABEL)
            ),
            "user_home_lat": None if is_group else float(self.config.get("user_home_lat", DEFAULT_USER_HOME_LAT) or 0.0),
            "user_home_lng": None if is_group else float(self.config.get("user_home_lng", DEFAULT_USER_HOME_LNG) or 0.0),
            "user_home_timezone": "" if is_group else str(self.config.get("user_home_timezone", "Asia/Shanghai")),
            "weather_sync_mode": self._effective_weather_sync_mode(),
            "role_timezone_mode": self._effective_timezone_mode(),
            "proxy_configured": bool(configured_proxy) and not is_group,
            "proxy_url": proxy_url,
            "http_proxy": proxy_url,
            "proxy_bypass_domains": bypass_domains,
            "character_avatar_mode": (
                "custom"
                if str(self.config.get("character_avatar_mode") or "").strip().lower() == "custom"
                else "auto_sync"
            ),
            "character_avatar_url": "" if is_group else str(self.config.get("character_avatar_url") or "").strip(),
            "user_avatar_mode": self._user_avatar_mode(),
            "custom_image_api_url": "" if is_group else str(self.config.get("custom_image_api_url") or "").strip(),
            "custom_image_api_configured": bool(
                str(self.config.get("custom_image_api_url") or "").strip()
                and str(self.config.get("custom_image_api_key") or "").strip()
            ),
            "custom_image_api_key_set": False if is_group else bool(str(self.config.get("custom_image_api_key") or "").strip()),
            "custom_image_api_key_hint": "" if is_group else self._mask_secret(self.config.get("custom_image_api_key")),
            "custom_image_model": "" if is_group else str(self.config.get("custom_image_model") or "").strip(),
            "llm_provider_scene_prompt": "" if is_group else str(self.config.get("llm_provider_scene_prompt") or "").strip(),
            "llm_provider_world_gen": "" if is_group else str(self.config.get("llm_provider_world_gen") or "").strip(),
            "vision_provider_map_analyze": "" if is_group else str(self.config.get("vision_provider_map_analyze") or "").strip(),
            "image_backend_preference": (
                str(self.config.get("image_backend_preference") or "auto").strip().lower()
                if str(self.config.get("image_backend_preference") or "auto").strip().lower()
                in ("auto", "private_companion", "openai_compatible")
                else "auto"
            ),
            "companion_image_route": "" if is_group else self._normalize_companion_image_route(
                self.config.get("companion_image_route")
            ),
            "scene_auto_decision_gate": (
                "off"
                if str(self.config.get("scene_auto_decision_gate") or "auto_jev").strip().lower() == "off"
                else "auto_jev"
            ),
            "china_provider": str(self.config.get("china_provider", "amap")),
            "amap_js_key": "" if is_group else str(self.config.get("amap_js_key", "")),
            "amap_security_code_configured": bool(str(self.config.get("amap_security_code", "")).strip()),
            "amap_proxy_available": bool(self.geo_gateway.is_amap_proxy_available()),
            "tianditu_configured": bool(str(self.config.get("tianditu_token", "")).strip()),
            "google_3d_configured": bool(str(self.config.get("google_3d_api_key", "")).strip()),
            "google_3d_monthly_cap": int(self.config.get("google_3d_monthly_cap", 800)),
            "tile_cache_max_mb": int(self.config.get("tile_cache_max_mb", DEFAULT_TILE_CACHE_MAX_MB)),
            "lite_performance_mode": bool(self.config.get("lite_performance_mode", False)),
            "scene_auto_generate": bool(
                self.config.get("scene_auto_generate", self.config.get("auto_generate_scene_art", False))
            ),
            "scene_auto_generate_cooldown_minutes": normalize_scene_auto_cooldown(
                self.config.get("scene_auto_generate_cooldown_minutes", 30)
            ),
            "scene_auto_generate_daily_limit": normalize_scene_auto_daily_limit(
                self.config.get("scene_auto_generate_daily_limit", 8)
            ),
            "auto_generate_scene_art": bool(
                self.config.get("scene_auto_generate", self.config.get("auto_generate_scene_art", False))
            ),
            "auto_photo_on_arrival": normalize_auto_photo_on_arrival(
                self.config.get("auto_photo_on_arrival", False)
            ),
            "autonomous_photo_share_mode": normalize_autonomous_photo_share_mode(
                self.config.get("autonomous_photo_share_mode", "proactive_budget")
            ),
            "autonomous_photo_daily_limit": normalize_autonomous_photo_daily_limit(
                self.config.get("autonomous_photo_daily_limit", 2)
            ),
            "autonomous_photo_cooldown_minutes": normalize_autonomous_photo_cooldown_minutes(
                self.config.get("autonomous_photo_cooldown_minutes", 120)
            ),
            "map_layer_mode": (
                normalize_map_layer_mode(
                    self.config.get("map_layer_mode"),
                    default="vector3d",
                    allow_aliases=True,
                )
                or "vector3d"
            ),
            "enable_companion_bridge": bool(self.config.get("enable_companion_bridge", True)),
            "enable_online_routing": bool(self.config.get("enable_online_routing", True)),
            "enable_art_vision_review": bool(self.config.get("enable_art_vision_review", True)),
            "art_vision_review_max_retries": max(0, min(2, int(self.config.get("art_vision_review_max_retries", 1)))),
            "render_tier": normalize_render_tier(self.config.get("render_tier", "auto")),
            "standalone_port": resolve_standalone_port(self.config),
            "standalone_enabled": bool(self.config.get("enable_standalone_server", True)),
        }

    def _brand_icon_meta(self) -> dict[str, Any]:
        if callable(self._brand_icon_info_fn):
            try:
                info = self._brand_icon_info_fn(include_data_url=False)
                if isinstance(info, dict):
                    return info
            except Exception as exc:
                diagnostics.logger.debug("Brand icon metadata hook failed: %s", type(exc).__name__)
        return {
            "custom": False,
            "etag": "",
            "mime_type": "image/png",
            "image_url": "./assets/plugin-icon.png",
            "updated_at": "",
        }

    def _avatar_meta(self, role_id: str | None = None, role_name: str | None = None) -> dict[str, Any]:
        if callable(self._avatar_info_fn):
            try:
                info = self._avatar_info_fn(role_id=role_id, role_name=role_name)
                if isinstance(info, dict):
                    return info
            except Exception as exc:
                diagnostics.logger.debug("Avatar metadata hook failed: %s", type(exc).__name__)
        return {
            "mode": (
                "custom"
                if str(self.config.get("character_avatar_mode") or "").strip().lower() == "custom"
                else "auto_sync"
            ),
            "source": "monogram",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "custom_url": str(self.config.get("character_avatar_url") or "").strip(),
            "custom_upload_exists": False,
            "synced_available": False,
            "companion_connected": bool(self._companion_connected_fn()),
            "role_name": role_name or str(self.config.get("default_role_name") or DEFAULT_ROLE_NAME),
        }

    def _user_avatar_mode(self) -> str:
        raw = str(self.config.get("user_avatar_mode") or "auto_qq").strip().lower()
        if raw == "auto_platform":
            return "auto_qq"
        return raw if raw in ("auto_qq", "custom", "initials") else "auto_qq"

    def _user_avatar_meta(self, role_id: str | None = None) -> dict[str, Any]:
        mode = self._user_avatar_mode()
        if callable(self._user_avatar_info_fn):
            try:
                info = self._user_avatar_info_fn(include_data_url=False, role_id=role_id)
                if isinstance(info, dict):
                    return info
            except Exception as exc:
                diagnostics.logger.debug("User avatar metadata hook failed: %s", type(exc).__name__)
        return {
            "mode": mode,
            "source": "initials",
            "has_image": False,
            "etag": "",
            "mime_type": "",
            "image_url": "",
            "user_avatar_mode": mode,
            "user_avatar_url": "",
            "custom_upload_exists": False,
            "qq_available": False,
        }

    # ------------------------------------------ Server-Persisted UI Prefs (v2.4.1)
    def _ui_prefs_role(self) -> str | None:
        """Storage role for UI prefs: ``None`` (legacy global row) for the primary role."""
        rid = self._scoped_role_id()
        return None if rid is None or rid == self._primary_role_id() else rid

    def _world_setting_overrides(self, world: Any) -> set[str]:
        raw = self.storage.get_setting(f"world_settings:{world.world_id}")
        if isinstance(raw, Mapping):
            return {str(k) for k, v in raw.items() if v}
        if raw is True:
            # Backward compatibility with legacy boolean marker without breaking auto_follow_cottage
            global_theme = normalize_ui_theme(self.config.get("ui_theme", DEFAULT_UI_THEME), default=DEFAULT_UI_THEME)
            out = {"commute_realism_level", "world_familiarity"}
            world_theme = str(getattr(world, "theme_id", "") or "").strip()
            if world_theme and (global_theme != AUTO_FOLLOW_COTTAGE_THEME or world_theme != "muji_paper"):
                out.add("ui_theme")
            return out
        return set()

    def _config_for_world(self, world: Any, scope: str) -> dict[str, Any]:
        config = self._public_config(scope=scope)
        if scope != "private":
            return config
        overrides = self._world_setting_overrides(world)
        if not overrides:
            return config
        if "ui_theme" in overrides:
            eff_theme, cottage_theme = self._resolve_effective_ui_theme(world.theme_id)
            config["ui_theme"] = eff_theme
            config["ui_theme_configured"] = normalize_ui_theme(world.theme_id, default=DEFAULT_UI_THEME)
            config["cottage_ui_theme"] = cottage_theme
        if "commute_realism_level" in overrides:
            config["commute_realism_level"] = world.realism_level
        if "world_familiarity" in overrides:
            config["world_familiarity"] = world.world_familiarity
        return config

    @role_scoped
    def get_ui_prefs(self, *, role_id: str | None = None) -> dict[str, Any]:
        """Return server-persisted UI preferences (immune to sandboxed iframe resets).

        Non-primary roles read their own rows layered over the legacy global rows.
        """
        stored = self.storage.load_all_ui_prefs(role_id=self._ui_prefs_role())
        raw_hints = stored.get("dismissed_hints")
        dismissed: list[str] = []
        if isinstance(raw_hints, list):
            seen: set[str] = set()
            for item in raw_hints:
                hint_id = str(item or "").strip()[:80]
                if hint_id and hint_id not in seen:
                    seen.add(hint_id)
                    dismissed.append(hint_id)
        raw_completed = stored.get("onboarding_completed")
        onboarding_completed = bool(raw_completed) if raw_completed is not None else False
        raw_version = stored.get("onboarding_version")
        try:
            onboarding_version = max(0, int(raw_version)) if raw_version is not None else 0
        except (TypeError, ValueError):
            onboarding_version = 0
        raw_mode = stored.get("route_line_mode")
        if raw_mode is None:
            raw_mode = self.config.get("route_line_mode", "arc_3d")
        route_line_mode = normalize_route_line_mode(raw_mode)
        raw_scene_ratio = str(stored.get("scene_art_aspect_ratio") or "").strip()
        scene_art_aspect_ratio = (
            raw_scene_ratio if raw_scene_ratio in ("16:9", "3:2", "4:3", "1:1", "3:4") else ""
        )
        map_layer_mode = normalize_map_layer_mode(
            stored.get("map_layer_mode"),
            default=None,
            allow_aliases=False,
        )
        out: dict[str, Any] = {
            "dismissed_hints": dismissed,
            "onboarding_completed": onboarding_completed,
            "onboarding_version": onboarding_version,
            "route_line_mode": route_line_mode,
        }
        if scene_art_aspect_ratio:
            out["scene_art_aspect_ratio"] = scene_art_aspect_ratio
        if map_layer_mode:
            out["map_layer_mode"] = map_layer_mode
        return out

    @role_scoped
    def update_ui_prefs(
        self,
        payload: Mapping[str, Any] | None,
        *,
        role_id: str | None = None,
    ) -> dict[str, Any]:
        """Merge & persist UI preferences into SQLite (union-merging dismissed_hints).

        Writes are scoped to the bound role; only the primary role mirrors
        ``route_line_mode`` into the process-wide runtime config.
        """
        data = dict(payload or {})
        if self._normalize_scope(data) != "private":
            raise ValueError("仅私人窗口可以修改个人偏好。")
        with self._settings_lock:
            with self.storage.transaction():
                mirrored = {}
                self._write_ui_preferences(data, mirrored)
            self.config.update(mirrored)
            updated = self.get_ui_prefs()
        self._schedule_broadcast("ui_prefs_updated", {**updated, "role_id": self._scoped_role_id()})
        return updated

    def _write_ui_preferences(self, data: Mapping[str, Any], mirrored: dict[str, Any]) -> None:
        pref_role = self._ui_prefs_role()
        current = self.get_ui_prefs()

        # 1. dismissed_hints (optional reset_hints + clean union merge)
        hints = [] if bool(data.get("reset_hints")) else list(current["dismissed_hints"])
        hints_changed = bool(data.get("reset_hints"))
        incoming_hints: list[Any] = []
        if isinstance(data.get("dismissed_hints"), (list, tuple, set)):
            incoming_hints.extend(data["dismissed_hints"])
            hints_changed = True
        if isinstance(data.get("dismiss_hint"), str) and data["dismiss_hint"].strip():
            incoming_hints.append(data["dismiss_hint"])
            hints_changed = True
        if hints_changed:
            seen: set[str] = set(hints)
            for item in incoming_hints:
                hint_id = str(item or "").strip()[:80]
                if hint_id and hint_id not in seen:
                    seen.add(hint_id)
                    hints.append(hint_id)
            hints = hints[:200]
            self.storage.save_ui_pref("dismissed_hints", hints, role_id=pref_role)

        # 2. onboarding_completed & onboarding_version
        if "onboarding_completed" in data and data["onboarding_completed"] is not None:
            self.storage.save_ui_pref("onboarding_completed", bool(data["onboarding_completed"]), role_id=pref_role)
        if "onboarding_version" in data and data["onboarding_version"] is not None:
            try:
                ver = max(0, int(data["onboarding_version"]))
            except (TypeError, ValueError):
                ver = current["onboarding_version"]
            self.storage.save_ui_pref("onboarding_version", ver, role_id=pref_role)

        # 3. route_line_mode (bidirectionally synced with runtime config/settings)
        if "route_line_mode" in data and data["route_line_mode"] is not None:
            mode = normalize_route_line_mode(data["route_line_mode"])
            self.storage.save_ui_pref("route_line_mode", mode, role_id=pref_role)
            if pref_role is None:
                mirrored["route_line_mode"] = mode
                self.storage.save_setting("route_line_mode", mode)

        # 4. scene_art_aspect_ratio (persisted preferred scene canvas ratio across web/sandbox)
        if "scene_art_aspect_ratio" in data and data["scene_art_aspect_ratio"] is not None:
            cand_ratio = str(data["scene_art_aspect_ratio"]).strip()
            if cand_ratio not in ("16:9", "3:2", "4:3", "1:1", "3:4", ""):
                raise ValueError("画幅比例无效。")
            self.storage.save_ui_pref("scene_art_aspect_ratio", cand_ratio, role_id=pref_role)

        # 5. map_layer_mode (PC <-> mobile basemap SSOT; strict enum validation)
        if "map_layer_mode" in data and data["map_layer_mode"] is not None:
            raw_layer = str(data["map_layer_mode"]).strip().lower()
            if raw_layer:
                layer_mode = normalize_map_layer_mode(raw_layer, default=None, allow_aliases=False)
                if layer_mode is None:
                    allowed_str = " / ".join(sorted(VALID_MAP_LAYER_MODES))
                    raise ValueError(f"map_layer_mode 无效，仅支持：{allowed_str}")
                self.storage.save_ui_pref("map_layer_mode", layer_mode, role_id=pref_role)
                if pref_role is None:
                    mirrored["map_layer_mode"] = layer_mode
                    self.storage.save_setting("map_layer_mode", layer_mode)

    @staticmethod
    def _validate_custom_image_api_url(raw: Any) -> str:
        if raw is None:
            return ""
        text = str(raw).strip()
        if not text:
            return ""
        return validate_public_http_url(text, label="自定义生图接口地址", allow_private=False)

    @staticmethod
    def _validate_avatar_url(raw: Any) -> str:
        from urllib.parse import urlparse

        if raw is None:
            return ""
        text = str(raw).strip()
        if not text:
            return ""
        if len(text) > 1024 or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
            raise ValueError("自定义头像链接格式无效：不能包含空格、换行或控制字符。")
        parsed = urlparse(text)
        if (parsed.scheme or "").lower() not in ("http", "https") or not (parsed.hostname or "").strip():
            raise ValueError("自定义头像链接仅支持 http:// 或 https:// 图片地址。")
        return text

    async def test_proxy(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        req = dict(payload or {})
        if self._normalize_scope(req) != "private":
            raise PermissionError("群聊模式下禁止测试网络代理。")
        raw_proxy = req.get("proxy_url")
        if raw_proxy is None:
            raw_proxy = req.get("http_proxy")
        if raw_proxy is None or (not raw_proxy and "@" in get_configured_proxy(self.config)):
            raw_proxy = get_configured_proxy(self.config)
        raw_bypass = req.get("proxy_bypass_domains")
        bypass = (
            normalize_bypass_domains(raw_bypass, fallback_default=False)
            if raw_bypass is not None
            else normalize_bypass_domains(self.config.get("proxy_bypass_domains"))
        )
        return await test_proxy_connectivity(str(raw_proxy or ""), bypass_domains=bypass)

    @role_scoped
    async def update_settings(
        self, payload: Mapping[str, Any], *, skip_weather_warmup: bool = False
    ) -> dict[str, Any]:
        scope = self._normalize_scope(payload)
        if scope != "private":
            state = await self.get_state(scope="group")
            return {
                "refused": True,
                "config": await asyncio.to_thread(self._public_config, scope="group"),
                "scene_snapshot": state["scene_snapshot"],
                "world": state["world"],
            }
        rid = self._scoped_role_id() or self._primary_role_id()
        before = await asyncio.to_thread(self.storage.get_presence, rid)
        if not before or payload.get("world_id") and payload["world_id"] != before.world_id:
            raise ValueError("角色或世界已变更，请刷新后再保存。")
        changed: dict[str, Any] = {}
        # Validate sensitive/structured fields BEFORE mutating persisted state!
        validated_updates: dict[str, Any] = {}
        clear_custom_image_key = payload.get("clear_custom_image_api_key")
        if clear_custom_image_key is not None and type(clear_custom_image_key) is not bool:
            raise ValueError("清除生图密钥标记无效，请使用明确的布尔值。")
        clear_amap_sec = payload.get("clear_amap_security_code")
        if clear_amap_sec is not None and type(clear_amap_sec) is not bool:
            raise ValueError("清除高德安全密钥标记无效，请使用明确的布尔值。")
        for key, value in payload.items():
            if key not in UPDATABLE_SETTING_KEYS:
                continue
            if key in ("proxy_url", "http_proxy"):
                if not value and "@" in get_configured_proxy(self.config) and payload.get("clear_proxy") is not True:
                    continue
                validated_updates[key] = validate_proxy_url(value)
            elif key == "proxy_bypass_domains":
                validated_updates[key] = normalize_bypass_domains(value, fallback_default=False)
            elif key == "character_avatar_mode":
                mode_val = str(value or "").strip().lower()
                if mode_val not in ("auto_sync", "custom"):
                    raise ValueError("角色头像模式无效：仅支持 auto_sync（自动同步）或 custom（自定义）。")
                validated_updates[key] = mode_val
            elif key == "character_avatar_url":
                validated_updates[key] = self._validate_avatar_url(value)
            elif key == "user_avatar_mode":
                u_mode = str(value or "").strip().lower()
                if u_mode == "auto_platform":
                    u_mode = "auto_qq"
                if u_mode not in ("auto_qq", "custom", "initials"):
                    raise ValueError("用户头像模式无效：仅支持 auto_qq（自动同步平台头像）、custom（自定义）或 initials（文字徽标）。")
                validated_updates[key] = u_mode
            elif key in ("commute_realism_level", "google_3d_monthly_cap", "tile_cache_max_mb"):
                validated_updates[key] = int(value)
            elif key == "art_vision_review_max_retries":
                validated_updates[key] = max(0, min(2, int(value)))
            elif key == "scene_auto_generate_cooldown_minutes":
                validated_updates[key] = normalize_scene_auto_cooldown(value)
            elif key == "scene_auto_generate_daily_limit":
                validated_updates[key] = normalize_scene_auto_daily_limit(value)
            elif key == "auto_photo_on_arrival":
                if type(value) is not bool:
                    raise ValueError("到达自动留影需要明确开启或关闭。")
                validated_updates[key] = value
            elif key == "autonomous_photo_share_mode":
                if str(value).strip().lower() not in VALID_AUTONOMOUS_PHOTO_SHARE_MODES:
                    raise ValueError("不支持的自主留影方式，请重新选择。")
                validated_updates[key] = normalize_autonomous_photo_share_mode(value)
            elif key == "autonomous_photo_daily_limit":
                validated_updates[key] = normalize_autonomous_photo_daily_limit(value)
            elif key == "autonomous_photo_cooldown_minutes":
                validated_updates[key] = normalize_autonomous_photo_cooldown_minutes(value)
            elif key in ("user_home_lat", "user_home_lng"):
                validated_updates[key] = float(value)
            elif key in (
                "lite_performance_mode",
                "scene_auto_generate",
                "auto_generate_scene_art",
                "offline_auto_fallback",
                "autonomous_itinerary_enabled",
                "enable_online_routing",
                "enable_art_vision_review",
                "allow_bot_micro_surprises",
                "require_approval_for_major_room_edits",
                "sync_cottage_house_style",
                "allow_group_world_mutations",
                "enable_mcp_server",
            ):
                if type(value) is not bool:
                    raise ValueError("请使用明确的开关值。")
                validated_updates[key] = value
            elif key == "llm_tool_preset":
                p_val = str(value or "companion").strip().lower()
                if p_val not in ("companion", "architect", "all", "basic", "text", "custom"):
                    p_val = "companion"
                validated_updates[key] = "architect" if p_val == "all" else p_val
            elif key == "render_tier":
                validated_updates[key] = normalize_render_tier(value)
                if "lite_performance_mode" not in payload:
                    validated_updates["lite_performance_mode"] = validated_updates[key] in ("flat", "text")
            elif key == "companion_dashboard_url":
                validated_updates[key] = self._validate_avatar_url(value)
            elif key == "disabled_llm_tools":
                if not isinstance(value, (list, tuple, set)):
                    raise ValueError("禁用工具必须为列表。")
                validated_updates[key] = persisted_tool_restrictions(value)
            elif key == "ui_theme":
                validated_updates[key] = normalize_ui_theme(value, default="dawn")
            elif key == "custom_image_api_url":
                validated_updates[key] = await asyncio.to_thread(self._validate_custom_image_api_url, value)
            elif key == "custom_image_api_key":
                cleaned_key = self._normalize_secret_input(value)
                if cleaned_key:
                    if clear_custom_image_key is True:
                        raise ValueError("不能同时保存新密钥与清除密钥，请二选一后再保存。")
                    validated_updates[key] = cleaned_key
                # Preserve-on-blank guard: blank/whitespace-only never overwrites stored key.
            elif key == "amap_security_code":
                cleaned_sec = str(value or "").strip()
                if cleaned_sec:
                    if clear_amap_sec is True:
                        raise ValueError("不能同时保存新安全密钥与清除密钥，请二选一后再保存。")
                    validated_updates[key] = cleaned_sec
                # Preserve-on-blank guard: blank/whitespace-only never overwrites stored key.
            elif key in ("llm_provider_scene_prompt", "llm_provider_world_gen", "vision_provider_map_analyze"):
                validated_updates[key] = str(value or "").strip()[:120]
            elif key == "image_backend_preference":
                pref_val = str(value or "auto").strip().lower()
                if pref_val not in ("auto", "private_companion", "openai_compatible"):
                    raise ValueError("请选择可用的绘图服务。")
                validated_updates[key] = pref_val
            elif key == "companion_image_route":
                validated_updates[key] = self._normalize_companion_image_route(value, strict=True)
            elif key == "scene_auto_decision_gate":
                gate_val = str(value or "auto_jev").strip().lower()
                validated_updates[key] = "off" if gate_val in ("off", "false", "0", "disabled") else "auto_jev"
            elif key == "default_map_style":
                dms = str(value or "3d_buildings").strip().lower()
                if dms == "vector3d":
                    dms = "3d_buildings"
                elif dms == "custom":
                    dms = "vector"
                if dms not in ("3d_buildings", "satellite", "night", "vector"):
                    dms = "3d_buildings"
                validated_updates[key] = dms
                if "map_layer_mode" not in payload:
                    validated_updates["map_layer_mode"] = (
                        "vector3d" if dms == "3d_buildings" else ("satellite" if dms == "satellite" else ("night" if dms == "night" else "vector3d"))
                    )
            elif key == "map_layer_mode":
                validated_updates[key] = (
                    normalize_map_layer_mode(value, default="vector3d", allow_aliases=True)
                    or "vector3d"
                )
            elif key == "route_line_mode":
                validated_updates[key] = normalize_route_line_mode(value)
            elif key == "role_timezone_mode":
                tz_mode = str(value or "").strip().lower()
                validated_updates[key] = tz_mode if tz_mode in ("follow_user", "role_city") else "follow_user"
            elif key == "weather_sync_mode":
                validated_updates[key] = normalize_weather_sync_mode(value)
            elif key == "world_familiarity":
                validated_updates[key] = normalize_world_familiarity(str(value or "mostly_known"))
            else:
                validated_updates[key] = str(value)

        if payload.get("clear_proxy") is True:
            validated_updates["proxy_url"] = ""
        if clear_custom_image_key is True:
            validated_updates["custom_image_api_key"] = ""
        if clear_amap_sec is True:
            validated_updates["amap_security_code"] = ""
        # Keep proxy_url and legacy http_proxy synchronized seamlessly
        if "proxy_url" in validated_updates:
            validated_updates["http_proxy"] = validated_updates["proxy_url"]
        elif "http_proxy" in validated_updates:
            validated_updates["proxy_url"] = validated_updates["http_proxy"]

        # Keep canonical scene_auto_generate and legacy auto_generate_scene_art synchronized
        if "scene_auto_generate" in validated_updates:
            validated_updates["auto_generate_scene_art"] = bool(validated_updates["scene_auto_generate"])
        elif "auto_generate_scene_art" in validated_updates:
            validated_updates["scene_auto_generate"] = bool(validated_updates["auto_generate_scene_art"])

        def _persist_updates_sync():
            world_keys = {"ui_theme", "commute_realism_level", "world_familiarity"}
            role_keys = {"route_line_mode", "map_layer_mode"}
            with self._settings_lock:
                with self.storage.transaction():
                    current = self.storage.get_presence(rid)
                    world = self.storage.get_world(before.world_id)
                    if not current or current.world_id != before.world_id or not world or world.role_id != rid:
                        raise ValueError("保存期间角色或世界已变更，请刷新后重试。")
                    revision = int(self.storage.get_setting("settings_revision", 0))
                    if "base_settings_revision" in payload and int(payload["base_settings_revision"]) != revision:
                        raise ValueError("设置已被其他设备更新，请刷新后重新确认。")
                    if "custom_image_api_url" in validated_updates and "custom_image_api_key" not in validated_updates:
                        old_url = str(self.config.get("custom_image_api_url") or "").strip().rstrip("/")
                        if validated_updates["custom_image_api_url"].rstrip("/") != old_url:
                            validated_updates["custom_image_api_key"] = ""
                    pref_role = self._ui_prefs_role()
                    for key, value in validated_updates.items():
                        if key in role_keys:
                            self.storage.save_ui_pref(key, value, role_id=pref_role)
                            if pref_role:
                                continue
                        if key in world_keys and (pref_role or payload.get("world_id")):
                            continue
                        self.storage.save_setting(key, value)
                        changed[key] = value
                    touched_world_keys = world_keys.intersection(validated_updates)
                    if touched_world_keys:
                        world = replace(
                            world,
                            theme_id=validated_updates.get("ui_theme", world.theme_id),
                            realism_level=validated_updates.get("commute_realism_level", world.realism_level),
                            world_familiarity=validated_updates.get("world_familiarity", world.world_familiarity),
                        )
                        self.storage.upsert_world(world)
                        if pref_role or payload.get("world_id"):
                            ws_key = f"world_settings:{world.world_id}"
                            existing_ws = self.storage.get_setting(ws_key)
                            if isinstance(existing_ws, Mapping):
                                next_ws = {str(k): bool(v) for k, v in existing_ws.items() if v}
                            elif existing_ws is True:
                                next_ws = {k: True for k in self._world_setting_overrides(world)}
                            else:
                                next_ws = {}
                            for wk in touched_world_keys:
                                next_ws[wk] = True
                            self.storage.save_setting(ws_key, next_ws)
                    if "render_tier" in changed:
                        tuning = self._load_raw_tuning_config()
                        self.storage.save_setting(TUNING_SETTING_KEY, {**tuning, "render_tier": changed["render_tier"]})
                    if validated_updates:
                        revision += 1
                        self.storage.save_setting("settings_revision", revision)
                    pending = set(self.storage.get_setting("host_config_pending", []) or [])
                    host_keys = pending | set(changed)
                    if host_keys and callable(self._config_persist_fn):
                        self.storage.save_setting("host_config_pending", sorted(host_keys))
                self.config.update(changed)
                host_changes = {key: self.config[key] for key in host_keys if key in self.config}
                host_status = self._persist_host_config(host_changes)
                if host_status == "confirmed":
                    self.storage.save_setting("host_config_pending", [])
                    if host_changes:
                        snap_prev = self.storage.get_setting("last_host_config_snapshot")
                        next_snap = dict(snap_prev) if isinstance(snap_prev, Mapping) else {}
                        for hk, hv in host_changes.items():
                            if hk in UPDATABLE_SETTING_KEYS:
                                next_snap[hk] = hv
                        self.storage.save_setting("last_host_config_snapshot", next_snap)
                return world, revision, host_status

        world, revision, host_status = await asyncio.to_thread(_persist_updates_sync)
        if {"route_line_mode", "map_layer_mode"}.intersection(validated_updates):
            prefs = await asyncio.to_thread(self.get_ui_prefs)
            await self.broadcast_event("ui_prefs_updated", {**prefs, "role_id": rid})

        if "proxy_url" in changed or "proxy_bypass_domains" in changed:
            eff_proxy = str(self.config.get("proxy_url") or "")
            eff_bypass = normalize_bypass_domains(
                self.config.get("proxy_bypass_domains"),
                fallback_default=False,
            )
            self.weather_service.set_proxy_config(proxy_url=eff_proxy, bypass_domains=eff_bypass)
            self.routing_engine.set_proxy_config(proxy_url=eff_proxy, bypass_domains=eff_bypass)
            reset_fn = getattr(proxy_config, "reset_shared_http_clients", None)
            if callable(reset_fn):
                try:
                    reset_res = reset_fn()
                    if inspect.isawaitable(reset_res):
                        await reset_res
                except Exception as exc:
                    diagnostics.logger.debug("reset_shared_http_clients skipped: %s", type(exc).__name__)
        if "enable_online_routing" in changed:
            self.routing_engine.set_online_routing_enabled(bool(changed["enable_online_routing"]))
        if "amap_js_key" in changed or "amap_security_code" in changed:
            self.routing_engine.set_amap_credentials(
                amap_key=str(self.config.get("amap_js_key") or ""),
                amap_security_code=str(self.config.get("amap_security_code") or ""),
            )
        self.geo_gateway.update_config(changed)
        if "offline_packs_dir" in changed or "offline_auto_fallback" in changed:
            await asyncio.to_thread(
                self.offline_packs.update_settings,
                {k: changed[k] for k in ("offline_packs_dir", "offline_auto_fallback") if k in changed},
            )

        sync_errors = []
        if "render_tier" in changed or "disabled_llm_tools" in changed:
            sync_errors = await self.sync_tool_availability()

        network_changed = bool(
            {"proxy_url", "http_proxy", "proxy_bypass_domains", "map_engine_tier"} & set(changed)
        )
        if "weather_sync_mode" in changed or network_changed:
            self.clear_host_weather_cache()
            self.weather_service.invalidate_active_cache()

        def _update_world_and_snapshot_sync():
            _, w, pres, pl = self.resolve_active_context(rid, world.world_id, auto_advance_commute=False)
            snap = self._build_snapshot_sync(
                world=w, presence=pres, place=pl, scope_kind=scope
            )
            tz_name = self._resolve_role_display_timezone(pl)
            return w, pres, pl, snap, tz_name

        world, presence, place, snapshot, eff_tz = await asyncio.to_thread(_update_world_and_snapshot_sync)
        if not skip_weather_warmup and (
            network_changed or "role_timezone_mode" in changed or "weather_sync_mode" in changed
        ):
            coro = None
            try:
                cache_key = self._weather_cache_key(world, place, eff_tz)
                loop = asyncio.get_running_loop()
                if (
                    "weather_sync_mode" in changed
                    and not network_changed
                    and self._effective_weather_sync_mode() in ("follow_companion", "auto_match")
                ):
                    coro = self._resolve_place_weather_async(
                        world=world,
                        place=place,
                        eff_tz=eff_tz,
                        force_refresh=True,
                    )
                else:
                    coro = self.weather_service.get_weather(
                        lat=place.lat,
                        lng=place.lng,
                        tz_name=eff_tz,
                        city=place.city or place.name,
                        world_mode=world.mode,
                        cache_key=cache_key,
                        force_refresh=True,
                    )
                task = loop.create_task(coro)
                coro = None
                task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
                track_fn = getattr(self, "_track_bg_task", None)
                if callable(track_fn):
                    track_fn(task)
            except Exception:
                if coro is not None:
                    coro.close()
        # Evaluate engine status & optional proxy probe strictly off the event loop.
        engine_status = await self.geo_gateway.aget_engine_status(
            role_lat=place.lat,
            role_lng=place.lng,
            world_mode=world.mode,
            allow_probe=network_changed,
        )
        is_group = scope == "group"
        user_av = None if is_group else await asyncio.to_thread(self._user_avatar_meta, world.role_id)
        char_av = await asyncio.to_thread(self._avatar_meta, role_id=world.role_id, role_name=world.role_name)
        if "user_avatar_mode" in changed:
            u_meta = user_av or {}
            self.publish_sse_event(
                "avatar_updated",
                {
                    "target": "user",
                    "role_id": world.role_id,
                    "user_avatar_mode": self._user_avatar_mode(),
                    "user_avatar_url": str(u_meta.get("user_avatar_url") or ""),
                    "etag": str(u_meta.get("etag") or ""),
                    "has_image": bool(u_meta.get("has_image")),
                },
            )
        if "character_avatar_mode" in changed or "character_avatar_url" in changed:
            self.publish_sse_event(
                "avatar_updated",
                {
                    "target": "character",
                    "role_id": world.role_id,
                    "mode": str(char_av.get("mode") or "auto_sync"),
                    "etag": str(char_av.get("etag") or ""),
                    "has_image": bool(char_av.get("has_image")),
                    "sync_required": True,
                },
            )
        config = await asyncio.to_thread(self._config_for_world, world, scope)
        ui_prefs = await asyncio.to_thread(self.get_ui_prefs)
        return {
            "settings_revision": revision,
            "host_status": host_status,
            "sync_warnings": sync_errors,
            "world": world.to_dict(),
            "config": config,
            "ui_prefs": ui_prefs,
            "engine_status": engine_status,
            "scene_snapshot": snapshot.to_dict(),
            "avatar": None if is_group else char_av,
            "user_avatar_mode": self._user_avatar_mode(),
            "user_avatar_url": "" if is_group else str((user_av or {}).get("user_avatar_url") or ""),
            "user_avatar": user_av,
        }

    async def search_poi(
        self,
        *,
        q: str = "",
        world_id: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        city: str = "",
        mode: str = "all",
        purpose: str = "search",
    ) -> dict[str, Any]:
        def _load_poi_ctx_sync():
            _, w, _, pl = self.resolve_active_context(world_id=world_id)
            loc_places = self.storage.list_places(w.world_id)
            return w, pl, loc_places

        world, place, local_places = await asyncio.to_thread(_load_poi_ctx_sync)
        effective_city = (city or "").strip() or place.city or str(self._user_home_dict().get("city") or "")
        results = await self.geo_gateway.search_poi(
            q,
            local_places=local_places,
            lat=lat if lat is not None else place.lat,
            lng=lng if lng is not None else place.lng,
            city=effective_city,
            mode=mode, purpose=purpose,
        )
        return {"results": results}

    def request_google3d_session(self, *, force_new: bool = False) -> dict[str, Any]:
        result = self.geo_gateway.request_google_3d_session(force_new=force_new)
        self._schedule_broadcast("quota_update", {"quota": self.geo_gateway.get_quota_status(), "session": result})
        return result

    def get_offline_geo(self, *, prefer_hd: bool = False) -> dict[str, Any]:
        return self.offline_packs.get_natural_earth(prefer_hd=prefer_hd)

    def _collect_active_world_cities(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Collect active world & user home cities for offline city search and recommendations."""
        world_cities: list[dict[str, Any]] = []
        home_name = str(self.config.get("user_home_city") or "").strip()
        home_lat = self.config.get("user_home_lat")
        home_lng = self.config.get("user_home_lng")
        if home_name and home_lat is not None and home_lng is not None:
            world_cities.append({"name": home_name, "lat": float(home_lat), "lng": float(home_lng)})
        try:
            _rid, world, _pres, cur_place = self.resolve_active_context(role_id=role_id, world_id=world_id)
            if cur_place and cur_place.city and cur_place.lat is not None and cur_place.lng is not None:
                world_cities.append({"name": cur_place.city, "lat": cur_place.lat, "lng": cur_place.lng})
            for p in self.storage.list_places(world.world_id):
                cname = (p.city or p.region_name or "").strip()
                if cname and p.lat is not None and p.lng is not None:
                    world_cities.append({"name": cname, "lat": p.lat, "lng": p.lng})
        except Exception:
            pass
        return world_cities

    def get_offline_packs_status(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
    ) -> dict[str, Any]:
        """Return offline packs status with auto-recommended cities from user + active world."""
        user_city: dict[str, Any] | None = None
        home_name = str(self.config.get("user_home_city") or "").strip()
        home_lat = self.config.get("user_home_lat")
        home_lng = self.config.get("user_home_lng")
        if home_name and home_lat is not None and home_lng is not None:
            user_city = {"name": home_name, "lat": float(home_lat), "lng": float(home_lng)}
        world_cities = self._collect_active_world_cities(role_id=role_id, world_id=world_id)
        return self.offline_packs.list_status(user_city=user_city, world_cities=world_cities)

    # ---------------------------------------- Host Config & Presence Helpers
    def _persist_host_config(self, changed: Mapping[str, Any]) -> str:
        if not changed:
            return "unchanged"
        if not callable(self._config_persist_fn):
            return "local"
        try:
            result = self._config_persist_fn(dict(changed))
            return "pending" if result is False else "confirmed"
        except Exception as exc:
            diagnostics.logger.warning("Host config save pending: %s", type(exc).__name__)
            return "pending"

    # ---------------------------------------- Skill Tool Toggles (world-architect)
    def _get_persisted_disabled_llm_tools(self) -> set[str]:
        """Return ONLY user-persisted disabled LLM tools (without transient render_tier overlay)."""
        return set(normalize_disabled_llm_tools(self.config.get("disabled_llm_tools")))

    def get_disabled_llm_tools(self) -> list[str]:
        disabled = self._get_persisted_disabled_llm_tools()
        # In pure-text QQ-only mode, auto-narrow exposed LLM tools to the chat-first domain tools
        # (preserving any explicit user disable outside the default companion preset).
        if normalize_render_tier(self.config.get("render_tier", "auto")) == "text":
            user_extra_disabled = disabled - set(DEFAULT_COMPANION_DISABLED_TOOLS)
            disabled = (MAP_SKILL_TOOL_NAMES - CHAT_FIRST_SKILL_TOOL_NAMES) | user_extra_disabled
        return sorted(disabled)

    def is_llm_tool_disabled(self, tool_name: str) -> bool:
        canonical = resolve_canonical_llm_tool_name(tool_name)
        return (canonical in set(self.get_disabled_llm_tools())
                or tool_name in disabled_actions(self.config.get("disabled_llm_tools")))

    def get_skill_tools_status(self) -> dict[str, Any]:
        disabled = set(self.get_disabled_llm_tools())
        enabled_set = set(MAP_SKILL_TOOL_NAMES) - disabled
        if enabled_set == set(COMPANION_CORE_TOOL_NAMES):
            preset = "companion"
        elif not disabled:
            preset = "architect"
        elif enabled_set == set(CHAT_FIRST_SKILL_TOOL_NAMES):
            preset = "text"
        elif enabled_set == set(BASIC_SKILL_TOOL_NAMES):
            preset = "basic"
        else:
            preset = "custom"
        tools = [
            {
                **t,
                "core": t["name"] in COMPANION_CORE_TOOL_NAMES,
                "enabled": t["name"] not in disabled,
            }
            for t in MAP_SKILL_TOOLS
        ]
        enabled_count = sum(1 for t in tools if t["enabled"])
        return {
            "ok": True,
            "skill_name": "world-architect",
            "skill_title": "世界架构师与共创技能（3 域精简架构 · world-architect）",
            "preset": preset,
            "core_tool_names": sorted(COMPANION_CORE_TOOL_NAMES),
            "legacy_tool_map": dict(LEGACY_LLM_TOOL_TO_DOMAIN),
            "disabled_actions": sorted(disabled_actions(self.config.get("disabled_llm_tools"))),
            "total": len(tools),
            "enabled_count": enabled_count,
            "disabled_llm_tools": sorted(disabled),
            "tools": tools,
        }

    async def toggle_skill_tools(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Toggle one tool or apply a batch preset ('companion' | 'architect' | 'all' | 'basic' | 'text' | 'readonly' | explicit)."""
        req = dict(payload or {})
        if self._normalize_scope(req) != "private":
            raise PermissionError("群聊模式下禁止修改技能工具开关。")
        prev_effective = set(self.get_disabled_llm_tools())
        persisted = self._get_persisted_disabled_llm_tools()
        individual = disabled_actions(self.config.get("disabled_llm_tools"))
        toggled_names: set[str] = set()

        preset = str(req.get("preset") or "").strip().lower()
        if preset in ("all", "architect"):
            toggled_names |= persisted
            persisted.clear()
            individual.clear()
        elif preset == "companion":
            next_persisted = set(MAP_SKILL_TOOL_NAMES - COMPANION_CORE_TOOL_NAMES)
            toggled_names |= (persisted ^ next_persisted)
            persisted = next_persisted
        elif preset == "basic":
            next_persisted = set(MAP_SKILL_TOOL_NAMES - BASIC_SKILL_TOOL_NAMES)
            toggled_names |= (persisted ^ next_persisted)
            persisted = next_persisted
        elif preset == "text":
            next_persisted = set(MAP_SKILL_TOOL_NAMES - CHAT_FIRST_SKILL_TOOL_NAMES)
            toggled_names |= (persisted ^ next_persisted)
            persisted = next_persisted
        elif preset == "readonly":
            next_persisted = set(MAP_SKILL_TOOL_NAMES - {"map_observe"})
            toggled_names |= (persisted ^ next_persisted)
            persisted = next_persisted
        elif isinstance(req.get("disabled_llm_tools"), (list, tuple, set)):
            individual = disabled_actions(req["disabled_llm_tools"])
            next_persisted = set(normalize_disabled_llm_tools(req["disabled_llm_tools"]))
            toggled_names |= (persisted ^ next_persisted)
            persisted = next_persisted
        else:
            raw_tname = str(req.get("tool_name") or req.get("name") or "").strip()
            tname = resolve_canonical_llm_tool_name(raw_tname)
            if tname not in MAP_SKILL_TOOL_NAMES:
                raise ValueError(f"未知的地图技能工具：{raw_tname}")
            if "enabled" in req:
                if type(req["enabled"]) is not bool:
                    raise ValueError("请明确开启或关闭工具。")
                want_enabled = req["enabled"]
            else:
                want_enabled = self.is_llm_tool_disabled(raw_tname)
            if raw_tname in LEGACY_LLM_TOOL_TO_DOMAIN:
                if want_enabled and tname in persisted:
                    persisted.remove(tname)
                    individual.update(name for name, domain in LEGACY_LLM_TOOL_TO_DOMAIN.items() if domain == tname)
                if want_enabled:
                    individual.discard(raw_tname)
                else:
                    individual.add(raw_tname)
            elif want_enabled:
                persisted.discard(tname)
                individual = {name for name in individual if LEGACY_LLM_TOOL_TO_DOMAIN[name] != tname}
            else:
                persisted.add(tname)
            toggled_names.add(tname)

        next_list = persisted_tool_restrictions(persisted | individual)

        def _save_disabled_sync() -> None:
            self.storage.save_setting("disabled_llm_tools", next_list)
            self.config["disabled_llm_tools"] = next_list
            self._persist_host_config({"disabled_llm_tools": next_list})

        await asyncio.to_thread(_save_disabled_sync)

        next_effective = set(self.get_disabled_llm_tools())
        sync_targets = sorted((prev_effective ^ next_effective) | toggled_names)
        sync_errors: list[str] = []
        if callable(self._llm_tool_sync_fn):
            for tname in sync_targets:
                want_en = tname not in next_effective
                try:
                    res = self._llm_tool_sync_fn(tname, want_en)
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:
                    sync_errors.append(f"{tname}: {exc}")

        status = self.get_skill_tools_status()
        if sync_errors:
            status["sync_warnings"] = sync_errors
        return status

    # ---------------------------------------- v3.4.0 Adaptive Performance Tuner (Item #14)
    async def sync_tool_availability(self) -> list[str]:
        errors = []
        if callable(self._llm_tool_sync_fn):
            disabled = set(self.get_disabled_llm_tools())
            for name in sorted(MAP_SKILL_TOOL_NAMES):
                try:
                    result = self._llm_tool_sync_fn(name, name not in disabled)
                    if inspect.isawaitable(result):
                        result = await result
                    if result is False:
                        errors.append(name)
                except Exception:
                    errors.append(name)
        return errors

    def _load_raw_tuning_config(self) -> dict[str, Any]:
        saved = self.storage.get_setting(TUNING_SETTING_KEY)
        cfg_tier = normalize_render_tier(self.config.get("render_tier", DEFAULT_RENDER_TIER))
        if isinstance(saved, Mapping):
            norm = normalize_tuning_config(saved)
            if "render_tier" not in saved and cfg_tier != DEFAULT_RENDER_TIER:
                norm["render_tier"] = cfg_tier
            elif "render_tier" not in saved and bool(self.config.get("lite_performance_mode", False)):
                norm["render_tier"] = "flat"
            return norm
        fallback_tier = cfg_tier
        if fallback_tier == DEFAULT_RENDER_TIER and bool(self.config.get("lite_performance_mode", False)):
            fallback_tier = "flat"
        return normalize_tuning_config({"profile": DEFAULT_PROFILE, "overrides": {}, "render_tier": fallback_tier})

    def get_performance_tuning(
        self,
        *,
        client_hardware: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return resolved adaptive performance plan, hardware summary, presets & field specs."""
        raw = self._load_raw_tuning_config()
        return resolve_performance_plan(raw, client_hardware=client_hardware).to_payload()

    def update_performance_tuning(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Apply host limits independently of device-only render recommendations."""
        if self._normalize_scope(payload) != "private":
            raise PermissionError("群聊模式下禁止修改性能调优配置。")
        clean = validate_tuning_update(payload)
        with self._settings_lock:
            prev = self._load_raw_tuning_config()
            clean.setdefault("show_fps_overlay", bool(prev.get("show_fps_overlay", False)))
            clean.setdefault("render_tier", str(prev.get("render_tier") or DEFAULT_RENDER_TIER))
            plan = resolve_performance_plan(clean, client_hardware=clean.get("client_hardware"))
            host_plan = resolve_performance_plan(clean)
            persisted = {
                "profile": host_plan.selected_profile,
                "overrides": dict(clean.get("overrides") or {}),
                "show_fps_overlay": host_plan.show_fps_overlay,
                "render_tier": host_plan.render_tier,
            }
            previous_sqlite = self.storage.database_tuning()
            previous_disk = self.geo_gateway.disk_cache.max_disk_mb
            previous_limit = self.storage.tile_cache_max_mb
            candidate = {}
            try:
                applied = apply_server_tuning_hot(
                    host_plan, storage=self.storage, geo_gateway=self.geo_gateway, config=candidate,
                )
                with self.storage.transaction():
                    self.storage.save_setting(TUNING_SETTING_KEY, persisted)
                    self.storage.save_setting("render_tier", plan.render_tier)
                    self.storage.save_setting("lite_performance_mode", candidate["lite_performance_mode"])
            except BaseException:
                self.storage.restore_database_tuning(previous_sqlite)
                if self.geo_gateway.disk_cache.max_disk_mb != previous_disk:
                    self.geo_gateway.disk_cache.set_max_disk_mb(previous_disk)
                self.storage.tile_cache_max_mb = previous_limit
                raise
            self.config.update(candidate)
            host_status = self._persist_host_config({"render_tier": plan.render_tier})
        sync_warnings: list[str] = []
        if host_status == "pending":
            sync_warnings.append("性能设置已保存到本地，但尚未同步到宿主配置，重启后请核对渲染档位（render_tier）。")
        result = plan.to_payload()
        result.update(
            applied_server=applied,
            host_status=host_status,
            sync_warnings=sync_warnings,
            reload_required=(prev["render_tier"] == "text") != (plan.render_tier == "text"),
        )
        self.publish_sse_event("performance_tuning_updated", {
            "profile": plan.selected_profile, "render_tier": plan.render_tier,
            "show_fps_overlay": plan.show_fps_overlay, "reload_required": result["reload_required"],
        })
        return result

    def reset_performance_tuning(
        self,
        *,
        field_key: str = "",
        profile: str | None = None,
        client_hardware: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Reset one override field, clear all overrides on the current profile, or reset to auto."""
        raw = self._load_raw_tuning_config()
        if field_key:
            overrides = dict(raw.get("overrides") or {})
            overrides.pop(str(field_key).strip(), None)
            next_cfg = {
                "profile": raw.get("profile") or DEFAULT_PROFILE,
                "overrides": overrides,
                "show_fps_overlay": bool(raw.get("show_fps_overlay", False)),
                "render_tier": raw.get("render_tier") or DEFAULT_RENDER_TIER,
            }
        else:
            next_cfg = {
                "profile": DEFAULT_PROFILE,
                "overrides": {},
                "show_fps_overlay": bool(raw.get("show_fps_overlay", False)),
                "render_tier": DEFAULT_RENDER_TIER,
            }
        if client_hardware:
            next_cfg["client_hardware"] = dict(client_hardware)
        return self.update_performance_tuning(next_cfg)

    # ---------------------------------------- v3.4.0 Unified Expansion Pack Hub
    def list_expansion_packs(self) -> dict[str, Any]:
        return self.expansion_hub.list_catalog()

    def get_expansion_capabilities(self) -> dict[str, Any]:
        return self.expansion_hub.get_capabilities()

    async def start_expansion_pack_download(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "").strip()
        source_url = str(payload.get("source_url") or "").strip()
        expected_sha = str(payload.get("sha256") or payload.get("expected_sha256") or "").strip()
        return await self.expansion_hub.start_download(
            pack_id,
            source_url=source_url,
            expected_sha256=expected_sha,
        )

    def pause_expansion_pack_download(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "").strip()
        return self.expansion_hub.pause_download(pack_id)

    def cancel_expansion_pack_download(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        pack_id = str(payload.get("pack_id") or "").strip()
        return self.expansion_hub.cancel_download(pack_id)

    def import_expansion_pack_zip(
        self,
        *,
        pack_id: str,
        zip_bytes: bytes,
        filename: str = "",
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        res = self.expansion_hub.import_pack_zip(
            pack_id,
            zip_bytes,
            filename=filename,
            expected_sha256=expected_sha256,
        )
        self.publish_sse_event("expansion_packs_updated", res.get("capabilities") or {})
        return res

    def import_expansion_pack_file(
        self,
        *,
        pack_id: str,
        zip_path: Any,
        filename: str = "",
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        res = self.expansion_hub.import_pack_file(
            pack_id,
            zip_path,
            filename=filename,
            expected_sha256=expected_sha256,
        )
        self.publish_sse_event("expansion_packs_updated", res.get("capabilities") or {})
        return res

    def uninstall_expansion_pack(self, pack_id: str) -> dict[str, Any]:
        res = self.expansion_hub.uninstall_pack(pack_id)
        self.publish_sse_event("expansion_packs_updated", res.get("capabilities") or {})
        return res
