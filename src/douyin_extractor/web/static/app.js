(() => {
  "use strict";

  const STATUS_LABELS = {
    pending: "排队中",
    extracting: "提取中",
    downloading: "下载中",
    retrying: "重试中",
    completed: "已完成",
    failed: "失败",
    cancelled: "已取消",
  };

  const state = {
    previewVideos: [],
    previewErrors: [],
    tasks: new Map(),
    filter: "all",
    eventSource: null,
  };

  // DOM references
  const linkInput = document.getElementById("link-input");
  const detectedBadge = document.getElementById("detected-badge");
  const optCover = document.getElementById("opt-cover");
  const optMetadata = document.getElementById("opt-metadata");
  const clearInputBtn = document.getElementById("clear-input-btn");
  const extractBtn = document.getElementById("extract-btn");
  const batchDownloadBtn = document.getElementById("batch-download-btn");

  const previewSection = document.getElementById("preview-section");
  const previewGrid = document.getElementById("preview-grid");
  const previewCount = document.getElementById("preview-count");
  const clearPreviewBtn = document.getElementById("clear-preview-btn");
  const downloadAllPreviewBtn = document.getElementById("download-all-preview-btn");

  const tasksList = document.getElementById("tasks-list");
  const tasksEmpty = document.getElementById("tasks-empty");
  const statTotal = document.getElementById("stat-total");
  const statActive = document.getElementById("stat-active");
  const statCompleted = document.getElementById("stat-completed");
  const statFailed = document.getElementById("stat-failed");

  const sseStatus = document.getElementById("sse-status");
  const toastContainer = document.getElementById("toast-container");

  const settingsModal = document.getElementById("settings-modal");
  const openSettingsBtn = document.getElementById("open-settings-btn");
  const settingsForm = document.getElementById("settings-form");
  const settingDir = document.getElementById("setting-dir");
  const settingConcurrency = document.getElementById("setting-concurrency");
  const settingRetries = document.getElementById("setting-retries");
  const settingBackoff = document.getElementById("setting-backoff");

  const playerModal = document.getElementById("player-modal");
  const playerTitle = document.getElementById("player-title");
  const modalVideo = document.getElementById("modal-video");
  const playerMeta = document.getElementById("player-meta");

  // --- Utilities ---

  function showToast(message, type = "default") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    toastContainer.appendChild(el);
    window.setTimeout(() => {
      el.remove();
    }, 3200);
  }

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str ?? "";
    return div.innerHTML;
  }

  function formatBytes(bytes) {
    if (bytes == null || bytes < 0) return "--";
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB"];
    let val = bytes / 1024;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[idx]}`;
  }

  function formatDuration(ms) {
    if (!ms || ms <= 0) return "";
    const totalSec = Math.round(ms / 1000);
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function formatCount(num) {
    if (!num) return "0";
    if (num >= 10000) return `${(num / 10000).toFixed(1)}万`;
    return String(num);
  }

  function proxyMediaUrl(url) {
    if (!url) return "";
    return `/api/v1/proxy/media?url=${encodeURIComponent(url)}`;
  }

  async function apiFetch(path, options = {}) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (!resp.ok) {
      let detail = `请求失败 (${resp.status})`;
      try {
        const err = await resp.json();
        if (err && err.detail) detail = err.detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  // --- Link detection preview ---

  let parseTimer = null;
  function scheduleLinkDetection() {
    window.clearTimeout(parseTimer);
    const text = linkInput.value.trim();
    if (!text) {
      detectedBadge.textContent = "待输入链接";
      detectedBadge.classList.remove("has-links");
      return;
    }
    parseTimer = window.setTimeout(async () => {
      try {
        const res = await apiFetch("/api/v1/parse", {
          method: "POST",
          body: JSON.stringify({ text, resolve_short_urls: false }),
        });
        if (res.count > 0) {
          detectedBadge.textContent = `已识别 ${res.count} 条抖音链接`;
          detectedBadge.classList.add("has-links");
        } else {
          detectedBadge.textContent = "未识别到有效链接";
          detectedBadge.classList.remove("has-links");
        }
      } catch (_) {
        detectedBadge.textContent = "链接检测中";
      }
    }, 260);
  }

  // --- Preview extraction ---

  async function handleExtractPreview() {
    const text = linkInput.value.trim();
    if (!text) {
      showToast("请先粘贴抖音分享文案或视频链接", "error");
      return;
    }

    extractBtn.disabled = true;
    extractBtn.querySelector(".btn-label").textContent = "正在解析...";
    try {
      const res = await apiFetch("/api/v1/extract/batch", {
        method: "POST",
        body: JSON.stringify({ text }),
      });

      const videos = [];
      const errors = [];
      for (const item of res.results) {
        if (item.success && item.video) {
          videos.push(item.video);
        } else {
          errors.push({ input: item.input, error: item.error || "解析失败" });
        }
      }

      state.previewVideos = videos;
      state.previewErrors = errors;
      renderPreviews();

      if (videos.length > 0) {
        showToast(`成功解析 ${videos.length} 个视频`, "success");
      } else {
        showToast("解析失败，请查看错误提示", "error");
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      extractBtn.disabled = false;
      extractBtn.querySelector(".btn-label").textContent = "解析预览";
    }
  }

  function renderPreviews() {
    const total = state.previewVideos.length + state.previewErrors.length;
    if (total === 0) {
      previewSection.classList.add("hidden");
      previewGrid.innerHTML = "";
      return;
    }

    previewSection.classList.remove("hidden");
    previewCount.textContent = `${state.previewVideos.length} 个可下载视频`;
    downloadAllPreviewBtn.classList.toggle("hidden", state.previewVideos.length === 0);

    const fragments = [];
    state.previewVideos.forEach((video, index) => {
      const duration = formatDuration(video.duration_ms);
      const coverSrc = video.cover_url ? proxyMediaUrl(video.cover_url) : "";
      const avatarSrc = video.author?.avatar_url ? proxyMediaUrl(video.author.avatar_url) : "";
      const stats = video.statistics || {};
      const resolution = video.width && video.height ? `${video.width}×${video.height}` : "";

      fragments.push(`
        <article class="preview-card" data-preview-index="${index}">
          <div class="preview-media" data-media-box="${index}">
            ${
              coverSrc
                ? `<img src="${escapeHtml(coverSrc)}" alt="${escapeHtml(video.title)}" loading="lazy" />`
                : `<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#71717a;">无封面预览</div>`
            }
            <button type="button" class="preview-play-overlay" data-action="play-preview" data-index="${index}" aria-label="在线预览视频">
              <span class="play-circle">
                <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor"><polygon points="8 5 19 12 8 19 8 5"></polygon></svg>
              </span>
            </button>
            ${duration ? `<span class="preview-duration">${duration}</span>` : ""}
          </div>
          <div class="preview-body">
            <h3 class="preview-title" title="${escapeHtml(video.title)}">${escapeHtml(video.title || "未命名视频")}</h3>
            <div class="preview-author">
              ${avatarSrc ? `<img class="author-avatar" src="${escapeHtml(avatarSrc)}" alt="" />` : ""}
              <span>@${escapeHtml(video.author?.name || "未知作者")}</span>
            </div>
            <div class="preview-metrics">
              ${resolution ? `<span>${resolution}</span>` : ""}
              <span>赞 ${formatCount(stats.digg_count)}</span>
              <span>评 ${formatCount(stats.comment_count)}</span>
              <span>藏 ${formatCount(stats.collect_count)}</span>
            </div>
            <div class="preview-actions">
              <button type="button" class="btn btn-primary btn-sm" data-action="download-preview" data-index="${index}">加入下载</button>
              <button type="button" class="btn btn-secondary btn-sm" data-action="copy-url" data-index="${index}">复制直链</button>
            </div>
          </div>
        </article>
      `);
    });

    state.previewErrors.forEach((errItem) => {
      fragments.push(`
        <div class="preview-error-card">
          <strong>解析失败</strong>
          <p style="margin:6px 0 4px;word-break:break-all;">${escapeHtml(errItem.input)}</p>
          <p style="margin:0;">${escapeHtml(errItem.error)}</p>
        </div>
      `);
    });

    previewGrid.innerHTML = fragments.join("");
  }

  function playPreviewInline(index) {
    const video = state.previewVideos[index];
    if (!video) return;
    const box = previewGrid.querySelector(`[data-media-box="${index}"]`);
    if (!box) return;
    const streamUrl = proxyMediaUrl(video.video_url);
    box.innerHTML = `
      <video controls autoplay playsinline src="${escapeHtml(streamUrl)}"></video>
    `;
  }

  async function enqueueVideos(videos) {
    if (!videos || videos.length === 0) return;
    try {
      const res = await apiFetch("/api/v1/downloads", {
        method: "POST",
        body: JSON.stringify({
          videos,
          download_cover: optCover.checked,
          save_metadata: optMetadata.checked,
        }),
      });
      res.tasks.forEach((t) => state.tasks.set(t.task_id, t));
      renderTasks();
      showToast(`已添加 ${res.count} 个下载任务`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleBatchDownload() {
    const text = linkInput.value.trim();
    if (!text) {
      showToast("请先粘贴抖音分享文案或视频链接", "error");
      return;
    }

    batchDownloadBtn.disabled = true;
    batchDownloadBtn.querySelector(".btn-label").textContent = "正在提交...";
    try {
      const res = await apiFetch("/api/v1/downloads", {
        method: "POST",
        body: JSON.stringify({
          text,
          download_cover: optCover.checked,
          save_metadata: optMetadata.checked,
        }),
      });
      res.tasks.forEach((t) => state.tasks.set(t.task_id, t));
      renderTasks();
      showToast(`已创建 ${res.count} 个下载任务`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      batchDownloadBtn.disabled = false;
      batchDownloadBtn.querySelector(".btn-label").textContent = "直接批量下载";
    }
  }

  // --- Download Manager rendering ---

  function getSortedTasks() {
    return Array.from(state.tasks.values()).sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
    );
  }

  function isActiveStatus(s) {
    return s === "pending" || s === "extracting" || s === "downloading" || s === "retrying";
  }

  function renderTasks() {
    const all = getSortedTasks();
    const activeCount = all.filter((t) => isActiveStatus(t.status)).length;
    const completedCount = all.filter((t) => t.status === "completed").length;
    const failedCount = all.filter((t) => t.status === "failed" || t.status === "cancelled").length;

    statTotal.textContent = String(all.length);
    statActive.textContent = String(activeCount);
    statCompleted.textContent = String(completedCount);
    statFailed.textContent = String(failedCount);

    const filtered = all.filter((t) => {
      if (state.filter === "active") return isActiveStatus(t.status);
      if (state.filter === "completed") return t.status === "completed";
      if (state.filter === "failed") return t.status === "failed" || t.status === "cancelled";
      return true;
    });

    tasksEmpty.classList.toggle("hidden", filtered.length > 0);
    if (filtered.length === 0) {
      tasksList.innerHTML = "";
      return;
    }

    tasksList.innerHTML = filtered.map(renderTaskItem).join("");
  }

  function renderTaskItem(task) {
    const title = task.video_info?.title || task.filename || task.source_input;
    const author = task.video_info?.author?.name || "";
    const coverSrc = task.video_info?.cover_url ? proxyMediaUrl(task.video_info.cover_url) : "";
    const statusLabel = STATUS_LABELS[task.status] || task.status;
    const progress = Math.max(0, Math.min(100, Number(task.progress || 0)));

    const sizeText = task.total_bytes
      ? `${formatBytes(task.downloaded_bytes)} / ${formatBytes(task.total_bytes)}`
      : task.downloaded_bytes > 0
      ? formatBytes(task.downloaded_bytes)
      : "";

    const speedText =
      task.status === "downloading" && task.speed_bps > 0
        ? `${formatBytes(task.speed_bps)}/s`
        : "";

    const etaText =
      task.status === "downloading" && task.eta_seconds != null && task.eta_seconds > 0
        ? `剩余 ${Math.ceil(task.eta_seconds)}s`
        : "";

    const retryText =
      task.attempt > 1 ? `第 ${task.attempt}/${task.max_retries + 1} 次尝试` : "";

    let actionsHtml = "";
    if (task.status === "completed") {
      actionsHtml = `
        <button type="button" class="btn btn-secondary btn-sm" data-task-action="play" data-task-id="${task.task_id}">播放</button>
        <a class="btn btn-primary btn-sm" href="/api/v1/downloads/${task.task_id}/file" download>保存文件</a>
        <button type="button" class="btn btn-danger-ghost btn-sm" data-task-action="delete" data-task-id="${task.task_id}">删除</button>
      `;
    } else if (isActiveStatus(task.status)) {
      actionsHtml = `
        <button type="button" class="btn btn-secondary btn-sm" data-task-action="cancel" data-task-id="${task.task_id}">取消</button>
      `;
    } else {
      actionsHtml = `
        <button type="button" class="btn btn-secondary btn-sm" data-task-action="retry" data-task-id="${task.task_id}">重试</button>
        <button type="button" class="btn btn-danger-ghost btn-sm" data-task-action="delete" data-task-id="${task.task_id}">删除</button>
      `;
    }

    return `
      <li class="task-item" data-task-id="${task.task_id}">
        <div class="task-thumb">
          ${
            coverSrc
              ? `<img src="${escapeHtml(coverSrc)}" alt="" loading="lazy" />`
              : `<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.6"><polygon points="6 4 20 12 6 20 6 4"></polygon></svg>`
          }
        </div>
        <div class="task-main">
          <div class="task-top-row">
            <span class="status-pill status-${task.status}">${statusLabel}</span>
            <span class="task-title" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill ${task.status}" style="width: ${progress.toFixed(1)}%"></div>
          </div>
          <div class="task-meta-row">
            ${author ? `<span class="meta-author">@${escapeHtml(author)}</span>` : ""}
            <span>${progress.toFixed(1)}%</span>
            ${sizeText ? `<span>${sizeText}</span>` : ""}
            ${speedText ? `<span>${speedText}</span>` : ""}
            ${etaText ? `<span>${etaText}</span>` : ""}
            ${retryText ? `<span>${retryText}</span>` : ""}
          </div>
          ${task.error ? `<p class="task-error">${escapeHtml(task.error)}</p>` : ""}
        </div>
        <div class="task-actions">${actionsHtml}</div>
      </li>
    `;
  }

  // --- SSE connection ---

  function connectSSE() {
    if (state.eventSource) {
      state.eventSource.close();
    }
    const es = new EventSource("/api/v1/downloads/events");
    state.eventSource = es;

    const setOnline = (online) => {
      sseStatus.classList.toggle("offline", !online);
      sseStatus.querySelector(".connection-text").textContent = online ? "实时同步中" : "连接断开，重连中";
    };

    es.onopen = () => setOnline(true);
    es.onerror = () => setOnline(false);

    es.addEventListener("snapshot", (event) => {
      const payload = JSON.parse(event.data);
      state.tasks.clear();
      (payload.tasks || []).forEach((t) => state.tasks.set(t.task_id, t));
      renderTasks();
    });

    const handleTaskEvent = (event) => {
      const payload = JSON.parse(event.data);
      if (payload && payload.task) {
        state.tasks.set(payload.task.task_id, payload.task);
        renderTasks();
      }
    };

    [
      "task_update",
      "task_progress",
      "task_retrying",
      "task_completed",
      "task_failed",
      "task_cancelled",
    ].forEach((ev) => es.addEventListener(ev, handleTaskEvent));
  }

  // --- Modals ---

  function openModal(id) {
    document.getElementById(id)?.classList.remove("hidden");
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.add("hidden");
    if (id === "player-modal") {
      modalVideo.pause();
      modalVideo.removeAttribute("src");
      modalVideo.load();
    }
  }

  async function openSettings() {
    try {
      const s = await apiFetch("/api/v1/settings");
      settingDir.value = s.download_dir;
      settingConcurrency.value = s.max_concurrency;
      settingRetries.value = s.max_retries;
      settingBackoff.value = s.retry_backoff;
      openModal("settings-modal");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function openLocalPlayer(task) {
    playerTitle.textContent = task.video_info?.title || task.filename || "本地视频预览";
    modalVideo.src = `/api/v1/downloads/${task.task_id}/file?inline=1`;
    const author = task.video_info?.author?.name ? `作者：@${task.video_info.author.name} · ` : "";
    const fileInfo = task.filename ? `文件名：${task.filename}` : "";
    playerMeta.textContent = `${author}${fileInfo}`;
    openModal("player-modal");
    modalVideo.play().catch(() => {});
  }

  // --- Event Listeners ---

  linkInput.addEventListener("input", scheduleLinkDetection);

  clearInputBtn.addEventListener("click", () => {
    linkInput.value = "";
    scheduleLinkDetection();
    linkInput.focus();
  });

  extractBtn.addEventListener("click", handleExtractPreview);
  batchDownloadBtn.addEventListener("click", handleBatchDownload);

  clearPreviewBtn.addEventListener("click", () => {
    state.previewVideos = [];
    state.previewErrors = [];
    renderPreviews();
  });

  downloadAllPreviewBtn.addEventListener("click", () => {
    enqueueVideos(state.previewVideos);
  });

  previewGrid.addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const index = Number(btn.dataset.index);
    const video = state.previewVideos[index];
    if (!video) return;

    if (action === "play-preview") {
      playPreviewInline(index);
    } else if (action === "download-preview") {
      await enqueueVideos([video]);
    } else if (action === "copy-url") {
      try {
        await navigator.clipboard.writeText(video.video_url);
        showToast("已复制视频直链到剪贴板", "success");
      } catch (_) {
        showToast("复制失败，请手动复制", "error");
      }
    }
  });

  document.querySelectorAll(".filter-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".filter-tab").forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      state.filter = tab.dataset.filter || "all";
      renderTasks();
    });
  });

  tasksList.addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-task-action]");
    if (!btn) return;
    const action = btn.dataset.taskAction;
    const taskId = btn.dataset.taskId;
    const task = state.tasks.get(taskId);
    if (!task) return;

    try {
      if (action === "play") {
        openLocalPlayer(task);
      } else if (action === "retry") {
        const updated = await apiFetch(`/api/v1/downloads/${taskId}/retry`, { method: "POST" });
        state.tasks.set(updated.task_id, updated);
        renderTasks();
        showToast("已重新提交下载任务", "success");
      } else if (action === "cancel") {
        const updated = await apiFetch(`/api/v1/downloads/${taskId}/cancel`, { method: "POST" });
        state.tasks.set(updated.task_id, updated);
        renderTasks();
        showToast("已取消下载任务");
      } else if (action === "delete") {
        await apiFetch(`/api/v1/downloads/${taskId}?delete_file=false`, { method: "DELETE" });
        state.tasks.delete(taskId);
        renderTasks();
        showToast("已移除任务记录");
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  openSettingsBtn.addEventListener("click", openSettings);

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await apiFetch("/api/v1/settings", {
        method: "PATCH",
        body: JSON.stringify({
          download_dir: settingDir.value.trim(),
          max_concurrency: Number(settingConcurrency.value),
          max_retries: Number(settingRetries.value),
          retry_backoff: Number(settingBackoff.value),
        }),
      });
      closeModal("settings-modal");
      showToast("下载配置已更新", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => closeModal(el.dataset.closeModal));
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeModal("settings-modal");
      closeModal("player-modal");
    }
  });

  // Boot
  connectSSE();
})();
