"""关键词选题雷达自动测试：模拟下载器接口、Node.js 执行全局脚本、假 ffmpeg/whisper。

不连真实微信、不修改系统上网设置，可独立运行也可与 test_wxc.py 一起运行。
"""

import importlib.util
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

SRC_ROOT = Path(__file__).resolve().parents[1]
COMMON_ROOT = SRC_ROOT / "common"
if str(COMMON_ROOT) not in sys.path:
    sys.path.insert(0, str(COMMON_ROOT))
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

# 延迟到 setUpModule 再导入 wxc，避免 unittest discover 先导入本文件时抢先固化 paths.API_BASE，影响 test_wxc.py。
api_mod = download = excel = manifest_mod = radar = report = service = transcribe = util = None
Api = Manifest = None


def _ensure_wxc_loaded():
    global api_mod, download, excel, manifest_mod, radar, report, service, transcribe, util, Api, Manifest
    if util is not None:
        return
    from wxc import api as _api, download as _dl, excel as _ex, manifest as _mf, radar as _rd, report as _rp, service as _sv, transcribe as _tr, util as _ut
    api_mod, download, excel, manifest_mod, radar, report, service, transcribe, util = (
        _api, _dl, _ex, _mf, _rd, _rp, _sv, _tr, _ut
    )
    Api = _api.Api
    Manifest = _mf.Manifest


def setUpModule():
    import no_gui_guard
    no_gui_guard.install()
    _ensure_wxc_loaded()

def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()


from datetime import timezone  # noqa: E402
TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stamp(days_ago, hour=12):
    moment = datetime.now(TZ).replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return int(moment.timestamp())


def make_video_entry(work_id, days_ago, forward=10, fav=5, like=20, comment=3,
                     title="广州小升初干货", nickname="悦姐探粤校", username="v2_yue@finder",
                     seconds=60, export_id="", nonce_id="", include_media_url=True,
                     highlight=False):
    desc_title = f'<em class="highlight">{title}</em>' if highlight else title
    media_obj = {
        "videoPlayLen": seconds,
        "width": 1080,
        "height": 1920,
        "fileSize": 12000000,
        "spec": [
            {"fileFormat": "xWT111", "width": 720, "height": 1280, "levelOrder": 100, "videoBitrate": 1000, "audioBitrate": 128},
            {"fileFormat": "xWT113", "width": 576, "height": 1024, "levelOrder": 300, "videoBitrate": 500, "audioBitrate": 96},
        ],
    }
    if include_media_url:
        media_obj.update({
            "url": "https://example.invalid/signed?token=secret&encfilekey=abc",
            "urlToken": "tok_secret_123",
            "decodeKey": "decode_secret_456",
            "fullUrl": "https://example.invalid/full?sign=xyz",
        })
    entry = {
        "id": str(work_id),
        "createtime": stamp(days_ago),
        "forwardCount": forward,
        "favCount": fav,
        "likeCount": like,
        "commentCount": comment,
        "objectNonceId": nonce_id or f"nid_{work_id}",
        "contact": {
            "username": username,
            "nickname": f'<em class="highlight">{nickname}</em>' if highlight else nickname,
            "signature": "升学老师，微信号 wx123456",
        },
        "objectDesc": {
            "description": f"{desc_title}。记得看重点 #广州小升初 #升学",
            "shortTitle": [{"shortTitle": desc_title}],
            "mediaType": 4,
            "media": [media_obj],
        },
        "objectExtend": {"exportId": export_id or f"export/{work_id}"},
    }
    return entry


class RadarMockState:
    def __init__(self):
        self.alive = True
        self.channels_connected = True
        self.shim_active = True
        self.has_finder_search = True
        self.search_pages = {}  # query -> list of pages (each page is list of video entries)
        self.account_pages = {}  # query -> list of pages (each page is list of contact items)
        self.account_feeds = {}  # username -> list of pages
        self.feed_profiles = {}  # key (oid:nid or eid) -> feed entry
        self.search_requests = []
        self.profile_requests = []
        self.feed_requests = []
        self.tasks = {}
        self.next_id = 1
        self.created_payloads = []
        self.fail_create_ids = set()
        self.stuck_marker = False
        self.scene19_err_code = 0
        self.scene19_err_msg = ""
        self.raw_search_responses = {}  # (real_kw, page_index) -> custom payload["data"] dict
        self.search_http_responses = {}  # (real_kw, page_index) -> downloader response


RADAR_STATE = RadarMockState()


class RadarHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not RADAR_STATE.alive:
            return
        url = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/api/channels/status":
            return self._send({"code": 0, "data": {"available": RADAR_STATE.channels_connected}})

        if url.path == "/api/channels/contact/search":
            kw = query.get("keyword", "")
            marker = query.get("next_marker", "")
            RADAR_STATE.search_requests.append((kw, marker))
            if kw == "wxcScene:probe":
                if not RADAR_STATE.shim_active:
                    return self._send({"code": 0, "data": {"errCode": 0, "data": {"infoList": [], "objectList": []}}})
                return self._send({
                    "code": 0,
                    "data": {
                        "errCode": 0,
                        "errMsg": "",
                        "data": {"infoList": [], "objectList": []},
                        "wxc_shim": 1,
                        "wxc_shim_version": "1",
                        "has_finder_search": RADAR_STATE.has_finder_search,
                        "allowed_scenes": [13, 19, 20, 21, 22, 23],
                    },
                })
            if kw.startswith("wxcScene:"):
                if not RADAR_STATE.shim_active:
                    return self._send({"code": 0, "data": {"errCode": 0, "data": {"infoList": [], "objectList": []}}})
                if RADAR_STATE.scene19_err_code:
                    return self._send({
                        "code": 0,
                        "data": {
                            "errCode": RADAR_STATE.scene19_err_code,
                            "errMsg": RADAR_STATE.scene19_err_msg or "内部搜索失败",
                            "wxc_shim": 1,
                            "data": {},
                        },
                    })
                parts = kw.split(":", 2)
                real_kw = parts[2] if len(parts) == 3 else ""
                index = int(marker or 0)
                if (real_kw, index) in RADAR_STATE.search_http_responses:
                    return self._send(RADAR_STATE.search_http_responses[(real_kw, index)])
                if (real_kw, index) in RADAR_STATE.raw_search_responses:
                    return self._send({"code": 0, "data": RADAR_STATE.raw_search_responses[(real_kw, index)]})
                pages = RADAR_STATE.search_pages.get(real_kw, [])
                page = pages[index] if index < len(pages) else []
                more = index + 1 < len(pages)
                next_marker = ("same" if RADAR_STATE.stuck_marker else str(index + 1)) if more else ""
                return self._send({
                    "code": 0,
                    "data": {
                        "errCode": 0,
                        "wxc_shim": 1,
                        "wxc_scene": 19,
                        "data": {
                            "infoList": [],
                            "objectList": page,
                            "continueFlag": 1 if more else 0,
                            "lastBuff": next_marker,
                        },
                    },
                })
            # Native contact search
            pages = RADAR_STATE.account_pages.get(kw, [])
            index = int(marker or 0)
            page = pages[index] if index < len(pages) else []
            more = index + 1 < len(pages)
            next_marker = ("same" if RADAR_STATE.stuck_marker else str(index + 1)) if more else ""
            return self._send({
                "code": 0,
                "data": {
                    "errCode": 0,
                    "data": {
                        "infoList": page,
                        "objectList": [],
                        "continueFlag": 1 if more else 0,
                        "lastBuff": next_marker,
                    },
                },
            })

        if url.path == "/api/channels/feed/profile":
            RADAR_STATE.profile_requests.append(dict(query))
            oid = query.get("oid", "")
            nid = query.get("nid", "")
            eid = query.get("eid", "")
            entry = None
            if oid and nid:
                entry = RADAR_STATE.feed_profiles.get(f"{oid}:{nid}")
            if not entry and eid:
                entry = RADAR_STATE.feed_profiles.get(eid)
            if not entry:
                return self._send({"code": 0, "data": {"errCode": 1011, "errMsg": "not found"}})
            return self._send({"code": 0, "data": {"errCode": 0, "data": {"object": entry}}})

        if url.path == "/api/channels/contact/feed/list":
            username = query.get("username", "")
            index = int(query.get("next_marker") or 0)
            RADAR_STATE.feed_requests.append((username, index))
            pages = RADAR_STATE.account_feeds.get(username, [])
            page = pages[index] if index < len(pages) else []
            more = index + 1 < len(pages)
            next_marker = str(index + 1) if more else ""
            return self._send({"code": 0, "data": {"data": {"object": page, "continueFlag": 1 if more else 0, "lastBuffer": next_marker}}})

        if url.path == "/api/v1/download_task/list":
            if query.get("task_id"):
                return self._send({"code": 0, "data": RADAR_STATE.tasks.get(int(query["task_id"]), {})})
            items = list(RADAR_STATE.tasks.values())
            if query.get("status"):
                wanted = {int(s) for s in query["status"].split(",")}
                items = [t for t in items if t["status"] in wanted]
            page, size = int(query.get("page", 1)), min(int(query.get("page_size", 20)), 100)
            chunk = items[(page - 1) * size: page * size]
            return self._send({"code": 0, "data": {"list": chunk, "total": len(items), "page": page, "page_size": size, "stats": {}}})

        self._send({"code": 404, "msg": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        url = urllib.parse.urlparse(self.path)
        if url.path == "/api/v1/download_task/create":
            RADAR_STATE.created_payloads.append(payload)
            results = []
            for obj in payload["objects"]:
                work_id = str(obj["content"]["id"])
                if work_id in RADAR_STATE.fail_create_ids:
                    results.append({"code": 500, "msg": "模拟创建失败", "data": {}})
                    continue
                task_id = RADAR_STATE.next_id
                RADAR_STATE.next_id += 1
                name = (obj["content"]["objectDesc"]["description"] or work_id)[:20]
                RADAR_STATE.tasks[task_id] = {
                    "id": task_id,
                    "status": 0,
                    "name": name,
                    "unique_id": f"wxchannels:{work_id}:{obj['config'].get('spec', '')}",
                    "config_json": json.dumps({"download_dir": obj["download_dir"]}),
                    "files": [],
                    "_dir": obj["download_dir"],
                }
                results.append({"code": 0, "msg": "成功", "data": {"id": task_id}})
            return self._send({"code": 0, "data": {"tasks": results}})

        if url.path == "/api/v1/download_task/start":
            results = []
            for task_id in payload["task_ids"]:
                task = RADAR_STATE.tasks[task_id]
                path = Path(task["_dir"]) / f"{task['name']}_xWT111.mp4"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("TEXT:今天讲广州小升初摇号政策。", encoding="utf-8")
                task["status"] = 5
                task["files"] = [{"kind": "video", "file_path": str(path)}]
                results.append({"task_id": task_id, "success": True})
            return self._send({"code": 0, "data": {"results": results}})

        self._send({"code": 404, "msg": "not found"})


RADAR_PORT = free_port()
RADAR_BASE = f"http://127.0.0.1:{RADAR_PORT}"
RADAR_SERVER = ThreadingHTTPServer(("127.0.0.1", RADAR_PORT), RadarHandler)
threading.Thread(target=RADAR_SERVER.serve_forever, daemon=True).start()


FAKE_FFPROBE = r'''
import json, sys
path = sys.argv[-1]
text = open(path, encoding="utf-8", errors="replace").read()
if text.startswith("BROKEN"):
    sys.stderr.write("Invalid data\n")
    sys.exit(1)
print(json.dumps({"format": {"duration": "60.0"}, "streams": [
    {"codec_type": "video", "width": 720, "height": 1280}, {"codec_type": "audio"}]}))
'''

FAKE_FFMPEG = r'''
import sys
args = sys.argv[1:]
src = args[args.index("-i") + 1]
dst = args[-1]
text = open(src, encoding="utf-8").read()
with open(dst, "wb") as out:
    out.write(b"RIFF" + b"\0" * 40)
    out.write(text.encode("utf-8"))
    out.write(b"\0" * 32000)
'''

FAKE_WHISPER = r'''
import sys
args = sys.argv[1:]
audio = args[args.index("-f") + 1]
base = args[args.index("-of") + 1]
data = open(audio, "rb").read()[44:].split(b"\0", 1)[0].decode("utf-8")
text = data[5:] if data.startswith("TEXT:") else data
open(base + ".txt", "w", encoding="utf-8").write(text + "\n")
open(base + ".srt", "w", encoding="utf-8").write("1\n00:00:00,000 --> 00:00:02,000\n" + text + "\n")
sys.stderr.write("whisper_full: auto-detected language: zh (p = 0.95)\n")
'''


def _write_exe(path, body):
    path.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def _find_forbidden_keys(obj, keys, path=""):
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            cur = f"{path}.{k}" if path else str(k)
            if k in keys:
                hits.append(cur)
            hits.extend(_find_forbidden_keys(v, keys, cur))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_find_forbidden_keys(item, keys, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        for token in ("token=secret", "encfilekey=", "example.invalid", "tok_secret", "decode_secret"):
            if token in obj:
                hits.append(f"{path}={token}")
    return hits


class RadarBase(unittest.TestCase):
    def setUp(self):
        _ensure_wxc_loaded()
        RADAR_STATE.__init__()
        self.temp = Path(tempfile.mkdtemp(prefix="wxc-radar-test-"))
        self.runtime = self.temp / "runtime"
        self.runtime.mkdir(parents=True)
        bin_dir = self.temp / "bin"
        bin_dir.mkdir()
        self.ffprobe = _write_exe(bin_dir / "ffprobe", FAKE_FFPROBE)
        self.ffmpeg = _write_exe(bin_dir / "ffmpeg", FAKE_FFMPEG)
        self.whisper = _write_exe(bin_dir / "whisper-cli", FAKE_WHISPER)
        self.model = bin_dir / "ggml-large-v3-turbo-q5_0.bin"
        self.model.write_bytes(b"model")

        self._env_patch = mock.patch.dict(os.environ, {
            "WX_CHANNELS_RUNTIME": str(self.runtime),
            "WX_CHANNELS_API_BASE": RADAR_BASE,
            "WXC_SENSEVOICE_DIR": str(self.temp / "no_sv"),
            "FFPROBE": str(self.ffprobe),
            "FFMPEG": str(self.ffmpeg),
            "WHISPER_CLI": str(self.whisper),
            "WHISPER_MODEL": str(self.model),
        })
        self._env_patch.start()
        self._api_base_patch = mock.patch.object(api_mod, "API_BASE", RADAR_BASE)
        self._api_base_patch.start()
        orig_init = Api.__init__

        def patched_init(api_self, base=None, timeout=60):
            orig_init(api_self, base=base or RADAR_BASE, timeout=timeout)

        self._api_init_patch = mock.patch.object(Api, "__init__", patched_init)
        self._api_init_patch.start()

    def tearDown(self):
        self._api_init_patch.stop()
        self._api_base_patch.stop()
        self._env_patch.stop()
        shutil.rmtree(self.temp, ignore_errors=True)

    def install_script(self):
        return radar.install_script()


class GlobalScriptJsTests(unittest.TestCase):
    def _run_node(self, harness):
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 node 执行 global.js 测试")
        script_path = COMMON_ROOT / "wxc" / "inject" / "global.js"
        done = subprocess.run(
            [node, "-e", harness],
            env=dict(os.environ, GLOBAL_JS_PATH=str(script_path)),
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_global_js_behavior_in_node(self):
        self._run_node(r"""
const assert = require("assert");
(async () => {
  const origCalls = [];
  const finderCalls = [];
  globalThis.WXU = {
    API2: {
      finderSearch: async (payload) => {
        finderCalls.push(payload);
        return { errCode: 0, data: { infoList: [], objectList: [{ id: "101" }] } };
      },
    },
  };
  globalThis.ws_client$ = {
    methods: {
      __wx_handle_api_call: async (msg, socket) => {
        origCalls.push(msg);
        socket.send(JSON.stringify({ id: msg.id, data: { orig: true } }));
      },
    },
  };
  require(process.env.GLOBAL_JS_PATH);

  const sent = [];
  const mkSock = () => ({ send: (s) => sent.push(JSON.parse(s)) });

  // 1. probe: zero finderSearch calls
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 1, key: "key:channels:contact_list", data: { keyword: "wxcScene:probe" } },
    mkSock()
  );
  assert.strictEqual(finderCalls.length, 0);
  assert.strictEqual(sent[0].data.wxc_shim, 1);
  assert.strictEqual(sent[0].data.wxc_shim_version, "2");
  assert.strictEqual(sent[0].data.has_finder_search, true);

  // 2. scene 19 search with URL-encoded next_marker
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 2, key: "key:channels:contact_list", data: { keyword: "wxcScene:19:广州小升初", next_marker: "p%3D2" } },
    mkSock()
  );
  assert.strictEqual(finderCalls.length, 1);
  assert.strictEqual(finderCalls[0].scene, 19);
  assert.strictEqual(finderCalls[0].query, "广州小升初");
  assert.strictEqual(finderCalls[0].lastBuff, "p=2");
  assert.strictEqual(sent[1].data.wxc_shim, 1);
  assert.strictEqual(sent[1].data.wxc_scene, 19);

  // 3. scene not in allowlist -> rejected, zero finderSearch calls
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 3, key: "key:channels:contact_list", data: { keyword: "wxcScene:99:广州小升初" } },
    mkSock()
  );
  assert.strictEqual(finderCalls.length, 1);
  assert.strictEqual(sent[2].data.errCode, 4001);
  assert.strictEqual(sent[2].data.wxc_error, "scene_not_allowed");

  // 4. empty query -> rejected, zero finderSearch calls
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 4, key: "key:channels:contact_list", data: { keyword: "wxcScene:19:   " } },
    mkSock()
  );
  assert.strictEqual(finderCalls.length, 1);
  assert.strictEqual(sent[3].data.errCode, 4002);

  // 5. pass-through without prefix and other keys
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 5, key: "key:channels:contact_list", data: { keyword: "普通博主搜索" } },
    mkSock()
  );
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 6, key: "key:channels:feed_list", data: { username: "u1" } },
    mkSock()
  );
  assert.strictEqual(origCalls.length, 2);
  assert.strictEqual(sent[4].data.orig, true);
  assert.strictEqual(sent[5].data.orig, true);

  // 6. missing finderSearch
  delete globalThis.WXU.API2.finderSearch;
  await globalThis.ws_client$.methods.__wx_handle_api_call(
    { id: 7, key: "key:channels:contact_list", data: { keyword: "wxcScene:19:KET" } },
    mkSock()
  );
  assert.strictEqual(sent[6].data.errCode, 5001);
  assert.strictEqual(sent[6].data.wxc_error, "finder_search_missing");
})().catch((err) => { console.error(err); process.exit(1); });
""")

    def test_global_js_installs_after_slow_start_and_rewraps_after_reconnect(self):
        self._run_node(r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

// 用模拟时钟执行实际的重试回调，避免测试等待真实的 5 秒。
let now = 0;
const timers = new Set();
function schedule(callback, delay, repeat) {
  const timer = { callback, due: now + delay, repeat };
  timers.add(timer);
  return timer;
}
function advanceTo(end) {
  while (true) {
    const next = [...timers].sort((a, b) => a.due - b.due)[0];
    if (!next || next.due > end) break;
    now = next.due;
    if (next.repeat) next.due += next.repeat;
    else timers.delete(next);
    next.callback();
  }
  now = end;
}

(async () => {
  const page = {};
  vm.runInNewContext(fs.readFileSync(process.env.GLOBAL_JS_PATH, "utf8"), {
    window: page,
    setTimeout: (callback, delay) => schedule(callback, delay, 0),
    setInterval: (callback, delay) => schedule(callback, delay, delay),
    clearInterval: (timer) => timers.delete(timer),
  });

  advanceTo(5000);
  const initial = () => {};
  page.ws_client$ = { methods: { __wx_handle_api_call: initial } };
  advanceTo(5500);
  const firstWrapper = page.ws_client$.methods.__wx_handle_api_call;
  assert.notStrictEqual(firstWrapper, initial, "入口晚到也要安装");
  advanceTo(9500);
  assert.strictEqual(page.ws_client$.methods.__wx_handle_api_call, firstWrapper);

  const message = { key: "key:channels:contact_list", data: { keyword: "普通搜索" } };
  const socket = {};
  const originalResult = {};
  let calls = 0;
  const methods = {
    __wx_handle_api_call(msg, sock) {
      assert.strictEqual(this, methods);
      assert.strictEqual(msg, message);
      assert.strictEqual(sock, socket);
      calls += 1;
      return originalResult;
    },
  };
  const replacement = methods.__wx_handle_api_call;
  page.ws_client$.methods = methods;
  advanceTo(11500);
  const secondWrapper = methods.__wx_handle_api_call;
  assert.notStrictEqual(secondWrapper, replacement, "重连换掉入口后要重新安装");
  assert.notStrictEqual(secondWrapper, firstWrapper);
  advanceTo(15500);
  assert.strictEqual(methods.__wx_handle_api_call, secondWrapper, "定期检查不能重复包装");
  assert.strictEqual(await methods.__wx_handle_api_call(message, socket), originalResult);
  assert.strictEqual(calls, 1);
})().catch((err) => { console.error(err); process.exit(1); });
""")

    def test_global_js_retries_after_install_throws_once(self):
        self._run_node(r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const page = {};
const timers = [];
function runNextCheck(expectedDelay) {
  assert.strictEqual(timers.length, 1, "每轮都应安排一次后续检查");
  const { callback, delay } = timers.shift();
  assert.strictEqual(delay, expectedDelay);
  callback();
}

vm.runInNewContext(fs.readFileSync(process.env.GLOBAL_JS_PATH, "utf8"), {
  window: page,
  setTimeout(callback, delay) {
    timers.push({ callback, delay });
  },
});

const original = () => {};
const methods = { __wx_handle_api_call: original };
page.ws_client$ = {
  get methods() {
    page.ws_client$ = { methods };
    throw new Error("模拟入口读取偶发失败");
  },
};
assert.throws(() => runNextCheck(500), /模拟入口读取偶发失败/);
assert.strictEqual(methods.__wx_handle_api_call, original);

runNextCheck(500);
const wrapped = methods.__wx_handle_api_call;
assert.notStrictEqual(wrapped, original, "下一轮应装上已经就绪的入口");
runNextCheck(2000);
assert.strictEqual(methods.__wx_handle_api_call, wrapped, "后续检查不能重复包装");
""")


class ScriptInstallAndProbeTests(RadarBase):
    def test_install_update_foreign_conflict_and_stop_keeps_script(self):
        target = self.runtime / "global.js"
        res1 = radar.install_script()
        self.assertTrue(res1["安装"])
        self.assertTrue(res1["需要重启微信"])
        self.assertTrue(target.is_file())

        res2 = radar.install_script()
        self.assertFalse(res2["安装"])
        self.assertFalse(res2["需要重启微信"])

        # 模拟旧版已管理脚本 -> 自动升级
        target.write_text(f"// {radar.SCRIPT_MARKER} v0\n", encoding="utf-8")
        res3 = radar.install_script()
        self.assertTrue(res3["更新"])

        # 模拟用户自己的非本工具脚本 -> 绝不覆盖
        target.write_text("console.log('my custom script');\n", encoding="utf-8")
        with self.assertRaises(util.UserError):
            radar.install_script()
        self.assertEqual(target.read_text(encoding="utf-8"), "console.log('my custom script');\n")

        # env stop 不删脚本
        target.unlink()
        radar.install_script()
        with mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "restore_network", return_value={"需要恢复": False}):
            service.stop()
        self.assertTrue(target.is_file())

    def test_env_check_and_status_probe_states(self):
        # 1. 未安装脚本（即使下载器跑着也不乱探测）
        c1 = service.check()
        self.assertFalse(c1["关键词搜视频可用"])
        self.assertEqual(c1["关键词搜视频状态"], "script_missing")
        self.assertEqual(RADAR_STATE.search_requests, [])

        # 2. 已安装 + 已重启加载 -> ok
        self.install_script()
        c2 = service.check()
        self.assertTrue(c2["关键词搜视频可用"])
        self.assertEqual(c2["关键词搜视频状态"], "ok")

        # 3. 没重启微信（返回没有 wxc_shim）
        RADAR_STATE.shim_active = False
        c3 = service.check()
        self.assertFalse(c3["关键词搜视频可用"])
        self.assertEqual(c3["关键词搜视频状态"], "wechat_restart_required")

        # 4. 微信内部 finderSearch 入口失效
        RADAR_STATE.shim_active = True
        RADAR_STATE.has_finder_search = False
        s4 = service.status()
        self.assertFalse(s4["关键词搜视频可用"])
        self.assertEqual(s4["关键词搜视频状态"], "scene19_unavailable")

    def test_probe_hides_quoted_credentials_in_reply_and_service_error(self):
        self.install_script()
        detail = '{"decodeKey":"probe-only-secret","urlToken":"probe-only-token"}'
        reply = {"wxc_shim": 1, "errCode": 5002, "errMsg": detail}
        with mock.patch.object(Api, "probe_radar", return_value=reply):
            response = service.check()
            self.assertEqual(response["关键词搜视频状态"], "scene19_unavailable")
            self.assertNotIn("probe-only", response["关键词搜视频说明"])
            self.assertIn("[已隐藏]", response["关键词搜视频说明"])
        with mock.patch.object(Api, "probe_radar", side_effect=util.UserError(detail)):
            response = service.check()
            self.assertEqual(response["关键词搜视频状态"], "probe_error")
            self.assertNotIn("probe-only", response["关键词搜视频说明"])
            self.assertIn("[已隐藏]", response["关键词搜视频说明"])


class SearchVideosTests(RadarBase):
    def test_multi_keyword_merge_dedupe_relevance_paging_and_cleaning(self):
        self.install_script()
        # 第1页故意放一条超出范围的旧视频，验证不会提前停，第2页照常翻出新视频
        RADAR_STATE.search_pages = {
            "广州小升初": [
                [
                    make_video_entry("1001", days_ago=90, forward=999, title="去年旧爆款"),
                    make_video_entry("1002", days_ago=2, forward=50, fav=10, like=80, comment=4,
                                     title="广州小升初指南", highlight=True),
                    {"id": "9999", "createtime": stamp(0), "liveInfo": {"streamUrl": "x"},
                     "objectDesc": {"mediaType": 9, "media": [{"videoPlayLen": 0}]}},  # 直播间应被过滤
                ],
                [
                    make_video_entry("1003", days_ago=1, forward=120, fav=40, like=60, comment=12,
                                     title="二线梯队怎么选"),
                ],
            ],
            "越秀小升初": [
                [
                    make_video_entry("1002", days_ago=2, forward=50, fav=10, like=80, comment=4,
                                     title="广州小升初指南"),  # 与上一词重复
                    make_video_entry("1004", days_ago=3, forward=0, fav=200, like=300, comment=50,
                                     title="越秀摇号规则"),
                ],
            ],
        }
        folder = self.temp / "选题雷达-测试"
        start, end = util.resolve_range(days=30)
        sleeps = []
        with mock.patch.object(radar.time, "sleep", side_effect=sleeps.append):
            summary = radar.search_videos(["广州小升初", "越秀小升初"], start, end, folder, pages=3, sort_by="forward")

        self.assertTrue(summary["可用"])
        self.assertEqual(summary["去重并筛选后总数"], 3)
        # 翻页和跨词之间间隔不少于 3 秒
        self.assertTrue(sleeps and all(s >= 3.0 for s in sleeps), sleeps)

        radar_json = json.loads((folder / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        works_map = radar_json["作品"]
        self.assertEqual(set(works_map.keys()), {"1002", "1003", "1004"})
        self.assertEqual(works_map["1002"]["命中关键词"], ["广州小升初", "越秀小升初"])
        self.assertNotIn("<em", works_map["1002"]["视频描述"])
        self.assertNotIn("<em", works_map["1002"]["封面标题"])
        self.assertNotIn("<em", works_map["1002"]["博主"])
        self.assertIn("#广州小升初", works_map["1002"]["视频描述"])
        # 直播和超期旧视频都不在其中
        self.assertNotIn("1001", works_map)
        self.assertNotIn("9999", works_map)

    def test_missing_script_or_scene19_unavailable_never_writes_empty_excel(self):
        folder = self.temp / "失败不建空表"
        start, end = util.resolve_range(days=7)

        # 1. 未装（或删掉）脚本
        with self.assertRaises(util.StructuredUserError) as ctx1:
            radar.search_videos(["广州小升初"], start, end, folder)
        self.assertFalse(ctx1.exception.payload["可用"])
        self.assertEqual(ctx1.exception.payload["状态码"], "script_missing")
        self.assertIn("备用方案", ctx1.exception.payload)
        self.assertFalse(folder.exists())

        # 2. 装了脚本但接口报错
        self.install_script()
        RADAR_STATE.scene19_err_code = 1001
        RADAR_STATE.scene19_err_msg = "搜索方式 19 已下线"
        with self.assertRaises(util.StructuredUserError) as ctx2:
            radar.search_videos(["广州小升初"], start, end, folder)
        self.assertFalse(ctx2.exception.payload["可用"])
        self.assertEqual(ctx2.exception.payload["状态码"], "scene19_unavailable")
        self.assertFalse(list(folder.glob("*.xlsx")) if folder.exists() else False)

    def test_valid_search_with_zero_in_date_range_explains_cleanly(self):
        self.install_script()
        RADAR_STATE.search_pages = {
            "冷门词": [[make_video_entry("2001", days_ago=120, forward=10, title="很早的视频")]]
        }
        folder = self.temp / "日期外"
        start, end = util.resolve_range(days=7)
        summary = radar.search_videos(["冷门词"], start, end, folder, pages=1)
        self.assertTrue(summary["可用"])
        self.assertEqual(summary["去重并筛选后总数"], 0)
        self.assertIn("空结果说明", summary)
        self.assertIn("共扫描 1 条", summary["空结果说明"])

    def test_missing_object_list_preserves_existing_and_page2_error_scrubbed(self):
        self.install_script()
        e1 = make_video_entry("2101", days_ago=1, forward=88, title="保留结果1")
        e2 = make_video_entry("2102", days_ago=2, forward=44, title="保留结果2")
        RADAR_STATE.search_pages = {"小升初": [[e1], [e2]]}
        folder = self.temp / "异常保护"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"):
            first = radar.search_videos(["小升初"], start, end, folder, pages=2)
        radar_file = folder / manifest_mod.RADAR_RESULT_NAME
        excel_file = Path(first["Excel"]["Excel"])
        before_json = radar_file.read_bytes()
        before_xlsx = excel_file.read_bytes()

        # 异常1：探活过了（wxc_shim=1），但第1页缺少 objectList -> 绝不判为空结果，也不覆盖已有文件
        RADAR_STATE.raw_search_responses = {
            ("小升初", 0): {"errCode": 0, "wxc_shim": 1, "wxc_scene": 19, "data": {"infoList": []}}
        }
        with self.assertRaises(util.StructuredUserError) as ctx:
            radar.search_videos(["小升初"], start, end, folder, pages=1)
        self.assertEqual(ctx.exception.payload["状态码"], "scene19_unavailable")
        self.assertIn("备用方案", ctx.exception.payload)
        self.assertEqual(radar_file.read_bytes(), before_json)
        self.assertEqual(excel_file.read_bytes(), before_xlsx)

        # 第 2 页出错前只拿到一条不同的作品，不能用不完整的结果覆盖保存好的两条。
        RADAR_STATE.search_pages = {"小升初": [[e2], [e1]]}
        leaked = (
            "下载失败 https://finder.video.qq.com/251/20302/stodownload?"
            'encfilekey=secret999&token=tok999&sign=sig999 {"decodeKey":"dec999","urlToken":"quoted999"}'
        )
        for payload in [
            {"errCode": 0, "wxc_shim": 1, "data": {"infoList": []}},
            {"errCode": 5002, "errMsg": leaked, "wxc_shim": 1, "data": {}},
        ]:
            with self.subTest(payload=payload):
                RADAR_STATE.raw_search_responses = {("小升初", 1): payload}
                with mock.patch.object(radar.time, "sleep"), self.assertRaises(util.StructuredUserError) as ctx:
                    radar.search_videos(["小升初"], start, end, folder, pages=2)
                self.assertIn("备用方案", ctx.exception.payload)
                self.assertIn("已保留", ctx.exception.payload["说明"])
                self.assertNotIn("quoted999", str(ctx.exception.payload))
                self.assertEqual(radar_file.read_bytes(), before_json)
                self.assertEqual(excel_file.read_bytes(), before_xlsx)

        RADAR_STATE.search_http_responses = {("小升初", 1): {"code": 7, "msg": leaked}}
        with mock.patch.object(radar.time, "sleep"), self.assertRaises(util.StructuredUserError) as ctx:
            radar.search_videos(["小升初"], start, end, folder, pages=2)
        self.assertIn("备用方案", ctx.exception.payload)
        self.assertNotIn("finder.video.qq.com", str(ctx.exception.payload))
        self.assertNotIn("quoted999", str(ctx.exception.payload))
        self.assertEqual(radar_file.read_bytes(), before_json)
        self.assertEqual(excel_file.read_bytes(), before_xlsx)
        RADAR_STATE.search_http_responses = {}

        # 新文件夹有可用的部分结果时，清楚标记不完整，并核查落盘正文。
        RADAR_STATE.raw_search_responses = {
            ("小升初", 1): {"errCode": 5002, "errMsg": leaked, "wxc_shim": 1, "data": {}}
        }
        fresh = self.temp / "报错脱敏"
        with mock.patch.object(radar.time, "sleep"):
            second = radar.search_videos(["小升初"], start, end, fresh, pages=2)
        self.assertTrue(second["可用"])
        self.assertTrue(second["结果不完整"])
        self.assertIn("备用方案", second)
        raw_text = (fresh / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8")
        secrets = ("finder.video.qq.com", "stodownload", "secret999", "tok999", "sig999", "dec999", "quoted999")
        for secret_piece in secrets:
            self.assertNotIn(secret_piece, raw_text)
        self.assertIn("[网址已隐藏]", raw_text)
        saved = json.loads(raw_text)
        self.assertTrue(saved["结果不完整"])
        self.assertEqual(saved["不完整原因"], second["不完整原因"])
        self.assertIn("第 2 页接口报错", saved["不完整原因"][0])
        if importlib.util.find_spec("openpyxl"):
            from openpyxl import load_workbook
            book = load_workbook(second["Excel"]["Excel"], read_only=True)
            notes_text = "\n".join(str(cell or "") for row in book["数据说明"].iter_rows(values_only=True) for cell in row)
            book.close()
            self.assertIn("结果不完整", notes_text)
            self.assertIn("第 2 页接口报错", notes_text)
            for secret_piece in secrets:
                self.assertNotIn(secret_piece, notes_text)

    def test_skill_mode_preserves_original_title_and_description_on_duplicate(self):
        self.install_script()
        first = make_video_entry("2001", days_ago=1, forward=50, title="数学高分模板")
        first["objectDesc"]["description"] = "第一词数学详细描述"
        second = make_video_entry("2001", days_ago=1, forward=50, title="英语提分路线")
        second["objectDesc"]["description"] = "第二词英语详细描述"
        RADAR_STATE.search_pages = {
            "数学": [[first]],
            "英语": [[second]],
        }
        folder = self.temp / "技能端不拼描述"
        start, end = util.resolve_range(days=30)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["数学", "英语"], start, end, folder, pages=1, no_excel=True)
        saved = json.loads((folder / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        work = saved["作品"]["2001"]
        self.assertEqual(work["命中关键词"], ["数学", "英语"])
        self.assertEqual(work["封面标题"], "数学高分模板")
        self.assertEqual(work["视频描述"], "第一词数学详细描述")
        self.assertNotIn(" / ", work["封面标题"])
        self.assertNotIn(" / ", work["视频描述"])


class AccountsAndFallbackTests(RadarBase):
    def test_search_accounts_writes_no_files_and_dedupes(self):
        RADAR_STATE.account_pages = {
            "ket": [
                [
                    {"contact": {"username": "v2_a@finder", "nickname": '<em class="highlight">KET</em>老师', "signature": "简介1"},
                     "highlightProfession": "教育博主"},
                    {"contact": {"username": "v2_b@finder", "nickname": "外贸", "signature": "简介2"},
                     "highlightProfession": ""},
                ],
                [
                    {"contact": {"username": "v2_a@finder", "nickname": "KET老师", "signature": "简介1"},
                     "highlightProfession": "教育博主"},
                ],
            ]
        }
        before = set(self.temp.iterdir())
        with mock.patch.object(radar.time, "sleep") as pause:
            res = radar.search_accounts("ket", pages=2)
        pause.assert_called_once_with(radar.MIN_PAUSE_SECONDS)
        after = set(self.temp.iterdir())
        self.assertEqual(before, after)
        self.assertEqual(res["翻页数"], 2)
        self.assertTrue(res["已翻完"])
        self.assertEqual(res["微信返回账号数"], 2)
        self.assertEqual(res["候选账号数"], 1)
        self.assertEqual(res["候选账号"][0]["昵称"], "KET老师")
        self.assertEqual(res["筛选说明"], "微信返回 2 个，昵称含关键词 1 个")

    def test_search_accounts_matches_only_contiguous_nickname(self):
        RADAR_STATE.account_pages = {
            "越秀升学": [[
                {"username": "yes", "nickname": "<em>越秀</em>升学示例讲师"},
                {"username": "bio", "nickname": "示例讲师", "signature": "长期讲越秀升学"},
                {"username": "auth", "nickname": "越秀区升学顾问", "highlightProfession": "越秀升学"},
            ]],
            "广州择校": [[{"username": "bio", "nickname": "示例讲师", "signature": "广州择校"}]],
        }
        found = radar.search_accounts("越秀升学")
        self.assertEqual(found["筛选说明"], "微信返回 3 个，昵称含关键词 1 个")
        self.assertEqual([item["昵称"] for item in found["候选账号"]], ["越秀升学示例讲师"])

        empty = radar.search_accounts("广州择校")
        self.assertEqual(empty["候选账号"], [])
        self.assertIn("微信返回 1 个，昵称含关键词 0 个", empty["筛选说明"])
        self.assertIn("换个关键词", empty["筛选说明"])

    def test_english_accounts_need_a_non_letter_before_the_match(self):
        included = ["魔力剑桥KET", "高途国际KETPET英语", "刺猬英语-KET.PET备考", "乌鲁木齐KET", "<em>kEt</em>老师"]
        excluded = ["YiwuMarket品牌出海", "Morketing", "RacketBrothers球拍兄弟", "小蛐蛐cricket", "ARKET官方", "JakeToys"]
        RADAR_STATE.account_pages = {"KET": [[
            {"username": str(index), "nickname": name} for index, name in enumerate(included + excluded)
        ]]}
        result = radar.search_accounts("KET")
        self.assertEqual(result["微信返回账号数"], 11)
        self.assertEqual([item["昵称"] for item in result["候选账号"]], included[:4] + ["kEt老师"])

    def test_search_by_accounts_fallback_builds_radar_excel(self):
        RADAR_STATE.account_feeds = {
            "v2_a@finder": [[make_video_entry("301", days_ago=1, forward=88, nickname="博主A", username="v2_a@finder")]],
            "v2_b@finder": [[make_video_entry("302", days_ago=2, forward=120, nickname="博主B", username="v2_b@finder")]],
        }
        folder = self.temp / "备用合并"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"), mock.patch.object(api_mod.time, "sleep"):
            res = radar.search_by_accounts(["v2_a@finder", "v2_b@finder"], start, end, folder)
        self.assertEqual(res["去重并筛选后总数"], 2)
        self.assertTrue(res["Excel"]["核对通过"])
        self.assertTrue(Path(res["Excel"]["Excel"]).name.startswith("选题雷达-博主A等2位博主-"))

    def test_fallback_with_no_matches_reports_latest_and_preserves_files(self):
        account = "v2_a@finder"
        latest = make_video_entry("301", days_ago=31, nickname="博主A", username=account)
        older = make_video_entry("302", days_ago=90, nickname="博主A", username=account)
        RADAR_STATE.account_feeds = {account: [[older, latest]]}
        start, end = util.resolve_range(days=7)
        fresh = self.temp / "无近期作品"
        result = radar.search_by_accounts([account], start, end, fresh)
        self.assertFalse(fresh.exists())
        self.assertIsNone(result["Excel"])
        self.assertEqual(result["去重并筛选后总数"], 0)
        day = util.from_timestamp(latest["createtime"]).date().isoformat()
        info = result["各关键词统计"][0]
        self.assertEqual((info["博主"], info["最早发布日期"], info["最晚发布日期"]), ("博主A", day, day))
        self.assertIn(day, result["空结果说明"])

        existing = self.temp / "已有结果"
        existing.mkdir()
        data_path = existing / manifest_mod.RADAR_RESULT_NAME
        table_path = existing / "旧表.xlsx"
        data_path.write_text('{"历史结果": true}', encoding="utf-8")
        table_path.write_bytes(b"original workbook")
        radar.search_by_accounts([account], start, end, existing)
        self.assertEqual(data_path.read_text(encoding="utf-8"), '{"历史结果": true}')
        self.assertEqual(table_path.read_bytes(), b"original workbook")
        self.assertEqual(set(existing.iterdir()), {data_path, table_path})


@unittest.skipUnless(importlib.util.find_spec("openpyxl"), "需要 openpyxl")
class RadarExcelTests(RadarBase):
    def test_reaction_columns_sort_and_missing_link_notes(self):
        from openpyxl import load_workbook

        self.install_script()
        entries = [
            make_video_entry("301", days_ago=1, nickname="羊城小蓝XSC", fav=1070, like=1128),
            make_video_entry("302", days_ago=1, nickname="羊城招辦", fav=362, like=164),
            make_video_entry("303", days_ago=1, nickname="排序对照", fav=1500, like=50),
        ]
        for entry in entries:
            entry["objectExtend"].pop("exportId")
        RADAR_STATE.search_pages = {"小升初": [entries]}
        folder = self.temp / "互动核对"
        start, end = util.resolve_range(days=7)
        result = radar.search_videos(["小升初"], start, end, folder, pages=1, sort_by="fav", top=2)
        book = load_workbook(result["Excel"]["Excel"], read_only=True)
        try:
            rows = list(book["按红心数"].iter_rows(min_row=2, values_only=True))
            self.assertEqual([(r[2], r[7], r[6]) for r in rows], [("羊城小蓝XSC", 1070, 1128), ("羊城招辦", 362, 164)])
            self.assertTrue(all(not r[13] for r in rows))
            notes = dict(book["数据说明"].values)
            self.assertEqual(notes["作品链接"], "关键词搜索结果不提供作品链接")
            self.assertIn("，按红心数取前 2 条", notes["展示条数"])
            self.assertNotIn("按按", notes["展示条数"])
        finally:
            book.close()
        liked = excel.build_radar_from_folder(folder, sort_by="like", top=2)
        self.assertEqual(liked["当前表作品ID"], ["303", "301"])

    def _seed_entries(self):
        e1 = make_video_entry("15058123456789012345", days_ago=3, forward=300, fav=50, like=10, comment=1, title="转发最高")
        e2 = make_video_entry("15058123456789012346", days_ago=1, forward=100, fav=80, like=500, comment=2, title="红心最高")
        e3 = make_video_entry("15058123456789012347", days_ago=2, forward=200, fav=900, like=50, comment=3, title="点赞最高")
        e4 = make_video_entry("15058123456789012348", days_ago=0, forward=0, fav=None, like=20, comment=600, title="=评论最高")
        return [e1, e2, e3, e4]

    def test_columns_4sheets_topn_and_20digit_id_and_foreign_excel(self):
        from openpyxl import Workbook, load_workbook

        self.install_script()
        RADAR_STATE.search_pages = {"广州小升初": [self._seed_entries()]}
        folder = self.temp / "多排序表格"
        start, end = util.resolve_range(days=7)

        # sort=fav + top=3 -> 应生成 4 张表，全部使用同一批红心前3名，雷达结果.json 保留全部4条
        with mock.patch.object(radar.time, "sleep"):
            summary = radar.search_videos(["广州小升初"], start, end, folder, pages=1, sort_by="fav", top=3)

        self.assertTrue(summary["Excel"]["核对通过"], summary["Excel"])
        xlsx_path = Path(summary["Excel"]["Excel"])
        book = load_workbook(xlsx_path, read_only=True)
        self.assertEqual(book.sheetnames, ["按红心数", "按转发量", "按发布日期", "数据说明"])

        fav_headers = [c for c in next(book["按红心数"].iter_rows(min_row=1, max_row=1, values_only=True))]
        self.assertEqual(
            fav_headers,
            ["红心排名", "发布日期", "博主", "封面标题", "视频描述", "转发量", "红心数", "点赞数", "评论数", "时长(秒)", "搜到它的关键词", "下载状态", "作品ID", "作品链接", "数据抓取时间"],
        )
        fwd_headers = [c for c in next(book["按转发量"].iter_rows(min_row=1, max_row=1, values_only=True))]
        self.assertEqual(fwd_headers[0], "转发排名")

        # 3 张排序表都必须是同一批 top 3 条（红心 500, 50, 20 -> IDs ...46, ...47, ...48；转发最高的 ...45 红心只有 10 被截掉）
        fav_ids = {r[12] for r in book["按红心数"].iter_rows(min_row=2, values_only=True)}
        fwd_ids = {r[12] for r in book["按转发量"].iter_rows(min_row=2, values_only=True)}
        date_ids = {r[12] for r in book["按发布日期"].iter_rows(min_row=2, values_only=True)}
        expected_top3 = {"15058123456789012346", "15058123456789012347", "15058123456789012348"}
        self.assertEqual(fav_ids, expected_top3)
        self.assertEqual(fwd_ids, expected_top3)
        self.assertEqual(date_ids, expected_top3)

        # 20 位作品ID 必须保持文本而非科学计数法；= 开头标题已转义
        rows_fav = list(book["按红心数"].iter_rows(min_row=2, values_only=True))
        self.assertEqual([r[6] for r in rows_fav], [500, 50, 20])
        self.assertIsInstance(rows_fav[0][12], str)
        self.assertEqual(rows_fav[2][3], "'=评论最高")
        book.close()

        # 非只读再查 cell.number_format
        rw_book = load_workbook(xlsx_path)
        self.assertEqual(rw_book["按红心数"].cell(2, 13).number_format, "@")
        rw_book.close()

        # 雷达结果.json 保留全部 4 条
        radar_json = json.loads((folder / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(len(radar_json["作品"]), 4)

        # 用户自己替换同名表和 -自动生成.xlsx 两份手工表后，两份都绝不覆盖，改存 -自动生成-2.xlsx，且重搜刷新它
        foreign = Workbook()
        foreign.active.title = "手工选题"
        foreign.save(xlsx_path)
        alt_name = f"{xlsx_path.stem}-自动生成.xlsx"
        alt_foreign_path = folder / alt_name
        foreign2 = Workbook()
        foreign2.active.title = "手工备用"
        foreign2.save(alt_foreign_path)
        before_main_bytes = xlsx_path.read_bytes()
        before_alt_bytes = alt_foreign_path.read_bytes()

        with mock.patch.object(radar.time, "sleep"):
            again = radar.search_videos(["广州小升初"], start, end, folder, pages=1, sort_by="forward", top=0)
        self.assertEqual(xlsx_path.read_bytes(), before_main_bytes)
        self.assertEqual(alt_foreign_path.read_bytes(), before_alt_bytes)
        alt2_path = Path(again["Excel"]["Excel"])
        self.assertEqual(alt2_path.name, f"{xlsx_path.stem}-自动生成-2.xlsx")
        self.assertEqual(load_workbook(alt2_path, read_only=True).sheetnames, ["按转发量", "按发布日期", "数据说明"])

        # 再重搜一次：应原地刷新 -自动生成-2.xlsx（不建 -3），两份手工表仍原封不动
        with mock.patch.object(radar.time, "sleep"):
            third = radar.search_videos(["广州小升初"], start, end, folder, pages=1, sort_by="forward", top=0)
        self.assertEqual(Path(third["Excel"]["Excel"]), alt2_path)
        self.assertEqual(xlsx_path.read_bytes(), before_main_bytes)
        self.assertEqual(alt_foreign_path.read_bytes(), before_alt_bytes)

        result_path = folder / manifest_mod.RADAR_RESULT_NAME
        radar_json = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(radar_json["Excel文件名"], alt2_path.name)
        # 旧版 JSON 只记原始文件名，手工备用表移走后也应找回旧生成表。
        radar_json["Excel文件名"] = xlsx_path.name
        util.atomic_write_json(result_path, radar_json)
        moved_handwritten = folder / "手工备用-移走.xlsx"
        alt_foreign_path.rename(moved_handwritten)
        refreshed = excel.build_radar_from_folder(folder, only_if_managed=True)
        self.assertEqual(Path(refreshed["Excel"]), alt2_path)
        self.assertEqual(json.loads(result_path.read_text(encoding="utf-8"))["Excel文件名"], alt2_path.name)
        with mock.patch.object(radar.time, "sleep"):
            after_research = radar.search_videos(["广州小升初"], start, end, folder, pages=1)
        self.assertEqual(Path(after_research["Excel"]["Excel"]), alt2_path)
        self.assertFalse(alt_foreign_path.exists())
        self.assertEqual(moved_handwritten.read_bytes(), before_alt_bytes)
        self.assertEqual(xlsx_path.read_bytes(), before_main_bytes)

    def test_reorder_excel_syncs_pick_for_plan_start_and_status(self):
        from openpyxl import load_workbook

        self.install_script()
        e101 = make_video_entry("101", days_ago=1, forward=300, like=10, title="转发最高101")
        e202 = make_video_entry("202", days_ago=2, forward=50, like=500, title="红心最高202")
        RADAR_STATE.search_pages = {"测试": [[e101, e202]]}
        RADAR_STATE.feed_profiles = {"101:nid_101": e101, "202:nid_202": e202}

        folder = self.temp / "重排对照"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"):
            first = radar.search_videos(["测试"], start, end, folder, pages=1, sort_by="forward", top=0)

        # 用 search excel --sort fav 重排后，表第 1 行是 202
        spec = importlib.util.spec_from_file_location("wxc_cli_reorder", COMMON_ROOT / "wxc.py")
        wxc_cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wxc_cli)
        reorder = wxc_cli.main(["search", "excel", "--folder", str(folder), "--sort", "fav", "--top", "1"])
        self.assertEqual(reorder["当前表作品ID"][0], "202")
        book = load_workbook(reorder["Excel"], read_only=True)
        first_row = next(book["按红心数"].iter_rows(min_row=2, max_row=2, values_only=True))
        self.assertEqual(first_row[12], "202")
        book.close()

        # 此时 --pick 1 无论预览还是开始下载都必须选中 202，而不是原排序的 101
        todo, _, plan_res = radar.download_plan(folder, pick="1")
        self.assertEqual([w[0]["作品ID"] for w in todo], ["202"])
        self.assertEqual(plan_res["挑中作品ID"], ["202"])
        self.assertEqual(plan_res["对照排序"], "按红心数")
        with self.assertRaisesRegex(util.UserError, "当前表共有 1 条视频"):
            radar.download_plan(folder, pick="2")

        started = wxc_cli.main(["search", "download-start", "--folder", str(folder), "--pick", "1", "--confirm"])
        self.assertEqual(started["挑中作品ID"], ["202"])
        download.wait(folder, timeout=2, interval=0)

        # status 刷新表格时必须保持当前“按红心数”排序（202 仍在第 1 行）
        st = wxc_cli.main(["status", "--folder", str(folder)])
        self.assertEqual(st["Excel"]["当前表作品ID"][0], "202")
        book2 = load_workbook(first["Excel"]["Excel"], read_only=True)
        self.assertEqual(book2.sheetnames[0], "按红心数")
        row2_after = next(book2["按红心数"].iter_rows(min_row=2, max_row=2, values_only=True))
        self.assertEqual(row2_after[12], "202")
        self.assertEqual(row2_after[11], "已完成")
        book2.close()

    def test_pick_rejects_stale_sheet_and_failed_save_keeps_previous_results(self):
        self.install_script()
        a, b = self._seed_entries()[:2]
        a_id, b_id = str(a["id"]), str(b["id"])
        RADAR_STATE.search_pages = {"序号": [[a, b]]}
        RADAR_STATE.feed_profiles = {f"{a_id}:nid_{a_id}": a}
        folder = self.temp / "旧表"
        start, end = util.resolve_range(days=7)
        result = radar.search_videos(["序号"], start, end, folder, pages=1, sort_by="fav", top=1)
        table = Path(result["Excel"]["Excel"])
        result_path = folder / manifest_mod.RADAR_RESULT_NAME
        self.assertEqual(result["Excel"]["当前表作品ID"], [b_id])
        old_bytes = table.read_bytes()
        summary = radar.search_videos(["序号"], start, end, folder, pages=1, sort_by="forward", top=1, no_excel=True)
        self.assertIn("--ids", summary["挑选说明"])
        self.assertEqual(table.read_bytes(), old_bytes)
        with self.assertRaisesRegex(util.UserError, "序号对不上"):
            radar.download_plan(folder, pick="1")
        _, _, selected = radar.download_plan(folder, ids=a_id)
        self.assertEqual(selected["挑中作品ID"], [a_id])

        refreshed = excel.build_radar_from_folder(folder, only_if_managed=True)
        self.assertEqual(refreshed["当前表作品ID"], [a_id])
        _, _, selected = radar.download_plan(folder, pick="1")
        self.assertEqual(selected["挑中作品ID"], [a_id])
        before_json = result_path.read_bytes()
        before_table = table.read_bytes()
        with mock.patch.object(excel, "verify_radar", return_value={"核对通过": False, "问题": ["模拟出表失败"]}):
            with self.assertRaisesRegex(util.UserError, "模拟出表失败"):
                radar.search_videos(["序号"], start, end, folder, pages=1, sort_by="fav", top=1)
        self.assertEqual(result_path.read_bytes(), before_json)
        self.assertEqual(table.read_bytes(), before_table)

        # 如果新表已写成，但保存 JSON 时中断，按序号下载仍应拒绝旧对照。
        with mock.patch.object(excel, "atomic_write_json", side_effect=OSError("模拟 JSON 写入失败")):
            with self.assertRaises(OSError):
                excel.build_radar_from_folder(folder, sort_by="fav", top=1)
        self.assertEqual(result_path.read_bytes(), before_json)
        with self.assertRaisesRegex(util.UserError, "序号对不上"):
            radar.download_plan(folder, pick="1")


class SensitiveAndDownloadAndTranscribeTests(RadarBase):
    def test_no_sensitive_fields_persisted_and_same_day_research_preserves_state(self):
        self.install_script()
        e1 = make_video_entry("5001", days_ago=1, forward=50, title="政策解读", nickname="悦姐", username="v2_yue@finder")
        e2 = make_video_entry("5002", days_ago=2, forward=30, title="二线梯队", nickname="示例讲师", username="v2_demo@finder")
        RADAR_STATE.search_pages = {"广州小升初": [[e1, e2]]}
        RADAR_STATE.feed_profiles = {"5001:nid_5001": e1, "5002:nid_5002": e2}

        folder = self.temp / "选题雷达-广州小升初-20261125"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["广州小升初"], start, end, folder, pages=1)

        # 1. 挑第 1 条预览 & 下载 & 验收 & 转文字 & 写成品稿
        _, _, plan_res = radar.download_plan(folder, pick="1", quality="standard")
        self.assertEqual(plan_res["要下载"], 1)
        self.assertFalse(Manifest.exists(folder))  # 预览不建清单

        started = radar.download_start(folder, pick="1", quality="standard")
        self.assertEqual(started["新建任务数"], 1)
        self.assertIn("已新建 1 个下载任务", started["说明"])
        download.wait(folder, timeout=2, interval=0)
        t_res = transcribe.run(folder)
        self.assertEqual(t_res["本次完成"], 1)
        pending = transcribe.pending_drafts(folder)["明细"][0]
        Path(pending["普通话稿保存到"]).write_text("整理后的普通话稿。", encoding="utf-8")
        st_before = report.status(folder)
        self.assertTrue(st_before["汇报"][0].startswith("选题雷达："))
        self.assertEqual(st_before["已下载"], 1)
        self.assertEqual(st_before["文稿"].get("已完成"), 1)

        # 2. 检查 雷达结果.json 和 素材清单.json 中不能有任何敏感下载字段
        radar_obj = json.loads((folder / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        manifest_obj = json.loads((folder / manifest_mod.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(_find_forbidden_keys(radar_obj, radar.SENSITIVE_KEYS), [])
        self.assertEqual(_find_forbidden_keys(manifest_obj, radar.SENSITIVE_KEYS), [])

        # 记录已有视频和文稿路径与内容
        manifest = Manifest.load(folder)
        mp4_path = manifest.abs(manifest.works["5001"]["下载"]["MP4"])
        raw_txt = manifest.abs(manifest.works["5001"]["转写"]["原始识别稿"])
        draft_txt = manifest.abs(manifest.works["5001"]["转写"]["普通话稿"])
        mp4_before = mp4_path.read_text(encoding="utf-8")
        draft_before = draft_txt.read_text(encoding="utf-8")
        manifest_before = json.loads((folder / manifest_mod.MANIFEST_NAME).read_text(encoding="utf-8"))

        # 3. 同一天同一关键词再搜一次（模拟转发量涨到 99）：
        #    只刷新 雷达结果.json 和 Excel，已下载视频/文稿/清单状态完全不动！
        e1_updated = make_video_entry("5001", days_ago=1, forward=99, title="政策解读", nickname="悦姐", username="v2_yue@finder")
        RADAR_STATE.search_pages = {"广州小升初": [[e1_updated, e2]]}
        with mock.patch.object(radar.time, "sleep"):
            again = radar.search_videos(["广州小升初"], start, end, folder, pages=1)

        self.assertEqual(mp4_path.read_text(encoding="utf-8"), mp4_before)
        self.assertTrue(raw_txt.is_file())
        self.assertEqual(draft_txt.read_text(encoding="utf-8"), draft_before)
        self.assertEqual(json.loads((folder / manifest_mod.MANIFEST_NAME).read_text(encoding="utf-8")), manifest_before)

        radar_obj_after = json.loads((folder / manifest_mod.RADAR_RESULT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(radar_obj_after["作品"]["5001"]["数据"]["转发"], 99)
        if importlib.util.find_spec("openpyxl"):
            from openpyxl import load_workbook
            book = load_workbook(again["Excel"]["Excel"], read_only=True)
            row1 = next(book["按转发量"].iter_rows(min_row=2, max_row=2, values_only=True))
            self.assertEqual(row1[5], 99)
            self.assertEqual(row1[11], "已完成")
            book.close()

    def test_fetch_entry_order_and_fallback_and_retry(self):
        self.install_script()
        e1 = make_video_entry("6001", days_ago=1, forward=20, nickname="博主甲", username="v2_jia@finder")
        RADAR_STATE.search_pages = {"测试": [[e1]]}
        # feed_profile 为空，自动兜底到 account_feeds
        RADAR_STATE.account_feeds = {"v2_jia@finder": [[e1]]}
        folder = self.temp / "兜底拉取"
        start, end = util.resolve_range(days=3)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["测试"], start, end, folder, pages=1)

        todo, _, summary = radar.download_plan(folder, pick="1")
        self.assertEqual(len(todo), 1)
        self.assertEqual(summary["明细"][0]["获取方式"], "account_feeds")
        self.assertGreaterEqual(len(RADAR_STATE.profile_requests), 1)

        # 交换顺序为 account_feeds 优先 -> 不再先请求 feed_profile
        RADAR_STATE.profile_requests.clear()
        todo2, _, summary2 = radar.download_plan(folder, pick="1", order=("account_feeds", "feed_profile"))
        self.assertEqual(summary2["明细"][0]["获取方式"], "account_feeds")
        self.assertEqual(RADAR_STATE.profile_requests, [])

        # 重试失败的视频：下进 重试-时间 子文件夹，不覆盖旧文件
        radar.download_start(folder, pick="1", order=("account_feeds", "feed_profile"))
        download.wait(folder, timeout=2, interval=0)
        m = Manifest.load(folder)
        old_mp4 = m.abs(m.works["6001"]["下载"]["MP4"])
        old_mp4.write_text("BROKEN", encoding="utf-8")
        with manifest_mod.editing(folder) as mm:
            mm.works["6001"]["下载"]["状态"] = "验收失败"
        RADAR_STATE.created_payloads.clear()
        radar.download_retry(folder, order=("account_feeds", "feed_profile"))
        self.assertIn("重试-", RADAR_STATE.created_payloads[0]["objects"][0]["download_dir"])
        self.assertEqual(RADAR_STATE.created_payloads[0]["objects"][0]["config"]["existing_action"], "duplicate")
        self.assertTrue(old_mp4.is_file())

    def test_download_start_can_ask_for_a_fresh_task(self):
        self.install_script()
        e1 = make_video_entry("5101", days_ago=1, forward=90, title="一线梯队", nickname="示例讲师", username="v2_demo@finder")
        RADAR_STATE.search_pages = {"广州小升初": [[e1]]}
        RADAR_STATE.feed_profiles = {"5101:nid_5101": e1}
        folder = self.temp / "选题雷达-广州小升初-重复-20261130"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["广州小升初"], start, end, folder, pages=1)
        RADAR_STATE.created_payloads.clear()
        radar.download_start(folder, pick="1", quality="standard", existing_action="duplicate")
        self.assertEqual(RADAR_STATE.created_payloads[0]["objects"][0]["config"]["existing_action"], "duplicate")
    def test_transcription_skill_without_radar_module_and_account_isolation(self):
        self.install_script()
        e1 = make_video_entry("7001", days_ago=1, forward=40, title="测试转文字")
        RADAR_STATE.search_pages = {"测试": [[e1]]}
        RADAR_STATE.feed_profiles = {"7001:nid_7001": e1}
        folder = self.temp / "雷达转文字兼容"
        start, end = util.resolve_range(days=3)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["测试"], start, end, folder, pages=1)
        radar.download_start(folder, pick="1")
        download.wait(folder, timeout=2, interval=0)

        # 模拟「视频转文字」技能包：里面没有 wxc.radar 模块，执行 transcribe run 和 status 必须正常并刷新雷达表
        spec = importlib.util.spec_from_file_location("wxc_cli_script", COMMON_ROOT / "wxc.py")
        wxc_cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wxc_cli)
        with mock.patch.dict(sys.modules, {"wxc.radar": None}):
            res = wxc_cli.main(["transcribe", "run", "--input", str(folder)])
            self.assertEqual(res["本次完成"], 1)
            st = wxc_cli.main(["status", "--folder", str(folder)])
            self.assertEqual(st["已下载"], 1)
            if importlib.util.find_spec("openpyxl"):
                self.assertTrue(st["Excel"]["核对通过"])

        # 雷达文件夹不能绑定单博主
        with manifest_mod.editing(folder) as m:
            with self.assertRaises(util.UserError):
                m.bind_account("v2_other@finder", "其他博主")

        # 单博主文件夹仍不能混放两个账号，也不能放雷达结果
        single = self.temp / "单博主"
        with manifest_mod.editing(single, create=True) as m:
            m.bind_account("v2_one@finder", "一号")
        with manifest_mod.editing(single) as m:
            with self.assertRaises(util.UserError):
                m.bind_account("v2_two@finder", "二号")
            with self.assertRaises(util.UserError):
                m.bind_radar(["关键词"])
        with self.assertRaises(util.UserError):
            radar.search_videos(["测试"], start, end, single, pages=1)

    def test_fetch_entry_rejects_mismatched_work_id(self):
        self.install_script()
        e101 = make_video_entry("101", days_ago=1, forward=60, title="作品101", nickname="博主101", username="v2_101@finder")
        e202 = make_video_entry("202", days_ago=1, forward=10, title="作品202", nickname="博主202", username="v2_202@finder")
        RADAR_STATE.search_pages = {"核对ID": [[e101]]}
        # feed_profile 两个入口都错返回可下载的 202；只有 account_feeds 里有真正的 101
        RADAR_STATE.feed_profiles = {"101:nid_101": e202, "export/101": e202}
        RADAR_STATE.account_feeds = {"v2_101@finder": [[e202, e101]]}

        folder = self.temp / "作品ID核对"
        start, end = util.resolve_range(days=3)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["核对ID"], start, end, folder, pages=1)

        todo, _, summary = radar.download_plan(folder, pick="1")
        self.assertEqual(todo[0][1]["id"], "101")
        self.assertEqual(summary["明细"][0]["获取方式"], "account_feeds")

        # 如果连 account_feeds 也只有错的 202，必须拒绝并报错
        RADAR_STATE.account_feeds = {"v2_101@finder": [[e202]]}
        with self.assertRaises(util.UserError):
            radar.download_plan(folder, pick="1")

    def test_status_before_download_and_packaged_transcribe_zip_chain(self):
        import zipfile

        self.install_script()
        e1 = make_video_entry("8001", days_ago=1, forward=80, title="雷达转写甲", nickname="甲博主", username="v2_jia@finder")
        e2 = make_video_entry("8002", days_ago=2, forward=40, title="雷达转写乙", nickname="乙博主", username="v2_yi@finder")
        RADAR_STATE.search_pages = {"包链路": [[e1, e2]]}
        RADAR_STATE.feed_profiles = {"8001:nid_8001": e1, "8002:nid_8002": e2}

        folder = self.temp / "团队包串联"
        start, end = util.resolve_range(days=7)
        with mock.patch.object(radar.time, "sleep"):
            radar.search_videos(["包链路"], start, end, folder, pages=1)

        # 下载前查 status 应提示“已搜到，尚未挑选下载”，不报缺清单错
        st_empty = report.status(folder)
        self.assertEqual(st_empty["状态"], "已搜到，尚未挑选下载")
        self.assertEqual(st_empty["作品数"], 2)
        self.assertTrue(st_empty["没有遗留问题"])

        # 下载 2 位博主作品后，用当前源码在临时目录现打一份「视频转文字」团队包 ZIP 依次跑 run -> pending -> 写稿 -> status
        radar.download_start(folder, pick="1,2")
        download.wait(folder, timeout=2, interval=0)

        import zipfile
        import build as build_mod

        pkg_dist = self.temp / "pkg_dist"
        pkg_team = self.temp / "pkg_team"
        with mock.patch.object(build_mod, "DIST", pkg_dist), mock.patch.object(build_mod, "TEAM", pkg_team):
            build_mod.build()
        team_zip = pkg_team / "视频转文字、粤语普通话稿.zip"
        self.assertTrue(team_zip.is_file())
        pkg_dir = self.temp / "unzipped_transcribe"
        with zipfile.ZipFile(team_zip) as zf:
            zf.extractall(pkg_dir)
        pkg_wxc = pkg_dir / "wechat-channels-transcription" / "scripts" / "wxc.py"
        env = dict(
            os.environ,
            WX_CHANNELS_RUNTIME=str(self.runtime),
            WX_CHANNELS_API_BASE=RADAR_BASE,
            WXC_SENSEVOICE_DIR=str(self.temp / "no_sv"),
            FFPROBE=str(self.ffprobe),
            FFMPEG=str(self.ffmpeg),
            WHISPER_CLI=str(self.whisper),
            WHISPER_MODEL=str(self.model),
        )

        def run_pkg(*args):
            proc = subprocess.run([sys.executable, str(pkg_wxc), *args], env=env, text=True, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            return json.loads(proc.stdout)

        r_run = run_pkg("transcribe", "run", "--input", str(folder))
        self.assertEqual(r_run["本次完成"], 2)
        r_pending = run_pkg("transcribe", "pending", "--input", str(folder))
        self.assertEqual(r_pending["已识别视频"], 2)
        for item in r_pending["明细"]:
            Path(item["普通话稿保存到"]).write_text("成品口播稿", encoding="utf-8")
        r_status = run_pkg("status", "--folder", str(folder))
        self.assertEqual(r_status["已下载"], 2)
        self.assertEqual(r_status["文稿"].get("已完成"), 2)
        if importlib.util.find_spec("openpyxl"):
            self.assertTrue(r_status["Excel"]["核对通过"])


class CliLimitsAndFlagsTests(RadarBase):
    def _run_cli(self, *cli_args):
        return subprocess.run(
            [sys.executable, str(COMMON_ROOT / "wxc.py"), *cli_args],
            env=dict(os.environ, WX_CHANNELS_RUNTIME=str(self.runtime), WX_CHANNELS_API_BASE=RADAR_BASE),
            text=True,
            capture_output=True,
            timeout=20,
        )

    def test_cli_upgrades_managed_v1_script_and_prompts_restart(self):
        target = self.runtime / "global.js"
        target.write_text(
            '// WXC_MANAGED_GLOBAL_SCRIPT v1\nvar SCRIPT_VERSION = "1";\n',
            encoding="utf-8",
        )
        result = self._run_cli("env", "install-script")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        installed = target.read_text(encoding="utf-8")
        self.assertTrue(installed.startswith("// WXC_MANAGED_GLOBAL_SCRIPT v2\n"))
        self.assertEqual(installed, service.bundled_global_script().read_text(encoding="utf-8"))
        report = json.loads(result.stdout)
        self.assertTrue(report["安装"])
        self.assertTrue(report["更新"])
        self.assertTrue(report["需要重启微信"])
        self.assertIn("完全退出微信再重开", report["说明"])
        self.assertIn("Command+Q", report["说明"])
        self.assertIn("Dock 上微信图标下面的小圆点消失", report["说明"])

    def test_cli_page_cap_removed_flags_and_missing_date(self):
        self.install_script()
        folder = str(self.temp / "cli")

        # 合计超过 20 页必须报错（4 词 * 6 页 = 24）
        r1 = self._run_cli("search", "videos", "--keyword", "词1", "--keyword", "词2",
                           "--keyword", "词3", "--keyword", "词4", "--days", "7", "--pages", "6", "--folder", folder)
        self.assertNotEqual(r1.returncode, 0)
        self.assertIn("20 页", r1.stdout)

        # 不传日期绝不默认全部
        r2 = self._run_cli("search", "videos", "--keyword", "词1", "--folder", folder)
        self.assertNotEqual(r2.returncode, 0)

        # 拒绝 --from / --to / --pause
        for bad_flag in [("--from", "2026-11-01"), ("--to", "2026-11-10"), ("--pause", "0")]:
            res = self._run_cli("search", "videos", "--keyword", "词1", "--days", "7", bad_flag[0], bad_flag[1], "--folder", folder)
            self.assertNotEqual(res.returncode, 0, f"应当拒绝参数 {bad_flag[0]}")

        # 拒绝 search accounts --folder
        r3 = self._run_cli("search", "accounts", "--keyword", "KET", "--folder", folder)
        self.assertNotEqual(r3.returncode, 0)

        # env install-script 通过 CLI 正常工作
        r4 = self._run_cli("env", "install-script")
        self.assertEqual(r4.returncode, 0, r4.stderr + r4.stdout)


class BuildPackagingTests(unittest.TestCase):
    def test_build_five_packages_and_isolation(self):
        import zipfile
        import build as build_mod

        with tempfile.TemporaryDirectory(prefix="wxc-build-test-") as tmp:
            tmp_path = Path(tmp)
            dist = tmp_path / "dist"
            team = tmp_path / "team"
            with mock.patch.object(build_mod, "DIST", dist), mock.patch.object(build_mod, "TEAM", team):
                build_mod.build()

            expected_zips = {
                "视频号主页批量下载.zip",
                "视频号真实数据抓取.zip",
                "视频转文字、粤语普通话稿.zip",
                "视频号素材一条龙.zip",
                "视频号关键词选题雷达.zip",
            }
            self.assertEqual({p.name for p in team.glob("*.zip")}, expected_zips)

            # 雷达包必须带 global.js 与 radar.py，且不含转写代码
            with zipfile.ZipFile(team / "视频号关键词选题雷达.zip") as zf:
                names = set(zf.namelist())
                self.assertIn("wechat-channels-topic-radar/SKILL.md", names)
                self.assertIn("wechat-channels-topic-radar/scripts/wxc/radar.py", names)
                self.assertIn("wechat-channels-topic-radar/scripts/wxc/inject/global.js", names)
                self.assertFalse(any("transcribe.py" in n for n in names))

            # 转写包不能带联网、下载器、雷达和全局脚本
            with zipfile.ZipFile(team / "视频转文字、粤语普通话稿.zip") as zf:
                names = set(zf.namelist())
                for forbidden in ("api.py", "service.py", "network.py", "radar.py", "global.js"):
                    self.assertFalse(any(forbidden in n for n in names), f"转写包不应含 {forbidden}")

            # 全部包都不含敏感和无关文件
            for zpath in team.glob("*.zip"):
                with zipfile.ZipFile(zpath) as zf:
                    for name in zf.namelist():
                        self.assertFalse(build_mod.FORBIDDEN.search(name), f"{zpath.name} 包含禁止文件 {name}")
                        self.assertNotIn("缓存", name)


if __name__ == "__main__":
    unittest.main()
