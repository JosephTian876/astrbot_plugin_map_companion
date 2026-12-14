"""Optional 2-tier Multimodal Vision Self-Review & Auto-Refine Gate for map_companion.

Pure ``core/`` module: ZERO hard imports on ``private_companion`` or AstrBot internals.
Always fails open (passes image unchanged) when disabled or when no multimodal reviewer
is available, so art generation is never broken.

Tier 1: Optional AstrBot ``context.decision`` / ``companion_bridge`` multimodal decision service
        (downscaled <=768px image + rubric choices ``{pass, reject_mismatch, reject_artifact, reject_perspective}``).
Tier 2: Fallback to configured ``vision_provider_map_analyze`` or first live image-capable
        AstrBot LLM via ``text_chat(prompt=..., image_urls=[data_url])`` returning structured
        ``{"verdict", "issues", "prompt_patch"}``.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import io
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import diagnostics

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow optional in minimal test envs
    Image = None  # type: ignore[assignment]

DEFAULT_VLM_REVIEW_TIMEOUT_S: float = 45.0
TIER1_DECISION_PROBE_TIMEOUT_S: float = 10.0

REVIEW_RUBRIC_CHOICES: tuple[str, ...] = (
    "pass",
    "reject_mismatch",
    "reject_artifact",
    "reject_perspective",
)

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


@dataclass
class ArtReviewResult:
    """Structured telemetry result from a single multimodal vision review pass."""

    verdict: str = "pass"  # pass | reject_mismatch | reject_artifact | reject_perspective | retry
    passed: bool = True
    tier: str = "skipped"  # tier1_decision | tier2_vlm | skipped
    issues: list[str] = field(default_factory=list)
    prompt_patch: str = ""
    confidence: float = 1.0
    skipped_reason: str = ""
    provider_id: str = ""
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "passed": bool(self.passed),
            "tier": self.tier,
            "issues": list(self.issues[:6]),
            "prompt_patch": self.prompt_patch[:320],
            "confidence": round(float(self.confidence), 3),
            "skipped_reason": self.skipped_reason,
            "provider_id": self.provider_id,
            "latency_ms": int(self.latency_ms),
        }


def downscale_image_for_review(
    raw_bytes: bytes,
    *,
    max_dim: int = 768,
    max_side: int | None = None,
) -> tuple[bytes, str]:
    """Downscale image to ``<= max_dim`` px for fast multimodal review; returns ``(bytes, mime)``."""
    eff_max = max(64, int(max_side if max_side is not None else max_dim))
    if not raw_bytes:
        return b"", "image/png"
    mime = "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw_bytes.startswith(b"RIFF") and b"WEBP" in raw_bytes[:16]:
        mime = "image/webp"

    if Image is None:
        return raw_bytes, mime

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            w, h = img.size
            if max(w, h) <= eff_max and len(raw_bytes) <= 420 * 1024:
                return raw_bytes, mime
            work = img.convert("RGB")
            work.thumbnail((eff_max, eff_max))
            buf = io.BytesIO()
            work.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw_bytes, mime


def _build_data_url(raw_bytes: bytes, mime: str) -> str:
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    m = _JSON_BLOCK_RE.search(text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _default_correction_patch(
    *,
    target: str,
    verdict: str,
    context_meta: Mapping[str, Any],
) -> str:
    if target == "floorplan":
        if verdict == "reject_perspective":
            return (
                "STRICT CORRECTION: pure 90-degree flat 2D orthographic architectural floorplan "
                "viewed straight down from overhead, NO isometric tilt, NO 3D perspective, "
                "NO first-person room photo, clean walls and doorway openings, NO text or watermarks"
            )
        return (
            "STRICT CORRECTION: crisp 2D top-down architectural floorplan matching the exact room "
            "count and doorway structure, zero garbled labels, zero watermarks, clean drafting lines"
        )

    is_commuting = bool(context_meta.get("is_commuting"))
    t_mode = str(context_meta.get("transit_mode") or "").strip().lower()
    if is_commuting:
        if t_mode == "flight":
            return (
                "STRICT CORRECTION: inside airplane passenger cabin by the oval window looking out at "
                "cloud sea or wing lights, NO cafe table, NO coffee shop, NO apartment room interior, "
                "uncropped character head and shoulders"
            )
        if t_mode in ("tram", "subway", "rail", "bus"):
            return (
                "STRICT CORRECTION: inside transit carriage or tram window seat with passing street or rail scenery, "
                "NO departure cafe or bedroom interior, natural anatomy and uncropped character framing"
            )
        if t_mode in ("car", "taxi"):
            return (
                "STRICT CORRECTION: inside passenger car window view with passing city lights and road scenery, "
                "NO cafe or apartment interior, clean anatomy and framing"
            )
        if t_mode == "ferry":
            return (
                "STRICT CORRECTION: on ferry deck or cabin window overlooking sea waves and horizon, "
                "NO indoor cafe or room interior"
            )
        return (
            "STRICT CORRECTION: outdoor walking street view matching current weather and lighting, "
            "NO indoor cafe table or apartment room, natural character framing"
        )

    place_name = str(context_meta.get("place_name") or "").strip()
    weather = str(context_meta.get("weather") or "").strip()
    solar = str(context_meta.get("solar_phase") or "").strip()
    if verdict == "reject_artifact":
        return (
            "STRICT CORRECTION: clean natural human anatomy, natural hands and face, uncropped head with "
            "generous headroom, zero garbled text or watermarks"
        )
    parts = ["STRICT CORRECTION: faithfully depict the exact location atmosphere"]
    if place_name:
        parts.append(f"at {place_name}")
    if weather:
        parts.append(f"weather {weather}")
    if solar:
        parts.append(f"lighting {solar}")
    parts.append("clean uncropped framing and zero severe visual artifacts")
    return ", ".join(parts)


def _format_canon_review_rule(context_meta: Mapping[str, Any]) -> str:
    canon = context_meta.get("world_canon")
    if not isinstance(canon, Mapping):
        return "No unowned pets (cats/dogs/stray animals) unless explicitly requested."
    pets = canon.get("pets") if isinstance(canon.get("pets"), list) else []
    era = str(canon.get("era") or canon.get("setting_genre") or "").strip().lower()
    forbid = [str(x).strip() for x in (canon.get("forbid_visual_elements") or []) if str(x or "").strip()]
    bits: list[str] = []
    if not pets:
        bits.append("No unowned pets (reject_mismatch if stray cats/dogs appear in the room/scene)")
    if era and era != "modern":
        bits.append(f"Era/setting consistency ({era}; reject anachronistic props)")
    if forbid:
        bits.append(f"Forbidden visual elements: {', '.join(forbid[:6])}")
    return "; ".join(bits) if bits else "Match declared world canon and furnishings."


def build_review_prompt(target: str, context_meta: Mapping[str, Any]) -> str:
    """Build concise, structured vision review prompt for ``scene`` or ``floorplan``."""
    canon_rule = _format_canon_review_rule(context_meta)
    if target == "floorplan":
        room_count = int(context_meta.get("room_count") or 0)
        space_name = str(context_meta.get("space_name") or "室内空间").strip()
        room_names = ", ".join(str(x) for x in (context_meta.get("room_names") or [])[:8])
        return (
            "You are a strict architectural floorplan QA reviewer. Inspect this generated floorplan image.\n"
            f"Expected space: {space_name}; room_count={room_count}; rooms=[{room_names}].\n"
            "Check 4 criteria:\n"
            "1. True 90-degree flat 2D top-down orthographic architectural floorplan (NOT isometric, NOT 3D perspective, NOT a first-person room photo).\n"
            "2. Structural room count and doorway layout broadly match the expected space.\n"
            "3. Zero garbled text labels, watermarks, or severe visual artifacts.\n"
            f"4. World canon consistency: {canon_rule}\n"
            "Return ONLY compact JSON: "
            '{"verdict":"pass|reject_perspective|reject_mismatch|reject_artifact","issues":["..."],"prompt_patch":"..."}'
        )

    is_commuting = bool(context_meta.get("is_commuting"))
    t_mode = str(context_meta.get("transit_mode") or "").strip().lower()
    t_phase = str(context_meta.get("transit_phase") or "").strip().lower()
    place_name = str(context_meta.get("place_name") or "").strip()
    to_place = str(context_meta.get("to_place_name") or "").strip()
    weather = str(context_meta.get("weather") or "").strip()
    solar = str(context_meta.get("solar_phase") or "").strip()
    env = str(context_meta.get("indoor_or_outdoor") or "").strip()

    if is_commuting:
        expected_desc = (
            f"IN-TRANSIT scene (mode={t_mode}, phase={t_phase}, heading to {to_place or place_name}). "
            "MUST depict the vehicle/street transit setting (e.g. airplane cabin window for flight, tram/train carriage for rail/tram, "
            "street for walk, car interior for car/taxi, deck for ferry) and MUST NOT show a stationary cafe/restaurant/bedroom interior!"
        )
    else:
        expected_desc = (
            f"STAYING scene at {place_name} ({env or 'scene'}). "
            "Must match the location setting, weather, and day/night lighting."
        )

    return (
        "You are a concise multimodal QA reviewer for an anime slice-of-life companion scene illustration.\n"
        f"Expected context: {expected_desc}\n"
        f"Weather={weather or 'normal'}, solar_phase={solar or 'day'}.\n"
        "Check 5 criteria:\n"
        "1. Location / transit mode matches expected context (reject_mismatch if flight shows a cafe/room!).\n"
        "2. Weather and day/night lighting broadly match.\n"
        "3. Character framing is intact (head not harshly cut off).\n"
        "4. No severe anatomy collapse, broken limbs, or garbled text/watermarks (reject_artifact).\n"
        f"5. World canon consistency: {canon_rule}\n"
        "Return ONLY compact JSON: "
        '{"verdict":"pass|reject_mismatch|reject_artifact","issues":["..."],"prompt_patch":"..."}'
    )


def _normalize_verdict(raw: str, *, target: str) -> str:
    val = str(raw or "pass").strip().lower()
    if val in ("pass", "ok", "accept", "accepted", "good", "true"):
        return "pass"
    if val in ("reject_perspective", "perspective", "not_top_down"):
        return "reject_perspective" if target == "floorplan" else "reject_mismatch"
    if val in ("reject_artifact", "artifact", "artifacts", "corrupted"):
        return "reject_artifact"
    if val in ("reject_mismatch", "mismatch", "wrong_scene", "retry", "fail", "reject", "false"):
        return "reject_mismatch"
    return "pass"


class ArtVisionReviewGate:
    """2-tier multimodal vision self-review & auto-refine gate (zero hard coupling, fail-open)."""

    def __init__(
        self,
        *,
        config_getter: Callable[[], Mapping[str, Any]] | None = None,
        astrbot_context_getter: Callable[[], Any] | None = None,
        decision_service_getter: Callable[[], Any] | None = None,
        task_model_route_getter: Callable[[str], Mapping[str, Any]] | None = None,
        vision_callable: Callable[[str, str], Awaitable[str]] | None = None,
        max_dim: int = 768,
        timeout_seconds: float = DEFAULT_VLM_REVIEW_TIMEOUT_S,
        tier1_timeout_seconds: float = TIER1_DECISION_PROBE_TIMEOUT_S,
    ) -> None:
        self._config_getter = config_getter or (lambda: {})
        self._astrbot_context_getter = astrbot_context_getter or (lambda: None)
        self._decision_service_getter = decision_service_getter or (lambda: None)
        self._task_model_route_getter = task_model_route_getter
        self._vision_callable = vision_callable
        self.max_dim = max(256, int(max_dim))
        self.timeout_seconds = max(3.0, float(timeout_seconds))
        self.tier1_timeout_seconds = max(2.0, min(self.timeout_seconds, float(tier1_timeout_seconds)))

    def is_enabled(self) -> bool:
        cfg = self._config_getter() or {}
        return bool(cfg.get("enable_art_vision_review", True))

    def max_retries(self) -> int:
        cfg = self._config_getter() or {}
        try:
            return max(0, min(2, int(cfg.get("art_vision_review_max_retries", 1))))
        except Exception:
            return 1

    def _resolve_decision_service(self) -> Any | None:
        svc = None
        try:
            svc = self._decision_service_getter()
        except Exception:
            svc = None
        if svc is not None:
            return svc
        try:
            ctx = self._astrbot_context_getter()
            return getattr(ctx, "decision", None) if ctx is not None else None
        except Exception:
            return None

    async def _try_tier1_decision(
        self,
        *,
        downscaled: bytes,
        mime: str,
        target: str,
        context_meta: Mapping[str, Any],
    ) -> ArtReviewResult | None:
        svc = self._resolve_decision_service()
        if svc is None:
            return None

        t0 = time.monotonic()
        prompt = build_review_prompt(target, context_meta)
        b64_data = base64.b64encode(downscaled).decode("ascii")
        image_item = {"mime_type": mime, "data": b64_data}

        # Support both `classify_questions(state, questions, images=[...])` and `ask(questions, state=..., images=[...])`
        classify_fn = getattr(svc, "classify_questions", None)
        ask_fn = getattr(svc, "ask", None)

        raw_ans: Any = None
        try:
            if callable(classify_fn):
                sig = inspect.signature(classify_fn)
                if "images" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    q_spec = {
                        "art_review": {
                            "type": "choice",
                            "choices": list(REVIEW_RUBRIC_CHOICES),
                            "instructions": prompt,
                        }
                    }
                    raw_ans = await asyncio.wait_for(
                        classify_fn(dict(context_meta), q_spec, images=[image_item]),
                        timeout=min(self.timeout_seconds, self.tier1_timeout_seconds),
                    )
            elif callable(ask_fn):
                sig = inspect.signature(ask_fn)
                if "images" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    q_spec = {
                        "art_review": {
                            "type": "choice",
                            "choices": list(REVIEW_RUBRIC_CHOICES),
                            "instructions": prompt,
                        }
                    }
                    raw_ans = await asyncio.wait_for(
                        ask_fn(q_spec, state=dict(context_meta), images=[image_item]),
                        timeout=min(self.timeout_seconds, self.tier1_timeout_seconds),
                    )
        except Exception as exc:
            diagnostics.logger.debug("ArtVisionReviewGate Tier 1 decision probe fell back: %s", type(exc).__name__)
            return None

        if raw_ans is None:
            return None

        ans_item = raw_ans.get("art_review") if isinstance(raw_ans, Mapping) else raw_ans
        if ans_item is None:
            return None

        raw_verdict = ""
        conf = 0.85
        issues: list[str] = []
        patch = ""
        if isinstance(ans_item, str):
            raw_verdict = ans_item
        elif isinstance(ans_item, Mapping):
            raw_verdict = str(
                ans_item.get("choice")
                or ans_item.get("value")
                or ans_item.get("verdict")
                or ans_item.get("label")
                or ""
            )
            try:
                if ans_item.get("confidence") is not None:
                    conf = float(ans_item["confidence"])
                elif ans_item.get("answer_confidence") is not None:
                    conf = float(ans_item["answer_confidence"])
            except Exception:
                conf = 0.85
            if isinstance(ans_item.get("issues"), list):
                issues = [str(x)[:100] for x in ans_item["issues"][:5] if str(x).strip()]
            patch = str(ans_item.get("prompt_patch") or "").strip()
        else:
            raw_verdict = str(
                getattr(ans_item, "choice", "")
                or getattr(ans_item, "value", "")
                or getattr(ans_item, "verdict", "")
                or ""
            )
            for attr in ("confidence", "answer_confidence", "probability"):
                val = getattr(ans_item, attr, None)
                if val is not None:
                    try:
                        conf = float(val)
                        break
                    except Exception:
                        pass

        if not raw_verdict:
            return None

        verdict = _normalize_verdict(raw_verdict, target=target)
        passed = verdict == "pass" or conf < 0.55
        if not passed and not patch:
            patch = _default_correction_patch(target=target, verdict=verdict, context_meta=context_meta)
        if not passed and not issues:
            issues = [verdict]
        return ArtReviewResult(
            verdict="pass" if passed else verdict,
            passed=passed,
            tier="tier1_decision",
            issues=issues,
            prompt_patch="" if passed else patch,
            confidence=conf,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    def _collect_tier2_providers(self) -> list[tuple[str, Any]]:
        ctx = None
        try:
            ctx = self._astrbot_context_getter()
        except Exception:
            ctx = None
        if ctx is None:
            return []

        cfg = self._config_getter() or {}
        pref_pid = str(cfg.get("vision_provider_map_analyze") or "").strip()
        seen: set[int] = set()
        out: list[tuple[str, Any]] = []

        def _add(pid_hint: str, prov: Any) -> None:
            if prov is None or id(prov) in seen:
                return
            if not callable(getattr(prov, "text_chat", None)):
                return
            seen.add(id(prov))
            meta_fn = getattr(prov, "meta", None)
            pid = pid_hint
            if not pid and callable(meta_fn):
                try:
                    pid = str(getattr(meta_fn(), "id", "") or "")
                except Exception:
                    pid = ""
            out.append((pid or "astrbot_vlm", prov))

        candidate_pids: list[str] = []
        if pref_pid:
            candidate_pids.append(pref_pid)
        elif callable(self._task_model_route_getter):
            for route_kind in ("image.review", "screen.interpretation"):
                try:
                    route = self._task_model_route_getter(route_kind)
                except Exception:
                    route = None
                if isinstance(route, Mapping):
                    for k in ("provider", "fallback"):
                        rpid = str(route.get(k) or "").strip()
                        if rpid and rpid not in candidate_pids:
                            candidate_pids.append(rpid)

        get_by_id = getattr(ctx, "get_provider_by_id", None)
        if candidate_pids and callable(get_by_id):
            for cpid in candidate_pids:
                try:
                    _add(cpid, get_by_id(cpid))
                except Exception:
                    pass

        get_all = getattr(ctx, "get_all_providers", None)
        if callable(get_all):
            try:
                for p in get_all() or []:
                    _add("", p)
            except Exception:
                pass

        get_using = getattr(ctx, "get_using_provider", None)
        if callable(get_using):
            try:
                _add("", get_using())
            except Exception:
                pass
        return out

    async def _try_tier2_vlm(
        self,
        *,
        downscaled: bytes,
        mime: str,
        target: str,
        context_meta: Mapping[str, Any],
    ) -> ArtReviewResult | None:
        t0 = time.monotonic()
        prompt = build_review_prompt(target, context_meta)
        data_url = _build_data_url(downscaled, mime)

        raw_text = ""
        used_pid = ""
        if callable(self._vision_callable):
            try:
                raw_text = str(
                    await asyncio.wait_for(
                        self._vision_callable(prompt, data_url),
                        timeout=self.timeout_seconds,
                    )
                    or ""
                )
                used_pid = "injected_vision"
            except Exception as exc:
                diagnostics.logger.debug("ArtVisionReviewGate injected vision callable failed: %s", type(exc).__name__)
                raw_text = ""

        if not raw_text:
            for pid, prov in self._collect_tier2_providers()[:3]:
                try:
                    resp = await asyncio.wait_for(
                        prov.text_chat(prompt=prompt, image_urls=[data_url]),
                        timeout=self.timeout_seconds,
                    )
                    text = getattr(resp, "completion_text", None)
                    if not isinstance(text, str) and isinstance(resp, str):
                        text = resp
                    if isinstance(text, str) and text.strip():
                        raw_text = text.strip()
                        used_pid = pid
                        break
                except Exception as exc:
                    diagnostics.logger.debug("ArtVisionReviewGate Tier 2 provider %s skipped: %s", pid, type(exc).__name__)
                    continue

        if not raw_text:
            return None

        parsed = _extract_json_dict(raw_text)
        if not parsed:
            # Best-effort keyword fallback if VLM replied in plain text
            low = raw_text.lower()
            if "reject_perspective" in low or "not top-down" in low:
                parsed = {"verdict": "reject_perspective", "issues": ["non_top_down_perspective"]}
            elif "reject_mismatch" in low or "mismatch" in low:
                parsed = {"verdict": "reject_mismatch", "issues": ["scene_mismatch"]}
            elif "reject_artifact" in low:
                parsed = {"verdict": "reject_artifact", "issues": ["visual_artifact"]}
            else:
                parsed = {"verdict": "pass", "issues": []}

        verdict = _normalize_verdict(str(parsed.get("verdict") or "pass"), target=target)
        passed = verdict == "pass"
        raw_issues = parsed.get("issues")
        issues = [str(x).strip()[:120] for x in (raw_issues if isinstance(raw_issues, list) else []) if str(x).strip()]
        patch = str(parsed.get("prompt_patch") or "").strip()[:320]
        if not passed and not patch:
            patch = _default_correction_patch(target=target, verdict=verdict, context_meta=context_meta)
        return ArtReviewResult(
            verdict=verdict,
            passed=passed,
            tier="tier2_vlm",
            issues=issues[:5],
            prompt_patch="" if passed else patch,
            confidence=0.85,
            provider_id=used_pid,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    async def review_image(
        self,
        raw_bytes: bytes,
        *,
        target: str = "scene",
        context_meta: Mapping[str, Any] | None = None,
    ) -> ArtReviewResult:
        """Review a generated image via Tier 1 -> Tier 2; strictly fail-open if unavailable."""
        if not self.is_enabled():
            return ArtReviewResult(verdict="pass", passed=True, tier="skipped", skipped_reason="disabled")
        if not raw_bytes:
            return ArtReviewResult(verdict="pass", passed=True, tier="skipped", skipped_reason="empty_bytes")

        ctx_meta = dict(context_meta or {})
        downscaled, mime = downscale_image_for_review(raw_bytes, max_dim=self.max_dim)

        tier1 = await self._try_tier1_decision(
            downscaled=downscaled,
            mime=mime,
            target=target,
            context_meta=ctx_meta,
        )
        if tier1 is not None:
            return tier1

        tier2 = await self._try_tier2_vlm(
            downscaled=downscaled,
            mime=mime,
            target=target,
            context_meta=ctx_meta,
        )
        if tier2 is not None:
            return tier2

        return ArtReviewResult(
            verdict="pass",
            passed=True,
            tier="skipped",
            skipped_reason="no_vision_reviewer_available",
        )

    async def review_and_refine(
        self,
        *,
        initial_bytes: bytes,
        initial_backend: str,
        base_prompt: str,
        target: str,
        context_meta: Mapping[str, Any],
        regenerate_fn: Callable[[str], Awaitable[tuple[bytes, str] | None]],
    ) -> tuple[bytes, str, dict[str, Any]]:
        """Review ``initial_bytes`` and auto-refine + regenerate up to ``max_retries`` on failure."""
        first = await self.review_image(initial_bytes, target=target, context_meta=context_meta)
        telemetry: dict[str, Any] = {
            "enabled": self.is_enabled(),
            "target": target,
            "attempts": 1,
            "retried": False,
            "initial_review": first.to_dict(),
            "final_review": first.to_dict(),
        }
        if first.passed or self.max_retries() <= 0:
            return initial_bytes, initial_backend, telemetry

        best_bytes = initial_bytes
        best_backend = initial_backend
        current_prompt = base_prompt
        last_review = first
        max_r = self.max_retries()

        for attempt in range(1, max_r + 1):
            patch = last_review.prompt_patch or _default_correction_patch(
                target=target,
                verdict=last_review.verdict,
                context_meta=context_meta,
            )
            refined_prompt = f"{current_prompt}, {patch}"[:2200]
            try:
                regen = await regenerate_fn(refined_prompt)
            except Exception as exc:
                diagnostics.logger.debug("ArtVisionReviewGate regenerate attempt %d failed: %s", attempt, type(exc).__name__)
                break
            if regen is None:
                break
            cand_bytes, cand_backend = regen
            telemetry["attempts"] = attempt + 1
            telemetry["retried"] = True
            telemetry["applied_prompt_patch"] = patch[:320]
            second = await self.review_image(cand_bytes, target=target, context_meta=context_meta)
            telemetry["final_review"] = second.to_dict()
            # Prefer regenerated image whenever it passes (or on final retry when initial failed mismatch)
            best_bytes = cand_bytes
            best_backend = cand_backend
            last_review = second
            current_prompt = refined_prompt
            if second.passed:
                break

        return best_bytes, best_backend, telemetry
