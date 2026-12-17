import { panelFocus } from "./panel-focus.js";
/**
 * 陪伴地图 · 统一拓展包中心 (Expansion Pack Hub)
 * ----------------------------------------------------------------------------
 * - 统一管理可选扩展包（物理隔离于 <data_dir>/packs/<pack_id>/）：
 *   1. pack_offline_geo_hd_v1 (离线高清地球地形与城市 3D 建筑包 · 桥接 offline_packs)
 *   2. pack_offline_geocoder_routing_v1 (离线全球路网与双语地名搜索包)
 * - 支持 HTTP Range 断点续传（暂停/继续/取消）、三层国内友好下载源、100% 离线拖入 .zip 导入、
 *   一键安全卸载（零触碰 world.sqlite3），以及机读开源许可/署名清单展示。
 * - 严格零直接浏览器存储读写、零外部 CDN。
 */

import { apiClient } from "./api-client.js";

function escHtml(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatBytesCompact(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function arrayBufferToBase64(buf) {
  const bytes = new Uint8Array(buf);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export async function buildManualImportPayload(packId, file) {
  const buf = await file.arrayBuffer();
  return {
    pack_id: packId,
    filename: file.name || `${packId}.zip`,
    base64: arrayBufferToBase64(buf),
  };
}

const PENDING_STATES = new Set(["queued", "downloading", "verifying", "pausing", "cancelling"]);
const TRANSITION_LABEL = { queued: "排队中", verifying: "校验中", pausing: "正在暂停", cancelling: "正在取消" };

export class ExpansionHubPage {
  constructor(app = null, { client = apiClient } = {}) {
    this.app = app;
    this.client = client;
    this.root = null;
    this.state = {
      loading: true,
      busyPackId: "",
      message: "",
      error: false,
      catalog: null,
      openNoticesPackId: "",
    };
    this._pollTimer = null;
    this._epoch = 0;
    this._boundClick = null;
    this._boundChange = null;
    this._boundDragOver = null;
    this._boundDragLeave = null;
    this._boundDrop = null;
  }

  mount(container) {
    this.unmount();
    this.root = container;
    if (!this.root) return;
    this._boundClick = (ev) => this._handleClick(ev);
    this._boundChange = (ev) => this._handleChange(ev);
    this._boundDragOver = (ev) => this._handleDragOver(ev);
    this._boundDragLeave = (ev) => this._handleDragLeave(ev);
    this._boundDrop = (ev) => this._handleDrop(ev);

    this.root.addEventListener("click", this._boundClick);
    this.root.addEventListener("change", this._boundChange);
    this.root.addEventListener("dragover", this._boundDragOver);
    this.root.addEventListener("dragleave", this._boundDragLeave);
    this.root.addEventListener("drop", this._boundDrop);
    this.render();
    this.refresh();
  }

  unmount() {
    this._epoch++;
    this._stopPolling();
    this._read = null;
    this._failures = 0;
    this.state.busyPackId = "";
    this.state.message = "";
    if (this.root && this._boundClick) {
      this.root.removeEventListener("click", this._boundClick);
      this.root.removeEventListener("change", this._boundChange);
      this.root.removeEventListener("dragover", this._boundDragOver);
      this.root.removeEventListener("dragleave", this._boundDragLeave);
      this.root.removeEventListener("drop", this._boundDrop);
    }
    this.root = null;
  }

  _stopPolling() {
    if (this._pollTimer) {
      clearTimeout(this._pollTimer);
      this._pollTimer = null;
    }
  }

  _syncPolling() {
    this._stopPolling();
    if (!this.root || this._read || this.state.busyPackId) return;
    const active = this.state.catalog?.packs?.some(pack => PENDING_STATES.has(pack.job?.state) || pack.job?.pending);
    if (!active && !this._pending) return;
    const ms = Math.min(20000, 1400 * 2 ** this._failures);
    this._pollTimer = setTimeout(() => {
      this._pollTimer = null;
      if (globalThis.document?.hidden) this._syncPolling();
      else this.refresh({ silent: true });
    }, ms);
    this._pollTimer.unref?.();
  }

  refresh({ silent = false } = {}) {
    if (!this.root) return Promise.resolve();
    if (this._read) return this._read;
    const epoch = this._epoch;
    this._stopPolling();
    if (!silent) {
      this.state.loading = !this.state.catalog;
      this.render();
    }
    this._read = Promise.resolve().then(() => {
      if (epoch === this._epoch) return this.client.get("packs");
    }).then(data => {
      if (epoch !== this._epoch) return;
      if (!Array.isArray(data?.packs)) throw new Error("拓展包目录不完整，请重试。");
      this._failures = 0;
      this.state.catalog = data;
      if (this.state.error) this.state.message = "";
      this.state.error = false;
      const pending = this._pending;
      if (pending) {
        const job = data.packs.find(pack => pack.pack_id === pending.packId)?.job;
        if (!job?.pending && !PENDING_STATES.has(job?.state)) {
          this._pending = null;
          this.state.message = { paused: "下载已暂停", cancelled: "下载已取消", canceled: "下载已取消" }[job?.state] ||
            job?.error || "任务状态已更新，请查看最新目录。";
        }
      }
    }).catch(error => {
      if (epoch !== this._epoch) return;
      this._failures++;
      this.state.error = true;
      this.state.message = error?.message || "读取拓展包中心失败";
    }).finally(() => {
      if (epoch !== this._epoch) return;
      this._read = null;
      this.state.loading = false;
      this.render();
      this._syncPolling();
    });
    return this._read;
  }

  async _operate(packId, operation, file) {
    if (!this.root || this.state.busyPackId) return;
    const epoch = this._epoch;
    this._stopPolling();
    this.state.busyPackId = packId;
    this.state.message = file ? "正在校验离线文件…" : "";
    this.state.error = false;
    this.render();
    try {
      const payload = file ? await buildManualImportPayload(packId, file) : { pack_id: packId };
      if (epoch !== this._epoch) return;
      const result = await this.client.post("packs/" + operation, payload, file ? { timeoutMs: 120000 } : {});
      if (epoch !== this._epoch) return;
      if (result?.pending || PENDING_STATES.has(result?.job?.state)) {
        this._pending = { packId };
        this.state.message = "请求已收到，正在确认任务状态…";
      } else if (operation === "import" || operation === "uninstall") {
        this.state.message = operation === "import" ? "离线包已安装。" : "拓展包已卸载。";
        if (packId === "pack_offline_geo_hd_v1") {
          void this.app?.mapEngine?.refreshOfflineGeoPack?.();
        }
      }
      if (this._read) await this._read;
      if (epoch === this._epoch) await this.refresh({ silent: true });
    } catch (error) {
      if (epoch !== this._epoch) return;
      this.state.error = true;
      this.state.message = error?.message || "操作失败，请刷新目录确认。";
    } finally {
      if (epoch === this._epoch) {
        this.state.busyPackId = "";
        this.render();
        this._syncPolling();
      }
    }
  }

  startDownload(id) { return this._operate(id, "download"); }
  pauseDownload(id) { return this._operate(id, "pause"); }
  cancelDownload(id) { return this._operate(id, "cancel"); }
  uninstallPack(id) { return this._operate(id, "uninstall"); }
  importZipFile(id, file) { if (file) return this._operate(id, "import", file); }

  _handleClick(ev) {
    const btn = ev.target?.closest?.("button, [data-hub-pick]");
    if (!btn) return;
    if (btn.hasAttribute("data-hub-refresh")) {
      this.refresh();
      return;
    }
    const dlId = btn.getAttribute("data-hub-download");
    if (dlId) {
      this.startDownload(dlId);
      return;
    }
    const pauseId = btn.getAttribute("data-hub-pause");
    if (pauseId) {
      this.pauseDownload(pauseId);
      return;
    }
    const cancelId = btn.getAttribute("data-hub-cancel");
    if (cancelId) {
      this.cancelDownload(cancelId);
      return;
    }
    const uninstId = btn.getAttribute("data-hub-uninstall");
    if (uninstId) {
      this.uninstallPack(uninstId);
      return;
    }
    const pickId = btn.getAttribute("data-hub-pick");
    if (pickId) {
      this.root?.querySelector?.(`input[data-hub-file="${pickId}"]`)?.click?.();
      return;
    }
    const noticeId = btn.getAttribute("data-hub-notices");
    if (noticeId) {
      this.state.openNoticesPackId = this.state.openNoticesPackId === noticeId ? "" : noticeId;
      this.render();
      return;
    }
    if (btn.hasAttribute("data-hub-open-offline-geo")) {
      const modal = this.root?.closest(".mc-modal-backdrop");
      if (modal?.id) this.app?.ui?.closeModal?.(modal.id);
      this.app?.ensureGlobalSearch?.().then(search => {
        search.jumpToSettingField("settings-offline-packs-section", { expandOfflinePanel: true, focusId: "btn-toggle-offline-panel" });
      });
    }
  }

  _handleChange(ev) {
    const input = ev.target;
    const packId = input?.getAttribute?.("data-hub-file");
    if (!packId) return;
    const file = input.files?.[0];
    if (file) this.importZipFile(packId, file);
    input.value = "";
  }

  _handleDragOver(ev) {
    const card = ev.target?.closest?.("[data-hub-pack-card]");
    if (!card) return;
    ev.preventDefault();
    card.classList.add("is-dragover");
  }

  _handleDragLeave(ev) {
    const card = ev.target?.closest?.("[data-hub-pack-card]");
    if (!card) return;
    card.classList.remove("is-dragover");
  }

  _handleDrop(ev) {
    const card = ev.target?.closest?.("[data-hub-pack-card]");
    if (!card) return;
    ev.preventDefault();
    card.classList.remove("is-dragover");
    const packId = card.getAttribute("data-hub-pack-card");
    const file = ev.dataTransfer?.files?.[0];
    if (packId && file) {
      this.importZipFile(packId, file);
    }
  }

  _renderPackCard(pack) {
    const job = pack.job || null;
    const isDownloading = Boolean(job?.pending || PENDING_STATES.has(job?.state));
    const busy = Boolean(this.state.busyPackId || job?.pending || ["pausing", "cancelling"].includes(job?.state));
    const isPaused = Boolean((job && job.state === "paused") || pack.can_resume);
    const noticesOpen = this.state.openNoticesPackId === pack.pack_id;

    const statusBadge = isDownloading
      ? '<span class="mc-tuning-badge is-warn">' + escHtml(TRANSITION_LABEL[job.state] || "下载中") + " " + escHtml(job.percent || 0) + "%</span>"
      : pack.installed
        ? '<span class="mc-tuning-badge is-ok">已安装 · ' + escHtml(formatBytesCompact(pack.installed_size_bytes)) + '</span>'
        : isPaused
          ? '<span class="mc-tuning-badge is-warn">可断点续传 · ' + escHtml(formatBytesCompact(pack.partial_bytes || job?.downloaded_bytes || 0)) + '</span>'
          : '<span class="mc-tuning-badge is-subtle">未安装 · ' + escHtml(pack.size_label) + '</span>';

    const progressHtml = (isDownloading || isPaused)
      ? `<div style="display:grid;gap:4px;">
          <div class="mc-hub-progress-track"><div class="mc-hub-progress-fill" style="width:${Math.min(100, Number(job?.percent || 0))}%"></div></div>
          <span class="mc-hint">${escHtml(job?.source_label || "HTTP Range 断点续传")} · ${escHtml(formatBytesCompact(job?.downloaded_bytes || pack.partial_bytes || 0))}${job?.total_bytes ? ` / ${escHtml(formatBytesCompact(job.total_bytes))}` : ""}</span>
        </div>`
      : "";

    const offlineBridgeHtml = pack.bridges_offline_packs && pack.offline_packs_bridge
      ? `<div class="mc-hint">🌍 已桥接内置离线地球引擎：当前挂载/安装 ${escHtml(pack.offline_packs_bridge.installed_packs)} 个离线地图包（${escHtml(formatBytesCompact(pack.offline_packs_bridge.total_bytes))}）
          <button type="button" class="mc-tuning-reset-link" data-hub-open-offline-geo>管理城市离线包</button>
        </div>`
      : "";

    const noticesHtml = noticesOpen
      ? `<div class="mc-hub-notices-box" role="region" aria-label="开源许可与第三方署名">
          <strong>LICENSE / THIRD_PARTY_NOTICES (${escHtml(pack.spdx)})</strong>
          ${(pack.notices || []).map((n) =>
            `<div>• <strong>${escHtml(n.name)}</strong> [${escHtml(n.license)}] — ${escHtml(n.copyright)}</div>`
          ).join("")}
        </div>`
      : "";

    return `<article class="mc-hub-pack-card${pack.installed ? " is-installed" : ""}" data-hub-pack-card="${escHtml(pack.pack_id)}">
      <div class="mc-hub-pack-head">
        <div>
          <h4 class="mc-hub-pack-title">${escHtml(pack.name)}</h4>
          <span class="mc-hint">${escHtml(pack.tagline)}</span>
        </div>
        ${statusBadge}
      </div>
      <p class="mc-tuning-field-hint">${escHtml(pack.description)}</p>
      <div class="mc-hub-pack-caps">
        <span class="mc-tuning-badge is-subtle">SPDX: ${escHtml(pack.spdx)}</span>
        ${(pack.capabilities || []).map((c) => `<span class="mc-tuning-badge${pack.installed ? " is-ok" : " is-subtle"}">${escHtml(c)}</span>`).join("")}
      </div>
      ${offlineBridgeHtml}
      ${progressHtml}
      ${job?.state === "error" && job?.error ? `<p class="mc-tuning-clamp-note">⚠️ ${escHtml(job.error)}</p>` : ""}
      <div class="mc-hub-dropzone" data-hub-pick="${escHtml(pack.pack_id)}">
        📦 拖入离线 <strong>.zip</strong> 压缩包到此处，或点击选择本地文件（100% 离线可用 · 自动校验 SHA-256 与防 Zip-Slip）
        <input type="file" accept=".zip,application/zip" data-hub-file="${escHtml(pack.pack_id)}" hidden />
      </div>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;margin-top:auto;">
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          ${isDownloading
            ? `<button type="button" class="mc-btn mc-btn-sm" data-hub-pause="${escHtml(pack.pack_id)}"${busy ? " disabled" : ""}>⏸ 暂停</button>
               <button type="button" class="mc-btn mc-btn-sm" data-hub-cancel="${escHtml(pack.pack_id)}"${busy ? " disabled" : ""}>✕ 取消</button>`
            : `<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-hub-download="${escHtml(pack.pack_id)}"${busy ? " disabled" : ""}>${isPaused ? "▶ 继续断点下载" : pack.installed ? "↻ 重新下载更新" : "⬇ 在线下载"}</button>`}
          ${pack.installed
            ? `<button type="button" class="mc-btn mc-btn-sm" data-hub-uninstall="${escHtml(pack.pack_id)}"${busy ? " disabled" : ""}>🗑️ 安全卸载</button>`
            : ""}
        </div>
        <button type="button" class="mc-tuning-reset-link" data-hub-notices="${escHtml(pack.pack_id)}">${noticesOpen ? "收起许可署名" : "查看 LICENSE / 署名"}</button>
      </div>
      ${noticesHtml}
    </article>`;
  }

  render() {
    if (!this.root) return;
    if (this.state.loading) {
      this.root.innerHTML = `<div class="mc-tuning-loading" role="status">正在加载拓展包中心目录…</div>`;
      return;
    }
    const cat = this.state.catalog;
    if (!cat) {
      this.root.innerHTML = `<div class="mc-tuning-dashboard">
        <p class="mc-tuning-clamp-note">${escHtml(this.state.message || "无法读取拓展包中心。")}</p>
        <div><button type="button" class="mc-btn mc-btn-sm" data-hub-refresh>重试</button></div>
      </div>`;
      return;
    }

    const netLabel = cat.proxy_configured
      ? "三层源就绪：系统代理 → 国内镜像 → 离线 .zip"
      : "三层源就绪：国内镜像 → 官方直连 → 离线 .zip";

    const restoreFocus = panelFocus(this.root);
    this.root.innerHTML = `<div class="mc-tuning-dashboard">
      <div class="mc-hub-summary">
        <div style="display:grid;gap:4px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:var(--mc-text-md);color:var(--mc-text-strong);">🧩 拓展包中心 · 核心插件 &lt; 16 MB 极速架构</strong>
            <span class="mc-tuning-badge is-ok">已安装 ${escHtml(cat.installed_count)} / ${escHtml(cat.total_count)}</span>
            <span class="mc-tuning-badge is-subtle">占用 ${escHtml(formatBytesCompact(cat.total_installed_bytes))}</span>
          </div>
          <span class="mc-hint">${escHtml(netLabel)} · 物理隔离存储于 packs/，一键卸载绝不触碰 world.sqlite3 与你的世界存档及室内空间</span>
        </div>
        <button type="button" class="mc-btn mc-btn-sm" data-hub-refresh>↻ 刷新状态</button>
      </div>

      ${this.state.message ? `<div class="${this.state.error ? "mc-tuning-clamp-banner" : "mc-tuning-switch-prompt"}" role="status">${escHtml(this.state.message)}</div>` : ""}

      <div class="mc-hub-pack-grid">
        ${(cat.packs || []).map((p) => this._renderPackCard(p)).join("")}
      </div>
    </div>`;
    restoreFocus();
  }
}
