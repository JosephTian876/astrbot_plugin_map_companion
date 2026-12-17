import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { arrayBufferToBase64, downloadBase64File } from "./settings-media-controller.js";
import { checkbox, describe, requestId, reviewDialog } from "./review-dialog.js";

const MiB = 1024 * 1024;

function downloadJson(data) {
  const blob = new Blob([JSON.stringify(data)], { type: "application/json;charset=utf-8" });
  if (blob.size > 4 * MiB) throw new Error("模板超过 4 MB，请减少地点后重试。");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "shared.worldpack.json";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export function openWorldTransfer(app, { target, zipped, file }) {
  if (target !== store.target) return;
  if (target.scope !== "private" || !target.world_id || !target.role_id) {
    return app.ui.toast("请在已选定角色和世界的私人窗口中操作。", "risk");
  }
  if (store.state.transfer_version !== 1) {
    return app.ui.toast("当前服务尚不支持安全预览，请更新地图服务后重新打开。", "risk");
  }
  const format = zipped ? "压缩包" : "世界文件";
  const mb = zipped ? 20 : 4;
  if (file && (!file.size || file.size > mb * MiB)) {
    return app.ui.toast("请选择非空的" + format + "，最大 " + mb + " MB。", "risk");
  }
  const review = reviewDialog(file ? "导入世界副本" : "分享世界模板", target);
  const { world } = store.state;
  describe(review.fields, (world.role_name || target.role_id) + " · " + world.name, "strong");
  if (file) previewImport(app, review, target, zipped, file);
  else selectTemplate(app, review, target, zipped);
}

function selectTemplate(app, review, target, zipped) {
  const { fields, preview, status, next, dialog } = review;
  const { world, indoor_spaces: spaces, places } = store.state;
  describe(fields, "默认匿名，不含真实坐标和私人记录。");
  const list = describe(fields, "", "fieldset");
  describe(list, "选择地点", "legend");
  const choices = places.filter(p => p.kind !== "wishlist").map(place => ({
    id: place.place_id,
    box: checkbox(list, place.name),
  }));
  const names = checkbox(fields, "保留世界、地点、房间和家具的名称");
  const assets = [];
  if (zipped) {
    if (world.vector_map?.backdrop_cache_key) assets.push({ key: "world", box: checkbox(fields, "附上世界底图") });
    for (const space of spaces) {
      if (!space.backdrop_cache_key) continue;
      const place = choices.find(item => item.id === space.place_id);
      if (!place) continue;
      const box = checkbox(fields, "附上「" + space.name + "」的室内底图");
      assets.push({ key: "indoor:" + space.space_id, box, place });
    }
  }
  const help = describe(fields, "", "details");
  describe(help, "文件里有什么？", "summary");
  describe(help, "包含选中的地点、相连路线和室内布局，不含真实坐标、行程、照片和回忆。" +
    (zipped ? "压缩包只附带你明确选中的底图。" : "世界文件不含底图。"));
  const reset = () => {
    for (const asset of assets) {
      asset.box.disabled = Boolean(asset.place && !asset.place.box.checked);
      if (asset.box.disabled) asset.box.checked = false;
    }
    preview.replaceChildren();
    const count = choices.filter(item => item.box.checked).length;
    status.textContent = count ? "已选 " + count + " 个地点" : "请至少选择一个地点。";
    next("预览模板", count && load);
  };
  async function load(live) {
    const selected = choices.filter(item => item.box.checked).map(item => item.id);
    const images = assets.filter(item => item.box.checked).map(item => item.key);
    if ([...selected, ...images].some(id => !id || id.includes(","))) {
      throw new Error("有地点或底图编号无法识别，请重新选择。");
    }
    const params = { ...target, place_ids: selected.join(",") };
    if (names.checked) params.include_names = 1;
    if (images.length) params.assets = images.join(",");
    const response = zipped
      ? await apiClient.exportWorldpack({ ...params, format: "preview" })
      : await apiClient.exportWorldJson(params);
    if (!live()) return;
    const doc = response?.worldpack;
    if (doc?.world_id !== "shared_world" || doc.places?.length !== selected.length ||
        !Array.isArray(doc.indoor_spaces) || !Array.isArray(doc.transit_edges) ||
        (zipped && (!response.preview_hash || !Array.isArray(response.assets)))) {
      throw new Error("无法确认模板的分享范围，请重新预览。");
    }
    preview.replaceChildren();
    describe(preview, "将分享「" + doc.name + "」", "strong");
    describe(preview, doc.places.map(p => p.name).join("、"));
    describe(preview, doc.transit_edges.length + " 条路线 · " + doc.indoor_spaces.length +
      " 处室内空间 · " + (response.assets?.length || 0) + " 张底图");
    if (names.checked || images.length) describe(preview, "请检查自定义名称和底图中是否有私人信息。");
    const details = describe(preview, "", "details");
    describe(details, "查看全部内容", "summary");
    details.ontoggle = () => {
      if (details.open && !details.querySelector("pre")) describe(details, JSON.stringify(doc, null, 2), "pre");
    };
    preview.tabIndex = -1;
    preview.focus();
    next("下载模板", async current => {
      if (zipped) {
        let archive;
        try {
          archive = await apiClient.exportWorldpack({ ...params, preview_hash: response.preview_hash });
        } catch (error) {
          if (current()) {
            reset();
            status.textContent = error.message || "下载未完成，请重新预览。";
          }
          return;
        }
        if (!current()) return;
        if (!archive?.base64 || archive.preview_hash !== response.preview_hash) {
          reset();
          status.textContent = "内容已变化，请重新预览。";
          return;
        }
        downloadBase64File(archive.base64, "shared.worldpack.zip");
      } else downloadJson(doc);
      dialog.close();
      app.ui.toast("已请求下载，请查看浏览器。", "info", 1600);
    }, "正在准备下载…", true);
  }
  fields.addEventListener("change", reset);
  reset();
}

function previewImport(app, review, target, zipped, file) {
  const { preview, dialog, fields, next, status } = review;
  const send = payload => zipped ? apiClient.importWorldpack(payload) : apiClient.importWorldJson(payload);
  describe(fields, file.name);
  describe(fields, "导入会保留原世界，先创建回档点，再进入新副本。请只导入可信来源的文件。");
  async function load(live) {
    const content = zipped ? { base64: arrayBufferToBase64(await file.arrayBuffer()) } : { json_text: await file.text() };
    if (!live()) return;
    const data = await send({ ...content, ...target, expected_world_id: target.world_id, preview: true });
    if (!live()) return;
    if (data?.preview !== true || data.mode !== "copy" || !data.preview_hash) {
      throw new Error("服务未确认预览，请检查当前世界后重试。");
    }
    const payload = { ...content, ...target, expected_world_id: target.world_id, preview_hash: data.preview_hash, request_id: requestId() };
    describe(preview, "将进入「" + data.name + "」", "strong");
    describe(preview, data.imported_places + " 个地点 · " + data.imported_routes + " 条路线 · " +
      data.imported_indoor + " 处室内空间 · " + data.imported_assets + " 个附件 · " + data.imported_samples + " 条示例记录");
    next("导入并进入", async current => {
      let result;
      try {
        result = await send(payload);
      } catch (error) {
        throw new Error((error.message || "导入结果未确认") + "。再次确认将核对同一笔导入。");
      }
      if (!current()) return;
      if (!result?.world?.world_id || result.world.role_id !== target.role_id) {
        throw new Error("尚未确认导入结果。再次确认将核对同一笔导入。");
      }
      const refresh = async () => {
        const fresh = !result.deduplicated && result.bootstrap ||
          await apiClient.bootstrap({ scope: target.scope, role_id: target.role_id });
        if (!review.active()) return;
        if (fresh?.world?.role_id !== target.role_id || !fresh.world.world_id) throw new Error("已导入，请重新载入世界。");
        dialog.close();
        store.applyBootstrap(fresh);
        store.set({ workshopOpen: false }, "world_imported");
        app.hydrateWorldBackdrops?.();
        const message = "已导入副本「" + result.world.name + "」";
        if (result.rollback_snapshot_id && app.worldStudioPage && fresh.world.world_id === result.world.world_id) {
          app.worldStudioPage.showRollbackToast(message, result.rollback_snapshot_id);
        } else app.ui.toast(message);
      };
      next("重新载入", refresh, "正在载入…");
      status.textContent = "已导入，正在载入当前世界…";
      try {
        await refresh();
      } catch {
        status.textContent = "副本已创建，载入失败。请重新载入，无需再次导入。";
      }
    }, "正在创建副本，关闭窗口不会中断导入…", true);
  }
  next("重试预览", load);
  review.run(load);
}

/**
 * AI 对话建世界提交流程（R02-17）：
 * - 防重入去重；优先使用创建回执自带的 `bootstrap` 资料；
 * - 若世界已创建但二次 bootstrap 失败，暂存 `pending` 世界 ID，再次提交仅重试读取，绝不重复建世界；
 * - 若用户选择了真实城市模式但服务端未匹配到城市，保留弹窗并提示纠正或显式确认后再切手绘。
 */
export async function submitAiWorldBuilder(app, deps = {}) {
  const api = deps.apiClient || apiClient;
  const st = deps.store || store;
  const doc = deps.document || (typeof document !== "undefined" ? document : null);
  const btn = deps.buttonEl || doc?.getElementById?.("btn-submit-ai-builder") || null;
  const promptEl = deps.promptEl || doc?.getElementById?.("ai-builder-prompt") || null;
  const modeEl = deps.modeEl || doc?.getElementById?.("ai-builder-mode") || null;
  const themeEl = deps.themeEl || doc?.getElementById?.("ai-builder-theme") || null;

  const prompt = String(deps.prompt ?? promptEl?.value ?? "").trim();
  const mode = String(deps.mode ?? modeEl?.value ?? "custom").trim() || "custom";
  const theme_id = String(deps.theme_id ?? themeEl?.value ?? "").trim();
  if (!prompt) return { ok: false, reason: "empty" };

  if (!app._aiBuilderState) app._aiBuilderState = { busy: false, pending: null };
  const ctrl = app._aiBuilderState;
  if (ctrl.busy) return { ok: false, reason: "busy" };

  const role_id = st.state?.world?.role_id;
  const scope = st.state?.scope;
  const reqKey = `${role_id || ""}|${scope || ""}|${mode}|${theme_id}|${prompt}`;
  if (ctrl.pending && ctrl.pending.key !== reqKey) ctrl.pending = null;

  const setBtn = (disabled, text) => {
    if (!btn) return;
    btn.disabled = disabled;
    if (text !== undefined) btn.textContent = text;
  };
  const finishBootstrap = (fresh, summary, worldName) => {
    st.applyBootstrap?.(fresh);
    ctrl.pending = null;
    app?.ui?.closeModal?.("modal-ai-builder");
    app?.ui?.toast?.(summary || `新世界「${worldName || fresh?.world?.name || ""}」已就绪！`);
    setBtn(false, "生成并进入世界");
    return { ok: true, world_id: fresh?.world?.world_id || null };
  };

  ctrl.busy = true;
  const isRetryLoad = Boolean(ctrl.pending && ctrl.pending.world_id);
  setBtn(true, isRetryLoad ? "正在重新载入新世界…" : "正在构建世界…");
  try {
    if (isRetryLoad) {
      const p = ctrl.pending;
      const fresh = await api.bootstrap({ world_id: p.world_id, role_id: p.role_id, scope: p.scope });
      return finishBootstrap(fresh, p.summary, p.world_name);
    }

    const res = await api.buildWorldFromPrompt({
      prompt,
      mode,
      theme_id,
      role_id,
      confirm_custom_fallback: Boolean(deps.confirmCustomFallback),
    });

    if (res?.needs_confirmation || (mode === "real" && res?.city_matched === false && !res?.world?.world_id)) {
      const sugg = Array.isArray(res?.suggestions) && res.suggestions.length
        ? `（可选：${res.suggestions.slice(0, 4).map((s) => (typeof s === "string" ? s : s?.name || s?.city || "")).filter(Boolean).join(" / ")}）`
        : "";
      app?.ui?.toast?.(
        res?.message || `未识别到匹配的真实城市${sugg}，请修正地名或手动切换为手绘模式后再确认。`,
        "warn"
      );
      setBtn(false, "生成并进入世界");
      return { ok: false, reason: "city_unmatched", suggestions: res?.suggestions || [] };
    }

    if (res?.bootstrap && res.bootstrap.world?.world_id) {
      return finishBootstrap(res.bootstrap, res?.summary, res?.world?.name);
    }

    const newWorldId = res?.world?.world_id;
    if (!newWorldId) {
      throw new Error(res?.message || "创建世界未返回有效世界标识，请重试。");
    }
    ctrl.pending = {
      key: reqKey,
      world_id: newWorldId,
      role_id,
      scope,
      summary: res?.summary || "",
      world_name: res?.world?.name || "",
    };
    try {
      const fresh = await api.bootstrap({ world_id: newWorldId, role_id, scope });
      return finishBootstrap(fresh, res?.summary, res?.world?.name);
    } catch (bootErr) {
      app?.ui?.toast?.(
        `新世界「${res?.world?.name || ""}」已创建，但载入失败：${bootErr?.message || "网络异常"}。请直接重试载入，不会重复创建。`,
        "warn"
      );
      setBtn(false, "重新载入新世界");
      return { ok: false, reason: "bootstrap_failed", world_id: newWorldId };
    }
  } catch (err) {
    app?.ui?.toast?.(err?.message || "创建世界失败", "risk");
    setBtn(false, ctrl.pending ? "重新载入新世界" : "生成并进入世界");
    return { ok: false, reason: "create_failed", error: err };
  } finally {
    ctrl.busy = false;
  }
}
