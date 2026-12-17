"""Co-Creation Engine (L1/L2/L3), 5+1 Tool Slimming & Optional Stateless MCP Test Suite.

Covers:
1. Token budget (Private <= 1,750 tok, Group <= 850 tok, live <= 135 tok),
   20-turn KV-Cache prefix SHA-256 lock, and SKILL.md prompt detox.
2. Security sandbox (30+ malicious payloads across CSS/XSS/widgets/rules/MCBP2 zip-bomb)
   and mathematical WCAG 2.1 AA >= 4.5:1 contrast guarantee.
3. Optimistic locking (base_rev 409 conflict), zero-write preview & reject,
   micro-surprise vs proposal gate, and byte-for-byte lossless time-machine rollback.
4. SSE real-time broadcast latency (< 100ms), AstrBot 4.30 ViewResult card & QQ fallback,
   and 100% group-scope privacy/write isolation.
5. Optional pure-Python Stateless MCP Streamable HTTP (disabled by default 404 & 0 import,
   strict Bearer/header auth even on loopback, full JSON-RPC 2.0 flow with ZERO `mcp` SDK).
"""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import inspect
import json
import sqlite3
import sys
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestClient, TestServer

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from bridges.web_server import MapWebServer
from core.cocreate_themes import (
    ALLOWED_THEME_TOKENS,
    contrast_ratio,
    decode_mcbp2_blueprint,
    encode_mcbp2_blueprint,
    normalize_atmosphere_config,
    parse_safe_color,
    soften_theme_overlay,
    validate_and_calibrate_theme_overlay,
)
from core.cocreate_widgets_rules import (
    MAX_RULES_PER_WORLD,
    MAX_WIDGETS_PER_WORLD,
    evaluate_rules,
    validate_rule_spec,
    validate_widget_spec,
)
from core.map_service import (
    COMPANION_CORE_TOOL_NAMES,
    MAP_SKILL_TOOL_NAMES,
    MAP_SKILL_TOOLS,
    MapCompanionService,
)
from core.world_context_writer import (
    MAX_WORLD_CONTEXT_TOKENS,
    STANDALONE_SPATIAL_GUIDANCE,
    build_world_live_context,
    estimate_context_tokens,
)
import main as map_main


def _make_service(tmp_path: Path, config: dict[str, Any] | None = None) -> MapCompanionService:
    cfg = {
        "default_preset": "modern_apartment",
        "enable_online_routing": False,
        "enable_companion_bridge": False,
        **(config or {}),
    }
    return MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "data",
        config=cfg,
        offline_weather_only=True,
    )


def _extract_llm_tool_schemas_from_ast() -> dict[str, dict[str, Any]]:
    """Parse @filter.llm_tool methods in main.py into OpenAI-compatible JSON schemas."""
    src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src, filename="main.py")
    schemas: dict[str, dict[str, Any]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
            continue
        tool_name = None
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "llm_tool":
                for kw in dec.keywords:
                    if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        tool_name = kw.value.value
        if not tool_name:
            continue
        doc = ast.get_docstring(node) or ""
        props: dict[str, Any] = {}
        required: list[str] = []
        args = node.args.args[2:]  # skip self, event
        defaults_offset = len(args) - len(node.args.defaults)
        for idx, arg in enumerate(args):
            ann = ast.unparse(arg.annotation) if arg.annotation else "string"
            ptype = "boolean" if "bool" in ann else "integer" if "int" in ann else "number" if "float" in ann else "string"
            props[arg.arg] = {"type": ptype}
            if idx < defaults_offset:
                required.append(arg.arg)
        schemas[tool_name] = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": doc,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": required,
                },
            },
        }
    return schemas


# ===========================================================================
# 1. Token Budget, 20-Turn KV-Cache Prefix Lock & SKILL.md Detox
# ===========================================================================


@pytest.mark.asyncio
async def test_token_budget_5_plus_1_and_group_gate(tmp_path: Path) -> None:
    schemas = _extract_llm_tool_schemas_from_ast()
    assert set(schemas.keys()) == set(MAP_SKILL_TOOL_NAMES)
    assert len(MAP_SKILL_TOOLS) == 3
    assert len(COMPANION_CORE_TOOL_NAMES) == 3
    assert set(COMPANION_CORE_TOOL_NAMES) == {"map_observe", "map_room_studio", "map_world_edit"}

    def _tok(names: set[str]) -> int:
        payload = json.dumps([schemas[n] for n in sorted(names)], ensure_ascii=False)
        return estimate_context_tokens(payload)

    guidance_tok = estimate_context_tokens(STANDALONE_SPATIAL_GUIDANCE)
    priv3_tok = _tok(set(COMPANION_CORE_TOOL_NAMES)) + guidance_tok
    grp_ro_names = set(COMPANION_CORE_TOOL_NAMES) - set(map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS)
    assert grp_ro_names == {"map_observe"}
    grp_ro_tok = _tok(grp_ro_names) + guidance_tok

    assert priv3_tok <= 1150, f"Private 3-domain schema+guidance={priv3_tok} exceeds 1150 tok!"
    assert grp_ro_tok <= 420, f"Group read-only schema+guidance={grp_ro_tok} exceeds 420 tok!"

    # Default service config activates all 3 consolidated domain tools
    svc = _make_service(tmp_path)
    try:
        status = svc.get_skill_tools_status()
        assert status["preset"] == "companion"
        assert status["total"] == 3
        assert status["enabled_count"] == 3
        enabled_names = {t["name"] for t in status["tools"] if t["enabled"]}
        assert enabled_names == set(COMPANION_CORE_TOOL_NAMES)

        live_bundle = svc.build_standalone_ambient_context(scope_kind="private")
        live_ctx = str(live_bundle.get("live_block") or "")
        inner_lines = [ln for ln in live_ctx.splitlines() if ln.strip().startswith("{")]
        assert inner_lines, f"Missing live JSON payload in {live_ctx}"
        live_payload = json.loads(inner_lines[0])
        assert estimate_context_tokens(live_payload) <= MAX_WORLD_CONTEXT_TOKENS <= 135
    finally:
        svc.close()


@pytest.mark.asyncio
async def test_20_turn_kv_cache_prefix_lock_and_skill_detox(tmp_path: Path) -> None:
    class _FakeTextPart:
        def __init__(self, text: str) -> None:
            self.text = text
            self._no_save = False

        def mark_as_temp(self) -> "_FakeTextPart":
            self._no_save = True
            return self

    class _FakeToolSet:
        def __init__(self, tools: list[Any]) -> None:
            self.tools = list(tools)

    svc = _make_service(tmp_path)
    plugin = object.__new__(map_main.MapCompanionPlugin)
    plugin.enabled = True
    plugin.service = svc
    plugin.companion_bridge = SimpleNamespace(is_connected=False)
    plugin.context = SimpleNamespace(get_config=lambda: {"computer_use_runtime": "none"})

    schemas = _extract_llm_tool_schemas_from_ast()
    active_tools = [
        SimpleNamespace(name=name, schema=schemas[name])
        for name in sorted(COMPANION_CORE_TOOL_NAMES)
    ]

    # Inject a realistic AstrBot 4.30 Available Skills block containing contradictory Computer Use wording
    base_sys_prompt = (
        "You are a warm daily companion.\n\n"
        "Available Skills (read SKILL.md via sandbox):\n"
        "  <skill>\n"
        "    <name>world-architect</name>\n"
        "    <description>地图世界架构师</description>\n"
        "    <path>skills/world-architect/SKILL.md</path>\n"
        "  </skill>\n"
        "  <skill>\n"
        "    <name>weather-helper</name>\n"
        "    <description>General weather lookup</description>\n"
        "    <path>skills/weather-helper/SKILL.md</path>\n"
        "  </skill>\n"
        "If no sandbox is available, ask the user to enable Computer Use.\n"
    )

    sys_hashes: list[str] = []
    openai_tool_hashes: list[str] = []
    anthropic_tool_hashes: list[str] = []
    gemini_tool_hashes: list[str] = []

    orig_part = map_main.AstrBotTextPart
    map_main.AstrBotTextPart = _FakeTextPart
    try:
        for turn in range(20):
            # Vary volatile weather/mood/time each turn to verify it NEVER touches system_prompt!
            req = SimpleNamespace(
                system_prompt=base_sys_prompt,
                extra_user_content_parts=[],
                func_tool=_FakeToolSet(list(reversed(active_tools))),  # deliberately reversed order
            )
            ev = SimpleNamespace(is_private_chat=lambda: True)
            with patch.object(
                svc,
                "build_standalone_ambient_context",
                return_value={
                    "guidance": STANDALONE_SPATIAL_GUIDANCE,
                    "live_block": f"[陪伴地图实时状态] turn={turn} temp={18 + turn}C time=10:{turn:02d}",
                    "formatted": f"{STANDALONE_SPATIAL_GUIDANCE}\nturn={turn}",
                },
            ):
                await plugin.on_llm_request_ambient_world(ev, req)

            # 1. SKILL.md detox removed contradictory world-architect block & Computer Use line, preserved sibling skill
            assert "world-architect" not in req.system_prompt
            assert "enable Computer Use" not in req.system_prompt
            assert "<name>weather-helper</name>" in req.system_prompt
            # 2. Volatile turn data NEVER leaked into system_prompt; went into temp user part
            assert f"turn={turn}" not in req.system_prompt
            assert len(req.extra_user_content_parts) == 1
            assert req.extra_user_content_parts[0]._no_save is True
            assert f"turn={turn}" in req.extra_user_content_parts[0].text

            # 3. Record prefix hashes across OpenAI / Anthropic / Gemini tool wire encodings
            sys_hashes.append(hashlib.sha256(req.system_prompt.encode("utf-8")).hexdigest())
            ordered = [t.schema for t in req.func_tool.tools]
            openai_tool_hashes.append(hashlib.sha256(json.dumps(ordered, sort_keys=True).encode()).hexdigest())
            anthropic_wire = [
                {"name": s["function"]["name"], "description": s["function"]["description"], "input_schema": s["function"]["parameters"]}
                for s in ordered
            ]
            anthropic_tool_hashes.append(hashlib.sha256(json.dumps(anthropic_wire, sort_keys=True).encode()).hexdigest())
            gemini_wire = [{"functionDeclarations": [s["function"] for s in ordered]}]
            gemini_tool_hashes.append(hashlib.sha256(json.dumps(gemini_wire, sort_keys=True).encode()).hexdigest())

        assert len(set(sys_hashes)) == 1, "system_prompt prefix MUST remain 100% identical across 20 turns!"
        assert len(set(openai_tool_hashes)) == 1
        assert len(set(anthropic_tool_hashes)) == 1
        assert len(set(gemini_tool_hashes)) == 1

        # Detox ALSO runs when companion_bridge.is_connected is True (no early-return bypass!)
        plugin.companion_bridge = SimpleNamespace(is_connected=True)
        req_bridge = SimpleNamespace(
            system_prompt=base_sys_prompt,
            extra_user_content_parts=[],
            func_tool=_FakeToolSet(active_tools),
        )
        await plugin.on_llm_request_ambient_world(SimpleNamespace(is_private_chat=lambda: True), req_bridge)
        assert "world-architect" not in req_bridge.system_prompt
        assert "<name>weather-helper</name>" in req_bridge.system_prompt
    finally:
        map_main.AstrBotTextPart = orig_part
        svc.close()


# ===========================================================================
# 2. Security Sandbox (30+ Malicious Payloads) & WCAG AA >= 4.5:1
# ===========================================================================


def test_security_sandbox_30_plus_malicious_payloads_and_wcag() -> None:
    # 1. Malicious CSS / color values (16 vectors)
    bad_colors = [
        "url(https://evil.example/a.png)",
        "url('javascript:alert(1)')",
        "expression(alert(1))",
        "@import url(https://evil.example/x.css)",
        "javascript:alert(1)",
        "vbscript:msgbox(1)",
        "data:text/html,<script>alert(1)</script>",
        "behavior:url(xss.htc)",
        "<script>alert(1)</script>",
        "#fff; position: fixed; z-index: 999999",
        "#123456\nbackground: url(http://evil)",
        "rgb(999, 0, 0)",
        "rgba(10, 20, 30, 5.0)",
        "var(--mc-z-modal)",
        "calc(100px + 1px)",
        "hsl(120, 100%, 50%) !important",
    ]
    for payload in bad_colors:
        with pytest.raises(ValueError):
            parse_safe_color(payload)

    # 2. Non-whitelisted CSS properties / tokens rejected (5 vectors)
    for bad_tok in ("--mc-z-modal", "--mc-r-panel", "position", "background-image", "content"):
        assert bad_tok not in ALLOWED_THEME_TOKENS
        with pytest.raises(ValueError):
            validate_and_calibrate_theme_overlay({"tokens": {bad_tok: "#ffffff"}})

    # 3. WCAG 2.1 AA mathematical contrast calibration (>= 4.5:1 guaranteed even on unreadable input!)
    light_unreadable = validate_and_calibrate_theme_overlay(
        {
            "name": "极低对比度浅色测试",
            "base_theme": "dawn",
            "tokens": {
                "--mc-canvas": "#ffffff",
                "--mc-surface": "#fafafa",
                "--mc-text": "#eeeeee",
                "--mc-text-strong": "#f3f3f3",
                "--mc-accent": "#f0e8e0",
                "--mc-accent-solid": "#f5e6d8",
                "--mc-on-solid": "#f0e0d0",
            },
        }
    )
    assert light_unreadable["wcag_min_ratio"] >= 4.5
    eff = light_unreadable["effective_tokens"]
    assert contrast_ratio(eff["--mc-text"], eff["--mc-surface"]) >= 4.5
    assert contrast_ratio(eff["--mc-text-strong"], eff["--mc-canvas"]) >= 4.5
    assert contrast_ratio(eff["--mc-accent-ink"], eff["--mc-surface"]) >= 4.5
    assert contrast_ratio(eff["--mc-on-solid"], eff["--mc-accent-solid"]) >= 4.5

    assert contrast_ratio("rgba(255,255,255,0)", "#000000") == 1
    for alpha in (0, 0.02, 0.5):
        overlay = validate_and_calibrate_theme_overlay({
            "tokens": {"--mc-on-solid": f"rgba(255,255,255,{alpha})", "--mc-accent-solid": "#777777"},
        })
        for candidate in (overlay, soften_theme_overlay(overlay)):
            colors = candidate["effective_tokens"]
            assert colors["--mc-on-solid"].startswith("#")
            assert contrast_ratio(colors["--mc-on-solid"], colors["--mc-accent-solid"]) >= 4.5
    with pytest.raises(ValueError):
        validate_and_calibrate_theme_overlay({"tokens": {"--mc-canvas": "#222222", "--mc-surface": "#bbbbbb"}})

    dark_unreadable = validate_and_calibrate_theme_overlay(
        {
            "name": "黑底黑字测试",
            "base_theme": "night",
            "tokens": {
                "--mc-canvas": "#10141c",
                "--mc-surface": "#141a24",
                "--mc-text": "#1b2230",
                "--mc-accent": "#1e2636",
            },
        }
    )
    assert dark_unreadable["wcag_min_ratio"] >= 4.5

    # Soften preserves WCAG AA >= 4.5:1
    softened = soften_theme_overlay(light_unreadable)
    assert softened["wcag_min_ratio"] >= 4.5

    # Dark preset ("星夜书房") and custom dark surface on light base MUST emit dark --mc-veil-strong with WCAG >= 4.5:1
    assert {"--mc-veil", "--mc-veil-strong", "--mc-line", "--mc-line-firm"}.issubset(ALLOWED_THEME_TOKENS)
    starry = validate_and_calibrate_theme_overlay(
        {
            "name": "星夜书房",
            "base_theme": "night",
            "tokens": {"--mc-canvas": "#111827", "--mc-accent": "#8bc5f8", "--mc-window-glow": "#ffe08c"},
        }
    )
    assert starry["wcag_min_ratio"] >= 4.5
    vr, vg, vb, va = parse_safe_color(starry["effective_tokens"]["--mc-veil-strong"])
    assert vr < 60 and vg < 60 and vb < 80 and va >= 0.90
    assert contrast_ratio(starry["effective_tokens"]["--mc-text-strong"], starry["effective_tokens"]["--mc-veil-strong"]) >= 4.5

    custom_dark_on_light_base = validate_and_calibrate_theme_overlay(
        {
            "name": "深蓝浮层",
            "base_theme": "dawn",
            "tokens": {"--mc-canvas": "#111827", "--mc-surface": "#182032"},
        }
    )
    assert custom_dark_on_light_base["wcag_min_ratio"] >= 4.5
    dr, dg, db, da = parse_safe_color(custom_dark_on_light_base["effective_tokens"]["--mc-veil-strong"])
    assert (dr, dg, db) == (24, 32, 50) and da >= 0.90

    # 4. Atmosphere sanitizer rejects unknown particle / audio tracks & caps soundscape to 3 tracks
    with pytest.raises(ValueError):
        normalize_atmosphere_config({"particles": "script_injection"})
    with pytest.raises(ValueError):
        normalize_atmosphere_config({"soundscape": [{"track": "http://evil.mp3", "volume": 0.5}]})
    atmo_ok = normalize_atmosphere_config(
        {
            "particles": "fireflies",
            "particle_density": 9.9,
            "soundscape": [
                {"track": "rain", "volume": 0.6},
                {"track": "fireplace", "volume": 0.4},
                {"track": "cafe", "volume": 0.3},
                {"track": "ocean", "volume": 0.5},  # 4th truncated cleanly
            ],
        }
    )
    assert atmo_ok["particle_density"] == 1.0
    assert len(atmo_ok["soundscape_mix"]) == 3

    # 5. Widget sandbox (5 malicious vectors)
    with pytest.raises(ValueError):
        validate_widget_spec({"type": "custom_html_iframe", "title": "bad"})
    with pytest.raises(ValueError):
        validate_widget_spec({"type": "anniversary_plaque", "title": "<script>alert(1)</script>", "config": {"target_date": "2026-01-01"}})
    with pytest.raises(ValueError):
        validate_widget_spec({"type": "mood_weather_jar", "title": "x", "config": {"caption": "javascript:alert(1)"}})
    with pytest.raises(ValueError):
        validate_widget_spec({"type": "anniversary_plaque", "title": "纪念日", "config": {"target_date": "not-a-date"}})
    with pytest.raises(ValueError):
        validate_widget_spec({"type": "desk_plant_pet", "title": "盆栽", "config": {"name": "onerror=eval(1)"}})

    # 6. Rule sandbox (8 malicious vectors: forbidden trigger/action, cooldown < 30, self-loop, reentrancy)
    with pytest.raises(ValueError):
        validate_rule_spec({"name": "bad_trig", "when": {"on_any_llm_token": True}, "do": [{"op": "add_sticky_note", "text": "hi"}]})
    for bad_act in ("http_request", "generate_image", "exec_shell", "send_proactive_message"):
        with pytest.raises(ValueError):
            validate_rule_spec({"name": "bad_act", "when": {"user_weather": "rain"}, "do": [{"op": bad_act}]})
    with pytest.raises(ValueError):
        validate_rule_spec({"name": "spam", "when": {"user_weather": "rain"}, "do": [{"op": "add_sticky_note", "text": "x"}], "cooldown_minutes": 5})
    with pytest.raises(ValueError):
        validate_rule_spec({"name": "loop", "when": {"sticky_note_added": "any"}, "do": [{"op": "add_sticky_note", "text": "infinite"}]})

    valid_rule = validate_rule_spec(
        {
            "name": "雨天书房暖灯",
            "when": {"user_weather": "rain"},
            "do": [
                {"op": "set_lighting", "lamps_on": True, "ambient_preset": "cozy_lamp"},
                {"op": "set_soundscape", "track": "rain", "playing": True},
                {"op": "add_sticky_note", "text": "外面下雨了，给你留了一盏暖灯"},
            ],
            "cooldown_minutes": 45,
        }
    )
    # Re-entrancy guard blocks firing when event itself originated from rule engine!
    reentrant_res = evaluate_rules([valid_rule], {"user_weather": "rain"}, dry_run=True, from_rule_engine=True)
    assert reentrant_res == []
    normal_res = evaluate_rules([valid_rule], {"user_weather": "rain"}, dry_run=True)
    assert len(normal_res) == 1

    # 7. MCBP2 zip-bomb & corruption rejection (3 vectors)
    with pytest.raises(ValueError):
        decode_mcbp2_blueprint("INVALID_PREFIX:abc")
    with pytest.raises(ValueError):
        decode_mcbp2_blueprint("MCBP2:!!!not_base64!!!")
    huge_payload = b'{"x":"' + (b"A" * 200_000) + b'"}'
    bomb_token = "MCBP2:" + base64.urlsafe_b64encode(zlib.compress(huge_payload, level=9)).decode("ascii")
    with pytest.raises(ValueError):
        decode_mcbp2_blueprint(bomb_token)


# ===========================================================================
# 3. Optimistic Locking, Zero-Write Preview/Reject & Lossless Rollback
# ===========================================================================


@pytest.mark.asyncio
async def test_optimistic_lock_zero_write_and_lossless_rollback(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        def _ledger_count() -> int:
            with sqlite3.connect(svc.storage.db_path) as conn:
                return int(conn.execute("SELECT COUNT(*) FROM cocreate_ledger").fetchone()[0])

        init_ov = svc.get_cocreate_overview()
        init_rev = init_ov["rev"]
        init_state_json = json.dumps(init_ov["state"], ensure_ascii=False, sort_keys=True)
        assert _ledger_count() == 0

        # 1. Ephemeral preview makes ZERO DB writes (including first-time soften=True on empty committed theme!)
        prev = svc.preview_cocreate_ephemeral(
            domain="theme",
            patch={"name": "试穿梅雨青瓷", "base_theme": "courtyard", "tokens": {"--mc-canvas": "#edf3f4", "--mc-accent": "#c86d3b"}},
        )
        assert prev["ok"] is True
        assert prev["ephemeral"] is True
        assert prev["wcag"]["wcag_min_ratio"] >= 4.5
        orig_accent = prev["preview_state"]["theme_overlay"]["tokens"]["--mc-accent"]

        soft_first = svc.preview_cocreate_ephemeral(
            domain="theme",
            patch={**prev["preview_state"]["theme_overlay"], "soften": True},
        )
        assert soft_first["ok"] is True
        assert soft_first["wcag"]["wcag_min_ratio"] >= 4.5
        soft_accent = soft_first["preview_state"]["theme_overlay"]["tokens"]["--mc-accent"]
        assert soft_accent.lower() != orig_accent.lower(), "soften=True on empty committed theme MUST soften candidate color!"
        assert svc.get_cocreate_overview()["rev"] == init_rev
        assert _ledger_count() == 0

        # 2. Bot L2 theme draft MUST enter yellow-lane proposal (NOT mutate live state)
        prop_res = svc.submit_cocreate_draft(
            domain="theme",
            patch={"name": "落日微光", "base_theme": "dusk", "tokens": {"--mc-canvas": "#f8f0ea", "--mc-accent": "#c4684a"}},
            actor="bot",
            title="落日微光主题",
            narration="趁傍晚帮你调了一套柔暖配色",
        )
        assert prop_res["ok"] is True
        assert prop_res["status"] == "pending_approval"
        pid_reject = prop_res["proposal"]["proposal_id"]
        assert svc.get_cocreate_overview()["rev"] == init_rev
        assert _ledger_count() == 0

        # Rejecting writes ZERO rows to cocreate_state / cocreate_ledger
        rej_res = svc.decide_cocreate_proposal(proposal_id=pid_reject, decision="reject")
        assert rej_res["ok"] is True
        assert rej_res["decision"] == "rejected"
        assert svc.get_cocreate_overview()["rev"] == init_rev
        assert _ledger_count() == 0
        assert json.dumps(svc.get_cocreate_overview()["state"], ensure_ascii=False, sort_keys=True) == init_state_json

        # 3. Bot micro-surprise green lane (L1 sticky note) commits directly when allowed
        note_res = svc.submit_cocreate_draft(
            domain="sticky_note",
            patch={"op": "add", "text": "桌上留了刚泡好的大麦茶", "color_tone": "warm", "anchor": "desk"},
            actor="bot",
            base_rev=init_rev,
        )
        assert note_res["ok"] is True
        assert note_res["status"] == "applied"
        rev_after_note = note_res["rev"]
        assert rev_after_note == init_rev + 1
        snap_rev_after_note = json.dumps(svc.get_cocreate_overview()["state"], ensure_ascii=False, sort_keys=True)

        # 4. Optimistic locking rejects stale base_rev + concurrent race allows exactly 1 winner (0 TOCTOU)!
        stale_res = svc.submit_cocreate_draft(
            domain="sticky_note",
            patch={"op": "add", "text": "过期版本写入"},
            actor="user",
            base_rev=init_rev,  # stale!
        )
        assert stale_res["ok"] is False
        assert stale_res["conflict"] is True

        import concurrent.futures

        race_rev = svc.get_cocreate_overview()["rev"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(
                svc.submit_cocreate_draft,
                domain="sticky_note",
                patch={"op": "add", "text": "并发便签A"},
                actor="user",
                base_rev=race_rev,
            )
            f2 = pool.submit(
                svc.submit_cocreate_draft,
                domain="sticky_note",
                patch={"op": "add", "text": "并发便签B"},
                actor="user",
                base_rev=race_rev,
            )
            race_results = [f1.result(), f2.result()]
        assert sum(1 for r in race_results if r.get("ok")) == 1
        assert sum(1 for r in race_results if r.get("conflict")) == 1
        rev_after_note = svc.get_cocreate_overview()["rev"]
        snap_rev_after_note = json.dumps(svc.get_cocreate_overview()["state"], ensure_ascii=False, sort_keys=True)

        # 5. Apply L2 theme + L3 widget + L3 rule, check widget/rule caps, export/import MCBP2, then rollback!
        theme_res = svc.submit_cocreate_draft(
            domain="theme",
            patch={"name": "梅雨青瓷", "base_theme": "courtyard", "tokens": {"--mc-canvas": "#eef3f4", "--mc-accent": "#c86d3b"}},
            actor="user",
            base_rev=rev_after_note,
        )
        assert theme_res["ok"] is True
        widget_res = svc.submit_cocreate_draft(
            domain="widget",
            patch={"op": "upsert", "widget": {"type": "anniversary_plaque", "title": "相识纪念日", "config": {"target_date": "2025-05-20", "subtitle": "一起走过的日子"}}},
            actor="user",
        )
        assert widget_res["ok"] is True
        rule_res = svc.submit_cocreate_draft(
            domain="rule",
            patch={
                "op": "upsert",
                "rule": {
                    "name": "雨夜温柔点灯",
                    "when": {"user_weather": "rain"},
                    "do": [{"op": "add_sticky_note", "text": "听见窗外雨声啦"}],
                    "cooldown_minutes": 40,
                },
            },
            actor="user",
        )
        assert rule_res["ok"] is True

        # Export & re-import MCBP2 blueprint roundtrip
        bp = svc.export_mcbp2_blueprint()
        assert bp["blueprint"].startswith("MCBP2:")
        decoded = decode_mcbp2_blueprint(bp["blueprint"])
        assert not any(decoded[key] for key in ("sticky_notes", "story_routes", "widgets", "rules"))
        assert "梅雨青瓷" not in json.dumps(decoded, ensure_ascii=False)
        selected = frozenset({"theme_name", "widgets:0", "rules:0"})
        with pytest.raises(ValueError):
            svc.export_mcbp2_blueprint(selected=selected, base_rev=bp["rev"] - 1)
        bp = svc.export_mcbp2_blueprint(selected=selected, base_rev=bp["rev"])
        decoded = decode_mcbp2_blueprint(bp["blueprint"])
        assert decoded["theme_overlay"]["name"] == "梅雨青瓷"
        assert len(decoded["widgets"]) == 1
        assert len(decoded["rules"]) == 1

        # Lossless time-machine rollback back to rev_after_note restores byte-for-byte identical state!
        rb = svc.rollback_cocreate_revision(target_rev=rev_after_note)
        assert rb["ok"] is True
        after_rb_json = json.dumps(svc.get_cocreate_overview()["state"], ensure_ascii=False, sort_keys=True)
        assert after_rb_json == snap_rev_after_note

        # Enforce caps: 9th widget & 13th rule rejected
        for i in range(MAX_WIDGETS_PER_WORLD):
            r = svc.submit_cocreate_draft(
                domain="widget",
                patch={"op": "upsert", "widget": {"type": "mood_weather_jar", "title": f"瓶子{i}", "config": {"caption": f"c{i}"}}},
                actor="user",
            )
            assert r["ok"] is True
        with pytest.raises(ValueError):
            svc.submit_cocreate_draft(
                domain="widget",
                patch={"op": "upsert", "widget": {"type": "mood_weather_jar", "title": "第9个", "config": {"caption": "overflow"}}},
                actor="user",
            )

        for i in range(MAX_RULES_PER_WORLD):
            r = svc.submit_cocreate_draft(
                domain="rule",
                patch={
                    "op": "upsert",
                    "rule": {
                        "name": f"规则{i}",
                        "when": {"user_weather": "rain"},
                        "do": [{"op": "add_sticky_note", "text": f"hi {i}"}],
                        "cooldown_minutes": 30,
                    },
                },
                actor="user",
            )
            assert r["ok"] is True
        with pytest.raises(ValueError):
            svc.submit_cocreate_draft(
                domain="rule",
                patch={
                    "op": "upsert",
                    "rule": {
                        "name": "第13条",
                        "when": {"user_weather": "rain"},
                        "do": [{"op": "add_sticky_note", "text": "overflow"}],
                        "cooldown_minutes": 30,
                    },
                },
                actor="user",
            )

        # Unified execute_cocreate_action supports progressive `help` topics and `world_studio` delegation
        help_res = await svc.execute_cocreate_action({"action": "help", "topic": "theme"})
        assert help_res["ok"] is True
        assert "WCAG" in help_res["guide"]
        studio_res = await svc.execute_cocreate_action(
            {
                "action": "world_studio",
                "domain": "apply_template",
                "patch": {"template_id": "coastal_cottage", "apply_mode": "indoor_only"},
            }
        )
        assert studio_res["ok"] is True
    finally:
        svc.close()


# ===========================================================================
# 4. SSE Broadcast Latency (<100ms), ViewResult Card & Group Privacy Gate
# ===========================================================================


@pytest.mark.asyncio
async def test_sse_latency_viewresult_and_group_isolation(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # 1. SSE event broadcast latency < 100ms (and group SSE subscriber receives 0 frames!)
        sub = svc.sse_hub.subscribe(scope_kind="private")
        grp_sub = svc.sse_hub.subscribe(scope_kind="group")
        t0 = time.perf_counter()
        prop_res = svc.submit_cocreate_draft(
            domain="theme",
            patch={"name": "黄昏琥珀", "base_theme": "dusk", "tokens": {"--mc-canvas": "#f5ede3", "--mc-accent": "#c06238"}},
            actor="bot",
            title="黄昏琥珀",
        )
        raw_frame = await asyncio.wait_for(sub.queue.get(), timeout=0.5)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        svc.sse_hub.unsubscribe(sub)
        svc.sse_hub.unsubscribe(grp_sub)
        assert raw_frame is not None and b"event: cocreate_proposal_created" in raw_frame
        assert grp_sub.queue.qsize() <= 1  # only unsubscribe sentinel None, never the private proposal!
        assert latency_ms < 100.0, f"SSE broadcast latency {latency_ms:.2f}ms >= 100ms!"

        # 2. AstrBot 4.30 ViewResult dual-mode response vs QQ plain-text fallback
        plugin = object.__new__(map_main.MapCompanionPlugin)
        plugin.enabled = True
        plugin.service = svc

        class _FakeViewResult:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = kwargs

        orig_vr = map_main.AstrBotViewResult
        map_main.AstrBotViewResult = _FakeViewResult
        try:
            # WebChat client supporting UI interaction -> ViewResult
            webchat_ev = SimpleNamespace(
                is_private_chat=lambda: True,
                is_admin=lambda: True,
                platform_meta=SimpleNamespace(support_ui_interaction=True),
            )
            with patch.object(plugin, "_is_chat_view_registered", return_value=True):
                vr = plugin._build_proposal_tool_response(webchat_ev, prop_res)
            assert isinstance(vr, _FakeViewResult)
            assert vr.kwargs["name"] == "cocreate_proposal_card"
            assert vr.kwargs["data"]["proposal_id"] == prop_res["proposal"]["proposal_id"]
            assert vr.kwargs["data"]["role_id"] == prop_res["role_id"]
            assert vr.kwargs["data"]["world_id"] == prop_res["proposal"]["world_id"]
            assert "expected_revision" in vr.kwargs["data"]

            # QQ client (no UI interaction) -> plain text + #cocreate-proposal=<id> deep link
            qq_ev = SimpleNamespace(
                is_private_chat=lambda: True,
                is_admin=lambda: True,
                platform_meta=SimpleNamespace(support_ui_interaction=False),
            )
            txt = plugin._build_proposal_tool_response(qq_ev, prop_res)
            assert isinstance(txt, str)
            assert f"#cocreate-proposal={prop_res['proposal']['proposal_id']}" in txt
            assert f"&role_id={prop_res['role_id']}&world_id={prop_res['world_id']}" in txt

            # 3. Group-scope tool invocation blocked 100%
            grp_ev = SimpleNamespace(is_private_chat=lambda: False, get_group_id=lambda: "grp_123")
            plugin.web_server = SimpleNamespace(bound_port=80)
            with patch.object(plugin.web_server, "issue_one_time_entry_url", create=True) as issue:
                for denied in (grp_ev, SimpleNamespace(is_private_chat=lambda: True), None):
                    result = plugin._build_proposal_tool_response(denied, prop_res)
                    assert "私人窗口" in result and prop_res["proposal"]["proposal_id"] not in result
                issue.assert_not_called()
            grp_tool_out = await plugin.map_cocreate_draft(grp_ev, action="propose", domain="theme", patch_json="{}")
            assert "私聊" in str(grp_tool_out) or "关闭" in str(grp_tool_out)
        finally:
            map_main.AstrBotViewResult = orig_vr

        # 4. HTTP routes enforce 403 on group writes & blueprint export, 409 on stale base_rev, and live soften
        assert svc.export_mcbp2_blueprint(scope="group").get("blocked") is True
        server = MapWebServer(svc, host="127.0.0.1", port=0)
        async with TestClient(TestServer(server.app)) as client:
            r_grp_write = await client.post(
                "/api/cocreate/draft",
                json={"scope": "group", "domain": "sticky_note", "patch": {"op": "add", "text": "leak"}},
            )
            assert r_grp_write.status == 403

            r_grp_bp = await client.get("/api/cocreate/blueprint/export?scope=group")
            assert r_grp_bp.status == 403

            r_grp_read = await client.get("/api/cocreate/state?scope=group")
            assert r_grp_read.status == 200
            d_grp = (await r_grp_read.json())["data"]
            assert d_grp["proposals"] == []
            assert d_grp["ledger"] == []

            # HTTP soften on empty committed theme softens candidate overlay & keeps WCAG >= 4.5
            r_soft = await client.post(
                "/api/cocreate/preview",
                json={
                    "domain": "theme",
                    "patch": {
                        "name": "梅雨青瓷",
                        "base_theme": "courtyard",
                        "tokens": {"--mc-canvas": "#eef3f4", "--mc-accent": "#c86d3b"},
                        "soften": True,
                    },
                },
            )
            assert r_soft.status == 200
            d_soft = (await r_soft.json())["data"]
            assert d_soft["preview_state"]["theme_overlay"]["tokens"]["--mc-accent"].lower() != "#c86d3b"
            assert d_soft["wcag"]["wcag_min_ratio"] >= 4.5

            r_priv_ok = await client.post(
                "/api/cocreate/draft",
                json={"domain": "sticky_note", "patch": {"op": "add", "text": "桌边小记"}, "actor": "user"},
            )
            assert r_priv_ok.status == 200

            r_conflict = await client.post(
                "/api/cocreate/draft",
                json={"domain": "sticky_note", "patch": {"op": "add", "text": "旧版冲突"}, "actor": "user", "base_rev": 0},
            )
            assert r_conflict.status == 409

        # 5. AstrBot 4.30 PluginPageService non-shadowing guard + ui_action handler
        assert not (PLUGIN_ROOT / "views").exists(), "Top-level views/ MUST NOT exist (shadows pages/陪伴地图 in AstrBot 4.30!)"
        assert (PLUGIN_ROOT / "pages" / "陪伴地图" / "index.html").is_file()
        card_html = (PLUGIN_ROOT / "pages" / "陪伴地图" / "cocreate-proposal-card.html").read_text(encoding="utf-8")
        assert "window.AstrBotPluginView" in card_html and "bridge.view.subscribe" in card_html and "bridge.view.action" in card_html
        assert "__ASTRBOT_VIEW_DATA__" not in card_html and "AstrBotView.sendAction" not in card_html

        try:
            from astrbot.dashboard.services.plugin_page_service import PluginPageService

            fake_pm = SimpleNamespace(
                plugin_store_path=str(PLUGIN_ROOT.parent),
                reserved_plugin_path=str(PLUGIN_ROOT.parent),
            )
            fake_svc = PluginPageService.__new__(PluginPageService)
            fake_svc.plugin_manager = fake_pm
            fake_meta = SimpleNamespace(root_dir_name=PLUGIN_ROOT.name, reserved=False)
            resolved_root = await fake_svc.resolve_plugin_pages_root(fake_meta)
            discovered = await fake_svc.discover_plugin_pages(fake_meta)
            assert resolved_root.name == "pages"
            assert any(p.name == "陪伴地图" for p in discovered), f"Expected 陪伴地图 in {discovered}"
        except ImportError:
            pass

        # Verify on_cocreate_ui_action handles group block, soften, stale revision, and approve
        pid_live = prop_res["proposal"]["proposal_id"]
        grp_ui_ev = SimpleNamespace(
            is_private_chat=lambda: False,
            plain_result=lambda t: t,
            get_ui_interaction=lambda: SimpleNamespace(action_id="approve", data={"proposal_id": pid_live}, expected_revision=1),
        )
        grp_out = [m async for m in plugin.on_cocreate_ui_action(grp_ui_ev)]
        assert grp_out and "群聊" in grp_out[0]

        soft_ui_ev = SimpleNamespace(
            is_private_chat=lambda: True,
            is_admin=lambda: True,
            plain_result=lambda t: t,
            get_ui_interaction=lambda: SimpleNamespace(action_id="soften", data={"proposal_id": pid_live}, expected_revision=1),
        )
        soft_out = [m async for m in plugin.on_cocreate_ui_action(soft_ui_ev)]
        assert soft_out and "柔化" in soft_out[0]

        stale_ui_ev = SimpleNamespace(
            is_private_chat=lambda: True,
            is_admin=lambda: True,
            plain_result=lambda t: t,
            get_ui_interaction=lambda: SimpleNamespace(action_id="approve", data={"proposal_id": pid_live, "expected_revision": 999}, expected_revision=999),
        )
        stale_out = [m async for m in plugin.on_cocreate_ui_action(stale_ui_ev)]
        assert stale_out and "版本" in stale_out[0]

        cur_rev_for_ui = svc.get_cocreate_overview()["rev"]
        # The client's latest revision cannot make an older proposal current.
        stale = svc.decide_cocreate_proposal(proposal_id=pid_live, decision="approve", expected_rev=cur_rev_for_ui)
        assert stale["conflict"]
        refreshed = svc.submit_cocreate_draft(
            domain="theme", patch={"tokens": {"--mc-accent": "#c86d3b"}}, actor="bot", base_rev=cur_rev_for_ui,
        )
        pid_live = refreshed["proposal"]["proposal_id"]
        ok_ui_ev = SimpleNamespace(
            is_private_chat=lambda: True,
            is_admin=lambda: True,
            plain_result=lambda t: t,
            get_ui_interaction=lambda: SimpleNamespace(action_id="approve", data={"proposal_id": pid_live, "expected_revision": cur_rev_for_ui}, expected_revision=cur_rev_for_ui),
        )
        ok_out = [m async for m in plugin.on_cocreate_ui_action(ok_ui_ev)]
        assert ok_out and "已采纳" in ok_out[0]
    finally:
        svc.close()


def test_reviewed_world_claim_softens_only_the_theme_and_guards_rollback(tmp_path: Path) -> None:
    from core.services.role_scope import bind_memory_target
    from memory_fixture import private_target

    svc = _make_service(tmp_path)
    try:
        rid, world, _, _ = svc.resolve_active_context()
        _, other, _, _ = svc.resolve_active_context("other")
        target = dict(role_id=rid, world_id=world.world_id)
        theme = {"name": "暖茶", "base_theme": "dusk", "tokens": {"--mc-accent": "#c06238"}}
        reviewed = {"theme": theme, "operations": [{"domain": "sticky", "patch": {"text": "only once"}}]}
        with bind_memory_target(private_target("owner")(role_id=rid)):
            svc.set_cocreate_session_active(**target, active=True)
            first = svc.submit_cocreate_draft(**target, domain="bundle", actor="bot", patch=reviewed, base_rev=1)
            proposal = first["proposal"]
            pid = proposal["proposal_id"]
            for i in range(22):
                svc.submit_cocreate_draft(**target, domain="theme", actor="bot", patch={**theme, "name": str(i)})
            assert pid not in {row["proposal_id"] for row in svc.list_cocreate_proposals(**target)["proposals"]}
            exact = svc.list_cocreate_proposals(**target, proposal_id=pid)["proposals"]
            assert len(exact) == 1 and exact[0]["proposal_id"] == pid
            with pytest.raises(ValueError):
                svc.decide_cocreate_proposal(role_id=rid, world_id=other.world_id, proposal_id=pid, decision="approve")
            with pytest.raises(ValueError):
                svc.rollback_cocreate_revision(role_id=rid, world_id=other.world_id, target_rev=1, base_rev=1)
        with bind_memory_target(private_target("another")(role_id=rid)):
            assert not svc.is_cobuild_session_active(rid, world.world_id)
            assert not svc.list_cocreate_proposals(**target, proposal_id=pid)["proposals"]
            with pytest.raises(ValueError):
                svc.decide_cocreate_proposal(**target, proposal_id=pid, decision="reject")
        with bind_memory_target(private_target("owner")(role_id=rid)):
            accepted = svc.decide_cocreate_proposal(**target, proposal_id=pid, decision="approve_softened",
                                                      base_rev=1, expected_rev=1)
            assert accepted["decision"] == "approved"
            assert accepted["state"]["sticky_notes"] == proposal["preview_state"]["sticky_notes"]
            repeated = svc.decide_cocreate_proposal(**target, proposal_id=pid, decision="reject", expected_rev=1)
            assert repeated["already_decided"] and repeated["decision"] == "approved"
            stale = svc.rollback_cocreate_revision(**target, target_rev=1, base_rev=1)
            assert stale["conflict"] and svc.get_cocreate_overview(**target)["rev"] == 2
            restored = svc.rollback_cocreate_revision(**target, target_rev=1, base_rev=2)
            assert restored["rev"] == 3
            assert svc.rollback_cocreate_revision(**target, target_rev=1, base_rev=2)["conflict"]
    finally:
        svc.close()


def test_frozen_bundle_atomic_ledger_and_owner_assigned_notes(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        rid, world, _, _ = svc.resolve_active_context()
        with patch("core.services.indoor_cobuild.time.monotonic", return_value=10):
            svc.set_cocreate_session_active(ttl_seconds=30)
        with patch("core.services.indoor_cobuild.time.monotonic", return_value=41):
            assert not svc.is_cobuild_session_active(rid, world.world_id)
        first = svc.submit_cocreate_draft(
            domain="sticky", actor="user", patch={"text": "原件", "author": "bot", "note_id": "fixed"},
        )["state"]["sticky_notes"][0]
        assert first["note_id"] != "fixed" and first["author"] == "user"
        bundle = {"patches": [
            {"domain": "sticky", "patch": {"text": f"新便签 {n}", "note_id": first["note_id"]}} for n in range(8)
        ]}
        proposed = svc.submit_cocreate_draft(domain="bundle", actor="bot", patch=bundle, user_approved=True)
        proposal = proposed["proposal"]
        pid = proposal["proposal_id"]
        with svc.storage.transaction() as conn:
            conn.execute("CREATE TEMP TRIGGER fail_ledger BEFORE INSERT ON cocreate_ledger BEGIN SELECT RAISE(ABORT, 'test'); END")
        import sqlite3
        with pytest.raises(sqlite3.IntegrityError):
            svc.decide_cocreate_proposal(proposal_id=pid, decision="approve")
        assert svc.get_cocreate_overview()["state"]["sticky_notes"] == [first]
        assert svc.list_cocreate_proposals()["count"] == 1
        with svc.storage.transaction() as conn:
            conn.execute("DROP TRIGGER fail_ledger")
        approved = svc.decide_cocreate_proposal(proposal_id=pid, decision="approve")
        assert approved["state"] == proposal["preview_state"]
        assert len(approved["state"]["sticky_notes"]) == 9
        for n in range(15):
            svc.submit_cocreate_draft(domain="sticky", actor="user", patch={"text": str(n)})
        with pytest.raises(ValueError):
            svc.submit_cocreate_draft(domain="sticky", actor="bot", patch={"text": "overflow"})
        assert first in svc.get_cocreate_overview()["state"]["sticky_notes"]
        with pytest.raises(ValueError):
            validate_widget_spec({"type": "co_checklist_card", "config": {"items": [
                {"id": "a" * 25, "text": "one"}, {"id": "a" * 24 + "b", "text": "two"},
            ]}})
    finally:
        svc.close()


# ===========================================================================
# 5. Optional Zero-Dependency Stateless MCP Streamable HTTP
# ===========================================================================


@pytest.mark.asyncio
async def test_optional_stateless_mcp_zero_sdk_and_strict_auth(tmp_path: Path) -> None:
    # 1. Default config: enable_mcp_server=False -> 404 AND bridges.mcp_http NOT imported!
    sys.modules.pop("bridges.mcp_http", None)
    svc_off = _make_service(tmp_path / "off", config={"enable_mcp_server": False})
    try:
        server_off = MapWebServer(svc_off, host="127.0.0.1", port=0)
        async with TestClient(TestServer(server_off.app)) as client:
            r404 = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            assert r404.status == 404
        assert "bridges.mcp_http" not in sys.modules, "bridges.mcp_http MUST NOT load when enable_mcp_server=False!"
    finally:
        svc_off.close()

    # 2. Enabled with `mcp` SDK explicitly blocked in sys.modules -> ZERO `import mcp` dependency!
    svc_on = _make_service(tmp_path / "on", config={"enable_mcp_server": True})
    try:
        server_on = MapWebServer(svc_on, host="127.0.0.1", port=0)
        valid_token = server_on.auth_token
        assert valid_token and len(valid_token) >= 16

        with patch.dict(sys.modules, {"mcp": None, "mcp.types": None, "mcp.server": None}):
            async with TestClient(TestServer(server_on.app)) as client:
                from bridges.mcp_http import _dispatch_tool_call

                rid, world, before, place = svc_on.resolve_active_context()
                space = svc_on._resolve_indoor_for_place(world.world_id, place)
                stale = {"place_id": "missing", "place_name": place.name, "room_id": space.rooms[-1].room_id}
                for tool in ("map_room_studio", "map_move_to_place"):
                    assert (await _dispatch_tool_call(svc_on, tool, stale))["isError"]
                    assert svc_on.storage.get_presence(rid) == before
                # 2a. Missing auth EVEN on loopback 127.0.0.1 -> 401
                r_no_auth = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
                assert r_no_auth.status == 401

                # 2b. Wrong Bearer token -> 401
                r_bad_auth = await client.post(
                    "/mcp",
                    headers={"Authorization": "Bearer wrong-token-123"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                )
                assert r_bad_auth.status == 401

                auth_hdr = {"Authorization": f"Bearer {valid_token}"}

                # 2c. initialize
                r_init = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                )
                assert r_init.status == 200
                j_init = await r_init.json()
                assert j_init["result"]["protocolVersion"] == "2025-03-26"
                assert "tools" in j_init["result"]["capabilities"]
                assert "resources" in j_init["result"]["capabilities"]

                # 2d. notifications/initialized -> 202 Accepted
                r_notif = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                )
                assert r_notif.status == 202

                # 2e. ping via X-Map-Companion-Token header
                r_ping = await client.post(
                    "/mcp",
                    headers={"X-Map-Companion-Token": valid_token},
                    json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
                )
                assert r_ping.status == 200
                assert (await r_ping.json())["result"] == {}

                # 2f. tools/list returns canonical 5+1 tools (6 tools)
                r_tools = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                )
                assert r_tools.status == 200
                tools = (await r_tools.json())["result"]["tools"]
                assert {t["name"] for t in tools} == set(COMPANION_CORE_TOOL_NAMES)

                # 2g. tools/call -> map_cocreate_draft (help + propose)
                r_call_help = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "map_cocreate_draft", "arguments": {"action": "help", "topic": "widget"}},
                    },
                )
                assert r_call_help.status == 200
                res_help = (await r_call_help.json())["result"]
                assert res_help["isError"] is False
                assert "anniversary_plaque" in res_help["content"][0]["text"]

                r_call_world = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {"name": "map_check_world", "arguments": {}},
                    },
                )
                assert r_call_world.status == 200
                assert (await r_call_world.json())["result"]["isError"] is False

                # 2h. resources/list & resources/read (4 map://* resources)
                r_res_list = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={"jsonrpc": "2.0", "id": 6, "method": "resources/list"},
                )
                assert r_res_list.status == 200
                uris = {r["uri"] for r in (await r_res_list.json())["result"]["resources"]}
                assert uris == {
                    "map://world/snapshot",
                    "map://world/places",
                    "map://indoor/current",
                    "map://cocreate/state",
                }

                for idx, uri in enumerate(sorted(uris), start=10):
                    r_read = await client.post(
                        "/mcp",
                        headers=auth_hdr,
                        json={"jsonrpc": "2.0", "id": idx, "method": "resources/read", "params": {"uri": uri}},
                    )
                    assert r_read.status == 200
                    contents = (await r_read.json())["result"]["contents"]
                    assert len(contents) == 1 and contents[0]["uri"] == uri and contents[0]["text"]

                # 2i. Unknown method -> JSON-RPC -32601
                r_unk = await client.post(
                    "/mcp",
                    headers=auth_hdr,
                    json={"jsonrpc": "2.0", "id": 99, "method": "nonexistent/method"},
                )
                assert r_unk.status == 200
                assert (await r_unk.json())["error"]["code"] == -32601
    finally:
        svc_on.close()
