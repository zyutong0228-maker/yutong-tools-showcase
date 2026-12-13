"""第 4 批修改单 5 的 21 条回归测试；全部使用临时目录、模拟接口和模拟网页。"""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HELPER = Path(__file__).resolve().parents[1] / "helper"
COMMON = Path(__file__).resolve().parents[1] / "common"
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(HELPER))
sys.path.insert(0, str(COMMON))


def setUpModule():
    import no_gui_guard
    no_gui_guard.install()
    global workbench, team, tasks, server, Api, radar
    import workbench
    import team
    import tasks
    import server
    from wxc.api import Api
    from wxc import radar


def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()


def work(work_id="w1"):
    return {
        "id": work_id, "date": "2026-12-01", "published": "2026-12-01T08:00:00+08:00",
        "blogger": "示例博主A", "bloggerUsername": "v2_test@finder",
        "desc": "广州小升初民校摇号规则与报名材料说明", "shortTitle": "民校摇号新规",
        "title": "民校摇号新规", "coverUrl": "https://qpic.cn/example/cover.jpg",
        "tags": ["#广州小升初"], "keywords": ["升学"], "hitCount": 1,
        "duration": 95, "forward": 1200, "fav": 300, "like": 800, "comment": 40,
    }


def raw_feed(work_id, created_at):
    return {
        "id": str(work_id), "createtime": int(created_at),
        "forwardCount": 10, "likeCount": 20, "commentCount": 3, "favCount": 4,
        "contact": {"nickname": "测试博主", "username": "v2_test@finder"},
        "objectDesc": {
            "description": f"模拟作品 {work_id}", "shortTitle": [{"shortTitle": f"作品 {work_id}"}],
            "mediaType": 4,
            "media": [{"videoPlayLen": 30, "width": 720, "height": 1280, "fileSize": 1000}],
        },
        "objectExtend": {"exportId": f"export/{work_id}"},
    }


class FakeClient:
    def __init__(self):
        self.submissions = []
        self.requested_record_ids = []

    def check_works(self, ids):
        return {work_id: {"state": "available", "message": ""} for work_id in ids}

    def records(self):
        return {"records": self.submissions, "counts": {"pending": len(self.submissions), "confirmed": 0, "rejected": 0}}

    def record(self, record_id):
        self.requested_record_ids.append(record_id)
        record = next((item for item in self.submissions if item["id"] == record_id), None)
        if record is None:
            raise team.TeamError(404, "找不到这条提交记录。")
        return {"record": record}

    def submit(self, metadata, video_path):
        if not Path(video_path).is_file():
            raise AssertionError("上传视频不存在")
        record = {
            "id": f"submission-{len(self.submissions) + 1}", "work": metadata["work"],
            "account": metadata["account"], "status": "pending", "submitter": "同事A",
            "script": metadata["script"], "hasScript": True,
        }
        self.submissions.append(record)
        return record


class Changes6Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory(prefix="wxc-changes6-"))
        self.material = Path(self.temp) / "material"
        self.material.mkdir()
        self.client = FakeClient()
        self.app = workbench.Workbench(
            Path(self.temp) / "state", confirm=mock.Mock(return_value=True),
            asset_base_url="http://company-mac.local:8765", default_material_root=self.material,
            async_version_check=False, team_client_factory=lambda _base, _token: self.client,
        )
        self.app.local_team.save_identity("colleague", "同事A", "token-A", ["普娃号", "牛娃号"])
        self.local_js = (ROOT / "工作台原型/团队选题-本机.js").read_text(encoding="utf-8")
        self.leader_js = (ROOT / "工作台原型/团队选题-领导.js").read_text(encoding="utf-8")
        self.leader_html = (ROOT / "工作台原型/团队选题.html").read_text(encoding="utf-8")
        self.html = (ROOT / "工作台原型/视频号选题工作台-原型.html").read_text(encoding="utf-8")

    def tearDown(self):
        for thread in list(self.app.team_upload_jobs.values()):
            thread.join(2)

    def add_task(self, work_id="w1", folder="旧批次", video=True, script=True, step="done"):
        directory = self.material / folder
        directory.mkdir(parents=True, exist_ok=True)
        files = {}
        if video:
            (directory / f"{work_id}.mp4").write_bytes(b"fake-mp4")
            files["视频"] = f"{folder}/{work_id}.mp4"
        if script:
            (directory / f"{work_id}-普通话稿.txt").write_text("完整口播稿", encoding="utf-8")
            files["普通话稿"] = f"{folder}/{work_id}-普通话稿.txt"
        return self.app.task_store().upsert(work_id, {
            "步骤": step, "模式": "script", "结果文件": files, "失败原因": "",
        }, radar_folder=folder)

    def wait_submitted(self, work_id="w1"):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            item = self.app.local_team.get("同事A", work_id)
            if item and item["uploadStatus"] == "submitted":
                return item
            time.sleep(0.02)
        self.fail(f"没有完成上传：{self.app.local_team.get('同事A', work_id)}")

    @staticmethod
    def node(script, *args, timeout=15):
        executable = shutil.which("node")
        if not executable:
            raise unittest.SkipTest("需要 node 执行网页测试")
        result = subprocess.run([executable, "-e", script, *map(str, args)], capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise AssertionError(result.stderr or result.stdout)
        return result.stdout.strip()

    def leader_node(self, checks):
        harness = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
class Classes {
  constructor() { this.values = new Set(); }
  add(...names) { names.forEach(name => this.values.add(name)); }
  remove(...names) { names.forEach(name => this.values.delete(name)); }
  contains(name) { return this.values.has(name); }
  toggle(name, force) { if (force === undefined ? !this.values.has(name) : force) this.add(name); else this.remove(name); }
}
const elements = new Map();
function element(id) {
  if (elements.has(id)) return elements.get(id);
  const el = {
    id, hidden: false, disabled: false, value: "", textContent: "", title: "", scrollTop: 0,
    classList: new Classes(), style: {removeProperty(name) { delete this[name]; }}, dataset: {}, videos: [], writes: 0,
    children: new Map(), handlers: {},
    set innerHTML(value) { this._html = String(value); this.writes++; if (id === "team-detail-info") this.scrollNode = {scrollTop: 0}; },
    get innerHTML() { return this._html || ""; },
    querySelector(selector) {
      if (id === "team-detail-info" && selector === ".leader-script-scroll") return this.scrollNode;
      if (!this.children.has(selector)) this.children.set(selector, {textContent: "", style: {}});
      return this.children.get(selector);
    },
    querySelectorAll(selector) { return selector === "video" ? this.videos : []; },
    addEventListener(name, fn) { this.handlers[name] = fn; }, setAttribute() {}, focus() {}, contains() { return false; },
  };
  elements.set(id, el);
  return el;
}
globalThis.document = {
  getElementById: element, querySelectorAll: () => [], addEventListener() {},
  body: element("body"), activeElement: null, visibilityState: "visible",
};
globalThis.window = globalThis;
globalThis.location = {origin: "http://127.0.0.1:8765"};
globalThis.localStorage = {getItem: () => "", setItem() {}, removeItem() {}};
globalThis.fetch = () => new Promise(() => {});
globalThis.setInterval = () => 0;
globalThis.setTimeout = () => 0;
globalThis.clearTimeout = () => {};
globalThis.matchMedia = () => ({matches: false});
globalThis.navigator = {clipboard: {writeText: async () => {}}};
let source = fs.readFileSync(process.argv[1], "utf8");
const end = source.lastIndexOf("})();");
assert.ok(end > 0);
source = source.slice(0, end) + `
globalThis.__test = {renderDetail, showLogin, openRecord, stopDetailMedia, listHtml, mediaContentHtml,
  set(data) {
    if (data.records !== undefined) records = data.records;
    if (data.currentId !== undefined) currentId = data.currentId;
    if (data.detailCache !== undefined) detailCache = data.detailCache;
    if (data.identity !== undefined) identity = data.identity;
    if (data.person !== undefined) person = data.person;
    if (data.account !== undefined) account = data.account;
  },
  get() { return {person, account, currentId}; },
};
` + source.slice(end);
eval(source);
const record = id => ({id, work: {id: "work-" + id, shortTitle: "标题" + id, blogger: "博主", date: "2026-12-01", forward: 1},
  submitter: "同事A", account: "普娃号", submittedAt: "2026-12-06T10:00:00", submittedTs: 1,
  status: "pending", hasScript: true, script: "长口播稿", videoAvailable: false, hasCover: false});
(async () => {
''' + checks + r'''
})().catch(error => { console.error(error); process.exit(1); });
'''
        return self.node(harness, ROOT / "工作台原型/团队选题-领导.js")

    def test_01_three_sources_materialize_without_preexisting_folder(self):
        sources = (
            ("关键词搜视频", workbench.Search),
            ("粘贴链接", workbench.LinkParseJob),
            ("对标博主池", workbench.PoolRefreshJob),
        )
        for index, (source, job_class) in enumerate(sources, 1):
            with self.subTest(source=source):
                work_id = f"new-{index}"
                job = job_class("owner", (["测试"], None, None, 2, "forward"))
                job.result = {
                    "模式": "选题雷达", "搜索关键词": ["测试"], "来源": source,
                    "范围": "全部作品", "主排序": "forward", "抓取时间": "2026-12-07T10:00:00+08:00",
                    "各关键词统计": [], "提醒": "",
                    "作品": {work_id: {
                        "作品ID": work_id, "发布时间": "2026-12-01T08:00:00+08:00", "发布日期": "2026-12-01",
                        "博主": "测试博主", "封面标题": "测试作品", "封面标题来源": "平台短标题",
                        "视频描述": "测试作品", "时长秒": 30,
                        "数据": {"点赞": 1, "评论": 1, "转发": 2, "红心": 1, "抓取时间": "2026-12-07T10:00:00+08:00"},
                        "命中关键词": ["测试"],
                    }},
                }
                job.done.set()
                self.app.jobs[job.id] = job
                self.assertIsNone(job.radar_folder)
                body = {"work": work(work_id), "jobId": job.id, "account": "普娃号"}
                self.assertNotIn("radarFolder", body)
                result = self.app.team_add_preselection("owner", body)
                folder = self.material / result["radarFolder"]
                self.assertTrue(folder.is_dir())
                self.assertTrue((folder / "雷达结果.json").is_file())
                self.assertTrue((folder / "素材清单.json").is_file())
                self.assertEqual(self.app.local_team.get("同事A", work_id)["radarFolder"], result["radarFolder"])
        self.assertIn("...(source.radarFolder ? {} : {jobId: source.id})", self.local_js)
        self.assertNotIn("!work || !source.radarFolder", self.local_js)

    def test_02_upload_finds_completed_files_across_folders(self):
        (self.material / "新批次").mkdir()
        self.app.local_team.add("同事A", work(), "新批次", "普娃号")
        self.add_task(folder="旧批次")
        self.app.team_begin_uploads("owner", {"ids": ["w1"]})
        self.wait_submitted()
        self.assertEqual(len(self.client.submissions), 1)
        _, video_path, _ = self.app._team_ready_payload("同事A", "w1")
        self.assertEqual(video_path, (self.material / "旧批次/w1.mp4").resolve())

    def test_03_script_without_video_queues_download_before_upload_and_retry(self):
        start = self.local_js.index("  async function performUpload()")
        end = self.local_js.index("  function uploadItems", start)
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const source = fs.readFileSync(process.argv[1], "utf8");
const start = source.indexOf("  async function performUpload()");
const end = source.indexOf("  function uploadItems", start);
const calls = [];
const preItems = [{work: {id: "w1"}, radarFolder: "批次", hasVideo: false, hasScript: true}];
const pendingUploadIds = ["w1"];
const B = {showToast() {}};
const beginUpload = async ids => calls.push(["upload", ids]);
const submitGroup = async (ids, folder, auto) => calls.push(["download", ids, folder, auto]);
const groupsFor = () => new Map([["批次", ["w1"]]]);
const selected = new Set();
const makePerform = () => new Function("preItems", "pendingUploadIds", "canUpload", "beginUpload", "submitGroup", "groupsFor", "selected",
  source.slice(start, end) + "return performUpload;")(preItems, ["w1"], () => true, beginUpload, submitGroup, groupsFor, selected);
(async () => {
  await makePerform()();
  assert.deepEqual(calls, [["upload", []], ["download", ["w1"], "批次", true]]);
  await makePerform()();
  assert.deepEqual(calls[2], ["upload", []]);
  assert.deepEqual(calls[3], ["download", ["w1"], "批次", true]);
  console.log("ok");
})().catch(error => { console.error(error); process.exit(1); });
'''
        self.assertEqual(self.node(script, ROOT / "工作台原型/团队选题-本机.js"), "ok")
        self.assertIn("还缺视频或口播稿", self.local_js)

    def test_04_pairing_reload_and_leader_click_wait_for_config(self):
        self.assertIn("window.WXC_TEAM_RELOAD_CONFIG = reloadConfig", self.local_js)
        self.assertIn("globalThis.WXC_TEAM_RELOAD_CONFIG().catch", self.html)
        click_start = self.local_js.index('$("team-role-leader-btn")')
        self.assertLess(self.local_js.index("await loadConfig()", click_start), self.local_js.index("openLeader()", click_start))

    def test_05_switch_identity_resets_person_and_account_filters(self):
        output = self.leader_node(r'''
  __test.set({person: "同事A", account: "普娃号"});
  __test.showLogin();
  assert.deepEqual(__test.get(), {person: "all", account: "all", currentId: ""});
  console.log("ok");
''')
        self.assertEqual(output, "ok")

    def test_06_unconfirmed_account_text_is_saved_on_both_forms(self):
        for source, input_id, add_name in (
            (self.local_js, "team-account-input", "addAccount"),
            (self.leader_js, "team-public-account-input", "addPublicAccount"),
        ):
            self.assertIn(f'if ($("{input_id}").value.trim() && !{add_name}()) return;', source)
        self.assertIn("publicAccounts.length >= 20", self.leader_js)

    def test_07_unchanged_detail_preserves_script_scroll_and_selection(self):
        output = self.leader_node(r'''
  const rows = [record("r1"), record("r2")];
  __test.set({records: rows, currentId: "r1", identity: {role: "leader", name: "领导", accounts: []}});
  __test.renderDetail(rows);
  const info = element("team-detail-info");
  const firstScroll = info.scrollNode;
  firstScroll.scrollTop = 750;
  info.selectedText = "保留这段划选";
  __test.renderDetail(rows);
  assert.strictEqual(info.scrollNode, firstScroll);
  assert.equal(firstScroll.scrollTop, 750);
  assert.equal(info.selectedText, "保留这段划选");
  assert.equal(info.writes, 1);
  __test.set({currentId: "r2"});
  __test.renderDetail(rows);
  assert.notStrictEqual(info.scrollNode, firstScroll);
  assert.equal(info.scrollNode.scrollTop, 0);
  console.log("ok");
''')
        self.assertEqual(output, "ok")

    def test_08_reject_reason_clears_on_submit_cancel_and_record_change(self):
        self.assertIn('await api("decision"', self.leader_js)
        self.assertIn("clearRejectReason();\n      detailCache.delete(id)", self.leader_js)
        self.assertIn('rejectOpenId = ""; clearRejectReason(); render();', self.leader_js)
        output = self.leader_node(r'''
  const rows = [record("r1"), record("r2")];
  __test.set({records: rows, currentId: "r1", identity: {role: "leader", name: "领导", accounts: []}});
  element("team-reject-reason").value = "上一条的驳回原因";
  __test.openRecord("r2");
  assert.equal(element("team-reject-reason").value, "");
  console.log("ok");
''')
        self.assertEqual(output, "ok")

    def test_09_video_pauses_on_back_record_change_and_hidden_detail(self):
        output = self.leader_node(r'''
  const rows = [record("r1"), record("r2")];
  __test.set({records: rows, currentId: "r1", identity: {role: "leader", name: "领导", accounts: []}});
  const video = {paused: false, pause() { this.paused = true; }};
  element("team-detail-media").videos = [video];
  __test.openRecord("r2");
  assert.equal(video.paused, true);
  video.paused = false;
  __test.showLogin();
  assert.equal(video.paused, true);
  console.log("ok");
''')
        self.assertEqual(output, "ok")
        back = self.leader_js.index('$("team-detail-back")')
        self.assertIn("stopDetailMedia()", self.leader_js[back:back + 300])

    def test_10_preselection_refresh_preserves_list_and_active_controls(self):
        self.assertIn("const listHtmlCache = new Map()", self.local_js)
        self.assertIn("if (listHtmlCache.get(id) === html) return", self.local_js)
        self.assertIn("teamBusy || !hasProfile() || preControlActive()", self.local_js)
        self.assertIn('active.matches("input, select, textarea")', self.local_js)

    def test_11_preselection_script_button_opens_same_work_preview(self):
        start = self.local_js.index("  function preRow")
        end = self.local_js.index("  function submittedRow", start)
        row = self.local_js[start:end]
        self.assertNotIn("data-team-script", row)
        self.assertIn('data-team-preview="${esc(id)}" data-team-pane="pre"', row)
        self.assertIn("出口播稿", row)
        self.assertIn("startPreviewScript", self.html)
        self.assertIn("syncOpenVideoPreview", self.html)

    def test_12_submitted_script_loads_by_id_with_public_ownership_check(self):
        self.client.submissions = [{"id": "sub-own", "work": work(), "script": "公共电脑保留的完整口播稿", "hasScript": True}]
        result = self.app.team_submission_script("owner", {"submissionId": "sub-own"})
        self.assertEqual(result["script"], "公共电脑保留的完整口播稿")
        self.assertEqual(self.client.requested_record_ids, ["sub-own"])
        self.assertIn("team/submissions/script", self.html)
        self.assertIn("hasRemoteScript", self.local_js)
        self.assertIn("看口播稿", self.local_js)
        public = team.TeamStore(Path(self.temp) / "public-permission")
        own = public.colleague_session("本人", ["甲号"])
        other = public.colleague_session("别人", ["乙号"])
        upload_id = public.prepare(public.authenticate(own["token"]), {
            "work": work(), "account": "甲号", "title": "", "note": "", "script": "本人稿", "videoSize": 3, "cover": "",
        })
        import io
        record = public.upload_video(public.authenticate(own["token"]), upload_id, io.BytesIO(b"123"), 3)
        self.assertEqual(public.get_public_record(public.authenticate(own["token"]), record["id"])["script"], "本人稿")
        with self.assertRaises(team.TeamError) as denied:
            public.get_public_record(public.authenticate(other["token"]), record["id"])
        self.assertEqual(denied.exception.status, 403)

    def modal_z_order(self, first, second):
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  let modalStackSequence = 100;");
const end = html.indexOf("  window.WXC_TEAM_BRIDGE", start);
const make = id => ({id, style: {removeProperty(name) { delete this[name]; }}, classList: {
  values: new Set(), add(name) { this.values.add(name); }, remove(name) { this.values.delete(name); }, contains(name) { return this.values.has(name); },
}});
const modals = [make(process.argv[2]), make(process.argv[3])];
let observer;
globalThis.MutationObserver = class { constructor(callback) { observer = callback; } observe() {} };
globalThis.document = {querySelectorAll: () => modals};
eval(html.slice(start, end));
function open(modal) { modal.classList.add("open"); observer([{target: modal, oldValue: ""}]); }
open(modals[0]); open(modals[1]);
assert.ok(Number(modals[1].style.zIndex) > Number(modals[0].style.zIndex));
console.log("ok");
'''
        return self.node(script, ROOT / "工作台原型/视频号选题工作台-原型.html", first, second)

    def test_13_ai_key_modal_opens_above_download_modal(self):
        self.assertIn("#ai-key-modal { z-index: 95; }", self.html)
        self.assertEqual(self.modal_z_order("dl-modal", "ai-key-modal"), "ok")

    def test_14_repair_modal_opens_above_consent_modal(self):
        self.assertIn("#asr-repair-modal { z-index: 94; }", self.html)
        self.assertEqual(self.modal_z_order("consent-modal", "asr-repair-modal"), "ok")

    def test_15_old_update_page_reloads_when_new_tab_probes_first(self):
        update_root = Path(self.temp) / "package/.wxc-update"
        update_root.mkdir(parents=True)
        (update_root / "status.json").write_text(json.dumps({"status": "updated", "time": int(time.time())}), encoding="utf-8")
        with mock.patch.object(server.time, "monotonic", return_value=100):
            local_server = server.create_server(SimpleNamespace(package_root=Path(self.temp) / "package"), 0)
        self.addCleanup(local_server.server_close)
        self.assertEqual(local_server.update_ready_grace_until, 103)
        with mock.patch.object(server.time, "monotonic", return_value=100):
            for _ in range(2):
                with self.assertRaises(workbench.RequestError) as starting:
                    server.ready_response(local_server)
                self.assertEqual(starting.exception.status, 503)
        with mock.patch.object(server.time, "monotonic", return_value=102.999):
            with self.assertRaises(workbench.RequestError):
                server.ready_response(local_server)
        with mock.patch.object(server.time, "monotonic", return_value=103):
            self.assertEqual(server.ready_response(local_server), {"running": True})
            self.assertEqual(server.ready_response(local_server), {"running": True})
        script = r'''
const assert = require("node:assert/strict");
const updateRun = {target: "C3-NEW"};
let now = 0, readyCalls = 0, reloaded = false;
const $ = () => ({textContent: ""});
const delay = async ms => { now += ms / 1000; };
const location = {reload() { reloaded = true; }};
const helperRequest = async path => {
  if (path === "ready") { readyCalls++; if (now < 3) throw new Error(" restarting "); return {running: true}; }
  if (path === "version-check") return {currentVersion: "C3-NEW"};
  throw new Error(path);
};
async function waitForUpdateRestart() {
  let sawDown = false;
  for (let attempt = 0; attempt < 120 && updateRun; attempt += 1) {
    $("update-progress-text").textContent = sawDown ? "正在等待助手回来" : "助手正在重启";
    await delay(1000);
    try { await helperRequest("ready", {ms: 1200}); } catch { sawDown = true; continue; }
    if (!sawDown) continue;
    try {
      const info = await helperRequest("version-check", {ms: 3000});
      if (info.currentVersion === updateRun.target) { location.reload(); return; }
    } catch (error) { throw error; }
  }
  throw new Error("更新后未能重连，请重试");
}
(async () => {
  try { await helperRequest("ready"); } catch {}
  await waitForUpdateRestart();
  assert.equal(reloaded, true);
  assert.equal(readyCalls, 4);
  assert.equal(now, 3);
  console.log("ok");
})().catch(error => { console.error(error); process.exit(1); });
'''
        self.assertEqual(self.node(script), "ok")
        self.assertNotIn("if (!sawDown) continue;", self.html)

    def test_15b_new_tab_retries_update_503_until_ready(self):
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  async function probeLiveEnvironment()");
const code = html.slice(start, html.indexOf("  async function requestPairing(", start));
let now = 0, readyCalls = 0, statusCalls = 0, entered = false;
const timers = [];
const helperRequest = async path => {
  if (path === "ready") {
    readyCalls++;
    if (now < 3) { const error = new Error("助手正在完成更新重启"); error.status = 503; throw error; }
    return {running: true};
  }
  if (path === "status") { statusCalls++; return {ready: true, downloadTiming: {}}; }
  throw new Error(path);
};
const probe = new Function(
  "probeTimer", "probeInProgress", "pairRequested", "setupInProgress", "assistantReady", "helperRunning", "token",
  "clearTimeout", "showLiveEnvironment", "helperRequest", "liveDownloadTiming", "updateVersionBanner", "observeSetup",
  "enterLiveWorkbench", "showSetupOffer", "setTimeout",
  code + "return probeLiveEnvironment;"
)(
  null, false, false, false, false, false, "paired",
  () => {}, () => {}, helperRequest, {}, () => {}, async () => {},
  () => { entered = true; }, () => {}, (fn, ms) => { const timer = {fn, at: now + ms / 1000}; timers.push(timer); return timer; }
);
(async () => {
  await probe();
  assert.equal(readyCalls, 1);
  assert.equal(timers.length, 1);
  while (timers.length) {
    const timer = timers.shift();
    now = timer.at;
    await timer.fn();
  }
  assert.ok(now >= 3);
  assert.equal(readyCalls, 3);
  assert.equal(statusCalls, 1);
  assert.equal(entered, true);
  console.log("ok");
})().catch(error => { console.error(error); process.exit(1); });
'''
        self.assertEqual(self.node(script, ROOT / "工作台原型/视频号选题工作台-原型.html"), "ok")

    def feed_api(self, pages):
        api = Api()
        api.require_channels = mock.Mock()
        calls = []
        def get(_path, **query):
            index = int(query.get("next_marker") or 0)
            calls.append(index)
            objects = pages[index] if index < len(pages) else []
            more = index + 1 < len(pages)
            return {"code": 0, "data": {"data": {
                "object": objects, "continueFlag": 1 if more else 0,
                "lastBuffer": str(index + 1) if more else "", "contact": {"nickname": "测试博主"},
            }}}
        api.get = get
        return api, calls

    def test_16_pool_refresh_stops_by_limit_or_date_not_ten_pages(self):
        end = datetime.now().date()
        start = end - timedelta(days=365)
        now_ts = time.time()
        year_pages = [[raw_feed(f"year-{page}-{index}", now_ts - (page * 15 + index) * 86400) for index in range(15)] for page in range(12)]
        api, calls = self.feed_api(year_pages)
        result = radar.search_by_accounts_web(
            ["v2_test@finder"], start, end, api=api, checkpoint=lambda _delay=0: None,
            finish_checkpoint=lambda _delay=0: None, per_account_limit=500,
        )
        self.assertEqual(len(result["作品"]), 180)
        self.assertEqual(len(calls), 12)
        old_pages = [[raw_feed(f"old-{page}-{index}", now_ts - (page * 20 + index + 400) * 86400) for index in range(20)] for page in range(10)]
        api, calls = self.feed_api(old_pages)
        result = radar.search_by_accounts_web(
            ["v2_test@finder"], None, None, api=api, checkpoint=lambda _delay=0: None,
            finish_checkpoint=lambda _delay=0: None, per_account_limit=50,
        )
        self.assertEqual(len(result["作品"]), 50)
        self.assertEqual(len(calls), 3)
        self.assertTrue(result["各关键词统计"][0]["已翻完"])

    def test_17_possible_cantonese_respects_requested_draft_languages(self):
        self.assertEqual(tasks.effective_draft_lang("cantonese", "可能是粤语"), "cantonese")
        self.assertEqual(tasks.effective_draft_lang("both", "可能是粤语"), "both")
        self.assertEqual(tasks.effective_draft_lang("mandarin", "可能是粤语"), "mandarin")
        self.assertEqual(tasks.effective_draft_lang("cantonese", "普通话"), "mandarin")

    def test_18_library_doc_export_uses_selection_or_current_filter_and_real_title(self):
        self.assertIn("const scopedItems = hasSelection", self.html)
        self.assertIn("currentLibraryFilteredItems()", self.html)
        start = self.html.index("  const exportDocState =")
        end = self.html.index("  async function confirmExportDoc", start)
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const start = html.indexOf("  const exportDocState =");
const end = html.indexOf("  async function confirmExportDoc", start);
const elements = new Map();
const $ = id => { if (!elements.has(id)) elements.set(id, {hidden: false, disabled: false, textContent: "", innerHTML: "", classList: {add() {}}}); return elements.get(id); };
const getLiveTask = id => ({workId: id, radarFolder: "批次", title: id, step: "done", files: {"普通话稿": "稿.txt"}});
const escapeXml = String;
eval(html.slice(start, end));
openExportDocModal([{workId: "1"}, {workId: "2"}, {workId: "3"}], "all");
assert.equal($("export-doc-title").textContent, "导出文稿（全部 3 条）");
openExportDocModal([{workId: "1"}, {workId: "2"}], "selected");
assert.equal($("export-doc-title").textContent, "导出文稿（已勾选 2 条）");
console.log("ok");
'''
        self.assertEqual(self.node(script, ROOT / "工作台原型/视频号选题工作台-原型.html"), "ok")

    def test_19_mobile_url_only_uses_real_lan_private_addresses(self):
        class FakeSocket:
            values = iter(["198.18.0.1", "192.168.1.8"])
            def __init__(self, *_args):
                self.address = next(self.values)
            def connect(self, _target): pass
            def getsockname(self): return (self.address, 12345)
            def close(self): pass
        host_addresses = ["198.18.0.1", "192.168.1.9", "10.0.0.8", "172.16.1.8", "172.31.255.8", "172.32.0.1", "100.64.0.1", "127.0.0.1", "8.8.8.8"]
        with mock.patch.object(team.socket, "socket", FakeSocket), mock.patch.object(
            team.socket, "getaddrinfo", return_value=[(2, 1, 6, "", (address, 0)) for address in host_addresses]
        ):
            addresses = team.lan_ipv4_addresses()
        self.assertEqual(addresses, ["192.168.1.8", "192.168.1.9", "10.0.0.8", "172.16.1.8", "172.31.255.8"])
        self.assertNotIn("198.18.0.1", addresses)

    def test_20_upload_begin_failure_says_tasks_already_queued(self):
        start = self.local_js.index("  async function submitGroup")
        end = self.local_js.index("  function groupsFor", start)
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const source = fs.readFileSync(process.argv[1], "utf8");
const start = source.indexOf("  async function submitGroup");
const end = source.indexOf("  function groupsFor", start);
const messages = [];
const B = {
  helperRequest: async path => path === "tasks/plan"
    ? {ticket: "ticket", needsNetwork: false, asrReady: true, ffmpegReady: true}
    : {started: true},
  refreshLiveTasks: async () => {}, refreshTeam: async () => {},
  showToast: message => messages.push(message), showLiveFailure: error => { throw error; },
};
const beginUpload = async () => { throw new Error("公共电脑暂时连不上"); };
const submitGroup = new Function("B", "beginUpload", "refreshTeam", source.slice(start, end) + "return submitGroup;")(B, beginUpload, async () => {});
(async () => {
  const result = await submitGroup(["w1"], "批次", true);
  assert.equal(result, true);
  assert.match(messages[0], /^已加入下载队列，上传没开始，稍后点「上传」重试/);
  assert.doesNotMatch(messages[0], /未加入下载队列/);
  console.log("ok");
})().catch(error => { console.error(error); process.exit(1); });
'''
        self.assertEqual(self.node(script, ROOT / "工作台原型/团队选题-本机.js"), "ok")

    def test_21_submission_restores_correct_radar_folder_field(self):
        self.add_task(folder="保留批次")
        self.client.submissions = [{"id": "sub-folder", "work": work(), "account": "普娃号", "status": "pending", "submitter": "同事A", "hasScript": True}]
        records = self.app.team_submissions("owner")["records"]
        self.assertEqual(records[0]["radarFolder"], "保留批次")
        self.assertNotIn("雷达目录", self.app.task_store().get("w1", radar_folder="保留批次"))

    def test_22_leader_layout_matches_approved_structure(self):
        self.assertNotIn('id="team-detail-position"', self.leader_html)
        self.assertIn('class="leader-media-title" id="team-detail-title"', self.leader_html)
        self.assertIn("margin-bottom: 4px", self.leader_html)
        self.assertIn(".leader-info .team-metric dd { font-size: 20px; font-weight: 700; }", self.leader_html)
        output = self.leader_node(r'''
  const row = record("r1");
  row.work.blogger = "示例教育号";
  row.work.date = "2026-11-20";
  row.submittedAt = "2026-12-04T10:20:00";
  const card = __test.listHtml(row);
  assert.match(card, /<span class="team-account-chip">普娃号<\/span>/);
  assert.match(card, /<strong>同事A<\/strong> 上传 · 12-04 10:20/);
  assert.doesNotMatch(card, /示例教育号|选题参考/);
  assert.equal((card.match(/class="leader-list-metric"/g) || []).length, 4);
  __test.set({records: [row], currentId: "r1", identity: {role: "leader", name: "领导", accounts: []}});
  __test.renderDetail([row]);
  const info = element("team-detail-info").innerHTML;
  assert.doesNotMatch(info, /leader-detail-meta|同事A|第 \d+ 条/);
  assert.match(info, /team-account-chip.*选题参考/);
  assert.match(info, /leader-script-scroll/);
  assert.equal(element("team-detail-title").title, "标题r1");
  const meta = __test.mediaContentHtml(row, "VIDEO");
  assert.match(meta, /示例教育号 · 11-20 发布/);
  assert.doesNotMatch(meta, /同事A|2026-11-20/);
  console.log("ok");
''')
        self.assertEqual(output, "ok")

    def test_23_single_download_updates_existing_search_row_without_refresh(self):
        script = r'''
const assert = require("node:assert/strict");
const fs = require("node:fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const mediaCode = html.slice(html.indexOf("  function taskMedia("), html.indexOf("  function videoRowKey("));
const updateCode = html.slice(html.indexOf("  function updateVideoRow("), html.indexOf("  function videoRowEntry("));
let task = null;
const state = {selectedIds: new Set()};
const liveResult = {autoDownload: false, radarFolder: "batch"};
const livePoolResult = {autoDownload: false, radarFolder: ""};
const document = {createElement() {
  return {content: {}, set innerHTML(value) {
    this.content.firstElementChild = {innerHTML: value.replace(/^<div class="v-thumbs">/, "").replace(/<\/div>$/, "")};
  }};
}};
const makeRow = () => {
  const children = {
    ".row-check": {checked: false}, ".v-thumbs": {innerHTML: ""}, ".v-main": {innerHTML: ""},
    ".v-hit-column": {innerHTML: ""}, ".v-metrics": {innerHTML: ""},
  };
  return {
    dataset: {}, children,
    classList: {values: new Set(), toggle(name, force) { if (force) this.values.add(name); else this.values.delete(name); }, contains(name) { return this.values.has(name); }},
    querySelector(selector) { return children[selector]; },
  };
};
const {updateVideoRow} = new Function(
  "state", "liveResult", "livePoolResult", "getLiveTask", "escapeXml", "document", "setHtmlIfChanged",
  "keywordContent", "videoMetricsHtml", "videoHitColumnHtml",
  mediaCode + updateCode + "return {updateVideoRow};"
)(state, liveResult, livePoolResult, () => task, String, document,
  (el, value) => { el.innerHTML = value; }, () => "标题", () => "", () => "");
const row = makeRow();
const work = {id: "w1", coverUrl: "cover.png"};
const update = () => updateVideoRow(row, work, "forward", 0, 1, "keywords");
const thumbCount = () => (row.children[".v-thumbs"].innerHTML.match(/class="v-thumb"/g) || []).length;
update();
assert.equal(row.classList.contains("cover-only"), true);
assert.equal(thumbCount(), 1);
task = {step: "done", frameUrl: "frame.png", videoUrl: "video.mp4", files: {"视频": "batch/w1.mp4", "视频画面": "batch/w1.jpg"}};
update();
assert.equal(row.classList.contains("with-video"), true);
assert.equal(row.classList.contains("cover-only"), false);
assert.equal(thumbCount(), 2);
assert.match(row.children[".v-thumbs"].innerHTML, /frame\.png/);
delete task.files["视频"];
update();
assert.equal(row.classList.contains("cover-only"), true);
assert.equal(row.classList.contains("with-video"), false);
assert.equal(thumbCount(), 1);
assert.doesNotMatch(row.children[".v-thumbs"].innerHTML, /视频画面/);
console.log("ok");
'''
        self.assertEqual(self.node(script, ROOT / "工作台原型/视频号选题工作台-原型.html"), "ok")


if __name__ == "__main__":
    unittest.main()
