import { furnitureMemoryIndex } from "./indoor-memories.js";
/**
 * 陪伴地图 · 活态绘本室内光影、窗景天气与互动氛围引擎 (indoor-living-effects.js)
 * ----------------------------------------------------------------------------
 * 1. 连续小时太阳轨迹光影（SunCalc 曲线插值：光束倾角/景深/色温随 0-24h 平滑过渡，
 *    雨雪阴雾与黄昏深夜自动点亮暖灯，柔和夜读暗角护眼不压抑）
 * 2. 窗玻璃严格裁切窗景天气（飘雪、斜雨、雷暴微光、流云薄雾、星夜微星弯月、晴日光尘）
 * 3. 门洞路径平滑步行与日常闲逛家具氛围短语、16 件家具互动记忆卡、并肩陪伴真头像
 */

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function r1(n) {
  return Number(Number(n || 0).toFixed(1));
}

function rgbaStr(r, g, b, a) {
  return `rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${Number(a).toFixed(3)})`;
}

// ==================== 1. 16 件家具氛围与互动预设 ====================

export const FURNITURE_VIBE_CATALOG = Object.freeze({
  piano: {
    title: "钢琴",
    vibe: "黑白琴键微凉，落下的音符像把房间里的空气轻轻折暖。",
    whisper: "琴盖半开着，谱架上还留着翻到一半的乐谱。",
    actionLabel: "一起听琴",
  },
  sofa: {
    title: "布艺沙发",
    vibe: "柔软的靠枕留着午后余温，是整间屋子里最松弛的一角。",
    whisper: "靠在沙发角落歇一会儿，窗外的光线正柔和。",
    actionLabel: "坐下小憩",
  },
  desk: {
    title: "书桌",
    vibe: "木纹桌面整齐放着纸笔与工具，静谧的专注感从桌角蔓延开来。",
    whisper: "桌上的光线恰到好处，适合把思绪慢慢理顺。",
    actionLabel: "桌旁停留",
  },
  lamp: {
    title: "暖光台灯",
    vibe: "柔润的琥珀色光晕在地板上圈出一小片安静的避风港。",
    whisper: "暖黄灯光柔柔亮着，照亮了手边的一方空间。",
    actionLabel: "调节灯光",
  },
  bookshelf: {
    title: "原木书架",
    vibe: "排满书脊与夹着书签的旧页，每一本都藏着安静的回声。",
    whisper: "随手抽出一本翻看，书页间飘出淡淡纸墨气息。",
    actionLabel: "翻阅藏书",
  },
  bed: {
    title: "床榻",
    vibe: "带着晒过太阳的棉麻香气，是整座屋子里最放松的柔软角落。",
    whisper: "整洁柔软的床褥静静铺着，适合好好睡上一觉。",
    actionLabel: "稍作休整",
  },
  tea_table: {
    title: "茶案",
    vibe: "素雅的桌面收拾得干干净净，静待片刻不紧不慢的闲暇。",
    whisper: "矮桌边留着宽敞的空位，随时可以坐下歇口气。",
    actionLabel: "桌边小坐",
  },
  easel: {
    title: "木质画架",
    vibe: "画布上沾着微润的颜料光泽，留住了窗外某一瞬的天色。",
    whisper: "画架角度刚好迎着采光，细节轮廓清晰分明。",
    actionLabel: "欣赏画作",
  },
  telescope: {
    title: "观星望远镜",
    vibe: "镜筒微微扬向窗外天际，仿佛伸手就能触到远方的星尘与海岸线。",
    whisper: "目镜擦拭得很干净，窗外视野一览无余。",
    actionLabel: "远眺天际",
  },
  plant: {
    title: "室内绿植",
    vibe: "舒展的叶片沾着细小水珠，为纸感木作空间添了一抹呼吸感。",
    whisper: "叶片生机勃勃，给室内带来了一点自然清意。",
    actionLabel: "照料绿植",
  },
  dining_table: {
    title: "餐桌",
    vibe: "木质餐桌摆着素雅器皿，平实而有条理。",
    whisper: "桌面擦拭得光洁温润，随时适合慢慢吃上一顿饭。",
    actionLabel: "桌边落座",
  },
  kitchen_counter: {
    title: "料理台",
    vibe: "整洁的台面收好了常用器具，泛着淡淡木质与烘烤气息。",
    whisper: "台面一尘不染，器皿摆在顺手的位置。",
    actionLabel: "整理台面",
  },
  armchair: {
    title: "单人扶手椅",
    vibe: "恰到好处的倾斜弧度，坐进去就能听见窗外风声或雨声。",
    whisper: "扶手椅摆在光线柔和的一侧，坐感格外踏实。",
    actionLabel: "落座小憩",
  },
  alchemy_desk: {
    title: "调香实验案",
    vibe: "玻璃器皿与草本瓶罐折射微光，空气里浮着淡淡柑橘与雪松清香。",
    whisper: "案上器皿排列有序，透出微微草木与矿物光泽。",
    actionLabel: "细看器皿",
  },
  rug: {
    title: "编织地毯",
    vibe: "细密纹路隔开了地板凉意，踩上去踏实而温和。",
    whisper: "织毯平整铺在室内中央，把整个区域的氛围收拢在一起。",
    actionLabel: "轻踏织毯",
  },
  window: {
    title: "观景窗",
    vibe: "窗框像一幅流动的画，将此刻的城市天光与天气收进屋内。",
    whisper: "站在窗边向外望去，天色与街景尽收眼底。",
    actionLabel: "窗边望景",
  },
  coat_rack: {
    title: "玄关衣架",
    vibe: "归来与出门的过渡角落，外衣与围巾井然有序地挂在实木挂钩上。",
    whisper: "挂好外套，仿佛把外头的风雪也一并留在了门外。",
    actionLabel: "整理外衣",
  },
  arched_window: {
    title: "拱形高窗",
    vibe: "高挑的拱券窗格引入大片天光，将街景定格成一幅古典版画。",
    whisper: "透过拱形窗玻璃望出去，沿街建筑与天色格外明朗。",
    actionLabel: "临窗远望",
  },
  velvet_banquette: {
    title: "丝绒卡座",
    vibe: "柔和厚实的软包卡座沿墙延展，自带百年老馆特有的从容气度。",
    whisper: "在靠墙的丝绒卡座落座，整个空间的声音都柔和了几分。",
    actionLabel: "落座卡座",
  },
  espresso_machine: {
    title: "意式咖啡机",
    vibe: "黄铜与拉丝金属机身擦得锃亮，是吧台最具烟火气的灵魂核心。",
    whisper: "双头萃取把手整齐归位，空气里弥漫着焙烤咖啡豆的余香。",
    actionLabel: "观赏吧台",
  },
  cake_stand: {
    title: "玻璃蛋糕架",
    vibe: "通透玻璃罩下陈列着精致糕点，泛着柔润的奶油与焦糖色泽。",
    whisper: "罩下的点心造型工整，像午后最克制的一抹甜意。",
    actionLabel: "细看甜点",
  },
  bar_counter: {
    title: "吧台",
    vibe: "深色木作与大理石台面相映，杯垫与器具井井有条。",
    whisper: "倚在吧台边稍作停留，整个厅堂的节奏一览无余。",
    actionLabel: "吧台小驻",
  },
  bar_stool: {
    title: "吧台高脚凳",
    vibe: "纤巧稳固的圆凳沿着吧台排开，适合短暂歇脚或独自小坐。",
    whisper: "轻靠在圆凳边，恰好能看清吧台里的忙碌细节。",
    actionLabel: "落座高凳",
  },
  cafe_table: {
    title: "咖啡小圆桌",
    vibe: "大理石圆桌配曲木椅，桌面上整齐放着瓷碟与小银匙。",
    whisper: "小圆桌临窗而设，适合独自翻书或静看窗外人流。",
    actionLabel: "桌旁小坐",
  },
  pastry_case: {
    title: "甜点陈列柜",
    vibe: "弧面玻璃橱窗折射出柔和暖光，双层架上摆满刚出炉的点心。",
    whisper: "玻璃柜里的每一样点心都码得整整齐齐，令人目不暇接。",
    actionLabel: "驻足挑选",
  },
  pendant_lamp: {
    title: "暖光吊灯",
    vibe: "垂落的灯罩洒下柔和光圈，将下方的桌面映得格外沉静。",
    whisper: "吊灯光晕温润不刺眼，给空间勾勒出安静的层次。",
    actionLabel: "仰望吊灯",
  },
  floor_lamp: {
    title: "落地灯",
    vibe: "修长灯柱静立角落，布艺灯罩滤出均匀柔和的阅读光。",
    whisper: "落地灯在墙角投下一片安静的光影，氛围从容。",
    actionLabel: "驻足灯旁",
  },
  monstera: {
    title: "龟背竹盆栽",
    vibe: "宽大裂叶舒展在陶盆之上，为室内添上一抹沉稳的绿意。",
    whisper: "宽阔的叶片在光影里透出深深浅浅的绿。",
    actionLabel: "细看叶片",
  },
  potted_plant: {
    title: "陶盆绿植",
    vibe: "釉面陶盆里层层叠叠的新叶安静生长，柔和了硬朗的建筑线条。",
    whisper: "盆栽摆在光线恰好落到的角落，显得格外精神。",
    actionLabel: "轻抚叶尖",
  },
  flower_vase: {
    title: "花瓶",
    vibe: "素瓷瓶中插着几枝当季鲜花，为桌面点亮一抹轻盈色彩。",
    whisper: "花枝舒展得恰到好处，散发出若有若无的清香。",
    actionLabel: "欣赏花枝",
  },
  hot_drink: {
    title: "热饮瓷杯",
    vibe: "温润白瓷杯静置杯碟之中，保留着恰到好处的余温。",
    whisper: "轻捧杯壁，温热的触感让片刻时光更加舒缓。",
    actionLabel: "小口慢品",
  },
  menu_chalkboard: {
    title: "手写黑板",
    vibe: "木框石板黑板上用粉笔工整写着今日推荐，充满手作温度。",
    whisper: "粉笔字迹清秀利落，记录着今天的新鲜风味。",
    actionLabel: "细看招牌",
  },
  mirror: {
    title: "立镜",
    vibe: "金属细框圆弧镜面映出整洁室内一角，也让空间显得更通透。",
    whisper: "在镜前稍整衣领，准备迎接接下来的时光。",
    actionLabel: "整理仪容",
  },
  photo_frame: {
    title: "挂画相框",
    vibe: "原木画框内嵌素雅卡纸，定格了一帧值得反复回味的画面。",
    whisper: "驻足凝视框中的光影，思绪随之放慢下来。",
    actionLabel: "驻足欣赏",
  },
  curtains: {
    title: "布艺窗帘",
    vibe: "垂坠的织物在窗侧挽起柔软褶皱，轻轻过滤过强的日照。",
    whisper: "微风偶尔拂动帘角，带来一丝窗外的气息。",
    actionLabel: "轻拂帘角",
  },
  wall_clock: {
    title: "挂钟",
    vibe: "指针平稳走过刻度，忠实记录着此刻世界流淌的时间。",
    whisper: "抬头看一眼时刻，心境也随之安定下来。",
    actionLabel: "查看时刻",
  },
  coffee_bar: {
    title: "咖啡吧台",
    vibe: "胡桃木与黄铜构成的经典吧台，散发着醇厚咖啡与木作气息。",
    whisper: "吧台后器皿齐全，空气里满是沉稳的烘焙香。",
    actionLabel: "吧台驻足",
  },
  round_table: {
    title: "圆桌",
    vibe: "精致小圆桌搭配双椅，留出安静舒适的独处或对坐空间。",
    whisper: "桌面整洁素雅，随时可以坐下来歇一会儿。",
    actionLabel: "桌边落座",
  },
  stage: {
    title: "演奏舞台",
    vibe: "微拱的木质台面沉静宽阔，仿佛还回荡着上一曲终了时的余韵。",
    whisper: "站在舞台边缘环视厅堂，声场与光影层次分明。",
    actionLabel: "驻足台边",
  },
  display_shelf: {
    title: "陈列展架",
    vibe: "错落有致的层架摆放着精选器物与画册，细节耐人寻味。",
    whisper: "沿展架慢慢浏览，每件陈设都有自己的故事。",
    actionLabel: "浏览陈列",
  },
  bench: {
    title: "长椅",
    vibe: "温润条木拼成的长椅质朴稳重，适合驻足停歇片刻。",
    whisper: "在长椅上坐一小会儿，静静感受四周的氛围。",
    actionLabel: "暂坐片刻",
  },
});

const IDLE_ACTIVITY_PHRASES = Object.freeze({
  piano: "在琴旁静听余韵",
  sofa: "靠在沙发歇会儿",
  desk: "整理桌上的物件",
  lamp: "调适身旁光线",
  bookshelf: "翻看架上藏书",
  bed: "在床边稍作休整",
  tea_table: "在桌边静坐片刻",
  easel: "端详画架上的色彩",
  telescope: "望向窗外远景",
  plant: "照看角落绿植",
  dining_table: "整理桌面器皿",
  kitchen_counter: "在台边顺手收拾",
  armchair: "在扶手椅上小憩",
  alchemy_desk: "察看案上器皿",
  rug: "在屋里缓缓踱步",
  window: "静静看窗外天色",
  coffee_bar: "在吧台旁小驻",
  round_table: "在桌边安静片刻",
  stage: "在台边细听回响",
  display_shelf: "驻足浏览陈列",
  bench: "在长椅上歇口气",
  coat_rack: "整理玄关外衣",
  arched_window: "临窗望向街景",
  velvet_banquette: "在卡座静坐片刻",
  espresso_machine: "闻着淡淡咖啡香",
  cake_stand: "细看玻璃罩下的点心",
  bar_counter: "倚在吧台边小歇",
  bar_stool: "在圆凳旁稍作停留",
  cafe_table: "在圆桌旁安静小坐",
  pastry_case: "看看橱窗里的点心",
  pendant_lamp: "在柔和灯光下驻足",
  floor_lamp: "在落地灯旁静待片刻",
  monstera: "留意舒展的绿叶",
  potted_plant: "照看窗边盆栽",
  flower_vase: "轻赏瓶中花枝",
  hot_drink: "静静感受杯中余温",
  menu_chalkboard: "细看黑板上的字迹",
  mirror: "在镜前稍整仪容",
  photo_frame: "凝视框中的画面",
  curtains: "轻拂窗边帘角",
  wall_clock: "抬头看了一眼时刻",
});

export function buildIdleActivityPhrase(item, meta = null, ctx = null) {
  const snap = ctx?.snap || null;
  const liveAct = String(snap?.activity || "").trim();
  const status = String(snap?.status || "").trim().toLowerCase();
  if (status === "sleeping") return "安静休息中";
  if (liveAct && liveAct.length <= 14 && !liveAct.startsWith("抵达")) {
    return liveAct;
  }
  const era = String(ctx?.canon?.era || ctx?.canon?.setting_genre || "modern").trim().toLowerCase();
  const type = String(meta?.type || item?.type || "").trim().toLowerCase();
  if (era === "scifi" || era === "futuristic") {
    const scifiMap = {
      desk: "核对航行日志",
      window: "观察舷窗外地平线",
      telescope: "扫描远方星域",
      lamp: "微调舱室照明",
      sofa: "在休息区短暂放松",
    };
    if (scifiMap[type]) return scifiMap[type];
  } else if (era === "ancient" || era === "historical") {
    const histMap = {
      desk: "展卷静思片刻",
      window: "倚窗看廊外天色",
      lamp: "挑亮身旁灯火",
      bookshelf: "轻翻案头典籍",
    };
    if (histMap[type]) return histMap[type];
  } else if (era === "fantasy") {
    const fanMap = {
      alchemy_desk: "端详星纹器皿",
      telescope: "仰观天穹星轨",
      bookshelf: "查阅古老卷轴",
      desk: "记下新的观测笔记",
    };
    if (fanMap[type]) return fanMap[type];
  }
  return IDLE_ACTIVITY_PHRASES[type] || (meta?.actionLabel ? `${meta.actionLabel}中` : "在室内轻步漫游");
}

export function matchMemoriesForFurniture(item, room, memories = []) {
  if (!item || !room || !Array.isArray(memories)) return [];
  return furnitureMemoryIndex([room], memories).get(item) || [];
}

/**
 * TOP 1: Render soft breathing warm-gold memory firefly dots anchored on indoor furniture items.
 * Pure GPU opacity/transform animation (0 box-shadow repaint), strictly omitted in group scope.
 */
export function renderMemoryFirefliesLayer(rooms = [], memories = [], { lite = false, reducedMotion = false } = {}) {
  if (!Array.isArray(rooms) || !rooms.length || !Array.isArray(memories) || !memories.length) return "";
  const staticMode = Boolean(lite || reducedMotion);
  const byItem = furnitureMemoryIndex(rooms, memories);
  const dots = [];
  let totalDots = 0;
  for (const room of rooms) {
    const furnList = Array.isArray(room?.furniture) ? room.furniture : [];
    for (let idx = 0; idx < furnList.length; idx += 1) {
      if (totalDots >= 36) break;
      const item = furnList[idx];
      const anchored = byItem.get(item) || [];
      if (!anchored.length) continue;
      const cx = Number(item.x || 0) + Number(item.w || 36) * 0.5;
      const cy = Number(item.y || 0) + Number(item.h || 28) * 0.28;
      const count = Math.min(3, anchored.length);
      for (let d = 0; d < count; d += 1) {
        const angle = (d * 2.15) - 0.6;
        const rad = count === 1 ? 0 : 7.5;
        const fx = cx + Math.cos(angle) * rad;
        const fy = cy + Math.sin(angle) * (rad * 0.65) - 4;
        const delaySec = ((idx * 0.55 + d * 0.85) % 3.2).toFixed(2);
        const cls = staticMode ? "mc-memory-firefly is-static" : "mc-memory-firefly";
        dots.push(
          `<g class="${cls}" style="animation-delay:${delaySec}s" data-firefly-room="${esc(room.room_id)}" data-firefly-idx="${idx}" pointer-events="none">` +
            `<circle cx="${fx.toFixed(1)}" cy="${fy.toFixed(1)}" r="6.5" fill="var(--mc-fp-lamp)" opacity="0.28" />` +
            `<circle cx="${fx.toFixed(1)}" cy="${fy.toFixed(1)}" r="2.6" fill="var(--mc-accent)" stroke="var(--mc-surface-raised)" stroke-width="0.8" />` +
          `</g>`
        );
        totalDots += 1;
      }
    }
  }
  if (!dots.length) return "";
  return `<g class="mc-fp-firefly-layer" data-sublayer="memory-fireflies" pointer-events="none">${dots.join("")}</g>`;
}

export function getFurnitureInteractionMeta(item, room, memories = [], ctx = null) {
  const rawType = String(item?.type || "desk").trim().toLowerCase();
  const alias =
    rawType === "grand_piano"
      ? "piano"
      : rawType === "kotatsu"
      ? "tea_table"
      : rawType === "counter"
      ? "kitchen_counter"
      : rawType === "chair" || rawType === "piano_bench"
      ? "armchair"
      : rawType;
  const spec = FURNITURE_VIBE_CATALOG[alias] || {
    title: item?.label || "室内陈设",
    vibe: "这件摆设静静安放在房间一角，与四周的建筑格局相映成趣。",
    whisper: "近看之下细节整洁雅致，透出安静的生活秩序感。",
    actionLabel: "细看陈设",
  };
  const label = String(item?.label || spec.title).trim();
  const roomName = String(room?.name || "当前房间").trim();
  const status = String(ctx?.snap?.status || "").trim().toLowerCase();
  const tone = String(ctx?.canon?.ambient_tone || "warm").trim().toLowerCase();
  let whisper = spec.whisper;
  if (status === "sleeping") {
    whisper = `屋里一片静谧，${label}在柔和夜影下安然静置。`;
  } else if (tone === "restrained" || tone === "formal") {
    whisper = `${label}收拾得一丝不苟，在室内光影下显得沉静克制。`;
  }
  const anchoredMemories = ctx?.rooms
    ? furnitureMemoryIndex(ctx.rooms, memories).get(item) || []
    : matchMemoriesForFurniture(item, room, memories);
  const relatedMemory = anchoredMemories[0];
  const memBody = String(relatedMemory?.summary || relatedMemory?.content || "").slice(0, 56);
  return {
    type: alias,
    label,
    roomName,
    roomId: room?.room_id || "",
    vibe: spec.vibe,
    whisper,
    actionLabel: spec.actionLabel,
    anchoredCount: anchoredMemories.length,
    anchoredNotes: anchoredMemories.slice(0, 3).map((m) => ({
      title: String(m.title || "").trim(),
      snippet: String(m.summary || m.content || "").trim().slice(0, 64),
      date: String(m.created_at || "").slice(0, 10),
    })),
    memorySnippet: relatedMemory
      ? `${relatedMemory.title ? `「${relatedMemory.title}」` : ""}${memBody}`
      : "",
  };
}

export function renderFurniturePopoverNotesHtml(meta) {
  if (!meta) return "";
  if (Array.isArray(meta.anchoredNotes) && meta.anchoredNotes.length) {
    return `<div class="mc-lfp-notes">
         <div class="mc-lfp-notes-head">✦ 物件便签 · ${meta.anchoredNotes.length} 条</div>
         ${meta.anchoredNotes
           .map(
             (n) =>
               `<div class="mc-lfp-note-card">
                  <div class="mc-lfp-note-meta">${n.title ? `<strong>${esc(n.title)}</strong>` : ""}${n.date ? `<span>${esc(n.date)}</span>` : ""}</div>
                  <p class="mc-lfp-note-body">${esc(n.snippet)}</p>
                </div>`
           )
           .join("")}
       </div>`;
  }
  return meta.memorySnippet ? `<div class="mc-lfp-memory">记忆片段 · ${esc(meta.memorySnippet)}</div>` : "";
}

/**
 * 精确计算家具互动卡片在 `.mc-indoor-svg-box` 内的像素落位（折算 SVG `xMidYMid meet` 信箱留白 + 4 象限防裁切 + 尖角偏移）。
 */
export function computeFurniturePopoverPixelRect({
  item,
  vb,
  svgRect,
  boxRect,
  cardWidth = 280,
  cardHeight = 156,
  margin = 10,
  gap = 12,
} = {}) {
  const vbW = Math.max(1, Number(vb?.w) || 640);
  const vbH = Math.max(1, Number(vb?.h) || 440);
  const svgW = Math.max(1, Number(svgRect?.width) || vbW);
  const svgH = Math.max(1, Number(svgRect?.height) || vbH);
  const boxW = Math.max(1, Number(boxRect?.width) || svgW);
  const boxH = Math.max(1, Number(boxRect?.height) || svgH);
  const cW = Math.max(160, Math.min(Number(cardWidth) || 280, Math.max(160, boxW - margin * 2)));
  const cH = Math.max(80, Number(cardHeight) || 156);

  // preserveAspectRatio="xMidYMid meet" 真实绘制区与信箱边距
  const scale = Math.min(svgW / vbW, svgH / vbH);
  const drawnW = vbW * scale;
  const drawnH = vbH * scale;
  const offsetX = (Number(svgRect?.left || 0) - Number(boxRect?.left || 0)) + (svgW - drawnW) * 0.5;
  const offsetY = (Number(svgRect?.top || 0) - Number(boxRect?.top || 0)) + (svgH - drawnH) * 0.5;

  const ix = Number(item?.x || 0);
  const iy = Number(item?.y || 0);
  const iw = Math.max(12, Number(item?.w || 40));
  const ih = Math.max(12, Number(item?.h || 28));
  const anchorCenterX = offsetX + (ix + iw * 0.5) * scale;
  const anchorTopY = offsetY + iy * scale;
  const anchorBottomY = offsetY + (iy + ih) * scale;

  const topSafeMargin = Math.max(margin, Math.round(offsetY + 34 * scale));
  const spaceAbove = anchorTopY - topSafeMargin;
  const spaceBelow = boxH - margin - anchorBottomY;
  let placement = "above";
  let rawTop = anchorTopY - cH - gap;
  if (rawTop < topSafeMargin && (spaceBelow >= cH + gap || spaceBelow > spaceAbove)) {
    placement = "below";
    rawTop = anchorBottomY + gap;
  }

  const maxLeft = Math.max(margin, boxW - cW - margin);
  const maxTop = Math.max(topSafeMargin, boxH - cH - margin);
  const left = Math.round(clamp(anchorCenterX - cW * 0.5, margin, maxLeft));
  const top = Math.round(clamp(rawTop, topSafeMargin, maxTop));
  const arrowX = Math.round(clamp(anchorCenterX - left, 18, Math.max(18, cW - 18)));
  return {
    left,
    top,
    placement,
    arrowX,
    originX: arrowX,
    originY: placement === "below" ? 0 : Math.round(cH),
  };
}

export function renderFurniturePopoverHtml({
  meta,
  item,
  vb,
  isRoleInRoom,
  roleName,
  canPinNote = true,
} = {}) {
  if (!meta || !item || !vb) return "";
  const leftPct = clamp(((Number(item.x || 0) + Number(item.w || 40) * 0.5) / vb.w) * 100, 18, 82);
  const topPct = clamp((Number(item.y || 0) / vb.h) * 100, 14, 78);
  const placementClass = topPct < 36 ? " is-below" : "";
  const notesHtml = renderFurniturePopoverNotesHtml(meta);
  const pinNoteComposer = canPinNote
    ? `<form class="mc-lfp-note-form" id="mc-lfp-note-form" hidden>
         <textarea class="mc-input mc-lfp-note-input" id="input-lfp-note" rows="2" maxlength="180" placeholder="在「${esc(meta.label)}」旁贴一张此刻便签…"></textarea>
         <div class="mc-lfp-note-form-actions">
           <button type="button" class="mc-btn mc-btn-xs mc-btn-quiet" id="btn-lfp-note-cancel">取消</button>
           <button type="submit" class="mc-btn mc-btn-xs mc-btn-primary" id="btn-lfp-note-save">封存便签</button>
         </div>
       </form>`
    : "";
  return `
    <div class="mc-living-furn-popover${placementClass}" id="mc-living-furn-popover" role="dialog" aria-label="${esc(meta.label)} 互动卡片"
         style="left:${leftPct.toFixed(1)}%;top:${topPct.toFixed(1)}%;">
      <div class="mc-lfp-surface">
        <span class="mc-lfp-caret" aria-hidden="true"></span>
        <div class="mc-lfp-head">
          <div class="mc-lfp-title-wrap">
            <strong class="mc-lfp-title">${esc(meta.label)}</strong>
            <span class="mc-lfp-room">${esc(meta.roomName)}</span>
          </div>
          <button type="button" class="mc-lfp-close" id="btn-lfp-close" aria-label="关闭互动卡片">✕</button>
        </div>
        <p class="mc-lfp-vibe">${esc(meta.vibe)}</p>
        <div class="mc-lfp-notes-slot">${notesHtml}</div>
        ${pinNoteComposer}
        <div class="mc-lfp-actions">
          ${
            isRoleInRoom
              ? `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-lfp-whisper">${esc(meta.actionLabel)}</button>`
              : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-lfp-invite">邀${esc(roleName || "伙伴")}来这里</button>`
          }
          ${canPinNote ? `<button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-lfp-pin-note">📝 贴便签</button>` : ""}
          <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-lfp-edit">调整摆放</button>
        </div>
      </div>
    </div>
  `;
}

// ==================== 2. 连续小时太阳轨迹光影 & 窗玻璃天气 ====================

const PHASE_TO_HOUR = Object.freeze({
  dawn: 6.4,
  morning: 9.4,
  afternoon: 14.4,
  golden_hour: 17.4,
  dusk: 18.1,
  sunset: 18.1,
  twilight: 19.4,
  blue_hour: 19.6,
  night: 21.8,
});

// 24 小时平滑关键帧：[hour, beamR, beamG, beamB, beamA, ambR, ambG, ambB, ambA, vignetteA, lampInt]
const SOLAR_KEYFRAMES = Object.freeze([
  [0.0,  142, 174, 224, 0.21,  18,  28,  52, 0.22, 0.36, 0.96],
  [4.8,  148, 176, 222, 0.20,  22,  32,  56, 0.20, 0.34, 0.92],
  [6.3,  255, 198, 152, 0.35, 255, 210, 176, 0.09, 0.08, 0.22],
  [9.2,  255, 234, 172, 0.36, 255, 244, 210, 0.06, 0.00, 0.00],
  [12.8, 255, 248, 224, 0.27, 255, 250, 236, 0.03, 0.00, 0.00],
  [15.6, 255, 236, 190, 0.32, 255, 242, 212, 0.05, 0.02, 0.00],
  [18.0, 244, 162,  92, 0.39, 186, 108,  66, 0.13, 0.14, 0.68],
  [19.5, 176, 148, 186, 0.26,  62,  54,  88, 0.18, 0.26, 0.88],
  [21.5, 142, 174, 224, 0.22,  18,  28,  52, 0.22, 0.38, 1.00],
  [24.0, 142, 174, 224, 0.21,  18,  28,  52, 0.22, 0.36, 0.96],
]);

export function isWeatherLampTrigger(weatherCode = "") {
  const c = String(weatherCode || "").toLowerCase();
  return /rain|drizzle|shower|storm|thunder|overcast|fog|mist|haze|snow|sleet|陰|阴|雨|雪|雾/.test(c);
}

export function classifyWeatherKind(weatherCode = "") {
  const c = String(weatherCode || "").toLowerCase();
  if (/snow|sleet|blizzard|雪/.test(c)) return "snow";
  if (/storm|thunder|雷/.test(c)) return "storm";
  if (/rain|drizzle|shower|雨/.test(c)) return "rain";
  if (/fog|mist|haze|雾|霾/.test(c)) return "fog";
  if (/overcast|cloud|阴|多云|云/.test(c)) return "cloudy";
  return "clear";
}

function resolvePhaseNameFromHour(hour) {
  const h = ((Number(hour) % 24) + 24) % 24;
  if (h < 5.3 || h >= 20.0) return "night";
  if (h < 7.4) return "dawn";
  if (h < 11.5) return "morning";
  if (h < 16.8) return "afternoon";
  return "dusk";
}

function sampleSolarKeyframe(hour) {
  const h = clamp(((Number(hour) % 24) + 24) % 24, 0, 24);
  let lo = SOLAR_KEYFRAMES[0];
  let hi = SOLAR_KEYFRAMES[SOLAR_KEYFRAMES.length - 1];
  for (let i = 0; i < SOLAR_KEYFRAMES.length - 1; i += 1) {
    if (h >= SOLAR_KEYFRAMES[i][0] && h <= SOLAR_KEYFRAMES[i + 1][0]) {
      lo = SOLAR_KEYFRAMES[i];
      hi = SOLAR_KEYFRAMES[i + 1];
      break;
    }
  }
  const span = Math.max(0.001, hi[0] - lo[0]);
  const rawT = clamp((h - lo[0]) / span, 0, 1);
  // Smoothstep interpolation so hour transitions are silky-smooth
  const t = rawT * rawT * (3 - 2 * rawT);
  return {
    beamR: lerp(lo[1], hi[1], t),
    beamG: lerp(lo[2], hi[2], t),
    beamB: lerp(lo[3], hi[3], t),
    beamA: lerp(lo[4], hi[4], t),
    ambR: lerp(lo[5], hi[5], t),
    ambG: lerp(lo[6], hi[6], t),
    ambB: lerp(lo[7], hi[7], t),
    ambA: lerp(lo[8], hi[8], t),
    vignetteOpacity: lerp(lo[9], hi[9], t),
    lampIntensity: lerp(lo[10], hi[10], t),
  };
}

/**
 * 连续小时光影曲线（支持传入 phase 字符串、连续小时数值 0-24，或 { hour, solarPhase, weatherCode }）。
 */
export function getSolarLightingProfile(solarInput = "afternoon", opts = {}) {
  let explicitPhase = null;
  let hour = 14.4;
  let weatherCode = opts?.weatherCode || "";

  if (typeof solarInput === "number" && Number.isFinite(solarInput)) {
    hour = ((solarInput % 24) + 24) % 24;
  } else if (solarInput && typeof solarInput === "object") {
    weatherCode = solarInput.weatherCode ?? weatherCode;
    const rawPhase = String(solarInput.solarPhase || solarInput.phase || "").trim().toLowerCase();
    if (Number.isFinite(Number(solarInput.hour))) {
      hour = ((Number(solarInput.hour) % 24) + 24) % 24;
    } else if (rawPhase && rawPhase in PHASE_TO_HOUR) {
      hour = PHASE_TO_HOUR[rawPhase];
    }
    if (rawPhase) {
      explicitPhase = rawPhase === "sunset" ? "dusk" : rawPhase;
    }
  } else {
    const raw = String(solarInput || "afternoon").trim().toLowerCase();
    const norm = raw === "sunset" ? "dusk" : raw;
    if (norm in PHASE_TO_HOUR) {
      hour = PHASE_TO_HOUR[norm];
      explicitPhase = norm === "golden_hour" ? "dusk" : norm === "twilight" || norm === "blue_hour" ? "dusk" : norm;
    }
  }

  const lightTheme = Boolean(solarInput && typeof solarInput === "object" ? solarInput.lightTheme : opts?.lightTheme);
  const isSleeping = Boolean(solarInput && typeof solarInput === "object" ? solarInput.isSleeping : opts?.isSleeping);
  const weatherPhase = String(solarInput && typeof solarInput === "object" ? solarInput.weatherSolarPhase || "" : "").trim().toLowerCase();
  const isDayWeatherPhase = weatherPhase === "dawn" || weatherPhase === "morning" || weatherPhase === "afternoon";
  if (isDayWeatherPhase && (hour < 5.5 || hour >= 19.5)) {
    hour = PHASE_TO_HOUR[weatherPhase];
    explicitPhase = weatherPhase;
  }

  const phase = explicitPhase || resolvePhaseNameFromHour(hour);
  const kf = sampleSolarKeyframe(hour);
  const weatherKind = classifyWeatherKind(weatherCode);
  const overcastWeather = isWeatherLampTrigger(weatherCode);

  // SunCalc-inspired smooth daylight solar elevation & horizontal azimuth skew
  const dayProgress = clamp((hour - 5.5) / 13.5, 0, 1); // 0 at 5:30, 0.5 at 12:15, 1 at 19:00
  const isDaySun = hour >= 5.5 && hour <= 19.2;
  const solarElevation = isDaySun ? Math.sin(dayProgress * Math.PI) : -0.35;
  const beamSkew = isDaySun
    ? r1(Math.cos(dayProgress * Math.PI) * 32)
    : r1(10 + Math.sin(((hour + 2) / 24) * Math.PI * 2) * 5);
  const beamDepth = isDaySun
    ? r1(lerp(82, 54, Math.pow(Math.max(0, solarElevation), 0.75)))
    : r1(48 + Math.max(0, Math.cos((hour / 24) * Math.PI * 2)) * 8);

  // Dampen harsh sunbeams slightly on rainy/overcast/foggy days while warming indoor lamps
  const beamDamp = weatherKind === "storm" ? 0.42 : overcastWeather ? 0.62 : 1.0;
  const lighting = solarInput?.lighting;
  let brightness = Number.isFinite(lighting?.brightness) ? clamp(lighting.brightness, 0, 1) : 1;
  const lampIntensity = lighting?.lamps_on === false ? 0 : clamp(
    overcastWeather ? Math.max(kf.lampIntensity, weatherKind === "storm" ? 0.85 : 0.66) : kf.lampIntensity,
    0,
    1
  );
  const lampHalo = lampIntensity >= 0.42 || phase === "dusk" || phase === "night" || overcastWeather;
  let vignetteOpacity = clamp(
    overcastWeather ? Math.max(kf.vignetteOpacity, 0.14) : kf.vignetteOpacity,
    0,
    0.58
  );
  let ambientOverlay = rgbaStr(kf.ambR, kf.ambG, kf.ambB, kf.ambA + (overcastWeather ? 0.04 : 0));
  const isNightPhase = phase === "night" || hour < 5.3 || hour >= 20.0;
  if (lightTheme && !isSleeping && (isNightPhase || brightness < 0.92)) {
    vignetteOpacity = Math.min(vignetteOpacity, overcastWeather ? 0.08 : 0.04);
    brightness = Math.max(brightness, overcastWeather ? 0.92 : 0.96);
    if (isNightPhase) ambientOverlay = rgbaStr(255, 246, 224, overcastWeather ? 0.06 : 0.03);
  }

  return {
    phase,
    hour: Number(hour.toFixed(2)),
    solarElevation: Number(solarElevation.toFixed(3)),
    isNight: isNightPhase,
    isWarmNight: phase === "dusk" || phase === "night" || hour < 6.0 || hour >= 17.4,
    beamStart: rgbaStr(kf.beamR, kf.beamG, kf.beamB, kf.beamA * beamDamp),
    beamEnd: rgbaStr(kf.beamR, kf.beamG, kf.beamB, 0),
    ambientOverlay,
    lighting,
    lightTheme,
    isSleeping,
    weatherSolarPhase: weatherPhase,
    brightness,
    lampHalo: lighting?.lamps_on ?? lampHalo,
    lampIntensity: Number((lampIntensity * brightness).toFixed(2)),
    vignetteOpacity: Number(vignetteOpacity.toFixed(2)),
    beamSkew,
    beamDepth,
    weatherKind,
  };
}

export function renderLivingLightingDefs(solarInput = "afternoon", opts = {}) {
  const prof = getSolarLightingProfile(solarInput, opts);
  const lite = Boolean(opts?.lite);
  const disableSketch = Boolean(lite || opts?.disableSketch || opts?.reducedMotion);
  const sketchFilter = disableSketch
    ? ""
    : `
      <filter id="mc-fp-sketch" x="-3%" y="-3%" width="106%" height="106%">
        <feTurbulence type="fractalNoise" baseFrequency="0.032" numOctaves="2" seed="7" result="noise" />
        <feDisplacementMap in="SourceGraphic" in2="noise" scale="1.05" xChannelSelector="R" yChannelSelector="G" />
      </filter>
    `;
  const furnShadowFilter = lite
    ? ""
    : `
      <filter id="mc-fp-furn-shadow" x="-18%" y="-18%" width="136%" height="144%">
        <feDropShadow dx="0" dy="2.2" stdDeviation="2.1" flood-color="var(--mc-fp-shadow)" flood-opacity="0.22" />
      </filter>
    `;

  return `
    <pattern id="mc-fp-paper-grain" width="64" height="64" patternUnits="userSpaceOnUse">
      <rect width="64" height="64" fill="var(--mc-fp-paper)" />
      <circle cx="9" cy="14" r="0.85" fill="var(--mc-fp-paper-grain)" />
      <circle cx="31" cy="8" r="0.65" fill="var(--mc-fp-paper-grain)" />
      <circle cx="52" cy="22" r="0.9" fill="var(--mc-fp-paper-grain)" />
      <circle cx="18" cy="42" r="0.7" fill="var(--mc-fp-paper-grain)" />
      <circle cx="46" cy="51" r="0.85" fill="var(--mc-fp-paper-grain)" />
      <path d="M 4 28 Q 16 26.5 26 28.5 M 36 39 Q 48 37.5 60 39.5" fill="none" stroke="var(--mc-fp-paper-grain)" stroke-width="0.6" />
    </pattern>
    <linearGradient id="mc-fp-wall-shadow-top" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="var(--mc-fp-shadow)" stop-opacity="0.14" />
      <stop offset="100%" stop-color="var(--mc-fp-shadow)" stop-opacity="0" />
    </linearGradient>
    <linearGradient id="mc-fp-wall-shadow-left" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="var(--mc-fp-shadow)" stop-opacity="0.11" />
      <stop offset="100%" stop-color="var(--mc-fp-shadow)" stop-opacity="0" />
    </linearGradient>
    <linearGradient id="mc-living-sunbeam-v" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="${prof.beamStart}" />
      <stop offset="100%" stop-color="${prof.beamEnd}" />
    </linearGradient>
    <linearGradient id="mc-living-sunbeam-h" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="${prof.beamStart}" />
      <stop offset="100%" stop-color="${prof.beamEnd}" />
    </linearGradient>
    <radialGradient id="mc-living-lamp-halo" cx="50%" cy="50%" r="50%">
      <stop offset="0%" stop-color="var(--mc-fp-lamp)" stop-opacity="0.52" />
      <stop offset="52%" stop-color="var(--mc-fp-lamp-soft)" stop-opacity="0.22" />
      <stop offset="100%" stop-color="var(--mc-fp-lamp-soft)" stop-opacity="0" />
    </radialGradient>
    <radialGradient id="mc-fp-vignette-grad" cx="50%" cy="50%" r="72%">
      <stop offset="46%" stop-color="var(--mc-fp-vignette)" stop-opacity="0" />
      <stop offset="100%" stop-color="var(--mc-fp-vignette)" stop-opacity="1" />
    </radialGradient>
    ${furnShadowFilter}
    ${sketchFilter}
  `;
}

export function renderLivingLightingOverlay(rooms = [], solarInput = "afternoon", vbW = 640, vbH = 440, lite = false, opts = {}) {
  const prof = getSolarLightingProfile(solarInput, opts);
  const beams = [];
  const halos = [];

  for (const room of rooms) {
    for (const win of room?.windows || []) {
      const x = Number(win?.x || 0);
      const y = Number(win?.y || 0);
      const w = Number(win?.w || 80);
      const side = String(win?.side || "top");
      const d = prof.beamDepth;
      const sk = prof.beamSkew;
      if (side === "top") {
        beams.push(
          `<polygon class="mc-living-beam" points="${x},${y} ${x + w},${y} ${r1(x + w + sk)},${r1(y + d)} ${r1(x + sk)},${r1(y + d)}" fill="url(#mc-living-sunbeam-v)" />`
        );
      } else if (side === "bottom") {
        beams.push(
          `<polygon class="mc-living-beam" points="${x},${y} ${x + w},${y} ${r1(x + w - sk)},${r1(y - d)} ${r1(x - sk)},${r1(y - d)}" fill="url(#mc-living-sunbeam-v)" />`
        );
      } else if (side === "left") {
        beams.push(
          `<polygon class="mc-living-beam" points="${x},${y} ${x},${y + w} ${r1(x + d)},${r1(y + w + sk * 0.5)} ${r1(x + d)},${r1(y + sk * 0.5)}" fill="url(#mc-living-sunbeam-h)" />`
        );
      } else if (side === "right") {
        beams.push(
          `<polygon class="mc-living-beam" points="${x},${y} ${x},${y + w} ${r1(x - d)},${r1(y + w + sk * 0.5)} ${r1(x - d)},${r1(y + sk * 0.5)}" fill="url(#mc-living-sunbeam-h)" />`
        );
      }
    }

    if (prof.lampHalo) {
      for (const item of room?.furniture || []) {
        const t = String(item?.type || "").toLowerCase();
        if (t !== "lamp" && t !== "alchemy_desk") continue;
        const cx = Number(item.x || 0) + Number(item.w || 22) * 0.5;
        const cy = Number(item.y || 0) + Number(item.h || 22) * 0.5;
        const radius = t === "lamp" ? 72 : 48;
        const op = clamp(0.45 + prof.lampIntensity * 0.55, 0.45, 1).toFixed(2);
        halos.push(
          `<circle class="mc-living-lamp-glow${lite ? "" : " is-breathing"}" cx="${r1(cx)}" cy="${r1(cy)}" r="${radius}" fill="url(#mc-living-lamp-halo)" opacity="${op}" />`
        );
      }
    }
  }

  const vignette =
    prof.vignetteOpacity > 0.02
      ? `<rect class="mc-living-vignette" x="0" y="0" width="${vbW}" height="${vbH}" fill="url(#mc-fp-vignette-grad)" opacity="${prof.vignetteOpacity}" />`
      : "";

  return `
    <g class="mc-living-lighting" data-solar-phase="${esc(prof.phase)}" data-solar-hour="${prof.hour}" pointer-events="none">
      <rect x="0" y="0" width="${vbW}" height="${vbH}" fill="${prof.ambientOverlay}" />
      ${beams.join("")}
      ${prof.brightness < 1 ? `<rect width="${vbW}" height="${vbH}" fill="rgb(20,24,40)" opacity="${((1 - prof.brightness) * 0.52).toFixed(3)}" />` : ""}
      <g class="mc-living-lamp-layer">${halos.join("")}</g>
      ${vignette}
    </g>
  `;
}

function buildWindowPaneBox(win) {
  const x = Number(win?.x || 0);
  const y = Number(win?.y || 0);
  const span = Math.max(36, Number(win?.w || 80));
  const side = String(win?.side || "top").toLowerCase();
  if (side === "left") {
    return { x: x - 24, y: y - 2, w: 28, h: span + 4, side, span, ox: x - 12, oy: y };
  }
  if (side === "right") {
    return { x: x - 4, y: y - 2, w: 28, h: span + 4, side, span, ox: x + 12, oy: y };
  }
  if (side === "bottom") {
    return { x: x - 2, y: y - 4, w: span + 4, h: 28, side, span, ox: x, oy: y + 12 };
  }
  return { x: x - 2, y: y - 24, w: span + 4, h: 28, side: "top", span, ox: x, oy: y - 12 };
}

export function renderWindowWeatherOverlay(rooms = [], weatherCode = "", solarInput = "afternoon", lite = false, vbW = 640, vbH = 440) {
  const prof = getSolarLightingProfile(solarInput, { weatherCode });
  const kind = classifyWeatherKind(weatherCode);

  const windows = [];
  for (const r of rooms) {
    for (const w of r?.windows || []) {
      windows.push(w);
    }
  }
  const anchors = windows.length
    ? windows
    : [
        { x: Math.round(vbW * 0.14), y: 20, w: Math.round(vbW * 0.18), side: "top" },
        { x: Math.round(vbW * 0.66), y: 20, w: Math.round(vbW * 0.18), side: "top" },
      ];

  const clips = [];
  const clippedGroups = [];
  const staticCls = lite ? " is-static" : "";

  anchors.forEach((win, wi) => {
    const box = buildWindowPaneBox(win);
    const clipId = `mc-win-pane-clip-${wi}`;
    clips.push(
      `<clipPath id="${clipId}"><rect x="${r1(box.x)}" y="${r1(box.y)}" width="${r1(box.w)}" height="${r1(box.h)}" rx="3" /></clipPath>`
    );

    const elems = [];
    if (kind === "snow") {
      const perWin = lite ? 3 : 6;
      for (let i = 0; i < perWin; i += 1) {
        const frac = (i + 0.5) / perWin;
        const px = box.side === "left" || box.side === "right" ? box.ox + ((i % 2) * 5 - 2.5) : box.x + 4 + box.span * frac;
        const py = box.side === "left" || box.side === "right" ? box.y + 4 + box.span * frac : box.oy + ((i % 2) * 4 - 2);
        const rad = (1.5 + ((i + wi) % 3) * 0.65).toFixed(1);
        const delay = (((wi * 3 + i) % 6) * 0.45).toFixed(2);
        elems.push(
          `<circle class="mc-win-snow-flake${staticCls}" cx="${r1(px)}" cy="${r1(py)}" r="${rad}" fill="var(--mc-surface-raised)" opacity="0.9" style="animation-delay:${delay}s" />`
        );
      }
    } else if (kind === "rain" || kind === "storm") {
      const perWin = lite ? 4 : 7;
      if (kind === "storm" && !lite) {
        elems.push(
          `<rect class="mc-win-storm-flash" x="${r1(box.x)}" y="${r1(box.y)}" width="${r1(box.w)}" height="${r1(box.h)}" fill="var(--mc-fp-sun-cool)" opacity="0" style="animation-delay:${(wi * 1.9).toFixed(1)}s" />`
        );
      }
      for (let i = 0; i < perWin; i += 1) {
        const frac = (i + 0.5) / perWin;
        const px = box.side === "left" || box.side === "right" ? box.ox : box.x + 4 + box.span * frac;
        const py = box.side === "left" || box.side === "right" ? box.y + 4 + box.span * frac : box.oy - 4;
        const delay = (((wi * 2 + i) % 5) * 0.22).toFixed(2);
        elems.push(
          `<line class="mc-win-rain-drop${staticCls}" x1="${r1(px)}" y1="${r1(py)}" x2="${r1(px - 3.6)}" y2="${r1(py + 10.5)}" stroke="var(--mc-map-distance)" stroke-width="1.35" stroke-linecap="round" opacity="0.76" style="animation-delay:${delay}s" />`
        );
      }
    } else if (kind === "fog" || kind === "cloudy") {
      const isFog = kind === "fog";
      const cx1 = box.x + box.w * 0.34;
      const cy1 = box.y + box.h * 0.52;
      const cx2 = box.x + box.w * 0.68;
      const cy2 = box.y + box.h * 0.44;
      if (isFog) {
        elems.push(
          `<ellipse class="mc-win-fog${staticCls}" cx="${r1(cx1)}" cy="${r1(cy1)}" rx="${r1(Math.min(26, box.w * 0.38))}" ry="5.5" fill="var(--mc-surface-raised)" opacity="0.52" style="animation-delay:${(wi * 0.7).toFixed(1)}s" />`,
          `<ellipse class="mc-win-fog${staticCls}" cx="${r1(cx2)}" cy="${r1(cy2 + 3)}" rx="${r1(Math.min(22, box.w * 0.32))}" ry="4.5" fill="var(--mc-surface-raised)" opacity="0.42" style="animation-delay:${(wi * 0.7 + 1.4).toFixed(1)}s" />`
        );
      } else {
        elems.push(
          `<g class="mc-win-cloud${staticCls}" opacity="0.62" style="animation-delay:${(wi * 0.9).toFixed(1)}s">
             <circle cx="${r1(cx1 - 5)}" cy="${r1(cy1 + 1)}" r="4.8" fill="var(--mc-surface-raised)" />
             <circle cx="${r1(cx1)}" cy="${r1(cy1 - 1.5)}" r="6" fill="var(--mc-surface-raised)" />
             <circle cx="${r1(cx1 + 6)}" cy="${r1(cy1 + 1)}" r="4.5" fill="var(--mc-surface-raised)" />
           </g>`,
          `<g class="mc-win-cloud${staticCls}" opacity="0.46" style="animation-delay:${(wi * 0.9 + 2.1).toFixed(1)}s">
             <circle cx="${r1(cx2 - 4)}" cy="${r1(cy2 + 1)}" r="4" fill="var(--mc-surface-raised)" />
             <circle cx="${r1(cx2 + 2)}" cy="${r1(cy2 - 0.8)}" r="4.8" fill="var(--mc-surface-raised)" />
           </g>`
        );
      }
    } else if (prof.isNight) {
      const starCount = lite ? 2 : 4;
      for (let i = 0; i < starCount; i += 1) {
        const frac = (i + 0.6) / (starCount + 0.3);
        const sx = box.x + 5 + (box.w - 10) * frac;
        const sy = box.y + 6 + ((i * 7 + wi * 3) % Math.max(8, Math.round(box.h - 12)));
        const delay = (((wi * 2 + i) % 5) * 0.55).toFixed(2);
        elems.push(
          `<circle class="mc-win-star${staticCls}" cx="${r1(sx)}" cy="${r1(sy)}" r="${(1.1 + (i % 2) * 0.55).toFixed(1)}" fill="var(--mc-fp-sun)" opacity="0.82" style="animation-delay:${delay}s" />`
        );
      }
      if (wi === 0) {
        const mx = r1(box.x + box.w * 0.78);
        const my = r1(box.y + box.h * 0.44);
        elems.push(
          `<path class="mc-win-moon" d="M ${mx} ${r1(my - 4.5)} A 4.5 4.5 0 1 0 ${mx} ${r1(my + 4.5)} A 3.4 3.4 0 1 1 ${mx} ${r1(my - 4.5)} Z" fill="var(--mc-fp-sun)" opacity="0.88" />`
        );
      }
    } else {
      // Clear daylight dust motes gently drifting near sunlit panes
      const mx = box.side === "left" ? win.x + 22 : box.side === "right" ? win.x - 22 : win.x + box.span * 0.5;
      const my = box.side === "left" || box.side === "right" ? win.y + box.span * 0.5 : box.side === "bottom" ? win.y - 22 : win.y + 24;
      elems.push(
        `<circle class="mc-win-sun-mote${staticCls}" cx="${r1(mx)}" cy="${r1(my)}" r="2.1" fill="var(--mc-fp-sun)" opacity="0.56" style="animation-delay:${(wi * 0.6).toFixed(1)}s" />`
      );
      clippedGroups.push(`<g class="mc-win-sun-mote-group">${elems.join("")}</g>`);
      return;
    }

    clippedGroups.push(
      `<g class="mc-win-clipped-pane" clip-path="url(#${clipId})">${elems.join("")}</g>`
    );
  });

  const moodClass =
    kind === "snow"
      ? "is-snow"
      : kind === "rain" || kind === "storm"
      ? "is-rain"
      : kind === "fog"
      ? "is-fog"
      : kind === "cloudy"
      ? "is-cloudy"
      : prof.isNight
      ? "is-night-sky"
      : "is-sunny";

  return `
    <g class="mc-exterior-weather mc-window-weather ${moodClass}" data-weather-kind="${esc(kind)}" pointer-events="none">
      <defs>${clips.join("")}</defs>
      ${clippedGroups.join("")}
    </g>
  `;
}

// ==================== 3. 门洞路径平滑步行 & 并肩陪伴真头像 ====================

function getDoorPortalPoints(room) {
  const d = room?.door;
  if (!d || !Number.isFinite(Number(d.x)) || !Number.isFinite(Number(d.y))) return null;
  const r = Number(d.radius) || 24;
  const ori = String(d.orientation || "bottom");
  const x = Number(d.x);
  const y = Number(d.y);
  if (ori === "top") {
    return { inner: { x: x + r * 0.5, y: y + 10 }, outer: { x: x + r * 0.5, y: y - 10 } };
  }
  if (ori === "bottom") {
    return { inner: { x: x + r * 0.5, y: y - 10 }, outer: { x: x + r * 0.5, y: y + 10 } };
  }
  if (ori === "left") {
    return { inner: { x: x + 10, y: y + r * 0.5 }, outer: { x: x - 10, y: y + r * 0.5 } };
  }
  return { inner: { x: x - 10, y: y + r * 0.5 }, outer: { x: x + 10, y: y + r * 0.5 } };
}

/**
 * 构建房间间沿门洞与过道的自然步行路点：避免直接斜穿实体墙体。
 */
export function computeDoorwayWaypoints(fromRoom, toRoom, fromPt, toPt) {
  if (!fromPt || !toPt) return [];
  const pts = [{ x: Number(fromPt.x), y: Number(fromPt.y) }];
  if (fromRoom && toRoom && fromRoom.room_id !== toRoom.room_id) {
    const pFrom = getDoorPortalPoints(fromRoom);
    const pTo = getDoorPortalPoints(toRoom);
    if (pFrom) {
      pts.push(pFrom.inner, pFrom.outer);
    }
    if (pFrom && pTo) {
      const dx = Math.abs(pFrom.outer.x - pTo.outer.x);
      const dy = Math.abs(pFrom.outer.y - pTo.outer.y);
      if (dx > 28 && dy > 28) {
        pts.push({ x: (pFrom.outer.x + pTo.outer.x) * 0.5, y: pFrom.outer.y });
        pts.push({ x: (pFrom.outer.x + pTo.outer.x) * 0.5, y: pTo.outer.y });
      }
    }
    if (pTo) {
      pts.push(pTo.outer, pTo.inner);
    }
  }
  pts.push({ x: Number(toPt.x), y: Number(toPt.y) });
  return pts;
}

export function computeSideBySideUserAnchor(room, rolePos, vbW = 640, vbH = 440) {
  const rx = Number(rolePos?.x ?? vbW * 0.5);
  const ry = Number(rolePos?.y ?? vbH * 0.5);
  const offsetX = 36;
  const offsetY = 4;
  if (room && Number.isFinite(room.x) && Number.isFinite(room.w)) {
    const minX = room.x + 20;
    const maxX = room.x + room.w - 20;
    const minY = room.y + 22;
    const maxY = room.y + room.h - 22;
    const preferRight = rx + offsetX <= maxX ? rx + offsetX : rx - offsetX;
    return {
      x: clamp(preferRight, minX, maxX),
      y: clamp(ry + offsetY, minY, maxY),
    };
  }
  return {
    x: clamp(rx + offsetX, 26, vbW - 26),
    y: clamp(ry + offsetY, 26, vbH - 26),
  };
}

export function renderSideBySideUserAvatarSvg({ userAnchor, userAvatarSrc = "", userAvatarMode = "auto_qq" } = {}) {
  if (!userAnchor) return "";
  const cleanSrc = userAvatarMode === "initials" ? "" : String(userAvatarSrc || "").trim();
  const inner = cleanSrc
    ? `<image id="mc-indoor-user-avatar-img" href="${esc(cleanSrc)}" x="-14" y="-14" width="28" height="28" preserveAspectRatio="xMidYMid slice" clip-path="url(#mc-indoor-user-avatar-clip)" />`
    : `<text text-anchor="middle" dy="4.2" fill="var(--mc-on-solid)" font-size="11" font-weight="700" font-family="var(--mc-font-serif)">你</text>`;
  return `
    <g class="mc-indoor-user-avatar" id="mc-indoor-user-avatar" pointer-events="none" transform="translate(${userAnchor.x.toFixed(1)}, ${userAnchor.y.toFixed(1)})">
      <circle r="18" fill="var(--mc-ok)" opacity="0.18" />
      <circle r="14.5" fill="var(--mc-ok)" stroke="var(--mc-surface-raised)" stroke-width="2.4" />
      ${inner}
      <rect x="-18" y="17" width="36" height="14" rx="7" fill="var(--mc-surface-raised)" stroke="var(--mc-ok)" stroke-width="0.9" />
      <text text-anchor="middle" y="27" fill="var(--mc-ok-ink)" font-size="8.5" font-weight="600">陪伴中</text>
    </g>
  `;
}

export function attachIndoorUserAvatarFallback(svgEl, { signal } = {}) {
  if (!svgEl) return;
  const img = svgEl.querySelector("#mc-indoor-user-avatar-img");
  if (!img || img._mcFallbackBound) return;
  img._mcFallbackBound = true;
  img.addEventListener(
    "error",
    () => {
      const parent = img.parentNode;
      if (!parent) return;
      img.remove();
      const t = document.createElementNS("http://www.w3.org/2000/svg", "text");
      t.setAttribute("text-anchor", "middle");
      t.setAttribute("dy", "4.2");
      t.setAttribute("fill", "var(--mc-on-solid)");
      t.setAttribute("font-size", "11");
      t.setAttribute("font-weight", "700");
      t.textContent = "你";
      parent.insertBefore(t, parent.querySelector("rect"));
    },
    signal ? { once: true, signal } : { once: true }
  );
}
