// 用法：node 维护用/源码/界面截图/harness.js
// 每次先复制最新的 工作台原型/视频号选题工作台-原型.html，用模拟数据截图；不连微信、不改上网设置，只放行本机请求。
// 截图和 styles.json 写到 /tmp/design-shots/out。需要本机有 playwright（路径见下一行，可用环境变量 PLAYWRIGHT_PATH 改）。
// 预览：PLAY=1 打开可点版，PLAY_TEST=1 自动验收；BASELINE=1 配 PAGE_FILE / HELPER_DIR 拍 main 对照。
const path = require("path");
const fs = require("fs");
const os = require("os");
const {spawn, spawnSync} = require("child_process");
function loadPlaywright() {
  const candidates = [];
  if (process.env.PLAYWRIGHT_PATH) candidates.push(process.env.PLAYWRIGHT_PATH);
  candidates.push(path.join(process.cwd(), "node_modules", "playwright"));
  const npxRoot = path.join(os.homedir(), ".npm", "_npx");
  if (fs.existsSync(npxRoot)) {
    for (const entry of fs.readdirSync(npxRoot)) candidates.push(path.join(npxRoot, entry, "node_modules", "playwright"));
  }
  candidates.push("playwright");
  for (const candidate of candidates) {
    try {
      const browser = require(candidate);
      const executable = browser.chromium?.executablePath?.();
      if (executable && fs.existsSync(executable)) return browser;
    } catch {}
  }
  throw new Error("找不到 Playwright。请先在项目目录运行 npm install playwright，再运行 npx playwright install chromium，然后重新打开预览。");
}
const {chromium} = loadPlaywright();
const M = require("./mockdata");

const ROOT = __dirname;
const OUT = process.env.SHOT_OUT || "/tmp/design-shots/out";
const PAGE_FILE = process.env.PAGE_FILE || path.join(ROOT, "../../../工作台原型/视频号选题工作台-原型.html");
const HELPER_DIR = process.env.HELPER_DIR || path.join(ROOT, "../helper");
fs.copyFileSync(PAGE_FILE, path.join(ROOT, "site/workbench.html"));
const {collectStyles} = require("./styles");
const prototypeDir = path.join(ROOT, "../../../工作台原型");
fs.mkdirSync(path.join(ROOT, "site/team"), {recursive: true});
for (const [source, target] of [
  ["团队选题.css", "team-local.css"], ["团队选题-本机.js", "team-local.js"],
  ["团队选题.html", "team/index.html"], ["团队选题.css", "team/team.css"],
  ["团队选题-领导.js", "team/leader.js"], ["qrcodegen.js", "team/qrcodegen.js"],
]) fs.copyFileSync(path.join(prototypeDir, source), path.join(ROOT, "site", target));
const companyScript = `
import importlib.util, sys
from pathlib import Path
helper = Path(sys.argv[1])
sys.path.insert(0, str(helper))
import settings
spec = importlib.util.spec_from_file_location("wxc_site_shots", helper / "site.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
config = settings.load_config()
url = "/packages/workbench-mac-arm64.zip"
page = module.download_page(
    config, {url: "0" * 64}, bundled_platforms=["mac-arm64"], wheels_bundled=True,
    sizes={url: 123456789},
)
sys.stdout.buffer.write(page)
`;
const companyPage = spawnSync(process.env.PYTHON || "python3", ["-c", companyScript, HELPER_DIR], {encoding: "utf8"});
if (companyPage.status !== 0) throw new Error(companyPage.stderr || "公司下载页生成失败");
fs.writeFileSync(path.join(ROOT, "site/company-download.html"), companyPage.stdout);
let PORT = 0;
let ORIGIN = "";
const KEYWORDS = ["广州小升初", "升学规划", "民校摇号"];
const BASELINE = process.env.BASELINE === "1";
const notes = [];
fs.mkdirSync(OUT, {recursive: true});

async function confirmPreviewPage(route, marker) {
  let lastError;
  for (let attempt = 0; attempt < 30; attempt++) {
    try {
      const response = await fetch(ORIGIN + route, {cache: "no-store", signal: AbortSignal.timeout(2000)});
      const text = await response.text();
      if (!response.ok || !text.includes(marker)) throw new Error(`${route} 返回 ${response.status} 或内容不是本次预览`);
      return;
    } catch (error) {
      lastError = error;
      if (error.message.includes("内容不是本次预览")) throw error;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
  }
  throw lastError;
}

function startServer() {
  return new Promise((resolve, reject) => {
    const proc = spawn("python3", ["-u", "-m", "http.server", "0", "--bind", "127.0.0.1", "--directory", path.join(ROOT, "site")], {stdio: ["ignore", "pipe", "pipe"]});
    let output = "";
    let starting = false;
    let settled = false;
    const timer = setTimeout(() => fail(new Error("预览服务启动超时")), 10000);
    function stopListening() {
      proc.stdout.off("data", onOutput);
      proc.stderr.off("data", onOutput);
    }
    function fail(error) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      stopListening();
      proc.kill();
      reject(new Error(`${error.message}${output.trim() ? `\n${output.trim()}` : ""}`));
    }
    function onOutput(chunk) {
      if (starting || settled) return;
      output = (output + chunk.toString()).slice(-16384);
      const match = output.match(/Serving HTTP on [^\r\n]*?\bport\s+(\d+)\b/i);
      if (!match) return;
      starting = true;
      PORT = Number(match[1]);
      ORIGIN = `http://127.0.0.1:${PORT}`;
      Promise.all([
        confirmPreviewPage("/workbench.html", "视频号选题工作台"),
        confirmPreviewPage("/team-local.js", "WXC_TEAM_OPEN"),
        confirmPreviewPage("/team/index.html", "team-login-leader"),
      ]).then(() => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        stopListening();
        console.log(`预览服务已确认：${ORIGIN}`);
        resolve(proc);
      }).catch(fail);
    }
    proc.stdout.on("data", onOutput);
    proc.stderr.on("data", onOutput);
    proc.once("error", fail);
    proc.once("exit", (code, signal) => {
      if (!settled) fail(new Error(`预览服务提前退出（${code ?? signal}）`));
    });
  });
}

function makeMock() {
  const s = {
    searchMode: "hold-wait", poolMode: "done", linkMode: "done", tasksMode: "full", tasksCalls: 0, aiKey: true, searchPolls: 0, linkPolls: 0,
    updateAvailable: false, poolBloggers: M.BLOGGERS.slice(), customTasks: [], linkOffer: null,
    teamIdentity: {role: "", name: "", accounts: []}, teamPublicIdentity: {role: "", name: "", accounts: []},
    teamRegistered: {}, teamLeaderConfigured: false, teamPre: [], teamRecords: [], teamSubmissionSeq: 0, teamNoFolder: false,
    blockedAccounts: [
      {username: "v2_matrix@finder", nickname: "广州升学矩阵号", addedAt: M.NOW, avatarUrl: "/api/pool/avatar?u=0"},
      {username: "v2_matrix2@finder", nickname: "广州小升初资讯站", addedAt: M.NOW, avatarUrl: "/api/pool/avatar?u=1"},
    ],
  };
  const versionInfo = () => ({
    currentVersion: "C3-20261203-1", currentDisplayVersion: "V1.1.0",
    currentReleaseNotes: ["顶栏和公司下载页显示 V 版本号", "新增本机屏蔽名单"],
    latestVersion: s.updateAvailable ? "C3-20261204-1" : "",
    latestDisplayVersion: s.updateAvailable ? "V1.2.0" : "",
    latestReleaseNotes: s.updateAvailable ? ["新增团队选题，方便同事一起挑视频", "搜索结果加载更快"] : [],
    hasUpdate: s.updateAvailable, downloadUrl: ORIGIN, checking: false,
    updateSupported: s.updateAvailable, canUpdate: s.updateAvailable, busy: false,
    requiresFullPackage: false, downloadCount: 2, downloadBytes: 2048, updateMessage: "",
  });
  const json = (route, body, status = 200) => route.fulfill({status, contentType: "application/json", body: JSON.stringify(body)});
  const teamConfig = () => ({
    identity: s.teamIdentity, siteConfigured: true, leaderUrl: `${ORIGIN}/team/`,
    leaderConfigured: s.teamLeaderConfigured,
  });
  const teamRemoteState = workId => {
    const record = s.teamRecords.find(item => item.work?.id === workId);
    if (!record) return {state: "available", message: ""};
    if (record.submitter === s.teamIdentity.name) {
      return record.status === "rejected"
        ? {state: "own_rejected", message: "已驳回，不能再提交"}
        : {state: "own_duplicate", message: "已经交过"};
    }
    return {state: "other_duplicate", message: `${record.submitter}已经交过`};
  };
  const teamCounts = records => ({
    pending: records.filter(item => item.status === "pending").length,
    confirmed: records.filter(item => item.status === "confirmed").length,
    rejected: records.filter(item => item.status === "rejected").length,
  });
  function teamBegin(ids) {
    const items = s.teamPre.filter(item => ids.includes(String(item.work.id)));
    for (const item of items) { item.uploadStatus = "uploading"; item.error = ""; }
    setTimeout(() => {
      for (const item of items) {
        item.uploadStatus = "submitted";
        if (!s.teamRecords.some(record => record.work.id === item.work.id && record.submitter === s.teamIdentity.name)) {
          s.teamSubmissionSeq += 1;
          s.teamRecords.unshift({
            id: `sub-new-${s.teamSubmissionSeq}`, work: item.work, account: item.account,
            script: M.TRANSCRIPT, submitter: s.teamIdentity.name, submittedAt: M.NOW, submittedTs: Date.now(),
            status: "pending", reason: "", decidedAt: "", videoAvailable: true, hasCover: false,
          });
        }
      }
    }, 700);
    return items;
  }
  function registerTeam(body, publicPage = false) {
    const name = String(body.name || "").trim();
    const accounts = Array.isArray(body.accounts) ? body.accounts.map(item => String(item).trim()).filter(Boolean) : [];
    if (!name) return {status: 400, error: "请填写你的名字。"};
    if (!accounts.length) return {status: 400, error: "请至少填写一个负责的账号。"};
    const current = publicPage ? s.teamPublicIdentity : s.teamIdentity;
    const duplicate = Object.entries(s.teamRegistered).find(([registeredName, value]) => registeredName === name && value.token !== current.token);
    if (duplicate) return {status: 409, error: "已经有人叫这个名字，加个字区分一下"};
    if (current.name && s.teamRegistered[current.name]?.token === current.token) delete s.teamRegistered[current.name];
    const token = current.token || `${publicPage ? "public" : "local"}-${name}-token`;
    s.teamRegistered[name] = {token, accounts};
    const identity = {role: "colleague", name, accounts, token};
    if (publicPage) s.teamPublicIdentity = identity;
    else s.teamIdentity = identity;
    return {status: 200, identity};
  }
  async function handler(route) {
    const req = route.request();
    const url = new URL(req.url());
    if (url.hostname !== "127.0.0.1" && url.hostname !== "localhost") return route.abort();
    if (!url.pathname.startsWith("/api/")) return route.continue();
    const p = url.pathname.slice(5);
    switch (p) {
      case "ready": return json(route, {ok: true});
      case "status": return json(route, {ready: true, materialDir: "/tmp/demo-topic-radar/materials", materialDirAnnounced: true, versionInfo: versionInfo(), downloadTiming: {}});
      case "version-check": return json(route, versionInfo());
      case "ai-key": return json(route, s.aiKey ? {hasPersonalKey: true, masked: "sk-****8f2a"} : {hasPersonalKey: false});
      case "material-space": return json(route, {materialDir: "/tmp/demo-topic-radar/materials", freeBytes: 128e9, ready: true});
      case "pool": return json(route, {bloggers: s.poolBloggers.map((b, i) => ({...b, avatarUrl: `/api/pool/avatar?u=${i}`})), materialDir: "/tmp/demo-topic-radar/materials"});
      case "blocklist": return json(route, {blockedAccounts: s.blockedAccounts, materialDir: "/tmp/demo-topic-radar/materials"});
      case "blocklist/add": {
        const body = req.postDataJSON();
        const inPool = s.poolBloggers.some(item => item.username === body.username);
        const index = Math.max(0, M.BLOGGERS.findIndex(item => item.username === body.username));
        const source = M.BLOGGERS[index] || {username: body.username, nickname: body.nickname};
        const added = {username: body.username, nickname: body.nickname || source.nickname, addedAt: M.NOW, avatarUrl: `/api/pool/avatar?u=${index}`};
        if (!s.blockedAccounts.some(item => item.username === body.username)) s.blockedAccounts.unshift(added);
        s.poolBloggers = s.poolBloggers.filter(item => item.username !== body.username);
        return json(route, {added, removedFromPool: inPool, bloggers: s.poolBloggers, blockedAccounts: s.blockedAccounts});
      }
      case "pool/add": {
        const body = req.postDataJSON();
        const blocked = s.blockedAccounts.find(item => item.username === body.username);
        const source = blocked || M.BLOGGERS.find(item => item.username === body.username) || body;
        const added = {
          username: body.username, nickname: body.nickname || source.nickname,
          auth: body.auth || source.auth || "", note: body.note || "", addedAt: M.NOW,
        };
        s.blockedAccounts = s.blockedAccounts.filter(item => item.username !== body.username);
        s.poolBloggers = [added, ...s.poolBloggers.filter(item => item.username !== body.username)];
        return json(route, {added, removedFromBlocklist: Boolean(blocked), bloggers: s.poolBloggers, blockedAccounts: s.blockedAccounts});
      }
      case "blocklist/remove": {
        const body = req.postDataJSON();
        s.blockedAccounts = s.blockedAccounts.filter(item => item.username !== body.username);
        return json(route, {removed: true, blockedAccounts: s.blockedAccounts});
      }
      case "pool/avatar": {
        const i = Number(url.searchParams.get("u")) || 0;
        return route.fulfill({status: 200, contentType: "image/png", body: fs.readFileSync(path.join(ROOT, "site/media", `avatar${i % 4}.png`))});
      }
      case "team/config": return json(route, teamConfig());
      case "team/names": return json(route, teamConfig());
      case "team/identity/colleague": {
        const result = registerTeam(req.postDataJSON());
        if (result.error) return json(route, {error: result.error}, result.status);
        return json(route, teamConfig());
      }
      case "team/profile": {
        const oldName = s.teamIdentity.name;
        const result = registerTeam(req.postDataJSON());
        if (result.error) return json(route, {error: result.error}, result.status);
        if (oldName !== result.identity.name) {
          s.teamRecords.forEach(record => { if (record.submitter === oldName) record.submitter = result.identity.name; });
        }
        const validAccounts = new Set(result.identity.accounts);
        s.teamPre.forEach(item => {
          if (item.owner === oldName) item.owner = result.identity.name;
          if (["ready", "failed"].includes(item.uploadStatus) && !validAccounts.has(item.account)) {
            item.account = result.identity.accounts[0];
          }
        });
        return json(route, teamConfig());
      }
      case "team/identity/leader":
        delete s.teamRegistered[s.teamIdentity.name];
        s.teamIdentity = {role: "leader", name: "领导", accounts: []};
        return json(route, teamConfig());
      case "team/identity/clear":
        delete s.teamRegistered[s.teamIdentity.name];
        s.teamIdentity = {role: "", name: "", accounts: []};
        return json(route, teamConfig());
      case "team/session/colleague": {
        const result = registerTeam(req.postDataJSON(), true);
        if (result.error) return json(route, {error: result.error}, result.status);
        return json(route, result.identity);
      }
      case "team/session/leader": {
        const body = req.postDataJSON();
        if (!String(body.password || "")) return json(route, {error: "请输入领导口令。"}, 400);
        if (!s.teamLeaderConfigured && body.password !== body.confirmation) return json(route, {error: "两次输入的口令不一样"}, 400);
        s.teamLeaderConfigured = true;
        s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
        return json(route, {token: "public-leader-token", role: "leader", name: "领导", accounts: []});
      }
      case "team/session/revoke":
        s.teamPublicIdentity = {role: "", name: "", accounts: []};
        return json(route, {revoked: true});
      case "team/preselection": {
        if (req.method() === "GET") {
          const pendingUpload = s.teamPre.filter(item => item.uploadStatus !== "submitted").length;
          const items = s.teamPre.map(item => ({...item, remote: teamRemoteState(String(item.work.id))}));
          return json(route, {items, pendingUpload});
        }
        return json(route, {error: "不支持"}, 404);
      }
      case "team/preselection/add": {
        const body = req.postDataJSON();
        const radarFolder = body.radarFolder || (body.jobId ? `结果_${body.jobId}` : "");
        const existing = s.teamPre.find(item => String(item.work.id) === String(body.work.id));
        if (!existing) {
          s.teamPre.unshift({owner: s.teamIdentity.name, work: body.work, radarFolder, account: body.account || s.teamIdentity.accounts[0],
            title: "", note: "", uploadStatus: "ready", failedStage: "", error: "", taskStep: "", hasVideo: false, hasScript: false, addedAt: M.NOW});
        }
        return json(route, {added: !existing, item: existing || s.teamPre[0], radarFolder});
      }
      case "team/preselection/update": {
        const body = req.postDataJSON();
        const item = s.teamPre.find(row => String(row.work.id) === String(body.workId));
        if (item && body.account !== undefined) item.account = String(body.account || "");
        return json(route, {item});
      }
      case "team/preselection/remove": {
        const body = req.postDataJSON();
        const before = s.teamPre.length;
        s.teamPre = s.teamPre.filter(item => String(item.work.id) !== String(body.workId));
        return json(route, {removed: s.teamPre.length !== before});
      }
      case "team/uploads/begin": {
        const body = req.postDataJSON();
        const blocked = (body.ids || []).map(teamRemoteState).find(item => item.state !== "available");
        if (blocked) return json(route, {error: blocked.message}, 409);
        return json(route, {items: teamBegin(body.ids || [])});
      }
      case "team/check-works": {
        const body = req.postDataJSON();
        return json(route, {status: Object.fromEntries((body.ids || []).map(id => [id, teamRemoteState(id)]))});
      }
      case "team/submissions": {
        const records = s.teamRecords.filter(item => item.submitter === s.teamIdentity.name);
        return json(route, {records, counts: teamCounts(records)});
      }
      case "team/submissions/script": {
        const body = req.postDataJSON();
        const record = s.teamRecords.find(item => item.id === body.submissionId && item.submitter === s.teamIdentity.name);
        if (!record) return json(route, {error: "只能看自己交过的结果。"}, 403);
        return json(route, {script: record.script || ""});
      }
      case "team/records": {
        const role = s.teamPublicIdentity.role;
        const allVisible = role === "leader" ? s.teamRecords : s.teamRecords.filter(item => item.submitter === s.teamPublicIdentity.name);
        const offset = Number(url.searchParams.get("offset") || 0);
        const limit = Number(url.searchParams.get("limit") || 0);
        const slice = limit > 0 ? allVisible.slice(offset, offset + limit) : allVisible;
        const records = slice.map(item => {
          const {script, ...rest} = item;
          return {...rest, hasScript: Boolean(script)};
        });
        return json(route, {
          records, counts: teamCounts(allVisible),
          total: allVisible.length, offset, limit,
          hasMore: limit > 0 && offset + slice.length < allVisible.length,
          names: role === "leader" ? [...new Set(allVisible.map(item => item.submitter).filter(Boolean))] : [],
          accounts: role === "leader" ? [...new Set(allVisible.map(item => item.account).filter(Boolean))] : [],
          identity: s.teamPublicIdentity,
        });
      }
      case "team/record": {
        const id = url.searchParams.get("id") || "";
        const record = s.teamRecords.find(item => item.id === id);
        if (!record) return json(route, {error: "找不到这条提交记录。"}, 404);
        return json(route, {record});
      }
      case "team/decision": {
        const body = req.postDataJSON();
        const record = s.teamRecords.find(item => item.id === body.id);
        if (!record) return json(route, {error: "找不到记录"}, 404);
        record.status = body.decision;
        record.reason = body.decision === "rejected" ? String(body.reason || "") : "";
        record.decidedAt = M.NOW;
        if (record.status === "rejected") { record.videoAvailable = false; record.videoExpired = true; record.videoExpiredReason = "领导已驳回"; record.script = ""; }
        return json(route, {record});
      }
      case "team/media-ticket": {
        const body = req.postDataJSON();
        const url = body.kind === "video" ? "/media/sample.webm" : body.kind === "cover" ? "/media/cover0.png" : "/api/team/media?kind=download";
        return json(route, {url, expiresIn: 600});
      }
      case "team/media": return route.fulfill({status: 200, contentType: "application/zip", body: Buffer.from("PKmock")});
      case "team/mobile": return json(route, {mobileUrl: "http://127.0.0.1:8765/team/"});
      case "tasks": {
        s.tasksCalls++;
        if (s.tasksOverride) return json(route, s.tasksOverride);
        if (s.tasksMode === "empty") {
          const running = s.customTasks.some(item => ["queued", "downloading", "checking", "transcribing", "polishing"].includes(item.step));
          return json(route, {tasks: s.customTasks.slice(), running});
        }
        const list = [...s.customTasks, ...M.tasks(s.tasksCalls === 1 ? "first" : "later")];
        return json(route, {tasks: list, running: true, activeBatches: [{id: "b1", phase: "running"}], materialDir: "/tmp/demo-topic-radar/materials"});
      }
      case "tasks/plan": {
        const body = req.postDataJSON();
        const ids = Array.isArray(body.ids) ? body.ids : [];
        s.taskPlanSeq = (s.taskPlanSeq || 0) + 1;
        const ticket = `ticket-task-${s.taskPlanSeq}`;
        const plan = {ids, mode: body.mode || "script", radarFolder: body.radarFolder || M.FOLDER};
        s.taskPlans = s.taskPlans || {};
        s.taskPlans[ticket] = plan;
        s.lastTaskPlan = plan;
        const needsNet = Boolean(s.taskPlanNeedsNetwork);
        return json(route, {
          ticket, needsNetwork: needsNet, needDownloadCount: needsNet ? ids.length : 0, alreadyReadyCount: needsNet ? 0 : ids.length,
          items: ids.map(wid => ({workId: wid, title: wid, blogger: "", needsDownload: needsNet, alreadyReady: !needsNet})),
          materialDir: "/tmp/demo-topic-radar/materials", materialDirAnnounced: true,
          asrReady: true, asrMissing: [], ffmpegReady: true, ffmpegMissing: [],
        });
      }
      case "tasks/start": {
        const body = req.postDataJSON();
        const plan = (s.taskPlans && s.taskPlans[body.ticket]) || s.lastTaskPlan || {ids: [], mode: "script", radarFolder: M.FOLDER};
        const created = plan.ids.map(wid => {
          const folder = plan.radarFolder || "粘贴的链接_20261204";
          const taskKey = `${folder}::${wid}`;
          const item = {
            taskKey, workId: wid, title: `作品 ${wid}`, desc: "模拟任务", blogger: "预览博主",
            date: "2026-12-03", published: M.NOW, duration: 95, forward: 1200, fav: 300, like: 800, comment: 40,
            radarFolder: folder, mode: plan.mode, step: "queued", updatedAt: M.NOW, files: {},
          };
          s.customTasks = [item, ...s.customTasks.filter(t => t.taskKey !== taskKey)];
          const pre = s.teamPre.find(row => String(row.work.id) === String(wid));
          if (pre) {
            pre.taskStep = "queued";
            pre.hasVideo = false;
            pre.hasScript = false;
            setTimeout(() => {
              pre.taskStep = "done";
              pre.hasVideo = true;
              pre.hasScript = true;
              pre.frameUrl = "/media/frame0.png";
              item.step = "done";
              item.progress = 100;
              item.frameUrl = "/media/frame0.png";
              item.files = {"视频": `${folder}/${wid}.mp4`, "视频画面": `${folder}/${wid}.jpg`, "普通话稿": `${folder}/${wid}-普通话稿.txt`};
            }, 700);
          }
          return {workId: wid, taskKey};
        });
        return json(route, {batchId: "b-play", radarFolder: plan.radarFolder || "粘贴的链接_20261204", tasks: created});
      }
      case "tasks/cancel": return json(route, {ok: true});
      case "files/read": return json(route, {content: M.TRANSCRIPT});
      case "media/ticket": {
        const body = req.postDataJSON() || {};
        return json(route, {url: body.kind === "frame" ? "/media/frame0.png" : "/media/sample.webm"});
      }
      case "search/consent": return json(route, {ticket: "ticket-kw-1"});
      case "search/start": s.searchPolls = 0; return json(route, {id: "search-1", needsWechatRestart: false});
      case "search/progress": {
        s.searchPolls++;
        if (s.searchMode === "hold-wait") return json(route, {phase: "waiting_wechat", wechatWaitElapsed: 12, wechatWaitLimit: 180});
        if (s.searchMode === "hold-search") return json(route, {phase: "searching", stage: "正在翻页", progress: {found: 23, limit: 50, keyword: "升学规划", keywordIndex: 2, keywordTotal: 3, page: 2, pagesAttempted: 5, maxPages: 30}});
        const allRows = s.searchRows || M.makeRows(14, KEYWORDS);
        if (process.env.DUPLICATE_DEMO === "1") {
          const duplicate = {...allRows[0], bloggerUsername: ""};
          const rows = process.env.LEGACY_DUPLICATE === "1" ? [duplicate] : [];
          return json(route, {done: true, id: "search-1", rows, keywords: KEYWORDS, captured: M.NOW, radarFolder: M.FOLDER, note: "已找到 1 条，达到设定条数", stopReason: "limit", hiddenBlockedCount: 1});
        }
        if (process.env.PAGING_DEMO === "1") {
          const rows = process.env.LEGACY_PAGING === "1" ? [] : allRows.filter(row => row.bloggerUsername !== M.BLOGGERS[0].username).slice(0, 1);
          return json(route, {done: true, id: "search-1", rows, keywords: KEYWORDS, captured: M.NOW, radarFolder: M.FOLDER, note: "已找到 1 条，达到设定条数", stopReason: "limit", hiddenBlockedCount: 1});
        }
        const rows = allRows.filter(row => !s.blockedAccounts.some(blocked => blocked.username === row.bloggerUsername));
        const auto = s.autoDownload ? {
          autoDownloadConfirmation: true, autoDownloadRequested: true, autoDownloadLimit: rows.length,
          autoDownloadDecisionRemaining: 180, autoDownloadEstimateSeconds: 10,
          autoDownloadSecondsPerItem: 10, autoDownloadConcurrency: 3, autoDownloadLookupInterval: 1,
        } : {};
        return json(route, {done: true, id: "search-1", rows, keywords: KEYWORDS, captured: M.NOW, radarFolder: s.teamNoFolder ? "" : M.FOLDER, note: "", stopReason: "limit", hiddenBlockedCount: allRows.length - rows.length, ...auto});
      }
      case "search/cancel": return json(route, {ok: true});
      case "links/consent": {
        const body = req.postDataJSON();
        const raw = String(body.text || "");
        const valid = [];
        const seen = new Set();
        const invalid = [];
        const seenInv = new Set();
        let totalValid = 0;
        for (const m of raw.matchAll(/https?:\/\/[^\s<>"']+/g)) {
          const url = m[0].replace(/[.,;:!?)'"\]}>。，；：！？、）」】》’”]+$/, "");
          let norm = "";
          try {
            const u = new URL(url);
            const h = u.hostname.toLowerCase();
            if (h === "weixin.qq.com") {
              const pm = u.pathname.match(/^\/sph\/([A-Za-z0-9_-]+)\/?$/);
              if (pm) norm = `https://weixin.qq.com/sph/${pm[1]}`;
            } else if (h === "channels.weixin.qq.com" && u.pathname.replace(/\/+$/, "") === "/finder-preview/pages/sph") {
              const sid = (u.searchParams.get("id") || "").trim();
              if (/^[A-Za-z0-9_-]+$/.test(sid)) norm = `https://weixin.qq.com/sph/${sid}`;
            }
          } catch {}
          if (norm) {
            if (!seen.has(norm)) {
              seen.add(norm);
              totalValid += 1;
              if (valid.length < 50) valid.push({raw: url, normalized: norm});
            }
          } else if (!seenInv.has(url)) {
            seenInv.add(url);
            invalid.push({url, reason: "认不出来"});
          }
        }
        if (!valid.length) return json(route, {error: "没找到视频号链接"}, 400);
        s.linkOffer = {valid, invalid, truncated: totalValid > 50, totalValid};
        return json(route, {ticket: "ticket-links-1", validCount: valid.length, invalidCount: invalid.length, truncated: totalValid > 50, totalValid});
      }
      case "links/start": {
        s.linkPolls = 0;
        s.linkStartCalls = (s.linkStartCalls || 0) + 1;
        return json(route, {id: "links-1", needsWechatRestart: false});
      }
      case "links/progress": {
        s.linkPolls++;
        const offer = s.linkOffer || {valid: [{raw: "https://weixin.qq.com/sph/A35uegihHN", normalized: "https://weixin.qq.com/sph/A35uegihHN"}], invalid: [], truncated: false, totalValid: 1};
        if (s.linkMode === "hold") {
          return json(route, {phase: "searching", stage: "解析链接", progress: {stage: "parse_links", completed: 2, total: Math.max(3, offer.valid.length), found: 2, failed: offer.invalid.length}});
        }
        if (s.linkMode === "error") {
          const failedLinks = [
            ...offer.invalid,
            ...offer.valid.map(item => ({url: item.raw || item.normalized || "", reason: "微信没连上"})).filter(item => item.url),
          ];
          return json(route, {
            done: true, id: "links-1", mode: "links",
            error: "20 秒内没有连上微信视频号页面，请打开视频号任意视频后重试。",
            nextSteps: ["确认电脑微信已打开「视频号」页面；", "按上面原因处理后，点下方「重试」"],
            networkChanged: true,
            recovery: "已结束连接并核对上网设置。",
            failedLinks,
            truncated: Boolean(offer.truncated),
            totalValidLinks: Number(offer.totalValid || offer.valid.length),
          });
        }
        const templates = [
          {blogger: M.BLOGGERS[0].nickname, bloggerUsername: M.BLOGGERS[0].username, shortTitle: "2026广州民校摇号怎么报最稳", forward: 23122, fav: 9810, like: 18420, comment: 1037},
          {blogger: "广州升学矩阵号", bloggerUsername: "v2_matrix@finder", shortTitle: "成绩中等冲民校前先看这3条", forward: 14200, fav: 5300, like: 11200, comment: 640},
          {blogger: "广州升学新观察", bloggerUsername: "v2_new_observer@finder", shortTitle: "越秀公办初中分档最新梳理", forward: 8920, fav: 3420, like: 6710, comment: 418},
        ];
        const basePool = M.makeRows(Math.max(templates.length, offer.valid.length), null, {prefix: "lnk"});
        const rows = [];
        const failedLinks = [...offer.invalid];
        offer.valid.forEach(item => {
          const url = item.raw || item.normalized || "";
          if (/INVALID|BAD|DELETED/i.test(url)) {
            failedLinks.push({url, reason: "视频已删除或链接无效"});
            return;
          }
          const tpl = templates[rows.length];
          const b = basePool[rows.length];
          rows.push(tpl ? {...b, id: `lnk${15001 + rows.length}`, ...tpl} : {...b, id: `lnk${15001 + rows.length}`, shortTitle: `粘贴视频 ${rows.length + 1}`});
        });
        let note = `粘贴的链接 ${rows.length} 条`;
        if (offer.truncated) note += `（识别到 ${offer.totalValid} 条，已只取前 50 条）`;
        if (failedLinks.length) note += `，${failedLinks.length} 条没解析出来`;
        return json(route, {
          done: true, id: "links-1", mode: "links", rows, keywords: ["粘贴的链接"], captured: M.NOW,
          radarFolder: s.teamNoFolder ? "" : "粘贴的链接_20261204", note,
          failedLinks, truncated: Boolean(offer.truncated), totalValidLinks: Number(offer.totalValid || rows.length),
          recovery: "已结束连接并核对上网设置。",
        });
      }
      case "links/cancel": return json(route, {ok: true});
      case "search/download-decision": {
        if (process.env.LEGACY_DIRECTORY === "1") return json(route, {error: "下载顺序已变化，请重新搜索"}, 400);
        if (s.downloadDecisionOverride) return json(route, s.downloadDecisionOverride);
        return json(route, {batchId: "b1", radarFolder: M.FOLDER, tasks: []});
      }
      case "pool/search-accounts/consent": return json(route, {ticket: "ticket-account-1"});
      case "pool/search-accounts/start": return json(route, {id: "account-1", needsWechatRestart: false});
      case "pool/search-accounts/progress": {
        const accounts = M.BLOGGERS.map((b, i) => ({...b, bio: "专注广州小升初政策与升学规划", avatarUrl: `/api/pool/avatar?u=${i}`, similar: false}));
        const visible = accounts.filter(account => !s.blockedAccounts.some(blocked => blocked.username === account.username));
        return json(route, {done: true, id: "account-1", keyword: "升学", accounts: visible, matchedCount: visible.length, totalReturned: accounts.length, hiddenBlockedCount: accounts.length - visible.length, note: "", partialNote: ""});
      }
      case "pool/refresh/consent": {
        const body = req.postDataJSON();
        const source = body.source || "pool";
        const requested = body.usernames || (source === "pool" ? s.poolBloggers.map(item => item.username) : []);
        const valid = source === "search_card"
          ? (requested.length === 1 ? requested.slice() : [])
          : requested.filter(username => !s.blockedAccounts.some(item => item.username === username)
            && (source === "search" || s.poolBloggers.some(item => item.username === username)));
        const reason = source === "search" ? "已被屏蔽" : "已不在当前博主池";
        if (!valid.length) return json(route, {error: `所选账号${reason}，请重新选择正常博主。`}, 409);
        s.poolOfferUsernames = valid;
        s.poolOfferSource = source;
        const blockedCard = source === "search_card" && s.blockedAccounts.some(item => item.username === valid[0]);
        s.poolOfferAutoDownload = Boolean(body.autoDownload) && !blockedCard;
        s.lastPoolConsentAutoDownload = Boolean(body.autoDownload);
        const removedCount = requested.length - valid.length;
        const names = Object.fromEntries(valid.map(username => [username,
          (s.poolBloggers.find(item => item.username === username) || M.BLOGGERS.find(item => item.username === username) || {nickname: username}).nickname]));
        return json(route, {
          ticket: "ticket-pool-1", bloggerCount: valid.length, usernames: valid, names, source,
          autoDownload: s.poolOfferAutoDownload,
          bloggers: s.poolBloggers, notice: removedCount ? `${removedCount} 位账号${reason}，本次只拉其余 ${valid.length} 位。` : "",
        });
      }
      case "pool/refresh/start": {
        const source = s.poolOfferSource || "pool";
        const valid = source === "search_card"
          ? ((s.poolOfferUsernames || []).length === 1 ? s.poolOfferUsernames.slice() : [])
          : (s.poolOfferUsernames || []).filter(username => !s.blockedAccounts.some(item => item.username === username)
            && (source === "search" || s.poolBloggers.some(item => item.username === username)));
        const reason = source === "search" ? "已被屏蔽" : "已不在当前博主池";
        if (!valid.length) return json(route, {error: `所选账号${reason}，请重新选择正常博主，本次没有开始拉取。`}, 409);
        const removedCount = s.poolOfferUsernames.length - valid.length;
        s.poolStartCalls = (s.poolStartCalls || 0) + 1;
        s.poolUsernames = valid;
        const names = Object.fromEntries(valid.map(username => [username,
          (s.poolBloggers.find(item => item.username === username) || M.BLOGGERS.find(item => item.username === username) || {nickname: username}).nickname]));
        return json(route, {
          id: "pool-1", needsWechatRestart: false, usernames: valid, names, source,
          notice: removedCount ? `${removedCount} 位账号${reason}，本次只拉其余 ${valid.length} 位。` : "",
        });
      }
      case "pool/refresh/progress": {
        if (s.poolMode === "hold") return json(route, {phase: "searching", progress: {bloggerIndex: 2, bloggerTotal: 3, blogger: "示例博主B", found: 31}});
        let rows = M.makeRows(12, null, {prefix: "pl"});
        if (s.poolOfferSource === "search_card" && (s.poolUsernames || []).length === 1) {
          const targetUser = s.poolUsernames[0];
          const nick = (M.BLOGGERS.find(item => item.username === targetUser) || {nickname: targetUser}).nickname;
          rows = rows.slice(0, 3).map(r => ({...r, blogger: nick, bloggerUsername: targetUser}));
        }
        const auto = s.poolAutoRowsOverride ? {
          autoDownloadConfirmation: true, autoDownloadRequested: true, autoDownloadLimit: 1,
          autoDownloadDecisionRemaining: 180, autoDownloadEstimateSeconds: 10,
          autoDownloadSecondsPerItem: 10, autoDownloadConcurrency: 3, autoDownloadLookupInterval: 1,
        } : {};
        return json(route, {
          done: true, id: "pool-1", rows: s.poolAutoRowsOverride || rows,
          captured: M.NOW, radarFolder: s.teamNoFolder ? "" : "博主池_20261203", note: "", failedBloggers: [], pinnedOutsideCount: 2,
          ...auto,
        });
      }
      case "export": {
        const body = req.postDataJSON();
        s.exportCalls = (s.exportCalls || 0) + 1;
        s.lastExportIds = body.ids || [];
        return route.fulfill({status: 200, contentType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", body: Buffer.from("PKmock")});
      }
      default:
        notes.push(`unmocked endpoint called: ${p}`);
        return json(route, {});
    }
  }
  return {s, handler};
}

async function newPage(browser, width, height) {
  const context = await browser.newContext({viewport: {width, height}, deviceScaleFactor: 2, locale: "zh-CN"});
  const mock = makeMock();
  await context.route("**/*", mock.handler);
  await context.addInitScript(origin => {
    try { localStorage.setItem("wxc-workbench-pair:" + origin, "mock-token-123"); } catch {}
  }, ORIGIN);
  const page = await context.newPage();
  page.on("dialog", d => d.dismiss().catch(() => {}));
  page.on("pageerror", e => notes.push(`pageerror @${width}: ${e.message}`));
  return {context, page, mock};
}
const wait = ms => new Promise(r => setTimeout(r, ms));
async function shot(page, name, options = {}) {
  await wait(350);
  await page.screenshot({path: path.join(OUT, name), ...options});
  console.log("saved", name);
}
async function boot(page) {
  await page.goto(`${ORIGIN}/workbench.html`);
  await page.waitForFunction(() => !document.getElementById("onboard-gate").classList.contains("open"), null, {timeout: 10000});
  await wait(500);
}
async function addKeywords(page) {
  for (const k of KEYWORDS) {
    await page.fill("#kw-input", k);
    await page.press("#kw-input", "Enter");
  }
}

async function runDesktop(browser, width, height, collect) {
  const tag = `${width}x${height}`;
  const {context, page, mock} = await newPage(browser, width, height);
  mock.s.tasksMode = "empty";
  await boot(page);
  // 1. empty state
  await shot(page, `01-keywords-empty_${tag}.png`);
  if (BASELINE) await shot(page, `13a-links-entry_${tag}.png`);
  const styles = {};
  if (collect) Object.assign(styles, await collectStyles(page, "keywords-empty"));
  // 8a. toast: search with no keyword
  await page.click("#kw-search-btn");
  await wait(200);
  await shot(page, `08a-toast-no-keyword_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "toast"));
  await wait(2800);
  // 8b. empty library / downloads
  await page.click('.nav-tab[data-tab="library"]');
  await shot(page, `08b-library-empty_${tag}.png`);
  await page.click('.nav-tab[data-tab="downloads"]');
  await shot(page, `08c-downloads-empty_${tag}.png`);
  await page.click('.nav-tab[data-tab="keywords"]');
  // now tasks exist
  mock.s.tasksMode = "full";
  mock.s.tasksCalls = 0;
  await boot(page); // reload so the page fetches the populated task list
  // 7. consent + progress
  await addKeywords(page);
  await page.click("#kw-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await shot(page, `07a-consent-modal-ask_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "consent"));
  mock.s.searchMode = "hold-wait";
  await page.click("#confirm-consent-btn");
  await page.waitForFunction(() => !document.getElementById("search-wechat-guide").hidden, null, {timeout: 8000});
  await shot(page, `07b-search-progress-waiting-wechat_${tag}.png`);
  mock.s.searchMode = "hold-search";
  await page.waitForFunction(() => document.getElementById("search-wechat-guide").hidden, null, {timeout: 8000});
  await wait(400);
  await shot(page, `07c-search-progress-searching_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "progress"));
  mock.s.searchMode = "done";
  await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  await wait(900);
  // 2. results
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, `02-keywords-results_${tag}.png`);
  await page.evaluate(() => document.querySelector("#kw-list").scrollIntoView({block: "start"}));
  await shot(page, `02b-keywords-results-scrolled_${tag}.png`);
  await page.evaluate(() => window.scrollTo(0, 0));
  if (collect) {
    await page.locator("#kw-list .row-check").nth(1).check();
    await page.evaluate(() => {
      const b = document.createElement("button");
      b.className = "btn btn-xs btn-muted-static"; b.textContent = "没有人声"; b.dataset.injected = "1";
      document.querySelector("#view-keywords .list-head-right").append(b);
    });
    await wait(200);
    await shot(page, `02c-keywords-results-one-selected_${tag}.png`);
    Object.assign(styles, await collectStyles(page, "keywords-results"));
    styles["keywords-results / btn-muted-static"].note = "INJECTED by harness (not naturally on screen) to measure .btn-muted-static";
    await page.evaluate(() => document.querySelector("[data-injected]")?.remove());
    await page.locator("#kw-list .row-check").nth(1).uncheck();
  }
  // 8d. download options modal from a row without task
  const dlBtn = page.locator("#kw-list [data-dl-video]").first();
  if (!BASELINE && await dlBtn.count()) {
    await dlBtn.scrollIntoViewIfNeeded();
    await dlBtn.click();
    await wait(400);
    if (await page.locator("#dl-modal.open").count()) {
      await shot(page, `08d-download-options-modal_${tag}.png`);
      await page.click('#dl-modal [data-close]').catch(() => page.keyboard.press("Escape"));
      await page.evaluate(() => document.getElementById("dl-modal").classList.remove("open"));
    } else notes.push(`${tag}: download modal did not open`);
  }
  await page.evaluate(() => window.scrollTo(0, 0));
  // 8e. AI key modal
  await page.click("#top-ai-key-btn");
  await wait(500);
  if (await page.locator("#ai-key-modal.open").count()) {
    await shot(page, `08e-ai-key-modal_${tag}.png`);
    await page.evaluate(() => document.getElementById("ai-key-modal").classList.remove("open"));
  }
  // 8f. connection popover
  await page.click("#conn-btn");
  await wait(300);
  await shot(page, `08f-connection-popover_${tag}.png`);
  await page.click("#conn-btn");
  // 3. blogger pool
  await page.click('.nav-tab[data-tab="bloggers"]');
  const sideTabLines = await page.locator("#pool-side-tabs [data-pool-side]").evaluateAll(buttons => new Set(buttons.map(button => button.offsetTop)).size);
  if (!BASELINE && process.env.SKIP_LAYOUT_ASSERT !== "1" && sideTabLines !== 1) throw new Error(`${tag}: 博主管理标签应排在同一行，实际 ${sideTabLines} 行`);
  await shot(page, `03a-pool-initial_${tag}.png`);
  await page.click('[data-pool-side="pool"]');
  await wait(300);
  await page.locator("#blogger-pool-list .pool-check").evaluateAll(els => els.forEach(e => { if (!e.checked) e.click(); }));
  await wait(300);
  await shot(page, `03b-pool-list-selected_${tag}.png`);
  mock.s.poolMode = "hold";
  await page.click("#pool-refresh-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await wait(1600);
  await shot(page, `07d-pool-refresh-progress_${tag}.png`);
  mock.s.poolMode = "done";
  await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  await wait(800);
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, `03c-pool-video-results_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "pool"));
  // 4. downloads
  await page.click('.nav-tab[data-tab="downloads"]');
  await wait(500);
  await shot(page, `04a-downloads-queue-script_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "downloads"));
  await page.click("#queue-video-tab").catch(() => {});
  await shot(page, `04b-downloads-queue-video-only_${tag}.png`);
  await page.click('[data-switch-tab="previous"]').catch(() => notes.push("previous tab not clickable"));
  await shot(page, `04c-downloads-unfinished_${tag}.png`);
  // 5. library
  await page.click('.nav-tab[data-tab="library"]');
  await wait(900);
  await shot(page, `05-library_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "library"));
  // 6. preview modal (video + transcript)
  const play = page.locator('#dl-done-list .dl-done-item:has(.dl-status-ok) [data-preview-play="1"]').first();
  await play.click();
  await page.waitForSelector("#video-preview-modal.open");
  await page.waitForFunction(() => /口播|家长/.test(document.getElementById("vp-draft-text")?.textContent || ""), null, {timeout: 8000}).catch(() => notes.push(`${tag}: transcript did not load in preview`));
  await wait(1200);
  await page.evaluate(() => { const v = document.getElementById("vp-video"); if (v) { v.pause(); v.currentTime = 1.2; } });
  await wait(500);
  const videoOk = await page.evaluate(() => { const v = document.getElementById("vp-video"); return v ? {w: v.videoWidth, err: !!v.error} : null; });
  if (!videoOk || !videoOk.w) notes.push(`${tag}: preview <video> not playing (${JSON.stringify(videoOk)})`);
  await shot(page, `06a-video-preview-modal_${tag}.png`);
  if (collect) Object.assign(styles, await collectStyles(page, "preview"));
  await page.evaluate(() => document.getElementById("vp-info").scrollTop = 600);
  await shot(page, `06b-video-preview-modal-scrolled_${tag}.png`);
  await page.keyboard.press("Escape");
  // 6c. cover-only preview from keyword list
  await page.click('.nav-tab[data-tab="keywords"]');
  await page.locator("#kw-list .v-thumb").nth(3).click();
  await page.waitForSelector("#video-preview-modal.open");
  await wait(600);
  await shot(page, `06c-preview-from-search-not-downloaded_${tag}.png`);
  await page.keyboard.press("Escape");
  // 8g. error modal
  mock.s.searchMode = "error";
  await context.unroute("**/*");
  await context.route("**/*", async route => {
    const u = new URL(route.request().url());
    if (u.pathname === "/api/search/progress") return route.fulfill({contentType: "application/json", body: JSON.stringify({done: true, error: "微信视频号页面一直没连上（等了 180 秒）", recovery: "上网设置已恢复并核对。", networkChanged: false, nextSteps: ["完全退出微信再重开，打开视频号随便点开一条视频；", "再点一次「搜索视频」。"]})});
    return mock.handler(route);
  });
  await page.click("#kw-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await wait(1800);
  await shot(page, `08g-search-error-modal_${tag}.png`);
  await page.evaluate(() => document.getElementById("consent-modal").classList.remove("open"));
  if (!BASELINE) {
    await context.unroute("**/*");
    await context.route("**/*", mock.handler);
    mock.s.searchMode = "done";
    await page.click("#kw-search-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  }
  if (BASELINE) {
    await page.click('.nav-tab[data-tab="bloggers"]');
    await shot(page, `10c-blocklist_${tag}.png`);
    await page.click('[data-pool-side="search"]');
    await page.fill("#blogger-search-input", "升学");
    await page.click("#blogger-search-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
    await page.evaluate(() => { const t = document.getElementById("toast"); if (t) t.classList.remove("show"); });
  await shot(page, `10d-account-search-block-action_${tag}.png`);
    mock.s.updateAvailable = true;
    await boot(page);
    await page.waitForSelector("#update-now-btn", {state: "visible"});
    await page.click("#update-now-btn");
    await page.waitForSelector("#update-modal.open");
    await shot(page, `11a-update-available-notes_${tag}.png`);
    await page.click("#cancel-update-btn");
    await page.click("#conn-btn");
    await shot(page, `11b-current-release_${tag}.png`);
    await page.goto(`${ORIGIN}/company-download.html`);
    await shot(page, `12-company-download_${tag}.png`);
    await context.close();
    return styles;
  }
  // 10. 关键词结果统一确认屏蔽；名单可解除或移入博主池
  await page.locator("#kw-list .video-row").first().hover();
  await shot(page, `09h-keyword-block-action_${tag}.png`);
  const beforeCancelRows = await page.locator("#kw-list .video-row").count();
  await page.locator("#kw-list [data-block-username]").first().click();
  await page.waitForSelector("#block-confirm-modal.open");
  await shot(page, `10a-block-pool-confirm_${tag}.png`);
  await page.click("#cancel-block-btn");
  if (await page.locator("#kw-list .video-row").count() !== beforeCancelRows || mock.s.blockedAccounts.length !== 2) {
    throw new Error(`${tag}: 取消屏蔽不应改变结果或名单`);
  }
  await page.locator("#kw-list [data-block-username]").first().click();
  await page.waitForSelector("#block-confirm-modal.open");
  await page.click("#confirm-block-btn");
  await page.waitForFunction(() => !document.getElementById("block-confirm-modal").classList.contains("open"));
  await shot(page, `10b-keyword-blocked-immediate_${tag}.png`);
  await page.click('.nav-tab[data-tab="bloggers"]');
  await page.click('[data-pool-side="pool"]');
  await page.locator("#blogger-pool-list .pool-account-filter").first().click();
  const poolRowsBefore = await page.locator("#pool-video-list .video-row").evaluateAll(rows => rows.map(row => row.dataset.videoId));
  if (process.env.SKIP_FILTER_ASSERT !== "1" && poolRowsBefore.length !== 4) throw new Error(`${tag}: 筛选后应为 4 条，实际 ${poolRowsBefore.length} 条`);
  const poolLayoutBefore = await page.evaluate(() => ({
    columns: getComputedStyle(document.getElementById("pool-layout")).gridTemplateColumns,
    mainHidden: document.getElementById("pool-main").hidden,
  }));
  await page.click('[data-pool-side="blocklist"]');
  const poolLayoutAfter = await page.evaluate(() => ({
    columns: getComputedStyle(document.getElementById("pool-layout")).gridTemplateColumns,
    mainHidden: document.getElementById("pool-main").hidden,
  }));
  if (process.env.SKIP_LAYOUT_ASSERT !== "1" && (poolLayoutBefore.mainHidden || poolLayoutAfter.mainHidden || poolLayoutBefore.columns !== poolLayoutAfter.columns)) {
    throw new Error(`${tag}: 屏蔽名单不得改变两栏布局 ${JSON.stringify({poolLayoutBefore, poolLayoutAfter})}`);
  }
  const poolRowsAfter = await page.locator("#pool-video-list .video-row").evaluateAll(rows => rows.map(row => row.dataset.videoId));
  if (process.env.SKIP_FILTER_ASSERT !== "1" && JSON.stringify(poolRowsBefore) !== JSON.stringify(poolRowsAfter)) {
    throw new Error(`${tag}: 切换屏蔽名单不得重置右侧筛选 ${JSON.stringify({poolRowsBefore, poolRowsAfter})}`);
  }
  await shot(page, `10c-blocklist_${tag}.png`);
  await page.click('[data-pool-side="pool"]');
  if (await page.locator("#pool-video-list .video-row").count() === 4) {
    await page.locator("#blogger-pool-list .pool-account-filter").first().click();
  }
  await page.locator('#pool-pagination [data-page-move="bloggers"][data-page="2"]').first().click();
  const secondPageBefore = await page.locator("#pool-video-list .video-row").evaluateAll(rows => rows.map(row => row.dataset.videoId));
  await page.click('[data-pool-side="blocklist"]');
  const secondPageAfter = await page.locator("#pool-video-list .video-row").evaluateAll(rows => rows.map(row => row.dataset.videoId));
  const currentPage = await page.locator('#pool-pagination [aria-current="page"]').textContent();
  if (process.env.SKIP_FILTER_ASSERT !== "1" && (JSON.stringify(secondPageBefore) !== JSON.stringify(secondPageAfter) || currentPage !== "2")) {
    throw new Error(`${tag}: 切换屏蔽名单不得重置页码 ${JSON.stringify({secondPageBefore, secondPageAfter, currentPage})}`);
  }
  const movedUsername = await page.locator("#blocklist-list [data-block-move-pool]").first().getAttribute("data-block-move-pool");
  await page.locator("#blocklist-list [data-block-move-pool]").first().click();
  await page.waitForFunction(username => !document.querySelector(`[data-blocked-user="${username}"]`), movedUsername);
  if (!mock.s.poolBloggers.some(item => item.username === movedUsername && item.note === "")) {
    throw new Error(`${tag}: 移入博主池应解除屏蔽并清空备注`);
  }
  while (await page.locator("#blocklist-list [data-block-remove]").count()) {
    await page.locator("#blocklist-list [data-block-remove]").first().click();
    await wait(180);
  }
  await shot(page, `10c2-blocklist-empty_${tag}.png`);
  await page.click('[data-pool-side="search"]');
  await page.fill("#blogger-search-input", "升学");
  await page.click("#blogger-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  await page.locator("#blogger-search-list .blogger-card").first().hover();
  if (!(await page.locator("#blogger-search-list [data-block-username]").count())) {
    throw new Error(`${tag}: 搜博主卡片应有屏蔽入口`);
  }
  const btnLayout = await page.locator("#blogger-search-list .blogger-card").first().locator(".blogger-actions .btn").evaluateAll(btns => {
    const rects = btns.map(b => b.getBoundingClientRect());
    return {
      texts: btns.map(b => b.textContent.trim()),
      widths: rects.map(r => Math.round(r.width)),
      heights: rects.map(r => Math.round(r.height)),
      tops: rects.map(r => Math.round(r.top)),
      rightOverflow: rects.some(r => r.right > window.innerWidth),
    };
  });
  if (btnLayout.texts.length !== 3 || btnLayout.texts[0] !== "屏蔽" || btnLayout.texts[1] !== "看最近作品"
      || new Set(btnLayout.widths).size !== 1 || new Set(btnLayout.heights).size !== 1
      || Math.max(...btnLayout.tops) - Math.min(...btnLayout.tops) > 1 || btnLayout.rightOverflow) {
    throw new Error(`${tag}: 搜博主卡片按钮排版异常 ${JSON.stringify(btnLayout)}`);
  }
  await page.evaluate(() => { const t = document.getElementById("toast"); if (t) t.classList.remove("show"); });
  await shot(page, `10d-account-search-block-action_${tag}.png`);
  await page.locator("#blogger-search-list .blogger-card").first().locator("[data-block-username]").click();
  await page.waitForSelector("#block-confirm-modal.open");
  await shot(page, `10e-account-search-block-confirm_${tag}.png`);
  await page.click("#confirm-block-btn");
  await page.waitForFunction(() => !document.getElementById("block-confirm-modal").classList.contains("open"));
  await shot(page, `10f-account-search-blocked-card_${tag}.png`);
  // 11. 当前版与新版更新说明
  mock.s.updateAvailable = true;
  await boot(page);
  await page.waitForSelector("#update-now-btn", {state: "visible"});
  await page.click("#update-now-btn");
  await page.waitForSelector("#update-modal.open");
  await shot(page, `11a-update-available-notes_${tag}.png`);
  await page.click("#cancel-update-btn");
  await page.click("#conn-btn");
  await page.click("#current-version-btn");
  await page.waitForSelector("#current-release-modal.open");
  await shot(page, `11b-current-release_${tag}.png`);
  await page.click('#current-release-modal .modal-foot .btn-primary');
  // 12. 公司下载页
  await page.goto(`${ORIGIN}/company-download.html`);
  await shot(page, `12-company-download_${tag}.png`);

  // 13. V1.2.0 粘贴视频号链接全流程
  mock.s.tasksMode = "empty";
  mock.s.customTasks = [];
  mock.s.updateAvailable = false;
  mock.s.poolBloggers = [M.BLOGGERS[0]];
  mock.s.blockedAccounts = [{username: "v2_matrix@finder", nickname: "广州升学矩阵号", addedAt: M.NOW, avatarUrl: "/api/pool/avatar?u=0"}];
  await boot(page);
  await shot(page, `13a-links-entry_${tag}.png`);
  const entryBtnLayout = await page.evaluate(() => {
    const searchRect = document.getElementById("kw-search-btn").getBoundingClientRect();
    const pasteRect = document.getElementById("kw-paste-links-btn").getBoundingClientRect();
    const checkLabel = document.getElementById("kw-auto-download-label");
    const checkRect = checkLabel.getBoundingClientRect();
    return {
      searchLeftOfPaste: searchRect.right <= pasteRect.left,
      sameTop: Math.abs(searchRect.top - pasteRect.top) <= 1,
      sameHeight: Math.abs(searchRect.height - pasteRect.height) <= 1,
      checkText: checkLabel.textContent.trim(),
      checkAlignedWithSearch: Math.abs((checkRect.left + checkRect.right) / 2 - (searchRect.left + searchRect.right) / 2) <= 2 && checkRect.top > searchRect.bottom,
      rightOverflow: pasteRect.right > window.innerWidth,
    };
  });
  if (process.env.SKIP_LAYOUT_ASSERT !== "1" && (!entryBtnLayout.searchLeftOfPaste || !entryBtnLayout.sameTop || !entryBtnLayout.sameHeight || entryBtnLayout.checkText !== "搜索并下载视频" || !entryBtnLayout.checkAlignedWithSearch || entryBtnLayout.rightOverflow)) {
    throw new Error(`${tag}: 搜索框按钮或勾选框排版异常 ${JSON.stringify(entryBtnLayout)}`);
  }
  await page.click("#kw-paste-links-btn");
  await page.waitForSelector("#paste-links-modal.open");
  await shot(page, `13b-links-modal-empty_${tag}.png`);
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "【推荐】https://weixin.qq.com/sph/A35uegihHN 复制打开");
  await page.click("#paste-link-add-btn");
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="1"]', "https://channels.weixin.qq.com/finder-preview/pages/sph?id=B88demoXYZ");
  await page.click("#paste-link-add-btn");
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="2"]', "https://weixin.qq.com/sph/C99demo123");
  await page.click("#paste-link-add-btn");
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="3"]', "https://example.com/not-a-video");
  await wait(150);
  await shot(page, `13c-links-modal-filled_${tag}.png`);
  while (await page.locator("#paste-links-rows .paste-link-row").count() > 1) {
    await page.locator("#paste-links-rows [data-remove-link-row]").last().click();
  }
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "https://example.com/only-invalid");
  await page.click("#confirm-paste-links-btn");
  await wait(150);
  await shot(page, `13d-links-modal-invalid_${tag}.png`);
  const demoLines = [
    "【推荐】https://weixin.qq.com/sph/A35uegihHN 复制打开",
    "https://channels.weixin.qq.com/finder-preview/pages/sph?id=B88demoXYZ",
    "https://weixin.qq.com/sph/C99demo123",
    "https://weixin.qq.com/sph/INVALID999",
    "https://example.com/not-a-video",
  ];
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', demoLines[0]);
  for (let i = 1; i < demoLines.length; i++) {
    await page.click("#paste-link-add-btn");
    await page.fill(`#paste-links-rows .paste-link-input[data-link-index="${i}"]`, demoLines[i]);
  }
  mock.s.linkMode = "hold";
  await page.click("#confirm-paste-links-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await page.waitForFunction(() => document.getElementById("search-progress-headline")?.textContent.includes("正在解析链接"), null, {timeout: 8000});
  const linkProgressStages = await page.evaluate(() => ({
    barFourStep: document.getElementById("search-stage-bar")?.classList.contains("is-four-step"),
    visibleCount: document.querySelectorAll("#search-stage-bar .stage-step:not([hidden])").length,
    stage4Hidden: Boolean(document.getElementById("s-stage-4")?.hidden),
    stage5Text: document.getElementById("s-stage-5")?.textContent.trim(),
  }));
  if (process.env.SKIP_LAYOUT_ASSERT !== "1" && (!linkProgressStages.barFourStep || linkProgressStages.visibleCount !== 4 || !linkProgressStages.stage4Hidden || linkProgressStages.stage5Text !== "4. 恢复上网设置")) {
    throw new Error(`${tag}: 解析进度条四步展示异常 ${JSON.stringify(linkProgressStages)}`);
  }
  await shot(page, `13e-links-progress_${tag}.png`);
  mock.s.linkMode = "done";
  await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  await page.waitForSelector("#kw-failed-links:not([hidden])");
  const linksRowOverflow = await page.locator("#kw-list .video-row").first().evaluate(row => {
    const btns = [...row.querySelectorAll(".v-actions:not(.team-add-action) .btn")].map(b => b.getBoundingClientRect());
    const allBtns = [...row.querySelectorAll(".v-actions .btn")].map(b => b.getBoundingClientRect());
    const durRect = row.querySelector(".kw-duration-line")?.getBoundingClientRect();
    const overlap = allBtns.some((a, i) => allBtns.slice(i + 1).some(b => !(a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1)));
    const widths = btns.map(r => Math.round(r.width));
    const col1Aligned = btns.length === 4 && Math.abs(btns[0].left - btns[2].left) <= 1;
    const col2Aligned = btns.length === 4 && Math.abs(btns[1].left - btns[3].left) <= 1;
    const bottomAligned = Boolean(durRect && btns.length === 4 && Math.abs(btns[2].bottom - durRect.bottom) <= 2);
    return {count: btns.length, teamCount: row.querySelectorAll(".team-add-action .btn").length, overlap, sameWidth: new Set(widths).size === 1, col1Aligned, col2Aligned, bottomAligned, rightOverflow: allBtns.some(r => r.right > window.innerWidth)};
  });
  if (process.env.SKIP_LAYOUT_ASSERT !== "1" && (linksRowOverflow.count !== 4 || linksRowOverflow.teamCount !== 1 || linksRowOverflow.overlap || !linksRowOverflow.sameWidth || !linksRowOverflow.col1Aligned || !linksRowOverflow.col2Aligned || !linksRowOverflow.bottomAligned || linksRowOverflow.rightOverflow)) {
    throw new Error(`${tag}: 粘贴链接结果行按钮异常 ${JSON.stringify(linksRowOverflow)}`);
  }
  await shot(page, `13f-links-results_${tag}.png`, {fullPage: true});
  await page.locator("#kw-list [data-link-view-blogger]").first().click();
  await page.waitForSelector('#view-bloggers.active');
  await wait(300);
  await shot(page, `13g-links-view-blogger_${tag}.png`);

  await context.close();
  return styles;
}

async function runCase(browser, width, height, kind) {
  const tag = `${width}x${height}`;
  const {context, page, mock} = await newPage(browser, width, height);
  mock.s.tasksMode = kind === "directory" ? "full" : "empty";
  mock.s.searchMode = "done";
  if (kind === "directory") mock.s.autoDownload = true;
  if (kind === "company") {
    await page.goto(`${ORIGIN}/company-download.html`);
    await shot(page, `14-company-bad-notes_${tag}.png`);
    await context.close();
    return;
  }
  await boot(page);
  await addKeywords(page);
  if (kind === "directory") await page.check("#kw-auto-download");
  await page.click("#kw-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  if (kind === "directory") {
    await page.waitForSelector("#download-decision-view", {state: "visible"});
    await page.click("#auto-confirm-yes");
    await wait(1000);
    await shot(page, `13-directory-confirm_${tag}.png`);
  } else {
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
    await shot(page, `02-keywords-results_${tag}.png`);
  }
  await context.close();
}

async function runMobile(browser) {
  const {context, page, mock} = await newPage(browser, 390, 844);
  mock.s.searchMode = "done";
  await boot(page);
  await shot(page, `09a-mobile-keywords-empty_390x844.png`);
  await addKeywords(page);
  await page.click("#kw-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await shot(page, `09b-mobile-consent-modal_390x844.png`);
  await page.click("#confirm-consent-btn");
  await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"), null, {timeout: 8000});
  await wait(800);
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot(page, `09c-mobile-keywords-results_390x844.png`);
  await page.evaluate(() => document.querySelector("#kw-list").scrollIntoView({block: "start"}));
  await shot(page, `09d-mobile-keywords-results-list_390x844.png`);
  const overflow = await page.evaluate(() => ({docWidth: document.documentElement.scrollWidth, viewport: innerWidth}));
  notes.push(`mobile: document scrollWidth ${overflow.docWidth}px vs viewport ${overflow.viewport}px`);
  await page.screenshot({path: path.join(OUT, "09e-mobile-keywords-results-fullpage_390x844.png"), fullPage: true});
  await context.close();
}

async function runPlayTest() {
  const assert = require("node:assert/strict");
  const server = await startServer();
  const browser = await chromium.launch();
  try {
    const {context, page, mock} = await newPage(browser, 1440, 900);
    const user = M.BLOGGERS[0].username;
    mock.s.searchMode = "done";
    mock.s.updateAvailable = true;
    await boot(page);
    await addKeywords(page);

    const searchKeywords = async () => {
      await page.click('.nav-tab[data-tab="keywords"]');
      await page.click("#kw-search-btn");
      await page.waitForSelector("#consent-modal.open");
      await page.click("#confirm-consent-btn");
      await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    };
    const searchAccounts = async () => {
      await page.click('.nav-tab[data-tab="bloggers"]');
      await page.click('[data-pool-side="search"]');
      await page.fill("#blogger-search-input", "升学");
      await page.click("#blogger-search-btn");
      await page.waitForSelector("#consent-modal.open");
      await page.click("#confirm-consent-btn");
      await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    };
    const confirmFirstBlock = async expectedInPool => {
      await page.locator("#kw-list .video-row").first().hover();
      await page.locator("#kw-list [data-block-username]").first().click();
      await page.waitForSelector("#block-confirm-modal.open");
      assert.deepEqual(await page.locator("#block-confirm-modal button").allTextContents(), ["取消", "确认屏蔽"]);
      const message = await page.locator("#block-confirm-message").textContent();
      assert.equal(message.includes("会同时从博主池移出"), expectedInPool);
      await page.click("#confirm-block-btn");
      await page.waitForFunction(() => !document.getElementById("block-confirm-modal").classList.contains("open"));
    };

    await searchKeywords();
    const initialRows = await page.locator("#kw-list .video-row").count();
    const initialBlocked = mock.s.blockedAccounts.length;
    assert.ok(initialRows > 0);
    // 普通关键词搜视频结果行与粘贴链接一致为 4 个按钮，「加入预选」单独一行
    const kwPlainRow = page.locator("#kw-list .video-row:has([data-dl-video])").first();
    assert.equal(await page.locator("#kw-list .video-row.is-link-row").count(), 0);
    assert.equal(await kwPlainRow.locator(".v-actions:not(.team-add-action) .btn").count(), 4);
    assert.equal(await kwPlainRow.locator(".team-add-action .btn").count(), 1);
    assert.equal(await kwPlainRow.locator(".v-actions-secondary .btn").count(), 2);

    await page.locator("#kw-list .video-row").first().hover();
    await page.locator("#kw-list [data-block-username]").first().click();
    await page.waitForSelector("#block-confirm-modal.open");
    assert.deepEqual(await page.locator("#block-confirm-modal button").allTextContents(), ["取消", "确认屏蔽"]);
    assert.match(await page.locator("#block-confirm-message").textContent(), /会同时从博主池移出/);
    await page.click("#cancel-block-btn");
    assert.equal(await page.locator("#kw-list .video-row").count(), initialRows);
    assert.equal(mock.s.blockedAccounts.length, initialBlocked);
    assert.equal(mock.s.poolBloggers.some(item => item.username === user), true);

    await confirmFirstBlock(true);
    assert.equal(mock.s.poolBloggers.some(item => item.username === user), false);
    assert.equal(mock.s.blockedAccounts.some(item => item.username === user), true);
    assert.equal(await page.locator(`#kw-list [data-block-username="${user}"]`).count(), 0);
    assert.match(await page.locator("#kw-blocked-note").textContent(), /已隐藏 [1-9]\d* 条/);
    await searchKeywords();
    assert.equal(await page.locator(`#kw-list [data-block-username="${user}"]`).count(), 0);

    await page.click('.nav-tab[data-tab="bloggers"]');
    await page.click('[data-pool-side="blocklist"]');
    assert.equal(await page.locator(`[data-blocked-user="${user}"] button`).allTextContents().then(items => items.join(",")), "解除屏蔽,移入博主池");
    await page.locator(`[data-blocked-user="${user}"] [data-block-remove]`).click();
    await page.waitForSelector(`[data-blocked-user="${user}"]`, {state: "detached"});
    assert.equal(mock.s.blockedAccounts.some(item => item.username === user), false);
    assert.equal(mock.s.poolBloggers.some(item => item.username === user), false);
    await searchKeywords();
    assert.ok(await page.locator(`#kw-list [data-block-username="${user}"]`).count() > 0);

    await confirmFirstBlock(false);
    assert.equal(mock.s.poolBloggers.some(item => item.username === user), false);
    assert.equal(mock.s.blockedAccounts.some(item => item.username === user), true);
    await searchKeywords();
    assert.equal(await page.locator(`#kw-list [data-block-username="${user}"]`).count(), 0);

    await searchAccounts();
    assert.equal(await page.locator(`#blogger-search-list [data-account-user="${user}"]`).count(), 0);
    // 搜博主结果卡片应有「屏蔽」「看最近作品」「+ 加入博主池 / 已在博主池」，同宽同高一行排开。
    const secondCardUser = M.BLOGGERS[1].username;
    const secondCard = page.locator(`#blogger-search-list [data-account-user="${secondCardUser}"]`);
    assert.equal(await secondCard.count(), 1);
    const cardBtns = await secondCard.locator(".blogger-actions .btn").evaluateAll(btns => btns.map(b => {
      const r = b.getBoundingClientRect();
      return {text: b.textContent.trim(), w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top)};
    }));
    assert.deepEqual(cardBtns.map(b => b.text), ["屏蔽", "看最近作品", "已在博主池"]);
    assert.equal(new Set(cardBtns.map(b => b.w)).size, 1);
    assert.equal(new Set(cardBtns.map(b => b.h)).size, 1);
    assert.ok(Math.max(...cardBtns.map(b => b.top)) - Math.min(...cardBtns.map(b => b.top)) <= 1);
    // 先把 secondCardUser 选进左栏“已选”，点「屏蔽」后点「取消」什么都不变。
    await secondCard.locator(".pool-check").check();
    assert.match(await page.locator("#pool-selected-count").textContent(), /已选 1 位/);
    const poolCountBefore = Number(await page.locator("#nav-pool-count").textContent());
    await secondCard.locator("[data-block-username]").click();
    await page.waitForSelector("#block-confirm-modal.open");
    assert.deepEqual(await page.locator("#block-confirm-modal button").allTextContents(), ["取消", "确认屏蔽"]);
    assert.match(await page.locator("#block-confirm-message").textContent(), /会同时从博主池移出/);
    await page.click("#cancel-block-btn");
    assert.equal(mock.s.poolBloggers.some(item => item.username === secondCardUser), true);
    assert.equal(await secondCard.locator(".pool-check").isChecked(), true);
    // 确认屏蔽已在博主池的号：人数减 1、卡片留在原地变灰、左栏已选移除、看最近作品仍可点。
    await secondCard.locator("[data-block-username]").click();
    await page.waitForSelector("#block-confirm-modal.open");
    await page.click("#confirm-block-btn");
    await page.waitForFunction(() => !document.getElementById("block-confirm-modal").classList.contains("open"));
    assert.equal(Number(await page.locator("#nav-pool-count").textContent()), poolCountBefore - 1);
    assert.equal(Number(await page.locator("#pool-side-count").textContent()), poolCountBefore - 1);
    assert.equal(mock.s.poolBloggers.some(item => item.username === secondCardUser), false);
    assert.equal(await secondCard.count(), 1);
    assert.ok(await secondCard.evaluate(el => el.classList.contains("is-blocked")));
    assert.equal(await secondCard.locator(".pool-check").isChecked(), false);
    assert.equal(await secondCard.locator(".pool-check").isDisabled(), true);
    assert.equal(await page.locator("#pool-selected-list .pool-selected-row").count(), 0);
    assert.deepEqual(await secondCard.locator(".blogger-actions .btn").allTextContents(), ["已屏蔽", "看最近作品", "+ 加入博主池"]);
    assert.equal(await secondCard.locator(".blogger-actions .btn").nth(0).isDisabled(), true);
    assert.equal(await secondCard.locator(".blogger-actions .btn").nth(1).isDisabled(), false);
    assert.equal(await secondCard.locator(".blogger-actions .btn").nth(2).isDisabled(), true);
    assert.match(await secondCard.locator(".blogger-actions .btn").nth(2).getAttribute("title"), /已屏蔽，去屏蔽名单解除/);
    // 灰卡片点「看最近作品」照常可点并拉到作品；即使先勾选正常博主并勾了「顺便下载视频」，点灰卡片也不开启顺便下载，也不能导出屏蔽账号作品。
    const normalCardUser = M.BLOGGERS[2].username;
    await page.check(`#blogger-search-list .pool-check[data-pool-user="${normalCardUser}"]`);
    await page.check("#pool-auto-download");
    const exportsBeforeBlockedView = mock.s.exportCalls || 0;
    await secondCard.locator("[data-live-view-blogger]").click();
    await page.waitForSelector("#consent-modal.open");
    assert.equal(mock.s.lastPoolConsentAutoDownload, false);
    assert.equal((await page.locator("#consent-explainer").textContent()).includes("搜完会先问你要不要下载"), false);
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.deepEqual(mock.s.poolUsernames, [secondCardUser]);
    await page.check("#pool-select-all");
    await page.click("#dock-export-btn");
    assert.match(await page.locator("#toast").textContent(), /已屏蔽账号的作品不能导出/);
    assert.equal(mock.s.exportCalls || 0, exportsBeforeBlockedView);
    await page.uncheck("#pool-auto-download");
    await page.click('[data-pool-result="search"]');
    await page.uncheck(`#blogger-search-list .pool-check[data-pool-user="${normalCardUser}"]`);
    // 去屏蔽名单「解除屏蔽」后回到搜博主页，灰卡片恢复正常；「移入博主池」后显示「已在博主池」。
    await page.click('[data-pool-side="blocklist"]');
    await page.locator(`[data-blocked-user="${secondCardUser}"] [data-block-remove]`).click();
    await page.waitForSelector(`[data-blocked-user="${secondCardUser}"]`, {state: "detached"});
    await page.click('[data-pool-side="search"]');
    assert.equal(await secondCard.evaluate(el => el.classList.contains("is-blocked")), false);
    assert.equal(await secondCard.locator(".pool-check").isDisabled(), false);
    assert.deepEqual(await secondCard.locator(".blogger-actions .btn").allTextContents(), ["屏蔽", "看最近作品", "+ 加入博主池"]);
    // 屏蔽不在博主池的号：框里不含“会同时从博主池移出”，确认后留原地变灰，再搜不再出现。
    await secondCard.locator("[data-block-username]").click();
    await page.waitForSelector("#block-confirm-modal.open");
    assert.equal((await page.locator("#block-confirm-message").textContent()).includes("会同时从博主池移出"), false);
    await page.click("#confirm-block-btn");
    await page.waitForFunction(() => !document.getElementById("block-confirm-modal").classList.contains("open"));
    assert.ok(await secondCard.evaluate(el => el.classList.contains("is-blocked")));
    await page.click('[data-pool-side="blocklist"]');
    await page.locator(`[data-blocked-user="${secondCardUser}"] [data-block-move-pool]`).click();
    await page.waitForSelector(`[data-blocked-user="${secondCardUser}"]`, {state: "detached"});
    await page.click('[data-pool-side="search"]');
    assert.equal(await secondCard.evaluate(el => el.classList.contains("is-blocked")), false);
    assert.deepEqual(await secondCard.locator(".blogger-actions .btn").allTextContents(), ["屏蔽", "看最近作品", "已在博主池"]);
    // 重搜博主时，之前在关键词页屏蔽的 user 不再出现。
    await searchAccounts();
    assert.equal(await page.locator(`#blogger-search-list [data-account-user="${user}"]`).count(), 0);
    await page.click('[data-pool-side="pool"]');
    assert.equal(await page.locator("#blogger-pool-list [data-block-username]").count(), 0);

    await page.click('[data-pool-side="blocklist"]');
    await page.locator(`[data-blocked-user="${user}"] [data-block-move-pool]`).click();
    await page.waitForSelector(`[data-blocked-user="${user}"]`, {state: "detached"});
    assert.equal(mock.s.blockedAccounts.some(item => item.username === user), false);
    assert.equal(mock.s.poolBloggers.some(item => item.username === user && item.note === ""), true);
    assert.match(await page.locator("#toast").textContent(), /已移入博主池/);
    await searchKeywords();
    assert.ok(await page.locator(`#kw-list [data-block-username="${user}"]`).count() > 0);
    await searchAccounts();
    assert.equal(await page.locator(`#blogger-search-list [data-account-user="${user}"]`).count(), 1);
    assert.equal(await page.locator(`#blogger-search-list [data-account-user="${user}"] [data-block-username]`).count(), 1);

    await page.click('[data-pool-side="pool"]');
    await page.check(`#blogger-pool-list .pool-check[data-pool-user="${user}"]`);
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.deepEqual(mock.s.poolUsernames, [user]);
    assert.equal(await page.locator("#pool-video-list [data-block-username]").count(), 0);

    const other = M.BLOGGERS[1].username;
    await page.check(`#blogger-pool-list .pool-check[data-pool-user="${other}"]`);
    // A 页仍勾选甲、乙；B 页先屏蔽甲，准备时只能保留乙。
    mock.s.poolBloggers = mock.s.poolBloggers.filter(item => item.username !== user);
    if (!mock.s.blockedAccounts.some(item => item.username === user)) {
      mock.s.blockedAccounts.push({username: user, nickname: M.BLOGGERS[0].nickname});
    }
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    assert.match(await page.locator("#consent-explainer").textContent(), /拉取 1 位博主/);
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.deepEqual(mock.s.poolUsernames, [other]);

    // 乙的确认框已打开，B 页随后屏蔽乙；确认不得新增有效拉取任务。
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    const startsBeforeInvalid = mock.s.poolStartCalls || 0;
    mock.s.poolBloggers = mock.s.poolBloggers.filter(item => item.username !== other);
    if (!mock.s.blockedAccounts.some(item => item.username === other)) {
      mock.s.blockedAccounts.push({username: other, nickname: M.BLOGGERS[1].nickname});
    }
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.equal(mock.s.poolStartCalls || 0, startsBeforeInvalid);
    assert.match(await page.locator("#toast").textContent(), /没有开始拉取/);

    // 正常勾选丙后再由 B 页屏蔽，准备阶段不打开确认框、不开始任务。
    const third = M.BLOGGERS[2].username;
    await page.check(`#blogger-pool-list .pool-check[data-pool-user="${third}"]`);
    mock.s.poolBloggers = mock.s.poolBloggers.filter(item => item.username !== third);
    if (!mock.s.blockedAccounts.some(item => item.username === third)) {
      mock.s.blockedAccounts.push({username: third, nickname: M.BLOGGERS[2].nickname});
    }
    await page.click("#pool-refresh-btn");
    await page.waitForFunction(() => document.getElementById("toast").textContent.includes("重新选择正常博主"));
    assert.equal(await page.locator("#consent-modal.open").count(), 0);
    assert.equal(mock.s.poolStartCalls || 0, startsBeforeInvalid);

    // 空池里的正常搜博主结果：卡片单选和搜索多选都可以直接拉作品。
    mock.s.poolBloggers = [];
    mock.s.blockedAccounts = [];
    await boot(page);
    await searchAccounts();
    const outside = M.BLOGGERS[0].username;
    assert.equal(mock.s.poolBloggers.some(item => item.username === outside), false);
    await page.locator(`#blogger-search-list [data-account-user="${outside}"] [data-live-view-blogger]`).click();
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.deepEqual(mock.s.poolUsernames, [outside]);

    await page.click('[data-pool-side="search"]');
    await page.click('[data-pool-result="search"]');
    const multi = [M.BLOGGERS[0].username, M.BLOGGERS[1].username];
    for (const username of multi) {
      await page.check(`#blogger-search-list .pool-check[data-pool-user="${username}"]`);
    }
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    assert.match(await page.locator("#consent-explainer").textContent(), /拉取 2 位博主/);
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.deepEqual(new Set(mock.s.poolUsernames), new Set(multi));
    assert.equal(mock.s.poolBloggers.length, 0);

    // 两页交错统计重放：A 页旧列表含甲、乙，点顺便下载 1 条时助手因 B 页刚屏蔽甲而返回实际接收任务 [乙]；
    // 乙下载完成后，进度与完成统计按助手返回任务计算，应显示下好 1 条、没下成 0 条。
    const thirdUser = M.BLOGGERS[2].username;
    mock.s.poolBloggers = [M.BLOGGERS[1], M.BLOGGERS[2]];
    mock.s.blockedAccounts = [];
    await boot(page);
    const raceRows = M.makeRows(2, null, {prefix: "race"}).map((row, idx) => ({
      ...row,
      id: idx === 0 ? "race_w1" : "race_w2",
      blogger: idx === 0 ? M.BLOGGERS[1].nickname : M.BLOGGERS[2].nickname,
      bloggerUsername: idx === 0 ? other : thirdUser,
      forward: idx === 0 ? 9000 : 5000,
    }));
    mock.s.poolAutoRowsOverride = raceRows;
    mock.s.downloadDecisionOverride = {
      batchId: "b-race", radarFolder: "博主池_20261203", tasks: [{workId: "race_w2"}],
    };
    mock.s.tasksOverride = {
      tasks: [{
        taskKey: "博主池_20261203::race_w2", workId: "race_w2", title: raceRows[1].shortTitle || "",
        desc: raceRows[1].desc, blogger: raceRows[1].blogger, date: raceRows[1].date,
        published: raceRows[1].published, duration: raceRows[1].duration,
        forward: raceRows[1].forward, fav: raceRows[1].fav, like: raceRows[1].like, comment: raceRows[1].comment,
        radarFolder: "博主池_20261203", mode: "video", step: "done", updatedAt: M.NOW,
        files: {"视频": "视频号素材/demo/race_w2.mp4"},
      }],
      running: false,
      activeBatches: [],
      materialDir: "/tmp/demo-topic-radar/materials",
    };
    await page.click('.nav-tab[data-tab="bloggers"]');
    await page.click('[data-pool-side="pool"]');
    await page.check(`#blogger-pool-list .pool-check[data-pool-user="${other}"]`);
    await page.check(`#blogger-pool-list .pool-check[data-pool-user="${thirdUser}"]`);
    await page.check("#pool-auto-download");
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForSelector("#download-decision-view:not([hidden])");
    await page.fill("#auto-confirm-count", "1");
    await page.click("#auto-confirm-yes");
    await page.waitForSelector("#download-complete-view:not([hidden])");
    assert.equal(await page.locator("#auto-complete-summary").textContent(), "下载已结束：下好 1 条，没下成 0 条");
    assert.equal((await page.locator("#pool-failed-results").textContent()).includes("没下成"), false);
    await page.click("#auto-show-results");
    await page.uncheck("#pool-auto-download");
    mock.s.poolAutoRowsOverride = null;
    mock.s.downloadDecisionOverride = null;
    mock.s.tasksOverride = null;

    await page.click("#conn-btn");
    await page.click("#current-version-btn");
    await page.waitForSelector("#current-release-modal.open");
    assert.match(await page.locator("#current-release-title").textContent(), /V1\.1\.0/);
    assert.ok(await page.locator("#current-release-notes li").count() > 0);
    await page.click("#current-release-modal .modal-foot .btn-primary");
    await page.click("#update-now-btn");
    await page.waitForSelector("#update-modal.open");
    assert.match(await page.locator("#update-version-text").textContent(), /V1\.2\.0/);
    assert.equal(await page.locator("#update-release-notes li").count(), 2);
    await page.click("#cancel-update-btn");

    // V1.2.0 粘贴视频号链接全流程交互验收
    mock.s.poolBloggers = [M.BLOGGERS[0]];
    mock.s.blockedAccounts = [{username: "v2_matrix@finder", nickname: "广州升学矩阵号", addedAt: M.NOW, avatarUrl: "/api/pool/avatar?u=0"}];
    mock.s.linkMode = "done";
    mock.s.tasksMode = "empty";
    mock.s.customTasks = [];
    await boot(page);
    await page.click("#kw-paste-links-btn");
    await page.waitForSelector("#paste-links-modal.open");
    assert.equal(await page.locator("#paste-links-rows .paste-link-row").count(), 1);
    const linkStartsBeforeInvalid = mock.s.linkStartCalls || 0;
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "只有一段普通文字和 https://example.com/1");
    await page.click("#confirm-paste-links-btn");
    assert.equal(await page.locator("#paste-links-modal.open").count(), 1);
    assert.equal(await page.locator("#paste-links-hint").textContent(), "没找到视频号链接");
    assert.equal(mock.s.linkStartCalls || 0, linkStartsBeforeInvalid);

    const testLinks = [
      "【热推】https://weixin.qq.com/sph/A35uegihHN 复制打开",
      "https://channels.weixin.qq.com/finder-preview/pages/sph?id=A35uegihHN",
      "https://channels.weixin.qq.com/finder-preview/pages/sph?id=B88demoXYZ",
      "https://weixin.qq.com/sph/C99demo123",
      "https://example.com/not-sph",
    ];
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', testLinks[0]);
    for (let i = 1; i < testLinks.length; i++) {
      await page.click("#paste-link-add-btn");
      await page.fill(`#paste-links-rows .paste-link-input[data-link-index="${i}"]`, testLinks[i]);
    }
    assert.equal(await page.locator("#paste-links-rows .paste-link-row").count(), 5);
    assert.match(await page.locator("#paste-links-hint").textContent(), /已识别 3 条视频号链接（另有 1 条认不出来）/);
    await page.click("#confirm-paste-links-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.match(await page.locator("#kw-search-status").textContent(), /粘贴的链接 3 条/);
    assert.equal(await page.locator("#kw-list .video-row").count(), 3);
    assert.equal(await page.locator("#kw-list [data-block-username]").count(), 0);
    assert.equal(await page.locator("#kw-list .link-blocked-note").textContent(), "这个号在你的屏蔽名单里");
    assert.equal(await page.locator("#kw-failed-links .failed-links-title").textContent(), "1 条没解析出来");
    assert.deepEqual(
      await page.locator("#kw-list .video-row").nth(2).locator(".v-actions-secondary:not(.team-add-action) .btn").allTextContents(),
      ["加入博主池", "看近期作品"]
    );
    assert.equal(await page.locator("#kw-list .video-row").nth(2).locator(".team-add-action .btn").textContent(), "加入预选");

    // 下载一条（进队列）
    await page.locator("#kw-list .video-row").nth(2).locator("[data-dl-video]").click();
    await page.waitForSelector("#dl-modal.open");
    await page.click("#confirm-dl-btn");
    await page.waitForFunction(() => !document.getElementById("dl-modal").classList.contains("open"));
    await page.waitForFunction(() => document.querySelectorAll("#kw-list .video-row")[2]?.textContent.includes("排队中"));

    // 加入博主池
    await page.locator("#kw-list .video-row").nth(2).locator("[data-link-pool-add]").click();
    await page.waitForFunction(() => document.querySelectorAll("#kw-list .video-row")[2]?.textContent.includes("已在博主池"));
    assert.ok(mock.s.poolBloggers.some(b => b.username === "v2_new_observer@finder"));

    // 屏蔽名单里的号点「移入博主池」解除屏蔽并加入
    await page.locator("#kw-list .video-row").nth(1).locator("[data-block-move-pool]").click();
    await page.waitForFunction(() => document.querySelectorAll("#kw-list .link-blocked-note").length === 0);
    assert.equal(mock.s.blockedAccounts.some(b => b.username === "v2_matrix@finder"), false);
    assert.ok(mock.s.poolBloggers.some(b => b.username === "v2_matrix@finder"));

    // 复制失败链接
    await page.click("#copy-failed-links-btn");
    await page.waitForFunction(() => document.getElementById("toast")?.textContent.includes("已复制失败链接"));

    // 看博主近期作品：切到对标博主池，左栏已选放好该博主
    await page.locator("#kw-list .video-row").first().locator("[data-link-view-blogger]").click();
    await page.waitForSelector("#view-bloggers.active");
    assert.equal(await page.locator("#pool-selected-count").textContent(), "已选 1 位");
    assert.equal(await page.locator("#pool-refresh-btn").isDisabled(), false);
    assert.match(await page.locator("#pool-refresh-btn").textContent(), /查看已选博主的近期视频（1 位）/);

    // 1) 普通关键词搜索：与粘贴链接一致为 4 个按钮，预选按钮单独一行，且清空旧失败链接
    await page.click('.nav-tab[data-tab="keywords"]');
    await page.waitForSelector("#view-keywords.active");
    mock.s.searchMode = "done";
    await page.fill("#kw-input", "广州升学");
    await page.press("#kw-input", "Enter");
    await page.click("#kw-search-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.equal(await page.locator("#kw-failed-links").isVisible(), false);
    assert.equal(await page.locator("#kw-list .video-row.is-link-row").count(), 0);
    assert.equal(await page.locator("#kw-list .video-row").first().locator(".v-actions-secondary .btn").count(), 2);
    const kwRowBtnCount = await page.locator("#kw-list .video-row").first().locator(".v-actions:not(.team-add-action) .btn").count();
    assert.equal(kwRowBtnCount, 4);

    // 2) 超过 50 行的批量粘贴：非链接/重复占行不会挤掉后面有效链接，且 >50 条有效链接有截断提醒
    const bulkCases = [
      {
        lines: [...Array.from({length: 50}, (_, i) => `https://example.com/noise/${i}`), "https://weixin.qq.com/sph/KEEP51"],
        expectRows: 51,
        expectHint: /已识别 1 条视频号链接（另有 50 条认不出来）/,
      },
      {
        lines: [...Array.from({length: 50}, () => "https://weixin.qq.com/sph/DUP001"), "https://weixin.qq.com/sph/KEEP52"],
        expectRows: 51,
        expectHint: /已识别 2 条视频号链接$/,
      },
      {
        lines: Array.from({length: 55}, (_, i) => `https://weixin.qq.com/sph/UNIQ${i + 1}`),
        expectRows: 55,
        expectHint: /识别到 55 条视频号链接，本次只取前 50 条/,
      },
    ];
    for (const bc of bulkCases) {
      await page.click("#kw-paste-links-btn");
      await page.waitForSelector("#paste-links-modal.open");
      while (await page.locator("#paste-links-rows .paste-link-row").count() > 1) {
        await page.locator("#paste-links-rows [data-remove-link-row]").last().click();
      }
      await page.evaluate(text => {
        const input = document.querySelector('#paste-links-rows .paste-link-input[data-link-index="0"]');
        const dt = new DataTransfer();
        dt.setData("text/plain", text);
        input.dispatchEvent(new ClipboardEvent("paste", {bubbles: true, cancelable: true, clipboardData: dt}));
      }, bc.lines.join("\n"));
      assert.equal(await page.locator("#paste-links-rows .paste-link-row").count(), bc.expectRows);
      assert.equal(await page.locator("#paste-link-add-btn").isVisible(), true);
      assert.match(await page.locator("#paste-links-hint").textContent(), bc.expectHint);
      if (process.env.CHANGES_SHOT_DIR && bc.expectRows === 55) {
        await page.screenshot({path: path.join(process.env.CHANGES_SHOT_DIR, "links-bulk-55-after.jpg"), type: "jpeg", quality: 85});
      }
      if (bc.expectRows === 55) {
        await page.click("#confirm-paste-links-btn");
        await page.waitForSelector("#consent-modal.open");
        assert.match(await page.locator("#consent-explainer").textContent(), /识别到 55 条视频号链接，本次只解析前 50 条/);
        await page.click("#cancel-consent-btn");
        await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
      } else {
        await page.click("#cancel-paste-links-btn");
        await page.waitForFunction(() => !document.getElementById("paste-links-modal").classList.contains("open"));
      }
    }

    // 3) 只贴 2 条有效链接时：4 步进度条 + 精确返回 2 条成功且无失败栏
    await page.click("#kw-paste-links-btn");
    await page.waitForSelector("#paste-links-modal.open");
    while (await page.locator("#paste-links-rows .paste-link-row").count() > 1) {
      await page.locator("#paste-links-rows [data-remove-link-row]").last().click();
    }
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "https://weixin.qq.com/sph/A35uegihHN");
    await page.click("#paste-link-add-btn");
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="1"]', "https://weixin.qq.com/sph/B88demoXYZ");
    mock.s.linkMode = "hold";
    await page.click("#confirm-paste-links-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForFunction(() => document.getElementById("search-progress-headline")?.textContent.includes("正在解析链接"));
    assert.equal(await page.locator("#search-stage-bar.is-four-step").count(), 1);
    assert.equal(await page.locator("#search-stage-bar .stage-step:not([hidden])").count(), 4);
    assert.equal(await page.locator("#s-stage-5").textContent(), "4. 恢复上网设置");
    mock.s.linkMode = "done";
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.equal(await page.locator("#kw-list .video-row.is-link-row").count(), 2);
    assert.equal(await page.locator("#kw-failed-links").isVisible(), false);

    // 4) 微信始终没连上：弹窗报连接失败，关闭后下方列出全部可复制失败链接
    await page.click("#kw-paste-links-btn");
    await page.waitForSelector("#paste-links-modal.open");
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "https://example.com/unrecognized");
    await page.click("#paste-link-add-btn");
    await page.fill('#paste-links-rows .paste-link-input[data-link-index="1"]', "https://weixin.qq.com/sph/FAIL_NO_CONN");
    mock.s.linkMode = "error";
    await page.click("#confirm-paste-links-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForSelector("#consent-error-view:not([hidden])");
    await page.click("#cancel-consent-btn");
    await page.waitForFunction(() => !document.getElementById("consent-modal").classList.contains("open"));
    assert.equal(await page.locator("#kw-failed-links .failed-link-row").count(), 2);
    assert.match(await page.locator("#kw-failed-links").textContent(), /FAIL_NO_CONN.*微信没连上/);
    if (process.env.CHANGES_SHOT_DIR) {
      await page.screenshot({path: path.join(process.env.CHANGES_SHOT_DIR, "links-disconnect-failed-after.jpg"), type: "jpeg", quality: 85});
    }
    await page.click("#copy-failed-links-btn");
    await page.waitForFunction(() => document.getElementById("toast")?.textContent.includes("已复制失败链接"));

    await context.close();
    console.log("PLAY_TEST_OK: 屏蔽全流程、池外卡片与多选、池内旧勾选、旧确认、无效人选、版本说明与粘贴链接全流程均通过");
  } finally {
    await browser.close();
    server.kill();
  }
}

async function prepareTeamRows(page) {
  await boot(page);
  await addKeywords(page);
  await page.click("#kw-search-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await page.waitForSelector("#kw-list .video-row", {timeout: 10000});
}

async function runTeamCase(browser, width, height, includeMobile = false) {
  const tag = `${width}x${height}`;
  const {context, page, mock} = await newPage(browser, width, height);
  mock.s.tasksMode = "empty";
  mock.s.searchMode = "done";
  mock.s.poolMode = "done";
  const teamShot = (name, target = page) => shot(target, `${name}_${tag}.jpg`, {type: "jpeg", quality: 85});
  await prepareTeamRows(page);
  await teamShot("team-keywords");
  await page.click('.nav-tab[data-tab="bloggers"]');
  await page.click('[data-pool-side="pool"]');
  await wait(300);
  await page.locator("#blogger-pool-list .pool-check").first().evaluate(el => { if (!el.checked) el.click(); });
  await wait(300);
  await page.click("#pool-refresh-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await page.waitForSelector("#pool-video-list .video-row", {timeout: 10000});
  await teamShot("team-pool");
  if (BASELINE) { await context.close(); return; }

  await page.click('.nav-tab[data-tab="keywords"]');
  await page.click("#kw-paste-links-btn");
  await page.fill('#paste-links-rows .paste-link-input[data-link-index="0"]', "https://weixin.qq.com/sph/A35uegihHN");
  await page.click("#confirm-paste-links-btn");
  await page.waitForSelector("#consent-modal.open");
  await page.click("#confirm-consent-btn");
  await page.waitForSelector("#kw-list .video-row.is-link-row");
  await teamShot("team-links");

  await page.click('.nav-tab[data-tab="team"]');
  await page.waitForSelector("#team-identity-modal.open");
  await teamShot("team-identity-role");
  await page.fill("#team-profile-name", "同事A");
  await page.fill("#team-account-input", "普娃号");
  await page.press("#team-account-input", "Enter");
  await page.fill("#team-account-input", "牛娃号");
  await page.press("#team-account-input", "Enter");
  await teamShot("team-identity-names");
  await page.click("#team-profile-save-btn");
  await page.waitForFunction(() => !document.getElementById("team-identity-modal").classList.contains("open"));
  await wait(500);
  await teamShot("team-pre-empty");

  mock.s.teamPre = M.teamPreselection();
  mock.s.teamRecords = M.teamRecords();
  await page.evaluate(() => window.WXC_TEAM_OPEN());
  await wait(700);
  await teamShot("team-pre-list");
  await page.evaluate(() => document.querySelectorAll('[data-team-row]')[4]?.scrollIntoView({block: "center"}));
  await teamShot("team-pre-failure");
  await page.evaluate(() => document.querySelectorAll('[data-team-row]')[6]?.scrollIntoView({block: "center"}));
  await teamShot("team-pre-duplicates");
  mock.s.teamPre[0].hasVideo = false;
  mock.s.teamPre[0].hasScript = false;
  mock.s.teamPre[0].taskStep = "";
  await page.evaluate(() => window.WXC_TEAM_OPEN());
  await page.locator("[data-team-upload]").first().click();
  await page.waitForSelector("#team-script-confirm-modal.open");
  await teamShot("team-upload-confirm");
  await page.click('#team-script-confirm-modal [data-close="team-script-confirm-modal"]');
  await page.click("#team-submitted-tab");
  await teamShot("team-submitted");

  await page.goto(`${ORIGIN}/team/`);
  await page.evaluate(() => localStorage.removeItem(`wxc-team-session:${location.origin}`));
  await page.reload();
  await page.click("#team-login-leader");
  await teamShot("team-leader-setup");
  mock.s.teamLeaderConfigured = true;
  await page.reload();
  await page.click("#team-login-leader");
  await teamShot("team-leader-login");
  mock.s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
  await page.evaluate(() => localStorage.setItem(`wxc-team-session:${location.origin}`, "public-leader-token"));
  await page.reload();
  await page.waitForSelector("[data-team-record]");
  const extra = {...M.teamRecords()[0], id: "sub-new-c", submitter: "同事C", account: "新号", submittedTs: 1765000000 + 1000};
  mock.s.teamRecords.push(extra);
  for (let index = 0; index < 5; index++) {
    mock.s.teamRecords.push({...M.teamRecords()[1], id: `sub-filter-${index}`, submitter: `同事${String.fromCharCode(68 + index)}`, account: `账号${index + 4}`, submittedTs: 1765000000 + index});
  }
  await wait(3400);
  await teamShot("team-leader-new");
  await page.click("#team-new-box");
  await page.click("#team-person-btn");
  await page.click('[data-team-person="同事B"]');
  await page.click("#team-account-btn");
  await page.click('[data-team-account="牛娃号"]');
  await teamShot("team-leader-filter");
  await page.click("#team-person-btn");
  await page.click('[data-team-person="all"]');
  await page.click("#team-account-btn");
  await page.click('[data-team-account="all"]');
  mock.s.teamRecords.find(item => item.id === "sub-new-c").status = "confirmed";
  await page.click('[data-team-record="sub-pending-a"]');
  await page.waitForSelector("#team-detail:not([hidden])");
  await teamShot("team-leader-detail");
  await page.click("[data-team-detail-reject]");
  await teamShot("team-leader-reject");
  await page.fill("#team-reject-reason", "同类选题本周已经拍过，先不重复。");
  await page.click("#team-reject-confirm");
  await page.waitForFunction(() => document.getElementById("team-detail-title").textContent.includes("中考新政"));
  await teamShot("team-leader-next");
  await page.click("[data-team-detail-confirm]");
  await page.waitForFunction(() => document.getElementById("team-detail").hidden);
  await teamShot("team-leader-done");
  await page.click("#team-mobile-open-btn");
  await page.waitForSelector("#team-mobile-modal.open");
  await teamShot("team-leader-qr");
  await page.click('[data-team-close="mobile"]');
  await page.click('[data-team-status="confirmed"]');
  await teamShot("team-leader-confirmed");
  await context.close();

  if (includeMobile) {
    const mobile = await newPage(browser, 390, 844);
    mobile.mock.s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
    mobile.mock.s.teamLeaderConfigured = true;
    mobile.mock.s.teamRecords = M.teamRecords();
    const mp = mobile.page;
    await mp.goto(`${ORIGIN}/team/`);
    await mp.evaluate(() => localStorage.setItem(`wxc-team-session:${location.origin}`, "public-leader-token"));
    await mp.reload();
    await mp.waitForSelector("[data-team-record]");
    await shot(mp, "team-mobile-list_390x844.jpg", {type: "jpeg", quality: 85});
    const widths = await mp.evaluate(() => ({viewport: innerWidth, page: document.documentElement.scrollWidth}));
    if (widths.page > widths.viewport) throw new Error(`手机团队页横向溢出：${JSON.stringify(widths)}`);
    if (await mp.locator("#team-mobile-open-btn").isVisible()) throw new Error("手机上不应显示「用手机打开」");
    await mp.click('[data-team-record="sub-pending-a"]');
    await mp.waitForSelector("body.team-detail-open");
    await shot(mp, "team-mobile-detail_390x844.jpg", {type: "jpeg", quality: 85});
    const sizes = await mp.locator("#team-detail-foot .btn").evaluateAll(buttons => buttons.map(button => button.getBoundingClientRect().height));
    if (sizes.some(size => size < 44)) throw new Error(`手机审批按钮不足 44px：${sizes}`);
    await mp.click("[data-team-detail-reject]");
    await shot(mp, "team-mobile-reject_390x844.jpg", {type: "jpeg", quality: 85});
    await mp.click("#team-detail-back");
    if (await mp.locator("body.team-detail-open").count()) throw new Error("手机详情无法返回列表");
    await mobile.context.close();
  }
}

async function runTeamFlowTest() {
  const assert = require("assert");
  const server = await startServer();
  const browser = await chromium.launch();
  let page, mock;
  try {
    ({page, mock} = await newPage(browser, 1440, 900));
    mock.s.searchMode = "done";
    mock.s.poolBloggers = [];
    await prepareTeamRows(page);
    const firstBlogger = await page.locator("#kw-list [data-link-pool-add]").first().getAttribute("data-link-pool-add");
    await page.locator("#kw-list [data-link-pool-add]").first().click();
    assert.ok(mock.s.poolBloggers.some(item => item.username === firstBlogger));
    await page.locator("#kw-list [data-link-view-blogger]").first().click();
    await page.waitForSelector("#view-bloggers.active");
    await wait(300);
    await page.click("#pool-refresh-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForSelector("#pool-video-list .video-row");
    assert.equal(await page.locator("#pool-video-list .video-row").first().locator(".v-actions:not(.team-add-action) .btn").count(), 2);
    assert.equal(await page.locator("#pool-video-list [data-link-view-blogger], #pool-video-list [data-link-pool-add]").count(), 0);
    await page.click('.nav-tab[data-tab="keywords"]');
    await page.click('.nav-tab[data-tab="team"]');
    await page.fill("#team-profile-name", "同事A");
    await page.fill("#team-account-input", "普娃号");
    await page.press("#team-account-input", "Enter");
    await page.fill("#team-account-input", "牛娃号");
    await page.press("#team-account-input", "Enter");
    await page.click("#team-profile-save-btn");
    await page.waitForFunction(() => !document.getElementById("team-identity-modal").classList.contains("open"));
    await page.click('.nav-tab[data-tab="keywords"]');
    const firstAddBtn = page.locator("#kw-list [data-team-add]").first();
    await firstAddBtn.click();
    // M6: 点「加入预选」后原按钮立刻变为「已在预选」，移出后恢复
    await page.waitForFunction(() => document.querySelector("#kw-list [data-team-add]")?.textContent?.includes("已在预选"));
    await page.click('.nav-tab[data-tab="team"]');
    await page.waitForSelector("[data-team-row]");
    await page.locator("[data-team-remove]").first().click();
    await page.waitForFunction(() => !document.querySelector("[data-team-row]"));
    await page.click('.nav-tab[data-tab="keywords"]');
    assert.match(await firstAddBtn.textContent(), /加入预选/);
    await firstAddBtn.click();
    await page.waitForFunction(() => document.querySelector("#kw-list [data-team-add]")?.textContent?.includes("已在预选"));
    // 再从博主池加第二条，验证跨两批缺稿视频顺序确认并全部入队（M4）与单账号改名切换（M5）
    await page.click('.nav-tab[data-tab="bloggers"]');
    await page.locator("#pool-video-list [data-team-add]").nth(1).click();
    await page.waitForFunction(() => document.querySelectorAll("#pool-video-list [data-team-add]")[1]?.textContent?.includes("已在预选"));
    await page.click('.nav-tab[data-tab="team"]');
    await page.waitForFunction(() => document.querySelectorAll("[data-team-row]").length === 2);
    // M5: 切换为单个新账号后，已有未提交预选自动切换到新账号
    await page.click("#team-switch-identity-btn");
    await page.click('[data-team-account-remove="1"]');
    await page.click('[data-team-account-remove="0"]');
    await page.fill("#team-account-input", "新唯一号");
    await page.press("#team-account-input", "Enter");
    await page.click("#team-profile-save-btn");
    await page.waitForFunction(() => !document.getElementById("team-identity-modal").classList.contains("open"));
    assert.match(await page.locator(".team-account-static").first().textContent(), /给 新唯一号/);
    // M4: 跨两批勾选缺稿并开需要网络同意，逐批确认都入队并提交
    mock.s.taskPlanNeedsNetwork = true;
    await page.click("#team-select-all");
    await page.click("#team-upload-selected-btn");
    await page.waitForSelector("#team-script-confirm-modal.open");
    assert.match(await page.locator("#team-script-confirm-text").textContent(), /2 条还缺视频或口播稿/);
    await page.click("#team-script-confirm-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    mock.s.taskPlanNeedsNetwork = false;
    await page.waitForFunction(() => [...document.querySelectorAll("#team-pre-list [data-team-row]")].filter(r => r.textContent.includes("已提交")).length === 2, null, {timeout: 10000});
    await page.click("#team-switch-identity-btn");
    const popupPromise = page.waitForEvent("popup");
    await page.click("#team-role-leader-btn");
    const leader = await popupPromise;
    await leader.waitForLoadState();
    await leader.click("#team-login-leader");
    // M1: 领导口令无 6 位限制（支持 1 位非空口令）
    await leader.fill("#team-password", "8");
    await leader.fill("#team-password-confirm", "8");
    await leader.click("#team-password-submit");
    await leader.waitForSelector("[data-team-record]");
    assert.match(await leader.locator("#team-record-list").textContent(), /民校摇号新规/);
    // M7: 准备 4 条待审批（同事A 2条 + 追加同事B + 追加同事C），先筛选同事C处理最后一条后应留在当前筛选并提示“这位同事的都看完了”
    mock.s.teamRecords.push({...M.teamRecords()[3], id: "sub-third-tail", submitter: "同事B", account: "牛娃号", submittedTs: Date.now() + 5000});
    mock.s.teamRecords.push({...M.teamRecords()[2], id: "sub-fourth-c", submitter: "同事C", account: "丙号", status: "pending", submittedTs: Date.now() + 8000});
    await leader.waitForFunction(() => document.querySelectorAll("[data-team-record]").length === 4, null, {timeout: 10000});
    await leader.click("#team-person-btn");
    await leader.click('[data-team-person="同事C"]');
    await leader.waitForFunction(() => document.querySelectorAll("[data-team-record]").length === 1);
    await leader.click('[data-team-record="sub-fourth-c"]');
    await leader.click("[data-team-detail-confirm]");
    await leader.waitForFunction(() => document.getElementById("team-detail").hidden);
    assert.ok(await leader.locator('[data-team-person="同事C"]').evaluate(el => el.classList.contains("active")));
    assert.match(await leader.locator("#team-record-list").textContent(), /这位同事的都看完了/);
    await leader.click("#team-person-btn");
    await leader.click('[data-team-person="all"]');
    await leader.waitForFunction(() => document.querySelectorAll("[data-team-record]").length === 3);
    const orderedIds = await leader.locator("[data-team-record]").evaluateAll(els => els.map(el => el.dataset.teamRecord));
    await leader.locator(`[data-team-record="${orderedIds[1]}"]`).click();
    await leader.click("[data-team-detail-reject]");
    assert.deepEqual(await leader.locator("#team-detail-foot .btn").allTextContents(), ["取消", "确认驳回"]);
    await leader.click("[data-team-reject-cancel]");
    assert.deepEqual(await leader.locator("#team-detail-foot .btn").allTextContents(), ["驳回", "✓ 通过"]);
    await leader.click("[data-team-detail-reject]");
    await leader.fill("#team-reject-reason", "预览驳回原因");
    await leader.click("#team-reject-confirm");
    await leader.waitForFunction(expectedId => document.querySelector(".leader-list-item.active")?.dataset?.teamRecord === expectedId, orderedIds[2]);
    await leader.click("[data-team-detail-confirm]");
    await leader.waitForFunction(expectedId => document.querySelector(".leader-list-item.active")?.dataset?.teamRecord === expectedId, orderedIds[0]);
    await leader.click("[data-team-detail-confirm]");
    await leader.waitForFunction(() => document.getElementById("team-detail").hidden);
    await page.click("#team-switch-identity-btn");
    await page.fill("#team-profile-name", "同事A");
    await page.fill("#team-account-input", "普娃号");
    await page.press("#team-account-input", "Enter");
    await page.click("#team-profile-save-btn");
    await page.waitForFunction(() => !document.getElementById("team-identity-modal").classList.contains("open"));
    // M5: 已提交行的账号保留提交时的「新唯一号」，不跟着资料变成「普娃号」
    assert.match(await page.locator("#team-pre-list [data-team-row]").first().textContent(), /给 新唯一号/);
    // M6: 预选行收到驳回后优先显示「已驳回，不能再提交」而不是「已提交」
    await page.waitForFunction(() => document.querySelector("#team-pre-list").textContent.includes("已驳回，不能再提交"));
    mock.s.teamRecords.push({...M.teamRecords()[1], id: "sub-old-confirmed"});
    await page.waitForFunction(() => Number(document.getElementById("nav-team-count").textContent) >= 3);
    await page.click("#team-submitted-tab");
    await page.waitForFunction(() => document.getElementById("team-submitted-list").textContent.includes("预览驳回原因"));
    assert.match(await page.locator("#team-submitted-list").textContent(), /已通过/);
    assert.equal(await page.locator("#nav-team-count").textContent(), "0");
    assert.doesNotMatch(await page.locator("#team-submitted-tab").textContent(), /新 /);
    console.log("TEAM_PLAY_TEST_OK: M1-M7、跨批上传、账号同步、即时预选与驳回优先、列表按需拉取全流程通过");
  } catch (error) {
    if (typeof page !== "undefined") console.error("团队预览当前页面：\n" + await page.locator("body").innerText());
    console.error([...new Set(notes)].join("\n"));
    throw error;
  } finally {
    await browser.close();
    server.kill();
  }
}

async function runPlay() {
  const server = await startServer();
  const browser = await chromium.launch({headless: false});
  let closing = false;
  const close = async () => {
    if (closing) return;
    closing = true;
    await browser.close().catch(() => {});
    server.kill();
    process.exit(0);
  };
  process.on("SIGINT", close);
  process.on("SIGTERM", close);
  process.on("SIGHUP", close);
  process.on("exit", () => server.kill());
  browser.on("disconnected", () => { server.kill(); process.exit(0); });
  const {page, mock} = await newPage(browser, 1440, 900);
  mock.s.searchMode = "done";
  mock.s.updateAvailable = true;
  await boot(page);
  await page.evaluate(() => {
    const note = document.createElement("div");
    note.textContent = "这是预览，数据是假的";
    note.style.cssText = "padding:4px;text-align:center;font-size:12px;color:var(--text-muted);background:var(--surface-soft);";
    document.body.prepend(note);
    setInterval(() => {
      const modal = document.getElementById("consent-modal");
      const button = document.getElementById("confirm-consent-btn");
      if (modal?.classList.contains("open") && button && !button.hidden && !button.disabled) button.click();
    }, 150);
  });
  console.log(`可点预览已打开：${ORIGIN}/workbench.html`);
  await new Promise(() => {});
}

async function runChanges5(browser) {
  const assert = require("assert");
  const shotJpg = (page, name) => shot(page, name, {type: "jpeg", quality: 92});

  function setupWorkbenchMock(mock) {
    mock.s.tasksMode = "empty";
    mock.s.teamIdentity = {role: "colleague", name: "同事A", accounts: ["普娃号", "牛娃号"]};
    const baseRows = M.makeRows(4, ["广州小升初"]);
    const wFull = baseRows[0];
    const wNone = baseRows[1];
    const wScript = baseRows[2];
    const wSubRemote = baseRows[3];
    const folder = M.FOLDER;
    mock.s.customTasks = [
      {
        taskKey: `${folder}::${wFull.id}`, workId: wFull.id, title: wFull.shortTitle, desc: wFull.desc,
        blogger: wFull.blogger, date: wFull.date, published: wFull.published, duration: wFull.duration,
        forward: wFull.forward, fav: wFull.fav, like: wFull.like, comment: wFull.comment,
        radarFolder: folder, coverUrl: wFull.coverUrl, frameUrl: "/media/frame0.png", videoUrl: "/media/sample.webm",
        mode: "script", step: "done", lang: "普通话", updatedAt: M.NOW,
        files: {"视频": `批/${wFull.id}.mp4`, "视频画面": `批/${wFull.id}.jpg`, "普通话稿": `批/${wFull.id}-普通话稿.txt`},
      },
      {
        taskKey: `${folder}::${wScript.id}`, workId: wScript.id, title: wScript.shortTitle, desc: wScript.desc,
        blogger: wScript.blogger, date: wScript.date, published: wScript.published, duration: wScript.duration,
        forward: wScript.forward, fav: wScript.fav, like: wScript.like, comment: wScript.comment,
        radarFolder: folder, coverUrl: wScript.coverUrl, frameUrl: "",
        mode: "script", step: "done", lang: "普通话", updatedAt: M.NOW,
        files: {"普通话稿": `批/${wScript.id}-普通话稿.txt`},
      },
    ];
    mock.s.teamPre = [
      {
        owner: "同事A", work: wFull, radarFolder: folder, account: "普娃号",
        title: "", note: "", uploadStatus: "ready", failedStage: "", error: "",
        taskStep: "done", taskKey: `${folder}::${wFull.id}`,
        hasVideo: true, hasScript: true, frameUrl: "/media/frame0.png", framePath: `批/${wFull.id}.jpg`,
        addedAt: M.NOW,
      },
      {
        owner: "同事A", work: wNone, radarFolder: folder, account: "牛娃号",
        title: "", note: "", uploadStatus: "ready", failedStage: "", error: "",
        taskStep: "", taskKey: "",
        hasVideo: false, hasScript: false, frameUrl: "", framePath: "",
        addedAt: M.NOW,
      },
      {
        owner: "同事A", work: wScript, radarFolder: folder, account: "普娃号",
        title: "", note: "", uploadStatus: "ready", failedStage: "", error: "",
        taskStep: "done", taskKey: `${folder}::${wScript.id}`,
        hasVideo: false, hasScript: true, frameUrl: "", framePath: "",
        addedAt: M.NOW,
      },
    ];
    mock.s.teamRecords = [
      {
        id: "sub-local-1", work: wFull, account: "普娃号", script: M.TRANSCRIPT,
        submitter: "同事A", submittedAt: M.NOW, submittedTs: 1765000010,
        status: "pending", reason: "", decidedAt: "", videoAvailable: true, hasCover: false,
        hasVideo: true, hasScript: true, frameUrl: "/media/frame0.png", framePath: `批/${wFull.id}.jpg`,
        taskKey: `${folder}::${wFull.id}`, radarFolder: folder,
      },
      {
        id: "sub-remote-2", work: wSubRemote, account: "牛娃号", script: M.TRANSCRIPT,
        submitter: "同事A", submittedAt: M.NOW, submittedTs: 1765000005,
        status: "confirmed", reason: "", decidedAt: M.NOW, videoAvailable: true, hasCover: false,
        hasVideo: false, hasScript: true, frameUrl: "", framePath: "",
      },
    ];
    return {wFull, wNone, wScript, folder};
  }

  for (const [w, h] of [[1440, 900], [1280, 800]]) {
    const tag = `${w}x${h}`;
    const {context, page, mock} = await newPage(browser, w, h);
    const {wNone, folder} = setupWorkbenchMock(mock);
    await boot(page);
    await page.click('.nav-tab[data-tab="team"]');
    await page.waitForSelector('#team-pre-list [data-team-row]');
    await wait(500);
    // 校验 3 种预选行按钮文案、视频画面格数量、双缩略图间距与标题列左对齐
    const rowSummary = await page.locator('#team-pre-list [data-team-row]').evaluateAll(rows => rows.map(r => {
      const imgs = [...r.querySelectorAll('.v-thumb-img')].map(el => el.getBoundingClientRect());
      const column = r.querySelector('.v-thumbs').getBoundingClientRect();
      return {
        thumbs: r.querySelectorAll('.v-thumb').length,
        thumbGap: imgs.length === 2 ? imgs[1].left - imgs[0].right : null,
        columnWidth: column.width,
        coverCenterDelta: imgs.length === 1 ? Math.abs(imgs[0].left + imgs[0].width / 2 - column.left - column.width / 2) : null,
        btn: r.querySelector('.team-pre-actions .btn')?.textContent?.trim(),
        durStyle: getComputedStyle(r.querySelector('.team-cover-duration')).left,
        mainLeft: r.querySelector('.v-main')?.getBoundingClientRect().left || 0,
      };
    }));
    assert.equal(rowSummary[0].thumbs, 2);
    assert.ok(Math.abs(rowSummary[0].thumbGap - 12) <= 0.5, `预选双缩略图间距不是 12px: ${JSON.stringify(rowSummary[0])}`);
    assert.equal(rowSummary[0].btn, "看口播稿");
    assert.equal(rowSummary[0].durStyle, "4px");
    assert.equal(rowSummary[1].thumbs, 1);
    assert.equal(rowSummary[1].btn, "出口播稿");
    assert.equal(rowSummary[2].thumbs, 1);
    assert.equal(rowSummary[2].btn, "看口播稿");
    for (const row of rowSummary) assert.ok(Math.abs(row.columnWidth - 156) <= 0.5, `缩略图栏不是 156px: ${JSON.stringify(rowSummary)}`);
    assert.ok(rowSummary[1].coverCenterDelta <= 0.5 && rowSummary[2].coverCenterDelta <= 0.5, `单封面未居中: ${JSON.stringify(rowSummary)}`);
    assert.ok(Math.abs(rowSummary[0].mainLeft - rowSummary[1].mainLeft) <= 0.5, `预选行标题列未对齐: ${JSON.stringify(rowSummary)}`);
    assert.ok(Math.abs(rowSummary[0].mainLeft - rowSummary[2].mainLeft) <= 0.5, `预选行标题列未对齐: ${JSON.stringify(rowSummary)}`);
    await shotJpg(page, `pre-rows_${tag}.jpg`);

    if (w === 1440) {
      await page.click("#team-submitted-tab");
      await page.waitForSelector('#team-submitted-list .video-row');
      await wait(400);
      const tabAlign = await page.evaluate(() => ({
        preTabLeft: document.getElementById("team-pre-tab")?.getBoundingClientRect().left || 0,
        allBtnLeft: document.querySelector('[data-team-submitted-filter="all"]')?.getBoundingClientRect().left || 0,
      }));
      assert.ok(Math.abs(tabAlign.allBtnLeft - tabAlign.preTabLeft) <= 0.5, `全部按钮未与我的预选左对齐: ${JSON.stringify(tabAlign)}`);
      const subCheck = await page.locator('#team-submitted-list .video-row').evaluateAll(rows => rows.map(r => {
        const imgs = [...r.querySelectorAll('.v-thumb-img')].map(el => el.getBoundingClientRect());
        const cols = [...r.querySelectorAll('.team-metric')].map(m => {
          const dt = m.querySelector('dt').getBoundingClientRect();
          const dd = m.querySelector('dd').getBoundingClientRect();
          return {
            width: m.getBoundingClientRect().width,
            textAlign: getComputedStyle(m).textAlign,
            dtMid: dt.left + dt.width / 2,
            ddMid: dd.left + dd.width / 2,
          };
        });
        return {
          mainLeft: r.querySelector('.v-main')?.getBoundingClientRect().left || 0,
          thumbGap: imgs.length === 2 ? imgs[1].left - imgs[0].right : null,
          cols,
        };
      }));
      assert.ok(Math.abs(subCheck[0].thumbGap - 12) <= 0.5, `已提交双缩略图间距不是 12px: ${JSON.stringify(subCheck[0])}`);
      assert.ok(Math.abs(subCheck[0].mainLeft - subCheck[1].mainLeft) <= 0.5, `已提交行标题列未对齐: ${JSON.stringify(subCheck)}`);
      for (const row of subCheck) {
        for (const col of row.cols) {
          assert.equal(col.textAlign, "center");
          assert.ok(Math.abs(col.dtMid - col.ddMid) <= 0.8, `已提交数据列未居中: ${JSON.stringify(col)}`);
        }
      }
      await shotJpg(page, `submitted-rows_${tag}.jpg`);
      await page.click("#team-pre-tab");
      await page.waitForSelector('#team-pre-list [data-team-row]');
    }

    // 点开第 2 条（没下载没稿）封面打开弹窗 -> 状态 1
    await page.locator(`[data-team-row="${wNone.id}"] [data-team-preview]`).first().click();
    await page.waitForSelector("#video-preview-modal.open");
    await page.waitForSelector('[data-vp-script]');
    const vpMetricsCheck = await page.locator('#vp-info .vp-metrics > div').evaluateAll(divs => divs.map(d => {
      const dt = d.querySelector('dt').getBoundingClientRect();
      const dd = d.querySelector('dd').getBoundingClientRect();
      return {
        textAlign: getComputedStyle(d).textAlign,
        dtMid: dt.left + dt.width / 2,
        ddMid: dd.left + dd.width / 2,
      };
    }));
    for (const col of vpMetricsCheck) {
      assert.equal(col.textAlign, "center");
      assert.ok(Math.abs(col.dtMid - col.ddMid) <= 0.8, `弹窗数据未居中: ${JSON.stringify(col)}`);
    }
    await shotJpg(page, `vp-empty_${tag}.jpg`);

    // 模拟在弹窗里点击「出口播稿」：弹窗保持打开，先进入下载中 40%、再进入出稿中 70%、最终直接切成口播稿正文
    mock.s.taskPlanNeedsNetwork = false;
    await page.evaluate(() => {
      const btn = document.querySelector("[data-vp-script]");
      if (btn) btn.click();
    });
    await wait(120);
    assert.ok(await page.locator("#video-preview-modal").evaluate(el => el.classList.contains("open")));
    const taskObj = {
      taskKey: `${folder}::${wNone.id}`, workId: wNone.id, title: wNone.shortTitle, desc: wNone.desc,
      blogger: wNone.blogger, date: wNone.date, published: wNone.published, duration: wNone.duration,
      forward: wNone.forward, fav: wNone.fav, like: wNone.like, comment: wNone.comment,
      radarFolder: folder, coverUrl: wNone.coverUrl, mode: "script", step: "downloading", progress: 40,
      updatedAt: M.NOW, files: {},
    };
    mock.s.customTasks = [taskObj, ...mock.s.customTasks.filter(t => t.workId !== wNone.id)];
    const preNone = mock.s.teamPre.find(item => item.work.id === wNone.id);
    if (preNone) { preNone.taskKey = taskObj.taskKey; preNone.taskStep = "downloading"; }
    await page.waitForFunction(() => document.querySelector("#vp-draft-status")?.textContent?.includes("下载中 40%"), null, {timeout: 5000});
    await shotJpg(page, `vp-progress-download_${tag}.jpg`);

    taskObj.step = "transcribing";
    taskObj.progress = 70;
    taskObj.frameUrl = "/media/frame0.png";
    taskObj.videoUrl = "/media/sample.webm";
    taskObj.files = {"视频": `批/${wNone.id}.mp4`, "视频画面": `批/${wNone.id}.jpg`};
    if (preNone) { preNone.taskStep = "transcribing"; preNone.hasVideo = true; preNone.frameUrl = "/media/frame0.png"; }
    await page.waitForFunction(() => document.querySelector("#vp-draft-status")?.textContent?.includes("出稿中 70%"), null, {timeout: 5000});
    await shotJpg(page, `vp-progress-script_${tag}.jpg`);

    taskObj.step = "done";
    taskObj.progress = 100;
    taskObj.lang = "普通话";
    taskObj.files["普通话稿"] = `批/${wNone.id}-普通话稿.txt`;
    if (preNone) { preNone.taskStep = "done"; preNone.hasScript = true; }
    await page.waitForFunction(() => Boolean(document.getElementById("vp-draft-text")) && !document.getElementById("vp-copy-draft")?.disabled, null, {timeout: 5000});
    await wait(300);
    await shotJpg(page, `vp-ready_${tag}.jpg`);
    await page.click('#video-preview-modal [data-close="video-preview-modal"]');
    await context.close();
  }

  {
    const {context, page, mock} = await newPage(browser, 1280, 800);
    const {wNone, folder} = setupWorkbenchMock(mock);
    mock.s.searchMode = "done";
    mock.s.searchRows = [wNone];
    mock.s.autoDownload = false;
    await boot(page);
    await page.fill("#kw-input", "广州小升初");
    await page.press("#kw-input", "Enter");
    await page.click("#kw-search-btn");
    await page.waitForSelector("#consent-modal.open");
    await page.click("#confirm-consent-btn");
    const rowSelector = `#kw-list .video-row[data-video-id="${wNone.id}"]`;
    await page.waitForSelector(rowSelector);
    const initialThumbs = await page.locator(rowSelector).evaluate(row => ({
      count: row.querySelectorAll(".v-thumb").length,
      coverOnly: row.classList.contains("cover-only"),
    }));
    assert.deepEqual(initialThumbs, {count: 1, coverOnly: true});
    await page.click(`${rowSelector} [data-dl-video]`);
    await page.waitForSelector("#dl-modal.open");
    await page.click("#confirm-dl-btn");
    await page.waitForFunction(selector => {
      const row = document.querySelector(selector);
      return row?.classList.contains("with-video") && row.querySelectorAll(".v-thumb").length === 2;
    }, rowSelector, {timeout: 6000});
    const task = mock.s.customTasks.find(item => item.workId === wNone.id && item.radarFolder === folder);
    assert.ok(task?.files?.["视频"], "普通搜索单独下载后没有视频记录");
    delete task.files["视频"];
    await page.evaluate(() => window.WXC_TEAM_BRIDGE.refreshLiveTasks());
    await page.waitForFunction(selector => {
      const row = document.querySelector(selector);
      return row?.classList.contains("cover-only") && row.querySelectorAll(".v-thumb").length === 1;
    }, rowSelector, {timeout: 6000});
    console.log("CHANGES5_SINGLE_DOWNLOAD_THUMBS_OK");
    await context.close();
  }

  function makeLeaderRecords() {
    const base = M.makeRows(14, ["广州小升初"]);
    const longScript = M.TRANSCRIPT.repeat(4);
    const colleagues = [
      "同事A", "同事B", "同事C", "同事D", "同事E",
      "同事F", "同事G", "同事H", "教培教研组欧阳老师（负责小学高年级）",
    ];
    const accounts = ["普娃号", "牛娃号", "语文专项号", "升学政策主号"];
    const list = [];
    for (let i = 0; i < 12; i++) {
      list.push({
        id: `sub-c5-${i}`,
        work: base[i % base.length],
        account: accounts[i % accounts.length],
        script: longScript,
        submitter: colleagues[i % colleagues.length],
        submittedAt: `2026-12-05T1${i % 10}:20:00+08:00`,
        submittedTs: 1765000000 + i * 60,
        status: "pending",
        reason: "",
        decidedAt: "",
        videoAvailable: true,
        hasCover: false,
      });
    }
    list.push({
      id: "sub-c5-conf", work: base[0], account: "普娃号", script: longScript,
      submitter: "同事A", submittedAt: M.NOW, submittedTs: 1765001000,
      status: "confirmed", reason: "", decidedAt: M.NOW, videoAvailable: true, hasCover: false,
    });
    return list;
  }

  const leaderReports = [];
  for (const [w, h] of [[1280, 720], [1280, 800], [1440, 900]]) {
    const {context, page, mock} = await newPage(browser, w, h);
    mock.s.teamLeaderConfigured = true;
    mock.s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
    mock.s.teamRecords = makeLeaderRecords();
    await page.goto(`${ORIGIN}/team/`);
    await page.evaluate(() => localStorage.setItem(`wxc-team-session:${location.origin}`, "public-leader-token"));
    await page.reload();
    await page.waitForSelector("[data-team-record]");
    await page.waitForSelector("#team-detail:not([hidden])");
    await wait(500);

    const check = await page.evaluate(() => {
      const se = document.scrollingElement;
      const rejectBtn = document.querySelector("[data-team-detail-reject]")?.getBoundingClientRect();
      const confirmBtn = document.querySelector("[data-team-detail-confirm]")?.getBoundingClientRect();
      const list = document.getElementById("team-record-list");
      const scriptScroll = document.querySelector(".leader-script-scroll");
      const video = document.querySelector(".leader-video")?.getBoundingClientRect();
      const head = document.querySelector(".team-page-head")?.getBoundingClientRect();
      const firstTab = document.querySelector('[data-team-status="pending"]')?.getBoundingClientRect();
      const firstBadge = document.getElementById("team-pending-count")?.getBoundingClientRect();
      const personBtn = document.getElementById("team-person-btn")?.getBoundingClientRect();
      const accountBtn = document.getElementById("team-account-btn")?.getBoundingClientRect();
      const listRect = list.getBoundingClientRect();
      const workspace = document.querySelector(".leader-workspace")?.getBoundingClientRect();
      const mediaTitle = document.getElementById("team-detail-title")?.getBoundingClientRect();
      const accountTitle = document.querySelector(".leader-account-title")?.getBoundingClientRect();
      const firstAccountChip = document.querySelector(".leader-list-item .team-account-chip")?.getBoundingClientRect();
      const metrics = document.querySelector(".leader-info .team-metrics")?.getBoundingClientRect();
      return {
        viewport: {width: window.innerWidth, height: window.innerHeight},
        scrollHeight: se.scrollHeight,
        innerHeight: window.innerHeight,
        noPageScroll: se.scrollHeight === window.innerHeight && document.documentElement.scrollWidth <= window.innerWidth,
        rejectBottom: rejectBtn?.bottom || 0,
        confirmBottom: confirmBtn?.bottom || 0,
        buttonsInViewport: Boolean(rejectBtn && confirmBtn && rejectBtn.top >= 0 && rejectBtn.bottom <= window.innerHeight && confirmBtn.top >= 0 && confirmBtn.bottom <= window.innerHeight),
        listOverflows: list.scrollHeight > list.clientHeight,
        listScrollbarWidth: getComputedStyle(list).scrollbarWidth,
        scriptOverflows: scriptScroll.scrollHeight > scriptScroll.clientHeight,
        videoHeight: video?.height || 0,
        videoTop: video?.top || 0,
        metricsTop: metrics?.top || 0,
        firstAccountChipTop: firstAccountChip?.top || 0,
        mediaTitleHeight: mediaTitle?.height || 0,
        mediaTitleLineClamp: getComputedStyle(document.getElementById("team-detail-title")).webkitLineClamp,
        headHeight: head?.height || 0,
        tabMidY: firstTab ? firstTab.top + firstTab.height / 2 : 0,
        badgeMidY: firstBadge ? firstBadge.top + firstBadge.height / 2 : 0,
        personMidY: personBtn ? personBtn.top + personBtn.height / 2 : 0,
        accountMidY: accountBtn ? accountBtn.top + accountBtn.height / 2 : 0,
        tabLeft: firstTab?.left || 0,
        listLeft: listRect.left,
        personBtnWidth: personBtn?.width || 0,
        accountBtnWidth: accountBtn?.width || 0,
        personBtnHeight: personBtn?.height || 0,
        accountBtnHeight: accountBtn?.height || 0,
        dropdownGap: personBtn && accountBtn ? accountBtn.left - personBtn.right : 0,
        accountBtnRight: accountBtn?.right || 0,
        confirmBtnRight: confirmBtn?.right || 0,
        mediaTitleTop: mediaTitle?.top || 0,
        accountTitleTop: accountTitle?.top || 0,
        filterGap: head && workspace ? workspace.top - head.bottom : 0,
        hasPosition: Boolean(document.getElementById("team-detail-position")),
        hasUploadMeta: Boolean(document.querySelector(".leader-detail-meta")),
        mediaSource: document.querySelector(".leader-media-meta")?.textContent || "",
        accountChip: document.querySelector(".leader-account-title .team-account-chip")?.textContent || "",
      };
    });
    leaderReports.push(check);
    assert.ok(check.noPageScroll, `${w}x${h} 整页滚动检查失败: scrollHeight=${check.scrollHeight}, innerHeight=${check.innerHeight}`);
    assert.ok(check.buttonsInViewport, `${w}x${h} 驳回/通过按钮超出视口: ${JSON.stringify(check)}`);
    assert.ok(check.listOverflows, `${w}x${h} 左栏不足以测试滚动`);
    assert.equal(check.listScrollbarWidth, "none");
    assert.ok(check.scriptOverflows, `${w}x${h} 口播稿不足以测试滚动`);
    assert.ok(check.videoHeight >= 319, `${w}x${h} 视频高度低于 320: ${check.videoHeight}`);
    assert.ok(Math.abs(check.headHeight - 48) <= 0.5);
    assert.ok(Math.abs(check.tabMidY - check.personMidY) <= 1);
    assert.ok(Math.abs(check.badgeMidY - check.personMidY) <= 1);
    assert.ok(Math.abs(check.personMidY - check.accountMidY) <= 1);
    assert.ok(Math.abs(check.tabLeft - check.listLeft) <= 1);
    assert.ok(Math.abs(check.accountBtnRight - check.confirmBtnRight) <= 1);
    assert.ok(Math.abs(check.personBtnWidth - check.accountBtnWidth) <= 0.5);
    assert.ok(check.personBtnWidth >= 160);
    assert.ok(Math.abs(check.personBtnHeight - 36) <= 0.5);
    assert.ok(Math.abs(check.dropdownGap - 8) <= 0.5);
    assert.ok(Math.abs(check.mediaTitleTop - check.accountTitleTop) <= 1, `${w}x${h} 作品标题与选题参考未顶边对齐: ${JSON.stringify(check)}`);
    assert.ok(Math.abs(check.videoTop - check.metricsTop) <= 1, `${w}x${h} 视频顶边与数据上边线未对齐: ${JSON.stringify(check)}`);
    assert.ok(Math.abs(check.videoTop - check.firstAccountChipTop) <= 1, `${w}x${h} 视频顶边与左栏账号色块未对齐: ${JSON.stringify(check)}`);
    assert.ok(Math.abs(check.metricsTop - check.firstAccountChipTop) <= 1, `${w}x${h} 数据上边线与左栏账号色块未对齐: ${JSON.stringify(check)}`);
    assert.equal(check.mediaTitleLineClamp, "1");
    assert.ok(check.mediaTitleHeight <= 27.5, `${w}x${h} 作品标题超过一行: ${check.mediaTitleHeight}`);
    assert.ok(check.filterGap >= 4 && check.filterGap <= 8, `${w}x${h} 筛选行下方间距不是 4～8px: ${check.filterGap}`);
    assert.equal(check.hasPosition, false);
    assert.equal(check.hasUploadMeta, false);
    assert.match(check.mediaSource, / · \d{2}-\d{2} 发布$/);
    assert.ok(check.accountChip.length > 0);
    await shotJpg(page, `leader-${w}x${h}.jpg`);

    // 在 1280x720 验证点击驳回展开输入框后按钮仍在屏幕内
    if (w === 1280 && h === 720) {
      await page.click("[data-team-detail-reject]");
      const rejectCheck = await page.evaluate(() => {
        const se = document.scrollingElement;
        const cancelBtn = document.querySelector("[data-team-reject-cancel]")?.getBoundingClientRect();
        const confirmRej = document.getElementById("team-reject-confirm")?.getBoundingClientRect();
        return {
          scrollHeight: se.scrollHeight,
          innerHeight: window.innerHeight,
          inViewport: Boolean(cancelBtn && confirmRej && confirmRej.bottom <= window.innerHeight && cancelBtn.bottom <= window.innerHeight),
        };
      });
      assert.equal(rejectCheck.scrollHeight, rejectCheck.innerHeight);
      assert.ok(rejectCheck.inViewport, `1280x720 驳回展开后按钮超出屏幕: ${JSON.stringify(rejectCheck)}`);
      await page.click("[data-team-reject-cancel]");
    }

    if (w === 1440 && h === 900) {
      // 下拉框收起态
      await shotJpg(page, "dropdown-collapsed_1440x900.jpg");

      // 筛选行 2 倍放大截图（带参考线：水平中线、左对齐线、右对齐线）
      const clipBox = await page.evaluate(() => {
        const head = document.querySelector(".team-page-head").getBoundingClientRect();
        const firstTab = document.querySelector('[data-team-status="pending"]').getBoundingClientRect();
        const firstBadge = document.getElementById("team-pending-count").getBoundingClientRect();
        const personBtn = document.getElementById("team-person-btn").getBoundingClientRect();
        const accountBtn = document.getElementById("team-account-btn").getBoundingClientRect();
        const list = document.getElementById("team-record-list").getBoundingClientRect();
        const confirmBtn = document.querySelector("[data-team-detail-confirm]").getBoundingClientRect();
        const midY = head.top + head.height / 2;
        const leftX = firstTab.left;
        const rightX = accountBtn.right;
        const svgNS = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(svgNS, "svg");
        svg.id = "c5-guide-overlay";
        svg.setAttribute("viewBox", `0 0 ${window.innerWidth} ${window.innerHeight}`);
        svg.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:9999;";
        const addLine = (x1, y1, x2, y2, color) => {
          const line = document.createElementNS(svgNS, "line");
          line.setAttribute("x1", x1); line.setAttribute("y1", y1);
          line.setAttribute("x2", x2); line.setAttribute("y2", y2);
          line.setAttribute("stroke", color); line.setAttribute("stroke-width", "1");
          line.setAttribute("stroke-dasharray", "4 3");
          svg.appendChild(line);
        };
        const addLabel = (x, y, text, color) => {
          const el = document.createElementNS(svgNS, "text");
          el.setAttribute("x", x); el.setAttribute("y", y);
          el.setAttribute("fill", color); el.setAttribute("font-size", "11");
          el.setAttribute("font-family", "ui-monospace, Menlo, monospace");
          el.textContent = text;
          svg.appendChild(el);
        };
        addLine(0, midY, window.innerWidth, midY, "#E11D48");
        addLine(leftX, head.top - 12, leftX, list.top + 88, "#0284C7");
        addLine(rightX, head.top - 12, rightX, list.top + 88, "#0284C7");
        addLabel(leftX + 6, head.top - 2, `左对齐 x=${leftX.toFixed(1)} (列表左=${list.left.toFixed(1)})`, "#0284C7");
        addLabel(rightX - 245, head.top - 2, `右对齐 x=${rightX.toFixed(1)} (通过按钮右=${confirmBtn.right.toFixed(1)})`, "#0284C7");
        addLabel(520, midY - 6, `中线 y=${midY.toFixed(1)} · 标签${(firstTab.top + firstTab.height / 2).toFixed(1)} · 角标${(firstBadge.top + firstBadge.height / 2).toFixed(1)} · 按钮${(personBtn.top + personBtn.height / 2).toFixed(1)}`, "#E11D48");
        document.body.appendChild(svg);
        return {
          x: Math.max(0, Math.floor(head.left - 24)),
          y: Math.max(0, Math.floor(head.top - 18)),
          width: Math.min(window.innerWidth, Math.ceil(head.width + 48)),
          height: 156,
        };
      });
      await page.screenshot({path: path.join(OUT, "filter-row-2x-guides.png"), clip: clipBox});
      console.log("saved filter-row-2x-guides.png");
      await page.evaluate(() => document.getElementById("c5-guide-overlay")?.remove());

      // 下拉框展开态（9 位同事 + 全部 = 10 项，列表 max-height 320px 内部可滚动）
      await page.click("#team-person-btn");
      await page.waitForSelector("#team-person-menu:not([hidden])");
      const menuMetrics = await page.evaluate(() => {
        const menu = document.getElementById("team-person-menu");
        return {
          optionCount: menu.querySelectorAll(".leader-dropdown-option").length,
          clientHeight: menu.clientHeight,
          scrollHeight: menu.scrollHeight,
        };
      });
      assert.ok(menuMetrics.optionCount >= 9);
      assert.ok(menuMetrics.scrollHeight > menuMetrics.clientHeight, `下拉列表应出现内部滚动: ${JSON.stringify(menuMetrics)}`);
      await shotJpg(page, "dropdown-expanded_1440x900.jpg");

      // 选中长名字同事后：按钮宽度不变，超出用 … 截断
      const widthBefore = await page.locator("#team-person-btn").evaluate(el => el.getBoundingClientRect().width);
      await page.click('[data-team-person="教培教研组欧阳老师（负责小学高年级）"]');
      await wait(300);
      const selectedMetrics = await page.evaluate(() => {
        const btn = document.getElementById("team-person-btn");
        const txt = btn.querySelector(".leader-dropdown-text");
        return {
          btnWidth: btn.getBoundingClientRect().width,
          accountWidth: document.getElementById("team-account-btn").getBoundingClientRect().width,
          title: btn.title,
          truncated: txt.scrollWidth > txt.clientWidth,
        };
      });
      assert.ok(Math.abs(selectedMetrics.btnWidth - widthBefore) <= 0.5);
      assert.ok(Math.abs(selectedMetrics.btnWidth - selectedMetrics.accountWidth) <= 0.5);
      assert.ok(selectedMetrics.truncated, "长名字选中后应触发省略号截断");
      await shotJpg(page, "dropdown-selected_1440x900.jpg");
    }

    await context.close();
  }
  console.log("CHANGES5_LEADER_CHECKS=" + JSON.stringify(leaderReports));

  // 手机领导页 390x844
  const mobile = await newPage(browser, 390, 844);
  mobile.mock.s.teamLeaderConfigured = true;
  mobile.mock.s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
  mobile.mock.s.teamRecords = makeLeaderRecords();
  const mp = mobile.page;
  await mp.goto(`${ORIGIN}/team/`);
  await mp.evaluate(() => localStorage.setItem(`wxc-team-session:${location.origin}`, "public-leader-token"));
  await mp.reload();
  await mp.waitForSelector("[data-team-record]");
  const mobileMetrics = await mp.evaluate(() => {
    const p = document.getElementById("team-person-btn").getBoundingClientRect();
    const a = document.getElementById("team-account-btn").getBoundingClientRect();
    return {
      innerWidth: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      sameRow: Math.abs(p.top - a.top) <= 1,
      personWidth: p.width,
      accountWidth: a.width,
    };
  });
  assert.ok(mobileMetrics.scrollWidth <= mobileMetrics.innerWidth);
  assert.ok(mobileMetrics.sameRow);
  assert.ok(Math.abs(mobileMetrics.personWidth - mobileMetrics.accountWidth) <= 1);
  await shotJpg(mp, "leader-mobile_390x844.jpg");
  await mp.click("[data-team-record]");
  await mp.waitForSelector("body.team-detail-open .leader-account-title .team-account-chip");
  const mobileDetail = await mp.evaluate(() => ({
    hasPosition: Boolean(document.getElementById("team-detail-position")),
    hasUploadMeta: Boolean(document.querySelector(".leader-detail-meta")),
    hasAccountChip: Boolean(document.querySelector(".leader-account-title .team-account-chip")),
    source: document.querySelector(".leader-media-meta")?.textContent || "",
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    confirmBottom: document.querySelector("[data-team-detail-confirm]")?.getBoundingClientRect().bottom || 0,
    innerHeight: window.innerHeight,
  }));
  assert.equal(mobileDetail.hasPosition, false);
  assert.equal(mobileDetail.hasUploadMeta, false);
  assert.equal(mobileDetail.hasAccountChip, true);
  assert.match(mobileDetail.source, / · \d{2}-\d{2} 发布$/);
  assert.ok(mobileDetail.scrollWidth <= mobileDetail.innerWidth);
  assert.ok(mobileDetail.confirmBottom > 0 && mobileDetail.confirmBottom <= mobileDetail.innerHeight);
  await shotJpg(mp, "leader-mobile-detail_390x844.jpg");
  await mobile.context.close();
}

(async () => {
  if (process.env.CASE === "changes5") {
    const server = await startServer();
    const browser = await chromium.launch();
    try {
      await runChanges5(browser);
    } finally {
      await browser.close();
      server.kill();
    }
    return;
  }
  if (process.env.TEAM_PLAY_TEST === "1") {
    await runTeamFlowTest();
    return;
  }
  if (process.env.CASE === "team") {
    const server = await startServer();
    const browser = await chromium.launch();
    try {
      await runTeamCase(browser, 1280, 800, false);
      await runTeamCase(browser, 1440, 900, true);
    } finally {
      await browser.close();
      server.kill();
    }
    return;
  }
  if (process.env.PLAY_TEST === "1") {
    await runPlayTest();
    return;
  }
  if (process.env.PLAY === "1") {
    await runPlay();
    return;
  }
  if (["paging", "directory", "company"].includes(process.env.CASE)) {
    const server = await startServer();
    const browser = await chromium.launch();
    try {
      await runCase(browser, 1280, 800, process.env.CASE);
      await runCase(browser, 1440, 900, process.env.CASE);
    } finally {
      await browser.close();
      server.kill();
    }
    return;
  }
  const server = await startServer();
  const browser = await chromium.launch();
  try {
    await runDesktop(browser, 1280, 800, false);
    const styles = await runDesktop(browser, 1440, 900, true);
    if (!process.env.PREVIEW) await runMobile(browser);
    await runTeamCase(browser, 1440, 900, true);
    fs.writeFileSync(path.join(OUT, "styles.json"), JSON.stringify(styles, null, 2));
    console.log("saved styles.json");
  } catch (e) {
    console.error("FAILED:", e);
    process.exitCode = 1;
  } finally {
    fs.writeFileSync(path.join(OUT, "harness-notes.txt"), [...new Set(notes)].join("\n") + "\n");
    console.log("NOTES:\n" + [...new Set(notes)].join("\n"));
    await browser.close();
    server.kill();
  }
})();
