(function () {
  "use strict";
  const B = window.WXC_TEAM_BRIDGE;
  if (!B) return;
  const $ = id => document.getElementById(id);
  const esc = B.escapeXml;
  const ACTIVE = ["queued", "downloading", "checking", "transcribing", "polishing"];
  let identity = {role: "", name: "", accounts: []};
  let leaderUrl = "";
  let preItems = [];
  let submittedRecords = [];
  let submittedFilter = "all";
  let teamPane = "pre";
  let teamBusy = false;
  let pendingAdds = [];
  let pendingUploadIds = [];
  let profileAccounts = [];
  let seenResults = new Set();
  let newResults = [];
  let pendingUploadCount = 0;
  const selected = new Set();
  const preIds = new Set();
  const listHtmlCache = new Map();

  function pageError(message = "") {
    $("team-page-error").textContent = message;
    $("team-page-error").hidden = !message;
  }

  function identityError(message = "") {
    $("team-identity-error").textContent = message;
    $("team-identity-error").hidden = !message;
  }

  function hasProfile() {
    return identity.role === "colleague" && identity.name && Array.isArray(identity.accounts) && identity.accounts.length;
  }

  function identityText() {
    if (identity.role === "leader") return "领导";
    if (!identity.role) return "还没填写资料";
    return `${identity.name} · ${(identity.accounts || []).join("、")}`;
  }

  function renderProfileChips() {
    $("team-account-box").querySelectorAll(".kw-chip").forEach(chip => chip.remove());
    profileAccounts.forEach((account, index) => {
      const chip = document.createElement("span");
      chip.className = "kw-chip";
      chip.innerHTML = `<span class="kw-chip-dot"></span>${esc(account)}<button type="button" data-team-account-remove="${index}" aria-label="删除 ${esc(account)}">×</button>`;
      $("team-account-box").insertBefore(chip, $("team-account-input"));
    });
  }

  function showIdentity() {
    identityError();
    $("team-profile-name").value = identity.name || "";
    profileAccounts = [...(identity.accounts || [])];
    renderProfileChips();
    $("team-account-input").value = "";
    $("team-identity-modal").classList.add("open");
    setTimeout(() => {
      const modal = $("team-identity-modal");
      if (!modal.classList.contains("open") || modal.contains(document.activeElement)) return;
      $(identity.name ? "team-account-input" : "team-profile-name").focus();
    }, 50);
  }

  function closeIdentity() {
    $("team-identity-modal").classList.remove("open");
  }

  function addAccount() {
    const input = $("team-account-input");
    const account = input.value.trim();
    if (!account) return false;
    if (account.length > 20) { identityError("账号名字最多 20 个字。"); return false; }
    if (profileAccounts.some(item => item.toLowerCase() === account.toLowerCase())) { identityError("这个账号已经填过了。"); return false; }
    if (profileAccounts.length >= 20) { identityError("负责的账号最多填 20 个。"); return false; }
    identityError();
    profileAccounts.push(account);
    input.value = "";
    renderProfileChips();
    input.focus();
    return true;
  }

  async function loadConfig() {
    const config = await B.helperRequest("team/config");
    identity = {accounts: [], ...(config.identity || {})};
    leaderUrl = config.leaderUrl || "";
    $("team-identity-label").textContent = identityText();
    return config;
  }

  async function reloadConfig() {
    const config = await loadConfig();
    loadSeenResults();
    if (B.state.tab === "keywords") B.renderKeywordsTab();
    if (B.state.tab === "bloggers") B.renderBloggersTab();
    if (hasProfile()) await refreshTeam(false);
    return config;
  }

  function openLeader() {
    if (!leaderUrl) { B.showToast("还没有公共电脑地址，请联系维护的人"); return; }
    window.open(leaderUrl, "_blank", "noopener");
  }

  async function openTeam() {
    if (identity.role === "leader") { openLeader(); renderTeam(); return; }
    if (!hasProfile()) showIdentity();
    renderTeam();
    if (hasProfile()) await refreshTeam();
  }

  async function saveProfile(event) {
    event.preventDefault();
    if ($("team-account-input").value.trim() && !addAccount()) return;
    const name = $("team-profile-name").value.trim();
    if (!name) { identityError("请填写你的名字。"); return; }
    if (name.length > 20) { identityError("名字最多 20 个字。"); return; }
    if (!profileAccounts.length) { identityError("请至少填写一个负责的账号。"); return; }
    $("team-profile-save-btn").disabled = true;
    try {
      const path = hasProfile() ? "team/profile" : "team/identity/colleague";
      const config = await B.helperRequest(path, {data: {name, accounts: profileAccounts}, ms: 8000});
      identity = {accounts: [], ...(config.identity || {})};
      closeIdentity();
      loadSeenResults();
      await refreshTeam();
      await processPendingAdds();
    } catch (error) {
      identityError(error.message || "保存失败，请重试。");
    } finally {
      $("team-profile-save-btn").disabled = false;
    }
  }

  function workPayload(work) {
    const result = {};
    for (const key of ["id", "date", "published", "blogger", "bloggerUsername", "desc", "shortTitle", "title", "coverUrl"]) {
      if (work[key] !== undefined && work[key] !== null) result[key] = String(work[key]);
    }
    for (const key of ["forward", "fav", "like", "comment", "duration"]) {
      if (typeof work[key] === "number") result[key] = work[key];
      else if (work[key] === null) result[key] = null;
    }
    result.duration = typeof work.duration === "number" ? work.duration : 0;
    for (const key of ["tags", "keywords"]) result[key] = Array.isArray(work[key]) ? work[key].map(String) : [];
    result.hitCount = Number.isInteger(work.hitCount) ? work.hitCount : result.keywords.length;
    return result;
  }

  async function addToPreselection(id, tab) {
    if (!hasProfile()) {
      if (identity.role !== "leader") {
        pendingAdds.push({id, tab});
        showIdentity();
      }
      return;
    }
    const source = tab === "bloggers" ? B.livePoolResult : B.liveResult;
    const work = source.rows.find(item => String(item.id) === String(id));
    if (!work) { B.showToast("没找到这条作品，请刷新后再试"); return; }
    if (preIds.has(String(id))) return;
    try {
      const result = await B.helperRequest("team/preselection/add", {
        data: {
          work: workPayload(work), radarFolder: source.radarFolder || "", account: identity.accounts[0],
          ...(source.radarFolder ? {} : {jobId: source.id}),
        }, ms: 8000,
      });
      source.radarFolder = result.radarFolder || result.item?.radarFolder || source.radarFolder;
      preIds.add(String(id));
      if (tab === "keywords") B.renderKeywordsTab();
      else if (tab === "bloggers") B.renderBloggersTab();
      await refreshTeam(false);
      if (!result.added) B.showToast("这条已在预选里");
    } catch (error) {
      B.showToast(error.message || "加入预选失败，请重试");
    }
  }

  async function processPendingAdds() {
    const pending = pendingAdds.splice(0);
    for (const item of pending) await addToPreselection(item.id, item.tab);
    await refreshTeam();
    if (B.state.tab === "keywords") B.renderKeywordsTab();
    if (B.state.tab === "bloggers") B.renderBloggersTab();
  }

  function renderAddButton(work, tab) {
    if (identity.role === "leader") return "";
    const exists = preIds.has(String(work.id));
    return `<span class="team-add-action"><button type="button" class="btn btn-xs${exists ? " btn-done" : ""}" data-team-add="${esc(work.id)}" data-team-source="${esc(tab)}"${exists ? " disabled" : ""}><svg class="team-add-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>${exists ? "已在预选" : "加入预选"}</button></span>`;
  }

  function updateBulkButton() {}

  function metricHtml(work) {
    return `<dl class="team-metrics">${[["转发", "forward"], ["红心", "fav"], ["点赞", "like"], ["评论", "comment"]].map(([label, key]) => `<div class="team-metric"><dt>${label}</dt><dd>${esc(work[key] ?? "—")}</dd></div>`).join("")}</dl>`;
  }

  function remoteBlock(item) {
    return ["own_rejected", "own_duplicate", "other_duplicate"].includes(item.remote?.state) ? item.remote : null;
  }

  function liveTask(item) {
    return item.taskKey ? B.getLiveTaskByKey(item.taskKey) : null;
  }

  function taskStep(item) {
    return liveTask(item)?.step || item.taskStep || "";
  }

  function taskProgress(item) {
    const live = liveTask(item);
    if (live && Number.isFinite(Number(live.progress))) return Number(live.progress);
    if (taskStep(item) === "done") return 100;
    if (taskStep(item) === "polishing") return 90;
    if (["transcribing", "checking"].includes(taskStep(item))) return 60;
    return 0;
  }

  function canUpload(item) {
    return ["ready", "failed"].includes(item.uploadStatus) && !remoteBlock(item) && !ACTIVE.includes(taskStep(item));
  }

  function canScript(item) {
    return !item.hasScript && !ACTIVE.includes(taskStep(item)) && !remoteBlock(item) && item.uploadStatus !== "submitted";
  }

  function stepHtml(label, state, percent = 0) {
    const cls = state === "done" ? "done" : state === "active" ? "active" : state === "failed" ? "failed" : "waiting";
    const pct = state === "done" ? 100 : state === "active" ? Math.max(0, Math.min(100, Math.round(percent))) : 0;
    const valText = state === "done" ? "✓" : state === "failed" ? "失败" : `${pct}%`;
    return `<div class="team-progress-row ${cls}"><span class="team-progress-label">${label}：</span><span class="team-progress-track"><span class="team-progress-fill" style="width:${pct}%"></span></span><span class="team-progress-val">${valText}</span></div>`;
  }

  function renderTeamThumbs(item, pane) {
    const work = item.work || {};
    const id = String(work.id || "");
    const live = liveTask(item) || (B.getLiveTask ? B.getLiveTask(id, item.radarFolder || "") : null);
    const hasVideo = Boolean(item.hasVideo || live?.files?.["视频"]);
    const frameUrl = item.frameUrl || live?.frameUrl || "";
    const framePath = item.framePath || live?.files?.["视频画面"] || "";
    const durationHtml = work.duration ? `<span class="team-cover-duration">${B.durationText(work.duration)}</span>` : "";
    const coverImg = `<span class="v-thumb-img${work.coverUrl ? "" : " is-empty"}" data-empty="无封面">${work.coverUrl ? `<img src="${esc(work.coverUrl)}" alt="" loading="lazy" onerror="this.parentNode.classList.add('is-empty');this.remove()">` : ""}${durationHtml}</span>`;
    const coverBtn = `<button type="button" class="v-thumb" data-team-preview="${esc(id)}" data-team-pane="${pane}" aria-label="查看作品详情"><span class="v-thumb-label">封面</span>${coverImg}</button>`;
    if (!hasVideo) return `<div class="v-thumbs">${coverBtn}</div>`;
    const frameImg = `<span class="v-thumb-img is-ready${frameUrl ? "" : " is-empty"}" data-empty="播放">${frameUrl ? `<img src="${esc(frameUrl)}"${framePath ? ` data-frame-path="${esc(framePath)}"` : ""} alt="" loading="lazy">` : ""}<span class="v-thumb-play"></span></span>`;
    const frameBtn = `<button type="button" class="v-thumb" data-team-preview="${esc(id)}" data-team-pane="${pane}" data-team-play="1" aria-label="播放视频"><span class="v-thumb-label">视频画面</span>${frameImg}</button>`;
    return `<div class="v-thumbs">${coverBtn}${frameBtn}</div>`;
  }

  function preRow(item) {
    const work = item.work || {};
    const id = String(work.id || "");
    const live = liveTask(item) || (B.getLiveTask ? B.getLiveTask(id, item.radarFolder || "") : null);
    const step = taskStep(item);
    const uploaded = item.uploadStatus === "submitted";
    const remote = remoteBlock(item);
    const blocked = remote?.state === "own_rejected" ? remote : (uploaded ? null : remote);
    const uploadBusy = ["queued", "processing", "uploading"].includes(item.uploadStatus);
    const hasVideo = Boolean(item.hasVideo || live?.files?.["视频"]);
    const hasScript = Boolean(item.hasScript || (live && (live.files?.["普通话稿"] || live.files?.["粤语逐字稿"])));
    const videoStepDone = hasVideo || ["transcribing", "polishing"].includes(step) || (step === "done" && hasScript);
    const scriptActive = ["transcribing", "polishing"].includes(step);
    const downloadActive = ["queued", "downloading", "checking"].includes(step) && !scriptActive;
    const uploadActive = item.uploadStatus === "uploading";
    const failed = item.uploadStatus === "failed" || step === "failed";
    const error = item.error || item.taskError || "";
    const title = work.shortTitle || work.title || String(work.desc || "作品").slice(0, 40);
    const editable = ["ready", "failed"].includes(item.uploadStatus);
    const account = (!editable || identity.accounts.includes(item.account))
      ? (item.account || identity.accounts[0])
      : identity.accounts[0];
    const accountHtml = (!editable || identity.accounts.length === 1)
      ? `<span class="team-account-static">给 ${esc(account)}</span>`
      : `<select class="team-account-select" data-team-account="${esc(id)}" aria-label="给哪个账号"${canUpload(item) ? "" : " disabled"}>${identity.accounts.map(name => `<option value="${esc(name)}"${name === account ? " selected" : ""}>给 ${esc(name)}</option>`).join("")}</select>`;
    const statusNote = failed && error
      ? `<div class="team-stage-error">${esc(error)}</div>`
      : blocked?.state === "own_rejected"
        ? `<div class="team-stage-error">${esc(blocked.message)}</div>`
        : uploaded
          ? '<div class="team-stage-note">已提交</div>'
          : blocked
            ? `<div class="team-stage-error">${esc(blocked.message)}</div>`
            : "";
    return `<div class="video-row team-row ${hasVideo ? "with-video" : "cover-only"}" data-team-row="${esc(id)}">
      <div class="v-select-cover"><input type="checkbox" class="row-check" data-team-select="${esc(id)}"${selected.has(id) ? " checked" : ""}${canUpload(item) ? "" : " disabled"} aria-label="选择这条预选">${renderTeamThumbs(item, "pre")}</div>
      <div class="v-main"><h3 class="team-leader-title" title="${esc(title)}">${esc(title)}</h3><div class="team-work-meta">${esc(work.blogger || "—")} · ${esc(work.date || "—")}</div><div class="team-account-line">${accountHtml}</div>${metricHtml(work)}</div>
      <div class="team-row-progress">
        <div class="team-progress-list">
          ${stepHtml("下载", videoStepDone ? "done" : downloadActive ? "active" : failed && !videoStepDone ? "failed" : "waiting", taskProgress(item))}
          ${stepHtml("出稿", hasScript ? "done" : scriptActive ? "active" : failed && !hasScript ? "failed" : "waiting", taskProgress(item))}
          ${stepHtml("上传", uploaded ? "done" : uploadActive ? "active" : failed ? "failed" : "waiting", uploaded ? 100 : 0)}
        </div>
        ${statusNote}
        <div class="v-actions team-pre-actions">
          ${hasScript ? `<button class="btn btn-xs btn-soft" data-team-preview="${esc(id)}" data-team-pane="pre" type="button">看口播稿</button>` : `<button class="btn btn-xs btn-soft" data-team-preview="${esc(id)}" data-team-pane="pre" type="button"${canScript(item) ? "" : " disabled"}>出口播稿</button>`}
          <button class="btn btn-xs" data-team-remove="${esc(id)}" type="button"${uploadBusy ? " disabled" : ""}>移出</button>
          <button class="btn btn-xs btn-primary" data-team-upload="${esc(id)}" type="button"${canUpload(item) ? "" : " disabled"}>${failed ? "重试" : "上传"}</button>
        </div>
      </div>
    </div>`;
  }

  function submittedRow(item) {
    const work = item.work || {};
    const title = work.shortTitle || work.title || String(work.desc || "作品").slice(0, 40);
    const labels = {pending: "待审批", confirmed: "已通过", rejected: "已驳回"};
    const live = liveTask(item) || (B.getLiveTask ? B.getLiveTask(String(work.id || ""), item.radarFolder || "") : null);
    const hasVideo = Boolean(item.hasVideo || live?.files?.["视频"]);
    return `<div class="video-row team-row ${hasVideo ? "with-video" : "cover-only"}"><div class="v-select-cover">${renderTeamThumbs(item, "submitted")}</div>
      <div class="v-main"><h3 class="team-leader-title" title="${esc(title)}">${esc(title)}</h3><div class="team-work-meta">给 ${esc(item.account || "—")} · ${esc(String(item.submittedAt || "").replace("T", " ").slice(0, 16))}</div>${item.reason ? `<div class="team-reason">驳回原因：${esc(item.reason)}</div>` : ""}</div>
      <div class="v-metrics">${metricHtml(work)}<div class="team-submitted-actions">${item.hasScript ? `<button class="btn btn-xs btn-soft" data-team-preview="${esc(work.id)}" data-team-pane="submitted" type="button">看口播稿</button>` : ""}<span class="team-status ${esc(item.status)}">${labels[item.status]}</span></div></div></div>`;
  }

  function setListHtml(id, html) {
    if (listHtmlCache.get(id) === html) return;
    listHtmlCache.set(id, html);
    $(id).innerHTML = html;
  }

  function preControlActive() {
    const active = document.activeElement;
    return Boolean(active && $("team-pre-list").contains(active) && active.matches("input, select, textarea"));
  }

  function renderTeam() {
    $("team-identity-label").textContent = identityText();
    $("team-pre-tab").classList.toggle("is-current", teamPane === "pre");
    $("team-submitted-tab").classList.toggle("is-current", teamPane === "submitted");
    $("team-pre-pane").hidden = teamPane !== "pre";
    $("team-submitted-pane").hidden = teamPane !== "submitted";
    if (!hasProfile()) {
      setListHtml("team-pre-list", B.emptyStateHtml("users", identity.role === "leader" ? "领导审批在公共页面" : "先填写你的资料", identity.role === "leader" ? "点上方团队选题会打开领导页面。" : "填名字和负责账号后就能加入预选。"));
      setListHtml("team-submitted-list", "");
      return;
    }
    setListHtml("team-pre-list", preItems.length ? preItems.map(preRow).join("") : B.emptyStateHtml("search", "还没有预选的视频", "去关键词结果或博主池作品里点「加入预选」。", '<button class="btn btn-primary" data-team-go-keywords type="button">去搜视频</button>'));
    const visible = submittedRecords.filter(item => submittedFilter === "all" || item.status === submittedFilter);
    setListHtml("team-submitted-list", visible.length ? visible.map(submittedRow).join("") : B.emptyStateHtml("search", "还没有这类提交", "领导处理后，几秒内会在这里更新。"));
    const counts = Object.fromEntries(["all", "pending", "confirmed", "rejected"].map(key => [key, key === "all" ? submittedRecords.length : submittedRecords.filter(item => item.status === key).length]));
    const labels = {all: "全部", pending: "待审批", confirmed: "已通过", rejected: "已驳回"};
    document.querySelectorAll("[data-team-submitted-filter]").forEach(button => {
      const key = button.dataset.teamSubmittedFilter;
      button.classList.toggle("active", key === submittedFilter);
      button.textContent = `${labels[key]} ${counts[key]}`;
    });
    const uploadable = preItems.filter(canUpload);
    const selectedCount = uploadable.filter(item => selected.has(String(item.work.id))).length;
    $("team-upload-selected-btn").disabled = selectedCount === 0;
    $("team-upload-selected-btn").textContent = `上传选中（${selectedCount}）`;
    $("team-select-all").checked = uploadable.length > 0 && uploadable.every(item => selected.has(String(item.work.id)));
  }

  function updateCounts() {
    $("nav-team-count").textContent = newResults.length || pendingUploadCount;
    $("team-pre-count").textContent = preItems.length;
    $("team-submitted-count").textContent = `${submittedRecords.length}${newResults.length ? ` · 新 ${newResults.length}` : ""}`;
  }

  function seenKey() {
    return `wxc-team-seen-results:${location.origin}:${identity.name}`;
  }

  function loadSeenResults() {
    try { seenResults = new Set(JSON.parse(localStorage.getItem(seenKey()) || "[]")); }
    catch { seenResults = new Set(); }
  }

  function updateNewResults() {
    newResults = submittedRecords.filter(item => item.status !== "pending" && !seenResults.has(item.id));
  }

  function markSubmittedRead() {
    submittedRecords.filter(item => item.status !== "pending").forEach(item => seenResults.add(item.id));
    try { localStorage.setItem(seenKey(), JSON.stringify([...seenResults])); } catch {}
    newResults = [];
    updateCounts();
  }

  async function refreshTeam(showErrors = true) {
    if (teamBusy || !hasProfile() || preControlActive()) return;
    teamBusy = true;
    try {
      const [pre, submitted] = await Promise.all([
        B.helperRequest("team/preselection", {ms: 12000}), B.helperRequest("team/submissions", {ms: 12000}),
      ]);
      preItems = pre.items || [];
      submittedRecords = submitted.records || [];
      pendingUploadCount = pre.pendingUpload || 0;
      preIds.clear();
      preItems.forEach(item => preIds.add(String(item.work.id)));
      if (B.state.tab === "team" && teamPane === "submitted") {
        markSubmittedRead();
      } else {
        updateNewResults();
        updateCounts();
      }
      pageError();
      renderTeam();
      B.syncOpenVideoPreview?.();
    } catch (error) {
      if (showErrors) pageError(error.message || "团队选题暂时连不上，请稍后重试。");
    } finally { teamBusy = false; }
  }

  async function beginUpload(ids) {
    if (!ids.length) return;
    await B.helperRequest("team/uploads/begin", {data: {ids}, ms: 12000});
    await B.refreshLiveTasks();
    await refreshTeam();
  }

  async function submitGroup(ids, radarFolder, autoUpload) {
    try {
      const plan = await B.helperRequest("tasks/plan", {data: {radarFolder, ids, mode: "script", quality: "standard", draftLang: "mandarin"}, ms: 10000});
      if (plan.asrReady === false) {
        if (!await B.runLiveAsrRepair(plan.asrMissing)) return false;
        return await submitGroup(ids, radarFolder, autoUpload);
      }
      if (plan.ffmpegReady === false) {
        if (!await B.runLiveAsrRepair(plan.ffmpegMissing, true)) return false;
        return await submitGroup(ids, radarFolder, autoUpload);
      }
      const startWithTicket = async (ticket, agreed) => {
        const started = await B.helperRequest("tasks/start", {data: {ticket, agreed}, ms: 10000});
        if (started.needsFfmpegRepair) {
          if (!await B.runLiveAsrRepair(started.asrMissing, true)) return false;
          return await startWithTicket(ticket, agreed);
        }
        if (started.reconfirm && started.ticket) {
          const ok = await B.askTaskNetworkConsent(started.reason || "部分视频需要下载，将临时调整上网设置，完成后恢复并核对。", () => startWithTicket(started.ticket, true));
          if (!ok) B.showToast("已取消这批出稿，未加入下载队列");
          return ok;
        }
        if (autoUpload) {
          try {
            await beginUpload(ids);
          } catch (error) {
            await B.refreshLiveTasks();
            await refreshTeam();
            B.showToast(`已加入下载队列，上传没开始，稍后点「上传」重试${error.message ? `：${error.message}` : ""}`);
            return true;
          }
        } else { await B.refreshLiveTasks(); await refreshTeam(); }
        B.showToast(autoUpload ? `已接入下载队列（${ids.length} 条），出完稿自动上传` : `已接入下载队列（${ids.length} 条出稿任务）`);
        return true;
      };
      if (plan.needsNetwork) {
        const ok = await B.askTaskNetworkConsent(`有 ${plan.needDownloadCount} 条视频需要下载，将临时调整上网设置，完成后恢复并核对。`, () => startWithTicket(plan.ticket, true));
        if (!ok) B.showToast("已取消这批出稿，未加入下载队列");
        return ok;
      }
      return await startWithTicket(plan.ticket, false);
    } catch (error) { B.showLiveFailure(error, "提交任务失败，请稍后重试。"); return false; }
  }

  function groupsFor(items) {
    const groups = new Map();
    items.forEach(item => {
      const id = String(item.work.id);
      if (!groups.has(item.radarFolder)) groups.set(item.radarFolder, []);
      groups.get(item.radarFolder).push(id);
    });
    return groups;
  }

  async function performUpload() {
    const wanted = preItems.filter(item => pendingUploadIds.includes(String(item.work.id)) && canUpload(item));
    pendingUploadIds = [];
    if (!wanted.length) return;
    const ready = wanted.filter(item => item.hasVideo && item.hasScript).map(item => String(item.work.id));
    try { await beginUpload(ready); } catch (error) { B.showToast(error.message || "上传失败，请重试"); }
    const missing = wanted.filter(item => !(item.hasVideo && item.hasScript));
    for (const [folder, ids] of groupsFor(missing)) await submitGroup(ids, folder, true);
    selected.clear();
  }

  function uploadItems(ids) {
    const wanted = preItems.filter(item => ids.includes(String(item.work.id)) && canUpload(item));
    if (!wanted.length) { B.showToast("没有可上传的预选"); return; }
    const missing = wanted.filter(item => !(item.hasVideo && item.hasScript)).length;
    pendingUploadIds = wanted.map(item => String(item.work.id));
    if (missing) {
      $("team-script-confirm-text").textContent = `其中 ${missing} 条还缺视频或口播稿，会先补齐再自动上传。`;
      $("team-script-confirm-modal").classList.add("open");
    } else {
      performUpload();
    }
  }

  async function scriptItems(ids) {
    const wanted = preItems.filter(item => ids.includes(String(item.work.id)) && canScript(item));
    for (const [folder, workIds] of groupsFor(wanted)) await submitGroup(workIds, folder, false);
  }

  document.addEventListener("click", async event => {
    const add = event.target.closest("[data-team-add]");
    if (add) { await addToPreselection(add.dataset.teamAdd, add.dataset.teamSource); return; }
    const accountRemove = event.target.closest("[data-team-account-remove]");
    if (accountRemove) { profileAccounts.splice(Number(accountRemove.dataset.teamAccountRemove), 1); renderProfileChips(); return; }
    const remove = event.target.closest("[data-team-remove]");
    if (remove) {
      try {
        const workId = remove.dataset.teamRemove;
        await B.helperRequest("team/preselection/remove", {data: {workId}, ms: 5000});
        selected.delete(workId);
        preIds.delete(String(workId));
        await refreshTeam();
        if (B.liveResult?.rows?.length) B.renderKeywordsTab();
        if (B.livePoolResult?.rows?.length) B.renderBloggersTab();
      } catch (error) { B.showToast(error.message || "没移出，请重试"); }
      return;
    }
    const upload = event.target.closest("[data-team-upload]");
    if (upload) { uploadItems([upload.dataset.teamUpload]); return; }
    const script = event.target.closest("[data-team-script]");
    if (script) { await scriptItems([script.dataset.teamScript]); return; }
    const preview = event.target.closest("[data-team-preview]");
    if (preview) {
      const id = preview.dataset.teamPreview;
      const list = preview.dataset.teamPane === "submitted" ? submittedRecords : preItems;
      const item = list.find(row => String(row.work?.id) === id);
      if (item) {
        const live = liveTask(item) || (B.getLiveTask ? B.getLiveTask(id, item.radarFolder || "") : null);
        B.openVideoPreview(id, preview.dataset.teamPlay === "1", item.taskKey || live?.taskKey || "", false, {
          work: item.work, radarFolder: item.radarFolder || live?.radarFolder || "",
          submissionId: preview.dataset.teamPane === "submitted" ? item.id : "",
          hasRemoteScript: preview.dataset.teamPane === "submitted" && Boolean(item.hasScript),
        });
      }
      return;
    }
    if (event.target.closest("[data-team-go-keywords]")) { B.switchTab("keywords"); return; }
    const filter = event.target.closest("[data-team-submitted-filter]");
    if (filter) { submittedFilter = filter.dataset.teamSubmittedFilter; renderTeam(); }
  });

  document.addEventListener("change", async event => {
    const box = event.target.closest("[data-team-select]");
    if (box) {
      if (box.checked) selected.add(box.dataset.teamSelect); else selected.delete(box.dataset.teamSelect);
      renderTeam();
      return;
    }
    const account = event.target.closest("[data-team-account]");
    if (account) {
      try {
        await B.helperRequest("team/preselection/update", {data: {workId: account.dataset.teamAccount, account: account.value}, ms: 5000});
        const item = preItems.find(row => String(row.work.id) === account.dataset.teamAccount);
        if (item) item.account = account.value;
      } catch (error) { B.showToast(error.message || "账号保存失败，请重试"); }
    }
  });

  $("team-profile-form").addEventListener("submit", saveProfile);
  $("team-account-input").addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); addAccount(); }
  });
  $("team-account-box").addEventListener("click", event => {
    if (event.target === $("team-account-box")) $("team-account-input").focus();
  });
  $("team-role-leader-btn").addEventListener("click", async () => {
    try {
      await loadConfig();
      if (!leaderUrl) { B.showToast("还没有公共电脑地址，请联系维护的人"); return; }
      openLeader();
      const config = await B.helperRequest("team/identity/leader", {data: {}, ms: 5000});
      identity = {accounts: [], ...(config.identity || {})};
      leaderUrl = config.leaderUrl;
      pendingAdds = [];
      closeIdentity();
      renderTeam();
    } catch (error) { identityError(error.message || "暂时打不开领导页面。"); }
  });
  $("team-switch-identity-btn").addEventListener("click", showIdentity);
  document.querySelectorAll('[data-close="team-identity-modal"]').forEach(button => button.addEventListener("click", closeIdentity));
  document.querySelectorAll('[data-close="team-script-confirm-modal"]').forEach(button => button.addEventListener("click", () => { pendingUploadIds = []; $("team-script-confirm-modal").classList.remove("open"); }));
  $("team-script-confirm-btn").addEventListener("click", () => { $("team-script-confirm-modal").classList.remove("open"); performUpload(); });
  $("team-pre-tab").addEventListener("click", () => { teamPane = "pre"; renderTeam(); });
  $("team-submitted-tab").addEventListener("click", () => { teamPane = "submitted"; markSubmittedRead(); renderTeam(); refreshTeam(); });
  $("team-upload-selected-btn").addEventListener("click", () => uploadItems([...selected]));
  $("team-select-all").addEventListener("change", event => {
    preItems.filter(canUpload).forEach(item => {
      const id = String(item.work.id);
      if (event.target.checked) selected.add(id); else selected.delete(id);
    });
    renderTeam();
  });

  window.WXC_TEAM_ADD_BUTTON = renderAddButton;
  window.WXC_TEAM_SELECTION = updateBulkButton;
  window.WXC_TEAM_OPEN = openTeam;
  window.WXC_TEAM_RELOAD_CONFIG = reloadConfig;
  reloadConfig().then(() => {
    if (B.state.tab === "team") openTeam();
  }).catch(() => {});
  setInterval(() => { if (document.visibilityState === "visible" && hasProfile()) refreshTeam(false); }, 3000);
})();
