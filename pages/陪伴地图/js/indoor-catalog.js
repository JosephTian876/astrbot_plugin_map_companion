/**
 * 陪伴地图 · 室内空间常量目录与纯 2D 辅助工具 (indoor-catalog.js)
 * ----------------------------------------------------------------------------
 * - 零 WebGL / Three.js 依赖，供 2D 建筑平面渲染器、室内工坊外壳与可选扩展包共享。
 * - 包含规范家具目录、房屋主题风格、灯光预设、白噪音音景与进化史版本标准化工具。
 */

export const ROOM_PX_TO_M = 0.018;
export const WALL_HEIGHT_M = 2.45;
export const DEFAULT_RENDER_MODE = "2d";

export const HOUSE_STYLE_OPTIONS = Object.freeze([
  Object.freeze({ id: "classic", label: "经典暖居" }),
  Object.freeze({ id: "cabin", label: "原木林屋" }),
  Object.freeze({ id: "coastal", label: "蔚蓝海风" }),
  Object.freeze({ id: "french", label: "法式奶油" }),
  Object.freeze({ id: "loft", label: "工业阁楼" }),
  Object.freeze({ id: "washitsu", label: "和风茶居" }),
]);

export const LIGHTING_PRESETS = Object.freeze([
  Object.freeze({ id: "natural", label: "自然采光", ambient: "natural", hour: null, lampsOn: null }),
  Object.freeze({ id: "warm_night", label: "暖黄夜灯", ambient: "night", hour: 21.5, lampsOn: true }),
  Object.freeze({ id: "sunset", label: "落日余晖", ambient: "golden_hour", hour: 17.6, lampsOn: true }),
]);

export const FURNITURE_PICKER_CATEGORIES = Object.freeze([
  Object.freeze({ id: "living", label: "客厅暖光", items: Object.freeze(["sofa", "l_sofa", "armchair", "coffee_table", "rug", "fireplace", "floor_lamp", "desk_lamp", "fairy_lights", "photo_frame", "cat_tree", "pet_bed"]) }),
  Object.freeze({ id: "bedroom", label: "卧室休憩", items: Object.freeze(["bed", "double_bed", "bunk_bed", "nightstand", "wardrobe", "vanity", "hammock", "mirror"]) }),
  Object.freeze({ id: "study", label: "书房音乐", items: Object.freeze(["desk", "study_desk", "grand_piano", "upright_piano", "bookshelf", "easel", "telescope", "vinyl_player", "guitar_stand", "aquarium"]) }),
  Object.freeze({ id: "kitchen", label: "厨餐咖啡", items: Object.freeze(["dining_table", "cafe_table", "tea_table", "coffee_bar", "espresso_machine", "hot_drink", "flower_vase", "cake_stand", "pastry_case", "fridge"]) }),
  Object.freeze({ id: "outdoor", label: "绿植微景", items: Object.freeze(["potted_plant", "monstera", "bonsai", "hanging_plant", "flower_box", "sakura_tree", "pine_tree", "fountain"]) }),
  Object.freeze({ id: "bath", label: "卫浴玄关", items: Object.freeze(["bathtub", "shower", "sink_vanity", "shoe_rack", "coat_rack", "luggage"]) }),
]);

const CATALOG_DEFS = [
  ["bed", "bedroom", "单人暖床", 1.35, 2.05, 0.92, "floor", "inspect"],
  ["double_bed", "bedroom", "云朵双人床", 1.85, 2.1, 0.98, "floor", "inspect"],
  ["bunk_bed", "bedroom", "原木上下铺", 1.25, 2.05, 1.88, "floor", "inspect"],
  ["nightstand", "bedroom", "床头边柜", 0.56, 0.48, 0.58, "floor", "inspect"],
  ["wardrobe", "bedroom", "双门原木衣柜", 1.35, 0.62, 2.05, "wall", "inspect"],
  ["vanity", "bedroom", "梳妆台与圆镜", 1.05, 0.52, 1.38, "wall", "inspect"],
  ["hammock", "bedroom", "编织吊床", 2.1, 0.95, 1.05, "floor", "inspect"],
  ["desk", "study", "原木书桌", 1.45, 0.72, 0.78, "floor", "inspect"],
  ["study_desk", "study", "临窗写字台", 1.55, 0.76, 1.08, "floor", "inspect"],
  ["gaming_desk", "study", "双屏电竞书桌", 1.65, 0.8, 1.15, "floor", "lamp"],
  ["grand_piano", "study", "音乐会大三角钢琴", 1.68, 1.52, 1.12, "floor", "audio"],
  ["upright_piano", "study", "立式木纹钢琴", 1.48, 0.64, 1.22, "wall", "audio"],
  ["bookshelf", "study", "整墙原木书架", 1.45, 0.34, 1.78, "wall", "inspect"],
  ["easel", "study", "松木画架与画布", 0.72, 0.68, 1.62, "floor", "inspect"],
  ["telescope", "study", "黄铜观星望远镜", 0.74, 0.74, 1.48, "floor", "inspect"],
  ["sewing_table", "study", "手作缝纫工作台", 1.15, 0.6, 0.95, "floor", "inspect"],
  ["vinyl_player", "study", "复古黑胶唱片柜", 0.86, 0.5, 0.84, "floor", "audio"],
  ["guitar_stand", "study", "原木民谣吉他架", 0.54, 0.48, 1.06, "floor", "audio"],
  ["aquarium", "study", "生态景观鱼缸", 1.15, 0.48, 1.18, "floor", "lamp"],
  ["alchemy_desk", "study", "草本调香实验案", 1.42, 0.7, 1.05, "floor", "lamp"],
  ["sofa", "living", "柔软布艺沙发", 1.95, 0.88, 0.84, "floor", "inspect"],
  ["l_sofa", "living", "L 型转角沙发", 2.35, 1.68, 0.86, "floor", "inspect"],
  ["armchair", "living", "单人阅读扶手椅", 0.86, 0.84, 0.86, "floor", "inspect"],
  ["rocking_chair", "living", "胡桃木摇摇椅", 0.78, 0.94, 0.96, "floor", "inspect"],
  ["coffee_table", "living", "圆角实木茶几", 1.15, 0.66, 0.44, "floor", "inspect"],
  ["rug", "living", "编织柔毯", 2.2, 1.5, 0.03, "floor", "inspect"],
  ["tv_console", "living", "原木视听电视柜", 1.85, 0.48, 1.16, "wall", "lamp"],
  ["fireplace", "living", "暖炉壁炉", 1.45, 0.56, 1.38, "wall", "fireplace"],
  ["floor_lamp", "living", "暖光落地灯", 0.46, 0.46, 1.64, "floor", "lamp"],
  ["desk_lamp", "living", "护眼小台灯", 0.32, 0.32, 0.52, "floor", "lamp"],
  ["fairy_lights", "living", "暖金星点灯串", 1.9, 0.14, 1.85, "wall", "lamp"],
  ["curtains", "living", "亚麻纱帘窗饰", 1.65, 0.24, 2.05, "wall", "inspect"],
  ["wall_clock", "living", "复古挂钟", 0.44, 0.1, 1.75, "wall", "inspect"],
  ["mirror", "living", "拱形全身穿衣镜", 0.68, 0.34, 1.74, "wall", "inspect"],
  ["photo_frame", "living", "回忆相框画", 0.76, 0.08, 1.56, "wall", "photo_frame"],
  ["poster", "living", "插画艺术海报", 0.68, 0.06, 1.58, "wall", "photo_frame"],
  ["cat_tree", "living", "剑麻猫爬架", 0.72, 0.68, 1.54, "floor", "inspect"],
  ["pet_bed", "living", "软绒宠物窝", 0.66, 0.58, 0.24, "floor", "inspect"],
  ["dining_table", "kitchen", "实木四人餐桌", 1.65, 1.02, 0.78, "floor", "inspect"],
  ["cafe_table", "kitchen", "咖啡馆小圆桌", 0.92, 0.92, 0.76, "floor", "inspect"],
  ["bar_counter", "kitchen", "橡木吧台与高脚凳", 1.88, 0.72, 1.06, "floor", "inspect"],
  ["espresso_machine", "kitchen", "意式半自动咖啡机", 0.56, 0.48, 0.54, "floor", "inspect"],
  ["fridge", "kitchen", "复古奶油双门冰箱", 0.76, 0.72, 1.86, "wall", "inspect"],
  ["stove", "kitchen", "四灶烘焙料理炉", 0.86, 0.68, 0.92, "wall", "inspect"],
  ["kitchen_sink", "kitchen", "陶瓷洗菜水槽柜", 1.15, 0.64, 0.96, "wall", "inspect"],
  ["pastry_case", "kitchen", "玻璃甜品陈列柜", 1.38, 0.64, 1.16, "floor", "lamp"],
  ["tea_table", "kitchen", "功夫矮茶案", 1.24, 0.78, 0.42, "floor", "inspect"],
  ["hot_drink", "kitchen", "热气腾腾暖饮杯", 0.34, 0.34, 0.32, "floor", "inspect"],
  ["flower_vase", "kitchen", "鲜花陶瓷花瓶", 0.36, 0.36, 0.56, "floor", "inspect"],
  ["cake_stand", "kitchen", "法式甜点蛋糕架", 0.42, 0.42, 0.44, "floor", "inspect"],
  ["kitchen_counter", "kitchen", "一体式料理备餐台", 1.82, 0.64, 0.94, "wall", "inspect"],
  ["coffee_bar", "kitchen", "意式手冲咖啡吧台", 1.96, 0.74, 1.08, "floor", "lamp"],
  ["potted_plant", "outdoor", "赤陶盆栽绿植", 0.52, 0.52, 1.05, "floor", "inspect"],
  ["monstera", "outdoor", "龟背竹大盆栽", 0.68, 0.68, 1.24, "floor", "inspect"],
  ["bonsai", "outdoor", "禅意青松盆景", 0.54, 0.46, 0.62, "floor", "inspect"],
  ["hanging_plant", "outdoor", "垂吊常春藤花篮", 0.48, 0.48, 1.95, "ceiling", "inspect"],
  ["flower_box", "outdoor", "窗台木质花槽", 1.12, 0.36, 0.48, "floor", "inspect"],
  ["sakura_tree", "outdoor", "微缩樱花树", 1.55, 1.55, 2.25, "floor", "inspect"],
  ["pine_tree", "outdoor", "雪松常青树", 1.28, 1.28, 2.38, "floor", "inspect"],
  ["street_lamp", "outdoor", "复古暖光路灯", 0.44, 0.44, 2.18, "floor", "lamp"],
  ["park_bench", "outdoor", "公园铸铁木长椅", 1.55, 0.64, 0.84, "floor", "inspect"],
  ["fountain", "outdoor", "庭院叠水喷泉", 1.38, 1.38, 1.18, "floor", "fountain"],
  ["mini_cottage", "outdoor", "微缩尖顶小屋", 1.48, 1.28, 1.55, "floor", "lamp"],
  ["mini_tower", "outdoor", "微缩钟楼灯塔", 0.98, 0.98, 2.32, "floor", "lamp"],
  ["bridge", "outdoor", "拱形木质小桥", 1.65, 0.84, 0.62, "floor", "inspect"],
  ["pond", "outdoor", "锦鲤睡莲小池", 1.68, 1.28, 0.14, "floor", "fountain"],
  ["bathtub", "bath", "猫脚白瓷浴缸", 1.68, 0.82, 0.64, "floor", "inspect"],
  ["shower", "bath", "玻璃步入式淋浴房", 1.05, 1.05, 2.08, "floor", "inspect"],
  ["sink_vanity", "bath", "盥洗盆镜柜", 0.96, 0.56, 1.52, "wall", "inspect"],
  ["washing_machine", "bath", "滚筒洗衣机", 0.68, 0.66, 0.9, "floor", "inspect"],
  ["shoe_rack", "bath", "玄关原木鞋架", 0.96, 0.38, 0.72, "wall", "inspect"],
  ["coat_rack", "bath", "立式木衣帽架", 0.54, 0.54, 1.76, "floor", "inspect"],
  ["luggage", "bath", "复古旅行行李箱组", 0.72, 0.44, 0.68, "floor", "inspect"],
  ["stage", "venue", "弧形实木演奏舞台", 2.9, 1.45, 0.38, "floor", "inspect"],
  ["display_shelf", "venue", "展陈博古陈列架", 1.48, 0.44, 1.56, "wall", "lamp"],
  ["bench", "venue", "原木长条坐凳", 1.52, 0.48, 0.48, "floor", "inspect"],
  ["pendant_lamp", "venue", "暖金玻璃吊灯", 0.42, 0.42, 2.28, "ceiling", "lamp"],
  ["velvet_banquette", "venue", "丝绒软包卡座", 1.65, 0.72, 1.06, "floor", "inspect"],
  ["arched_window", "venue", "欧式高拱窗幔", 1.82, 0.24, 2.15, "wall", "inspect"],
  ["menu_chalkboard", "venue", "手写菜单黑板", 0.86, 0.1, 1.48, "wall", "inspect"],
  ["bar_stool", "kitchen", "胡桃黄铜吧台高脚凳", 0.42, 0.42, 0.74, "floor", "inspect"],
];

export const FURNITURE_CATALOG = Object.freeze(
  Object.fromEntries(
    CATALOG_DEFS.map(([id, category, label, w, d, h, surface, interactiveKind]) => [
      id,
      Object.freeze({ id, category, label, w, d, h, surface, interactiveKind }),
    ])
  )
);

export const FURNITURE_TYPE_IDS = Object.freeze(Object.keys(FURNITURE_CATALOG));

export const LEGACY_TYPE_MAP = Object.freeze({
  sofa: "sofa",
  bed: "bed",
  desk: "desk",
  bookshelf: "bookshelf",
  dining_table: "dining_table",
  kitchen_counter: "kitchen_counter",
  counter: "kitchen_counter",
  armchair: "armchair",
  chair: "armchair",
  plant: "potted_plant",
  rug: "rug",
  piano: "grand_piano",
  grand_piano: "grand_piano",
  piano_bench: "bench",
  easel: "easel",
  tea_table: "tea_table",
  kotatsu: "tea_table",
  alchemy_desk: "alchemy_desk",
  telescope: "telescope",
  lamp: "floor_lamp",
  window: "curtains",
  coffee_bar: "coffee_bar",
  round_table: "cafe_table",
  stage: "stage",
  display_shelf: "display_shelf",
  bench: "bench",
  pendant_lamp: "pendant_lamp",
  velvet_banquette: "velvet_banquette",
  banquette: "velvet_banquette",
  arched_window: "arched_window",
  menu_chalkboard: "menu_chalkboard",
  chalkboard: "menu_chalkboard",
  bar_stool: "bar_stool",
  stool: "bar_stool",
});

export function resolveFurnitureType(rawType) {
  const key = String(rawType || "desk").trim().toLowerCase().replace(/[\s-]+/g, "_");
  if (FURNITURE_CATALOG[key]) return key;
  return LEGACY_TYPE_MAP[key] || "desk";
}

export const SOUNDSCAPE_MODES = Object.freeze([
  Object.freeze({ id: "rain", label: "细雨窗檐", icon: "🌧️", desc: "窗檐轻落细雨与温柔水滴白噪音" }),
  Object.freeze({ id: "fireplace", label: "壁炉柴火", icon: "🔥", desc: "壁炉暖火低鸣与松木噼啪声" }),
  Object.freeze({ id: "cafe", label: "午后咖啡馆", icon: "☕", desc: "午后柔光钢琴和弦与咖啡馆轻暖氛围" }),
  Object.freeze({ id: "mute", label: "静音", icon: "🔇", desc: "关闭室内环境白噪音" }),
]);

export function normalizeSoundscapeMode(raw) {
  const key = String(raw || "rain").trim().toLowerCase();
  if (key === "mute" || key === "off" || key === "stop" || key === "silent") return "mute";
  if (key === "fireplace" || key === "fire" || key === "hearth") return "fireplace";
  if (key === "cafe" || key === "coffee" || key === "lofi" || key === "vinyl") return "cafe";
  return "rain";
}

export function normalizeFilmstripRevisions(revisions = [], localThumbs = {}) {
  if (!Array.isArray(revisions)) return [];
  return revisions.map((r) => {
    const rev = Number(r.layout_rev || 1);
    const thumb = String(r.thumbnail_b64 || localThumbs[String(rev)] || "").trim();
    const safeThumb = thumb.startsWith("data:image/") ? thumb : "";
    return {
      layout_rev: rev,
      actor: r.actor === "bot" ? "bot" : "user",
      summary: String(r.summary || "布局快照"),
      narration: String(r.narration || ""),
      created_at: String(r.created_at || ""),
      timeLabel: String(r.created_at || "").slice(0, 16).replace("T", " "),
      thumbnail: safeThumb,
    };
  });
}

export function buildFilmstripComparisonMeta(beforeRev, afterRev) {
  if (!beforeRev || !afterRev) return null;
  const a = Number(beforeRev.layout_rev || 1);
  const b = Number(afterRev.layout_rev || 1);
  const [older, newer] = a <= b ? [beforeRev, afterRev] : [afterRev, beforeRev];
  return {
    older,
    newer,
    revDelta: Math.abs(newer.layout_rev - older.layout_rev),
    headline: `v${older.layout_rev} → v${newer.layout_rev} 装修蜕变`,
    caption: `${older.summary || "初始布置"}  ⟶  ${newer.summary || "最新布置"}`,
  };
}
