import { store } from "./state-store.js";

export function requestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, "0")).join("");
}

// All user text goes through textContent. The native modal contains focus and
// returns it to the invoking control, including when an async preview is closed.
export function reviewDialog(title, target = store.target) {
  const dialog = document.createElement("dialog");
  dialog.className = "mc-review";
  dialog.setAttribute("aria-label", title);
  dialog.innerHTML = `
    <div class="mc-review-content">
      <h2></h2>
      <div class="mc-review-fields"></div>
      <div class="mc-review-preview"></div>
      <p role="status" aria-live="polite"></p>
    </div>
    <div class="mc-review-actions">
      <button type="button" class="mc-btn" autofocus>取消</button>
      <button type="button" class="mc-btn mc-btn-primary" disabled>预览</button>
    </div>`;
  dialog.querySelector("h2").textContent = title;
  const fields = dialog.querySelector(".mc-review-fields");
  const preview = dialog.querySelector(".mc-review-preview");
  const status = dialog.querySelector("[role=status]");
  const [cancel, submit] = dialog.querySelectorAll("button");
  let action, busy = false, revision = 0;
  const active = () => dialog.open && store.target === target;
  const unsubscribe = store.subscribe(() => { if (!active()) dialog.close(); });
  dialog.addEventListener("close", () => {
    unsubscribe();
    dialog.remove();
  }, { once: true });
  cancel.onclick = () => dialog.close();
  dialog.addEventListener("keydown", event => event.stopPropagation());
  function next(label, handler, message, committing) {
    revision++;
    action = handler && { handler, message, committing };
    submit.textContent = label;
    submit.disabled = busy || !handler;
  }
  async function run(handler, message = "正在准备预览…", committing = false) {
    if (busy || !active() || !handler) return;
    busy = true;
    const current = revision;
    const live = () => active() && revision === current;
    submit.disabled = true;
    fields.inert = committing;
    cancel.textContent = committing ? "关闭" : "取消";
    status.textContent = message;
    try {
      await handler(live);
      if (status.textContent === message) status.textContent = "";
    } catch (error) {
      if (live()) status.textContent = error.message || "操作未完成，请重试";
    } finally {
      busy = false;
      fields.inert = false;
      submit.disabled = !action;
      cancel.textContent = "取消";
    }
  }
  submit.onclick = () => run(action?.handler, action?.message, action?.committing);
  document.body.appendChild(dialog);
  dialog.showModal();
  return {
    dialog, fields, preview, status, run, active,
    next,
  };
}

export function checkbox(parent, text, checked = false) {
  const label = document.createElement("label");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = checked;
  label.append(box, document.createTextNode(text));
  parent.append(label);
  return box;
}

export function describe(parent, text, tag = "p") {
  const element = document.createElement(tag);
  element.textContent = text;
  parent.append(element);
  return element;
}
