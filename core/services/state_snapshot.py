"""Runtime sub-helper: snapshot, timeline, virtual sync fields, bootstrap & live state assembly.

Mixin of :class:`core.map_service.MapCompanionService` (Strangler-Fig extraction).
Pure ``core/`` module: ZERO AstrBot / aiohttp / quart / bridges imports.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from .. import diagnostics
from ..public_scope import public_world, public_place, public_presence, public_snapshot
from ..fog_of_war import is_place_discovered, resolve_discovered_place_ids, visible_by_distance
from ..indoor_archetypes import VENUE_FURNITURE_TYPES
from ..room_sync import sanitize_daily_outfit
from ..weather_service import (
    diagnose_host_weather_match,
    get_local_time_info,
    normalize_weather_sync_mode,
    weather_for_phase,
    weather_info_from_host_snapshot,
)
from ..config_defaults import resolve_standalone_port
from ..photo_autonomy import enrich_photo_pin_dict, load_photo_pin_meta_map
from ..presence_fsm import build_scene_snapshot
from ..world_models import (
    IndoorSpace,
    PlaceNode,
    PresenceState,
    SceneSnapshot,
    TransitEdge,
    WeatherInfo,
    World,
)
from ..world_context_writer import format_room_atmosphere
from ..world_generator import CANONICAL_FURNITURE_TYPES
from ..world_editor import backdrop_revision, primary_home, world_revision
from .base import MapServiceBase
from .role_scope import current_scope, role_scoped


def _weather_location(context):
    location = (context or {}).get("location") or {}
    return location.get("available") and not location.get("stale") and location.get("freshness") == "fresh"


DEFAULT_SYNC_CAPABILITIES: tuple[str, ...] = (
    "role_identity.read",
    "role_context.read",
    "external_state.write",
    "room_state.sync",
)

DEFAULT_SYNC_CAPABILITY_SPECS: tuple[tuple[str, str, str], ...] = (
    ("role_identity.read", "角色头像", "同步伙伴头像与公开称呼"),
    ("role_context.read", "日程、天气与主题", "同步今日日程、当前活动、实况天气与小屋主题"),
    ("external_state.write", "地图位置回写", "将地图所在地点与房间同步回陪伴小屋对话上下文"),
    ("room_state.sync", "室内房间同步", "与陪伴小屋双向同步室内房间布局与风格"),
)

# Extended CEP v2 capabilities grouped by tier:
# - ``standard``: core interactive linkage available across both official 7.6.x & newer Cottage UIs
# - ``optional``: optional mobile GPS or host-version-dependent capabilities (never nag pure-QQ / legacy hosts)
# - ``autonomous``: proactive/delivery capabilities
# Tuple format: (capability_key, tier, zh_label, zh_description)
EXTENDED_LINKAGE_CAPABILITY_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("scene_chat.reply", "standard", "点哪聊哪 · 人设轻语", "在地图或室内点击地点时以伙伴真实人设轻声回复"),
    ("memory.sync", "standard", "双向记忆同步", "与「我会牢牢记住你」互通旅途足迹、地点回忆与永久里程碑"),
    ("image.generate", "standard", "复用小屋生图引擎", "直接复用陪伴主插件的角色参考图与绘景通道生成此刻场景"),
    ("artifacts.read", "standard", "自拍自动钉图", "将陪伴日常自拍与生活照自动钉入对应地点照片墙"),
    ("album.write", "standard", "场景画作同步相册", "将地图绘制的此刻场景画同步存入陪伴小屋图库"),
    ("role_activities.read", "standard", "伴随活动同频", "同步「一起看 / 玩游戏 / 直播」等实时活动状态，避免时空割裂"),
    ("device_context.read", "optional", "手机定位共鸣（移动端可选）", "连接手机端后读取位置与近况以计算实时距离与同频弧线；纯 QQ 用户无需开启"),
    ("afterglow.record", "optional", "旅途余韵回响（宿主可选）", "抵达新地点或结束出行后写入自然旅途余韵；部分旧版小屋暂未露出该开关，不影响基础与标准联动"),
    ("scene_chat.deliver", "autonomous", "轻语同步私聊", "将地图内「点哪聊哪」的互动轻语同步投递回私聊窗口"),
    ("proactive.signal", "autonomous", "旅途主动分享信号", "允许伙伴在抵达新地点时通过主插件主动节奏发起分享"),
    ("media_moment.submit", "autonomous", "到站留影自主分享", "允许伙伴在遵守频率上限的前提下将风景留影分享给你"),
    ("external_state.read", "autonomous", "读取扩展状态总线", "读取陪伴小屋外部扩展总线状态以便多插件协同"),
)

STANDARD_LINKAGE_CAPABILITIES: tuple[str, ...] = DEFAULT_SYNC_CAPABILITIES + tuple(
    key for key, tier, _, _ in EXTENDED_LINKAGE_CAPABILITY_SPECS if tier == "standard"
)
FULL_LINKAGE_CAPABILITIES: tuple[str, ...] = DEFAULT_SYNC_CAPABILITIES + tuple(
    key for key, _, _, _ in EXTENDED_LINKAGE_CAPABILITY_SPECS
)

LINKAGE_PRESETS: dict[str, dict[str, Any]] = {
    "basic": {
        "id": "basic",
        "label": "基础只读同步（4 项 · 同小屋推荐同频）",
        "description": "与陪伴小屋「勾选推荐同频」完全对齐：同步头像、今日日程、实况天气、小屋主题与室内房间。",
        "capabilities": list(DEFAULT_SYNC_CAPABILITIES),
    },
    "standard": {
        "id": "standard",
        "label": "标准陪伴联动（10 项 · 推荐）",
        "description": "在基础同频上解锁「点哪聊哪」、双向记忆里程碑、复用小屋画图、自拍钉图与活动同频（纯 QQ 与官方 7.6.x 均可一键满格）。",
        "capabilities": list(STANDARD_LINKAGE_CAPABILITIES),
    },
    "full": {
        "id": "full",
        "label": "完整自主旅途与移动定位（16 项）",
        "description": "包含全部标准联动能力，并按需开启手机定位共鸣、旅途余韵回响、轻语同步私聊与到站自主留影分享。",
        "capabilities": list(FULL_LINKAGE_CAPABILITIES),
    },
}

_LINKAGE_STATUS_LABELS: dict[str, str] = {
    "standalone": "独立运行模式",
    "pending_authorization": "已发现陪伴小屋 · 待开启同步",
    "partial": "已联动陪伴插件（部分未同步）",
    "full": "已联动陪伴插件",
}

_CAPABILITY_TIER_LABELS: dict[str, str] = {
    "standalone": "独立运行模式",
    "pending": "待开启授权",
    "partial_basic": "基础联动未完整",
    "basic": "基础已联动（进阶能力待解锁）",
    "standard": "标准陪伴联动已就绪",
    "full": "完整陪伴联动已就绪",
}


def _build_extended_capability_items(
    *,
    connected: bool,
    bound: bool,
    granted_set: set[str],
    unavailable_set: set[str],
    all_legacy_granted: bool = False,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key, tier, label, desc in EXTENDED_LINKAGE_CAPABILITY_SPECS:
        if not connected:
            st = "unavailable"
            ok_cap = False
        elif all_legacy_granted:
            st = "granted"
            ok_cap = True
        elif key in unavailable_set:
            st = "unavailable"
            ok_cap = False
        elif bound and key in granted_set:
            st = "granted"
            ok_cap = True
        else:
            st = "pending"
            ok_cap = False
        out.append({
            "key": key,
            "tier": tier,
            "optional": tier == "optional",
            "label": label,
            "description": desc,
            "granted": ok_cap,
            "status": st,
            "default_sync": False,
        })
    return out


def _multi_target_hint(reason: str) -> str:
    clean = str(reason or "").strip().lower()
    if clean == "ambiguous_target":
        return (
            "检测到陪伴小屋存在多个私聊通道（例如 QQ + Android App）或多个人设，"
            "系统已按安全策略暂停自动授权；请前往陪伴小屋扩展页勾选当前要联动的私聊账号，或在地图「私聊与群聊权限边界」设置中填写你的主人账号。"
        )
    if clean == "account_not_authorized":
        return "陪伴小屋尚未授权地图访问当前私聊窗口；前往小屋扩展页一键确认「标准陪伴联动」即可立即生效。"
    return ""


def derive_linkage_diagnostics(
    *,
    companion_connected: bool,
    bridge_tier: str = "",
    companion_permissions: Mapping[str, Any] | None = None,
    private_chat_binding: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Derive explicit 4-state ``linkage_status`` and per-capability diagnostics.

    States:
      - ``standalone``: companion bridge disconnected / not installed.
      - ``pending_authorization``: CEP v2 host registered, but 0 capabilities granted or unbound.
      - ``partial``: connected & bound (or Tier-0 readonly), with >=1 default capability missing.
      - ``full``: connected and all offered default sync capabilities active.
    """
    binding = private_chat_binding if isinstance(private_chat_binding, Mapping) else {}
    perms = companion_permissions if isinstance(companion_permissions, Mapping) else None
    raw_tier = str(bridge_tier or binding.get("bridge_tier") or "").strip().lower()
    connected = bool(companion_connected or binding.get("host_connected"))
    if not connected or raw_tier == "standalone":
        tier = "standalone"
        items = [
            {
                "key": key,
                "label": label,
                "description": desc,
                "granted": False,
                "status": "unavailable",
                "default_sync": True,
            }
            for key, label, desc in DEFAULT_SYNC_CAPABILITY_SPECS
        ]
        ext_items = _build_extended_capability_items(
            connected=False, bound=False, granted_set=set(), unavailable_set=set()
        )
        return "standalone", {
            "status": "standalone",
            "capability_tier": "standalone",
            "capability_tier_label": _CAPABILITY_TIER_LABELS["standalone"],
            "bridge_tier": tier,
            "connected": False,
            "authorized": False,
            "bound": False,
            "reason": "",
            "multi_target_hint": "",
            "label": _LINKAGE_STATUS_LABELS["standalone"],
            "default_capabilities": list(DEFAULT_SYNC_CAPABILITIES),
            "granted_count": 0,
            "total_default_count": len(DEFAULT_SYNC_CAPABILITIES),
            "missing_default_capabilities": list(DEFAULT_SYNC_CAPABILITIES),
            "capabilities": items,
            "extended_capabilities": ext_items,
            "all_granted_count": 0,
            "all_total_count": len(items) + len(ext_items),
            "missing_standard_capabilities": list(STANDARD_LINKAGE_CAPABILITIES),
            "missing_autonomous_capabilities": [
                k for k, t, _, _ in EXTENDED_LINKAGE_CAPABILITY_SPECS if t == "autonomous"
            ],
            "recommended_preset": "standard",
            "presets": LINKAGE_PRESETS,
        }

    if perms is not None:
        tier = raw_tier or "cep_v2"
        bound = bool(perms.get("bound"))
        reason = str(perms.get("reason") or "").strip()
        granted_set = {str(c).strip() for c in (perms.get("granted") or ()) if str(c).strip()}
        unavailable_set = {str(c).strip() for c in (perms.get("unavailable") or ()) if str(c).strip()}
        available_raw = perms.get("available")
        if available_raw:
            available_set = {str(c).strip() for c in available_raw if str(c).strip()}
            unavailable_set |= (set(FULL_LINKAGE_CAPABILITIES) - available_set - granted_set)
        items = []
        missing_defaults: list[str] = []
        offered_defaults = 0
        granted_defaults = 0
        for key, label, desc in DEFAULT_SYNC_CAPABILITY_SPECS:
            if key in unavailable_set:
                items.append({
                    "key": key,
                    "label": label,
                    "description": desc,
                    "granted": False,
                    "status": "unavailable",
                    "default_sync": True,
                })
                continue
            offered_defaults += 1
            is_granted = bound and (key in granted_set)
            if is_granted:
                granted_defaults += 1
            else:
                missing_defaults.append(key)
            items.append({
                "key": key,
                "label": label,
                "description": desc,
                "granted": is_granted,
                "status": "granted" if is_granted else "pending",
                "default_sync": True,
            })
        authorized = bool(bound and granted_set)
        if not authorized:
            status = "pending_authorization"
        elif not missing_defaults and offered_defaults > 0:
            status = "full"
        else:
            status = "partial"
        ext_items = _build_extended_capability_items(
            connected=True,
            bound=bound,
            granted_set=granted_set,
            unavailable_set=unavailable_set,
        )
        offered_ext = [it for it in ext_items if it["status"] != "unavailable"]
        granted_ext_count = sum(1 for it in ext_items if it["granted"])
        missing_standard = [
            it["key"]
            for it in (*items, *ext_items)
            if it["key"] in STANDARD_LINKAGE_CAPABILITIES and it["status"] == "pending"
        ]
        missing_autonomous = [
            it["key"]
            for it in ext_items
            if it["tier"] == "autonomous" and it["status"] == "pending"
        ]
        all_offered_total = offered_defaults + len(offered_ext)
        all_granted_total = granted_defaults + granted_ext_count
        host_capability_gaps: list[dict[str, str]] = []
        for it in (*items, *ext_items):
            if it["status"] == "unavailable":
                if it.get("optional"):
                    continue
                host_capability_gaps.append({
                    "key": it["key"],
                    "label": it["label"],
                    "kind": "host_unavailable",
                    "hint": f"宿主插件当前未开放「{it['label']}」({it['key']}) 能力，升级陪伴主插件即可启用。",
                })
            elif it["key"] in ("album.write", "proactive.signal") and it["status"] == "pending":
                host_capability_gaps.append({
                    "key": it["key"],
                    "label": it["label"],
                    "kind": "pending_grant",
                    "hint": f"尚未授权「{it['label']}」({it['key']})，在陪伴小屋扩展页勾选确认后即可生效。",
                })
        if not authorized:
            cap_tier = "pending"
        elif missing_defaults:
            cap_tier = "partial_basic"
        elif missing_standard:
            cap_tier = "basic"
        elif missing_autonomous:
            cap_tier = "standard"
        else:
            cap_tier = "full"
        return status, {
            "status": status,
            "capability_tier": cap_tier,
            "capability_tier_label": _CAPABILITY_TIER_LABELS[cap_tier],
            "bridge_tier": tier,
            "connected": True,
            "authorized": authorized,
            "bound": bound,
            "reason": reason,
            "multi_target_hint": _multi_target_hint(reason),
            "label": _LINKAGE_STATUS_LABELS[status],
            "default_capabilities": list(DEFAULT_SYNC_CAPABILITIES),
            "granted_count": granted_defaults,
            "total_default_count": len(DEFAULT_SYNC_CAPABILITIES),
            "missing_default_capabilities": missing_defaults,
            "capabilities": items,
            "extended_capabilities": ext_items,
            "host_capability_gaps": host_capability_gaps,
            "all_granted_count": all_granted_total,
            "all_total_count": all_offered_total or (len(items) + len(ext_items)),
            "missing_standard_capabilities": missing_standard,
            "missing_autonomous_capabilities": missing_autonomous,
            "recommended_preset": "standard" if missing_standard else ("full" if missing_autonomous else "full"),
            "presets": LINKAGE_PRESETS,
        }

    # Non-CEP-v2 connected tiers (tier0_readonly / cep_v1 / legacy_world_provider)
    tier = raw_tier or "cep_v1"
    if tier == "tier0_readonly":
        readonly_granted = {"role_context.read"}
        items = []
        missing_defaults = []
        for key, label, desc in DEFAULT_SYNC_CAPABILITY_SPECS:
            ok_cap = key in readonly_granted
            if not ok_cap:
                missing_defaults.append(key)
            items.append({
                "key": key,
                "label": label,
                "description": desc,
                "granted": ok_cap,
                "status": "granted" if ok_cap else "unavailable",
                "default_sync": True,
            })
        all_ext_unavailable = {key for key, _, _, _ in EXTENDED_LINKAGE_CAPABILITY_SPECS}
        ext_items = _build_extended_capability_items(
            connected=True,
            bound=False,
            granted_set=set(),
            unavailable_set=all_ext_unavailable,
        )
        return "partial", {
            "status": "partial",
            "capability_tier": "partial_basic",
            "capability_tier_label": _CAPABILITY_TIER_LABELS["partial_basic"],
            "bridge_tier": tier,
            "connected": True,
            "authorized": True,
            "bound": bool(binding.get("bound", False)),
            "reason": "tier0_readonly",
            "multi_target_hint": "",
            "label": _LINKAGE_STATUS_LABELS["partial"],
            "default_capabilities": list(DEFAULT_SYNC_CAPABILITIES),
            "granted_count": len(readonly_granted),
            "total_default_count": len(DEFAULT_SYNC_CAPABILITIES),
            "missing_default_capabilities": missing_defaults,
            "capabilities": items,
            "extended_capabilities": ext_items,
            "all_granted_count": len(readonly_granted),
            "all_total_count": len(items) + len(ext_items),
            "missing_standard_capabilities": [],
            "missing_autonomous_capabilities": [],
            "recommended_preset": "",
            "presets": LINKAGE_PRESETS,
        }

    items = [
        {
            "key": key,
            "label": label,
            "description": desc,
            "granted": True,
            "status": "granted",
            "default_sync": True,
        }
        for key, label, desc in DEFAULT_SYNC_CAPABILITY_SPECS
    ]
    ext_items = _build_extended_capability_items(
        connected=True,
        bound=True,
        granted_set=set(),
        unavailable_set=set(),
        all_legacy_granted=True,
    )
    return "full", {
        "status": "full",
        "capability_tier": "full",
        "capability_tier_label": _CAPABILITY_TIER_LABELS["full"],
        "bridge_tier": tier,
        "connected": True,
        "authorized": True,
        "bound": bool(binding.get("bound", True)),
        "reason": "",
        "multi_target_hint": "",
        "label": _LINKAGE_STATUS_LABELS["full"],
        "default_capabilities": list(DEFAULT_SYNC_CAPABILITIES),
        "granted_count": len(DEFAULT_SYNC_CAPABILITIES),
        "total_default_count": len(DEFAULT_SYNC_CAPABILITIES),
        "missing_default_capabilities": [],
        "capabilities": items,
        "extended_capabilities": ext_items,
        "all_granted_count": len(items) + len(ext_items),
        "all_total_count": len(items) + len(ext_items),
        "missing_standard_capabilities": [],
        "missing_autonomous_capabilities": [],
        "recommended_preset": "full",
        "presets": LINKAGE_PRESETS,
    }


class StateSnapshotMixin(MapServiceBase):
    """Runtime sub-helper: snapshot, timeline, virtual sync fields, bootstrap & live state assembly."""

    def _companion_context_pending_authorization(self) -> bool:
        """Return True when linked to companion via CEP v2 without ``role_context.read`` permission."""
        binding = self._private_chat_binding_info()
        connected = bool(self._companion_connected_fn()) or bool(binding.get("host_connected"))
        if not connected:
            return False
        perms = binding.get("permissions")
        if not isinstance(perms, Mapping):
            return False
        bound = bool(perms.get("bound"))
        granted = set(perms.get("granted") or ())
        return (not bound) or ("role_context.read" not in granted)

    def _resolve_room_sync_diagnostics(
        self,
        *,
        role_id: str,
        world_id: str = "",
        space_id: str = "",
        connected: bool = False,
        room_cap_granted: bool = False,
    ) -> dict[str, Any]:
        """Compute honest Cottage house-style sync diagnostics (green ONLY when ``revision > 0``)."""
        enabled = bool(
            self.config.get("enable_companion_bridge", True)
            and self.config.get("sync_cottage_house_style", True) is True
        )
        live_rev = 0
        live_style = ""
        live_dir = ""
        live_updated = ""
        status_fn = getattr(self, "_room_sync_status_fn", None)
        if callable(status_fn):
            eff_uid = str(current_scope()[0] or "").strip()
            try:
                try:
                    st = status_fn(role_id, user_id=eff_uid)
                except TypeError:
                    st = status_fn(role_id)
                if isinstance(st, Mapping):
                    live_rev = int(st.get("revision") or 0)
                    live_style = str(st.get("house_style") or "")
                    live_dir = str(st.get("direction") or "")
                    live_updated = str(st.get("updated_at") or "")
            except Exception:
                pass
        stored_rev = 0
        owner = self.private_owner(role_id)
        if owner and world_id and space_id:
            try:
                stored_rev = int(
                    self.storage.get_setting(f"cottage_revision:{owner}:{role_id}:{world_id}:{space_id}", 0) or 0
                )
            except (TypeError, ValueError):
                stored_rev = 0
        confirmed_rev = max(live_rev, stored_rev)
        confirmed = bool(connected and enabled and room_cap_granted and confirmed_rev > 0)
        eff_rev = confirmed_rev if confirmed else 0
        if not connected:
            st_code = "standalone"
        elif not enabled:
            st_code = "disabled"
        elif not room_cap_granted:
            st_code = "pending_permission"
        elif confirmed:
            st_code = "synced"
        else:
            st_code = "awaiting_cottage_receipt"
        return {
            "status": st_code,
            "confirmed": confirmed,
            "synced": confirmed,
            "revision": eff_rev,
            "confirmed_revision": eff_rev,
            "last_known_revision": confirmed_rev,
            "house_style": live_style if confirmed else "",
            "direction": live_dir if confirmed else "",
            "updated_at": live_updated if confirmed else "",
            "sync_scope": "house_style_only",
            "granted": bool(room_cap_granted),
            "capability_granted": bool(room_cap_granted),
        }

    def _resolve_linkage_state(
        self,
        *,
        is_group: bool,
        binding: Mapping[str, Any],
        permissions: Mapping[str, Any] | None,
        role_id: str = "",
        world_id: str = "",
        space_id: str = "",
    ) -> tuple[str, str, dict[str, Any] | None]:
        raw_connected = bool(self._companion_connected_fn()) or bool(binding.get("host_connected"))
        raw_tier = str(binding.get("bridge_tier") or "").strip()
        if is_group:
            return ("standalone" if not raw_connected else (raw_tier or "cep_v1")), "standalone", None
        status, diag = derive_linkage_diagnostics(
            companion_connected=raw_connected,
            bridge_tier=raw_tier,
            companion_permissions=permissions,
            private_chat_binding=binding,
        )
        granted_set = (
            {str(c).strip() for c in (permissions.get("granted") or ()) if str(c).strip()}
            if isinstance(permissions, Mapping)
            else set()
        )
        room_cap_granted = bool(
            diag["connected"]
            and (
                ("room_state.sync" in granted_set and bool(permissions.get("bound")))
                if isinstance(permissions, Mapping)
                else (diag["bridge_tier"] != "tier0_readonly")
            )
        )
        diag["room_sync"] = self._resolve_room_sync_diagnostics(
            role_id=role_id or self._primary_role_id(),
            world_id=world_id,
            space_id=space_id,
            connected=bool(diag["connected"]),
            room_cap_granted=room_cap_granted,
        )
        return diag["bridge_tier"], status, diag

    def clear_host_weather_cache(self) -> None:
        """Clear cached host weather observations so next snapshot re-evaluates fresh host/live weather."""
        with self._weather_observation_lock:
            self._cached_host_weather_by_place.clear()
        self.weather_service.note_change()

    def _effective_weather_sync_mode(self) -> str:
        return normalize_weather_sync_mode(self.config.get("weather_sync_mode", "auto_match"))

    def _resolve_host_weather_if_fresh(
        self,
        *,
        world: World,
        place: PlaceNode,
        eff_tz: str,
        companion_snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        allow_cached_host: bool = False,
    ) -> WeatherInfo | None:
        """Prefer fresh, policy-matched host weather snapshot (<= 90 min station TTL) for dual-end consistency."""
        if world.mode != "real":
            return None
        sync_mode = self._effective_weather_sync_mode()
        if sync_mode == "open_meteo_only":
            return None
        cache = self._cached_host_weather_by_place
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        raw_def_city = getattr(world, "default_city", None)
        home_city_name = (
            str(raw_def_city.get("name") or "").strip()
            if isinstance(raw_def_city, Mapping)
            else str(raw_def_city or "").strip()
        )
        cache_key = (self.private_owner(world.role_id), world.role_id, world.world_id, place.place_id,
                     place.city, place.lat, place.lng, eff_tz, sync_mode)
        host_w = companion_snapshot.get("weather") if isinstance(companion_snapshot, Mapping) else None
        with self._weather_observation_lock:
            cached = cache.get(cache_key)
            if cached and now >= datetime.fromisoformat(cached.valid_until):
                cache.pop(cache_key, None)
                self.weather_service.note_change()
                cached = None
            if not isinstance(host_w, Mapping) or not host_w:
                if cached and allow_cached_host:
                    phase = get_local_time_info(eff_tz, now)["solar_phase"]
                    return weather_for_phase(cached, phase)
                return None
        is_home_city = bool(
            (place.kind or "").strip().lower() == "home"
            or (place.fog_state or "").strip().lower() == "home"
            or (place.city and home_city_name and place.city.strip().lower() == home_city_name.lower())
        )
        resolved = weather_info_from_host_snapshot(
            host_w,
            place_city=place.city,
            place_name=place.name,
            place_id=place.place_id,
            place_timezone=place.timezone,
            place_lat=place.lat,
            place_lng=place.lng,
            home_city=home_city_name,
            is_home_city=is_home_city,
            tz_name=eff_tz,
            now_utc=now_utc,
            max_age_seconds=5400.0,
            sync_mode=sync_mode,
        )
        if resolved is not None:
            with self._weather_observation_lock:
                previous = cache.get(cache_key)
                if previous and previous.fetched_at > resolved.fetched_at:
                    return weather_for_phase(previous, resolved.solar_phase)
                if previous != resolved:
                    if cache_key not in cache and len(cache) >= 128:
                        cache.pop(next(iter(cache)))
                    cache[cache_key] = resolved
                    self.weather_service.note_change()
        return resolved

    @staticmethod
    def _weather_cache_key(world: World, place: PlaceNode, eff_tz: str) -> str:
        """Canonical Open-Meteo weather cache key shared across snapshot, settings, and spatial hooks."""
        return f"{world.role_id}:{world.world_id}:{place.place_id}:{eff_tz}"

    def _resolve_place_weather_sync(
        self,
        *,
        world: World,
        place: PlaceNode,
        eff_tz: str,
        companion_snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        skip_host_reentry: bool = False,
        scope_kind: str = "private",
    ) -> WeatherInfo:
        is_group = str(scope_kind or "private").strip().lower() == "group"
        comp_snap = (
            {}
            if is_group
            else (
                dict(companion_snapshot)
                if isinstance(companion_snapshot, Mapping)
                else ({} if skip_host_reentry else self._get_companion_snapshot_safe(role_id=world.role_id))
            )
        )
        host_w = (
            None
            if is_group
            else self._resolve_host_weather_if_fresh(
                world=world,
                place=place,
                eff_tz=eff_tz,
                companion_snapshot=comp_snap,
                now_utc=now_utc,
                allow_cached_host=skip_host_reentry,
            )
        )
        return (
            host_w
            or self.weather_service.get_weather_sync(
                lat=place.lat,
                lng=place.lng,
                tz_name=eff_tz,
                city=place.city or ("" if (place.kind or "").strip().lower() in ("", "wishlist") or not place.place_id else place.name),
                world_mode=world.mode,
                cache_key=self._weather_cache_key(world, place, eff_tz),
                now_utc=now_utc,
            )
        )

    async def _resolve_place_weather_async(
        self,
        *,
        world: World,
        place: PlaceNode,
        eff_tz: str,
        companion_snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        force_refresh: bool = False,
        scope_kind: str = "private",
    ) -> WeatherInfo:
        is_group = str(scope_kind or "private").strip().lower() == "group"

        def _resolve_host_weather_worker() -> WeatherInfo | None:
            comp_snap = (
                dict(companion_snapshot)
                if isinstance(companion_snapshot, Mapping)
                else self._get_companion_snapshot_safe(role_id=world.role_id)
            )
            return self._resolve_host_weather_if_fresh(
                world=world,
                place=place,
                eff_tz=eff_tz,
                companion_snapshot=comp_snap,
                now_utc=now_utc,
            )

        host_w = None if is_group else await asyncio.to_thread(_resolve_host_weather_worker)
        if host_w is not None:
            return host_w
        return await self.weather_service.get_weather(
            lat=place.lat,
            lng=place.lng,
            tz_name=eff_tz,
            city=place.city or ("" if (place.kind or "").strip().lower() in ("", "wishlist") or not place.place_id else place.name),
            world_mode=world.mode,
            cache_key=self._weather_cache_key(world, place, eff_tz),
            now_utc=now_utc,
            force_refresh=force_refresh,
        )

    def _sanitize_group_context(
        self,
        world: World,
        presence: PresenceState,
        place: PlaceNode,
    ) -> tuple[PresenceState, PlaceNode, bool]:
        """Sanitize group-scoped presence, wishlist place, and wishlist transit BEFORE tz/weather/engine/snapshot resolution."""
        is_wishlist = (place.kind or "").strip().lower() == "wishlist"
        raw_def_city = getattr(world, "default_city", None)
        raw_def_center = getattr(world, "default_center", None)
        def_lat = (
            raw_def_city.get("lat")
            if isinstance(raw_def_city, Mapping) and raw_def_city.get("lat") is not None
            else (raw_def_center.get("lat") if isinstance(raw_def_center, Mapping) else None)
        )
        def_lng = (
            raw_def_city.get("lng")
            if isinstance(raw_def_city, Mapping) and raw_def_city.get("lng") is not None
            else (raw_def_center.get("lng") if isinstance(raw_def_center, Mapping) else None)
        )
        try:
            safe_lat = float(def_lat) if def_lat is not None else 0.0
            safe_lng = float(def_lng) if def_lng is not None else 0.0
        except (TypeError, ValueError):
            safe_lat, safe_lng = 0.0, 0.0
        def_tz = (
            str(raw_def_city.get("timezone") or "").strip()
            if isinstance(raw_def_city, Mapping)
            else ""
        ) or str(self.config.get("default_timezone") or "Asia/Shanghai").strip() or "Asia/Shanghai"

        transit_has_wishlist = is_wishlist
        raw_transit = presence.transit if isinstance(presence.transit, Mapping) else None
        if raw_transit is not None and not transit_has_wishlist:
            for ep_key in ("from_place_id", "to_place_id"):
                ep_pid = str(raw_transit.get(ep_key) or "").strip()
                if not ep_pid:
                    continue
                try:
                    ep_pl = self.storage.get_place(world.world_id, ep_pid)
                except Exception:
                    ep_pl = None
                if ep_pl is not None and (ep_pl.kind or "").strip().lower() == "wishlist":
                    transit_has_wishlist = True
                    break

        safe_presence = replace(
            presence,
            co_present=False,
            co_present_expires_at="",
            presence_mode="observing",
            activity="正在路上" if presence.state == "commuting" else "停留中",
            status_line="",
            custom_mood_note="",
            last_slice_text="",
            pending_arrival_prompt=None,
            queued_next_place_id=None,
            queue_revision="",
        )
        if transit_has_wishlist and raw_transit is not None:
            safe_presence = replace(
                safe_presence,
                transit=None,
                current_lat=safe_lat,
                current_lng=safe_lng,
            )
        safe_place = place
        if is_wishlist:
            safe_place = replace(
                place,
                place_id="",
                name="旅途中",
                kind="",
                city="",
                region_name="",
                summary="",
                subtitle="",
                visual_brief="",
                backdrop_key="",
                backdrop_url="",
                indoor_or_outdoor="outdoor",
                tags=[],
                canvas_x=0.5,
                canvas_y=0.5,
                lat=safe_lat,
                lng=safe_lng,
                timezone=def_tz,
                indoor_space_id=None,
            )
            safe_presence = replace(
                safe_presence,
                current_place_id="",
                room_id=None,
                current_lat=safe_lat,
                current_lng=safe_lng,
            )
        return safe_presence, safe_place, is_wishlist

    @role_scoped
    def get_weather_sync_diagnostics(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        companion_snapshot: Mapping[str, Any] | None = None,
        active_weather: Mapping[str, Any] | WeatherInfo | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Build plain-Chinese Weather Sync diagnostics for the Map UI & linkage card."""
        is_group = str(scope or "private").strip().lower() == "group"
        rid, world, presence, place = self.resolve_active_context(
            role_id=role_id, world_id=world_id, auto_advance_commute=False
        )
        is_wishlist_place = (place.kind or "").strip().lower() == "wishlist"
        if is_group:
            presence, place, is_wishlist_place = self._sanitize_group_context(world, presence, place)
        comp_snap = (
            {}
            if is_group
            else (
                dict(companion_snapshot)
                if isinstance(companion_snapshot, Mapping)
                else (self._get_companion_snapshot_safe(role_id=rid) or {})
            )
        )
        eff_tz = self._resolve_role_display_timezone(
            place,
            snapshot=comp_snap,
            is_group=is_group,
        )
        sync_mode = self._effective_weather_sync_mode()
        mode_labels = {
            "auto_match": "智能同城同步（同城/25km 内自动与陪伴小屋一致）",
            "follow_companion": "始终跟随陪伴小屋天气",
            "open_meteo_only": "仅用地图独立实时天气（Open-Meteo）",
        }
        w_dict: dict[str, Any]
        if isinstance(active_weather, WeatherInfo):
            w_dict = active_weather.to_dict()
        elif isinstance(active_weather, Mapping):
            w_dict = dict(active_weather)
        else:
            w_obj = self._resolve_place_weather_sync(
                world=world,
                place=place,
                eff_tz=eff_tz,
                companion_snapshot=comp_snap,
                scope_kind="group" if is_group else "private",
            )
            w_dict = w_obj.to_dict()

        src_raw = str(w_dict.get("source") or "fallback").strip().lower()
        if src_raw.startswith("host"):
            src_code = "host"
            src_label = "与陪伴小屋同源"
        elif src_raw == "open-meteo:stale_cache":
            src_code = "live"
            src_label = "沿用近期实况缓存 (Open-Meteo)"
        elif "open-meteo" in src_raw or src_raw == "live":
            src_code = "live"
            src_label = "地图实时天气 (Open-Meteo)"
        else:
            src_code = "fallback"
            src_label = "离线气候估算"

        if is_group:
            return {
                "mode": sync_mode,
                "mode_label": mode_labels.get(sync_mode, sync_mode),
                "active_source": src_raw,
                "active_source_code": src_code,
                "active_source_label": src_label,
                "active_condition": str(w_dict.get("condition") or ""),
                "active_temperature_c": w_dict.get("temperature_c"),
                "map_city": "" if is_wishlist_place else str(place.city or place.name or ""),
                "world_mode": world.mode,
            }

        binding = self._private_chat_binding_info()
        perms = binding.get("permissions") if isinstance(binding.get("permissions"), Mapping) else None
        connected = bool(self._companion_connected_fn()) or bool(binding.get("host_connected"))
        granted_set = {str(c).strip() for c in (perms.get("granted") or ()) if str(c).strip()} if perms else set()
        context_granted = bool(
            connected and (bool(perms.get("bound")) and "role_context.read" in granted_set if perms else True)
        )
        raw_def_city = getattr(world, "default_city", None)
        home_city_name = (
            str(raw_def_city.get("name") or "").strip()
            if isinstance(raw_def_city, Mapping)
            else str(raw_def_city or "").strip()
        )
        is_home_city = bool(
            (place.kind or "").strip().lower() == "home"
            or (place.fog_state or "").strip().lower() == "home"
            or (place.city and home_city_name and place.city.strip().lower() == home_city_name.lower())
        )
        host_w = comp_snap.get("weather") if isinstance(comp_snap.get("weather"), Mapping) else None
        match_diag = diagnose_host_weather_match(
            host_w,
            place_city=place.city,
            place_name=place.name,
            place_id=place.place_id,
            place_timezone=place.timezone,
            place_lat=place.lat,
            place_lng=place.lng,
            home_city=home_city_name,
            is_home_city=is_home_city,
            tz_name=eff_tz,
            max_age_seconds=5400.0,
            sync_mode=sync_mode,
            world_mode=world.mode,
        )

        if world.mode != "real":
            match_status = "virtual_world"
            status_badge = "虚拟世界气候"
            diagnosis_zh = match_diag["reason_zh"]
        elif sync_mode == "open_meteo_only":
            match_status = "open_meteo_only"
            status_badge = "独立实时天气" if src_code == "live" else "离线气候估算"
            diagnosis_zh = (
                match_diag["reason_zh"]
                if src_code == "live"
                else "当前设为独立 Open-Meteo 天气，但暂未连上气象接口，已暂用离线估算；请检查网络/代理后点「立即同步并测试」。"
            )
        elif not connected:
            match_status = "companion_disconnected"
            status_badge = "独立运行 · 实时天气" if src_code == "live" else "独立运行 · 离线估算"
            diagnosis_zh = (
                "当前未连接陪伴小屋，地图正在使用免费免密钥 Open-Meteo 实时天气。"
                if src_code == "live"
                else "当前未连接陪伴小屋且未能访问 Open-Meteo，已暂用离线气候估算；可在下方代理设置填好网络代理后点「立即同步并测试」。"
            )
        elif not context_granted:
            match_status = "permission_missing"
            status_badge = "待开启小屋授权"
            diagnosis_zh = "已发现陪伴小屋，但尚未授权「日程、天气与主题 (role_context.read)」；请先前往陪伴小屋「行动 → 外部插件授权」勾选确认。"
        elif match_diag["matched"] and src_code == "host":
            match_status = "synced_from_companion"
            status_badge = "已与陪伴小屋同步"
            diagnosis_zh = match_diag["reason_zh"]
        elif match_diag["code"] == "city_mismatch":
            match_status = "city_mismatch"
            status_badge = "跨城未覆盖（可一键跟随）"
            diagnosis_zh = match_diag["reason_zh"]
        elif match_diag["code"] == "station_mismatch":
            match_status = "station_mismatch"
            status_badge = "绑定站点不同（可一键跟随）"
            diagnosis_zh = match_diag["reason_zh"]
        elif match_diag["code"] == "no_host_weather":
            match_status = "host_weather_empty"
            status_badge = "小屋暂无实况缓存"
            diagnosis_zh = match_diag["reason_zh"]
        elif match_diag["code"] == "host_weather_stale":
            match_status = "host_weather_stale"
            status_badge = "小屋天气缓存已过期"
            diagnosis_zh = match_diag["reason_zh"]
        elif src_code == "live":
            match_status = "live_open_meteo"
            status_badge = "地图实时天气"
            diagnosis_zh = (
                "本次已使用地图内置 Open-Meteo 实时天气。"
                if match_diag["matched"]
                else (match_diag["reason_zh"] or "当前使用地图内置 Open-Meteo 实时天气。")
            )
        else:
            match_status = "offline_fallback"
            status_badge = "离线气候估算"
            diagnosis_zh = (
                "暂未采用陪伴天气且 Open-Meteo 未响应，已暂用离线估算；请检查网络或代理后重试。"
                if match_diag["matched"]
                else (match_diag["reason_zh"] or "暂未收到陪伴天气且 Open-Meteo 未响应，已暂用离线估算；请检查网络或代理后重试。")
            )

        return {
            "mode": sync_mode,
            "mode_label": mode_labels.get(sync_mode, sync_mode),
            "active_source": src_raw,
            "active_source_code": src_code,
            "active_source_label": src_label,
            "active_condition": str(w_dict.get("condition") or ""),
            "active_temperature_c": w_dict.get("temperature_c"),
            "active_fetched_at": str(w_dict.get("fetched_at") or ""),
            "active_valid_until": str(w_dict.get("valid_until") or ""),
            "map_city": str(place.city or home_city_name or place.name or ""),
            "map_place_name": str(place.name or ""),
            "map_timezone": eff_tz,
            "world_mode": world.mode,
            "companion_connected": connected,
            "context_permission_granted": context_granted,
            "host_weather_present": bool(host_w),
            "host_location": match_diag["host_location"],
            "host_provider": match_diag["host_provider"],
            "host_condition": match_diag["host_condition"],
            "host_temperature_c": match_diag["host_temperature_c"],
            "host_observed_at": match_diag["host_observed_at"],
            "host_age_minutes": match_diag["host_age_minutes"],
            "distance_km": match_diag["distance_km"],
            "match_status": match_status,
            "match_code": match_diag["code"],
            "status_badge": status_badge,
            "diagnosis_zh": diagnosis_zh,
            "can_switch_follow_companion": bool(
                match_status in ("city_mismatch", "station_mismatch") and sync_mode == "auto_match"
            ),
            "needs_cottage_auth": bool(match_status == "permission_missing"),
        }

    @role_scoped
    async def sync_weather_now(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        mode: str | None = None,
        force_open_meteo: bool = False,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Force-refresh weather from Companion snapshot and/or Open-Meteo and return live diagnostics."""
        if str(scope or "private").strip().lower() != "private":
            raise PermissionError("仅私聊主人窗口可以手动同步与调整天气。")
        if mode is not None and str(mode).strip():
            raw_mode = str(mode).strip().lower()
            if raw_mode not in ("auto_match", "follow_companion", "open_meteo_only"):
                raise ValueError(
                    f"不支持的天气同步策略：{raw_mode}（可选 auto_match / follow_companion / open_meteo_only）。"
                )
            norm_mode = normalize_weather_sync_mode(raw_mode)
            if norm_mode != self._effective_weather_sync_mode():
                patch: dict[str, Any] = {"weather_sync_mode": norm_mode, "scope": "private"}
                if world_id:
                    patch["world_id"] = world_id
                if role_id:
                    patch["role_id"] = role_id
                await self.update_settings(patch, skip_weather_warmup=True)

        self.clear_host_weather_cache()
        self.weather_service.invalidate_active_cache()

        def _load_fresh_ctx():
            r_id, w, pres, pl = self.resolve_active_context(role_id=role_id, world_id=world_id)
            snap_c = self._get_companion_snapshot_safe(role_id=r_id)
            tz_name = self._resolve_role_display_timezone(pl, snapshot=snap_c)
            return r_id, w, pres, pl, snap_c, tz_name

        rid, world, presence, place, comp_snap, eff_tz = await asyncio.to_thread(_load_fresh_ctx)
        w_info: WeatherInfo
        if force_open_meteo:
            w_info = await self.weather_service.get_weather(
                lat=place.lat,
                lng=place.lng,
                tz_name=eff_tz,
                city=place.city or place.name,
                world_mode=world.mode,
                cache_key=self._weather_cache_key(world, place, eff_tz),
                force_refresh=True,
            )
        else:
            w_info = await self._resolve_place_weather_async(
                world=world,
                place=place,
                eff_tz=eff_tz,
                companion_snapshot=comp_snap,
                force_refresh=True,
            )

        snapshot = await asyncio.to_thread(
            self._build_snapshot_sync,
            world=world,
            presence=presence,
            place=place,
            weather=w_info,
            scope_kind="private",
            companion_snapshot=comp_snap,
        )
        diag = await asyncio.to_thread(
            self.get_weather_sync_diagnostics,
            role_id=rid,
            world_id=world.world_id,
            scope="private",
            companion_snapshot=comp_snap,
            active_weather=w_info,
        )
        self._schedule_broadcast(
            "scene_update",
            {
                "role_id": rid,
                "world_id": world.world_id,
                "scene_snapshot": snapshot.to_dict(),
                "weather_diagnostics": diag,
                "reason": "weather_sync",
            },
        )
        pub_cfg = await asyncio.to_thread(self._config_for_world, world, "private")
        synced_from_companion = str(w_info.source or "").lower().startswith("host")
        return {
            "ok": True,
            "synced_from_companion": synced_from_companion,
            "weather": w_info.to_dict(),
            "weather_diagnostics": diag,
            "scene_snapshot": snapshot.to_dict(),
            "config": pub_cfg,
            "message": diag.get("diagnosis_zh") or "天气已刷新。",
        }

    def _build_snapshot_sync(
        self,
        *,
        world: World,
        presence: PresenceState,
        place: PlaceNode,
        weather: WeatherInfo | None = None,
        user_weather: WeatherInfo | None = None,
        scope_kind: str = "private",
        companion_snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        skip_host_reentry: bool = False,
        compact: bool = False,
    ) -> SceneSnapshot:
        is_group = (scope_kind or "private").strip().lower() == "group"
        if is_group:
            presence, place, _ = self._sanitize_group_context(world, presence, place)
        comp_snap = (
            {}
            if is_group
            else (
                dict(companion_snapshot)
                if isinstance(companion_snapshot, Mapping)
                else ({} if skip_host_reentry else self._get_companion_snapshot_safe(role_id=world.role_id))
            )
        )
        eff_tz = self._resolve_role_display_timezone(
            place,
            snapshot=comp_snap,
            skip_host_reentry=skip_host_reentry,
            is_group=is_group,
        )
        eff_now_ts = now_utc.timestamp() if isinstance(now_utc, datetime) else None
        sleep_state = self._resolve_sleep_state(
            world.role_id, snapshot=comp_snap, now_ts=eff_now_ts, observe_only=True,
        )
        host_w = (
            None
            if is_group or weather is not None
            else self._resolve_host_weather_if_fresh(
                world=world,
                place=place,
                eff_tz=eff_tz,
                companion_snapshot=comp_snap,
                now_utc=now_utc,
                allow_cached_host=skip_host_reentry,
            )
        )
        w_info = (
            weather
            or host_w
            or self.weather_service.get_weather_sync(
                lat=place.lat,
                lng=place.lng,
                tz_name=eff_tz,
                city=place.city or ("" if (place.kind or "").strip().lower() in ("", "wishlist") or not place.place_id else place.name),
                world_mode=world.mode,
                cache_key=self._weather_cache_key(world, place, eff_tz),
                now_utc=now_utc,
            )
        )
        indoor = None if compact and not place.indoor_space_id else self._resolve_indoor_for_place(world.world_id, place)
        all_places = [place] if compact else self._visible_places(world.world_id, is_group=is_group)
        discovered_ids = resolve_discovered_place_ids(
            all_places,
            existing_ids=world.discovered_place_ids,
            current_place_id=place.place_id,
        )
        world_with_disc = (
            world
            if list(world.discovered_place_ids) == discovered_ids
            else replace(world, discovered_place_ids=discovered_ids)
        )
        undiscovered_count = sum(
            1
            for p in all_places
            if not is_place_discovered(
                p,
                world_familiarity=world_with_disc.world_familiarity,
                discovered_place_ids=discovered_ids,
            )
        )
        queued_name: str | None = None
        if presence.queued_next_place_id:
            qp = next((p for p in all_places if p.place_id == presence.queued_next_place_id), None)
            queued_name = qp.name if qp else presence.queued_next_place_id
        logs = [] if (compact or (is_group and not place.place_id)) else self.storage.list_journey_logs(
            world.world_id,
            place_id=place.place_id,
            limit=20,
            include_private=(not is_group),
        )
        messages = [] if is_group or compact else self.storage.list_scene_messages(
            world.world_id, role_id=world.role_id, place_id=place.place_id, limit=30,
        )

        live_ctx = None if is_group else self._active_user_live_context()
        user_home = None if is_group else self._user_home_dict()
        eff_user_tz = str(
            (user_home or {}).get("timezone")
            or self.config.get("user_home_timezone")
            or "Asia/Shanghai"
        )
        eligible = _weather_location(live_ctx)
        u_weather = user_weather if eligible else None
        if not compact and not is_group and u_weather is None and eligible:
            u_loc = live_ctx["location"]
            u_weather = self.weather_service.get_weather_sync(
                lat=round(float(u_loc["lat"]), 2),
                lng=round(float(u_loc["lng"]), 2),
                tz_name=eff_user_tz,
                city=str(u_loc.get("city") or ""),
                world_mode="real",
                cache_key=f"user_live:{round(float(u_loc['lat']), 2)}:{round(float(u_loc['lng']), 2)}",
            )

        snap = build_scene_snapshot(
            world=world_with_disc,
            place=place,
            presence=presence,
            weather=w_info,
            logs=logs,
            messages=messages,
            indoor_space=indoor,
            user_home=user_home,
            user_live_context=live_ctx,
            user_weather=u_weather,
            scope_kind=scope_kind,
            role_timezone_mode=self._effective_timezone_mode(skip_host_reentry=(skip_host_reentry or is_group)),
            fallback_user_timezone=eff_user_tz,
            queued_next_place_name=queued_name,
            undiscovered_place_count=undiscovered_count,
            live_mood=None if skip_host_reentry or is_group else self._resolve_live_mood(world.role_id),
            now_utc=now_utc,
            effective_timezone_override=eff_tz,
            sleep_state=sleep_state,
        )
        if compact:
            return snap
        av_meta = self._avatar_meta(role_id=world.role_id, role_name=world.role_name)
        if isinstance(snap.character_layer, dict):
            if av_meta.get("image_url"):
                snap.character_layer["avatar_url"] = av_meta["image_url"]
            snap.character_layer["avatar_source"] = av_meta.get("source", "monogram")
            snap.character_layer["avatar_mode"] = av_meta.get("mode", "auto_sync")
            snap.character_layer["avatar_etag"] = av_meta.get("etag", "")
            snap.character_layer["avatar_has_image"] = bool(av_meta.get("has_image", False))
        return snap

    async def _build_snapshot_async(
        self,
        *,
        world: World,
        presence: PresenceState,
        place: PlaceNode,
        scope_kind: str = "private",
        companion_snapshot: Mapping[str, Any] | None = None,
        now_utc: datetime | None = None,
        observe_only: bool = False,
        compact: bool = False,
    ) -> SceneSnapshot:
        is_group = (scope_kind or "private").strip().lower() == "group"

        def _resolve_comp_and_tz() -> tuple[
            PresenceState,
            PlaceNode,
            dict[str, Any],
            str,
            WeatherInfo | None,
            dict[str, Any] | None,
            dict[str, Any] | None,
        ]:
            eff_presence, eff_place = presence, place
            if is_group:
                eff_presence, eff_place, _ = self._sanitize_group_context(
                    world, eff_presence, eff_place
                )
            snap_c = (
                {}
                if is_group
                else (
                    dict(companion_snapshot)
                    if isinstance(companion_snapshot, Mapping)
                    else self._get_companion_snapshot_safe(role_id=world.role_id)
                )
            )
            tz_name = self._resolve_role_display_timezone(eff_place, snapshot=snap_c)
            host_w = (
                None
                if is_group
                else self._resolve_host_weather_if_fresh(
                    world=world,
                    place=eff_place,
                    eff_tz=tz_name,
                    companion_snapshot=snap_c,
                    now_utc=now_utc,
                )
            )
            l_ctx = None if (compact or is_group) else self._active_user_live_context()
            u_home = None if (compact or is_group) else self._user_home_dict()
            return eff_presence, eff_place, snap_c, tz_name, host_w, l_ctx, u_home

        presence, place, comp_snap, eff_tz, host_weather, live_ctx, user_home = await asyncio.to_thread(
            _resolve_comp_and_tz
        )
        role_weather_coro = (
            None
            if host_weather is not None
            else self.weather_service.get_weather(
                lat=place.lat,
                lng=place.lng,
                tz_name=eff_tz,
                city=place.city or ("" if (place.kind or "").strip().lower() in ("", "wishlist") or not place.place_id else place.name),
                world_mode=world.mode,
                cache_key=self._weather_cache_key(world, place, eff_tz),
                now_utc=now_utc,
            )
        )
        user_weather_coro = None
        if not compact and not is_group:
            eff_user_tz = str(
                (user_home or {}).get("timezone")
                or self.config.get("user_home_timezone")
                or "Asia/Shanghai"
            )
            if _weather_location(live_ctx):
                u_loc = live_ctx["location"]
                user_weather_coro = self.weather_service.get_weather(
                    lat=round(float(u_loc["lat"]), 2),
                    lng=round(float(u_loc["lng"]), 2),
                    tz_name=eff_user_tz,
                    city=str(u_loc.get("city") or ""),
                    world_mode="real",
                    cache_key=f"user_live:{round(float(u_loc['lat']), 2)}:{round(float(u_loc['lng']), 2)}",
                )

        if host_weather is not None:
            w_info = host_weather
            u_weather = await user_weather_coro if user_weather_coro is not None else None
        elif user_weather_coro is not None:
            w_info, u_weather = await asyncio.gather(role_weather_coro, user_weather_coro)
        else:
            w_info = await role_weather_coro
            u_weather = None

        if not observe_only and not is_group and w_info.source != "fallback":
            await asyncio.to_thread(self._record_weather_shift, world, place, w_info)

        return await asyncio.to_thread(
            self._build_snapshot_sync,
            world=world,
            presence=presence,
            place=place,
            weather=w_info,
            user_weather=u_weather,
            scope_kind=scope_kind,
            companion_snapshot=comp_snap,
            now_utc=now_utc, compact=compact,
        )

    def _record_weather_shift(self, world: World, place: PlaceNode, weather: WeatherInfo) -> None:
        """Only advance the observation cursor after any resulting candidate is durable."""
        key = (world.role_id, world.world_id, place.place_id)
        with self._weather_candidate_lock:
            prior = self._last_weather_codes.get(key)
            if prior and prior[0] >= weather.fetched_at:
                return
            if prior and prior[1] != weather.code and weather.code in (
                "snow_light", "snow", "rain", "rain_heavy", "storm", "thunderstorm",
            ):
                candidate = self.encounter_engine.build_proactive_candidate(
                    role_id=world.role_id, event_type="weather_shift", place=place, weather=weather,
                )
                if candidate is not None:
                    self.storage.add_proactive_candidate(candidate, world_id=world.world_id)
            self._last_weather_codes[key] = (weather.fetched_at, weather.code)

    def _build_timeline(self, world: World, presence: PresenceState, *, include_private: bool = True) -> dict[str, Any]:
        logs = self.storage.list_journey_logs(world.world_id, limit=40, include_private=include_private)
        places = self._visible_places(world.world_id, is_group=not include_private)
        current = next((p for p in places if p.place_id == presence.current_place_id), None)
        if current:
            places = visible_by_distance(
                places, current, world_mode=world.mode, familiarity=world.world_familiarity,
                discovered_place_ids=world.discovered_place_ids, public=not include_private,
            )
        if not include_private or world.world_familiarity == "fog_explore":
            allowed = {p.place_id for p in places}
            logs = [log for log in logs if log.place_id in allowed]
        yesterday = [l.to_dict() for l in logs if l.day_offset < 0]
        today = [l.to_dict() for l in logs if l.day_offset == 0]
        tomorrow = [l.to_dict() for l in logs if l.day_offset > 0]
        if not tomorrow and places:
            level = int(self.config.get("commute_realism_level", world.realism_level or 1))
            if level >= 3:
                planned = self.routing_engine.build_three_day_schedule(
                    places, presence.current_place_id, role_name=world.role_name
                )
                tomorrow = [
                    {
                        "log_id": f"plan_{idx}",
                        "place_id": item["place_id"],
                        "place_name": item["place_name"],
                        "day_offset": 1,
                        "time_label": item["time_label"],
                        "summary": item["activity"],
                        "weather_summary": "",
                        "slice_text": "",
                    }
                    for idx, item in enumerate(planned)
                    if item["day_offset"] > 0
                ]
            else:
                other = next((p for p in places if p.place_id != presence.current_place_id), places[0])
                tomorrow = [
                    {
                        "log_id": "plan_next_1",
                        "place_id": other.place_id,
                        "place_name": other.name,
                        "day_offset": 1,
                        "time_label": "10:30",
                        "summary": f"计划前往{other.name}走走",
                        "weather_summary": "",
                        "slice_text": "",
                    }
                ]
        return {
            "yesterday": yesterday,
            "today": today,
            "tomorrow": tomorrow,
            "items": [l.to_dict() for l in logs],
        }

    def _build_virtual_sync_fields(
        self,
        *,
        world: World,
        places: list[PlaceNode],
        edges: list[TransitEdge],
        indoor_spaces: list[IndoorSpace],
        presence: PresenceState,
    ) -> dict[str, Any]:
        """Build unified PC + Android virtual-world & indoor sync contract fields."""
        world_mode = "real_earth" if world.mode == "real" else "virtual"
        vec = world.vector_map if isinstance(world.vector_map, Mapping) else {}
        bmode = str(vec.get("backdrop_mode") or "vector").strip().lower()
        bkey = str(vec.get("backdrop_cache_key") or vec.get("custom_backdrop_key") or vec.get("ai_backdrop_key") or "").strip()
        burl = str(vec.get("backdrop_image_url") or vec.get("custom_backdrop_url") or vec.get("ai_backdrop_url") or "").strip()
        world_map_image_url = ""
        if bmode != "vector" and (bkey or burl):
            ver_tag = f"&v={bkey}" if bkey else ""
            world_map_image_url = f"/api/world/map-image?world_id={world.world_id}{ver_tag}"

        discovered_ids = set(
            resolve_discovered_place_ids(
                places,
                existing_ids=world.discovered_place_ids,
                current_place_id=presence.current_place_id,
            )
        )
        home_id = primary_home(world, places)
        nodes = [
            {
                "place_id": p.place_id,
                "name": p.name,
                "city": p.city,
                "kind": p.kind,
                "x_pct": round(float(p.canvas_x), 4),
                "y_pct": round(float(p.canvas_y), 4),
                "lat": p.lat,
                "lng": p.lng,
                "fog_state": p.fog_state,
                "discovered": is_place_discovered(
                    p,
                    world_familiarity=world.world_familiarity,
                    discovered_place_ids=discovered_ids,
                ),
                "is_home": p.place_id == home_id,
                "is_current": p.place_id == presence.current_place_id,
                "indoor_space_id": p.indoor_space_id or "",
                "summary": p.summary,
            }
            for p in places
        ]
        routes = [
            {
                "edge_id": e.edge_id,
                "from_place_id": e.from_place_id,
                "to_place_id": e.to_place_id,
                "mode": e.mode,
                "duration_minutes": e.duration_min, "bidirectional": e.bidirectional, "origin": e.origin,
                "label": e.label,
            }
            for e in edges
        ]
        is_commuting = presence.state == "commuting" or bool(presence.transit)
        places_by_id = {p.place_id: p for p in places}
        active_space: IndoorSpace | None = None
        cur_place = places_by_id.get(presence.current_place_id)
        if not is_commuting and cur_place is not None:
            active_space = self._resolve_indoor_for_place(world.world_id, cur_place)
        active_space_id = active_space.space_id if active_space is not None else None
        active_room_id = None if is_commuting else presence.room_id
        display_space = active_space or (indoor_spaces[0] if indoor_spaces else None)
        indoor_floors: dict[str, Any] | None = None
        if display_space is not None:
            sp_present = bool(
                not is_commuting
                and (
                    (active_space_id and display_space.space_id == active_space_id)
                    or display_space.place_id == presence.current_place_id
                )
            )
            eff_room_id = (
                active_room_id
                if (sp_present and active_room_id and display_space.find_room(active_room_id) is not None)
                else (display_space.rooms[0].room_id if (sp_present and display_space.rooms) else None)
            )
            indoor_floors = {
                "space_id": display_space.space_id,
                "place_id": display_space.place_id,
                "name": display_space.name,
                "companion_present": sp_present,
                "is_mobile_base": bool(display_space.is_mobile_base),
                "mobile_base_kind": display_space.mobile_base_kind,
                "mobile_base_label": display_space.mobile_base_label,
                "floors": [
                    {
                        "floor_id": fl.floor_id,
                        "label": fl.label,
                        "level": fl.level,
                        "companion_present": bool(
                            sp_present and any(rm.room_id == eff_room_id for rm in fl.rooms)
                        ),
                        "rooms": [
                            {
                                "room_id": rm.room_id,
                                "name": rm.name,
                                "kind": rm.kind,
                                "flooring": rm.flooring,
                                "furniture_count": len(rm.furniture or []),
                                "companion_present": bool(sp_present and rm.room_id == eff_room_id),
                            }
                            for rm in fl.rooms
                        ],
                    }
                    for fl in display_space.floors
                ],
            }
        return {
            "world_mode": world_mode,
            "home_place_id": home_id,
            "world_name": world.name,
            "world_map_image_url": world_map_image_url,
            "nodes": nodes,
            "routes": routes,
            "indoor_floors": indoor_floors,
        }

    # ------------------------------------------------- Stage II Structured Signals
    def _extract_stage2_fields(
        self,
        *,
        rid: str,
        world_id: str | None = None,
        is_group: bool,
        companion_snapshot: Mapping[str, Any] | None = None,
        weather: WeatherInfo | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract structured Stage II companion signals & spatial hooks for state/bootstrap.

        Zero keyword matching; private fields (``last_dream``, ``spatial_activity``,
        ``reality_care``) are strictly suppressed in ``group`` scope.
        """
        if is_group:
            # Do not query a private album or host profile just to remove it afterwards.
            return dict.fromkeys((
                "daily_outfit", "last_dream", "body_clock", "cottage_room_sync",
                "spatial_activity", "reality_care", "active_calendar_item", "today_calendar_items",
            ))
        comp = (
            dict(companion_snapshot)
            if isinstance(companion_snapshot, Mapping)
            else (self._get_companion_snapshot_safe(role_id=rid) or {})
        )

        def _sanitize_cal_item(raw_it: Any) -> dict[str, Any] | None:
            if not isinstance(raw_it, Mapping) or not (raw_it.get("title") or raw_it.get("summary") or raw_it.get("activity")):
                return None
            out_it: dict[str, Any] = {}
            for k, lim in (
                ("id", 96), ("event_id", 96), ("title", 120), ("summary", 120), ("activity", 80),
                ("status", 24), ("kind", 32), ("activity_kind", 32),
                ("start_local", 32), ("end_local", 32), ("start_time", 32), ("end_time", 32),
                ("start_at", 64), ("end_at", 64), ("location", 80), ("place_name", 80), ("room_name", 64),
            ):
                val = raw_it.get(k)
                if isinstance(val, str) and val.strip():
                    out_it[k] = val.strip()[:lim]
            return out_it or None

        active_calendar_item = _sanitize_cal_item(comp.get("active_calendar_item"))
        raw_today_cal = comp.get("today_calendar_items")
        today_calendar_items: list[dict[str, Any]] | None = None
        if isinstance(raw_today_cal, (list, tuple)):
            sanitized_cal = [it for it in (_sanitize_cal_item(x) for x in raw_today_cal[:48]) if it is not None]
            if sanitized_cal:
                today_calendar_items = sanitized_cal

        raw_outfit = comp.get("daily_outfit")
        daily_outfit: dict[str, Any] | None = (
            sanitize_daily_outfit(raw_outfit, fallback_text=comp.get("today_outfit"))
            if isinstance(raw_outfit, Mapping) and raw_outfit
            else None
        )

        raw_clock = comp.get("body_clock")
        body_clock: dict[str, Any] | None = dict(raw_clock) if isinstance(raw_clock, Mapping) and raw_clock else None

        last_dream: dict[str, Any] | None = None
        if not is_group:
            raw_dream = comp.get("last_dream")
            if isinstance(raw_dream, Mapping) and (raw_dream.get("title") or raw_dream.get("summary")):
                d_date = str(raw_dream.get("date") or raw_dream.get("local_date") or raw_dream.get("dream_date") or "").strip()[:10]
                raw_afterglow = raw_dream.get("afterglow")
                afterglow_str = raw_afterglow.strip() if isinstance(raw_afterglow, str) else ""
                last_dream = {
                    "title": str(raw_dream.get("title") or "").strip()[:120],
                    "summary": str(raw_dream.get("summary") or "").strip()[:400],
                    "mood": str(raw_dream.get("mood") or raw_dream.get("mood_label") or afterglow_str or "").strip()[:40],
                    "date": d_date,
                    "local_date": d_date,
                }

        cottage_room_sync: dict[str, Any] | None = None
        try:
            sync_doc = self.build_room_sync_payload(
                role_id=rid, world_id=world_id,
                companion_snapshot=comp,
                weather_override=weather,
            )
            cottage_room_sync = sync_doc
        except Exception as exc:
            diagnostics.logger.debug("cottage_room_sync projection skipped: %s", type(exc).__name__)

        spatial_activity = self._active_spatial_activity(rid, world_id)
        reality_care = (spatial_activity or {}).get("weather_care")

        return {
            "daily_outfit": daily_outfit,
            "last_dream": last_dream,
            "body_clock": body_clock,
            "cottage_room_sync": cottage_room_sync,
            "spatial_activity": spatial_activity,
            "reality_care": reality_care,
            "active_calendar_item": active_calendar_item,
            "today_calendar_items": today_calendar_items,
        }

    def _visible_places(self, world_id: str, *, is_group: bool) -> list[PlaceNode]:
        places = self.storage.list_places(world_id)
        return [place for place in places if place.kind != "wishlist"] if is_group else places

    def _visible_topology(self, world: World, *, is_group: bool):
        places = self._visible_places(world.world_id, is_group=is_group)
        edges = self.storage.list_edges(world.world_id)
        spaces = self.storage.list_indoor_spaces(world.world_id)
        if is_group:
            visible = {p.place_id for p in places}
            edges = [e for e in edges if e.from_place_id in visible and e.to_place_id in visible]
            spaces = [s for s in spaces if s.place_id in visible]
        return places, edges, spaces

    # ------------------------------------------------------ REST API Facades
    @role_scoped
    async def get_mobile_projection(
        self, *, role_id: str | None = None, world_id: str | None = None, scope: str = "private",
        user_id: str | None = None, lite: bool = False,
    ) -> dict[str, Any]:
        """Read a single scene without constructing desktop panels, history or media jobs."""
        rid, world, presence, place = await asyncio.to_thread(
            self.resolve_active_context, role_id, world_id, auto_advance_commute=False,
        )
        snap = await self._build_snapshot_async(
            world=world, presence=presence, place=place, scope_kind=scope, compact=lite, observe_only=True,
        )
        weather_revision = self.weather_service.revision
        if scope != "private":
            return {"scene_snapshot": public_snapshot(snap.to_dict()), "weather_revision": weather_revision}
        indoor = None
        if snap.indoor_space_id:
            space = await asyncio.to_thread(self.storage.get_indoor_space, snap.indoor_space_id)
            if space and space.world_id == world.world_id and space.place_id == place.place_id:
                indoor = {
                    "space_id": space.space_id, "name": space.name, "room_count": len(space.rooms),
                    "rooms": [] if lite else [
                        {"room_id": rm.room_id, "name": rm.name, "kind": rm.kind, "floor_id": rm.floor_id,
                         "furniture_count": len(rm.furniture)} for rm in space.rooms[:16]
                    ],
                }
        memories = [] if lite else (await self.get_scene_memories(
            role_id=rid, world_id=world.world_id, place_id=place.place_id, room_id=snap.room_id,
            limit=6, scope=scope, user_id=user_id,
        )).get("memories", [])
        story_arc = None if lite else await asyncio.to_thread(
            self.get_story_arc, role_id=rid, world_id=world.world_id, scope="private",
        )
        return {
            "scene_snapshot": snap.to_dict(), "indoor_space": indoor,
            "memory_capsules": memories, "story_arc": story_arc,
            "weather_revision": weather_revision,
        }

    @role_scoped
    async def get_bootstrap(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        is_group = (scope or "private").strip().lower() == "group"

        def _load_ctx_and_comp() -> tuple[str, World, PresenceState, PlaceNode, dict[str, Any]]:
            r_id, w, pres, pl = self.resolve_active_context(role_id, world_id)
            if is_group:
                pres, pl, _ = self._sanitize_group_context(w, pres, pl)
                return r_id, w, pres, pl, {}
            return r_id, w, pres, pl, self._get_companion_snapshot_safe(role_id=r_id)

        rid, world, presence, place, comp_snap = await asyncio.to_thread(_load_ctx_and_comp)
        snapshot = await self._build_snapshot_async(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope,
            companion_snapshot=comp_snap,
        )
        weather_revision = self.weather_service.revision
        memory_capsules: list[dict[str, Any]] = []
        if not is_group:
            try:
                mem_res = await self.get_scene_memories(
                    role_id=rid,
                    world_id=world.world_id,
                    place_id=place.place_id,
                    room_id=presence.room_id,
                    limit=8,
                    scope=scope,
                    user_id=user_id,
                )
                memory_capsules = list(mem_res.get("memories") or [])
            except Exception as exc:
                diagnostics.logger.debug("Bootstrap memory_capsules load skipped: %s", type(exc).__name__)

        engine_status = await self.geo_gateway.aget_engine_status(
            role_lat=place.lat,
            role_lng=place.lng,
            world_mode=world.mode,
            allow_probe=True,
        )

        def _assemble_bootstrap_sync() -> dict[str, Any]:
            stage2 = self._extract_stage2_fields(
                rid=rid, world_id=world.world_id,
                is_group=is_group,
                companion_snapshot=comp_snap,
                weather=snapshot.weather,
            )
            places, edges, indoor_spaces = self._visible_topology(world, is_group=is_group)
            allowed_place_ids = {p.place_id for p in places} if is_group else None
            photo_pins = self._filter_real_photo_pins(
                self.storage.list_photo_pins(world.world_id, role_id=rid, include_private=not is_group)
            )
            place_memories = self.storage.list_place_memories(
                world.world_id,
                include_private=not is_group,
                role_id=rid,
            )
            if allowed_place_ids is not None:
                photo_pins = [p for p in photo_pins if p.place_id in allowed_place_ids]
                place_memories = [m for m in place_memories if m.place_id in allowed_place_ids]
            scene_art = None if is_group else self._scene_art_meta(snapshot)
            snap_dict = public_snapshot(snapshot.to_dict()) if is_group else snapshot.to_dict()
            if scene_art and scene_art.get("has_art"):
                snap_dict["scene_art"] = scene_art
            for k, v in stage2.items():
                if v is not None:
                    snap_dict[k] = v
            templates = self.worldpack_mgr.list_presets()
            role_prof = {} if is_group else self._connected_role_profile()
            sync_fields = self._build_virtual_sync_fields(
                world=world,
                places=places,
                edges=edges,
                indoor_spaces=indoor_spaces,
                presence=presence,
            )
            indoor_spaces_payload = (
                []
                if is_group
                else self._serialize_indoor_spaces_with_presence(
                    indoor_spaces, places=places, presence=presence, snapshot=snapshot,
                    activity=stage2["spatial_activity"],
                )
            )
            ui_prefs_data = {} if is_group else self.get_ui_prefs()
            all_worlds_list = [world] if is_group else self.storage.list_worlds(rid)
            dismissed_hints = set(ui_prefs_data.get("dismissed_hints") or [])
            default_preset_id = str(self.config.get("default_preset") or "modern_apartment").strip()
            is_untouched_default = bool(
                not is_group
                and len(all_worlds_list) == 1
                and (world.world_id == default_preset_id or world.template_id == default_preset_id)
                and "world_welcome_card" not in dismissed_hints
                and not bool(self.storage.get_setting("world_customized"))
            )
            photo_meta_map = load_photo_pin_meta_map(self.storage, photo_pins)
            places_by_id = {p.place_id: p for p in places}
            wishlist_items = [] if is_group else self.storage.list_wishlist_pins(world.world_id, rid)
            places_payload = self._serialize_places_with_wishlist(
                world.world_id, rid, places=places, wishlist_items=wishlist_items, is_group=is_group
            )
            binding = {} if is_group else self._private_chat_binding_info()
            permissions = binding.pop("permissions", None)
            role_activities = binding.pop("activities", [])
            home_space_id = str((stage2.get("cottage_room_sync") or {}).get("space_id") or "")
            bridge_tier, linkage_status, linkage_diagnostics = self._resolve_linkage_state(
                is_group=is_group,
                binding=binding,
                permissions=permissions,
                role_id=rid,
                world_id=world.world_id,
                space_id=home_space_id,
            )
            weather_diag = (
                None
                if is_group
                else self.get_weather_sync_diagnostics(
                    role_id=rid,
                    world_id=world.world_id,
                    scope="private",
                    companion_snapshot=comp_snap,
                    active_weather=snapshot.weather,
                )
            )
            user_av = None if is_group else self._user_avatar_meta(rid)
            return {
                "client_scope": "" if is_group else self.client_scope(rid),
                "world_revision": "" if is_group else world_revision(world, places, edges),
                "backdrop_revision": "" if is_group else backdrop_revision(world),
                "transfer_version": 0 if is_group else 1,
                "edit_version": 0 if is_group else 1,
                "media_version": 0 if is_group else 1,
                "itinerary_version": 0 if is_group else 1,
                "world_edit_version": 0 if is_group else 1,
                "world": public_world(world.to_dict()) if is_group else {
                    **world.to_dict(), "home_place_id": sync_fields["home_place_id"],
                },
                "worlds": [public_world(world.to_dict())] if is_group else [w.to_dict() for w in all_worlds_list],
                "places": [public_place(p) for p in places_payload] if is_group else places_payload,
                "wishlist": wishlist_items,
                "edges": [e.to_dict() for e in edges],
                "indoor_spaces": [] if is_group else indoor_spaces_payload,
                "presence": public_presence(presence.to_dict()) if is_group else presence.to_dict(),
                "scene_snapshot": snap_dict,
                "weather_revision": weather_revision,
                "live_mood": self._serialize_live_mood_for_response(snap_dict),
                "ambient_soundscape": (
                    {"playing": False, "track": "mute", "track_label": "静音", "updated_at": ""}
                    if is_group
                    else self.get_ambient_soundscape(role_id=rid, world_id=world.world_id)
                ),
                "timeline": self._build_timeline(world, presence, include_private=not is_group),
                "photo_pins": [
                    enrich_photo_pin_dict(p.to_dict(), meta_map=photo_meta_map, places_by_id=places_by_id)
                    for p in photo_pins
                ],
                "place_memories": [m.to_dict() for m in place_memories],
                "memory_capsules": memory_capsules,
                "engine_status": engine_status,
                "quota": self.geo_gateway.get_quota_status(),
                "config": self._config_for_world(world, "group" if is_group else "private"),
                "ui_prefs": {} if is_group else ui_prefs_data,
                "server_boot_id": getattr(self.sse_hub, "server_boot_id", ""),
                "welcome_needed": is_untouched_default,
                "presets": templates,
                "world_templates": templates,
                "furniture_library": sorted(set(CANONICAL_FURNITURE_TYPES) | set(VENUE_FURNITURE_TYPES)),
                "user_home": None if is_group else self._user_home_dict(),
                "user_live_context": None if is_group else snapshot.user_live_context,
                "companion_connected": bool(self._companion_connected_fn()),
                "bridge_tier": bridge_tier,
                "linkage_status": linkage_status,
                "linkage_diagnostics": linkage_diagnostics,
                "weather_diagnostics": weather_diag,
                "connected_role_profile": None if is_group else {
                    "connected": bool(role_prof["connected"]),
                    "role_id": role_prof["role_id"],
                    "role_name": role_prof["role_name"],
                    "has_persona": bool(role_prof["persona"]),
                    "city": role_prof["city"],
                },
                "private_chat_binding": None if is_group else binding,
                "companion_permissions": permissions,
                "role_activities": role_activities,
                "avatar": None if is_group else self._avatar_meta(role_id=world.role_id, role_name=world.role_name),
                "user_avatar_mode": self._user_avatar_mode(),
                "user_avatar_url": str((user_av or {}).get("user_avatar_url") or ""),
                "user_avatar": user_av,
                "brand_icon": self._brand_icon_meta(),
                "scene_art": scene_art,
                "capabilities": {} if is_group else self._scene_art_capabilities(snapshot),
                "art_jobs": [] if is_group else self._art_jobs_list(world_id=world.world_id, role_id=rid),
                "tunnel": (
                    {
                        "enabled": False,
                        "binary_available": False,
                        "running": False,
                        "local_url": "",
                        "public_url": "",
                        "last_error": "",
                    }
                    if is_group
                    else dict(self._tunnel_status_fn())
                ),
                "standalone_port": resolve_standalone_port(self.config),
                "standalone_enabled": bool(self.config.get("enable_standalone_server", True)),
                "story_arc": None if is_group else self.get_story_arc(role_id=rid, world_id=world.world_id, scope="private"),
                "dual_city_resonance": (
                    None
                    if is_group
                    else self.get_dual_city_resonance(role_id=rid, world_id=world.world_id, scope="private", snapshot=snapshot)
                ),
                "step_fog": None if is_group else self.get_step_fog_progress(role_id=rid, world_id=world.world_id, scope="private"),
                "unclaimed_legacy_footprints": (
                    None
                    if is_group
                    else self.get_legacy_footprints_status(role_id=rid, world_id=world.world_id, scope="private")
                ),
                "scene_auto_art_status": None if is_group else self.get_scene_auto_art_diagnostics(role_id=rid),
                **stage2,
                **({**sync_fields, "world_map_image_url": "", "indoor_floors": None} if is_group else sync_fields),
            }

        return await asyncio.to_thread(_assemble_bootstrap_sync)

    @role_scoped
    async def get_state(
        self,
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        scope: str = "private",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        # ``user_id`` is consumed by ``@role_scoped`` (owner-private live state scope); when it is
        # omitted, owner-private reads fall back to the owner's stored phone location.
        # Lightweight throttled zero-token routine sync on state refresh (0 LLM calls!)
        try:
            await self.sync_living_routine(role_id=role_id, force=False)
        except Exception as exc:
            diagnostics.logger.debug("Living routine state-refresh check skipped: %s", type(exc).__name__)
        is_group = (scope or "private").strip().lower() == "group"

        def _load_ctx_and_comp() -> tuple[str, World, PresenceState, PlaceNode, dict[str, Any]]:
            r_id, w, pres, pl = self.resolve_active_context(role_id, world_id)
            if is_group:
                pres, pl, _ = self._sanitize_group_context(w, pres, pl)
                return r_id, w, pres, pl, {}
            return r_id, w, pres, pl, self._get_companion_snapshot_safe(role_id=r_id)

        rid, world, presence, place, comp_snap = await asyncio.to_thread(_load_ctx_and_comp)
        snapshot = await self._build_snapshot_async(
            world=world,
            presence=presence,
            place=place,
            scope_kind=scope,
            companion_snapshot=comp_snap,
        )

        weather_revision = self.weather_service.revision
        engine_status = await self.geo_gateway.aget_engine_status(
            role_lat=place.lat,
            role_lng=place.lng,
            world_mode=world.mode,
            allow_probe=True,
        )

        def _assemble_state_sync() -> dict[str, Any]:
            stage2 = self._extract_stage2_fields(
                rid=rid, world_id=world.world_id,
                is_group=is_group,
                companion_snapshot=comp_snap,
                weather=snapshot.weather,
            )
            scene_art = None if is_group else self._scene_art_meta(snapshot)
            snap_dict = public_snapshot(snapshot.to_dict()) if is_group else snapshot.to_dict()
            if scene_art and scene_art.get("has_art"):
                snap_dict["scene_art"] = scene_art
            for k, v in stage2.items():
                if v is not None:
                    snap_dict[k] = v
            places, edges, indoor_spaces = self._visible_topology(world, is_group=is_group)
            sync_fields = self._build_virtual_sync_fields(
                world=world,
                places=places,
                edges=edges,
                indoor_spaces=indoor_spaces,
                presence=presence,
            )
            indoor_spaces_payload = (
                []
                if is_group
                else self._serialize_indoor_spaces_with_presence(
                    indoor_spaces, places=places, presence=presence, snapshot=snapshot,
                    activity=stage2["spatial_activity"],
                )
            )
            wishlist_items = [] if is_group else self.storage.list_wishlist_pins(world.world_id, rid)
            places_payload = self._serialize_places_with_wishlist(
                world.world_id, rid, places=places, wishlist_items=wishlist_items, is_group=is_group
            )
            binding = {} if is_group else self._private_chat_binding_info()
            permissions = binding.pop("permissions", None)
            role_activities = binding.pop("activities", [])
            home_space_id = str((stage2.get("cottage_room_sync") or {}).get("space_id") or "")
            bridge_tier, linkage_status, linkage_diagnostics = self._resolve_linkage_state(
                is_group=is_group,
                binding=binding,
                permissions=permissions,
                role_id=rid,
                world_id=world.world_id,
                space_id=home_space_id,
            )
            weather_diag = (
                None
                if is_group
                else self.get_weather_sync_diagnostics(
                    role_id=rid,
                    world_id=world.world_id,
                    scope="private",
                    companion_snapshot=comp_snap,
                    active_weather=snapshot.weather,
                )
            )
            user_av = None if is_group else self._user_avatar_meta(rid)
            return {
                "client_scope": "" if is_group else self.client_scope(rid),
                "world_revision": "" if is_group else world_revision(world, places, edges),
                "backdrop_revision": "" if is_group else backdrop_revision(world),
                "world": public_world(world.to_dict()) if is_group else {
                    **world.to_dict(), "home_place_id": sync_fields["home_place_id"],
                },
                "places": [public_place(p) for p in places_payload] if is_group else places_payload,
                "wishlist": wishlist_items,
                "indoor_spaces": [] if is_group else indoor_spaces_payload,
                "presence": public_presence(presence.to_dict()) if is_group else presence.to_dict(),
                "scene_snapshot": snap_dict,
                "weather_revision": weather_revision,
                "weather_diagnostics": weather_diag,
                "live_mood": self._serialize_live_mood_for_response(snap_dict),
                "ambient_soundscape": (
                    {"playing": False, "track": "mute", "track_label": "静音", "updated_at": ""}
                    if is_group
                    else self.get_ambient_soundscape(role_id=world.role_id, world_id=world.world_id)
                ),
                "user_home": None if is_group else self._user_home_dict(),
                "user_live_context": None if is_group else snapshot.user_live_context,
                "engine_status": engine_status,
                "quota": self.geo_gateway.get_quota_status(),
                "timeline": self._build_timeline(world, presence, include_private=not is_group),
                "companion_connected": bool(self._companion_connected_fn()),
                "bridge_tier": bridge_tier,
                "linkage_status": linkage_status,
                "linkage_diagnostics": linkage_diagnostics,
                "private_chat_binding": None if is_group else binding,
                "companion_permissions": permissions,
                "role_activities": role_activities,
                "avatar": None if is_group else self._avatar_meta(role_id=world.role_id, role_name=world.role_name),
                "user_avatar_mode": self._user_avatar_mode(),
                "user_avatar_url": "" if is_group else str((user_av or {}).get("user_avatar_url") or ""),
                "user_avatar": user_av,
                "brand_icon": self._brand_icon_meta(),
                "scene_art": scene_art,
                "capabilities": {} if is_group else self._scene_art_capabilities(snapshot),
                "art_jobs": [] if is_group else self._art_jobs_list(world_id=world.world_id, role_id=rid),
                "ui_prefs": {} if is_group else self.get_ui_prefs(),
                "server_boot_id": getattr(self.sse_hub, "server_boot_id", ""),
                "story_arc": None if is_group else self.get_story_arc(role_id=rid, world_id=world.world_id, scope="private"),
                "dual_city_resonance": (
                    None
                    if is_group
                    else self.get_dual_city_resonance(role_id=rid, world_id=world.world_id, scope="private", snapshot=snapshot)
                ),
                "step_fog": None if is_group else self.get_step_fog_progress(role_id=rid, world_id=world.world_id, scope="private"),
                "unclaimed_legacy_footprints": (
                    None
                    if is_group
                    else self.get_legacy_footprints_status(role_id=rid, world_id=world.world_id, scope="private")
                ),
                "scene_auto_art_status": None if is_group else self.get_scene_auto_art_diagnostics(role_id=rid),
                **stage2,
                **({**sync_fields, "world_map_image_url": "", "indoor_floors": None} if is_group else sync_fields),
            }

        return await asyncio.to_thread(_assemble_state_sync)

    def get_cached_past_visit_hint(
        self,
        *,
        role_id: str,
        world_id: str,
        place_id: str,
        scope_kind: str = "private",
    ) -> str:
        """Return cached <=28-char private-only past-visit recall hint for the active place."""
        if (scope_kind or "private").strip().lower() == "group":
            return ""
        cache = getattr(self, "_past_visit_hints", None)
        if not isinstance(cache, dict):
            return ""
        owner = self.private_owner(role_id)
        if not owner:
            return ""
        entry = cache.get((owner, str(role_id or ""), str(world_id or ""), str(place_id or "")))
        if not entry:
            return ""
        hint, ts = entry
        import time as _time

        if (_time.monotonic() - float(ts)) > 6 * 3600.0:
            return ""
        return str(hint or "").strip()[:28]

    @role_scoped
    async def build_text_summary(
        self,
        scope: str = "private",
        *,
        role_id: str | None = None,
        world_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Build pure-text companion summary card for ``GET /api/companion/text-summary`` & chat commands.

        Strictly enforces ``scope == "group"`` privacy stripping (zero user GPS/city/distance/co_present/past_visit).
        """
        eff_scope = "group" if str(scope or "private").strip().lower() == "group" else "private"
        is_group = eff_scope == "group"

        def _load_ctx_and_comp() -> tuple[str, World, PresenceState, PlaceNode, dict[str, Any]]:
            r_id, w, pres, pl = self.resolve_active_context(role_id=role_id, world_id=world_id)
            if is_group:
                pres, pl, _ = self._sanitize_group_context(w, pres, pl)
                return r_id, w, pres, pl, {}
            return r_id, w, pres, pl, self._get_companion_snapshot_safe(role_id=r_id)

        rid, world, presence, place, comp_snap = await asyncio.to_thread(_load_ctx_and_comp)
        snap = await self._build_snapshot_async(
            world=world,
            presence=presence,
            place=place,
            scope_kind=eff_scope,
            companion_snapshot=comp_snap,
        )

        def _assemble_summary_sync() -> dict[str, Any]:
            snap_dict = public_snapshot(snap.to_dict()) if is_group else snap.to_dict()
            indoor_space = None if is_group else self._resolve_indoor_for_place(world.world_id, place)
            active_room = (
                indoor_space.find_room(snap.room_id)
                if indoor_space is not None and snap.room_id
                else (indoor_space.rooms[0] if indoor_space is not None and indoor_space.rooms else None)
            )
            room_atmo = (
                ""
                if is_group
                else (
                    format_room_atmosphere(indoor_space, active_room, solar_phase=snap.solar_phase)
                    if snap.status != "commuting"
                    else ""
                )
            )
            recent_change_fn = getattr(self, "get_recent_room_change", None)
            recent_room_change = (
                ""
                if is_group
                else (
                    str(recent_change_fn(world.role_id, world.world_id) or "")
                    if callable(recent_change_fn)
                    else ""
                )
            )
            past_visit = (
                ""
                if is_group
                else self.get_cached_past_visit_hint(
                    role_id=rid,
                    world_id=world.world_id,
                    place_id=place.place_id,
                    scope_kind=eff_scope,
                )
            )

            # Upcoming / active itinerary legs (skipped in group scope to avoid wasted SQLite reads)
            if is_group:
                itinerary_items = []
            else:
                raw_legs = self.storage.list_itinerary_legs(world.world_id, rid, limit=12)
                enriched_legs = self._enrich_itinerary_legs(world.world_id, raw_legs)
                itinerary_items = [
                    {
                        "id": leg.get("id", ""),
                        "place_id": leg.get("place_id", ""),
                        "place_name": leg.get("place_name", ""),
                        "room_name": leg.get("room_name", ""),
                        "title": leg.get("title", ""),
                        "transit_mode": leg.get("transit_mode", "walk"),
                        "status": leg.get("status", "planned"),
                        "planned_depart_at": leg.get("planned_depart_at", ""),
                        "dwell_minutes": int(leg.get("dwell_minutes") or 45),
                    }
                    for leg in enriched_legs
                    if str(leg.get("status") or "") in ("planned", "departed", "arrived")
                ][:6]

            all_places = self._visible_places(world.world_id, is_group=is_group)

            # Recent journey diary logs (in group scope, strictly restrict to visible public places)
            raw_logs = self.storage.list_journey_logs(
                world.world_id,
                limit=20 if is_group else 6,
                include_private=not is_group,
            )
            if is_group:
                allowed_place_ids = {p.place_id for p in all_places}
                raw_logs = [lg for lg in raw_logs if lg.place_id in allowed_place_ids]
            recent_diary = [
                {
                    "log_id": lg.log_id,
                    "place_id": lg.place_id,
                    "place_name": lg.place_name,
                    "time_label": lg.time_label,
                    "arrived_at": lg.arrived_at,
                    "summary": lg.summary,
                    "slice_text": lg.slice_text,
                    "weather_summary": lg.weather_summary,
                    "mode": lg.mode,
                }
                for lg in raw_logs[:5]
            ]

            # Recent travel album entries (private only)
            recent_album: list[dict[str, Any]] = []
            if not is_group:
                try:
                    album_rows, _ = self.storage.list_travel_album(
                        world_id=world.world_id,
                        limit=4,
                        offset=0,
                        role_id=self._album_role_id(world.world_id, explicit_role_id=rid),
                    )
                    recent_album = [
                        {
                            "entry_id": row.get("entry_id") or row.get("id") or "",
                            "place_name": row.get("place_name") or "",
                            "city": row.get("city") or "",
                            "caption": row.get("caption") or row.get("title") or "",
                            "created_at": row.get("created_at") or "",
                        }
                        for row in album_rows[:4]
                    ]
                except Exception:
                    recent_album = []

            # Rooms summary
            rooms_list: list[dict[str, Any]] = []
            if indoor_space is not None:
                floor_labels = {fl.floor_id: fl.label for fl in (indoor_space.floors or [])}
                for rm in indoor_space.rooms or []:
                    rooms_list.append(
                        {
                            "room_id": rm.room_id,
                            "name": rm.name,
                            "kind": rm.kind,
                            "floor_id": rm.floor_id,
                            "floor_label": floor_labels.get(rm.floor_id, rm.floor_id),
                            "is_current": bool(snap.status != "commuting" and rm.room_id == snap.room_id),
                            "furniture_count": len(rm.furniture or []),
                        }
                    )

            discovered_ids = set(
                resolve_discovered_place_ids(
                    all_places,
                    existing_ids=world.discovered_place_ids,
                    current_place_id=place.place_id,
                )
            )
            places_brief = [
                {
                    "place_id": p.place_id,
                    "name": p.name,
                    "city": p.city,
                    "kind": p.kind,
                    "is_current": p.place_id == place.place_id,
                    "discovered": is_place_discovered(
                        p,
                        world_familiarity=world.world_familiarity,
                        discovered_place_ids=discovered_ids,
                    ),
                }
                for p in visible_by_distance(
                    all_places, place, world_mode=world.mode, familiarity=world.world_familiarity,
                    discovered_place_ids=discovered_ids, public=is_group,
                )[:12]
            ]

            w = snap_dict.get("weather") if isinstance(snap_dict.get("weather"), Mapping) else {}
            w_cond = str(w.get("condition") or "晴朗") if w else ""
            w_temp = round(float(w.get("temperature_c", 16.0))) if w else None
            eff_place_id = str(snap_dict.get("place_id") or "") if is_group else snap.place_id
            eff_place_name = str(snap_dict.get("place_name") or "") if is_group else snap.place_name
            eff_city = str(snap_dict.get("city") or "") if is_group else snap.city
            eff_region = str(snap_dict.get("region") or "") if is_group else snap.region
            eff_room_id = None if is_group else snap.room_id
            eff_room_name = "" if is_group else snap.room_name
            eff_status = str(snap_dict.get("status") or snap.status)
            eff_activity = str(snap_dict.get("activity") or snap.activity)
            eff_tz = str(snap_dict.get("timezone") or "") if is_group else str(snap_dict.get("timezone") or snap.timezone)
            eff_local_time = (
                str(snap_dict.get("local_time_label") or "")
                if is_group
                else str(snap_dict.get("local_time_label") or snap.local_time_label)
            )
            eff_solar = str(snap_dict.get("solar_phase") or snap.solar_phase)
            eff_role_name = str(snap_dict.get("role_name") or snap.role_name)
            city_label = eff_city or eff_region or world.name
            room_seg = f" · {eff_room_name}" if eff_room_name and eff_status != "commuting" else ""
            lines = [
                f"🗺️ 陪伴地图 · {eff_role_name}",
                f"📍 当前位置：{eff_place_name}{room_seg}（{city_label}）",
            ]
            if eff_local_time or w:
                w_parts: list[str] = []
                if eff_local_time:
                    w_parts.append(eff_local_time)
                if w:
                    w_parts.append(f"{w_cond} {w_temp}°C")
                lines.append(f"🕒 当地时间：{' · '.join(w_parts)}")
            lines.append(f"✨ 此刻状态：{eff_activity} · {snap.familiarity_label}")
            if is_group:
                room_atmo, recent_room_change, itinerary_items = "", "", []
            if room_atmo:
                lines.append(f"🏡 房间氛围：{room_atmo}")
            if recent_room_change:
                lines.append(f"🪄 最近布置：{recent_room_change}")
            transit = snap_dict.get("transit") if eff_status == "commuting" and isinstance(snap_dict.get("transit"), Mapping) else None
            if transit:
                prog_pct = max(0, min(100, int(round(float(transit.get("progress", 0.0) or 0.0) * 100.0))))
                lines.append(
                    f"🚆 正在通勤：{transit.get('from_place_name', '')} → {transit.get('to_place_name', '')}"
                    f"（{transit.get('mode_label', '行进中')} · {prog_pct}% · 预计 {transit.get('eta_minutes', 1)} 分钟）"
                )
            distance_arc = None if is_group else (dict(snap.distance_arc) if isinstance(snap.distance_arc, Mapping) else None)
            if distance_arc and distance_arc.get("label"):
                lines.append(f"✈️ 距离与时差：{distance_arc['label']}")
            if past_visit:
                lines.append(f"🫧 此地旧忆：{past_visit}")
            if itinerary_items:
                nxt = itinerary_items[0]
                lines.append(f"🗓️ 下一站行程：{nxt['place_name']}（{nxt['title'] or nxt['transit_mode']}）")

            return {
                "scope": eff_scope,
                "role_id": rid,
                "role_name": eff_role_name,
                "world_id": world.world_id,
                "world_name": world.name,
                "world_mode": world.mode,
                "place_id": eff_place_id,
                "place_name": eff_place_name,
                "city": eff_city,
                "region": eff_region,
                "indoor_or_outdoor": str(snap_dict.get("indoor_or_outdoor") or snap.indoor_or_outdoor),
                "room_id": eff_room_id,
                "room_name": eff_room_name,
                "room_atmosphere": room_atmo,
                "recent_room_change": recent_room_change,
                "local_time_label": eff_local_time,
                "timezone": eff_tz,
                "solar_phase": eff_solar,
                "weather": (
                    {
                        "condition": w_cond,
                        "temperature_c": w_temp,
                        "humidity_pct": int(w.get("humidity_pct", 60)),
                        "summary": f"{w_cond} {w_temp}°C",
                    }
                    if w
                    else {}
                ),
                "status": eff_status,
                "activity": eff_activity,
                "status_line": snap_dict.get("status_line", ""),
                "mood": "" if is_group else snap.mood,
                "mood_label": "" if is_group else snap.mood_label,
                "familiarity_label": snap.familiarity_label,
                "co_present": False if is_group else bool(snap.co_present),
                "transit": dict(transit) if transit else None,
                "distance_arc": distance_arc,
                "past_visit_hint": "" if is_group else past_visit,
                "itinerary": itinerary_items,
                "recent_diary": recent_diary,
                "recent_album": recent_album,
                "indoor_space_name": "" if is_group else (indoor_space.name if indoor_space is not None else ""),
                "rooms": [] if is_group else rooms_list,
                "places": places_brief,
                "render_tier": str(self.config.get("render_tier") or "auto"),
                "text_card": "\n".join(lines),
            }

        return await asyncio.to_thread(_assemble_summary_sync)
