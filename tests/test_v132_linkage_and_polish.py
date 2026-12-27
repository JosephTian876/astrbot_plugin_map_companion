"""v1.3.2 regression suite: deep companion linkage, companion_image_route, mood/appearance & async lease."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from bridges.companion_bridge import CompanionBridge
from bridges.extension_window import ExtensionWindow, MAP_ID
from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_png(color: tuple[int, int, int] = (72, 134, 98), size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _RouteAwareCepV2Host:
    def __init__(
        self,
        role_id: str,
        *,
        expose_routes: bool = True,
        list_in_primitives: bool = False,
        reject_preferred_route_unsent: bool = False,
        snapshot_payload: dict[str, Any] | None = None,
    ) -> None:
        self.role_id = role_id
        self.expose_routes = expose_routes
        self.list_in_primitives = list_in_primitives
        self.reject_preferred_route_unsent = reject_preferred_route_unsent
        self.snapshot_payload = snapshot_payload or {}
        self.submissions: list[dict[str, Any]] = []
        self.output_png = _make_png()
        self.target: dict[str, Any] = {
            "ok": True,
            "user_id": "u-v132",
            "account_id": "acc-v132",
            "role_id": role_id,
            "window_id": "win-v132",
            "owner_bot_id": "bot-v132",
            "persona_id": "persona-v132",
            "platform": "qq",
            "session_id": "qq:FriendMessage:u-v132",
            "authorization_version": "ver-132",
            "capabilities": [
                "image.generate",
                "artifacts.read",
                "role_context.read",
                "external_state.write",
            ],
        }
        if expose_routes:
            self.list_extension_image_routes = self._list_routes
        self.window = ExtensionWindow(
            self,
            plugin=object(),
            primary_role=role_id,
            active=lambda: True,
        )

    def capabilities(self) -> dict[str, Any]:
        prims = [
            "register_extension",
            "unregister_extension",
            "get_extension_target",
            "submit_extension_image",
            "get_extension_image_status",
            "read_extension_artifact",
            "get_extension_role_snapshot",
            "put_external_state",
        ]
        if self.list_in_primitives:
            prims.append("list_extension_image_routes")
        return {
            "cep_v2_primitives": prims,
            "extension_data_capabilities": [
                "image.generate",
                "artifacts.read",
                "role_context.read",
                "external_state.write",
            ],
        }

    def register_extension(self, *args: Any, **kwargs: Any) -> str:
        return "tok-v132"

    def unregister_extension(self, *args: Any, **kwargs: Any) -> bool:
        return True

    def get_extension_target(self, **kwargs: Any) -> dict[str, Any]:
        return dict(self.target)

    def get_extension_role_snapshot(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "role_id": self.role_id,
            "role_name": "测试伙伴",
            **self.snapshot_payload,
        }

    def _list_routes(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "default_route": "online:ep-main",
            "routes": [
                {
                    "route_id": "online:ep-main",
                    "kind": "online",
                    "label": "主在线绘景 · gpt-image",
                    "operations": ["generate", "edit"],
                    "supports_edit": True,
                    "prompt_mode": "natural",
                },
                {
                    "route_id": "nai",
                    "kind": "nai",
                    "label": "NovelAI（nai-diffusion-4）",
                    "operations": ["generate"],
                    "supports_edit": False,
                    "prompt_mode": "tags",
                },
            ],
        }

    async def submit_extension_image(self, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.submissions.append(dict(payload))
        if self.reject_preferred_route_unsent and "preferred_route" in payload:
            return {
                "ok": False,
                "status": "failed",
                "reason": "unsupported_image_parameter",
                "submitted": False,
                "may_be_billed": False,
                "retryable": False,
            }
        return {
            "ok": True,
            "status": "completed",
            "submitted": True,
            "may_be_billed": True,
            "artifact_id": "art-v132-1",
            "provider": payload.get("preferred_route") or "online:ep-main",
            "model": "test-model",
        }

    async def get_extension_image_status(self, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "status": "completed", "artifact_id": "art-v132-1"}

    def read_extension_artifact(self, artifact_id: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "kind": "image",
            "origin": "generated",
            "status": "completed",
            "content_type": "image/png",
            "media_type": "image/png",
            "size_bytes": len(self.output_png),
            "sha256": hashlib.sha256(self.output_png).hexdigest(),
            "role_id": self.role_id,
            "user_id": self.target["user_id"],
            "window_id": self.target["window_id"],
            "content": self.output_png,
        }

    async def put_external_state(self, namespace: str, slot: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return {"ok": True, "token": "async-lease-tok-132"}


@pytest.mark.asyncio
async def test_companion_image_route_schema_catalog_forwarding_and_legacy_fallback(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        rid, _world, _presence, place = svc.resolve_active_context()

        # 1. Config persistence & group redaction
        assert svc._public_config(scope="private")["companion_image_route"] == ""
        await svc.update_settings({"companion_image_route": "NAI"})
        assert svc._public_config(scope="private")["companion_image_route"] == "nai"
        assert svc._public_config(scope="group")["companion_image_route"] == ""
        await svc.update_settings({"companion_image_route": "online:ep-main"})
        assert svc._public_config(scope="private")["companion_image_route"] == "online:ep-main"

        # 2. ExtensionWindow queries list_extension_image_routes even if omitted from cep_v2_primitives
        host = _RouteAwareCepV2Host(rid, expose_routes=True, list_in_primitives=False)
        bridge = SceneArtBridge(svc, host_api_fn=lambda: host.window)
        catalog = bridge.list_available_providers()
        assert catalog["companion_image_routes_supported"] is True
        assert catalog["companion_image_default_route"] == "online:ep-main"
        assert [r["route_id"] for r in catalog["companion_image_routes"]] == ["online:ep-main", "nai"]
        assert catalog["companion_image_route"] == "online:ep-main"

        # 3. Forwards preferred_route from config and per-request override
        res1 = await bridge.generate_scene_art(role_id=rid, place_id=place.place_id, force=True)
        assert res1["ok"] is True
        assert host.submissions[-1]["preferred_route"] == "online:ep-main"

        res2 = await bridge.generate_scene_art(
            role_id=rid, place_id=place.place_id, force=True, companion_image_route="nai"
        )
        assert res2["ok"] is True
        assert host.submissions[-1]["preferred_route"] == "nai"

        # 4. Empty setting omits preferred_route entirely (100% legacy compatible)
        await svc.update_settings({"companion_image_route": ""})
        res3 = await bridge.generate_scene_art(role_id=rid, place_id=place.place_id, force=True)
        assert res3["ok"] is True
        assert "preferred_route" not in host.submissions[-1]

        # 5. Older private_companion without list_extension_image_routes + rejecting preferred_route retries cleanly
        legacy_host = _RouteAwareCepV2Host(rid, expose_routes=False, reject_preferred_route_unsent=True)
        legacy_bridge = SceneArtBridge(svc, host_api_fn=lambda: legacy_host.window)
        legacy_cat = legacy_bridge.list_available_providers()
        assert legacy_cat["companion_image_routes_supported"] is False
        assert legacy_cat["companion_image_routes"] == []

        res_fallback = await legacy_bridge.generate_scene_art(
            role_id=rid, place_id=place.place_id, force=True, companion_image_route="nai"
        )
        assert res_fallback["ok"] is True
        assert len(legacy_host.submissions) == 2
        assert legacy_host.submissions[0].get("preferred_route") == "nai"
        assert "preferred_route" not in legacy_host.submissions[1]

        # 6. Standalone mode (no host) reports standalone cleanly without errors
        standalone_bridge = SceneArtBridge(svc, host_api_fn=lambda: None)
        standalone_cat = standalone_bridge.list_available_providers()
        assert standalone_cat["companion_image_routes_supported"] is False
        assert standalone_cat["companion_image_routes"] == []
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_snapshot_mapper_mood_fallback_appearance_hint_and_async_cep_lease(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        rid, _world, _presence, _place = svc.resolve_active_context()

        # 1. Fallback role_state.mood_summary + appearance_hint when top-level mood is absent
        host_fallback = _RouteAwareCepV2Host(
            rid,
            snapshot_payload={
                "appearance_hint": "long dark hair, calm amber eyes, cream knit cardigan",
                "role_state": {"mood_summary": "傍晚窗边有点想念，语气温柔安静"},
            },
        )
        cb1 = CompanionBridge(svc)
        cb1._host_api = host_fallback.window
        cb1._registration_id = "reg-v132-1"

        mood1 = cb1.get_live_mood(role_id=rid)
        assert mood1 is not None and mood1["synced"] is True
        assert "温柔安静" in mood1["mood_summary"]

        snap1 = cb1.get_companion_snapshot(role_id=rid)
        assert snap1["appearance_hint"] == "long dark hair, calm amber eyes, cream knit cardigan"
        assert snap1["mood"] is not None and "温柔安静" in snap1["mood"]["mood_summary"]

        prof1 = cb1.get_connected_role_profile()
        assert prof1["appearance_hint"] == "long dark hair, calm amber eyes, cream knit cardigan"

        # 2. Top-level mood + mood_axes takes precedence when present
        host_rich = _RouteAwareCepV2Host(
            rid,
            snapshot_payload={
                "mood": {
                    "mood": "happy",
                    "mood_label": "轻快",
                    "mood_summary": "刚收到热茶很开心",
                    "mood_axes": {"joy": 8.4, "anger": 0.2, "sadness": 0.5, "fear": 0.4},
                },
                "role_state": {"mood_summary": "fallback text"},
            },
        )
        cb2 = CompanionBridge(svc)
        cb2._host_api = host_rich.window
        cb2._registration_id = "reg-v132-2"

        mood2 = cb2.get_live_mood(role_id=rid)
        assert mood2 is not None
        assert mood2["mood"] == "happy"
        assert mood2["mood_label"] == "轻快"
        assert mood2["mood_axes"]["joy"] == 8.4
        assert "热茶" in mood2["mood_summary"]

        # 3. Async put_external_state updates _state_leases cleanly after completion
        res_put = cb1.sync_cep_v2_external_state(role_id=rid, scope="private")
        assert res_put["scheduled"] is True
        await asyncio.sleep(0.05)
        assert "win-v132" in cb1._state_leases
        ver, _exp, tok = cb1._state_leases["win-v132"]
        assert ver == "ver-132"
        assert tok == "async-lease-tok-132"
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_owner_private_room_remodel_allowed_with_undo_while_group_and_unapproved_stay_safe(tmp_path: Path) -> None:
    from unittest.mock import patch
    import main as map_main

    class _FakePersonaMgr:
        async def resolve_selected_persona(self, *, umo: str = "", platform_name: str = ""):
            return "persona_owner", None, None

    class _FakeCtx:
        persona_manager = _FakePersonaMgr()

        def get_config(self):
            return {"admins_id": ["owner_1"]}

        def register_web_api(self, *args, **kwargs):
            pass

    with patch.object(map_main.StarTools, "get_data_dir", return_value=str(tmp_path / "map_data")):
        plugin = map_main.MapCompanionPlugin(
            context=_FakeCtx(),
            config={
                "enable_online_routing": False,
                "enable_companion_bridge": True,
                "owner_user_ids": ["owner_1"],
            },
        )
    svc = plugin.service

    class _FakeEvent:
        def __init__(self, sender: str, group: str = "") -> None:
            self._sender = sender
            self._group = group
            self.unified_msg_origin = f"qq:{'GroupMessage' if group else 'FriendMessage'}:{group or sender}"

        def get_sender_id(self) -> str:
            return self._sender

        def get_self_id(self) -> str:
            return "bot_owner_1"

        def get_group_id(self) -> str:
            return self._group

        def get_platform_name(self) -> str:
            return "qq"

        def is_private_chat(self) -> bool:
            return not self._group

        def is_admin(self) -> bool:
            return self._sender == "owner_1"

    try:
        owner_dm = _FakeEvent("owner_1")
        group_ev = _FakeEvent("owner_1", group="grp_999")

        # 1. Autonomous major remodel (user_approved=False) STILL creates a pending proposal
        out_unapproved = await plugin.map_room_studio(
            owner_dm,
            action="cobuild",
            params_json=json.dumps({"operations": [{"op": "set_room_style", "house_style": "loft"}]}),
            user_approved=False,
        )
        assert "待确认装修提案" in out_unapproved

        # 2. Explicit owner private remodel (user_approved=True) applies cleanly with undoable revision snapshot!
        out_approved = await plugin.map_room_studio(
            owner_dm,
            action="cobuild",
            params_json=json.dumps({"operations": [{"op": "set_room_style", "house_style": "washitsu"}]}),
            user_approved=True,
        )
        assert "已完成房间共创" in out_approved
        hist = svc.list_room_history()
        assert hist["count"] >= 2

        # 3. Direct map_cobuild_room(user_approved=True) in private owner chat also applies cleanly
        out_direct = await plugin.map_cobuild_room(
            owner_dm,
            operations_json=json.dumps([{"op": "set_room_style", "house_style": "cabin"}]),
            user_approved=True,
        )
        assert "已完成房间共创" in out_direct

        # 4. Group scope stays strictly blocked even with user_approved=True
        out_group = await plugin.map_room_studio(
            group_ev,
            action="cobuild",
            params_json=json.dumps({"operations": [{"op": "set_room_style", "house_style": "french"}], "user_approved": True}),
            user_approved=True,
        )
        assert "私聊" in out_group or "群" in out_group

        # 5. Service-level group scope ignores user_approved=True and non-boolean strings
        res_grp_svc = await svc.cobuild_indoor_room(
            {
                "actor": "bot",
                "scope": "group",
                "user_approved": True,
                "operations": [{"op": "set_room_style", "house_style": "french"}],
            }
        )
        assert res_grp_svc["applied"] is False and res_grp_svc.get("pending_proposal") is not None
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_chinese_capable_online_image_falls_back_cleanly_on_polisher_refusal_while_nai_blocks(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        rid, _world, _presence, place = svc.resolve_active_context()

        class _RefusingProvider:
            def meta(self):
                return SimpleNamespace(id="p_refuse", model="tiny-guard", provider_type="openai_chat_completion")

            async def text_chat(self, prompt: str, **kwargs: Any):
                return SimpleNamespace(
                    completion_text='{"prompt_en":"","overrides_weather":false,"overrides_lighting":false,"overrides_framing":false,"refused":true}'
                )

        refuse_p = _RefusingProvider()
        fake_ctx = SimpleNamespace(
            get_all_providers=lambda: [refuse_p],
            get_provider_by_id=lambda pid: refuse_p if pid == "p_refuse" else None,
            get_using_provider=lambda umo=None: refuse_p,
        )

        host = _RouteAwareCepV2Host(rid, expose_routes=True, list_in_primitives=True)
        bridge = SceneArtBridge(svc, host_api_fn=lambda: host.window, astrbot_context=fake_ctx)

        # 1. Default route is online:ep-main (prompt_mode="natural") -> graceful direct CJK fallback!
        res_online = await bridge.generate_scene_art(
            role_id=rid,
            place_id=place.place_id,
            force=True,
            custom_note="傍晚暖灯下穿着针织开衫看书的温柔氛围",
            refine_prompt_with_llm=True,
            llm_provider_id="p_refuse",
        )
        assert res_online["ok"] is True
        assert res_online["direct_cjk_fallback"] is True
        assert res_online["llm_refine_status"] == "refused_direct_fallback"
        assert len(host.submissions) == 1
        assert "傍晚暖灯下穿着针织开衫看书" in host.submissions[0]["prompt"]
        assert host.submissions[0]["include_character"] is True

        # 2. Explicit NAI route (prompt_mode="tags") -> still blocks raw CJK cleanly without calling NAI!
        res_nai = await bridge.generate_scene_art(
            role_id=rid,
            place_id=place.place_id,
            force=True,
            custom_note="傍晚暖灯下穿着针织开衫看书的温柔氛围",
            companion_image_route="nai",
            refine_prompt_with_llm=True,
            llm_provider_id="p_refuse",
        )
        assert res_nai["ok"] is False
        assert res_nai["code"] == "llm_refine_refused"
        assert len(host.submissions) == 1
    finally:
        svc.close()


def test_linkage_4_core_alignment_and_graceful_afterglow_legacy_host() -> None:
    from bridges.extension_window import ExtensionWindow
    from core.services.state_snapshot import (
        DEFAULT_SYNC_CAPABILITIES,
        FULL_LINKAGE_CAPABILITIES,
        STANDARD_LINKAGE_CAPABILITIES,
        derive_linkage_diagnostics,
    )

    assert DEFAULT_SYNC_CAPABILITIES == (
        "role_identity.read",
        "role_context.read",
        "external_state.write",
        "room_state.sync",
    )
    assert "device_context.read" not in DEFAULT_SYNC_CAPABILITIES
    assert "afterglow.record" not in STANDARD_LINKAGE_CAPABILITIES
    assert "device_context.read" in FULL_LINKAGE_CAPABILITIES
    assert "afterglow.record" in FULL_LINKAGE_CAPABILITIES

    # 1. Pure-QQ user clicks Cottage 4-item recommended preset -> clean green full (NOT partial!)
    st_qq, diag_qq = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "granted": list(DEFAULT_SYNC_CAPABILITIES),
            "pending": ["device_context.read", "afterglow.record"],
        },
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v2"},
    )
    assert st_qq == "full"
    assert diag_qq["granted_count"] == 4
    assert diag_qq["total_default_count"] == 4
    assert diag_qq["missing_default_capabilities"] == []
    dev_row = next(c for c in diag_qq["extended_capabilities"] if c["key"] == "device_context.read")
    assert dev_row["optional"] is True

    # 2. Official 7.6.x user enables all 15 Cottage UI switches (all except unexposed afterglow.record)
    # -> reaches full tier with ZERO impossible afterglow amber warning!
    all_except_afterglow = [k for k in FULL_LINKAGE_CAPABILITIES if k != "afterglow.record"]
    st_76, diag_76 = derive_linkage_diagnostics(
        companion_connected=True,
        bridge_tier="cep_v2",
        companion_permissions={
            "bound": True,
            "granted": all_except_afterglow,
            "pending": ["afterglow.record"],
            "available": list(FULL_LINKAGE_CAPABILITIES),
        },
        private_chat_binding={"host_connected": True, "bridge_tier": "cep_v2"},
    )
    assert st_76 == "full"
    assert diag_76["capability_tier"] == "full"
    assert diag_76["missing_standard_capabilities"] == []
    assert diag_76["missing_autonomous_capabilities"] == []
    assert not any(g["key"] == "afterglow.record" for g in diag_76["host_capability_gaps"])

    # 3. Older host without record_external_afterglow primitive automatically marks afterglow.record unavailable
    class _LegacyHostApi:
        def capabilities(self):
            return {
                "cep_v2_primitives": ["register_extension", "get_extension_target", "put_external_state"],
                "extension_data_capabilities": list(FULL_LINKAGE_CAPABILITIES),
            }

        def register_extension(self, *_args, **_kwargs):
            return "tok-legacy"

        def get_extension_target(self, **_kwargs):
            return {
                "ok": True,
                "user_id": "u1",
                "role_id": "r1",
                "account_id": "a1",
                "window_id": "w1",
                "authorization_version": "v1",
                "capabilities": list(DEFAULT_SYNC_CAPABILITIES),
            }

    ew = ExtensionWindow(_LegacyHostApi(), plugin=SimpleNamespace(), primary_role="r1", active=lambda: True)
    perms = ew.permissions()
    assert "afterglow.record" in perms["unavailable"]
    assert "afterglow.record" not in perms["pending"]


@pytest.mark.asyncio
async def test_custom_image_api_key_safe_secret_contract_and_preserve_on_blank(tmp_path: Path) -> None:
    from unittest.mock import patch

    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        # 1. Initially unset
        pub0 = svc._public_config(scope="private")
        assert pub0["custom_image_api_key_set"] is False
        assert pub0["custom_image_api_key_hint"] == ""
        assert "custom_image_api_key" not in pub0

        # 2. Save URL + key with accidental leading "Bearer " and whitespace
        with patch("core.proxy_config.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
            await svc.update_settings(
                {
                    "custom_image_api_url": "https://img.example.com/v1",
                    "custom_image_api_key": "  Bearer sk-realkey9876543210  ",
                    "amap_security_code": "sec-amap-9999",
                }
            )
            assert svc.config["custom_image_api_key"] == "sk-realkey9876543210"
            assert svc.config["amap_security_code"] == "sec-amap-9999"

            pub1 = svc._public_config(scope="private")
            assert pub1["custom_image_api_key_set"] is True
            assert pub1["custom_image_api_key_hint"] == "sk-••••3210"
            assert "sk-realkey9876543210" not in json.dumps(pub1, ensure_ascii=False)

            # Group scope MUST strictly redact both _set and _hint
            pub_grp = svc._public_config(scope="group")
            assert pub_grp["custom_image_api_key_set"] is False
            assert pub_grp["custom_image_api_key_hint"] == ""

            # 3. Server-side preserve-on-blank guard: blank "" or whitespace NEVER wipes stored keys!
            await svc.update_settings(
                {
                    "custom_image_api_key": "   ",
                    "amap_security_code": "",
                    "custom_image_model": "gpt-image-1",
                }
            )
            assert svc.config["custom_image_api_key"] == "sk-realkey9876543210"
            assert svc.config["amap_security_code"] == "sec-amap-9999"

            # 4. Changing URL WITH a new key in the same save updates both atomically
            await svc.update_settings(
                {
                    "custom_image_api_url": "https://img2.example.com/v1",
                    "custom_image_api_key": "sk-nextkey55556666",
                }
            )
            assert svc.config["custom_image_api_url"] == "https://img2.example.com/v1"
            assert svc.config["custom_image_api_key"] == "sk-nextkey55556666"
            assert svc._public_config(scope="private")["custom_image_api_key_hint"] == "sk-••••6666"

            # 5. Conflict: clear_custom_image_api_key=True + non-empty key raises ValueError
            with pytest.raises(ValueError):
                await svc.update_settings(
                    {
                        "clear_custom_image_api_key": True,
                        "custom_image_api_key": "sk-conflict-1234",
                    }
                )
            assert svc.config["custom_image_api_key"] == "sk-nextkey55556666"

            # 6. Explicit clear_custom_image_api_key=True & clear_amap_security_code=True clears cleanly
            await svc.update_settings(
                {
                    "clear_custom_image_api_key": True,
                    "clear_amap_security_code": True,
                }
            )
            assert svc.config["custom_image_api_key"] == ""
            assert svc.config["amap_security_code"] == ""
            pub_cleared = svc._public_config(scope="private")
            assert pub_cleared["custom_image_api_key_set"] is False
            assert pub_cleared["custom_image_api_key_hint"] == ""
    finally:
        svc.close()
