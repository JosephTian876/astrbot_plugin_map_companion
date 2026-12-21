# 🗺️ 陪伴地图 · 通用世界引擎 (`astrbot_plugin_map_companion`)

> **让任意 AI 伙伴真真实实活在一个有距离、有天气、有光阴、有小家的世界里。**
>
> [![Version](https://img.shields.io/badge/version-1.2.0-c67a52.svg)](RELEASE_NOTES.md)
> [![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-4f7c66.svg)](LICENSE)
> [![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.24.2%20%7C%204.29%20%7C%204.30%2B-5b6e8a.svg)](https://github.com/AstrBotDevs/AstrBot)
> [![Zero Hard Deps](https://img.shields.io/badge/Ecosystem-Tier--0%20%2B%20CEP%20v2-8a6b4f.svg)](#生态联动tier-0-原版兼容--cep-v2-纯选装热插拔)

面向 AstrBot 官方插件市场打造的 **100% 角色中立、跨平台通用空间陪伴插件（`v1.2.0` 正式版）**——内置 **3 档渐进式渲染**（完整 3D 地球 / 轻量 2D 平面 / 零负载纯文字陪伴）、**极速冷启动分包（`<= 57 KB gz`）**、**绘本建筑风 2D 温馨室内平面图**、**7 套零成本通用世界模板**、**6 套纸感暖调与夜间主题**、**3 个高内聚域对话工具（较旧 16 工具直降 ~78% 工具 Token）**、**全域「点哪聊哪」与场景灯箱**、**实时出行 ETA 进度弧 HUD**、**纸感 3D 翻面时光明信片**、**晴雨天光共鸣带**，以及 **开箱兼容原版陪伴插件的 Tier-0 只读快照桥接 + CEP v2 纯选装零侵入热插拔联动**。

---

## ⚡ 30 秒萌新极速上手

1. **安装插件**：
   - 在 AstrBot 管理后台「插件市场」搜索 **`astrbot_plugin_map_companion`** 或通过仓库地址一键安装：`https://github.com/JosephTian876/astrbot_plugin_map_companion`；
   - 或手动将本仓库克隆/解压至 `AstrBot/data/plugins/astrbot_plugin_map_companion`（兼容原版 AstrBot **`4.30+`** 与 **`4.29`**，最低支持 `>=4.24.2`）。
2. **零配置开箱即用**：无需填写任何 API Key、无需安装其他依赖插件（`requirements.txt` 仅需 `aiohttp` + `Pillow` + `pyyaml`），重载插件即可运行。
3. **打开地图**：
   - 在 AstrBot 控制台左侧栏点击 **「陪伴地图」** 直接进入；
   - 或在私聊发送 **`/地图`**（或 `/map`）获取带 **5 分钟一次性鉴权码（`?code=`）** 的安全入口链接（群聊与非主人私聊自动脱敏，绝不泄露链接与凭证）。

### 萌新只需看这 3 项（配置页已按 7 大中文分组折叠，快速开始仅 6 项，其余保持默认即可！）

| 配置项（位于「🚀 快速开始」） | 默认值 | 什么时候需要改？ |
| :--- | :--- | :--- |
| **`default_preset`**（开箱默认世界模板） | `modern_apartment`（现代暖光公寓） | 想换成江南古风雅院、都市复式 Loft、海滨小屋、奇幻星象塔楼或移动陆行舰时，也可在网页右上角「🛠️ 世界工坊」随时一键切换。 |
| **`render_tier`**（客户端渲染档位） | `auto`（自动匹配硬件） | 低配机/纯文字党选 **`text`**（不加载地图引擎、不启独立服务、零显存占用）；想要完整 3D 地球选 **`full`**；省电选 **`flat`**。 |
| **`user_home_city`**（你所在的城市） | 留空（零配置可用） | 想体验「跨城距离弧线 / 两城天气与时差共鸣」时填入城市名即可；未配置时地图绝不虚构默认坐标，配合手机端实时定位后自动接管。 |

> 💡 **小贴士**：`render_tier = text`（纯文字档位）会自动跳过 `maplibre-gl.js` 解析、关闭独立 Web 端口并精简对话工具，非常适合小上下文模型或纯文字陪伴用户。

---

## ✨ 核心亮点

### 1. 三档渐进式渲染引擎（从 3D 地球到零负载纯文字）
| 档位 | 适用场景 | 能力与性能特性 |
| :--- | :--- | :--- |
| **🌍 `full`（完整 3D 地球）** | 桌面端 / 主流手机 | 本地打包 MapLibre GL v5（0 外链 CDN）、3D 地球与地形建筑、国内高德直连地标/逆地理与真实拖拽校准、按需航线与街道路网通勤动画、实时光照与天气氛围。 |
| **🗺️ `flat`（轻量 2D 平面）** | 核显笔记本 / 省电优先 | 2D 平面地图与绘本建筑室内图，流畅丝滑且大幅降低 GPU 功耗。 |
| **📜 `text`（纯文字陪伴模式）** | 低配设备 / 纯文字党 | 启动时 **0 字节加载 `maplibre-gl.js`**，优雅呈现双城天气、当地时刻、实时通勤进度与房间状态卡片，并可一键切回地图。 |

### 2. 7 套零成本开箱世界模板（100% 角色中立 `WorldPack v2`）
所有模板均为纯数据驱动，绝无硬编码私人角色或故事；支持 `.json` / `.worldpack.zip` 一键导入导出，也支持根据当前人设一次性生成专属世界并永久落盘复用：
1. 🏠 **`modern_apartment` · 现代暖光公寓（默认）**：暖光客厅 / 采光书房 / 安静卧室 / 观景阳台 / 餐厨玄关 + 海滨都市。
2. 🏙️ **`urban_loft` · 都市复式 Loft**：挑高客厅 / 创意工作室 / 阁楼卧房 / 咖啡吧台 / 屋顶露台 + 天际线街区。
3. 🎋 **`jiangnan_courtyard` · 江南古风雅院**：正堂 / 书斋 / 卧房 / 临水茶室 / 竹影庭院 + 烟雨古镇。
4. 🎓 **`campus_town` · 青春校园与街区**：阳光寝室 / 学习角 / 阳台 / 走廊 + 穹顶图书馆 / 操场 / 银杏咖啡街。
5. 🌊 **`coastal_cottage` · 海滨度假小屋**：观海客厅 / 音乐画室 / 卧房 / 观海露台 + 白色灯塔 / 海湾栈桥。
6. ✨ **`fantasy_tower` · 奇幻星象塔楼**：穹顶观测台 / 古籍书库 / 炼金工坊 / 起居室 / 空中花园 + 云端浮岛群。
7. 🚢 **`mobile_ark` · 移动陆行舰 · 大陆巡航**：舰桥主控室 / 观星舱 / 休息舱 / 机修工坊 / 露天甲板 + 巡航大世界。

### 3. 绘本建筑风 2D 温馨室内平面 & 混合 AI 精绘底图工作室
- **绘本建筑平面图**：静态建筑墙体/90° 门弧层与动态角色漫步层解耦分离，支持多楼层编辑、拖拽/旋转/撤销/重做与 16+ 家具建筑图元、连续窗光与窗外雨雪粒子。
- **3 种底图模式自由切换**：矢量建筑手绘（0 费用） / **✨ AI 精绘底图工作室**（参考图生图 + 画布涂抹局部蒙版羽化改图 + 8 版本一键回退） / **🖼️ 自传底图**（魔数校验 + 无论是否安装 Pillow 均自动剥离 JPEG/PNG EXIF 隐私元数据）+ 拖拽锚点校准。

### 4. 6 套纸感暖调与夜间主题（全量 WCAG AA · 0 硬编码色值）
严格遵循 **纸感暖调 + 宋体标题 + 四轴外观令牌（圆角/密度/字阶/动效）** 设计语言，支持与陪伴小屋及 Android 客户端外观无缝同步：
- `dawn`（无印纸感暖调） · `courtyard`（庭院青绿） · `dusk`（暮色琥珀） · `walnut`（胡桃木书房） · `night`（星夜蓝图） · `contrast`（高对比无障碍）。

### 5. 全域「点哪聊哪」、移动端场景灯箱、实时出行 ETA HUD & 拓展包中心
- **全域「点哪聊哪」**：点击任意地标、360° 街景朝向或回忆胶囊即可轻声随聊；默认 **模式 A**（地图内以角色真实人设回应，不刷私聊消息），可一键切至 **模式 B** 同步至私聊；群聊自动脱敏。
- **移动端灯箱与 Android WebView 双向桥接**：内置完整 `CompanionAndroidChannel` / `CompanionAndroidBridge` 双向钩子（实时推送、渲染模式切换、会话重连、一键返回陪伴小屋与原图保存）。
- **实时出行 ETA 进度弧 HUD & 时光明信片 & 晴雨天光共鸣带**：自动融合实时导航 ETA 与 Wi-Fi 锚点静置省电；按需冲印 3D 翻面纸感明信片与双城天光共鸣丝带。
- **离线拓展包中心（`packs-v1.0.0`）**：支持一键下载或离线拖入 `.zip` 安装高清地球地形包（Natural Earth CC0）与离线双语地名路网包（GeoNames CC-BY-4.0），全量强制 SHA-256 校验、SSRF 防护与流式大包上传。

### 6. 3 个高内聚域对话工具 & `world-architect` Skill（Token 直降 ~78%）
内置 [`skills/world-architect/SKILL.md`](skills/world-architect/SKILL.md)，将原 16 个零散工具收敛为 **3 个确定性高内聚域工具**，在保留 100% 全部能力的同时将每轮工具 Schema 开销直降 **~78%** 并锁定 KV-Cache 前缀稳定性（群聊仅开放只读的 `map_observe`）：

| 工具名 | 权限范围 | 核心动作与能力 |
| :--- | :--- | :--- |
| **`map_observe`** | 私聊 / 群聊（自动脱敏） | `look`（环顾房间/地图含可选实时 JPEG 画面）、`check`（周边地标/路线/天气）、`itinerary`（当前与待执行行程）、`memories`、`album`。 |
| **`map_room_studio`** | 仅主人私聊 | `move`（真实通勤或步入房间）、`plan_itinerary`（多站日程）、`cobuild`（原子房间共创）、`edit_indoor`（多楼层与软装改造）、`design_floorplan`（整体户型设计）、`cocreate_draft`（L1-L3 共创提案与时光机回滚）、`generate_scene_art`（绘制此刻场景插画）。 |
| **`map_world_edit`** | 仅主人私聊 | `create_world`（自然语言新建世界）、`apply_template`（切换 7 套模板）、`add_landmark`、`manage_place_or_route`（编辑/删除地标与路线）、`manage_wishlist`（共同愿望清单）、`pin_memory`（封存回忆胶囊/照片钉）、`generate_illustrated_map`（AI 精绘底图）。 |

---

## 🔌 生态联动（Tier-0 原版兼容 + CEP v2 纯选装热插拔）

陪伴地图坚持 **「独立可满血，原版即联动，CEP v2 更深度，卸载零残留」**：

| 联动层级 | 适用环境 | 开箱体验 |
| :--- | :--- | :--- |
| **Standalone（独立运行）** | 仅安装陪伴地图 | 100% 完整功能：3D 地球、室内平面、3 域工具、自主行程、本地空间回忆与临时尾注上下文注入。 |
| **Tier-0 只读快照桥接** | **原版上游 `astrbot_plugin_private_companion`** | 无需任何魔改即可自动探测并只读同步角色名称、人设档案、实时心情、睡眠与日程；地图继续使用 KV-Cache 友好的临时尾注注入空间在场感。 |
| **CEP v1 / CEP v2 深度联动** | 支持 CEP 微内核的 `private_companion` | 自动启用 `companion.external-state.v1`（声明式位置槽位 + `exclude_actions: ["image.edit", "cosplay"]` 防生图串场）、`companion.external-proactive.v1`（统一门控主动留影信号）、6 类事件订阅（含 `room.state_synced`）、`/map/*` 移动网关反代、人设轻语与小屋 3D 地球仪入口卡片。 |
| **记忆伴侣联动** | `astrbot_plugin_memory_companion` | 空间记忆与愿望清单自动写入 `metadata.geo_*`，不污染原有标签体系；未安装时无缝回退本地 SQLite 记忆胶囊。 |

---

## 🔒 隐私安全与网络访问透明声明

私密地点回忆、随聊记录、照片钉、旅行相册和绘图任务按已验证的会话、账号、角色与世界分别保存。独立预览使用自己的本地范围。切换身份后看不到另一窗口的记录。

首次升级有旧记录的数据库时，插件先在数据目录保存一份 `*.pre_owners.bak` 快照。旧私密记录仍在原库中，无法确认归属的内容暂停自动显示。窗口归属和快照都属于私密数据，请勿随世界模板分享。遇到升级异常先停写并保留现有数据库、日志副本和快照，在单独目录核实后恢复。

本插件坚持 **隐私最小化、默认关闭公网暴露、默认拒绝陌生人越权** 原则：

1. **私聊身份校验与一次性鉴权码**：
   - `/地图` 链接下发、修改子命令与共创提案交互严格校验主人/管理员身份（`is_admin()`、`owner_user_ids` 或已绑定陪伴主人），陌生人私聊与群聊仅可见脱敏概览；
   - 独立网页链接采用 **5 分钟单次有效 `?code=` 引导码**，首次访问即通过 `302` 清除 URL 参数并签发 `HttpOnly; SameSite=Strict` 会话 Cookie，重放即返回 `401`。
2. **群聊隐私铁壁与脱敏**：
   - 群聊模式下前后端双重剥离用户家坐标/城市、代理设置、自定义生图地址、高德密钥、控制台地址、公网隧道、手机实时定位与私密回忆，且自动隐藏写操作工具；
   - Wi-Fi 锚点仅保留语义类别（如 `home`/`work`），**绝不记录或透传原始 SSID / BSSID / MAC 地址**；
   - 上传底图与照片均校验文件头魔数、拦截 SVG/脚本并剥离 EXIF 元数据（内置纯 Python JPEG/PNG 剥离回退，无 Pillow 时同样安全）。
3. **供应链安全与本地网络安全**：
   - 在线拓展包强制 SHA-256 校验、跳转链 SSRF 防护与实际解压字节防炸弹上限；自定义生图 URL 实施 SSRF 校验且更换地址自动清空旧 API Key；
   - 独立 Web 服务默认 **仅监听 `127.0.0.1:18768`**，临时公网隧道 `enable_quick_tunnel` 与外部 `/mcp` 接口均默认关闭；本地离线包目录挂载严格限定本机回环访问。
4. **外部开源地理服务透明清单**：
   - 所有在线地图、气象（Open-Meteo）、路网（OSRM/Valhalla/BRouter）、街景（Panoramax/KartaView）与百科数据均经域名白名单访问；商业受限底图（Esri / Google）严守条款零磁盘缓存，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

## 🛠️ 本地独立预览与开发测试

### 独立预览（无需启动 AstrBot）
```bash
python main.py --host 127.0.0.1 --port 18768
```

独立预览优先使用 `--data-dir` 指定的目录，其次读取 `MAP_COMPANION_DATA_DIR`，默认写入用户主目录下的 `.map-companion`。若旧版在插件的 `data/` 中保存过世界，请先停止服务并备份整个目录，将副本放在插件目录以外，再用 `--data-dir` 指向副本。确认世界、相册和室内布局都可读取后，仍请保留原件。AstrBot 下沿用宿主管理的插件数据目录。

### 分享模板和备份私人物品

网页导出的 JSON 和 ZIP 用于分享地图结构。默认会隐藏名称、地理坐标和角色资料，跳过行程、记忆、相册和自定义底图。若选择了名称或底图，请先核对预览。共创蓝图默认只保留主题和氛围。

需要保留所有角色与历史时，请先停用地图插件或关闭独立服务，在插件目录中运行以下命令。示例里的路径请替换为自己的独立数据目录、受保护的备份位置和一个尚不存在的还原目录。

```bash
python -m core.private_backup create ../map-data ../map-private.zip
python -m core.private_backup verify ../map-private.zip
python -m core.private_backup restore ../map-private.zip ../map-restored
```

私人备份含世界数据库、插件设置、相册、手记、室内装修和数据目录内的离线包，可能含精确位置与服务凭据，请勿外发。缓存、临时登录令牌和外部挂载的文件不在备份中。请另存主程序配置和外部文件。还原时会逐文件核对 SHA-256，并检查数据库完整性。请只还原自己信任的备份，在新目录核对世界和媒体后再切换，保留原目录。

### 运行全套自动化测试
```bash
# 1. Python 后端全套单测（支持 pytest-xdist 并行）
pytest -n auto -q

# 2. 前端语法、主题 WCAG AA 对比度、首屏体积与移动端/3D/Android 桥接校验
node --test tests/*.mjs
```

---

## 📄 开源协议与第三方致谢

- 本插件代码采用 **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)** 开源发布。
- 开源仓库地址：[https://github.com/JosephTian876/astrbot_plugin_map_companion](https://github.com/JosephTian876/astrbot_plugin_map_companion)
- 内置开源组件（MapLibre GL JS、Pannellum、Natural Earth CC0、GeoNames CC-BY-4.0 等）及数据来源声明详见 **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**。
- 版本更新说明详见 **[RELEASE_NOTES.md](RELEASE_NOTES.md)**。
