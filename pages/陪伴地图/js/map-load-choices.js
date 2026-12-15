export function hideMapLoadChoices(engine) {
  engine._mapChoices?.remove();
  engine._mapChoices = null;
}

export function showMapLoadChoices(engine) {
  if (typeof document === "undefined") return;
  const host = document.getElementById("map-layer-world");
  if (!host || engine.renderTier === "text") return;
  engine._dismissBootVeil?.();
  hideMapLoadChoices(engine);
  const choices = document.createElement("section");
  choices.className = "mc-map-load-choices";
  choices.setAttribute("role", "status");
  const label = document.createElement("strong");
  label.textContent = "暂时无法加载在线地图。自动切换已关闭。";
  choices.append(label);
  for (const [name, action] of [
    ["重新加载", () => engine.switchTier("tier1_maplibre")],
    ["使用离线地图", () => engine._activateTier0()],
    ["纯文字", () => engine.callbacks.onUseText?.()],
  ]) {
    const button = document.createElement("button");
    button.className = "mc-btn";
    button.type = "button";
    button.textContent = name;
    button.addEventListener("click", action);
    choices.append(button);
  }
  engine._mapChoices = choices;
  host.append(choices);
}
