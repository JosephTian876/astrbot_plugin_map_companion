"""No original image or private context is sent to unselected reviewers."""

import asyncio
import base64
import io
from contextvars import ContextVar
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image, PngImagePlugin

from core.art_review_gate import ArtVisionReviewGate


@pytest.fixture
def sample():
    out = io.BytesIO()
    tags = PngImagePlugin.PngInfo()
    tags.add_text("note", "private-test-marker")
    Image.new("RGB", (80, 64), "green").save(out, "PNG", pnginfo=tags)
    return out.getvalue()


def reviewer(pid, modalities=("image",)):
    return SimpleNamespace(
        id=pid,
        provider_config={"id": pid, "modalities": list(modalities)},
        text_chat=AsyncMock(return_value='{"verdict":"pass"}'),
    )


def gate_for(selected, *, choice="chosen", route=None):
    other = reviewer("unselected")
    decision = SimpleNamespace(ask=AsyncMock(return_value={"art_review": "pass"}))
    context = SimpleNamespace(
        get_provider_by_id=lambda _: selected,
        get_all_providers=Mock(return_value=[other]),
        get_using_provider=Mock(return_value=other),
        decision=decision,
    )
    gate = ArtVisionReviewGate(
        config_getter=lambda: {
            "enable_art_vision_review": True,
            "vision_provider_map_analyze": choice,
        },
        astrbot_context_getter=lambda: context,
        task_model_route_getter=route,
    )
    return gate, context, other


@pytest.mark.parametrize(
    "selected",
    [None, reviewer("wrong"), reviewer("chosen", ["text"]), reviewer("chosen", [])],
)
async def test_invalid_or_unconfirmed_model_does_not_dispatch(selected, sample):
    gate, context, other = gate_for(selected)
    result = await gate.review_image(sample)
    context.decision.ask.assert_not_called()
    other.text_chat.assert_not_called()
    if selected:
        selected.text_chat.assert_not_called()
    assert result.tier == "skipped" and result.skipped_reason


@pytest.mark.parametrize(
    "reason", [TimeoutError(), ValueError("refused"), "", "invalid response"]
)
async def test_unconfirmed_result_does_not_cross_dispatch_or_redraw(reason, sample):
    selected = reviewer("chosen")
    if isinstance(reason, str):
        selected.text_chat.return_value = reason
    else:
        selected.text_chat.side_effect = reason
    gate, context, other = gate_for(selected)
    regen = AsyncMock()
    data, _, receipt = await gate.review_and_refine(
        initial_bytes=sample,
        initial_backend="local",
        base_prompt="green",
        target="scene",
        context_meta={},
        regenerate_fn=regen,
    )
    selected.text_chat.assert_awaited_once()
    context.decision.ask.assert_not_called()
    other.text_chat.assert_not_called()
    regen.assert_not_called()
    assert data == sample and receipt["final_review"]["tier"] == "skipped"


async def test_only_review_route_and_clean_thumbnail_are_used(sample):
    selected = reviewer("chosen")
    route = Mock(
        return_value={"provider": "chosen", "fallback": "other", "connected": True}
    )
    gate, context, other = gate_for(selected, choice="", route=route)
    result = await gate.review_image(
        sample, context_meta={"status_line": "private-test-marker"}
    )
    assert result.provider_id == "chosen" and result.passed
    route.assert_called_once_with("image.review")
    context.decision.ask.assert_not_called()
    other.text_chat.assert_not_called()
    sent = selected.text_chat.await_args.kwargs
    assert "private-test-marker" not in sent["prompt"]
    data = base64.b64decode(sent["image_urls"][0].split(",")[1])
    assert b"private-test-marker" not in data and data != sample
    assert Image.open(io.BytesIO(data)).size == (80, 64)


async def test_missing_decoder_and_corrupt_bytes_never_pass_through(
    sample, monkeypatch
):
    selected = reviewer("chosen")
    gate, context, other = gate_for(selected)
    assert (await gate.review_image(b"private-test-marker")).tier == "skipped"
    monkeypatch.setattr("core.art_review_gate.Image", None)
    assert (await gate.review_image(sample)).tier == "skipped"
    selected.text_chat.assert_not_called()
    context.decision.ask.assert_not_called()
    other.text_chat.assert_not_called()


async def test_no_automatic_provider_enumeration_or_retry_after_decision_timeout(
    sample,
):
    gate, context, other = gate_for(None, choice="")
    context.decision = None
    assert (await gate.review_image(sample)).tier == "skipped"
    context.get_all_providers.assert_not_called()
    context.get_using_provider.assert_not_called()
    other.text_chat.assert_not_called()


async def test_overlapping_roles_only_see_their_own_review(sample):
    chosen = ContextVar("role")
    started = asyncio.Event()
    done = asyncio.Event()
    models = {key: reviewer(key) for key in ("left", "right")}

    async def first(**kwargs):
        started.set()
        await done.wait()
        return '{"verdict":"pass"}'

    models["left"].text_chat.side_effect = first
    gate = ArtVisionReviewGate(
        config_getter=lambda: {"vision_provider_map_analyze": chosen.get()},
        astrbot_context_getter=lambda: SimpleNamespace(get_provider_by_id=models.get),
    )
    chosen.set("left")
    left = asyncio.create_task(
        gate.review_image(sample, context_meta={"place_name": "LeftSite"})
    )
    await asyncio.wait_for(started.wait(), timeout=3)
    chosen.set("right")
    right = await gate.review_image(sample, context_meta={"place_name": "RightSite"})
    done.set()
    assert right.provider_id == "right" and (await left).provider_id == "left"
    for key, model in models.items():
        model.text_chat.assert_awaited_once()
        prompt = model.text_chat.await_args.kwargs["prompt"]
        assert ("LeftSite" in prompt) == (key == "left")
        assert ("RightSite" in prompt) == (key == "right")


async def test_changing_provider_during_resize_sends_nothing(sample, monkeypatch):
    selected = reviewer("chosen")
    config = {"vision_provider_map_analyze": "chosen"}
    gate = ArtVisionReviewGate(
        config_getter=lambda: config,
        astrbot_context_getter=lambda: SimpleNamespace(
            get_provider_by_id=lambda _: selected
        ),
    )

    def changed(*args, **kwargs):
        config["vision_provider_map_analyze"] = "other"
        return b"scaled", "image/jpeg"

    monkeypatch.setattr("core.art_review_gate.downscale_image_for_review", changed)
    result = await gate.review_image(sample)
    assert result.skipped_reason == "review_selection_changed"
    selected.text_chat.assert_not_called()
