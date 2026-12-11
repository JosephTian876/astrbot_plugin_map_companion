/**
 * 陪伴地图 · 通用世界工坊、7 套模板切换、一键人设生成与混合底图协调器
 * ----------------------------------------------------------------------------
 * 保持 app.js 与 ui-panels.js 精炼模块化，将以下能力集中管理：
 * - 7 套零成本通用世界模板一键切换网格
 * - 一键人设 → 专属世界自动生成（自动读取已连接陪伴插件人设或自定义描述）
 * - 世界文件（单文件配置 & 压缩包）导入与导出
 * - 室内平面图 / 手绘矢量地图 3 种底图模式切换、自传底图、Dashboard Iframe 水合
 * - 可拖拽房间/地标锚点校准持久化
 */

import { apiClient } from "./api-client.js";
import { store } from "./state-store.js";
import { arrayBufferToBase64 } from "./settings-media-controller.js";
import { renderIndoorStudioPanel } from "./indoor-studio-editor.js";
import { renderFamiliaritySelector } from "./journey-planner.js";
import { WorldStudioPage } from "./world-studio-page.js";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function downloadJsonFile(obj, filename) {
  const text = JSON.stringify(obj, null, 2);
  const blob = new Blob([text], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || "worldpack.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * 渲染「世界工坊」中的 7 套零成本通用世界模板卡片网格。
 */
export function renderTemplateSwitcherGrid(state, onApplyTemplate) {
  const host = typeof document !== "undefined" ? document.getElementById("workshop-template-grid") : null;
  if (!host) return;
  const templates = Array.isArray(state.presets) ? state.presets : [];
  const activeTid = state.world?.template_id || state.world?.world_id || "";

  if (!templates.length) {
    host.innerHTML = `<p class="mc-hint">正在载入内置世界模板…</p>`;
    return;
  }

  host.innerHTML = templates
    .map((tpl) => {
      const tid = tpl.template_id || tpl.preset_id || "";
      const isActive = tid === activeTid || tpl.world_id === state.world?.world_id;
      const modeBadge = tpl.mode === "custom" ? "手绘" : "实景";
      return `
        <button type="button" class="mc-template-card${isActive ? " is-active" : ""}" data-apply-template="${esc(tid)}">
          <div class="mc-template-card-head">
            <span class="mc-template-card-title">${esc(tpl.name || tid)}</span>
            <span class="mc-badge ${isActive ? "mc-badge-ok" : ""}">${isActive ? "当前" : modeBadge}</span>
          </div>
          <div class="mc-template-card-desc">${esc(tpl.tagline || tpl.description || "")}</div>
          <div class="mc-template-card-meta">
            <span>${Number(tpl.place_count || 0)} 处地标</span>
            <span>${Number(tpl.floor_count || 1) > 1 ? `${Number(tpl.floor_count)} 层 · ` : ""}${Number(tpl.room_count || 0)} 间房</span>
          </div>
        </button>
      `;
    })
    .join("");

  host.querySelectorAll("[data-apply-template]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tid = btn.getAttribute("data-apply-template");
      if (tid) onApplyTemplate?.(tid);
    });
  });

  // 更新一键人设生成卡片中的连接提示
  const personaHint = document.getElementById("persona-gen-connected-hint");
  if (personaHint) {
    const prof = state.connected_role_profile;
    if (prof?.connected && prof?.has_persona) {
      personaHint.textContent = `✅ 已自动读取伙伴「${prof.role_name}」的人设档案；留空可直接一键生成，或在下方补充偏好！`;
    } else if (prof?.connected) {
      personaHint.textContent = `🔗 已连接伙伴「${prof.role_name}」；输入几句居住环境或世界观描述即可一键生成专属世界。`;
    } else {
      personaHint.textContent = "输入伙伴的性格、居住城市或理想世界描述，自动生成专属地标、室内户型与路线（生成后永久保存在本机，后续零消耗）。";
    }
  }
}

/**
 * 渲染 v2.2 世界工坊内的「世界熟知度」与「多楼层/地板材质/智能软装」工坊面板。
 */
export function renderV22StudioWidgets(state, app) {
  if (typeof document === "undefined") return;
  const famHost = document.getElementById("workshop-familiarity-host");
  if (famHost) {
    renderFamiliaritySelector(famHost, state, (mode, opts) => {
      app.changeWorldFamiliarity?.(mode, opts);
    });
  }
  const indoorHost = document.getElementById("workshop-indoor-studio-host");
  if (indoorHost) {
    renderIndoorStudioPanel(indoorHost, state, {
      onSelectStudioRoom: (roomId, floorId) => {
        store.set(
          { inspectedRoomId: roomId, activeIndoorFloorId: floorId || store.state.activeIndoorFloorId },
          "studio_room_select"
        );
      },
      onIndoorMutation: (payload) => app.mutateIndoorSpace?.(payload),
    });
  }
}

/**
 * 同步手绘矢量地图顶部 3 种底图模式切换栏与微调按钮状态。
 */
export function syncVectorBackdropBar(state) {
  if (typeof document === "undefined") return;
  const vecMap = state.world?.vector_map || {};
  const mode = ["vector", "ai_art", "custom_image"].includes(vecMap.backdrop_mode)
    ? vecMap.backdrop_mode
    : "vector";
  document.querySelectorAll("[data-vector-backdrop-mode]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.getAttribute("data-vector-backdrop-mode") === mode);
  });
  const calBtn = document.getElementById("btn-vector-calibrate");
  if (calBtn) {
    calBtn.classList.toggle("mc-btn-primary", Boolean(state.vectorCalibrateMode));
    calBtn.textContent = state.vectorCalibrateMode ? "✅ 完成地标微调" : "📍 微调地标位置";
  }
  const editBtn = document.getElementById("btn-vector-edit-world");
  if (editBtn) {
    editBtn.classList.toggle("mc-btn-primary", Boolean(state.virtualWorldEditorOpen));
    editBtn.textContent = state.virtualWorldEditorOpen ? "✏️ 正在编辑世界地图" : "✏️ 编辑世界地图";
  }
}

/**
 * 在 AstrBot Dashboard 沙箱 iframe 中，通过桥接 API 将室内与矢量底图水合为 Data URL。
 */
export async function hydrateWorldBackdrops(app, { commit = true } = {}) {
  const space = store.getActiveIndoorSpace();
  const vecMap = store.state.world?.vector_map || {};
  const patch = {};

  if (space && space.backdrop_mode && space.backdrop_mode !== "vector") {
    if (!apiClient.isDashboardHost && space.backdrop_image_url) {
      patch.resolvedIndoorBackdropSrc = space.backdrop_image_url;
    } else if (space.backdrop_cache_key) {
      try {
        const res = await apiClient.getWorldArtData(space.backdrop_cache_key);
        if (res?.data_url) patch.resolvedIndoorBackdropSrc = res.data_url;
      } catch (_) {
        /* 保持矢量兜底 */
      }
    }
  } else {
    patch.resolvedIndoorBackdropSrc = "";
  }

  if (vecMap.backdrop_mode && vecMap.backdrop_mode !== "vector") {
    if (!apiClient.isDashboardHost && (vecMap.backdrop_image_url || store.state.world_map_image_url)) {
      patch.resolvedVectorBackdropSrc = vecMap.backdrop_image_url || store.state.world_map_image_url;
    } else if (vecMap.backdrop_cache_key) {
      try {
        const res = await apiClient.getWorldArtData(vecMap.backdrop_cache_key);
        if (res?.data_url) patch.resolvedVectorBackdropSrc = res.data_url;
      } catch (_) {
        try {
          const fallback = await apiClient.getWorldMapImageData({ world_id: store.state.world?.world_id });
          if (fallback?.data_url) patch.resolvedVectorBackdropSrc = fallback.data_url;
        } catch (__) {
          /* 保持矢量兜底 */
        }
      }
    }
  } else {
    patch.resolvedVectorBackdropSrc = "";
  }

  if (commit && Object.keys(patch).length) {
    store.set(patch, "backdrop_hydrated");
  }
  return patch;
}

export function bindWorldStudioEvents(app) {
  const { ui } = app;
  app.worldStudioPage = new WorldStudioPage(app);
  app.worldStudioPage.bind();

  // 0. 一键回档恢复任意世界快照（自动先拍安全备份再完整恢复世界/房间/位置/主题）
  app.restoreWorldSnapshot = async (snapshotId) => {
    if (!snapshotId) return;
    try {
      const res = await apiClient.restoreWorldSnapshot(snapshotId, { role_id: store.state.world?.role_id });
      if (res?.bootstrap) {
        store.applyBootstrap(res.bootstrap);
      } else {
        const fresh = await apiClient.bootstrap({ scope: store.state.scope });
        store.applyBootstrap(fresh);
      }
      await Promise.all([app._hydrateSceneArt(true), hydrateWorldBackdrops(app)]);
      ui.toast(`已一键回档至「${res?.world?.name || snapshotId}」`);
    } catch (err) {
      ui.toast(err.message || "回档失败", "risk");
    }
  };

  // 1. 安全应用 7 套模板（先经沙盒只读预览与影响确认弹窗，自动拍回档点，支持 3 模式）
  app.applyWorldTemplate = async (templateId, opts = {}) => {
    try {
      const mode = opts.mode || "new_profile";
      const res = await apiClient.applyWorldTemplate({
        template_id: templateId,
        role_id: store.state.world?.role_id,
        mode,
        sync_theme: opts.sync_theme ?? mode === "switch_world",
        ...(opts.profile_name ? { profile_name: opts.profile_name } : {}),
        ...(opts.move_character !== undefined ? { move_character: Boolean(opts.move_character) } : {}),
        ...(opts.target_place_id ? { target_place_id: opts.target_place_id } : {}),
        ...(opts.keep_character_location !== undefined ? { keep_character_location: Boolean(opts.keep_character_location) } : {}),
      });
      if (res?.bootstrap) {
        store.applyBootstrap(res.bootstrap);
      } else {
        const fresh = await apiClient.bootstrap({ scope: store.state.scope });
        store.applyBootstrap(fresh);
      }
      await Promise.all([app._hydrateSceneArt(true), hydrateWorldBackdrops(app)]);
      const msg =
        mode === "indoor_only"
          ? `已将模板室内户型套用到当前建筑（世界与城市未受影响）`
          : mode === "new_profile" && !res?.character_moved
            ? `已新建独立方案存档「${res?.profile_world?.name || templateId}」（可在「我的方案存档」随时一键切换）`
            : `已安全应用世界方案「${res?.world?.name || templateId}」`;
      if (mode !== "new_profile" || res?.character_moved) {
        store.set({ workshopOpen: false, indoorCalibrateMode: false, vectorCalibrateMode: false }, "template_applied");
      }
      app.worldStudioPage.showRollbackToast(msg, res?.rollback_snapshot_id);
    } catch (err) {
      ui.toast(err.message || "应用世界模板失败", "risk");
    }
  };

  // 2. 一键人设 → 专属世界生成
  document.getElementById("persona-world-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("btn-generate-from-persona");
    const textarea = document.getElementById("persona-world-input");
    const personaText = textarea?.value?.trim() || "";
    const mode = document.getElementById("persona-world-mode")?.value || "";
    if (btn) {
      btn.disabled = true;
      btn.textContent = "✨ 正在构筑专属世界…";
    }
    try {
      const res = await apiClient.generateWorldFromPersona({
        persona_text: personaText,
        mode: mode || undefined,
        role_id: store.state.world?.role_id,
      });
      if (res?.bootstrap) {
        store.applyBootstrap(res.bootstrap);
      } else {
        const fresh = await apiClient.bootstrap({ world_id: res?.world?.world_id, scope: store.state.scope });
        store.applyBootstrap(fresh);
      }
      await Promise.all([app._hydrateSceneArt(true), hydrateWorldBackdrops(app)]);
      store.set({ workshopOpen: false }, "persona_world_generated");
      app.worldStudioPage?.showRollbackToast(
        res?.summary || `已为你生成专属世界「${res?.world?.name || ""}」！`,
        res?.rollback_snapshot_id
      );
    } catch (err) {
      ui.toast(err.message || "生成专属世界失败", "risk");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "✨ 一键生成专属世界";
      }
    }
  });

  // 3. 世界单文件导出与导入 (.json)
  document.getElementById("btn-export-world-json")?.addEventListener("click", async () => {
    try {
      const res = await apiClient.exportWorldJson({ world_id: store.state.world?.world_id });
      if (res?.worldpack) {
        downloadJsonFile(res.worldpack, res.filename || "worldpack.json");
        ui.toast(`已导出世界文件 ${res.filename || ""}`);
      }
    } catch (err) {
      ui.toast(err.message || "导出世界文件失败", "risk");
    }
  });

  document.getElementById("input-import-world-json")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 4 * 1024 * 1024) {
      ui.toast("世界文件超过 4 MB 大小上限。", "risk");
      return;
    }
    try {
      const text = await file.text();
      const res = await apiClient.importWorldJson({
        json_text: text,
        role_id: store.state.world?.role_id,
      });
      if (res?.bootstrap) {
        store.applyBootstrap(res.bootstrap);
      } else {
        const fresh = await apiClient.bootstrap({ world_id: res?.world?.world_id, scope: store.state.scope });
        store.applyBootstrap(fresh);
      }
      await hydrateWorldBackdrops(app);
      store.set({ workshopOpen: false }, "world_json_imported");
      app.worldStudioPage?.showRollbackToast(`已导入世界「${res?.world?.name || file.name}」`, res?.rollback_snapshot_id);
    } catch (err) {
      ui.toast(err.message || "导入世界文件失败", "risk");
    }
  });

  // 4. 底图模式切换 / 自传底图 / 锚点校准（室内 & 矢量图统一处理）
  app.changeBackdropMode = async (target, mode, space = null) => {
    try {
      const res = await apiClient.setWorldBackdropMode({
        target,
        backdrop_mode: mode,
        space_id: target === "indoor" ? space?.space_id || store.getActiveIndoorSpace()?.space_id : undefined,
        world_id: store.state.world?.world_id,
      });
      store.applyLivePatch(res, "backdrop_mode");
      await hydrateWorldBackdrops(app);
      const labelMap = { vector: "矢量建筑手绘", ai_art: "AI 精绘底图", custom_image: "自传底图" };
      ui.toast(`已切换底图模式：${labelMap[mode] || mode}`);
    } catch (err) {
      ui.toast(err.message || "切换底图模式失败", "risk");
    }
  };

  app.uploadBackdropFile = async (target, file, space = null) => {
    if (!file) return;
    if (file.size > 8 * 1024 * 1024) {
      ui.toast("底图图片超过 8 MB 上限，请压缩后再上传。", "risk");
      return;
    }
    try {
      const buf = await file.arrayBuffer();
      const base64 = arrayBufferToBase64(buf);
      const res = await apiClient.uploadWorldBackdrop({
        target,
        base64,
        filename: file.name,
        space_id: target === "indoor" ? space?.space_id || store.getActiveIndoorSpace()?.space_id : undefined,
        world_id: store.state.world?.world_id,
      });
      const patch = {};
      if (res?.indoor_spaces) patch.indoor_spaces = res.indoor_spaces;
      if (res?.world) patch.world = res.world;
      const src = res?.data_url || res?.image_url || "";
      if (target === "indoor") patch.resolvedIndoorBackdropSrc = src;
      else patch.resolvedVectorBackdropSrc = src;
      store.set(patch, "backdrop_uploaded");
      ui.toast(res?.message || "自定义底图已上传生效！");
    } catch (err) {
      ui.toast(err.message || "上传自定义底图失败", "risk");
    }
  };

  app.toggleAnchorCalibrate = (target, forced = null) => {
    if (target === "indoor") {
      const next = forced === null ? !store.state.indoorCalibrateMode : Boolean(forced);
      store.set({ indoorCalibrateMode: next }, "toggle_indoor_calibrate");
      if (next) ui.toast("已进入房间锚点微调：拖动圆点对齐底图，调完点「保存修改」一次落盘");
    } else {
      const next = forced === null ? !store.state.vectorCalibrateMode : Boolean(forced);
      store.set(
        { vectorCalibrateMode: next, workshopEditMode: false, connectingFromPlaceId: null },
        "toggle_vector_calibrate"
      );
      if (next) ui.toast("已进入地标锚点微调：拖动地标对齐底图，松手自动保存");
    }
  };

  app.saveIndoorRoomAnchors = async (space, anchors) => {
    try {
      const res = await apiClient.updateWorldAnchors({
        target: "indoor",
        space_id: space?.space_id,
        world_id: store.state.world?.world_id,
        anchors,
      });
      if (res?.indoor_spaces) {
        store.set({ indoor_spaces: res.indoor_spaces }, "anchors_saved");
      }
      ui.toast("已保存房间锚点新位置");
    } catch (err) {
      ui.toast(err.message || "保存房间锚点失败", "risk");
    }
  };

  app.saveVectorPlaceAnchor = async (place, nx, ny) => {
    try {
      const res = await apiClient.updateWorldAnchors({
        target: "vector",
        world_id: store.state.world?.world_id,
        anchors: [{ id: place.place_id, x: Number(nx.toFixed(4)), y: Number(ny.toFixed(4)) }],
      });
      const patch = {};
      if (res?.places) patch.places = res.places;
      if (res?.world) patch.world = res.world;
      if (Object.keys(patch).length) store.set(patch, "anchors_saved");
      ui.toast(`已校准「${place.name}」地标位置`);
    } catch (err) {
      ui.toast(err.message || "保存地标锚点失败", "risk");
    }
  };

  // 5. 手绘矢量地图 3 模式工具栏事件绑定
  document.querySelectorAll("[data-vector-backdrop-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-vector-backdrop-mode");
      const vecMap = store.state.world?.vector_map || {};
      if (mode === "custom_image" && !vecMap.custom_backdrop_url) {
        document.getElementById("input-vector-backdrop-file")?.click();
        return;
      }
      if (mode === "ai_art" && !vecMap.ai_backdrop_url) {
        app.artStudio?.open("vector", null, { tab: "generate" });
        return;
      }
      app.changeBackdropMode("vector", mode);
    });
  });

  document.getElementById("btn-vector-open-art-studio")?.addEventListener("click", () => {
    app.artStudio?.open("vector", null, { tab: "generate" });
  });

  document.getElementById("btn-vector-calibrate")?.addEventListener("click", () => {
    app.toggleAnchorCalibrate("vector");
  });

  // v2.3 虚拟世界地图精确编辑器 + AI 识图自动标注（草稿预览 → 显式保存）
  app.toggleVirtualWorldEditor = (forced = null) => {
    const next = forced === null ? !app.customCanvas.editor.isOpen : Boolean(forced);
    if (next) {
      app.customCanvas.editor.enter(store.state);
      store.set(
        {
          activeView: "map",
          mapSubView: "custom",
          virtualWorldEditorOpen: true,
          vectorCalibrateMode: false,
          workshopEditMode: false,
          connectingFromPlaceId: null,
        },
        "vw_editor_open"
      );
      ui.toast("已开启世界地图编辑模式：可新增/拖拽地标、连接路线，改完点「保存世界修改」");
    } else {
      app.customCanvas.editor.exit();
      store.set({ virtualWorldEditorOpen: false }, "vw_editor_close");
    }
    app.customCanvas.render(store.state);
  };

  app.visionAnalyzeWorldMap = async () => {
    const btn = document.getElementById("btn-vector-vision-analyze");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "✨ 正在 AI 识图…";
    }
    try {
      const res = await apiClient.visionAnalyzeWorldMap({
        world_id: store.state.world?.world_id,
        role_id: store.state.world?.role_id,
      });
      const visionPlaces = res?.draft?.places || res?.places || res?.nodes || [];
      if (res?.ok && Array.isArray(visionPlaces) && visionPlaces.length) {
        app.customCanvas.editor.enter(store.state);
        app.customCanvas.editor.loadVisionProposal(store.state, res);
        store.set(
          {
            activeView: "map",
            mapSubView: "custom",
            virtualWorldEditorOpen: true,
            vectorCalibrateMode: false,
            workshopEditMode: false,
          },
          "vw_vision_draft"
        );
        app.customCanvas.render(store.state);
        ui.toast(res.message || `AI 识图完成：识别到 ${visionPlaces.length} 处地标！请确认微调后点击「保存世界修改」`, "info", 4800);
      } else {
        ui.toast(
          res?.message || "未检测到支持图像识别的多模态模型，请点「✏️ 编辑世界地图」手动标点。",
          "warn",
          4800
        );
      }
    } catch (err) {
      ui.toast(err.message || "AI 识图暂不可用，请使用「✏️ 编辑世界地图」手动标点。", "warn", 4600);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "✨ AI 识图自动标注";
      }
    }
  };

  app.saveVirtualWorldDraft = async () => {
    const payload = app.customCanvas.editor.buildSavePayload(
      store.state.world?.world_id,
      store.state.world?.role_id
    );
    try {
      const res = await apiClient.saveWorldEditorDraft(payload);
      app.customCanvas.editor.exit();
      store.applyLivePatch(res, "vw_editor_saved");
      store.set({ virtualWorldEditorOpen: false }, "vw_editor_saved_flag");
      app.customCanvas.render(store.state);
      ui.toast(res?.message || "已保存世界地图修改");
    } catch (err) {
      ui.toast(err.message || "保存世界地图修改失败", "risk");
    }
  };

  document.getElementById("btn-vector-edit-world")?.addEventListener("click", () => {
    app.toggleVirtualWorldEditor();
  });

  document.getElementById("btn-vector-vision-analyze")?.addEventListener("click", () => {
    app.visionAnalyzeWorldMap();
  });

  document.getElementById("input-vector-backdrop-file")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) app.uploadBackdropFile("vector", file);
  });

  // 6. v2.3 室内草稿一次性保存（家具拖拽 / 旋转 / 增删 / 地板 / 房间锚点统一显式落盘）
  app.saveIndoorDraft = async (payload) => {
    try {
      const res = await apiClient.updateIndoorSpace({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        scope: store.state.scope,
        ...payload,
      });
      const updatedSpaces = Array.isArray(res?.indoor_spaces) ? res.indoor_spaces : store.state.indoor_spaces;
      const savedSpace = (updatedSpaces || []).find((s) => s.space_id === payload.space_id) || null;
      app.indoorRenderer?.markDraftSaved?.(savedSpace);
      store.applyLivePatch(res, "indoor_draft_saved");
      if (store.state.indoorCalibrateMode) {
        store.set({ indoorCalibrateMode: false }, "indoor_calibrate_saved");
      }
      ui.toast("已保存室内空间修改");
    } catch (err) {
      ui.toast(err.message || "保存室内空间修改失败", "risk");
    }
  };

  app.aiRemodelIndoor = async (instruction, spaceId) => {
    try {
      const res = await apiClient.aiRemodelIndoor({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        space_id: spaceId,
        instruction,
      });
      if (res?.ok && res?.draft_space) {
        ui.toast(res.summary || "已生成 AI 改造预览，满意请点击「保存修改」", "info", 4200);
        return res;
      }
      throw new Error(res?.message || "未能生成有效改造方案");
    } catch (err) {
      ui.toast(err.message || "AI 辅助改造暂不可用，可直接在「房型改造」手动调整", "warn", 4200);
      return null;
    }
  };

  // 6. v2.2 室内工坊（多楼层、移动基地、地板材质、推荐家具与贴墙整理）
  app.mutateIndoorSpace = async (payload) => {
    try {
      const res = await apiClient.updateIndoorSpace({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        scope: store.state.scope,
        ...payload,
      });
      store.applyLivePatch(res, "indoor_updated");
      if (payload.action === "add_floor" && payload.floor_id) {
        store.set({ activeIndoorFloorId: String(payload.floor_id).toUpperCase() }, "indoor_floor");
        ui.toast(`已扩建楼层「${payload.label || payload.floor_id}」`);
      } else if (payload.action === "move_room_floor" && payload.target_floor_id) {
        store.set({ activeIndoorFloorId: String(payload.target_floor_id).toUpperCase() }, "indoor_floor");
        ui.toast("已将房间移动至目标楼层");
      } else if (payload.action === "set_room_flooring") {
        ui.toast("已更新房间地板材质");
      } else if (payload.action === "set_mobile_base") {
        ui.toast(payload.is_mobile_base ? `已启用移动基地：${payload.mobile_base_label || "随行居所"}` : "已恢复为固定居所");
      } else if (payload.action === "update_room_furniture") {
        ui.toast("软装家具布局已保存");
      }
    } catch (err) {
      ui.toast(err.message || "更新室内空间失败", "risk");
    }
  };

  // 7. v2.2 世界熟知度与防剧透迷雾切换
  app.changeWorldFamiliarity = async (mode, { resetFog = false } = {}) => {
    try {
      const res = await apiClient.updateWorldFamiliarity({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        world_familiarity: mode,
        reset_fog: Boolean(resetFog),
        scope: store.state.scope,
      });
      store.applyLivePatch(res, "familiarity_updated");
      const labels = {
        all_known: "全部熟知（全图明朗）",
        mostly_known: "大致熟知 · 默认",
        fog_explore: resetFog ? "未知探索（已重置未访迷雾）" : "未知探索（防剧透迷雾已开启）",
      };
      ui.toast(`已切换世界熟知度：${labels[mode] || mode}`);
    } catch (err) {
      ui.toast(err.message || "切换世界熟知度失败", "risk");
    }
  };

  // 8. v2.2 预约下一站 & 到站续程提醒响应
  app.queueNextStop = async (placeId, { clear = false } = {}) => {
    try {
      const res = await apiClient.queueNextStop({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        place_id: clear ? "" : placeId,
        clear: Boolean(clear),
        scope: store.state.scope,
      });
      store.applyLivePatch(res, "queue_next_stop");
      if (clear || !placeId) {
        ui.toast("已取消下一站预约");
      } else {
        const name = res?.queued_place?.name || store.getPlaceById(placeId)?.name || placeId;
        ui.toast(`已预约下一站「${name}」，到站后自动提醒续程`);
      }
    } catch (err) {
      ui.toast(err.message || "预约下一站失败", "risk");
    }
  };

  app.respondArrivalPrompt = async (action, nextPlaceId = "") => {
    try {
      const res = await apiClient.respondArrivalPrompt({
        role_id: store.state.world?.role_id,
        world_id: store.state.world?.world_id,
        action,
        next_place_id: nextPlaceId,
        scope: store.state.scope,
      });
      store.applyLivePatch(res, "arrival_prompt");
      if (action === "continue") {
        const name = store.getPlaceById(nextPlaceId)?.name || "下一站";
        ui.toast(`已继续启程前往「${name}」`);
      } else {
        ui.toast("已暂留当前地点");
      }
    } catch (err) {
      ui.toast(err.message || "续程操作失败", "risk");
    }
  };

  document.getElementById("btn-calibrate-world-places")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-calibrate-world-places");
    if (btn) btn.disabled = true;
    try {
      const res = await apiClient.calibratePlaces({ role_id: store.state.world?.role_id, world_id: store.state.world?.world_id });
      store.set(
        {
          ...(res?.world ? { world: res.world } : {}),
          ...(Array.isArray(res?.places) ? { places: res.places } : {}),
          ...(Array.isArray(res?.edges) ? { edges: res.edges } : {}),
          ...(res?.presence ? { presence: res.presence } : {}),
          ...(res?.scene_snapshot ? { scene_snapshot: res.scene_snapshot } : {}),
        },
        "places_calibrated"
      );
      const cnt = Number(res?.calibrated_count || 0);
      ui.toast(cnt > 0 ? `已通过高德校准 ${cnt} 处地标真实坐标` : "全部地标坐标已与检索结果一致");
    } catch (err) {
      ui.toast(err.message || "高德校准坐标失败", "risk");
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}
