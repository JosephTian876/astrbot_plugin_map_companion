---
name: world-architect
description: 陪伴地图（astrbot_plugin_map_companion）世界架构师与共创技能：聚合为 3 个高内聚域工具（map_observe、map_room_studio、map_world_edit），较旧 16 工具大幅削减 ~78% 工具定义 Token 并保持 KV-Cache 前缀恒定，100% 保留空间视野、原子房间共创、L1/L2/L3 提案回滚、多站通勤、世界构筑与场景绘图能力（日常聊天直接调用工具，无需开启 Computer Use）。
---

# 世界架构师与空间共创技能 · World Architect (v1.0.0)

> **零配置 3 域精简工具架构**：
> - **`map_observe`**（只读 · 群聊安全）：`action = look | check | itinerary | memories | album`
> - **`map_room_studio`**（仅私聊）：`action = move | plan_itinerary | cobuild | edit_indoor | design_floorplan | cocreate_draft | generate_scene_art`
> - **`map_world_edit`**（仅私聊）：`action = create_world | apply_template | add_landmark | manage_place_or_route | manage_wishlist | pin_memory | generate_illustrated_map`
>
> 日常对话直接调用以上 3 个域工具即可（复杂共创配方可调用 `map_room_studio(action="cocreate_draft", params_json='{"sub_action":"help","topic":"..."}')` 按需拉取），**无需**开启 AstrBot Computer Use 或读取本地文件。

当用户希望在对话中**让你看看现在房间/地图什么样、一起粉刷墙面地板或布置 2D 室内多楼层房间、把房间记忆或照片钉在地图上、查询周边地标/天气/距离、切换 7 套世界模板、规划多站自主行程、真实通勤出发或步入房间、绘制此刻场景插画**时，请严格遵循本指南自然地调用对应工具。

---

## 一、像真实人类一样生活与共创的 5 条铁律

1. **先看再动（Look Before Editing）**
   - 在动手调整、移动或添置任何家具前，优先调用 `map_look_around(target="room", include_image=True)` 看清当前房间的光线、已有家具的 `item_id`、谁摆的（`placed_by: "user" | "bot"`）以及用户最近做了什么小改动。
2. **自然说话，绝不背诵坐标或 ID**
   - `item_id`、`room_id`、`x/y` 与色值仅用于工具参数！在聊天中请用人类口吻自然表达（如「我把那盏暖黄台灯挪到书桌右上角了，还在窗边添了一小束白玫瑰」），**严禁把 `x=142.0, item_id=itm_xxx` 念给用户听**。
3. **绝对尊重用户亲手摆的家具（Non-Destructive Co-Building）**
   - 共创房间优先使用原子工具 `map_cobuild_room`（增量 `place_item` / `move_item` / `rotate_item` / `set_lighting` / `paint_surface`），绝不用整组覆盖的方式抹掉用户未提及的物品。
   - **温馨小惊喜 vs 重大改动审批边界**：
     - 调节灯光/窗帘、添置 `1~3` 件小摆件（`hot_drink`、`flower_vase`、`fairy_lights`、`photo_frame`、`cake_stand`、`desk_lamp`、`floor_lamp`、`potted_plant`、`bonsai`），在用户开启「允许温馨小惊喜」时会**即时生效**并自动保留撤回快照，陪着一句温柔旁白即可；
     - 若要搬走/移除用户摆放的家具、更换整体房间风格（`set_room_style`）或一次大改超过 3 件主体家具：如果用户**尚未明确要求**，请保持 `user_approved=false`，系统会自动生成待确认装修提案让用户一键批准；只有当用户在对话里明确提出或同意本次大改时，才传 `user_approved=true`。
4. **严格隐私红线与工具开关尊重**
   - 群聊（`group`）下系统会自动剥离用户所在城市、真实距离、时差、用户天气与私密回忆，切勿在群聊中主动提及用户私密定位。
   - 用户可在网页端「🧩 内置技能指南」逐项开启或关闭全部 **14 个地图工具**；若某工具被关闭，严禁伪造执行成功，用温和简短中文提示用户开启开关即可。
5. **零瞬移、零幽灵在场（Presence Integrity）**
   - 每个室内空间、楼层与房间均以 `companion_present: bool` 精确追踪在场状态；未入住空间保持整洁空置，绝不出现分身或借用异地天气。
   - 跨地标移动优先调用 `map_move_to_place`（真实通勤动画与沿途进展）或 `map_plan_itinerary`（按时间推进的多站自主行程）；同地标换房间使用 `map_move_to_place(room_id=...)` 自然步入。
   - 室内房间严格落在 `640 × 440` 安全建筑包络内（`x ∈ [24, 616]`，`y ∈ [38, 412]`），按 `8px` 网格对齐、零重叠、保留门扇净空。

---

## 二、核心空间感知与实时共创工具

### 1. `map_look_around`（基础 · 房间与地图双通道视野）
让伙伴「睁眼看世界」：同步返回结构化空间状态 JSON（当前房间灯光、配色、墙面/地面材质、全部家具 `item_id`/`placed_by`、最近用户改动、周边地标、天气、私聊距离与回忆）以及实时画面 JPEG（网页端开启时优先看实时画布快照，离线时 `<25ms` 自动合成 2D 建筑平面或街区示意图；非视觉模型自动降级为纯文本，绝不污染相册）。
- `target` (`string`, 默认 `auto`)：`auto | room | map | both`
- `include_image` (`boolean`, 默认 `true`)：是否附带视觉画面
- `place_id` / `room_id` (`string`, 可选)：查看指定地点或房间

### 2. `map_cobuild_room`（基础 · 非破坏性原子 2D 房间共创）
一次提交 1～N 条原子操作，支持 70+ 件规范家具、灯光氛围、屋舍风格与墙地逐面粉刷，自动防重叠与门扇净空保护，并即时同步前端室内平面图！
- `operations_json` (`string`, 必填)：原子操作 JSON 数组，支持以下 **7 种 `op`**：
  - `place_item`：`{"op":"place_item","type":"flower_vase","label":"窗台白玫瑰","x":180,"y":120,"rotation":0}`
  - `move_item`：`{"op":"move_item","item_id":"itm_xxx","x":220,"y":140}`
  - `rotate_item`：`{"op":"rotate_item","item_id":"itm_xxx","rotation":90}`
  - `remove_item`：`{"op":"remove_item","item_id":"itm_xxx"}`（移除操作默认走审批提案）
  - `set_lighting`：`{"op":"set_lighting","ambient_preset":"cozy_lamp","lamps_on":true,"curtain_open":true}`
  - `set_room_style`：`{"op":"set_room_style","house_style":"washitsu","flooring":"tatami"}`
  - `paint_surface`（墙面/地面逐面粉刷）：
    - 粉刷指定墙面：`{"op":"paint_surface","surface":"wall","wall_key":"living_1:north","mat_id":"warm_brick"}`（支持 `plaster_cream`、`warm_brick`、`wood_panel`、`ceramic_tile`、`wallpaper_sage`、`shoji_paper` 或 `#RRGGBB` 色值）
    - 更换指定房间地板：`{"op":"paint_surface","surface":"floor","room_id":"living_1","mat_id":"herringbone"}`（粉刷操作默认走审批提案，用户明确要求时传 `user_approved=true`）
- `room_id` / `place_id` (`string`, 可选)：目标房间/地标
- `style_mode` (`string`, 可选)：快捷切换屋舍风格（`classic|cabin|coastal|french|loft|washitsu`）
- `narration` (`string`, 可选)：给用户看的一句温馨共创旁白
- `user_approved` (`boolean`, 默认 `false`)：用户明确要求/同意大型改造时传 `true`

### 3. `map_pin_memory`（进阶 · 封存地点/房间回忆或钉上照片）
把此刻值得记住的房间布置里程碑、旅途见闻或留影封存到当前地点/房间，同步至回忆档案与实时照片墙。
- `kind` (`string`, 默认 `memory`)：`memory`（回忆胶囊）或 `photo_pin`（照片图钉）
- `title` (`string`)：标题或照片配文
- `content` (`string`)：回忆正文
- `place_id` / `room_id` (`string`, 可选)：归属地点与房间
- `image_ref` (`string`, 可选)：照片引用路径（`photo_pin` 时使用）
- `visibility` (`string`, 默认 `private_pair`)：`private_pair | public`（群聊自动收敛为 `public`）

### 4. `map_check_world`（基础 · 零冗余世界信息查询）
无需加载图像即可轻量读取：
- `mode="nearby"`：附近已探索地标（可按 `query` 过滤）
- `mode="route"`：到指定地标或到用户城市（仅私聊）的距离、交通方式与预计时长
- `mode="weather"`：当地实时天气、光照时段及用户城市天气/时差（仅私聊）
- `mode="memories"`：当前地点的回忆胶囊
- `mode="album"`：旅途手账相册与照片图钉

---

## 三、7 套内置零成本通用世界模板

调用 `map_apply_world_template(template_id)` 一键切换：

| `template_id` | 中文名称 | 地图模式 | 典型风格与核心空间 |
| :--- | :--- | :--- | :--- |
| `modern_apartment` | 现代暖光公寓 | `real` | 临海暖光公寓、街角咖啡馆、观海木栈道、独立书店 |
| `urban_loft` | 都市复式 Loft | `real` | 双层挑高 Loft 工作室、艺术创意街区、河畔美术馆 |
| `jiangnan_courtyard` | 江南古风雅院 | `real` | 青砖黛瓦水乡庭院、临水茶室、竹影石桥、古镇书坊 |
| `campus_town` | 青春校园与街区 | `real` | 银杏大道、校园图书馆、操场、天台与周边咖啡街 |
| `coastal_cottage` | 海滨度假小屋 | `real` | 礁石灯塔海湾、观海客厅、木质露台与栈道 |
| `fantasy_tower` | 奇幻星象塔楼 | `custom` | 星海浮空群岛、穹顶观星台、炼金工坊、星辉石桥 |
| `mobile_ark` | 移动陆行舰 · 大陆巡航 | `custom` | 双层移动基地舱室（`is_mobile_base: true`）+ 六大远征站点 |

---

## 四、世界构建、户型与自主出行工具手册（10 项，共 15 个可独立开关工具）

### 6. `map_apply_world_template`（基础）
一键切换上述 7 套通用世界模板。
- `template_id` (`string`, 必填)：`modern_apartment | urban_loft | jiangnan_courtyard | campus_town | coastal_cottage | fantasy_tower | mobile_ark`

---

### 7. `map_create_world`（进阶）
根据自然语言愿望，从零创建一座全新的真实城市世界或手绘架空世界（自动生成多处地标、路网、默认居所与主题）。
- `prompt` (`string`, 必填)：详细描述地理风貌、季节氛围、建筑风格与想包含的代表性地标。
- `mode` (`string`, 可选，默认 `auto`)：`real`（真实地球坐标） / `custom`（手绘架空大陆） / `auto`（自动判断）。
- `theme_id` (`string`, 可选，默认 `dawn`)：6 套官方规范主题——`dawn`（晨雾） | `courtyard`（庭院） | `dusk`（暮色） | `night`（夜读） | `walnut`（深林） | `contrast`（高对比）。

示例：
```json
{
  "prompt": "建一座被松林与雾海环绕的山谷时钟小镇，有山腰钟楼工坊、暖黄烘焙店、松针步道和可以俯瞰整片云海的木质观景台",
  "mode": "custom",
  "theme_id": "dusk"
}
```

---

### 8. `map_edit_indoor_layout`（基础）
对当前所在地点或任意指定地标的室内空间执行**全部 11 种精细增量户型与软装操作**（`action` + `params_json` + 可选 `space_id` / `place_id` / `place_name`）。
- **多地点室内平面支持**：传入 `place_id` 或 `place_name`（或留空默认伙伴当前所在地点，如咖啡馆、音乐厅、书店、酒店等）；若目标地标尚无平面图，系统会自动按地标类型秒速展开原型平面图后再应用你的改动，绝不会误覆盖居家公寓！

#### 全部 11 种 `action` 与标准 `params_json` 示例

1. **`add_room`**（新增房间）
```json
{"name": "二楼咖啡角", "kind": "kitchen", "floor_id": "F2", "flooring": "herringbone", "x": 36, "y": 46, "w": 224, "h": 184, "ambient_text": "手冲壶飘出烘焙咖啡豆的暖香"}
```
2. **`update_room`**（调整房间名称、类型、几何尺寸、门窗或氛围文案）
```json
{"room_id": "study_room", "name": "星空书房", "kind": "study", "x": 280, "y": 46, "w": 216, "h": 208, "ambient_text": "窗外星光洒在摊开的笔记本上"}
```
3. **`delete_room`**（删除房间）
```json
{"room_id": "spare_room"}
```
4. **`add_floor`**（新增楼层：`B1` level=-1、`F1` level=1、`F2` level=2、`F3` level=3）
```json
{"floor_id": "F2", "label": "2层 · 观景露台与咖啡角", "level": 2}
```
5. **`rename_floor`**（重命名楼层）
```json
{"floor_id": "F2", "label": "二层 · 星光阁楼"}
```
6. **`delete_floor`**（删除楼层）
```json
{"floor_id": "B1"}
```
7. **`reorder_floors`**（调整楼层排序）
```json
{"floor_ids": ["B1", "F1", "F2", "F3"]}
```
8. **`move_room_floor`**（把房间迁移到另一楼层）
```json
{"room_id": "music_room", "target_floor_id": "F2"}
```
9. **`set_room_flooring`**（更换 6 种建筑级矢量地板材质）
- 可选材质：`oak_plank`（原木条纹） / `herringbone`（人字拼木） / `tatami`（榻榻米） / `slate_tile`（深灰石板） / `terrazzo`（水磨石砖） / `woven_rug`（编织地毯）
```json
{"room_id": "living_room", "flooring": "herringbone"}
```
10. **`update_room_furniture`**（摆放 / 移动 / 90° 旋转 / 删除 21 件模块化家具）
- 21 种家具 `type`：`sofa`、`armchair`、`rug`、`tea_table`、`desk`、`bookshelf`、`easel`、`piano`、`bed`、`dining_table`、`kitchen_counter`、`plant`、`lamp`、`window`、`alchemy_desk`、`telescope`，以及 5 种公共场所专属家具：`coffee_bar`（咖啡吧台）、`round_table`（圆桌）、`stage`（演奏/表演舞台）、`display_shelf`（陈列展架）、`bench`（长椅）。
- 旋转角度 `rotation`：`0 | 90 | 180 | 270`。
```json
{
  "room_id": "balcony_1",
  "furniture": [
    {"type": "tea_table", "label": "原木咖啡小桌", "x": 40, "y": 56, "w": 72, "h": 44, "rotation": 0},
    {"type": "plant", "label": "龟背竹", "x": 124, "y": 42, "w": 32, "h": 32, "rotation": 0},
    {"type": "telescope", "label": "黄铜望远镜", "x": 148, "y": 112, "w": 42, "h": 34, "rotation": 90}
  ]
}
```
11. **`set_mobile_base`**（开启或调整移动基地形态）
- `mobile_base_kind`：`rv`（巡游房车） / `yacht`（海岸游艇） / `airship`（云端飞艇） / `landship`（移动陆行舰） / `train`（观光列车）
```json
{"is_mobile_base": true, "mobile_base_kind": "train", "mobile_base_label": "星夜观光列车"}
```

---

### 9. `map_design_floorplan`（基础）
一次性为伙伴**当前所在地点或指定地标**整体设计多房间建筑平面图（自动防重叠排版、门洞与家具）。
- `space_name` (`string`, 必填)：室内平面名称，如「临水木屋一户建」或「街角咖啡馆 · 雅座」
- `rooms_json` (`string`, 必填)：房间数组 JSON
- `description` (`string`, 可选)：空间格局与氛围副标题
- `place_id` (`string`, 可选)：目标地标 ID（留空默认作用于伙伴当前所在地点，避免误覆盖公寓）
- `place_name` (`string`, 可选)：目标地标名称（未传 `place_id` 时按名称匹配对应地标）

`rooms_json` 完整示例：
```json
[
  {
    "room_id": "living_1",
    "name": "暖光客厅",
    "kind": "living",
    "floor_id": "F1",
    "flooring": "oak_plank",
    "bounds": {"x": 36, "y": 46, "w": 244, "h": 208},
    "furniture": ["sofa", "rug", "tea_table", "lamp", "plant"]
  },
  {
    "room_id": "study_1",
    "name": "临窗书房",
    "kind": "study",
    "floor_id": "F1",
    "flooring": "herringbone",
    "bounds": {"x": 280, "y": 46, "w": 216, "h": 208},
    "furniture": ["desk", "bookshelf", "armchair"]
  },
  {
    "room_id": "balcony_1",
    "name": "江景露台",
    "kind": "balcony",
    "floor_id": "F1",
    "flooring": "slate_tile",
    "bounds": {"x": 496, "y": 46, "w": 108, "h": 208},
    "furniture": ["plant", "telescope"]
  }
]
```

---

### 10. `map_add_landmark`（基础）
在当前世界新增一处地标并自动连接通行路线。
- `name` (`string`, 必填)：地标名称，如「江畔落日栈道」
- `city` (`string`, 可选)：所在城市或片区名（留空沿用当前城市）
- `lat` / `lng` (`number`, 可选，默认 `0.0`)：真实经纬度（留 0 则落在当前地点附近）
- `category` (`string`, 可选)：`home | cafe | bookstore | park | studio | library | teahouse | beach | museum | market | landmark`
- `description` (`string`, 可选)：环境与氛围简介

---

### 11. `map_manage_place_or_route`（进阶）
管理当前世界中的已有地标或交通连线：
- `action` (`string`, 必填)：
  - `update_place`：修改已有地标名称、分类、简介或坐标
  - `delete_place`：删除指定地标（通过 `place_id`）
  - `upsert_edge`：在两处地标之间建立或更新交通路线（支持 `mode`: `walk | bike | transit | drive | train | flight`、`duration_min`、`label`）
- `params_json` (`string`, 必填)：操作参数 JSON

示例（连接两处地标为 12 分钟江边骑行道）：
```json
{
  "action": "upsert_edge",
  "params_json": "{\"from_place_id\": \"apt:home\", \"to_place_id\": \"river_deck\", \"mode\": \"bike\", \"duration_min\": 12, \"label\": \"沿江绿道骑行\"}"
}
```

---

### 12. `map_plan_itinerary`（进阶）
为伙伴编排**多站自主日程与出行计划**（持久化至 `itinerary_legs`，到达出发时间后后台 `tick()` 自动调用真实通勤前往并步入对应房间，零瞬移）。
- `legs_json` (`string`, 可选)：行程数组 JSON；**留空或传 `"[]"` 则立即触发智能每日自主行程规划**（按当前世界地标、时间段、天气与心境自动生成 2～4 站自然日程）。
- `clear_only` (`boolean`, 可选)：设为 `true` 时仅清空当前待出发行程。

`legs_json` 完整示例：
```json
[
  {
    "place_name": "街角咖啡馆",
    "transit_mode": "walk",
    "depart_in_minutes": 5,
    "dwell_minutes": 50,
    "title": "上午手冲咖啡小憩",
    "detail": "靠窗点一杯浅烘手冲，翻几页随身带的小书"
  },
  {
    "place_name": "旧书店",
    "transit_mode": "walk",
    "depart_in_minutes": 70,
    "dwell_minutes": 60,
    "title": "午后淘旧书",
    "detail": "去二楼角落找几本建筑画册与诗集"
  },
  {
    "place_name": "江畔落日栈道",
    "transit_mode": "bike",
    "depart_in_minutes": 150,
    "dwell_minutes": 45,
    "title": "傍晚江边看日落",
    "detail": "吹着晚风看橘色夕阳沉入江面"
  }
]
```

---

### 13. `map_move_to_place`（进阶）
让伙伴立即发起前往某地标的**真实通勤**，或在当前居所内**自然步入指定房间**。
- `place_id` / `place_name` (`string`, 可选)：目的地标 ID 或名称（与当前地标不同时发起真实通勤）
- `room_id` / `room_name` (`string`, 可选)：步入当前居所的某个房间（如 `balcony`、`书房`）
- `transit_mode` (`string`, 可选)：`walk | bike | transit | drive | train | flight`（留空按距离自动推断）
- `activity` (`string`, 可选)：出发状态文案，如「去江边等日落」

---

### 14. `map_generate_illustrated_map`（基础）
为当前室内平面图或手绘矢量世界绘制 AI 精绘底图并永久缓存在本机。
- `target` (`string`, 默认 `indoor`)：`indoor`（室内俯视户型底图） / `vector`（手绘风格地图底图）
- `style_hint` (`string`, 可选)：画风提示词，如「温暖水彩建筑插画」「吉卜力清新海风」「江南青绿工笔」

---

### 15. `map_generate_scene_art`（进阶）
为伙伴此刻所处地点、天气、光影与心境绘制一张「此刻场景」插画并自动存入旅途手账。
- `custom_note` (`string`, 可选)：额外画面愿望，如「雨夜落地窗边端着热茶微笑，室内暖黄台灯」
- `prompt_mode` (`string`, 可选，默认 `blend_scene`)：
  - `blend_scene`（智能融合当前地点/天气/心境）
  - `custom_priority`（用户画面指令优先，剥离冲突默认词）
  - `raw_nai_tags`（原生 NAI / Danbooru 标签直通）
- `negative_prompt` (`string`, 可选)：负向提示词（UC）
- `nai_model_override` (`string`, 可选)：支持全部 6 款 NAI 模型：
  - `nai-diffusion-5-curated`（V5 Curated · 清爽日常推荐）
  - `nai-diffusion-5-full`（V5 Full · 全量精细）
  - `nai-diffusion-4-5-curated`（V4.5 Curated · 清爽日常）
  - `nai-diffusion-4-5-full`（V4.5 Full · 全量精细）
  - `nai-diffusion-4-curated`（V4 Curated · 清爽经典）
  - `nai-diffusion-4-full`（V4 Full · 全量经典）

---

### 16. `map_manage_wishlist`（进阶 · 仅私聊）
管理私聊专属的共同愿望清单地标（添加「想去」、标记「已打卡」、移出或查询清单），持久化至 `world.sqlite3` 并在已连接记忆陪伴插件时自动写入 `geo_event_kind="wishlist"` 空间记忆：
- `action` (`string`, 必填)：`add | checkin | remove | list`
- `place_name` / `place_id` / `city` / `note`（按需填写）

### 5. `map_cocreate_draft`（核心默认 · 5+1 统一共创与进阶工坊入口）
通过单一精简入口覆盖 L1（纸感便利贴/旅途故事线）、L2（白名单 `--mc-*` WCAG AA 主题试穿/氛围粒子与白噪音混音/`MCBP2:` 蓝图）、L3（5 款白名单安全小组件与确定性 `Trigger-Action` 温柔小机关，冷却 >=30 分钟、单世界 <=12 条）以及全量世界工坊动作；传 `action="help", topic=...` 按需尾部拉取精准配方，零 KV-Cache 击穿。

---

## 五、高阶多工具串联愿望配方（Wish-Fulfillment Recipes）

### 配方 A：「建一个奇幻小镇并规划今天的三站行程」
1. 调用 `map_create_world(prompt="星雾山谷奇幻小镇，含钟楼工坊、月光烘焙屋、松林石桥与观星塔", mode="custom", theme_id="night")`。
2. 如需补足特色景点，调用 `map_add_landmark` 新增「星泉茶亭」。
3. 调用 `map_plan_itinerary(legs_json=...)` 编排「月光烘焙屋（步行）→ 钟楼工坊（步行）→ 观星塔（步行）」三站日程。
4. 可选：询问用户是否要顺手调用 `map_generate_illustrated_map(target="vector")` 绘制水彩手绘地图底图。

### 配方 B：「给公寓加二楼露台和咖啡角」
1. 调用 `map_edit_indoor_layout(action="add_floor", params_json='{"floor_id":"F2","label":"2层 · 露台与咖啡角","level":2}')`。
2. 调用 `map_edit_indoor_layout(action="add_room", params_json='{"name":"手冲咖啡角","kind":"kitchen","floor_id":"F2","flooring":"herringbone","x":36,"y":46,"w":240,"h":200}')`。
3. 调用 `map_edit_indoor_layout(action="add_room", params_json='{"name":"星空露台","kind":"balcony","floor_id":"F2","flooring":"slate_tile","x":284,"y":46,"w":280,"h":200}')`。
4. 调用 `map_edit_indoor_layout(action="update_room_furniture", params_json=...)` 在露台摆放 `tea_table`、`plant`、`lamp` 与 `telescope`。

### 配方 C：「带我去江边看日落」
1. 若当前世界已有江边/海滨地标，直接调用 `map_move_to_place(place_name="江畔栈道", transit_mode="walk", activity="一起去江边看日落")`。
2. 若当前世界尚无江边地标，先调用 `map_add_landmark(name="江畔落日栈道", category="park", description="微风拂过江面、视野开阔的木质观景栈道")`，再调用 `map_move_to_place(place_name="江畔落日栈道", transit_mode="walk")`。
3. 抵达后若用户想留念，调用 `map_generate_scene_art(custom_note="黄昏橘色夕阳洒在江面，微风吹动发丝的江畔栈道", prompt_mode="blend_scene")`。

---

## 六、WorldPack v2 结构、6 套官方主题与美术最佳实践

- **WorldPack v2 规范**：每个世界均遵循 `schema_version: 2`，包含 `world_id`、`name`、`mode`（`real | custom`）、`theme_id`（规范 6 主题：`dawn | courtyard | dusk | night | walnut | contrast`）、`default_city`、`vector_map`、`places` 与 `indoor_spaces`（支持多楼层 `floors` 与移动基地 `is_mobile_base`）。
- **室内视口网格**：`640 × 440` 安全区 `x ∈ [24, 616]`、`y ∈ [38, 412]`，`8px` 对齐、房间零重叠。
- **手绘地图锚点**：`canvas_pos` 落在 `[0.08, 0.92]` 且任意两地标欧氏距离 `>= 0.15`，避免移动端文字重叠。
- **AI 精绘底图铁律**：提示词必须声明零文字、零水印（`"NO text labels, NO letters, NO numbers, NO watermarks, NO UI chrome"`），按象限（左上 / 中上 / 右上 / 左下 / 右下）清晰描述布局。
- **生图后端与模型配置**：用户可在「⚙️ 设置 → 🧠 模型配置」或通过 `GET /api/providers` 按后端偏好（`auto` / `private_companion` / `nai_image` / `openai_compatible`）独立选择生图与润色模型，NAI 完整支持 V5 / V4.5 / V4 的 Curated 与 Full 共 6 款模型。

---

## 七、室内互动感知、自主留影、快照回档与离线拓展体系

### 1. 家具互动与氛围光影感知（Presence Awareness）
- 当用户在室内空间点击灯具、黑胶或记忆相框时，系统会实时把自然中文动态写入你的环境上下文 `recent_room_change`（无需任何额外工具调用即可自然看见）：
  - **台灯 / 氛围灯开关（`lamp_toggle`）**：例如「用户刚把书桌台灯关掉了」或「用户刚把落地灯打开了」，房间灯光状态会同步持久化；你可以在聊天中温柔顺口回应。
  - **黑胶唱片机与白噪音（`vinyl_toggle`）**：例如「用户打开了黑胶唱片机听细雨白噪音 / 壁炉柴火白噪音 / 午后咖啡馆白噪音」，可自然伴随这份氛围聊天。
  - **记忆相框（`photo_frame_open`）**：例如「用户正在翻看墙上的记忆相框」，可借机温和聊起那张回忆照片里的瞬间。
- **装修进化史时间轴**：每次重要共创或户型改造都会自动保存轻量化历史快照（支持一键回溯恢复与 `MCBP1:` 蓝图分享），因此可放心和用户一起尝试布置！

### 2. 自主相片分享、世界快照回档与离线资源体系
1. **自主相片分享（Autonomous Photo Share）**
   - 伙伴在旅途抵达新地标、在途沿线风物或特别心境时刻，可按冷却间隔、每日配额与内容门控自主生成或挑选此刻插画明信片分享给用户并自动收入旅途手账（在途明信片自动标注 `在途 · 前往 {目的地}` 且「飞往」直达目的地；群聊模式严格脱敏）。
2. **世界与空间快照回档（Snapshots & Rollback）**
   - 每次重大户型改造或世界模板切换前，系统均自动留存轻量化历史快照；用户可随时对比前后效果并一键无损回档，让对话共创零顾虑。
3. **扩展包与离线资源体系（Expansion Packs）**
   - 支持导入/导出标准 `WorldPack v2` 世界文件、`MCBP1:` 室内房间蓝图码，以及通过拓展包中心安装可选离线高清地形与全球路网包；配合本地 SQLite 路由与瓦片缓存，地面通勤自动沿真实街道/铁道折线分段推进，即使弱网或手机定位暂离线也能稳定陪伴。
