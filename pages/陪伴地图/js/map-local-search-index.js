/**
 * 陪伴地图 v3.2.0 · 全球本地毫秒级搜索索引（120 座世界城市 + 双语别名 + 世界奇观 + 已保存地标）
 * ----------------------------------------------------------------------------
 * - 严格中立全球地理数据（源自 Natural Earth 110m CC0），零硬编码私人设定、零外部网络请求。
 * - 支持中文简体/繁体、英文、去变音符号与常见城市缩写，在 < 5ms 内返回乐观搜索结果。
 */

const CJK_TRAD_MAP = {
  內: "内", 峽: "峡", 濱: "滨", 灣: "湾", 倫: "伦", 國: "国", 園: "园", 區: "区",
  風: "风", 聖: "圣", 島: "岛", 嶺: "岭", 觀: "观", 東: "东", 臺: "台", 廣: "广",
  門: "门", 蘭: "兰", 馬: "马", 羅: "罗", 爾: "尔", 蘇: "苏", 愛: "爱", 岡: "冈",
  慶: "庆", 廈: "厦", 青: "青", 陽: "阳", 漢: "汉", 達: "达", 華: "华", 紐: "纽",
  約: "约", 舊: "旧", 溫: "温", 哥: "哥", 盧: "卢", 薩: "萨", 烏: "乌", 魯: "鲁",
};

export function normalizeSearchText(raw = "") {
  return String(raw || "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[內峽濱灣倫國園區風聖島嶺觀東臺廣門蘭馬羅爾蘇愛岡慶廈陽漢達華紐約舊溫盧薩烏魯]/g, (c) => CJK_TRAD_MAP[c] || c)
    .replace(/[\s()（）\-_·.,，。'’]+/g, "");
}

// [id, zh, en, regionZh, lat, lng, isCapital, aliases]
const CITY_TUPLES = [
  ["tokyo", "东京", "Tokyo", "日本", 35.69, 139.75, 1, "東京,edo,tyo,kanto"],
  ["kyoto", "京都", "Kyoto", "日本", 35.01, 135.77, 0, "kansai,平安京"],
  ["osaka", "大阪", "Osaka", "日本", 34.69, 135.50, 0, "Ōsaka,kansai,osa"],
  ["sapporo", "札幌", "Sapporo", "日本", 43.06, 141.35, 0, "hokkaido,北海道"],
  ["fukuoka", "福冈", "Fukuoka", "日本", 33.59, 130.40, 0, "kyushu,九州"],
  ["seoul", "首尔", "Seoul", "韩国", 37.57, 127.00, 1, "汉城,icn,sel"],
  ["busan", "釜山", "Busan", "韩国", 35.18, 129.08, 0, "pusan"],
  ["beijing", "北京", "Beijing", "中国", 39.90, 116.39, 1, "peking,bj,pek"],
  ["shanghai", "上海", "Shanghai", "中国", 31.22, 121.43, 0, "sh,sha,pvg,魔都"],
  ["guangzhou", "广州", "Guangzhou", "中国", 23.13, 113.26, 0, "canton,gz,can"],
  ["shenzhen", "深圳", "Shenzhen", "中国", 22.54, 114.06, 0, "sz,szx"],
  ["hangzhou", "杭州", "Hangzhou", "中国", 30.27, 120.15, 0, "hz,hgh,西湖"],
  ["chengdu", "成都", "Chengdu", "中国", 30.67, 104.07, 0, "cd,ctu"],
  ["nanjing", "南京", "Nanjing", "中国", 32.06, 118.80, 0, "nanking,nj"],
  ["chongqing", "重庆", "Chongqing", "中国", 29.56, 106.55, 0, "cq,ckg"],
  ["suzhou", "苏州", "Suzhou", "中国", 31.30, 120.59, 0, "soochow"],
  ["xiamen", "厦门", "Xiamen", "中国", 24.48, 118.09, 0, "amoy,xmn"],
  ["qingdao", "青岛", "Qingdao", "中国", 36.07, 120.38, 0, "tsingtao"],
  ["urumqi", "乌鲁木齐", "Urumqi", "中国", 43.81, 87.57, 0, "Ürümqi"],
  ["hong_kong", "香港", "Hong Kong", "中国香港", 22.31, 114.18, 0, "hk,hkg"],
  ["taipei", "台北", "Taipei", "中国台湾", 25.04, 121.57, 0, "臺北,tpe"],
  ["singapore", "新加坡", "Singapore", "新加坡", 1.29, 103.85, 1, "sg,sin,狮城"],
  ["bangkok", "曼谷", "Bangkok", "泰国", 13.75, 100.51, 1, "bkk,krungthep"],
  ["kuala_lumpur", "吉隆坡", "Kuala Lumpur", "马来西亚", 3.14, 101.69, 1, "kl,kul"],
  ["hanoi", "河内", "Hanoi", "越南", 21.04, 105.85, 1, "han"],
  ["jakarta", "雅加达", "Jakarta", "印度尼西亚", -6.17, 106.83, 1, "jkt"],
  ["manila", "马尼拉", "Manila", "菲律宾", 14.61, 120.98, 1, "mnl"],
  ["yangon", "仰光", "Yangon", "缅甸", 16.79, 96.16, 0, "rangoon"],
  ["new_delhi", "新德里", "New Delhi", "印度", 28.60, 77.20, 1, "delhi,del"],
  ["mumbai", "孟买", "Mumbai", "印度", 19.07, 72.88, 0, "bombay,bom"],
  ["bengaluru", "班加罗尔", "Bengaluru", "印度", 12.97, 77.56, 0, "bangalore,blr"],
  ["kolkata", "加尔各答", "Kolkata", "印度", 22.57, 88.37, 0, "calcutta"],
  ["dhaka", "达卡", "Dhaka", "孟加拉国", 23.73, 90.41, 1, "dac"],
  ["kathmandu", "加德满都", "Kathmandu", "尼泊尔", 27.72, 85.31, 1, "ktm"],
  ["colombo", "科伦坡", "Colombo", "斯里兰卡", 6.93, 79.86, 1, "cmb"],
  ["islamabad", "伊斯兰堡", "Islamabad", "巴基斯坦", 33.69, 73.08, 1, "isb"],
  ["kabul", "喀布尔", "Kabul", "阿富汗", 34.52, 69.18, 1, ""],
  ["tashkent", "塔什干", "Tashkent", "乌兹别克斯坦", 41.30, 69.27, 1, ""],
  ["ulaanbaatar", "乌兰巴托", "Ulaanbaatar", "蒙古国", 47.92, 106.91, 1, ""],
  ["pyongyang", "平壤", "Pyongyang", "朝鲜", 39.02, 125.75, 1, ""],
  ["dubai", "迪拜", "Dubai", "阿联酋", 25.21, 55.29, 0, "dxb"],
  ["doha", "多哈", "Doha", "卡塔尔", 25.29, 51.53, 1, "doh"],
  ["riyadh", "利雅得", "Riyadh", "沙特阿拉伯", 24.63, 46.72, 1, "ruh"],
  ["tehran", "德黑兰", "Tehran", "伊朗", 35.67, 51.42, 1, "thr"],
  ["baghdad", "巴格达", "Baghdad", "伊拉克", 33.34, 44.39, 1, ""],
  ["jerusalem", "耶路撒冷", "Jerusalem", "以色列", 31.78, 35.21, 1, ""],
  ["istanbul", "伊斯坦布尔", "Istanbul", "土耳其", 41.02, 28.97, 0, "ist,君士坦丁堡"],
  ["ankara", "安卡拉", "Ankara", "土耳其", 39.93, 32.86, 1, ""],
  ["paris", "巴黎", "Paris", "法国", 48.86, 2.35, 1, "cdg,par,塞纳河"],
  ["london", "伦敦", "London", "英国", 51.50, -0.12, 1, "lhr,lon,uk,泰晤士"],
  ["edinburgh", "爱丁堡", "Edinburgh", "英国", 55.95, -3.19, 0, "edi,scotland"],
  ["dublin", "都柏林", "Dublin", "爱尔兰", 53.35, -6.26, 1, "dub"],
  ["berlin", "柏林", "Berlin", "德国", 52.52, 13.40, 1, "ber"],
  ["munich", "慕尼黑", "Munich", "德国", 48.14, 11.58, 0, "munchen,muc"],
  ["zurich", "苏黎世", "Zurich", "瑞士", 47.38, 8.54, 0, "zuerich,zrh"],
  ["bern", "伯尔尼", "Bern", "瑞士", 46.92, 7.47, 1, "berne"],
  ["geneva", "日内瓦", "Geneva", "瑞士", 46.20, 6.14, 0, "gva,geneve"],
  ["rome", "罗马", "Rome", "意大利", 41.90, 12.48, 1, "roma,fco"],
  ["milan", "米兰", "Milan", "意大利", 45.46, 9.19, 0, "milano,mxp"],
  ["florence", "佛罗伦萨", "Florence", "意大利", 43.77, 11.25, 0, "firenze,翡冷翠"],
  ["venice", "威尼斯", "Venice", "意大利", 45.44, 12.32, 0, "venezia"],
  ["madrid", "马德里", "Madrid", "西班牙", 40.40, -3.69, 1, "mad"],
  ["barcelona", "巴塞罗那", "Barcelona", "西班牙", 41.39, 2.17, 0, "bcn,加泰罗尼亚"],
  ["lisbon", "里斯本", "Lisbon", "葡萄牙", 38.72, -9.15, 1, "lisboa,lis"],
  ["amsterdam", "阿姆斯特丹", "Amsterdam", "荷兰", 52.35, 4.91, 1, "ams"],
  ["brussels", "布鲁塞尔", "Brussels", "比利时", 50.84, 4.33, 1, "bru,bruxelles"],
  ["prague", "布拉格", "Prague", "捷克", 50.09, 14.42, 1, "praha,prg"],
  ["budapest", "布达佩斯", "Budapest", "匈牙利", 47.50, 19.08, 1, "bud"],
  ["warsaw", "华沙", "Warsaw", "波兰", 52.23, 21.01, 1, "waw,warszawa"],
  ["athens", "雅典", "Athens", "希腊", 37.99, 23.73, 1, "ath"],
  ["stockholm", "斯德哥尔摩", "Stockholm", "瑞典", 59.32, 18.07, 1, "arn,sto"],
  ["oslo", "奥斯陆", "Oslo", "挪威", 59.92, 10.75, 1, "osl"],
  ["helsinki", "赫尔辛基", "Helsinki", "芬兰", 60.16, 24.93, 1, "hel"],
  ["reykjavik", "雷克雅未克", "Reykjavik", "冰岛", 64.15, -21.94, 1, "kef,iceland"],
  ["moscow", "莫斯科", "Moscow", "俄罗斯", 55.75, 37.61, 1, "svo,moskva"],
  ["kyiv", "基辅", "Kyiv", "乌克兰", 50.44, 30.51, 1, "kiev"],
  ["new_york", "纽约", "New York", "美国", 40.72, -74.00, 0, "nyc,jfk,manhattan,曼哈顿"],
  ["los_angeles", "洛杉矶", "Los Angeles", "美国", 34.05, -118.23, 0, "la,lax,hollywood"],
  ["san_francisco", "旧金山", "San Francisco", "美国", 37.78, -122.40, 0, "sf,sfo,三藩市"],
  ["chicago", "芝加哥", "Chicago", "美国", 41.85, -87.64, 0, "ord,chi"],
  ["washington_d_c", "华盛顿", "Washington, D.C.", "美国", 38.90, -77.01, 1, "dc,washington,iad"],
  ["miami", "迈阿密", "Miami", "美国", 25.79, -80.23, 0, "mia"],
  ["atlanta", "亚特兰大", "Atlanta", "美国", 33.74, -84.37, 0, "atl"],
  ["houston", "休斯敦", "Houston", "美国", 29.74, -95.35, 0, "iah"],
  ["seattle", "西雅图", "Seattle", "美国", 47.61, -122.33, 0, "sea"],
  ["boston", "波士顿", "Boston", "美国", 42.36, -71.06, 0, "bos"],
  ["toronto", "多伦多", "Toronto", "加拿大", 43.66, -79.39, 0, "yyz"],
  ["vancouver", "温哥华", "Vancouver", "加拿大", 49.28, -123.12, 0, "yvr"],
  ["ottawa", "渥太华", "Ottawa", "加拿大", 45.42, -75.70, 1, "yow"],
  ["mexico_city", "墨西哥城", "Mexico City", "墨西哥", 19.44, -99.13, 1, "cdmx,mex"],
  ["monterrey", "蒙特雷", "Monterrey", "墨西哥", 25.67, -100.33, 0, ""],
  ["havana", "哈瓦那", "Havana", "古巴", 23.13, -82.37, 1, ""],
  ["panama_city", "巴拿马城", "Panama City", "巴拿马", 8.97, -79.53, 1, ""],
  ["sao_paulo", "圣保罗", "Sao Paulo", "巴西", -23.56, -46.63, 0, "São Paulo,gru"],
  ["rio_de_janeiro", "里约热内卢", "Rio de Janeiro", "巴西", -22.91, -43.21, 0, "rio,里约"],
  ["brasilia", "巴西利亚", "Brasilia", "巴西", -15.78, -47.92, 1, "Brasília"],
  ["buenos_aires", "布宜诺斯艾利斯", "Buenos Aires", "阿根廷", -34.61, -58.43, 1, "eze"],
  ["santiago", "圣地亚哥", "Santiago", "智利", -33.44, -70.65, 1, "scl"],
  ["lima", "利马", "Lima", "秘鲁", -12.05, -77.05, 1, "lim"],
  ["bogota", "波哥大", "Bogota", "哥伦比亚", 4.60, -74.09, 1, "bog"],
  ["sydney", "悉尼", "Sydney", "澳大利亚", -33.87, 151.21, 0, "syd,雪梨"],
  ["melbourne", "墨尔本", "Melbourne", "澳大利亚", -37.82, 144.97, 0, "mel"],
  ["canberra", "堪培拉", "Canberra", "澳大利亚", -35.28, 149.13, 1, "cbr"],
  ["auckland", "奥克兰", "Auckland", "新西兰", -36.85, 174.76, 0, "akl"],
  ["wellington", "惠灵顿", "Wellington", "新西兰", -41.29, 174.78, 1, "wlg"],
  ["cairo", "开罗", "Cairo", "埃及", 30.05, 31.25, 1, "cai"],
  ["cape_town", "开普敦", "Cape Town", "南非", -33.92, 18.43, 1, "cpt"],
  ["johannesburg", "约翰内斯堡", "Johannesburg", "南非", -26.17, 28.03, 0, "jnb"],
  ["nairobi", "内罗毕", "Nairobi", "肯尼亚", -1.28, 36.81, 1, "nbo"],
  ["casablanca", "卡萨布兰卡", "Casablanca", "摩洛哥", 33.60, -7.62, 0, "cmn"],
  ["lagos", "拉各斯", "Lagos", "尼日利亚", 6.45, 3.39, 0, "los"],
  ["addis_ababa", "亚的斯亚贝巴", "Addis Ababa", "埃塞俄比亚", 9.04, 38.70, 1, "add"],
  ["algiers", "阿尔及尔", "Algiers", "阿尔及利亚", 36.77, 3.05, 1, ""],
  ["tunis", "突尼斯", "Tunis", "突尼斯", 36.80, 10.18, 1, ""],
  ["dakar", "达喀尔", "Dakar", "塞内加尔", 14.72, -17.48, 1, ""],
  ["accra", "阿克拉", "Accra", "加纳", 5.55, -0.22, 1, ""],
  ["abidjan", "阿比让", "Abidjan", "科特迪瓦", 5.32, -4.02, 1, ""],
  ["kinshasa", "金沙萨", "Kinshasa", "刚果民主共和国", -4.33, 15.31, 1, ""],
  ["luanda", "罗安达", "Luanda", "安哥拉", -8.84, 13.23, 1, ""],
  ["khartoum", "喀土穆", "Khartoum", "苏丹", 15.59, 32.53, 1, ""],
];

function makeCityEntry([id, name, en, region, lat, lng, capital, aliases = ""]) {
  const aliasList = String(aliases || "").split(",").map((s) => s.trim()).filter(Boolean);
  const fields = [name, en, region, id, ...aliasList].map(normalizeSearchText).filter(Boolean);
  return Object.freeze({
    id,
    name: `${name} (${en})`,
    city: name,
    en,
    region: region || name,
    kind: "city",
    lat,
    lng,
    zoom: 11.8,
    pitch: 46,
    bearing: 0,
    capital: Boolean(capital),
    wikiTitle: name,
    wikiEnTitle: en,
    display_name: region && region !== name ? `${name} · ${region}` : `${name} · ${en}`,
    source: "local_cities",
    _fields: fields,
    _hay: fields.join(" "),
  });
}

export const GLOBAL_CITIES_INDEX = CITY_TUPLES.map(makeCityEntry);
const _runtimeCities = [];
const _knownCityIds = new Set(GLOBAL_CITIES_INDEX.map((c) => c.id));
let _savedPlacesProvider = null;

export function registerLocalPlacesProvider(fn) {
  _savedPlacesProvider = typeof fn === "function" ? fn : null;
}

export function registerNaturalEarthCities(geoData) {
  const list = Array.isArray(geoData?.cities) ? geoData.cities : [];
  let added = 0;
  for (const c of list) {
    if (!c || !Number.isFinite(Number(c.lat)) || !Number.isFinite(Number(c.lng))) continue;
    const id = String(c.id || normalizeSearchText(c.en || c.name));
    if (!id || _knownCityIds.has(id)) continue;
    _knownCityIds.add(id);
    _runtimeCities.push(makeCityEntry([id, String(c.name || c.en || id), String(c.en || c.name || id), String(c.country_zh || ""), Number(c.lat), Number(c.lng), c.capital ? 1 : 0, ""]));
    added += 1;
  }
  return added;
}

function scoreCandidate(q, fields, hay, bonus = 0) {
  let score = 0;
  for (const f of fields) {
    if (!f) continue;
    if (f === q) { score = Math.max(score, 130); break; }
    if (f.startsWith(q)) score = Math.max(score, 114);
    else if (f.includes(q)) score = Math.max(score, 100);
    else if (f.length >= 2 && q.includes(f)) score = Math.max(score, 85);
  }
  if (!score && hay.includes(q)) score = 96;
  if (!score && q.length >= 3) {
    let hits = 0;
    const total = Math.max(1, q.length - 1);
    for (let i = 0; i < total; i += 1) if (hay.includes(q.slice(i, i + 2))) hits += 1;
    if (hits / total >= 0.55) score = Math.round((hits / total) * 75);
  }
  return score > 0 ? score + bonus : 0;
}

export function hasSearchCoordinates(place) {
  const valid = (value, limit) => (typeof value === "number" || typeof value === "string" && value.trim() !== "") &&
    Math.abs(Number(value)) <= limit;
  return valid(place?.lat, 90) && valid(place?.lng, 180);
}

function searchKey(item) {
  if (item.place_id) return JSON.stringify(["saved", item.world_id, item.place_id]);
  const id = item.source_id || item.osm_id || item.id;
  if (id) return JSON.stringify([item.source, item.osm_type, id]);
  return JSON.stringify([normalizeSearchText(item.name), normalizeSearchText(item.address || item.display_name ||
    [item.city, item.region_name || item.region].filter(Boolean).join(" ")), Number(item.lat), Number(item.lng)]);
}

export function distinctSearchResults(items, limit = Infinity) {
  const seen = new Set(), results = [];
  for (const item of items) {
    if (!hasSearchCoordinates(item)) continue;
    const key = searchKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    results.push(item);
    if (results.length >= limit) break;
  }
  return results;
}

/** 统一本地极速搜索（<5ms）：已保存地标 + 世界奇观 + 120+ 全球城市（中英双语） */
export function searchLocalGlobalPlaces(query = "", { wonders = [], places = null, limit = 6 } = {}) {
  const q = normalizeSearchText(query);
  if (!q || q.length < 2) return [];
  const scored = [];

  const savedList = Array.isArray(places) ? places : (typeof _savedPlacesProvider === "function" ? (_savedPlacesProvider() || []) : []);
  for (const p of savedList) {
    if (!hasSearchCoordinates(p)) continue;
    const fields = [p.name, p.city, p.region, p.country, ...(Array.isArray(p.tags) ? p.tags : [])].map(normalizeSearchText).filter(Boolean);
    const score = scoreCandidate(q, fields, fields.join(" "), 14);
    if (score > 0) {
      scored.push({
        score,
        item: {
          id: p.place_id || p.id || normalizeSearchText(p.name),
          place_id: p.place_id || "",
          world_id: p.world_id,
          address: p.address || p.subtitle || "",
          wishlist_status: p.wishlist_status,
          name: String(p.name || p.city || "已收藏地点"),
          city: String(p.city || p.name || ""),
          region: String(p.region_name || p.region || p.country || "世界已收藏地标"),
          kind: String(p.kind || "landmark"),
          lat: Number(p.lat),
          lng: Number(p.lng),
          zoom: 14.2,
          pitch: 55,
          bearing: 0,
          wikiTitle: String(p.name || p.city || ""),
          display_name: [p.city, p.region || "世界已收藏地标"].filter(Boolean).join(" · "),
          source: "saved_place",
        },
      });
    }
  }

  for (const w of Array.isArray(wonders) ? wonders : []) {
    const fields = [w.name, w.wikiTitle, w.wikiEnTitle, w.city, w.region, w.id].map(normalizeSearchText).filter(Boolean);
    const score = scoreCandidate(q, fields, fields.join(" "), 8);
    if (score > 0) scored.push({ score, item: { ...w, display_name: `${w.city} · ${w.region}`, source: "voyager_wonders" } });
  }

  for (const c of [...GLOBAL_CITIES_INDEX, ..._runtimeCities]) {
    const score = scoreCandidate(q, c._fields, c._hay, c.capital ? 3 : 0);
    if (score > 0) {
      const { _fields, _hay, ...clean } = c;
      scored.push({ score, item: clean });
    }
  }

  scored.sort((a, b) => b.score - a.score);
  return distinctSearchResults(scored.map(entry => entry.item), limit);
}
