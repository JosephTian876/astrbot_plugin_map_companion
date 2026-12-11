## 变更摘要 / Summary

请简述本次 PR 解决的问题或新增的功能，并在下方关联对应 Issue（如 `Fixes #123`）。

- Fixes #

## 变更类型 / Type of Change

- [ ] Bug 修复（Bug fix）
- [ ] 新功能 / 体验优化（Feature / Enhancement）
- [ ] 安全加固或性能优化（Security / Performance）
- [ ] 文档、配置或测试完善（Docs / Tests / Chore）

## 自检清单 / Checklist

- [ ] 代码与配置 100% 面向所有 AstrBot 通用用户（无个人硬编码、无密钥或私密路径泄漏）
- [ ] 遵守 AGPL-3.0 与第三方开源协议要求（如引入第三方数据或素材已更新 `THIRD_PARTY_NOTICES.md`）
- [ ] 后端测试通过：`pytest -p pytest_asyncio -n auto -q`
- [ ] 前端测试与语法校验通过：`node --test tests/*.mjs`
- [ ] 修改 `_conf_schema.json` 时已同步检查默认值、分组兼容与中文描述易懂性
