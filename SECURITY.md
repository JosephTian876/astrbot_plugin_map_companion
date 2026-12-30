# Security Policy / 安全策略

## 支持的版本

当前仅对 `main` 分支及最新发布版本提供安全修复。

## 如何报告安全漏洞

如果你发现涉及独立 Web 服务鉴权、反代/CORS/PNA、室内共创沙箱（XSS/ZIP 炸弹）、高德/生图 API 密钥保护或用户位置隐私泄露的安全漏洞，请**不要**在公开 Issue 或 Pull Request 中直接披露细节。

请通过 GitHub Private Security Advisory 私密上报：

- https://github.com/JosephTian876/astrbot_plugin_map_companion/security/advisories/new

上报时请尽量提供复现步骤、影响范围与受影响版本号，切勿附带真实生产密钥或私人家庭坐标。

## 公开反馈脱敏提醒

在公开 Issue / PR 提交日志、配置文件或截图前，请务必移除或脱敏所有 API Key（高德/Google/生图）、安全密钥、独立服务 Token、私网 IP、本机路径与个人家庭精确坐标。
