/**
 * 陪伴地图 v2.4 · 生态标准 6 层全局搜索索引引擎与设置单一真相源注册表
 * ----------------------------------------------------------------------------
 * 零依赖中文 + 拼音全拼/首字母 + 双向同义词模糊匹配（< 3ms）：
 *   Layer 1 (view)     : 地图与视角（3D 建筑 / 卫星地球 / 实景夜景 / 矢量手绘 / 全球视角 / 迷雾 / 沉浸大图 / 定位 TA / 我的位置）
 *   Layer 2 (world)    : 世界与地标（实时地标、城市、平滑飞越并高亮）
 *   Layer 3 (indoor)   : 室内空间 / 楼层 / 房间 / 家具（直达楼层与房间并高亮互动家具）
 *   Layer 4 (album)    : 旅途手账与场景记录（手账明信片、地点照片钉、记忆胶囊）
 *   Layer 5 (workshop) : 工坊与快捷操作（软装与户型工坊 / 世界工坊 / 上传地图 / AI 识图 / 导出世界包 / 过去陪伴 / 重新绘景 / 独立全屏页）
 *   Layer 6 (settings) : 全部设置项（单一真相源注册表 — 100% 覆盖设置弹窗，零死链！）
 */

import {
  HOST_SCHEMA_SETTINGS_CATALOG,
  LOCAL_REGISTRY_SCHEMA_KEYS,
  mergeRemoteSettingsCatalog,
  resolveSettingByConfigPath,
} from "./settings-schema-catalog.js";

export { HOST_SCHEMA_SETTINGS_CATALOG, LOCAL_REGISTRY_SCHEMA_KEYS, resolveSettingByConfigPath };

export const SEARCH_LAYERS = Object.freeze([
  { id: "all", label: "全部", icon: "✦" },
  { id: "view", label: "地图与视角", icon: "🗺️" },
  { id: "world", label: "世界与地标", icon: "📍" },
  { id: "indoor", label: "室内与家具", icon: "🏠" },
  { id: "album", label: "手账与记录", icon: "📮" },
  { id: "workshop", label: "工坊与操作", icon: "🛠️" },
  { id: "settings", label: "全部设置项", icon: "⚙️" },
]);

/**
 * 单一真相源：设置面板 `#modal-settings` 全部交互设置项注册表。
 * 自动化 Node 测试会扫描 `index.html` 中 `#modal-settings` 的全部控件，校验 100% 覆盖与 0 死目标。
 */
export const SETTINGS_SEARCH_REGISTRY = Object.freeze([
  {
    id: "setting:perf_tuner",
    targetId: "btn-open-perf-tuner",
    icon: "⚡",
    action: { type: "open_perf_tuner" },
    title: "性能调优 & 帧率浮窗（五档预设 / 3D 建筑 / 清晰度 / 渲染档位）",
    subtitle: "硬件体检 · 自动 / 省电 / 平衡推荐 / 高性能 / 兼容 · 3D 建筑、高清清晰度、渲染档位与实时帧率浮窗",
    keywords: [
      "性能调优", "性能", "画质", "清晰度", "分辨率", "hidpi", "dpr", "最大渲染像素比", "像素比",
      "3d建筑", "fps", "fps浮窗", "帧率", "流畅度", "卡顿", "发糊", "模糊",
      "五档预设", "平衡推荐", "balanced", "turbo", "eco", "compat", "硬件体检",
      "渲染档位", "render_tier", "纯文字模式", "perf_tuner", "performance",
    ],
  },
  {
    id: "setting:expansion_hub",
    targetId: "btn-open-expansion-hub",
    icon: "🧩",
    action: { type: "open_expansion_hub" },
    title: "拓展包中心（离线地图包 & 路网拓展）",
    subtitle: "浏览与安装可选离线地图、3D 建筑与路网拓展包 · 断点续传 & 离线导入",
    keywords: [
      "拓展包中心", "拓展包", "扩展包", "离线地图拓展包", "路网拓展", "断点续传", "离线导入",
      "expansion_hub", "expansion", "packs",
    ],
  },
  {
    id: "setting:weather_sync_mode",
    targetId: "settings-weather-sync-mode",
    icon: "🌦️",
    title: "天气同步策略与实况诊断（陪伴小屋 ↔ 地图）",
    subtitle: "自动匹配同城陪伴天气 / 始终跟随陪伴小屋天气 / 独立免费 Open-Meteo 实况 + 一键测试同步",
    keywords: [
      "天气同步", "陪伴天气", "同步小屋天气", "天气不更新", "天气不同步", "调天气", "天气设置",
      "实况天气", "高德天气", "免费天气", "open_meteo", "weather_sync_mode", "follow_companion", "auto_match",
    ],
  },
  {
    id: "setting:theme",
    targetId: "settings-theme-grid",
    title: "6 套官方美术主题外观",
    subtitle: "晨雾 / 庭院 / 暮色 / 夜读 / 深林 / 高对比（与陪伴小屋完全同源）",
    keywords: [
      "主题", "外观", "配色", "6套主题", "官方主题",
      "晨雾", "庭院", "暮色", "夜读", "深林", "高对比", "深色", "浅色",
      "dawn", "courtyard", "dusk", "night", "walnut", "contrast", "theme",
    ],
  },
  {
    id: "setting:auto_follow_cottage",
    targetId: "settings-auto-follow-cottage",
    title: "自动跟随陪伴小屋主题",
    subtitle: "自动继承陪伴主插件当前外观，切换陪伴小屋主题时实时同步地图与室内配色",
    keywords: [
      "跟随陪伴小屋主题", "自动跟随陪伴小屋主题", "跟随陪伴小屋", "跟随小屋", "自动跟随主题", "同步主题",
      "auto_follow_cottage", "follow_cottage", "ui_theme", "theme",
    ],
  },
  {
    id: "setting:engine_tier",
    targetId: "settings-engine-tier",
    title: "真实地球地图模式",
    subtitle: "自动优选 / 免费 3D / 国内直连（高德·天地图）/ 谷歌实景 3D / 离线手绘",
    keywords: ["地图模式", "地球模式", "国内直连", "高德", "天地图", "离线手绘", "免费3D", "engine"],
  },
  {
    id: "setting:offline_packs",
    targetId: "settings-offline-packs-section",
    focusId: "btn-toggle-offline-panel",
    expandOfflinePanel: true,
    title: "离线地图包管理（自然地球与本地离线地图包）",
    subtitle: "内置自然地球零下载可用，支持下载全球/城市 3D 建筑离线包或挂载本地离线地图档案",
    keywords: ["离线地图包管理", "离线地图", "离线包", "自然地球", "pmtiles", "mbtiles", "断网地图", "3d建筑包", "offline"],
  },
  {
    id: "setting:offline_packs_dir",
    targetId: "settings-offline-packs-section",
    focusId: "offline-packs-dir-input",
    expandOfflinePanel: true,
    title: "离线存放目录",
    subtitle: "自定义离线地图包存放目录（可设至 D 盘节省系统盘空间）",
    keywords: ["离线存放目录", "离线目录", "存储目录", "d盘", "offline_packs_dir", "dir"],
  },
  {
    id: "setting:offline_auto_fallback",
    targetId: "settings-offline-packs-section",
    focusId: "offline-auto-fallback-toggle",
    expandOfflinePanel: true,
    title: "离线自动回退",
    subtitle: "网络受阻或断网时自动无缝切换至离线 3D 自然地球",
    keywords: ["离线自动回退", "断网自动切换", "自动回退", "断网兜底", "offline_auto_fallback", "fallback"],
  },
  {
    id: "setting:realism",
    targetId: "settings-realism",
    title: "通勤拟真度档位",
    subtitle: "1 意境轻享档 / 2 标准生活档 / 3 硬核拟真档",
    keywords: ["通勤", "拟真度", "轻享档", "标准档", "硬核档", "realism"],
  },
  {
    id: "setting:default_map_style",
    targetId: "settings-default-map-style",
    title: "默认打开的地图样式",
    subtitle: "3D 建筑 / 卫星地球 / 实景夜景 / 矢量手绘",
    keywords: ["默认样式", "默认地图", "3D建筑", "卫星地球", "实景夜景", "矢量手绘", "style"],
  },
  {
    id: "setting:route_line_mode",
    targetId: "settings-route-line-mode",
    title: "路线连线样式（3D 凌空光弧 / 贴地透视 / 悬停升弧 / 导航按需）",
    subtitle: "切换 3D 抛物线凌空光弧、贴地透视路线、悬停升弧或仅导航按需显示模式",
    keywords: ["路线连线样式", "路线样式", "3d光弧", "凌空光弧", "光弧", "贴地透视", "悬停升弧", "导航按需", "连线", "route_line_mode", "arc_3d", "nav_on_demand"],
  },
  {
    id: "setting:onboarding_tour",
    targetId: "btn-replay-onboarding-tour",
    title: "重新播放新手引导",
    subtitle: "重新开启 6 步交互式聚光灯新手导览（3D 地球 / 光弧 / 场景 / 室内 / 搜索 / 离线包）",
    keywords: ["新手引导", "重新播放新手引导", "使用引导", "功能导览", "教程", "帮助", "onboarding", "tour"],
  },
  {
    id: "setting:world_familiarity",
    targetId: "settings-world-familiarity",
    title: "世界熟知度与防剧透迷雾",
    subtitle: "全部熟知 / 大致熟知 / 未知探索（到站自动点亮）",
    keywords: ["熟知度", "防剧透", "迷雾", "未知探索", "fog", "familiarity"],
  },
  {
    id: "setting:plugin_icon",
    targetId: "settings-brand-icon-section",
    title: "左上角插件图标",
    subtitle: "上传自定义左上角插件图标或恢复内置默认图标",
    keywords: ["左上角插件图标", "插件图标", "自定义图标", "恢复默认图标", "icon"],
  },
  {
    id: "setting:char_avatar_mode",
    targetId: "settings-avatar-mode",
    title: "角色头像来源模式",
    subtitle: "自动同步陪伴插件角色头像 / 使用自定义头像上传",
    keywords: ["角色头像", "伙伴头像", "自动同步头像", "上传头像", "avatar"],
  },
  {
    id: "setting:char_avatar_url",
    targetId: "settings-avatar-url",
    title: "角色自定义头像链接",
    subtitle: "填写角色自定义外部 HTTPS 头像图片地址",
    keywords: ["头像链接", "自定义头像链接", "角色图片地址", "url"],
  },
  {
    id: "setting:user_avatar_mode",
    targetId: "settings-user-avatar-mode",
    title: "用户头像设置（「你」）",
    subtitle: "自动同步 QQ 头像 / 上传自定义头像 / 文字徽标「你」",
    keywords: ["用户头像", "我的头像", "QQ头像", "自动同步QQ头像", "文字徽标", "你", "user_avatar"],
  },
  {
    id: "setting:proxy_url",
    targetId: "settings-proxy-url",
    title: "系统代理地址",
    subtitle: "配置 HTTP / SOCKS5 代理加速海外 3D 地球、卫星图与天气",
    keywords: ["系统代理", "代理地址", "http代理", "socks5", "梯子", "网络加速", "proxy"],
  },
  {
    id: "setting:clear_proxy",
    targetId: "settings-clear-proxy",
    title: "清除已保存的代理地址",
    subtitle: "已有代理时可以勾选，保存后清除",
    keywords: ["移除代理", "删除代理", "clear_proxy"],
  },
  {
    id: "setting:proxy_bypass",
    targetId: "settings-proxy-bypass",
    title: "代理直连白名单",
    subtitle: "配置国内域名与本机地址直连白名单（高德 / localhost）",
    keywords: ["直连白名单", "代理白名单", "高德直连", "bypass"],
  },
  {
    id: "setting:google3d_fuse",
    targetId: "btn-test-google3d",
    title: "谷歌照片级实景 3D 月度安全熔断仪",
    subtitle: "查看本月会话配额并测试开启实景 3D 会话（800 次硬熔断保护）",
    keywords: ["谷歌3D", "照片级3D", "安全熔断仪", "配额", "会话", "google3d"],
  },
  {
    id: "setting:model_config",
    targetId: "settings-model-config-section",
    title: "模型配置（按任务分派）",
    subtitle: "为场景提示词润色、人设生世界、AI 识图与生图后端独立指定模型",
    keywords: ["模型配置", "任务模型路由", "模型", "provider", "llm", "models"],
  },
  {
    id: "setting:llm_scene_prompt",
    targetId: "settings-llm-scene-prompt",
    title: "场景提示词润色/翻译模型",
    subtitle: "指定「此刻场景」中文画面需求润色与翻译使用的 AstrBot 文本模型",
    keywords: ["场景提示词", "提示词模型", "提示词润色", "翻译模型", "llm_provider_scene_prompt", "prompt_llm"],
  },
  {
    id: "setting:llm_world_gen",
    targetId: "settings-llm-world-gen",
    title: "人设生成世界 / 室内户型 AI 改造模型",
    subtitle: "指定从人设一键生成专属世界与室内户型 AI 改造使用的文本模型",
    keywords: ["人设生世界模型", "户型改造模型", "世界生成模型", "llm_provider_world_gen", "world_gen"],
  },
  {
    id: "setting:vision_map_analyze",
    targetId: "settings-vision-map-analyze",
    title: "地图 AI 识图标注模型",
    subtitle: "指定自定义手绘/奇幻地图自动识图标注地标使用的视觉模型",
    keywords: ["识图模型", "多模态", "视觉模型", "vision_provider_map_analyze", "vision"],
  },
  {
    id: "setting:image_backend_pref",
    targetId: "settings-image-backend-pref",
    title: "场景生图后端偏好",
    subtitle: "选择自动、陪伴原生生图或独立兼容接口",
    keywords: ["生图后端", "绘图后端", "image_backend_preference"],
  },
  {
    id: "setting:companion_image_route",
    targetId: "settings-companion-image-route",
    title: "陪伴生图路线偏好（NAI / 在线生图）",
    subtitle: "联动陪伴主插件时独立选择生图路线，留空跟随陪伴全局队列",
    keywords: ["陪伴生图路线", "生图路线", "NAI", "在线生图", "companion_image_route", "preferred_route"],
  },
  {
    id: "setting:custom_image_url",
    targetId: "settings-custom-image-url",
    title: "AI 精绘底图生图接口地址",
    subtitle: "可选填写独立生图接口地址，留空自动复用陪伴/绘图插件",
    keywords: ["生图接口", "精绘底图接口", "生图地址", "ai生图", "image_url"],
  },
  {
    id: "setting:custom_image_key",
    targetId: "settings-custom-image-key",
    title: "AI 精绘生图服务密钥",
    subtitle: "配置独立生图服务密钥（留空保持不变，支持脱敏状态与显式清除）",
    keywords: ["生图密钥", "接口密钥", "api密钥", "key"],
  },
  {
    id: "setting:clear_custom_image_key",
    targetId: "settings-clear-custom-image-key",
    title: "清除已保存的生图密钥",
    subtitle: "勾选后保存将清除本地已存储的独立生图 API Key",
    keywords: ["清除生图密钥", "移除密钥", "删除密钥", "clear_custom_image_api_key"],
  },
  {
    id: "setting:custom_image_model",
    targetId: "settings-custom-image-model",
    title: "AI 精绘生图模型名称",
    subtitle: "指定室内户型与手绘地图精绘使用的生图模型名称",
    keywords: ["生图模型", "模型名称", "画图模型", "model"],
  },
  {
    id: "setting:home_city",
    targetId: "settings-home-city",
    title: "你所在的城市",
    subtitle: "设置你所在城市用于显示跨城距离与时差弧线",
    keywords: ["所在城市", "我的城市", "距离弧线", "city"],
  },
  {
    id: "setting:home_confirm",
    targetId: "settings-home-confirm",
    title: "确认自填坐标和时区",
    subtitle: "手动填写常驻城市时核对位置",
    keywords: ["手填城市", "确认坐标"],
  },
  {
    id: "setting:home_tz",
    targetId: "settings-home-tz",
    title: "你的时区",
    subtitle: "设置你的标准时区（默认 Asia/Shanghai）",
    keywords: ["我的时区", "时区", "timezone", "tz"],
  },
  {
    id: "setting:role_tz_mode",
    targetId: "settings-role-tz-mode",
    title: "角色作息时区策略",
    subtitle: "同频陪伴（跟随我的时区）/ 按城市真实时区",
    keywords: ["作息时区", "同频陪伴", "真实时区", "时差", "role_tz"],
  },
  {
    id: "setting:home_lat",
    targetId: "settings-home-lat",
    title: "你的纬度坐标",
    subtitle: "自定义你的固定纬度（用于距离弧线起点）",
    keywords: ["纬度", "坐标", "我的位置", "lat"],
  },
  {
    id: "setting:home_lng",
    targetId: "settings-home-lng",
    title: "你的经度坐标",
    subtitle: "自定义你的固定经度（用于距离弧线起点）",
    keywords: ["经度", "坐标", "我的位置", "lng"],
  },
  {
    id: "setting:auto_scene_art",
    targetId: "settings-auto-scene-art",
    title: "自动绘制此刻场景",
    subtitle: "开启后打开此刻场景无缓存或地点/房间/心境切换时后台安静绘景（默认关闭省额度）",
    keywords: ["自动绘制此刻场景", "自动绘景", "自动生图", "自动场景图", "此刻场景", "scene_auto_generate", "auto_art"],
  },
  {
    id: "setting:scene_auto_cooldown",
    targetId: "settings-scene-auto-cooldown",
    title: "自动绘景最短间隔（分钟）",
    subtitle: "两次自动绘制此刻场景之间的最短冷却间隔（5～720 分钟，默认 30 分钟）",
    keywords: ["自动绘景最短间隔", "绘景间隔", "自动绘景冷却", "冷却间隔", "scene_auto_generate_cooldown_minutes", "cooldown"],
  },
  {
    id: "setting:scene_auto_daily_limit",
    targetId: "settings-scene-auto-daily-limit",
    title: "每日自动绘景上限",
    subtitle: "每日允许自动绘制此刻场景的最大次数限制（1～50 次，默认 8 次）",
    keywords: ["每日自动绘景上限", "每日上限", "绘景上限", "次数上限", "scene_auto_generate_daily_limit", "daily_limit"],
  },
  {
    id: "setting:scene_auto_decision_gate",
    targetId: "settings-scene-auto-decision-gate",
    title: "自动绘景防重复省流开关",
    subtitle: "自动过滤微小变化节省生图额度（与陪伴小屋 Laya 控制中心互通）",
    keywords: ["绘景前置判定", "省流过滤", "视觉变化门控", "绘景防抖", "Laya", "scene_auto_decision_gate", "autonomy.scene_auto_decision_gate"],
  },
  {
    id: "setting:auto_photo_on_arrival",
    targetId: "settings-auto-photo-on-arrival",
    title: "到达地点自动留影",
    subtitle: "跨地点抵达新地标时自动拍一张此刻实景并钉入地点照片钉（默认关闭）",
    keywords: ["到达留影", "自动留影", "到达地点自动留影", "留影", "自主留影", "拍照", "打卡", "照片钉", "auto_photo", "auto_photo_on_arrival"],
  },
  {
    id: "setting:autonomous_photo_share_mode",
    targetId: "settings-autonomous-photo-share-mode",
    title: "角色自主留影与分享策略",
    subtitle: "自主留影并择机发给用户 / 仅静默留影钉入地图 / 关闭自主留影",
    keywords: ["自主留影", "留影分享", "角色自主分享", "到达留影", "留影", "主动发照", "静默留影", "留影策略", "proactive_budget", "pin_only", "autonomous_photo_share_mode"],
  },
  {
    id: "setting:autonomous_photo_daily_limit",
    targetId: "settings-autonomous-photo-daily-limit",
    title: "每日自主留影上限（次）",
    subtitle: "限制每日角色自主留影的最大次数（1～20 次，默认 2 次）",
    keywords: ["留影上限", "每日自主留影上限", "自主留影次数", "留影", "拍照上限", "autonomous_photo_daily_limit"],
  },
  {
    id: "setting:autonomous_photo_cooldown",
    targetId: "settings-autonomous-photo-cooldown",
    title: "自主留影冷却间隔（分钟）",
    subtitle: "两次自主留影之间的最短冷却间隔（10～1440 分钟，默认 120 分钟）",
    keywords: ["留影冷却", "自主留影冷却间隔", "留影间隔", "留影", "拍照冷却", "autonomous_photo_cooldown_minutes", "cooldown"],
  },
  {
    id: "setting:enable_art_vision_review",
    targetId: "settings-enable-art-vision-review",
    title: "生图多模态视觉自审门控",
    subtitle: "自动审查此刻场景图与 2D 室内精绘底图是否偏题或错位，不合规时自动微调重绘（无视觉模型自动放行）",
    keywords: ["视觉自审", "生图审查", "门控", "多模态审查", "重绘", "enable_art_vision_review", "vision_review"],
  },
  {
    id: "setting:enable_online_routing",
    targetId: "settings-enable-online-routing",
    title: "真实街道路网与多式联运导航",
    subtitle: "开启后使用真实街道、电车/地铁及跨城机场-机场联运路径规划并持久化至本地缓存",
    keywords: ["街道路网", "真实导航", "路线规划", "多式联运", "机场航线", "enable_online_routing", "routing"],
  },
  {
    id: "setting:lite_mode",
    targetId: "settings-lite-mode",
    title: "低功耗省电渲染模式",
    subtitle: "降低画布倍率与连续粒子动画，适合旧手机或省电场景",
    keywords: ["低功耗", "省电模式", "性能模式", "旧手机", "卡顿", "lite"],
  },
  {
    id: "setting:reset_defaults",
    targetId: "btn-settings-reset-defaults",
    title: "恢复默认设置",
    subtitle: "一键将主题、地图模式、代理与头像模式还原为初始推荐值",
    keywords: ["恢复默认", "重置设置", "还原", "reset"],
  },
]);

// ==================== 紧凑零依赖拼音表（含多音字） ====================

const PINYIN_GROUPS = {
  a: "阿啊", ai: "埃爱矮艾", an: "安暗按岸案", ao: "奥澳熬",
  ba: "八吧把爸巴", bai: "白百摆柏", ban: "伴半版板搬班", bang: "帮榜绑", bao: "保包宝报抱",
  bei: "北备背贝倍", ben: "本奔", bi: "比壁币笔避", bian: "变编边便", biao: "标表",
  bie: "别", bin: "滨宾", bing: "冰并屏柄", bo: "博波玻播泊", bu: "不步布部补",
  cai: "彩才材菜采", can: "参餐残", cang: "仓苍藏", cao: "草操槽", ce: "侧测策册",
  ceng: "层曾", cha: "茶查差插察", chai: "拆", chan: "产禅", chang: "长常场唱厂畅",
  chao: "朝潮抄超", che: "车撤澈", chen: "晨沉陈尘", cheng: "城成程承橙", chi: "吃持尺池迟",
  chong: "重充冲宠", chou: "抽愁筹", chu: "出初厨处储除", chuan: "传穿船川串", chuang: "窗床创",
  chui: "吹垂", chun: "春纯", ci: "此词次瓷", cong: "从丛聪", cu: "粗促", cui: "翠催脆", cun: "存村寸", cuo: "错措",
  da: "大打答达搭", dai: "代带待袋戴", dan: "单但淡蛋丹", dang: "档当党挡荡", dao: "到道导岛倒刀",
  de: "的得德", deng: "灯登等凳", di: "地底低第抵滴堤", dian: "点电店典垫巅", diao: "调雕掉吊",
  die: "叠蝶", ding: "定顶钉订", dong: "东冬动懂栋洞", dou: "都豆斗", du: "度都读独堵杜",
  duan: "端段短断", dui: "对队堆", dun: "顿盾", duo: "多朵躲",
  e: "额俄鹅", en: "恩", er: "二儿耳而尔",
  fa: "发法乏罚", fan: "翻繁返反范凡饭", fang: "房方放访仿坊", fei: "飞非费肥废",
  fen: "分份粉氛", feng: "风丰峰封凤蜂", fou: "否", fu: "复副服扶福幅府符附浮俯",
  gai: "改概盖该", gan: "感干甘赶敢", gang: "港岗刚钢", gao: "高告稿糕", ge: "个格歌哥各隔阁",
  gei: "给", gen: "根跟", geng: "更耕梗", gong: "工公宫功共供拱", gou: "构购沟够",
  gu: "古固故谷鼓骨", gua: "挂瓜", guai: "乖拐", guan: "观关馆官惯冠", guang: "光广逛",
  gui: "规归桂贵轨闺", gun: "滚", guo: "国果过锅郭",
  hai: "海孩还害", han: "汉寒含涵喊", hang: "航行", hao: "好号毫豪", he: "和合河核荷盒鹤喝",
  hei: "黑", hen: "很痕", heng: "横衡恒", hong: "红宏洪烘虹", hou: "后候厚猴",
  hu: "户湖护呼弧互琥胡糊", hua: "画花华化划话滑", huai: "怀坏淮", huan: "换环还缓欢幻",
  huang: "黄皇煌晃", hui: "回绘会徽灰惠辉汇", hun: "浑混婚", huo: "活火或伙获货",
  ji: "记际极集级基机即季寄己技既计纪迹几击激", jia: "家加架佳假价驾",
  jian: "建间件简见剑渐健兼剪检", jiang: "江将讲降奖", jiao: "角交教较胶脚轿焦",
  jie: "界街节接结解介借姐", jin: "进今近金仅尽巾紧锦", jing: "景静精经京境镜净敬惊",
  jiu: "旧九久就酒救究", ju: "居局具聚距剧句举", juan: "卷绢", jue: "觉绝角决掘", jun: "均军君峻",
  ka: "卡咖", kai: "开凯慨", kan: "看刊勘", kang: "康抗", kao: "考靠烤", ke: "可客科刻课颗壳",
  ken: "肯", kong: "空控孔", kou: "口扣", ku: "库苦酷", kua: "跨夸", kuai: "快块",
  kuan: "宽款", kuang: "框矿况旷", kui: "亏窥", kun: "困昆", kuo: "扩括阔",
  la: "拉啦蜡", lai: "来莱", lan: "蓝兰览栏缆懒", lang: "浪朗廊", lao: "老劳落",
  le: "乐了", lei: "类雷泪累", leng: "冷棱", li: "里理立力丽离历粒礼例利梨璃",
  lian: "连联脸莲练炼帘恋", liang: "亮两凉量梁粮良", liao: "料聊辽疗", lie: "列烈猎",
  lin: "林临邻淋", ling: "灵零领岭令铃凌", liu: "流留六柳琉", long: "龙隆笼", lou: "楼漏",
  lu: "路录露绿炉陆鹿庐", luan: "乱", lun: "轮论", luo: "落罗络螺洛", lv: "旅绿律滤铝", lve: "略",
  ma: "码马妈麻吗", mai: "脉买迈麦", man: "满慢漫曼", mang: "忙茫盲", mao: "猫毛帽貌锚",
  mei: "美每梅媒枚眉煤魅", men: "门们闷", meng: "梦蒙萌猛", mi: "密秘迷米觅蜜",
  mian: "面棉眠免", miao: "秒描妙庙瞄", mie: "灭", min: "民敏", ming: "明名命鸣",
  mo: "模默墨摩末膜磨魔", mou: "某谋", mu: "木目幕暮慕母",
  na: "那拿娜纳", nai: "奶耐", nan: "南男难", nang: "囊", nao: "脑闹", ne: "呢",
  nei: "内", nen: "嫩", neng: "能", ni: "你拟泥尼妮", nian: "年念粘", niang: "娘酿",
  niao: "鸟", nie: "捏", nin: "您", ning: "宁凝", niu: "牛扭钮", nong: "农浓弄", nu: "努怒", nuan: "暖", nuo: "诺", nv: "女",
  ou: "欧偶藕",
  pa: "怕爬", pai: "拍排派牌", pan: "盘判攀畔", pang: "旁胖", pao: "跑泡炮袍",
  pei: "陪配培佩", pen: "喷盆", peng: "朋棚蓬鹏碰", pi: "批皮匹脾僻", pian: "片偏篇",
  piao: "飘漂票", pin: "品频拼", ping: "平屏评瓶萍坪", po: "坡破泊珀", pu: "谱铺普朴瀑",
  qi: "起气期器奇其七齐启栖棋漆", qia: "恰", qian: "前千浅签迁潜铅钱", qiang: "强墙抢枪",
  qiao: "桥巧悄敲乔翘", qie: "切且", qin: "琴亲勤沁", qing: "轻清晴情青请倾庆", qiong: "琼穷",
  qiu: "秋球求丘", qu: "区去取趣曲驱", quan: "全权泉圈券", que: "确缺雀却", qun: "群裙",
  ran: "然燃染", rang: "让", rao: "绕饶", re: "热惹", ren: "人任认忍韧仁", reng: "仍",
  ri: "日", rong: "容融荣绒", rou: "柔肉", ru: "入如乳", ruan: "软", rui: "瑞锐", run: "润", ruo: "若弱",
  sa: "萨洒撒", sai: "赛塞", san: "三散伞", sang: "桑", sao: "扫", se: "色涩瑟", sen: "森",
  sha: "沙纱厦杀", shai: "晒筛", shan: "山闪善删扇杉", shang: "上商赏尚", shao: "少稍烧梢勺",
  she: "设社舍摄射涉", shen: "深身神申审慎什", sheng: "生声省升胜盛剩",
  shi: "实室时视式市世事是示识试诗石史使始师拾施湿十", shou: "手收首守售受瘦",
  shu: "书树数属舒束熟疏署术竖", shua: "刷", shuai: "率帅", shuang: "双爽霜", shui: "水睡税谁",
  shun: "顺瞬", shuo: "说硕", si: "四思丝私司似斯死", song: "松送宋诵", sou: "搜",
  su: "素速宿塑苏诉俗", suan: "算酸", sui: "随岁碎穗", sun: "损孙", suo: "所锁缩索",
  ta: "她他它塔踏榻", tai: "台太态泰苔", tan: "谈探摊坛弹炭毯滩", tang: "堂塘汤糖躺",
  tao: "陶套桃涛逃讨", te: "特", teng: "藤腾", ti: "体提题梯替", tian: "天田添甜填",
  tiao: "条调跳挑眺", tie: "贴铁帖", ting: "庭厅听亭停挺", tong: "同通统铜桐桶痛",
  tou: "头透投偷", tu: "图土途涂突", tuan: "团", tui: "退推腿", tun: "吞", tuo: "托拖拓妥",
  wa: "瓦挖娃", wai: "外", wan: "万完晚湾玩碗弯腕", wang: "网往望王忘旺",
  wei: "位微维围为卫味唯纬未尾伟", wen: "文温问闻纹稳吻", weng: "翁", wo: "我卧握窝",
  wu: "屋无雾物五午乌务舞武",
  xi: "西喜细系戏夕溪稀息希习席洗悉晰", xia: "下夏峡霞狭", xian: "现线先显限仙闲鲜县弦",
  xiang: "像向象相想乡香享箱项祥", xiao: "小校笑效消宵晓销", xie: "写协斜鞋谢些携",
  xin: "新心信欣芯辛", xing: "星行形性兴幸醒型", xiong: "雄熊胸", xiu: "休修秀袖",
  xu: "虚续序需许徐絮", xuan: "选旋悬宣轩", xue: "雪学穴血", xun: "寻巡讯训迅",
  ya: "雅亚压芽鸦", yan: "研验演眼沿烟岩颜炎言盐延艳檐", yang: "阳样洋养央扬仰",
  yao: "邀要遥摇药耀腰", ye: "夜页野叶业也冶", yi: "一以移意已依艺宜易椅忆遗异仪译驿",
  yin: "音印因隐引银阴饮", ying: "影映应盈硬英营迎樱", yong: "用永拥勇泳咏",
  you: "游有友右优邮由油悠幽", yu: "语与域宇寓雨育预玉羽遇余鱼于", yuan: "元原院圆远园源缘愿",
  yue: "月越阅约悦乐岳", yun: "云运韵匀晕",
  za: "杂", zai: "在再载灾", zan: "暂赞", zang: "藏脏", zao: "早造燥灶噪",
  ze: "则择泽责", zen: "怎", zeng: "增赠", zha: "扎闸", zhai: "宅窄摘斋",
  zhan: "站展占战栈绽", zhang: "张掌章账丈障", zhao: "照找招朝兆罩", zhe: "这者折遮哲",
  zhen: "真镇阵珍振针诊帧", zheng: "正整政证争征症", zhi: "置址知之直制指至质纸值织致执支智止",
  zhong: "中重种钟众忠终", zhou: "周州洲昼舟轴", zhu: "住主柱注助筑著竹珠驻",
  zhuan: "转专砖撰", zhuang: "装状庄撞妆", zhui: "追坠缀", zhun: "准", zhuo: "桌捉卓拙",
  zi: "自字子紫资姿", zong: "总纵综宗棕", zou: "走奏", zu: "组足阻祖族", zuan: "钻", zui: "最嘴醉", zun: "尊", zuo: "作坐左座做昨",
};

const POLYPHONES = {
  重: ["chong", "zhong"], 调: ["tiao", "diao"], 行: ["xing", "hang"],
  长: ["chang", "zhang"], 还: ["huan", "hai"], 传: ["chuan", "zhuan"],
  乐: ["le", "yue"], 藏: ["cang", "zang"], 省: ["sheng", "xing"],
  模: ["mo", "mu"], 地: ["di", "de"], 度: ["du", "duo"], 觉: ["jue", "jiao"],
};

let _charToPinyin = null;
function getCharToPinyin() {
  if (_charToPinyin) return _charToPinyin;
  _charToPinyin = Object.create(null);
  for (const [py, chars] of Object.entries(PINYIN_GROUPS)) {
    for (const ch of chars) _charToPinyin[ch] = py;
  }
  return _charToPinyin;
}

const SYNONYM_GROUPS = [
  ["3d建筑", "3d", "立体建筑", "建筑", "vector3d", "矢量建筑"],
  ["卫星地球", "卫星", "卫星图", "实景卫星", "satellite", "影像"],
  ["实景夜景", "夜景", "黑大理石", "夜空", "night", "nasa"],
  ["矢量手绘", "手绘地图", "插画地图", "自定义地图", "vector", "custom"],
  ["离线地图包管理", "离线地图", "离线包", "离线地球", "自然地球", "pmtiles", "mbtiles", "离线存放目录", "离线自动回退", "断网", "offline"],
  ["全球视角", "太空视角", "地球仪", "全景", "globe", "overview"],
  ["迷雾", "认知迷雾", "探索迷雾", "防剧透", "fog"],
  ["沉浸大图", "宽屏", "收起侧栏", "expand"],
  ["独立全屏页", "独立页", "全屏", "新标签页", "弹窗", "standalone", "fullscreen", "popout"],
  ["定位ta", "定位伙伴", "找到她", "伙伴位置", "locate"],
  ["我的位置", "手机定位", "我的坐标", "me", "user"],
  ["软装与户型工坊", "软装", "家具", "地板", "户型", "装修", "studio"],
  ["世界工坊", "工坊", "模板", "建世界", "workshop"],
  ["上传地图", "自传底图", "上传底图", "upload"],
  ["ai识图", "识图", "自动标注", "视觉识别", "vision"],
  ["导出世界包", "导出", "分享世界", "压缩包", "世界文件", "export", "worldpack"],
  ["过去陪伴", "陪伴", "同行", "并肩", "join"],
  ["重新绘景", "定制重绘", "定制重绘此刻场景", "编图微调", "基于当前图微调", "画面提示词", "提示词预览", "收录到产出图库", "产出图库", "生成场景图", "自动绘制此刻场景", "自动绘景", "自动绘景最短间隔", "每日自动绘景上限", "绘景", "插画", "画图", "scene_art", "custom_scene_art"],
  ["旅途手账", "手账", "画册", "明信片", "相册", "album", "postcard", "journal"],
  ["用户头像", "我的头像", "qq头像", "你", "user_avatar"],
  ["角色头像", "伙伴头像", "头像", "avatar"],
  ["插件图标", "左上角插件图标", "图标", "icon"],
  ["主题", "配色", "外观", "6套主题", "晨雾", "庭院", "暮色", "夜读", "深林", "高对比", "跟随陪伴小屋", "跟随陪伴小屋主题", "auto_follow_cottage", "theme"],
  ["代理", "梯子", "加速", "白名单", "proxy"],
  ["谷歌3d", "照片级3d", "熔断仪", "配额", "google3d"],
  ["时区", "作息", "同频陪伴", "城市", "坐标", "经纬度", "timezone"],
  ["性能调优", "性能", "画质", "清晰度", "分辨率", "hidpi", "dpr", "最大渲染像素比", "帧率", "fps", "fps浮窗", "平衡推荐", "balanced", "五档预设", "渲染档位", "render_tier", "纯文字模式", "发糊", "模糊", "省电", "低功耗", "流畅", "卡顿", "perf_tuner", "lite"],
  ["拓展包中心", "拓展包", "扩展包", "路网拓展", "断点续传", "离线导入", "expansion_hub", "expansion"],
  ["到达留影", "自动留影", "自主留影", "留影", "留影上限", "留影冷却", "留影分享", "角色自主分享", "auto_photo"],
  ["生图接口", "生图模型", "密钥", "image"],
  ["钢琴", "piano", "琴房"],
  ["沙发", "sofa", "客厅"],
  ["书桌", "desk", "书房"],
  ["台灯", "lamp", "灯光"],
  ["书架", "bookshelf", "图书"],
  ["新手引导", "引导", "教程", "导览", "帮助", "tour", "onboarding"],
  ["3d凌空光弧", "光弧", "路线连线样式", "贴地透视", "悬停升弧", "导航按需", "arc_3d", "ground_xray", "hover_only", "nav_on_demand"],
  ["照片墙", "地点照片墙", "实景照片", "相片", "photos"],
];

function normText(s) {
  return String(s ?? "").normalize("NFKC").toLowerCase().trim();
}

export function toPinyinMeta(text) {
  const map = getCharToPinyin();
  const s = normText(text);
  const primary = [];
  const alt = [];
  let asciiBuf = "";
  const flush = () => {
    if (!asciiBuf) return;
    primary.push(asciiBuf);
    alt.push(asciiBuf);
    asciiBuf = "";
  };
  for (const ch of s) {
    if ((ch >= "a" && ch <= "z") || (ch >= "0" && ch <= "9")) {
      asciiBuf += ch;
      continue;
    }
    flush();
    const py = map[ch];
    if (py) {
      primary.push(py);
      const poly = POLYPHONES[ch];
      const altPy = poly ? poly.find((p) => p !== py) || py : py;
      alt.push(altPy);
    }
  }
  flush();
  return {
    joined: primary.join(""),
    initials: primary.map((p) => p[0] || "").join(""),
    altJoined: alt.join(""),
    altInitials: alt.map((p) => p[0] || "").join(""),
  };
}

function expandSynonyms(term) {
  const clean = normText(term);
  if (!clean) return [];
  const out = new Set();
  for (const grp of SYNONYM_GROUPS) {
    if (grp.some((g) => g === clean || (clean.length >= 2 && (g.includes(clean) || clean.includes(g))))) {
      for (const g of grp) {
        if (g !== clean) out.add(g);
      }
    }
  }
  return [...out];
}

function compactSubsequence(haystack, needle) {
  if (!haystack || !needle || needle.length < 2) return false;
  let hi = 0;
  for (let ni = 0; ni < needle.length; ni += 1) {
    const found = haystack.indexOf(needle[ni], hi);
    if (found < 0) return false;
    hi = found + 1;
  }
  return true;
}

export function scoreSearchItem(item, rawQuery) {
  const q = normText(rawQuery);
  if (!q) return 1;
  const terms = q.split(/[\s,，;；/|>]+/).filter(Boolean);
  if (!terms.length) return 1;

  const title = normText(item.title);
  const sub = normText(item.subtitle);
  const kwText = normText((item.keywords || []).join(" "));
  const schemaKey = normText(item.schemaKey);
  const schemaLeaf = schemaKey.includes(".") ? schemaKey.split(".").pop() : schemaKey;
  const combined = `${title} ${sub} ${kwText} ${schemaKey}`;
  const pyTitle = item._pyTitle || (item._pyTitle = toPinyinMeta(title));
  const pyKw = item._pyKw || (item._pyKw = toPinyinMeta(`${title} ${kwText}`));

  let totalScore = 0;
  for (const term of terms) {
    let best = 0;
    if (schemaKey && (schemaKey === term || schemaLeaf === term)) best = Math.max(best, 118);
    if (title === term) best = Math.max(best, 120);
    else if (title.startsWith(term)) best = Math.max(best, 96);
    else if (title.includes(term)) best = Math.max(best, 80);
    else if (kwText.includes(term)) best = Math.max(best, 68);
    else if (sub.includes(term)) best = Math.max(best, 56);

    // Pinyin full & initials matching (pure ASCII letters)
    if (/^[a-z0-9]{2,}$/.test(term)) {
      const checkPy = (meta, bonus) => {
        if (!meta.joined) return 0;
        if (meta.joined === term || meta.altJoined === term) return 94 + bonus;
        if (meta.initials === term || meta.altInitials === term) return 90 + bonus;
        if (meta.joined.startsWith(term) || meta.altJoined.startsWith(term)) return 82 + bonus;
        if (meta.initials.startsWith(term) || meta.altInitials.startsWith(term)) return 78 + bonus;
        if (
          meta.joined.includes(term) ||
          meta.initials.includes(term) ||
          meta.altJoined.includes(term) ||
          meta.altInitials.includes(term)
        ) return 64 + bonus;
        return 0;
      };
      best = Math.max(best, checkPy(pyTitle, 6), checkPy(pyKw, 0));
    }

    // Synonym expansion
    if (best < 62) {
      const syns = expandSynonyms(term);
      for (const syn of syns) {
        if (title.includes(syn)) {
          best = Math.max(best, 66);
          break;
        }
        if (combined.includes(syn)) {
          best = Math.max(best, 54);
          break;
        }
      }
    }

    // CJK soft 2-gram or ordered subsequence
    if (best === 0 && term.length >= 2) {
      const compactTitle = title.replace(/\s+/g, "");
      if (compactSubsequence(compactTitle, term)) best = 42;
      else if (compactSubsequence(combined.replace(/\s+/g, ""), term)) best = 30;
    }

    if (best === 0) return 0; // All space-separated tokens must match
    totalScore += best;
  }

  return totalScore / terms.length;
}

/**
 * 依据当前实时状态构建完整 6 层全局搜索条目集合。
 */
export function buildAllSixLayerItems(state = {}, opts = {}) {
  const items = [];
  const snap = state?.scene_snapshot || {};
  const places = Array.isArray(state?.places) ? state.places : [];
  const spaces = Array.isArray(state?.indoor_spaces) ? state.indoor_spaces : [];
  const albums = Array.isArray(state?.album_entries) ? state.album_entries : [];
  const memories = Array.isArray(state?.place_memories) ? state.place_memories : [];
  const photos = Array.isArray(state?.photo_pins) ? state.photo_pins : [];

  // ==================== Layer 1: 地图与视角 ====================
  const viewCommands = [
    { id: "view:vector3d", title: "3D 建筑", subtitle: "切换到 3D 地球，使用本地城市包的建筑图层", icon: "🏛️", keywords: ["3d", "建筑", "立体", "vector3d"], action: { type: "map_layer", mode: "vector3d" } },
    { id: "view:satellite", title: "卫星地球", subtitle: "切换到全球高清真实卫星地球视图", icon: "🛰️", keywords: ["卫星", "实景", "satellite"], action: { type: "map_layer", mode: "satellite" } },
    { id: "view:night", title: "实景夜景", subtitle: "切换到 NASA 黑大理石夜景与深色街景", icon: "🌙", keywords: ["夜景", "夜晚", "night", "nasa"], action: { type: "map_layer", mode: "night" } },
    { id: "view:custom", title: "矢量手绘", subtitle: "切换到手绘插画矢量图集与自定义世界地图", icon: "🌿", keywords: ["手绘", "矢量", "插画", "custom"], action: { type: "map_sub", sub: "custom" } },
    { id: "view:offline_globe", title: "离线 3D 地球（自然地球）", subtitle: "立即预览零下载内置自然地球与已安装的本地离线地图包", icon: "🌍", keywords: ["离线地图", "离线地球", "自然地球", "断网", "pmtiles", "mbtiles", "offline"], action: { type: "preview_offline_globe" } },
    { id: "view:globe", title: "全球视角", subtitle: "飞升太空俯瞰完整 3D 地球与跨城金色弧线", icon: "🌐", keywords: ["全球", "太空", "地球", "globe"], action: { type: "globe_overview" } },
    { id: "view:fog", title: "切换迷雾", subtitle: "显示或隐藏世界探索认知迷雾覆盖", icon: "🌫️", keywords: ["迷雾", "探索", "fog"], action: { type: "toggle_fog" } },
    { id: "view:photo_wall", title: "地点照片墙", subtitle: "打开统一地点照片墙抽屉（实景照片 + 旅途手账）", icon: "📷", keywords: ["照片墙", "地点照片墙", "照片", "photos"], action: { type: "open_photo_wall" } },
    { id: "view:arc_3d", title: "路线样式：3D 凌空光弧", subtitle: "开启真 3D 抛物线光弧，优雅飞越所有立体建筑屋顶", icon: "✨", keywords: ["光弧", "3d光弧", "凌空光弧", "路线连线样式", "arc_3d"], action: { type: "set_route_line_mode", mode: "arc_3d" } },
    { id: "view:ground_xray", title: "路线样式：贴地透视路线", subtitle: "半透明 3D 建筑透视街道贴地路线", icon: "🛣️", keywords: ["贴地透视", "透视路线", "ground_xray"], action: { type: "set_route_line_mode", mode: "ground_xray" } },
    { id: "view:hover_only", title: "路线样式：极简纯净·悬停升弧", subtitle: "平时隐藏路线，悬停下一站或选中地标时丝滑升弧", icon: "🪄", keywords: ["悬停升弧", "极简纯净", "hover_only"], action: { type: "set_route_line_mode", mode: "hover_only" } },
    { id: "view:nav_on_demand", title: "路线样式：仅导航与悬停显示", subtitle: "仅在通勤途中或悬停选中地标时显示路线，静息纯净无干扰", icon: "🧭", keywords: ["导航按需", "仅导航", "nav_on_demand"], action: { type: "set_route_line_mode", mode: "nav_on_demand" } },
    { id: "view:expand", title: "沉浸大图", subtitle: "收起左侧边栏，将地图舞台扩展至 100% 宽度", icon: "◧", keywords: ["沉浸", "大图", "宽屏", "expand"], action: { type: "toggle_expand" } },
    { id: "view:locate_role", title: "定位 TA", subtitle: `飞往 ${snap.role_name || "伙伴"} 当前所在地点「${snap.place_name || ""}」`, icon: "📍", keywords: ["定位ta", "定位伙伴", "找到她", "locate"], action: { type: "locate_role" } },
    { id: "view:locate_user", title: "我的位置", subtitle: "平滑飞往你的实时坐标与城市位置", icon: "📱", keywords: ["我的位置", "自己", "手机定位", "user"], action: { type: "locate_user" } },
    { id: "view:tab_map", title: "切换至 3D 地图视图", subtitle: "返回主地图交互舞台 (快捷键 1)", icon: "🗺️", keywords: ["地图", "主视图"], action: { type: "switch_view", view: "map" } },
    { id: "view:tab_scene", title: "切换至此刻场景舞台", subtitle: "查看此刻场景插画、天气与神态叙事 (快捷键 2)", icon: "🖼️", keywords: ["此刻场景", "场景舞台", "明信片"], action: { type: "switch_view", view: "scene" } },
    { id: "view:tab_indoor", title: "切换至室内平面图", subtitle: "进入当前居所的多楼层室内建筑平面图 (快捷键 3)", icon: "🏠", keywords: ["室内平面", "进屋", "房间"], action: { type: "switch_view", view: "indoor" } },
  ];
  for (const cmd of viewCommands) items.push({ ...cmd, layer: "view" });

  // ==================== Layer 2: 世界与地标 ====================
  for (const p of places) {
    if (!p?.place_id) continue;
    items.push({
      id: `world:place:${p.place_id}`,
      layer: "world",
      icon: p.indoor_space_id ? "🏡" : "📍",
      title: p.name || p.place_id,
      subtitle: [p.city || p.region_name || state?.world?.name, p.summary].filter(Boolean).join(" · ").slice(0, 68),
      keywords: [p.name, p.city, p.region_name, p.kind, p.summary].filter(Boolean),
      action: { type: "focus_place", placeId: p.place_id },
    });
  }

  // ==================== Layer 3: 室内空间 / 楼层 / 房间 / 家具 ====================
  for (const sp of spaces) {
    if (!sp?.space_id) continue;
    items.push({
      id: `indoor:space:${sp.space_id}`,
      layer: "indoor",
      icon: "🏠",
      title: sp.name || sp.space_id,
      subtitle: `室内空间 · ${sp.subtitle || sp.place_city || "点击进入建筑平面"}`,
      keywords: [sp.name, sp.subtitle, sp.place_city, "室内空间"],
      action: { type: "enter_indoor", spaceId: sp.space_id },
    });

    const floors =
      Array.isArray(sp.floors) && sp.floors.length
        ? sp.floors
        : [{ floor_id: "F1", label: "1层", rooms: Array.isArray(sp.rooms) ? sp.rooms : [] }];

    for (const fl of floors) {
      const fid = String(fl?.floor_id || "F1").toUpperCase();
      items.push({
        id: `indoor:floor:${sp.space_id}:${fid}`,
        layer: "indoor",
        icon: "🪜",
        title: `${sp.name || "居所"} · ${fl?.label || fid}`,
        subtitle: `楼层跳转 · 共 ${(fl?.rooms || []).length} 间房`,
        keywords: [sp.name, fl?.label, fid, "楼层"],
        action: { type: "indoor_floor", spaceId: sp.space_id, floorId: fid },
      });

      for (const room of fl?.rooms || []) {
        if (!room?.room_id) continue;
        items.push({
          id: `indoor:room:${sp.space_id}:${room.room_id}`,
          layer: "indoor",
          icon: "🚪",
          title: room.name || room.room_id,
          subtitle: `${sp.name || "室内"} · ${fl?.label || fid}${room.ambient_text ? ` · ${room.ambient_text.slice(0, 32)}` : ""}`,
          keywords: [room.name, room.kind, sp.name, fl?.label, "房间"],
          action: { type: "indoor_room", spaceId: sp.space_id, floorId: fid, roomId: room.room_id },
        });

        (room.furniture || []).forEach((furn, idx) => {
          if (!furn) return;
          const fName = furn.label || furn.type || "家具";
          items.push({
            id: `indoor:furn:${sp.space_id}:${room.room_id}:${idx}`,
            layer: "indoor",
            icon: "🪑",
            title: `${fName}（${room.name || "房间"}）`,
            subtitle: `${sp.name || "室内"} · ${fl?.label || fid} · 点击跳转并高亮家具互动卡片`,
            keywords: [fName, furn.type, room.name, sp.name, "家具"],
            action: {
              type: "indoor_furniture",
              spaceId: sp.space_id,
              floorId: fid,
              roomId: room.room_id,
              furnitureIndex: idx,
            },
          });
        });
      }
    }
  }

  // ==================== Layer 4: 旅途手账与场景记录 ====================
  for (const entry of albums) {
    if (!entry?.entry_id) continue;
    items.push({
      id: `album:entry:${entry.entry_id}`,
      layer: "album",
      icon: "📮",
      title: `${entry.place_name || "旅途画作"}${entry.city ? ` · ${entry.city}` : ""}`,
      subtitle: [entry.mood_label, entry.weather_label, entry.caption || entry.mood_summary].filter(Boolean).join(" · ").slice(0, 68),
      keywords: [entry.place_name, entry.city, entry.room_name, entry.mood_label, entry.weather_label, entry.caption, "手账", "明信片"],
      action: { type: "open_album", entryId: entry.entry_id },
    });
  }
  for (const mem of memories) {
    if (!mem?.memory_id) continue;
    items.push({
      id: `album:memory:${mem.memory_id}`,
      layer: "album",
      icon: "💌",
      title: mem.title || "地点记忆胶囊",
      subtitle: String(mem.content || "").slice(0, 64),
      keywords: [mem.title, mem.content, "记忆胶囊", "场景记录"],
      action: { type: "open_scene_memory", placeId: mem.place_id, memory: mem },
    });
  }
  for (const pin of photos) {
    if (!pin?.pin_id) continue;
    items.push({
      id: `album:photo:${pin.pin_id}`,
      layer: "album",
      icon: "📷",
      title: pin.caption || "地点照片钉",
      subtitle: `实景照片钉 · ${String(pin.taken_at || "").slice(0, 10)}`,
      keywords: [pin.caption, "照片", "照片钉"],
      action: { type: "open_photo", pin },
    });
  }
  if (!albums.length) {
    items.push({
      id: "album:open_gallery",
      layer: "album",
      icon: "📮",
      title: "打开旅途手账画册",
      subtitle: "浏览历次此刻场景画作并导出复古邮戳明信片",
      keywords: ["旅途手账", "手账", "画册", "明信片", "album"],
      action: { type: "open_album" },
    });
  }

  // ==================== Layer 5: 工坊与快捷操作 ====================
  const workshopCommands = [
    { id: "work:indoor_studio", title: "软装与户型工坊", subtitle: "进入室内平面并打开地板材质、家具与多楼层改造工坊", icon: "🪑", keywords: ["软装", "户型", "家具工坊", "装修", "studio"], action: { type: "open_indoor_studio" } },
    { id: "work:world_workshop", title: "世界工坊", subtitle: "切换 7 套通用世界模板、人设生世界与管理地标", icon: "🛠️", keywords: ["世界工坊", "模板", "工坊", "workshop"], action: { type: "open_workshop" } },
    { id: "work:builtin_skill", title: "内置技能 · world-architect", subtitle: "查看中文内置 Agent Skill 规范、3 个地图域对话工具与 7 套模板速查", icon: "🧩", keywords: ["skill", "skills", "技能", "内置技能", "agent skill", "world-architect", "架构师", "对话工具"], action: { type: "open_skill_guide" } },
    { id: "work:upload_map", title: "上传地图 / 自传底图", subtitle: "上传本地地图图片作为手绘世界自定义底图", icon: "🖼️", keywords: ["上传地图", "自传底图", "upload"], action: { type: "upload_map" } },
    { id: "work:ai_vision", title: "AI 识图自动标注", subtitle: "用多模态视觉模型自动识别地图地标与路线", icon: "✨", keywords: ["ai识图", "识图", "自动标注", "vision"], action: { type: "ai_vision" } },
    { id: "work:export_worldpack", title: "导出世界包", subtitle: "选择地点和底图，预览后下载公开模板", icon: "📦", keywords: ["导出世界包", "导出", "压缩包", "worldpack"], action: { type: "export_worldpack" } },
    { id: "work:join_companion", title: "过去陪伴", subtitle: "轻轻走到伙伴身旁开启并肩同行陪伴状态", icon: "🚶", keywords: ["过去陪伴", "陪伴", "并肩", "join"], action: { type: "join_companion" } },
    { id: "work:regen_scene", title: "重新绘景", subtitle: "立即为当前地点与天气重新绘制此刻场景插画", icon: "🎨", keywords: ["重新绘景", "生成场景图", "绘景", "scene_art"], action: { type: "regenerate_scene_art" } },
    { id: "work:custom_regen_scene", title: "定制重绘此刻场景", subtitle: "自定义画面需求、快捷氛围标签、基于当前图编图微调、预览提示词并可选收录到陪伴「产出图库」", icon: "✨", keywords: ["定制重绘", "定制重绘此刻场景", "画面提示词", "提示词预览", "编图微调", "基于当前图微调", "收录到产出图库", "产出图库", "自定义重绘", "custom_scene_art", "edit_scene"], action: { type: "open_custom_scene_art" } },
    { id: "work:scene_mood_panel", title: "神态与心情设置", subtitle: "查看陪伴实时心情与四维情绪、一键切换 7 种神态或自由输入神态表情", icon: "✨", keywords: ["神态", "心情", "情绪", "表情", "自定义神态", "mood", "expression"], action: { type: "open_mood_panel" } },
    { id: "work:restore_live_mood", title: "恢复实时心情同步", subtitle: "取消手动覆盖，立即恢复跟随陪伴小屋实时心情引擎自动同步", icon: "🔄", keywords: ["恢复实时心情", "自动同步心情", "取消手动神态", "跟随陪伴心情", "auto_mood"], action: { type: "restore_live_mood" } },
    { id: "work:custom_mood", title: "自定义此刻神态与表情", subtitle: "自由填写神态标签与表情氛围补充，实时同步至场景舞台与 AI 生图提示词", icon: "🎨", keywords: ["自定义神态", "自定义心情", "输入心情", "custom_mood"], action: { type: "open_custom_mood" } },
    { id: "work:standalone", title: "独立全屏页", subtitle: "在独立浏览器标签页或影院满屏打开 3D 地球", icon: "↗", keywords: ["独立全屏页", "全屏", "独立页", "standalone"], action: { type: "open_standalone" } },
    { id: "work:open_album", title: "旅途手账与明信片", subtitle: "打开旅途手账画册并一键导出复古邮戳明信片", icon: "📖", keywords: ["旅途手账", "明信片", "画册", "album"], action: { type: "open_album" } },
    { id: "work:onboarding_tour", title: "新手引导（6 步聚光灯导览）", subtitle: "重新播放 6 步交互式新手引导，快速掌握 3D 地球、光弧与工坊", icon: "✨", keywords: ["新手引导", "重新播放新手引导", "使用引导", "教程", "tour", "onboarding"], action: { type: "replay_onboarding_tour" } },
    { id: "work:perf_tuner", title: "性能调优 & 帧率浮窗", subtitle: "打开硬件体检、五档画质预设（平衡推荐 / 3D 建筑 / 高清清晰度 / 渲染档位）与实时帧率浮窗", icon: "⚡", keywords: ["性能调优", "性能", "画质", "清晰度", "分辨率", "hidpi", "dpr", "3d建筑", "fps", "fps浮窗", "帧率", "平衡推荐", "balanced", "渲染档位", "纯文字模式", "perf_tuner"], action: { type: "open_perf_tuner" } },
    { id: "work:expansion_hub", title: "拓展包中心", subtitle: "打开统一拓展包中心，按需安装离线地图、3D 建筑与路网拓展包（支持断点续传）", icon: "🧩", keywords: ["拓展包中心", "拓展包", "扩展包", "路网拓展", "离线导入", "断点续传", "expansion_hub", "expansion"], action: { type: "open_expansion_hub" } },
    { id: "work:offline_packs", title: "离线地图包管理", subtitle: "下载全球或城市 3D 建筑离线包、配置离线存放目录与挂载本地离线地图包", icon: "📦", keywords: ["离线地图包管理", "离线地图", "离线包", "pmtiles", "mbtiles", "离线存放目录", "离线自动回退", "offline"], action: { type: "open_setting", targetId: "settings-offline-packs-section", focusId: "btn-toggle-offline-panel", expandOfflinePanel: true } },
  ];
  for (const cmd of workshopCommands) items.push({ ...cmd, layer: "workshop" });

  // ==================== Layer 6: 全部设置项（100% 覆盖 _conf_schema.json + 设置弹窗） ====================
  const seenSchemaKeys = new Set();
  for (const s of SETTINGS_SEARCH_REGISTRY) {
    const schemaKey = s.schemaKey || LOCAL_REGISTRY_SCHEMA_KEYS[s.id] || "";
    const schemaLeaf = schemaKey.includes(".") ? schemaKey.split(".").pop() : schemaKey;
    if (schemaKey) seenSchemaKeys.add(schemaKey);
    const kws = Array.isArray(s.keywords) ? [...s.keywords] : [];
    if (schemaKey && !kws.includes(schemaKey)) kws.push(schemaKey);
    if (schemaLeaf && !kws.includes(schemaLeaf)) kws.push(schemaLeaf);
    items.push({
      id: s.id,
      layer: "settings",
      icon: s.icon || "⚙️",
      title: s.title,
      subtitle: s.subtitle,
      keywords: kws,
      targetId: s.targetId,
      ...(schemaKey ? { schemaKey } : {}),
      action: s.action || {
        type: "open_setting",
        targetId: s.targetId,
        ...(s.focusId ? { focusId: s.focusId } : {}),
        ...(s.expandOfflinePanel ? { expandOfflinePanel: true } : {}),
      },
    });
  }
  for (const h of HOST_SCHEMA_SETTINGS_CATALOG) {
    if (!h?.schemaKey || seenSchemaKeys.has(h.schemaKey)) continue;
    seenSchemaKeys.add(h.schemaKey);
    items.push({
      id: h.id,
      layer: "settings",
      icon: h.icon || "⚙️",
      title: h.title,
      subtitle: `${h.subtitle}（插件配置 · ${h.groupLabel}）`,
      keywords: h.keywords,
      schemaKey: h.schemaKey,
      hostConfigOnly: !h.action,
      action: h.action || {
        type: "open_host_config",
        schemaKey: h.schemaKey,
        groupLabel: h.groupLabel,
        title: h.title,
      },
    });
  }
  const remoteCatalog = opts?.remoteSettingsCatalog || state?.settings_search_catalog || [];
  for (const r of mergeRemoteSettingsCatalog(remoteCatalog, seenSchemaKeys)) {
    items.push(r);
  }

  return items;
}

export function searchSixLayerItems(items, query = "", { layer = "all", limit = 40 } = {}) {
  const cleanLayer = String(layer || "all");
  const q = normText(query);
  const scored = [];
  const countsByLayer = { all: 0, view: 0, world: 0, indoor: 0, album: 0, workshop: 0, settings: 0 };

  for (const item of items) {
    const score = q ? scoreSearchItem(item, q) : 1;
    if (score <= 0) continue;
    countsByLayer.all += 1;
    if (countsByLayer[item.layer] !== undefined) countsByLayer[item.layer] += 1;
    if (cleanLayer !== "all" && item.layer !== cleanLayer) continue;
    scored.push({ item, score });
  }

  if (q) {
    scored.sort((a, b) => b.score - a.score);
  }
  return {
    results: scored.slice(0, limit).map((x) => x.item),
    countsByLayer,
  };
}
