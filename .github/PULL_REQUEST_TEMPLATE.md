感谢贡献！本仓库采用 [AGPL-3.0](https://github.com/JosephTian876/astrbot_plugin_map_companion/blob/main/LICENSE)，提交 PR 即表示同意按该协议共享你的改动。常用命令与仓库约定可参考 [AGENTS.md](https://github.com/JosephTian876/astrbot_plugin_map_companion/blob/main/AGENTS.md)。

## 改动说明

<!-- 简述解决了什么问题或新增了什么功能，如有相关 Issue 可写 Fixes #123。 -->

## 验证情况

- [ ] `git diff --check` 与 `python scripts/check_tracked_privacy.py`
- [ ] 后端测试：`pytest -p pytest_asyncio -n auto -q`
- [ ] 前端测试：`node --test --test-concurrency=4 tests/*.mjs`
- [ ] 前端源码如有改动，已同步构建 `pages/陪伴地图/dist/` 并保持 `?v=` 与 `bundle-manifest.json` 一致

## 隐私与兼容（可选）

- 是否涉及 `_conf_schema.json` / SQLite / CEP 兼容变化：
- 确认无密钥、Token、本机路径或家庭精确坐标；如引入第三方素材/数据已同步 `THIRD_PARTY_NOTICES.md`。
