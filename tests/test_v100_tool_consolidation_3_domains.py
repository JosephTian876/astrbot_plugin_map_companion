"""Commit 3: Token/Cache LLM Tool Consolidation (16 -> 3 Domain Tools) verification suite."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import main as map_main
from bridges.mcp_http import MCP_CORE_TOOL_SCHEMAS, _dispatch_tool_call
from core.map_service import (
    COMPANION_CORE_TOOL_NAMES,
    LEGACY_LLM_TOOL_TO_DOMAIN,
    MAP_SKILL_TOOL_NAMES,
    MAP_SKILL_TOOLS,
    MapCompanionService,
    normalize_disabled_llm_tools,
)
from core.world_context_writer import STANDALONE_SPATIAL_GUIDANCE, estimate_context_tokens

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _extract_registered_llm_tools() -> dict[str, dict[str, Any]]:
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
        args = node.args.args[2:]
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
                "parameters": {"type": "object", "properties": props, "required": required},
            },
        }
    return schemas


def _make_plugin(tmp_path: Path) -> map_main.MapCompanionPlugin:
    svc = MapCompanionService(
        plugin_root=PLUGIN_ROOT,
        data_dir=tmp_path / "map_data",
        offline_weather_only=True,
        config={"enable_online_routing": False, "enable_companion_bridge": False},
    )
    plugin = object.__new__(map_main.MapCompanionPlugin)
    plugin.enabled = True
    plugin.config = dict(svc.config)
    plugin.service = svc
    plugin.context = None
    plugin.web_server = SimpleNamespace(bound_port=None, base_url="")
    plugin.companion_bridge = SimpleNamespace(is_connected=False)

    async def _fake_scene_art(**kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "message": f"scene_art_ok:{kwargs.get('custom_note', '')}", "scene_art": {}, "pin": {}}

    async def _fake_illus(**kwargs: Any) -> dict[str, Any]:
        return {"ok": True, "message": f"illus_ok:{kwargs.get('style_hint', '')}"}

    plugin.scene_art_bridge = SimpleNamespace(
        generate_scene_art=_fake_scene_art,
        generate_illustrated_floorplan=_fake_illus,
        generate_illustrated_vector_map=_fake_illus,
    )
    return plugin


def test_exactly_three_domain_llm_tools_and_token_reduction() -> None:
    schemas = _extract_registered_llm_tools()
    expected = {"map_observe", "map_room_studio", "map_world_edit"}
    assert set(schemas.keys()) == expected
    assert set(MAP_SKILL_TOOL_NAMES) == expected
    assert set(COMPANION_CORE_TOOL_NAMES) == expected
    assert len(MAP_SKILL_TOOLS) == 3
    assert len(LEGACY_LLM_TOOL_TO_DOMAIN) == 16

    # MCP schemas expose the exact same 3 canonical tools in sorted order
    mcp_names = [s["name"] for s in MCP_CORE_TOOL_SCHEMAS]
    assert mcp_names == ["map_observe", "map_room_studio", "map_world_edit"]

    # Token budget: 3 tools + guidance must be dramatically smaller (~78% below legacy 16-tool ~4,000+ tok)
    priv_payload = json.dumps([schemas[n] for n in sorted(expected)], ensure_ascii=False)
    priv_tok = estimate_context_tokens(priv_payload) + estimate_context_tokens(STANDALONE_SPATIAL_GUIDANCE)
    grp_names = expected - set(map_main.MapCompanionPlugin.GROUP_GATED_AUTHORING_TOOLS)
    assert grp_names == {"map_observe"}
    grp_payload = json.dumps([schemas[n] for n in sorted(grp_names)], ensure_ascii=False)
    grp_tok = estimate_context_tokens(grp_payload) + estimate_context_tokens(STANDALONE_SPATIAL_GUIDANCE)

    assert priv_tok <= 1150, f"3-tool private schema+guidance={priv_tok} exceeded budget!"
    assert grp_tok <= 420, f"1-tool group schema+guidance={grp_tok} exceeded budget!"


def test_legacy_disabled_llm_tools_migration() -> None:
    # Upgrading from old default 10-of-16 disabled list must NOT break any of the 3 domain tools
    old_default = [
        "map_add_landmark",
        "map_apply_world_template",
        "map_create_world",
        "map_design_floorplan",
        "map_edit_indoor_layout",
        "map_generate_illustrated_map",
        "map_generate_scene_art",
        "map_manage_place_or_route",
        "map_manage_wishlist",
        "map_plan_itinerary",
    ]
    assert normalize_disabled_llm_tools(old_default) == []

    # Disabling ALL legacy tools in observe domain disables map_observe cleanly
    assert normalize_disabled_llm_tools(["map_look_around", "map_check_world"]) == ["map_observe"]
    # Direct canonical disable works cleanly
    assert normalize_disabled_llm_tools(["map_world_edit"]) == ["map_world_edit"]


@pytest.mark.asyncio
async def test_legacy_action_and_invalid_autonomy_settings_fail_closed_after_reload(tmp_path: Path) -> None:
    from bridges.mcp_http import _dispatch_tool_call
    from core.map_service import MapCompanionService

    config = {"disabled_llm_tools": ["map_apply_world_template"], "autonomous_photo_share_mode": "invalid"}
    for _ in range(2):
        svc = MapCompanionService(data_dir=tmp_path, config=config, offline_weather_only=True)
        try:
            assert svc.config["autonomous_photo_share_mode"] == "off"
            assert svc.is_llm_tool_disabled("map_apply_world_template")
            assert not svc.is_llm_tool_disabled("map_pin_memory")
            assert not svc.is_llm_tool_disabled("map_world_edit")
            result = await _dispatch_tool_call(svc, "map_world_edit", {"action": "apply_template"})
            assert result["isError"]
            await svc.toggle_skill_tools({"tool_name": "map_observe", "enabled": True})
            with pytest.raises(ValueError):
                await svc.update_settings({"auto_photo_on_arrival": True, "autonomous_photo_share_mode": "invalid"})
            assert svc.config["auto_photo_on_arrival"] is False
            assert svc.config["autonomous_photo_share_mode"] == "off"
        finally:
            svc.close()


@pytest.mark.asyncio
async def test_three_domain_tools_end_to_end_and_privacy_gating(tmp_path: Path) -> None:
    plugin = _make_plugin(tmp_path)
    owner_ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: True, get_sender_id=lambda: "owner_1", get_group_id=lambda: "")
    stranger_ev = SimpleNamespace(is_private_chat=lambda: True, is_admin=lambda: False, get_sender_id=lambda: "stranger_9", get_group_id=lambda: "")
    group_ev = SimpleNamespace(is_private_chat=lambda: False, is_admin=lambda: False, get_sender_id=lambda: "grp_user", get_group_id=lambda: "g_1")
    try:
        # 1. map_observe: look, check, itinerary, memories, album (allowed in private AND group)
        res_look = await plugin.map_observe(owner_ev, action="look", target="room", include_image=True)
        assert hasattr(res_look, "content") and len(res_look.content) == 2

        res_check = json.loads(await plugin.map_observe(owner_ev, action="check", query="nearby"))
        assert "places" in res_check or "nearby" in res_check or "current_place" in res_check

        res_itin = json.loads(await plugin.map_observe(group_ev, action="itinerary"))
        assert "itinerary" in res_itin and "world_name" in res_itin

        res_mem = json.loads(await plugin.map_observe(group_ev, action="memories"))
        assert isinstance(res_mem, dict)

        # 2. Group & stranger DM strictly blocked from map_room_studio and map_world_edit
        for blocked_ev in (group_ev, stranger_ev):
            out_r = await plugin.map_room_studio(blocked_ev, action="move", params_json='{"place_name":"咖啡馆"}')
            assert "私聊" in out_r or "主人" in out_r or "管理员" in out_r
            out_w = await plugin.map_world_edit(blocked_ev, action="add_landmark", params_json='{"name":"BadPlace"}')
            assert "私聊" in out_w or "主人" in out_w or "管理员" in out_w

        # 3. map_world_edit: add_landmark, manage_place_or_route, manage_wishlist, pin_memory, apply_template, illustrated_map
        out_add = await plugin.map_world_edit(
            owner_ev,
            action="add_landmark",
            params_json=json.dumps({"name": "星光书屋", "category": "bookstore"}, ensure_ascii=False),
        )
        assert "星光书屋" in out_add

        out_wl_add = await plugin.map_world_edit(
            owner_ev,
            action="manage_wishlist",
            params_json=json.dumps({"sub_action": "add", "place_name": "岚山竹林", "city": "京都"}, ensure_ascii=False),
        )
        assert "岚山竹林" in out_wl_add or "愿望" in out_wl_add

        out_wl_list = await plugin.map_world_edit(
            owner_ev,
            action="manage_wishlist",
            params_json='{"sub_action":"list"}',
        )
        assert "岚山竹林" in out_wl_list

        out_mem = await plugin.map_world_edit(
            owner_ev,
            action="pin_memory",
            params_json=json.dumps({"kind": "memory", "title": "午后晴空", "content": "一起在窗边看云"}, ensure_ascii=False),
        )
        assert "回忆" in out_mem or "午后晴空" in out_mem

        out_illus = await plugin.map_world_edit(
            owner_ev,
            action="generate_illustrated_map",
            params_json='{"target":"indoor","style_hint":"watercolor"}',
        )
        assert "illus_ok:watercolor" in out_illus

        # 4. map_room_studio: cobuild, cocreate_draft(help), generate_scene_art, move, plan_itinerary
        out_help = await plugin.map_room_studio(
            owner_ev,
            action="cocreate_draft",
            params_json='{"sub_action":"help","topic":"overview"}',
        )
        assert "map_observe" in out_help and "map_room_studio" in out_help

        out_art = await plugin.map_room_studio(
            owner_ev,
            action="generate_scene_art",
            params_json='{"custom_note":"warm rain window"}',
        )
        assert "scene_art_ok:warm rain window" in out_art

        out_cb = await plugin.map_room_studio(
            owner_ev,
            action="cobuild",
            params_json=json.dumps(
                {"operations": [{"op": "set_lighting", "ambient_preset": "cozy_lamp", "lamps_on": True}]},
                ensure_ascii=False,
            ),
        )
        assert "共创" in out_cb

        out_mv = await plugin.map_room_studio(
            owner_ev,
            action="move",
            params_json=json.dumps({"place_name": "星光书屋"}, ensure_ascii=False),
        )
        assert "星光书屋" in out_mv

        # 5. MCP dispatcher handles both new 3 domain tools and legacy aliases
        mcp_obs = await _dispatch_tool_call(plugin.service, "map_observe", {"action": "check", "query": "nearby"})
        assert mcp_obs["isError"] is False
        mcp_legacy = await _dispatch_tool_call(plugin.service, "map_check_world", {"mode": "nearby"})
        assert mcp_legacy["isError"] is False
    finally:
        plugin.service.close()
