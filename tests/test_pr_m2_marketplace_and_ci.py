"""PR-M2 Marketplace Manifest, Official Category & CI Three-Way Version Parity Guard Tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import bridges.mcp_http as mcp_http
import main as plugin_main
from core.proxy_config import DEFAULT_USER_AGENT, WIKIMEDIA_USER_AGENT

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

# Official AstrBot v4.30+ Marketplace recommended category IDs
# (source: AstrBot core docs/zh/dev/star/plugin-new.md & docs/zh/dev/plugin-market/2026-11-25.md)
OFFICIAL_MARKET_CATEGORIES = frozenset(
    {
        "utility",
        "ai_context",
        "entertainment",
        "game",
        "media",
        "productivity",
        "integration",
        "platform_adapter",
        "provider_adapter",
        "other",
    }
)


def _extract_ci_manifest_script() -> str:
    ci_text = (PLUGIN_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    m = re.search(
        r"Validate marketplace manifest & schema parity.*?python - <<'PY'\r?\n(.*?)\r?\n\s*PY\b",
        ci_text,
        re.DOTALL,
    )
    assert m is not None, "Could not locate Validate marketplace manifest & schema parity script in ci.yml"
    return textwrap.dedent(m.group(1))


def _stage_merged_fixture(dst: Path, *, fe_version: str) -> None:
    """Create a lightweight mirror of the repository with controlled frontend asset version."""
    for rel in (
        "metadata.yaml",
        "pyproject.toml",
        "main.py",
        "README.md",
        "THIRD_PARTY_NOTICES.md",
        "_conf_schema.json",
        "bridges/mcp_http.py",
        "core/proxy_config.py",
    ):
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PLUGIN_ROOT / rel, target)

    fe_dir = dst / "pages" / "陪伴地图"
    (fe_dir / "js").mkdir(parents=True, exist_ok=True)
    (fe_dir / "vendor").mkdir(parents=True, exist_ok=True)
    (fe_dir / "index.html").write_text(
        f'<meta name="mc-asset-version" content="{fe_version}" />\n'
        f'<link rel="stylesheet" href="./styles/tokens.css?v={fe_version}" />\n'
        f'<script type="module" src="./js/app.js?v={fe_version}"></script>\n',
        encoding="utf-8",
    )
    (fe_dir / "js" / "app.js").write_text(
        f'import {{ boot }} from "./boot.js?v={fe_version}";\n',
        encoding="utf-8",
    )
    # Vendor assets should be ignored by the version parity scanner
    (fe_dir / "vendor" / "thirdparty.js").write_text('const u = "https://example.com/lib.js?v=9.9.9";\n', encoding="utf-8")


def _run_ci_script(script: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
    )


def test_metadata_v111_official_category_and_backend_version_parity() -> None:
    meta_text = (PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8")
    pyproj = tomllib.loads((PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    readme_text = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    release_notes = (PLUGIN_ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")

    m_ver = re.search(r'^version:\s*"?([^"\s]+)"?', meta_text, re.MULTILINE)
    m_cat = re.search(r'^category:\s*"?([^"\r\n#]+)"?', meta_text, re.MULTILINE)
    assert m_ver is not None and m_cat is not None

    ver = m_ver.group(1)
    cat = m_cat.group(1).strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", ver) and tuple(int(x) for x in ver.split(".")) >= (1, 1, 1)
    assert cat == "ai_context"
    assert cat in OFFICIAL_MARKET_CATEGORIES

    assert pyproj["project"]["version"] == ver
    assert plugin_main.PLUGIN_VERSION == ver
    assert mcp_http.MCP_SERVER_VERSION == ver
    assert f"AstrBot-MapCompanion/{ver}" in DEFAULT_USER_AGENT
    assert f"AstrBotMapCompanion/{ver}" in WIKIMEDIA_USER_AGENT
    assert f"v{ver}" in readme_text
    assert f"## v{ver}" in release_notes


def test_ci_manifest_guard_passes_when_merged_and_blocks_drift(tmp_path: Path) -> None:
    script = _extract_ci_manifest_script()

    # 1. Merged map-be + map-fe (all aligned to current release version) -> 100% green!
    cur_ver = plugin_main.PLUGIN_VERSION
    ok_dir = tmp_path / "merged_ok"
    _stage_merged_fixture(ok_dir, fe_version=cur_ver)
    res_ok = _run_ci_script(script, ok_dir)
    assert res_ok.returncode == 0, f"CI guard failed on valid merged fixture:\n{res_ok.stderr}\n{res_ok.stdout}"
    assert f"Marketplace manifest OK: v{cur_ver}" in res_ok.stdout
    assert "category=ai_context" in res_ok.stdout

    # 2. Frontend ?v= drift (1.1.0 vs current) -> blocked!
    fe_drift = tmp_path / "fe_drift"
    _stage_merged_fixture(fe_drift, fe_version=cur_ver)
    (fe_drift / "pages" / "陪伴地图" / "js" / "app.js").write_text(
        'import { boot } from "./boot.js?v=1.1.0";\n',
        encoding="utf-8",
    )
    res_fe = _run_ci_script(script, fe_drift)
    assert res_fe.returncode != 0
    assert "Frontend ?v= version mismatch" in res_fe.stderr

    # 3. MCP_SERVER_VERSION drift -> blocked!
    mcp_drift = tmp_path / "mcp_drift"
    _stage_merged_fixture(mcp_drift, fe_version=cur_ver)
    mcp_path = mcp_drift / "bridges" / "mcp_http.py"
    mcp_path.write_text(
        mcp_path.read_text(encoding="utf-8").replace(f'MCP_SERVER_VERSION = "{cur_ver}"', 'MCP_SERVER_VERSION = "1.1.0-m3"'),
        encoding="utf-8",
    )
    res_mcp = _run_ci_script(script, mcp_drift)
    assert res_mcp.returncode != 0
    assert "Version mismatch" in res_mcp.stderr

    # 4. Non-standard marketplace category -> blocked!
    cat_drift = tmp_path / "cat_drift"
    _stage_merged_fixture(cat_drift, fe_version="1.1.1")
    meta_path = cat_drift / "metadata.yaml"
    meta_path.write_text(
        meta_path.read_text(encoding="utf-8").replace("category: ai_context", "category: 陪伴"),
        encoding="utf-8",
    )
    res_cat = _run_ci_script(script, cat_drift)
    assert res_cat.returncode != 0
    assert "Non-standard marketplace category" in res_cat.stderr

    # 5. Real repository root (including content-hashed dist/bundle-manifest.json & index.html) -> 100% green!
    res_repo = _run_ci_script(script, PLUGIN_ROOT)
    assert res_repo.returncode == 0, f"CI guard failed on real repo:\n{res_repo.stderr}\n{res_repo.stdout}"
    assert f"Marketplace manifest OK: v{cur_ver}" in res_repo.stdout
