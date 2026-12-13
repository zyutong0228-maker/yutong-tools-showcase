// 用法：node 维护用/源码/界面截图/build_preview.js；加 --check 可在离线 Chromium 里点完本轮入口。
// 正式网页、JS、CSS 和 makeMock 模拟回复均从当前分支源码生成，不手画工作台的另一套样子。
const fs = require("fs");
const os = require("os");
const path = require("path");
const {pathToFileURL} = require("url");

const ROOT = __dirname;
const PROTOTYPE = path.join(ROOT, "../../../工作台原型");
const OUTPUT_DIR = path.join(ROOT, "../../文档/预览/V1.3.0");
const OUTPUT = path.join(OUTPUT_DIR, "预览.html");
const read = file => fs.readFileSync(file, "utf8");
const mediaPaths = text => text.replaceAll('"/media/', '"预览素材/media/').replaceAll("'/media/", "'预览素材/media/").replaceAll("`/media/", "`预览素材/media/");

function inlinePage(file, leader = false) {
  let html = read(path.join(PROTOTYPE, file));
  const css = read(path.join(PROTOTYPE, "团队选题.css"));
  if (leader) {
    html = html.replace('<link rel="stylesheet" href="/team/team.css">', () => `<style>${css}</style>`);
    for (const [source, target] of [["qrcodegen.js", "/team/qrcodegen.js"], ["团队选题-领导.js", "/team/leader.js"]]) {
      const code = read(path.join(PROTOTYPE, source));
      html = html.replace(`<script src="${target}"></script>`, () => `<script>${code}</script>`);
    }
  } else {
    html = html.replace('<link rel="stylesheet" href="/team-local.css">', () => `<style>${css}</style>`);
    const workbenchConfig = read(path.join(ROOT, "site/workbench-config.js"));
    html = html.replace('<script src="workbench-config.js"></script>', () => `<script>${workbenchConfig}</script>`);
    const code = read(path.join(PROTOTYPE, "团队选题-本机.js"));
    html = html.replace('<script src="/team-local.js"></script>', () => `<script>${code}</script>`);
  }
  const bootstrap = `<script>
    window.fetch = async (input, options = {}) => {
      const result = await parent.previewFetch(input, options);
      return new Response(result.body, {status: result.status, headers: result.headers});
    };
    try {
      ${leader ? 'localStorage.setItem("wxc-team-session:" + location.origin, "public-leader-token");'
               : 'localStorage.setItem("wxc-workbench-pair:" + location.origin, "preview-token");'}
    } catch {}
    window.open = (url) => {
      if (String(url).includes("/team/")) parent.previewShow("leader-desktop");
      return null;
    };
  </script>`;
  return mediaPaths(html.replace("</head>", bootstrap + "\n</head>"));
}

function mockRuntime() {
  const harness = read(path.join(ROOT, "harness.js"));
  const start = harness.indexOf("function makeMock() {");
  const end = harness.indexOf("async function newPage", start);
  if (start < 0 || end < 0) throw new Error("找不到 harness.js 里的 makeMock");
  const makeMock = mediaPaths(harness.slice(start, end))
    .replace("fs.readFileSync(path.join(ROOT, \"site/media\", `avatar${i % 4}.png`))", "MEDIA_AVATARS[i % 4]")
    .replaceAll("`/api/pool/avatar?u=${i}`", "`预览素材/media/avatar${i}.png`")
    .replaceAll("`/api/pool/avatar?u=${index}`", "`预览素材/media/avatar${index}.png`");
  const mockdata = mediaPaths(read(path.join(ROOT, "mockdata.js")));
  const avatars = Array.from({length: 4}, (_, index) =>
    fs.readFileSync(path.join(ROOT, "site/media", `avatar${index}.png`)).toString("base64"));
  return `
    const M = (() => { const module = {exports: {}}; const exports = module.exports; ${mockdata}; return module.exports; })();
    const KEYWORDS = ["广州小升初", "升学规划", "民校摇号"];
    const ORIGIN = "http://127.0.0.1";
    const notes = [];
    const process = {env: {}};
    const Buffer = {from(value) { return typeof value === "string" ? new TextEncoder().encode(value) : value; }};
    const MEDIA_AVATARS = ${JSON.stringify(avatars)}.map(value => Uint8Array.from(atob(value), char => char.charCodeAt(0)));
    ${makeMock}
    const previewMock = makeMock();
    previewMock.s.searchMode = "done";
    previewMock.s.poolMode = "done";
    previewMock.s.tasksMode = "empty";
    previewMock.s.teamNoFolder = false;
    previewMock.s.aiKey = true;
    previewMock.s.searchRows = M.makeRows(2, KEYWORDS);
    const previewTasks = previewMock.s.searchRows.map((work, index) => ({
      taskKey: M.FOLDER + "::" + work.id, workId: work.id, title: work.shortTitle, desc: work.desc,
      blogger: work.blogger, date: work.date, published: work.published, duration: work.duration,
      forward: work.forward, fav: work.fav, like: work.like, comment: work.comment,
      radarFolder: M.FOLDER, coverUrl: work.coverUrl, mode: "script", step: "done", lang: "普通话", updatedAt: M.NOW,
      frameUrl: index === 0 ? "预览素材/media/frame0.png" : "",
      videoUrl: index === 0 ? "预览素材/media/sample.webm" : "",
      files: index === 0
        ? {"视频": M.FOLDER + "/" + work.id + ".mp4", "视频画面": M.FOLDER + "/" + work.id + ".jpg", "普通话稿": M.FOLDER + "/" + work.id + "-普通话稿.txt"}
        : {"普通话稿": M.FOLDER + "/" + work.id + "-普通话稿.txt"},
    }));
    previewMock.s.customTasks = previewTasks.slice();
    previewMock.s.teamIdentity = {role: "colleague", name: "同事A", accounts: ["普娃号"], token: "preview-colleague"};
    const previewPre = M.teamPreselection();
    previewMock.s.teamPre = [{...previewPre[0], frameUrl: "预览素材/media/frame0.png"}, previewPre[8]];
    previewMock.s.teamRecords = M.teamRecords().slice(0, 2).map((record, index) => ({
      ...record, hasScript: true, hasVideo: index === 0,
      frameUrl: index === 0 ? "预览素材/media/frame0.png" : "", framePath: "", taskKey: "", radarFolder: "",
    }));
    previewMock.s.teamLeaderConfigured = true;
    previewMock.s.teamPublicIdentity = {role: "leader", name: "领导", accounts: []};
    let previewCase = 0;
    let setupMissing = false;
    let repairStarted = 0;
    let repairCancelled = false;
    let repairDone = false;
    let updateStarted = 0;
    let updated = false;
    function previewReply(body) {
      return {status: 200, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
    }
    async function previewFetch(input, options = {}) {
      const rawUrl = typeof input === "string" ? input : input.url;
      const url = new URL(rawUrl, "http://127.0.0.1");
      const method = String(options.method || input.method || "GET").toUpperCase();
      const body = options.body === undefined ? "" : String(options.body || "");
      const setupReport = {ready: true, materialDir: "文稿 / 视频号选题工作台", materialDirAnnounced: true};
      if (url.pathname === "/api/status" && setupMissing) {
        return previewReply({ready: false, missing: ["ffmpeg"], setupTicket: "preview-setup"});
      }
      if (url.pathname === "/api/setup/start") {
        setupMissing = false;
        return previewReply({id: "preview-setup", done: true, report: setupReport,
          items: [{key: "ffmpeg", label: "视频检查工具", status: "done"}]});
      }
      if (url.pathname === "/api/asr/repair/start") {
        repairStarted = Date.now();
        repairCancelled = false;
        return previewReply({id: "preview-repair"});
      }
      if (url.pathname === "/api/asr/repair/cancel") {
        repairCancelled = true;
        return previewReply({done: true, cancelled: true});
      }
      if (url.pathname === "/api/asr/repair/progress") {
        const elapsed = Date.now() - repairStarted;
        if (repairCancelled) return previewReply({done: true, cancelled: true});
        repairDone = elapsed >= 15000;
        return previewReply({done: repairDone, percent: repairDone ? 100 : Math.min(95, 30 + Math.floor(elapsed / 230)),
          stage: "正在补装转文字工具…", detail: "正在从公司内网下载", report: {ready: repairDone}});
      }
      if (url.pathname === "/api/update/start") {
        updateStarted = Date.now();
        return previewReply({id: "preview-update"});
      }
      if (url.pathname === "/api/update/progress") {
        const elapsed = Date.now() - updateStarted;
        updated = elapsed >= 15000;
        if (updated) previewMock.s.updateAvailable = false;
        return previewReply({percent: Math.min(100, 35 + Math.floor(elapsed / 230)), totalFiles: 2,
          completedFiles: updated ? 2 : 1, ready: updated, restartRequired: updated});
      }
      const updatedVersion = {currentVersion: "preview-v1.3", currentDisplayVersion: "V1.3.0", hasUpdate: false};
      if (url.pathname === "/api/version-check" && updated) return previewReply(updatedVersion);
      if (url.pathname === "/api/status" && updated) return previewReply({...setupReport, versionInfo: updatedVersion});
      let answered = null;
      const route = {
        request: () => ({
          url: () => url.href, method: () => method,
          postDataJSON: () => body ? JSON.parse(body) : {},
        }),
        fulfill: value => { answered = value; },
        abort: () => { answered = {status: 503, contentType: "text/plain", body: "预览不提供这个请求"}; },
        continue: () => { answered = {status: 200, contentType: "text/plain", body: ""}; },
      };
      await previewMock.handler(route);
      const result = answered || {status: 200, contentType: "application/json", body: "{}"};
      const previewVersion = info => ({...info, currentDisplayVersion: "V1.2.0", latestVersion: "preview-v1.3",
        latestDisplayVersion: "V1.3.0", latestReleaseNotes: []});
      if (previewCase === 3 && url.pathname === "/api/status") {
        const status = JSON.parse(result.body);
        return previewReply({...status, versionInfo: previewVersion(status.versionInfo)});
      }
      if (previewCase === 3 && url.pathname === "/api/version-check") {
        return previewReply(previewVersion(JSON.parse(result.body)));
      }
      if (url.pathname === "/api/tasks/plan" && (previewCase === 1 || previewCase === 4) && !repairDone) {
        return previewReply({...JSON.parse(result.body), asrReady: false, asrMissing: ["SenseVoice"]});
      }
      return {status: result.status || 200, headers: {"Content-Type": result.contentType || "application/octet-stream"}, body: result.body || ""};
    }
  `;
}

function attr(value) {
  return value.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

const actions = String.raw`
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function until(test, label, timeout = 10000) {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      const value = test();
      if (value) return value;
      await sleep(50);
    }
    throw new Error("等待超时：" + label);
  }
  async function showColleague(number) {
    previewShow("colleague");
    previewCase = number;
    setupMissing = number === 2;
    repairDone = false;
    updated = false;
    previewMock.s.updateAvailable = number === 3;
    previewMock.s.customTasks = (number === 1 || number === 4) ? [] : previewTasks.slice();
    const frame = document.getElementById("view-colleague");
    const loaded = new Promise(resolve => frame.addEventListener("load", resolve, {once: true}));
    frame.srcdoc = frame.srcdoc;
    await loaded;
    const doc = frame.contentDocument;
    if (number !== 2) {
      await until(() => !doc.querySelector("#onboard-gate").classList.contains("open"), "同事工作台");
    }
    return doc;
  }
  async function startRepair(doc, repeat = false) {
    const input = doc.querySelector("#kw-input");
    input.value = "广州小升初";
    input.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}));
    doc.querySelector("#kw-search-btn").click();
    await until(() => doc.querySelector("#consent-modal.open"), "搜索同意弹窗");
    doc.querySelector("#confirm-consent-btn").click();
    await until(() => doc.querySelectorAll("#kw-list [data-dl-script]").length >= 2, "两条搜索结果");
    const submit = index => {
      doc.querySelectorAll("#kw-list [data-dl-script]")[index].click();
      doc.querySelector("#confirm-dl-btn").click();
    };
    submit(0);
    await until(() => parseFloat(doc.querySelector("#asr-repair-bar").style.width) > 0, "补装进度");
    if (repeat) submit(1);
  }
  const previewActions = {
    1: async doc => { await startRepair(doc); },
    2: async doc => { await until(() => doc.querySelector("#ob-missing-tools li"), "视频检查工具清单"); },
    3: async doc => {
      doc.querySelector("#update-now-btn").click();
      await until(() => doc.querySelector("#update-modal.open"), "智能更新");
      doc.querySelector("#confirm-update-btn").click();
      await until(() => parseFloat(doc.querySelector("#update-progress-bar").style.width) > 0, "更新进度");
    },
    4: async doc => { await startRepair(doc, true); },
  };
  async function previewGo(number) {
    const button = document.querySelector('[data-preview-go="' + number + '"]');
    button.disabled = true;
    button.dataset.state = "busy";
    document.getElementById("preview-status").textContent = "正在打开第 " + number + " 处…";
    try {
      await previewActions[number](await showColleague(number));
      button.dataset.state = "done";
      document.getElementById("preview-status").textContent = "已打开第 " + number + " 处，可以继续点页面。";
    } catch (error) {
      button.dataset.state = "error";
      document.getElementById("preview-status").textContent = error.message;
      console.error(error);
    } finally {
      button.disabled = false;
    }
  }
`;

function build() {
  fs.mkdirSync(OUTPUT_DIR, {recursive: true});
  fs.cpSync(path.join(ROOT, "site/media"), path.join(OUTPUT_DIR, "预览素材/media"), {recursive: true});
  const workbench = inlinePage("视频号选题工作台-原型.html");
  const leader = inlinePage("团队选题.html", true);
  const reviews = [
    [1, "补装时显示蓝色进度，点弹窗外还能继续看"],
    [2, "只缺视频检查工具时，清单会列出这一项"],
    [3, "更新时显示蓝色进度，点弹窗外不会关掉"],
    [4, "补装时再提交一条出稿，会提示等补装完再点"],
  ];
  const list = reviews.map(([number, text]) =>
    `<li><span>${text}</span><button type="button" data-preview-go="${number}" onclick="previewGo(${number})">去看</button></li>`).join("");
  const html = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>V1.3.0 预览 · 第 9 轮</title>
<style>
:root{--bg:#fff;--text:#181818;--muted:#6a6a6a;--border:#e4e6e7;--cool:#3f7fa6;--soft:#eaf3f8;--radius:8px}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.preview-note{padding:4px 20px;text-align:center;color:var(--muted);font-size:12px;border-bottom:1px solid var(--border)}
.preview-head{max-width:1100px;margin:8px auto 4px;padding:0 20px}.preview-head h1{font-size:18px;margin:0 0 4px}.preview-head h2{font-size:16px;margin:0 0 4px}
.preview-switch{display:flex;gap:8px;margin:4px 0}.preview-switch button,.preview-reviews button{min-height:36px;padding:6px 12px;border:1px solid var(--border);border-radius:var(--radius);background:#fff;color:var(--text);cursor:pointer}
.preview-switch button.active{background:var(--cool);color:#fff;border-color:var(--cool)}
.preview-reviews{list-style:none;margin:0;padding:0;max-width:900px}.preview-reviews li{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:36px;border-bottom:1px solid var(--border)}
#preview-status{min-height:24px;margin:0;color:var(--muted);font-size:13px}#preview-status:empty{display:none}
.preview-stage{width:100%;padding:0 20px 12px}.preview-frame{display:block;width:100%;height:var(--preview-frame-height,600px);border:0;background:#fff}
#view-leader-mobile{width:390px;height:844px;margin:0 auto;border:1px solid var(--border)}[hidden]{display:none!important}
@media(max-width:640px){.preview-head{margin-top:8px}.preview-stage{padding:0 0 12px}.preview-reviews li{align-items:flex-start}}
</style>
<script>${mockRuntime()}</script>
</head><body>
<div class="preview-note">这是预览，数据是假的。不会连接微信，也不会改上网设置。</div>
<header class="preview-head"><h1>V1.3.0 预览 · 第 9 轮</h1>
<nav class="preview-switch" aria-label="切换预览设备"><button class="active" data-view="colleague" type="button" onclick="previewShow('colleague')">同事</button><button data-view="leader-desktop" type="button" onclick="previewShow('leader-desktop')">领导电脑</button><button data-view="leader-mobile" type="button" onclick="previewShow('leader-mobile')">领导手机</button></nav>
<h2>这一轮请你看的 ${reviews.length} 处</h2><ol class="preview-reviews">${list}</ol><p id="preview-status" role="status"></p></header>
<main class="preview-stage">
<iframe class="preview-frame" id="view-colleague" title="同事工作台" srcdoc="${attr(workbench)}"></iframe>
<iframe class="preview-frame" id="view-leader-desktop" title="领导电脑团队选题" srcdoc="${attr(leader)}" hidden></iframe>
<iframe class="preview-frame" id="view-leader-mobile" title="领导手机团队选题" srcdoc="${attr(leader)}" hidden></iframe>
</main>
<script>
function syncPreviewFrameHeight() {
  const stage = document.querySelector(".preview-stage");
  const available = Math.max(1, window.innerHeight - stage.offsetTop - 12);
  document.documentElement.style.setProperty("--preview-frame-height", available + "px");
}
function previewShow(name) {
  for (const view of ["colleague", "leader-desktop", "leader-mobile"]) {
    document.getElementById("view-" + view).hidden = view !== name;
    document.querySelector('[data-view="' + view + '"]').classList.toggle("active", view === name);
  }
  syncPreviewFrameHeight();
}
window.addEventListener("resize", syncPreviewFrameHeight);
syncPreviewFrameHeight();
${actions}
</script></body></html>`;
  fs.writeFileSync(OUTPUT, html);
  return OUTPUT;
}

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
  throw new Error("找不到 Playwright");
}

async function check(file) {
  const {chromium} = loadPlaywright();
  const browser = await chromium.launch();
  const context = await browser.newContext({viewport: {width: 1440, height: 900}, offline: true});
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  try {
    await page.goto(pathToFileURL(file).href);
    const screenshotDir = process.env.PREVIEW_SCREENSHOTS;
    if (screenshotDir) fs.mkdirSync(screenshotDir, {recursive: true});
    for (const viewport of [{width: 1440, height: 900}, {width: 1280, height: 800}]) {
      await page.setViewportSize(viewport);
      for (const number of [1, 2, 3, 4]) {
        const button = page.locator(`[data-preview-go="${number}"]`);
        await button.click();
        await page.waitForFunction(n => {
          const state = document.querySelector(`[data-preview-go="${n}"]`).dataset.state;
          return state === "done" || state === "error";
        }, number, {timeout: 20000});
        if (await button.getAttribute("data-state") !== "done") {
          throw new Error(`第 ${number} 处未能打开：${await page.locator("#preview-status").textContent()}`);
        }
        const frame = await (await page.locator("#view-colleague").elementHandle()).contentFrame();
        if (number === 2) {
          const list = await frame.locator("#ob-missing-tools li").allTextContents();
          if (list.length !== 1 || !list[0].startsWith("视频检查工具")) throw new Error(`补齐清单不正确：${list}`);
        } else {
          const prefix = number === 3 ? "update" : "asr-repair";
          const modal = frame.locator(`#${prefix}-modal`);
          await modal.click({position: {x: 8, y: 8}});
          if (!await modal.isVisible()) throw new Error(`第 ${number} 处点空白后进度弹窗关闭`);
          await frame.waitForFunction(name => {
            const fill = document.getElementById(`${name}${name === "update" ? "-progress" : ""}-bar`);
            const {left, top, width, height} = fill.getBoundingClientRect();
            return width > 0 && document.elementFromPoint(left + width / 2, top + height / 2) === fill
              && getComputedStyle(fill).backgroundColor === "rgb(63, 127, 166)";
          }, prefix);
          if (number === 4) {
            const toast = await frame.locator("#toast.show").textContent();
            if (toast !== "上一条还在等补装，请补装完再点") throw new Error(`重复出稿提示不正确：${toast}`);
          }
        }
        if (screenshotDir) await page.screenshot({path: path.join(screenshotDir, `${number}-${viewport.width}x${viewport.height}.png`)});
        if (number === 1) {
          await frame.locator("#asr-repair-cancel-btn").click();
          await frame.locator("#asr-repair-modal").waitFor({state: "hidden"});
        } else if (number === 2) {
          await frame.locator("#ob-confirm-setup-btn").click();
          await frame.locator("#ob-finish-setup-btn").click();
          await frame.locator("#onboard-gate").waitFor({state: "hidden"});
        } else if (number === 3) {
          await page.evaluate(() => { updateStarted -= 15000; });
          await frame.waitForFunction(() => document.querySelector("#current-version-btn")?.textContent === "当前版本 V1.3.0");
        } else {
          const firstId = await frame.locator("#kw-list [data-dl-script]").first().getAttribute("data-dl-script");
          await page.evaluate(() => { repairStarted -= 15000; });
          await page.waitForFunction(() => previewMock.s.customTasks.length > 0);
          const submitted = await page.evaluate(() => previewMock.s.customTasks.map(task => task.workId));
          if (submitted.length !== 1 || submitted[0] !== firstId) {
            throw new Error(`补装后提交的作品不正确：${submitted}`);
          }
        }
        console.log(`PREVIEW_GO_OK ${number} ${viewport.width}x${viewport.height}`);
      }
    }
    if (errors.length) throw new Error(errors.join("\n"));
    console.log("PREVIEW_OFFLINE_OK 4/4 两种尺寸");
  } finally {
    await browser.close();
  }
}

const output = build();
console.log(`已生成 ${output}`);
if (process.argv.includes("--check")) {
  check(output).catch(error => { console.error(error); process.exitCode = 1; });
}
