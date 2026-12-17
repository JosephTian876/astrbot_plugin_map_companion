"""Verify pixel preservation with a synthetic provider that ignores the mask."""

import base64
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from bridges.scene_art import common
from bridges.scene_art_bridge import SceneArtBridge
from core.map_service import MapCompanionService
from transport.handlers_media import (
    h_world_backdrop_edit,
    h_world_backdrop_generate,
    h_world_backdrop_mode,
)


def encode(image, fmt="PNG"):
    out = io.BytesIO()
    image.save(out, format=fmt)
    return out.getvalue()


def image_url(image, fmt="PNG"):
    return (
        f"data:image/{fmt.lower()};base64,"
        + base64.b64encode(encode(image, fmt)).decode()
    )


def selected():
    mask = Image.new("L", (79, 55), 0)
    mask.paste(255, (25, 12, 50, 42))
    return mask


@pytest.fixture
def studio(tmp_path):
    service = MapCompanionService(
        plugin_root=Path(__file__).resolve().parents[1],
        data_dir=tmp_path,
        config={"enable_online_routing": False},
        offline_weather_only=True,
    )
    try:
        service.resolve_active_context()
        yield SceneArtBridge(service)
    finally:
        service.storage.close()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
@pytest.mark.parametrize("native", [True, False])
async def test_ignoring_provider_never_overwrites_outside_pixels(
    studio, fmt, native, monkeypatch
):
    mask = selected()
    base = Image.new("RGBA", mask.size)
    base.putdata(
        [
            (x * 3, y * 4, 71, (x + y) % 255)
            for y in range(mask.height)
            for x in range(mask.width)
        ]
    )
    if fmt == "JPEG":
        base = base.convert("RGB")
    original = Image.open(io.BytesIO(encode(base, fmt))).convert("RGBA")
    replacement = encode(Image.new("RGB", (200, 200), "red"))
    backend = AsyncMock(return_value=(replacement, "synthetic", native))
    monkeypatch.setattr(studio, "_invoke_image_backend_detailed", backend)
    result = await studio.edit_backdrop_with_mask(
        edit_prompt="红色",
        base_image_data_url=image_url(base, fmt),
        mask_data_url=image_url(mask),
    )
    assert result["ok"]
    backend.assert_awaited_once()
    raw, mime, _ = studio.get_map_art_bytes(result["art_key"])
    assert mime == "image/png"
    with Image.open(io.BytesIO(raw)) as saved:
        assert saved.size == original.size
        edited = saved.convert("RGBA")
        for y in range(mask.height):
            for x in range(mask.width):
                point = (x, y)
                if not mask.getpixel(point):
                    assert edited.getpixel(point) == original.getpixel(point)
        assert edited.getpixel((40, 27)) == (255, 0, 0, 255)


@pytest.mark.parametrize("empty", [True, False])
async def test_blank_mask_or_missing_decoder_never_calls_provider(
    studio, monkeypatch, empty
):
    base = image_url(Image.new("RGB", (79, 55), "blue"))
    mask = image_url(
        Image.new("RGBA", (79, 55), (255, 255, 255, 0)) if empty else selected()
    )
    if not empty:
        monkeypatch.setattr(common, "Image", None)
    backend = AsyncMock(return_value=None)
    monkeypatch.setattr(studio, "_invoke_image_backend_detailed", backend)
    with pytest.raises(ValueError):
        await studio.edit_backdrop_with_mask(
            edit_prompt="红色", base_image_data_url=base, mask_data_url=mask
        )
    backend.assert_not_called()


def test_missing_decoder_blocks_unverified_composite(monkeypatch):
    monkeypatch.setattr(common, "Image", None)
    with pytest.raises(ValueError):
        common.composite_masked_edit(b"base", b"result", b"mask")


@pytest.mark.parametrize(
    "handler,old,new",
    [
        (h_world_backdrop_mode, "mode", "backdrop_mode"),
        (h_world_backdrop_generate, "ref_images", "reference_images"),
        (h_world_backdrop_generate, "ref_strength", "strength"),
        (h_world_backdrop_edit, "edit_strength", "strength"),
        (h_world_backdrop_edit, "ref_images", "reference_images"),
    ],
)
async def test_conflicting_legacy_fields_stop_before_submission(handler, old, new):
    req = SimpleNamespace(json=AsyncMock(return_value={old: "older", new: "newer"}))
    result = await handler(SimpleNamespace(), req)
    assert result.status == 400 and old in str(result.body) and new in str(result.body)


async def test_legacy_editor_keeps_strength_and_references(studio, monkeypatch):
    dispatch = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(studio, "edit_backdrop_with_mask", dispatch)

    async def submit(**params):
        return await params["coro_factory"]()

    monkeypatch.setattr(studio, "submit_art_job", submit)
    req = SimpleNamespace(
        json=AsyncMock(return_value={"edit_strength": 0.21, "ref_images": ["sample"]})
    )
    result = await h_world_backdrop_edit(
        SimpleNamespace(scene_art_bridge=studio, service=studio.service), req
    )
    assert result.status == 200
    assert dispatch.await_args.kwargs["strength"] == 0.21
    assert dispatch.await_args.kwargs["reference_images"] == ["sample"]


async def test_stale_layout_is_not_overwritten_when_edit_completes(studio, monkeypatch):
    service = studio.service
    _, world, _, place = service.resolve_active_context()
    space = service.storage.get_indoor_space(place.indoor_space_id)

    async def render(*args, **kwargs):
        space.layout_rev += 1
        service.storage.upsert_indoor_space(space)
        return encode(Image.new("RGB", (79, 55), "red")), "test", True

    monkeypatch.setattr(studio, "_invoke_image_backend_detailed", render)
    with pytest.raises(ValueError, match="已变化"):
        await studio.edit_backdrop_with_mask(
            edit_prompt="红色",
            base_image_data_url=image_url(Image.new("RGB", (79, 55), "blue")),
            mask_data_url=image_url(selected()),
            world_id=world.world_id,
            space_id=space.space_id,
        )
    assert not list(studio.map_art_dir.glob("ed_*"))
    assert service.storage.get_indoor_space(space.space_id).to_dict() == space.to_dict()
