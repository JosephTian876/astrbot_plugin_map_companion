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
