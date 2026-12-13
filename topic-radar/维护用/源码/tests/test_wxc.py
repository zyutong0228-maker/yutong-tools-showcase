"""自动测试：模拟下载器接口和假的 ffmpeg / whisper-cli，不需要微信、不改上网设置。

运行：python3 -m unittest discover -s skills-src/tests -v
"""

import hashlib
import importlib.util
import json
import os
import shutil
import zipfile
import socket
import stat
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "common"
sys.path.insert(0, str(ROOT))

TEMP_HOME = tempfile.mkdtemp(prefix="wxc-test-home-")
os.environ["WX_CHANNELS_RUNTIME"] = str(Path(TEMP_HOME) / "runtime")
os.environ["WXC_SENSEVOICE_DIR"] = str(Path(TEMP_HOME) / "没有SenseVoice")  # 测试用假的 whisper，不用真实模型
_FAKE_FFPROBE = Path(TEMP_HOME) / "ffprobe"
_FAKE_FFPROBE.write_text(f"#!{sys.executable}\n" + r'''
import json, sys
path = sys.argv[-1]
text = open(path, encoding="utf-8", errors="replace").read()
if text.startswith("BROKEN"):
    sys.stderr.write("Invalid data\n"); sys.exit(1)
print(json.dumps({"format": {"duration": "30.0"}, "streams": [
    {"codec_type": "video", "width": 720, "height": 1280}, {"codec_type": "audio"}]}))
''', encoding="utf-8")
_FAKE_FFPROBE.chmod(0o755)
os.environ["FFPROBE"] = str(_FAKE_FFPROBE)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


PORT = free_port()
os.environ["WX_CHANNELS_API_BASE"] = f"http://127.0.0.1:{PORT}"

from wxc import download, excel, language, manifest as manifest_mod, organize, report, transcribe, util, works  # noqa: E402
from wxc.api import Api  # noqa: E402
from wxc.manifest import Manifest  # noqa: E402

TZ = util.CHINA_TZ
USER = "v2_test@finder"


def stamp(days_ago, hour=12):
    moment = datetime.now(TZ).replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return int(moment.timestamp())


def feed(work_id, days_ago, forward, title, seconds=30):
    return {
        "id": str(work_id),
        "createtime": stamp(days_ago),
        "forwardCount": forward,
        "likeCount": forward + 1,
        "commentCount": 2,
        "favCount": 3,
        "contact": {"nickname": "测试博主", "username": USER},
        "objectDesc": {
            "description": f"{title}。#话题 #测试",
            "shortTitle": [{"shortTitle": title}],
            "mediaType": 4,
            "media": [{
                "videoPlayLen": seconds, "width": 1080, "height": 1920, "fileSize": 9000000,
                "url": "https://example.invalid/signed?token=secret", "decodeKey": "123",
                "spec": [
                    {"fileFormat": "xWT111", "width": 720, "height": 1280, "levelOrder": 100, "videoBitrate": 1000, "audioBitrate": 128},
                    {"fileFormat": "xWT113", "width": 576, "height": 1024, "levelOrder": 300, "videoBitrate": 500, "audioBitrate": 96},
                ],
            }],
        },
        "objectExtend": {"exportId": f"export/{work_id}"},
    }


class MockState:
    def __init__(self):
        self.pages = []
        self.tasks = {}
        self.next_id = 1
        self.feed_requests = 0
        self.created_payloads = []
        self.fail_create_ids = set()
        self.stuck_marker = False


STATE = MockState()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/api/channels/status":
            return self._send({"code": 0, "data": {"available": True}})
        if url.path == "/api/channels/contact/search":
            return self._send({"code": 0, "data": {"errCode": 0, "data": {"infoList": [
                {"contact": {"username": USER, "nickname": "测试博主", "signature": "讲升学"}, "highlightProfession": "某某公司"},
                {"contact": {"username": "v2_other@finder", "nickname": "测试博主2", "signature": ""}, "highlightProfession": ""},
            ]}}})
        if url.path == "/api/channels/contact/feed/list":
            STATE.feed_requests += 1
            index = int(query.get("next_marker") or 0)
            page = STATE.pages[index] if index < len(STATE.pages) else []
            more = index + 1 < len(STATE.pages)
            next_marker = ("1" if STATE.stuck_marker else str(index + 1)) if more else ""
            return self._send({"code": 0, "data": {"data": {"object": page, "continueFlag": 1 if more else 0, "lastBuffer": next_marker}}})
        if url.path == "/api/v1/download_task/list":
            if query.get("task_id"):
                return self._send({"code": 0, "data": STATE.tasks.get(int(query["task_id"]), {})})
            items = list(STATE.tasks.values())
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
            STATE.created_payloads.append(payload)
            results = []
            for obj in payload["objects"]:
                work_id = str(obj["content"]["id"])
                if work_id in STATE.fail_create_ids:
                    results.append({"code": 500, "msg": "模拟创建失败", "data": {}})
                    continue
                task_id = STATE.next_id
                STATE.next_id += 1
                name = obj["content"]["objectDesc"]["description"][:20]
                STATE.tasks[task_id] = {
                    "id": task_id, "status": 0, "name": name, "unique_id": f"wxchannels:{work_id}:{obj['config'].get('spec', '')}",
                    "config_json": json.dumps({"download_dir": obj["download_dir"]}), "files": [],
                    "_dir": obj["download_dir"], "_seconds": obj["content"]["objectDesc"]["media"][0]["videoPlayLen"],
                }
                results.append({"code": 0, "msg": "成功", "data": {"id": task_id}})
            return self._send({"code": 0, "data": {"tasks": results, "ids": [r["data"].get("id") for r in results if r["code"] == 0]}})
        if url.path == "/api/v1/download_task/start":
            results = []
            for task_id in payload["task_ids"]:
                task = STATE.tasks[task_id]
                path = Path(task["_dir"]) / f"{task['name']}_xWT111.mp4"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("TEXT:你好世界，这是测试。", encoding="utf-8")
                task["status"] = 5
                task["files"] = [{"kind": "video", "file_path": str(path)}]
                results.append({"task_id": task_id, "success": True})
            return self._send({"code": 0, "data": {"results": results}})
        if url.path == "/api/v1/download_task/start_all":
            paused = [t for t in STATE.tasks.values() if t["status"] in (0, 1, 3, 6)]
            for task in paused:
                path = Path(task["_dir"]) / f"{task['name']}_xWT111.mp4"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("TEXT:续传完成", encoding="utf-8")
                task["status"] = 5
                task["files"] = [{"kind": "video", "file_path": str(path)}]
            return self._send({"code": 0, "data": {"started": len(paused), "total": len(paused)}})
        self._send({"code": 404, "msg": "not found"})


SERVER = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
threading.Thread(target=SERVER.serve_forever, daemon=True).start()


def write_exe(path, body):
    path.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


FAKE_FFMPEG = r'''
import sys
args = sys.argv[1:]
src = args[args.index("-i") + 1]
dst = args[-1]
text = open(src, encoding="utf-8").read()
if text.startswith("BROKEN"):
    sys.stderr.write("Invalid data found when processing input\n")
    sys.exit(1)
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
lang = args[args.index("-l") + 1]
data = open(audio, "rb").read()[44:].split(b"\0", 1)[0].decode("utf-8")
text = data[5:] if data.startswith("TEXT:") else data
if text.startswith("FAIL"):
    sys.stderr.write("whisper failed\n")
    sys.exit(3)
if text.startswith("EMPTY"):
    text = ""
open(base + ".txt", "w", encoding="utf-8").write(text + "\n")
open(base + ".srt", "w", encoding="utf-8").write("1\n00:00:00,000 --> 00:00:02,000\n" + text + "\n")
code = "yue" if lang == "yue" else "zh"
sys.stderr.write(f"whisper_full: auto-detected language: {code} (p = 0.91)\n")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="wxc-test-"))
        STATE.__init__()
        bin_dir = self.temp / "bin"
        bin_dir.mkdir()
        os.environ["FFMPEG"] = str(write_exe(bin_dir / "ffmpeg", FAKE_FFMPEG))
        os.environ["WHISPER_CLI"] = str(write_exe(bin_dir / "whisper-cli", FAKE_WHISPER))
        model = bin_dir / "ggml-large-v3-turbo-q5_0.bin"
        model.write_bytes(b"model")
        os.environ["WHISPER_MODEL"] = str(model)

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)


class DateTests(unittest.TestCase):
    def test_no_range_is_refused(self):
        with self.assertRaises(util.UserError):
            util.resolve_range()

    def test_days_includes_today(self):
        start, end = util.resolve_range(days=3)
        self.assertEqual(end, util.today())
        self.assertEqual((end - start).days, 2)

    def test_single_day_and_cross_year(self):
        start, end = util.resolve_range(start="2025-12-31", end="2026-01-01")
        self.assertEqual((start.year, end.year), (2025, 2026))
        start, end = util.resolve_range(start="2026-11-09", end="2026-11-09")
        self.assertEqual(start, end)

    def test_reversed_range_refused(self):
        with self.assertRaises(util.UserError):
            util.resolve_range(start="2026-11-10", end="2026-11-01")

    def test_all_cannot_mix(self):
        with self.assertRaises(util.UserError):
            util.resolve_range(days=3, all_works=True)


class FeedTests(Base):
    def test_pinned_old_work_does_not_stop_paging(self):
        # 第 1 页：置顶的 400 天前旧作品 + 新作品；第 2 页还有范围内作品
        STATE.pages = [
            [feed(900, 400, 1, "置顶旧作"), feed(1, 0, 5, "今天"), feed(2, 1, 6, "昨天")],
            [feed(3, 2, 7, "前天"), feed(4, 3, 8, "三天前")],
            [feed(5, 10, 9, "十天前")],
        ]
        start, end = util.resolve_range(days=4)
        rows, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertEqual({r["id"] for r in rows}, {"1", "2", "3", "4"})
        self.assertTrue(info["已翻完"])
        # 置顶的旧作品默认不算，但要列出来让 AI 问用户
        self.assertEqual([p["作品ID"] for p in info["置顶作品"]], ["900"])
        self.assertFalse(info["置顶已算进来"])
        self.assertIn("要问用户", info)
        # 用户说算进来
        STATE.feed_requests = 0
        rows, info = Api().fetch_feeds(USER, start, end, pause=0, include_pinned=True)
        self.assertEqual({r["id"] for r in rows}, {"900", "1", "2", "3", "4"})
        self.assertTrue(info["置顶已算进来"])

    def test_pinned_only_first_page_is_not_mistaken_for_end(self):
        # 第 1 页只有两条置顶旧作品，后面才是新作品
        STATE.pages = [
            [feed(901, 300, 1, "置顶甲"), feed(902, 200, 1, "置顶乙"), feed(1, 0, 5, "今天")],
            [feed(2, 1, 6, "昨天")],
        ]
        start, end = util.resolve_range(days=2)
        rows, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertEqual([r["id"] for r in rows], ["1", "2"])
        self.assertEqual({p["作品ID"] for p in info["置顶作品"]}, {"901", "902"})

    def test_no_pinned_no_question(self):
        STATE.pages = [[feed(1, 0, 5, "今天"), feed(2, 1, 6, "昨天")]]
        start, end = util.resolve_range(days=2)
        _, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertNotIn("置顶作品", info)

    def test_stops_after_two_older_pages(self):
        STATE.pages = [[feed(1, 0, 1, "a")], [feed(2, 30, 1, "b")], [feed(3, 31, 1, "c")], [feed(4, 32, 1, "d")], [feed(5, 33, 1, "e")]]
        start, end = util.resolve_range(days=2)
        rows, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertEqual([r["id"] for r in rows], ["1"])
        self.assertEqual(STATE.feed_requests, 3)

    def test_max_pages_is_reported(self):
        STATE.pages = [[feed(i, 0, 1, f"t{i}")] for i in range(1, 6)]
        start, end = util.resolve_range(days=1)
        rows, info = Api().fetch_feeds(USER, start, end, max_pages=2, pause=0)
        self.assertFalse(info["已翻完"])
        self.assertIn("提醒", info)


class DownloadTests(Base):
    def test_plan_run_wait_and_skip(self):
        STATE.pages = [[feed(1, 0, 10, "同名标题"), feed(2, 0, 30, "同名标题"), feed(3, 5, 99, "范围外")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=2)
        todo, _, summary = download.plan(folder, USER, start, end, "standard")
        self.assertEqual(summary["要下载"], 2)
        self.assertEqual(STATE.tasks, {})  # 预览不建任务
        result = download.run(folder, USER, start, end, "standard")
        self.assertEqual(result["新建任务数"], 2)
        # 每条作品单独的文件夹，同名标题不冲突
        dirs = {Path(o["download_dir"]).name for o in STATE.created_payloads[0]["objects"]}
        self.assertEqual(len(dirs), 2)
        self.assertTrue(all(o["config"]["spec"] == "xWT111" for o in STATE.created_payloads[0]["objects"]))
        download.wait(folder, timeout=1, interval=0)
        manifest = Manifest.load(folder)
        self.assertEqual({w["下载"]["状态"] for w in manifest.works.values() if w.get("下载")}, {"已完成"})
        # 原始数据里的签名地址不应写进清单
        self.assertNotIn("token=secret", (folder / manifest_mod.MANIFEST_NAME).read_text(encoding="utf-8"))
        # 再预览：都已存在，跳过
        _, _, again = download.plan(folder, USER, start, end, "standard")
        self.assertEqual(again["要下载"], 0)
        self.assertEqual(again["已有跳过"], 2)

    def test_partial_create_failure_reported(self):
        STATE.pages = [[feed(1, 0, 10, "a"), feed(2, 0, 20, "b")]]
        STATE.fail_create_ids = {"2"}
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        result = download.run(folder, USER, start, end, "small")
        self.assertEqual(result["新建任务数"], 1)
        self.assertEqual(len(result["创建失败"]), 1)
        self.assertEqual(STATE.created_payloads[0]["objects"][0]["config"]["spec"], "xWT113")
        status = report.status(folder)
        self.assertFalse(status["没有遗留问题"])

    def test_original_quality(self):
        STATE.pages = [[feed(1, 0, 10, "a")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        # v261106 实测拿不到原片，先关掉：要报错，不能偷偷下成低画质
        with self.assertRaises(util.UserError):
            download.run(folder, USER, start, end, "original")
        self.assertEqual(STATE.created_payloads, [])

    def test_other_account_folder_refused(self):
        STATE.pages = [[feed(1, 0, 10, "a")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        works.fetch_into_manifest(folder, USER, start, end)
        with self.assertRaises(util.UserError):
            works.fetch_into_manifest(folder, "v2_other@finder", start, end)


@unittest.skipUnless(importlib.util.find_spec("openpyxl"), "需要 openpyxl")
class ExcelTests(Base):
    def test_excel_sorted_and_verified(self):
        STATE.pages = [[feed(1, 0, 5, "a"), feed(2, 1, 50, "b"), feed(3, 2, 50, "c"), feed(4, 3, 0, "d")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=7)
        works.fetch_into_manifest(folder, USER, start, end)
        result = excel.build(Manifest.load(folder))
        self.assertTrue(result["核对通过"], result)
        from openpyxl import load_workbook

        sheet = load_workbook(folder / manifest_mod.EXCEL_NAME)["按转发量"]
        forwards = [row[7] for row in sheet.iter_rows(min_row=2, values_only=True)]
        self.assertEqual(forwards, [50, 50, 5, 0])
        titles = [row[3] for row in sheet.iter_rows(min_row=2, values_only=True)]
        self.assertEqual(titles[:2], ["b", "c"])  # 转发相同，新的在前


class TranscribeTests(Base):
    def make_video(self, path, text="TEXT:今天讲小升初。"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_same_folder_many_videos_do_not_collide(self):
        folder = self.temp / "散装"
        a = self.make_video(folder / "甲.mp4", "TEXT:甲的内容")
        b = self.make_video(folder / "乙.mp4", "TEXT:乙的内容")
        result = transcribe.run(folder)
        self.assertEqual(result["本次完成"], 2)
        self.assertEqual((folder / "识别过程" / "甲-原始识别稿.txt").read_text(encoding="utf-8").strip(), "甲的内容")
        self.assertEqual((folder / "识别过程" / "乙-原始识别稿.txt").read_text(encoding="utf-8").strip(), "乙的内容")
        self.assertFalse((folder / "原始识别稿.txt").exists())
        self.assertFalse((folder / "识别过程" / "原始识别稿.txt").exists())
        again = transcribe.run(folder)
        self.assertEqual(again["本次完成"], 0)
        self.assertEqual(again["已做过跳过"], 2)

    def test_single_video_folder_uses_fixed_names_and_subfolders_independent(self):
        root = self.temp / "博主"
        self.make_video(root / "一" / "视频.mp4", "TEXT:一号")
        self.make_video(root / "二" / "视频.mp4", "TEXT:二号")
        transcribe.run(root)
        self.assertEqual((root / "一" / "识别过程" / "原始识别稿.txt").read_text(encoding="utf-8").strip(), "一号")
        self.assertEqual((root / "二" / "识别过程" / "原始识别稿.txt").read_text(encoding="utf-8").strip(), "二号")

    def test_legacy_underscore_outputs_are_skipped(self):
        folder = self.temp / "旧"
        video = self.make_video(folder / "甲.mp4")
        self.make_video(folder / "乙.mp4")
        (folder / "甲_原始识别稿.txt").write_text("旧稿", encoding="utf-8")
        (folder / "甲_识别信息.json").write_text("{}", encoding="utf-8")
        result = transcribe.run(folder)
        self.assertEqual(result["已做过跳过"], 1)
        self.assertEqual(result["本次完成"], 1)
        self.assertEqual((folder / "甲_原始识别稿.txt").read_text(encoding="utf-8"), "旧稿")
        self.assertTrue(transcribe.is_done(video))

    def test_failures_do_not_stop_batch(self):
        folder = self.temp / "坏"
        self.make_video(folder / "好.mp4", "TEXT:正常")
        self.make_video(folder / "空.mp4", "TEXT:EMPTY")
        self.make_video(folder / "败.mp4", "TEXT:FAIL")
        self.make_video(folder / "损.mp4", "BROKEN")
        result = transcribe.run(folder)
        self.assertEqual(result["本次完成"], 1)
        self.assertEqual(len(result["失败"]), 3)
        self.assertFalse((folder / "空-识别信息.json").exists())

    def test_limit_and_resume(self):
        folder = self.temp / "分段"
        for name in ["a", "b", "c"]:
            self.make_video(folder / f"{name}.mp4", f"TEXT:{name}")
        first = transcribe.run(folder, limit=2)
        self.assertEqual(first["本次完成"], 2)
        self.assertEqual(first["还没做"], 1)
        second = transcribe.run(folder, limit=2)
        self.assertEqual(second["本次完成"], 1)
        self.assertEqual(second["还没做"], 0)

    def test_manifest_folder_only_downloaded_and_recorded(self):
        STATE.pages = [[feed(1, 0, 10, "粤语那条"), feed(2, 0, 20, "没下的")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        STATE.fail_create_ids = {"2"}
        download.run(folder, USER, start, end, "standard")
        download.wait(folder, timeout=1, interval=0)
        result = transcribe.run(folder)
        self.assertEqual(result["视频总数"], 1)
        manifest = Manifest.load(folder)
        work = manifest.works["1"]
        self.assertEqual(work["转写"]["状态"], "已识别")
        self.assertEqual(work["转写"]["文稿状态"], "待整理")
        # AI 写好普通话稿后，status 能登记上
        pending = transcribe.pending_drafts(folder)["明细"][0]
        Path(pending["普通话稿保存到"]).write_text("你好世界，这是测试。", encoding="utf-8")
        status = report.status(folder)
        self.assertEqual(status["文稿"].get("已完成"), 1)


class LanguageTests(unittest.TestCase):
    def test_cantonese_markers(self):
        self.assertEqual(language.classify("我哋今日讲下嘅嘢，佢冇嚟。", "zh")["判断"], "粤语")
        self.assertEqual(language.classify("今天我们讲一下小升初的事情。", "zh")["判断"], "普通话")
        self.assertEqual(language.classify("随便", "yue")["判断"], "粤语")
        # 粤语口播被写成繁体普通话用字（4号真实识别稿的样子）
        self.assertEqual(language.classify("你會不會看不起這些二線梯隊的學校，我知道有些家長是看不起他們的。", "zh")["判断"], "可能是粤语")
        self.assertEqual(language.classify("就算是普通班，也仍然有三间学校，这些信息你知不知？", "zh")["判断"], "可能是粤语")


class OrganizeTests(Base):
    def test_forward_rename_and_undo(self):
        STATE.pages = [[feed(1, 0, 13, "甲"), feed(2, 1, 538, "乙")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=2)
        download.run(folder, USER, start, end, "standard")
        download.wait(folder, timeout=1, interval=0)
        preview = organize.rename_by_forward(folder)
        self.assertEqual(preview["要改名"], 2)
        self.assertTrue(all(not d.name.startswith("(转发") for d in folder.iterdir() if d.is_dir() and not d.name.startswith(".")))
        organize.rename_by_forward(folder, confirm=True)
        names = sorted(d.name for d in folder.iterdir() if d.is_dir() and not d.name.startswith("."))
        self.assertTrue(all(n.startswith("(转发") for n in names), names)
        manifest = Manifest.load(folder)
        for work in manifest.works.values():
            self.assertTrue(manifest.abs(work["下载"]["MP4"]).is_file())
        organize.undo(folder, confirm=True)
        names = sorted(d.name for d in folder.iterdir() if d.is_dir() and not d.name.startswith("."))
        self.assertTrue(all(not n.startswith("(转发") for n in names), names)
        manifest = Manifest.load(folder)
        for work in manifest.works.values():
            self.assertTrue(manifest.abs(work["下载"]["MP4"]).is_file())

    def test_migrate_flat_legacy_folder(self):
        folder = self.temp / "4号"
        folder.mkdir()
        mp4 = folder / "二线梯队给你兜底 #话题.mp4"
        mp4.write_text("TEXT:x", encoding="utf-8")
        (folder / "二线梯队给你兜底 #话题_原始识别稿.txt").write_text("旧识别", encoding="utf-8")
        (folder / "二线梯队给你兜底 #话题_脚本文案.txt").write_text("旧成品", encoding="utf-8")
        (folder / "其他.mp4").write_text("TEXT:y", encoding="utf-8")
        legacy = {"账号": USER, "抓取时间": "2026-11-11T10:00:00", "记录": [
            {"作品ID": "111", "发布日期": "2026-11-09", "发布时间": "2026-11-09 20:13:00", "封面标题": "二线梯队给你兜底",
             "视频描述": "d", "点赞数": 1, "评论数": 1, "转发量": 33, "红心数": 7, "本地文件夹": "", "MP4路径": str(mp4)},
        ]}
        (folder / "真实作品数据.json").write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        preview = organize.migrate(folder)
        self.assertEqual(preview["要移动的文件"], 3)
        self.assertTrue(mp4.exists())  # 预览不动文件
        organize.migrate(folder, confirm=True)
        target = folder / "11.9-二线梯队给你兜底"
        self.assertTrue((target / mp4.name).is_file())
        self.assertEqual((target / "脚本文案.txt").read_text(encoding="utf-8"), "旧成品")
        manifest = Manifest.load(folder)
        work = manifest.works["111"]
        self.assertEqual(work["数据"]["转发"], 33)
        self.assertEqual(work["转写"]["文稿状态"], "已完成")
        self.assertTrue((folder / "其他.mp4").exists())

def setUpModule():
    import no_gui_guard
    no_gui_guard.install()


def tearDownModule():
    import no_gui_guard
    no_gui_guard.uninstall()


if __name__ == "__main__":
    unittest.main()


# ---------------- 第三方复审（GPT）复现的问题，修好后的回归测试 ----------------

class ReviewFixTests(Base):
    def test_windows_proxy_matching_is_exact(self):
        from wxc import network

        self.assertTrue(network._win_servers_are_ours("127.0.0.1:2023"))
        self.assertTrue(network._win_servers_are_ours("http=127.0.0.1:2023;https=127.0.0.1:2023"))
        self.assertFalse(network._win_servers_are_ours("proxy.example:20230"))
        self.assertFalse(network._win_servers_are_ours("127.0.0.1:7897"))
        self.assertFalse(network._win_servers_are_ours("http=127.0.0.1:2023;https=10.0.0.1:2023"))

    def test_mac_blank_proxy_snapshot_restore_and_verify(self):
        from unittest import mock

        from wxc import network, service

        mac_state = {
            "web": {"enabled": False, "server": "", "port": 0},
            "secure": {"enabled": False, "server": "", "port": 0},
            "socks": {"enabled": False, "server": "", "port": 0},
            "auto": {"enabled": False, "url": ""},
            "discovery": False,
            "bypass": [],
        }
        commands = []

        def fake_run(cmd, check=True):
            commands.append(list(cmd))
            if cmd[:2] == ["networksetup", "-listallnetworkservices"]:
                return "An asterisk (*) denotes that a network service is disabled.\nWi-Fi\n"
            flag = cmd[1]
            if flag in ("-getwebproxy", "-getsecurewebproxy", "-getsocksfirewallproxy"):
                key = {"-getwebproxy": "web", "-getsecurewebproxy": "secure", "-getsocksfirewallproxy": "socks"}[flag]
                st = mac_state[key]
                server_line = f"Server: {st['server']}" if st["server"] else "Server:"
                return f"Enabled: {'Yes' if st['enabled'] else 'No'}\n{server_line}\nPort: {st['port']}\nAuthenticated Proxy Enabled: 0\n"
            if flag == "-getautoproxyurl":
                url_line = f"URL: {mac_state['auto']['url']}" if mac_state["auto"]["url"] else "URL:"
                return f"{url_line}\nEnabled: {'Yes' if mac_state['auto']['enabled'] else 'No'}\n"
            if flag == "-getproxyautodiscovery":
                return f"Auto Proxy Discovery: {'On' if mac_state['discovery'] else 'Off'}\n"
            if flag == "-getproxybypassdomains":
                return "There aren't any Bypass Domains set on Wi-Fi.\n" if not mac_state["bypass"] else "\n".join(mac_state["bypass"]) + "\n"
            if flag in ("-setwebproxy", "-setsecurewebproxy", "-setsocksfirewallproxy"):
                key = {"-setwebproxy": "web", "-setsecurewebproxy": "secure", "-setsocksfirewallproxy": "socks"}[flag]
                mac_state[key]["server"] = cmd[3]
                mac_state[key]["port"] = int(cmd[4])
                return ""
            if flag in ("-setwebproxystate", "-setsecurewebproxystate", "-setsocksfirewallproxystate"):
                key = {"-setwebproxystate": "web", "-setsecurewebproxystate": "secure", "-setsocksfirewallproxystate": "socks"}[flag]
                mac_state[key]["enabled"] = (cmd[3] == "on")
                return ""
            if flag == "-setautoproxyurl":
                mac_state["auto"]["url"] = cmd[3]
                return ""
            if flag == "-setautoproxystate":
                mac_state["auto"]["enabled"] = (cmd[3] == "on")
                return ""
            if flag == "-setproxyautodiscovery":
                mac_state["discovery"] = (cmd[3] == "on")
                return ""
            if flag == "-setproxybypassdomains":
                mac_state["bypass"] = [] if cmd[3:] == ["Empty"] else list(cmd[3:])
                return ""
            raise AssertionError(f"unexpected command: {cmd}")

        with mock.patch.object(network, "IS_MACOS", True), \
                mock.patch.object(network, "IS_WINDOWS", False), \
                mock.patch.object(network, "IS_LINUX", False), \
                mock.patch.object(network, "_run", side_effect=fake_run):
            initial = network.snapshot()
            wifi = initial["服务"]["Wi-Fi"]
            self.assertEqual(wifi["网页代理"], {"开启": False, "服务器": "", "端口": 0})
            self.assertEqual(wifi["自动代理"], {"开启": False, "网址": ""})
            self.assertFalse(network.points_to_us(initial))

            # 搜索时下载器把代理改到 127.0.0.1:2023（含 PAC 自动代理探测）
            mac_state["auto"] = {"enabled": True, "url": "http://127.0.0.1:2023/proxy.pac?v=1"}
            self.assertTrue(network.points_to_us(network.snapshot()))
            mac_state["auto"] = {"enabled": False, "url": ""}
            mac_state["web"] = {"enabled": True, "server": "127.0.0.1", "port": 2023}
            mac_state["secure"] = {"enabled": True, "server": "127.0.0.1", "port": 2023}
            self.assertFalse(network.same(initial, network.snapshot()))

            service.ensure_runtime()
            cert, key = service.cert_paths()
            cert.parent.mkdir(parents=True, exist_ok=True)
            cert.write_text("cert", encoding="utf-8")
            key.write_text("key", encoding="utf-8")
            service._save_backup(initial)

            # macOS 只关开关后会保留 Server: 127.0.0.1 Port: 2023，但已关闭且不应传入 Port: 0
            res = service.restore_network()
            self.assertTrue(res["已恢复并核对一致"])
            self.assertEqual(service.backup_state()["状态"], "已恢复")
            self.assertFalse(any("Port: 0" in arg or "Enabled: No" in arg for cmd in commands for arg in cmd))

            # 若仍未关闭，same 必须返回 False
            mac_state["web"]["enabled"] = True
            self.assertFalse(network.same(initial, network.snapshot()))
            mac_state["web"]["enabled"] = False
            with mock.patch.object(service, "port_open", return_value=False), \
                    mock.patch.object(service, "_is_ours", return_value=False):
                stop_res = service.stop_verified()
            self.assertTrue(stop_res["全部正常"])

            # 若搜索期间切换或新增的网络服务（备份里没有）仍指向 127.0.0.1:2023，绝不能标为已恢复
            extra_lan = False
            mac_state["usb_lan"] = {"enabled": True, "server": "127.0.0.1", "port": 2023}

            def fake_run_with_extra(cmd, check=True):
                if cmd[:2] == ["networksetup", "-listallnetworkservices"] and extra_lan:
                    return "An asterisk (*) denotes that a network service is disabled.\nWi-Fi\nUSB LAN\n"
                if len(cmd) >= 3 and cmd[2] == "USB LAN":
                    flag = cmd[1]
                    if flag == "-getwebproxy":
                        st = mac_state["usb_lan"]
                        return f"Enabled: {'Yes' if st['enabled'] else 'No'}\nServer: {st['server']}\nPort: {st['port']}\nAuthenticated Proxy Enabled: 0\n"
                    if flag in ("-getsecurewebproxy", "-getsocksfirewallproxy"):
                        return "Enabled: No\nServer:\nPort: 0\n"
                    if flag == "-getautoproxyurl":
                        return "URL:\nEnabled: No\n"
                    if flag == "-getproxyautodiscovery":
                        return "Auto Proxy Discovery: Off\n"
                    if flag == "-getproxybypassdomains":
                        return "There aren't any Bypass Domains set on USB LAN.\n"
                    return ""
                return fake_run(cmd, check=check)

            service._save_backup(initial)
            extra_lan = True
            with mock.patch.object(network, "_run", side_effect=fake_run_with_extra), \
                    mock.patch.object(service, "port_open", return_value=False), \
                    mock.patch.object(service, "_is_ours", return_value=False):
                bad_restore = service.restore_network()
                self.assertFalse(bad_restore["已恢复并核对一致"])
                self.assertEqual(service.backup_state()["状态"], "待恢复")
                self.assertFalse(service.stop_verified()["全部正常"])
            service.backup_file().unlink(missing_ok=True)

    def test_start_refuses_when_old_backup_cannot_be_restored(self):
        from unittest import mock

        from wxc import service

        service.ensure_runtime()
        cert, key = service.cert_paths()
        cert.parent.mkdir(parents=True, exist_ok=True)
        cert.write_text("cert", encoding="utf-8")
        key.write_text("key", encoding="utf-8")
        cfg_text = service.write_config(service.ensure_runtime(), "").read_text(encoding="utf-8")
        self.assertIn('inject:\n  globalScript: "global.js"', cfg_text)
        self.assertIn("debug:\n  error: true\n  echolog: false", cfg_text)
        original = {"状态": "待恢复", "备份时间": "x", "备份时已指向采集代理": False, "设置": {"后端": "macos", "服务": {}}}
        util.atomic_write_json(service.backup_file(), original)
        with mock.patch.object(service.Api, "alive", return_value=False), \
                mock.patch.object(service, "port_open", return_value=False), \
                mock.patch.object(service, "inspect_downloader", return_value={"匹配": True, "提示": []}), \
                mock.patch.object(service, "find_tool", return_value=(Path("/x"), "")), \
                mock.patch.object(service, "restore_network", return_value={"需要恢复": True, "已恢复并核对一致": False}), \
                mock.patch.object(service, "_save_backup") as save:
            with self.assertRaises(util.UserError):
                service.start()
            save.assert_not_called()
        self.assertEqual(util.read_json(service.backup_file()), original)
        service.backup_file().unlink()

    def test_retry_never_overwrites_old_file(self):
        STATE.pages = [[feed(1, 0, 10, "甲")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        download.run(folder, USER, start, end, "small")
        download.wait(folder, timeout=1, interval=0)
        manifest = Manifest.load(folder)
        old = manifest.abs(manifest.works["1"]["下载"]["MP4"])
        old.write_text("BROKEN", encoding="utf-8")
        with manifest_mod.editing(folder) as m:
            m.works["1"]["下载"]["状态"] = "验收失败"
        STATE.created_payloads.clear()
        download.retry(folder, USER)
        obj = STATE.created_payloads[0]["objects"][0]
        self.assertEqual(obj["config"]["existing_action"], "duplicate")
        self.assertIn("重试-", obj["download_dir"])
        self.assertEqual(obj["config"]["spec"], "xWT113")  # 沿用上次的“省空间”
        self.assertTrue(old.is_file())

    def test_broken_existing_file_is_not_marked_done(self):
        STATE.pages = [[feed(1, 0, 10, "甲")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        works.fetch_into_manifest(folder, USER, start, end)
        work_dir = folder / Manifest.load(folder).works["1"]["文件夹"]
        work_dir.mkdir(parents=True)
        (work_dir / "坏.mp4").write_text("BROKEN", encoding="utf-8")
        _, _, summary = download.plan(folder, USER, start, end, "standard")
        self.assertEqual(Manifest.load(folder).works["1"]["下载"]["状态"], "验收失败")
        self.assertEqual(summary["要下载"], 0)
        self.assertEqual(transcribe.collect(folder)[0], [])  # 坏文件不转写

    def test_paused_task_is_verified_after_resume(self):
        STATE.pages = [[feed(1, 0, 10, "甲")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        download.run(folder, USER, start, end, "standard")
        with manifest_mod.editing(folder) as m:
            m.works["1"]["下载"]["状态"] = "已暂停"
        download.wait(folder, timeout=1, interval=0)
        self.assertEqual(Manifest.load(folder).works["1"]["下载"]["状态"], "已完成")

    def test_transcript_owner_does_not_change_with_video_count(self):
        folder = self.temp / "一个文件夹"
        folder.mkdir()
        (folder / "甲.mp4").write_text("TEXT:甲的内容", encoding="utf-8")
        transcribe.run(folder)
        self.assertTrue((folder / "识别过程" / "原始识别稿.txt").is_file())
        (folder / "乙.mp4").write_text("TEXT:乙的内容", encoding="utf-8")
        transcribe.run(folder)
        self.assertEqual(manifest_mod.find_output(folder / "甲.mp4", manifest_mod.RAW_TXT), folder / "识别过程" / "原始识别稿.txt")
        self.assertEqual((folder / "识别过程" / "乙-原始识别稿.txt").read_text(encoding="utf-8").strip(), "乙的内容")
        shutil.move(str(folder / "甲.mp4"), str(self.temp / "甲.mp4"))
        self.assertEqual(manifest_mod.find_output(folder / "乙.mp4", manifest_mod.RAW_TXT), folder / "识别过程" / "乙-原始识别稿.txt")
        self.assertNotEqual(manifest_mod.output_path(folder / "乙.mp4", manifest_mod.DRAFT_MANDARIN), folder / "脚本文案.txt")

        # 兼容老位置（过程文件直接平铺在视频旁）：不搬家也能被 find_output 与 is_done 认出
        legacy_dir = self.temp / "老位置兼容"
        legacy_dir.mkdir()
        legacy_mp4 = legacy_dir / "老视频.mp4"
        legacy_mp4.write_text("TEXT:旧", encoding="utf-8")
        (legacy_dir / "原始识别稿.txt").write_text("老原始识别稿\n", encoding="utf-8")
        (legacy_dir / "识别信息.json").write_text(json.dumps({"视频": "老视频.mp4"}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(manifest_mod.find_output(legacy_mp4, manifest_mod.RAW_TXT), legacy_dir / "原始识别稿.txt")
        self.assertTrue(transcribe.is_done(legacy_mp4))

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "需要 openpyxl")
    def test_user_excel_is_never_overwritten(self):
        from openpyxl import Workbook

        STATE.pages = [[feed(1, 0, 10, "甲")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=1)
        works.fetch_into_manifest(folder, USER, start, end)
        book = Workbook()
        book.active.title = "人工备注"
        book.save(folder / manifest_mod.EXCEL_NAME)
        before = (folder / manifest_mod.EXCEL_NAME).read_bytes()
        report.status(folder)
        result = excel.build(Manifest.load(folder))
        self.assertEqual((folder / manifest_mod.EXCEL_NAME).read_bytes(), before)
        self.assertTrue((folder / excel.ALT_NAME).is_file())
        self.assertIn("说明", result)

    def test_empty_page_with_next_marker_keeps_paging(self):
        STATE.pages = [[feed(1, 0, 5, "a")], [], [feed(2, 0, 6, "b")]]
        start, end = util.resolve_range(days=1)
        rows, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertEqual({r["id"] for r in rows}, {"1", "2"})
        self.assertTrue(info["已翻完"])

    def test_repeated_marker_is_reported_incomplete(self):
        STATE.pages = [[feed(1, 0, 5, "a")], [feed(2, 0, 6, "b")], [feed(3, 0, 7, "c")]]
        STATE.stuck_marker = True
        start, end = util.resolve_range(days=1)
        _, info = Api().fetch_feeds(USER, start, end, pause=0)
        self.assertFalse(info["已翻完"])
        self.assertIn("重复", info["提醒"])

    def test_missing_counts_stay_blank(self):
        from wxc import feeds

        entry = feed(1, 0, 5, "a")
        del entry["forwardCount"]
        entry["favCount"] = "abc"
        counts = feeds.counts(entry)
        self.assertIsNone(counts["转发"])
        self.assertIsNone(counts["点赞"])
        self.assertEqual(counts["评论"], 2)

    def test_wechat_reaction_fields_use_observed_thumb_and_heart_values(self):
        from wxc import feeds

        for name, likes, hearts in (("羊城小蓝XSC", 1070, 1128), ("羊城招辦", 362, 164)):
            with self.subTest(name=name):
                raw = {"favCount": likes, "likeCount": hearts}
                nested = {"objectExtend": {"monotonicData": {"countInfo": raw}}}
                for entry in (raw, nested):
                    counts = feeds.counts(entry)
                    self.assertEqual((counts["点赞"], counts["红心"]), (likes, hearts))

    def test_pinned_flag_string_zero_is_false(self):
        from wxc.api import find_pinned

        objects = [dict(feed(1, 0, 5, "a"), isTop="0"), feed(2, 1, 5, "b")]
        self.assertEqual(find_pinned(objects), set())

    def test_undo_resumes_after_partial(self):
        STATE.pages = [[feed(1, 0, 13, "甲"), feed(2, 1, 538, "乙")]]
        folder = self.temp / "博主"
        start, end = util.resolve_range(days=2)
        download.run(folder, USER, start, end, "standard")
        download.wait(folder, timeout=1, interval=0)
        organize.rename_by_forward(folder, confirm=True)
        record = sorted((folder / organize.RECORD_DIR).glob("*.json"))[-1]
        first = util.read_json(record)["移动"][0]
        shutil.move(str(folder / first["到"]), str(folder / first["从"]))  # 模拟上次撤销做了一半
        organize.undo(folder, confirm=True)
        names = sorted(d.name for d in folder.iterdir() if d.is_dir() and not d.name.startswith("."))
        self.assertTrue(all(not n.startswith("(转发") for n in names), names)

    def test_errors_are_scrubbed(self):
        text = util.scrub("下载失败 https://finder.video.qq.com/x?encfilekey=abc&token=secret decodeKey=123")
        self.assertNotIn("secret", text)
        self.assertNotIn("abc", text)
        self.assertNotIn("123", text)


# ---------------- 一键下载程序（download_app.py）：模拟用户一步步回答 ----------------

class DownloadAppTests(Base):
    def run_app(self, answers):
        import subprocess

        workspace = self.temp / "工作目录"
        workspace.mkdir()
        mock_bin = self.temp / "mock-bin"
        mock_bin.mkdir(exist_ok=True)
        write_exe(mock_bin / "security", "import sys\nsys.exit(0)\n")
        runtime = Path(os.environ["WX_CHANNELS_RUNTIME"])
        (runtime / "certs").mkdir(parents=True, exist_ok=True)
        (runtime / "certs" / "channels-local-ca.pem").write_text("x", encoding="utf-8")
        (runtime / "certs" / "channels-local-ca.key").write_text("x", encoding="utf-8")
        env = dict(os.environ, WXC_WORKSPACE=str(workspace), PYTHONUNBUFFERED="1",
                   PATH=f"{mock_bin}:{os.environ.get('PATH', '')}",
                   WX_CHANNELS_DOWNLOADER=os.environ["FFMPEG"])  # 模拟的下载器已在运行，只要有个文件过检查
        app = ROOT / "download_app.py"
        done = subprocess.run([sys.executable, str(app)], input="\n".join(answers) + "\n", text=True,
                              capture_output=True, env=env, timeout=120, cwd=str(workspace))
        return workspace, done.stdout + done.stderr

    def test_full_run_with_pinned_question(self):
        STATE.pages = [[feed(900, 400, 1, "置顶旧作"), feed(1, 0, 5, "今天"), feed(2, 1, 6, "昨天")], [feed(3, 30, 7, "很早")]]
        answers = ["3", "y", "测试", "1", "", "2", "3", "1", "n", "y", ""]
        workspace, output = self.run_app(answers)
        self.assertIn("置顶了 1 条", output, output)
        self.assertIn("开始下载 2 条", output, output)
        self.assertNotIn("程序出错", output, output)
        folder = workspace / "视频号素材" / "测试博主"
        manifest = Manifest.load(folder)
        states = {wid: (w.get("下载") or {}).get("状态") for wid, w in manifest.works.items()}
        self.assertEqual(states.get("1"), "已完成")
        self.assertEqual(states.get("2"), "已完成")
        self.assertNotIn("900", {wid for wid, s in states.items() if s == "已完成"})
        self.assertEqual(manifest.data["账号"]["username"], USER)

    def test_user_says_no_creates_nothing(self):
        STATE.pages = [[feed(1, 0, 5, "今天")]]
        answers = ["3", "y", "测试", "1", "", "1", "1", "n", ""]
        _, output = self.run_app(answers)
        self.assertIn("开始下载这 1 条吗", output, output)
        self.assertEqual(STATE.created_payloads, [], output)
        self.assertNotIn("程序出错", output, output)


class DownloadAppResumeTests(Base):
    run_app = DownloadAppTests.run_app

    def test_restart_resumes_unfinished_tasks(self):
        # 上次下到一半关掉了：下载器里还有一个“已暂停”的任务
        STATE.pages = [[feed(1, 0, 5, "上次没下完"), feed(2, 0, 6, "新的一条")]]
        workspace_folder = None
        answers = ["3", "y", "测试", "1", "", "2", "1", "1", "y", ""]

        original_run = self.run_app

        def prepare_and_run():
            nonlocal workspace_folder
            return original_run(answers)

        # 先手工放一个暂停的任务，模拟上次中断
        STATE.tasks[50] = {"id": 50, "status": 3, "name": "上次没下完", "unique_id": "wxchannels:1:xWT111",
                           "config_json": "{}", "files": [], "_dir": str(self.temp / "工作目录" / "视频号素材" / "测试博主" / "旧"),
                           "_seconds": 30}
        workspace, output = prepare_and_run()
        self.assertIn("接着下上次没下完的 1 条", output, output)
        self.assertIn("✅ [", output, output)
        self.assertNotIn("还有 ", output, output)  # 不再刷屏
        manifest = Manifest.load(workspace / "视频号素材" / "测试博主")
        self.assertEqual({w["下载"]["状态"] for w in manifest.works.values()}, {"已完成"})


class ChildProcessTests(unittest.TestCase):
    def test_exited_child_is_not_alive(self):
        import subprocess

        from wxc import service

        child = subprocess.Popen([sys.executable, "-c", "pass"])
        try:
            import time as _time

            _time.sleep(0.5)  # 子进程已退出，但还没被收走
            self.assertFalse(service.pid_alive(child.pid))
        finally:
            child.wait()


# ---------------- 自动安装工具 ----------------

class SetupToolsTests(unittest.TestCase):
    def test_every_platform_has_downloader(self):
        from wxc import setup_tools

        for key in [("macos", "x86_64"), ("macos", "arm64"), ("windows", "x86_64"), ("windows", "arm64"), ("linux", "x86_64"), ("linux", "arm64")]:
            name, digest = setup_tools.DOWNLOADER_ASSETS[key]
            self.assertIn(key[0] if key[0] != "macos" else "darwin", name)
            self.assertIn(setup_tools.DOWNLOADER_VERSION, name)
            self.assertEqual(len(digest), 64)

    def test_bad_fingerprint_is_rejected_and_next_mirror_tried(self):
        from unittest import mock

        from wxc import setup_tools

        served = []

        def fake_download(full, temp, **_kwargs):
            served.append(full)
            Path(temp).write_bytes(b"bad" if len(served) == 1 else b"good")

        good = hashlib.sha256(b"good").hexdigest()
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(setup_tools, "_download", fake_download):
            target = Path(temp) / "x.zip"
            setup_tools.fetch("https://github.com/a/b/x.zip", target, good, "测试")
            self.assertEqual(target.read_bytes(), b"good")
            self.assertEqual(len(served), 2)  # 第一次指纹不对，换镜像再下
            self.assertTrue(served[1].startswith("https://ghfast.top/"))
            served.clear()
            with mock.patch.object(setup_tools, "MIRRORS", [""]):
                with self.assertRaises(util.UserError):
                    setup_tools.fetch("https://github.com/a/b/y.zip", Path(temp) / "y.zip", "0" * 64, "测试")
            self.assertFalse((Path(temp) / "y.zip").exists())

    def test_unsafe_archive_paths_refused(self):
        from wxc import setup_tools

        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "evil.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../../escape.txt", "x")
            with self.assertRaises(util.UserError):
                setup_tools._extract(archive, Path(temp) / "out")
            self.assertFalse((Path(temp).parent / "escape.txt").exists())


class FfmpegProbeTests(unittest.TestCase):
    SAMPLE = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'a.mp4':
  Duration: 00:02:36.90, start: 0.000000, bitrate: 1166 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709), 720x1280, 1031 kb/s, 30 fps
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 128 kb/s"""

    def test_parse_ffmpeg_info(self):
        from wxc import media

        info = media.parse_ffmpeg_info(self.SAMPLE)
        self.assertEqual(info["时长秒"], 156.9)
        self.assertEqual(info["宽高"], "720x1280")
        self.assertTrue(info["有声音"])
        self.assertFalse(media.parse_ffmpeg_info("No such file")["有视频"])


class ApiTimeoutMessageTest(unittest.TestCase):
    def test_timeout_is_reported_as_slow_not_missing(self):
        import socket
        import urllib.error
        from unittest import mock
        from wxc import api as api_mod
        client = api_mod.Api(timeout=20)
        for exc in (socket.timeout("timed out"), urllib.error.URLError(socket.timeout("timed out"))):
            with mock.patch.object(api_mod.urllib.request, "urlopen", side_effect=exc):
                with self.assertRaises(api_mod.ApiUnavailable) as ctx:
                    client.get("/api/channels/status")
            self.assertIn("20 秒内没有回应", str(ctx.exception))
        with mock.patch.object(api_mod.urllib.request, "urlopen", side_effect=ConnectionRefusedError()):
            with self.assertRaises(api_mod.ApiUnavailable) as ctx:
                client.get("/api/channels/status")
        self.assertIn("连不上本机下载器", str(ctx.exception))

    def test_workbench_search_uses_longer_timeout(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helper"))
        import workbench
        self.assertGreaterEqual(workbench.SEARCH_API_TIMEOUT_SECONDS, 15)
