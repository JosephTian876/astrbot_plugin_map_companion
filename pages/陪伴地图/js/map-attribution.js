/**
 * Map canvas attribution capsule is intentionally hidden so the canvas stays clean
 * (full third-party attributions live in README.md, THIRD_PARTY_NOTICES.md, and Settings -> About).
 * This helper defensively strips any stray MapLibre attribution DOM and resets --mc-credit-height.
 */
export function attachMapAttribution(map) {
  const container = map?.getContainer?.();
  if (!container) return;
  for (const el of container.querySelectorAll?.(".maplibregl-ctrl-attrib, .mc-map-credit") || []) {
    el.remove?.();
  }
  const view = container.closest?.("#view-map");
  view?.style?.setProperty?.("--mc-credit-height", "0px");
}
