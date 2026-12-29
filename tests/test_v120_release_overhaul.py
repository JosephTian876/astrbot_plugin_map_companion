"""Comprehensive v1.2.0 mass-adoption release overhaul regression tests."""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bridges.companion_bridge import CompanionBridge
from bridges.companion_parts.snapshot_mapper import SnapshotMapperMixin
from bridges.extension_window import ExtensionWindow, _PERMISSIONS as EXT_PERMISSIONS
from bridges.gateway_mount import MAP_PROXY_ALLOWED_PREFIXES, validate_map_proxy_path
from bridges.memory_bridge import VALID_GEO_EVENT_KINDS, _DURABLE_EVENT_KINDS
from bridges.web_server import MapWebServer, _resolve_forwarded_prefix
from core.expansion_hub import (
    DEFAULT_CHINA_MIRROR_PREFIXES,
    PACK_CATALOG_BY_ID,
    ExpansionPackHub,
    build_china_mirror_urls,
)
from core.services.common import CONFIG_SECTION_KEYS, flatten_plugin_config
from core.services.state_snapshot import (
    EXTENDED_LINKAGE_CAPABILITY_SPECS,
    FULL_LINKAGE_CAPABILITIES,
    LINKAGE_PRESETS,
    STANDARD_LINKAGE_CAPABILITIES,
    derive_linkage_diagnostics,
)
from core.world_generator import PERSONA_WORLD_SYSTEM_PROMPT, _normalize_room_furniture
from core.world_models import CANONICAL_SVG_FURNITURE_TYPES, VALID_FURNITURE_TYPES

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_mobile_gateway_allows_dist_bundle_assets_and_blocks_traversal():
    assert "/dist/" in MAP_PROXY_ALLOWED_PREFIXES
    for ok_path in (
        "/map/dist/app.css?v=1.2.0",
        "/map/dist/boot.js?v=1.2.0",
        "/map/dist/chunks/chunk-ABC123.js?v=1.2.0",
        "/map/dist/bundle-manifest.json",
    ):
        rel, _qs, err = validate_map_proxy_path(ok_path)
        assert err == 0 and rel and rel.startswith("/dist/"), f"Expected 0 (pass) for {ok_path}, got {(rel, err)}"
    for bad_path in (
        "/map/dist/../secret.txt",
        "/map/dist/%2e%2e/secret.txt",
        "/map/dist/..\\secret.txt",
    ):
        _rel, _qs, err = validate_map_proxy_path(bad_path)
        assert err == 403, f"Expected 403 block for {bad_path}, got {err}"


def test_standalone_persona_manager_and_companion_snapshot_fallback():
    # 1. AstrBot 4.x ctx.persona_manager
    pm_v4 = SimpleNamespace(
        default_persona="林海晴",
        get_persona_v3_by_id=lambda pid: {
            "name": pid,
            "prompt": "住在青岛海边喜欢画水彩的温柔插画师。",
        },
    )
    ctx_v4 = SimpleNamespace(persona_manager=pm_v4)
    dummy_v4 = SnapshotMapperMixin()
    dummy_v4._astrbot_context = ctx_v4
    dummy_v4._plugin = None
    nm4, pr4 = dummy_v4._probe_astrbot_native_persona()
    assert nm4 == "林海晴"
    assert "青岛海边" in pr4

    # 2. Legacy ctx.persona_mgr compatibility
    ctx_legacy = SimpleNamespace(
        persona_mgr=SimpleNamespace(
            default_persona="苏砚",
            personas=[SimpleNamespace(persona_id="苏砚", system_prompt="喜欢茶道与旧书店的建筑设计师。")],
        )
    )
    dummy_leg = SnapshotMapperMixin()
    dummy_leg._astrbot_context = ctx_legacy
    dummy_leg._plugin = None
    nm_leg, pr_leg = dummy_leg._probe_astrbot_native_persona()
    assert nm_leg == "苏砚"
    assert "建筑设计师" in pr_leg

    # 3. Real CompanionBridge snapshot persona extraction + native fallback when empty
    def _make_bridge(snap: dict) -> CompanionBridge:
        fake_host = SimpleNamespace(
            get_companion_snapshot=lambda **_kw: snap,
            get_private_chat_binding=lambda **_kw: {"umo": "aiocqhttp:FriendMessage:10001"},
        )
        bridge = CompanionBridge(
            service=SimpleNamespace(config={}, default_role_id="companion"),
            astrbot_context=ctx_v4,
            plugin=None,
        )
        bridge._available_api = lambda api=None: fake_host  # type: ignore[method-assign]
        bridge._role_profile_cache_ttl_s = 0.0
        return bridge

    b1 = _make_bridge(
        {
            "available": True,
            "role_id": "role_qing",
            "role_name": "林海晴",
            "persona_text": "热爱海风与手冲咖啡的独立画师。",
            "city": "青岛",
            "world_hint": "海滨老城画室",
            "timezone": {"effective_role_timezone": "Asia/Shanghai"},
        }
    )
    prof1 = b1.get_connected_role_profile()
    assert prof1["role_name"] == "林海晴"
    assert "手冲咖啡" in prof1["persona_text"]
    assert prof1["city"] == "青岛"
    assert prof1["world_hint"] == "海滨老城画室"

    b2 = _make_bridge(
        {
            "available": True,
            "role_id": "role_qing",
            "role_name": "林海晴",
            "persona_text": "",
        }
    )
    prof2 = b2.get_connected_role_profile()
    assert "青岛海边" in prof2["persona_text"]


def test_cep_v2_afterglow_registration_and_multi_target_disambiguation():
    assert EXT_PERMISSIONS.get("record_external_afterglow") == "afterglow.record"

    calls: list[dict] = []
    registered_kwargs: list[dict] = []

    class _FakeCompanion:
        def capabilities(self):
            return {
                "cep_v2_primitives": [
                    "register_extension",
                    "unregister_extension",
                    "get_extension_target",
                    "record_external_afterglow",
                ],
                "extension_data_capabilities": ["role_context.read", "afterglow.record"],
            }

        def register_extension(self, *_args, **_kwargs):
            registered_kwargs.append(dict(_kwargs))
            return "ext_tok_v120"

        def unregister_extension(self, *_args, **_kwargs):
            return True

        def get_extension_target(self, **_kwargs):
            calls.append(dict(_kwargs))
            if _kwargs.get("user_id") == "u_owner_1":
                return {
                    "ok": True,
                    "window_id": "win_1",
                    "role_id": "role_a",
                    "user_id": "u_owner_1",
                    "account_id": "acc_1",
                    "authorization_version": "1",
                    "platform": "aiocqhttp",
                    "session_id": "aiocqhttp:FriendMessage:u_owner_1",
                    "owner_bot_id": "bot_1",
                    "persona_id": "role_a",
                    "capabilities": ["role_context.read", "afterglow.record"],
                }
            return {"ok": False, "reason": "ambiguous_target"}

    win = ExtensionWindow(
        _FakeCompanion(),
        plugin=object(),
        primary_role="role_a",
        active=lambda: True,
        default_user_id_fn=lambda: "u_owner_1",
    )
    assert win.registered is True
    assert registered_kwargs and registered_kwargs[-1].get("display_name") == "陪伴地图"
    tgt = win.target(role_id="role_a")
    assert tgt is not None
    assert tgt.get("ok") is True and tgt.get("user_id") == "u_owner_1"
    assert any(c.get("user_id") == "u_owner_1" for c in calls)


def test_extension_window_register_passes_display_name_and_tolerates_legacy_host():
    explicit_calls: list[dict] = []

    class _ModernHost:
        def capabilities(self):
            return {"cep_v2_primitives": ["register_extension", "get_extension_target"]}

        def register_extension(self, extension_id, *, plugin_id="", display_name="", plugin=None, capabilities=(), is_active=None):
            explicit_calls.append({"extension_id": extension_id, "plugin_id": plugin_id, "display_name": display_name})
            return "tok-modern"

    modern_win = ExtensionWindow(_ModernHost(), plugin=object(), primary_role="role_a", active=lambda: True)
    assert modern_win.registered is True
    assert explicit_calls == [
        {"extension_id": "astrbot_plugin_map_companion", "plugin_id": "astrbot_plugin_map_companion", "display_name": "陪伴地图"}
    ]

    legacy_calls: list[str] = []

    class _LegacyHost:
        def capabilities(self):
            return {"cep_v2_primitives": ["register_extension", "get_extension_target"]}

        def register_extension(self, extension_id, *, plugin_id="", plugin=None, capabilities=(), is_active=None):
            legacy_calls.append(extension_id)
            return "tok-legacy"

    legacy_win = ExtensionWindow(_LegacyHost(), plugin=object(), primary_role="role_a", active=lambda: True)
    assert legacy_win.registered is True
    assert legacy_calls == ["astrbot_plugin_map_companion"]


def test_memory_bridge_valid_geo_event_kinds_aligned_with_durable_kinds():
    assert _DURABLE_EVENT_KINDS.issubset(VALID_GEO_EVENT_KINDS)
    for kind in ("journey_milestone", "co_build_milestone", "memory_seal", "milestone", "manual_pin"):
        assert kind in VALID_GEO_EVENT_KINDS


def test_ambient_world_dedupes_companion_scene_and_look_defaults_text_only():
    import main as plugin_main

    src = inspect.getsource(plugin_main.MapCompanionPlugin.on_llm_request_ambient_world)
    assert "<companion_scene>" in src

    sig_obs = inspect.signature(plugin_main.MapCompanionPlugin.map_observe)
    assert sig_obs.parameters["include_image"].default is False
    sig_look = inspect.signature(plugin_main.MapCompanionPlugin.map_look_around)
    assert sig_look.parameters["include_image"].default is False
    assert hasattr(plugin_main, "_to_dashboard_response_async")


def test_web_server_security_headers_and_forwarded_prefix():
    headers: dict[str, str] = {}
    fake_resp = SimpleNamespace(prepared=False, headers=headers)
    fake_req = SimpleNamespace(headers={}, path="/api/bootstrap")
    srv = object.__new__(MapWebServer)
    srv._apply_cors_headers(fake_req, fake_resp, allowed_origin="http://127.0.0.1:6185")
    assert headers.get("X-Content-Type-Options") == "nosniff"
    assert headers.get("Referrer-Policy") == "no-referrer"
    assert headers.get("X-Permitted-Cross-Domain-Policies") == "none"

    req = SimpleNamespace(headers={"X-Forwarded-Prefix": "/map/"})
    assert _resolve_forwarded_prefix(req) == "/map"
    req_bad = SimpleNamespace(headers={"X-Forwarded-Prefix": "https://evil.example/map"})
    assert _resolve_forwarded_prefix(req_bad) == ""


def test_furniture_catalog_41_ssot_parity():
    assert len(CANONICAL_SVG_FURNITURE_TYPES) == 41
    assert set(CANONICAL_SVG_FURNITURE_TYPES).issubset(VALID_FURNITURE_TYPES)
    assert "41" in PERSONA_WORLD_SYSTEM_PROMPT
    raw_items = [{"type": t, "label": t} for t in CANONICAL_SVG_FURNITURE_TYPES]
    normalized = _normalize_room_furniture(raw_items, "living", 0.0, 0.0, 260.0, 200.0)
    assert len(normalized) == 41
    assert {item["type"] for item in normalized} == set(CANONICAL_SVG_FURNITURE_TYPES)


def test_expansion_hub_multi_mirror_china_failover(tmp_path: Path):
    assert len(DEFAULT_CHINA_MIRROR_PREFIXES) >= 3
    urls = build_china_mirror_urls("https://github.com/org/repo/releases/download/v1/pack.pmtiles")
    assert len(urls) >= 3
    assert len(set(urls)) == len(urls)

    hub = ExpansionPackHub(data_dir=tmp_path, config={})
    pack_id = next(iter(PACK_CATALOG_BY_ID.keys()))
    tiers = hub.resolve_source_tiers(pack_id)
    mirror_tiers = [t for t in tiers if str(t.get("tier", "")).startswith("mirror")]
    assert len(mirror_tiers) >= 3


def test_honest_16_capability_linkage_diagnostics_and_presets():
    assert len(EXTENDED_LINKAGE_CAPABILITY_SPECS) == 12
    assert len(STANDARD_LINKAGE_CAPABILITIES) == 10
    assert len(FULL_LINKAGE_CAPABILITIES) == 16
    assert set(LINKAGE_PRESETS.keys()) == {"basic", "standard", "full"}

    # Only 4 core granted (matches Cottage recommended preset) -> full basic linkage, basic tier!
    st_basic, diag_basic = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "granted": [
                "role_identity.read", "role_context.read", "external_state.write", "room_state.sync",
            ],
            "available": list(FULL_LINKAGE_CAPABILITIES),
        },
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v2"},
    )
    assert st_basic == "full"
    assert diag_basic["granted_count"] == 4
    assert diag_basic["all_granted_count"] == 4
    assert diag_basic["all_total_count"] == 16
    assert diag_basic["capability_tier"] == "basic"
    assert len(diag_basic["extended_capabilities"]) == 12

    # Standard 10 granted (without mobile GPS or optional afterglow) -> standard tier!
    _st_std, diag_std = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "granted": list(STANDARD_LINKAGE_CAPABILITIES),
            "available": list(FULL_LINKAGE_CAPABILITIES),
        },
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v2"},
    )
    assert diag_std["capability_tier"] == "standard"
    assert diag_std["all_granted_count"] == 10
    assert diag_std["missing_standard_capabilities"] == []

    # Multi-target ambiguity surfaces clear hint (referencing permissions section, not basic)
    _st_amb, diag_amb = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": False,
            "reason": "ambiguous_target",
            "granted": [],
            "available": list(FULL_LINKAGE_CAPABILITIES),
        },
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v2"},
    )
    assert diag_amb["multi_target_hint"]
    assert "私聊与群聊权限边界" in diag_amb["multi_target_hint"]
    assert "基础设置" not in diag_amb["multi_target_hint"]

    # Non-CEP-v2 tier0_readonly: honest unavailable extended caps, no broken preset CTA
    _st_t0, diag_t0 = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="tier0_readonly",
        companion_permissions=None,
        private_chat_binding={"host_connected": True, "bridge_tier": "tier0_readonly", "bound": False},
    )
    assert diag_t0["capability_tier"] == "partial_basic"
    assert diag_t0["capability_tier_label"]
    assert diag_t0["multi_target_hint"] == ""
    assert len(diag_t0["extended_capabilities"]) == 12
    assert all(c["status"] == "unavailable" and not c["granted"] for c in diag_t0["extended_capabilities"])
    assert diag_t0["all_granted_count"] == 1
    assert diag_t0["all_total_count"] == 16
    assert diag_t0["missing_standard_capabilities"] == []
    assert diag_t0["missing_autonomous_capabilities"] == []
    assert diag_t0["recommended_preset"] == ""
    assert diag_t0["presets"] == LINKAGE_PRESETS

    # Non-CEP-v2 legacy cep_v1: all 16 capabilities honestly granted
    _st_v1, diag_v1 = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v1",
        companion_permissions=None,
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v1", "bound": True},
    )
    assert diag_v1["capability_tier"] == "full"
    assert diag_v1["capability_tier_label"]
    assert len(diag_v1["extended_capabilities"]) == 12
    assert all(c["status"] == "granted" and c["granted"] for c in diag_v1["extended_capabilities"])
    assert diag_v1["all_granted_count"] == 16
    assert diag_v1["all_total_count"] == 16
    assert diag_v1["missing_standard_capabilities"] == []
    assert diag_v1["presets"] == LINKAGE_PRESETS


@pytest.mark.asyncio
async def test_arrival_emits_idempotent_capability_gated_cep_v2_afterglow(tmp_path: Path):
    from core.map_service import MapCompanionService

    recorded: list[dict[str, Any]] = []
    granted_caps: list[str] = ["external_state.write", "afterglow.record"]

    class _HostApi:
        def capabilities(self):
            return {
                "cep_v2_primitives": [
                    "register_extension",
                    "unregister_extension",
                    "get_extension_target",
                    "put_external_state",
                    "record_external_afterglow",
                ],
                "extension_data_capabilities": ["external_state.write", "afterglow.record"],
            }

        def register_extension(self, *_args, **_kw):
            return "tok-ag"

        def unregister_extension(self, *_args, **_kw):
            return True

        def get_extension_target(self, **_kw):
            return {
                "ok": True,
                "user_id": "u_owner",
                "role_id": "role_main",
                "account_id": "acc_1",
                "window_id": "win_1",
                "authorization_version": "v1",
                "platform": "qq",
                "session_id": "sess_1",
                "owner_bot_id": "bot_1",
                "persona_id": "persona_1",
                "scope": "private",
                "capabilities": tuple(granted_caps),
            }

        def put_external_state(
            self,
            namespace: str,
            slot: str,
            payload,
            *,
            extension_id: str = "",
            extension_token: str = "",
            authorization_version: str = "",
            user_id: str = "",
            account_id: str = "",
            role_id: str = "",
            window_id: str = "",
            scope: str = "private",
            ttl_seconds: float = 900,
            priority: int = 50,
            token: str = "",
        ):
            return {"ok": True, "token": "st-1"}

        # Mirrors real private_companion integration_registry.py signature (no authorization_version param)
        def record_external_afterglow(
            self,
            event_id: str,
            *,
            extension_id: str = "",
            extension_token: str = "",
            user_id: str = "",
            account_id: str = "",
            role_id: str = "",
            window_id: str = "",
            source_plugin: str = "",
            kind: str = "",
            summary: str = "",
            mood_cue: str = "",
            invite_interest=None,
            ttl_seconds: float = 7200,
            metadata=None,
            now=None,
        ):
            recorded.append({
                "event_id": event_id,
                "user_id": user_id,
                "role_id": role_id,
                "source_plugin": source_plugin,
                "kind": kind,
                "summary": summary,
                "metadata": metadata,
            })
            return {"ok": True, "event_id": event_id}

    svc = MapCompanionService(
        plugin_root=REPO_ROOT,
        data_dir=tmp_path / "data",
        config={"enable_online_routing": False},
        offline_weather_only=True,
    )
    try:
        host = _HostApi()
        win = ExtensionWindow(host, plugin=object(), primary_role="companion", active=lambda: True)
        assert win.registered is True
        bridge = CompanionBridge(svc)
        bridge._host_api = win
        bridge._cep_mode = True
        svc.attach_hooks(presence_notify_fn=bridge.notify_host_presence_interaction)

        # 1. Granted afterglow.record + real arrival -> emits idempotent map_arrival:<log_id>
        rid, world, _, origin = svc.resolve_active_context()
        dest = next(p for p in svc.storage.list_places(world.world_id) if p.place_id != origin.place_id)
        await svc.start_travel({"to_place_id": dest.place_id})
        await svc.arrive_travel({})
        # Wait briefly for scheduled presence notify task
        for _ in range(30):
            if recorded:
                break
            await asyncio.sleep(0.05)
        assert len(recorded) == 1
        assert recorded[0]["event_id"].startswith("map_arrival:")
        assert recorded[0]["kind"] == "map_arrival"
        assert dest.name in recorded[0]["summary"]
        assert recorded[0]["metadata"]["place_id"] == dest.place_id

        # 2. Group scope is strictly blocked
        res_group = bridge.record_cep_v2_afterglow(
            event_id="map_arrival:grp", kind="map_arrival", summary="群聊不应写入", scope="group"
        )
        assert res_group["ok"] is False and res_group["reason"] == "group_scope_blocked"
        assert len(recorded) == 1

        # 3. Missing afterglow.record capability -> cleanly denied without calling host
        granted_caps[:] = ["external_state.write"]
        res_denied = bridge.record_cep_v2_afterglow(
            event_id="map_arrival:denied", kind="map_arrival", summary="未授权", scope="private"
        )
        assert res_denied["ok"] is False and res_denied["reason"] == "capability_denied"
        assert len(recorded) == 1
    finally:
        svc.close()


def test_conf_schema_quickstart_and_seamless_section_migration():
    schema = json.loads((REPO_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    assert tuple(schema.keys()) == CONFIG_SECTION_KEYS
    assert "permissions" in schema
    assert len(schema["basic"]["items"]) == 6
    assert len(schema["permissions"]["items"]) == 5
    total_keys = sum(len(sec["items"]) for sec in schema.values())
    assert total_keys == 69

    # Upgrading from v1.1 (basic.owner_user_ids customized) to v1.2 (permissions.owner_user_ids default [])
    migrated = flatten_plugin_config(
        {
            "basic": {"enabled": True, "owner_user_ids": ["123456"]},
            "permissions": {"owner_user_ids": []},
        }
    )
    assert migrated["owner_user_ids"] == ["123456"]

    # Arbitrary JSON key order (permissions before basic): edited canonical permissions MUST beat stale basic
    reordered = flatten_plugin_config(
        {
            "permissions": {"owner_user_ids": ["999999"]},
            "basic": {"enabled": True, "owner_user_ids": ["123456"]},
        }
    )
    assert reordered["owner_user_ids"] == ["999999"]

    # Saving cleared owner_user_ids=[] via _persist_plugin_config removes stale duplicate in basic
    import main as plugin_main

    class _FakeHostCfg(dict):
        def save_config(self):
            return True

    fake_host_cfg = _FakeHostCfg(
        {
            "basic": {"enabled": True, "owner_user_ids": ["123456"]},
            "permissions": {"owner_user_ids": ["123456"]},
        }
    )
    fake_plugin = SimpleNamespace(config={}, _astrbot_config=fake_host_cfg)
    assert plugin_main.MapCompanionPlugin._persist_plugin_config(fake_plugin, {"owner_user_ids": []}) is True
    assert fake_host_cfg["permissions"]["owner_user_ids"] == []
    assert "owner_user_ids" not in fake_host_cfg["basic"]
    assert flatten_plugin_config(fake_host_cfg)["owner_user_ids"] == []


def test_wiki_guard_shared_json_ssot_and_weather_hygiene():
    json_path = REPO_ROOT / "pages" / "陪伴地图" / "js" / "wiki-guard-patterns.json"
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["excluded_pageprops"] and data["excluded_categories"]
    assert int(data["max_distance_km"]) == 60
    assert "zh" not in data and "en" not in data
    weather_src = (REPO_ROOT / "core" / "weather_service.py").read_text(encoding="utf-8")
    assert '"Vi" + "enna"' not in weather_src
    assert '"vi" + "enna"' not in weather_src
