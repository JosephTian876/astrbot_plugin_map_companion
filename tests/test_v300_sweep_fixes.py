"""Unit tests for v3.0.0 LLM & VLM timeout sweep fixes:
1. Class 3: 90s LLM scene-prompt timeout (all 5 paths) & 90s AI indoor remodel timeout
2. Class 3: 45s default VLM art review timeout with 10s Tier-1 decision probe
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.scene_art_bridge import SCENE_PROMPT_LLM_TIMEOUT_S, SceneArtBridge
from core.art_review_gate import (
    DEFAULT_VLM_REVIEW_TIMEOUT_S,
    TIER1_DECISION_PROBE_TIMEOUT_S,
    ArtVisionReviewGate,
)
from core.map_service import AI_INDOOR_REMODEL_LLM_TIMEOUT_S, MapCompanionService


def _make_png_bytes(color: tuple[int, int, int] = (120, 160, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


# =====================================================================
# 1. Class 3 — SceneArtBridge 90s LLM Prompt Crafting Timeouts (5 paths)
# =====================================================================


@pytest.mark.asyncio
async def test_scene_art_bridge_all_five_llm_paths_use_90s_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    assert SCENE_PROMPT_LLM_TIMEOUT_S == 90.0

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        recorded_timeouts: list[float | None] = []
        orig_wait_for = asyncio.wait_for

        async def _spy_wait_for(aw: Any, timeout: float | None = None) -> Any:
            recorded_timeouts.append(timeout)
            return await orig_wait_for(aw, timeout=timeout)

        monkeypatch.setattr(asyncio, "wait_for", _spy_wait_for)

        class _Prov:
            id = "p_test"

            async def text_chat(self, prompt: str = "", system_prompt: str = "", **kwargs: Any) -> Any:
                return SimpleNamespace(completion_text="sunlit cozy room, warm lamp")

        async def _llm_gen(chat_provider_id: str = "", prompt: str = "", system_prompt: str = "", **kwargs: Any) -> Any:
            return SimpleNamespace(completion_text="rainy cafe window, soft bokeh")

        async def _injected(sys_p: str, usr_p: str) -> str:
            return "autumn park bench, falling leaves"

        # Path 1: Explicit provider_id via ctx.get_provider_by_id().text_chat
        ctx_p1 = SimpleNamespace(get_provider_by_id=lambda pid: _Prov() if pid == "p_exp" else None)
        br1 = SceneArtBridge(svc, astrbot_context=ctx_p1)
        txt, pid, err = await br1._call_text_llm_detailed("sys", "usr", provider_id="p_exp")
        assert txt and pid == "p_exp" and err == ""

        # Path 2: Explicit provider_id via ctx.llm_generate (no get_provider_by_id)
        ctx_p2 = SimpleNamespace(llm_generate=_llm_gen)
        br2 = SceneArtBridge(svc, astrbot_context=ctx_p2)
        txt, pid, err = await br2._call_text_llm_detailed("sys", "usr", provider_id="p_gen")
        assert txt and pid == "p_gen" and err == ""

        # Path 3: Injected callable (_llm_callable)
        br3 = SceneArtBridge(svc, llm_callable=_injected)
        txt, _, err = await br3._call_text_llm_detailed("sys", "usr")
        assert txt and err == ""

        # Path 4: Default ctx.get_using_provider().text_chat
        ctx_p4 = SimpleNamespace(get_using_provider=lambda: _Prov())
        br4 = SceneArtBridge(svc, astrbot_context=ctx_p4)
        txt, _, err = await br4._call_text_llm_detailed("sys", "usr")
        assert txt and err == ""

        # Path 5: Default ctx.llm_generate
        async def _get_pid(umo: str = "") -> str:
            return "p_default"

        ctx_p5 = SimpleNamespace(llm_generate=_llm_gen, get_current_chat_provider_id=_get_pid)
        br5 = SceneArtBridge(svc, astrbot_context=ctx_p5)
        txt, pid, err = await br5._call_text_llm_detailed("sys", "usr")
        assert txt and pid == "p_default" and err == ""

        assert recorded_timeouts == [90.0, 90.0, 90.0, 90.0, 90.0]

        # Configurable override via service config
        svc.config["scene_prompt_llm_timeout_seconds"] = 120.0
        recorded_timeouts.clear()
        txt, _, err = await br3._call_text_llm_detailed("sys", "usr")
        assert txt and err == ""
        assert recorded_timeouts == [120.0]

        svc.close()


# =====================================================================
# 2. Class 3 — MapCompanionService.ai_remodel_indoor_space 90s Timeout
# =====================================================================


@pytest.mark.asyncio
async def test_indoor_ai_remodel_uses_90s_llm_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    assert AI_INDOOR_REMODEL_LLM_TIMEOUT_S == 90.0

    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={})
        try:
            recorded_timeouts: list[float | None] = []
            orig_wait_for = asyncio.wait_for

            async def _spy_wait_for(aw: Any, timeout: float | None = None) -> Any:
                recorded_timeouts.append(timeout)
                return await orig_wait_for(aw, timeout=timeout)

            monkeypatch.setattr(asyncio, "wait_for", _spy_wait_for)

            async def _fake_remodel_llm(sys_p: str, usr_p: str) -> str:
                return json.dumps(
                    {
                        "summary": "把书房改成落地窗琴房",
                        "changes": ["书房升级为落地窗琴房"],
                        "floors": [
                            {
                                "floor_id": "F1",
                                "label": "1层",
                                "level": 1,
                                "rooms": [
                                    {
                                        "room_id": "piano_study",
                                        "name": "落地窗琴房",
                                        "x": 40,
                                        "y": 50,
                                        "w": 240,
                                        "h": 200,
                                        "flooring": "oak_plank",
                                        "furniture": [{"type": "piano", "label": "三角钢琴", "x": 120, "y": 110, "rotation": 0}],
                                    }
                                ],
                            }
                        ],
                    },
                    ensure_ascii=False,
                )

            svc._llm_callable = _fake_remodel_llm
            res = await svc.ai_remodel_indoor_space({"instruction": "把书房改成带落地窗的琴房"})
            assert res["ok"] is True
            assert res["used_llm"] is True
            assert recorded_timeouts == [90.0]
        finally:
            svc.close()


# =====================================================================
# 3. Class 3 — ArtVisionReviewGate 45s VLM & 10s Tier-1 Probe Timeouts
# =====================================================================


@pytest.mark.asyncio
async def test_art_review_gate_45s_vlm_and_10s_tier1_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEFAULT_VLM_REVIEW_TIMEOUT_S == 45.0
    assert TIER1_DECISION_PROBE_TIMEOUT_S == 10.0

    gate_default = ArtVisionReviewGate()
    assert gate_default.timeout_seconds == 45.0
    assert gate_default.tier1_timeout_seconds == 10.0

    recorded_timeouts: list[float | None] = []
    orig_wait_for = asyncio.wait_for

    async def _spy_wait_for(aw: Any, timeout: float | None = None) -> Any:
        recorded_timeouts.append(timeout)
        return await orig_wait_for(aw, timeout=timeout)

    monkeypatch.setattr(asyncio, "wait_for", _spy_wait_for)
    png = _make_png_bytes()

    # Tier-1 classify_questions probe uses 10.0s
    class _DecisionClassify:
        async def classify_questions(self, state: dict[str, Any], questions: dict[str, Any], images: list[Any] | None = None) -> dict[str, Any]:
            return {"art_review": {"choice": "pass", "confidence": 0.95}}

    gate_t1a = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True},
        decision_service_getter=lambda: _DecisionClassify(),
    )
    res_t1a = await gate_t1a.review_image(png, target="scene", context_meta={"place_name": "书房"})
    assert res_t1a.passed is True and res_t1a.tier == "tier1_decision"
    assert recorded_timeouts[-1] == 10.0

    # Tier-1 ask() probe also uses 10.0s
    class _DecisionAsk:
        async def ask(self, questions: dict[str, Any], state: dict[str, Any] | None = None, images: list[Any] | None = None) -> dict[str, Any]:
            return {"art_review": {"choice": "pass", "confidence": 0.9}}

    gate_t1b = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True},
        decision_service_getter=lambda: _DecisionAsk(),
    )
    res_t1b = await gate_t1b.review_image(png, target="scene", context_meta={"place_name": "客厅"})
    assert res_t1b.passed is True and res_t1b.tier == "tier1_decision"
    assert recorded_timeouts[-1] == 10.0

    # Tier-2 injected vision callable uses 45.0s
    async def _fake_vision(prompt: str, data_url: str) -> str:
        return json.dumps({"verdict": "pass", "issues": [], "prompt_patch": ""})

    gate_t2_inj = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True},
        vision_callable=_fake_vision,
    )
    res_t2a = await gate_t2_inj.review_image(png, target="floorplan", context_meta={"space_name": "小屋"})
    assert res_t2a.passed is True and res_t2a.tier == "tier2_vlm"
    assert recorded_timeouts[-1] == 45.0

    # Tier-2 AstrBot VLM provider.text_chat uses 45.0s
    class _FakeVLM:
        async def text_chat(self, prompt: str = "", image_urls: list[str] | None = None, **kwargs: Any) -> Any:
            return SimpleNamespace(completion_text=json.dumps({"verdict": "pass", "issues": [], "prompt_patch": ""}))

    fake_ctx = SimpleNamespace(get_all_providers=lambda: [_FakeVLM()])
    gate_t2_ctx = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True},
        astrbot_context_getter=lambda: fake_ctx,
    )
    res_t2b = await gate_t2_ctx.review_image(png, target="scene", context_meta={"place_name": "书房"})
    assert res_t2b.passed is True and res_t2b.tier == "tier2_vlm"
    assert recorded_timeouts[-1] == 45.0
