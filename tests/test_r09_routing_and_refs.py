"""General image routing, task-level model attribution and reference boundaries (R09-04 & R09-10)."""

from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService


REPO_ROOT = Path(__file__).resolve().parents[1]


def _encode(color: str = "blue", fmt: str = "PNG", size: tuple[int, int] = (32, 32)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, format=fmt)
    return buf.getvalue()


def _data_url(raw: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


@pytest.fixture
def bridge_factory(tmp_path: Path):
    services: list[MapCompanionService] = []

    def _make(*, config: dict | None = None, host_api=None) -> SceneArtBridge:
        svc = MapCompanionService(
            plugin_root=REPO_ROOT,
            data_dir=tmp_path / f"svc_{len(services)}",
            config={"enable_online_routing": False, **(config or {})},
            offline_weather_only=True,
        )
        services.append(svc)
        svc.resolve_active_context()
        return SceneArtBridge(svc, host_api_fn=(lambda: host_api))

    yield _make
    for svc in services:
        svc.storage.close()


# ---------------------------------------------------------------------------
# R09-04: General image routing (no unsafe cross-provider fallback) & task attribution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_r09_04_submitted_or_refused_backend_never_transfers_to_other_provider(bridge_factory, monkeypatch):
    openai_calls: list[dict] = []

    async def fake_openai(prompt, **kwargs):
        openai_calls.append({"prompt": prompt, **kwargs})
        return _encode("green"), "自定义生图服务 (gpt-image-1)", False

    # 1. TimeoutError / unknown submission state in private_companion must NOT spill to openai_compatible
    timeout_host = SimpleNamespace(
        generate_world_scene_image=AsyncMock(side_effect=asyncio.TimeoutError("upstream hung"))
    )
    bridge = bridge_factory(
        config={
            "image_backend_preference": "auto",
            "custom_image_api_url": "https://api.example.invalid/v1",
            "custom_image_api_key": "sk-test-only",
            "custom_image_model": "gpt-image-1",
        },
        host_api=timeout_host,
    )
    monkeypatch.setattr(bridge, "_invoke_openai_compatible_image", fake_openai)
    res = await bridge._invoke_image_backend_detailed(
        "private lakeside memory",
        role_id="role_a",
        cache_key="ck_timeout",
        operation="generate",
    )
    assert res is None
    assert len(openai_calls) == 0

    # 2. Explicit refusal dict (submitted=False, retryable=False / refused=True) must NOT spill either
    refused_host = SimpleNamespace(
        generate_world_scene_image=AsyncMock(
            return_value={
                "ok": False,
                "submitted": False,
                "may_be_billed": False,
                "retryable": False,
                "refused": True,
                "reason": "authorization_denied",
            }
        )
    )
    bridge2 = bridge_factory(
        config={
            "image_backend_preference": "auto",
            "custom_image_api_url": "https://api.example.invalid/v1",
            "custom_image_api_key": "sk-test-only",
            "custom_image_model": "gpt-image-1",
        },
        host_api=refused_host,
    )
    monkeypatch.setattr(bridge2, "_invoke_openai_compatible_image", fake_openai)
    res2 = await bridge2._invoke_image_backend_detailed(
        "private room",
        role_id="role_a",
        cache_key="ck_refused",
        operation="generate",
    )
    assert res2 is None
    assert len(openai_calls) == 0

    # 3. Only explicit submitted=False, may_be_billed=False, retryable=True allows auto fallback
    retryable_host = SimpleNamespace(
        generate_world_scene_image=AsyncMock(
            return_value={
                "ok": False,
                "submitted": False,
                "may_be_billed": False,
                "retryable": True,
                "reason": "backend_not_configured",
            }
        )
    )
    bridge3 = bridge_factory(
        config={
            "image_backend_preference": "auto",
            "custom_image_api_url": "https://api.example.invalid/v1",
            "custom_image_api_key": "sk-test-only",
            "custom_image_model": "gpt-image-1",
        },
        host_api=retryable_host,
    )
    monkeypatch.setattr(bridge3, "_invoke_openai_compatible_image", fake_openai)
    res3 = await bridge3._invoke_image_backend_detailed(
        "sunset cafe",
        role_id="role_a",
        cache_key="ck_retryable",
        operation="generate",
    )
    assert res3 is not None
    assert len(openai_calls) == 1


@pytest.mark.asyncio
async def test_r09_04_concurrent_roles_preserve_task_level_model_attribution(bridge_factory, monkeypatch):
    role_a_started = asyncio.Event()
    role_a_release = asyncio.Event()

    async def fake_host_gen(prompt="", role_id="", **kwargs):
        if role_id == "role_alpha":
            role_a_started.set()
            await role_a_release.wait()
            return {
                "image_bytes": _encode("red"),
                "provider_id": "private_companion",
                "model_id": "companion-model-alpha",
                "operation_key": "op-alpha-001",
            }
        return {
            "image_bytes": _encode("green"),
            "provider_id": "private_companion",
            "model_id": "companion-model-beta",
            "operation_key": "op-beta-002",
        }

    host = SimpleNamespace(generate_world_scene_image=AsyncMock(side_effect=fake_host_gen))
    bridge = bridge_factory(
        config={"enable_art_vision_review": False},
        host_api=host,
    )
    svc = bridge.service
    # Seed two independent roles in storage
    svc.resolve_active_context(role_id="role_alpha")
    svc.resolve_active_context(role_id="role_beta")

    task_a = asyncio.create_task(
        bridge.generate_scene_art(role_id="role_alpha", force=True, custom_note="红叶公园")
    )
    await asyncio.wait_for(role_a_started.wait(), timeout=3.0)
    res_b = await bridge.generate_scene_art(role_id="role_beta", force=True, custom_note="翠绿花园")
    role_a_release.set()
    res_a = await task_a

    assert res_a["ok"] and res_b["ok"]
    assert res_a["attribution"]["provider_id"] == "private_companion"
    assert res_a["attribution"]["model_id"] == "companion-model-alpha"
    assert res_a["attribution"]["operation_key"] == "op-alpha-001"
    assert res_a["attribution"]["review_status"] == "unreviewed"

    assert res_b["attribution"]["provider_id"] == "private_companion"
    assert res_b["attribution"]["model_id"] == "companion-model-beta"
    assert res_b["attribution"]["operation_key"] == "op-beta-002"
    assert res_b["attribution"]["review_status"] == "unreviewed"


# ---------------------------------------------------------------------------
# R09-10: Per-provider reference limits, MIME preservation & boundary guards
# ---------------------------------------------------------------------------


def test_r09_10_capabilities_report_honest_per_provider_reference_limits(bridge_factory):
    # Case 1: custom openai_compatible only -> 1 standalone ref, 0 extra style refs with base
    bridge_oai = bridge_factory(
        config={
            "custom_image_api_url": "https://api.example.invalid/v1",
            "custom_image_api_key": "sk-test",
        }
    )
    caps_oai = bridge_oai.get_studio_capabilities()
    oai = next(p for p in caps_oai["providers"] if p["id"] == "openai_compatible")
    assert oai["max_reference_images"] == 1
    assert oai["max_style_references_with_base"] == 0
    assert oai["supported_reference_types"] == ["image/png", "image/jpeg", "image/webp"]

    # Case 2: companion qzone_life_images only (no native image ext, no edit hook) -> 0 refs
    life_only_host = SimpleNamespace(
        controller=SimpleNamespace(
            session=SimpleNamespace(
                application=SimpleNamespace(qzone_life_images=SimpleNamespace(generate=AsyncMock()))
            )
        )
    )
    bridge_life = bridge_factory(host_api=life_only_host)
    caps_life = bridge_life.get_studio_capabilities()
    pc_life = next(p for p in caps_life["providers"] if p["id"] == "private_companion")
    assert pc_life["max_reference_images"] == 0
    assert pc_life["supports_reference"] is False

    # Case 3: companion native image extension -> 3 refs + 3 style refs with base
    native_host = SimpleNamespace(
        controller=SimpleNamespace(
            native_extensions=SimpleNamespace(service=lambda name: object() if name == "image" else None)
        )
    )
    bridge_nat = bridge_factory(host_api=native_host)
    caps_nat = bridge_nat.get_studio_capabilities()
    pc_nat = next(p for p in caps_nat["providers"] if p["id"] == "private_companion")
    assert pc_nat["max_reference_images"] == 3
    assert pc_nat["max_style_references_with_base"] == 3
    assert pc_nat["supported_reference_types"] == ["image/png", "image/jpeg", "image/webp"]


@pytest.mark.asyncio
async def test_r09_10_openai_preserves_jpeg_webp_mime_and_rejects_excess_refs(bridge_factory, monkeypatch):
    bridge = bridge_factory(
        config={
            "image_backend_preference": "openai_compatible",
            "custom_image_api_url": "https://api.example.invalid/v1",
            "custom_image_api_key": "sk-test",
            "custom_image_model": "gpt-image-1",
        }
    )
    jpeg_bytes = _encode("orange", "JPEG")
    webp_bytes = _encode("purple", "WEBP")
    png_bytes = _encode("blue", "PNG")

    # 1. Exceeding openai_compatible limit (>1 ref without base, or any extra ref with base) fails before dispatch
    with pytest.raises(ValueError, match="参考图"):
        await bridge.generate_illustrated_floorplan(
            reference_images=[_data_url(jpeg_bytes, "image/jpeg"), _data_url(webp_bytes, "image/webp")],
            provider="openai_compatible",
        )

    with pytest.raises(ValueError, match="参考图"):
        await bridge.generate_illustrated_floorplan(
            structure_ref_data_url=_data_url(png_bytes, "image/png"),
            reference_images=[_data_url(jpeg_bytes, "image/jpeg")],
            provider="openai_compatible",
        )

    # 2. > MAX_REFERENCE_IMAGES (4 images) rejected cleanly instead of silently truncating
    with pytest.raises(ValueError, match="上限|最多|参考图"):
        bridge._parse_reference_list([png_bytes, jpeg_bytes, webp_bytes, png_bytes])

    # 3. Single JPEG reference sent to openai_compatible preserves image/jpeg & source.jpg
    captured_fields: list[tuple[str, str | None, str | None]] = []

    class _FakeResp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self, content_type=None):
            return {"data": [{"b64_json": base64.b64encode(png_bytes).decode("ascii")}]}

    class _FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, url, *, headers=None, data=None, json=None, proxy=None):
            if data is not None and hasattr(data, "_fields"):
                for type_options, _hdrs, _val in data._fields:
                    captured_fields.append(
                        (
                            str(type_options.get("name") or ""),
                            type_options.get("filename"),
                            _hdrs.get("Content-Type"),
                        )
                    )
            return _FakeResp()

    import aiohttp
    monkeypatch.setattr(aiohttp, "ClientSession", _FakeSession)

    got = await bridge._invoke_openai_compatible_image(
        "cozy studio",
        operation="edit",
        reference_images=(jpeg_bytes,),
    )
    assert got is not None
    img_field = [f for f in captured_fields if f[0] == "image"]
    assert img_field == [("image", "source.jpg", "image/jpeg")]


@pytest.mark.asyncio
async def test_r09_10_native_companion_receives_exact_reference_count_and_mimes(bridge_factory, monkeypatch):
    received: list[tuple[str, str, bytes]] = []
    png_bytes = _encode("blue", "PNG")
    jpeg_bytes = _encode("orange", "JPEG")
    webp_bytes = _encode("purple", "WEBP")
    out_png = _encode("green", "PNG")

    class _FakeRef:
        def __init__(self, reference_id, role, mime_type, content):
            self.reference_id = reference_id
            self.role = role
            self.mime_type = mime_type
            self.content = content

    class _FakeInv:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class _FakeStore:
        def artifact(self, _scope, _aid):
            return {}, out_png

    class _FakeOwner:
        store = _FakeStore()

        async def execute(self, inv, *, references=(), **_kw):
            for r in references:
                received.append((r.role, r.mime_type, r.content))
            return {
                "state": "succeeded",
                "scope": "private",
                "receipt": {
                    "model_id": "native-multi-ref-v2",
                    "artifacts": [{"artifact_id": "art-1"}],
                },
            }

    owner = _FakeOwner()
    bridge = bridge_factory(config={"enable_art_vision_review": False})
    from bridges.scene_art.common import _IMAGE_TASK_RECEIPT

    receipt: dict = {}
    tok = _IMAGE_TASK_RECEIPT.set(receipt)
    try:
        res = await bridge._run_companion_native_owner(
            owner=owner,
            inv_cls=_FakeInv,
            ref_cls=_FakeRef,
            prompt="watercolor loft",
            role_id="role_a",
            cache_key="ck_nat",
            operation="edit",
            include_character=False,
            base_image=png_bytes,
            mask_bytes=None,
            structure_ref=None,
            reference_images=(jpeg_bytes, webp_bytes),
            aspect_ratio="3:2",
        )
    finally:
        _IMAGE_TASK_RECEIPT.reset(tok)

    assert res is not None
    assert [(role, mime) for role, mime, _ in received] == [
        ("edit_source", "image/png"),
        ("style", "image/jpeg"),
        ("style", "image/webp"),
    ]
    assert receipt["provider_id"] == "private_companion"
    assert receipt["model_id"] == "native-multi-ref-v2"
    assert receipt["reference_count_sent"] == 3
    assert receipt["reference_mime_types"] == ["image/png", "image/jpeg", "image/webp"]
