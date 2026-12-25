// KnowTyi Calm Clarity Web UI (ES2022, zero dependencies, live SSE)

const state = {
  activeTab: "qa",
  collections: [],
  items: [],
  qaSessions: [],
  tasks: [],
  workers: [],
  batches: [],
  agyStatus: null,
  selectedFiles: [],
  selectedFolderFiles: [],
};

const refreshTimers = {};
function scheduleRefresh(key, fn, delayMs = 400) {
  if (refreshTimers[key]) clearTimeout(refreshTimers[key]);
  refreshTimers[key] = setTimeout(() => {
    delete refreshTimers[key];
    fn();
  }, delayMs);
}

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function toast(message) {
  const region = $("toast-region");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

function statusBadge(status) {
  const map = {
    ready: ["已就绪", "badge-ok"],
    completed: ["已完成", "badge-ok"],
    online: ["在线", "badge-ok"],
    busy: ["繁忙", "badge-accent"],
    pending: ["待解析", ""],
    queued: ["排队中", ""],
    leased: ["已领取", "badge-accent"],
    running: ["执行中", "badge-accent"],
    processing: ["处理中", "badge-accent"],
    needs_human: ["待人工", "badge-warn"],
    scanning: ["扫描中", "badge-accent"],
    paused: ["已暂停", "badge-warn"],
    completed_with_errors: ["完成含异常", "badge-warn"],
    error: ["错误", "badge-err"],
    failed: ["失败", "badge-err"],
    cancelled: ["已取消", ""],
    offline: ["离线", ""],
    disconnected: ["未连接", ""],
  };
  const [label, cls] = map[status] || [status, ""];
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}

function mediaLabel(kind) {
  const map = {
    document: "文档",
    text: "文本",
    webpage: "网页",
    image: "图片",
    audio: "音频",
    video: "视频",
  };
  return map[kind] || kind;
}

function shortTime(iso) {
  if (!iso) return "";
  return iso.replace("T", " ").slice(0, 16);
}

// --- Navigation ---
function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("is-active", panel.id === `tab-${tab}`);
  });
  if (tab === "tasks") {
    refreshTasks();
    refreshWorkers();
    refreshAgyStatus();
  }
}

function switchIngestMode(mode) {
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.ingest === mode);
  });
  document.querySelectorAll(".ingest-panel").forEach((panel) => {
    panel.classList.toggle("is-active", panel.id === `form-ingest-${mode}`);
  });
}

// --- Data loaders ---
async function refreshCollections() {
  const data = await api("/api/v1/collections");
  state.collections = data.collections || [];
  const optsAll = `<option value="">全部集合</option>` + state.collections.map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)} (${c.item_count})</option>`).join("");
  const optsReq = state.collections.map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`).join("");
  ["qa-collection", "lib-collection"].forEach((id) => {
    const el = $(id);
    const prev = el.value;
    el.innerHTML = optsAll;
    if (prev) el.value = prev;
  });
  ["file-collection", "note-collection", "bulk-collection"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = optsReq;
    if (prev) el.value = prev;
  });
}

async function refreshItems() {
  const params = new URLSearchParams();
  if ($("lib-collection").value) params.set("collection_id", $("lib-collection").value);
  if ($("lib-media").value) params.set("media_kind", $("lib-media").value);
  if ($("lib-status").value) params.set("status", $("lib-status").value);
  const data = await api(`/api/v1/items?${params.toString()}`);
  state.items = data.items || [];
  renderLibrary();
  updateCounters();
}

async function refreshQa() {
  const data = await api("/api/v1/qa?limit=30");
  state.qaSessions = data.sessions || [];
  renderQa();
  updateCounters();
}

async function refreshTasks() {
  const statusFilter = $("task-filter-status").value;
  const qs = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  const data = await api(`/api/v1/tasks${qs}`);
  state.tasks = data.tasks || [];
  renderTasks();
  updateCounters();
}

async function refreshWorkers() {
  const data = await api("/api/v1/workers");
  state.workers = data.workers || [];
  renderWorkers();
  updateCounters();
}

async function refreshBatches() {
  const data = await api("/api/v1/batches");
  state.batches = data.batches || [];
  renderBatches();
}

function renderBatches() {
  const container = $("bulk-batch-list");
  if (!container) return;
  if (!state.batches.length) {
    container.innerHTML = `<div class="muted">暂无批量导入批次。</div>`;
    return;
  }
  container.innerHTML = state.batches.map((b) => {
    const canPause = ["scanning", "running"].includes(b.status);
    const canResume = b.status === "paused";
    const canCancel = ["scanning", "running", "paused"].includes(b.status);
    const pct = Math.max(0, Math.min(100, Number(b.progress_pct || 0)));
    const doneCls = b.status === "completed" ? "is-done" : "";
    return `
      <div class="worker-card" style="gap:8px;">
        <div class="card-head">
          <strong>${escapeHtml(b.title)}</strong>
          ${statusBadge(b.status)}
        </div>
        <div class="progress-track"><div class="progress-fill ${doneCls}" style="width:${pct}%"></div></div>
        <div class="composer-bar">
          <div class="meta-row">
            <span>${pct}%</span>
            <span>总计 ${b.total_count}</span>
            <span>已入库 ${b.completed_count}</span>
            <span>跳过 ${b.skipped_count}</span>
            ${b.failed_count ? `<span style="color:var(--err-text)">失败 ${b.failed_count}</span>` : ""}
            ${b.needs_human_count ? `<span style="color:var(--warn-text)">待人 ${b.needs_human_count}</span>` : ""}
          </div>
          <div class="inline-controls">
            ${canPause ? `<button class="btn btn-secondary btn-sm" type="button" data-batch-act="pause" data-batch-id="${escapeHtml(b.id)}">暂停</button>` : ""}
            ${canResume ? `<button class="btn btn-primary btn-sm" type="button" data-batch-act="resume" data-batch-id="${escapeHtml(b.id)}">继续</button>` : ""}
            ${canCancel ? `<button class="btn btn-ghost btn-sm" type="button" data-batch-act="cancel" data-batch-id="${escapeHtml(b.id)}">取消</button>` : ""}
          </div>
        </div>
      </div>
    `;
  }).join("");

  container.querySelectorAll("[data-batch-act]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const act = btn.dataset.batchAct;
      const bid = btn.dataset.batchId;
      try {
        await api(`/api/v1/batches/${bid}/${act}`, { method: "POST" });
        toast(`批次已执行：${act}`);
        refreshBatches();
      } catch (err) {
        toast(`操作失败：${err.message}`);
      }
    });
  });
}

async function refreshAgyStatus() {
  const data = await api("/api/v1/integrations/antigravity/status");
  state.agyStatus = data;
  $("bookmarklet-code").textContent = data.bookmarklet || "";
  renderAgyBox();
}

function updateCounters() {
  $("count-qa").textContent = state.qaSessions.length;
  $("count-library").textContent = state.items.length;
  const needsHuman = state.tasks.filter((t) => t.status === "needs_human").length;
  const pending = state.tasks.filter((t) => ["queued", "leased", "running"].includes(t.status)).length;
  const taskBadge = $("count-tasks");
  taskBadge.textContent = needsHuman > 0 ? `待人 ${needsHuman}` : pending;
  taskBadge.classList.toggle("is-alert", needsHuman > 0);
  const onlineWorkers = state.workers.filter((w) => w.is_alive).length;
  $("worker-summary").textContent = `${onlineWorkers} 个执行器在线`;
}

// --- Rendering ---
function formatAnswerWithCitations(markdown, qaId) {
  let html = escapeHtml(markdown || "");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\[(\d+)\]/g, (_, num) => {
    return `<button class="cite-chip" type="button" data-qa-id="${escapeHtml(qaId)}" data-cite-idx="${num}">[${num}]</button>`;
  });
  return html;
}

function renderQa() {
  const container = $("qa-list");
  if (!state.qaSessions.length) {
    container.innerHTML = `<div class="empty-state">还没有问答记录。先在上方输入问题，或到「录入知识」上传资料。</div>`;
    return;
  }
  container.innerHTML = state.qaSessions.map((qa) => {
    const engineLabel = qa.worker_info?.engine_used || qa.engine || "auto";
    const pidText = qa.worker_info?.worker_pid ? `PID ${qa.worker_info.worker_pid}` : "";
    const cites = (qa.citations || []).map((c) => {
      return `<button class="cite-chip" type="button" data-qa-id="${escapeHtml(qa.id)}" data-cite-idx="${c.index}">[${c.index}] ${escapeHtml(c.item_title)}</button>`;
    }).join("");
    return `
      <article class="card">
        <div class="card-head">
          <h3 class="qa-question">${escapeHtml(qa.question)}</h3>
          ${statusBadge(qa.status)}
        </div>
        <div class="qa-answer">${qa.answer_markdown ? formatAnswerWithCitations(qa.answer_markdown, qa.id) : `<span class="muted">任务执行中，完成后自动更新...</span>`}</div>
        ${cites ? `<div class="citation-row">${cites}</div>` : ""}
        <div class="meta-row">
          <span class="badge">${escapeHtml(engineLabel)}</span>
          ${pidText ? `<span>${escapeHtml(pidText)}</span>` : ""}
          <span>${escapeHtml(shortTime(qa.created_at))}</span>
        </div>
      </article>
    `;
  }).join("");

  container.querySelectorAll(".cite-chip").forEach((btn) => {
    btn.addEventListener("click", () => openCitationDrawer(btn.dataset.qaId, Number(btn.dataset.citeIdx)));
  });
}

function renderLibrary() {
  const grid = $("lib-grid");
  if (!state.items.length) {
    grid.innerHTML = `<div class="empty-state">知识库暂无内容，请前往「录入知识」上传文件、媒体或链接。</div>`;
    return;
  }
  grid.innerHTML = state.items.map((item) => {
    const thumb = item.has_thumb ? `<img class="item-thumb" src="${escapeHtml(item.thumb_url)}" alt="${escapeHtml(item.title)}" loading="lazy" />` : "";
    return `
      <article class="card item-card" data-item-id="${escapeHtml(item.id)}">
        ${thumb}
        <div class="item-card-top">
          <span class="item-title">${escapeHtml(item.title)}</span>
          ${statusBadge(item.status)}
        </div>
        <div class="clamp-2">${escapeHtml(item.summary || item.source_uri || "等待解析摘要")}</div>
        <div class="meta-row">
          <span class="badge">${escapeHtml(mediaLabel(item.media_kind))}</span>
          <span>${item.chunk_count} 切片</span>
          <span>${escapeHtml(shortTime(item.updated_at))}</span>
        </div>
      </article>
    `;
  }).join("");

  grid.querySelectorAll(".item-card").forEach((card) => {
    card.addEventListener("click", () => openItemDrawer(card.dataset.itemId));
  });
}

function renderSearchResults(data) {
  const box = $("lib-search-results");
  if (!data || !data.hits) {
    box.classList.add("is-hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("is-hidden");
  if (!data.hits.length) {
    box.innerHTML = `<div class="empty-state">未命中与「${escapeHtml(data.query)}」相关的片段。</div>`;
    return;
  }
  box.innerHTML = data.hits.map((h) => `
    <article class="card item-card" data-item-id="${escapeHtml(h.item_id)}">
      <div class="card-head">
        <strong>${escapeHtml(h.item_title)}</strong>
        <span class="badge badge-accent">${escapeHtml(h.match_reason)} · ${h.score}</span>
      </div>
      <div class="excerpt-box">${escapeHtml(h.verbatim_excerpt)}</div>
      <div class="meta-row">
        <span>定位: ${escapeHtml(h.locator || "正文")}</span>
        <span>${escapeHtml(mediaLabel(h.media_kind))}</span>
      </div>
    </article>
  `).join("");
  box.querySelectorAll(".item-card").forEach((el) => {
    el.addEventListener("click", () => openItemDrawer(el.dataset.itemId));
  });
}

function renderTasks() {
  const humanZone = $("needs-human-zone");
  const humanTasks = state.tasks.filter((t) => t.status === "needs_human");
  if (humanTasks.length) {
    humanZone.classList.remove("is-hidden");
    humanZone.innerHTML = humanTasks.map((t) => `
      <article class="card human-card">
        <div class="card-head">
          <h3>待人工确认：${escapeHtml(t.payload?.url || t.task_type)}</h3>
          ${statusBadge("needs_human")}
        </div>
        <div class="clamp-2">${escapeHtml(t.human_prompt || "需要完成登录或提供快照内容")}</div>
        <div class="composer-bar">
          <div class="inline-controls">
            <button class="btn btn-primary btn-sm" type="button" data-action="resume-agent" data-task-id="${escapeHtml(t.id)}">已完成登录，改派 Agent 采集</button>
            <button class="btn btn-secondary btn-sm" type="button" data-action="open-snapshot" data-task-id="${escapeHtml(t.id)}">改用快照粘贴导入</button>
          </div>
          <button class="btn btn-ghost btn-sm" type="button" data-action="cancel" data-task-id="${escapeHtml(t.id)}">取消</button>
        </div>
      </article>
    `).join("");
  } else {
    humanZone.classList.add("is-hidden");
    humanZone.innerHTML = "";
  }

  const list = $("task-list");
  if (!state.tasks.length) {
    list.innerHTML = `<div class="empty-state">当前没有任务记录。</div>`;
    return;
  }
  list.innerHTML = state.tasks.map((t) => {
    const canRetry = ["failed", "cancelled"].includes(t.status);
    const canCancel = ["queued", "leased", "running", "needs_human"].includes(t.status);
    const targetText = t.execution_target === "agent" ? "Agent" : t.execution_target === "local" ? "本地进程" : "任意";
    const subLabel = t.session_title || t.assigned_worker || "";
    const detailText = t.error_message || t.payload?.question || t.payload?.filename || t.payload?.url || "";
    return `
      <article class="card" style="padding:12px 14px;gap:8px;">
        <div class="card-head">
          <div>
            <strong>${escapeHtml(t.task_type)}</strong>
            <span class="muted">· ${escapeHtml(t.id)}</span>
          </div>
          <div class="inline-controls">
            <span class="badge">${escapeHtml(targetText)}</span>
            ${statusBadge(t.status)}
          </div>
        </div>
        ${detailText ? `<div class="clamp-2">${escapeHtml(detailText)}</div>` : ""}
        <div class="composer-bar">
          <div class="meta-row">
            ${subLabel ? `<span>执行者: ${escapeHtml(subLabel)}</span>` : ""}
            <span>重试: ${t.attempts}/${t.max_attempts}</span>
            <span>${escapeHtml(shortTime(t.created_at))}</span>
          </div>
          <div class="inline-controls">
            ${canRetry ? `<button class="btn btn-secondary btn-sm" type="button" data-action="retry" data-task-id="${escapeHtml(t.id)}">重试</button>` : ""}
            ${canCancel ? `<button class="btn btn-ghost btn-sm" type="button" data-action="cancel" data-task-id="${escapeHtml(t.id)}">取消</button>` : ""}
          </div>
        </div>
      </article>
    `;
  }).join("");

  document.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => handleTaskAction(btn.dataset.action, btn.dataset.taskId));
  });
}

function renderWorkers() {
  const online = state.workers.filter((w) => w.is_alive).length;
  $("workers-summary").textContent = `进程池与 Antigravity 隔离状态（${online}/${state.workers.length} 在线，点击展开）`;
  const list = $("worker-list");
  if (!state.workers.length) {
    list.innerHTML = `<div class="muted">暂无已注册执行器</div>`;
    return;
  }
  list.innerHTML = state.workers.map((w) => {
    const pids = w.metadata?.child_pids?.length ? `子进程 PID: ${w.metadata.child_pids.join(", ")}` : (w.pid ? `PID ${w.pid}` : "");
    return `
      <div class="worker-card">
        <div class="card-head">
          <strong>${escapeHtml(w.worker_name)}</strong>
          ${statusBadge(w.is_alive ? w.status : "offline")}
        </div>
        <div class="muted">并发上限: ${w.max_concurrency} · 角色: ${escapeHtml(w.role)}</div>
        ${pids ? `<div class="muted">${escapeHtml(pids)}</div>` : ""}
      </div>
    `;
  }).join("");
}

function renderAgyBox() {
  const box = $("agy-status-box");
  if (!state.agyStatus) return;
  const s = state.agyStatus;
  box.innerHTML = `
    <div class="worker-card" style="margin-top:8px;">
      <div class="card-head">
        <strong>Antigravity 会话隔离</strong>
        ${statusBadge(s.bridge_online ? "online" : "disconnected")}
      </div>
      <div class="muted">消费会话 (${escapeHtml(s.work_role)}): ${escapeHtml(s.coordinator_conversation_id || "未注册")}</div>
      <div class="muted">开发会话 (${escapeHtml(s.dev_role)}): ${escapeHtml(s.dev_conversation_id || "未注册")}（Hook 隔离已启用）</div>
      <div class="muted">并发子会话上限: ${s.max_agent_sessions}</div>
    </div>
  `;
}

// --- Drawers & Actions ---
function openDrawer(title, subtitle, bodyHtml) {
  $("drawer-title").textContent = title;
  $("drawer-subtitle").textContent = subtitle || "";
  $("drawer-body").innerHTML = bodyHtml;
  $("detail-drawer").classList.remove("is-hidden");
}

function closeDrawer() {
  $("detail-drawer").classList.add("is-hidden");
}

async function openCitationDrawer(qaId, citeIndex) {
  const qa = state.qaSessions.find((q) => q.id === qaId);
  if (!qa) return;
  const c = (qa.citations || []).find((x) => Number(x.index) === citeIndex);
  if (!c) return;
  const body = `
    <div class="meta-row">
      <span class="badge badge-accent">引用 [${c.index}]</span>
      <span class="badge">${escapeHtml(c.locator || "正文")}</span>
      <span>相关度 ${c.score}</span>
    </div>
    <div class="excerpt-box">${escapeHtml(c.verbatim_excerpt)}</div>
    <div class="muted">来源: ${escapeHtml(c.source_uri || c.item_title)}</div>
    <button class="btn btn-primary btn-sm" id="drawer-open-item" type="button">打开完整原件与切片</button>
  `;
  openDrawer(c.item_title, `逐字原文溯源 · ${c.locator || "正文"}`, body);
  $("drawer-open-item").addEventListener("click", () => openItemDrawer(c.item_id));
}

async function openItemDrawer(itemId) {
  try {
    const data = await api(`/api/v1/items/${itemId}`);
    const item = data.item;
    let mediaHtml = "";
    if (item.has_blob && item.media_kind === "image") {
      mediaHtml = `<div class="media-preview"><img src="${escapeHtml(item.raw_url)}" alt="${escapeHtml(item.title)}" /></div>`;
    } else if (item.has_blob && item.media_kind === "audio") {
      mediaHtml = `<div class="media-preview"><audio controls src="${escapeHtml(item.raw_url)}"></audio></div>`;
    } else if (item.has_blob && item.media_kind === "video") {
      mediaHtml = `<div class="media-preview"><video controls src="${escapeHtml(item.raw_url)}"></video></div>`;
    }
    const chunksHtml = (item.chunks || []).slice(0, 12).map((ch) => `
      <div class="excerpt-box">
        <div class="muted" style="margin-bottom:4px;">${escapeHtml(ch.locator || `#${ch.chunk_index}`)} · ${escapeHtml(ch.heading || "")}</div>
        ${escapeHtml(ch.content)}
      </div>
    `).join("") || `<div class="muted">暂无文本切片</div>`;
    const body = `
      <div class="meta-row">
        ${statusBadge(item.status)}
        <span class="badge">${escapeHtml(mediaLabel(item.media_kind))}</span>
        <span>${item.chunk_count} 切片</span>
      </div>
      ${mediaHtml}
      ${item.source_uri ? `<div class="muted">来源: ${escapeHtml(item.source_uri)}</div>` : ""}
      ${item.has_blob ? `<a class="btn btn-secondary btn-sm" href="${escapeHtml(item.raw_url)}" target="_blank" rel="noopener">下载/查看原件</a>` : ""}
      <div class="inline-controls">
        <button class="btn btn-secondary btn-sm" id="drawer-reindex-btn" type="button">重新索引</button>
        <button class="btn btn-danger btn-sm" id="drawer-delete-btn" type="button">删除条目</button>
      </div>
      <h3>切片内容</h3>
      <div class="stack-list">${chunksHtml}</div>
    `;
    openDrawer(item.title, shortTime(item.updated_at), body);
    $("drawer-reindex-btn").addEventListener("click", async () => {
      await api(`/api/v1/items/${item.id}/reindex`, { method: "POST" });
      toast("已入队重新索引任务");
    });
    $("drawer-delete-btn").addEventListener("click", async () => {
      await api(`/api/v1/items/${item.id}`, { method: "DELETE" });
      closeDrawer();
      toast("已删除条目");
      refreshItems();
    });
  } catch (err) {
    toast(`加载失败：${err.message}`);
  }
}

async function handleTaskAction(action, taskId) {
  try {
    if (action === "retry") {
      await api(`/api/v1/tasks/${taskId}/retry`, { method: "POST" });
      toast("已重新入队");
    } else if (action === "cancel") {
      await api(`/api/v1/tasks/${taskId}/cancel`, { method: "POST" });
      toast("任务已取消");
    } else if (action === "resume-agent") {
      await api(`/api/v1/tasks/${taskId}/resume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ capture_mode: "agent_browser", note: "User completed login" }),
      });
      toast("已改派 Agent 浏览器采集");
    } else if (action === "open-snapshot") {
      $("snapshot-task-id").value = taskId;
      $("snapshot-title").value = "";
      $("snapshot-content").value = "";
      $("snapshot-feedback").textContent = "";
      $("snapshot-modal").classList.remove("is-hidden");
    }
    refreshTasks();
  } catch (err) {
    toast(`操作失败：${err.message}`);
  }
}

// --- Event Listeners ---
function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchIngestMode(btn.dataset.ingest));
  });
  $("drawer-close").addEventListener("click", closeDrawer);

  // Q&A form
  $("qa-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const question = $("qa-question").value.trim();
    if (!question) return;
    $("qa-submit").disabled = true;
    try {
      await api("/api/v1/qa", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          collection_id: $("qa-collection").value || null,
          engine: $("qa-engine").value,
        }),
      });
      $("qa-question").value = "";
      toast("问题已入队处理");
      await refreshQa();
    } catch (err) {
      toast(`提问失败：${err.message}`);
    } finally {
      $("qa-submit").disabled = false;
    }
  });

  // Library search & filters
  const runSearch = async () => {
    const q = $("lib-search").value.trim();
    if (!q) {
      renderSearchResults(null);
      return;
    }
    const params = new URLSearchParams({ q, limit: "12" });
    if ($("lib-collection").value) params.set("collection_id", $("lib-collection").value);
    if ($("lib-media").value) params.set("media_kind", $("lib-media").value);
    if ($("lib-status").value) params.set("status", $("lib-status").value);
    try {
      const data = await api(`/api/v1/search?${params.toString()}`);
      renderSearchResults(data);
    } catch (err) {
      toast(`检索失败：${err.message}`);
    }
  };
  $("lib-search-btn").addEventListener("click", runSearch);
  $("lib-search").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runSearch();
    }
  });
  $("lib-clear-btn").addEventListener("click", () => {
    $("lib-search").value = "";
    renderSearchResults(null);
  });
  ["lib-collection", "lib-media", "lib-status"].forEach((id) => {
    $(id).addEventListener("change", refreshItems);
  });
  $("task-filter-status").addEventListener("change", refreshTasks);

  // File upload dropzone
  const fileInput = $("file-input");
  const dropzone = $("file-dropzone");
  const updateFileLabel = (files) => {
    state.selectedFiles = Array.from(files || []);
    $("file-drop-title").textContent = state.selectedFiles.length
      ? `已选择 ${state.selectedFiles.length} 个文件`
      : "点击选择或拖入文件与媒体";
  };
  fileInput.addEventListener("change", () => updateFileLabel(fileInput.files));
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("is-dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("is-dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("is-dragover");
    updateFileLabel(e.dataTransfer.files);
  });
  $("form-ingest-file").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedFiles.length) {
      $("file-feedback").textContent = "请先选择至少一个文件";
      return;
    }
    const fd = new FormData();
    state.selectedFiles.forEach((f) => fd.append("files", f));
    fd.append("collection_id", $("file-collection").value || "default");
    fd.append("tags", $("file-tags").value || "");
    $("file-submit").disabled = true;
    try {
      const data = await api("/api/v1/items/upload", { method: "POST", body: fd });
      $("file-feedback").textContent = `已上传 ${data.items.length} 个文件并入队解析`;
      fileInput.value = "";
      updateFileLabel([]);
      toast("文件已入队解析");
      refreshItems();
      refreshTasks();
    } catch (err) {
      $("file-feedback").textContent = err.message;
    } finally {
      $("file-submit").disabled = false;
    }
  });

  // Bulk directory import
  $("bulk-dir-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dirPath = $("bulk-dir-path").value.trim();
    if (!dirPath) return;
    const tags = $("bulk-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    const exts = $("bulk-dir-exts").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    $("bulk-dir-submit").disabled = true;
    try {
      const data = await api("/api/v1/batches/directory", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          directory_path: dirPath,
          collection_id: $("bulk-collection").value || "default",
          recursive: $("bulk-dir-recursive").checked,
          skip_duplicates: $("bulk-dir-skip-dup").checked,
          link_mode: $("bulk-dir-ref").checked ? "reference" : "copy",
          extensions: exts.length ? exts : null,
          tags,
        }),
      });
      $("bulk-dir-feedback").textContent = `批次 ${data.batch.id} 已启动后台扫描（不阻塞检索与问答）`;
      toast("后台批量导入已启动");
      refreshBatches();
    } catch (err) {
      $("bulk-dir-feedback").textContent = err.message;
    } finally {
      $("bulk-dir-submit").disabled = false;
    }
  });

  // Bulk browser folder chunked upload (10 files per slice)
  $("bulk-folder-input").addEventListener("change", () => {
    state.selectedFolderFiles = Array.from($("bulk-folder-input").files || []);
    $("bulk-folder-label").textContent = state.selectedFolderFiles.length
      ? `已选 ${state.selectedFolderFiles.length} 个文件`
      : "未选择文件夹";
  });
  $("bulk-folder-submit").addEventListener("click", async () => {
    const files = state.selectedFolderFiles;
    if (!files.length) {
      $("bulk-folder-feedback").textContent = "请先选择一个文件夹";
      return;
    }
    $("bulk-folder-submit").disabled = true;
    try {
      const tags = $("bulk-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const initData = await api("/api/v1/batches/upload/init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: `浏览器文件夹上传 (${files.length} 个文件)`,
          collection_id: $("bulk-collection").value || "default",
          expected_files: files.length,
          tags,
        }),
      });
      const bid = initData.batch.id;
      let sent = 0;
      const chunkSize = 10;
      for (let i = 0; i < files.length; i += chunkSize) {
        const fd = new FormData();
        files.slice(i, i + chunkSize).forEach((f) => fd.append("files", f));
        await api(`/api/v1/batches/${bid}/upload`, { method: "POST", body: fd });
        sent += Math.min(chunkSize, files.length - i);
        $("bulk-folder-feedback").textContent = `已分批上传 ${sent}/${files.length}（后台并行解析中）`;
      }
      await api(`/api/v1/batches/${bid}/finalize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ total_count: files.length }),
      });
      $("bulk-folder-input").value = "";
      state.selectedFolderFiles = [];
      $("bulk-folder-label").textContent = "未选择文件夹";
      toast("文件夹上传完成，后台继续解析");
      refreshBatches();
    } catch (err) {
      $("bulk-folder-feedback").textContent = err.message;
    } finally {
      $("bulk-folder-submit").disabled = false;
    }
  });

  // Bulk URL import
  $("bulk-urls-submit").addEventListener("click", async () => {
    const urls = $("bulk-urls-input").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!urls.length) {
      $("bulk-urls-feedback").textContent = "请输入至少一条 URL";
      return;
    }
    try {
      const data = await api("/api/v1/batches/urls", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          urls,
          collection_id: $("bulk-collection").value || "default",
          capture_mode: $("bulk-urls-mode").value,
        }),
      });
      $("bulk-urls-input").value = "";
      $("bulk-urls-feedback").textContent = `已创建批次 ${data.batch.id}（${data.batch.total_count} 条链接）`;
      toast("批量链接已入队");
      refreshBatches();
    } catch (err) {
      $("bulk-urls-feedback").textContent = err.message;
    }
  });

  $("bulk-refresh-btn").addEventListener("click", refreshBatches);

  // URL form
  $("form-ingest-url").addEventListener("submit", async (e) => {
    e.preventDefault();
    let customHeaders = {};
    const rawHeaders = $("url-headers").value.trim();
    if (rawHeaders) {
      try {
        customHeaders = JSON.parse(rawHeaders);
      } catch {
        $("url-feedback").textContent = "自定义请求头必须是合法 JSON";
        return;
      }
    }
    const tags = $("url-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    $("url-submit").disabled = true;
    try {
      await api("/api/v1/items/url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: $("url-input").value.trim(),
          title: $("url-title").value.trim(),
          capture_mode: $("url-mode").value,
          custom_headers: customHeaders,
          tags,
        }),
      });
      $("url-input").value = "";
      $("url-title").value = "";
      $("url-headers").value = "";
      $("url-feedback").textContent = "链接已加入采集队列";
      toast("链接采集任务已入队");
      refreshItems();
      refreshTasks();
    } catch (err) {
      $("url-feedback").textContent = err.message;
    } finally {
      $("url-submit").disabled = false;
    }
  });

  // Clip form
  $("form-ingest-clip").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("clip-submit").disabled = true;
    try {
      await api("/api/v1/items/note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: $("clip-title").value.trim(),
          source_uri: $("clip-uri").value.trim(),
          content: $("clip-content").value.trim(),
          source_type: "clip",
          tags: ["clip"],
        }),
      });
      $("clip-title").value = "";
      $("clip-uri").value = "";
      $("clip-content").value = "";
      $("clip-feedback").textContent = "快照已入库并建立索引";
      toast("快照已保存");
      refreshItems();
    } catch (err) {
      $("clip-feedback").textContent = err.message;
    } finally {
      $("clip-submit").disabled = false;
    }
  });

  $("copy-bookmarklet-btn").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("bookmarklet-code").textContent);
      toast("已复制 Bookmarklet");
    } catch {
      toast("复制失败，请手动选中脚本");
    }
  });

  // Note form
  $("form-ingest-note").addEventListener("submit", async (e) => {
    e.preventDefault();
    const tags = $("note-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    $("note-submit").disabled = true;
    try {
      await api("/api/v1/items/note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: $("note-title").value.trim(),
          collection_id: $("note-collection").value || "default",
          content: $("note-content").value.trim(),
          source_type: "note",
          tags,
        }),
      });
      $("note-title").value = "";
      $("note-content").value = "";
      $("note-tags").value = "";
      $("note-feedback").textContent = "笔记已保存并建立索引";
      toast("笔记已入库");
      refreshItems();
      refreshCollections();
    } catch (err) {
      $("note-feedback").textContent = err.message;
    } finally {
      $("note-submit").disabled = false;
    }
  });

  // Snapshot modal
  $("snapshot-cancel").addEventListener("click", () => $("snapshot-modal").classList.add("is-hidden"));
  $("snapshot-submit").addEventListener("click", async () => {
    const taskId = $("snapshot-task-id").value;
    const content = $("snapshot-content").value.trim();
    if (!content) {
      $("snapshot-feedback").textContent = "请输入正文内容";
      return;
    }
    try {
      await api(`/api/v1/tasks/${taskId}/resume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          override_title: $("snapshot-title").value.trim() || null,
          override_content: content,
        }),
      });
      $("snapshot-modal").classList.add("is-hidden");
      toast("已通过快照完成入库");
      refreshTasks();
      refreshItems();
    } catch (err) {
      $("snapshot-feedback").textContent = err.message;
    }
  });
}

// --- Live SSE ---
function connectSse() {
  const es = new EventSource("/api/v1/events/stream");
  es.onopen = () => {
    $("sse-dot").className = "status-dot is-online";
    $("sse-label").textContent = "实时已连接";
  };
  es.onerror = () => {
    $("sse-dot").className = "status-dot is-error";
    $("sse-label").textContent = "重连中";
  };
  ["task.created", "task.updated"].forEach((ev) => {
    es.addEventListener(ev, () => scheduleRefresh("tasks", refreshTasks));
  });
  ["item.updated", "item.deleted"].forEach((ev) => {
    es.addEventListener(ev, () => {
      scheduleRefresh("items", () => {
        refreshItems();
        refreshCollections();
      });
    });
  });
  es.addEventListener("batch.updated", () => scheduleRefresh("batches", refreshBatches, 300));
  es.addEventListener("qa.updated", () => refreshQa());
  es.addEventListener("worker.updated", () => {
    scheduleRefresh("workers", () => {
      refreshWorkers();
      refreshAgyStatus();
    });
  });
}

// --- Bootstrap ---
async function init() {
  bindEvents();
  try {
    await Promise.all([
      refreshCollections(),
      refreshItems(),
      refreshQa(),
      refreshTasks(),
      refreshWorkers(),
      refreshBatches(),
      refreshAgyStatus(),
    ]);
  } catch (err) {
    toast(`初始化异常：${err.message}`);
  }
  connectSse();
}

init();
