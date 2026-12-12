"""Marketplace v1.0.0 polish tests: grouped schema, config migration/persistence, docs, notices & CI."""

from __future__ import annotations

import json
import re
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import Any

import main as plugin_main
from core.map_service import CONFIG_SECTION_KEYS, MapCompanionService, flatten_plugin_config
from core.proxy_config import DEFAULT_USER_AGENT, WIKIMEDIA_USER_AGENT

REPO_ROOT = Path(__file__).resolve().parent.parent


class _FakeAstrBotConfig(dict):
    """Minimal AstrBotConfig test double supporting save_config()."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.save_count = 0

    def save_config(self) -> None:
        self.save_count += 1


def _flatten_schema(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in raw.items():
        if isinstance(val, dict) and val.get("type") == "object" and isinstance(val.get("items"), dict):
            out.update(val["items"])
        else:
            out[key] = val
    return out


class TestV100MarketplacePolish(unittest.TestCase):
    def test_version_and_author_parity_across_manifests(self) -> None:
        meta_text = (REPO_ROOT / "metadata.yaml").read_text(encoding="utf-8")
        pyproj = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        release_notes = (REPO_ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")

        m_ver = re.search(r'^version:\s*"?([^"\s]+)"?', meta_text, re.MULTILINE)
        self.assertIsNotNone(m_ver)
        assert m_ver is not None
        ver = m_ver.group(1)
        self.assertRegex(ver, r"^\d+\.\d+\.\d+$")
        self.assertEqual(pyproj["project"]["version"], ver)
        self.assertEqual(plugin_main.PLUGIN_VERSION, ver)
        self.assertIn(ver, DEFAULT_USER_AGENT)
        self.assertIn(ver, WIKIMEDIA_USER_AGENT)
        self.assertNotIn("beta", DEFAULT_USER_AGENT)
        self.assertNotIn("beta", WIKIMEDIA_USER_AGENT)
        self.assertIn(f"v{ver}", readme_text)
        self.assertIn(f"## v{ver}", release_notes)

        m_author = re.search(r'^author:\s*"?([^"\r\n]+)"?', meta_text, re.MULTILINE)
        self.assertIsNotNone(m_author)
        assert m_author is not None
        self.assertEqual(m_author.group(1).strip(), "JosephTian876")

    def test_grouped_conf_schema_structure_defaults_and_hygiene(self) -> None:
        raw_text = (REPO_ROOT / "_conf_schema.json").read_text(encoding="utf-8")
        self.assertNotIn("12450", raw_text)
        raw_schema = json.loads(raw_text)
        self.assertEqual(tuple(raw_schema.keys()), CONFIG_SECTION_KEYS)

        for sec_key, sec_def in raw_schema.items():
            self.assertEqual(sec_def.get("type"), "object", f"section {sec_key} must be type=object")
            self.assertTrue(sec_def.get("description"), f"section {sec_key} must have Chinese description")
            self.assertIsInstance(sec_def.get("items"), dict)
            self.assertGreater(len(sec_def["items"]), 0)

        flat = _flatten_schema(raw_schema)
        self.assertGreaterEqual(len(flat), 45)
        self.assertIn("owner_user_ids", flat)
        self.assertEqual(flat["owner_user_ids"]["default"], [])
        self.assertEqual(flat["disabled_llm_tools"]["default"], [])
        self.assertEqual(flat["default_preset"]["default"], "modern_apartment")
        self.assertEqual(flat["enable_quick_tunnel"]["default"], False)

    def test_flatten_plugin_config_handles_grouped_legacy_and_mixed_upgrades(self) -> None:
        # 1. Brand-new grouped AstrBot config
        grouped = {
            "basic": {"enabled": False, "user_home_city": "成都", "owner_user_ids": ["10001"]},
            "visual": {"ui_theme": "night"},
            "advanced_server": {"standalone_port": 18888, "enable_quick_tunnel": False},
        }
        flat = flatten_plugin_config(grouped)
        self.assertIs(flat["enabled"], False)
        self.assertEqual(flat["user_home_city"], "成都")
        self.assertEqual(flat["owner_user_ids"], ["10001"])
        self.assertEqual(flat["ui_theme"], "night")
        self.assertEqual(flat["standalone_port"], 18888)

        # 2. Legacy flat config (beta / tests)
        legacy = {"user_home_city": "杭州", "ui_theme": "dusk"}
        self.assertEqual(flatten_plugin_config(legacy), legacy)

        # 3. Mixed upgrade: untouched default in section preserves legacy custom value,
        # while a newly edited non-default value in section wins over stale legacy value.
        mixed = {
            "user_home_city": "杭州",
            "ui_theme": "dusk",
            "basic": {"user_home_city": ""},          # untouched default -> preserve "杭州"
            "visual": {"ui_theme": "walnut"},          # user edited in new section -> "walnut" wins
        }
        upgraded = flatten_plugin_config(mixed)
        self.assertEqual(upgraded["user_home_city"], "杭州")
        self.assertEqual(upgraded["ui_theme"], "walnut")

    def test_service_and_plugin_persist_grouped_config_without_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            grouped_cfg = _FakeAstrBotConfig(
                {
                    "basic": {"enabled": True, "user_home_city": "苏州", "owner_user_ids": ["42"]},
                    "visual": {"ui_theme": "dawn", "user_avatar_mode": "auto_platform"},
                    "advanced_server": {"enable_standalone_server": False, "enable_quick_tunnel": False},
                }
            )
            svc = MapCompanionService(plugin_root=REPO_ROOT, data_dir=Path(tmp) / "svc", config=grouped_cfg)
            try:
                self.assertEqual(svc.config["user_home_city"], "苏州")
                self.assertEqual(svc.config["owner_user_ids"], ["42"])
                # auto_platform alias normalizes cleanly to canonical auto_qq
                self.assertEqual(svc._user_avatar_mode(), "auto_qq")
            finally:
                svc.close()

            # Verify plugin _persist_plugin_config writes back into the matching section dict
            plugin = object.__new__(plugin_main.MapCompanionPlugin)
            plugin._astrbot_config = grouped_cfg
            plugin.config = flatten_plugin_config(grouped_cfg)
            plugin._persist_plugin_config({"ui_theme": "night", "user_home_city": "南京"})
            self.assertEqual(grouped_cfg["visual"]["ui_theme"], "night")
            self.assertEqual(grouped_cfg["basic"]["user_home_city"], "南京")
            self.assertNotIn("ui_theme", grouped_cfg)
            self.assertEqual(grouped_cfg.save_count, 1)

    def test_readme_notices_and_github_templates_ready_for_marketplace(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("default_world_template", readme)
        self.assertIn("default_preset", readme)
        for tool_name in ("map_observe", "map_room_studio", "map_world_edit"):
            self.assertIn(tool_name, readme)

        notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("GeoNames", notices)
        self.assertIn("CC-BY-4.0", notices)
        self.assertIn("Natural Earth", notices)
        self.assertIn("CC0", notices)

        ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("pytest", ci_yml)
        self.assertIn("node --test", ci_yml)
        self.assertTrue((REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").is_file())
        self.assertTrue((REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.yml").is_file())
        self.assertTrue((REPO_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").is_file())
        self.assertTrue((REPO_ROOT / ".gitattributes").is_file())


if __name__ == "__main__":
    unittest.main()
