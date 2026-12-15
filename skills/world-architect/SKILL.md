---
name: world-architect
description: 陪伴地图世界架构师（World Architect）内置技能：通过 3 个高内聚域对话工具（map_observe / map_room_studio / map_world_edit）完成空间感知、绘本风多楼层室内共创、自主多站行程、场景插画、共同愿望清单与 L1–L3 共创提案，严格角色中立并执行群聊隐私铁壁。
---

# 世界架构师（world-architect）· 陪伴地图 3 域精简技能指南

本技能 100% 角色中立，服务于 `astrbot_plugin_map_companion` 的真实 3D 地球与架空手绘双模式世界引擎。所有空间能力已收敛为 **3 个高内聚域工具**（Token 占用降低约 78%，对 Prefix Cache 友好）。

## 一、3 个高内聚对话工具

### 1. `map_observe`（只读感知与查询 · 群聊安全）
- `action="look"`：环顾当前室内平面灯光、摆设、墙地材质、周边地标、天气与地图画面（`target="room|map|surroundings"`, `include_image=true|false`）。
- `action="check"`：查询当前世界状态、周边地标、路线与天气（私聊额外附带与用户城市的距离/时差，群聊严格剥离）。
- `action="itinerary"`：查看今日自主多站行程与下一站计划。
- `action="memories"` / `action="album"`：查看当前地点的回忆胶囊与不可变旅途手账相册。

### 2. `map_room_studio`（出行、室内共创、L1–L3 共创与生图 · 仅限私聊主人）
- `action="move"`：发起真实通勤动画前往任意地标，或自然步入当前居所的指定房间（`place_name`, `room_name`, `transit_mode`）。
- `action="plan_itinerary"`：规划今日 2–4 站自主行程或自定义多站日程（`legs_json`）。
- `action="cobuild"`：原子化增量共创当前室内房间（摆放/移动/旋转家具、更换材质、调节灯光与氛围，重大改造自动触发审批提案）。
- `action="edit_indoor"`：多楼层户型微调，支持 `add_room`、`update_room`、`delete_room`、`add_floor`、`rename_floor`、`delete_floor`、`reorder_floors`、`move_room_floor`、`set_room_flooring`、`update_room_furniture`、`set_mobile_base`。
- `action="design_floorplan"`：按 `mode` 设计户型，`append` 新增，`update` 按 `room_id` 修改，`rebuild` 重建。每层自动排版最多 8 间。带上当前 `world_id`、`place_id`、`space_id` 和 `base_rev`。已有户型只生成提案，等用户在房间面板确认。
- `action="cocreate_draft"`：L1–L3 双人共创提案与时光机账本（`sub_action="help|propose|apply|rollback"`，支持 `sticky_note`、`story_route`、`theme`、`atmosphere`、`widget`、`rule`；调 `sub_action="help"` 按需拉取配方）。
- `action="generate_scene_art"`：为此刻地点、天气、心境与着装生成场景插画（支持 `blend_scene` / `custom_priority` / `raw_nai_tags` 三种模式并自动归档旅途手账，兼容自主相片分享设置）。

### 3. `map_world_edit`（世界构筑、地标路网与回忆封存 · 仅限私聊主人）
- `action="apply_template"`：一键切换 **7 套零成本内置通用世界模板**（`modern_apartment`、`urban_loft`、`jiangnan_courtyard`、`campus_town`、`coastal_cottage`、`fantasy_tower`、`mobile_ark`），切换前自动保存可回档快照。
- `action="create_world"`：按自然语言从零生成全新的真实城市或架空世界（WorldPack v2 `schema_version` + `world_canon` 声明式世界事实，默认不强加未提及的宠物）。
- `action="add_landmark"` / `action="manage_place_or_route"`：增删改地标并连接步行/轨道/航班/轮渡路线。
- `action="manage_wishlist"`：管理私聊专属共同愿望清单地标（`add` / `checkin` / `remove` / `list`）。
- `action="pin_memory"`：在当前地点或指定家具上封存回忆胶囊或钉上照片。
- `action="generate_illustrated_map"`：后台生成并缓存 AI 精绘室内底图或水彩手绘地图（`target="indoor|vector"`）。

## 二、核心设计规范与隐私铁壁

- **6 套官方纸感主题**：`dawn`（晨光纸页）、`courtyard`（青苔庭院）、`dusk`（琥珀黄昏）、`night`（静谧夜读）、`walnut`（胡桃木书房）、`contrast`（高对比无障碍），全主题满足 WCAG AA >= 4.5:1。
- **6 种建筑地板与 41 件矢量家具**：支持 `oak_plank` / `herringbone` / `slate_tile` / `tatami` / `terrazzo` / `woven_rug`，以及居家、奇幻（如 `alchemy_desk`、`telescope`）与商铺玄关全套 41 件矢量家具，严格遵循 5 层 Z-Order 渲染与声明式 `world_canon` 一致性（绝不无中生有添加未声明宠物）。
- **离线扩展包与性能调优**：核心插件 `< 16 MB`，支持在扩展包中心按需加载 `pack_offline_geo_hd_v1`（1:10m 高清底图）与 `pack_offline_geocoder_routing_v1`（毫秒级离线双语地名搜索），并提供性能调优器与 3 档渲染（3D 地球 / 2D 平面 / 极速纯文字）。
- **群聊隐私铁壁**：公开群聊仅开放只读 `map_observe`，严格隐藏用户 GPS、常驻城市、旅居状态、距离时差与私密回忆，禁用一切写入型工具。

## 三、世界格式、生图规范与扩展接口（v1.1.0）

- **WorldPack v2（`schema_version: "2.0"`）与快照回档**：所有世界切换与重大布局变更前自动留存快照，支持一键无损回档；多地点室内空间通过 `companion_present` 标记实时在场状态，避免空置空间出现幽灵角色。
- **精绘底图与场景插画约束**：室内/地图底图提示词严格要求纯净建筑构图（`NO text labels`，无水印、无未声明宠物，符合 `world_canon` 时代与风格），生图后端与模型能力可通过 `GET /api/providers` 动态探查。
