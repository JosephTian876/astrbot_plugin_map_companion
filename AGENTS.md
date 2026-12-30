# AGENTS.md

面向协作者与编码助手的精简开发说明（`astrbot_plugin_map_companion`）。

## 常用验证命令

```bash
git diff --check
python scripts/check_tracked_privacy.py --selftest
python scripts/check_tracked_privacy.py
pytest -p pytest_asyncio -n auto -q
node --test --test-concurrency=4 tests/*.mjs
```

## 测试建议

- 优先复用现有测试；修 Bug 补 1 个精准回归用例，新功能补 1–3 个核心行为测试。
- 涉及独立服务鉴权、CEP 多用户隔离、密钥脱敏、XSS/沙箱或前端 bundle/vendor 完整性时按具体风险补齐测试；请勿写凑数 mock 或削弱既有断言。

## 仓库约定

- 只改本次任务相关文件，避免无关格式化或大改；不要提交 `*_SUMMARY.md`、`REPORT.md`、`*.sqlite3`、`*.db` 或非 `data/natural_earth_110m.json` 的运行数据。
- 严禁提交真实 API Key、Token、家庭精确坐标或本机绝对路径。
- 遵循 AGPL-3.0 与 `THIRD_PARTY_NOTICES.md` 署名；改动 `pages/陪伴地图/` 前端源码后请用 `node scripts/build_frontend_bundles.mjs` 同步构建 `dist/`；打包内 Python 零 `logging`，`git archive` 保持 `<= 16 MB`。
