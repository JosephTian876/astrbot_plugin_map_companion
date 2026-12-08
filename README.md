# 🗺️ 陪伴地图 · 通用世界引擎 (`astrbot_plugin_map_companion`)

> **让任意 AI 伙伴真真实实活在一个有距离、有天气、有光阴、有小家的世界里。**
>
> [![Version](https://img.shields.io/badge/version-1.0.0--beta.3-c67a52.svg)](RELEASE_NOTES.md)
> [![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-4f7c66.svg)](LICENSE)
> [![AstrBot](https://img.shields.io/badge/AstrBot-%3E%3D4.24.2%20%7C%204.29%20%7C%204.30%2B-5b6e8a.svg)](https://github.com/AstrBotDevs/AstrBot)
> [![Zero Hard Deps](https://img.shields.io/badge/CEP%20v1-纯选装零侵入-8a6b4f.svg)](#cep-v1-纯选装零侵入生态联动)

面向 AstrBot 生态打造的 **100% 角色中立、跨平台通用空间陪伴插件（`v1.0.0-beta.3` 公开测试版）**——内置 **3 档渐进式渲染**（完整 3D 地球 / 轻量 2D 平面 / 零负载纯文字陪伴）、**绘本建筑风 2D 温馨室内平面图**、**7 套零成本通用世界模板**、**6 套纸感暖调与夜间主题**、**15 个聊天建世界与互动工具**、**全域「点哪聊哪」与场景灯箱**、**实时出行 ETA 进度弧 HUD**、**纸感 3D 翻面时光明信片**、**晴雨天光共鸣带**，以及 **CEP v1 纯选装零侵入热插拔联动**。

---

## ⚡ 30 秒萌新极速上手

1. **安装插件**：
   - 在 AstrBot 管理后台「插件市场」通过仓库地址一键安装：`https://github.com/JosephTian876/astrbot_plugin_map_companion`；
   - 或手动将本仓库克隆/解压至 `AstrBot/data/plugins/astrbot_plugin_map_companion`（兼容原版 AstrBot **`4.30+`** 与 **`4.29`**，最低支持 `>=4.24.2`）。
2. **零配置开箱即用**：无需填写任何 API Key、无需安装其他依赖插件（`requirements.txt` 仅需 `aiohttp` + `pyyaml`），重载插件即可运行。
3. **打开地图**：
   - 在 AstrBot 控制台左侧栏点击 **「陪伴地图」** 直接进入；
   - 或在任意私聊/群聊发送 **`/地图`**（或 `/map`）查看此刻位置、天气、时间与本地独立入口链接。

### 萌新只需看这 3 项（其余 35 项保持默认即可！）

| 配置项 | 默认值 | 什么时候需要改？ |
| :--- | :--- | :--- |
| **`default_world_template`**（默认世界模板） | `modern_apartment`（现代暖光公寓） | 想换成江南古风雅院、都市复式 Loft、海滨小屋、奇幻星象塔楼或移动陆行舰时，也可在网页右上角「🛠️ 世界工坊」随时一键切换。 |
| **`render_tier`**（渲染档位） | `auto`（自动匹配硬件） | 低配机/纯文字党选 **`text`**（不加载地图引擎、不启独立服务、零显存占用）；想要完整 3D 地球选 **`full`**；省电选 **`flat`**。 |
| **`user_home_city`**（你的常驻城市） | 留空（零配置可用） | 想体验「跨城距离弧线 / 两城天气与时差共鸣」时填入城市名即可；若配合手机端实时定位则自动接管。 |

> 💡 **小贴士**：`render_tier = text`（纯文字档位）会自动跳过 `maplibre-gl.js` 解析、关闭独立 Web 端口并精简重型渲染开销，非常适合小上下文模型或纯文字陪伴用户。

---

## ✨ 核心亮点

### 1. 三档渐进式渲染引擎（从 3D 地球到零负载纯文字）
| 档位 | 适用场景 | 能力与性能特性 |
| :--- | :--- | :--- |
| **🌍 `full`（完整 3D 地球）** | 桌面端 / 主流手机 | 本地打包 MapLibre GL v5（0 外链 CDN）、3D 地球与地形建筑、按需航线与真实街道路网通勤动画、实时光照与天气氛围。 |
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
- **绘本建筑平面图**：静态建筑墙体/90° 门弧层与动态角色漫步层解耦分离，内置 16+ 家具建筑图元、随太阳高度角变化的连续窗光与窗外雨雪粒子、单行清爽顶栏。
- **3 种底图模式自由切换**：矢量建筑手绘（0 费用） / **✨ AI 精绘底图工作室**（参考图生图 + 画布涂抹局部蒙版羽化改图 + 8 版本一键回退） / **🖼️ 自传底图**（自动魔数校验与 EXIF 剥离）+ 拖拽锚点校准。

### 4. 6 套纸感暖调与夜间主题（全量 WCAG AA · 0 硬编码色值）
严格遵循 **纸感暖调 + 宋体标题 + 三阶同心圆角** 设计语言，支持浅/深色自动切换与 6 套完整令牌主题：
- `dawn`（无印纸感暖调） · `courtyard`（庭院青绿） · `dusk`（暮色琥珀） · `walnut`（胡桃木书房） · `night`（星夜蓝图） · `contrast`（高对比无障碍）。

### 5. 全域「点哪聊哪」、移动端场景灯箱 & 实时出行 ETA HUD
- **全域「点哪聊哪」**：点击任意地标、360° 街景朝向或回忆胶囊即可轻声随聊；默认 **模式 A**（地图内以角色真实人设回应并记入记忆，不刷私聊消息），可一键切至 **模式 B** 同步至私聊；群聊自动脱敏。
- **移动端灯箱与原生原图保存**：全屏赏图支持双指/滚轮缩放与拖拽，移动端采用「顶栏单行省略号 + 独立 40×40px 关闭钮 + 底部居中毛玻璃操作胶囊」排版，点击「⬇️ 下载原图」优先调用 `CompanionAndroidBridge.downloadImage` 直存相册，浏览器端优雅回退 `<a download>`。
- **实时出行 ETA 进度弧 HUD & 统一交通图标**：自动融合高德/滴滴实时导航 ETA 与 Wi-Fi 锚点静置省电（居家/公司不误判在途），移动端自动避让右侧竖排浮控轨（零遮挡），全仓统一步行/骑行/驾车/打车/公交/轨交/列车/航班/轮渡图标，同频时区模式清晰标注 `· 同频`。
- **💌 纸感 3D 翻面「时光明信片」 & 🌅 「晴雨天光共鸣带」（均 0 首屏负担 / 0 额外 Token）**：
  - **时光明信片**：在旅途手账中纯前端按需冲印纸感明信片——正面呈现场景画作或手绘微缩路径弧线 + 主题自适应双色地理邮戳 + 宋体抵达心声，丝滑 3D 翻面查看两城气温对照与双人头像联名邮票，一键直存相册；
  - **晴雨天光共鸣带**：在纯文字与双城视图呈现 `52px` 高三阶圆角双城实时天光渐变丝带，当触发「两城同雨 / 同赏日落 / 温差 >= 12°C / 刚落地报平安」时浮现呼吸暖光小徽章，轻点直接带天光上下文唤起「点哪聊哪」轻语！

### 6. 15 个内置 AstrBot 对话工具 & `world-architect` Skill
内置 [`skills/world-architect/SKILL.md`](skills/world-architect/SKILL.md) 并在对话中提供 **15 个开箱即用工具**（全部可在网页「🧩 内置技能指南」或配置 `disabled_llm_tools` 逐项开关，群聊自动门控重型/私密工具）：

| 类别 | 工具名 | 功能说明 |
| :--- | :--- | :--- |
| **空间视野与查询** | `map_look_around`、`map_check_world` | 环顾当前房间/地标/天气/周边状态，查询世界与地点详情。 |
| **出行与日程** | `map_move_to_place`、`map_plan_itinerary` | 立即步行/骑行/乘车/乘机前往某地，或规划当日多站自主行程。 |
| **世界与室内共建** | `map_create_world`、`map_apply_world_template`、`map_design_floorplan`、`map_edit_indoor_layout`、`map_cobuild_room`、`map_add_landmark`、`map_manage_place_or_route` | 对话中新建世界、切模板、设计户型、添置家具/小惊喜、管理地标与路线。 |
| **画作、回忆与心愿** | `map_generate_scene_art`、`map_generate_illustrated_map`、`map_pin_memory`、`map_manage_wishlist` | 绘制此刻场景画作或俯视手绘底图、封存空间回忆胶囊、维护共同心愿清单。 |

---

## 🔌 CEP v1 纯选装零侵入生态联动

陪伴地图遵循 **CEP v1（Companion Extension Protocol）** 纯选装微内核设计，做到 **「独立可满血，合体更惊艳，卸载零残留」**：

- **100% 独立运行**：不依赖任何其他插件即可完整启动、建世界、看 3D 地球、画室内平面、对话调工具。
- **可选联动「我会永远陪着你」(`astrbot_plugin_private_companion`)**：
  - 未安装地图时，主插件 **0 行地图代码执行、0 额外 Prompt Token、`system_hash` 100% 不变、0 报错**；
  - 装上地图后，无论启动先后顺序，自动通过 CEP v1 五大通用钩子热插拔接入：
    1. `ContextProviderRegistry`：按需提供精简空间上下文（`<= 120` Token）、视觉简报与旅途主动素材；
    2. `ExtensionEventBus`：订阅 `device.context_updated`（融合实时 ETA 与 Wi-Fi 锚点）、`moment.created`（手机此刻照片进程内零延迟自动钉图）、`role.state_changed`、`activity.interaction`、`media.generated`；
    3. `GatewayExtensionMount`：地图自带 `/map/*` 与 `/map/ws` 安全反代处理器挂载到移动网关，手机 App 通过 Adaptive Feature Gate 自动点亮地图入口；
    4. `companion_whisper()`：地图内部完成地标/街景/回忆上下文编排与群聊脱敏，直接调用主插件通用人设轻语（不绑死 `together` 扩展）；
    5. `UIExtensionCard`：在陪伴小屋动态注册入口卡片并支持 6 套主题同步。
  - 热停用或卸载地图时，`terminate()` 自动反注册全部 5 项钩子并关闭代理会话，主插件无需重启即无损回退。
- **可选联动「我会牢牢记住你」(`astrbot_plugin_memory_companion`)**：空间记忆严格写入 `metadata.geo_*`，绝不污染标签体系；未安装时自动使用本地 SQLite 空间记忆胶囊。

---

## 🔒 隐私安全与网络访问透明声明

本插件坚持 **隐私最小化、本地优先、透明可控** 原则：

1. **外部开源地理服务清单（均为公开只读数据，按需访问且本地缓存）**：
   - **天气与气象**：[Open-Meteo](https://open-meteo.com/)（仅传经纬度，无需 Key，30 分钟本地缓存）
   - **地图底图与矢量瓦片**：OpenStreetMap / OpenFreeMap / Esri World Imagery & Labels / AWS Open Terrarium DEM / NASA GIBS / EOX Sentinel-2（全量经严格域名白名单代理，**零 CARTO、零第三方 CDN 脚本**；前端 `MapLibre GL` 与 `Pannellum` 100% 本地静态打包）
   - **路网与街景百科**：FOSSGIS OSRM / Valhalla / BRouter（按需算路并缓存 30 天）、Panoramax / KartaView 开源街景、Wikipedia 公开词条
   - **商业底图零落盘承诺**：绝不缓存或转存商业受限瓦片数据，严格遵守各开源数据源许可协议（详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）
2. **定位、Wi-Fi 锚点与群聊隐私铁壁**：
   - 手机实时定位、公里数、电量/网络状态、私人照片与愿望清单 **严格限定私聊/主人视角**；进入群聊时前后端双重自动剥离，并自动禁用私密及重型建世界工具；
   - Wi-Fi 锚点仅保留语义类别（如 `home`/`work`），**绝不记录或透传原始 SSID / BSSID / MAC 地址**；
   - 用户上传的自定义底图与照片均做魔数校验、拒绝 SVG/脚本并自动剥离 EXIF 隐私信息。
3. **本地网络安全与零公网默认暴露**：
   - 独立 Web 服务默认 **仅监听 `127.0.0.1:18768`**，自动生成每安装独立的 256-bit 随机鉴权令牌（`.standalone_auth_token`，权限 `0600`）与 `HttpOnly; SameSite=Strict` 会话 Cookie，执行严格回环 CORS 白名单；
   - 临时公网隧道 **`enable_quick_tunnel` 默认关闭**，仅在用户主动显式开启时运行；
   - `/map/*` 网关反代内置多层目录穿越/编码绕过拦截与白名单校验，绝不透传宿主凭证。

---

## 🛠️ 本地独立预览与开发测试

### 零依赖独立预览（无需启动 AstrBot）
```bash
python main.py --host 127.0.0.1 --port 18768
```
启动日志会输出带随机访问令牌的本地 URL，浏览器直接打开即可完整体验（受限沙盒 iframe 亦完全兼容，零裸 `localStorage` 报错）。

### 运行全套自动化测试
```bash
# 1. Python 后端全套单测（含核心纯度、CEP v1 解耦与双矩阵验收）
pytest -q

# 2. 前端语法、主题 WCAG AA 对比度、首屏体积与移动端灯箱/HUD 校验
node --test tests/*.mjs

# 3. 无头 Chrome 移动端排版、骑行 HUD AABB 零碰撞与灯箱 E2E
node tests/test_mobile_webui_layout_e2e.cjs
```

---

## 📄 开源协议与第三方致谢

- 本插件代码采用 **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)** 开源发布。
- 开源仓库地址：[https://github.com/JosephTian876/astrbot_plugin_map_companion](https://github.com/JosephTian876/astrbot_plugin_map_companion)
- 内置打包的开源组件（MapLibre GL JS、Pannellum、Natural Earth 等）及数据来源声明详见 **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)**。
- 版本更新说明详见 **[RELEASE_NOTES.md](RELEASE_NOTES.md)**。
