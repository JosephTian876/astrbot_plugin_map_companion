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

export const ART_JOB_QUEUED_TOAST_KEY = "art-job-queued";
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

function jobBelongsToTarget(job, target = store.target) {
  if (!job || !target) return false;
  if (job.scope && target.scope && job.scope !== target.scope) return false;
  if (job.role_id && target.role_id && job.role_id !== target.role_id) return false;
  if (job.world_id && target.world_id && job.world_id !== target.world_id) return false;
  return true;
}

function normalizeJobStatus(job) {
  const raw = String(job?.status || job?.action || "").trim().toLowerCase();
  if (raw === "running" || raw === "queued" || raw === "completed" || raw === "failed") {
    return raw;
  }
  return "";
}

export class ArtJobTracker {
  constructor(app, { onBackdropReady } = {}) {
    this.app = app;
    this.onBackdropReady = onBackdropReady;
    this._activeJobs = new Map(); // job_id -> job record
    this._pendingSubmissions = new Map(); // token -> { kind, target }
    this._finalizedIds = new Set();
    this._finalizingIds = new Set();
    this._queryingIds = new Set();
    this._nextSubToken = 0;
    this._pollTimer = null;
    this._polling = false;
    this._destroyed = false;
  }

  get activeJobs() {
    return Array.from(this._activeJobs.values()).filter((j) => jobBelongsToTarget(j));
  }

  beginSubmission(kind, target = store.target) {
    if (this._destroyed) return null;
    const token = `tracker_sub_${++this._nextSubToken}`;
    this._pendingSubmissions.set(token, { kind, target });
    this._syncGeneratingFlags();
    return token;
  }

  adoptSubmission(token, sub) {
    if (this._destroyed || !token || !sub) return;
    this._pendingSubmissions.set(token, sub);
    this._syncGeneratingFlags();
  }

  endSubmission(token) {
    if (!token) return;
    if (this._pendingSubmissions.delete(token) && !this._destroyed) {
      this._syncGeneratingFlags();
    }
  }

  hasActiveSceneJob() {
    for (const s of this._pendingSubmissions.values()) {
      if (s.kind === "scene_art" && jobBelongsToTarget(s.target)) return true;
    }
    for (const j of this._activeJobs.values()) {
      if (j.kind === "scene_art" && (j.status === "running" || j.status === "queued") && jobBelongsToTarget(j)) return true;
    }
    return false;
  }

  hasActiveBackdropJob() {
    for (const s of this._pendingSubmissions.values()) {
      if (s.kind !== "scene_art" && jobBelongsToTarget(s.target)) return true;
    }
    for (const j of this._activeJobs.values()) {
      if (j.kind !== "scene_art" && (j.status === "running" || j.status === "queued") && jobBelongsToTarget(j)) return true;
    }
    return false;
  }

  hasSettledJob(jobId) {
    return Boolean(jobId && (this._finalizedIds.has(jobId) || this._finalizingIds.has(jobId)));
  }

  _syncGeneratingFlags() {
    if (this._destroyed) return;
    const sceneGen = this.hasActiveSceneJob();
    const bgGen = this.hasActiveBackdropJob();
    const active = this.activeJobs;
    const prevActive = Array.isArray(store.state.activeArtJobs) ? store.state.activeArtJobs : [];
    const activeChanged = prevActive.length !== active.length ||
      active.some((j, i) => prevActive[i]?.job_id !== j.job_id || prevActive[i]?.status !== j.status);
    const patch = {};
    if (Boolean(store.state.sceneArtGenerating) !== sceneGen) patch.sceneArtGenerating = sceneGen;
    if (Boolean(store.state.backdropGenerating) !== bgGen) patch.backdropGenerating = bgGen;
    if (activeChanged) patch.activeArtJobs = active;
    if (Object.keys(patch).length) store.set(patch, "art_jobs_sync");
  }

  hydrateFromBootstrap(artJobs = []) {
    if (this._destroyed || !Array.isArray(artJobs) || !artJobs.length) return;
    const seen = readSeenJobs();
    const nowMs = Date.now();
    let hasRunning = false;
    let removedAny = false;
    let latestNewDone = null;

    for (const job of artJobs) {
      if (!job || !job.job_id || !jobBelongsToTarget(job)) continue;
      if (job.status === "running" || job.status === "queued") {
        this._activeJobs.set(job.job_id, job);
        hasRunning = true;
      } else {
        if (this._activeJobs.delete(job.job_id)) removedAny = true;
        if (job.status === "completed" && !seen.has(job.job_id) && !this._finalizedIds.has(job.job_id)) {
          const ts = Date.parse(job.completed_at || job.updated_at || "");
          if (!Number.isFinite(ts) || nowMs - ts <= RECENT_COMPLETION_WINDOW_MS) {
            markJobSeen(job.job_id);
            if (!latestNewDone) latestNewDone = job;
          }
        }
      }
    }

    if (hasRunning || removedAny) {
      this._syncGeneratingFlags();
      if (hasRunning) this._ensurePolling();
      else this._stopPollingIfIdle();
    }
    if (latestNewDone) {
      this._finalizeJob(latestNewDone, { fromReload: true });
    }
  }

  trackJob(job) {
    if (this._destroyed || !job || !job.job_id) return;
    if (job.status === "completed" || job.status === "failed") {
      if (this._activeJobs.delete(job.job_id)) {
        this._syncGeneratingFlags();
        this._stopPollingIfIdle();
      }
      this._finalizeJob(job, { fromReload: false });
      return;
    }
    const existing = this._activeJobs.get(job.job_id);
    this._activeJobs.set(job.job_id, existing ? { ...existing, ...job } : job);
    this._syncGeneratingFlags();
    this._ensurePolling();
  }

  handleWsJobEvent(job) {
    if (this._destroyed || !job || !job.job_id) return;
    const status = normalizeJobStatus(job);
    const tracked = this._activeJobs.get(job.job_id);
    const merged = tracked ? { ...tracked, ...job } : { ...job };
    if (status && !merged.status) merged.status = status;

    if (status === "running" || status === "queued") {
      if (!jobBelongsToTarget(merged)) return;
      this._activeJobs.set(job.job_id, merged);
      this._syncGeneratingFlags();
      this._ensurePolling();
      return;
    }

    if (this._finalizedIds.has(job.job_id) || this._finalizingIds.has(job.job_id)) return;
    if (!jobBelongsToTarget(merged)) return;

    // Stripped SSE notices omit authoritative result/error (and may omit status/kind).
    // Always fetch the authoritative /api/art/jobs/{job_id} record before finalizing!
    if (status === "completed" || status === "failed" || !job.status || !job.kind || (!job.result && !job.error)) {
      if (!tracked && readSeenJobs().has(job.job_id)) return;
      void this.queryJob(job.job_id, {
        role_id: merged.role_id,
        world_id: merged.world_id,
      }).catch(() => {});
    }
  }

  async queryJob(jobId, targetOverride = null) {
    if (this._destroyed || !jobId) return null;
    if (this._queryingIds.has(jobId)) return null;
    this._queryingIds.add(jobId);
    try {
      const tracked = this._activeJobs.get(jobId);
      const target = store.target;
      const queryParams = {
        data: apiClient.isDashboardHost ? 1 : 0,
        ...target,
        ...(tracked?.role_id ? { role_id: tracked.role_id } : {}),
        ...(tracked?.world_id ? { world_id: tracked.world_id } : {}),
        ...(targetOverride?.role_id ? { role_id: targetOverride.role_id } : {}),
        ...(targetOverride?.world_id ? { world_id: targetOverride.world_id } : {}),
      };
      const data = await apiClient.getArtJob(jobId, queryParams);
      if (this._destroyed) return null;
      const job = data?.job || null;
      if (job) {
        if (job.status === "running" || job.status === "queued") {
          this._activeJobs.set(jobId, tracked ? { ...tracked, ...job } : job);
          this._syncGeneratingFlags();
          this._ensurePolling();
        } else if (job.status === "completed" || job.status === "failed") {
          this._activeJobs.delete(jobId);
          this._syncGeneratingFlags();
          this._stopPollingIfIdle();
          await this._finalizeJob(job, { fromReload: false });
        }
        this._syncGeneratingFlags();
        this._stopPollingIfIdle();
      }
      return job;
    } finally {
      this._queryingIds.delete(jobId);
    }
  }

  _ensurePolling() {
    if (this._destroyed || this._pollTimer) return;
    this._pollTimer = setInterval(() => this._pollOnce(), POLL_INTERVAL_MS);
  }

  _stopPollingIfIdle() {
    if ((this._destroyed || this._activeJobs.size === 0) && this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
  }

  async _pollOnce() {
    if (this._destroyed || this._polling || this._activeJobs.size === 0) {
      this._stopPollingIfIdle();
      return;
    }
    this._polling = true;
    try {
      const ids = Array.from(this._activeJobs.keys());
      for (const jobId of ids) {
        if (this._destroyed) break;
        const tracked = this._activeJobs.get(jobId);
        try {
          const queryTarget = tracked?.role_id || tracked?.world_id
            ? { role_id: tracked.role_id, world_id: tracked.world_id }
            : { role_id: store.target.role_id, world_id: store.target.world_id };
          const data = await apiClient.getArtJob(jobId, { data: apiClient.isDashboardHost ? 1 : 0, ...queryTarget });
          if (this._destroyed) break;
          const job = data?.job;
          if (!job) {
            this._activeJobs.delete(jobId);
            this._syncGeneratingFlags();
            continue;
          }
          if (job.status === "running" || job.status === "queued") {
            this._activeJobs.set(jobId, tracked ? { ...tracked, ...job } : job);
          } else if (job.status === "completed" || job.status === "failed") {
            this._activeJobs.delete(jobId);
            this._syncGeneratingFlags();
            this._stopPollingIfIdle();
            await this._finalizeJob(tracked ? { ...tracked, ...job } : job, { fromReload: false });
          }
        } catch (_) {
          /* 保持任务追踪，等待下次轮询 */
        }
      }
    } finally {
      this._polling = false;
      if (!this._destroyed) this._syncGeneratingFlags();
      this._stopPollingIfIdle();
    }
  }

  async _finalizeJob(job, { fromReload = false } = {}) {
    if (this._destroyed || !job || !job.job_id) return;
    if (job.status !== "completed" && job.status !== "failed") return;
    if (this._finalizedIds.has(job.job_id) || this._finalizingIds.has(job.job_id)) return;
    this._finalizingIds.add(job.job_id);
    try {
      markJobSeen(job.job_id);
      this._finalizedIds.add(job.job_id);
      const targetAtStart = store.target;
      const inCurrentTarget = jobBelongsToTarget(job, targetAtStart);
      const res = job.result && typeof job.result === "object" ? job.result : {};
      const dismissQueuedToast = () => {
        if (inCurrentTarget) {
          this.app.ui?.dismissToast?.(ART_JOB_QUEUED_TOAST_KEY, { immediate: true });
        }
      };
      if (job.status === "failed") {
        if (!fromReload && inCurrentTarget) {
          dismissQueuedToast();
          if (
            job.kind === "scene_art" &&
            ["refused", "failed", "unavailable"].includes(res.llm_refine_status)
          ) {
            this.app.customSceneArt?.showActionableWarning?.(res);
          }
          this.app.ui?.toast(
            res.llm_refine_warning || job.error || job.message || "绘制失败，请稍后重试",
            "warn",
            5200
          );
        }
        return;
      }

      if (job.kind === "scene_art") {
        if (!inCurrentTarget) return;
        dismissQueuedToast();
        let art = res.scene_art || null;
        const jobPlaceId = job.place_id || res.place_id || art?.place_id || "";
        if (art && art.has_art) {
          const lookupKey = art.art_key || art.cache_key;
          if (apiClient.isDashboardHost && !art.data_url && lookupKey) {
            try {
              const loaded = await apiClient.getSceneArtData(lookupKey, { role_id: targetAtStart.role_id, world_id: targetAtStart.world_id });
              if (loaded?.data_url) {
                art = {
                  ...art,
                  data_url: loaded.data_url,
                  mime_type: loaded.mime_type || art.mime_type,
                  etag: loaded.etag || art.etag,
                };
              }
            } catch (_) {
              /* fallback to snapshot refresh */
            }
          }
          if (this._destroyed || store.target !== targetAtStart) return;
          const curPlace = store.state.scene_snapshot?.place_id || "";
          if (!jobPlaceId || !curPlace || jobPlaceId === curPlace) {
            if (this.app) {
              this.app._lastFinalizedSceneArt = {
                role_id: targetAtStart.role_id || "",
                world_id: targetAtStart.world_id || "",
                place_id: jobPlaceId || curPlace,
                room_id: art.room_id || store.state.scene_snapshot?.room_id || "",
                art_key: art.art_key || "",
                cache_key: art.cache_key || "",
                at: Date.now(),
              };
            }
            store.applySceneArt(art, { isDashboardHost: apiClient.isDashboardHost });
          }
        }
        if (this._destroyed || store.target !== targetAtStart) return;
        if (res.pin && jobBelongsToTarget(res.pin, targetAtStart)) this.app._mergePhotoPins?.([res.pin]);
        await this.app._refreshSceneSnapshot?.();
        if (this._destroyed || store.target !== targetAtStart) return;
        this.app.travelAlbum?.loadEntries?.({ silent: true });
        const hasRenderedArt = Boolean(
          (art && art.has_art && (art.image_url || art.immutable_image_url || art.data_url || art.art_url || art.art_key || art.cache_key)) ||
          store.state.resolvedSceneArtSrc ||
          (store.state.scene_art?.has_art && (store.state.scene_art?.image_url || store.state.scene_art?.data_url || store.state.scene_art?.art_url)) ||
          (!apiClient.isDashboardHost && store.state.scene_snapshot?.backdrop_url)
        );
        dismissQueuedToast();
        if (!hasRenderedArt) {
          if (!fromReload) {
            this.app.ui?.toast(res.message || "场景画作暂未成功载入，请稍后刷新或重试绘制。", "warn", 4800);
          }
          return;
        }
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

      // Indoor / Vector / Mask-edit backdrop completion: require explicit backdrop_* kind!
      if (typeof job.kind !== "string" || !job.kind.startsWith("backdrop_")) return;
      if (!inCurrentTarget) return;
      dismissQueuedToast();
      try {
        const fresh = await apiClient.bootstrap({ scope: targetAtStart.scope, role_id: targetAtStart.role_id });
        if (this._destroyed || store.target !== targetAtStart) return;
        if (fresh) {
          store.applyBootstrap(fresh);
          await this.onBackdropReady?.(this.app, job, res);
        }
      } catch (_) {
        if (!this._destroyed && store.target === targetAtStart) {
          await this.onBackdropReady?.(this.app, job, res);
        }
      }
      if (this._destroyed || store.target !== targetAtStart) return;
      dismissQueuedToast();
      this.app.ui?.toast(
        fromReload
          ? "✨ 后台精绘的地图底图已完成并自动生效！"
          : res.message || "✨ AI 精绘底图已生成并缓存在本地！"
      );
    } finally {
      this._finalizingIds.delete(job.job_id);
    }
  }

  destroy() {
    this._destroyed = true;
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
    this._activeJobs.clear();
    this._pendingSubmissions.clear();
    this._queryingIds.clear();
  }
}
