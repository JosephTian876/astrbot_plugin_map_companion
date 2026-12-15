/** Keep the renderer’s active-source list and native expandable details in sync. */
export function attachMapAttribution(map) {
  const details = map.getContainer?.()?.querySelector(".maplibregl-ctrl-attrib");
  const sources = details?.querySelector(".maplibregl-ctrl-attrib-inner");
  const toggle = details?.querySelector("summary");
  if (!toggle || !sources) return;
  const corner = details.parentElement;
  const credit = document.createElement("a");
  credit.className = "mc-map-credit";
  credit.href = "https://www.openstreetmap.org/copyright";
  credit.target = "_blank";
  credit.rel = "noopener noreferrer";
  credit.textContent = "© OpenStreetMap contributors";
  toggle.title = "地图来源与版权";
  toggle.setAttribute("aria-label", toggle.title);
  // MapLibre opens its compact panel on first layout. Collapse only that
  // initial expansion on mobile, keeping all sources and native controls.
  let initialLayout = true;
  const sync = () => {
    if (initialLayout && details.classList.contains("maplibregl-compact")) {
      initialLayout = false;
      if (document.documentElement.classList.contains("mc-mobile-ui")) {
        details.classList.remove("maplibregl-compact-show");
        details.open = false;
      }
    }
    const text = sources.textContent.trim();
    credit.hidden = !/\bOpenStreetMap\b/i.test(text);
    if (!credit.hidden && !credit.isConnected) details.before(credit);
    toggle.setAttribute("aria-expanded", String(details.classList.contains("maplibregl-compact-show")));
    for (const link of sources.querySelectorAll("a[target='_blank']")) link.rel = "noopener noreferrer";
  };
  corner.classList.add("mc-map-credits");
  const observer = new MutationObserver(sync);
  const view = corner.closest("#view-map");
  const sizing = typeof ResizeObserver === "function" && view
    ? new ResizeObserver(() => view.style.setProperty("--mc-credit-height", corner.offsetHeight + "px"))
    : null;
  sizing?.observe(corner);
  observer.observe(sources, { childList: true, characterData: true, subtree: true });
  observer.observe(details, { attributes: true, attributeFilter: ["class"] });
  sync();
  map.once("remove", () => {
    observer.disconnect();
    sizing?.disconnect();
    view?.style.removeProperty("--mc-credit-height");
    credit.remove();
    corner.classList.remove("mc-map-credits");
  });
}
