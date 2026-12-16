/**
 * Android text zoom changes the glyph metrics of controls independently of
 * CSS viewport units. Measure the same labels that the user will read.
 */
export function selectModeLabels({ width, actions, count, full, short }) {
  const room = width - actions - 8;
  if (room >= (full + 8) * count) return "full";
  if (room >= Math.max(36, short + 8) * count) return "short";
  return width - 2 >= (short + 6) * count ? "stack" : "icons";
}

export function watchMobileMapLayout(doc, win, onLayout) {
  const get = id => doc.getElementById(id);
  const view = get("view-map");
  const bar = get("mc-m-mode-bar");
  const actions = bar?.querySelector(".mc-m-mode-actions");
  if (!actions || !win?.ResizeObserver) return () => {};
  const short = [...bar.querySelectorAll(".mc-mode-short")];
  const full = [...bar.querySelectorAll(".mc-mode-full")];
  const title = get("sheet-place-title");
  const mood = get("sheet-mood-badge");
  const right = mood?.parentElement;
  const details = get("sheet-details");
  const bottom = get("mc-mobile-bottom-left");
  const card = get("world-welcome-card");
  const toggle = get("btn-welcome-toggle");
  const maxWidth = labels => Math.max(...labels.map(el => el.offsetWidth));
  let nextFrame;
  const sync = () => {
    if (!bar.clientWidth) return;
    const mode = selectModeLabels({
      width: bar.clientWidth, actions: actions.offsetWidth, count: short.length,
      full: maxWidth(full), short: maxWidth(short),
    });
    const compact = title?.offsetHeight > 24;
    const quickTop = bar.offsetTop + bar.offsetHeight + 6;
    const railStart = quickTop + (mode === "stack" ? actions.offsetHeight + 6 : 0);
    const peek = parseFloat(win.getComputedStyle(view).getPropertyValue("--mc-m-sheet-peek")) || 74;
    const bottomSpace = Math.max(38, bottom.offsetHeight);
    const railRoom = view.clientHeight - peek - bottomSpace - 16 - railStart;
    view.classList.toggle("is-compact-tools", (compact && bar.clientWidth <= 460) || railRoom < 202);
    view.dataset.modeLabels = mode;
    view.dataset.railLayout = railRoom >= 388 ? "single" : railRoom >= 222 ? "double" : "short";
    view.style.setProperty("--mc-m-quick-top", quickTop + "px");
    view.style.setProperty("--mc-m-tools-top", railStart + "px");
    view.style.setProperty("--mc-m-bottom-space", bottomSpace + "px");
    get("mobile-sheet")?.classList.toggle("is-large-type", compact);
    if (onLayout) {
      win.cancelAnimationFrame(nextFrame);
      nextFrame = win.requestAnimationFrame(onLayout);
    }
    if (right && mood && details) {
      if (compact && mood.parentElement !== details) details.append(mood);
      else if (!compact && mood.parentElement !== right) right.prepend(mood);
    }
  };
  const setExpanded = open => {
    card.classList.toggle("is-expanded", open);
    toggle.setAttribute("aria-expanded", String(open));
    toggle.textContent = open ? "收起" : "设定世界";
    card.scrollTop = 0;
  };
  const onToggle = () => setExpanded(!card.classList.contains("is-expanded"));
  const onKey = ev => {
    if (ev.key !== "Escape" || !card.classList.contains("is-expanded")) return;
    ev.preventDefault();
    ev.stopPropagation();
    setExpanded(false);
    toggle.focus();
  };
  toggle?.addEventListener("click", onToggle);
  card?.addEventListener("keydown", onKey);
  const observer = new win.ResizeObserver(sync);
  for (const el of [view, bar, actions, ...short, ...full, title, bottom, card, get("ge-gps-status-pill"), get("mc-sync-note")]) {
    if (el) observer.observe(el);
  }
  return () => {
    observer.disconnect();
    win.cancelAnimationFrame(nextFrame);
    toggle?.removeEventListener("click", onToggle);
    card?.removeEventListener("keydown", onKey);
  };
}
