(function () {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const sessionKey = "wxc-team-session:" + location.origin;
  let token = "";
  try { token = localStorage.getItem(sessionKey) || ""; } catch {}
  let identity = {role: "", name: "", accounts: []};
  let publicConfig = {leaderConfigured: false};
  let records = [];
  let counts = {pending: 0, confirmed: 0, rejected: 0};
  let names = [];
  let filterAccounts = [];
  let status = "pending";
  let person = "all";
  let account = "all";
  let currentId = "";
  let detailVersion = 0;
  let rejectOpenId = "";
  let refreshBusy = false;
  let knownPending = new Set();
  let knownReady = false;
  let newPending = new Set();
  let publicAccounts = [];
  let detailCache = new Map();
  let toastTimer = null;
  let openDropdown = "";
  let lastListHtml = "";
  let lastDetailId = "";
  let lastDetailInfoHtml = "";
  let lastDetailFootHtml = "";

  function toast(message) {
    clearTimeout(toastTimer);
    $("team-toast").textContent = message;
    $("team-toast").classList.add("show");
    toastTimer = setTimeout(() => $("team-toast").classList.remove("show"), 2600);
  }

  function errorBox(id, message = "") {
    $(id).textContent = message;
    $(id).hidden = !message;
  }

  function clearRejectReason() {
    $("team-reject-reason").value = "";
  }

  function stopDetailMedia() {
    $("team-detail-media").querySelectorAll("video").forEach(video => video.pause());
  }

  async function api(path, data) {
    const headers = {"X-Team-Workbench": "1"};
    if (token) headers.Authorization = "Bearer " + token;
    if (data !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch("/api/team/" + path, {
      method: data === undefined ? "GET" : "POST", headers,
      body: data === undefined ? undefined : JSON.stringify(data), credentials: "omit", cache: "no-store",
    });
    const payload = await response.json();
    if (!response.ok) {
      const error = new Error(payload.error || "操作没有完成，请重试。");
      error.status = response.status;
      error.code = payload.errorCode || "";
      if (response.status === 401 && !path.startsWith("session/")) {
        token = "";
        try { localStorage.removeItem(sessionKey); } catch {}
        showLogin();
      }
      throw error;
    }
    return payload;
  }

  function saveSession(session) {
    token = session.token;
    identity = {role: session.role, name: session.name, accounts: session.accounts || []};
    person = "all";
    account = "all";
    openDropdown = "";
    try { localStorage.setItem(sessionKey, token); } catch {}
    knownReady = false;
    newPending.clear();
    detailCache.clear();
    currentId = "";
    $("team-login-modal").classList.remove("open");
    updateIdentity();
    refresh();
  }

  function updateIdentity() {
    const leader = identity.role === "leader";
    $("team-mobile-open-btn").hidden = !leader;
    $("team-filter-dropdowns").hidden = !leader;
    if (!leader) openDropdown = "";
  }

  function syncDropdownMenus() {
    for (const kind of ["person", "account"]) {
      const open = openDropdown === kind;
      $(`team-${kind}-menu`).hidden = !open;
      $(`team-${kind}-btn`).setAttribute("aria-expanded", open ? "true" : "false");
    }
  }

  function showLogin() {
    stopDetailMedia();
    clearRejectReason();
    detailVersion += 1;
    person = "all";
    account = "all";
    openDropdown = "";
    records = [];
    counts = {pending: 0, confirmed: 0, rejected: 0};
    detailCache.clear();
    currentId = "";
    document.body.classList.remove("team-detail-open");
    $("team-login-role").hidden = false;
    $("team-public-profile").hidden = true;
    $("team-login-password").hidden = true;
    errorBox("team-login-error");
    $("team-login-modal").classList.add("open");
    render();
  }

  function loginError(message = "") {
    errorBox("team-login-error", message);
  }

  function renderPublicAccounts() {
    $("team-public-account-box").querySelectorAll(".kw-chip").forEach(chip => chip.remove());
    publicAccounts.forEach((name, index) => {
      const chip = document.createElement("span");
      chip.className = "kw-chip";
      chip.innerHTML = `<span class="kw-chip-dot"></span>${esc(name)}<button type="button" data-public-account-remove="${index}" aria-label="删除 ${esc(name)}">×</button>`;
      $("team-public-account-box").insertBefore(chip, $("team-public-account-input"));
    });
  }

  function showPublicProfile() {
    $("team-login-role").hidden = true;
    $("team-login-password").hidden = true;
    $("team-public-profile").hidden = false;
    publicAccounts = [];
    renderPublicAccounts();
    loginError();
    setTimeout(() => $("team-public-profile-name").focus(), 50);
  }

  function addPublicAccount() {
    const input = $("team-public-account-input");
    const name = input.value.trim();
    if (!name) return false;
    if (name.length > 20) { loginError("账号名字最多 20 个字。"); return false; }
    if (publicAccounts.some(item => item.toLowerCase() === name.toLowerCase())) { loginError("这个账号已经填过了。"); return false; }
    if (publicAccounts.length >= 20) { loginError("负责的账号最多填 20 个。"); return false; }
    publicAccounts.push(name);
    input.value = "";
    loginError();
    renderPublicAccounts();
    return true;
  }

  async function savePublicProfile(event) {
    event.preventDefault();
    if ($("team-public-account-input").value.trim() && !addPublicAccount()) return;
    const name = $("team-public-profile-name").value.trim();
    if (!name) { loginError("请填写你的名字。"); return; }
    if (!publicAccounts.length) { loginError("请至少填写一个负责的账号。"); return; }
    try {
      const session = await api("session/colleague", {name, accounts: publicAccounts});
      saveSession(session);
    } catch (error) { loginError(error.message); }
  }

  function showPassword() {
    $("team-login-role").hidden = true;
    $("team-public-profile").hidden = true;
    $("team-login-password").hidden = false;
    const first = !publicConfig.leaderConfigured;
    $("team-password-hint").textContent = first ? "还没设过领导口令，请设置一个口令，并再输一遍。" : "输入领导口令，这台设备会记住。";
    $("team-password-confirm-wrap").hidden = !first;
    $("team-password").value = "";
    $("team-password-confirm").value = "";
    $("team-password").autocomplete = first ? "new-password" : "current-password";
    loginError();
    setTimeout(() => $("team-password").focus(), 50);
  }

  async function passwordLogin(event) {
    event.preventDefault();
    const password = $("team-password").value;
    const confirmation = $("team-password-confirm").value;
    if (!password) { loginError("请输入领导口令。"); return; }
    if (!publicConfig.leaderConfigured && password !== confirmation) { loginError("两次输入的口令不一样。"); return; }
    $("team-password-submit").disabled = true;
    try {
      const session = await api("session/leader", {password, confirmation});
      publicConfig.leaderConfigured = true;
      $("team-password").value = "";
      $("team-password-confirm").value = "";
      saveSession(session);
    } catch (error) {
      $("team-password").value = "";
      $("team-password-confirm").value = "";
      loginError(error.message);
    } finally { $("team-password-submit").disabled = false; }
  }

  function metricHtml(work) {
    return `<dl class="team-metrics vp-metrics">${[["转发", "forward"], ["红心", "fav"], ["点赞", "like"], ["评论", "comment"]].map(([label, key]) => `<div class="team-metric"><dt>${label}</dt><dd>${esc(work[key] ?? "—")}</dd></div>`).join("")}</dl>`;
  }

  function workTitle(record) {
    const work = record.work || {};
    return work.shortTitle || work.title || String(work.desc || "作品").slice(0, 40);
  }

  function visibleRecords() {
    const visible = records.filter(record => record.status === status
      && (person === "all" || record.submitter === person)
      && (account === "all" || record.account === account));
    const direction = status === "pending" ? 1 : -1;
    return visible.sort((a, b) => direction * (Number(a.submittedTs || 0) - Number(b.submittedTs || 0)));
  }

  function listHtml(record) {
    const work = record.work || {};
    const submittedTime = String(record.submittedAt || "").replace("T", " ").slice(5, 16);
    const metrics = [["转发", "forward"], ["红心", "fav"], ["点赞", "like"], ["评论", "comment"]]
      .map(([label, key]) => `<span class="leader-list-metric"><span>${label}</span><strong>${esc(work[key] ?? "—")}</strong></span>`).join("");
    return `<article class="leader-list-item${record.id === currentId ? " active" : ""}${newPending.has(record.id) ? " is-new" : ""}" data-team-record="${esc(record.id)}" tabindex="0">
      ${work.coverUrl ? `<img class="leader-list-cover" src="${esc(work.coverUrl)}" alt="" loading="lazy">` : '<div class="leader-list-cover"></div>'}
      <div><h3 class="leader-list-title">${esc(workTitle(record))}${newPending.has(record.id) ? '<span class="team-new-tag">新</span>' : ""}</h3><span class="team-account-chip">${esc(record.account || "未指定账号")}</span><div class="leader-list-meta"><strong>${esc(record.submitter)}</strong> 上传 · ${esc(submittedTime || "—")}</div><div class="leader-list-metrics">${metrics}</div></div>
    </article>`;
  }

  function syncCurrent(visible, preferredNextIds = null) {
    if (Array.isArray(preferredNextIds)) {
      stopDetailMedia();
      clearRejectReason();
      currentId = preferredNextIds.find(id => visible.some(record => record.id === id)) || visible[0]?.id || "";
      rejectOpenId = "";
      detailVersion += 1;
      if (currentId) loadMedia(currentId, detailVersion);
      return;
    }
    if (visible.some(record => record.id === currentId)) return;
    stopDetailMedia();
    clearRejectReason();
    currentId = visible[0]?.id || "";
    rejectOpenId = "";
    detailVersion += 1;
    if (currentId) loadMedia(currentId, detailVersion);
  }

  function renderFilterDropdown(kind, selectedValue, items, countMap, totalCount, prefix) {
    const btn = $(`team-${kind}-btn`);
    const menu = $(`team-${kind}-menu`);
    const label = selectedValue === "all" ? "全部" : selectedValue;
    const fullText = `${prefix}：${label}`;
    btn.querySelector(".leader-dropdown-text").textContent = fullText;
    btn.title = fullText;
    btn.classList.toggle("is-selected", selectedValue !== "all");
    const attr = `data-team-${kind}`;
    const options = [{value: "all", name: "全部", count: totalCount}, ...items.map(name => ({value: name, name, count: countMap.get(name) || 0}))];
    menu.innerHTML = options.map(opt => {
      const active = opt.value === selectedValue;
      return `<button class="leader-dropdown-option${active ? " active" : ""}" ${attr}="${esc(opt.value)}" role="option" aria-selected="${active}" type="button" title="${esc(opt.name)}"><span class="leader-dropdown-option-name">${esc(opt.name)}</span><span class="leader-dropdown-option-count">${opt.count}</span></button>`;
    }).join("");
  }

  function render(preferredNextIds = null) {
    for (const key of ["pending", "confirmed", "rejected"]) $(`team-${key}-count`).textContent = counts[key] || 0;
    $("team-nav-pending").textContent = counts.pending || 0;
    const labels = {pending: "待审批", confirmed: "已通过", rejected: "已驳回"};
    document.querySelectorAll("[data-team-status]").forEach(button => button.classList.toggle("is-current", button.dataset.teamStatus === status));
    $("team-detail-back-label").textContent = labels[status];
    $("team-mobile-nav").value = status;
    const leader = identity.role === "leader";
    if (leader) {
      const scoped = records.filter(record => record.status === status);
      const personCounts = new Map();
      const accountCounts = new Map();
      for (const record of scoped) {
        if (record.submitter) personCounts.set(record.submitter, (personCounts.get(record.submitter) || 0) + 1);
        if (record.account) accountCounts.set(record.account, (accountCounts.get(record.account) || 0) + 1);
      }
      names = [...personCounts.keys()].sort((a, b) => a.localeCompare(b, "zh-CN"));
      filterAccounts = [...accountCounts.keys()].sort((a, b) => a.localeCompare(b, "zh-CN"));
      const people = [...names, ...(person !== "all" && !names.includes(person) ? [person] : [])];
      const accounts = [...filterAccounts, ...(account !== "all" && !filterAccounts.includes(account) ? [account] : [])];
      renderFilterDropdown("person", person, people, personCounts, scoped.length, "同事");
      renderFilterDropdown("account", account, accounts, accountCounts, scoped.length, "账号");
      syncDropdownMenus();
    } else {
      $("team-person-menu").innerHTML = "";
      $("team-account-menu").innerHTML = "";
      openDropdown = "";
      syncDropdownMenus();
    }
    const visible = visibleRecords();
    syncCurrent(visible, preferredNextIds);
    const emptyText = !token ? "先选择团队身份" : person !== "all" ? "这位同事的都看完了" : account !== "all" ? "这个账号的都看完了" : "这里暂时没有内容";
    const nextListHtml = visible.length ? visible.map(listHtml).join("") : `<div class="empty-state">${emptyText}</div>`;
    if (nextListHtml !== lastListHtml) {
      const list = $("team-record-list");
      const scrollTop = list.scrollTop;
      list.innerHTML = nextListHtml;
      list.scrollTop = scrollTop;
      lastListHtml = nextListHtml;
    }
    $("team-new-box").hidden = !newPending.size || !leader;
    const newPeople = [...new Set(records.filter(record => newPending.has(record.id)).map(record => record.submitter).filter(Boolean))];
    $("team-new-box").textContent = newPending.size
      ? (newPeople.length === 1 ? `${newPeople[0]} 新提交了 ${newPending.size} 条` : `${newPeople.length} 位同事新提交了 ${newPending.size} 条`)
      : "";
    renderDetail(visible);
  }

  function coverHtml(record) {
    const work = record.work || {};
    return work.coverUrl ? `<img class="leader-video" src="${esc(work.coverUrl)}" alt="封面">` : '<div class="leader-video empty-state">无封面</div>';
  }

  function mediaContentHtml(record, mediaHtml) {
    const work = record.work || {};
    const date = String(work.date || "—").replace(/^\d{4}-/, "").slice(0, 5) || "—";
    return `${mediaHtml}<div class="leader-media-meta">${esc(work.blogger || "—")} · ${esc(date)} 发布</div>`;
  }

  async function loadMedia(id, version) {
    const record = records.find(item => item.id === id);
    if (!record) return;
    if (record.script === undefined && !detailCache.has(id)) {
      api("record?id=" + encodeURIComponent(id)).then(result => {
        if (result?.record) detailCache.set(id, result.record);
        if (version === detailVersion) renderDetail(visibleRecords());
      }).catch(() => {});
    }
    $("team-detail-media").innerHTML = mediaContentHtml(record, coverHtml(record));
    if (record.hasCover && !record.videoAvailable) {
      api("media-ticket", {id, kind: "cover"}).then(result => {
        if (version === detailVersion) $("team-detail-media").innerHTML = mediaContentHtml(record, `<img class="leader-video" src="${esc(result.url)}" alt="封面">`);
      }).catch(() => {});
    }
    if (!record.videoAvailable) return;
    try {
      const result = await api("media-ticket", {id, kind: "video"});
      if (version !== detailVersion) return;
      $("team-detail-media").innerHTML = mediaContentHtml(record, `<video class="leader-video" controls preload="metadata" playsinline src="${esc(result.url)}"></video>`);
    } catch (error) {
      if (version === detailVersion) $("team-detail-media").innerHTML = mediaContentHtml(record, `${coverHtml(record)}<div class="team-expired-note">${esc(error.message)}</div>`);
    }
  }

  function renderDetail(visible) {
    const record = visible.find(item => item.id === currentId);
    $("team-detail").hidden = !record;
    if (!record) {
      stopDetailMedia();
      lastDetailId = "";
      lastDetailInfoHtml = "";
      lastDetailFootHtml = "";
      return;
    }
    const work = record.work || {};
    const full = detailCache.get(record.id);
    const scriptText = full?.script !== undefined ? full.script : record.script;
    const scriptBody = scriptText ? esc(scriptText) : (record.hasScript && scriptText === undefined ? "加载中…" : "没有保留口播稿");
    $("team-detail-title").textContent = workTitle(record);
    $("team-detail-title").title = workTitle(record);
    const nextInfoHtml = `<div class="leader-info-fixed"><div class="leader-account-title"><span class="team-account-chip">${esc(record.account || "未指定账号")}</span><span>选题参考</span></div>${metricHtml(work)}${record.reason ? `<div class="team-reason">驳回原因：${esc(record.reason)}</div>` : ""}${record.videoExpired ? `<div class="team-expired-note">${esc(record.videoExpiredReason || "视频已过期清理")}</div>` : ""}<div class="leader-script-head"><h4>口播稿</h4><button class="btn btn-xs btn-soft" data-team-copy="${esc(record.id)}" type="button">复制全文</button></div></div><div class="leader-script-scroll"><div class="team-script">${scriptBody}</div></div>`;
    const sameRecord = lastDetailId === record.id;
    const oldScroll = sameRecord ? $("team-detail-info").querySelector(".leader-script-scroll")?.scrollTop || 0 : 0;
    if (!sameRecord || nextInfoHtml !== lastDetailInfoHtml) {
      $("team-detail-info").innerHTML = nextInfoHtml;
      const nextScroll = $("team-detail-info").querySelector(".leader-script-scroll");
      if (nextScroll) nextScroll.scrollTop = oldScroll;
      lastDetailInfoHtml = nextInfoHtml;
    }
    lastDetailId = record.id;
    const leader = identity.role === "leader";
    const rejecting = rejectOpenId === currentId && record.status === "pending";
    $("team-detail").classList.toggle("is-rejecting", rejecting);
    $("team-detail-foot").hidden = !(leader && (record.status === "pending" || (record.status === "confirmed" && record.videoAvailable)));
    const nextFootHtml = rejecting
      ? '<div class="leader-detail-actions is-rejecting"><button class="btn" data-team-reject-cancel type="button">取消</button><button class="btn btn-danger-soft" id="team-reject-confirm" data-team-detail-reject-confirm type="button">确认驳回</button></div>'
      : record.status === "pending"
        ? '<span class="leader-detail-note">处理后自动进入下一条</span><div class="leader-detail-actions"><button class="btn" data-team-detail-reject type="button">驳回</button><button class="btn btn-primary" data-team-detail-confirm type="button">✓ 通过</button></div>'
        : `<span></span><div class="leader-detail-actions"><button class="btn btn-primary team-mobile-button" data-team-download="${esc(record.id)}" type="button">存到我电脑</button></div>`;
    if (!sameRecord || nextFootHtml !== lastDetailFootHtml) {
      $("team-detail-foot").innerHTML = nextFootHtml;
      lastDetailFootHtml = nextFootHtml;
    }
    $("team-reject-panel").hidden = !rejecting;
    if (record.status !== "pending") rejectOpenId = "";
  }

  function openRecord(id, mobile = false) {
    if (!records.some(record => record.id === id)) return;
    stopDetailMedia();
    clearRejectReason();
    newPending.delete(id);
    currentId = id;
    rejectOpenId = "";
    detailVersion += 1;
    if (mobile && matchMedia("(max-width: 639px)").matches) document.body.classList.add("team-detail-open");
    render();
    loadMedia(id, detailVersion);
  }

  async function refresh(preferredNextIds = null) {
    if (!token || refreshBusy) return;
    refreshBusy = true;
    try {
      const first = await api("records?offset=0&limit=100");
      const allRecords = [...(first.records || [])];
      let page = first;
      let offset = Number(page.offset || 0) + allRecords.length;
      while (page.hasMore) {
        page = await api(`records?offset=${offset}&limit=100`);
        const rows = page.records || [];
        if (!rows.length) break;
        allRecords.push(...rows);
        offset += rows.length;
      }
      identity = {...identity, ...(first.identity || {})};
      records = allRecords;
      counts = first.counts || counts;
      names = first.names || [];
      filterAccounts = first.accounts || [];
      const pendingIds = new Set(records.filter(record => record.status === "pending").map(record => record.id));
      if (identity.role === "leader" && knownReady) {
        records.filter(record => record.status === "pending" && !knownPending.has(record.id)).forEach(record => newPending.add(record.id));
      }
      knownPending = pendingIds;
      knownReady = true;
      errorBox("team-error");
      updateIdentity();
      render(preferredNextIds);
    } catch (error) {
      if (error.status !== 401) errorBox("team-error", error.message || "刷新失败，请稍后重试。");
    } finally { refreshBusy = false; }
  }

  async function decide(decision) {
    if (!currentId) return;
    if (decision === "rejected" && rejectOpenId !== currentId) {
      rejectOpenId = currentId;
      render();
      $("team-reject-panel").style.bottom = `${$("team-detail-foot").offsetHeight}px`;
      $("team-reject-reason").focus();
      return;
    }
    const id = currentId;
    const before = visibleRecords();
    const index = before.findIndex(item => item.id === id);
    const afterIds = index >= 0 ? before.slice(index + 1).map(item => item.id) : [];
    try {
      await api("decision", {id, decision, reason: decision === "rejected" ? $("team-reject-reason").value : ""});
      clearRejectReason();
      detailCache.delete(id);
      rejectOpenId = "";
      await refresh(afterIds);
      if (!visibleRecords().length) {
        document.body.classList.remove("team-detail-open");
        currentId = "";
        render();
        toast(person !== "all" ? "这位同事的都看完了" : account !== "all" ? "这个账号的都看完了" : "都看完了");
      }
    } catch (error) { toast(error.message || "操作失败，请重试"); }
  }

  async function downloadRecord(id) {
    try {
      const result = await api("media-ticket", {id, kind: "download"});
      const link = document.createElement("a");
      link.href = result.url;
      link.download = "";
      document.body.appendChild(link);
      link.click();
      link.remove();
      toast("正在下载视频和口播稿");
    } catch (error) { toast(error.message || "下载失败，请重试"); }
  }

  async function copyScript(id) {
    const record = records.find(item => item.id === id);
    if (!record) return;
    let text = detailCache.get(id)?.script ?? record.script;
    if (text === undefined) {
      try {
        const result = await api("record?id=" + encodeURIComponent(id));
        if (result?.record) detailCache.set(id, result.record);
        text = result?.record?.script || "";
      } catch {
        text = "";
      }
    }
    text = text || "";
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制全文");
    } catch {
      const area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
      toast("已复制全文");
    }
  }

  async function showMobile() {
    try {
      const result = await api("mobile");
      $("team-qr").innerHTML = "";
      $("team-qr-address").textContent = result.mobileUrl;
      if (window.QRCode) new window.QRCode($("team-qr"), {text: result.mobileUrl, width: 232, height: 232, correctLevel: window.QRCode.CorrectLevel.M});
      $("team-mobile-modal").classList.add("open");
    } catch (error) { toast(error.message || "暂时生成不了二维码"); }
  }

  $("team-login-leader").addEventListener("click", showPassword);
  $("team-login-colleague").addEventListener("click", showPublicProfile);
  $("team-login-back").addEventListener("click", showLogin);
  $("team-login-password").addEventListener("submit", passwordLogin);
  $("team-public-profile").addEventListener("submit", savePublicProfile);
  $("team-public-account-input").addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); addPublicAccount(); }
  });
  $("team-switch-btn").addEventListener("click", async () => {
    try { if (token) await api("session/revoke", {}); } catch {}
    token = "";
    identity = {role: "", name: "", accounts: []};
    try { localStorage.removeItem(sessionKey); } catch {}
    showLogin();
  });
  $("team-mobile-open-btn").addEventListener("click", showMobile);
  $("team-mobile-nav").addEventListener("change", event => {
    stopDetailMedia();
    clearRejectReason();
    status = event.target.value;
    person = "all";
    account = "all";
    openDropdown = "";
    newPending.clear();
    currentId = "";
    document.body.classList.remove("team-detail-open");
    render();
  });
  $("team-person-btn").addEventListener("click", event => {
    event.stopPropagation();
    openDropdown = openDropdown === "person" ? "" : "person";
    syncDropdownMenus();
  });
  $("team-account-btn").addEventListener("click", event => {
    event.stopPropagation();
    openDropdown = openDropdown === "account" ? "" : "account";
    syncDropdownMenus();
  });
  $("team-new-box").addEventListener("click", () => {
    const first = records.filter(record => newPending.has(record.id)).sort((a, b) => Number(a.submittedTs || 0) - Number(b.submittedTs || 0))[0];
    if (first) {
      status = "pending";
      person = "all";
      account = "all";
      openDropdown = "";
      openRecord(first.id, true);
    }
  });
  $("team-detail-back").addEventListener("click", () => {
    stopDetailMedia();
    detailVersion += 1;
    document.body.classList.remove("team-detail-open");
  });
  document.addEventListener("click", event => {
    if (!event.target.closest(".leader-dropdown") && openDropdown) {
      openDropdown = "";
      syncDropdownMenus();
    }
    const accountRemove = event.target.closest("[data-public-account-remove]");
    if (accountRemove) { publicAccounts.splice(Number(accountRemove.dataset.publicAccountRemove), 1); renderPublicAccounts(); return; }
    const statusButton = event.target.closest("[data-team-status]");
    if (statusButton) { stopDetailMedia(); clearRejectReason(); status = statusButton.dataset.teamStatus; person = "all"; account = "all"; openDropdown = ""; newPending.clear(); currentId = ""; document.body.classList.remove("team-detail-open"); render(); return; }
    const personButton = event.target.closest("[data-team-person]");
    if (personButton) { person = personButton.dataset.teamPerson; openDropdown = ""; currentId = ""; clearRejectReason(); render(); return; }
    const accountButton = event.target.closest("[data-team-account]");
    if (accountButton) { account = accountButton.dataset.teamAccount; openDropdown = ""; currentId = ""; clearRejectReason(); render(); return; }
    if (event.target.closest("[data-team-detail-confirm]")) { decide("confirmed"); return; }
    if (event.target.closest("[data-team-detail-reject]")) { decide("rejected"); return; }
    if (event.target.closest("[data-team-detail-reject-confirm]")) { decide("rejected"); return; }
    if (event.target.closest("[data-team-reject-cancel]")) { rejectOpenId = ""; clearRejectReason(); render(); return; }
    const download = event.target.closest("[data-team-download]");
    if (download) { downloadRecord(download.dataset.teamDownload); return; }
    const copy = event.target.closest("[data-team-copy]");
    if (copy) { copyScript(copy.dataset.teamCopy); return; }
    const close = event.target.closest("[data-team-close]");
    if (close) { $(`team-${close.dataset.teamClose}-modal`).classList.remove("open"); return; }
    const row = event.target.closest("[data-team-record]");
    if (row) openRecord(row.dataset.teamRecord, true);
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && openDropdown) {
      openDropdown = "";
      syncDropdownMenus();
      return;
    }
    if (["Enter", " "].includes(event.key) && event.target.matches("[data-team-record]")) {
      event.preventDefault();
      openRecord(event.target.dataset.teamRecord, true);
    }
  });

  updateIdentity();
  api("config").then(config => {
    publicConfig = config;
    if (token) refresh(); else showLogin();
  }).catch(error => {
    showLogin();
    loginError(error.message || "连不上公共电脑。");
  });
  setInterval(() => { if (document.visibilityState === "visible" && token) refresh(); }, 3000);
})();
