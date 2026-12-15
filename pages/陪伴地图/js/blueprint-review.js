import { store } from "./state-store.js";
import { checkbox, describe, requestId, reviewDialog } from "./review-dialog.js";

function textArea(container, id, caption) {
  const label = describe(container, caption, "label");
  label.htmlFor = id;
  const input = describe(container, "", "textarea");
  input.className = "mc-textarea";
  input.id = id;
  input.rows = 3;
  return input;
}

function showDetails(container, data) {
  const details = describe(container, "", "details");
  describe(details, "查看完整内容", "summary");
  details.ontoggle = () => {
    if (details.open && !details.querySelector("pre")) describe(details, JSON.stringify(data, null, 2), "pre");
  };
}

function renderRoomChoices(container, space) {
  describe(container, "只分享已保存的房间和所选房间之间的门，不含照片和便签。");
  const selected = store.state.inspectedRoomId || store.state.selectedRoomId;
  const list = describe(container, "", "fieldset");
  describe(list, "请选择 1 至 12 间房", "legend");
  const floors = new Map((space.floors || []).map(floor => [floor.floor_id, floor.label || floor.floor_id]));
  const rooms = space.rooms?.length ? space.rooms : (space.floors || []).flatMap(floor => floor.rooms || []);
  const choices = rooms.map(room => {
    const floor = floors.get(room.floor_id) || room.floor_id || "";
    const box = checkbox(list, [floor, room.name].filter(Boolean).join(" · "), room.room_id === selected);
    return { id: room.room_id, box };
  });
  const names = checkbox(container, "保留空间、房间和家具名称");
  return () => {
    const ids = choices.filter(choice => choice.box.checked).map(choice => choice.id);
    if (!ids.length || ids.length > 12 || ids.some(id => !id || id.includes(","))) {
      throw new Error("请选择 1 至 12 间可识别的房间。");
    }
    return { room_ids: ids.join(","), include_names: Number(names.checked) };
  };
}

function renderCreativeChoices(container, state) {
  describe(container, "默认仅分享主题与氛围。选中下方项目会附上相应文字和设置，请仔细核对。");
  const choices = [];
  const add = (id, label) => choices.push({ id, box: checkbox(container, label) });
  if (state.theme_overlay?.name) add("theme_name", "主题名称 · " + state.theme_overlay.name);
  for (const [key, label] of Object.entries({ sticky_notes: "便签", widgets: "组件", story_routes: "路线", rules: "规则" })) {
    (state[key] || []).forEach((item, i) => add(key + ":" + i, label + " · " + (item.text || item.title || item.name || i + 1)));
  }
  return () => {
    const ids = choices.filter(choice => choice.box.checked).map(choice => choice.id);
    return ids.length ? { include: ids.join(",") } : {};
  };
}

export function reviewBlueprint({ app, api, space, overview, importing = false, code = "", onApplied }) {
  const target = store.target;
  const rev = space?.layout_rev ?? overview?.rev;
  if (target.scope !== "private" || !target.role_id || !target.world_id || !rev ||
      store.state.transfer_version !== 1 || (!space && overview?.world_id !== target.world_id)) {
    app.ui.toast("请先在当前私人窗口载入最新版本。", "risk");
    return;
  }
  const payload = { ...target, base_rev: rev };
  if (space) payload.space_id = space.space_id;
  const title = space ? "房间蓝图" : "共创蓝图";
  const prefix = space ? "MCBP1:" : "MCBP2:";
  const review = reviewDialog(title, target);
  const { dialog, fields, preview, status, next } = review;
  dialog.id = space ? "modal-indoor-blueprint" : "modal-cocreate-blueprint";
  const where = [store.state.world.name, space?.name, "版本 " + rev].filter(Boolean).join(" · ");
  describe(fields, where, "strong");
  const select = describe(fields, "", "select");
  select.className = "mc-select";
  select.setAttribute("aria-label", "蓝图操作");
  select.add(new Option("分享蓝图", "share"));
  select.add(new Option("导入蓝图", "import"));
  select.value = importing ? "import" : "share";
  const sharePanel = describe(fields, "", "div");
  const selection = space ? renderRoomChoices(sharePanel, space) : renderCreativeChoices(sharePanel, overview.state || {});
  const importPanel = describe(fields, "", "div");
  const input = textArea(importPanel, "bp-import-text", "粘贴以 " + prefix + " 开头的蓝图码");
  input.value = code;
  const replace = checkbox(importPanel, space ? "替换当前空间的全部房间" : "替换当前世界的共创内容");
  describe(importPanel, "默认创建独立副本，伙伴留在当前世界。勾选替换时会保留修改历史。");

  if (space) {
    const watch = store.subscribe(() => {
      const active = store.getActiveIndoorSpace();
      if (space.space_id !== active?.space_id || rev !== active?.layout_rev || store.state.activeView !== "indoor") {
        dialog.close();
      }
    });
    dialog.addEventListener("close", watch, { once: true });
  }

  const reset = () => {
    preview.replaceChildren();
    status.textContent = "";
    const share = select.value === "share";
    sharePanel.hidden = !share;
    importPanel.hidden = share;
    next(share ? "预览分享" : "预览导入", share ? prepareShare : prepareImport);
  };
  async function prepareShare(live) {
    const params = { ...payload, ...selection() };
    const res = space ? await api.exportIndoorBlueprint(params) : await api.get("cocreate/blueprint/export", params);
    if (!live()) return;
    const output = space ? res?.compact_code : res?.blueprint;
    const data = space ? res?.blueprint : res?.preview;
    if (!output?.startsWith(prefix) || !data || (space
      ? (res.space_id && res.space_id !== space.space_id) || (res.base_rev && res.base_rev !== rev) ||
        data.rooms?.length !== params.room_ids.split(",").length
      : res.world_id !== target.world_id || res.rev !== rev)) {
      throw new Error("蓝图版本或分享范围已变更，请重新载入。");
    }
    const message = space ? data.rooms.map(room => room.name).join("、") : describeCreative(data);
    describe(preview, message, "strong");
    showDetails(preview, data);
    const result = textArea(preview, "bp-export-text", "已核对的蓝图码");
    result.readOnly = true;
    result.value = output;
    result.focus();
    next("复制蓝图码", async current => {
      try {
        await navigator.clipboard.writeText(output);
        if (current()) status.textContent = "蓝图码已复制。";
      } catch {
        if (!current()) return;
        status.textContent = "无法访问剪贴板，请手动复制已选中的蓝图码。";
        result.focus();
        result.select();
      }
    }, "正在复制…");
  }
  async function prepareImport(live) {
    const raw = input.value.trim();
    if (!raw) throw new Error("请先粘贴蓝图码。");
    const mode = replace.checked ? "replace" : "copy";
    const source = space
      ? (raw.startsWith(prefix) ? { compact_code: raw } : { blueprint: JSON.parse(raw) })
      : { blueprint: raw };
    const send = args => {
      const body = { ...payload, ...source, mode, ...args };
      return space ? api.importIndoorBlueprint(body) : api.post("cocreate/blueprint/import", body);
    };
    const data = await send({ preview: true });
    if (!live()) return;
    if (data?.preview !== true || !data.preview_hash || data.mode !== mode || data.base_rev !== rev ||
        data.world_id !== target.world_id || (space && data.space_id !== space.space_id)) {
      throw new Error("预览版本或目标已变化，请重新载入。");
    }
    const message = space ? data.floor_count + " 层 · " + data.room_count + " 间房" : describeCreative(data.state);
    describe(preview, message, "strong");
    const affected = space ? "将替换 " + data.replaced_rooms + " 间房。" : "将替换主题、氛围、便签、组件、路线和规则。";
    describe(preview, mode === "copy" ? "将创建独立副本，当前世界保持不变。" : where + "。" + affected);
    if (data.state) showDetails(preview, data.state);
    preview.tabIndex = -1;
    preview.focus();
    const confirmation = { preview_hash: data.preview_hash, request_id: requestId(), preview: false, confirm: true };
    next(mode === "copy" ? "创建副本" : "确认替换", async current => {
      const result = await send(confirmation);
      if (!current()) return;
      const copy = mode === "copy";
      if (!result?.ok || result.preview || result.mode !== mode || !result.world_id ||
          copy === (result.world_id === target.world_id) ||
          (space && (result.role_id !== target.role_id || !result.indoor_space || (!copy && result.space_id !== space.space_id)))) {
        throw new Error("未能确认导入结果，请先核对当前世界。");
      }
      dialog.close();
      if (copy) {
        app.ui.toast("已保存独立副本，可在世界列表中切换。");
        try {
          const listing = await api.listWorlds(target);
          if (target === store.target && Array.isArray(listing?.worlds)) store.set({ worlds: listing.worlds }, "worlds_list");
        } catch {
          if (target === store.target) app.ui.toast("副本已保存。世界列表暂时无法更新，请稍后刷新。", "risk");
        }
      } else {
        onApplied?.(result);
        app.ui.toast("已替换「" + (space?.name || store.state.world.name) + "」的" + title + "。");
      }
    }, "正在导入…", true);
  }
  fields.addEventListener("input", reset);
  fields.addEventListener("change", reset);
  reset();
  return dialog;
}

function describeCreative(data) {
  const count = key => data?.[key]?.length || 0;
  return "主题和氛围 · " + count("sticky_notes") + " 张便签 · " + count("widgets") + " 个组件 · " +
    count("story_routes") + " 条路线 · " + count("rules") + " 条规则";
}
