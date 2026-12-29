"""Tests for Wave 7 Gemini Decision 2 fixes in map_companion:

1. ``core/art_review_gate.py``:
   - Sends ``criteria: {choice: desc}`` instead of ``choices: [...]``
   - Serializes ``context_meta`` to clean JSON string (not raw dict)
   - Unwraps ``LayaDecisionService``/``LayaDecisionPort`` ``{"status":"ok","answers":{"art_review":...}}`` envelope
   - Passes official ``DecisionInputContent`` image dict with ``resolution="medium"``
   - True Tier-1 Decision -> Tier-2 VLM escalation (short-circuits clear high-confidence pass
     without calling VLM; escalates on low confidence < threshold or reject/uncertain)
   - Skips non-multimodal decision backends cleanly (never blind-judging images)
2. ``bridges/scene_art/media_jobs.py`` & ``bridges/scene_art/providers.py``:
   - ``_evaluate_visual_shift_worthy`` falls back to ``companion_bridge`` / context ``LayaDecisionPort``
     when AstrBot ``context.decision`` is unavailable or errors.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridges.companion_bridge import CompanionBridge
from bridges.scene_art_bridge import SceneArtBridge
from core.art_review_gate import (
    DEFAULT_TIER1_CONFIDENCE_THRESHOLD,
    REVIEW_RUBRIC_CHOICES,
    REVIEW_RUBRIC_CRITERIA,
    TIER1_IMAGE_RESOLUTION,
    ArtVisionReviewGate,
)
from core.map_service import MapCompanionService


def _make_sample_png(color: tuple[int, int, int] = (120, 175, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (96, 72), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_vlm_provider(pid: str = "vlm_review", reply_json: dict | None = None) -> SimpleNamespace:
    payload = reply_json or {"verdict": "pass", "issues": [], "prompt_patch": ""}
    return SimpleNamespace(
        id=pid,
        provider_config={"id": pid, "modalities": ["image"], "enable": True},
        text_chat=AsyncMock(return_value=SimpleNamespace(completion_text=json.dumps(payload))),
    )


@pytest.mark.asyncio
async def test_art_review_gate_tier1_sends_criteria_json_state_decision_input_content_and_unwraps_answers() -> None:
    captured: dict[str, object] = {}

    class _FakeLayaDecisionPort:
        def is_ready(self) -> bool:
            return True

        def status(self) -> dict[str, object]:
            return {"enabled": True, "mode": "gemini_decision", "supports_multimodal": True}

        async def classify_questions(
            self,
            state: str,
            questions: dict[str, dict[str, object]],
            *,
            images: list[dict[str, object]] | None = None,
        ) -> dict[str, object]:
            captured["state"] = state
            captured["questions"] = questions
            captured["images"] = images
            return {
                "status": "ok",
                "mode": "gemini_decision",
                "answers": {
                    "art_review": {
                        "type": "choice",
                        "choice": "pass",
                        "answer_confidence": 0.94,
                    }
                },
            }

    vlm = _make_vlm_provider("vlm_review")
    ctx = SimpleNamespace(get_provider_by_id=lambda pid: vlm if pid == "vlm_review" else None)
    gate = ArtVisionReviewGate(
        config_getter=lambda: {
            "enable_art_vision_review": True,
            "vision_provider_map_analyze": "vlm_review",
        },
        astrbot_context_getter=lambda: ctx,
        decision_service_getter=lambda: _FakeLayaDecisionPort(),
    )

    res = await gate.review_image(
        _make_sample_png(),
        target="scene",
        context_meta={
            "place_name": "海滨咖啡馆",
            "weather": "sunny",
            "solar_phase": "afternoon",
            "status_line": "private-secret-should-be-stripped",
        },
    )

    assert res.passed is True
    assert res.tier == "tier1_decision"
    assert res.verdict == "pass"
    assert res.confidence == pytest.approx(0.94)
    # Tier-1 high-confidence pass MUST short-circuit without calling Tier-2 VLM!
    vlm.text_chat.assert_not_called()

    # Bug #1: criteria mapping instead of choices list
    q_map = captured["questions"]
    assert isinstance(q_map, dict)
    art_q = q_map["art_review"]
    assert "choices" not in art_q
    assert art_q["type"] == "choice"
    assert isinstance(art_q["criteria"], dict)
    assert set(art_q["criteria"].keys()) == set(REVIEW_RUBRIC_CHOICES)
    assert art_q["criteria"] == REVIEW_RUBRIC_CRITERIA

    # Bug #2: clean JSON string state (not raw dict, private keys stripped)
    state_arg = captured["state"]
    assert isinstance(state_arg, str)
    parsed_state = json.loads(state_arg)
    assert parsed_state["place_name"] == "海滨咖啡馆"
    assert "status_line" not in parsed_state

    # Official DecisionInputContent image block with resolution="medium"
    imgs = captured["images"]
    assert isinstance(imgs, list) and len(imgs) == 1
    img_block = imgs[0]
    assert img_block["type"] == "image"
    assert img_block["mime_type"] == "image/jpeg"
    assert img_block["resolution"] == TIER1_IMAGE_RESOLUTION == "medium"
    assert len(base64.b64decode(img_block["data"])) > 0


@pytest.mark.asyncio
async def test_art_review_gate_tier1_escalates_to_vlm_on_low_confidence_or_reject() -> None:
    # Case 1: Low-confidence pass (< 0.75) escalates to Tier-2 VLM
    class _LowConfPassDecision:
        supports_multimodal = True

        async def ask(
            self,
            questions: dict[str, object],
            state: str | None = None,
            *,
            images: list[dict[str, object]] | None = None,
        ) -> dict[str, object]:
            assert isinstance(state, str)
            assert "criteria" in questions["art_review"]  # type: ignore[index]
            assert images and images[0]["type"] == "image" and images[0]["resolution"] == "medium"
            return {"art_review": {"choice": "pass", "confidence": 0.61}}

    vlm_low = _make_vlm_provider(
        "vlm_review",
        {"verdict": "reject_artifact", "issues": ["six fingers"], "prompt_patch": "fix hands"},
    )
    ctx_low = SimpleNamespace(get_provider_by_id=lambda pid: vlm_low if pid == "vlm_review" else None)
    gate_low = ArtVisionReviewGate(
        config_getter=lambda: {
            "enable_art_vision_review": True,
            "vision_provider_map_analyze": "vlm_review",
        },
        astrbot_context_getter=lambda: ctx_low,
        decision_service_getter=lambda: _LowConfPassDecision(),
        tier1_confidence_threshold=DEFAULT_TIER1_CONFIDENCE_THRESHOLD,
    )
    res_low = await gate_low.review_image(_make_sample_png(), target="scene", context_meta={"place_name": "书房"})
    vlm_low.text_chat.assert_awaited_once()
    assert res_low.tier == "tier2_vlm"
    assert res_low.passed is False
    assert res_low.verdict == "reject_artifact"
    assert res_low.prompt_patch == "fix hands"

    # Case 2: Tier-1 reject escalates to Tier-2 VLM for double-check + specific prompt_patch
    class _RejectDecision:
        supports_multimodal = True

        async def classify_questions(
            self,
            state: str,
            questions: dict[str, object],
            *,
            images: list[dict[str, object]] | None = None,
        ) -> dict[str, object]:
            return {
                "status": "ok",
                "answers": {
                    "art_review": {"choice": "reject_mismatch", "confidence": 0.91}
                },
            }

    vlm_reject = _make_vlm_provider(
        "vlm_review",
        {
            "verdict": "reject_mismatch",
            "issues": ["depicted cafe instead of train"],
            "prompt_patch": "inside commuter rail carriage by window",
        },
    )
    ctx_rej = SimpleNamespace(get_provider_by_id=lambda pid: vlm_reject if pid == "vlm_review" else None)
    gate_rej = ArtVisionReviewGate(
        config_getter=lambda: {
            "enable_art_vision_review": True,
            "vision_provider_map_analyze": "vlm_review",
        },
        astrbot_context_getter=lambda: ctx_rej,
        decision_service_getter=lambda: _RejectDecision(),
    )
    res_rej = await gate_rej.review_image(_make_sample_png(), target="scene", context_meta={"is_commuting": True, "transit_mode": "rail"})
    vlm_reject.text_chat.assert_awaited_once()
    assert res_rej.tier == "tier2_vlm"
    assert res_rej.passed is False
    assert res_rej.prompt_patch == "inside commuter rail carriage by window"

    # Case 3: Tier-1 reject with NO VLM configured falls back to Tier-1 reject result with default patch
    gate_t1_only = ArtVisionReviewGate(
        config_getter=lambda: {"enable_art_vision_review": True},
        decision_service_getter=lambda: _RejectDecision(),
    )
    res_t1_only = await gate_t1_only.review_image(
        _make_sample_png(),
        target="scene",
        context_meta={"is_commuting": True, "transit_mode": "flight"},
    )
    assert res_t1_only.tier == "tier1_decision"
    assert res_t1_only.passed is False
    assert res_t1_only.verdict == "reject_mismatch"
    assert "airplane" in res_t1_only.prompt_patch.lower()


@pytest.mark.asyncio
async def test_art_review_gate_skips_text_only_decision_backend_and_falls_back_to_vlm() -> None:
    called = False

    class _TextOnlyDecision:
        supports_multimodal = False

        async def ask(self, questions, state=None, *, images=None):
            nonlocal called
            called = True
            return {"art_review": {"choice": "pass", "confidence": 0.99}}

    vlm = _make_vlm_provider("vlm_review", {"verdict": "pass", "issues": [], "prompt_patch": ""})
    ctx = SimpleNamespace(get_provider_by_id=lambda pid: vlm if pid == "vlm_review" else None)
    gate = ArtVisionReviewGate(
        config_getter=lambda: {
            "enable_art_vision_review": True,
            "vision_provider_map_analyze": "vlm_review",
        },
        astrbot_context_getter=lambda: ctx,
        decision_service_getter=lambda: _TextOnlyDecision(),
    )
    res = await gate.review_image(_make_sample_png(), target="scene", context_meta={"place_name": "客厅"})
    assert called is False
    vlm.text_chat.assert_awaited_once()
    assert res.tier == "tier2_vlm"
    assert res.passed is True


@pytest.mark.asyncio
async def test_media_jobs_visual_shift_worthy_falls_back_to_laya_decision_port() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"scene_auto_decision_gate": "auto_jev"})
        try:
            _, world, presence, place = svc.resolve_active_context()
            snap = svc._build_snapshot_sync(world=world, presence=presence, place=place, scope_kind="private")

            # 1) No AstrBot context.decision -> falls back to companion_bridge LayaDecisionPort.ask_boolean
            port_calls: list[dict[str, object]] = []

            class _FakeLayaPort:
                def __init__(self, answer: bool, ready: bool = True) -> None:
                    self._answer = answer
                    self._ready = ready

                def is_ready(self) -> bool:
                    return self._ready

                async def ask_boolean(
                    self,
                    question_name: str,
                    instructions: str,
                    state: str,
                    *,
                    logical_source: str = "external_plugin",
                    timeout_seconds: float | None = None,
                    true_criteria: str = "",
                    false_criteria: str = "",
                ) -> dict[str, object]:
                    port_calls.append(
                        {
                            "question_name": question_name,
                            "state": state,
                            "logical_source": logical_source,
                        }
                    )
                    return {"status": "ok", "answer": self._answer, "confidence": 0.91}

            cb_skip = SimpleNamespace(get_laya_decision_port=lambda: _FakeLayaPort(False))
            bridge_skip = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(),  # no .decision
                companion_bridge=cb_skip,
            )
            worthy, gate_reason = await bridge_skip._evaluate_visual_shift_worthy(
                snap, role_id=world.role_id, signature="sig_1", reason="minor_tick"
            )
            assert worthy is False
            assert gate_reason == "laya_skip"
            assert len(port_calls) == 1
            assert port_calls[0]["question_name"] == "visual_shift_worthy"
            assert isinstance(port_calls[0]["state"], str)
            assert json.loads(str(port_calls[0]["state"]))["place_name"] == snap.place_name

            # 2) AstrBot context.decision fails -> seamlessly falls back to CEP v2 CompanionBridge.get_laya_decision_port()
            failing_decision = SimpleNamespace(ask=AsyncMock(side_effect=RuntimeError("no astrbot provider")))
            cb_allow = SimpleNamespace(get_laya_decision_port=lambda: _FakeLayaPort(True))
            bridge_allow = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(decision=failing_decision),
                companion_bridge=cb_allow,
            )
            worthy2, gate_reason2 = await bridge_allow._evaluate_visual_shift_worthy(
                snap, role_id=world.role_id, signature="sig_2", reason="place_changed"
            )
            assert worthy2 is True
            assert gate_reason2 == "laya_allow"
            failing_decision.ask.assert_awaited_once()

            # 3) CompanionBridge.get_laya_decision_port() uses pure CEP v2 decision_infer (zero reflection!)
            class _CepV2DecisionHost:
                def __init__(self, decision_payload: dict[str, object]) -> None:
                    self._payload = decision_payload
                    self.calls: list[dict[str, object]] = []

                def decision_infer(self, request=None, **_kw):
                    self.calls.append(dict(request or {}))
                    return dict(self._payload)

            from bridges.extension_window import ExtensionWindow

            fake_host = _CepV2DecisionHost(
                {"status": "ok", "answers": {"visual_shift_worthy": {"noul": 0.12}}}
            )

            class _GrantedWin(ExtensionWindow):
                def __init__(self):
                    self._api = fake_host
                    self._ext = "astrbot_plugin_map_companion"
                    self._token = "tok"
                    self._primary_role = "companion"
                    self._closed = False
                    self._active = lambda: True
                    self._methods = frozenset({"decision_infer", "get_extension_target", "register_extension"})
                    self._requested = frozenset({"decision.infer"})
                    self._targets = {}

                def available(self, role_id: str = "", capability: str = "") -> bool:
                    return True

                def target(self, role_id: str = "", user_id: str = "", capability: str = "") -> dict[str, object]:
                    return {
                        "ok": True,
                        "role_id": "companion",
                        "map_role_id": "companion",
                        "window_id": "w_1",
                        "account_id": "a_1",
                        "authorization_version": 1,
                        "capabilities": ("decision.infer",),
                    }

                def decision_infer(self, *, request=None, **_kw):
                    return fake_host.decision_infer(request=request)

            comp_bridge = CompanionBridge(svc, astrbot_context=SimpleNamespace())
            comp_bridge._host_api = _GrantedWin()
            assert comp_bridge.get_laya_decision_port() is not None
            bridge_cls = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(),
                companion_bridge=comp_bridge,
            )
            worthy3, gate_reason3 = await bridge_cls._evaluate_visual_shift_worthy(
                snap, role_id=world.role_id, signature="sig_3", reason="minor_tick"
            )
            assert worthy3 is False
            assert gate_reason3 == "laya_skip"
            assert len(fake_host.calls) == 1

            # 4) Unready port fails open cleanly (and legacy _companion_v2_laya_decision_port reflection is ignored!)
            bridge_unready = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(_companion_v2_laya_decision_port=_FakeLayaPort(False, ready=True)),
                companion_bridge=SimpleNamespace(get_laya_decision_port=lambda: _FakeLayaPort(False, ready=False)),
            )
            worthy4, gate_reason4 = await bridge_unready._evaluate_visual_shift_worthy(
                snap, role_id=world.role_id, signature="sig_4", reason="scene_opened"
            )
            assert worthy4 is True
            assert gate_reason4 == "laya_port_not_ready"
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_scene_art_bridge_multimodal_decision_service_adapts_astrbot_and_falls_back_to_laya_port() -> None:
    with tempfile.TemporaryDirectory() as td:
        svc = MapCompanionService(data_dir=Path(td), config={"enable_art_vision_review": True})
        try:
            # 1) AstrBot DecisionService with provider_manager + images= param gets adapted cleanly
            seen_questions: dict[str, object] = {}
            seen_images: list[object] = []

            class _FakeAstrBotDecisionService:
                supports_multimodal = True
                provider_manager = SimpleNamespace()

                async def ask(self, questions, state=None, *, images=None):
                    seen_questions.update(questions)
                    if images:
                        seen_images.extend(images)
                    return {"art_review": SimpleNamespace(choice="pass", confidence=0.96)}

            bridge_astr = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(decision=_FakeAstrBotDecisionService()),
            )
            res_astr = await bridge_astr.art_review_gate.review_image(
                _make_sample_png(),
                target="scene",
                context_meta={"place_name": "海滨长廊"},
            )
            assert res_astr.passed is True
            assert res_astr.tier == "tier1_decision"
            assert "art_review" in seen_questions
            assert len(seen_images) == 1
            assert seen_images[0]["type"] == "image"  # type: ignore[index]
            assert seen_images[0]["resolution"] == "medium"  # type: ignore[index]

            # 2) Text-only AstrBot DecisionService (supports_multimodal=False) falls back to LayaDecisionPort!
            class _TextOnlyAstrBotDecision:
                supports_multimodal = False
                provider_manager = SimpleNamespace()

                async def ask(self, questions, state=None, *, images=None):
                    raise AssertionError("text-only AstrBot decision must not be called for art review")

            class _MultimodalLayaPort:
                def is_ready(self) -> bool:
                    return True

                def status(self) -> dict[str, object]:
                    return {"enabled": True, "supports_multimodal": True}

                async def classify_questions(self, state: str, questions: dict[str, object], *, images=None):
                    return {
                        "status": "ok",
                        "answers": {"art_review": {"choice": "pass", "confidence": 0.92}},
                    }

            bridge_laya = SceneArtBridge(
                svc,
                host_api_fn=lambda: None,
                astrbot_context=SimpleNamespace(decision=_TextOnlyAstrBotDecision()),
                companion_bridge=SimpleNamespace(get_laya_decision_port=lambda: _MultimodalLayaPort()),
            )
            res_laya = await bridge_laya.art_review_gate.review_image(
                _make_sample_png(),
                target="scene",
                context_meta={"place_name": "星光阳台"},
            )
            assert res_laya.passed is True
            assert res_laya.tier == "tier1_decision"
            assert res_laya.confidence == pytest.approx(0.92)
        finally:
            svc.close()
