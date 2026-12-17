// Only the open menu needs an invalidation key. Avoid serializing room
// contents, image data or the complete world on each progress update.
export function sheetTarget(state = {}) {
  return JSON.stringify([
    state.activeView, state.activeIndoorSpaceId, state.authEpoch, state.scope,
    state.world?.role_id, state.world?.world_id, state.companion_permissions,
  ]);
}

export function sheetSignature(type, state = {}, engine = {}, doc = globalThis.document) {
  const { indoor_spaces: spaces = [], mapSubView } = state;
  const element = id => doc?.getElementById?.(id);
  const space = () => spaces.find(s => s.space_id === state.activeIndoorSpaceId) || spaces[0];
  const flags = [engine.terrainEnabled, engine.labelsEnabled, engine.cloudsEnabled, engine.realDayNight];
  switch (type) {
    case "indoor-space":
      return JSON.stringify(spaces.map(s => [s.space_id, s.name, s.companion_present]));
    case "indoor-floor":
      return JSON.stringify([state.activeIndoorFloorId, space()?.floors?.map(f => [f.floor_id, f.label])]);
    case "indoor-workshop":
      return JSON.stringify([state.indoorStudioOpen, state.indoorCalibrateMode, space()?.backdrop_mode]);
    case "layers":
      return JSON.stringify([mapSubView, state.mapLayerMode || engine.currentLayerMode,
        state.ui_prefs?.route_line_mode || engine.routeLineMode, ...flags]);
    case "tools":
      return JSON.stringify([mapSubView, state.workshopEditMode, engine.measureActive,
        engine.autoOrbiting, engine._offlineGlobeActive, ...flags]);
    case "quick-map":
      return JSON.stringify([mapSubView, state.showTrails, state.showFog, state.photoWallOpen,
        Boolean(spaces.length), element("world-welcome-card")?.hidden, element("ge-gps-status-pill")?.hidden,
        element("btn-ge-gps-status-help")?.textContent, element("btn-m-rail-tilt")?.getAttribute("aria-pressed")]);
    case "scene": {
      const stage = element("scene-stage");
      return JSON.stringify([stage?.classList.contains("has-scene-art"), stage?.dataset.artFit,
        element("btn-scene-indoor")?.hidden]);
    }
    default:
      return type;
  }
}

export function keepSheetPosition(body) {
  const active = body.ownerDocument.activeElement;
  const key = body.contains(active) && Object.keys(active.dataset).find(k => k.startsWith("m") || k === "quickMap");
  const top = body.scrollTop;
  return () => {
    body.scrollTop = top;
    if (!key) return;
    const next = [...body.querySelectorAll("button")].find(el => el.dataset[key] === active.dataset[key]);
    (next || body.ownerDocument.getElementById("btn-m-bs-close"))?.focus({ preventScroll: true });
  };
}
