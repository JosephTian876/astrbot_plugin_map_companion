/**
 * 陪伴地图 · 后台生图任务追踪器 (ArtJobTracker)
 * ----------------------------------------------------------------------------
 * 彻底解决“发起生图后切换 AstrBot 插件页导致 fetch 中断、结果丢失”痛点：
 * - 后端所有 AI 生图（此刻场景 / 室内平面底图 / 矢量底图 / 局部蒙版改图）均运行在
 *   独立后台 asyncio.Task 并持久化至 SQLite `art_jobs`。
 * - 前端发起生成后进入轻量轮询 + WebSocket `art_job_update` 联动；
 * - 切换插件或刷新页面重新挂载时，自动读取 `/api/bootstrap` 的 `art_jobs`：
 *   * 若仍有任务在后台运行 → 自动恢复「✨ 后台绘制中…」指示并继续追踪至完成；
 *   * 若离开期间任务已完成 → 立即水合展示最新画作并轻提示完成！
 */

import { apiClient } from "./api-client.js";
import { safeStorageGet, safeStorageSet, store } from "./state-store.js";

const SEEN_JOB_STORAGE_KEY = "mc_seen_completed_art_jobs_v1";
const POLL_INTERVAL_MS = 1600;
const RECENT_COMPLETION_WINDOW_MS = 30 * 60 * 1000;

function readSeenJobs() {
  try {
    const raw = safeStorageGet(SEEN_JOB_STORAGE_KEY);
    if (!raw) return new Set();
    const arr = JSON.parse(raw);
    return new Set(Array.isArray(arr) ? arr.slice(-30) : []);
  } catch (_) {
    return new Set();
  }
}

function markJobSeen(jobId) {
  if (!jobId) return;
  const set = readSeenJobs();
  set.add(String(jobId));
  const compact = Array.from(set).slice(-30);
  try {
    safeStorageSet(SEEN_JOB_STORAGE_KEY, JSON.stringify(compact));
  } catch (_) {
    /* ignore */
  }
}

export class ArtJobTracker {
  constructor(app, { onBackdropReady } = {}) {
    this.app = app;
    this.onBackdropReady = onBackdropReady;
    this._activeJobs = new Map(); // job_id -> job record
    this._pollTimer = null;
    this._polling = false;
  }

  get activeJobs() {
    return Array.from(this._activeJobs.values());
  }

  hasActiveSceneJob() {
    for (const j of this._activeJobs.values()) {
      if (j.kind === "scene_art" && (j.status === "running" || j.status === "queued")) return true;
    }
    return false;
  }

  hasActiveBackdropJob() {
    for (const j of this._activeJobs.values()) {
      if (j.kind !== "scene_art" && (j.status === "running" || j.status === "queued")) return true;
    }
    return false;
  }

  _syncGeneratingFlags() {
    const sceneGen = this.hasActiveSceneJob();
    const bgGen = this.hasActiveBackdropJob();
    const patch = {};
    if (Boolean(store.state.sceneArtGenerating) !== sceneGen) patch.sceneArtGenerating = sceneGen;
    if (Boolean(store.state.backdropGenerating) !== bgGen) patch.backdropGenerating = bgGen;
    patch.activeArtJobs = this.activeJobs;
    store.set(patch, "art_jobs_sync");
  }

  hydrateFromBootstrap(artJobs = []) {
    if (!Array.isArray(artJobs) || !artJobs.length) return;
    const seen = readSeenJobs();
    const nowMs = Date.now();
    let hasRunning = false;
    let latestNewDone = null;

    for (const job of artJobs) {
      if (!job || !job.job_id) continue;
      if (job.status === "running" || job.status === "queued") {
        this._activeJobs.set(job.job_id, job);
        hasRunning = true;
      } else if (job.status === "completed" && !seen.has(job.job_id)) {
        const ts = Date.parse(job.completed_at || job.updated_at || "");
        if (!Number.isFinite(ts) || nowMs - ts <= RECENT_COMPLETION_WINDOW_MS) {
          markJobSeen(job.job_id);
          if (!latestNewDone) latestNewDone = job;
        }
      }
    }

    if (hasRunning) {
      this._syncGeneratingFlags();
      this._ensurePolling();
    }
    if (latestNewDone) {
      this._finalizeJob(latestNewDone, { fromReload: true });
    }
  }

  trackJob(job) {
    if (!job || !job.job_id) return;
    if (job.status === "completed" || job.status === "failed") {
      this._finalizeJob(job, { fromReload: false });
      return;
    }
    this._activeJobs.set(job.job_id, job);
    this._syncGeneratingFlags();
    this._ensurePolling();
  }

  handleWsJobEvent(job) {
    if (!job || !job.job_id) return;
    if (job.status === "running" || job.status === "queued") {
      this._activeJobs.set(job.job_id, job);
      this._syncGeneratingFlags();
      this._ensurePolling();
      return;
    }
    if (this._activeJobs.has(job.job_id) || !readSeenJobs().has(job.job_id)) {
      this._activeJobs.delete(job.job_id);
      this._syncGeneratingFlags();
      this._finalizeJob(job, { fromReload: false });
    }
  }

  _ensurePolling() {
    if (this._pollTimer) return;
    this._pollTimer = setInterval(() => this._pollOnce(), POLL_INTERVAL_MS);
  }

  _stopPollingIfIdle() {
    if (this._activeJobs.size === 0 && this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  }

  async _pollOnce() {
    if (this._polling || this._activeJobs.size === 0) {
      this._stopPollingIfIdle();
      return;
    }
    this._polling = true;
    try {
      const ids = Array.from(this._activeJobs.keys());
      for (const jobId of ids) {
        try {
          const data = await apiClient.getArtJob(jobId, { data: apiClient.isDashboardHost ? 1 : 0 });
          const job = data?.job;
          if (!job) {
            this._activeJobs.delete(jobId);
            continue;
          }
          if (job.status === "running" || job.status === "queued") {
            this._activeJobs.set(jobId, job);
          } else {
            this._activeJobs.delete(jobId);
            await this._finalizeJob(job, { fromReload: false });
          }
        } catch (_) {
          /* 保持任务追踪，等待下次轮询 */
        }
      }
    } finally {
      this._polling = false;
      this._syncGeneratingFlags();
      this._stopPollingIfIdle();
    }
  }

  async _finalizeJob(job, { fromReload = false } = {}) {
    if (!job || !job.job_id) return;
    markJobSeen(job.job_id);
    const res = job.result || {};
    if (job.status === "failed") {
      if (!fromReload) {
        if (
          job.kind === "scene_art" &&
          (res.llm_refine_status === "refused" || res.llm_refine_status === "failed" || res.curated_nsfw_warning)
        ) {
          this.app.customSceneArt?.showActionableWarning?.(res);
        }
        this.app.ui?.toast(res.llm_refine_warning || job.error || job.message || "后台绘制未能完成，请检查生图后端配置。", "warn", 5200);
      }
      return;
    }

    if (job.kind === "scene_art") {
      let art = res.scene_art || null;
      if (art && art.has_art) {
        const lookupKey = art.art_key || art.cache_key;
        if (apiClient.isDashboardHost && !art.data_url && lookupKey) {
          try {
            const loaded = await apiClient.getSceneArtData(lookupKey);
            if (loaded?.data_url) art = { ...art, ...loaded };
          } catch (_) {
            /* fallback to snapshot refresh */
          }
        }
        store.applySceneArt(art, { isDashboardHost: apiClient.isDashboardHost });
      }
      if (res.curated_nsfw_warning && !fromReload) {
        this.app.customSceneArt?.showActionableWarning?.(res);
      }
      if (res.pin) this.app._mergePhotoPins?.([res.pin]);
      await this.app._refreshSceneSnapshot?.();
      this.app.travelAlbum?.loadEntries?.({ silent: true });
      const albumTag = res.companion_album?.recorded
        ? "（已收录进陪伴「产出图库」）"
        : res.save_to_companion_album === false
        ? "（本次未收录进陪伴「产出图库」）"
        : "";
      this.app.ui?.toast(
        fromReload
          ? `✨ 后台绘制的此刻场景画作已完成，已为你自动载入！${albumTag}`
          : res.message || `✨ 此刻实景画作已绘制完成！${albumTag}`
      );
      return;
    }

    // Indoor / Vector / Mask-edit backdrop completion
    try {
      const fresh = await apiClient.bootstrap({ scope: store.state.scope });
      if (fresh) {
        store.applyBootstrap(fresh);
        await this.onBackdropReady?.(this.app, job, res);
      }
    } catch (_) {
      await this.onBackdropReady?.(this.app, job, res);
    }
    this.app.ui?.toast(
      fromReload
        ? "✨ 后台精绘的地图底图已完成并自动生效！"
        : res.message || "✨ AI 精绘底图已生成并缓存在本地！"
    );
  }

  destroy() {
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
    this._activeJobs.clear();
  }
}
