/**
 * 陪伴地图 · 100% 全量 `_conf_schema.json` 设置搜索目录与 `?config_path=` 深链定位器
 * ----------------------------------------------------------------------------
 * - 完整索引全部 6 分组 / 67 个配置叶键（含大白话中文名、通俗别名与精确分组路径），
 *   补齐此前仅 23/67 可搜的 44 项配置盲区。
 * - 本地设置弹窗项直接打开 `#modal-settings`、展开祖先 `<details>`、平滑居中并闪烁主题光环；
 * - AstrBot 宿主配置项优先调用 `AstrBotPluginPage.navigatePluginConfig("astrbot_plugin_map_companion", schemaKey)`，
 *   独立页/旧宿主优雅回退为可一键复制配置路径的暖纸浮卡。
 */

import { openQuickJumpPopover } from "./ecosystem-nav-helpers.js";

export const MAP_PLUGIN_NAME = "astrbot_plugin_map_companion";

/**
 * 本地 `#modal-settings` 注册表条目 id -> `_conf_schema.json` 规范叶键映射。
 */
export const LOCAL_REGISTRY_SCHEMA_KEYS = Object.freeze({
  "setting:perf_tuner": "basic.render_tier",
  "setting:home_city": "basic.user_home_city",
  "setting:role_tz_mode": "basic.role_timezone_mode",
  "setting:default_map_style": "visual.default_map_style",
  "setting:route_line_mode": "visual.route_line_mode",
  "setting:theme": "visual.ui_theme",
  "setting:auto_follow_cottage": "visual.ui_theme",
  "setting:engine_tier": "visual.map_engine_tier",
  "setting:world_familiarity": "visual.world_familiarity",
  "setting:realism": "visual.commute_realism_level",
  "setting:char_avatar_mode": "visual.character_avatar_mode",
  "setting:char_avatar_url": "visual.character_avatar_url",
  "setting:user_avatar_mode": "visual.user_avatar_mode",
  "setting:lite_mode": "visual.lite_performance_mode",
  "setting:home_lat": "geo_network.user_home_lat",
  "setting:home_lng": "geo_network.user_home_lng",
  "setting:home_tz": "geo_network.user_home_timezone",
  "setting:proxy_url": "geo_network.proxy_url",
  "setting:proxy_bypass": "geo_network.proxy_bypass_domains",
  "setting:google3d_fuse": "geo_network.google_3d_monthly_cap",
  "setting:enable_online_routing": "geo_network.enable_online_routing",
  "setting:offline_packs_dir": "geo_network.offline_packs_dir",
  "setting:offline_auto_fallback": "geo_network.offline_auto_fallback",
  "setting:image_backend_pref": "ai_art_models.image_backend_preference",
  "setting:custom_image_url": "ai_art_models.custom_image_api_url",
  "setting:custom_image_key": "ai_art_models.custom_image_api_key",
  "setting:custom_image_model": "ai_art_models.custom_image_model",
  "setting:llm_scene_prompt": "ai_art_models.llm_provider_scene_prompt",
  "setting:llm_world_gen": "ai_art_models.llm_provider_world_gen",
  "setting:vision_map_analyze": "ai_art_models.vision_provider_map_analyze",
  "setting:enable_art_vision_review": "ai_art_models.enable_art_vision_review",
  "setting:auto_scene_art": "autonomy.scene_auto_generate",
  "setting:scene_auto_cooldown": "autonomy.scene_auto_generate_cooldown_minutes",
  "setting:scene_auto_daily_limit": "autonomy.scene_auto_generate_daily_limit",
  "setting:auto_photo_on_arrival": "autonomy.auto_photo_on_arrival",
  "setting:autonomous_photo_share_mode": "autonomy.autonomous_photo_share_mode",
  "setting:autonomous_photo_daily_limit": "autonomy.autonomous_photo_daily_limit",
  "setting:autonomous_photo_cooldown": "autonomy.autonomous_photo_cooldown_minutes",
});

/**
 * 全部 AstrBot 宿主配置专属 `_conf_schema.json` 叶键（补齐此前搜不到的 30+ 项宿主配置，
 * 与上方 37 项本地可调键合集精确覆盖全部 67/67 配置键）。
 */
export const HOST_SCHEMA_SETTINGS_CATALOG = Object.freeze([
  // basic (8 host-only + 3 local = 11)
  {
    id: "schema:basic.enabled",
    schemaKey: "basic.enabled",
    groupLabel: "基础与开箱设置",
    icon: "🚀",
    title: "启用陪伴地图总开关",
    subtitle: "插件总开关，关闭后进入休眠，不再注入任何位置上下文",
    keywords: ["总开关", "启用插件", "关闭地图", "休眠", "enabled", "basic.enabled"],
  },
  {
    id: "schema:basic.default_preset",
    schemaKey: "basic.default_preset",
    groupLabel: "基础与开箱设置",
    icon: "🏡",
    title: "开箱默认世界模板",
    subtitle: "现代暖光公寓 / 都市复式 / 江南雅院 / 青春校园 / 海滨小屋 / 星象塔楼 / 移动陆行舰",
    keywords: ["世界模板", "开箱模板", "预设世界", "现代公寓", "江南雅院", "海滨小屋", "default_preset", "basic.default_preset"],
  },
  {
    id: "schema:basic.default_role_name",
    schemaKey: "basic.default_role_name",
    groupLabel: "快速开始",
    icon: "🌸",
    title: "默认伙伴显示名称",
    subtitle: "未连接陪伴小屋时使用的默认伙伴称呼，连接后自动同步",
    keywords: ["伙伴名称", "角色名字", "默认称呼", "昵称", "default_role_name", "basic.default_role_name"],
  },

  // permissions (5 host-only = 5)
  {
    id: "schema:permissions.owner_user_ids",
    schemaKey: "permissions.owner_user_ids",
    groupLabel: "私聊与群聊权限边界",
    icon: "🔐",
    title: "私聊管理地图的主人账号列表",
    subtitle: "指定允许私聊管理地图与修改世界的主人账号，留空自动跟随管理员",
    keywords: ["主人账号", "管理员列表", "私聊权限", "白名单", "防越权", "owner_user_ids", "permissions.owner_user_ids", "basic.owner_user_ids"],
  },
  {
    id: "schema:permissions.allow_group_world_mutations",
    schemaKey: "permissions.allow_group_world_mutations",
    groupLabel: "私聊与群聊权限边界",
    icon: "👥",
    title: "允许指定群使用地图操作",
    subtitle: "控制群聊是否可执行移动、规划行程或绘景等地图操作，默认关闭",
    keywords: ["群聊操作", "群修改权限", "群聊开关", "allow_group_world_mutations", "permissions.allow_group_world_mutations", "basic.allow_group_world_mutations"],
  },
  {
    id: "schema:permissions.group_mutation_ids",
    schemaKey: "permissions.group_mutation_ids",
    groupLabel: "私聊与群聊权限边界",
    icon: "👥",
    title: "获准操作地图的群号列表",
    subtitle: "填写允许在群内触发地图移动或规划操作的群号白名单",
    keywords: ["群号白名单", "允许群号", "群列表", "group_mutation_ids", "permissions.group_mutation_ids", "basic.group_mutation_ids"],
  },
  {
    id: "schema:permissions.group_mutation_actions",
    schemaKey: "permissions.group_mutation_actions",
    groupLabel: "私聊与群聊权限边界",
    icon: "👥",
    title: "群聊可用的地图动作清单",
    subtitle: "按需开放移动、规划行程或场景绘图等指定群聊动作",
    keywords: ["群聊动作", "群动作清单", "群权限动作", "group_mutation_actions", "permissions.group_mutation_actions", "basic.group_mutation_actions"],
  },
  {
    id: "schema:permissions.default_role_id",
    schemaKey: "permissions.default_role_id",
    groupLabel: "私聊与群聊权限边界",
    icon: "🪪",
    title: "独立模式默认伙伴角色标识",
    subtitle: "独立运行模式下的默认角色标识，用于多角色世界隔离",
    keywords: ["角色标识", "伙伴ID", "多角色隔离", "default_role_id", "permissions.default_role_id", "basic.default_role_id"],
  },

  // geo_network (7 host-only + 9 local = 16)
  {
    id: "schema:geo_network.china_provider",
    schemaKey: "geo_network.china_provider",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "🗺️",
    title: "国内直连地图服务商",
    subtitle: "选择高德地图 3D 或天地图作为国内免代理直连底图服务商",
    keywords: ["国内地图", "高德地图", "天地图", "直连服务商", "免代理", "china_provider", "geo_network.china_provider"],
  },
  {
    id: "schema:geo_network.amap_js_key",
    schemaKey: "geo_network.amap_js_key",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "🔑",
    title: "高德地图网页密钥",
    subtitle: "可选填写个人免费高德密钥，用于国内直连街景与路径规划",
    keywords: ["高德密钥", "高德key", "amap", "amap_js_key", "geo_network.amap_js_key"],
  },
  {
    id: "schema:geo_network.amap_security_code",
    schemaKey: "geo_network.amap_security_code",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "🛡️",
    title: "高德地图安全密钥",
    subtitle: "配合高德网页密钥在后端安全签名，绝不暴露给浏览器前端",
    keywords: ["高德安全密钥", "安全码", "签名密钥", "amap_security_code", "geo_network.amap_security_code"],
  },
  {
    id: "schema:geo_network.tianditu_token",
    schemaKey: "geo_network.tianditu_token",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "🔑",
    title: "天地图开放平台密钥",
    subtitle: "可选填写免费天地图密钥，启用天地图国内直连卫星与矢量底图",
    keywords: ["天地图密钥", "天地图", "tianditu", "tianditu_token", "geo_network.tianditu_token"],
  },
  {
    id: "schema:geo_network.google_3d_api_key",
    schemaKey: "geo_network.google_3d_api_key",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "🌍",
    title: "谷歌照片级实景 3D 密钥",
    subtitle: "可选填写谷歌实景 3D 密钥，享受每月免费额度的实景立体城市",
    keywords: ["谷歌密钥", "谷歌3D密钥", "实景3D密钥", "google_3d_api_key", "geo_network.google_3d_api_key"],
  },
  {
    id: "schema:geo_network.tile_cache_max_mb",
    schemaKey: "geo_network.tile_cache_max_mb",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "💾",
    title: "本地地图瓦片缓存上限（MB）",
    subtitle: "控制开源底图与卫星瓦片本地磁盘缓存体积（默认 512 MB）",
    keywords: ["瓦片缓存", "缓存上限", "磁盘缓存", "清理缓存", "tile_cache_max_mb", "geo_network.tile_cache_max_mb"],
  },
  {
    id: "schema:geo_network.offline_tile_source",
    schemaKey: "geo_network.offline_tile_source",
    groupLabel: "城市坐标、代理与地图服务密钥",
    icon: "📦",
    title: "授权离线图源地址",
    subtitle: "选填已获离线许可的自定义矢量底图源地址，留空使用内置自然地球",
    keywords: ["离线图源", "自定义图源", "离线底图地址", "offline_tile_source", "geo_network.offline_tile_source"],
  },

  // ai_art_models (2 host-only + 8 local = 10)
  {
    id: "schema:ai_art_models.routine_title_embedding_provider",
    schemaKey: "ai_art_models.routine_title_embedding_provider",
    groupLabel: "AI 绘景、精绘底图与模型配置",
    icon: "🧠",
    title: "私人日程标题向量分类服务",
    subtitle: "可选指定向量服务协助归类日程活动，留空完全在本地判断",
    keywords: ["日程分类", "向量服务", "嵌入模型", "embedding", "routine_title_embedding_provider", "ai_art_models.routine_title_embedding_provider"],
  },
  {
    id: "schema:ai_art_models.art_vision_review_max_retries",
    schemaKey: "ai_art_models.art_vision_review_max_retries",
    groupLabel: "AI 绘景、精绘底图与模型配置",
    icon: "🔁",
    title: "多模态自检自动修正最大重试次数",
    subtitle: "设置画质自检偏题时允许自动重绘的最大次数（0～2 次，默认 1 次）",
    keywords: ["自检重试", "重绘次数", "画质自检次数", "art_vision_review_max_retries", "ai_art_models.art_vision_review_max_retries"],
  },

  // autonomy (5 host-only + 7 local = 12)
  {
    id: "schema:autonomy.autonomous_itinerary_enabled",
    schemaKey: "autonomy.autonomous_itinerary_enabled",
    groupLabel: "自主生活、房间共创与留影节律",
    icon: "🗓️",
    title: "启用伙伴每日自主行程与自动通勤",
    subtitle: "允许伙伴根据时间、天气与心境自主规划 2～4 站日常行程并出行（零对话消耗）",
    keywords: ["自主行程", "自动通勤", "每日行程", "伙伴自己逛街", "自主出行", "autonomous_itinerary_enabled", "autonomy.autonomous_itinerary_enabled"],
  },
  {
    id: "schema:autonomy.allow_bot_micro_surprises",
    schemaKey: "autonomy.allow_bot_micro_surprises",
    groupLabel: "自主生活、房间共创与留影节律",
    icon: "🎁",
    title: "允许伙伴悄悄添置房间温馨小惊喜",
    subtitle: "允许伙伴自动调节灯光窗帘或摆上花瓶、热饮、相框等 1～3 件小物（可一键撤回）",
    keywords: ["小惊喜", "房间小物", "自动布置", "温馨摆件", "allow_bot_micro_surprises", "autonomy.allow_bot_micro_surprises"],
  },
  {
    id: "schema:autonomy.require_approval_for_major_room_edits",
    schemaKey: "autonomy.require_approval_for_major_room_edits",
    groupLabel: "自主生活、房间共创与留影节律",
    icon: "✅",
    title: "重大房间改造前需用户一键确认",
    subtitle: "伙伴想大幅改动房间风格或移动多件大件家具时先出预览提案，绝不擅自覆盖",
    keywords: ["改造审批", "确认提案", "防擅自改房", "房间改造确认", "require_approval_for_major_room_edits", "autonomy.require_approval_for_major_room_edits"],
  },
  {
    id: "schema:autonomy.sync_cottage_house_style",
    schemaKey: "autonomy.sync_cottage_house_style",
    groupLabel: "自主生活、房间共创与留影节律",
    icon: "🏡",
    title: "与陪伴小屋同步屋舍风格主题",
    subtitle: "自动保持室内空间外观风格与陪伴小屋一致，不覆盖小屋工位",
    keywords: ["同步屋舍风格", "小屋风格同步", "房间风格同步", "sync_cottage_house_style", "autonomy.sync_cottage_house_style"],
  },
  {
    id: "schema:autonomy.scene_auto_decision_gate",
    schemaKey: "autonomy.scene_auto_decision_gate",
    groupLabel: "自主生活、房间共创与留影节律",
    icon: "🚦",
    title: "自动绘景视觉显著变化前置判定",
    subtitle: "自动过滤微小波动避免重复耗额生图，可按需开启或关闭",
    keywords: ["绘景判定", "防重复生图", "显著变化门控", "省生图额度", "scene_auto_decision_gate", "autonomy.scene_auto_decision_gate"],
  },

  // advanced_server (8 keys; disabled_llm_tools also links cleanly to local Skills Guide!)
  {
    id: "schema:advanced_server.enable_companion_bridge",
    schemaKey: "advanced_server.enable_companion_bridge",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🔗",
    title: "自动连接陪伴小屋与记忆伴侣",
    subtitle: "检测到陪伴主插件时自动联动伙伴人设、头像、日程、天气与私聊会话",
    keywords: ["联动开关", "连接陪伴小屋", "连接记忆伴侣", "生态桥接", "enable_companion_bridge", "advanced_server.enable_companion_bridge"],
  },
  {
    id: "schema:advanced_server.companion_dashboard_url",
    schemaKey: "advanced_server.companion_dashboard_url",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🌐",
    title: "AstrBot 控制台地址",
    subtitle: "选填控制台根地址用于独立全屏页一键跨跳陪伴小屋与记忆星图",
    keywords: ["控制台地址", "面板地址", "回跳小屋地址", "companion_dashboard_url", "advanced_server.companion_dashboard_url"],
  },
  {
    id: "schema:advanced_server.disabled_llm_tools",
    schemaKey: "advanced_server.disabled_llm_tools",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🧩",
    title: "在对话中关闭的地图内置技能工具",
    subtitle: "管理 3 项精简地图对话工具的启停（亦可直接打开内置技能面板切换）",
    keywords: ["关闭工具", "禁用技能", "内置技能开关", "对话工具", "disabled_llm_tools", "advanced_server.disabled_llm_tools"],
    action: { type: "open_skill_guide" },
  },
  {
    id: "schema:advanced_server.enable_standalone_server",
    schemaKey: "advanced_server.enable_standalone_server",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "📱",
    title: "启动独立移动端网页服务",
    subtitle: "开启本机或局域网独立网页端口，方便手机浏览器直接打开陪伴地图",
    keywords: ["独立网页", "手机直连", "独立服务开关", "局域网访问", "enable_standalone_server", "advanced_server.enable_standalone_server"],
  },
  {
    id: "schema:advanced_server.standalone_host",
    schemaKey: "advanced_server.standalone_host",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🖥️",
    title: "独立网页服务监听地址",
    subtitle: "仅本机访问填 127.0.0.1，局域网手机访问可填 0.0.0.0",
    keywords: ["监听地址", "绑定IP", "局域网地址", "0.0.0.0", "standalone_host", "advanced_server.standalone_host"],
  },
  {
    id: "schema:advanced_server.standalone_port",
    schemaKey: "advanced_server.standalone_port",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🔌",
    title: "独立网页服务端口",
    subtitle: "自定义独立网页监听端口号（默认 18768，冲突时自动顺延）",
    keywords: ["服务端口", "端口号", "18768", "standalone_port", "advanced_server.standalone_port"],
  },
  {
    id: "schema:advanced_server.enable_quick_tunnel",
    schemaKey: "advanced_server.enable_quick_tunnel",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🚇",
    title: "允许一键开启公网临时访问隧道",
    subtitle: "出门在外用手机临时访问地图的公网穿透开关，默认关闭保障安全",
    keywords: ["公网隧道", "内网穿透", "远程访问", "临时链接", "tunnel", "enable_quick_tunnel", "advanced_server.enable_quick_tunnel"],
  },
  {
    id: "schema:advanced_server.enable_mcp_server",
    schemaKey: "advanced_server.enable_mcp_server",
    groupLabel: "独立网页服务、工具与生态进阶",
    icon: "🛰️",
    title: "启用对外无状态外部客户端接口",
    subtitle: "默认关闭且零内存占用，开启后可供外部客户端凭密钥接入地图",
    keywords: ["外部协议", "MCP服务", "对外接口", "外部客户端", "mcp", "enable_mcp_server", "advanced_server.enable_mcp_server"],
  },
]);

/**
 * 合并后端 `/api/settings-search-catalog` 动态返回项，确保新增 schema 键自动可搜。
 */
export function mergeRemoteSettingsCatalog(remoteItems = [], existingSchemaKeys = new Set()) {
  if (!Array.isArray(remoteItems) || !remoteItems.length) return [];
  const out = [];
  for (const row of remoteItems) {
    if (!row || typeof row !== "object") continue;
    const schemaKey = String(row.schema_key || (row.section && row.key ? `${row.section}.${row.key}` : row.key) || "").trim();
    if (!schemaKey || existingSchemaKeys.has(schemaKey)) continue;
    existingSchemaKeys.add(schemaKey);
    const aliases = Array.isArray(row.search_aliases) ? row.search_aliases : [];
    const labels = Array.isArray(row.labels) ? row.labels : [];
    const leaf = schemaKey.includes(".") ? schemaKey.split(".").pop() : schemaKey;
    out.push({
      id: `schema:${schemaKey}`,
      schemaKey,
      layer: "settings",
      icon: "⚙️",
      title: String(row.description || leaf).trim(),
      subtitle: String(row.hint || labels.slice(0, 3).join(" / ") || `插件配置 · ${schemaKey}`).trim(),
      keywords: [schemaKey, leaf, ...aliases, ...labels].filter(Boolean),
      hostConfigOnly: true,
      action: {
        type: "open_host_config",
        schemaKey,
        groupLabel: String(row.section || "插件配置"),
        title: String(row.description || leaf).trim(),
      },
    });
  }
  return out;
}

/**
 * 按 `?config_path=` 参数解析目标设置项（兼容 `group.key`、`key` 或控件 ID）。
 */
export function resolveSettingByConfigPath(configPath, localRegistry = [], remoteCatalog = []) {
  const raw = String(configPath || "").trim();
  if (!raw) return null;
  const norm = raw.toLowerCase();
  const leaf = norm.includes(".") ? norm.split(".").pop() : norm;

  // 1. 优先匹配本地 `#modal-settings` 控件（体验最佳：弹窗直达+居中+闪烁光环）
  for (const entry of localRegistry) {
    if (!entry) continue;
    const sk = String(entry.schemaKey || LOCAL_REGISTRY_SCHEMA_KEYS[entry.id] || "").trim().toLowerCase();
    const skLeaf = sk.includes(".") ? sk.split(".").pop() : sk;
    const tid = String(entry.targetId || "").trim().toLowerCase();
    if ((sk && (sk === norm || skLeaf === leaf)) || (tid && tid === norm)) {
      return {
        kind: "local",
        schemaKey: entry.schemaKey || LOCAL_REGISTRY_SCHEMA_KEYS[entry.id] || raw,
        targetId: entry.targetId,
        focusId: entry.focusId || "",
        expandOfflinePanel: Boolean(entry.expandOfflinePanel),
        action: entry.action || null,
        title: entry.title || raw,
      };
    }
  }

  // 2. 匹配宿主配置目录项
  for (const hostEntry of HOST_SCHEMA_SETTINGS_CATALOG) {
    const sk = hostEntry.schemaKey.toLowerCase();
    const skLeaf = sk.includes(".") ? sk.split(".").pop() : sk;
    if (sk === norm || skLeaf === leaf) {
      return {
        kind: hostEntry.action?.type === "open_skill_guide" ? "local" : "host",
        schemaKey: hostEntry.schemaKey,
        groupLabel: hostEntry.groupLabel,
        title: hostEntry.title,
        subtitle: hostEntry.subtitle,
        action: hostEntry.action || null,
      };
    }
  }

  // 3. 匹配后端动态目录项
  for (const row of Array.isArray(remoteCatalog) ? remoteCatalog : []) {
    const sk = String(row?.schema_key || "").trim().toLowerCase();
    const skLeaf = sk.includes(".") ? sk.split(".").pop() : sk;
    if (sk && (sk === norm || skLeaf === leaf)) {
      return {
        kind: "host",
        schemaKey: row.schema_key,
        groupLabel: String(row.section || "插件配置"),
        title: String(row.description || row.schema_key),
        subtitle: String(row.hint || ""),
      };
    }
  }

  return null;
}

/**
 * 展开目标节点上方全部折叠的 `<details>` 容器，确保深链元素可见可滚动。
 */
export function expandAncestorDetails(el) {
  let cur = el?.parentElement || null;
  let opened = 0;
  while (cur) {
    if (String(cur.tagName || "").toUpperCase() === "DETAILS" && !cur.open) {
      cur.open = true;
      opened += 1;
    }
    cur = cur.parentElement || null;
  }
  return opened;
}

/**
 * 跳转至 AstrBot 宿主插件配置页精准字段（独立模式优雅展示可复制配置路径浮卡）。
 */
export function openHostPluginConfig(
  schemaKey,
  { title = "", groupLabel = "插件配置" } = {},
  { win = typeof window !== "undefined" ? window : null, onToast = null } = {}
) {
  const cleanKey = String(schemaKey || "").trim();
  if (!cleanKey) return { navigated: false, fallback: false };
  const bridge = win?.AstrBotPluginPage || win?.AstrBotPluginView || null;
  if (bridge && typeof bridge.navigatePluginConfig === "function") {
    try {
      const res = bridge.navigatePluginConfig(MAP_PLUGIN_NAME, cleanKey);
      if (res !== false && res?.ok !== false && res?.supported !== false) {
        onToast?.(`正在跳转至插件设置「${title || cleanKey}」…`, "info", 2400);
        return { navigated: true, fallback: false, schemaKey: cleanKey };
      }
    } catch (_) {
      /* fallback below */
    }
  }
  const reason = `该项位于 AstrBot 控制台「插件 → 陪伴地图 → ${groupLabel}」。可复制下方配置键，在控制台设置搜索中粘贴直达：`;
  openQuickJumpPopover(cleanKey, {
    id: "mc-host-config-popover",
    title: `⚙️ ${title || "插件配置项"}`,
    ariaLabel: "插件配置路径指引",
    inputLabel: "配置键路径",
    copiedToast: `已复制配置键 ${cleanKey}`,
    badgeText: `分组：${groupLabel}`,
    reason,
    sandboxed: true,
    onToast,
    win,
  });
  return { navigated: false, fallback: true, schemaKey: cleanKey };
}
