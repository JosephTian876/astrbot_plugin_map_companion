export function validNumber(value) {
  return (typeof value === "number" || typeof value === "string" && value.trim() !== "") && Number.isFinite(Number(value));
}

export function locationPair(lat, lng) {
  return validNumber(lat) && validNumber(lng) && Math.abs(lat) <= 90 && Math.abs(lng) <= 180
    ? { lat: Number(lat), lng: Number(lng) } : null;
}

export function transitPoint(tr) {
  const point = tr?.active_leg_position;
  return locationPair(point?.y, point?.x) || locationPair(tr?.current_lat, tr?.current_lng);
}

export function companionPoint(snapshot) {
  return (snapshot?.transit?.active !== false && transitPoint(snapshot?.transit)) ||
    locationPair(snapshot?.latitude, snapshot?.longitude);
}

export function progressDecision(state, payload) {
  const current = state.scene_snapshot?.transit || state.presence?.transit;
  const delta = payload.transit_progress;
  if (!current || current.active === false || payload.presence?.transit === null ||
      delta.active === false || delta.status && !["commuting", "in_transit"].includes(delta.status)) return "refresh";
  if (["journey_id", "itinerary_leg_id", "from_place_id", "to_place_id", "edge_id"].some(key =>
      delta[key] && current[key] && delta[key] !== current[key])) return "refresh";
  const knownTrip = current.journey_id && delta.journey_id === current.journey_id;
  const legacy = !current.journey_id && !delta.journey_id &&
    delta.from_place_id && delta.to_place_id && delta.from_place_id === current.from_place_id &&
    delta.to_place_id === current.to_place_id;
  if (!knownTrip && !legacy) return "refresh";
  const value = delta.progress;
  if (!validNumber(value) || value < 0 || value >= 1) return "refresh";
  if (validNumber(current.progress) && Number(value) < Number(current.progress)) return "ignore";
  return "merge";
}

export function mergeTransitDelta(snapshot, presence, delta) {
  const tr = presence.transit;
  const previous = snapshot.transit;
  const base = tr === null ? null : tr ?
    { ...(previous?.journey_id === tr.journey_id ? previous : {}), ...tr } : previous;
  const transit = tr === null ? null : delta ? { ...base, ...delta } : base;
  const leg = delta?.active_leg_position;
  const point = locationPair(leg?.y, leg?.x) || locationPair(delta?.lat, delta?.lng) ||
    locationPair(presence.current_lat, presence.current_lng) || transitPoint(tr) || companionPoint(snapshot);
  if (point && transit) {
    const next = { ...transit, current_lat: point.lat, current_lng: point.lng };
    if (delta && !leg) delete next.active_leg_position;
    return { transit: next, point };
  }
  return { transit, point };
}

const TRANSIT_MODE_TABLE = Object.freeze({
  bike: Object.freeze({ mode: "bike", icon: "🚲", label: "骑行" }),
  walk: Object.freeze({ mode: "walk", icon: "🚶", label: "步行" }),
  car: Object.freeze({ mode: "car", icon: "🚗", label: "驾车" }),
  taxi: Object.freeze({ mode: "taxi", icon: "🚕", label: "打车" }),
  bus: Object.freeze({ mode: "bus", icon: "🚌", label: "公交" }),
  subway: Object.freeze({ mode: "subway", icon: "🚇", label: "轨交" }),
  tram: Object.freeze({ mode: "tram", icon: "🚊", label: "电车" }),
  rail: Object.freeze({ mode: "rail", icon: "🚆", label: "列车" }),
  flight: Object.freeze({ mode: "flight", icon: "✈️", label: "航班" }),
  ferry: Object.freeze({ mode: "ferry", icon: "⛴️", label: "轮渡" }),
  commuting: Object.freeze({ mode: "commuting", icon: "🚌", label: "通勤" }),
  stay: Object.freeze({ mode: "stay", icon: "📍", label: "停留" }),
});

const TRANSIT_MODE_ALIASES = Object.freeze({
  bike: "bike", cycling: "bike", bicycle: "bike", cycle: "bike", ebike: "bike",
  walk: "walk", walking: "walk", foot: "walk", on_foot: "walk", stroll: "walk", hike: "walk", hiking: "walk",
  car: "car", drive: "car", driving: "car", in_vehicle: "car", auto: "car",
  taxi: "taxi", ridehail: "taxi", cab: "taxi", rideshare: "taxi",
  bus: "bus", transit: "bus", coach: "bus", shuttle: "bus",
  commuting: "commuting",
  subway: "subway", metro: "subway", underground: "subway",
  tram: "tram", streetcar: "tram", light_rail: "tram", lightrail: "tram",
  rail: "rail", train: "rail", hsr: "rail", high_speed_rail: "rail", shinkansen: "rail", railway: "rail",
  flight: "flight", plane: "flight", air: "flight", airplane: "flight", fly: "flight", flying: "flight",
  ferry: "ferry", ship: "ferry", boat: "ferry", cruise: "ferry", water_taxi: "ferry",
  stay: "stay", idle: "stay", staying: "stay", stationary: "stay", resting: "stay",
});

export function resolveTransitModeMeta(mode = "") {
  const raw = String(mode ?? "").trim().toLowerCase();
  const canonical = TRANSIT_MODE_ALIASES[raw];
  if (canonical && TRANSIT_MODE_TABLE[canonical]) {
    return TRANSIT_MODE_TABLE[canonical];
  }
  return { mode: raw || "unknown", icon: "🧭", label: "前行" };
}
