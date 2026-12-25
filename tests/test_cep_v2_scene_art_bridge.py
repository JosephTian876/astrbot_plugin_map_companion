"""CEP v2 ExtensionWindow image generation bridge & stripped SSE art_job_updated tests.

Verifies:
1. ExtensionWindow with ``image.generate`` + ``artifacts.read`` reports
   ``scene_art_available=True`` and registers ``private_companion`` across studio
   & scene-art capabilities, plus ``_get_companion_image_backend_info()`` != unavailable.
2. Immediate ``completed`` and async ``accepted`` -> ``running`` -> ``completed``
   polling via ``submit_extension_image`` + ``get_extension_image_status`` +
   ``read_extension_artifact`` (through ``ApprovedArtifacts``) returns real PNG
   bytes across ``scene_art``, ``backdrop_indoor``, ``backdrop_vector``, and
   ``backdrop_edit`` (both native ``mask_edit`` and unsent fallback to ``edit``).
3. Exact CEP v2 payload contract: strict allowed keys, ``source_plugin``,
   ``request_id``, ``attempt``, ``operation``, ``references=[{role, content, sha256}]``.
4. Revoked / missing ``image.generate`` or ``artifacts.read`` grant cleanly reports
   unavailable and never touches ``.controller`` or legacy hooks.
5. Failed/rejected CEP v2 response surfaces structured error (never silent empty
   success, never double-bills cross-provider fallback when submitted).
6. ``MapCompanionService._event_payload`` for ``art_job_updated`` includes
   non-sensitive ``kind`` and ``status`` alongside ``action`` while keeping
   sensitive ``prompt``/``error``/``result`` strictly out of SSE replay.
"""

from __future__ import annotations

import base64
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from bridges.extension_window import ExtensionWindow, MAP_ID
from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _make_png(color: tuple[int, int, int] = (42, 128, 210), size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_mask(size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("L", size, 0)
    for x in range(16, 48):
        for y in range(16, 48):
            img.putpixel((x, y), 255)
    img.save(buf, format="PNG")
    return buf.getvalue()


def _data_url(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


class _CepV2ImageHost:
    """Strict mock matching private_companion's integration_registry + extension_images contract."""

    ALLOWED_PAYLOAD_KEYS = frozenset(
        {
            "source_plugin",
            "request_id",
            "attempt",
            "operation",
            "prompt",
            "negative_prompt",
            "include_character",
            "aspect_ratio",
            "model",
            "references",
        }
    )

    def __init__(
        self,
        role_id: str,
        *,
        capabilities: list[str] | None = None,
        poll_steps: int = 0,
        fail_response: dict[str, Any] | None = None,
        reject_mask_edit_unsent: bool = False,
        output_png: bytes | None = None,
    ) -> None:
        self.role_id = role_id
        self.output_png = output_png or _make_png((88, 160, 112))
        self.poll_steps = poll_steps
        self.fail_response = fail_response
        self.reject_mask_edit_unsent = reject_mask_edit_unsent
        self.submissions: list[dict[str, Any]] = []
        self.status_polls: list[tuple[str, int]] = []
        self.artifact_reads: list[str] = []
        self._artifacts: dict[str, bytes] = {}
        self._pending_counts: dict[tuple[str, int], int] = {}
        self._req_to_artifact: dict[tuple[str, int], str] = {}
        self.target: dict[str, Any] = {
            "ok": True,
            "user_id": "u-test-cep2",
            "account_id": "acc-test-cep2",
            "role_id": role_id,
            "window_id": "win-test-cep2",
            "owner_bot_id": "bot-test",
            "persona_id": "persona-test",
            "platform": "qq",
            "session_id": "qq:FriendMessage:u-test-cep2",
            "authorization_version": "ver-1",
            "capabilities": list(capabilities if capabilities is not None else ["image.generate", "artifacts.read", "role_context.read"]),
        }
        self.window = ExtensionWindow(
            self,
            plugin=object(),
            primary_role=role_id,
            active=lambda: True,
        )

    def capabilities(self) -> dict[str, Any]:
        return {
            "cep_v2_primitives": [
                "register_extension",
                "unregister_extension",
                "get_extension_target",
                "submit_extension_image",
                "get_extension_image_status",
                "read_extension_artifact",
                "list_extension_artifacts",
                "get_extension_role_snapshot",
            ],
            "extension_data_capabilities": [
                "image.generate",
                "artifacts.read",
                "role_context.read",
            ],
        }

    def register_extension(self, *args: Any, **kwargs: Any) -> str:
        return "cep2-test-token"

    def unregister_extension(self, *args: Any, **kwargs: Any) -> bool:
        return True

    def get_extension_target(self, **kwargs: Any) -> dict[str, Any]:
        return dict(self.target)

    def get_extension_role_snapshot(
        self,
        *,
        extension_id: str,
        extension_token: str,
        authorization_version: str,
        user_id: str,
        account_id: str,
        role_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "role_id": role_id,
            "role_name": "测试角色",
            "appearance_hint": "long black hair, dark eyes",
            "daily_outfit": {"summary": "cream knit cardigan, dark pleated skirt"},
        }

    def _validate_payload(self, payload: dict[str, Any]) -> None:
        extra = set(payload) - self.ALLOWED_PAYLOAD_KEYS
        assert not extra, f"Unexpected CEP v2 image payload keys: {extra}"
        assert payload["source_plugin"] == MAP_ID
        assert isinstance(payload["request_id"], str) and 0 < len(payload["request_id"]) <= 128
        assert type(payload["attempt"]) is int and payload["attempt"] >= 1
        assert payload["operation"] in ("generate", "edit", "mask_edit")
        assert isinstance(payload["prompt"], str) and payload["prompt"].strip()
        assert isinstance(payload.get("negative_prompt", ""), str)
        assert type(payload.get("include_character", False)) is bool
        refs = payload.get("references", [])
        assert isinstance(refs, list)
        roles = []
        for row in refs:
            assert type(row) is dict and set(row) == {"role", "content", "sha256"}
            assert row["role"] in ("reference", "edit_source", "edit_mask")
            assert isinstance(row["content"], bytes)
            assert row["sha256"] == hashlib.sha256(row["content"]).hexdigest()
            roles.append(row["role"])
        if payload["operation"] == "edit":
            assert "edit_source" in roles and "edit_mask" not in roles
        if payload["operation"] == "mask_edit":
            assert sorted(roles) == ["edit_mask", "edit_source"]

    async def submit_extension_image(
        self,
        payload: dict[str, Any],
        *,
        extension_id: str,
        extension_token: str,
        authorization_version: str,
        user_id: str,
        account_id: str,
        role_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        assert extension_id == MAP_ID
        assert extension_token == "cep2-test-token"
        assert authorization_version == self.target["authorization_version"]
        self._validate_payload(payload)
        self.submissions.append(dict(payload))

        if self.reject_mask_edit_unsent and payload["operation"] == "mask_edit":
            return {
                "ok": False,
                "status": "failed",
                "reason": "unsupported_image_operation",
                "submitted": False,
                "may_be_billed": False,
                "retryable": True,
            }

        if self.fail_response is not None:
            return dict(self.fail_response)

        req_key = (payload["request_id"], payload["attempt"])
        art_id = f"art_cep2_{len(self.submissions)}"
        self._artifacts[art_id] = self.output_png
        self._req_to_artifact[req_key] = art_id

        if self.poll_steps > 0:
            self._pending_counts[req_key] = self.poll_steps
            return {
                "ok": True,
                "status": "accepted",
                "submitted": True,
                "may_be_billed": True,
                "retryable": False,
                "reason": "pending",
            }
        return {
            "ok": True,
            "status": "completed",
            "submitted": True,
            "may_be_billed": True,
            "artifact_id": art_id,
            "retryable": False,
            "provider": "native_v2",
            "model": "test-image-v2",
            "reason": "",
        }

    async def get_extension_image_status(
        self,
        *,
        request_id: str,
        attempt: int,
        extension_id: str,
        extension_token: str,
        authorization_version: str,
        user_id: str,
        account_id: str,
        role_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        assert extension_id == MAP_ID
        assert authorization_version == self.target["authorization_version"]
        req_key = (request_id, attempt)
        self.status_polls.append(req_key)
        remaining = self._pending_counts.get(req_key, 0)
        if remaining > 1:
            self._pending_counts[req_key] = remaining - 1
            return {
                "ok": True,
                "status": "running",
                "submitted": True,
                "may_be_billed": True,
                "retryable": False,
                "reason": "pending",
            }
        self._pending_counts[req_key] = 0
        return {
            "ok": True,
            "status": "completed",
            "submitted": True,
            "may_be_billed": True,
            "artifact_id": self._req_to_artifact[req_key],
            "retryable": False,
            "provider": "native_v2",
            "model": "test-image-v2",
            "reason": "",
        }

    def read_extension_artifact(
        self,
        artifact_id: str,
        *,
        extension_id: str,
        extension_token: str,
        authorization_version: str,
        user_id: str,
        account_id: str,
        role_id: str,
        window_id: str,
    ) -> dict[str, Any]:
        assert extension_id == MAP_ID
        assert authorization_version == self.target["authorization_version"]
        self.artifact_reads.append(artifact_id)
        raw = self._artifacts.get(artifact_id)
        if raw is None:
            return {"ok": False, "reason": "artifact_not_found", "error": "artifact_not_found"}
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "kind": "image",
            "origin": "generated",
            "status": "completed",
            "content_type": "image/png",
            "media_type": "image/png",
            "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "role_id": role_id,
            "user_id": user_id,
            "window_id": window_id,
            "content": raw,
        }


def _build_env(
    tmp_path: Path,
    *,
    capabilities: list[str] | None = None,
    poll_steps: int = 0,
    fail_response: dict[str, Any] | None = None,
    reject_mask_edit_unsent: bool = False,
) -> tuple[MapCompanionService, SceneArtBridge, _CepV2ImageHost, str]:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False, "enable_companion_bridge": True},
    )
    rid, _world, _presence, _place = svc.resolve_active_context()
    host = _CepV2ImageHost(
        rid,
        capabilities=capabilities,
        poll_steps=poll_steps,
        fail_response=fail_response,
        reject_mask_edit_unsent=reject_mask_edit_unsent,
    )
    fake_companion_bridge = SimpleNamespace(
        is_connected=True,
        get_companion_snapshot=lambda: {
            "appearance_hint": "long black hair, serene dark eyes",
            "daily_outfit": {"summary": "warm wool coat, ivory scarf"},
        },
        get_task_model_route=lambda kind="image.prompt_authoring": {
            "connected": True,
            "kind": kind,
            "provider": "",
            "fallback": "",
        },
    )
    bridge = SceneArtBridge(
        svc,
        host_api_fn=lambda: host.window,
        companion_bridge=fake_companion_bridge,
    )
    bridge._CEP_V2_IMAGE_POLL_INITIAL_S = 0.005
    bridge._CEP_V2_IMAGE_POLL_MAX_S = 0.01
    bridge._CEP_V2_IMAGE_POLL_TIMEOUT_S = 5.0
    return svc, bridge, host, rid


def test_cep_v2_extension_window_capabilities_and_revocation(tmp_path: Path) -> None:
    svc, bridge, host, rid = _build_env(tmp_path)
    try:
        studio_caps = bridge.get_studio_capabilities()
        assert studio_caps["available"] is True
        assert studio_caps["providers"][0]["id"] == "private_companion"
        assert studio_caps["providers"][0]["supports_edit"] is True
        assert studio_caps["providers"][0]["supports_reference"] is True
        assert studio_caps["providers"][0]["supports_mask_edit"] is True
        assert studio_caps["providers"][0]["max_reference_images"] >= 3

        scene_caps = bridge.get_scene_art_capabilities()
        assert scene_caps["scene_art_available"] is True
        assert scene_caps["scene_art_edit_supported"] is True

        backend, _model = bridge._get_companion_image_backend_info()
        assert backend == "cep_v2"

        catalog = bridge.list_available_providers()
        assert catalog["image_backend_available"] is True
        assert catalog["active_resolved_backend"] == "private_companion"

        # Appearance & outfit helpers work cleanly under ExtensionWindow without touching .controller
        assert "long black hair" in bridge._read_role_appearance_hints(None)
        assert "warm wool coat" in bridge._read_today_outfit(None)

        # Revoking image.generate immediately reports unavailable
        host.target["capabilities"] = ["artifacts.read"]
        assert bridge.get_studio_capabilities()["available"] is False
        assert bridge.get_scene_art_capabilities()["scene_art_available"] is False

        # Missing artifacts.read also reports unavailable (cannot read generated artifact bytes)
        host.target["capabilities"] = ["image.generate"]
        assert bridge.get_studio_capabilities()["available"] is False

        # Unauthorized target reports unavailable
        host.target["capabilities"] = ["image.generate", "artifacts.read"]
        host.target["ok"] = False
        host.target["reason"] = "account_not_authorized"
        assert bridge.get_studio_capabilities()["available"] is False
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_cep_v2_scene_art_immediate_and_async_polling(tmp_path: Path) -> None:
    # 1) Immediate completion
    svc1, bridge1, host1, rid1 = _build_env(tmp_path / "imm", poll_steps=0)
    try:
        res1 = await bridge1.generate_scene_art(
            role_id=rid1,
            force=True,
            save_to_companion_album=False,
            pin_to_place=False,
        )
        assert res1["ok"] is True
        assert res1["scene_art"]["has_art"] is True
        assert res1["scene_art"]["backend_label"] == "陪伴插件原生生图"
        assert res1["attribution"]["provider_id"] == "private_companion"
        assert len(host1.submissions) == 1
        assert host1.submissions[0]["operation"] == "generate"
        assert host1.submissions[0]["include_character"] is True
        assert len(host1.status_polls) == 0
        assert len(host1.artifact_reads) == 1

        # 1b) Scene art edit mode uses CEP v2 operation="edit" with edit_source
        res1_edit = await bridge1.generate_scene_art(
            role_id=rid1,
            mode="edit",
            custom_note="add gentle golden lanterns along the balcony",
            refine_prompt_with_llm=False,
            force=True,
            save_to_companion_album=False,
            pin_to_place=False,
        )
        assert res1_edit["ok"] is True
        assert res1_edit["scene_art"]["has_art"] is True
        assert host1.submissions[1]["operation"] == "edit"
        assert [r["role"] for r in host1.submissions[1]["references"]] == ["edit_source"]
    finally:
        svc1.close()

    # 2) Async accepted -> running -> completed polling
    svc2, bridge2, host2, rid2 = _build_env(tmp_path / "poll", poll_steps=2)
    try:
        res2 = await bridge2.generate_scene_art(
            role_id=rid2,
            force=True,
            save_to_companion_album=False,
            pin_to_place=False,
        )
        assert res2["ok"] is True
        assert res2["scene_art"]["has_art"] is True
        assert res2["scene_art"]["backend_label"] == "陪伴插件原生生图"
        assert len(host2.submissions) == 1
        assert len(host2.status_polls) == 2
        assert len(host2.artifact_reads) == 1
    finally:
        svc2.close()


@pytest.mark.asyncio
async def test_cep_v2_all_backdrop_generators_indoor_vector_and_mask_edit(tmp_path: Path) -> None:
    svc, bridge, host, rid = _build_env(tmp_path / "backdrops", poll_steps=1)
    try:
        _, world, _, _ = svc.resolve_active_context(role_id=rid)
        spaces = svc.storage.list_indoor_spaces(world.world_id)
        assert spaces, "Default world should have at least one indoor space"
        space_id = spaces[0].space_id

        # 1) Indoor floorplan generation (with structure ref + style ref -> edit operation)
        struct_png = _make_png((200, 195, 185))
        style_png = _make_png((120, 90, 70))
        res_in = await bridge.generate_illustrated_floorplan(
            space_id=space_id,
            world_id=world.world_id,
            role_id=rid,
            structure_ref_data_url=_data_url(struct_png),
            reference_images=[_data_url(style_png)],
            force=True,
        )
        assert res_in["ok"] is True
        assert res_in["backend"] == "陪伴插件原生生图"
        assert host.submissions[-1]["operation"] == "edit"
        assert [r["role"] for r in host.submissions[-1]["references"]] == ["edit_source", "reference"]

        # 2) Vector map generation (pure generate)
        res_vec = await bridge.generate_illustrated_vector_map(
            world_id=world.world_id,
            role_id=rid,
            force=True,
        )
        assert res_vec["ok"] is True
        assert res_vec["backend"] == "陪伴插件原生生图"
        assert host.submissions[-1]["operation"] == "generate"
        assert host.submissions[-1]["include_character"] is False

        # 3) Mask edit (native mask_edit with exact [edit_source, edit_mask])
        base_png = _make_png((30, 50, 70))
        mask_png = _make_mask()
        res_mask = await bridge.edit_backdrop_with_mask(
            target="indoor",
            edit_prompt="add a sunlit grand piano near the balcony",
            base_image_data_url=_data_url(base_png),
            mask_data_url=_data_url(mask_png),
            space_id=space_id,
            world_id=world.world_id,
            role_id=rid,
        )
        assert res_mask["ok"] is True
        assert res_mask["composited"] is True
        assert host.submissions[-1]["operation"] == "mask_edit"
        assert sorted(r["role"] for r in host.submissions[-1]["references"]) == ["edit_mask", "edit_source"]
        assert "aspect_ratio" not in host.submissions[-1]

        # 4) Mask edit graceful fallback to edit when host rejects mask_edit unsent/unbilled
        host.reject_mask_edit_unsent = True
        res_mask_fb = await bridge.edit_backdrop_with_mask(
            target="indoor",
            edit_prompt="change rug to emerald tapestry",
            base_image_data_url=_data_url(base_png),
            mask_data_url=_data_url(mask_png),
            space_id=space_id,
            world_id=world.world_id,
            role_id=rid,
        )
        assert res_mask_fb["ok"] is True
        assert host.submissions[-2]["operation"] == "mask_edit"
        assert host.submissions[-1]["operation"] == "edit"
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_cep_v2_failure_returns_structured_error_without_fake_success(tmp_path: Path) -> None:
    svc, bridge, host, rid = _build_env(
        tmp_path / "fail",
        fail_response={
            "ok": False,
            "status": "failed",
            "reason": "image_operation_disabled",
            "submitted": False,
            "may_be_billed": False,
            "retryable": False,
        },
    )
    try:
        res = await bridge.generate_scene_art(
            role_id=rid,
            force=True,
            save_to_companion_album=False,
            pin_to_place=False,
        )
        assert res["ok"] is False
        assert res["code"] == "image_generation_failed"
        assert res["reason"] == "image_operation_disabled"
        assert res["scene_art"]["has_art"] is False
        assert "image_operation_disabled" in res["message"]
        assert len(host.artifact_reads) == 0
    finally:
        svc.close()


def test_event_payload_art_job_updated_keeps_kind_and_status_strips_secrets(tmp_path: Path) -> None:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "sse_data",
        offline_weather_only=True,
        config={"enable_online_routing": False},
    )
    try:
        rid, world, _, place = svc.resolve_active_context()
        payload = svc._event_payload(
            "art_job_updated",
            {
                "job": {
                    "job_id": "artjob_test123",
                    "kind": "scene_art",
                    "status": "failed",
                    "role_id": rid,
                    "world_id": world.world_id,
                    "place_id": place.place_id,
                    "error": "SECRET_PROMPT_LEAK_SHOULD_NOT_APPEAR",
                    "message": "INTERNAL_ERROR_MESSAGE",
                    "result": {"prompt": "SECRET_PROMPT_TEXT"},
                }
            },
        )
        assert payload["job_id"] == "artjob_test123"
        assert payload["kind"] == "scene_art"
        assert payload["status"] == "failed"
        assert payload["action"] == "failed"
        assert payload["event_kind"] == "art_job_updated"
        assert "job" not in payload
        assert "error" not in payload
        assert "result" not in payload
        assert "message" not in payload
        assert "SECRET_PROMPT" not in str(payload)
    finally:
        svc.close()


def _make_padded_valid_png(min_size_bytes: int) -> bytes:
    """Create a spec-valid PNG >= min_size_bytes by inserting a valid ancillary chunk before IEND."""
    import struct
    import zlib

    base = _make_png((72, 132, 188), size=(64, 64))
    iend = b"\x00\x00\x00\x00IEND\xaeB`\x82"
    assert base.endswith(iend)
    pad_len = max(0, min_size_bytes - len(base))
    chunk_type = b"mcPd"
    chunk_data = b"\x00" * pad_len
    crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
    chunk = struct.pack(">I", len(chunk_data)) + chunk_type + chunk_data + struct.pack(">I", crc)
    return base[: -len(iend)] + chunk + iend


def test_cep_v2_timeout_300s_and_32mb_artifact_limit_vs_8mb_user_upload() -> None:
    from bridges.approved_artifacts import _IMAGE_LIMIT
    from bridges.scene_art.backends import SceneArtBackendsMixin
    from bridges.scene_art.common import (
        MAX_GENERATED_ARTIFACT_BYTES,
        MAX_PHOTO_UPLOAD_BYTES,
    )

    assert SceneArtBackendsMixin._CEP_V2_IMAGE_POLL_TIMEOUT_S == 300.0
    assert SceneArtBridge._CEP_V2_IMAGE_POLL_TIMEOUT_S == 300.0
    assert _IMAGE_LIMIT == 32 * 1024 * 1024
    assert MAX_GENERATED_ARTIFACT_BYTES == 32 * 1024 * 1024
    assert MAX_PHOTO_UPLOAD_BYTES == 8 * 1024 * 1024


@pytest.mark.asyncio
async def test_cep_v2_accepts_over_8mb_upscaled_generated_png_while_user_upload_stays_8mb(tmp_path: Path) -> None:
    large_png = _make_padded_valid_png(9 * 1024 * 1024)
    assert len(large_png) > 8 * 1024 * 1024
    assert len(large_png) < 32 * 1024 * 1024

    svc, bridge, host, rid = _build_env(tmp_path / "large_art", poll_steps=0)
    host.output_png = large_png
    try:
        # 1) Generated 9 MiB upscaled PNG passes ApprovedArtifacts.read -> _coerce_image_bytes -> disk write & read!
        res = await bridge.generate_scene_art(
            role_id=rid,
            force=True,
            save_to_companion_album=False,
            pin_to_place=True,
        )
        assert res["ok"] is True
        assert res["scene_art"]["has_art"] is True
        art_key = res["art_key"]
        loaded = bridge.get_scene_art_bytes(art_key, role_id=rid)
        assert loaded is not None
        assert len(loaded[0]) == len(large_png)

        # 2) User uploads STILL enforce the strict 8 MiB ceiling!
        with pytest.raises(ValueError, match="8 MB"):
            bridge.save_uploaded_photo_pin(raw_bytes=large_png, filename="oversized.png", role_id=rid)
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_cep_v2_known_error_codes_map_to_friendly_zh_and_preserve_structured_diagnostics(tmp_path: Path) -> None:
    from bridges.scene_art.common import format_image_generation_error

    known_codes = [
        "backend_result_unconfirmed",
        "backend_rate_limited",
        "native_endpoint_rejected",
        "native_endpoints_rejected",
        "image_generation_timeout",
        "artifact_read_failed",
        "gateway_unavailable",
        "connect_error",
        "image_backend_unavailable",
    ]
    for code in known_codes:
        msg = format_image_generation_error("场景画作绘制", code)
        assert code not in msg, f"Raw error code {code} leaked into user-facing Chinese message: {msg}"
        assert "场景画作绘制未能完成：" in msg

    # End-to-end check across scene_art + indoor + vector + mask_edit + art_jobs result_json diagnostics
    svc, bridge, host, rid = _build_env(
        tmp_path / "err_map",
        fail_response={
            "ok": False,
            "status": "unknown",
            "reason": "backend_result_unconfirmed",
            "submitted": True,
            "may_be_billed": True,
            "retryable": False,
            "diagnostics": [{"endpoint_id": "route-1", "status": 502, "reason": "server_error"}],
        },
    )
    try:
        _, world, _, _ = svc.resolve_active_context(role_id=rid)
        spaces = svc.storage.list_indoor_spaces(world.world_id)
        space_id = spaces[0].space_id

        # Scene art job via submit_art_job preserves structured code/reason/http_status in art_jobs result_json
        job_res = await bridge.submit_art_job(
            kind="scene_art",
            role_id=rid,
            world_id=world.world_id,
            coro_factory=lambda: bridge.generate_scene_art(
                role_id=rid,
                force=True,
                save_to_companion_album=False,
                pin_to_place=False,
            ),
            wait_for_completion=True,
        )
        assert job_res["ok"] is False
        assert job_res["code"] == "image_generation_failed"
        assert job_res["reason"] == "backend_result_unconfirmed"
        assert job_res["http_status"] == 502
        assert "backend_result_unconfirmed" not in job_res["message"]
        assert "生图服务暂时未返回确认结果" in job_res["message"]

        stored = bridge.get_art_job(job_res["job_id"], role_id=rid)
        assert stored is not None
        assert stored["status"] == "failed"
        assert stored["result"]["code"] == "image_generation_failed"
        assert stored["result"]["reason"] == "backend_result_unconfirmed"
        assert stored["result"]["http_status"] == 502
        assert "backend_result_unconfirmed" not in stored["error"]

        # Sibling backdrop generators (indoor, vector, mask_edit) also map known errors cleanly
        host.fail_response = {
            "ok": False,
            "status": "failed",
            "reason": "gateway_unavailable",
            "http_status": 503,
            "submitted": False,
            "may_be_billed": False,
            "retryable": True,
        }
        res_in = await bridge.generate_illustrated_floorplan(
            space_id=space_id, world_id=world.world_id, role_id=rid, force=True,
        )
        assert res_in["ok"] is False
        assert res_in["reason"] == "gateway_unavailable"
        assert res_in["http_status"] == 503
        assert "gateway_unavailable" not in res_in["message"]
        assert "网关暂时不可用" in res_in["message"]

        res_vec = await bridge.generate_illustrated_vector_map(
            world_id=world.world_id, role_id=rid, force=True,
        )
        assert res_vec["ok"] is False
        assert res_vec["reason"] == "gateway_unavailable"
        assert res_vec["http_status"] == 503
        assert "gateway_unavailable" not in res_vec["message"]

        res_mask = await bridge.edit_backdrop_with_mask(
            target="indoor",
            edit_prompt="add piano",
            base_image_data_url=_data_url(_make_png((30, 50, 70))),
            mask_data_url=_data_url(_make_mask()),
            space_id=space_id,
            world_id=world.world_id,
            role_id=rid,
        )
        assert res_mask["ok"] is False
        assert res_mask["reason"] == "gateway_unavailable"
        assert res_mask["http_status"] == 503
        assert "gateway_unavailable" not in res_mask["message"]
    finally:
        svc.close()
