# 陪伴地图 (`astrbot_plugin_map_companion`) 发布说明

## v1.3.2 — 陪伴生图路线独立偏好 × 深度联动情绪/外貌映射 × 移除过度防御 × 全主题 WCAG AA 零竖线与 44px 触控精修 × 商店全仓 0 违规合规

本维护版本基于 `v1.3.1`（AGPL-3.0）发布，聚焦 **陪伴主插件深度生态联动**、**移除私聊改房与中文在线绘景过度防御**、**全主题像素级 WCAG AA 对比度与 44px 移动端触控精修**，以及 **`cloud.astrbot.app` 官方插件市场全仓（含 `tests/`）零违规异步合规**，老用户无痛无缝升级。

---

### 1. 陪伴生图路线偏好（`companion_image_route`）× 深度生态联动补齐
- **独立生图路线选择器（`ai_art_models.companion_image_route`）**：默认 `""` 跟随陪伴主插件全局生图队列，同时支持在「设置 → 模型与绘景」及「此刻场景 → 自定义画面浮层」按需指定路线（如在线多模态或 NAI 标签模型）并实时展示生效路线状态胶囊；独立运行或对接旧版陪伴主插件时自动优雅隐藏/回退（若旧宿主拒绝 `preferred_route`，自动单次剥离字段重试），升级 100% 无痛；
- **情绪轴与外貌提示深度同步（`snapshot_mapper.py`）**：`_extract_mood()` 同步读取顶层 `mood`/`mood_axes` 并无缝回落 `role_state.mood_summary`，并稳定透出 `appearance_hint` 供绘景提示词复用；
- **CEP v2 异步外部状态租约与 SSE 实时事件补全**：修复 `cep_v2_adapter.py` 异步 `put_external_state` 完成后回写租约缓存与状态令牌；`sse-sync-client.js` 补齐 `step_fog_unlocked` 与 `legacy_claimed` 实时订阅并触发私密态面板增量刷新。

### 2. 移除过度防御：私聊显式授权改房与中文在线生图润色容错
- **私聊主人显式授权房间布置不再被硬拦截**：`main.py`（`map_room_studio` / `map_cobuild_room`）与 `indoor_cobuild.py` 仅在私聊窗口且严格传入布尔 `user_approved=True` 时放行直接落地并自动留存可一键回滚的 `layout_rev` 历史快照；群聊只读铁壁、破坏性整屋重构及自主无人指令提案确认机制保持 100% 完好；
- **中文原生在线生图润色容错**：`generation.py` / `providers.py` 精准区分原生支持中文的在线多模态生图路线与纯英文标签模型（NAI / SD WebUI / ComfyUI）——当润色辅助模型临时误拒、超时或不可用时，中文原生在线生图自动携带参考图直出中文画面需求（`direct_cjk_fallback`），不再卡死正常绘景。

### 3. 全主题 WCAG AA 对比度、零竖线纸感、44px 触控热区与 Android 植物主题同步
- **全主题零竖线（`courtyard` & `walnut`）**：彻底清除 `walnut` 胡桃木主题残余 `90deg` 竖线纹理（`--mc-paper-pattern: none`），实现全套主题温润纯粹的纸面层次；
- **8 套主题 144 组色彩组合 WCAG AA `>= 4.5:1` 数学实测全达标**：精修 `dawn` / `courtyard` / `dusk` / `night` / `walnut` / `contrast` / `botanical` / `botanical_dark` 全部正文与交互按钮对比度令牌（实测 `0` 项 `< 4.5:1`）；
- **移动端 8 处 `< 44px` 交互按钮全量升级至 `>= 44px` 触控热区**（`mobile-responsive.css`）；
- **无缝收纳 `botanical` / `botanical_dark` 嵌入式主题**：`theme-core.js` 与 `android-bridge-helpers.js` 完整注册植物系双主题（保留 6 套核心官方主题不变），彻底消除 Android WebView 同步主题时的回退闪烁。

### 4. `cloud.astrbot.app` 官方插件市场全仓 100% 合规与异步卫生加固
- **全仓 239 个 Python 文件（含 `tests/`）达成 `0` `logging` / `0` `print()` / `0` `__del__`**：清零 `tests/test_routine_semantics.py` 与 `tests/test_tile_cache_integrity.py` 中的 4 处调试 `print()`；
- **全面下放非测试 `async def` 内的同步文件/SQLite/大图读写辅助调用至 `asyncio.to_thread`**：覆盖场景与底图读写（`generation.py` / `backends.py` / `media_jobs.py`）、室内共创上下文解析（`indoor_cobuild.py`）、静态文件元信息探测（`handlers_core.py`）、代理上游解析（`gateway_mount.py`）与相册/收据写入，并在 `terminate()` 中纳入 `_hd_geo_prewarm_task` 取消收尾；
- **永久 AST 卫兵升级（`tests/test_async_event_loop_hygiene.py`）**：全仓扫描扩展至 `tests/` 并新增动态传递调用图守卫，自动拦截未来任意新增的未下放同步文件/SQLite 辅助调用。

### 5. CEP 陪伴授权新手直达修复 × 4 项核心同频对齐 × 独立生图密钥安全四态体验
- **修复「前往陪伴小屋调整授权」失效 Bug**：修正 `linkage-diagnostics.js` 中误从 `ecosystem-nav-helpers.js` 导入 `navigateToCottage` 导致的静默 `TypeError`，改为从 `ecosystem-bridge.js` 正常导入并透传深链参数（`section=action&focus=cep-auth&ext=astrbot_plugin_map_companion`，100% 向下兼容官方 `7.6.x` 陪伴小屋）；
- **核心同频对齐小屋「勾选推荐同频」4 项预设 + 兼容旧宿主 `afterglow.record`**：将 `DEFAULT_SYNC_CAPABILITIES` 对齐为 4 项核心能力（头像、日程天气主题、地图位置回写、室内房间同步），并将 `device_context.read` 与 `afterglow.record` 归类为可选能力——纯 QQ 用户勾选推荐同频即可亮起绿灯 **「已联动小屋」**，官方 `7.6.x` 宿主也不再出现无法消除的假黄灯提醒；
- **内置「30 秒开启陪伴授权」折叠引导与 README FAQ**：在联动诊断浮卡、首次欢迎卡与 `README.md` 均提供清晰 3 步指引，包含官方 `7.6.x`「行动」页无顶栏下拉框时的临时切换技巧与 `*` 通配路由说明；
- **独立生图 API Key 安全契约与四态表单交互**：后端脱敏返回 `custom_image_api_key_set` / `custom_image_api_key_hint`（如 `sk-••••xxxx`，群聊严格清零、绝不回传明文），新增服务端 `custom_image_api_key` 与 `amap_security_code` 留空保护、`Bearer ` 前缀自动清洗与显式 `clear_custom_image_api_key` 清除；前端彻底移除修改 URL 时逐字清空密钥输入框的破坏性逻辑，升级为四态胶囊（`未配置` / `✓ 已保存 · sk-••••xxxx` / `● 待保存新密钥` / `⚠ 保存后清除`）、本地草稿显隐眼开关与裸域名 `/v1` 温和提示。

---

## v1.3.1 — AstrBot Cloud 异步规范全量合规 × CEP v2 场景绘景与 `:6185` 外框画作持久自愈 × 局部设备同步防误吊销 × 防强缓存脑裂与全端 HUD 精修

本维护版本基于 `v1.3.0`（AGPL-3.0）发布，围绕 **AstrBot Cloud 插件审核异步与日志规范合规**、**CEP v2 场景画作生成与外框持久展示稳定性**、**手机端局部健康事件同步纠偏**、**静态入口防强缓存脑裂与懒加载自愈**，以及 **桌面与移动端 UI/视觉细节精修** 带来全面加固。

---

### 1. `cloud.astrbot.app` 异步事件循环与日志规范全量合规
- **消除热路径阻塞探测**：将 `GeoGateway`、快照服务（`state_snapshot`）与设备同步（`user_device_sync`）中的同步代理探测与字节范围读取全面下放至异步工作线程（`aget_engine_status` / `asyncio.to_thread`），确保事件循环零卡顿；
- **永久 AST 守卫测试（`tests/test_async_event_loop_hygiene.py`）**：全仓生产 Python 代码强制守卫 `0` 处标准库 `logging`、`0` 处 `print()`、`0` 处 `__del__` 终结器以及 `0` 处 `async def` 内未下放的阻塞 I/O，保障一次通过 AstrBot Cloud 插件市场审核；
- **CEP v2 扩展注册显式显示名**：向宿主注册扩展时显式传递 `display_name="陪伴地图"`（向下兼容旧版宿主签名）。

### 2. 设备定位防误吊销 × 健康步数与正在播放增量合并
- **根治 60ms 局部健康事件误吊销定位与同授权锁死**：修复手机端仅上报步数/媒体等局部事件时误触发定位撤销、以及同一授权令牌被误判锁死无法恢复的问题；
- **嵌套健康与播放状态增量合并**：完整打通 `health` 步数与 `now_playing` 正在播放信息的增量字段合并，避免局部上报相互覆盖。

### 3. CEP v2 原生生图桥接 × 消除 `:6185` 外框画作闪现后消失
- **完整对接 CEP v2 `ExtensionWindow` 原生生图与产物读取**：支持最高 **300s 超时**、**32 MiB 产物读取上限** 与 **9 种中文友好错误提示映射**，并修复精简 SSE 推送下的假成功弹窗，以及任务完成后自动关闭排队 Toast 避免叠压（同步调整移动端场景 Toast 安全偏移）；
- **根治 AstrBot `:6185` 外框场景画作闪现后消失（RC1–RC4）与 5 处同类媒体路径加固**：保全 `cache_key` 贯通、防止并发轮询状态覆盖刚落盘的新画作、补齐室内场景缓存与房间回退逻辑，并即时同步绘景按钮与相册状态，全面加固同类媒体读取路径。

### 4. 防强缓存脑裂 × 懒加载 404 自愈 × 移动端 `story_arc` 透出
- **入口内容哈希戳（`?v=1.3.1-<hash8>`）与严格缓存策略**：构建脚本为 `dist/boot.js` 与 `dist/app.css` 注入内容哈希版本戳，静态文件服务仅对带哈希的 chunk 与入口戳下发 `immutable`，裸版本入口严格走 `no-cache` + `ETag`/`304`，彻底杜绝升级后新旧分包脑裂；
- **动态分包 404 守护自愈（`lazy-chunk-recovery.js`）**：捕获懒加载分包缺失时执行 60 秒内最多 1 次带 `_cb` 戳的安全刷新，并在重试期间呈现温润重试卡避免死循环；
- **移动端透出连载微剧情弧**：`/api/mobile-bundle` 顶层在完整与精简模式下均透出 `story_arc`（群聊模式严格剥离，精简包保持 `< 2 KiB`）。

### 5. 同心方圆 HUD × 移动端「场景 / 室内」零重叠重塑 × 主题与 3D 细节精修
- **统一 `16px → 12px` 同心方圆 HUD 与性能/无障碍精修**：对齐地图 HUD 悬浮控件圆角几何与 3D 明信片翻面/视效表现，同步优化深色底图矢量图层与路名间距；
- **手机/短屏零重叠「场景」与 48px 单行「室内」重塑**：消除移动端与短屏下「此刻场景」控件叠压，重构「室内空间」紧凑 48px 单行顶栏并防止无平面图时残留孤立卡片；
- **清除 `courtyard` 青苔庭院主题色差**：移除异常渐变纹理（`--mc-paper-pattern: none`），实现 `0` 竖线纯净温润纸面质感。

---

## v1.3.0 — 推窗见TA轻陪伴体验 × 步数点亮迷雾 × 双城晴雨奇遇 × 有声拍立得墙与连载微剧情 × 3D 暖阳天光 × 移动端地图交互重塑

本版本基于 `v1.2.0`（AGPL-3.0）发布，围绕「日常有温度的轻陪伴」与「跨端丝滑地图体验」带来 **6 项核心生活陪伴升级**、**3D 城市建筑五态天光重塑**、**移动端地图交互全面重构**、**多模态视觉审图门控与决策端口协同**，以及涵盖桌面端与移动端的系统性视觉、无障碍对比度与稳定性打磨。

---

### 1. 六大日常陪伴体验升级（零个人硬编码 · 群聊严格脱敏）
- **「推窗见TA」氛围小窗与 3 颗直连私聊余韵微互动**：
  - 在桌面侧栏、此刻场景舞台与移动端底部抽屉内统一提供轻盈的「推窗见TA」氛围微互动条：**☕ 递一杯热饮**、**✨ 轻轻碰TA**、**📮 寄一张此刻**（带 5 分钟防误触幂等桶），无需启动 3D 画布即可随时隔空互动；
  - 联动陪伴主插件时自动通过 CEP v2 `afterglow.record` 写入结构化旅途余韵，稍后私聊对话时伙伴会自然提起这次隔空心意；新增 `GET /api/window/now` 与 `POST /api/window/interact`。
- **真实步数点亮巡演迷雾（Health Connect 步数里程碑）**：
  - 新增 `GET /api/steps/fog-progress` 与 `POST /api/steps/sync`，支持将手机端真实日常/累计步数单调合并落盘（保留近 180 天明细与历史累计），按 10 阶里程碑（`3,000` 至 `200,000` 步）自动按距离与地标类型逐步点亮世界中的迷雾地标并生成里程碑明信片；
  - 侧栏与抽屉内嵌同行步数进度条与可展开里程碑列表，群聊模式自动隐藏个人步数。
- **双城真实天气奇遇与归途暖灯共鸣**：
  - 新增 `GET /api/resonance/dual-city`，基于用户城市与伙伴所在城市的客观实况气象与晚间归家信号，自动识别 **🌧️ 两城共雨**、**❄️ 两城共雪**、**🕯️ 归途亮灯 / 玄关暖灯已亮** 与 **🧣 两城显著温差（≥ 15°C）**；
  - 触发归途亮灯时，氛围小窗同步点亮暖灯状态，并可在私聊侧栏查看温润的共鸣徽章（群聊视图 100% 剥离）。
- **统一有声拍立得明信片墙、4×2 桌面微件接口与历史足迹一键找回**：
  - 新增 `GET /api/postcards/feed`、`GET /api/postcards/widget`（带 ETag / `304` 协商缓存，专为安卓与桌面 4×2 拍立得小组件设计）与 `POST /api/postcards/voice-note`，将照片钉、旅途手账画作与步数里程碑统一编排为支持语音便签的有声明信片墙，侧栏内置迷你拍立得预览条；
  - 新增 `GET /api/footprints/legacy-status` 与 `POST /api/footprints/claim-legacy`：在严格校验单主人私聊归属后，提供「✨ 发现历史足迹待认领 → 一键找回」横幅，安全找回旧版升级前留存的历史照片钉、旅途手账与地点回忆，并同步修复历史手账场景画作在 `private_media_files` 索引中的自愈补登记。
- **3–5 天连载微剧情弧 × 宿主今日日程实时镜像**：
  - 新增 `core/story_arc_engine.py` 与 `GET /api/story-arc`、`POST /api/story-arc/advance`：结合角色人设、近期共享回忆、今日真实日程、世界真实地标（严格跨日去重，避免连续两天重复同一地点）与昼夜时段，通过 **单次低 Token JSON 调用（1-Shot LLM）** 生成整段 3–5 天连载微剧情并持久化缓存至 SQLite（刷新与 SSE 推送 0 Token 消耗），离线或未配置模型时优雅回退至双语去重模板，并在深夜/睡眠时段自然切换柔和「🌙 夜语」；
  - 同步优化宿主日历投影（`core/host_calendar.py`）与行程面板（`js/itinerary-panel.js`），支持宿主中断/完成日程的单调前向状态收口、自动清理过期未闭环的旧通勤段，并与游戏伴侣等生态插件的 `spatial_activity` 实时在场活动打通 SSE 主视图推送与桌面/移动端同步展示。
- **桌面侧栏精简为 2 核心暖卡 + 滑出式高级工具抽屉**：
  - 重构桌面端左侧栏信息架构，收拢为清爽的 2 张核心暖卡（当前在场与生活动态 / 迷你拍立得与足迹），将行程、共创、愿望清单与进阶功能收纳进丝滑滑出式工具抽屉，并新增自动绘景透明状态条（「上次绘景时间 / 今日配额 / 跳过原因」）。

---

### 2. 3D 城市建筑五态和谐天光 × 移动端地图体验全面重塑
- **3D 城市建筑五态和谐光照预设（`map-lighting-presets.js`）**：
  - 彻底解耦浅色矢量底图与冷蓝乘法光，为 `vector3d` / `classic` 浅色底图引入 4 套温润同频预设：**暖阳白昼**、**黄金时刻（64° 斜阳雕塑感）**、**雨雾柔光** 与 **暖灯柔夜**，消除暖砂岩 3D 建筑在傍晚或阴天发青发灰的割裂感；
  - 为深色夜景底图与 `night` 主题启用专属深色矢量风格（`OpenFreeMap Dark` 午夜蓝图 + 柔化铁路虚线 + 清晰路名描边）与独立地形/山体阴影 DEM 源，并收紧超高倍率 3D 穿墙缩放上限与数值表达式兜底，消除 MapLibre 控制台告警风暴。
- **移动端地图 Apple 地图风格重塑与真实双指捏合缩放**：
  - 重构移动端顶部模式胶囊条、右侧 4 组极简悬浮控制轨与独立图层浮窗，修复通勤 ETA 进度条与顶部工具栏碰撞问题，全量校验单指拖拽、双指捏合缩放与双击放大流畅无回弹；
  - 补齐移动端底部三档抽屉手势吸附判定（支持从全展开直滑回折叠态不误弹回半屏）、修复快捷功能标签栏高度折叠问题、在移动端抽屉内镜像展示生态联动在场活动徽章、消除重复功能图标并清理展开态重复标题块；
  - 移动端全部核心交互控件与弹窗按钮统一对齐 `>= 44px` 触控热区，修复首屏头像占位布局偏移（CLS）、优化加载遮罩退场时机并将移动端 Toast 提示移至顶栏下方安全区避免遮挡内容。

---

### 3. 多模态视觉审图门控 × Laya 决策端口协同 × 后端稳定性与自愈加固
- **多模态视觉审图门控升级与 `LayaDecisionPort` 跨插件回退**：
  - 升级 `core/art_review_gate.py`，接入完整结构化多模态决策协议（显式 `type: "image"`、`resolution` 与四类审图标准 `pass` / `reject_mismatch` / `reject_artifact` / `reject_perspective`）以及可配置置信度阈值升级复核机制，自动跳过纯文本或未就绪后端；
  - 在 `bridges/companion_bridge.py` 与 `bridges/scene_art/` 增加零硬依赖 `LayaDecisionPort` 跨插件探测与优雅回退，并新增 `GET /api/laya/gate-status`、`POST /api/laya/gate-update` 与陪伴小屋「Laya 控制中心」双向同步自动绘景门控状态。
- **桌面与移动端视觉细节、无障碍对比度与运行时稳定性加固**：
  - 异步卸载全部遗留同步地理与 SQLite 处理器调用、细分上游瓦片网络/HTTP/冷却错误分类（`TileUpstreamError`）、修复多世界隔离下的过时状态清理与数据卫生自愈（孤立在场记录清理与城市物理时区纠偏）；
  - 修复桌面端切换至「矢量手绘」后缺少返回 3D 地图入口、低屏高（`1280×720`）图层弹窗被搜索框遮挡、工具抽屉双列拍立得挤压变形、深浅主题下连载章节列表 WCAG AA 对比度不足（提升至 `>= 4.95:1`）以及嵌套卡片同心圆角一致性等细节体验问题；
  - 修复 `apiClient.resolveAssetUrl` 未定义回归、补齐主视图 SSE 过滤器对绑定主人 `spatial_activity` 事件的投递权限。

---

### 4. 升级与兼容性提示
- 本版本 100% 兼容 `v1.2.0` 配置、世界数据（`WorldPack v2`）、离线拓展包（`packs-v1.0.0`）与原版/CEP v2 生态联动，无需修改配置结构。
- 若曾从更早期版本升级且存在待归属的历史照片或手账，打开私聊地图后在左侧栏点击「一键找回」即可安全恢复展示。

---

## v1.2.0 — 极速轻量冷启动 × 移动端网关修复 × 16 项诚实陪伴联动 × 三步首次引导 × 6 项快速开始配置

本版本面向公开发布与日常深度陪伴体验，全面升级前端冷启动体积与渲染流畅度，修复移动端网关 `/map/dist/*` 访问、独立/联动人设自动读取、余韵写回与记忆分类、AstrBot 4.30 主题隔离与多目标授权等关键问题，并带来新手友好的三步首次引导与一键「标准陪伴联动」。

---

### 1. 极速轻量冷启动与 WebGL2 渲染流畅度跃升
- **首屏体积直降 84%（`<= 57 KB gz`）**：重构 esbuild 领域代码分割，将 3D 地球引擎（`engine-globe`）、移动端手势壳（`mobile-shell`）、纯文字陪伴面板（`lazy-text`）、室内/场景/工坊/浮窗及模态窗模板彻底按需加载；纯文字档位零 WebGL/MapLibre 下载，桌面端零移动端脚本加载。
- **首屏 HTML 瘦身 78%（`148 KB -> 32 KB`）**：移除冗余 `importmap` 与 12 组非首屏弹窗内联 HTML，冷启动请求降至 6 个。
- **WebGL2 零模糊合成开销与场景细节打磨**：移除 3D 地图悬浮 HUD 上的常驻 `backdrop-filter: blur`，避免 WebGL2 与透明模糊层反复合成掉帧；补齐此刻场景舞台「蓝调时刻（`blue_hour`）」天光色板并统一至 CSS 变量体系；清理 `ui-panels.js` 中 `transition: all`；统一室内家具目录为 41 件单一真源。

### 2. 移动端网关与陪伴生态深度协同修复
- **修复移动网关 `/map/dist/*` 403**：放行 `/dist/` 静态构建目录并严格保留路径穿越拦截，安卓伴侣应用与反向代理访问首屏样式和脚本即开即用。
- **独立与联动人设自动识别**：同时兼容 AstrBot 4.x `ctx.persona_manager` 与旧版 `persona_mgr`；联动模式下自动提取快照人设与城市提示，空人设时优雅回退至宿主默认人设。
- **16 项全量联动诚实诊断与一键「标准陪伴联动」**：打破「仅 5/5 基础权限即显示全部绿灯」的误导，完整展示 5 项核心 + 11 项扩展联动状态与多目标冲突提示，新增 `POST /api/companion/linkage/preset` 检查所选预设的缺失权限清单并引导跳转陪伴小屋授权面板一键确认。
- **余韵事件与记忆分类对齐**：在扩展权限表中补齐 `record_external_afterglow`（`afterglow.record`），对齐 `memory_bridge` 地理事件白名单以完整保留旅途里程碑、共创里程碑与封存记忆；优化 `on_llm_request_ambient_world` 去重逻辑以识别 `<companion_scene>`，避免重复注入上下文。
- **AstrBot 4.30 宿主主题零冲突**：通过 `data-map-theme` 命名空间保护 6 套官方纸感主题，不再被宿主 `data-theme="dark"|"light"` 强行覆盖，同时在跟随模式下平滑呼应宿主明暗状态。

### 3. 大众开箱体验、安全与国内多镜像容灾
- **6 项新手快速开始 + 权限边界独立分组**：将 `_conf_schema.json` 精简重排为「🚀 快速开始（6 项）」与「🛡️ 私聊与群聊权限边界」等 7 个清晰分组，全量保留 67 项配置且自动无损迁移旧版配置值。
- **首次三步轻引导向导**：在不打断浏览的前提下提供「起点世界 → 设备画质档位 → 一键标准陪伴联动」三步卡片，几秒即可完成专属世界配置。
- **国内多镜像自动故障转移与服务端加固**：拓展包中心由单一代理节点升级为多镜像有序容灾（`ghfast.top` / `gh-proxy.com` / `ghproxy.net`）；`map_observe(action="look")` 默认纯文本返回以节省多模态额度；异步卸载大文件读取并补齐 `X-Content-Type-Options`、`Referrer-Policy` 与 `X-Forwarded-Prefix` 跳转前缀保护。

---

## v1.1.1 — 5 项联动 1 秒热自愈与四态诊断 × 25km/90m 真实天气同步 × 异步 SQLite 解阻 × 市场上架合规守卫

本维护版本基于 `v1.1.0`（AGPL-3.0）发布，重点修复生态联动未授权假报状态与天气/行程脱节，全面卸载异步服务热路径中的同步 SQLite 阻塞与 500 错误脱敏，并对齐 AstrBot 官方插件市场分类、版本一致性及全局搜索深链契约。

---

### 1. 四态生态联动诊断 × 权限 1 秒热自愈 × 防假行程守卫
- **显式四态诊断（`linkage_status`）**：基于真实授权列表与 `bridge_tier` 派生 `standalone` / `pending_authorization` / `partial` / `full` 四态及 5 项默认同频能力状态清单（头像 `role_identity.read`、日程与天气 `role_context.read`、位置回写 `external_state.write`、房间同步 `room_state.sync`、手机定位 `device_context.read`），零授权时不再误报已联动。
- **1 秒授权热自愈与 30 秒看门狗**：订阅陪伴插件 `extension.permissions_changed` 事件，并辅以 30 秒兜底巡检——一旦 `role_identity.read` 获批即异步同步头像并推送 SSE `avatar_updated`；一旦 `role_context.read` 获批即立即同步宿主日程与天气并推送 `scene_update` + `itinerary_updated`，并提供 `POST /api/companion/sync` 手动触发入口。
- **防虚构行程与居家日程平滑归属**：已连接陪伴插件但未获 `role_context.read` 授权期间，严禁自行编造 `autonomous_daily` 外出或 `organic_indoor_stroll` 室内踱步；宿主居家日程自动归属至家地点与对应室内房间，不再静默跳过。

### 2. 25km/时区实况天气同步 × 统一配置默认值 × 全局搜索深链元数据
- **宿主实况天气精准匹配与 90 分钟有效留存**：优先按 `<= 25 km` 坐标距离匹配宿主天气，辅以规范化多语言城市别名与 IANA 时区兜底；尊重宿主 `valid_until`（上限 90 分钟），独立模式 Open-Meteo 超时放宽至 `6.0s` 且失败时优先延续近期实况缓存（`open-meteo:stale_cache`），明确透出天气 `source`。
- **配置收口与控制台全局搜索直达**：主题默认改为 `auto_follow_cottage`（无陪伴插件自动回落 `dawn`），统一瓦片缓存单一真源默认值 `512 MiB`，移除默认居家坐标硬编码（改为 `0.0` 未配置），并将群聊变更动作升级为中文友好选项；为 `_conf_schema.json` 全量配置补齐 `config_view` 与 `search_aliases`，新增 `GET /api/settings-search-catalog`。

### 3. 异步 SQLite 解阻 × 500 错误脱敏 × 有界 LRU 缓存
- **事件循环零阻塞**：将 `presence_routine`、`presence_travel`、`world_editing`、`scene_sight`、`world_lifecycle` 及 `role_scope` 异步入口中的同步 `storage.*` 调用统一迁入 `asyncio.to_thread`，消除后台写锁竞争阻塞事件循环风险。
- **500 响应脱敏与有界 LRU**：所有 500 接口响应统一脱敏（绝不回显原始异常路径或 SQL，详错统一写入 `core/diagnostics.py` 宿主日志）；`_STATE_ETAG_CACHE` 与 `_STATIC_GZIP_CACHE` 升级为 `OrderedDict` 有界 LRU 逐条淘汰。

### 4. 插件市场上架规范与 CI 三方版本守卫
- 将 `metadata.yaml` 版本升至 `1.1.1`、修正 `category` 为 AstrBot 官方推荐分类 `ai_context`，同步 `pyproject.toml`、`main.py`、`bridges/mcp_http.py`（`MCP_SERVER_VERSION`）与 `core/proxy_config.py`。
- 升级 `.github/workflows/ci.yml` 清单守卫，强制校验 `metadata.yaml` 分类枚举与版本号、`MCP_SERVER_VERSION` 及 `pages/陪伴地图/` 静态资源 `?v=` / `mc-asset-version` 全链路一致。

---

## v1.1.0 — 声明式世界设定（WorldCanon）× 20 项商铺矢量家具与 5 层 Z-Order × 离线包真接线 × 国内开箱 3D 地球 × 旅居分离与 Android 实时推送

本版本基于 `v1.0.2`（AGPL-3.0）发布，系统性消除室内世界与人设设定矛盾、打通离线拓展包运行时真加载与国内零配置开箱 3D 地球体验、上线「常驻地 vs 旅居地」分离架构与 AstrBot 原生人设独立开箱支持，并清理全部遗留工具名称与版本缓存一致性。

---

### 1. 声明式 `WorldCanon` 与室内世界一致性全面升级
- **彻底清除幽灵猫与未声明宠物**：删除 `indoor-svg-renderer.js` 中无条件在沙发/地毯上绘制猫咪的逻辑；新增声明式 `WorldCanon`（`era` / `setting_genre` / `ambient_tone` / `pets` / `forbid_visual_elements`，随世界生成 JSON 零额外调用落库，默认 `pets: []`），仅在明确声明宠物时才于独立图层渲染交互式宠物实体。
- **严格 5 层确定性 Z-Order 排序**：`Layer 0 地毯 (floor_cover)` → `Layer 1 家具 (furniture)` → `Layer 2 桌面摆件 (decor)` → `Layer 3 声明宠物 (pets)` → `Layer 4 动态角色 (actors)`，彻底解决被炉/矮桌等家具被地毯遮盖的问题。
- **20 项商铺与玄关专属矢量家具补全**：为 `coat_rack`、`arched_window`、`velvet_banquette`、`espresso_machine`、`cake_stand`、`pastry_case`、`bar_counter`、`bar_stool`、`cafe_table`、`pendant_lamp`、`floor_lamp`、`monstera`、`potted_plant`、`flower_vase`、`mirror`、`curtains`、`menu_chalkboard`、`photo_frame`、`hot_drink`、`wall_clock` 绘制完整暖调绘本 SVG（零空白方块回退、零硬编码 `#hex`）。
- **状态驱动细节与防梦游守卫**：茶水/炉灶热气严格绑定「伙伴在场且清醒」状态（空屋与睡眠绝不冒烟）；时钟指针按世界真实 `localHour/localMinute` 绘制，并在 `ancient` / `fantasy` / `historical` 世界自动隐去现代钟面；睡眠、通勤或锁定剧情期间禁止闲逛并展示轻柔 `Zzz` 呼吸指示；单层室内空间隐藏冗余 `1层` 标签；`WorldCanon` 事实与负面约束全链路注入生图与 VLM 审图门控。

### 2. 离线拓展包运行时真接线 × 国内首日 3D 地球 × 独立原生人设支持
- **离线拓展包真正生效**：新增 `core/offline_geocoder.py`（SQLite FTS5 + R-Tree 只读毫秒级双语地名搜索）并接入 `GeoGateway.search_poi()`；在 `core/offline_packs.py`、`/api/offline-geo?detail=hd` 与 `map-tier0-canvas.js` 真正加载已安装的 `pack_offline_geo_hd_v1`（Natural Earth 1:10m 海岸线、国界、湖泊与河流）；修正拓展包中心过期文案并校验 `packs-v1.0.0` 官方 SHA-256。
- **国内用户首日体验 3D 地球**：优化 `GeoGateway.get_engine_status()` 在 `auto` 模式下的判定，无代理且无高德 Key 的新用户不再于探测前被直接压降到 `tier0_offline`，默认优先启动 3D 地球并附带友好国内底图配置提示（仍 100% 尊重显式 `tier0_offline` / 代理 / 高德 Key 选择）。
- **独立运行 AstrBot 原生人设支持**：`CompanionBridge` 在未安装陪伴主插件时自动回退读取 AstrBot 原生 `context.persona_mgr` 人设并支持一键生成专属世界；`WorldGenerator` 接入零依赖离线语义原型路由并补全 `mobile_ark` 模板路由。

### 3. 旅居分离架构（常驻地 vs 当前旅途）× Android 实时推送 × 仓库卫生
- **常驻地与旅居分离**：拆分不可变 `home_base` 与 `current_presence`，几何判定 `stay_mode`（`at_home` / `local_out` / `traveling_away`）；异地旅途定位支持 7 天 `stale_travel` 柔和留存（不再 24 小时后静默瞬移回家），侧栏提供一键「🏠 我已回到 XX」按钮（`POST /api/user/location/return-home`）；私聊上下文仅在 `traveling_away` 时附加紧凑 `user_home_city` 与 `user_stay_mode`（在家零额外 Token，群聊 100% 剥离）。
- **Android 客户端实时事件推送**：将 `push_mobile_event` 接入地图服务广播通道，室内共创、提案审批、照片钉图与位置变更可实时推送至 `companion_android` WebSocket。
- **3 域工具文档对齐与卫生修复**：同步清理 `core/cocreate_engine.py`、`skills/world-architect/SKILL.md` 与 `js/skills-tools-controller.js` 中所有历史 16 工具旧名；全局资源缓存标识统一同步至 `?v=1.1.0`；修复独立运行模式下 `StarTools` 数据目录回退不再污染插件源码目录。

---

## v1.0.2 — AstrBot 不透明沙盒 iframe 控制台 CORS 报错清零

本维护版本基于 `v1.0.1`（AGPL-3.0）发布，重点修复 AstrBot 沙盒页面（`sandbox="allow-scripts"` 不透明源 `origin === "null"`）下前端发起本地 `:18768/health` 直连探测所产生的浏览器控制台 CORS 报错，同时严格保持独立服务对 `Origin: null` 的零信任安全边界。

---

### 1. 不透明沙盒源跳过直连回环探测（`pages/陪伴地图/js/map-tile-transport.js`）
- **根因消除**：在 AstrBot 沙盒 iframe（`window.origin === "null"` / `location.origin === "null"`）中，浏览器 `fetch` 固定携带 `Origin: null`。独立 `:18768` 服务出于安全策略严格拒绝 `Origin: null`，导致每次打开地图面板时前端执行 600ms 本地探测都会在 Chromium 控制台触发跨域 CORS 报错。
- **核心改进**：
  - 新增并导出 `isOpaqueSandboxOrigin()`，精准识别不透明沙盒源（`window.origin === "null"`、`location.origin === "null"`、`file:`、`data:` 等）；
  - `probeDirectLoopbackBase()` 在命中不透明沙盒源时直接返回空串跳过 `:18768/health` 跨域探测，彻底消除控制台 CORS 报错与无谓探测等待，直接走稳定的 `12ms` 批量宿主桥接通道；
  - 同源浏览器与桌面端访问 Dashboard 时继续完整保留 `:18768` 直连二进制加速探测，零性能退化。

### 2. 安全边界与回归测试验证
- **后端安全测试（`tests/test_standalone_server_security.py`）**：补充 `Origin: null` 对 `/health` 与 `/api/bootstrap` 的严格校验，确保独立服务始终拒绝不透明沙盒跨源访问（无 `Access-Control-Allow-Origin` 放行），防范沙盒 iframe 绕过本地服务隔离；
- **前端回归测试（`tests/test_v271_wiki_and_perf_frontend.mjs`）**：新增 `isOpaqueSandboxOrigin()` 及 `probeDirectLoopbackBase()` 单元测试，验证 `origin === "null"` 下 0 次 `fetch` 调用、同源回环 Dashboard 正常完成 `:18768` 探测。

---

## v1.0.1 — 场景画作预览异步下放与有界 LRU 缓存 × 夜间晴夜气象语义分离 × 同频时区天光丝带对齐

本维护版本基于 `v1.0.0`（AGPL-3.0）发布，重点根治 **大图场景预览阻塞主线程事件循环** 与 **同频陪伴模式夜间晴天/天光丝带误判白昼** 两类体验问题，并清理 4 份历史测试文件换行符规范。

---

### 1. 场景画作内联预览异步下放与有界 LRU 缓存（事件循环性能优化）
- **根因消除**：原 `bridges/scene_art/common.py` 中 `_make_inline_preview()` 在每次请求 `>550 KiB` PNG 时直接在 AstrBot 主线程事件循环中同步执行 Pillow 解码、`exif_transpose()`、`thumbnail()` 与 `optimize=True` JPEG 编码，且无缓存，容易在打开场景卡片、相册或照片墙时造成 `1.5s+` 事件循环卡顿。
- **核心改进**：
  - 在 `bridges/scene_art/common.py` 新增线程安全有界 LRU 缓存 `InlinePreviewCache`（上限 `64` 条 / `16 MiB`，基于 `OrderedDict` + `threading.RLock`，按 `(cache_key_or_digest, etag, max_dim, quality)` 索引）及 `_make_inline_preview_async()`；
  - 在 `bridges/scene_art/providers.py`、`generation.py`、`media_jobs.py` 与 `bridges/scene_art_bridge.py` 贯通稳定的 `(cache_key, etag)` 缓存键与 `asyncio.to_thread(...)` 非阻塞辅助接口；
  - 将 `transport/handlers_media.py` 中全部 15 个图片/预览/相册/底图读取 HTTP 处理器统一通过 `asyncio.to_thread(...)` 下放至工作线程，彻底消除主线程图片编解码阻塞。

### 2. 夜间「晴夜」气象语义分离与同频时区天光丝带修正
- **世界实时上下文与视觉简报（`core/world_context_writer.py`）**：
  - 新增纯函数 `format_weather_condition_for_solar_phase(condition, solar_phase)`：当 `snap.solar_phase` 处于 `night` 或 `blue_hour` 时，将晴朗气象描述（`晴` / `晴朗` / `大晴` / `晴天`）规范格式化为 `晴夜`（例如 `晴夜 5°C`），在 `build_world_live_context()` 与 `build_scene_visual_brief_text()` 中杜绝深夜上下文误诱发出白昼日照描写，同时完整保留白昼与非晴天气象原文。
- **双城晴雨天光共鸣带（`pages/陪伴地图/js/sky-resonance-ribbon.js`）**：
  - `resolveCitySkyPhase()` 与 `buildSkyResonanceRibbonModel()` 完整尊重 `role_timezone_mode === "follow_user"`：在同频陪伴模式下，回退天光推演跳过远端城市的天文太阳高度角计算，改按用户生效时区时钟（并回退至 `ownerSky.phase`）推导天光阶段；跨时区 `role_city` 模式则继续按远端城市天文高度角推演；
  - 补齐 `blue_hour` / `twilight` → `dusk` 与 `golden_hour` → `sunset` 阶段别名映射，确保后端 `blue_hour` 快照精准渲染 `--mc-sky-dusk` 暮色丝带。

### 3. 回归测试与仓库卫生
- 新增后端回归测试 `tests/test_scene_preview_and_night_sky.py` 并扩展前端 `tests/test_v410_wave2b_postcard_and_sky_ribbon.mjs`；
- 按 `.gitattributes`（`eol=lf`）规范化 4 份既有测试文件行尾换行符（零代码逻辑变更）。

---

## v1.0.0 — 正式版：安全鉴权与隐私加固 × 3 域精简对话工具 × 高德直连与真实地图拖拽 × 全栈 3D/前端与跨插件生态协同

本版本面向 AstrBot 官方插件市场正式发布（AGPL-3.0），在 `v1.0.0-beta.4` 基础上完成 **私聊主人鉴权与群聊严格脱敏、拓展包供应链校验与流式上传、16 合 3 高内聚域工具瘦身（~78% Token 降幅）、社区 PR `#5`（感谢 `@zhiyuWW`）高德直连地理编码与真实地图拖拽整合、WebGL/室内编辑/反代/移动端体验全面打磨、Android 客户端 6 项双向桥接与陪伴插件双阶生态联动**。

---

### 1. 安全、鉴权、群聊脱敏与拓展包供应链加固
- **私聊主人身份校验与 5 分钟单次换票 Cookie**：私聊 `/地图` 链接发放、变更子命令与卡片动作强制校验主人/管理员身份（支持配置 `owner_user_ids` 白名单或自动跟随 AstrBot 管理员与陪伴主插件绑定主人）；入口链接升级为 5 分钟单次 `?code=` 换取 `HttpOnly; SameSite=Strict` 会话 Cookie，链接转发或重放自动失效。
- **群聊视图严格脱敏**：`scope=group` 下全面屏蔽居家坐标、代理配置、自定义生图地址、高德密钥、控制台地址与公网隧道 URL；高德安全码 `amap_security_code` 仅在后端签名使用，绝不下发至前端配置。
- **拓展包安全校验与大包无 413 导入**：修正官方拓展包发布地址为 `packs-v1.0.0` 并补齐真实 SHA-256 摘要，下载强制校验哈希与公网 URL SSRF 防护（含重定向全跳拦截），ZIP 解压按实际写入字节硬上限防压缩炸弹；离线包导入升级为流式落盘上传（支持至 512 MiB，彻底解决 >29 MB 离线包 413 报错）。
- **运行时稳定与零依赖 EXIF 剥离**：严格遵守 `enable_quick_tunnel=false` 开关；无 Pillow 环境下启用纯 Python JPEG/PNG EXIF 剥离兜底；代理传输增加并发信号量与 5 次失败短熔断；接入语义原型路由 `embed_fn`、`terminate()` 完整释放后台绘图任务、`scene_whisper` 超时放宽至 90s 适配慢模型；地球仪遥测迁入后台缓存避免热路径阻塞。

### 2. LLM 工具 16 合 3 精简（~78% 上下文降幅）
- 将原有 16 个分散地图工具整合为 3 个高内聚确定性域工具：**`map_observe`**（只读观察，群聊安全）、**`map_room_studio`**（通勤、室内共创、户型改造、共创提案与此刻绘景）、**`map_world_edit`**（世界构筑、7 套模板、地标路网、愿望清单、回忆钉记与精绘底图），100% 保留全部能力并兼容旧版 `disabled_llm_tools` 与 MCP 旧别名。

### 3. 陪伴插件双阶生态联动（零门槛开箱即用 + CEP v2 全能力）
- **原版陪伴插件只读快照开箱联动**：自动兼容原版 `astrbot_plugin_private_companion`，通过只读快照同步伙伴名称、人设、头像与实时位置，并由地图独立注入 KV-Cache 友好的尾部上下文。
- **CEP v2 深度协同**：完整对接 `companion.external-state.v1`、`companion.external-proactive.v1` 与 `room.state_synced` 事件；明确排除改图/换装/Cosplay 意图避免室内场景提示词污染；移除直接扫描宿主本地数据库的脆弱逻辑，改用标准扩展产物接口。

### 4. 整合社区 PR `#5`（感谢 `@zhiyuWW`）与全栈 3D/前端/Android 打磨
- **高德直连地理编码、坐标级联与真实地图拖拽**（修复 `#1`、`#2`、`#3`、`#4`）：合并并打磨 PR `#5`，新增高德/Nominatim 统一地理编码与结构化 `typecode` 分类去重、居家坐标级联同步、真实地图拖拽定位与海拔曲线游标修复；彻底清除地图标点根元素 `position: relative` 与根级位移/变换动画引起的偏移抖动，并移除多余硬编码坐标。
- **3D WebGL、室内编辑与子路径反代修复**：修复室内编辑器家具拖拽/旋转/变体偶发冻结、MapLibre `style.load` 前 WebGL 上下文丢失死锁与移动端室内背景遮罩；修复实时同步客户端重连/心跳/序号重置与 5 处 `/map/` 子路径反代 URL 拼接；停止空闲态 60Hz `rAF` 消耗、清理画布上方毛玻璃模糊、对齐 4 轴设计令牌并统一全部前端资源为 `?v=1.0.0`。
- **Android 双向桥接补全**：完整实现 6 项移动端 WebView 双向钩子（原生事件回调、渲染档位切换、鉴权刷新失败通知、端点漫游刷新、跳转陪伴小屋与关闭地图视图）。

### 5. 插件市场开箱体验与合规完善
- **6 组新手友好中文配置分组**：将 63 项配置按「基础与开箱」「外观与头像」「城市坐标与代理」「AI 绘景与模型」「自主生活与留影」「独立服务与进阶」清晰归类，全面兼容旧版扁平配置无缝平滑升级。
- **文档、CI 与第三方归属**：修正 `README.md` 模板配置键名并完善新手指南，在 `THIRD_PARTY_NOTICES.md` 补充 GeoNames（CC-BY-4.0）、Natural Earth（CC0-1.0）与 Poly Haven（CC0-1.0）署名说明，新增 GitHub Actions CI 与社区 Issue/PR 模板。

---

## v1.0.0-beta.4 — 移动端 3D 地球交互重塑 × 跨端底图实时同步 × 子路径反代全兼容与性能安全加固

本版本基于 `v1.0.0-beta.3`（AGPL-3.0）继续演进，面向手机端与多端协同场景全面升级 **移动端 3D 地球触控交互体验、电脑↔手机底图偏好单一真相源与实时同步、`/map` 子路径反向代理零 404 兼容、弱网自愈与 401 鉴权防护，以及代理安全与性能调优修复**。

---

### 1. 移动端 3D 地球交互与布局全面升级
- **顶部单行模式胶囊条与原地搜索**：移动端地图顶部新增单行可横滑底图模式条（`3D建筑` / `卫星地球` / `实景夜景` / `矢量手绘` / `全球`），右侧固定 `🔍` 原地展开搜索与 `☰` 菜单入口（普通手机浏览器自动去重顶栏重复菜单钮），适配 `360px` 窄屏与横竖屏零遮挡。
- **右侧拇指顺手分组控制轨 & 沉浸观球手势**：新增右侧 4 组实底浮钮轨（定位伙伴/我的位置含双击长按双城全景/进屋、足迹/迷雾/照片/2D-3D 倾角、`+/-` 缩放、`⋯` 更多工具），WebGL2 地球画布上方全面保持 `backdrop-filter: none`；支持轻点地图空白处沉浸观球（带双击缩放消抖、跨容器触点清理与交互控件排除，防误触发）。
- **桌面端零回归与现代手机高清渲染**：移动端专属 HUD 仅在移动端按需懒加载（桌面端 `>=768px` 首屏 `+0 KB`、零像素回归）；现代安卓设备放开至 `2.0x` DPR、`192` 瓦片缓存与双 Worker 并发，`<=4GB` 低内存机型仍温和守 `1.5x` 保流畅。

### 2. 电脑 ↔ 手机底图偏好单一真相源（SSOT）与双通道实时同步
- **严格校验与优先级统一**：服务端 `ui_prefs.map_layer_mode` 统一支持枚举校验与持久化，前端初始化严格按 `URL ?layer=` > 服务端 `ui_prefs.map_layer_mode` > 本地缓存 > `config.default_map_style` 对齐，冷启动即可同步远端底图并精准对焦伙伴位置。
- **WebSocket + SSE 双通道实时同步零回声**：修改底图偏好或配置时同时广播至 WebSocket 与 SSE 订阅端，电脑与手机同开地图时任一端切图层另一端秒级同步，并取消过期本地防抖，彻底避免回写循环。

### 3. `/map` 子路径反代全兼容、模块缓存一致与代理安全加固
- **全形态挂载零 404**：动态识别并规范化应用基路径，完整兼容独立端口 `/`、反代带斜杠 `/map/`、无尾斜杠 `/map` 以及缺少 `X-Forwarded-Prefix` 头时的同源 `/api/` 瓦片与街景代理改写。
- **TileJSON 代理二次改写与防 Gzip 炸弹**：服务端代理自动将白名单内 TileJSON/样式 JSON 的 `https://` 资源改写回本地代理并安全转义查询参数、防循环代理，同时为 `304` 响应补齐 `Vary` 头；引入纯标准库流式有界解压（`1 MiB` TileJSON / `8 MiB` 通用代理上限）与 `O(1)` 二进制/PBF 快速跳过门控，兼顾安全与 `.pbf` 矢量瓦片零额外解压开销。
- **全量模块版本一致与单实例加载**：`index.html` 引入内联 `importmap` 并将全部动态 `import()` 与 `<link rel="modulepreload">` 统一对齐 `?v=1.0.0-beta.4`，移除冗余 `photo-pin-hydrator.js` 重复脚本标签，杜绝客户端更新后混用旧缓存模块。

### 4. 弱网自愈、401 熔断与性能档位解析修复
- **非永久离线降级与平滑自愈**：网络波动自动切换离线地球后，在左下角比例尺旁展示温和的「离线地球 · 点此重连」轻胶囊，结合真实上游探活、`online` 事件与指数退避自动恢复（真实瓦片加载成功后复位退避），同步修复 Canvas2D 降级态点击重连恢复路径。
- **401 鉴权刷新熔断与防误判纯文字档位**：前端 401 瓦片鉴权刷新接入共享节流与连续 3 次熔断保护，避免失效会话引发重试风暴；修复 `/api/performance/tuning` 缺省 `save_data` 查询参数误判为 `True` 导致硬件 WebGL2 设备被误标为纯文字档位并隐藏移动端 HUD 的问题。

---

## v1.0.0-beta.3 — 生态极简 3 原语对齐 × 跨地标平滑通勤 × 天气光影复活 × 星图深链与定位纠偏闭环

本版本基于 `v1.0.0-beta.2`（AGPL-3.0）持续演进，重点打通 **结构化日程与跨地标平滑通勤、WMO 恶劣天气光影复活、CEP v1 极简 3 原语出站契约、跨时区醒来时间修复与防二次坐标纠偏、记忆星图跨版本深链接收及前端卸载卫生加固**。

---

### 1. 结构化生活日程同步与跨地标平滑通勤
- **结构化优先 + 可选语义原型路由（零硬编码中文词表）**：`LivingRoutineEngine` 与日程映射优先消费宿主透出的结构化 `room_category` / `outing_kind` / `activity_kind` / `room_hint` 字段，并支持注入可选的 `SemanticPrototypeRouter` 处理自然语言日程。
- **跨地标平滑通勤动画**：`reconcile_authoritative_host_presence` 在目标地标变更时自动调用路径规划触发平滑通勤动画而非直接瞬移，并具备 `already_commuting` 防重复触发守卫；冷启动接管保持精准直接落位。

### 2. WMO 天气编码与室内窗外光影全面复活
- **完整天气映射**：`weather_info_from_host_snapshot()` 完整解析宿主透出的整型 WMO `weather_code`、规范英文 `code` 与 `condition_group`，不再将大雨、大雪、雷暴等恶劣天气压扁为多云。
- **昼夜与恶劣天气窗外压暗**：室内窗外光影状态补齐 `blue_hour` 蓝调时刻与雨/雪/雷暴/冻雨/雾天压暗系数。

### 3. 对齐 CEP v1 极简 3 原语与单向事件通知
- **3 原语出站契约**：全面优先调用 `record_external_album_image`、`submit_extension_media_moment`、`sync_room_state` 3 项标准原语（向下兼容旧版回退），并通过 `capabilities()` 声明协商能力。
- **杜绝双主脑死循环**：彻底移除 `push_role_state` 反向回写，地图内部互动与状态变动统一通过单向事件 `world.presence_changed` 通知宿主。

### 4. 时区醒来时间修复与定位防二次偏移
- **按角色本地时区格式化醒来时间**：修复全部 3 处睡眠路径直接对 UTC ISO 字符串做 `[11:16]` 裸切片导致的 8 小时显示偏差，按角色本地时区准确显示 `HH:MM`，并双键兼容 `effective_role_timezone` / `effective_timezone` 与手动维护对齐事件。
- **终结 600–1000m 双重纠偏**：对已归一化为 WGS-84 的定位坐标严禁因 `provider == "amap"` 再次调用 `gcj02_to_wgs84()`，同步补齐 BD-09 坐标转换支持。

### 5. 记忆星图跨版本深链与前端卫生加固
- **双通道星图深链**：同时兼容新宿主 `AstrBotPluginView.getContext().query` / `onContextChange` / `postMessage` 与旧版 AstrBot `pending_map_intent` 120 秒 TTL 一次消费降级暂存，支持按 `place_id` 与 `place_name` 兜底飞镜定位。
- **前端性能与生命周期卫生**：清零样式表全部 `transition: all`；为 SSE/轮询器、自定义世界 Canvas 与室内角色行走补全 `pagehide` / `beforeunload` 卸载资源释放，默认外置端口规范为 `18768`。

### 6. 3D 建筑瓦片自愈、拖拽锐利度与全量 `Ctrl+K` 可发现性补齐
- **3D 建筑瓦片自动退避重试与桌面 HiDPI 拖拽保锐**：后端 `.pbf` 矢量瓦片与前端批桥接增加瞬时故障退避重试并自动重载 `errored` 建筑瓦片，消除建筑区块空洞；硬件加速桌面端在拖拽/缩放期间保持原生锐利 HiDPI DPR（`balanced` 档上限提升至 `2.0`）。
- **HUD 排版与 `Ctrl+K` 零盲区检索**：消除出行 ETA 浮标与遥测栏重叠、长路线时长孤字换行及搜索框占位符微截；将「⚡ 性能调优 & FPS 浮窗」「🧩 拓展包中心」「📸 到达留影与角色自主分享（4 项设置）」、6 套官方主题及「自动跟随陪伴小屋主题（`auto_follow_cottage`）」全量纳入设置面板静态 DOM 与 `Ctrl+K` 全局检索。

### 7. Google Earth 级 3D 地球无损性能全栈提速（原生锐利画质零妥协）
- **智能平原城区地形 RTT 旁路与山区 100% 立体保留**：新增 5 点视口高程极差迟滞决策（`< 35m` 平原城区安全旁路 MapLibre 地形离屏重绘，`>= 50m` 山地/丘陵及宏观视角 100% 完整保留 3D 山体与建筑贴地），消除街景长帧尖刺。
- **单遍不透明 3D 建筑与精致夜景/卫星光影**：全模式常规态恢复 `fill-extrusion-opacity: 1.0` 单遍 Early-Z 绘制（消除双遍 Depth+Blend GPU 翻倍开销与半透重影），配套分级石材/夜幕建筑色阶与月光漫反射。
- **无损道路图层合批、单上下文内联星空与清零画布毛玻璃泄漏**：新增纯 Python 样式合批器将碎片化 `transportation:line` 道路图层通过 `match` + 顶层 `interpolate` + `line-sort-key` 无损合批（视觉 100% 等价）；星空迁入 MapLibre 主 WebGL2 上下文并启用 `alpha: false` 硬件零拷贝合成；修复隐藏试穿预览条 `display: none` 并清零画布上方实时 `backdrop-filter` 模糊泄漏。
- **主线程 DOM 零抖动、Google Earth $C^1$ 惯性手感与无锁瓦片管线**：桌面端停止空转改写隐藏移动端比例尺/指南针，3D 轨道旋转与罗盘拖拽全量合批至 `requestAnimationFrame` 且隔离回流，地图标点启用 `contain: layout style`；拖拽惯性升级缩放自适应 $C^1$ 速度继承（`linearity: 0.48..0.56`）；后端瓦片缓存拆分内存/磁盘锁并实现锁外批量淘汰、512MB 默认上限、冷瓦片后台异步落盘、热命中预计算 ETag 复用、`immutable` 缓存头及 `vector3d`/`night` `.pbf` 邻域预取。

---

## v1.0.0-beta.2 — 稳定安全加固 × 室内共创引擎 × Apple HIG 同心圆角 × 相片叠堆与 60fps 3D 地球

本版本基于 `v1.0.0-beta.1`（AGPL-3.0）全面升级，聚焦 **命令与群聊隐私安全加固、室内家具交互与星图直达、L1/L2/L3 渐进式共创引擎与 5+1 工具瘦身、可选无状态 MCP 端点、跨生态 5 阶同心圆角几何体系，以及 Apple Photos 相片叠堆与 3D 地球 60fps WebGL2 全栈性能优化**。

---

### 1. 稳定性、群聊安全与「此地旧忆」精准归属
- **命令与链接修复**：修复 `/地图` 状态卡 `authenticated_url` 漏调用括号及 `/地图 出发 <房间名>` 方法调用问题；私聊公网隧道链接自动附加鉴权签名并设置 `use_t2i(False)`，确保低阈值文字转图配置下仍可一键点击；`authenticated_url()` 升级为标准 RFC 3986 组装。
- **群聊隐私与权限防火墙**：为 `/地图` 全部 5 项变更子命令补齐群聊只读门控与异常友好兜底；群聊严禁输出本地/公网地址与令牌；`map_pin_memory` 纳入群聊默认写工具门控，并修复异地 `place_id` 钉记误继承当前房间 ID 与地名的问题。
- **「此地旧忆」精准归属**：在 `MemoryBridge` 引入 `match_scope` 溯源标签与 `exact_place_only` 严格模式，隔离精确地点缓存并在消费端按「房间专属 > 父地点实质记忆 > 历史足迹」三档排序，杜绝同城他处旧忆串场。
- **实时通道与客户端健壮性**：SSE `/api/events` 支持 `Last-Event-ID` 从 64 条环形缓冲无损续传（超窗发送 `sync_required`）；WS `code 1006` 与 SSE 异常自动探测 `/api/auth/ping` 识别 401 并触发移动端续签；修复底图本地偏好覆盖、独立端口硬编码、CEP 工作线程回调丢失与事件循环同步 I/O 阻塞。

### 2. 全栈共创引擎（L1/L2/L3）、5+1 工具瘦身与可选无状态 MCP
- **默认 5+1 精简工具集 & Skill 排毒**：新增统一入口 `map_cocreate_draft`，默认激活 6 个高频核心工具（其余 10 个低频世界建筑师工具收拢至 `disabled_llm_tools`，私聊静态工具 Schema + 引导前缀由 **4,531 tok 降至 1,598 tok，净降 64.7%**；群聊仅保留 3 只读工具 **732 tok**），网页端「内置技能指南」支持一键热切；`computer_use_runtime == "none"` 下自动剔除冲突的 Computer Use 提示，锁定连续对话 KV-Cache 前缀哈希恒定。
- **渐进式共创引擎与无损时光机**：
  - 独立 SQLite 状态/提案/账本表 + `base_rev` 乐观锁防并发覆盖（`409 Conflict`）+ 零写库试穿预览 + 一键无损时光机回滚；
  - **L2 声明式主题沙箱与 `MCBP2:` 蓝图**：26 个 `--mc-*` 语义色值白名单、内置 **WCAG 2.1 AA（`>= 4.5:1`）对比度自动校准器**、绘本粒子与 3 轨白噪音混音器及防压缩炸弹（128 KB 上限）蓝图导入导出；
  - **L3 白名单安全小组件与温柔小机关**：5 款零 `eval`/零裸 HTML 原生小组件（单世界上限 8 个）与确定性 `when -> do` 温柔小机关（强制冷却 `>= 30` 分钟、防死循环与防重入）；
  - 前端「共创工作室」按需懒加载（+0 KB 首屏体积）、毛玻璃零刷新试穿预览条及 AstrBot 4.30 `ViewResult` / `@filter.ui_action` 联动（QQ 等纯文本平台自动优雅降级）。
- **可选零依赖无状态 MCP 端点**：新增纯 Python `POST /mcp`（默认关闭、0 MB 常驻开销），开启后强制校验 Bearer / `X-Map-Companion-Token`，完整支持 JSON-RPC 2.0 `initialize`、`ping`、`tools/list`、`tools/call`、`resources/list` 与 `resources/read`（4 个 `map://*` 只读资源）。

### 3. 室内互动体验、情景记忆星座与跨生态联动
- **情景记忆星座与室内家具互动零闪烁**：支持将地点记忆锚定至室内家具并渲染纯 GPU 呼吸暖金萤火；引入持久弹窗控制器（`indoor-popover-controller.js`），将外层定位与纯 GPU 入场动效正交解耦（`0px` 瞬移），后台轮询期间原地补丁便签槽位 100% 保留输入草稿，折算 SVG `xMidYMid meet` 留白并支持 4 象限防裁切与 `Esc` 优雅关闭。
- **CEP v1 共鸣场内核与 3D 体素地球仪遥测**：时段桶量化消除分钟级 KV-Cache 抖动，预算严控 `<= 95 tok`；Hook 5 扩展卡与遥测投影补充中立 `sub_label`、12 项标准 `space_category` 与 `?view=indoor` 深链直达（群聊下自动剥离私密字段）。
- **单程 ETag 移动端聚合包与记忆星图深链**：新增 `GET /api/mobile-bundle`（`If-None-Match` → `304`、`?lite=1` 极简微件包）与 Android 触感桥；修复星图跳转浮窗视口越界，新增 `POST /api/memory/atlas-jump` 弱耦合接力与旧版 AstrBot 沙箱友好引导卡；支持消费服务端权威 WMO 天气码、标准日程枚举与轻量嵌入原型分类。
- **足迹时光轴与 3D 明信片亲手题字**：侧栏足迹时光轴一键制作当日 3D 明信片，背面支持「✏️ 亲手题字」实时预览并导出 PNG。

### 4. Apple HIG 5 阶同心圆角体系、相片叠堆与 60fps 3D 地球全栈优化
- **统一 5 阶偶网格同心圆角几何**：`styles/tokens.css` 收口为 6 个 4px 偶网格规范真源（`6 / 8 / 12 / 16 / 20 / 999px`），消除过期回退、魔法算术与跨文件 `!important`；3 处 `border-left: 3px` 切角全面改用内嵌 `::before` 悬浮竖胶囊；落地 `R_inner = max(4px, R_outer - pad)` 同心公式与严格胶囊白名单；移动端 `390px` 试穿预览条通过 `ResizeObserver` 实时同步高度，保障与共创抽屉 `>= 6px` 呼吸缝隙。
- **Apple Photos 相片叠堆与标注退队**：同地标多图聚合为单枚轻影拍立得相片叠堆（多图背面倾斜纸边 + 右上角计数，与角色同坐标自动避让），缩放分级收拢并将隐藏标注真正 `.remove()` 移出投影队列。
- **3D 地球 60fps 引擎与 WebGL2 着色器全栈提速**：
  - 开启 MapLibre 多核 Worker 池与 `prewarm()`；归一化 DEM 路径去重双份下载/解码并设 `minzoom: 5`；3D 建筑默认单 Pass 不透明绘制（`fill-extrusion-opacity: 1.0`，`minzoom: 13.5`）；3D 地形开关改用 `6.2 / 4.6` 迟滞回差并在静止后切换，消除跨越临界缩放的卡顿；
  - Windows 鼠标滚轮零延迟临界阻尼弹簧平滑缩放；交互期间局部冻结模糊滤镜与降级临时渲染 `pixelRatio` 停手 160ms 自动恢复高清；比例尺改纯 GPU `scaleX` 节流、缩放期暂停 3D 载具高频高程重算；
  - 星空零重绘 + `ResizeObserver` 尺寸缓存；大气与晨昏线升级 3 顶点全屏三角形 Ray-Sphere 解析光影渲染；战争迷雾升级增量预烘焙 `256×128` 球面 SDF 距离场纹理采样。

### 验证摘要
- 后端 Python 测试：核心与全量回归 100% PASS，`py_compile` 0 错
- 前端 `.mjs` 测试：全部 41 套前端测试套件（`148/148` tests）100% PASS，首屏静态启动闭包 `<= 450 KB`，全模块 `<= 1,200` 行，G1–G8 圆角/胶囊白名单与 AGPL-3.0 合规门禁全绿

---

## v1.0.0-beta.1 — 陪伴地图首个公开测试版

> **让任意 AI 伙伴真真实实活在一个有距离、有天气、有光阴、有小家的世界里。**
>
> 本版本是 **陪伴地图 · 通用世界引擎（`astrbot_plugin_map_companion`）** 面向社区发布的 **首个公开测试版（Public Beta）**，采用 **GNU AGPL-3.0** 开源协议，100% 角色中立、零硬依赖、本地优先，装上即可独立满血运行。

---

### 🌍 真 3D 矢量地球 × 轻量 2D 平面 × 零负载纯文字（三档渐进渲染）
- **完整 3D 地球（`full`）**：本地打包 MapLibre GL v5（零外链 CDN），支持 3D 立体建筑、实时太阳晨昏线与大气光晕、按需显现的跨城弧线与真实街道路网/铁路通勤动画（集成 FOSSGIS OSRM / Valhalla / BRouter 免费开源算路与本地 30 天缓存）；
- **轻量 2D 平面（`flat`）**：为核显笔记本与省电场景打造，保持丝滑交互与完整地标、天气、足迹体验；
- **纯文字陪伴模式（`text`）**：启动时 **0 字节加载地图引擎**、零显存占用，呈现优雅的双城时刻、天气、实时通勤进度与房间状态卡片，并可随时一键切回地图；
- **离线地球基座**：内置公有领域 Natural Earth 110m 矢量地球底图，支持可选挂载 `.pmtiles` / `.mbtiles` 开源离线包。

### 🏡 绘本建筑风室内空间 × 7 套通用世界模板 × 混合 AI 底图工作室
- **绘本建筑风 2D 温馨室内平面**：静态建筑墙体/门弧层与动态角色漫步层解耦分离，内置 16+ 家具建筑图元、随太阳高度角流动的窗光与窗外雨雪动效、多楼层切换与角色房间漫步；
- **7 套零成本开箱世界模板（`WorldPack v2`）**：现代暖光公寓、都市复式 Loft、江南古风雅院、青春校园与街区、海滨度假小屋、奇幻星象塔楼、移动陆行舰，支持 `.json` / `.worldpack.zip` 一键导入导出，也支持根据当前人设一键生成专属世界；
- **3 种底图模式自由切换**：矢量建筑手绘（零费用） / **AI 精绘底图工作室**（参考图生图、画布涂抹局部蒙版羽化改图、8 版本历史一键回退） / **自传底图**（魔数校验、EXIF 隐私剥离与拖拽锚点校准）。

### 🖼️ 「此刻场景」舞台 × 全域「点哪聊哪」 × 移动端场景灯箱
- **视觉小说式「此刻场景」**：同步呈现当前地点、天气、光影、心情与场景画作，支持 **定制重绘**（500 字高优先自定义补充与编图微调）、背景画作构图定位与双层光学暗幕（WCAG AA 对比度达 5.34–21:1）；
- **全域「点哪聊哪」**：点击任意地标、360° 开源街景（Panoramax / KartaView）或空间回忆胶囊即可轻声随聊；默认在地图内静谧回应并记录记忆（不刷私聊），也可一键切换同步至私聊；
- **移动端场景灯箱与原图直存**：支持双指/滚轮缩放与拖拽，移动端采用单行标题 + 独立关闭钮 + 底部居中毛玻璃操作胶囊排版，支持原生相册直存与浏览器优雅回退；
- **6 套纸感暖调与夜间主题**：`dawn`（无印纸感暖调）、`courtyard`（庭院青绿）、`dusk`（暮色琥珀）、`walnut`（胡桃木书房）、`night`（星夜蓝图）、`contrast`（高对比无障碍），全量使用设计令牌，零硬编码色值。

### 💌 3D 翻面「时光明信片」 & 🌅 「晴雨天光共鸣带」
- **纸感 3D 翻面时光明信片**：纯前端按需懒加载（+0 KB 首屏、0 额外对话 Token），可在旅途手账中冲印纸感明信片——正面展示场景画作或手绘微缩路径弧线、主题自适应双色地理邮戳与宋体抵达心声，丝滑 3D 翻面查看两城气温对照、1200×900 高清双头像联名邮票与真实回忆摘录，并支持一键保存相册；
- **晴雨天光共鸣带**：在纯文字与双城视图呈现 52px 双城实时天光渐变丝带与千分位距离，当触发「两城同雨 / 同赏日落 / 显著温差 / 刚落地报平安」时浮现暖光共鸣徽章，轻点即可带着天光语境唤起轻语；
- **实时出行 ETA 进度弧 HUD**：全仓统一步行/骑行/驾车/打车/公交/轨交/列车/航班/轮渡交通图标，移动端自动避让右侧浮控轨，同频时区模式清晰标注「同频」。

### 🔌 纯选装零侵入 `CEP v1` 陪伴生态联动
- **独立可满血**：不依赖任何其他插件即可完整运行地图、室内空间、世界工坊、场景绘景与全部 **15 个内置对话工具**（附带 `world-architect` Skill，所有工具均可逐项开关）；
- **合体更惊艳**：通过标准 **CEP v1（Companion Extension Protocol）** 五大通用钩子，可零侵入热插拔联动陪伴主插件、记忆伴侣插件与 Android 陪伴空间 App——支持权威日程/房间/天气同源同步、手机此刻照片零延迟自动钉图、实时出行 ETA 与 Wi-Fi 语义锚点静置省电、空间回忆胶囊双向召回，以及 OKLCH 令牌级零重载实时换肤；
- **卸载零残留**：热停用或卸载地图时自动干净反注册全部钩子并释放会话，不影响宿主与其他插件运行。

### 🧩 AstrBot `4.30+` & `4.29` 原生双兼容
- 全面适配原版 **AstrBot `4.30+`** 与 **`4.29`**（向下兼容 `>=4.24.2`），元数据与内置独立页面（`pages/陪伴地图/index.html`）在两代 AstrBot 上均实现 **0 告警原生加载**；
- 同时支持 AstrBot Dashboard 内嵌页面与独立本地 Web 预览两种访问模式。

### 🔒 零云端、纯本地隐私优先 & 开源合规
- **零公网默认暴露**：独立 Web 服务默认仅监听 `127.0.0.1:18768`，自动生成 256-bit 随机访问令牌（`0600` 权限）与 `HttpOnly; SameSite=Strict` 会话 Cookie，执行严格回环 CORS 白名单与多层路径穿越防护；临时公网隧道默认关闭；
- **数据完全本地化**：世界数据、空间记忆、画作与缓存均保存在本机 SQLite 与本地目录，零第三方云端账号、零外链前端 CDN；
- **群聊与定位隐私铁壁**：实时位置、跨城距离、私密回忆与照片严格限定私聊/主人视角，群聊自动脱敏并收敛重型/私密工具；Wi-Fi 锚点仅保留语义类别，绝不采集或透传原始 SSID / BSSID / MAC；
- **开源协议与归属透明**：本插件采用 **[GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE)** 开源发布；所有内置开源库与公开地理数据源归属详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)，严守商业瓦片零落盘原则。

---

> 💬 **公开测试版反馈**：欢迎在 GitHub Issues 反馈使用体验、兼容问题或世界模板创意！
